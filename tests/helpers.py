"""Code shared by the session, lab manager and site tests: the lab builder and its constants, waits, ``serve`` as a process, records.

Test modules import these from here, never from ``conftest``: with two ``conftest.py`` files in
the tree (this folder's and ``scorer/``'s), pytest imports both under the module name
``conftest``, so ``from conftest import ...`` reaches whichever was loaded last.
"""

from __future__ import annotations

import contextlib
import ctypes
import gc
import importlib.util
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from os import (
    scandir,  # bound at import, before a test can monkeypatch os.scandir (``processes_under`` runs at teardown; as for Popen below, #79)
)
from pathlib import Path
from subprocess import (
    Popen,  # bound at import, before a test can monkeypatch subprocess.Popen (reap_orphan_zombies)
)

import httpx
import pytest
import yaml
from autoresearch import rread
from autoresearch.agent import REHEARSAL_TOKEN, write_managed_settings
from autoresearch.lab_manager import lock_status, process_start, start_server
from autoresearch.lab_tools import Refusal
from autoresearch.sessions import (
    MIRROR_MOUNT,
    START_ATTEMPTS,
    START_POLL_S,
    TRANSIENT_START_FAILURE,
    AgentsConfig,
    LabManagerConfig,
    ModelEffort,
    Sessions,
    container_state,
    pane_dead,
    remove_container,
)
from autoresearch.submission import CancelTrial, SubmitTrial, write_lab_files

HERE = Path(__file__).parent
THE_LAB_PYTHON = (
    Path(os.environ.get("AUTORESEARCH_SCRATCH", "/nonexistent"))
    / "venvs"
    / "the_lab"
    / "bin"
    / "python"
)  # the pinned, patched the_lab.api's interpreter
REAL_CHILD = list(
    rread.CHILD
)  # the lab's own child; ``conftest.py`` replaces ``rread.CHILD`` for each test


def write_fake(folder: Path, name: str, source: str) -> None:
    """Write ``tests/fakes/<source>.py`` as the program ``folder/name``, with the test interpreter's shebang.

    ``process_alive.py`` goes into ``folder`` too, where the program (whose own folder is first on ``sys.path``) imports it from.
    """
    shutil.copy(FAKES / "process_alive.py", folder)
    program = folder / name
    program.write_text(f"#!{sys.executable}\n" + (FAKES / f"{source}.py").read_text())
    program.chmod(0o755)


def wait_for(condition, what, timeout=30.0, poll=0.05):
    """Poll ``condition()`` every ``poll`` seconds until it is truthy; fail with ``what`` (and the output of ``serve``) after ``timeout`` seconds."""
    deadline = time.monotonic() + timeout
    while not (found := condition()):
        if time.monotonic() > deadline:
            output = "\n".join(
                f.read_text()[-1500:]
                for f in Path(tempfile.gettempdir()).glob(
                    "ar-t*/*/fake_tmux/*serve.out"
                )
            )
            pytest.fail(f"timed out waiting for {what}\n{output}")
        time.sleep(poll)
    return found


def remove_failed(command: list[str], env: dict[str, str] | None) -> None:
    """Remove the container that a failed ``podman-hpc run`` ``command`` may have left under its ``--name`` (the name would refuse the retry)."""
    if "--name" in command:
        remove_container(
            command[command.index("--name") + 1],
            command[0],
            env or os.environ,
            check=False,
        )


def run_container(command: list[str], **kwargs) -> subprocess.CompletedProcess:
    """Run the ``podman-hpc run`` ``command`` to its end; return the finished process (text, output captured).

    On a busy login node podman's network helper (pasta) sometimes fails to start a container with
    ``TRANSIENT_START_FAILURE`` (status 126; once in about thirty starts, docs/sites/perlmutter.qmd Section 7 item 8). In a
    terminal (``--tty``) the text is in stdout, otherwise in stderr. Such a start is repeated, up to
    ``START_ATTEMPTS`` in all, after the failed container is removed, as ``Sessions._launch`` does; any other failure is
    returned as it is. ``check=True`` fails the test, with the output, if the command still fails.
    """
    check = kwargs.pop("check", False)
    for _ in range(START_ATTEMPTS):
        result = subprocess.run(command, capture_output=True, text=True, **kwargs)
        if (
            result.returncode == 0
            or TRANSIENT_START_FAILURE not in result.stdout + result.stderr
        ):
            break
        remove_failed(command, kwargs.get("env"))
    if check and result.returncode:
        pytest.fail(
            f"{command[:3]} ended with status {result.returncode}: {(result.stdout + result.stderr)[-500:]!r}"
        )
    return result


def start_container(
    command: list[str], env: dict[str, str], name: str
) -> subprocess.Popen:
    """Start the long-running container ``name`` with ``command``; return its client once podman lists it as running.

    The client's output (stdout and stderr together) is its ``stdout`` pipe. A start that fails with
    ``TRANSIENT_START_FAILURE`` is repeated as in :func:`run_container`; the container must not end by itself while it
    is waited for. On any exception the client is killed and the container removed before it is raised again.
    """
    for attempt in range(1, START_ATTEMPTS + 1):
        client = subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)  # fmt: skip
        try:
            wait_for(
                lambda c=client: c.poll() is not None or container_state(name, command[0], env) == "running",
                f"container {name} to run", 120, START_POLL_S,
            )  # fmt: skip
            if client.poll() is None:
                return client
            text = client.stdout.read()
        except BaseException:
            client.kill()
            client.wait()
            client.stdout.close()
            remove_container(name, command[0], env, check=False)
            raise
        client.stdout.close()
        remove_failed(command, env)
        if TRANSIENT_START_FAILURE not in text or attempt == START_ATTEMPTS:
            pytest.fail(
                f"container {name} did not start (attempt {attempt}): {text[-500:]!r}"
            )


def serving(path: Path) -> bool:
    """Whether something listens on the Unix socket ``path`` (the file exists from ``bind`` on, a moment before ``listen``)."""
    with socket.socket(socket.AF_UNIX) as probe:
        try:
            probe.connect(str(path))
        except OSError:
            return False
    return True


def gone(pid: int) -> bool:
    """Whether process ``pid`` has ended (a zombie counts as ended), as the lab manager judges it."""
    return process_start(pid) is None


def processes_under(folder: Path) -> list[tuple[int, str]]:
    """``(pid, command line)`` of every live process of this user, but this one, that has a path in ``folder`` as a command line word (or after the ``=`` of one) or runs in a folder below it.

    This is how a test's helpers are found, wherever they were started from: a fake program (its
    command line holds the test's ``bin``), ``tests/serve_driver.py`` (it holds the private repository), and
    an agent's command (it runs in the agent's clone). A zombie has neither and does not count. Only this user's
    processes are looked at (the owner of ``/proc/<pid>``): on a shared login node the others are thousands, and reading
    their command lines took 2 s per call.
    """
    key, found = (
        os.fsencode(folder) + b"/",
        [],
    )  # the slash: ``popen-gw1`` is not ``popen-gw13``
    with scandir("/proc") as entries:
        pids = [e for e in entries if e.name.isdigit() and int(e.name) != os.getpid()]
    for entry in pids:
        try:
            if (
                entry.stat().st_uid != os.getuid()
            ):  # before anything is read: never another user's process
                continue
            words = (Path(entry.path) / "cmdline").read_bytes().split(b"\0")
            cwd = os.fsencode(os.readlink(Path(entry.path) / "cwd"))
        except OSError:  # it has just ended
            continue
        if any(w.startswith(key) or w.partition(b"=")[2].startswith(key) for w in words) or (cwd + b"/").startswith(key):  # fmt: skip
            found.append((int(entry.name), b" ".join(words).decode(errors="replace")))
    return found


LINUX = (
    sys.platform == "linux"
)  # ``child_subreaper`` and ``descendants`` need Linux (``prctl``, ``/proc``)


def child_subreaper(on: bool) -> None:
    """Make this process a child subreaper or not (``prctl(PR_SET_CHILD_SUBREAPER)``, ``man 2 prctl``): an orphaned descendant is then adopted by it, not by process 1.

    ``conftest.no_process_outlives_the_tests`` turns it on for the whole run; a test that needs an orphan to go to process 1 turns it off and back on.
    """
    if ctypes.CDLL(None, use_errno=True).prctl(
        36, int(on), 0, 0, 0
    ):  # 36: PR_SET_CHILD_SUBREAPER, linux/prctl.h
        raise OSError(ctypes.get_errno(), "prctl(PR_SET_CHILD_SUBREAPER) failed")


