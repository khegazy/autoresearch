"""Adversarial review of WP8 (the scorer): tests written to fail on the committed code.

Each test names the finding of ``docs/notes/research/2026-12-13_review_wp8.md`` it checks.
The theme of most: an agent must not be able to turn its own bad output into a *scorer
error* (``failed: scorer_error``), which is a lab fault: not charged to the student, retried
automatically, and raised to the owner as ``scorer.failed`` (spec Sec. 4).
"""

import errno
import json
import sys
from pathlib import Path

import numpy as np
import pytest
from autoresearch import scorer, scoring, trial
from scorer_helpers import EVALUATOR, forged_npy, make_trial, npy_bytes, score

from helpers import run_record

EXAMPLES = Path(__file__).parents[2] / "examples"


def request(evaluator="ev.py", overrides=None, files=("pred.npy",)):
    return {
        "trial_id": "T-000001", "version": "v1", "case_set": None, "evaluator": evaluator,
        "trial": {"seed": 3, "overrides": overrides or {},
                  "outputs": {"format": "npy", "files": list(files), "max_bytes": 100_000}},
    }  # fmt: skip


@pytest.fixture
def box(tmp_path):
    """Folders of one scorer run (``in``, ``eval`` holding ``ev.py``, ``result``)."""
    for name in ("in", "eval", "result"):
        (tmp_path / name).mkdir()
    (tmp_path / "eval" / "ev.py").write_text(EVALUATOR)
    yield tmp_path
    for path in (tmp_path / "in", *(tmp_path / "in").rglob("*")):  # let pytest clean up
        path.chmod(0o700)


def run(box, req=None, eval_dir=None):
    return scorer.score_outputs(
        req or request(), in_dir=box / "in", eval_dir=eval_dir or box / "eval",
        result_dir=box / "result",
    )  # fmt: skip


# --- F1 (coordinator's finding): an unreadable or vanishing output is the trial's fault ----


@pytest.mark.parametrize("target", ["file", "folder", "top"])
def test_an_output_made_unreadable_by_the_trial_is_invalid_not_a_scorer_error(
    box, target
):
    sub = box / "in" / "sub"
    sub.mkdir()
    (box / "in" / "pred.npy").write_bytes(npy_bytes(np.arange(4.0)))
    (sub / "x.npy").write_bytes(npy_bytes(np.arange(4.0)))
    {"file": box / "in" / "pred.npy", "folder": sub, "top": box / "in"}[target].chmod(0)
    result = run(box)
    assert (
        result["status"] == "invalid"
        and "cannot be read (EACCES)" in result["invalid_reason"]
    )
    assert str(box) not in result["invalid_reason"]  # no host path in the reason
    assert json.loads((box / "result" / "result.json").read_text()) == result


def test_an_output_removed_between_listing_and_reading_is_invalid(box, monkeypatch):
    (box / "in" / "pred.npy").write_bytes(npy_bytes(np.arange(4.0)))
    listed = scorer.list_tree

    def list_then_remove(root):
        found = listed(root)
        (box / "in" / "pred.npy").unlink()  # the race, made certain
        return found

    monkeypatch.setattr(scorer, "list_tree", list_then_remove)
    result = run(box)
    assert result["status"] == "invalid" and "(ENOENT)" in result["invalid_reason"]


def test_an_io_error_the_trial_cannot_cause_stays_a_scorer_error(box, monkeypatch):
    (box / "in" / "pred.npy").write_bytes(npy_bytes(np.arange(4.0)))

    def broken(*args):
        raise OSError(errno.EIO, "Input/output error")

    monkeypatch.setattr(scorer, "read_file", broken)
    with pytest.raises(OSError, match="Input/output"):
        run(box)
    assert not (box / "result" / "result.json").exists()


def test_through_the_lab_a_chmod_000_output_is_invalid_and_an_evaluator_bug_is_failed(
    lab,
):
    folder = make_trial(lab, "T-000002")
    (folder / "out" / "pred.npy").chmod(0)
    try:
        record = score(lab, "T-000002")
    finally:
        (folder / "out" / "pred.npy").chmod(0o600)
    assert record["status"] == "invalid" and record["failure"] is None
    assert len(list(lab.log.glob("run_*"))) == 1  # not retried: no scorer error
    make_trial(lab, "T-000003", seed=99)  # the helper evaluator raises RuntimeError
    assert score(lab, "T-000003")["status"] == "failed"


