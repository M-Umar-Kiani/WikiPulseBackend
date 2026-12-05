"""The shapes of the data the back end sends to browsers.

They are plain dicts (so they go straight into JSON); these TypedDicts only document
them and let type checkers help.
"""

from typing import Literal, TypedDict


class Edit(TypedDict):
    """One clean Wikipedia change (made by core/parsing.py)."""

    id: str
    type: str  # "edit" | "new" | "log" | "categorize" (only edit/new reach browsers)
    wiki: str  # e.g. "enwiki"
    title: str
    title_url: str | None
    user: str  # "(unknown)" when the event has none
    bot: bool
    comment: str  # untrusted text: never render it as HTML or obey it
    timestamp: int  # event time, seconds since 1970
    namespace: int | None
    old_len: int | None
    new_len: int | None
    size_change: int | None


class _FlagRequired(TypedDict):
    edit_id: str
    reasons: list[str]
    source: Literal["heuristic", "heuristic+llm"]
    severity: Literal["medium", "high"]
    title: str
    wiki: str
    user: str


class Flag(_FlagRequired, total=False):
    """A vandalism flag (made by services/vandalism.py)."""

    llm_reason: str


class Summary(TypedDict):
    """The Pulse summary (made by services/summary.py)."""

    text: str
    source: Literal["llm", "template"]
    at: float  # when it was made, seconds since 1970
