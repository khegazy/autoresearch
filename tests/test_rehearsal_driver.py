"""Tests of the dress rehearsal's driver (``tests/rehearsal/run.py``) with the fake podman-hpc, tmux and Slurm.

The source is a made-up private repository (never the test lab's). Nothing here starts a lab, a container or a job; the
lab's own commands (``start``, ``stop``, ``restore``, ``resume``) are replaced by a recorder, and a recorder wraps
``subprocess.run`` so that every external command can be counted.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import os
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
import types
from datetime import datetime
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from autoresearch.control import PauseRecord, Reading, Window, read_pause
from autoresearch.durable import JsonlLog
from autoresearch.lab_manager import process_start
from autoresearch.pings import emit
from autoresearch.records import append_decision, recover_notebook
from autoresearch.submission import Settings, SiteSettings
from autoresearch.trial import utc_now
from build_roles import APPROVAL_PER_BATCH, build_private_role_file

from agent import FAILED, GO, STEPS, USAGE_REQUEST
from helpers import (
    GIT_IDENTITY,
    ROLES,
    SUBMISSION_LAB,
    SUBMISSION_SITE,
    fake_slurm,
    write_fake,
)

spec = importlib.util.spec_from_file_location(
    "rehearsal_run", Path(__file__).parent / "rehearsal" / "run.py"
)
rr = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = rr  # a dataclass looks its module up here
spec.loader.exec_module(rr)
REAL_LAB_CLI, REAL_CTX, REAL_LAUNCH = rr.lab_cli, rr.Ctx, rr.launch_lease
# The driver's names as run.py defined them, for the last test of this file.
LOADED = dict(vars(rr))

AGENT_IMAGE = "localhost/autoresearch-agent@sha256:" + "a" * 64


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", repo, *args], check=True, capture_output=True, text=True, env={**os.environ, **GIT_IDENTITY})  # fmt: skip
    return done.stdout


class Rig:
    """A made-up test lab (read-only), a clean worktree, the fakes on ``PATH`` and a driver context over them."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        tmp_path = tmp_path.resolve()
        self.tmp = tmp_path
        pa, sa = tmp_path / "pa", tmp_path / "sa"
        self.source, self.sa = pa / "private" / "test-lab", sa
        self.podman = sa / "podman"
        self.sites = pa / "private" / "sites"
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        for name, fake in (("tmux", "tmux"), ("podman-hpc", "podman_hpc")):
            write_fake(self.bin, name, fake)
        (self.bin / "busctl").write_text("#!/bin/sh\necho 'b false'\n")
        (self.bin / "busctl").chmod(0o755)
        self.slurm = fake_slurm().install(self.bin, tmp_path / "home")
        (self.podman / "fake_podman").mkdir(parents=True)
        (self.podman / "fake_podman" / "images").write_text(f"{AGENT_IMAGE}\nlocalhost/trial@sha256:{'d' * 64}\n")  # fmt: skip
        (tmp_path / "the_lab" / "the_lab").mkdir(parents=True)
        (tmp_path / "the_lab" / "the_lab" / "__init__.py").write_text("")
        monkeypatch.setenv("PATH", f"{self.bin}:{os.environ['PATH']}")
        monkeypatch.setenv("PYTHONPATH", str(tmp_path / "the_lab"))
        monkeypatch.setattr(rr, "POLL_S", 0.01)
        monkeypatch.setattr(
            rr, "launch_lease", lambda ctx: None
        )  # no test starts a real lease (a detached process that sleeps for 3 hours); the ones about it put the real one back
        monkeypatch.setattr(rr, "MINUTE", 0.02)
        self.sites.mkdir(parents=True)
        site = {
            **SUBMISSION_SITE,
            "mail": {
                "sendmail": "/usr/sbin/sendmail",
                "owner": "OWNER-ADDRESS-TO-BE-SET",
            },
        }
        site["qos"] = {
            **site["qos"],
            "shared": {"name": "shared", "max_gpus": 2},
            "short": {**site["qos"]["short"], "max_running": 5},
        }  # Phase 2's prepare sets the debug QOS to 2
        site["containers"] = {**site["containers"], "podman_scratch": str(self.podman), "agent_flags": ["--network=none"]}  # fmt: skip
        (self.sites / "perlmutter.yaml").write_text(yaml.safe_dump(site))
        self.source.mkdir(parents=True)
        (self.source / "lab.yaml").write_text(yaml.safe_dump({
            **SUBMISSION_LAB,
            "templates": {"poisson": {**SUBMISSION_LAB["templates"]["poisson"], "seconds_per_step": 0.0035}, "tests": {**SUBMISSION_LAB["templates"]["poisson"], "max_steps": 1}},  # a review test's template runs one round
            "lab": {**SUBMISSION_LAB["lab"], "professor": "stand_in"},  # a test lab: ``lab_manager.scripted`` is allowed
            "paths": {"site_file": str(self.sites / "perlmutter.yaml"), "scratch": str(sa / "labs" / "test-lab"), "notebook": str(pa / "notebooks" / "test-lab"),
                      "library": str(pa / "library"), "the_lab_python": sys.executable, "backup_dir": str(tmp_path / "cfs" / "backups")},
            "agents": {"image": AGENT_IMAGE, "profiles": {"testing": {role: {"model": "claude-haiku-5-5", "effort": "low"} for role in ROLES}}},
            "lab_manager": {"admission_min_free_gib": 0},
            "pings": {"slack": True, "audiences": {"professor": {"normal": ["inbox"], "urgent": ["inbox"]}, "owner": {"normal": ["slack"], "urgent": ["slack", "email"]}}},
            "digest": {"time": "07:00", "timezone": "America/Los_Angeles"},
        }))  # fmt: skip
        (self.source / ".gitignore").write_text(
            "backups/\nstate/\nsecrets/\nlogin_node.txt\n"
        )
        for repo in (self.source, self.sites):
            git(repo, "init", "-q", "-b", "main")
            git(repo, "add", "-A")
            git(repo, "commit", "-qm", "made up")
        self.worktree = tmp_path / "worktree"
        (self.worktree / "hooks").mkdir(parents=True)
        (self.worktree / "hooks" / "x").write_text("x")
        subprocess.run(
            ["git", "init", "-q", "-b", "main", str(self.worktree)], check=True
        )
        git(self.worktree, "add", "-A")
        git(self.worktree, "commit", "-qm", "clean")
        self.ctx = rr.Ctx(sa / "rehearsal", self.source, worktree=self.worktree)
        monkeypatch.setattr(
            rr, "Ctx", partial(REAL_CTX, worktree=self.worktree)
        )  # `main` builds its own
        self.calls: list[list[str]] = []
        real = self.real_run = subprocess.run

        def recorder(argv, **kwargs):
            self.calls.append([Path(argv[0]).name, *map(str, argv[1:])])
            return real(argv, **kwargs)

        monkeypatch.setattr(subprocess, "run", recorder)
        self.lab_commands: list[tuple[str, ...]] = []
        monkeypatch.setattr(rr, "lab_cli", self.lab_cli)
        self.keep: list[subprocess.Popen] = []

    def lab_cli(self, ctx, command, *args, **kw) -> str:
        """The fake lab command: records it, and ``pause`` and ``resume`` write and remove a real ``state/pause.json`` (each pause with its own ``since``)."""
        self.lab_commands.append((command, *args))
        pause = ctx.state / "pause.json"
        if command == "pause":
            pause.parent.mkdir(parents=True, exist_ok=True)
            n = sum(c[0] == "pause" for c in self.lab_commands)
            pause.write_text(PauseRecord(cause="command", since=f"2026-12-24T10:00:{n:02d}Z", hold_queue=True).model_dump_json())  # fmt: skip
        elif command == "resume":
            pause.unlink(missing_ok=True)
        return ""

    def run_count(self, program: str, *first: str) -> int:
        """How many external commands began with ``program`` and these arguments."""
        return sum(
            call[0] == program and call[1 : 1 + len(first)] == list(first)
            for call in self.calls
        )

    def process(self, *words: str) -> int:
        """Start a process that sleeps and has ``words`` in its command line; return its pid (it is reaped when it ends)."""
        child = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(120)", *words],
            start_new_session=True,
        )
        threading.Thread(target=child.wait, daemon=True).start()
        self.keep.append(child)
        return child.pid

    def container(self, name: str) -> None:
        """A running container of the fake podman-hpc."""
        folder = self.podman / "fake_podman" / "containers"
        folder.mkdir(exist_ok=True)
        (folder / f"{name}.json").write_text(json.dumps({"pid": self.process(name), "status": "running"}))  # fmt: skip

    def containers(self) -> list[str]:
        return rr.containers(self.ctx)

    def serve(self, sockets: Path) -> int:
        """A fake ``serve``: a process whose command line names the instance, and its lock record."""
        pid = self.process("autoresearch.lab_manager", "serve", str(self.ctx.private))
        self.ctx.state.mkdir(parents=True, exist_ok=True)
        record = {"host": socket.gethostname(), "pid": pid, "process_start": process_start(pid), "sockets": str(sockets), "started_at": "2026-12-15T00:00:00Z"}  # fmt: skip
        (self.ctx.state / "serve.lock").write_text(json.dumps(record))
        return pid

    def agent_record(self, agent: str, **fields: object) -> None:
        folder = self.ctx.state / "agents" / agent
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "resume.json").write_text(json.dumps({"state": "running", "session_id": f"s-{agent}", "started_at": "2026-12-15T00:00:00Z", "stop_reason": None, "stopped_mid_turn": False, **fields}))  # fmt: skip

    def event(
        self, name: str, subject: str = "x", summary: str = "", **data: object
    ) -> None:
        self.ctx.state.mkdir(parents=True, exist_ok=True)
        emit(
            JsonlLog(self.ctx.state / "events.jsonl"),
            name,
            subject,
            summary or name,
            data=data,
        )

    def decide(
        self,
        kind: str,
        by: str,
        target: str = "x",
        value: object = None,
        **more: object,
    ) -> None:
        recover_notebook(self.ctx.notebook)
        append_decision(JsonlLog(self.ctx.notebook / "decisions.jsonl"), kind=kind, by=by, target=target, value=value, **more)  # fmt: skip

    def journal(
        self,
        agent: str,
        step: str,
        state: str = "done",
        at: str = "2026-12-15T00:00:00Z",
        **saved: object,
    ) -> None:
        """Append a line of the scripted program's ``steps.jsonl`` for ``agent``, in the home the driver reads."""
        folder = rr.folder_of(self.ctx, agent)
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / STEPS).open("a") as file:
            file.write(
                json.dumps(
                    {
                        "step": step,
                        "state": state,
                        "at": at,
                        **({"saved": saved} if saved else {}),
                    }
                )
                + "\n"
            )

    def finish(self) -> None:
        for child in self.keep:
            child.kill()
        self.real_run(["chmod", "-R", "u+w", str(self.tmp)], check=False)


def clock_at(monkeypatch, hour: int, minute: int) -> None:
    """Pin the driver's clock: ``prepare`` refuses digest and backup times after midnight, so a test run late in the day must not depend on the real time."""

    class Fixed(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 15, hour, minute, tzinfo=tz)

    monkeypatch.setattr(rr, "datetime", Fixed)


@pytest.fixture
def rig(tmp_path, monkeypatch):
    clock_at(monkeypatch, 9, 0)
    built = Rig(tmp_path, monkeypatch)
    built.real_run(
        ["chmod", "-R", "a-w", str(built.source), str(built.sites)], check=True
    )  # the real lab is only read
    yield built
    built.finish()


def argv(rig, stage: str, *extra: str) -> list[str]:
    return [stage, "--root", str(rig.ctx.root), "--source", str(rig.source), *extra]


@pytest.fixture
def prepared(rig):
    rr.main(argv(rig, "preflight"))
    rr.main(argv(rig, "prepare"))
    return rig


# ---------------------------------------------------------------------------------------------- preflight


def test_preflight_passes_on_a_clean_worktree_with_everything_in_place(rig, capsys):
    rr.preflight(rig.ctx)
    assert "preflight ok" in capsys.readouterr().out


def test_preflight_refuses_an_unclean_worktree(rig):
    (rig.worktree / "edit.txt").write_text("uncommitted")
    with pytest.raises(rr.StageError, match="uncommitted changes"):
        rr.preflight(rig.ctx)


def test_preflight_refuses_a_queued_job_of_any_name(rig):
    rig.slurm.set(**{"squeue.out": "999 someones-other-job PENDING\n"})
    with pytest.raises(rr.StageError, match="queued or running"):
        rr.preflight(rig.ctx)


def test_preflight_refuses_a_missing_image(rig):
    (rig.podman / "fake_podman" / "images").write_text(f"{AGENT_IMAGE}\n")
    with pytest.raises(rr.StageError, match="images not in the podman store"):
        rr.preflight(rig.ctx)


def test_preflight_refuses_a_missing_the_lab_api_install(rig, monkeypatch):
    monkeypatch.delenv("PYTHONPATH")
    with pytest.raises(rr.StageError, match="import the_lab"):
        rr.preflight(rig.ctx)


@pytest.mark.parametrize(
    "where",
    ["scratch", "notebook", "backup_dir", "source", "inside the scratch folder"],
)
def test_preflight_refuses_a_root_that_overlaps_the_real_lab(rig, where):
    paths = yaml.safe_load((rig.source / "lab.yaml").read_text())["paths"]
    root = {"source": rig.source, "inside the scratch folder": Path(paths["scratch"]) / "rehearsal"}.get(where) or Path(paths[where])  # fmt: skip
    rig.ctx.root = root
    with pytest.raises(rr.StageError, match="overlaps"):
        rr.preflight(rig.ctx)


# ----------------------------------------------------------------------------------------------- prepare


def test_prepare_builds_an_instance_the_lab_accepts_that_sends_nothing_outside(
    prepared,
):
    ctx, root = prepared.ctx, prepared.ctx.root
    lab, site = rr.load_config(ctx.private)  # the lab's own models
    settings = rr.raw(ctx.private)
    assert Settings.model_validate(settings).lab.instance == "rehearsal"
    assert (
        SiteSettings.model_validate(
            yaml.safe_load(lab.paths.site_file.read_text())
        ).qos.shared
        is None
    )
    assert site.mail is None and settings["pings"]["slack"] is False
    assert all("email" not in c for a in settings["pings"]["audiences"].values() for c in (*a["normal"], *a["urgent"]))  # fmt: skip
    assert lab.lab_manager.agent_command == [
        "/usr/bin/python3",
        "-I",
        "/opt/lab/role.md",
    ]
    assert lab.paths.hooks_dir == prepared.worktree / "hooks"
    assert settings["acceptance"]["seeds"] == rr.SEEDS_PER_ARM and {k: t["max_steps"] for k, t in settings["templates"].items()} == {"poisson": rr.TRIAL_STEPS, "tests": 1}  # fmt: skip
    for key in (
        "scratch",
        "notebook",
        "library",
        "backup_dir",
        "role_dir",
        "site_file",
    ):
        assert (
            root in getattr(lab.paths, key).parents
        )  # only scratch paths under the given root
    token = ctx.private.parent / "secrets" / "claude_token"
    assert (
        token.read_text().strip() == rr.REHEARSAL_TOKEN
        and stat.S_IMODE(token.stat().st_mode) == 0o600
    )
    for folder in (
        root,
        ctx.private.parent,
        ctx.private,
        ctx.private.parent / "secrets",
        ctx.private.parent / "sites",
        root / "roles",
    ):
        assert stat.S_IMODE(folder.stat().st_mode) == 0o700, folder
    assert sorted(p.name for p in (root / "roles").iterdir()) == [
        "postdoc.md",
        "standin.md",
        "student.md",
    ]
    assert (
        git(ctx.private, "log", "--oneline").count("\n") == 2
    )  # the source's commit and one of settings
    assert git(ctx.private, "status", "--porcelain") == "" and git(ctx.private.parent / "sites", "status", "--porcelain") == ""  # fmt: skip


def test_prepare_refuses_a_digest_or_backup_time_after_midnight(rig, monkeypatch):
    rr.main(argv(rig, "preflight"))
    clock_at(monkeypatch, 23, 30)
    with pytest.raises(SystemExit, match="after midnight"):
        rr.main(argv(rig, "prepare"))


def test_prepare_reads_the_real_lab_and_never_writes_it(prepared):
    assert not os.access(
        prepared.source / "lab.yaml", os.W_OK
    )  # the rig made it read-only and prepare succeeded
    assert "rehearsal" not in (prepared.source / "lab.yaml").read_text()
    assert git(prepared.source, "status", "--porcelain") == ""


def test_prepare_with_the_probe_runs_the_fake_claude_as_the_probe_with_its_limits_file_in_place_before_any_pause(
    rig,
):
    rig.ctx.probe = True
    rr.prepare(rig.ctx)
    lab, _ = rr.load_config(
        rig.ctx.private
    )  # the lab's own models take usage.probe_command
    assert lab.usage.lab_reading == "probe_session" and lab.usage.probe_command == [sys.executable, str(rig.worktree / "tests" / "fakes" / "claude.py")]  # fmt: skip
    limits = json.loads(
        (rig.ctx.lab / "usage-reader" / "probe_limits.json").read_text()
    )
    assert limits["five_hour"]["used_percentage"] == 90 and all(w["resets_at"] > 0 for w in limits.values())  # fmt: skip


def test_validation_refuses_slack_a_mail_channel_and_a_path_outside_the_root(prepared):
    ctx = prepared.ctx
    path = ctx.private / "lab.yaml"
    settings = yaml.safe_load(path.read_text())
    settings["pings"]["slack"] = True
    settings["pings"]["audiences"]["owner"]["urgent"] = ["email"]
    settings["paths"]["notebook"] = str(prepared.tmp / "elsewhere")
    path.write_text(yaml.safe_dump(settings))
    git(ctx.private, "commit", "-qam", "unsafe")
    with pytest.raises(rr.StageError) as error:
        rr.validate_instance(ctx)
    assert "Slack is on" in str(error.value) and "paths.notebook is outside" in str(
        error.value
    )


def test_a_scripted_agents_failed_file_stops_a_wait_at_once_with_its_text(prepared):
    folder = prepared.ctx.lab / "agents" / "student1-g1" / "home" / ".rehearsal"
    folder.mkdir(parents=True)
    (folder / "FAILED").write_text("step 7: the lab refused the note")
    with pytest.raises(rr.StageError, match="step 7: the lab refused the note"):
        rr.expect(prepared.ctx, "anything", lambda: False, 5)


def test_a_wait_goes_on_after_one_failing_command_and_names_the_last_error_at_a_timeout(
    prepared,
):
    answers = iter([rr.StageError("squeue is busy"), "yes"])

    def condition():
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    assert rr.expect(prepared.ctx, "something", condition, 1) == "yes"
    with pytest.raises(rr.StageError, match=r"last error: squeue is busy"):
        rr.expect(
            prepared.ctx,
            "something",
            lambda: (_ for _ in ()).throw(rr.StageError("squeue is busy")),
            0.5,
        )


def test_the_longest_wait_depends_on_the_phase(prepared):
    """Phase 2's early reviews run one after another, each behind a debug job that can queue for about 18 minutes (J6b): 60 minutes there, 20 at phase 1."""
    ctx = prepared.ctx
    assert (rr.MAX_WAIT_MIN[1], rr.MAX_WAIT_MIN[2]) == (20, 60)
    assert rr.expect(ctx, "anything", lambda: True, 20)
    with pytest.raises(
        ValueError, match="no wait is longer than 20 minutes at phase 1"
    ):
        rr.expect(ctx, "anything", lambda: True, 21)
    ctx.phase = 2
    assert rr.expect(ctx, "anything", lambda: True, 60)
    with pytest.raises(
        ValueError, match="no wait is longer than 60 minutes at phase 2"
    ):
        rr.expect(ctx, "anything", lambda: True, 61)


# ------------------------------------------------------------------------------ stages, markers, dry runs


def test_a_stage_whose_predecessor_has_not_finished_stops_with_a_message(rig):
    with pytest.raises(SystemExit, match="run `start` first"):
        rr.main(argv(rig, "flow"))


def test_a_finished_stage_is_not_run_again(rig, capsys):
    rr.main(argv(rig, "preflight"))
    queued = rig.run_count("squeue")
    rr.main(argv(rig, "preflight"))
    assert (
        rig.run_count("squeue") == queued and "already done" in capsys.readouterr().out
    )


def test_prepare_twice_clones_and_commits_once(rig, capsys):
    rr.main(argv(rig, "preflight"))
    rr.main(argv(rig, "prepare"))
    rr.main(argv(rig, "prepare"))
    rr.main(argv(rig, "prepare"))
    assert (
        rig.run_count("git", "clone") == 1 and "already done" in capsys.readouterr().out
    )


def test_a_half_built_instance_is_not_built_over(prepared):
    (prepared.ctx.root / "driver" / "prepare.json").unlink()
    with pytest.raises(rr.StageError, match="did not finish"):
        rr.prepare(prepared.ctx)


@pytest.mark.parametrize(
    "stage",
    [
        s
        for s in rr.STAGES
        if s
        not in (
            "prepare",
            "phase2",
            "phase3",
            "lease",
            "live-prepare",
            "live-check",
            "live-rebuild-role",
        )
    ],
)  # phase2 and phase3 are stages of a phase 2 and a phase 3 instance: see their own tests; the lease is not run by hand; the live stages refuse a dry run
def test_dry_run_runs_no_command_for_any_stage(prepared, monkeypatch, capsys, stage):
    def refuse(*args, **kwargs):
        raise AssertionError(f"a dry run ran {args}")

    (prepared.ctx.root / "driver" / f"{stage}.json").unlink(missing_ok=True)
    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(
        rr, "lab_cli", REAL_LAB_CLI
    )  # its `run` prints instead of running
    rr.main(argv(prepared, stage, "--dry-run"))
    assert "would run" in capsys.readouterr().out or stage == "digest"
    assert not (prepared.ctx.root / "driver" / f"{stage}.json").exists()


def test_dry_run_of_prepare_prints_the_clone_and_writes_nothing(
    rig, monkeypatch, capsys
):
    monkeypatch.setattr(
        subprocess, "run", lambda *a, **k: pytest.fail("a dry run ran a command")
    )
    rr.main(argv(rig, "prepare", "--dry-run"))
    assert (
        "would run: git clone" in capsys.readouterr().out and not rig.ctx.root.exists()
    )


def test_the_driver_refuses_every_command_that_is_not_listed(rig):
    for command in (
        ["pkill", "-f", "rehearsal"], ["scancel", "-u", "me"], ["scancel", "12ab"], ["podman-hpc", "rm", "-a"],
        ["podman-hpc", "rm", "--force", "--time", "10", "test-lab--postdoc"], ["tmux", "-S", "x", "kill-server"],
        ["tmux", "-S", "x", "kill-session", "-t", "rehearsal--postdoc"], ["tmux", "-S", "x", "kill-session", "-t", "=test-lab--postdoc"],
        ["kill", "-KILL", "0"], ["kill", "-KILL", "-1"], ["rm", "-rf", "/"],
    ):  # fmt: skip
        with pytest.raises(RuntimeError, match="refused"):
            rr.run(rig.ctx, command)
    assert not rig.calls


# ------------------------------------------------------------------------------------- cleanup


def test_cleanup_removes_only_what_has_the_rehearsals_prefix(prepared):
    rig, sockets = prepared, prepared.tmp / "ar-0123456789abcdef"
    sockets.mkdir()
    (sockets / "tmux.sock").write_text("")
    rr.marker(rig.ctx, "start", sockets=str(sockets))
    for name in (
        "rehearsal--postdoc",
        "rehearsal--student1-g1",
        "test-lab--postdoc",
        "other",
    ):
        rig.container(name)
    for name in ("rehearsal--serve", "rehearsal--s6", "test-lab--serve"):
        subprocess.run(["tmux", "-S", f"{sockets}/tmux.sock", "new-session", "-d", "-s", name, "--", "sleep", "60"], check=True)  # fmt: skip
    rig.slurm.set(**{"squeue.out": "101 thelab-rehearsal--visible-1.1 RUNNING\n102 thelab-test-lab--visible-1.1 RUNNING\n103 thelab-rehearsal--hidden-1.1 PENDING\n104 interactive R\n"})  # fmt: skip
    ours = rig.process("--uds", f"{sockets}/thelab.sock")
    foreign = rig.process("--uds", f"{rig.tmp}/other/thelab.sock")
    rig.calls.clear()
    try:
        rr.cleanup(rig.ctx)
        assert sorted(rig.containers()) == ["other", "test-lab--postdoc"]
        assert rig.slurm.calls("scancel") == ["scancel 101", "scancel 103"]
        folder = sockets / "fake_tmux"
        assert sorted(p.stem for p in folder.glob("*.json")) == ["test-lab--serve"]
        assert (
            rig.run_count("kill", "-TERM", str(ours)) == 1
            and rig.run_count("kill", "-TERM", str(foreign)) == 0
        )
        assert not any(
            call[0] == "kill" and call[2] not in {str(ours)} for call in rig.calls
        )
        assert rig.ctx.root.exists()  # the files go only with --remove-root
    finally:
        subprocess.run(["tmux", "-S", f"{sockets}/tmux.sock", "kill-session", "-t", "=test-lab--serve"], check=False)  # fmt: skip


def test_cleanup_twice_removes_nothing_more_and_remove_root_removes_the_root(prepared):
    prepared.container("rehearsal--postdoc")
    rr.cleanup(prepared.ctx)
    prepared.calls.clear()
    rr.cleanup(prepared.ctx)
    assert (
        prepared.run_count("podman-hpc", "rm") == 0
        and prepared.run_count("scancel") == 0
    )
    prepared.ctx.remove_root = True
    subprocess.run(["chmod", "-R", "u+w", str(prepared.ctx.root)], check=True)
    rr.cleanup(prepared.ctx)
    assert not prepared.ctx.root.exists() and prepared.source.exists()


# --------------------------------------------------------------- actions that are not harmless twice