# --- F2: a non-finite score from finite outputs ----------------------------------------------


@pytest.mark.parametrize("value", ["float('inf')", "float('nan')", "-float('inf')"])
def test_a_non_finite_score_is_invalid_not_a_crash_while_writing_json(box, value):
    (box / "in" / "pred.npy").write_bytes(npy_bytes(np.arange(4.0)))
    (box / "eval" / "ev.py").write_text(
        f"def evaluate(arrays, trial, refs):\n    return {{'cases': {{'c': {{'m': {value}}}}}, 'checks': {{}}}}\n"
    )
    result = run(box)
    assert result["status"] == "invalid" and "NaN or Inf" in result["invalid_reason"]
    assert result["cases"] == {}


def test_a_non_finite_check_is_invalid_too(box):
    (box / "in" / "pred.npy").write_bytes(npy_bytes(np.arange(4.0)))
    (box / "eval" / "ev.py").write_text(
        "def evaluate(arrays, trial, refs):\n"
        "    return {'cases': {'c': {'m': 1.0}}, 'checks': {'k': float('nan')}}\n"
    )
    assert run(box)["status"] == "invalid"


# --- F3: long double, which torch cannot take ------------------------------------------------


@pytest.mark.parametrize(
    "descr", ["<f16"]
)  # x86-64 long double; f12 is not a dtype here
def test_long_double_is_refused_by_the_parser(descr):
    itemsize = int(descr[2:])
    raw = forged_npy((2,), b"\0" * (2 * itemsize), descr=descr)
    with pytest.raises(ValueError, match="at most 8 bytes"):
        scorer.parse_npy(raw)


@pytest.mark.parametrize("shape", [(0, 2**70), (0, 2**62, 2**62)])
def test_a_zero_size_array_with_huge_dimensions_is_a_value_error(shape):
    """Measured: NumPy raises ValueError here, so the trial is invalid, never a crash."""
    with pytest.raises(ValueError):
        scorer.parse_npy(forged_npy(shape))


# --- F4: an integer score too large for a float ----------------------------------------------


def test_a_result_with_an_integer_beyond_the_float_range_is_refused_cleanly(tmp_path):
    result = {
        "trial": "T-1", "evaluator_version": "v", "case_set": None, "status": "ok",
        "invalid_reason": None, "cases": {"c": {"m": 10**400}}, "checks": {}, "outputs": {},
    }  # fmt: skip
    (tmp_path / "result.json").write_text(json.dumps(result))
    with pytest.raises(ValueError, match="finite number"):  # not OverflowError
        scorer.validate_result(tmp_path, "T-1", "v", None)


def test_the_largest_finite_float_and_an_ordinary_int_are_still_accepted(tmp_path):
    result = {
        "trial": "T-1", "evaluator_version": "v", "case_set": None, "status": "ok",
        "invalid_reason": None, "cases": {"c": {"m": sys.float_info.max, "n": 3}},
        "checks": {}, "outputs": {},
    }  # fmt: skip
    (tmp_path / "result.json").write_text(json.dumps(result))
    cases = scorer.validate_result(tmp_path, "T-1", "v", None)["cases"]
    assert cases == {"c": {"m": sys.float_info.max, "n": 3.0}}


# --- F5: create_run must never delete a folder it did not make ------------------------


def test_a_hidden_run_whose_trial_folder_exists_leaves_that_folder_alone(lab):
    from test_scoring import hidden_inputs

    squatter = make_trial(
        lab, "H-000001"
    )  # e.g. a leftover whose state record was lost
    (squatter / "out" / "keep.npy").write_bytes(b"data")
    with pytest.raises(FileExistsError):
        scoring.create_run(
            lab.state,
            lab.trials,
            "full_eval",
            record=run_record(),
            **hidden_inputs(lab),
        )
    assert (squatter / "out" / "keep.npy").read_bytes() == b"data"
    assert not (lab.state / "runs" / "H-000001").exists()


# --- F6: R-VIEW fails closed ----------------------------------------------------------------


def test_agent_view_shows_nothing_for_an_unknown_kind_or_a_hidden_id(lab):
    record = score(lab)
    for kind in ("full-eval", "Full_eval", "", None, "hidden", "locked"):
        assert scoring.agent_view(kind, record) is None
    for trial_id in ("H-000001", "L-000001", "X-1"):
        assert scoring.agent_view("agent", {**record, "trial": trial_id}) is None
    assert scoring.agent_view("agent", record) == record


