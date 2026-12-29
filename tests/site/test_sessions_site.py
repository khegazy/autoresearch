"""Site tests of agent sessions (WP9a): real podman-hpc, real tmux, the real agent image.

Run with ``uv run pytest -m site tests/site/test_sessions_site.py`` after ``source scripts/dev_env.sh``.
No Claude is started and no credential is real: the container runs ``sleep`` (or ``sh -c``)
in place of Claude and holds a dummy token. Needs the image ``localhost/autoresearch-agent:site-test``
(``tests/site/test_agent_image.py`` builds it) and, for the cold start, the patched the_lab.api
(``scripts/install_the_lab_api.sh``). Findings are written up in ``docs/sites/perlmutter.qmd``
and ``docs/design/sessions.qmd``. Every container, tmux server and folder made here is removed.
"""

import os
import shlex
import shutil
import signal
import socket
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
import yaml
from autoresearch.lab_manager import lock_status, start
from autoresearch.sessions import SessionStartError, run_tmux
from autoresearch.trial import podman_env

from helpers import (
    ADMIN,
    DUMMY_TOKEN,
    build_lab,
    commit_config,
    gone,
    records,
    run_serve,
    serve_pid,
    stop_serve,
    wait_for,
)

IMAGE = "localhost/autoresearch-agent:site-test"
SCRATCH = Path(os.environ.get("AUTORESEARCH_SCRATCH", "/nonexistent"))
PODMAN = SCRATCH / "podman"
PYTHON = SCRATCH / "venvs" / "the_lab" / "bin" / "python"
STUDENT = "student1-g1"
pytestmark = [
    pytest.mark.site,
    pytest.mark.skipif(
        not (shutil.which("podman-hpc") and shutil.which("tmux")),
        reason="needs podman-hpc and tmux",
    ),
]


def podman(*args: str) -> subprocess.CompletedProcess:
    """A podman-hpc call in the cleaned environment the lab manager uses."""
    return subprocess.run(
        ["podman-hpc", *args],
        env=podman_env(PODMAN),
        capture_output=True,
        text=True,
        timeout=120,
    )


def exists(name: str) -> bool:
    return podman("container", "exists", name).returncode == 0


@pytest.fixture(scope="module", autouse=True)
def image():
    """Skip unless the agent image is known to podman-hpc (``image exists`` does not see an image migrated on another node, perlmutter.qmd Section 16)."""
    if IMAGE not in podman("images", "--format", "{{.Repository}}:{{.Tag}}").stdout.split():  # fmt: skip
        pytest.skip(
            f"needs the image {IMAGE} (run tests/site/test_agent_image.py first)"
        )


@pytest.fixture
def site(tmp_path):
    """A lab instance on the real tools; removes its containers, tmux server and folders afterwards."""
    built = build_lab(tmp_path, tmp_path / "nobin")
    built.image, built.podman_scratch = IMAGE, PODMAN
    yield built
    for name in [
        n
        for n in podman("ps", "--all", "--format", "{{.Names}}").stdout.split()
        if n.startswith("test-lab--")
    ]:
        podman("rm", "--force", "--time", "2", "--ignore", name)
    for tmux_socket in built.holder.glob("**/tmux.sock"):
        subprocess.run(
            ["tmux", "-S", str(tmux_socket), "kill-server"],
            capture_output=True,
            check=False,
        )
    shutil.rmtree(built.holder, ignore_errors=True)


def cmdlines() -> str:
    """Every readable ``/proc/<pid>/cmdline`` on this node, joined."""
    out = []
    for path in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            out.append(path.read_bytes().replace(b"\0", b" ").decode(errors="replace"))
        except OSError:
            continue
    return "\n".join(out)


