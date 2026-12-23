"""The Poisson problem family and its exact scorer.

The family is ``u''(x) = f(x)`` on ``(0, 1)`` with ``u(0) = u(1) = 0``, where the true
solution is a slow plus a fast sine wave with amplitudes. ``f`` and the boundary values
are derived from ``u``, so every error against the true solution is exact.
"""

from dataclasses import dataclass
from math import hypot, isfinite, pi
from pathlib import Path

import numpy as np
import torch
from omegaconf import OmegaConf

# The evaluation grid is fixed here (not in a config) so that no run can change what is scored.
EVAL_POINTS = 1001


@dataclass(frozen=True)
class Poisson1D:
    r"""One member of the family, ``u(x) = a_slow sin(2 pi k_slow x) + a_fast sin(2 pi k_fast x)``.

    Ref: Wang, Wang & Perdikaris 2021, CMAME 384:113938, arXiv:2012.10047, Sec. 2,
    Eq. (2.6) and the text below it: ``u = sin(2 pi x) + 0.1 sin(50 pi x)``, which is
    ``k_slow=1, k_fast=25, a_slow=1, a_fast=0.1``. The wave numbers must be integers so
    that ``u(0) = u(1) = 0`` holds for every member.

    Parameters
    ----------
    k_slow, k_fast : int
        Wave numbers in cycles per unit length (dimensionless, domain length 1),
        ``1 <= k_slow < k_fast``.
    a_slow, a_fast : float
        Amplitudes in the units of ``u``; finite and non-zero.
    """

    k_slow: int
    k_fast: int
    a_slow: float
    a_fast: float

    def __post_init__(self) -> None:
        if not (
            isinstance(self.k_slow, int)
            and isinstance(self.k_fast, int)
            and 1 <= self.k_slow < self.k_fast
        ):
            raise ValueError(f"need integers 1 <= k_slow < k_fast, got {self}")
        if not all(isfinite(a) and a != 0 for a in (self.a_slow, self.a_fast)):
            raise ValueError(f"amplitudes must be finite and non-zero, got {self}")

    def u(self, x: torch.Tensor) -> torch.Tensor:
        """Evaluate the true solution; ``x`` any shape, returns the same shape and dtype."""
        return sum(
            a * torch.sin(2 * pi * k * x)
            for a, k in ((self.a_slow, self.k_slow), (self.a_fast, self.k_fast))
        )

    def f(self, x: torch.Tensor) -> torch.Tensor:
        """Evaluate the forcing ``f = u''`` (``u`` differentiated twice); same shape as ``x``."""
        return -sum(
            a * (2 * pi * k) ** 2 * torch.sin(2 * pi * k * x)
            for a, k in ((self.a_slow, self.k_slow), (self.a_fast, self.k_fast))
        )


def eval_grid() -> torch.Tensor:
    """Return the fixed evaluation grid, shape ``(EVAL_POINTS,)``, float64, from 0 to 1."""
    return torch.linspace(0.0, 1.0, EVAL_POINTS, dtype=torch.float64)


def relative_l2(prediction: torch.Tensor, problem: Poisson1D) -> float:
    r"""Relative L2 error ``||u_pred - u||_2 / ||u||_2`` on the fixed evaluation grid.

    Ref: Wang, Wang & Perdikaris 2021, CMAME 384:113938, arXiv:2012.10047, Sec. 4.1
    (errors "measured in the relative L2-norm"). The grid is uniform, so the discrete
    ratio equals the continuous one up to quadrature error.

    Parameters
    ----------
    prediction : torch.Tensor
        Predicted ``u`` on ``eval_grid()``, shape ``(EVAL_POINTS,)``.
    problem : Poisson1D
        The problem whose true solution is the reference.

    Returns
    -------
    float
        Dimensionless error; 0 for the true solution.

    Raises
    ------
    ValueError
        If the shape is wrong, the dtype is not real floating point, or the prediction is
        not finite.
    """
    if prediction.shape != (EVAL_POINTS,):
        raise ValueError(
            f"prediction must have shape ({EVAL_POINTS},), got {tuple(prediction.shape)}"
        )
    # Integer, boolean and complex arrays are refused rather than silently cast.
    if not prediction.dtype.is_floating_point:
        raise ValueError(
            f"prediction must be real floating point, got {prediction.dtype}"
        )
    if not torch.isfinite(prediction).all():
        raise ValueError("prediction contains NaN or Inf")
    truth = problem.u(eval_grid())
    error = prediction.to(torch.float64) - truth
    # math.hypot scales internally, so a finite prediction never overflows to an infinite
    # error (torch.linalg.vector_norm returns inf for entries of 1e200).
    return hypot(*error.tolist()) / hypot(*truth.tolist())


