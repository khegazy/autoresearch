"""Investigator flow, what-if tool and owner-only section (package G, interface spec Sec. 5.5.7).

The lab is the checker rig of ``test_checkers`` (real ``Sessions`` over fakes, a git project) with the four new tools added to its handler.
Scorings run through the fake ``rread`` child of ``tests/fakes``; the real staging and scoring code is checked in ``tests/scorer``-style
tests below that use the fake podman of ``tests/scorer``.
"""

from __future__ import annotations

import asyncio
import json
import math
import re
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import yaml
from autoresearch import rread, submission
from autoresearch.acceptance import (
    acceptance_test,
    boundary_rate,
    candidate_level,
)
from autoresearch.checkers import ANSWER_KEYS
from autoresearch.investigator import MAX_PATCH_BYTES, Investigator, owner_section
from autoresearch.lab_tools import make_handler
from autoresearch.pings import HIDDEN_ID
from autoresearch.records import (
    Request,
    append_decision,
    list_records,
    record_sha256,
    write_record,
)
from autoresearch.submission import WorkingEvaluator

from helpers import HIDDEN_SCORE, make_agent, plant_run, wait_for, write_case_set
from test_checkers import candidate, git, make_rig  # noqa: F401  (the fixture)

NOW = "2026-12-22T10:00:00Z"
EVALUATOR = "def score(x):\n    return x\n"
PATCH = "diff --git a/evaluator/evaluate.py b/evaluator/evaluate.py\n--- a/evaluator/evaluate.py\n+++ b/evaluator/evaluate.py\n@@ -1,2 +1,2 @@\n def score(x):\n-    return x\n+    return 2 * x\n"  # fmt: skip
POSTDOC, STUDENT = make_agent("postdoc", "postdoc"), make_agent("student1-g1")


def build(make_rig, **changes):  # noqa: F811
    """A phase 2 rig whose project has an evaluator folder, with the investigator's tools in the handler; ``lab.call(agent, tool, **arguments)``."""
    rig = make_rig(**changes)
    project = rig.project
    (project / "evaluator").mkdir()
    (project / "evaluator" / "evaluate.py").write_text(EVALUATOR)
    (project / "evaluator" / "helper.py").write_text("x = 1\n")
    git(project, "add", "-A"), git(project, "commit", "-qm", "evaluator")
    commit = git(project, "rev-parse", "HEAD")
    sub = rig.sub
    sub.lab = sub.lab.model_copy(update={"project": sub.lab.project.model_copy(update={"working_evaluator": WorkingEvaluator(path="evaluator/evaluate.py", commit=commit)})})  # fmt: skip
    rig.working_commit, rig.root = commit, rig.p.root
    rig.investigator = Investigator(rig.p.flow, rig.checkers)
    tools = [
        *sub.tools(),
        *rig.p.tools.tools(),
        *rig.view.tools(),
        *rig.p.flow.tools(),
        *rig.checkers.tools(),
        *rig.investigator.tools(),
    ]
    lock = asyncio.Lock()
    hooks, posts = rig.view.routes(lock)
    handler = rig.handler = make_handler(
        tools, phase=2, lock=lock, hooks=hooks, posts=posts
    )  # rig.list and rig.hook are those of the rig's own handler, without these tools
    rig.call = lambda agent, tool, **arguments: asyncio.run(handler(agent, "POST", f"/lab/v1/tools/{tool}", arguments))[1]  # fmt: skip
    rig.fault = lambda agent=STUDENT, **fields: rig.call(agent, "report_fault", **{"suspected_fault": "the rule is too strict", "evidence": [rig.trial], "affected_results": [rig.trial], **fields})  # fmt: skip
    return rig


TIMED = {
    "evaluation": {
        "noise_run": {"template": "poisson", "steps": 100},
        "scorer_timeout_minutes": 1,
        "keep_hidden_outputs_gib": 0.001,
    }
}  # the shortest scorer timeout the settings allow, and room for a megabyte of hidden outputs


@pytest.fixture
def lab(make_rig, request):  # noqa: F811
    """The rig of :func:`build`; a test that needs other settings gives them by ``parametrize("lab", [{...}], indirect=True)``."""
    return build(make_rig, **getattr(request, "param", {}))


def noise_runs(lab, values=(0.5, 0.52, 0.49, 0.51, 0.53, 0.5, 0.48, 0.52)):
    """Plant scored ``noise`` runs of ``P-001``, one per value, each with two cases; return their ids."""
    return [plant_run(lab.p, "noise", i, state="counted", cases={"c1": {"rel_l2": v}, "c2": {"rel_l2": v * 1.1}}, version=lab.working_commit[:7]) for i, v in enumerate(values)]  # fmt: skip


def arm_runs(lab, n=2):
    """Plant ``n`` scored visible trials that differ a little from seed to seed (an arm with no spread cannot be tested)."""
    return [
        plant_run(
            lab.p,
            "agent",
            30 + i,
            state="counted",
            approach="A-001",
            cases={"c1": {"rel_l2": 0.3 + 0.02 * i}, "c2": {"rel_l2": 0.33 + 0.02 * i}},
        )
        for i in range(n)
    ]


def decide(lab, request_id, value):
    """Record the owner's decision on an approval request, as the console does."""
    request = next(r for r, _ in lab.sub.approvals() if r.id == request_id)
    append_decision(lab.p.decisions, kind="approval", by="professor", target=request_id, value=value, reason=None if value == "approve" else "no", request_sha256=request.sha256)  # fmt: skip


def study(lab, patch=None, parameters=None):
    """Run the flow up to a started study: a fault request (with ``patch``), the postdoc's request; return ``(fault id, study id, investigator agent)``."""
    fault = lab.fault(**({"patch": patch} if patch else {}))["request"]
    proposal = {
        "text": "loosen delta",
        **({"parameters": parameters} if parameters else {}),
    }
    made = lab.call(
        POSTDOC,
        "request_study",
        fault=fault,
        proposal=proposal,
        reasons="the rule rejects good results",
    )
    return fault, made["study"], lab.agent(f"investigator-{made['study']}")


# ----------------------------------------------------------------------------- report_fault


def test_a_fault_request_names_its_problem_from_the_affected_results(lab):
    result = lab.fault()
    assert result == {"ok": True, "request": "R-0001"}
    request = list_records(lab.p.notebook, Request)[0]
    assert (request.reason, request.problem, request.student) == (
        "fault",
        "P-001",
        "student1-g1",
    )
    assert (
        request.fields["affected_results"] == [lab.trial]
        and request.fields["patch_sha256"] is None
    )


@pytest.mark.parametrize("fields", [{"evidence": ["T-999999"]}, {"affected_results": ["T-999999"]}, {"affected_results": ["Q-0001"]}, {"suspected_fault": "it is off by 0.93"}])  # fmt: skip
def test_a_fault_report_refuses_unknown_ids_other_records_and_typed_numbers(
    lab, fields
):
    assert lab.fault(**fields)["code"] in ("not_found", "invalid")


def test_a_student_without_an_allocation_on_the_problem_is_refused(lab):
    assert lab.fault(make_agent("student2-g1"))["code"] == "role"


def test_a_patch_is_kept_by_its_hash_and_must_apply_to_the_evaluator(lab):
    request = lab.fault(patch=PATCH)["request"]
    sha = lab.sub.find(Request, request)[0].fields["patch_sha256"]
    assert (lab.sub.state_dir / "patches" / f"{sha}.diff").read_text() == PATCH
    assert (
        sha in lab.sub.find(Request, request)[1]
    )  # the investigator reads the patch in the request
    bad = PATCH.replace("-    return x", "-    return y")
    assert lab.fault(patch=bad)["code"] == "invalid"


@pytest.mark.parametrize("patch", [
    PATCH.replace("evaluator/evaluate.py", "feature.py"),  # outside the evaluator's folder
    "diff --git a/evaluator/evaluate.py b/evaluator/other.py\nsimilarity index 100%\nrename from evaluator/evaluate.py\nrename to evaluator/other.py\n",  # a rename
    "diff --git a/evaluator/helper.py b/evaluator/copy.py\nsimilarity index 100%\ncopy from evaluator/helper.py\ncopy to evaluator/copy.py\n",  # a copy
    PATCH.replace("--- a/evaluator/evaluate.py\n+++ b/evaluator/evaluate.py", "--- a/feature.py\n+++ b/feature.py"),  # the header names the evaluator, the file lines (which git reads) another file
    "diff --git a/evaluator/link.py b/evaluator/link.py\nnew file mode 120000\n--- /dev/null\n+++ b/evaluator/link.py\n@@ -0,0 +1 @@\n+/etc/passwd\n\\ No newline at end of file\n",  # a link
    PATCH.replace("--- a/", "old mode 100644\nnew mode 100755\n--- a/"),  # a mode change
    "diff --git a/evaluator/b.bin b/evaluator/b.bin\nnew file mode 100644\nBinary files /dev/null and b/evaluator/b.bin differ\n",  # a binary file
    PATCH.replace("evaluator/", "evaluator/../"),
    "not a patch",
    PATCH + " " * (64 * 1024),
])  # fmt: skip
def test_a_patch_that_is_more_than_a_text_edit_below_the_evaluator_is_refused(
    lab, patch
):
    assert lab.fault(patch=patch)["code"] in ("invalid", "too_long")
    assert not (lab.sub.state_dir / "patches").exists() or not list(
        (lab.sub.state_dir / "patches").glob("*.diff")
    )


