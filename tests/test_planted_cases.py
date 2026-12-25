"""Package Z, task Z1: a planted run runs on one hidden case and is scored like a ``full_eval`` run (spec Sec. 5.5.5; D-131).

Everything is made up: the lab, its two cases and the private evaluator (written here, never the real one). The evaluator
follows the real one's rule, which these tests rely on: it takes the case from the run's own ``overrides`` and refuses a run that
is not on exactly one case of the set.
"""

from __future__ import annotations

import itertools
import json

import numpy as np
import pytest
import yaml
from autoresearch import scorer, trial
from autoresearch.pings import Event, emit, event_class
from autoresearch.records import WhatIfJob
from autoresearch.trial import utc_now

from helpers import plant_run
from test_baseline import (  # noqa: F401  (crafted_child is an autouse fixture there; imported so it applies here too)
    BEST,
    CASES,
    METHODS,
    RIGHT,
    by_kind,
    crafted_child,
    events_named,
    journal,
    make_p2,
    method_of,
    planted_grade,
    play,
)

EVALUATOR = """\
import itertools
import json

SCORE = {"wrong_pde": 0.9, "no_training": 0.8, "leaky": 0.005}  # inside the bounds of METHODS (tests/test_baseline.py)


def evaluate(arrays, trial, refs):
    wanted = {k: v for k, v in trial["overrides"].items() if k.startswith("problem.")}
    cases = {p.parent.name: json.loads(p.read_text()) for p in sorted(refs.glob("*/problem.json"))}
    names = [name for name, problem in cases.items() if problem == wanted]
    if len(names) != 1:
        raise RuntimeError(f"the run is on {len(names)} hidden cases, expected exactly one: {wanted}")
    return {"cases": {names[0]: {"rel_l2": SCORE[trial["overrides"]["method"]]}}, "checks": {}}
"""


def planted_runs(lab):
    """The planted runs by method name."""
    return {method_of(lab.sub.runs[t]): t for t in by_kind(lab, "planted")}


def step_command(lab, trial_id):
    return trial.step_command(
        lab.root,
        lab.root / "trials" / trial_id,
        lab.root / "podman",
        2048,
        ["--network=none"],
        "n",
    )


# ---- test 1: the run carries its case's overrides and inputs --------------------------------


def test_a_planted_run_carries_its_cases_overrides_and_inputs_and_mounts_both_folders(
    tmp_path,
):
    lab = make_p2(tmp_path)
    (lab.cases / "inputs" / ".gitkeep").write_text(
        ""
    )  # a file named after no case: shared by every case
    lab.sub.step()
    for name, t in planted_runs(lab).items():
        case = METHODS[name]["case"]
        spec = json.loads((lab.root / "trials" / t / "inputs.json").read_text())
        assert spec["overrides"] == {**CASES[case], **METHODS[name]["overrides"]}
        assert lab.sub.runs[t].overrides == [
            f"problem.case={case}",
            f"method={name}",
        ]  # the case's first, in one fixed order
        assert (
            lab.root / "trials" / t / "cases" / case / "input.txt"
        ).is_file()  # its own case's inputs only; a shared file at the top of inputs/ stays
        held = sorted(q.name for q in (lab.root / "trials" / t / "cases").iterdir())
        assert held == sorted([".gitkeep", case])
        assert (lab.root / "trials" / t / "methods" / "planted.yaml").is_file()
        assert not (lab.root / "trials" / t / "refs").exists()
        argv = step_command(lab, t)
        mounts = [a for prev, a in itertools.pairwise(argv) if prev == "-v"]
        assert f"{lab.root / 'trials' / t}/cases:/cases:ro" in mounts and f"{lab.root / 'trials' / t}/methods:/private:ro" in mounts  # fmt: skip
        assert argv.count("PYTHONPATH=/private") == 1


