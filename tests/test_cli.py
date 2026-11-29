import pytest

from dayfile import cli
from dayfile.db import connect
from dayfile.models import validate_event


def build(*argv):
    return cli.build_event(cli.parse_args(["add", *argv]))


def test_minimal_add_is_valid_and_has_no_tags():
    ev = build("Buy milk")
    validate_event(ev)
    assert "tags" not in ev
    assert ev["title"] == "Buy milk"
    assert ev["source"]["id"] == "adapter:cli"
    assert ev["source"]["ref"] == ev["id"]
    assert ev["occurred_at"].endswith("Z")


def test_tags_due_and_visible_at():
    ev = build("Renew passport", "--tag", "admin", "--tag", "family", "--due", "2026-11-14",
               "--visible-at", "2026-11-07T11:00:00+02:00")  # fmt: skip
    validate_event(ev)
    assert ev["tags"] == ["admin", "family", "todo"]  # a due date makes it a to-do
    assert ev["payload"] == {"due": "2026-11-14"}
    assert ev["visible_at"] == "2026-11-07T09:00:00Z"


def test_todo_flag_urgency_body_audience():
    ev = build("x", "--todo", "--due", "2026-11-14", "--urgency", "2", "--body", "details",
               "--audience", "family")  # fmt: skip
    validate_event(ev)
    assert ev["tags"] == ["todo"]
    assert (ev["urgency"], ev["body"], ev["audience"]) == (2, "details", ["family"])


def test_naive_visible_at_is_rejected():
    with pytest.raises(SystemExit):
        build("x", "--visible-at", "2026-11-07T09:00:00")


def test_main_posts_event_and_prints_seq(capsys):
    sent = {}

    def fake_post(url, events):
        sent["url"], sent["events"] = url, events
        return 201, {**events[0], "seq": 7}

    code = cli.main(["--url", "http://x:1", "add", "Buy milk"], post=fake_post)
    assert code == 0
    assert sent["url"] == "http://x:1/events"
    assert sent["events"][0]["title"] == "Buy milk"
    assert "seq 7" in capsys.readouterr().out


def test_main_reports_server_rejection(capsys):
    code = cli.main(["add", "x"], post=lambda url, events: (422, {"error": "bad title"}))
    assert code == 1
    assert "bad title" in capsys.readouterr().err


def test_add_with_db_writes_directly_without_a_server(tmp_path, capsys):
    db = tmp_path / "d.db"

    def no_network(url, events):
        raise AssertionError("must not contact a server")

    assert cli.main(["add", "direct note", "--tag", "x", "--db", str(db)], post=no_network) == 0
    assert "seq 1" in capsys.readouterr().out
    conn = connect(db)
    row = conn.execute("SELECT title, source_id FROM events").fetchone()
    assert (row["title"], row["source_id"]) == ("direct note", "adapter:cli")


def test_add_with_db_reports_invalid_events(tmp_path, capsys):
    assert cli.main(["add", "", "--db", str(tmp_path / "d.db")]) == 1  # empty title is invalid
    assert "dayfile:" in capsys.readouterr().err


def test_feed_commands_create_list_publish_and_delete(tmp_path, capsys):
    from dayfile.cli import main

    db = str(tmp_path / "d.db")
    assert main(["feed", "set", "work", "--tag", "work", "--status", "open", "--db", db]) == 0
    assert "private, served at /f/work.json" in capsys.readouterr().out
    assert main(["feed", "set", "work", "--public", "--title", "Work", "--db", db]) == 0
    capsys.readouterr()
    main(["feed", "list", "--db", db])
    listing = capsys.readouterr().out
    assert "work" in listing and "public" in listing and "tag=work&status=open" in listing
    assert main(["feed", "delete", "work", "--db", db]) == 0
    assert main(["feed", "delete", "work", "--db", db]) == 1
    assert main(["feed", "set", "Bad_Name", "--db", db]) == 1
    assert main(["feed", "set", "default", "--tag", "x", "--db", db]) == 1


@pytest.mark.parametrize("raw", ["tok\r\n", " tok\n", "tok"])
def test_token_env_var_loses_stray_whitespace(monkeypatch, raw):
    monkeypatch.setenv("DAYFILE_WRITE_TOKEN", raw)
    assert cli.env_token("DAYFILE_WRITE_TOKEN") == "tok"


def test_blank_or_missing_token_env_var_is_none(monkeypatch):
    monkeypatch.setenv("DAYFILE_WRITE_TOKEN", "\r\n")
    assert cli.env_token("DAYFILE_WRITE_TOKEN") is None
    monkeypatch.delenv("DAYFILE_WRITE_TOKEN")
    assert cli.env_token("DAYFILE_WRITE_TOKEN") is None


def test_close_builds_an_event_that_completes_the_target_with_a_note():
    target = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
    ev = cli.build_close_event(cli.parse_args(["close", target, "--note", "all green"]))
    assert ev["refs"] == [{"rel": "completes", "id": target}]
    assert ev["body"] == "all green" and "title" not in ev  # the title is inherited


def test_close_and_retract_take_tags():
    target = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
    ev = cli.build_close_event(
        cli.parse_args(["close", target, "--tag", "reviewed", "--tag", "ok"])
    )
    assert ev["tags"] == ["reviewed", "ok"]
    ev = cli.build_close_event(cli.parse_args(["retract", target]))
    assert "tags" not in ev


def test_close_writes_straight_to_the_database_and_closes_the_todo(tmp_path, capsys):
    db_path = tmp_path / "d.db"
    assert cli.main(["add", "Renew domain", "--todo", "--db", str(db_path)]) == 0
    todo_id = capsys.readouterr().out.split()[0]
    assert cli.main(["close", todo_id, "--note", "done", "--db", str(db_path)]) == 0
    conn = connect(db_path)
    try:
        rows = conn.execute("SELECT count(*) FROM events").fetchone()[0]
        status = conn.execute(
            "SELECT 1 FROM lifecycle_edges WHERE target_id = ?", (todo_id,)
        ).fetchone()
    finally:
        conn.close()
    assert rows == 2 and status is not None


def test_retract_builds_an_event_that_retracts_the_target():
    target = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
    ev = cli.build_close_event(cli.parse_args(["retract", target, "--note", "typo"]))
    assert ev["refs"] == [{"rel": "retracts", "id": target}] and ev["body"] == "typo"


def test_close_takes_the_last_characters_of_an_id(tmp_path, capsys):
    db_path = tmp_path / "d.db"
    assert cli.main(["add", "Renew domain", "--todo", "--db", str(db_path)]) == 0
    todo_id = capsys.readouterr().out.split()[0]
    assert cli.main(["close", todo_id[-6:], "--db", str(db_path)]) == 0
    conn = connect(db_path)
    try:
        status = conn.execute(
            "SELECT 1 FROM lifecycle_edges WHERE target_id = ?", (todo_id,)
        ).fetchone()
    finally:
        conn.close()
    assert status is not None
    assert cli.main(["close", "ZZZZZZ", "--db", str(db_path)]) == 1
    assert "no event ends in" in capsys.readouterr().err
