"""MCP server (stdio) that lets an AI assistant read and write a dayfile log over its API."""

import asyncio
import functools
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Awaitable, Callable
from typing import Any

from dayfile.chart import svg_problem

Request = Callable[[str, str, Any], Awaitable[tuple[int, Any]]]  # method, path and query, body

TOKEN_VARS = ("DAYFILE_READ_TOKEN", "DAYFILE_WRITE_TOKEN")
SUGGESTION_TAG = "suggestion"
MAX_WAIT = 10  # seconds; below the 15 second timeout of http_request

INSTRUCTIONS = (
    "dayfile is an append-only event log. Events are never edited: to finish a to-do, close it; "
    "to-dos are events tagged `todo`. Read with list_events, write with add_event. "
    "A silent source shows up as an open to-do tagged `heartbeat`; list_events with "
    "tags=['heartbeat'] and status='open' says what has gone quiet. "
    "To follow the log, call new_events with the cursor it last returned; to offer the user "
    "a next step for an event, call suggest (one per event; it never creates a to-do)."
)


class DayfileError(Exception):
    """The log refused or could not be reached; the message goes back to the assistant."""


def _version() -> str:
    """The installed dayfile version, for the MCP handshake."""
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("dayfile")
    except PackageNotFoundError:
        return ""


def http_request(url: str, read_token: str | None, write_token: str | None) -> Request:
    """Return a requester for the dayfile API at `url`: reads use one token, writes the other."""

    def blocking(method: str, path: str, body: Any) -> tuple[int, Any]:
        headers = {"Accept": "application/json"}
        token = read_token if method == "GET" else write_token
        if token:
            headers["Authorization"] = f"Bearer {token}"
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url.rstrip("/") + path, data, headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.status, json.load(resp)
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.load(e)
            except ValueError:
                return e.code, {"error": e.reason}
        except OSError as e:
            raise DayfileError(f"cannot reach {url}: {e}") from e

    async def call(method: str, path: str, body: Any = None) -> tuple[int, Any]:
        return await asyncio.to_thread(blocking, method, path, body)

    return call


def _ok(status: int, body: Any) -> Any:
    if status >= 400:
        message = body.get("error", body) if isinstance(body, dict) else body
        hint = (
            " (reads need DAYFILE_READ_TOKEN, writes DAYFILE_WRITE_TOKEN)"
            if status in (401, 403)
            else ""
        )
        raise DayfileError(f"{status}: {message}{hint}")
    return body


async def list_events(
    request: Request,
    tags: list[str],
    status: str | None,
    within: str | None,
    limit: int,
    before_seq: int | None = None,
) -> list[dict[str, Any]]:
    """Newest events first, filtered by tags (all must match), status and recency."""
    query = [("tag", t) for t in tags[:5]] + [("limit", str(max(1, min(limit, 100))))]
    if status:
        query.append(("status", status))
    if within:
        query.append(("within", within))
    if before_seq is not None:
        query.append(("before_seq", str(before_seq)))
    body = _ok(*await request("GET", "/events?" + urllib.parse.urlencode(query), None))
    return body["events"][::-1]  # the API answers oldest first


async def get_event(request: Request, event_id: str) -> dict[str, Any]:
    """One event by id."""
    return _ok(*await request("GET", "/events/" + urllib.parse.quote(event_id, safe=""), None))


async def add_event(
    request: Request,
    title: str,
    body: str | None,
    tags: list[str],
    todo: bool,
    urgency: int,
    due: str | None,
    visible_at: str | None = None,
    expires_at: str | None = None,
    chart_svg: str | None = None,
    source_ref: str | None = None,
) -> dict[str, Any]:
    """Append an event; `todo` or `due` makes it a to-do; a bad `chart_svg` is refused."""
    problem = svg_problem(chart_svg) if chart_svg is not None else None
    if problem:
        raise DayfileError(problem)
    event: dict[str, Any] = {"specversion": "dayfile/1", "title": title}
    all_tags = [*tags, "todo"] if (todo or due) and "todo" not in tags else tags
    payload = {k: v for k, v in {"due": due, "chart_svg": chart_svg}.items() if v}
    optional = {
        "body": body,
        "tags": all_tags,
        "urgency": urgency,
        "payload": payload,
        "visible_at": visible_at,
        "expires_at": expires_at,
        "source": {"ref": source_ref} if source_ref else None,
    }
    event.update({k: v for k, v in optional.items() if v})
    stored = _ok(*await request("POST", "/events", [event]))
    return stored[0] if isinstance(stored, list) else stored


async def _refer(
    request: Request,
    rel: str,
    event_id: str,
    note: str | None = None,
    tags: list[str] | None = None,
) -> dict[str, Any]:
    """Append an event that points at `event_id`; its title is inherited from the target."""
    event: dict[str, Any] = {"specversion": "dayfile/1", "refs": [{"rel": rel, "id": event_id}]}
    if note:
        event["body"] = note
    if tags:
        event["tags"] = tags
    stored = _ok(*await request("POST", "/events", [event]))
    return stored[0] if isinstance(stored, list) else stored


