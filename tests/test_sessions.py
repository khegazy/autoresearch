"""Unit tests of agent sessions (WP9a) with fake tmux, podman-hpc, claude and the_lab.api.

The fakes (``tests/fakes/``) are real programs on ``PATH``, so the lab manager runs its real
``subprocess`` calls. What they cannot show (real tmux target matching, real podman, real
processes surviving a crash) is checked in ``tests/site/test_sessions_site.py``.
"""

import json
import os
import re
import shutil
import signal
import stat
import subprocess
import threading
import time
import uuid
from pathlib import Path

import autoresearch.sessions as sessions_module
import httpx
import pytest
from autoresearch.agent import REHEARSAL_TOKEN
from autoresearch.proxy import ROLE_SETS
from autoresearch.sessions import (
    ADMISSION_RANK,
    MIRROR_MOUNT,
    TRANSITIONS,
    AdmissionDelayed,
    AgentsConfig,
    ModelEffort,
    ResumeRecordError,
    Sessions,
    SessionStartError,
    admission_order,
    free_memory_gib,
    is_over,
    role_of,
    run_tmux,
)

from helpers import DUMMY_TOKEN, GIT_IDENTITY, wait_for

STUDENT = "student1-g1"
GOOD_IDS = [
    "postdoc", "student1-g1", "student8-g12", "skeptic-RP-001", "skeptic-RP-1234", "skeptic-F-0001",
    "reviewer-RV-001", "investigator-IV-001", "standin",
]  # fmt: skip
BAD_IDS = [
    "", "postdoc\n", "postdoc ", " postdoc", "Postdoc", "student", "student0-g1", "student9-g1",
    "student1", "student1-g", "student1-g1.", "student1-g1\n", "student1_g1", "skeptic", "skeptic-",
    "skeptic--x", "skeptic-x-", "reviewer-RV 001", "investigator-IV-001;ls", "../postdoc",
    "postdoc/../x", "a:b", "a.b", "lab_manager", "x" * 65, "reviewer-" + "A" * 60,
    "postdoc\x00", "pøstdoc", "student1-g1\r",
    # records.py's one pattern (issue: the agent id had two patterns): a skeptic's id names its audit target, a report or a finding
    "skeptic-T-000001", "skeptic-C-3-17", "skeptic-postdoc", "skeptic-RP-01", "skeptic-F-001", "skeptic-AU-001",
    "reviewer-X", "reviewer-RV-", "reviewer-RV-001-2", "investigator-IV-1", "skeptic-RP-\uff10\uff10\uff11",  # the last: full-width digits
]  # fmt: skip


def read_json(path: Path) -> dict:
    return json.loads(path.read_text())


def record_file(lab, agent_id: str = STUDENT) -> Path:
    return lab.state / "agents" / agent_id / "resume.json"


def tamper(lab, agent_id: str = STUDENT, **fields: object) -> None:
    """Change fields of a record on disk behind the lab manager's back."""
    path = record_file(lab, agent_id)
    path.write_text(json.dumps(read_json(path) | fields))


def claude_args(lab, agent_id: str = STUDENT) -> list[str]:
    """The Claude command the (fake) container is running."""
    return lab.container(f"test-lab--{agent_id}")["command"]


def start(lab, sessions, agent_id=STUDENT):
    """``sessions.start`` and wait until the (fake) Claude has written its session file.

    Claude writes its transcript a moment after the container exists; a restart that comes
    sooner would, correctly, start the session new.
    """
    marker = lab.scratch / "agents" / agent_id / "home" / "claude_run.json"
    marker.unlink(missing_ok=True)
    record = sessions.start(agent_id)
    deadline = time.monotonic() + 30
    while not marker.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert marker.exists()
    return record


@pytest.fixture
def spy(monkeypatch):
    """Every argument list the lab manager passes to ``subprocess.run`` (and so to tmux and podman-hpc)."""
    calls: list[list[str]] = []
    real = subprocess.run

    def run(argv, *args, **kwargs):
        calls.append(list(argv))
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(sessions_module.subprocess, "run", run)
    return calls


# ------------------------------------------------------------------ ids, order, memory


@pytest.mark.parametrize("agent_id", GOOD_IDS)
def test_role_of_accepts_the_spec_forms(agent_id):
    assert role_of(agent_id) == re.match(r"[a-z]+", agent_id)[0]


@pytest.mark.parametrize("agent_id", BAD_IDS)
def test_role_of_refuses_everything_else(agent_id):
    with pytest.raises(ValueError, match="bad agent id"):
        role_of(agent_id)


def test_the_admission_ranks_cover_the_proxys_roles_and_the_stand_in_comes_last():
    assert set(ADMISSION_RANK) == set(ROLE_SETS) | {"standin"}
    assert max(ADMISSION_RANK, key=ADMISSION_RANK.get) == "standin"


def test_admission_order_is_postdoc_reviewers_skeptics_and_investigators_then_students():
    ids = [
        "student2-g1",
        "investigator-IV-001",
        "student1-g1",
        "skeptic-RP-001",
        "reviewer-RV-001",
        "postdoc",
    ]
    assert admission_order(ids) == [
        "postdoc", "reviewer-RV-001", "investigator-IV-001", "skeptic-RP-001", "student1-g1", "student2-g1",
    ]  # fmt: skip
    assert admission_order(reversed(ids)) == admission_order(ids)  # deterministic


def meminfo(tmp_path, available_kib, *, text=None):
    path = tmp_path / "meminfo"
    path.write_text(
        text
        if text is not None
        else f"MemTotal: 999 kB\nMemAvailable:   {available_kib} kB\nSwapTotal: 0 kB\n"
    )
    return path


GIB = 2**30


def cgroup_tree(tmp_path, entry, levels):
    """Make a cgroup tree below ``tmp_path/root`` and a ``/proc/self/cgroup`` naming ``entry``.

    ``levels`` maps a path below the root ("" is the root itself) to ``(memory.max, memory.current,
    inactive_file)``; a level not listed has no memory files. Returns ``(proc_cgroup, root)``.
    """
    root = tmp_path / "root"
    root.mkdir(exist_ok=True)
    for where, (limit, current, inactive) in levels.items():
        folder = root / where
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "memory.max").write_text(f"{limit}\n")
        (folder / "memory.current").write_text(f"{current}\n")
        (folder / "memory.stat").write_text(
            f"anon 1\ninactive_file {inactive}\nactive_file 5\n"
        )
    (root / entry.strip("/")).mkdir(parents=True, exist_ok=True)
    proc = tmp_path / "proc_cgroup"
    proc.write_text(f"0::{entry}\n")
    return proc, root


USER = "user.slice/user-1.slice"


def free(tmp_path, available_gib, levels, entry=f"/{USER}/session-3.scope"):
    proc, root = cgroup_tree(tmp_path, entry, levels)
    return free_memory_gib(meminfo(tmp_path, available_gib * 2**20), proc, root)


def test_free_memory_reads_memavailable_in_gib(tmp_path):
    assert free_memory_gib(
        meminfo(tmp_path, 8 * 2**20), tmp_path / "no-file", tmp_path
    ) == pytest.approx(8.0)


def test_a_cgroup_v1_file_leaves_only_memavailable(tmp_path):
    proc = tmp_path / "proc_cgroup"
    proc.write_text("12:memory:/user.slice\n1:name=systemd:/user.slice\n")
    assert free_memory_gib(
        meminfo(tmp_path, 8 * 2**20), proc, tmp_path
    ) == pytest.approx(8.0)


def test_the_limit_on_the_users_slice_binds_though_the_scope_has_none(tmp_path):
    # Node: 400 GiB available. The scope below has no limit, the user's slice 30 GiB, 10 used
    # of which 2 is inactive cache: the limit is found by walking up from /proc/self/cgroup.
    levels = {
        f"{USER}/session-3.scope": ("max", 1, 0),
        USER: (30 * GIB, 10 * GIB, 2 * GIB),
        "user.slice": ("max", 1, 0),
    }
    assert free(tmp_path, 400, levels) == pytest.approx(22.0)
    # The node is the tighter limit when little memory is available there.
    assert free(tmp_path, 3, levels) == pytest.approx(3.0)


def test_the_tightest_headroom_of_nested_limits_counts(tmp_path):
    levels = {
        f"{USER}/session-3.scope": (5 * GIB, 1 * GIB, 0),  # 4 GiB left
        USER: (30 * GIB, 10 * GIB, 0),  # 20 GiB left
        "user.slice": (100 * GIB, 99 * GIB, 0),  # 1 GiB left: all users together
        "": (500 * GIB, 1 * GIB, 0),
    }
    assert free(tmp_path, 400, levels) == pytest.approx(1.0)
    levels["user.slice"] = ("max", 0, 0)
    assert free(tmp_path, 400, levels) == pytest.approx(4.0)


def test_a_limit_above_the_cgroup_the_process_is_in_is_found_not_a_fixed_folder(
    tmp_path,
):
    # A service cgroup, nothing like user-<uid>.slice, with the limit on its parent.
    levels = {"system.slice": (8 * GIB, 6 * GIB, 0)}
    assert free(
        tmp_path, 400, levels, entry="/system.slice/lab.service"
    ) == pytest.approx(2.0)