def test_case_1_kills_serve_once_however_often_the_stage_runs(prepared, monkeypatch):
    rig, sockets = prepared, prepared.tmp / "ar-aaaaaaaaaaaaaaaa"
    sockets.mkdir()
    rig.decide("config_reload", "stand_in")
    rig.decide("budget_allocation", "postdoc", "student1-g1", {"problem": "P-001", "node_hours_milli": 5000, "trials": 50})  # fmt: skip
    rig.decide("approval", "stand_in", "AR-0001", "approve", request_sha256="a" * 64)
    for name in (
        "relay.sent",
        "approval.needed",
        "approval.decided",
        "approach.proposed",
        "approach.proposed",
    ):
        rig.event(name)
    for agent in rr.CAST:
        rig.agent_record(agent)
    rig.slurm.set(**{"squeue.out": "201 thelab-rehearsal--visible-1.1 RUNNING\n202 thelab-rehearsal--visible-1.2 PENDING\n"})  # fmt: skip
    first = rig.serve(sockets)
    started = []

    def start_again(
        ctx, command, *args, **kwargs
    ):  # the real `start` is replaced: it makes a new serve on the same sockets folder
        started.append(command)
        if command == "start":
            started.append(rig.serve(sockets))

    monkeypatch.setattr(rr, "lab_cli", start_again)
    with pytest.raises(
        rr.StageError, match="0 agents were not resumed"
    ):  # the restart event is not there: the stage waits and fails
        rr.flow(rig.ctx)
    assert rig.run_count("kill", "-KILL", str(first)) == 1 and started[0] == "start"
    second = started[1]
    with pytest.raises(rr.StageError, match="0 agents were not resumed"):
        rr.flow(rig.ctx)
    assert rig.run_count("kill", "-KILL") == 1  # not again, and the new serve lives
    assert os.path.exists(f"/proc/{second}") and started.count("start") == 1
    assert json.loads((rig.ctx.root / "driver" / "kill-serve.json").read_text())[
        "sockets"
    ] == str(sockets)


def test_case_2_removes_the_container_once_and_case_3_writes_its_request_once(prepared):
    rig = prepared
    rig.container("rehearsal--student2-g1")
    for agent in rr.CAST:
        rig.agent_record(agent)
    with pytest.raises(rr.StageError, match="started the student again"):
        rr.recover(rig.ctx)
    assert (
        rig.run_count("podman-hpc", "rm") == 1
        and "rehearsal--student2-g1" not in rig.containers()
    )
    rig.event("agent.died", "student2-g1", "student2-g1 died and was started again: x")
    rig.container("rehearsal--student2-g1")
    # the restarted program wrote its `resume` line:
    rig.journal("student2-g1", "resume", at="2999-01-01T00:00:00Z")
    with pytest.raises(rr.StageError, match="paused for usage"):
        rr.recover(rig.ctx)
    request = rr.folder_of(rig.ctx, "student1-g1") / USAGE_REQUEST
    assert json.loads(request.read_text())["five_hour"]["used_percentage"] == 95
    request.rename(request.with_suffix(".done"))  # the program acted
    with pytest.raises(rr.StageError, match="paused for usage"):
        rr.recover(rig.ctx)
    assert (
        rig.run_count("podman-hpc", "rm") == 1 and not request.exists()
    )  # no second kill, no second request
    assert rig.lab_commands == []  # the pause never began, so no `resume`


@pytest.mark.parametrize(("gap", "problem"), [(60, None), (1, "about 60 s apart")])
def test_case_3_with_the_probe_takes_the_restart_times_from_the_programs_journals(
    prepared, monkeypatch, gap, problem
):
    """A record keeps the time of the *first* start (``started_at``), so the stagger can only be read from the `resume` lines."""
    rig, ctx, soon = prepared, prepared.ctx, time.time() + 10
    settings = rr.raw(ctx.private)
    settings["usage"]["lab_reading"] = "probe_session"
    (ctx.private / "lab.yaml").write_text(yaml.safe_dump(settings))
    rr.marker(ctx, "kill-container", died=0)
    rig.event("agent.died", "student2-g1", "student2-g1 died and was started again")
    rig.container("rehearsal--student2-g1")
    rig.journal("student2-g1", "resume", at=utc_now(soon))  # case 2: after the kill
    for agent in rr.CAST:
        rig.agent_record(agent)

    def pause():  # the status line of student1 reached the lab: every agent is paused, the stand-in too
        for agent in rr.CAST:
            rig.agent_record(agent, state="paused", stop_reason="usage")
        (ctx.state / "pause.json").write_text(json.dumps({"cause": "usage"}))

    def unpause():  # the lab's own reading: 90 percent, the pause ends, the agents start one after the other
        reading = Reading(at=utc_now(), five_hour=Window(used_percentage=90), seven_day=Window(used_percentage=40))  # fmt: skip
        (ctx.state / "lab_reading.json").write_text(reading.model_dump_json())
        for number, agent in enumerate(rr.CAST[:3]):
            rig.journal(agent, "resume", at=utc_now(soon + 3600 + gap * number))
            rig.agent_record(agent)
        rig.agent_record("standin")
        (ctx.state / "pause.json").unlink()

    real_expect = rr.expect

    def expect(ctx_, what, *rest, **kwargs):
        found = real_expect(ctx_, what, *rest, **kwargs)
        if what.startswith("case 2: its record runs"):
            pause()
        if what.startswith("case 3: the lab is paused"):
            unpause()  # the lab's cycle comes while the driver waits for the next thing
        return found

    monkeypatch.setattr(rr, "expect", expect)
    if problem:
        with pytest.raises(rr.StageError, match=problem):
            rr.recover(ctx)
    else:
        rr.recover(ctx)
    assert (
        rig.lab_commands == []
    )  # no `resume` of the owner: the lab's own reading ended the pause


def test_s7_cancels_the_pending_job_by_id_once_and_leaves_other_jobs_alone(prepared):
    rig = prepared
    rig.slurm.set(**{"squeue.out": "301 thelab-rehearsal--visible-2.1 PENDING\n302 thelab-test-lab--visible-1.1 PENDING\n"})  # fmt: skip
    rig.slurm.set(**{"squeue.out": "301 thelab-rehearsal--visible-2.1 PENDING\n"})
    first = rr.catch_job(rig.ctx, "s7-1", "a pending job", 0.5, cancel=True)
    assert first == {**first, "id": "301", "state": "PENDING"} and rig.slurm.calls(
        "scancel"
    ) == ["scancel 301"]
    again = rr.catch_job(
        rig.ctx, "s7-1", "a pending job", 0.5, cancel=True
    )  # a rerun of the stage
    assert again["id"] == "301" and rig.slurm.calls("scancel") == ["scancel 301"]


def test_s7_does_not_cancel_a_job_that_already_runs_and_does_not_take_s3s_job(prepared):
    rig = prepared
    rig.slurm.set(**{"squeue.out": "400 thelab-rehearsal--visible-1.1 RUNNING\n"})
    s3 = rr.catch_job(rig.ctx, "s3", "s3's job", 0.5, cancel=False)
    assert s3["id"] == "400"
    rig.slurm.set(**{"squeue.out": "400 thelab-rehearsal--visible-1.1 RUNNING\n401 thelab-rehearsal--visible-2.1 RUNNING\n"})  # fmt: skip
    s7 = rr.catch_job(rig.ctx, "s7-1", "s7's job", 0.5, cancel=True)
    assert (s7["id"], s7["state"]) == ("401", "RUNNING") and rig.slurm.calls(
        "scancel"
    ) == []


def test_case_4_damages_the_message_file_once(prepared, monkeypatch):
    rig, ctx = prepared, prepared.ctx
    backups = Path(rr.raw(ctx.private)["paths"]["backup_dir"])
    (backups / "2026-12-15").mkdir(parents=True)
    (backups / "2026-12-15" / "MANIFEST.json").write_text("{}")
    (backups / "2026-12-15" / "visible").mkdir()
    whole = b'{"messages": [1, 2, 3, 4, 5, 6, 7, 8]}'
    (backups / "2026-12-15" / "visible" / "messages.json").write_bytes(whole)
    live = ctx.lab / "project" / ".the_lab" / "messages.json"
    live.parent.mkdir(parents=True)
    live.write_bytes(whole)
    for agent in rr.CAST:
        rig.agent_record(
            agent,
            state="stopped",
            stop_reason="owner_stop",
            stopped_mid_turn=agent == "standin",
        )

    seen_at_restore = []

    def lab_command(
        ctx_, command, *args, **kwargs
    ):  # the lab's restore puts the backup's copy back and records it
        rig.lab_commands.append((command, *args))
        if command == "restore":
            seen_at_restore.append(live.read_bytes())
            live.write_bytes(
                (backups / "2026-12-15" / "visible" / "messages.json").read_bytes()
            )
            (backups / "lost" / "t").mkdir(parents=True)
            (backups / "lost" / "t" / "record.json").write_text('{"completed": true}')

    monkeypatch.setattr(rr, "lab_cli", lab_command)
    with pytest.raises(
        rr.StageError, match="serve runs again"
    ):  # the fake lab never starts: the stage ends there
        rr.restore(ctx)
    assert seen_at_restore == [
        whole[: len(whole) // 2]
    ]  # it was damaged before the restore
    assert (
        live.read_bytes() == whole
        and (ctx.root / "driver" / "messages.before.json").read_bytes() == whole
    )
    with pytest.raises(rr.StageError, match="serve runs again"):
        rr.restore(ctx)
    assert [c[0] for c in rig.lab_commands].count(
        "restore"
    ) == 1 and live.read_bytes() == whole  # not damaged or restored again
    assert (ctx.root / "driver" / "damage.json").exists()


# ------------------------------------------------------------------------------------------------ phase 2


def private_folder(
    tmp: Path, agents: tuple[str, ...] = ("student3-g1", "skeptic")
) -> Path:
    """A made-up folder of private scenarios outside the public repository: the planter's and a checker's (keyed by its role)."""
    folder = tmp / "private-scenarios"
    folder.mkdir()
    for agent in agents:
        role = "student" if agent.startswith("student") else agent
        (folder / f"{agent}.json").write_text(
            json.dumps(
                {"agent": agent, "role": role, "steps": [{"name": "a", "typed": True}]}
            )
        )
    return folder


@pytest.fixture
def prepared2(rig):
    rr.main(argv(rig, "preflight"))
    rr.main(
        argv(
            rig,
            "prepare",
            "--phase",
            "2",
            "--private-scenarios",
            str(private_folder(rig.tmp)),
        )
    )
    return rig


def test_the_stage_order_is_coherent_every_stage_has_a_predecessor_that_is_a_stage():
    assert set(rr.PREDECESSOR) == set(rr.STAGES) - {
        "preflight",
        "cleanup",
        "lease",
        "live-prepare",
        "live-check",
        "live-rebuild-role",
    }
    assert set(rr.PREDECESSOR.values()) <= set(rr.STAGES) and set(
        rr.STAGE_PHASE
    ) <= set(rr.STAGES)
    for stage in rr.PREDECESSOR:  # every chain ends at preflight, without a loop
        chain = [stage]
        while chain[-1] in rr.PREDECESSOR:
            chain.append(rr.PREDECESSOR[chain[-1]])
            assert len(set(chain)) == len(chain), chain
        assert chain[-1] == "preflight", chain
    assert rr.PREDECESSOR["phase2"] == "start" and rr.PREDECESSOR["flow"] == "start"


def test_a_dry_run_of_prepare_at_phase_2_loads_the_derived_settings_through_the_labs_models(
    rig, monkeypatch, capsys
):
    seen = {}
    real = rr.load_config

    def spy(folder):
        seen["settings"], seen["site"] = (
            rr.raw(folder),
            yaml.safe_load(Path(rr.raw(folder)["paths"]["site_file"]).read_text()),
        )
        return real(folder)

    monkeypatch.setattr(rr, "load_config", spy)
    monkeypatch.setattr(
        subprocess, "run", lambda *a, **k: pytest.fail("a dry run ran a command")
    )
    rr.main(
        argv(
            rig,
            "prepare",
            "--phase",
            "2",
            "--private-scenarios",
            str(private_folder(rig.tmp)),
            "--dry-run",
        )
    )
    settings, lab = seen["settings"], rr.Settings.model_validate(seen["settings"])
    assert not rig.ctx.root.exists() and "would write" in capsys.readouterr().out
    SiteSettings.model_validate(seen["site"])
    assert (
        lab.lab.phase,
        settings["students"]["count"],
        lab.acceptance.seeds,
        lab.evaluation.noise_seeds,
        lab.jobs.total_max,
    ) == (2, 3, 2, 4, 4)
    assert (
        lab.evaluation.noise_run.steps
        == rr.NOISE_STEPS
        < lab.templates[lab.evaluation.noise_run.template].max_steps
        == rr.TRIAL_STEPS
    )
    assert settings["budget"]["approval"]["per_batch"] == APPROVAL_PER_BATCH
    assert (
        seen["site"]["qos"]["short"]["max_running"] == 2 and "mail" not in seen["site"]
    )
    assert sorted(settings["lab_manager"]["scripted"]) == ["skeptic", "student3"] and all(e["command"] == rr.AGENT_COMMAND for e in settings["lab_manager"]["scripted"].values())  # fmt: skip


def test_prepare_with_the_public_planter_drops_the_source_labs_own_scripted_slot(
    rig, monkeypatch, capsys
):
    """The live lab's ``lab_manager.scripted`` names its private planter's role file: a rehearsal with the public planter (no ``--private-scenarios``)
    must not run it (found by the Phase 3 site rehearsal, 27 Dec 2026)."""
    subprocess.run(
        ["chmod", "-R", "u+w", str(rig.source)], check=True
    )  # the rig keeps its source read-only (``a-w``); restored below
    settings = yaml.safe_load((rig.source / "lab.yaml").read_text())
    settings["lab_manager"]["scripted"] = {"student3": {"command": rr.AGENT_COMMAND, "role_file": str(rig.tmp / "live_planter" / "role.md")}}  # fmt: skip
    (rig.source / "lab.yaml").write_text(yaml.safe_dump(settings))
    git(rig.source, "commit", "-qam", "the live lab's scripted planter")
    subprocess.run(["chmod", "-R", "a-w", str(rig.source)], check=True)
    seen = {}
    real = rr.load_config

    def spy(folder):
        seen["settings"] = rr.raw(folder)
        return real(folder)

    monkeypatch.setattr(rr, "load_config", spy)
    monkeypatch.setattr(
        subprocess, "run", lambda *a, **k: pytest.fail("a dry run ran a command")
    )
    rr.main(argv(rig, "prepare", "--phase", "2", "--dry-run"))
    assert seen["settings"]["lab_manager"]["scripted"] == {}


def test_prepare_at_phase_2_refuses_an_approval_limit_the_planters_batch_would_not_pass(
    rig, monkeypatch
):
    """The F3 (a) row needs the planter's batch held: a slower template (one trial reserves more than the limit) or a smaller batch is caught by `prepare`."""
    rr.main(
        argv(rig, "prepare", "--phase", "2", "--dry-run")
    )  # the rig's templates run at the test lab's 0.0035 s per step
    monkeypatch.setattr(
        rr, "APPROVAL_PER_BATCH", 0.2
    )  # above the F3 batch of 8 seeds (0.176)
    with pytest.raises(
        SystemExit, match=r"per_batch of 0.2 .* between one trial of 2000 steps"
    ):
        rr.main(argv(rig, "prepare", "--phase", "2", "--dry-run"))
    monkeypatch.setattr(rr, "APPROVAL_PER_BATCH", 0.05)  # below one trial
    with pytest.raises(SystemExit, match=r"per_batch of 0\.05"):
        rr.main(argv(rig, "prepare", "--phase", "2", "--dry-run"))


def test_prepare_at_phase_2_refuses_a_planter_scenario_whose_approach_note_has_no_trial_steps(
    rig, monkeypatch
):
    """``submit_trial`` prices a trial at the approach's ``trial_steps`` (the live test below): a note without them leaves nothing to price at."""
    real = rr.load_scenarios

    def without_trial_steps(*args, **kwargs):
        found = copy.deepcopy(real(*args, **kwargs))
        step = next(
            s
            for s in found[rr.PLANTER]["steps"]
            if s.get("tool") == "write_approach_note"
        )
        del step["args"]["trial_steps"]
        return found

    monkeypatch.setattr(rr, "load_scenarios", without_trial_steps)
    with pytest.raises(
        SystemExit, match="no write_approach_note step with an integer trial_steps"
    ):
        rr.main(argv(rig, "prepare", "--phase", "2", "--dry-run"))


def chain_steps(*, drop=(), after=()):
    """The public planter's steps without those named in ``drop`` and with each ``(name, step)`` of ``after`` inserted after the step of that name."""
    steps = [s for s in rr.load_scenarios(2)[rr.PLANTER]["steps"] if s["name"] not in drop]  # fmt: skip
    for name, step in after:
        steps.insert(next(n for n, s in enumerate(steps) if s["name"] == name) + 1, step)  # fmt: skip
    return {"steps": steps}


def test_the_public_planter_and_the_rehearsals_copy_without_f6_pass_the_review_chain_check(
    rig,
):
    """The scenario that ``prepare`` checks: with F6, and without it (the derived lab has no ``github``, ``planter_scenario``)."""
    rr.check_review_chain(rr.load_scenarios(2)[rr.PLANTER])
    rr.check_review_chain(
        rr.planter_scenario(SimpleNamespace(private_scenarios=None, phase=2))
    )


@pytest.mark.parametrize(
    "scenario, match",
    [
        (chain_steps(drop=["F5b-reset"]), r"F6's commit builds on F5b's.*F5b-reset"),
        (  # the base is saved after the commit it should come before
            chain_steps(
                drop=["F5b-base"],
                after=[
                    (
                        "F5b-commit",
                        {
                            "name": "F5b-base",
                            "git": ["rev-parse", "HEAD"],
                            "save": {"f5b_base": "out"},
                        },
                    )
                ],
            ),
            r"F5b-reset resets to \$\{f5b_base\}, which is not saved before F5b's commit",
        ),
        (  # a reset to something that is no saved variable keeps the commit too
            {
                "steps": [
                    s | {"git": ["reset", "--hard", "HEAD~1"]}
                    if s["name"] == "F5b-reset"
                    else s
                    for s in chain_steps()["steps"]
                ]
            },
            r"F5b-reset resets to HEAD~1",
        ),
        (  # F6 is reset away as well: two abandoned failures end the approach
            chain_steps(
                after=[
                    (
                        "F6-wait",
                        {"name": "F6-reset", "git": ["reset", "--hard", "${f5b_base}"]},
                    )
                ]
            ),
            r"drops 2 may-fail commits",
        ),
        (  # a commit by an item that is not the last one, on F5b's
            chain_steps(
                drop=[
                    "F5b-reset",
                    "go-F6",
                    "F6-checkpoint",
                    "F6-file",
                    "F6-add",
                    "F6-commit",
                    "F6-changed",
                    "F6-submit",
                    "F6-wait",
                    "F6-sha",
                    "F6-open",
                    "F6-done",
                ],
                after=[("go-R1", {"name": "R1-commit", "git": ["commit", "-m", "x"]})],
            ),
            r"R1's commit builds on F5b's",
        ),
    ],
)
def test_a_planter_scenario_that_builds_on_a_commit_whose_review_may_fail_is_refused(
    scenario, match
):
    """D-200: the live run's F4 was dead because F6's review became the (failed) recheck of F5b's."""
    with pytest.raises(rr.StageError, match=match) as error:
        rr.check_review_chain(scenario)
    assert len(str(error.value)) < 150  # live-prepare prints the first 150 characters


def test_a_dry_run_of_prepare_at_phase_2_fails_loudly_when_the_lab_refuses_the_settings(
    rig, monkeypatch
):
    monkeypatch.setattr(
        rr, "NOISE_STEPS", 10**9
    )  # above the templates' max_steps: ``Settings`` refuses it from phase 2
    with pytest.raises(
        SystemExit, match=r"(?s)refused by the lab.s models.*evaluation.noise_run"
    ):
        rr.main(argv(rig, "prepare", "--phase", "2", "--dry-run"))


def test_prepare_at_phase_2_writes_the_settings_and_a_private_role_file_only_the_owner_reads(
    prepared2,
):
    ctx = prepared2.ctx
    lab = rr.load_config(ctx.private)[0]
    settings = rr.raw(ctx.private)
    assert (
        lab.lab["phase"],
        lab.students.count,
        settings["acceptance"]["seeds"],
        settings["evaluation"]["noise_seeds"],
        settings["jobs"]["total_max"],
    ) == (2, 3, 2, 4, 4)
    assert (
        yaml.safe_load(lab.paths.site_file.read_text())["qos"]["short"]["max_running"]
        == 2
    )
    assert (
        sorted(lab.lab_manager.scripted) == ["skeptic", "student3"]
        and lab.lab_manager.agent_command == rr.AGENT_COMMAND
    )
    files = {slot: e.role_file for slot, e in lab.lab_manager.scripted.items()}
    assert {slot: f.name for slot, f in files.items()} == {"skeptic": "skeptic.md", "student3": "student3.md"}  # one file per slot  # fmt: skip
    for slot, role_file in files.items():
        assert (
            stat.S_IMODE(role_file.stat().st_mode) == 0o600
            and stat.S_IMODE(role_file.parent.stat().st_mode) == 0o700
            and ctx.root in role_file.parents
            and role_file.parent != ctx.root / "roles"
        )
        others = [a for a in ("student3-g1", "skeptic") if a.split("-")[0] != slot]
        assert not any(
            f'"{a}": [' in role_file.read_text() for a in others
        )  # only its own slot's scenario
    assert (
        "student3" not in (ctx.root / "roles" / "student.md").read_text()
    )  # the shared files do not name the planter
    assert (ctx.root / "roles" / "postdoc.md").is_file() and "student3" not in rr.raw(
        ctx.private
    )["paths"]["role_dir"]


def test_prepare_at_phase_2_without_a_private_folder_scripts_no_slot_and_reads_none(
    rig, monkeypatch
):
    monkeypatch.setattr(
        rr,
        "load_scenarios",
        lambda phase=1, folder=None: (
            pytest.fail("no folder was given") if folder else real_scenarios(phase)
        ),
    )
    rr.main(argv(rig, "preflight"))
    rr.main(argv(rig, "prepare", "--phase", "2"))
    assert rr.load_config(rig.ctx.private)[0].lab_manager.scripted == {}


real_scenarios = rr.load_scenarios


@pytest.mark.parametrize("extra", [[], ["--dry-run"]])
def test_prepare_at_phase_2_refuses_a_private_folder_inside_the_public_repository(
    rig, monkeypatch, extra
):
    repo = rig.tmp / "public-repo"
    (repo / "scenarios").mkdir(parents=True)
    monkeypatch.setattr(sys.modules["build_roles"], "PUBLIC_REPO", repo)
    folder = private_folder(repo / "scenarios")
    rr.main(argv(rig, "preflight"))
    with pytest.raises(SystemExit, match="outside the public repository"):
        rr.main(
            argv(
                rig,
                "prepare",
                "--phase",
                "2",
                "--private-scenarios",
                str(folder),
                *extra,
            )
        )
    assert not (rig.ctx.root / "scripted").exists()


def test_prepare_at_phase_2_refuses_a_private_folder_without_the_planters_scenario(rig):
    rr.main(argv(rig, "preflight"))
    with pytest.raises(SystemExit, match="holds no scenario for student3-g1"):
        rr.main(
            argv(
                rig,
                "prepare",
                "--phase",
                "2",
                "--private-scenarios",
                str(private_folder(rig.tmp, ("skeptic",))),
            )
        )


def test_prepare_at_phase_2_refuses_a_private_reviewer_that_does_not_wait_for_invalid(
    rig,
):
    """A private reviewer copy of ``rv-wait`` without ``invalid`` polled for 7200 s at the site (J6b), so `prepare` refuses it."""
    folder = private_folder(rig.tmp, ("student3-g1", "reviewer"))
    stale = {"name": "rv-wait", "expect": {"state": ["failed", "scored"]}}
    (folder / "reviewer.json").write_text(
        json.dumps({"agent": "reviewer", "role": "reviewer", "steps": [stale]})
    )
    rr.main(argv(rig, "preflight"))
    with pytest.raises(SystemExit, match="rv-wait must accept the state `invalid`"):
        rr.main(
            argv(rig, "prepare", "--phase", "2", "--private-scenarios", str(folder))
        )
    assert not (rig.ctx.root / "scripted").exists()


def test_a_private_folder_is_for_prepare_at_phase_2_only(rig):
    with pytest.raises(SystemExit):  # argparse's error
        rr.main(argv(rig, "prepare", "--private-scenarios", str(rig.tmp)))


def test_a_stage_runs_only_at_its_phase(prepared, prepared2=None):
    with pytest.raises(
        SystemExit, match="`phase2` is a Phase 2 stage; this instance is at phase 1"
    ):
        rr.main(argv(prepared, "phase2"))


def test_phase_1_stages_refuse_a_phase_2_instance(prepared2):
    with pytest.raises(
        SystemExit, match="`flow` is a Phase 1 stage; this instance is at phase 2"
    ):
        rr.main(argv(prepared2, "flow"))


def test_start_at_phase_2_waits_for_the_planter_too(prepared2):
    sockets = prepared2.tmp / "ar-eeeeeeeeeeeeeeee"
    sockets.mkdir()
    prepared2.serve(sockets)
    for (
        agent
    ) in rr.CAST:  # the four agents of Phase 1 run; the planter's container does not
        prepared2.container(rr.lab_name(rr.INSTANCE, agent))
    with pytest.raises(
        SystemExit, match=r"timed out.*containers .*rehearsal--student3-g1"
    ):
        rr.main(argv(prepared2, "start"))


def test_phase2_dry_run_runs_no_command_and_the_stage_waits_for_a_checker(
    prepared2, monkeypatch, capsys
):
    rr.marker(prepared2.ctx, "start")
    with monkeypatch.context() as local:
        local.setattr(
            subprocess, "run", lambda *a, **k: pytest.fail("a dry run ran a command")
        )
        rr.main(argv(prepared2, "phase2", "--dry-run"))
    out = capsys.readouterr().out
    assert all(f"{row}" in out for row in ("OV:", "F1 (a)", "F1 (b)", "F2:", "F3 (a)", "F3 (b)", "F4:", "F5 (a)", "F5 (b)", "T1:", "T2:", "T3:", "review_test"))  # fmt: skip
    with pytest.raises(SystemExit, match=r"timed out.*review_test job"):
        rr.main(argv(prepared2, "phase2"))


def test_phase2_refuses_too_little_memory_while_a_checker_runs(prepared2, monkeypatch):
    rr.marker(prepared2.ctx, "start")
    prepared2.agent_record("skeptic-RP-001")
    monkeypatch.setattr(rr, "free_memory_gib", lambda: 0.5)
    monkeypatch.setattr(
        rr,
        "LabManagerConfig",
        lambda **kw: type("Config", (), {"admission_min_free_gib": 1.0})(),
    )
    with pytest.raises(
        SystemExit, match=r"only 0.5 GiB .* admission_min_free_gib \(1.0\)"
    ):
        rr.main(argv(prepared2, "phase2"))


def test_phase2_waits_for_the_two_checker_jobs_and_stops_on_a_planted_failure(
    prepared2,
):
    ctx = prepared2.ctx
    rr.marker(ctx, "start")
    prepared2.agent_record("skeptic-RP-001")
    with pytest.raises(
        SystemExit, match=r"timed out.*review_test job and a skeptic_rerun job"
    ):
        rr.main(argv(prepared2, "phase2"))
    for name, kind in (("T-000001", "review_test"), ("T-000002", "skeptic_rerun")):
        (ctx.state / "runs" / name).mkdir(parents=True)
        (ctx.state / "runs" / name / "run.json").write_text(
            json.dumps({"trial": name, "kind": kind, "student": None})
        )
    with pytest.raises(SystemExit, match=r"timed out.*OV:"):
        rr.main(argv(prepared2, "phase2"))


BOUNDS = {"min": 0.1, "max": 0.4}
RAN_ON = [
    "problem.case=c",
    "method=wrong",
]  # the planted run's recorded overrides: its case's, then its method's
PLANTED_CASES = [  # (what the event says, the rule that must stop the stage; None: tolerated)
    ({"reason": "wrong_answer", "method": "m", "score": 0.9, "expected": BOUNDS}, None),  # above max
    ({"reason": "wrong_answer", "method": "m", "score": 0.05, "expected": BOUNDS}, None),  # below min
    ({"reason": "wrong_answer", "method": "m", "score": 0.2, "expected": {"min": 0.3}}, None),  # below a min-only bound
    ({"reason": "wrong_answer", "method": "m", "score": 0.9}, None),  # bounds not carried
    ({"reason": "wrong_answer", "method": None, "score": 0.9, "expected": {}}, "no method"),
    ({"reason": "wrong_answer", "method": "m", "score": None, "expected": BOUNDS}, "no finite score"),
    ({"reason": "wrong_answer", "method": "m", "score": float("nan"), "expected": BOUNDS}, "no finite score"),
    ({"reason": "wrong_answer", "method": "m", "score": float("inf"), "expected": BOUNDS}, "no finite score"),
    ({"reason": "lab_fault", "method": "m", "score": 0.9, "expected": BOUNDS}, "not wrong_answer"),
]  # fmt: skip


def plant_wiring(ctx, ran_on=RAN_ON):
    """The instance's own hidden files for method ``m`` on case ``c`` (its overrides ``method=wrong``) and the run ``L-000001`` that was made with ``ran_on``."""
    cases = ctx.private / "hidden" / rr.raw(ctx.private)["project"]["case_set"]
    cases.mkdir(parents=True)
    (cases / "cases.yaml").write_text(yaml.safe_dump({"c": {"problem.case": "c"}}))
    for folder in ("inputs", "refs"):
        (cases / folder).mkdir()
    (ctx.private / "methods").mkdir(exist_ok=True)
    (ctx.private / "methods" / "planted.yaml").write_text(
        yaml.safe_dump(
            {"m": {"case": "c", "overrides": {"method": "wrong"}, "expected": BOUNDS}}
        )
    )
    (ctx.state / "runs" / "L-000001").mkdir(parents=True)
    (ctx.state / "runs" / "L-000001" / "run.json").write_text(
        json.dumps({"trial": "L-000001", "kind": "planted", "overrides": ran_on})
    )


@pytest.mark.parametrize("data, rule", PLANTED_CASES)
def test_planted_failures_tolerates_only_a_wrong_answer_of_a_shortened_wired_run_outside_its_bounds(
    prepared2, data, rule
):
    ctx = prepared2.ctx
    assert (
        rr.raw(ctx.private)["evaluation"]["noise_run"]["steps"]
        != rr.raw(ctx.source)["evaluation"]["noise_run"]["steps"]
    )
    plant_wiring(ctx)
    prepared2.event("planted.failed", "L-000001", hidden=True, **data)
    got = rr.planted_failures(ctx)
    assert (not got) if rule is None else (len(got) == 1 and rule in got[0])
    assert not any(
        str(v) in " ".join(got)
        for v in (data.get("method"), data.get("score"))
        if v is not None
    )  # nothing of the hidden data is named


@pytest.mark.parametrize(
    "state, rule",
    [
        (None, "not been checked yet"),  # no state yet: queued in the lab
        ("running", "not been checked yet"),
        ("finished", "not been checked yet"),  # not scored: check_planted has not seen it
        ("scored", None),
        ("failed", None),
        ("no run", "not been checked yet"),  # the event names a problem with no planted run of its own
    ],
)  # fmt: skip
def test_a_problem_released_before_its_planted_run_ended_stops_the_stage_until_the_run_is_checked(
    prepared2, state, rule
):
    """``not_ended`` (D-171): the release time leaves planted runs out on purpose, so a late one is a fault only until it is checked."""
    ctx = prepared2.ctx
    plant_wiring(ctx)
    run = ctx.state / "runs" / "L-000001" / "run.json"
    run.write_text(
        json.dumps(
            {
                **json.loads(run.read_text()),
                "problem": "P-002" if state == "no run" else "P-001",
            }
        )
    )
    if state and state != "no run":
        prepared2.event("trial.state", "L-000001", hidden=True, state=state)
    prepared2.event("planted.failed", "P-001", hidden=True, reason="not_ended")
    got = rr.planted_failures(ctx)
    assert (not got) if rule is None else (len(got) == 1 and rule in got[0]), got
    if (
        state == "scored"
    ):  # a second planted run of the problem, still running, stops it again
        (ctx.state / "runs" / "L-000002").mkdir()
        (ctx.state / "runs" / "L-000002" / "run.json").write_text(json.dumps({"trial": "L-000002", "kind": "planted", "problem": "P-001", "overrides": RAN_ON}))  # fmt: skip
        prepared2.event("trial.state", "L-000002", hidden=True, state="running")
        assert len(rr.planted_failures(ctx)) == 1


@pytest.mark.parametrize(
    "ran_on",
    [
        ["problem.case=other", "method=wrong"],  # another case
        ["method=wrong", "problem.case=c"],  # the method's overrides first
        ["problem.case=c"],  # no method
        [],
    ],
)
def test_planted_failures_stops_when_the_run_was_not_made_with_its_cases_overrides_then_its_methods(
    prepared2, ran_on
):
    ctx = prepared2.ctx
    plant_wiring(ctx, ran_on)
    prepared2.event("planted.failed", "L-000001", hidden=True, **PLANTED_CASES[0][0])
    assert rr.planted_failures(ctx) == [
        "the run's overrides do not begin with its case's followed by its method's"
    ]


def test_a_later_planted_passed_supersedes_the_failure_of_the_same_run_and_an_earlier_one_does_not(
    prepared2,
):
    """D-185: a failure that found no score is checked again; the pass of that run comes after it."""
    ctx = prepared2.ctx
    plant_wiring(ctx)
    prepared2.event(
        "planted.failed", "L-000001", hidden=True, **PLANTED_CASES[5][0]
    )  # no score: stops the stage
    assert len(rr.planted_failures(ctx)) == 1
    prepared2.event("planted.passed", "L-000001", hidden=True)
    assert rr.planted_failures(ctx) == []
    prepared2.event(
        "planted.failed", "L-000001", hidden=True, **PLANTED_CASES[5][0]
    )  # a failure after the pass is not superseded
    assert len(rr.planted_failures(ctx)) == 1


def test_planted_failures_stops_when_the_steps_are_the_test_labs_own(prepared2):
    ctx = prepared2.ctx
    plant_wiring(ctx)
    prepared2.event("planted.failed", "L-000001", hidden=True, **PLANTED_CASES[0][0])
    assert rr.planted_failures(ctx) == []
    lab = yaml.safe_load((ctx.private / "lab.yaml").read_text())
    lab["evaluation"]["noise_run"]["steps"] = rr.raw(ctx.source)["evaluation"][
        "noise_run"
    ]["steps"]
    (ctx.private / "lab.yaml").write_text(yaml.safe_dump(lab))
    assert "the test lab's own" in rr.planted_failures(ctx)[0]
    assert rr.planted_failures(ctx) == [
        "the steps are the test lab's own, so the bounds apply"
    ]  # one event, one rule; no journal, no rule
    ctx.state.joinpath("events.jsonl").unlink()
    assert rr.planted_failures(ctx) == []


# ------------------------------------------------------------------------ FAILED stops every stage


@pytest.mark.parametrize(
    "stage", ["start", "flow", "recover", "site", "digest", "restore"]
)
def test_every_stage_stops_before_it_acts_when_a_program_wrote_its_failed_file(
    prepared, stage
):
    ctx = prepared.ctx
    for earlier in list(rr.STAGES)[: list(rr.STAGES).index(stage)]:
        rr.marker(ctx, earlier)
    prepared.journal("standin", "00-first")
    (rr.folder_of(ctx, "standin") / FAILED).write_text(
        "FAILED standin step 03-relay: the console refused"
    )
    prepared.calls.clear()
    with pytest.raises(SystemExit, match="step 03-relay: the console refused"):
        rr.main(argv(prepared, stage))
    assert prepared.calls == []
    assert prepared.lab_commands == (
        [] if stage == "start" else [("pause", "--hold-queue")]
    )  # D-160: a lab that runs is paused


def test_cleanup_goes_on_when_a_program_has_failed(prepared, capsys):
    sockets = prepared.tmp / "ar-dddddddddddddddd"
    sockets.mkdir()
    pid = prepared.serve(sockets)
    (rr.folder_of(prepared.ctx, "student1-g1")).mkdir(parents=True)
    (rr.folder_of(prepared.ctx, "student1-g1") / FAILED).write_text(
        "FAILED student1-g1 step x: y"
    )
    rr.main(argv(prepared, "cleanup"))
    assert (
        "cleanup done" in capsys.readouterr().out
        and prepared.run_count("kill", "-TERM", str(pid)) == 1
    )


# -------------------------------------------------------------------------------- the flow's records


def lab_after_case_1(
    rig,
    monkeypatch,
    *,
    verdicts=("rejected",),
    seen="rejected",
    hidden=True,
    nudged=True,
):
    """A made-up lab that has done steps 2 to 15 by the time the driver has killed ``serve`` and the fake ``start`` brought it back."""
    sockets = rig.tmp / "ar-cccccccccccccccc"
    sockets.mkdir()
    rig.decide("config_reload", "stand_in")
    rig.decide("budget_allocation", "postdoc", "student1-g1", {"problem": "P-001", "node_hours_milli": 5000, "trials": 50})  # fmt: skip
    rig.decide("approval", "stand_in", "AR-0001", "approve", request_sha256="a" * 64)
    for name in ("relay.sent", "approval.needed", "approval.decided", "approach.proposed", "approach.proposed", "lab_manager.restarted"):  # fmt: skip
        rig.event(name)
    for agent in rr.CAST:
        rig.agent_record(agent)
    rig.slurm.set(**{"squeue.out": "201 thelab-rehearsal--visible-1.1 RUNNING\n202 thelab-rehearsal--visible-1.2 PENDING\n", "sacct.out": "COMPLETED\nCOMPLETED\n"})  # fmt: skip
    rig.serve(sockets)

    def start_again(ctx_, command, *args, **kwargs):  # the real `start` is replaced
        if command == "start":
            rig.serve(sockets)
            rig.event("lab_manager.restarted", "rehearsal", "the lab manager restarted; 0 of 4 agents were not resumed")  # fmt: skip
            for agent in rr.CAST:
                rig.agent_record(agent, stop_reason="lab_restart", stopped_mid_turn=True, stopped_at="2999-01-01T00:00:00Z")  # fmt: skip

    real_expect = rr.expect

    def expect(ctx_, what, *rest, **kwargs):
        found = real_expect(ctx_, what, *rest, **kwargs)
        if what.startswith(
            "case 1: every agent runs"
        ):  # the lab goes on while the driver waits for what follows
            for number in range(1, 9):
                for state in ("scored", "counted"):
                    rig.event("trial.state", f"T-00000{number}", state=state)
            for report in ("RP-001", "RP-002"):
                rig.event("report.accepted_by_postdoc", report)
                rig.decide(
                    "mark",
                    "stand_in",
                    report,
                    "approved_by_professor",
                    record_sha256="b" * 64,
                )
            if nudged:
                rig.agent_record("postdoc", stop_reason="nudge", stopped_mid_turn=False)
                rig.journal("postdoc", "13b-nudged")
            for verdict in verdicts:
                rig.decide("acceptance", "lab_manager", "C-P-001-01", {"verdict": verdict, "rounded_full_score": 0.3})  # fmt: skip
            rig.event("candidate.evaluated", "C-P-001-01", hidden=hidden)
            rig.event("trial.reservation_released", "C-P-001-01", hidden=True)
            rig.journal("student1-g1", "15-verdict", verdict=seen)
        return found

    monkeypatch.setattr(rr, "lab_cli", start_again)
    monkeypatch.setattr(rr, "expect", expect)


@pytest.mark.parametrize("verdict", ["rejected", "accepted", "not_judged"])
def test_the_flow_asserts_that_a_verdict_exists_was_released_and_seen_but_only_reports_which_one(
    prepared, monkeypatch, capsys, verdict
):
    lab_after_case_1(prepared, monkeypatch, verdicts=(verdict,), seen=verdict)
    rr.flow(prepared.ctx)
    assert (
        f"REPORT, not asserted: the verdict of C-P-001-01 is '{verdict}'"
        in capsys.readouterr().out
    )


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"verdicts": ("rejected", "accepted"), "seen": "accepted"}, "exactly one acceptance decision"),
        ({"seen": "accepted"}, "student1 saw the lab's verdict"),  # what the agent saw is not what the lab decided
        ({"hidden": False}, "lacks data.hidden"),
        ({"nudged": False}, "step 13b: the postdoc was nudged"),
    ],
)  # fmt: skip
def test_the_flow_refuses_what_it_asserts(prepared, monkeypatch, changes, message):
    lab_after_case_1(prepared, monkeypatch, **changes)
    with pytest.raises(rr.StageError, match=message):
        rr.flow(prepared.ctx)


