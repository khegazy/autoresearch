"""The scripts in ``hooks/`` (package 14): what each prints for what the lab answers, and how each fails.

A scripted stand-in for the lab runs on the loopback interface; the script under test is the real
file, started as Claude Code starts it (a fresh interpreter, ``-I``, JSON on standard input).
``test_lab_view.py`` tests the lab's side of the same routes.
"""

from __future__ import annotations

import base64
import http.server
import json
import socket
import stat
import threading
import time
from pathlib import Path
from typing import ClassVar

import pytest
from autoresearch.agent import write_managed_settings

from helpers import run_hook

HOOKS = Path(__file__).parent.parent / "hooks"
NEWS = {"text": "[lab] News from the lab\nline two", "delivery_id": 7}


class Lab(http.server.BaseHTTPRequestHandler):
    """Answers ``Lab.answers[(method, path)] = (status, body, delay_s)`` and records each request."""

    answers: ClassVar[dict] = {}
    seen: ClassVar[list] = []

    def handle_any(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length)) if length else None
        self.seen.append(
            (self.command, self.path, body, self.headers.get("Authorization"))
        )
        status, answer, delay = self.answers.get(
            (self.command, self.path), (404, {}, 0)
        )
        time.sleep(delay)
        data = json.dumps(answer).encode()
        try:
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except OSError:  # the script gave up on a slow answer
            pass

    do_GET = do_POST = handle_any  # noqa: N815

    def log_message(self, *args):
        pass


@pytest.fixture
def lab_url():
    Lab.answers, Lab.seen = {}, []
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Lab)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    thread.join()
    server.server_close()


def dead_url():
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{free.getsockname()[1]}"


def test_the_three_names_the_managed_settings_run_are_executable_links_to_one_script(
    tmp_path,
):
    write_managed_settings(tmp_path)
    settings = json.loads((tmp_path / "managed-settings.json").read_text())
    names = {Path(h["command"]).name for entries in settings["hooks"].values() for e in entries for h in e["hooks"] if h["command"].startswith("/opt/lab/hooks/")}  # fmt: skip
    assert names == {"post_tool", "stop", "session_start"}
    for name in names:
        assert (HOOKS / name).resolve() == (HOOKS / "lab_hook").resolve()
        assert (HOOKS / name).stat().st_mode & stat.S_IXUSR
    assert (
        run_hook("http://127.0.0.1:9", "{}", name="lab_hook").returncode == 0
    )  # an unknown name is a stderr line, not a crash


def test_post_tool_prints_the_news_as_additional_context_and_then_acks_with_the_delivery_id(
    lab_url,
):
    Lab.answers = {
        ("GET", "/lab/v1/hooks/post_tool"): (200, NEWS, 0),
        ("POST", "/lab/v1/hooks/post_tool/ack"): (200, {"ok": True}, 0),
    }
    done = run_hook(
        lab_url, json.dumps({"tool_name": "Bash"}), name="post_tool", user="student1-g1"
    )
    assert done.returncode == 0 and done.stderr == ""
    assert json.loads(done.stdout) == {
        "hookSpecificOutput": {
            "hookEventName": "PostToolUse",
            "additionalContext": NEWS["text"],
        }
    }
    login = "Basic " + base64.b64encode(b"student1-g1:pw").decode()
    assert Lab.seen == [
        ("GET", "/lab/v1/hooks/post_tool", None, login),
        ("POST", "/lab/v1/hooks/post_tool/ack", {"delivery_id": 7}, login),
    ]


def test_post_tool_with_no_news_prints_nothing_and_sends_no_ack(lab_url):
    Lab.answers = {
        ("GET", "/lab/v1/hooks/post_tool"): (200, {"text": "", "delivery_id": 5}, 0)
    }
    done = run_hook(lab_url, "{}", name="post_tool")
    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")
    assert [(m, p) for m, p, *_ in Lab.seen] == [("GET", "/lab/v1/hooks/post_tool")]


def test_post_tool_passes_a_full_size_text_through_json_intact(lab_url):
    text = "\x01" * 4096 + '"\n' * 2048  # 8 KiB that is six times longer as JSON
    Lab.answers = {("GET", "/lab/v1/hooks/post_tool"): (200, {"text": text, "delivery_id": 1}, 0), ("POST", "/lab/v1/hooks/post_tool/ack"): (200, {"ok": True}, 0)}  # fmt: skip
    done = run_hook(lab_url, "{}", name="post_tool")
    assert (
        json.loads(done.stdout)["hookSpecificOutput"]["additionalContext"] == text
        and done.stderr == ""
    )


