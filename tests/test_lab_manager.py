"""Tests of the lab manager's lock, sockets folder, servers and cold start (WP9a, proofs S8 and S16).

Units (lock record, sockets folder, configuration, the_lab.api server start) run on their own.
The cold start runs ``serve`` for real as a process with the fake tmux, podman-hpc, claude and
the_lab.api of ``tests/fakes``; ``tests/serve_driver.py`` kills it after a chosen step.
"""

import asyncio
import contextlib
import http.server
import json
import os
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import types
import typing
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

import autoresearch.lab_manager as lab_manager
import httpx
import pytest
import yaml
from autoresearch.agent import lab_name
from autoresearch.backup import BackupError, interrupted_restore
from autoresearch.control import Control
from autoresearch.durable import JsonlLog, read_jsonl
from autoresearch.lab_manager import (
    LabYaml,
    LockHeld,
    SiteYaml,
    check_config_repos,
    choose_sockets,
    claim_lock,
    load_config,
    lock_status,
    process_start,
    release_lock,
    start,
    start_server,
)
from autoresearch.pings import Pinger
from autoresearch.records import recover_notebook
from autoresearch.sessions import ResumeRecord, Sessions
from autoresearch.submission import Settings, SiteSettings
from pydantic import BaseModel, ValidationError

from helpers import (
    ADMIN,
    GIT_IDENTITY,
    SUBMISSION_LAB,
    SUBMISSION_SITE,
    commit_config,
    gone,
    kill_serve,
    make_control,
    make_lab,
    pin_project,
    records,
    run_hook,
    run_serve,
    running_ok,
    serve_pid,
    serving,
    stop_serve,
    wait_for,
)

HERE = Path(__file__).parent
STEPS = range(1, 14)


def finished_pid() -> int:
    """The pid of a process that has ended."""
    child = subprocess.Popen(["true"])
    child.wait()
    return child.pid


def write_lock(state: Path, **fields: object) -> dict:
    """Write ``serve.lock`` of a live process (this one) with some fields changed."""
    record = {"host": socket.gethostname(), "pid": os.getpid(), "process_start": process_start(os.getpid()),
              "started_at": "2026-01-01T00:00:00Z", "sockets": "/tmp/x"} | fields  # fmt: skip
    (state / "serve.lock").write_text(json.dumps(record))
    return record


@pytest.fixture
def short():
    """A folder with a short path (a socket path holds at most 107 bytes; pytest's folders are longer)."""
    path = Path(tempfile.mkdtemp(prefix="ar-s"))
    yield path
    shutil.rmtree(path, ignore_errors=True)


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "state").mkdir()
    return tmp_path / "state"


# --------------------------------------------------------------------------- lock record


def test_a_free_lock_is_claimed_with_this_process(folder):
    record = claim_lock(folder, Path("/tmp/s"))
    on_disk = json.loads((folder / "serve.lock").read_text())
    assert on_disk == record
    assert set(record) == {"host", "pid", "process_start", "started_at", "sockets"}
    assert record["pid"] == os.getpid()
    assert record["host"] == socket.gethostname()
    assert record["process_start"] == process_start(os.getpid())
    assert stat.S_IMODE((folder / "serve.lock").stat().st_mode) == 0o600
    assert lock_status(folder)[0] == "alive"
    assert not list(folder.glob("serve.lock.tmp*"))


@pytest.mark.parametrize("force", [False, True])
def test_a_live_process_of_this_host_is_never_replaced(folder, force):
    claim_lock(folder, Path("/tmp/s"))
    before = (folder / "serve.lock").read_text()
    with pytest.raises(LockHeld, match="runs on this host"):
        claim_lock(folder, Path("/tmp/t"), force_takeover=force)
    assert (folder / "serve.lock").read_text() == before


def test_a_stale_record_is_replaced_without_force(folder):
    write_lock(folder, pid=finished_pid())
    assert lock_status(folder)[0] == "stale"
    record = claim_lock(folder, Path("/tmp/s"))
    assert record["pid"] == os.getpid()
    assert "took_over_from" not in record
    assert lock_status(folder)[0] == "alive"


def test_a_reused_pid_is_stale_because_its_start_time_differs(folder):
    write_lock(folder, process_start=process_start(os.getpid()) + 1)
    assert lock_status(folder)[0] == "stale"
    claim_lock(folder, Path("/tmp/s"))


def test_another_host_needs_force_and_the_old_record_is_kept(folder):
    old = write_lock(folder, host="some-other-node", pid=1)
    assert lock_status(folder)[0] == "other_host"
    with pytest.raises(LockHeld, match="some-other-node"):
        claim_lock(folder, Path("/tmp/s"))
    assert json.loads((folder / "serve.lock").read_text()) == old
    record = claim_lock(folder, Path("/tmp/s"), force_takeover=True)
    assert record["took_over_from"] == old
    assert json.loads((folder / "serve.lock").read_text())["took_over_from"] == old


@pytest.mark.parametrize(
    "text",
    ["", "not json", "[]", "null", "{}", '{"host": "h"}',
     json.dumps({"host": "h", "pid": "1", "process_start": 1, "sockets": "s"}),
     json.dumps({"host": 1, "pid": 1, "process_start": 1, "sockets": "s"}),
     json.dumps({"host": "h", "pid": 1, "process_start": None, "sockets": "s"}),
     json.dumps({"host": "h", "pid": 1, "process_start": 1}), "\0\0\0"],
)  # fmt: skip
@pytest.mark.parametrize("force", [False, True])
def test_a_lock_that_cannot_be_read_stops_everything(folder, text, force):
    (folder / "serve.lock").write_text(text)
    with pytest.raises(LockHeld, match="cannot be read"):
        lock_status(folder)
    with pytest.raises(LockHeld, match="cannot be read"):
        claim_lock(folder, Path("/tmp/s"), force_takeover=force)
    assert (folder / "serve.lock").read_text() == text


def test_a_lock_that_is_a_folder_or_huge_is_refused(folder):
    (folder / "serve.lock").write_bytes(b"{" + b" " * 70000 + b"}")
    with pytest.raises(LockHeld):
        lock_status(folder)


def test_release_removes_only_this_process_record(folder):
    record = claim_lock(folder, Path("/tmp/s"))
    release_lock(folder, record | {"pid": record["pid"] + 1})
    assert (folder / "serve.lock").exists()
    release_lock(folder, record)
    assert not (folder / "serve.lock").exists()
    release_lock(folder, record)  # a second release is harmless
    other = write_lock(folder, host="some-other-node")
    release_lock(folder, other | {"pid": os.getpid()})
    assert (folder / "serve.lock").exists()


