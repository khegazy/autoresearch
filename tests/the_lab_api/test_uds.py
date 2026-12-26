"""SP-uds: the patched the_lab.api server runs on a Unix socket and opens no TCP or UDP socket.

The server has no socket option of its own (``the-lab serve`` takes a host and a port,
the_lab/cli.py:1893-1896 at 3641d23), so it is started the way ``the-lab serve``
starts it, ``uvicorn the_lab.app:app`` (cli.py:2135), with ``--uds`` instead of
a port. It takes its settings from the environment (private_app.py:38-44, :64).

The same server also takes the one DELETE that ``Sessions.deregister`` sends (D-192): with
``keep_worktree=false&keep_branch=false`` it removes the agent's worktree and ``agent_init_<id>`` branch and nothing else
(routes/agents.py:456-488, agents.py:526-558 at 3641d23).

The check for network sockets reads ``/proc/<pid>/net/{tcp,tcp6,udp,udp6}``, which
lists every socket of the network namespace, and keeps the rows whose inode is one of
the process's own file descriptors.
"""

from __future__ import annotations

import base64
import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

# Not importing the_lab.app: that module opens the repository named by THE_LAB_REPO
# (or the current directory) at import time. Only the server process below does.
slurm = pytest.importorskip("the_lab.executors.slurm")
pytest.importorskip("uvicorn")

pytestmark = [
    pytest.mark.the_lab_api,
    pytest.mark.skipif(
        not hasattr(slurm, "SubmissionUnconfirmed"),
        reason="the_lab is not the patched copy (scripts/install_the_lab_api.sh)",
    ),
]

USER, PASSWORD = "admin", "spike-password"


def inet_sockets(pid: int) -> list[tuple[str, str]]:
    """(table, local address) of every TCP or UDP socket that process ``pid`` holds open."""
    own = set()
    for fd in os.listdir(f"/proc/{pid}/fd"):
        try:  # the server may close a descriptor between listdir and readlink
            target = os.readlink(f"/proc/{pid}/fd/{fd}")
        except FileNotFoundError:
            continue
        if target.startswith("socket:["):
            own.add(target[len("socket:[") : -1])
    found = []
    for table in ("tcp", "tcp6", "udp", "udp6"):
        for row in Path(f"/proc/{pid}/net/{table}").read_text().splitlines()[1:]:
            fields = row.split()
            if fields[9] in own:
                found.append((table, fields[1]))
    return found


class UnixConnection(http.client.HTTPConnection):
    """HTTP over a Unix socket."""

    def __init__(self, path: str) -> None:
        super().__init__("localhost")
        self.path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(30)
        self.sock.connect(self.path)


def call(
    method: str,
    path: str,
    uds: str,
    login: tuple[str, str] | None,
    body: dict | None = None,
) -> tuple[int, dict | list | None]:
    """Status code and JSON answer (None if it is not JSON) of an HTTP request over the socket, with an optional Basic login."""
    headers = {"Content-Type": "application/json"} if body is not None else {}
    if login:
        headers["Authorization"] = (
            "Basic " + base64.b64encode(":".join(login).encode()).decode()
        )
    connection = UnixConnection(uds)
    try:
        connection.request(
            method, path, json.dumps(body) if body is not None else None, headers
        )
        response = connection.getresponse()
        data = response.read()
        try:
            return response.status, json.loads(data)
        except ValueError:
            return response.status, None
    finally:
        connection.close()