def test_a_session_starts_runs_and_stops(site):
    sessions = site.sessions(agent_command=["sleep", "600"])
    sessions.create(STUDENT)
    record = sessions.start(STUDENT)
    name = sessions.session_name(STUDENT)
    assert record.state == "running" and exists(name) and sessions.is_running(STUDENT)
    assert (
        run_tmux(site.sockets, "list-clients", "-t", f"={name}").stdout == ""
    )  # nobody attached
    assert not (
        site.sockets / "env" / f"{STUDENT}.env"
    ).exists()  # the secret file is gone
    assert (
        DUMMY_TOKEN not in cmdlines()
    )  # nothing secret on any command line of the node
    stopped = sessions.stop(STUDENT, reason="site_test")
    assert (
        stopped.state == "stopped"
        and not exists(name)
        and not sessions.is_running(STUDENT)
    )
    assert (
        run_tmux(site.sockets, "has-session", "-t", f"={name}", check=False).returncode
        != 0
    )


def test_tmux_targets_match_exactly(site):
    """``student1-g1`` must never reach ``student1-g10`` (tmux matches name prefixes unless the target starts with ``=``)."""
    sessions = site.sessions(agent_command=["sleep", "600"])
    for agent in (STUDENT, "student1-g10"):
        sessions.create(agent)
        sessions.start(agent)
    sessions.end(STUDENT)
    name, other = sessions.session_name(STUDENT), sessions.session_name("student1-g10")
    assert not exists(name) and exists(other)
    assert not sessions.is_running(STUDENT) and sessions.is_running("student1-g10")
    # Without the "=" tmux would have found the other session by prefix: the reason for the rule.
    assert (
        run_tmux(site.sockets, "has-session", "-t", name, check=False).returncode == 0
    )
    assert (
        run_tmux(site.sockets, "has-session", "-t", f"={name}", check=False).returncode
        != 0
    )


def test_a_restart_replaces_a_leftover_container(site):
    sessions = site.sessions(agent_command=["sleep", "600"])
    sessions.create(STUDENT)
    record = sessions.start(STUDENT)
    name = sessions.session_name(STUDENT)
    before = podman("inspect", "--format", "{{.Id}}", name).stdout.strip()
    again = sessions.start(
        STUDENT
    )  # as after a crash of the lab manager: the old session is still there
    after = podman("inspect", "--format", "{{.Id}}", name).stdout.strip()
    assert before and after and before != after
    assert again.session_id == record.session_id and sessions.is_running(STUDENT)
    assert podman("ps", "--format", "{{.Names}}").stdout.split().count(name) == 1


def test_a_finished_session_leaves_a_dead_pane_with_its_exit_status(site):
    sessions = site.sessions(agent_command=["sh", "-c", "sleep 3; exit 7"])
    sessions.create(STUDENT)
    sessions.start(STUDENT)
    name = sessions.session_name(STUDENT)

    def panes() -> str:
        return run_tmux(site.sockets, "list-panes", "-t", f"={name}:", "-F", "#{pane_dead} #{pane_dead_status}").stdout.strip()  # fmt: skip

    assert panes() == "0"
    wait_for(lambda: panes() != "0", "the container to end", 60)
    assert panes() == "1 7" and not sessions.is_running(STUDENT)
    sessions.end(STUDENT)


def test_a_container_that_cannot_start_is_reported_and_leaves_nothing(site):
    sessions = site.sessions(agent_command=["sleep", "600"])
    sessions.agents = sessions.agents.model_copy(
        update={"image": "localhost/autoresearch-agent:no-such-tag"}
    )
    sessions.create(STUDENT)
    with pytest.raises(SessionStartError, match=r"attempt 1 of 3"):
        sessions.start(STUDENT)
    record = sessions.read_record(STUDENT)
    assert (record.state, record.stop_reason) == ("stopped", "start_failed")
    assert not exists(sessions.session_name(STUDENT)) and not sessions.is_running(
        STUDENT
    )
    assert not (site.sockets / "env" / f"{STUDENT}.env").exists()


# ---------------------------------------------------------------------- the cold start


