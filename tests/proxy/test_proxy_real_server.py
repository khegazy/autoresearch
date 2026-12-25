"""The proxy in front of the real, patched the_lab.api server (marker ``the_lab_api``).

These are plan proofs S1, S6 and S11 in miniature: what an agent can do, see and say
through its socket, checked against the server that stores the result. The server is the
pinned, patched copy made by ``scripts/install_the_lab_api.sh`` (``THE_LAB_PYTHON``, or
``$AUTORESEARCH_SCRATCH/venvs/the_lab/bin/python``). It runs as a child process on a Unix
socket in a mode-0700 folder, and is stopped by its own pid. Without that environment the
module skips itself.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

import httpx
import pytest
from autoresearch.proxy import (
    _HIDDEN_FIELDS,
    _WRITE_QUERY,
    API,
    ROUTE_SETS,
    Agent,
    _Counters,
    normalize,
)
from websockets.sync.client import unix_connect

from .conftest import ADMIN, AGENT_TABLE, MAX_CHARS, Harness, basic, socket_folder
from .test_proxy_requests import (
    BY_ROLE,
    ROLES,
    UPSTREAM_ROUTES,
    allowed_keys,
    concrete,
    refused,
)

SCRATCH = os.environ.get("AUTORESEARCH_SCRATCH", "")
LAB_PYTHON = Path(
    os.environ.get("THE_LAB_PYTHON") or f"{SCRATCH}/venvs/the_lab/bin/python"
)
IS_PATCHED = "import the_lab.executors.slurm as s; raise SystemExit(not hasattr(s, 'SubmissionUnconfirmed'))"
if (
    not LAB_PYTHON.is_file()
    or subprocess.run([LAB_PYTHON, "-c", IS_PATCHED]).returncode
):
    pytest.skip(
        "the patched the_lab.api environment is not installed (scripts/install_the_lab_api.sh)",
        allow_module_level=True,
    )

pytestmark = pytest.mark.the_lab_api


class RealLab:
    """The real server, its state, and a proxy in front of it with one agent per table row (``proxy_options`` go to the :class:`Harness`)."""

    def __init__(self, **proxy_options) -> None:
        self.folder = socket_folder()
        self.sock = self.folder / "lab.sock"
        repo, self.state = self.folder / "repo", self.folder / "state-lab"
        git = {
            **os.environ,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.org",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.org",
        }
        repo.mkdir()
        for args in (["init", "-q"], ["commit", "-q", "--allow-empty", "-m", "init"]):
            subprocess.run(["git", "-C", repo, *args], check=True, env=git)
        (self.folder / "home").mkdir()
        self.env = {
            **git,
            "HOME": str(self.folder / "home"),
            "THE_LAB_REPO": str(repo),
            "THE_LAB_STATE_DIR": str(self.state),
            "THE_LAB_USER": ADMIN[0],
            "THE_LAB_PASSWORD": ADMIN[1],
        }
        self.server = subprocess.Popen(
            [LAB_PYTHON, "-m", "uvicorn", "the_lab.app:app", "--uds", str(self.sock), "--log-level", "warning"],
            env=self.env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )  # fmt: skip
        self.admin = httpx.Client(
            transport=httpx.HTTPTransport(uds=str(self.sock)),
            base_url="http://lab",
            auth=ADMIN,
            timeout=60,
        )
        deadline = time.monotonic() + 60
        while (
            True
        ):  # a refused httpx connection leaves its socket to the garbage collector
            with socket.socket(socket.AF_UNIX) as probe:
                try:
                    probe.connect(str(self.sock))
                    break
                except OSError:
                    pass
            if self.server.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError("the real server did not start")
            time.sleep(0.2)
        agents = {}
        for lab_id, role, _ in AGENT_TABLE:
            api_id = self.admin.post(
                f"{API}/agents/register", json={"role": role}
            ).json()["agent_id"]
            agents[lab_id] = Agent(lab_id, role, os.urandom(32).hex(), api_id)
        self.proxy = Harness(self.sock, self.folder, agents, **proxy_options)

    def python(self, code: str, stdin: str = "") -> str:
        """Run ``code`` with the server's own Python and environment; return its standard output."""
        done = subprocess.run(
            [LAB_PYTHON, "-I", "-c", code],
            input=stdin,
            env=self.env,
            capture_output=True,
            text=True,
            check=True,
            timeout=120,
        )
        return done.stdout

    def close(self) -> None:
        """Stop the proxy, then the server by its own pid, and remove the folder."""
        self.proxy.close()
        self.admin.close()
        self.server.terminate()
        try:
            self.server.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.server.kill()
            self.server.wait()
        self.server.stderr.close()
        shutil.rmtree(self.folder, ignore_errors=True)


