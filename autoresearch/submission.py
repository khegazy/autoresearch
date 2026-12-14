"""Submission of trials (work package 9b): gates, budgets, caps, approvals, cancellation and the batch jobs.

One class, :class:`Submission`, holds everything that happens between an agent's
``submit_trial`` and a trial's final state, following interface specification Sections 4, 5.3
and 7 and 9 ("Submission without double counting"). Read it top to bottom:

1. **Tools.** :meth:`Submission.submit_trial` runs the gates of Section 5.3 in order and
   :meth:`Submission.cancel_trial` cancels a trial in any cancellable state. Both are blocking
   functions served by :mod:`autoresearch.lab_tools` under one lock, like every other writer.
2. **One path for every run.** :meth:`Submission.add_batch` is the only place trials come into
   being, for an agent's ``submit_trial`` and for a kind the lab launches itself (the scorer's
   hidden runs): run records through :func:`autoresearch.scoring.create_run`, one batch per
   ``gpus_per_node`` seeds, every trial ``pending``.
3. **The step.** :meth:`Submission.step` (run every few seconds under the same lock) follows the
   the_lab.api experiments and the trial folders to each trial's final state (Section 4.2),
   applies the professor's approvals (Section 7), moves ``pending`` batches to ``approved`` when
   no hold remains (gate 10) and creates their experiments. It runs no Slurm command: the
   patched the_lab.api does, and the lab only reads its experiments.

Where the state lives: a trial's state is its last ``trial.state`` event in
``state/events.jsonl`` and nothing else. ``state/runs/<id>/run.json`` is the run's inputs,
written once; ``result.json`` holds facts. The counters of Section 2.5 are computed in memory
from them at start (:meth:`Submission.load`); no counter file exists. Money is an integer number
of milli-node-hours everywhere (spec Sec. 3.4).

Extension points, marked ``EXTENSION`` in the code, are refused or left out as the specification
says: Phase 2 kinds (``skeptic_rerun``, ``review_test``) and gates 5, 6 and 8; the alert hold of
gate 10; candidate reservation (Section 4, rule 6); shared-QOS charging; scoring and review.
``docs/notes/plans/wp9b_part2.md`` lists them.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Literal

import httpx
from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
)

from autoresearch.durable import JsonlLog, read_jsonl
from autoresearch.git_fetch import FetchRefused, lab_git
from autoresearch.lab_tools import Refusal, Tool
from autoresearch.pings import emit
from autoresearch.proxy import Agent
from autoresearch.records import (
    TIME_RE,
    Approach,
    ApprovalRequest,
    Problem,
    Record,
    RunRecord,
    RunResult,
    Strict,
    Subject,
    append_decision,
    batch_change,
    canonical_sha256,
    find_record,
    ident,
    next_state_id,
    read_decisions,
    read_state_json,
    record_sha256,
    write_state_json,
)
from autoresearch.scorer import read_file
from autoresearch.scoring import create_run
from autoresearch.trial import (
    RUN_PREFIX,
    build_script,
    check_overrides,
    parse_override,
    utc_now,
    write_durable,
)

logger = logging.getLogger(__name__)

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


def _absolute(path: Path) -> Path:
    if not path.is_absolute():
        raise ValueError(
            f"{path}: paths in configuration are absolute (spec Section 0)"
        )
    return path


AbsPath = Annotated[Path, AfterValidator(_absolute)]


class Keys(BaseModel):
    """Only the keys this package reads; the configuration package's full models replace them."""

    model_config = ConfigDict(extra="ignore", frozen=True)


class Template(Keys):
    """``templates.<name>`` of ``lab.yaml`` (Sec. 2.3)."""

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


class LabIds(Keys):
    """``lab``: the instance name, its site and the phase."""

    instance: str
    site: str
    phase: int = 1


class WorkingEvaluator(Keys):
    """``project.working_evaluator``: the visible evaluation code, pinned."""

    path: str
    commit: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]


class ProjectKeys(Keys):
    """``project``: the keys submission reads."""

    working_evaluator: WorkingEvaluator

    protected_files: list[str] = []
    main_branch: str = "main"
    case_set: str  # PROPOSED: the spec's run record has a case set and no key names it


class Limits(Keys):
    """``students.max_jobs`` and ``jobs.total_max`` (Sec. 2.3)."""

    max_jobs: int = Field(2, ge=1)
    total_max: int | None = Field(
        4, ge=1
    )  # spec Sec. 2.3: 4 during the build; null lifts it only when written


class Communication(Keys):
    """``communication`` (Sec. 2.3): the limits on what agents say."""

    max_open_requests: int = Field(3, ge=1)
    message_max_chars: int = Field(4000, ge=1)
    objection_turns: int = Field(2, ge=1)


class PrimaryScore(Keys):
    """``acceptance.primary_score``: the score of Eq. (1), positive and lower is better (C-10)."""

    name: str
    lower_is_better: Literal[True] = True
    positive: Literal[True] = True


class Acceptance(Keys):
    """``acceptance`` (Sec. 2.3). ``delta`` is null until the baseline's spread is measured; it is also the rounding step of the scores agents see."""

    primary_score: PrimaryScore
    delta: float | None = Field(None, gt=0)
    alpha: float = Field(0.05, gt=0, lt=1)
    seeds: int = Field(10, ge=2)