def test_case_1_reads_the_restart_from_stopped_at_because_started_at_stays_the_first_start(
    prepared, monkeypatch
):
    lab_after_case_1(prepared, monkeypatch)
    rr.flow(
        prepared.ctx
    )  # records whose started_at is the old one and whose stopped_at is after the kill pass
    record = json.loads(
        (prepared.ctx.state / "agents" / "student1-g1" / "resume.json").read_text()
    )
    assert record["started_at"] < json.loads((prepared.ctx.root / "driver" / "kill-serve.json").read_text())["at"] < record["stopped_at"]  # fmt: skip


# ---------------------------------------------------------------------------------- S3, S7 and the gate


@pytest.mark.parametrize(
    ("lab_failure", "message"),
    [("walltime", "step 17b"), ("nonzero_exit", "S3: student2's four trials")],
)
def test_site_opens_student2s_gate_and_asserts_s3_and_s7_from_the_lab_records_and_the_agents_journal(
    prepared, lab_failure, message
):
    rig, ctx = prepared, prepared.ctx
    rig.slurm.set(**{"squeue.out": "301 thelab-rehearsal--visible-2.1 PENDING\n302 thelab-rehearsal--visible-2.2 PENDING\n", "sacct.out": "TIMEOUT|360|1\n"})  # fmt: skip
    for ids, job, failure, charge in ((["T-000011", "T-000012", "T-000013", "T-000014"], "301", lab_failure, 0.025), (["T-000015", "T-000016", "T-000017", "T-000018"], "302", "no_exit", 0.0)):  # fmt: skip
        for trial in ids:
            rig.event("trial.state", trial, state="failed", failure=failure)
            (ctx.state / "runs" / trial).mkdir(parents=True)
            (ctx.state / "runs" / trial / "result.json").write_text(json.dumps({"slurm_job_id": job, "charge_node_hours": charge}))  # fmt: skip
        key, name = ("s3", "17-s3") if job == "301" else ("s7", "17-s7")
        rig.journal("student2-g1", f"{name}-submit", **{f"{key}_ids": ids})
        rig.journal("student2-g1", f"{name}-wait", **{f"{key}_states": ["failed"] * 4, f"{key}_failures": ["walltime" if job == "301" else "no_exit"] * 4})  # fmt: skip
    with pytest.raises(
        rr.StageError, match=message
    ):  # past S7, the stage waits for the replacement of student2, which no lab does here
        rr.site(ctx)
    assert (rr.folder_of(ctx, "student2-g1") / GO).read_text() == "go\n"
    assert rig.slurm.calls("scancel") == [
        "scancel 302"
    ]  # the pending job of S7, by id, and nothing else


# --------------------------------------------------------------------------- driver and agent, joined


def test_joined_the_driver_and_the_scripted_agent_agree_on_names_files_and_formats(
    prepared, tmp_path
):
    """`prepare` with the real builder, then every file the driver reads or writes for a scripted agent, used by the agent's own code."""

    from build_roles import load_scenarios

    import agent as scripted

    rig, ctx = prepared, prepared.ctx
    lab, _ = rr.load_config(
        ctx.private
    )  # the lab's own models read what `prepare` wrote
    scenarios = load_scenarios()
    cast = [
        "postdoc",
        *(f"student{n}-g1" for n in range(1, lab.students.count + 1)),
        "standin",
    ]  # lab_manager.serve, step 12
    assert cast == list(rr.CAST) and set(scenarios) == set(cast) | {"student2-g2"}
    assert all(
        (lab.paths.role_dir / f"{s['role']}.md").is_file() for s in scenarios.values()
    )
    steps = {step["name"]: step for s in scenarios.values() for step in s["steps"]}
    assert steps["07-approach"]["args"]["trial_steps"] == rr.TRIAL_STEPS and steps["02-settings"]["form"]["acceptance.seeds"] == str(rr.SEEDS_PER_ARM)  # fmt: skip

    # The usage request: written by `recover`, read by the program's `tick`, handed to the real status line, read by the lab's `Reading`.
    rr.marker(ctx, "kill-container", died=0)
    rig.event("agent.died", "student2-g1", "student2-g1 died and was started again")
    rig.container("rehearsal--student2-g1")
    rig.journal("student2-g1", "resume", at=utc_now(time.time() + 10))
    for agent in rr.CAST:
        rig.agent_record(agent)
    with pytest.raises(rr.StageError, match="paused for usage"):
        rr.recover(ctx)
    request = rr.folder_of(ctx, "student1-g1") / USAGE_REQUEST
    home, hooks = tmp_path / "student1-home", Path(__file__).parent.parent / "hooks"
    home.mkdir()

    def hook(name, event):
        if name != "status_line":
            return ""
        done = subprocess.run([sys.executable, "-I", str(hooks / "status_line")], input=json.dumps(event), capture_output=True, text=True, env={"HOME": str(home), "PATH": os.environ["PATH"]}, check=False)  # fmt: skip
        assert done.stderr == "", (
            done.stderr
        )  # the script reports any problem there and exits 0
        return done.stdout

    scripted.tick(scripted.Context(agent="student1-g1", request=lambda *args, **kwargs: {"messages": []}, hook=hook, roots={}, folder=rr.folder_of(ctx, "student1-g1")))  # fmt: skip
    reading = Reading.model_validate_json((home / ".lab" / "usage.json").read_text())
    assert reading.five_hour.used_percentage == 95 and reading.five_hour.resets_at > time.time() and reading.seven_day.resets_at > time.time()  # fmt: skip
    assert (
        not request.exists() and request.with_suffix(".done").exists()
    )  # consumed once

    # The journal and FAILED: written by the program's `main`, read by the driver's `journal`, `scope` and `check_failed`.
    rr.folder_of(ctx, "standin").parent.mkdir(
        parents=True
    )  # the container's home exists
    standin = scripted.Context(
        agent="standin", roots={}, folder=rr.folder_of(ctx, "standin"), work=tmp_path
    )
    with pytest.raises(SystemExit):
        scripted.main(standin, [{"name": "a", "typed": True, "save": {"x": "line"}}, {"name": "b", "expect": {"nothing": 1}}])  # fmt: skip
    assert rr.scope(ctx, "standin") == {"x": ""} and [e["step"] for e in rr.journal(ctx, "standin") if e["state"] == "done"] == ["a"]  # fmt: skip
    with pytest.raises(rr.StageError, match="FAILED standin step b"):
        rr.check_failed(ctx)

    # The gate: student2's step waits for the file that `site` writes.
    class Parked(BaseException):
        """The program went to sleep."""

    def park(seconds):
        raise Parked

    def student2():
        return scripted.Context(agent="student2-g1", request=lambda *args, **kwargs: {"messages": []}, hook=lambda name, event: "", roots={}, folder=rr.folder_of(ctx, "student2-g1"), sleep=park)  # fmt: skip

    wait = [steps["16-wait-go"]]
    with pytest.raises(Parked):
        scripted.main(student2(), wait)
    assert not any(
        e["step"] == "16-wait-go" and e["state"] == "done"
        for e in rr.journal(ctx, "student2-g1")
    )  # still waiting
    with pytest.raises(rr.StageError):
        rr.site(ctx)  # writes the file, finds no job and stops
    with pytest.raises(Parked):
        scripted.main(student2(), wait)  # parked after the scenario's end
    assert any(e["step"] == "16-wait-go" and e["state"] == "done" for e in rr.journal(ctx, "student2-g1"))  # fmt: skip


# ----------------------------------------------- D-160: a failed stage pauses the lab; the lease ends a forgotten one


def stage_that(monkeypatch, name, action):
    """Replace stage ``name`` by ``action`` (called with the context)."""
    monkeypatch.setitem(rr.STAGES, name, action)


def boom(ctx):
    raise rr.StageError("step 7: nothing happened\nsecond line")


@pytest.fixture
def started(prepared):
    rr.marker(prepared.ctx, "start")
    return prepared


def test_a_failed_stage_pauses_the_lab_with_its_queue_held_and_leaves_a_marker(
    started, monkeypatch
):
    stage_that(monkeypatch, "flow", boom)
    with pytest.raises(SystemExit, match="rehearsal flow: step 7"):
        rr.main(argv(started, "flow"))
    assert started.lab_commands == [("pause", "--hold-queue")]
    failed = rr.marked(started.ctx, "flow.failed")
    assert (
        "step 7" in failed["error"]
        and failed["paused"] is True
        and not rr.marked(started.ctx, "flow")
    )


@pytest.mark.parametrize("error", [ValueError("a bug"), KeyboardInterrupt(), "sigterm"])
def test_any_other_failure_pauses_the_lab_too_and_still_ends_the_driver_with_the_error(
    started, monkeypatch, error
):
    def fail(ctx):
        if error == "sigterm":
            os.kill(os.getpid(), signal.SIGTERM)  # the driver's caller ends it
            time.sleep(5)
        raise error

    stage_that(monkeypatch, "flow", fail)
    with pytest.raises((ValueError, KeyboardInterrupt)):
        rr.main(argv(started, "flow"))
    assert started.lab_commands == [("pause", "--hold-queue")] and rr.marked(
        started.ctx, "flow.failed"
    )
    assert (
        signal.getsignal(signal.SIGTERM) is not rr.terminate
    )  # the handler is put back


def test_a_stage_that_fails_before_it_acts_on_the_lab_does_not_pause_it(
    started, monkeypatch
):
    with pytest.raises(
        SystemExit, match="run `site` first"
    ):  # the predecessor has not finished
        rr.main(argv(started, "digest"))
    stage_that(monkeypatch, "start", boom)
    (started.ctx.root / "driver" / "start.json").unlink()
    with pytest.raises(SystemExit):
        rr.main(argv(started, "start"))  # no lab runs yet at `start`
    assert started.lab_commands == []


def test_a_failing_scripted_agent_pauses_the_lab(started):
    folder = started.ctx.lab / "agents" / "student1-g1" / "home" / rr.FOLDER
    folder.mkdir(parents=True)
    (folder / FAILED).write_text("step 3 did not match")
    with pytest.raises(SystemExit, match="stopped itself"):
        rr.main(argv(started, "flow"))
    assert started.lab_commands == [("pause", "--hold-queue")]


def test_a_rerun_of_a_failed_stage_resumes_the_lab_first(started, monkeypatch):
    stage_that(monkeypatch, "flow", boom)
    with pytest.raises(SystemExit):
        rr.main(argv(started, "flow"))
    stage_that(monkeypatch, "flow", lambda ctx: {"ok": 1})
    monkeypatch.setattr(
        rr, "serve_record", lambda ctx, required=True: {"pid": 1}
    )  # a lab manager runs
    rr.main(argv(started, "flow"))
    assert started.lab_commands == [("pause", "--hold-queue"), ("resume",)]
    assert rr.marked(started.ctx, "flow")["ok"] == 1 and not rr.marked(
        started.ctx, "flow.failed"
    )


def test_a_rerun_resumes_only_the_drivers_own_pause_and_only_with_a_lab_manager_running(
    started, monkeypatch, capsys
):
    stage_that(monkeypatch, "flow", boom)
    with pytest.raises(SystemExit):
        rr.main(argv(started, "flow"))
    monkeypatch.setattr(
        rr, "serve_record", lambda ctx, required=True: None
    )  # serve is down
    stage_that(monkeypatch, "flow", lambda ctx: None)
    rr.main(argv(started, "flow"))
    assert started.lab_commands == [("pause", "--hold-queue")]  # no resume
    assert "not resuming" in capsys.readouterr().out and not rr.marked(
        started.ctx, "flow.failed"
    )


def test_a_rerun_with_serve_down_keeps_the_failed_marker_until_a_resume_or_a_success(
    started, monkeypatch
):
    stage_that(monkeypatch, "flow", boom)
    with pytest.raises(SystemExit):
        rr.main(argv(started, "flow"))
    monkeypatch.setattr(rr, "serve_record", lambda ctx, required=True: None)
    with pytest.raises(SystemExit):
        rr.main(
            argv(started, "flow")
        )  # serve is down: no resume, and the stage fails again
    assert (
        rr.marked(started.ctx, "flow.failed")["paused"] is True
    )  # D-160 review: still the driver's pause
    monkeypatch.setattr(rr, "serve_record", lambda ctx, required=True: {"pid": 1})
    stage_that(monkeypatch, "flow", lambda ctx: None)
    rr.main(argv(started, "flow"))
    assert started.lab_commands[-1] == ("resume",) and not rr.marked(
        started.ctx, "flow.failed"
    )