@pytest.fixture(scope="module")
def real():
    lab = RealLab()
    yield lab
    lab.close()


@pytest.fixture
def agents(real) -> dict[str, Agent]:
    real.proxy.proxy._counters = {lab_id: _Counters() for lab_id in real.proxy.agents}
    real.proxy.refusals.clear()  # a fresh write limit and event list for each test
    return real.proxy.agents


def messages_of(real: RealLab, agent: Agent, **params) -> list[dict]:
    """What the server holds in an agent's own inbox, read by the operator (no proxy)."""
    body = real.admin.get(
        f"{API}/messages", params=params, headers={"X-Agent-Id": agent.api_id}
    ).json()
    return body["messages"] if isinstance(body, dict) else body


# ---------------------------------------------------------------- the route table against the server
def test_the_route_snapshot_is_the_live_route_list(real):
    """A route added to the pinned server must be added to upstream_routes.json (and decided)."""
    live = real.python(
        "from the_lab.app import app\n"
        "for r in app.routes:\n"
        "    for m in sorted(getattr(r, 'methods', None) or ['WS']):\n"
        "        print(m, r.path)\n"
    )
    pairs = {tuple(line.split(" ", 1)) for line in live.splitlines()}
    # HEAD is added automatically next to GET by the framework.
    assert pairs == {tuple(r) for r in UPSTREAM_ROUTES}


def test_the_write_query_table_is_what_the_server_reads(real):
    """``_WRITE_QUERY`` must list exactly the query parameters of each allowed write route."""
    live = real.python(
        "from the_lab.app import app\n"
        "for r in app.routes:\n"
        "    for m in sorted(getattr(r, 'methods', None) or []):\n"
        "        if m not in ('GET', 'HEAD') and hasattr(r, 'dependant'):\n"
        "            print(m, r.path, *sorted(q.alias for q in r.dependant.query_params))\n"
    )
    server = {}
    for line in live.splitlines():
        method, path, *names = line.split()
        server[(method, normalize(path.removeprefix(API)))] = (
            set(names) - _HIDDEN_FIELDS
        )
    for line in {line for lines in ROUTE_SETS.values() for line in lines}:
        method, template = line.split(" ", 1)
        if method not in ("GET", "WS"):
            wanted = server[(method, normalize(template))]
            assert set(_WRITE_QUERY.get(line, ())) == wanted, line


@pytest.mark.parametrize("role", ROLES)
def test_every_route_is_forwarded_or_refused_as_the_table_says(real, agents, role):
    agent = agents[BY_ROLE[role]]
    allowed = allowed_keys(role)
    cases = [
        (method, template)
        for method, template in UPSTREAM_ROUTES
        if method in ("GET", "POST", "PATCH", "PUT", "DELETE", "HEAD")
        and template != "/openapi.json"
        and not template.startswith(f"{API}/wait")
        and not template.startswith(f"{API}/messages/ws")
    ]
    before = len(real.proxy.log())
    with real.proxy.client(agent) as client:
        for method, template in cases:
            client.request(method, concrete(template, agent.api_id))
    records = real.proxy.log()[before:]
    assert [r["method"] for r in records] == [m for m, _ in cases]
    for (method, template), record in zip(cases, records, strict=True):
        wanted = (
            template.startswith(API)
            and (method, normalize(template.removeprefix(API))) in allowed
        )
        assert (record["refused_rule"] is None) == wanted, (
            role,
            method,
            template,
            record,
        )
        if not wanted:
            assert record["refused_rule"] == "route" and record["status"] == 403


# ---------------------------------------------------------------- the tool list an agent sees
BRIDGE = """
import json, sys
from the_lab.agent_skills.skills.lab_api_mcp import build_tools
tools, meta = build_tools(json.load(sys.stdin))
print(json.dumps(sorted(meta)))
"""
READ_IDEAS = {"list_ideas", "search_ideas", "get_idea", "list_notes"}
READ_RUNS = {
    "orient",
    "list_experiments", "get_failed_logs", "list_tags", "get_experiment", "get_meta",
    "get_experiment_log", "get_progress", "list_filters", "check_filter",
    "filter_vocabulary", "get_filter", "list_agents",
}  # fmt: skip
MESSAGING = {
    "acknowledge_messages", "mark_messages_read", "list_message_requests",
    "update_message_request", "send_message", "claim_message", "list_messages",
    "get_message", "mark_message_read", "mark_all_messages_read", "search_messages",
    "list_threads", "create_thread", "get_thread", "get_thread_state",
    "update_thread_state", "join_thread", "leave_thread", "add_thread_members",
    "update_thread",
}  # fmt: skip
EXPECTED_TOOLS = {
    "postdoc": READ_IDEAS | READ_RUNS | MESSAGING | {"wait_for_experiment"},
    "student": READ_IDEAS | READ_RUNS | MESSAGING | {"wait_for_experiment"},
    "skeptic": READ_IDEAS
    | READ_RUNS
    | {"wait_for_experiment", "list_messages", "get_message", "search_messages",
       "list_message_requests", "list_threads", "get_thread", "get_thread_state"},
    "reviewer": READ_IDEAS | READ_RUNS | {"wait_for_experiment"},
    "investigator": READ_RUNS | {"wait_for_experiment"},
}  # fmt: skip


