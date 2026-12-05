"""WikiPulse back end: reads Wikipedia edits (live stream or the sample file), cleans them,
keeps rolling stats and pushes both to browsers over a WebSocket.

Run:
    pip install -r requirements.txt
    uvicorn stream_client:app --reload

Settings (environment variables):
    WIKIPULSE_SOURCE        replay (default) or live
    WIKIPULSE_REPLAY_FILE   file to replay (default: sample_events.jsonl next to this file)
    WIKIPULSE_REPLAY_SPEED  1 = real time (default), 10 = ten times faster

WebSocket messages:
    {"type": "edit", "data": <clean event, see cleaning.py>}   one per edit / new page
    {"type": "stats", "data": <RollingStats.snapshot()>}     on connect, then every second
"""

import asyncio
import json
import logging
import os
import random
from contextlib import asynccontextmanager, suppress
from pathlib import Path

import httpx
from fastapi import FastAPI, WebSocket
from fastapi.middleware.cors import CORSMiddleware

from cleaning import Deduper, clean_event
from replay import replay
from stats import COUNTED_TYPES, RollingStats

SOURCE = os.environ.get("WIKIPULSE_SOURCE", "replay").strip().lower()
REPLAY_FILE = Path(
    os.environ.get("WIKIPULSE_REPLAY_FILE", Path(__file__).with_name("sample_events.jsonl"))
)
REPLAY_SPEED = float(os.environ.get("WIKIPULSE_REPLAY_SPEED", "1"))
STATS_INTERVAL_SECONDS = 1.0

STREAM_URL = "https://stream.wikimedia.org/v2/stream/recentchange"
HEADERS = {"User-Agent": "WikiPulse/0.1 (take-home starter)", "Accept": "text/event-stream"}
# No data for 30 s means the connection is dead: reconnect.
TIMEOUT = httpx.Timeout(10.0, read=30.0)
BACKOFF_START = 1.0
BACKOFF_MAX = 60.0
# Events waiting for one browser. When full, the oldest is dropped so a slow
# browser never slows down the stream reader or the other browsers.
CLIENT_QUEUE_SIZE = 100
ALLOWED_ORIGINS = ["http://localhost:5173"]

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("wikipulse.stream")

# One queue per connected WebSocket.
clients: dict[WebSocket, asyncio.Queue] = {}
stats = RollingStats()
live_deduper = Deduper()


def broadcast(message: dict) -> None:
    """Put the message on every client's queue without waiting."""
    for queue in clients.values():
        if queue.full():
            queue.get_nowait()  # drop the oldest message for this slow client
        queue.put_nowait(message)


def stats_message() -> dict:
    return {"type": "stats", "data": stats.snapshot()}


def publish(event: dict) -> None:
    """Take one clean event: count it and send it to browsers if it is an edit."""
    stats.add(event)
    if event["type"] in COUNTED_TYPES:
        broadcast({"type": "edit", "data": event})


def handle_data(data: str) -> None:
    """One SSE `data` payload from the live stream."""
    try:
        raw = json.loads(data)
    except json.JSONDecodeError as error:
        logger.warning("Skipping event that is not valid JSON: %s", error)
        return
    event = clean_event(raw) if isinstance(raw, dict) else None
    if event is None or not live_deduper.is_new(event["id"]):
        return
    publish(event)


async def read_stream() -> None:
    """Read the SSE stream forever, reconnecting with backoff and resuming with Last-Event-ID."""
    last_event_id: str | None = None
    backoff = BACKOFF_START
    async with httpx.AsyncClient(headers=HEADERS, timeout=TIMEOUT) as http:
        while True:
            headers = {"Last-Event-ID": last_event_id} if last_event_id else {}
            try:
                async with http.stream("GET", STREAM_URL, headers=headers) as response:
                    response.raise_for_status()
                    logger.info("Connected to the stream (resume=%s)", last_event_id is not None)
                    backoff = BACKOFF_START
                    data_lines: list[str] = []
                    async for line in response.aiter_lines():
                        if line == "":  # a blank line ends one SSE event
                            if data_lines:
                                handle_data("\n".join(data_lines))
                                data_lines = []
                            continue
                        if line.startswith(":"):  # comment / heartbeat
                            continue
                        field, _, value = line.partition(":")
                        value = value.removeprefix(" ")
                        if field == "data":
                            data_lines.append(value)
                        elif field == "id":
                            last_event_id = value
                logger.warning("Stream ended by the server")
            except httpx.HTTPStatusError as error:
                logger.warning("Stream returned HTTP %s", error.response.status_code)
            except httpx.HTTPError as error:
                logger.warning("Stream connection error: %r", error)
            except Exception:
                logger.exception("Unexpected error while reading the stream")

            delay = backoff + random.uniform(0, backoff)  # jitter so restarts don't sync up
            logger.info("Reconnecting in %.1f s", delay)
            await asyncio.sleep(delay)
            backoff = min(backoff * 2, BACKOFF_MAX)


async def send_stats_forever() -> None:
    while True:
        await asyncio.sleep(STATS_INTERVAL_SECONDS)
        broadcast(stats_message())


@asynccontextmanager
async def lifespan(app: FastAPI):
    if SOURCE == "live":
        source = read_stream()
    elif SOURCE == "replay":
        source = replay(REPLAY_FILE, REPLAY_SPEED, publish)
    else:
        raise ValueError(f"WIKIPULSE_SOURCE must be 'replay' or 'live', not {SOURCE!r}")
    logger.info("Source: %s", SOURCE)
    # Keep references so the tasks are not garbage-collected.
    app.state.tasks = [asyncio.create_task(source), asyncio.create_task(send_stats_forever())]
    yield
    for task in app.state.tasks:
        task.cancel()
    for task in app.state.tasks:
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health():
    return {"status": "ok", "source": SOURCE, "clients": len(clients)}


async def send_events(ws: WebSocket, queue: asyncio.Queue) -> None:
    while True:
        event = await queue.get()
        await ws.send_json(event)


async def wait_for_disconnect(ws: WebSocket) -> None:
    while True:
        message = await ws.receive()
        if message["type"] == "websocket.disconnect":
            return


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await ws.accept()
    queue: asyncio.Queue = asyncio.Queue(maxsize=CLIENT_QUEUE_SIZE)
    queue.put_nowait(stats_message())  # the new browser gets the current stats at once
    clients[ws] = queue
    sender = asyncio.create_task(send_events(ws, queue))
    receiver = asyncio.create_task(wait_for_disconnect(ws))
    try:
        # Stop when the browser leaves or a send fails, whichever comes first.
        done, _ = await asyncio.wait({sender, receiver}, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            if not task.cancelled() and task.exception() is not None:
                logger.warning("WebSocket client dropped: %r", task.exception())
    finally:
        clients.pop(ws, None)
        sender.cancel()
        receiver.cancel()
        await asyncio.gather(sender, receiver, return_exceptions=True)