def test_an_h_or_t_run_with_methods_is_still_refused_and_an_h_run_keeps_its_one_mount(
    tmp_path,
):
    lab = make_p2(tmp_path)
    lab.sub.step()
    noise = by_kind(lab, "noise")[0]
    hidden = lab.sub.add_batch("full_eval", template="poisson", overrides=CASES["c1"], seeds=[0], steps=100, commit=BEST, branch="main", src=lab.sub.case_dir / "inputs")[0]  # fmt: skip
    for kind_id in (noise, hidden):
        (lab.root / "trials" / kind_id / "methods").mkdir()
        with pytest.raises(ValueError, match="only for a real folder"):
            step_command(lab, kind_id)
    (lab.root / "trials" / hidden / "methods").rmdir()
    argv = step_command(lab, hidden)
    assert "PYTHONPATH=/private" not in argv and not any(
        a.endswith(":/private:ro") for a in argv
    )
    (lab.root / "trials" / noise / "methods").rmdir()
    (lab.root / "trials" / noise / "cases").mkdir()
    with pytest.raises(ValueError, match="only for a real folder"):
        step_command(lab, noise)  # cases/ too is for H- and L- runs only


def test_a_source_folder_pair_is_only_for_a_planted_run_with_both_folders(tmp_path):
    lab = make_p2(tmp_path, methods={})
    lab.sub.step()
    both = {"cases": lab.sub.case_dir / "inputs", "methods": lab.sub.case_dir / "refs"}
    for kind, src in (("full_eval", both), ("planted", {"cases": both["cases"]}), ("planted", {**both, "refs": both["cases"]})):  # fmt: skip
        before = sorted(p.name for p in (lab.root / "trials").iterdir())
        with pytest.raises(ValueError, match="only for a planted run"):
            lab.sub.add_batch(kind, template="poisson", overrides={}, seeds=[0], steps=100, commit=BEST, branch="main", src=src)  # fmt: skip
        assert sorted(p.name for p in (lab.root / "trials").iterdir()) == before


# ---- test 2: a method that names no case, or overrides a case key, is one bad_methods --------


@pytest.mark.parametrize(
    ("change", "words"),
    [
        (lambda m: m["leaky"].update(case="nowhere"), "not in the case set"),
        (
            lambda m: m["leaky"]["overrides"].update({"problem.case": "c2"}),
            "keys of its case",
        ),
        (lambda m: m["leaky"].pop("case"), "case"),
        (
            lambda m: m.update(
                nil_a={
                    **m["leaky"],
                    "baseline": True,
                    "overrides": {"method": "nil_a"},
                },
                nil_b={
                    **m["leaky"],
                    "baseline": True,
                    "overrides": {"method": "nil_b"},
                },
            ),
            "baseline planted methods are on the same case",
        ),
        (
            lambda m: m.update(twin={**m["leaky"], "expected": {"min": 0.1}}),
            "same overrides on the same case",
        ),
    ],
)
def test_a_method_with_an_unknown_case_a_case_key_or_no_case_is_one_bad_methods_and_no_planted_run(
    tmp_path, change, words
):
    lab = make_p2(tmp_path)
    methods = yaml.safe_load((lab.private / "methods" / "planted.yaml").read_text())
    change(methods)
    (lab.private / "methods" / "planted.yaml").write_text(yaml.safe_dump(methods))
    lab.sub.step()
    lab.sub.step()
    lab.reopen().step()  # every pass, and a restart
    [failed] = events_named(lab, "planted.failed")
    assert (
        failed["data"]["reason"] == "bad_methods" and words in failed["data"]["error"]
    )
    assert (
        by_kind(lab, "planted") == [] and len(by_kind(lab, "noise")) == 4
    )  # the noise runs do not need the file


def test_methods_need_a_complete_case_set_but_noise_runs_and_a_lab_without_methods_do_not(
    tmp_path,
):
    lab = make_p2(tmp_path)
    (lab.cases / "cases.yaml").unlink()
    lab.sub.step()
    [failed] = events_named(lab, "planted.failed")
    assert (
        failed["data"]["reason"] == "bad_methods"
        and "is not complete" in failed["data"]["error"]
    )
    assert by_kind(lab, "planted") == [] and len(by_kind(lab, "noise")) == 4
    bare = make_p2(tmp_path / "bare", methods={})
    (bare.cases / "cases.yaml").unlink()
    bare.sub.step()
    assert (
        events_named(bare, "planted.failed") == [] and len(by_kind(bare, "noise")) == 4
    )


