import asyncio

import pytest
from fastapi.testclient import TestClient

from dayfile import mcp_server as m
from dayfile.app import create_app
from dayfile.auth.tokens import create_token
from dayfile.db import connect


@pytest.fixture
def request_fn(tmp_path):
    db = tmp_path / "d.db"
    client = TestClient(create_app(db))
    conn = connect(db)
    write = create_token(conn, ["self"], write_sources=["adapter:mcp"]).value
    read = create_token(conn, ["self"]).value
    conn.close()

    async def call(method, path, body=None):
        headers = {"Authorization": f"Bearer {read if method == 'GET' else write}"}
        r = client.request(method, path, json=body, headers=headers)
        return r.status_code, r.json()

    return call


def run(coro):
    return asyncio.run(coro)


def test_add_then_list_and_get(request_fn):
    stored = run(m.add_event(request_fn, "Buy milk", None, ["home"], True, 0, "2026-12-01"))
    events = run(m.list_events(request_fn, ["todo"], "open", None, 20))
    assert [e["title"] for e in events] == ["Buy milk"]
    assert "todo" in events[0]["tags"] and events[0]["payload"] == {"due": "2026-12-01"}
    assert run(m.get_event(request_fn, stored["id"]))["title"] == "Buy milk"


def test_close_todo_appends_a_closing_event_and_keeps_the_original(request_fn):
    stored = run(m.add_event(request_fn, "Renew domain", None, [], True, 0, None))
    run(m.close_todo(request_fn, stored["id"]))
    assert run(m.list_events(request_fn, [], "open", None, 20)) == []
    closed = run(m.list_events(request_fn, [], "closed", None, 20))
    assert [e["title"] for e in closed] == ["Renew domain"]


def test_errors_come_back_as_dayfile_errors(request_fn):
    with pytest.raises(m.DayfileError, match="404"):
        run(m.get_event(request_fn, "01ARZ3NDEKTSV4RRFFQ69G5FAV"))
    with pytest.raises(m.DayfileError, match="400"):
        run(m.list_events(request_fn, [], "bogus", None, 20))


def test_server_exposes_seven_tools_and_read_tools_are_marked_read_only(request_fn):
    server = m.build_server(request_fn)
    tools = {t.name: t for t in run(server.list_tools())}
    assert set(tools) == {
        "dayfile_list_events",
        "dayfile_get_event",
        "dayfile_new_events",
        "dayfile_add_event",
        "dayfile_suggest",
        "dayfile_close_todo",
        "dayfile_retract_event",
    }
    assert tools["dayfile_list_events"].annotations.read_only_hint is True
    assert tools["dayfile_new_events"].annotations.read_only_hint is True
    suggest = tools["dayfile_suggest"].annotations
    assert not (suggest and suggest.read_only_hint)
    write = tools["dayfile_add_event"].annotations
    assert not (write and write.read_only_hint)


def test_calling_a_tool_through_the_server(request_fn):
    server = m.build_server(request_fn)
    run(server.call_tool("dayfile_add_event", {"title": "hello", "tags": ["x"]}))
    result = run(server.call_tool("dayfile_list_events", {"tags": ["x"]}))
    assert "hello" in str(result)


def test_retract_hides_an_event_and_retracting_a_close_reopens_the_todo(request_fn):
    note = run(m.add_event(request_fn, "Typo note", None, [], False, 0, None))
    run(m.retract_event(request_fn, note["id"]))
    assert run(m.list_events(request_fn, [], "retracted", None, 20))[0]["id"] == note["id"]

    todo = run(m.add_event(request_fn, "Pay rent", None, [], True, 0, None))
    closing = run(m.close_todo(request_fn, todo["id"]))
    run(m.retract_event(request_fn, closing["id"]))
    reopened = run(m.list_events(request_fn, [], "open", None, 20))
    assert [e["title"] for e in reopened] == ["Pay rent"]


def test_server_reports_the_installed_version(request_fn):
    from importlib.metadata import version

    assert m._version() == version("dayfile") != ""
    server = m.build_server(request_fn)
    assert server._lowlevel_server.version == version("dayfile")


def test_close_todo_can_say_why(request_fn):
    stored = run(m.add_event(request_fn, "Renew domain", None, [], True, 0, None))
    closing = run(m.close_todo(request_fn, stored["id"], "Renewed through 2027."))
    assert closing["body"] == "Renewed through 2027."
    assert run(m.get_event(request_fn, stored["id"]))["status"] == "closed"


def test_retract_can_say_why(request_fn):
    stored = run(m.add_event(request_fn, "Typo", None, [], False, 0, None))
    retraction = run(m.retract_event(request_fn, stored["id"], "posted by mistake"))
    assert retraction["body"] == "posted by mistake"


