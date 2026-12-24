"""The investigator's flow, the what-if tool and the owner-only section (spec Sec. 5.5.7; phase2 Sec. 2.6 and Sec. 4, package G; Q-TRUST-6 (c)).

A fault in how the lab judges results goes this way (Plan L976-1005; spec Sec. 5.5.7, item 1):

1. ``report_fault`` (a student or the postdoc) opens a ``fault`` request and, with a patch, keeps the diff of the evaluator.
2. ``request_study`` (postdoc) starts an investigator (:meth:`autoresearch.checkers.Checkers.assign`); ``reply_request(dissent)`` records disagreement.
3. The investigator calls ``what_if`` and ``submit_investigation`` (:mod:`autoresearch.checkers`).
4. ``propose_change`` (postdoc) files the approval request, also to withdraw; while it is open the results the fault names are ``under_review``.
5. The owner decides. A ``hidden_patch_run`` the owner approves is scored by the lab alone (:meth:`Investigator.step`); the results go to
   :func:`owner_section` and nowhere an agent reads.

The what-if tool shows an investigator only what R-VIEW allows: values of visible trials, boundary rates, and for candidates the count
``owner_only`` of the ids it named, which depends on the argument alone.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import tempfile
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from autoresearch import scoring
from autoresearch.acceptance import acceptance_test, boundary_rate
from autoresearch.checkers import Checkers
from autoresearch.flow_tools import FlowTools
from autoresearch.git_fetch import lab_git
from autoresearch.lab_tools import Refusal, Tool
from autoresearch.pings import emit
from autoresearch.proxy import Agent
from autoresearch.records import (
    EVALUATION_CHANGES,
    ApprovalRequest,
    Investigation,
    Meeting,
    Report,
    Request,
    Strict,
    Subject,
    WhatIfJob,
    append_decision,
    ident,
    next_state_id,
    record_sha256,
    write_state_json,
)
from autoresearch.scoring import agent_view
from autoresearch.submission import DELTA_MIN
from autoresearch.trial import utc_now, write_durable
from autoresearch.trial_tools import TrialTools

MAX_PATCH_BYTES = 64 * 1024  # spec Sec. 5.2, ``report_fault``
MAX_WHAT_IF_TRIALS = 20  # trials one ``what_if(patch)`` call scores: the scorer is one process, and each unit may take ``scorer_timeout_minutes`` (my choice, decision D-140)
TEXT_MAX = 4000  # characters of a proposal, a reason or a suspected fault
HIDDEN_KINDS = (
    "full_eval",
    "locked_test",
)  # runs whose outputs are kept and that a patched hidden scoring re-scores


class RuleParameters(Strict):
    """Acceptance-rule parameters (spec Sec. 2.3, ``acceptance``): any left out keep the lab's current value."""

    delta: float | None = Field(
        None,
        ge=DELTA_MIN,
        description="Smallest improvement that counts, natural-log units.",
    )
    alpha: float | None = Field(
        None,
        gt=0,
        lt=1,
        description="False-acceptance rate over all candidates of a problem.",
    )
    seeds: int | None = Field(None, ge=2, description="Seeds per arm.")


class Proposal(Strict):
    """The change a study is asked to test."""

    text: str = Field(min_length=1, max_length=TEXT_MAX)
    parameters: RuleParameters | None = None


class ReportFault(Strict):
    """Report a suspected fault in how the lab evaluates results; the postdoc may then ask for a study."""

    suspected_fault: str = Field(min_length=1, max_length=TEXT_MAX, description="What you think is wrong with the evaluation. Results only as placeholders such as {{T-000123:rel_l2}}.")  # fmt: skip
    evidence: list[str] = Field(min_length=1, max_length=20, description="Ids of trials and records that show it.")  # fmt: skip
    affected_results: list[str] = Field(min_length=1, max_length=50, description="Ids (T-, C-P- or RP-) of the results the fault would change; all of one problem.")  # fmt: skip
    patch: str | None = Field(None, description="A unified diff against the working evaluator at its pinned commit, at most 64 KiB, touching only files below the evaluator's folder.")  # fmt: skip