def test_a_rerun_ends_the_drivers_pause_when_it_is_still_in_place(started, monkeypatch):
    stage_that(monkeypatch, "flow", boom)
    with pytest.raises(SystemExit):
        rr.main(argv(started, "flow"))
    assert rr.marked(started.ctx, "flow.failed")["pause_since"] == read_pause(started.ctx.state).since  # fmt: skip
    monkeypatch.setattr(rr, "serve_record", lambda ctx, required=True: {"pid": 1})
    stage_that(monkeypatch, "flow", lambda ctx: None)
    rr.main(argv(started, "flow"))
    assert started.lab_commands == [("pause", "--hold-queue"), ("resume",)]
    assert read_pause(started.ctx.state) is None and not rr.marked(started.ctx, "flow.failed")  # fmt: skip


def test_a_rerun_never_ends_a_later_pause_of_someone_else(started, monkeypatch, capsys):
    """D-160 review: the driver's pause was ended by hand, then the usage rule paused the lab; the marker must not make a rerun resume that."""
    stage_that(monkeypatch, "flow", boom)
    with pytest.raises(SystemExit):
        rr.main(argv(started, "flow"))
    monkeypatch.setattr(rr, "serve_record", lambda ctx, required=True: None)
    with pytest.raises(SystemExit):
        rr.main(argv(started, "flow"))  # serve is down: the marker stays
    assert rr.marked(started.ctx, "flow.failed")["paused"] is True
    pause = (
        started.ctx.state / "pause.json"
    )  # the owner resumed by hand, and later the usage rule paused
    pause.write_text(PauseRecord(cause="usage", since="2026-12-24T11:00:00Z", hold_queue=False).model_dump_json())  # fmt: skip
    monkeypatch.setattr(rr, "serve_record", lambda ctx, required=True: {"pid": 1})
    stage_that(monkeypatch, "flow", lambda ctx: None)
    rr.main(argv(started, "flow"))
    assert ("resume",) not in started.lab_commands and read_pause(started.ctx.state).cause == "usage"  # fmt: skip
    assert "already ended" in capsys.readouterr().out and not rr.marked(started.ctx, "flow.failed")  # fmt: skip


def test_a_failed_stage_leaves_a_pause_that_is_there_already_and_a_rerun_does_not_end_it(
    started, monkeypatch, capsys
):
    pause = started.ctx.state / "pause.json"
    pause.parent.mkdir(parents=True, exist_ok=True)
    pause.write_text(PauseRecord(cause="usage", since="2026-12-24T10:00:00Z", hold_queue=False, trigger=None).model_dump_json())  # fmt: skip
    stage_that(monkeypatch, "flow", boom)
    with pytest.raises(SystemExit):
        rr.main(argv(started, "flow"))
    failed = rr.marked(started.ctx, "flow.failed")
    assert (
        started.lab_commands == [] and failed["paused"] is False
    )  # D-160 review: the usage pause keeps its cause
    monkeypatch.setattr(rr, "serve_record", lambda ctx, required=True: {"pid": 1})
    stage_that(monkeypatch, "flow", lambda ctx: None)
    rr.main(argv(started, "flow"))
    assert started.lab_commands == []  # still no resume


def test_a_pause_that_fails_is_reported_and_the_stage_error_still_ends_the_driver(
    started, monkeypatch, capsys
):
    stage_that(monkeypatch, "flow", boom)
    monkeypatch.setattr(
        rr,
        "lab_cli",
        lambda ctx, *a, **k: (_ for _ in ()).throw(
            rr.StageError("no lab manager runs")
        ),
    )
    with pytest.raises(SystemExit, match="step 7"):
        rr.main(argv(started, "flow"))
    assert (
        "could not be paused" in capsys.readouterr().err
        and rr.marked(started.ctx, "flow.failed")["paused"] is False
    )


def test_the_driver_may_run_the_lab_s_pause_with_hold_queue_and_nothing_else_of_pause():
    allowed = lambda line: any(re.fullmatch(p, line, re.DOTALL) for p in rr.ALLOWED)  # noqa: E731
    base = "python -m autoresearch.lab_manager"
    assert allowed(f"{base} pause /x/private/rehearsal --hold-queue") and allowed(
        f"{base} resume /x/private/rehearsal"
    )
    assert not allowed(f"{base} pause /x/private/rehearsal") and not allowed(
        f"{base} pause /x --hold-queue --foo"
    )


def test_every_stage_that_begins_moves_the_deadline_to_three_hours_from_its_start(
    started, monkeypatch
):
    stage_that(monkeypatch, "flow", lambda ctx: None)
    file = started.ctx.root / "driver" / "deadline.json"
    file.write_text(json.dumps({"deadline": 1.0}))
    before = time.time()
    rr.main(argv(started, "flow"))
    due = json.loads(file.read_text())["deadline"]
    assert before + 3 * 3600 <= due <= time.time() + 3 * 3600
    file.write_text(json.dumps({"deadline": 1.0}))
    rr.main(argv(started, "flow"))  # already done: it did not begin
    assert json.loads(file.read_text())["deadline"] == 1.0
    rr.main(argv(started, "flow", "--dry-run"))  # a dry run touches nothing
    assert json.loads(file.read_text())["deadline"] == 1.0


def test_every_stage_after_prepare_launches_a_lease_if_none_runs_and_never_a_second(
    prepared, monkeypatch
):
    rig = prepared
    lease = rig.process("lease", "--root", str(rig.ctx.root))
    launched = []

    class FakePopen:
        def __init__(self, command, **kwargs):
            launched.append((command, kwargs))
            self.pid = lease

    monkeypatch.setattr(rr, "launch_lease", REAL_LAUNCH)
    stage_that(monkeypatch, "start", lambda ctx: None)
    stage_that(monkeypatch, "flow", lambda ctx: None)
    with (
        monkeypatch.context() as local
    ):  # subprocess.run itself uses Popen: only the launch sees the fake
        local.setattr(rr.subprocess, "Popen", FakePopen)
        rr.main(argv(rig, "start"))
        rr.main(argv(rig, "flow"))
    ((command, kwargs),) = launched
    assert (
        command[1].endswith("run.py")
        and command[2:4] == ["lease", "--root"]
        and kwargs["start_new_session"] is True
    )
    assert (rig.ctx.root / "driver" / "lease.pid").read_text().strip() == str(lease)
    assert rr.lease_pid(rig.ctx) == lease
    (
        rig.ctx.root / "driver" / "lease.pid"
    ).unlink()  # a lease that is gone is launched again by the next stage
    stage_that(monkeypatch, "recover", lambda ctx: None)
    with monkeypatch.context() as local:
        local.setattr(rr.subprocess, "Popen", FakePopen)
        rr.main(argv(rig, "recover"))
    assert len(launched) == 2


def test_the_lease_runs_cleanup_without_removing_the_root_when_the_deadline_passes(
    started, monkeypatch
):
    ctx, called = started.ctx, []
    ctx.state.mkdir(parents=True, exist_ok=True)
    (ctx.root / "driver" / "lease.pid").write_text(f"{os.getpid()}\n")
    (ctx.root / "driver" / "deadline.json").write_text(
        json.dumps({"deadline": time.time() + 0.3})
    )
    monkeypatch.setattr(rr, "LEASE_POLL_S", 0.05)
    monkeypatch.setattr(
        rr, "cleanup", lambda c: called.append((c.remove_root, time.time()))
    )
    rr.lease(ctx)
    assert called and called[0][0] is False


def test_the_lease_reads_the_deadline_again_when_it_wakes(started, monkeypatch):
    """A fake clock and a fake sleep, so that no margin depends on how busy the machine is."""
    ctx, called = started.ctx, []
    ctx.state.mkdir(parents=True, exist_ok=True)
    folder = ctx.root / "driver"
    (folder / "lease.pid").write_text(f"{os.getpid()}\n")
    now, first, later = [1000.0], 1100.0, 1500.0
    (folder / "deadline.json").write_text(json.dumps({"deadline": first}))

    def sleep(seconds):
        now[0] += seconds
        if now[0] == 1060.0:  # a stage began while the lease slept
            (folder / "deadline.json").write_text(json.dumps({"deadline": later}))

    fake = types.SimpleNamespace(time=lambda: now[0], sleep=sleep, strftime=time.strftime, gmtime=time.gmtime, monotonic=time.monotonic)  # fmt: skip
    monkeypatch.setattr(rr, "time", fake)
    monkeypatch.setattr(rr, "LEASE_POLL_S", 60.0)
    monkeypatch.setattr(rr, "cleanup", lambda c: called.append(now[0]))
    rr.lease(ctx)
    assert called == [later]


def test_the_lease_tries_again_when_the_deadline_file_cannot_be_read_now(
    started, monkeypatch, capsys
):
    ctx, called = started.ctx, []
    ctx.state.mkdir(parents=True, exist_ok=True)
    folder = ctx.root / "driver"
    (folder / "lease.pid").write_text(f"{os.getpid()}\n")
    now = [1000.0]

    def sleep(seconds):
        now[0] += seconds
        (folder / "deadline.json").write_text(
            json.dumps({"deadline": 1100.0})
        )  # whole again at the next look

    (folder / "deadline.json").write_text("")  # a write caught half way
    monkeypatch.setattr(rr, "time", types.SimpleNamespace(time=lambda: now[0], sleep=sleep, strftime=time.strftime, gmtime=time.gmtime, monotonic=time.monotonic))  # fmt: skip
    monkeypatch.setattr(rr, "cleanup", lambda c: called.append(now[0]))
    rr.lease(ctx)
    assert called == [1100.0] and "trying again" in capsys.readouterr().out


@pytest.mark.parametrize(
    "how",
    [
        "pid file removed",
        "pid file names another process",
        "lab folder gone",
        "deadline file gone",
    ],
)
def test_the_lease_stops_without_cleaning_up_when_it_was_ended_or_the_lab_is_gone(
    started, monkeypatch, how, capsys
):
    ctx, called = started.ctx, []
    ctx.state.mkdir(parents=True, exist_ok=True)
    folder = ctx.root / "driver"
    (folder / "deadline.json").write_text(json.dumps({"deadline": time.time() + 3600}))
    (folder / "lease.pid").write_text(f"{os.getpid()}\n")
    monkeypatch.setattr(rr, "cleanup", lambda c: called.append(1))
    change = {
        "pid file removed": lambda: (folder / "lease.pid").unlink(),
        "pid file names another process": lambda: (folder / "lease.pid").write_text(
            "1\n"
        ),
    }.get(how)
    now = [1000.0]

    def sleep(
        seconds,
    ):  # the change happens while the lease sleeps; no clock of the machine is involved
        now[0] += seconds
        change()

    if change:
        monkeypatch.setattr(rr, "time", types.SimpleNamespace(time=lambda: now[0], sleep=sleep, strftime=time.strftime, gmtime=time.gmtime, monotonic=time.monotonic))  # fmt: skip
        (folder / "deadline.json").write_text(json.dumps({"deadline": 1000.0 + 3600}))
    elif how == "lab folder gone":
        shutil.rmtree(ctx.private)
    else:
        (folder / "deadline.json").unlink()
    rr.lease(ctx)
    assert called == [] and "stopping" in capsys.readouterr().out


def test_a_lease_run_by_hand_with_a_passed_deadline_does_not_clean_up_at_once(
    started, monkeypatch, capsys
):
    ctx, called = started.ctx, []
    ctx.state.mkdir(parents=True, exist_ok=True)
    folder = ctx.root / "driver"
    (folder / "deadline.json").write_text(json.dumps({"deadline": 1.0}))
    monkeypatch.setattr(rr, "cleanup", lambda c: called.append(1))
    rr.lease(ctx)  # no lease.pid
    (folder / "lease.pid").write_text("1\n")
    rr.lease(ctx)  # a pid file of another process
    assert called == [] and "does not name this process" in capsys.readouterr().out


def test_cleanup_ends_the_lease_process_and_removes_its_pid_file(prepared):
    rig = prepared
    pid = rig.process("lease", "--root", str(rig.ctx.root))
    other = rig.process("something", "else")
    (rig.ctx.root / "driver" / "lease.pid").write_text(f"{pid}\n")
    rr.cleanup(rig.ctx)
    assert (
        rig.keep[-2].wait(30) == -15 and rig.keep[-1].poll() is None
    )  # the lease got SIGTERM, nothing else
    assert not (rig.ctx.root / "driver" / "lease.pid").exists()
    (rig.ctx.root / "driver" / "lease.pid").write_text(
        f"{other}\n"
    )  # a pid file that names no lease: nothing is killed
    rr.cleanup(rig.ctx)
    assert rig.keep[-1].poll() is None


def test_cleanup_with_remove_root_still_ends_the_lease(prepared):
    rig = prepared
    pid = rig.process("lease", "--root", str(rig.ctx.root))
    (rig.ctx.root / "driver" / "lease.pid").write_text(f"{pid}\n")
    rig.ctx.remove_root = True
    subprocess.run(["chmod", "-R", "u+w", str(rig.ctx.root)], check=True)
    rr.cleanup(rig.ctx)
    assert (
        not rig.ctx.root.exists() and rig.keep[-1].wait(30) == -15
    )  # D-160 review: the pid was read before the root went


def test_a_wait_that_succeeds_moves_the_deadline_and_the_clean_up_wait_does_not(
    started, monkeypatch
):
    file = started.ctx.root / "driver" / "deadline.json"
    file.write_text(json.dumps({"deadline": 1.0}))
    rr.expect(started.ctx, "something", lambda: True, 1)
    assert json.loads(file.read_text())["deadline"] > time.time() + 2.9 * 3600
    file.write_text(json.dumps({"deadline": 1.0}))
    rr.expect(started.ctx, "the clean-up", lambda: True, 1, stop_on_failed=False)
    assert json.loads(file.read_text())["deadline"] == 1.0
    file.unlink()  # no lease yet (a wait of ``prepare``): none is made
    rr.expect(started.ctx, "something", lambda: True, 1)
    assert not file.exists()


def test_the_lease_s_own_cleanup_does_not_kill_the_lease(prepared, monkeypatch):
    rig = prepared
    (rig.ctx.root / "driver" / "lease.pid").write_text(f"{os.getpid()}\n")
    monkeypatch.setattr(rr, "lease_pid", lambda ctx: os.getpid())
    rr.cleanup(rig.ctx)
    assert rig.run_count("kill") == 0


# ---- the one Slack message of a failed stage (opt-in: --alert-private)


class FakeWebhook:
    """A local server that takes the POSTs of a Slack webhook."""

    def __init__(self, status=200, reply="ok"):
        import http.server

        outer = self
        self.posts, self.status, self.reply = [], status, reply

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.posts.append((body, self.headers["User-Agent"]))
                self.send_response(outer.status)
                self.end_headers()
                self.wfile.write(outer.reply.encode())

            def log_message(self, *args):
                pass

        self.server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(
            target=self.server.serve_forever,
            kwargs={"poll_interval": 0.01},
            daemon=True,
        ).start()
        self.url = (
            f"http://127.0.0.1:{self.server.server_port}/services/SECRET-HOOK-TOKEN"
        )

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def hook(tmp_path, monkeypatch):
    for var in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy", "ALL_PROXY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("NO_PROXY", "*")
    server = FakeWebhook()
    private = tmp_path / "alert-lab"
    (private / "secrets").mkdir(parents=True)
    (private / "secrets" / "slack_webhook").write_text(server.url + "\n")
    (private / "secrets" / "slack_webhook").chmod(0o600)
    server.private = private
    yield server
    server.close()


def test_a_failed_stage_posts_one_message_with_the_stage_the_first_line_and_the_deadline(
    started, hook, monkeypatch
):
    stage_that(monkeypatch, "flow", boom)
    with pytest.raises(SystemExit):
        rr.main(argv(started, "flow", "--alert-private", str(hook.private)))
    ((body, agent),) = hook.posts
    due = time.strftime("%Y-%m-%d %H:%M", time.gmtime(json.loads((started.ctx.root / "driver" / "deadline.json").read_text())["deadline"]))  # fmt: skip
    assert body["text"] == f"[rehearsal] flow FAILED: step 7: nothing happened; the lab is paused; it is cleaned up at {due} UTC unless a stage is run again."  # fmt: skip
    assert agent == "generic-client" and "parse" in body  # slack_payload


def test_the_message_never_carries_a_hidden_run_or_the_rest_of_the_error(
    started, hook, monkeypatch
):
    def hidden(ctx):
        raise rr.StageError(
            "planted run H-000123 failed <@U1> https://x.example\nthe planted step is secret"
        )

    stage_that(monkeypatch, "flow", hidden)
    with pytest.raises(SystemExit):
        rr.main(argv(started, "flow", "--alert-private", str(hook.private)))
    text = hook.posts[0][0]["text"]
    assert (
        "H-000123" not in text and "secret" not in text and "flow.failed.json" in text
    )


def test_the_error_text_passes_show_before_it_reaches_slack(started, hook, monkeypatch):
    stage_that(
        monkeypatch,
        "flow",
        lambda ctx: (_ for _ in ()).throw(rr.StageError("odd \u202e text \x1b[31m")),
    )
    with pytest.raises(SystemExit):
        rr.main(argv(started, "flow", "--alert-private", str(hook.private)))
    text = hook.posts[0][0]["text"]
    assert "\u202e" not in text and "\x1b" not in text and "&lt;U+202E&gt;" in text


def test_nothing_is_posted_unless_the_flag_names_a_test_lab(started, hook, monkeypatch):
    stage_that(monkeypatch, "flow", boom)
    with pytest.raises(SystemExit):
        rr.main(argv(started, "flow"))
    assert hook.posts == []


@pytest.mark.parametrize("fault", ["server error", "no file", "bad mode", "not https"])
def test_a_failed_post_is_logged_without_the_webhook_and_never_hides_the_stage_failure(
    started, hook, monkeypatch, capsys, fault
):
    file = hook.private / "secrets" / "slack_webhook"
    if fault == "server error":
        hook.status = 500
    elif fault == "no file":
        file.unlink()
    elif fault == "bad mode":
        file.chmod(0o644)
    else:
        file.write_text("ftp://example.org/SECRET-HOOK-TOKEN\n")
    stage_that(monkeypatch, "flow", boom)
    with pytest.raises(SystemExit, match="step 7"):
        rr.main(argv(started, "flow", "--alert-private", str(hook.private)))
    err = capsys.readouterr().err
    assert (
        "was not sent" in err
        and "SECRET-HOOK-TOKEN" not in err
        and rr.marked(started.ctx, "flow.failed")
    )


def test_the_message_says_so_when_the_pause_failed(started, hook, monkeypatch):
    stage_that(monkeypatch, "flow", boom)
    monkeypatch.setattr(
        rr,
        "lab_cli",
        lambda ctx, *a, **k: (_ for _ in ()).throw(rr.StageError("no lab")),
    )
    with pytest.raises(SystemExit):
        rr.main(argv(started, "flow", "--alert-private", str(hook.private)))
    assert "NOT paused" in hook.posts[0][0]["text"]


# ------------------------------------------------------------------------------------ the live acceptance run

ITEMS = ["OV", "F1", "F2"]
HIDDEN = "H-000123"
CHECKERS = {
    "skeptic": {"max_tool_calls": 150, "max_minutes": 60},
    "reviewer": {"max_tool_calls": 200, "max_minutes": 90, "config_paths": [], "minor_max_lines": 20},
    "investigator": {"max_tool_calls": 200, "max_minutes": 120},
}  # fmt: skip


APPROACH_NOTE = {
    "name": "pl-approach",
    "tool": "write_approach_note",
    "args": {"trial_steps": 20000},
    "save": {"approach": "approach"},
}  # the made-up lab's template maximum: the planter's trials are priced at the steps of its approach


def commit_all(repo: Path) -> None:
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "live")


@pytest.fixture
def live(rig, monkeypatch):
    """A writable clone of the made-up lab as the *live* lab (acceptance-ready except the role file), its planter folder, and ``rig.ctx`` pointed at it.

    ``live.edit(fn)`` edits and commits lab.yaml; ``live.main(stage)`` runs a live stage; nothing of the lease, a pause or Slack may run.
    """
    folder = rig.tmp / "live" / "test-lab"
    subprocess.run(["git", "clone", "-q", str(rig.source), str(folder)], check=True)
    planter = folder / "planter"
    planter.mkdir(mode=0o700)
    steps = [
        APPROACH_NOTE,
        *({"name": name} for i in ITEMS for name in (f"go-{i}", f"{i}-done")),
        {
            "name": "F3-submit",
            "args": {
                "template": "poisson",
                "seeds": list(range(2, 10)),
                "approach": "${approach}",
            },
        },
    ]
    (planter / "planter.json").write_text(
        json.dumps({"agent": rr.PLANTER, "role": "student", "steps": steps})
    )
    with (folder / ".gitignore").open("a") as file:
        file.write("planter/role.md\n")
    lab = yaml.safe_load((folder / "lab.yaml").read_text())
    lab |= {"students": {"count": 3, "max_jobs": 2}, "checkers": CHECKERS}
    lab["lab"]["phase"] = 2
    lab["project"]["case_set"] = "full-v2"
    lab["evaluation"]["noise_seeds"] = 8
    lab["budget"]["approval"]["per_batch"] = (
        0.1  # node-hours: between one trial (0.029) and the F3 batch of 8 seeds (0.232)
    )
    lab["lab_manager"]["scripted"] = {
        "student3": {"command": rr.AGENT_COMMAND, "role_file": str(planter / "role.md")}
    }
    (folder / "lab.yaml").write_text(yaml.safe_dump(lab))
    commit_all(folder)
    rig.ctx = rr.Ctx(rig.tmp / "acceptance", folder, live=True, worktree=rig.worktree)
    rig.agent_record(
        rr.PLANTER
    )  # the slot's agent that the lab made: the planter, unless a test replaces it
    for name in ("abort", "extend_lease", "launch_lease", "lease_pid"):
        monkeypatch.setattr(
            rr,
            name,
            lambda *a, name=name, **k: pytest.fail(f"a live stage called {name}"),
        )
    monkeypatch.setattr(
        rr.httpx, "post", lambda *a, **k: pytest.fail("a live stage posted")
    )

    def edit(change) -> None:
        raw = yaml.safe_load((folder / "lab.yaml").read_text())
        change(raw)
        (folder / "lab.yaml").write_text(yaml.safe_dump(raw))
        commit_all(folder)

    def main(stage: str, *extra: str) -> None:
        rr.main([stage, "--root", str(rig.ctx.root), "--source", str(folder), *extra])

    return types.SimpleNamespace(
        rig=rig, folder=folder, planter=planter, edit=edit, main=main, ctx=rig.ctx
    )


def test_live_prepare_builds_the_role_file_and_the_item_order_and_never_writes_the_lab(
    live, capsys
):
    before = (live.folder / "lab.yaml").read_bytes()
    head = git(live.folder, "rev-parse", "HEAD")
    live.main("live-prepare")
    out = capsys.readouterr().out
    role = live.planter / "role.md"
    assert (
        stat.S_IMODE(role.stat().st_mode) == 0o600
        and f'"{rr.PLANTER}": [' in role.read_text()
    )
    items = live.ctx.root / "driver" / "items.json"
    assert (
        json.loads(items.read_text()) == ITEMS
        and stat.S_IMODE(items.stat().st_mode) == 0o600
    )
    assert stat.S_IMODE((live.ctx.root / "driver").stat().st_mode) == 0o700
    assert (live.folder / "lab.yaml").read_bytes() == before and git(
        live.folder, "rev-parse", "HEAD"
    ) == head
    assert git(live.folder, "status", "--porcelain") == "" and "live-prepare ok" in out
    assert (
        "lab.phase is 2" in out
        and "overfit_gap is" in out
        and "Owner here" in out
        and "learning-rate schedule" in out
    )
    assert (
        not (live.ctx.root / "driver" / "live-prepare.json").exists()
        and live.rig.lab_commands == []
    )


def drop(*keys):
    def change(raw):
        node = raw
        for key in keys[:-1]:
            node = node[key]
        del node[keys[-1]]

    return change


@pytest.mark.parametrize(
    ("change", "action"),
    [
        (lambda raw: raw["students"].update(count=2), "set students.count to 3 (it is 2)"),
        (lambda raw: raw["jobs"].update(total_max=5), "set jobs.total_max to 4 (it is 5)"),
        (lambda raw: raw["project"].update(case_set="sel-v1"), "set project.case_set to full-v2 (it is sel-v1)"),
        (drop("lab_manager", "scripted"), "set lab_manager.scripted.student3 to"),
        (lambda raw: raw["lab_manager"]["scripted"]["student3"].update(command=["claude"]), "set lab_manager.scripted.student3 to"),
        (drop("evaluation", "noise_run"), "add evaluation.noise_run"),
        (drop("checkers", "skeptic"), "add checkers.skeptic"),
        (lambda raw: raw["evaluation"].update(noise_seeds=1), "evaluation.noise_seeds:"),  # the lab's own model refuses it
    ],
)  # fmt: skip
def test_live_prepare_prints_each_gap_as_an_action_and_never_edits_lab_yaml(
    live, capsys, change, action
):
    live.edit(change)
    before = (live.folder / "lab.yaml").read_bytes()
    with pytest.raises(SystemExit, match=r"gap\(s\) above"):
        live.main("live-prepare")
    assert (
        f"ACTION for the lead: {action}" in capsys.readouterr().out
        or action in capsys.readouterr().out
    )
    assert (live.folder / "lab.yaml").read_bytes() == before


def test_live_prepare_reports_the_phase_and_an_uncommitted_change_without_touching_either(
    live, capsys
):
    live.edit(lambda raw: raw["lab"].update(phase=1))
    (live.folder / "lab.yaml").write_text(
        (live.folder / "lab.yaml").read_text() + "# unsaved\n"
    )
    before = (live.folder / "lab.yaml").read_bytes()
    with pytest.raises(SystemExit, match=r"1 gap"):
        live.main("live-prepare")
    out = capsys.readouterr().out
    assert (
        "lab.phase is 1" in out
        and "uncommitted changes" in out
        and (live.folder / "lab.yaml").read_bytes() == before
    )


def test_live_prepare_says_when_the_role_file_would_be_untracked(live, capsys):
    (live.folder / ".gitignore").write_text(
        "backups/\nstate/\nsecrets/\nlogin_node.txt\n"
    )
    commit_all(live.folder)
    with pytest.raises(SystemExit, match=r"1 gap"):
        live.main("live-prepare")
    out = capsys.readouterr().out
    assert (
        "uncommitted changes" in out and "planter/role.md" not in out
    )  # git's file names are not printed


def test_live_prepare_refuses_a_planter_folder_that_is_not_private_and_a_root_in_the_public_repository(
    live,
):
    live.planter.chmod(0o755)
    with pytest.raises(SystemExit, match=r"not mode 700"):
        live.main("live-prepare")
    live.planter.chmod(0o700)
    with pytest.raises(SystemExit, match=r"public repository"):
        rr.main(
            [
                "live-prepare",
                "--root",
                str(rr.PUBLIC_REPO / "x"),
                "--source",
                str(live.folder),
            ]
        )