def test_racing_threads_make_exactly_one_claim(folder):
    results, barrier = [], threading.Barrier(8)

    def claim(sockets):
        barrier.wait()
        try:
            results.append(claim_lock(folder, Path(f"/tmp/s{sockets}")))
        except LockHeld as error:
            results.append(error)

    threads = [threading.Thread(target=claim, args=(i,)) for i in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sum(isinstance(r, dict) for r in results) == 1
    assert sum(isinstance(r, LockHeld) for r in results) == 7
    assert json.loads((folder / "serve.lock").read_text()) in results


def test_racing_processes_make_exactly_one_claim(folder):
    """Separate processes (as separate ``serve`` are); each that wins keeps the lock until told."""
    code = (
        "import sys, time, pathlib\n"
        "from autoresearch.lab_manager import claim_lock, LockHeld\n"
        "state = pathlib.Path(sys.argv[1])\n"
        "print('ready', flush=True)\n"
        "while not (state / 'go').exists(): time.sleep(0.01)\n"
        "try: claim_lock(state, pathlib.Path('/tmp/s'))\n"
        "except LockHeld: print('lost'); sys.exit()\n"
        "print('won', flush=True)\n"
        "while not (state / 'done').exists(): time.sleep(0.05)\n"
    )  # fmt: skip
    children = [subprocess.Popen([sys.executable, "-c", code, str(folder)], stdout=subprocess.PIPE, text=True) for _ in range(6)]  # fmt: skip
    for child in children:  # every child has imported the package before any may claim
        assert child.stdout.readline().strip() == "ready"
    (folder / "go").touch()
    wait_for(lambda: sum(child.poll() is not None for child in children) == 5, "the five losers to exit", 30)  # fmt: skip
    (folder / "done").touch()
    outcomes = [child.communicate(timeout=30)[0].strip() for child in children]
    assert sorted(outcomes) == ["lost"] * 5 + ["won"]


def test_the_start_time_is_found_whatever_the_process_is_called():
    """``/proc/<pid>/stat`` holds the name in brackets; a name with spaces and ``)`` must not shift the fields."""
    code = (
        "import ctypes, os\n"
        "from autoresearch.lab_manager import process_start\n"
        "before = process_start(os.getpid())\n"
        "ctypes.CDLL(None).prctl(15, b'a) S 1 2 (x', 0, 0, 0)\n"
        "print(before, process_start(os.getpid()))\n"
    )  # fmt: skip
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.split()  # fmt: skip
    assert out[0] == out[1] and int(out[0]) > 0
    assert process_start(finished_pid()) is None


def test_a_process_that_ends_while_its_stat_is_read_counts_as_ended(monkeypatch):
    """Reading ``/proc/<pid>/stat`` of a process that exits meanwhile raises ESRCH (seen in CI)."""

    def vanished(self, *args, **kwargs):
        raise ProcessLookupError(3, "No such process")

    monkeypatch.setattr(Path, "read_text", vanished)
    assert process_start(os.getpid()) is None


def test_a_zombie_counts_as_ended_and_its_lock_is_stale(tmp_path):
    """A killed ``serve`` whose parent has not reaped it yet (CI saw this) must not hold the lock."""
    child = subprocess.Popen(["sleep", "60"])
    try:
        write_lock(tmp_path, pid=child.pid, process_start=process_start(child.pid))
        assert lock_status(tmp_path)[0] == "alive"
        child.kill()  # not waited for: the child stays a zombie
        deadline = time.monotonic() + 10
        while (
            Path(f"/proc/{child.pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
            != "Z"
        ):
            assert time.monotonic() < deadline, "the child did not become a zombie"
            time.sleep(0.01)
        assert process_start(child.pid) is None
        assert lock_status(tmp_path)[0] == "stale"
    finally:
        child.kill()
        child.wait()


# ----------------------------------------------------------------------- sockets folder


def test_a_new_sockets_folder_is_private_and_named_at_random(short):
    path, created = choose_sockets(None, short)
    assert created and path.parent == short
    assert len(path.name) == len("ar-") + 16 and path.name.startswith("ar-")
    assert stat.S_IMODE(path.lstat().st_mode) == 0o700
    again, _ = choose_sockets(None, short)
    assert again != path


def test_a_recorded_folder_is_reused_when_it_is_sound(short):
    recorded = short / "ar-1"
    recorded.mkdir(mode=0o700)
    assert choose_sockets(str(recorded), short) == (recorded, False)


def test_a_recorded_folder_that_is_gone_is_replaced(short):
    path, created = choose_sockets(str(short / "ar-gone"), short)
    assert created and path != short / "ar-gone" and path.is_dir()


@pytest.mark.parametrize("kind", ["mode", "symlink", "file"])
def test_a_recorded_folder_that_is_not_sound_is_refused(short, kind):
    real = short / "real"
    real.mkdir(mode=0o700)
    recorded = short / "ar-1"
    if kind == "mode":
        recorded.mkdir()
        recorded.chmod(0o755)
    elif kind == "symlink":
        recorded.symlink_to(real)
    else:
        recorded.write_text("x")
    with pytest.raises(PermissionError, match="0700"):
        choose_sockets(str(recorded), short)
    assert not [
        p for p in short.iterdir() if p.name.startswith("ar-") and p != recorded
    ]


def test_a_base_that_makes_socket_paths_too_long_is_refused(short):
    base = short / ("d" * 60)
    base.mkdir()
    with pytest.raises(ValueError, match="longer than 107"):
        choose_sockets(None, base)
    assert not list(base.iterdir())


# ------------------------------------------------------------------------- configuration


def test_the_configuration_loads(lab):
    lab.write_config()
    config, site = load_config(lab.private)
    assert config.lab_manager.stop_grace_minutes == 0.02
    assert config.paths.role_dir == lab.root / "roles"
    assert site.containers.podman_scratch == lab.podman
    assert site.slurm_rate == "10/300"


EXAMPLES = Path(__file__).parents[1] / "examples"


def _read_paths(annotation, value, path=""):
    """Return the dotted paths of mapping ``value`` that the pydantic ``annotation`` reads (these models ignore unknown keys)."""
    if (
        isinstance(annotation, type)
        and issubclass(annotation, BaseModel)
        and isinstance(value, dict)
    ):
        fields = annotation.model_fields
        children = {
            k: (fields[k].annotation, v) for k, v in value.items() if k in fields
        }
    elif typing.get_origin(annotation) is dict and isinstance(value, dict):
        children = {k: (typing.get_args(annotation)[1], v) for k, v in value.items()}
    elif typing.get_origin(annotation) in (typing.Union, types.UnionType):
        return set().union(
            *(_read_paths(a, value, path) for a in typing.get_args(annotation))
        )
    else:
        return set()
    return {
        p
        for k, (a, v) in children.items()
        for p in {f"{path}{k}", *_read_paths(a, v, f"{path}{k}.")}
    }


def _paths(value, path=""):
    """Return the dotted paths of every key of a nested mapping."""
    return {
        p
        for k, v in value.items()
        for p in {
            f"{path}{k}",
            *(_paths(v, f"{path}{k}.") if isinstance(v, dict) else ()),
        }
    }


def test_the_example_files_load_through_the_real_models(tmp_path):
    """``examples/lab.yaml`` and ``examples/site.yaml`` (the setup page tells a reader to copy them) fill, load, validate and commit as a lab does, and every key in them is read."""
    pa, sa = tmp_path / "pa", tmp_path / "sa"
    private, sites = pa / "private" / "my-lab", pa / "private" / "sites"
    fill = {
        "pa": pa, "sa": sa, "lab": "my-lab", "gpu-allocation": "acct", "job-python": sa / "python" / "bin" / "python3.12",
        "your address": "me@lbl.gov", "backup-folder": tmp_path / "backups" / "my-lab", "project-repo": tmp_path / "project",
        "evaluator-path": "pkg/score.py", "evaluator-commit": "a" * 40, "case-set": "cases-1", "template-name": "main",
        "package": "pkg", "trial-digest": "b" * 64, "hydra-key": "train.lr", "seconds-per-step": 0.05,
        "agent-digest": "c" * 64, "project-node-hours": 50, "measure-name": "error",
    }  # fmt: skip
    text = {n: re.sub(r"<([a-z][^>]*)>", lambda m: str(fill[m[1]]), (EXAMPLES / f"{n}.yaml").read_text()) for n in ("lab", "site")}  # fmt: skip
    private.mkdir(parents=True)
    sites.mkdir()
    (private / "lab.yaml").write_text(text["lab"])
    (sites / "perlmutter.yaml").write_text(text["site"])
    raw, site_raw = yaml.safe_load(text["lab"]), yaml.safe_load(text["site"])

    lab, site = load_config(private)
    settings, site_settings = (
        Settings.model_validate(raw),
        SiteSettings.model_validate(site_raw),
    )
    assert (
        lab.lab["site"] == site_settings.site
        and site_settings.site in settings.budget.project
    )
    for agent in ("postdoc", "student1-g1"):
        assert lab.agents.model_for(agent).model == "claude-sonnet-5-5"
    assert lab.students.count == 2 and settings.acceptance.delta is None
    # The pings section and the mail section make a working pinger (the check serve makes before any agent starts).
    Pinger(lab.pings, "my-lab", JsonlLog(tmp_path / "events.jsonl"), sendmail=str(site.mail.sendmail), mail_owner=site.mail.owner)  # fmt: skip
    # Every key of both files is read: a renamed or removed key must change the example. Only
    # `project.repo` has no model; `make_lab_folders` reads it from the raw file.
    for data, models in (
        (raw, (LabYaml, Settings)),
        (site_raw, (SiteYaml, SiteSettings)),
    ):
        assert _paths(data) - set().union(*(_read_paths(m, data) for m in models)) <= {
            "project.repo"
        }
    # The layout the setup page describes: the lab's .gitignore and both repositories committed.
    commit_config(SimpleNamespace(private=private))
    check_config_repos(private, lab.paths.site_file)


@pytest.mark.parametrize("inside", ["private", "site"])
def test_a_configuration_folder_inside_another_repository_is_refused_as_not_a_repository(
    tmp_path, inside
):
    """``git`` must not answer for the repository above: each folder must be the top of its own repository."""
    outer = tmp_path / "outer"
    (outer / "folder").mkdir(parents=True)
    own = tmp_path / "own"
    own.mkdir()
    (own / ".gitignore").write_text("backups/\nstate/\nsecrets/\nlogin_node.txt\n")
    (outer / "folder" / ".gitignore").write_text((own / ".gitignore").read_text())
    for repo in (outer, own):
        for args in (
            ["init", "-q", "-b", "main"],
            ["add", "-A"],
            ["commit", "-qm", "c", "--allow-empty"],
        ):
            subprocess.run(
                ["git", "-C", repo, *args],
                check=True,
                env={**os.environ, **GIT_IDENTITY},
            )
    private, site = (
        (outer / "folder", own) if inside == "private" else (own, outer / "folder")
    )
    sentence = "must be the top folder of its own git repository, whose .gitignore lists" if inside == "private" else "git status failed in .*, which must be the top folder of its own git repository"  # fmt: skip
    with pytest.raises(ValueError, match=sentence):
        check_config_repos(private, site / "perlmutter.yaml")


def test_the_hooks_and_role_folders_default_to_the_public_repository(lab):
    lab.write_config()
    _edit(lab, lambda d: [d["paths"].pop(key) for key in ("hooks_dir", "role_dir")])
    paths = load_config(lab.private)[0].paths
    assert (paths.hooks_dir, paths.role_dir) == (lab_manager.PUBLIC_REPO / "hooks", lab_manager.PUBLIC_REPO / "roles")  # fmt: skip


def _edit(lab, change):
    path = lab.private / "lab.yaml"
    data = yaml.safe_load(path.read_text())
    change(data)
    path.write_text(yaml.safe_dump(data))
    commit_config(
        lab
    )  # serve and reload refuse uncommitted configuration (spec Section 2.1)


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d["lab"].update(instance="other"),
        lambda d: d["paths"].pop("scratch"),
        lambda d: d["paths"].update(scratch="relative/path"),
        lambda d: d["lab_manager"].update(admission_min_free_gib=-1),
        lambda d: d["lab_manager"].update(stop_grace_minutes=0),
        lambda d: d["lab_manager"].update(mystery=1),
        lambda d: d.pop("agents"),
        lambda d: d["agents"].update(image=3),
        lambda d: d["agents"].update(supported_models=["claude-opus-5-5"]),  # S9: the profile's models are not supported
    ],
    ids=["instance", "no-scratch", "relative", "negative-memory", "zero-grace", "unknown-key", "no-agents", "image-type", "unsupported-model"],
)  # fmt: skip
def test_a_bad_configuration_is_refused_before_anything_starts(lab, change):
    lab.write_config()
    _edit(lab, change)
    with pytest.raises(ValueError):
        load_config(lab.private)
    with pytest.raises(ValueError):
        start(lab.private, base=lab.holder)
    assert not [p for p in lab.holder.iterdir() if p.name.startswith("ar-")]
    assert not lab.tmux_sessions()