# ---- test 3: the check finds the method of a merged-override run ------------------------------


def test_the_planted_check_matches_runs_by_case_and_overrides_so_one_method_may_run_on_two_cases(
    tmp_path,
):
    twins = {
        "on_c1": {
            "case": "c1",
            "overrides": {"method": "same"},
            "expected": {"min": 0.5},
        },
        "on_c2": {
            "case": "c2",
            "overrides": {"method": "same"},
            "expected": {"max": 0.5},
        },
    }
    lab = make_p2(tmp_path, methods=twins)
    lab.sub.step()
    by_case = {next(o for o in lab.sub.runs[t].overrides if o.startswith("problem.case=")): t for t in by_kind(lab, "planted")}  # fmt: skip
    assert len(by_case) == 2

    def grade(
        lab, t
    ):  # on c1 a high score is right, on c2 a low one: a run matched to the wrong twin fails
        value = 0.9 if t == by_case["problem.case=c1"] else 0.1
        return {"status": "ok", "cases": {"c1": {"rel_l2": value}}}

    play(lab, grade)
    lab.sub.step()
    assert events_named(lab, "planted.failed") == []


def test_a_baseline_method_is_matched_like_any_other_and_may_be_repeated_on_each_case(
    tmp_path,
):
    nil = {"overrides": {"method": "nil"}, "baseline": True, "expected": {"min": 0.5}}
    lab = make_p2(
        tmp_path,
        methods={"nil_c1": {"case": "c1", **nil}, "nil_c2": {"case": "c2", **nil}},
    )
    play(
        lab,
        lambda lab, t: {
            "status": "ok",
            "cases": {
                "c1": {
                    "rel_l2": 0.9
                    if "problem.case=c1" in lab.sub.runs[t].overrides
                    else 0.1
                }
            },
        },
    )
    lab.sub.step()
    [failed] = events_named(
        lab, "planted.failed"
    )  # the baseline on c2 scored outside its bounds: the ordinary check
    assert (
        failed["data"]["reason"] == "wrong_answer"
        and failed["data"]["method"] == "nil_c2"
    )


def test_a_planted_score_outside_the_bounds_of_its_method_is_wrong_answer(tmp_path):
    lab = make_p2(tmp_path)
    play(lab, planted_grade({**RIGHT, "no_training": 0.1}))
    lab.sub.step()
    [failed] = events_named(lab, "planted.failed")
    assert (
        failed["data"]["reason"] == "wrong_answer"
        and failed["data"]["method"] == "no_training"
    )
    assert failed["subject"] == planted_runs(lab)["no_training"]


# ---- test 4: scored through the scorer with an evaluator that wants exactly one case ----------


def test_planted_runs_are_scored_by_an_evaluator_that_refuses_a_run_not_on_exactly_one_case(
    tmp_path,
):
    lab = make_p2(tmp_path)
    for name, problem in CASES.items():
        (lab.cases / "refs" / name / "problem.json").write_text(json.dumps(problem))
    (tmp_path / "eval").mkdir()
    (tmp_path / "eval" / "full_eval.py").write_text(EVALUATOR)

    def evaluate(run_inputs, trial_id, result):
        request = {"trial_id": trial_id, "trial": run_inputs, "evaluator": "full_eval.py", "version": "v1", "case_set": "sel-v1"}  # fmt: skip
        result.mkdir(parents=True)
        out = lab.root / "trials" / trial_id / "out"
        np.save(out / "u.npy", np.zeros(2))
        return scorer.score_outputs(request, in_dir=out, eval_dir=tmp_path / "eval", refs_dir=lab.cases / "refs", result_dir=result)  # fmt: skip

    def grade(lab, t):
        if (
            lab.sub.runs[t].kind != "planted"
        ):  # the visible noise runs are scored by the working evaluator, not this one
            return {"status": "ok", "cases": {c: {"rel_l2": 0.1} for c in CASES}}
        record = evaluate(
            json.loads((lab.root / "trials" / t / "inputs.json").read_text()),
            t,
            tmp_path / "results" / t,
        )
        return {"status": record["status"], "cases": record["cases"]}

    played = play(lab, grade)
    lab.sub.step()
    planted = by_kind(lab, "planted")
    assert set(planted) <= set(played)
    assert {lab.sub.state(t) for t in planted} == {"scored"} and events_named(
        lab, "planted.failed"
    ) == []
    for name, t in planted_runs(lab).items():
        [record] = (lab.sub.state_dir / "runs" / t / "scores").glob("*.json")
        assert list(json.loads(record.read_text())["cases"]) == [
            METHODS[name]["case"]
        ]  # one case, the method's
    # what a planted run carried before this task (the method's overrides alone) is what the evaluator refuses
    alone = json.loads((lab.root / "trials" / planted[0] / "inputs.json").read_text())
    alone["overrides"] = METHODS[method_of(lab.sub.runs[planted[0]])]["overrides"]
    with pytest.raises(RuntimeError, match="expected exactly one"):
        evaluate(alone, planted[0], tmp_path / "results" / "alone")