class Ranking(Keys):
    """``ranking.keys`` (Sec. 2.3): candidates are ordered by these in turn. Never shown to agents."""

    keys: list[Literal["full_rounded", "working_mean", "nominated_at"]] = [
        "full_rounded",
        "working_mean",
    ]


class Settings(Keys):
    """The keys of ``lab.yaml`` that submission and the lab tools read (Sec. 2.3); node-hours become integer milli-node-hours."""

    lab: LabIds
    templates: dict[str, Template]
    budget: Budgets
    students: Limits = Limits()
    jobs: Limits = Limits()
    project: ProjectKeys
    communication: Communication = Communication()
    acceptance: Acceptance
    ranking: Ranking = Ranking()


class ShortQos(Keys):
    """``qos.short`` of the site file."""

    name: str
    max_minutes: int
    max_running: int
    max_queued: int


class Qos(Keys):
    """``qos`` of the site file."""

    full_node: str
    short: ShortQos


class SiteContainers(Keys):
    """``containers`` of the site file, the keys submission reads."""

    podman_scratch: AbsPath
    trial_flags: list[str]


class SiteSettings(Keys):
    """The keys of the site file that submission reads (Sec. 2.2)."""

    site: str
    account: str
    constraint: str
    gpus_per_node: int = Field(ge=1)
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
    ("queued", "running"), ("queued", "failed"), ("queued", "cancelled"),
    ("running", "finished"), ("running", "failed"), ("running", "cancelled"),
    ("finished", "scored"), ("finished", "invalid"), ("finished", "failed"),
    ("scored", "reviewed"), ("reviewed", "counted"), ("counted", "reviewed"),
})  # fmt: skip
TERMINAL = frozenset({"rejected", "cancelled", "failed", "invalid"})
IN_JOB = (
    "approved",
    "submit_unknown",
    "queued",
    "running",
)  # the states of a trial whose job exists or is about to
CANCELLABLE = ("pending", *IN_JOB)
LAB_FAULTS = frozenset(
    {"node_fault", "submit_lost", "scorer_error", "lab_io"}
)  # not charged to the student
# Slurm's own limits, as the patched executor's error text reports them (my reading of
# slurm.conf and sacctmgr documentation: not measured on Perlmutter; ``approved -> pending``).
SLURM_LIMIT = re.compile(
    r"QOSMax|AssocMax|AssocGrp|QOSGrp|accounting/QOS policy|job submit limit|MaxSubmitJobs",
    re.I,
)
POOLED = {
    "agent",
    "full_eval",
    "locked_test",
    "noise",
    "baseline",
    "boundary_test",
}  # pay from the problem pool
FILE_CAP = 4096  # bytes of a started or exit file


def walltime_s(template: Template, steps: int) -> int:
    """Return the requested walltime in whole seconds: ``steps x seconds_per_step x (1 + margin) + 5 minutes`` (Sec. 2.3), rounded up.

    Computed with ``Decimal`` so that a boundary such as 1000 x 0.9 x 1.5 is not moved by float error.
    """
    exact = (
        Decimal(steps)
        * Decimal(str(template.seconds_per_step))
        * (1 + Decimal(str(template.walltime_margin)))
    )
    return math.ceil(exact) + 300


