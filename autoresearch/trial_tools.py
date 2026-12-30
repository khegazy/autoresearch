"""The trial and candidate tools: ``get_trial``, ``leaderboard``, ``read_rules`` and ``nominate_candidate`` (work package 14).

Interface specification Sections 3.4 (R-VIEW), 4 (rule 6, failed seeds) and 5.2. One class,
:class:`TrialTools`, holds what an agent may read about trials and candidates and the one tool
that creates a candidate. Every value it returns passes the rules of R-VIEW:

* A trial of the visible server shows its whole run, result and score record. Anything else, that is
  every ``H-`` and ``L-`` id and every id the lab does not know, is answered with the same
  ``not_found`` sentence, so an agent cannot tell a hidden run from a missing one.
* A candidate shows ``under_evaluation`` until an ``acceptance`` entry for it is in the decision
  log. The entry is appended only at a release time (Sec. 3.4, "Decision-log timing"), so the log
  is the one source of what an agent may know of a verdict; the candidate record, which the lab
  fills as the hidden runs end, is never read for a verdict. A score is shown rounded to a multiple
  of ``acceptance.delta``, and the ranking (``ranking.keys``) is applied but never returned.

``nominate_candidate`` launches the candidate's two arms (the challenger and the current best) as hidden
runs through the one submission path, :meth:`Submission.add_batch`: one run for every hidden case and
each of ``k`` seeds, all the runs of an arm in one job that runs them in turn on the node's GPUs (the
owner's rule, "each arm is one job"; ``docs/design/submission.qmd``, Section 10). A run's case is its
``overrides``, which the private evaluator reads as the working evaluator reads a visible run's.
:meth:`TrialTools.step` reruns a failed hidden run once, ends the test of a challenger that fails through
its own code, runs the acceptance test when both arms are scored and releases the verdict at its release
time (Sec. 4, "Failed seeds in a candidate"; Sec. 3.4, "Decision-log timing").
"""

from __future__ import annotations

import json
import logging
import math
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any, NamedTuple
from zoneinfo import ZoneInfo

import numpy as np
from pydantic import Field

from autoresearch.acceptance import acceptance_test, candidate_level, seed_spread
from autoresearch.git_fetch import lab_git
from autoresearch.lab_tools import NoArguments, Refusal, Tool
from autoresearch.pings import emit
from autoresearch.proxy import Agent
from autoresearch.records import (
    Approach,
    Candidate,
    Commit,
    Intent,
    Problem,
    Report,
    Request,
    SeedRerun,
    Strict,
    append_decision,
    current_mark,
    ident,
    list_records,
    read_decisions,
    write_state_json,
)
from autoresearch.scorer import read_file
from autoresearch.scoring import VISIBLE_KINDS, agent_view
from autoresearch.show import show
from autoresearch.submission import (
    CANCELLABLE,
    RERUNS_PER_ARM,
    TERMINAL,
    PoolSize,
    Submission,
    read_case_set,
)
from autoresearch.trial import utc_now

logger = logging.getLogger(__name__)

STDERR_LINES, STDERR_BYTES = (
    50,
    8192,
)  # spec Sec. 4.2: the tail of stderr.log shown to agents
CODE_FAILURES = (
    "nonzero_exit",
    "walltime",
)  # a hidden run that ends ``failed`` for one of these, or ``invalid``, failed through its own code (spec Sec. 4, "Failed seeds")
LOG_READ_CAP = 8 << 20  # R-READ cap for train_log.jsonl and stderr.log (bytes)
ALL_ROLES = frozenset({"student", "postdoc", "skeptic", "reviewer", "investigator"})


class GetTrial(Strict):
    """Arguments of ``get_trial``: a plain string, so that a malformed id and an ``H-`` id are answered like an unknown one."""

    trial: str = Field(max_length=40)


class LeaderboardArguments(Strict):
    """Arguments of ``leaderboard``."""

    problem: str = Field(max_length=40)


class NominateCandidate(Strict):
    """Arguments of ``nominate_candidate`` (spec Sec. 5.2)."""

    approach: ident("A")
    commit: Commit
    problem: ident("P") | None = None


class Reference(NamedTuple):
    """A problem's reference (spec Sec. 5.5.4, item 4): the commit that the comparison and nomination arms of the current best run.

    ``branch`` is the lab branch ``lab/reference/<P>`` from phase 2 (the one the reference is published on); ``source`` is
    what the commit came from, a ``C-`` id, a ``PR-<n>`` or ``baseline``, and is the candidate's ``compared_with``; ``approach`` is
    the approach of that candidate, else ``None``.
    """

    commit: str | None
    branch: str
    source: str
    approach: str | None


def round_to(value: float, step: float) -> float:
    """Round ``value`` to a multiple of ``step`` (the shown full-evaluation score, C-11), without float noise in the result."""
    return round(round(value / step) * step, 12)