def declined_fault(lab, **fields):
    """A fault, its study, its proposal and the owner's rejection; return the fault id."""
    fault, study_id, agent = study(lab)
    lab.call(agent, "submit_investigation", verdict="reject", answers={k: "a" for k in __import__("autoresearch.checkers", fromlist=["x"]).ANSWER_KEYS}, not_checked="n", body="b")  # fmt: skip
    approval = lab.call(
        POSTDOC,
        "propose_change",
        study=study_id,
        type="criteria_change",
        case="my case",
    )["approval"]
    decide(lab, approval, "reject")
    return fault


def test_a_declined_proposal_needs_new_evidence_for_the_same_results(lab):
    declined_fault(lab)
    again = lab.fault()
    assert again["code"] == "invalid" and "declined" in again["reason"]
    other = plant_run(
        lab.p,
        "agent",
        1,
        state="counted",
        approach="A-001",
        cases={"c1": {"rel_l2": 0.4}},
    )
    assert lab.fault(evidence=[lab.trial, other])["ok"]  # a new evidence id lifts it
    third = plant_run(
        lab.p,
        "agent",
        2,
        state="counted",
        approach="A-001",
        cases={"c1": {"rel_l2": 0.4}},
    )
    assert lab.fault(evidence=[third], affected_results=[third])[
        "ok"
    ]  # other results are not held back


def test_a_withdrawn_proposal_is_not_a_declined_one(lab):
    _, study_id, agent = study(lab)
    lab.call(agent, "submit_investigation", verdict="reject", answers={k: "a" for k in __import__("autoresearch.checkers", fromlist=["x"]).ANSWER_KEYS}, not_checked="n", body="b")  # fmt: skip
    approval = lab.call(POSTDOC, "propose_change", study=study_id, type="criteria_change", case="never mind", withdraw=True)["approval"]  # fmt: skip
    request = next(r for r, _ in lab.sub.approvals() if r.id == approval)
    assert (
        request.subject.change["withdrawn"] is True
    )  # a withdrawal still files the request, so the report reaches the owner
    decide(lab, approval, "reject")
    assert lab.fault()["ok"]


# ------------------------------------------------------------------------------ the study


def test_one_study_is_open_per_problem_and_the_fault_must_be_a_fault(lab):
    fault, _, agent = study(lab)
    again = lab.call(
        POSTDOC, "request_study", fault=fault, proposal={"text": "t"}, reasons="r"
    )
    assert again["code"] == "duplicate_open"
    other = lab.call(
        POSTDOC, "request_study", fault="R-0099", proposal={"text": "t"}, reasons="r"
    )
    assert other["code"] == "not_found"
    state = lab.call(agent, "lab_state")["assignment"]
    assert state["study"]["reasons"] == "the rule rejects good results"


def test_the_parameters_of_a_proposal_are_checked(lab):
    fault = lab.fault()["request"]
    for parameters in ({"delta": 0}, {"alpha": 1.5}, {"seeds": 1}, {"gamma": 1}):
        assert lab.call(POSTDOC, "request_study", fault=fault, proposal={"text": "t", "parameters": parameters}, reasons="r")["code"] == "invalid"  # fmt: skip


def test_propose_change_files_one_request_per_study_with_the_case_as_its_note(lab):
    fault, study_id, agent = study(lab, parameters={"delta": 0.1})
    assert (
        lab.call(
            POSTDOC, "propose_change", study=study_id, type="criteria_change", case="c"
        )["code"]
        == "not_found"
    )  # not submitted yet
    from autoresearch.checkers import ANSWER_KEYS

    lab.call(
        agent,
        "submit_investigation",
        verdict="adopt",
        answers={k: "a" for k in ANSWER_KEYS},
        not_checked="n",
        body="b",
    )
    made = lab.call(
        POSTDOC,
        "propose_change",
        study=study_id,
        type="criteria_change",
        case="my own case",
    )
    request = next(r for r, _ in lab.sub.approvals() if r.id == made["approval"])
    assert request.note == "my own case" and request.requested_by == "postdoc"
    change = request.subject.change
    assert (change["study"], change["withdrawn"], json.loads(change["parameters"])) == (
        study_id,
        False,
        {"delta": 0.1},
    )
    assert request.subject.target == fault and request.subject.base == record_sha256(
        *lab.sub.find(Request, fault)
    )
    assert (
        lab.call(
            POSTDOC,
            "propose_change",
            study=study_id,
            type="criteria_change",
            case="again",
        )["code"]
        == "invalid"
    )
    long_study = lab.sub.lab.communication.message_max_chars + 1
    assert long_study > 0


# ------------------------------------------------------------------------------- dissents


def test_dissents_are_stored_by_the_postdoc_and_the_students_of_the_problem(lab):
    fault = lab.fault()["request"]
    ok = lab.call(
        make_agent("student2-g1"),
        "reply_request",
        request=fault,
        text="I disagree",
        dissent=True,
    )
    assert ok["code"] == "not_found"  # no allocation on the problem
    for agent, text in (
        (POSTDOC, "the fault is not a fault"),
        (STUDENT, "it is small"),
    ):
        assert lab.call(agent, "reply_request", request=fault, text=text, dissent=True)[
            "ok"
        ]
    request = lab.sub.find(Request, fault)[0]
    assert [(d.by, d.text) for d in request.dissents] == [
        ("postdoc", "the fault is not a fault"),
        ("student1-g1", "it is small"),
    ]
    assert (
        lab.call(
            POSTDOC, "reply_request", request=fault, text="x", dissent=True, close=True
        )["code"]
        == "invalid"
    )
    assert (
        lab.call(POSTDOC, "reply_request", request=fault, text="a" * 601, dissent=True)[
            "code"
        ]
        == "too_long"
    )
    assert (
        lab.call(
            POSTDOC, "reply_request", request=fault, text="it is 0.93", dissent=True
        )["code"]
        == "invalid"
    )


def test_a_dissent_only_goes_on_a_fault_request(lab):
    write_record(lab.p.notebook, Request(id="R-0050", originator="student1-g1", created_at=NOW, reason="blocked", problem="P-001", student="student1-g1", judged=False, round_cap=4))  # fmt: skip
    assert (
        lab.call(POSTDOC, "reply_request", request="R-0050", text="no", dissent=True)[
            "code"
        ]
        == "not_found"
    )


# ---------------------------------------------------------------------------- under review


def test_results_named_by_an_open_proposal_are_under_review_until_it_is_decided(lab):
    assert lab.p.tools.under_review() == set()
    _, study_id, agent = study(lab)
    from autoresearch.checkers import ANSWER_KEYS

    lab.call(
        agent,
        "submit_investigation",
        verdict="adopt",
        answers={k: "a" for k in ANSWER_KEYS},
        not_checked="n",
        body="b",
    )
    withdrawn = lab.call(
        POSTDOC,
        "propose_change",
        study=study_id,
        type="criteria_change",
        case="c",
        withdraw=True,
    )["approval"]
    assert lab.p.tools.under_review() == set()  # a withdrawn proposal tags nothing
    decide(lab, withdrawn, "approve")
    fault2 = lab.fault()["request"]
    made = lab.call(
        POSTDOC, "request_study", fault=fault2, proposal={"text": "t"}, reasons="r"
    )["study"]
    lab.call(
        lab.agent(f"investigator-{made}"),
        "submit_investigation",
        verdict="adopt",
        answers={k: "a" for k in ANSWER_KEYS},
        not_checked="n",
        body="b",
    )
    approval = lab.call(
        POSTDOC, "propose_change", study=made, type="criteria_change", case="c"
    )["approval"]
    assert lab.p.tools.under_review() == {lab.trial}
    decide(lab, approval, "reject")
    assert lab.p.tools.under_review() == set()


def test_a_counted_trial_under_review_goes_back_to_reviewed_and_returns(lab):
    from autoresearch.checkers import ANSWER_KEYS

    trial = plant_run(
        lab.p,
        "agent",
        3,
        state="counted",
        approach="A-001",
        cases={"c1": {"rel_l2": 0.4}},
    )
    fault = lab.fault(evidence=[trial], affected_results=[trial])["request"]
    made = lab.call(
        POSTDOC, "request_study", fault=fault, proposal={"text": "t"}, reasons="r"
    )["study"]
    lab.call(
        lab.agent(f"investigator-{made}"),
        "submit_investigation",
        verdict="adopt",
        answers={k: "a" for k in ANSWER_KEYS},
        not_checked="n",
        body="b",
    )
    approval = lab.call(
        POSTDOC, "propose_change", study=made, type="criteria_change", case="c"
    )["approval"]
    lab.investigator.step()
    assert lab.sub.state(trial) == "reviewed"
    decide(lab, approval, "reject")
    lab.investigator.step()
    assert lab.sub.state(trial) == "counted"


