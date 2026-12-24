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

import itertools
import math
import numbers
from dataclasses import dataclass

import numpy as np
from scipy import stats

# An arm whose per-seed mean log scores differ by less than SEED_SPREAD_RTOL * max(|mean|, 1)
# is treated as having no seed-to-seed variation (the seed probably never reached the trial,
# and what remains is rounding noise). The scale is the arm's mean log score, floored at 1 so
# that scores near 1 (mean log score near 0) do not get a vanishing tolerance. Choice:
# float64 rounding moves one log score by about 1e-16, and a long reduction accumulates a
# few hundred times that, so 1e-9 lies well above any rounding noise, while the seed-to-seed
# spread of a real training run (1e-4 and up) lies far above 1e-9. A method computed in
# float32 has rounding noise near 1e-7, above this tolerance, so it is not refused.
# Decided: Q-STAT-3 (answered.md).
SEED_SPREAD_RTOL = 1e-9


class NoSeedVariationError(ValueError):
    """Neither arm of a comparison varies from seed to seed (see :data:`SEED_SPREAD_RTOL`); :func:`boundary_rate` skips such a pair."""


def candidate_level(alpha: float, candidate: int) -> float:
    """Return the false-acceptance level spent on candidate number ``candidate``.

    Candidate ``i`` is tested at level ``alpha * 6 / (pi**2 * i**2)`` (plan, Sec. 6,
    step 5). Since ``sum_i 1/i**2 = pi**2 / 6``, the levels of all candidates add up to
    ``alpha``, so the chance of any false acceptance on the problem stays below ``alpha``
    however many candidates are tried.

    Parameters
    ----------
    alpha : float
        False-acceptance rate allowed over all candidates of one problem, in (0, 1).
    candidate : int
        The candidate's number on its problem, starting at 1.

    Returns
    -------
    float
        The level of this candidate, in (0, alpha).

    Raises
    ------
    ValueError
        If ``alpha`` is not in (0, 1) or ``candidate`` is not an integer >= 1.
    """
    if not 0 < alpha < 1:
        raise ValueError(f"alpha must be in (0, 1), got {alpha}")
    # bool is an Integral subclass; a narrow numpy integer would overflow when squared.
    if isinstance(candidate, bool) or not isinstance(candidate, numbers.Integral):
        raise ValueError(f"candidate must be an integer >= 1, got {candidate!r}")
    if candidate < 1:
        raise ValueError(f"candidate must be an integer >= 1, got {candidate}")
    return alpha * 6.0 / (np.pi**2 * float(int(candidate)) ** 2)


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
        same cases in the same row order and the same number of seeds. The two arms run in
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
        number of cases or of seeds; an arm has fewer than 2 seeds; neither arm varies from
        seed to seed, meaning the spread of each arm's per-seed mean log scores is below
        ``SEED_SPREAD_RTOL`` times the larger of that arm's mean log score and 1 (the seed
        probably never reached the trial); or a setting is out of range.

    Notes
    -----
    Candidate ``i`` is tested at the level of :func:`candidate_level`.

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

    Unequal seed counts are refused (Q-STAT-4, answered.md). Measured
    in the adversarial check of 2026-12-15 (400 000 simulated draws per row, normal noise,
    candidate 1, challenger better by exactly ``delta``, report Section 3 item 3): with 2
    seeds in the challenger arm and 8 in the best arm, the acceptance rate divided by the
    level is 1.68 at equal spreads, 1.71 when the best arm's variance is 0.03 times the
    challenger's, and 0.90 when it is 30 times as large. The standard error of each ratio
    is about 0.01. The excess therefore needs no difference in spread. The caller must
    rerun a failed seed before asking for a verdict.

    Few seeds make the rule more conservative, not less. Measured in the same simulations
    (equal counts, equal spreads, boundary case, candidate 1), rate / level is 0.49 at 2
    seeds, 0.71 at 3 and 0.84 at 4: with 2 seeds the bound is very wide, so a real
    improvement is rarely accepted, but a false acceptance is not made more likely. For this
    reason no minimum above 2 seeds is enforced.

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
    level = candidate_level(alpha, candidate)
    if new_log.shape[1] != best_log.shape[1]:
        raise ValueError(
            f"both arms must have the same number of seeds: new has {new_log.shape[1]}, "
            f"best has {best_log.shape[1]} (the rule accepts about 1.7 times its level at "
            "2 seeds against 8; rerun the failed seeds)"
        )
    # Per-seed log scores averaged over cases.
    new_seeds, best_seeds = new_log.mean(axis=0), best_log.mean(axis=0)
    if all(
        np.ptp(arm) < SEED_SPREAD_RTOL * max(abs(arm.mean()), 1.0)
        for arm in (new_seeds, best_seeds)
    ):
        raise NoSeedVariationError(
            "no seed-to-seed variation in either arm: check that the seed reaches the "
            "trial; a truly deterministic method needs a rule without seed noise"
        )

    statistic = float(new_log.mean() - best_log.mean())  # Eq. (1): equal seeds per case

    # Ref: the statistic t = (mean_x - mean_y) / sqrt(s_x^2/n_x + s_y^2/n_y) and the degrees of
    # freedom f = (s_x^2/n_x + s_y^2/n_y)^2 / ((s_x^2/n_x)^2/(n_x-1) + (s_y^2/n_y)^2/(n_y-1)) as
    # printed (unnumbered) in the NIST/SEMATECH e-Handbook of Statistical Methods, Sec. 1.3.5.3,
    # https://www.itl.nist.gov/div898/handbook/eda/section3/eda353.htm, which calls them "the
    # Welch-Satterthwaite formulation" and cites Welch (1947). The 1947 and 1946 papers themselves
    # were not readable when this was checked (15 Dec 2026), so no equation number of theirs is
    # given. tests/test_acceptance_adversarial.py checks the bound against these two formulas.
    # The one-sided ("less") interval's upper end is the Welch upper bound on
    # mean(new) - mean(best).
    test = stats.ttest_ind(
        new_seeds,
        best_seeds,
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


def seed_spread(scores: np.ndarray) -> tuple[np.ndarray, float]:
    """Return the seed-to-seed spread of one arm: the sample standard deviation of the log score over seeds, per case and overall.

    The numbers the lab takes from a problem's ``noise`` runs (C-47; spec Sec. 5.5.5), for the automatic
    key-finding margin and the boundary rates of ``what_if``. With ``S[c, s]`` the score of case ``c`` under
    seed ``s`` and ``n`` seeds,

        sd_c = sqrt( sum_s (log S[c, s] - mean_s log S[c, s])^2 / (n - 1) ),
        sd   = sqrt( sum_s (m_s - mean_s m_s)^2 / (n - 1) ),  m_s = mean_c log S[c, s].

    ``m_s`` is the per-seed score of the Welch test in :func:`acceptance_test` (Eq. (1) averaged over cases),
    so ``sd`` is the spread that test's per-seed values have. Divisor ``n - 1`` as in the Welch test.

    Parameters
    ----------
    scores : np.ndarray
        Positive scores, lower is better, shape ``(cases, seeds)`` with at least 2 seeds.

    Returns
    -------
    tuple of (np.ndarray, float)
        ``(sd_c with shape (cases,), sd)``, in natural-log units.

    Raises
    ------
    ValueError
        If the scores are masked, not finite, not positive, or have fewer than 2 seeds.
    """
    log = np.log(_check_grid(scores, "scores"))
    return log.std(axis=1, ddof=1), float(log.mean(axis=0).std(ddof=1))


def boundary_rate(
    grid: np.ndarray,
    delta: float,
    alpha: float,
    seeds: int,
    candidate: int = 1,
    max_pairs: int = 400,
    shift: float | None = None,
) -> tuple[float, int]:
    """Return the share of comparisons that the rule accepts when one noise arm is shifted by ``shift``, from one arm's noise runs (``what_if``; spec Sec. 5.5.7, item 4).

    With the default ``shift=None`` (shift by ``delta``) this is the boundary rate, which does not depend on ``delta``. With
    ``shift`` set to another rule's ``delta`` it is the rate at which this rule accepts a change that truly improves by that much,
    which does depend on ``delta``; ``what_if`` uses it to show whether a proposed ``delta`` is easier than the current one. That
    second use is this lab's own addition, not a test of the acceptance-rule guide (the guide has no test that depends on ``delta``).

    The boundary test of the acceptance-rule guide ("Tests to run on the rule before launch", item 1): the baseline is compared
    with a copy of itself whose scores are lower (better) by exactly ``delta``, and the rule should accept about its level. Here the
    baseline is the columns of ``grid`` (one column is one noise run, one seed): an ordered pair ``(A, B)`` of disjoint groups of
    ``seeds`` columns gives one comparison, ``acceptance_test(B * exp(-shift), A, delta, alpha, candidate)``, so each arm's scores come
    from different runs and a seed's noise never sits in both arms. With few columns every ordered pair is used; otherwise
    ``max_pairs`` pairs are drawn from a generator with a fixed seed (the guide's "about 400 comparisons" pins a 5% rate to
    about one point), so the answer is the same each time it is asked. A pair in which neither arm varies from seed to seed
    (for example tied scores with 2 seeds) cannot be tested: it is skipped and left out of the count, and only if every pair is
    skipped does the call raise.

    Parameters
    ----------
    grid : np.ndarray
        Positive scores, lower is better, shape ``(cases, runs)`` with ``runs >= 2 * seeds``.
    delta, alpha : float
        The rule's settings (natural-log units; false-acceptance rate over all candidates).
    seeds : int
        Seeds per arm, at least 2.
    candidate : int
        Position of the candidate whose level is tested (default 1, the loosest).
    max_pairs : int
        The most comparisons made.
    shift : float or None
        Improvement, in natural-log units, given to the second arm; ``None`` means ``delta`` (the boundary test) and ``0.0`` means none.

    Returns
    -------
    tuple of (float, int)
        ``(share accepted, comparisons made)``.

    Raises
    ------
    ValueError
        If ``grid`` has fewer than ``2 * seeds`` runs, :func:`acceptance_test` refuses a setting, or every pair is skipped (below).
        A pair whose two arms both lack seed-to-seed variation (:class:`NoSeedVariationError`) is skipped and not counted, so the rate
        is the share accepted of the comparisons the rule can judge (the second number returned counts those only). Whether a
        pair is skipped depends on the noise runs and not on ``delta`` or ``alpha``; a ``shift`` moves an arm's mean log score, which
        sets the cutoff (:data:`SEED_SPREAD_RTOL`) when that mean is beyond 1 in size, so with another ``shift`` it is almost always
        the same pairs, and only a spread within about 1e-9 (relative) of the cutoff can differ.
    """
    grid = _check_grid(grid, "grid")
    runs = grid.shape[1]
    if seeds < 2 or runs < 2 * seeds:
        raise ValueError(
            f"the boundary test needs seeds >= 2 and at least 2 x seeds = {2 * seeds} noise runs, got {runs}"
        )
    total = math.comb(runs, seeds) * math.comb(runs - seeds, seeds)
    if total <= max_pairs:
        pairs = (
            (a, b)
            for a in itertools.combinations(range(runs), seeds)
            for b in itertools.combinations(
                [r for r in range(runs) if r not in a], seeds
            )
        )
    else:
        rng = np.random.default_rng(0)
        pairs = (
            tuple(map(list, np.split(rng.permutation(runs)[: 2 * seeds], 2)))
            for _ in range(max_pairs)
        )
    shift = delta if shift is None else shift
    accepted = made = 0
    for a, b in pairs:
        try:
            accepted += acceptance_test(
                grid[:, list(b)] * np.exp(-shift),
                grid[:, list(a)],
                delta,
                alpha,
                candidate,
            ).accepted
        except NoSeedVariationError:
            continue
        made += 1
    if not made:
        raise ValueError(
            f"no comparison could be made: no seed-to-seed variation in either arm of any pair, or no pair asked for (max_pairs={max_pairs})"
        )
    return accepted / made, made
