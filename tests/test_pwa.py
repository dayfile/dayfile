"""The web app as an installable app (M18): manifest, service worker, offline page."""

import json
import re
import struct

import pytest
from fastapi.testclient import TestClient

from dayfile.web.app import create_web_app
from test_accounts_web import ORIGIN, StubGitHub

SESSION_PATHS = ["/log", "/log/new", "/log/post", "/account", "/account/tokens", "/login", "/"]


def client(**kw):
    app = create_web_app(secure_cookies=False, site_origin=ORIGIN, fetch=lambda *a: None, **kw)
    return TestClient(app, base_url=ORIGIN, follow_redirects=False)


@pytest.fixture
def web():
    return client()


@pytest.fixture
def hosted(tmp_path):
    return client(accounts_db=tmp_path / "accounts.db", github=StubGitHub())


@pytest.fixture
def single():
    return client(single_log=True)


def manifest(c):
    r = c.get("/manifest.webmanifest")
    assert r.status_code == 200
    return r, json.loads(r.text)


def test_the_manifest_describes_an_installable_app(web):
    r, doc = manifest(web)
    assert r.headers["content-type"].startswith("application/manifest+json")
    assert r.headers["cache-control"] == "public, max-age=86400"
    assert doc["name"] == "dayfile" and doc["short_name"] == "dayfile"
    assert doc["start_url"] == "/log" and doc["scope"] == "/" and doc["id"] == "/"
    assert doc["display"] == "standalone"
    assert re.fullmatch(r"#[0-9a-f]{6}", doc["theme_color"])
    assert re.fullmatch(r"#[0-9a-f]{6}", doc["background_color"])


def png_size(data):
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", data[16:24])


def test_every_manifest_icon_resolves_with_its_stated_size_and_type(web):
    _, doc = manifest(web)
    purposes = set()
    for icon in doc["icons"]:
        r = web.get(icon["src"])
        assert r.status_code == 200 and r.headers["content-type"] == icon["type"], icon
        if icon["type"] == "image/png":
            w, h = png_size(r.content)
            assert icon["sizes"] == f"{w}x{h}"
        purposes.add(icon.get("purpose", "any"))
    sizes = {i["sizes"] for i in doc["icons"]}
    assert {"192x192", "512x512", "1024x1024"} <= sizes and purposes == {"any", "maskable"}
    maskable = {i["sizes"] for i in doc["icons"] if i.get("purpose") == "maskable"}
    assert "1024x1024" in maskable
    assert all(i["type"] == "image/png" for i in doc["icons"])  # no SVG: not every Android uses it


def test_the_share_target_is_declared_only_where_posting_exists(web, hosted, single):
    _, doc = manifest(hosted)
    assert doc["share_target"] == {
        "action": "/log/post",
        "method": "GET",
        "params": {"title": "title", "text": "text", "url": "url"},
    }
    assert "share_target" not in manifest(web)[1]
    assert "share_target" not in manifest(single)[1]


@pytest.mark.parametrize("path", ["/", "/login", "/docs"])
def test_every_page_links_the_manifest_and_public_pages_load_no_script(web, path):
    page = web.get(path).text
    assert '<link rel="manifest" href="/manifest.webmanifest">' in page
    assert '<meta name="theme-color"' in page and "<script" not in page


def test_signed_in_pages_register_the_worker_without_inline_script(single, tmp_path):
    from test_web_single import Server, sign_in

    srv = Server(tmp_path)
    web = srv.web()
    sign_in(srv, web)
    page = web.get("/log").text
    assert 'rel="manifest"' in page and "<script>" not in page
    assert re.search(r'<script src="/static/pwa\.js\?v=[0-9a-f]{10}" defer></script>', page)
    assert "serviceWorker.register('/sw.js')" in web.get("/static/pwa.js").text
    for path in ("/manifest.webmanifest", "/sw.js", "/offline"):
        assert single.get(path).status_code == 200, path


def test_the_csp_allows_only_this_sites_worker_and_manifest(web):
    csp = web.get("/").headers["content-security-policy"]
    assert "worker-src 'self'" in csp and "manifest-src 'self'" in csp


def worker(c):
    r = c.get("/sw.js")
    assert r.status_code == 200
    found = dict(re.findall(r"^const (VERSION|PRECACHE|CACHEABLE) = (.+);$", r.text, re.M))
    return r, {k: json.loads(v) for k, v in found.items()}


def test_the_worker_is_served_from_the_root_and_always_revalidated(web):
    r, _ = worker(web)
    assert r.headers["content-type"].startswith("text/javascript")
    assert r.headers["cache-control"] == "no-cache"
    assert "service-worker-allowed" not in r.headers


def test_the_worker_precaches_only_public_files(web):
    _, consts = worker(web)
    assert "/offline" in consts["PRECACHE"]
    for url in consts["PRECACHE"]:
        assert url == "/offline" or url.startswith("/static/") or url.endswith((".png", ".svg"))
        assert web.get(url).status_code == 200, url
    page = web.get("/").text
    css = re.search(r'href="(/static/site\.css\?v=[0-9a-f]+)"', page).group(1)
    assert css in consts["PRECACHE"]


def test_the_worker_never_stores_a_page_that_depends_on_the_session(web):
    _, consts = worker(web)
    cacheable = [re.compile(p) for p in consts["CACHEABLE"]]
    for path in SESSION_PATHS + ["/manifest.webmanifest", "/sw.js", "/status", "/oauth/authorize"]:
        assert not any(p.fullmatch(path) for p in cacheable), path
    assert any(p.fullmatch("/static/site.css") for p in cacheable)
    assert any(p.fullmatch("/icon-192.png") for p in cacheable)


def test_the_worker_version_follows_the_files_it_caches(web):
    _, consts = worker(web)
    assert re.fullmatch(r"[0-9a-f]{12}", consts["VERSION"])
    _, again = worker(client())
    assert again["VERSION"] == consts["VERSION"]


def test_a_changed_offline_page_makes_a_new_worker_version():
    from dayfile.web import pwa

    precache = ["/offline", "/static/site.css?v=1"]
    assert pwa.worker(precache, "old words") != pwa.worker(precache, "new words")


def test_the_offline_page_is_public_and_says_what_happened(web):
    r = web.get("/offline")
    assert r.status_code == 200 and "Can't reach dayfile" in r.text
    assert "offline, or dayfile isn't answering" in r.text and 'href="/log">Try again' in r.text
    assert r.headers["cache-control"] == "public, max-age=86400"
    assert "vary" not in r.headers or "cookie" not in r.headers["vary"].lower()