def test_a_failed_ack_still_leaves_the_news_in_the_context_and_says_so_on_stderr(
    lab_url,
):
    Lab.answers = {("GET", "/lab/v1/hooks/post_tool"): (200, NEWS, 0), ("POST", "/lab/v1/hooks/post_tool/ack"): (500, {}, 0)}  # fmt: skip
    done = run_hook(lab_url, "{}", name="post_tool")
    assert (
        done.returncode == 0
        and "additionalContext" in done.stdout
        and "500" in done.stderr
    )


def test_stop_prints_the_block_decision_and_prints_nothing_to_allow(lab_url):
    Lab.answers = {
        ("GET", "/lab/v1/hooks/stop"): (
            200,
            {"decision": "block", "reason": "go on"},
            0,
        )
    }
    done = run_hook(lab_url, json.dumps({"stop_hook_active": True}), name="stop")
    assert (done.returncode, json.loads(done.stdout), done.stderr) == (
        0,
        {"decision": "block", "reason": "go on"},
        "",
    )
    Lab.answers = {
        ("GET", "/lab/v1/hooks/stop"): (200, {"decision": "allow", "reason": ""}, 0)
    }
    done = run_hook(lab_url, "{}", name="stop")
    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")


@pytest.mark.parametrize("name", ["post_tool", "stop", "session_start"])
@pytest.mark.parametrize("failure", ["dead", "error", "garbage", "list", "slow"])
def test_every_hook_that_cannot_use_the_lab_prints_nothing_and_exits_zero_within_its_time(
    lab_url, name, failure
):
    # Spec Sec. 5.4, "serve unreachable": the stop is allowed, the news waits, the session starts without the message.
    started = time.monotonic()
    path = {"post_tool": "/lab/v1/hooks/post_tool", "stop": "/lab/v1/hooks/stop", "session_start": "/lab/v1/hooks/session_start"}[name]  # fmt: skip
    url = dead_url() if failure == "dead" else lab_url
    Lab.answers = {("GET", path): {"error": (500, {}, 0), "garbage": (200, "text", 0), "list": (200, [1], 0), "slow": (200, NEWS, 15)}.get(failure, (404, {}, 0))}  # fmt: skip
    done = run_hook(url, json.dumps({"source": "resume"}), name=name, timeout=20)
    assert (done.returncode, done.stdout) == (0, "") and done.stderr.strip()
    assert time.monotonic() - started < 14  # inside the 15 s the managed settings allow


def test_the_news_and_its_ack_share_the_one_time_limit(lab_url):
    # Each call alone is under the 10 s; together they must still end by it.
    Lab.answers = {("GET", "/lab/v1/hooks/post_tool"): (200, NEWS, 6), ("POST", "/lab/v1/hooks/post_tool/ack"): (200, {"ok": True}, 8)}  # fmt: skip
    started = time.monotonic()
    done = run_hook(lab_url, "{}", name="post_tool", timeout=20)
    assert (
        done.returncode == 0
        and "additionalContext" in done.stdout
        and done.stderr.strip()
    )
    assert time.monotonic() - started < 14


def test_a_lab_that_answers_a_byte_at_a_time_cannot_hold_the_hook_past_its_total_time():
    # Each byte comes inside the per-operation timeout, so only a deadline on the whole run ends it.
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()

        def drip():
            connection, _ = listener.accept()
            with connection:
                connection.recv(4096)
                try:
                    for byte in (
                        b"HTTP/1.1 200 OK\r\nContent-Length: 400\r\n\r\n" + b"x" * 400
                    ):
                        connection.sendall(bytes([byte]))
                        time.sleep(0.5)
                except OSError:  # the script gave up
                    pass

        threading.Thread(target=drip, daemon=True).start()
        started = time.monotonic()
        done = run_hook(f"http://127.0.0.1:{listener.getsockname()[1]}", "{}", name="stop", timeout=30)  # fmt: skip
    assert (done.returncode, done.stdout) == (0, "") and done.stderr.strip()
    assert time.monotonic() - started < 14


@pytest.mark.parametrize("stdin", ["", "not json", "[]", "null", "42"])
@pytest.mark.parametrize("name", ["post_tool", "stop", "session_start"])
def test_bad_input_makes_no_request_and_no_output(lab_url, name, stdin):
    done = run_hook(lab_url, stdin, name=name)
    assert (done.returncode, done.stdout) == (0, "") and Lab.seen == []