def extra_checks(prediction: torch.Tensor, problem: Poisson1D) -> dict[str, float]:
    r"""Two checks that sit beside ``relative_l2`` and are in neither the acceptance rule nor the ranking: the PDE residual and the boundary error.

    The evaluator sees only the prediction on the fixed evaluation grid, so both checks are taken there. The grid points are not the
    training's random collocation points, so they are fresh to the network. With the error ``e = u_pred - u`` and the second
    difference ``D v_i = v_{i-1} - 2 v_i + v_{i+1}`` at the ``EVAL_POINTS - 2`` interior points (grid spacing ``h``), the discrete
    residual of the prediction is ``D u_pred / h^2 - D u / h^2 = D e / h^2``. The truth's own ``D u / h^2`` stands in for ``f``, because
    ``D u / h^2 - f`` is not zero (the truncation error of ``D``) and the check must be zero for the true solution. The first check is

    .. math:: \text{residual\_rel\_l2} = \|D e\|_2 / \|D u\|_2 ,

    where the factor ``h^{-2}`` cancels. The second is the largest absolute error at the two boundary points,
    ``boundary_error = max(|e_0|, |e_{N-1}|)``, in the units of ``u``. Both definitions are this project's own, not from the paper.

    Parameters
    ----------
    prediction : torch.Tensor
        Predicted ``u`` on ``eval_grid()``; already accepted by :func:`relative_l2` (shape, dtype, finite).
    problem : Poisson1D
        The problem whose true solution is the reference.

    Returns
    -------
    dict
        ``{"residual_rel_l2": float, "boundary_error": float}``; both 0 for the true solution. A prediction whose second differences
        overflow (entries near 1e307) gives ``inf``, which the scorer refuses as an invalid score.
    """
    truth = problem.u(eval_grid())
    error = prediction.to(torch.float64) - truth

    def second_difference(v: torch.Tensor) -> list[float]:
        return (v[:-2] - 2 * v[1:-1] + v[2:]).tolist()

    return {
        "residual_rel_l2": hypot(*second_difference(error))
        / hypot(*second_difference(truth)),
        "boundary_error": float(max(error[0].abs(), error[-1].abs())),
    }


def score_run(run_dir: Path) -> float:
    """Score one run folder written by ``train.py`` (the working evaluation).

    Parameters
    ----------
    run_dir : pathlib.Path
        Folder holding ``config.yaml`` and ``prediction.npy`` (one array, shape
        ``(EVAL_POINTS,)``).

    Returns
    -------
    float
        Relative L2 error of the saved prediction against the true solution of the
        problem named in the run's saved config.

    Raises
    ------
    ValueError
        If ``prediction.npy`` is not a plain ``.npy`` array (a pickled object array, or an
        archive such as ``.npz`` saved under that name) or fails the checks of
        ``relative_l2``.

    Notes
    -----
    The run folder is trusted here: the problem is read from the run's own
    ``config.yaml``, and links are followed. The lab's scorer must take the problem from
    its own record of the trial and read files under its safe-read rule.
    """
    cfg = OmegaConf.load(run_dir / "config.yaml")
    problem = Poisson1D(**OmegaConf.to_container(cfg.problem))
    saved = np.load(run_dir / "prediction.npy", allow_pickle=False)
    if not isinstance(saved, np.ndarray):  # an .npz archive: not the agreed format
        saved.close()
        raise ValueError(
            f"prediction.npy must be one plain .npy array, got {type(saved)}"
        )
    return relative_l2(torch.from_numpy(saved), problem)
