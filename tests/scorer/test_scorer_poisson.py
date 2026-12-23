"""The test problem's evaluator (``poisson1d.score.evaluate``) inside the scorer, against hand computations.

On the evaluation grid ``x_i = i / 1000``, ``i = 0..1000`` (1001 points), for integers
``k, m`` with ``2k`` and ``2m`` not multiples of 1000 and ``k != m``::

    sum_i sin(2 pi k x_i)^2 = 500,    sum_i sin(2 pi k x_i) sin(2 pi m x_i) = 0

(the point ``i = 1000`` adds ``sin(2 pi k) = 0``; the sums are the discrete orthogonality of
sines on a periodic grid of 1000 points, e.g. Oppenheim & Schafer, *Discrete-Time Signal
Processing*, 3rd ed., Sec. 8.1). So ``||u||^2 = 500 (a_slow^2 + a_fast^2)`` for every member
of the family, and the relative L2 error of ``u + c`` is ``c sqrt(1001) / ||u||``. These
numbers are computed here without torch and without the code under test.
"""

import math
from pathlib import Path

import numpy as np
import pytest
from autoresearch import scorer

pytest.importorskip("torch")
pytest.importorskip("hydra")
from scorer_helpers import (
    make_trial,
    npy_bytes,
    score,
)

EXAMPLES = Path(__file__).parents[2] / "examples"
X = np.arange(1001) / 1000.0
OUTPUTS = {
    "format": "npy",
    "files": ["prediction.npy"],
    "max_bytes": 1 << 20,
    "max_entries": scorer.MAX_ENTRIES,
    "max_depth": scorer.MAX_DEPTH,
}


def u(k_slow=1, k_fast=25, a_slow=1.0, a_fast=0.1):
    """The true solution of one problem as a float64 array on the grid, in plain NumPy."""
    return a_slow * np.sin(2 * np.pi * k_slow * X) + a_fast * np.sin(
        2 * np.pi * k_fast * X
    )


def norm(a_slow=1.0, a_fast=0.1):
    """``||u||_2 = sqrt(500 (a_slow^2 + a_fast^2))`` (derivation in the module docstring)."""
    return math.sqrt(500 * (a_slow**2 + a_fast**2))


@pytest.fixture
def run(tmp_path):
    """Return ``run(prediction, overrides) -> result`` scoring one array in a fresh folder."""
    counter = iter(range(1000))

    def run(
        files: dict[str, bytes],
        overrides: dict | None = None,
        patterns=("prediction.npy",),
    ) -> dict:
        root = tmp_path / f"run{next(counter)}"
        for name in ("in", "result"):
            (root / name).mkdir(parents=True)
        for name, raw in files.items():
            (root / "in" / name).write_bytes(raw)
        request = {
            "trial_id": "T-000001", "version": "v1", "case_set": None, "evaluator": "poisson1d/score.py",
            "trial": {"overrides": overrides or {}, "seed": 0, "outputs": {**OUTPUTS, "files": list(patterns)}},
        }  # fmt: skip
        return scorer.score_outputs(
            request, in_dir=root / "in", eval_dir=EXAMPLES, result_dir=root / "result"
        )

    return run


def rel(result: dict) -> float:
    assert result["status"] == "ok", result
    return result["cases"]["problem"]["rel_l2"]


def test_the_grid_sums_the_hand_computation_uses():
    assert np.sum(np.sin(2 * np.pi * 25 * X) ** 2) == pytest.approx(500, rel=1e-12)
    assert np.sum(np.sin(2 * np.pi * X) * np.sin(2 * np.pi * 25 * X)) == pytest.approx(
        0, abs=1e-10
    )
    assert np.linalg.norm(u()) == pytest.approx(
        norm(), rel=1e-12
    )  # sqrt(505) = 22.4722...


def test_the_exact_solution_has_zero_error_and_zero_has_error_one(run):
    assert rel(run({"prediction.npy": npy_bytes(u())})) == pytest.approx(0, abs=1e-14)
    assert rel(run({"prediction.npy": npy_bytes(np.zeros(1001))})) == pytest.approx(
        1.0, rel=1e-14
    )


@pytest.mark.parametrize("scale", [1.1, 0.5, 2.0, -1.0])
def test_a_scaled_solution_has_error_abs_scale_minus_one(run, scale):
    # u_pred - u = (s - 1) u, so the error is |s - 1|.
    assert rel(run({"prediction.npy": npy_bytes(scale * u())})) == pytest.approx(
        abs(scale - 1), rel=1e-12
    )


def test_a_constant_offset_and_an_orthogonal_wave(run):
    c = 0.1
    # ||c|| = c sqrt(1001) and ||u|| = sqrt(505): 0.1 * 31.6386 / 22.4722 = 0.14079...
    assert rel(run({"prediction.npy": npy_bytes(u() + c)})) == pytest.approx(
        c * math.sqrt(1001) / norm(), rel=1e-12
    )
    # A wave of another integer wave number is orthogonal to both terms of u.
    assert rel(
        run({"prediction.npy": npy_bytes(u() + c * np.sin(6 * np.pi * X))})
    ) == pytest.approx(c * math.sqrt(500) / norm(), rel=1e-12)


