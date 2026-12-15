"""Adversarial tests of the acceptance rule (Build Plan v0.1, Sec. 6, "Acceptance rule").

Written by an independent review on 2026-12-13; see
``docs/notes/research/2026-12-13_review_acceptance.md``. The defects it found were fixed
the same day. The bootstrap it also tested was removed when the owner chose Welch's test
at every seed count (Q-STAT-1, D-038).
"""

import numpy as np
import pytest
from autoresearch.acceptance import acceptance_test
from hypothesis import given, settings
from hypothesis import strategies as st


def lognormal_grid(
    rng: np.random.Generator, cases: int, seeds: int, shift: float = 0.0
):
    """Positive scores exp(case effect + seed effect + cell noise + shift)."""
    return np.exp(
        rng.normal(0, 0.3, size=(cases, 1))
        + rng.normal(0, 0.1, size=(1, seeds))
        + rng.normal(0, 0.05, size=(cases, seeds))
        + shift
    )


# ------------------------------------------------------------------------- statistic


def test_statistic_is_eq1_with_unequal_seed_counts():
    """Eq. (1) per arm: mean over cases of the mean over that arm's own seeds."""
    new = np.exp(np.array([[0.0, 1.0, 2.0], [3.0, 3.0, 3.0]]))  # row means 1, 3
    best = np.exp(np.array([[1.0, 1.0], [0.0, 4.0]]))  # row means 1, 2
    v = acceptance_test(new, best, delta=0.0, alpha=0.05, candidate=1)
    assert v.statistic == pytest.approx(((1 - 1) + (3 - 2)) / 2)


# ----------------------------------------------------------------------- invariances


@settings(max_examples=40, deadline=None)
@given(
    cases=st.integers(1, 5),
    seeds_new=st.integers(2, 11),
    seeds_best=st.integers(2, 11),
    shift=st.floats(-3, 3),
    data_seed=st.integers(0, 2**32 - 1),
)
def test_shifting_the_challenger_shifts_statistic_and_bound(
    cases, seeds_new, seeds_best, shift, data_seed
):
    """Multiplying the challenger's scores by exp(shift) adds ``shift`` to Delta and to its
    bound."""
    rng = np.random.default_rng(data_seed)
    new, best = (
        lognormal_grid(rng, cases, seeds_new),
        lognormal_grid(rng, cases, seeds_best),
    )
    v0 = acceptance_test(new, best, 0.0, 0.05, 1)
    v1 = acceptance_test(new * np.exp(shift), best, 0.0, 0.05, 1)
    assert v1.statistic == pytest.approx(v0.statistic + shift, abs=1e-9)
    assert v1.upper_bound == pytest.approx(v0.upper_bound + shift, abs=1e-9)


@settings(max_examples=40, deadline=None)
@given(
    cases=st.integers(1, 6),
    seeds_new=st.integers(2, 12),
    seeds_best=st.integers(2, 12),
    data_seed=st.integers(0, 2**32 - 1),
)
def test_welch_invariances(cases, seeds_new, seeds_best, data_seed):
    """Swapping arms negates Delta; permuting cases (in both
    arms) or seeds (within an arm) changes nothing; the bound grows with the candidate
    number and does not depend on delta."""
    rng = np.random.default_rng(data_seed)
    new, best = (
        lognormal_grid(rng, cases, seeds_new),
        lognormal_grid(rng, cases, seeds_best),
    )
    v = acceptance_test(new, best, 0.0, 0.05, 2)
    swapped = acceptance_test(best, new, 0.0, 0.05, 2)
    assert swapped.statistic == pytest.approx(-v.statistic, abs=1e-12)
    rows = rng.permutation(cases)
    permuted = acceptance_test(
        new[rows][:, rng.permutation(seeds_new)], best[rows], 0.3, 0.05, 2
    )
    assert permuted.statistic == pytest.approx(v.statistic, abs=1e-12)
    assert permuted.upper_bound == pytest.approx(v.upper_bound, abs=1e-9)
    assert acceptance_test(new, best, 0.0, 0.05, 3).upper_bound > v.upper_bound


def test_input_layout_and_types_do_not_change_the_verdict():
    """Fortran order, non-contiguous views, integer scores, nested lists and numpy integer
    candidates give the same verdict as a contiguous float array."""
    rng = np.random.default_rng(22)
    new = np.round(lognormal_grid(rng, 4, 10, shift=-0.3) * 1000).astype(np.int64)
    best = np.round(lognormal_grid(rng, 4, 10) * 1000).astype(np.int64)
    ref = acceptance_test(new.astype(float), best.astype(float), 0.05, 0.05, 2)
    wide = np.zeros((4, 20))
    wide[:, ::2] = best
    for n, b, c in [
        (np.asfortranarray(new), best, 2),
        (new, wide[:, ::2], 2),
        (new.tolist(), best.tolist(), np.int64(2)),
        (new, best, np.uint8(2)),
    ]:
        # Memory layout changes numpy's summation order, hence the last bits of the floats.
        v = acceptance_test(n, b, 0.05, 0.05, c)
        assert (v.accepted, v.level) == (ref.accepted, ref.level)
        assert v.statistic == pytest.approx(ref.statistic, rel=1e-12)
        assert v.upper_bound == pytest.approx(ref.upper_bound, rel=1e-12)


# ------------------------------------------------------------- defects (fail on 2026-12-13)