def test_unlimited_levels_and_levels_without_the_memory_controller_count_for_nothing(
    tmp_path,
):
    assert free(tmp_path, 5, {USER: ("max", 1, 0)}) == pytest.approx(5.0)
    assert free(tmp_path, 5, {}) == pytest.approx(5.0)  # no memory file anywhere
    assert free(tmp_path, 5, {}, entry="/") == pytest.approx(
        5.0
    )  # the root cgroup, as in some containers


def test_a_cgroup_path_that_is_not_under_the_mount_is_not_followed_out_of_it(tmp_path):
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside" / "memory.max").write_text("1\n")
    proc, root = cgroup_tree(tmp_path, "/a/../../outside", {"a": ("max", 0, 0)})
    assert free_memory_gib(meminfo(tmp_path, 5 * 2**20), proc, root) == pytest.approx(
        5.0
    )


@pytest.mark.parametrize(
    "text", ["", "MemTotal: 1 kB\n", "MemAvailable: lots kB\n", "MemAvailable: 5\n"]
)
def test_free_memory_fails_loudly_when_memavailable_is_unreadable(tmp_path, text):
    with pytest.raises(RuntimeError, match="MemAvailable"):
        free_memory_gib(meminfo(tmp_path, 0, text=text), tmp_path / "none", tmp_path)


@pytest.mark.parametrize("missing", ["memory.current", "memory.stat"])
def test_a_cgroup_limit_whose_usage_cannot_be_read_fails_loudly(tmp_path, missing):
    """A finite limit must never be silently dropped because a usage file is unreadable."""
    proc, root = cgroup_tree(tmp_path, f"/{USER}", {USER: (2**30, 2**29, 0)})
    (root / USER / missing).unlink()
    with pytest.raises(RuntimeError, match="cannot be read"):
        free_memory_gib(meminfo(tmp_path, 400 * 2**20), proc, root)


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("memory.max", "lots\n"),
        ("memory.current", "x\n"),
        ("memory.current", ""),
        ("memory.stat", "inactive_file x\n"),
    ],
)
def test_garbled_cgroup_files_fail_loudly(tmp_path, name, content):
    proc, root = cgroup_tree(tmp_path, f"/{USER}", {USER: (2**30, 2**29, 0)})
    (root / USER / name).write_text(content)
    if (
        name == "memory.stat"
    ):  # no such field is the same as no inactive cache, not an error
        assert free_memory_gib(
            meminfo(tmp_path, 400 * 2**20), proc, root
        ) == pytest.approx(0.5)
        return
    with pytest.raises(RuntimeError):
        free_memory_gib(meminfo(tmp_path, 400 * 2**20), proc, root)


def test_an_unreadable_memory_max_fails_loudly_not_as_unlimited(tmp_path):
    proc, root = cgroup_tree(tmp_path, f"/{USER}", {USER: (2**30, 2**29, 0)})
    (root / USER / "memory.max").unlink()
    (
        root / USER / "memory.max"
    ).mkdir()  # reading a folder: IsADirectoryError, an OSError that is not "missing"
    with pytest.raises(RuntimeError, match=r"memory\.max cannot be read"):
        free_memory_gib(meminfo(tmp_path, 400 * 2**20), proc, root)


def test_a_full_cgroup_gives_negative_headroom_and_delays_the_start(tmp_path):
    assert free(tmp_path, 400, {USER: (30 * GIB, 31 * GIB, 0)}) == pytest.approx(-1.0)


def test_this_nodes_free_memory_is_a_positive_number():
    assert free_memory_gib() > 0


# -------------------------------------------------------------------- create and records