async def new_events(
    request: Request,
    since_seq: int,
    released_after: str | None,
    limit: int,
    tags: list[str] | None = None,
    wait: int = 0,
) -> dict[str, Any]:
    """Events after log position `since_seq`, oldest first, with the cursors to pass next time."""
    query = [("since_seq", str(max(0, since_seq))), ("limit", str(max(1, min(limit, 100))))]
    if released_after:
        query.append(("released_after", released_after))
    query += [("tag", t) for t in (tags or [])[:5]]
    if wait > 0:
        query.append(("wait", str(min(wait, MAX_WAIT))))
    body = _ok(*await request("GET", "/events?" + urllib.parse.urlencode(query), None))
    return {k: body.get(k) for k in ("events", "cursor", "released_cursor")}


NO_SUGGESTIONS_ON = frozenset({SUGGESTION_TAG, "dayfile-admin", "heartbeat"})
STATE_RELS = frozenset({"completes", "retracts", "supersedes"})


def suggestable(event: dict[str, Any]) -> str | None:
    """Why `event` takes no suggestion (a suggestion, housekeeping, or a state change), or None."""
    if hit := NO_SUGGESTIONS_ON.intersection(event.get("tags") or []):
        return f"events tagged {sorted(hit)[0]!r} take no suggestions"
    if any(r.get("rel") in STATE_RELS for r in event.get("refs") or []):
        return "closing, retracting and superseding events take no suggestions"
    return None


async def suggest(request: Request, event_id: str, title: str, body: str | None) -> dict[str, Any]:
    """Append one suggestion replying to `event_id`; a second for the same event is a no-op."""
    target = await get_event(request, event_id)
    if reason := suggestable(target):
        raise DayfileError(reason)
    event: dict[str, Any] = {
        "specversion": "dayfile/1",
        "title": title,
        "tags": [SUGGESTION_TAG],
        "refs": [{"rel": "replies-to", "id": target["id"]}],
        "source": {"ref": f"suggest:{target['id']}"},
    }
    if body:
        event["body"] = body
    status, stored = await request("POST", "/events", [event])
    stored = _ok(status, stored)
    return {"suggestion": stored[0] if isinstance(stored, list) else stored, "new": status == 201}


async def close_todo(
    request: Request, event_id: str, note: str | None = None, tags: list[str] | None = None
) -> dict[str, Any]:
    """Close a to-do by appending an event that completes it; `note` says why."""
    return await _refer(request, "completes", event_id, note, tags)


async def retract_event(
    request: Request, event_id: str, note: str | None = None, tags: list[str] | None = None
) -> dict[str, Any]:
    """Retract an event (or undo a close) by appending an event that retracts it."""
    return await _refer(request, "retracts", event_id, note, tags)


def unknown_fields(tool: str, arguments: dict[str, Any], schema: dict[str, Any]) -> str | None:
    """Return a refusal naming the arguments `schema` does not list, or None if there are none."""
    known = sorted(schema.get("properties", {}))
    extra = sorted(set(arguments) - set(known))
    if not extra:
        return None
    noun = "field" if len(extra) == 1 else "fields"
    return (
        f"{tool} has no {noun} {', '.join(extra)}; nothing was done. "
        f"Its fields are: {', '.join(known)}."
    )


