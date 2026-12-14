"""Adversarial tests of the 1D Poisson test problem (review of WP6), CPU, seconds.

Each test targets a way the code could be wrong while the first test file still passes:
the loss of Eqs. (2.7)-(2.8) checked on functions whose loss is known in closed form, the
scorer fed malformed predictions, and the entry point's outputs and defaults.
"""

import json

import numpy as np
import pytest

torch = pytest.importorskip("torch")
pytest.importorskip("hydra")

from omegaconf import OmegaConf  # noqa: E402

from poisson1d.problem import (  # noqa: E402
    EVAL_POINTS,
    eval_grid,
    relative_l2,
    score_run,
)
from poisson1d.train import LOSS_WINDOW, train  # noqa: E402
from test_poisson1d import PAPER, TINY, make_cfg  # noqa: E402

PAPER_KW = {"k_slow": 1, "k_fast": 25, "a_slow": 1.0, "a_fast": 0.1}


class ShiftedTruth(torch.nn.Module):
    """``u(x) + c0 + c1 x + c2 x^2`` for the paper's ``u``; loaded by ``_target_``.

    Its loss (Eqs. (2.7)-(2.8) of Wang et al. 2021, arXiv:2012.10047) is known exactly:
    boundary errors ``c0`` at x = 0 and ``c0 + c1 + c2`` at x = 1, residual ``2 c2``.
    """

    def __init__(self, c0: float, c1: float, c2: float) -> None:
        super().__init__()
        self.c = (c0, c1, c2)
        self.unused = torch.nn.Parameter(torch.zeros(()))  # Adam needs one parameter

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        c0, c1, c2 = self.c
        return PAPER.u(x) + c0 + c1 * x + c2 * x**2 + 0 * self.unused


class TrainingModeProbe(torch.nn.Module):
    """Outputs 1 in training mode and 0 in evaluation mode."""

    def __init__(self) -> None:
        super().__init__()
        self.unused = torch.nn.Parameter(torch.zeros(()))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return 0 * x**3 + float(self.training) + 0 * self.unused  # twice differentiable


def run_with_model(tmp_path, model: dict, *overrides: str) -> dict:
    """Train ``model`` (a ``_target_`` dict) on the paper's case; return result.json."""
    cfg = make_cfg("device=cpu", *overrides)
    OmegaConf.set_struct(cfg, False)
    cfg.model = model
    return train(cfg, tmp_path)


@pytest.mark.parametrize(
    "c0, c1, c2",
    [
        (0.0, 0.0, 0.0),
        (1.0, 0.0, 0.0),
        (0.0, 2.0, 0.0),
        (0.0, 0.0, 0.5),
        (1.0, -3.0, 0.5),
    ],
)
def test_loss_matches_eqs_2_7_2_8_in_closed_form(tmp_path, c0, c1, c2):
    # One step: the reported loss is the loss at the given function, before any update.
    # L = mean over the two ends of the squared boundary error + mean squared residual.
    # A dropped boundary term, a sum instead of a mean, one end only, or a wrong sign or
    # factor in the residual each change the value.
    result = run_with_model(
        tmp_path,
        {
            "_target_": "test_poisson1d_adversarial.ShiftedTruth",
            "c0": c0,
            "c1": c1,
            "c2": c2,
        },
        "train.steps=1",
    )
    expected = (c0**2 + (c0 + c1 + c2) ** 2) / 2 + (2 * c2) ** 2
    # float32 residual: |f| <= 2.5e3, relative precision ~1e-7, so the squared residual of
    # the exact solution is ~1e-6.
    assert result["final_train_loss"] == pytest.approx(expected, abs=1e-3)


def test_train_log_records_window_means_and_the_decayed_rate(tmp_path):
    steps = 1000
    result = train(make_cfg(*TINY, f"train.steps={steps}"), tmp_path)
    lines = [
        json.loads(s) for s in (tmp_path / "train_log.jsonl").read_text().splitlines()
    ]
    assert [r["step"] for r in lines] == list(
        range(LOSS_WINDOW, steps + 1, LOSS_WINDOW)
    )
    # Paper, Sec. 4: decay 0.9 every 1,000 iterations, from Adam's default 1e-3.
    assert lines[-1]["lr"] == pytest.approx(1e-3 * 0.9, rel=1e-9)
    assert lines[0]["lr"] == pytest.approx(1e-3 * 0.9 ** (LOSS_WINDOW / 1000), rel=1e-9)
    assert lines[-1]["loss"] == pytest.approx(result["final_train_loss"], rel=1e-6)


