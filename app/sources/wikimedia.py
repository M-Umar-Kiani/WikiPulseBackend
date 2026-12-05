"""Where edits come from: the live Wikimedia SSE stream, or the recorded sample file.

live_stream()  reads the stream forever and hands each event's raw JSON text to a callback.
replay()       plays the sample file's clean events in a loop, as if it were the live stream.
"""

import asyncio
import logging
import random
import time
from collections.abc import Callable
from pathlib import Path

import httpx

from app.core.parsing import clean_lines

logger = logging.getLogger("wikipulse.source")

STREAM_URL = "https://stream.wikimedia.org/v2/stream/recentchange"
HEADERS = {"User-Agent": "WikiPulse/0.1 (take-home starter)", "Accept": "text/event-stream"}
# No data for 30 s means the connection is dead: reconnect.
TIMEOUT = httpx.Timeout(10.0, read=30.0)
BACKOFF_START = 1.0
BACKOFF_MAX = 60.0


async def live_stream(on_data: Callable[[str], None]) -> None:
    """Read the SSE stream forever, reconnecting with backoff and resuming with Last-Event-ID.
    Calls `on_data` with each event's `data` payload (raw JSON text)."""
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
                                on_data("\n".join(data_lines))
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


def load_events(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as file:
        events, counts = clean_lines(file)
    logger.info("Loaded %s: %s", path.name, dict(counts))
    return events


async def replay(path: Path, speed: float, on_event: Callable[[dict], None]) -> None:
    """Send the file's clean events to `on_event` forever, keeping the gaps between
    event times (divided by `speed`).

    Timestamps are moved so the first pass starts now and each next pass continues
    right after the previous one; ids get a "#<pass>" suffix after the first pass.
    Without this, the second pass would be all duplicates and "old" for the stats.
    """
    if speed <= 0:
        raise ValueError("replay speed must be greater than 0")
    events = load_events(path)
    if not events:
        logger.error("No usable events in %s, replay stopped", path)
        return

    first = min(event["timestamp"] for event in events)
    span = max(event["timestamp"] for event in events) - first + 1
    offset = int(time.time()) - first
    replay_pass = 0
    while True:
        pass_start = time.monotonic()
        for event in events:
            second = event["timestamp"]
            # Sleep until this event's moment in the pass. Aiming at a target time (not
            # sleeping each gap) means timer rounding never adds up; late events go at once.
            delay = pass_start + (second - first) / speed - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            event_id = event["id"] if replay_pass == 0 else f"{event['id']}#{replay_pass}"
            on_event({**event, "id": event_id, "timestamp": second + offset})
            await asyncio.sleep(0)  # let other tasks run between events
        logger.info("Replay pass %d finished, starting again", replay_pass)
        offset += span
        replay_pass += 1