def test_close_todo_takes_the_last_characters_of_an_id(request_fn):
    stored = run(m.add_event(request_fn, "Renew domain", None, [], True, 0, None))
    run(m.close_todo(request_fn, stored["id"][-6:]))
    assert run(m.get_event(request_fn, stored["id"]))["status"] == "closed"


def test_new_events_follows_the_log_from_a_cursor(request_fn):
    first = run(m.add_event(request_fn, "one", None, [], False, 0, None))
    page = run(m.new_events(request_fn, 0, None, 50))
    assert [e["id"] for e in page["events"]] == [first["id"]]
    assert page["cursor"] == first["seq"] and page["released_cursor"]
    second = run(m.add_event(request_fn, "two", None, [], False, 0, None))
    later = run(m.new_events(request_fn, page["cursor"], page["released_cursor"], 50))
    assert [e["id"] for e in later["events"]] == [second["id"]]
    assert run(m.new_events(request_fn, later["cursor"], None, 50))["events"] == []


def test_suggest_links_a_suggestion_to_its_event_and_never_makes_a_todo(request_fn):
    post = run(m.add_event(request_fn, "Dentist said floss", None, [], False, 0, None))
    out = run(m.suggest(request_fn, post["id"], "Buy floss", "You are out of it."))
    s = out["suggestion"]
    assert out["new"] is True
    assert s["tags"] == ["suggestion"] and s["body"] == "You are out of it."
    assert s["refs"] == [{"rel": "replies-to", "id": post["id"]}]
    assert s["source"] == {"id": "adapter:mcp", "ref": f"suggest:{post['id']}"}
    assert "status" not in s or s["status"] != "open"
    assert run(m.list_events(request_fn, [], "open", None, 20)) == []


def test_a_second_suggestion_for_the_same_event_is_a_no_op(request_fn):
    post = run(m.add_event(request_fn, "Car makes a noise", None, [], False, 0, None))
    first = run(m.suggest(request_fn, post["id"], "Book a garage", None))
    again = run(m.suggest(request_fn, post["id"], "Something else", None))
    assert again["new"] is False
    assert again["suggestion"]["id"] == first["suggestion"]["id"]
    assert again["suggestion"]["title"] == "Book a garage"
    assert len(run(m.list_events(request_fn, ["suggestion"], None, None, 20))) == 1


@pytest.mark.parametrize("tag", ["suggestion", "dayfile-admin", "heartbeat"])
def test_suggest_refuses_suggestions_and_housekeeping(request_fn, tag):
    post = run(m.add_event(request_fn, "internal", None, [tag], False, 0, None))
    with pytest.raises(m.DayfileError, match="no suggestions"):
        run(m.suggest(request_fn, post["id"], "x", None))


def test_suggest_refuses_closing_events_and_unknown_ids(request_fn):
    todo = run(m.add_event(request_fn, "Pay rent", None, [], True, 0, None))
    closing = run(m.close_todo(request_fn, todo["id"]))
    with pytest.raises(m.DayfileError, match="no suggestions"):
        run(m.suggest(request_fn, closing["id"], "x", None))
    with pytest.raises(m.DayfileError, match="404"):
        run(m.suggest(request_fn, "01ARZ3NDEKTSV4RRFFQ69G5FAV", "x", None))


def test_suggest_through_the_server_reports_refusals_as_tool_errors(request_fn):
    server = m.build_server(request_fn)
    post = run(m.add_event(request_fn, "hello", None, ["suggestion"], False, 0, None))
    from mcp.server.mcpserver.exceptions import ToolError

    with pytest.raises(ToolError, match="no suggestions"):
        run(server.call_tool("dayfile_suggest", {"event_id": post["id"], "title": "x"}))


def test_new_events_can_filter_by_tag_and_wait_at_most_ten_seconds():
    seen = []

    async def fake(method, path, body=None):
        seen.append(path)
        return 200, {"events": [], "cursor": 4, "released_cursor": "t"}

    run(m.new_events(fake, 4, None, 5, tags=["suggest"], wait=99))
    assert seen == ["/events?since_seq=4&limit=5&tag=suggest&wait=10"]


def test_a_scheduled_event_stays_hidden_until_its_time_and_can_still_be_retracted(request_fn):
    server = m.build_server(request_fn)
    run(
        server.call_tool(
            "dayfile_add_event", {"title": "later", "visible_at": "2999-01-01T09:00:00+02:00"}
        )
    )
    assert run(m.list_events(request_fn, [], None, None, 20)) == []
    stored = run(
        m.add_event(request_fn, "much later", None, [], False, 0, None, "2999-01-01T09:00:00+02:00")
    )
    assert stored["visible_at"] == "2999-01-01T07:00:00Z"
    assert run(m.retract_event(request_fn, stored["id"]))["refs"][0]["id"] == stored["id"]