def test_phase_2_needs_a_model_for_every_checker_role(lab):
    """A checker starts only after its assignment is made: a role without a model must be refused at load, not then."""
    lab.write_config()

    def without_reviewer(d):
        d["lab"]["phase"] = 2
        d["agents"]["profiles"][d["agents"].get("profile", "testing")].pop("reviewer")

    _edit(lab, without_reviewer)
    with pytest.raises(
        ValueError, match=r"needs a model for every checker role.*reviewer"
    ):
        load_config(lab.private)
    _edit(lab, lambda d: d["agents"].setdefault("overrides", {}).update(reviewer={"model": "claude-sonnet-5-5", "effort": "low"}))  # fmt: skip
    assert (
        load_config(lab.private)[0].lab["phase"] == 2
    )  # an override names the role's model too
    _edit(lab, lambda d: d["lab"].update(phase=1) or d["agents"].pop("overrides"))
    assert load_config(lab.private)[0].lab["phase"] == 1  # phase 1 needs no checker


# ----------------------------------------------------------------------- the_lab.api server


def server_args(lab, name="thelab"):
    return (name, lab.bin / "the_lab_python", lab.scratch / "project", lab.sockets, lab.scratch / "servers" / name, ADMIN, "10/300")  # fmt: skip


def test_the_server_gets_a_built_environment(lab, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "must-not-reach-the-server")
    monkeypatch.setenv("SOME_OTHER_SECRET", "nor-this")
    server = start_server(*server_args(lab))
    try:
        env = json.loads((lab.scratch / "servers" / "thelab" / "env.json").read_text())
        env.pop(
            "LC_CTYPE", None
        )  # added by the fake's Python itself (PEP 538), not by the lab manager
    finally:
        server.terminate()
        server.wait(30)
    assert env == {
        "PATH": "/usr/bin:/bin", "HOME": str(lab.scratch / "servers" / "thelab"),
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_AUTHOR_NAME": "lab", "GIT_AUTHOR_EMAIL": "lab@localhost",
        "GIT_COMMITTER_NAME": "lab", "GIT_COMMITTER_EMAIL": "lab@localhost",
        "THE_LAB_SLURM_RATE": "10/300", "THE_LAB_SLURM_RATE_FILE": str(lab.sockets / "slurm_rate.log"),
        "THE_LAB_REPO": str(lab.scratch / "project"), "THE_LAB_USER": ADMIN[0], "THE_LAB_PASSWORD": ADMIN[1],
    }  # fmt: skip
    assert stat.S_IMODE((lab.scratch / "servers" / "thelab").stat().st_mode) == 0o700


def test_a_server_is_reachable_on_its_socket_only(lab):
    server = start_server(*server_args(lab))
    try:
        client = httpx.Client(transport=httpx.HTTPTransport(uds=str(lab.sockets / "thelab.sock")), base_url="http://t", auth=ADMIN)  # fmt: skip
        assert (
            client.post("/api/v1/agents/register", json={"role": "student"}).status_code
            == 200
        )
        assert httpx.Client(transport=httpx.HTTPTransport(uds=str(lab.sockets / "thelab.sock")), base_url="http://t").get("/openapi.json").status_code == 401  # fmt: skip
    finally:
        server.terminate()
        server.wait(30)


def test_a_leftover_socket_file_is_replaced(lab):
    stale = lab.sockets / "thelab.sock"
    with socket.socket(socket.AF_UNIX) as leftover:
        leftover.bind(str(stale))  # nothing listens: a file left by a killed server
    server = start_server(*server_args(lab))
    server.terminate()
    server.wait(30)


def test_a_socket_that_something_listens_on_is_refused(lab):
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(str(lab.sockets / "thelab.sock"))
        listener.listen()
        with pytest.raises(RuntimeError, match="already listens"):
            start_server(*server_args(lab))
        assert (lab.sockets / "thelab.sock").exists()


def test_a_server_that_exits_is_reported_with_its_log(lab):
    broken = lab.bin / "broken"
    broken.write_text(
        f"#!{sys.executable}\nimport sys; print('boom', file=sys.stderr); sys.exit(3)\n"
    )
    broken.chmod(0o755)
    args = (*server_args(lab)[:1], broken, *server_args(lab)[2:])
    with pytest.raises(RuntimeError, match=r"server\.log"):
        start_server(*args)
    assert "boom" in (lab.scratch / "servers" / "thelab" / "server.log").read_text()


def test_servers_die_when_the_lab_manager_is_killed(lab):
    code = (
        "import sys, time, pathlib\n"
        "from autoresearch.lab_manager import start_server\n"
        "a = sys.argv\n"
        "s = start_server('thelab', pathlib.Path(a[1]), pathlib.Path(a[2]), pathlib.Path(a[3]), pathlib.Path(a[4]), ('u', 'p'), '10/300')\n"
        "print(s.pid, flush=True); time.sleep(60)\n"
    )  # fmt: skip
    parent = subprocess.Popen([sys.executable, "-c", code, str(lab.bin / "the_lab_python"), str(lab.scratch / "project"), str(lab.sockets), str(lab.scratch / "servers" / "thelab")], stdout=subprocess.PIPE, text=True)  # fmt: skip
    pid = int(parent.stdout.readline())
    assert not gone(pid)
    parent.kill()
    parent.wait()
    parent.stdout.close()
    wait_for(lambda: gone(pid), "the server to die with its parent", 10)


# ---------------------------------------------------------------------------- cold start


@pytest.mark.parametrize("kill_after", STEPS)
def test_a_crash_after_any_cold_start_step_is_recovered_by_start(lab, kill_after):
    """Proof S16: kill ``serve`` after step N; ``autoresearch start`` brings the lab back and nothing is lost or doubled."""
    make_lab(lab, "postdoc")
    first = run_serve(lab, kill_after)
    assert first.wait(60) == -signal.SIGKILL, (lab.root / "driver.err").read_text()
    assert (lab.sockets / "step").read_text() == str(kill_after)
    wait_for(lambda: not any(lab.sockets.glob("thelab*.sock")) or all(_nobody_listens(p) for p in lab.sockets.glob("thelab*.sock")), "the servers to die", 10)  # fmt: skip
    if kill_after >= 2:
        assert lock_status(lab.state)[0] == "stale"
    sockets = start(lab.private, base=lab.holder)
    assert (sockets == lab.sockets) == (
        kill_after >= 2
    )  # a stale record's folder is reused; before step 2 there is none
    lab.sockets = sockets
    running_ok(lab, "postdoc")
    assert lock_status(lab.state)[0] == "alive"
    assert len(lab.tmux_sessions()) == 2  # the agent and serve, never two of either
    assert not list(lab.state.glob("serve.lock.tmp*"))
    ResumeRecord.model_validate(records(lab)["postdoc"], strict=True)
    stop_serve(lab)
    assert lab.containers() == [
        "test-lab--postdoc"
    ]  # agent sessions outlive a clean stop of serve


def _nobody_listens(path: Path) -> bool:
    with socket.socket(socket.AF_UNIX) as probe:
        return probe.connect_ex(str(path)) != 0


def test_a_crash_with_agents_running_ends_and_resumes_them(lab):
    """The agents of the dead ``serve`` are still in tmux; the next cold start ends them and resumes the same sessions."""
    make_lab(lab, "postdoc", "student1-g1")
    first = run_serve(lab)
    wait_for(lambda: (lab.sockets / "step").exists() and (lab.sockets / "step").read_text() == "13", "the first cold start", timeout=120)  # fmt: skip
    running_ok(lab, "postdoc", "student1-g1")
    sessions = {a: records(lab)[a]["session_id"] for a in ("postdoc", "student1-g1")}
    wait_for(lambda: all((lab.scratch / "agents" / a / "home" / "claude_run.json").exists() for a in sessions), "claude", timeout=120)  # fmt: skip
    old_containers = {n: lab.container(n)["pid"] for n in lab.containers()}
    os.killpg(first.pid, signal.SIGKILL)
    first.wait()
    wait_for(lambda: all(_nobody_listens(p) for p in lab.sockets.glob("thelab*.sock")), "servers to die", timeout=60)  # fmt: skip
    start(lab.private, base=lab.holder)
    names = [f"test-lab--{a}" for a in sessions]

    def new_pid(name):
        with contextlib.suppress(
            FileNotFoundError
        ):  # the old container, ended by the cold start between ``containers()`` and the read
            return lab.container(name)["pid"]

    wait_for(lambda: all(new_pid(n) not in (None, old_containers[n]) for n in names), "new containers", timeout=120)  # fmt: skip
    running_ok(lab, "postdoc", "student1-g1")
    for agent_id, session in sessions.items():
        assert (
            records(lab)[agent_id]["session_id"] == session
        )  # the same Claude session, resumed
        assert records(lab)[agent_id]["restarts"] >= 1
        assert (
            f"--resume={session}" in lab.container(f"test-lab--{agent_id}")["command"]
        )
    stop_serve(lab)


