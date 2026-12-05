"""Sends messages to every connected browser over WebSocket."""

import asyncio
import logging

from fastapi import WebSocket

from app.config import CLIENT_QUEUE_SIZE

logger = logging.getLogger("wikipulse.hub")


class Hub:
    """Fan-out to browsers. Each browser gets its own bounded queue and sender task,
    so one slow or dead browser can't stall the pipeline or the other browsers
    (the starter awaited every send inline, inside the stream reader)."""

    def __init__(self) -> None:
        self.clients: dict[WebSocket, asyncio.Queue] = {}

    def publish(self, message: dict) -> None:
        """Put the message on every client's queue without waiting."""
        for queue in self.clients.values():
            if queue.full():
                queue.get_nowait()  # drop the oldest message for this slow client
            queue.put_nowait(message)

    async def serve(self, ws: WebSocket, hello: list[dict]) -> None:
        """Send `hello` and then every published message to `ws`, until it disconnects."""
        await ws.accept()
        queue: asyncio.Queue = asyncio.Queue(maxsize=CLIENT_QUEUE_SIZE)
        for message in hello:
            queue.put_nowait(message)
        self.clients[ws] = queue
        sender = asyncio.create_task(_send_messages(ws, queue))
        receiver = asyncio.create_task(_wait_for_disconnect(ws))
        try:
            # Stop when the browser leaves or a send fails, whichever comes first.
            done, _ = await asyncio.wait({sender, receiver}, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                if not task.cancelled() and task.exception() is not None:
                    logger.warning("WebSocket client dropped: %r", task.exception())
        finally:
            self.clients.pop(ws, None)
            sender.cancel()
            receiver.cancel()
            await asyncio.gather(sender, receiver, return_exceptions=True)


async def _send_messages(ws: WebSocket, queue: asyncio.Queue) -> None:
    while True:
        message = await queue.get()
        await ws.send_json(message)


async def _wait_for_disconnect(ws: WebSocket) -> None:
    while True:
        message = await ws.receive()
        if message["type"] == "websocket.disconnect":
            return
