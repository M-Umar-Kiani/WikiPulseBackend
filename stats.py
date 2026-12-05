"""Rolling statistics on event time.

"Now" is the newest event time seen so far, not the wall clock. This makes the numbers
the same in live mode, replay mode and tests, and handles events that arrive late:
a late event still counts if it is inside the window.
"""

from collections import Counter

COUNTED_TYPES = {"edit", "new"}


class RollingStats:
    def __init__(self, window_seconds: int = 300, top_n: int = 10, series_minutes: int = 10):
        self.window_seconds = window_seconds  # top pages and per-wiki counts
        self.top_n = top_n
        self.series_minutes = series_minutes  # per-minute series for the sparkline
        # Keep enough seconds for both the window and the series.
        self.keep_seconds = max(window_seconds, series_minutes * 60)
        self.latest: int | None = None
        self.total_seen = 0
        # second -> how many edits each (wiki, title) got in that second
        self._seconds: dict[int, Counter] = {}

    def add(self, event: dict) -> bool:
        """Count an event. Returns False if it is ignored (wrong type or too old to keep)."""
        if event.get("type") not in COUNTED_TYPES:
            return False
        second = event["timestamp"]
        if self.latest is not None and second <= self.latest - self.keep_seconds:
            return False
        self._seconds.setdefault(second, Counter())[(event["wiki"], event["title"])] += 1
        self.total_seen += 1
        if self.latest is None or second > self.latest:
            self.latest = second
            self._drop_old_seconds()
        return True

    def _drop_old_seconds(self) -> None:
        cutoff = self.latest - self.keep_seconds
        for second in [s for s in self._seconds if s <= cutoff]:
            del self._seconds[second]

    def _since(self, seconds: int):
        """(second, pages) pairs with event time in the last `seconds`: (latest - seconds, latest]."""
        cutoff = self.latest - seconds
        return ((second, pages) for second, pages in self._seconds.items() if second > cutoff)

    def edits_per_minute(self) -> int:
        """Edits with event time in the last 60 seconds."""
        if self.latest is None:
            return 0
        return sum(pages.total() for _, pages in self._since(60))

    def top_pages(self) -> list[dict]:
        """Most-edited pages in the window; ties sorted by wiki, then title."""
        if self.latest is None:
            return []
        totals: Counter = Counter()
        for _, pages in self._since(self.window_seconds):
            totals.update(pages)
        ranked = sorted(totals.items(), key=lambda item: (-item[1], item[0][0], item[0][1]))
        return [
            {"wiki": wiki, "title": title, "count": count}
            for (wiki, title), count in ranked[: self.top_n]
        ]

    def per_minute_series(self) -> list[dict]:
        """Edit counts for each of the last `series_minutes` whole minutes, oldest first."""
        if self.latest is None:
            return []
        end_minute = self.latest // 60
        buckets: Counter = Counter()
        for second, pages in self._since(self.series_minutes * 60):
            buckets[second // 60] += pages.total()
        return [
            {"minute": minute * 60, "edits": buckets.get(minute, 0)}
            for minute in range(end_minute - self.series_minutes + 1, end_minute + 1)
        ]

    def wiki_counts(self) -> dict[str, int]:
        """Edits per wiki in the window, busiest first (fills the wiki filter)."""
        if self.latest is None:
            return {}
        counts: Counter = Counter()
        for _, pages in self._since(self.window_seconds):
            for (wiki, _title), count in pages.items():
                counts[wiki] += count
        return dict(counts.most_common())

    def snapshot(self) -> dict:
        return {
            "as_of": self.latest,
            "edits_per_minute": self.edits_per_minute(),
            "top_pages": self.top_pages(),
            "series": self.per_minute_series(),
            "wikis": self.wiki_counts(),
            "total_seen": self.total_seen,
            "window_seconds": self.window_seconds,
        }
