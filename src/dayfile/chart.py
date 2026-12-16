"""The one check for `payload.chart_svg`: a small, plain SVG with nothing that runs or loads."""

import re
import xml.etree.ElementTree as ET

SVG_NS = "http://www.w3.org/2000/svg"
SVG_LIMIT = 30_000
SVG_DECLARATION = re.compile(r"<!\s*(doctype|entity)", re.IGNORECASE)
SVG_BANNED_TAGS = frozenset(
    {"script", "foreignobject", "image", "use", "style", "a", "iframe", "object", "embed"}
)
SVG_BANNED_VALUES = re.compile(r"https?:|data:|javascript:|@import", re.IGNORECASE)


def svg_problem(svg: object) -> str | None:
    """Return why `svg` cannot be drawn as a chart, or None if it is a small, plain SVG."""
    if not isinstance(svg, str) or not svg.startswith("<svg"):
        return "chart_svg must start with <svg"
    if len(svg) > SVG_LIMIT:
        return f"chart_svg is {len(svg)} characters; the limit is {SVG_LIMIT}"
    if SVG_DECLARATION.search(svg):
        return "chart_svg may not contain a DOCTYPE or entities"
    try:
        root = ET.fromstring(svg)
    except (ET.ParseError, ValueError):
        return "chart_svg is not well-formed XML"
    if root.tag != f"{{{SVG_NS}}}svg":
        return f'chart_svg needs xmlns="{SVG_NS}" on its <svg>'
    return _node_problem(root)


def _node_problem(root: ET.Element) -> str | None:
    """Return the first banned element, event handler, href or external value under `root`."""
    for node in root.iter():
        tag = (node.tag if isinstance(node.tag, str) else "").rpartition("}")[2]
        if tag.lower() in SVG_BANNED_TAGS:
            return f"chart_svg may not contain <{tag}>"
        for name, value in node.attrib.items():
            local = name.rpartition("}")[2].lower()
            if local.startswith("on") or local == "href":
                return f"chart_svg may not use the attribute {local}"
            found = SVG_BANNED_VALUES.search(value)
            if found:
                return f"chart_svg may not refer to {found.group(0).lower()} values"
    return None


def svg_alt(svg: str) -> str:
    """Return the chart's <desc> text (at most 300 characters), or "Chart"."""
    desc = ET.fromstring(svg).find(f"{{{SVG_NS}}}desc")
    alt = (desc.text or "").strip()[:300] if desc is not None else ""
    return alt or "Chart"