@pytest.mark.parametrize("seeds", [3, 10])
def test_zero_seed_variance_fails_closed(seeds):
    """Every seed gives the same score in both arms, so seed noise cannot be estimated
    (most likely the seed is not reaching the trial). The rule refuses."""
    case_scores = np.array([[1.0], [2.0], [3.0]])
    new, best = np.tile(case_scores / 2, seeds), np.tile(case_scores, seeds)
    with pytest.raises(ValueError, match="seed-to-seed"):
        acceptance_test(new, best, 0.05, 0.05, 1)


def test_masked_array_is_refused():
    """A masked entry marks a missing score; ``np.asarray`` drops the mask and the hidden
    fill value is then scored as if it were real. The rule must refuse masked input."""
    new = np.ma.masked_array(np.full((3, 10), 0.5), mask=np.zeros((3, 10), bool))
    new[0, 0] = np.ma.masked
    with pytest.raises(ValueError):
        acceptance_test(new, np.ones((3, 10)), 0.05, 0.05, 1)


@pytest.mark.parametrize("candidate", [True, np.inf, np.nan, 2.0])
def test_invalid_candidate_is_refused_with_value_error(candidate):
    """The candidate number is a count: bool and every float, even 2.0, are refused with
    the module's ValueError."""
    with pytest.raises(ValueError, match="candidate"):
        acceptance_test(np.ones((2, 3)), np.ones((2, 3)), 0.05, 0.05, candidate)


def test_level_is_exact_for_a_narrow_integer_candidate():
    """``candidate**2`` is computed in the candidate's own dtype; an int32 candidate of
    70000 overflows and is tested at an 8x more lenient level, silently."""
    rng = np.random.default_rng(24)
    new, best = lognormal_grid(rng, 2, 3), lognormal_grid(rng, 2, 3)
    v = acceptance_test(new, best, 0.05, 0.05, np.int32(70000))
    assert v.level == pytest.approx(0.05 * 6 / (np.pi**2 * 70000.0**2), rel=1e-12)


@pytest.mark.slow
def test_welch_holds_its_level_at_a_later_candidate():
    """Plan Sec. 6 step 5 bounds the total false-acceptance rate by alpha only if each
    candidate is accepted at most at its level. At candidate 6 (level 8.4e-4), with 10
    seeds per arm and case effects shared by both arms, a challenger better by exactly
    delta must be accepted at most at that level. The plan's percentile bootstrap accepted
    it 3.8 times its level here (0.00325 over 20,000 runs, measured 2026-12-13), while
    Welch accepted it at 0.00085."""
    rng = np.random.default_rng(26)
    cases, seeds, delta, sims = 8, 10, 0.05, 8000
    accepted = 0
    for _ in range(sims):
        case_effect = rng.normal(0, 0.3, size=(cases, 1))
        arms = [
            np.exp(
                1
                + case_effect
                + rng.normal(0, 0.1, size=(1, seeds))
                + rng.normal(0, 0.05, size=(cases, seeds))
                + shift
            )
            for shift in (-delta, 0.0)
        ]
        v = acceptance_test(*arms, delta, 0.05, 6)
        accepted += v.accepted
    se = np.sqrt(v.level * (1 - v.level) / sims)
    assert accepted / sims < v.level + 4 * se, (accepted / sims, v.level)


@pytest.mark.parametrize(
    ("cases", "seeds_new", "seeds_best", "candidate"),
    [(3, 4, 4, 1), (5, 2, 7, 3), (1, 2, 2, 1), (4, 8, 3, 10)],
)
def test_bound_matches_welch_satterthwaite_without_scipy_stats(
    cases, seeds_new, seeds_best, candidate
):
    """The bound, recomputed from the primary formulas with no call into ``scipy.stats``.

    With per-seed means ``x`` (challenger) and ``y`` (best), ``a = s_x**2 / n_x`` and
    ``b = s_y**2 / n_y``, the statistic ``(mean x - mean y - shift) / sqrt(a + b)`` is referred
    to Student's t with ``f = (a + b)**2 / (a**2 / (n_x - 1) + b**2 / (n_y - 1))`` degrees of
    freedom. Ref: Welch 1947, Biometrika 34(1-2), 28-35 (the approximate degrees of freedom
    ``f``); Satterthwaite 1946, Biometrics Bulletin 2(6), 110-114 (the same approximation for a
    general sum of mean squares). The equation numbers are not given because the adversarial
    check of 15 Dec 2026 could not open either paper. The t quantile comes from the regularized
    incomplete beta function, ``P(|T| > t) = I_{f/(f+t^2)}(f/2, 1/2)`` (Abramowitz and Stegun
    1964, Handbook of Mathematical Functions, Eq. 26.7.1).
    """
    from scipy import special

    rng = np.random.default_rng(100 + candidate)
    new = np.exp(rng.normal(0.0, 0.3, (cases, seeds_new)))
    best = np.exp(rng.normal(0.2, 0.6, (cases, seeds_best)))
    v = acceptance_test(new, best, 0.05, 0.05, candidate)
    x, y = np.log(new).mean(axis=0), np.log(best).mean(axis=0)
    a, b = x.var(ddof=1) / x.size, y.var(ddof=1) / y.size
    f = (a + b) ** 2 / (a**2 / (x.size - 1) + b**2 / (y.size - 1))
    level = 0.05 * 6 / (np.pi**2 * candidate**2)
    z = special.betaincinv(
        f / 2, 0.5, 2 * level
    )  # z = f / (f + t**2) at the upper quantile
    upper = x.mean() - y.mean() + np.sqrt(f * (1 - z) / z) * np.sqrt(a + b)
    assert v.level == pytest.approx(level, rel=1e-12)
    assert v.upper_bound == pytest.approx(upper, rel=1e-9)
    assert v.accepted == (upper < -0.05)
