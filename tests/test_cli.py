"""CLI in cli/: create, list and delete links against a real running server."""
import io
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import uvicorn

from app.main import create_app
from cli.shorten import main

TOKEN = "cli-s3cret"
ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def server(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    app = create_app(db_path=str(tmp_path / "t.db"), admin_token=TOKEN)
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    deadline = time.time() + 10
    while not srv.started:
        assert time.time() < deadline, "server did not start"
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    t.join(5)


def run(url, *args, token=TOKEN):
    out, err = io.StringIO(), io.StringIO()
    base = ["--url", url] + (["--token", token] if token else [])
    code = main(base + list(args), out=out, err=err)
    return code, out.getvalue(), err.getvalue()


def test_create_list_delete_roundtrip(server):
    code, out, err = run(server, "create", "https://example.com/a", "--code", "mine")
    assert code == 0, err
    assert out.strip() == f"{server}/mine -> https://example.com/a"

    code, out, _ = run(server, "create", "https://example.com/b")
    assert code == 0
    random_code = out.split()[0].rsplit("/", 1)[1]
    assert len(random_code) == 6

    code, out, _ = run(server, "list")
    assert code == 0
    lines = out.strip().splitlines()
    assert lines[0].split() == ["CODE", "CLICKS", "TARGET"]
    assert ["mine", "0", "https://example.com/a"] in [l.split() for l in lines[1:]]
    assert len(lines) == 3

    code, out, _ = run(server, "list", "--json")
    assert {l["code"] for l in json.loads(out)} == {"mine", random_code}

    assert run(server, "delete", "mine") == (0, "deleted mine\n", "")
    code, out, _ = run(server, "list", "--json")
    assert [l["code"] for l in json.loads(out)] == [random_code]


def test_list_empty(server):
    assert run(server, "list") == (0, "no links\n", "")


def test_missing_code_and_422_for_bad_code(server):
    code, _, err = run(server, "create", "https://example.com", "--code", "bad code!")
    assert code == 1 and "422" in err


def test_errors_are_reported_with_nonzero_exit(server):
    run(server, "create", "https://example.com", "--code", "dup")
    code, out, err = run(server, "create", "https://example.com", "--code", "dup")
    assert code == 1 and out == "" and "409" in err and "already exists" in err

    code, _, err = run(server, "create", "ftp://example.com")
    assert code == 1 and "http or https" in err

    code, _, err = run(server, "delete", "nope")
    assert code == 1 and "404" in err


def test_bad_or_missing_token(server, monkeypatch):
    code, _, err = run(server, "list", token="wrong")
    assert code == 1 and "token" in err
    monkeypatch.delenv("SHORTENER_TOKEN", raising=False)
    code, _, err = run(server, "list", token=None)
    assert code == 2 and "SHORTENER_TOKEN" in err


def test_unreachable_server():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]  # closed again: nothing listens here
    code, _, err = run(f"http://127.0.0.1:{port}", "list")
    assert code == 1 and "cannot reach" in err


def test_delete_code_is_url_quoted(server):
    code, _, err = run(server, "delete", "a/b")
    assert code == 1 and "404" in err  # not routed to some other endpoint


def test_runs_as_module_with_env_config(server):
    env = {**os.environ, "SHORTENER_URL": server, "SHORTENER_TOKEN": TOKEN}
    r = subprocess.run([sys.executable, "-m", "cli", "create", "https://example.com/m",
                        "--code", "mod"], cwd=ROOT, env=env, capture_output=True, text=True,
                       timeout=30)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == f"{server}/mod -> https://example.com/m"
    r = subprocess.run([sys.executable, "-m", "cli", "list"], cwd=ROOT, env=env,
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0 and "mod" in r.stdout