def test_create_makes_folders_token_clone_registration_and_record(lab):
    sessions = lab.sessions()
    record = sessions.create(STUDENT)
    work, agent_state = lab.scratch / "agents" / STUDENT, lab.state / "agents" / STUDENT
    assert (record.state, record.stop_reason, record.started_at, record.restarts) == (
        "stopped",
        "created",
        None,
        0,
    )
    assert uuid.UUID(record.session_id).version == 4
    assert lab.registry[record.lab_api_agent_id] == {
        "role": "student",
        "pid": None,
        "host": None,
    }
    for folder in (
        work,
        work / "clone",
        work / "home",
        agent_state,
        lab.sockets / "agents" / STUDENT,
    ):
        assert stat.S_IMODE(folder.stat().st_mode) == 0o700, folder
    token = (agent_state / "proxy_token").read_text()
    assert (
        re.fullmatch(r"[0-9a-f]{64}", token)
        and stat.S_IMODE((agent_state / "proxy_token").stat().st_mode) == 0o600
    )
    assert sessions.proxy_agent(STUDENT).token == token

    def git(*a):
        return subprocess.run(
            ["git", "-C", work / "clone", *a],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    assert (
        git("remote", "get-url", "origin") == MIRROR_MOUNT
    )  # as the agent sees the mirror
    assert (
        git("rev-parse", "HEAD")
        == subprocess.run(
            ["git", "-C", lab.scratch / "mirror.git", "rev-parse", "main"],
            capture_output=True,
            text=True,
        ).stdout.strip()
    )


def test_the_clone_shares_no_file_with_the_mirror(lab):
    """A hard link would let the agent, who owns its clone, change an object file of the mirror."""
    lab.sessions().create(STUDENT)
    objects = [
        p
        for p in (
            lab.scratch / "agents" / STUDENT / "clone" / ".git" / "objects"
        ).rglob("*")
        if p.is_file()
    ]
    assert objects and all(p.stat().st_nlink == 1 for p in objects)


def test_create_twice_is_refused_and_changes_nothing(lab):
    sessions = lab.sessions()
    first = sessions.create(STUDENT)
    with pytest.raises(FileExistsError):
        sessions.create(STUDENT)
    assert sessions.read_record(STUDENT) == first and len(lab.registry) == 1


def test_create_after_a_crash_before_the_record_reuses_the_token_and_makes_the_clone_again(
    lab,
):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    token = (lab.state / "agents" / STUDENT / "proxy_token").read_text()
    record_file(lab).unlink()  # the crash: everything but the record was made
    (lab.scratch / "agents" / STUDENT / "clone").rename(
        lab.scratch / "agents" / STUDENT / "clone.partial"
    )
    (lab.scratch / "agents" / STUDENT / "clone.partial" / "junk").write_text(
        "x"
    )  # a half-made clone
    shutil.rmtree(lab.scratch / "agents" / STUDENT / "clone.partial" / ".git")
    record = sessions.create(STUDENT)
    assert (
        lab.state / "agents" / STUDENT / "proxy_token"
    ).read_text() == token  # never rotated by accident
    assert (lab.scratch / "agents" / STUDENT / "clone" / ".git").is_dir()
    assert not (lab.scratch / "agents" / STUDENT / "clone.partial").exists()
    assert sessions.read_record(STUDENT) == record


def test_a_clone_without_a_record_is_made_again_at_the_current_head(lab):
    """A clone left by a crash after the rename, or by the older code after a refused registration, is at an old commit."""
    sessions = lab.sessions()
    sessions.create(STUDENT)
    work = lab.scratch / "agents" / STUDENT
    old = subprocess.run(["git", "-C", work / "clone", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()  # fmt: skip
    record_file(lab).unlink()
    mirror = lab.scratch / "mirror.git"
    tree = subprocess.run(["git", "-C", mirror, "rev-parse", "main^{tree}"], capture_output=True, text=True, check=True).stdout.strip()  # fmt: skip
    new = subprocess.run(["git", "-C", mirror, "commit-tree", tree, "-p", old, "-m", "newer"], capture_output=True, text=True, check=True, env={**os.environ, **GIT_IDENTITY}).stdout.strip()  # fmt: skip
    subprocess.run(
        ["git", "-C", mirror, "update-ref", "refs/heads/main", new], check=True
    )
    sessions.create(STUDENT)
    head = subprocess.run(["git", "-C", work / "clone", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()  # fmt: skip
    assert new != old and head == new


@pytest.mark.parametrize("failure", ["home", "record"])
def test_a_failure_after_the_clone_and_before_the_record_leaves_no_registration(
    lab, monkeypatch, failure
):
    sessions = lab.sessions()
    if failure == "home":  # a file where the home folder goes
        (work := lab.scratch / "agents" / STUDENT).mkdir(parents=True)
        (work / "home").write_text("not a folder")
    else:
        write = sessions_module.write_durable

        def refuse(path, *args, **kwargs):
            if path.name == "resume.json":
                raise OSError("disk")
            return write(path, *args, **kwargs)

        monkeypatch.setattr(sessions_module, "write_durable", refuse)
    with pytest.raises(OSError):
        sessions.create(STUDENT)
    assert lab.registry == {} and not record_file(lab).exists()


@pytest.mark.parametrize("agent_id", BAD_IDS)
def test_no_method_touches_the_disk_for_a_bad_id(lab, agent_id):
    sessions = lab.sessions()
    before = sorted(p for p in lab.root.rglob("*") if "fake_" not in str(p))
    for call in (
        lambda: sessions.create(agent_id),
        lambda: sessions.read_record(agent_id),
        lambda: sessions.start(agent_id),
        lambda: sessions.stop(agent_id, reason="x"),
        lambda: sessions.is_running(agent_id),
        lambda: sessions.session_name(agent_id),
        lambda: sessions.proxy_agent(agent_id),
        lambda: sessions.ensure_registered(agent_id),
        lambda: sessions.replace(agent_id, cause="owner_replace"),
        lambda: sessions.catch_up_text(agent_id),
    ):
        with pytest.raises(ValueError):
            call()
    assert sorted(p for p in lab.root.rglob("*") if "fake_" not in str(p)) == before
    assert not lab.requests and not lab.tmux_sessions() and not lab.containers()


def test_load_skips_folders_that_are_not_agents(lab, caplog):
    sessions = lab.sessions()
    sessions.create("postdoc")
    (lab.state / "agents" / "stray folder").mkdir()
    (lab.state / "agents" / "..evil").mkdir()
    (lab.state / "agents" / "lab_manager").mkdir()
    records, errors = sessions.load()
    assert list(records) == ["postdoc"] and not errors
    assert "not an agent id" in caplog.text


def test_a_missing_record_is_refused(lab):
    with pytest.raises(ResumeRecordError, match=r"resume\.json"):
        lab.sessions().read_record(STUDENT)


GOOD = {
    "lab_api_agent_id": "agent-1", "session_id": "6f1c2a9e-0d4b-4c51-9a7e-3b2f8d1e5c40",
    "image": "localhost/autoresearch-agent:test", "model": "claude-haiku-5-5", "effort": "low",
    "profile": "testing", "state": "running", "stopped_mid_turn": False, "stop_reason": None,
    "last_event_seq": 4211, "restarts": 0, "started_at": "2026-12-13T05:00:00Z", "stopped_at": None,
}  # fmt: skip


@pytest.mark.parametrize("change", [
    {"session_id": "not-a-uuid"},
    {"session_id": "6F1C2A9E-0D4B-4C51-9A7E-3B2F8D1E5C40"},  # a UUID, but not the canonical lower case
    {"session_id": "{6f1c2a9e-0d4b-4c51-9a7e-3b2f8d1e5c40}"},
    {"session_id": "urn:uuid:6f1c2a9e-0d4b-4c51-9a7e-3b2f8d1e5c40"},
    {"session_id": "6f1c2a9e0d4b4c519a7e3b2f8d1e5c40"},
    {"session_id": None}, {"session_id": 5},
    {"state": "starting"}, {"state": "RUNNING"}, {"state": None},
    {"stopped_mid_turn": "yes"}, {"stopped_mid_turn": 0}, {"stopped_mid_turn": None},
    {"restarts": "0"}, {"restarts": -1}, {"restarts": 1.5}, {"restarts": True},
    {"last_event_seq": -1}, {"last_event_seq": "4211"},
    {"stop_reason": "owner stop"}, {"stop_reason": "x\ny"}, {"stop_reason": "A" * 5}, {"stop_reason": "a" * 41},
    {"started_at": "yesterday"}, {"started_at": "2026-12-13T05:00:00+00:00"}, {"stopped_at": "2026-12-13T05:00:00Z\n"},
    {"lab_api_agent_id": "../agents/x"}, {"lab_api_agent_id": ""}, {"lab_api_agent_id": "a" * 65},
    {"lab_api_agent_id": "agent-1\n"},
    {"image": "-v/etc:/etc"}, {"image": ""}, {"image": "img name"},
    {"extra_field": 1},
])  # fmt: skip
def test_a_tampered_record_is_refused(lab, change):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    record_file(lab).write_text(json.dumps(GOOD | change))
    with pytest.raises(ResumeRecordError):
        sessions.read_record(STUDENT)


@pytest.mark.parametrize("missing", list(GOOD))
def test_a_record_with_a_missing_field_is_refused(lab, missing):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    record_file(lab).write_text(
        json.dumps({k: v for k, v in GOOD.items() if k != missing})
    )
    with pytest.raises(ResumeRecordError):
        sessions.read_record(STUDENT)


def test_the_unmodified_good_record_reads(lab):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    record_file(lab).write_text(json.dumps(GOOD))
    assert sessions.read_record(STUDENT).restarts == 0


@pytest.mark.parametrize("fraction", [0, 0.1, 0.5, 0.9, 0.99])
def test_a_truncated_record_is_refused(lab, fraction):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    text = json.dumps(GOOD)
    record_file(lab).write_text(text[: int(len(text) * fraction)])
    with pytest.raises(ResumeRecordError):
        sessions.read_record(STUDENT)


@pytest.mark.parametrize(
    "content",
    [
        b"[]",
        b"null",
        b'{"a": 1',
        b"\xff\xfe\x00",
        b"x" * 100_000,
        b'{"state": "running"}',
    ],
)
def test_garbage_in_place_of_a_record_is_refused(lab, content):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    record_file(lab).write_bytes(content)
    with pytest.raises(ResumeRecordError):
        sessions.read_record(STUDENT)


def test_a_tampered_record_does_not_start_anything(lab):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    tamper(
        lab, model="claude-haiku-5-5 --dangerously-skip-permissions", state="running"
    )  # model is current config's, not the record's
    # The record's own model is ignored at start (the configuration's is used), so the
    # values that reach the command line are the configuration's, never the file's.
    start(lab, sessions, STUDENT)
    assert "--dangerously-skip-permissions" not in " ".join(claude_args(lab))
    assert "--model=claude-haiku-5-5" in claude_args(lab)


def test_a_record_with_a_bad_session_id_is_not_resumed(lab):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    tamper(lab, session_id="../../etc/passwd")
    with pytest.raises(ResumeRecordError):
        start(lab, sessions, STUDENT)
    assert (
        not lab.containers()
        and not lab.tmux_sessions()
        and not list((lab.sockets / "env").glob("*"))
    )


# ----------------------------------------------------------------- state transitions

REACH = {
    "stopped": lambda s: (s.start(STUDENT), s.stop(STUDENT, reason="test")),
    "paused": lambda s: (
        s.start(STUDENT),
        s.stop(STUDENT, reason="test", state="paused"),
    ),
    "running": lambda s: s.start(STUDENT),
    "replaced": lambda s: (
        s.start(STUDENT),
        s.stop(STUDENT, reason="test", state="replaced"),
    ),
}
# The moves the spec's four states allow (Section 3.4), written out here independently of the code.
LEGAL = {
    "stopped": {"running", "replaced"},
    "paused": {
        "running",
        "stopped",
        "paused",
        "replaced",
    },  # paused again: the owner's pause replaces the usage reason
    "running": {"running", "stopped", "paused", "replaced"},
    "replaced": set(),
}


def test_the_transition_table_is_the_one_written_out_here():
    assert {
        k: v for k, v in TRANSITIONS.items() if k is not None
    } == LEGAL and TRANSITIONS[None] == {"stopped"}


@pytest.mark.parametrize("old", list(LEGAL))
@pytest.mark.parametrize("new", ["running", "stopped", "paused", "replaced"])
def test_every_state_transition(lab, old, new):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    REACH[old](sessions)
    before = sessions.read_record(STUDENT)
    assert before.state == old
    pid_before = (
        lab.container(f"test-lab--{STUDENT}")["pid"] if lab.containers() else None
    )
    attempt = (
        (lambda: sessions.start(STUDENT))
        if new == "running"
        else (lambda: sessions.stop(STUDENT, reason="test", state=new))
    )
    if new in LEGAL[old]:
        after = attempt()
        assert after.state == new == sessions.read_record(STUDENT).state
        assert (
            bool(lab.containers()) == (new == "running") == sessions.is_running(STUDENT)
        )
        assert (lab.tmux_sessions() == [f"test-lab--{STUDENT}"]) == (new == "running")
        if (
            old == new == "running"
        ):  # a restart: a new container, the session resumed once more
            assert (
                lab.container(f"test-lab--{STUDENT}")["pid"] != pid_before
                and after.restarts == before.restarts + 1
            )
    else:
        with pytest.raises(ValueError, match=r"not allowed|cannot start"):
            attempt()
        assert sessions.read_record(STUDENT) == before
        assert bool(lab.containers()) == (old == "running")


def test_a_restart_of_a_session_whose_claude_writes_its_transcript_late_resumes_it(lab):
    """``start`` ends the old container before it chooses ``--resume`` or ``--session-id``: an old ``claude`` that writes its
    transcript after the choice but before it is ended would make the new one's ``--session-id`` fail ("already in use"; seen on
    a loaded machine). Here the fake ``claude`` writes its transcript 0.5 s late and ``podman rm`` waits 1.5 s before it signals."""
    sessions = lab.sessions()
    sessions.create(STUDENT)
    home = sessions.work_dir(STUDENT) / "home"
    home.mkdir(parents=True, exist_ok=True)
    (home / "transcript_delay").write_text("0.5")
    lab.control("rm_delay", "1.5")
    sessions.start(STUDENT)
    after = sessions.start(STUDENT)
    assert (
        after.state == "running" and after.restarts == 1
    )  # resumed: ``restarts`` counts the resumes


def test_stop_refuses_a_state_that_is_not_a_stop(lab):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    with pytest.raises(ValueError, match="stop records"):
        sessions.stop(STUDENT, reason="x", state="running")


def test_the_whole_life_of_an_agent(lab):
    sessions = lab.sessions()
    created = sessions.create(STUDENT)
    first = start(lab, sessions, STUDENT)
    new_args = claude_args(lab)
    assert (
        f"--session-id={created.session_id}" in new_args
        and "--system-prompt-snapshot=off" not in new_args
    )
    assert (
        (first.state, first.restarts) == ("running", 0)
        and first.started_at
        and first.stop_reason is None
    )
    stopped = sessions.stop(STUDENT, reason="owner_stop")
    assert (stopped.state, stopped.stop_reason, stopped.stopped_mid_turn) == (
        "stopped",
        "owner_stop",
        True,
    )
    assert stopped.stopped_at and not lab.containers() and not lab.tmux_sessions()
    resumed = start(lab, sessions, STUDENT)
    args = claude_args(lab)
    assert (
        f"--resume={created.session_id}" in args
        and "--system-prompt-snapshot=off" in args
    )
    assert not any(a.startswith("--session-id") for a in args)
    assert (resumed.restarts, resumed.session_id, resumed.started_at) == (
        1,
        created.session_id,
        first.started_at,
    )
    paused = sessions.stop(STUDENT, reason="usage_pause", state="paused")
    assert paused.state == "paused" and not lab.containers()
    assert start(lab, sessions, STUDENT).restarts == 2
    new_id = sessions.replace(STUDENT, cause="owner_replace")
    assert new_id == "student1-g2" and sessions.read_record(STUDENT).state == "replaced"
    assert (
        sessions.read_record(new_id).stop_reason == "created" and not lab.containers()
    )
    assert created.lab_api_agent_id not in lab.registry  # deregistered
    with pytest.raises(ValueError, match="replaced and cannot start"):
        start(lab, sessions, STUDENT)


def test_a_crash_before_the_container_leaves_a_record_that_is_started_new_not_resumed(
    lab,
):
    """``--resume`` of a session Claude never wrote would fail; so would ``--session-id`` of one it wrote."""
    sessions = lab.sessions()
    record = sessions.create(STUDENT)
    tamper(
        lab, state="running", started_at="2026-12-13T05:00:00Z"
    )  # what start left before the crash
    start(lab, sessions, STUDENT)
    assert f"--session-id={record.session_id}" in claude_args(lab)
    sessions.end(STUDENT)
    start(lab, sessions, STUDENT)  # now Claude has written the session
    assert f"--resume={record.session_id}" in claude_args(lab)


def test_a_crash_after_the_container_but_before_stop_is_recorded_resumes_the_session(
    lab,
):
    sessions = lab.sessions()
    record = sessions.create(STUDENT)
    start(lab, sessions, STUDENT)  # the container runs and Claude wrote its session ...
    leftover = lab.container(f"test-lab--{STUDENT}")["pid"]
    again = (
        lab.sessions()
    )  # ... then the lab manager died; a new one starts the agent again
    start(lab, again, STUDENT)
    assert (
        lab.container(f"test-lab--{STUDENT}")["pid"] != leftover
    )  # the leftover was ended
    assert lab.containers() == [f"test-lab--{STUDENT}"] and lab.tmux_sessions() == [
        f"test-lab--{STUDENT}"
    ]
    assert f"--resume={record.session_id}" in claude_args(lab)
    assert again.read_record(STUDENT).restarts == 1


def test_a_session_written_only_by_the_agent_cannot_change_the_session_id(lab):
    """The id comes from the record; the home is only asked whether a file of that id exists."""
    sessions = lab.sessions()
    record = sessions.create(STUDENT)
    other = lab.scratch / "agents" / STUDENT / "home" / ".claude" / "projects" / "-work"
    other.mkdir(parents=True)
    (other / f"{uuid.uuid4()}.jsonl").write_text("{}\n")  # a session of another id
    start(lab, sessions, STUDENT)
    assert f"--session-id={record.session_id}" in claude_args(lab)


# ------------------------------------------------------------------------- stop details


def test_stop_calls_wind_down_with_the_grace_period_after_writing_the_record(lab):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    start(lab, sessions, STUDENT)
    seen = {}

    def wind_down(agent_id, seconds):
        seen.update(
            agent=agent_id,
            seconds=seconds,
            state=sessions.read_record(STUDENT).state,
            up=bool(lab.containers()),
        )
        return True

    record = sessions.stop(STUDENT, reason="owner_stop", wind_down=wind_down)
    assert seen == {
        "agent": STUDENT,
        "seconds": pytest.approx(0.02 * 60),
        "state": "stopped",
        "up": True,
    }
    assert (
        record.stopped_mid_turn is False
        and sessions.read_record(STUDENT).stopped_mid_turn is False
    )
    assert not lab.containers()


def test_stop_ends_the_session_and_keeps_mid_turn_when_the_agent_did_not_finish(lab):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    start(lab, sessions, STUDENT)
    record = sessions.stop(
        STUDENT, reason="owner_stop", wind_down=lambda agent, seconds: False
    )
    assert (
        record.stopped_mid_turn is True
        and not lab.containers()
        and not lab.tmux_sessions()
    )


def test_stop_does_not_ask_an_agent_that_is_not_running(lab):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    start(lab, sessions, STUDENT)
    lab.container(f"test-lab--{STUDENT}")  # exists
    sessions.end(STUDENT)
    asked = []
    sessions.stop(
        STUDENT, reason="owner_stop", wind_down=lambda a, s: asked.append(a) or True
    )
    assert asked == []


def test_a_failing_wind_down_still_ends_the_session_and_the_record_says_stopped(lab):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    start(lab, sessions, STUDENT)

    def broken(agent_id, seconds):
        raise RuntimeError("hook failed")

    with pytest.raises(RuntimeError, match="hook failed"):
        sessions.stop(STUDENT, reason="owner_stop", wind_down=broken)
    assert not lab.containers() and sessions.read_record(STUDENT).state == "stopped"


def test_a_stop_that_crashes_after_the_record_leaves_a_session_the_cold_start_ends(lab):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    start(lab, sessions, STUDENT)
    tamper(
        lab,
        state="stopped",
        stop_reason="owner_stop",
        stopped_at="2026-12-13T05:00:00Z",
    )  # record written, session left
    assert lab.containers()
    records, errors = lab.sessions().load()
    assert not errors and lab.sessions().resume_all(records) == {}
    assert not lab.containers() and not lab.tmux_sessions()


def test_a_session_whose_container_died_is_not_running_and_can_be_started_again(lab):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    start(lab, sessions, STUDENT)
    subprocess.run(
        [
            lab.bin / "podman-hpc",
            "rm",
            "--force",
            "--time",
            "1",
            "--ignore",
            f"test-lab--{STUDENT}",
        ],
        env={"SCRATCH": str(lab.podman)},
        check=True,
    )
    deadline = time.monotonic() + 30
    while sessions.is_running(STUDENT) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not sessions.is_running(STUDENT)
    assert lab.tmux_sessions() == [
        f"test-lab--{STUDENT}"
    ]  # the dead pane stays (remain-on-exit) for its text
    pane = run_tmux(
        lab.sockets,
        "list-panes",
        "-t",
        f"=test-lab--{STUDENT}:",
        "-F",
        "#{pane_dead} #{pane_dead_status}",
    ).stdout.split()
    assert pane[0] == "1" and pane[1].isdigit()
    start(lab, sessions, STUDENT)
    assert sessions.is_running(STUDENT)


def test_tmux_targets_are_exact_matches(lab):
    sessions = lab.sessions()
    sessions.create("student1-g1")
    start(lab, sessions, "student1-g1")
    assert sessions.is_running("student1-g1") and not sessions.is_running(
        "student1-g10"
    )
    assert sessions.session_name("postdoc") == "test-lab--postdoc"
    ten = lab.sessions()
    ten.create("student1-g10")
    start(lab, ten, "student1-g10")
    ten.stop("student1-g10", reason="x")  # must not end student1-g1
    assert sessions.is_running("student1-g1")


# ------------------------------------------------------------------- start and failures


def test_start_runs_the_container_in_a_tmux_session_with_a_cleaned_environment(
    lab, spy
):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    start(lab, sessions, STUDENT)
    runs = [c for c in lab.podman_calls() if c["argv"][0] == "run"]
    allowed = {
        "PATH",
        "HOME",
        "SCRATCH",
        "USER",
        "PODMANHPC_MOUNT_PROGRAM",
        "LC_CTYPE",
        "LANG",
    }  # trial.podman_env, and the locale Python adds
    assert len(runs) == 1 and set(runs[0]["env"]) <= allowed
    assert {"PATH", "HOME", "SCRATCH", "USER"} <= set(runs[0]["env"])
    assert all(set(c["env"]) <= allowed for c in lab.podman_calls())
    tmux_new = next(c for c in spy if "new-session" in c)
    assert tmux_new[tmux_new.index("--") + 1 :][:2] == [
        "/usr/bin/env",
        "-i",
    ]  # tmux never hands over its own environment
    shell = tmux_new.index("/bin/sh")
    assert tmux_new[shell : shell + 4] == [
        "/bin/sh",
        "-c",
        'trap "" HUP; exec /usr/bin/env -i "$@"',
        "sh",
    ]  # D-216
    assert (
        tmux_new[tmux_new.index("-s") + 1] == f"test-lab--{STUDENT}"
        and "-d" in tmux_new
    )
    assert (
        ";" in tmux_new and "remain-on-exit" in tmux_new
    )  # the dead pane is kept for its text
    container = lab.container(f"test-lab--{STUDENT}")
    assert container["env_file_mode"] == "0o600"
    assert container["env"]["CLAUDE_CODE_OAUTH_TOKEN"] == DUMMY_TOKEN
    assert (
        container["env"]["THE_LAB_PASSWORD"]
        == (lab.state / "agents" / STUDENT / "proxy_token").read_text()
    )
    assert container["env"]["THE_LAB_USER"] == STUDENT
    assert not list(
        (lab.sockets / "env").glob("*")
    )  # deleted once the container exists


def test_start_gives_every_agent_its_own_clone_home_and_socket_folder(lab):
    sessions = lab.sessions()
    for agent_id in ("postdoc", STUDENT):
        sessions.create(agent_id)
        start(lab, sessions, agent_id)
    mounts = {
        a: lab.container(f"test-lab--{a}")["volumes"] for a in ("postdoc", STUDENT)
    }
    for agent_id, volumes in mounts.items():
        assert volumes["/work"].endswith(f"agents/{agent_id}/clone") and volumes[
            "/home/agent"
        ].endswith(f"agents/{agent_id}/home")
        assert volumes["/run/lab/sock"] == str(lab.sockets / "agents" / agent_id)
    assert mounts["postdoc"]["/work"] != mounts[STUDENT]["/work"]


def test_start_writes_the_first_run_state_once_and_a_resume_keeps_what_claude_added(
    lab,
):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    state = sessions.work_dir(STUDENT) / "home" / ".claude.json"
    assert not state.exists()
    start(lab, sessions, STUDENT)
    assert json.loads(state.read_text())["projects"]["/work"] == {
        "hasTrustDialogAccepted": True
    }
    assert state.stat().st_mode & 0o777 == 0o600
    state.write_text('{"numStartups": 5}')  # what Claude Code writes in a session
    sessions.stop(STUDENT, reason="x")
    start(lab, sessions, STUDENT)
    assert state.read_text() == '{"numStartups": 5}'


def test_nothing_secret_is_on_any_command_line(lab, spy):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    start(lab, sessions, STUDENT)
    sessions.stop(STUDENT, reason="x")
    start(lab, sessions, STUDENT)
    proxy_token = (lab.state / "agents" / STUDENT / "proxy_token").read_text()
    every = [
        a for call in [*spy, *(c["argv"] for c in lab.podman_calls())] for a in call
    ]
    assert not any(DUMMY_TOKEN in a or proxy_token in a for a in every)
    assert not any(
        a.startswith(("CLAUDE_CODE_OAUTH_TOKEN", "THE_LAB_PASSWORD")) for a in every
    )
    # and not in the pane's text, which the owner may read
    assert (
        DUMMY_TOKEN
        not in run_tmux(
            lab.sockets, "capture-pane", "-p", "-t", f"=test-lab--{STUDENT}:"
        ).stdout
    )


def test_the_command_replaces_claude_and_nothing_else(lab):
    lab.token_file.write_text(
        REHEARSAL_TOKEN + "\n"
    )  # a scripted command goes with the placeholder only
    sessions = lab.sessions(
        config=sessions_module.LabManagerConfig(
            stop_grace_minutes=0.02,
            admission_min_free_gib=0,
            agent_command=["claude", "--version"],
        )
    )
    sessions.create(STUDENT)
    start(lab, sessions, STUDENT)
    assert claude_args(lab) == ["claude", "--version"]


def test_a_container_that_fails_to_start_once_is_started_again(lab):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    lab.control("fail_next", "1")
    record = start(lab, sessions, STUDENT)
    runs = [c for c in lab.podman_calls() if c["argv"][0] == "run"]
    assert record.state == "running" and len(runs) == 2 and sessions.is_running(STUDENT)
    assert not list((lab.sockets / "env").glob("*"))


def test_two_transient_failures_are_survived_and_three_are_not(lab):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    lab.control("fail_next", "2")
    assert start(lab, sessions, STUDENT).state == "running"
    sessions.stop(STUDENT, reason="x")
    lab.control("fail_next", "3")
    with pytest.raises(
        SessionStartError, match=r"attempt 3 of 3.*netlink: Unexpected sequence number"
    ):
        start(lab, sessions, STUDENT)
    assert (
        sessions.read_record(STUDENT).state == "stopped"
        and sessions.read_record(STUDENT).stop_reason == "start_failed"
    )
    assert (
        not lab.containers()
        and not lab.tmux_sessions()
        and not list((lab.sockets / "env").glob("*"))
    )


def test_a_container_that_always_fails_is_given_up_without_retrying_other_errors(lab):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    lab.control("fail_always", "Error: image not known")
    with pytest.raises(SessionStartError, match="image not known"):
        start(lab, sessions, STUDENT)
    assert (
        len([c for c in lab.podman_calls() if c["argv"][0] == "run"]) == 1
    )  # only pasta's error is retried
    record = sessions.read_record(STUDENT)
    assert (record.state, record.stop_reason) == ("stopped", "start_failed")
    assert not lab.containers() and not lab.tmux_sessions()
    (
        lab.podman / "fake_podman" / "fail_always"
    ).unlink()  # and the agent can be started once the cause is fixed
    assert start(lab, sessions, STUDENT).state == "running"


def test_a_container_that_never_appears_times_out(lab, monkeypatch):
    monkeypatch.setattr(sessions_module, "START_TIMEOUT_S", 0.3)
    sessions = lab.sessions()
    sessions.create(STUDENT)
    lab.control("delay", "30")  # the fake podman-hpc takes 30 s to create the container
    with pytest.raises(SessionStartError, match="did not appear in time"):
        start(lab, sessions, STUDENT)
    assert (
        sessions.read_record(STUDENT).stop_reason == "start_failed"
        and not lab.tmux_sessions()
    )


def test_a_token_file_that_others_can_read_is_refused_before_anything_starts(lab):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    lab.token_file.chmod(0o644)
    with pytest.raises(ValueError, match="mode 600"):
        start(lab, sessions, STUDENT)
    assert (
        not lab.containers()
        and not lab.podman_calls()
        and sessions.read_record(STUDENT).state == "stopped"
    )


def test_a_token_file_that_is_a_link_is_refused(lab):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    real = lab.token_file.with_name("real")
    real.write_text(DUMMY_TOKEN)
    real.chmod(0o600)
    lab.token_file.unlink()
    lab.token_file.symlink_to(real)
    with pytest.raises(ValueError, match="regular file"):
        start(lab, sessions, STUDENT)


def test_an_empty_token_is_refused(lab):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    lab.token_file.write_text("\n")
    with pytest.raises(ValueError, match="bad env-file entry"):
        start(lab, sessions, STUDENT)
    assert not list((lab.sockets / "env").glob("*"))


def test_a_missing_role_file_fails_before_anything_changes(lab):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    (lab.root / "roles" / "student.md").unlink()
    with pytest.raises(ValueError, match="bad or missing mount"):
        start(lab, sessions, STUDENT)
    assert sessions.read_record(STUDENT).state == "stopped" and not lab.tmux_sessions()


def test_a_leftover_env_file_from_a_crash_is_replaced(lab):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    (lab.sockets / "env").mkdir(mode=0o700)
    (lab.sockets / "env" / f"{STUDENT}.env").write_text("old")
    assert start(lab, sessions, STUDENT).state == "running"


@pytest.mark.parametrize("where", ["profile", "override", "missing profile"])
def test_an_unsupported_model_refuses_the_agents_section_before_any_agent_starts(
    lab, where
):
    """S9: a profile or override naming a model outside ``supported_models``, or an active profile that does not exist, is refused when ``lab.yaml`` loads."""
    raw = lab.sessions().agents.model_dump()
    if where == "profile":
        raw["profiles"][raw["profile"]]["student"]["model"] = "gpt-9"
    elif where == "override":
        raw["overrides"] = {"student1-g1": {"model": "gpt-9", "effort": "low"}}
    else:
        raw["profile"] = "nowhere"
    with pytest.raises(
        ValueError, match="gpt-9" if where != "missing profile" else "nowhere"
    ):
        AgentsConfig.model_validate(raw)


def test_overrides_win_in_the_order_agent_then_role_then_profile(lab):
    sessions = lab.sessions()
    agents = sessions.agents.model_copy(
        update={
            "overrides": {
                "student": ModelEffort(model="claude-sonnet-5-5", effort="high"),
                STUDENT: ModelEffort(model="claude-opus-5-5", effort="max"),
            }
        }
    )
    assert agents.model_for(STUDENT).model == "claude-opus-5-5"
    assert agents.model_for("student2-g1").effort == "high"
    assert agents.model_for("postdoc").model == "claude-haiku-5-5"


# -------------------------------------------------------------------------- admission


def test_low_memory_delays_a_start_and_changes_nothing(lab, monkeypatch, spy):
    sessions = lab.sessions(
        config=sessions_module.LabManagerConfig(admission_min_free_gib=4)
    )
    sessions.create(STUDENT)
    spy.clear()
    monkeypatch.setattr(sessions_module, "free_memory_gib", lambda: 3.99)
    before = sessions.read_record(STUDENT)
    with pytest.raises(AdmissionDelayed, match=r"3\.99 GiB free, 4\.0 needed"):
        start(lab, sessions, STUDENT)
    assert (
        sessions.read_record(STUDENT) == before and not spy and not lab.podman_calls()
    )
    assert not (lab.sockets / "env").exists() or not list(
        (lab.sockets / "env").glob("*")
    )


def test_exactly_the_minimum_is_enough(lab, monkeypatch):
    sessions = lab.sessions(
        config=sessions_module.LabManagerConfig(admission_min_free_gib=4)
    )
    sessions.create(STUDENT)
    monkeypatch.setattr(sessions_module, "free_memory_gib", lambda: 4.0)
    assert start(lab, sessions, STUDENT).state == "running"


def test_waiting_agents_start_in_admission_order_and_none_jumps_ahead(lab, monkeypatch):
    sessions = lab.sessions(
        config=sessions_module.LabManagerConfig(admission_min_free_gib=4)
    )
    ids = [
        "student1-g1",
        "student2-g1",
        "skeptic-RP-001",
        "postdoc",
        "reviewer-RV-001",
    ]
    for agent_id in ids:
        sessions.create(agent_id)
    free = iter(
        [1.0, 1.0, 9.0, 1.0, 9.0, 1.0, 9.0, 9.0, 1.0, 9.0, 1.0, 9.0]
    )  # memory frees and fills again
    monkeypatch.setattr(sessions_module, "free_memory_gib", lambda: next(free))
    started = []
    real = Sessions.start

    def start(self, agent_id):
        record = real(self, agent_id)
        started.append(agent_id)
        return record

    monkeypatch.setattr(Sessions, "start", start)
    assert sessions.start_in_order(ids) == {}
    assert started == [
        "postdoc",
        "reviewer-RV-001",
        "skeptic-RP-001",
        "student1-g1",
        "student2-g1",
    ]


def test_the_wait_for_memory_ends_when_the_lab_manager_stops(lab, monkeypatch):
    sessions = lab.sessions(
        config=sessions_module.LabManagerConfig(admission_min_free_gib=4)
    )
    sessions.create(STUDENT)
    monkeypatch.setattr(sessions_module, "free_memory_gib", lambda: 0.5)
    monkeypatch.setattr(sessions_module, "ADMISSION_POLL_S", 30.0)
    threading.Timer(0.2, sessions.stopping.set).start()
    began = time.monotonic()
    assert sessions.start_in_order([STUDENT]) == {}
    assert (
        time.monotonic() - began < 20
    )  # the poll is 30 s and the bug waits for a whole one
    assert not lab.containers()


def test_one_agent_that_cannot_start_does_not_keep_the_others_down(lab):
    sessions = lab.sessions()
    for agent_id in ("postdoc", STUDENT):
        sessions.create(agent_id)
    (lab.root / "roles" / "postdoc.md").unlink()
    failures = sessions.start_in_order(["postdoc", STUDENT])
    assert list(failures) == ["postdoc"] and isinstance(failures["postdoc"], ValueError)
    assert lab.containers() == [f"test-lab--{STUDENT}"]


# --------------------------------------------------------------- registration, catch-up


def test_ensure_registered_keeps_an_id_the_server_knows(lab):
    sessions = lab.sessions()
    record = sessions.create(STUDENT)
    lab.requests.clear()
    assert sessions.ensure_registered(STUDENT) == record
    assert [m for m, *_ in lab.requests] == ["GET"]


def test_an_id_the_server_lost_is_registered_again_and_the_record_follows(lab):
    sessions = lab.sessions()
    record = sessions.create(STUDENT)
    lab.registry.clear()  # the server lost every registration
    lab.requests.clear()
    new = sessions.ensure_registered(STUDENT)
    assert (
        new.lab_api_agent_id != record.lab_api_agent_id
        and new.lab_api_agent_id in lab.registry
    )
    assert sessions.read_record(STUDENT).lab_api_agent_id == new.lab_api_agent_id
    assert [m for m, *_ in lab.requests] == [
        "GET",
        "POST",
        "POST",
    ]  # known? no; resume it? unknown; a new one
    assert lab.requests[1][2]["resume_agent_id"] == record.lab_api_agent_id
    assert (
        lab.registry[new.lab_api_agent_id]["pid"] is None
    )  # start-up pruning never retires it


def test_the_lab_manager_identity_is_registered_once_and_again_when_lost(lab):
    sessions = lab.sessions()
    first = sessions.lab_manager_api_id()
    assert (
        sessions.lab_manager_api_id() == first
        and lab.registry[first]["role"] == "lab_manager"
    )
    assert (lab.state / "lab_manager_api_id").read_text().strip() == first
    assert len([r for r in lab.requests if r[0] == "POST"]) == 1
    lab.registry.clear()
    second = sessions.lab_manager_api_id()
    assert (
        second != first
        and (lab.state / "lab_manager_api_id").read_text().strip() == second
    )


def test_an_unreachable_server_is_an_error_not_a_new_agent(lab):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    original = sessions.api

    sessions.api = httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(500, json={})),
        base_url="http://x",
    )
    with pytest.raises(httpx.HTTPStatusError):
        sessions.ensure_registered(STUDENT)
    sessions.api = original


def test_replace_refuses_everything_but_students_and_a_second_replace(lab):
    sessions = lab.sessions()
    sessions.create("postdoc")
    with pytest.raises(ValueError, match="only students"):
        sessions.replace("postdoc", cause="owner_replace")
    with pytest.raises(ValueError, match="a replacement's cause is one of"):
        sessions.replace(
            STUDENT, cause="replaced"
        )  # the word of a record written before D-281 is no cause to write
    sessions.create(STUDENT)
    assert sessions.replace(STUDENT, cause="owner_replace") == "student1-g2"
    assert (
        sessions.replace(STUDENT, cause="owner_replace") == "student1-g2"
    )  # never started (its proxy socket may have failed): repeatable
    assert sessions.read_record("student1-g2").stop_reason == "created"
    start(lab, sessions, "student1-g2")
    with pytest.raises(ValueError, match="already replaced by student1-g2"):
        sessions.replace(STUDENT, cause="owner_replace")
    assert sessions.replace("student1-g2", cause="owner_replace") == "student1-g3"


def test_a_replace_that_a_crash_interrupted_is_finished_by_calling_it_again(
    lab, monkeypatch
):
    """Crash after the old record says ``replaced`` but before the successor exists."""
    sessions = lab.sessions()
    old = sessions.create(STUDENT)
    start(lab, sessions, STUDENT)
    # A scoped patch: ``monkeypatch.undo()`` would also undo the fixture's PATH, after which
    # ``podman-hpc`` is the real one on Perlmutter and missing in CI.
    with monkeypatch.context() as patch:
        patch.setattr(
            Sessions,
            "create",
            lambda self, agent_id: (_ for _ in ()).throw(KeyboardInterrupt),
        )
        with pytest.raises(KeyboardInterrupt):
            sessions.replace(STUDENT, cause="owner_replace")
    assert sessions.read_record(STUDENT).state == "replaced" and not lab.containers()
    assert not (lab.state / "agents" / "student1-g2").exists()
    again = lab.sessions()
    assert again.replace(STUDENT, cause="owner_replace") == "student1-g2"
    assert again.read_record("student1-g2").state == "stopped"
    assert again.read_record(STUDENT).stop_reason == "owner_replace"
    assert old.lab_api_agent_id not in lab.registry


def test_deregister_deletes_a_registration_and_an_unknown_id_is_fine(lab):
    sessions = lab.sessions()
    record = sessions.create(STUDENT)
    sessions.deregister(record.lab_api_agent_id)
    assert lab.requests[-1][0] == "DELETE" and lab.requests[-1][2] == {"keep_worktree": "false", "keep_branch": "false"}  # the lab never uses the server's worktree  # fmt: skip
    sessions.deregister(record.lab_api_agent_id)  # the server answers 404: already gone
    assert record.lab_api_agent_id not in lab.registry
    failing = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(500, json={})), base_url="http://x")  # fmt: skip
    sessions.api = failing
    with pytest.raises(httpx.HTTPStatusError):
        sessions.deregister("agent-1")
    sessions.deregister("agent-1", best_effort=True)  # logged, not raised


@pytest.mark.parametrize("how", ["submitted", "limit_reached", "mark_submitted"])
def test_a_checker_is_deregistered_when_its_assignment_is_over_and_not_before(lab, how):
    sessions = lab.sessions()
    api_id = sessions.create("skeptic-RP-001").lab_api_agent_id
    start(lab, sessions, "skeptic-RP-001")
    if how == "mark_submitted":
        sessions.stop("skeptic-RP-001", reason="budget_review")
        assert api_id in lab.registry  # it waits for more budget and runs again
        sessions.mark_submitted("skeptic-RP-001")
    else:
        sessions.stop("skeptic-RP-001", reason=how)
    assert api_id not in lab.registry and is_over(
        sessions.read_record("skeptic-RP-001")
    )
    stopped = sessions.create("skeptic-RP-002")
    start(lab, sessions, "skeptic-RP-002")
    sessions.stop("skeptic-RP-002", reason="owner_stop")
    assert (
        stopped.lab_api_agent_id in lab.registry
    )  # stopped by the owner: it may be resumed


def test_a_checker_stopped_for_a_limit_keeps_its_registration_during_the_grace_time(
    lab,
):
    sessions = lab.sessions()
    api_id = sessions.create("skeptic-RP-001").lab_api_agent_id
    start(lab, sessions, "skeptic-RP-001")
    seen = []
    sessions.stop("skeptic-RP-001", reason="limit_reached", wind_down=lambda agent, seconds: seen.append(api_id in lab.registry) or True)  # fmt: skip
    assert (
        seen == [True] and api_id not in lab.registry
    )  # it answers the wind-down on its registration; the last stop deletes it


def test_a_stop_that_finishes_a_crashed_stop_of_another_reason_deregisters_only_a_final_record(
    lab,
):
    sessions = lab.sessions()
    api_id = sessions.create("skeptic-RP-001").lab_api_agent_id
    start(lab, sessions, "skeptic-RP-001")
    sessions.stop("skeptic-RP-001", reason="owner_stop")
    sessions.wind_down_file("skeptic-RP-001").write_text(
        "0"
    )  # the crash left the file; the record says owner_stop
    sessions.stop("skeptic-RP-001", reason="limit_reached")
    assert sessions.read_record("skeptic-RP-001").stop_reason == "owner_stop" and api_id in lab.registry  # fmt: skip


def test_a_registry_that_holds_only_the_agents_that_can_still_run_never_reaches_the_cap(
    lab,
):
    """Many replacements and finished checkers on a server that allows five (the real one 64, ``THE_LAB_MAX_AGENTS``)."""
    lab.max_agents = 5
    sessions = lab.sessions()
    sessions.create("postdoc")
    agent = STUDENT
    sessions.create(agent)
    for _ in range(10):  # replacements
        agent = sessions.replace(agent, cause="owner_replace")
        assert len(lab.registry) == 2
    for number in range(1, 21):  # 20 audits, each over before the next is made
        sessions.create(f"skeptic-RP-{number:03d}")
        sessions.mark_submitted(f"skeptic-RP-{number:03d}")
    assert len(lab.registry) == 2


def test_a_registration_the_server_refuses_leaves_no_clone_and_a_failed_clone_leaves_no_registration(
    lab,
):
    sessions = lab.sessions()
    lab.max_agents = 0  # the cap is reached
    with pytest.raises(httpx.HTTPStatusError, match="429"):
        sessions.create(STUDENT)
    assert not (
        lab.scratch / "agents" / STUDENT / "clone"
    ).exists()  # a repeated call clones at its own commit, not at this one's
    assert not (lab.state / "agents" / STUDENT / "resume.json").exists()
    lab.max_agents = 64
    with pytest.raises(RuntimeError, match="git checkout failed"):
        sessions.create(STUDENT, ("--detach", "0" * 40))  # a commit the mirror lacks
    assert lab.registry == {}
    assert sessions.create(STUDENT).lab_api_agent_id in lab.registry


def test_replace_stops_a_running_student_through_the_wind_down(lab):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    start(lab, sessions, STUDENT)
    asked = []
    sessions.replace(
        STUDENT, cause="owner_replace", wind_down=lambda a, s: asked.append(a) or True
    )
    assert asked == [STUDENT] and not lab.containers()
    assert sessions.read_record(STUDENT).stop_reason == "owner_replace"


def test_the_catch_up_text_comes_from_the_record_and_is_capped(lab):
    sessions = lab.sessions(catch_up_events=lambda agent, seq: [f"event after {seq}"])
    sessions.create(STUDENT)
    start(lab, sessions, STUDENT)
    sessions.stop(STUDENT, reason="usage_pause", state="paused")
    start(lab, sessions, STUDENT)
    text = sessions.catch_up_text(STUDENT)
    assert (
        "resume number 1" in text
        and "usage_pause" in text
        and "middle of a step" in text
    )
    assert "event after 0" in text and "lab_state" in text
    big = lab.sessions(catch_up_events=lambda agent, seq: ["é" * 10_000])
    capped = big.catch_up_text(STUDENT)
    assert len(capped.encode()) <= 8192 and capped.startswith("[lab]")


def test_the_catch_up_after_a_crash_says_the_agent_was_stopped_mid_turn_now(lab):
    """A session the lab manager lost is a stop; an older, finished stop must not be reported."""
    sessions = lab.sessions()
    sessions.create(STUDENT)
    start(lab, sessions, STUDENT)
    sessions.stop(STUDENT, reason="owner_stop", wind_down=lambda a, s: True)
    start(lab, sessions, STUDENT)  # running again; then the lab manager dies
    again = lab.sessions()
    start(lab, again, STUDENT)
    record = again.read_record(STUDENT)
    assert record.stop_reason == "lab_restart" and record.stopped_mid_turn
    text = again.catch_up_text(STUDENT)
    assert (
        "lab_restart" in text
        and "middle of a step" in text
        and "owner_stop" not in text
    )
    assert record.restarts == 2


def test_the_catch_up_says_the_step_was_finished_when_the_agent_confirmed_it(lab):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    start(lab, sessions, STUDENT)
    sessions.stop(STUDENT, reason="owner_stop", wind_down=lambda a, s: True)
    assert "you had finished your step" in sessions.catch_up_text(STUDENT)


# ------------------------------------------------------------------ load and resume_all


def test_load_separates_valid_records_from_refused_ones(lab):
    sessions = lab.sessions()
    for agent_id in ("postdoc", STUDENT, "student2-g1"):
        sessions.create(agent_id)
    record_file(lab, "student2-g1").write_text("{")  # truncated
    record_file(lab, STUDENT).unlink()  # missing
    records, errors = sessions.load()
    assert list(records) == ["postdoc"] and sorted(errors) == [STUDENT, "student2-g1"]
    assert all(isinstance(e, ResumeRecordError) for e in errors.values())


def test_resume_all_starts_running_and_never_started_agents_only(lab):
    sessions = lab.sessions()
    ids = ["postdoc", "student1-g1", "student2-g1", "student3-g1", "student4-g1"]
    for agent_id in ids:
        sessions.create(agent_id)
    start(lab, sessions, "postdoc")  # running when the lab manager dies
    start(
        lab, sessions, "student2-g1"
    )  # its record then says stopped, but the container is left
    tamper(
        lab,
        "student2-g1",
        state="stopped",
        stop_reason="owner_stop",
        stopped_at="2026-12-13T05:00:00Z",
    )
    start(lab, sessions, "student3-g1")
    sessions.stop("student3-g1", reason="usage_pause", state="paused")
    start(lab, sessions, "student4-g1")
    sessions.stop("student4-g1", reason="replaced", state="replaced")
    # student1-g1 was created and never started.
    assert "test-lab--student2-g1" in lab.containers()
    again = lab.sessions()
    records, errors = again.load()
    assert not errors and again.resume_all(records) == {}
    assert sorted(lab.containers()) == ["test-lab--postdoc", "test-lab--student1-g1"]
    assert again.read_record("postdoc").restarts == 1  # resumed
    assert again.read_record("student1-g1").restarts == 0  # started new
    assert f"--session-id={again.read_record('student1-g1').session_id}" in claude_args(
        lab, "student1-g1"
    )


def test_resume_all_retries_an_agent_whose_container_did_not_start(lab):
    """A transient failure at one cold start must not keep the agent down at every later one."""
    sessions = lab.sessions()
    sessions.create(STUDENT)
    lab.control("fail_always", "Error: image not known")
    with pytest.raises(SessionStartError):
        sessions.start(STUDENT)
    assert sessions.read_record(STUDENT).stop_reason == "start_failed"
    (lab.podman / "fake_podman" / "fail_always").unlink()
    records, _ = sessions.load()
    assert sessions.resume_all(records) == {}
    assert lab.containers() == [f"test-lab--{STUDENT}"]
    assert sessions.read_record(STUDENT).state == "running"


def test_the_lab_manager_id_file_is_validated_before_it_reaches_a_url(lab):
    sessions = lab.sessions()
    (lab.state / "lab_manager_api_id").write_text("../agents/x?y\n")
    with pytest.raises(ValueError, match=r"the_lab\.api id"):
        sessions.lab_manager_api_id()
    assert not lab.requests


def test_resume_all_ends_the_container_of_an_agent_that_should_not_run(lab):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    start(lab, sessions, STUDENT)
    tamper(
        lab,
        state="paused",
        stop_reason="usage_pause",
        stopped_at="2026-12-13T05:00:00Z",
    )
    records, _ = sessions.load()
    sessions.resume_all(records)
    assert not lab.containers() and not lab.tmux_sessions()


def test_resume_all_does_not_end_the_container_of_an_agent_the_owner_resumed_since_the_records_were_read(
    lab,
):
    """The records are read before the control socket is up; an owner's ``resume`` in between."""
    sessions = lab.sessions()
    sessions.create(STUDENT)
    start(lab, sessions, STUDENT)
    tamper(
        lab,
        state="paused",
        stop_reason="usage_pause",
        stopped_at="2026-12-13T05:00:00Z",
    )
    records, _ = sessions.load()
    tamper(
        lab, state="running", stop_reason=None, stopped_at=None
    )  # the owner's resume
    sessions.resume_all(records)
    assert lab.containers() == [f"test-lab--{STUDENT}"]


def test_resume_all_waits_for_the_agents_lock_before_ending_a_container(lab):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    start(lab, sessions, STUDENT)
    tamper(lab, state="paused", stop_reason="usage_pause", stopped_at="2026-12-13T05:00:00Z")  # fmt: skip
    records, _ = sessions.load()
    with sessions._lock(STUDENT):  # a start or stop of this agent is under way
        thread = threading.Thread(target=sessions.resume_all, args=(records,))
        thread.start()
        thread.join(0.5)
        assert thread.is_alive() and lab.containers()
    thread.join(30)
    assert not lab.containers()


# ---------------------------------------------------------------------- the real tmux CLI


def test_run_tmux_uses_the_sockets_folder_and_checks(lab):
    with pytest.raises(subprocess.CalledProcessError):
        run_tmux(lab.sockets, "kill-session", "-t", "=nothing")
    assert (
        run_tmux(lab.sockets, "kill-session", "-t", "=nothing", check=False).returncode
        == 1
    )


def test_two_threads_starting_the_same_agent_do_not_race(lab):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    results = [
        start(lab, sessions, STUDENT).state
    ]  # alone and first: a start only resumes a session whose transcript exists (see ``start``)
    threads = [
        threading.Thread(
            target=lambda: results.append(start(lab, sessions, STUDENT).state)
        )
        for _ in range(3)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results == ["running"] * 4 and lab.containers() == [f"test-lab--{STUDENT}"]
    assert (
        sessions.read_record(STUDENT).restarts == 3
    )  # started once, resumed three times, none lost


def test_advance_events_moves_the_cursor_forward_only_and_keeps_the_rest_of_the_record(
    lab,
):
    sessions = lab.sessions()
    before = sessions.create(STUDENT)
    sessions.advance_events(STUDENT, 5)
    sessions.advance_events(STUDENT, 3)  # an old ack arriving late
    sessions.advance_events(STUDENT, 5)
    after = sessions.read_record(STUDENT)
    assert (
        after.last_event_seq == 5
        and after.model_copy(update={"last_event_seq": 0}) == before
    )
    sessions.advance_events(STUDENT, 9)
    assert sessions.read_record(STUDENT).last_event_seq == 9
    with pytest.raises(ValueError):
        sessions.advance_events("not an agent", 1)


def test_advance_events_does_not_wait_for_the_lock_of_a_stop_or_a_start(lab):
    """The cursor move is skipped while another thread holds the agent's lock (the news is told again later)."""
    sessions = lab.sessions()
    sessions.create(STUDENT)
    held, done = threading.Event(), threading.Event()

    def hold():
        with sessions._lock(STUDENT):
            held.set()
            done.wait(30)

    thread = threading.Thread(target=hold)
    thread.start()
    held.wait(30)
    sessions.advance_events(STUDENT, 5)  # returns at once
    done.set()
    thread.join()
    assert sessions.read_record(STUDENT).last_event_seq == 0


# ------------------------------------------------------------------------------ revive


def kill_the_container(lab, sessions, agent_id=STUDENT):
    """End the agent's (fake) container and wait until its pane is dead; return the container's old pid."""
    pid = lab.container(f"test-lab--{agent_id}")["pid"]
    os.kill(pid, signal.SIGKILL)
    deadline = time.monotonic() + 30
    while sessions.is_running(agent_id) and time.monotonic() < deadline:
        time.sleep(0.02)
    assert not sessions.is_running(agent_id)
    return pid


def test_revive_does_nothing_for_a_healthy_agent(lab):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    start(lab, sessions)
    calls = len(lab.podman_calls())
    assert sessions.revive(STUDENT) is None
    assert len(lab.podman_calls()) == calls


@pytest.mark.parametrize("how", ["stopped", "paused"])
def test_revive_leaves_an_agent_whose_record_says_it_is_not_running(lab, how):
    """A stop or pause writes its record before it ends the container, so a dead pane under it is not a death."""
    sessions = lab.sessions()
    sessions.create(STUDENT)
    start(lab, sessions)
    sessions.stop(
        STUDENT, reason="owner_pause" if how == "paused" else "owner_stop", state=how
    )
    calls = len(lab.podman_calls())
    assert sessions.revive(STUDENT) is None
    assert (
        sessions.read_record(STUDENT).state == how and len(lab.podman_calls()) == calls
    )


def test_revive_starts_a_dead_agent_again_with_its_session_and_returns_the_pane_text(
    lab,
):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    start(lab, sessions)
    old = kill_the_container(lab, sessions)
    text = sessions.revive(STUDENT)
    assert (
        text is not None and "missing" not in text
    )  # a killed fake container leaves no text; the pane was read
    assert lab.container(f"test-lab--{STUDENT}")["pid"] != old and sessions.is_running(
        STUDENT
    )
    assert (
        sessions.read_record(STUDENT).state == "running"
        and sessions.read_record(STUDENT).restarts >= 1
    )


def test_revive_says_so_when_the_tmux_session_is_gone_altogether(lab):
    sessions = lab.sessions()
    sessions.create(STUDENT)
    start(lab, sessions)
    kill_the_container(lab, sessions)
    run_tmux(
        sessions.sockets, "kill-session", "-t", f"={sessions.session_name(STUDENT)}"
    )
    assert sessions.revive(STUDENT) == "the tmux session was missing"
    assert sessions.is_running(STUDENT)


def test_revive_leaves_a_dead_agent_for_the_next_check_when_memory_is_short(
    lab, monkeypatch
):
    sessions = lab.sessions(
        config=sessions_module.LabManagerConfig(admission_min_free_gib=4)
    )
    sessions.create(STUDENT)
    monkeypatch.setattr(sessions_module, "free_memory_gib", lambda: 100.0)
    start(lab, sessions)
    kill_the_container(lab, sessions)
    monkeypatch.setattr(sessions_module, "free_memory_gib", lambda: 3.0)
    with pytest.raises(AdmissionDelayed):
        sessions.revive(STUDENT)
    assert sessions.read_record(STUDENT).state == "running" and not sessions.is_running(
        STUDENT
    )


def test_the_agent_folder_limits_are_settings_with_checked_values():
    config = sessions_module.LabManagerConfig()
    assert (config.agent_folder_max_gib, config.agent_folder_max_files) == (10, 200_000)
    for bad in ({"agent_folder_max_gib": 0}, {"agent_folder_max_files": 0}, {"agent_folder_max_files": 1.5}):  # fmt: skip
        with pytest.raises(ValueError):
            sessions_module.LabManagerConfig(**bad)


def test_end_kills_the_session_only_once_the_container_client_has_exited(
    lab, monkeypatch
):
    """D-117 (live run, 21 Dec 2026): the ``podman run`` client unmounts the image's layers as it exits, and killing its
    tmux session at once left one ``squashfuse_ll`` mount per container. ``end`` waits for the dead pane, at most
    ``CLIENT_EXIT_S``."""
    sessions = lab.sessions()
    sessions.create(STUDENT)
    start(lab, sessions, STUDENT)
    seen, answers = [], [False, False, True]
    real_tmux = sessions_module.run_tmux

    def dying(sockets, name):
        seen.append("dead?")
        return answers.pop(0) if answers else True

    def tmux(sockets, *args, **kwargs):
        if args[0] == "kill-session":
            seen.append("kill")
        return real_tmux(sockets, *args, **kwargs)

    monkeypatch.setattr(sessions_module, "pane_dead", dying)
    monkeypatch.setattr(sessions_module, "run_tmux", tmux)
    sessions.end(STUDENT)
    assert seen == ["dead?", "dead?", "dead?", "kill"]
    answers[:] = [
        False
    ] * 100_000  # a client that never exits (the start's own checks see it alive too)
    monkeypatch.setattr(sessions_module, "CLIENT_EXIT_S", 1.0)
    start(lab, sessions, STUDENT)
    pane = int(wait_for(lambda: real_tmux(lab.sockets, "list-panes", "-t", f"=test-lab--{STUDENT}:", "-F", "#{pane_pid}").stdout.strip(), "the pane's command"))  # fmt: skip
    signals, real_kill = [], os.kill
    monkeypatch.setattr(sessions_module.os, "kill", lambda pid, sig: (signals.append((pid, sig)), real_kill(pid, sig))[1])  # fmt: skip
    sessions.end(STUDENT)
    assert seen[-1] == "kill" and not lab.tmux_sessions()
    # D-216: the client ignores SIGHUP, so one still alive at the deadline is sent SIGTERM itself (not its group).
    assert signals == [(pane, signal.SIGTERM)]