def reap_orphan_zombies() -> int:
    """Reap the zombies among this process's children that no live ``subprocess.Popen`` owns; return how many were reaped.

    A test worker is a child subreaper (``conftest.no_process_outlives_the_tests``), so an orphan that a test's program left
    behind (a fake's ``git``, ``podman-hpc`` or ``serve`` child) is adopted by it and, once ended, stays a zombie until reaped
    (``man 2 prctl``, ``PR_SET_CHILD_SUBREAPER``). Left until the worker ended, they reached thousands in a full run on a
    shared login node (25 Dec 2026). A child that a live ``Popen`` still owns is left to it, which reaps it and reads its exit
    status; a ``Popen`` collected later finds its child gone and records it as ended (``subprocess`` handles ``ChildProcessError``).
    Nothing is reaped while a ``Popen`` of another thread is between its fork and learning its child's pid (``pid`` still ``None``):
    that child has no owner yet, and reaping it would make a failed command read as exit status 0; the next call reaps.

    Only this process's own children are looked at, from ``/proc/self/task/<tid>/children`` (Linux 3.5 on, ``man 5 proc``; an
    adopted orphan is some thread's child; the file may miss a child that changes at that instant, which the next call finds).
    Where the kernel has no such file every process is looked at, which on a login node with thousands of processes took
    0.4 s a call, after every test.
    """
    me, zombies = str(os.getpid()), set()
    listed, children = False, set()
    for thread in (
        os.listdir("/proc/self/task") if LINUX else ()
    ):  # listdir, not a glob: a test may still have os.scandir patched at teardown
        with contextlib.suppress(
            OSError
        ):  # the thread ended, or the kernel has no such file
            children |= set(
                Path("/proc/self/task", thread, "children").read_text().split()
            )
            listed = True
    for entry in (Path("/proc", pid) for pid in children) if listed else Path("/proc").glob("[0-9]*"):  # fmt: skip
        try:
            state, parent = (entry / "stat").read_text().rsplit(")", 1)[1].split()[:2]
        except OSError:  # it ended, or is another user's
            continue
        if state == "Z" and parent == me:
            zombies.add(int(entry.name))
    if not zombies:
        return 0
    owned = {getattr(p, "pid", None) for p in gc.get_objects() if issubclass(type(p), Popen) and getattr(p, "returncode", None) is None}  # type(), not isinstance: isinstance reads __class__, which some modules (torch) answer with a warning; the imported Popen, because a test may still have subprocess.Popen patched at teardown  # fmt: skip
    if (
        None in owned
    ):  # a child whose Popen does not know its pid yet: see the docstring
        return 0
    reaped = 0
    for pid in zombies - owned:
        with contextlib.suppress(ChildProcessError):
            reaped += os.waitpid(pid, os.WNOHANG)[0] == pid
    return reaped


@contextlib.contextmanager
def orphans_go_to_init():
    """Within the block, an orphan of this process is adopted by process 1, not by this worker (``child_subreaper`` off): for a test of the lab's search for orphans whose parent is 1."""
    child_subreaper(False)
    try:
        yield
    finally:
        child_subreaper(True)


def descendants() -> dict[int, tuple[str, str]]:
    """``{pid: (state, command line)}`` of every process that descends from this one, read from ``/proc/<pid>/stat`` (Linux).

    Once this process is a child subreaper (``conftest.py``), an orphaned descendant, however far it was
    started and whatever its command line names, is adopted by it and so is found here. ``state`` is the
    letter of ``/proc/<pid>/stat`` (``Z``: a zombie, which has ended and has no command line).
    """
    children: dict[int, list[int]] = {}
    seen: dict[int, tuple[str, str]] = {}
    for entry in Path("/proc").glob("[0-9]*"):
        try:  # a process that has just ended, or another user's (its stat is readable, its command line may not be)
            state, parent = (entry / "stat").read_text().rsplit(")", 1)[1].split()[:2]
            line = (
                (entry / "cmdline")
                .read_bytes()
                .replace(b"\0", b" ")
                .decode(errors="replace")
            )
        except OSError:
            continue
        children.setdefault(int(parent), []).append(int(entry.name))
        seen[int(entry.name)] = (state, line.strip())
    found, todo = {}, [os.getpid()]
    while todo:
        for pid in children.get(todo.pop(), []):
            found[pid] = seen[pid]
            todo.append(pid)
    return found


def run_hook(url, stdin, name="session_start", user="postdoc", timeout=30, **env):
    """Run the lab's hook script ``name`` (one of the links in ``hooks/``) with ``stdin`` against the lab at ``url``; return the finished process (text output)."""
    environment = {"THE_LAB_API_URL": url, "THE_LAB_USER": user, "THE_LAB_PASSWORD": "pw", "PATH": "/usr/bin:/bin", **env}  # fmt: skip
    return subprocess.run([sys.executable, "-I", str(HERE.parent / "hooks" / name)], input=stdin, capture_output=True, text=True, env=environment, timeout=timeout)  # fmt: skip


def make_lab(lab, *agent_ids):
    """Create agents (never started) in a lab whose configuration is on disk, as the owner's tools would."""
    lab.write_config()
    sessions = lab.sessions()
    for agent_id in agent_ids:
        sessions.create(agent_id)
    lab.sync_registry()


def run_serve(lab, kill_after: int = 0) -> subprocess.Popen:
    """``serve`` in its own process, killed (SIGKILL) after step ``kill_after`` (0: never); its errors go to ``lab.root/driver.err``."""
    with (lab.root / "driver.err").open("wb") as errors:
        return subprocess.Popen(
            [sys.executable, str(HERE / "serve_driver.py"), str(lab.private), str(lab.sockets), str(kill_after)],
            stdout=subprocess.DEVNULL, stderr=errors, start_new_session=True,
        )  # fmt: skip


def records(lab) -> dict:
    return {
        p.parent.name: json.loads(p.read_text())
        for p in sorted((lab.state / "agents").glob("*/resume.json"))
    }


def serve_pid(lab) -> int:
    return lock_status(lab.state)[1]["pid"]


def kill_serve(lab) -> int:
    """SIGKILL the running ``serve`` and wait until it has ended and tmux shows its pane dead; return its pid.

    tmux marks the pane dead a moment after the process ends (the fake's wrapper reaps it first); a ``start`` before that sees a
    live serve's session and fails with ``LockHeld`` (duplicate session; CI, Python 3.12 and 3.13). Each wait takes
    milliseconds normally (``wait_for``'s 30 s is its default); a pane that is never marked dead would never end.
    """
    pid = serve_pid(lab)
    os.kill(pid, signal.SIGKILL)
    wait_for(lambda: gone(pid), "serve to die")
    wait_for(lambda: pane_dead(lab.sockets, "test-lab--serve") is not False, "tmux to see serve dead")  # fmt: skip  # None: the session is gone too
    return pid


def stop_serve(lab) -> None:
    """SIGTERM the running ``serve`` and wait for its clean exit (lock released)."""
    pid = serve_pid(lab)
    os.kill(pid, signal.SIGTERM)
    wait_for(
        lambda: gone(pid) and not (lab.state / "serve.lock").exists(), "serve to stop"
    )


def running_ok(lab, *agent_ids) -> None:
    """Each agent has a ``running`` record, one container and one tmux session, and is registered."""
    wait_for(lambda: all(records(lab).get(a, {}).get("state") == "running" for a in agent_ids), "records running")  # fmt: skip
    wait_for(lambda: sorted(lab.containers()) == sorted(f"test-lab--{a}" for a in agent_ids), "containers")  # fmt: skip
    registered = json.loads(
        (lab.scratch / "servers" / "thelab" / "registry.json").read_text()
    )
    for agent_id in agent_ids:
        assert records(lab)[agent_id]["lab_api_agent_id"] in registered


FAKES = Path(__file__).parent / "fakes"
ROLES = ("postdoc", "student", "skeptic", "reviewer", "investigator")
DUMMY_TOKEN = "sk-ant-oat01-DUMMY-token-for-the-session-tests"  # noqa: S105
ADMIN = ("admin", "admin-password-for-tests")
NETWORK = "--network=pasta:--map-guest-addr,none"
GIT_IDENTITY = {
    "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.org",
}  # fmt: skip


