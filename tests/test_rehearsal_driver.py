"""Tests of the dress rehearsal's driver (``tests/rehearsal/run.py``) with the fake podman-hpc, tmux and Slurm.

The source is a made-up private repository (never the test lab's). Nothing here starts a lab, a container or a job; the
lab's own commands (``start``, ``stop``, ``restore``, ``resume``) are replaced by a recorder, and a recorder wraps
``subprocess.run`` so that every external command can be counted.
"""

from __future__ import annotations

import importlib.util
import json
import os
import socket
import stat
import subprocess
import sys
import threading
from functools import partial
from pathlib import Path

import pytest
import yaml
from autoresearch.durable import JsonlLog
from autoresearch.lab_manager import process_start
from autoresearch.pings import emit
from autoresearch.records import append_decision, recover_notebook
from autoresearch.submission import Settings, SiteSettings

from helpers import GIT_IDENTITY, ROLES, SUBMISSION_LAB, SUBMISSION_SITE, fake_slurm

spec = importlib.util.spec_from_file_location(
    "rehearsal_run", Path(__file__).parent / "rehearsal" / "run.py"
)
rr = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = rr  # a dataclass looks its module up here
spec.loader.exec_module(rr)
REAL_LAB_CLI, REAL_CTX = rr.lab_cli, rr.Ctx

AGENT_IMAGE = "localhost/autoresearch-agent@sha256:" + "a" * 64
STUB_AGENT = (
    "def write_role_files(folder):\n"
    "    for name in ('postdoc.md', 'student.md', 'standin.md'):\n"
    "        (folder / name).write_text('stub')\n"
)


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
            program = self.bin / name
            program.write_text(f"#!{sys.executable}\n" + (Path(__file__).parent / "fakes" / f"{fake}.py").read_text())  # fmt: skip
            program.chmod(0o755)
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
        monkeypatch.setattr(rr, "MINUTE", 0.02)
        self.sites.mkdir(parents=True)
        site = {
            **SUBMISSION_SITE,
            "mail": {
                "sendmail": "/usr/sbin/sendmail",
                "owner": "OWNER-ADDRESS-TO-BE-SET",
            },
        }
        site["qos"] = {**site["qos"], "shared": {"name": "shared", "max_gpus": 2}}
        site["containers"] = {**site["containers"], "podman_scratch": str(self.podman), "agent_flags": ["--network=none"]}  # fmt: skip
        (self.sites / "perlmutter.yaml").write_text(yaml.safe_dump(site))
        self.source.mkdir(parents=True)
        (self.source / "lab.yaml").write_text(yaml.safe_dump({
            **SUBMISSION_LAB,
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
        (tmp_path / "agent.py").write_text(STUB_AGENT)
        self.ctx = rr.Ctx(sa / "rehearsal", self.source, worktree=self.worktree, agent_file=tmp_path / "agent.py")  # fmt: skip
        monkeypatch.setattr(
            rr,
            "Ctx",
            partial(REAL_CTX, worktree=self.worktree, agent_file=tmp_path / "agent.py"),
        )  # `main` builds its own
        self.calls: list[list[str]] = []
        real = self.real_run = subprocess.run

        def recorder(argv, **kwargs):
            self.calls.append([Path(argv[0]).name, *map(str, argv[1:])])
            return real(argv, **kwargs)

        monkeypatch.setattr(subprocess, "run", recorder)
        self.lab_commands: list[tuple[str, ...]] = []
        monkeypatch.setattr(rr, "lab_cli", lambda ctx, *args, **kw: self.lab_commands.append(args) or "")  # fmt: skip
        self.keep: list[subprocess.Popen] = []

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

    def finish(self) -> None:
        for child in self.keep:
            child.kill()
        self.real_run(["chmod", "-R", "u+w", str(self.tmp)], check=False)


@pytest.fixture
def rig(tmp_path, monkeypatch):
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
    assert settings["acceptance"]["seeds"] == rr.SEEDS_PER_ARM and all(t["max_steps"] == rr.TRIAL_STEPS for t in settings["templates"].values())  # fmt: skip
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


def test_prepare_reads_the_real_lab_and_never_writes_it(prepared):
    assert not os.access(
        prepared.source / "lab.yaml", os.W_OK
    )  # the rig made it read-only and prepare succeeded
    assert "rehearsal" not in (prepared.source / "lab.yaml").read_text()
    assert git(prepared.source, "status", "--porcelain") == ""


def test_prepare_with_the_probe_names_its_setting_or_refuses(rig):
    from autoresearch.control import UsageConfig

    rig.ctx.probe = True
    if "probe_command" in UsageConfig.model_fields:
        rr.prepare(rig.ctx)
        assert (rig.ctx.lab / "usage-reader" / "probe_limits.json").exists()
        assert rr.raw(rig.ctx.private)["usage"]["lab_reading"] == "probe_session"
    else:
        with pytest.raises(rr.StageError, match=r"usage\.probe_command"):
            rr.prepare(rig.ctx)
        assert not rig.ctx.root.exists()  # it refused before it wrote anything


def test_prepare_refuses_a_builder_it_cannot_use(rig):
    (rig.tmp / "agent.py").write_text("x = 1\n")
    with pytest.raises(rr.StageError, match="write_role_files"):
        rr.prepare(rig.ctx)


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


@pytest.mark.parametrize("stage", [s for s in rr.STAGES if s != "prepare"])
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
    rig, home = prepared, prepared.ctx.lab / "agents"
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
    (home / "student2-g1" / "home" / ".rehearsal").mkdir(parents=True)
    (home / "student2-g1" / "home" / ".rehearsal" / "progress.json").write_text("{}")
    with pytest.raises(rr.StageError, match="paused for usage"):
        rr.recover(rig.ctx)
    request = home / "student1-g1" / "home" / ".rehearsal" / "usage_request.json"
    assert json.loads(request.read_text())["five_hour"]["used_percentage"] == 95
    request.rename(request.with_suffix(".done"))  # the program acted
    with pytest.raises(rr.StageError, match="paused for usage"):
        rr.recover(rig.ctx)
    assert (
        rig.run_count("podman-hpc", "rm") == 1 and not request.exists()
    )  # no second kill, no second request
    assert rig.lab_commands == []  # the pause never began, so no `resume`


def test_case_3_with_the_probe_refuses_when_the_settings_model_has_no_such_key(
    prepared,
):
    from autoresearch.control import UsageConfig

    if "probe_command" in UsageConfig.model_fields:
        pytest.skip("T3 is merged: the setting exists")
    prepared.ctx.private.joinpath("lab.yaml").write_text(
        yaml.safe_dump(
            {**rr.raw(prepared.ctx.private), "usage": {"lab_reading": "probe_session"}}
        )
    )
    for agent in rr.CAST:
        prepared.agent_record(agent)
    rr.marker(prepared.ctx, "kill-container", died=0)
    prepared.event(
        "agent.died", "student2-g1", "student2-g1 died and was started again"
    )
    prepared.container("rehearsal--student2-g1")
    home = prepared.ctx.lab / "agents" / "student2-g1" / "home" / ".rehearsal"
    home.mkdir(parents=True)
    (home / "progress.json").write_text("{}")
    with pytest.raises(rr.StageError, match=r"usage\.probe_command"):
        rr.recover(prepared.ctx)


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