# --- F7: the hidden mounts follow the id, not only the folder --------------------------------


def step_argv(lab, tmp_path, trial_id):
    return trial.step_command(
        tmp_path / "code",
        lab.trials / trial_id,
        tmp_path / "podman",
        2048,
        ["--network=none"],
        "n",
    )


@pytest.mark.parametrize(
    ("trial_id", "folder"),
    [
        ("T-000001", "cases"),
        ("T-000001", "methods"),
        ("H-000001", "methods"),
    ],
)
def test_private_material_in_the_wrong_trial_folder_is_refused_not_mounted(
    lab, tmp_path, trial_id, folder
):
    if trial_id != "T-000001":
        make_trial(lab, trial_id)
    (lab.trials / trial_id / folder).mkdir()
    with pytest.raises(ValueError, match="only for a real folder"):
        step_argv(lab, tmp_path, trial_id)


def test_a_cases_link_is_refused_even_in_a_hidden_run(lab, tmp_path):
    make_trial(lab, "H-000001")
    (tmp_path / "elsewhere").mkdir()
    (lab.trials / "H-000001" / "cases").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(ValueError, match="only for a real folder"):
        step_argv(lab, tmp_path, "H-000001")


def test_a_planted_run_gets_its_cases_and_methods_and_pythonpath_and_nothing_else(
    lab, tmp_path
):
    make_trial(lab, "L-000001")
    (lab.trials / "L-000001" / "methods").mkdir()
    argv = step_argv(lab, tmp_path, "L-000001")
    assert (
        f"{lab.trials}/L-000001/methods:/private:ro" in argv
        and "PYTHONPATH=/private" in argv
    )
    assert not any(a.endswith(":/cases:ro") for a in argv)  # no cases/ folder, no mount
    # a planted run is on one hidden case (Z1)
    (lab.trials / "L-000001" / "cases").mkdir()
    argv = step_argv(lab, tmp_path, "L-000001")
    assert f"{lab.trials}/L-000001/cases:/cases:ro" in argv
    assert not any("/refs" in a or "/score" in a for a in argv)


def test_a_cases_link_is_refused_in_a_planted_run_too(lab, tmp_path):
    make_trial(lab, "L-000001")
    (tmp_path / "elsewhere").mkdir()
    (lab.trials / "L-000001" / "cases").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(ValueError, match="only for a real folder"):
        step_argv(lab, tmp_path, "L-000001")


# --- F8: a leftover scorer container of the same name ---------------------------------------


def test_the_scorer_replaces_a_leftover_container_of_the_same_name(lab):
    score(lab)
    argv = lab.calls()[0]["argv"]
    assert "--replace" in argv and argv.index("--replace") < argv.index("--name")


# --- F9: the test problem's evaluator, on what an agent controls -----------------------------


@pytest.fixture
def poisson(box):
    """Return ``poisson(array, overrides) -> result``: the test problem's evaluator on one prediction."""
    pytest.importorskip("torch")
    pytest.importorskip("hydra")

    def poisson(array, overrides=None):
        (box / "in" / "prediction.npy").write_bytes(npy_bytes(array))
        return run(
            box, request("poisson1d/score.py", overrides, ("prediction.npy",)), EXAMPLES
        )

    return poisson


@pytest.mark.parametrize(
    "overrides",
    [{"problem.not_a_key": 1}, {"+problem.not_a_key": 1}, {"problem": "other"}],
)
def test_a_problem_override_the_evaluator_does_not_know_is_invalid(poisson, overrides):
    result = poisson(np.zeros(1001), overrides)
    assert (
        result["status"] == "invalid" and "do not compose" in result["invalid_reason"]
    )


def test_a_finite_prediction_whose_error_overflows_is_invalid(poisson):
    # hypot of 1001 entries of 1e308 overflows to inf (measured): a finite array, an infinite score.
    result = poisson(np.full(1001, 1e308))
    assert result["status"] == "invalid" and "NaN or Inf" in result["invalid_reason"]


def test_a_big_endian_prediction_is_invalid_not_a_crash(poisson):
    result = poisson(np.zeros(1001, dtype=">f8"))
    assert result["status"] == "invalid"