def test_an_expired_event_leaves_the_list(request_fn):
    stored = run(
        m.add_event(request_fn, "gone", None, [], False, 0, None, None, "2000-01-01T00:00:00Z")
    )
    assert stored["expires_at"] == "2000-01-01T00:00:00Z"
    run(m.add_event(request_fn, "kept", None, [], False, 0, None, None, "2999-01-01T00:00:00Z"))
    assert [e["title"] for e in run(m.list_events(request_fn, [], None, None, 20))] == ["kept"]


@pytest.mark.parametrize("field", ["visible_at", "expires_at"])
def test_a_time_without_an_offset_is_refused(request_fn, field):
    server = m.build_server(request_fn)
    with pytest.raises(Exception, match="offset"):
        run(server.call_tool("dayfile_add_event", {"title": "x", field: "2999-01-01T09:00:00"}))


def test_list_events_is_newest_first_and_a_limit_keeps_the_newest(request_fn):
    for title in ("one", "two", "three"):
        run(m.add_event(request_fn, title, None, [], False, 0, None))
    found = run(m.list_events(request_fn, [], None, None, 2))
    assert [e["title"] for e in found] == ["three", "two"]


def test_list_events_pages_back_from_a_seq(request_fn):
    for title in ("one", "two", "three"):
        run(m.add_event(request_fn, title, None, [], False, 0, None))
    server = m.build_server(request_fn)
    newest = run(m.list_events(request_fn, [], None, None, 2))
    older = run(
        server.call_tool("dayfile_list_events", {"limit": 2, "before_seq": newest[-1]["seq"]})
    )
    assert "one" in str(older) and "three" not in str(older)


CHART = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
    '<desc>Bars show things.</desc><rect width="5" height="5" fill="#257de0"/></svg>'
)


def test_add_event_stores_a_chart_in_the_payload(request_fn):
    server = m.build_server(request_fn)
    run(server.call_tool("dayfile_add_event", {"title": "steps", "chart_svg": CHART}))
    stored = run(m.list_events(request_fn, [], None, None, 20))[0]
    assert stored["payload"] == {"chart_svg": CHART}
    dated = run(m.add_event(request_fn, "x", None, [], False, 0, "2026-12-01", chart_svg=CHART))
    assert dated["payload"] == {"due": "2026-12-01", "chart_svg": CHART}


@pytest.mark.parametrize(
    ("svg", "reason"),
    [
        (CHART.replace("<rect", "<script>x</script><rect"), "script"),
        (CHART.replace('fill="#257de0"', 'fill="url(https://e.com/x)"'), "https:"),
        (CHART.replace("</svg>", ""), "not well-formed"),
        ("<div/>", "start with <svg"),
        (CHART.replace("</svg>", "<!--" + "x" * 40_000 + "--></svg>"), "30000"),
    ],
)
def test_add_event_refuses_a_chart_the_log_would_not_draw(request_fn, svg, reason):
    server = m.build_server(request_fn)
    with pytest.raises(Exception, match=reason):
        run(server.call_tool("dayfile_add_event", {"title": "x", "chart_svg": svg}))
    assert run(m.list_events(request_fn, [], None, None, 20)) == []


def test_a_field_the_tool_does_not_have_is_refused_by_name_and_nothing_is_posted(request_fn):
    server = m.build_server(request_fn)
    with pytest.raises(Exception, match=r"no field payload.*chart_svg"):
        run(server.call_tool("dayfile_add_event", {"title": "x", "payload": {"a": 1}}))
    with pytest.raises(Exception, match="no fields links, source"):
        run(server.call_tool("dayfile_add_event", {"title": "x", "links": [], "source": "y"}))
    with pytest.raises(Exception, match="no field reason"):
        run(server.call_tool("dayfile_close_todo", {"id": "ABCDEF", "reason": "done"}))
    assert run(m.list_events(request_fn, [], None, None, 20)) == []


def test_every_tool_schema_says_it_takes_no_other_fields(request_fn):
    server = m.build_server(request_fn)
    for tool in run(server.list_tools()):
        assert tool.input_schema.get("additionalProperties") is False, tool.name


def test_posting_again_with_the_same_source_ref_returns_the_first_event(request_fn):
    server = m.build_server(request_fn)
    args = {"title": "retail sales", "tags": ["econ"], "source_ref": "retail-2026-11"}
    run(server.call_tool("dayfile_add_event", args))
    first = run(m.list_events(request_fn, [], None, None, 20))
    again = run(
        m.add_event(
            request_fn, "retail sales", None, ["econ"], False, 0, None, source_ref="retail-2026-11"
        )
    )
    assert len(first) == 1 and again["id"] == first[0]["id"]
    assert again["source"] == {"id": "adapter:mcp", "ref": "retail-2026-11"}
    assert len(run(m.list_events(request_fn, [], None, None, 20))) == 1
