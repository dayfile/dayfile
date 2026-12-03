"""Spec open question 6: a seq-cursor follower must not miss events released later."""

import time

import pytest

from helpers import authed_client


class Clock:
    def __init__(self, now="2026-11-06T12:00:00Z"):
        self.now = now

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def client(tmp_path, clock):
    return authed_client(tmp_path / "d.db", clock=clock)


def ev(n, visible_at=None, **over):
    base = {
        "specversion": "dayfile/1",
        "id": f"01JC8Z4Q7M2X9K3T5W6N8R{n:04d}"[:26],
        "source": {"id": "t", "ref": f"r{n}"},
        "occurred_at": "2026-11-06T10:00:00Z",
        "title": f"e{n}",
    }
    if visible_at:
        base["visible_at"] = visible_at
    return {**base, **over}


def titles(doc):
    return sorted(i["title"] for i in doc["items"])


class Follower:
    """A naive cursor follower that uses only what the feed advertises."""

    def __init__(self, client, query=""):
        self.client, self.query = client, query
        self.seq, self.released = 0, None
        self.seen: list[str] = []

    def poll(self):
        while True:
            url = f"/feed.json?since_seq={self.seq}"
            if self.released:
                url += f"&released_after={self.released}"
            doc = self.client.get(url + self.query).json()
            self.seen += [i["title"] for i in doc["items"]]
            self.seq = doc["_dayfile"]["cursor"]
            self.released = doc["_dayfile"]["released_cursor"]
            if not doc.get("next_url"):
                return


def test_baseline_the_gap_exists_without_the_new_cursor(client, clock):
    client.post("/events", json=[ev(1, visible_at="2026-11-06T13:00:00Z"), ev(2)])
    first = client.get("/feed.json?since_seq=0").json()
    assert titles(first) == ["e2"]
    clock.now = "2026-11-06T13:30:00Z"
    cursor = first["_dayfile"]["cursor"]
    assert titles(client.get(f"/feed.json?since_seq={cursor}").json()) == []  # e1 is missed


def test_released_cursor_catches_the_late_release(client, clock):
    client.post("/events", json=[ev(1, visible_at="2026-11-06T13:00:00Z"), ev(2)])
    f = Follower(client)
    f.poll()
    assert f.seen == ["e2"]
    clock.now = "2026-11-06T13:30:00Z"
    f.poll()
    assert f.seen == ["e2", "e1"]
    f.poll()
    assert f.seen == ["e2", "e1"]  # and only once


def test_every_event_is_seen_exactly_once_across_pages_and_polls(client, clock):
    posts = [
        ev(1, visible_at="2026-11-06T12:30:00Z"),
        ev(2),
        ev(3, visible_at="2026-11-06T13:00:00Z"),
        ev(4),
        ev(5, visible_at="2026-11-06T12:30:00Z"),
        ev(6),
    ]
    client.post("/events", json=posts)
    f = Follower(client, "&limit=2")
    f.poll()
    for t in ("2026-11-06T12:45:00Z", "2026-11-06T13:00:00Z", "2026-11-06T14:00:00Z"):
        clock.now = t
        client.post("/events", json=ev(int(t[11:13]) * 10, visible_at=t))  # fresh arrivals too
        f.poll()
    assert sorted(f.seen) == sorted(set(f.seen))  # no duplicates
    assert {f"e{n}" for n in range(1, 7)} <= set(f.seen)  # nothing missed
    assert len(f.seen) == 6 + 3


def test_a_release_between_pages_is_not_lost_or_repeated(client, clock):
    client.post("/events", json=[ev(1, visible_at="2026-11-06T12:00:30Z"), ev(2), ev(3), ev(4)])
    first = client.get("/feed.json?since_seq=0&limit=2").json()
    assert titles(first) == ["e2", "e3"]
    clock.now = "2026-11-06T12:01:00Z"  # e1 is released while the follower is mid-traversal
    nxt = client.get(first["next_url"]).json()
    assert titles(nxt) == ["e1", "e4"]
    assert "next_url" not in nxt


def test_released_after_requires_since_seq(client):
    r = client.get("/feed.json?released_after=2026-11-06T12:00:00Z")
    assert r.status_code == 400


@pytest.mark.parametrize("bad", ["yesterday", "", "2026-13-40T00:00:00Z"])
def test_released_after_must_be_a_timestamp(client, bad):
    assert client.get(f"/feed.json?since_seq=0&released_after={bad}").status_code == 400