def test_start_after_serve_was_killed_in_its_tmux_session(lab):
    """The real crash: ``serve`` started by ``start`` dies; remain-on-exit keeps its dead pane."""
    make_lab(lab, "postdoc")
    lab.sockets = start(lab.private, base=lab.holder)
    running_ok(lab, "postdoc")
    pid = kill_serve(lab)
    assert lock_status(lab.state)[0] == "stale"
    assert start(lab.private, base=lab.holder) == lab.sockets
    running_ok(lab, "postdoc")
    assert serve_pid(lab) != pid and len(lab.tmux_sessions()) == 2
    stop_serve(lab)


def test_start_tries_again_when_tmux_server_exits_under_it(lab, monkeypatch):
    """D-114 (deploy of 21 Dec 2026): killing serve's dead session, the server's last, left tmux's server exiting as
    ``new-session`` reached it ("server exited unexpectedly"), and ``start`` gave up. It now tries again; a duplicate does not."""
    import autoresearch.lab_manager as lab_manager

    make_lab(lab, "postdoc")
    real, failures = lab_manager.run_tmux, ["server exited unexpectedly"]

    def flaky(sockets, *args, **kwargs):
        if args[0] == "new-session" and failures:
            raise subprocess.CalledProcessError(1, "tmux", stderr=failures.pop())
        return real(sockets, *args, **kwargs)

    monkeypatch.setattr(lab_manager, "run_tmux", flaky)
    lab.sockets = start(lab.private, base=lab.holder)
    running_ok(lab, "postdoc")
    stop_serve(lab)
    failures.append("duplicate session: test-lab--serve")
    with pytest.raises(LockHeld, match="duplicate session"):
        start(lab.private, base=lab.holder)
    assert not failures  # tried once


def test_a_leftover_env_file_is_removed_by_the_cold_start(lab):
    """A crash between writing an env file and deleting it leaves both secrets in /tmp."""
    make_lab(lab, "postdoc")
    (lab.sockets / "env").mkdir(mode=0o700)
    leftover = lab.sockets / "env" / "student9-g1.env"
    leftover.write_text("CLAUDE_CODE_OAUTH_TOKEN=x\n")
    write_lock(lab.state, pid=finished_pid(), sockets=str(lab.sockets))
    assert start(lab.private, base=lab.holder) == lab.sockets
    running_ok(lab, "postdoc")
    assert not leftover.exists()
    stop_serve(lab)


@pytest.mark.parametrize("problem", ["mode", "link", "no_colon", "two_lines"])
def test_serve_refuses_an_admin_login_that_is_not_a_private_one_line_file(
    lab, monkeypatch, problem
):
    make_lab(lab)
    path = lab.private / "secrets" / "thelab_admin"
    if problem == "mode":
        path.chmod(0o644)
    elif problem == "link":
        real = lab.root / "elsewhere"
        real.write_text("admin:pw\n")
        real.chmod(0o600)
        path.unlink()
        path.symlink_to(real)
    else:
        path.write_text("adminpw\n" if problem == "no_colon" else "admin:pw\nmore\n")
    monkeypatch.setattr(lab_manager, "START_TIMEOUT_S", 20.0)
    with pytest.raises(LockHeld, match="did not claim"):
        start(lab.private, base=lab.holder)
    assert not (lab.state / "serve.lock").exists()


def test_start_records_its_login_node_for_the_owner(lab):
    """C-55 (owner, 14 Dec 2026): the owner finds the node of a lab in ``<private>/login_node.txt``, readable only by him."""
    make_lab(lab)
    lab.sockets = start(lab.private, base=lab.holder)
    note = lab.private / "login_node.txt"
    text = note.read_text()
    assert f"ssh {socket.gethostname()}" in text
    assert f"ssh -L 8765:{lab.sockets}/console.sock {socket.gethostname()}" in text
    assert stat.S_IMODE(note.stat().st_mode) & 0o077 == 0
    stop_serve(lab)


def test_start_refuses_while_a_lab_manager_runs(lab):
    make_lab(lab, "postdoc")
    lab.sockets = start(lab.private, base=lab.holder)
    before = (lab.state / "serve.lock").read_text()
    with pytest.raises(LockHeld, match="runs on this host"):
        start(lab.private, base=lab.holder)
    assert (lab.state / "serve.lock").read_text() == before
    assert sorted(p.name for p in lab.holder.iterdir()) == sorted(
        ["main", lab.sockets.name]
    )
    stop_serve(lab)