def _load_fake_server():
    spec = importlib.util.spec_from_file_location(
        "fake_the_lab", FAKES / "the_lab_python.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@dataclass
class Lab:
    """One lab instance in a temporary folder, with its fakes."""

    root: Path
    bin: Path
    sockets: Path
    holder: (
        Path  # parent of ``sockets``; ``autoresearch start`` makes its own folder here
    )
    registry: dict = field(default_factory=dict)
    requests: list = field(default_factory=list)
    max_agents: int = 64  # the in-process fake's cap on registered agents (the real server's ``THE_LAB_MAX_AGENTS``); change it in a test
    image: str = "localhost/autoresearch-agent:test"
    podman_scratch: Path | None = None  # the real podman folder in site tests

    @property
    def private(self) -> Path:
        return self.root / "pa" / "private" / "test-lab"

    @property
    def state(self) -> Path:
        return self.private / "state"

    @property
    def scratch(self) -> Path:
        return self.root / "sa" / "labs" / "test-lab"

    @property
    def podman(self) -> Path:
        return self.podman_scratch or self.root / "sa" / "podman"

    @property
    def token_file(self) -> Path:
        return self.private.parent / "secrets" / "claude_token"

    def processes(self) -> list[int]:
        """Pids of every process of this test's fakes (the fake the_lab.api servers, panes, containers, ``serve``, an agent's command)."""
        return [pid for pid, _ in processes_under(self.root)]

    def sync_registry(self) -> None:
        """Copy the registrations of ``sessions()`` (in-process fake) to the fake server's file, as the real one would keep them."""
        folder = self.scratch / "servers" / "thelab"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "registry.json").write_text(json.dumps(self.registry))

    def containers(self) -> list[str]:
        """Names of the containers the fake podman-hpc is running."""
        folder = self.podman / "fake_podman" / "containers"
        names = []
        for file in sorted(folder.glob("*.json")) if folder.exists() else []:
            with contextlib.suppress(
                FileNotFoundError
            ):  # a container that ended (``--rm``) since the listing
                if not gone(json.loads(file.read_text())["pid"]):
                    names.append(file.stem)
        return names

    def container(self, name: str) -> dict:
        return json.loads(
            (self.podman / "fake_podman" / "containers" / f"{name}.json").read_text()
        )

    def podman_calls(self) -> list[dict]:
        log = self.podman / "fake_podman" / "calls.jsonl"
        return (
            [json.loads(line) for line in log.read_text().splitlines()]
            if log.exists()
            else []
        )

    def tmux_sessions(self) -> list[str]:
        folder = self.sockets / "fake_tmux"
        return sorted(f.stem for f in folder.glob("*.json")) if folder.exists() else []

    def control(self, name: str, text: str) -> None:
        """Write a control file of the fake podman-hpc (``fail_next``, ``fail_always``)."""
        (self.podman / "fake_podman" / name).write_text(text)

    def sessions(
        self, agent_command: list[str] | None = None, **overrides: object
    ) -> Sessions:
        """A ``Sessions`` for this lab; the_lab.api is the in-process fake (``registry``, ``requests``).

        ``agent_command`` replaces ``claude`` (``lab_manager.agent_command``); the token file then holds the
        placeholder, the only token a scripted command may receive (``agent.read_claude_token``).
        """
        if agent_command is not None:
            assert "config" not in overrides, "give agent_command or config, not both"
            self.token_file.write_text(REHEARSAL_TOKEN + "\n")
        server = _load_fake_server()

        def handler(request: httpx.Request) -> httpx.Response:
            body = (
                json.loads(request.content)
                if request.content
                else dict(request.url.params)
            )  # a request without a body shows its query
            self.requests.append((request.method, request.url.path, body))
            status, result = server.route(
                self.registry, request.method, request.url.path, body, self.max_agents
            )
            return httpx.Response(status, json=result)

        mounts = {"/opt/lab/hooks": self.root / "hooks", "/lab/notebook": self.root / "notebook",
                  "/lab/library": self.root / "library", MIRROR_MOUNT: self.scratch / "mirror.git"}  # fmt: skip
        arguments: dict = dict(
            lab="test-lab", state=self.state, root=self.scratch, sockets=self.sockets, podman_scratch=self.podman,
            agents=AgentsConfig(
                image=self.image,
                profiles={"testing": {role: ModelEffort(model="claude-haiku-5-5", effort="low") for role in ROLES}},
            ),
            config=LabManagerConfig(stop_grace_minutes=0.02, admission_min_free_gib=0, agent_command=agent_command),
            agent_flags=[NETWORK], claude_token=self.token_file, role_dir=self.root / "roles", mounts=mounts,
            api=httpx.Client(transport=httpx.MockTransport(handler), base_url="http://thelab"),
        )  # fmt: skip
        return Sessions(**(arguments | overrides))

    def write_config(self, backup: dict | None = None, **lab_manager: object) -> None:
        """Write ``lab.yaml`` (with a ``backup`` section if given), the site file, the admin login (and the folders they name) for ``autoresearch start``."""
        site = self.root / "pa" / "private" / "sites" / "test.yaml"
        site.parent.mkdir(exist_ok=True)
        site.write_text(
            yaml.safe_dump(
                {
                    "containers": {
                        "podman_scratch": str(self.podman),
                        "agent_flags": [NETWORK],
                    }
                }
            )
        )
        (self.private / "lab.yaml").write_text(yaml.safe_dump({
            "lab": {"instance": "test-lab", "site": "test"},
            "paths": {"site_file": str(site), "scratch": str(self.scratch), "notebook": str(self.root / "notebook"),
                      "library": str(self.root / "library"), "the_lab_python": str(self.bin / "the_lab_python"),
                      "backup_dir": str(self.private / "backups"),
                      "role_dir": str(self.root / "roles"), "hooks_dir": str(self.root / "hooks")},
            "agents": {"image": "localhost/autoresearch-agent:test", "profiles": {"testing": {
                role: {"model": "claude-haiku-5-5", "effort": "low"} for role in ROLES}}},
            "lab_manager": {"stop_grace_minutes": 0.02, "admission_min_free_gib": 0, **lab_manager},
            **({"backup": backup} if backup else {}),
        }))  # fmt: skip
        self.private.chmod(
            0o700
        )  # a real private repository is the owner's alone; the backup folder's parent must not be group-writable (this login node's umask is 007)
        secrets = self.private / "secrets"
        secrets.mkdir(mode=0o700, exist_ok=True)
        (secrets / "thelab_admin").write_text(f"{ADMIN[0]}:{ADMIN[1]}\n")
        (secrets / "thelab_admin").chmod(0o600)
        for name in ("project", "project-hidden"):
            (self.scratch / name / ".the_lab").mkdir(
                parents=True, exist_ok=True
            )  # the servers make it
        commit_config(self)


def commit_config(lab: Lab) -> None:
    """Make the private repository (with the ``.gitignore`` of spec Section 1.2, unless a test wrote its own) and the site file's repository, and commit what they hold: the state step 3 of ``serve`` wants. Call it again after a test edits a configuration file."""
    if not (lab.private / ".gitignore").exists():
        (lab.private / ".gitignore").write_text(
            "backups/\nstate/\nsecrets/\nlogin_node.txt\n"
        )
    for repo in (lab.private, lab.private.parent / "sites"):
        for args in (
            ["init", "-q", "-b", "main"],
            ["add", "-A"],
            ["commit", "-qm", "config", "--allow-empty"],
        ):
            subprocess.run(
                ["git", "-C", repo, *args],
                check=True,
                env={**os.environ, **GIT_IDENTITY},
            )


def pin_project(lab: Lab) -> str:
    """Make ``<scratch>/project`` a git repository with one commit and write that commit as ``project.working_evaluator.commit`` in ``lab.yaml``; return it.

    ``serve`` refuses a lab whose clone lacks the commit it scores with (:func:`~autoresearch.lab_manager.check_scoring_commits`), so a test that serves a lab
    with ``SUBMISSION_LAB``'s settings (which pin a made-up commit) calls this after it writes them and before :func:`commit_config`.
    """
    repo, env = lab.scratch / "project", {**os.environ, **GIT_IDENTITY}
    for args in (
        ["init", "-q", "-b", "main"],
        ["commit", "-q", "--allow-empty", "-m", "base"],
    ):
        subprocess.run(["git", "-C", repo, *args], check=True, env=env)
    commit = subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"], check=True, capture_output=True, text=True, env=env).stdout.strip()  # fmt: skip
    config = yaml.safe_load((lab.private / "lab.yaml").read_text())
    config["project"]["working_evaluator"]["commit"] = commit
    (lab.private / "lab.yaml").write_text(yaml.safe_dump(config))
    return commit


def build_lab(tmp_path: Path, bin: Path) -> Lab:
    """Make a lab instance's folders in ``tmp_path`` (private repository, state, scratch, mirror, roles, token file)."""
    # A short path (system temporary folder): a Unix socket path holds at most 107 bytes.
    holder = Path(tempfile.mkdtemp(prefix="ar-t"))
    sockets = holder / "main"
    sockets.mkdir(mode=0o700)
    built = Lab(tmp_path, bin, sockets, holder)
    for folder in (built.state, built.scratch, built.podman, built.token_file.parent, tmp_path / "hooks",
                   tmp_path / "notebook", tmp_path / "library", tmp_path / "roles", built.podman / "fake_podman"):  # fmt: skip
        folder.mkdir(parents=True, exist_ok=True)
        folder.chmod(0o700)
    for role in ROLES:
        (tmp_path / "roles" / f"{role}.md").write_text(f"role {role}\n")
    write_managed_settings(
        built.scratch / "claude-code"
    )  # serve rewrites it at every start
    built.token_file.write_text(DUMMY_TOKEN + "\n")
    built.token_file.chmod(0o600)
    source = tmp_path / "source"
    source.mkdir()
    env = {**os.environ, **GIT_IDENTITY}
    for args in (
        ["init", "-q", "-b", "main"],
        ["commit", "-q", "--allow-empty", "-m", "initial"],
    ):
        subprocess.run(["git", "-C", source, *args], check=True, env=env)
    # ``--config``: the repository's own setting; a local push starts ``git receive-pack`` with the ``-c`` and environment settings cleared (git's ``local_repo_env``, connect.c)
    subprocess.run(
        [
            "git",
            "clone",
            "-q",
            "--config",
            "maintenance.auto=false",
            "--bare",
            source,
            built.scratch / "mirror.git",
        ],
        check=True,
        env=env,
    )
    return built


def run_record(**changes: object) -> dict:
    """The fields of a run record that ``scoring.create_run`` takes from its caller, with valid defaults."""
    return {
        "batch": "B-000001", "lab": "test-lab", "site": "test", "problem": None, "approach": None, "student": None,
        "commit": "a" * 40, "branch": "main", "pending_capabilities": [],
        "evaluator": {"working_commit": "a" * 40, "private_commit": None, "case_set": "sel-v1"},
        "config_commits": {"lab_yaml": "b" * 40, "site_file": "c" * 40}, "data_sha256": {},
        "reserved_node_hours": 0.0625, "review_required": False, "retry_of": None, **changes,
    }  # fmt: skip


# --- the submission tests (WP9b) ----------------------------------------------------------