def get(path: str, uds: str, login: tuple[str, str] | None) -> int:
    """Status code of ``GET path`` over the socket, with an optional Basic login."""
    return call("GET", path, uds, login)[0]


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    """Start uvicorn on a socket in a private directory; stop it by its own pid."""
    repo = tmp_path_factory.mktemp("repo")
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@localhost"]
    subprocess.run([*git, "init", "-q", "-b", "main"], check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "init"], check=True)
    # AF_UNIX paths are limited to about 107 bytes, so the socket directory is short.
    # mkdtemp makes it mode 0700: uvicorn sets the socket itself to 0666, so this
    # directory is what keeps other users out.
    socket_dir = Path(tempfile.mkdtemp(prefix="lab"))
    uds = str(socket_dir / "lab.sock")
    state = tmp_path_factory.mktemp("state")
    env = {
        **os.environ,
        "THE_LAB_REPO": str(repo),
        "THE_LAB_STATE_DIR": str(state),
        "THE_LAB_USER": USER,
        "THE_LAB_PASSWORD": PASSWORD,
        "HOME": str(tmp_path_factory.mktemp("home")),
    }
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "the_lab.app:app",
            "--uds",
            uds,
            "--log-level",
            "warning",
        ],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            if process.poll() is not None:
                pytest.fail(f"server exited early: {process.stdout.read()}")
            if os.path.exists(uds):
                try:
                    get("/api/v1/queue", uds, (USER, PASSWORD))
                    break
                except OSError:
                    pass
            time.sleep(0.3)
        else:
            pytest.fail("server did not answer within 90 s")
        yield process, uds, repo
    finally:
        process.terminate()
        try:
            process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            process.kill()
        process.stdout.close()
        shutil.rmtree(socket_dir, ignore_errors=True)


def test_admin_login_works_over_the_socket_and_a_wrong_one_does_not(server):
    _, uds, _ = server
    assert get("/api/v1/queue", uds, (USER, PASSWORD)) == 200
    assert get("/api/v1/queue", uds, None) == 401
    assert get("/api/v1/queue", uds, (USER, "wrong")) == 401


def test_server_holds_no_tcp_or_udp_socket(server):
    process, uds, _ = server
    get("/api/v1/queue", uds, (USER, PASSWORD))  # after it has served a request
    assert inet_sockets(process.pid) == []


def test_delete_without_keeps_removes_the_agents_worktree_and_branch_and_nothing_else(
    server,
):
    """D-192: the DELETE of ``Sessions.deregister``; a second one is 404, and a resume brings the worktree back."""
    _, uds, repo = server
    login = (USER, PASSWORD)

    def git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["git", "-C", str(repo), *args], capture_output=True, text=True, check=check
        )

    status, agent = call("POST", "/api/v1/agents/register", uds, login, {"role": "x"})
    assert status == 200
    api_id = agent["agent_id"]
    worktree, ref = repo / ".the_lab" / "agents" / api_id, f"refs/heads/agent_init_{api_id}"  # fmt: skip
    assert worktree.is_dir() and git("rev-parse", "--verify", ref).returncode == 0
    main = git("rev-parse", "main").stdout

    query = f"/api/v1/agents/{api_id}?keep_worktree=false&keep_branch=false"
    assert call("DELETE", query, uds, login)[0] == 200
    assert not worktree.exists()
    assert git("rev-parse", "--verify", "-q", ref, check=False).returncode != 0
    assert git("rev-parse", "main").stdout == main
    assert git("symbolic-ref", "HEAD").stdout.strip() == "refs/heads/main"
    assert git("status", "--porcelain").stdout == ""
    assert (
        git("worktree", "list", "--porcelain").stdout.count("worktree ") == 1
    )  # only the main one
    assert call("DELETE", query, uds, login)[0] == 404

    status, back = call("POST", "/api/v1/agents/register", uds, login, {"resume_agent_id": api_id})  # fmt: skip
    assert status == 200 and back["worktree_recreated"] and worktree.is_dir()


def test_the_check_sees_a_tcp_listener(tmp_path):
    """Control: the same check finds a process that does listen on TCP."""
    code = (
        "import socket,time; s=socket.socket(); s.bind(('127.0.0.1',0)); s.listen();"
        "print('up',flush=True); time.sleep(60)"
    )
    process = subprocess.Popen(
        [sys.executable, "-c", code], stdout=subprocess.PIPE, text=True
    )
    try:
        process.stdout.readline()
        assert [table for table, _ in inet_sockets(process.pid)] == ["tcp"]
    finally:
        process.kill()
        process.wait()
        process.stdout.close()
