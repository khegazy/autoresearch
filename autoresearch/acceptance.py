"""The acceptance rule: does a challenger beat the current best by more than delta.

The rule follows Build Plan v0.1, Section 6 ("Acceptance rule"). The professor fixes its
settings (``delta``, ``alpha``, the seed count and the bootstrap threshold) in ``lab.yaml``
before launch; this module only computes.

Scores are positive and lower is better (errors, losses). Each arm is a grid of scores
with one row per evaluation case and one column per seed, where a column is one trial: one
trained model evaluated on every case. The statistic is the mean log-ratio of
Eq. (1) of the plan,

    Delta = mean_c [ mean_s log S_new[c, s] - mean_s log S_best[c, s] ],

and the challenger is accepted only if a one-sided upper confidence bound on Delta, at the
level spent on this candidate, lies below ``-delta``.
"""

from dataclasses import dataclass

import numpy as np
from scipy import stats


@dataclass(frozen=True)
class Verdict:
    """The outcome of one acceptance test.

    Attributes
    ----------
    accepted : bool
        True if the upper bound on ``statistic`` is below ``-delta``.
    statistic : float
        Delta of Eq. (1), in natural-log units; negative means the challenger is better.
    upper_bound : float
        One-sided upper confidence bound on Delta at confidence ``1 - level``.
    level : float
        The false-acceptance level spent on this candidate.
    method : str
        ``"bootstrap"`` (cases and seeds resampled) or ``"welch"`` (few seeds).
    resamples : int
        Number of bootstrap resamples drawn; 0 for Welch.
    """

    accepted: bool
    statistic: float
    upper_bound: float
    level: float
    method: str
    resamples: int


def acceptance_test(
    new_scores: np.ndarray,
    best_scores: np.ndarray,
    delta: float,
    alpha: float,
    candidate: int,
    min_bootstrap_seeds: int = 8,
    rng: np.random.Generator | int | None = 0,
) -> Verdict:
    """Test whether a challenger beats the current best by more than ``delta``.

    Parameters
    ----------
    new_scores, best_scores : np.ndarray
        Positive scores, lower is better, shape ``(cases, seeds)``. Both arms must have the
        same cases in the same row order; their seed counts may differ. The two arms run in
        the same batch, so the current best is measured again each time (plan, Sec. 6,
        step 1).
    delta : float
        Smallest improvement that counts, in natural-log units (0.05 is about 5 %).
    alpha : float
        False-acceptance rate allowed over all candidates of one problem, in (0, 1).
    candidate : int
        The candidate's number on its problem, starting at 1.
    min_bootstrap_seeds : int, optional
        Below this many seeds in either arm, Welch's t-test replaces the bootstrap
        (plan, Sec. 6, step 6).
    rng : numpy.random.Generator or int or None, optional
        Random source for the bootstrap. The default seed 0 makes verdicts reproducible.

    Returns
    -------
    Verdict
        The statistic, its upper bound, the level spent and the decision.

    Raises
    ------
    ValueError
        If the scores are not finite and positive, the grids disagree in their number of
        cases, an arm has fewer than 2 seeds, or a setting is out of range.

    Notes
    -----
    Candidate ``i`` is tested at level ``alpha * 6 / (pi**2 * i**2)``. Since
    ``sum_i 1/i**2 = pi**2 / 6``, the levels of all candidates add up to ``alpha``, so the
    chance of any false acceptance on the problem stays below ``alpha`` however many
    candidates are tried (plan, Sec. 6, step 5).

    The bootstrap resamples cases (rows, shared by both arms, because the cases carry the
    shared variation) and seeds (whole columns, independently in each arm, because one
    seed is one trained model scored on every case). This is the crossed-factor
    ("pigeonhole") bootstrap for a two-way array (Owen 2007, Ann. Appl. Stat. 1(2),
    386-411, doi:10.1214/07-AOAS122). It draws ``ceil(20 / level)`` resamples so that about 20
    resamples lie beyond the bound even at small levels (plan, Sec. 6, step 4). The bound
    is the ``1 - level`` percentile of the resampled Delta.

    Measured 2026-12-13, this percentile bootstrap accepts 1.3 to 1.8 times its level at
    the boundary with 10 to 20 seeds; see
    ``docs/notes/issues/bootstrap_acceptance_is_anti_conservative.md``.

    Welch's test (Welch 1947, Biometrika 34(1-2), 28-35, doi:10.1093/biomet/34.1-2.28)
    treats the cases as fixed: each seed's score is its log score averaged
    over cases, and the per-seed scores of the two arms are compared with Welch's
    unequal-variance t-test, one-sided, against a shift of ``-delta``.
    """
    new_log = np.log(_check_grid(new_scores, "new_scores"))
    best_log = np.log(_check_grid(best_scores, "best_scores"))
    if new_log.shape[0] != best_log.shape[0]:
        raise ValueError(
            f"both arms must score the same cases: new has {new_log.shape[0]} rows, "
            f"best has {best_log.shape[0]}"
        )
    if not (np.isfinite(delta) and delta >= 0):
        raise ValueError(f"delta must be finite and >= 0, got {delta}")
    if not 0 < alpha < 1:
        raise ValueError(f"alpha must be in (0, 1), got {alpha}")
    if int(candidate) != candidate or candidate < 1:
        raise ValueError(f"candidate must be an integer >= 1, got {candidate}")

    level = alpha * 6.0 / (np.pi**2 * candidate**2)
    statistic = float(new_log.mean() - best_log.mean())  # Eq. (1): equal seeds per case

    if min(new_log.shape[1], best_log.shape[1]) < min_bootstrap_seeds:
        # Per-seed log scores averaged over cases. The one-sided ("less") interval's
        # upper end is the Welch upper bound on mean(new) - mean(best).
        test = stats.ttest_ind(
            new_log.mean(axis=0),
            best_log.mean(axis=0),
            equal_var=False,
            alternative="less",
        )
        upper = float(test.confidence_interval(1.0 - level).high)
        return Verdict(upper < -delta, statistic, upper, level, "welch", 0)

    generator = np.random.default_rng(rng)
    n_cases = new_log.shape[0]
    resamples = int(np.ceil(20.0 / level))
    draws = np.empty(resamples)
    for start in range(0, resamples, 4096):  # blocks bound memory to 4096 resamples
        b = min(4096, resamples - start)
        cases = generator.integers(0, n_cases, size=(b, n_cases))
        arm_means = []
        for grid in (new_log, best_log):
            seeds = generator.integers(0, grid.shape[1], size=(b, grid.shape[1]))
            # per_case[j, c] = mean over resampled seeds of resample j, for every case c.
            per_case = grid[:, seeds].mean(axis=2).T
            arm_means.append(np.take_along_axis(per_case, cases, axis=1).mean(axis=1))
        draws[start : start + b] = arm_means[0] - arm_means[1]
    upper = float(np.quantile(draws, 1.0 - level, method="higher"))
    return Verdict(upper < -delta, statistic, upper, level, "bootstrap", resamples)


def _check_grid(scores: np.ndarray, name: str) -> np.ndarray:
    """Return ``scores`` as a float array after checking shape and values."""
    grid = np.asarray(scores, dtype=float)
    if grid.ndim != 2 or grid.shape[0] < 1 or grid.shape[1] < 2:
        raise ValueError(
            f"{name} must have shape (cases >= 1, seeds >= 2), got {grid.shape}"
        )
    if not np.all(np.isfinite(grid)) or np.any(grid <= 0):
        raise ValueError(
            f"{name} must be finite and > 0 (scores are compared on a log scale)"
        )
    return grid