def test_released_after_accepts_offsets(client, clock):
    client.post("/events", json=ev(1, visible_at="2026-11-06T12:30:00Z"))
    clock.now = "2026-11-06T13:00:00Z"
    ok = client.get("/feed.json?since_seq=1&released_after=2026-11-06T14:00:00%2B02:00")
    assert titles(ok.json()) == ["e1"]  # 14:00+02:00 is 12:00Z


def test_audience_still_filters_late_releases(tmp_path):
    clock = Clock()
    owner = authed_client(tmp_path / "d.db", clock=clock, labels=("self",))
    from dayfile.auth.tokens import create_token
    from dayfile.db import connect

    c = connect(tmp_path / "d.db")
    fam = create_token(c, ["family"])
    c.close()
    owner.post("/events", json=ev(1, visible_at="2026-11-06T13:00:00Z", audience=["self"]))
    clock.now = "2026-11-06T13:30:00Z"
    r = owner.get(
        "/feed.json?since_seq=1&released_after=2026-11-06T12:00:00Z",
        headers={"Authorization": f"Bearer {fam.value}"},
    )
    assert r.json()["items"] == []


def test_next_url_carries_released_after(client, clock):
    client.post("/events", json=[ev(1), ev(2), ev(3)])
    doc = client.get("/feed.json?since_seq=0&limit=1").json()
    assert "released_after=2026-11-06T12%3A00%3A00Z" in doc["next_url"]
    assert doc["_dayfile"]["released_cursor"] == "2026-11-06T12:00:00Z"


def test_tail_mode_is_unchanged(client):
    client.post("/events", json=[ev(1), ev(2)])
    doc = client.get("/feed.json").json()
    assert "next_url" not in doc and titles(doc) == ["e1", "e2"]


def test_atom_next_link_carries_released_after(client):
    import xml.etree.ElementTree as ET

    client.post("/events", json=[ev(1), ev(2)])
    root = ET.fromstring(client.get("/feed.atom?since_seq=0&limit=1").content)
    nxt = [
        link.get("href")
        for link in root.findall("{http://www.w3.org/2005/Atom}link")
        if link.get("rel") == "next"
    ]
    assert nxt and "released_after=" in nxt[0]


def test_atom_advertises_both_cursors(client):
    import xml.etree.ElementTree as ET

    client.post("/events", json=[ev(1), ev(2)])
    root = ET.fromstring(client.get("/feed.atom?since_seq=0").content)
    assert root.find("{urn:dayfile:1}cursor").text == "2"
    assert root.find("{urn:dayfile:1}released_cursor").text == "2026-11-06T12:00:00Z"


@pytest.mark.parametrize("path", ["/feed.json", "/feed.atom", "/feed.cloudevents"])
def test_conditional_get_survives_the_clock_moving(client, clock, path):
    """released_cursor is the server's now; it must not make every response look different."""
    client.post("/events", json=[ev(1), ev(2)])
    first = client.get(path)
    clock.now = "2026-11-06T12:05:00Z"
    again = client.get(path, headers={"If-None-Match": first.headers["etag"]})
    assert again.status_code == 304


def test_etag_changes_when_a_held_event_is_released(client, clock):
    client.post("/events", json=[ev(1, visible_at="2026-11-06T13:00:00Z"), ev(2)])
    first = client.get("/feed.json")
    clock.now = "2026-11-06T13:00:00Z"
    assert (
        client.get("/feed.json", headers={"If-None-Match": first.headers["etag"]}).status_code
        == 200
    )


# --- more late releases than fit on one page ------------------------------------

HELD = "2026-11-06T13:00:00Z"


def follow_events(client, seq, released, limit, between=None):
    """Follow /events with only the two stored cursors; the titles, in arrival order."""
    seen = []
    for step in range(20):
        params = {"since_seq": seq, "released_after": released, "limit": limit}
        body = client.get("/events", params=params).json()
        seen += [e["title"] for e in body["events"]]
        seq, released = body["cursor"], body["released_cursor"]
        if between:
            between(step)
    return seen