class TrialTools:
    """Reads of trials, candidates and rules under R-VIEW, and ``nominate_candidate``.

    Parameters
    ----------
    sub : Submission
        The lab's submission object: settings, run index, notebook, decision log, counters.
    """

    def __init__(self, sub: Submission) -> None:
        self.sub = sub
        self.candidate_dir = sub.candidate_dir  # the one definition is the submission's (``Submission.touched`` reads it too)

    def tools(self) -> list[Tool]:
        """Return the tools of this class (all Phase 1) for :func:`autoresearch.lab_tools.make_handler`."""
        return [
            Tool("get_trial", ALL_ROLES, 1, GetTrial, self.get_trial),
            Tool("leaderboard", ALL_ROLES, 1, LeaderboardArguments, self.leaderboard),
            Tool("read_rules", ALL_ROLES, 1, NoArguments, self.read_rules),
            Tool("nominate_candidate", frozenset({"student"}), 1, NominateCandidate, self.nominate_candidate),
        ]  # fmt: skip

    # ------------------------------------------------------------------------------- reads

    def score(self, trial: str, raw: bool = False) -> dict[str, Any] | None:
        """Return the score record of a trial that an agent may see, or ``None``.

        The record of :meth:`Submission.score_record` (the latest, preferring an ``ok`` or ``invalid`` one to a
        ``failed`` one, D-028). It passes
        :func:`autoresearch.scoring.agent_view`, so a hidden run's record never comes out. With
        ``raw`` (the lab's own acceptance test only; no tool passes it) the record is returned as it is.
        """
        run, record = self.sub.runs.get(trial), self.sub.score_record(trial)
        if run is None or record is None:
            return None
        return record if raw else agent_view(run.kind, record)

    def working_mean(
        self, trials: list[str], measure: str | None = None, log: bool = False
    ) -> float | None:
        """Return the mean over trials of the mean over cases of ``measure`` (default ``acceptance.primary_score``), or ``None`` if no trial has one (the working score, shown unrounded: it is a visible-server number).

        With ``log`` each trial's mean over cases goes through the natural logarithm before the mean over trials: w = (1/n) sum_t log m_t
        (spec Sec. 5.5.2, item 2; the gap flag's working score, in log units). A trial mean of 0 or less gives ``-inf``, the limit of the
        logarithm as the error goes to zero, so such a candidate counts as having the largest possible gap.
        """
        name, means = measure or self.sub.lab.acceptance.primary_score.name, []
        for trial in trials:
            record = self.score(trial)
            values = [
                c[name] for c in (record or {}).get("cases", {}).values() if name in c
            ]
            if record and record["status"] == "ok" and values:
                mean = sum(values) / len(values)
                means.append(
                    (math.log(mean) if mean > 0 else -math.inf) if log else mean
                )
        return sum(means) / len(means) if means else None

    def get_trial(self, agent: Agent, arguments: GetTrial) -> dict[str, Any]:
        """Return a trial of the visible server: state, run record, result, whether its charge is final (``Submission.charge_is_final``), working scores, the last line of its training log and the tail of its error output.

        Any other id, every ``H-`` and ``L-`` id included, is ``not_found`` with the sentence of an
        unknown id (spec Sec. 5.2). The two log reads go through R-READ (a bounded read of a file
        the trial wrote), and their text is cleaned of control characters.
        """
        run = self.sub.runs.get(arguments.trial)
        if run is None or run.kind not in VISIBLE_KINDS:
            raise Refusal("not_found", f"no trial {arguments.trial}")
        folder, tail = self.sub.root / "trials" / run.trial, {}
        for key, names in (
            ("train_log_last_line", ["out", "train_log.jsonl"]),
            ("stderr_tail", ["stderr.log"]),
        ):
            try:
                lines = (
                    read_file(folder, names, LOG_READ_CAP)
                    .decode("utf-8", "replace")
                    .splitlines()
                )
            except (FileNotFoundError, ValueError, OSError):
                tail[key] = None
                continue
            lines = (
                lines[-1:] if key == "train_log_last_line" else lines[-STDERR_LINES:]
            )
            tail[key] = show("\n".join(lines)[-STDERR_BYTES:], "text")
        result = self.sub.results.get(run.trial)
        return {
            "trial": run.trial, "state": self.sub.state(run.trial), "waiting_for": self.sub.last[run.trial]["waiting_for"],
            "failure": self.sub.last[run.trial].get("failure"), "run": run.model_dump(mode="json"),
            "result": result.model_dump(mode="json") if result else None, "charge_final": self.sub.charge_is_final(run.trial), "score": self.score(run.trial), **tail,
        }  # fmt: skip

    def candidates(self, problem: str | None = None) -> list[Candidate]:
        """Read every candidate record (of one problem), in number order. Lab-only: no tool returns one as it is."""
        pattern = f"{problem or '*'}/C-*.json"
        return sorted(
            (
                Candidate.model_validate_json(p.read_bytes())
                for p in self.candidate_dir.glob(pattern)
            ),
            key=lambda c: (
                c.problem,
                c.kind == "refinement",
                c.number or 0,
                len(c.id),
                c.id,
            ),  # candidates by number, then refinements by id
        )

    def released_candidates(self) -> list[Candidate]:
        """Return the candidates whose verdict is released, that is, that have an ``acceptance`` entry in the decision log, in number order.

        The log is the one source of what an agent may know of a verdict (module docstring), and the entry is appended only at a release
        time (:meth:`step`), so this is also what the owner's console uses to decide whether a candidate's hidden numbers may be shown.
        """
        given = {
            d.target
            for d in read_decisions(self.sub.decisions.path)
            if d.kind == "acceptance"
        }
        return [c for c in self.candidates() if c.id in given]

    def ranked(self, problem: str) -> list[dict[str, Any]]:
        """Return a problem's candidates as an agent may see them, best first (R-VIEW, spec Sec. 3.4 and 5.2).

        Each entry has the candidate id, its approach, its ``status`` (``under_evaluation``, or
        the released verdict, ``not_judged`` included and without a reason), its full-evaluation
        score as the mean log score rounded to a multiple of ``acceptance.delta``, ``full_rounded``,
        and ``full_score``, its exponential (``None`` while under evaluation), the working mean
        of its trials, the marks of the reports that name it, and its ``rank``. Order follows
        ``ranking.keys``; candidates equal on every key share a rank (a tie within a delta bin).
        The keys themselves are not returned.
        """
        decisions = read_decisions(self.sub.decisions.path)
        released = {d.target: d.value for d in decisions if d.kind == "acceptance"}
        reports = list_records(self.sub.notebook, Report)
        rows = []
        for c in self.candidates(problem):
            shown = released.get(c.id)
            score = (
                shown["rounded_full_score"] if shown else None
            )  # already rounded, when the verdict was released
            rows.append({
                "candidate": c.id, "approach": c.approach,
                "status": shown["verdict"] if shown else "under_evaluation",
                "full_rounded": score, "full_score": None if score is None else math.exp(score),
                "working_mean": self.working_mean(c.trials),
                "marks": {r.id: m.value for r in reports if c.id in r.candidates and (m := current_mark(decisions, r.id))},
                "_nominated_at": c.nominated_at,
                **({"compared_with": c.compared_with} if c.compared_with else {}),  # Phase 2: the version it was tested against (Q-PLAN-2 Q6)
                **({"kind": c.kind} if c.kind == "refinement" else {}),
            })  # fmt: skip

        def key(row: dict[str, Any]) -> tuple:
            return tuple(
                row["_nominated_at"]
                if k == "nominated_at"
                else (row[k] is None, row[k] or 0.0)
                for k in self.sub.lab.ranking.keys
            )

        # The ranking keys order kind ``candidate`` only; a refinement's row follows them, with its verdict and no rank (spec Sec. 5.5.4).
        rows, refinements = (
            [r for r in rows if "kind" not in r],
            [r for r in rows if "kind" in r],
        )
        rows.sort(key=key)
        keys = [key(row) for row in rows]
        for row, k in zip(rows, keys, strict=True):
            row["rank"] = keys.index(k) + 1
        rows += [{**row, "rank": None} for row in refinements]
        for row in rows:
            del row["_nominated_at"]
        return rows

    def leaderboard(
        self, agent: Agent, arguments: LeaderboardArguments
    ) -> dict[str, Any]:
        """Return a problem's candidates in rank order, scores rounded to multiples of delta (``full_score`` is the exponential of the rounded value, so it holds no more precision), with verdicts only once released (spec Sec. 5.2, R-VIEW)."""
        if not any(
            p.id == arguments.problem for p in list_records(self.sub.notebook, Problem)
        ):
            raise Refusal("not_found", f"no problem {arguments.problem}")
        return {
            "problem": arguments.problem,
            "delta": self.sub.lab.acceptance.delta,
            "candidates": self.ranked(arguments.problem),
        }

    def read_rules(self, agent: Agent, arguments: NoArguments) -> dict[str, Any]:
        """Return the acceptance rule's text, ``acceptance.*``, the trial templates, the budgets that concern the caller and the allowances left.

        A template is given by name with what an agent chooses within: ``overridable``, ``max_steps``, ``seconds_per_step``
        and ``data`` (the live run of 17 Dec 2026 found no tool that named a template, so a student could not write an approach note).

        Never the ranking (``ranking.keys``) and never ``budget.lab_checks`` (spec Sec. 5.2).
        """
        lab, folder = self.sub.lab, self.sub.state_dir.parent / "acceptance"

        def pool(p: PoolSize) -> dict[str, Any]:
            return {
                "node_hours": p.node_hours / 1000,
                "trials": p.trials,
                "days": p.days,
            }

        allocations: dict[str, dict[str, Any]] = {}
        for problem in list_records(self.sub.notebook, Problem):
            for student, value in self.sub.allocations(problem.id).items():
                if agent.role == "postdoc" or student == agent.lab_id:
                    allocations.setdefault(student, {})[problem.id] = {"node_hours": value["node_hours_milli"] / 1000, "trials": value["trials"]}  # fmt: skip
        return {
            "acceptance_rule": "\n\n".join(
                p.read_text() for p in sorted(folder.glob("*.md"))
            ),
            "acceptance": lab.acceptance.model_dump(mode="json"),
            "templates": {
                name: t.model_dump(
                    mode="json",
                    include={
                        "overridable",
                        "max_steps",
                        "seconds_per_step",
                        "data",
                        "config",
                    },
                )
                for name, t in lab.templates.items()
            },
            "budgets": {
                "approval": {
                    k: v / 1000 for k, v in lab.budget.approval.model_dump().items()
                },
                "problem": {
                    "default": pool(lab.budget.problem.default),
                    "ceiling": pool(lab.budget.problem.ceiling),
                    "full_evals": lab.budget.problem.full_evals,
                },
                "allocations": allocations,
            },
            "allowances": None,  # Phase 3
        }

    # ---------------------------------------------------------------------- candidates

    def nominate_candidate(
        self, agent: Agent, arguments: NominateCandidate
    ) -> dict[str, Any]:
        """Nominate a commit of the caller's approach as a candidate and launch its hidden runs (spec Sec. 5.2, rule 6 of Sec. 4).

        Checks, in this order: the approach is the caller's and agreed (a peer's looks unknown);
        the caller is not paused; a trial of the approach ran this commit, so the lab holds it;
        a ``problem`` other than the approach's own (phase 3, R5-24) is one the approach's intent answered ``addresses`` (then everything below
        is that problem's: its numbering, ``full_evals``, pool, reference and the one acceptance rule of the lab; no other path is taken, and
        ``FlowTools.credit_refunds`` refunds the approach if the candidate is accepted);
        the commit is not already a candidate (unless its one earlier candidate was released as ``not_judged``, and then once only, D-090); Phase 1's placeholder review (from phase 2 a passed review must
        cover the commit: otherwise the lab starts one, :meth:`~autoresearch.checkers.Checkers.require`); ``acceptance.delta`` is set; ``budget.problem.full_evals``
        is not used up; the case set is complete; the problem pool and the site's budget cover the
        ``2 x cases x k`` hidden runs, charged at their reserved size (a job of that many runs takes
        one turn per ``gpus_per_node`` runs, so the size grows with the number of cases). Then the
        challenger and the current best (the best accepted candidate, else the problem's baseline
        commit) each run every case with each of ``acceptance.seeds`` seeds as ``full_eval`` runs on the
        hidden server, one run per (case, seed), all of an arm in one job, and the candidate record is
        written. The case set is ``<private>/hidden/<case_set>``: ``cases.yaml`` (a mapping of case
        name to the case's Hydra overrides, which become the run's ``overrides``), ``inputs/`` (copied
        into each run as ``/cases``) and ``refs/`` (only the scorer's ``/refs``, never a trial's folder).
        The two jobs hold a reservation (:meth:`Submission.reserve`) and go to Slurm together. The
        reservation also covers one rerun job per arm (:data:`~autoresearch.submission.RERUNS_PER_ARM`,
        :meth:`judge`): the project's budget is checked for the two arms and the reruns, the pool and
        the counters agents see only for the two arms at their reserved size (Q-BUDGET-2 (a)). No run
        id comes back.

        Returns
        -------
        dict
            ``{candidate, number, level, required_effect, status: "under_evaluation"}``.

        Raises
        ------
        Refusal
            ``not_found``, ``approach_not_agreed``, ``paused``, ``invalid`` (also: the ``problem`` is not one the intent addresses, or the approach refines the baseline, or that problem is not ready or is closed; the case set is
            incomplete, or two job slots exceed ``jobs.total_max``, or, at phase 2, the commit is new and fails the lab's tree check against ``main`` so no review can start, D-184), ``review_pending``, ``unreviewed`` or ``review_failed`` (phase 2), ``not_offered`` (also: a ``problem`` before phase 3),
            ``full_evals_exhausted``, ``budget_problem`` or ``budget_site``.
        """
        sub, lab = self.sub, self.sub.lab
        approach, _ = sub.find(Approach, arguments.approach)
        if approach.student != agent.lab_id:
            raise Refusal("not_found", f"no approach {arguments.approach}")
        if approach.status not in ("agreed", "student_choice_stands"):
            raise Refusal("approach_not_agreed", f"{approach.id} is {approach.status}; the postdoc has to agree to it first")  # fmt: skip
        if approach.ablates:
            raise Refusal(
                "invalid",
                f"{approach.id} is an ablation: it runs on the working evaluation only and is not nominated",
            )
        if sub.agent_state(agent.lab_id) == "paused":
            raise Refusal("paused", "you are paused; wait for the lab to resume you")
        sub.require_summary(agent, approach.id)
        own = [
            t
            for t in sub.approach_trials(approach.id, frozenset({"agent"}))
            if sub.runs[t].commit == arguments.commit
        ]
        if not own:
            raise Refusal("invalid", f"no trial of {approach.id} ran commit {arguments.commit[:12]}; submit one at that commit first")  # fmt: skip
        problem, _ = sub.find(Problem, arguments.problem or approach.problem)
        if (
            problem.id != approach.problem
        ):  # judged on another problem (phase 3, R5-24): that problem's reference, numbering, full evaluations, pool and, if accepted, the refund (``FlowTools.credit_refunds``)
            if lab.lab.phase < 3:
                raise Refusal(
                    "not_offered",
                    "a candidate is judged on another problem from phase 3",
                )
            answer = (
                sub.find(Intent, approach.intent)[0].other_problems.get(problem.id)
                if approach.intent
                else None
            )
            if answer is None or answer.answer != "addresses" or approach.refines:
                raise Refusal("invalid", f"{approach.id} may be judged on {problem.id} only if its intent answered that it addresses {problem.id}, and not as a refinement of the baseline")  # fmt: skip
            if (
                problem.id not in sub.ready or problem.id in sub.closed_problems()
            ):  # an open problem only: its opening runs are over (spec Sec. 5.5.5) and the professor has not closed it
                raise Refusal("invalid", f"{problem.id} is not open for candidates: its opening runs are not finished, or the professor closed it")  # fmt: skip
        existing = self.candidates(problem.id)
        # A commit may be nominated once more, and only after its earlier candidate was released as ``not_judged``: that verdict means
        # the hidden evaluation ended without a judgment, which the lab's fault or the commit's own failure can cause, and the lab does
        # not say which (the live run of 18 Dec 2026, D-090). One retry only: a commit that fails by its own code would otherwise use up
        # the problem's full evaluations, which all its students share (D-090). Not before the release: the student sees
        # ``under_evaluation`` until then, and a different answer would show the verdict, and when the hidden runs ended, early.
        released = {c.id for c in self.released_candidates()}
        same = [
            c
            for c in existing
            if c.commit == arguments.commit and c.approach == approach.id
        ]
        if len(same) >= 2:
            raise Refusal("invalid", f"commit {arguments.commit[:12]} of {approach.id} has been nominated twice, the most a commit may be")  # fmt: skip
        if any(not (c.id in released and c.verdict == "not_judged") for c in same):
            raise Refusal("invalid", f"commit {arguments.commit[:12]} of {approach.id} is already a candidate")  # fmt: skip
        # On a problem that is not the approach's own, one nomination only (R5-24; a problem's ``full_evals`` and pool belong to its own students): a
        # candidate released as ``not_judged`` does not count, but two of them end it. What the student sees of its own candidates is all this reads.
        theirs = [c for c in existing if c.approach == approach.id]
        if problem.id != approach.problem and (len(theirs) >= 2 or any(not (c.id in released and c.verdict == "not_judged") for c in theirs)):  # fmt: skip
            raise Refusal("invalid", f"{approach.id} has been nominated on {problem.id} already: an approach gets one nomination on a problem that is not its own (a second only if the first was released as not_judged)")  # fmt: skip
        if (
            lab.lab.phase >= 2
        ):  # the commit must be covered by a passed review (C-31; spec Sec. 5.5.3): else the lab starts one and refuses, naming it, with nothing reserved
            if sub.checkers is None:
                raise Refusal(
                    "not_offered",
                    "this lab has no checkers, so nothing can be reviewed",
                )
            sub.checkers.require(approach, [arguments.commit], {"kind": "nomination", "requested_by": "lab_manager", "purpose": f"The commit nominated as a candidate of {approach.id}."})  # fmt: skip
        if lab.acceptance.delta is None:
            raise Refusal("invalid", "acceptance.delta is not measured yet, so a candidate cannot be judged or its score rounded")  # fmt: skip
        if len(existing) >= lab.budget.problem.full_evals:
            raise Refusal("full_evals_exhausted", f"{problem.id} has used its {lab.budget.problem.full_evals} full evaluations")  # fmt: skip
        k, template = lab.acceptance.seeds, lab.templates[approach.template]
        try:
            cases = read_case_set(sub.case_dir)
        except ValueError as error:
            raise Refusal("invalid", str(error)) from error
        seeds, overrides = (
            list(range(k)) * len(cases),
            [o for o in cases.values() for _ in range(k)],
        )  # one run per (case, seed), case-major
        refinement = (
            approach.refines is not None
        )  # the baseline's final hidden evaluation: no number, level or acceptance test (spec Sec. 5.5.4)
        mine = [
            c for c in existing if c.kind == "refinement" and c.approach == approach.id
        ]
        if refinement and mine and mine[0].commit != arguments.commit:  # one refined version for each approach; a ``not_judged`` one may be nominated again, the same commit once (the rule above)  # fmt: skip
            raise Refusal(
                "invalid", f"{approach.id} has nominated its refined version already"
            )
        number = (
            None if refinement else sum(c.kind == "candidate" for c in existing) + 1
        )  # ``number`` counts kind ``candidate`` only, so a refinement moves no later level
        candidate_id = f"C-{problem.id}-R{sum(c.kind == 'refinement' for c in existing) + 1}" if refinement else f"C-{problem.id}-{number:02d}"  # fmt: skip
        ref = self.reference(problem)
        arms = (
            (arguments.commit, approach.branch, approach.id),
            (ref.commit, ref.branch, ref.approach),
        )
        if ref.commit is None:
            raise Refusal(
                "invalid", f"{problem.id} has no baseline commit to compare against"
            )
        if refinement and arguments.commit == ref.commit:
            raise Refusal("invalid", f"commit {arguments.commit[:12]} is the problem's reference itself: a refinement is a different commit")  # fmt: skip
        # Both arms' jobs ask the walltime of the slower commit, so one reservation, the QOS, the charge and each job's request are one number (D-088).
        observed = max((o for c, _, _ in arms if (o := sub.observed_s(c, approach.template, approach.trial_steps))), default=None)  # fmt: skip
        _, total = sub.quote(
            template, approach.trial_steps, seeds, one_job=True, observed_s=observed
        )
        sub.check_budgets("full_eval", problem, None, 2 * total, 2 * len(seeds))
        sub.check_budgets("seed_rerun", problem, None, (2 + 2 * RERUNS_PER_ARM) * total, 0)  # the reruns the reservation allows: the project's budget only; the pool agents see charges the reserved size once (Q-BUDGET-2 (a))  # fmt: skip
        sub.reserve(
            candidate_id,
            2,
            sub.job_walltime(template, approach.trial_steps, len(seeds), observed),
        )  # one job per arm
        try:  # all or nothing: the arms' batches wait until all exist, then go to Slurm together (rule 6)
            self.reference(
                problem, publish=True
            )  # the gates passed: the current-best arm runs from the lab's branch
            # EXTENSION(Track A): add_batch copies the case inputs (src) into every run under the lab lock, so this call lasts
            # as long as the copies, which grow with the hidden inputs and which an agent can time; link them from one staged copy instead.
            made = [sub.add_batch("full_eval", template=approach.template, overrides=overrides, seeds=seeds, steps=approach.trial_steps, commit=commit, branch=branch, problem=problem.id, approach=arm_approach, src=sub.case_dir / "inputs", reservation=candidate_id, observed_s=observed) for commit, branch, arm_approach in arms]  # fmt: skip
            scored = [
                t for t in own if sub.state(t) in ("scored", "reviewed", "counted")
            ]
            by_score = sorted((t for t in scored if self.working_mean([t]) is not None), key=lambda t: self.working_mean([t]))  # fmt: skip
            candidate = Candidate(
                id=candidate_id, kind="refinement" if refinement else "candidate", problem=problem.id, number=number, nominated_at=utc_now(),
                level=None if refinement else candidate_level(lab.acceptance.alpha, number), commit=arguments.commit, approach=approach.id,
                trials=sorted(scored), best_trials=by_score[:1], review="passed" if lab.lab.phase >= 2 else "placeholder", challenger_runs=made[0], best_runs=made[1],
                compared_with=ref.source if lab.lab.phase >= 2 else None,
            )  # fmt: skip
            write_state_json(self.candidate_dir / problem.id / f"{candidate.id}.json", candidate)  # fmt: skip
        except BaseException:
            sub.release(
                candidate_id
            )  # cancels every run the reservation's batches hold, part-made arms included
            raise
        return {"candidate": candidate.id, "number": number, "level": candidate.level, "required_effect": lab.acceptance.delta, "status": "under_evaluation"}  # fmt: skip

    def current_best(self, problem: Problem) -> Candidate | None:
        """Return the best candidate the acceptance test accepted (first in the ranking), or ``None``: the baseline is then the best.

        The lab reads the verdict from the candidate record, which agents never see; the
        ranking is the one :meth:`ranked` applies.
        """
        released = {
            d.target
            for d in read_decisions(self.sub.decisions.path)
            if d.kind == "acceptance"
        }
        accepted = {
            c.id: c for c in self.candidates(problem.id)
            if c.verdict == "accepted" and (self.sub.lab.lab.phase < 2 or c.id in released)  # from phase 2 only a released verdict counts: the reference is dated by it
        }  # fmt: skip
        return next(
            (
                accepted[r["candidate"]]
                for r in self.ranked(problem.id)
                if r["candidate"] in accepted
            ),
            None,
        )

    def reference(
        self, problem: Problem, publish: bool = False, ablating: str | None = None
    ) -> Reference:
        """Return the problem's reference, derived and, from phase 2, published on the lab branch (spec Sec. 5.5.4, item 4).

        The newer, by decision-log position, of (a) the current best's commit, dated by its ``acceptance`` entry, and (b) the
        commit of the problem's newest ``reference_change`` decision whose source is not a pull request with a
        ``capability_rejected`` decision and whose commit holds no head of one (:meth:`~autoresearch.pulls.Pulls.blocked`: a rejected bug fix drops
        out, and so does every reference made on top of it, so the reference they replaced comes back); with
        neither, ``baseline_commit``. With ``ablating`` (an ablation's comparison, phase 3) it is instead the commit of that approach's newest accepted
        candidate, the full approach the ablation measures against, on the branch ``lab/ablation/<A>``; ``commit`` is ``None`` if it has none. Nothing is stored. With ``publish`` (from phase 2) the commit is pushed to the branch
        ``lab/reference/<P>`` of ``mirror.git`` and ``project-hidden/`` (a push of an unchanged ref does nothing); the callers that start an arm
        from the branch publish just before they do, and :meth:`step` publishes when it writes a ``reference_change``, so the arms always run the derived commit; at phase 1 the branch is the current best's approach branch, else ``main``.

        Returns
        -------
        Reference
            ``commit`` is ``None`` only if the problem has no ``baseline_commit`` and no best.
        """
        sub, best = self.sub, self.current_best(problem)
        decisions = read_decisions(sub.decisions.path)
        rejected = {d.target for d in decisions if d.kind == "capability_rejected"}
        changes = [d for d in decisions if d.kind == "reference_change" and d.target == problem.id and d.value["source"] not in rejected]  # fmt: skip
        blocked = (
            sub.pulls.blocked({d.value["commit"] for d in changes})
            if sub.pulls and changes
            else set()
        )  # a reference that holds a rejected pull request's code is no reference, whichever fix it was made for
        dated = [(d.seq, d.value["commit"], d.value["source"]) for d in changes if d.value["commit"] not in blocked]  # fmt: skip
        if best:
            dated.append((next((d.seq for d in decisions if d.kind == "acceptance" and d.target == best.id), 0), best.commit, best.id))  # fmt: skip
        _, commit, source = (
            max(dated) if dated else (0, problem.baseline_commit, "baseline")
        )
        by_id = {c.id: c for c in self.candidates(problem.id)}
        if ablating:  # an ablation runs against the full approach it ablates, not the current best (spec Sec. 2.3 ``ablation.max_rounds``)
            full = max((c for c in self.released_candidates() if c.problem == problem.id and c.approach == ablating and c.verdict == "accepted"), key=lambda c: c.number, default=None)  # fmt: skip
            commit, source = (full.commit, full.id) if full else (None, source)
        approach = by_id[source].approach if source in by_id else None
        if sub.lab.lab.phase < 2:
            return Reference(
                commit,
                sub.find(Approach, approach)[0].branch
                if approach
                else sub.lab.project.main_branch,
                source,
                approach,
            )
        branch = (
            f"lab/ablation/{ablating}" if ablating else f"lab/reference/{problem.id}"
        )
        if publish and commit is not None:
            for target in (sub.root / "mirror.git", sub.root / "project-hidden"):
                lab_git(sub.root / "project", "push", "--quiet", str(target), f"+{commit}:refs/heads/{branch}")  # fmt: skip
        return Reference(commit, branch, source, approach)

    def noise_grid(
        self, problem: str, runs: list[str] | None = None
    ) -> tuple[list[str], np.ndarray]:
        """Return the ``(cases, runs)`` grid of ``acceptance.primary_score`` of scored (``ok``) runs, with the sorted case names (C-47; spec Sec. 5.5.5).

        The runs are a problem's ``noise`` runs, or ``runs`` if given (``what_if`` puts the trials it is asked about in the same shape). The one place the
        grid is made: :meth:`noise_spread` and ``what_if``'s boundary rate (:func:`autoresearch.acceptance.boundary_rate`) both use it.

        Raises
        ------
        ValueError
            If fewer than 2 runs are scored, or they score different cases.
        """
        name, cells = self.sub.lab.acceptance.primary_score.name, []
        for t in (
            runs
            if runs is not None
            else sorted(
                t
                for t, r in self.sub.runs.items()
                if r.kind == "noise" and r.problem == problem
            )
        ):
            record = self.score(t)
            if record and record["status"] == "ok":
                cells.append(
                    {case: m[name] for case, m in record["cases"].items() if name in m}
                )
        if len(cells) < 2 or any(c.keys() != cells[0].keys() or not c for c in cells):
            raise ValueError(
                f"{problem} needs at least 2 scored {'noise ' if runs is None else ''}runs with the same cases, has {len(cells)}"
            )
        cases = sorted(cells[0])
        return cases, np.array([[c[case] for c in cells] for case in cases])

    def noise_spread(self, problem: str) -> tuple[dict[str, float], float]:
        """Return the seed-to-seed spread of a problem's baseline from its ``noise`` runs: the sample standard deviation over seeds of the log score, per case and overall (C-47; spec Sec. 5.5.5).

        Computed from the score records when asked (the margin of the automatic key finding), never stored: by
        :func:`autoresearch.acceptance.seed_spread` on the grid of :meth:`noise_grid`.

        Returns
        -------
        tuple of (dict, float)
            ``({case: sd}, overall sd)``, in natural-log units.

        Raises
        ------
        ValueError
            If fewer than 2 noise runs of the problem are scored, or they score different cases.
        """
        cases, grid = self.noise_grid(problem)
        per_case, overall = seed_spread(grid)
        return dict(zip(cases, per_case.tolist(), strict=True)), overall

    def under_review(self) -> set[str]:
        """Return the ``T-`` ids of results named as affected by a fault that an open, not withdrawn change proposal concerns (spec Sec. 5.5.7, item 1: the ``under_review`` tag).

        A proposal (``propose_change``) is open until the owner decides it; the fault report it belongs to names
        ``affected_results``: ``T-`` ids, candidates (their trials) and reports (their trials). A report that
        cites a tagged result cannot close (``FlowTools.record_verdict``) until the proposal is decided.
        """
        tagged: set[str] = set()
        for request, decision in self.sub.approvals():
            change = request.subject.change
            if decision is not None or "study" not in change or change["withdrawn"]:
                continue
            for name in self.sub.find(Request, request.subject.target)[0].fields[
                "affected_results"
            ]:
                if name.startswith("C-"):
                    tagged.update(
                        t for c in self.candidates() if c.id == name for t in c.trials
                    )
                elif name.startswith("RP-"):
                    tagged.update(self.sub.find(Report, name)[0].trial_ids)
                else:
                    tagged.add(name)
        return tagged

    def released(self, evaluated_at: str) -> datetime | None:
        """Return the release time R at which the verdict reached at ``evaluated_at`` is shown now, or ``None`` if it may not be shown yet (spec Sec. 2.3, ``evaluation.verdict_release_minutes``; Sec. 3.4).

        ``None`` (the default): at once, and R is now. A number ``m``: only once a release time has passed since
        ``evaluated_at``; release times are every ``m`` minutes from ``digest.time`` of ``digest.timezone``
        (Sec. 2.3), so no moment an agent sees shows when the hidden runs ended. R is then the latest release
        time not after now, the time the entry of the decision log is dated with (:meth:`step`).
        """
        minutes = self.sub.lab.evaluation.verdict_release_minutes
        if minutes is None:
            return self.sub.clock()
        digest, now = self.sub.lab.digest, self.sub.clock()
        local = now.astimezone(ZoneInfo(digest.timezone)).replace(hour=digest.time.hour, minute=digest.time.minute, second=0, microsecond=0)  # fmt: skip
        # The grid starts at the latest digest time, so it does not restart at local midnight; the day is
        # subtracted on the wall clock, so the digest time stays right across a daylight-saving change.
        if local > now:
            local -= timedelta(days=1)
        step = timedelta(minutes=minutes)
        last = local.astimezone(UTC) + step * (
            (now - local.astimezone(UTC)) // step
        )  # the latest release time not after now
        return last if datetime.fromisoformat(evaluated_at) <= last else None

    def step(self) -> None:
        """Move every candidate on: judge it, then release its verdict; called under the lab's lock, once a step.

        1. **Orphans:** a reservation whose nomination left no candidate record (a crash) is released.
        2. **Judge** each candidate that has no verdict yet (:meth:`judge`).
        3. **Release** each verdict that has none in the decision log when its release time has come
           (:meth:`released`): from phase 2, first set the candidate's ``gap_flag`` (g = ``rounded_full_score`` minus the working
           score ``working_mean(trials, log=True)``, above ``evaluation.overfit_gap``; never while that is null), then append the one ``acceptance`` decision ``{verdict, rounded_full_score}``
           (the only place the log learns of it; its ``at`` and its commit's dates are the release time R that :meth:`released` returned, spec Sec. 3.4) and give
           the reservation up (:meth:`Submission.release`); a verdict already in the log has its reservation given
           up again, which does nothing if it was (a crash between the two writes). From phase 2 an accepted candidate also gets ``key_finding``
           (spec Sec. 5.5.8, *mine*): true if its rounded score beats the best released accepted one before it by more than
           max(``delta``, ``acceptance.key_finding_se_multiple`` x the baseline's seed-noise sd x sqrt(2 / ``acceptance.seeds``)) (C-48); ``FlowTools.step_findings`` then writes the lab's finding.
        """
        sub = self.sub
        known = {c.id for c in self.candidates()}
        for (
            owner,
            held,
        ) in (
            sub.reservations.items()
        ):  # a crash left arms with no record; the lock rules out a live nomination
            if not held["released"] and owner not in known:
                sub.release(owner)
        decisions = read_decisions(sub.decisions.path)
        given = {d.target for d in decisions if d.kind == "acceptance"}
        adopted = {d.value["source"] for d in decisions if d.kind == "reference_change"}
        for c in self.candidates():
            if c.verdict is None:
                self.judge(c)
            if (
                c.verdict == "adopted"
                and c.id not in given
                and c.compared_with is not None
                and self.released(c.evaluated_at)
            ):  # spec Sec. 5.5.4, item 4: adopted only if the reference it was compared with is still the reference at its release
                if (
                    self.reference(self.sub.find(Problem, c.problem)[0]).source
                    != c.compared_with
                ):
                    c.verdict, c.not_judged_reason = (
                        "not_adopted",
                        "the reference changed while it was evaluated",
                    )
                    write_state_json(
                        self.candidate_dir / c.problem / f"{c.id}.json",
                        c,
                        overwrite=True,
                    )
            if (
                c.verdict is not None
                and c.id not in given
                and (release := self.released(c.evaluated_at))
            ):
                if (
                    sub.lab.lab.phase >= 2
                    and c.rounded_full_score is not None
                    and (gap := sub.lab.evaluation.overfit_gap) is not None
                    and (w := self.working_mean(c.trials, log=True)) is not None
                ):  # the gap flag (spec Sec. 5.5.2, item 2): released values only, g = full_rounded - w; ``Checkers.step`` starts the audit
                    c.gap_flag = c.rounded_full_score - w > gap
                    write_state_json(self.candidate_dir / c.problem / f"{c.id}.json", c, overwrite=True)  # fmt: skip
                if (
                    sub.lab.lab.phase >= 2
                    and c.verdict == "accepted"
                    and c.kind == "candidate"
                    and c.rounded_full_score is not None
                    and (delta := sub.lab.acceptance.delta) is not None
                ):  # the automatic key finding (spec Sec. 5.5.8): released values only, at the release time, never when the hidden runs end
                    try:
                        spread = self.noise_spread(c.problem)[1]
                    except (
                        ValueError
                    ):  # too few scored noise runs: the margin is delta alone
                        logger.warning(
                            "%s: no noise spread, so the key-finding margin is delta",
                            c.problem,
                        )
                        spread = 0.0
                    margin = max(
                        delta,
                        sub.lab.acceptance.key_finding_se_multiple
                        * spread
                        * math.sqrt(2 / sub.lab.acceptance.seeds),
                    )  # C-48: the standard error of the difference of two k-seed means
                    earlier = [x.rounded_full_score for x in self.candidates(c.problem) if x.kind == "candidate" and x.id in given and x.verdict == "accepted" and x.number < c.number]  # fmt: skip
                    c.key_finding = (
                        bool(earlier) and min(earlier) - c.rounded_full_score > margin
                    )
                    write_state_json(self.candidate_dir / c.problem / f"{c.id}.json", c, overwrite=True)  # fmt: skip
                append_decision(sub.decisions, kind="acceptance", by="lab_manager", target=c.id, at=utc_now(release.timestamp()), value={"verdict": c.verdict, "rounded_full_score": c.rounded_full_score})  # fmt: skip  # the entry and its commit are dated at the release time, never the wall clock (spec Sec. 3.4)
                given.add(c.id)
                # News for the student of the approach, which may have stopped to wait for it (D-085); at the release time, as the entry
                student = sub.find(Approach, c.approach)[0].student
                # ``not_judged`` has several causes, the lab's or the commit's, and none is shown (D-090); the text also goes to the professor's inbox and the owner; an event summary holds 200 characters
                retry = " The same commit may be nominated once more." if sum(x.commit == c.commit and x.approach == c.approach for x in self.candidates(c.problem)) < 2 else ""  # fmt: skip
                text = f". It ended without a judgment, from the lab or the commit; no agent is given the reason.{retry}" if c.verdict == "not_judged" else ""  # fmt: skip
                if (
                    c.kind == "refinement" and c.verdict != "not_judged"
                ):  # the baseline's tuned version: no acceptance test, it replaces the reference or not
                    text = {"adopted": ", so it is now the problem's reference", "not_adopted": ", so the reference stays" + (f" ({c.not_judged_reason})" if c.not_judged_reason else "")}[c.verdict]  # fmt: skip
                if (
                    c.kind == "candidate" and c.verdict in ("accepted", "rejected")
                ):  # D-221: a reason from values agents may see (delta, the level, the reference, the rounded mean log score, printed whole); never the statistic, the bound, an unrounded score or a hidden run id. The best arm is rerun in the candidate's batch (acceptance_test), and a rejection only means the bound did not clear delta
                    text = f" ({'shown' if c.verdict == 'accepted' else 'not shown'}: a gain above delta {sub.lab.acceptance.delta} over a rerun of {c.compared_with or 'the reference'} at level {c.level:.3g}; mean log score rounded to delta: {c.rounded_full_score})"  # fmt: skip
                emit(sub.events, "verdict.released", c.id, f"the verdict of {c.id}, your tuned baseline, is released: {c.verdict}{text}" if c.kind == "refinement" else f"the verdict of {c.id} is released: {c.verdict}{text}", data={"agent": student})  # fmt: skip
            if (
                c.id in given and c.verdict == "adopted" and c.id not in adopted
            ):  # an adopted refinement is the problem's reference from its release; also after a crash between the two writes
                append_decision(sub.decisions, kind="reference_change", by="lab_manager", target=c.problem, value={"commit": c.commit, "source": c.id})  # fmt: skip
                adopted.add(c.id)
                self.reference(
                    sub.find(Problem, c.problem)[0], publish=True
                )  # the branch moves with the decision, not at the next comparison
            if (
                c.id in given
            ):  # also after a crash between the two writes: a second release does nothing
                sub.release(c.id)

    def judge(self, c: Candidate) -> None:
        """Rerun failed hidden runs, end the test of a challenger that failed, or run the acceptance test once both arms are scored (spec Sec. 4, "Failed seeds in a candidate").

        Each arm holds one run per (case, seed). Failed or ``invalid`` runs are handled in this order:

        1. A **challenger** run that failed through its own code (``invalid``, or ``failed`` with
           ``nonzero_exit``, or ``walltime`` after it started) ends the test at once: the candidate is
           ``not_judged``, the other hidden runs are cancelled and nothing is rerun.
        2. Any other failed run (a lab fault, a refused submission, any run of the current best) gets one
           rerun: a new ``full_eval`` run with ``retry_of`` and the failed run's case, seed and commit; the
           pair is recorded in ``seed_reruns``. The rerun waits until every run of its arm has ended (its job
           has ended and its slot is free), then all the failed runs of the arm are made by one ``add_batch``
           call under the candidate's reservation: one job per arm, however many runs (they take turns), in
           the arm's slot, so it takes no slot of ``jobs.total_max`` that a student could see and costs the
           agents' counters nothing (Q-BUDGET-2 (a)). The reservation allows :data:`~autoresearch.submission.RERUNS_PER_ARM`
           such job per arm; a rerun beyond it makes the candidate ``not_judged``. A rerun made by another
           part of the lab is recorded, not repeated.
        3. A rerun that itself ended ``failed`` or ``invalid`` makes the candidate ``not_judged``.
        4. When every run of both arms, or its rerun, is scored, the two ``(cases, seeds)`` grids of
           ``acceptance.primary_score`` are tested with :func:`autoresearch.acceptance.acceptance_test` at
           the candidate's level and ``acceptance.delta``. Arms with unequal cases or seeds, or scores the
           rule refuses (Q-STAT-4: never judge with unequal counts), make it ``not_judged``.

        The verdict is kept in the candidate record with ``evaluated_at``; :meth:`step` releases it.
        """
        sub, lab = self.sub, self.sub.lab
        retried = {r.retry_of: t for t, r in sub.runs.items() if r.retry_of}
        rerun = {s.failed: s.retry for s in c.seed_reruns}
        ended = lambda run: sub.state(run) in ("failed", "invalid")  # noqa: E731
        arms, reason = {"challenger": c.challenger_runs, "best": c.best_runs}, None
        todo: dict[str, list[str]] = {"challenger": [], "best": []}
        for arm, runs in arms.items():
            for run in runs:
                started = (
                    sub.results.get(run) and sub.results[run].started_at
                ) is not None
                if run in rerun and ended(rerun[run]):
                    reason = f"seed rerun {rerun[run]} ended {sub.state(rerun[run])}"
                elif run not in rerun and ended(run):
                    own_code = sub.state(run) == "invalid" or sub.last[run].get("failure") == "nonzero_exit" or (sub.last[run].get("failure") == "walltime" and started)  # fmt: skip
                    if arm == "challenger" and own_code:
                        reason = f"{run} of the challenger ended {sub.state(run)} through its own code"
                    else:
                        todo[arm].append(run)
        changed = False
        for arm, failed in todo.items():
            fresh = [r for r in failed if r not in retried]
            if fresh and reason is None and all(sub.state(t) in TERMINAL | {"scored"} for t in arms[arm]):  # the arm's job has ended: its slot is free for the rerun  # fmt: skip
                first = sub.runs[fresh[0]]
                # The case as the failed run got it (``inputs.json``): re-parsing its ``key=value`` text could change it ("1e-3" -> 0.001).
                try:
                    made = sub.add_batch("full_eval", template=first.template, overrides=[json.loads((sub.root / "trials" / r / "inputs.json").read_text())["overrides"] for r in fresh], seeds=[sub.runs[r].seed for r in fresh], steps=first.steps, commit=first.commit, branch=first.branch, problem=first.problem, approach=first.approach, src=sub.case_dir / "inputs", retry_of=fresh, reservation=c.id, observed_s=first.observed_s)  # fmt: skip
                except ValueError as error:  # more reruns than the reservation made at the nomination allows
                    reason = f"no seed rerun left: {error}"
                else:
                    retried |= dict(zip(fresh, made, strict=True))
            for r in [r for r in failed if r in retried] if reason is None else []:
                c.seed_reruns.append(SeedRerun(failed=r, retry=retried[r]))
                changed = True
        if reason is None:
            effective = c.effective_runs()
            if all(sub.state(t) == "scored" for ts in effective.values() for t in ts):
                try:
                    new, best = (self.grid(ts) for ts in effective.values())
                    if (
                        c.kind == "refinement"
                    ):  # no acceptance test: adopted if its mean log score (Eq. (1)) is lower than the reference arm's (Q-PLAN-2 Q4 (a); R5-26)
                        if new.shape != best.shape or not all(
                            np.isfinite(g).all() and (g > 0).all() for g in (new, best)
                        ):
                            raise ValueError(
                                "the arms have unequal cases or seeds, or a score that is not finite and positive"
                            )
                        statistic = float(np.log(new).mean() - np.log(best).mean())
                        verdict = None
                    else:
                        verdict = acceptance_test(
                            new,
                            best,
                            lab.acceptance.delta,
                            lab.acceptance.alpha,
                            c.number,
                        )
                except ValueError as error:
                    reason = str(error)
                else:
                    if verdict is None:
                        c.verdict, c.statistic, c.test = ("adopted" if statistic < 0 else "not_adopted"), statistic, "mean_log_score"  # fmt: skip
                    else:
                        c.verdict = "accepted" if verdict.accepted else "rejected"
                        c.statistic, c.bound, c.test = (
                            verdict.statistic,
                            verdict.upper_bound,
                            "welch",
                        )
                    c.rule_commit = sub.provenance[
                        "config_commits"
                    ][
                        "lab_yaml"
                    ]  # the acceptance rule is in lab.yaml: the private repository's head, not its evaluator's version (D-185)
                    c.rounded_full_score = round_to(
                        float(np.log(new).mean()), lab.acceptance.delta
                    )
        if reason is not None:
            c.verdict, c.not_judged_reason = "not_judged", reason
            for run in [t for runs in arms.values() for r in runs for t in (r, rerun.get(r)) if t and sub.state(t) in CANCELLABLE and sub.state(t) != "submit_unknown"]:  # fmt: skip
                sub.apply_cancel(run)
        if c.verdict is not None:
            c.evaluated_at = utc_now(sub.clock().timestamp())
            emit(sub.events, "candidate.evaluated", c.id, f"{c.id} evaluated: {c.verdict}", data={"hidden": True})  # fmt: skip
        if changed or c.verdict is not None:
            write_state_json(self.candidate_dir / c.problem / f"{c.id}.json", c, overwrite=True)  # fmt: skip

    def grid(
        self, runs: list[str], records: dict[str, dict] | None = None
    ) -> np.ndarray:
        """Return one arm's ``(cases, seeds)`` grid of ``acceptance.primary_score``: a run's value is its mean over the cases of its score record; a run's case is its ``overrides`` (spec Sec. 3.4).

        Rows are in the order of the sorted overrides, columns in seed order; ragged arms are not
        rectangular and raise ``ValueError``, as does a run without a score record. ``records`` (run to score record) replaces
        the stored records, for the owner-only section's re-scored runs (``Investigator``).
        """
        cells: dict[tuple, dict[int, float]] = defaultdict(dict)
        name = self.sub.lab.acceptance.primary_score.name
        for t in runs:
            record = records.get(t) if records is not None else self.score(t, raw=True)
            values = [
                m[name] for m in (record or {}).get("cases", {}).values() if name in m
            ]
            if not values:
                raise ValueError(f"{t} has no score for {name}")
            cells[tuple(self.sub.runs[t].overrides)][self.sub.runs[t].seed] = sum(
                values
            ) / len(values)
        return np.array(
            [
                [cells[case][seed] for seed in sorted(cells[case])]
                for case in sorted(cells)
            ]
        )
