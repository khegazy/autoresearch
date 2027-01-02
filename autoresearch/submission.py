"""Submission of trials (work package 9b): gates, budgets, caps, approvals, cancellation, the batch jobs and scoring.

One class, :class:`Submission`, holds everything that happens between an agent's
``submit_trial`` and a trial's final state, following interface specification Sections 4, 5.3
and 7 and 9 ("Submission without double counting"). Read it top to bottom:

1. **Tools.** :meth:`Submission.submit_trial` runs the gates of Section 5.3 in order and
   :meth:`Submission.cancel_trial` cancels a trial in any cancellable state. Both are blocking
   functions served by :mod:`autoresearch.lab_tools` under one lock, like every other writer;
   gate 3's container step (:meth:`Submission.prepare_submit`) runs before the lock is taken.
2. **One path for every run.** :meth:`Submission.add_batch` is the only place trials come into
   being, for an agent's ``submit_trial``, for a kind the lab launches itself (the scorer's
   hidden runs) and for the automatic retry of a lab fault: run records through
   :func:`autoresearch.scoring.create_run`, trials of one commit and template packed into batches
   of ``gpus_per_node`` (also across calls), every trial ``pending``.
3. **The step.** :meth:`Submission.step` (run every few seconds under the same lock) follows the
   the_lab.api experiments and the trial folders to each trial's final state (Section 4.2),
   retries lab faults, applies the professor's approvals (Section 7), moves ``pending`` batches
   to ``approved`` when no hold remains (gate 10), creates their experiments, and starts or
   collects the one scorer child, and, if ``lab.yaml`` has a ``wandb`` block, at fixed times uploads
   the numbers of finished visible trials to Weights & Biases (:meth:`Submission.upload`). It runs no
   Slurm command: the patched the_lab.api does, and the lab only reads its experiments. Files a trial wrote and scoring are read in child
   processes that ``serve`` kills (:mod:`autoresearch.rread`), so a stalled file system cannot
   stop the step loop.

Where the state lives: a trial's state is its last ``trial.state`` event in
``state/events.jsonl`` and nothing else. ``state/runs/<id>/run.json`` is the run's inputs,
written once; ``result.json`` holds facts. The counters of Section 2.5 are computed in memory
from them at start (:meth:`Submission.load`); no counter file exists. Money is an integer number
of milli-node-hours everywhere (spec Sec. 3.4).

Extension points, marked ``EXTENSION`` in the code, are refused or left out as the specification
says: Phase 2 kinds (``skeptic_rerun``, ``review_test``), gates 5, 6 and 8, the review of a
scored trial, and the scoring of hidden kinds (a candidate's private evaluator and references).
``docs/notes/plans/wp9b_part2.md`` lists them.
"""

from __future__ import annotations

import fnmatch
import functools
import hashlib
import importlib.util
import json
import logging
import math
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import threading
import time
from collections import defaultdict
from collections.abc import Callable, Collection
from datetime import UTC, datetime, timedelta
from datetime import time as day_time
from decimal import Decimal
from fractions import Fraction
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Annotated, Any, Literal

import httpx
import yaml
from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_validator,
)

from autoresearch import rread, scoring
from autoresearch.agent import AbsPath, check_private
from autoresearch.backup import _zone
from autoresearch.control import queue_held
from autoresearch.durable import JsonlLog, read_jsonl, read_settled
from autoresearch.git_fetch import FetchRefused, check_tree, lab_git, tree_entries
from autoresearch.lab_tools import Refusal, Tool
from autoresearch.pings import emit
from autoresearch.proxy import Agent
from autoresearch.records import (
    BUDGET_NEEDED,
    HUMAN,
    REPORTED_ATTEMPTS,
    Alert,
    Approach,
    ApprovalRequest,
    Assignment,
    Candidate,
    Commit,
    Decision,
    Finding,
    IdeaCard,
    Meeting,
    Move,
    PoolExtension,
    Problem,
    Record,
    Report,
    RunRecord,
    RunResult,
    Strict,
    Subject,
    Time,
    WhatIfJob,
    append_decision,
    approach_ends,
    batch_change,
    canonical_sha256,
    current_mark,
    find_record,
    finished_problems,
    ident,
    list_records,
    next_state_id,
    numeric_order,
    once,
    read_decisions,
    read_record,
    read_state_json,
    record_sha256,
    waiting_spans,
    write_state_json,
)
from autoresearch.scoring import create_run
from autoresearch.sealed import read_sealed
from autoresearch.trial import (
    RUN_PREFIX,
    build_script,
    check_overrides,
    override_arg,
    parse_override,
    podman_env,
    utc_now,
    write_durable,
)

if (
    TYPE_CHECKING
):  # ``library`` and ``checkers`` import ``trial_tools``, which imports this module
    from autoresearch.checkers import Checkers
    from autoresearch.library import Library
    from autoresearch.pulls import Pulls

logger = logging.getLogger(__name__)
warn_once = functools.cache(
    logger.warning
)  # the same message, with the same arguments, is logged once per process

# podman-run's memory flags as one word: ``--memory``, ``--memory-swap``, ``--memory-reservation``,
# ``--memory-swappiness``, ``--kernel-memory`` (``--flag=x`` or ``--flag`` then ``x``) and ``-m``
# (also ``-m4g``), and the out-of-memory killer's ``--oom-kill-disable`` and ``--oom-score-adj``: the
# killer is what enforces ``srun --mem`` (trial.WEAKENING_FLAG also refuses these two later).
MEMORY_FLAG = re.compile(
    r"(--(kernel-)?memory(-swap|-reservation|-swappiness)?(=|$)|--oom-(kill-disable|score-adj)(=|$)|-m)"
)

# ---------------------------------------------------------------------------------------
# Configuration: the keys of lab.yaml and the site file that this package reads (Sec. 2.2, 2.3)
# ---------------------------------------------------------------------------------------


def milli(node_hours: float | str) -> int:
    """Convert node-hours to whole milli-node-hours, exactly (``0.5`` is 500, ``0.0004`` is refused)."""
    value = Decimal(str(node_hours)) * 1000
    if value != value.to_integral_value() or value < 0:
        raise ValueError(
            f"{node_hours} node-hours is not a whole number of milli-node-hours"
        )
    return int(value)


Milli = Annotated[int, BeforeValidator(milli)]


class Keys(BaseModel):
    """Only the keys this package reads; the configuration package's full models replace them."""

    model_config = ConfigDict(extra="ignore", frozen=True)


class Template(Keys):
    """``templates.<name>`` of ``lab.yaml`` (Sec. 2.3).

    ``config`` (optional) is the path, in the project, of the primary Hydra file (for example ``poisson1d/conf/config.yaml``). Set it
    only for a template whose configuration is YAML alone: the config check then composes that file at a trial's commit to know a key
    that no override sets (D-211). A configuration built in Python (``ConfigStore``) cannot be composed, so leave it ``null``. The check at load (is Hydra importable?) uses the Python that runs ``serve``, while the child runs the lab's Python with ``-I``; both are the lab's environment. Only
    ``.yaml`` is allowed: Hydra 1.3 looks for ``name.yaml`` and reads ``.yml`` only in its 1.1 compatibility mode.
    """

    entry: list[str]
    image: str
    overridable: list[str]
    seed_key: str
    steps_key: str
    max_steps: int = Field(ge=1)
    seconds_per_step: float = Field(
        gt=0
    )  # null (not measured yet) is refused: the lab does not start
    walltime_margin: float = Field(0.5, ge=0)
    outputs: dict[str, Any]
    data: list[AbsPath] = []
    config: str | None = None

    @field_validator("config")
    @classmethod
    def config_stays_in_the_project(cls, config: str | None) -> str | None:
        """Refuse a ``config`` that is not a ``.yaml`` path of plain characters with a folder, below the project (the style of the ``workdir`` check, :func:`autoresearch.trial.write_inputs`), and one that the lab's Python could not compose (no Hydra)."""
        if config is not None and (
            not re.fullmatch(r"[A-Za-z0-9._/-]+\.yaml", config)
            or "/" not in config
            or config.startswith("/")
            or ".." in config.split("/")
        ):
            raise ValueError(
                f"config must be a .yaml path with a folder, below the project, got {config!r}"
            )
        if config is not None and importlib.util.find_spec("hydra") is None:
            raise ValueError(
                "config is set but the lab's Python has no Hydra: run `uv sync` in the autoresearch repository, then start the lab again"
            )
        return config

    @field_validator("outputs")
    @classmethod
    def max_bytes_is_a_count(cls, outputs: dict[str, Any]) -> dict[str, Any]:
        """Refuse a bad ``outputs.max_bytes`` when the lab loads, not at every submission (the trial's own check is :func:`autoresearch.trial.write_inputs`)."""
        value = outputs.get("max_bytes", 1)
        if type(value) is not int or value < 1:
            raise ValueError(
                f"outputs.max_bytes must be an integer >= 1, got {value!r}"
            )
        return outputs


# The template's keys that can change a visible score: what the trial runs and is given, and what it must leave.
# A run record hashes only these (``template_sha256``), so re-measuring ``seconds_per_step`` or widening
# ``overridable`` does not split a configuration on the experiment pages (Q-UI-16, D-073 review).
SCORED_TEMPLATE_KEYS = frozenset(
    {"entry", "image", "seed_key", "steps_key", "outputs", "data"}
)


class PoolSize(Keys):
    """``{node_hours, trials, days}`` of a problem pool (``node_hours`` in milli-node-hours)."""

    node_hours: Milli
    trials: int = Field(ge=0)
    days: int = Field(ge=0)


class ApprovalLimits(Keys):
    """``budget.approval``: above these reserved sizes the professor approves (gate 9)."""

    per_trial: Milli
    per_batch: Milli
    per_student: Milli


class ProblemPools(Keys):
    """``budget.problem``: the default pool of a new problem and the ceiling beyond which only the professor extends it."""

    default: PoolSize
    ceiling: PoolSize
    full_evals: int = Field(10, ge=1)  # candidates a problem may nominate (Sec. 2.3)


class Budgets(Keys):
    """``budget`` of ``lab.yaml`` (Sec. 2.3): the keys gates 7 and 9 read."""

    approval: ApprovalLimits
    problem: ProblemPools
    project: dict[str, Milli]
    lab_checks: Milli
    review: Milli
    professor_share_cut: float = Field(
        0.25, ge=0, le=1
    )  # from phase 3: a larger cut of the professor's share is a direction change (spec Sec. 2.3, 5.2)
    cross_problem_refund_share: float = Field(
        0.25, ge=0, le=1
    )  # from phase 3: the share of an approach's charge credited back when its candidate is accepted on another problem (spec Sec. 2.3, R5-24; ``FlowTools.credit_refunds``)


class LabIds(Keys):
    """``lab``: the instance name, its site and the phase."""

    instance: str
    site: str
    phase: int = 1


class WorkingEvaluator(Keys):
    """``project.working_evaluator``: the visible evaluation code, pinned."""

    path: str
    commit: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]

    @property
    def scope(self) -> str:
        """The file or folder a fault report's patch may change: the evaluator's folder, or its one file when it sits at the repository root."""
        folder = PurePosixPath(self.path).parent.as_posix()
        return self.path if folder == "." else folder


class ProjectKeys(Keys):
    """``project``: the keys submission reads."""

    working_evaluator: WorkingEvaluator

    protected_files: list[str] = []
    test_paths: list[
        str
    ] = []  # Phase 2: globs of the project's test files; a reviewer's ``lab_state`` lists those at the head of its range (spec Sec. 2.3, 5.5.1)
    main_branch: str = "main"
    case_set: str  # PROPOSED: the spec's run record has a case set and no key names it
    private_evaluator: str = "evaluator/full_eval.py"  # PROPOSED: the hidden kinds' evaluator file, below the private repository (spec Sec. 1.2 puts the code in ``evaluator/``)

    @field_validator("main_branch")
    @classmethod
    def _is_a_branch_name(cls, name: str) -> str:
        """Refuse a name that git would not take as a branch (``git check-ref-format --branch``): it is spelled into ``refs/heads/<name>`` and into git's input lists."""
        try:  # from ``/``: ``@{-1}`` is not read against the current folder's repository
            valid = bool(name) and subprocess.run(["git", "check-ref-format", "--branch", name], capture_output=True, text=True, cwd="/").stdout.strip() == name  # noqa: S603, S607  # fmt: skip
        except OSError as error:  # git is not installed
            raise ValueError(
                f"main_branch {name!r} could not be checked: {error}"
            ) from error
        if not valid:
            raise ValueError(f"main_branch {name!r} is not a valid git branch name")
        return name

    @property
    def main_ref(self) -> str:
        """The lab's ``main`` ref, ``refs/heads/<main_branch>``: the one place it is spelled (the base of pull requests and the owner's own code, D-179)."""
        return f"refs/heads/{self.main_branch}"


class Limits(Keys):
    """``students.max_jobs`` and ``jobs.total_max`` (Sec. 2.3)."""

    max_jobs: int = Field(2, ge=1)
    total_max: int | None = Field(
        4, ge=1
    )  # spec Sec. 2.3: 4 during the build; null lifts it only when written


class CheckerLimits(Keys):
    """``checkers.<role>``: what one assignment of a skeptic, reviewer or investigator may use (spec Sec. 2.3, 5.5.1)."""

    max_tool_calls: int = Field(ge=1)
    max_minutes: float = Field(gt=0, allow_inf_nan=False)


class ReviewerLimits(CheckerLimits):
    """``checkers.reviewer``: the limits, and the two settings of the review rules (Q-REVIEW-1)."""

    config_paths: list[str] = Field(default_factory=list, description="Glob patterns of configuration files (only .yaml and .yml files count): a commit that changes only these skips the early review and its hold, like a minor change without the line cap; the review at a report still covers it. Empty: no file counts.")  # fmt: skip
    minor_max_lines: int = Field(20, ge=0, description="The most lines (added plus deleted, configuration files included; a binary file, or a changed line of more than 200 bytes, fails the cap) that a batch flagged ``minor`` may add to the covered ancestor with the smallest change.")  # fmt: skip


class CheckersConfig(Keys):
    """``checkers`` (Phase 2): the limits of each checker role. PROVISIONAL guesses, to be set from package Z's rehearsal."""

    skeptic: CheckerLimits = CheckerLimits(max_tool_calls=150, max_minutes=60)
    reviewer: ReviewerLimits = ReviewerLimits(max_tool_calls=200, max_minutes=90)
    investigator: CheckerLimits = CheckerLimits(max_tool_calls=200, max_minutes=120)


class Communication(Keys):
    """``communication`` (Sec. 2.3): the limits on what agents say."""

    max_open_requests: int = Field(3, ge=1)
    message_max_chars: int = Field(4000, ge=1)
    objection_turns: int = Field(2, ge=1)
    handoff_max_chars: int = Field(
        12000, ge=1
    )  # PROPOSED (spec R5-31, D-050): all fields of a problem's handoff note together
    claim_max_chars: int = Field(
        240, ge=1
    )  # from phase 2: a key finding's claim (spec Sec. 2.3)
    key_finding_response_hours: float = Field(
        24, gt=0, allow_inf_nan=False
    )  # from phase 2: the seal deadline of the responses to a key finding
    position_deadline_hours: float = Field(
        12, gt=0, allow_inf_nan=False
    )  # from phase 3: the seal deadline of a meeting round's positions (D-226)
    request_max_words: int = Field(
        200, ge=1
    )  # from phase 3: the most words in a request form, its text and fields together (spec Sec. 2.3, Plan L426)
    postdoc_batch_minutes: float = Field(
        60, ge=0, le=1440, allow_inf_nan=False
    )  # from phase 3: an idle postdoc is woken for ordinary student requests at most this often; 0 wakes it for each, at most a day (1440) (spec Sec. 2.3, Plan L428; ``Control.wake``)


class Allowances(Keys):
    """``allowances`` (Sec. 2.3): per student and problem, the key findings (phase 2, C-17) and the requests (phase 3, Plan L427) the postdoc may judge unwarranted before a new one is posted as ordinary or held; per student and key finding, the questions it may ask. From phase 3, ``meetings_per_student`` is the most meetings a student may call on one problem (D-226)."""

    unwarranted_requests: int = Field(3, ge=0)
    unwarranted_key_findings: int = Field(3, ge=0)
    questions_per_finding: int = Field(2, ge=1)
    meetings_per_student: int = Field(2, ge=0)


class Rounds(Keys):
    """``rounds`` (Sec. 2.3, phase 3): a request closes after ``per_request`` rounds (a round is a student's message and the postdoc's reply); each extension the owner approves adds that many, at most ``max_extensions`` times (C-45). From phase 3, ``meeting_max`` is the most rounds of one meeting, counting the first (C-45)."""

    per_request: int = Field(4, ge=1)
    max_extensions: int = Field(2, ge=0)
    meeting_max: int = Field(3, ge=1)


class PrimaryScore(Keys):
    """``acceptance.primary_score``: the score of Eq. (1), positive and lower is better (C-10)."""

    name: str
    lower_is_better: Literal[True] = True
    positive: Literal[True] = True


DELTA_MIN = 1e-3  # Q-TEST-4 (answered.md): the finest rounding step of the scores agents see (log units); a smaller delta would let the rounded score reveal the unrounded one


class Acceptance(Keys):
    """``acceptance`` (Sec. 2.3). ``delta`` is null until the baseline's spread is measured, else at least :data:`DELTA_MIN`; it is also the rounding step of the scores agents see."""

    primary_score: PrimaryScore
    delta: float | None = Field(None, ge=DELTA_MIN)
    alpha: float = Field(0.05, gt=0, lt=1)
    seeds: int = Field(10, ge=2)
    key_finding_se_multiple: float = Field(
        2, gt=0, allow_inf_nan=False
    )  # from phase 2: the automatic key finding's margin is max(delta, this x the standard error of the difference of two k-seed means), log units (C-48)


class Ranking(Keys):
    """``ranking.keys`` (Sec. 2.3): candidates are ordered by these in turn. Never shown to agents."""

    keys: list[Literal["full_rounded", "working_mean", "nominated_at"]] = [
        "full_rounded",
        "working_mean",
    ]


class Packing(Keys):
    """``packing.wait_minutes``: how long a part-filled batch waits for trials of the same commit and template (Sec. 2.3)."""

    wait_minutes: int = Field(5, ge=0)


class NoiseRun(Keys):
    """``evaluation.noise_run`` (spec Sec. 2.3): the template and step count of a problem's ``noise`` and ``planted`` runs."""

    template: str
    steps: int = Field(ge=1)


class RefinementLimits(Keys):
    """``refinement`` (spec Sec. 2.3): the limits of a refinement's rounds; read from Phase 2 for the baseline's start refinement, from Phase 3 for every refinement (D-228)."""

    max_rounds: int = Field(3, ge=1)
    budget_share: float = Field(0.2, gt=0, le=1)


class AblationLimits(Keys):
    """``ablation`` (spec Sec. 2.3): an ablation ends after this many rounds (from phase 3, D-228)."""

    max_rounds: int = Field(2, ge=1)


class Evaluation(Keys):
    """``evaluation.scorer_timeout_minutes`` (a scorer run longer than this is killed), ``evaluation.verdict_release_minutes`` and, from phase 2, ``evaluation.overfit_gap`` (Sec. 2.3).

    ``overfit_gap`` (log units, not negative; ``None``, the default, flags nothing) is the gap between a candidate's released rounded full score
    and its mean log working score above which the candidate is flagged to the skeptic (:meth:`~autoresearch.trial_tools.TrialTools.step`, Sec. 5.5.2).

    ``verdict_release_minutes`` is ``None``, the default, when a candidate's verdict is released
    as soon as its evaluation is complete; then its reserved job slots are freed with the verdict
    (spec Sec. 4, rule 6). When it is set, they are held to the reserved walltime of the jobs and of a rerun (:meth:`Submission.holding`).
    """

    scorer_timeout_minutes: int = Field(10, ge=1)
    verdict_release_minutes: int | None = Field(None, ge=1)
    noise_seeds: int = Field(
        8, ge=2
    )  # from phase 2: seeds of a problem's ``noise`` runs, at least twice ``acceptance.seeds`` (checked by ``Settings``)
    noise_run: NoiseRun | None = None  # required from phase 2 (checked by ``Settings``)
    overfit_gap: float | None = Field(None, ge=0, allow_inf_nan=False)
    keep_hidden_outputs_gib: float = Field(
        2, gt=0
    )  # total size of the copies of hidden runs' outputs in ``state/outputs/`` (spec Sec. 5.5.7, item 7); beyond it nothing more is copied


class DigestConfig(Keys):
    """``digest`` of ``lab.yaml`` (Sec. 2.3), the one model of it: the local time a day's digest is due, and its zone.

    ``digest.run_digests`` writes the digests at this time, and the verdict release times
    (``evaluation.verdict_release_minutes``) are counted from it.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)
    time: day_time = day_time(7, 0)
    timezone: Annotated[str, AfterValidator(_zone)] = "America/Los_Angeles"

    @field_validator("time", mode="before")
    @classmethod
    def _clock_text(cls, value: object) -> object:
        """Take ``"HH:MM"`` (or a ``datetime.time``); refuse a number: YAML reads an unquoted ``17:30`` as 1050 seconds, which pydantic would take as 00:17:30."""
        if not (isinstance(value, day_time) or (isinstance(value, str) and re.fullmatch(r"([01][0-9]|2[0-3]):[0-5][0-9]", value))):  # fmt: skip
            raise ValueError(f'digest.time is a quoted 24-hour time such as "07:00" (YAML reads an unquoted 17:30 as a number), not {value!r}')  # fmt: skip
        return value


SecretFile = Annotated[
    str,
    StringConstraints(
        pattern=r"^[A-Za-z0-9_][A-Za-z0-9_.-]*(/[A-Za-z0-9_][A-Za-z0-9_.-]*)*$"
    ),
]  # a path below the private repository (``wandb.key_file``, ``github.token_file``): no ``..``, no leading slash


class GitHub(Keys):
    """``github`` of ``lab.yaml`` (Sec. 2.3, 5.5.6; D-143): the project's GitHub repository, from phase 2. ``null`` (the default of ``Settings.github``) means no pull requests.

    ``repo`` is ``<owner>/<name>`` on github.com. ``token_file`` (``secrets/github_token``) and ``merge_token_file`` (``secrets/github_merge_token``, test labs only; the
    start refuses it unless ``lab.professor`` is ``stand_in``) are relative to the private repository and must be regular files of the owner with mode 600
    (:func:`autoresearch.agent.check_private`); the lab reads one only at the moment of a call. ``poll_minutes`` spaces the lab's reads of its open pull requests.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)
    repo: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_][A-Za-z0-9._-]{0,99}$")]  # fmt: skip
    token_file: SecretFile
    merge_token_file: SecretFile | None = None
    poll_minutes: int = Field(5, ge=1)


WANDB_APP = "https://wandb.ai"  # where a run's page is; it redirects to the vendor's current host (checked 16 Dec 2026, D-072)
_WANDB_NAME = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$"  # an entity or project, in a link and in ``wandb.init``: narrower than W&B's own names (a space is refused), and never one of ``/ \ # ? % :``


class Wandb(Keys):
    """``wandb`` of ``lab.yaml`` (Sec. 2.3, D-072): the lab uploads its own numbers of finished visible trials to one W&B project. ``null`` (the default of ``Settings.wandb``) turns it off.

    ``key_file`` is relative to the private repository (``secrets/wandb_key``); it must be a regular file of the
    owner with mode 600 (:func:`autoresearch.agent.check_private`) and is read only by the lab, which gives it to
    the upload child alone. ``every_minutes`` is the spacing of the fixed upload times, counted from midnight UTC.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)
    entity: Annotated[str, StringConstraints(pattern=_WANDB_NAME)]
    project: Annotated[str, StringConstraints(pattern=_WANDB_NAME)]
    key_file: SecretFile
    every_minutes: int = Field(60, ge=1)

    def url(self, run_id: str) -> str:
        """Return the address of a W&B run, computed from these settings and the run id (:meth:`Settings.wandb_run`)."""
        return f"{WANDB_APP}/{self.entity}/{self.project}/runs/{run_id}"


class LibraryKeys(Keys):
    """``library`` of ``lab.yaml`` (Proposed, package B): ``contact`` is a contact address of the owner for Crossref's polite pool; ``null`` (the default) sends the generic client name alone."""

    contact: str | None = Field(
        None, pattern=r"^[^\s<>\"']+@[^\s<>\"']+$", max_length=200
    )


class Settings(Keys):
    """The keys of ``lab.yaml`` that submission and the lab tools read (Sec. 2.3); node-hours become integer milli-node-hours."""

    lab: LabIds
    templates: dict[str, Template]
    budget: Budgets
    students: Limits = Limits()
    jobs: Limits = Limits()
    project: ProjectKeys
    communication: Communication = Communication()
    allowances: Allowances = Allowances()
    rounds: Rounds = Rounds()
    checkers: CheckersConfig = CheckersConfig()
    acceptance: Acceptance
    ranking: Ranking = Ranking()
    packing: Packing = Packing()
    evaluation: Evaluation = Evaluation()
    digest: DigestConfig = DigestConfig()
    refinement: RefinementLimits = RefinementLimits()
    ablation: AblationLimits = AblationLimits()
    wandb: Wandb | None = None
    github: GitHub | None = None
    library: LibraryKeys = LibraryKeys()

    @model_validator(mode="after")
    def _github_from_phase_2(self) -> Settings:
        """``github`` is a phase 2 key (spec Sec. 2.3); the lab has no pull requests before it."""
        if self.github is not None and self.lab.phase < 2:
            raise ValueError(
                "github is a phase 2 setting: set lab.phase to 2 or more, or remove it"
            )
        return self

    @model_validator(mode="after")
    def _phase2_noise_runs(self) -> Settings:
        """From phase 2: ``evaluation.noise_run`` names a template and a step count it allows, and ``noise_seeds`` is at least twice ``acceptance.seeds`` (the boundary rates need two disjoint groups of ``acceptance.seeds`` seeds; spec Sec. 2.3)."""
        if self.lab.phase < 2:
            return self
        run, ev = self.evaluation.noise_run, self.evaluation
        if (
            run is None
            or run.template not in self.templates
            or run.steps > self.templates[run.template].max_steps
        ):
            raise ValueError("evaluation.noise_run must name a template of `templates` and at most its max_steps (required from phase 2)")  # fmt: skip
        if ev.noise_seeds < 2 * self.acceptance.seeds:
            raise ValueError(f"evaluation.noise_seeds ({ev.noise_seeds}) must be at least twice acceptance.seeds ({self.acceptance.seeds})")  # fmt: skip
        return self

    def wandb_run(self, trial: str) -> str:
        """Return the W&B run id of a trial: ``<lab instance>--<trial id>`` (D-072, Q-UI-19).

        Every lab instance numbers its trials from ``T-000001``, so the trial id alone would let two labs in one W&B project write
        into each other's runs (``resume="allow"``). An instance name is lower-case letters, digits and single hyphens
        (:data:`autoresearch.agent.LAB_NAME`, checked at the start by ``lab_manager``), so it holds none of the characters W&B refuses
        in a run id (a slash or backslash, or any of ``# ? % : ; , '``) and ``--`` cannot occur inside it: the id names its lab and trial without doubt.
        """
        return f"{self.lab.instance}--{trial}"


class ShortQos(Keys):
    """``qos.short`` of the site file."""

    name: str
    max_minutes: int
    max_running: int
    max_queued: int


class SharedQos(Keys):
    """``qos.shared`` of the site file: the QOS that charges a fraction of a node, and its largest job in GPUs."""

    name: str
    max_gpus: int = Field(ge=1)


class Qos(Keys):
    """``qos`` of the site file."""

    full_node: str
    short: ShortQos
    shared: SharedQos | None = None


class SiteContainers(Keys):
    """``containers`` of the site file, the keys submission reads."""

    podman_scratch: AbsPath
    trial_flags: list[str]
    scorer_flags: list[str] = [
        "--network=none"
    ]  # also the fetch container's (Sec. 2.2)

    @field_validator("trial_flags")
    @classmethod
    def lab_sets_the_memory(cls, flags: list[str]) -> list[str]:
        """Refuse a memory flag of the site: :meth:`Submission.launch` caps every trial's memory itself (``srun --mem``, from ``node_memory_gib``); a podman memory flag would be ignored on a compute node (measured on Perlmutter, 15 Dec 2026) and misleading."""
        if bad := [f for f in flags if MEMORY_FLAG.match(f)]:
            raise ValueError(f"trial_flags must not set memory, the lab does: {bad}")
        return flags


class SiteSettings(Keys):
    """The keys of the site file that submission reads (Sec. 2.2)."""

    site: str
    account: str
    constraint: str
    gpus_per_node: int = Field(ge=1)
    node_memory_gib: int = Field(
        ge=1
    )  # GiB of one node that jobs may use; no default (a guessed number must not reach a real lab, as with ``paths.backup_dir``)
    qos: Qos
    query_interval: int = Field(180, ge=1)
    job_python: AbsPath
    containers: SiteContainers
    job_preamble: str = ""  # PROPOSED: text of .the_lab/preamble.sh, what every job runs first (modules, PATH)


# ---------------------------------------------------------------------------------------
# The state machine (Sec. 4): one list of pairs, tested
# ---------------------------------------------------------------------------------------