class RequestStudy(Strict):
    """Start an investigator on a fault request (one open study per problem)."""

    fault: ident("R")
    proposal: Proposal
    reasons: str = Field(min_length=1, max_length=TEXT_MAX)
    meeting: ident("M") | None = Field(None, description="Optional until phase 3: the meeting that discussed the fault.")  # fmt: skip


class ProposeChange(Strict):
    """File the owner's approval request for a submitted study, with your own case; or withdraw it (the report still reaches the owner)."""

    study: ident("IV")
    type: Literal["criteria_change", "evaluation_change", "ranking_change"]
    case: str = Field(min_length=1, description="Your own case; it may answer the study and cannot alter it. Results only as placeholders.")  # fmt: skip
    withdraw: bool = False


class WhatIf(Strict):
    """Test an acceptance-rule change on visible trials and noise runs, or collect a patched run (`run` alone); for candidates you learn only a count."""

    parameters: RuleParameters | None = Field(None, description="The rule to test; default the study's proposal.")  # fmt: skip
    trials: list[ident("T")] = Field(
        default_factory=list, max_length=MAX_WHAT_IF_TRIALS
    )
    candidates: list[str] = Field(default_factory=list, max_length=50)
    patch: bool = Field(False, description="Score `trials` with the fault report's patch; returns a WI id at once.")  # fmt: skip
    hidden: bool = Field(False, description="With `patch`: ask the owner to run the patch on hidden cases. You learn only the owner's decision.")  # fmt: skip
    run: str | None = Field(None, max_length=32, description="A WI id alone: its results once released.")  # fmt: skip