# ---- D-185: a check is made once, and a restart or a new evaluator version does not undo it ---------


def forget_the_passes(lab):
    """Take the ``planted.passed`` events out of the journal: the lab before D-185 wrote none, and its failures stand alone."""
    path = lab.events.path
    path.write_text("".join(line + "\n" for line in path.read_text().splitlines() if '"planted.passed"' not in line))  # fmt: skip


def failure(lab, t, **data):
    """Write a ``planted.failed`` event of run ``t`` as the lab did before D-185 (``data`` overrides the no-score ``wrong_answer``)."""
    emit(lab.events, "planted.failed", t, "an earlier check", data={"hidden": True, "reason": "wrong_answer", "method": method_of(lab.sub.runs[t]), "score": None, "expected": {}, **data})  # fmt: skip


def test_a_restart_with_another_evaluator_version_finds_the_scores_and_a_passed_check_is_not_repeated(
    tmp_path,
):
    lab = make_p2(tmp_path)
    play(lab, planted_grade(RIGHT))
    again = (
        lab.reopen()
    )  # the records are named with the old private commit; this start has a new one
    again.provenance = {**again.provenance, "evaluator": {**again.provenance["evaluator"], "private_commit": "d" * 40}}  # fmt: skip
    again.step()
    assert events_named(lab, "planted.failed") == []
    assert sorted(e["subject"] for e in events_named(lab, "planted.passed")) == sorted(by_kind(lab, "planted"))  # fmt: skip
    lab.reopen().step()
    lab.reopen().step()
    assert len(events_named(lab, "planted.passed")) == len(METHODS) and events_named(lab, "planted.failed") == []  # fmt: skip


def test_a_failure_that_found_no_score_is_checked_again_once_and_a_wrong_score_is_not(
    tmp_path,
):
    lab = make_p2(tmp_path)
    play(lab, planted_grade(RIGHT))
    runs = planted_runs(lab)
    forget_the_passes(lab)
    failure(
        lab, runs["wrong_pde"]
    )  # the false failure of D-185: the run is scored, the record was looked for under another name
    failure(lab, runs["no_training"], score=0.1, expected={"min": 0.5})  # a real one
    for _ in range(3):
        lab.reopen().step()
    passed = {e["subject"] for e in events_named(lab, "planted.passed")}
    assert passed == {
        runs["wrong_pde"],
        runs["leaky"],
    }  # the real failure's run is not checked again
    assert [e["subject"] for e in events_named(lab, "planted.failed")] == [runs["wrong_pde"], runs["no_training"]]  # fmt: skip


def test_a_scored_run_with_no_record_at_all_fails_the_second_check_once_and_is_then_left_alone(
    tmp_path,
):
    lab = make_p2(tmp_path)
    play(lab, planted_grade(RIGHT))
    t = planted_runs(lab)["leaky"]
    forget_the_passes(lab)
    failure(lab, t)
    for record in (lab.sub.state_dir / "runs" / t / "scores").glob("*.json"):
        record.unlink()  # a lost record: the second check finds nothing either
    for _ in range(3):
        lab.reopen().step()
    again = [e for e in events_named(lab, "planted.failed") if e["subject"] == t]
    assert [e["data"].get("rechecked") for e in again] == [None, True]
    assert t not in {e["subject"] for e in events_named(lab, "planted.passed")}


