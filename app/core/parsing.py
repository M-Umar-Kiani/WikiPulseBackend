"""Turn raw recent-change events into small, clean edit dicts, and drop duplicates.

A clean event (see Edit in models.py) looks like:
    {"id": str, "type": "edit", "wiki": "enwiki", "title": "Mars", "title_url": str | None,
     "user": "Someone", "bot": False, "comment": "", "timestamp": 1794996000 (seconds),
     "namespace": 0, "old_len": 1000 | None, "new_len": 1202 | None, "size_change": 202 | None}
"""

import json
from collections import Counter, OrderedDict
from collections.abc import Iterable
from datetime import datetime

UNKNOWN_USER = "(unknown)"
# A timestamp above this is in milliseconds: in seconds it would be the year 5138.
MILLISECONDS_THRESHOLD = 10**11


def parse_line(line: str) -> dict | None:
    """Parse one JSON line. Returns None for blank lines, bad JSON or non-objects."""
    line = line.strip()
    if not line:
        return None
    try:
        data = json.loads(line)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _text(value) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _timestamp(raw: dict, meta: dict) -> int | None:
    """Event time in seconds: `timestamp` (seconds or milliseconds), else `meta.dt`."""
    value = raw.get("timestamp")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        seconds = int(value)
        return seconds // 1000 if seconds > MILLISECONDS_THRESHOLD else seconds
    dt = meta.get("dt")
    if isinstance(dt, str):
        try:
            return int(datetime.fromisoformat(dt.replace("Z", "+00:00")).timestamp())
        except ValueError:
            return None
    return None


def clean_event(raw: dict) -> dict | None:
    """Return a clean event, or None if it cannot be used (no title, wiki or time)."""
    meta = raw.get("meta") if isinstance(raw.get("meta"), dict) else {}
    if meta.get("domain") == "canary":  # Wikimedia's internal test events
        return None

    title = _text(raw.get("title"))
    wiki = _text(raw.get("wiki"))
    timestamp = _timestamp(raw, meta)
    if title is None or wiki is None or timestamp is None:
        return None

    length = raw.get("length") if isinstance(raw.get("length"), dict) else {}
    old = length.get("old") if isinstance(length.get("old"), int) else None
    new = length.get("new") if isinstance(length.get("new"), int) else None
    size_change = new - old if old is not None and new is not None else None

    event_id = meta.get("id") or raw.get("id")
    return {
        "id": str(event_id) if event_id is not None else f"{wiki}:{title}:{timestamp}",
        "type": raw.get("type") if isinstance(raw.get("type"), str) else "",
        "wiki": wiki,
        "title": title,
        "title_url": raw.get("title_url") if isinstance(raw.get("title_url"), str) else None,
        "user": _text(raw.get("user")) or UNKNOWN_USER,
        "bot": raw.get("bot") is True,
        "comment": raw.get("comment") if isinstance(raw.get("comment"), str) else "",
        "timestamp": timestamp,
        "namespace": raw.get("namespace") if isinstance(raw.get("namespace"), int) else None,
        "old_len": old,
        "new_len": new,
        "size_change": size_change,
    }


class Deduper:
    """Remembers the last `max_size` event ids and says whether an id is new."""

    def __init__(self, max_size: int = 10_000):
        self.max_size = max_size
        self._seen: OrderedDict[str, None] = OrderedDict()

    def is_new(self, event_id: str) -> bool:
        if event_id in self._seen:
            self._seen.move_to_end(event_id)
            return False
        self._seen[event_id] = None
        if len(self._seen) > self.max_size:
            self._seen.popitem(last=False)
        return True


def clean_lines(lines: Iterable[str]) -> tuple[list[dict], Counter]:
    """Clean a JSONL file's lines. Returns the clean events (in file order) and counts
    of what was kept and dropped: kept, bad_json, invalid, duplicate."""
    deduper = Deduper(max_size=1_000_000)
    events: list[dict] = []
    counts: Counter = Counter()
    for line in lines:
        if not line.strip():
            continue
        raw = parse_line(line)
        if raw is None:
            counts["bad_json"] += 1
            continue
        event = clean_event(raw)
        if event is None:
            counts["invalid"] += 1
            continue
        if not deduper.is_new(event["id"]):
            counts["duplicate"] += 1
            continue
        events.append(event)
        counts["kept"] += 1
    return events, counts
