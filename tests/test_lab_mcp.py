"""The MCP server ``lab`` (``hooks/lab_mcp``, a link to ``hooks/lab_hook``; spec Section 5.1): what it lists, what it forwards, how it fails.

The script under test is the real file, started as Claude Code starts it (a fresh interpreter, ``-I``), with JSON-RPC
messages on standard input. Two stand-ins for the lab answer on the loopback interface: the scripted one of
``test_hooks.py``, and the real ``lab_tools.make_handler`` with two tools of different roles, to show that the
list is the caller's own and that a refusal of the lab reaches the agent as an ordinary result.
"""

# ruff: noqa: F811 (``lab_url`` is a fixture imported from test_hooks.py and used as an argument)
from __future__ import annotations

import asyncio
import base64
import http.server
import json
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from autoresearch.lab_tools import NoArguments, Refusal, Tool, make_handler
from autoresearch.records import Strict

from helpers import HERE, make_agent
from test_hooks import Lab, dead_url, lab_url  # noqa: F401


def rpc(method: str, id_: int | None = 1, **params) -> dict:
    """Return one JSON-RPC 2.0 message (a notification when ``id_`` is ``None``)."""
    return {"jsonrpc": "2.0", "method": method, "params": params} | (
        {} if id_ is None else {"id": id_}
    )


def run_mcp(
    url: str, *messages: dict | str, user: str = "postdoc", **env
) -> tuple[list[dict], str]:
    """Run ``hooks/lab_mcp`` against the lab at ``url``, send ``messages`` (a string is sent as it is) one per line, close its input; return (its replies, its standard error)."""
    environment = {"THE_LAB_API_URL": url, "THE_LAB_USER": user, "THE_LAB_PASSWORD": "pw-secret", "PATH": "/usr/bin:/bin", **env}  # fmt: skip
    done = subprocess.run([sys.executable, "-I", str(HERE.parent / "hooks" / "lab_mcp")], input="".join((m if isinstance(m, str) else json.dumps(m)) + "\n" for m in messages), capture_output=True, text=True, env=environment, timeout=30)  # fmt: skip
    assert done.returncode == 0, done.stderr
    return [json.loads(line) for line in done.stdout.splitlines()], done.stderr


def text_of(reply: dict) -> dict:
    """Return the JSON that a ``tools/call`` reply carries as its one text block."""
    (block,) = reply["result"]["content"]
    assert block["type"] == "text"
    return json.loads(block["text"])


TOOLS = {"tools": [{"name": "lab_state", "input_schema": {"type": "object", "properties": {}}, "description": "The caller's view."},
                   {"name": "read_rules", "input_schema": {"type": "object", "properties": {"topic": {"type": "string"}}}, "description": "The rules."}], "ok": True}  # fmt: skip


def test_initialize_answers_the_clients_version_when_it_is_known_and_the_latest_otherwise(
    lab_url,
):
    replies, stderr = run_mcp(
        lab_url,
        rpc(
            "initialize",
            1,
            protocolVersion="2025-03-26",
            capabilities={},
            clientInfo={"name": "c", "version": "1"},
        ),
        rpc("notifications/initialized", None),
        rpc("initialize", 2, protocolVersion="2099-01-01"),
        rpc("ping", 3),
        rpc("no/such/method", 4),
    )
    assert [r["id"] for r in replies] == [1, 2, 3, 4], "a notification gets no reply"
    assert replies[0]["result"]["protocolVersion"] == "2025-03-26"
    assert replies[1]["result"]["protocolVersion"] == "2025-06-18"
    assert replies[0]["result"]["serverInfo"]["name"] == "lab" and "tools" in replies[0]["result"]["capabilities"]  # fmt: skip
    assert replies[2]["result"] == {} and replies[3]["error"]["code"] == -32601
    assert Lab.seen == [] and stderr == "", "initialize needs no lab"


def test_tools_list_mirrors_the_labs_list_for_the_caller_and_authenticates_as_the_agent(
    lab_url,
):
    Lab.answers = {("GET", "/lab/v1/tools"): (200, TOOLS, 0)}
    (reply,), _ = run_mcp(lab_url, rpc("tools/list"), user="student1-g1")
    assert reply["result"]["tools"] == [
        {
            "name": t["name"],
            "description": t["description"],
            "inputSchema": t["input_schema"],
        }
        for t in TOOLS["tools"]
    ]
    login = "Basic " + base64.b64encode(b"student1-g1:pw-secret").decode()
    assert Lab.seen == [("GET", "/lab/v1/tools", None, login)]


