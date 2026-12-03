import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fastapi.testclient import TestClient

from dayfile import mcp_server as m
from dayfile import suggest as s
from dayfile.app import create_app
from dayfile.auth.tokens import create_token
from dayfile.db import connect

pytest.importorskip("mcp")

CFG = s.ModelConfig("http://model.invalid/v1", "tiny", key="sk-secret-model-key")


@pytest.fixture
def request_fn(tmp_path):
    db = tmp_path / "d.db"
    client = TestClient(create_app(db))
    conn = connect(db)
    write = create_token(conn, ["self"], write_sources=["agent:suggest"]).value
    read = create_token(conn, ["self"]).value
    conn.close()

    async def call(method, path, body=None):
        headers = {"Authorization": f"Bearer {read if method == 'GET' else write}"}
        r = client.request(method, path, json=body, headers=headers)
        return r.status_code, r.json()

    return call


def run(coro):
    return asyncio.run(coro)


def opener(request_fn):
    from mcp import Client

    return lambda: Client(m.build_server(request_fn))


class FakeModel:
    """Answers chat requests from a script: each entry is a function of the request body."""

    def __init__(self, *script):
        self.script = list(script)
        self.requests = []

    def __call__(self, url, body, headers, timeout):
        self.requests.append((url, body, headers))
        step = self.script.pop(0)
        return {"choices": [{"message": step(body)}]}


def calls(*pairs):
    """An assistant message asking for tool calls given as (name, arguments) pairs."""
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {"id": f"c{i}", "type": "function", "function": {"name": n, "arguments": a}}
            for i, (n, a) in enumerate(pairs)
        ],
    }


def text(t):
    return {"role": "assistant", "content": t}


def event_id(body):
    """The id of the event shown to the model in this request."""
    return body["messages"][1]["content"].split("\n")[0].removeprefix("id: ")


def suggest_for(title):
    return lambda body: calls(
        ("dayfile_suggest", json.dumps({"event_id": event_id(body), "title": title}))
    )


def follow(request_fn, state, model, log, every=False):
    run(s.follow(opener(request_fn), state, CFG, 0, True, post=model, log=log.append, every=every))


def add(request_fn, title, tags=("suggest",)):
    return run(m.add_event(request_fn, title, None, list(tags), False, 0, None))


def test_first_pass_starts_at_the_end_of_the_log_and_asks_the_model_nothing(request_fn, tmp_path):
    add(request_fn, "old history")
    state, model, log = tmp_path / "st.json", FakeModel(), []
    follow(request_fn, state, model, log)
    assert model.requests == []
    assert json.loads(state.read_text())["since_seq"] == 1


def test_a_new_event_gets_one_linked_suggestion(request_fn, tmp_path):
    state, log = tmp_path / "st.json", []
    follow(request_fn, state, FakeModel(), log)
    post = add(request_fn, "Dentist said floss daily")
    model = FakeModel(suggest_for("Buy floss"), lambda b: text("Done."))
    follow(request_fn, state, model, log)
    found = run(m.list_events(request_fn, ["suggestion"], None, None, 20))
    assert [e["title"] for e in found] == ["Buy floss"]
    assert found[0]["refs"] == [{"rel": "replies-to", "id": post["id"]}]
    assert log == [f"suggested for {post['id']}: Buy floss"]
    first = model.requests[0][1]
    assert "Dentist said floss daily" in first["messages"][1]["content"]
    names = {t["function"]["name"] for t in first["tools"]}
    assert names == set(s.MODEL_TOOLS)


def test_the_suggestion_itself_is_never_shown_to_the_model(request_fn, tmp_path):
    state, log = tmp_path / "st.json", []
    follow(request_fn, state, FakeModel(), log)
    add(request_fn, "Car makes a noise")
    follow(request_fn, state, FakeModel(suggest_for("Book a garage"), lambda b: text("ok")), log)
    quiet = FakeModel()
    follow(request_fn, state, quiet, log)
    assert quiet.requests == []


def test_a_model_with_nothing_to_say_posts_nothing(request_fn, tmp_path):
    state, log = tmp_path / "st.json", []
    follow(request_fn, state, FakeModel(), log)
    add(request_fn, "Weather was nice")
    follow(request_fn, state, FakeModel(lambda b: text("none")), log)
    assert run(m.list_events(request_fn, ["suggestion"], None, None, 20)) == []
    assert len(log) == 1 and log[0].startswith("none for ")