def reserved_milli(seconds: int, trials: int) -> int:
    """One trial's reserved size in milli-node-hours: the job's ``walltime x 1 node x f`` shared by its trials, rounded up.

    Spec Sec. 2.5: reserved size is the requested walltime times nodes times f (f = 1 for whole
    nodes), and a trial's charge is its job's charge divided by the trials in the job.
    """
    return -(-seconds * 1000 // (3600 * trials))


class SubmitTrial(Strict):
    """Arguments of ``submit_trial`` (spec Sec. 5.2)."""

    template: str
    overrides: list[str] = Field(default_factory=list)
    seeds: list[int]
    approach: ident("A")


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
    fetch : callable
        ``fetch(agent, approach) -> commit``: gate 3, the commit fetch of Sec. 5.3
        (:func:`autoresearch.git_fetch.fetch_commit` in ``serve``); raises
        :class:`~autoresearch.lab_tools.Refusal` (``fetch_refused``).
    provenance : dict
        ``{evaluator: {working_commit, private_commit, case_set}, config_commits: {lab_yaml,
        site_file}, data_sha256}``: what every run record of this start carries.
    """

    def __init__(
        self, *, lab: Settings, site: SiteSettings, private: Path, root: Path, notebook: Path,
        events: JsonlLog, decisions: JsonlLog, clients: dict[str, httpx.Client],
        agent_state: Callable[[str], str], fetch: Callable[[Agent, Approach], str], provenance: dict[str, Any],
    ) -> None:  # fmt: skip
        if site.site not in lab.budget.project:
            raise ValueError(f"budget.project has no entry for the site {site.site!r}")
        if lab.lab.site != site.site:
            raise ValueError(
                f"lab.site {lab.lab.site!r} differs from the site file's {site.site!r}"
            )
        self.lab, self.site, self.notebook = lab, site, notebook
        self.state_dir, self.root = private / "state", root
        self.events, self.decisions, self.clients = events, decisions, clients
        self.agent_state, self.fetch, self.provenance = agent_state, fetch, provenance
        self.runs: dict[str, RunRecord] = {}
        self.last: dict[
            str, dict[str, Any]
        ] = {}  # trial -> data of its last trial.state event
        self.results: dict[str, RunResult] = {}
        self.experiment: dict[
            str, dict[str, Any]
        ] = {}  # batch -> {attempt, label, ended}
        self.cancel_asked: set[str] = set()
        self.intended: set[tuple[str, int]] = (
            set()
        )  # (batch, attempt) with a submit_intent event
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
        for entry in read_jsonl(self.events.path):
            kind, subject, data = (
                entry["event"],
                entry["subject"],
                entry.get("data", {}),
            )
            if kind == "trial.state":
                self.last[subject] = data
            elif kind == "trial.submit_intent":
                self.intended.add((subject, data["attempt"]))
            elif kind == "trial.experiment":
                self.experiment[subject] = {
                    "attempt": data["attempt"],
                    "label": data["label"],
                    "ended": False,
                }
            elif kind == "trial.batch_ended" and subject in self.experiment:
                self.experiment[subject]["ended"] = True
            elif kind == "trial.cancel_requested":
                self.cancel_asked.add(subject)
        # A run whose creation was cut off before it was announced (a crash between its record and
        # its first event) was never reported to anyone: it is cancelled, which charges nothing.
        for trial in sorted(self.runs.keys() - self.last.keys()):
            self.move([trial], "pending")
            self.move([trial], "cancelled")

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

    def move(self, trials: list[str], state: str, **data: object) -> None:
        """Append ``trial.state`` events moving trials to ``state`` (Sec. 4); a pair not in :data:`TRANSITIONS` raises.

        A move to the state a trial is in is a hold update: it is written only if ``waiting_for``
        or another datum changed. ``approval`` carries over from the previous event unless given.

        Parameters
        ----------
        trials : list of str
            Trial ids.
        state : str
            The new state.
        **data
            ``waiting_for`` (list of what holds the trial), ``failure``, ``approval`` (AR id), ``attempt``.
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
                **data,
                "state": state,
            }
            if old == new:
                continue
            emit(self.events, "trial.state", trial, f"{trial} is {state}", data=new)
            self.last[trial] = new

    # ---------------------------------------------------------------------------- budgets

    def charges(self, trials: list[str]) -> dict[str, int]:
        """Return what each trial of one batch costs now, in milli-node-hours.

        A trial that never started costs nothing (``rejected``, ``cancelled`` before a start, a
        submission that failed). A trial whose job's accounting arrived costs its share of the
        measured charge (``result.json``, ``charge_source`` ``sacct``). Every other trial shares the
        batch's whole reserved size (its trials' reserved sizes summed), rounded up: one batch is
        one job on one node, so a sibling cancelled before its start moves its share to the
        trials still in the job instead of freeing it (spec Sec. 2.5, "Trial charge").
        """
        cost, waiting = {}, []
        for trial in trials:
            state, result = self.state(trial), self.results.get(trial)
            started = result is not None and result.started_at is not None
            no_job = self.last[trial].get("failure") in ("submit_error", "submit_lost")
            if state == "rejected" or no_job or (state == "cancelled" and not started):
                cost[trial] = 0
            elif result is not None and result.charge_source == "sacct":
                cost[trial] = round(result.charge_node_hours * 1000)
            else:
                waiting.append(trial)
        job = sum(round(self.runs[t].reserved_node_hours * 1000) for t in trials)
        return cost | {t: -(-job // len(waiting)) for t in waiting}

    def spent(
        self,
        *,
        kinds: set[str] | None = None,
        student: str | None = None,
        agent_view: bool = False,
        **where: str,
    ) -> tuple[int, int]:
        """Return ``(milli-node-hours, trials)`` charged to the runs that match; the one counter of Sec. 2.5.

        Parameters
        ----------
        kinds : set of str, optional
            Run kinds to count (default: every kind).
        student : str, optional
            Count only this student's trials, leaving out lab faults (not charged to the student, Sec. 2.5).
        agent_view : bool
            Charge each started hidden run (``full_eval``, ``locked_test``, ``planted``) at its reserved
            size, not its measured one, so no number an agent sees depends on how long a hidden run took
            (spec Sec. 3.4, R-VIEW). The pool of a problem is counted this way.
        **where
            ``problem`` or ``site``: fields of the run record that must equal the value.
        """
        total = count = 0
        for trials in self.batches().values():
            for trial, milli_hours in self.charges(trials).items():
                run = self.runs[trial]
                if (kinds and run.kind not in kinds) or any(
                    getattr(run, k) != v for k, v in where.items()
                ):
                    continue
                if student is not None and (
                    run.student != student
                    or self.last[trial].get("failure") in LAB_FAULTS
                ):
                    continue
                if agent_view and run.kind in RUN_PREFIX and milli_hours > 0:
                    milli_hours = round(run.reserved_node_hours * 1000)
                total, count = total + milli_hours, count + (milli_hours > 0)
        return total, count

    def pool(self, problem: Problem) -> PoolSize:
        """Return a problem's pool: the latest ``pool_extension`` decision, else the problem's own, else the default."""
        extended = [
            d.value
            for d in read_decisions(self.decisions.path)
            if d.kind == "pool_extension" and d.target == problem.id
        ]
        if extended:
            return PoolSize.model_construct(node_hours=extended[-1]["node_hours_milli"], trials=extended[-1]["trials"], days=extended[-1]["days"])  # fmt: skip
        if problem.pool is not None:
            return PoolSize.model_construct(node_hours=problem.pool.node_hours_milli, trials=problem.pool.trials, days=problem.pool.days)  # fmt: skip
        return self.lab.budget.problem.default

    def allocations(self, problem: str) -> dict[str, dict[str, Any]]:
        """Return each student's current allocation on a problem, ``{student: {node_hours_milli, trials, ...}}``: the latest ``budget_allocation`` decision of each."""
        return {
            d.target: d.value
            for d in read_decisions(self.decisions.path)
            if d.kind == "budget_allocation" and d.value["problem"] == problem
        }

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
        so a call that fits exactly is accepted. The first that fails refuses.

        Raises
        ------
        Refusal
            ``budget_problem``, ``budget_student``, ``budget_site`` or ``budget_review``.
        """
        pool = self.pool(problem)
        if kind in POOLED:
            used, count = self.spent(kinds=POOLED, problem=problem.id, agent_view=True)
            if (
                used + need_milli > pool.node_hours
                or count + need_trials > pool.trials
                or datetime.now(UTC) - datetime.fromisoformat(problem.created_at)
                > timedelta(days=pool.days)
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
        # EXTENSION (Phase 2): kind review_test and skeptic_rerun check budget.review per problem.

    # ----------------------------------------------------------------------------- tools

    def tools(self) -> list[Tool]:
        """Return this package's tools for :func:`autoresearch.lab_tools.make_handler`."""
        students = frozenset({"student"})
        return [
            Tool("submit_trial", students | {"skeptic", "reviewer"}, 1, SubmitTrial, self.submit_trial),
            Tool("cancel_trial", students, 1, CancelTrial, self.cancel_trial),
        ]  # fmt: skip

    def find[R: Record](self, kind: type[R], ident_: str) -> tuple[R, str]:
        """Read a record of any kind from the notebook by id; ``Refusal`` ``not_found`` if there is none (one text for a missing and a malformed id)."""
        try:
            return find_record(self.notebook, kind, ident_)
        except FileNotFoundError:
            raise Refusal("not_found", f"no {kind.KIND} {ident_}") from None

    def submit_trial(self, agent: Agent, arguments: SubmitTrial) -> dict[str, Any]:
        """Submit one trial per seed of an approach, after the ten gates of spec Section 5.3, in order.

        Returns
        -------
        dict
            ``{trials: [{id, state, waiting_for}], reserved_node_hours}``; a trial the gates passed
            is ``pending`` and moves on as :meth:`step` finds no hold left.

        Raises
        ------
        Refusal
            The first gate that fails, with its code of Section 5.1.
        """
        # Gate 1: role, kind and approach. EXTENSION (Phase 2): a skeptic's `skeptic_rerun` and a
        # reviewer's `review_test` (budget.review, no fetch for the skeptic) are added here.
        if agent.role != "student":
            raise Refusal(
                "not_offered",
                f"{agent.role} trials are a phase 2 tool; the lab is in phase {self.lab.lab.phase}",
            )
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
        seeds, cap = arguments.seeds, 4 * self.site.gpus_per_node
        if (
            not 1 <= len(seeds) <= cap
            or len(set(seeds)) != len(seeds)
            or min(seeds) < 0
        ):
            raise Refusal(
                "invalid", f"seeds are 1 to {cap} distinct integers of at least 0"
            )
        # Gate 2: overrides.
        try:
            parsed = [parse_override(text) for text in arguments.overrides]
            overrides = dict(parsed)
            if len(overrides) != len(parsed):
                raise ValueError("an override key is given twice")
            check_overrides(
                overrides, {template.seed_key, template.steps_key}, template.overridable
            )
        except ValueError as error:
            raise Refusal("invalid", str(error)) from error
        # Gate 3: the commit fetch (the lab derives the ref from the approach; the caller names none).
        try:
            commit = self.fetch(agent, approach)
        except FetchRefused as error:
            raise Refusal("fetch_refused", str(error), attack=error.attack) from error
        # Gate 4: pause. EXTENSION: the usage pause and a lab-wide pause (package 9c) also refuse here.
        if self.agent_state(agent.lab_id) == "paused":
            raise Refusal("paused", "you are paused; wait for the lab to resume you")
        # Gates 5 and 6 (key-finding, summary, checkpoint) and gate 8 (unseen refinements): EXTENSION, phases 2 and 3.
        # Gate 7: budgets.
        problem, _ = self.find(Problem, approach.problem)
        per_trial, total = self.quote(template, approach.trial_steps, len(seeds))
        self.check_budgets("agent", problem, agent.lab_id, total, len(seeds))
        # Gate 9: large compute. Above per_trial for a trial, per_batch for the call: a request, the trials wait.
        limits = self.lab.budget.approval
        large = max(per_trial.values()) > limits.per_trial or total > limits.per_batch
        if large and any(r.requested_by == agent.lab_id and r.subject.type == "large_compute" and r.subject.target == approach.id and d is None for r, d in self.approvals()):  # fmt: skip
            raise Refusal(
                "duplicate_open",
                f"{approach.id} already has an open approval request for a large batch",
            )
        trials = self.add_batch("agent", template=arguments.template, overrides=overrides, seeds=seeds, steps=approach.trial_steps, commit=commit, branch=approach.branch, problem=problem.id, approach=approach.id, student=agent.lab_id)  # fmt: skip
        if large:
            self.request_approval(agent.lab_id, approach.id, trials)
        # Gate 10: the job slot and the holds are evaluated now, so the answer shows what waits.
        self.promote()
        return {
            "trials": [{"id": t, "state": self.state(t), "waiting_for": self.last[t]["waiting_for"]} for t in trials],
            "reserved_node_hours": total / 1000,
        }  # fmt: skip

    def quote(
        self, template: Template, steps: int, n_seeds: int
    ) -> tuple[dict[int, int], int]:
        """Return the reserved sizes of a call of ``n_seeds`` seeds: ``({trials in a batch: one trial's size}, total)``, in milli-node-hours.

        The same arithmetic prices a student's ``submit_trial`` and a candidate's hidden runs.
        """
        seconds = walltime_s(template, steps)
        sizes = [len(c) for c in self.chunks(list(range(n_seeds)))]
        per_trial = {n: reserved_milli(seconds, n) for n in sizes}
        return per_trial, sum(per_trial[n] * n for n in sizes)

    def chunks(self, seeds: list[int]) -> list[list[int]]:
        """Split seeds into batches of at most ``gpus_per_node``: one batch is one job on one node (Sec. 4.1)."""
        size = self.site.gpus_per_node
        return [seeds[i : i + size] for i in range(0, len(seeds), size)]

    def add_batch(
        self, kind: str, *, template: str, overrides: dict[str, bool | int | float | str], seeds: list[int],
        steps: int, commit: str, branch: str, problem: str | None = None, approach: str | None = None,
        student: str | None = None, retry_of: str | None = None, src: Path | None = None,
    ) -> list[str]:  # fmt: skip
        """Create the runs of one submission, every trial ``pending`` (the one path for agent and lab-launched kinds).

        Seeds are split into batches of ``gpus_per_node``; each batch gets the next ``B-`` id.
        A kind the lab launches itself (``full_eval``, ``locked_test``, ``planted``, ``noise``,
        ``baseline``) calls this directly with no student; its overrides may set any key but
        the seed, the steps and ``hydra.run.dir``, and it runs on the hidden server if
        :data:`~autoresearch.trial.RUN_PREFIX` says so.

        Parameters
        ----------
        kind : str
            A run kind. Only ``agent`` has gates; every other caller is the lab.
        template : str
            A key of ``templates``.
        overrides : dict
            Scalar Hydra overrides, already checked by the caller for an agent.
        seeds : list of int
            One trial per seed.
        steps : int
            Training steps.
        commit, branch : str
            The commit all trials run, and the branch it is on.
        problem, approach, student : str, optional
            Ids; none for a lab-launched kind.
        retry_of : str, optional
            The run this one repeats (same id letter).
        src : pathlib.Path, optional
            Folder of hidden cases or planted methods (:func:`autoresearch.scoring.create_run`).

        Returns
        -------
        list of str
            The new trial ids, in seed order.
        """
        tpl, seconds, made = self.lab.templates[template], None, []
        seconds = walltime_s(tpl, steps)
        for chunk in self.chunks(seeds):
            batch = next_state_id("B", (r.batch for r in self.runs.values()))
            for seed in chunk:
                record = {
                    "batch": batch, "lab": self.lab.lab.instance, "site": self.site.site, "problem": problem,
                    "approach": approach, "student": student, "commit": commit, "branch": branch,
                    "pending_capabilities": [], "evaluator": self.provenance["evaluator"],
                    "config_commits": self.provenance["config_commits"], "data_sha256": self.provenance["data_sha256"],
                    "reserved_node_hours": reserved_milli(seconds, len(chunk)) / 1000,
                    "review_required": self.lab.lab.phase >= 2, "retry_of": retry_of,
                }  # fmt: skip
                trial = create_run(
                    self.state_dir, self.root / "trials", kind, record=record, src=src, template=template,
                    image=tpl.image, entry=tpl.entry, seed_key=tpl.seed_key, seed=seed, steps_key=tpl.steps_key,
                    steps=steps, outputs=tpl.outputs, overrides=overrides,
                    overridable=tpl.overridable if kind == "agent" else None,
                )  # fmt: skip
                self.runs[trial] = read_state_json(
                    self.state_dir / "runs" / trial / "run.json", RunRecord
                )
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
            for p in sorted((self.state_dir / "approvals").glob("AR-*.json"))
        ]
        return [(request, decided.get(request.id)) for request in found]

    def subject(self, approach_id: str, trials: list[str]) -> Subject:
        """Build a gate-9 ``large_compute`` subject from the pending trials (Sec. 3.4): the one function for issuing and for checking.

        ``base`` is the approach's ``record_sha256``; ``change`` is the trials' stable inputs,
        sorted, with the batch's reserved size, so the hash does not depend on trial ids.
        """
        approach, body = self.find(Approach, approach_id)
        specs = [
            {
                "template": r.template, "overrides": r.overrides, "seed": r.seed, "steps": r.steps, "commit": r.commit,
                "nodes": 1, "gpus": 1, "walltime_s": walltime_s(self.lab.templates[r.template], r.steps),
            }
            for r in (self.runs[t] for t in trials)
        ]  # fmt: skip
        reserved = sum(round(self.runs[t].reserved_node_hours * 1000) for t in trials)
        return Subject(type="large_compute", target=approach_id, base=record_sha256(approach, body), change=batch_change(specs, reserved))  # fmt: skip

    def request_approval(
        self, student: str, approach_id: str, trials: list[str]
    ) -> None:
        """File a ``large_compute`` request for trials and hold them ``pending`` for it (gate 9).

        If the student already has ``communication.max_open_requests`` open requests, no request is
        filed: the trials wait with ``waiting_for: approval_cap`` and :meth:`step` files it when
        one closes (Sec. 5.1).
        """
        opened = sum(
            1 for r, d in self.approvals() if r.requested_by == student and d is None
        )
        if opened >= self.lab.communication.max_open_requests:
            self.move(trials, "pending", waiting_for=["approval_cap"])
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
            data={"agent": requested_by},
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
        4. **Deferred requests** (``approval_cap``) are filed when the student is under the cap.
        """
        held: dict[str, list[str]] = defaultdict(list)
        for trial, data in self.last.items():
            if data["state"] == "pending" and (
                data.get("approval") or "approval_cap" in data["waiting_for"]
            ):
                held[
                    data.get("approval")
                    or f"cap:{self.runs[trial].student}:{self.runs[trial].approach}"
                ].append(trial)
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
                continue
            if not trials:
                continue
            if decision.value in ("reject", "send_back"):
                self.move(trials, "rejected", approval=request.id)
            elif decision.request_sha256 == request.sha256 == canonical_sha256(self.subject(request.subject.target, trials).model_dump(mode="json")):  # fmt: skip
                self.move(trials, "pending", approval=request.id)
            else:
                append_decision(self.decisions, kind="approval", by="lab_manager", target=request.id, value="stale", reason="what was approved changed before it was applied", request_sha256=request.sha256)  # fmt: skip
                self.request_approval(
                    request.requested_by, request.subject.target, trials
                )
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

    def promote(self) -> None:
        """Move ``pending`` batches to ``approved`` when no hold remains, oldest first (gate 10, Sec. 4 ``pending -> approved``).

        The holds, each named in ``waiting_for``: ``approval`` and ``approval_cap`` (gate 9),
        ``student_jobs`` (``students.max_jobs`` own jobs, D-014: lab-launched jobs have no student
        and are not counted), ``total_jobs`` (``jobs.total_max``, D-020) and ``qos_limit`` (the
        short QOS's ``max_queued`` and ``max_running``). A batch occupies a slot from ``approved``
        until its experiment ended. A whole batch moves together: one batch is one job.
        EXTENSION: candidate slot reservation (rule 6), alert holds, pack wait and the site
        ceiling hold here too.
        """
        batches, short = self.batches(), self.site.qos.short
        live = [b for b, ts in batches.items() if any(self.state(t) in IN_JOB for t in ts) or (b in self.experiment and not self.experiment[b]["ended"])]  # fmt: skip
        for batch, all_trials in sorted(batches.items()):
            trials = [t for t in all_trials if self.state(t) == "pending"]
            if not trials:
                continue
            holds = sorted(
                {
                    w
                    for t in trials
                    for w in self.last[t]["waiting_for"]
                    if w in ("approval", "approval_cap")
                }
            )
            if not holds:
                student = self.runs[trials[0]].student
                if (
                    student
                    and sum(
                        1 for b in live if self.runs[batches[b][0]].student == student
                    )
                    >= self.lab.students.max_jobs
                ):
                    holds.append("student_jobs")
                if (
                    self.lab.jobs.total_max is not None
                    and len(live) >= self.lab.jobs.total_max
                ):
                    holds.append("total_jobs")
                if self.qos_of(trials[0]) == short.name:
                    on_short = sum(
                        1 for b in live if self.qos_of(batches[b][0]) == short.name
                    )
                    if on_short >= min(short.max_queued, short.max_running):
                        holds.append("qos_limit")
                if not holds:
                    live.append(batch)
            self.move(trials, "pending" if holds else "approved", waiting_for=holds)

    def qos_of(self, trial: str) -> str:
        """Return the QOS a trial's job uses: the short one if its walltime fits ``qos.short.max_minutes``, else ``full_node``."""
        run = self.runs[trial]
        short = self.site.qos.short
        seconds = walltime_s(self.lab.templates[run.template], run.steps)
        return (
            short.name if seconds <= short.max_minutes * 60 else self.site.qos.full_node
        )

    # ------------------------------------------------------------------------------ cancel

    def cancel_trial(self, agent: Agent, arguments: CancelTrial) -> dict[str, Any]:
        """Cancel one of the caller's own trials; its siblings in the batch are unaffected (Sec. 4, rule 5).

        * ``pending`` or ``approved`` with no experiment yet: cancelled at once and left out of its batch.
        * ``approved`` with an experiment, ``queued`` or ``running``: a ``cancel`` file is written in the
          trial's folder, which the job script obeys within 30 s (a step not started is skipped, a
          running step gets ``SIGTERM``), and the trial is ``cancelled``; a running trial is charged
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
            ``not_found`` for an id that is not the caller's own agent trial; ``invalid`` for a trial no longer cancellable.
        """
        run = self.runs.get(arguments.trial)
        if run is None or run.student != agent.lab_id or run.kind != "agent":
            raise Refusal("not_found", f"no trial {arguments.trial}")
        if self.state(arguments.trial) in ("queued", "running"):
            self.read_trial_files(
                arguments.trial
            )  # a start not yet seen is charged; an exit is final
        state = self.state(arguments.trial)
        if state not in CANCELLABLE:
            raise Refusal(
                "invalid",
                f"{arguments.trial} is {state}; only trials that are pending, in a job or running can be cancelled",
            )
        if state == "submit_unknown":
            if arguments.trial not in self.cancel_asked:
                emit(
                    self.events,
                    "trial.cancel_requested",
                    arguments.trial,
                    f"cancel of {arguments.trial} waits for its submission to settle",
                )
                self.cancel_asked.add(arguments.trial)
            return {"trial": arguments.trial, "state": state, "applied": False}
        self.apply_cancel(arguments.trial)
        return {"trial": arguments.trial, "state": "cancelled", "applied": True}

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
            client, seconds = (
                self.clients[server],
                walltime_s(self.lab.templates[run.template], run.steps),
            )
            meta = {
                "lab_batch_id": batch, "lab_attempt": attempt, "EXPECTED_COMMIT": run.commit,
                "slurm_options": {"time": f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}", "qos": self.qos_of(trials[0])},
                "requirements": {"kind": "gpu", "units": len(trials)},
            }  # fmt: skip
            if (batch, attempt) not in self.intended:
                emit(self.events, "trial.submit_intent", batch, f"submitting {batch}, attempt {attempt}", data={"attempt": attempt, "trials": trials})  # fmt: skip
                self.intended.add((batch, attempt))
            script = build_script(
                self.root / "trials", trials, batch_id=batch, job_python=str(self.site.job_python),
                podman_scratch=self.site.containers.podman_scratch, flags=self.site.containers.trial_flags,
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
            emit(
                self.events,
                "trial.experiment",
                batch,
                f"{batch} is {label}",
                data={"attempt": attempt, "label": label},
            )
            self.experiment[batch] = {
                "attempt": attempt,
                "label": label,
                "ended": False,
            }
            for trial in trials:
                write_durable(self.state_dir / "runs" / trial / "result.json", self.dump_result(trial, server=server, experiment_label=label, charge_node_hours=self.runs[trial].reserved_node_hours))  # fmt: skip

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

        1. **Submission:** the experiment's status and meta map to ``approved``, ``submit_unknown``,
           ``queued``, ``approved -> pending`` (Slurm's own limit; the next submission is a new attempt, D-014)
           or ``failed`` (``submit_error``, ``submit_lost``). A cancel asked while a submission was unsettled
           is applied once it settles.
        2. **Trial folders:** ``started`` makes a queued trial ``running``; ``exit`` makes it ``finished``
           or ``failed`` (``nonzero_exit``). Both are read under R-READ every call.
        3. **End of the experiment:** trials still ``queued`` or ``running`` fail (``walltime``, ``node_fault``
           or ``no_exit``); the batch frees its slot; the job's charge (``slurm_elapsed_s`` x nodes), shared
           by the trials that started, replaces the reserved size in each ``result.json``.
        4. **A batch whose trials are all cancelled** has its experiment cancelled through the_lab.api.
        """
        for batch, trials in self.batches().items():
            experiment = self.experiment.get(batch)
            if experiment is None or experiment["ended"]:
                continue
            client = self.clients[self.server_of(trials[0])]
            try:
                reply = client.get(f"/api/v1/experiments/{experiment['label']}")
                reply.raise_for_status()
            except httpx.HTTPError as error:
                logger.warning("could not read %s: %s", experiment["label"], error)
                continue
            exp = reply.json()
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
            elif status == "failed" and not meta.get("slurm_job_id"):
                limit = bool(SLURM_LIMIT.search(error_text))
                for trial in in_job:
                    if trial in self.cancel_asked:
                        self.apply_cancel(trial)
                    elif self.state(trial) == "submit_unknown":
                        self.move([trial], "failed", failure="submit_lost")
                    elif limit:
                        self.move([trial], "pending", waiting_for=["qos_limit"])
                    elif self.state(trial) == "approved":
                        self.move([trial], "failed", failure="submit_error")
            for trial in [t for t in trials if self.state(t) in ("queued", "running")]:
                self.read_trial_files(trial)
            for trial in [
                t
                for t in trials
                if t in self.cancel_asked and self.state(t) in ("queued", "running")
            ]:
                self.apply_cancel(trial)
            if ended:
                self.settle_experiment(batch, trials, status, meta)
            elif all(self.state(t) == "cancelled" for t in trials):
                client.post(
                    f"/api/v1/experiments/{experiment['label']}/cancel"
                ).raise_for_status()

    def read_trial_files(self, trial: str) -> None:
        """Move a trial by its ``started`` and ``exit`` files (the job script's, read under R-READ; an unreadable file is ignored with a warning)."""
        folder, found = self.root / "trials" / trial, {}
        for name in ("started", "exit"):
            try:
                found[name] = json.loads(read_file(folder, [name], FILE_CAP))
            except FileNotFoundError:
                pass
            except (ValueError, OSError) as error:
                logger.warning("%s/%s unreadable: %s", trial, name, error)
        if "started" in found and self.state(trial) == "queued":
            self.move([trial], "running")
            write_durable(
                self.state_dir / "runs" / trial / "result.json",
                self.dump_result(trial, started_at=self.time_of(found["started"])),
            )
        if "exit" in found and self.state(trial) in ("queued", "running"):
            if self.state(trial) == "queued":
                self.move([trial], "running")
            code = found["exit"].get("exit_code")
            code = code if isinstance(code, int) and not isinstance(code, bool) else -1
            self.move(
                [trial],
                "finished" if code == 0 else "failed",
                **({} if code == 0 else {"failure": "nonzero_exit"}),
            )
            write_durable(self.state_dir / "runs" / trial / "result.json", self.dump_result(trial, exit_code=code, finished_at=self.time_of(found["exit"])))  # fmt: skip

    @staticmethod
    def time_of(written: dict[str, Any]) -> str:
        """Return the ``at`` time a job script wrote, or the present time if it wrote none that is a time (spec Sec. 0)."""
        at = written.get("at")
        return at if isinstance(at, str) and re.fullmatch(TIME_RE, at) else utc_now()

    def settle_experiment(
        self, batch: str, trials: list[str], status: str, meta: dict[str, Any]
    ) -> None:
        """Settle an ended experiment: fail trials without an ``exit``, free the slot, replace reserved sizes by the measured charge."""
        slurm_state = str(meta.get("slurm_state", ""))
        failure = "walltime" if slurm_state.startswith("TIMEOUT") else "node_fault" if slurm_state.startswith("NODE_FAIL") else "no_exit"  # fmt: skip
        for trial in [t for t in trials if self.state(t) in ("queued", "running")]:
            self.move([trial], "failed", failure=failure)
        for trial in [
            t for t in trials if self.state(t) in ("approved", "submit_unknown")
        ]:
            self.move([trial], "failed", failure="submit_error")
        if (
            meta.get("slurm_elapsed_s") is not None
            and meta.get("slurm_nodes") is not None
        ):
            label = self.experiment[batch]["label"]
            sharing = [t for t in trials if (r := self.results.get(t)) and r.experiment_label == label and not (self.state(t) == "cancelled" and r.started_at is None)]  # fmt: skip
            job_milli = -(
                -int(meta["slurm_nodes"]) * int(meta["slurm_elapsed_s"]) * 1000 // 3600
            )
            for trial in sharing:
                share = -(-job_milli // len(sharing))
                write_durable(self.state_dir / "runs" / trial / "result.json", self.dump_result(trial, charge_node_hours=share / 1000, charge_source="sacct", slurm_job_id=str(meta.get("slurm_job_id") or "")))  # fmt: skip
        emit(
            self.events,
            "trial.batch_ended",
            batch,
            f"the job of {batch} ended: {status}",
        )
        self.experiment[batch]["ended"] = True

    def step(self) -> None:
        """One pass of everything that moves trials, in this order (Sec. 4); call under the lab's lock.

        Following first lets a slot freed by a job that ended be used by the holds and the
        launch of the same pass.
        """
        self.follow()
        self.apply_approvals()
        self.promote()
        self.launch()


def write_lab_files(root: Path, instance: str, preamble: str) -> None:
    """Cold-start step 5: write ``.the_lab/preamble.sh`` (what every job runs first) and ``.the_lab/instance.id`` in both server clones.

    Both files must exist in a server's repository before it submits a job (the_lab.api audit
    Sec. 3). They are the lab's, written before the servers start; a ``.the_lab`` entry in an
    agent's branch is refused at gate 3, so nothing an agent commits can replace them.
    """
    for folder in ("project", "project-hidden"):
        lab_dir = root / folder / ".the_lab"
        lab_dir.mkdir(exist_ok=True)
        write_durable(lab_dir / "preamble.sh", preamble + "\n")
        write_durable(lab_dir / "instance.id", instance + "\n")


def provenance(lab: Settings, private: Path, site_file: Path) -> dict[str, Any]:
    """Return what every run record of this start carries: evaluator versions, configuration commits and the hashes of the templates' public data.

    ``working_commit`` is ``project.working_evaluator.commit``; ``private_commit`` and the two
    configuration commits are the heads of the private repository and of the site file's repository.
    """
    heads = {
        name: lab_git(folder, "rev-parse", "HEAD")
        for name, folder in (("lab_yaml", private), ("site_file", site_file.parent))
    }
    return {
        "evaluator": {
            "working_commit": lab.project.working_evaluator.commit,
            "private_commit": heads["lab_yaml"],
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
