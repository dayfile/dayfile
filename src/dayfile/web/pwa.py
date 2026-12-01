"""The web app as an installable app (M18): manifest, service worker, and the share target."""

import hashlib
import json
import re
from pathlib import Path
from urllib.parse import urlencode

WORKER = Path(__file__).with_name("sw.js")
THEME = "#1b2a4a"  # the navy of the icon
BACKGROUND = "#f7f8fb"  # the light page background in site.css
TITLE_MAX, BODY_MAX, RETURN_MAX = 300, 20000, 1900
# Where the worker may keep copies: public files only (see test_pwa.py).
CACHEABLE = [r"/static/.+", r"/favicon\.(?:svg|ico)", r"/icon-[a-z0-9-]+\.png", r"/offline"]
# A return address after sign-in for a share that arrived signed out: this site's post form.
RETURN = re.compile(r"/log/post\?[A-Za-z0-9._~%+=&\-]{1," + str(RETURN_MAX) + "}")


def manifest(share: bool) -> dict[str, object]:
    """The web app manifest; `share` adds the share target where the site can post."""
    doc: dict[str, object] = {
        "id": "/",
        "name": "dayfile",
        "short_name": "dayfile",
        "description": "One log for your scripts, apps and agents.",
        "start_url": "/log",
        "scope": "/",
        "display": "standalone",
        "theme_color": THEME,
        "background_color": BACKGROUND,
        "icons": [
            {"src": "/favicon.svg", "sizes": "any", "type": "image/svg+xml"},
            {"src": "/icon-192.png", "sizes": "192x192", "type": "image/png"},
            {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png"},
            {
                "src": "/icon-maskable-512.png",
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "maskable",
            },
        ],
    }
    if share:
        doc["share_target"] = {
            "action": "/log/post",
            "method": "GET",
            "params": {"title": "title", "text": "text", "url": "url"},
        }
    return doc


def worker(precache: list[str], offline_page: str) -> str:
    """The service worker source, versioned by what it precaches and the offline page's text."""
    version = hashlib.sha256(json.dumps([precache, offline_page]).encode()).hexdigest()[:12]
    return (
        WORKER.read_text()
        .replace('"__VERSION__"', json.dumps(version))
        .replace("__PRECACHE__", json.dumps(precache))
        .replace("__CACHEABLE__", json.dumps(CACHEABLE))
    )


def shared(title: str, text: str, url: str) -> dict[str, str]:
    """The post form filled from a share: a link joins the text unless it is already there."""
    title, text, url = title.strip(), text.strip(), url.strip()
    if url and url not in text:
        text = f"{text}\n{url}" if text else url
    if not title and text:
        title, _, text = text.partition("\n")
        title, text = title.strip(), text.strip()
    return {"title": title[:TITLE_MAX], "body": text[:BODY_MAX], "tags": ""}


def share_return(title: str, text: str, url: str) -> str | None:
    """Where to come back to after sign-in, dropping the text if the whole share is too long."""
    for fields in ((title, text, url), (title, "", url)):
        query = urlencode(
            [(k, v) for k, v in zip(("title", "text", "url"), fields, strict=True) if v]
        )
        back = "/log/post?" + query
        if query and RETURN.fullmatch(back):
            return back
    return None
