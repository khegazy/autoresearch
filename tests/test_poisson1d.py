"""Tests of the 1D Poisson test problem (examples/poisson1d): CPU, tiny networks, seconds."""

import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

torch = pytest.importorskip("torch")
pytest.importorskip("hydra")

from hydra import compose, initialize_config_dir  # noqa: E402
from omegaconf import OmegaConf  # noqa: E402

from poisson1d.problem import (  # noqa: E402
    EVAL_POINTS,
    Poisson1D,
    eval_grid,
    extra_checks,
    relative_l2,
    score_run,
)
from poisson1d.score import evaluate  # noqa: E402
from poisson1d.train import train  # noqa: E402

EXAMPLE_DIR = Path(__file__).parent.parent / "examples"
PAPER = Poisson1D(k_slow=1, k_fast=25, a_slow=1.0, a_fast=0.1)
TINY = ["model.width=8", "train.steps=30", "device=cpu"]


def make_cfg(*overrides: str):
    """Compose the example's config with overrides."""
    with initialize_config_dir(
        str(EXAMPLE_DIR / "poisson1d" / "conf"), version_base="1.3"
    ):
        return compose(config_name="config", overrides=list(overrides))


def test_paper_case_is_the_papers_solution():
    # Ref: Wang et al. 2021, arXiv:2012.10047, Sec. 2: u = sin(2 pi x) + 0.1 sin(50 pi x).
    x = torch.linspace(0, 1, 50, dtype=torch.float64)
    expected = torch.sin(2 * torch.pi * x) + 0.1 * torch.sin(50 * torch.pi * x)
    assert torch.allclose(PAPER.u(x), expected, atol=1e-14)


@pytest.mark.parametrize(
    "problem", [PAPER, Poisson1D(2, 35, 0.5, 0.1), Poisson1D(3, 4, 2.0, -0.7)]
)
def test_forcing_is_the_second_derivative_of_the_solution(problem):
    x = torch.rand(64, dtype=torch.float64).requires_grad_(True)
    du = torch.autograd.grad(problem.u(x).sum(), x, create_graph=True)[0]
    d2u = torch.autograd.grad(du.sum(), x)[0]
    assert torch.allclose(d2u, problem.f(x), rtol=1e-10, atol=1e-8)
    # Independent check by a central finite difference (error ~ h^2 u'''' / 12).
    h = 1e-4
    xs = x.detach()
    fd = (problem.u(xs + h) - 2 * problem.u(xs) + problem.u(xs - h)) / h**2
    assert torch.allclose(
        fd, problem.f(xs), rtol=1e-3, atol=1e-2 * float(problem.f(xs).abs().max())
    )


@pytest.mark.parametrize("problem", [PAPER, Poisson1D(2, 35, 0.5, 0.1)])
def test_boundary_values_are_zero(problem):
    ends = torch.tensor([0.0, 1.0], dtype=torch.float64)
    assert torch.allclose(
        problem.u(ends), torch.zeros(2, dtype=torch.float64), atol=1e-12
    )


def test_scorer_is_exact_on_truth_and_on_known_perturbations():
    u = PAPER.u(eval_grid())
    assert relative_l2(u, PAPER) == 0.0
    assert relative_l2(torch.zeros(EVAL_POINTS), PAPER) == pytest.approx(1.0)
    assert relative_l2(1.25 * u, PAPER) == pytest.approx(0.25, rel=1e-12)
    # A constant offset c has relative error c * sqrt(N) / ||u||_2 on the grid.
    c = 0.1
    expected = c * EVAL_POINTS**0.5 / float(torch.linalg.vector_norm(u))
    assert relative_l2(u + c, PAPER) == pytest.approx(expected, rel=1e-12)


def test_the_residual_and_boundary_checks_are_zero_at_the_exact_solution():
    u = PAPER.u(eval_grid())
    assert extra_checks(u, PAPER) == {"residual_rel_l2": 0.0, "boundary_error": 0.0}


