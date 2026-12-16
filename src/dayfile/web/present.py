"""Turning stored events into things that are safe to show a person."""

import base64
import json
import re
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

from markdown_it import MarkdownIt
from markdown_it.rules_block import StateBlock, table
from markdown_it.rules_core import StateCore
from markupsafe import Markup

SAFE_SCHEMES = frozenset({"http", "https", "mailto"})
STAMP = re.compile(r"(\d{4}-\d\d-\d\d)T(\d\d:\d\d):\d\dZ")


def safe_href(href: Any) -> str | None:
    """Return `href` if it is a plain web or mail link, else None (text only, never a link)."""
    if not isinstance(href, str) or not href or len(href) > 2000:
        return None
    if any(ord(c) <= 32 or ord(c) == 127 for c in href):
        return None
    try:
        parts = urlsplit(href)
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    if scheme not in SAFE_SCHEMES:
        return None
    if scheme != "mailto" and not parts.hostname:
        return None
    if scheme == "mailto" and not parts.path:
        return None
    return href


def stamp(value: Any) -> str:
    """Show a stored UTC timestamp as `2026-11-10 00:12 UTC`; anything else is shown as it is."""
    match = STAMP.fullmatch(value) if isinstance(value, str) else None
    return f"{match.group(1)} {match.group(2)} UTC" if match else str(value)


def payload_text(payload: Any, limit: int = 2000) -> str:
    """Pretty JSON for a payload, cut at `limit` characters."""
    text = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "\n…"


SVG_NS = "http://www.w3.org/2000/svg"
SVG_LIMIT = 30_000
SVG_DECLARATION = re.compile(r"<!\s*(doctype|entity)", re.IGNORECASE)
SVG_BANNED_TAGS = frozenset(
    {"script", "foreignobject", "image", "use", "style", "a", "iframe", "object", "embed"}
)
SVG_BANNED_VALUES = re.compile(r"https?:|data:|javascript:|@import", re.IGNORECASE)


def chart_image(payload: Any) -> dict[str, str] | None:
    """Return `{src, alt}` for `payload["chart_svg"]` if it is a small, plain SVG, else None.

    The SVG is only ever shown through an <img> (so a browser runs no script in it and loads
    nothing it points to); these checks refuse anything that is not plain drawing as well.
    """
    svg = payload.get("chart_svg") if isinstance(payload, dict) else None
    if not isinstance(svg, str) or not svg.startswith("<svg") or len(svg) > SVG_LIMIT:
        return None
    if SVG_DECLARATION.search(svg):
        return None  # no DOCTYPE or entities, so the parser below has nothing to expand
    try:
        root = ET.fromstring(svg)
    except (ET.ParseError, ValueError):
        return None
    if root.tag != f"{{{SVG_NS}}}svg":
        return None
    for node in root.iter():
        tag = node.tag if isinstance(node.tag, str) else ""
        if tag.rpartition("}")[2].lower() in SVG_BANNED_TAGS:
            return None
        for name, value in node.attrib.items():
            local = name.rpartition("}")[2].lower()
            if local.startswith("on") or local == "href" or SVG_BANNED_VALUES.search(value):
                return None
    desc = root.find(f"{{{SVG_NS}}}desc")
    alt = (desc.text or "").strip()[:300] if desc is not None else ""
    src = "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()
    return {"src": src, "alt": alt or "Chart"}


def ago(value: Any, now: str) -> str:
    """Show a stored UTC timestamp relative to `now`: `3 h ago`, `yesterday`, or its date."""
    then = STAMP.fullmatch(value) if isinstance(value, str) else None
    if not then or not STAMP.fullmatch(now):
        return str(value)
    seconds = (_parse(now) - _parse(value)).total_seconds()
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{int(seconds // 60)} min ago"
    if seconds < 86400:
        return f"{int(seconds // 3600)} h ago"
    if seconds < 172800:
        return "yesterday"
    if seconds < 30 * 86400:
        return f"{int(seconds // 86400)} d ago"
    return value[:10]


def _parse(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def _rows_fit(block: StateBlock, start: int, end: int) -> bool:
    """False if a table's missing cells would far outnumber its pipes (short rows, huge header)."""
    last = start
    while last < end and not block.isEmpty(last):
        last += 1
    first = block.src.count("|", block.bMarks[start], block.eMarks[start])
    pipes = block.src.count("|", block.bMarks[start], block.eMarks[last - 1])
    return (last - start) * first <= 4 * pipes


def _guarded_table(block: StateBlock, start: int, end: int, silent: bool) -> bool:
    """Parse a table unless it is padded; the cheap header check comes first, at every line."""
    if not table(block, start, end, True):
        return False
    return silent or (_rows_fit(block, start, end) and table(block, start, end, False))


def _soften(state: StateCore) -> None:
    """Put headings under the card's h3, and give links, tables and cells their attributes."""
    for token in state.tokens:
        if token.type in ("heading_open", "heading_close"):
            token.tag = f"h{min(int(token.tag[1]) + 2, 6)}"
        elif token.type in ("th_open", "td_open"):
            align = str(token.attrs.pop("style", "")).removeprefix("text-align:")
            if align in ("right", "center"):  # a class: the CSP refuses inline styles
                token.attrSet("class", f"ta-{align}")
        for child in token.children or ():
            if child.type == "link_open":
                child.attrSet("rel", "noopener noreferrer nofollow")


def _parser() -> MarkdownIt:
    """Build the parser: raw HTML and images off, every line break kept, safe links only."""
    md = MarkdownIt("commonmark", {"html": False, "breaks": True})
    md.enable(["table", "strikethrough"])
    # Mail and plain-text bodies: an indented line, `--` under a name or `[x]: y` is just text.
    md.disable(["code", "lheading", "reference", "image", "html_block", "html_inline"])
    md.validateLink = lambda url: safe_href(url) is not None
    md.block.ruler.at("table", _guarded_table, {"alt": ["paragraph", "reference"]})
    md.core.ruler.push("soften", _soften)
    md.add_render_rule("table_open", lambda *_: _TABLE_OPEN)
    md.add_render_rule("table_close", lambda *_: "</table></div>\n")
    return md


_TABLE_OPEN = '<div class="table-wrap" role="region" aria-label="Table" tabindex="0"><table>\n'
_MARKDOWN = _parser()


def markdown(text: Any) -> Markup:
    """Render an untrusted body as Markdown: raw HTML is escaped, links are web or mail only."""
    return Markup(_MARKDOWN.render(str(text or "")))
