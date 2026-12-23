"""Checker sessions: the lab's skeptics, reviewers and investigators (interface spec Sec. 5.5.1, from ``lab.phase`` 2).

A *checker* is a fresh Claude session for one assignment. One class, :class:`Checkers`, holds everything about it that is
not a session mechanism (those are in :mod:`autoresearch.sessions`, :mod:`autoresearch.control` and :mod:`autoresearch.lab_view`):

1. **Assignment** (:meth:`Checkers.assign`): the one place a checker is made. The triggers of the other packages (a report, a
   nomination, ``request_study``) call it; no agent chooses a checker's target, inputs or instructions. It writes
   ``state/agents/<id>/assignment.json`` (:class:`~autoresearch.records.Assignment`) and the session record, which waits in the queue
   (:meth:`~autoresearch.sessions.Sessions.checker_queue`).
2. **Limits** (:meth:`Checkers.count_call`, :meth:`Checkers.step`, :meth:`Checkers.over_limit`): tool calls are counted by the
   ``PostToolUse`` hook and minutes by a clock that runs only while the session runs and none of its own trials is in flight. At the
   limit, :class:`~autoresearch.control.Control` ends the session and :meth:`Checkers.step` writes the record (or, after a
   ``budget_review`` refusal, writes none and later resumes the session).
3. **Tools** ``write_audit``, ``submit_review`` and ``submit_investigation``, and the checker's part of ``lab_state``
   (:meth:`Checkers.assignment_view`) and of the ``Stop`` rule (:meth:`Checkers.holds`).

Everything a checker is shown passes R-VIEW and R-SHOW: a skeptic sees a candidate only as its released verdict and rounded score, agent
text goes through :func:`~autoresearch.show.show`, and no hidden run, case, reference or timing is read here.
"""

from __future__ import annotations

import fnmatch
import json
import logging
import re
import time
from collections.abc import Callable, Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any

from pydantic import Field

from autoresearch.durable import read_jsonl
from autoresearch.flow_tools import (
    BODY_MAX_CHARS,
    HELD,
    FlowTools,
    finding_view,
    hold_audit,
    unaudited,
)
from autoresearch.git_fetch import lab_git
from autoresearch.lab_tools import Refusal, Tool
from autoresearch.pings import emit
from autoresearch.proxy import Agent
from autoresearch.records import (
    BUDGET_NEEDED,
    NOT_FINISHED,
    Approach,
    Assignment,
    Audit,
    Candidate,
    Finding,
    Investigation,
    PoolExtension,
    Problem,
    Record,
    Report,
    Request,
    Review,
    ReviewFinding,
    current_mark,
    find_record,
    glob_records,
    list_records,
    next_id,
    next_state_id,
    read_decisions,
    read_state_json,
    tool_input,
    write_record,
    write_state_json,
)
from autoresearch.sessions import CHECKER_ROLES, Sessions, role_of
from autoresearch.show import show
from autoresearch.submission import (
    IN_FLIGHT,
    LAB_FAULTS,
    REVIEW_KINDS,
    Submission,
    SubmitCheckerTrial,
)
from autoresearch.trial import utc_now, write_durable
from autoresearch.trial_tools import TrialTools

logger = logging.getLogger(__name__)

SCALE_LINES = 500  # a reviewer's tool-call limit grows from this many changed lines (spec Sec. 5.5.1, item 3; provisional)
SCALE_MAX = 4  # ... to this many times the base, at 4 * SCALE_LINES lines
BINARY_LINES = 100  # a binary file counts this many lines in ``git diff --numstat``
NOTE_PERCENT = (
    80  # the hook tells a checker what is left at this percentage of either limit
)
MAX_TICK_S = 60.0  # one clock tick adds at most this much: a lab manager that was down does not charge its checkers for it
ANSWER_KEYS = (
    "fault_real", "results_changed", "acceptance_easier", "planted_faults", "narrower_change",
    "raised_after_failure", "verdict_reason",
)  # fmt: skip  # the seven questions of the plan's "What the study must answer" (Plan L993-999; the last merges the verdict and what could not be checked)
HEX40 = re.compile(r"[0-9a-f]{40}")
INPUT_KINDS = {
    c.PREFIX: c
    for c in (Report, Finding, Request, Review, Audit, Approach, Investigation)
}  # ids that have a notebook path


class WriteAudit(tool_input(Audit, "A")):  # type: ignore[misc]
    """The A fields of an audit and its body."""

    body: str = Field("", max_length=BODY_MAX_CHARS)


class SubmitReview(tool_input(Review, "A")):  # type: ignore[misc]
    """The A fields of a review and its body. The lab counts ``tests_run`` from your own ``review_test`` runs."""

    body: str = Field("", max_length=BODY_MAX_CHARS)


class SubmitInvestigation(tool_input(Investigation, "A")):  # type: ignore[misc]
    """The A fields of an investigation and its body; ``answers`` has exactly the seven keys of your role file."""

    body: str = Field("", max_length=BODY_MAX_CHARS)


class AuditRefusedError(ValueError):
    """A report's audit cannot start for a reason the postdoc must act on (:meth:`Checkers.audit`)."""