def test_the_residual_check_equals_the_hand_computed_value_for_one_wave_added_to_the_solution():
    """Hand computation. The second difference of ``sin(2 pi k x)`` on the grid ``x_i = i/(N-1)`` is ``-lam_k sin(2 pi k x_i)``,
    ``lam_k = 4 sin^2(pi k/(N-1))``, and the sines of different ``k`` are orthogonal on the interior points with the same sum of squares
    ``(N-1)/2``. With ``u_pred = u + eps sin(2 pi k_slow x)`` the error's second difference is ``-eps lam_s sin(...)`` and ``u``'s is
    ``-(a_s lam_s sin(...) + a_f lam_f sin(...))``, so the check is ``eps lam_s / sqrt((a_s lam_s)^2 + (a_f lam_f)^2)``."""
    eps, h = 0.01, 1 / (EVAL_POINTS - 1)
    lam = lambda k: 4 * np.sin(np.pi * k * h) ** 2  # noqa: E731
    expected = eps * lam(1) / np.hypot(1.0 * lam(1), 0.1 * lam(25))
    got = extra_checks(
        PAPER.u(eval_grid()) + eps * torch.sin(2 * np.pi * eval_grid()), PAPER
    )
    assert got["residual_rel_l2"] == pytest.approx(expected, rel=1e-9)
    # By hand: lam_s = 4 pi^2 h^2 = 3.9478e-5, lam_f = 4 sin^2(0.0785398) = 2.4623e-2, so the denominator is
    # sqrt((3.9478e-5)^2 + (2.4623e-3)^2) = 2.4627e-3 and the check is 0.01 * 3.9478e-5 / 2.4627e-3 = 1.603e-4.
    assert expected == pytest.approx(1.603e-4, rel=1e-3)
    assert got["boundary_error"] == pytest.approx(
        0.0, abs=1e-12
    )  # sin(2 pi x) vanishes at both ends


def test_the_boundary_check_is_the_larger_end_error_in_the_units_of_u_and_a_constant_has_no_residual():
    u = PAPER.u(eval_grid())
    got = extra_checks(u + 0.1, PAPER)
    assert got["boundary_error"] == pytest.approx(0.1, rel=1e-12)
    assert got["residual_rel_l2"] == pytest.approx(
        0.0, abs=1e-12
    )  # a constant has no second difference
    bent = u.clone()
    bent[0] += 0.3
    bent[-1] -= 0.5
    assert extra_checks(bent, PAPER)["boundary_error"] == pytest.approx(0.5, rel=1e-12)
    only_start = u.clone()
    only_start[0] += (
        0.3  # the first interior second difference sees the end value once: ||D e|| = 0.3
    )
    d2u = u[:-2] - 2 * u[1:-1] + u[2:]
    assert extra_checks(only_start, PAPER)["residual_rel_l2"] == pytest.approx(
        0.3 / float(torch.linalg.vector_norm(d2u)), rel=1e-9
    )


def test_the_evaluator_returns_the_checks_beside_the_one_score():
    u = PAPER.u(eval_grid())
    exact = evaluate({"prediction.npy": u.numpy()}, {"overrides": {}})
    assert exact == {
        "cases": {"problem": {"rel_l2": 0.0}},
        "checks": {"residual_rel_l2": 0.0, "boundary_error": 0.0},
    }
    shifted = evaluate({"prediction.npy": (u + 0.1).numpy()}, {"overrides": {}})
    assert set(shifted["cases"]["problem"]) == {
        "rel_l2"
    }  # the acceptance score is still the one number
    assert shifted["checks"] == extra_checks(u + 0.1, PAPER) and shifted["checks"][
        "boundary_error"
    ] == pytest.approx(0.1)
    with pytest.raises(ValueError, match="shape"):
        evaluate(
            {"prediction.npy": np.zeros(5)}, {"overrides": {}}
        )  # a bad prediction is refused before any check runs


@pytest.mark.parametrize(
    "bad",
    [
        {"k_slow": 0, "k_fast": 5},
        {"k_slow": 5, "k_fast": 5},
        {"k_slow": 1.5, "k_fast": 5},
        {"k_slow": 1, "k_fast": 5, "a_fast": 0.0},
        {"k_slow": 1, "k_fast": 5, "a_slow": float("nan")},
    ],
)
def test_invalid_problems_are_refused(bad):
    kwargs = {"a_slow": 1.0, "a_fast": 0.1, **bad}
    with pytest.raises(ValueError):
        Poisson1D(**kwargs)


