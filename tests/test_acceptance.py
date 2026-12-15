"""Tests of the acceptance rule (Build Plan v0.1, Sec. 6)."""

import numpy as np
import pytest
from autoresearch.acceptance import SEED_SPREAD_RTOL, acceptance_test, candidate_level
from scipy import stats


def grid(rng, cases, seeds, shift=0.0, case_effect=None, sd=0.1):
    """Positive scores exp(1 + case effect + seed effect + noise + shift)."""
    if case_effect is None:
        case_effect = np.zeros(cases)
    seed_effect = rng.normal(0, sd, size=seeds)
    noise = rng.normal(0, sd / 2, size=(cases, seeds))
    return np.exp(1.0 + case_effect[:, None] + seed_effect[None, :] + noise + shift)


def test_statistic_is_eq1_by_hand():
    new = np.array(
        [[1.0, np.e], [np.e, np.e**2]]
    )  # log: [[0,1],[1,2]] -> row means .5, 1.5
    best = np.array([[np.e, np.e**3], [np.e, np.e]])  # log: [[1,3],[1,1]] -> 2, 1
    v = acceptance_test(new, best, delta=0.0, alpha=0.05, candidate=1)
    assert v.statistic == pytest.approx(((0.5 - 2) + (1.5 - 1)) / 2)


def test_levels_spend_alpha_over_all_candidates():
    rng = np.random.default_rng(1)
    new, best = grid(rng, 2, 3), grid(rng, 2, 3)
    alpha = 0.05
    levels = [acceptance_test(new, best, 0.0, alpha, i).level for i in range(1, 2001)]
    assert levels[0] == pytest.approx(alpha * 6 / np.pi**2)
    assert np.all(np.diff(levels) < 0)
    # Partial sum S_N = alpha * (6/pi^2) * sum_{i<=N} 1/i^2 < alpha, and the tail is < 1/N.
    assert sum(levels) < alpha
    assert alpha - sum(levels) < alpha * 6 / np.pi**2 / 2000


def test_the_level_has_one_source_and_validates_its_inputs():
    assert candidate_level(0.05, 3) == pytest.approx(0.05 * 6 / (np.pi**2 * 9))
    assert candidate_level(0.05, np.int32(70000)) == pytest.approx(
        0.05 * 6 / (np.pi**2 * 70000.0**2), rel=1e-12
    )
    for alpha, candidate in [(1.0, 1), (0.05, 0), (0.05, 1.5), (0.05, True)]:
        with pytest.raises(ValueError, match="must be"):
            candidate_level(alpha, candidate)
    rng = np.random.default_rng(1)
    new, best = grid(rng, 2, 3), grid(rng, 2, 3)
    assert acceptance_test(new, best, 0.0, 0.05, 4).level == candidate_level(0.05, 4)


@pytest.mark.parametrize(("seeds_new", "seeds_best"), [(2, 8), (8, 2), (3, 4)])
def test_unequal_seed_counts_are_refused(seeds_new, seeds_best):
    """At 2 seeds against 8 with equal spreads the rule accepts at about 1.7 times its level."""
    rng = np.random.default_rng(4)
    with pytest.raises(ValueError, match="same number of seeds"):
        acceptance_test(
            grid(rng, 3, seeds_new), grid(rng, 3, seeds_best), 0.05, 0.05, 1
        )


def test_near_zero_seed_variation_is_refused_with_a_tolerance():
    """One rounding unit of seed spread in one arm and none in the other is not variation."""
    with pytest.raises(ValueError, match="seed-to-seed"):
        acceptance_test(
            np.array([[1, 1 + 1e-15]]), np.array([[2.0, 2.0]]), 0.05, 0.05, 1
        )
    # The tolerance is relative to the arm's mean log score, floored at 1.
    scale = 100.0
    logs = np.array([[scale, scale * (1 + 0.5 * SEED_SPREAD_RTOL)]])
    with pytest.raises(ValueError, match="seed-to-seed"):
        acceptance_test(np.exp(logs), np.exp(logs), 0.05, 0.05, 1)
    wider = np.array([[scale, scale * (1 + 10 * SEED_SPREAD_RTOL)]])
    assert acceptance_test(np.exp(wider), np.exp(wider), 0.05, 0.05, 1).statistic == 0
    # Ordinary spread in both arms is tested; so is ordinary spread in one arm only (SciPy
    # warns about the flat arm's precision, which is not a refusal).
    rng = np.random.default_rng(6)
    acceptance_test(grid(rng, 3, 4), grid(rng, 3, 4), 0.05, 0.05, 1)
    with pytest.warns(RuntimeWarning, match="[Pp]recision"):
        acceptance_test(grid(rng, 3, 4), np.full((3, 4), 2.0), 0.05, 0.05, 1)