TRANSITIONS: frozenset[tuple[str | None, str]] = frozenset({
    (None, "pending"), ("pending", "approved"), ("pending", "rejected"), ("pending", "cancelled"),
    ("approved", "queued"), ("approved", "pending"), ("approved", "failed"),
    ("approved", "submit_unknown"), ("approved", "cancelled"),
    ("submit_unknown", "queued"), ("submit_unknown", "failed"), ("submit_unknown", "cancelled"),
    ("queued", "running"), ("queued", "failed"), ("queued", "cancelled"), ("queued", "pending"),
    ("running", "finished"), ("running", "failed"), ("running", "cancelled"),
    ("finished", "scored"), ("finished", "invalid"), ("finished", "failed"),
    ("scored", "reviewed"), ("reviewed", "counted"), ("counted", "reviewed"),
})  # fmt: skip
TERMINAL = frozenset({"rejected", "cancelled", "failed", "invalid"})
ENDED = (
    TERMINAL | {"finished"}
)  # a run has ended when its job did (``finished``: its files are in, whatever the scorer does next) or it reached a terminal state, whatever the outcome (spec Sec. 5.5.5)
SETTLED = (
    TERMINAL | {"counted"}
)  # the ends of an agent trial that settle its batch (:meth:`Submission.summary_due`); from phase 2 also :data:`SETTLED_FROM_2`
SETTLED_FROM_2 = (
    SETTLED | {"scored", "reviewed"}
)  # phase 2 (spec Sec. 4, rule 9): a trial on an unreviewed commit rests in ``scored``, so a batch must settle there
IN_JOB = (
    "approved",
    "submit_unknown",
    "queued",
    "running",
)  # the states of a trial whose job exists or is about to
CANCELLABLE = (
    "pending",
    *IN_JOB,
)
FINISHED = (
    "finished",
    "scored",
    "reviewed",
    "counted",
)  # the states of a trial that has ended its run and been neither rejected nor cancelled
IN_FLIGHT = (
    *CANCELLABLE,
    "finished",
)  # the trials "in flight" (lab_view, flow_tools, console): not yet ended, or ended and waiting for the scorer (live run, 20 Dec 2026)
LAB_FAULTS = frozenset(
    {"node_fault", "submit_lost", "scorer_error", "lab_io", "job_lost"}
)  # not charged to the student
# Slurm job states in which a job ended with no ``exit`` record that a trial cannot cause: the job script ends
# ``exit 0`` and the lab's own cancels are settled earlier (``Submission.cancel_unpaired``), so these are preemption,
# an administrator's cancel, a failed boot, a failed job or a missed deadline (D-073, Q-CHARGE-1).
# Ref: https://slurm.schedmd.com/sacct.html#SECTION_JOB-STATE-CODES
JOB_LOST_STATES = ("CANCELLED", "FAILED", "PREEMPTED", "BOOT_FAIL", "DEADLINE")
# Slurm's own limits, as the patched executor's error text reports them (my reading of
# slurm.conf and sacctmgr documentation: not measured on Perlmutter; ``approved -> pending``).
SLURM_LIMIT = re.compile(
    r"QOSMax|AssocMax|AssocGrp|QOSGrp|accounting/QOS policy|job submit limit|MaxSubmitJobs",
    re.I,
)
HIDDEN_SCORED = (
    "full_eval",
    "locked_test",
    "planted",
)  # hidden kinds the private evaluator scores (a planted run's score is then compared with its method's expectation, :meth:`Submission.check_planted`)
RERUNS_PER_ARM = 1  # job slots a candidate's reservation keeps for reruns of failed hidden seeds, per arm (spec Sec. 4, rule 6; ``TrialTools.judge``)
POOLED = {
    "agent",
    "full_eval",
    "locked_test",
    "noise",
    "baseline",
}  # pay from the problem pool
LAB_CHECK_KINDS = {
    "planted",
    "boundary_test",
}  # pay from ``budget.lab_checks`` of the problem, which no agent sees (the graduation boundary test, ``graduation.boundary_runs``)
REVIEW_KINDS = {
    "review_test",
    "skeptic_rerun",
}  # pay from ``budget.review`` of the problem, never from a pool or an allocation
FILE_CAP = 4096  # bytes of a started or exit file
REPORTED_BATCH = 8  # finished trials whose configuration and outputs are read in one step (:meth:`Submission.read_reported`): the output cap of the configuration child grows with it
# PROVISIONAL, needs site check S3 (docs/notes/research/2026-12-15_adversarial_check.md, Sec. 5): how close
# to the end of a job that Slurm ended for its walltime (``TIMEOUT``) or a dying node (``NODE_FAIL``) a
# trial's nonzero ``exit`` must be written for the trial to be labelled ``walltime`` / ``node_fault``
# (and ``job_lost`` for the states of ``JOB_LOST_STATES``) instead of ``nonzero_exit`` (``settle_experiment``). It has to cover ``KillWait`` (30 s by default), and
# the lag between the job's start and its first trial's ``started``, which the estimate of the job's end ignores.
JOB_END_WINDOW_S = 120
SCORER_ATTEMPTS = 2  # spec Sec. 4: a scorer that fails "twice" is a scorer error
SCORER_SLACK_S = 60  # seconds beyond the attempts' timeouts that the scorer child gets for its copies and the staging
HW_STAGING_S = 15  # an ``HW-`` scoring holds the scorer for exactly ``scorer_timeout_minutes``: its container is killed this much sooner, for the copies and the staging (spec Sec. 5.5.7, item 5.2)
UPLOADABLE = (
    "scored",
    "counted",
    "failed",
    "invalid",
)  # the end states of a visible trial that are uploaded (plan R11)
UPLOAD_MAX, UPLOAD_TRIAL_S = (
    100,
    120,
)  # trials in one upload pass, and the seconds the child has for each trial, counted again from each trial it finishes (``wandb.init`` gives up after 90 s)
UPLOAD_READ_CAP = (
    32 << 20
)  # bytes of curves one upload read may print (a trial's worst case is 16 measures x 2002 points x about 35 bytes = 1.1 MB, so 28 trials or more; the rest wait for the next pass)
UPLOAD_ATTEMPTS = 4  # a pass and its retries after 1, 4 and 16 minutes; the fourth failure in a row raises ``wandb.failed`` (D-072)
MAX_BACKOFF_S = 3600  # longest wait before a batch refused by a Slurm limit is submitted again (D-014, issue slurm_limit_resubmits_without_backoff)


def walltime_s(
    template: Template, steps: int, turns: int = 1, observed_s: float | None = None
) -> int:
    """Return the requested walltime in whole seconds: ``turns x run x (1 + margin) + 5 minutes`` (Sec. 2.3), rounded up.

    ``run`` is the seconds one run takes: ``max(steps x seconds_per_step, observed_s)``, the template's
    estimate (measured on the baseline) or, if the commit is slower, the shortest clean run time the lab
    has seen of it (:meth:`Submission.observed_s`; D-088).

    ``turns`` is how many trials run one after the other on each GPU of the job (:meth:`Submission.job_walltime`).

    Computed with ``Decimal`` so that a boundary such as 1000 x 0.9 x 1.5 is not moved by float error.
    """
    run = max(
        Decimal(steps) * Decimal(str(template.seconds_per_step)),
        Decimal(str(observed_s or 0)),
    )
    return math.ceil(run * (1 + Decimal(str(template.walltime_margin))) * turns) + 300