def build_server(request: Request) -> Any:
    """Create the MCP server with its seven tools bound to `request`."""
    from mcp.server.mcpserver import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError
    from mcp.types import ToolAnnotations

    class StrictServer(MCPServer):
        """Refuses a call that names a field its tool does not have, instead of dropping it."""

        async def call_tool(self, name: str, arguments: dict[str, Any], context: Any = None) -> Any:
            tool = self._tool_manager.get_tool(name)
            if tool is not None:
                problem = unknown_fields(name, arguments, tool.parameters)
                if problem:
                    raise ToolError(problem)
            return await super().call_tool(name, arguments, context)

    server = StrictServer("dayfile", instructions=INSTRUCTIONS, version=_version())

    def guarded(fn: Callable[..., Any]) -> Callable[..., Any]:
        """Show the assistant a refusal's message instead of a generic crash."""

        @functools.wraps(fn)
        async def run(*args: Any, **kwargs: Any) -> Any:
            try:
                return await fn(*args, **kwargs)
            except DayfileError as e:
                raise ToolError(str(e)) from e

        return run

    read_only = ToolAnnotations(readOnlyHint=True)

    @server.tool(annotations=read_only)
    @guarded
    async def dayfile_list_events(
        tags: list[str] | None = None,
        status: str | None = None,
        within: str | None = None,
        limit: int = 20,
        before_seq: int | None = None,
    ) -> list[dict[str, Any]]:
        """List events, newest first. `tags`: all must match (max 5). `status`: open, closed,
        superseded, retracted or none (to-dos are open until closed). `within`: e.g. 7d or 12h.
        For older events pass `before_seq`: the lowest `seq` of the previous answer."""
        return await list_events(request, tags or [], status, within, limit, before_seq)

    @server.tool(annotations=read_only)
    @guarded
    async def dayfile_get_event(id: str) -> dict[str, Any]:
        """Get one event by its id (the full id or its last 6 or more characters)."""
        return await get_event(request, id)

    @server.tool(annotations=read_only)
    @guarded
    async def dayfile_new_events(
        since_seq: int = 0,
        released_after: str | None = None,
        limit: int = 50,
        tags: list[str] | None = None,
        wait: int = 0,
    ) -> dict[str, Any]:
        """Events added after log position `since_seq`, oldest first (0 starts at the beginning).
        Returns `events`, `cursor` and `released_cursor`: pass them back as `since_seq` and
        `released_after` next time to see each event exactly once, including ones released late.
        `tags`: all must match (max 5). `wait`: if nothing is new, wait up to this many seconds
        (at most 10) and answer as soon as something arrives."""
        return await new_events(request, since_seq, released_after, limit, tags, wait)

    @server.tool()
    @guarded
    async def dayfile_suggest(event_id: str, title: str, body: str | None = None) -> dict[str, Any]:
        """Offer the user one next step for an event: a short `title` (what to do) and an optional
        `body` (why). It is stored tagged `suggestion`, linked to the event, and is never a to-do;
        the user decides. One per event: suggesting again for the same event returns the first one
        (`new` is false). Events that are suggestions, housekeeping or closing steps are refused."""
        return await suggest(request, event_id, title, body)

    @server.tool()
    @guarded
    async def dayfile_add_event(
        title: str,
        body: str | None = None,
        tags: list[str] | None = None,
        todo: bool = False,
        urgency: int = 0,
        due: str | None = None,
        visible_at: str | None = None,
        expires_at: str | None = None,
        chart_svg: str | None = None,
        source_ref: str | None = None,
    ) -> dict[str, Any]:
        """Append an event to the log. Set `todo` for something to be done later, `due` (a date
        such as 2026-12-01) to give it a deadline, `urgency` 0 to 3 for how loudly to notify.
        `visible_at` schedules it: it stays hidden from every read until then. `expires_at` drops
        it from reads after then. Both are ISO 8601 with the user's UTC offset or Z, such as
        2026-12-04T09:00:00+02:00. Keep the returned id of a scheduled event: it cannot be listed
        before its time, but it can be retracted by that id. `chart_svg` attaches a chart the web
        Log draws under the text: a plain SVG with xmlns="http://www.w3.org/2000/svg", under 30,000
        characters, a <desc> saying what it shows, and colors set as attributes (fill="#4f7cac").
        No script, style, image, use, foreignObject, links, event handlers or external URLs; one
        that breaks these rules is refused with the reason. Keep the numbers in `body` too: feeds
        show only the text. `source_ref` is your own id for the item (e.g. retail-2026-11):
        posting again with the same one returns the first event instead of adding a copy. There
        are no other fields; a call with any other field is refused."""
        return await add_event(
            request,
            title,
            body,
            tags or [],
            todo,
            urgency,
            due,
            visible_at,
            expires_at,
            chart_svg,
            source_ref,
        )

    @server.tool()
    @guarded
    async def dayfile_close_todo(
        id: str, note: str | None = None, tags: list[str] | None = None
    ) -> dict[str, Any]:
        """Close an open to-do by id (the full id or its last 6 or more characters). Nothing is
        deleted; a closing event is appended. `note` says why it was closed and is shown with
        the closing step; `tags` label the closing event (not `todo`), e.g. ['reviewed']."""
        return await close_todo(request, id, note, tags)

    @server.tool()
    @guarded
    async def dayfile_retract_event(
        id: str, note: str | None = None, tags: list[str] | None = None
    ) -> dict[str, Any]:
        """Retract an event that was a mistake, by id (the full id or its last 6 or more
        characters). Nothing is deleted; a retracting event is appended. Retracting a closing
        event reopens its target. `note` says why; `tags` label the retracting event."""
        return await retract_event(request, id, note, tags)

    for tool in server._tool_manager.list_tools():
        tool.parameters["additionalProperties"] = False  # tell clients what the check enforces
    return server


def main() -> int:
    """Run on stdio, configured by DAYFILE_URL, DAYFILE_READ_TOKEN and DAYFILE_WRITE_TOKEN."""
    url = os.environ.get("DAYFILE_URL", "http://127.0.0.1:8000")
    read, write = (os.environ.get(n, "").strip() or None for n in TOKEN_VARS)
    request = http_request(url, read, write)
    build_server(request).run("stdio")
    return 0
