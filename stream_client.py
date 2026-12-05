"""WikiPulse back end: reads Wikipedia edits (live stream or the sample file), cleans them,
keeps rolling stats, flags likely vandalism, writes a Pulse summary, and pushes it all to
browsers over a WebSocket.

Run:
    pip install -r requirements.txt
    uvicorn stream_client:app --reload

Settings (environment variables):
    WIKIPULSE_SOURCE        replay (default) or live
    WIKIPULSE_REPLAY_FILE   file to replay (default: sample_events.jsonl next to this file)
    WIKIPULSE_REPLAY_SPEED  1 = real time (default), 10 = ten times faster
    ANTHROPIC_API_KEY       optional: turns on the AI (see llm_client.py)

WebSocket messages:
    {"type": "edit", "data": <clean event, see cleaning.py>}   one per edit / new page
    {"type": "flag", "data": <vandalism.assess() result>}      for suspicious edits
    {"type": "summary", "data": {"text", "source", "at"}}      every 30 s
    {"type": "stats", "data": <RollingStats.snapshot()>}       every second
A new browser first gets the last 50 edits, the last 50 flags, the summary and the stats.

HTTP: GET /health, POST /api/summary (make a new summary now).
"""

import asyncio
import json
import logging
import os
import random
import time
from collections import deque
from contextlib import asynccontextmanager, suppress
from pathlib import Path

import httpx
from fastapi import FastAPI, WebSocket
from fastapi.middleware.cors import CORSMiddleware

import summary
import vandalism
from cleaning import Deduper, clean_event
from llm_client import has_api_key
from replay import replay
from stats import COUNTED_TYPES, RollingStats

SOURCE = os.environ.get("WIKIPULSE_SOURCE", "replay").strip().lower()
REPLAY_FILE = Path(
    os.environ.get("WIKIPULSE_REPLAY_FILE", Path(__file__).with_name("sample_events.jsonl"))
)
REPLAY_SPEED = float(os.environ.get("WIKIPULSE_REPLAY_SPEED", "1"))
STATS_INTERVAL_SECONDS = 1.0
SUMMARY_INTERVAL_SECONDS = 30.0
SUMMARY_FIRST_DELAY_SECONDS = 5.0  # let some edits arrive before the first summary
MAX_AI_IN_FLIGHT = 5  # LLM vandalism reviews running at the same time
RECENT_SIZE = 50  # edits and flags kept for browsers that join late

STREAM_URL = "https://stream.wikimedia.org/v2/stream/recentchange"
HEADERS = {"User-Agent": "WikiPulse/0.1 (take-home starter)", "Accept": "text/event-stream"}
# No data for 30 s means the connection is dead: reconnect.
TIMEOUT = httpx.Timeout(10.0, read=30.0)
BACKOFF_START = 1.0
BACKOFF_MAX = 60.0
# Events waiting for one browser. When full, the oldest is dropped so a slow
# browser never slows down the stream reader or the other browsers.
CLIENT_QUEUE_SIZE = 1000
ALLOWED_ORIGINS = ["http://localhost:5173"]

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("wikipulse.stream")

# One queue per connected WebSocket.
clients: dict[WebSocket, asyncio.Queue] = {}
stats = RollingStats()
live_deduper = Deduper()
recent_edits: deque[dict] = deque(maxlen=RECENT_SIZE)  # newest first
recent_flags: deque[dict] = deque(maxlen=RECENT_SIZE)  # newest first
current_summary: dict = {"text": summary.WAITING, "source": "template", "at": time.time()}
# Running vandalism checks. Keeping references stops them being garbage-collected.
ai_tasks: set[asyncio.Task] = set()
ai_in_flight = 0  # how many of them are waiting on the LLM


def broadcast(message: dict) -> None:
    """Put the message on every client's queue without waiting."""
    for queue in clients.values():
        if queue.full():
            queue.get_nowait()  # drop the oldest message for this slow client
        queue.put_nowait(message)


def stats_message() -> dict:
    return {"type": "stats", "data": stats.snapshot()}


def publish(event: dict) -> None:
    """Take one clean event: count it, send it to browsers if it is an edit,
    and start a vandalism check if the rules find it suspicious."""
    stats.add(event)
    if event["type"] not in COUNTED_TYPES:
        return
    recent_edits.appendleft(event)
    broadcast({"type": "edit", "data": event})
    if vandalism.heuristic_flags(event):
        # Over the LLM limit the edit is still flagged, just with the rules' reasons.
        global ai_in_flight
        use_llm = ai_in_flight < MAX_AI_IN_FLIGHT
        if use_llm:
            ai_in_flight += 1  # counted now, so a burst of edits can't pass the limit
        task = asyncio.create_task(check_vandalism(event, use_llm))
        ai_tasks.add(task)
        task.add_done_callback(ai_tasks.discard)


async def check_vandalism(event: dict, use_llm: bool) -> None:
    global ai_in_flight
    try:
        flag = await vandalism.assess(event, use_llm=use_llm)
    except Exception:
        logger.exception("Vandalism check failed for %s", event["id"])
        return
    finally:
        if use_llm:
            ai_in_flight -= 1
    if flag:
        recent_flags.appendleft(flag)
        broadcast({"type": "flag", "data": flag})


async def refresh_summary() -> dict:
    global current_summary
    result = await summary.pulse_summary(stats.snapshot())
    current_summary = {**result, "at": time.time()}
    broadcast({"type": "summary", "data": current_summary})
    return current_summary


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


async def send_summary_forever() -> None:
    await asyncio.sleep(SUMMARY_FIRST_DELAY_SECONDS)
    while True:
        try:
            await refresh_summary()
        except Exception:
            logger.exception("Pulse summary failed")
        await asyncio.sleep(SUMMARY_INTERVAL_SECONDS)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if SOURCE == "live":
        source = read_stream()
    elif SOURCE == "replay":
        source = replay(REPLAY_FILE, REPLAY_SPEED, publish)
    else:
        raise ValueError(f"WIKIPULSE_SOURCE must be 'replay' or 'live', not {SOURCE!r}")
    logger.info("Source: %s, AI: %s", SOURCE, "on" if has_api_key() else "off (no ANTHROPIC_API_KEY)")
    # Keep references so the tasks are not garbage-collected.
    app.state.tasks = [
        asyncio.create_task(source),
        asyncio.create_task(send_stats_forever()),
        asyncio.create_task(send_summary_forever()),
    ]
    yield
    tasks = [*app.state.tasks, *ai_tasks]
    for task in tasks:
        task.cancel()
    for task in tasks:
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
    return {
        "status": "ok",
        "source": SOURCE,
        "clients": len(clients),
        "seen": stats.total_seen,
        "flags": len(recent_flags),
        "llm": has_api_key(),
    }


@app.post("/api/summary")
async def summary_now():
    return await refresh_summary()


def hello_messages() -> list[dict]:
    """What a newly connected browser gets first. Oldest first, so the browser
    (which puts each new item on top) ends up with the newest on top."""
    messages = [{"type": "edit", "data": edit} for edit in reversed(recent_edits)]
    messages += [{"type": "flag", "data": flag} for flag in reversed(recent_flags)]
    messages.append({"type": "summary", "data": current_summary})
    messages.append(stats_message())
    return messages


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
    for message in hello_messages():  # recent edits, flags, summary and stats at once
        queue.put_nowait(message)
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
