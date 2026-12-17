"""The web app in single-log mode: one self-hosted log, a read-token sign-in, no hosted pages."""

import pytest
from fastapi.testclient import TestClient

from dayfile.app import create_app
from dayfile.auth.tokens import create_token
from dayfile.db import connect
from dayfile.web import create_web_app
from dayfile.web.client import ApiResult
from dayfile.web.creds import parse_single_token

COOKIE = "dayfile"  # no __Host- prefix when cookies are not secure


class Server:
    """A real single-log API and the web app in front of it."""

    def __init__(self, tmp_path):
        self.api = TestClient(create_app(tmp_path / "log.db", read_limit=(10000, 60)))
        conn = connect(tmp_path / "log.db")
        try:
            self.read = create_token(conn, ["self"]).value
            self.write = create_token(conn, ["self"], write_sources=["t"]).value
        finally:
            conn.close()
        self.api.post(
            "/events",
            json={"title": "Nightly backup finished", "tags": ["backup"]},
            headers={"Authorization": f"Bearer {self.write}"},
        )

    def fetch(self, slug, token, params):
        r = self.api.get(
            "/events", params=list(params), headers={"Authorization": f"Bearer {token}"}
        )
        ok = r.headers.get("content-type", "").startswith("application/json")
        return ApiResult(r.status_code, r.json() if ok else None)

    def lookup(self, slug, token, event_id):
        r = self.api.get(f"/events/{event_id}", headers={"Authorization": f"Bearer {token}"})
        return ApiResult(r.status_code, r.json() if r.status_code == 200 else None)

    def post(self, slug, token, event):
        r = self.api.post("/events", json=event, headers={"Authorization": f"Bearer {token}"})
        return ApiResult(r.status_code, r.json())

    def web(self, write_token=None):
        app = create_web_app(
            fetch=self.fetch,
            lookup=self.lookup,
            post=self.post,
            write_token=write_token,
            single_log=True,
            secure_cookies=False,
        )
        return TestClient(app, follow_redirects=False, base_url="http://box.lan:8001")


@pytest.fixture
def srv(tmp_path):
    return Server(tmp_path)


def sign_in(srv, web, token=None):
    return web.post(
        "/login", data={"token": token or srv.read}, headers={"Origin": "http://box.lan:8001"}
    )


def test_token_or_any_feed_url_names_the_log(srv):
    t = srv.read
    assert parse_single_token(t) == ("log", t)
    assert parse_single_token(f" {t} ") == ("log", t)
    for url in (
        f"https://feeds.example.com/t/{t}/feed.json",
        f"http://192.168.1.5:8000/t/{t}/feed.atom",
        f"https://x.example/t/{t}/f/todo-open.json",
    ):
        assert parse_single_token(url) == ("log", t)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "nope",
        "ftp://h/t/{t}/feed.json",
        "https://u:p@h/t/{t}/feed.json",
        "https://h/{t}/feed.json",
    ],
)
def test_junk_is_not_a_token(srv, text):
    assert parse_single_token(text.replace("{t}", srv.read)) is None


def test_the_bare_address_goes_to_sign_in_then_to_the_log(srv):
    web = srv.web()
    r = web.get("/")
    assert r.status_code == 303 and r.headers["location"] == "/login"
    r = sign_in(srv, web)
    assert r.status_code == 303 and r.headers["location"] == "/log"
    assert web.get("/").headers["location"] == "/log"


def test_sign_in_asks_only_for_a_token(srv):
    page = srv.web().get("/login").text
    assert 'name="token"' in page and 'name="slug"' not in page and "username" not in page.lower()
    assert "<title>Open your log" in page and "<h1>Open your log</h1>" in page
    assert "Sign in" not in page and "sign out" not in page.lower()  # it only opens the log


def test_the_log_shows_events_and_offers_sign_out_not_posting(srv):
    web = srv.web()
    sign_in(srv, web)
    page = web.get("/log").text
    assert "Nightly backup finished" in page and "Forget token" in page and "Sign out" not in page
    assert 'href="/log/post"' not in page and "/account" not in page
    assert web.get("/log/new?after=0&released=2026-01-01T00:00:00Z").status_code == 200
    burst = "2026-01-01T00:00:00Z~2026-01-02T00:00:00Z~0"  # a cursor inside a burst
    assert web.get(f"/log/new?after=0&released={burst}").status_code == 200


def test_a_wrong_or_write_only_token_is_refused(srv):
    web = srv.web()
    r = sign_in(srv, web, "0123456789ab.AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA")
    assert r.status_code == 401 and "match" in r.text and COOKIE not in r.cookies
    r = sign_in(srv, web, srv.write)
    assert r.status_code == 403 and COOKIE not in r.cookies
    assert web.get("/log").status_code == 303  # still signed out


def test_a_post_from_another_site_is_refused(srv):
    r = srv.web().post("/login", data={"token": srv.read}, headers={"Origin": "https://evil.test"})
    assert r.status_code == 403


@pytest.mark.parametrize("path", ["/demo", "/pricing", "/terms", "/privacy", "/docs", "/status"])
def test_hosted_service_pages_are_not_there(srv, path):
    assert srv.web().get(path).status_code == 404


def test_the_footer_is_not_the_hosted_one(srv):
    page = srv.web().get("/login").text
    assert "Pricing" not in page and "Terms" not in page and "Status" not in page
    assert "mailto:" not in page


def test_hosted_mode_is_unchanged(srv):
    web = TestClient(create_web_app(fetch=srv.fetch, single_log=False), follow_redirects=False)
    assert web.get("/pricing").status_code == 200
    assert 'name="slug"' in web.get("/login").text


