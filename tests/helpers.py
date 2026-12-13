"""Code shared by the session, lab manager and site tests: the lab builder and its constants, waits, ``serve`` as a process, records.

Test modules import these from here, never from ``conftest``: with two ``conftest.py`` files in
the tree (this folder's and ``scorer/``'s), pytest imports both under the module name
``conftest``, so ``from conftest import ...`` reaches whichever was loaded last.
"""

from __future__ import annotations

import importlib.util
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import pytest
import yaml
from autoresearch.agent import write_managed_settings
from autoresearch.lab_manager import lock_status, process_start
from autoresearch.sessions import (
    MIRROR_MOUNT,
    AgentsConfig,
    LabManagerConfig,
    ModelEffort,
    Sessions,
)

HERE = Path(__file__).parent


def wait_for(condition, what, timeout=30.0):
    """Poll ``condition()`` until it is truthy; fail with ``what`` (and the output of ``serve``) after ``timeout`` seconds."""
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
        time.sleep(0.05)
    return found


def gone(pid: int) -> bool:
    """Whether process ``pid`` has ended (a zombie counts as ended), as the lab manager judges it."""
    return process_start(pid) is None


def make_lab(lab, *agent_ids):
    """Create agents (never started) in a lab whose configuration is on disk, as the owner's tools would."""
    lab.write_config()
    sessions = lab.sessions()
    for agent_id in agent_ids:
        sessions.create(agent_id)
    lab.sync_registry()


def run_serve(lab, kill_after: int = 0, *command: str) -> subprocess.Popen:
    """``serve`` in its own process, killed (SIGKILL) after step ``kill_after`` (0: never); its errors go to ``lab.root/driver.err``."""
    with (lab.root / "driver.err").open("wb") as errors:
        return subprocess.Popen(
            [sys.executable, str(HERE / "serve_driver.py"), str(lab.private), str(lab.sockets), str(kill_after), *command],
            stdout=subprocess.DEVNULL, stderr=errors, start_new_session=True,
        )  # fmt: skip


def records(lab) -> dict:
    return {
        p.parent.name: json.loads(p.read_text())
        for p in sorted((lab.state / "agents").glob("*/resume.json"))
    }


def serve_pid(lab) -> int:
    return lock_status(lab.state)[1]["pid"]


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
    wait_for(lambda: sorted(lab.containers()) == sorted(f"test-lab-{a}" for a in agent_ids), "containers")  # fmt: skip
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
        """Pids of every process of this test's fakes (the fake the_lab.api servers, panes, containers)."""
        found = []
        for cmdline in Path("/proc").glob("[0-9]*/cmdline"):
            try:
                words = cmdline.read_bytes().split(b"\0")
            except OSError:
                continue
            if any(str(self.bin).encode() in word for word in words):
                found.append(int(cmdline.parent.name))
        return found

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
            try:
                os.kill(json.loads(file.read_text())["pid"], 0)
            except ProcessLookupError:
                continue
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

    def sessions(self, **overrides: object) -> Sessions:
        """A ``Sessions`` for this lab; the_lab.api is the in-process fake (``registry``, ``requests``)."""
        server = _load_fake_server()

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content or b"{}")
            self.requests.append((request.method, request.url.path, body))
            status, result = server.route(
                self.registry, request.method, request.url.path, body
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
            config=LabManagerConfig(stop_grace_minutes=0.02, admission_min_free_gib=0),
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
                      "role_dir": str(self.root / "roles"), "hooks_dir": str(self.root / "hooks")},
            "agents": {"image": "localhost/autoresearch-agent:test", "profiles": {"testing": {
                role: {"model": "claude-haiku-5-5", "effort": "low"} for role in ROLES}}},
            "lab_manager": {"stop_grace_minutes": 0.02, "admission_min_free_gib": 0, **lab_manager},
            **({"backup": backup} if backup else {}),
        }))  # fmt: skip
        secrets = self.private / "secrets"
        secrets.mkdir(mode=0o700, exist_ok=True)
        (secrets / "thelab_admin").write_text(f"{ADMIN[0]}:{ADMIN[1]}\n")
        (secrets / "thelab_admin").chmod(0o600)
        for name in ("project", "project-hidden"):
            (self.scratch / name / ".the_lab").mkdir(
                parents=True, exist_ok=True
            )  # the servers make it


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
    subprocess.run(
        ["git", "clone", "-q", "--bare", source, built.scratch / "mirror.git"],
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
