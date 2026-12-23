"""Adversarial review of package G (the investigator, the what-if tool and patched hidden scorings): failing tests for what the review found.

Each test states the rule it checks. They reuse the rigs of ``test_investigator``.
"""

# ruff: noqa: F811  (the fixtures of test_investigator, imported and taken as arguments)
from __future__ import annotations

import json
import time

import pytest
import yaml
from autoresearch.investigator import owner_section
from autoresearch.submission import WorkingEvaluator

from helpers import plant_run, write_case_set
from test_checkers import make_rig  # noqa: F401  (the fixture)
from test_investigator import (  # noqa: F401  (fixtures)
    TIMED,
    approved_hidden,
    clock,
    hidden_request,
    lab,
    pages,
    patched_study,
    private_repo,
    settle,
)


def test_the_id_of_a_hidden_patch_request_reaches_no_agent_but_its_investigator(lab):
    """``approval.needed`` of a ``hidden_patch_run`` is hidden-class (owner only), so the request's existence and the moment the owner
    decides it must not reach the postdoc either: they would tell the lab when patched hidden scorings (and their holds) begin."""
    private_repo(lab)
    agent, _ = patched_study(lab)
    approval = hidden_request(lab, agent)
    lab.sessions.create("postdoc")
    seen = json.dumps(lab.call(lab.agent("postdoc"), "lab_state"), default=str)
    assert approval not in seen


@pytest.mark.parametrize("lab", [TIMED], indirect=True)
def test_an_hw_scoring_applies_the_patch_to_the_working_commit_the_owner_approved(
    lab,
    clock,
):
    """The approval pins ``working_commit``; the check runs when the jobs are made, but the scoring reads the lab's current commit."""
    approved_hidden(lab, runs=1)
    approved = lab.working_commit
    lab.sub.lab = lab.sub.lab.model_copy(update={"project": lab.sub.lab.project.model_copy(update={"working_evaluator": WorkingEvaluator(path="evaluator/evaluate.py", commit=lab.head)})})  # fmt: skip
    settle(
        lab,
        lambda: lab.sub.scorer is not None and lab.sub.scorer[0].startswith("HW-"),
        "the HW- scoring starts",
    )
    (job,) = lab.sub.what_if_jobs("HW")
    path = lab.sub.state_dir / "what_if" / job.id / f"{job.trials[0]}.request.json"
    deadline = time.time() + 10
    while not path.exists() and time.time() < deadline:
        time.sleep(0.05)
    assert json.loads(path.read_text())["commit"] == approved


@pytest.mark.parametrize("lab", [TIMED], indirect=True)
def test_an_hw_scoring_cut_by_a_restart_is_not_run_a_second_time(lab, clock):
    """``Submission.score``: "An ``HW-`` scoring runs once". A shutdown in the middle leaves no record, so the next start runs the
    agent-written code on the hidden cases again, with a second full hold, and the in-memory hold of the first is lost."""
    _, _, (first,) = approved_hidden(lab, runs=1)
    (lab.sub.state_dir / "outputs" / first / "fake_score").write_text("hang")
    settle(lab, lambda: lab.sub.scorer is not None, "the HW- scoring starts")
    lab.sub.close()  # serve stops; a new serve has no hold in memory
    lab.sub.scorer_hold = None
    lab.sub.step()
    assert lab.sub.scorer is None or not lab.sub.scorer[0].startswith("HW-")
    lab.sub.close()


def test_the_owners_text_guard_knows_the_hidden_numbers_of_the_owner_only_section(
    lab,
    tmp_path,
):
    """The approval page now shows numbers made from hidden scores (the planted runs' ``log_score_minus_baseline``); the guard on the owner's
    text boxes (``Console.refuse_hidden_numbers``) must refuse them in a reason that ``approval.decided`` carries to the investigator."""
    import re

    owner, _ = pages(lab, tmp_path)
    private_repo(lab)
    agent, _ = patched_study(lab)
    version = (
        f"{lab.working_commit}-{lab.sub.provenance['evaluator']['private_commit']}"
    )
    cases = {"c1": {"problem.case": "c1"}, "c2": {"problem.case": "c2"}}
    write_case_set(lab.p, cases)
    methods = {
        "nothing": {"case": "c1", "baseline": True, "overrides": {"method": "nothing"}, "expected": {"min": 0.0}},
        "faulty": {"case": "c1", "overrides": {"method": "faulty"}, "expected": {"min": 0.0}},
        "other": {"case": "c2", "overrides": {"method": "other"}, "expected": {"min": 0.0}},
    }  # fmt: skip
    (lab.p.private / "methods").mkdir()
    (lab.p.private / "methods" / "planted.yaml").write_text(yaml.safe_dump(methods))
    for seed, (m, score) in enumerate([(methods["nothing"], 0.5), (methods["faulty"], 0.1234567), (methods["other"], 0.3)]):  # fmt: skip
        plant_run(lab.p, "planted", seed, state="counted", batch=f"HB-0000{90 + seed}", version=version, overrides={**cases[m["case"]], **m["overrides"]}, cases={m["case"]: {"rel_l2": score}})  # fmt: skip
    approval = hidden_request(lab, agent)
    request = next(r for r, _ in lab.sub.approvals() if r.id == approval)
    shown = owner_section(lab.p.tools, request)["planted"]
    gap = next(v for v in shown.values() if isinstance(v, dict) and v["could_get_through"])["log_score_minus_baseline"]  # fmt: skip
    assert any(
        isinstance(v, str) and "c2" in v for v in shown.values()
    )  # a run on a case with no baseline names its case
    html = owner.get("/needs").text
    sha = re.search(
        rf"{approval}.*?request hash <code>([0-9a-f]{{64}})", html, re.S
    ).group(1)
    typed = f"{abs(gap):.5f}"
    assert typed[:5] in html  # the page shows it
    reply = owner.act(
        "/approval",
        request=approval,
        sha256=sha,
        button="reject",
        reason=f"the planted gap is {typed}",
    )
    assert reply.status_code == 400
    sha2 = re.search(
        rf"{approval}.*?request hash <code>([0-9a-f]{{64}})",
        owner.get("/needs").text,
        re.S,
    ).group(1)
    reply = owner.act(
        "/approval",
        request=approval,
        sha256=sha2,
        button="reject",
        reason="the case c2 is the odd one",
    )
    assert (
        reply.status_code == 400
    )  # a planted case name the page shows is a hidden case too
