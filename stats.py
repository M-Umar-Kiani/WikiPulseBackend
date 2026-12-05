"""Rolling statistics on event time.

"Now" is the newest event time seen so far, not the wall clock. This makes the numbers
the same in live mode, replay mode and tests, and handles events that arrive late:
a late event still counts if it is inside the window.
"""

from collections import Counter

COUNTED_TYPES = {"edit", "new"}


class RollingStats:
    def __init__(self, window_seconds: int = 300, top_n: int = 10):
        self.window_seconds = window_seconds
        self.top_n = top_n
        self.latest: int | None = None
        # second -> how many edits each (wiki, title) got in that second
        self._seconds: dict[int, Counter] = {}

    def add(self, event: dict) -> bool:
        """Count an event. Returns False if it is ignored (wrong type or too old)."""
        if event.get("type") not in COUNTED_TYPES:
            return False
        second = event["timestamp"]
        if self.latest is not None and second <= self.latest - self.window_seconds:
            return False
        self._seconds.setdefault(second, Counter())[(event["wiki"], event["title"])] += 1
        if self.latest is None or second > self.latest:
            self.latest = second
            self._drop_old_seconds()
        return True

    def _drop_old_seconds(self) -> None:
        cutoff = self.latest - self.window_seconds
        for second in [s for s in self._seconds if s <= cutoff]:
            del self._seconds[second]

    def edits_per_minute(self) -> int:
        """Edits with event time in the last 60 seconds: (latest - 60, latest]."""
        if self.latest is None:
            return 0
        cutoff = self.latest - 60
        return sum(pages.total() for second, pages in self._seconds.items() if second > cutoff)

    def top_pages(self) -> list[dict]:
        """Most-edited pages in the window; ties sorted by wiki, then title."""
        totals: Counter = Counter()
        for pages in self._seconds.values():
            totals.update(pages)
        ranked = sorted(totals.items(), key=lambda item: (-item[1], item[0][0], item[0][1]))
        return [
            {"wiki": wiki, "title": title, "count": count}
            for (wiki, title), count in ranked[: self.top_n]
        ]

    def snapshot(self) -> dict:
        return {
            "as_of": self.latest,
            "edits_per_minute": self.edits_per_minute(),
            "top_pages": self.top_pages(),
            "window_seconds": self.window_seconds,
        }