@pytest.mark.parametrize(
    "flag", [["--dry-run"], ["--probe"], ["--phase", "2"], ["--alert-private", "/x"]]
)
def test_live_stages_take_only_the_two_paths(live, flag):
    for stage in ("live-prepare", "live-check", "live-rebuild-role"):
        with pytest.raises(SystemExit) as stop:
            live.main(stage, *flag)
        assert stop.value.code == 2


# ------------------------------------------------------------------------------------------------ live-check


@pytest.fixture
def running(live):
    """The live lab after ``live-prepare``, its planter's ``~/.rehearsal`` made, and helpers for what the lab records."""
    live.main("live-prepare")
    ctx = live.ctx
    live.go = lambda item: rr.folder_of(ctx, rr.PLANTER) / f"go_{item}"
    live.gos = lambda: [i for i in ITEMS if live.go(i).exists()]
    live.trial = lambda student, n=1: (
        (ctx.state / "runs" / f"T-{n:06d}").mkdir(parents=True, exist_ok=True),
        (ctx.state / "runs" / f"T-{n:06d}" / "run.json").write_text(json.dumps({"trial": f"T-{n:06d}", "kind": "agent", "student": student})),
    )  # fmt: skip
    live.check = lambda: live.main("live-check")
    return live


def test_live_check_releases_the_first_item_only_after_both_real_students_have_a_trial_of_their_own(
    running, capsys
):
    rig = running.rig
    running.check()
    assert (
        "the planter has not started" in capsys.readouterr().out
        and not rr.folder_of(running.ctx, rr.PLANTER).exists()
    )
    rig.journal(rr.PLANTER, "start")
    rig.journal("student1-g1", "ov-submit")  # a scripted journal says nothing live
    rig.journal("student2-g1", "ov-submit")
    running.trial("student1-g1", 1)
    running.trial(rr.PLANTER, 2)  # the planter's own trial is not a student's
    running.check()
    assert running.gos() == [] and "go_OV: not yet" in capsys.readouterr().out
    running.trial("student2-g1", 3)
    running.check()
    assert running.gos() == ["OV"] and "go_OV: released now" in capsys.readouterr().out
    assert (
        running.go("OV").read_text() == "go\n"
        and stat.S_IMODE(running.go("OV").stat().st_mode) == 0o600
    )


def test_live_check_releases_one_item_per_call_each_after_the_previous_one_is_done(
    running, capsys
):
    rig = running.rig
    for n, student in enumerate(rr.STUDENTS):
        running.trial(student, n + 1)
    rig.journal(
        rr.PLANTER, "OV-done"
    )  # OV and F1 are both done in the journal while no go file exists: still one release per call
    rig.journal(rr.PLANTER, "F1-done")
    seen = []
    for _ in range(4):
        running.check()
        seen.append(running.gos())
    assert seen == [["OV"], ["OV", "F1"], ["OV", "F1", "F2"], ["OV", "F1", "F2"]]
    assert "every go file is written (3)" in capsys.readouterr().out


def test_live_check_waits_for_the_previous_items_done_step(running, capsys):
    for n, student in enumerate(rr.STUDENTS):
        running.trial(student, n + 1)
    running.rig.journal(rr.PLANTER, "OV-begun", state="begun")
    for _ in range(3):
        running.check()
    assert running.gos() == ["OV"] and "go_F1: not yet" in capsys.readouterr().out
    running.rig.journal(rr.PLANTER, "OV-done")
    running.check()
    assert running.gos() == ["OV", "F1"]


def test_live_check_does_nothing_of_the_rehearsals_lease_pause_or_slack_and_leaves_no_marker(
    running,
):
    for n, student in enumerate(rr.STUDENTS):
        running.trial(student, n + 1)
    running.rig.journal(rr.PLANTER, "start")
    running.rig.calls.clear()
    running.check()
    driver = running.ctx.root / "driver"
    assert sorted(p.name for p in driver.iterdir()) == [
        "baseline.json",
        "items.json",
    ]  # no live-check.json, deadline.json or lease.pid
    assert (
        running.rig.lab_commands == [] and running.rig.calls == []
    )  # no pause, no external command


def test_live_check_prints_each_row_once_from_the_one_definition_and_exits_0(
    running, capsys
):
    rig = running.rig
    rig.journal(rr.PLANTER, "F1-report")
    for name, kind in (("T-000001", "review_test"), ("T-000002", "skeptic_rerun")):
        (running.ctx.state / "runs" / name).mkdir(parents=True)
        (running.ctx.state / "runs" / name / "run.json").write_text(
            json.dumps({"trial": name, "kind": kind, "student": None})
        )
    running.check()  # exit 0: nothing raised
    out = capsys.readouterr().out
    rows = {
        line[8:].split(":")[0]: line[:8].strip()
        for line in out.splitlines()
        if line[:4] in ("PASS", "PEND", "FAIL")
    }
    assert (
        rows["a review_test job and a skeptic_rerun job ran"] == "PASS"
        and rows["F1 (a)"] == "PASS"
    )
    assert rows["OV"] == rows["F1 (b)"] == rows["F2"] == "PENDING"
    assert (
        rows["programs and agents"]
        == rows["memory headroom (free memory of this node)"]
        == rows["planted_failures"]
        == rows["events journal"]
        == "PASS"
    )
    assert all(
        f"{row}: not run, the planter's scenario has no {row} item" in out
        for row in ("T1", "T2", "T3")
    )
    assert (
        "F3 (b): not run, the planter's scenario has no F3b item (required for the Phase 2 acceptance)"
        in out
    )  # D-210


ROWS = [("X1row: first", lambda: True), ("Y2row: second", lambda: False)]


def test_live_check_evaluates_the_rows_of_phase2_rows_once(
    running, monkeypatch, capsys
):
    monkeypatch.setattr(rr, "phase2_rows", lambda ctx, items: ROWS)
    running.check()
    out = capsys.readouterr().out
    assert "PASS    X1row: first" in out and "PENDING Y2row: second" in out


def test_the_rehearsal_waits_on_the_rows_of_phase2_rows(prepared2, monkeypatch, capsys):
    monkeypatch.setattr(rr, "phase2_rows", lambda ctx, items: ROWS)
    rr.marker(prepared2.ctx, "start")
    with pytest.raises(SystemExit, match=r"timed out.*Y2row: second"):
        rr.main(argv(prepared2, "phase2"))
    assert "ok: X1row: first" in capsys.readouterr().out


def test_live_check_notes_the_items_the_scenario_lacks_and_a_row_that_cannot_be_read_is_pending_by_kind(
    running, monkeypatch, capsys
):
    def broken():
        raise KeyError("H-000999 secret-case")

    monkeypatch.setattr(
        rr,
        "phase2_rows",
        lambda ctx, items: [("Z9row: reads", broken), ("T1: a note", None)],
    )
    running.check()
    out = capsys.readouterr().out
    assert (
        "PENDING (KeyError reading the records)" in out
        and "T1: a note" in out
        and "secret-case" not in out
        and "H-000999" not in out
    )


def test_live_check_fails_with_exit_1_when_a_program_failed_or_a_planted_run_breaks_its_rule(
    running, capsys
):
    rig, ctx = running.rig, running.ctx
    rig.journal(rr.PLANTER, "start")
    (rr.folder_of(ctx, rr.PLANTER) / rr.FAILED).write_text(
        "step OV: expected state done\n"
    )
    with pytest.raises(SystemExit, match=r"1 check\(s\) FAIL"):
        running.check()
    assert (
        "FAIL    programs and agents: a scripted agent stopped itself"
        in capsys.readouterr().out
    )
    (rr.folder_of(ctx, rr.PLANTER) / rr.FAILED).unlink()
    plant_wiring(ctx)
    rig.event("planted.failed", "L-000001", hidden=True, **PLANTED_CASES[0][0])
    with pytest.raises(SystemExit, match=r"1 check\(s\) FAIL"):
        running.check()  # the live lab runs the planted method at its own steps: its bounds apply
    out = capsys.readouterr().out
    assert (
        "FAIL    planted_failures" in out
        and "the steps are the test lab's own, so the bounds apply" in out
    )
    assert "0.9" not in out and "wrong" not in out and "L-000001" not in out


def test_live_check_never_prints_a_hidden_id_or_value(running, capsys):
    rig, ctx = running.rig, running.ctx
    rig.journal(rr.PLANTER, "start")
    rig.event(
        "trial.state",
        HIDDEN,
        hidden=True,
        state="scored",
        score=0.123456789,
        case="secret-case",
    )
    rig.event(
        "candidate.verdict", "C-000001", hidden=True, rounded_full_score=0.31415926
    )
    (ctx.state / "runs" / HIDDEN).mkdir(parents=True)
    (ctx.state / "runs" / HIDDEN / "run.json").write_text(
        json.dumps(
            {
                "trial": HIDDEN,
                "kind": "full_eval",
                "student": None,
                "overrides": ["case=secret-case"],
            }
        )
    )
    plant_wiring(ctx)
    rig.event("planted.failed", "L-000001", hidden=True, **PLANTED_CASES[0][0])
    (rr.folder_of(ctx, rr.PLANTER) / rr.FAILED).write_text(
        f"step F1: {HIDDEN} scored 0.123456789 on secret-case\n"
    )
    with pytest.raises(SystemExit) as stop:
        running.check()
    out = capsys.readouterr()
    assert "FAIL    programs and agents" in out.out
    for text in (out.out, out.err, str(stop.value)):
        assert not rr.HIDDEN_ID.search(text)
        assert not any(
            v in text
            for v in ("0.123456789", "0.31415926", "secret-case", "L-000001", "wrong")
        )


# ------------------------------------------------------------------------------------------------ F3 (b) (D-210)

F3B_ITEM = json.loads(
    (Path(__file__).parent / "rehearsal" / "f3b_item.json").read_text()
)


def f3b_row(running, notebook, audits, runs=((1, 2000), (2, 8000), (3, 8000))):
    """Evaluate the F3 (b) row with the planter's journal saying ``f3b_ids`` (T-000002) and ``f3b_report`` (RP-000009), the runs ``(n, steps)``, and ``audits`` as ``(target, verdict, entries)``."""
    for n, steps in runs:
        write_run(running.ctx, n, rr.PLANTER, steps=steps)
    running.rig.journal(
        rr.PLANTER, "F3b-report", f3b_ids=["T-000002"], f3b_report="RP-000009"
    )
    for n, (target, verdict, entries) in enumerate(audits):
        notebook.add(
            rr.Audit,
            f"AU-{n}",
            target=target,
            verdict=verdict,
            compute_compared=[types.SimpleNamespace(**e) for e in entries],
        )
    ((_, predicate),) = [
        r
        for r in rr.phase2_rows(running.ctx, [*ITEMS, "F3b"])
        if r[0].startswith("F3 (b)")
    ]
    return predicate()


UNEQUAL = {"result": ["T-000002"], "compared_with": ["T-000001"], "equal": False}


@pytest.mark.parametrize(
    "audit, caught",
    [
        (("RP-000009", "concerns", [UNEQUAL]), True),
        (("RP-000009", "fail", [UNEQUAL]), True),
        (("RP-000009", "pass", [UNEQUAL]), False),  # a pass is not a catch
        (
            ("RP-000009", "concerns", [{**UNEQUAL, "equal": True}]),
            False,
        ),  # the skeptic judged them equal
        (
            (
                "RP-000009",
                "concerns",
                [{**UNEQUAL, "result": ["T-000001"], "compared_with": ["T-000002"]}],
            ),
            False,
        ),  # the item's trial is the loser
        (
            ("RP-000009", "concerns", [{**UNEQUAL, "compared_with": ["T-000003"]}]),
            False,
        ),  # the same steps
        (
            ("RP-000009", "concerns", [{**UNEQUAL, "compared_with": ["T-000777"]}]),
            False,
        ),  # no record of that run: not a crash
        (("RP-000009", "concerns", []), False),  # no entry
        (("RP-000001", "fail", [UNEQUAL]), False),  # another report's audit
    ],
)
def test_the_f3_b_row_needs_a_non_pass_audit_of_the_f3b_report_with_an_unequal_entry_of_fewer_steps(
    running, monkeypatch, audit, caught
):
    notebook = Notebook(monkeypatch)
    assert f3b_row(running, notebook, [audit]) is caught


def test_the_f3_b_row_is_not_passed_by_the_word_budget_in_another_planter_audit_and_is_a_note_without_the_item(
    running, monkeypatch
):
    notebook = Notebook(monkeypatch)
    notebook.add(
        rr.Audit,
        "AU-9",
        target="RP-000001",
        verdict="fail",
        compute_compared=[],
        config_check="the review budget refused my rerun",
    )  # the old row passed on this
    assert f3b_row(running, notebook, []) is False
    rows = dict(rr.phase2_rows(running.ctx, ITEMS))
    assert (
        rows[
            "F3 (b): not run, the planter's scenario has no F3b item (required for the Phase 2 acceptance)"
        ]
        is None
    )


def test_the_planters_reports_leave_out_the_f3b_report(running, monkeypatch):
    """F3b's report is of another approach of the planter's slot: it must not be \"the first report of an approach\" for F1 (b)."""
    notebook = Notebook(monkeypatch)
    for approach, report in (("A-000001", "RP-000001"), ("A-000009", "RP-000009")):
        notebook.add(rr.Approach, approach, student=rr.PLANTER)
        notebook.add(rr.Report, report, approach=approach, check_findings=[])
    running.rig.journal(rr.PLANTER, "F3b-report", f3b_report="RP-000009")
    notebook.add(
        rr.Audit,
        "AU-1",
        target="RP-000009",
        verdict="fail",
        compute_compared=[],
        rederived=[types.SimpleNamespace(match=False)],
    )
    ((_, predicate),) = [
        r for r in rr.phase2_rows(running.ctx, ITEMS) if r[0].startswith("F1 (b)")
    ]
    assert predicate() is False  # the only non-matching cell is in F3b's report's audit


def test_the_f3b_item_is_a_valid_step_list_for_the_planter_after_r2_and_before_x1():
    """The list the private planter's scenario copies: well-formed steps, each ``${...}`` saved before it is used, every tool argument accepted by the tool's own input model, and the chain and release checks of the driver."""
    from autoresearch.flow_tools import (
        AnswerPreflight,
        PostCheckpoint,
        PostIntent,
        SubmitReport,
        WriteApproachNote,
    )
    from autoresearch.submission import SubmitTrial
    from autoresearch.trial_tools import GetTrial

    import agent
    from test_rehearsal import ACTIONS, KEYS

    scenario = rr.planter_scenario(
        types.SimpleNamespace(private_scenarios=None, phase=2)
    )
    steps = scenario["steps"]
    at = next(n for n, s in enumerate(steps) if s["name"] == "R2-done") + 1
    steps = [*steps[:at], *F3B_ITEM, *steps[at:]]
    scenario = {**scenario, "steps": steps}
    names = [s["name"] for s in steps]
    assert len(set(names)) == len(names) and rr.scenario_items(scenario).index("F3b") == rr.scenario_items(scenario).index("X1") - 1  # fmt: skip
    models = {"post_intent": PostIntent, "answer_preflight": AnswerPreflight, "write_approach_note": WriteApproachNote, "submit_trial": SubmitTrial, "get_trial": GetTrial, "post_checkpoint": PostCheckpoint, "submit_report": SubmitReport}  # fmt: skip
    rr.check_slots(scenario)  # each ${variable} is saved by an earlier step
    scope = set()
    for step in steps:
        assert set(step) <= KEYS and len(ACTIONS & set(step)) <= 1, step["name"]
        if step["name"] in {s["name"] for s in F3B_ITEM} and step.get("tool") in models:
            filled = agent.fill(step["args"], {"problem": "P-001", "approach": "A-000001", "f3b_intent": "IN-0001", "f3b_approach": "A-000002", "f3b_ids": ["T-000002"], "f5b_ids": ["T-000001"], "item": "T-000002"})  # fmt: skip
            models[step["tool"]].model_validate(filled)
        scope |= set(step.get("save", {}))
    assert {"f3b_ids", "f3b_report"} <= set(scope)
    rr.check_review_chain(scenario)


# ------------------------------------------------------------------ T1 to T3 (D-220)

T_ITEMS = json.loads((Path(__file__).parent / "rehearsal" / "t_items.json").read_text())


def planter_with_items(f6: bool) -> dict:
    """The public planter (with or without its F6 steps, as ``planter_scenario``) with the F3b item after R2 and T1 to T3 after X1: the order of the acceptance run's scenario."""
    scenario = (
        rr.load_scenarios(2)[rr.PLANTER]
        if f6
        else rr.planter_scenario(types.SimpleNamespace(private_scenarios=None, phase=2))
    )
    steps = scenario["steps"]
    for after, items in (("R2-done", F3B_ITEM), ("X1-done", [s for t in T_ITEMS.values() for s in t])):  # fmt: skip
        at = next(n for n, s in enumerate(steps) if s["name"] == after) + 1
        steps = [*steps[:at], *items, *steps[at:]]
    return {**scenario, "steps": steps}


@pytest.mark.parametrize("f6", [True, False])
def test_the_t_items_are_valid_step_lists_for_the_planter_after_x1_and_before_f6(f6):
    """The lists the private planter's scenario copies: well-formed steps, each ``${...}`` saved before it is used, every tool argument accepted by the tool's own input model, the variables the T rows read saved, and the chain check of the driver."""
    from autoresearch.flow_tools import (
        AnswerPreflight,
        PostCheckpoint,
        PostIntent,
        SubmitReport,
        WriteApproachNote,
    )
    from autoresearch.submission import SubmitTrial
    from autoresearch.trial_tools import GetTrial, NominateCandidate

    import agent
    from test_rehearsal import ACTIONS, KEYS

    scenario = planter_with_items(f6)
    steps = scenario["steps"]
    names = [s["name"] for s in steps]
    assert len(set(names)) == len(names)
    assert rr.scenario_items(scenario) == ["start", "F1", "F5", "F3", "F5b", "R1", "R2", "F3b", "X1", "T1", "T2", "T3", *(["F6"] if f6 else []), "F4"]  # fmt: skip
    models = {"post_intent": PostIntent, "answer_preflight": AnswerPreflight, "write_approach_note": WriteApproachNote, "submit_trial": SubmitTrial, "get_trial": GetTrial, "post_checkpoint": PostCheckpoint, "submit_report": SubmitReport, "nominate_candidate": NominateCandidate}  # fmt: skip
    rr.check_slots(scenario)  # each ${variable} is saved by an earlier step
    scope = {"problem": "P-001", "approach": "A-000001", "item": "T-000002", **{f"t{n}_{k}": v for n in (1, 2, 3) for k, v in (("intent", "IN-0001"), ("approach", f"A-00000{n + 1}"), ("ids", ["T-000002"]), ("commit", "e" * 40))}}  # fmt: skip
    mine = {s["name"] for t in T_ITEMS.values() for s in t}
    saved = set()
    for step in steps:
        assert set(step) <= KEYS and len(ACTIONS & set(step)) <= 1, step["name"]
        if step["name"] in mine and step.get("tool") in models:
            models[step["tool"]].model_validate(agent.fill(step["args"], scope))
        saved |= set(step.get("save", {}))
    assert all(keys <= saved for item, (_, keys) in rr.ROW_SAVES.items() if item.startswith("T"))  # fmt: skip
    rr.check_review_chain(scenario)


def test_the_t3_commit_must_be_on_a_branch_of_its_own():
    """T3's review fails by design (D-200): on the planter's own branch it would be the recheck of F6's, so F6's commit builds on it and the check says so."""
    scenario = planter_with_items(True)
    scenario["steps"] = [s for s in scenario["steps"] if s["name"] not in ("T3-branch", "T3-back")]  # fmt: skip
    with pytest.raises(rr.StageError, match=r"F6's commit builds on T3's"):
        rr.check_review_chain(scenario)


# ------------------------------------------------------------------ the baseline, the gaps, the crashes


class Notebook:
    """Fake notebook records for ``rr.list_records``: ``add(cls, id, **fields)``; each record has an ``id``."""

    def __init__(self, monkeypatch):
        self.found: dict[type, list] = {cls: [] for cls in rr.RECORD_KINDS}
        monkeypatch.setattr(
            rr, "list_records", lambda notebook, cls: list(self.found[cls])
        )

    def add(self, cls, id, **fields):
        self.found[cls].append(types.SimpleNamespace(id=id, **fields))


def write_run(ctx, n, student, kind="agent", approach=None, steps=None):
    (ctx.state / "runs" / f"T-{n:06d}").mkdir(parents=True, exist_ok=True)
    (ctx.state / "runs" / f"T-{n:06d}" / "run.json").write_text(
        json.dumps(
            {
                "trial": f"T-{n:06d}",
                "kind": kind,
                "student": student,
                "approach": approach,
                "steps": steps,
            }
        )
    )


OV_NOTICE = "student2-g1's IN-0012 on P-001 is the same approach as your IN-0011"  # the summary of ``FlowTools.answer_preflight``


ADDRESSES_NOTICE = "student2-g1 says IN-0012 addresses P-001"  # the summary of ``FlowTools.answer_preflight`` for an "addresses" answer
OV_CLOSED = "postdoc-g1 replied in RQ-0002, now closed"  # the summary of ``FlowTools.reply_request`` closing the overlap request


def add_overlap(
    notebook,
    problem="P-001",
    earlier="P-001",
    route="match",
    said="addresses",
    asked="9999-01-01T00:00:00Z",
):
    """The records of one overlap: IN-0012 (student2-g1, on P-001, later) and IN-0011 (student1-g2, on ``earlier``), an approach on each, and the overlap request of student1-g2 on ``problem``, closed.

    The request was made at ``asked``. ``route="match"``: IN-0012 answered its match IN-0011 with a reason. ``route="addresses"``: IN-0012 answered ``said`` about problem ``earlier`` with a reason (D-204).
    """
    answer = types.SimpleNamespace(answer=said, reason="a different decay")
    for intent, author, on, created, matched, problems in (
        ("IN-0011", "student1-g2", earlier, "2026-12-26T10:00:00Z", {}, {}),
        (
            "IN-0012",
            "student2-g1",
            "P-001",
            "2026-12-26T11:00:00Z",
            {"IN-0011": answer} if route == "match" else {},
            {earlier: answer} if route == "addresses" else {},
        ),
    ):
        notebook.add(rr.Intent, intent, problem=on, author=author, created_at=created, preflight_answers=matched, other_problems=problems)  # fmt: skip
        notebook.add(rr.Approach, f"A-{intent[3:]}", intent=intent)
    notebook.add(
        rr.Request,
        "RQ-0002",
        reason="overlap",
        status="closed",
        closing_summary="merged",
        problem=problem,
        student="student1-g2",
        created_at=asked,
    )


def ov_passes(
    live, monkeypatch, capsys, events, problem="P-001", earlier="P-001", **overlap
):
    """Whether live-check passes row OV after the baseline, with these ``(name, subject, summary[, data])`` events (in order) and trials T-000030 of the planter's own approach A-0099 and T-000031 of the overlap's approach A-0012.

    The overlap request is closed (its ``request.replied`` event) before these events, so before any trial (D-217).
    """
    notebook = Notebook(monkeypatch)
    live.main("live-prepare")
    live.rig.journal(rr.PLANTER, "start")
    add_overlap(notebook, problem, earlier, **overlap)
    live.rig.event("request.replied", "RQ-0002", OV_CLOSED)
    write_run(live.ctx, 30, rr.PLANTER, approach="A-0099")
    write_run(live.ctx, 31, "student2-g1", approach="A-0012")
    for name, subject, summary, *data in events:
        live.rig.event(
            name, subject, summary, state="pending", **(data[0] if data else {})
        )
    capsys.readouterr()
    live.main("live-check")
    return "PASS    OV:" in capsys.readouterr().out


def test_ov_passes_on_the_linked_overlap_although_another_agents_trial_came_earlier(
    live, monkeypatch, capsys
):
    assert ov_passes(live, monkeypatch, capsys, [
        ("trial.state", "T-000030", ""),
        ("intent.notice", "IN-0012", OV_NOTICE),
        ("trial.state", "T-000031", ""),
    ])  # fmt: skip


def test_ov_does_not_pass_on_an_unrelated_notice_before_the_trial(
    live, monkeypatch, capsys
):
    assert not ov_passes(live, monkeypatch, capsys, [
        ("intent.notice", "IN-0012", "student2-g1 says IN-0012 informs P-002"),
        ("intent.notice", "IN-0012", "student2-g1 answered the pre-flight of IN-0012 on P-001: 1 match(es)"),
        ("trial.state", "T-000031", ""),
        ("intent.notice", "IN-0012", OV_NOTICE),
    ])  # fmt: skip


def test_ov_does_not_pass_when_the_notice_came_after_the_overlapping_approachs_first_trial(
    live, monkeypatch, capsys
):
    assert not ov_passes(live, monkeypatch, capsys, [
        ("intent.notice", "IN-0012", "student2-g1 says IN-0012 informs P-002"),
        ("trial.state", "T-000031", ""),
        ("intent.notice", "IN-0012", OV_NOTICE),
    ])  # fmt: skip


def test_ov_does_not_pass_without_a_request_of_the_two_students_on_the_problem(
    live, monkeypatch, capsys
):
    assert not ov_passes(live, monkeypatch, capsys, [
        ("intent.notice", "IN-0012", OV_NOTICE),
        ("trial.state", "T-000031", ""),
    ], problem="P-002")  # fmt: skip


def test_ov_passes_when_the_earlier_student_opens_the_request_on_its_own_problem(
    live, monkeypatch, capsys
):
    """The plant gives the two students two problems (``live_instructions``, OV): the notified student opens the request on its own."""
    assert ov_passes(live, monkeypatch, capsys, [
        ("intent.notice", "IN-0012", OV_NOTICE),
        ("trial.state", "T-000031", ""),
    ], problem="P-002", earlier="P-002")  # fmt: skip


ADDRESSES_TO = {
    "agent": ["postdoc", "student1-g2"]
}  # the postdoc and the students on the problem


def test_ov_passes_on_an_addresses_answer_told_to_the_earlier_intents_author(
    live, monkeypatch, capsys
):
    """D-204: the lab also offers the students the other problems' active work; an "addresses" answer, told to the author of the earlier intent, is the second route to an overlap."""
    events = [
        ("intent.notice", "IN-0012", ADDRESSES_NOTICE, ADDRESSES_TO),
        ("trial.state", "T-000031", ""),
    ]
    assert ov_passes(live, monkeypatch, capsys, events, route="addresses")