class Investigator:
    """The tools ``report_fault``, ``request_study``, ``propose_change`` and ``what_if``, and the lab's side of a patched scoring.

    Parameters
    ----------
    flow : FlowTools
        Requests, approvals and the text checks; its ``sub`` and ``trials`` are the lab's.
    checkers : Checkers
        Starts the investigator (:meth:`~autoresearch.checkers.Checkers.assign`) and holds its named candidates.
    """

    def __init__(self, flow: FlowTools, checkers: Checkers) -> None:
        self.flow, self.checkers, self.sub, self.trials = (
            flow,
            checkers,
            flow.sub,
            flow.trials,
        )

    def tools(self) -> list[Tool]:
        """Return the four tools for :func:`autoresearch.lab_tools.make_handler` (from phase 2)."""
        s, p, i = (
            frozenset({"student"}),
            frozenset({"postdoc"}),
            frozenset({"investigator"}),
        )
        return [
            Tool("report_fault", s | p, 2, ReportFault, self.report_fault),
            Tool("request_study", p, 2, RequestStudy, self.request_study),
            Tool("propose_change", p, 2, ProposeChange, self.propose_change),
            Tool("what_if", i, 2, WhatIf, self.what_if),
        ]

    # ------------------------------------------------------------------------------ flow

    def declined(self) -> list[Request]:
        """Return the fault requests whose change request the owner declined (rejected or sent back); a withdrawn proposal is not declined."""
        return [
            self.sub.find(Request, approval.subject.target)[0]
            for approval, decision in self.sub.approvals()
            if decision is not None
            and decision.value in ("reject", "send_back")
            and "study" in approval.subject.change
            and not approval.subject.change["withdrawn"]
        ]

    def rev(self, ref: str) -> str:
        """Return git's id of ``ref`` in the private repository: a commit (``HEAD``) or a tree (``<commit>:evaluator``)."""
        return lab_git(self.sub.state_dir.parent, "rev-parse", ref)

    def report_fault(self, agent: Agent, a: ReportFault) -> dict[str, Any]:
        """Open a `fault` request for the postdoc (the one route to an evaluation change), with the patch kept if there is one.

        Refused: an id that names no visible result or record, affected results of more than one problem, a student without an allocation on the
        problem, a patch that is not a plain text edit of files below the evaluator's folder or does not apply (``git apply`` on an export
        of the working evaluator), and a repeat of a declined proposal (it shares an affected result with a fault request of the problem whose
        change request was declined, and its evidence names no id that request's evidence did not; spec Sec. 5.5.7, item 2).
        """
        sub, flow = self.sub, self.flow
        for name in (*a.evidence, *a.affected_results):
            if not flow.names(name):
                raise Refusal("not_found", f"no result or record {name}")
        problems = set()
        for name in a.affected_results:
            if name.startswith("T-"):
                problems.add(sub.runs[name].problem)
            elif name.startswith("C-P-"):
                problems.add(re.match(r"C-(P-[0-9]+)-", name).group(1))
            elif name.startswith("RP-"):
                problems.add(sub.find(Report, name)[0].problem)
            else:
                raise Refusal(
                    "invalid",
                    f"{name} is not a trial, candidate or report; affected_results names those",
                )
        if len(problems) != 1:
            raise Refusal("invalid", "affected_results must all belong to one problem")
        (problem,) = problems
        if agent.role == "student" and agent.lab_id not in sub.allocations(problem):
            raise Refusal("role", f"you have no allocation on {problem}")
        if digits := flow.typed_digits(a.suspected_fault):
            raise Refusal("invalid", f"write results as placeholders such as {{{{T-000123:rel_l2}}}}; {digits[0]!r} is a digit outside one")  # fmt: skip
        for old in self.declined():
            if old.problem == problem and set(a.affected_results) & set(old.fields["affected_results"]) and not set(a.evidence) - set(old.fields["evidence"]):  # fmt: skip
                raise Refusal("invalid", f"{old.id} asked for a change to results you name, and the owner declined it; new evidence needs an id that {old.id}'s evidence did not name")  # fmt: skip
        fields: dict[str, Any] = {"suspected_fault": a.suspected_fault, "evidence": a.evidence, "affected_results": a.affected_results, "patch_sha256": None}  # fmt: skip
        body = a.suspected_fault
        if a.patch is not None:
            evaluator = sub.lab.project.working_evaluator
            if len(a.patch.encode()) > MAX_PATCH_BYTES:
                raise Refusal("too_long", f"a patch is at most {MAX_PATCH_BYTES} bytes")
            with tempfile.TemporaryDirectory(dir=sub.root) as scratch:
                (Path(scratch) / "patch.diff").write_text(a.patch)
                try:  # the check is the scorer's own staging: export, then ``git apply`` (Sec. 5.5.7, item 5)
                    scoring.stage_evaluator(
                        sub.root / "project",
                        evaluator.commit,
                        Path(scratch) / "export",
                        None,
                        (Path(scratch) / "patch.diff", evaluator.scope),
                    )
                except (
                    RuntimeError,
                    ValueError,
                ) as error:  # not a plain edit of the evaluator's files, or does not apply
                    raise Refusal(
                        "invalid",
                        f"the patch is refused ({evaluator.scope} only, plain text edits) or does not apply to {evaluator.path}'s commit: {str(error)[:200]}",
                    ) from None
            fields["patch_sha256"] = hashlib.sha256(a.patch.encode()).hexdigest()
            (sub.state_dir / "patches").mkdir(mode=0o700, exist_ok=True)
            write_durable(
                sub.state_dir / "patches" / f"{fields['patch_sha256']}.diff", a.patch
            )
            body += f"\n\nPatch (sha256 {fields['patch_sha256']}):\n\n```diff\n{a.patch}\n```"
        request = flow.open_request(
            agent, "fault", problem, fields, [], a.suspected_fault, body
        )
        return {"request": request.id}

    def open_study(self, problem: str) -> str | None:
        """Return the id of the problem's open study (an investigator whose record is not yet written), or ``None``."""
        agents = self.sub.state_dir / "agents"
        for folder in sorted(agents.glob("investigator-*")) if agents.exists() else ():
            assignment = self.checkers.assignment(folder.name)
            if (
                assignment
                and assignment.problem == problem
                and self.checkers.written(folder.name) is None
            ):
                return folder.name
        return None

    def request_study(self, agent: Agent, a: RequestStudy) -> dict[str, Any]:
        """Start an investigator on a fault request; one study is open per problem at a time."""
        sub = self.sub
        fault, _ = sub.find(Request, a.fault)
        if fault.reason != "fault":
            raise Refusal("invalid", f"{fault.id} is not a fault request")
        if (open_ := self.open_study(fault.problem)) is not None:
            raise Refusal(
                "duplicate_open",
                f"{fault.problem} has an open study already ({open_.removeprefix('investigator-')})",
            )
        if a.meeting is not None:
            sub.find(Meeting, a.meeting)
        detail = {"proposal": a.proposal.text, "parameters": a.proposal.parameters and a.proposal.parameters.model_dump(exclude_none=True), "reasons": a.reasons, "author": "postdoc", "meeting": a.meeting}  # fmt: skip
        inputs = [
            fault.id,
            *dict.fromkeys(
                n
                for n in (*fault.fields["evidence"], *fault.fields["affected_results"])
                if not n.startswith("C-")
            ),
        ]
        investigator = self.checkers.assign(
            "investigator",
            target=fault.id,
            kind="fault",
            inputs=inputs,
            problem=fault.problem,
            detail=detail,
        )
        return {"study": investigator.removeprefix("investigator-")}

    def propose_change(self, agent: Agent, a: ProposeChange) -> dict[str, Any]:
        """File the owner's approval request for a submitted study (one per study), with the report attached and your case as the note; `withdraw` files it marked withdrawn."""
        sub = self.sub
        study, _ = sub.find(Investigation, a.study)
        if any(r.subject.change.get("study") == study.id for r, _ in sub.approvals()):
            raise Refusal("invalid", f"{study.id} has a change request already")
        if len(a.case) > sub.lab.communication.message_max_chars:
            raise Refusal(
                "too_long",
                f"your case is at most {sub.lab.communication.message_max_chars} characters",
            )
        if digits := self.flow.typed_digits(a.case):
            raise Refusal("invalid", f"write results as placeholders such as {{{{T-000123:rel_l2}}}}; {digits[0]!r} is a digit outside one")  # fmt: skip
        fault, body = sub.find(Request, study.fault)
        parameters = self.checkers.assignment(f"investigator-{study.id}").detail.get(
            "parameters"
        )
        change = {
            "proposal": study.proposal,
            "parameters": json.dumps(parameters, sort_keys=True),
            "study": study.id,
            "withdrawn": a.withdraw,
        }
        made = self.flow.ask_approval(
            agent,
            Subject(
                type=a.type,
                target=fault.id,
                base=record_sha256(fault, body),
                change=change,
            ),
            a.case,
        )
        return {"approval": made["approval"]}

    # ---------------------------------------------------------------------------- what-if

    def what_if(self, agent: Agent, a: WhatIf) -> dict[str, Any]:
        """Test the rule under other parameters on visible trials and the noise runs, or score visible trials with the fault's patch; ``against_noise_runs`` tests your trials as one arm against the noise runs, so it is not a candidate's verdict.

        Returns, for visible trials, their scores and whether the rule would accept them as one arm against as many noise runs (``against_noise_runs``),
        under the current and the given parameters; the boundary rates of both (the rule's level when the second arm is better by exactly ``delta``,
        which does not depend on ``delta``), each with the ``comparisons`` it is the share of and the ``untestable_pairs`` left out: a pair of
        noise groups in which neither arm varies from seed to seed cannot be tested, and when every pair is untestable the rate is ``None`` and
        ``not_computed`` says why; ``proposed_rate_at_current_delta`` (the share of comparisons the proposed rule accepts when the
        change truly improves by exactly the current ``delta``: above ``boundary_rate.current`` the proposal makes acceptance easier, below
        it harder; ``None`` when no pair could be tested); and ``owner_only``, how many distinct existing candidates you named (that count
        depends on the names alone, so no number of calls tells you a hidden score or when a hidden run ended).
        """
        sub, trials = self.sub, self.trials
        assignment = self.checkers.assignment(agent.lab_id)
        if assignment is None:
            raise Refusal("not_found", "you have no assignment")
        if a.run is not None:
            if a.parameters or a.trials or a.candidates or a.patch or a.hidden:
                raise Refusal("invalid", "`run` goes alone")
            return self.collect(agent.lab_id, a.run)
        if a.hidden and not a.patch:
            raise Refusal(
                "invalid", "`hidden` asks the owner to run the patch: give `patch` too"
            )
        problem = assignment.problem
        current = sub.lab.acceptance.model_dump(include={"delta", "alpha", "seeds"})
        asked = (
            RuleParameters(**(assignment.detail.get("parameters") or {}))
            if a.parameters is None
            else a.parameters
        )
        proposed = {**current, **asked.model_dump(exclude_none=True)}
        if None in (*current.values(), *proposed.values()):
            raise Refusal(
                "invalid",
                "acceptance.delta is not set yet (it is measured from the noise runs)",
            )
        existing = {c.id for c in trials.candidates()}
        known = existing & set(a.candidates)
        out: dict[str, Any] = {
            "owner_only": len(known)
        }  # the argument alone: no hidden state and no time
        self.checkers.named(
            agent.lab_id, known
        )  # kept for the study's ``owner_only_candidates``
        try:
            cases, noise = trials.noise_grid(problem)
            rates = {name: boundary_rate(noise, p["delta"], p["alpha"], p["seeds"]) for name, p in (("current", current), ("proposed", proposed))}  # fmt: skip
            out["proposed_rate_at_current_delta"] = boundary_rate(noise, proposed["delta"], proposed["alpha"], proposed["seeds"], shift=current["delta"])[0]  # fmt: skip
        except ValueError as error:
            raise Refusal("invalid", str(error)) from None
        # ``not_computed`` only when pairs were skipped and none tested: ``boundary_rate(..., max_pairs=0)`` is (None, 0, 0), a call this one never makes
        out["boundary_rate"] = {name: dict(zip(("rate", "comparisons", "untestable_pairs"), r, strict=True)) | ({"not_computed": "no rate: no pair of noise runs varies from seed to seed in either arm"} if r[2] and not r[1] else {}) for name, r in rates.items()}  # fmt: skip
        for t in a.trials:
            if not self.flow.names(t):
                raise Refusal("not_found", f"no trial {t}")
        out["trials"] = [{"trial": t, "score": (r := trials.score(t)) and {"status": r["status"], "cases": r["cases"]}} for t in a.trials]  # fmt: skip
        if len(a.trials) >= 2:
            try:
                arm_cases, arm = trials.noise_grid(problem, a.trials)
                if arm_cases != cases or arm.shape[1] > noise.shape[1]:
                    raise ValueError(
                        "the trials score other cases than the noise runs, or there are more trials than noise runs"
                    )
                outcome = {name: acceptance_test(arm, noise[:, : arm.shape[1]], p["delta"], p["alpha"], 1) for name, p in (("current", current), ("proposed", proposed))}  # fmt: skip
                out["against_noise_runs"] = {name: {"accepted": v.accepted, "statistic": v.statistic, "upper_bound": v.upper_bound} for name, v in outcome.items()}  # fmt: skip
            except ValueError as error:
                out["against_noise_runs"] = {"not_computed": str(error)}
        if a.patch:
            fault, _ = sub.find(Request, assignment.target)
            sha = fault.fields.get("patch_sha256")
            if sha is None:
                raise Refusal("invalid", f"{fault.id} has no patch")
            if a.trials:
                if any(
                    r is None or r["status"] != "ok"
                    for r in (trials.score(t) for t in a.trials)
                ):
                    raise Refusal(
                        "invalid",
                        "a patched run needs scored trials with a score record of status ok",
                    )
                folder = sub.state_dir / "what_if"
                number = next_state_id(
                    "WI",
                    [p.name for p in folder.glob("WI-*")] if folder.exists() else [],
                )
                write_state_json(folder / number / "job.json", WhatIfJob(id=number, created_at=utc_now(), problem=problem, trials=a.trials, patch_sha256=sha, working_commit=sub.lab.project.working_evaluator.commit, study=agent.lab_id))  # fmt: skip
                out["run"] = number
            if a.hidden:
                private = sub.provenance["evaluator"]["private_commit"]
                change = {
                    "problem": problem,
                    "patch_sha256": sha,
                    "working_commit": sub.lab.project.working_evaluator.commit,
                    "evaluator_tree": self.rev(f"{private}:evaluator"),
                }
                subject = Subject(
                    type="hidden_patch_run",
                    target=agent.lab_id.removeprefix("investigator-"),
                    base=sha,
                    change=change,
                )
                out["approval"] = self.flow.ask_approval(agent, subject, "")["approval"]
        return out

    def collect(self, study: str, run: str) -> dict[str, Any]:
        """Return a released ``WI-`` run's scores beside the trials' own; ``under_evaluation`` before its release; the same text for an id that is not the caller's."""
        sub = self.sub
        job = next(
            (j for j in sub.what_if_jobs("WI") if j.id == run and j.study == study),
            None,
        )
        if job is None:
            raise Refusal("not_found", f"no trial {run}")
        if not (sub.state_dir / "what_if" / run / "done").exists():
            return {"run": run, "status": "under_evaluation"}
        if job.working_commit != sub.lab.project.working_evaluator.commit:
            raise Refusal("invalid", f"the working evaluator changed after {run} was scored, so its patched results no longer describe the lab's evaluator; run the what-if again")  # fmt: skip
        version, results = sub.what_if_version(job), []
        for t in job.trials:
            patched = json.loads(
                (sub.state_dir / "what_if" / run / t / f"{version}.json").read_text()
            )
            results.append(
                {
                    "trial": t,
                    "patched": agent_view(sub.runs[t].kind, patched),
                    "unpatched": self.trials.score(t),
                }
            )
        return {"run": run, "status": "done", "results": results}

    # -------------------------------------------------------------------------------- step

    def step(self) -> None:
        """One pass under the lab's lock (phase 2): release what-if results, start the owner's hidden scorings, and hold the results under review.

        1. **Release.** A ``WI-`` job whose units all have a record is released at the first release time after its last scoring ended
           (:meth:`~autoresearch.trial_tools.TrialTools.released`; at once if ``evaluation.verdict_release_minutes`` is null): the news
           ``what_if.done`` for its investigator, then the ``done`` file that lets ``what_if(run)`` answer.
        2. **Hidden scorings.** For each approval the owner decided ``approve`` and each (request, evaluator tree) not done, ``HW-`` jobs are made.
           A ``hidden_patch_run`` is checked first (the patch file has its hash, the working commit and the tree of the private
           ``evaluator/`` are what was approved; if not, a ``stale`` decision), then one job per scored hidden run of its problem. An approved
           evaluation-class change whose private ``evaluator/`` has since changed gets re-scoring jobs (no patch) of the same runs under the
           owner's newer evaluator, for the flip list. ``HW-`` jobs run only when the scorer is idle (:meth:`autoresearch.submission.Submission.score`).
        3. **Under review.** A ``counted`` trial named by an open proposal goes back to ``reviewed``, and returns to ``counted`` when the
           proposal is decided (only those this step moved).
        """
        sub = self.sub
        if sub.lab.lab.phase < 2:
            return
        folder, pending = (
            sub.state_dir / "what_if",
            {j.id for j, _ in sub.what_if_units("WI")},
        )
        for job in sub.what_if_jobs("WI"):
            if job.id in pending or (folder / job.id / "done").exists():
                continue
            ended = max(
                json.loads(p.read_text())["scored_at"]
                for p in (folder / job.id).glob("T-*/*.json")
            )
            if self.trials.released(ended):
                emit(
                    sub.events,
                    "what_if.done",
                    job.id,
                    f"the what-if run {job.id} has results",
                    data={"agent": job.study},
                )
                write_durable(folder / job.id / "done", "")
        private = sub.provenance["evaluator"]["private_commit"]
        for request, decision in sub.approvals():
            subject, change = request.subject, request.subject.change
            if decision is None or decision.value != "approve":
                continue
            if subject.type == "hidden_patch_run":
                tree = change["evaluator_tree"]
                marker, problem, patch, commit, working = (
                    folder / f"{request.id}-{tree[:12]}.json",
                    change["problem"],
                    change["patch_sha256"],
                    private,
                    change[
                        "working_commit"
                    ],  # what the owner approved: the jobs stage from it, not from the lab's later commit
                )
                patch_file = sub.state_dir / "patches" / f"{patch}.diff"
                if not marker.exists() and not (patch_file.is_file() and hashlib.sha256(patch_file.read_bytes()).hexdigest() == patch and change["working_commit"] == sub.lab.project.working_evaluator.commit and self.rev(f"{private}:evaluator") == tree):  # fmt: skip
                    append_decision(sub.decisions, kind="approval", by="lab_manager", target=request.id, value="stale", reason="what was approved changed before it was applied", request_sha256=request.sha256)  # fmt: skip
                    continue
            elif subject.type in EVALUATION_CHANGES and "study" in change:
                commit = self.rev("HEAD")
                tree = self.rev("HEAD:evaluator")
                marker, problem, patch, working = (
                    folder / f"{request.id}-{tree[:12]}.json",
                    sub.find(Request, subject.target)[0].problem,
                    None,
                    sub.lab.project.working_evaluator.commit,
                )
                if tree == self.rev(f"{private}:evaluator"):
                    continue  # the owner has not yet committed a different evaluator
            else:
                continue
            if marker.exists():
                continue
            made = []
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            for run in sorted(
                t
                for t, r in sub.runs.items()
                if r.kind in HIDDEN_KINDS
                and r.problem == problem
                and sub.state(t) == "scored"
            ):  # the runs a patched hidden scoring covers
                if any(
                    j.approval == request.id
                    and j.private_commit == commit
                    and j.trials == [run]
                    for j in sub.what_if_jobs("HW")
                ):
                    continue
                number = next_state_id(
                    "HW",
                    [p.name for p in folder.glob("HW-*")] if folder.exists() else [],
                )
                write_state_json(folder / number / "job.json", WhatIfJob(id=number, created_at=utc_now(), problem=problem, trials=[run], patch_sha256=patch, working_commit=working, approval=request.id, private_commit=commit))  # fmt: skip
                made.append(number)
            write_durable(marker, json.dumps({"jobs": made}))
        tagged, kept = self.trials.under_review(), folder / "under_review.json"
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        held = set(json.loads(kept.read_text())) if kept.exists() else set()
        for t in sorted(tagged):
            if sub.state(t) == "counted":
                held.add(t)
                write_durable(kept, json.dumps(sorted(held)))
                sub.move(
                    [t], "reviewed", review=sub.last[t].get("review", "placeholder")
                )
        for t in sorted(held - tagged):
            if sub.state(t) == "reviewed":
                sub.move(
                    [t], "counted", review=sub.last[t].get("review", "placeholder")
                )
            held.discard(t)
            write_durable(kept, json.dumps(sorted(held)))