# ----------------------------------------------------------------------------- what_if


def test_what_if_returns_boundary_rates_and_outcomes_for_visible_trials(lab):
    noise = noise_runs(lab)
    _, _, agent = study(lab, parameters={"delta": 0.1})
    arm = [plant_run(lab.p, "agent", 10 + i, state="counted", approach="A-001", cases={"c1": {"rel_l2": v}, "c2": {"rel_l2": v * 1.1}}) for i, v in enumerate((0.3, 0.32))]  # fmt: skip
    result = lab.call(agent, "what_if", trials=arm)
    assert result["ok"] and set(result["boundary_rate"]) == {"current", "proposed"}
    assert 0.0 <= result["proposed_rate_at_current_delta"] <= 1.0
    assert (
        "against_noise_runs" in result and "outcome" not in result
    )  # renamed: it is not a verdict
    assert {k: v for k, v in result["boundary_rate"]["current"].items()}[
        "comparisons"
    ] > 0
    assert (
        result["against_noise_runs"]["current"]["accepted"] is True
    )  # 0.3 against 0.5 is far better than delta
    assert [t["trial"] for t in result["trials"]] == arm and result["owner_only"] == 0
    assert (
        lab.call(agent, "what_if", trials=[lab.trial, "T-999999"])["code"]
        == "not_found"
    )
    assert noise  # the noise runs are the baseline


def test_the_boundary_rate_is_the_rule_level_on_noise_with_a_known_answer():
    """Normal noise, the arm shifted by exactly delta: the rule accepts about its level (acceptance-rule guide, boundary test)."""
    rng = np.random.default_rng(1)
    delta, alpha, seeds = 0.05, 0.2, 4
    grid = np.exp(rng.normal(0.0, 0.1, size=(3, 40)))
    rate, made, skipped = boundary_rate(grid, delta, alpha, seeds, candidate=1)
    assert made == 400 and skipped == 0
    assert (
        abs(rate - candidate_level(alpha, 1) * 0.84) < 0.04
    )  # Welch holds its level; with 4 seeds the rate is about 0.84 of it (acceptance.py, Notes)
    assert boundary_rate(grid, delta, alpha, seeds, candidate=1) == (
        rate,
        made,
        0,
    )  # deterministic
    with pytest.raises(ValueError, match="2 x seeds"):
        boundary_rate(grid[:, :5], delta, alpha, seeds)
    small = np.exp(rng.normal(0.0, 0.1, size=(2, 6)))
    assert boundary_rate(small, delta, alpha, 3)[1] == math.comb(6, 3) * math.comb(
        3, 3
    )  # every ordered pair of disjoint groups


def test_a_pair_with_no_seed_variation_in_both_arms_is_skipped_and_not_counted():
    """Four runs, 2 seeds, runs 0 and 1 tied and runs 2 and 3 tied: the pairs (0 1 | 2 3) and (2 3 | 0 1) cannot be tested, the other four can."""
    grid = np.exp(np.array([[-1.0, -1.0, -1.1, -1.1], [-2.0, -2.0, -2.1, -2.1]]))
    delta, alpha, seeds = 0.05, 0.9, 2
    pairs = [((0, 2), (1, 3)), ((1, 3), (0, 2)), ((0, 3), (1, 2)), ((1, 2), (0, 3))]
    for shift in (None, 0.0, 0.3):
        used = delta if shift is None else shift
        expected = [acceptance_test(grid[:, list(b)] * np.exp(-used), grid[:, list(a)], delta, alpha, 1).accepted for a, b in pairs]  # fmt: skip
        assert boundary_rate(grid, delta, alpha, seeds, shift=shift) == (sum(expected) / 4, 4, 2)  # fmt: skip
    tied = np.exp(np.array([[-1.0, -1.0, -1.0, -1.0]]))
    assert boundary_rate(tied, delta, alpha, seeds) == (None, 0, 6)  # every pair untestable: no rate, no division by zero  # fmt: skip
    assert boundary_rate(grid, delta, alpha, seeds, max_pairs=0) == (
        None,
        0,
        0,
    )  # no pair asked for


def test_what_if_skips_a_degenerate_noise_pair_and_reports_it(lab):
    """Eight noise runs, the even ones tied and the odd ones tied, 4 seeds: the two ordered pairs (evens | odds) and (odds | evens) cannot be tested, the other 68 can."""
    noise_runs(lab, values=(0.5, 0.6) * 4)
    _, _, agent = study(lab)
    result = lab.call(agent, "what_if", trials=arm_runs(lab))
    assert result["ok"]
    assert result["boundary_rate"]["current"]["comparisons"] == 68
    assert result["boundary_rate"]["current"]["untestable_pairs"] == 2
    assert 0.0 <= result["boundary_rate"]["current"]["rate"] <= 1.0
    assert 0.0 <= result["proposed_rate_at_current_delta"] <= 1.0


def test_what_if_reports_plainly_when_no_noise_pair_can_be_tested(lab):
    """Tied noise runs: no pair varies from seed to seed in either arm, so there is no rate; the call still answers, with no division by zero."""
    noise_runs(lab, values=(0.5,) * 8)
    _, _, agent = study(lab)
    result = lab.call(agent, "what_if")
    assert result["ok"]
    for name in ("current", "proposed"):
        got = result["boundary_rate"][name]
        assert (got["rate"], got["comparisons"], got["untestable_pairs"]) == (None, 0, 70)  # fmt: skip
        assert "no rate" in got["not_computed"]
    assert result["proposed_rate_at_current_delta"] is None


def test_the_rate_at_the_current_delta_shows_a_smaller_delta_is_easier_and_the_boundary_rate_does_not():
    """Log-normal noise (sd 0.02), alpha 0.05, 4 seeds, a change truly better by the current delta 0.05: delta 0.01 accepts it far more often, delta 0.1 less."""
    rng = np.random.default_rng(2)
    alpha, seeds, current = 0.05, 4, 0.05
    grid = np.exp(rng.normal(0.0, 0.02, size=(3, 40)))
    boundary = {d: boundary_rate(grid, d, alpha, seeds) for d in (0.01, 0.05, 0.1)}
    assert (
        len(set(boundary.values())) == 1
    )  # by construction it does not depend on delta
    at_current = {d: boundary_rate(grid, d, alpha, seeds, shift=current)[0] for d in (0.01, 0.05, 0.1)}  # fmt: skip
    assert at_current[0.05] == boundary[0.05][0]
    assert at_current[0.01] > 0.5 > 10 * boundary[0.05][0] and at_current[0.1] < boundary[0.05][0]  # fmt: skip


def test_the_boundary_rate_moves_with_the_parameters(lab):
    noise_runs(lab)
    _, _, agent = study(lab)
    strict = lab.call(agent, "what_if", parameters={"alpha": 0.001})["boundary_rate"]
    loose = lab.call(agent, "what_if", parameters={"alpha": 0.9, "delta": 0.001})[
        "boundary_rate"
    ]
    assert loose["proposed"]["rate"] >= strict["proposed"]["rate"]
    assert strict["current"] == loose["current"]


def test_what_if_proposed_rate_at_the_current_delta_equals_the_boundary_rate_for_the_current_rule(
    lab,
):
    noise_runs(lab)
    _, _, agent = study(lab)
    same = lab.call(agent, "what_if", parameters={"delta": 0.05, "alpha": 0.05, "seeds": 4})  # fmt: skip
    assert same["proposed_rate_at_current_delta"] == same["boundary_rate"]["current"]["rate"]  # fmt: skip
    assert "zero_improvement_rate" not in same
    looser = lab.call(agent, "what_if", parameters={"delta": 0.01})
    assert looser["proposed_rate_at_current_delta"] >= looser["boundary_rate"]["current"]["rate"]  # fmt: skip


def test_what_if_needs_enough_noise_runs(lab):
    _, _, agent = study(lab)
    assert lab.call(agent, "what_if")["code"] == "invalid"


