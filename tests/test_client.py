"""M20: `pip install dayfile` is a client with no third-party packages; servers are extras."""

import http.server
import json
import subprocess
import sys
import threading
import tomllib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from dayfile import cli
from dayfile.app import create_app
from dayfile.auth.tokens import create_token
from dayfile.db import connect
from dayfile.web.client import http_fetch

ROOT = Path(__file__).resolve().parents[1]
SERVER_LIBS = {"cryptography", "fastapi", "jsonschema", "rfc8785", "uvicorn"}
BLOCK = SERVER_LIBS | {"starlette", "pydantic", "jinja2", "markdown_it", "multipart", "mcp"}
# Run the CLI in a fresh interpreter that cannot import any third-party library dayfile uses.
BARE = f"""
import sys
class Block:
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in {BLOCK!r}:
            raise ModuleNotFoundError(f"No module named {{name!r}}", name=name)
sys.meta_path.insert(0, Block())
from dayfile.cli import main
sys.exit(main(sys.argv[1:]))
"""
EVENT = {
    "id": "01ARZ3NDEKTSV4RRFFQ69G5FAV",
    "seq": 1,
    "title": "Renew domain",
    "visible_at": "2026-12-01T10:00:00Z",
    "status": "open",
    "tags": ["todo"],
}


def bare(*argv, env=None):
    return subprocess.run(
        [sys.executable, "-c", BARE, *argv], capture_output=True, text=True, timeout=60, env=env
    )


class Stub:
    def __init__(self, status=200, body=None, headers=None):
        self.seen = []
        stub = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.answer()

            def do_POST(self):
                self.rfile.read(int(self.headers.get("content-length", 0)))
                self.answer()

            def answer(self):
                stub.seen.append((self.command, self.path, dict(self.headers)))
                raw = json.dumps(body).encode() if not isinstance(body, bytes) else body
                self.send_response(status)
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *a):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def stub():
    made = []

    def make(**kw):
        made.append(Stub(**kw))
        return made[-1]

    yield make
    for s in made:
        s.server.shutdown()
        s.server.server_close()


def packages(requirements):
    return {r.split(">")[0].split("=")[0].split("[")[0].strip() for r in requirements}


def test_the_base_install_has_no_dependencies_and_web_includes_the_server():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    extras = project["optional-dependencies"]
    assert project["dependencies"] == []
    assert packages(extras["server"]) == SERVER_LIBS
    assert set(extras["server"]) < set(extras["web"])

    assert set(extras["all"]) == set(extras["web"]) | set(extras["mcp"])
    assert len(extras["all"]) == len(set(extras["all"]))


def test_the_client_posts_lists_and_shows_without_third_party_packages(stub):
    s = stub(status=201, body=[EVENT])
    r = bare("--url", s.url, "add", "Renew domain", "--todo")
    assert r.returncode == 0, r.stderr
    r = bare("--url", s.url, "close", "9G5FAV", "--note", "done")
    assert r.returncode == 0, r.stderr
    s = stub(body={"events": [EVENT]})
    r = bare("list", "--url", s.url, "--tag", "todo", "--status", "open")
    assert r.returncode == 0, r.stderr
    assert "9g5fav" in r.stdout and "Renew domain" in r.stdout and "open" in r.stdout
    assert s.seen[0][1] == "/events?limit=20&tag=todo&status=open"
    s = stub(body={**EVENT, "body": "before March"})
    r = bare("show", "9G5FAV", "--url", s.url)
    assert r.returncode == 0 and "before March" in r.stdout and EVENT["id"] in r.stdout


@pytest.mark.parametrize(
    "argv, extra",
    [
        (["add", "x", "--db", "{db}"], "server"),
        (["serve"], "server"),
        (["web"], "web"),
    ],
)
def test_server_commands_name_the_extra_to_install(tmp_path, argv, extra):
    r = bare(*[a.replace("{db}", str(tmp_path / "d.db")) for a in argv])
    assert r.returncode == 1 and f"dayfile[{extra}]" in r.stderr
    assert "Traceback" not in r.stderr


def test_list_sends_the_read_token_and_never_follows_a_redirect(stub, monkeypatch, capsys):
    monkeypatch.setenv("DAYFILE_READ_TOKEN", "abc.def")
    other = stub(body={"events": []})
    s = stub(status=302, body=b"", headers={"Location": other.url + "/events"})
    assert cli.main(["list", "--url", s.url]) == 1
    assert s.seen[0][2]["Authorization"] == "Bearer abc.def"
    assert other.seen == []
    assert "302" in capsys.readouterr().err


@pytest.mark.parametrize("status, body", [(401, {"error": "no"}), (502, b"<html>bad</html>")])
def test_list_and_add_report_a_failure_without_a_traceback(stub, capsys, status, body):
    s = stub(status=status, body=body)
    assert cli.main(["list", "--url", s.url]) == 1
    assert cli.main(["--url", s.url, "add", "x"]) == 1
    err = capsys.readouterr().err
    assert str(status) in err


def test_an_unreachable_server_is_reported(capsys):
    assert cli.main(["list", "--url", "http://127.0.0.1:9"]) == 1
    assert "cannot reach" in capsys.readouterr().err