def test_the_model_cannot_use_writing_tools_other_than_suggest(request_fn, tmp_path):
    state, log = tmp_path / "st.json", []
    follow(request_fn, state, FakeModel(), log)
    todo = run(m.add_event(request_fn, "Pay rent", None, ["suggest"], True, 0, None))
    model = FakeModel(
        lambda b: calls(
            ("dayfile_close_todo", json.dumps({"id": todo["id"]})),
            ("dayfile_add_event", json.dumps({"title": "injected", "todo": True})),
            ("dayfile_suggest", "{not json"),
        ),
        lambda b: text("none"),
    )
    follow(request_fn, state, model, log)
    assert run(m.get_event(request_fn, todo["id"]))["status"] == "open"
    assert [e["title"] for e in run(m.list_events(request_fn, [], None, None, 20))] == ["Pay rent"]
    answers = [msg["content"] for msg in model.requests[1][1]["messages"] if msg["role"] == "tool"]
    assert answers == [
        "error: no tool named 'dayfile_close_todo'",
        "error: no tool named 'dayfile_add_event'",
        "error: arguments are not valid JSON",
    ]


def test_arguments_already_decoded_as_an_object_work(request_fn, tmp_path):
    state, log = tmp_path / "st.json", []
    follow(request_fn, state, FakeModel(), log)
    add(request_fn, "hello")
    follow(request_fn, state, FakeModel(lambda b: calls(("dayfile_suggest", {"title": "Go"}))), log)
    found = run(m.list_events(request_fn, ["suggestion"], None, None, 20))
    assert [e["title"] for e in found] == ["Go"]


def test_arguments_that_are_not_an_object_are_refused(request_fn, tmp_path):
    state, log = tmp_path / "st.json", []
    follow(request_fn, state, FakeModel(), log)
    add(request_fn, "hello")
    model = FakeModel(lambda b: calls(("dayfile_suggest", [1])), lambda b: text("none"))
    follow(request_fn, state, model, log)
    answer = model.requests[1][1]["messages"][-1]["content"]
    assert answer == "error: arguments must be a JSON object"


def test_tool_errors_go_back_to_the_model(request_fn, tmp_path):
    state, log = tmp_path / "st.json", []
    follow(request_fn, state, FakeModel(), log)
    add(request_fn, "hello")
    bad = json.dumps({"title": ""})
    model = FakeModel(lambda b: calls(("dayfile_suggest", bad)), lambda b: text("none"))
    follow(request_fn, state, model, log)
    answer = model.requests[1][1]["messages"][-1]["content"]
    assert answer.startswith("error:") and "422" in answer
    assert len(log) == 1 and "failed (1 of 3)" in log[0]  # not saved, so not treated as done


def test_a_failing_model_keeps_the_cursor_so_the_event_is_tried_again(request_fn, tmp_path):
    state, log = tmp_path / "st.json", []
    follow(request_fn, state, FakeModel(), log)
    before = state.read_text()
    add(request_fn, "Flight moved to 9am")

    def broken(url, body, headers, timeout):
        raise s.ModelError("model endpoint answered 503: busy", outage=True)

    follow(request_fn, state, broken, log)
    assert state.read_text() == before
    assert log == ["pass failed, will retry: model endpoint answered 503: busy"]
    follow(request_fn, state, FakeModel(suggest_for("Leave earlier"), lambda b: text("ok")), log)
    assert len(run(m.list_events(request_fn, ["suggestion"], None, None, 20))) == 1


def test_the_model_is_asked_at_most_max_steps_times_per_event(request_fn, tmp_path):
    state, log = tmp_path / "st.json", []
    follow(request_fn, state, FakeModel(), log)
    add(request_fn, "loop me")
    looping = [lambda b: calls(("dayfile_list_events", "{}"))] * s.MAX_STEPS
    model = FakeModel(*looping)
    follow(request_fn, state, model, log)
    assert len(model.requests) == s.MAX_STEPS


def test_the_model_key_goes_only_in_the_authorization_header(request_fn, tmp_path):
    state, log = tmp_path / "st.json", []
    follow(request_fn, state, FakeModel(), log)
    add(request_fn, "secret check")
    model = FakeModel(suggest_for("Do it"), lambda b: text("ok"))
    follow(request_fn, state, model, log)
    url, body, headers = model.requests[0]
    assert url == "http://model.invalid/v1/chat/completions"
    assert headers == {"Authorization": "Bearer sk-secret-model-key"}
    assert CFG.key not in json.dumps(body) and not any(CFG.key in line for line in log)


def test_long_bodies_are_shortened_for_the_model():
    shown = s.describe({"id": "X", "title": "t", "body": "a" * (s.BODY_LIMIT + 50)})
    assert shown.endswith("[shortened]") and len(shown) < s.BODY_LIMIT + 100