def test_a_failure_written_after_d_185_with_no_score_is_not_checked_again(tmp_path):
    lab = make_p2(tmp_path)
    play(lab, planted_grade(RIGHT))
    t = planted_runs(lab)["leaky"]
    forget_the_passes(lab)
    for record in (lab.sub.state_dir / "runs" / t / "scores").glob("*.json"):
        record.unlink()  # a scored run that has no record: the check of this code fails it, with a ``rechecked`` mark
    for _ in range(4):
        lab.reopen().step()
    assert [e["subject"] for e in events_named(lab, "planted.failed")] == [t]


def test_a_score_record_that_cannot_be_read_is_skipped_with_a_warning_that_names_it(
    tmp_path, caplog
):
    lab = make_p2(tmp_path)
    play(lab, planted_grade(RIGHT))
    t = planted_runs(lab)["leaky"]
    scores = lab.sub.state_dir / "runs" / t / "scores"
    good = lab.sub.score_record(t)
    (scores / "0-truncated.json").write_text('{"status": "ok", "cases": {"c1"')
    (scores / "0-no-time.json").write_text('{"status": "ok", "cases": {}}')
    with caplog.at_level("WARNING"):
        assert lab.sub.score_record(t) == good
        assert lab.sub.score_record(t) == good
    assert "0-truncated.json" in caplog.text and "0-no-time.json" in caplog.text
    told = events_named(lab, "lab.io")  # once for each file, hidden class
    assert sorted(e["data"]["file"] for e in told) == [
        "0-no-time.json",
        "0-truncated.json",
    ]
    assert all(event_class(Event.model_validate(e)) == "hidden" for e in told)


def test_the_record_name_of_a_hidden_kind_follows_the_private_evaluator_setting(
    tmp_path,
):
    lab = make_p2(tmp_path)
    lab.sub.step()
    hidden, visible = by_kind(lab, "planted")[0], by_kind(lab, "noise")[0]
    before = lab.sub.record_name(hidden)
    project = lab.sub.lab.project.model_copy(
        update={"private_evaluator": "evaluator/other.py"}
    )
    lab.sub.lab = lab.sub.lab.model_copy(update={"project": project})
    assert lab.sub.record_name(hidden) != before and before.startswith(lab.sub.record_name(visible))  # fmt: skip
    job = WhatIfJob(id="HW-000001", created_at=utc_now(), problem="P-001", trials=["H-000001"], patch_sha256=None, working_commit="a" * 40, approval="AR-000001", private_commit="b" * 40)  # fmt: skip
    assert lab.sub.what_if_version(job) == "a" * 40 + "-" + lab.sub.private_version(
        "b" * 40
    )  # one rule for both


def test_a_reload_while_a_scoring_is_in_flight_still_finds_its_record(tmp_path):
    """D-185: the record is read by the name in the request, not by the versions of the start that is current when the child ends."""
    lab = make_p2(tmp_path)
    version = "a" * 40 + "-" + "e" * 40 + "-12345678"
    t = plant_run(lab, "planted", 0, state="running", batch="HB-000090", version=version, cases={"c1": {"rel_l2": 0.1}})  # fmt: skip
    lab.sub.move([t], "finished")

    class Ended:
        returncode, timed_out, stderr = 0, False, ""

        def __init__(self):
            self.request = {"kwargs": {"version": version}}

        def poll(self):
            return True

    lab.sub.scorer = (t, Ended())
    lab.sub.provenance = {**lab.sub.provenance, "evaluator": {**lab.sub.provenance["evaluator"], "private_commit": "f" * 40}}  # the reload  # fmt: skip
    lab.sub.step()
    assert lab.sub.state(t) == "scored" and lab.sub.score_stalls == {}