def test_the_problem_comes_from_the_labs_overrides_not_from_the_trials_config(run):
    config = (
        b"problem:\n  k_slow: 1\n  k_fast: 15\n  a_slow: 1.0\n  a_fast: 0.3\nseed: 0\n"
    )
    files = {"prediction.npy": npy_bytes(u(1, 15, 1.0, 0.3)), "config.yaml": config}
    # The lab's record names no problem: it is the paper's case, whatever config.yaml says.
    # u_b - u_paper = 0.3 sin(2 pi 15 x) - 0.1 sin(2 pi 25 x), whose norm is sqrt(500 (0.09 + 0.01)).
    assert rel(run(files)) == pytest.approx(
        math.sqrt(500 * (0.09 + 0.01)) / norm(), rel=1e-12
    )  # 0.3147
    # The lab's record names visible_b: now the same prediction is exact.
    assert rel(run(files, {"problem": "visible_b"})) == pytest.approx(0, abs=1e-14)
    # A lab-launched hidden case sets single keys: problem.k_fast=20 on the paper's case.
    assert rel(
        run({"prediction.npy": npy_bytes(u(1, 20, 1.0, 0.1))}, {"problem.k_fast": 20})
    ) == pytest.approx(0, abs=1e-14)
    assert rel(
        run({"prediction.npy": npy_bytes(np.zeros(1001))}, {"problem": "visible_c"})
    ) == pytest.approx(1.0)
    # Overrides of other groups do not reach the scorer's composition.
    assert rel(
        run(
            {"prediction.npy": npy_bytes(u())},
            {"model": "does_not_exist", "optim.lr": 1},
        )
    ) == pytest.approx(0, abs=1e-14)


def test_visible_c_norm(run):
    # visible_c: k = (2, 35), a = (0.5, 0.1); the paper's solution scored against it.
    expected = math.sqrt(500 * 1.0 + 500 * 0.01 + 500 * 0.25 + 500 * 0.01) / norm(
        0.5, 0.1
    )
    # u_paper - u_c = sin(2 pi x) + 0.1 sin(50 pi x) - 0.5 sin(4 pi x) - 0.1 sin(70 pi x): four orthogonal waves.
    assert rel(
        run({"prediction.npy": npy_bytes(u())}, {"problem": "visible_c"})
    ) == pytest.approx(expected, rel=1e-12)


def test_a_float32_prediction_is_scored_in_double_precision(run):
    error = rel(run({"prediction.npy": npy_bytes(u().astype(np.float32))}))
    assert 0 < error < 1e-6  # about 6e-8: float32 rounding of values of size 1


@pytest.mark.parametrize(
    ("array", "reason"),
    [
        (np.zeros(1000), "shape"),
        (np.zeros((1001, 1)), "shape"),
        (np.arange(1001), "floating point"),
        (np.zeros(1001, dtype=bool), "floating point"),
    ],
)
def test_wrong_shape_or_type_makes_the_trial_invalid(run, array, reason):
    result = run({"prediction.npy": npy_bytes(array)})
    assert result["status"] == "invalid" and reason in result["invalid_reason"]


def test_two_prediction_files_are_invalid(run):
    files = {"prediction.npy": npy_bytes(u()), "prediction2.npy": npy_bytes(u())}
    result = run(files, patterns=("prediction*.npy",))
    assert (
        result["status"] == "invalid"
        and "exactly one prediction file" in result["invalid_reason"]
    )


def test_a_trial_scored_end_to_end_through_the_container_command(lab, tmp_path):
    """``score_trial`` with the real evaluator: the fake container runs the same ``score_outputs``."""
    folder = make_trial(
        lab,
        "T-000002",
        prediction=None,
        outputs=OUTPUTS,
        overrides={"problem": "visible_b"},
    )
    (folder / "out" / "prediction.npy").write_bytes(npy_bytes(1.1 * u(1, 15, 1.0, 0.3)))
    record = score(
        lab,
        "T-000002",
        eval_src=EXAMPLES,
        evaluator="poisson1d/score.py",
        version="deadbeef",
    )
    assert record["status"] == "ok" and record["cases"]["problem"][
        "rel_l2"
    ] == pytest.approx(0.1, rel=1e-12)
    # The prediction is 1.1 u: its error 0.1 u has second differences 0.1 of those of u, and u is 0 at both ends.
    assert record["checks"] == pytest.approx(
        {"residual_rel_l2": 0.1, "boundary_error": 0.0}, rel=1e-12, abs=1e-12
    )
    assert record["evaluator_version"] == "deadbeef"