SUBMISSION_LAB = {
    "lab": {"instance": "test-lab", "site": "test", "phase": 1},
    "templates": {"poisson": {
        "entry": ["/opt/py/bin/python", "-m", "train"], "image": "localhost/trial@sha256:" + "d" * 64,
        "overridable": ["model.*", "optim.lr"], "seed_key": "seed", "steps_key": "trainer.steps", "max_steps": 20000,
        "seconds_per_step": 0.9, "walltime_margin": 0.5, "outputs": {"format": "npy", "files": ["u.npy"], "max_bytes": 1 << 20},
    }},
    "budget": {
        "approval": {"per_trial": 0.5, "per_batch": 2, "per_student": 8},
        "problem": {"default": {"node_hours": 10, "trials": 2000, "days": 7}, "ceiling": {"node_hours": 20, "trials": 4000, "days": 14}},
        "project": {"test": 100}, "lab_checks": 2, "review": 2,
    },
    "students": {"max_jobs": 2}, "jobs": {"total_max": 4}, "communication": {"max_open_requests": 3}, "packing": {"wait_minutes": 0},
    "acceptance": {"primary_score": {"name": "rel_l2"}, "delta": 0.05, "alpha": 0.05, "seeds": 4},
    "evaluation": {"noise_run": {"template": "poisson", "steps": 100}},  # required from phase 2 (spec Sec. 2.3); unused at phase 1
    "project": {"protected_files": ["evaluate.py"], "case_set": "sel-v1", "working_evaluator": {"path": "evaluate.py", "commit": "a" * 40}},
}  # fmt: skip
SUBMISSION_SITE = {
    "site": "test", "account": "acct", "constraint": "gpu", "gpus_per_node": 4, "node_memory_gib": 224,
    "qos": {"full_node": "regular", "short": {"name": "debug", "max_minutes": 30, "max_running": 2, "max_queued": 5}},
    "query_interval": 5, "job_python": sys.executable,
    "containers": {"podman_scratch": "/tmp/podman", "trial_flags": ["--network=none", "--gpu"]},
}  # fmt: skip
PROVENANCE = {
    "evaluator": {"working_commit": "a" * 40, "private_commit": "b" * 40, "case_set": "sel-v1"},
    "config_commits": {"lab_yaml": "c" * 40, "site_file": "c" * 40}, "data_sha256": {},
}  # fmt: skip


def make_agent(lab_id: str, role: str = "student"):
    """A proxy ``Agent`` with a valid token (64 hex digits) and the_lab.api id."""
    from autoresearch.proxy import Agent

    return Agent(lab_id, role, "a" * 64, "api-" + lab_id.replace("_", "-"))


class FakeLabApi:
    """The parts of the_lab.api that submission uses, in memory, behind ``httpx.MockTransport``.

    Experiments are created ``queued``; a test moves one with :meth:`set` as the patched
    executor would (``running`` with ``slurm_job_id``, ``completed`` with ``slurm_elapsed_s`` and
    ``slurm_nodes``, ``failed`` with an ``error``). ``fail_next`` makes the next create answer with
    that HTTP status (or raise a connection error for ``0``).
    """

    def __init__(self) -> None:
        self.experiments: dict[str, dict] = {}
        self.ideas: list[dict] = []
        self.resources: dict[str, dict] = {}
        self.cancelled: list[str] = []
        self.humans: list[
            dict
        ] = []  # the humans of the server, as ``GET /api/v1/humans`` lists them
        self.posts: list[
            tuple[str, str, dict]
        ] = []  # messages and threads the lab tools posted: (path, X-Agent-Id, body)
        self.boards: dict[str, dict] = {}  # thread id -> {version, entries}
        self.fail_next: int | None = None
        self.client = httpx.Client(
            transport=httpx.MockTransport(self._route), base_url="http://thelab"
        )

    def set(
        self,
        label: str,
        status: str | None = None,
        error: str | None = None,
        **meta: object,
    ) -> None:
        """Change an experiment's status, error and meta, as the executor would."""
        exp = self.experiments[label]
        exp["status"] = status or exp["status"]
        exp["error"] = error if error is not None else exp["error"]
        exp["meta"].update(meta)

    def _route(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}")
        path, method = request.url.path, request.method
        if method == "PUT" and path.startswith("/api/v1/resources/"):
            self.resources[path.rsplit("/", 1)[1]] = body
            return httpx.Response(200, json=body)
        if method == "GET" and path == "/api/v1/experiments":
            return httpx.Response(
                200,
                json={
                    "experiments": list(self.experiments.values()),
                    "count": len(self.experiments),
                },
            )
        if method == "GET" and path == "/api/v1/humans":
            return httpx.Response(200, json={"humans": self.humans})
        if method == "POST" and path in ("/api/v1/threads", "/api/v1/messages"):
            self.posts.append((path, request.headers["X-Agent-Id"], body))
            thread = 100 + sum(p == "/api/v1/threads" for p, *_ in self.posts)
            return httpx.Response(
                200,
                json={"thread": {"id": thread}}
                if path.endswith("threads")
                else {"id": len(self.posts)},
            )
        if (
            path.startswith("/api/v1/threads/") and path.endswith("/state")
        ):  # a thread's board (the_lab.api ``thread_state``): versioned, 409 on a stale write
            board = self.boards.setdefault(
                path.split("/")[4], {"version": 0, "entries": []}
            )
            if method == "GET":
                return httpx.Response(200, json=board)
            if body["expected_version"] != board["version"]:
                return httpx.Response(
                    409, json={"detail": {"message": "changed", "state": board}}
                )
            assert len(body["text"]) <= 1000, (
                "the_lab.api refuses a board entry over 1000 characters"
            )
            board["entries"].append(
                {
                    "id": f"e{board['version']}",
                    "status": "open",
                    **{k: v for k, v in body.items() if k != "expected_version"},
                }
            )
            board["version"] += 1
            return httpx.Response(200, json=board)
        if method == "POST" and path == "/api/v1/ideas/new":
            self.ideas.append(body)
            return httpx.Response(200, json={"id": len(self.ideas)})
        if method == "POST" and path.endswith("/experiments"):
            if self.fail_next is not None:
                status, self.fail_next = self.fail_next, None
                if status == 0:
                    raise httpx.ConnectError("refused")
                return httpx.Response(status, json={"detail": "refused"})
            label = f"e{len(self.experiments) + 1}"
            self.experiments[label] = {"label": label, "status": "queued", "error": None, "script": body["script_content"], "meta": body["meta"]}  # fmt: skip
            return httpx.Response(200, json={"label": label, "status": "queued"})
        label = path.split("/")[4] if path.count("/") >= 4 else ""
        if label not in self.experiments:
            return httpx.Response(404, json={"detail": "no such experiment"})
        if method == "POST" and path.endswith("/cancel"):
            self.cancelled.append(label)
            self.experiments[label]["status"] = "cancelled"
            return httpx.Response(
                200, json={"status": "cancelled"}
            )  # as the patched route answers
        return httpx.Response(200, json=self.experiments[label])


class Clock:
    """A clock a test controls (``Submission(clock=...)``): ``now()`` is ``frozen`` if set, else the real time, plus ``offset``.

    Set ``frozen`` to a ``datetime`` to test an exact boundary; ``advance`` moves the clock on.
    """

    def __init__(self, frozen: datetime | None = None) -> None:
        self.frozen, self.offset = frozen, timedelta()

    def now(self) -> datetime:
        return (self.frozen or datetime.now(UTC)) + self.offset

    def advance(self, **delta: float) -> None:
        self.offset += timedelta(**delta)


def make_submission(
    tmp_path: Path,
    *,
    fetch=None,
    agent_state=None,
    lab_changes=None,
    site_changes=None,
    approach=None,
    pool=None,
    problem=None,
    clients=None,
    clock=None,
    bundle=None,
    library=None,
):
    """Build a ``Submission`` over an in-memory the_lab.api and a notebook with problem ``P-001`` and approach ``A-001`` (agreed, by ``student1-g1``).

    Returns an object with ``sub`` (the ``Submission``), ``api`` and ``hidden_api`` (:class:`FakeLabApi`),
    ``agent`` (``student1-g1``), ``notebook``, ``private`` and ``root``; ``clock`` (a :class:`Clock`) and
    ``bundle`` (gate 3.2's function) are passed to the ``Submission`` if given; ``library`` is a function ``library(events) -> Library``. ``problem`` adds fields to ``P-001``. ``student1-g1`` is allocated 5
    node-hours and 50 trials. Fetch answers commit ``e`` x 40 unless ``fetch`` is given. ``clients`` (``{visible, hidden}`` httpx clients) replace the fakes, for the real server.
    """
    from types import SimpleNamespace

    from autoresearch.durable import JsonlLog
    from autoresearch.records import (
        Approach,
        Problem,
        append_decision,
        recover_notebook,
        write_record,
    )
    from autoresearch.submission import Settings, SiteSettings, Submission
    from autoresearch.trial import utc_now

    private, root, notebook = (
        tmp_path / "private",
        tmp_path / "scratch",
        tmp_path / "notebook",
    )
    for folder in (
        private / "state",
        root / "trials",
        root / "project",
        root / "project-hidden",
    ):
        folder.mkdir(parents=True, exist_ok=True)
    recover_notebook(notebook)
    base = {"originator": "professor", "created_at": utc_now()}
    write_record(notebook, Problem(**{"id": "P-001", "question": "q", "success_test": "s", "baseline": "b", "site": "test", "pool": pool, **base, **(problem or {})}))  # fmt: skip
    write_record(notebook, Approach(**{
        "id": "A-001", "originator": "student1-g1", "created_at": utc_now(), "problem": "P-001", "claim": "c",
        "first_decisive_test": "t", "kill_criterion": "k", "budget_request": {"node_hours_milli": 500, "trials": 4},
        "method_family": "pinn", "component_changed": "loss", "data_used": "none", "builds_on": [],
        "template": "poisson", "trial_steps": 100, "status": "agreed", "student": "student1-g1", "branch": "idea/1",
        **(approach or {}),
    }))  # fmt: skip
    events, decisions = (
        JsonlLog(private / "state" / "events.jsonl"),
        JsonlLog(notebook / "decisions.jsonl"),
    )
    append_decision(decisions, kind="budget_allocation", by="postdoc", target="student1-g1", value={"problem": "P-001", "node_hours_milli": 5000, "trials": 50})  # fmt: skip
    apis = {"visible": FakeLabApi(), "hidden": FakeLabApi()}
    states = agent_state or {}
    sub = Submission(
        lab=Settings.model_validate({**SUBMISSION_LAB, **(lab_changes or {})}),
        site=SiteSettings.model_validate({**SUBMISSION_SITE, **(site_changes or {})}),
        private=private, root=root, notebook=notebook, events=events, decisions=decisions,
        clients=clients or {k: v.client for k, v in apis.items()}, agent_state=lambda agent: states.get(agent, "running"),
        fetch=fetch or (lambda agent, approach, bundle: "e" * 40), provenance=PROVENANCE, bundle=bundle, library=library(events) if library else None,
        **({"clock": clock.now} if clock else {}),
    )  # fmt: skip
    return SimpleNamespace(
        sub=sub, api=apis["visible"], hidden_api=apis["hidden"], agent=make_agent("student1-g1"),
        notebook=notebook, private=private, root=root, events=events, decisions=decisions, agent_states=states,
        reopen=lambda: Submission(
            lab=sub.lab, site=sub.site, private=private, root=root, notebook=notebook, events=JsonlLog(events.path),
            decisions=decisions, clients=sub.clients, agent_state=sub.agent_state, fetch=sub.fetch, provenance=PROVENANCE,
            bundle=sub.bundle, clock=sub.clock, library=sub.library,
        ),
    )  # fmt: skip