def test_auto_device_falls_back_to_cpu(tmp_path, monkeypatch):
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    result = train(make_cfg("model.width=8", "train.steps=3", "device=auto"), tmp_path)
    assert result["device"] == "cpu"


def test_prediction_is_made_in_evaluation_mode(tmp_path):
    run_with_model(
        tmp_path,
        {"_target_": "test_poisson1d_adversarial.TrainingModeProbe"},
        "train.steps=2",
    )
    assert not np.load(tmp_path / "prediction.npy").any()


@pytest.mark.parametrize(
    "bad, match",
    [
        (torch.zeros(EVAL_POINTS, dtype=torch.int64), "floating"),
        (torch.zeros(EVAL_POINTS, dtype=torch.bool), "floating"),
        (torch.zeros(EVAL_POINTS, dtype=torch.complex128), "floating"),
        (torch.full((EVAL_POINTS,), float("inf")), "Inf"),
        (torch.zeros(EVAL_POINTS, 1), "shape"),
        (torch.zeros(1, EVAL_POINTS), "shape"),
        (torch.zeros(EVAL_POINTS + 1), "shape"),
        (torch.zeros(()), "shape"),
    ],
)
def test_scorer_refuses_malformed_predictions(bad, match):
    with pytest.raises(ValueError, match=match):
        relative_l2(bad, PAPER)


def test_scorer_is_float64_exact_on_float32_input_and_does_not_overflow():
    rng = np.random.default_rng(0)
    pred32 = (
        PAPER.u(eval_grid()) + torch.from_numpy(rng.normal(size=EVAL_POINTS))
    ).float()
    x = np.linspace(0.0, 1.0, EVAL_POINTS)
    truth = np.sin(2 * np.pi * x) + 0.1 * np.sin(50 * np.pi * x)
    expected = np.linalg.norm(
        pred32.numpy().astype(np.float64) - truth
    ) / np.linalg.norm(truth)
    assert relative_l2(pred32, PAPER) == pytest.approx(expected, rel=1e-12)
    # A finite prediction has a finite error; a plain sum of squares overflows here.
    huge = torch.full((EVAL_POINTS,), 1e200, dtype=torch.float64)
    expected = 1e200 * EVAL_POINTS**0.5 / np.linalg.norm(truth)
    assert relative_l2(huge, PAPER) == pytest.approx(expected, rel=1e-9)


def test_grid_error_approximates_the_continuous_relative_l2():
    # For u + c the continuous error is c / ||u||_{L2(0,1)}, with
    # ||u||^2 = (a_slow^2 + a_fast^2) / 2 (orthogonal sines, integer wave numbers).
    c = 0.1
    continuous = c / ((1.0**2 + 0.1**2) / 2) ** 0.5
    assert relative_l2(PAPER.u(eval_grid()) + c, PAPER) == pytest.approx(
        continuous, rel=1e-3
    )


def write_run(run, array=None, **archive):
    """A run folder on the paper's case: ``prediction.npy`` holding ``array``, or, with
    keyword arrays, an ``.npz`` archive saved under that name."""
    run.mkdir()
    OmegaConf.save(
        OmegaConf.create({"problem": PAPER_KW, "seed": 0}), run / "config.yaml"
    )
    if archive:
        with (run / "prediction.npy").open("wb") as f:
            np.savez(f, **archive)
    else:
        np.save(run / "prediction.npy", array)  # pickles object arrays
    return run


def test_score_run_refuses_archives_and_pickled_arrays(tmp_path):
    u = PAPER.u(eval_grid()).numpy()
    assert score_run(write_run(tmp_path / "ok", u)) == 0.0
    with pytest.raises(
        ValueError, match=r"plain \.npy"
    ):  # an archive under the .npy name
        score_run(write_run(tmp_path / "archive", u=u, truth=u))
    pickled = np.empty(EVAL_POINTS, dtype=object)
    pickled[:] = list(u)
    with pytest.raises(ValueError):  # numpy refuses object arrays without allow_pickle
        score_run(write_run(tmp_path / "pickled", pickled))