@pytest.mark.parametrize("zero_agents", [True, False])
def test_two_starts_at_once_make_one_lab_manager(lab, zero_agents):
    make_lab(lab, *([] if zero_agents else ["postdoc"]))
    outcomes, barrier = [], threading.Barrier(2)

    def go():
        barrier.wait()
        try:
            outcomes.append(start(lab.private, base=lab.holder))
        except LockHeld as error:
            outcomes.append(error)

    threads = [threading.Thread(target=go) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    winners = [o for o in outcomes if isinstance(o, Path)]
    assert len(winners) == 1 and sum(isinstance(o, LockHeld) for o in outcomes) == 1, (
        outcomes
    )
    assert lock_status(lab.state)[1]["sockets"] == str(winners[0])
    folders = [p for p in lab.holder.iterdir() if p.name.startswith("ar-")]
    assert folders == winners  # the loser removed the folder it made
    stop_serve(lab)


def test_a_stale_record_of_this_host_is_taken_over_without_force(lab):
    make_lab(lab)
    write_lock(lab.state, pid=finished_pid(), sockets=str(lab.sockets))
    assert start(lab.private, base=lab.holder) == lab.sockets
    assert lock_status(lab.state)[0] == "alive"
    stop_serve(lab)


def test_a_lock_of_another_host_needs_force_takeover_and_is_kept_in_the_record(lab):
    make_lab(lab, "postdoc")
    old = write_lock(lab.state, host="some-other-node", pid=1, sockets="/tmp/not-ours")
    with pytest.raises(LockHeld, match="some-other-node"):
        start(lab.private, base=lab.holder)
    assert json.loads((lab.state / "serve.lock").read_text()) == old
    assert not [p for p in lab.holder.iterdir() if p.name.startswith("ar-")]
    sockets = start(lab.private, force_takeover=True, base=lab.holder)
    assert sockets != Path("/tmp/not-ours") and sockets.parent == lab.holder
    new = json.loads((lab.state / "serve.lock").read_text())
    assert new["took_over_from"] == old and new["host"] == socket.gethostname()
    running_ok(lab, "postdoc")
    lab.sockets = sockets
    stop_serve(lab)


def test_a_serve_that_fails_leaves_nothing_behind(lab, monkeypatch):
    make_lab(lab)
    (lab.state / "serve.lock").write_text("garbage")
    with pytest.raises(LockHeld, match="cannot be read"):
        start(lab.private, base=lab.holder)
    (lab.state / "serve.lock").unlink()
    (lab.private / "secrets" / "thelab_admin").chmod(
        0o644
    )  # serve fails after the folder is made
    monkeypatch.setattr(lab_manager, "START_TIMEOUT_S", 20.0)
    with pytest.raises(LockHeld, match="did not claim"):
        start(lab.private, base=lab.holder)
    assert not [p for p in lab.holder.iterdir() if p.name.startswith("ar-")]
    assert not (lab.state / "serve.lock").exists()


def test_serve_stops_cleanly_on_sigterm_and_leaves_the_agents_running(lab):
    make_lab(lab, "postdoc")
    sockets = start(lab.private, base=lab.holder)
    lab.sockets = sockets
    running_ok(lab, "postdoc")
    wait_for(
        lambda: len(list((sockets / "agents").glob("*/proxy.sock"))) == 1,
        "the proxy socket",
    )
    servers = [
        p
        for p in lab.processes()
        if "uvicorn" in Path(f"/proc/{p}/cmdline").read_text()
    ]
    assert len(servers) == 2
    stop_serve(lab)
    assert all(gone(p) for p in servers)
    assert lab.containers() == ["test-lab--postdoc"]
    assert records(lab)["postdoc"]["state"] == "running"
    assert stat.S_IMODE(sockets.stat().st_mode) == 0o700


def test_no_network_port_is_opened_by_the_cold_start(lab):
    make_lab(lab, "postdoc")
    lab.sockets = start(lab.private, base=lab.holder)
    running_ok(lab, "postdoc")
    pids = [serve_pid(lab), *[p for p in lab.processes() if "uvicorn" in Path(f"/proc/{p}/cmdline").read_text()]]  # fmt: skip
    inodes = {line.split()[9] for name in ("tcp", "tcp6") for line in Path(f"/proc/net/{name}").read_text().splitlines()[1:] if line.split()[3] == "0A"}  # fmt: skip
    for pid in pids:
        held = set()
        for fd in os.listdir(f"/proc/{pid}/fd"):
            try:
                held.add(os.readlink(f"/proc/{pid}/fd/{fd}"))
            except FileNotFoundError:  # closed between the listing and the read (CI, 28 Dec 2026): a listening socket stays open
                pass
        assert not {f"socket:[{i}]" for i in inodes} & held
    stop_serve(lab)


# ------------------------------------------------------- the catch-up route and its hook


def proxy_client(lab, agent_id="postdoc", token=None) -> httpx.Client:
    token = (
        token or (lab.state / "agents" / agent_id / "proxy_token").read_text().strip()
    )
    return httpx.Client(
        transport=httpx.HTTPTransport(uds=str(lab.sockets / "agents" / agent_id / "proxy.sock")),
        base_url="http://proxy", auth=(agent_id, token),
    )  # fmt: skip


def test_the_catch_up_route_answers_only_the_resume_hook(lab):
    make_lab(lab, "postdoc")
    lab.sockets = start(lab.private, base=lab.holder)
    wait_for(
        lambda: serving(lab.sockets / "agents" / "postdoc" / "proxy.sock"),
        "the proxy",
    )
    with proxy_client(lab) as client:
        reply = client.get("/lab/v1/hooks/session_start")
        assert reply.status_code == 200
        text = reply.json()["text"]
        assert text and len(text.encode()) <= 8192 and "lab_state" in text
        assert client.post("/lab/v1/hooks/session_start", json={}).status_code == 405
        assert client.get("/lab/v1/hooks/compact").status_code == 404
        assert client.get("/lab/v1/nothing").status_code == 404
    with proxy_client(lab, token="wrong-token") as client:  # noqa: S106
        assert client.get("/lab/v1/hooks/session_start").status_code == 403
    stop_serve(lab)


def test_five_attack_refusals_at_the_proxy_pause_the_agent_through_serves_monitor(lab):
    """Revision 5, R5-1: ``serve`` passes the refusal monitor to the proxy, so refusals are counted and an attacker is paused."""
    make_lab(lab, "postdoc")
    config = yaml.safe_load((lab.private / "lab.yaml").read_text())
    quiet = {"normal": [], "urgent": []}
    reached = {
        "normal": [],
        "urgent": ["slack"],
    }  # D-160: the owner must be reachable; the webhook is a closed loopback port, so every send fails quietly and the journal still holds the events
    config["pings"] = {
        "slack": True,
        "audiences": {"professor": quiet, "owner": reached},
        "attack_refusals_pause": 5,
    }
    (lab.private / "secrets").mkdir(exist_ok=True)
    (lab.private / "secrets" / "slack_webhook").write_text("http://127.0.0.1:9/hook\n")
    (lab.private / "secrets" / "slack_webhook").chmod(0o600)
    (lab.private / "lab.yaml").write_text(yaml.safe_dump(config))
    commit_config(lab)
    lab.sockets = start(lab.private, base=lab.holder)
    running_ok(lab, "postdoc")
    with proxy_client(lab, token="wrong-token") as client:  # noqa: S106
        assert [
            client.get("/lab/v1/hooks/session_start").status_code for _ in range(5)
        ] == [403] * 5
    wait_for(lambda: records(lab)["postdoc"]["state"] == "paused", "the pause")
    journal = [
        (e["event"], e["data"].get("rule"))
        for e in read_jsonl(lab.state / "events.jsonl")
    ]
    assert (
        journal.count(("security.refused", "auth")) == 5
        and ("agent.paused", None) in journal
    )
    stop_serve(lab)


class _Lab(http.server.BaseHTTPRequestHandler):
    seen: ClassVar[list] = []
    status = 200
    text = "catch up: call lab_state"

    def do_GET(self):
        self.seen.append((self.path, self.headers.get("Authorization")))
        data = json.dumps({"text": self.text}, ensure_ascii=False).encode()
        self.send_response(self.status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@pytest.fixture
def loopback():
    _Lab.seen, _Lab.status, _Lab.text = [], 200, "catch up: call lab_state"
    server = http.server.HTTPServer(("127.0.0.1", 0), _Lab)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def test_the_hook_prints_the_catch_up_for_a_resume(loopback):
    done = run_hook(loopback, json.dumps({"source": "resume", "session_id": "x"}))
    assert (done.returncode, done.stdout, done.stderr) == (
        0,
        "catch up: call lab_state",
        "",
    )
    import base64

    assert _Lab.seen == [
        (
            "/lab/v1/hooks/session_start",
            "Basic " + base64.b64encode(b"postdoc:pw").decode(),
        )
    ]


def test_the_hook_prints_a_full_size_catch_up_whatever_json_makes_of_it(loopback):
    """8 KiB of text (the route's cap) can be six times longer as JSON (control characters)."""
    _Lab.text = "\x01" * 4096 + '"\n' * 2048
    assert len(_Lab.text.encode()) == 8192
    done = run_hook(loopback, '{"source": "resume"}')
    assert (done.returncode, done.stdout, done.stderr) == (0, _Lab.text, "")


@pytest.mark.parametrize("source", ["startup", "clear", ""])
def test_the_hook_is_silent_and_makes_no_request_for_other_sources(loopback, source):
    done = run_hook(loopback, json.dumps({"source": source}))
    assert (done.returncode, done.stdout) == (0, "")
    assert _Lab.seen == []


def test_the_hook_asks_for_the_compact_text_after_a_compaction(loopback):
    done = run_hook(loopback, json.dumps({"source": "compact"}))
    assert (done.returncode, done.stdout, done.stderr) == (
        0,
        "catch up: call lab_state",
        "",
    )
    assert [path for path, _ in _Lab.seen] == ["/lab/v1/hooks/session_start_compact"]


@pytest.mark.parametrize("stdin", ["", "not json", "[]", "null", "42"])
def test_the_hook_survives_bad_input(loopback, stdin):
    done = run_hook(loopback, stdin)
    assert (done.returncode, done.stdout) == (0, "") and _Lab.seen == []


def test_the_hook_survives_an_error_reply_and_a_dead_lab(loopback):
    _Lab.status = 500
    done = run_hook(loopback, '{"source": "resume"}')
    assert (done.returncode, done.stdout) == (0, "") and "500" in done.stderr
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        dead = f"http://127.0.0.1:{free.getsockname()[1]}"
    done = run_hook(dead, '{"source": "resume"}')
    assert (done.returncode, done.stdout) == (0, "") and done.stderr
    done = run_hook("not a url", '{"source": "resume"}')
    assert (done.returncode, done.stdout) == (0, "")


# ------------------------------------------------------------------------------ command


def test_the_command_line(monkeypatch, tmp_path, capsys):
    tmp_path /= "lab"  # the attach hint names the session ``lab--serve``, so the folder must be a valid lab name
    tmp_path.mkdir()
    calls = []
    monkeypatch.setattr(
        lab_manager,
        "start",
        lambda private, **kw: calls.append(("start", private, kw)) or Path("/s"),
    )
    monkeypatch.setattr(lab_manager, "serve", lambda private, sockets, **kw: calls.append(("serve", private, sockets, kw)) or _done())  # fmt: skip
    lab_manager.main(["start", str(tmp_path), "--force-takeover"])
    assert calls[-1] == ("start", tmp_path.resolve(), {"force_takeover": True})
    assert "lab manager started" in capsys.readouterr().out
    lab_manager.main(["start", str(tmp_path)])
    assert calls[-1][2] == {"force_takeover": False}
    lab_manager.main(["serve", str(tmp_path), "--sockets", "/s"])
    assert calls[-1] == (
        "serve",
        tmp_path.resolve(),
        Path("/s"),
        {"force_takeover": False},
    )
    for bad in (
        [],
        ["stop"],
        ["serve", str(tmp_path)],
        ["start"],
        ["start", str(tmp_path), "--nope"],
    ):
        with pytest.raises(SystemExit) as error:
            lab_manager.main(bad)
        assert error.value.code == 2


async def _done():
    return None


# --------------------------------------------------------------------- names (package 9c)


@pytest.mark.parametrize(
    "name", ["lab", "a", "a1", "my-lab", "a-b-c", "0lab", "7-8", "x" * 40]
)
def test_a_lab_name_is_lowercase_words_joined_by_single_hyphens(name):
    assert lab_name(name, "serve") == f"{name}--serve"


@pytest.mark.parametrize(
    "name",
    ["", "-", "-a", "a-", "a--b", "A", "a_b", "a b", "a.b", "a/b", "ä", "a\n", "a-\n"],
)
def test_a_lab_name_that_could_collide_or_confuse_tmux_or_podman_is_refused(name):
    with pytest.raises(ValueError):
        lab_name(name, "serve")


@pytest.mark.parametrize(
    "suffix", ["", "-x", "a--b", "a b", "a:b", "1abc", "student1-g1\n"]
)
def test_a_suffix_must_start_with_a_letter_and_not_hold_two_hyphens(suffix):
    with pytest.raises(ValueError):
        lab_name("lab", suffix)


@pytest.mark.parametrize(
    "suffix",
    [
        "serve",
        "postdoc",
        "student1-g1",
        "scorer-trial-0000001",
        "fetch-student1-g1",
        "skeptic-RP-001",
    ],
)
def test_every_suffix_the_lab_uses_is_accepted(suffix):
    assert lab_name("lab", suffix) == f"lab--{suffix}"


def test_two_labs_of_one_owner_never_share_a_name():
    """``--`` cannot occur in a lab name, so ``a--b`` can only be lab ``a`` and suffix ``b``."""
    names = {lab_name(a, s) for a in ("a", "a-b") for s in ("b-c", "c")}
    assert len(names) == 4


@pytest.mark.parametrize(
    "instance", ["bad--lab", "-bad", "bad-", "Bad", "bad_lab", "bad lab"]
)
def test_a_lab_instance_that_is_not_a_valid_name_is_refused_at_load(lab, instance):
    lab.write_config()
    other = (
        lab.private.parent / instance
    )  # the folder is named as the instance, so only the name rule can refuse it
    shutil.copytree(lab.private, other)
    data = yaml.safe_load((other / "lab.yaml").read_text())
    data["lab"]["instance"] = instance
    (other / "lab.yaml").write_text(yaml.safe_dump(data))
    with pytest.raises(ValueError, match=r"lab name|instance|pattern|string"):
        load_config(other)


def test_the_private_folder_must_be_named_as_the_instance(lab):
    lab.write_config()
    moved = lab.private.parent / "other-name"
    shutil.copytree(lab.private, moved)  # lab.yaml still says test-lab
    with pytest.raises(ValueError, match="test-lab"):
        load_config(moved)


def test_the_serve_session_is_named_after_the_lab(lab):
    make_lab(lab, "postdoc")
    lab.sockets = start(lab.private, base=lab.holder)
    running_ok(lab, "postdoc")
    assert sorted(lab.tmux_sessions()) == ["test-lab--postdoc", "test-lab--serve"]
    stop_serve(lab)


# ------------------------------------------------------ the Claude token is checked before the lock


@pytest.mark.parametrize("problem", ["mode", "link", "missing"])
def test_serve_refuses_a_bad_claude_token_file_before_it_takes_the_lock(lab, problem):
    make_lab(lab, "postdoc")
    path = lab.token_file
    if problem == "mode":
        path.chmod(0o644)
    elif problem == "link":
        real = lab.root / "elsewhere"
        real.write_text("token\n")
        real.chmod(0o600)
        path.unlink()
        path.symlink_to(real)
    else:
        path.unlink()
    sockets, _ = choose_sockets(None, lab.holder)
    expected = FileNotFoundError if problem == "missing" else ValueError
    with pytest.raises(expected):
        asyncio.run(lab_manager.serve(lab.private, sockets))
    assert not (
        lab.state / "serve.lock"
    ).exists()  # refused before the lock, so there is nothing to release
    assert not lab.tmux_sessions() and not lab.containers()


# --------------------------------------------------------------- start after an interrupted restore


def write_restore_record(lab, stamp, **fields):
    (lab.private / "backups").mkdir(mode=0o700, exist_ok=True)  # as backup() makes it
    folder = lab.private / "backups" / "lost" / stamp
    folder.mkdir(parents=True)
    record = {
        "backup": "2026-12-01",
        "started_at": stamp,
        "lost_folder": str(folder),
        "scope": "all",
        "completed": False,
    }
    (folder / "record.json").write_text(json.dumps({**record, **fields}))
    return folder


def test_no_restore_folder_means_no_interrupted_restore(tmp_path):
    assert interrupted_restore(tmp_path / "backups") is None
    (tmp_path / "backups" / "lost").mkdir(parents=True)
    assert interrupted_restore(tmp_path / "backups") is None


def test_a_restore_that_finished_is_not_interrupted(lab):
    write_restore_record(lab, "20261201T000000Z", completed=True)
    assert interrupted_restore(lab.private / "backups") is None


def test_the_newest_record_decides(lab):
    write_restore_record(lab, "20261201T000000Z")  # an old one that never finished
    write_restore_record(lab, "20261202T000000Z", completed=True)
    assert interrupted_restore(lab.private / "backups") is None
    write_restore_record(lab, "20261203T000000Z")
    assert (
        interrupted_restore(lab.private / "backups")["started_at"] == "20261203T000000Z"
    )


def test_a_newer_folder_without_a_record_is_skipped(lab):
    write_restore_record(lab, "20261201T000000Z")
    (
        lab.private / "backups" / "lost" / "20261209T000000Z"
    ).mkdir()  # made just before a crash that changed nothing
    assert (
        interrupted_restore(lab.private / "backups")["started_at"] == "20261201T000000Z"
    )


@pytest.mark.parametrize(
    "text",
    ["", "{", "[]", "null", '{"completed": "no"}', '{"completed": 0}', "{}"],
    ids=["empty", "cut", "list", "null", "string", "int", "missing"],
)
def test_a_record_that_cannot_prove_the_restore_finished_is_an_error(lab, text):
    folder = write_restore_record(lab, "20261201T000000Z")
    (folder / "record.json").write_text(text)
    with pytest.raises(BackupError, match="interrupted"):
        interrupted_restore(lab.private / "backups")


def test_start_refuses_after_an_interrupted_restore_and_names_the_command(lab):
    make_lab(lab, "postdoc")
    write_restore_record(lab, "20261201T000000Z")
    with pytest.raises(
        BackupError, match=r"autoresearch restore .* 2026-12-01"
    ) as error:
        start(lab.private, base=lab.holder)
    assert "--only" not in str(error.value)
    assert not lab.tmux_sessions() and not [
        p for p in lab.holder.iterdir() if p.name.startswith("ar-")
    ]


def test_the_command_start_names_repeats_the_list_scope(lab):
    make_lab(lab, "postdoc")
    write_restore_record(
        lab, "20261201T000000Z", scope=["state", "visible/messages.json"]
    )
    with pytest.raises(BackupError) as error:
        start(lab.private, base=lab.holder)
    assert str(error.value).endswith(
        "2026-12-01 --only state --only visible/messages.json` again before starting"
    )


def test_start_goes_on_once_the_restore_is_complete(lab):
    make_lab(lab, "postdoc")
    folder = write_restore_record(lab, "20261201T000000Z")
    record = json.loads((folder / "record.json").read_text())
    (folder / "record.json").write_text(json.dumps({**record, "completed": True}))
    lab.sockets = start(lab.private, base=lab.holder)
    running_ok(lab, "postdoc")
    stop_serve(lab)


def test_the_command_line_start_prints_the_refusal_and_exits_nonzero(lab):
    make_lab(lab, "postdoc")
    write_restore_record(lab, "20261201T000000Z")
    with pytest.raises(SystemExit) as error:
        lab_manager.main(["start", str(lab.private)])
    assert "did not finish" in str(error.value.code)


# ----------------------------------------------------------------------------------- reload


@pytest.fixture
def reloading(lab):
    """A ``Sessions`` and a ``Control`` for ``reload_config``, built from the lab's own configuration."""
    lab.write_config()
    config, _ = load_config(lab.private)
    before = tuple(yaml.safe_load(f.read_text()) for f in (lab.private / "lab.yaml", config.paths.site_file))  # fmt: skip
    rig = make_control(lab, "postdoc", "student1-g1", start=False)
    return config, before, rig


def test_reload_applies_agents_lab_manager_and_usage(lab, reloading):
    _, before, rig = reloading
    _edit(
        lab,
        lambda d: (
            d["lab_manager"].update(watchdog_minutes=7),
            d.setdefault("usage", {}).update(pause_at=90),
        ),
    )
    reply = lab_manager.reload_config(lab.private, *before, rig.sessions, rig.control)
    assert "reloaded" in reply
    assert (
        rig.sessions.config.watchdog_minutes == 7 and rig.control.usage.pause_at == 90
    )


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d["paths"].update(scratch="/somewhere/else"),
        lambda d: d["lab"].update(site="other"),
    ],
    ids=["paths", "site-name"],
)
def test_reload_refuses_a_change_of_anything_else_and_keeps_the_old_settings(
    lab, reloading, change
):
    _, before, rig = reloading
    settings = (rig.sessions.config, rig.control.usage)
    _edit(lab, lambda d: (change(d), d["lab_manager"].update(watchdog_minutes=7)))
    with pytest.raises(ValueError):
        lab_manager.reload_config(lab.private, *before, rig.sessions, rig.control)
    assert (
        rig.sessions.config,
        rig.control.usage,
    ) == settings  # nothing was half-applied