class Checkers:
    """Assignments, limits, tools and views of the checker sessions of one lab.

    Parameters
    ----------
    sub : Submission
        Settings (``checkers``, ``project``), notebook, journal and run records.
    trials : TrialTools
        For a skeptic's view of a candidate (released verdict and rounded score only).
    sessions : Sessions
        Creates the checkers' sessions and ends them; holds their resume records.
    clock : callable
        Seconds since the epoch; a fake in tests.
    """

    def __init__(
        self,
        sub: Submission,
        trials: TrialTools,
        sessions: Sessions,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.sub, self.trials, self.sessions, self.clock = sub, trials, sessions, clock
        self.ending: dict[
            str, Future[None]
        ] = {}  # checker -> the future of the stop that ends its session after its submission (memory only)
        self.ticked: dict[
            str, float
        ] = {}  # checker -> the time of its last clock tick (memory only: a restart adds nothing for the time it was down)
        self.pool = ThreadPoolExecutor(
            max_workers=2
        )  # ends a session that has submitted: not in the lab's lock (a stop takes seconds)

    def tools(self) -> list[Tool]:
        """Return the checkers' tools for :func:`autoresearch.lab_tools.make_handler` (from phase 2): the three submit tools, one role each, and ``submit_checker_trial`` for the skeptic and the reviewer."""
        return [
            Tool(
                "write_audit", frozenset({"skeptic"}), 2, WriteAudit, self.write_audit
            ),
            Tool(
                "submit_review",
                frozenset({"reviewer"}),
                2,
                SubmitReview,
                self.submit_review,
            ),
            Tool(
                "submit_investigation",
                frozenset({"investigator"}),
                2,
                SubmitInvestigation,
                self.submit_investigation,
            ),
            Tool(
                "submit_checker_trial",
                frozenset({"skeptic", "reviewer"}),
                2,
                SubmitCheckerTrial,
                self.submit_trial,
            ),
        ]

    def folder(self, agent_id: str) -> Path:
        """Return ``state/agents/<id>/``: the checker's ``assignment.json``, ``usage.json`` and ``budget_needed``."""
        return self.sub.state_dir / "agents" / agent_id

    # -------------------------------------------------------------------------- assignment

    def assign(
        self,
        role: str,
        *,
        target: str,
        kind: str,
        inputs: list[str],
        problem: str,
        detail: dict[str, Any] | None = None,
    ) -> str:
        """Make one checker (spec Sec. 5.5.1, item 1) and return its agent id; it waits in the queue until its role's slot is free.

        Called by the triggers of the other packages, under the lab's lock; the clone of the mirror takes a few seconds.

        Parameters
        ----------
        role : str
            ``skeptic``, ``reviewer`` or ``investigator``.
        target : str
            A skeptic's audit target (a report, finding or candidate id), a reviewer's ``<base>..<head>`` (two full commit ids), or
            an investigator's fault request id.
        kind : str
            What started it (``report``, ``finding``, ``candidate``, ``nomination``, ``pull_request``, ``fault``, ...).
        inputs : list of str
            Ids the checker reads (trials, reports, requests); a skeptic's ``rerun`` must be one of its trials.
        problem : str
            The problem whose ``budget.review`` pays for the checker's trials.
        detail : dict, optional
            ``author`` (the agent whose work is checked; it is told when the record is submitted), and per role: a skeptic's
            ``commit`` (its clone is at it); a reviewer's ``purpose``, ``requested_by``, ``recheck_of`` (the lab adds ``diff_lines``);
            an investigator's ``proposal`` and ``parameters``.

        Raises
        ------
        ValueError
            Below phase 2, an unknown role, a commit id that is not 40 hex digits, or a skeptic that exists for the target already.
        """
        sub, detail = self.sub, dict(detail or {})
        if sub.lab.lab.phase < 2 or role not in CHECKER_ROLES:
            raise ValueError(
                f"checkers are made from phase 2 for {CHECKER_ROLES}, not {role!r} at phase {sub.lab.lab.phase}"
            )
        agents = sub.state_dir / "agents"
        taken = [p.name for p in agents.glob("*")] if agents.exists() else []
        notebook = [
            p.relative_to(sub.notebook).as_posix()
            for cls in (Review, Investigation)
            for p in glob_records(sub.notebook, cls)
        ]
        commits = (
            target.split("..")
            if role == "reviewer"
            else [detail["commit"]]
            if detail.get("commit") is not None
            else []
        )
        if any(not HEX40.fullmatch(c) for c in commits) or (
            role == "reviewer" and len(commits) != 2
        ):
            raise ValueError(
                "a commit is 40 lower-case hex digits and a reviewer's target is <base>..<head>"
            )
        if role == "skeptic":
            agent_id, checkout = (
                f"skeptic-{target}",
                ("--detach", *commits) if commits else (),
            )
        elif role == "reviewer":
            head = commits[1]
            agent_id = f"reviewer-{next_state_id('RV', [*notebook, *taken])}"
            checkout, project = (
                ("-b", f"review/{agent_id.removeprefix('reviewer-')}", head),
                sub.root / "project",
            )
            numstat = (
                line.split("\t", 2)
                for line in lab_git(project, "diff", "--numstat", target).splitlines()
            )
            detail["diff_lines"] = sum(
                BINARY_LINES if added == "-" else int(added) + int(deleted)
                for added, deleted, _ in numstat
            )
        else:
            agent_id, checkout = (
                f"investigator-{next_state_id('IV', [*notebook, *taken])}",
                (),
            )
        if agent_id in taken and (agents / agent_id / "resume.json").exists():
            raise ValueError(f"{agent_id} exists: {target} has a checker already")
        path = self.folder(agent_id) / "assignment.json"
        write_state_json(path, Assignment(target=target, kind=kind, inputs=inputs, created_at=utc_now(), problem=problem, detail=detail), overwrite=True)  # fmt: skip
        try:
            self.sessions.create(agent_id, checkout)
        except BaseException:
            path.unlink(
                missing_ok=True
            )  # a failed creation leaves no assignment for the queue to wait on
            raise
        return agent_id

    def assignment(self, agent_id: str) -> Assignment | None:
        """Read ``assignment.json`` of a checker, or ``None`` if it has none."""
        try:
            return read_state_json(
                self.folder(agent_id) / "assignment.json", Assignment
            )
        except FileNotFoundError:
            return None

    def audit(self, target: Report | Finding | Candidate) -> str:
        """Start the skeptic's audit of a report, a key finding or a gap-flagged candidate and return its agent id (spec Sec. 5.5.2, item 1).

        The one call of the three triggers: a report (:meth:`start_audits`, for each audit owed: :func:`~autoresearch.flow_tools.unaudited`), a candidate (:meth:`start_audits`,
        for each released ``gap_flag``) and a key finding (:meth:`start_audits`, through :func:`~autoresearch.flow_tools.unaudited`). It collects what :meth:`assign`
        wants from the target's own record, so no trigger chooses a skeptic's inputs. The skeptic's clone is at the report's approach-branch
        head (read now: a start that is repeated after a failure gets the head of that time) or, only if git says the branch does not exist and the
        report names no trials, the problem's baseline commit (``detail["clone_from"]`` says so), the candidate's commit, or the newest commit of the finding's evidence trials.

        Raises
        ------
        ValueError
            As :meth:`assign` does (below phase 2, or a skeptic for this target exists already).
        AuditRefusedError
            For a report whose approach has no branch while the report names trials or the problem has no baseline commit.
        RuntimeError
            If git fails for another reason (the start is repeated at the next step).
        """
        sub, source = self.sub, {}
        if isinstance(target, Candidate):
            kind, trials, problem, commit = "candidate", target.trials, target.problem, target.commit  # fmt: skip
            author = sub.find(Approach, target.approach)[0].student
        elif isinstance(target, Report):
            kind, trials, problem, author = "report", [*target.trial_ids, *target.candidates], target.problem, target.originator  # fmt: skip
            branch = sub.find(Approach, target.approach)[0].branch
            ref = lab_git(sub.root / "project", "for-each-ref", "--format=%(objectname)", f"refs/heads/{branch}")  # any git error propagates: the next step tries again  # fmt: skip
            if ref:
                commit = ref
            elif trials or (commit := sub.find(Problem, target.problem)[0].baseline_commit) is None:  # no branch, and the report names trials the skeptic could not match to code, or the problem has no baseline  # fmt: skip
                raise AuditRefusedError(f"{target.id}: its audit cannot start: {branch} is not in the lab's repository and the report names {'trials' if trials else 'nothing, and the problem has no baseline commit'} to audit against. Return the report so the student fetches its branch.")  # fmt: skip
            else:  # a report from reading alone, on an approach that never fetched a branch
                source = {
                    "clone_from": "the problem's baseline commit: the approach has no branch"
                }
        else:
            kind, trials, problem, author = "finding", target.evidence_trial_ids, target.problems[0], target.originator  # fmt: skip
            commit = sub.runs[max(trials)].commit if trials else None
        return self.assign("skeptic", target=target.id, kind=kind, inputs=[target.id, *trials], problem=problem, detail={"author": author, "commit": commit, **source})  # fmt: skip

    def start_audits(self) -> None:
        """Start the audit of every report, every gap-flagged released candidate and every key finding (its quick check, package E) whose audit is owed (:func:`~autoresearch.flow_tools.unaudited`), once each.

        The triggers are records, not calls: ``FlowTools.submit_report`` writes a report with ``audit`` ``None`` and ``TrialTools.step`` writes
        ``gap_flag`` at the release time, so a crash or a failed clone between the record and the start loses nothing. A target is started when
        its skeptic has no session record (``resume.json``, written by ``Sessions.create`` once the clone is made), so an ``assignment.json``
        left by a crash inside the clone does not count as a start; ``assign`` writes it again. A failure is logged and tried again at the next
        step, once per target per step (the cost is one listing of the audits and of the candidates).
        """
        sub = self.sub
        for target in unaudited(sub.notebook, list_records(sub.notebook, Report), self.trials.released_candidates(), list_records(sub.notebook, Finding)):  # fmt: skip
            if not (self.folder(f"skeptic-{target.id}") / "resume.json").exists():
                try:
                    self.audit(target)
                except AuditRefusedError as refusal:  # the postdoc is told once, in the journal; the report stays owed, so only a return ends it
                    if not any(e["event"] == "audit.refused" and e["subject"] == target.id for e in read_jsonl(sub.events.path)):  # fmt: skip
                        emit(sub.events, "audit.refused", target.id, str(refusal), data={"agent": "postdoc"})  # fmt: skip
                except Exception:
                    logger.exception("%s: its audit could not start; the next step tries again", target.id)  # fmt: skip

    # ----------------------------------------------------------------------------- limits

    def limits(self, agent_id: str) -> tuple[int, float]:
        """Return ``(tool calls, minutes)`` this assignment may use: ``checkers.<role>``, the reviewer's calls scaled by its diff.

        With L the added plus deleted lines of the range (``Assignment.detail["diff_lines"]``): calls = base x min(4, max(1, L / 500)),
        rounded up (spec Sec. 5.5.1, item 3; provisional formula).
        """
        role = role_of(agent_id)
        config = getattr(self.sub.lab.checkers, role)
        calls = config.max_tool_calls
        if role == "reviewer":
            lines = self.assignment(agent_id).detail.get("diff_lines", 0)
            calls = -(
                -calls
                * min(SCALE_MAX * SCALE_LINES, max(SCALE_LINES, lines))
                // SCALE_LINES
            )  # integer arithmetic: 100 * 1.1 in floats rounds up to 111
        return calls, config.max_minutes

    def usage(self, agent_id: str) -> dict[str, Any]:
        """Return ``{calls, seconds, told}`` from ``usage.json`` (zeros when it does not exist): the calls made, the minutes clock in seconds, and whether the 80% note was said."""
        try:
            return json.loads((self.folder(agent_id) / "usage.json").read_text())
        except FileNotFoundError:
            return {"calls": 0, "seconds": 0.0, "told": False}

    def save(self, agent_id: str, usage: dict[str, Any]) -> None:
        """Write ``usage.json`` durably."""
        write_durable(self.folder(agent_id) / "usage.json", json.dumps(usage))

    def flying(self, agent_id: str) -> bool:
        """Say whether one of the checker's own trials (``skeptic_rerun``, ``review_test``) is in flight (:data:`~autoresearch.submission.IN_FLIGHT`), or an investigator's what-if scoring has not been released yet (no ``done`` file in its folder)."""
        sub = self.sub
        return any(
            r.student == agent_id and sub.state(t) in IN_FLIGHT
            for t, r in sub.runs.items()
        ) or any(
            job.study == agent_id
            and not (sub.state_dir / "what_if" / job.id / "done").exists()
            for job in sub.what_if_jobs("WI")
        )

    def named(self, agent_id: str, add: Iterable[str] = ()) -> set[str]:
        """Return the candidate ids the investigator's ``what_if`` calls have named, after adding ``add`` (``state/agents/<id>/named_candidates.json``).

        Only ids of existing candidates are given. The count is the investigation's ``owner_only_candidates`` (spec Sec. 5.5.7, item 4).
        """
        path = self.folder(agent_id) / "named_candidates.json"
        found = set(json.loads(path.read_text())) if path.exists() else set()
        if not found >= set(add):
            found |= set(add)
            write_durable(path, json.dumps(sorted(found)))
        return found

    def count_call(self, agent: Agent) -> str:
        """Count one tool call of a checker (the ``PostToolUse`` hook, under the lab's lock) and return the note to say after it, or ``""``.

        The note is said once, at 80% of either limit, with what is left; from the limit on it is said at every call (the lab ends the session
        within a cycle, :meth:`over_limit`). Only a checker with an assignment at phase 2 is counted.
        """
        if (
            self.sub.lab.lab.phase < 2
            or agent.role not in CHECKER_ROLES
            or self.assignment(agent.lab_id) is None
        ):
            return ""
        usage = self.usage(agent.lab_id)
        usage["calls"] += 1
        calls, minutes = self.limits(agent.lab_id)
        left_calls, left_minutes = (
            calls - usage["calls"],
            minutes - usage["seconds"] / 60,
        )
        note = ""
        if left_calls <= 0 or left_minutes <= 0:
            note = "[lab] You have reached a limit of your assignment. Stop now: submit what you have if you can, or say where you are."
        elif not usage["told"] and (
            usage["calls"] * 100 >= NOTE_PERCENT * calls
            or usage["seconds"] * 100 >= NOTE_PERCENT * minutes * 60
        ):
            usage["told"] = True
            note = f"[lab] About {max(left_calls, 0)} tool calls and {max(left_minutes, 0):.0f} minutes are left for your assignment: plan to submit."
        self.save(agent.lab_id, usage)
        return note

    def over_limit(self, agent_id: str) -> str | None:
        """Return why a checker must stop, or ``None``: ``budget_review`` if one of its trials was refused for the review budget, else ``limit_reached``.

        A checker whose record is written is never over a limit: the record is final (spec Sec. 5.5.1, item 4). Read by :class:`~autoresearch.control.Control` in its own thread, without the lab's lock; the files it reads are replaced whole.
        """
        if self.assignment(agent_id) is None or self.written(agent_id) is not None:
            return None
        calls, minutes = self.limits(agent_id)
        usage = self.usage(agent_id)
        if usage["calls"] < calls and usage["seconds"] < minutes * 60:
            return None
        return (
            "budget_review"
            if (self.folder(agent_id) / BUDGET_NEEDED).exists()
            else "limit_reached"
        )

    def step(self) -> None:
        """One pass, every few seconds, under the lab's lock: the audits owed, the minutes clock, the lab's record at a limit, and the end of a budget wait.

        0. **Audits** (:meth:`start_audits`).
        1. **Clock.** A checker whose record says ``running`` and that has none of its own trials in flight is charged the time since its last
           tick (at most :data:`MAX_TICK_S`); a paused or stopped one, or one waiting for its trial, is not (item 3).
        2. **Limit record.** A checker stopped as ``limit_reached`` whose wind-down has ended and that wrote no record gets the lab's record
           (:meth:`write_limit_record`); one that submitted during its grace time is left alone.
        3. **Budget wait.** A checker stopped as ``budget_review`` whose marker says how much it needed is resumed (the marker and its usage are
           removed; the queue starts it) once a ``pool_extension`` with ``review_node_hours_milli`` was decided after the marker was written (the
           marker's ``after``: the length of the decision log then) and ``budget.review`` of its problem has that much room. Only such an
           approval ends the wait: room that the checker's own runs free (a cancelled trial) does not.
        4. **Written record.** A checker whose record is written but whose session still runs (its stop failed, or ``serve`` restarted) is
           ended again by :meth:`finish`, unless a stop is pending. A checker stopped as ``budget_review`` that wrote its record in its grace time is made final (``submitted``,
           the marker removed) and never resumed (item 4); :meth:`finish` does the same when it finds the session stopped.
        """
        sub, now = self.sub, self.clock()
        if sub.lab.lab.phase < 2:
            return
        self.start_audits()
        for agent_id, record in self.sessions.load()[0].items():
            if (
                role_of(agent_id) not in CHECKER_ROLES
                or (assignment := self.assignment(agent_id)) is None
            ):
                continue
            last, self.ticked[agent_id] = self.ticked.get(agent_id), now
            try:  # one checker's damaged record must not stop the others' clocks
                if record.state == "running":
                    if (
                        self.written(agent_id) is not None
                    ):  # submitted, but the session is still up (its stop failed, or serve restarted): end it
                        if (
                            pending := self.ending.get(agent_id)
                        ) is None or pending.done():
                            self.finish(self.sessions.proxy_agent(agent_id))
                    elif last is not None and not self.flying(agent_id):
                        usage = self.usage(agent_id)
                        self.save(
                            agent_id,
                            {
                                **usage,
                                "seconds": usage["seconds"]
                                + min(now - last, MAX_TICK_S),
                            },
                        )
                elif (
                    record.state == "stopped"
                    and not self.sessions.wind_down_file(agent_id).exists()
                ):  # its grace time is over
                    marker = self.folder(agent_id) / BUDGET_NEEDED
                    if record.stop_reason == "limit_reached":
                        if self.written(agent_id) is None:
                            self.write_limit_record(agent_id, assignment)
                    elif record.stop_reason == "budget_review":
                        if (
                            self.written(agent_id) is not None
                        ):  # submitted in its grace time: final
                            self.sessions.mark_submitted(agent_id)
                            marker.unlink(missing_ok=True)
                        elif marker.exists():
                            need = json.loads(marker.read_text())
                            problem, _ = sub.find(Problem, assignment.problem)
                            extended = any(
                                d.kind == "pool_extension"
                                and d.target == problem.id
                                and PoolExtension.model_validate(
                                    d.value
                                ).review_node_hours_milli
                                > 0
                                for d in read_decisions(sub.decisions.path)[
                                    need["after"] :
                                ]
                            )
                            room = (
                                sub.review_budget(problem)
                                - sub.spent(kinds=REVIEW_KINDS, problem=problem.id)[0]
                            )
                            if extended and room >= need["need_milli"]:
                                (self.folder(agent_id) / "usage.json").unlink(
                                    missing_ok=True
                                )
                                marker.unlink()
            except Exception:
                logger.exception("checker %s: its step failed", agent_id)

    # ------------------------------------------------------------------------------ records

    def written(self, agent_id: str) -> Record | None:
        """Return the record this checker's assignment produced (by the checker or by the lab at a limit), or ``None``."""
        notebook, role = self.sub.notebook, role_of(agent_id)
        if role == "skeptic":
            return next(
                (a for a in list_records(notebook, Audit) if a.skeptic == agent_id),
                None,
            )
        cls = Review if role == "reviewer" else Investigation
        try:
            return find_record(notebook, cls, agent_id.split("-", 1)[1])[0]
        except FileNotFoundError:
            return None

    def open_assignment(self, agent: Agent) -> Assignment:
        """Return the caller's assignment, or refuse: ``not_found`` without one, ``invalid`` once its record exists (spec Sec. 5.5.1, item 4)."""
        if (assignment := self.assignment(agent.lab_id)) is None:
            raise Refusal("not_found", "you have no assignment")
        if self.written(agent.lab_id) is not None:
            raise Refusal("invalid", f"{agent.lab_id} has submitted its record already")
        return assignment

    def store(self, record: Record, body: str, assignment: Assignment) -> None:
        """Write a checker's record and tell who it concerns: ``<kind>.submitted``, journal only, to the author of the checked work (and a review's requester), or the postdoc for an investigation.

        A failed audit of a candidate that a report names, which the postdoc accepted already (or the professor approved), emits
        ``report.accepted_by_postdoc`` again with ``audit_failed``, so the professor is pinged as for a report accepted after a failed audit.
        """
        if (
            record.KIND == "audit"
        ):  # while the claim it checks is held, the notebook gets the verdict and the ids only (round 2, R1)
            record, body = hold_audit(self.sub, record, body)
        write_record(self.sub.notebook, record, body)
        if (
            record.KIND == "audit" and record.verdict == "fail"
        ):  # a failed audit of a candidate of a report the postdoc accepted already: tell the professor as ``record_verdict`` would (owner, Q-TRUST-1 (c))
            marks = read_decisions(self.sub.decisions.path)
            for r in (r for r in list_records(self.sub.notebook, Report) if record.target in r.candidates and getattr(current_mark(marks, r.id), "value", None) in ("accepted_by_postdoc", "approved_by_professor")):  # fmt: skip
                emit(self.sub.events, "report.accepted_by_postdoc", r.id, f"the audit {record.id} of {record.target}, a candidate of {r.id}, failed after the postdoc accepted {r.id}", data={"stage": r.stage, "problem": r.problem, "audit_failed": True})  # fmt: skip
        detail = assignment.detail
        who = (
            ["postdoc"]
            if record.KIND == "investigation"
            else [
                detail.get("author"),
                *([detail.get("requested_by")] if record.KIND == "review" else []),
            ]
        )
        for agent in dict.fromkeys(w for w in who if w and w != "lab_manager"):
            emit(self.sub.events, f"{record.KIND}.submitted", record.id, f"{record.KIND} {record.id} of {assignment.target} was submitted ({record.verdict})", data={"agent": agent, "target": assignment.target})  # fmt: skip

    def finish(self, agent: Agent) -> Future[None]:
        """End a checker's session after its record is submitted (``stopped`` as ``submitted``, final) and remove its proxy socket (spec Sec. 5.5.1, item 4); runs in a worker thread, so the lab's lock is free."""

        def end() -> None:
            try:
                self.sessions.stop(agent.lab_id, reason="submitted")
            except ValueError:  # already stopped (a limit got there first): the record is what counts, and it is final
                self.sessions.mark_submitted(agent.lab_id)
            except Exception:  # a future keeps its error silent: say it
                logger.exception(
                    "%s: ending its session after the submission failed", agent.lab_id
                )
            (self.folder(agent.lab_id) / BUDGET_NEEDED).unlink(missing_ok=True)
            (self.sessions.sockets / "agents" / agent.lab_id / "proxy.sock").unlink(
                missing_ok=True
            )

        self.ending[agent.lab_id] = self.pool.submit(end)
        return self.ending[agent.lab_id]

    def make[R: Audit | Review | Investigation](
        self, cls: type[R], agent_id: str, **fields: object
    ) -> R:
        """Build a checker's record with its id (an audit's counts up; a review's and an investigation's are the checker's own number) and the time; refuse with ``invalid`` on a bad value."""
        number = (
            next_id(self.sub.notebook, cls)
            if cls is Audit
            else agent_id.split("-", 1)[1]
        )
        if cls is Investigation:
            fields.setdefault("owner_only_candidates", len(self.named(agent_id)))
        return FlowTools.make(cls, id=number, created_at=utc_now(), **fields)

    def write_audit(self, agent: Agent, a: WriteAudit) -> dict[str, Any]:
        """Store the skeptic's audit (spec Sec. 5.5.2); ``rerun_trial`` must be its own ``skeptic_rerun``. Ends the session."""
        assignment = self.open_assignment(agent)
        if a.rerun_trial and not any(
            t == a.rerun_trial
            and r.student == agent.lab_id
            and r.kind == "skeptic_rerun"
            for t, r in self.sub.runs.items()
        ):
            raise Refusal("invalid", f"{a.rerun_trial} is not a rerun of yours")
        fields = {n: getattr(a, n) for n in WriteAudit.model_fields if n != "body"}
        if HELD in json.dumps(
            [fields, a.body], default=str
        ):  # the lab's own placeholder is never agent text (T1)
            raise Refusal(
                "invalid", "the lab's placeholder for held text is not yours to write"
            )
        record = self.make(
            Audit,
            agent.lab_id,
            originator=agent.lab_id,
            target=assignment.target,
            skeptic=agent.lab_id,
            **fields,
        )
        self.store(record, show(a.body, "notebook", heading="Audit"), assignment)
        self.finish(agent)
        return {"audit": record.id}

    def own_test_runs(self, agent_id: str) -> tuple[dict[str, int], str | None]:
        """Return ``(tests_run, why a pass is refused)`` from the checker's own ``review_test`` runs (spec Sec. 5.5.3, item 4).

        A run is judged by its state, not by whether an exit code exists: *in flight* (:data:`~autoresearch.submission.IN_FLIGHT`); a
        lab fault (:data:`~autoresearch.submission.LAB_FAULTS`: the lab retries it); *failed* (state ``failed`` or ``invalid``, or a nonzero
        exit code, so a timeout or an out-of-memory kill counts); *passed* (exit code ``0``); or none of these (cancelled), which is neither.
        ``tests_run`` counts passed and failed runs. A pass is allowed (the reason is ``None``) when no run is in flight and every seed of the
        newest batch has passed. A retry stands for the run it retries (``root = retry_of or trial``), the newest batch is the batch of the
        highest root trial id, so a late retry of an old batch does not make that batch the newest, and a lab fault that has no retry yet
        has not passed.
        """
        sub = self.sub
        own = {t: r for t, r in sub.runs.items() if r.student == agent_id and r.kind == "review_test"}  # fmt: skip

        def outcome(t: str) -> str:
            x, state = sub.results.get(t), sub.state(t)
            if state in IN_FLIGHT:
                return "open"
            if sub.last[t].get("failure") in LAB_FAULTS:
                return "fault"
            if state in ("failed", "invalid") or (x and x.finished_at and x.exit_code):
                return "failed"
            return "passed" if x and x.finished_at and x.exit_code == 0 else "fault"

        outcomes = {t: outcome(t) for t in own}
        retry = {r.retry_of: t for t, r in own.items() if r.retry_of}
        roots = [t for t, r in own.items() if not r.retry_of]
        newest = [t for t in roots if own[t].batch == own[max(roots)].batch] if roots else []  # fmt: skip
        bad = [t for t in (retry.get(t, t) for t in newest) if outcomes[t] != "passed"]
        flying = next((t for t, o in outcomes.items() if o == "open"), None)
        why = (
            f"your review_test run {flying} has not ended"
            if flying
            else f"a run of your newest batch of review_test runs has not passed ({', '.join(bad)})"
            if bad
            else None
        )
        return {
            k: sum(o == k for o in outcomes.values()) for k in ("passed", "failed")
        }, why

    def submit_trial(self, agent: Agent, a: SubmitCheckerTrial) -> dict[str, Any]:
        """Run ``submit_checker_trial``: refuse a checker without an assignment (``not_found``) or with its record written (``invalid``), else :meth:`Submission.submit_checker_trial`."""
        return self.sub.submit_checker_trial(agent, a, self.open_assignment(agent))

    def submit_review(self, agent: Agent, a: SubmitReview) -> dict[str, Any]:
        """Store the reviewer's review (spec Sec. 5.5.3): it needs a finished ``review_test`` of its own, and a ``pass`` needs none in flight and the newest batch to have passed (:meth:`own_test_runs`). Ends the session."""
        assignment = self.open_assignment(agent)
        tests, why = self.own_test_runs(agent.lab_id)
        if not any(tests.values()):
            raise Refusal(
                "invalid",
                "a review needs one finished review_test run of yours: run the tests with submit_checker_trial first",
            )
        if a.verdict == "pass" and why:
            raise Refusal("invalid", f"the review cannot pass: {why}")
        detail = assignment.detail
        fields = {n: getattr(a, n) for n in SubmitReview.model_fields if n != "body"}
        record = self.make(
            Review, agent.lab_id, originator=agent.lab_id, tests_run=tests, commit_range=assignment.target,
            purpose=detail["purpose"], requested_by=detail["requested_by"], reviewer=agent.lab_id, recheck_of=detail.get("recheck_of"), **fields,
        )  # fmt: skip
        self.store(record, show(a.body, "notebook", heading="Review"), assignment)
        self.finish(agent)
        return {"review": record.id}

    def submit_investigation(
        self, agent: Agent, a: SubmitInvestigation
    ) -> dict[str, Any]:
        """Store the investigator's report (spec Sec. 5.5.7): ``answers`` has the seven keys and the verdict is not ``not_finished`` (the lab's own). Ends the session."""
        assignment = self.open_assignment(agent)
        if a.verdict == "not_finished":
            raise Refusal(
                "invalid",
                "not_finished is written by the lab at a limit; give adopt, adopt_narrower or reject",
            )
        if set(a.answers) != set(ANSWER_KEYS):
            raise Refusal(
                "invalid", f"answers has exactly the keys {', '.join(ANSWER_KEYS)}"
            )
        fields = {
            n: getattr(a, n) for n in SubmitInvestigation.model_fields if n != "body"
        }
        record = self.make(Investigation, agent.lab_id, originator=agent.lab_id, proposal=assignment.detail["proposal"], fault=assignment.target, **fields)  # fmt: skip
        self.store(
            record, show(a.body, "notebook", heading="Investigation"), assignment
        )
        self.finish(agent)
        return {"investigation": record.id}

    def write_limit_record(self, agent_id: str, assignment: Assignment) -> None:
        """Write the record of a checker that reached a limit, originator ``lab_manager`` (spec Sec. 5.5.1, item 3), and tell who it concerns.

        An audit says ``concerns`` and "not finished: <limit> reached" in ``method_vs_code``; a review fails with one finding "not finished";
        an investigation is ``not_finished`` with ``not_checked`` "the study did not finish".
        """
        calls, minutes = self.limits(agent_id)
        limit = (
            f"tool-call limit of {calls} reached"
            if self.usage(agent_id)["calls"] >= calls
            else f"time limit of {minutes:g} minutes reached"
        )
        role, detail = role_of(agent_id), assignment.detail
        if role == "skeptic":
            rerun = next(
                (
                    t
                    for t, r in self.sub.runs.items()
                    if r.student == agent_id and r.kind == "skeptic_rerun"
                ),
                None,
            )
            record = self.make(Audit, agent_id, originator="lab_manager", target=assignment.target, skeptic=agent_id, verdict="concerns", rerun_trial=rerun, method_vs_code=f"{NOT_FINISHED}: {limit}", config_check=NOT_FINISHED)  # fmt: skip
        elif role == "reviewer":
            finding = ReviewFinding(
                severity="blocker",
                location=assignment.target,
                description=f"{NOT_FINISHED}: {limit}",
                test="",
            )
            record = self.make(
                Review, agent_id, originator="lab_manager", verdict="fail", findings=[finding], tests_run=self.own_test_runs(agent_id)[0],
                commit_range=assignment.target, purpose=detail["purpose"], requested_by=detail["requested_by"], reviewer=agent_id, recheck_of=detail.get("recheck_of"),
            )  # fmt: skip
        else:
            record = self.make(Investigation, agent_id, originator="lab_manager", answers={}, verdict="not_finished", not_checked="the study did not finish", proposal=detail["proposal"], fault=assignment.target)  # fmt: skip
        self.store(
            record,
            f"## {record.KIND.capitalize()}\n\nThe lab wrote this record: the checker reached its {limit}.\n",
            assignment,
        )

    # ---------------------------------------------------------------------- hooks and views

    def holds(self, agent_id: str) -> bool:
        """Say whether the ``Stop`` hook lets a checker stop (spec Sec. 5.4, rule table): its record is written, one of its own trials is in flight, or it has no assignment. A usage pause is the caller's (``queue_held``)."""
        return (
            self.assignment(agent_id) is None
            or self.written(agent_id) is not None
            or self.flying(agent_id)
        )

    def where(self, ident: str) -> str | None:
        """Return the notebook path of the record with this lab-written id, or ``None`` (a trial, or no such record)."""
        cls = INPUT_KINDS.get(ident.rsplit("-", 1)[0])
        paths = glob_records(self.sub.notebook, cls, ident) if cls else []
        return paths[0].relative_to(self.sub.notebook).as_posix() if paths else None

    def assignment_view(self, agent: Agent) -> dict[str, Any] | None:
        """Return the ``assignment`` of the caller's ``lab_state`` (spec Sec. 5.5.1, item 8), or ``None``.

        The target and its inputs (ids and notebook paths), what may still run (the rerun left, ``budget.review`` left), and the tool calls and
        minutes left. A skeptic whose target is a candidate sees only its released verdict and rounded score (R-VIEW). A reviewer also gets the range,
        the purpose, the existing tests at the head (``project.test_paths``), the ``citation.flagged`` events of commits in the range and, for a recheck, the
        earlier review; an investigator the fault request, the proposal and its parameters and the discussion's thread id. Agent text passes R-SHOW.
        """
        me, sub = agent.lab_id, self.sub
        if (a := self.assignment(me)) is None:
            return None
        calls, minutes = self.limits(me)
        usage, problem = self.usage(me), sub.find(Problem, a.problem)[0]
        left = max(
            sub.review_budget(problem)
            - sub.spent(kinds=REVIEW_KINDS, problem=problem.id)[0],
            0,
        )
        runs = [t for t, r in sub.runs.items() if r.student == me]
        out: dict[str, Any] = {
            "id": me, "role": agent.role, "target": a.target, "kind": a.kind, "problem": a.problem,
            "inputs": [{"id": i, "path": self.where(i)} for i in a.inputs],
            "may_still_run": {"review_node_hours_left": left / 1000, "own_trials": runs},
            "tool_calls_left": max(calls - usage["calls"], 0), "minutes_left": round(max(minutes - usage["seconds"] / 60, 0), 1),
        }  # fmt: skip
        detail = a.detail
        if agent.role == "skeptic":
            out |= {
                k: detail[k] for k in ("clone_from",) if k in detail
            }  # a report of an approach with no branch: where the clone is
            out["may_still_run"]["rerun_left"] = not any(
                sub.runs[t].kind == "skeptic_rerun" for t in runs
            )
            if a.target.startswith(
                "F-"
            ):  # the quick check: the one view of a held claim (spec Sec. 5.5.8), written by the author and shown as such
                f = find_record(sub.notebook, Finding, a.target)[0]
                out["finding"] = finding_view(sub, f)
            if a.target.startswith("C-P-"):
                row = next(
                    (
                        r
                        for r in self.trials.ranked(a.problem)
                        if r["candidate"] == a.target
                    ),
                    None,
                )
                out["candidate"] = row and {
                    "status": row["status"],
                    "full_rounded": row["full_rounded"],
                }
        elif agent.role == "reviewer":
            project, head = sub.root / "project", a.target.split("..")[1]
            commits = set(lab_git(project, "rev-list", a.target).split())
            tests = lab_git(project, "ls-tree", "-r", "--name-only", head).splitlines()
            out["review"] = {
                "range": a.target, "purpose": show(detail["purpose"], "text"), "requested_by": detail["requested_by"],
                "existing_tests": [p for p in tests if any(fnmatch.fnmatch(p, g) for g in sub.lab.project.test_paths)],
                "citations_flagged": [{"commit": e["data"]["commit"], "keys": [show(str(k), "text") for k in e["data"].get("keys", [])]} for e in read_jsonl(sub.events.path) if e["event"] == "citation.flagged" and e["data"].get("commit") in commits],
                "test_runs": self.own_test_runs(me)[0],
            }  # fmt: skip
            if detail.get("recheck_of"):
                earlier = find_record(sub.notebook, Review, detail["recheck_of"])[0]
                out["review"]["recheck_of"] = {"review": earlier.id, "path": self.where(earlier.id), "verdict": earlier.verdict, "findings": [{k: show(v, "text") for k, v in f.model_dump().items()} for f in earlier.findings]}  # fmt: skip
        else:
            request = find_record(sub.notebook, Request, a.target)[0]
            out["study"] = {
                "fault_request": {"request": request.id, "path": self.where(request.id), "fields": show(json.dumps(request.fields, sort_keys=True, ensure_ascii=False), "text")},
                "proposal": show(detail["proposal"], "text"), "reasons": show(detail.get("reasons", ""), "text"), "parameters": show(json.dumps(detail.get("parameters"), sort_keys=True, ensure_ascii=False), "text"),
                "thread_id": request.thread_id,
            }  # fmt: skip
        return out
