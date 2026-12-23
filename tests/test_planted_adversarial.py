"""Adversarial review of package Z, task Z1 (planted runs on one hidden case; the owner's planted comparison).

Tests marked ``xfail(strict=True)`` show a defect found in review; the others pin behaviour the review checked and found sound.
Everything is made up: the lab, its two cases and its planted methods (never a real one).
"""

from __future__ import annotations

import pytest
import yaml
from autoresearch.investigator import owner_section

from helpers import plant_run, write_case_set
from test_baseline import (  # noqa: F401  (crafted_child is an autouse fixture there; imported so it applies here too)
    CASES,
    METHODS,
    by_kind,
    crafted_child,
    events_named,
    make_p2,
    method_of,
)
from test_checkers import make_rig  # noqa: F401  (the fixture behind ``lab``)
from test_investigator import (  # noqa: F401  (``lab`` is a fixture)
    hidden_request,
    lab,
    patched_study,
    private_repo,
)


def bad_file(tmp_path, change):
    """A phase 2 rig whose ``planted.yaml`` is METHODS after ``change``; two passes and a restart; return the rig."""
    rig = make_p2(tmp_path)
    methods = yaml.safe_load((rig.private / "methods" / "planted.yaml").read_text())
    change(methods)
    (rig.private / "methods" / "planted.yaml").write_text(yaml.safe_dump(methods))
    rig.sub.step()
    rig.sub.step()
    rig.reopen().step()
    return rig


# ---- a planted run's folder: one hidden case -------------------------------------------------


@pytest.mark.xfail(
    strict=True,
    reason="Z1 review: open_problems copies the case set's whole inputs/ into every planted run (submission.py, plan in "
    "open_problems), so a run on one case is mounted at /cases with the inputs of every hidden case; the docstrings of "
    "PlantedMethod and create_run say the run carries 'that case's inputs'",
)
def test_a_planted_run_holds_the_inputs_of_its_own_case_only(tmp_path):
    rig = make_p2(tmp_path)
    rig.sub.step()
    for t in by_kind(rig, "planted"):
        case = METHODS[method_of(rig.sub.runs[t])]["case"]
        held = sorted(p.name for p in (rig.root / "trials" / t / "cases").iterdir())
        assert held == [case], f"{t} on {case} holds {held}"


# ---- planted.yaml: a malformed file fails at load, as one bad_methods -------------------------


@pytest.mark.xfail(
    strict=True,
    reason="Z1 review: PlantedMethod does not check that expected.min <= expected.max; such a method loads and every run of it "
    "is a wrong_answer at check time instead of one bad_methods at load",
)
def test_bounds_with_min_above_max_are_one_bad_methods_at_load(tmp_path):
    rig = bad_file(
        tmp_path, lambda m: m["leaky"].update(expected={"min": 0.9, "max": 0.1})
    )
    [failed] = events_named(rig, "planted.failed")
    assert failed["data"]["reason"] == "bad_methods" and by_kind(rig, "planted") == []


@pytest.mark.xfail(
    strict=True,
    reason="Z1 review: PlantedMethod accepts a NaN bound (pydantic allows nan by default); every comparison with NaN is false, "
    "so the method can never pass and the error shows only at check time",
)
def test_a_nan_bound_is_one_bad_methods_at_load(tmp_path):
    rig = bad_file(
        tmp_path, lambda m: m["leaky"].update(expected={"max": float("nan")})
    )
    [failed] = events_named(rig, "planted.failed")
    assert failed["data"]["reason"] == "bad_methods" and by_kind(rig, "planted") == []