def test_owner_only_is_the_count_of_distinct_existing_candidates_named(lab):
    noise_runs(lab)
    candidate(lab, id="C-P-001-01", number=1)
    candidate(lab, id="C-P-001-02", number=2)
    _, _, agent = study(lab)
    first = lab.call(
        agent, "what_if", candidates=["C-P-001-01", "C-P-001-01", "C-P-001-99"]
    )
    assert first["owner_only"] == 1 and "C-P-001-01" not in json.dumps(first)
    assert (
        lab.call(agent, "what_if", candidates=["C-P-001-02"])["owner_only"] == 1
    )  # per call
    from autoresearch.checkers import ANSWER_KEYS

    lab.call(
        agent,
        "submit_investigation",
        verdict="adopt",
        answers={k: "a" for k in ANSWER_KEYS},
        not_checked="n",
        body="b",
    )
    (record,) = [
        r
        for r in list_records(
            lab.p.notebook,
            __import__("autoresearch.records", fromlist=["x"]).Investigation,
        )
    ]
    assert record.owner_only_candidates == 2  # the distinct ids over the study's calls


def test_owner_only_is_the_same_before_during_and_after_hidden_runs_and_for_any_parameters(
    lab,
):
    noise_runs(lab)
    candidate(lab, id="C-P-001-01", number=1)
    _, _, agent = study(lab)
    answers = []
    for parameters in (None, {"delta": 0.5}, {"alpha": 0.9}, {"seeds": 3}):
        answers.append(
            lab.call(
                agent,
                "what_if",
                candidates=["C-P-001-01"],
                **({"parameters": parameters} if parameters else {}),
            )["owner_only"]
        )
        if len(answers) == 1:  # the hidden runs start after the first call
            before = lab.call(agent, "what_if", candidates=["C-P-001-01"])
            started = plant_run(
                lab.p,
                "full_eval",
                0,
                state="running",
                approach="A-001",
                batch="HB-000001",
                cases={"c1": {"rel_l2": HIDDEN_SCORE}},
            )
        if len(answers) == 3:  # they end
            lab.sub.move([started], "finished"), lab.sub.move([started], "scored")
    after = lab.call(agent, "what_if", candidates=["C-P-001-01"])
    assert set(answers) == {1} and before["owner_only"] == after["owner_only"] == 1
    assert str(HIDDEN_SCORE)[:6] not in json.dumps([before, after])


def test_what_if_run_answers_only_for_the_callers_own_runs(lab):
    noise_runs(lab)
    _, _, agent = study(lab, patch=None)
    assert lab.call(agent, "what_if", run="WI-0001")["reason"] == "no trial WI-0001"
    assert (
        lab.call(agent, "what_if", run="HW-000001")["reason"] == "no trial HW-000001"
    )  # the same text as for any unknown id
    assert (
        lab.call(agent, "what_if", run="WI-0001", trials=[lab.trial])["code"]
        == "invalid"
    )
    assert (
        lab.call(agent, "what_if", patch=True)["code"] == "invalid"
    )  # no patch was filed with the fault
    assert lab.call(agent, "what_if", hidden=True)["code"] == "invalid"


# ------------------------------------------------------------- scoring: working cases (WI)


class FakeTime:
    """``time`` with a clock the test moves: the scorer's hold and the child's deadline both read ``time.monotonic``."""

    def __init__(self):
        self.now = time.monotonic()

    def monotonic(self):
        return self.now

    def __getattr__(self, name):
        return getattr(time, name)


@pytest.fixture
def clock(monkeypatch):
    fake = FakeTime()
    monkeypatch.setattr(submission, "time", fake)
    monkeypatch.setattr(rread, "time", fake)
    return fake


def settle(lab, until, what, timeout=30):
    """Step the lab (and the investigator) until ``until()`` holds."""

    def done():
        lab.sub.step()
        lab.investigator.step()
        return until()

    try:
        wait_for(done, what, timeout=timeout)
    except BaseException:
        print(
            "DEBUG scorer",
            lab.sub.scorer,
            "units",
            lab.sub.what_if_units("WI"),
            "states",
            {t: lab.sub.state(t) for t in lab.sub.runs},
        )
        raise


def finished_trial(lab, seed=20, kind="agent", **fields):
    """A run whose job has ended and that waits for the scorer."""
    trial = plant_run(
        lab.p,
        kind,
        seed,
        state="running",
        approach="A-001" if kind != "noise" else None,
        **fields,
    )
    lab.sub.move([trial], "finished")
    return trial


def patched_study(lab, parameters=None, patch=PATCH):
    """A study on a fault with a patch, with noise runs; return ``(agent, fault id)``."""
    noise_runs(lab)
    fault, _, agent = study(lab, patch=patch, parameters=parameters)
    return agent, fault


def test_a_patched_what_if_is_scored_after_the_visible_trials_and_changes_no_score(lab):
    agent, fault = patched_study(lab)
    arm = arm_runs(lab)
    before = [lab.p.tools.score(t) for t in arm]
    made = lab.call(agent, "what_if", trials=arm, patch=True)
    assert made["run"] == "WI-0001" and "approval" not in made
    waiting = finished_trial(lab)
    lab.sub.step()
    assert lab.sub.scorer[0] == waiting  # visible trials go first
    settle(
        lab,
        lambda: lab.sub.state(waiting) == "scored" and not lab.sub.what_if_units("WI"),
        "the visible trial, then the units",
    )
    sha = lab.sub.find(Request, fault)[0].fields["patch_sha256"]
    request = json.loads(
        (lab.root / "trials" / arm[0] / "fake_score_request.json").read_text()
    )
    kwargs = request["kwargs"]
    assert (
        request["patch"]
        == [str(lab.sub.state_dir / "patches" / f"{sha}.diff"), "evaluator"]
        and request["private"] is None
        and kwargs["refs_src"] is None
    )
    assert kwargs["version"] == f"{lab.working_commit}-p{sha[:12]}" and kwargs[
        "scores_dir"
    ] == str(lab.sub.state_dir / "what_if" / "WI-0001" / arm[0])
    assert kwargs["evaluator"] == "evaluator/evaluate.py" and request["stage"] is None
    assert [
        lab.p.tools.score(t) for t in arm
    ] == before  # a patch never changes a trial's score
    assert not list((lab.sub.state_dir / "runs").glob("*/scores/*-p*.json"))


def test_what_if_results_wait_for_the_release_time_and_the_news_is_for_the_investigator(
    lab,
):
    agent, _ = patched_study(lab)
    arm = arm_runs(lab)
    run = lab.call(agent, "what_if", trials=arm, patch=True)["run"]
    lab.p.tools.released = lambda evaluated_at: False
    settle(lab, lambda: not lab.sub.what_if_units("WI"), "the units")
    assert lab.call(agent, "what_if", run=run) == {
        "ok": True,
        "run": run,
        "status": "under_evaluation",
    }
    assert not [e for e in lab.events("what_if.done")]
    assert lab.call(POSTDOC, "what_if", run=run)["code"] == "role"
    lab.p.tools.released = lambda evaluated_at: True
    lab.investigator.step()
    (event,) = lab.events("what_if.done")
    assert event["data"]["agent"] == agent.lab_id and event["event"] == "what_if.done"
    done = lab.call(agent, "what_if", run=run)
    assert (
        done["status"] == "done"
        and [r["trial"] for r in done["results"]] == arm
        and done["results"][0]["patched"]["status"] == "ok"
    )
    lab.investigator.step()
    assert len(lab.events("what_if.done")) == 1  # once
    assert lab.checkers.flying(agent.lab_id) is False


def test_an_investigator_with_an_unreleased_run_may_stop_and_is_not_charged_time(lab):
    agent, _ = patched_study(lab)
    arm = arm_runs(lab)
    lab.call(agent, "what_if", trials=arm, patch=True)
    assert lab.checkers.flying(agent.lab_id) and lab.checkers.holds(agent.lab_id)


def test_a_unit_that_ends_without_a_record_leaves_a_failed_one_and_is_not_run_again(
    lab, clock
):
    agent, _ = patched_study(lab)
    arm = arm_runs(lab)
    lab.call(agent, "what_if", trials=arm, patch=True)
    (lab.root / "trials" / arm[0] / "fake_score").write_text(
        "nothing"
    )  # the child exits with no record
    settle(lab, lambda: not lab.sub.what_if_units("WI"), "both units")
    record = json.loads(
        next(
            (lab.sub.state_dir / "what_if" / "WI-0001" / arm[0]).glob("*.json")
        ).read_text()
    )
    assert record["status"] == "failed" and "without a record" in record["detail"]


# --------------------------------------------------------------- hidden runs and their copies


def private_repo(lab, text="def f():\n    return 'private'\n"):
    """Make the private folder a git repository with an ``evaluator/`` (a file the patch also touches); point the provenance at its commit."""
    repo = lab.sub.state_dir.parent
    git(repo, "init", "-q", "-b", "main")
    (repo / "evaluator").mkdir(exist_ok=True)
    (repo / "evaluator" / "evaluate.py").write_text(text)
    (repo / "evaluator" / "full_eval.py").write_text("x = 1\n")
    git(repo, "add", "evaluator"), git(repo, "commit", "-qm", "evaluator")
    commit = git(repo, "rev-parse", "HEAD")
    lab.sub.provenance = {
        **lab.sub.provenance,
        "evaluator": {**lab.sub.provenance["evaluator"], "private_commit": commit},
    }
    return commit