@pytest.mark.parametrize("limit", [1, 2, 3, 5])
@pytest.mark.parametrize("same_time", [True, False])
def test_a_burst_of_late_releases_arrives_once_over_many_pages(client, clock, limit, same_time):
    times = [HELD if same_time else f"2026-11-06T13:{30 - n:02d}:00Z" for n in range(1, 6)]
    client.post("/events", json=[ev(n, visible_at=t) for n, t in enumerate(times, 1)] + [ev(6)])
    first = client.get("/events?since_seq=0").json()
    clock.now = "2026-11-06T13:40:00Z"
    client.post("/events", json=[ev(7), ev(8)])
    seen = follow_events(client, first["cursor"], first["released_cursor"], limit)
    assert seen == ["e1", "e2", "e3", "e4", "e5", "e7", "e8"]


def test_events_released_or_added_between_pages_arrive_once(client, clock):
    held = [ev(1, visible_at="2026-11-06T14:00:00Z")] + [ev(n, visible_at=HELD) for n in (2, 3, 4)]
    client.post("/events", json=[*held, ev(5)])
    first = client.get("/events?since_seq=0").json()
    clock.now = HELD

    def between(step):
        if step == 0:
            clock.now = "2026-11-06T14:00:00Z"  # e1 is released behind the page position
            client.post("/events", json=[ev(6)])

    seen = follow_events(client, first["cursor"], first["released_cursor"], 2, between)
    assert sorted(seen) == ["e1", "e2", "e3", "e4", "e6"]


@pytest.mark.parametrize("limit", [1, 2])
def test_feed_followers_and_next_links_get_the_whole_burst(client, clock, limit):
    client.post("/events", json=[ev(n, visible_at=HELD) for n in range(1, 6)] + [ev(6)])
    f = Follower(client, f"&limit={limit}")
    f.poll()
    start, f.seen = (f.seq, f.released), []
    clock.now = "2026-11-06T13:30:00Z"
    f.poll()
    assert f.seen and sorted(f.seen) == ["e1", "e2", "e3", "e4", "e5"]
    url, seen = f"/feed.json?since_seq={start[0]}&released_after={start[1]}&limit={limit}", []
    while url:
        doc = client.get(url).json()
        seen += titles(doc)
        url = doc.get("next_url")
    assert seen == ["e1", "e2", "e3", "e4", "e5"]


def test_an_event_retracted_between_pages_of_a_burst_is_not_shown(client, clock):
    client.post("/events", json=[ev(n, visible_at=HELD) for n in (1, 2)] + [ev(3)])
    first = client.get("/events?since_seq=0").json()
    clock.now = HELD
    q = {"since_seq": first["cursor"], "released_after": first["released_cursor"], "limit": 1}
    page = client.get("/events", params=q).json()
    client.post(
        "/events", json=ev(4, visible_at=HELD, refs=[{"rel": "retracts", "id": ev(2)["id"]}])
    )
    clock.now = "2026-11-06T13:00:05Z"
    rest = follow_events(client, page["cursor"], page["released_cursor"], 1)
    assert rest == ["e4"]


@pytest.mark.parametrize(
    "bad",
    [
        "2026-11-06T12:00:00Z~x~3",
        "2026-11-06T12:00:00Z~2026-11-06T13:00:00Z",
        "~~",
        "x~y~z",
        "2026-11-06T12:00:00Z~2026-11-06T13:00:00Z~-1",
        "2026-11-06T12:00:00Z~2026-11-06T13:00:00Z~" + "9" * 30,
    ],
)
def test_a_malformed_resume_cursor_is_refused(client, bad):
    r = client.get("/events", params={"since_seq": 0, "released_after": bad})
    assert r.status_code == 400


def test_a_resume_cursor_never_shows_a_held_event(client):
    client.post("/events", json=[ev(1, visible_at=HELD), ev(2)])
    token = "2026-11-06T11:00:00Z~2030-01-01T00:00:00Z~0"
    body = client.get("/events", params={"since_seq": 2, "released_after": token}).json()
    assert [e["title"] for e in body["events"]] == []
    assert body["released_cursor"] == "2026-11-06T12:00:00Z"  # clamped to the server's now


def test_wait_returns_at_once_when_the_rest_of_a_burst_is_gone(client):
    token = "2026-11-06T11:00:00Z~2026-11-06T12:00:00Z~2"
    started = time.monotonic()
    params = {"since_seq": 2, "released_after": token, "wait": 5}
    body = client.get("/events", params=params).json()
    assert body["events"] == [] and body["released_cursor"] == "2026-11-06T12:00:00Z"
    assert time.monotonic() - started < 2