@pytest.mark.xfail(
    strict=True,
    reason="Z1 review: planted_methods checks override values only by type, not with trial.override_arg; a value with a space "
    "loads, then add_batch raises ValueError out of open_problems, so Submission.step raises at every pass (the upload after it "
    "never runs) instead of one bad_methods at load",
)
def test_an_override_value_hydra_cannot_take_is_one_bad_methods_at_load(tmp_path):
    rig = bad_file(
        tmp_path, lambda m: m["leaky"]["overrides"].update(method="two words")
    )
    [failed] = events_named(rig, "planted.failed")
    assert failed["data"]["reason"] == "bad_methods" and by_kind(rig, "planted") == []
    assert len(by_kind(rig, "noise")) == 4


@pytest.mark.xfail(
    strict=True,
    reason="Z1 review: the clash check compares raw keys, so '+problem.case' (a key override_arg allows) passes as not a key "
    "of the case; the run is made with two settings of the case key",
)
def test_a_plus_prefixed_case_key_is_a_clash_too(tmp_path):
    rig = bad_file(
        tmp_path, lambda m: m["leaky"]["overrides"].update({"+problem.case": "c2"})
    )
    [failed] = events_named(rig, "planted.failed")
    assert (
        failed["data"]["reason"] == "bad_methods"
        and "keys of its case" in failed["data"]["error"]
    )


# ---- the owner's planted comparison -----------------------------------------------------------


def owner_planted(lab, methods, scores, problems=None):  # noqa: F811
    """Write ``methods``, plant one scored run of each (``scores[name]`` on its case, in ``problems[name]`` or P-001); return (runs, section["planted"])."""
    private_repo(lab)
    agent, _ = patched_study(lab)
    write_case_set(lab.p, CASES)
    (lab.p.private / "methods").mkdir()
    (lab.p.private / "methods" / "planted.yaml").write_text(yaml.safe_dump(methods))
    version = (
        f"{lab.working_commit}-{lab.sub.provenance['evaluator']['private_commit']}"
    )
    runs = {
        name: plant_run(lab.p, "planted", seed, state="counted", batch=f"HB-0000{90 + seed}", version=version,
                        problem=(problems or {}).get(name, "P-001"),
                        overrides={**CASES[m["case"]], **m["overrides"]}, cases={m["case"]: {"rel_l2": scores[name]}})
        for seed, (name, m) in enumerate(methods.items())
    }  # fmt: skip
    approval = hidden_request(lab, agent)
    section = owner_section(
        lab.p.tools, next(r for r, _ in lab.sub.approvals() if r.id == approval)
    )
    return runs, section["planted"]


METHODS2 = {
    "nothing": {"case": "c1", "baseline": True, "overrides": {"method": "nothing"}, "expected": {"min": 0.0}},
    "faulty": {"case": "c1", "overrides": {"method": "faulty"}, "expected": {"min": 0.0}},
}  # fmt: skip


def test_a_baseline_run_of_another_problem_is_not_the_baseline(lab):  # noqa: F811
    runs, planted = owner_planted(
        lab, METHODS2, {"nothing": 0.5, "faulty": 0.1}, problems={"nothing": "P-002"}
    )
    assert runs["nothing"] not in planted and planted[runs["faulty"]].startswith(
        "not computed"
    )


def test_a_zero_baseline_score_is_not_computed(lab):  # noqa: F811
    runs, planted = owner_planted(lab, METHODS2, {"nothing": 0.0, "faulty": 0.1})
    assert planted[runs["faulty"]].startswith("not computed")


@pytest.mark.xfail(
    strict=True,
    raises=ValueError,
    reason="Z1 review: owner_section takes math.log of any truthy score (investigator.py, the planted loop); a negative score "
    "(the scorer checks finiteness, not sign) raises 'math domain error', which breaks the owner's page and the guard on "
    "the owner's text boxes (console.refuse_hidden_numbers) while the request is open",
)
def test_a_negative_score_is_not_computed_and_does_not_break_the_page(lab):  # noqa: F811
    runs, planted = owner_planted(lab, METHODS2, {"nothing": 0.5, "faulty": -0.1})
    assert planted[runs["faulty"]].startswith("not computed")