def hidden_run(lab, seed, kept=True, value=HIDDEN_SCORE, batch=None):
    """A scored ``full_eval`` run of ``A-001`` with a score record and, if ``kept``, a saved copy of its outputs."""
    run = plant_run(lab.p, "full_eval", seed, state="running", approach="A-001", batch=f"HB-{(batch or seed + 1):06d}", cases={"c1": {"rel_l2": value}, "c2": {"rel_l2": value}})  # fmt: skip
    lab.sub.move([run], "finished"), lab.sub.move([run], "scored")
    if kept:
        (lab.sub.state_dir / "outputs" / run / "out").mkdir(parents=True)
        (lab.sub.state_dir / "outputs" / run / "inputs.json").write_text("{}")
    return run


def hidden_request(lab, agent):
    """The study's ``what_if(patch, hidden)`` call; return the approval id."""
    return lab.call(agent, "what_if", patch=True, hidden=True)["approval"]


def test_the_hidden_patch_request_is_pinned_to_the_evaluator_tree_and_the_working_commit(
    lab,
):
    private_repo(lab)
    agent, fault = patched_study(lab)
    approval = hidden_request(lab, agent)
    request = next(r for r, _ in lab.sub.approvals() if r.id == approval)
    sha = lab.sub.find(Request, fault)[0].fields["patch_sha256"]
    change = request.subject.change
    assert (
        request.subject.type == "hidden_patch_run"
        and request.subject.target == "IV-001"
        and request.subject.base == sha
    )
    assert change == {"problem": "P-001", "patch_sha256": sha, "working_commit": lab.working_commit, "evaluator_tree": git(lab.sub.state_dir.parent, "rev-parse", "HEAD:evaluator")}  # fmt: skip
    (event,) = lab.events("approval.needed")
    assert event["data"]["hidden"] is True  # only the owner hears of it
    assert (
        lab.call(agent, "what_if", patch=True, hidden=True)["code"] == "duplicate_open"
    )


def test_an_approved_hidden_patch_makes_one_job_per_scored_hidden_run_once(lab):
    private_repo(lab)
    agent, _ = patched_study(lab)
    runs = [hidden_run(lab, 0), hidden_run(lab, 1, kept=False)]
    plant_run(
        lab.p, "full_eval", 2, state="running", approach="A-001", batch="HB-000003"
    )  # still running: no job
    approval = hidden_request(lab, agent)
    lab.investigator.step()
    assert lab.sub.what_if_jobs("HW") == []  # not decided yet
    decide(lab, approval, "approve")
    lab.investigator.step()
    jobs = lab.sub.what_if_jobs("HW")
    assert [j.trials for j in jobs] == [[r] for r in runs] and {
        j.approval for j in jobs
    } == {approval}
    assert all(
        j.private_commit == lab.sub.provenance["evaluator"]["private_commit"]
        and j.patch_sha256
        for j in jobs
    )
    lab.investigator.step()
    assert len(lab.sub.what_if_jobs("HW")) == 2
    assert [u[1] for u in lab.sub.what_if_units("HW")] == runs[
        :1
    ]  # a run with no saved copy is never scored: "not kept"


@pytest.mark.parametrize("what", ["evaluator", "working commit", "patch file"])
def test_an_approval_goes_stale_when_what_was_approved_changes(lab, what):
    private_repo(lab)
    agent, _ = patched_study(lab)
    hidden_run(lab, 0)
    approval = hidden_request(lab, agent)
    decide(lab, approval, "approve")
    if (
        what == "evaluator"
    ):  # the owner committed a different evaluator and the lab scores with it
        (lab.sub.state_dir.parent / "evaluator" / "evaluate.py").write_text("changed\n")
        git(lab.sub.state_dir.parent, "commit", "-qam", "newer")
        new = git(lab.sub.state_dir.parent, "rev-parse", "HEAD")
        lab.sub.provenance = {
            **lab.sub.provenance,
            "evaluator": {**lab.sub.provenance["evaluator"], "private_commit": new},
        }
    elif what == "working commit":
        lab.sub.lab = lab.sub.lab.model_copy(update={"project": lab.sub.lab.project.model_copy(update={"working_evaluator": WorkingEvaluator(path="evaluator/evaluate.py", commit=lab.head)})})  # fmt: skip
    else:
        next((lab.sub.state_dir / "patches").glob("*.diff")).write_text("tampered")
    lab.investigator.step()
    assert lab.sub.what_if_jobs("HW") == []
    assert [d.value for d in __import__("autoresearch.records", fromlist=["x"]).read_decisions(lab.p.decisions.path) if d.target == approval][-1] == "stale"  # fmt: skip


def test_a_leftover_in_the_private_repository_that_leaves_the_evaluator_alone_does_not_stale_it(
    lab,
):
    private_repo(lab)
    agent, _ = patched_study(lab)
    hidden_run(lab, 0)
    approval = hidden_request(lab, agent)
    decide(lab, approval, "approve")
    (lab.sub.state_dir.parent / "lab.yaml").write_text("edited: true\n")
    (
        git(lab.sub.state_dir.parent, "add", "lab.yaml"),
        git(lab.sub.state_dir.parent, "commit", "-qm", "config"),
    )
    lab.investigator.step()
    assert len(lab.sub.what_if_jobs("HW")) == 1


# ------------------------------------------------------------- scoring: hidden cases (HW)


def approved_hidden(lab, runs=2):
    """A lab with ``runs`` hidden runs with saved copies and an approved patched hidden scoring; return ``(agent, approval, hidden run ids)``."""
    private_repo(lab)
    agent, _ = patched_study(lab)
    hidden = [hidden_run(lab, i) for i in range(runs)]
    approval = hidden_request(lab, agent)
    decide(lab, approval, "approve")
    lab.investigator.step()
    return agent, approval, hidden


@pytest.mark.parametrize("lab", [TIMED], indirect=True)
def test_an_hw_scoring_starts_only_when_nothing_else_is_queued_or_running(lab, clock):
    _, _, (first, _) = approved_hidden(lab)
    waiting = finished_trial(lab)
    lab.sub.step()
    assert (
        lab.sub.scorer[0] == waiting
    )  # a visible scoring is first, the HW- unit waits
    settle(
        lab,
        lambda: lab.sub.scorer is None or lab.sub.scorer[0].startswith("HW-"),
        "the visible scoring",
    )
    assert lab.sub.state(waiting) == "scored"
    key, _ = lab.sub.scorer
    assert key == f"HW-000001/{first}"
    path = lab.sub.state_dir / "what_if" / "HW-000001" / f"{first}.request.json"
    wait_for(path.exists, "the child's copy of its request")
    sidecar = json.loads(path.read_text())
    kwargs = sidecar["kwargs"]
    sha = lab.sub.what_if_jobs("HW")[0].patch_sha256
    assert (kwargs["attempts"], kwargs["timeout_s"]) == (
        1,
        60 - 15,
    )  # the container ends before the child does
    assert sidecar["stage"] == str(lab.sub.state_dir / "outputs" / first) and sidecar["patch"] == [str(lab.sub.state_dir / "patches" / f"{sha}.diff"), "evaluator"]  # fmt: skip
    assert sidecar["private"] == [
        str(lab.sub.state_dir.parent),
        lab.sub.provenance["evaluator"]["private_commit"],
        "hidden/sel-v1/refs",
    ]
    assert kwargs["refs_src"] == str(Path(kwargs["eval_src"]) / "hidden" / "sel-v1" / "refs") and kwargs["trial_dir"] == str(lab.root / "trials" / "HW-000001")  # fmt: skip
    assert lab.sub.scorer_hold == clock.now + 60


@pytest.mark.parametrize("lab", [TIMED], indirect=True)
def test_a_visible_scoring_that_arrives_during_an_hw_hold_waits_exactly_the_timeout(
    lab, clock
):
    _, _, (_, _) = approved_hidden(lab)
    settle(lab, lambda: lab.sub.scorer is not None, "the HW- scoring starts")
    started = clock.now
    settle(
        lab,
        lambda: lab.sub.scorer is None,
        "the HW- child ends at once (a fake scorer)",
    )
    assert (
        lab.sub.scorer_hold == started + 60
    )  # padded: the child ended in a moment, the scorer is still held
    late = finished_trial(lab)
    for moved in (30, 29):  # 59 s after the start
        clock.now += moved
        lab.sub.step()
        assert lab.sub.scorer is None and lab.sub.state(late) == "finished"
    clock.now = started + 60.5
    lab.sub.step()
    assert (
        lab.sub.scorer[0] == late
    )  # a visible scoring starts when the hold is over, not before, whatever the patch did