def test_tools_call_posts_the_arguments_and_returns_the_labs_answer_unchanged(lab_url):
    answer = {"ok": True, "budget": {"trials": 3}, "note": 'ünïcode "quoted"\n'}
    Lab.answers = {("POST", "/lab/v1/tools/read_rules"): (200, answer, 0)}
    (reply,), _ = run_mcp(lab_url, rpc("tools/call", name="read_rules", arguments={"topic": "budget", "n": [1, {"a": None}]}))  # fmt: skip
    assert text_of(reply) == answer and "isError" not in reply["result"]
    assert [(m, p, b) for m, p, b, _ in Lab.seen] == [("POST", "/lab/v1/tools/read_rules", {"topic": "budget", "n": [1, {"a": None}]})]  # fmt: skip


def test_a_call_without_arguments_sends_an_empty_object(lab_url):
    Lab.answers = {("POST", "/lab/v1/tools/lab_state"): (200, {"ok": True}, 0)}
    (reply,), _ = run_mcp(lab_url, rpc("tools/call", name="lab_state"))
    assert text_of(reply) == {"ok": True} and Lab.seen[0][2] == {}


def test_a_refusal_of_the_lab_is_an_ordinary_result_not_a_tool_error(lab_url):
    refusal = {
        "ok": False,
        "code": "gate_checkpoint",
        "reason": "write a checkpoint first",
        "retry_after": None,
    }
    Lab.answers = {("POST", "/lab/v1/tools/submit_trial"): (200, refusal, 0)}
    (reply,), _ = run_mcp(lab_url, rpc("tools/call", name="submit_trial", arguments={}))
    assert text_of(reply) == refusal and "isError" not in reply["result"]


@pytest.mark.parametrize("failure", ["dead", "error", "garbage"])
def test_a_lab_that_gives_no_answer_makes_a_tool_error_and_the_server_goes_on(
    lab_url, failure
):
    Lab.answers = {("POST", "/lab/v1/tools/lab_state"): {"error": (500, {"detail": "lab_tools: lab_state failed"}, 0), "garbage": (200, "text", 0)}.get(failure, (404, {}, 0)), ("GET", "/lab/v1/tools"): (200, TOOLS, 0)}  # fmt: skip
    url = dead_url() if failure == "dead" else lab_url
    replies, _ = run_mcp(url, rpc("tools/call", 1, name="lab_state"), rpc("ping", 2))
    assert replies[0]["result"]["isError"] is True and replies[0]["result"]["content"][0]["text"].startswith("lab_mcp: ")  # fmt: skip
    assert failure != "error" or "500" in replies[0]["result"]["content"][0]["text"]
    assert replies[1] == {"jsonrpc": "2.0", "id": 2, "result": {}}


def test_a_tools_list_that_fails_is_a_protocol_error_and_bad_input_does_not_end_the_server(
    lab_url,
):
    Lab.answers = {}
    replies, _ = run_mcp(lab_url, rpc("tools/list", 1), rpc("tools/call", 2, name="../../hooks/stop"), "{not json", rpc("ping", 3))  # fmt: skip
    assert (
        replies[0]["error"]["code"] == -32603
        and "404" in replies[0]["error"]["message"]
    )
    assert (
        replies[1]["result"]["isError"] is True and Lab.seen[-1][1] == "/lab/v1/tools"
    )  # no request for a path-like name
    assert replies[2]["error"]["code"] == -32603 and replies[2]["id"] is None
    assert replies[3]["result"] == {}


def test_the_password_is_in_no_command_line(lab_url):
    """The credential reaches the script through its environment only (the MCP configuration holds ``${THE_LAB_PASSWORD}``, see ``test_agent.py``)."""
    assert "pw-secret" not in (HERE.parent / "hooks" / "lab_mcp").read_text()
    Lab.answers = {("GET", "/lab/v1/tools"): (200, TOOLS, 0)}
    process = subprocess.Popen([sys.executable, "-I", str(HERE.parent / "hooks" / "lab_mcp")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env={"THE_LAB_API_URL": lab_url, "THE_LAB_USER": "postdoc", "THE_LAB_PASSWORD": "pw-secret", "PATH": "/usr/bin:/bin"})  # fmt: skip
    try:
        assert "pw-secret" not in Path(f"/proc/{process.pid}/cmdline").read_text()
    finally:
        process.communicate("")


# ---------------------------------------------------------------- the real handler of lab_tools.py behind the script


class OneArgument(Strict):
    """Input of the test tool ``echo``."""

    word: str


@pytest.fixture
def real_lab():
    """Serve ``make_handler`` (a tool for postdocs and students, a tool for students only, one that refuses) over loopback HTTP; the caller's role follows its user name."""

    def say(agent, arguments):
        """Return the word."""
        return {"word": arguments.word}

    def refuse(agent, arguments):
        """Always refuse."""
        raise Refusal("paused", "the lab is paused")

    both, student = frozenset({"student", "postdoc"}), frozenset({"student"})
    handler = make_handler(
        [Tool("echo", both, 1, OneArgument, say), Tool("student_only", student, 1, NoArguments, refuse), Tool("later", both, 2, NoArguments, say)],
        phase=1, lock=asyncio.Lock(),
    )  # fmt: skip
    loop = asyncio.new_event_loop()
    loop_thread = threading.Thread(target=loop.run_forever, daemon=True)
    loop_thread.start()

    class Handler(http.server.BaseHTTPRequestHandler):
        def serve(self):
            user = (
                base64.b64decode(self.headers["Authorization"][6:])
                .decode()
                .partition(":")[0]
            )
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length)) if length else None
            agent = make_agent(
                user, "student" if user.startswith("student") else "postdoc"
            )
            status, answer = asyncio.run_coroutine_threadsafe(
                handler(agent, self.command, self.path, body), loop
            ).result()
            data = json.dumps(answer).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = serve  # noqa: N815

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()
    loop.call_soon_threadsafe(loop.stop)
    loop_thread.join()
    loop.close()


