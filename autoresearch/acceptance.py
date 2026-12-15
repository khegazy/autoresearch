"""The acceptance rule: does a challenger beat the current best by more than delta.

The rule follows Build Plan v0.1, Section 6 ("Acceptance rule"). The professor fixes its
settings (``delta``, ``alpha`` and the seed count) in ``lab.yaml`` before launch; this
module only computes.

Scores are positive and lower is better (errors, losses). Each arm is a grid of scores
with one row per evaluation case and one column per seed, where a column is one trial: one
trained model evaluated on every case. The statistic is the mean log-ratio of
Eq. (1) of the plan,

    Delta = mean_c [ mean_s log S_new[c, s] - mean_s log S_best[c, s] ],

and the challenger is accepted only if a one-sided upper confidence bound on Delta, at the
level spent on this candidate, lies below ``-delta``. The bound is Welch's at every seed
count (decision D-038, the owner's answer to Q-STAT-1).
"""

import numbers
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
    """

    accepted: bool
    statistic: float
    upper_bound: float
    level: float


def acceptance_test(
    new_scores: np.ndarray,
    best_scores: np.ndarray,
    delta: float,
    alpha: float,
    candidate: int,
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

    Returns
    -------
    Verdict
        The statistic, its upper bound, the level spent and the decision.

    Raises
    ------
    ValueError
        If the scores are masked, not finite or not positive; the grids disagree in their
        number of cases; an arm has fewer than 2 seeds; neither arm varies from seed to
        seed (the seed probably never reached the trial); or a setting is out of range.

    Notes
    -----
    Candidate ``i`` is tested at level ``alpha * 6 / (pi**2 * i**2)``. Since
    ``sum_i 1/i**2 = pi**2 / 6``, the levels of all candidates add up to ``alpha``, so the
    chance of any false acceptance on the problem stays below ``alpha`` however many
    candidates are tried (plan, Sec. 6, step 5).

    Welch's test (Welch 1947, Biometrika 34(1-2), 28-35, doi:10.1093/biomet/34.1-2.28)
    treats the cases as fixed: each seed's score is its log score averaged over cases, and
    the per-seed scores of the two arms are compared with Welch's unequal-variance t-test,
    one-sided, against a shift of ``-delta``. The mean of the per-seed scores is Delta of
    Eq. (1), since averaging over cases and over seeds commute.

    The plan (Sec. 6, steps 4 and 6) used a crossed case-and-seed bootstrap from 8 seeds
    up. Measured 2026-12-13, that percentile bootstrap accepted 1.3 to 1.8 times its level
    at the boundary with 10 to 20 seeds, and 3.8 times at candidate 6, because it
    estimates the spread with divisor ``k`` instead of ``k - 1`` and uses normal instead
    of Student-t tails. Welch held its level in the same simulations, which had equal
    spreads in both arms, so it is used at every seed count
    (``docs/notes/research/2026-12-13_review_acceptance.md``; D-038). Welch's test is an
    approximation (Welch 1947, Biometrika 34, 28-35): with 4 seeds and one arm's variance
    10 to 30 times the other's it accepts 1.3 to 2.9 times its level at candidates 3 to 10
    (``docs/notes/research/2026-12-14_acceptance_rule_explained.md``, Sec. 2.6; issue
    ``welch_exceeds_level_with_unequal_spreads.md``).
    Because the cases are fixed, the test asks whether the challenger is better on these
    cases; whether that carries over to new cases is checked by the hidden full evaluation.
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
    # bool is an Integral subclass; a narrow numpy integer would overflow when squared.
    if isinstance(candidate, bool) or not isinstance(candidate, numbers.Integral):
        raise ValueError(f"candidate must be an integer >= 1, got {candidate!r}")
    if candidate < 1:
        raise ValueError(f"candidate must be an integer >= 1, got {candidate}")
    if np.ptp(new_log.mean(axis=0)) == 0 and np.ptp(best_log.mean(axis=0)) == 0:
        raise ValueError(
            "no seed-to-seed variation in either arm: check that the seed reaches the "
            "trial; a truly deterministic method needs a rule without seed noise"
        )

    level = alpha * 6.0 / (np.pi**2 * float(int(candidate)) ** 2)
    statistic = float(new_log.mean() - best_log.mean())  # Eq. (1): equal seeds per case

    # Per-seed log scores averaged over cases. The one-sided ("less") interval's upper end
    # is the Welch upper bound on mean(new) - mean(best).
    test = stats.ttest_ind(
        new_log.mean(axis=0),
        best_log.mean(axis=0),
        equal_var=False,
        alternative="less",
    )
    upper = float(test.confidence_interval(1.0 - level).high)
    return Verdict(upper < -delta, statistic, upper, level)


def _check_grid(scores: np.ndarray, name: str) -> np.ndarray:
    """Return ``scores`` as a float array after checking type, shape and values."""
    if isinstance(scores, np.ma.MaskedArray):
        raise ValueError(
            f"{name}: masked arrays are refused; a missing score is a failure"
        )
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
