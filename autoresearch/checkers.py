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
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from typing import Any, NamedTuple

from pydantic import Field

from autoresearch.durable import read_jsonl
from autoresearch.flow_tools import BODY_MAX_CHARS, FlowTools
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
    Finding,
    Investigation,
    PoolExtension,
    Problem,
    Record,
    Report,
    Request,
    Review,
    ReviewFinding,
    Strict,
    find_record,
    glob_records,
    ident,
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


class RequestReview(Strict):
    """Arguments of ``request_review`` (spec Sec. 5.2): the range is two full commit ids."""

    commit_range: str = Field(pattern=r"^[0-9a-f]{40}\.\.[0-9a-f]{40}$", description="base..head, both full 40-digit commit ids; base is the problem's baseline commit or the head of a passed review of the problem.")  # fmt: skip
    purpose: str = Field(min_length=1, max_length=2000, description="What the change is for, which the reviewer reads.")  # fmt: skip
    recheck_of: ident("RV") | None = Field(None, description="The failed review this one rechecks: base must be its head. One recheck per failed review.")  # fmt: skip


class Coverage(NamedTuple):
    """What the reviews of one approach's problem say about its commits (:meth:`Checkers.coverage`, spec Sec. 5.5.3, item 2)."""

    covered: dict[
        str, str | None
    ]  # commit -> the first passed review (of any approach of the problem) that covers it (None: the problem's baseline commit)
    failed: dict[
        str, str
    ]  # commit -> the failed review (of any approach of the problem) whose failed range holds it
    failed_trees: dict[
        str, str
    ]  # tree -> the failed review whose failed range holds a commit with that tree
    pending: dict[
        str, str
    ]  # commit -> a review of this approach not yet submitted that can cover it (its head, and commits with its tree)
    heads: dict[
        str, str
    ]  # head commit -> the passed review (of any approach of the problem), for the heads that are still covered
    overlap: dict[
        str, list[str]
    ]  # failed review of the problem -> the passed reviews written before it whose range shares a commit with its range
    rechecks: dict[
        str, tuple[str, str | None]
    ]  # failed review of this approach -> (its recheck, that recheck's verdict; None while it is pending)
    unresolved: dict[
        str, tuple[str, str, bool]
    ]  # failed review of the problem that this approach has not rechecked successfully -> (its approach, its failed head, whether nothing can cover a commit above that head)
    chain: dict[
        str, set[str]
    ]  # review of the problem -> the failed reviews that it (if it passed) and the passes and rechecks it builds on have rechecked


@lru_cache(maxsize=256)
def rev_range(repo: Path, target: str) -> dict[str, str]:
    """Return ``{commit: tree}`` for the commits of ``git rev-list base..head`` in the lab's clone.

    Only ranges are kept (a range never changes: commits are content-addressed), and at most 256 of them.
    """
    lines = lab_git(repo, "log", "--format=%H %T", target)
    return dict(line.split() for line in lines.splitlines())