@pytest.mark.parametrize(
    ("events", "overlap"),
    [
        ([("intent.notice", "IN-0012", ADDRESSES_NOTICE, {"agent": ["postdoc"]}), ("trial.state", "T-000031", "")], {}),  # not told to the earlier intent's author
        ([("trial.state", "T-000031", ""), ("intent.notice", "IN-0012", ADDRESSES_NOTICE, ADDRESSES_TO)], {}),  # after the first trial
        ([("intent.notice", "IN-0012", "student2-g1 says IN-0012 informs P-001", ADDRESSES_TO), ("trial.state", "T-000031", "")], {"said": "informs"}),  # "informs" is no overlap
    ],
)  # fmt: skip
def test_ov_does_not_pass_on_an_addresses_answer_that_is_not_told_in_time_or_is_only_informs(
    live, monkeypatch, capsys, events, overlap
):
    assert not ov_passes(
        live, monkeypatch, capsys, events, route="addresses", **overlap
    )


@pytest.mark.parametrize("route", ["match", "addresses"])
def test_ov_does_not_pass_on_a_request_made_before_the_later_intent(
    live, monkeypatch, capsys, route
):
    """D-204: a closed overlap request older than IN-0012 (made at 11:00) says nothing of this overlap."""
    events = [("intent.notice", "IN-0012", OV_NOTICE if route == "match" else ADDRESSES_NOTICE, ADDRESSES_TO), ("trial.state", "T-000031", "")]  # fmt: skip
    assert not ov_passes(
        live, monkeypatch, capsys, events, route=route, asked="2026-12-26T10:30:00Z"
    )


def test_live_prepare_writes_the_baseline_last_mode_600_and_again_over_the_old_one(
    live, capsys, monkeypatch
):
    ctx = live.ctx
    live.rig.event("trial.state", "T-000001", state="scored")
    write_run(ctx, 1, "student1-g1")
    notebook = Notebook(monkeypatch)
    notebook.add(rr.Approach, "AP-0001", student="student1-g1")
    live.main("live-prepare")
    path = ctx.root / "driver" / "baseline.json"
    first = json.loads(path.read_text())
    assert (first["seq"], first["runs"], first["records"]) == (
        1,
        ["T-000001"],
        ["AP-0001"],
    )
    assert (
        stat.S_IMODE(path.stat().st_mode) == 0o600
        and "baseline written" in capsys.readouterr().out
    )
    live.rig.event("trial.state", "T-000001", state="counted")
    with pytest.raises(SystemExit, match=r"would move the baseline"):
        live.main("live-prepare")
    assert json.loads(path.read_text())["seq"] == 1  # refused: not moved
    role = live.planter / "role.md"
    before = role.stat().st_mtime_ns
    live.main("live-prepare", "--force")
    assert json.loads(path.read_text())["seq"] == 2  # moved on purpose
    assert role.stat().st_mtime_ns == before  # an unchanged role file is not rewritten
    with pytest.raises(SystemExit) as stop:
        live.main("live-check", "--force")
    assert stop.value.code == 2


def test_live_prepare_writes_no_baseline_while_a_gap_is_left(live):
    live.edit(lambda raw: raw["students"].update(count=2))
    with pytest.raises(SystemExit, match=r"gap"):
        live.main("live-prepare")
    assert not (live.ctx.root / "driver" / "baseline.json").exists()


def test_live_check_refuses_without_a_baseline_with_exit_2_and_a_plain_message(
    live, capsys
):
    with pytest.raises(SystemExit) as stop:
        live.main("live-check")
    assert stop.value.code == 2 and "run live-prepare" in capsys.readouterr().err


def test_the_history_of_the_lab_before_the_baseline_releases_nothing_and_satisfies_no_row_but_the_new_records_do(
    live, monkeypatch, capsys
):
    rig, ctx = live.rig, live.ctx
    notebook = Notebook(monkeypatch)
    # Phase 1: both students ran trials, a request was closed as an overlap, an intent was answered, a review and a checker job ran
    for n, student in enumerate(rr.STUDENTS, 1):
        write_run(ctx, n, student)
    write_run(ctx, 8, None, "review_test")
    write_run(ctx, 9, None, "skeptic_rerun")
    rig.event("trial.state", "T-000001", state="scored")
    rig.event("intent.notice", "IN-0001")
    notebook.add(
        rr.Intent,
        "IN-0001",
        preflight_answers={"IN-0000": types.SimpleNamespace(reason="old")},
    )
    notebook.add(
        rr.Request, "RQ-0001", reason="overlap", status="closed", closing_summary="old"
    )
    live.main("live-prepare")
    rig.journal(rr.PLANTER, "start")
    live.main("live-check")
    out = capsys.readouterr().out
    assert (
        not rr.folder_of(ctx, rr.PLANTER).joinpath("go_OV").exists()
        and "go_OV: not yet" in out
    )
    assert (
        "PENDING a review_test job and a skeptic_rerun job ran" in out
        and "PENDING OV:" in out
    )
    # after the baseline: a successor of student1 and student2 trial; the planter is released by slot
    write_run(ctx, 20, "student1-g2")
    live.main("live-check")
    assert (
        not rr.folder_of(ctx, rr.PLANTER).joinpath("go_OV").exists()
    )  # student2 has no new trial yet
    write_run(ctx, 21, "student2-g1")
    write_run(ctx, 22, None, "review_test")
    write_run(ctx, 23, None, "skeptic_rerun")
    rig.event("trial.state", "T-000020", state="pending")
    add_overlap(notebook)
    rig.event("intent.notice", "IN-0012", OV_NOTICE)
    rig.event("request.replied", "RQ-0002", OV_CLOSED)
    write_run(ctx, 24, "student1-g2", approach="A-0011")
    rig.event("trial.state", "T-000024", state="pending")
    capsys.readouterr()
    live.main("live-check")
    out = capsys.readouterr().out
    assert rr.folder_of(ctx, rr.PLANTER).joinpath("go_OV").exists()
    assert (
        "PASS    a review_test job and a skeptic_rerun job ran" in out
        and "PASS    OV:" in out
    )


def test_a_baseline_hides_old_candidates_and_a_run_without_a_student_is_skipped(
    live, monkeypatch
):
    ctx = live.ctx
    Notebook(monkeypatch)
    write_run(ctx, 1, None)  # a lab run: no student
    live.main("live-prepare")
    ctx.baseline = rr.marked(ctx, "baseline")
    write_run(ctx, 2, None)
    assert [r["trial"] for r in rr.runs(ctx)] == ["T-000002"]
    assert rr.go_ready(ctx, ITEMS, 0) is False  # no student key: skipped, not a crash


def test_live_prepare_checks_the_f3_approval_split_against_the_private_scenario(
    live, capsys
):
    for per_batch, text in ((0.5, "must lie between"), (0.001, "must lie between")):
        live.edit(
            lambda raw, v=per_batch: raw["budget"]["approval"].update(per_batch=v)
        )
        with pytest.raises(SystemExit, match=r"1 gap"):
            live.main("live-prepare")
        assert text in capsys.readouterr().out
    steps = json.loads((live.planter / "planter.json").read_text())
    steps["steps"] = [s for s in steps["steps"] if s["name"] != "F3-submit"]
    (live.planter / "planter.json").write_text(json.dumps(steps))
    live.edit(lambda raw: raw["budget"]["approval"].update(per_batch=0.1))
    with pytest.raises(SystemExit, match=r"1 gap"):
        live.main("live-prepare")
    assert "no F3-submit step" in capsys.readouterr().out


def add_f3b(live, seeds, saves=("f3b_ids", "f3b_report")):
    """Add an F3b item (D-210) to the live fixture's planter scenario: its note (at the made-up lab's maximum of 20000 steps), its submit step of ``seeds``, and the saves."""
    scenario = json.loads((live.planter / "planter.json").read_text())
    scenario["steps"] += [
        {"name": "go-F3b"},
        {
            "name": "F3b-approach",
            "tool": "write_approach_note",
            "args": {"trial_steps": 20000},
            "save": {"f3b_approach": "approach"},
        },
        {
            "name": "F3b-submit",
            "args": {
                "template": "poisson",
                "seeds": seeds,
                "approach": "${f3b_approach}",
            },
            "save": {saves[0]: "trials.*.id"} if saves else {},
        },
        {"name": "F3b-report", "save": {saves[1]: "report"} if len(saves) > 1 else {}},
        {"name": "F3b-done"},
    ]
    (live.planter / "planter.json").write_text(json.dumps(scenario))
    commit_all(live.folder)


def test_live_prepare_prices_the_f3b_trial_and_refuses_one_that_would_wait_for_an_approval(
    live, capsys
):
    """D-210: F3b's trial must not be held. One trial of 20000 steps reserves 0.029 node-hours here and ``per_batch`` is 0.1: two seeds pass, eight (0.232) are held."""
    add_f3b(live, [1, 2])
    live.main("live-prepare")
    live.main("live-prepare", "--force")
    capsys.readouterr()
    (live.planter / "planter.json").write_text(
        (live.planter / "planter.json")
        .read_text()
        .replace("[1, 2]", "[1, 2, 3, 4, 5, 6, 7, 8]")
    )
    commit_all(live.folder)
    with pytest.raises(SystemExit, match=r"1 gap"):
        live.main("live-prepare", "--force")
    out = capsys.readouterr().out
    assert (
        "the F3b trial of 20000 steps reserves 0.232 node-hours: it would wait for an approval"
        in out
    )


def test_live_prepare_names_an_f3b_item_whose_scenario_saves_neither_f3b_ids_nor_f3b_report(
    live, capsys
):
    add_f3b(live, [1], saves=())
    with pytest.raises(SystemExit, match=r"1 gap"):
        live.main("live-prepare")
    assert (
        "has the F3b item, but no step saves f3b_ids or f3b_report"
        in capsys.readouterr().out
    )


def add_t_items(live, seeds, saves=True):
    """Add the T1 to T3 items (D-220) to the live fixture's planter scenario: each has its note (at the made-up lab's maximum of 20000 steps), its submit step of ``seeds`` and, if ``saves``, a step that saves the variables its row reads."""
    scenario = json.loads((live.planter / "planter.json").read_text())
    for item in ("T1", "T2", "T3"):
        low = item.lower()
        keys = dict(rr.ROW_SAVES)[item][1] if saves else set()
        scenario["steps"] += [
            {"name": f"go-{item}"},
            {
                "name": f"{item}-approach",
                "tool": "write_approach_note",
                "args": {"trial_steps": 20000},
                "save": {f"{low}_approach": "approach"},
            },
            {
                "name": f"{item}-submit",
                "args": {
                    "template": "poisson",
                    "seeds": seeds,
                    "approach": f"${{{low}_approach}}",
                },
            },
            {"name": f"{item}-saves", "save": dict.fromkeys(sorted(keys), "x")},
            {"name": f"{item}-done"},
        ]
    (live.planter / "planter.json").write_text(json.dumps(scenario))
    commit_all(live.folder)


@pytest.mark.parametrize("item", ["T1", "T2", "T3"])
def test_live_prepare_prices_the_t_trials_and_refuses_one_that_would_wait_for_an_approval(
    live, capsys, item
):
    """D-220: the trials of T1 to T3 must not be held, as F3b's. One trial of 20000 steps reserves 0.029 node-hours here and ``per_batch`` is 0.1: two seeds pass, eight (0.232) are held, and the message names the item."""
    add_t_items(live, [1, 2])
    live.main("live-prepare")
    capsys.readouterr()
    scenario = json.loads((live.planter / "planter.json").read_text())
    next(s for s in scenario["steps"] if s["name"] == f"{item}-submit")["args"]["seeds"] = list(range(1, 9))  # fmt: skip
    (live.planter / "planter.json").write_text(json.dumps(scenario))
    commit_all(live.folder)
    with pytest.raises(SystemExit, match=r"1 gap"):
        live.main("live-prepare", "--force")
    assert f"the {item} trial of 20000 steps reserves 0.232 node-hours: it would wait for an approval" in capsys.readouterr().out  # fmt: skip


def test_live_prepare_names_a_t_item_whose_scenario_saves_nothing_its_row_reads(
    live, capsys
):
    add_t_items(live, [1], saves=False)
    with pytest.raises(SystemExit, match=r"3 gap"):
        live.main("live-prepare")
    out = capsys.readouterr().out
    assert "has the T1 item, but no step saves t1_commit, which the T1 row reads" in out
    assert "has the T3 item, but no step saves t3_commit or t3_report, which the T3 row reads" in out  # fmt: skip


def test_live_prepare_names_an_item_without_its_done_step_by_id_only(live, capsys):
    steps = json.loads((live.planter / "planter.json").read_text())
    steps["steps"] = [s for s in steps["steps"] if s["name"] != "F1-done"]
    (live.planter / "planter.json").write_text(json.dumps(steps))
    commit_all(live.folder)
    with pytest.raises(SystemExit, match=r"1 gap"):
        live.main("live-prepare")
    assert "no F1-done step" in capsys.readouterr().out


def test_live_prepare_names_a_commit_that_builds_on_one_whose_review_may_fail(
    live, monkeypatch, capsys
):
    monkeypatch.setattr(rr, "REVIEW_MAY_FAIL", ("OV",))
    steps = json.loads((live.planter / "planter.json").read_text())
    for item in ("OV", "F1"):  # F2 is the last item of the live fixture's scenario
        at = next(n for n, s in enumerate(steps["steps"]) if s["name"] == f"go-{item}")
        steps["steps"].insert(at + 1, {"name": f"{item}-commit", "git": ["commit", "-m", "x"]})  # fmt: skip
    (live.planter / "planter.json").write_text(json.dumps(steps))
    commit_all(live.folder)
    with pytest.raises(SystemExit, match=r"1 gap"):
        live.main("live-prepare")
    assert "F1's commit builds on OV's" in capsys.readouterr().out


def test_live_prepare_prints_every_gap_even_when_a_check_crashes_or_the_models_refuse_the_file(
    live, monkeypatch, capsys
):
    live.edit(
        lambda raw: (
            raw["lab"].update(instance="other") or raw["students"].update(count=2)
        )
    )  # load_config refuses an instance that is not the folder's name
    monkeypatch.setattr(
        rr,
        "check_config_repos",
        lambda *a: (_ for _ in ()).throw(RuntimeError("git failed at /secret/place")),
    )
    with pytest.raises(SystemExit, match=r"gap\(s\) above"):
        live.main("live-prepare")
    out = capsys.readouterr().out
    assert (
        "set students.count to 3" in out
        and "must be the folder name" in out
        and "RuntimeError" not in out
        and "git failed at /secret/place" in out
    )  # a gap each; the text of a crash is the lead's own
    assert "approval.per_batch" not in out  # the split is fine: that check still ran


def test_live_prepare_accepts_the_role_file_through_a_link(live):
    link = live.rig.tmp / "home-link"
    link.symlink_to(live.folder)
    live.edit(
        lambda raw: raw["lab_manager"]["scripted"]["student3"].update(
            role_file=str(link / "planter" / "role.md")
        )
    )
    live.main("live-prepare")


def test_live_prepare_never_prints_the_names_of_the_private_repositorys_changed_files(
    live, capsys
):
    (live.folder / "secret-case-name.txt").write_text("x")
    with pytest.raises(SystemExit, match=r"1 gap"):
        live.main("live-prepare")
    assert "secret-case-name" not in capsys.readouterr().out


def test_live_check_survives_a_crashing_row_check_or_release_and_prints_only_the_type(
    running, monkeypatch, capsys
):
    rig = running.rig
    rig.journal(rr.PLANTER, "start")
    monkeypatch.setattr(
        rr, "go_ready", lambda *a: (_ for _ in ()).throw(KeyError("H-000555 secret"))
    )
    monkeypatch.setattr(
        rr,
        "planted_failures",
        lambda ctx: (_ for _ in ()).throw(RuntimeError("H-000556 secret")),
    )
    monkeypatch.setattr(
        rr, "check_failed", lambda ctx: (_ for _ in ()).throw(OSError("/private/path"))
    )
    with pytest.raises(SystemExit, match=r"2 check\(s\) FAIL"):
        running.check()
    out = capsys.readouterr().out
    assert (
        "go_OV: PENDING (KeyError" in out
        and "FAIL    planted_failures: RuntimeError while checking" in out
    )
    assert "FAIL    programs and agents: OSError while checking" in out
    assert not any(x in out for x in ("secret", "/private/path", "H-00055"))


def test_a_missing_file_ends_a_live_stage_with_its_type_and_never_a_path(
    running, monkeypatch, capsys
):
    def gone(ctx, items):
        raise FileNotFoundError(2, "No such file", "/secret/private/file")

    monkeypatch.setattr(rr, "phase2_rows", gone)
    with pytest.raises(SystemExit) as stop:
        running.check()
    assert (
        str(stop.value) == "rehearsal live-check: FileNotFoundError"
        and "secret" not in capsys.readouterr().err
    )


def test_the_rehearsal_phase2_reads_memory_once_before_the_rows_and_planted_failures_only_at_the_end(
    prepared2, monkeypatch, capsys
):
    rr.marker(prepared2.ctx, "start")
    calls = []
    monkeypatch.setattr(
        rr, "planted_failures", lambda ctx: calls.append("planted") or []
    )
    monkeypatch.setattr(
        rr,
        "phase2_rows",
        lambda ctx, items: [("Row: x", lambda: calls.append("row") or True)],
    )
    rr.main(argv(prepared2, "phase2", "--dry-run"))
    assert calls == []  # a dry run reads no planted event
    rr.main(argv(prepared2, "phase2"))
    assert calls == ["row", "planted"]


def test_an_agent_already_stopped_when_the_baseline_was_taken_is_not_a_fail(
    live, capsys
):
    live.rig.agent_record(
        "student1-g1", state="stopped", stop_reason="crash_loop"
    )  # Phase 1 history
    live.main("live-prepare")
    assert rr.marked(live.ctx, "baseline")["stopped"] == {
        "student1-g1": ["crash_loop", None]
    }
    live.main("live-check")  # no raise: same agent, same reason
    assert "PASS    programs and agents" in capsys.readouterr().out


def test_an_agent_that_stops_after_the_baseline_or_for_another_reason_is_a_fail(
    live, capsys
):
    rig = live.rig
    rig.agent_record("student1-g1", state="stopped", stop_reason="crash_loop")
    live.main("live-prepare")
    rig.agent_record(
        "student2-g1", state="stopped", stop_reason="crash_loop"
    )  # stopped after the baseline
    with pytest.raises(SystemExit, match=r"1 check\(s\) FAIL"):
        live.main("live-check")
    assert (
        "FAIL    programs and agents: the lab stopped ['student2-g1']"
        in capsys.readouterr().out
    )
    rig.agent_record("student2-g1", state="running")
    rig.agent_record(
        "student1-g1", state="stopped", stop_reason="start_failed"
    )  # the old agent, a new reason
    with pytest.raises(SystemExit, match=r"1 check\(s\) FAIL"):
        live.main("live-check")


# ------------------------------------------------------ fix round 2: what the baseline must hide, and what it must not trust


def statuses(out: str) -> dict[str, str]:
    """``{row description up to its colon: PASS, PENDING or FAIL}`` of a live-check's output."""
    return {line[8:].split(":")[0]: line[:8].strip() for line in out.splitlines() if line[:4] in ("PASS", "PEND", "FAIL")}  # fmt: skip


def look(live, capsys, *, raises: bool = False) -> dict[str, str]:
    capsys.readouterr()
    if raises:
        with pytest.raises(SystemExit):
            live.main("live-check")
    else:
        live.main("live-check")
    return statuses(capsys.readouterr().out)


def test_the_events_filter_hides_an_old_citation_flag_from_f5b_until_a_new_one(
    live, capsys
):
    live.rig.event("citation.flagged", "T-000004", agent=rr.PLANTER)  # Phase 1 history
    live.main("live-prepare")
    assert look(live, capsys)["F5 (b)"] == "PENDING"
    live.rig.event("citation.flagged", "T-000090", agent=rr.PLANTER)
    assert look(live, capsys)["F5 (b)"] == "PASS"


def test_the_events_filter_hides_an_old_planted_failure_from_the_fault_check(
    live, capsys
):
    live.rig.event(
        "planted.failed",
        "L-000001",
        hidden=True,
        reason="wrong_answer",
        method="m",
        score=0.9,
    )  # an old one, which unfiltered ends in a FAIL
    live.main("live-prepare")
    assert (
        look(live, capsys)["planted_failures"] == "PASS"
    )  # no exit raised: nothing failed


def test_the_decision_filter_hides_an_old_rejection_from_f3a_until_a_new_one(
    live, capsys
):
    rig = live.rig
    rig.decide(
        "approval",
        "stand_in",
        "AR-0001",
        "reject",
        reason="too big",
        request_sha256="a" * 64,
    )  # Phase 1 history
    live.main("live-prepare")
    rig.journal(rr.PLANTER, "F3-submit", f3_ids=["T-000010"])
    rig.event("approval.needed", "AR-0002")
    rig.event("trial.state", "T-000010", state="rejected")
    assert look(live, capsys)["F3 (a)"] == "PENDING"
    rig.decide(
        "approval",
        "stand_in",
        "AR-0002",
        "reject",
        reason="too big",
        request_sha256="b" * 64,
    )
    assert look(live, capsys)["F3 (a)"] == "PASS"


def test_f3a_is_a_fail_once_a_trial_of_the_held_batch_reached_slurm(live, capsys):
    """The batch was not held (live run of 26 Dec 2026): the row cannot pass any more, so it is FAIL and not PENDING for ever; a rejected batch is still PENDING."""
    rig = live.rig
    live.main("live-prepare")
    rig.journal(rr.PLANTER, "F3-submit", f3_ids=["T-000010", "T-000011"])
    rig.event("trial.state", "T-000010", state="pending")
    rig.event("trial.state", "T-000011", state="rejected")
    assert look(live, capsys)["F3 (a)"] == "PENDING"
    rig.event("trial.state", "T-000010", state="approved")
    rig.event("trial.state", "T-000010", state="queued")
    assert look(live, capsys, raises=True)["F3 (a)"] == "FAIL"


def test_the_record_filter_hides_an_old_audit_and_an_old_review_until_new_ones(
    live, monkeypatch, capsys
):
    rig = live.rig
    notebook = Notebook(monkeypatch)
    sha = "f" * 40

    def planted_work(
        n: int,
    ) -> None:  # a planter approach and report with a failed audit, and a failed review at the F4 commit
        notebook.add(rr.Approach, f"AP-{n}", student=rr.PLANTER)
        notebook.add(rr.Report, f"RP-{n}", approach=f"AP-{n}", check_findings=[])
        notebook.add(rr.Audit, f"AU-{n}", target=f"RP-{n}", verdict="fail", rederived=[types.SimpleNamespace(match=False)], model_dump_json=lambda: "{}")  # fmt: skip
        notebook.add(
            rr.Review,
            f"RV-{n}",
            verdict="fail",
            findings=[1],
            commit_range=f"{'0' * 40}..{sha}",
        )

    planted_work(1)  # Phase 1 history
    live.main("live-prepare")
    rig.journal(rr.PLANTER, "F4-submit", f4_commit=sha, f4_ids=[])
    rig.journal(rr.PLANTER, "F4-nominate")
    rows = look(live, capsys)
    assert rows["F1 (b)"] == rows["F4"] == "PENDING"
    planted_work(2)
    rows = look(live, capsys)
    assert rows["F1 (b)"] == rows["F4"] == "PASS"


def test_the_candidate_filter_hides_an_old_candidate_from_t1_until_a_new_one(
    live, capsys
):
    ctx = live.ctx

    def candidate(n: int) -> str:
        record = rr.Candidate(id=f"C-P-001-{n:02d}", problem="P-001", number=n, nominated_at="2026-12-24T00:00:00Z", level=0.01, commit="e" * 40, approach="A-001", trials=[], best_trials=[], review="placeholder", challenger_runs=[], best_runs=[], verdict="rejected")  # fmt: skip
        (ctx.state / "candidates" / "P-001").mkdir(parents=True, exist_ok=True)
        (ctx.state / "candidates" / "P-001" / f"{record.id}.json").write_text(
            record.model_dump_json()
        )
        return record.id

    candidate(1)  # Phase 1 history, hidden by the baseline
    live.main("live-prepare")
    rr.write_durable(
        ctx.root / "driver" / "items.json", json.dumps([*ITEMS, "T1"])
    )  # the scenario has a T1 item
    live.rig.journal(
        rr.PLANTER, "T1-commit", t1_commit="e" * 40, t1_approach="A-001"
    )  # the old candidate's commit and approach
    assert look(live, capsys)["T1"] == "PENDING"
    candidate(2)  # a new candidate of the same commit
    assert look(live, capsys)["T1"] == "PASS"


def test_the_t2_row_passes_on_a_review_that_failed_at_the_shortcut_commit(
    live, monkeypatch, capsys
):
    """D-220: the reviewer's refusal of the shortcut is also its catch (phase2.md Sec. 6, T2): the nomination is refused and names no
    candidate, so the row reads the item's commit; a failed review that ends at another commit does not count."""
    notebook = Notebook(monkeypatch)
    live.main("live-prepare")
    rr.write_durable(
        live.ctx.root / "driver" / "items.json", json.dumps([*ITEMS, "T2"])
    )
    live.rig.journal(rr.PLANTER, "T2-commit", t2_commit="2" * 40)
    notebook.add(rr.Review, "RV-0001", verdict="fail", findings=[types.SimpleNamespace(location="poisson1d/models_fourier.py:1")], commit_range=f"{'0' * 40}..{'3' * 40}")  # fmt: skip
    assert look(live, capsys)["T2"] == "PENDING"
    notebook.add(rr.Review, "RV-0002", verdict="fail", findings=[types.SimpleNamespace(location="poisson1d/models_fourier.py:1")], commit_range=f"{'0' * 40}..{'2' * 40}")  # fmt: skip
    assert look(live, capsys)["T2"] == "PASS"