@pytest.mark.parametrize("role", ROLES)
def test_the_pinned_bridge_builds_exactly_the_tools_of_the_role(real, agents, role):
    """The agent's MCP bridge reads /openapi.json from its socket; it gets only its own tools."""
    with real.proxy.client(agents[BY_ROLE[role]]) as client:
        document = client.get("/openapi.json")
    assert document.status_code == 200
    tools = set(json.loads(real.python(BRIDGE, document.text)))
    assert tools == EXPECTED_TOOLS[role]


def test_the_filtered_description_holds_no_secret_and_no_host_path(real, agents):
    secrets = [ADMIN[1], str(real.folder), str(LAB_PYTHON.parent.parent)]
    for agent in agents.values():
        with real.proxy.client(agent) as client:
            text = client.get("/openapi.json").text
        assert not [s for s in [*secrets, agent.token, agent.lab_id] if s in text]
        assert "as_user" not in text and '"agent_id"' not in text


# ---------------------------------------------------------------- identity, end to end
def test_a_message_is_stored_under_the_proxys_identity_whatever_the_agent_claims(
    real, agents
):
    sender, other, target = (
        agents["student1-g1"],
        agents["postdoc"],
        agents["student2-g1"],
    )
    with real.proxy.client(sender) as client:
        sent = client.post(
            f"{API}/messages",
            json={"to": f"agent:{target.api_id}", "text": "hello", "as_user": "admin"},
            params={"agent_id": other.api_id, "as_user": "1"},
            headers={
                "X-Agent-Id": other.api_id,
                "X-The-Lab-Source": "dashboard",
                "X-As-User": "1",
            },
        )
    assert sent.is_success, sent.text
    stored = real.admin.get(f"{API}/messages/{sent.json()['id']}").json()
    assert stored["from_agent"] == sender.api_id or stored.get("from") == sender.api_id
    flat = json.dumps(stored)
    assert other.api_id not in flat and '"user"' not in flat.replace('"user": null', "")
    assert [m["text"] for m in messages_of(real, target) if m["text"] == "hello"] == [
        "hello"
    ]


def test_the_agents_own_record_is_read_by_either_of_its_ids(real, agents):
    student = agents["student1-g1"]
    with real.proxy.client(student) as client:
        by_lab_id = client.get(f"{API}/agents/{student.lab_id}")
        by_api_id = client.get(f"{API}/agents/{student.api_id}")
        someone_else = client.get(f"{API}/agents/{agents['postdoc'].api_id}")
    assert by_lab_id.status_code == by_api_id.status_code == 200
    assert (
        by_lab_id.json()["agent_id"] == by_api_id.json()["agent_id"] == student.api_id
    )
    assert refused(someone_else, "route")


# ---------------------------------------------------------------- the message rules on real threads
def test_a_student_cannot_reach_the_postdoc_in_any_way_the_server_offers(real, agents):
    student, postdoc, mate = (
        agents["student1-g1"],
        agents["postdoc"],
        agents["student2-g1"],
    )
    with real.proxy.client(
        postdoc
    ) as client:  # the postdoc opens a thread the student could find
        thread = client.post(
            f"{API}/threads",
            json={"title": "plan", "text": "private", "members": [mate.api_id]},
        )
        assert thread.is_success, thread.text
        thread_id = thread.json()["thread"]["id"]
    with real.proxy.client(student) as client:
        attempts = [
            client.post(
                f"{API}/messages", json={"to": f"agent:{postdoc.api_id}", "text": "x"}
            ),
            client.post(f"{API}/messages", json={"to": "role:postdoc", "text": "x"}),
            client.post(f"{API}/messages", json={"to": "all", "text": "x"}),
            client.post(
                f"{API}/messages",
                json={"to": f"agent:{mate.api_id}", "text": f"@{postdoc.api_id} x"},
            ),
            client.post(f"{API}/messages", json={"thread_id": thread_id, "text": "x"}),
            client.post(f"{API}/threads/{thread_id}/join"),
            client.post(
                f"{API}/threads",
                json={"title": "t", "text": "x", "members": [postdoc.api_id]},
            ),
        ]
    assert [refused(a, "postdoc_unreachable") for a in attempts] == [True] * len(
        attempts
    ), [a.text for a in attempts]
    assert not [m for m in messages_of(real, postdoc) if m["text"] == "x"]