def test_reload_refuses_an_invalid_file(lab, reloading):
    config, before, rig = reloading
    (lab.private / "lab.yaml").write_text("lab: [unclosed")
    commit_config(
        lab
    )  # committed, so the refusal is the file's, not the uncommitted change's
    with pytest.raises(Exception):  # noqa: B017  (yaml's own error type; the point is that nothing is applied)
        lab_manager.reload_config(lab.private, *before, rig.sessions, rig.control)
    assert rig.sessions.config.watchdog_minutes == config.lab_manager.watchdog_minutes


def test_reload_refuses_an_agents_section_that_leaves_a_running_agent_without_a_model(
    lab, reloading
):
    config, before, rig = reloading
    _edit(
        lab, lambda d: d["agents"].update(supported_models=["claude-opus-5-5"])
    )  # the configured haiku is no longer supported
    with pytest.raises((ValueError, KeyError)):
        lab_manager.reload_config(lab.private, *before, rig.sessions, rig.control)
    assert rig.sessions.agents == config.agents


# --------------------------------------------------------- the owner's commands on a real serve


def test_a_command_to_a_lab_that_is_not_running_says_so(lab):
    make_lab(lab, "postdoc")
    with pytest.raises(LockHeld, match="no lab manager runs"):
        lab_manager.send_command(lab.private, "status", {})
    with pytest.raises(SystemExit) as error:
        lab_manager.main(["pause", str(lab.private)])
    assert "no lab manager runs" in str(error.value.code)