def reserved_milli(seconds: int, trials: int, share: Fraction = Fraction(1)) -> int:
    """One trial's reserved size in milli-node-hours: the job's ``walltime x 1 node x f`` shared by its trials, rounded up.

    Spec Sec. 2.5: reserved size is the requested walltime times nodes times f (f = ``share``: 1
    for whole nodes, gpus / ``gpus_per_node`` in the shared QOS), and a trial's charge is its
    job's charge divided by the trials in the job.
    """
    return -(-seconds * 1000 * share.numerator // (3600 * share.denominator * trials))


class PlantedMethod(Keys):
    """One entry of ``<private>/methods/planted.yaml`` (spec Sec. 5.5.5, D-019).

    ``case`` names the one hidden case the method runs on (a key of ``hidden/<project.case_set>/cases.yaml``: the private evaluator
    scores a run on exactly one case, and the planted run carries that case's overrides and inputs). ``overrides`` are the Hydra
    overrides that make the baseline commit load the method (its module sits beside ``planted.yaml`` and is mounted at
    ``/private``); they may not set a key the case sets. ``baseline`` marks a do-nothing method: its score on a case is the
    like-for-like baseline of that case (the owner's evaluation-change page compares each planted score with it; at most one
    baseline method for each case, and a method repeated on several cases is a separate entry for each). ``expected`` bounds the run's score on the case
    (``acceptance.primary_score``): ``min`` and ``max``, inclusive, at least one.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    case: str
    baseline: bool = False
    overrides: dict[str, bool | int | float | str]
    expected: dict[
        Literal["min", "max"], Annotated[float, Field(allow_inf_nan=False)]
    ] = Field(min_length=1)

    @model_validator(mode="after")
    def check_values(self) -> PlantedMethod:
        """Refuse an override value Hydra cannot take (:func:`autoresearch.trial.override_arg`, so a run is never refused later) and bounds with ``min`` above ``max``."""
        for key, value in self.overrides.items():
            override_arg(key, value)
        if self.expected.get("min", -math.inf) > self.expected.get("max", math.inf):
            raise ValueError("expected.min is above expected.max")
        return self


class HiddenInputError(ValueError):
    """A hidden input (the case set, ``planted.yaml``) that is wrong; ``str(error)`` may name methods and cases (the owner's hidden ``planted.failed`` event), ``kind`` never does.

    ``autoresearch self-check`` prints ``kind`` only, so that no name or value of a private file reaches a terminal or a log.
    """

    def __init__(self, kind: str, detail: str = "") -> None:
        super().__init__(f"{detail}: {kind}" if detail else kind)
        self.kind = kind


def read_case_set(case_dir: Path) -> dict[str, dict[str, bool | int | float | str]]:
    """Return the hidden case set's cases, a case name to its Hydra overrides (the one reader, for a nomination, the planted runs and ``autoresearch self-check``).

    Parameters
    ----------
    case_dir : pathlib.Path
        ``<private>/hidden/<project.case_set>``: ``cases.yaml``, ``inputs/`` and ``refs/`` (spec Sec. 5.5.4); the folder's name is the case set's.

    Raises
    ------
    HiddenInputError
        If the set is not complete: ``cases.yaml`` must map each case name to its overrides, the overrides distinct for each case
        (a run's case is its overrides, ``grid``) and each a value Hydra can take (:func:`autoresearch.trial.override_arg`, the rule
        a nomination's runs are made with), and ``inputs/`` and ``refs/`` must exist.
    """
    try:
        cases = yaml.safe_load((case_dir / "cases.yaml").read_text())
        complete = isinstance(cases, dict) and bool(cases) and all(isinstance(o, dict) for o in cases.values())  # fmt: skip
        complete = complete and len({json.dumps(o, sort_keys=True) for o in cases.values()}) == len(cases)  # fmt: skip
        complete = complete and all(override_arg(k, v) for o in cases.values() for k, v in o.items())  # fmt: skip
    except (OSError, yaml.YAMLError, ValueError):
        complete = False
    if not (complete and (case_dir / "inputs").is_dir() and (case_dir / "refs").is_dir()):  # fmt: skip
        raise HiddenInputError(f"the case set {case_dir.name} is not complete: it needs cases.yaml (case name to overrides, distinct for each case, each a value Hydra can take), inputs/ and refs/")  # fmt: skip
    return cases


def read_planted_methods(private: Path, case_set: str) -> dict[str, PlantedMethod]:
    """Read ``<private>/methods/planted.yaml`` (none if the file is absent) into its methods by name (the one loader, for :meth:`Submission.planted_methods` and ``autoresearch self-check``).

    Each method comes back with its ``overrides`` replaced by its case's overrides followed by its own, so a run is made with, and
    matched to its method by, one tuple (:meth:`Submission.open_problems`, :meth:`Submission.check_planted`).

    Parameters
    ----------
    private : pathlib.Path
        ``<pa>/private/<lab>``.
    case_set : str
        ``project.case_set``: the folder of ``<private>/hidden`` that holds the cases (:func:`read_case_set`).

    Raises
    ------
    OSError, yaml.YAMLError, AttributeError, ValueError
        (:class:`HiddenInputError` for a fault found by the lab's own checks, whose ``kind`` holds no name.) If the file cannot be read, is malformed (a file that is not a mapping gives ``AttributeError``; a pydantic ``ValidationError``
        is a ``ValueError``), names a case the case set lacks (or the case set is incomplete), gives a method a key its case sets,
        gives two methods the same merged overrides, or two baseline methods the same case. A value Hydra cannot take
        (:func:`autoresearch.trial.override_arg`) or bounds with ``min`` above ``max`` or not finite are such an error too
        (:class:`PlantedMethod`).
    """
    path = private / "methods" / "planted.yaml"
    found = {n: PlantedMethod.model_validate(m) for n, m in ((yaml.safe_load(path.read_text()) or {}) if path.is_file() else {}).items()}  # fmt: skip
    cases = read_case_set(private / "hidden" / case_set) if found else {}
    for name, method in found.items():
        if method.case not in cases:
            raise HiddenInputError("a method names a case that is not in the case set", f"method {name}, case {method.case}")  # fmt: skip
        if clash := sorted({k.removeprefix("+") for k in cases[method.case]} & {k.removeprefix("+") for k in method.overrides}):  # a ``+`` makes no other key  # fmt: skip
            raise HiddenInputError("a method's overrides are keys of its case", f"method {name}, keys {clash}")  # fmt: skip
        found[name] = PlantedMethod.model_validate({**method.model_dump(), "overrides": {**cases[method.case], **method.overrides}})  # fmt: skip
    if len({tuple(sorted(m.overrides.items())) for m in found.values()}) != len(found):
        raise HiddenInputError(
            "two planted methods have the same overrides on the same case"
        )
    baselines = [m.case for m in found.values() if m.baseline]
    if len(set(baselines)) != len(baselines):
        raise HiddenInputError("two baseline planted methods are on the same case")
    return found


class SubmitTrial(Strict):
    """Arguments of ``submit_trial`` (spec Sec. 5.2)."""

    template: str
    overrides: list[str] = Field(default_factory=list)
    seeds: list[int]
    approach: ident("A")
    commit: Commit | None = (
        None  # from Phase 2: an earlier commit of the approach branch (spec Sec. 5.2)
    )
    comparison: bool = False  # from Phase 2: the batch is a refinement round's comparison; the lab adds the reference arm (spec Sec. 5.5.4)
    minor: bool = Field(False, description="From phase 2: the change since the nearest reviewed commit is small (at most checkers.reviewer.minor_max_lines lines): run without starting a review or waiting for one. The commit stays unreviewed: the review before a report still covers it, and if that review fails it the trials are lost.")  # fmt: skip


class SubmitCheckerTrial(Strict):
    """Arguments of ``submit_checker_trial`` (spec Sec. 5.2): a skeptic gives only ``rerun``; a reviewer ``template`` and ``seeds`` (and ``overrides``).

    :meth:`Submission.submit_checker_trial` refuses the other shape.
    """

    rerun: ident("T") | None = Field(None, description="Skeptic only: one trial of your audit's target to run again, with its template, overrides, seed, steps and commit.")  # fmt: skip
    template: str | None = Field(None, description="Reviewer only: the trial template to run at the head of your range.")  # fmt: skip
    overrides: list[str] = Field(default_factory=list, description="Reviewer only: Hydra key=value overrides.")  # fmt: skip
    seeds: list[int] | None = Field(None, description="Reviewer only: distinct seeds, one run each.")  # fmt: skip
    commit: Commit | None = Field(None, description="Reviewer only: run at this commit of your range that the lab asked you to vouch for (lab_state lists them) instead of the head.")  # fmt: skip
    branch_tip: bool = Field(False, description="Reviewer only: run at the tip of your review branch instead of the head of your range. The lab fetches the branch; the tip must descend from the head and differ from it only in test files.")  # fmt: skip


class CancelTrial(Strict):
    """Arguments of ``cancel_trial`` (spec Sec. 5.2)."""

    trial: ident("T")


class Submission:
    """Everything between ``submit_trial`` and a trial's final state, for one lab instance.

    Parameters
    ----------
    lab : Settings
        The part of ``lab.yaml`` this class reads.
    site : SiteSettings
        The part of the site file this class reads.
    private : pathlib.Path
        ``<pa>/private/<lab>``; ``state/`` below it holds runs, approvals and the event journal.
    root : pathlib.Path
        ``paths.scratch``: ``trials/``, ``project/``, ``project-hidden/`` and ``servers/``.
    notebook : pathlib.Path
        The notebook (problems, approaches); its ``decisions.jsonl`` is the decision log.
    events, decisions : JsonlLog
        ``state/events.jsonl`` and ``<notebook>/decisions.jsonl``.
    clients : dict of str to httpx.Client
        ``visible`` and ``hidden``: admin clients of the two the_lab.api servers.
    agent_state : callable
        ``agent_state(agent id) -> "running" | "paused" | ...`` (the resume record's state).
    folder_over : callable
        ``folder_over(agent id) -> str | None``: the text that tells an agent its clone and home
        are over the folder limits (``Sessions.folder_over``); ``submit_trial`` is refused with it.
    fetch : callable
        ``fetch(agent, approach, bundle) -> commit``: gate 3.3 to 3.5 of Sec. 5.3, the import of the
        bundle that ``bundle`` made (:func:`autoresearch.git_fetch.fetch_commit` in ``serve``);
        raises :class:`~autoresearch.git_fetch.FetchRefused`.
    provenance : dict
        ``{evaluator: {working_commit, private_commit, case_set}, config_commits: {lab_yaml,
        site_file}, data_sha256}``: what every run record of this start carries.
    bundle : callable, optional
        ``bundle(agent, approach) -> pathlib.Path``: gate 3.2, the container step
        (:func:`autoresearch.git_fetch.bundle_branch` in ``serve``); runs outside the lab's lock
        (:meth:`prepare_submit`). ``None`` (tests) gives ``fetch`` no bundle.
    clock : callable
        ``clock() -> datetime`` (UTC); every wait and expiry of this class reads it, so a test sets the time.
    library : Library, optional
        From phase 2, the fetched range's ``# Ref:`` comments are checked against it (:meth:`submit_trial`); also the citation
        check of ``FlowTools`` (one library, owned here).
    """

    def __init__(
        self, *, lab: Settings, site: SiteSettings, private: Path, root: Path, notebook: Path,
        events: JsonlLog, decisions: JsonlLog, clients: dict[str, httpx.Client],
        agent_state: Callable[[str], str], fetch: Callable[[Agent, Approach, Path | None], str], provenance: dict[str, Any],
        bundle: Callable[[Agent, Approach], Path] | None = None, clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        folder_over: Callable[[str], str | None] = lambda agent: None, library: Library | None = None,
    ) -> None:  # fmt: skip
        if site.site not in lab.budget.project:
            raise ValueError(f"budget.project has no entry for the site {site.site!r}")
        if lab.lab.site != site.site:
            raise ValueError(
                f"lab.site {lab.lab.site!r} differs from the site file's {site.site!r}"
            )
        self.lab, self.site, self.notebook = lab, site, notebook
        self.private, self.state_dir, self.root = private, private / "state", root
        self.candidate_dir = self.state_dir / "candidates"
        self.trees: dict[
            str, dict[str, tuple[str, str]]
        ] = {}  # ``git ls-tree`` of the commits :meth:`tags` has looked at (a commit never changes)
        self.unreadable_candidates: set[str] = (
            set()
        )  # the candidate files :meth:`touched` could not read the last time
        self.tag_cache: tuple[tuple[int, int] | None, dict[str, set[str]]] = (
            None,
            {},
        )  # the log positions it was made at, and :meth:`tags`
        self.events, self.decisions, self.clients = events, decisions, clients
        self.agent_state, self.fetch, self.provenance = agent_state, fetch, provenance
        self.bundle, self.clock, self.folder_over, self.library = (
            bundle,
            clock,
            folder_over,
            library,
        )
        self.checkers: Checkers | None = (
            None  # set by ``Checkers.__init__``: the tools that start a review at a trigger (phase 2, spec Sec. 5.5.3) reach it here
        )
        self.pulls: Pulls | None = (
            None  # set by ``Pulls.__init__`` (phase 2, spec Sec. 5.5.6): a run record names the pull requests its commit holds
        )
        self.runs: dict[str, RunRecord] = {}
        self.last: dict[
            str, dict[str, Any]
        ] = {}  # trial -> data of its last trial.state event
        self.counted: set[str] = (
            set()
        )  # trials that have been ``counted`` once (set by record_state, so a replay of the journal finds it): a move back from ``counted`` is not undone by the next count (Checkers.count)
        self.settled: dict[
            str, tuple[str, int]
        ] = {}  # approach -> (its newest settled batch, journal position of the event that settled it)
        self.posted: dict[
            str, int
        ] = {}  # approach -> journal position of its newest checkpoint.posted event (set by FlowTools.post_checkpoint)
        self.results: dict[str, RunResult] = {}
        self.experiment: dict[
            str, dict[str, Any]
        ] = {}  # batch -> {attempt, label, ended, qos, share}
        self.cancel_asked: set[str] = set()
        self.intended: set[tuple[str, int]] = (
            set()
        )  # (batch, attempt) with a submit_intent event
        self.reservations: dict[
            str, dict[str, Any]
        ] = {}  # candidate -> {jobs, walltime_s, filled_at, released} (rule 6)
        self.reserved_batch: dict[
            str, str
        ] = {}  # batch -> the candidate whose reservation it fills
        self.io_stalls: dict[
            str, int
        ] = {}  # trial -> reads of its files that timed out (not kept over a restart)
        self.score_stalls: dict[
            str, int
        ] = {}  # trial -> scoring children that ended without a record (same)
        self.ended_at: dict[
            str, str
        ] = {}  # trial -> time it first reached a state of ``ENDED`` (the scorer plays no part: a hidden run's scoring cannot move it)
        self.ready: set[str] = set()  # problems with a ``problem.ready`` event
        self.checked: set[str] = (
            set()
        )  # planted runs whose check was made (the result is in a ``planted.failed`` or ``planted.passed`` event, so it is not repeated after a restart)
        self.unreadable: set[Path] = (
            set()
        )  # score records that :meth:`score_record` skipped and told the owner of (in memory: told again after a restart)
        self.unreadable_lock = (
            threading.Lock()
        )  # :meth:`score_record` is called from the console's reading thread as well
        self.score_cache: dict[
            str, Any
        ] = {}  # trial -> its chosen score record (:func:`autoresearch.durable.read_settled`): :meth:`score_record`
        self.rechecking: set[str] = (
            set()
        )  # scored planted runs whose one failure found no score record (D-185): checked again, once; rebuilt by :meth:`load`
        self.warned: set[tuple[str, str, str]] = (
            set()
        )  # (kind, problem, cause) of an opening that waits, told once (:meth:`warn_opening`); rebuilt from the journal by :meth:`load`
        self.reference: Callable[..., Any] | None = (
            None  # ``TrialTools.reference``, set where the lab is wired (``lab_manager._lab_tools``): a comparison's reference arm needs it (spec Sec. 5.5.4)
        )
        self.retry_refused: set[str] = (
            set()
        )  # first trial of each retry the budgets held back (logged once)
        self.scorer: tuple[str, rread.Child] | None = (
            None  # the trial being scored (or ``<job>/<trial>``: a what-if unit), and its child process
        )
        self.scorer_hold: float | None = (
            None  # ``time.monotonic()`` until which an ``HW-`` scoring holds the scorer, however soon its child ends (spec Sec. 5.5.7, item 5.2)
        )
        self.uploaded: set[str] = (
            set()
        )  # trials in a ``wandb.uploaded`` event (lab-only: agents never read it)
        self.uploader: tuple[list[str], rread.Child] | None = (
            None  # the trials of the running upload pass and its child
        )
        self.upload_slot: int | None = (
            None  # the newest fixed time a pass was due for; ``None`` until the first step, so a start is not a fixed time
        )
        self.upload_retry, self.upload_failures = (
            0.0,
            0,
        )  # when the pass is tried again (0: not waiting), and the failures in a row
        self.upload_stalls: dict[
            str, int
        ] = {}  # trial -> passes it was the first without a line in (not kept over a restart)
        self.wandb_key = (
            check_private(private / lab.wandb.key_file, root=private)
            if lab.wandb
            else None
        )  # refused at the start, not at the first pass; checked again, and read, at each pass
        self.load()

    # ------------------------------------------------------------------------------ start

    def load(self) -> None:
        """Rebuild the in-memory index from run records, results and the event journal (cold-start steps 7 and 8).

        Counters are computed from these on demand (:meth:`spent`), so none is stored.
        A run whose ``run.json`` is unreadable stops the start: the budget could not be trusted.
        """
        self.runs = {
            p.parent.name: read_state_json(p, RunRecord)
            for p in sorted((self.state_dir / "runs").glob("*/run.json"))
        }
        self.results = {
            p.parent.name: read_state_json(p, RunResult)
            for p in sorted((self.state_dir / "runs").glob("*/result.json"))
        }
        self.last, self.experiment, self.cancel_asked, self.intended = (
            {},
            {},
            set(),
            set(),
        )
        self.settled, self.posted, self.uploaded, self.counted = {}, {}, set(), set()
        self.reservations, self.reserved_batch = {}, {}
        self.ended_at, self.ready, self.checked, self.warned = {}, set(), set(), set()
        stale: set[str] = (
            set()
        )  # planted runs whose last check, a failure, found no score record
        for entry in read_jsonl(self.events.path):
            kind, subject, data = (
                entry["event"],
                entry["subject"],
                {
                    k: v for k, v in entry.get("data", {}).items() if k != "hidden"
                },  # the mark is for event_class, not state
            )
            if kind == "trial.state":
                self.record_state(subject, data, entry["seq"], entry["at"])
            elif kind == "problem.ready":
                self.ready.add(subject)
            elif kind == "planted.passed" or (
                kind == "planted.failed"
                and data.get("reason") in ("wrong_answer", "lab_fault")
            ):  # the subject is the checked run
                self.checked.add(subject)
                stale.discard(subject)
                if (
                    kind == "planted.failed"
                    and data["reason"] == "wrong_answer"
                    and data.get("score") is None
                    and "rechecked" not in data
                ):  # no record was found, in a check from before D-185 (every later failure carries ``rechecked``): checked again, once
                    stale.add(subject)
            elif kind == "planted.failed" and data.get("reason") == "bad_methods":
                self.warned.add(("planted", "-", data["error"]))
            elif (
                kind in ("problem.opening_waits", "budget.lab_checks")
                and "cause" in data
            ):
                self.warned.add(
                    (
                        "noise" if kind == "problem.opening_waits" else "planted",
                        subject,
                        data["cause"],
                    )
                )
            elif (
                kind == "waiting.review" and "why" in data
            ):  # told once (:meth:`ask_waiting_review`)
                self.warned.add(("waiting", subject, f"{data['on']} {data['why']}"))
            elif kind == "checkpoint.posted":
                self.posted[subject] = entry["seq"]
            elif kind == "trial.submit_intent":
                self.intended.add((subject, data["attempt"]))
            elif kind == "trial.experiment":
                self.experiment[subject] = {**data, "ended": False}
            elif kind == "trial.batch_ended" and subject in self.experiment:
                self.experiment[subject]["ended"] = True
            elif kind == "trial.cancel_requested":
                self.cancel_asked.add(subject)
            elif kind == "trial.reservation":
                self.reservations[subject] = {
                    **data,
                    "filled_at": None,
                    "released": False,
                }
            elif kind == "trial.reserved":
                self.reserved_batch[subject] = data["owner"]
            elif kind == "trial.reservation_filled":
                self.reservations[subject]["filled_at"] = data["at"]
            elif kind == "trial.reservation_released":
                self.reservations[subject]["released"] = True
            elif kind == "wandb.uploaded":
                self.uploaded.update(data["trials"])
        self.rechecking = {t for t in stale if t in self.last and self.state(t) == "scored"}  # fmt: skip
        self.checked -= self.rechecking
        # A run whose creation was cut off before it was announced (a crash between its record and
        # its first event) is cancelled, which charges nothing, if an agent's call made it: nobody
        # was told its id. The lab's own retry of a lab fault is announced instead: its record is
        # written last, so it is whole, and the failure it repeats would otherwise be retried twice.
        for trial in sorted(self.runs.keys() - self.last.keys()):
            self.move([trial], "pending")
            if self.runs[trial].retry_of is None:
                self.move([trial], "cancelled")
        self.reserved_batch = {  # a candidate's batch whose runs were all cut off has no slot to hold
            b: o for b, o in self.reserved_batch.items()
            if any(r.batch == b and self.state(t) != "cancelled" for t, r in self.runs.items())
        }  # fmt: skip

    def configure_servers(self) -> None:
        """Cold-start step 7: define the site's resource on both running servers (``PUT /api/v1/resources/<site>``).

        The resource has a capacity far above any lab cap, so the_lab.api's own allocator never
        blocks; the lab's gates do (Sec. 4). Its executor configuration names the site's account,
        constraint and ``job_python`` and the folders of the job checkouts. Idempotent.
        """
        for name, server in (("visible", "thelab"), ("hidden", "thelab-hidden")):
            reply = self.clients[name].put(f"/api/v1/resources/{self.site.site}", json={
                "name": self.site.site, "kind": "slurm", "unit_kind": "gpu", "capacity": 1024,
                "executor_config": {
                    "ssh_host": "local", "account": self.site.account, "constraint": self.site.constraint,
                    "python": str(self.site.job_python), "query_interval": self.site.query_interval,
                    "git_repo_path": str(self.root / "servers" / server / "bare.git"),
                    "remote_base": str(self.root / "servers" / server / "jobs"),
                },
            })  # fmt: skip
            reply.raise_for_status()

    # ----------------------------------------------------------------------------- states

    def state(self, trial: str) -> str:
        """Return a trial's state (its last ``trial.state`` event)."""
        return self.last[trial]["state"]

    def record_state(self, trial: str, data: dict[str, Any], seq: int, at: str) -> None:
        """Keep ``data`` as the last state of ``trial`` (journal position ``seq``, time ``at``) and, if it settles a batch of an approach, note where (:meth:`summary_due`).

        The time a trial first reached a state of :data:`ENDED` is kept (``ended_at``): a problem's release time comes from it (:meth:`open_problems`).

        Called by :meth:`move` and by :meth:`load`'s replay of the journal, so a restart finds what a run found.
        An approach's batch is settled when every ``agent`` trial of it and every retry of one is counted,
        invalid, failed, cancelled or rejected (from phase 2 also ``scored`` or ``reviewed``, :data:`SETTLED_FROM_2`; a trial settles its
        batch only on its first move from an unsettled state into a settled one, spec Sec. 4, rule 9), no failed trial of a lab fault still waits for its retry, and one
        trial started (``started_at``): a batch that never ran, or whose lab-fault retry is coming, asks nothing
        of the student (console plan R2). Hidden runs carry approach ids but are not ``agent`` trials, so they never settle one (R1).
        A failed trial relabelled at its job's end (``nonzero_exit`` to ``node_fault``) is a failed-to-failed move and
        does not undo a settlement; its retry's end settles the batch again, which asks for one more summary and traps
        nobody. A retry that the budgets keep refusing holds its batch open, which asks for nothing. Each settling move
        is one pass over the runs, so a cold start costs runs times settling events. Only trials announced so far (with a
        ``trial.state`` event in :attr:`last`) count, so the replay of :meth:`load`, which reads every run record first,
        settles a batch where the run that wrote the event settled it (a retry made later is not yet known to either).
        """
        before, run = self.last.get(trial, {}).get("state"), self.runs.get(trial)
        self.last[trial] = data
        if data["state"] == "counted":
            self.counted.add(trial)
        if data["state"] in ENDED:
            self.ended_at.setdefault(trial, at)
        settled_in = SETTLED_FROM_2 if self.lab.lab.phase >= 2 else SETTLED
        if before == data["state"] or data["state"] not in settled_in or run is None or run.kind != "agent" or run.approach is None:  # fmt: skip
            return
        if self.lab.lab.phase >= 2 and before in settled_in:
            return  # the first-settle rule (spec Sec. 4, rule 9): a later move between settled states (``scored`` to ``reviewed`` to ``counted``, or back on a tag) settles nothing
        root = self.runs[run.retry_of] if run.retry_of else run
        retried = {
            r.retry_of for t, r in self.runs.items() if r.retry_of and t in self.last
        }
        group = [t for t in self.approach_trials(run.approach, frozenset({"agent"})) if t in self.last and self.runs[self.runs[t].retry_of or t].batch == root.batch]  # the batch's announced trials and their retries  # fmt: skip
        settled = all(
            self.last[t]["state"] in settled_in
            and not (self.last[t]["state"] == "failed" and self.last[t].get("failure") in LAB_FAULTS and self.runs[t].retry_of is None and t not in retried)
            for t in group
        )  # a failed trial of a lab fault whose retry is still to be made (retry_lab_faults) holds the batch open  # fmt: skip
        if settled and any(getattr(self.results.get(t), "started_at", None) for t in group):  # fmt: skip
            self.settled[run.approach] = (root.batch, seq)

    def move(self, trials: list[str], state: str, **data: object) -> None:
        """Append ``trial.state`` events moving trials to ``state`` (Sec. 4); a pair not in :data:`TRANSITIONS` raises.

        A move to the state a trial is in is a hold update: it is written only if ``waiting_for``
        or another datum changed. ``approval`` carries over from the previous event unless given,
        and so does ``retry_after`` while the trial stays ``pending`` (the back-off after a Slurm limit).

        Parameters
        ----------
        trials : list of str
            Trial ids.
        state : str
            The new state.
        **data
            ``waiting_for`` (list of what holds the trial), ``failure``, ``approval`` (AR id),
            ``retry_after`` (time), ``review`` (``placeholder`` at phase 1, Sec. 4.3; from phase 2 the id of the passed review that covers the commit, ``None`` at the problem's baseline).
        """
        for trial in trials:
            old = self.last.get(trial)
            if old is None and trial not in self.runs:
                raise KeyError(trial)
            if (old and old["state"], state) not in TRANSITIONS and not (
                old and old["state"] == state
            ):
                raise ValueError(
                    f"{trial}: {old and old['state']} to {state} is not a transition of spec Sec. 4"
                )
            new = {
                "approval": old.get("approval") if old else None,
                "waiting_for": [],
                **({"retry_after": old["retry_after"]} if old and old.get("retry_after") and state == "pending" else {}),
                **data,
                "state": state,
            }  # fmt: skip
            if old == new:
                continue
            at = utc_now()
            self.record_state(trial, new, emit(self.events, "trial.state", trial, f"{trial} is {state}", data=new, at=at), at)  # fmt: skip

    # ---------------------------------------------------------------------------- budgets

    def cancelled_unstarted(self, trial: str) -> bool:
        """Return whether a trial was cancelled before it started. It used none of its job's time, so the job's other trials share the cost (:meth:`charges`, :meth:`settle_experiment`)."""
        result = self.results.get(trial)
        return self.state(trial) == "cancelled" and not (result and result.started_at)

    def charge_is_final(self, trial: str) -> bool:
        """Return whether what ``trial`` costs can no longer change: its job's accounting arrived, or it never started and no live job holds it.

        A trial that fails with ``nonzero_exit`` is
        charged the reserved size until its job's end, and :meth:`settle_experiment` may then relabel it a lab fault
        (:data:`LAB_FAULTS`, not charged to the student) or replace the reserved size by the smaller measured charge.
        A trial cancelled before its start is final only once its job has ended, or if it was never in one (cancelled before
        the experiment was made, or in an attempt that ended before a later one): while its job lives, Slurm may have it
        (the lab cancels a job only before Slurm has it, :meth:`follow`) and :meth:`settle_experiment` then charges the
        cancelled trials their share if none of the job's trials started.
        """
        run, state, result = (
            self.runs[trial],
            self.state(trial),
            self.results.get(trial),
        )
        job = self.experiment.get(run.batch)
        in_live_job = bool(job and not job["ended"] and result and result.experiment_label == job["label"])  # fmt: skip
        no_job = self.last[trial].get("failure") in ("submit_error", "submit_lost")
        return (
            (result is not None and result.charge_source == "sacct")
            or state == "rejected"
            or no_job
            or (self.cancelled_unstarted(trial) and not in_live_job)
        )

    def charges(self, trials: list[str]) -> dict[str, int]:
        """Return what each trial of one batch costs now, in milli-node-hours; ``trials`` must be the whole batch, because the job's size is shared among them.

        A trial whose job's accounting arrived costs its share of the measured charge
        (``result.json``, ``charge_source`` ``sacct``). A trial that never started costs nothing
        (``rejected``, a submission that failed, ``cancelled`` before a start with its job over or none). Every other
        trial shares the batch's whole reserved size (:meth:`job_milli` of the trials :meth:`in_job`), rounded up: one
        batch is one job on one node, so a sibling cancelled after the job was asked for, before its start, moves its
        share to the trials still in the job instead of freeing it (spec Sec. 2.5, "Trial charge"); one cancelled before
        the experiment was made is not in the job at all (Sec. 4). If every trial of a live job was cancelled before a start,
        the job may still run and its accounting be shared by them (:meth:`settle_experiment`): they hold its reserved
        size until it ends, which for a job Slurm has accepted includes its whole wait in the queue (D-256). The trials whose charge is final are those of :meth:`charge_is_final`.
        """
        cost, waiting = {}, []
        for trial in trials:
            result = self.results.get(trial)
            if not self.charge_is_final(trial):
                waiting.append(trial)
            else:
                cost[trial] = round(result.charge_node_hours * 1000) if result is not None and result.charge_source == "sacct" else 0  # fmt: skip
        sharing = [t for t in waiting if not self.cancelled_unstarted(t)] or waiting
        job = self.job_milli(self.walltime(trials), len(self.in_job(trials)))
        return (
            cost
            | dict.fromkeys(waiting, 0)
            | {t: -(-job // len(sharing)) for t in sharing}
        )

    def spent(
        self,
        *,
        kinds: set[str] | None = None,
        student: str | None = None,
        agent_view: bool = False,
        until: str | None = None,
        charged: bool = False,
        **where: str,
    ) -> tuple[int, int]:
        """Return ``(milli-node-hours, trials)`` charged to the runs that match; the one counter of Sec. 2.5.

        Parameters
        ----------
        kinds : set of str, optional
            Run kinds to count (default: every kind).
        student : str, optional
            Count only this student's trials, leaving out lab faults (not charged to the student, Sec. 2.5).
        charged : bool
            Leave out lab faults without choosing a student: what was charged to students, whoever ran the trials (the cross-problem refund, R5-24).
        agent_view : bool
            Charge each hidden run (``full_eval``, ``locked_test``, ``planted``) at its reserved size, whatever
            its state or measured charge, and leave out a rerun of a failed hidden run (``retry_of``), so no
            number an agent sees depends on how long a hidden run took or on whether one failed (spec
            Sec. 3.4, R-VIEW; Q-BUDGET-2 (a)). Only the runs of a nomination given up before its jobs were
            accepted (``unrun``, :meth:`release`) cost nothing. The pool of a problem is counted this way.
        until : str, optional
            Count only runs submitted at or before this time (a ``Time``: fixed-width ASCII, so it orders as text).
        **where
            ``problem`` or ``site``: fields of the run record that must equal the value.
        """
        total = count = 0

        def counted(trial: str) -> bool:
            run = self.runs[trial]
            return not (
                (kinds and run.kind not in kinds)
                or (until is not None and run.submitted_at > until)
                or any(getattr(run, k) != v for k, v in where.items())
                or (student is not None and run.student != student)
                or ((student is not None or charged) and self.last[trial].get("failure") in LAB_FAULTS)
            )  # fmt: skip

        for trials in self.batches().values():
            if not (
                mine := [t for t in trials if counted(t)]
            ):  # the charges of a batch that holds no run asked for are not worked out (a page asks for each problem in turn)
                continue
            charges = self.charges(trials)
            for trial in mine:
                run, milli_hours = self.runs[trial], charges[trial]
                if agent_view and run.kind in RUN_PREFIX:
                    if run.retry_of:
                        continue
                    if not (self.state(trial) == "cancelled" and self.last[trial].get("unrun")):  # fmt: skip
                        milli_hours = round(run.reserved_node_hours * 1000)
                total, count = total + milli_hours, count + (milli_hours > 0)
        return total, count

    def pool(self, problem: Problem) -> PoolSize:
        """Return a problem's pool: the latest ``pool_extension`` decision, else the problem's own, else the default, plus every cross-problem refund after it.

        A refund (``FlowTools.credit_refunds``, R5-24) is the ``refund`` of a ``budget_allocation`` decision of the problem. One made before the latest
        extension is not added: an extension never lowers the pool, so the one that followed already holds it.
        """
        decisions = read_decisions(self.decisions.path)
        last = max((i for i, d in enumerate(decisions) if d.kind == "pool_extension" and d.target == problem.id), default=-1)  # fmt: skip
        chosen = PoolExtension.model_validate(decisions[last].value) if last >= 0 else problem.pool  # fmt: skip
        base = self.lab.budget.problem.default if chosen is None else PoolSize.model_construct(node_hours=chosen.node_hours_milli, trials=chosen.trials, days=chosen.days)  # fmt: skip
        refunds = [d.value["refund"] for d in decisions[last + 1 :] if d.kind == "budget_allocation" and d.value["problem"] == problem.id and d.value.get("refund")]  # fmt: skip
        return PoolSize.model_construct(node_hours=base.node_hours + sum(r["node_hours_milli"] for r in refunds), trials=base.trials + sum(r["trials"] for r in refunds), days=base.days)  # fmt: skip

    def problem_age(self, problem: Problem) -> timedelta:
        """Return how long ``problem`` has been open on the day clock of gate 7: the time since it was written, less the time it waited on other problems (R5-23, from its ``waiting`` decisions)."""
        now = self.clock()
        waited = sum(((end or now) - start for start, end in waiting_spans(read_decisions(self.decisions.path), problem.id)), timedelta())  # fmt: skip
        return now - datetime.fromisoformat(problem.created_at) - waited

    def ask_waiting_review(
        self, source: str, why: str, only: set[str] | None = None
    ) -> None:
        """Ask the postdoc to review the entry of each problem (of ``only``, if given) that waits on ``source``: ``source`` ``why`` (R5-23; the event ``waiting.review``, journal only).

        Told once for each problem, ``source`` and ``why`` (``why`` names the finding, answer or pull request, and is kept in ``data.why``). What was told is
        in :attr:`warned`, rebuilt from the journal at the start (:meth:`load`), so a restart repeats nothing and a pass reads no journal; the occasion that comes
        back (a pull request that left the pending branch and returned) is not told again.
        """
        for p in list_records(self.notebook, Problem):
            key = ("waiting", p.id, f"{source} {why}")
            if (only is None or p.id in only) and any(w.problem == source for w in p.waits_on) and key not in self.warned:  # fmt: skip
                emit(self.events, "waiting.review", p.id, f"{p.id} waits on {source}, which {why}: review the entry, and clear it with set_waiting if it no longer blocks", data={"agent": "postdoc", "on": source, "why": why})  # fmt: skip
                self.warned.add(
                    key
                )  # after the write: a failed write is tried again at the next pass

    def allocations(self, problem: str) -> dict[str, dict[str, Any]]:
        """Return each student's current allocation on a problem, ``{student: {node_hours_milli, trials, ...}}``: the latest ``budget_allocation`` decision of each."""
        return {
            d.target: d.value
            for d in read_decisions(self.decisions.path)
            if d.kind == "budget_allocation" and d.value["problem"] == problem
        }

    def review_budget(self, problem: Problem) -> int:
        """Return ``budget.review`` of a problem in milli-node-hours: the lab's setting plus every approved ``review_node_hours`` extension (spec Sec. 5.5.1)."""
        return self.lab.budget.review + sum(
            PoolExtension.model_validate(d.value).review_node_hours_milli
            for d in read_decisions(self.decisions.path)
            if d.kind == "pool_extension" and d.target == problem.id
        )

    def check_budgets(
        self,
        kind: str,
        problem: Problem,
        student: str | None,
        need_milli: int,
        need_trials: int,
    ) -> None:
        """Gate 7 (Sec. 5.3): the problem pool, the student's allocation, the site's project budget and the review budget.

        Each is compared with the reserved size of this call on top of what is already charged,
        so a call that fits exactly is accepted. The first that fails refuses. A ``planted`` or ``boundary_test`` run (:data:`LAB_CHECK_KINDS`) is charged to
        ``budget.lab_checks`` of its problem instead of the pool (the refusal never reaches an agent).

        Raises
        ------
        Refusal
            ``budget_problem``, ``budget_student``, ``budget_site`` or ``budget_review`` (a checker's
            ``review_test`` or ``skeptic_rerun``; the review budget is tested after the site's).
        """
        if kind in LAB_CHECK_KINDS and self.spent(kinds=LAB_CHECK_KINDS, problem=problem.id)[0] + need_milli > self.lab.budget.lab_checks:  # fmt: skip
            raise Refusal(
                "budget_problem", f"the lab-check budget of {problem.id} is used up"
            )
        pool = self.pool(problem)
        if kind in POOLED:
            used, count = self.spent(kinds=POOLED, problem=problem.id, agent_view=True)
            if (
                used + need_milli > pool.node_hours
                or count + need_trials > pool.trials
                or self.problem_age(problem) > timedelta(days=pool.days)
            ):
                raise Refusal("budget_problem", f"the pool of {problem.id} has {max(pool.node_hours - used, 0) / 1000:g} node-hours and {max(pool.trials - count, 0)} trials left, and is open for {pool.days} days; this call needs {need_milli / 1000:g} node-hours and {need_trials} trials")  # fmt: skip
        if student is not None:
            used, count = self.spent(student=student, problem=problem.id)
            share = self.allocations(problem.id).get(student, {"node_hours_milli": 0, "trials": 0})  # fmt: skip
            if (
                used + need_milli > share["node_hours_milli"]
                or count + need_trials > share["trials"]
            ):
                raise Refusal("budget_student", f"your allocation on {problem.id} has {max(share['node_hours_milli'] - used, 0) / 1000:g} node-hours and {max(share['trials'] - count, 0)} trials left; ask the postdoc for more")  # fmt: skip
        used, _ = self.spent(site=self.site.site)
        if used + need_milli > self.lab.budget.project[self.site.site]:
            raise Refusal(
                "budget_site", f"the project's budget at {self.site.site} is used up"
            )
        if kind in REVIEW_KINDS:
            used, _ = self.spent(kinds=REVIEW_KINDS, problem=problem.id)
            if used + need_milli > (granted := self.review_budget(problem)):
                raise Refusal("budget_review", f"the review budget of {problem.id} has {max(granted - used, 0) / 1000:g} node-hours left; this call needs {need_milli / 1000:g}. If you cannot finish without this run, do the checks that need none and stop: the lab keeps your assignment open and resumes you once more is approved")  # fmt: skip

    # ----------------------------------------------------------------------------- tools

    def tools(self) -> list[Tool]:
        """Return this package's tools for :func:`autoresearch.lab_tools.make_handler`.

        A skeptic or reviewer gets neither the tool in its list nor a call through (``role``,
        spec Sec. 5.3 gate 1); from phase 2 their trial tool is :meth:`autoresearch.checkers.Checkers.tools`'s ``submit_checker_trial``.
        """
        students = frozenset({"student"})
        return [
            Tool("submit_trial", students, 1, SubmitTrial, self.submit_trial, self.prepare_submit, lambda made: made and made.unlink(missing_ok=True)),
            Tool("cancel_trial", students, 1, CancelTrial, self.cancel_trial),
        ]  # fmt: skip

    def find[R: Record](self, kind: type[R], ident_: str) -> tuple[R, str]:
        """Read a record of any kind from the notebook by id; ``Refusal`` ``not_found`` if there is none (one text for a missing and a malformed id)."""
        try:
            return find_record(self.notebook, kind, ident_)
        except FileNotFoundError:
            raise Refusal("not_found", f"no {kind.KIND} {ident_}") from None

    def left_problems(self, student: str) -> set[str]:
        """Return the problems ``student`` left by an accepted move (``FlowTools.answer_move``) and has not come back to.

        The moves are read in id order, which is their order in time, so a student that moved away and later back has left nothing. This is the one
        rule of "left": a trial (:meth:`check_call`), a new intent, an approach note, a request and a raised share on such a problem are refused, and the lab
        lowers the share there to what the student spent (``FlowTools.lower_replaced_shares``).
        """
        gone: set[str] = set()
        for move in list_records(self.notebook, Move):
            if move.student == student and move.status == "accepted":
                gone = (gone | set(move.left)) - {move.to_problem}
        return gone

    def owed_notes(self, student: str) -> list[Move]:
        """Return the accepted moves of ``student`` whose handoff note for the problem left is still due, oldest first (in the order of the move files, ``moves/MV-<n>.md``; each move's ``notes_due`` lists its approaches in the order of their files, problem first and then id): the one rule of "a moved student owes its note".

        While one is owed the Stop gate blocks the student, its next step is refused (:meth:`refuse_if_leaving`), the postdoc can propose no
        further move, and ``write_handoff`` for an approach of ``notes_due`` settles the note of that approach's problem.
        """
        return [m for m in list_records(self.notebook, Move) if m.student == student and m.status == "accepted" and m.notes_due]  # fmt: skip

    def notes_written(self, student: str, add: Collection[str] = ()) -> set[str]:
        """Return the approaches whose handoff note ``student`` has written, from the lab's own file ``state/agents/<student>/notes_written`` (a JSON list of approach ids); with ``add``, first record those approaches (the approaches of the student on one problem that had ended when its note was written; the one writer, ``FlowTools.write_handoff``). An approach that ends later is owed its own note while the student is not leaving (no ``handoff`` marker yet).

        The note itself (``HO-<problem>``) is shared by the problem's students, and whoever writes next overwrites it, so it cannot say what *this* student wrote.
        A missing file means nothing is written. A file that cannot be read or is not a list of ids is treated the same, so the student is asked for its notes
        again (never skipped, never an error in the Stop gate), and a warning is logged once per file and error type in a process (:data:`warn_once`).
        """
        path = self.state_dir / "agents" / student / "notes_written"
        try:
            data = json.loads(path.read_text())
            if not isinstance(data, list) or not all(isinstance(x, str) for x in data):
                raise TypeError("not a list of approach ids")
            found = set(data)
        except FileNotFoundError:
            found = set()
        except (OSError, ValueError, TypeError) as err:
            warn_once(
                "%s is unreadable (%s): %s is asked for its handoff notes again",
                path,
                type(
                    err
                ).__name__,  # text, not the exception: the same damaged file gives the same arguments, so it is logged once
                student,
            )
            found = set()
        if add:
            path.parent.mkdir(parents=True, exist_ok=True)
            write_durable(path, json.dumps(sorted(found | set(add))))
            found.update(add)
        return found

    def unwritten_notes(self, student: str) -> list[tuple[Approach, Decision]]:
        """Return ``(approach, ending decision)`` for each ended approach of ``student`` that no note of it has covered yet, in the order of their files (problem, then approach id, as text; ``list_records`` reads in path order, ``problems/<problem>/approaches/<id>.md``): the one rule of "a note is owed for each problem on which an approach ended" (D-286).

        The ends are :func:`~autoresearch.records.approach_ends` over all reports (``a.student`` is the ownership test: a replaced student's
        ended approaches stay its own and are never its successor's). An approach is settled once a note of the student covered it (:meth:`notes_written`, the lab's own record, not the shared note): one note covers every approach of the student that had ended on its problem when it was written, so two ends on one problem owe one note, as before, and an end after the note is owed again while the student is not leaving. A problem left by
        a move, and an approach whose note was written after a move, are not counted: :meth:`owed_notes` owes those.
        The Stop gate asks for the first entry. If every note is written but the student is not leaving (no ``handoff`` marker: ``serve`` died between
        the last note and its marker), the last of those approaches outside a problem left by a move is owed again, as it was before D-286: ``write_handoff`` for it rewrites the
        note and writes the marker. ``write_handoff`` reads this list before it writes, and writes no marker while a note for another
        problem than the one it writes is owed (in this list, or after a move: :meth:`owed_notes`), and none after the note that settles a move that keeps the
        session (the student keeps it).

        Two known limits (D-286, no code change). (1) A student that is leaving is not asked (the Stop gate, ``LabView.stop``, asks only a student that is not leaving),
        so an approach that ends between the ``handoff`` marker and the replacement gets no note from anyone: a successor does not inherit an ended approach. (2) The crash
        rule asks again for the last ended approach in that order (problem, then id), which need not be the note written last; the repeat still writes the marker.
        """
        left, noted = self.left_problems(student), self.noted(student)
        ends = approach_ends(
            list_records(self.notebook, Report), read_decisions(self.decisions.path)
        )
        mine = [
            a for a in list_records(self.notebook, Approach) if a.student == student
        ]
        done = self.notes_written(student)
        owed = [(a, d) for a in mine if a.problem not in left and a.id not in noted for x, d in ends if x == a.id]  # fmt: skip
        return [(a, d) for a, d in owed if a.id not in done] or ([] if self.leaving(student) else owed[-1:])  # fmt: skip

    def noted(self, student: str) -> set[str]:
        """Return the approaches of ``student`` whose handoff note was written after a move (``move.noted``): never owed again, and no reason to rest."""
        return {
            a
            for m in list_records(self.notebook, Move)
            if m.student == student
            for a in m.noted
        }

    def leaving(self, student: str) -> bool:
        """Say whether ``student`` is leaving: it wrote a handoff note that brings a fresh agent (the marker of ``write_handoff``, D-084) or its record is ``replaced`` (D-219)."""
        return (self.state_dir / "agents" / student / "handoff").exists() or self.agent_state(student) == "replaced"  # fmt: skip

    def refuse_if_leaving(self, agent: Agent) -> None:
        """Refuse (``invalid``) a new intent, approach note, amendment or trial from a student that is leaving (its successor takes the next step), or that owes a handoff note after a move (:meth:`owed_notes`).

        A student is leaving once it wrote its handoff note (the marker of ``write_handoff``, D-084) or once its record is
        ``replaced``, which the replace sets before the student's wind-down turn (D-219): an intent posted then is hidden
        from every pre-flight (the ``active`` lists leave out a replaced owner's work), its share has gone to the successor,
        and a trial in flight would put off its replacement (``LabView.finished_students``). The check and the replace's write
        of the record are not one step: a call that starts in the same instant as the replace may still pass.
        """
        if self.leaving(agent.lab_id):
            raise Refusal("invalid", "you are being replaced: a fresh student takes the next step (a new intent, approach note, amendment or trial). If your approach has ended and you have not written your handoff note, write it; if the lab asked you to wind down, call wound_down; then stop")  # fmt: skip
        if (
            owed := self.owed_notes(agent.lab_id)
        ):  # a moved student writes the note for the problem it left before anything else (R5-30)
            raise Refusal("invalid", f"write the handoff note for {', '.join(owed[0].notes_due)} first, with write_handoff: you moved away from {', '.join(owed[0].left)}, and the students there need what you learned")  # fmt: skip

    def refuse_if_replaced(self, agent: Agent) -> None:
        """Refuse (``invalid``) an answer owed to others (a key finding's response, a meeting's position) from a student whose record is ``replaced``.

        It owes nothing (:meth:`owed_responses`, :meth:`owed_positions`) and its successor answers nothing in its place (D-263); an answer in its
        wind-down turn could reach the record after the answers were opened. Unlike :meth:`refuse_if_leaving`, a student that only wrote its handoff note may still answer.
        """
        if self.agent_state(agent.lab_id) == "replaced":
            raise Refusal("invalid", "you were replaced: your successor answers nothing that was asked of you, so this answer is not taken. Finish your handoff note, call wound_down if the lab asked you to wind down, then stop")  # fmt: skip

    def check_call(
        self, agent: Agent, arguments: SubmitTrial
    ) -> tuple[Approach, Template, dict[str, Any]]:
        """Gates 1, 2 and 5 of Sec. 5.3: the approach, the key findings owed, the template, the seeds and the overrides (pure checks, run twice per call).

        From phase 2, gate 5 refuses while a pushed key finding of another student awaits this student's response (:meth:`owed_responses`); an open
        question of the student to the finding's author lifts it for that finding until the author answers. Gate 6 (:meth:`require_summary`) is the
        settled-batch rule and is unchanged (Q-TRUST-3 (a)).

        After a leaving student (:meth:`refuse_if_leaving`), an agent whose folders are over the limits (``folder_over``) is refused, so that no
        bundle is made of a clone that is too large: it must delete files before it submits.

        Returns
        -------
        tuple
            The approach record, its template and the parsed overrides.

        Raises
        ------
        Refusal
            ``folder_over``, ``not_found``, ``approach_not_agreed``, ``gate_key_finding`` or ``invalid``.
        """
        self.refuse_if_leaving(agent)
        if reason := self.folder_over(agent.lab_id):
            raise Refusal("folder_over", reason)
        # Gate 1.
        approach, _ = self.find(Approach, arguments.approach)
        if approach.student != agent.lab_id:
            raise Refusal(
                "not_found", f"no approach {arguments.approach}"
            )  # a peer's approach looks like no approach
        if approach.status not in ("agreed", "student_choice_stands"):
            raise Refusal(
                "approach_not_agreed",
                f"{approach.id} is {approach.status}; the postdoc has to agree to it first",
            )
        if (
            approach.problem in self.left_problems(agent.lab_id)
        ):  # the student moved to another problem (``answer_move``): its old share is only waiting to be settled
            raise Refusal(
                "invalid",
                f"you moved away from {approach.problem}: no trial of {approach.id} is run",
            )
        if self.lab.lab.phase >= 2 and (
            owed := self.owed_responses(agent.lab_id)
        ):  # gate 5 (spec Sec. 5.3): before gate 6
            raise Refusal("gate_key_finding", f"{', '.join(f.id for f in owed)} {'is a key finding that asks' if len(owed) == 1 else 'are key findings that ask'} for your response: call respond_key_finding (use, test, stop, no_effect or disagree), or ask its author with ask_finding_author, then try again")  # fmt: skip
        self.require_summary(agent, approach.id)
        template = self.lab.templates.get(arguments.template)
        if template is None or arguments.template != approach.template:
            raise Refusal(
                "invalid",
                f"{approach.id} uses the template {approach.template!r}, not {arguments.template!r}",
            )
        if approach.trial_steps > template.max_steps:
            raise Refusal(
                "invalid",
                f"{approach.trial_steps} steps are more than the template's {template.max_steps}",
            )
        seeds = arguments.seeds
        overrides = self.check_inputs(template, seeds, arguments.overrides)
        if (arguments.commit or arguments.comparison or arguments.minor) and self.lab.lab.phase < 2:  # fmt: skip
            raise Refusal(
                "not_offered", "commit, comparison and minor belong to phase 2"
            )
        if (
            arguments.comparison
            and approach.refines is None
            and approach.ablates is None
        ):
            raise Refusal(
                "invalid",
                f"{approach.id} is neither a refinement nor an ablation, so its batches are no comparison",
            )
        if arguments.comparison and (
            overrides or len(seeds) != self.lab.acceptance.seeds
        ):  # the chosen version is a commit (revision 6 review, finding 12)
            raise Refusal("invalid", f"a comparison takes exactly {self.lab.acceptance.seeds} seeds and no overrides: the chosen version is a commit")  # fmt: skip
        return approach, template, overrides

    def check_inputs(
        self, template: Template, seeds: list[int], texts: list[str]
    ) -> dict[str, Any]:
        """Gate 1's seed check and gate 2 (Sec. 5.3), for a student and for a reviewer: return the parsed overrides.

        Raises
        ------
        Refusal
            ``invalid``: not 1 to ``4 * gpus_per_node`` distinct non-negative seeds, an override twice, or one the gates refuse.
        """
        cap = 4 * self.site.gpus_per_node
        if (
            not 1 <= len(seeds) <= cap
            or len(set(seeds)) != len(seeds)
            or min(seeds) < 0
        ):
            raise Refusal(
                "invalid", f"seeds are 1 to {cap} distinct integers of at least 0"
            )
        try:  # Gate 2: overrides.
            parsed = [parse_override(text) for text in texts]
            overrides = dict(parsed)
            if len(overrides) != len(parsed):
                raise ValueError("an override key is given twice")
            check_overrides(
                overrides, {template.seed_key, template.steps_key}, template.overridable
            )
        except ValueError as error:
            raise Refusal("invalid", str(error)) from error
        return overrides

    def gate3[**Args, Result](
        self, step: Callable[Args, Result], *arguments: Args.args
    ) -> Result:
        """Run a step of gate 3 (the bundle or the import), turning its ``FetchRefused`` into the refusal ``fetch_refused``."""
        try:
            return step(*arguments)
        except FetchRefused as error:
            raise Refusal("fetch_refused", str(error), attack=error.attack) from error

    def prepare_submit(self, agent: Agent, arguments: SubmitTrial) -> Path | None:
        """Gates 1 to 3.2 without the lock: check the call, then bundle the branch in a container (issue ``fetch_holds_the_lab_lock``).

        Writes only ``fetch/<agent>/``, so it needs no lock (spec Sec. 9 serializes the writes of
        ``state/``, the notebook and the repositories). :meth:`submit_trial` checks the call again
        under the lock, so a change made meanwhile is caught.
        """
        approach, _, _ = self.check_call(agent, arguments)
        return None if self.bundle is None else self.gate3(self.bundle, agent, approach)

    def submit_trial(
        self, agent: Agent, arguments: SubmitTrial, bundle: Path | None = None
    ) -> dict[str, Any]:
        """Submit one trial per seed of an approach, after the ten gates of spec Section 5.3, in order.

        Parameters
        ----------
        bundle : pathlib.Path, optional
            What :meth:`prepare_submit` made; the import (gate 3.3 to 3.5) deletes it.

        Returns
        -------
        dict
            ``{trials: [{id, batch, state, waiting_for}], reserved_node_hours}`` (``batch``: the B- id of the Slurm job the trial runs in, D-191); a trial the gates passed
            is ``pending`` and moves on as :meth:`step` finds no hold left.

        Raises
        ------
        Refusal
            The first gate that fails, with its code of Section 5.1.
        """
        try:
            approach, template, overrides = self.check_call(agent, arguments)
            seeds, repo = arguments.seeds, self.root / "project"
            head = self.gate3(
                self.fetch, agent, approach, bundle
            )  # gate 3 (the lab derives the ref; the caller names none)
            commit = arguments.commit or head
            if (
                commit != head
            ):  # an earlier commit of the fetched branch: reachable from the head, and its own tree passes gate 3.4 (a later commit may have removed what breaks a rule)
                try:
                    reachable = lab_git(repo, "merge-base", commit, head) == commit
                except (
                    RuntimeError
                ):  # not a commit of the lab's clone, or unrelated to the head
                    reachable = False
                if not reachable:
                    raise Refusal("invalid", f"commit {commit[:12]} is not reachable from the head of {approach.branch} that the lab fetched")  # fmt: skip
                try:
                    self.gate3(
                        check_tree,
                        repo,
                        commit,
                        self.lab.project.protected_files,
                        self.lab.project.main_branch,
                    )
                except Refusal as error:  # the file may match ``main`` at the head the student sees: say whose tree failed (Q-0031)
                    raise Refusal(error.code, f"commit {commit[:12]} is an earlier commit than the head, and its own tree is checked against the current {self.lab.project.main_branch}: {error.reason}", attack=error.attack) from error  # fmt: skip
            if (
                self.library is not None and self.lab.lab.phase >= 2
            ):  # gate 3.6, phase2 Sec. 2.10: flags, never refuses; the range is what the approach's previous commit lacks
                before = next((r.commit for r in reversed(self.runs.values()) if r.kind == "agent" and r.approach == approach.id), self.lab.project.main_ref)  # fmt: skip
                self.library.flag_citations(
                    self.root / "project", before, commit, agent.lab_id
                )
        finally:
            if bundle is not None:
                bundle.unlink(
                    missing_ok=True
                )  # a refusal before the import leaves no file behind
        # Gate 4: pause. The usage pause and a lab-wide pause (package 9c) record each agent `paused` as they end it.
        if self.agent_state(agent.lab_id) == "paused":
            raise Refusal("paused", "you are paused; wait for the lab to resume you")
        # Gates 5 and 6 (key-finding, summary, checkpoint) and gate 8 (unseen refinements): EXTENSION, phases 2 and 3.
        # Gate 7: budgets. The call joins a batch of the same commit that is still waiting for company (packing),
        # so it is charged the growth of that job's reserved size, not a whole job.
        problem, _ = self.find(Problem, approach.problem)
        steps, comparing, limits = (
            approach.trial_steps,
            arguments.comparison,
            self.lab.budget.approval,
        )
        arms = [
            (commit, approach.branch)
        ]  # a comparison adds the problem's reference, run from the lab's branch (spec Sec. 5.5.4)
        if comparing:
            if self.reference is None:
                raise Refusal(
                    "not_offered",
                    "this lab was started without the reference derivation a comparison needs",
                )
            reference = self.reference(problem, ablating=approach.ablates)
            if reference.commit is None:
                raise Refusal(
                    "invalid",
                    f"{problem.id} has no commit to compare {approach.id} against",
                )
            arms.append((reference.commit, reference.branch))

        def price(pack: bool, whole: bool = False) -> tuple[list[int], int]:
            """Return the call's :meth:`quote` over its arms: ``([one trial's size in each job], growth or, with ``whole``, the jobs' whole size)``."""
            quotes = [self.quote(template, steps, seeds, ("agent", agent.lab_id, c, arguments.template, steps), pack, observed_s=self.observed_s(c, arguments.template, steps), whole=whole) for c, _ in arms]  # fmt: skip
            return [p for sizes, _ in quotes for p in sizes], sum(t for _, t in quotes)

        for pack in (
            not comparing,
            False,
        ):  # one decision: pack unless the packed call is large or dearer; then size the unpacked one
            per_trial, total = price(pack)
            # ``per_batch`` bounds the jobs the call ends up in, earlier trials of a joined job included (D-214); a join that costs more than
            # the call's own jobs (a shared job grown past ``qos.shared.max_gpus`` to a full node) is not made: ``reserved_milli`` rounds each trial
            # up by at most 1 milli, so only a difference above that counts (D-214 review).
            large = (
                max(per_trial) > limits.per_trial
                or price(pack, whole=True)[1] > limits.per_batch
            )
            if not large and not (
                pack and total > price(False)[1] + len(seeds) * len(arms)
            ):
                break
        self.check_budgets(
            "agent", problem, agent.lab_id, total, len(seeds) * len(arms)
        )
        # Gate 8a (spec Sec. 5.3, 5.5.4; D-228): a refinement (the baseline's, and from phase 3 an accepted candidate's) or, from phase 3, an ablation.
        # A round is one comparison batch, counted at submission, and a cancelled one is not given back. Once its rounds (``refinement.max_rounds``,
        # ``ablation.max_rounds``) or, for a refinement, ``refinement.budget_share`` of the pool (spent by its own agent trials, both arms of a
        # comparison included: no hidden run counts, so no hidden time moves this gate) are used, any trial is refused.
        limit = (
            self.lab.refinement.max_rounds
            if approach.refines
            else self.lab.ablation.max_rounds
            if approach.ablates
            else None
        )
        kin = {o.id for o in list_records(self.notebook, Approach) if o.ablates == approach.ablates} if approach.ablates else {approach.id}  # the cap is per ablated approach: every ablation of it counts, a refiled one included  # fmt: skip
        rounds = {(r.approach, r.comparison.round) for r in self.runs.values() if r.approach in kin and r.comparison} if limit else set()  # fmt: skip
        if limit and (len(rounds) >= limit or (approach.refines and self.spent(kinds={"agent"}, approach=approach.id)[0] >= self.lab.refinement.budget_share * self.pool(problem).node_hours)):  # fmt: skip
            raise Refusal("budget_refinement", f"{approach.id} has used its {limit} rounds" + (f" or its {self.lab.refinement.budget_share:g} share of the pool of {problem.id}" if approach.refines else ""))  # fmt: skip
        # Gate 9: large compute. Above per_trial for a trial, per_batch for the whole job the call ends up in (D-214): a request, the trials wait.
        if large and any(r.subject.type == "large_compute" and r.subject.target == approach.id and d is None for r, d in self.approvals()):  # whoever filed it: after a replace it is the old student's until the next step (apply_approvals, D-259)  # fmt: skip
            raise Refusal(
                "duplicate_open",
                f"{approach.id} already has an open approval request for a large batch",
            )
        # Gate 3.7 (D-213): the lab's own Hydra composition of the call at its commit. Here, after the pause, budget and large-compute gates
        # (a call they refuse holds the lab's lock for no child), and not in ``prepare_submit``, which has only a bundle and no commit in ``project/``.
        if template.config and overrides:
            base = [override_arg(template.seed_key, seeds[0]), override_arg(template.steps_key, steps)]  # what the launcher adds; the seeds differ in this value alone  # fmt: skip
            lines = rread.compose_lines(repo, [{"trial": name, "commit": commit, "config": template.config, "overrides": o} for name, o in (("with", [*(override_arg(k, v) for k, v in overrides.items()), *base]), ("without", base))], [])  # fmt: skip
            if lines["with"].get("error") == rread.COMPOSE_HYDRA and not lines["with"].get("option_missing") and "values" in lines["without"]:  # only when the call's own overrides are the cause: every other outcome (no Hydra, limits, deadline, the base configuration) goes on  # fmt: skip
                raise Refusal("invalid", f"the overrides do not compose at commit {commit[:12]} with {template.config}: {lines['with'].get('detail', '').rstrip('.') or 'Hydra refuses them'}; a key the code at that commit does not define cannot be overridden (use a commit that defines it)")  # fmt: skip
        if self.checkers is not None and self.lab.lab.phase >= 2:
            self.checkers.hold(
                approach, commit, arguments.minor
            )  # the early review and its hold (spec Sec. 5.5.3, item 1.2); last, so a refused batch has started no review
        if comparing:
            self.reference(
                problem, publish=True, ablating=approach.ablates
            )  # only now, the gates passed: the reference arm runs from the lab's branch
        trials = [t for arm, (c, branch) in enumerate(arms) for t in self.add_batch("agent", template=arguments.template, overrides=overrides, seeds=seeds, steps=steps, commit=c, branch=branch, problem=problem.id, approach=approach.id, student=agent.lab_id, pack=pack, comparison={"round": len(rounds) + 1, "arm": "reference" if arm else "chosen"} if comparing else None)]  # fmt: skip
        if large:
            self.request_approval(agent.lab_id, approach.id, trials)
        # Gate 10: the job slot and the holds are evaluated now, so the answer shows what waits.
        self.promote()
        return {
            "trials": [{"id": t, "batch": self.runs[t].batch, "state": self.state(t), "waiting_for": self.last[t]["waiting_for"]} for t in trials],
            "reserved_node_hours": total / 1000,
        }  # fmt: skip

    def check_checker_call(
        self, agent: Agent, arguments: SubmitCheckerTrial
    ) -> dict[str, Any]:
        """Gates 1 and 2 of a checker's ``submit_checker_trial`` (pure checks; :meth:`autoresearch.checkers.Checkers.prepare_trial` runs them before it bundles a clone, then the call runs them again).

        Returns
        -------
        dict
            A reviewer's parsed overrides (empty for a skeptic, whose call is checked against its assignment later).

        Raises
        ------
        Refusal
            ``folder_over``, ``paused``, or ``invalid`` (a reviewer's arguments, template, seeds or overrides).
        """
        if reason := self.folder_over(agent.lab_id):
            raise Refusal("folder_over", reason)
        if self.agent_state(agent.lab_id) == "paused":
            raise Refusal("paused", "you are paused; wait for the lab to resume you")
        if agent.role == "skeptic":
            return {}
        if arguments.rerun or arguments.template is None or arguments.seeds is None or (arguments.commit and arguments.branch_tip):  # fmt: skip
            raise Refusal("invalid", "a reviewer's submit_checker_trial gives template, seeds and overrides (and at most one of commit and branch_tip), and no rerun")  # fmt: skip
        if (template := self.lab.templates.get(arguments.template)) is None:
            raise Refusal("invalid", f"no template {arguments.template!r}")
        return self.check_inputs(template, arguments.seeds, arguments.overrides)

    def submit_checker_trial(
        self,
        agent: Agent,
        arguments: SubmitCheckerTrial,
        assignment: Assignment,
        bundle: Path | None = None,
    ) -> dict[str, Any]:
        """Run a checker's ``submit_checker_trial`` (spec Sec. 5.3, gate 1; Sec. 5.5.1, item 5): gates 1, 2, 4, 7 and 10, with no fetch and no approval.

        * **Skeptic:** ``rerun`` names one trial of its assignment's inputs; the lab copies that trial's template, overrides, seed, steps
          and commit, as kind ``skeptic_rerun``, once per assignment (a call refused for its budget does not use it, and a run that a lab
          fault ended and the lab retried does not count).
        * **Reviewer:** ``template``, ``seeds`` and ``overrides`` as a student's, run at the head of its range (or at ``commit``, one of the commits the
          lab asked it to vouch for, ``detail["commits"]``) as kind ``review_test``
          on branch ``review/<RV id>``, with the template's ``max_steps``. With ``branch_tip`` it runs at the tip of that branch instead: the lab
          fetches the branch (gate 3, ``bundle`` is what :meth:`autoresearch.checkers.Checkers.prepare_trial` made) and refuses a tip that does
          not descend from the head or that differs from it in a file outside ``project.test_paths`` (spec Sec. 5.5.3, item 4).

        Both are charged to ``budget.review`` of the assignment's problem (gate 7). A call refused with ``budget_review`` leaves
        ``state/agents/<id>/budget_needed``, which :class:`~autoresearch.checkers.Checkers` reads at the checker's limit (item 3). Gate 9
        (large compute) is a student's: a checker's runs are bounded by ``budget.review``. The caller is
        :meth:`autoresearch.checkers.Checkers.submit_trial`, which has found ``assignment`` and refused a checker whose record is written.

        Raises
        ------
        Refusal
            ``folder_over``, ``paused``, ``invalid`` (arguments of the wrong role, a trial that is not the assignment's, a second
            rerun) or ``budget_review``.
        """
        overrides = self.check_checker_call(agent, arguments)
        problem, _ = self.find(Problem, assignment.problem)
        own = [(t, r) for t, r in self.runs.items() if r.student == agent.lab_id]
        if agent.role == "skeptic":
            if arguments.rerun is None or arguments.template or arguments.seeds or arguments.overrides or arguments.branch_tip or arguments.commit:  # fmt: skip
                raise Refusal("invalid", "a skeptic's submit_checker_trial gives only rerun: one trial of your audit's target")  # fmt: skip
            source = self.runs.get(arguments.rerun)
            if source is None or source.kind != "agent" or arguments.rerun not in assignment.inputs or source.template not in self.lab.templates:  # fmt: skip
                raise Refusal("invalid", f"{arguments.rerun} is not a trial of {assignment.target} that you can run again")  # fmt: skip
            retried = {r.retry_of for r in self.runs.values() if r.retry_of}
            if any(r.kind == "skeptic_rerun" and t not in retried for t, r in own):
                raise Refusal("invalid", "you have made your one rerun")
            kind, name, seeds, steps, commit, branch, approach = "skeptic_rerun", source.template, [source.seed], source.steps, source.commit, source.branch, source.approach  # fmt: skip
            overrides = dict(parse_override(text) for text in source.overrides)
        else:
            template = self.lab.templates[arguments.template]
            kind, name, seeds, steps, approach = "review_test", arguments.template, arguments.seeds, template.max_steps, None  # fmt: skip
            head, branch = (
                assignment.target.split("..")[1],
                "review/" + agent.lab_id.removeprefix("reviewer-"),
            )
            commit = arguments.commit or head
            if arguments.commit and arguments.commit not in assignment.detail.get(
                "commits", []
            ):
                raise Refusal("invalid", f"{arguments.commit[:12]} is none of the commits the lab asked you to vouch for (lab_state lists them)")  # fmt: skip
            if arguments.branch_tip:
                try:
                    commit = self.gate3(
                        self.fetch,
                        agent,
                        Approach.model_construct(branch=branch),
                        bundle,
                    )  # the lab names the branch, as in gate 3 of a student's call
                finally:
                    if bundle is not None:
                        bundle.unlink(missing_ok=True)
                try:
                    lab_git(
                        self.root / "project",
                        "merge-base",
                        "--is-ancestor",
                        head,
                        commit,
                    )
                except RuntimeError:
                    raise Refusal("invalid", f"the tip of {branch} does not descend from the head of your range, {head[:12]}: commit on top of it") from None  # fmt: skip
                # no rename detection: a source file renamed into the test folder still lists its old path
                changed = lab_git(self.root / "project", "diff", "--no-renames", "--name-only", "-z", head, commit)  # fmt: skip
                names = [n for n in changed.split("\0") if n]
                if other := [
                    n
                    for n in names
                    if not any(
                        fnmatch.fnmatch(n, g) for g in self.lab.project.test_paths
                    )
                ]:
                    raise Refusal("invalid", f"the tip of {branch} changes {other[0]}, which is not a test file (project.test_paths); the code under review may not change")  # fmt: skip
        template = self.lab.templates[name]
        _, total = self.quote(
            template, steps, seeds, observed_s=self.observed_s(commit, name, steps)
        )
        try:
            self.check_budgets(kind, problem, None, total, len(seeds))
        except Refusal as refusal:
            if refusal.code == "budget_review":
                write_durable(self.state_dir / "agents" / agent.lab_id / BUDGET_NEEDED, json.dumps({"problem": problem.id, "need_milli": total, "after": len(read_decisions(self.decisions.path))}))  # fmt: skip
            raise
        trials = self.add_batch(kind, template=name, overrides=overrides, seeds=seeds, steps=steps, commit=commit, branch=branch, problem=problem.id, approach=approach, student=agent.lab_id)  # fmt: skip
        self.promote()
        return {
            "trials": [{"id": t, "state": self.state(t), "waiting_for": self.last[t]["waiting_for"]} for t in trials],
            "reserved_node_hours": total / 1000,
        }  # fmt: skip

    # -------------------------------------------------------------------------- packing

    def quote(
        self,
        template: Template,
        steps: int,
        seeds: list[int],
        key: tuple[str, str | None, str, str, int] | None = None,
        pack: bool = False,
        one_job: bool = False,
        observed_s: float | None = None,
        whole: bool = False,
    ) -> tuple[list[int], int]:
        """Return the reserved sizes of a call, in milli-node-hours: ``([one trial's size in each batch], what the call adds to the reservations)``.

        With ``whole``, the second value is instead the whole size of the jobs the call ends up in, the trials it joins included:
        what ``budget.approval.per_batch`` bounds (spec Sec. 2.3, "bounds the money of the whole job", owner Q-BUDGET-1 (a); D-214).

        The one arithmetic for a student's ``submit_trial`` (with its ``key`` and ``pack``, see
        :meth:`lanes`) and for a candidate's hidden runs (``nominate_candidate``: no packing, and
        with ``one_job`` every trial of the call in one job, which then runs them in turn, so
        the size grows with the number of turns, :meth:`job_walltime`). ``observed_s`` is the per-run time
        the runs will be made with (:meth:`observed_s`; ``add_batch`` takes the same).
        """
        lanes, batches = self.lanes(key, seeds, pack, one_job), self.batches()
        # A joined job runs at the slowest ``observed_s`` of all its trials (:meth:`walltime`), so a join is priced as
        # the growth from the job as it is to the job with the new trials (adversarial review of D-088).
        old = [max((o for t in batches[b] if (o := self.runs[t].observed_s)), default=None) if b else None for b, _, _ in lanes]  # fmt: skip
        secs = [self.job_walltime(template, steps, before + len(new), max((o for o in (observed_s, was) if o), default=None)) for (_, before, new), was in zip(lanes, old, strict=True)]  # fmt: skip
        per_trial = [reserved_milli(s, before + len(new), self.node_share(before + len(new))) for s, (_, before, new) in zip(secs, lanes, strict=True)]  # fmt: skip
        total = sum(max(self.job_milli(s, before + len(new)) - (0 if whole else self.job_milli(self.job_walltime(template, steps, before, was), before)), 0) for s, (_, before, new), was in zip(secs, lanes, old, strict=True))  # fmt: skip
        return per_trial, total

    def node_share(self, trials: int) -> Fraction:
        """Return ``f`` of spec Sec. 2.5 for a job of ``trials`` trials, which use ``min(trials, gpus_per_node)`` GPUs at once: a fraction of a node in the shared QOS, else 1 (whole nodes)."""
        shared, gpus = self.site.qos.shared, min(trials, self.site.gpus_per_node)
        return (
            Fraction(gpus, self.site.gpus_per_node)
            if shared and gpus <= shared.max_gpus
            else Fraction(1)
        )

    def job_milli(self, seconds: int, trials: int) -> int:
        """Return a job's reserved size in milli-node-hours: ``trials`` times each one's share (0 for no trials)."""
        return (
            trials * reserved_milli(seconds, trials, self.node_share(trials))
            if trials
            else 0
        )

    def in_job(self, trials: list[str]) -> list[str]:
        """Return the trials of a batch that are, or will be, in its Slurm job: all but those cancelled before its experiment was made (spec Sec. 4, ``pending -> cancelled``: "removed from its batch").

        The one size of a batch: :meth:`charges`, :meth:`lanes` and ``add_batch`` use it, as does
        ``launch`` (which asks Slurm for the ``approved`` ones, none of them cancelled).

        A trial cancelled in an earlier attempt is in no job of a later one (D-256, low finding): its label is not the label of the batch's
        current experiment, or that experiment has ended and a ``pending`` or ``approved`` trial waits to go into the next attempt.
        """
        job = self.experiment.get(self.runs[trials[0]].batch) if trials else None
        again = bool(
            job
            and job["ended"]
            and any(self.state(t) in ("pending", "approved") for t in trials)
        )
        return [t for t in trials if self.state(t) != "cancelled" or (not again and job and (r := self.results.get(t)) is not None and r.experiment_label == job["label"])]  # fmt: skip

    def observed_s(self, commit: str, template: str, steps: int) -> float | None:
        """Return the shortest clean run time in seconds of this commit, template and step count among the runs the lab has seen, or ``None`` if it has seen none (D-088).

        A clean run ended with exit code 0 and has both ``started_at`` and ``finished_at``, on any server. The shortest is used because the trials of a job that runs in turns all report the
        job's start as ``started_at``, so a second-turn trial's ``finished_at - started_at`` covers two
        turns: only the first turn's duration is one run. A run that failed or was cut off is left out.
        Only runs of :data:`~autoresearch.scoring.VISIBLE_KINDS` count: every size made from this number reaches an
        agent (its quote and charge, and a nomination's reserved node-hours, which its pool counts), so a hidden
        run's timing must never move it (security review and adversarial review of D-088).
        """
        spans = [
            (datetime.fromisoformat(r.finished_at) - datetime.fromisoformat(r.started_at)).total_seconds()
            for t, run in self.runs.items()
            if (run.commit, run.template, run.steps) == (commit, template, steps) and run.kind in scoring.VISIBLE_KINDS
            and (r := self.results.get(t)) and r.exit_code == 0 and r.started_at and r.finished_at
        ]  # fmt: skip
        return min((s for s in spans if s > 0), default=None)

    def job_walltime(
        self,
        template: Template,
        steps: int,
        trials: int,
        observed_s: float | None = None,
    ) -> int:
        """Return the requested walltime in seconds of a job of ``trials`` trials: they run ``gpus_per_node`` at a time, so ``ceil(trials / gpus_per_node)`` turns (:func:`walltime_s`, with ``observed_s``).

        A student's batch has at most ``gpus_per_node`` trials (one turn); a candidate's hidden runs,
        one per case and seed, share one job per arm (``nominate_candidate``).
        """
        return walltime_s(
            template, steps, max(1, -(-trials // self.site.gpus_per_node)), observed_s
        )

    def walltime(self, trials: list[str]) -> int:
        """Return the requested walltime in seconds of the job of a batch (its template, steps, trials :meth:`in_job` and the ``observed_s`` its runs were made with, Sec. 2.3).

        Read from the run records, not from the lab's history now, so it is the same at every call
        (approval hash, QOS, charge, launch). A batch that trials joined has the slowest of their ``observed_s``.
        """
        run = self.runs[trials[0]]
        observed = max(
            (o for t in trials if (o := self.runs[t].observed_s)), default=None
        )
        return self.job_walltime(self.lab.templates[run.template], run.steps, len(self.in_job(trials)), observed)  # fmt: skip

    def qos_of(self, seconds: int, trials: int) -> str:
        """Return the QOS of a job of ``trials`` trials (at most ``gpus_per_node`` GPUs at once) and this walltime: the shared one if it applies, else the short one if the walltime fits, else ``full_node``.

        The shared QOS charges only the fraction of the node used (Plan "Packing trials onto
        nodes"), so a batch of at most ``qos.shared.max_gpus`` trials goes there; this is my
        reading, and ``qos.shared: null`` in the site file turns it off.
        """
        shared, short = self.site.qos.shared, self.site.qos.short
        if shared and min(trials, self.site.gpus_per_node) <= shared.max_gpus:
            return shared.name
        return (
            short.name if seconds <= short.max_minutes * 60 else self.site.qos.full_node
        )

    def joinable(self, batch: str, trials: list[str]) -> bool:
        """Whether a batch still waits for company: an agent's batch, every live member ``pending`` with no approval, no experiment yet, not a candidate's."""
        live = self.in_job(trials)
        return (
            bool(live) and batch not in self.experiment and batch not in self.reserved_batch
            and all(self.state(t) == "pending" and not self.last[t].get("approval") and not {"approval", "approval_cap"} & set(self.last[t]["waiting_for"]) and self.runs[t].kind == "agent" for t in live)
        )  # fmt: skip

    def lanes(
        self,
        key: tuple[str, str | None, str, str, int] | None,
        seeds: list[int],
        pack: bool,
        one_job: bool = False,
    ) -> list[tuple[str | None, int, list[int]]]:
        """Split seeds into batches of at most ``gpus_per_node`` (one batch is one job on one node, Sec. 4.1), or with ``one_job`` into one batch of all of them.

        With ``pack`` the first batch is the oldest one of this ``key`` (kind, student, commit,
        template, steps) that is still :meth:`joinable` and has room: spec Sec. 2.3, "a part-filled
        batch is held ``packing.wait_minutes`` for trials of the same commit and template". The key
        adds the kind, the student (a failure and a charge stay with one student, Plan) and the
        steps (the walltime of a job is that of every trial in it).

        Returns
        -------
        list of tuple
            ``(batch id or None for a new batch, trials the batch already holds in its job (:meth:`in_job`), the new seeds)``.
        """
        size, joined, rest = (
            max(1, len(seeds)) if one_job else self.site.gpus_per_node,
            [],
            list(seeds),
        )
        for batch, trials in sorted(self.batches().items()) if pack else []:
            run, live = self.runs[trials[0]], self.in_job(trials)
            if self.joinable(batch, trials) and (run.kind, run.student, run.commit, run.template, run.steps) == key and len(live) < size:  # fmt: skip
                joined, rest = (
                    [(batch, len(live), rest[: size - len(live)])],
                    rest[size - len(live) :],
                )
                break
        return joined + [
            (None, 0, rest[i : i + size]) for i in range(0, len(rest), size)
        ]

    def add_batch(
        self, kind: str, *, template: str, overrides: dict[str, bool | int | float | str] | list[dict[str, bool | int | float | str]], seeds: list[int],
        steps: int, commit: str, branch: str, problem: str | None = None, approach: str | None = None,
        student: str | None = None, retry_of: list[str] | None = None, src: Path | dict[str, Any] | list[Path | dict[str, Any]] | None = None,
        pack: bool = False, reservation: str | None = None, observed_s: float | None = None,
        comparison: dict[str, Any] | None = None,
    ) -> list[str]:  # fmt: skip
        """Create the runs of one submission, every trial ``pending`` (the one path for agent and lab-launched kinds).

        Seeds are split into batches of ``gpus_per_node`` (:meth:`lanes`); each new batch gets the
        next ``B-`` id, or the next ``HB-`` id (its own sequence, so an agent's batch ids do not
        show when hidden batches were made) if the kind runs on the hidden server. A kind the lab
        launches itself (``full_eval``, ``locked_test``, ``planted``, ``noise``, ``baseline``)
        calls this directly with no student; its overrides may set any key but the seed, the
        steps and ``hydra.run.dir``, and it runs on the hidden server if
        :data:`~autoresearch.trial.RUN_PREFIX` says so.

        Parameters
        ----------
        kind : str
            A run kind. Only ``agent`` has gates; every other caller is the lab.
        template : str
            A key of ``templates``.
        overrides : dict or list of dict
            Scalar Hydra overrides, already checked by the caller for an agent. A list gives one dict
            per seed, in the order of ``seeds`` (a candidate's hidden runs: the overrides of the run's
            case, so a run's record holds its case in ``overrides``; also a rerun of several cases).
        seeds : list of int
            One trial per entry (the seed of that trial; a seed repeats when ``overrides`` is a list).
        steps : int
            Training steps.
        commit, branch : str
            The commit all trials run, and the branch it is on.
        problem, approach, student : str, optional
            Ids; none for a lab-launched kind.
        retry_of : list of str, optional
            For each seed the run it repeats (same id letter): :meth:`retry_lab_faults`, and a
            candidate's failed hidden seed.
        src : pathlib.Path or dict or list, optional
            Folder of hidden cases or planted methods, or a planted run's dict (:func:`autoresearch.scoring.create_run`); a list
            gives one per seed, in the order of ``seeds`` (the planted runs, each with its own case's inputs).
        pack : bool
            Join a batch of the same commit and template that is still waiting for company
            (``submit_trial`` does, unless its call needs approval).
        reservation : str, optional
            A candidate id given to :meth:`reserve`: the new batch holds every trial of the call
            (one job, which runs them in turn, :meth:`job_walltime`) and fills one of its reserved
            slots; the batches go to Slurm together (spec Sec. 4, rule 6). With ``retry_of`` it is a
            rerun of failed hidden seeds, made after the reservation was filled: one job per arm that
            reuses the arm's slot, at most :data:`RERUNS_PER_ARM` times for each of the reserved jobs.
        comparison : dict, optional
            ``{round, arm}`` for a batch of a refinement's comparison (:class:`~autoresearch.records.Comparison`); kept in the run records.
        observed_s : float, optional
            The per-run seconds the job is sized with, given when the caller has already made a
            reservation with it (``nominate_candidate``: the slower of the two arms, so both jobs
            ask the reserved walltime; ``None`` there means none was known, never "look it up": the job must
            ask exactly what the reservation holds). Default without a reservation: :meth:`observed_s` of this
            commit, template and steps.

        Returns
        -------
        list of str
            The new trial ids, in seed order.

        Raises
        ------
        ValueError
            If ``reservation`` is unknown, released or (without ``retry_of``) already filled, or the
            seeds need more batches than it reserved jobs (or reruns, with ``retry_of``).
        """
        tpl, made = self.lab.templates[template], []
        if observed_s is None and reservation is None:
            observed_s = self.observed_s(commit, template, steps)
        lanes = self.lanes((kind, student, commit, template, steps), seeds, pack, reservation is not None)  # fmt: skip
        if reservation is not None:
            held, mine = self.reservations.get(reservation), [b for b, o in self.reserved_batch.items() if o == reservation]  # fmt: skip
            used = sum(bool(self.runs[self.batches()[b][0]].retry_of) == bool(retry_of) for b in mine)  # the batches of the same sort: first jobs or reruns  # fmt: skip
            if not held or held["released"] or (held["filled_at"] and not retry_of) or len(lanes) + used > held["jobs"] * (RERUNS_PER_ARM if retry_of else 1):  # fmt: skip
                raise ValueError(
                    f"{reservation} has no room for {len(lanes)} more batches"
                )
        pending = (
            self.pulls.pending(commit) if self.pulls else []
        )  # the open pull requests the commit holds (spec Sec. 5.5.6, item 5)
        repeats = iter(
            retry_of or [None] * len(seeds)
        )  # the lanes keep the order of the seeds
        cases = iter(
            overrides if isinstance(overrides, list) else [overrides] * len(seeds)
        )
        sources = iter(src if isinstance(src, list) else [src] * len(seeds))
        for batch, before, new in lanes:
            if batch is None:
                batch = next_state_id(
                    "HB" if kind in RUN_PREFIX else "B",
                    (r.batch for r in self.runs.values()),
                )
            for seed in new:
                record = {
                    "batch": batch, "lab": self.lab.lab.instance, "site": self.site.site, "problem": problem,
                    "approach": approach, "student": student, "commit": commit, "branch": branch,
                    "pending_capabilities": pending, "evaluator": self.provenance["evaluator"],
                    "config_commits": self.provenance["config_commits"], "data_sha256": self.provenance["data_sha256"],
                    "template_sha256": hashlib.sha256(json.dumps([tpl.model_dump(mode="json", include=SCORED_TEMPLATE_KEYS), self.lab.project.working_evaluator.path], sort_keys=True).encode()).hexdigest(),
                    "observed_s": observed_s,
                    "reserved_node_hours": reserved_milli(self.job_walltime(tpl, steps, before + len(new), observed_s), before + len(new), self.node_share(before + len(new))) / 1000,
                    "review_required": self.lab.lab.phase >= 2, "retry_of": next(repeats), "comparison": comparison,
                }  # fmt: skip
                trial = create_run(
                    self.state_dir, self.root / "trials", kind, record=record, src=next(sources), template=template,
                    image=tpl.image, entry=tpl.entry, seed_key=tpl.seed_key, seed=seed, steps_key=tpl.steps_key,
                    steps=steps, outputs=tpl.outputs, overrides=next(cases),
                    overridable=tpl.overridable if kind == "agent" else None,
                )  # fmt: skip
                self.runs[trial] = read_state_json(
                    self.state_dir / "runs" / trial / "run.json", RunRecord
                )
                if (
                    reservation is not None and batch not in self.reserved_batch
                ):  # after the run exists: a crash leaves no tag on a batch id that is free
                    emit(self.events, "trial.reserved", batch, f"{batch} fills the slots of {reservation}", data={"owner": reservation, "hidden": True})  # fmt: skip
                    self.reserved_batch[batch] = reservation
                self.move([trial], "pending")
                made.append(trial)
        return made

    # --------------------------------------------------------------------------- approvals

    def approvals(self) -> list[tuple[ApprovalRequest, Any]]:
        """Return every approval request with its decision entry (``None`` while it is open), from the files and the log."""
        decided = {
            d.target: d
            for d in read_decisions(self.decisions.path)
            if d.kind == "approval"
        }
        found = [
            read_state_json(p, ApprovalRequest)
            for p in sorted(
                (self.state_dir / "approvals").glob("AR-*.json"), key=numeric_order
            )
        ]
        return [(request, decided.get(request.id)) for request in found]

    def addressee(self, request: ApprovalRequest) -> str:
        """Return the student that a decision on ``request`` is addressed to: for a large-compute request the student its approach has now (the request follows its approach, D-259), else who filed it."""
        if (
            request.subject.type == "large_compute"
            and request.subject.target.startswith("A-")
        ):
            return self.find(Approach, request.subject.target)[0].student
        return request.requested_by

    def hidden_requests(self) -> set[str]:
        """Return the ids of the approval requests whose subject is hidden (:attr:`Subject.hidden`): the one list that every view of approvals, events and decisions to the postdoc, a student or the stand-in leaves out. The owner's console and the request's own investigator are shown them."""
        return {r.id for r, _ in self.approvals() if r.subject.hidden}

    def subject(self, approach_id: str, trials: list[str]) -> Subject:
        """Build a gate-9 ``large_compute`` subject from the pending trials (Sec. 3.4): the one function for issuing and for checking.

        ``base`` is the approach's ``record_sha256``; ``change`` is the trials' stable inputs,
        sorted, with the batch's reserved size, so the hash does not depend on trial ids.
        """
        approach, body = self.find(Approach, approach_id)
        specs = [
            {
                "template": r.template, "overrides": r.overrides, "seed": r.seed, "steps": r.steps, "commit": r.commit,
                "nodes": 1, "gpus": 1, "walltime_s": self.walltime([t]),
            }
            for t, r in ((t, self.runs[t]) for t in trials)
        ]  # fmt: skip
        reserved = sum(round(self.runs[t].reserved_node_hours * 1000) for t in trials)
        return Subject(type="large_compute", target=approach_id, base=record_sha256(approach, body), change=batch_change(specs, reserved))  # fmt: skip

    def request_approval(
        self, student: str, approach_id: str, trials: list[str]
    ) -> None:
        """File a ``large_compute`` request for trials and hold them ``pending`` for it (gate 9).

        If the student already has ``communication.max_open_requests`` open requests, no request is
        filed: the trials wait with ``waiting_for: approval_cap`` and no request id, and :meth:`step`
        files it when one closes (Sec. 5.1).
        """
        opened = sum(
            1 for r, d in self.approvals() if r.requested_by == student and d is None
        )
        if opened >= self.lab.communication.max_open_requests:
            self.move(trials, "pending", waiting_for=["approval_cap"], approval=None)  # no request holds them: one that went stale (apply_approvals) must not be kept as theirs  # fmt: skip
            return
        number = self.file_approval(student, self.subject(approach_id, trials))
        self.move(trials, "pending", waiting_for=["approval"], approval=number)

    def file_approval(self, requested_by: str, subject: Subject, note: str = "") -> str:
        """Write an approval request for a subject and raise ``approval.needed``; return its ``AR`` id (the one writer of ``state/approvals/``)."""
        number = next_state_id(
            "AR", (p.name for p in (self.state_dir / "approvals").glob("AR-*.json"))
        )
        request = ApprovalRequest.issue(
            id=number, requested_by=requested_by, created_at=utc_now(), note=note, subject=subject
        )  # fmt: skip
        write_state_json(self.state_dir / "approvals" / f"{number}.json", request)
        emit(
            self.events,
            "approval.needed",
            number,
            f"{subject.type} request {number} from {requested_by}",
            data={
                "agent": requested_by,
                **({"hidden": True} if subject.hidden else {}),
            },  # the request concerns hidden cases: owner only (spec Sec. 8)
        )
        return number

    def apply_approvals(self) -> None:
        """Act on the professor's decisions (Sec. 7), each at most once, and file requests the cap deferred.

        1. **Reject or send back:** the trials held for the request become ``rejected``.
        2. **Approve:** the subject is rebuilt from the held trials with the function that issued it
           and its hash compared with the request's. Equal: the approval hold is released. Different
           (the approach changed, a trial was cancelled, the template changed): a ``stale`` entry
           closes the request and a new request is filed for what the trials are now.
        3. **Moot request:** an open request none of whose trials is still pending is closed as ``stale``.
        4. **Handed request:** an open request whose approach now belongs to another student than the one who filed it
           (:meth:`~autoresearch.flow_tools.FlowTools.close_replaced`) is closed as ``stale`` at once and filed again, with the same
           subject, in the name of the approach's student (:meth:`owners`), so that it counts against that student's cap and
           ``approval.needed`` is addressed to it. (The hand-over does not change the subject's hash: ``student`` and ``amendments`` are lab-owned fields.)
        5. **Deferred requests** (``approval_cap``) are filed when the student that owns the trials is under the cap.

        Every request filed here is filed as the owner of its trials (:meth:`owners`), not as ``run.student``, which stays the submitter.
        """
        holding = [
            t for t, d in self.last.items()
            if d["state"] == "pending" and {"approval", "approval_cap"} & set(d["waiting_for"])
        ]  # an approved trial that waits for something else keeps its ``approval`` and is not held here  # fmt: skip
        owners = (
            self.owners() if holding else {}
        )  # reads every approach record: only when something is held
        held: dict[str, list[str]] = defaultdict(list)
        for trial in holding:
            held[self.last[trial].get("approval") or f"cap:{owners[trial]}:{self.runs[trial].approach}"].append(trial)  # fmt: skip
        for request, decision in self.approvals():
            if (
                request.subject.type != "large_compute"
                or not request.subject.target.startswith("A-")
            ):
                continue  # a budget or pool request holds no trials; FlowTools.apply_approved acts on it
            trials = sorted(
                t
                for t in held.get(request.id, [])
                if "approval" in self.last[t]["waiting_for"]
            )
            if decision is None or decision.value == "stale":
                if decision is None and not trials:
                    append_decision(self.decisions, kind="approval", by="lab_manager", target=request.id, value="stale", reason="no trial is waiting for it any more", request_sha256=request.sha256)  # fmt: skip
                elif (
                    decision is None
                    and (owner := owners[trials[0]]) != request.requested_by
                ):  # all its trials are on one approach
                    append_decision(self.decisions, kind="approval", by="lab_manager", target=request.id, value="stale", reason=f"its approach was handed to {owner}", request_sha256=request.sha256)  # fmt: skip
                    self.request_approval(owner, request.subject.target, trials)
                continue
            if not trials:
                continue
            if decision.value in ("reject", "send_back"):
                self.move(trials, "rejected", approval=request.id)
            elif decision.request_sha256 == request.sha256 == canonical_sha256(self.subject(request.subject.target, trials).model_dump(mode="json")):  # fmt: skip
                self.move(trials, "pending", approval=request.id)
            else:
                append_decision(self.decisions, kind="approval", by="lab_manager", target=request.id, value="stale", reason="what was approved changed before it was applied", request_sha256=request.sha256)  # fmt: skip
                self.request_approval(owners[trials[0]], request.subject.target, trials)
        for key, trials in held.items():
            if key.startswith("cap:"):
                _, student, approach = key.split(":")
                self.request_approval(student, approach, sorted(trials))

    # ------------------------------------------------------------------------------ holds

    def batches(self) -> dict[str, list[str]]:
        """Return every batch with its trial ids in id order (computed afresh; the index holds trials, not batches)."""
        found: dict[str, list[str]] = defaultdict(list)
        for trial in sorted(self.runs):
            found[self.runs[trial].batch].append(trial)
        return found

    def approach_trials(self, approach: str, kinds: frozenset[str]) -> list[str]:
        """Return the ids of the trials of ``approach`` whose run kind is in ``kinds``, in id order.

        The one source of "the trials of an approach" (console plan R1). Hidden runs carry approach
        ids too (:meth:`~autoresearch.trial_tools.TrialTools.nominate_candidate` gives both arms of a
        candidate an approach, the incumbent's among them), so every rule an agent can observe passes
        ``frozenset({"agent"})`` and a page shown to the stand-in passes ``scoring.VISIBLE_KINDS``.
        """
        return sorted(
            t
            for t, r in self.runs.items()
            if r.approach == approach and r.kind in kinds
        )

    def owners(self) -> dict[str, str]:
        """Return ``{trial: the student who may act on it and is told about it now}`` for every run: the one rule of who owns a run.

        An ``agent`` run on an approach belongs to the approach's current student, so after a replace
        (:meth:`~autoresearch.flow_tools.FlowTools.close_replaced`) the successor of a handed approach owns the trials its predecessor
        submitted: it may cancel them and is woken when they settle. Every other run (a checker's own, a hidden kind, a run with no
        approach or whose approach was not handed) belongs to ``run.student``, which stays the submitter. Visibility, wake-ups and
        cancelling go through this; spend, shares, job limits and packing keep ``run.student`` (D-251). Read once per call by a
        caller that loops: it reads every approach record.
        """
        current = {a.id: a.student for a in list_records(self.notebook, Approach)}
        return {t: current.get(r.approach, r.student) if r.kind == "agent" else r.student for t, r in self.runs.items()}  # fmt: skip

    def summary_due(self, approach: str) -> dict[str, Any] | None:
        """Return ``{"batch": "B-...", "seq": int}`` if the student of ``approach`` owes a summary, else ``None`` (console plan R2).

        Due means: a batch of the approach's ``agent`` trials settled (:meth:`record_state`) at journal position
        ``seq``, later than the approach's last ``checkpoint.posted`` event; the approach is ``agreed`` or
        ``student_choice_stands`` and has not ended (:func:`~autoresearch.records.approach_ends`; a stopped approach is not due, D-283); and its student is not ``replaced``. Positions, not times,
        are compared, so a checkpoint in the same second as the batch is ordered. ``seq`` moves with every
        hidden event, so it is for the lab and the owner's console, never for an agent.
        """
        settled = self.settled.get(approach)
        if settled is None or settled[1] < self.posted.get(approach, 0):
            return None
        record, _ = self.find(Approach, approach)
        ended = any(a == approach for a, _ in approach_ends(list_records(self.notebook, Report), read_decisions(self.decisions.path)))  # fmt: skip
        if record.status not in ("agreed", "student_choice_stands") or ended or self.agent_state(record.student) == "replaced":  # fmt: skip
            return None
        return {"batch": settled[0], "seq": settled[1]}

    def owed_responses(self, student: str) -> list[Finding]:
        """Return the key findings whose response ``student`` owes: gate 5 of spec Sec. 5.3, the one place that says so.

        Owed: a pushed key finding (``route`` not ``none``, claim released) whose sealed file (``state/sealed/<F-id>.json``, :mod:`autoresearch.sealed`)
        expects ``student``, who has no response (sealed or unsealed) and no unanswered question to its author: the open question satisfies the
        gate until it is answered (Plan L370), but only while the finding is not retracted and the response deadline has not passed (so a question to an author that never answers, or was replaced, holds the gate no longer than that). A replaced student owes nothing. A retraction opens the file again with the students whose
        response relied on the finding, so they owe it again (:meth:`~autoresearch.flow_tools.FlowTools.set_finding_status`).
        """
        if self.agent_state(student) == "replaced":
            return []
        owed, now = [], utc_now(self.clock().timestamp())
        for f in list_records(self.notebook, Finding):
            sealed = (
                read_sealed(self.state_dir, f.id)
                if f.route != "none" and f.claim_released
                else None
            )
            if sealed and student in sealed.expected and student not in sealed.entries and student not in f.responses and not any(q.by == student and not q.answered and f.status != "retracted" and now < sealed.deadline for q in f.questions):  # fmt: skip
                owed.append(f)
        return owed

    def owed_positions(self, agent: str) -> list[str]:
        """Return the meetings whose position ``agent`` owes now: the Stop gate of spec Sec. 5.4 and Sec. 10, item 11 (D-226), the one place that says so.

        Owed: the meeting's record says ``positions`` and its sealed file (:mod:`autoresearch.sealed`) is of the same round (a crashed synthesis can leave the file one round ahead, where the agent could not give its position), is still sealed, expects ``agent`` and has no entry from it, and its deadline has not passed
        (after it the lab unseals without the position, so it holds the gate no longer). A replaced agent owes nothing.
        """
        if self.agent_state(agent) == "replaced":
            return []
        now = utc_now(self.clock().timestamp())
        found = ((m, read_sealed(self.state_dir, m.id)) for m in list_records(self.notebook, Meeting) if m.status == "positions")  # fmt: skip
        return [m.id for m, s in found if s and s.round == m.round and s.unsealed_at is None and agent in s.expected and agent not in s.entries and now < s.deadline]  # fmt: skip

    def require_summary(self, agent: Agent, approach: str) -> None:
        """Refuse with ``gate_checkpoint`` while ``agent`` owes a summary of ``approach``; the text names only a ``B-`` batch of its own trials.

        The one refusal of ``submit_trial`` (:meth:`check_call`), ``nominate_candidate`` and ``submit_report``. A paused
        agent is not asked: gate 4 refuses it as before. The Stop gate is not part of this rule, so the rule can
        never keep an agent from stopping (console plan R2).
        """
        if (owed := self.summary_due(approach)) and self.agent_state(
            agent.lab_id
        ) != "paused":
            raise Refusal("gate_checkpoint", f"batch {owed['batch']} of {approach} has settled since your last summary: call post_checkpoint (what you tried and what it showed, your dead ends, what you do next and why), then try again")  # fmt: skip

    def reserve(self, owner: str, jobs: int, walltime_s_: int) -> None:
        """Reserve ``jobs`` job slots for a nominated candidate's runs (spec Sec. 4, rule 6; called by ``nominate_candidate``).

        Until the runs are made and promoted, no new student job may take a slot the reservation
        needs (:meth:`promote` counts the reserved jobs as running); the batches made with
        ``add_batch(..., reservation=owner)`` go to Slurm together when every slot is free. The
        slots are freed when the reservation is released (the verdict), or, when
        ``evaluation.verdict_release_minutes`` is set, ``walltime_s_`` after the fill, times
        ``1 + RERUNS_PER_ARM`` (the jobs and a rerun of each), even if a job ends sooner, so no
        wait an agent sees depends on how long a hidden run took or on whether one was rerun (spec
        Sec. 3.4; :meth:`holding`).

        Raises
        ------
        Refusal
            ``invalid`` if ``jobs`` is more than ``jobs.total_max``: such a reservation could never be
            filled, so the candidate would wait for ever (issue ``candidate_needs_more_jobs_than_the_cap``).
        ValueError
            If the candidate already has a reservation or ``jobs`` is below 1. A reservation that was
            released before any of its batches was in a job (a failed nomination) does not count: the
            candidate is reserved again, and the old batches, all cancelled, stop counting as its own.
            A released reservation that has a batch in a job stays closed (:meth:`add_batch` refuses it).
        """
        if self.lab.jobs.total_max is not None and jobs > self.lab.jobs.total_max:
            raise Refusal("invalid", f"{owner} needs {jobs} job slots but jobs.total_max is {self.lab.jobs.total_max}, so it could never run")  # fmt: skip
        held = self.reservations.get(owner)
        spent = held and any(self.in_job(ts) for b, ts in self.batches().items() if self.reserved_batch.get(b) == owner)  # fmt: skip
        if jobs < 1 or (held and (not held["released"] or spent)):
            raise ValueError(
                f"{owner} already has a reservation, or {jobs} is not a number of jobs"
            )
        self.reserved_batch = {
            b: o for b, o in self.reserved_batch.items() if o != owner
        }
        emit(self.events, "trial.reservation", owner, f"{jobs} job slots reserved for {owner}", data={"jobs": jobs, "walltime_s": walltime_s_, "hidden": True})  # fmt: skip
        self.reservations[owner] = {
            "jobs": jobs,
            "walltime_s": walltime_s_,
            "filled_at": None,
            "released": False,
        }

    def release(self, owner: str) -> None:
        """Give a reservation up; its slots are free again at once, and every run of its batches that is still ``pending`` is cancelled.

        A reservation given up before its jobs were accepted (a failed nomination) marks those runs ``unrun``:
        nothing was ever in a job, so the agents' counters do not charge them (:meth:`spent`). Any other run of
        a candidate keeps its reserved-size charge in the agents' view whatever happens to it (Q-BUDGET-2 (a)),
        so a counter never shows how the evaluation went.
        """
        if owner in self.reservations and not self.reservations[owner]["released"]:
            for batch, trials in self.batches().items():
                if self.reserved_batch.get(batch) == owner:
                    self.move([t for t in trials if self.state(t) == "pending"], "cancelled", **({} if self.reservations[owner]["filled_at"] else {"unrun": True}))  # fmt: skip
            emit(
                self.events,
                "trial.reservation_released",
                owner,
                f"the slots of {owner} are released",
                data={"hidden": True},
            )
            self.reservations[owner]["released"] = True

    def occupies(self, batch: str, trials: list[str]) -> bool:
        """Whether a batch takes a job slot: a trial of it is in its job, or its experiment has not ended."""
        return any(self.state(t) in IN_JOB for t in trials) or (batch in self.experiment and not self.experiment[batch]["ended"])  # fmt: skip

    def holding(self, owner: str) -> bool:
        """Whether a reservation still holds its slots (spec Sec. 4, rule 6).

        The slots are held from the nomination until the verdict, so a rerun of a failed hidden seed
        (:data:`RERUNS_PER_ARM`) reuses its arm's slot and no wait an agent sees shows that one happened: with
        ``evaluation.verdict_release_minutes`` ``None`` (the default) until the reservation is released
        (:meth:`release`, when the verdict is given); with it set, once filled, until the reserved walltime of
        the job and of its reruns has passed after the fill, whether or not the verdict came sooner (Sec. 3.4).
        """
        held = self.reservations[owner]
        if (
            held["filled_at"]
            and self.lab.evaluation.verdict_release_minutes is not None
        ):
            return self.clock() < datetime.fromisoformat(held["filled_at"]) + timedelta(seconds=held["walltime_s"] * (1 + RERUNS_PER_ARM))  # fmt: skip
        return not held["released"]

    def touched(self, *items: str) -> list[Approach]:
        """Return the approaches that a change to any of ``items`` (``P-``, ``I-``, ``DIR-`` or ``A-`` ids) touches (spec Sec. 10, item 2; D-224, D-2xx).

        Computed from the lab's own records, not the_lab.api's idea graph: every approach on a problem that is an item or has an item as its
        direction, every approach that is an item, and every approach whose ``builds_on`` names an idea card that is an item or has an item as its direction; then, repeated
        until nothing is added, every approach whose ``builds_on`` names a touched approach, whose ``refines`` names a candidate of a touched approach
        (a refinement is work built on the candidate) or whose ``ablates`` names a touched approach. An ``A-`` item is therefore touched itself, with the work built on it.
        """
        wanted = set(items)
        problems = {
            p.id
            for p in list_records(self.notebook, Problem)
            if wanted & {p.id, p.direction}
        }
        cards = {
            c.id
            for c in list_records(self.notebook, IdeaCard)
            if wanted & {c.id, c.direction}
        }
        approaches = list_records(self.notebook, Approach)
        owner, self.unreadable_candidates = {}, set()
        for path in self.candidate_dir.glob("*/C-*.json"):
            try:
                owner[path.stem] = Candidate.model_validate_json(
                    path.read_bytes()
                ).approach
            except (
                ValueError,
                OSError,
            ) as error:  # one damaged file: the approaches that refine that candidate count as touched (fail closed)
                logger.error(
                    "%s cannot be read, so the approaches that refine it count as touched: %s",
                    path.name,
                    error,
                )
                self.unreadable_candidates.add(path.stem)
        parents = lambda a: {*a.builds_on, owner.get(a.refines), a.ablates} - {None}  # noqa: E731
        found = {
            a.id
            for a in approaches
            if a.id in wanted
            or a.problem in problems
            or cards & set(a.builds_on)
            or a.refines in self.unreadable_candidates
        }
        while more := {a.id for a in approaches if a.id not in found and found & parents(a)}:  # fmt: skip
            found |= more
        return [a for a in approaches if a.id in found]

    def tags(self) -> dict[str, set[str]]:
        """Return ``{tag: ids of the agent trials}`` for the blocking tags the professor's decisions set (spec Sec. 4; from phase 3, else none).

        Derived from the decision log, so a restart finds the same tags and nothing is stored twice; kept for as long as the two logs have not grown
        (one computation per step, however many pages and passes ask).

        - ``refinement_reversed``: the trials of an approach with a ``refinement_reversal`` decision (:meth:`FlowTools.tag_work`).
        - ``alert_hold``: the trials that an ``alert_hold`` decision names, and every finished trial whose commit holds the suspect version of its alert
          (:meth:`alert_holds`; a trial that was still running at the decision is held when it ends). It lifts only when a human (the professor or the stand-in)
          clears the alert: a postdoc's ``clear_alert`` lets new trials go (gate 10) and leaves this hold.
        - ``built_on_rejected``: the trials of the approaches built on an approach whose report the professor's current mark rejects
          (:meth:`touched`; the rejected approach's own trials are not tagged, its approach has ended).

        A record that cannot be read is logged and fails closed: an alert holds every finished trial, and a damaged rejection or candidate record makes the result
        ``underived`` (every trial not counted yet stays where it is) until it is mended; such a result is not kept.
        """
        if self.lab.lab.phase < 3:
            return {}
        stamp = (self.decisions.seq, self.events.seq)
        if self.tag_cache[0] == stamp:
            return self.tag_cache[1]
        decisions = read_decisions(self.decisions.path)
        cleared = self.cleared_alerts(human=True)
        agent = {t: r.approach for t, r in self.runs.items() if r.kind == "agent"}
        finished = {t for t in agent if t in self.last and self.state(t) in FINISHED}
        reversed_ = {d.target for d in decisions if d.kind == "refinement_reversal"}
        held = {t for d in decisions if d.kind == "alert_hold" and d.target not in cleared for t in d.value["trials"]}  # fmt: skip
        built: set[str] = set()
        failed, self.unreadable_candidates = (
            False,
            set(),
        )  # what :meth:`touched` finds below
        for d in decisions:
            try:
                if d.kind == "alert_hold" and d.target not in cleared:
                    alert = self.find(Alert, d.target)[0]
                    held |= {
                        t for t in finished if self.alert_holds(t, [alert], self.trees)
                    }
                elif d.kind == "mark" and getattr(current_mark(decisions, d.target), "value", None) == "rejected_by_professor":  # fmt: skip
                    rejected = self.find(Report, d.target)[0].approach
                    built |= {a.id for a in self.touched(rejected) if a.id != rejected}
            except Exception:  # fail closed: what could not be derived holds trials, and nothing new counts meanwhile
                logger.exception("the tag of %s could not be derived", d.target)
                failed = True
                if d.kind == "alert_hold":
                    held |= (
                        finished  # as ``open_alerts`` does for an alert it cannot read
                    )
        failed |= bool(self.unreadable_candidates)
        tags = {
            "refinement_reversed": {t for t, a in agent.items() if a in reversed_},
            "alert_hold": held,
            "built_on_rejected": {t for t, a in agent.items() if a in built},
        }
        if failed:  # a rejection's descendants may be unknown: no trial that is not counted yet is promoted, and a held one stays held
            tags["underived"] = {
                t for t in agent if t in self.last and self.state(t) != "counted"
            }
        else:  # a result with errors is made again at the next call
            self.tag_cache = (stamp, tags)
        return tags

    def open_changes(self) -> list[ApprovalRequest]:
        """Return the ``direction_change`` requests the lab has not closed (D-224).

        A request is closed when ``FlowTools.apply_approved`` has written its ``direction_decision`` entry (value ``{approval, result}``),
        after the professor decided (and, if approved, after the change was applied), so the hold of gate 10 lasts until the change is in.
        """
        closed = {d.value["approval"] for d in read_decisions(self.decisions.path) if d.kind == "direction_decision" and isinstance(d.value, dict)}  # fmt: skip
        return [
            r
            for r, _ in self.approvals()
            if r.subject.type == "direction_change" and r.id not in closed
        ]

    def cleared_alerts(self, human: bool = False) -> set[str]:
        """Return the ids of the alerts that have an ``alert_cleared`` decision; with ``human`` only those the professor or the stand-in cleared.

        A postdoc's clear lets new trials go (gate 10, :meth:`open_alerts`) and leaves the professor's hold on finished trials in place
        (:meth:`tags`), which only a human clear lifts.
        """
        return {
            d.target
            for d in read_decisions(self.decisions.path)
            if d.kind == "alert_cleared" and (d.by in HUMAN or not human)
        }

    def open_alerts(self) -> list[Alert | None]:
        """Return the alerts nobody has cleared (spec Sec. 3.2); ``None`` stands for one that cannot be read and holds every trial (fail closed)."""
        cleared = self.cleared_alerts()
        found: list[Alert | None] = []
        for path in sorted(
            (self.notebook / "alerts").glob("AL-*.md"), key=numeric_order
        ):
            if path.stem not in cleared:
                try:
                    found.append(
                        read_record(
                            self.notebook, path.relative_to(self.notebook).as_posix()
                        )[0]
                    )
                except (
                    ValueError,
                    OSError,
                    yaml.YAMLError,
                ) as error:  # a malformed file holds every trial
                    logger.error(
                        "%s cannot be read, so it holds every new trial: %s",
                        path.name,
                        error,
                    )
                    found.append(None)
        return found

    def alert_holds(
        self,
        trial: str,
        alerts: list[Alert | None],
        trees: dict[str, dict[str, tuple[str, str]]],
    ) -> bool:
        """Whether an open alert holds a trial (gate 10, spec Sec. 3.2 "Effect"): its commit holds a file of ``scope.paths`` identical to the alert's ``main_commit``, or its template uses a path of ``scope.data``.

        ``trees`` caches ``git ls-tree`` of the commits looked at in one pass. A commit git cannot
        list holds the trial (fail closed).
        """
        run, repo = self.runs[trial], self.root / "project"
        for alert in alerts:
            if alert is None:
                return True
            for data in alert.scope.data:
                if any(Path(used).is_relative_to(data) or Path(data).is_relative_to(used) for used in self.lab.templates[run.template].data):  # fmt: skip
                    return True
            if alert.scope.paths:
                try:
                    for commit in (run.commit, alert.main_commit):
                        if commit not in trees:
                            trees[commit] = tree_entries(repo, commit)
                except RuntimeError as error:
                    logger.error("alert hold: no tree for %s: %s", run.commit, error)
                    return True
                mine, main = trees[run.commit], trees[alert.main_commit]
                if any(entry[0] != "040000" and main.get(path) == entry and any(fnmatch.fnmatchcase(path, g) for g in alert.scope.paths) for path, entry in mine.items()):  # fmt: skip
                    return True
        return False

    def promote(self) -> None:
        """Move ``pending`` batches to ``approved`` when no hold remains, oldest first (gate 10, Sec. 4 ``pending -> approved``).

        The holds, each named in ``waiting_for``: ``approval`` and ``approval_cap`` (gate 9),
        ``student_jobs`` (``students.max_jobs`` own jobs, D-014: lab-launched jobs have no student
        and are not counted), ``total_jobs`` (``jobs.total_max``, D-020), ``qos_limit`` (the short
        QOS's ``max_queued`` and ``max_running``, and the back-off after Slurm itself refused a
        batch for a limit), ``alert`` (an open alert matches the commit or the template's data),
        ``direction_change`` (from phase 3: an open request on an item that touches an ``agent`` trial's approach, D-224),
        ``pack`` (a part-filled batch waits ``packing.wait_minutes`` for company, counted from
        its oldest trial), and ``queue_hold`` while the owner's ``--hold-queue`` or a usage pause
        holds the queue (:func:`autoresearch.control.queue_held`). A batch occupies a slot from
        ``approved`` until its experiment ended; a candidate's reservation (:meth:`reserve`) occupies its slots from the nomination until its
        reserved walltime has passed after its jobs were accepted (rule 6), so it counts as running
        jobs against every other batch. A whole batch moves together: one batch is one job.
        EXTENSION: the site ceiling hold belongs to package 9c.
        """
        batches, short, now = self.batches(), self.site.qos.short, self.clock()
        hold_queue = queue_held(self.state_dir)
        slots: list[
            tuple[str | None, str]
        ] = []  # (student, qos) of every job slot in use
        for batch, trials in batches.items():
            owner = self.reserved_batch.get(batch)
            if self.occupies(batch, trials) and not (owner and self.holding(owner)):
                n_job = sum(self.state(t) in IN_JOB for t in trials)
                slots.append((self.runs[trials[0]].student, self.experiment.get(batch, {}).get("qos") or self.qos_of(self.walltime(trials), n_job)))  # fmt: skip
        for owner, held in self.reservations.items():
            if self.holding(owner):
                slots += [
                    (None, self.qos_of(held["walltime_s"], self.site.gpus_per_node))
                ] * held["jobs"]

        def holds_for(student: str | None, qos: str, own: int) -> list[str]:
            """Return the caps a job of this student and QOS runs into, ``own`` of its slots already counted."""
            found = []
            if (
                student
                and sum(s == student for s, _ in slots) + 1 - own
                > self.lab.students.max_jobs
            ):
                found.append("student_jobs")
            if (
                self.lab.jobs.total_max is not None
                and len(slots) + 1 - own > self.lab.jobs.total_max
            ):
                found.append("total_jobs")
            if qos == short.name and sum(q == short.name for _, q in slots) + 1 - own > min(short.max_queued, short.max_running):  # fmt: skip
                found.append("qos_limit")
            return found

        def backing_off(trials: list[str]) -> bool:
            """Whether Slurm refused this batch for a limit and its back-off time has not passed (D-014)."""
            return any(now < datetime.fromisoformat(self.last[t]["retry_after"]) for t in trials if self.last[t].get("retry_after"))  # fmt: skip

        alerts, trees, done = None, {}, set()

        def alerted(trial: str) -> bool:
            """Whether an open alert holds this trial: the one check of both paths below (read once per pass)."""
            nonlocal alerts
            alerts = self.open_alerts() if alerts is None else alerts
            return self.alert_holds(trial, alerts, trees)

        changing: set[str] | None = None

        def changing_holds(trial: str) -> bool:
            """Whether an open ``direction_change`` request touches this ``agent`` trial's approach (D-224; from phase 3; read once per pass)."""
            nonlocal changing
            if changing is None:
                items = (
                    [r.subject.target for r in self.open_changes()]
                    if self.lab.lab.phase >= 3
                    else []
                )
                changing = {a.id for a in self.touched(*items)} if items else set()
            return (
                self.runs[trial].kind == "agent"
                and self.runs[trial].approach in changing
            )

        for batch, all_trials in sorted(batches.items()):
            trials = [t for t in all_trials if self.state(t) == "pending"]
            owner = self.reserved_batch.get(batch)
            if not trials or (owner and owner in done):
                continue
            holds = sorted({w for t in trials for w in self.last[t]["waiting_for"] if w in ("approval", "approval_cap")})  # fmt: skip
            if owner and not holds and self.holding(owner):
                # A candidate's batches go together, when all are made and every slot is free (rule 6);
                # one that Slurm sent back to pending after that goes again on its own.
                done.add(owner)
                held, group = (
                    self.reservations[owner],
                    [b for b, o in sorted(self.reserved_batch.items()) if o == owner],
                )
                pair = [b for b in group if not self.runs[batches[b][0]].retry_of]  # a rerun is not one of the pair that goes together  # fmt: skip
                if held["filled_at"]:
                    self.cancel_unpaired(group, batches)
                made = [
                    [t for t in batches[b] if self.state(t) == "pending"] for b in group
                ]
                waiting = ["reservation"] if not held["filled_at"] and not (len(pair) == held["jobs"] and all(made)) else []  # fmt: skip
                waiting += holds_for(
                    None, self.qos_of(held["walltime_s"], self.site.gpus_per_node), 1
                )
                if hold_queue:
                    waiting.append("queue_hold")
                if (
                    backing_off([t for ts in made for t in ts])
                    and "qos_limit" not in waiting
                ):
                    waiting.append("qos_limit")
                # One batch is one call's commit and template (:meth:`add_batch`), so its first pending trial speaks for it;
                # a batch with none pending (its job runs) has nothing to hold.
                if not waiting and any(alerted(ts[0]) for ts in made if ts):
                    waiting.append(
                        "alert"
                    )  # a candidate's jobs on a suspect commit wait too
                for ts in made:
                    self.move(
                        ts, "pending" if waiting else "approved", waiting_for=waiting
                    )
                if not waiting and not held["filled_at"]:
                    held["filled_at"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
                    emit(self.events, "trial.reservation_filled", owner, f"the jobs of {owner} are accepted", data={"at": held["filled_at"], "hidden": True})  # fmt: skip
                continue
            if hold_queue:
                holds.append("queue_hold")
            if not holds:
                run, qos = (
                    self.runs[trials[0]],
                    self.qos_of(self.walltime(all_trials), len(trials)),
                )
                holds = holds_for(run.student, qos, 0)
                if backing_off(trials) and "qos_limit" not in holds:
                    holds.append("qos_limit")
                if self.joinable(batch, all_trials) and len(trials) < self.site.gpus_per_node and now < min(datetime.fromisoformat(self.runs[t].submitted_at) for t in all_trials) + timedelta(minutes=self.lab.packing.wait_minutes):  # fmt: skip
                    holds.append("pack")
                if not holds and alerted(trials[0]):
                    holds.append("alert")
                if not holds and any(
                    changing_holds(t) for t in trials
                ):  # a packed job may hold trials of several approaches
                    holds.append("direction_change")
                if not holds:
                    slots.append((run.student, qos))
            self.move(trials, "pending" if holds else "approved", waiting_for=holds)

    def cancel_unpaired(self, group: list[str], batches: dict[str, list[str]]) -> None:
        """Rule 6, last sentence (spec Sec. 4): if one job of a candidate's pair, or a rerun, is ``pending``, cancel the job that was accepted.

        A job is ``pending`` after the pair was filled when Slurm sent it back for a limit (D-014), or when it is
        the rerun of runs whose submission the server refused outright (``submit_error``: those runs are
        ``failed`` and cannot go again, so ``TrialTools.judge`` made new ones). Each other job that has an
        experiment, has not ended and whose trials have not started in the lab's records is read from the_lab.api
        first (``GET /api/v1/experiments/<label>``): one that is not ``pending`` or ``queued`` runs in Slurm, even
        if its ``started`` files are not written yet, and is left to :meth:`follow`. Otherwise it is cancelled
        through the_lab.api, the stale ``started``, ``exit`` and ``cancel`` files of its trials are removed and the
        job is settled as any cancelled job (:meth:`settle_experiment`) (a
        reply that is not ``cancelled``, such as the 502 of a failed ``scancel``, leaves it, to be tried at the
        next step), and its trials go back to ``pending``: both wait under the same reservation and
        :meth:`promote` moves them together. The loop is bounded: a refused rerun fails its runs, which
        makes the candidate ``not_judged`` (one rerun per arm, ``RERUNS_PER_ARM``), and a job sent back for a
        limit waits for the back-off of D-014 before it is tried again.
        """
        refused = any(self.state(t) == "pending" for b in group for t in batches[b])
        for batch in group if refused else []:
            live = [
                t for t in batches[batch] if self.state(t) in ("approved", "queued")
            ]
            if not live or any(self.state(t) == "running" for t in batches[batch]) or self.experiment.get(batch, {"ended": True})["ended"]:  # fmt: skip
                continue
            label, client = (
                self.experiment[batch]["label"],
                self.clients[self.server_of(live[0])],
            )
            try:
                seen = client.get(f"/api/v1/experiments/{label}")
                seen.raise_for_status()
                if seen.json()["status"] not in ("pending", "queued"):
                    continue  # it runs in Slurm (its ``started`` files may not be written yet) or is over: ``follow`` settles it, it is not cancelled
                reply = client.post(f"/api/v1/experiments/{label}/cancel")
                reply.raise_for_status()
                if reply.json().get("status") != "cancelled":
                    raise httpx.HTTPError(f"status {reply.json().get('status')}")
            except httpx.HTTPError as error:
                logger.warning(
                    "could not cancel %s, the accepted job of a refused pair: %s",
                    label,
                    error,
                )
                continue
            self.move(live, "pending", waiting_for=["reservation"])
            for trial in live:  # a job that started in the moment between the read and the cancel left files that would settle the relaunch of the same folders at once
                for name in ("started", "exit", "cancel"):
                    (self.root / "trials" / trial / name).unlink(missing_ok=True)
            self.settle_experiment(
                batch, live, "cancelled", reply.json().get("meta") or {}
            )  # ends the batch, and charges the job if its accounting is already there, as any cancelled job is

    # ------------------------------------------------------------------------------ cancel

    def cancel_trial(self, agent: Agent, arguments: CancelTrial) -> dict[str, Any]:
        """Cancel one of the caller's own trials, those of an approach it took over from a replaced student included (:meth:`owners`); its siblings in the batch are unaffected (Sec. 4, rule 5).

        * ``pending`` or ``approved`` with no experiment yet: cancelled at once and left out of its batch.
        * ``approved`` with an experiment, ``queued`` or ``running``: a ``cancel`` file is written in the
          trial's folder, which the job script obeys within 30 s (a step not started is skipped, a
          running step's container is killed by name, ``podman-hpc kill``, which sends ``SIGKILL``), and the trial is ``cancelled``; a running trial is charged
          as usual. The experiment itself is cancelled through the_lab.api only when every trial
          of its batch is cancelled (:meth:`step`).
        * ``submit_unknown``: the request is recorded and applied when the submission settles.

        Returns
        -------
        dict
            ``{trial, state, applied}``.

        Raises
        ------
        Refusal
            ``not_found`` for an id that is not an agent trial the caller owns (:meth:`owners`); ``invalid`` for a trial no longer cancellable.
        """
        run = self.runs.get(arguments.trial)
        if (
            run is None
            or run.kind != "agent"
            or self.owners()[arguments.trial] != agent.lab_id
        ):
            raise Refusal("not_found", f"no trial {arguments.trial}")
        return self.cancel_now(arguments.trial)

    def cancel_now(self, trial: str) -> dict[str, Any]:
        """Cancel one trial as :meth:`cancel_trial` describes, after the caller's own checks: the student's tool, and the professor's reversal of a refinement (:meth:`FlowTools.tag_work`).

        Raises
        ------
        Refusal
            ``invalid`` for a trial no longer cancellable.
        """
        if self.state(trial) in ("queued", "running"):
            self.apply_files(
                trial, self.read_files([trial])
            )  # a start not yet seen is charged; an exit is final
        state = self.state(trial)
        if state not in CANCELLABLE:
            raise Refusal(
                "invalid",
                f"{trial} is {state}; only trials that are pending, in a job or running can be cancelled",
            )
        if state == "submit_unknown":
            if trial not in self.cancel_asked:
                emit(
                    self.events,
                    "trial.cancel_requested",
                    trial,
                    f"cancel of {trial} waits for its submission to settle",
                )
                self.cancel_asked.add(trial)
            return {"trial": trial, "state": state, "applied": False}
        self.apply_cancel(trial)
        return {"trial": trial, "state": "cancelled", "applied": True}

    def apply_cancel(self, trial: str) -> None:
        """Cancel a trial now (a ``cancel`` file if its job exists, then the state), as :meth:`cancel_trial` describes."""
        if self.experiment.get(self.runs[trial].batch):
            write_durable(self.root / "trials" / trial / "cancel", utc_now() + "\n")
        self.move([trial], "cancelled")
        self.cancel_asked.discard(trial)

    # ------------------------------------------------------------------------------- launch

    def server_of(self, trial: str) -> Literal["visible", "hidden"]:
        """Return which the_lab.api server runs a trial: hidden kinds on the hidden one (Sec. 3.4)."""
        return "hidden" if self.runs[trial].kind in RUN_PREFIX else "visible"

    def launch(self) -> None:
        """Create the experiment of every ``approved`` batch that has none (Sec. 9, "Submission without double counting").

        1. **Intent:** append ``trial.submit_intent`` (batch, attempt) and write the job script.
        2. **Find or create:** ask the server for an experiment with this ``lab_batch_id`` and ``lab_attempt``
           (a crash since the last start may have left one), otherwise make an idea pinned at the
           batch's commit and an experiment in it. The experiment is created and queued by one call
           and carries ``EXPECTED_COMMIT`` and the walltime and QOS as ``slurm_options``.
        3. **Record:** append ``trial.experiment`` with the label.

        A 4xx answer fails the batch's trials (``submit_error``); a connection error leaves them
        ``approved`` to be tried again at the next step.
        """
        for batch, all_trials in sorted(self.batches().items()):
            trials = [t for t in all_trials if self.state(t) == "approved"]
            old = self.experiment.get(batch)
            if not trials:
                continue
            attempt = 1 if old is None else old["attempt"] + 1
            if old is not None and not old["ended"]:
                continue  # the experiment exists; step() follows it
            run, server = self.runs[trials[0]], self.server_of(trials[0])
            hide = (
                {"hidden": True} if server == "hidden" else {}
            )  # marks the batch's events, so none of them needs the allowlist to stay out of an agent's view
            client, seconds, qos = self.clients[server], self.walltime(all_trials), self.qos_of(self.walltime(all_trials), len(trials))  # fmt: skip
            meta = {
                "lab_batch_id": batch, "lab_attempt": attempt, "EXPECTED_COMMIT": run.commit,
                "slurm_options": {"time": f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}", "qos": qos},
                "requirements": {"kind": "gpu", "units": min(len(trials), self.site.gpus_per_node)},
            }  # fmt: skip
            if (batch, attempt) not in self.intended:
                emit(self.events, "trial.submit_intent", batch, f"submitting {batch}, attempt {attempt}", data={"attempt": attempt, "trials": trials, **hide})  # fmt: skip
                self.intended.add((batch, attempt))
            # Each trial may use an equal part of the memory the job has: a node's memory times the
            # node fraction (``node_share``) over the trials. ``build_script`` gives it to each step's
            # ``srun --mem``: podman's ``--memory`` is ignored inside a job step (measured on Perlmutter, 15 Dec 2026).
            memory_mib = (
                self.site.node_memory_gib
                * 1024
                * self.node_share(len(trials))
                // min(len(trials), self.site.gpus_per_node)
            )  # per trial running at once: the trials of a longer job take turns
            script = build_script(
                self.root / "trials", trials, batch_id=batch, job_python=str(self.site.job_python),
                podman_scratch=self.site.containers.podman_scratch,
                memory_mib=memory_mib, flags=self.site.containers.trial_flags,
                gpus_per_node=self.site.gpus_per_node,
            )  # fmt: skip
            try:
                listing = client.get(
                    "/api/v1/experiments",
                    params={"all": "true", "fields": "label,meta"},
                )
                listing.raise_for_status()
                found = [e for e in listing.json()["experiments"] if (e.get("meta") or {}).get("lab_batch_id") == batch and e["meta"].get("lab_attempt") == attempt]  # fmt: skip
                if found:
                    label = found[0]["label"]
                else:
                    idea = client.post(
                        "/api/v1/ideas/new",
                        json={
                            "description": batch,
                            "parent_ids": [],
                            "commit": run.commit,
                        },
                    )
                    idea.raise_for_status()
                    created = client.post(f"/api/v1/ideas/{idea.json()['id']}/experiments", json={"description": f"batch {batch}", "script_content": script, "meta": meta})  # fmt: skip
                    created.raise_for_status()
                    label = created.json()["label"]
            except httpx.HTTPStatusError as error:
                if error.response.status_code < 500:
                    logger.error(
                        "the_lab.api refused %s: %s", batch, error.response.text[:300]
                    )
                    self.move(trials, "failed", failure="submit_error")
                    continue
                logger.warning(
                    "the_lab.api failed on %s (%s); trying again", batch, error
                )
                continue
            except httpx.HTTPError as error:
                logger.warning(
                    "the_lab.api not reached for %s (%s); trying again", batch, error
                )
                continue
            asked = {
                "attempt": attempt,
                "label": label,
                "qos": qos,
                "share": str(self.node_share(len(trials))),
            }  # what the job asked for: its charge depends on it (Sec. 2.5); kept as asked if the site file changes
            # The results first: a crash before the event repeats this step (the experiment is found by its
            # batch id), while an event without the results would leave them without the label that the
            # job's measured charge is matched by.
            for trial in trials:
                write_durable(self.state_dir / "runs" / trial / "result.json", self.dump_result(trial, server=server, experiment_label=label, charge_node_hours=self.runs[trial].reserved_node_hours))  # fmt: skip
            emit(
                self.events,
                "trial.experiment",
                batch,
                f"{batch} is {label}",
                data={**asked, **hide},
            )
            self.experiment[batch] = {**asked, "ended": False}

    def dump_result(self, trial: str, **facts: object) -> str:
        """Update a trial's ``result.json`` with facts and return its text (the file is rewritten as facts arrive, Sec. 3.4)."""
        old = self.results.get(trial)
        result = RunResult(
            **{
                **(old.model_dump() if old else {"server": self.server_of(trial)}),
                **facts,
            }
        )
        self.results[trial] = result
        return result.model_dump_json(indent=2) + "\n"

    # ------------------------------------------------------------------------------ follow

    def follow(self) -> None:
        """Follow every live batch's experiment and trial folders to the trials' states (Sec. 4, 4.2).

        1. **Look:** read every live batch's experiment, then the ``started`` and ``exit`` files of
           their trials in one child process (:meth:`read_files`), in this order: a job that ended
           has written every file it will write before the lab sees that it ended.
        2. **Submission:** the experiment's status and meta map to ``approved``, ``submit_unknown``,
           ``queued``, ``approved -> pending`` (Slurm's own limit, with a back-off that doubles from
           ``query_interval``; the next submission is a new attempt, D-014) or ``failed``
           (``submit_error``, ``submit_lost``). A cancel asked while a submission was unsettled is
           applied once it settles.
        3. **Trial folders:** ``started`` makes a queued trial ``running``; ``exit`` makes it ``finished``
           or ``failed`` (``nonzero_exit``); a file that cannot be read makes it ``failed`` (``lab_io``).
        4. **End of the experiment:** trials still ``queued`` or ``running`` fail (``walltime``, ``node_fault``,
           ``job_lost`` for a job Slurm ended ``CANCELLED``, ``FAILED``, ``PREEMPTED``, ``BOOT_FAIL`` or ``DEADLINE``,
           else ``no_exit``, charged to the student), unless a read of one of them stalled in this pass (the batch is settled at a later
           step, after its files were read: a stall is the lab's fault, not the trial's); the batch frees its slot; the job's charge (``slurm_elapsed_s`` x nodes x f),
           shared by the trials that started, replaces the reserved size in each ``result.json``.
        5. **A batch whose trials are all cancelled** has its experiment cancelled through the_lab.api
           only while Slurm has not been given the job (no ``slurm_job_id`` and status ``queued`` or
           ``pending``). Once a job exists the job script skips every cancelled trial's step and the
           job ends by itself, so its accounting arrives and is charged the normal way
           (issue ``cancelled_experiment_has_no_slurm_evidence``).
        """
        batches, seen = self.batches(), {}
        for batch, trials in batches.items():
            experiment = self.experiment.get(batch)
            if experiment is None or experiment["ended"]:
                continue
            try:
                reply = self.clients[self.server_of(trials[0])].get(
                    f"/api/v1/experiments/{experiment['label']}"
                )
                reply.raise_for_status()
                seen[batch] = reply.json()
            except httpx.HTTPError as error:
                logger.warning("could not read %s: %s", experiment["label"], error)
        files = self.read_files(
            [t for b in seen for t in batches[b] if self.state(t) in IN_JOB]
        )
        for batch, exp in seen.items():
            trials, experiment = batches[batch], self.experiment[batch]
            status, meta, error_text = (
                exp["status"],
                exp.get("meta") or {},
                exp.get("error") or "",
            )
            in_job = [t for t in trials if self.state(t) in IN_JOB]
            ended = status in ("completed", "failed", "cancelled")
            if status == "running" and meta.get("slurm_submit") == "unknown":
                self.move(
                    [t for t in in_job if self.state(t) == "approved"], "submit_unknown"
                )
            elif meta.get(
                "slurm_job_id"
            ):  # a job exists, whatever status the lab sees first (a restart may see it ended)
                self.move(
                    [
                        t
                        for t in in_job
                        if self.state(t) in ("approved", "submit_unknown")
                    ],
                    "queued",
                )
            elif status == "failed":
                limit = bool(SLURM_LIMIT.search(error_text))
                delay = min(
                    self.site.query_interval * 2 ** (experiment["attempt"] - 1),
                    MAX_BACKOFF_S,
                )
                for trial in in_job:
                    if trial in self.cancel_asked:
                        self.apply_cancel(trial)
                    elif self.state(trial) == "submit_unknown":
                        self.move([trial], "failed", failure="submit_lost")
                    elif limit:
                        self.move([trial], "pending", waiting_for=["qos_limit"], retry_after=utc_now(self.clock().timestamp() + delay))  # fmt: skip
                    elif self.state(trial) == "approved":
                        self.move([trial], "failed", failure="submit_error")
            for trial in [t for t in trials if self.state(t) in ("queued", "running")]:
                self.apply_files(trial, files)
            for trial in [t for t in trials if t in self.cancel_asked and self.state(t) in ("queued", "running")]:  # fmt: skip
                self.apply_cancel(trial)
            unread = [t for t in trials if self.state(t) in ("queued", "running") and files.get(t) is None]  # a stalled read must not make a trial "no_exit"  # fmt: skip
            if ended and not unread:
                self.settle_experiment(batch, trials, status, meta)
            elif all(self.state(t) == "cancelled" for t in trials) and not meta.get("slurm_job_id") and status in ("queued", "pending"):  # fmt: skip
                try:
                    self.clients[self.server_of(trials[0])].post(f"/api/v1/experiments/{experiment['label']}/cancel").raise_for_status()  # fmt: skip
                except httpx.HTTPError as error:  # a refusal (it moved on since the read) or no answer: look again at the next step
                    logger.warning(
                        "could not cancel %s: %s", experiment["label"], error
                    )
        try:
            self.read_reported()
        except Exception:  # the extra read must never stop the step, whatever it hits
            logger.exception("reading the reported files of finished trials failed")

    def read_files(
        self,
        trials: list[str],
        request: dict[str, Any] | None = None,
        output_cap: int | None = None,
    ) -> dict[str, dict[str, Any] | None]:
        """Read the ``started`` and ``exit`` files of trials (or the ``names``, modes ``as`` and ``limits`` of ``request``, :func:`autoresearch.rread.read_files`) in one child process killed after 30 s (R-READ step 6, spec Sec. 9).

        ``output_cap`` is the child's output limit (:class:`autoresearch.rread.Child`); a caller that asks for more than the
        console's curves says how much. A child killed at the cap is treated as one killed at its deadline: the trials after
        the last complete line wait for the next read.

        Returns
        -------
        dict
            For each trial the child reached, its line (``found``, ``bad``, ``io``: :func:`autoresearch.rread.read_files`);
            ``None`` for the trial a stall interrupted (the first without a line, when the child
            had to be killed); nothing for the trials after it, which are read at the next step. The
            stall is counted in ``io_stalls`` for that trial, whatever its state (an ``approved`` one
            too), and a trial that stalled before goes last, so one stuck trial does not keep the
            others from being read. A read that comes back (with a file, an error or nothing to find)
            sets the trial's count to zero, so only stalls in a row (steps apart, with no read between
            them) add up; two stalls hours apart do not.
        """
        if not trials:
            return {}
        ordered = sorted(trials, key=lambda t: (self.io_stalls.get(t, 0), t))
        child = rread.Child({"op": "files", "cap": FILE_CAP, "items": [{"trial": t, "folder": str(self.root / "trials" / t)} for t in ordered], **(request or {})}, rread.READ_TIMEOUT_S, output_cap=output_cap)  # fmt: skip
        child.wait()
        found: dict[str, dict[str, Any] | None] = {
            line["trial"]: line for line in child.lines if line.get("trial") in ordered
        }
        for trial in found:  # a read that came back ends the run of stalls: only consecutive stalls fail a trial
            self.io_stalls.pop(trial, None)
        if child.timed_out and (
            stalled := next((t for t in ordered if t not in found), None)
        ):
            found[stalled] = None
            self.io_stalls[stalled] = (
                self.io_stalls.get(stalled, 0) + 1
            )  # whichever trial stalled, so it is read last next time
        elif child.returncode != 0:
            logger.error(
                "the file reader failed (exit code %s): %s",
                child.returncode,
                child.stderr,
            )
        return found

    def apply_files(self, trial: str, files: dict[str, dict[str, Any] | None]) -> None:
        """Move a ``queued`` or ``running`` trial by what :meth:`read_files` found in its folder.

        ``started`` makes a queued trial ``running``; ``exit`` finishes it (code 0) or fails it
        (``nonzero_exit``). An ``exit`` with a ``lab_fault`` text (the supervisor could not start
        the step, :func:`autoresearch.trial.run_step`) fails it as ``node_fault``, a lab fault that
        is retried and not charged to the student. A file the file system cannot give (``EIO``), or a
        read that stalled twice in a row, fails it as ``lab_io``: also a lab fault (spec Sec. 4). A
        file that R-READ refuses or that is not JSON is ignored with a warning.
        """
        if trial not in files or self.state(trial) not in ("queued", "running"):
            return
        line = files[trial]
        if line is None and self.io_stalls[trial] < 2:
            return  # one stall is tried again at the next step
        if line is None or line["io"]:
            emit(self.events, "lab.io_stalled", trial, f"{trial}: its files could not be read ({'stalled twice' if line is None else line['io']})")  # fmt: skip
            self.move([trial], "failed", failure="lab_io")
            return
        for bad in line["bad"]:
            logger.warning("%s/%s unreadable", trial, bad)
        found = line["found"]
        if "started" in found and self.state(trial) == "queued":
            self.move([trial], "running")
            write_durable(self.state_dir / "runs" / trial / "result.json", self.dump_result(trial, started_at=self.time_of(found["started"])))  # fmt: skip
        if "exit" in found and self.state(trial) in ("queued", "running"):
            if self.state(trial) == "queued":
                self.move([trial], "running")
            code = found["exit"].get("exit_code")
            code = code if isinstance(code, int) and not isinstance(code, bool) else -1
            if fault := found["exit"].get(
                "lab_fault"
            ):  # only the supervisor writes it, so a trial cannot
                logger.warning("%s: the lab could not run its step: %s", trial, fault)
                code = code or -1
            self.move([trial], "finished" if code == 0 else "failed", **({} if code == 0 else {"failure": "node_fault" if fault else "nonzero_exit"}))  # fmt: skip
            write_durable(self.state_dir / "runs" / trial / "result.json", self.dump_result(trial, exit_code=code, finished_at=self.time_of(found["exit"])))  # fmt: skip

    def read_reported(self) -> None:
        """Keep the reported configuration of the agent trials that ended and hash their declared outputs (spec Sec. 3.4; D-136).

        Runs at the end of :meth:`follow`, after every ``exit`` of the step is recorded, so a failed read never loses a trial's end. It takes
        up to :data:`REPORTED_BATCH` finished agent trials whose ``result.json`` says ``reported: pending``, and reads them in one child
        for the configurations (its own request, with the output cap of the worst case, :data:`~autoresearch.rread.CONFIG_LINE_BYTES`) and
        one child for each template's output digests, each child with its own 30 s deadline.

        A trial's ``out/.hydra/config.yaml`` (untrusted: the trial's code wrote it) is read under R-READ (a regular file, no link, at most
        :data:`~autoresearch.rread.CONFIG_BYTES`) and kept as ``state/runs/<id>/config_reported.yaml``, which the config check of a report
        reads. The files that match the template's ``outputs.files`` patterns are hashed under R-READ (see
        :func:`~autoresearch.rread.read_digest`). A file that R-READ refuses or that is absent is a fact about the trial: the read is
        done (``reported: read``) and the file is absent. A stall or a file system error is the lab's: the trial is read again at a later
        step, and after :data:`~autoresearch.records.REPORTED_ATTEMPTS` such reads it is ``reported: unread``. A stall here never counts in
        ``io_stalls``, which only fails trials that are still in a job. An exception (a template without ``outputs.max_bytes`` is not one: the
        scorer's default applies) is logged and counts as a failed attempt for each trial, so this extra read never stops :meth:`follow`.
        """
        todo = [t for t, r in sorted(self.results.items()) if r.exit_code is not None and r.reported == "pending" and self.runs[t].kind == "agent"][:REPORTED_BATCH]  # fmt: skip
        if not todo:
            return
        try:  # this read is an extra: whatever goes wrong, the step goes on and each trial counts a failed attempt
            config = self.read_files(todo, {"names": {"config": ["out", ".hydra", "config.yaml"]}, "as": {"config": "text"}}, output_cap=rread.CONFIG_LINE_BYTES * len(todo))  # fmt: skip
            digests: dict[str, dict[str, Any] | None] = {}
            for name in {self.runs[t].template for t in todo}:
                group = [t for t in todo if self.runs[t].template == name]
                outputs = (
                    self.lab.templates[name].outputs
                    if name in self.lab.templates
                    else None
                )
                digests |= self.read_files(group, {"names": {f"out:{p}": ["out", p] for p in outputs["files"]}, "as": {f"out:{p}": "digest" for p in outputs["files"]}, "limits": {"digest": {k: v for k, v in outputs.items() if k == "max_bytes"}}}) if outputs else {t: {"io": None, "found": {}, "bad": ["template left lab.yaml"]} for t in group}  # fmt: skip
        except Exception:
            logger.exception(
                "reading the reported configurations and outputs of %s failed", todo
            )
            config = digests = {t: None for t in todo}
        for t in todo:
            self.io_stalls.pop(t, None)
            if t not in config or t not in digests:
                continue  # after a trial a stall interrupted: read at the next step, no attempt used
            lines = (config[t], digests[t])
            try:
                if any(
                    x is None or x["io"] for x in lines
                ):  # a stall or a file system error: the lab's fault, try again later
                    raise OSError("the read stalled or the file system failed")
                found = lines[0]["found"]
                facts: dict[str, Any] = {"reported": "read", "outputs": list({o["path"]: o for k, v in lines[1]["found"].items() for o in v["files"]}.values())}  # fmt: skip
                if "config" in found:
                    write_durable(self.state_dir / "runs" / t / "config_reported.yaml", found["config"]["text"])  # fmt: skip
                    facts["config_reported_sha256"] = hashlib.sha256(found["config"]["text"].encode()).hexdigest()  # fmt: skip
                text = self.dump_result(t, **facts)
            except Exception:  # an extra read never stops the step: the attempt is counted, and after the last the trial is ``unread``
                tries = self.results[t].reported_attempts + 1
                logger.warning(
                    "%s: its reported files were not read (attempt %d)",
                    t,
                    tries,
                    exc_info=True,
                )
                text = self.dump_result(t, reported_attempts=tries, reported="unread" if tries >= REPORTED_ATTEMPTS else "pending")  # fmt: skip
            write_durable(self.state_dir / "runs" / t / "result.json", text)

    @staticmethod
    def time_of(written: dict[str, Any]) -> str:
        """Return the ``at`` time a job script wrote, or the present time if it wrote none that is a time (spec Sec. 0, ``records.Time``)."""
        try:
            return TypeAdapter(Time).validate_python(written.get("at"))
        except ValidationError:
            return utc_now()

    def settle_experiment(
        self, batch: str, trials: list[str], status: str, meta: dict[str, Any]
    ) -> None:
        """Settle an ended experiment: fail trials without an ``exit``, free the slot, replace reserved sizes by the measured charge.

        The job's charge is ``nodes x elapsed x f`` (spec Sec. 2.5; ``f`` from what the job asked
        for, :meth:`node_share`), shared by the trials that started. If none started (every trial
        was cancelled while the job waited, and the job script skipped them), the cancelled trials
        of the job share it, so repeated submit-and-cancel is not free. A job that Slurm cancelled
        before it started has no accounting and costs nothing.
        """
        slurm_state = str(meta.get("slurm_state", ""))
        failure = "walltime" if slurm_state.startswith("TIMEOUT") else "node_fault" if slurm_state.startswith("NODE_FAIL") else "job_lost" if slurm_state.startswith(JOB_LOST_STATES) else "no_exit"  # fmt: skip
        for trial in [t for t in trials if self.state(t) in ("queued", "running")]:
            self.move([trial], "failed", failure=failure)
        # At the walltime Slurm signals the job's processes: if ``srun`` ends before the supervisor's
        # handler runs, the handler writes ``exit`` with ``srun``'s nonzero code (the same for a dying
        # node, a preemption or a cancel: ``job_lost``), and the trial was settled ``nonzero_exit`` from that file. A trial whose nonzero exit was
        # written within ``JOB_END_WINDOW_S`` of the job's end gets the job's label. The meta has no end
        # time, so the end is estimated as the first ``started`` of the job plus its elapsed time (gap: the
        # start lag, covered by the window; the end time ``sacct`` has is not in the executor's meta).
        starts = [
            r.started_at for t in trials if (r := self.results.get(t)) and r.started_at
        ]
        if failure != "no_exit" and starts and meta.get("slurm_elapsed_s") is not None:
            end = datetime.fromisoformat(min(starts)) + timedelta(seconds=int(meta["slurm_elapsed_s"]))  # fmt: skip
            for trial in trials:
                done = self.results.get(trial)
                if self.last[trial].get("failure") == "nonzero_exit" and done.finished_at and abs(datetime.fromisoformat(done.finished_at) - end) <= timedelta(seconds=JOB_END_WINDOW_S):  # fmt: skip
                    self.move([trial], "failed", failure=failure)
        for trial in [
            t for t in trials if self.state(t) in ("approved", "submit_unknown")
        ]:
            self.move([trial], "failed", failure="submit_error")
        elapsed, nodes = meta.get("slurm_elapsed_s"), meta.get("slurm_nodes")
        # A job cancelled while it waited used nothing, and the executor's meta then has no accounting at
        # all (measured 2026-12-15, docs/sites/perlmutter.qmd section 14): without this the reserved size
        # would stay charged for good. Three signs must agree: Slurm's state, no start time, no ``started``.
        if elapsed is None and slurm_state.startswith("CANCELLED") and meta.get("slurm_first_started_at") is None and not starts:  # fmt: skip
            elapsed, nodes = 0, 0
        if elapsed is not None and nodes is not None:
            experiment = self.experiment[batch]
            asked = [
                t
                for t in trials
                if (r := self.results.get(t))
                and r.experiment_label == experiment["label"]
            ]
            sharing = [t for t in asked if not self.cancelled_unstarted(t)] or asked
            f = Fraction(experiment["share"])
            job_milli = -(-int(nodes) * int(elapsed) * 1000 * f.numerator // (3600 * f.denominator))  # fmt: skip
            for trial in sharing:
                share = -(-job_milli // len(sharing))
                write_durable(self.state_dir / "runs" / trial / "result.json", self.dump_result(trial, charge_node_hours=share / 1000, charge_source="sacct", slurm_job_id=str(meta.get("slurm_job_id") or "")))  # fmt: skip
        emit(
            self.events,
            "trial.batch_ended",
            batch,
            f"the job of {batch} ended: {status}",
            data={"hidden": True} if self.server_of(trials[0]) == "hidden" else None,
        )
        self.experiment[batch]["ended"] = True

    # ------------------------------------------------------------------------------ retries

    def retry_lab_faults(self) -> None:
        """Make a new trial for each failed trial of a lab fault that has none (spec Sec. 4, rule 2).

        A retry is a new run of the same inputs (``retry_of`` names the failed one) through
        :meth:`add_batch`. It passes the gates the student's own call would meet again, so a
        failure never buys compute the caps do not allow: a paused student (gate 4) gets no retry until resumed, a replaced one none,
        and a retry the budgets of gate 7 would refuse (:meth:`check_budgets`: the problem pool, which counts
        the failed original too, the student's allocation and the site's budget) waits, and is made
        at a later pass if the budget allows. The approval of gate 9 is not asked again: the call was
        approved with the original. The failed trial is left out of its student's counter
        (:data:`LAB_FAULTS`) and the retry is charged like any trial of the student, so the student pays
        once for one result; both are charged to the pool and the site (a checker's run, kind ``review_test`` or ``skeptic_rerun``, has no allocation and is charged to ``budget.review``). Each trial is retried once:
        a retry that fails again is not retried and the student resubmits (my reading of "retries", which
        the spec does not bound). A ``lab_io`` failure of a read (no ``exit`` was seen, so ``finished_at`` is unset) is
        retried only once its batch's job has ended: the trial may still run in it (its files could not be
        read, its process was not stopped), and a retry at once would compute the same run twice. (A ``lab_io`` of the scorer concerns a
        finished trial and is retried at once.) Trials of one batch with the same inputs retry as one batch. A failed trial is
        not retried while another trial of its batch is in flight (:data:`IN_FLIGHT`, from ``pending`` to ``finished``), so the
        failures of one batch, which can arrive passes apart (the scorer takes one child at a time), are retried together (D-176);
        trials packed into one job from calls with different inputs still retry as separate batches. The wait is bounded: the
        trials of a batch move through submission together, a trial ends with its job (the supervisor's limits and Slurm's), and a
        ``finished`` one is scored in its turn in the lab's one scorer queue; ``cancelled``, ``rejected`` and ``invalid`` trials are
        not in flight. Hidden kinds
        are left to the candidate's own rerun rule (EXTENSION).
        """
        done = {r.retry_of for r in self.runs.values() if r.retry_of}
        flying = {
            r.batch for t, r in self.runs.items() if self.last[t]["state"] in IN_FLIGHT
        }  # batches with a trial still in flight (D-176)
        groups: dict[tuple, list[str]] = defaultdict(list)
        for trial, run in sorted(self.runs.items()):
            if self.last[trial]["state"] == "failed" and self.last[trial].get("failure") in LAB_FAULTS and run.retry_of is None and trial not in done and run.kind not in RUN_PREFIX and run.batch not in flying and (self.last[trial]["failure"] != "lab_io" or getattr(self.results.get(trial), "finished_at", True) or self.experiment.get(run.batch, {}).get("ended", True)):  # fmt: skip
                groups[(run.kind, run.template, tuple(run.overrides), run.steps, run.commit, run.branch, run.problem, run.approach, run.student, run.comparison and (run.comparison.round, run.comparison.arm))].append(trial)  # fmt: skip
        for (kind, template, overrides, steps, commit, branch, problem, approach, student, comparison), trials in groups.items():  # fmt: skip
            if student is not None and self.agent_state(student) in (
                "paused",
                "replaced",
            ):
                continue  # gate 4; a replaced student's retry is never made (D-073 review); a lab-launched ``noise`` run has no student
            # The budget is checked with the walltime the retry is made with (the history now, as ``add_batch`` takes it).
            size, observed = (
                self.site.gpus_per_node,
                self.observed_s(commit, template, steps),
            )
            need = sum(self.job_milli(self.job_walltime(self.lab.templates[template], steps, len(trials[i : i + size]), observed), len(trials[i : i + size])) for i in range(0, len(trials), size))  # fmt: skip
            try:
                self.check_budgets(kind, self.find(Problem, problem)[0], None if kind in REVIEW_KINDS else student, need, len(trials))  # fmt: skip
            except Refusal as refusal:
                if trials[0] not in self.retry_refused:
                    self.retry_refused.add(trials[0])
                    logger.warning("no retry of %s yet: %s", trials[0], refusal)
                if (
                    kind == "noise" and problem is not None
                ):  # a problem waits for it (:meth:`open_problems`)
                    self.warn_opening(
                        "noise", problem, refusal.code, f"budget: {refusal.reason}"
                    )
                continue
            self.add_batch(kind, template=template, overrides=dict(parse_override(o) for o in overrides), seeds=[self.runs[t].seed for t in trials], steps=steps, commit=commit, branch=branch, problem=problem, approach=approach, student=student, retry_of=trials, observed_s=observed, comparison=comparison and dict(zip(("round", "arm"), comparison, strict=True)))  # fmt: skip

    # ------------------------------------------------------------------------------ scoring

    def score(self) -> None:
        """Collect the one scorer child, then start the next (spec Sec. 4: ``finished`` to ``scored``, ``invalid`` or ``failed``).

        1. **Collect:** when the child has ended, read the score record it wrote
           (``state/runs/<id>/scores/<evaluator commit>.json``, validated by
           :func:`autoresearch.scoring.score_trial`). ``ok`` makes the trial ``scored``, ``invalid``
           ``invalid``, ``failed`` (the scorer crashed, timed out or wrote nothing valid, twice) ``failed`` with
           ``scorer_error`` and the event ``scorer.failed``. A child that did not end in time, or ended
           without a record (a stalled file system, a hung ``podman-hpc rm``), is tried again once and then
           the trial is ``failed`` with ``lab_io``: both failures are lab faults, retried by :meth:`retry_lab_faults`.
        2. **Phase 1 placeholders** (spec Sec. 4.3): a ``scored`` trial becomes ``reviewed`` and ``counted`` at
           once, recorded as ``review: placeholder``. From phase 2 this pass is off: :meth:`autoresearch.checkers.Checkers.count` moves a trial
           when a passed review covers its commit (spec Sec. 5.5.3, item 3).
        3. **Start:** the oldest ``finished`` visible trial, else the oldest hidden one, gets a child that runs
           :func:`autoresearch.scoring.score_trial` on the login node, one at a time. A visible trial is
           scored by the working evaluator at its pinned commit. A ``full_eval`` or ``locked_test`` run
           is scored by the private evaluator (``project.private_evaluator``, the ``evaluator/`` folder
           of the private repository at the start's commit, laid over the working evaluator's export,
           which holds the public package it imports) with the case set's ``refs/`` staged at ``/refs``
           (spec Sec. 1.3, "Scorer"; the refs come from the same private commit as the evaluator, beside it in the staged folder, so a file that is not committed is not scored with);
           its record is ``<working commit>-<private version>.json`` (:meth:`private_version`). A
           ``planted`` run is scored the same way, and :meth:`check_planted` then compares its score with its method's.

        4. **What-if units** (spec Sec. 5.5.7): a ``WI-`` job's visible runs are scored with its patch after the visible trials, and
           an ``HW-`` job's hidden run (its kept copy staged as a trial folder) only when nothing else is queued or running. An ``HW-``
           scoring runs once (a ``started`` file is written before its container: after a restart a unit with that file and no record is ended
           as a ``lab_io`` failure with a hidden ``scorer.failed``, never run again), its container ends :data:`HW_STAGING_S` before the timeout, and the scorer is held until
           ``scorer_timeout_minutes`` after the start whatever happens (:attr:`scorer_hold`): the run takes the same time
           for any patch. A unit moves no trial; its record is ``state/what_if/<job>/<run>/<version>.json`` (:meth:`end_unit`).
           A scored ``full_eval`` or ``locked_test`` run keeps a copy of its outputs in ``state/outputs/<id>/`` while
           ``evaluation.keep_hidden_outputs_gib`` has room (:func:`autoresearch.scoring.keep_outputs`).

        The child is killed after ``attempts x evaluation.scorer_timeout_minutes`` plus a minute for the
        copies, and never blocks the step: it is polled once per pass.
        """
        evaluator, private = (
            self.lab.project.working_evaluator,
            self.provenance["evaluator"]["private_commit"],
        )
        if self.scorer is not None:
            trial, child = self.scorer
            if not child.poll():
                return
            self.scorer = None
            if (
                "/" in trial
            ):  # a what-if unit (``<job>/<trial>``): its record is its own and it moves no trial
                self.end_unit(trial, child)
            else:
                path = (
                    self.state_dir
                    / "runs"
                    / trial
                    / "scores"
                    / f"{child.request['kwargs']['version']}.json"  # the name in the request: a reload may have changed this start's versions since
                )
                try:
                    record = (
                        json.loads(path.read_text()) if child.returncode == 0 else None
                    )
                except (FileNotFoundError, ValueError):
                    record = None
                if record is None:
                    self.score_stalls[trial] = self.score_stalls.get(trial, 0) + 1
                    logger.error("scoring %s ended without a record (killed: %s): %s", trial, child.timed_out, child.stderr)  # fmt: skip
                    if self.score_stalls[trial] >= 2:
                        emit(
                            self.events,
                            "lab.io_stalled",
                            trial,
                            f"{trial}: scoring could not be completed twice",
                        )
                        self.move([trial], "failed", failure="lab_io")
                elif record["status"] == "failed":
                    emit(
                        self.events,
                        "scorer.failed",
                        trial,
                        f"scoring {trial} failed: {record['detail']}",
                    )
                    self.move([trial], "failed", failure="scorer_error")
                else:
                    self.move(
                        [trial], "scored" if record["status"] == "ok" else "invalid"
                    )
        for trial in (
            sorted(self.last) if self.lab.lab.phase == 1 else []
        ):  # also after a crash between two moves
            if self.runs[trial].kind in RUN_PREFIX:
                continue  # hidden runs stay ``scored``: they are never reviewed or counted
            if self.state(trial) == "scored":
                self.move([trial], "reviewed", review="placeholder")
            if self.state(trial) == "reviewed":
                self.move([trial], "counted", review="placeholder")
        # Visible runs first: a backlog of hidden scoring never delays an agent's score (R-VIEW). Among them a problem's noise runs come last:
        # they are the lab's own bookkeeping, about 20 for each problem opened, and a review's test run or an agent's trial waits on none of them (D-205).
        queue = sorted(
            (
                t
                for t in self.last
                if self.state(t) == "finished"
                and (
                    self.runs[t].kind not in RUN_PREFIX
                    or self.runs[t].kind in HIDDEN_SCORED
                )
            ),
            key=lambda t: (
                self.runs[t].kind in HIDDEN_SCORED,
                self.runs[t].kind == "noise",
                t,
            ),
        )
        # What-if scorings of visible runs (spec Sec. 5.5.7, item 2) wait behind the visible trials and before the hidden ones; an ``HW-``
        # unit (item 5) starts only when nothing else is queued or running, and then holds the scorer for the whole timeout.
        units = [(f"{j.id}/{t}", j, t) for j, t in self.what_if_units("WI")]
        items = [(t, None, t) for t in queue if self.runs[t].kind not in HIDDEN_SCORED] + units + [(t, None, t) for t in queue if self.runs[t].kind in HIDDEN_SCORED]  # fmt: skip
        if not items and self.scorer is None:
            for j, t in self.what_if_units("HW"):
                if (self.state_dir / "what_if" / j.id / "started").exists():
                    self.end_unit(
                        f"{j.id}/{t}"
                    )  # cut by a restart: it never runs a second time
                else:
                    items.append((f"{j.id}/{t}", j, t))
        if (
            self.scorer is not None
            or not items
            or (self.scorer_hold or 0) > time.monotonic()
        ):
            return
        key, job, trial = items[0]
        timeout, hw = (
            self.lab.evaluation.scorer_timeout_minutes * 60,
            job is not None and job.id.startswith("HW-"),
        )
        hidden = hw or (job is None and self.runs[trial].kind in HIDDEN_SCORED)
        version = self.record_name(trial) if job is None else self.what_if_version(job)
        staged = self.root / "evaluator" / (version if job is None else self.what_if_version(job, full=True))  # fmt: skip
        refs = f"hidden/{self.lab.project.case_set}/refs"  # staged from the private commit, with the evaluator
        patch = (
            job
            and job.patch_sha256
            and self.state_dir / "patches" / f"{job.patch_sha256}.diff"
        )
        keep = (
            hidden and not hw and self.runs[trial].kind != "planted"
        )  # the saved copy of a hidden run (item 7); a planted run's outputs are not kept
        kwargs = {
            "trial_dir": str(self.root / "trials" / (job.id if hw else trial)),
            "scores_dir": str(self.state_dir / "runs" / trial / "scores" if job is None else self.state_dir / "what_if" / job.id / trial),
            "eval_src": str(staged), "evaluator": self.lab.project.private_evaluator if hidden else evaluator.path,
            "version": version, "case_set": self.lab.project.case_set,
            "refs_src": str(staged / refs) if hidden else None,
            "lab": self.lab.lab.instance, "podman_scratch": str(self.site.containers.podman_scratch),
            "flags": self.site.containers.scorer_flags, "timeout_s": timeout - HW_STAGING_S if hw else timeout, "attempts": 1 if hw else SCORER_ATTEMPTS,
        }  # fmt: skip
        if keep:
            kwargs |= {"keep_dir": str(self.state_dir / "outputs" / trial), "keep_room": max(0, int(self.lab.evaluation.keep_hidden_outputs_gib * 2**30) - self.outputs_kept())}  # fmt: skip
        request = {"op": "score", "kwargs": kwargs, "repo": str(self.root / "project"), "commit": job.working_commit if job else evaluator.commit, "host_path": scoring.HOST_PATH, "private": [str(self.private), job.private_commit if job else private, refs] if hidden else None, "patch": patch and [str(patch), evaluator.scope], "stage": str(self.state_dir / "outputs" / trial) if hw else None}  # fmt: skip
        if hw:
            write_durable(
                self.state_dir / "what_if" / job.id / "started", utc_now()
            )  # before the container: a restart finds it and does not run the unit again
            self.scorer_hold = time.monotonic() + timeout
        self.scorer = (
            key,
            rread.Child(
                request, timeout if hw else SCORER_ATTEMPTS * timeout + SCORER_SLACK_S
            ),
        )

    def what_if_jobs(self, prefix: str) -> list[WhatIfJob]:
        """Return the jobs ``state/what_if/<prefix>-*/job.json`` (``WI`` or ``HW``), oldest first (spec Sec. 5.5.7, items 2 and 5)."""
        paths = (self.state_dir / "what_if").glob(f"{prefix}-*/job.json")
        return sorted(
            (read_state_json(path, WhatIfJob) for path in paths),
            key=lambda job: int(job.id[3:]),
        )

    def what_if_version(self, job: WhatIfJob, full: bool = False) -> str:
        """Return the evaluator version a job scores with, the file stem of its records: the job's working commit, ``-p<patch>`` (12 digits of its hash) and for ``HW-`` the private version (:meth:`private_version`).

        ``full`` gives the patch's whole sha256: the name of the staged copy, which a shorter name could confuse with another patch's (a version is limited to 128 characters).
        """
        patch = (
            f"-p{job.patch_sha256 if full else job.patch_sha256[:12]}"
            if job.patch_sha256
            else ""
        )
        private = (
            f"-{self.private_version(job.private_commit)}" if job.private_commit else ""
        )
        return job.working_commit + patch + private

    def what_if_units(self, prefix: str) -> list[tuple[WhatIfJob, str]]:
        """Return the (job, run) pairs of ``prefix`` jobs with no score record yet; an ``HW-`` unit needs a kept copy of its run's outputs (item 7)."""
        return [
            (job, trial)
            for job in self.what_if_jobs(prefix)
            for trial in job.trials
            if not (self.state_dir / "what_if" / job.id / trial / f"{self.what_if_version(job)}.json").exists()
            and (prefix == "WI" or (self.state_dir / "outputs" / trial).is_dir())
        ]  # fmt: skip

    def outputs_kept(self) -> int:
        """Return the bytes of the copies of hidden runs' outputs in ``state/outputs/`` (the console's storage line, and what ``keep_hidden_outputs_gib`` is measured against)."""
        total = 0

        def gone(
            error: OSError,
        ) -> None:  # a folder removed since its parent was listed is skipped; any other fault is raised
            if not isinstance(error, FileNotFoundError):
                raise error

        for folder, _, names in os.walk(
            self.state_dir / "outputs", onerror=gone
        ):  # the console asks outside the lock
            for name in names:
                try:
                    info = os.lstat(Path(folder) / name)
                except (
                    FileNotFoundError
                ):  # a copy that was moved or removed since the listing
                    continue
                total += info.st_size if stat.S_ISREG(info.st_mode) else 0
        return total

    def end_unit(self, key: str, child: rread.Child | None = None) -> None:
        """Finish a what-if unit (``<job>/<trial>``): if its child left no record (killed at its deadline, crashed), write a ``failed`` one so it is not run again; remove an ``HW-`` job's staged folder."""
        job, trial = key.split("/")
        job = read_state_json(self.state_dir / "what_if" / job / "job.json", WhatIfJob)
        version, folder = (
            self.what_if_version(job),
            self.state_dir / "what_if" / job.id / trial,
        )
        if not (folder / f"{version}.json").exists():
            if (
                child is None
            ):  # an ``HW-`` unit that a restart cut: told to the owner alone, hidden class (spec Sec. 8)
                detail = "the lab restarted while it ran; it is not run again"
                emit(self.events, "scorer.failed", job.id, f"patched hidden scoring {job.id} was cut by a restart and is not run again", data={"hidden": True})  # fmt: skip
            else:
                detail = "timed out" if child.timed_out else f"the scorer ended without a record: {child.stderr}"  # fmt: skip
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            record = {"trial": trial, "evaluator_version": version, "case_set": self.lab.project.case_set, "status": "failed", "invalid_reason": None, "failure": "scorer_error" if child else "lab_io", "detail": scoring.scorer.printable(detail), "cases": {}, "checks": {}, "outputs": {}, "scored_at": utc_now()}  # fmt: skip
            write_durable(
                folder / f"{version}.json",
                json.dumps(record, indent=2, sort_keys=True) + "\n",
            )
        shutil.rmtree(self.root / "trials" / job.id, ignore_errors=True)

    def upload(self) -> None:
        """Upload finished visible trials to Weights & Biases at fixed times (D-072); polled once per step like :meth:`score`. Does nothing unless ``lab.yaml`` has a ``wandb`` block.

        A trial is uploaded once: only a ``T-`` trial of a kind in :data:`~autoresearch.scoring.VISIBLE_KINDS`, in one of
        :data:`UPLOADABLE`, not yet in a ``wandb.uploaded`` event. Nothing here changes a trial's state, score or charge,
        and nothing is written where an agent reads (``result.json``, ``get_trial``, the events agents are shown).

        1. **Collect:** when the upload child has ended, a ``wandb.uploaded`` event (journal only) lists the trials it
           finished. If not every trial of the pass is done, the first one without a line is the one that failed (the child
           stops at its first failure, and a killed one leaves no line): it goes last in the next pass. The failure is
           logged with the child's error text; it is tried again after 1, 4 and 16 minutes, and the
           :data:`UPLOAD_ATTEMPTS`-th failure in a row raises ``wandb.failed``. Then the next fixed time is waited for.
        2. **Start:** at the first step after each fixed time (every ``wandb.every_minutes`` from midnight UTC; the start of
           the lab is not one, so upload times never show when a trial was scored), or when a retry is due, the oldest
           :data:`UPLOAD_MAX` trials to upload are read in one ``files`` child (the ``series`` read of
           ``out/train_log.jsonl``: bounded, killable, and never given the key) and the lab's records of them are
           handed to a second child, the only process that gets the key (``WANDB_API_KEY`` in its own environment, read
           from the mode-600 ``wandb.key_file`` now, never kept in ``os.environ``) and with W&B's folders in a mode-700
           folder of the scratch area (``WANDB_DIR`` and the others, and ``HOME``, so the library never writes in the home folder).
        """
        cfg = self.lab.wandb
        if cfg is None:
            return
        now = self.clock().timestamp()
        slot = int(now // (cfg.every_minutes * 60))
        self.upload_slot = slot if self.upload_slot is None else self.upload_slot
        failed = None
        if self.uploader is not None:
            trials, child = self.uploader
            before = len(child.lines)
            if not child.poll():
                # A trial was finished: the next one gets its own time, so a hang is found in minutes.
                if len(child.lines) > before:
                    child.deadline = time.monotonic() + UPLOAD_TRIAL_S
                return
            self.uploader = None
            done = [
                t
                for t in dict.fromkeys(line.get("trial") for line in child.lines)
                if t in trials
            ]
            if done:
                self.uploaded.update(done)
                emit(
                    self.events,
                    "wandb.uploaded",
                    "wandb",
                    f"{len(done)} trials were uploaded to W&B",
                    data={"trials": done},
                )
            if len(done) < len(trials):
                culprit = next(t for t in trials if t not in done)
                self.upload_stalls[culprit] = self.upload_stalls.get(culprit, 0) + 1
                failed = f"{culprit} was not uploaded (killed: {child.timed_out}): {child.stderr}"
            else:
                self.upload_failures = 0
        if (
            self.uploader is None
            and failed is None
            and (slot > self.upload_slot or 0 < self.upload_retry <= now)
        ):
            self.upload_slot, self.upload_retry = slot, 0.0
            pending = sorted((t for t, r in self.runs.items() if t.startswith("T-") and r.kind in scoring.VISIBLE_KINDS and self.state(t) in UPLOADABLE and t not in self.uploaded), key=lambda t: (self.upload_stalls.get(t, 0), t))[:UPLOAD_MAX]  # fmt: skip
            read = (
                self.read_files(
                    pending,
                    {
                        "names": {"log": ["out", "train_log.jsonl"]},
                        "as": {"log": "series"},
                        "limits": {
                            "series": {
                                "measures": rread.SERIES_KEYS,
                                "buckets": rread.SERIES_MAX_BUCKETS,
                            }
                        },
                    },
                    UPLOAD_READ_CAP,
                )
                if pending
                else {}
            )
            # Imported here, not at the top: trial_tools imports this module.
            from autoresearch.trial_tools import TrialTools

            tools, items = TrialTools(self), []
            for trial in pending:
                line = read.get(trial)
                if line is None or line["io"]:
                    continue  # a read that stalled or failed: the trial waits for the next pass
                run, result, score = (
                    self.runs[trial],
                    self.results.get(trial),
                    tools.score(trial),
                )
                times = (
                    (result.started_at, result.finished_at) if result else (None, None)
                )
                items.append({
                    "trial": trial, "id": self.lab.wandb_run(trial), "curves": line["found"].get("log", {}),
                    "config": {**run.model_dump(mode="json", include={"kind", "problem", "approach", "student", "template", "overrides", "seed", "steps"}), "state": self.state(trial)},
                    "summary": {
                        "scores": {"cases": score["cases"], "mean": {m: tools.working_mean([trial], m) for m in sorted({m for c in score["cases"].values() for m in c})}} if score and score["status"] == "ok" else None,
                        "charge_node_hours": result.charge_node_hours if result else None,
                        "elapsed_s": (datetime.fromisoformat(times[1]) - datetime.fromisoformat(times[0])).total_seconds() if all(times) else None,
                    },
                })  # fmt: skip
            if items:
                folder = self.root / "wandb"
                try:
                    shutil.rmtree(
                        folder, ignore_errors=True
                    )  # the runs of the last pass are in W&B by now; the folder only holds the library's local copies
                    folder.mkdir(mode=0o700)
                    check_private(
                        folder, folder=True, root=self.root
                    )  # the root is the lab's scratch folder, outside the private repository
                    env = {"WANDB_API_KEY": check_private(self.wandb_key, root=self.private).read_text().strip(), "HOME": str(folder), "WANDB_ERROR_REPORTING": "false"}  # fmt: skip
                    env |= {
                        f"WANDB_{name}": str(folder)
                        for name in ("DIR", "CONFIG_DIR", "CACHE_DIR", "DATA_DIR")
                    }
                    self.uploader = ([i["trial"] for i in items], rread.Child({"op": "wandb", "entity": cfg.entity, "project": cfg.project, "items": items}, UPLOAD_TRIAL_S, env))  # fmt: skip
                except (OSError, ValueError) as error:
                    failed = f"the key file or the scratch folder is refused: {error}"
        if failed is not None:
            self.upload_failures += 1
            logger.error(
                "W&B upload failed (%s in a row): %s", self.upload_failures, failed
            )
            if self.upload_failures == UPLOAD_ATTEMPTS:
                emit(self.events, "wandb.failed", "wandb", f"the W&B upload failed {UPLOAD_ATTEMPTS} times in a row; the lab's log has the error text")  # fmt: skip
            self.upload_retry = now + 60 * 4 ** (self.upload_failures - 1) if self.upload_failures < UPLOAD_ATTEMPTS else 0.0  # fmt: skip

    def step(self) -> None:
        """One pass of everything that moves trials, in this order (Sec. 4); call under the lab's lock.

        Following first lets a slot freed by a job that ended be used by the holds and the
        launch of the same pass; retries come after it, so a lab fault found now is retried now.
        """
        self.follow()
        self.retry_lab_faults()
        self.apply_approvals()
        self.promote()
        self.launch()
        self.score()
        methods = self.planted_methods()
        self.check_planted(methods)
        self.open_problems(methods)
        try:
            self.upload()
        except Exception:  # a failed upload never stops the lab's other work
            logger.exception("the upload to Weights & Biases failed")

    def record_name(self, trial: str) -> str:
        """Return the file stem of the score record that is written now for a trial: the working evaluator's commit, and for a hidden kind the private version too (:meth:`private_version`; the evaluator versions of this start). To read a record that exists, use :meth:`score_record`."""
        private = (
            f"-{self.private_version(self.provenance['evaluator']['private_commit'])}"
            if self.runs[trial].kind in HIDDEN_SCORED
            else ""
        )
        return self.lab.project.working_evaluator.commit + private

    def private_version(self, commit: str) -> str:
        """Return the private part of an evaluator version: ``commit`` and 8 digits of the hash of ``project.private_evaluator``, the setting that picks the evaluator file and is in no commit of ``evaluator/`` (D-185)."""
        return f"{commit}-{hashlib.sha256(self.lab.project.private_evaluator.encode()).hexdigest()[:8]}"

    def score_record(self, trial: str) -> dict[str, Any] | None:
        """Return the score record of a run that exists, whatever evaluator version wrote it, or ``None`` (D-185).

        This is the one reading of an existing run's score. It is the latest record, and a ``failed`` record never replaces an ``ok``
        or ``invalid`` one (D-028). A file that does not parse or lacks ``status`` or ``scored_at`` is skipped, with a warning in the log that names it and, once for each file, a hidden ``lab.io`` event. :meth:`record_name` names only a record that is being written now: a run keeps the versions it was
        scored with, so a later version never hides its record.

        The choice is kept in ``score_cache`` by :func:`~autoresearch.durable.read_settled` while the run's ``scores/`` folder is
        unchanged (one ``stat`` for a call, where a read is a listing and a file read), and inside :func:`~autoresearch.records.read_once` once for a page. Every writer adds or replaces a file by
        ``write_durable`` (a rename), which changes the folder, and the scorer is another process, so this is checked on every call.
        """
        folder = self.state_dir / "runs" / trial / "scores"

        def choose() -> dict[str, Any] | None:
            found = []
            for path in sorted(folder.glob("*.json")):
                try:
                    record = json.loads(path.read_text())
                    (
                        record["status"],
                        record["scored_at"],
                    )  # the keys the choice below reads
                except (
                    ValueError,
                    KeyError,
                    TypeError,
                ):  # a truncated file, or one that is no score record
                    logger.warning(
                        "the score record %s cannot be read and is skipped", path
                    )
                    with (
                        self.unreadable_lock
                    ):  # the console reads score records in a thread of its own
                        told = path in self.unreadable
                        self.unreadable.add(path)
                    if not told:  # told once, in the journal as well
                        emit(self.events, "lab.io", trial, f"a score record of {trial} cannot be read and is skipped", data={"hidden": True, "file": path.name})  # fmt: skip
                    continue
                found.append(record)
            return max(found, key=lambda r: (r["status"] != "failed", r["scored_at"]), default=None)  # fmt: skip

        def read() -> dict[str, Any] | None:
            try:
                return read_settled(self.score_cache, trial, folder, choose)
            except FileNotFoundError as error:
                if (
                    Path(error.filename or "") != folder
                ):  # a file that went while it was read is an error
                    raise
                return None  # a run not scored yet has no folder (also one the scorer makes just after the stat)

        return once(("score", trial), read)

    @property
    def case_dir(self) -> Path:
        """The hidden case set's folder: ``cases.yaml``, ``inputs/`` and ``refs/`` (spec Sec. 5.5.4)."""
        return self.private / "hidden" / self.lab.project.case_set

    def planted_methods(self, report: bool = True) -> dict[str, PlantedMethod] | None:
        """Return the problem's planted methods (:func:`read_planted_methods`), by name; read once a step.

        A file that cannot be used (the errors :func:`read_planted_methods` lists) does not stop the step: the owner gets one hidden
        ``planted.failed`` (``bad_methods``, once for each distinct error) and ``None`` is returned, so planted runs are neither made
        nor checked until it is fixed. Noise runs do not need the file. A reader that only looks (the owner's page) passes
        ``report=False``: it gets the same result and sends no event.
        """
        try:
            return read_planted_methods(self.private, self.lab.project.case_set)
        except (
            OSError,
            ValueError,
            AttributeError,
            yaml.YAMLError,
        ) as error:  # a pydantic ValidationError is a ValueError; a file that is not a mapping gives AttributeError
            detail = " ".join(f"planted.yaml: {error}".split())[:300]
            if report and ("planted", "-", detail) not in self.warned:
                self.warned.add(("planted", "-", detail))
                logger.error("the planted methods are unusable: %s", detail)
                emit(self.events, "planted.failed", "planted.yaml", "the planted methods file is unusable", data={"hidden": True, "reason": "bad_methods", "error": detail})  # fmt: skip
            return None

    def planted_method(
        self, trial: str, methods: dict[str, PlantedMethod]
    ) -> str | None:
        """Return the name of the planted method a run belongs to, or ``None``: the one whose overrides (the case's and the method's) are the run's.

        The one matching rule, for :meth:`check_planted` and the owner's page (:func:`autoresearch.investigator.owner_section`).
        """
        return next((n for n, m in methods.items() if [override_arg(k, v) for k, v in m.overrides.items()] == self.runs[trial].overrides), None)  # fmt: skip

    def warn_opening(self, kind: str, problem: str, cause: str, need: str) -> None:
        """Tell, once for each ``(kind, problem, cause)`` (also after a restart: :meth:`load` rebuilds ``warned``), that the opening runs of a problem wait.

        A ``noise`` kind (the opening or the retry of a noise run) is ``problem.opening_waits``: the owner is pinged and the postdoc
        is told "the opening runs of P wait for <need>", because ``allocate_budget`` stays refused until the problem is ready.
        A ``planted`` kind is the hidden ``budget.lab_checks`` for the owner alone. ``cause`` is a refusal code or ``no_baseline_commit``.
        """
        if (kind, problem, cause) in self.warned:
            return
        self.warned.add((kind, problem, cause))
        logger.error("the opening %s runs of %s wait for %s", kind, problem, need)
        if kind == "planted":
            emit(self.events, "budget.lab_checks", problem, f"the planted runs of {problem} wait for budget.lab_checks", data={"hidden": True, "cause": cause})  # fmt: skip
        else:
            emit(self.events, "problem.opening_waits", problem, f"the opening runs of {problem} wait for {need}", data={"agent": "postdoc", "cause": cause})  # fmt: skip

    def closed_problems(self) -> set[str]:
        """Return the problems the professor finished: the targets of the ``problem_finished`` requests (``FlowTools.finish_problem``) whose latest decision is ``approve`` (D-279).

        An approved closing report ends one approach (D-050), never the problem. The one rule of "finished": the opening runs, a move, a waiting
        entry, a candidate, a fix pull and the file of a new approach note (``FlowTools.write_approach_note``) all read this set. Approaches under
        way go on to their end: their shares, trials, reports and candidates are not touched.
        """
        return finished_problems(self.approvals())

    def deciding_problems(self) -> set[str]:
        """Return the problems whose ``problem_finished`` request the professor has not decided yet (D-286): the one rule of "a finish is being decided".

        While it is open the lab holds the objection window of a ``proposed`` note of the problem (``FlowTools.expire_windows``), and its student may rest
        (``LabView.stop``): the lab does not move the note by itself until the professor decides.
        """
        return finished_problems(self.approvals(), None)

    def open_problems(self, methods: dict[str, PlantedMethod] | None) -> None:
        """From phase 2, give each open problem its opening runs and announce when it is ready (spec Sec. 5.5.5; one pass of :meth:`step`).

        Idempotent, so it also serves a problem written meanwhile, the phase upgrade and a restart. A problem the professor
        closed is skipped. For each other problem with no run of the kind yet:

        1. **Noise runs:** ``evaluation.noise_seeds`` visible ``noise`` runs of the baseline, the template and steps of
           ``evaluation.noise_run``, charged to the problem pool, packed ``gpus_per_node`` to a job.
        2. **Planted runs:** one hidden ``planted`` run of each method of ``methods`` (none if the file is unusable) on the method's
           case: its overrides are the case's and the method's (:meth:`planted_methods`), its folders its own case's inputs
           (``cases/``: the case set's ``inputs/`` less the entries named after the other cases) and ``methods/``. One job (the hidden server cannot share a job with the visible one), charged to
           ``budget.lab_checks``.
        3. **Waiting:** a refusal (budget, days, or no ``baseline_commit``) is told once for each cause (:meth:`warn_opening`)
           and the opening is tried again at every pass.
        4. **Ready:** once every noise run has ended, and no failed one still waits for its retry, at the last end plus one noise
           job's requested walltime: ``planted.failed`` (``not_ended``, owner only) if a planted run has not ended, then
           ``problem.ready`` (journal only, news for the postdoc). A run has ended when its job did (:data:`ENDED`). Only noise
           runs and the fixed walltime decide the time, so no planted run shows in it (spec Sec. 5.5.9, item 8).
        """
        if self.lab.lab.phase < 2:
            return
        run, have = self.lab.evaluation.noise_run, {(r.kind, r.problem) for r in self.runs.values() if r.kind in ("noise", "planted")}  # fmt: skip
        names = (
            set(read_case_set(self.case_dir)) if methods else set()
        )  # the case set is complete: planted_methods read it in this pass
        plan = [
            ("noise", [{}] * self.lab.evaluation.noise_seeds, None),
            ("planted", [m.overrides for m in (methods or {}).values()], [{"cases": self.case_dir / "inputs", "methods": self.private / "methods", "omit": sorted(names - {m.case})} for m in (methods or {}).values()]),
        ]  # fmt: skip
        closed = self.closed_problems()
        for path in sorted(
            (self.notebook / "problems").glob("P-*/problem.md"), key=numeric_order
        ):
            todo = [(k, c, src) for k, c, src in plan if c and (k, path.parent.name) not in have and path.parent.name not in closed]  # fmt: skip
            problem = self.find(Problem, path.parent.name)[0] if todo else None
            for kind, cases, src in todo:
                seeds = list(range(len(cases))) if kind == "noise" else [0] * len(cases)
                if not problem.baseline_commit:
                    self.warn_opening(
                        "noise", problem.id, "no_baseline_commit", "a baseline commit"
                    )
                    continue
                try:
                    self.check_budgets(kind, problem, None, self.quote(self.lab.templates[run.template], run.steps, seeds)[1], len(seeds))  # fmt: skip
                except Refusal as refusal:
                    self.warn_opening(
                        kind, problem.id, refusal.code, f"budget: {refusal.reason}"
                    )
                    continue
                self.add_batch(kind, template=run.template, overrides=cases, seeds=seeds, steps=run.steps, commit=problem.baseline_commit, branch=self.lab.project.main_branch, problem=problem.id, src=src)  # fmt: skip
        retried = {r.retry_of for r in self.runs.values() if r.retry_of}
        for problem_id in sorted(
            {r.problem for r in self.runs.values() if r.kind == "noise"} - self.ready
        ):
            noise = sorted(
                t
                for t, r in self.runs.items()
                if r.kind == "noise" and r.problem == problem_id
            )
            waits = any(self.last[t]["state"] == "failed" and self.last[t].get("failure") in LAB_FAULTS and self.runs[t].retry_of is None and t not in retried for t in noise)  # fmt: skip
            if waits or not all(t in self.ended_at for t in noise):
                continue
            due = max(datetime.fromisoformat(self.ended_at[t]) for t in noise) + timedelta(seconds=self.walltime(self.batches()[self.runs[noise[0]].batch]))  # fmt: skip
            if self.clock() < due:
                continue
            if any(t not in self.ended_at for t, r in self.runs.items() if r.kind == "planted" and r.problem == problem_id):  # fmt: skip
                emit(self.events, "planted.failed", problem_id, f"a planted run of {problem_id} had not ended when the problem was released", data={"hidden": True, "reason": "not_ended"})  # fmt: skip
            emit(self.events, "problem.ready", problem_id, f"{problem_id} is ready: the postdoc may allocate budgets", data={"agent": "postdoc"})  # fmt: skip
            self.ready.add(problem_id)

    def check_planted(self, methods: dict[str, PlantedMethod] | None) -> None:
        """Compare each ended planted run with the expected outcome of its method; a mismatch is ``planted.failed`` to the owner only (spec Sec. 5.5.5, item 3).

        A run is checked once it is scored or in a terminal state (a ``finished`` one is waiting for the scorer). It is matched to its
        method by its overrides, the case's and the method's (:meth:`planted_methods`). Its score is the mean over cases of ``acceptance.primary_score`` in its score record
        (:meth:`score_record`). A run that failed through a lab fault is ``lab_fault`` (it is not repeated); one that ended
        with no score otherwise, an unknown method or a score outside ``expected`` is ``wrong_answer``. A check that passes is ``planted.passed``. Both events are hidden class: their
        subject is the run, their data hold the method, the score and the bounds, and nothing of them reaches an agent
        (``pings.event_class``). Nothing is checked while ``methods`` is ``None`` (an unusable file). Each run is checked once (``checked``, rebuilt from both events); the
        one exception is a ``wrong_answer`` that had no score of a scored run, which the lab made when it looked for a record under a name that had changed (D-185): it is checked
        again once (``rechecking``), a failure then carries ``rechecked`` and a pass supersedes the first failure.
        """
        todo = sorted(t for t, r in self.runs.items() if r.kind == "planted" and self.state(t) in TERMINAL | {"scored"} and t not in self.checked)  # fmt: skip
        if not todo or methods is None:
            return
        name = self.lab.acceptance.primary_score.name
        for trial in todo:
            self.checked.add(trial)
            method = self.planted_method(trial, methods)
            record = self.score_record(trial) if self.state(trial) == "scored" else None
            values = [
                c[name] for c in (record or {}).get("cases", {}).values() if name in c
            ]
            score = sum(values) / len(values) if values else None
            bounds = methods[method].expected if method else {}
            fault = (
                self.state(trial) == "failed"
                and self.last[trial].get("failure") in LAB_FAULTS
            )
            failed = (
                fault
                or method is None
                or score is None
                or not bounds.get("min", -math.inf)
                <= score
                <= bounds.get("max", math.inf)
            )
            data = {
                "hidden": True,
                "method": method,
                "score": score,
                "expected": bounds,
            }
            if failed:
                emit(self.events, "planted.failed", trial, f"a planted check of {self.runs[trial].problem} failed: method {method}, score {score}", data={**data, "reason": "lab_fault" if fault else "wrong_answer", "rechecked": trial in self.rechecking})  # fmt: skip
            else:
                emit(self.events, "planted.passed", trial, f"a planted check of {self.runs[trial].problem} passed: method {method}, score {score}", data=data)  # fmt: skip

    def clean_after_crash(self) -> None:
        """Cold-start step 10: remove what a ``serve`` that was killed left behind (spec Sec. 9, step 10; ``docs/notes/plans/wp9b_part2.md`` item 7).

        Called once, before any step, in the new ``serve`` (no scorer or fetch of this start runs yet):

        1. **Children:** a ``rread`` child (:data:`autoresearch.rread.CHILD`) whose parent is gone (parent
           process 1: it was orphaned when ``serve`` died) is sent ``SIGKILL`` to its process group. A child
           of another live ``serve`` of the same user has a live parent and is left alone.
        2. **Containers:** every ``<lab>--scorer-*`` and ``<lab>--fetch-*`` container is removed
           (``podman-hpc rm --force``).
        3. **Folders:** each trial's ``score/`` (the scorer's copies, references included) and, for a trial
           that is not waiting for a job or running, its ``cases/`` and ``methods/``, except that a ``finished``
           trial keeps its ``methods/`` (the states that are safe are ``scored``, ``failed``, ``invalid``,
           ``cancelled``, ``rejected``, ``reviewed`` and ``counted``); every ``fetch/<agent>/``.
        4. **Scoring is queued again** by itself: a trial the scorer was working on is still ``finished``
           (no scorer child is known at start), so :meth:`score` starts it again.

        Raises
        ------
        RuntimeError
            If ``podman-hpc ps`` fails: the message names the command and its error text.
        """
        for proc in Path("/proc").glob("[0-9]*"):
            try:
                argv = (proc / "cmdline").read_bytes().decode().split("\0")[:-1]
                parent = int((proc / "stat").read_text().rpartition(")")[2].split()[1])
                if argv == rread.CHILD and parent == 1:
                    os.killpg(int(proc.name), signal.SIGKILL)
            except (OSError, ValueError):  # gone, not ours, or not readable
                continue
        podman, env = shutil.which("podman-hpc", path=scoring.HOST_PATH), podman_env(self.site.containers.podman_scratch)  # fmt: skip
        if (
            podman is None
        ):  # no container tool, so no container was left; the scorer refuses loudly when it needs one
            logger.warning("podman-hpc is not on %s: no scorer or fetch container to clean up", scoring.HOST_PATH)  # fmt: skip
        else:
            command = [podman, "ps", "--all", "--format", "{{.Names}}", "--filter", f"name=^{re.escape(self.lab.lab.instance)}--(scorer|fetch)-"]  # fmt: skip
            try:  # without the list, leftover scorer and fetch containers would stay and the clean-up would be wrong
                listed = subprocess.run(command, env=env, capture_output=True, text=True, check=True, timeout=300)  # noqa: S603  # fmt: skip
            except (OSError, subprocess.SubprocessError) as error:
                raise RuntimeError(f"the clean-up after a crash could not list containers: `{shlex.join(command)}` failed: {getattr(error, 'stderr', None) or error}") from error  # fmt: skip
            for name in listed.stdout.split():
                subprocess.run([podman, "rm", "--force", "--time", "0", name], env=env, capture_output=True, check=False, timeout=300)  # noqa: S603  # fmt: skip
        for trial in self.last:
            folder = self.root / "trials" / trial
            shutil.rmtree(folder / "score", ignore_errors=True)
            state = self.state(trial)
            if state not in ("pending", *IN_JOB):
                for copy in (
                    "cases",
                    *(() if state == "finished" else ("methods",)),
                ):  # a finished planted run keeps its methods/ until it is scored (``scoring.score_trial`` removes them)
                    shutil.rmtree(folder / copy, ignore_errors=True)
        for folder in (
            *(self.root / "fetch").glob("*"),
            *(self.root / "trials").glob("HW-*"),
            *(self.state_dir / "outputs").glob("*.tmp"),
        ):  # an ``HW-`` folder holds a staged copy of a hidden run's outputs; a ``.tmp`` one a copy that was not finished (item 7)
            shutil.rmtree(folder, ignore_errors=True)

    def close(self) -> None:
        """Kill the scorer child and the upload child, if they run (``serve``'s shutdown); the trial is scored again at the next start, and uploaded at a later fixed time."""
        for running in (self.scorer, self.uploader):
            if running is not None:
                running[1].close()
        self.scorer = self.uploader = None


def write_lab_files(root: Path, instance: str, preamble: str) -> None:
    """Cold-start step 5: write ``.the_lab/preamble.sh`` (what every job runs first) and ``.the_lab/instance.id`` in both server clones.

    It also removes the_lab.api's lifecycle lock of each server (``<bare repository>.the-lab-lifecycle-lock``, a
    folder the executor makes with ``mkdir`` and never steals, ``executors/slurm.py`` ``_git_lifecycle``): at
    this step no server of this lab runs, so a lock found here belongs to a ``serve`` that was killed.

    Both files must exist in a server's repository before it submits a job (the_lab.api audit
    Sec. 3). They are the lab's, written before the servers start; a ``.the_lab`` entry in an
    agent's branch is refused at gate 3, so nothing an agent commits can replace them.

    The ids are ``<lab>--visible`` and ``<lab>--hidden`` (spec Sec. 1.5, R5-36). Slurm job names
    are ``thelab-<id>-<label>`` and labels restart at 1.1 in each server, so equal ids would let
    one server adopt the other's job; and since a lab name cannot hold ``--``, the prefix
    ``thelab-<lab>--`` tags exactly this lab's jobs.

    Raises
    ------
    ValueError
        If a clone already holds a different id: the id names that server's job folders, so
        changing it would lose track of the lab's jobs.
    """
    for folder, server, name in (
        ("project", "visible", "thelab"),
        ("project-hidden", "hidden", "thelab-hidden"),
    ):
        shutil.rmtree(
            root / "servers" / name / "bare.git.the-lab-lifecycle-lock",
            ignore_errors=True,
        )  # a killed ``serve`` left it
        lab_dir = root / folder / ".the_lab"
        lab_dir.mkdir(exist_ok=True)
        write_durable(lab_dir / "preamble.sh", preamble + "\n")
        path, wanted = lab_dir / "instance.id", f"{instance}--{server}\n"
        if path.exists() and path.read_text() != wanted:
            raise ValueError(
                f"{path} holds {path.read_text().strip()!r}, not {wanted.strip()!r}; it names the "
                "server's job folders, so remove it only when the lab has no jobs in flight"
            )
        write_durable(path, wanted)


def provenance(lab: Settings, private: Path, site_file: Path) -> dict[str, Any]:
    """Return what every run record of this start carries: evaluator versions, configuration commits and the hashes of the templates' public data.

    ``working_commit`` is ``project.working_evaluator.commit``. ``private_commit`` is the last commit of the private repository that touched
    ``evaluator/`` (the folder that the scorer lays into a hidden run, :func:`autoresearch.scoring.stage_evaluator`) or ``hidden/<case_set>/`` (its
    cases and references, read by the hidden scoring), so a commit elsewhere in the repository (a planter file, ``lab.yaml``) never changes the evaluator version (D-185). It is ``None`` at phase 1, which has no
    hidden kind; from phase 2 a private repository with no such commit raises ``ValueError``, so ``serve`` refuses to start. The two configuration commits are the
    heads of the private repository and of the site file's repository.
    """
    heads = {
        name: lab_git(folder, "rev-parse", "HEAD")
        for name, folder in (("lab_yaml", private), ("site_file", site_file.parent))
    }
    if lab.lab.phase >= 2 and not lab_git(
        private, "log", "-1", "--format=%H", "--", "evaluator"
    ):  # the hidden kinds (phase 2) are scored by it
        raise ValueError(f"the private repository {private} has no commit that touched its evaluator/ folder, which the hidden kinds are scored with (project.private_evaluator)")  # fmt: skip
    if lab.lab.phase >= 2 and not lab.project.private_evaluator.startswith(
        "evaluator/"
    ):  # only that folder is laid in
        raise ValueError(f"project.private_evaluator {lab.project.private_evaluator!r} is not below evaluator/ of the private repository, the only folder of it that the scorer lays in")  # fmt: skip
    return {
        "evaluator": {
            "working_commit": lab.project.working_evaluator.commit,
            "private_commit": lab_git(
                private,
                "log",
                "-1",
                "--format=%H",
                "--",
                "evaluator",
                f"hidden/{lab.project.case_set}",
            )
            or None,
            "case_set": lab.project.case_set,
        },
        "config_commits": heads,
        "data_sha256": hash_data([p for t in lab.templates.values() for p in t.data]),
    }


def hash_data(paths: list[Path]) -> dict[str, str]:
    """Return ``{path: sha256}`` of every file of the templates' public data (files, or the files below a folder), for the run records."""
    found = {}
    for top in paths:
        for path in sorted([top] if top.is_file() else top.rglob("*")):
            if path.is_file():
                with path.open("rb") as handle:
                    found[str(path)] = hashlib.file_digest(handle, "sha256").hexdigest()
    return found