def test_scorer_refuses_bad_predictions():
    with pytest.raises(ValueError, match="shape"):
        relative_l2(torch.zeros(10), PAPER)
    with pytest.raises(ValueError, match="NaN"):
        relative_l2(torch.full((EVAL_POINTS,), float("nan")), PAPER)


@pytest.mark.parametrize(
    "overrides",
    [
        ["seed=-1"],
        ["device=tpu"],
        ["train.steps=0"],
        ["train.lr=0"],
        ["train.lr_decay=1.5"],
        ["problem.k_fast=1"],
    ],
)
def test_invalid_training_configs_are_refused(tmp_path, overrides):
    with pytest.raises(ValueError):
        train(make_cfg(*TINY, *overrides), tmp_path)


def test_training_is_deterministic_for_a_fixed_seed(tmp_path):
    dirs = [tmp_path / name for name in ("a", "b", "c")]
    for d, seed in zip(dirs, (3, 3, 4), strict=True):
        d.mkdir()
        train(make_cfg(*TINY, f"seed={seed}"), d)
    pred = [np.load(d / "prediction.npy") for d in dirs]
    assert np.array_equal(pred[0], pred[1])
    assert not np.array_equal(pred[0], pred[2])
    assert score_run(dirs[0]) == score_run(dirs[1])


def test_training_lowers_the_loss(tmp_path):
    # A low-frequency member, so that 300 steps are enough to see the loss fall.
    easy = ["model.width=32", "device=cpu", "problem.k_fast=2", "problem.a_fast=0.1"]
    (tmp_path / "short").mkdir()
    (tmp_path / "long").mkdir()
    short = train(make_cfg(*easy, "train.steps=5"), tmp_path / "short")
    long = train(make_cfg(*easy, "train.steps=300"), tmp_path / "long")
    assert long["final_train_loss"] < short["final_train_loss"]


def test_other_models_plug_in_by_target(tmp_path):
    cfg = make_cfg("train.steps=30", "device=cpu")
    OmegaConf.set_struct(cfg, False)
    cfg.model = {
        "_target_": "torch.nn.Sequential",
        "_args_": [
            {"_target_": "torch.nn.Linear", "in_features": 1, "out_features": 4},
            {"_target_": "torch.nn.Tanh"},
            {"_target_": "torch.nn.Linear", "in_features": 4, "out_features": 1},
        ],
    }
    result = train(cfg, tmp_path)
    assert np.load(tmp_path / "prediction.npy").shape == (EVAL_POINTS,)
    assert result["device"] == "cpu"


def test_entry_point_writes_outputs_and_no_score(tmp_path):
    run = tmp_path / "run"
    env = {**os.environ, "PYTHONPATH": str(EXAMPLE_DIR)}
    subprocess.run(
        [
            sys.executable,
            "-m",
            "poisson1d.train",
            f"hydra.run.dir={run}",
            *TINY,
            "problem=visible_b",
        ],
        check=True,
        env=env,
        capture_output=True,
        text=True,
    )
    assert {"prediction.npy", "config.yaml", "result.json"} <= {
        p.name for p in run.iterdir()
    }
    result = json.loads((run / "result.json").read_text())
    assert set(result) == {
        "device",
        "steps",
        "final_train_loss",
        "train_time_s",
        "iteration_time_s",
        "wall_time_s",
    }
    assert OmegaConf.load(run / "config.yaml").problem.k_fast == 15
    # The training process never scores itself: no error against the truth is written anywhere.
    for path in (run / "config.yaml", run / "result.json", run / "train.log"):
        assert not any(
            word in path.read_text().lower() for word in ("rel_l2", "relative", "score")
        )
    assert np.load(run / "prediction.npy", allow_pickle=False).shape == (EVAL_POINTS,)
    assert score_run(run) > 0