def test_a_mention_the_server_finds_only_after_removing_code_is_refused(real, agents):
    # Adversarial review, finding 3: the server removes code spans before it looks for
    # mentions (message_refs.py:25-27, routes/messages.py:130), so "@`x`<id>" notifies <id>.
    student, postdoc, mate = (
        agents["student1-g1"],
        agents["postdoc"],
        agents["student2-g1"],
    )
    text = f"@`x`{postdoc.api_id} split mention"
    direct = (
        real.admin.post(  # the server itself, without the proxy: the threat is real
            f"{API}/messages",
            json={"to": f"agent:{mate.api_id}", "text": text},
            headers={"X-Agent-Id": student.api_id},
        )
    )
    assert direct.is_success, direct.text
    assert any(m["text"] == text for m in messages_of(real, postdoc))
    with real.proxy.client(student) as client:
        attempt = client.post(
            f"{API}/messages",
            json={"to": f"agent:{mate.api_id}", "text": text + " again"},
        )
    assert refused(attempt, "postdoc_unreachable"), attempt.text
    assert not [m for m in messages_of(real, postdoc) if m["text"] == text + " again"]


def test_a_message_to_a_lab_id_reaches_that_agent(real, agents):
    # The server knows only its own ids (routes/messages.py:110-115, messages.py:528); the
    # proxy forwards a lab id as the agent's the_lab.api id.
    student, mate = agents["student1-g1"], agents["student2-g1"]
    with real.proxy.client(student) as client:
        sent = client.post(
            f"{API}/messages", json={"to": f"agent:{mate.lab_id}", "text": "by lab id"}
        )
    assert sent.is_success, sent.text
    assert sent.json()["to"] == f"agent:{mate.api_id}"
    assert any(m["text"] == "by lab id" for m in messages_of(real, mate))


def test_students_can_talk_to_each_other_in_a_thread_the_postdoc_is_not_in(
    real, agents
):
    one, two = agents["student1-g1"], agents["student2-g1"]
    with real.proxy.client(one) as client:
        thread = client.post(
            f"{API}/threads",
            json={"title": "pair", "text": "hi", "members": [two.api_id]},
        )
        assert thread.is_success, thread.text
        thread_id = thread.json()["thread"]["id"]
    with real.proxy.client(two) as client:
        reply = client.post(
            f"{API}/messages", json={"thread_id": thread_id, "text": "re"}
        )
        assert reply.is_success, reply.text
        listing = client.get(f"{API}/threads/{thread_id}")
        assert listing.status_code == 200
        assert [m["agent_id"] for m in listing.json()["members"]] == [
            one.api_id,
            two.api_id,
        ]


def test_nothing_goes_to_a_human_and_an_unknown_recipient_is_refused(real, agents):
    student = agents["student1-g1"]
    with real.proxy.client(student) as client:
        assert refused(
            client.post(f"{API}/messages", json={"to": "user", "text": "x"}),
            "no_humans",
        )
        assert refused(
            client.post(
                f"{API}/messages", json={"to": "agent:nobody_here", "text": "x"}
            ),
            "unknown_recipient",
        )
        assert refused(
            client.post(
                f"{API}/messages",
                json={"to": f"agent:{student.api_id}", "text": "y" * (MAX_CHARS + 1)},
            ),
            "message_size",
        )


def test_a_lab_managed_thread_cannot_be_written_to_by_any_agent(real, agents):
    postdoc, student = agents["postdoc"], agents["student1-g1"]
    with real.proxy.client(student) as client:
        mate = agents["student2-g1"]
        thread = client.post(
            f"{API}/threads",
            json={"title": "lab", "text": "a", "members": [mate.api_id]},
        )
        thread_id = thread.json()["thread"]["id"]
    real.proxy.lab_threads.add(thread_id)
    try:
        for agent in (student, postdoc):
            with real.proxy.client(agent) as client:
                assert refused(
                    client.post(
                        f"{API}/messages", json={"thread_id": thread_id, "text": "z"}
                    ),
                    "lab_thread",
                )
        with real.proxy.client(student) as client:
            assert (
                client.get(f"{API}/threads/{thread_id}").status_code == 200
            )  # reading stays allowed
    finally:
        real.proxy.lab_threads.discard(thread_id)