def test_welch_bound_matches_textbook_formula():
    rng = np.random.default_rng(2)
    new, best = grid(rng, 4, 4, shift=-0.2), grid(rng, 4, 4)
    v = acceptance_test(new, best, delta=0.05, alpha=0.05, candidate=3)
    a, b = np.log(new).mean(axis=0), np.log(best).mean(axis=0)
    va, vb = a.var(ddof=1) / a.size, b.var(ddof=1) / b.size
    df = (va + vb) ** 2 / (va**2 / (a.size - 1) + vb**2 / (b.size - 1))
    upper = a.mean() - b.mean() + stats.t.ppf(1 - v.level, df) * np.sqrt(va + vb)
    assert v.upper_bound == pytest.approx(upper, rel=1e-10)
    assert v.accepted == (upper < -0.05)


@pytest.mark.parametrize("seeds", [3, 10])
def test_clear_cases(seeds):
    rng = np.random.default_rng(3)
    best = grid(rng, 6, seeds)
    much_better = grid(rng, 6, seeds, shift=-1.0)
    worse = grid(rng, 6, seeds, shift=+0.5)
    assert acceptance_test(much_better, best, 0.05, 0.05, 1).accepted
    assert not acceptance_test(worse, best, 0.05, 0.05, 1).accepted
    assert not acceptance_test(best, best, 0.05, 0.05, 1).accepted


def test_scale_invariance():
    """Multiplying every score by a constant changes nothing: the rule is on log ratios."""
    rng = np.random.default_rng(5)
    new, best = grid(rng, 5, 10, shift=-0.2), grid(rng, 5, 10)
    v1 = acceptance_test(new, best, 0.05, 0.05, 2)
    v2 = acceptance_test(new * 1e6, best * 1e6, 0.05, 0.05, 2)
    assert v1.statistic == pytest.approx(v2.statistic)
    assert v1.upper_bound == pytest.approx(v2.upper_bound)


@pytest.mark.parametrize(
    ("new", "best", "kwargs", "match"),
    [
        (np.ones((3, 4)), np.ones((2, 4)), {}, "same cases"),
        (np.ones(4), np.ones((1, 4)), {}, "shape"),
        (np.ones((3, 1)), np.ones((3, 4)), {}, "shape"),
        (np.zeros((3, 4)), np.ones((3, 4)), {}, "> 0"),
        (np.full((3, 4), np.nan), np.ones((3, 4)), {}, "finite"),
        (np.ones((3, 4)), np.ones((3, 4)), {"alpha": 1.0}, "alpha"),
        (np.ones((3, 4)), np.ones((3, 4)), {"delta": -0.1}, "delta"),
        (np.ones((3, 4)), np.ones((3, 4)), {"candidate": 0}, "candidate"),
        (np.ones((3, 4)), np.ones((3, 4)), {"candidate": 1.5}, "candidate"),
    ],
)
def test_invalid_input_is_refused(new, best, kwargs, match):
    args = {"delta": 0.05, "alpha": 0.05, "candidate": 1} | kwargs
    with pytest.raises(ValueError, match=match):
        acceptance_test(new, best, **args)


def boundary_rate(seeds, cases, sims, candidate, seed):
    """Share accepted when the challenger is better by exactly delta (true Delta = -delta)."""
    rng = np.random.default_rng(seed)
    delta, accepted, level = 0.05, 0, None
    for _ in range(sims):
        case_effect = rng.normal(0, 0.3, size=cases)  # shared by both arms
        best = grid(rng, cases, seeds, case_effect=case_effect)
        new = grid(rng, cases, seeds, shift=-delta, case_effect=case_effect)
        v = acceptance_test(new, best, delta, 0.05, candidate)
        accepted += v.accepted
        level = v.level
    return accepted / sims, level


@pytest.mark.slow
@pytest.mark.parametrize(
    ("seeds", "cases", "seed"),
    [(3, 5, 10), (10, 8, 12), (10, 30, 11), (20, 8, 13)],
)
def test_welch_holds_its_level_at_the_boundary(seeds, cases, seed):
    """A challenger better by exactly delta is accepted at most at the level, and not far
    below it. With equal seed counts Welch's statistic is the pooled t (exactly t with
    2k-2 df under normal noise) but it estimates fewer df, so it is mildly conservative.
    The plan's percentile bootstrap failed the 10- and 20-seed rows here, accepting 1.3 to
    1.8 times its level (measured 2026-12-13; D-038)."""
    rate, level = boundary_rate(seeds, cases, sims=6000, candidate=1, seed=seed)
    se = np.sqrt(level * (1 - level) / 6000)
    assert level / 2 < rate < level + 4 * se, (rate, level)