@pytest.fixture
def cold(site):
    """A lab whose configuration names the real the_lab.api server and the real podman folder."""
    if not PYTHON.exists():
        pytest.skip("needs the patched the_lab.api (scripts/install_the_lab_api.sh)")
    site.write_config()
    built_image, config = "localhost/autoresearch-agent:test", site.private / "lab.yaml"
    config.write_text(config.read_text().replace(str(site.bin / "the_lab_python"), str(PYTHON)).replace(str(site.root / "sa" / "podman"), str(PODMAN)).replace(built_image, IMAGE))  # fmt: skip
    site_file = site.private.parent / "sites" / "test.yaml"
    site_file.write_text(
        site_file.read_text().replace(str(site.root / "sa" / "podman"), str(PODMAN))
    )
    commit_config(site)  # the edits above leave lab.yaml and the site file uncommitted
    for repo in ("project", "project-hidden"):
        subprocess.run(
            ["git", "-C", site.scratch / repo, "init", "-q", "-b", "main"], check=True
        )
        subprocess.run(["git", "-C", site.scratch / repo, "-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "-q", "--allow-empty", "-m", "initial"], check=True)  # fmt: skip
    return site


@pytest.mark.selfcheck
def test_the_real_cold_start_serves_on_sockets_only_and_stops_cleanly(cold):
    """``autoresearch start`` on a lab without agents (so no Claude is started): lock, sockets, servers, clean stop."""
    sockets = start(cold.private, base=cold.holder)
    cold.sockets = sockets
    assert oct(sockets.stat().st_mode & 0o777) == "0o700"
    lock = lock_status(cold.state)[1]
    assert lock["sockets"] == str(sockets) and lock["host"] == socket.gethostname()
    for name in ("thelab", "thelab-hidden"):
        wait_for(
            lambda name=name: (sockets / f"{name}.sock").is_socket(), f"{name} socket"
        )
        with httpx.Client(transport=httpx.HTTPTransport(uds=str(sockets / f"{name}.sock")), base_url="http://t") as client:  # fmt: skip
            assert client.get("/openapi.json").status_code == 401  # a login is required
            assert client.get("/openapi.json", auth=ADMIN).status_code == 200
    manager = wait_for(lambda: (cold.state / "lab_manager_api_id").exists() and (cold.state / "lab_manager_api_id").read_text().strip(), "the lab_manager registration")  # fmt: skip
    with httpx.Client(transport=httpx.HTTPTransport(uds=str(sockets / "thelab.sock")), base_url="http://t", auth=ADMIN) as client:  # fmt: skip
        assert client.get(f"/api/v1/agents/{manager}").json()["role"] == "lab_manager"
    tcp = {line.split()[9] for t in ("tcp", "tcp6") for line in Path(f"/proc/net/{t}").read_text().splitlines()[1:] if line.split()[3] == "0A"}  # fmt: skip
    pids = [serve_pid(cold), *servers(cold)]
    assert len(pids) == 3
    for pid in pids:
        held = {
            os.readlink(f"/proc/{pid}/fd/{fd}") for fd in os.listdir(f"/proc/{pid}/fd")
        }
        assert not {f"socket:[{inode}]" for inode in tcp} & held
    stop_serve(cold)
    assert all(gone(p) for p in pids)
    assert not (cold.state / "serve.lock").exists()


def test_a_crash_of_the_real_lab_manager_is_recovered_with_real_containers(cold):
    """Proof S16, reduced: kill ``serve`` after step 12 (the agent runs), cold-start again; the same Claude session resumes.

    ``sleep`` stands in for Claude and writes no transcript, so the session is started new
    again (``restarts`` stays 0); the resume path with a transcript is tested with the fakes
    (``tests/test_lab_manager.py``).

    Then proof S10, its terminal half: ``autoresearch attach`` in a terminal (``script`` gives it one, as VS Code's terminal
    does) reaches the resumed postdoc's pane in its container, the owner's typing shows there, and after a detach the
    session runs on with no client. Not shown: a real Claude on the other side, and VS Code's markdown preview.
    """
    command, config = ["sleep", "600"], cold.private / "lab.yaml"
    cold.sessions(agent_command=command).create(
        "postdoc"
    )  # also writes the placeholder token serve needs
    data = yaml.safe_load(config.read_text())
    data["lab_manager"]["agent_command"] = command  # serve reads it from lab.yaml
    config.write_text(yaml.safe_dump(data))
    commit_config(cold)
    first = run_serve(cold, 12)
    assert first.wait(180) == -signal.SIGKILL, (cold.root / "driver.err").read_text()
    name = "test-lab--postdoc"
    old = podman("inspect", "--format", "{{.Id}}", name).stdout.strip()
    if not old:
        pytest.fail((cold.root / "driver.err").read_text()[-1500:])
    assert records(cold)["postdoc"]["state"] == "running"
    assert lock_status(cold.state)[0] == "stale"
    wait_for(lambda: not servers(cold), "the servers to die with serve", 15)
    second = run_serve(cold, 0)
    wait_for(lambda: (cold.sockets / "step").read_text() == "13" and lock_status(cold.state)[0] == "alive", "the second cold start", 180)  # fmt: skip
    new = podman("inspect", "--format", "{{.Id}}", name).stdout.strip()
    assert new and new != old and records(cold)["postdoc"]["restarts"] == 0
    assert podman("ps", "--format", "{{.Names}}").stdout.split().count(name) == 1
    attach = [sys.executable, "-m", "autoresearch.lab_manager", "attach", str(cold.private), "postdoc"]  # fmt: skip
    owner = subprocess.Popen(["script", "-qec", shlex.join(attach), "/dev/null"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, env={**os.environ, "TERM": "xterm"})  # fmt: skip
    try:
        owner.stdin.write(b"owner-was-here")
        owner.stdin.flush()
        wait_for(lambda: "owner-was-here" in run_tmux(cold.sockets, "capture-pane", "-p", "-t", f"={name}:").stdout, "the owner's typing in the postdoc's pane")  # fmt: skip
        assert run_tmux(cold.sockets, "list-clients", "-t", f"={name}").stdout.strip()
        run_tmux(cold.sockets, "detach-client", "-s", f"={name}")
        assert owner.wait(30) == 0
    finally:
        owner.stdin.close()
        owner.kill()
        owner.wait()
    assert run_tmux(cold.sockets, "list-clients", "-t", f"={name}").stdout == ""
    assert podman("ps", "--format", "{{.Names}}").stdout.split().count(name) == 1
    stop_serve(cold)
    second.wait(30)


def test_start_again_after_the_real_serve_was_killed_in_its_tmux_session(cold):
    """Real tmux keeps the dead ``<lab>--serve`` pane (remain-on-exit); the next ``start`` must replace it."""
    cold.sockets = start(cold.private, base=cold.holder)
    pid = serve_pid(cold)
    os.kill(pid, signal.SIGKILL)
    wait_for(
        lambda: gone(pid) and not servers(cold), "serve and its servers to die", 30
    )
    dead = run_tmux(
        cold.sockets, "list-panes", "-t", "=test-lab--serve:", "-F", "#{pane_dead}"
    )
    assert dead.stdout.strip() == "1"  # the session outlived its command
    assert start(cold.private, base=cold.holder) == cold.sockets
    assert serve_pid(cold) != pid and lock_status(cold.state)[0] == "alive"
    stop_serve(cold)


def servers(lab) -> list[int]:
    """Pids of the_lab.api servers on this lab's sockets (a process may end while ``/proc`` is read)."""
    found = []
    for path in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            text = path.read_bytes()
        except OSError:
            continue
        if b"the_lab.app:app" in text and str(lab.holder).encode() in text:
            found.append(int(path.parent.name))
    return found