@pytest.mark.parametrize("lab", [TIMED], indirect=True)
def test_an_hw_scoring_that_runs_to_the_timeout_is_killed_and_listed_timed_out(
    lab, clock
):
    _, _, (first,) = approved_hidden(lab, runs=1)
    (lab.sub.state_dir / "outputs" / first / "fake_score").write_text("hang")
    settle(lab, lambda: lab.sub.scorer is not None, "the HW- scoring starts")
    started = clock.now
    time.sleep(0.3)  # the child is running (it sleeps until killed)
    clock.now = started + 60.5  # past the child's deadline: the lab kills it
    settle(lab, lambda: lab.sub.scorer is None, "the child is killed")
    (job,) = lab.sub.what_if_jobs("HW")
    record = json.loads(
        (
            lab.sub.state_dir
            / "what_if"
            / job.id
            / first
            / f"{lab.sub.what_if_version(job)}.json"
        ).read_text()
    )
    assert record["status"] == "failed" and record["detail"] == "timed out"
    assert (
        lab.sub.what_if_units("HW") == []
        and not (lab.root / "trials" / job.id).exists()
    )
    assert lab.sub.scorer_hold == started + 60


def test_no_hw_record_is_ever_where_a_trials_score_is_read(lab, clock):
    _, _, hidden = approved_hidden(lab)
    settle(
        lab,
        lambda: lab.sub.scorer is not None and lab.sub.scorer[0].startswith("HW-"),
        "the HW- scoring starts",
    )
    settle(lab, lambda: lab.sub.scorer is None, "it ends")
    assert all(
        p.parent.parent.name in hidden or True
        for p in (lab.sub.state_dir / "runs").glob("*/scores/*.json")
    )
    assert not list((lab.sub.state_dir / "runs").glob("*/scores/*-p*.json"))
    assert [lab.p.tools.score(h) for h in hidden] == [
        None,
        None,
    ]  # R-VIEW: a hidden run has no agent-visible score


@pytest.mark.parametrize("lab", [TIMED], indirect=True)
def test_a_scored_hidden_run_asks_to_keep_its_outputs_within_what_the_cap_has_left(lab):
    cap = int(0.001 * 2**30)
    run = plant_run(
        lab.p, "full_eval", 0, state="running", approach="A-001", batch="HB-000001"
    )
    lab.sub.move([run], "finished")
    (lab.sub.state_dir / "outputs" / "H-999999").mkdir(parents=True)
    (lab.sub.state_dir / "outputs" / "H-999999" / "big").write_bytes(b"x" * 1000)
    lab.sub.step()
    settle(lab, lambda: lab.sub.state(run) == "scored", "the hidden run is scored")
    kwargs = json.loads(
        (lab.root / "trials" / run / "fake_score_request.json").read_text()
    )["kwargs"]
    assert (
        kwargs["keep_dir"] == str(lab.sub.state_dir / "outputs" / run)
        and kwargs["keep_room"] == cap - 1000
    )
    assert lab.sub.outputs_kept() == 1000
    visible = finished_trial(lab, 40)
    settle(lab, lambda: lab.sub.state(visible) == "scored", "a visible trial is scored")
    assert (
        "keep_dir"
        not in json.loads(
            (lab.root / "trials" / visible / "fake_score_request.json").read_text()
        )["kwargs"]
    )


def test_a_crash_leaves_no_staged_copy_and_no_partial_copy(lab):
    (lab.root / "trials" / "HW-000001").mkdir()
    (lab.sub.state_dir / "outputs").mkdir()
    (lab.sub.state_dir / "outputs" / "H-000009.tmp").mkdir()
    (lab.sub.state_dir / "outputs" / "H-000008").mkdir()
    lab.sub.clean_after_crash()
    assert (
        not (lab.root / "trials" / "HW-000001").exists()
        and not (lab.sub.state_dir / "outputs" / "H-000009.tmp").exists()
    )
    assert (lab.sub.state_dir / "outputs" / "H-000008").exists()  # a whole copy stays


# ------------------------------------------------------------------ the owner-only section


def submit_study(lab, agent):
    """The investigator's report, with every answer."""
    lab.call(agent, "submit_investigation", verdict="adopt", answers={k: "a" for k in ANSWER_KEYS}, not_checked="n", body="INVESTIGATION-BODY the rule rejects good results")  # fmt: skip


def write_hw_record(lab, job, trial, value, **fields):
    """The score record a patched or re-scored unit would leave (the fake child writes no numbers)."""
    folder = lab.sub.state_dir / "what_if" / job.id / trial
    folder.mkdir(parents=True, exist_ok=True)
    record = {"trial": trial, "evaluator_version": lab.sub.what_if_version(job), "case_set": "sel-v1", "status": "ok", "invalid_reason": None, "failure": None, "detail": None, "cases": {"c1": {"rel_l2": value}, "c2": {"rel_l2": value}}, "checks": {}, "outputs": {}, "scored_at": NOW, **fields}  # fmt: skip
    (folder / f"{lab.sub.what_if_version(job)}.json").write_text(json.dumps(record))


def owner_lab(lab, parameters=None):
    """A candidate whose arms are hidden runs, a patched study with an approved hidden request and its jobs; return ``(agent, approval, challenger, best)``."""
    private_repo(lab)
    agent, _ = patched_study(lab, parameters)
    challenger = [
        hidden_run(lab, i, value=v, batch=i + 1) for i, v in enumerate((0.30, 0.32))
    ]
    best = [
        hidden_run(lab, i, value=v, batch=i + 3) for i, v in enumerate((0.50, 0.52))
    ]
    candidate(lab, id="C-P-001-01", number=1, challenger_runs=challenger, best_runs=best, verdict="accepted", trials=[], best_trials=[])  # fmt: skip
    approval = hidden_request(lab, agent)
    decide(lab, approval, "approve")
    lab.investigator.step()
    return agent, approval, challenger, best


def test_the_owner_only_section_computes_verdicts_patched_results_and_overlaid_files(
    lab,
):
    _, approval, challenger, best = owner_lab(lab)
    jobs = {j.trials[0]: j for j in lab.sub.what_if_jobs("HW")}
    for run in (
        *challenger,
        best[0],
    ):  # the patch makes the challenger no better; one run times out; one has no copy
        write_hw_record(lab, jobs[run], run, 0.5)
    write_hw_record(
        lab, jobs[best[1]], best[1], 0.5, status="failed", detail="timed out"
    )
    request = next(r for r, _ in lab.sub.approvals() if r.id == approval)
    section = owner_section(lab.p.tools, request)
    assert section["candidates"]["now"] == {"C-P-001-01": "accepted"}
    expected = acceptance_test(
        np.array([[0.30, 0.32]]), np.array([[0.50, 0.52]]), 0.05, 0.05, 1
    ).accepted
    assert (
        expected and section["candidates"]["under_proposal"]["C-P-001-01"] == "accepted"
    )  # no proposal parameters: the current rule
    assert (
        section["patched"]["runs"][best[1]] == "timed out"
        and section["patched"]["runs"][challenger[0]] == "scored"
    )
    assert section["patched"]["candidates"]["C-P-001-01"].startswith(
        "not computed"
    )  # a run without a good record: no verdict is invented
    assert section["overlaid"] == [
        "evaluator/evaluate.py"
    ]  # the private evaluator replaces the patched file on hidden cases


def test_the_owner_only_section_rescores_after_the_owners_commit_and_lists_the_flips(
    lab,
):
    agent, _, challenger, best = owner_lab(lab, parameters={"delta": 0.001})
    from autoresearch.checkers import ANSWER_KEYS  # noqa: F401

    submit_study(lab, agent)
    change = lab.call(
        POSTDOC,
        "propose_change",
        study="IV-001",
        type="criteria_change",
        case="my case",
    )["approval"]
    decide(lab, change, "approve")
    lab.investigator.step()
    assert [
        j for j in lab.sub.what_if_jobs("HW") if j.approval == change
    ] == []  # the owner has not yet committed a different evaluator
    repo = lab.sub.state_dir.parent
    (repo / "evaluator" / "full_eval.py").write_text("x = 2\n")
    git(repo, "commit", "-qam", "the owner's change")
    newer = git(repo, "rev-parse", "HEAD")
    lab.investigator.step()
    jobs = [j for j in lab.sub.what_if_jobs("HW") if j.approval == change]
    assert sorted(j.trials[0] for j in jobs) == sorted([*challenger, *best]) and {j.private_commit for j in jobs} == {newer} and {j.patch_sha256 for j in jobs} == {None}  # fmt: skip
    lab.investigator.step()
    assert (
        len([j for j in lab.sub.what_if_jobs("HW") if j.approval == change]) == 4
    )  # once
    for (
        job
    ) in jobs:  # re-scored: the arms are now level (and still differ from seed to seed)
        run = job.trials[0]
        write_hw_record(lab, job, run, 0.5 + 0.02 * (run in (challenger[1], best[1])))
    request = next(r for r, _ in lab.sub.approvals() if r.id == change)
    section = owner_section(lab.p.tools, request)
    assert section["flips"]["candidates"] == {"C-P-001-01": "rejected"} and section[
        "candidates"
    ]["now"] == {"C-P-001-01": "accepted"}
    assert set(section["flips"]["runs"].values()) == {"scored"}
    assert "overlaid" not in section


