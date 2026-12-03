"""The CLI's client side: HTTP to a dayfile server, and printing events. Standard library only."""

import json
import os
import unicodedata
import urllib.error
import urllib.request
from typing import Any

TIMEOUT = 10


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None  # a redirect would carry the token somewhere else


def env_token(name: str) -> str | None:
    """Return the token in environment variable `name`, trimmed, or None if it is empty."""
    return (os.environ.get(name) or "").strip() or None


def call(url: str, token: str | None, data: Any = None) -> tuple[int, Any]:
    """GET `url`, or POST `data` as JSON; return status and body. Raises OSError if unreachable."""
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    payload = None if data is None else json.dumps(data).encode()
    request = urllib.request.Request(url, payload, headers)
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=TIMEOUT) as response:
            return response.status, _json(response.read(), response.reason)
    except urllib.error.HTTPError as e:
        return e.code, _json(e.read(), e.reason)


def _json(raw: bytes, reason: str) -> Any:
    try:
        return json.loads(raw)
    except ValueError:
        return {"error": f"{reason}: the answer was not JSON (is the address right?)"}


def get_json(url: str) -> tuple[int, Any]:
    """Read from the server, bearing $DAYFILE_READ_TOKEN if set."""
    return call(url, env_token("DAYFILE_READ_TOKEN"))


def printable(text: str, keep: str = "") -> str:
    """Drop control and direction characters, so a logged event cannot drive the terminal."""
    return "".join(
        c for c in text if c in keep or c == "‍" or unicodedata.category(c) not in ("Cc", "Cf")
    )


def line(event: dict[str, Any]) -> str:
    """One event on one line: short id, date, status, title, tags."""
    tags = " ".join(f"#{t}" for t in event.get("tags") or [])
    text = (
        f"{event['id'][-6:].lower()}  {event.get('visible_at', '')[:10]}  "
        f"{event.get('status') or '-':<10} {event.get('title', '')}  {tags}"
    )
    return printable(text.replace("\n", " ")).rstrip()


def detail(event: dict[str, Any]) -> str:
    """One event in full, for reading in a terminal."""
    rows = [("id", event.get("id")), ("title", event.get("title"))]
    rows += [("status", event.get("status")), ("visible", event.get("visible_at"))]
    rows.append(("source", (event.get("source") or {}).get("id")))
    rows.append(("tags", ", ".join(event.get("tags") or [])))
    rows += [(r.get("rel"), r.get("id")) for r in event.get("refs") or []]
    out = [printable(f"{name}: {value}".replace("\n", " ")) for name, value in rows if value]
    if body := event.get("body"):
        out += ["", printable(body, keep="\n\t")]
    return "\n".join(out)
