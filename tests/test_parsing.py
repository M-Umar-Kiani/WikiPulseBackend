from pathlib import Path

import pytest

from app.core.parsing import UNKNOWN_USER, Deduper, clean_event, clean_lines, parse_line

SAMPLE = Path(__file__).resolve().parent.parent / "sample_events.jsonl"


def raw_event(**changes):
    event = {
        "meta": {"id": "abc-1", "dt": "2026-11-18T10:00:00Z", "domain": "en.wikipedia.org"},
        "id": 1,
        "type": "edit",
        "namespace": 0,
        "title": "Mars",
        "title_url": "https://en.wikipedia.org/wiki/Mars",
        "comment": "Fixed a typo",
        "timestamp": 1794996000,
        "user": "Someone",
        "bot": False,
        "wiki": "enwiki",
        "length": {"old": 100, "new": 150},
    }
    event.update(changes)
    return {key: value for key, value in event.items() if value is not ...}


# --- parse_line ---

@pytest.mark.parametrize("line", ["", "   \r\n", "{not json", '{"a": 1', "[1, 2]", "42"])
def test_parse_line_rejects_blank_bad_and_non_object_lines(line):
    assert parse_line(line) is None


def test_parse_line_accepts_crlf_line():
    assert parse_line('{"a": 1}\r\n') == {"a": 1}


# --- clean_event ---

def test_clean_event_keeps_the_useful_fields():
    assert clean_event(raw_event()) == {
        "id": "abc-1",
        "type": "edit",
        "wiki": "enwiki",
        "title": "Mars",
        "title_url": "https://en.wikipedia.org/wiki/Mars",
        "user": "Someone",
        "bot": False,
        "comment": "Fixed a typo",
        "timestamp": 1794996000,
        "namespace": 0,
        "old_len": 100,
        "new_len": 150,
        "size_change": 50,
    }


def test_millisecond_timestamp_becomes_seconds():
    assert clean_event(raw_event(timestamp=1794996015000))["timestamp"] == 1794996015


def test_missing_timestamp_falls_back_to_meta_dt():
    event = clean_event(raw_event(timestamp=None))
    assert event["timestamp"] == 1794996000  # 2026-11-18T10:00:00Z


def test_event_without_any_time_is_dropped():
    assert clean_event(raw_event(timestamp=None, meta={"id": "x"})) is None


@pytest.mark.parametrize("title", [..., None, "", "   ", 123])
def test_missing_or_blank_title_is_dropped(title):
    assert clean_event(raw_event(title=title)) is None


@pytest.mark.parametrize("wiki", [..., None, ""])
def test_missing_wiki_is_dropped(wiki):
    assert clean_event(raw_event(wiki=wiki)) is None


@pytest.mark.parametrize("user", [..., None, ""])
def test_missing_user_becomes_unknown(user):
    assert clean_event(raw_event(user=user))["user"] == UNKNOWN_USER


def test_missing_bot_and_comment_get_safe_defaults():
    event = clean_event(raw_event(bot=..., comment=None))
    assert event["bot"] is False
    assert event["comment"] == ""


def test_missing_length_gives_unknown_size_change():
    assert clean_event(raw_event(length=None))["size_change"] is None


def test_missing_meta_uses_top_level_id():
    event = clean_event(raw_event(meta=...))
    assert event["id"] == "1"
    assert event["timestamp"] == 1794996000


def test_canary_events_are_dropped():
    meta = {"id": "c", "dt": "2026-11-18T10:00:00Z", "domain": "canary"}
    assert clean_event(raw_event(meta=meta)) is None


# --- Deduper ---

def test_deduper_spots_repeats():
    deduper = Deduper()
    assert deduper.is_new("a") is True
    assert deduper.is_new("b") is True
    assert deduper.is_new("a") is False


def test_deduper_forgets_the_oldest_ids_when_full():
    deduper = Deduper(max_size=2)
    for event_id in ("a", "b", "c"):
        deduper.is_new(event_id)
    assert deduper.is_new("a") is True  # "a" was pushed out
    assert deduper.is_new("c") is False


# --- the real sample file ---

@pytest.fixture(scope="module")
def sample():
    with SAMPLE.open(encoding="utf-8") as file:
        return clean_lines(file)


def test_sample_counts(sample):
    # Expected numbers come from a separate script, not from this code.
    events, counts = sample
    assert counts == {"kept": 1965, "bad_json": 1, "invalid": 4, "duplicate": 30}
    assert len(events) == 1965


def test_sample_has_no_duplicates_or_bad_values(sample):
    events, _ = sample
    assert len({event["id"] for event in events}) == len(events)
    assert all(1794996000 <= event["timestamp"] <= 1794996719 for event in events)
    assert all(event["title"] and event["wiki"] and event["user"] for event in events)
    assert sum(event["user"] == UNKNOWN_USER for event in events) == 2


def test_sample_keeps_non_ascii_text(sample):
    events, _ = sample
    assert any("café" in event["comment"] for event in events)