@pytest.mark.parametrize("answer", [{"ok": False, "reason": "a sentence"}, {"ok": False, "reason": "the command failed (OSError); the lab manager's log has the error", "detail": "OSError: /x/y: denied"}])  # fmt: skip
def test_the_command_line_prints_the_detail_of_an_error_when_the_answer_has_one(monkeypatch, tmp_path, capsys, answer):  # fmt: skip
    """D-286: the owner at the command line keeps the full text; the console never shows it."""
    monkeypatch.setattr(
        lab_manager, "send_command", lambda private, command, args: answer
    )
    with pytest.raises(SystemExit) as error:
        lab_manager.main(["pause", str(tmp_path)])
    assert error.value.code == 1
    assert capsys.readouterr().out.splitlines() == [answer["reason"], *([answer["detail"]] if "detail" in answer else [])]  # fmt: skip


def test_a_command_sent_while_serve_starts_waits_for_its_socket_then_says_why(
    tmp_path, monkeypatch
):
    """A command just after ``start`` found no ``control.sock`` yet and failed with a bare ENOENT (rehearsal, 17 Dec 2026):
    it now waits for the socket while the lock is alive, and names the missing socket when the wait ends."""
    monkeypatch.setattr(
        lab_manager,
        "lock_status",
        lambda state: ("alive", {"sockets": str(tmp_path), "pid": 4242}),
    )
    monkeypatch.setattr(lab_manager, "CONTROL_WAIT_S", 1.0)
    started = time.monotonic()
    with pytest.raises(
        LockHeld, match=r"pid 4242\) has not opened .*control.sock after 1 s"
    ):
        lab_manager.send_command(tmp_path, "resume", {})
    assert (
        1.0 <= time.monotonic() - started < 60.0
    )  # the wait is 1 s; the bug waits the default 300 s


def test_the_owner_pauses_resumes_and_replaces_through_the_control_socket(lab, capsys):
    make_lab(lab, "postdoc", "student1-g1")
    lab.sockets = start(lab.private, base=lab.holder)
    running_ok(lab, "postdoc", "student1-g1")
    wait_for(lambda: (lab.sockets / "control.sock").is_socket(), "control.sock")
    assert stat.S_IMODE((lab.sockets / "control.sock").stat().st_mode) == 0o600
    send = lambda command, **args: lab_manager.send_command(lab.private, command, args)  # noqa: E731

    answer = send("status")
    assert (
        answer["ok"]
        and "postdoc: running" in answer["reason"]
        and "student1-g1: running" in answer["reason"]
    )

    assert send("pause", agent="student1-g1")["ok"]
    wait_for(lambda: records(lab)["student1-g1"]["state"] == "paused" and lab.containers() == ["test-lab--postdoc"], "the student paused")  # fmt: skip
    assert records(lab)["student1-g1"]["stop_reason"] == "owner_pause"
    refused = send("pause", agent="student1-g1")
    assert (
        refused["ok"] is False and refused["reason"]
    )  # already paused: a refusal with a reason, not an error

    assert send("resume", agent="student1-g1")["ok"]
    running_ok(lab, "postdoc", "student1-g1")

    assert send("pause", hold_queue=True)["ok"]
    wait_for(
        lambda: all(r["state"] == "paused" for r in records(lab).values()),
        "everyone paused",
    )
    assert json.loads((lab.state / "pause.json").read_text())["hold_queue"] is True
    assert send("resume")["ok"]
    running_ok(lab, "postdoc", "student1-g1")
    assert not (lab.state / "pause.json").exists()

    assert send("replace", agent="postdoc")["ok"] is False  # students only
    answer = send("replace", agent="student1-g1")
    assert answer["ok"], answer
    running_ok(lab, "postdoc", "student1-g2")
    assert records(lab)["student1-g1"]["state"] == "replaced"
    new_socket = lab.sockets / "agents" / "student1-g2" / "proxy.sock"
    wait_for(new_socket.is_socket, "the successor's proxy socket")
    with proxy_client(
        lab, "student1-g2"
    ) as client:  # the successor is served and can ask for its catch-up
        assert client.get("/lab/v1/hooks/session_start").status_code == 200

    assert send("away")["ok"] is False  # Phase 3
    assert send("nonsense")["ok"] is False
    with pytest.raises(SystemExit) as error:
        lab_manager.main(["status", str(lab.private)])
    assert error.value.code == 0
    assert "postdoc: running" in capsys.readouterr().out
    stop_serve(lab)


def test_a_replace_whose_socket_cannot_be_made_is_refused_and_serve_keeps_running(lab):
    make_lab(lab, "postdoc", "student1-g1")
    lab.sockets = start(lab.private, base=lab.holder)
    running_ok(lab, "postdoc", "student1-g1")
    wait_for(lambda: (lab.sockets / "control.sock").is_socket(), "control.sock")
    send = lambda command, **args: lab_manager.send_command(lab.private, command, args)  # noqa: E731
    blocked = lab.sockets / "agents" / "student1-g2"
    (blocked / "proxy.sock").mkdir(
        parents=True, mode=0o700
    )  # a folder where the socket file goes: bind fails
    answer = send("replace", agent="student1-g1")
    assert (
        answer["ok"] is False and "run replace student1-g1 again" in answer["detail"]
    )  # the reason is the fixed sentence (D-286)
    assert send("status")["ok"] is True  # serve runs on
    with proxy_client(
        lab, "postdoc"
    ) as client:  # and the proxy still serves the others
        assert client.get("/lab/v1/hooks/session_start").status_code == 200
    assert records(lab)["student1-g2"]["state"] == "stopped" and records(lab)["student1-g2"]["stop_reason"] == "created"  # fmt: skip
    (blocked / "proxy.sock").rmdir()
    answer = send("replace", agent="student1-g1")
    assert answer["ok"] is True, answer
    running_ok(lab, "postdoc", "student1-g2")
    wait_for((blocked / "proxy.sock").is_socket, "the successor's proxy socket")
    stop_serve(lab)


def test_a_stop_ends_every_agent_and_start_does_not_bring_back_a_stopped_one(lab):
    make_lab(lab, "postdoc", "student1-g1")
    lab.sockets = start(lab.private, base=lab.holder)
    running_ok(lab, "postdoc", "student1-g1")
    wait_for(lambda: (lab.sockets / "control.sock").is_socket(), "control.sock")
    assert lab_manager.send_command(lab.private, "stop", {"agent": "student1-g1"})["ok"]
    assert records(lab)["student1-g1"]["state"] == "stopped" and records(lab)["student1-g1"]["stop_reason"] == "owner_stop"  # fmt: skip
    assert lab.containers() == ["test-lab--postdoc"]
    assert lab_manager.send_command(lab.private, "resume", {"agent": "student1-g1"})[
        "ok"
    ]
    running_ok(lab, "postdoc", "student1-g1")
    stop_serve(lab)


@pytest.mark.parametrize(
    "change",
    [
        lambda d, s: d.update(budget={"approval": {"per_trial": 0.5}}),
        lambda d, s: d.update(templates={"train": {"command": "x"}}),
        lambda d, s: s.update(account="other"),
    ],
    ids=["budget", "templates", "site-account"],
)
def test_reload_refuses_a_change_of_a_key_the_lab_manager_model_does_not_name(
    lab, reloading, change
):
    """``LabYaml`` and ``SiteYaml`` ignore keys they do not name (budget, templates, account...), which other parts of ``serve`` read at start."""
    _, before, rig = reloading
    site_file = lab.root / "pa" / "private" / "sites" / "test.yaml"
    site = yaml.safe_load(site_file.read_text())
    _edit(lab, lambda d: change(d, site))
    site_file.write_text(yaml.safe_dump(site))
    commit_config(lab)
    with pytest.raises(ValueError, match="only agents, lab_manager, usage"):
        lab_manager.reload_config(lab.private, *before, rig.sessions, rig.control)


def test_a_control_socket_that_cannot_be_served_still_releases_the_lock(lab):
    """A task that failed is raised once; the clean-up after it must still run to the end."""
    make_lab(lab, "postdoc")
    (lab.sockets / "control.sock").mkdir()  # the link fails: the name is taken (D-187)
    first = run_serve(lab)
    assert first.wait(60) == 1, (lab.root / "driver.err").read_text()
    assert "File exists" in (lab.root / "driver.err").read_text()
    assert not (lab.state / "serve.lock").exists()


def test_the_watchdog_and_the_usage_rule_start_only_after_the_agents_are_resumed(
    lab, monkeypatch
):
    """Step 12 starts the agents whose record says running; a watchdog running meanwhile would take them for dead and start them twice."""
    make_lab(lab)
    order = []

    def resume_all(self, records):
        deadline = time.monotonic() + 3
        while "cycle" not in order and time.monotonic() < deadline:
            time.sleep(
                0.05
            )  # gives a control loop that started too early the time to show itself
        order.append("resume_all")
        return {}

    def after_step(step):
        if step == 12:
            raise RuntimeError("stopped after step 12")

    monkeypatch.setattr(Sessions, "resume_all", resume_all)
    monkeypatch.setattr(Control, "cycle", lambda self: order.append("cycle"))
    with pytest.raises(RuntimeError, match="after step 12"):
        asyncio.run(lab_manager.serve(lab.private, lab.sockets, after_step=after_step))
    assert order == ["resume_all"]
    assert not (lab.state / "serve.lock").exists()


