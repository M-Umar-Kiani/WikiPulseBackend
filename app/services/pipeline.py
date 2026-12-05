"""The main flow: read edits -> clean -> de-dup -> count -> push to browsers,
plus the vandalism checks and the two timed loops (stats every 1 s, summary every 30 s).

Messages sent to browsers (JSON):
    {"type": "edit",    "data": Edit}                         one per edit / new page
    {"type": "flag",    "data": Flag}                         for suspicious edits
    {"type": "summary", "data": Summary}                      every 30 s
    {"type": "stats",   "data": RollingStats.snapshot()}      every second
(Edit, Flag and Summary are described in core/models.py.)
"""

import asyncio
import json
import logging
import time
from collections import deque
from collections.abc import Coroutine

from app.config import (
    MAX_AI_IN_FLIGHT,
    RECENT_SIZE,
    REPLAY_FILE,
    REPLAY_SPEED,
    SOURCE,
    STATS_INTERVAL_SECONDS,
    SUMMARY_FIRST_DELAY_SECONDS,
    SUMMARY_INTERVAL_SECONDS,
)
from app.core.models import Edit, Flag, Summary
from app.core.parsing import Deduper, clean_event
from app.core.stats import COUNTED_TYPES, RollingStats
from app.services import summary, vandalism
from app.services.broadcaster import Hub
from app.sources.wikimedia import live_stream, replay

logger = logging.getLogger("wikipulse.pipeline")


class Pipeline:
    def __init__(self, hub: Hub) -> None:
        self.hub = hub
        self.stats = RollingStats()
        self.live_deduper = Deduper()
        self.recent_edits: deque[Edit] = deque(maxlen=RECENT_SIZE)  # newest first
        self.recent_flags: deque[Flag] = deque(maxlen=RECENT_SIZE)  # newest first
        self.current_summary: Summary = {"text": summary.WAITING, "source": "template", "at": time.time()}
        # Running vandalism checks. Keeping references stops them being garbage-collected.
        self.ai_tasks: set[asyncio.Task] = set()
        self.ai_in_flight = 0  # how many of them are waiting on the LLM

    # --- the source ---------------------------------------------------------

    def source(self) -> Coroutine:
        """The coroutine that feeds edits in, picked by WIKIPULSE_SOURCE."""
        if SOURCE == "live":
            return live_stream(self.handle_data)
        if SOURCE == "replay":
            return replay(REPLAY_FILE, REPLAY_SPEED, self.publish)
        raise ValueError(f"WIKIPULSE_SOURCE must be 'replay' or 'live', not {SOURCE!r}")

    def handle_data(self, data: str) -> None:
        """One SSE `data` payload from the live stream."""
        try:
            raw = json.loads(data)
        except json.JSONDecodeError as error:
            logger.warning("Skipping event that is not valid JSON: %s", error)
            return
        event = clean_event(raw) if isinstance(raw, dict) else None
        if event is None or not self.live_deduper.is_new(event["id"]):
            return
        self.publish(event)

    # --- each edit ----------------------------------------------------------

    def publish(self, event: Edit) -> None:
        """Take one clean event: count it, send it to browsers if it is an edit,
        and start a vandalism check if the rules find it suspicious."""
        self.stats.add(event)
        if event["type"] not in COUNTED_TYPES:
            return
        self.recent_edits.appendleft(event)
        self.hub.publish({"type": "edit", "data": event})
        if vandalism.heuristic_flags(event):
            # Over the LLM limit the edit is still flagged, just with the rules' reasons.
            use_llm = self.ai_in_flight < MAX_AI_IN_FLIGHT
            if use_llm:
                self.ai_in_flight += 1  # counted now, so a burst of edits can't pass the limit
            task = asyncio.create_task(self.check_vandalism(event, use_llm))
            self.ai_tasks.add(task)
            task.add_done_callback(self.ai_tasks.discard)

    async def check_vandalism(self, event: Edit, use_llm: bool) -> None:
        try:
            flag = await vandalism.assess(event, use_llm=use_llm)
        except Exception:
            logger.exception("Vandalism check failed for %s", event["id"])
            return
        finally:
            if use_llm:
                self.ai_in_flight -= 1
        if flag:
            self.recent_flags.appendleft(flag)
            self.hub.publish({"type": "flag", "data": flag})

    # --- stats and summary --------------------------------------------------

    def stats_message(self) -> dict:
        return {"type": "stats", "data": self.stats.snapshot()}

    async def refresh_summary(self) -> Summary:
        result = await summary.pulse_summary(self.stats.snapshot())
        self.current_summary = {**result, "at": time.time()}
        self.hub.publish({"type": "summary", "data": self.current_summary})
        return self.current_summary

    async def send_stats_forever(self) -> None:
        while True:
            await asyncio.sleep(STATS_INTERVAL_SECONDS)
            self.hub.publish(self.stats_message())

    async def send_summary_forever(self) -> None:
        await asyncio.sleep(SUMMARY_FIRST_DELAY_SECONDS)
        while True:
            try:
                await self.refresh_summary()
            except Exception:
                logger.exception("Pulse summary failed")
            await asyncio.sleep(SUMMARY_INTERVAL_SECONDS)

    # --- new browsers -------------------------------------------------------

    def hello_messages(self) -> list[dict]:
        """What a newly connected browser gets first. Oldest first, so the browser
        (which puts each new item on top) ends up with the newest on top."""
        messages = [{"type": "edit", "data": edit} for edit in reversed(self.recent_edits)]
        messages += [{"type": "flag", "data": flag} for flag in reversed(self.recent_flags)]
        messages.append({"type": "summary", "data": self.current_summary})
        messages.append(self.stats_message())
        return messages


# One shared copy, used by main.py (background tasks) and api/routes.py (endpoints).
hub = Hub()
pipeline = Pipeline(hub)