def section_numbers(section: object) -> list[float]:
    """Return every float in an :func:`owner_section` result (nested lists and dicts): the numbers the page shows, for the guard on the owner's text boxes (``Console.refuse_hidden_numbers``)."""
    if isinstance(section, dict):
        section = list(section.values())
    if isinstance(section, (list, tuple)):
        return [x for v in section for x in section_numbers(v)]
    return [section] if isinstance(section, float) else []


def owner_section(trials: TrialTools, request: ApprovalRequest) -> dict[str, Any]:
    """Return the owner-only section of the owner's page for an evaluation-class or ``hidden_patch_run`` request (spec Sec. 5.5.7, item 6): computed now, stored nowhere.

    The keys: ``candidates`` (each hidden-backed candidate's verdict now and under the proposal's parameters, from its hidden scores by
    :func:`~autoresearch.acceptance.acceptance_test`); ``planted`` (for each scored planted run whether its score lies a margin below the score of the
    baseline planted method (``baseline: true`` in ``planted.yaml``) on the same case, the necessary condition for a planted fault to get
    through; this reading is mine, not the specification's, because planted scoring is not yet defined: decisions D-142 and D-145; a run
    whose case has no scored baseline method is "not computed", never flagged); ``patched`` (the hidden runs scored with the patch: ``scored``, ``timed out``, ``not scored``
    or ``not kept``, and the candidate verdicts they would give); ``overlaid`` (the patch's files that the private evaluator replaces on
    hidden cases); ``flips`` (verdicts that differ after the re-scoring under the owner's newer evaluator, ``not scored`` for a run without a
    result). No value of it reaches an agent.
    """
    sub, name = trials.sub, trials.sub.lab.acceptance.primary_score.name
    change, kind = request.subject.change, request.subject.type
    problem = (
        change["problem"]
        if kind == "hidden_patch_run"
        else sub.find(Request, request.subject.target)[0].problem
    )
    current = sub.lab.acceptance.model_dump(include={"delta", "alpha", "seeds"})
    params = (
        {**current, **(json.loads(change["parameters"]) or {})}
        if "parameters" in change
        else current
    )
    candidates = [
        c
        for c in trials.candidates(problem)
        if c.kind == "candidate" and c.verdict in ("accepted", "rejected")
    ]

    def verdicts(
        records: dict[str, dict] | None, rule: dict[str, Any]
    ) -> dict[str, str]:
        found = {}
        for c in candidates:
            try:
                new, best = (
                    trials.grid(ts, records) for ts in c.effective_runs().values()
                )
                found[c.id] = (
                    "accepted"
                    if acceptance_test(
                        new, best, rule["delta"], rule["alpha"], c.number
                    ).accepted
                    else "rejected"
                )
            except ValueError as error:
                found[c.id] = f"not computed: {error}"[:120]
        return found

    def result(job: WhatIfJob) -> dict | None:
        path = (
            sub.state_dir
            / "what_if"
            / job.id
            / job.trials[0]
            / f"{sub.what_if_version(job)}.json"
        )
        return json.loads(path.read_text()) if path.exists() else None

    out: dict[str, Any] = {
        "candidates": {
            "now": {c.id: c.verdict for c in candidates},
            "under_proposal": verdicts(None, params),
        }
    }
    methods, scored = (
        sub.planted_methods(report=False),
        {},
    )  # the page only looks: an unusable file is told by the step
    for t, run in sorted(sub.runs.items()):
        path = sub.state_dir / "runs" / t / "scores" / f"{sub.record_name(t)}.json"
        if run.kind == "planted" and run.problem == problem and path.is_file():
            values = [m[name] for m in json.loads(path.read_text())["cases"].values() if name in m]  # fmt: skip
            scored[t] = (sub.planted_method(t, methods or {}), sum(values) / len(values) if values else None)  # fmt: skip
    base = {methods[m].case: v for m, v in scored.values() if m and methods[m].baseline and (v or 0) > 0}  # a case's like-for-like baseline: its do-nothing method's score  # fmt: skip
    for t, (method, score) in scored.items():
        case = methods[method].case if method else None
        if (score or 0) > 0 and case in base:
            gap = math.log(score) - math.log(base[case])
            out.setdefault("planted", {})[t] = {"log_score_minus_baseline": gap, "could_get_through": gap < -params["delta"]}  # fmt: skip
        else:
            if methods is None:
                why = "the planted methods file is unusable"
            elif case is None:
                why = "the run's method is not in the planted methods file"
            elif (score or 0) <= 0:
                why = "the run has no positive score"
            else:
                why = f"no positive scored baseline method on case {case}"
            out.setdefault("planted", {})[t] = f"not computed: {why}"
    jobs = [j for j in sub.what_if_jobs("HW") if j.approval == request.id]
    for key, wanted in (("patched", True), ("flips", False)):
        group = [j for j in jobs if (j.patch_sha256 is not None) == wanted]
        records = {j.trials[0]: result(j) for j in group}
        rows = {}
        for j in group:
            run, record = j.trials[0], records[j.trials[0]]
            kept = (sub.state_dir / "outputs" / run).is_dir()
            rows[run] = "scored" if record and record["status"] == "ok" else "timed out" if record and record["detail"] == "timed out" else "not scored" if record else "not kept" if not kept else "waiting"  # fmt: skip
        if group:
            under = verdicts(
                {k: v for k, v in records.items() if v and v["status"] == "ok"},
                params if key == "flips" else current,
            )
            out[key] = {"runs": rows, "candidates": {c: "unchanged" if key == "flips" and v == out["candidates"]["now"][c] else v for c, v in under.items()}}  # fmt: skip
    if kind == "hidden_patch_run":
        private = sub.provenance["evaluator"]["private_commit"]
        replaced = set(
            lab_git(
                sub.state_dir.parent,
                "ls-tree",
                "-r",
                "--name-only",
                private,
                "--",
                "evaluator",
            ).splitlines()
        )
        out["overlaid"] = sorted(
            replaced
            & set(
                scoring.patch_files(
                    sub.state_dir / "patches" / f"{change['patch_sha256']}.diff",
                    sub.root,
                )
            )
        )
    return out