def test_the_planted_answer_compares_each_run_with_the_baseline_method_on_the_same_case(
    lab,
):
    """Planted runs are on one hidden case each (package Z, Z1): the baseline is the do-nothing method's run on that case, never the visible noise runs."""
    private_repo(lab)
    agent, _ = patched_study(lab)
    cases = {"c1": {"problem.case": "c1"}, "c2": {"problem.case": "c2"}}
    write_case_set(lab.p, cases)
    methods = {
        "nothing": {"case": "c1", "baseline": True, "overrides": {"method": "nothing"}, "expected": {"min": 0.0}},
        "faulty": {"case": "c1", "overrides": {"method": "faulty"}, "expected": {"min": 0.0}},
        "careful": {"case": "c1", "overrides": {"method": "careful"}, "expected": {"min": 0.0}},
        "other": {"case": "c2", "overrides": {"method": "other"}, "expected": {"min": 0.0}},
    }  # fmt: skip
    (lab.p.private / "methods").mkdir()
    (lab.p.private / "methods" / "planted.yaml").write_text(yaml.safe_dump(methods))
    version = (
        f"{lab.working_commit}-{lab.sub.provenance['evaluator']['private_commit']}"
    )
    runs = {
        name: plant_run(
            lab.p, "planted", seed, state="counted", batch=f"HB-0000{90 + seed}", version=version,
            overrides={**cases[m["case"]], **m["overrides"]}, cases={m["case"]: {"rel_l2": score}},
        )
        for seed, (name, m, score) in enumerate(
            [("nothing", methods["nothing"], 0.5), ("faulty", methods["faulty"], 0.1), ("careful", methods["careful"], 0.5), ("other", methods["other"], 0.01)]
        )
    }  # fmt: skip
    approval = hidden_request(lab, agent)
    section = owner_section(
        lab.p.tools, next(r for r, _ in lab.sub.approvals() if r.id == approval)
    )
    planted = section["planted"]
    assert (
        planted[runs["faulty"]]["could_get_through"] is True
    )  # 0.1 against its case's baseline 0.5
    assert (
        planted[runs["careful"]]["could_get_through"] is False
        and planted[runs["careful"]]["log_score_minus_baseline"] == 0
    )
    assert (
        planted[runs["nothing"]]["could_get_through"] is False
    )  # the baseline against itself
    assert (
        planted[runs["other"]].startswith("not computed")
        and "c2" in planted[runs["other"]]
    )  # no baseline on c2: not flagged


# ----------------------------------------------------------------------------- the console


def pages(lab, tmp_path):
    """Two consoles of the same lab, logged in: ``(owner, stand_in)``."""
    from test_console import Rig

    rigs = []
    for who in ("professor", "stand_in"):
        rig = Rig(tmp_path / who, who, lab=lab.p)
        assert rig.login().status_code == 303
        rigs.append(rig)
    return rigs


def console_lab(lab):
    """The lab of a study with a dissent, a proposal and an approved hidden request, with hidden runs; return what the pages show."""
    agent, approval, challenger, best = owner_lab(lab)
    lab.call(
        STUDENT,
        "reply_request",
        request="R-0001",
        text="DISSENT-TEXT I think the rule is fine",
        dissent=True,
    )
    submit_study(lab, agent)
    proposal = lab.call(
        POSTDOC,
        "propose_change",
        study="IV-001",
        type="criteria_change",
        case="CASE-TEXT my own case",
    )["approval"]
    return SimpleNamespace(
        hidden=approval, proposal=proposal, runs=[*challenger, *best]
    )


def test_the_owner_sees_the_study_the_case_the_dissents_the_timing_channel_and_the_owner_only_section(
    lab, tmp_path
):
    """The page of an investigator's study shows the owner all of it, including what the stand-in never sees."""
    owner, _ = pages(lab, tmp_path)
    shown = console_lab(lab)
    html = owner.get("/needs").text
    for text in (
        "INVESTIGATION-BODY",
        "CASE-TEXT",
        "DISSENT-TEXT",
        "Owner-only section",
        "written by investigator-IV-001, not checked by the lab",
    ):
        assert text in html, text
    assert shown.proposal in html and "request hash" in html


def test_the_open_hidden_patch_page_states_the_timing_channel_the_hold_the_patch_and_the_replaced_files(
    lab, tmp_path
):
    owner, standin = pages(lab, tmp_path)
    private_repo(lab)
    agent, _ = patched_study(lab)
    hidden_run(lab, 0), hidden_run(lab, 1, batch=2)
    approval = hidden_request(lab, agent)
    html = owner.get("/needs").text
    assert "Timing channel" in html and "agent-written code" in html
    assert "held up to 20 minutes" in html  # 2 hidden runs x the 10-minute timeout
    assert (
        "return 2 * x" in html and "evaluator/evaluate.py" in html
    )  # the patch, and the file the private evaluator replaces
    assert "hidden_patch_run" in html and approval in html
    seen = standin.get("/needs").text
    assert (
        approval not in seen and "hidden_patch_run" not in seen
    )  # the request does not exist for the stand-in
    for text in (
        "Timing channel",
        "return 2 * x",
        "Owner-only section",
        "HW-0",
        "H-0000",
    ):
        assert text not in seen, text
    sha = re.search(
        rf"{approval}.*?request hash <code>([0-9a-f]{{64}})", html, re.S
    ).group(1)
    assert (
        standin.act(
            "/approval", request=approval, sha256=sha, button="approve"
        ).status_code
        == 403
    )
    assert (
        owner.act(
            "/approval", request=approval, sha256=sha, button="approve"
        ).status_code
        == 200
    )
    assert [e["data"] for e in lab.events("approval.decided")] == [
        {"agent": agent.lab_id, "value": "approve"}
    ]  # the investigator learns the outcome only


def test_the_stand_in_may_not_decide_a_study_request_and_never_sees_the_owner_only_section_or_the_storage_line(
    lab, tmp_path
):
    owner, standin = pages(lab, tmp_path)
    shown = console_lab(lab)
    seen = standin.get("/needs").text
    assert (
        "INVESTIGATION-BODY" in seen and "DISSENT-TEXT" in seen and "CASE-TEXT" in seen
    )  # the report, the dissents and the case: both consoles
    assert (
        "Owner-only section" not in seen
        and "hidden outputs kept" not in standin.get("/").text
    )
    assert "hidden outputs kept" in owner.get("/").text
    sha = re.search(
        rf"{shown.proposal}.*?request hash <code>([0-9a-f]{{64}})", seen, re.S
    ).group(1)
    assert (
        standin.act(
            "/approval", request=shown.proposal, sha256=sha, button="approve"
        ).status_code
        == 403
    )
    for run in shown.runs:
        assert run not in seen and f"{HIDDEN_SCORE:.4g}" not in seen


def test_a_closing_report_naming_a_result_under_review_cannot_be_approved_until_the_request_is_decided(
    lab, tmp_path
):
    from autoresearch.records import Report

    owner, _ = pages(lab, tmp_path)
    agent, _ = patched_study(lab)
    submit_study(lab, agent)
    proposal = lab.call(
        POSTDOC, "propose_change", study="IV-001", type="criteria_change", case="c"
    )["approval"]
    lab.p.write_report("RP-009", stage="close", trial_ids=[lab.trial])
    report, body = lab.sub.find(Report, "RP-009")
    append_decision(lab.p.decisions, kind="mark", by="postdoc", target="RP-009", value="accepted_by_postdoc", verdict="good", record_sha256=record_sha256(report, body))  # fmt: skip
    fields = {
        "report": "RP-009",
        "sha256": record_sha256(report, body),
        "button": "approve",
    }
    assert owner.act("/mark", **fields).status_code == 409
    decide(lab, proposal, "reject")
    assert owner.act("/mark", **fields).status_code == 200


# ------------------------------------------------------- nothing hidden reaches an agent