# --- the Phase 1 tools (package 14) ----------------------------------------------------------

BIG_BUDGET = {
    "approval": {"per_trial": 5, "per_batch": 50, "per_student": 80},
    "problem": {"default": {"node_hours": 100, "trials": 2000, "days": 7}, "ceiling": {"node_hours": 200, "trials": 4000, "days": 14}, "full_evals": 10},
    "project": {"test": 1000}, "lab_checks": 2, "review": 2,
}  # fmt: skip
PROXY_AGENTS = {
    "student": make_agent("student1-g1"),
    "postdoc": make_agent("postdoc", "postdoc"),
    "skeptic": make_agent("skeptic-RP-001", "skeptic"),
    "reviewer": make_agent("reviewer-RV-001", "reviewer"),
    "investigator": make_agent("investigator-IV-001", "investigator"),
}


def make_phase1(tmp_path: Path, **kwargs):
    """A ``make_submission`` lab with the trial tools behind the real handler.

    Adds ``tools`` (:class:`autoresearch.trial_tools.TrialTools`), ``cases`` (the hidden case folder of
    the case set, with one case), ``refusals`` (what the handler told ``on_refusal``), and
    ``call(agent, tool, **arguments)`` / ``list(agent)``, which go through ``lab_tools.make_handler``
    exactly as the proxy does, returning the JSON body. ``parse`` builds a tool's input model and
    ``write_report`` writes a report record.
    """
    import asyncio
    from types import SimpleNamespace

    from autoresearch.flow_tools import FlowTools, Messenger
    from autoresearch.lab_tools import make_handler
    from autoresearch.lab_view import LabView
    from autoresearch.proxy import Proxy
    from autoresearch.proxy import Refusal as ProxyRefusal
    from autoresearch.records import Report, write_record
    from autoresearch.trial_tools import TrialTools

    lab = make_submission(tmp_path, **kwargs)
    lab.cases = lab.private / "hidden" / "sel-v1"
    (lab.cases / "case1").mkdir(parents=True)
    (lab.cases / "case1" / "input.txt").write_text("x\n")
    lab.cursors = {}  # the event cursor of each agent, as ``Sessions`` keeps it in the resume record
    lab.sessions = SimpleNamespace(
        folder_over={},  # agent -> the text of its folder mark (Sessions.folder_over)
        idle_since={},  # agent -> time of its last Stop-hook allow (Sessions.idle_since)
        winding_down={},  # agent -> the event of the wind-down that asked it (Sessions.winding_down)
        load=lambda: (
            {a: None for a in ("postdoc", "student1-g1", "student2-g1")},
            {},
        ),  # the registered agents (Sessions.load)
        read_record=lambda agent: SimpleNamespace(
            last_event_seq=lab.cursors.get(agent, 0)
        ),
        advance_events=lambda agent, seq: lab.cursors.__setitem__(
            agent, max(seq, lab.cursors.get(agent, 0))
        ),
    )
    lab.sub.folder_over = lambda agent: lab.sessions.folder_over.get(
        agent
    )  # as ``serve`` wires it
    lab.tools, lab.refusals = TrialTools(lab.sub), []
    lab.sub.reference = lab.tools.reference  # as ``serve`` wires it
    lab.view = LabView(lab.sub, lab.tools, lab.sessions)
    lab.posts, lab.writes, lab.write_limit = (
        lab.api.posts,
        {},
        30,
    )  # what the tools posted; the write counter and its limit

    def charge(agent):  # Proxy.charge_write
        if lab.writes.get(agent.lab_id, 0) >= lab.write_limit:
            raise ProxyRefusal("rate_limit", "at most 30 message writes per hour")
        lab.writes[agent.lab_id] = lab.writes.get(agent.lab_id, 0) + 1

    proxy = Proxy(  # only its text rules run here; it never connects
        [*PROXY_AGENTS.values(), make_agent("student2-g1")],
        upstream_socket=tmp_path / "no.sock",
        admin_login=("admin", "x"),
        request_log=tmp_path / "requests.jsonl",
        message_max_chars=lab.sub.lab.communication.message_max_chars,
    )
    messenger = Messenger(
        lab.api.client, lambda member: "api-" + member, proxy.text_rules, charge
    )
    lab.typed = []  # what the professor typed to the postdoc in the last 30 minutes (Sessions.professor_typed)
    lab.flow = FlowTools(lab.sub, lab.tools, lab.view, messenger, lambda: lab.typed)
    tools = [
        *lab.sub.tools(),
        *lab.tools.tools(),
        *lab.view.tools(),
        *lab.flow.tools(),
        *(lab.sub.library.tools() if lab.sub.library else []),
    ]
    by_name = {t.name: t for t in tools}
    lock = asyncio.Lock()
    hooks, posts = lab.view.routes(lock)
    handler = make_handler(
        tools,
        phase=lab.sub.lab.lab.phase,
        lock=lock,
        on_refusal=lambda *r: lab.refusals.append(r),
        hooks=hooks,
        posts=posts,
    )
    lab.handler = (
        handler  # what a real ``Proxy(lab_tools=...)`` serves at ``/lab/v1/*``
    )
    lab.route = lambda agent, method, path, body=None: asyncio.run(
        handler(agent, method, path, body)
    )

    def call(agent, tool, **arguments):
        status, body = asyncio.run(
            handler(agent, "POST", f"/lab/v1/tools/{tool}", arguments)
        )
        assert status == 200, body
        return body

    lab.call = call
    lab.list = lambda agent: asyncio.run(handler(agent, "GET", "/lab/v1/tools", None))[
        1
    ]["tools"]
    lab.parse = lambda tool, **arguments: by_name[tool].model.model_validate(arguments)
    lab.write_report = lambda id, **fields: write_record(lab.notebook, Report(**{
        "id": id, "originator": "student1-g1", "created_at": "2026-12-14T10:00:00Z", "problem": "P-001", "approach": "A-001",
        "stage": "screen", "proposed_verdict": "good", "claim": "c", "summary": "s", **fields,
    }))  # fmt: skip
    return lab


def approve(lab, ar: str, value: str = "approve") -> None:
    """Write the professor's decision on approval request ``ar``: ``approve``, ``reject`` or ``send_back``."""
    from autoresearch.records import ApprovalRequest, append_decision, read_state_json

    found = read_state_json(lab.private / "state" / "approvals" / f"{ar}.json", ApprovalRequest)  # fmt: skip
    append_decision(lab.decisions, kind="approval", by="professor", target=ar, value=value, request_sha256=found.sha256, **({"reason": "no"} if value != "approve" else {}))  # fmt: skip


def finish_problem(
    lab, problem: str = "P-001", decision: str | None = "approve"
) -> str:
    """Finish ``problem`` through the real path (D-279): a closing report ``RP-9<n>`` of it (P-00<n>) that the professor approved, the postdoc's ``finish_problem``, the professor's ``decision`` on it (none if ``decision`` is None); return the request id."""
    from autoresearch.records import append_decision

    report = f"RP-9{problem[2:]}"
    lab.write_report(report, stage="close", problem=problem)
    append_decision(lab.decisions, kind="mark", by="professor", target=report, value="approved_by_professor", record_sha256="a" * 64)  # fmt: skip
    got = lab.call(PROXY_AGENTS["postdoc"], "finish_problem", problem=problem, reports=[report], reason="the question is answered")  # fmt: skip
    assert got["ok"], got
    if decision:
        approve(lab, got["approval"], decision)
    return got["approval"]


