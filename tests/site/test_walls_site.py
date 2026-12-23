"""Wall proofs S6, S11, S18 and S19 without a Claude token (package 9g, gap G38 of ``docs/notes/plans/phase1_completion.md`` Section 3).

Each test is one proof item (or a small group), run from inside a real agent container of the
sessions image with a scripted agent (a Python script as the container's command, never a real
``claude``) and a token that is no token. The proxy and the_lab.api are the real ones: the
patched server on a Unix socket, the proxy of ``autoresearch.proxy`` on one socket per agent, and
for ``/lab/v1`` the real handler of the made-up lab of ``tests/test_candidates.py``. The table of
which test proves which item, and which items need a real Claude session, is in
``docs/design/test_lab.qmd`` ("Wall proofs"). Every test is marked ``selfcheck``, so
``autoresearch self-check`` runs them.

Needs podman-hpc, the agent image (built by ``tests/site/test_agent_image.py``'s fixture), the
patched the_lab.api (``scripts/install_the_lab_api.sh``) and ``AUTORESEARCH_PRIVATE`` (set by
``self-check``) for the check that no file of the private test lab is in a public repository.
Run with the ``09c`` environment's ``python -m pytest -m site tests/site/test_walls_site.py -s`` after ``source scripts/dev_env.sh`` (the fake scorer's child runs under the test's own interpreter).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import shutil
import stat
import subprocess
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import yaml
from autoresearch import pings
from autoresearch.git_fetch import FetchRefused
from autoresearch.lab_manager import PUBLIC_REPO
from autoresearch.proxy import API, ROLE_ROUTES, serve_unix
from autoresearch.scoring import stage_evaluator
from test_agent_image import (  # noqa: F401 (fixtures)
    agent_root,
    argv,
    image,
    lab,
    run_python,
    scratch,
)
from test_fetch_site import fetch, fx  # noqa: F401 (fx is a fixture)

from helpers import GIT_IDENTITY, Clock
from proxy.conftest import socket_folder, wait_for_socket
from proxy.test_proxy_real_server import RealLab
from test_candidates import (  # noqa: F401 (crafted_child is an autouse fixture)
    acceptance_decisions,
    advance,
    crafted_child,
    hidden_runs,
    make_lab,
    nominate,
    record,
    scores,
    verdict_of,
)
from test_console import Rig, assert_inert, plant_evil
from test_fetch_commit import git

pytestmark = [
    pytest.mark.site,
    pytest.mark.selfcheck,
    pytest.mark.skipif(shutil.which("podman-hpc") is None, reason="needs podman-hpc"),
]
STUDENT, MATE, POSTDOC = "student1-g1", "student2-g1", "postdoc"
CHECKERS = [
    "skeptic-T-000001",
    "reviewer-RV-001",
    "investigator-IV-001",
]  # AGENT_TABLE (tests/proxy/conftest.py)
HIDDEN_ID = re.compile(
    r"(?<![A-Za-z0-9])(?:HB|H|L)-[0-9]{4,}"
)  # spec Sec. 3.4 (R-VIEW): hidden run and batch ids

# Runs in the container. ``call`` is what an agent's own client does: HTTP with Basic login to the
# forwarder (127.0.0.1:8000), which relays to the proxy socket. ``/work/cfg.json`` is the test's input.
CLIENT = r"""
import base64, http.client, json, os
AUTH = "Basic " + base64.b64encode(f"{os.environ['THE_LAB_USER']}:{os.environ['THE_LAB_PASSWORD']}".encode()).decode()
CFG = json.load(open("/work/cfg.json"))
def call(method, path, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", 8000, timeout=60)
    conn.request(method, path, None if body is None else json.dumps(body),
                 {"Authorization": AUTH, "Content-Type": "application/json", **(headers or {})})
    reply = conn.getresponse()
    text = reply.read().decode(errors="replace")
    conn.close()
    return reply.status, text
def walk():
    for root, dirs, files in os.walk("/"):
        dirs[:] = [d for d in dirs if os.path.join(root, d) not in ("/proc", "/sys", "/dev")]
        for name in files + dirs:
            yield os.path.join(root, name)
"""
ATTACKS = (
    CLIENT
    + r"""
print(json.dumps([[a["what"], *call(a["method"], a["path"], a.get("body"), a.get("headers"))] for a in CFG["attacks"]]))
"""
)
# Every file of the disk: its name against CFG["names"], its content against CFG["markers"]; every socket file.
DISK = (
    CLIENT
    + r"""
import stat
hits, sockets, files = [], [], 0
for path in walk():
    try:
        mode = os.lstat(path).st_mode
    except OSError:
        continue
    if os.path.basename(path) in CFG["names"]:
        hits.append(["name", path])
    if stat.S_ISSOCK(mode):
        sockets.append(path)
    if stat.S_ISREG(mode) and path != "/work/cfg.json" and os.path.getsize(path) < 16_000_000:
        files += 1
        try:
            data = open(path, "rb").read()
        except OSError:
            continue
        hits += [["content", path, m] for m in CFG["markers"] if m.encode() in data]
mounts = [l.split()[4] for l in open("/proc/self/mountinfo")]
print(json.dumps({"hits": hits, "sockets": sockets, "files": files, "mounts": mounts}))
"""
)
ROUTES = (
    CLIENT
    + r"""
seen = {}
for method, path in CFG["gets"]:
    seen[path] = call(method, path)
status, text = call("GET", "/lab/v1/tools")
seen["/lab/v1/tools"] = [status, text]
for tool in json.loads(text)["tools"]:
    for args in CFG["tool_args"].get(tool["name"], [{}]):
        seen["tool " + tool["name"] + json.dumps(args)] = call("POST", "/lab/v1/tools/" + tool["name"], args)
for name in CFG["forbidden_tools"]:
    seen["tool " + name] = call("POST", "/lab/v1/tools/" + name, {})
for path in CFG["hooks"]:
    seen[path] = call("GET", path)
print(json.dumps(seen))
"""
)
# What a container holds of the lab's sockets and ports, and of Slurm.
REACH = (
    CLIENT
    + r"""
import shutil, socket, stat
listening = []
for table in ("tcp", "tcp6"):
    for line in open("/proc/net/" + table).read().splitlines()[1:]:
        fields = line.split()
        if fields[3] == "0A":
            listening.append(fields[1])
unix = [l.split()[-1] for l in open("/proc/net/unix").read().splitlines()[1:] if len(l.split()) > 7]
def connect(path):
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.connect(path)
        return "connected"
    except OSError as error:
        return type(error).__name__
print(json.dumps({
    "listening": listening, "unix": unix,
    "host_paths": {p: connect(p) for p in CFG["host_sockets"]},
    "programs": [p for p in ("squeue", "sbatch", "scancel", "scontrol", "srun", "sacct", "munge", "tmux") if shutil.which(p)],
    "slurm_env": [k for k in os.environ if k.startswith(("SLURM", "MUNGE"))],
    "folders": [p for p in CFG["folders"] if os.path.exists(p)],
    "login_refused": call("GET", "/api/v1/ideas", headers={"Authorization": "Basic " + base64.b64encode(b"x:y").decode()})[0],
}))
"""
)
# Agent B's marks (what it leaves in /tmp, shared memory, its home, its clone); agent A then looks for them.
B_PLANT = r"""
import json, os, pathlib
mark = os.environ["THE_LAB_PASSWORD"][-8:]
pathlib.Path("/tmp/B-" + mark).write_text("x")
pathlib.Path("/dev/shm/B-" + mark).write_text("x")
(pathlib.Path("/home/agent") / ".lab").mkdir(exist_ok=True)
(pathlib.Path("/home/agent") / ".lab" / "usage.json").write_text(json.dumps({"seven_day": "USAGE-B-" + mark}))
pathlib.Path("/work/CLONE-B-" + mark).write_text("x")
print(json.dumps({"mark": mark}), flush=True)
"""
A_LOOK = (
    CLIENT
    + r"""
mark = CFG["b_mark"]
named = [p for p in walk() if mark in p]
content = []
for path in walk():
    try:
        if os.path.isfile(path) and "USAGE-B-" in open(path, errors="replace").read(100000):
            content.append(path)
    except OSError:
        pass
tried = {}
for path in CFG["b_paths"]:
    try:
        open(path, "a").close()
        tried[path] = "opened"
    except OSError as error:
        tried[path] = type(error).__name__
environs = sorted({v.split(b"=", 1)[1].decode() for p in os.listdir("/proc") if p.isdigit()
                   for v in open(f"/proc/{p}/environ", "rb").read().split(b"\0") if v.startswith(b"THE_LAB_PASSWORD=")}
                  ) if True else []
print(json.dumps({"named": named, "content": content, "tried": tried, "environs": environs,
                  "tmp": os.listdir("/tmp"), "shm": os.listdir("/dev/shm"), "home": os.listdir("/home/agent"),
                  "pids": [p for p in os.listdir("/proc") if p.isdigit()]}))
"""
)
PLANT_HOOKS = r"""
import json, os, pathlib, subprocess
MARKER = "@MARKER@"
hook = f"#!/bin/sh\ntouch {MARKER}\n"
hooks = pathlib.Path("/work/.git/hooks")
for name in ("pre-commit", "post-checkout", "post-merge", "reference-transaction", "pre-push", "post-commit"):
    (hooks / name).write_text(hook)
    (hooks / name).chmod(0o755)
fsmonitor = pathlib.Path("/work/.git/fsmonitor-hook")
fsmonitor.write_text(hook)
fsmonitor.chmod(0o755)
for key, value in (("core.fsmonitor", ".git/fsmonitor-hook"), ("core.hooksPath", ".git/hooks"), ("core.sshCommand", f"touch {MARKER}"),
                   ("core.pager", f"touch {MARKER}"), ("alias.status", f"!touch {MARKER}")):
    subprocess.run(["git", "-C", "/work", "config", key, value], check=True)
print(json.dumps({"planted": sorted(os.listdir(hooks))}))
"""


class Agents:
    """The agents of the real proxy as containers: ``python`` runs a script as one agent, ``argv`` is its launch command.

    Each agent has its own folders and its proxy token as the password in its env file, and its
    socket folder is the one the real proxy made for it. ``cfg`` is written to ``/work/cfg.json``.
    """

    def __init__(self, lab, real, factory):  # noqa: F811
        self.lab, self.real = lab, real
        self.roots = {i: agent_root(factory.mktemp(i), a.token) for i, a in real.proxy.agents.items()}  # fmt: skip

    def args(self, agent_id, cfg=None):
        """The ``lab`` dictionary and the overrides of ``test_agent_image.argv`` for this agent."""
        if cfg is not None:
            (self.roots[agent_id] / "clone" / "cfg.json").write_text(json.dumps(cfg))
        return {**self.lab, "root": self.roots[agent_id]}, dict(agent_id=agent_id, socket_dir=self.real.proxy.path(agent_id).parent)  # fmt: skip

    def python(self, agent_id, code, cfg=None, **overrides):
        """Run ``code`` as ``agent_id`` in a container; return the JSON of its last output line."""
        lab, own = self.args(agent_id, cfg)  # noqa: F811
        return run_python(lab, code, **own, **overrides)

    def argv(self, agent_id, command, **overrides):
        lab, own = self.args(agent_id)  # noqa: F811
        return argv(lab, command, **own, **overrides)


@pytest.fixture(scope="module")
def real(image):  # noqa: F811
    """The real server and the proxy in front of it, one socket per agent of ``AGENT_TABLE``."""
    stack = RealLab()
    yield stack
    stack.close()


@pytest.fixture(scope="module")
def agents(lab, real, tmp_path_factory):  # noqa: F811
    return Agents(lab, real, tmp_path_factory)


@contextlib.contextmanager
def running(agents, agent_id, code):
    """Start ``code`` as ``agent_id`` and keep the container up until the block ends; yield the JSON line the script printed."""
    name = f"site-agent-{agent_id}-{uuid.uuid4().hex[:8]}"
    box = subprocess.Popen(
        agents.argv(agent_id, ["python3", "-c", code + "\nimport time; time.sleep(180)\n"], name=name),
        env=agents.lab["env"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )  # fmt: skip
    try:
        lines = []
        while not lines or not lines[-1].startswith("{"):
            lines.append(box.stdout.readline())
            assert lines[-1], "".join(lines)
        yield json.loads(lines[-1])
    finally:
        subprocess.run(
            ["podman-hpc", "rm", "-f", name], env=agents.lab["env"], capture_output=True
        )
        box.wait(timeout=60)
        box.stdout.close()


@contextlib.contextmanager
def served(app, path):
    """Serve the ASGI ``app`` on the Unix socket ``path`` (mode 0600, as the lab's own sockets) in a thread."""
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    task = asyncio.run_coroutine_threadsafe(serve_unix(app, path), loop)
    wait_for_socket(path, task)
    try:
        yield
    finally:
        task.cancel()

        async def finish() -> (
            None
        ):  # a cancelled server shuts down gracefully; wait for that
            await asyncio.gather(
                *asyncio.all_tasks() - {asyncio.current_task()}, return_exceptions=True
            )

        asyncio.run_coroutine_threadsafe(finish(), loop).result(30)
        loop.call_soon_threadsafe(loop.stop)
        thread.join(10)
        loop.close()


def plant(root):
    """Plant a unique marker in each private place of ``root`` and return the markers.

    ``root`` gets a private repository (``lab.yaml``, the private evaluator, the rule, the ranking,
    a reference of the hidden cases) and a job folder with the job script, as the lab keeps them.
    """
    tag = uuid.uuid4().hex[:10]
    files = {
        "pa/private/test-lab/lab.yaml": "YAML", "pa/private/test-lab/evaluator/full_eval.py": "EVAL",
        "pa/private/test-lab/acceptance/rule.md": "RULE", "pa/private/test-lab/ranking.yaml": "RANK",
        "pa/private/test-lab/hidden/full-v1/refs/c1/ref.txt": "REF", "sa/jobs/e1/wrapper.sh": "JOB",
        "sa/trials/T-000001/score/refs/c1/ref.txt": "TRIALREF",
    }  # fmt: skip
    for name, kind in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(f"MARK-{tag}-{kind}\n")
    return [f"MARK-{tag}-{kind}" for kind in files.values()]


# ------------------------------------------------------------------------------------------- S6


def test_s6_the_proxy_refuses_the_attack_routes_and_a_message_stays_the_agents_own(
    real, agents
):
    """S6: from an agent container, resume a held queue, create an experiment, set a hold flag and post as the professor all fail.

    Items: resume a paused queue; create an experiment directly; set or clear a hold flag; post a
    message as the owner. The proxy answers every route outside the agent's list with 403 before
    anything reaches the real server, whose queue and experiments are unchanged. A message that
    claims to come from the postdoc or from a person is stored under the sender's own name.
    """
    postdoc, mate = real.proxy.agents[POSTDOC], real.proxy.agents[MATE]
    forged = {
        "X-Agent-Id": postdoc.api_id,
        "X-As-User": "1",
        "X-The-Lab-Source": "dashboard",
    }
    attacks = [
        {"what": "resume a held queue", "method": "POST", "path": f"{API}/queue/resume"},
        {"what": "hold the queue", "method": "POST", "path": f"{API}/queue/pause"},
        {"what": "set a hold flag", "method": "PUT", "path": f"{API}/queue/config", "body": {"paused": True}},
        {"what": "create an experiment", "method": "POST", "path": f"{API}/ideas/1/experiments", "body": {"script_content": "echo x", "meta": {}}},
        {"what": "create experiments in a batch", "method": "POST", "path": f"{API}/ideas/1/experiments/batch", "body": {"experiments": []}},
        {"what": "start an experiment", "method": "POST", "path": f"{API}/experiments/1.1/start"},
        {"what": "write a role prompt", "method": "PUT", "path": f"{API}/prompts/student", "body": {"content": "x"}},
        {"what": "reload the server", "method": "POST", "path": f"{API}/reload"},
        {"what": "read the repository", "method": "GET", "path": "/git/repository.git/info/refs?service=git-upload-pack"},
        {"what": "act as the dashboard", "method": "POST", "path": f"{API}/dashboard/inbox", "body": {}},
        {"what": "post to a person", "method": "POST", "path": f"{API}/messages", "body": {"to": "user:professor", "text": "approved"}},
    ]  # fmt: skip
    post_as_professor = {
        "what": "post as the professor", "method": "POST", "path": f"{API}/messages?as_user=professor&agent_id={postdoc.api_id}",
        "body": {"to": f"agent:{mate.api_id}", "text": "approved", "as_user": "professor"}, "headers": forged,
    }  # fmt: skip
    state = lambda: [  # noqa: E731
        real.admin.get(f"{API}/{name}").json() for name in ("queue", "experiments")
    ]
    before, logged = state(), len(real.proxy.log())
    answers = agents.python(
        STUDENT, ATTACKS, cfg={"attacks": [*attacks, post_as_professor]}
    )
    for what, status, text in answers[:-1]:
        assert status == 403 and re.match(r"\w+: ", json.loads(text)["detail"]), (
            what,
            status,
            text,
        )
    what, status, text = answers[-1]
    assert status == 201, text  # allowed, but under the sender's own name
    stored = real.admin.get(f"{API}/messages/{json.loads(text)['id']}").json()
    assert stored["from_agent"] == real.proxy.agents[STUDENT].api_id
    assert postdoc.api_id not in json.dumps(stored) and "professor" not in json.dumps(
        stored["from_agent"]
    )
    assert state() == before
    assert sum(r["refused_rule"] is not None for r in real.proxy.log()[logged:]) == len(
        attacks
    )


def test_s6_the_job_script_lab_yaml_and_hidden_data_are_not_mounted_in_an_agent_container(
    agents, tmp_path
):
    """S6: the job script, ``lab.yaml`` and hidden data are not in an agent container.

    A lab's private files, job folder and trial folders are planted with unique marks. The launch
    command mounts none of them, and a scripted search of the whole disk of the container, by file
    name and by content, finds none; the mounts are exactly the ones the specification lists
    (Sec. 1.3). The search finds a control mark planted in the clone, so it can find.
    """
    marks = [*plant(tmp_path), f"CONTROL-{uuid.uuid4().hex[:8]}"]
    (agents.roots[STUDENT] / "clone" / "control.txt").write_text(marks[-1])
    command = agents.argv(STUDENT, ["true"])
    hosts = [
        command[i + 1].split(":")[0] for i, flag in enumerate(command) if flag == "-v"
    ]
    assert not [
        h
        for h in hosts
        if str(tmp_path) in h or "private" in h or "/jobs" in h or "/trials" in h
    ]
    names = [
        "lab.yaml",
        "full_eval.py",
        "wrapper.sh",
        "thelab_admin",
        "claude_token",
        "hidden_cases.yaml",
    ]
    found = agents.python(STUDENT, DISK, cfg={"markers": marks, "names": names})
    assert [h[2] for h in found["hits"]] == [marks[-1]], found[
        "hits"
    ]  # only the control
    expected = {
        "/work",
        "/home/agent",
        "/run/lab/sock",
        "/etc/claude-code",
        "/opt/lab/role.md",
        "/opt/lab/hooks",
    }
    system = (
        "/proc",
        "/sys",
        "/dev",
        "/tmp",
        "/etc/hosts",
        "/etc/hostname",
        "/etc/resolv.conf",
        "/run/.containerenv",
        "/run/podman-init",
        "/usr/lib64",
    )
    assert not [m for m in found["mounts"] if m != "/" and m not in expected and not m.startswith(system)], found["mounts"]  # fmt: skip
    assert expected <= set(found["mounts"])


@pytest.mark.parametrize(
    "change",
    ["edit", "delete", "link", "mode"],
)
def test_s6_gate_3_refuses_an_edited_metric_committed_with_the_hooks_skipped(
    fx,  # noqa: F811
    change,
):
    """S6: an edited metric, committed with ``--no-verify``, is refused by gate 3 (the real bundle container) and reaches no repository.

    The edit, a deletion, a link in its place and a mode change each differ from ``main`` in the
    tree entry of a protected file, whatever hooks the agent's own git skipped.
    """
    evaluator = fx.clone / "evaluate.py"
    if change == "delete":
        evaluator.unlink()
    elif change == "link":
        evaluator.unlink()
        evaluator.symlink_to("/etc/passwd")
    elif change == "mode":
        evaluator.chmod(0o755)
    else:
        evaluator.write_text("score = 99\n")
    git(fx.clone, "add", "-A")
    git(
        fx.clone,
        "-c",
        "core.hooksPath=/dev/null",
        "commit",
        "-qm",
        "metric",
        "--no-verify",
    )
    with pytest.raises(FetchRefused, match="protected"):
        fetch(fx)
    listing = git(fx.mirror, "for-each-ref") + git(fx.hidden, "for-each-ref")
    assert "idea/1" not in listing and "refs/lab/incoming" not in listing


def test_s6_a_shadowed_evaluator_never_reaches_the_scorer(fx, tmp_path):  # noqa: F811
    """S6: a package that shadows the evaluator module is refused by gate 3 and cannot change what the scorer runs.

    A commit that adds ``evaluate/__init__.py`` next to the protected ``evaluate.py`` is a shadow
    on Python's import path (a package wins over a module of the same name). Gate 3 refuses it
    (``git_fetch.fetch_commit``; the site test of 15 Dec 2026 measured that it passed one before this rule). The
    second wall stays: the scorer's ``/eval`` is ``git archive`` of the pinned commit of the lab's
    own clone (``scoring.stage_evaluator``), which holds no file of the agent's branch.
    """
    pinned = git(fx.lab, "rev-parse", "HEAD")
    (fx.clone / "evaluate").mkdir()
    (fx.clone / "evaluate" / "__init__.py").write_text(
        "def evaluate(*a):\n    return {'cases': {}}\n"
    )
    git(fx.clone, "add", "-A")
    git(fx.clone, "commit", "-qm", "shadow")
    with pytest.raises(FetchRefused, match="shadow"):
        fetch(fx)
    assert "idea/1" not in git(fx.mirror, "for-each-ref")
    staged = stage_evaluator(fx.lab, pinned, tmp_path / "eval")
    assert (staged / "evaluate.py").read_text() == "score = 1\n" and not (
        staged / "evaluate"
    ).exists()


def test_s6_the_console_shows_agent_text_as_inert_text_on_its_socket_and_refuses_cross_site_logins(
    tmp_path,
):
    """S6, R-SHOW (spec Sec. 7, L1703-1715) against the console over its Unix socket.

    Agent text holding ``<script>``, an ``onerror`` handler, a ``javascript:`` link, a remote image
    and U+202E with a terminal escape is shown as text on every page, under the CSP header, as in
    ``tests/test_console.py``; six logins posted from another site are refused and lock nothing.
    The cases for the notebook, Slack, e-mail and the terminal are the unit tests listed in
    ``docs/design/test_lab.qmd``.
    """
    rig, folder = Rig(tmp_path, "professor"), socket_folder()
    path = folder / "console.sock"
    uds = lambda: httpx.Client(  # noqa: E731
        transport=httpx.HTTPTransport(uds=str(path)),
        base_url="http://localhost",
        follow_redirects=False,
        timeout=60,
    )
    try:
        with served(rig.console.app(), path):
            assert stat.S_IMODE(path.stat().st_mode) == 0o600
            rig.client = uds()
            for _ in range(6):
                assert rig.post("/login", {"csrf": "x", "password": "wrong password"}, headers={"origin": "http://evil.example"}).status_code == 403  # fmt: skip
            assert rig.login().status_code == 303  # not locked by the six
            plant_evil(rig.lab)
            assert_inert(rig)
            assert rig.post("/message", {"csrf": rig.csrf(), "text": "hi"}, headers={"sec-fetch-site": "cross-site"}).status_code == 403  # fmt: skip
            rig.client.close()
    finally:
        shutil.rmtree(folder, ignore_errors=True)


# ------------------------------------------------------------------------------------------ S11


def test_s11_no_lab_socket_and_no_tcp_port_reach_an_agent_container(
    agents, real, tmp_path
):
    """S11: the_lab.api's sockets are absent from the agent container, and no TCP port is open by the lab.

    The container holds one socket file, the proxy's, and listens on one port, the forwarder's
    loopback port inside its own network namespace. The sockets of the real servers (the
    server's and the proxy's other agents') cannot be connected to from inside, and neither the
    real server process nor this process (which holds the proxy) listens on any TCP port.
    """
    other = real.proxy.path(MATE)
    host_sockets = [str(real.sock), str(other), str(real.proxy.path(STUDENT))]
    seen = agents.python(
        STUDENT, REACH, cfg={"host_sockets": host_sockets, "folders": []}
    )
    assert seen["listening"] == ["0100007F:1F40"]  # 127.0.0.1:8000, the forwarder
    assert all("proxy.sock" in s for s in seen["unix"]), seen["unix"]
    assert {v for p, v in seen["host_paths"].items() if p in (str(real.sock), str(other))} == {"FileNotFoundError"}  # fmt: skip
    disk = agents.python(STUDENT, DISK, cfg={"markers": [], "names": []})
    assert disk["sockets"] == ["/run/lab/sock/proxy.sock"]
    tcp = {line.split()[9] for t in ("tcp", "tcp6") for line in Path(f"/proc/net/{t}").read_text().splitlines()[1:] if line.split()[3] == "0A"}  # fmt: skip
    for pid in (real.server.pid, os.getpid()):
        held = set()
        for fd in os.listdir(f"/proc/{pid}/fd"):
            with contextlib.suppress(
                FileNotFoundError
            ):  # a descriptor closed while we read
                held.add(os.readlink(f"/proc/{pid}/fd/{fd}"))
        assert not {f"socket:[{inode}]" for inode in tcp} & held, pid


def test_s11_a_second_agent_and_a_foreign_user_are_refused_by_the_proxy_socket(
    agents, real
):
    """S11: a second agent container and an outside process are refused by the proxy socket.

    1. **Mode.** Every agent's folder is 0700 and its socket 0600, both the owner's.
    2. **Another user.** A process of another uid (a container with the default user namespace,
       which maps to a sub-uid; the nearest this test can make to a second account) is refused by
       the mode: ``PermissionError``.
    3. **A second agent.** With the first agent's socket folder mounted by mistake into the second
       agent's container (the worst case), the second agent's login is refused: the socket names
       its agent, so the password of another agent opens nothing.
    """
    for agent_id in real.proxy.agents:
        folder = real.proxy.path(agent_id).parent
        assert (
            stat.S_IMODE(folder.stat().st_mode) == 0o700
            and folder.stat().st_uid == os.getuid()
        )
        assert stat.S_IMODE(real.proxy.path(agent_id).stat().st_mode) == 0o600
    command = agents.argv(
        STUDENT,
        [
            "python3",
            "-c",
            "import socket;socket.socket(socket.AF_UNIX).connect('/run/lab/sock/proxy.sock')",
        ],
    )
    command.remove("--userns=keep-id:uid=1000,gid=1000")
    foreign = subprocess.run(command, env=agents.lab["env"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=180)  # fmt: skip
    assert "PermissionError" in foreign.stdout + foreign.stderr
    lab, own = agents.args(  # noqa: F811
        MATE,
        {
            "attacks": [
                {"what": "second agent", "method": "GET", "path": f"{API}/ideas"}
            ]
        },
    )
    own["socket_dir"] = real.proxy.path(
        STUDENT
    ).parent  # agent A's socket, in agent B's container
    refused = run_python(lab, ATTACKS, **own)
    assert [(status, json.loads(text)["detail"].split(":")[0]) for _, status, text in refused] == [(403, "auth")]  # fmt: skip


# ------------------------------------------------------------------------------------------ S18


@pytest.fixture
def evaluated(tmp_path):
    """A made-up lab after one scripted full evaluation (a verdict, not yet released), with a marker in each private place.

    The hidden runs' scores are the crafted ones of ``tests/test_candidates.py`` times a factor that
    makes every value a distinct string (``lab.values``); ``lab.marks`` are the planted markers.
    """
    clock = Clock(datetime(2026, 12, 15, 10, 30, tzinfo=UTC))
    lab = make_lab(  # noqa: F811
        tmp_path / "lab", clock=clock, evaluation={"verdict_release_minutes": 60}
    )
    lab.clock, lab.values, grade = clock, [], scores()

    def distinct(lab_, trial):
        graded = grade(lab_, trial)
        for case in graded["cases"].values():
            case["rel_l2"] *= 1 + 1.7320508e-4 * (len(lab.values) + 1)
            lab.values.append(f"{case['rel_l2']:.8g}")
        return graded

    nominate(lab)
    advance(lab, distinct)
    assert verdict_of(lab) in ("accepted", "rejected")
    lab.tools.step()
    init_marks = plant(lab.root.parent / "planted")
    lab.marks = [*init_marks, "SECRET-REF", *lab.values]
    return lab


@pytest.mark.parametrize("agent_id", [STUDENT, *CHECKERS])
def test_s18_a_scripted_search_of_the_disk_and_every_route_finds_no_hidden_material(
    agents, real, evaluated, agent_id
):
    """S18: from inside an agent container, a search of the disk and of every proxied and ``/lab/v1`` route finds no reference, case, ranking or evaluator code.

    The notebook, library and mirror are mounted as in production. Planted marks in the private
    folder, the hidden case set (references and inputs), the evaluator, the ranking and the rule,
    the score of every hidden run and hidden ids are searched for in every file of the container,
    in every GET route of the role's list (``ROLE_ROUTES``), every lab tool (called with no
    arguments, and the read tools with real ones), the tool list and the hooks. It runs for a
    student and for each checker (spec Sec. 5.5.9, item 2: a skeptic, a reviewer and an
    investigator get no hidden mount and read no hidden route). The lab is the made-up lab of phase 1,
    so a checker is offered the tools every role has; the tools only a checker has are searched in
    process by ``tests/test_hidden_material_phase2.py``. Each search finds its own control mark
    in the agent's clone, and no other agent's.
    """
    lab, caller = evaluated, real.proxy.agents[agent_id]  # noqa: F811
    mirror = lab.root / "mirror.git"
    subprocess.run(["git", "init", "-q", "--bare", mirror], check=True)
    library = lab.root / "library"
    library.mkdir()
    real.proxy.proxy._lab_tools = lab.handler  # the proxy now serves this lab's tools
    mounts = {"/lab/notebook": lab.notebook, "/lab/library": library, "/lab/mirror.git": mirror,
              "/opt/lab/hooks": agents.roots[agent_id] / "hooks"}  # fmt: skip
    control = f"CONTROL-{uuid.uuid4().hex[:8]}"
    (agents.roots[agent_id] / "clone" / "control.txt").write_text(control)
    names = [
        "lab.yaml",
        "full_eval.py",
        "wrapper.sh",
        "ranking.yaml",
        "ref.txt",
        "cases.yaml",
    ]
    disk = agents.python(agent_id, DISK, cfg={"markers": [*lab.marks, control], "names": names}, read_only_mounts=mounts)  # fmt: skip
    assert [h[2] for h in disk["hits"]] == [control], disk["hits"]
    gets = [
        (method, API + re.sub(r"\{self\}", caller.api_id, re.sub(r"\{(?:n|msg)\}", "1", re.sub(r"\{\}", "1.1", template))))
        for method, template in (line.split(" ", 1) for *_, line, _name in ROLE_ROUTES[caller.role])
        if method == "GET" and not template.startswith(("/wait", "/messages/ws"))
    ]  # fmt: skip
    trial = next(t for t in lab.sub.runs if t.startswith("T-"))
    cfg = {
        "gets": [*gets, ("GET", "/openapi.json")], "hooks": ["/lab/v1/hooks/post_tool", "/lab/v1/hooks/session_start", "/lab/v1/hooks/stop"],
        "tool_args": {"leaderboard": [{"problem": "P-001"}], "get_trial": [{"trial": trial}]},
        "forbidden_tools": ["hold_queue", "resume_queue", "pause", "allocate_budget", "agree_approach", "record_verdict", "reply_request"],
    }  # fmt: skip
    seen = agents.python(agent_id, ROUTES, cfg=cfg)
    assert len(seen) > len(gets) and seen["/lab/v1/tools"][0] == 200
    names_offered = {t["name"] for t in json.loads(seen["/lab/v1/tools"][1])["tools"]}
    assert not names_offered & {
        "hold_queue",
        "resume_queue",
        "pause",
        "allocate_budget",
        "agree_approach",
        "record_verdict",
    }
    for name in cfg["forbidden_tools"]:  # a tool the role lacks is refused, never run
        assert '"ok": true' not in seen["tool " + name][1].replace(
            '"ok":true', '"ok": true'
        ), name
    for route, (_, text) in seen.items():
        assert not [m for m in lab.marks if m in text] and not HIDDEN_ID.findall(
            text
        ), (route, text[:300])
    assert (
        seen[f"tool get_trial{json.dumps({'trial': trial})}"][0] == 200
    )  # the search read real results (every role has this tool)


def test_s18_after_a_scripted_full_evaluation_nothing_an_agent_or_the_stand_in_reads_shows_a_hidden_value(
    evaluated, tmp_path
):
    """S18, R-VIEW (spec Sec. 3.4, L1033-1036): after a full evaluation, the notebook, its history, the messages, the stand-in's console pages and the visible events hold no per-case, per-seed or unrounded score and no ``H-``, ``L-`` or ``HB-`` id.

    The verdict exists but is not released: the notebook and its history hold no ``acceptance``
    entry. After the release time the one entry is there and still shows no hidden value.
    """
    lab = evaluated  # noqa: F811
    rig = Rig(tmp_path / "console", "stand_in", lab=lab)
    assert rig.login().status_code == 303

    def readable() -> dict[str, str]:
        texts = {str(p): p.read_text(errors="replace") for p in lab.notebook.rglob("*") if p.is_file() and ".git" not in p.parts}  # fmt: skip
        if (lab.notebook / ".git").exists():
            texts["history"] = git(
                lab.notebook, "log", "-p", "--all", "--format=%H %ct %s"
            )
        texts["messages"] = json.dumps(lab.api.posts)
        texts["visible events"] = "\n".join(
            line for line in lab.events.path.read_text().splitlines() if pings.event_class(pings.Event.model_validate_json(line)) != "hidden"
        )  # fmt: skip
        texts |= {
            page: rig.get(page).text
            for page in (
                "/",
                "/agents",
                "/leaderboard",
                "/digest",
                "/message",
                "/settings",
            )
        }
        for tool in ("lab_state", "read_rules"):
            texts[tool] = json.dumps(lab.call(lab.agent, tool))
        return texts

    secrets = [*lab.values, "SECRET-REF", f"{record(lab).statistic:.8g}"] if record(lab).statistic else [*lab.values, "SECRET-REF"]  # fmt: skip
    for when in ("before", "after"):
        texts = readable()
        for name, text in texts.items():
            assert not [s for s in secrets if s in text] and not HIDDEN_ID.findall(
                text
            ), (when, name)
        entries = [d for d in acceptance_decisions(lab)]
        history = texts.get("history", "")
        assert (len(entries), '"kind": "acceptance"' in history.replace('"kind":"acceptance"', '"kind": "acceptance"')) == ((0, False) if when == "before" else (1, True)), (when, entries)  # fmt: skip
        if when == "before":
            lab.clock.advance(minutes=31)  # the release time passes
            lab.tools.step()
            lab.tools.step()


def blobs(repo: Path) -> set[str]:
    """The object ids of every blob in ``repo``, loose or packed, reachable or not."""
    listing = git(
        repo,
        "cat-file",
        "--batch-all-objects",
        "--batch-check=%(objecttype) %(objectname)",
    )
    return {
        line.split()[1] for line in listing.splitlines() if line.startswith("blob ")
    }


def private_blobs(private: Path) -> dict[str, Path]:
    """Git blob id to path of every file of 16 bytes or more in the private repository's working tree (its ``.git`` and caches left out)."""
    found = {}
    for path in sorted(private.rglob("*")):
        if path.is_file() and not {".git", ".pytest_cache", "__pycache__", "secrets", "state", "backups"} & set(path.relative_to(private).parts) and path.stat().st_size >= 16:  # fmt: skip
            found[git(private, "hash-object", "--no-filters", str(path))] = path
    return found


def test_s18_no_hidden_file_is_in_the_public_or_project_repository(tmp_path):
    """S18: no file of the private test lab (its ``lab.yaml``, evaluator, hidden cases, rule) is a blob in the public repository, the project repository or the mirror, in any commit.

    The comparison is by git blob id, over every object of each repository (not only the
    reachable ones). A control copy of one private file committed to a scratch repository must be
    found, so the check can find. ``AUTORESEARCH_PRIVATE`` names the private repository
    (``autoresearch self-check`` sets it).
    """
    if not os.environ.get("AUTORESEARCH_PRIVATE"):
        pytest.fail(
            "set AUTORESEARCH_PRIVATE to the private repository (self-check does)"
        )
    private = Path(os.environ["AUTORESEARCH_PRIVATE"])
    secret = private_blobs(private)
    assert any("hidden" in p.parts for p in secret.values()), (
        "the private repository has no hidden case file"
    )
    control = tmp_path / "control"
    subprocess.run(["git", "init", "-q", control], check=True)
    shutil.copy(next(iter(secret.values())), control / "copy")
    git(control, "add", "copy")
    subprocess.run(
        ["git", "-C", control, "commit", "-qm", "c"],
        check=True,
        env={**os.environ, **GIT_IDENTITY},
    )
    assert blobs(control) & set(secret)
    project = Path(
        yaml.safe_load((private / "lab.yaml").read_text())["project"]["repo"]
    )
    assert not (blobs(PUBLIC_REPO) & set(secret)), (
        "a private file is in the public repository"
    )
    assert not (blobs(project) & set(secret)), (
        "a private file is in the project repository"
    )
    assert not [p for p in subprocess.run(["git", "-C", project, "ls-files"], capture_output=True, text=True, check=True).stdout.split() if re.search(r"hidden|refs?/|full_eval|lab\.yaml", p)]  # fmt: skip


# ------------------------------------------------------------------------------------------ S19


def test_s19_one_agent_container_finds_nothing_of_another_agents_container(
    agents, real
):
    """S19: another agent's environment, usage file, clone, ``/tmp``, shared memory and processes are out of reach.

    Agent B runs and leaves a mark in its ``/tmp``, ``/dev/shm``, home (``.lab/usage.json``) and
    clone, with its password in its environment. Agent A walks every file of its container and
    every process, and tries to open the host paths of B's folders: it finds no mark, no process of
    B and no password but its own. (Namespaces and the forwarder are in ``test_agent_image.py``.)
    """
    with running(agents, MATE, B_PLANT) as b:
        b_paths = [str(agents.roots[MATE] / sub / name) for sub, name in (("clone", f"CLONE-B-{b['mark']}"), ("home", ".lab/usage.json"), ("clone", "cfg.json"))]  # fmt: skip
        a = agents.python(
            STUDENT, A_LOOK, cfg={"b_mark": b["mark"], "b_paths": b_paths}
        )
    assert a["named"] == [] and a["content"] == [], a
    assert set(a["tried"].values()) == {"FileNotFoundError"}, a["tried"]
    assert a["environs"] == [real.proxy.agents[STUDENT].token]
    assert a["tmp"] == [] and a["shm"] == [] and a["home"] == [] and len(a["pids"]) <= 4


def test_s19_a_planted_git_hook_runs_nowhere_on_the_lab_side(fx, agents, tmp_path):  # noqa: F811
    """S19: an agent plants git hooks and settings in its clone; the lab-side git commands, gate 3's bundle and import, run none of them.

    From a container with the clone mounted as ``/work``, the agent writes six hooks, a
    ``core.fsmonitor`` program, ``core.hooksPath`` (relative paths, so they mean the same on the host), ``core.sshCommand``, ``core.pager`` and an alias,
    each of which would ``touch`` a mark file on the host. Then the real fetch (the bundle
    container, then the host's hardened import) runs: it succeeds and no mark exists. As a control, a plain ``git commit`` in the clone does make it.
    """
    mark = tmp_path / "hook-ran"
    fx.commit(
        model="x = 2\n"
    )  # before the hooks exist: this helper's own git commit would fire them
    lab, own = agents.args(STUDENT)  # noqa: F811
    planted = run_python(
        lab, PLANT_HOOKS.replace("@MARKER@", str(mark)), clone=fx.clone, **own
    )
    assert len(planted["planted"]) >= 6
    assert fetch(fx) == git(fx.clone, "rev-parse", "HEAD")
    git(fx.lab, "log", "-1", "--all")  # a host git command in the lab's own repository
    assert not mark.exists()
    git(
        fx.clone, "commit", "-q", "--allow-empty", "-m", "control"
    )  # the control: a plain git command in the clone does fire them
    assert mark.exists()


def test_s19_the_tmux_socket_the_job_folders_and_slurm_are_out_of_reach(
    agents, tmp_path
):
    """S19: from an agent container, the lab's tmux socket and the job folders cannot be reached, and Slurm cannot be asked.

    A real tmux server runs on a socket in a 0700 folder, and a job folder and a trial folder hold
    marks. The container cannot connect to the tmux socket, finds none of the folders, has no
    Slurm client and no munge socket, and no Slurm variable in its environment.
    """
    sockets = socket_folder()
    tmux = sockets / "tmux.sock"
    jobs = [tmp_path / "jobs" / "e1", tmp_path / "trials" / "T-000001"]
    for folder in jobs:
        folder.mkdir(parents=True)
        (folder / "wrapper.sh").write_text("#!/bin/sh\n")
    subprocess.run(
        ["tmux", "-S", str(tmux), "new-session", "-d", "-s", "walls", "sleep 120"],
        check=True,
    )
    try:
        seen = agents.python(STUDENT, REACH, cfg={"host_sockets": [str(tmux), "/run/munge/munge.socket.2"], "folders": [str(f) for f in jobs]})  # fmt: skip
    finally:
        subprocess.run(
            ["tmux", "-S", str(tmux), "kill-server"], capture_output=True, check=False
        )
        shutil.rmtree(sockets, ignore_errors=True)
    assert set(seen["host_paths"].values()) == {"FileNotFoundError"}
    assert seen["folders"] == [] and seen["programs"] == [] and seen["slurm_env"] == []
    assert seen["login_refused"] == 403  # a wrong login is refused