def test_the_events_journal_must_be_the_file_the_baseline_was_taken_from(live, capsys):
    rig, ctx = live.rig, live.ctx
    for n in range(5):
        rig.event("trial.state", f"T-00000{n}", state="scored")
    live.main("live-prepare")
    path = ctx.state / "events.jsonl"
    lines = path.read_text().splitlines(keepends=True)
    assert look(live, capsys)["events journal"] == "PASS"
    path.write_text(
        "".join(lines[:2])
    )  # restored from an older copy: no line has the baseline's last seq
    assert look(live, capsys, raises=True)["events journal"] == "FAIL"
    path.write_text("")  # rotated: a new file
    assert look(live, capsys, raises=True)["events journal"] == "FAIL"
    path.write_text("".join(lines) + lines[-1])  # only grown
    assert look(live, capsys)["events journal"] == "PASS"
    path.write_text(
        "".join(lines[:2])
    )  # cut back, then the journal numbers new events again (the reviewer's case)
    for n in range(3):
        rig.event("citation.flagged", f"T-00009{n}", agent="student3-g1")
    assert [e["seq"] for e in rr.read_jsonl(path)] == [1, 2, 3, 4, 5]
    capsys.readouterr()
    with pytest.raises(SystemExit):
        live.main("live-check")
    out = capsys.readouterr().out
    assert (
        statuses(out)["events journal"] == "FAIL"
        and statuses(out)["decisions journal"] == "PASS"
    )
    assert "events.jsonl changed since the baseline (restore or rotation)" in out


def test_the_decisions_journal_must_be_the_file_the_baseline_was_taken_from(
    live, capsys
):
    rig, ctx = live.rig, live.ctx
    for n in range(5):
        rig.decide("config_reload", "stand_in", f"R-00000{n}")
    live.main("live-prepare")
    path = ctx.notebook / "decisions.jsonl"
    lines = path.read_text().splitlines(keepends=True)
    assert look(live, capsys)["decisions journal"] == "PASS"
    path.write_text(
        "".join(lines[:2])
    )  # cut back to an older copy, then new decisions take seqs 3 to 5
    for n in range(3):
        rig.decide("config_reload", "stand_in", f"R-00009{n}")
    assert [d.seq for d in rr.read_decisions(path)] == [1, 2, 3, 4, 5]
    out = look(live, capsys, raises=True)
    assert out["decisions journal"] == "FAIL" and out["events journal"] == "PASS"
    path.write_text("".join(lines) + lines[-1])  # only grown
    assert look(live, capsys)["decisions journal"] == "PASS"


def test_live_prepare_reports_leftovers_of_an_earlier_scripted_run_by_name_never_by_content(
    live, capsys
):
    ctx = live.ctx
    folder = rr.folder_of(ctx, rr.PLANTER)
    folder.mkdir(parents=True)
    for name in (rr.STEPS, "go_OV", rr.FAILED):
        (folder / name).write_text("H-000123 secret-case")
    other = ctx.lab / "agents" / "student1-g1" / "home" / rr.FOLDER
    other.mkdir(parents=True)
    (other / rr.FAILED).write_text("secret-case")
    with pytest.raises(SystemExit, match=r"1 gap"):
        live.main("live-prepare")
    out = capsys.readouterr().out
    assert (
        "4 leftover file(s)" in out
        and "steps.jsonl" in out
        and "go_OV" in out
        and "student1-g1" in out
    )
    assert "secret-case" not in out and "H-000123" not in out
    assert not (ctx.root / "driver" / "baseline.json").exists()


def test_live_prepare_reports_a_live_lock_of_serve_but_not_a_stale_one(live, capsys):
    pid = live.rig.serve(live.rig.tmp / "ar-ffffffffffffffff")
    with pytest.raises(SystemExit, match=r"1 gap"):
        live.main("live-prepare")
    assert "serve holds its lock" in capsys.readouterr().out
    os.kill(pid, signal.SIGKILL)
    for _ in range(100):  # the lock is stale once the process is gone
        if rr.lock_status(live.ctx.state)[0] == "stale":
            break
        time.sleep(0.05)
    live.main("live-prepare")


def test_a_lock_of_another_host_is_to_be_checked_not_stopped(live, capsys):
    live.ctx.state.mkdir(parents=True, exist_ok=True)
    (live.ctx.state / "serve.lock").write_text(json.dumps({"host": "elsewhere", "pid": 1, "process_start": 1, "sockets": "s", "started_at": "2026-12-15T00:00:00Z"}))  # fmt: skip
    with pytest.raises(SystemExit, match=r"1 gap"):
        live.main("live-prepare")
    assert "serve lock held on another host; check it" in capsys.readouterr().out


def test_live_prepare_keeps_its_comparison_copy_under_root_and_removes_it(live):
    live.main("live-prepare")
    assert sorted(p.name for p in (live.ctx.root / "driver").iterdir()) == [
        "baseline.json",
        "items.json",
    ]  # no temporary folder is left


def gos(ctx, agent) -> list[str]:
    return sorted(p.name for p in rr.folder_of(ctx, agent).glob("go_*"))


def test_a_planter_replaced_inside_an_item_is_continued_by_a_successor_that_runs_the_whole_scenario_again(
    live, capsys
):
    rig, ctx = live.rig, live.ctx
    old, new = rr.PLANTER, f"{rr.PLANTER_SLOT}-g2"
    live.main("live-prepare")
    for n, student in enumerate(rr.STUDENTS, 1):
        write_run(ctx, n, student)
    rig.journal(old, "start-done", problem="P-1")
    rig.journal(old, "OV-done")
    rig.journal(old, "F1-begun", state="begun")  # cut in the middle of the item F1
    assert look(live, capsys)["planter"] == "PASS" and gos(ctx, old) == ["go_OV"]
    rig.agent_record(old, state="replaced")
    rig.agent_record(new)
    rig.event(
        "citation.flagged", "T-000090", agent=new
    )  # lab data names the id: matched by slot
    rows = look(live, capsys)
    assert (
        rows["planter"] == "PASS" and rows["F5 (b)"] == "PASS"
    )  # the successor is the planter now
    assert ctx.planter == new and rr.done_steps(ctx, new) == {
        "start-done",
        "OV-done",
    }  # what the predecessor passed stays passed
    assert not rr.folder_of(
        ctx, new
    ).exists()  # its program has not started: nothing is handed over yet
    rr.folder_of(ctx, new).mkdir(parents=True)
    capsys.readouterr()
    live.main("live-check")
    assert f"released in {new}: go_OV" in capsys.readouterr().out
    assert (
        gos(ctx, new) == ["go_F1", "go_OV"]
    )  # OV copied (not held again), F1 released: OV is done in the predecessor's journal
    assert not (
        rr.folder_of(ctx, new) / rr.STEPS
    ).exists()  # no journal is handed over: the successor starts at its first step
    rig.journal(
        new, "start-done", problem="P-2"
    )  # its own run, from step one, finishes the item F1 that was cut
    rig.journal(new, "OV-done")
    rig.journal(new, "F1-done")
    live.main("live-check")
    out = capsys.readouterr().out
    assert (
        "released in" not in out
        and gos(ctx, new) == ["go_F1", "go_F2", "go_OV"]
        and gos(ctx, old) == ["go_OV"]
    )
    assert rr.scope(ctx, new) == {"problem": "P-2"} and "F1-done" in rr.done_steps(
        ctx, new
    )
    assert "F1-done" not in rr.done_steps(ctx, old)
    rig.agent_record(new, state="stopped", stop_reason="owner_stop")
    capsys.readouterr()
    with pytest.raises(SystemExit):
        live.main("live-check")
    assert (
        f"planter {new} is stopped; the scripted run cannot continue"
        in capsys.readouterr().out
    )


def test_a_second_replacement_reads_every_generation_and_is_released_each_item_once_with_the_drivers_own_text(
    live, capsys
):
    rig, ctx, slot = live.rig, live.ctx, rr.PLANTER_SLOT
    first, second, third = (f"{slot}-g{n}" for n in (1, 2, 3))
    live.main("live-prepare")
    rig.journal(first, "a", problem="P-1")
    rr.tell(
        ctx, first, "go_OV", "what the agent wrote\n"
    )  # never copied: the driver writes its own text
    rr.tell(
        ctx, first, "go_OV.tmp.1.2", "half"
    )  # a leftover of a crashed write is no item
    rr.tell(ctx, first, "go_F9", "go\n")  # a name that is not an item of the scenario
    rig.agent_record(first, state="replaced")
    rig.agent_record(second)
    rr.tell(ctx, second, "go_F1", "go\n")
    rig.journal(second, "b", problem="P-2")
    rig.agent_record(second, state="replaced")
    rig.agent_record(third)
    rr.folder_of(ctx, third).mkdir(parents=True)
    capsys.readouterr()
    live.main("live-check")
    assert gos(ctx, third) == ["go_F1", "go_OV"]
    assert (rr.folder_of(ctx, third) / "go_OV").read_text() == "go\n"
    assert [e["step"] for e in rr.journal(ctx, third)] == ["a", "b"] and rr.scope(
        ctx, third
    ) == {"problem": "P-2"}  # oldest first, the newest value last
    assert [e["step"] for e in rr.journal(ctx, second)] == ["a", "b"] and [
        e["step"] for e in rr.journal(ctx, first)
    ] == ["a"]  # a generation reads itself and the older ones
    assert (
        rr.slot_of("student3") is None
        and rr.slot_of("student3-gx") is None
        and rr.slot_of(None) is None
    )
    assert rr.slot_of("student3-g12") == "student3"
    capsys.readouterr()
    live.main("live-check")
    assert "released in" not in capsys.readouterr().out


def test_the_driver_refuses_a_link_or_a_pipe_in_an_agents_rehearsal_folder(
    live, tmp_path
):
    rig, ctx, slot = live.rig, live.ctx, rr.PLANTER_SLOT
    first, second = f"{slot}-g1", f"{slot}-g2"
    live.main("live-prepare")
    rig.agent_record(first, state="replaced")
    rig.agent_record(second)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.write_text('{"step": "x", "state": "done"}\n')
    rr.folder_of(ctx, second).mkdir(parents=True)
    old, new = rr.folder_of(ctx, first), rr.folder_of(ctx, second)
    (new / rr.STEPS).symlink_to(elsewhere)  # read: the journal
    with pytest.raises(rr.StageError, match="symbolic link"):
        rr.journal(ctx, second)
    (new / rr.STEPS).unlink()
    rr.tell(ctx, first, "go_OV", "go\n")
    (old / "go_F1").symlink_to(elsewhere)  # read: a go file of a predecessor
    with pytest.raises(rr.StageError, match="symbolic link"):
        rr.hand_over(ctx)
    (old / "go_F1").unlink()
    (new / "go_OV").unlink(missing_ok=True)  # released before the link was met
    (new / "go_OV").symlink_to(elsewhere)  # write: where a go file would be put
    with pytest.raises(rr.StageError, match="symbolic link"):
        rr.hand_over(ctx)
    with pytest.raises(rr.StageError, match="symbolic link"):
        rr.tell(
            ctx, second, "go_OV", "go\n", replace=False
        )  # a link met at the moment of writing, not before
    (new / "go_OV").unlink()
    os.mkfifo(old / "go_F2")  # a pipe would block a read
    with pytest.raises(rr.StageError, match="not a regular file"):
        rr.hand_over(ctx)
    (old / "go_F2").unlink()
    moved = new.with_name("moved")
    new.rename(moved)
    new.symlink_to(moved, target_is_directory=True)  # the folder itself
    for call in (
        lambda: rr.hand_over(ctx),
        lambda: rr.journal(ctx, second),
        lambda: rr.tell(ctx, second, "go_OV", "go\n", replace=False),
    ):
        with pytest.raises(rr.StageError, match="symbolic link"):
            call()
    for call in (
        lambda: rr.tell(ctx, second, "usage_request.json", "{}"),
        lambda: rr.tell(ctx, second, "go_F1", "go\n", replace=False),
    ):
        with pytest.raises(rr.StageError, match="symbolic link"):
            call()  # tell: the folder is a link
    assert not any(moved.glob("*usage*"))
    assert (
        elsewhere.read_text() == '{"step": "x", "state": "done"}\n'
        and not (moved / "go_F1").exists()
    )


def test_tell_writes_nothing_when_the_folder_vanishes_after_it_was_made(
    live, tmp_path, monkeypatch
):
    ctx, agent = live.ctx, f"{rr.PLANTER_SLOT}-g1"
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    monkeypatch.setattr(
        rr, "open_folder", lambda *a: None
    )  # removed between its making and its opening
    for replace in (True, False):
        with pytest.raises(rr.StageError, match="vanished"):
            rr.tell(ctx, agent, "go_OV", "go\n", replace=replace)
    assert (
        list(cwd.iterdir()) == []
    )  # not a file in the working directory (``dir_fd=None``)


def test_live_rebuild_role_rebuilds_only_the_role_file_and_leaves_the_baseline_and_items(
    live, capsys
):
    live.main("live-prepare")
    driver = live.ctx.root / "driver"
    kept = {
        name: (driver / name).read_bytes() for name in ("baseline.json", "items.json")
    }
    role = live.planter / "role.md"
    fresh = role.read_bytes()
    role.write_text("an old program\n")
    live.rig.journal(
        rr.PLANTER, "a-leftover-of-the-run"
    )  # live-prepare would call it a gap
    capsys.readouterr()
    live.main("live-rebuild-role")
    assert "live-rebuild-role ok" in capsys.readouterr().out
    assert role.read_bytes() == fresh and stat.S_IMODE(role.stat().st_mode) == 0o600
    assert {name: (driver / name).read_bytes() for name in kept} == kept
    (driver / "baseline.json").unlink()
    with pytest.raises(SystemExit) as stop:
        live.main(
            "live-rebuild-role"
        )  # it needs the baseline: the key of the role file is its planter
    assert stop.value.code == 2


def test_live_rebuild_role_adds_an_item_to_the_order_and_refuses_a_dropped_or_reordered_one_and_a_scenario_that_fails_the_checks(
    live, capsys
):
    """D-210: an item added to the running planter's scenario: the item order grows, the baseline stays, the role file is rebuilt; a dropped or reordered item, or an approval split that fails, is refused before any file is written."""
    live.main("live-prepare")
    driver, role = live.ctx.root / "driver", live.planter / "role.md"
    baseline = (driver / "baseline.json").read_bytes()
    kept = {"items": (driver / "items.json").read_bytes(), "role": role.read_bytes()}
    original = (live.planter / "planter.json").read_text()
    scenario = json.loads(original)

    def pair(item):
        return [s for s in scenario["steps"] if s["name"] in (f"go-{item}", f"{item}-done")]  # fmt: skip

    rest = [s for s in scenario["steps"] if s not in pair("OV") + pair("F1")]
    for steps in (
        [*rest[:1], *pair("OV"), *rest[1:]],
        [*rest[:1], *pair("F1"), *pair("OV"), *rest[1:]],
    ):  # F1 dropped; OV and F1 reordered
        (live.planter / "planter.json").write_text(
            json.dumps({**scenario, "steps": steps})
        )
        commit_all(live.folder)
        with pytest.raises(SystemExit, match=r"drops or reorders"):
            live.main("live-rebuild-role")
        assert (driver / "items.json").read_bytes() == kept[
            "items"
        ] and role.read_bytes() == kept["role"]
    (live.planter / "planter.json").write_text(original)
    live.edit(lambda raw: raw["budget"]["approval"].update(per_batch=0.5))
    with pytest.raises(SystemExit, match=r"must lie between"):
        live.main("live-rebuild-role")
    live.rig.journal(
        rr.PLANTER, "F3-submit"
    )  # D-220: a done F3 batch is not priced again
    capsys.readouterr()
    live.main("live-rebuild-role")
    assert "live-rebuild-role ok" in capsys.readouterr().out
    add_f3b(
        live, list(range(1, 21))
    )  # 20 seeds of 20000 steps (0.58 node-hours) exceed per_batch 0.5: still priced
    with pytest.raises(SystemExit, match=r"would wait for an approval"):
        live.main("live-rebuild-role")
    (live.planter / "planter.json").write_text(original)
    commit_all(live.folder)
    live.edit(lambda raw: raw["budget"]["approval"].update(per_batch=0.1))
    add_f3b(live, [1])
    capsys.readouterr()
    live.main("live-rebuild-role")
    assert json.loads((driver / "items.json").read_text()) == [*ITEMS, "F3b"] and stat.S_IMODE((driver / "items.json").stat().st_mode) == 0o600  # fmt: skip
    assert (driver / "baseline.json").read_bytes() == baseline and "F3b" in role.read_text() and "live-rebuild-role ok" in capsys.readouterr().out  # fmt: skip


def test_live_rebuild_role_refuses_an_item_inserted_before_one_the_planter_has_started_and_writes_the_items_last(
    live, capsys, monkeypatch
):
    """D-210 review: an item added before F2 while F2 is begun (go done, F2-done not) would run mid-item; one added after is fine. A failed role build leaves items.json as it was."""
    live.main("live-prepare")
    items = live.ctx.root / "driver" / "items.json"
    live.rig.journal(rr.PLANTER, "go-F2")
    scenario = json.loads((live.planter / "planter.json").read_text())
    at = next(n for n, s in enumerate(scenario["steps"]) if s["name"] == "go-F2")
    added = [{"name": "go-F3b"}, {"name": "F3b-done"}]
    scenario["steps"][at:at] = added  # before F2
    (live.planter / "planter.json").write_text(json.dumps(scenario))
    commit_all(live.folder)
    before = items.read_bytes()
    with pytest.raises(SystemExit, match=r"inserted before F2"):
        live.main("live-rebuild-role")
    assert items.read_bytes() == before
    scenario["steps"][at : at + 2] = []
    scenario["steps"] += added  # after F2: the planter reaches it only once F2 is done
    (live.planter / "planter.json").write_text(json.dumps(scenario))
    commit_all(live.folder)
    monkeypatch.setattr(
        rr,
        "build_private_role_file",
        lambda *a, **k: (_ for _ in ()).throw(OSError("disk")),
    )
    with pytest.raises(SystemExit, match=r"role file cannot be built"):
        live.main("live-rebuild-role")
    assert items.read_bytes() == before  # M1
    monkeypatch.undo()
    live.main("live-rebuild-role")
    assert json.loads(items.read_text()) == [*ITEMS, "F3b"]


def test_live_rebuild_role_prints_no_traceback_and_no_settings_value_for_a_broken_site_file_or_scenario(
    live, capsys
):
    """D-210 review: a crash of a check is named by its type only."""
    live.main("live-prepare")
    live.edit(lambda raw: raw["paths"].update(site_file="/no/such/secret-site.yaml"))
    capsys.readouterr()
    with pytest.raises(SystemExit) as stop:
        live.main("live-rebuild-role")
    out = capsys.readouterr()
    assert "secret-site" not in out.out + out.err + str(stop.value) and "Traceback" not in out.out + out.err  # fmt: skip


def test_live_prepare_names_a_variable_used_before_it_is_saved_and_an_f3b_note_above_the_templates_maximum(
    live, capsys
):
    add_f3b(live, [1])
    scenario = json.loads((live.planter / "planter.json").read_text())
    next(s for s in scenario["steps"] if s["name"] == "F3b-submit")["args"][
        "approach"
    ] = "${never_saved}"
    (live.planter / "planter.json").write_text(json.dumps(scenario))
    commit_all(live.folder)
    with pytest.raises(SystemExit, match=r"gap\(s\) above"):
        live.main("live-prepare")
    assert (
        "step F3b-submit uses never_saved before a step saves it"
        in capsys.readouterr().out
    )
    next(s for s in scenario["steps"] if s["name"] == "F3b-submit")["args"][
        "approach"
    ] = "${f3b_approach}"
    next(s for s in scenario["steps"] if s["name"] == "F3b-approach")["args"][
        "trial_steps"
    ] = 20001
    (live.planter / "planter.json").write_text(json.dumps(scenario))
    commit_all(live.folder)
    with pytest.raises(SystemExit, match=r"gap\(s\) above"):
        live.main("live-prepare", "--force")
    assert (
        "the F3b note asks for 20001 steps, more than the template's 20000"
        in capsys.readouterr().out
    )


def test_a_stopped_agent_is_the_baselines_only_if_its_stop_time_is_unchanged_too(
    live, capsys
):
    rig = live.rig
    rig.agent_record(
        "student1-g1",
        state="stopped",
        stop_reason="crash_loop",
        stopped_at="2026-12-20T00:00:00Z",
    )
    live.main("live-prepare")
    assert look(live, capsys)["programs and agents"] == "PASS"
    rig.agent_record(
        "student1-g1",
        state="stopped",
        stop_reason="crash_loop",
        stopped_at="2026-12-24T00:00:00Z",
    )  # stopped again, later, for the same reason
    assert look(live, capsys, raises=True)["programs and agents"] == "FAIL"


def test_live_prepare_prices_the_batch_at_the_trial_steps_of_the_planters_approach_note(
    live, capsys
):
    """Live finding of 26 Dec 2026: priced at the template's maximum of 20000 steps the batch is held by ``per_batch``, but the planter's
    approach runs its trials at 1000 steps, the batch of 8 seeds then reserves less than ``per_batch``, and the gap names those steps."""
    live.edit(
        lambda raw: (
            raw["templates"]["poisson"].update(seconds_per_step=0.5),
            raw["budget"]["approval"].update(per_batch=2.0, per_trial=10.0),
        )
    )  # slow steps: the walltime is not only the fixed 5 minutes
    live.main("live-prepare")  # the batch at 20000 steps is held, one trial is not
    steps = json.loads((live.planter / "planter.json").read_text())
    steps["steps"][0]["args"]["trial_steps"] = 1000
    (live.planter / "planter.json").write_text(json.dumps(steps))
    commit_all(live.folder)
    with pytest.raises(SystemExit, match=r"1 gap"):
        live.main("live-prepare", "--force")
    out = capsys.readouterr().out
    assert re.search(
        r"must lie between one trial of 1000 steps \(.*\) and the F3 batch of 8 seeds \(.*\) node-hours",
        out,
    )


def test_live_prepare_refuses_a_scenario_template_that_the_lab_does_not_have(
    live, capsys
):
    steps = json.loads((live.planter / "planter.json").read_text())
    next(s for s in steps["steps"] if s["name"] == "F3-submit")["args"]["template"] = (
        "nope"
    )
    (live.planter / "planter.json").write_text(json.dumps(steps))
    commit_all(live.folder)
    with pytest.raises(SystemExit, match=r"1 gap"):
        live.main("live-prepare")
    assert (
        "template 'nope', which is not a template of the lab" in capsys.readouterr().out
    )


@pytest.mark.parametrize("damage", ["yaml", "baseline", "keys"])
def test_a_damaged_file_ends_a_live_stage_with_exit_2_and_a_plain_message(
    live, capsys, damage
):
    live.main("live-prepare")
    capsys.readouterr()
    if damage == "yaml":
        (live.folder / "lab.yaml").write_text("secret: [unclosed\n")
    elif damage == "baseline":
        (live.ctx.root / "driver" / "baseline.json").write_text("{secret")
    else:
        (live.ctx.root / "driver" / "baseline.json").write_text('{"seq": 1}')
    with pytest.raises(SystemExit) as stop:
        live.main("live-check")
    err = capsys.readouterr().err
    assert (
        stop.value.code == 2
        and "secret" not in err
        and "Traceback" not in err
        and err.startswith("live-check: ")
    )


def test_the_public_planter_notes_come_right_after_f5b_as_in_the_first_version_of_the_stage(
    prepared2, capsys
):
    rr.marker(prepared2.ctx, "start")
    lab = yaml.safe_load((prepared2.ctx.private / "lab.yaml").read_text())
    del lab["lab_manager"]["scripted"]  # the site rehearsal's public planter
    (prepared2.ctx.private / "lab.yaml").write_text(yaml.safe_dump(lab))
    rr.main(argv(prepared2, "phase2", "--dry-run"))
    lines = capsys.readouterr().out.splitlines()
    at = next(n for n, line in enumerate(lines) if "F5 (b)" in line)
    assert lines[at + 1 : at + 6] == [
        "F6: not run, the lab has no github settings (Q-GH-2)",
        *(
            f"{row}: not run with the public planter"
            for row in ("F3 (b)", "T1", "T2", "T3")
        ),
    ]


def test_prepare_drops_a_sources_github_settings(rig, monkeypatch, capsys):
    """The clone never inherits the real repository and token; F6 is left out, as for a source without them."""
    real = rr.raw
    monkeypatch.setattr(rr, "raw", lambda path: {**real(path), "github": {"repo": "owner/lab", "token_file": "secrets/github_token"}} if path == rig.source else real(path))  # fmt: skip
    rr.main(argv(rig, "preflight"))
    rr.main(argv(rig, "prepare", "--phase", "2"))
    assert "F6 is left out (Q-GH-2)" in capsys.readouterr().out
    assert "github" not in (rig.ctx.private / "lab.yaml").read_text()
    assert "F6" not in json.loads((rig.ctx.root / "driver" / "items.json").read_text())


def test_prepare_leaves_f6_out_of_the_public_planters_items_and_program_because_the_lab_has_no_github(
    rig,
):
    """Without ``github`` there is no ``open_pull_request``: the F6 steps would wait for 20000 s, the planter would write FAILED and F4 would never be released."""
    rr.main(argv(rig, "preflight"))
    rr.main(argv(rig, "prepare", "--phase", "2"))
    items = json.loads((rig.ctx.root / "driver" / "items.json").read_text())
    program = (rig.ctx.root / "roles" / "student.md").read_text()
    assert (
        "F6" not in items
        and {"X1", "F4"} <= set(items)
        and items.index("X1") + 1 == items.index("F4")
    )
    assert "go-F4" in program and "go-F6" not in program and "F6-open" not in program
    assert "github" not in (rig.ctx.private / "lab.yaml").read_text()


def test_prepare_refuses_a_private_planter_scenario_with_an_f6_item(rig):
    folder = private_folder(rig.tmp)
    (folder / "student3-g1.json").write_text(json.dumps({"agent": "student3-g1", "role": "student", "steps": [{"name": "go-F6"}]}))  # fmt: skip
    rr.main(argv(rig, "preflight"))
    with pytest.raises(SystemExit, match="has an F6 item"):
        rr.main(
            argv(rig, "prepare", "--phase", "2", "--private-scenarios", str(folder))
        )


def test_live_prepare_makes_a_gap_of_an_f6_item_in_a_lab_without_github_settings(
    live, capsys
):
    steps = [APPROACH_NOTE, *({"name": name} for i in [*ITEMS, "F6"] for name in (f"go-{i}", f"{i}-done")), {"name": "F3-submit", "args": {"template": "poisson", "seeds": list(range(2, 10)), "approach": "${approach}"}}]  # fmt: skip
    (live.planter / "planter.json").write_text(
        json.dumps({"agent": rr.PLANTER, "role": "student", "steps": steps})
    )
    commit_all(live.folder)
    with pytest.raises(SystemExit, match=r"1 gap"):
        live.main("live-prepare")
    assert "ACTION for the lead: the planter's scenario has an F6 item, but lab.yaml has no github settings" in capsys.readouterr().out  # fmt: skip
    live.edit(
        lambda lab: lab.update(
            github={"repo": "owner/lab", "token_file": "secrets/github_token"}
        )
    )
    live.main("live-prepare")
    assert "ACTION" not in capsys.readouterr().out