def init_project(lab, files: dict[str, str]) -> str:
    """Make ``<scratch>/project`` a git repository whose ``main`` holds ``files``; return its commit (what ``raise_alert`` and ``write_problem_statement`` read)."""
    repo = lab.root / "project"
    env = {**os.environ, **GIT_IDENTITY}
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    for args in (
        ["init", "-q", "-b", "main"],
        ["add", "-A"],
        ["commit", "-q", "-m", "base"],
    ):
        subprocess.run(["git", "-C", repo, *args], check=True, env=env)
    return subprocess.run(
        ["git", "-C", repo, "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    ).stdout.strip()


def submit(
    lab, seeds=(0,), overrides=(), approach="A-001", template="poisson", agent=None
):
    """Call ``submit_trial`` as the lab's student; return the result."""
    return lab.sub.submit_trial(
        agent or lab.agent,
        SubmitTrial(
            template=template,
            overrides=list(overrides),
            seeds=list(seeds),
            approach=approach,
        ),
    )


def refusal(lab, **kwargs) -> Refusal:
    """The refusal a ``submit`` raises (fails the test if it does not)."""
    with pytest.raises(Refusal) as caught:
        submit(lab, **kwargs)
    return caught.value


def states(lab) -> dict[str, str]:
    return {t: lab.sub.state(t) for t in sorted(lab.sub.runs)}


def events(lab, name="trial.state") -> list[dict]:
    return [
        json.loads(line)
        for line in lab.events.path.read_text().splitlines()
        if json.loads(line)["event"] == name
    ]


def cap_config(**changes):
    """``lab_changes`` that replace one limit of the test lab."""
    lab = {k: dict(v) if isinstance(v, dict) else v for k, v in SUBMISSION_LAB.items()}
    for path, value in changes.items():
        top, _, key = path.partition("__")
        lab[top] = {**lab[top], key: value}
    return lab


def end_job(lab, label, elapsed_s=60, nodes=1, status="completed", **meta):
    """Make the fake executor report an experiment as finished."""
    lab.api.set(
        label,
        status,
        slurm_job_id="42",
        slurm_state="COMPLETED",
        slurm_elapsed_s=elapsed_s,
        slurm_nodes=nodes,
        **meta,
    )


ROOMY = {
    "qos": {
        "full_node": "regular",
        "short": {
            "name": "debug",
            "max_minutes": 30,
            "max_running": 9,
            "max_queued": 9,
        },
    }
}


def write_file(lab, trial, name, **fields):
    """Write a job script's ``started`` or ``exit`` file in a trial's folder."""
    path = lab.root / "trials" / trial / name
    tmp = path.with_name(f".{name}.tmp")
    tmp.write_text(json.dumps({"at": "2026-12-14T10:00:00Z", **fields}))
    os.replace(tmp, path)  # atomic, like the job script's own write


def running_job(lab, seeds=(0, 1, 2, 3)):
    """Submit a batch, launch it and make the fake executor report its job running; return trial ids and the label."""
    ids = [t["id"] for t in submit(lab, seeds=seeds)["trials"]]
    lab.sub.step()
    lab.api.set("e1", "running", slurm_job_id="42", slurm_state="RUNNING")
    lab.sub.step()
    return ids, "e1"


def cancel(lab, trial, agent=None):
    return lab.sub.cancel_trial(agent or lab.agent, CancelTrial(trial=trial))


def fake_slurm():
    spec = importlib.util.spec_from_file_location("fake_slurm", FAKES / "fake_slurm.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@contextlib.contextmanager
def real_servers(tmp_path, *, scheduler=True, **changes):
    """A ``Submission`` over two real servers (the patched the_lab.api, started as ``start_server`` starts them); yields the lab object.

    The object has the fields of :func:`make_submission` plus ``commit`` (the lab repository's one empty commit),
    ``api_clients`` (``visible`` and ``hidden`` clients of the servers) and, with ``scheduler=True``, ``scheduler``: the
    fake Slurm of ``tests/fakes/fake_slurm.py``. With ``scheduler=False`` the servers use the real Slurm of the machine.
    ``changes`` go to :func:`make_submission` (``lab_changes``, ``site_changes``, ``clock``, ...); the folder is ``tmp_path/lab``.
    """
    holder = Path(tempfile.mkdtemp(prefix="ar-r"))
    env = {**os.environ, **GIT_IDENTITY}
    lab = make_submission(
        tmp_path / "lab", clients={}, **changes
    )  # replaced below, once the servers run
    for name in ("project", "project-hidden"):
        repo = lab.root / name
        if name == "project":
            for args in (
                ["init", "-q", "-b", "main"],
                ["commit", "-q", "--allow-empty", "-m", "base"],
            ):
                subprocess.run(["git", "-C", repo, *args], check=True, env=env)
        else:
            shutil.rmtree(repo)
            subprocess.run(
                ["git", "clone", "-q", lab.root / "project", repo], check=True, env=env
            )
    commit = subprocess.run(
        ["git", "-C", lab.root / "project", "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    ).stdout.strip()
    write_lab_files(lab.root, "test-lab", "")
    if scheduler:
        scheduler = fake_slurm().install(tmp_path / "slurm", tmp_path / "home-visible")
        (tmp_path / "home-hidden").mkdir()
        (tmp_path / "home-hidden" / ".bash_profile").write_text(
            (tmp_path / "home-visible" / ".bash_profile").read_text()
        )
    servers, clients = [], {}
    try:
        for key, name, repo in (
            ("visible", "thelab", "project"),
            ("hidden", "thelab-hidden", "project-hidden"),
        ):
            servers.append(
                start_server(
                    name,
                    THE_LAB_PYTHON,
                    lab.root / repo,
                    holder,
                    tmp_path / f"home-{key}",
                    ADMIN,
                    "1000/300",
                )
            )
            clients[key] = httpx.Client(transport=httpx.HTTPTransport(uds=str(holder / f"{name}.sock")), base_url="http://thelab", auth=ADMIN, timeout=60)  # fmt: skip
        lab.sub.clients.update(clients)
        lab.sub.fetch = lambda agent, approach, bundle: commit
        lab.sub.configure_servers()
        lab.scheduler, lab.commit, lab.api_clients = scheduler or None, commit, clients
        yield lab
    finally:
        for client in clients.values():
            client.close()
        for server in servers:
            server.terminate()
        for server in servers:
            server.wait(30)
        lab.sub.close()
        shutil.rmtree(holder, ignore_errors=True)


# ------------------------------------------------------------------------- control (WP9c)


class FakeClock:
    """Seconds since the epoch that only the test advances; starts at the real now so the records' own stamps agree."""

    def __init__(self) -> None:
        self.now = time.time()

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@dataclass
class Rig:
    """A :class:`~autoresearch.control.Control` over a lab's fakes, and what it was given."""

    control: object
    sessions: Sessions
    clock: FakeClock
    added: list = field(default_factory=list)  # agents passed to add_agent
    progress: dict = field(
        default_factory=dict
    )  # agent -> time of its newest trial, checkpoint, finding or report
    requests: list = field(
        default_factory=list
    )  # the (method, path, body) of every request the in-process the_lab.api saw

    def events(self, name: str | None = None) -> list[dict]:
        """The events written so far (all, or those named ``name``)."""
        path = self.sessions.state / "events.jsonl"
        found = (
            [json.loads(line) for line in path.read_text().splitlines()]
            if path.exists()
            else []
        )
        return [e for e in found if name is None or e["event"] == name]

    def write_usage(
        self,
        agent_id: str,
        five: float,
        seven: float = 0.0,
        *,
        age: float = 0.0,
        **extra: object,
    ) -> Path:
        """Write the agent's ``.lab/usage.json`` as its status-line script would, dated ``age`` seconds before the clock."""
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.clock.now - age))
        folder = self.sessions.root / "agents" / agent_id / "home" / ".lab"
        folder.mkdir(parents=True, exist_ok=True)
        data = {"at": stamp, "five_hour": {"used_percentage": five, "resets_at": 1}, "seven_day": {"used_percentage": seven, "resets_at": 2}, **extra}  # fmt: skip
        temporary = folder / ".usage.tmp"
        temporary.write_text(json.dumps(data))
        os.replace(temporary, folder / "usage.json")
        return folder / "usage.json"


def make_control(
    lab: Lab,
    *agent_ids: str,
    start: bool = True,
    usage: dict | None = None,
    **sessions_overrides: object,
) -> Rig:
    """Make ``agent_ids`` (started unless ``start`` is false) and a ``Control`` over them, with a fake clock."""
    from autoresearch.control import Control, UsageConfig
    from autoresearch.durable import JsonlLog

    sessions = lab.sessions(**sessions_overrides)
    for agent_id in agent_ids:
        sessions.create(agent_id)
        if start:
            sessions.start(agent_id)
            # The fake claude writes its transcript, then claude_run.json, a moment after the container runs. A transcript with
            # no conversation entry dates the last turn by its file time (``Sessions.last_turn``), so one written late on a busy
            # machine would start a new idle spell between two calls of a test (CI, 24 Dec 2026).
            if (
                not sessions.config.script_of(agent_id)
                and sessions.config.agent_command is None
            ):  # only the default command is the fake claude
                wait_for(lambda a=agent_id: (sessions.work_dir(a) / "home" / "claude_run.json").exists(), f"{agent_id}'s claude to start")  # fmt: skip
    lab.sync_registry()
    rig = Rig(None, sessions, FakeClock(), requests=lab.requests)
    rig.control = Control(
        sessions, JsonlLog(lab.state / "events.jsonl"), UsageConfig(**(usage or {})), rig.added.append,
        lambda by: "reloaded", lambda: dict(rig.progress), lab.sockets, rig.clock,
    )  # fmt: skip
    return rig


def write_case_set(lab, cases: dict[str, dict] | None = None):
    """Write the hidden case set a nomination needs into ``lab.cases`` (``make_phase1``): ``cases.yaml``, ``inputs/``, ``refs/``.

    ``cases`` maps a case name to its Hydra overrides (default: one case, ``c1``). Each case gets
    ``inputs/<name>/input.txt`` and ``refs/<name>/ref.txt``; the ref text is ``SECRET-REF`` so a test
    can search a trial folder for a leaked reference.
    """
    import yaml

    cases = {"c1": {"problem.case": "c1"}} if cases is None else cases
    lab.cases.mkdir(
        parents=True, exist_ok=True
    )  # the site test's lab has no folder yet
    (lab.cases / "cases.yaml").write_text(yaml.safe_dump(cases))
    for name in cases:
        for folder, file, text in (
            ("inputs", "input.txt", "x\n"),
            ("refs", "ref.txt", "SECRET-REF\n"),
        ):
            (lab.cases / folder / name).mkdir(parents=True, exist_ok=True)
            (lab.cases / folder / name / file).write_text(text)
    return lab.cases


# --- the planted lab of the console pages (console plan, Track A; Track B reuses it after the join) ----------------------

PLANT_PATH = {  # the states a planted trial passes through (``Submission.TRANSITIONS``)
    "pending": ["pending"], "running": ["pending", "approved", "queued", "running"], "cancelled": ["pending", "cancelled"],
    "counted": ["pending", "approved", "queued", "running", "finished", "scored", "reviewed", "counted"],
    "invalid": ["pending", "approved", "queued", "running", "finished", "invalid"],
    "failed": ["pending", "approved", "queued", "running", "failed"],
}  # fmt: skip
LOG_ROWS = [
    {"step": i * 10, "loss": 1.0 / (i + 1), "lr": 0.001} for i in range(20)
]  # a train log of 20 steps
HIDDEN_SCORE = 0.123456789  # the number that no stand-in page may show, whatever the rounding or the exponential


def plant_run(lab, kind, seed, *, state="counted", approach=None, problem="P-001", student=None, overrides=None, batch="B-000001",
              cases=None, version="v1", scored_at="2026-12-14T11:00:00Z", status="ok", failure=None, log=LOG_ROWS, started="2026-12-14T10:00:00Z", **record):  # fmt: skip
    """Make one run of any kind in a lab of :func:`make_phase1`, in ``state``, with its score record, result and train log; return its id.

    The run is made by ``scoring.create_run`` and moved through the states of ``Submission.TRANSITIONS`` by ``Submission.move``,
    so the journal, ``runs`` and ``last`` are as the lab keeps them. ``cases`` maps a case name to ``{measure: value}`` and
    writes ``state/runs/<id>/scores/<version>.json`` (with ``status``); ``log`` rows are written to ``out/train_log.jsonl``
    (``None``: no file); ``record`` overrides run-record fields (``commit``, ``evaluator``, ``data_sha256``, ``retry_of``, ...).
    A visible run is given ``stdout.log``, ``stderr.log`` and ``supervisor.log``.
    """
    from autoresearch.records import RunRecord, read_state_json
    from autoresearch.scoring import create_run

    sub = lab.sub
    fields = run_record(
        batch=batch, problem=problem, approach=approach, student=student, **record
    )
    trial = create_run(sub.state_dir, lab.root / "trials", kind, record=fields, template="poisson", image="localhost/trial@sha256:" + "d" * 64, entry=["/p"], seed_key="seed", seed=seed, steps_key="trainer.steps", steps=100, outputs={"files": []}, overrides=overrides or {}, overridable=["model.*", "optim.lr"] if kind == "agent" else None)  # fmt: skip
    sub.runs[trial] = read_state_json(
        sub.state_dir / "runs" / trial / "run.json", RunRecord
    )
    for step in PLANT_PATH[state]:
        sub.move([trial], step, **({"failure": failure} if failure and step == state else {}), **({"waiting_for": ["qos_limit"]} if state == "pending" else {}))  # fmt: skip
    if state not in ("pending", "cancelled"):
        (sub.state_dir / "runs" / trial / "result.json").write_text(sub.dump_result(trial, started_at=started, finished_at=None if state == "running" else "2026-12-14T10:30:00Z", exit_code=None if state == "running" else (1 if state == "failed" else 0), charge_node_hours=0.05, server="hidden" if kind in ("full_eval", "locked_test", "planted") else "visible"))  # fmt: skip
    if cases is not None:
        score = {"trial": trial, "evaluator_version": version, "case_set": "sel-v1", "status": status, "invalid_reason": None, "cases": cases, "checks": {}, "outputs": {}, "scored_at": scored_at}  # fmt: skip
        (sub.state_dir / "runs" / trial / "scores").mkdir()
        (sub.state_dir / "runs" / trial / "scores" / f"{version}.json").write_text(
            json.dumps(score)
        )
    folder = lab.root / "trials" / trial
    if log is not None and state != "pending":
        (folder / "out").mkdir(exist_ok=True)
        (folder / "out" / "train_log.jsonl").write_text(
            "".join(json.dumps(r) + "\n" for r in log)
        )
    for name in ("stdout.log", "stderr.log", "supervisor.log"):
        (folder / name).write_text(f"{name} of {trial}\nline two\n")
    return trial


def plant_lab(tmp_path, **kwargs):
    """The planted lab of the console tests: :func:`make_phase1` plus the records and runs below; return the lab object.

    **Records** (all through ``write_record``): problems ``P-001`` (from ``make_phase1``) and ``P-002``; students
    ``student1-g1`` (allocated on ``P-001``) and ``student2-g1`` (on ``P-002``); approaches ``A-001`` (``student1-g1``, ``P-001``, agreed),
    ``A-002`` (``student2-g1``, ``P-002``, agreed), ``A-003`` (``student1-g1``, ``P-001``, proposed) and ``A-004``
    (``student2-g1``, ``P-002``, abandoned); directions ``DIR-01`` and ``DIR-02``; idea notes ``N-0001`` (open, ``P-001``) and
    ``N-0002`` (parked); a handoff note of ``P-001`` with ``next_ideas``; a checkpoint ``CP-0001`` of ``A-001``; a report ``RP-001`` of
    ``A-001``; a request ``R-0001`` (thread 101, closed, with a ``closing_summary``) and a question ``Q-0001`` (thread 102); a candidate
    ``C-P-001-01`` of ``A-001`` with a released ``accepted`` verdict (rounded full score ``-1.5``) and no hidden runs of its own.

    **Visible runs** (rows of ``cases`` are ``{case: {rel_l2, linf}}``; ``linf`` is twice ``rel_l2``), all with a 20-step train log:

    * ``A-001``, configuration X (``optim.lr=0.1``, batch ``B-000001``): seeds 0, 1, 2 counted with per-trial ``rel_l2`` means 0.2, 0.3, 0.4;
      seed 1 again, later (``T-000004``) counted with mean 0.6, so the repeat replaces 0.3 and the counted values are 0.2, 0.6, 0.4
      (mean 0.4, sample standard deviation 0.2); seed 3 ``invalid`` (score status ``invalid``), seed 4 ``failed``, seed 5 ``cancelled``.
    * ``A-001``, configuration Y (``optim.lr=0.01``, batch ``B-000002``): seeds 0 and 1 counted with means 0.05 and 0.15 (evaluator ``v1``),
      seed 2 scored only by the older version ``v0`` (mean 0.9: left out of the mean).
    * ``A-002``, configuration Z (batch ``B-000003``): seed 0 counted with mean 0.7 (n = 1), seed 1 running.
    * lab runs of ``P-001`` with no approach: ``baseline`` seeds 0 and 1 counted with means 1.0 and 1.2 (batch ``B-000004``).

    **Not planted here** (see :func:`plant_hidden`): every hidden run. ``lab.view`` is the ``LabView``, ``lab.flow`` the ``FlowTools``.
    Attributes added: ``trials`` (a dict of the planted ids by name: ``x0`` ... ``x5``, ``x1b``, ``y0``, ``y1``, ``y2``, ``z0``, ``z1``, ``b0``, ``b1``).
    """
    from autoresearch.records import (
        Approach,
        Candidate,
        Checkpoint,
        Direction,
        Handoff,
        IdeaNote,
        Problem,
        Question,
        Request,
        append_decision,
        write_record,
    )
    from autoresearch.records import write_state_json as write_json
    from autoresearch.trial import utc_now

    lab = make_phase1(
        tmp_path, **kwargs
    )  # ``kwargs`` as ``make_submission`` takes them (``lab_changes``, ``clock``)
    now, base = utc_now(), {"originator": "professor", "created_at": utc_now()}
    write_record(
        lab.notebook,
        Problem(
            id="P-002",
            question="q two",
            success_test="s two",
            baseline="b two",
            site="test",
            pool=None,
            **base,
        ),
    )
    append_decision(lab.decisions, kind="budget_allocation", by="postdoc", target="student2-g1", value={"problem": "P-002", "node_hours_milli": 5000, "trials": 50})  # fmt: skip
    mine = {"originator": "student1-g1", "created_at": now, "first_decisive_test": "t", "kill_criterion": "k", "budget_request": {"node_hours_milli": 500, "trials": 4}, "method_family": "pinn", "component_changed": "loss", "data_used": "none", "builds_on": [], "template": "poisson", "trial_steps": 100}  # fmt: skip
    for ident_, student, problem, status in (("A-002", "student2-g1", "P-002", "agreed"), ("A-003", "student1-g1", "P-001", "proposed"), ("A-004", "student2-g1", "P-002", "abandoned")):  # fmt: skip
        write_record(lab.notebook, Approach(**{**mine, "id": ident_, "originator": student, "student": student, "problem": problem, "claim": f"claim of {ident_}", "status": status, "branch": f"idea/{ident_}"}), "plan body of " + ident_)  # fmt: skip
    for ident_, title in (
        ("DIR-01", "first direction"),
        ("DIR-02", "newest direction"),
    ):
        write_record(lab.notebook, Direction(id=ident_, title=title, goal=f"goal of {title}", **{**base, "created_at": "2026-12-14T09:00:00Z" if ident_ == "DIR-01" else now}))  # fmt: skip
    write_record(
        lab.notebook,
        IdeaNote(
            id="N-0001",
            idea="try a wider network",
            prompted_by=[],
            belongs_to="P-001",
            **base,
        ),
    )
    write_record(
        lab.notebook,
        IdeaNote(
            id="N-0002",
            idea="parked idea",
            prompted_by=[],
            belongs_to="P-002",
            status="parked",
            **base,
        ),
    )
    write_record(lab.notebook, Handoff(id="HO-P-001", learned=["l"], next_ideas=["next idea of the handoff"], student="student1-g1", approach="A-001", problem="P-001", **{**base, "originator": "student1-g1"}))  # fmt: skip
    write_record(lab.notebook, Checkpoint(id="CP-0001", approach="A-001", tried=["tried one thing"], dead_ends=["a dead end"], next_step="next step text", why="because of reasons", originator="student1-g1", created_at=now), problem="P-001")  # fmt: skip
    lab.write_report("RP-001", created_at=now)
    write_record(lab.notebook, Request(id="R-0001", reason="approach_note", problem="P-001", student="student1-g1", judged=False, status="closed", round_cap=3, thread_id="101", closing_summary="the postdoc agreed to the approach", originator="student1-g1", created_at=now))  # fmt: skip
    write_record(lab.notebook, Question(id="Q-0001", text="a question for the professor", thread_id="102", status="answered", originator="postdoc", created_at=now))  # fmt: skip

    def cases(
        *means,
    ):  # two cases of 0.5 and 1.5 times ``mean`` (``linf``: 1 and 3 times), so the trial's mean over cases is ``mean`` (``linf``: twice)
        return {
            "c1": {"rel_l2": means[0] * 0.5, "linf": means[0]},
            "c2": {"rel_l2": means[0] * 1.5, "linf": means[0] * 3},
        }

    x, y, z, plant = {"approach": "A-001", "student": "student1-g1", "overrides": {"optim.lr": 0.1}}, {"approach": "A-001", "student": "student1-g1", "overrides": {"optim.lr": 0.01}, "batch": "B-000002"}, {"approach": "A-002", "student": "student2-g1", "problem": "P-002", "batch": "B-000003"}, lambda *a, **k: plant_run(lab, *a, **k)  # fmt: skip
    t = lab.trials = {}
    t["x0"], t["x1"], t["x2"] = (plant("agent", s, cases=cases(m), scored_at=f"2026-12-14T11:0{s}:00Z", **x) for s, m in ((0, 0.2), (1, 0.3), (2, 0.4)))  # fmt: skip
    t["x1b"] = plant(
        "agent", 1, cases=cases(0.6), scored_at="2026-12-14T12:00:00Z", **x
    )
    t["x3"] = plant(
        "agent",
        3,
        state="invalid",
        cases=cases(0.5),
        status="invalid",
        failure="invalid_output",
        **x,
    )
    t["x4"], t["x5"] = (
        plant("agent", 4, state="failed", failure="nonzero_exit", **x),
        plant("agent", 5, state="cancelled", **x),
    )
    t["y0"], t["y1"] = (
        plant("agent", s, cases=cases(m), scored_at=f"2026-12-14T11:1{s}:00Z", **y)
        for s, m in ((0, 0.05), (1, 0.15))
    )
    t["y2"] = plant(
        "agent",
        2,
        cases=cases(0.9),
        version="v0",
        scored_at="2026-12-14T10:00:00Z",
        **y,
    )
    t["z0"], t["z1"] = (
        plant("agent", 0, cases=cases(0.7), **z),
        plant("agent", 1, state="running", **z),
    )
    t["b0"], t["b1"] = (plant("baseline", s, cases=cases(m), batch="B-000004", scored_at=f"2026-12-14T11:2{s}:00Z") for s, m in ((0, 1.0), (1, 1.2)))  # fmt: skip
    write_json(lab.view.trials.candidate_dir / "P-001" / "C-P-001-01.json", Candidate(id="C-P-001-01", problem="P-001", number=1, nominated_at=now, level=0.05, commit="e" * 40, approach="A-001", trials=[t["x0"]], best_trials=[t["b0"]], review="passed", challenger_runs=[], best_runs=[], verdict="accepted", rounded_full_score=-1.5, evaluated_at=now))  # fmt: skip
    append_decision(
        lab.decisions,
        kind="acceptance",
        by="lab_manager",
        target="C-P-001-01",
        value={"verdict": "accepted", "rounded_full_score": -1.5},
    )
    return lab


def plant_hidden(lab, reserved_node_hours=0.0):
    """Add hidden runs that carry approach ids to a lab of :func:`plant_lab` (console plan R1); return their ids.

    As ``nominate_candidate`` makes them, the runs have an approach and no student: ``full_eval`` runs of the live
    approach ``A-001`` (the challenger's arm, one counted, one ``running``, one rerun with ``retry_of``) and of the other
    student's ``A-002`` (the incumbent's arm), a ``locked_test`` run of ``P-001`` with no approach and a ``planted`` run
    (``L-``), all in ``HB-`` batches. Their score records and train logs hold :data:`HIDDEN_SCORE`, their ``stdout.log``
    holds ``HIDDEN-CASE-MARK``, and a ``budget.lab_checks`` event is written.

    ``reserved_node_hours`` is each run's reserved size. The pool every agent sees charges a nomination's hidden runs at
    their reserved size (``Submission.spent(agent_view=True)``, Q-BUDGET-2 (a)); that figure is meant to move when a
    candidate is nominated. A test that asserts a page is unchanged by hidden runs therefore keeps the default 0.
    """
    from autoresearch.pings import emit

    runs = []
    for kind, approach, seed, batch, state, extra in (
        ("full_eval", "A-001", 0, "HB-000001", "counted", {}), ("full_eval", "A-001", 1, "HB-000001", "running", {}),
        ("full_eval", "A-002", 0, "HB-000002", "counted", {}), ("full_eval", "A-001", 0, "HB-000003", "counted", {"retry_of": "H-000001"}),
        ("locked_test", None, 0, "HB-000004", "counted", {}), ("planted", None, 0, "HB-000005", "failed", {}),
    ):  # fmt: skip
        runs.append(plant_run(lab, kind, seed, state=state, approach=approach, batch=batch, cases={"case1": {"rel_l2": HIDDEN_SCORE}}, log=[{"step": 0, "loss": HIDDEN_SCORE}], reserved_node_hours=reserved_node_hours, failure="lab_io" if state == "failed" else None, **extra))  # fmt: skip
        (lab.root / "trials" / runs[-1] / "stdout.log").write_text("HIDDEN-CASE-MARK\n")
    emit(lab.sub.events, "budget.lab_checks", "P-001", f"the hidden checks of P-001 cost {HIDDEN_SCORE}", data={"hidden": True})  # fmt: skip
    return runs


def serve_threads(lab, threads: dict[int, dict]):
    """Give ``lab.thread_client`` (an ``httpx.Client`` on a mock of the_lab.api that answers ``GET /api/v1/threads/<n>`` from ``threads`` and
    ``GET /api/v1/messages/search?from_agent=<id>`` with the messages of ``threads`` from that agent; any other request goes to ``lab.api``).

    A thread is ``{"title", "members": [ids], "messages": [{"id", "from_agent", "text", "created_at"}]}``. ``lab.thread_calls`` records
    ``(method, path, query)`` of every request, so a test can check that a read never acknowledges delivery (``peek=1``).
    """
    lab.thread_calls = []

    def route(request: httpx.Request) -> httpx.Response:
        query = dict(request.url.params)
        lab.thread_calls.append((request.method, request.url.path, query))
        if request.method == "GET" and (
            found := re.fullmatch(r"/api/v1/threads/([0-9]+)", request.url.path)
        ):
            thread = threads.get(int(found[1]))
            if thread is None:
                return httpx.Response(404, json={"detail": "no such thread"})
            return httpx.Response(200, json={"id": int(found[1]), "title": thread["title"], "members": [{"agent_id": m} for m in thread["members"]], "messages": thread["messages"], "total": len(thread["messages"])})  # fmt: skip
        if request.method == "GET" and request.url.path == "/api/v1/messages/search":
            sent = [
                m
                for th in threads.values()
                for m in th["messages"]
                if m["from_agent"] == query.get("from_agent")
            ]
            return httpx.Response(
                200,
                json={
                    "messages": sent[-int(query.get("limit", 20)) :],
                    "total": len(sent),
                },
            )
        return lab.api._route(request)

    lab.thread_client = httpx.Client(
        transport=httpx.MockTransport(route), base_url="http://thelab"
    )
