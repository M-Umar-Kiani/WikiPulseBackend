from pathlib import Path

from cleaning import clean_lines
from stats import RollingStats

SAMPLE = Path(__file__).resolve().parent.parent / "sample_events.jsonl"


def edit(second, title="Mars", wiki="enwiki", type="edit"):
    return {"type": type, "wiki": wiki, "title": title, "timestamp": second}


def test_empty_stats():
    assert RollingStats().snapshot() == {
        "as_of": None,
        "edits_per_minute": 0,
        "top_pages": [],
        "window_seconds": 300,
    }


def test_only_edit_and_new_are_counted():
    stats = RollingStats()
    assert stats.add(edit(100, type="edit"))
    assert stats.add(edit(100, type="new"))
    assert not stats.add(edit(100, type="log"))
    assert not stats.add(edit(100, type="categorize"))
    assert stats.edits_per_minute() == 2


def test_edits_per_minute_uses_the_last_60_seconds_of_event_time():
    stats = RollingStats()
    stats.add(edit(1000))  # 60 s before the newest event: outside
    stats.add(edit(1001))  # 59 s before: inside
    stats.add(edit(1060))
    assert stats.latest == 1060
    assert stats.edits_per_minute() == 2


def test_late_event_inside_the_window_is_counted():
    stats = RollingStats()
    stats.add(edit(1100))
    assert stats.add(edit(1050))  # arrived late, still in the last minute
    assert stats.edits_per_minute() == 2
    assert stats.latest == 1100


def test_event_older_than_the_window_is_ignored():
    stats = RollingStats()
    stats.add(edit(1000))
    assert not stats.add(edit(700))  # exactly 300 s old
    assert stats.top_pages() == [{"wiki": "enwiki", "title": "Mars", "count": 1}]


def test_old_seconds_leave_the_top_pages():
    stats = RollingStats()
    stats.add(edit(1000, title="Old"))
    stats.add(edit(1299, title="New"))
    assert [page["title"] for page in stats.top_pages()] == ["New", "Old"]
    stats.add(edit(1300, title="New"))  # "Old" is now 300 s old
    assert stats.top_pages() == [{"wiki": "enwiki", "title": "New", "count": 2}]


def test_top_pages_are_ranked_and_limited_to_ten():
    stats = RollingStats()
    for number in range(12):
        for _ in range(number + 1):
            stats.add(edit(500, title=f"Page {number:02}"))
    top = stats.top_pages()
    assert len(top) == 10
    assert top[0] == {"wiki": "enwiki", "title": "Page 11", "count": 12}
    assert top[-1] == {"wiki": "enwiki", "title": "Page 02", "count": 3}


def test_same_title_on_different_wikis_counts_separately_and_ties_sort_by_name():
    stats = RollingStats()
    stats.add(edit(500, wiki="frwiki", title="Paris"))
    stats.add(edit(500, wiki="enwiki", title="Paris"))
    stats.add(edit(500, wiki="enwiki", title="Berlin"))
    assert stats.top_pages() == [
        {"wiki": "enwiki", "title": "Berlin", "count": 1},
        {"wiki": "enwiki", "title": "Paris", "count": 1},
        {"wiki": "frwiki", "title": "Paris", "count": 1},
    ]


def test_full_sample_file():
    # Expected numbers come from a separate script, not from this code.
    with SAMPLE.open(encoding="utf-8") as file:
        events, _ = clean_lines(file)
    stats = RollingStats()
    for event in events:
        stats.add(event)

    assert stats.latest == 1794996719
    assert stats.edits_per_minute() == 96
    assert [(page["title"], page["count"]) for page in stats.top_pages()] == [
        ("Artificial intelligence", 51),
        ("2026 FIFA World Cup", 37),
        ("Climate change", 31),
        ("London", 28),
        ("Quantum computing", 26),
        ("Mars", 24),
        ("Machine learning", 22),
        ("Solar energy", 19),
        ("Olympic Games", 17),
        ("Renewable energy", 17),
    ]