def test_a_signed_in_page_has_no_link_to_itself(srv):
    web = srv.web()
    sign_in(srv, web)
    assert "Your log" not in web.get("/log").text


def test_the_footer_says_what_this_is_and_links_the_source(srv):
    page = srv.web().get("/login").text
    assert "AGPL-3.0" in page and "https://github.com/dayfile/dayfile" in page


ORIGIN = {"Origin": "http://box.lan:8001"}


def add_todo(srv, title="Review the deploy"):
    r = srv.api.post(
        "/events",
        json={"title": title, "tags": ["todo"]},
        headers={"Authorization": f"Bearer {srv.write}"},
    )
    return r.json()["id"]


def status_of(srv, event_id):
    r = srv.api.get(f"/events/{event_id}", headers={"Authorization": f"Bearer {srv.read}"})
    return r.json()["status"]


def test_without_a_write_token_the_page_has_no_close_button(srv):
    add_todo(srv)
    web = srv.web()
    sign_in(srv, web)
    assert "/close" not in web.get("/log").text


def test_with_a_write_token_an_open_todo_can_be_closed_from_the_page(srv):
    todo = add_todo(srv)
    web = srv.web(write_token=srv.write)
    sign_in(srv, web)
    assert f"/log/event/{todo}/close" in web.get("/log").text
    r = web.post(f"/log/event/{todo}/close", data={"note": "reviewed"}, headers=ORIGIN)
    assert r.status_code == 303 and r.headers["location"] == "/log"
    assert status_of(srv, todo) == "closed"
    assert "reviewed" in web.get("/log").text


def test_closing_can_carry_tags_and_never_todo(srv):
    todo = add_todo(srv)
    web = srv.web(write_token=srv.write)
    sign_in(srv, web)
    web.post(
        f"/log/event/{todo}/close", data={"tags": "#Reviewed, deploy todo reviewed"}, headers=ORIGIN
    )
    r = srv.api.get(
        "/events", params={"tag": "reviewed"}, headers={"Authorization": f"Bearer {srv.read}"}
    )
    closers = [e for e in r.json()["events"] if e.get("refs")]
    assert [e["tags"] for e in closers] == [["reviewed", "deploy"]]
    assert status_of(srv, todo) == "closed"
    page = web.get("/log?fresh=1").text  # History lists the closing step with its tags
    assert 'title="Tag on this step">reviewed<' in page and ">deploy<" in page


def test_filtering_by_a_closing_tag_shows_the_closed_todo(srv):
    todo = add_todo(srv, "Review the deploy")
    other = add_todo(srv, "Renew the domain")
    web = srv.web(write_token=srv.write)
    sign_in(srv, web)
    web.post(f"/log/event/{todo}/close", data={"tags": "reviewed"}, headers=ORIGIN)
    page = web.get("/log?tag=reviewed&fresh=1").text
    assert "Review the deploy" in page and "Renew the domain" not in page
    assert other and "closed" in page


def test_only_a_signed_in_viewer_can_close(srv):
    todo = add_todo(srv)
    web = srv.web(write_token=srv.write)
    r = web.post(f"/log/event/{todo}/close", headers=ORIGIN)
    assert r.status_code == 303 and r.headers["location"] == "/login"
    assert status_of(srv, todo) == "open"


def test_a_close_from_another_site_is_refused(srv):
    todo = add_todo(srv)
    web = srv.web(write_token=srv.write)
    sign_in(srv, web)
    r = web.post(f"/log/event/{todo}/close", headers={"Origin": "https://evil.test"})
    assert r.status_code == 403
    assert status_of(srv, todo) == "open"


def test_retract_is_not_offered_and_a_closed_todo_is_not_closed_twice(srv):
    todo = add_todo(srv)
    web = srv.web(write_token=srv.write)
    sign_in(srv, web)
    assert web.post(f"/log/event/{todo}/retract", headers=ORIGIN).status_code == 404
    web.post(f"/log/event/{todo}/close", headers=ORIGIN)
    again = web.post(f"/log/event/{todo}/close", headers=ORIGIN)
    assert "not+open" in again.headers["location"]


def test_an_event_the_viewer_cannot_read_is_not_closed(srv, tmp_path):
    conn = connect(tmp_path / "log.db")
    try:
        wide = create_token(conn, ["self", "family"], write_sources=["t"]).value
    finally:
        conn.close()
    hidden = srv.api.post(
        "/events",
        json={"title": "Family only", "tags": ["todo"], "audience": ["family"]},
        headers={"Authorization": f"Bearer {wide}"},
    ).json()["id"]
    web = srv.web(write_token=wide)
    sign_in(srv, web)  # the viewer's read token covers only "self"
    r = web.post(f"/log/event/{hidden}/close", headers=ORIGIN)
    assert "could+not+be+found" in r.headers["location"]
    assert (
        srv.api.get(
            f"/events/{hidden}", headers={"Authorization": f"Bearer {srv.read}"}
        ).status_code
        == 404
    )
    web_missing = web.post("/log/event/01JC8Z4Q7M2X9K3T5W6P8R0009/close", headers=ORIGIN)
    assert "could+not+be+found" in web_missing.headers["location"]


def test_page_size_works_in_the_single_log_view(srv):
    for i in range(30):
        srv.api.post(
            "/events",
            json={"title": f"job {i}"},
            headers={"Authorization": f"Bearer {srv.write}"},
        )
    web = srv.web()
    sign_in(srv, web)
    default = web.get("/log").text
    assert default.count("<article") == 10 and '<form class="page-size"' in default
    page = web.get("/log?limit=25").text
    assert page.count("<article") == 25
    assert '<option value="25" selected' in page and "limit=25" in page