def test_terminal_control_characters_never_reach_the_terminal(stub, capsys):
    nasty = {**EVENT, "title": "a\x1b]0;owned\x07b‮", "body": "line\n\x1b[2Jtwo"}
    assert cli.main(["list", "--url", stub(body={"events": [nasty]}).url]) == 0
    assert cli.main(["show", "9G5FAV", "--url", stub(body=nasty).url]) == 0
    out = capsys.readouterr().out
    assert not any(c in out for c in "\x1b\x07‮")
    assert "line\n" in out


def test_list_and_show_read_a_local_database(tmp_path, capsys):
    db = str(tmp_path / "d.db")
    assert cli.main(["add", "Mine", "--todo", "--db", db]) == 0
    assert cli.main(["add", "Family", "--audience", "family", "--db", db]) == 0
    event_id = capsys.readouterr().out.split()[0]
    assert cli.main(["list", "--db", db]) == 0
    out = capsys.readouterr().out
    assert out.index("Family") < out.index("Mine")  # newest first; the operator sees every label
    assert cli.main(["show", event_id[-6:], "--db", db, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["title"] == "Mine"
    assert cli.main(["list", "--db", str(tmp_path / "typo.db")]) == 1
    assert not (tmp_path / "typo.db").exists()


def test_list_reads_a_real_server(tmp_path, capsys):
    api = TestClient(create_app(tmp_path / "log.db"))
    conn = connect(tmp_path / "log.db")
    try:
        read = create_token(conn, ["self"]).value
        write = create_token(conn, ["self"], write_sources=["t"]).value
    finally:
        conn.close()
    api.post("/events", json={"title": "Hello"}, headers={"Authorization": f"Bearer {write}"})

    def get(url):
        r = api.get(url.removeprefix("http://x"), headers={"Authorization": f"Bearer {read}"})
        return r.status_code, r.json()

    assert cli.main(["list", "--url", "http://x", "--json"], get=get) == 0
    assert [e["title"] for e in json.loads(capsys.readouterr().out)] == ["Hello"]


def test_serve_and_web_start_the_servers(monkeypatch, tmp_path):
    ran = []
    monkeypatch.setattr("uvicorn.run", lambda app, **kw: ran.append((app, kw)))
    for name in ("DAYFILE_DB", "DAYFILE_API_URL", "DAYFILE_SINGLE_LOG", "DAYFILE_WRITE_TOKEN_FILE"):
        monkeypatch.setenv(name, "")
    assert cli.main(["serve", "--db", str(tmp_path / "s.db"), "--port", "9000"]) == 0
    assert ran[-1] == ("dayfile.app:app", {"host": "127.0.0.1", "port": 9000})
    import os

    assert os.environ["DAYFILE_DB"] == str(tmp_path / "s.db")
    token_file = str(tmp_path / "wt")
    assert cli.main(["web", "--url", "https://me.example", "--write-token-file", token_file]) == 0
    assert ran[-1] == ("dayfile.web:app", {"host": "127.0.0.1", "port": 8001})
    assert os.environ["DAYFILE_API_URL"] == "https://me.example"
    assert os.environ["DAYFILE_SINGLE_LOG"] == "1"
    assert os.environ["DAYFILE_WRITE_TOKEN_FILE"] == token_file


def test_the_single_log_web_view_names_the_real_server_in_the_host_header(stub):
    s = stub(body={"events": []})
    http_fetch(s.url, "")("log", "tok", [])
    assert s.seen[0][2]["Host"] == s.url.removeprefix("http://")


def test_the_single_log_web_view_signs_in_against_a_server_that_checks_the_host(stub):
    from dayfile.web import create_web_app

    s = stub(body={"events": []})
    import os

    before = os.environ.get("DAYFILE_API_URL")
    os.environ["DAYFILE_API_URL"] = s.url
    try:
        web = TestClient(
            create_web_app(single_log=True, secure_cookies=False), follow_redirects=False
        )
    finally:
        if before is None:
            del os.environ["DAYFILE_API_URL"]
        else:
            os.environ["DAYFILE_API_URL"] = before
    token = "0123456789ab." + "A" * 43
    r = web.post("/login", data={"token": token}, headers={"Origin": "http://testserver"})
    assert r.status_code == 303
    assert s.seen[0][2]["Host"] == s.url.removeprefix("http://")


def test_list_pages_back_and_says_how_to_go_further(stub, capsys):
    s = stub(body={"events": [EVENT], "older_seq": 7})
    assert cli.main(["list", "--url", s.url, "--before", "12"]) == 0
    assert s.seen[0][1] == "/events?limit=20&before_seq=12"
    assert "--before 7" in capsys.readouterr().err


def test_list_pages_back_through_a_database_file(tmp_path, capsys):
    db = str(tmp_path / "d.db")
    for title in ("one", "two", "three"):
        assert cli.main(["add", title, "--db", db]) == 0
    capsys.readouterr()
    assert cli.main(["list", "--db", db, "--limit", "2"]) == 0
    out = capsys.readouterr()
    assert "three" in out.out and "one" not in out.out and "--before 2" in out.err
    assert cli.main(["list", "--db", db, "--limit", "2", "--before", "2"]) == 0
    out = capsys.readouterr()
    assert "one" in out.out and "two" not in out.out and "--before" not in out.err
