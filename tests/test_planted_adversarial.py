"""Adversarial review of package Z, task Z1 (planted runs on one hidden case; the owner's planted comparison).

Each test pins behaviour the review checked; those that showed a defect were ``xfail(strict=True)`` until it was fixed.
Everything is made up: the lab, its two cases and its planted methods (never a real one).
"""

from __future__ import annotations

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


def test_a_planted_run_holds_the_inputs_of_its_own_case_only(tmp_path):
    rig = make_p2(tmp_path)
    rig.sub.step()
    for t in by_kind(rig, "planted"):
        case = METHODS[method_of(rig.sub.runs[t])]["case"]
        held = sorted(p.name for p in (rig.root / "trials" / t / "cases").iterdir())
        assert held == [case], f"{t} on {case} holds {held}"


# ---- planted.yaml: a malformed file fails at load, as one bad_methods -------------------------


def test_bounds_with_min_above_max_are_one_bad_methods_at_load(tmp_path):
    rig = bad_file(
        tmp_path, lambda m: m["leaky"].update(expected={"min": 0.9, "max": 0.1})
    )
    [failed] = events_named(rig, "planted.failed")
    assert failed["data"]["reason"] == "bad_methods" and by_kind(rig, "planted") == []


def test_a_nan_bound_is_one_bad_methods_at_load(tmp_path):
    rig = bad_file(
        tmp_path, lambda m: m["leaky"].update(expected={"max": float("nan")})
    )
    [failed] = events_named(rig, "planted.failed")
    assert failed["data"]["reason"] == "bad_methods" and by_kind(rig, "planted") == []


def test_an_override_value_hydra_cannot_take_is_one_bad_methods_at_load(tmp_path):
    rig = bad_file(
        tmp_path, lambda m: m["leaky"]["overrides"].update(method="two words")
    )
    [failed] = events_named(rig, "planted.failed")
    assert failed["data"]["reason"] == "bad_methods" and by_kind(rig, "planted") == []
    assert len(by_kind(rig, "noise")) == 4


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


def owner_planted(lab, methods, scores, problems=None, broken=None):  # noqa: F811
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
    if broken is not None:  # the file changes after the runs exist
        (lab.p.private / "methods" / "planted.yaml").write_text(broken)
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


def test_a_negative_score_is_not_computed_and_does_not_break_the_page(lab):  # noqa: F811
    runs, planted = owner_planted(lab, METHODS2, {"nothing": 0.5, "faulty": -0.1})
    assert planted[runs["faulty"]].startswith("not computed")


def test_the_owners_page_says_an_unusable_file_is_unusable_and_sends_no_event(lab):  # noqa: F811
    runs, planted = owner_planted(
        lab, METHODS2, {"nothing": 0.5, "faulty": 0.1}, broken="[not, a, mapping]\n"
    )
    assert set(planted) == set(runs.values()) and all("planted methods file is unusable" in v for v in planted.values())  # fmt: skip
    assert (
        "planted.failed" not in lab.p.events.path.read_text()
    )  # only the step tells the owner, once


def test_a_run_whose_method_left_the_file_is_not_computed_and_names_no_case(lab):  # noqa: F811
    only_faulty = {k: v for k, v in METHODS2.items() if k == "faulty"}
    runs, planted = owner_planted(
        lab,
        METHODS2,
        {"nothing": 0.5, "faulty": 0.1},
        broken=yaml.safe_dump(only_faulty),
    )
    assert (
        planted[runs["nothing"]]
        == "not computed: the run's method is not in the planted methods file"
    )
