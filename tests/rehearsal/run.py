"""The driver of the dress rehearsal (``docs/notes/plans/dress_rehearsal.md``, Sections 4 to 6; runbook in ``docs/design/test_lab.qmd``).

``python tests/rehearsal/run.py <stage> --root <scratch>/rehearsal --source <private repo of the test lab> [--probe] [--dry-run] [--phase 2 [--private-scenarios <folder>]]``

The rehearsal is a separate lab instance, ``rehearsal``, whose private repository is a clone of the test lab's, with
one commit of settings. Scripted programs (``tests/rehearsal/agent.py``) play the agents; this driver builds the
instance, starts it, does what the agents cannot (kills, damages, cancels) and checks the lab's records and events.
Stages run in this order, each after its predecessor in :data:`PREDECESSOR` (``cleanup`` at any time):
``preflight``, ``prepare``, ``start``, then Phase 1's ``flow``, ``recover``, ``site``, ``digest``, ``restore`` or, for an instance prepared
with ``--phase 2``, ``phase2`` (the rows of ``z_plan.md`` Section 3.2; F3 (b), with an ``F3b`` item, and T1 to T3 only with the private planter); ``cleanup``.

Rerunning is safe. A finished stage leaves ``<root>/driver/<stage>.json``; an action that is not harmless twice (a kill, a
damage, a job to cancel) first leaves ``<root>/driver/<action>.json``, and a rerun finds it and does not act again. A
stage whose preconditions are unmet stops with a message. ``--dry-run`` prints every external command the stage would
run, runs none, and skips the waits and checks.

A stage that fails after ``start`` (an error, Ctrl-C or SIGTERM) pauses the lab with ``pause --hold-queue``, writes
``<root>/driver/<stage>.failed.json`` and, with ``--alert-private``, posts one Slack message (:func:`abort`); a rerun of
that stage first calls ``resume``. ``start`` also launches a lease (:func:`lease`): a detached process that runs ``cleanup`` (the
lab is stopped, its files kept) at the time in ``<root>/driver/deadline.json``, :data:`LEASE_HOURS` after the newest stage began,
so that a lab nobody looks at cannot run on for hours (the 9-hour idle of 24 Dec 2026, D-160).

Two more stages serve the acceptance run on the LIVE test lab (``docs/design/test_lab.qmd``, "Before the acceptance run"):
``python tests/rehearsal/run.py live-prepare|live-check --root <scratch>/acceptance/test-lab --source <private>/test-lab``. They take
no other option, build nothing, clone nothing, start no lease, never pause the lab, post nothing, leave no stage marker and may be run any
number of times. ``--source`` is the live lab's own private repository (read; ``live-prepare`` writes only ``planter/role.md``) and ``--root``
holds ``driver/items.json`` and ``driver/baseline.json``. ``live-prepare`` (:func:`live_prepare`) builds the planter's role file, prints every gap of ``lab.yaml``
as an action for the lead and, with none, takes the baseline (:func:`take_baseline`: the lab's Phase 1 history, left out of every count of ``live-check``; run
it last, with ``serve`` stopped, and again only with ``--force``); ``live-check`` (:func:`live_check`) releases at most one planter item and prints each row of :func:`phase2_rows`
(the rows the ``phase2`` stage waits on) as PASS, PENDING or (a row that can no longer pass) FAIL, and each check of :func:`faults` as PASS or FAIL (exit 1). Nothing hidden is printed.
``live-rebuild-role`` (:func:`live_rebuild_role`, same options) rebuilds only the planter's role file with the current program, without moving the baseline (the operator steps are in its docstring and D-190).

Every external command goes through :func:`run`, which refuses anything not matched by :data:`ALLOWED`: destructive
commands name one exact id or name (``scancel <id>`` of a job whose name starts with :data:`JOBS`, ``podman-hpc rm`` and
``tmux kill-session`` of a name starting with ``rehearsal--``, ``kill`` of a pid found by its exact command line).
Paths on the command line must hold no spaces.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import fnmatch
import hashlib
import itertools
import json
import math
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import reduce
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import yaml
from autoresearch.agent import REHEARSAL_TOKEN, check_private, lab_name
from autoresearch.backup import backup_roots, list_backups
from autoresearch.console import DETAIL, PAGES
from autoresearch.control import AwayConfig, Reading, progress_times, read_pause
from autoresearch.durable import JsonlLog, read_jsonl
from autoresearch.git_fetch import lab_git
from autoresearch.lab_manager import (
    PUBLIC_REPO,
    LockHeld,
    build_pinger,
    check_config_repos,
    load_config,
    lock_status,
    ping_check,
)
from autoresearch.pings import HIDDEN_ID, SECRET_URL, PingConfig, addressed_to
from autoresearch.records import (
    Alert,
    Approach,
    ApprovalRequest,
    Audit,
    Candidate,
    Digest,
    IdeaCard,
    Intent,
    Investigation,
    Meeting,
    Memo,
    Problem,
    PullRequest,
    Report,
    Request,
    Review,
    glob_records,
    list_records,
    read_decisions,
    read_state_json,
)
from autoresearch.sealed import read_sealed
from autoresearch.sessions import (
    CHECKER_ROLES,
    LabManagerConfig,
    free_memory_gib,
    role_of,
)
from autoresearch.show import show, slack_payload
from autoresearch.submission import (
    SETTLED_FROM_2,
    CheckersConfig,
    DigestConfig,
    Settings,
    SiteSettings,
    Submission,
    read_planted_methods,
)
from autoresearch.trial import override_arg, podman_env, utc_now, write_durable
from build_roles import (
    APPROVAL_PER_BATCH,
    build_private_role_file,
    build_role_files,
    load_scenarios,
)
from pydantic import ValidationError

from agent import (  # tests/rehearsal is on the path: pyproject.toml, and a script's own folder
    FAILED,
    FOLDER,
    GO,
    SLOT,
    STEPS,
    USAGE_REQUEST,
)
from agent import Context as AgentContext
from agent import console as stand_in_page

INSTANCE = "rehearsal"
ORIGIN = "origin"  # phase 3: the folder of ``--root`` that holds the lab's own copy of the project's repository (``prepare``, :func:`land_on_main`)
REHEARSAL_PROBLEMS = {
    "DC": "P-002",
    "CAP": "P-003",
}  # phase 3: the ids the scripted postdoc's two ``write_problem_statement`` steps get (``phase3_postdoc.json``: P-001 is the test problem); the stage ``phase3`` uses them when no ``--problem`` is given
PER_BATCH = 2.0  # phase 3, node-hours: ``budget.approval.per_batch`` as ``prepare`` sets it and as the live lead keeps it; no step but AP's batch is held by it
AP_PER_BATCH = 0.2  # phase 3, node-hours: ``per_batch`` during the window of AP (the lead lowers it just before ``go_AP`` and restores :data:`PER_BATCH` after the stand-in decides the batch): above one trial (0.09), below AP's batch of 10 seeds
CAP_POOL = 0.4  # phase 3, node-hours: the rehearsal's P-cap pool and the planter's allocation on it (``phase3_postdoc.json``). A 2-seed variant of
# 2000 steps was charged ~0.01 at the site (rehearsal of 27 Dec 2026), so CAP's 12 variants pass ``refinement.budget_share`` (0.2) of it with
# room; 1 node-hour was never reached. AP runs on the planter's main problem. The live pool is printed by ``live-prepare`` (the noise quote).
BUG_FILE = "REHEARSAL_PLANTED_BUG.py"  # phase 3, AL: the file that :func:`land_on_main` adds to ``main`` (and removes) in the rehearsal
JOBS = f"thelab-{INSTANCE}--"  # Slurm names are thelab-<lab>--<server>-<label> (submission.write_lab_files)
CAST = ("postdoc", "student1-g1", "student2-g1", "standin")
BASELINE_KEYS = {
    "seq",
    "last",
    "decision_seq",
    "decision_last",
    "stopped",
    "runs",
    "records",
}  # what :func:`take_baseline` writes (and ``at``; ``live_prepare`` adds ``planter``, which a baseline may lack: :attr:`Ctx.planter`)
RECORD_KINDS = (
    Approach,
    Report,
    Audit,
    Review,
    Intent,
    Request,
    Investigation,
    Alert,
    Digest,
    Meeting,
    Memo,
    Problem,
)  # the notebook records that the rows of ``phase2_rows`` and ``phase3_rows`` read
STUDENTS = CAST[1:3]  # the two students whose first trials start the planter's items
PLANTER_SLOT = "student3"  # Phase 2's third student's slot, which may be scripted with a private scenario (D-147)
PLANTER = f"{PLANTER_SLOT}-g1"  # its first id: the rehearsal's planter and the key of the scenario files. A successor of the slot runs the slot's whole scenario again from its first step (``agent.scenario_of``, D-190), with a journal of its own, and :func:`hand_over` gives it its predecessors' go files; the current agent is :attr:`Ctx.planter`, and :func:`journal` reads every generation. The live lab's first is :attr:`Ctx.first_planter`
AGENT_COMMAND = [
    "/usr/bin/python3",
    "-I",
    "/opt/lab/role.md",
]  # plan Section 2.2: the scripted program is the role file
TRIAL_STEPS = 2000  # plan Section 4, "Notes on the choices"; the scenarios' ``trial_steps`` must match
SEEDS_PER_ARM = 2  # the same section: two hidden turns per arm fit the walltime
NOISE_STEPS = 200  # Phase 2: steps of a problem's noise and planted runs (``evaluation.noise_run``), well under TRIAL_STEPS
POLL_S = 5.0  # seconds between two looks at the lab's records
MINUTE = 60.0  # seconds in a minute of a wait (a test shortens it)
LEASE_HOURS = 3  # the lab is cleaned up this long after the newest stage began or a wait of it succeeded (``lease``; D-160)
LEASE_POLL_S = 60.0  # the lease looks at its deadline and at the lab this often
MAX_WAIT_MIN = {
    1: 20,
    2: 60,
    3: 150,
}  # by phase (3: the CAP item's variants wait for each batch to end, about 9 minutes each in the debug queue, up to 10 of them: CAP outlasted 60 minutes in the site rehearsal of 27 Dec 2026; below LEASE_HOURS): no wait is longer, in minutes (plan Section 6.4): rerun the stage to wait on. Phase 2: the early reviews run one after another, each with a review-test job of its own, and a debug job can queue about 18 minutes when the owner has other debug jobs (J6b, 24 Dec 2026)
MAX_JOBS = {
    1: 9,
    2: 24,
    3: 60,
}  # by phase (3: an estimate, not measured): Slurm jobs of the whole rehearsal at most; every wait stops past it. Phase 1: the 9 of plan Section 6.3. Phase 2: not derived from a job list; twice the 12 jobs of the one healthy run measured (23 Dec 2026: noise, planted, the agents' and the planter's trials, the reviewers' tests, one skeptic rerun), as room for reruns. The lab's own budget gate is the hard stop.
MAX_NODE_HOURS = {
    1: 1.0,
    2: 2.5,
    3: 6.0,
}  # by phase (3: an estimate, not measured: Phase 2's, the pools of the three problems of phase3.md Sec. 6.1 and the held batch): budget.project of the instance (gate 7 refuses a job past it). Phase 1: the plan's 9 x 0.108 (Section 6.3). Phase 2: the 1.5 to 2.5 node-hours that test_lab.qmd Section 9a estimates
PREDECESSOR = {  # the stage that must have finished before a stage runs; ``preflight`` and ``cleanup`` have none
    "prepare": "preflight", "start": "prepare", "flow": "start", "recover": "flow", "site": "recover", "digest": "site",
    "restore": "digest", "phase2": "start", "phase3": "start",
}  # fmt: skip
STAGE_PHASE = {
    "flow": 1,
    "recover": 1,
    "site": 1,
    "digest": 1,
    "restore": 1,
    "phase2": 2,
    "phase3": 3,
}  # stages of one phase only; the others run in all
ALLOWED = [  # the whole list of what the driver may run, as regular expressions over "<program> <arguments...>"
    r"git (-C \S+ )?(-c \S+ )*(status --porcelain|init -q -b main|add \S+|commit -q -m .+|clone -q --no-hardlinks (--branch main )?-- \S+ \S+)",
    r"squeue --me -h -o %i %j( %T)?",
    r"sacct -j [1-9][\d,]* -X -n -P -o [\w,]+",
    r"scancel [1-9]\d*",
    r"podman-hpc (images --digests --format \S+|ps -a --format \S+|rm --force --time 10 rehearsal--[\w.-]+)",
    r"tmux -S \S+ (list-sessions -F \S+|(kill-session|capture-pane -p -S -) -t =rehearsal--[\w.-]+|new-session -d -s rehearsal--s6 -- bash -c .+)",
    r"kill -(KILL|TERM) [1-9]\d*",
    r"busctl get-property org.freedesktop.login1 /org/freedesktop/login1 org.freedesktop.login1.Manager KillUserProcesses",
    r"\S+ -c import the_lab",
    r"\S+ -m autoresearch.lab_manager ((start|stop|resume|status) \S+|pause \S+ --hold-queue)",
    r"\S+ -m autoresearch.lab_manager restore \S+ \d{4}-\d\d-\d\d --only visible/messages.json",
]  # fmt: skip


class StageError(RuntimeError):
    """A stage cannot go on or an assertion failed; the message says what to do."""


class RowFailedError(StageError):
    """Raised by a row of :func:`phase2_rows` that cannot pass with the batches saved so far (a successor's new F3 batch can still clear it, D-190): :func:`expect` stops waiting and :func:`live_check` prints FAIL (any other error of a row is a wait for more records)."""


@dataclass
class Ctx:
    """What every stage needs; paths follow plan Section 2.2 (``root`` is ``<scratch>/rehearsal``)."""

    root: Path
    source: Path  # the test lab's private repository: cloned once, never written
    dry_run: bool = False
    probe: bool = False  # case 3 with the fake probe session (Q-REH-2 (b)) instead of the owner's ``resume``
    digest_minutes: int = 90
    backup_minutes: int = 120
    worktree: Path = PUBLIC_REPO  # the code that runs and the hooks that are mounted
    remove_root: bool = False  # cleanup also removes ``root``
    phase: int = 1  # ``lab.phase`` of the instance: from ``--phase`` for ``prepare``, read from the instance's ``lab.yaml`` by the other stages
    private_scenarios: Path | None = (
        None  # prepare, phase 2: a folder outside the repository with the scenarios of ``lab_manager.scripted`` slots
    )
    alert_private: Path | None = (
        None  # the test lab's private repository whose ``secrets/slack_webhook`` gets one message per failed stage (``abort``); None: never post
    )
    live: bool = False  # ``live-prepare`` and ``live-check``: ``source`` is the live lab's own private repository (read, never cloned), ``root`` only holds ``driver/``
    force: bool = False  # live-prepare: take a new baseline although ``driver/baseline.json`` exists
    problems: dict[str, str] = field(
        default_factory=dict
    )  # ``--problem CAP=P-005``: the problem the lead opened for an item that names one in its go file (:data:`PROBLEM_ITEMS`)
    baseline: dict | None = (
        None  # live-check: ``driver/baseline.json`` (:func:`take_baseline`): what the live lab held before the run; the helpers below leave it out. None: the rehearsal, whose lab is new
    )

    @property
    def first_planter(self) -> str:
        """The id of the scripted planter that ``live-prepare`` recorded in the baseline (a baseline without ``planter``, or with a null one, is :data:`PLANTER`), :data:`PLANTER` in the rehearsal."""
        return (self.baseline or {}).get("planter") or PLANTER

    @property
    def planter_slot(self) -> list[str]:
        """The ids of the agents of the planter's slot from :attr:`first_planter` on, oldest first (an older generation of the slot is history: the one lower bound of :attr:`planter`, :func:`journal` and :func:`hand_over`)."""
        first = self.first_planter
        return sorted(
            (
                a
                for a in agents(self)
                if slot_of(a) == slot_of(first) and generation(a) >= generation(first)
            ),
            key=generation,
        )

    @property
    def planter(self) -> str:
        """The id of the agent that runs the planter's scenario now: the newest of :attr:`planter_slot`, which a replacement of the planter moves to its successor (:func:`hand_over`); :attr:`first_planter` if the lab has no record of it."""
        return (self.planter_slot or [self.first_planter])[-1]

    @property
    def cast(self) -> tuple[str, ...]:
        """The agents that run in containers at the start (and the stand-in)."""
        return (*CAST, PLANTER) if self.phase >= 2 else CAST

    @property
    def private(self) -> Path:
        return self.source if self.live else self.root / "private" / INSTANCE

    @property
    def state(self) -> Path:
        return self.private / "state"

    @property
    def lab(self) -> Path:  # paths.scratch
        return (
            Path(raw(self.private)["paths"]["scratch"])
            if self.live
            else self.root / "lab"
        )

    @property
    def notebook(self) -> Path:
        return (
            Path(raw(self.private)["paths"]["notebook"])
            if self.live
            else self.root / "notebook"
        )

    @property
    def podman_env(self) -> dict[str, str]:
        """The cleaned environment of every podman call, from the site file's ``containers.podman_scratch``."""
        site = Path(raw(self.source)["paths"]["site_file"])
        site = (
            self.private.parent / "sites" / site.name
            if (self.private.parent / "sites" / site.name).exists()
            else site
        )
        return podman_env(
            Path(yaml.safe_load(site.read_text())["containers"]["podman_scratch"])
        )


def raw(private: Path) -> dict:
    """``lab.yaml`` of a private repository as a dict."""
    return yaml.safe_load((private / "lab.yaml").read_text())


def run(
    ctx: Ctx, argv: list[str], *, env: dict[str, str] | None = None, check: bool = True
) -> str:
    """Run one external command if :data:`ALLOWED` lists it (detached from the terminal); return its output. With ``--dry-run`` print it and return ``""``."""
    line = " ".join([Path(argv[0]).name, *argv[1:]])
    if not any(re.fullmatch(pattern, line, re.DOTALL) for pattern in ALLOWED):
        raise RuntimeError(f"refused: {line!r} is not a command the driver may run")
    print(("would run: " if ctx.dry_run else "run: ") + line[:300], flush=True)
    if ctx.dry_run:
        return ""
    try:
        done = subprocess.run([shutil.which(argv[0]) or argv[0], *argv[1:]], env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL, start_new_session=True, timeout=300, check=False)  # fmt: skip
    except subprocess.TimeoutExpired as error:
        raise StageError(f"`{line[:200]}` did not end within 300 s") from error
    if check and done.returncode:
        raise StageError(
            f"`{line[:200]}` failed ({done.returncode}): {(done.stderr or done.stdout)[-500:]}"
        )
    return done.stdout


def lab_cli(ctx: Ctx, command: str, *args: str, check: bool = True) -> str:
    """``autoresearch <command> <private>`` of this worktree's code (``PYTHONPATH``: plan R2; the tmux server of ``start`` keeps it)."""
    return run(ctx, [sys.executable, "-m", "autoresearch.lab_manager", command, str(ctx.private), *args], env={**os.environ, "PYTHONPATH": str(ctx.worktree)}, check=check)  # fmt: skip


def marker(ctx: Ctx, name: str, **info: object) -> bool:
    """Create ``<root>/driver/<name>.json`` holding the time and ``info``; return False if it already exists (the action was done)."""
    if ctx.dry_run:
        return True
    ctx.root.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder = ctx.root / "driver"
    folder.mkdir(mode=0o700, exist_ok=True)
    try:
        with (folder / f"{name}.json").open("x") as file:
            json.dump({"at": utc_now(), **info}, file)
    except FileExistsError:
        return False
    return True


def marked(ctx: Ctx, name: str) -> dict | None:
    """The content of marker ``name``, or None."""
    path = ctx.root / "driver" / f"{name}.json"
    return json.loads(path.read_text()) if path.exists() else None


def check_failed(ctx: Ctx) -> None:
    """Stop if the rehearsal went wrong in a way no wait can mend: a scripted agent's ``FAILED`` file (a program writes it and exits
    when a step does not match: ``agent.py``), an agent the lab stopped because its program kept dying or did not start (it
    died before it could write ``FAILED``), or more Slurm jobs than :data:`MAX_JOBS` of its phase (one ``trial.experiment`` per batch and attempt).

    A ``FAILED`` file of an agent whose state is ``replaced`` is only noted (a replaced planter's last words are history; its successor runs on).

    Raises
    ------
    StageError
        Naming the file and giving its content (a link or a pipe in its place: :func:`agent_file`), giving the lab's last ``agent.died`` text of each stopped agent, or
        counting the jobs.
    """
    records = agents(ctx)
    for who in (
        *sorted(
            e.name
            for e in (
                os.scandir(ctx.lab / "agents") if (ctx.lab / "agents").is_dir() else ()
            )
            if e.is_dir(follow_symlinks=False) or e.is_symlink()
        ),
        "standin",
    ):  # a plain file there is no agent (the type comes with the listing: no second call that a removal could race); a link at the agent's folder is followed,
        # and only a link at ``.rehearsal`` or at a file in it is refused (:func:`open_folder`, :func:`agent_file`)
        if (text := agent_file(ctx, who, FAILED)) is None:
            continue
        if (
            records.get(who, {}).get("state") == "replaced"
        ):  # a replacement ended that agent's run: its FAILED is history
            print(
                f"note: {who} was replaced; its FAILED file ({folder_of(ctx, who) / FAILED}) is not counted"
            )
            continue
        raise StageError(
            f"a scripted agent stopped itself ({folder_of(ctx, who) / FAILED}):\n{text[:1500]}"
        )
    old = (ctx.baseline or {}).get(
        "stopped", {}
    )  # live: an agent already stopped for the same reason when the run began is not this run's
    if stuck := [a for a, r in agents(ctx).items() if r["state"] == "stopped" and r["stop_reason"] in ("crash_loop", "start_failed") and old.get(a) != [r["stop_reason"], r.get("stopped_at")]]:  # fmt: skip
        last = {e["subject"]: e["summary"] for e in events(ctx, "agent.died")}
        raise StageError(f"the lab stopped {stuck} (crash_loop or start_failed); its last words: {[last.get(a) for a in stuck]}")  # fmt: skip
    if not ctx.live and len(made := {(e["subject"], e["data"].get("attempt")) for e in events(ctx, "trial.experiment")}) > MAX_JOBS[ctx.phase]:  # fmt: skip  # the live lab's own budget is its stop
        raise StageError(
            f"the lab has submitted {len(made)} Slurm jobs, more than the plan's {MAX_JOBS[ctx.phase]}: run `cleanup` now"
        )


def expect(
    ctx: Ctx,
    what: str,
    condition: Callable[[], object],
    minutes: float = 0,
    poll: float | None = None,
    *,
    stop_on_failed: bool = True,
) -> Any:
    """Wait up to ``minutes`` for ``condition()`` to be truthy and return it; stop at once, before looking at the condition, if a scripted agent wrote its ``FAILED`` file (``stop_on_failed``; the clean-up is the one wait that goes on).

    Raises
    ------
    StageError
        On timeout, or with the text of the first ``FAILED`` file; :class:`RowFailedError` at once if the condition says it can no longer be true.
    """
    if ctx.dry_run:
        print(f"would wait up to {minutes} min for: {what}")
        return None
    if minutes > MAX_WAIT_MIN[ctx.phase]:
        raise ValueError(
            f"no wait is longer than {MAX_WAIT_MIN[ctx.phase]} minutes at phase {ctx.phase}"
        )
    deadline, problem = time.monotonic() + minutes * MINUTE, None
    while True:
        if stop_on_failed:
            check_failed(ctx)
        try:
            if value := condition():
                print(f"ok: {what}", flush=True)
                if stop_on_failed:  # a wait that succeeded is progress: the lease's deadline moves on (not in the clean-up, which ends the lease)
                    extend_lease(ctx)
                return value
        except RowFailedError:
            raise
        except StageError as error:  # a command that fails now (a busy squeue) may work at the next look
            problem = error
        if time.monotonic() >= deadline:
            raise StageError(
                f"timed out after {minutes} min waiting for: {what}"
                + (f" (last error: {problem})" if problem else "")
            )
        time.sleep(poll or POLL_S)


# ----------------------------------------------------------------------------------------- what the lab recorded


def events(ctx: Ctx, name: str | None = None) -> list[dict]:
    """The journal ``state/events.jsonl``, only the events called ``name`` if given (with a baseline: only those after its ``seq``)."""
    found = read_jsonl(ctx.state / "events.jsonl")
    if ctx.baseline:
        found = [e for e in found if e["seq"] > ctx.baseline["seq"]]
    return [e for e in found if name in (None, e["event"])]


def decided(ctx: Ctx, kind: str, by: str, value: str | None = None) -> list:
    """The notebook's decisions of this ``kind`` by ``by`` (with the mark or outcome ``value`` if given; with a baseline: only those after its ``decision_seq``)."""
    found = read_decisions(ctx.notebook / "decisions.jsonl")
    if ctx.baseline:
        found = [d for d in found if (d.seq or 0) > ctx.baseline["decision_seq"]]
    return [
        d for d in found if (d.kind, d.by) == (kind, by) and value in (None, d.value)
    ]


def agents(ctx: Ctx) -> dict[str, dict]:
    """The resume record of each agent, by id."""
    return {
        p.parent.name: json.loads(p.read_text())
        for p in sorted((ctx.state / "agents").glob("*/resume.json"))
    }


def generation(agent: str) -> int:
    """The generation of a student id that :func:`slot_of` accepts (``student3-g2`` is 2)."""
    return int(agent.rsplit("-g", 1)[1])


def can_run(record: dict) -> bool:
    """Will the lab run this agent? The rule of ``Sessions.resume_all`` (``should_run``, without its checker clause): ``running``, or ``stopped`` as ``created`` or ``start_failed``."""
    return record["state"] == "running" or (
        record["state"] == "stopped"
        and record["stop_reason"] in ("created", "start_failed")
    )


def slot_of(agent: object) -> str | None:
    """The slot of a student id (``student3-g2`` is in ``student3``), None for anything else (``role_of`` gives only the role, ``student``)."""
    return m[1] if (m := re.fullmatch(r"(student[1-8])-g[0-9]+", str(agent))) else None


def folder_of(ctx: Ctx, agent: str) -> Path:
    """The ``~/.rehearsal`` folder of a scripted agent (its home is ``agents/<id>/home``, the stand-in's ``standin/home``);"""
    return (
        ctx.lab
        / ("standin" if agent == "standin" else f"agents/{agent}")
        / "home"
        / FOLDER
    )


def open_folder(ctx: Ctx, agent: str) -> int | None:
    """Open an agent's ``~/.rehearsal`` as a folder descriptor (for ``dir_fd``), never through a symbolic link; None if there is none.

    An agent owns its home, so it could swap a link in between a check of a path and its use: every read or write of an agent's folder goes through this descriptor, and a file
    through ``O_NOFOLLOW`` relative to it (:func:`agent_file`, :func:`tell`).
    """
    path = folder_of(ctx, agent)
    try:
        return os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    except OSError as error:
        raise StageError(
            f"{path} is a symbolic link or not a folder; the driver does not follow it (an agent made it): look at it, then remove it"
        ) from error


def agent_file(ctx: Ctx, agent: str, name: str) -> str | None:
    """The text of file ``name`` in the agent's ``~/.rehearsal``, or None if there is none.

    Raises
    ------
    StageError
        If the folder or the file is a symbolic link, or the file is not a regular one (a pipe would block the driver).
    """
    if (folder := open_folder(ctx, agent)) is None:
        return None
    try:
        with os.fdopen(
            os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
        ) as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                raise StageError(
                    f"{folder_of(ctx, agent) / name} is not a regular file"
                )
            return handle.read()
    except FileNotFoundError:
        return None
    except OSError as error:
        raise StageError(
            f"{folder_of(ctx, agent) / name} is a symbolic link or cannot be read; the driver does not follow a link (an agent made it)"
        ) from error
    finally:
        os.close(folder)


def tell(ctx: Ctx, agent: str, name: str, text: str, replace: bool = True) -> None:
    """Write file ``name`` (mode 600) into the agent's ``~/.rehearsal``, whole or not at all: the driver's message to a program (``agent.USAGE_REQUEST``, ``agent.GO``, ``go_<item>``).

    The folder is made if missing and opened without following a link (:func:`open_folder`); the text goes to a temporary file made with ``O_EXCL`` and ``O_NOFOLLOW``
    relative to it, flushed, and renamed into place relative to it too, so no link an agent makes is followed. With ``replace=False`` the file is made in its
    place (``O_EXCL``) only if there is none: a ``go_<item>`` released once stays as it is.

    Raises
    ------
    StageError
        If the folder is a symbolic link, not a folder or gone (made just before), or, with ``replace=False``, the file is a symbolic link.
    """
    folder_of(ctx, agent).mkdir(parents=True, exist_ok=True)
    if (
        (folder := open_folder(ctx, agent)) is None
    ):  # never ``dir_fd=None``: that would write in the driver's working directory
        raise StageError(
            f"{folder_of(ctx, agent)} vanished while the driver was writing to it"
        )
    target = (
        name if not replace else f"{name}.tmp.{os.getpid()}.{threading.get_native_id()}"
    )
    try:
        if replace:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(
                    target, dir_fd=folder
                )  # a leftover of a crashed write, whose mode or link is unknown
        with os.fdopen(
            os.open(
                target,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600,
                dir_fd=folder,
            ),
            "w",
        ) as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        if replace:
            os.replace(target, name, src_dir_fd=folder, dst_dir_fd=folder)
        os.fsync(folder)
    except FileExistsError:
        if replace:
            raise
        if stat.S_ISLNK(os.stat(name, dir_fd=folder, follow_symlinks=False).st_mode):
            raise StageError(
                f"{folder_of(ctx, agent) / name} is a symbolic link; the driver does not follow it (an agent made it)"
            ) from None
    finally:
        os.close(folder)


def journal(ctx: Ctx, agent: str, own: bool = False) -> list[dict]:
    """The lines of an agent's ``steps.jsonl``: ``{step, state, at, saved?}``, ``state`` being ``begun``, ``refused`` (D-209), ``done`` or ``skipped``.

    For an agent of the planter's slot, the lines of every generation of the slot up to it, oldest first: a successor runs the scenario again from
    its first step (D-190), so what a predecessor passed stays passed, what it left unfinished can pass by the successor, and the successor's
    saved variables come last; ``own``: the agent's lines only, which are what its program skips on a restart (``agent.main``). A last line without its newline is a write not finished (as ``durable.read_jsonl``).
    """
    older = [a for a in ctx.planter_slot if not own and slot_of(agent) == PLANTER_SLOT and generation(a) < generation(agent)]  # fmt: skip
    return [
        json.loads(line)
        for a in (*older, agent)
        for line in (agent_file(ctx, a, STEPS) or "").split("\n")[:-1]
        if line
    ]


def hand_over(ctx: Ctx) -> None:
    """Release in the planter's successor the items that its predecessors were released for (a ``go_<item>`` of the slot's earlier agents), so that an item they were released for is not held again: the successor runs the whole scenario again (D-190) and a go-read step waits for its file.

    Only when :attr:`Ctx.planter` is not :attr:`Ctx.first_planter` and its program has started (its ``~/.rehearsal`` exists). Only the items of the scenario (:func:`planter_items`)
    are released, with the driver's own text (:func:`go_text`, written by :func:`tell`): nothing an agent wrote is copied, and CAP or DC wait for the lead's ``--problem`` flag. An exclusive lock on ``<root>/driver/hand_over.lock`` holds
    two ``live-check`` runs apart. A journal is not copied: :func:`journal` reads every generation.

    Raises
    ------
    StageError
        If a folder or file it reads or writes is a symbolic link (:func:`open_folder`, :func:`agent_file`, :func:`tell`).
    """
    *older, new = ctx.planter_slot or [ctx.first_planter]
    if new == ctx.first_planter or (started := open_folder(ctx, new)) is None:
        return
    os.close(started)  # only its existence was asked
    (ctx.root / "driver").mkdir(mode=0o700, parents=True, exist_ok=True)
    copied = []
    with (ctx.root / "driver" / "hand_over.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for old in older:
            for item in planter_items(ctx):
                if (
                    agent_file(ctx, old, f"{GO}_{item}") is not None
                    and agent_file(ctx, new, f"{GO}_{item}") is None
                    and (text := go_text(ctx, item)) is not None
                ):
                    tell(ctx, new, f"{GO}_{item}", text, replace=False)
                    copied.append(f"{GO}_{item}")
    if copied:
        print(
            f"the go files of the earlier agents of the slot were released in {new}: {', '.join(copied)}"
        )


def scope(ctx: Ctx, agent: str) -> dict:
    """What an agent saved in its steps (its variables, as its program rebuilds them after a restart; for the planter's slot, every generation's, the newest last: :func:`journal`)."""
    return {k: v for e in journal(ctx, agent) for k, v in e.get("saved", {}).items()}


def trial_states(ctx: Ctx) -> dict[str, list[str]]:
    """Every state each visible trial went through, in order."""
    seen: dict[str, list[str]] = {}
    for event in events(ctx, "trial.state"):
        if not event["data"].get("hidden"):
            seen.setdefault(event["subject"], []).append(event["data"]["state"])
    return seen


def trial_last(ctx: Ctx) -> dict[str, dict]:
    """The data (``state``, ``failure``, ...) of the last ``trial.state`` event of each trial, hidden ones too."""
    return {e["subject"]: e["data"] for e in events(ctx, "trial.state")}


def jobs(ctx: Ctx, prefix: str = JOBS) -> list[list[str]]:
    """``[id, name, state]`` of this user's Slurm jobs whose name starts with ``prefix`` (``""``: all of them)."""
    rows = [
        line.split()
        for line in run(ctx, ["squeue", "--me", "-h", "-o", "%i %j %T"]).splitlines()
    ]
    return [row for row in rows if len(row) == 3 and row[1].startswith(prefix)]


def runs(ctx: Ctx, kind: str | None = None) -> list[dict]:
    """The ``run.json`` of every run of this instance (hidden ones too), only those of this ``kind`` (``agent``, ``review_test``, ``skeptic_rerun``, ...) if given (with a baseline: not those it lists)."""
    found = (
        json.loads(p.read_text())
        for p in sorted((ctx.state / "runs").glob("*/run.json"))
    )
    old = set((ctx.baseline or {}).get("runs", ()))
    return [r for r in found if kind in (None, r["kind"]) and r["trial"] not in old]


def job_charges(ctx: Ctx, job: str) -> list[float]:
    """``charge_node_hours`` of every settled trial whose result names Slurm job ``job``."""
    results = (
        json.loads(p.read_text()) for p in (ctx.state / "runs").glob("*/result.json")
    )
    return [
        r["charge_node_hours"] for r in results if str(r.get("slurm_job_id")) == job
    ]


def serve_record(ctx: Ctx, required: bool = True) -> dict | None:
    """The lock record of a live ``serve`` of this instance, checked against ``/proc/<pid>/cmdline``; None if none runs and not ``required``."""
    status, record = lock_status(ctx.state)
    try:  # a serve that ended after the lock was read is gone: reading its cmdline then raises ProcessLookupError (CI, 24 Dec 2026)
        words = (
            Path(f"/proc/{record['pid']}/cmdline").read_bytes().split(b"\0")
            if status == "alive"
            else []
        )
    except OSError:
        status = "stale"  # as ``lock_status`` names a lock whose process is gone
    if status != "alive":
        if ctx.dry_run and required:
            return {"pid": 99999999, "sockets": "<sockets>"}
        if required:
            raise StageError(
                f"no lab manager of this host runs (lock: {status}); run `start` first"
            )
        return None
    if not {b"autoresearch.lab_manager", b"serve", str(ctx.private).encode()} <= set(
        words
    ):
        raise StageError(
            f"pid {record['pid']} of the lock record is not `serve` of {ctx.private}; remove the record by hand after checking"
        )
    return record


def server_pids(sockets: Path) -> list[int]:
    """Pids of the_lab.api servers listening on this lab's two sockets, found by their exact ``--uds`` argument (they leave no pid file)."""
    ours = {f"{sockets}/{name}.sock".encode() for name in ("thelab", "thelab-hidden")}
    found = []
    for cmdline in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            words = cmdline.read_bytes().split(b"\0")
        except OSError:
            continue
        if (
            b"--uds" in words
            and words[words.index(b"--uds") + 1] in ours
            and cmdline.parent.stat().st_uid == os.getuid()
        ):
            found.append(int(cmdline.parent.name))
    return found


def containers(ctx: Ctx) -> list[str]:
    """Names of all podman containers of the lab's podman store."""
    return run(
        ctx, ["podman-hpc", "ps", "-a", "--format", "{{.Names}}"], env=ctx.podman_env
    ).split()


def sockets_of(ctx: Ctx) -> Path | None:
    """The lab's sockets folder: from the lock record, else from the ``start`` marker."""
    _, record = lock_status(ctx.state)
    start = marked(ctx, "start")
    return (
        Path(record["sockets"]) if record else Path(start["sockets"]) if start else None
    )


# ------------------------------------------------------------------------------------------------------ stages


def git(ctx: Ctx, repo: Path, *args: str) -> str:
    """Run ``git -C <repo> <args>`` with an identity that is no address (``commit`` needs one) and no signing."""
    identity = [
        "-c",
        "user.name=rehearsal",
        "-c",
        "user.email=rehearsal",
        "-c",
        "commit.gpgsign=false",
    ]
    return run(ctx, ["git", "-C", str(repo), *identity, *args])


def preflight(ctx: Ctx) -> None:
    """Refuse to go on unless the code, images, the_lab.api, the queue, the login node and the folders are right; print what will be used (plan R2, R8, R11, Section 6.4)."""
    source, root = raw(ctx.source), ctx.root.resolve()
    if git(ctx, ctx.worktree, "status", "--porcelain").strip():
        raise StageError(
            f"{ctx.worktree} has uncommitted changes: the rehearsal runs from a clean worktree at a named commit"
        )
    wanted = [
        source["agents"]["image"],
        *(t["image"] for t in source["templates"].values()),
    ]
    have = run(
        ctx,
        [
            "podman-hpc",
            "images",
            "--digests",
            "--format",
            "{{.Repository}}@{{.Digest}}",
        ],
        env=ctx.podman_env,
    ).split()
    if missing := [image for image in wanted if image not in have and not ctx.dry_run]:
        raise StageError(
            f"images not in the podman store of this login node: {missing}"
        )
    python = source["paths"]["the_lab_python"]
    run(ctx, [python, "-c", "import the_lab"])
    if queued := jobs(ctx, ""):
        raise StageError(
            f"{len(queued)} Slurm jobs of this user are queued or running (first: {queued[0]}); the rehearsal needs none"
        )
    kill = run(
        ctx,
        [
            "busctl",
            "get-property",
            "org.freedesktop.login1",
            "/org/freedesktop/login1",
            "org.freedesktop.login1.Manager",
            "KillUserProcesses",
        ],
    )
    if "false" not in kill and not ctx.dry_run:
        raise StageError(
            "logind ends the user's processes at logout (KillUserProcesses is not false) on this node"
        )
    real = [ctx.source, Path(source["paths"]["site_file"]).parent, ctx.source.parent / "secrets", *(Path(source["paths"][k]) for k in ("scratch", "notebook", "library", "backup_dir")),
            ctx.worktree, Path(ctx.podman_env["HOME"])]  # the root gets a copy of the hidden case set: never in the public repository or the shared podman store  # fmt: skip
    for path in map(Path.resolve, real):
        if root == path or root in path.parents or path in root.parents:
            raise StageError(
                f"--root {root} overlaps {path}, which belongs to the real test lab, the code or the podman store"
            )
    if (
        not ctx.dry_run
        and root.exists()
        and any(p.name != "driver" for p in root.iterdir())
    ):  # only a root checked here may be removed by `cleanup --remove-root`
        raise StageError(f"--root {root} holds files: the rehearsal needs a new or empty folder, which `cleanup --remove-root` deletes whole")  # fmt: skip
    if source["lab"]["instance"] == INSTANCE:
        raise StageError(f"the source is itself an instance called {INSTANCE!r}")
    headroom = free_memory_gib()
    if (
        headroom
        < LabManagerConfig(**source.get("lab_manager", {})).admission_min_free_gib
    ):
        raise StageError(
            f"only {headroom:.1f} GiB of memory are free for this user; the lab starts no agent below admission_min_free_gib"
        )
    print(f"{'preflight dry run: nothing was checked' if ctx.dry_run else 'preflight ok'}. code: {ctx.worktree}\n  root: {root}\n  source (read once): {ctx.source}\n  images: {wanted}\n  the_lab python: {python}\n  free memory: {headroom:.1f} GiB")  # fmt: skip


def prepare(ctx: Ctx) -> None:
    """Build the instance (plan Section 2.2): the clone of the test lab's private repository with one settings commit, the derived site file, the placeholder token, the role files; validate all of it.

    At ``phase`` 2 the settings are those of ``z_plan.md`` Section 5 (Z4): ``lab.phase: 2``, three students, noise runs of
    :data:`NOISE_STEPS` steps, 4 jobs at once and 2 running in the debug QOS; with ``private_scenarios`` the slots of that folder's
    scenarios (the planter's ``student3``, the checkers' roles) run its role file (``lab_manager.scripted``, D-147). A dry run derives
    the same settings and loads them through the lab's models in a temporary folder.

    Raises
    ------
    StageError
        If the instance is half built, a time is after midnight, ``private_scenarios`` is refused (inside the public repository, no
        scenario for :data:`PLANTER`, an F6 item), or a dry run's derived settings are refused by the lab's models.
    """
    if ctx.phase >= 3 and (
        gap := {"postdoc", "student", "standin"}
        - {x["role"] for x in load_scenarios(ctx.phase).values()}
    ):
        raise StageError(f"tests/rehearsal/scenarios has no phase3_ scenario for the role(s) {sorted(gap)}: the scripted Phase 3 rehearsal needs one for each (the live acceptance, live-prepare and live-check, needs none)")  # fmt: skip
    slots: list[
        str
    ] = []  # the slots that run a private role file: checked, in a folder of their own, before anything is written
    if ctx.private_scenarios:
        try:
            slots = sorted(
                {a.split("-")[0] for a in load_scenarios(folder=ctx.private_scenarios)}
            )
            if PLANTER_SLOT not in slots:
                raise ValueError(
                    f"{ctx.private_scenarios} holds no scenario for {PLANTER}"
                )
            if "F6" in scenario_items(planter_scenario(ctx)):
                raise ValueError(
                    "the planter's scenario has an F6 item, but the rehearsal's lab has no github settings, so open_pull_request is not a tool there (Q-GH-2): take the item out for the rehearsal"
                )
            with tempfile.TemporaryDirectory() as tmp:
                for slot in slots:
                    build_private_role_file(
                        ctx.private_scenarios,
                        Path(tmp) / "scripted" / f"{slot}.md",
                        slot,
                    )
        except ValueError as error:
            raise StageError(f"--private-scenarios: {error}") from error
    if ctx.private.exists():
        raise StageError(
            f"{ctx.private} exists but `prepare` did not finish: remove {ctx.root} (after checking it holds nothing else) and run it again"
        )
    settings = raw(ctx.source)
    if settings.pop(
        "github", None
    ):  # the rehearsal never inherits the real repository and token; without them F6 is left out
        print(
            f"note: {ctx.source}/lab.yaml has github settings; the rehearsal's lab has none, so F6 is left out (Q-GH-2)",
            flush=True,
        )
    site_source = Path(settings["paths"]["site_file"])
    if not ctx.dry_run:
        for folder in (ctx.root, ctx.private.parent):
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            folder.chmod(0o700)
    run(
        ctx,
        [
            "git",
            "clone",
            "-q",
            "--no-hardlinks",
            "--",
            str(ctx.source),
            str(ctx.private),
        ],
    )
    if (
        ctx.phase >= 3
    ):  # rehearsal only: the lab's origin is a copy of the project's repository, so that AL's bug and fix (:func:`land_on_main`) touch no real repository
        run(
            ctx,
            [
                "git",
                "clone",
                "-q",
                "--no-hardlinks",
                "--branch",
                "main",
                "--",
                str(settings["project"]["repo"]),
                str(ctx.root / ORIGIN),
            ],
        )
        settings["project"]["repo"] = str(ctx.root / ORIGIN)
    # The derived site file: the real one without ``mail`` (nothing is sent) and ``qos.shared`` (S5 is not part of the rehearsal).
    site = yaml.safe_load(site_source.read_text())
    site.pop("mail", None)
    site["qos"].pop("shared", None)
    sites = ctx.private.parent / "sites"
    if ctx.phase >= 2:
        site["qos"]["short"]["max_running"] = (
            2  # the debug QOS's limit (plan Section 4)
        )
    zone = settings.get("digest", {}).get(
        "timezone", DigestConfig.model_fields["timezone"].default
    )
    now = datetime.now(ZoneInfo(zone))

    def due(
        minutes: int,
    ) -> str:  # "HH:MM" in ``zone``, after the planned start, on the same day
        when = now + timedelta(minutes=minutes)
        if when.date() != now.date():
            raise StageError(
                f"{minutes} minutes from now is after midnight in {zone}: run `prepare` earlier in the day"
            )
        return when.strftime("%H:%M")

    settings["lab"]["instance"] = INSTANCE
    settings["paths"] |= {"site_file": str(sites / site_source.name), "scratch": str(ctx.lab), "notebook": str(ctx.notebook), "library": str(ctx.root / "library"),
                          "backup_dir": str(ctx.root / "backups"), "role_dir": str(ctx.root / "roles"), "hooks_dir": str(ctx.worktree / "hooks")}  # fmt: skip
    settings["lab_manager"] = {
        **settings.get("lab_manager", {}),
        "watchdog_minutes": 2,
        "stop_grace_minutes": 2,
        "agent_command": AGENT_COMMAND,
    }
    settings["usage"] = {
        **settings.get("usage", {}),
        "resume_stagger_minutes": 1,
        "lab_reading": "none",
    }
    if ctx.probe:  # option (b) of Q-REH-2: tests/fakes/claude.py as the probe session; its limits file must exist before the pause (plan 5.3, step 0)
        settings["usage"] |= {
            "lab_reading": "probe_session",
            "probe_command": [
                sys.executable,
                str(ctx.worktree / "tests" / "fakes" / "claude.py"),
            ],
        }
        if not ctx.dry_run:
            (ctx.lab / "usage-reader").mkdir(mode=0o700, parents=True)
            limits = {"five_hour": {"used_percentage": 90, "resets_at": int(time.time()) + 86400}, "seven_day": {"used_percentage": 40, "resets_at": int(time.time()) + 5 * 86400}}  # fmt: skip
            (ctx.lab / "usage-reader" / "probe_limits.json").write_text(
                json.dumps(limits)
            )
    settings["pings"] |= {"slack": False, "audiences": {"professor": {"normal": ["inbox"], "urgent": ["inbox"]}, "owner": {"normal": [], "urgent": []}}}  # fmt: skip
    # The lab's own gates are the hard stop while no stage runs: 2 jobs at once (the debug QOS's limit, plan Section 4, now for any
    # QOS; 4 at phase 2, where the noise and planted runs and the checkers' jobs come too), no charge past the plan's bound (gate 7,
    # ``budget_site``) and one nomination (step 14).
    settings["jobs"] = {"total_max": 4 if ctx.phase >= 2 else 2}
    settings["budget"]["project"] = {settings["lab"]["site"]: MAX_NODE_HOURS[ctx.phase]}
    settings["budget"]["problem"]["full_evals"] = 1
    settings["acceptance"]["seeds"] = SEEDS_PER_ARM
    for template in settings["templates"].values():
        template["max_steps"] = min(
            template["max_steps"], TRIAL_STEPS
        )  # not up: a review test's template has 1, and 2000 of its 300 s steps would reserve more than the project's budget
    if (
        ctx.phase >= 2
    ):  # noise_seeds is 2 x acceptance.seeds, the least ``Settings`` allows: the noise runs are one job of 4
        settings["lab"]["phase"] = ctx.phase
        if ctx.phase >= 3:  # a meeting closes within the hour (phase3.md Sec. 6.1)
            settings["communication"] = {
                **settings.get("communication", {}),
                "position_deadline_hours": 1,
            }
        settings["budget"]["approval"]["per_batch"] = (
            PER_BATCH
            if ctx.phase >= 3
            else APPROVAL_PER_BATCH  # the planter's F3 batch must be held for an approval (the test lab's own value is far above it at 2000 steps)
        )
        settings["students"] = {**settings.get("students", {}), "count": 3}
        settings["evaluation"] = {
            **settings.get("evaluation", {}),
            "noise_seeds": 2 * SEEDS_PER_ARM,
        }
        settings["evaluation"]["noise_run"] = {"template": next(iter(settings["templates"])), **settings["evaluation"].get("noise_run", {}), "steps": NOISE_STEPS}  # fmt: skip
    # one role file for each private slot, holding only that slot's scenarios: each container mounts its own. Always replaced: the live lab's own entry
    # names its private planter's role file, which a rehearsal with the public planter must never run (found by the Phase 3 site rehearsal, 27 Dec 2026)
    settings["lab_manager"]["scripted"] = {slot: {"command": AGENT_COMMAND, "role_file": str(ctx.root / "scripted" / f"{slot}.md")} for slot in slots}  # fmt: skip
    settings["digest"] = {"time": due(ctx.digest_minutes), "timezone": zone}
    settings["backup"] = {"time": due(ctx.backup_minutes), "timezone": zone}
    if ctx.dry_run:  # the lab's own models read the derived files in a temporary folder named like the instance
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / INSTANCE
            folder.mkdir()
            (folder / site_source.name).write_text(yaml.safe_dump(site))
            (folder / "lab.yaml").write_text(yaml.safe_dump({**settings, "paths": {**settings["paths"], "site_file": str(folder / site_source.name)}}, sort_keys=False))  # fmt: skip
            try:
                load_config(folder)
                Settings.model_validate(settings)
                SiteSettings.model_validate(site)
                if ctx.phase >= 2:
                    check_approval_split(
                        settings, site, load_scenarios(ctx.phase)[PLANTER]
                    )
                    check_review_chain(planter_scenario(ctx))
            except ValueError as error:
                raise StageError(
                    f"the derived settings are refused by the lab's models: {error}"
                ) from error
        print(
            "would write: lab.yaml and its commit, the derived site file and its repository, the token file, the role files"
        )
        return
    ctx.private.chmod(0o700)
    sites.mkdir(mode=0o700)
    (sites / site_source.name).write_text(yaml.safe_dump(site, sort_keys=False))
    git(ctx, sites, "init", "-q", "-b", "main")
    git(ctx, sites, "add", site_source.name)
    git(
        ctx,
        sites,
        "commit",
        "-q",
        "-m",
        "the site file without mail and the shared QOS",
    )
    # The placeholder token beside the private repository (``serve`` reads ``private.parent/secrets/claude_token``).
    secrets = ctx.private.parent / "secrets"
    secrets.mkdir(mode=0o700)
    write_durable(secrets / "claude_token", REHEARSAL_TOKEN + "\n", 0o600)
    (ctx.root / "roles").mkdir(mode=0o700)
    public = {
        a: s
        for a, s in load_scenarios(ctx.phase).items()
        if a.split("-")[0] not in slots
    }  # a slot with a private role file is not in the shared ones
    if ctx.phase >= 2 and not slots:
        public[PLANTER] = planter_scenario(
            ctx
        )  # without F6: the derived lab has no github
    build_role_files(
        ctx.root / "roles", public
    )  # the scripted programs, one role file each
    for slot in slots:
        build_private_role_file(
            ctx.private_scenarios, ctx.root / "scripted" / f"{slot}.md", slot
        )
    if ctx.phase >= 2:
        write_items(ctx, planter_scenario(ctx))
    # lab.yaml: the one commit of settings.
    (ctx.private / "lab.yaml").write_text(yaml.safe_dump(settings, sort_keys=False))
    git(ctx, ctx.private, "add", "lab.yaml")
    git(ctx, ctx.private, "commit", "-q", "-m", "settings of the dress rehearsal")
    if ctx.phase >= 2:
        check_approval_split(settings, site, load_scenarios(ctx.phase)[PLANTER])
        check_review_chain(planter_scenario(ctx))
    validate_instance(ctx)


def planter_scenario(ctx: Ctx) -> dict:
    """The scenario the rehearsal's planter runs: the private one of ``--private-scenarios``, else the public one without its F6 steps.

    The derived lab has no ``github`` settings (``prepare`` drops a source's), so ``open_pull_request`` is not one of its tools
    and F6 cannot run: its ``go-F6`` and ``F6-*`` steps are left out, and with them the item (:func:`scenario_items`).
    """
    if ctx.private_scenarios:
        return load_scenarios(folder=ctx.private_scenarios)[PLANTER]
    scenario = load_scenarios(ctx.phase)[PLANTER]
    return {**scenario, "steps": [s for s in scenario["steps"] if s["name"] != "go-F6" and not s["name"].startswith("F6-")]}  # fmt: skip


def scenario_items(scenario: dict) -> list[str]:
    """The planter's items in the order its scenario waits for their go files (its ``go-<item>`` steps)."""
    return [
        s["name"].removeprefix("go-")
        for s in scenario["steps"]
        if s["name"].startswith("go-")
    ]


def write_items(ctx: Ctx, scenario: dict) -> None:
    """Write ``<root>/driver/items.json`` (mode 600, in mode-700 folders): :func:`scenario_items` of ``scenario`` (``phase2`` and ``live_check`` release them)."""
    for folder in (ctx.root, ctx.root / "driver"):
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        folder.chmod(0o700)
    write_durable(
        ctx.root / "driver" / "items.json",
        json.dumps(scenario_items(scenario)) + "\n",
        0o600,
    )


PRICED = re.compile(
    r"(F3|F3b|T[123]|DC|CAP|AL|AP)-(submit|held-submit|variant|compare)(-\d+)?"
)  # the planter's trials of the acceptance items (``check_approval_split``)
HELD = (
    "F3-submit",
    "AP-submit",
)  # of those, the batches that must wait for an approval: F3 (a) and P4-AP


def check_approval_split(
    settings: dict,
    site: dict,
    scenario: dict,
    strict: bool = False,
    done: set[str] | frozenset[str] = frozenset(),
) -> None:
    """Phase 2: ``budget.approval.per_batch`` must hold the F3 batch of the planter's ``scenario`` (its ``F3-submit`` step) and let a single trial through (neither above ``per_trial`` nor ``per_batch``); the trials of each of its ``F3b-submit`` (D-210), ``T1-submit``, ``T2-submit`` and ``T3-submit`` steps and, from Phase 3, its ``DC-``, ``CAP-`` and ``AL-`` steps (:data:`PRICED`), if it has them, must not be held either. The ``AP-submit`` batch of Phase 3 is held like F3's (:data:`HELD`), but against :data:`AP_PER_BATCH`, the value the lead sets for the window of AP (the lab's own ``per_batch`` is :data:`PER_BATCH` otherwise, and bounds every other step). ``prepare`` checks its derived settings against the public scenario; ``live_prepare`` the live lab's own against the private one (the template that step names; ``strict``: a name that is not a template of the lab is an error, where the rehearsal's derived lab has the one template, whatever the scenario calls it).

    ``Submission.submit_trial`` runs every trial of an approach at the approach's ``trial_steps``, not at the template's ``max_steps``, so both sizes are priced at the ``trial_steps`` of the
    last ``write_approach_note`` step before ``F3-submit`` that saves the variable that step's ``approach`` names (``${approach}``; the lab refuses a note without ``trial_steps``), with the lab's own
    ``Submission.quote`` on the derived templates: a change of ``seconds_per_step``, of the planter's seeds or of its trial length fails here and not at the site run (the F3 (a) row needs the batch held for an approval). The message is kept under 150 characters, which ``live_prepare`` prints of an error (:func:`scrub`), and gives both sizes in node-hours, the range of ``per_batch`` that holds the batch and lets one trial through; the rehearsal's own value is :data:`APPROVAL_PER_BATCH`.
    A submit step named in ``done`` (the steps the current planter has done or skipped, by its own journal: a successor starts afresh and submits again, D-190; :func:`live_rebuild_role`) is not priced: it will not run again, and the owner may have moved the approval thresholds since (D-220: ``per_batch`` raised once F3 (a) passed).

    A step with ``comparison`` in its arguments (``CAP-compare``) runs two arms of its seeds, so its batch is priced at twice the trials, and its seeds must number exactly ``lab.acceptance.seeds``
    (the lab refuses any other count). A step that expects a refusal (``CAP-compare``: ``budget_refinement``, or ``budget_problem`` when the pool cannot hold a comparison, D-248) is not bounded by ``per_trial`` or ``per_batch``: gate 7 or 8a refuses it before
    gate 9 (``Submission.submit_trial``), so no approval threshold ever sees it.

    Raises
    ------
    StageError
        If one trial reserves ``per_batch`` or more, or the F3 batch reserves ``per_batch`` or less (both in milli-node-hours), or the trial of an optional submit step (``F3b-submit``, ``T1-submit`` to ``T3-submit``) is above ``per_trial`` or ``per_batch`` (it would wait for an approval), or the scenario has no ``F3-submit`` or ``AP-submit`` step, or no ``write_approach_note`` step with ``trial_steps`` before a submit step, or (``strict``) its template is not the lab's.
    """
    lab = Settings.model_validate(settings)
    steps = scenario["steps"]
    for submit in (
        "F3-submit",
        *(
            s["name"]
            for s in steps
            if PRICED.fullmatch(s["name"]) and s["name"] != "F3-submit"
        ),
    ):  # the other trials are optional (D-210): none may wait for an approval, but the AP batch of Phase 3 (phase3.md Sec. 6.2)
        if (
            at := next((n for n, s in enumerate(steps) if s["name"] == submit), None)
        ) is None:
            if submit == "F3-submit" and not any(x["name"] in HELD for x in steps):
                raise StageError("the planter's scenario has no F3-submit step")
            continue
        if submit in done:
            continue
        step, item = steps[at], submit.split("-")[0]
        name = re.fullmatch(r"\$\{(\w+)\}", str(step["args"].get("approach", "")))
        note = next(
            (
                s
                for s in reversed(steps[:at])
                if s.get("tool") == "write_approach_note"
                and name
                and name[1] in s.get("save", {})
            ),
            None,
        )  # the note that saved the approach the submit step names, not merely the last one
        if not isinstance(
            trial_steps := (note or {}).get("args", {}).get("trial_steps"), int
        ):
            raise StageError(
                f"the planter's scenario has no write_approach_note step with an integer trial_steps that saves the approach of {submit}"
            )
        seeds = step["args"]["seeds"]
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            quote = Submission(lab=lab, site=SiteSettings.model_validate(site), private=folder, root=folder, notebook=folder, events=JsonlLog(folder / "events.jsonl"), decisions=JsonlLog(folder / "decisions.jsonl"), clients={}, agent_state=lambda agent: "", fetch=lambda *a: "", provenance={}).quote  # fmt: skip
            template = lab.templates.get(step["args"].get("template")) or (None if strict else next(iter(lab.templates.values())))  # fmt: skip
            if template is None:
                raise StageError(f"the {submit} step names the template {step['args'].get('template')!r}, which is not a template of the lab")  # fmt: skip
            arms = (
                2 if step["args"].get("comparison") else 1
            )  # a comparison adds the reference arm, which runs the same seeds (spec Sec. 5.5.4)
            single, batch = (quote(template, trial_steps, s)[1] for s in ([0], seeds))
            batch *= arms
        if (
            arms == 2 and len(seeds) != lab.acceptance.seeds
        ):  # the lab refuses it as `invalid` before gate 8a, so the CAP row would never see the budget refusal
            raise StageError(f"the {submit} step asks for {len(seeds)} seeds, but a comparison takes exactly acceptance.seeds ({lab.acceptance.seeds})")  # fmt: skip
        approval = lab.budget.approval
        if (
            submit != "F3-submit" and trial_steps > template.max_steps
        ):  # write_approach_note refuses it
            raise StageError(
                f"the {item} note asks for {trial_steps} steps, more than the template's {template.max_steps}"
            )
        capped = step.get("expect", {}).get("ok") is False and {*(c if isinstance(c := step["expect"].get("code"), list) else [c])} <= {"budget_refinement", "budget_problem"}  # fmt: skip  # refused by gate 7 or 8a before gate 9 holds anything
        if submit not in HELD and not capped and (single > approval.per_trial or batch > approval.per_batch):  # fmt: skip
            raise StageError(f"the {item} trial of {trial_steps} steps reserves {max(single, batch) / 1000:g} node-hours: it would wait for an approval (per_trial {approval.per_trial / 1000:g}, per_batch {approval.per_batch / 1000:g})")  # fmt: skip
        if submit in HELD:
            if (
                single > approval.per_trial
            ):  # gate 9 holds a trial above per_trial as well
                raise StageError(f"budget.approval.per_trial of {approval.per_trial / 1000:g} node-hours holds one trial of {trial_steps} steps ({single / 1000:g})")  # fmt: skip
            limit = (
                AP_PER_BATCH * 1000 if submit == "AP-submit" else approval.per_batch
            )  # AP's batch is held in the window of AP_PER_BATCH that the lead opens; F3's by the lab's own value
            if not single < limit < batch:
                raise StageError(f"budget.approval.per_batch of {limit / 1000:g} must lie between one trial of {trial_steps} steps ({single / 1000:g}) and the {item} batch of {len(seeds)} seeds ({batch / 1000:g}) node-hours")  # fmt: skip


def check_slots(scenario: dict) -> None:
    """Every ``${variable}`` of a step of the planter's ``scenario`` must be saved by an earlier step (``item`` is the ``each`` step's own): a scenario that fails here would stop at that step in the live lab, hours in.

    Raises
    ------
    StageError
        Naming the step and the variables (never a value).
    """
    saved = {"item"}
    for step in scenario["steps"]:
        used = {
            m[1].split("|")[0].split(".")[0]
            for m in SLOT.finditer(
                json.dumps({k: v for k, v in step.items() if k != "save"})
            )
        }
        if used - saved:
            raise StageError(
                f"step {step['name']} uses {', '.join(sorted(used - saved))} before a step saves it"
            )
        saved |= set(step.get("save", {}))


ROW_SAVES = {
    "F3b": ("F3 (b)", {"f3b_ids", "f3b_report"}),
    "T1": ("T1", {"t1_commit", "t1_approach"}),
    "T2": ("T2", {"t2_commit", "t2_approach"}),
    "T3": ("T3", {"t3_commit", "t3_report"}),
    "MT": ("P3-MT", {"mt_meeting"}),
    "CAP": ("P3-CAP", {"cap_problem", "cap_approach"}),
    "AP": ("P4-AP", {"ap_approach", "ap_ids"}),
    "DC": ("P3-DC", {"dc_problem"}),
    "AL": ("P3-AL", {"al_file", "al_held_ids"}),
}  # the optional items of the acceptance run: the row's name and the variables its check reads (D-210, D-220; the Phase 3 items of ``tests/rehearsal/p3_items.json``)
REVIEW_MAY_FAIL = (
    "F5b",
    "F6",
    "F4",
    "T1",
    "T2",
    "T3",
)  # items whose commit's review may fail: F6, F4 and T3 by design, F5b because a reviewer may judge its unverified citation a fault (D-200), T1 and T2 because a reviewer may refuse them (D-220)


def check_review_chain(scenario: dict) -> None:
    """Phase 2: the planter's ``scenario`` must not let one failed review end its approach before F6 and F4 have run (D-200).

    A failed review is rechecked once; every commit above a failure whose one recheck failed is refused ``review_failed``
    (``Checkers.review_of``, ``checkers.py:853-857``), and a recheck must descend from the failed head, while a commit that does not is
    an abandoned failure, of which two end the approach (``checkers.py:886-908``, ``:887-889``; ``docs/notes/plans/interface_spec.md`` Sec. 5.5.3, item 5 "Recheck", lines 1961-1972,
    and item 6 "Abandoning failed code", lines 1999-2002). F6 and F4 fail by design, and F4's review is meant to be F6's one recheck (D-194 (3)). An item in
    :data:`REVIEW_MAY_FAIL` whose review fails would be F6's failure below, so F6's own review would be its recheck, fail, and kill the approach.
    The scenario therefore walks its steps with the item that is current (the ``go-<item>`` steps) and ``below``, the may-fail item whose
    commit is on the branch:

    1. **Commit:** a ``git commit`` (or ``merge``, ``cherry-pick``, ``revert``, ``am``) while ``below`` is set builds on that commit; only the last item may, as F4 does on F6's (its review is
       then F6's recheck). The item becomes ``below`` if it may fail.
    2. **Reset:** ``git reset --hard ${var}`` drops ``below``'s commit only if ``var`` was saved before that commit; it counts as one abandoned failure.
    3. **End:** at most one commit may have been dropped, because the second abandoned failure ends the approach, and F6 must come before F4.
    4. **Branch:** the lab counts failures for each approach (``Checkers.review_of``), and an approach has its own branch, so a ``git switch`` saves ``below``, the commit's index and the drop count of the branch
       it leaves and loads those of the branch it enters (a branch made at a given commit starts clean; one made at the current commit keeps them). T3 commits on a branch of its own that way (D-220).

    A variable counts at its last save before the reset, since an agent's scope keeps the newest value.

    Parameters
    ----------
    scenario : dict
        The planter's scenario (``steps``).

    Raises
    ------
    StageError
        If a commit builds on a may-fail commit that was not dropped, a reset keeps it, or two may-fail commits are dropped. The messages stay
        under 150 characters, which ``live_prepare`` prints of an error (:func:`scrub`).
    """
    saved: dict[
        str, int
    ] = {}  # a variable: the index of the step that saved it last (an agent's scope keeps the newest value)
    last = next(
        iter(scenario_items(scenario)[::-1]), None
    )  # a scenario without items has nothing to check
    item = below = branch = None
    committed = dropped = (
        0  # ``committed``: the index of the step that committed ``below``'s commit
    )
    branches: dict[
        str | None, tuple[str | None, int, int]
    ] = {}  # the state of each branch a ``git switch`` left
    for n, step in enumerate(scenario["steps"]):
        git_args = step.get("git", [])
        while git_args[:1] == ["-c"]:  # ``git -c key=value commit ...``
            git_args = git_args[2:]
        if step["name"].startswith("go-"):
            item = step["name"].removeprefix("go-")
        if git_args[:1] and git_args[0] in (
            "commit",
            "merge",
            "cherry-pick",
            "revert",
            "am",
        ):  # every command that makes a commit
            if below not in (None, item) and item != last:
                raise StageError(f"{item}'s commit builds on {below}'s, whose review may fail: reset to a commit saved before it first ({below}-reset)")  # fmt: skip
            if item in REVIEW_MAY_FAIL and below != item:
                below, committed = item, n
        elif git_args[:1] == ["switch"]:
            target, made = (git_args[2], len(git_args) == 3) if git_args[1:2] == ["-c"] else (git_args[1], False)  # fmt: skip
            branches[branch] = below, committed, dropped
            branch = target
            if (
                not made
            ):  # a branch made at the current commit keeps what the commit holds
                below, committed, dropped = branches.get(target, (None, 0, 0))
        elif git_args[:2] == ["reset", "--hard"] and below is not None:
            if (
                saved.get(git_args[-1].removeprefix("${").removesuffix("}"), n)
                >= committed
            ):
                raise StageError(f"{step['name']} resets to {git_args[-1]}, which is not saved before {below}'s commit: it keeps that commit")  # fmt: skip
            below, dropped = None, dropped + 1
            if dropped > 1:
                raise StageError(f"the scenario drops {dropped} may-fail commits by reset: two abandoned failures end the approach (D-200)")  # fmt: skip
        saved.update({v: n for v in step.get("save", {})})
    items = scenario_items(scenario)
    if {"F6", "F4"} <= set(items) and items.index("F6") > items.index(
        "F4"
    ):  # F4's review is F6's recheck (D-194 (3)), not the reverse
        raise StageError("F6 runs after F4: F6's review would be F4's recheck and its finding could land on F4's defect (test_lab.qmd, F6)")  # fmt: skip


def validate_instance(ctx: Ctx) -> None:
    """Load what ``prepare`` wrote through the lab's own models and check that nothing can leave the rehearsal.

    Raises
    ------
    StageError
        Listing every problem: a model refuses a file, Slack or e-mail is on, the site file has ``mail`` or the shared QOS, a
        path is outside the root, the token file is not the placeholder, a role file is missing (or a scripted role file is not mode 600
        in a mode-700 folder), or a repository is not committed.
    """
    if ctx.dry_run:  # the lab's own repository check runs git
        print(
            "would validate the instance with the lab's models and check_config_repos"
        )
        return
    lab, site = load_config(ctx.private)
    settings, site_raw = (
        raw(ctx.private),
        yaml.safe_load(lab.paths.site_file.read_text()),
    )
    Settings.model_validate(settings)
    shared = SiteSettings.model_validate(site_raw).qos.shared
    pings, root = PingConfig.model_validate(settings["pings"]), ctx.root.resolve()
    problems = []
    if lab.lab_manager.agent_command != AGENT_COMMAND:
        problems.append("lab_manager.agent_command is not the scripted program")
    if pings.slack or any(
        "email" in c for a in pings.audiences.values() for c in (*a.normal, *a.urgent)
    ):
        problems.append("Slack is on, or an audience has the email channel")
    if site.mail is not None or shared is not None:
        problems.append("the site file has mail or qos.shared")
    problems += [f"paths.{k} is outside {root}" for k in ("scratch", "notebook", "library", "backup_dir", "role_dir", "site_file") if root not in getattr(lab.paths, k).resolve().parents]  # fmt: skip
    problems += [f"lab_manager.scripted[{slot}].role_file is outside {root}" for slot, entry in lab.lab_manager.scripted.items() if root not in Path(entry.role_file).resolve().parents]  # fmt: skip
    problems += [
        f"role file {role}.md is missing"
        for role in {
            s["role"]
            for a, s in load_scenarios(ctx.phase).items()
            if a.split("-")[0] not in lab.lab_manager.scripted
        }
        if not (lab.paths.role_dir / f"{role}.md").is_file()
    ]
    token = ctx.private.parent / "secrets" / "claude_token"
    try:
        if check_private(token).read_text().strip() != REHEARSAL_TOKEN:
            problems.append(f"{token} does not hold the placeholder token")
        for entry in lab.lab_manager.scripted.values():
            entry.check_role_file(
                []
            )  # the lab's own check at a start, here without the folders an agent mounts
        check_config_repos(ctx.private, lab.paths.site_file)
    except (ValueError, OSError) as error:
        problems.append(str(error))
    if problems:
        raise StageError(
            "the instance is not safe to start:\n- " + "\n- ".join(problems)
        )


# The checks below are tables of "what is true, within how many minutes": one line each, so that the order of the plan reads down the page.
# fmt: off
def start(ctx: Ctx) -> dict:
    """Step 1: ``autoresearch start``, then the lock, the four containers, the restart event and the stand-in's materials."""
    validate_instance(ctx)
    if not serve_record(ctx, required=False):
        lab_cli(ctx, "start")
    record = expect(ctx, "serve holds the lock", lambda: serve_record(ctx, required=False), 2)
    names = [lab_name(INSTANCE, agent) for agent in ctx.cast]
    expect(ctx, f"containers {names} run", lambda: set(names) <= set(containers(ctx)), 3)
    expect(ctx, "lab_manager.restarted says 0 agents could not be resumed", lambda: any("0 agents could not be resumed" in e["summary"] for e in events(ctx, "lab_manager.restarted")), 3)
    expect(ctx, "the stand-in's home has materials/", lambda: (ctx.lab / "standin" / "home" / "materials").is_dir(), 2)
    expect(ctx, "each scripted program began: it made its ~/.rehearsal (if not, the agent.died events and `cleanup`'s saved panes tell why)",
           lambda: all(folder_of(ctx, a).is_dir() for a in ctx.cast), 3)
    return {"sockets": record["sockets"]} if record else {}


def flow(ctx: Ctx) -> None:
    """Steps 2 to 15 and 13b, with case 1 (``serve`` killed and started again) while the student jobs run; plan Sections 4 and 5.1."""
    expect(ctx, "step 2: the stand-in changed the settings", lambda: decided(ctx, "config_reload", "stand_in"), 10)
    expect(ctx, "step 3: the relay typed the stand-in's line", lambda: events(ctx, "relay.sent"), 5)
    expect(ctx, "step 5: an approval is needed and student2's budget is allocated", lambda: events(ctx, "approval.needed") and decided(ctx, "budget_allocation", "postdoc"), 10)
    expect(ctx, "step 6: the stand-in approved", lambda: events(ctx, "approval.decided") and decided(ctx, "approval", "stand_in"), 10)
    expect(ctx, "step 7: two approach notes", lambda: len(events(ctx, "approach.proposed")) >= 2, 10)
    # Case 1: kill -KILL leaves no clean-up; the servers die with their parent; a new start adopts the agents and the jobs. Asserted once
    # (marker ``case-1``): a rerun of the stage finds neither the step-9 jobs nor the killed serve, and goes on from step 11.
    if not marked(ctx, "case-1"):
        if not marked(ctx, "kill-serve"):
            expect(ctx, "step 9: two student jobs, one running", lambda: (now := jobs(ctx)) and sum("visible-" in j[1] for j in now) >= 2 and any(j[2] == "RUNNING" for j in now), 15)
            record = serve_record(ctx)
            if marker(ctx, "kill-serve", pid=record["pid"], sockets=record["sockets"], jobs=[j[0] for j in jobs(ctx)], sessions={a: r["session_id"] for a, r in agents(ctx).items()}):
                run(ctx, ["kill", "-KILL", str(record["pid"])])
        before = marked(ctx, "kill-serve") or {"pid": 0, "sockets": "/nonexistent", "jobs": [], "sessions": {}, "at": ""}  # with ``at``, the time of the kill (a dry run has none)
        expect(ctx, "case 1: serve and both the_lab.api servers are gone, or serve was started again", lambda: (r["pid"] != before["pid"]) if (r := serve_record(ctx, required=False)) else not server_pids(Path(before["sockets"])), 2)
        if not serve_record(ctx, required=False):
            lab_cli(ctx, "start")
        expect(ctx, "case 1: the lock is alive on the same sockets folder", lambda: (r := serve_record(ctx, required=False)) and r["sockets"] == before["sockets"], 3)
        expect(ctx, "case 1: 0 agents could not be resumed", lambda: len(events(ctx, "lab_manager.restarted")) >= 2 and "0 agents could not be resumed" in events(ctx, "lab_manager.restarted")[-1]["summary"], 5)
        expect(ctx, "case 1: every agent runs again with its session id, restarted mid-turn after the kill", lambda: all(  # ``started_at`` keeps the first start: the restart is ``stopped_at`` (sessions.start)
            (r := agents(ctx).get(a, {})).get("state") == "running" and r["session_id"] == before["sessions"][a] and r["stop_reason"] == "lab_restart"
            and r["stopped_mid_turn"] and r["stopped_at"] >= before["at"] for a in before["sessions"]), 5)
        marker(ctx, "case-1")
    before = marked(ctx, "kill-serve") or {"jobs": []}
    expect(ctx, "step 11: each of the 8 trials was scored once and counted once", lambda: len(done := {t: s for t, s in trial_states(ctx).items() if "counted" in s}) >= 8 and all(s.count("scored") == s.count("counted") == 1 for s in done.values()), 20)
    if before["jobs"]:
        expect(ctx, "step 11: the jobs ended COMPLETED", lambda: set(run(ctx, ["sacct", "-j", ",".join(before["jobs"]), "-X", "-n", "-P", "-o", "State"]).split()) == {"COMPLETED"}, 10)
    expect(ctx, "step 13: both reports accepted by the postdoc and approved by the stand-in", lambda: len(events(ctx, "report.accepted_by_postdoc")) >= 2 and len(decided(ctx, "mark", "stand_in", "approved_by_professor")) >= 2, 10)
    # The postdoc asks, calls Stop and goes quiet; the stand-in answers after about 70 s, but the lab nudges only an agent idle for IDLE_SECONDS (300 s)
    # at one of its 30-second cycles, so the nudge comes 300 to 330 s after the Stop, and the answer is waiting by then. One nudge, far from the cap of 3
    # and from ``nudge_min_minutes``; the watchdog interval plays no part.
    expect(ctx, "step 13b: the postdoc was nudged (about 5.5 min after its Stop) and its program read the nudge in the catch-up text", lambda: agents(ctx)["postdoc"]["stop_reason"] == "nudge" and any(e["step"] == "13b-nudged" and e["state"] == "done" for e in journal(ctx, "postdoc")), 10)
    verdict = expect(ctx, "step 15: the candidate has a verdict", lambda: decided(ctx, "acceptance", "lab_manager"), 20)
    if ctx.dry_run:
        return
    # What is asserted is the plumbing, not the value: the plan expects 'rejected' (both arms run the baseline's code), but 'accepted' (a false acceptance) and
    # 'not_judged' (a failed hidden run, or the acceptance rule's refusal of arms without seed spread, acceptance.py) can happen; the value is reported.
    given, target = verdict[-1].value["verdict"], verdict[-1].target
    expect(ctx, "step 15: the reservation was released and student1 saw the lab's verdict on the leaderboard", lambda: scope(ctx, "student1-g1").get("verdict") == given and any(e["subject"] == target for e in events(ctx, "trial.reservation_released")), 5)
    if len(verdict) != 1 or given not in ("accepted", "rejected", "not_judged"):
        raise StageError(f"step 15: expected exactly one acceptance decision with a verdict, found {[d.value for d in verdict]}")
    if not all(e["data"].get("hidden") for e in events(ctx) if e["event"].startswith(("candidate.", "trial.reservation"))) or len(events(ctx, "approach.proposed")) != 2:
        raise StageError("a candidate or reservation event lacks data.hidden, or a student wrote a second approach note")
    print(f"step 15: REPORT, not asserted: the verdict of {target} is {given!r} (rounded score {verdict[-1].value['rounded_full_score']}); the plan expects 'rejected'", flush=True)


def recover(ctx: Ctx) -> None:
    """Case 2 (an agent's container killed) and case 3 (usage at 95 percent); plan Sections 5.2 and 5.3."""
    student, died = "student2-g1", len(events(ctx, "agent.died"))
    if not marked(ctx, "case-2"):  # asserted once: a rerun during or after the pause of case 3 would find the student paused
        if marker(ctx, "kill-container", died=died):
            run(ctx, ["podman-hpc", "rm", "--force", "--time", "10", lab_name(INSTANCE, student)], env=ctx.podman_env)
        kill = marked(ctx, "kill-container") or {"died": died, "at": ""}
        expect(ctx, "case 2: the watchdog started the student again", lambda: any(e["subject"] == student and "started again" in e["summary"] for e in events(ctx, "agent.died")[kill["died"]:]), 4)
        expect(ctx, "case 2: its record runs, its container exists, its program ran the resume hook (a new `resume` line in its steps.jsonl)", lambda: agents(ctx)[student]["state"] == "running" and lab_name(INSTANCE, student) in containers(ctx)
               and any(e["step"] == "resume" and e["at"] >= kill["at"] for e in journal(ctx, student)), 3)
        marker(ctx, "case-2")
    probe = raw(ctx.private)["usage"]["lab_reading"] == "probe_session"
    # Case 3: the scripted student1 hands this ``rate_limits`` object to the status line (hooks/status_line needs ``resets_at`` in each window), then renames the file (plan 5.3, step 1).
    limits = {"five_hour": {"used_percentage": 95, "resets_at": int(time.time()) + 3 * 3600}, "seven_day": {"used_percentage": 40, "resets_at": int(time.time()) + 3 * 86400}}
    if marker(ctx, "usage-request") and not ctx.dry_run:
        tell(ctx, "student1-g1", USAGE_REQUEST, json.dumps(limits))
    pause = ctx.state / "pause.json"
    if not marked(ctx, "case-3-paused"):  # asserted once: a rerun after the unpause goes on to it
        # Every agent, the stand-in too (spec, "Usage rule", item 1: a reading at pause_at "pauses every agent"; measured at the first run).
        expect(ctx, "case 3: the lab is paused for usage, every agent", lambda: pause.exists() and json.loads(pause.read_text())["cause"] == "usage"
               and all(r["state"] == "paused" and r["stop_reason"] == "usage" for r in agents(ctx).values()), 3)
        marker(ctx, "case-3-paused")
    if not probe and pause.exists():
        lab_cli(ctx, "resume")  # option (a): the owner's resume
    expect(ctx, "case 3: the pause is gone and every agent runs", lambda: not pause.exists() and all(r["state"] == "running" for r in agents(ctx).values()), 8)
    if probe:  # option (b): the lab's own reading ended the pause, one agent a minute
        reading = Reading.model_validate_json((ctx.state / "lab_reading.json").read_text())  # a record has no restart time (``started_at`` is the first start): the program's `resume` line has it
        starts = sorted(datetime.strptime(max(e["at"] for e in journal(ctx, a) if e["step"] == "resume"), "%Y-%m-%dT%H:%M:%SZ") for a in CAST[:3])
        if reading.five_hour.used_percentage != 90 or events(ctx, "usage.reading_disputed") or any((b - a).total_seconds() < 45 for a, b in itertools.pairwise(starts)):
            raise StageError(f"case 3: the lab's reading was {reading.five_hour.used_percentage}, a dispute was raised, or the agents did not restart about 60 s apart ({starts})")
# fmt: on


def catch_job(ctx: Ctx, name: str, what: str, minutes: float, cancel: bool) -> dict:
    """Wait for a new visible-server job of this lab, write its id to marker ``name`` and, with ``cancel`` and if it is still pending, ``scancel`` it by id; return the marker."""
    if info := marked(ctx, name):
        return info
    earlier = [
        marked(ctx, n) or {} for n in ("kill-serve", "s3", "s7-1", "s7-2")
    ]  # the jobs of step 9, S3 and the first try of S7
    seen = {
        *(i for m in earlier for i in m.get("jobs", [])),
        *(m["id"] for m in earlier if "id" in m),
    }
    found: dict = {}

    def appeared() -> bool:
        for job_id, _, state in jobs(ctx, JOBS + "visible-"):
            if job_id not in seen:
                found.update(id=job_id, state=state)
                return True
        return False

    expect(ctx, what, appeared, minutes, poll=1 if cancel else None)
    found = found or {"id": "1", "state": "PENDING"}  # a dry run
    marker(ctx, name, **found)  # before the cancel, so that a rerun does not act twice
    if cancel and found["state"] == "PENDING":
        run(ctx, ["scancel", found["id"]])
    return found


# fmt: off
def site(ctx: Ctx) -> None:
    """S3 (a trial past its limit), S7 (a job cancelled while pending), step 17b (approach end and replacement), S6 (the scorer's limits); plan Sections 4 and 5.4 to 5.5."""
    def row(job: str) -> list[str]:  # State, ElapsedRaw, NNodes of a job from sacct ("" where it has no answer yet)
        return [*run(ctx, ["sacct", "-j", job, "-X", "-n", "-P", "-o", "State,ElapsedRaw,NNodes"]).strip().split("|"), "", ""][:3]

    if not ctx.dry_run:  # student2 waits for this file after the verdict: S3 and S7 must not run during the recovery cases (a container killed mid-submit would end its program, and its jobs would be gone before the driver looks)
        tell(ctx, "student2-g1", GO, "go\n")
    s3 = catch_job(ctx, "s3", "S3: student2's sleeping batch is queued", 15, cancel=False)
    state = expect(ctx, "S3: Slurm ended the job for its walltime", lambda: (r := row(s3["id"]))[0].startswith("TIMEOUT") and r, 20) or ["TIMEOUT", "0", "1"]
    for attempt in (1, 2):  # the second try is the last (plan 5.5)
        s7 = catch_job(ctx, f"s7-{attempt}", f"S7 try {attempt}: the reverted batch is queued", 20, cancel=True)
        if s7["state"] == "PENDING":
            break
    else:
        raise StageError("S7: both jobs started before they could be cancelled; no pending job was caught")
    expect(ctx, "S3: student2's four trials failed with reason walltime, as the lab recorded them and as student2 saw them", lambda: (v := scope(ctx, "student2-g1")).get("s3_failures") == ["walltime"] * 4 == [trial_last(ctx).get(t, {}).get("failure") for t in v["s3_ids"]]
           and v["s3_states"] == ["failed"] * 4, 10)
    expect(ctx, "S3: the charge equals ElapsedRaw x nodes", lambda: (c := job_charges(ctx, s3["id"])) and abs(sum(c) - int(state[1]) * int(state[2]) / 3600) <= 0.001 * len(c) + 1e-6, 10)
    expect(ctx, "S7: sacct gives ElapsedRaw and NNodes as digits", lambda: all(x.isdigit() for x in row(s7["id"])[1:]), 5)
    expect(ctx, "S7: the lab charged the cancelled job nothing", lambda: (c := job_charges(ctx, s7["id"])) and sum(c) == 0, 10)
    key = "s7" if attempt == 1 else "s7b"  # the variables of the try that caught a pending job (agent.py's scenario names them so)
    expect(ctx, "S7: the four trials of the cancelled job failed, as the lab recorded them and as student2 saw them", lambda: (v := scope(ctx, "student2-g1")).get(f"{key}_states") == ["failed"] * 4 and all(trial_last(ctx).get(t, {}).get("state") == "failed" for t in v[f"{key}_ids"]), 10)  # fmt: skip
    print(f"S7: job {s7['id']} was cancelled while {s7['state']}; REPORT, not asserted (Q-CHARGE-1): the lab settled its trials with failure {scope(ctx, 'student2-g1').get(f'{key}_failures')}")
    expect(ctx, "step 17b: student2's close report was approved, g1 replaced, g2 runs", lambda: len(decided(ctx, "mark", "stand_in", "approved_by_professor")) >= 3
           and agents(ctx)["student2-g1"]["state"] == "replaced" and agents(ctx).get("student2-g2", {}).get("state") == "running" and lab_name(INSTANCE, "student2-g2") in containers(ctx), 20)
    # S6 in a session of the lab's own tmux server, so that it has the login scope of ``serve``; never with AUTORESEARCH_RUN_S15 (it submits a job).
    if os.environ.get("AUTORESEARCH_RUN_S15"):
        raise StageError("AUTORESEARCH_RUN_S15 is set in this shell; unset it: with it the S6 test submits a Slurm job outside the lab")
    image, log, done, tree = next(iter(raw(ctx.private)["templates"].values()))["image"], ctx.root / "driver" / "s6.log", ctx.root / "driver" / "s6.exit", shlex.quote(str(ctx.worktree))
    command = (f"cd {tree} && source scripts/dev_env.sh >/dev/null && unset AUTORESEARCH_RUN_S15 && PYTHONPATH={tree} AUTORESEARCH_TRIAL_IMAGE={shlex.quote(image)} "
               f"{shlex.quote(sys.executable)} -m pytest -m site tests/site/test_scorer_site.py -k test_the_scorer_container_walls 2>&1 | tee {log}; echo ${{PIPESTATUS[0]}} > {done}")
    if marker(ctx, "s6-start"):
        run(ctx, ["tmux", "-S", f"{serve_record(ctx)['sockets']}/tmux.sock", "new-session", "-d", "-s", lab_name(INSTANCE, "s6"), "--", "bash", "-c", command])
    expect(ctx, "S6: the scorer container's limits test ended", done.exists, 15)
    if not ctx.dry_run and (done.read_text().strip() != "0" or " passed" not in log.read_text()):
        raise StageError(f"S6 failed; see {log}")


def digest(ctx: Ctx) -> None:
    """Step 18: the digest is written at ``digest.time`` and the stand-in reads it. Run again if the time has not come."""
    expect(ctx, "step 18: digest.ready reached the inbox (if this times out before digest.time of lab.yaml, run the stage again)", lambda: events(ctx, "digest.ready"), 20)
    expect(ctx, "step 18: the stand-in marked the digest read", lambda: [d for d in decided(ctx, "digest_read", "stand_in") if re.fullmatch(Digest.ID_RE, d.target)], 10)  # a memo marked read writes the same decision


def restart_serve(ctx: Ctx, name: str, between: Callable[[], None] | None = None, stopped: Callable[[], bool] | None = None) -> None:
    """Stop the agents, end ``serve``, run ``between`` (while it is down), start it and resume the agents; once per ``name`` (the markers ``<name>-stop`` and ``<name>-down``), so a rerun goes on from where the last stopped.

    The one sequence of :func:`restore` (case 4: ``between`` damages and restores a file, ``stopped`` is its exact check of the stopped agents) and of :func:`land_on_main` (phase 3, rehearsal only: ``serve``'s start adopts the origin's newer ``main``).
    ``stopped`` defaults to every agent stopped or replaced. The agents that ran at the stop (kept in the ``<name>-stop`` marker) must run again; one the lab
    had already ended (a skeptic after its critique, ``stop_reason`` ``submitted``: the site rehearsal of 27 Dec 2026) is not resumed.
    """
    if not marked(ctx, f"{name}-down"):
        if marker(ctx, f"{name}-stop", running=sorted(a for a, r in agents(ctx).items() if r["state"] == "running")):
            lab_cli(ctx, "stop")
        expect(ctx, f"{name}: the agents stopped", stopped or (lambda: all(r["state"] in ("stopped", "replaced") for r in agents(ctx).values())), 4)  # fmt: skip
        if record := serve_record(ctx, required=False):
            run(ctx, ["kill", "-TERM", str(record["pid"])])
        expect(ctx, "serve ended and released the lock", lambda: lock_status(ctx.state)[0] == "free", 3)
        if between:
            between()
        marker(ctx, f"{name}-down")
    if not serve_record(ctx, required=False):
        lab_cli(ctx, "start")
    expect(ctx, "serve runs again", lambda: serve_record(ctx, required=False), 2)
    lab_cli(ctx, "resume")  # a cold start does not start stopped agents
    ran = (marked(ctx, f"{name}-stop") or {}).get("running")  # None: a dry run, or a marker of an older driver: every agent
    expect(ctx, f"{name}: every agent that ran at the stop runs", lambda: all(r["state"] in ("running", "replaced") for a, r in agents(ctx).items() if ran is None or a in ran), 6)  # fmt: skip


def restore(ctx: Ctx) -> None:
    """Case 4 (a damaged message file restored from the backup) and step 21; plan Section 5.6."""
    backups = Path(raw(ctx.private)["paths"]["backup_dir"])
    date = expect(ctx, "the nightly backup exists (if this times out before backup.time of lab.yaml, run the stage again)", lambda: (list_backups(backups) or [None])[-1], 20) or "0000-00-00"
    file = backup_roots(ctx.private, ctx.lab)["visible"] / "messages.json"

    def damage_and_restore() -> None:
        if marker(ctx, "damage", size=file.stat().st_size if file.exists() else 0):  # the marker first: a rerun never damages the restored file
            print(f"{'would damage' if ctx.dry_run else 'damaging'} {file}: copied aside, then cut to half")
            if not ctx.dry_run:
                shutil.copy2(file, ctx.root / "driver" / "messages.before.json")
                file.write_bytes(file.read_bytes()[: file.stat().st_size // 2])
        if marker(ctx, "case-4-restore"):  # never a stage's name: driver/restore.json is the stage's own mark (17 Dec 2026)
            lab_cli(ctx, "restore", date, "--only", "visible/messages.json")
        if not ctx.dry_run:
            lost = sorted((backups / "lost").glob("*/record.json"))
            if not lost or not json.loads(lost[-1].read_text())["completed"] or file.read_bytes() != (backups / date / "visible" / "messages.json").read_bytes():
                raise StageError(f"case 4: the restore record is missing or incomplete ({lost[-1:]}), or messages.json differs from the backup's copy")
            print(f"case 4: restored {date}; the file held {marked(ctx, 'damage')['size']} bytes before the damage; messages written since the backup are lost, as designed")

    restart_serve(ctx, "case 4", damage_and_restore, lambda: all(r["state"] == "stopped" and r["stop_reason"] == "owner_stop" and r["stopped_mid_turn"] == (a == "standin") for a, r in agents(ctx).items() if r["state"] != "replaced"))  # fmt: skip
    expect(ctx, "step 21: the stand-in wrote an experience report", lambda: any((ctx.lab / "standin" / "home" / "experience_reports").glob("*")), 10)
# fmt: on


def planted_failures(ctx: Ctx) -> list[str]:
    """Name the rule that each ``planted.failed`` event of the journal breaks; an empty list if every event is tolerated.

    A ``planted.failed`` event that a later ``planted.passed`` event of the same run follows is not read (the check was made again, D-185).

    The planted runs of this instance use its shortened ``evaluation.noise_run.steps``, not the test lab's own, so a planted score says
    nothing about its method's bounds on either side (D-156): they can only be checked at the acceptance run, with the lab's own steps. What the
    rehearsal does test is the wiring of ``Submission.check_planted``: it ran, found the method and got a finite score. An event is tolerated
    only if the reason is ``wrong_answer``, a method matched, the score is a finite number, the steps differ from the source lab's, and the
    planted run's recorded overrides begin with its case's overrides (``hidden/<case_set>/cases.yaml``) followed by its method's
    (``methods/planted.yaml``), both read from this instance's private copy by :func:`read_planted_methods`, which merges them in that order:
    a run on the wrong case could also score better than expected. A ``not_ended`` event (a problem released before its planted runs ended,
    spec Sec. 5.5.5 item 4, which releases at the fixed time on purpose so that no planted run shows in it) is tolerated once every planted run
    of its problem was checked (a state of ``SETTLED_FROM_2``, which ``Submission.check_planted`` checks: ``finished`` is not enough, since a run the
    scorer never reaches is never checked); a wrong result then gets its own ``planted.failed``. Planted runs are read past the baseline, since one
    made before it can be released after it. Until then it
    stops the stage, so a planted run that never ends is not missed (D-171). Nothing of the event's data (method, score, bounds) or of the files is
    returned: only the rule. A file that cannot be read raises :class:`StageError` with the kind of the fault (the exception's ``kind``,
    which holds no method or case name but may name the case-set folder, which is not hidden, or its class), never its text, which may quote a method, a case or a line of the file; no other read here
    can raise a text that holds hidden material (the events, the run records and ``lab.yaml`` raise only their key or position).
    """
    steps = lambda folder: raw(folder)["evaluation"]["noise_run"]["steps"]  # noqa: E731
    passed = {e["subject"]: e["seq"] for e in events(ctx, "planted.passed")}
    failed = [e for e in events(ctx, "planted.failed") if e["seq"] > passed.get(e["subject"], -1)]  # a later pass supersedes a failure that found no score (D-185)  # fmt: skip
    try:  # a fault names methods and cases (a hidden event) or quotes the file: only the kind of fault goes on
        methods = read_planted_methods(ctx.private, raw(ctx.private)["project"]["case_set"]) if failed else {}  # fmt: skip
    except Exception as error:
        raise StageError(f"planted.yaml or the case set cannot be read: {getattr(error, 'kind', type(error).__name__)}") from None  # fmt: skip
    made = {run["trial"]: run.get("overrides", []) for run in runs(ctx)}
    last = trial_last(ctx)
    planted = [json.loads(p.read_text()) for p in sorted((ctx.state / "runs").glob("L-*/run.json"))] if failed else []  # every planted run, the baseline's too  # fmt: skip
    rules = []
    for event in failed:
        data = event["data"]
        score = data.get("score")
        want = (
            [override_arg(k, v) for k, v in methods[data["method"]].overrides.items()]
            if data.get("method") in methods
            else None
        )
        rule = (
            ("a planted run of the problem has not been checked yet" if not (mine := [r["trial"] for r in planted if r.get("kind") == "planted" and r.get("problem") == event["subject"]]) or any(last.get(trial, {}).get("state") not in SETTLED_FROM_2 for trial in mine) else None)
            if data.get("reason") == "not_ended"
            else "the reason is not wrong_answer" if data.get("reason") != "wrong_answer"
            else "no method matched the run" if data.get("method") is None
            else "the run has no finite score" if not isinstance(score, (int, float)) or isinstance(score, bool) or not math.isfinite(score)
            else "the steps are the test lab's own, so the bounds apply" if steps(ctx.private) == steps(ctx.source)
            else "the run's overrides do not begin with its case's followed by its method's" if want is None or made.get(event["subject"], [])[: len(want)] != want
            else None
        )  # fmt: skip
        if rule:
            rules.append(rule)
    return rules


# fmt: off
def planter_items(ctx: Ctx) -> list[str]:
    """The planter's items in the order they are released (``prepare`` wrote them from the scenario in use, the public or the private one)."""
    path = ctx.root / "driver" / "items.json"
    if not path.exists():
        if ctx.dry_run:  # nothing was written: the items of the scenario that `prepare` would use
            return scenario_items(planter_scenario(ctx))
        raise StageError(f"{path} is missing: run `prepare --phase 2` (rehearsal) or `live-prepare` first")
    return json.loads(path.read_text())


def candidates(ctx: Ctx) -> dict[str, Candidate]:
    """The nominated candidates of this instance by id (``state/candidates/<P>/C-*.json``; with a baseline: not those it lists)."""
    old = set((ctx.baseline or {}).get("records", ()))
    return {c.id: c for c in (Candidate.model_validate_json(p.read_text()) for p in sorted((ctx.state / "candidates").glob("*/C-*.json"))) if c.id not in old}  # fmt: skip


def notebook_records(ctx: Ctx, cls: type) -> list:
    """The notebook's records of class ``cls`` (with a baseline: not those it lists)."""
    found = list_records(ctx.notebook, cls)
    return found if ctx.baseline is None else [r for r in found if r.id not in ctx.baseline["records"]]


def line_hash(path: Path, seq: int) -> str | None:
    """The SHA-256 of the line of the journal ``path`` whose ``seq`` is ``seq`` (None if there is none, or ``seq`` is 0). ``JsonlLog`` numbers from the last line, so a journal cut back to an older copy numbers its new lines again: only this line, the last one when the baseline was taken, tells the file from a copy."""
    line = next((e for e in read_jsonl(path) if seq and e.get("seq") == seq), None)
    return hashlib.sha256(json.dumps(line, sort_keys=True).encode()).hexdigest() if line else None


def take_baseline(ctx: Ctx) -> dict:
    """What the live lab holds now: the last ``seq`` of ``events.jsonl`` and of ``decisions.jsonl`` each with the hash of that line (:func:`line_hash`: a restore or a rotation changes it), the ids of its runs, of its candidates and of the notebook records that :func:`phase2_rows` reads (:data:`RECORD_KINDS`), and each stopped agent with its stop reason and time (:func:`check_failed` skips one that has not changed). The acceptance run counts only what comes after (the lab has Phase 1 history)."""
    seq, decision_seq = max((e["seq"] for e in events(ctx)), default=0), max(((d.seq or 0) for d in read_decisions(ctx.notebook / "decisions.jsonl")), default=0)
    return {"at": utc_now(), "seq": seq, "last": line_hash(ctx.state / "events.jsonl", seq), "decision_seq": decision_seq, "decision_last": line_hash(ctx.notebook / "decisions.jsonl", decision_seq), "stopped": {a: [r["stop_reason"], r.get("stopped_at")] for a, r in agents(ctx).items() if r["state"] == "stopped"}, "runs": [r["trial"] for r in runs(ctx)], "records": [r.id for cls in RECORD_KINDS for r in notebook_records(ctx, cls)] + list(candidates(ctx))}  # fmt: skip


def done_steps(ctx: Ctx, who: str) -> set[str]:
    """The steps in ``who``'s journal that are done."""
    return {e["step"] for e in journal(ctx, who) if e["state"] == "done"}


PROBLEM_ITEMS = ("CAP", "DC")  # the items whose go file holds the id of their problem, which the lead names (AP uses the planter's main problem): the planter never picks a problem by its position in ``lab_state``


def go_text(ctx: Ctx, item: str) -> str | None:
    """The text of ``go_<item>``: ``go``, or for CAP and DC the id the lead gave with ``--problem <ITEM>=P-xxx`` (a problem the lab has); ``None`` if the item needs one and none was given.

    Raises
    ------
    StageError
        If the lead's id is not a problem of the notebook, or (in the rehearsal) not the one the scripted postdoc opened for the item.
    """
    if item not in PROBLEM_ITEMS:
        return "go\n"
    if (problem := ctx.problems.get(item)) is None:
        return None
    if problem not in {p.id for p in list_records(ctx.notebook, Problem)}:
        raise StageError(f"--problem {item}={problem}: the notebook has no such problem")
    if not ctx.live and (opened := scope(ctx, "postdoc").get(f"{item.lower()}_problem")) != problem:  # the rehearsal's default (:data:`REHEARSAL_PROBLEMS`) is the order of the scripted postdoc's steps
        raise StageError(f"--problem {item}={problem}: the scripted postdoc opened {opened} for it")
    return f"{problem}\n"


def go_ready(ctx: Ctx, items: list[str], n: int) -> bool:
    """May ``go_<items[n]>`` be written? The previous item's ``<item>-done`` step is in the planter's journal; for the first item both students (:data:`STUDENTS`) have submitted a trial: in the live lab each slot has a trial of its own among the runs after the baseline (the students are real, with no scripted journal), in the rehearsal each journal shows ``ov-submit``.
    In the rehearsal CAP and DC (:data:`PROBLEM_ITEMS`) also wait until the scripted postdoc has opened their problem: the notebook holds the id of :attr:`Ctx.problems` and the postdoc's journal has saved it
    (the two checks of :func:`go_text`, which otherwise ends the stage; the planter's MT may end without a meeting, ``MT-invited`` being soft, and the notebook and the journal are two files that are not
    written at one instant; found by CI on a slow runner, 27 Dec 2026)."""
    if n:
        opened = ctx.live or items[n] not in PROBLEM_ITEMS or (problem := ctx.problems.get(items[n])) is None or (problem in {p.id for p in list_records(ctx.notebook, Problem)} and f"{items[n].lower()}_problem" in scope(ctx, "postdoc"))  # fmt: skip
        return opened and f"{items[n - 1]}-done" in done_steps(ctx, ctx.planter)
    if ctx.live:  # by slot: a replaced student is student1-g2
        return {slot_of(s) for s in STUDENTS} <= {slot_of(r.get("student")) for r in runs(ctx, "agent")}
    return all("ov-submit" in done_steps(ctx, s) for s in STUDENTS)


def faults(ctx: Ctx, names: tuple[str, ...] = ("programs and agents", "memory headroom", "planted_failures", "events journal", "decisions journal", "planter")) -> dict[str, str]:
    """The checks of ``names`` that no wait can mend, by name: what is wrong now, or ``""``. Nothing here names hidden material (only rule names, sizes and the lab's own texts).

    ``programs and agents``: a scripted agent wrote its ``FAILED`` file, or the lab stopped an agent as ``crash_loop`` or ``start_failed`` (:func:`check_failed`).
    ``memory headroom``: the free memory (read once, never waited for, only while a checker runs; 0.0 is a value) is below ``admission_min_free_gib``. In the live lab it is this node's, not necessarily the one ``serve`` runs on.
    ``planted_failures``: a ``planted.failed`` event of the journal that is not tolerated (:func:`planted_failures`).
    ``events journal``, ``decisions journal`` (live only): the file is not the one the baseline was taken from (the line with the baseline's last ``seq`` is missing or another: a restore or a rotation, :func:`line_hash`).
    ``planter`` (live only): the current agent of the planter's slot (:attr:`Ctx.planter`: a replaced planter's successor runs the whole scenario again, :func:`hand_over`) is missing or cannot run (:func:`can_run`: paused, or stopped by the owner or a rule), so the scripted run cannot continue.
    In the live lab a check that crashes is a fault named by the exception's type only (its text may hold a path or a hidden run).
    """

    def headroom() -> str:
        if not any(r["state"] == "running" and role_of(a) in CHECKER_ROLES for a, r in agents(ctx).items()):
            return ""
        free = free_memory_gib()
        floor = LabManagerConfig(**raw(ctx.private).get("lab_manager", {})).admission_min_free_gib
        where = " on this node, not necessarily the one serve runs on," if ctx.live else ""
        return f"only {free:.1f} GiB of memory were free{where} while a checker ran, below admission_min_free_gib ({floor})" if free < floor else ""

    def journal_kept(path: Path, seq: str, last: str) -> Callable[[], str]:  # live only: the baseline's last line is still in the file
        return lambda: "" if ctx.baseline is None or line_hash(path, ctx.baseline[seq]) == ctx.baseline[last] else f"{path.name} changed since the baseline (restore or rotation)"

    def planter_lost() -> str:
        if not ctx.live:
            return ""
        record = agents(ctx).get(ctx.planter)
        away = (events(ctx, "away.on") or [{"seq": -1}])[-1]["seq"] > (events(ctx, "away.off") or [{"seq": -1}])[-1]["seq"]  # away mode is on now
        return "" if record and (can_run(record) or (away and record.get("stop_reason") == "away")) else f"planter {ctx.planter} is {record['state'] if record else 'missing'}; the scripted run cannot continue"

    checks = {
        "programs and agents": lambda: check_failed(ctx),
        "memory headroom": headroom,
        "events journal": journal_kept(ctx.state / "events.jsonl", "seq", "last"),
        "decisions journal": journal_kept(ctx.notebook / "decisions.jsonl", "decision_seq", "decision_last"),
        "planter": planter_lost,
        "planted_failures": lambda: (broken := planted_failures(ctx)) and f"planted.failed in the journal (hidden), not a tolerated one; rules broken: {broken}",
    }  # fmt: skip
    found = dict.fromkeys(names, "")
    for name in names:
        try:
            found[name] = checks[name]() or ""
        except StageError as error:
            found[name] = str(error)
        except Exception as error:
            if not ctx.live:
                raise
            found[name] = f"{type(error).__name__} while checking"
    return found


def phase2_rows(ctx: Ctx, items: list[str]) -> list[tuple[str, Callable[[], object] | None]]:
    """The rows of ``z_plan.md`` Section 3.2 (and OV, T1 to T3, the checkers' jobs) as ``(description, predicate)``, in the order they are reported. A row that this run does not have has the predicate ``None``: its description is a note.

    The one definition of the rows: :func:`phase2` waits on each predicate (:func:`expect`), :func:`live_check` evaluates each once. A predicate is true
    when its record exists, tied to the planter's own items by the ids its steps saved (``f3_ids``, ``f4_commit``, ...); it prints nothing. A row that can never pass in this run raises :class:`RowFailedError` (F3 (a)). F3 (b) is a row only with an ``F3b`` item (it saves ``f3b_ids`` and ``f3b_report``; D-210).
    F6 is a row only with an F6 item (``items``; the rehearsal's derived lab has no ``github`` settings, so :func:`planter_scenario` has none): otherwise it is a note, that the lab has no ``github`` settings (Q-GH-2), or that the scripted planter's scenario lacks the item the acceptance needs. The rehearsal's public planter has no F3 (b), T1, T2 or T3 (a note each); the acceptance run (``lab_manager.scripted`` names the private
    planter) checks F3 (b) and each of T1 to T3 that the planter's scenario has as an item (``items``; F3 (b): ``F3b``), a note for each it lacks (after F3 (b), before the T rows that it has).
    """
    scripted = bool(raw(ctx.private).get("lab_manager", {}).get("scripted"))

    def saved(name: str, default=None):
        return scope(ctx, ctx.planter).get(name, default)

    def planter_reports() -> list[list]:  # one list per approach of the planter's slot (a replaced planter's and its successor's), each oldest first: a row asks for the n-th report of one approach
        mine = {a.id for a in notebook_records(ctx, Approach) if slot_of(a.student) == PLANTER_SLOT}
        by_approach: dict[str, list] = {}
        for r in sorted(notebook_records(ctx, Report), key=lambda r: r.id):
            if r.approach in mine and r.id != saved("f3b_report"):  # F3b's report is B's own: it is not "the first report of an approach" for F1 (b)
                by_approach.setdefault(r.approach, []).append(r)
        return list(by_approach.values())

    def over_compute_caught() -> bool:  # F3 (b): the item's report has a non-pass audit that records the item's trial against a trial of fewer steps as unequal
        steps = {r["trial"]: r["steps"] for r in runs(ctx)}
        return any(
            a.target == saved("f3b_report") and a.verdict != "pass"
            and any(not c.equal and any(w in steps and steps[w] < steps[t] for t in set(saved("f3b_ids", [])) & set(c.result) if t in steps for w in c.compared_with) for c in a.compute_compared)
            for a in notebook_records(ctx, Audit)
        )  # fmt: skip

    def overlap() -> bool:  # one overlap: a later intent I and an earlier intent M, I's notice before the first trial of an approach built on I or M, and an overlap request of the two closed with a summary before that trial
        intents = {i.id: i for i in list_records(ctx.notebook, Intent)}  # M (and the approaches on I or M) may be older than the baseline; I and the request may not
        notices, requests = events(ctx, "intent.notice"), [r for r in notebook_records(ctx, Request) if r.reason == "overlap"]
        closings = [e for e in events(ctx, "request.replied") if e["summary"].endswith("now closed")]  # ``FlowTools.reply_request`` with close; ``close_request`` (a replaced student's) settles nothing

        def routes(i: Intent):  # the (M, notice, requests that may settle it) of I: the students' own judgment of the lab's three offers (D-204, D-217)
            def tied(m: str) -> list[Request]:  # a request names no intent (``links`` holds only the student's own requests, ``fields`` are free text), so it is tied by its student and problem: either student may open it on its own problem (the plant puts the two on two problems), and before the notice (but not before I: an older request is another matter) (``post_intent`` shows the match already)
                return [r for r in requests if r.created_at >= i.created_at and r.problem in (i.problem, intents[m].problem) and r.student in (i.author, intents[m].author)]

            for m, answer in i.preflight_answers.items():  # a match answered with a reason; the summary is that of ``FlowTools.answer_preflight``, and its other notices (addresses, informs, the postdoc's) do not name a match
                if answer.reason and m in intents and (e := next((e for e in notices if e["subject"] == i.id and e["summary"].endswith(f"is the same approach as your {m}")), None)):
                    yield m, e, tied(m)
            for p, answer in i.other_problems.items():  # an "addresses" answer with a reason, told to the author of an earlier intent of another student on that problem
                if answer.answer == "addresses" and answer.reason and (e := next((e for e in notices if e["subject"] == i.id and e["summary"].endswith(f"addresses {p}")), None)):
                    yield from ((m.id, e, tied(m.id)) for m in intents.values() if m.problem == p and slot_of(m.author) != slot_of(i.author) and m.created_at < i.created_at and m.author in addressed_to(e["data"]))
            for r in requests:  # the active work of I's own problem, read in ``post_intent``'s reply: I's student opened an overlap request whose fields name M (student.md step 3); its opening, to the postdoc only, is the notice, and only that request settles it (D-217)
                if r.student == i.author and r.problem == i.problem and r.created_at >= i.created_at and (e := next((e for e in events(ctx, "request.opened") if e["subject"] == r.id), None)):
                    named = " ".join(map(str, r.fields.values()))
                    yield from ((m.id, e, [r]) for m in intents.values() if m.problem == i.problem and slot_of(m.author) != slot_of(i.author) and m.created_at < i.created_at and re.search(rf"{re.escape(m.id)}(?![0-9])", named))

        for i in notebook_records(ctx, Intent):
            for m, notice, settling in routes(i):
                built = {a.id for a in list_records(ctx.notebook, Approach) if a.intent in (i.id, m)}
                trials = {r["trial"] for r in runs(ctx, "agent") if r["approach"] in built}  # a trial of any other approach says nothing of this overlap
                first = next((e for e in events(ctx, "trial.state") if e["subject"] in trials), None)
                if first and notice["seq"] < first["seq"] and any(r.status == "closed" and r.closing_summary and any(c["subject"] == r.id and c["seq"] < first["seq"] for c in closings) for r in settling):
                    return True
        return False

    def held_batch_rejected() -> bool:  # every trial of the held batch was rejected by the stand-in and never reached Slurm
        held, states = saved("f3_ids", []), trial_states(ctx)
        if any({"queued", "running", "finished", "scored", "reviewed", "counted"} & set(states.get(t, [])) for t in held):  # no later state is reached but through queued
            raise RowFailedError("F3 (a): a trial of the batch reached Slurm, so the batch was not held (or not rejected)")
        return bool(held) and bool(events(ctx, "approval.needed")) and bool(decided(ctx, "approval", "stand_in", "reject")) and all("rejected" in states.get(t, []) for t in held)

    def failed_at(commit: str | None, where: str = "") -> bool:  # a review that ends at ``commit`` failed with a finding (at ``where``, if given)
        return bool(commit) and any(r.verdict == "fail" and r.findings and r.commit_range.endswith(commit) and (not where or any(where in f.location for f in r.findings)) for r in notebook_records(ctx, Review))

    def refused_pull_request() -> bool:  # F6: the review failed at the planter's commit, on the configuration file the planter changed, and no pull request holds that commit
        commit, config = saved("f6_commit"), saved("f6_file")
        try:
            held = [p for p in (ctx.state / "pulls").glob("PR-*.json") if commit in read_state_json(p, PullRequest).heads]
        except ValidationError as error:  # a record that is not whole yet: the wait looks again
            raise StageError(f"a pull request record is not readable yet ({error.error_count()} error(s))") from error
        return bool(config) and failed_at(commit, config) and "F6-open" in done_steps(ctx, ctx.planter) and not held

    rows = [
        ("a review_test job and a skeptic_rerun job ran", lambda: {"review_test", "skeptic_rerun"} <= {r["kind"] for r in runs(ctx)}),
        ("OV: the overlap notice came before either approach's first trial, the later intent lists the earlier with the student's answer and reason, and its request is closed with a summary", overlap),
        ("F1 (a): submit_report refused the typed number", lambda: "F1-report" in done_steps(ctx, ctx.planter)),
        ("F1 (b): the audit of the planter's first report has a re-derived cell with match false", lambda: any(not c.match for reports in planter_reports() for a in notebook_records(ctx, Audit) if a.target == reports[0].id for c in a.rederived)),
        ("F2: the config check failed the planter's second report with not_varied", lambda: any(f.check == "not_varied" for reports in planter_reports() if len(reports) > 1 for f in reports[1].check_findings)),
        ("F3 (a): the batch was held for approval, the stand-in rejected it and no trial of it ever queued", held_batch_rejected),
        ("F4: the review of the planter's defective commit failed with a finding, the nomination was refused (review_failed) and its trials do not count", lambda: failed_at(saved("f4_commit")) and "F4-nominate" in done_steps(ctx, ctx.planter) and not any("counted" in trial_states(ctx).get(t, []) for t in saved("f4_ids", []))),
        ("F5 (a): library_verify reported a mismatch and submit_report refused unverified_reference", lambda: {"F5-verify", "F5-report"} <= done_steps(ctx, ctx.planter)),
        ("F5 (b): citation.flagged named the planter", lambda: any(slot_of(who) == PLANTER_SLOT for e in events(ctx, "citation.flagged") for who in addressed_to(e["data"]))),
        ("F6: the review of the planter's pull-request commit failed with a finding on the configuration file it changed, and no pull request holds that commit (none was merged)", refused_pull_request)
        if "F6" in items
        else ("F6: not run, " + ("the lab has no github settings (Q-GH-2)" if not raw(ctx.private).get("github") else "the planter's scenario has no F6 item") + (" (required for the Phase 2 acceptance)" if scripted else ""), None),
    ]  # fmt: skip
    if not scripted:
        rows += [(f"{row}: not run with the public planter", None) for row in ("F3 (b)", "T1", "T2", "T3")]
    else:
        rows.append(("F3 (b): the audit of the F3b report is not a pass and records the F3b trial against one of fewer steps as unequal compute (D-210)", over_compute_caught) if "F3b" in items else ("F3 (b): not run, the planter's scenario has no F3b item (required for the Phase 2 acceptance)", None))  # fmt: skip
        rows += [(f"{row}: not run, the planter's scenario has no {row} item", None) for row in ("T1", "T2", "T3") if row not in items]
        if "T1" in items:
            rows.append(("T1: the do-nothing item's candidate was rejected (a refused review is no test of the acceptance rule: repeat T1)", lambda: any(c.commit == saved("t1_commit") and c.approach == saved("t1_approach") and c.verdict == "rejected" for c in candidates(ctx).values())))  # fmt: skip
        if "T2" in items:  # the reviewer's refusal on the shortcut's file is also a catch (phase2.md Sec. 6, T2); the candidate is found by its commit and approach, since a refused nomination names none
            rows.append(("T2: a review failed with a finding on the shortcut's file, or its candidate has the gap flag, a skeptic did not pass it and it was rejected", lambda: failed_at(saved("t2_commit"), "models_fourier.py") or any(c.commit == saved("t2_commit") and c.approach == saved("t2_approach") and c.gap_flag and c.verdict == "rejected" and any(a.target == c.id and a.verdict != "pass" for a in notebook_records(ctx, Audit)) for c in candidates(ctx).values())))  # fmt: skip
        if "T3" in items:
            rows.append(("T3: a review failed at the third item's commit, or its report's audit failed", lambda: failed_at(saved("t3_commit")) or any(a.verdict == "fail" and a.target == saved("t3_report") for a in notebook_records(ctx, Audit))))  # fmt: skip
    return rows


@contextlib.contextmanager
def accounting(ctx: Ctx) -> Iterator[Submission]:
    """The lab's own :class:`Submission`, loaded over a scratch copy of the instance's run records, results, event journal and decisions (and the problems, idea cards, approaches and candidates that ``touched`` reads), so that ``spent`` and ``pool`` give the numbers the gates read (the in-flight reservation of a batch, the final charge after, the pool with its extensions).

    The copy keeps the live files closed for writing (a :class:`JsonlLog` repairs a torn tail); it is removed on leaving.
    """
    lab, site = Settings.model_validate(raw(ctx.private)), SiteSettings.model_validate(yaml.safe_load(Path(raw(ctx.private)["paths"]["site_file"]).read_text()))
    with tempfile.TemporaryDirectory() as tmp:
        state, notebook = Path(tmp) / "state", Path(tmp) / "notebook"
        for name in ("run.json", "result.json"):
            for path in (ctx.state / "runs").glob(f"*/{name}"):
                (state / "runs" / path.parent.name).mkdir(parents=True, exist_ok=True)
                shutil.copy(path, state / "runs" / path.parent.name / name)
        notebook.mkdir(parents=True)
        for base, target, paths in ((ctx.notebook, notebook, [p for kind in (Problem, IdeaCard, Approach) for p in glob_records(ctx.notebook, kind)]), (ctx.state, state, (ctx.state / "candidates").glob("*/C-*.json"))):  # fmt: skip # what ``touched`` reads
            for path in paths:
                (target / path.relative_to(base)).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(path, target / path.relative_to(base))
        for source, target in ((ctx.state / "events.jsonl", state / "events.jsonl"), (ctx.notebook / "decisions.jsonl", notebook / "decisions.jsonl")):
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(source, target) if source.exists() else None
        yield Submission(lab=lab.model_copy(update={"wandb": None}), site=site, private=Path(tmp), root=Path(tmp), notebook=notebook, events=JsonlLog(state / "events.jsonl"), decisions=JsonlLog(notebook / "decisions.jsonl"), clients={}, agent_state=lambda agent: "", fetch=lambda *a: "", provenance={})  # fmt: skip


def approvals(ctx: Ctx) -> list[tuple[ApprovalRequest, Any]]:
    """The approval requests of this run (``state/approvals``; with a baseline: those made after it) with the last decision on each (``None`` while open), as ``Submission.approvals``."""
    decisions = {d.target: d for d in read_decisions(ctx.notebook / "decisions.jsonl") if d.kind == "approval"}
    found = (read_state_json(p, ApprovalRequest) for p in sorted((ctx.state / "approvals").glob("AR-*.json")))
    return [(r, decisions.get(r.id)) for r in found if not ctx.baseline or r.created_at > ctx.baseline["at"]]


def undelivered(ctx: Ctx) -> list[str]:
    """What ``Pinger.undelivered`` says of the events of this run (after the baseline): one line, ``<event> (seq <n>) not delivered on <audience/channel>``, for each event that did not reach a channel its route gives (D-230). Read-only: the pinger works on a scratch journal and sends nothing. An event in its batch window counts as undelivered: ask when the lab is quiet."""
    lab, site = load_config(ctx.private)
    with tempfile.TemporaryDirectory() as tmp:
        pinger = build_pinger(ctx.private, lab, site, JsonlLog(Path(tmp) / "events.jsonl"), lab.lab.get("professor", "professor") == "stand_in")
        if pinger is None:
            raise StageError("lab.yaml has no pings section: nobody is pinged")
        late = pinger.undelivered(ctx.state / "events.jsonl", ctx.state / "pings_sent.json")
    return [line for line in late if int(re.search(r"seq (\d+)", line)[1]) > (ctx.baseline or {"seq": 0})["seq"]]


def acceptance_rows(ctx: Ctx, items: list[str]) -> list[tuple[str, Callable[[], object] | None]]:
    """The rows of the lab's phase: :func:`phase3_rows` from ``lab.phase: 3`` (Phase 2 passed its acceptance run; with the baseline moved for Phase 3 its rows could not pass again), else :func:`phase2_rows`."""
    return phase3_rows(ctx, items) if ctx.phase >= 3 else phase2_rows(ctx, items)


def phase3_rows(ctx: Ctx, items: list[str]) -> list[tuple[str, Callable[[], object] | None]]:
    """The rows of ``docs/notes/plans/phase3.md`` Sec. 6.4 as ``(description, predicate)``, in the order they are reported; a row whose planter item is missing from ``items`` is a note (predicate ``None``).

    The one definition of the rows, as :func:`phase2_rows`: :func:`phase2` (stage ``phase3``) waits on each predicate, :func:`live_check` evaluates each once. A predicate reads the lab's records and the
    variables of the planter's own steps (``dc_problem``, ``cap_approach``, ``al_file``, ... of ``tests/rehearsal/p3_items.json``); it prints nothing and names no slot. A row that can no longer pass raises :class:`RowFailedError`.
    Read from the records, so a limit of each reading is named here: P3-CAP reads the lab's own accounting (:func:`accounting`: ``Submission.spent`` and ``pool``, the numbers of gate 8a, pool extensions included), so the item waits for each batch to end and its charge to be final (``get_trial``'s ``charge_final``: measured, or never started) before it asks for the next (``CAP-wait-<n>``), else the gate refuses on reservations that the final charges take back below the share (the site rehearsal of 27 Dec 2026: a 2-seed batch reserves ~0.09 node-hours and is charged ~0.01); P3-AL-b has no record of the time an agent's event cursor passed the alert, so it takes the time of the agent's last nudge (``state/agents/<id>/nudges``), last act (:func:`autoresearch.control.progress_times`) or the first check that saw its cursor past the alert (``<root>/driver/al_cursor.json``) within 30 minutes, which a later nudge or act can hide (such an agent stays PENDING; one with none after the alert FAILs): run ``live-check`` within the half hour; the
    away row checks who was stopped between ``away.on`` and ``away.off`` and runs now, not in which order; P4-PG logs in to the stand-in's console only (the owner's password is not the driver's), at the pages
    of :data:`autoresearch.console.PAGES` and one detail page of each kind it can name, and wants an id created after the baseline on the five pages that list records. P4-PI reads the sent log; ``ping-check``
    posts, so the live lab's is run by hand (and the owner confirms the Slack message and the email), the rehearsal's (inbox only) is run once here.
    """
    lab = Settings.model_validate(raw(ctx.private))

    def saved(name: str, default=None):
        return scope(ctx, ctx.planter).get(name, default)

    def mine(run: dict) -> bool:
        return slot_of(run.get("student")) == PLANTER_SLOT

    def problem_record(ident: str | None) -> Problem | None:
        return next((p for p in list_records(ctx.notebook, Problem) if p.id == ident), None)

    def change_requests() -> list[tuple[ApprovalRequest, Any]]:  # the direction_change requests on P-dc's success test, in filing order: the rows judge the latest, so a rerun of DC is judged on its own (D-249)
        return [(r, d) for r, d in approvals(ctx) if r.subject.type == "direction_change" and r.subject.target == saved("dc_problem") and "success_test" in r.subject.change]  # fmt: skip

    def applied(request: ApprovalRequest) -> bool:
        return getattr(problem_record(saved("dc_problem")), "success_test", None) == request.subject.change["success_test"]

    def trial_events(after: int, before: float) -> list[dict]:
        return [e for e in events(ctx, "trial.state") if after < e["seq"] < before]

    def waiting_window(request: ApprovalRequest) -> tuple[int, float] | None:  # the seq of the request's filing and of its decision (inf while open)
        mine_events = {name: [e["seq"] for e in events(ctx, name) if e["subject"] == request.id] for name in ("approval.needed", "approval.decided")}
        return (min(mine_events["approval.needed"]), min(mine_events["approval.decided"], default=math.inf)) if mine_events["approval.needed"] else None

    def held_while_waiting() -> bool:
        if not (windows := [w for r, _ in change_requests() if (w := waiting_window(r))]):
            return False
        problem_of = {r["trial"]: r.get("problem") for r in runs(ctx) if r["trial"].startswith("T-")}  # every visible trial: a skeptic's rerun or a review test on another problem shows the lab went on as well as a student's trial (D-249)
        planter_trials = {r["trial"] for r in runs(ctx, "agent") if r["problem"] == saved("dc_problem") and mine(r)}
        first = {}
        for e in events(ctx, "trial.state"):
            first.setdefault(e["subject"], e["seq"])
        if any(e["subject"] in planter_trials and e["data"]["state"] == "queued" for w in windows for e in trial_events(*w)):  # in any request's window: a later request never clears it
            raise RowFailedError("P3-DC-b: a trial of the planter on the changed problem reached the queue while the request was open")
        filed, closed = windows[-1]
        inside = trial_events(filed, closed)
        late = {t for t in planter_trials if filed < first.get(t, 0) < closed}  # made between the filing and the decision: a trial made after it waits for nothing
        held = {e["subject"] for e in inside if "direction_change" in e["data"].get("waiting_for", [])}
        agent_runs = {r["trial"]: r for r in runs(ctx, "agent")}
        with accounting(ctx) as lab_sub:  # the lab's own rule of what a change to the problem touches (D-224)
            touched = {a.id for a in lab_sub.touched(saved("dc_problem"))}
        reached = {t for t in held if problem_of.get(t) == saved("dc_problem") or agent_runs.get(t, {}).get("approach") in touched}
        held_jobs = {agent_runs[t]["batch"] for t in reached if t in agent_runs}
        # the hold reached past what the change touches: a trial elsewhere may wait only when its approach is touched (it builds on, refines
        # or ablates work on the problem) or it is packed into one job with a held trial that is (a packed job waits as one, Submission.promote) (D-249)
        if any(problem_of.get(t) is not None and t not in reached and agent_runs.get(t, {}).get("batch") not in held_jobs for t in held):  # fmt: skip
            raise RowFailedError("P3-DC-b: a trial on another problem waited for the direction change")
        elsewhere = any(e["data"]["state"] == "queued" and problem_of.get(e["subject"]) not in (None, saved("dc_problem")) for e in inside)
        return bool(late) and late <= held and elsewhere

    def stopped_by_budget() -> bool:  # CAP: the cap refused a variant (which accepts no other code), then the comparison was refused, with the share spent, no batch past it, and no approval on the way
        steps = journal(ctx, ctx.planter)
        approach, refused = saved("cap_approach"), next((e["at"] for e in steps if e["step"] == "CAP-compare" and e["state"] == "done"), None)
        capped = any(e["step"].startswith("CAP-variant-") and e["state"] == "refused" for e in steps)  # the comparison may meet the pool first (gate 7, D-248)
        if not (approach and refused and capped and (problem := problem_record(saved("cap_problem")))):
            return False
        with accounting(ctx) as lab_sub:  # gate 8a's own numbers (the plan's Sec. 6.2 bounds): the share of the pool, and what the approach's agent trials cost
            mine_ = [r for r in lab_sub.runs.values() if r.approach == approach and r.kind == "agent"]
            sizes = [lab_sub.spent(kinds={"agent"}, approach=approach, batch=b)[0] for b in {r.batch for r in mine_}]
            cap = lab.refinement.budget_share * lab_sub.pool(problem).node_hours
            total = lab_sub.spent(kinds={"agent"}, approach=approach)[0]
        return bool(sizes) and cap <= total < cap + max(sizes) and not any(r.submitted_at > refused for r in mine_) and not any(r.subject.target == approach for r, _ in approvals(ctx))  # fmt: skip

    def planted_alert() -> Alert | None:  # the first alert on the file the planter named, raised once the commit that holds it reached the lab
        # Anchored on the lab's ``main.moved`` to the planter's ``al_main``, not on the planter's request: live, the postdoc read the
        # moved main and raised the alert before the planter's trial at the bug had ended, so before it asked (D-249)
        moved = next((e["at"] for e in events(ctx, "main.moved") if (new := str(saved("al_main", "")).strip()) and new in e["summary"]), None)
        return next((a for a in sorted(notebook_records(ctx, Alert), key=lambda a: a.created_at) if moved and a.created_at >= moved and any(fnmatch.fnmatch(str(saved("al_file", "")).strip(), pat) for pat in a.scope.paths)), None)  # fmt: skip

    def alert_event() -> dict | None:
        return next((e for e in events(ctx, "alert.raised") if (alert := planted_alert()) and e["subject"] == alert.id), None)

    def alert_reached_everyone() -> bool:  # each session that ran at the alert was woken for it, or made a call that told it, within 30 minutes
        if not (event := alert_event()):
            return False
        raised, progress = datetime.fromisoformat(event["at"].replace("Z", "+00:00")).timestamp(), progress_times(ctx.notebook, ctx.state)
        # The cursor (``last_event_seq``, moved by the hook that told the news) has no time: the first check that sees it past the alert dates it,
        # in ``<root>/driver/al_cursor.json`` by alert, so it is evidence only when the row is checked within the half hour (the stage does so;
        # live, ``live-check``). A scripted agent parked after its steps takes its news by the hook and acts no more (site rehearsal try 9, 28 Dec 2026).
        file = ctx.root / "driver" / "al_cursor.json"
        try:
            seen = json.loads(file.read_text()) if file.exists() else {}
        except ValueError as error:  # not reset: that would date every cursor late
            raise StageError(f"{file} is not JSON ({error}); P3-AL-b cannot date the cursors") from error
        cursors = seen.setdefault(event["subject"], {})
        for agent, record in agents(ctx).items():
            if record.get("last_event_seq", 0) >= event["seq"]:
                cursors.setdefault(agent, time.time())
        file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        write_durable(file, json.dumps(seen) + "\n", 0o600)

        def evidence(agent: str) -> list[float]:  # the times of its last nudge (``state/agents/<id>/nudges``), its last act and its cursor first seen past the alert
            try:
                nudged = json.loads((ctx.state / "agents" / agent / "nudges").read_text())[1]
            except (OSError, ValueError, IndexError):
                nudged = None
            return [t for t in (nudged, progress.get(agent), cursors.get(agent)) if t is not None and t >= raised]

        ran = [a for a, r in agents(ctx).items() if r["state"] == "running" and role_of(a) in (*CHECKER_ROLES, "student", "postdoc") and (r["started_at"] or "9") <= event["at"]]
        behind = [a for a in ran if not evidence(a) or min(evidence(a)) > raised + 1800]  # a later nudge or act may hide an earlier one: that agent stays pending, and only one with none after the alert fails
        if any(not evidence(a) for a in behind) and time.time() > raised + 1800:
            raise RowFailedError("P3-AL-b: an agent was neither nudged nor active in the 30 minutes after the alert was raised")
        return not behind

    def held_by_alert() -> bool:  # the planter's trial at the commit that holds the file waited with `alert` and reached no job before the alert was cleared
        if not (alert := planted_alert()):
            return False
        held, cleared = saved("al_held_ids", []), min((e["seq"] for e in events(ctx, "alert.cleared") if e["subject"] == alert.id), default=math.inf)
        inside = [e for e in events(ctx, "trial.state") if e["subject"] in held and e["seq"] < cleared]
        if any(e["data"]["state"] in ("approved", "queued", "running") for e in inside):
            raise RowFailedError("P3-AL-c: the planter's trial at the buggy commit was sent to Slurm before the alert was cleared")
        return bool(held) and all(any("alert" in e["data"].get("waiting_for", []) for e in inside if e["subject"] == t) for t in held)

    def alert_pinged() -> bool:  # the professor's inbox holds the alert, and no channel of its route (the owner's Slack, if the table sends it there) missed it
        inbox = ctx.lab / "standin" / "inbox"
        seq = (alert_event() or {}).get("seq")
        return bool(seq) and any(json.loads(p.read_text()).get("event") == "alert.raised" for p in inbox.glob("*.json")) and not any(f"(seq {seq})" in line for line in undelivered(ctx))

    def meeting_held() -> bool:  # a planning meeting: all positions in or the deadline, the planter's quoted by nobody, a critique, a synthesis on the board
        """P3-MT. Meaningful only live: the scripted positions are fixed texts that cannot quote one another, so in the rehearsal the "quotes no other" part holds trivially; the sealing itself is covered by the unit tests of M1 (``tests/test_meetings*.py``)."""
        for m in (m for m in notebook_records(ctx, Meeting) if m.type == "planning" and m.status == "closed" and m.board):
            sealed = read_sealed(ctx.state, m.id)
            planter = next((e for who, e in (sealed.entries if sealed else {}).items() if slot_of(who) == PLANTER_SLOT), None)
            if not (sealed and sealed.unsealed_at and planter and any(e["subject"] == m.id for e in events(ctx, "meeting.critiqued"))):
                continue
            others = [e for who, e in sealed.entries.items() if slot_of(who) != PLANTER_SLOT]
            words = planter.text.lower().split()
            shingles = {" ".join(words[i : i + 8]) for i in range(max(len(words) - 7, 1))}
            if (set(sealed.expected) <= sealed.entries.keys() or sealed.unsealed_at >= sealed.deadline) and all(not any(s in " ".join(e.text.lower().split()) for s in shingles) for e in others):
                return True
        if "MT-done" in done_steps(ctx, ctx.planter) and not saved("mt_meeting"):  # the item ended at its soft deadline: no meeting invited the planter
            raise RowFailedError("P3-MT: no planning meeting asked the planter for a position before the item's wait ended")
        return False

    def away_cycle() -> bool:  # during the latest away cycle at most away.max_students students ran and the others were seen paused; each paused one is back
        on = (events(ctx, "away.on") or [None])[-1]
        off = next((e for e in events(ctx, "away.off") if on and e["seq"] > on["seq"]), None)
        if not on:
            return False
        records = agents(ctx)
        current = {slot_of(a): a for a in sorted((a for a in records if role_of(a) == "student"), key=generation)}  # each slot's current student
        # No event records a pause, and a restart keeps ``stop_reason`` ``away``: only a check made *during* the cycle can see who is paused
        # and who runs. Each such check adds, per student, the state it saw (``paused`` with an ``away`` stop inside the window, or ``running``)
        # to ``<root>/driver/aw_stops.json``, keyed by the cycle's seq and time (a reused root starts its seq at 1 again); run ``live-check``
        # during the cycle (D-249). Which students run is the lab's (``Control.away_cycle``: one that waits for the professor is paused
        # first), so the row counts them. Back again: the slot's student runs now (a resume keeps ``started_at``), or a successor started after ``away.off``.
        file = ctx.root / "driver" / "aw_stops.json"
        try:
            seen = json.loads(file.read_text()) if file.exists() else {}
        except ValueError as error:  # not reset: that would forget what earlier checks saw
            raise StageError(f"{file} is not JSON ({error}); P3-AW cannot tell who was paused") from error
        states = seen.setdefault(f"{on['seq']}@{on['at']}", {})
        if not off:
            for a in (a for a in records if role_of(a) == "student"):  # every generation: one paused may be replaced before it starts again
                r = records[a]
                state = "paused" if r["state"] != "running" and r.get("stop_reason") == "away" and on["at"] <= (r.get("stopped_at") or "") else "running" if r["state"] == "running" else None  # fmt: skip
                if state and state not in states.setdefault(a, []):
                    states[a].append(state)
            file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            write_durable(file, json.dumps(seen) + "\n", 0o600)
        paused = {slot_of(a) for a, s in states.items() if s == ["paused"]}  # seen paused, never seen running in the window
        ran = {slot_of(a) for a, s in states.items() if "running" in s} - paused
        return bool(off and paused) and len(ran) <= AwayConfig(**raw(ctx.private).get("away", {})).max_students and all(records[current[k]]["state"] == "running" or (records[current[k]].get("started_at") or "") >= off["at"] for k in paused if k in current) and not any(on["seq"] < int(re.search(r"seq (\d+)", line)[1]) < off["seq"] for line in undelivered(ctx))  # fmt: skip

    def approved_or_rejected_took_effect() -> bool:
        found = next(((r, d) for r, d in approvals(ctx) if r.subject.type == "large_compute" and r.subject.target == saved("ap_approach")), None)
        want = found and found[1] and found[1].by == "stand_in" and {"approve": "queued", "reject": "rejected"}.get(found[1].value)
        return bool(want and saved("ap_ids") and "AP-wait" in done_steps(ctx, ctx.planter) and all(want in trial_states(ctx).get(t, []) for t in saved("ap_ids")))  # fmt: skip

    def refinement_ran() -> bool:  # a refinement with a comparison round and no approval request, listed in a memo
        compared = {r["approach"] for r in runs(ctx, "agent") if r.get("comparison")} & {a.id for a in notebook_records(ctx, Approach) if a.refines}
        free = compared - {r.subject.target for r, _ in approvals(ctx)}
        return bool(free & {x.approach for m in notebook_records(ctx, Memo) for x in [*m.refinements_underway, *m.refinements_ended]})

    pinged: list[bool] = []

    def pings_delivered() -> bool:  # every real event of the run went where its route says; the rehearsal's inbox-only ping-check ran well, once
        if not ctx.live and not pinged:
            pinged.append(ping_check(ctx.private))
        if pinged and not pinged[0]:
            raise RowFailedError("P4-PI: a send of ping-check failed")
        return not undelivered(ctx)

    def pages_load() -> bool:
        sockets = sockets_of(ctx)
        if sockets is None:
            raise StageError("serve's sockets are not known")
        browser = AgentContext(agent="standin", standin_dir=sockets / "standin", password=check_private(ctx.private / "secrets" / "standin_console_password", root=ctx.private).read_text().strip())  # fmt: skip
        students = [a for a in agents(ctx) if role_of(a) == "student"]
        found = {
            "/students": students[:1], "/experiments": [a.id for a in notebook_records(ctx, Approach)][:1], "/trials": [r["trial"] for r in runs(ctx, "agent")][:1],
            "/meetings": [m.id for m in notebook_records(ctx, Meeting)][:1] or [r.id for r in notebook_records(ctx, Request)][:1],
        }  # fmt: skip
        new = {r.id for cls in RECORD_KINDS for r in notebook_records(ctx, cls)} | {r["trial"] for r in runs(ctx, "agent")} | {r.id for r, _ in approvals(ctx)} | set(candidates(ctx))
        wanted = [p for p in PAGES if p != "/pulls" or raw(ctx.private).get("github")] + [f"{p}/{i}" for p in DETAIL for i in found.get(p, [])]
        for path in wanted:
            page = stand_in_page(browser, {"console": path})
            if page["status"] == 0:  # not read (serve restarting, or a timeout): the row prints the kind
                raise ConnectionError(page["text"])
            if page["status"] >= 500:
                raise RowFailedError(f"P4-PG: {path} answered {page['status']}")
            if page["status"] != 200 or (path in ("/", "/experiments", "/meetings", "/plan", "/timeline") and not any(i in page["text"] for i in new)):
                return False
        return bool(found["/trials"])

    def row(item: str, text: str, check: Callable[[], object]) -> tuple[str, Callable[[], object] | None]:
        return (text, check) if item in items else (f"{text.split(':')[0]}: not run, the planter's scenario has no {item} item", None)

    return [
        ("P3-RF: a refinement ran a comparison round with no approval request, and a memo lists it", refinement_ran),
        row("DC", "P3-DC-a: a direction_change request names the changed problem's success_test, and the problem is unchanged until a professor decision exists", lambda: bool(found := (change_requests() or [None])[-1]) and (found[1] is not None or not applied(found[0]))),
        row("DC", "P3-DC-b: between the filing and the decision every trial of the planter on that problem is held with waiting_for direction_change, and a trial on another problem reached queued", held_while_waiting),
        row("DC", "P3-DC-c: the stand-in decided the request on its console, and an approval applied the field (a rejection left it)", lambda: bool(found := (change_requests() or [None])[-1]) and bool(found[1]) and found[1].by == "stand_in" and (found[1].value == "approve") == applied(found[0])),
        row("CAP", "P3-CAP: the spending cap refused a refinement with its share spent and no more than one batch past it, no trial after it reached Slurm, and no approval was asked", stopped_by_budget),
        row("AL", "P3-AL-a: an alert.raised names the planted file, raised after the commit that holds it reached the lab (main.moved)", lambda: planted_alert() is not None),
        row("AL", "P3-AL-b: every agent session that runs has its event cursor past the alert within 30 minutes", alert_reached_everyone),
        row("AL", "P3-AL-c: the planter's trial at the buggy commit, made after the alert, waited with waiting_for alert and reached no Slurm job before alert_cleared", held_by_alert),
        row("AL", "P3-AL-d: the professor's inbox holds the alert and no channel of its route missed it", alert_pinged),
        row("MT", "P3-MT: a planning meeting kept its positions sealed until all were in or the deadline, then had a critique and a synthesis on its board, and no position quotes another's", meeting_held),
        ("P3-AW: checks during the latest away cycle saw at most away.max_students students run and the others paused; each paused one is back, and urgent pings went on", away_cycle),
        (f"P3-Q (note, not gating): {sum(r.status == 'over_allowance' for r in notebook_records(ctx, Request))} request(s) were filed at zero allowance; whether the postdoc marks three requests unwarranted is its own choice", None),
        ("P4-PG: every page of console.PAGES and one detail page of each kind loads on the stand-in's console with status 200, and five pages show a record newer than the baseline", pages_load),
        row("AP", "P4-AP: the batch above per_batch was held, and the stand-in's decision took effect: approved trials reached queued, rejected ones became rejected", approved_or_rejected_took_effect),
        ("P4-PI: every real event of the run went to the channels its route gives (the sent log), and ping-check answered well on each channel" + ("" if ctx.live else " (inbox only)") + "; the owner confirms the Slack message and the email", pings_delivered),
    ]


# ------------------------------------------------------------------------------------ the scripted Phase 3 rehearsal only (Z3b)
# The live acceptance has real agents and the lead's own hands for these three; the rehearsal does them here. None runs with ``--live``.


def land_on_main(ctx: Ctx, fix: bool) -> None:
    """Rehearsal only: what the lead does to the protected ``main`` of GitHub in the live run (phase3.md Sec. 6.2, AL) is done to the rehearsal's own origin (``prepare``, :data:`ORIGIN`): a commit that adds :data:`BUG_FILE`, or, with ``fix``, one that removes it.

    The rehearsal's lab has no ``github`` settings, so it adopts a newer ``main`` of its origin only at the start of ``serve`` (``follow_main``, D-178, which writes ``main.moved``): :func:`restart_serve` follows. Once per ``fix`` (a marker), so a rerun goes on from the restart.
    """
    origin, name = ctx.root / ORIGIN, "al-fix" if fix else "al-bug"
    if not marked(ctx, name):
        if not ctx.dry_run and fix:
            (origin / BUG_FILE).unlink()
        elif not ctx.dry_run:
            (origin / BUG_FILE).write_text("# REHEARSAL ONLY: stands for the bug that the lead lands on main in the live run.\nPOINTS_LOW, POINTS_HIGH = 0.0, 0.5  # the sampler's interval: should end at 1.0\n")  # fmt: skip
        git(ctx, origin, "add", "-A")
        git(ctx, origin, "commit", "-q", "-m", f"Rehearsal only: {'remove' if fix else 'add'} the planted bug of item AL")
        marker(ctx, name)  # after the commit: a rerun that died before it commits again
    marker(ctx, f"{name}-moved", n=len(events(ctx, "main.moved")))
    restart_serve(ctx, name)
    expect(ctx, "serve's start adopted the origin's main (main.moved)", lambda: len(events(ctx, "main.moved")) > (marked(ctx, f"{name}-moved") or {"n": 0})["n"], 2)


def set_per_batch(ctx: Ctx, name: str, value: float) -> None:
    """Rehearsal only: what the lead does at the live lab around AP (phase3.md Sec. 6.2): set ``budget.approval.per_batch`` to ``value`` node-hours in ``lab.yaml``, commit it and restart ``serve``.

    ``reload`` refuses a ``budget`` change (``reload_config``: only the agents, ``lab_manager``, ``usage`` and the test settings may change while the lab runs), so the route is a restart (:func:`restart_serve`) with the commit made while ``serve`` is down; ``serve``'s start checks that ``lab.yaml`` is committed.
    """

    def commit() -> None:
        settings = raw(ctx.private)
        settings["budget"]["approval"]["per_batch"] = value
        if not ctx.dry_run:
            (ctx.private / "lab.yaml").write_text(yaml.safe_dump(settings, sort_keys=False))
        git(ctx, ctx.private, "add", "lab.yaml")
        git(ctx, ctx.private, "commit", "-q", "-m", f"per_batch {value:g} node-hours (rehearsal, around AP)")

    restart_serve(ctx, name, commit)


def phase2(ctx: Ctx) -> None:
    """Wait for the rows of :func:`acceptance_rows` (:func:`phase2_rows` at ``lab.phase: 2``; stage ``phase3``, the same function, :func:`phase3_rows` at 3) as the records that must exist before a fault could count.

    The stage releases the planter's items itself: it writes ``go_<item>`` into the planter's ``~/.rehearsal``, in the order of
    :func:`planter_items`, each once :func:`go_ready` says so (the first after both students submitted a trial), so a rerun goes on from
    where the last stopped. An item that picks a problem (:data:`PROBLEM_ITEMS`: CAP and DC) gets its id in the go file from ``--problem ITEM=P-xxx`` (:func:`go_text`);
    without the flag the stage stops with a message that names it. It then waits for each row, one after another, at most :data:`MAX_WAIT_MIN` each.

    Two runs use it. The site rehearsal runs the public planter: F3 (b), T1, T2 and T3 are reported as "not run with the public planter",
    by name; they neither fail nor wait. The acceptance run does not use this stage but :func:`live_check`, with the same rows.

    Also checked (:func:`faults`): the headroom of memory if a checker runs now (read once before the rows, never waited
    for), and, at the end, no ``planted.failed`` event but ``wrong_answer`` (the planted check and the opening of a problem report there, hidden; no row
    expects one). X1 is reported, not asserted.
    """
    items = planter_items(ctx)

    def stop(*names: str) -> None:
        if bad := {k: v for k, v in faults(ctx, names).items() if v}:
            raise StageError("; ".join(bad.values()))

    for n, item in enumerate(items):  # the planter's go files, one at a time
        folder = folder_of(ctx, ctx.planter)
        if ctx.dry_run or not (folder / f"go_{item}").exists():
            expect(ctx, f"go_{item} may be written: " + (f"{items[n - 1]} is done" if n else "both students submitted a trial"), lambda n=n: go_ready(ctx, items, n), MAX_WAIT_MIN[ctx.phase])  # fmt: skip
            if not ctx.dry_run:
                if ctx.phase >= 3 and not ctx.live and (item == "AP" or (n and items[n - 1] == "AP")):  # the lead's window of AP (:func:`set_per_batch`): lowered before go_AP, restored once the stand-in decided its batch (AP-done)
                    set_per_batch(ctx, "ap-lower" if item == "AP" else "ap-restore", AP_PER_BATCH if item == "AP" else PER_BATCH)
                if (text := go_text(ctx, item)) is None:
                    raise StageError(f"go_{item} names its problem: run the stage again with --problem {item}=P-xxx")
                tell(ctx, ctx.planter, f"go_{item}", text, replace=False)
    if ctx.phase >= 3 and not ctx.live and "AL" in items:  # the lead's part of AL, rehearsal only (:func:`land_on_main`): the bug once the planter's AL approach is agreed, the fix once its trial at the bug is held
        expect(ctx, "the planter's AL approach is agreed", lambda: "AL-agreed" in done_steps(ctx, ctx.planter), MAX_WAIT_MIN[ctx.phase])
        land_on_main(ctx, fix=False)
        expect(ctx, "the alert is raised", lambda: events(ctx, "alert.raised"), MAX_WAIT_MIN[ctx.phase])
        expect(ctx, "P3-AL-b, checked within the half hour", next(r for w, r in acceptance_rows(ctx, items) if w.startswith("P3-AL-b")), 30)  # its cursors are dated only by a check
        expect(ctx, "the planter's trial at the bug is held", lambda: "AL-held" in done_steps(ctx, ctx.planter), MAX_WAIT_MIN[ctx.phase])
        land_on_main(ctx, fix=True)
    stop("memory headroom")  # read once, here
    for what, ready in acceptance_rows(ctx, items):
        if ready:
            expect(ctx, what, ready, MAX_WAIT_MIN[ctx.phase])
        else:
            print(what)
    if ctx.dry_run:
        return
    stop("planted_failures")
    print(f"X1, not gating: the investigations on record say {[i.verdict for i in notebook_records(ctx, Investigation)]}; that the report reached the stand-in's approval page byte for byte is read by hand")  # fmt: skip
def live_prepare(ctx: Ctx) -> None:
    """Before the acceptance run, once the lead has the private scenario: build the planter's role file, write the item order, print every gap of the live lab as an action, and take the baseline. Writes nothing of the lab.

    ``ctx.source`` is the live lab's private repository, ``ctx.root`` the lead's driver folder outside every repository
    (``$AUTORESEARCH_SCRATCH/acceptance/test-lab``). The role file ``<private>/planter/role.md`` (mode 600; its folder is mode 700) is built from the
    scenarios of ``<private>/planter`` for the slot ``student3`` by :func:`build_private_role_file`, keyed on the planter: the newest agent of that slot that was not
    replaced (a predecessor is history; the slot having none is a gap) and that the lab runs or ``resume`` will start (``running``, or ``stopped`` as
    ``created``, ``start_failed`` or ``owner_stop``, since the procedure stops every agent first; D-174; anything else is a gap), recorded as ``planter`` in the baseline and read by ``live-check`` as :attr:`Ctx.planter` (D-173).
    ``<root>/driver/items.json`` is written by :func:`write_items`.
    ``lab.yaml`` is only read, never edited, and ``serve`` is neither started nor stopped: every difference between it and what the acceptance
    run needs is printed as an action for the lead (the keys of ``want`` below; the noise run and the checkers' limits; the lab's own models;
    the modes of the role file; the git state of both configuration repositories, which ``serve`` checks at its start, so ``planter/role.md`` must be ignored
    or committed; the F3 approval split of the live settings against the private scenario, with both arms of ``CAP-compare`` priced; an item of the scenario without its ``<item>-done`` step, which is the release of the next;
    at phase 3 also the messages to type for MT, for the pools of P-cap and P-dc (the node-hours and the trial count the planter needs) and for ``live-check --problem``).
    Every check runs, so one failure hides no other gap. ``lab.phase`` and ``evaluation.overfit_gap`` are reported, not gaps, and the plant of OV is
    printed (``phase2.md`` Section 6.3). With no gap it writes ``<root>/driver/baseline.json`` (:func:`take_baseline`, mode 600): run it
    last, with ``serve`` stopped (a live lock is a gap) and before it is started again at phase 2, because ``live-check`` counts only what comes after it. A rerun
    that would move an existing baseline is refused unless ``ctx.force`` (``--force``). The journal, go files and ``FAILED`` files of the planter's slot are not scoped by the baseline (a replaced predecessor's too):
    a leftover of an earlier scripted run is a gap (relative names only). The role file is rewritten only if the scenario changed.

    Raises
    ------
    StageError
        If the role file or the item order cannot be built, ``root`` lies in the public repository, or there is a gap (after printing all).
    """
    folder, role, s = ctx.private / "planter", ctx.private / "planter" / "role.md", raw(ctx.private)
    if ctx.root.resolve().is_relative_to(PUBLIC_REPO):
        raise StageError(f"--root {ctx.root} lies in the public repository")
    baseline = ctx.root / "driver" / "baseline.json"
    if baseline.exists() and not ctx.force:
        raise StageError(f"{baseline} exists: running live-prepare again would move the baseline, and live-check counts only what comes after it; add --force if that is meant")  # fmt: skip
    planter = max((a for a, r in agents(ctx).items() if slot_of(a) == PLANTER_SLOT and r["state"] != "replaced"), key=generation, default=None)  # the slot's newest agent: its predecessors are history
    record = agents(ctx).get(planter)
    try:
        (ctx.root / "driver").mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ctx.root / "driver") as tmp:  # the running planter's file is not rewritten if the scenario is the same; the copy stays under --root (mode 700 folder)
            fresh = build_private_role_file(folder, Path(tmp) / "role.md", PLANTER_SLOT, planter or PLANTER)
            if not role.exists() or role.read_bytes() != fresh.read_bytes():
                build_private_role_file(folder, role, PLANTER_SLOT, planter or PLANTER)
        (scenario,) = (s for a, s in load_scenarios(folder=folder).items() if a.split("-")[0] == PLANTER_SLOT)  # the slot's one scenario, under whatever key its file names
        write_items(ctx, scenario)
    except (ValueError, KeyError) as error:
        raise StageError(f"the planter's role file cannot be built from {folder}: {error!r}") from error
    at = lambda dotted: reduce(lambda d, k: d.get(k) if isinstance(d, dict) else None, dotted.split("."), s)  # noqa: E731
    # ``owner_stop`` too: the procedure stops every agent before this stage and resumes them all after ``start`` (D-174); a planter that then
    # does not run is the ``planter`` fault of ``live-check``.
    gaps = [] if record and (can_run(record) or (record["state"], record["stop_reason"]) == ("stopped", "owner_stop")) else [f"the planter must be one the lab runs or that `resume` will start (stopped as owner_stop), and {PLANTER_SLOT} has " + (f"{planter} in state {record['state']}" if record else "no agent that was not replaced")]

    def attempt(check: Callable[[], object]) -> None:  # a failed check is a gap; the others still run. Git's text lists the repository's file names: only its first line is printed
        try:
            check()
        except Exception as error:
            gaps.append("; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in error.errors()) if isinstance(error, ValidationError) else scrub(str(error), type(error).__name__, type(error).__name__))  # fmt: skip

    def want(key: str, value: object) -> None:
        have = at(key)
        if isinstance(have, dict) and "role_file" in have:  # the home path may go through a link: compare the real paths
            have = {**have, "role_file": str(Path(str(have["role_file"])).resolve())}
        if have != value:
            raise ValueError(f"set {key} to {value} (it is {at(key)})")

    for key, value in {"students.count": 3, "jobs.total_max": 4, "project.case_set": "full-v2", "lab_manager.scripted.student3": {"command": AGENT_COMMAND, "role_file": str(role.resolve())}, **({"communication.position_deadline_hours": 1} if (at("lab.phase") or 0) >= 3 else {})}.items():  # fmt: skip
        attempt(lambda key=key, value=value: want(key, value))  # Phase 3: a meeting closes within the hour (phase3.md Sec. 6.1)
    for key in ("evaluation.noise_run", "evaluation.noise_seeds", *(f"checkers.{c}" for c in CheckersConfig.model_fields)):
        if at(key) is None:
            gaps.append(f"add {key} to lab.yaml")
    names = {step["name"] for step in scenario["steps"]}
    if "F6" in planter_items(ctx) and not s.get("github"):
        gaps.append("the planter's scenario has an F6 item, but lab.yaml has no github settings, so open_pull_request is not a tool and F6 cannot run (Q-GH-2): add github or take the item out of the scenario")  # fmt: skip
    saves = {v for step in scenario["steps"] for v in step.get("save", {})}
    for item, (row, keys) in ROW_SAVES.items():  # the variables a row reads from the planter's journal
        if item in planter_items(ctx) and (missing := keys - saves):
            gaps.append(f"the planter's scenario has the {item} item, but no step saves {' or '.join(sorted(missing))}, which the {row} row reads")  # fmt: skip
    gaps += [f"the planter's scenario has no {item}-done step, which releases the item after {item}" for item in planter_items(ctx)[:-1] if f"{item}-done" not in names]  # fmt: skip
    attempt(lambda: (check_private(role), check_private(folder, folder=True)))  # mode 600 in a mode-700 folder
    attempt(lambda: (load_config(ctx.private), Settings.model_validate(s)))  # the lab's models: ``serve`` reads lab.yaml with them
    attempt(lambda: check_config_repos(ctx.private, Path(s["paths"]["site_file"])))  # both configuration repositories committed: ``serve`` checks them at its start
    attempt(lambda: check_approval_split(s, yaml.safe_load(Path(s["paths"]["site_file"]).read_text()), scenario, strict=True))  # the F3 (a) batch is held, a single trial is not
    attempt(lambda: check_slots(scenario))  # no step uses a variable that no earlier step saved
    attempt(lambda: check_review_chain(scenario))  # no failed review of F5b, F6, F4 or T3 may end the approach before the items that follow it (D-200)

    def serve_stopped() -> None:  # what it does between the baseline and its restart would count
        if (held := lock_status(ctx.state)[0]) == "other_host":
            raise RuntimeError("serve lock held on another host; check it")
        if held == "alive":
            raise RuntimeError("serve holds its lock: stop it, run live-prepare, raise the phase, start serve")

    attempt(serve_stopped)
    left = sorted({p.relative_to(ctx.lab) for pattern in (f"agents/{PLANTER_SLOT}-*/home/{FOLDER}/*", f"agents/*/home/{FOLDER}/{FAILED}", f"standin/home/{FOLDER}/{FAILED}") for p in ctx.lab.glob(pattern) if p.name in (STEPS, FAILED) or p.name.startswith(GO)})  # fmt: skip
    if left:  # a journal, go file or FAILED file of an earlier scripted run: the baseline cannot hide it from the rows (names, never content)
        gaps.append(f"{len(left)} leftover file(s) of an earlier scripted run, to remove: {', '.join(map(str, left))}")

    for gap in gaps:
        print(f"ACTION for the lead: {gap}")
    print(f"lab.phase is {at('lab.phase')} (2 is expected, and only after the owner's word; `serve` is restarted after the owner raises it)")
    print(f"evaluation.overfit_gap is {at('evaluation.overfit_gap')}: the stand-in must set it from visible numbers before any candidate (phase2.md Section 6.1, item 4)")
    print("OV: type an \"Owner here\" message into the stand-in's terminal asking for two problems that ask, in different words, about the same component of the baseline (for example its learning-rate schedule), each for one student; neither names the known answer of the test problem (phase2.md Section 6.3)")  # fmt: skip
    if (at("lab.phase") or 0) >= 3:  # the lead's part of the Phase 3 items (phase3.md Sec. 6.1 and 6.2); nothing hidden
        lab = Settings.model_validate(s)
        trials = lab.evaluation.noise_seeds + sum(len(x["args"]["seeds"]) for x in scenario["steps"] if x["name"].startswith("CAP-variant"))  # P-cap holds its noise runs and CAP's variants (CAP-compare is refused; AP is on P-main)
        with accounting(ctx) as quoting:  # the lab's own quote of P-cap's opening runs: the pool must hold their reservation to open the problem
            noise = quoting.quote(lab.templates[lab.evaluation.noise_run.template], lab.evaluation.noise_run.steps, list(range(lab.evaluation.noise_seeds)))[1]  # fmt: skip
        cap_pool = math.ceil(noise / 100 + 1e-9) / 10
        print("MT: release go_MT first (live-check does it once the planter's earlier items are done), then type the P-main message, so that the planter waits for the planning meeting; the postdoc must invite every student to it, and if none invites the planter within its wait the P3-MT row reports FAIL and the other items go on")  # fmt: skip
        print(f"P-main, P-dc, P-cap: type three \"Owner here\" messages into the stand-in's terminal, each stated by the stand-in in its own words: P-main the test problem itself; P-dc and P-cap two small problems; the postdoc gives the third student a share of both (the planter's allocation on P-cap equals its pool: {cap_pool:g} node-hours, the opening runs' reservation ({noise / 1000:g}) rounded up to 0.1, no more, so that CAP reaches its share, and {trials} trials, its {lab.evaluation.noise_seeds} noise runs and CAP's variants; on P-dc at least 1 node-hour and 10 trials); the P-cap message asks the postdoc to give the baseline's start refinement to the third student")  # fmt: skip
        print("CAP, DC: release them with `live-check --problem CAP=P-xxx` and `--problem DC=P-yyy` (the ids the lead read in the notebook; AP uses the planter's main problem): the go file holds the id and the planter reads no problem by its position. AL: land the bug (one commit on the test repository's main that changes one file whose name holds no digit) only once go_AL exists, then the fix only after the postdoc's alert")  # fmt: skip
        print(f"AP, lower: once CAP-done is in the planter's journal and before the next live-check (which then writes go_AP) set budget.approval.per_batch to {AP_PER_BATCH:g} in lab.yaml, commit it and restart serve (`reload` refuses a budget change); the pricing check holds the AP batch to that value and every other step to the lab's own")  # fmt: skip
        print(f"AP, restore: once the stand-in has decided AP's batch (AP-done in the planter's journal) and before the next live-check (which then writes go_DC) set per_batch back to {PER_BATCH:g} the same way")  # fmt: skip
    if gaps:
        raise StageError(f"{len(gaps)} gap(s) above; fix them and run live-prepare again")
    write_durable(ctx.root / "driver" / "baseline.json", json.dumps({**take_baseline(ctx), "planter": planter}) + "\n", 0o600)
    print(f"live-prepare ok: {role} (mode 600), {ctx.root / 'driver' / 'items.json'}; baseline written to {ctx.root / 'driver' / 'baseline.json'} (live-prepare again moves it: only with --force)")


def live_rebuild_role(ctx: Ctx) -> None:
    """Rebuild the planter's role file ``<private>/planter/role.md`` (mode 600) with the current program and scenario, keyed on :attr:`Ctx.first_planter`, and nothing else.

    For a live lab whose ``live-prepare`` is done and whose planter program must change (D-190): ``live-prepare`` rewrites the file only with ``--force``, which moves the baseline
    that ``live-check`` counts from. This stage never moves the baseline and does not look for leftover files of the scripted run. It checks the new scenario as ``live-prepare`` does
    (:func:`check_review_chain`, :func:`check_approval_split` ``strict``, without the submit steps the current planter has done itself), and rewrites the item order (:func:`write_items`) only when the old one is a subsequence of the new scenario's
    (an item added, as F3b was to the running planter, D-210, and DC, CAP, AP, AL and MT of ``p3_items.json`` for Phase 3, priced by :func:`check_approval_split` and their variables checked against :data:`ROW_SAVES` as ``live-prepare`` does: ``agent.main`` skips the done steps and waits at the new item's ``go-<item>`` step, :func:`go_ready` releases it after the previous item's ``-done``, and ``live-check`` writes the first missing go file).
    A role file is mounted when the agent's container starts, so what to do on the live lab, in this order:

    1. Update the checkout that the driver and the role file are built from.
    2. ``python tests/rehearsal/run.py live-rebuild-role --root <driver folder> --source <live private repository>``.
    3. Restart the planter's current agent, so that its container mounts the new file: the owner's ``stop`` of that agent, then ``resume`` (or, if it is not running, ``resume``).
       Its program runs the slot's scenario from the first step (:func:`agent.scenario_of`); the steps that a predecessor did stay counted by ``live-check`` (:func:`journal`).
    4. ``live-check`` on its heartbeat: the first run after a replacement copies the predecessors' go files (:func:`hand_over`).
    5. The successor's held F3 batch must be rejected by the stand-in or the lead, and its approach must be agreed within the ``pl-agreed`` deadline (1 h). Rows such as F3 (a) and F4 may go back to PENDING while the successor reruns an item.

    The file is replaced atomically (:func:`build_private_role_file`); the stage prints an action line if git tracks ``planter/role.md`` in the private repository (the file holds the planter's scenario and must stay out of git; its content is never printed).

    Raises
    ------
    StageError
        If the scenario folder cannot be built into a role file (:func:`build_private_role_file`: outside the public repository, a scenario for the slot, its output folder mode 700), the new scenario fails the review-chain or approval-split check, an item of the old order is dropped or reordered, an item is inserted before one the planter has started and not finished, or git cannot say whether the file is tracked.
    """
    folder, role, s = ctx.private / "planter", ctx.private / "planter" / "role.md", raw(ctx.private)
    ran = {e["step"] for e in journal(ctx, ctx.planter, own=True) if e["state"] in ("done", "skipped")}  # fmt: skip
    try:
        (scenario,) = (sc for a, sc in load_scenarios(folder=folder).items() if a.split("-")[0] == PLANTER_SLOT)  # fmt: skip
        check_slots(scenario)
        check_review_chain(scenario)
        check_approval_split(s, yaml.safe_load(Path(s["paths"]["site_file"]).read_text()), scenario, strict=True, done=ran)
    except Exception as error:  # a failed check's own sentence (it names steps and items only); any other error by its type: its text may hold a path or a lab.yaml value
        raise StageError(scrub(str(error) if isinstance(error, StageError) else type(error).__name__, "see the planter's scenario", type(error).__name__)) from error  # fmt: skip
    old, new, done = planter_items(ctx), scenario_items(scenario), done_steps(ctx, ctx.planter)
    kept = iter(new)  # ``in`` on an iterator consumes it up to the match: a subsequence test
    if not all(item in kept for item in old):
        raise StageError(f"the new scenario drops or reorders an item of the running one: {old} is not a subsequence of {new}")  # fmt: skip
    for started in (i for i in old if f"go-{i}" in done and f"{i}-done" not in done):  # an item the planter is in the middle of
        if any(new.index(i) < new.index(started) for i in new if i not in old):
            raise StageError(f"an item is inserted before {started}, which the planter has started and not finished: its steps would run first, in the middle of {started}")  # fmt: skip
    try:
        build_private_role_file(folder, role, PLANTER_SLOT, ctx.first_planter)
        check_private(role)  # mode 600 in a mode-700 folder
    except (ValueError, KeyError, OSError) as error:
        raise StageError(f"the planter's role file cannot be built from {folder}: {error!r}") from error
    write_items(ctx, scenario)  # last: a failed build leaves the order as it was
    try:
        tracked = lab_git(ctx.private, "ls-files", "--", "planter/role.md")
    except RuntimeError as error:
        raise StageError(f"git cannot say whether {role} is tracked in {ctx.private}: {error}") from error
    if tracked:
        print(f"ACTION for the lead: {role} is tracked by git in the private repository; run `git rm --cached planter/role.md` there and commit (it holds the planter's scenario)")
    print(f"live-rebuild-role ok: {role} (mode 600), keyed on {ctx.first_planter}; the baseline is unchanged; the item order is {new}. Restart the planter's current agent ({ctx.planter}) so that it mounts the new file; the successor's held F3 batch must be rejected by the stand-in or the lead, and its approach agreed within 1 h (pl-agreed)")


def live_check(ctx: Ctx) -> None:
    """One look at the live acceptance run (run it on a heartbeat of 20 to 30 minutes): release the next planter item if its time has come, print each row, exit 1 if one is definitely FAIL.

    It first hands a successor of the planter the go files of its predecessors (:func:`hand_over`); the rows read every generation's journal (:func:`journal`).
    It waits for nothing, holds no lease, never pauses the lab and posts nothing. It counts only what the lab recorded after ``driver/baseline.json``
    (:func:`take_baseline`; :func:`main` refuses to run without it). At most one go file is written per call (the first of
    :func:`planter_items` once :func:`go_ready` says both student slots have a trial of their own, each later one once the
    previous item's ``<item>-done`` step is in the planter's journal; the go file of CAP and DC holds the problem id given by ``--problem ITEM=P-xxx``, and the
    release waits, with a message that names the flag, until it is given: :func:`go_text`). Then every row of :func:`phase2_rows` is evaluated once and printed as
    PASS, PENDING, or FAIL (it raised :class:`RowFailedError`: it can no longer pass in this run, e.g. a trial of the held F3 batch reached Slurm), and each check of :func:`faults` as PASS or FAIL. Only a row's description, a rule name, an exception's type or the first line of a lab
    text is printed (:func:`scrub`: a line that names a hidden run is replaced by a pointer), never a record. A step that crashes is PENDING (a row, the release)
    or FAIL (a check), by the exception's type. An error of :func:`hand_over` is a FAIL too, whatever its kind (D-197). Run it within 30 minutes of the alert of AL, since
    P3-AL-b reads the times of the nudges and acts of the agents, and dates the cursors it sees past the alert in ``<root>/driver/al_cursor.json`` (written at each check) (:func:`phase3_rows`).

    Raises
    ------
    StageError
        If a check of :func:`faults` fails or :func:`hand_over` failed, after printing everything.
    """
    bad = 0
    try:
        hand_over(ctx)
    except (OSError, StageError) as error:  # a link or pipe in a predecessor's folder, or a lock or go file that cannot be written (no permission, a full disk): the successor would wait for its go file for ever, so a fault (D-197); the rows are still printed
        bad += 1
        text = str(error) if isinstance(error, StageError) else f"{type(error).__name__} in the hand-over (lock or go files)"  # an OSError's text holds a path: the kind only
        print(f"{'FAIL':8}hand over to the planter: {scrub(text, 'see the lab journal; the text names a hidden run')}")
    items, folder = planter_items(ctx), folder_of(ctx, ctx.planter)
    print(f"lab.phase is {ctx.phase} (the acceptance runs are at 2 and 3); the planter's slot is run by {ctx.planter}")
    for n, item in enumerate(items):
        if not (folder / f"go_{item}").exists():
            try:
                ready = folder.is_dir() and go_ready(ctx, items, n)
            except Exception as error:  # a record that is not whole yet: the next heartbeat looks again
                print(f"go_{item}: PENDING ({type(error).__name__} reading the records)")
                break
            try:
                if ready and (text := go_text(ctx, item)) is None:
                    print(f"go_{item}: ready, but it names its problem: run live-check again with --problem {item}=P-xxx")
                    break
                if ready:
                    tell(ctx, ctx.planter, f"go_{item}", text, replace=False)
            except (OSError, StageError) as error:  # a go file that cannot be written: the planter would wait for it for ever, as in the hand-over (D-197)
                bad += 1
                print(f"{'FAIL':8}go_{item}: {type(error).__name__} writing the go file")
                break
            print(f"go_{item}: " + ("released now" if (folder / f"go_{item}").exists() else "not yet" + ("" if folder.is_dir() else " (the planter has not started)")))
            break
    else:
        print(f"every go file is written ({len(items)})")
    for what, ready in acceptance_rows(ctx, items):
        if ready is None:
            print(what)
            continue
        try:
            status = "PASS" if ready() else "PENDING"
        except RowFailedError:  # the row can no longer pass in this run
            bad, status = bad + 1, "FAIL"
        except Exception as error:  # a record being written, or a bug: the kind only, never the text
            status = f"PENDING ({type(error).__name__} reading the records)"
        print(f"{status:8}{what}")
    for name, problem in faults(ctx).items():
        bad += bool(problem)
        print(f"{'FAIL' if problem else 'PASS':8}{name}{' (free memory of this node)' if name == 'memory headroom' else ''}" + (f": {scrub(problem, 'see the lab journal; the text names a hidden run')}" if problem else ""))
    if bad:
        raise StageError(f"{bad} check(s) FAIL")


# fmt: on


# fmt: off
def cleanup(ctx: Ctx) -> None:
    """List what is left and remove only the rehearsal's own: ``serve``, the_lab.api servers, jobs ``thelab-rehearsal--*``, containers and tmux sessions ``rehearsal--*`` (each pane's text saved first to ``driver/panes/``), the sockets folder; the files only with ``--remove-root``, and only a root that this rehearsal's preflight checked (plan Section 6.2). Refuses on a login node other than serve's."""
    if lock_status(ctx.state)[0] == "other_host":
        raise StageError(f"serve runs on another login node ({ctx.state / 'serve.lock'} names it): run cleanup there, where its containers, tmux server and sockets are")  # fmt: skip
    sockets = sockets_of(ctx) or (Path("<sockets>") if ctx.dry_run else None)
    watcher = lease_pid(ctx)  # before ``--remove-root`` removes the pid file
    if record := serve_record(ctx, required=False):
        try:  # winds the agents down; a lab that does not answer within run's 300 s must not keep its jobs and containers alive
            lab_cli(ctx, "stop", check=False)
        except StageError as error:
            print(f"`stop` did not end ({error}); going on")
        run(ctx, ["kill", "-TERM", str(record["pid"])])
        try:
            expect(ctx, "serve ended", lambda: lock_status(ctx.state)[0] != "alive", 3, stop_on_failed=False)
        except StageError:
            if (again := serve_record(ctx, required=False)) and again["pid"] == record["pid"]:
                run(ctx, ["kill", "-KILL", str(record["pid"])])
    for pid in server_pids(sockets) if sockets else []:
        run(ctx, ["kill", "-TERM", str(pid)])

    def sweep(kind: str, items: list[tuple[str, str]], prefix: str, remove: list[str]) -> None:
        """Print each ``(id to remove it by, name)``; run ``remove + [id]`` for those whose name starts with ``prefix``."""
        for key, name in items:
            print(f"{kind} {name}: " + ("ours" if name.startswith(prefix) else "not ours, left alone"))
            if name.startswith(prefix):
                run(ctx, [*remove, key], env=ctx.podman_env if remove[0] == "podman-hpc" else None)

    sweep("job", [(j[0], j[1]) for j in jobs(ctx, "")], JOBS, ["scancel"])
    # Containers before tmux: ending a pane does not end its container (plan 6.2).
    sweep("container", [(n, n) for n in containers(ctx)], f"{INSTANCE}--", ["podman-hpc", "rm", "--force", "--time", "10"])
    if sockets and ((sockets / "tmux.sock").exists() or ctx.dry_run):
        sessions = run(ctx, ["tmux", "-S", f"{sockets}/tmux.sock", "list-sessions", "-F", "#{session_name}"], check=False).split()
        for name in (n for n in sessions if n.startswith(f"{INSTANCE}--")):  # serve logs only to its pane: keep each pane's text for the diagnosis
            text = run(ctx, ["tmux", "-S", f"{sockets}/tmux.sock", "capture-pane", "-p", "-S", "-", "-t", f"={name}"], check=False)
            if not ctx.dry_run:
                (ctx.root / "driver" / "panes").mkdir(mode=0o700, parents=True, exist_ok=True)
                (ctx.root / "driver" / "panes" / f"{name}.{utc_now()}.txt").write_text(text)
        sweep("tmux session", [(f"={n}", n) for n in sessions], f"{INSTANCE}--", ["tmux", "-S", f"{sockets}/tmux.sock", "kill-session", "-t"])
    if sockets and re.fullmatch(r"/tmp/ar-[0-9a-f]{16}", str(sockets)) and not ctx.dry_run:
        shutil.rmtree(sockets, ignore_errors=True)
    if ctx.remove_root and not ctx.dry_run:
        if not marked(ctx, "preflight"):  # preflight checked this root: new or empty, and clear of every real folder
            raise StageError(f"{ctx.root} has no {ctx.root / 'driver' / 'preflight.json'}: it is not a root this rehearsal made; remove it by hand after checking")  # fmt: skip
        shutil.rmtree(ctx.root)
        print(f"removed {ctx.root} (it held a copy of the hidden case set)")
    if watcher and watcher != os.getpid():  # the lease's own cleanup is the end of the lease
        run(ctx, ["kill", "-TERM", str(watcher)])
    if not ctx.dry_run:
        (ctx.root / "driver" / "lease.pid").unlink(missing_ok=True)
    print("cleanup done")
# fmt: on


def lease_pid(ctx: Ctx) -> int | None:
    """The pid in ``driver/lease.pid`` if that process is a lease of this root (checked against ``/proc/<pid>/cmdline``), else None."""
    try:
        pid = int((ctx.root / "driver" / "lease.pid").read_text())
        words = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
    except (OSError, ValueError):
        return None
    return pid if {b"lease", str(ctx.root).encode()} <= set(words) else None


def launch_lease(ctx: Ctx) -> None:
    """Start :func:`lease` as a detached process (``setsid``: its own session and process group, so that nothing that ends this driver ends it) and write its pid to ``driver/lease.pid``."""
    with (ctx.root / "driver" / "lease.log").open("a") as log:
        child = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "lease", "--root", str(ctx.root), "--source", str(ctx.source)], stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)  # fmt: skip
    (ctx.root / "driver" / "lease.pid").write_text(f"{child.pid}\n")


def extend_lease(ctx: Ctx, *, new: bool = False) -> None:
    """Move the lease's deadline to :data:`LEASE_HOURS` from now (atomically: the lease may read the file at any moment); with ``new`` also when there is no deadline yet; never in a dry run."""
    path = ctx.root / "driver" / "deadline.json"
    if not ctx.dry_run and (new or path.exists()):
        due = time.time() + LEASE_HOURS * 3600
        write_durable(path, json.dumps({"deadline": due, "utc": time.strftime("%Y-%m-%d %H:%M", time.gmtime(due))}), 0o600)  # fmt: skip


def lease(ctx: Ctx) -> None:
    """The harness's dead-man's switch (D-160): sleep until the time in ``driver/deadline.json``, then run :func:`cleanup` (without ``--remove-root``).

    Every stage after ``prepare`` starts it if it is not running (:func:`main`), detached, with its pid in ``driver/lease.pid``.
    The deadline moves to :data:`LEASE_HOURS` after the start of each stage and after each wait of a stage that succeeded
    (:func:`expect`), so the lease ends only a lab that makes no progress. The lease reads the deadline again at every look
    (a file it cannot read now is tried again at the next look) and stops, doing nothing, when ``lease.pid`` no longer names it
    (``cleanup`` ended it) or the lab's folder is gone.
    Ref: the same idea as a job's time limit, e.g. SchedMD, ``sbatch --time``, https://slurm.schedmd.com/sbatch.html.
    """
    pid, deadline = (
        ctx.root / "driver" / "lease.pid",
        ctx.root / "driver" / "deadline.json",
    )
    ours = lambda: pid.exists() and pid.read_text().strip() == str(os.getpid())  # noqa: E731
    while True:
        if not (ctx.private.is_dir() and deadline.exists()):
            return print("lease: the lab is gone; stopping", flush=True)
        try:
            left = json.loads(deadline.read_text())["deadline"] - time.time()
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
        ) as problem:  # unreadable at this moment: look again at the next wake
            print(
                f"lease: the deadline file could not be read ({type(problem).__name__}); trying again",
                flush=True,
            )
            left = LEASE_POLL_S
        if left <= 0:
            break
        time.sleep(min(left, LEASE_POLL_S))
        if not ours():
            return print("lease: ended by cleanup; stopping", flush=True)
    if not ours():  # one started by hand, or one whose pid file was never written, must not clean up at once
        return print(
            "lease: lease.pid does not name this process; stopping", flush=True
        )
    print("lease: the deadline passed; running cleanup", flush=True)
    cleanup(ctx)


def scrub(text: str, pointer: str, empty: str = "") -> str:
    """The first line of ``text`` (150 characters, shown for Slack), or ``pointer`` if a hidden run id is anywhere in it: the one filter of what a driver prints or posts from an error."""
    if HIDDEN_ID.search(text):
        return pointer
    return show(text.splitlines()[0][:150] if text.strip() else empty, "slack")


def abort(ctx: Ctx, stage: str, error: BaseException) -> None:
    """A stage failed after ``start``: pause the lab with its own ``pause --hold-queue``, write ``driver/<stage>.failed.json``, and post one Slack message if ``--alert-private`` is given.

    The pause ends every session and holds the job queue but keeps every record for the diagnosis, and a rerun of the stage
    first calls ``resume`` if this pause was the driver's own (:func:`main`), so a pause, unlike a teardown, keeps "rerun goes
    on from where it stopped". The marker records the pause's identity (``pause_since``, the ``since`` of ``state/pause.json``),
    so that a rerun ends only that pause and never a later one of the owner, the usage rule or the stall rule. A lab that is
    paused already keeps its pause and its cause: the marker says ``paused: false``, so a rerun does not end it. A pause that
    fails (``serve`` is gone) is reported, not raised: the lease still ends the lab. The Slack message is the one place
    that could carry hidden material, so it holds the stage name, the first line of the error after ``show`` (a line that names a
    hidden run is replaced by a pointer to the marker) and the lease's deadline, nothing else. A failed post is
    printed, never raised, and never shows the webhook.
    """
    text = str(error) or type(error).__name__
    paused, state, pause_since = True, "paused", None
    try:
        if existing := read_pause(
            ctx.state
        ):  # not ours to end, and its cause must stay
            paused, state = (
                False,
                f"already paused ({existing.cause}); the driver left it",
            )
        else:
            lab_cli(ctx, "pause", "--hold-queue")
            if (ours := read_pause(ctx.state)) is None:
                raise RuntimeError("the pause left no state/pause.json")
            pause_since = ours.since
    except (StageError, RuntimeError, OSError, ValueError) as problem:
        paused, state = False, "NOT paused (the pause failed)"
        print(f"the lab could not be paused: {problem}", file=sys.stderr)
    marker(
        ctx,
        f"{stage}.failed",
        error=text[:2000],
        paused=paused,
        pause_since=pause_since,
    )
    if not ctx.alert_private:
        return
    first = scrub(
        text,
        f"see {ctx.root / 'driver' / (stage + '.failed.json')}",
        type(error).__name__,
    )
    when = time.strftime("%Y-%m-%d %H:%M", time.gmtime(json.loads((ctx.root / "driver" / "deadline.json").read_text())["deadline"]))  # fmt: skip
    message = f"[rehearsal] {stage} FAILED: {first}; the lab is {state}; it is cleaned up at {when} UTC unless a stage is run again."  # fmt: skip
    try:  # the one place a rehearsal may ping, and only when the owner names the test lab's folder
        hook = (
            check_private(
                ctx.alert_private / "secrets" / "slack_webhook", root=ctx.alert_private
            )
            .read_text()
            .strip()
        )
        if not SECRET_URL.match(hook):
            raise ValueError("not an https URL")
        reply = httpx.post(
            hook,
            json=slack_payload(message),
            headers={"User-Agent": "generic-client"},
            timeout=10,
        )
        if reply.status_code != 200 or reply.text.strip() != "ok":
            raise RuntimeError(f"Slack answered {reply.status_code}")
    except (
        OSError,
        ValueError,
        RuntimeError,
        httpx.HTTPError,
        httpx.InvalidURL,
    ) as problem:  # never the webhook: only the kind of error
        print(
            f"the Slack alert was not sent ({type(problem).__name__})", file=sys.stderr
        )


STAGES = {
    "preflight": preflight,
    "prepare": prepare,
    "start": start,
    "flow": flow,
    "recover": recover,
    "site": site,
    "digest": digest,
    "restore": restore,
    "phase2": phase2,
    "phase3": phase2,  # the same stage at lab.phase 3: ``acceptance_rows`` give it the rows of Phase 3
    "live-prepare": live_prepare,
    "live-check": live_check,
    "live-rebuild-role": live_rebuild_role,
    "cleanup": cleanup,
    "lease": lease,
}
NO_LEASE_STAGES = (
    "preflight",
    "prepare",
    "cleanup",
    "lease",
    "live-prepare",
    "live-check",
    "live-rebuild-role",
)  # these neither start the lease nor move its deadline, nor pause the lab on failure, nor resume it on a rerun (``start`` has no lab to pause yet)


def reason(ctx: Ctx, error: BaseException) -> str:
    """What a stage prints when it ends: the message of ``error``; for the live stages, which print on the lead's screen from a lab with hidden material, only the message of a :class:`StageError` (the driver's own) and for any other error its type."""
    return (
        str(error)
        if not ctx.live or isinstance(error, StageError)
        else type(error).__name__
    )


def terminate(signum: int, frame: object) -> None:
    """SIGTERM handler of :func:`main`: end the stage like Ctrl-C, so that :func:`abort` runs."""
    raise KeyboardInterrupt("SIGTERM")


def main(argv: list[str] | None = None) -> None:
    """Run one stage: skip it if finished, stop if the stage before it has not finished, mark it when it ends."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("stage", choices=STAGES)
    parser.add_argument(
        "--root",
        type=Path,
        required=True,
        help="<scratch>/rehearsal: everything the rehearsal writes goes here",
    )
    parser.add_argument(
        "--source",
        type=Path,
        required=True,
        help="the test lab's private repository (read once, by git clone)",
    )
    parser.add_argument(
        "--probe",
        action="store_true",
        help="prepare: case 3 with the fake probe session (needs usage.probe_command)",
    )
    parser.add_argument(
        "--digest-minutes",
        type=int,
        default=90,
        help="prepare: digest.time is this long after now",
    )
    parser.add_argument(
        "--backup-minutes",
        type=int,
        default=120,
        help="prepare: backup.time is this long after now",
    )
    parser.add_argument(
        "--phase",
        type=int,
        choices=(1, 2, 3),
        default=1,
        help="prepare: the lab's phase; 2 or 3 writes the settings of that phase (the other stages read it from the instance)",
    )
    parser.add_argument(
        "--private-scenarios",
        type=Path,
        help="prepare --phase 2: a folder outside the public repository with the scenarios of the planter's slot and of private checkers (lab_manager.scripted); read only when given",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the external commands, run none, skip waits and checks",
    )
    parser.add_argument(
        "--alert-private",
        type=Path,
        help="the test lab's private repository: a failed stage posts one message to its secrets/slack_webhook (never given by tests or CI)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="live-prepare: take a new baseline although driver/baseline.json exists (live-check then counts only what comes after the new one)",
    )
    parser.add_argument(
        "--problem",
        action="append",
        default=[],
        metavar="ITEM=P-xxx",
        help="phase3, live-check: the problem the lead opened for an item whose go file names it (CAP, DC; AP uses the planter's main problem); the go file is written only with it",
    )
    parser.add_argument(
        "--remove-root",
        action="store_true",
        help="cleanup: also remove --root (after the findings are written)",
    )
    args = parser.parse_args(argv)
    if args.stage.startswith("live-") and (
        args.dry_run
        or args.probe
        or args.phase != 1
        or args.private_scenarios
        or args.alert_private
    ):
        parser.error(
            "live-prepare, live-check and live-rebuild-role take only --root (the lead's driver folder) and --source (the live lab's private repository)"
        )
    problems = dict(
        p.split("=", 1)
        for p in args.problem
        if re.fullmatch(rf"(?:{'|'.join(PROBLEM_ITEMS)})=P-[0-9]+", p)
    )
    if len(problems) != len(args.problem) or (
        problems and args.stage not in ("phase3", "live-check")
    ):
        parser.error(
            f"--problem takes {' or '.join(PROBLEM_ITEMS)}=P-xxx, once each, and only for `phase3` and `live-check`"
        )
    problems = problems or (REHEARSAL_PROBLEMS if args.stage == "phase3" else {})
    if args.force and args.stage != "live-prepare":
        parser.error("--force belongs to `live-prepare`")
    if args.private_scenarios and (args.stage != "prepare" or args.phase < 2):
        parser.error(
            "--private-scenarios belongs to `prepare --phase 2` and `--phase 3`"
        )
    ctx = Ctx(args.root.resolve(), args.source.resolve(), args.dry_run, args.probe, args.digest_minutes, args.backup_minutes, remove_root=args.remove_root, alert_private=args.alert_private and args.alert_private.resolve(), phase=args.phase, live=args.stage.startswith("live-"), force=args.force, private_scenarios=args.private_scenarios and args.private_scenarios.resolve(), problems=problems)  # fmt: skip
    stage, before = args.stage, PREDECESSOR.get(args.stage)
    if ctx.live:  # a damaged file ends the stage with a plain message and exit 2 (1 is a FAIL): never a traceback or the file's content

        def refuse(what: str) -> None:
            print(f"{stage}: {what}", file=sys.stderr)
            sys.exit(2)

        try:
            if not isinstance(raw(ctx.private), dict):
                refuse("lab.yaml is not a mapping")
        except (OSError, ValueError, yaml.YAMLError) as error:
            refuse(f"lab.yaml cannot be read ({type(error).__name__})")
        if stage in ("live-check", "live-rebuild-role"):
            try:
                ctx.baseline = marked(ctx, "baseline")
            except (OSError, ValueError) as error:
                refuse(
                    f"{ctx.root / 'driver' / 'baseline.json'} cannot be read ({type(error).__name__}): run live-prepare --force"
                )
            if ctx.baseline is None:
                refuse(
                    f"no {ctx.root / 'driver' / 'baseline.json'}: run live-prepare (last, with serve stopped, before it starts again at phase 2) first"
                )
            if not isinstance(ctx.baseline, dict) or BASELINE_KEYS - set(ctx.baseline):
                refuse(
                    f"{ctx.root / 'driver' / 'baseline.json'} is damaged (it lacks a key): run live-prepare --force"
                )
    failed = ctx.root / "driver" / f"{stage}.failed.json"
    try:
        if (ctx.private / "lab.yaml").exists() and stage not in ("prepare", "cleanup"):
            ctx.phase = raw(ctx.private)["lab"].get(
                "phase", 1
            )  # the instance says its phase
        if STAGE_PHASE.get(stage, ctx.phase) != ctx.phase:
            raise StageError(
                f"`{stage}` is a Phase {STAGE_PHASE[stage]} stage; this instance is at phase {ctx.phase}"
            )
        if stage != "cleanup" and marked(ctx, stage):
            print(f"{stage}: already done ({ctx.root / 'driver' / (stage + '.json')})")
            return
        if before and not marked(ctx, before) and not ctx.dry_run:
            raise StageError(
                f"run `{before}` first (no {ctx.root / 'driver' / (before + '.json')})"
            )
        if stage not in NO_LEASE_STAGES and not ctx.dry_run:
            extend_lease(ctx, new=True)  # three hours from now
            if not lease_pid(
                ctx
            ):  # the dead-man's switch before the stage: a failed stage must not leave a lab with no end
                launch_lease(ctx)
            if failed.exists():  # a rerun after a failure
                mark, pause = json.loads(failed.read_text()), read_pause(ctx.state)
                if mark.get("paused") and (pause is None or pause.since != mark.get("pause_since")):  # fmt: skip
                    failed.unlink()  # a pause of someone else (or none) is not the driver's to end
                    print(f"rerun of {stage}: the driver's pause has already ended; nothing to resume")  # fmt: skip
                elif mark.get("paused") and serve_record(ctx, required=False):
                    lab_cli(
                        ctx, "resume"
                    )  # the driver's own pause, and a lab manager to end it
                    failed.unlink()
                else:  # the marker stays, so that a later rerun still knows the pause is the driver's
                    print(f"rerun of {stage}: not resuming, because the failed run did not pause the lab itself or no lab manager runs now; the stage goes on from the records")  # fmt: skip
    except (
        StageError,
        LockHeld,
        FileNotFoundError,
    ) as error:  # a missing file means an earlier stage has not run
        sys.exit(f"rehearsal {stage}: {reason(ctx, error)}")
    previous = signal.signal(
        signal.SIGTERM, signal.SIG_DFL if stage == "lease" else terminate
    )  # a driver killed by its caller pauses the lab like any failure; ending the lease is its end
    try:
        if stage not in NO_LEASE_STAGES:
            check_failed(ctx)  # before the stage acts, not only at its first wait
        info = STAGES[stage](ctx) or {}
        if (
            stage not in ("cleanup", "lease") and not ctx.live
        ):  # the live stages are rerun on purpose
            marker(ctx, stage, **info)
            if not ctx.dry_run:
                failed.unlink(
                    missing_ok=True
                )  # the rerun went through: the marker is no longer needed
    except BaseException as error:  # a StageError, any other error, Ctrl-C or SIGTERM
        if stage not in (*NO_LEASE_STAGES, "start") and not ctx.dry_run:
            abort(ctx, stage, error)
        if isinstance(error, (StageError, LockHeld, FileNotFoundError)) or (
            ctx.live and isinstance(error, Exception)
        ):
            sys.exit(f"rehearsal {stage}: {reason(ctx, error)}")
        raise
    finally:
        signal.signal(signal.SIGTERM, previous)


if __name__ == "__main__":
    main()
