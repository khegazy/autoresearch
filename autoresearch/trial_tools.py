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

``nominate_candidate`` launches the candidate's two arms (the challenger and the current best, ``k``
seeds each) as hidden runs through the one submission path, :meth:`Submission.add_batch`.
:meth:`TrialTools.step` reruns a failed hidden seed once (Sec. 4, "Failed seeds in a candidate").
"""

from __future__ import annotations

import json
import logging
from typing import Any

from pydantic import Field

from autoresearch.acceptance import candidate_level
from autoresearch.lab_tools import NoArguments, Refusal, Tool
from autoresearch.proxy import Agent
from autoresearch.records import (
    Approach,
    Candidate,
    Commit,
    Problem,
    Report,
    SeedRerun,
    Strict,
    current_mark,
    ident,
    list_records,
    read_decisions,
    write_state_json,
)
from autoresearch.scorer import read_file
from autoresearch.scoring import VISIBLE_KINDS, agent_view
from autoresearch.show import show
from autoresearch.submission import PoolSize, Submission, walltime_s
from autoresearch.trial import utc_now

logger = logging.getLogger(__name__)

STDERR_LINES, STDERR_BYTES = (
    50,
    8192,
)  # spec Sec. 4.2: the tail of stderr.log shown to agents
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
        self.candidate_dir = sub.state_dir / "candidates"

    def tools(self) -> list[Tool]:
        """Return the tools of this class (all Phase 1) for :func:`autoresearch.lab_tools.make_handler`."""
        return [
            Tool("get_trial", ALL_ROLES, 1, GetTrial, self.get_trial),
            Tool("leaderboard", ALL_ROLES, 1, LeaderboardArguments, self.leaderboard),
            Tool("read_rules", ALL_ROLES, 1, NoArguments, self.read_rules),
            Tool("nominate_candidate", frozenset({"student"}), 1, NominateCandidate, self.nominate_candidate),
        ]  # fmt: skip

    # ------------------------------------------------------------------------------- reads

    def score(self, trial: str) -> dict[str, Any] | None:
        """Return the score record of a trial that an agent may see, or ``None``.

        The record of the latest evaluator version, preferring an ``ok`` or ``invalid`` one to a
        ``failed`` one (a ``failed`` record never replaces them, D-028). It passes
        :func:`autoresearch.scoring.agent_view`, so a hidden run's record never comes out.
        """
        run = self.sub.runs.get(trial)
        found = []
        for path in sorted(
            (self.sub.state_dir / "runs" / trial / "scores").glob("*.json")
        ):
            if run is not None and (
                record := agent_view(run.kind, json.loads(path.read_text()))
            ):
                found.append(record)
        return max(
            found, key=lambda r: (r["status"] != "failed", r["scored_at"]), default=None
        )

    def working_mean(self, trials: list[str]) -> float | None:
        """Return the mean over trials of the mean over cases of ``acceptance.primary_score``, or ``None`` if no trial has one (the working score, shown unrounded: it is a visible-server number)."""
        name, means = self.sub.lab.acceptance.primary_score.name, []
        for trial in trials:
            record = self.score(trial)
            values = [
                c[name] for c in (record or {}).get("cases", {}).values() if name in c
            ]
            if record and record["status"] == "ok" and values:
                means.append(sum(values) / len(values))
        return sum(means) / len(means) if means else None

    def get_trial(self, agent: Agent, arguments: GetTrial) -> dict[str, Any]:
        """Return a trial of the visible server: state, run record, result, working scores, the last line of its training log and the tail of its error output.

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
            "result": result.model_dump(mode="json") if result else None, "score": self.score(run.trial), **tail,
        }  # fmt: skip

    def candidates(self, problem: str | None = None) -> list[Candidate]:
        """Read every candidate record (of one problem), in number order. Lab-only: no tool returns one as it is."""
        pattern = f"{problem or '*'}/C-*.json"
        return sorted(
            (
                Candidate.model_validate_json(p.read_bytes())
                for p in self.candidate_dir.glob(pattern)
            ),
            key=lambda c: (c.problem, c.number),
        )

    def ranked(self, problem: str) -> list[dict[str, Any]]:
        """Return a problem's candidates as an agent may see them, best first (R-VIEW, spec Sec. 3.4 and 5.2).

        Each entry has the candidate id, its approach, its ``status`` (``under_evaluation``, or
        the released verdict, ``not_judged`` included and without a reason), its full-evaluation
        score rounded to ``acceptance.delta`` (``None`` while under evaluation), the working mean
        of its trials, the marks of the reports that name it, and its ``rank``. Order follows
        ``ranking.keys``; candidates equal on every key share a rank (a tie within a delta bin).
        The keys themselves are not returned.
        """
        decisions, delta = (
            read_decisions(self.sub.decisions.path),
            self.sub.lab.acceptance.delta,
        )
        released = {d.target: d.value for d in decisions if d.kind == "acceptance"}
        reports = list_records(self.sub.notebook, Report)
        rows = []
        for c in self.candidates(problem):
            shown = released.get(c.id)
            score = shown["rounded_full_score"] if shown else None
            rows.append({
                "candidate": c.id, "approach": c.approach,
                "status": shown["verdict"] if shown else "under_evaluation",
                "full_rounded": round_to(score, delta) if score is not None and delta else None,
                "working_mean": self.working_mean(c.trials),
                "marks": {r.id: m.value for r in reports if c.id in r.candidates and (m := current_mark(decisions, r.id))},
                "_nominated_at": c.nominated_at,
            })  # fmt: skip

        def key(row: dict[str, Any]) -> tuple:
            return tuple(
                row["_nominated_at"]
                if k == "nominated_at"
                else (row[k] is None, row[k] or 0.0)
                for k in self.sub.lab.ranking.keys
            )

        rows.sort(key=key)
        keys = [key(row) for row in rows]
        for row, k in zip(rows, keys, strict=True):
            row["rank"] = keys.index(k) + 1
            del row["_nominated_at"]
        return rows

    def leaderboard(
        self, agent: Agent, arguments: LeaderboardArguments
    ) -> dict[str, Any]:
        """Return a problem's candidates in rank order, scores rounded to multiples of delta, with verdicts only once released (spec Sec. 5.2, R-VIEW)."""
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
        """Return the acceptance rule's text, ``acceptance.*``, the budgets that concern the caller and the allowances left.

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
        the commit is not already a candidate; Phase 1's placeholder review (a later phase needs a
        passed review range, not built yet); ``acceptance.delta`` is set; ``budget.problem.full_evals``
        is not used up; the problem pool and the site's budget cover ``2k`` hidden trials, charged
        at their reserved size. Then the challenger and the current best (the best accepted
        candidate, else the problem's baseline commit) each run ``acceptance.seeds`` seeds as
        ``full_eval`` runs on the hidden server, with the hidden case inputs of
        ``<private>/hidden/<case_set>``, and the candidate record is written. The two arms' jobs hold a
        reservation (:meth:`Submission.reserve`) and go to Slurm together. No run id comes back.

        Returns
        -------
        dict
            ``{candidate, number, level, required_effect, status: "under_evaluation"}``.

        Raises
        ------
        Refusal
            ``not_found``, ``approach_not_agreed``, ``paused``, ``invalid``, ``not_offered``,
            ``full_evals_exhausted``, ``budget_problem`` or ``budget_site``.
        """
        sub, lab = self.sub, self.sub.lab
        approach, _ = sub.find(Approach, arguments.approach)
        if approach.student != agent.lab_id:
            raise Refusal("not_found", f"no approach {arguments.approach}")
        if approach.status not in ("agreed", "student_choice_stands"):
            raise Refusal("approach_not_agreed", f"{approach.id} is {approach.status}; the postdoc has to agree to it first")  # fmt: skip
        if sub.agent_state(agent.lab_id) == "paused":
            raise Refusal("paused", "you are paused; wait for the lab to resume you")
        own = [t for t, r in sub.runs.items() if r.kind == "agent" and r.approach == approach.id and r.commit == arguments.commit]  # fmt: skip
        if not own:
            raise Refusal("invalid", f"no trial of {approach.id} ran commit {arguments.commit[:12]}; submit one at that commit first")  # fmt: skip
        problem, _ = sub.find(Problem, approach.problem)
        existing = self.candidates(problem.id)
        if any(
            c.commit == arguments.commit and c.approach == approach.id for c in existing
        ):
            raise Refusal("invalid", f"commit {arguments.commit[:12]} of {approach.id} is already a candidate")  # fmt: skip
        if (
            lab.lab.phase >= 2
        ):  # EXTENSION (Phase 2): the commit must lie in a passed review range (C-31)
            raise Refusal("not_offered", "candidates need a passed review range from phase 2; that check is not built yet")  # fmt: skip
        if lab.acceptance.delta is None:
            raise Refusal("invalid", "acceptance.delta is not measured yet, so a candidate cannot be judged or its score rounded")  # fmt: skip
        if len(existing) >= lab.budget.problem.full_evals:
            raise Refusal("full_evals_exhausted", f"{problem.id} has used its {lab.budget.problem.full_evals} full evaluations")  # fmt: skip
        k, template = lab.acceptance.seeds, lab.templates[approach.template]
        per_trial, total = sub.quote(template, approach.trial_steps, list(range(k)))
        sub.check_budgets("full_eval", problem, None, 2 * total, 2 * k)
        number = len(existing) + 1
        candidate_id = f"C-{problem.id}-{number:02d}"
        best = self.current_best(problem)
        arms = (
            (arguments.commit, approach.branch, approach.id),
            (
                best.commit if best else problem.baseline_commit,
                sub.find(Approach, best.approach)[0].branch
                if best
                else lab.project.main_branch,
                best.approach if best else None,
            ),
        )
        if arms[1][0] is None:
            raise Refusal(
                "invalid", f"{problem.id} has no baseline commit to compare against"
            )
        cases = sub.state_dir.parent / "hidden" / lab.project.case_set
        sub.reserve(candidate_id, 2 * len(per_trial), walltime_s(template, approach.trial_steps))  # fmt: skip
        try:  # all or nothing: the arms' batches wait until all exist, then go to Slurm together (rule 6)
            # EXTENSION(Track A): add_batch copies the hidden case folder (src) under the lab lock, so this call lasts
            # as long as the copy, which grows with the hidden cases and which an agent can time; copy outside the lock or link.
            made = [sub.add_batch("full_eval", template=approach.template, overrides={}, seeds=list(range(k)), steps=approach.trial_steps, commit=commit, branch=branch, problem=problem.id, approach=arm_approach, src=cases, reservation=candidate_id) for commit, branch, arm_approach in arms]  # fmt: skip
            scored = [
                t for t in own if sub.state(t) in ("scored", "reviewed", "counted")
            ]
            by_score = sorted((t for t in scored if self.working_mean([t]) is not None), key=lambda t: self.working_mean([t]))  # fmt: skip
            candidate = Candidate(
                id=candidate_id, problem=problem.id, number=number, nominated_at=utc_now(),
                level=candidate_level(lab.acceptance.alpha, number), commit=arguments.commit, approach=approach.id,
                trials=sorted(scored), best_trials=by_score[:1], review="placeholder", challenger_runs=made[0], best_runs=made[1],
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
        accepted = {
            c.id: c for c in self.candidates(problem.id) if c.verdict == "accepted"
        }
        return next(
            (
                accepted[r["candidate"]]
                for r in self.ranked(problem.id)
                if r["candidate"] in accepted
            ),
            None,
        )

    def step(self) -> None:
        """Rerun each failed hidden seed of a candidate once; a seed that fails twice makes the candidate ``not_judged`` (Sec. 4).

        A failed or invalid run of a candidate's arms with no retry gets a new ``full_eval`` run with
        ``retry_of``, one seed, the same commit and inputs; the pair is recorded in ``seed_reruns``. A
        retry made by another part of the lab (the automatic retries of lab faults) is recorded, not
        repeated. If a retry itself ended ``failed`` or ``invalid``, the candidate is ``not_judged``:
        it cannot be accepted, and the reason stays in the lab (``not_judged_reason``). Called under the
        lab's lock, once a step.
        """
        sub, retried = (
            self.sub,
            {r.retry_of: t for t, r in self.sub.runs.items() if r.retry_of},
        )
        known = {c.id for c in self.candidates()}
        for (
            owner,
            held,
        ) in (
            sub.reservations.items()
        ):  # a crash left arms with no record; the lock rules out a live nomination
            if not held["released"] and owner not in known:
                sub.release(owner)
        for c in (c for c in self.candidates() if c.verdict is None):
            reruns, changed = list(c.seed_reruns), False
            ended = lambda run: sub.state(run) in ("failed", "invalid")  # noqa: E731
            for run in [
                r
                for r in c.challenger_runs + c.best_runs + [s.retry for s in reruns]
                if ended(r)
            ]:
                if run in {s.retry for s in reruns}:
                    c.verdict, c.not_judged_reason, changed = "not_judged", f"seed rerun {run} ended {sub.state(run)}", True  # fmt: skip
                elif run not in {s.failed for s in reruns}:
                    r = sub.runs[run]
                    retry = retried.get(run) or sub.add_batch("full_eval", template=r.template, overrides={}, seeds=[r.seed], steps=r.steps, commit=r.commit, branch=r.branch, problem=r.problem, approach=r.approach, src=self.sub.state_dir.parent / "hidden" / sub.lab.project.case_set, retry_of=[run])[0]  # fmt: skip
                    c.seed_reruns.append(SeedRerun(failed=run, retry=retry))
                    changed = True
            if changed:
                write_state_json(
                    self.candidate_dir / c.problem / f"{c.id}.json", c, overwrite=True
                )
