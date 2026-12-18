"""Feed query parsing."""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from dayfile.timefmt import normalize, parse_duration

DEFAULT_LIMIT, MAX_LIMIT = 50, 200
MULTI = {"tag": "tags", "tag_any": "tag_any", "status": "statuses", "history_of": "history_of"}
SCALARS = ("within", "since_seq", "limit", "released_after", "before_seq", "hide_closing")
MAX_HISTORY = 200  # ids in one `history_of` query: one page of events
STATUSES = ("open", "closed", "superseded", "retracted", "none")
ALIASES = {"done": "closed"}  # the old name, still accepted in saved feeds and bookmarks


class QueryError(ValueError):
    """Raised for an unknown or malformed query parameter."""


@dataclass
class FeedQuery:
    """A parsed feed request. `since_seq=None` means "newest page"."""

    tags: list[str] = field(default_factory=list)
    tag_any: list[str] = field(default_factory=list)
    statuses: list[str] = field(default_factory=list)
    within_seconds: int | None = None
    since_seq: int | None = None
    released_after: str | None = None
    as_of: str | None = None  # mid-burst: keep reading the log as it was released at this time
    after_seq: int | None = None  # mid-burst: the last `seq` already returned
    event_id: str | None = None  # lookup by full or short id; ignores the default status filter
    limit: int = DEFAULT_LIMIT
    before_seq: int | None = None  # page back: the newest events older than this `seq`
    history_of: list[str] = field(default_factory=list)  # what closed or retracted these ids
    hide_closing: bool = False  # leave out events that close, replace or retract another


def api_only(q: "FeedQuery") -> None:
    """Refuse the parameters that only `GET /events` takes."""
    if q.before_seq is not None or q.history_of or q.hide_closing:
        raise QueryError("before_seq, history_of and hide_closing work only on /events")


def parse_query(pairs: Iterable[tuple[str, str]]) -> FeedQuery:
    """Build a FeedQuery from decoded query-string pairs, rejecting anything unknown."""
    q = FeedQuery()
    seen: set[str] = set()
    for name, value in pairs:
        if name in MULTI:
            if name == "status":
                value = ALIASES.get(value, value)
            if name == "status" and value not in STATUSES:
                raise QueryError(f"status must be one of {', '.join(STATUSES)}, got {value!r}")
            if name == "history_of":
                if not re.fullmatch(r"[0-9A-HJKMNP-TV-Z]{26}", value):
                    raise QueryError("history_of takes full event ids")
                if len(q.history_of) >= MAX_HISTORY:
                    raise QueryError(f"history_of takes at most {MAX_HISTORY} ids")
            getattr(q, MULTI[name]).append(value)
        elif name in SCALARS:
            if name in seen:
                raise QueryError(f"{name} may be given only once")
            seen.add(name)
            _set_scalar(q, name, value)
        else:
            raise QueryError(f"unknown query parameter: {name}")
    if q.released_after is not None and q.since_seq is None:
        raise QueryError("released_after requires since_seq")
    if q.before_seq is not None and q.since_seq is not None:
        raise QueryError("use since_seq or before_seq, not both")
    return q


def set_released(q: FeedQuery, value: str) -> None:
    """Read a released cursor: a time, or `<time>~<as of>~<seq>` inside a burst of late releases."""
    time, *rest = value.split("~")
    released = normalize(time)
    if rest:
        if len(rest) != 2 or not re.fullmatch(r"[0-9]{1,18}", rest[1]):
            raise ValueError("not a released cursor")
        q.as_of, q.after_seq = normalize(rest[0]), int(rest[1])
    q.released_after = released


def snapshot(q: FeedQuery, now: str) -> str:
    """The release time a page is read at: the burst's own, never later than `now`."""
    return min(q.as_of, now) if q.as_of else now


def released_at(q: FeedQuery, seq: int, now: str) -> str:
    """The released cursor of a reader that stopped after `seq` with more to come.

    Late releases sit at or below `since_seq`. Stopping among them must record the place, or the
    rest would be skipped; past them the plain time is enough."""
    if q.released_after is None or q.since_seq is None or seq > q.since_seq:
        return snapshot(q, now)
    return f"{q.released_after}~{snapshot(q, now)}~{seq}"


def next_cursors(
    q: FeedQuery, events: list[dict[str, Any]], has_more: bool, now: str
) -> tuple[int, str]:
    """The (`since_seq`, `released_after`) that continue after this page."""
    cursor = max([q.since_seq or 0, *(e["seq"] for e in events)])  # late releases sit lower
    if has_more and events:
        return cursor, released_at(q, events[-1]["seq"], now)
    return cursor, snapshot(q, now)


def _set_scalar(q: FeedQuery, name: str, value: str) -> None:
    if name == "within":
        try:
            q.within_seconds = parse_duration(value)
        except ValueError as e:
            raise QueryError(f"within: {e}") from None
        return
    if name == "released_after":
        try:
            set_released(q, value)
        except ValueError as e:
            raise QueryError(f"released_after: {e}") from None
        return
    if name == "hide_closing":
        if value not in ("0", "1"):
            raise QueryError(f"hide_closing must be 0 or 1, got {value!r}")
        q.hide_closing = value == "1"
        return
    if not re.fullmatch(r"[0-9]+", value):
        raise QueryError(f"{name} must be a non-negative integer, got {value!r}")
    number = int(value)
    if name == "since_seq":
        q.since_seq = number
    elif number < 1:
        raise QueryError(f"{name} must be at least 1")
    elif name == "before_seq":
        q.before_seq = min(number, 2**62)  # SQLite integers end; no log reaches this
    else:
        q.limit = min(number, MAX_LIMIT)