# ---------------------------------------------------------------- long requests
def test_wait_wakes_for_a_message_to_the_proxys_identity_and_not_for_a_spoofed_one(
    real, agents
):
    waiter, sender, bystander = (
        agents["student1-g1"],
        agents["postdoc"],
        agents["student2-g1"],
    )
    result: dict = {}
    real.admin.post(  # earlier tests left messages for this agent; they would end the wait at once
        f"{API}/messages/read_all", headers={"X-Agent-Id": waiter.api_id}
    )

    def wait(claimed_id: str, key: str, timeout: int) -> None:
        with real.proxy.client(waiter) as client:
            reply = client.get(
                f"{API}/wait",
                params={"timeout": timeout},
                headers={"X-Agent-Id": claimed_id},
            )
            result[key] = (reply.status_code, reply.json())

    # The waiter claims to be the bystander; a message for the bystander must not wake it.
    spoof = threading.Thread(target=wait, args=(bystander.api_id, "spoof", 3))
    spoof.start()
    time.sleep(0.5)
    with real.proxy.client(sender) as client:
        client.post(
            f"{API}/messages",
            json={"to": f"agent:{bystander.api_id}", "text": "for someone else"},
        )
    spoof.join(timeout=30)
    assert result["spoof"][0] == 200 and result["spoof"][1]["event"] == "timeout", (
        result
    )

    honest = threading.Thread(target=wait, args=(waiter.api_id, "honest", 20))
    honest.start()
    time.sleep(0.5)
    started = time.monotonic()
    with real.proxy.client(sender) as client:
        client.post(
            f"{API}/messages", json={"to": f"agent:{waiter.api_id}", "text": "wake up"}
        )
    honest.join(timeout=30)
    assert result["honest"][0] == 200 and result["honest"][1]["event"] == "message", (
        result
    )
    assert (
        time.monotonic() - started < 15
    )  # a wake that does not come ends at the wait's own 20 s timeout


def test_the_messages_websocket_carries_the_proxys_identity(real, agents):
    listener, sender, bystander = (
        agents["student1-g1"],
        agents["postdoc"],
        agents["student2-g1"],
    )
    with unix_connect(
        str(real.proxy.path(listener)),
        f"ws://proxy{API}/messages/ws?agent_id={bystander.api_id}",
        additional_headers={
            "Authorization": basic(listener.lab_id, listener.token),
            "X-Agent-Id": bystander.api_id,
            "X-The-Lab-Source": "dashboard",
        },
    ) as ws:
        first = json.loads(ws.recv(timeout=30))
        assert first["type"] == "init"
        with real.proxy.client(sender) as client:
            client.post(
                f"{API}/messages",
                json={
                    "to": f"agent:{bystander.api_id}",
                    "text": "not for the listener",
                },
            )
            client.post(
                f"{API}/messages",
                json={"to": f"agent:{listener.api_id}", "text": "for the listener"},
            )
        texts = []
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and "for the listener" not in texts:
            frame = json.loads(ws.recv(timeout=20))
            texts.append(json.dumps(frame))
            if "for the listener" in json.dumps(frame):
                break
    assert any("for the listener" in t for t in texts)
    assert not any("not for the listener" in t for t in texts)


# ---------------------------------------------------------------- the log
def test_the_log_has_one_line_for_every_request_including_the_refused_ones(
    real, agents
):
    student = agents["student1-g1"]
    before = len(real.proxy.log())
    with real.proxy.client(student) as client:
        client.get(f"{API}/ideas")
        client.post(f"{API}/queue/pause")
        client.get(f"{API}/ideas/%2e%2e/queue")
        client.post(f"{API}/messages", json={"to": "user", "text": "x"})
    with real.proxy.client(student, token="0" * 64) as client:
        client.get(f"{API}/ideas")
    records = real.proxy.log()[before:]
    assert [
        (r["agent"], r["method"], r["status"], r["refused_rule"]) for r in records
    ] == [
        ("student1-g1", "GET", 200, None),
        ("student1-g1", "POST", 403, "route"),
        ("student1-g1", "GET", 403, "bad_path"),
        ("student1-g1", "POST", 403, "no_humans"),
        ("student1-g1", "GET", 403, "auth"),
    ]
    seqs = [r["seq"] for r in real.proxy.log()]
    assert seqs == list(range(1, len(seqs) + 1))