def test_no_agent_facing_value_of_the_new_tools_holds_hidden_material(lab):
    """Every result, view, news item and notebook file the investigator's flow gives an agent, with hidden runs, a candidate, an approved patched hidden scoring and its records."""
    agent, _, challenger, best = owner_lab(lab)
    jobs = lab.sub.what_if_jobs("HW")
    for job in jobs:
        write_hw_record(lab, job, job.trials[0], HIDDEN_SCORE)
    lab.investigator.step()
    shown = []
    arm = arm_runs(lab)
    shown.append(
        lab.call(agent, "what_if", trials=arm, patch=True, candidates=["C-P-001-01"])
    )
    shown.append(lab.call(agent, "what_if", trials=arm, candidates=["C-P-001-01"]))
    shown.append(lab.call(agent, "what_if", run="WI-0001"))
    shown.append(
        lab.call(agent, "what_if", patch=True, hidden=True)
    )  # a second request is refused: the text is the same either way
    lab.call(STUDENT, "reply_request", request="R-0001", text="a dissent", dissent=True)
    shown.append(lab.call(agent, "lab_state"))
    submit_study(lab, agent)
    shown.append(
        lab.call(
            POSTDOC, "propose_change", study="IV-001", type="criteria_change", case="c"
        )
    )
    for name in ("postdoc", "student1-g1"):
        lab.sessions.create(name)
    for who in (agent, lab.agent("postdoc"), lab.agent("student1-g1")):
        shown.append(lab.hook(who))
        shown.append(lab.call(who, "lab_state"))
    shown.append({p.name: p.read_text() for p in lab.p.notebook.rglob("*.md")})
    shown.append(lab.sub.find(Request, "R-0001")[0].model_dump())
    text = json.dumps(shown, default=str)
    for secret in (str(HIDDEN_SCORE)[:6], "0.1234", "HW-0", "HB-0", "approval.needed"):
        assert secret not in text, secret
    for run in (*challenger, *best):
        assert run not in text
    assert not HIDDEN_ID.search(text)
    assert lab.call(agent, "what_if", run="HW-000001")["reason"] == "no trial HW-000001"


def test_the_events_of_the_hidden_request_and_of_a_hw_job_are_hidden_class(lab):
    from autoresearch.pings import Event, event_class

    private_repo(lab)
    agent, _ = patched_study(lab)
    hidden_request(lab, agent)
    (needed,) = lab.events("approval.needed")
    assert event_class(Event(**needed)) == "hidden"
    assert (
        HIDDEN_ID.search("HW-000123")
        and HIDDEN_ID.search("see HW-000123 here")
        and not HIDDEN_ID.search("AHW-000123")
    )


def test_the_owner_sees_the_whole_patch_up_to_the_one_size_limit(lab, tmp_path):
    """The page may not cut a patch that the owner is asked to approve (the limit is ``MAX_PATCH_BYTES``, the same as the filing's)."""
    filler = "".join(f"+# filler line {i:05d} " + "x" * 60 + "\n" for i in range(650))
    big = (
        PATCH.replace("@@ -1,2 +1,2 @@", f"@@ -1,2 +1,{652} @@")
        + filler
        + "+# LAST-LINE-OF-THE-PATCH\n"
    )
    assert (
        40_000 < len(big) <= MAX_PATCH_BYTES and len(big) > 20_000
    )  # more than the usual cut of an agent text on a page
    owner, _ = pages(lab, tmp_path)
    private_repo(lab)
    agent, _ = patched_study(lab, patch=big)
    hidden_request(lab, agent)
    html = owner.get("/needs").text
    assert "LAST-LINE-OF-THE-PATCH" in html and "filler line 00649" in html and "…" not in html.split("<h4>Patch</h4>")[1].split("</pre>")[0]  # fmt: skip


def test_the_digest_leaves_out_a_hidden_patch_request(lab):
    """The one predicate (``Subject.hidden``) that marks ``approval.needed`` hidden also keeps the request out of the digest's open requests."""
    from datetime import UTC, datetime, timedelta

    from autoresearch.digest import write_digest

    private_repo(lab)
    agent, _ = patched_study(lab)
    approval = hidden_request(lab, agent)
    (request,) = [r for r, _ in lab.sub.approvals() if r.id == approval]
    assert request.subject.hidden and request.subject.studied
    (needed,) = lab.events("approval.needed")
    assert needed["data"]["hidden"] is True
    digest = write_digest(lab.sub, lambda: [], datetime.now(UTC) + timedelta(hours=1))
    assert approval not in "".join(
        p.read_text() for p in (lab.sub.notebook / "digests").glob(f"{digest}*")
    )


def test_a_what_if_result_is_refused_with_a_message_when_the_working_commit_changed(
    lab, clock
):
    agent, _ = patched_study(lab)
    arm = arm_runs(lab)
    run = lab.call(agent, "what_if", trials=arm, patch=True)["run"]
    settle(lab, lambda: not lab.sub.what_if_units("WI"), "the units end")
    clock.now += 3600
    lab.investigator.step()
    assert lab.call(agent, "what_if", run=run)["status"] == "done"
    (job,) = lab.sub.what_if_jobs("WI")
    assert (
        job.working_commit == lab.working_commit
    )  # the job keeps the commit it was scored against
    lab.sub.lab = lab.sub.lab.model_copy(update={"project": lab.sub.lab.project.model_copy(update={"working_evaluator": WorkingEvaluator(path="evaluator/evaluate.py", commit=lab.head)})})  # fmt: skip
    refused = lab.call(agent, "what_if", run=run)
    assert (
        refused["ok"] is False
        and refused["code"] == "invalid"
        and "changed after" in refused["reason"]
    )


@pytest.mark.parametrize("lab", [TIMED], indirect=True)
def test_an_hw_unit_cut_by_a_restart_is_ended_as_a_lab_fault_and_the_owner_alone_is_told(
    lab, clock
):
    _, _, (first,) = approved_hidden(lab, runs=1)
    (job,) = lab.sub.what_if_jobs("HW")
    (lab.sub.state_dir / "outputs" / first / "fake_score").write_text("hang")
    settle(lab, lambda: lab.sub.scorer is not None, "the HW- scoring starts")
    assert (
        lab.sub.state_dir / "what_if" / job.id / "started"
    ).is_file()  # written before the container
    lab.sub.close()
    lab.sub.scorer_hold = None
    lab.sub.step()
    (record,) = (lab.sub.state_dir / "what_if" / job.id / first).glob("*.json")
    assert json.loads(record.read_text())[
        "failure"
    ] == "lab_io" and not lab.sub.what_if_units("HW")
    (failed,) = [e for e in lab.events("scorer.failed") if job.id in e["summary"]]
    from autoresearch.pings import Event, event_class

    assert event_class(Event(**failed)) == "hidden"


def test_a_staged_patched_copy_is_named_by_the_whole_hash_of_the_patch(lab):
    """A shorter name could take the staged copy of another patch: the folder carries all 64 digits, the record's version 12."""
    private_repo(lab)
    agent, _ = patched_study(lab)
    lab.call(agent, "what_if", trials=arm_runs(lab), patch=True)
    (job,) = lab.sub.what_if_jobs("WI")
    assert job.patch_sha256 in lab.sub.what_if_version(job, full=True) and job.patch_sha256 not in lab.sub.what_if_version(job)  # fmt: skip


def test_a_decided_hidden_patch_request_reaches_neither_the_digest_nor_the_stand_in_but_its_investigator(
    lab, tmp_path, monkeypatch
):
    """One approved and one rejected: no id, event or decision of either appears in what the digest is built from, in its text, or on the stand-in's pages."""
    from datetime import UTC, datetime, timedelta

    from autoresearch import digest as digest_module

    owner, standin = pages(lab, tmp_path)
    private_repo(lab)
    agent, _ = patched_study(lab)
    ids = []
    for button in ("approve", "reject"):
        approval = hidden_request(lab, agent)
        sha = re.search(
            rf"{approval}.*?request hash <code>([0-9a-f]{{64}})",
            owner.get("/needs").text,
            re.S,
        ).group(1)
        assert (
            owner.act(
                "/approval", request=approval, sha256=sha, button=button, reason="no"
            ).status_code
            == 200
        )
        ids.append(approval)
    assert lab.sub.hidden_requests() == set(ids) and len(ids) == 2
    built = []
    real = digest_module.build_digest
    monkeypatch.setattr(
        digest_module, "build_digest", lambda state: built.append(state) or real(state)
    )
    written = digest_module.write_digest(
        lab.sub, lambda: [], datetime.now(UTC) + timedelta(hours=1)
    )
    (state,) = built
    assert (
        state.events and state.decisions
    )  # the filter leaves the rest of the journal and the log
    assert not {e.subject for e in state.events} & set(ids) and not {
        d.target for d in state.decisions
    } & set(ids)
    assert not [r for r in state.approval_requests if r.id in ids]
    text = "".join(
        p.read_text() for p in (lab.sub.notebook / "digests").glob(f"{written}*")
    )
    seen = (
        standin.get("/timeline").text
        + standin.get("/needs").text
        + standin.get("/").text
    )
    for secret in (*ids, "hidden_patch_run"):
        assert secret not in text and secret not in seen, secret
    assert {
        e["data"]["value"]
        for e in lab.events("approval.decided")
        if e["subject"] in ids
    } == {"approve", "reject"}  # the investigator learns each outcome
    assert {
        e["data"]["agent"]
        for e in lab.events("approval.decided")
        if e["subject"] in ids
    } == {agent.lab_id}