def test_each_role_lists_its_own_tools_of_the_phase_with_the_input_schemas(real_lab):
    names = {}
    for user in ("student1-g1", "postdoc"):
        (reply,), _ = run_mcp(real_lab, rpc("tools/list"), user=user)
        names[user] = {t["name"]: t for t in reply["result"]["tools"]}
    assert set(names["student1-g1"]) == {"echo", "student_only"} and set(
        names["postdoc"]
    ) == {"echo"}
    assert names["postdoc"]["echo"]["inputSchema"] == OneArgument.model_json_schema()
    assert names["postdoc"]["echo"]["description"] == "Return the word."


def test_the_real_labs_results_and_refusals_reach_the_agent_unchanged(real_lab):
    replies, _ = run_mcp(
        real_lab,
        rpc("tools/call", 1, name="echo", arguments={"word": "pelican"}),
        rpc("tools/call", 2, name="echo", arguments={"word": 3, "extra": 1}),
        rpc("tools/call", 3, name="student_only", arguments={}),
        rpc("tools/call", 4, name="later", arguments={}),
        user="postdoc",
    )  # fmt: skip
    assert text_of(replies[0]) == {"ok": True, "word": "pelican"}
    assert text_of(replies[1])["code"] == "invalid"
    assert text_of(replies[2])["code"] == "role"
    assert text_of(replies[3])["code"] == "not_offered"
    assert not any("isError" in r["result"] for r in replies)
    student, _ = run_mcp(
        real_lab,
        rpc("tools/call", name="student_only", arguments={}),
        user="student1-g1",
    )
    assert text_of(student[0]) == {
        "ok": False,
        "code": "paused",
        "reason": "the lab is paused",
        "retry_after": None,
    }


# ---------------------------------------------------------------- adversarial input (the review of D-074)


@pytest.mark.parametrize(
    "name",
    ["lab_state?x=1", "lab_state/../../hooks/stop", "lab%5Fstate", "hooks/stop", "lab_state\n", "\uff4c\uff41\uff42_state", "", "lab_\u017ftate"],
)  # fmt: skip
def test_a_tool_name_that_is_not_a_plain_ascii_word_reaches_no_route(lab_url, name):
    replies, _ = run_mcp(lab_url, rpc("tools/call", 1, name=name), rpc("tools/call", 2, name=["lab_state"]), rpc("ping", 3))  # fmt: skip
    assert replies[0]["result"]["isError"] is True and "is not a tool name" in replies[0]["result"]["content"][0]["text"]  # fmt: skip
    assert replies[1]["id"] == 2 and "error" in replies[1]  # a name that is no string
    assert replies[2]["result"] == {} and Lab.seen == []


def test_a_message_that_is_no_object_or_no_utf8_gets_an_error_and_the_server_goes_on(
    lab_url,
):
    lines = [b"[" + json.dumps(rpc("ping", 1)).encode() + b"]", b'"hid"', b"7", b"null", b"\xff\xfe", json.dumps(rpc("ping", 2)).encode()]  # fmt: skip
    environment = {"THE_LAB_API_URL": lab_url, "THE_LAB_USER": "postdoc", "THE_LAB_PASSWORD": "pw", "PATH": "/usr/bin:/bin"}  # fmt: skip
    done = subprocess.run([sys.executable, "-I", str(HERE.parent / "hooks" / "lab_mcp")], input=b"\n".join(lines) + b"\n", capture_output=True, env=environment, timeout=30, check=True)  # fmt: skip
    replies = [json.loads(line) for line in done.stdout.splitlines()]
    assert [r.get("error", {}).get("code") for r in replies] == [-32603] * 5 + [None], "a batch or a string is answered, never dropped"  # fmt: skip
    assert (
        replies[-1] == {"jsonrpc": "2.0", "id": 2, "result": {}} and done.stderr == b""
    )