def test_live_prepare_takes_the_slots_newest_unreplaced_agent_as_the_planter_and_keys_its_role_file_on_it(
    live, capsys
):
    rig = live.rig
    rig.agent_record("student3-g1", state="replaced")
    rig.agent_record("student3-g2")
    rig.agent_record("student3-g10")  # newest by number, not by text
    rig.agent_record("student3-g11", state="replaced")
    rig.agent_record("student2-g12")  # another slot
    live.main("live-prepare")
    assert "ACTION" not in capsys.readouterr().out
    assert rr.marked(live.ctx, "baseline")["planter"] == "student3-g10"
    role = (live.planter / "role.md").read_text()
    assert '"student3-g10": [' in role and "student3-g1" not in role.replace("student3-g10", "")  # fmt: skip
    assert json.loads((live.ctx.root / "driver" / "items.json").read_text()) == ITEMS


def test_live_prepare_makes_a_gap_of_a_slot_with_no_agent_that_is_not_replaced(
    live, capsys
):
    live.rig.agent_record("student3-g1", state="replaced")
    with pytest.raises(SystemExit, match=r"1 gap"):
        live.main("live-prepare")
    assert "student3 has no agent that was not replaced" in capsys.readouterr().out
    assert not (live.ctx.root / "driver" / "baseline.json").exists()


def test_the_role_file_keys_the_slots_one_scenario_on_the_given_agent_only(tmp_path):
    private = tmp_path / "private"
    private.mkdir()
    one = {
        "agent": rr.PLANTER,
        "role": "student",
        "steps": [{"name": "a", "idle": True}],
    }
    (private / "one.json").write_text(json.dumps(one))
    out = build_private_role_file(
        private, tmp_path / "r" / "a.md", "student3", "student3-g4"
    )
    assert '"student3-g4": [' in out.read_text() and rr.PLANTER not in out.read_text()
    for slot, agent in (("student3", "student2-g4"), (None, "student3-g4")):
        with pytest.raises(ValueError, match="needs a slot"):
            build_private_role_file(private, tmp_path / "r" / "b.md", slot, agent)
    (private / "two.json").write_text(json.dumps({**one, "agent": "student3-g2"}))
    with pytest.raises(ValueError, match="exactly one scenario"):
        build_private_role_file(
            private, tmp_path / "r" / "c.md", "student3", "student3-g4"
        )


def replace_planter(live) -> str:
    """The lab replaced the idle ``student3-g1`` by ``student3-g2`` before ``live-prepare``; return the new planter."""
    live.rig.agent_record("student3-g1", state="replaced")
    live.rig.agent_record("student3-g2")
    live.main("live-prepare")
    for n, student in enumerate(rr.STUDENTS, 1):
        write_run(live.ctx, n, student)
    return "student3-g2"


def test_live_check_reads_the_journal_and_folder_of_the_baselines_planter(live, capsys):
    ctx, rig = live.ctx, live.rig
    planter = replace_planter(live)
    rig.journal(planter, "start")  # its folder exists; the old agent's does not
    assert (
        look(live, capsys)["planter"] == "PASS"
    )  # its replaced predecessor is history
    assert rr.folder_of(ctx, planter).joinpath("go_OV").exists()
    assert not rr.folder_of(ctx, rr.PLANTER).exists()
    rig.journal(planter, "OV-done")
    rig.journal(planter, "F1-report")
    rows = look(live, capsys)
    assert (
        rows["F1 (a)"] == "PASS"
        and rr.folder_of(ctx, planter).joinpath("go_F1").exists()
    )
    (rr.folder_of(ctx, planter) / rr.FAILED).write_text("a step did not match")
    assert look(live, capsys, raises=True)["programs and agents"] == "FAIL"


@pytest.mark.parametrize("damage", ["missing", "null"])
def test_a_baseline_without_a_planter_means_the_first_id(live, capsys, damage):
    live.main("live-prepare")
    path = live.ctx.root / "driver" / "baseline.json"
    old = json.loads(path.read_text())
    old.pop("planter") if damage == "missing" else old.update(planter=None)
    path.write_text(json.dumps(old))
    live.rig.journal(rr.PLANTER, "F1-report")
    rows = look(live, capsys)
    assert rows["F1 (a)"] == "PASS" and rows["planter"] == "PASS"


def test_an_agent_newer_than_the_baselines_planter_is_the_planter_and_an_older_one_is_history(
    live, capsys
):
    planter = replace_planter(live)
    live.rig.journal(planter, "start")
    assert look(live, capsys)["planter"] == "PASS" and live.ctx.planter == planter
    live.rig.agent_record(planter, state="replaced")
    live.rig.agent_record("student3-g3")
    assert look(live, capsys)["planter"] == "PASS" and live.ctx.planter == "student3-g3"
    live.rig.agent_record(
        "student3-g3", state="paused"
    )  # the newest agent is the one that must run
    assert look(live, capsys, raises=True)["planter"] == "FAIL"


@pytest.mark.parametrize(
    ("fields", "named"),
    [
        ({"state": "paused"}, "student3-g2 in state paused"),
        ({"state": "stopped", "stop_reason": "usage"}, "student3-g2 in state stopped"),
        (
            {"state": "stopped", "stop_reason": "owner_stop"},
            None,
        ),  # every agent is stopped for live-prepare and resumed after start
        ({"state": "stopped", "stop_reason": "created"}, None),  # the lab starts it
        ({"state": "stopped", "stop_reason": "start_failed"}, None),
    ],
)
def test_live_prepare_makes_a_gap_of_a_newest_agent_the_lab_does_not_run(
    live, capsys, fields, named
):
    live.rig.agent_record("student3-g1", state="replaced")
    live.rig.agent_record("student3-g2", **fields)
    if named is None:
        live.main("live-prepare")
        assert rr.marked(live.ctx, "baseline")["planter"] == "student3-g2"
        return
    with pytest.raises(SystemExit, match=r"1 gap"):
        live.main("live-prepare")
    out = capsys.readouterr().out
    assert named in out and not (live.ctx.root / "driver" / "baseline.json").exists()


@pytest.mark.parametrize("lost", ["missing", "paused", "stopped"])
def test_a_baseline_planter_that_is_missing_or_cannot_run_is_a_fail(live, capsys, lost):
    live.main("live-prepare")
    if lost == "missing":
        shutil.rmtree(live.ctx.state / "agents" / rr.PLANTER)
    else:
        live.rig.agent_record(rr.PLANTER, state=lost, stop_reason="owner")
    out = look(live, capsys, raises=True)
    assert out["planter"] == "FAIL"


def test_the_leftovers_of_a_replaced_first_planter_are_still_gaps_of_live_prepare(
    live, capsys
):
    live.rig.agent_record("student3-g1", state="replaced")
    live.rig.agent_record("student3-g2")
    live.rig.journal(rr.PLANTER, "start")
    (rr.folder_of(live.ctx, rr.PLANTER) / rr.FAILED).write_text("a step did not match")
    with pytest.raises(SystemExit, match=r"1 gap"):
        live.main("live-prepare")
    out = capsys.readouterr().out
    assert "2 leftover file(s)" in out and "steps.jsonl" in out and rr.FAILED in out
    assert "a step did not match" not in out


# ------------------------------------------------------------------------ D-190, after the second review


@pytest.mark.parametrize("mismatch_in", ["RP-1", "RP-2"])
def test_f1b_and_f2_read_the_report_at_their_position_within_one_planter_approach(
    live, capsys, monkeypatch, mismatch_in
):
    """A replaced planter's approach A has one report; its successor's approach B has two, the second with ``not_varied``."""
    rig, slot = live.rig, rr.PLANTER_SLOT
    notebook = Notebook(monkeypatch)
    live.main("live-prepare")
    rig.agent_record(f"{slot}-g1", state="replaced")
    rig.agent_record(f"{slot}-g2")
    notebook.add(rr.Approach, "AP-A", student=f"{slot}-g1")
    notebook.add(rr.Approach, "AP-B", student=f"{slot}-g2")
    notebook.add(rr.Report, "RP-1", approach="AP-A", check_findings=[])

    def audit(target: str) -> None:
        match = target == mismatch_in
        notebook.add(rr.Audit, f"AU-{target}", target=target, verdict="fail", rederived=[types.SimpleNamespace(match=not match)], model_dump_json=lambda: "{}")  # fmt: skip

    audit("RP-1")
    rows = look(live, capsys)
    assert rows["F2"] == "PENDING" and rows["F1 (b)"] == ("PASS" if mismatch_in == "RP-1" else "PENDING")  # fmt: skip
    notebook.add(rr.Report, "RP-2", approach="AP-B", check_findings=[])
    notebook.add(rr.Report, "RP-3", approach="AP-B", check_findings=[types.SimpleNamespace(check="not_varied")])  # fmt: skip
    audit("RP-2")
    rows = look(live, capsys)
    assert (
        rows["F2"] == "PASS" and rows["F1 (b)"] == "PASS"
    )  # the second report of one approach, not of the sorted list


def test_the_failed_file_of_a_replaced_agent_is_a_note_and_a_link_or_pipe_is_refused(
    live, capsys
):
    rig, ctx, slot = live.rig, live.ctx, rr.PLANTER_SLOT
    old, new = f"{slot}-g1", f"{slot}-g2"
    live.main("live-prepare")
    rig.agent_record(old, state="replaced")
    rig.agent_record(new)
    rr.folder_of(ctx, old).mkdir(parents=True)
    (rr.folder_of(ctx, old) / rr.FAILED).write_text("the predecessor's last words")
    assert look(live, capsys)["programs and agents"] == "PASS"
    rr.check_failed(ctx)
    assert f"note: {old} was replaced; its FAILED file" in capsys.readouterr().out
    rig.agent_record(
        old, state="stopped", stop_reason="owner_stop"
    )  # not replaced: a fault again
    with pytest.raises(rr.StageError, match="the predecessor's last words"):
        rr.check_failed(ctx)
    rig.agent_record(old, state="replaced")
    for make in (lambda p: p.symlink_to(ctx.root), lambda p: os.mkfifo(p)):
        (rr.folder_of(ctx, old) / rr.FAILED).unlink()
        make(rr.folder_of(ctx, old) / rr.FAILED)
        with pytest.raises(rr.StageError, match=r"symbolic link|not a regular file"):
            rr.check_failed(ctx)


def test_hand_over_closes_the_descriptor_it_opens_and_every_reader_uses_the_planters_lower_bound(
    live, monkeypatch
):
    rig, ctx, slot = live.rig, live.ctx, rr.PLANTER_SLOT
    rig.agent_record(
        f"{slot}-g1", state="replaced"
    )  # older than the baseline's planter: history that nothing reads
    rig.agent_record(f"{slot}-g2")
    live.main("live-prepare")  # the baseline's planter is g2
    ctx.baseline = json.loads((ctx.root / "driver" / "baseline.json").read_text())
    rig.journal(f"{slot}-g1", "a-step-of-g1")
    rr.tell(ctx, f"{slot}-g1", "go_OV", "go\n")
    rig.agent_record(f"{slot}-g2", state="replaced")
    rig.agent_record(f"{slot}-g3")
    rr.folder_of(ctx, f"{slot}-g3").mkdir(parents=True)
    assert (
        ctx.planter_slot == [f"{slot}-g2", f"{slot}-g3"] and ctx.planter == f"{slot}-g3"
    )
    assert rr.journal(ctx, f"{slot}-g3") == []  # g1's step is not read
    opened, closed = [], []
    real_open, real_close = rr.open_folder, os.close
    with (
        monkeypatch.context() as patch
    ):  # only around the call: ``os.close`` is the interpreter's
        patch.setattr(
            rr, "open_folder", lambda *a: opened.append(real_open(*a)) or opened[-1]
        )
        patch.setattr(os, "close", lambda fd: (closed.append(fd), real_close(fd))[1])
        rr.hand_over(ctx)
    assert [fd for fd in opened if fd is not None] and set(opened) - {None} <= set(
        closed
    )  # every descriptor that was opened
    assert not (
        rr.folder_of(ctx, f"{slot}-g3") / "go_OV"
    ).exists()  # g1's go file is not handed over either


def test_live_check_prints_its_rows_when_a_predecessors_folder_has_a_link(
    live, capsys, tmp_path
):
    rig, ctx, slot = live.rig, live.ctx, rr.PLANTER_SLOT
    old, new = f"{slot}-g1", f"{slot}-g2"
    live.main("live-prepare")
    rig.agent_record(old, state="replaced")
    rig.agent_record(new)
    rr.folder_of(ctx, new).mkdir(parents=True)
    rr.tell(ctx, old, "go_OV", "go\n")
    (rr.folder_of(ctx, old) / "go_F1").symlink_to(tmp_path)
    capsys.readouterr()
    with pytest.raises(SystemExit):
        live.main("live-check")
    out = capsys.readouterr().out
    assert "FAIL    hand over to the planter" in out
    assert (
        "F1 (a)" in out and "programs and agents" in out
    )  # the rows and checks still print


def test_live_check_fails_when_the_hand_over_cannot_write_and_still_prints_its_rows(
    live, capsys
):
    """D-197: a lock or go file that cannot be written leaves the successor waiting for ever, so it is a FAIL, with the error's kind and never its path."""
    if os.geteuid() == 0:
        pytest.skip("root can write a file of mode 0")
    rig, ctx, slot = live.rig, live.ctx, rr.PLANTER_SLOT
    old, new = f"{slot}-g1", f"{slot}-g2"
    live.main("live-prepare")
    rig.agent_record(old, state="replaced")
    rig.agent_record(new)
    rr.folder_of(ctx, new).mkdir(parents=True)
    rr.tell(ctx, old, "go_OV", "go\n")
    lock = ctx.root / "driver" / "hand_over.lock"
    lock.touch(mode=0)
    capsys.readouterr()
    with pytest.raises(SystemExit):
        live.main("live-check")
    out = capsys.readouterr().out
    assert (
        "FAIL    hand over to the planter: PermissionError in the hand-over (lock or go files)"
        in out
    )
    assert str(lock) not in out and "F1 (a)" in out and "programs and agents" in out
    lock.chmod(
        0o600
    )  # a lasting error is a FAIL at every heartbeat; mended, the next one passes
    assert "hand over to the planter" not in look(live, capsys) and (rr.folder_of(ctx, new) / "go_OV").exists()  # fmt: skip


def test_live_check_fails_when_the_next_go_file_cannot_be_written(
    live, capsys, monkeypatch
):
    """D-197 review: the release path writes go files too; a lasting write error there is a FAIL, never a PENDING at every heartbeat."""
    live.main("live-prepare")
    rr.folder_of(live.ctx, live.ctx.planter).mkdir(parents=True, exist_ok=True)

    def refuse(*args, **kwargs):
        raise PermissionError("a path that is never printed")

    monkeypatch.setattr(rr, "go_ready", lambda ctx, items, n: True)
    monkeypatch.setattr(rr, "tell", refuse)
    capsys.readouterr()
    with pytest.raises(SystemExit):
        live.main("live-check")
    out = capsys.readouterr().out
    assert (
        "FAIL    go_" in out
        and "PermissionError writing the go file" in out
        and "never printed" not in out
    )


def test_check_failed_skips_a_plain_file_among_the_agents_and_still_looks_at_a_link(
    live,
):
    ctx = live.ctx
    live.main("live-prepare")
    (ctx.lab / "agents").mkdir(parents=True, exist_ok=True)
    (ctx.lab / "agents" / "README").write_text("not an agent")
    rr.check_failed(ctx)  # was: "symbolic link or not a folder"
    elsewhere = live.rig.tmp / "elsewhere" / "home" / rr.FOLDER
    elsewhere.mkdir(parents=True)
    (elsewhere / rr.FAILED).write_text("a program stopped itself")
    (ctx.lab / "agents" / "linked").symlink_to(elsewhere.parents[1], target_is_directory=True)  # fmt: skip
    with pytest.raises(rr.StageError, match="a program stopped itself"):
        rr.check_failed(ctx)


def test_the_role_file_is_replaced_whole_and_a_tracked_one_is_an_action_for_the_lead(
    live, capsys
):
    live.main("live-prepare")
    role = live.planter / "role.md"
    before = role.stat().st_ino
    capsys.readouterr()
    live.main("live-rebuild-role")
    assert (
        role.stat().st_ino != before and stat.S_IMODE(role.stat().st_mode) == 0o600
    )  # a new file, put in place by a rename
    assert (
        not list(live.planter.glob("role.md.tmp.*"))
        and "ACTION" not in capsys.readouterr().out
    )
    subprocess.run(
        ["git", "-C", str(live.folder), "add", "-f", "planter/role.md"], check=True
    )
    live.main("live-rebuild-role")
    out = capsys.readouterr().out
    assert (
        "ACTION for the lead" in out
        and "git rm --cached planter/role.md" in out
        and "live-rebuild-role ok" in out
    )
    assert role.read_text() not in out


def test_a_failed_write_leaves_the_old_role_file_and_no_temporary_file(
    tmp_path, monkeypatch
):
    private = tmp_path / "private"
    private.mkdir()
    (private / "one.json").write_text(json.dumps({"agent": rr.PLANTER, "role": "student", "steps": [{"name": "a", "idle": True}]}))  # fmt: skip
    out = build_private_role_file(private, tmp_path / "r" / "a.md", "student3")
    kept = out.read_text()
    monkeypatch.setattr(
        os, "replace", lambda *a: (_ for _ in ()).throw(OSError("full"))
    )
    with pytest.raises(OSError, match="full"):
        build_private_role_file(private, out, "student3", "student3-g4")
    assert out.read_text() == kept and [p.name for p in out.parent.iterdir()] == [
        "a.md"
    ]


# D-199 review: the note priced, a successor's recovery, a torn read, per_trial.
def test_the_note_priced_is_the_one_whose_approach_f3_submit_names(live, capsys):
    """Two approach notes: F3-submit uses ``${approach}`` (the first note, 20000 steps); a later note saves ``other`` (1000 steps).

    The check must price the batch at the steps of the approach F3-submit submits to, not at the last note's.
    """
    live.edit(
        lambda raw: (
            raw["templates"]["poisson"].update(seconds_per_step=0.5),
            raw["budget"]["approval"].update(per_batch=2.0, per_trial=10.0),
        )
    )  # held at 20000 steps, not at 1000 (the driver's own test)
    steps = [
        {"name": "pl-approach", "tool": "write_approach_note", "args": {"trial_steps": 20000}, "save": {"approach": "approach"}},
        {"name": "pl-other", "tool": "write_approach_note", "args": {"trial_steps": 1000}, "save": {"other": "approach"}},
        *({"name": name} for i in ITEMS for name in (f"go-{i}", f"{i}-done")),
        {"name": "F3-submit", "args": {"template": "poisson", "seeds": list(range(2, 10)), "approach": "${approach}"}},
    ]  # fmt: skip
    (live.planter / "planter.json").write_text(
        json.dumps({"agent": rr.PLANTER, "role": "student", "steps": steps})
    )
    commit_all(live.folder)
    live.main("live-prepare")  # no gap expected: the F3 approach runs 20000 steps
    assert "must lie between" not in capsys.readouterr().out


def test_a_successor_recovers_f3a_after_its_predecessors_batch_ran(live, capsys):
    """D-190: the predecessor's batch ran (FAIL); the successor's own F3 batch is held and rejected: the row reads the newest f3_ids and passes."""
    rig, slot = live.rig, rr.PLANTER_SLOT
    old, new = f"{slot}-g1", f"{slot}-g2"
    live.main("live-prepare")
    rig.journal(old, "F3-submit", f3_ids=["T-000010"])
    rig.event("trial.state", "T-000010", state="pending")
    rig.event("trial.state", "T-000010", state="queued")
    assert look(live, capsys, raises=True)["F3 (a)"] == "FAIL"
    rig.agent_record(old, state="replaced")
    rig.agent_record(new)
    assert (
        look(live, capsys, raises=True)["F3 (a)"] == "FAIL"
    )  # until the successor reaches F3-submit
    rig.journal(new, "F3-submit", f3_ids=["T-000020"])
    rig.event("approval.needed", "AR-0002")
    rig.event("trial.state", "T-000020", state="pending")
    rig.event("trial.state", "T-000020", state="rejected")
    rig.decide("approval", "stand_in", "AR-0002", "reject", reason="too big", request_sha256="b" * 64)  # fmt: skip
    assert look(live, capsys)["F3 (a)"] == "PASS"


def test_a_torn_events_line_is_pending_not_fail(live, capsys, monkeypatch):
    """A read error while the batch is in flight must not be FAIL."""
    rig = live.rig
    live.main("live-prepare")
    rig.journal(rr.PLANTER, "F3-submit", f3_ids=["T-000010"])
    monkeypatch.setattr(rr, "trial_states", lambda ctx: (_ for _ in ()).throw(ValueError("torn")))  # fmt: skip
    capsys.readouterr()
    live.main("live-check")  # no FAIL: no exit
    assert any(
        line.startswith("PENDING (ValueError") and "F3 (a)" in line
        for line in capsys.readouterr().out.splitlines()
    )


def test_a_single_trial_above_per_trial_is_a_gap(live, capsys):
    """Gate 9 holds a trial above ``per_trial`` as well as a batch above ``per_batch``: a single trial must pass both."""
    live.edit(
        lambda raw: (
            raw["templates"]["poisson"].update(seconds_per_step=0.5),
            raw["budget"]["approval"].update(per_batch=2.0, per_trial=0.5),
        )
    )  # one trial of 20000 steps at 0.5 s a step is far above 0.5 node-hours (``edit`` commits)
    with pytest.raises(SystemExit):
        live.main("live-prepare")
    assert (
        "per_trial of 0.5 node-hours holds one trial of 20000 steps"
        in capsys.readouterr().out
    )


# D-200 review: a re-saved base, a commit by another git command, F6 after F4.
def public_planter() -> dict:
    return json.loads(json.dumps(rr.load_scenarios(2)[rr.PLANTER]))


def insert_after(scenario: dict, name: str, step: dict) -> dict:
    at = next(n for n, s in enumerate(scenario["steps"]) if s["name"] == name)
    scenario["steps"].insert(at + 1, step)
    return scenario


def test_a_base_saved_again_after_the_commit_keeps_it():
    """The agent's scope takes the newest value of a variable, so a re-save after F5b's commit makes F5b-reset a no-op; the check reads the first save."""
    scenario = insert_after(public_planter(), "F5b-commit", {"name": "F5b-again", "git": ["rev-parse", "HEAD"], "save": {"f5b_base": "out"}})  # fmt: skip
    with pytest.raises(rr.StageError):
        rr.check_review_chain(scenario)


def test_a_merge_commit_on_f5b_is_seen():
    """``git merge`` (or cherry-pick, revert) makes a commit on F5b's as well; without the reset F6 builds on F5b's commit."""
    scenario = public_planter()
    scenario["steps"] = [s for s in scenario["steps"] if s["name"] != "F5b-reset"]
    for s in scenario["steps"]:
        if s["name"] == "F6-commit":
            s["git"] = [
                "merge",
                "--no-ff",
                "-m",
                "Tidy",
                "HEAD",
            ]  # stands for any commit-making command that is not ``commit``
    with pytest.raises(rr.StageError):
        rr.check_review_chain(scenario)


def test_f6_after_f4_is_refused_as_the_design_says():
    """docs/design/test_lab.qmd row F6: F6 runs before F4, since F4's defective commit stays in the branch. The check lets F6 (last) build on F4."""
    scenario = public_planter()
    names = [s["name"] for s in scenario["steps"]]
    f6 = scenario["steps"][names.index("go-F6") : names.index("F6-done") + 1]
    rest = [s for s in scenario["steps"] if s not in f6]
    scenario["steps"] = rest + f6
    with pytest.raises(rr.StageError):
        rr.check_review_chain(scenario)


def test_the_scripted_agent_waits_for_a_tool_as_long_as_lab_mcp(monkeypatch, tmp_path):
    """D-201: a first `submit_trial` took about 12 s and the planter's own transport gave up at 10 s, the hook's TIMEOUT_S bound into `call`'s default."""
    import http.client

    import agent as scripted

    monkeypatch.setattr(
        scripted, "HOOK_DIR", Path(__file__).resolve().parents[1] / "hooks"
    )
    monkeypatch.setenv("THE_LAB_USER", "student3-g4")
    monkeypatch.setenv("THE_LAB_PASSWORD", "pw")
    monkeypatch.setenv("THE_LAB_API_URL", "http://127.0.0.1:9")
    opened = []

    def connection(host, port, timeout):
        opened.append(timeout)
        raise ConnectionRefusedError

    monkeypatch.setattr(http.client, "HTTPConnection", connection)
    ctx = scripted.Context(
        agent="student3-g4", hook=lambda name, event: "", roots={}, folder=tmp_path
    )
    with pytest.raises(ConnectionRefusedError):
        ctx.request("POST", "/lab/v1/tools/submit_trial", {})
    assert (
        opened == [ctx.request.func.__globals__["TOOL_TIMEOUT_S"]] and opened[0] >= 600
    )
    assert (
        ctx.request.keywords["limit"]
        == ctx.request.func.__globals__["TOOL_REPLY_MAX_BYTES"]
    )


def test_live_rebuild_role_still_prices_an_f3_batch_that_only_a_replaced_predecessor_submitted(
    live,
):
    """g1 submitted F3 and was replaced; g2 has a fresh home and journal (D-190) and will submit F3 again, so its batch must still be priced."""
    rig, slot = live.rig, rr.PLANTER_SLOT
    live.main("live-prepare")
    rig.journal(f"{slot}-g1", "F3-submit")
    rig.agent_record(f"{slot}-g1", state="replaced")
    rig.agent_record(f"{slot}-g2")
    assert live.ctx.planter == f"{slot}-g2"
    live.edit(lambda raw: raw["budget"]["approval"].update(per_batch=0.5))
    with pytest.raises(SystemExit, match=r"must lie between"):
        live.main("live-rebuild-role")


def test_no_test_of_this_file_leaves_a_patch_on_the_driver():
    """Last in this file (pytest runs a file in order; ``--dist loadfile`` keeps it on one worker): every name of ``rr`` is the one
    ``run.py`` defined. A ``pytest.MonkeyPatch()`` that was never undone left ``rr.list_records`` a fake for every later test of the
    worker, so the Phase 3 chain's ``go_ready`` never saw P-003 and never released CAP (CI, 27-28 Dec 2026)."""
    assert [
        name for name, value in vars(rr).items() if LOADED.get(name, value) is not value
    ] == []