def test_start_refuses_a_backup_folder_that_others_can_open(lab):
    # Q-ENV-7: backups hold credentials and live in the group's CFS folder, so start checks the
    # folder named by paths.backup_dir before anything runs, not at the first nightly backup.
    make_lab(lab, "postdoc")
    folder = lab.private / "backups"
    folder.mkdir(mode=0o700)
    folder.chmod(0o750)
    with pytest.raises(ValueError, match="mode 700"):
        start(lab.private)


def test_start_refuses_a_backup_folder_whose_parent_others_can_write(lab):
    make_lab(lab, "postdoc")
    (lab.private / "backups").mkdir(mode=0o700)
    lab.private.chmod(0o770)
    try:
        with pytest.raises(ValueError, match="chmod go-w"):
            start(lab.private)
    finally:
        lab.private.chmod(0o700)


def test_backup_dir_follows_a_link_above_it_but_not_one_at_its_end(lab):
    """A path through a link (``$HOME`` is one on some sites) is followed once, at load; a backup folder that is itself a link is refused at start."""
    make_lab(lab, "postdoc")
    (lab.private.parent / "linked").symlink_to(lab.private)

    def write(backup_dir):
        config = yaml.safe_load((lab.private / "lab.yaml").read_text())
        config["paths"]["backup_dir"] = str(backup_dir)
        (lab.private / "lab.yaml").write_text(yaml.safe_dump(config))

    write(lab.private.parent / "linked" / "backups")
    assert load_config(lab.private)[0].paths.backup_dir == (lab.private / "backups").resolve()  # fmt: skip
    (lab.private / "real_backups").mkdir(mode=0o700)
    (lab.private / "backups").symlink_to(lab.private / "real_backups")
    write(lab.private / "backups")
    with pytest.raises(ValueError, match="folder of yours"):
        start(lab.private)  # the link itself, not a folder
    write(lab.private / "backups" / "..")
    with pytest.raises(ValidationError, match="not end in"):
        load_config(lab.private)


def test_a_link_loop_in_backup_dir_is_a_plain_lab_yaml_error(lab, monkeypatch):
    make_lab(lab, "postdoc")
    (lab.private / "a").symlink_to(lab.private / "b")
    (lab.private / "b").symlink_to(lab.private / "a")
    config = yaml.safe_load((lab.private / "lab.yaml").read_text())
    config["paths"]["backup_dir"] = str(lab.private / "a" / "backups")
    (lab.private / "lab.yaml").write_text(yaml.safe_dump(config))
    with pytest.raises(ValidationError, match="cannot be resolved"):
        load_config(lab.private)
    # Python 3.12 raises RuntimeError from ``resolve()`` on a loop; 3.13's non-strict ``resolve()`` is documented not to
    # raise for one (reasoned from the documentation: only 3.12 is available here), so the validator also calls ``stat``
    # on the parent, which gives ELOOP on both. Simulate 3.13's ``resolve()`` here:
    monkeypatch.setattr(Path, "resolve", lambda self, strict=False: self)
    with pytest.raises(ValidationError, match="cannot be resolved"):
        load_config(lab.private)


def test_lab_yaml_without_a_backup_dir_is_refused(lab):
    # No default: a lab must not silently put its backups on the small home folder.
    make_lab(lab, "postdoc")
    config = yaml.safe_load((lab.private / "lab.yaml").read_text())
    del config["paths"]["backup_dir"]
    (lab.private / "lab.yaml").write_text(yaml.safe_dump(config))
    with pytest.raises(ValidationError, match="backup_dir"):
        load_config(lab.private)


# ----------------------------------------------------------- notebook repair and shutdown order


def _serve_until(lab, step):
    """Run ``serve`` in this process; its ``after_step`` raises at ``step`` so the clean-up in ``finally`` runs."""

    def after_step(done):
        if done == step:
            raise RuntimeError(f"stopped after step {step}")

    with pytest.raises(RuntimeError, match=f"after step {step}"):
        asyncio.run(lab_manager.serve(lab.private, lab.sockets, after_step=after_step))


def test_the_cold_start_removes_a_stale_index_lock_of_the_notebook_and_hardens_its_git(
    lab,
):
    """A crash during a notebook commit leaves ``.git/index.lock``; without the cold start's repair every later commit fails."""
    make_lab(lab)
    notebook = lab.root / "notebook"
    recover_notebook(notebook)
    (notebook / ".git" / "index.lock").write_text("")
    _serve_until(lab, 4)
    assert not (notebook / ".git" / "index.lock").exists()
    got = subprocess.run(["git", "-C", str(notebook), "config", "core.fsync"], capture_output=True, text=True, check=True)  # fmt: skip
    assert got.stdout.strip() == "all"


def test_serve_ends_the_proxy_before_it_closes_the_submission_and_the_journals(
    lab, monkeypatch
):
    """Requests and ``on_refusal`` threads of the proxy still use the submission and both journals at shutdown."""
    make_lab(lab, "postdoc")
    _edit(lab, lambda d: d.update({k: v for k, v in SUBMISSION_LAB.items() if k != "lab"} | {"communication": SUBMISSION_LAB["communication"] | {"message_max_chars": 4000}}))  # fmt: skip
    site_file = lab.root / "pa" / "private" / "sites" / "test.yaml"
    site = yaml.safe_load(site_file.read_text())
    site_file.write_text(yaml.safe_dump(SUBMISSION_SITE | {"containers": site["containers"] | {"trial_flags": ["--network=none"]}}))  # fmt: skip
    pin_project(lab)
    commit_config(
        lab
    )  # step 3 of serve wants both configuration repositories committed
    private_repo = (
        lab.root / "pa" / "private"
    )  # holds lab.yaml and the site file: the provenance reads its head
    for command in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "x"]):
        subprocess.run(["git", "-C", str(private_repo), *command], env=os.environ | GIT_IDENTITY, check=True)  # fmt: skip
    order = []

    def recording(cls, name, label=lambda self: ""):
        real = getattr(cls, name)

        def wrapper(self, *args, **kwargs):
            order.append(f"{cls.__name__}.{name} {label(self)}".strip())
            return real(self, *args, **kwargs)

        monkeypatch.setattr(cls, name, wrapper)

    async def proxy_close(self):
        order.append("Proxy.close")
        await real_proxy_close(self)

    real_proxy_close = lab_manager.Proxy.close
    monkeypatch.setattr(lab_manager.Proxy, "close", proxy_close)
    recording(lab_manager.Submission, "close")
    recording(lab_manager.JsonlLog, "close", lambda self: Path(self.path).name)
    _serve_until(lab, 11)
    closed = [o for o in order[order.index("Proxy.close") :] if o != "JsonlLog.close requests.jsonl"]  # the proxy's own log closes inside Proxy.close; the cold start's repair closed decisions.jsonl before  # fmt: skip
    assert closed == ["Proxy.close", "Submission.close", "JsonlLog.close decisions.jsonl", "JsonlLog.close events.jsonl"], order  # fmt: skip


def test_start_makes_only_the_last_backup_folder_and_names_a_missing_parent(lab):
    # The runbook (test_lab.qmd Section 2): the owner makes the parent; a missing one is a message, not a traceback.
    make_lab(lab, "postdoc")
    config = yaml.safe_load((lab.private / "lab.yaml").read_text())
    config["paths"]["backup_dir"] = str(lab.private / "absent" / "backups")
    (lab.private / "lab.yaml").write_text(yaml.safe_dump(config))
    with pytest.raises(BackupError, match="make the parent folder"):
        start(lab.private)
    assert not (lab.private / "absent").exists()
    with pytest.raises(SystemExit) as error:
        lab_manager.main(["start", str(lab.private)])
    assert "make the parent folder" in str(error.value.code)


def test_a_mail_owner_outside_the_domains_the_site_delivers_to_is_refused_without_naming_it():
    """D-252: Perlmutter's mail system bounced the ping-check's mail to a university address (28 Dec 2026) while ``sendmail`` exited 0."""
    from autoresearch.lab_manager import Mail

    accepts = ["nersc.gov", "lbl.gov"]
    for owner in ("me@lbl.gov", "me@cs.lbl.gov", "Me@NERSC.GOV"):
        assert (
            Mail(sendmail="/usr/sbin/sendmail", owner=owner, accepts=accepts).owner
            == owner
        )
    for owner in ("me@example.edu", "me@notlbl.gov", "me@lbl.gov.example.org"):
        with pytest.raises(ValueError, match=r"mail\.accepts") as caught:
            Mail(sendmail="/usr/sbin/sendmail", owner=owner, accepts=accepts)
        assert owner not in str(caught.value)
    assert (
        Mail(sendmail="/usr/sbin/sendmail", owner="me@example.edu").accepts == []
    )  # left out: any
    for spelled in ("@LBL.gov", " .lbl.gov "):
        assert Mail(sendmail="/usr/sbin/sendmail", owner="me@lbl.gov", accepts=[spelled]).owner == "me@lbl.gov"  # fmt: skip
    # validated as the site file is, with the owner first: pydantic's error text would show the start of the block (review of D-252)
    with pytest.raises(ValueError) as caught:
        SiteYaml.model_validate({"containers": {}, "mail": {"owner": "me@example.edu", "sendmail": "/usr/sbin/sendmail", "accepts": ["lbl.gov"]}})  # fmt: skip
    assert "me@example" not in str(caught.value)