def test_http_post_sends_json_and_reports_http_errors():
    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            seen["auth"] = self.headers["Authorization"]
            seen["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            status = 429 if seen["body"].get("fail") else 200
            payload = b'{"choices": []}' if status == 200 else b"slow down"
            self.send_response(status)
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/v1/chat/completions"
    try:
        assert s.http_post(url, {}, {"Authorization": "Bearer k"}, 5) == {"choices": []}
        assert seen["auth"] == "Bearer k"
        with pytest.raises(s.ModelError, match="429: slow down"):
            s.http_post(url, {"fail": True}, {}, 5)
        with pytest.raises(s.ModelError, match="unexpected answer"):
            s.chat(s.ModelConfig(url.removesuffix("/chat/completions"), "m"), [], [], s.http_post)
    finally:
        server.shutdown()


def test_the_cli_needs_a_model_and_tokens(monkeypatch, capsys, tmp_path):
    from dayfile.cli import main

    for name in ("DAYFILE_MODEL_URL", "DAYFILE_MODEL", "DAYFILE_READ_TOKEN", "DAYFILE_WRITE_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    assert main(["suggest", "--once", "--state", str(tmp_path / "s.json")]) == 2
    assert "--model-url" in capsys.readouterr().err
    argv = ["suggest", "--once", "--model-url", "http://x/v1", "--model", "m"]
    assert main(argv) == 2
    assert "DAYFILE_READ_TOKEN" in capsys.readouterr().err


def test_only_events_tagged_suggest_reach_the_model_unless_every_is_set(request_fn, tmp_path):
    state, log = tmp_path / "st.json", []
    follow(request_fn, state, FakeModel(), log)
    add(request_fn, "private note", ())
    quiet = FakeModel()
    follow(request_fn, state, quiet, log)
    assert quiet.requests == []
    add(request_fn, "shown to the model", ())
    model = FakeModel(*[lambda b: text("none")] * 2)
    follow(request_fn, state, model, log, every=True)
    assert "shown to the model" in model.requests[-1][1]["messages"][1]["content"]


def test_a_request_the_model_keeps_failing_on_is_skipped_after_three_tries(request_fn, tmp_path):
    state, log = tmp_path / "st.json", []
    follow(request_fn, state, FakeModel(), log)
    add(request_fn, "poison")
    good = add(request_fn, "fine")

    def model(url, body, headers, timeout):
        if "title: poison" in body["messages"][1]["content"]:
            raise s.ModelError("model endpoint answered 400: too long")
        return {"choices": [{"message": suggest_for("Do it")(body)}]}

    for _ in range(3):
        follow(request_fn, state, model, log)
    found = run(m.list_events(request_fn, ["suggestion"], None, None, 20))
    assert [e["refs"][0]["id"] for e in found] == [good["id"]]
    assert any("skipped" in line for line in log)


def test_an_unusable_answer_is_skipped_too(request_fn, tmp_path):
    state, log = tmp_path / "st.json", []
    follow(request_fn, state, FakeModel(), log)
    add(request_fn, "odd")
    odd = lambda *a: {"choices": [{"message": None}]}  # noqa: E731
    for _ in range(3):
        follow(request_fn, state, odd, log)
    assert "skipped" in log[-1]


def test_an_outage_never_uses_up_the_tries(request_fn, tmp_path):
    state, log = tmp_path / "st.json", []
    follow(request_fn, state, FakeModel(), log)
    add(request_fn, "wait for me")

    def down(*a):
        raise s.ModelError("connection refused", outage=True)

    for _ in range(5):
        follow(request_fn, state, down, log)
    follow(request_fn, state, FakeModel(suggest_for("Here")), log)
    assert len(run(m.list_events(request_fn, ["suggestion"], None, None, 20))) == 1


def test_finished_events_are_not_asked_again_when_a_later_one_fails(request_fn, tmp_path):
    state, log = tmp_path / "st.json", []
    follow(request_fn, state, FakeModel(), log)
    add(request_fn, "first")
    add(request_fn, "second")
    asked = []

    def model(url, body, headers, timeout):
        asked.append(body["messages"][1]["content"])
        if "title: second" in asked[-1]:
            raise s.ModelError("down", outage=True)
        return {"choices": [{"message": text("none")}]}

    follow(request_fn, state, model, log)
    follow(request_fn, state, model, log)
    assert sum("title: first" in a for a in asked) == 1


def test_a_suggestion_always_lands_on_the_event_that_was_shown(request_fn, tmp_path):
    state, log = tmp_path / "st.json", []
    other = add(request_fn, "other", ())
    follow(request_fn, state, FakeModel(), log)
    post = add(request_fn, "shown")
    args = json.dumps({"event_id": other["id"], "title": "Do it"})
    model = FakeModel(lambda b: calls(("dayfile_suggest", args)))
    follow(request_fn, state, model, log)
    found = run(m.list_events(request_fn, ["suggestion"], None, None, 20))
    assert found[0]["refs"][0]["id"] == post["id"]
    assert len(model.requests) == 1  # nothing more to ask once the suggestion is saved


def test_the_model_key_is_removed_from_logged_errors(request_fn, tmp_path):
    state, log = tmp_path / "st.json", []
    follow(request_fn, state, FakeModel(), log)
    add(request_fn, "x")

    def echo(*a):
        raise s.ModelError(f"bad key {CFG.key}", outage=True)

    follow(request_fn, state, echo, log)
    assert log and CFG.key not in log[0]


@pytest.mark.parametrize("code,outage", [(401, True), (429, True), (503, True), (400, False)])
def test_which_http_errors_count_as_an_outage(code, outage):
    assert s.is_outage(code) is outage


def test_extra_model_options_are_sent_but_cannot_replace_the_tools():
    model = FakeModel(lambda b: text("none"))
    options = {"chat_template_kwargs": {"enable_thinking": False}, "tools": ["other"]}
    s.chat(s.ModelConfig("http://x/v1", "m", options=options), [], ["real"], model)
    body = model.requests[0][1]
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert body["tools"] == ["real"]


@pytest.mark.parametrize("bad", ["{oops", "[1]"])
def test_the_cli_refuses_model_options_that_are_not_a_json_object(monkeypatch, capsys, bad):
    from dayfile.cli import main

    monkeypatch.setenv("DAYFILE_READ_TOKEN", "r")
    monkeypatch.setenv("DAYFILE_WRITE_TOKEN", "w")
    argv = ["suggest", "--once", "--model-url", "http://x/v1", "--model", "m"]
    assert main([*argv, "--model-options", bad]) == 2
    assert "JSON object" in capsys.readouterr().err


# --- dayfile suggest <id> ---------------------------------------------------------


def one(request_fn, event_id, model, log):
    return run(s.suggest_one(opener(request_fn), event_id, CFG, post=model, log=log.append))


@pytest.mark.parametrize("short", [False, True])
def test_one_event_gets_a_suggestion_by_id_without_the_tag(request_fn, short):
    post, log = add(request_fn, "Car makes a noise", ()), []
    wanted = post["id"][-6:].lower() if short else post["id"]
    assert one(request_fn, wanted, FakeModel(suggest_for("Book a garage")), log) == 0
    found = run(m.list_events(request_fn, ["suggestion"], None, None, 20))
    assert found[0]["refs"] == [{"rel": "replies-to", "id": post["id"]}]
    assert log == [f"suggested for {post['id']}: Book a garage"]


def test_asking_again_for_one_event_reports_the_first_suggestion(request_fn):
    post, log = add(request_fn, "Car makes a noise", ()), []
    one(request_fn, post["id"], FakeModel(suggest_for("Book a garage")), log)
    assert one(request_fn, post["id"], FakeModel(suggest_for("Sell it")), log) == 0
    assert log[-1] == f"already suggested for {post['id']}: Book a garage"
    assert len(run(m.list_events(request_fn, ["suggestion"], None, None, 20))) == 1


def test_one_event_with_nothing_to_suggest(request_fn):
    post, log = add(request_fn, "Nice weather", ()), []
    assert one(request_fn, post["id"], FakeModel(lambda b: text("none")), log) == 0
    assert log == [f"none for {post['id']}"]


def test_one_event_that_takes_no_suggestions_never_reaches_the_model(request_fn):
    post, log, model = add(request_fn, "internal", ("heartbeat",)), [], FakeModel()
    assert one(request_fn, post["id"], model, log) == 1
    assert model.requests == [] and "no suggestions" in log[0]


def test_one_unknown_event_or_a_failing_model_is_an_error(request_fn):
    log = []
    assert one(request_fn, "ZZZZZZ", FakeModel(), log) == 1 and "404" in log[0]
    post = add(request_fn, "x", ())

    def down(*a):
        raise s.ModelError(f"refused {CFG.key}", outage=True)

    assert one(request_fn, post["id"], down, log) == 1
    assert "refused" in log[1] and CFG.key not in log[1]


@pytest.mark.parametrize("flag", ["--all", "--once"])
def test_the_cli_refuses_an_id_with_flags_that_follow_the_log(capsys, flag):
    from dayfile.cli import main

    assert main(["suggest", "ABCDEF", flag]) == 2
    assert flag in capsys.readouterr().err


def test_the_cli_runs_one_event_and_leaves_the_state_file_alone(monkeypatch, tmp_path):
    from dayfile.cli import main

    seen = []

    async def fake(open_client, event_id, cfg):
        seen.append((event_id, cfg.model))
        return 0

    monkeypatch.setattr(s, "suggest_one", fake)
    monkeypatch.setenv("DAYFILE_READ_TOKEN", "r")
    monkeypatch.setenv("DAYFILE_WRITE_TOKEN", "w")
    state = tmp_path / "s.json"
    argv = ["suggest", "abc123", "--model-url", "http://x/v1", "--model", "m"]
    assert main([*argv, "--state", str(state)]) == 0
    assert seen == [("abc123", "m")] and not state.exists()