class Checkers:
    """Assignments, limits, tools and views of the checker sessions of one lab, and the code-review rules built on them (spec Sec. 5.5.3).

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
        sub.checkers = self  # the tools that start a review at a trigger (nomination, report, pull request) reach it through the submission
        self.order: dict[str, int] | None = (
            None  # review id -> journal position of its first review.submitted event (read at first use, then kept up to date by store)
        )
        self.ticked: dict[
            str, float
        ] = {}  # checker -> the time of its last clock tick (memory only: a restart adds nothing for the time it was down)
        self.pool = ThreadPoolExecutor(
            max_workers=2
        )  # ends a session that has submitted: not in the lab's lock (a stop takes seconds)

    def tools(self) -> list[Tool]:
        """Return the checkers' tools for :func:`autoresearch.lab_tools.make_handler` (from phase 2): the three submit tools, one role each, ``submit_checker_trial`` for the skeptic and the reviewer, and ``request_review`` for the author of the code."""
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
                self.prepare_trial,
                lambda made: made and made.unlink(missing_ok=True),
            ),
            Tool(
                "request_review",
                frozenset({"student", "postdoc"}),
                2,
                RequestReview,
                self.request_review,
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
            ``commit`` (its clone is at it); a reviewer's ``purpose``, ``requested_by``, ``recheck_of`` (a list of review ids; the lab adds ``diff_lines`` and ``requested_at``);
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
            detail["requested_at"] = (
                sub.events.seq
            )  # the journal position: coverage counts only what passed before it
            detail["recheck_of"] = (
                detail.get("recheck_of") or []
            )  # the failed reviews it rechecks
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

    # ------------------------------------------------------------------------- code review

    def git_ok(self, *args: str) -> bool:
        """Run a yes-or-no git command in the lab's clone: ``True`` on exit code 0, ``False`` on 1, and anything else (a missing object, a broken repository) raises ``RuntimeError``, so a caller fails closed."""
        try:
            lab_git(self.sub.root / "project", *args)
        except RuntimeError as error:
            if getattr(error, "returncode", None) == 1:
                return False
            raise
        return True

    def ancestor(self, older: str, newer: str) -> bool:
        """Say whether commit ``older`` is an ancestor of (or is) ``newer`` (``git merge-base --is-ancestor``); both commits must exist (:meth:`has`)."""
        return self.git_ok("merge-base", "--is-ancestor", older, newer)

    def has(self, commit: str) -> bool:
        """Say whether the lab's clone holds ``commit``."""
        return self.git_ok("rev-parse", "--verify", "--quiet", f"{commit}^{{commit}}")

    def tip(self, approach: Approach) -> str | None:
        """Return the commit of the approach's branch as published on the mirror, or ``None`` if no trial has published it yet."""
        try:
            return lab_git(self.sub.root / "mirror.git", "rev-parse", "--verify", "--quiet", f"refs/heads/{approach.branch}^{{commit}}")  # fmt: skip
        except RuntimeError:
            return None

    def coverage(self, approach: Approach) -> Coverage:
        """Return which commits the reviews of an approach's problem cover, fail or still hold (spec Sec. 5.5.3, item 2; C-31).

        Reviews are those of every approach of the problem (their assignments name the approach, ``detail["approach"]``), taken in the order they
        were written (the journal position of their ``review.submitted`` event, read once and kept in ``order``; never ``created_at``, which has
        one-second resolution; a review with no such event, after a crash, sorts as the earliest if it failed and covers nothing if it passed).
        A passed review covers the commit it passed, its head, and any commit of its range with the same tree (the reviewer saw that state as
        a whole; no other commit of the range was seen as one, so none counts: Q-TRUST-7). A failed review's *failed range* is the commits of
        its range that no earlier pass covered when it was requested (``detail["requested_at"]``, a journal position; a commit judged with a
        covered head that lies in the range is not failed either), so a failed review never takes away coverage of change judged before it
        was requested, except a commit that it itself failed. A commit of the failed range, or a commit with the tree of one (unless that
        tree is the tree of a commit covered at the request: reverting to approved content is harmless), fails under every approach of the
        problem (D-135). A commit ``c`` is covered if and only if (1) some sound pass has c in its cover (its head, or a commit of its range with the head's tree); and (2) no failed commit or failed tree (outside the C3 exception) is c or an ancestor of c above the baseline commit, unless that failure is settled in the chain of that pass (the pass rechecks it, or a pass or recheck it builds on does); where (3) a pass is valid if it is sound and its own head passes test (2), and a commit judged before a failed review was requested was judged by a valid pass; a pass is sound if its base is the baseline commit, a covered head, or the failed head of a failure that it rechecks and that is itself sound (the fixed point over bases and rechecks, found again from "every commit covered" until nothing changes). The failure wins when two reviews disagree on a change (C2). A
        review the lab wrote at a checker's limit (originator ``lab_manager``, one finding "not finished") has no failed range and uses no
        recheck. ``covered`` (passed and in no failed range; the problem's baseline commit is covered as the owner's own code), ``failed``,
        ``failed_trees``, ``heads`` and ``overlap`` are the problem's, so a review never judges again what any approach has covered (C1);
        ``overlap`` names, for each failed review, the passed reviews written before it whose range shares a commit with its range (its fault
        may lie in code they passed). ``rechecks`` (the review of *this* approach that rechecks each failed one) and ``unresolved`` (the
        failed reviews this approach has not rechecked successfully) are this approach's, and ``pending`` holds the heads of its reviews not
        yet written, and the commits with the head's tree: only what such a review can cover.
        """
        sub, repo = self.sub, self.sub.root / "project"
        baseline = sub.find(Problem, approach.problem)[0].baseline_commit
        agents = sub.state_dir / "agents"
        assigned = {p.parent.name.removeprefix("reviewer-"): self.assignment(p.parent.name) for p in sorted(agents.glob("reviewer-*/assignment.json"))}  # fmt: skip
        siblings = {x.id for x in list_records(sub.notebook, Approach) if x.problem == approach.problem}  # fmt: skip
        if (
            self.order is None
        ):  # the journal is the one source of the order (a restart reads it again)
            self.order = {}
            for e in read_jsonl(sub.events.path):
                if e["event"] == "review.submitted":
                    self.order.setdefault(e["subject"], e["seq"])
        order = self.order
        rows = sorted(((r, a) for r in list_records(sub.notebook, Review) if (a := assigned.get(r.id)) and a.detail.get("approach") in siblings), key=lambda ra: (order.get(ra[0].id, -1), ra[0].id))  # fmt: skip
        by = {r.id: r for r, _ in rows}
        x_of = {r.id: a.detail["approach"] for r, a in rows}
        asked = {r.id: a.detail.get("requested_at", -1) if r.id in order else -1 for r, a in rows}  # fail closed: no request or no journal position of the review, nothing was covered at the request  # fmt: skip
        span = {rid: rev_range(repo, r.commit_range) for rid, r in by.items()}
        head = {rid: r.commit_range.split("..")[1] for rid, r in by.items()}
        cover = {rid: {c for c, tree in span[rid].items() if tree == span[rid].get(head[rid])} for rid in by}  # fmt: skip
        passes = [rid for rid, r in by.items() if r.verdict == "pass" and rid in order and head[rid] in span[rid]]  # fmt: skip  # a pass with no position, or of an empty range, covers nothing
        fails = [rid for rid, r in by.items() if r.verdict != "pass" and not (r.originator == "lab_manager" and r.findings and r.findings[0].description.startswith(NOT_FINISHED))]  # fmt: skip
        bases = {rid: (by[rid].commit_range.split("..")[0], [f for f in by[rid].recheck_of if f in fails and order.get(f, -1) < order.get(rid, -1)]) for rid in (*passes, *fails)}  # fmt: skip  # a review rechecks only failures written before it

        # The rule (D-135, seventh addendum). A commit c is covered iff some sound pass p has c in ``cover[p]`` (its head, or a commit of its
        # range with the head's tree) and no failed commit or failed tree is c, or an ancestor of c above the baseline commit, unless that
        # failure is settled in p's chain. "Sound": the base of p is the baseline commit, a covered head, or the failed head of a failure
        # that p rechecks (itself sound). "Settled in p's chain": p rechecks it, or a pass or recheck that p builds on does. The failed
        # "Valid": sound, and its own head passes the test; only valid passes count as having judged a commit before a failed review was
        # requested (S6). The failed reviews, the valid passes and the covered commits depend on each other, so all are found again, starting
        # from every pass valid and every commit covered, until nothing changes.
        def sound(base: str, rechecked: list[str]) -> bool:
            return base == baseline or base in covered or any(base == head[f] and sound(*bases[f]) for f in rechecked)  # fmt: skip

        def settled(r: str, seen: tuple[str, ...] = ()) -> set[str]:
            base, rechecked = bases[r]
            below = covered.get(base) or next((f for f in rechecked if base == head[f] and sound(*bases[f])), None)  # the review that r builds on  # fmt: skip
            return {*(settled(below, (*seen, r)) if below and base != baseline and r not in seen else ()), *(rechecked if r in passes else ())}  # fmt: skip

        covered: dict[str, str] = {}
        for p in (
            passes
        ):  # in the order written: the first pass that covers a commit names it
            for c in cover[p]:
                covered.setdefault(c, p)
        valid = set(
            passes
        )  # the passes that are sound and whose own head holds no failed content; only shrinks

        def clean(c: str, p: str) -> bool:
            below = rev_range(
                repo, f"{baseline}..{c}" if baseline else c
            )  # c and its ancestors above the baseline commit
            return all(g in settled(p) or (fcommits[g].keys().isdisjoint(below) and ftrees[g].isdisjoint(below.values())) for g in fails)  # fmt: skip

        while True:
            fcommits: dict[
                str, dict[str, str]
            ] = {}  # failed review -> its failed commits and their trees
            ftrees: dict[str, set[str]] = {}  # failed review -> its failed trees
            for f in fails:
                done = [
                    p for p in passes if order[p] <= asked[f] and p in valid
                ]  # judged before f was requested, by a valid pass
                judged = set().union(*(set(span[p]) if head[p] in span[f] else cover[p] for p in done))  # fmt: skip
                approved = {
                    span[p][head[p]] for p in done
                }  # trees of the covered heads
                fcommits[f] = {c: t for c, t in span[f].items() if c not in judged}
                ftrees[f] = set(fcommits[f].values()) - approved
            failed = {
                c: f for f in reversed(fails) for c in fcommits[f]
            }  # the first failure names a commit
            failed_trees = {t: f for f in reversed(fails) for t in ftrees[f]}
            ok = {p for p in valid if sound(*bases[p]) and clean(head[p], p)}
            found: dict[str, str] = {}
            for p in passes:
                for c in cover[p] if p in ok else ():
                    if c in covered and clean(c, p):
                        found.setdefault(c, p)
            if ok == valid and found == covered:
                break
            valid, covered = ok, found
        chain = {
            r: settled(r) for r in (*passes, *fails)
        }  # the failures each review has behind it
        heads = {head[p]: covered[head[p]] for p in passes if head[p] in covered}
        overlap = {f: sorted(p for p in passes if order[p] < order.get(f, -1) and not span[p].keys().isdisjoint(span[f])) for f in fails}  # fmt: skip
        rechecks = {f: (rid, r.verdict) for rid, r in by.items() if x_of[rid] == approach.id and rid in bases for f in r.recheck_of}  # fmt: skip
        # dead: nothing can cover a commit above the failed head (the failure is a recheck itself, or this approach's one recheck of it failed)
        unresolved = {f: (x_of[f], head[f], bool(by[f].recheck_of) or rechecks.get(f, (None, None))[1] == "fail") for f in fails if rechecks.get(f, (None, None))[1] != "pass"}  # fmt: skip
        pending: dict[str, str] = {}
        for rid, a in assigned.items():
            if a is not None and a.detail.get("approach") == approach.id and self.written(f"reviewer-{rid}") is None:  # fmt: skip
                for f in a.detail["recheck_of"]:
                    rechecks.setdefault(f, (rid, None))
                target, rhead = rev_range(repo, a.target), a.target.split("..")[1]
                if sound(
                    a.target.split("..")[0], a.detail["recheck_of"]
                ):  # a review whose base failed since can cover nothing
                    for c in [rhead, *(c for c, tree in target.items() if tree == target.get(rhead))]:  # fmt: skip
                        pending.setdefault(c, rid)
        return Coverage(
            {baseline: None, **covered} if baseline else covered,
            failed,
            failed_trees,
            pending,
            heads,
            overlap,
            rechecks,
            unresolved,
            chain,
        )

    def review_of(
        self,
        approach: Approach,
        commits: list[str],
        start: dict[str, Any] | None = None,
    ) -> tuple[str, str | None, str]:
        """Return ``(commit, review id, status)`` for the first of ``commits`` that is not covered, or for the last one if all are (spec Sec. 5.5.3, item 1).

        The status is ``covered`` (the review is the first passed one that covers the commit; ``None`` at the baseline), ``failed`` (the review's
        failed range, of any approach of the problem, holds it or a commit with its tree), ``pending`` (a review not yet submitted can cover it) or,
        if ``start`` is not given, ``uncovered``. With ``start`` a commit that is none of these gets a new reviewer and the status ``started``; a
        trigger whose commit is pending starts nothing, so a retried nomination does not start a second review.

        While the approach has an unresolved failed review (no passed recheck by this approach) or the commit descends from the failed head of
        another approach's, a new review must be that review's recheck (D-135): the commit has to descend from the failed head, and the range then starts there with ``recheck_of`` set. Otherwise, or if that review is itself a
        recheck or its one recheck has failed, the call is refused with ``review_failed`` (a report gets the failed review as its answer instead,
        or the pending recheck). A recheck that is still pending, or a ``recheck_of`` the caller gave that is not the review awaiting its
        recheck, or a base that is not a proper ancestor of the commit, is refused with ``invalid``.

        Parameters
        ----------
        approach : Approach
            The approach whose reviews count.
        commits : list of str
            Full commit ids; at least one.
        start : dict, optional
            ``kind`` (what started it: ``report``, ``nomination``, ``pull_request``, ``request``), ``requested_by`` (an agent id or
            ``lab_manager``), ``purpose`` and optionally ``base`` and ``recheck_of``. The range is ``base..commit``; without ``base`` it
            starts at the covered head of the problem (any approach) or the baseline commit that is an ancestor of the commit and leaves the
            smallest range, the earliest on a tie (D-135, seventh addendum): a review never judges again what was covered when it was requested.
        """
        repo, cov = self.sub.root / "project", self.coverage(approach)
        for head in commits:
            tree = lab_git(repo, "rev-parse", f"{head}^{{tree}}")
            if head in cov.covered:
                status, review = "covered", cov.covered[head]
            elif head in cov.failed or tree in cov.failed_trees:
                status, review = "failed", cov.failed.get(head) or cov.failed_trees[tree]  # fmt: skip
            else:
                status, review = ("pending", cov.pending[head]) if head in cov.pending else ("uncovered", None)  # fmt: skip
            if (
                status == "uncovered"
            ):  # above the failed head of a failure that nothing can recheck: no pass covers it, under any approach
                blocking = [rid for rid, (_, fh, dead) in cov.unresolved.items() if dead and self.ancestor(fh, head)]  # fmt: skip
                review, status = (blocking[-1], "failed") if blocking else (None, status)  # fmt: skip
            if status != "covered":
                break
        if status != "uncovered" or start is None:
            return head, review, status
        baseline = self.sub.find(Problem, approach.problem)[0].baseline_commit
        if (
            (base := start.get("base")) is None
        ):  # the covered head of the problem, or the baseline, that leaves the smallest range to review (C1)
            options = [*(h for h in cov.heads if self.ancestor(h, head)), *([baseline] if baseline else [])]  # fmt: skip
            base = min(options, key=lambda h: (len(rev_range(repo, f"{h}..{head}")), self.order.get(cov.heads.get(h), -1)), default=None)  # fmt: skip
        if base is None:
            raise Refusal("invalid", f"{approach.problem} has no baseline commit to review from")  # fmt: skip
        if head not in rev_range(repo, f"{base}..{head}"):
            raise Refusal("invalid", f"{base[:12]} is not a proper ancestor of {head[:12]}: there is nothing to review between them")  # fmt: skip
        # A fault found in a failed head is rechecked once (Plan L948), and nothing else is reviewed until it is: a new review is the recheck of
        # every unresolved failure of the approach and of every failure of another approach whose head lies below the commit (S1).
        owner = cov.heads.get(base)  # the review whose chain the new review builds on
        owed = {rid: (fh, dead) for rid, (x, fh, dead) in cov.unresolved.items() if x == approach.id or self.ancestor(fh, head)}  # fmt: skip
        want = start.get("recheck_of")
        if owed:
            lost = {
                rid: fh
                for rid, (fh, dead) in owed.items()
                if dead or not self.ancestor(fh, head)
            }
            pending = {
                rid: cov.rechecks[rid][0] for rid in owed if rid in cov.rechecks
            }  # failures with their one recheck not yet submitted
            if lost:
                rid, fh = next(reversed(lost.items()))
                if start["kind"] == "report":
                    return (
                        head,
                        rid,
                        "failed",
                    )  # a report is never refused for review: it names the failed review
                raise Refusal("review_failed", f"{rid} failed" + (" as a recheck, or its one recheck failed: the approach cannot be rechecked again, and the postdoc is told to return or abandon it" if owed[rid][1] else f", and {head[:12]} does not descend from its head {fh[:12]}: until its recheck passes, a new review of {approach.id} is that recheck"))  # fmt: skip
            if pending:
                rid, again = next(reversed(pending.items()))
                if start["kind"] == "report":
                    return head, again, "pending"
                raise Refusal("invalid", f"{rid} has had its one recheck, {again}, which has not been submitted yet")  # fmt: skip
            if want not in (None, *owed):
                raise Refusal("invalid", f"{want} is not a failed review of {approach.id} that awaits its recheck ({', '.join(owed)})")  # fmt: skip
            owner = want or min(owed, key=lambda rid: len(rev_range(repo, f"{owed[rid][0]}..{head}")))  # fmt: skip
            base = owed[owner][0]
        elif want:
            raise Refusal("invalid", f"{want} is not a failed review of {approach.id} that awaits its recheck")  # fmt: skip
        rechecked = list(owed)  # S1: every unresolved failure below the commit
        resolved = {
            *rechecked,
            *cov.chain.get(owner, ()),
        }  # S2, S5: the failures the new review has rechecked, or builds on a pass that did
        if bad := next((f for c, tree in rev_range(repo, f"{baseline}..{head}" if baseline else head).items() if (f := cov.failed.get(c) or cov.failed_trees.get(tree)) and f not in resolved), None):  # fmt: skip
            return (
                head,
                bad,
                "failed",
            )  # a pass of this commit would not count: failed content lies below it that nothing rechecks
        agent_id = self.assign(
            "reviewer", target=f"{base}..{head}", kind=start["kind"], inputs=[], problem=approach.problem,
            detail={"author": approach.student, "approach": approach.id, "purpose": start["purpose"], "requested_by": start["requested_by"], "recheck_of": rechecked},
        )  # fmt: skip
        return head, agent_id.removeprefix("reviewer-"), "started"

    def require(
        self,
        approach: Approach,
        commits: list[str],
        start: dict[str, Any] | None = None,
    ) -> None:
        """Refuse unless every commit is covered by a passed review (the nomination, the pull request and ``record_verdict``; spec Sec. 5.5.3, item 1).

        ``review_failed`` names the failed review; ``unreviewed`` names the review that is pending or that this call started (see
        :meth:`review_of` for ``start``). Both texts name only a review and a commit of the caller's own approach: nothing about a hidden run.
        """
        head, review, status = self.review_of(approach, commits, start)
        if status == "covered":
            return
        if status == "failed":
            raise Refusal("review_failed", f"commit {head[:12]} lies in the range of review {review}, which failed (or has the tree of a commit in it, or lies above a failed head that nothing can recheck): the commits of a failed range never count. After you fix the faults, ask for a recheck of {review} with request_review (recheck_of), or commit past its head and use that commit")  # fmt: skip
        which = {"started": f"the lab started review {review} of it", "pending": f"review {review} of it has not been submitted yet"}.get(status, "no review of it has passed")  # fmt: skip
        raise Refusal("unreviewed", f"commit {head[:12]} is not covered by a passed review: {which}. Try again after the review is submitted (you are told with review.submitted)")  # fmt: skip

    def report_review(self, approach: Approach, report: str) -> str:
        """Return the review id for a report about to be written: the whole change since the problem's start, started if the approach's published head is not covered (spec Sec. 5.5.3, item 1.1).

        A head in a failed range is not refused: the report's review is the failed review. ``"placeholder"`` if no trial has published the branch
        or the head is the baseline commit itself (nothing to review).
        """
        problem, _ = self.sub.find(Problem, approach.problem)
        if (tip := self.tip(approach)) is None:
            return "placeholder"
        start = {"kind": "report", "requested_by": "lab_manager", "base": problem.baseline_commit, "purpose": f"The whole change since the problem's start, for the {approach.id} report {report}."}  # fmt: skip
        return self.review_of(approach, [tip], start)[1] or "placeholder"

    def request_review(self, agent: Agent, a: RequestReview) -> dict[str, Any]:
        """Start a review of ``base..head`` for the author of the code, or name the one that covers or holds it (spec Sec. 5.2; Sec. 5.5.3, items 1 and 5).

        The approach is the failed review's for a recheck, else the caller's newest agreed approach whose published branch holds the head (a
        student's own approaches only; the postdoc's choice is the newest among all). ``base`` must be the problem's baseline commit or
        the head of a passed review of the problem (any approach) and an ancestor of ``head``; for a recheck it is the failed review's head, and a failed
        review has one recheck (:meth:`review_of` refuses a second, and makes a recheck of any range that holds a failed head). Returns ``{review, status}`` with ``status`` ``started``, ``covered`` or ``pending``.

        Raises
        ------
        Refusal
            ``not_found`` (no approach of the caller's holds the commit, or the failed review is not its approach's), ``invalid``
            (the range, the base or the recheck) or ``review_failed`` (the head lies in a failed range).
        """
        sub = self.sub
        base, head = a.commit_range.split("..")
        failed = sub.find(Review, a.recheck_of)[0] if a.recheck_of else None
        for c in (base, head):
            if not self.has(c):
                raise Refusal("invalid", f"the lab has no commit {c[:12]}: submit a trial at it first")  # fmt: skip
        if failed is not None:
            earlier = self.assignment(failed.reviewer)
            approaches = (
                [sub.find(Approach, earlier.detail["approach"])[0]]
                if earlier and earlier.detail.get("approach")
                else []
            )
        else:
            approaches = sorted((x for x in list_records(sub.notebook, Approach) if x.status in ("agreed", "student_choice_stands") and (tip := self.tip(x)) and self.has(tip) and self.ancestor(head, tip)), key=lambda x: (x.created_at, x.id))  # fmt: skip
        approaches = [
            x
            for x in approaches
            if agent.role == "postdoc" or x.student == agent.lab_id
        ]
        if not approaches:
            raise Refusal("not_found", "none of your approaches has a published branch that holds this commit, or that failed review is not of your approach")  # fmt: skip
        approach = approaches[-1]
        cov = self.coverage(approach)
        if base == head or not self.ancestor(base, head):
            raise Refusal(
                "invalid", "base must be an ancestor of head, and not head itself"
            )
        if failed is not None:
            if failed.id not in cov.overlap:
                raise Refusal(
                    "invalid", f"{failed.id} is not a failed review that found a fault"
                )
            if base != failed.commit_range.split("..")[1]:
                raise Refusal("invalid", f"a recheck of {failed.id} starts at its head, {failed.commit_range.split('..')[1]}")  # fmt: skip
        elif (
            base != sub.find(Problem, approach.problem)[0].baseline_commit
            and base not in cov.heads
        ):
            raise Refusal("invalid", "base must be the problem's baseline commit or the head of a passed review of the problem")  # fmt: skip
        start = {
            "kind": "request",
            "requested_by": agent.lab_id,
            "purpose": a.purpose,
            "base": base,
            "recheck_of": a.recheck_of,
        }
        _, review, status = self.review_of(approach, [head], start)
        if status == "failed":
            raise Refusal(
                "review_failed",
                f"commit {head[:12]} lies in the failed range of review {review}",
            )
        return {"review": review, "status": status}

    def count(self) -> None:
        """Move each ``scored`` ``agent`` trial whose commit is covered to ``reviewed`` and then ``counted`` (phase 2; spec Sec. 4; Sec. 5.5.3, item 3).

        Run at every step and when a review is submitted, so a trial scored after its review also counts, and a restart finds the same moves.
        The blocking tags of Sec. 4 (``capability_rejected``, ``refinement_reversed``, ``under_review``, ``alert_hold``) are other packages'
        (F, G): they decide the ``counted`` move here. A ``reviewed`` trial that was ``counted`` once is left alone (``Submission.counted``), so a move
        back from ``counted`` is not undone at the next step. Hidden runs and checkers' runs never move: they stay ``scored``.
        """
        sub, waiting = self.sub, {}
        for t in sorted(sub.last):
            run = sub.runs[t]
            if (
                run.kind == "agent"
                and run.approach
                and sub.state(t) in ("scored", "reviewed")
            ):
                waiting.setdefault(run.approach, []).append(t)
        for approach_id, trials in waiting.items():
            try:
                covered = self.coverage(sub.find(Approach, approach_id)[0]).covered
                for t in (t for t in trials if sub.runs[t].commit in covered):
                    if sub.state(t) == "scored":
                        sub.move([t], "reviewed", review=covered[sub.runs[t].commit])
                    elif t in sub.counted:
                        continue  # a move back from ``counted`` (a blocking tag, packages F and G) holds until they lift it
                    sub.move([t], "counted", review=covered[sub.runs[t].commit])
            except Exception:  # one approach's damaged record must not stop the others' trials from counting
                logger.exception("counting the trials of %s failed", approach_id)

    def awaited_by(self, agent_id: str) -> bool:
        """Say whether a review or audit the lab started for this agent's work has not been submitted (the student's ``Stop`` rule, spec Sec. 5.4)."""
        return any(
            (a := self.assignment(p.parent.name)) and a.detail.get("author") == agent_id and self.written(p.parent.name) is None
            for p in (self.sub.state_dir / "agents").glob("*/assignment.json")
            if p.parent.name.startswith(("reviewer-", "skeptic-"))
        )  # fmt: skip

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
        """Say whether one of the checker's own trials (``skeptic_rerun``, ``review_test``) is in flight (:data:`~autoresearch.submission.IN_FLIGHT`)."""
        return any(
            r.student == agent_id and self.sub.state(t) in IN_FLIGHT
            for t, r in self.sub.runs.items()
        )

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
        """One pass, every few seconds, under the lab's lock: the minutes clock, the lab's record at a limit, and the end of a budget wait.

        1. **Clock.** A checker whose record says ``running`` and that has none of its own trials in flight is charged the time since its last
           tick (at most :data:`MAX_TICK_S`); a paused or stopped one, or one waiting for its trial, is not (item 3).
        2. **Limit record.** A checker stopped as ``limit_reached`` whose wind-down has ended and that wrote no record gets the lab's record
           (:meth:`write_limit_record`); one that submitted during its grace time is left alone.
        3. **Budget wait.** A checker stopped as ``budget_review`` whose marker says how much it needed is resumed (the marker and its usage are
           removed; the queue starts it) once a ``pool_extension`` with ``review_node_hours_milli`` was decided after the marker was written (the
           marker's ``after``: the length of the decision log then) and ``budget.review`` of its problem has that much room. Only such an
           approval ends the wait: room that the checker's own runs free (a cancelled trial) does not.
        4. **Written record.** A checker stopped as ``budget_review`` that wrote its record in its grace time is made final (``submitted``,
           the marker removed) and never resumed (item 4); :meth:`finish` does the same when it finds the session stopped.
        """
        sub, now = self.sub, self.clock()
        if sub.lab.lab.phase < 2:
            return
        self.count()
        for agent_id, record in self.sessions.load()[0].items():
            if (
                role_of(agent_id) not in CHECKER_ROLES
                or (assignment := self.assignment(agent_id)) is None
            ):
                continue
            last, self.ticked[agent_id] = self.ticked.get(agent_id), now
            try:  # one checker's damaged record must not stop the others' clocks
                if record.state == "running":
                    if last is not None and not self.flying(agent_id):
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
        """Write a checker's record and tell who it concerns: ``<kind>.submitted``, journal only, to the author of the checked work (and a review's requester), or the postdoc for an investigation."""
        write_record(self.sub.notebook, record, body)
        detail = assignment.detail
        who = (
            ["postdoc"]
            if record.KIND == "investigation"
            else [
                detail.get("author"),
                *([detail.get("requested_by")] if record.KIND == "review" else []),
            ]
        )
        seqs = []
        for agent in dict.fromkeys(w for w in who if w and w != "lab_manager"):
            seqs.append(emit(self.sub.events, f"{record.KIND}.submitted", record.id, f"{record.KIND} {record.id} of {assignment.target} was submitted ({record.verdict})", data={"agent": agent, "target": assignment.target}))  # fmt: skip
        if record.KIND == "review" and seqs and self.order is not None:
            self.order.setdefault(
                record.id, seqs[0]
            )  # else the next read of the journal finds it
        if (
            record.KIND == "review" and detail.get("approach")
        ):  # a passed review may cover trials now; a failed one may have found a fault in code an earlier review passed (spec Sec. 5.5.3, items 2 and 3)
            cov = self.coverage(self.sub.find(Approach, detail["approach"])[0])
            fh = record.commit_range.split("..")[1]
            earlier = sorted({*cov.overlap.get(record.id, []), *(rid for h, rid in cov.heads.items() if record.id in cov.overlap and self.ancestor(fh, h))})  # fmt: skip
            if earlier:
                emit(self.sub.events, "review.submitted", record.id, f"review {record.id} failed over code that {', '.join(earlier)} passed: the fault may lie there", data={"agent": "postdoc", "target": assignment.target, "earlier_reviews": earlier})  # fmt: skip
            if record.recheck_of and record.id in cov.overlap:
                emit(self.sub.events, "review.submitted", record.id, f"the recheck {record.id} of {', '.join(record.recheck_of)} failed: {detail['approach']} cannot be rechecked again, so return or abandon it", data={"agent": "postdoc", "target": assignment.target, "recheck_of": record.recheck_of})  # fmt: skip
            self.count()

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

        return self.pool.submit(end)

    def make[R: Audit | Review | Investigation](
        self, cls: type[R], agent_id: str, **fields: object
    ) -> R:
        """Build a checker's record with its id (an audit's counts up; a review's and an investigation's are the checker's own number) and the time; refuse with ``invalid`` on a bad value."""
        number = (
            next_id(self.sub.notebook, cls)
            if cls is Audit
            else agent_id.split("-", 1)[1]
        )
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

        ``tests_run`` counts the finished runs that exited ``0`` as ``passed`` and the others as ``failed``; a run that a lab fault ended
        (:data:`~autoresearch.submission.LAB_FAULTS`, or no exit code) is neither: the lab retries it. The reason is a text, or ``None`` if
        a pass is allowed: no run of the checker is in flight (:data:`~autoresearch.submission.IN_FLIGHT`), and every counted run of its newest batch
        (the batch of the highest trial id) exited ``0``.
        """
        sub = self.sub
        own = {t: r for t, r in sub.runs.items() if r.student == agent_id and r.kind == "review_test"}  # fmt: skip
        done = {t: x for t in own if (x := sub.results.get(t)) and x.finished_at and x.exit_code is not None and sub.last[t].get("failure") not in LAB_FAULTS}  # fmt: skip
        flying = next((t for t in own if sub.state(t) in IN_FLIGHT), None)
        newest = [t for t in done if own[t].batch == own[max(done)].batch] if done else []  # fmt: skip
        why = (
            f"your review_test run {flying} has not ended"
            if flying
            else f"a run of your newest batch of review_test runs ({', '.join(t for t in newest if done[t].exit_code)}) exited nonzero"
            if any(done[t].exit_code for t in newest)
            else None
        )
        return {
            "passed": sum(x.exit_code == 0 for x in done.values()),
            "failed": sum(x.exit_code != 0 for x in done.values()),
        }, why

    def prepare_trial(self, agent: Agent, a: SubmitCheckerTrial) -> Path | None:
        """Gate 3.2 of a reviewer's ``branch_tip`` call, before the lab's lock: bundle its review branch in a container (nothing for any other call), once the call's own checks (:meth:`Submission.check_checker_call`) pass."""
        if not (agent.role == "reviewer" and a.branch_tip) or self.sub.bundle is None:
            return None
        self.open_assignment(agent)
        self.sub.check_checker_call(
            agent, a
        )  # the refusals of the call itself, before a clone is bundled
        return self.sub.gate3(self.sub.bundle, agent, Approach.model_construct(branch="review/" + agent.lab_id.removeprefix("reviewer-")))  # fmt: skip

    def submit_trial(
        self, agent: Agent, a: SubmitCheckerTrial, bundle: Path | None = None
    ) -> dict[str, Any]:
        """Run ``submit_checker_trial``: refuse a checker without an assignment (``not_found``) or with its record written (``invalid``), else :meth:`Submission.submit_checker_trial`."""
        return self.sub.submit_checker_trial(
            agent, a, self.open_assignment(agent), bundle
        )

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
            purpose=detail["purpose"], requested_by=detail["requested_by"], reviewer=agent.lab_id, recheck_of=detail["recheck_of"], **fields,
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
                commit_range=assignment.target, purpose=detail["purpose"], requested_by=detail["requested_by"], reviewer=agent_id, recheck_of=detail["recheck_of"],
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
            out["may_still_run"]["rerun_left"] = not any(
                sub.runs[t].kind == "skeptic_rerun" for t in runs
            )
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
                "test_paths": sub.lab.project.test_paths,
                "existing_tests": [p for p in tests if any(fnmatch.fnmatch(p, g) for g in sub.lab.project.test_paths)],
                "citations_flagged": [{"commit": e["data"]["commit"], "keys": [show(str(k), "text") for k in e["data"].get("keys", [])]} for e in read_jsonl(sub.events.path) if e["event"] == "citation.flagged" and e["data"].get("commit") in commits],
                "test_runs": self.own_test_runs(me)[0],
            }  # fmt: skip
            out["review"]["recheck_of"] = [{"review": e.id, "path": self.where(e.id), "verdict": e.verdict, "findings": [{k: show(v, "text") for k, v in f.model_dump().items()} for f in e.findings]} for e in (find_record(sub.notebook, Review, rid)[0] for rid in detail["recheck_of"])]  # fmt: skip
        else:
            request = find_record(sub.notebook, Request, a.target)[0]
            out["study"] = {
                "fault_request": {"request": request.id, "path": self.where(request.id), "fields": show(json.dumps(request.fields, sort_keys=True, ensure_ascii=False), "text")},
                "proposal": show(detail["proposal"], "text"), "parameters": show(json.dumps(detail.get("parameters"), sort_keys=True, ensure_ascii=False), "text"),
                "thread_id": request.thread_id,
            }  # fmt: skip
        return out
