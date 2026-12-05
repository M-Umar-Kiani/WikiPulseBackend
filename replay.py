"""Replay sample_events.jsonl in a loop, as if it were the live stream."""

import asyncio
import logging
import time
from collections.abc import Callable
from pathlib import Path

from cleaning import clean_lines

logger = logging.getLogger("wikipulse.replay")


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
