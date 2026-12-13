"""Adversarial tests of the acceptance rule (Build Plan v0.1, Sec. 6, "Acceptance rule").

Written by an independent review on 2026-12-13; see
``docs/notes/research/2026-12-13_review_acceptance.md``. The defects it found were fixed
the same day, except the bootstrap's calibration, which is the owner's call (Q-STAT-1)
and is held by a strict xfail.
"""

import tracemalloc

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


# ---------------------------------------------------------------- statistic and bootstrap


def test_statistic_is_eq1_with_unequal_seed_counts():
    """Eq. (1) per arm: mean over cases of the mean over that arm's own seeds."""
    new = np.exp(np.array([[0.0, 1.0, 2.0], [3.0, 3.0, 3.0]]))  # row means 1, 3
    best = np.exp(np.array([[1.0, 1.0], [0.0, 4.0]]))  # row means 1, 2
    v = acceptance_test(new, best, delta=0.0, alpha=0.05, candidate=1)
    assert v.statistic == pytest.approx(((1 - 1) + (3 - 2)) / 2)


def reference_bootstrap_upper(new_log, best_log, level, generator):
    """Plain-loop pigeonhole bootstrap that draws random numbers in the module's order.

    Per block of at most 1024 resamples: case counts (shared by both arms), then seed
    counts of the new arm, then of the best arm. Counts are expanded back into indices,
    and each resample's Delta is the mean of the log grid restricted to the resampled
    cases and that arm's seeds.
    """
    n_cases, k_new, k_best = new_log.shape[0], new_log.shape[1], best_log.shape[1]
    resamples = int(np.ceil(20.0 / level))
    draws = []
    for start in range(0, resamples, 1024):
        b = min(1024, resamples - start)
        cases = generator.multinomial(n_cases, np.full(n_cases, 1 / n_cases), b)
        seeds_new = generator.multinomial(k_new, np.full(k_new, 1 / k_new), b)
        seeds_best = generator.multinomial(k_best, np.full(k_best, 1 / k_best), b)
        for j in range(b):
            c = np.repeat(np.arange(n_cases), cases[j])
            draws.append(
                new_log[np.ix_(c, np.repeat(np.arange(k_new), seeds_new[j]))].mean()
                - best_log[
                    np.ix_(c, np.repeat(np.arange(k_best), seeds_best[j]))
                ].mean()
            )
    return float(np.quantile(draws, 1.0 - level, method="higher")), resamples


def test_bootstrap_index_handling_matches_plain_loop():
    """Shared case draws, independent seed draws per arm, unequal seed counts, and
    several blocks of 1024 resamples (candidate 3 draws 5922)."""
    rng = np.random.default_rng(20)
    new, best = lognormal_grid(rng, 4, 9, shift=-0.2), lognormal_grid(rng, 4, 12)
    v = acceptance_test(new, best, 0.05, 0.05, 3, rng=99)
    upper, resamples = reference_bootstrap_upper(
        np.log(new), np.log(best), v.level, np.random.default_rng(99)
    )
    assert v.method == "bootstrap" and v.resamples == resamples > 1024
    assert v.upper_bound == pytest.approx(upper, rel=1e-12, abs=1e-12)


def test_resample_count_at_candidate_20():
    """Plan Sec. 6 step 4: at least 20 / level resamples at the small levels late
    candidates reach (level 7.6e-5 at candidate 20)."""
    rng = np.random.default_rng(21)
    new, best = lognormal_grid(rng, 3, 8), lognormal_grid(rng, 3, 8)
    v = acceptance_test(new, best, 0.05, 0.05, 20)
    assert v.level == pytest.approx(0.05 * 6 / (np.pi**2 * 400))
    assert v.resamples >= 20 / v.level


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
    bound, for both methods (the bootstrap with the same random source)."""
    rng = np.random.default_rng(data_seed)
    new, best = (
        lognormal_grid(rng, cases, seeds_new),
        lognormal_grid(rng, cases, seeds_best),
    )
    v0 = acceptance_test(new, best, 0.0, 0.05, 1, rng=1)
    v1 = acceptance_test(new * np.exp(shift), best, 0.0, 0.05, 1, rng=1)
    assert v1.method == v0.method
    assert v1.statistic == pytest.approx(v0.statistic + shift, abs=1e-9)
    assert v1.upper_bound == pytest.approx(v0.upper_bound + shift, abs=1e-9)


@settings(max_examples=40, deadline=None)
@given(
    cases=st.integers(1, 6),
    seeds_new=st.integers(2, 7),
    seeds_best=st.integers(2, 7),
    data_seed=st.integers(0, 2**32 - 1),
)
def test_welch_invariances(cases, seeds_new, seeds_best, data_seed):
    """Welch (fewer than 8 seeds): swapping arms negates Delta; permuting cases (in both
    arms) or seeds (within an arm) changes nothing; the bound grows with the candidate
    number and does not depend on delta."""
    rng = np.random.default_rng(data_seed)
    new, best = (
        lognormal_grid(rng, cases, seeds_new),
        lognormal_grid(rng, cases, seeds_best),
    )
    v = acceptance_test(new, best, 0.0, 0.05, 2)
    assert v.method == "welch"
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
        assert (v.accepted, v.level, v.method, v.resamples) == (
            ref.accepted,
            ref.level,
            ref.method,
            ref.resamples,
        )
        assert v.statistic == pytest.approx(ref.statistic, rel=1e-12)
        assert v.upper_bound == pytest.approx(ref.upper_bound, rel=1e-12)


def test_random_source_forms_agree():
    """An int seed and a Generator built from it give the same verdict."""
    rng = np.random.default_rng(23)
    new, best = lognormal_grid(rng, 3, 10), lognormal_grid(rng, 3, 10)
    assert acceptance_test(new, best, 0.05, 0.05, 1, rng=5) == acceptance_test(
        new, best, 0.05, 0.05, 1, rng=np.random.default_rng(5)
    )


# ------------------------------------------------------------- defects (fail on 2026-12-13)


@pytest.mark.parametrize("seeds", [3, 10])  # Welch, bootstrap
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


def test_bootstrap_memory_does_not_scale_with_cases_times_block():
    """Each 4096-resample block builds a (cases, 4096, seeds) array per arm, so 1000 cases
    and 10 seeds take about 0.4 GB (2000 cases: 0.85 GB measured), and 10^4 cases would take
    several GB. Weighting seeds by their resample counts needs only (cases, 4096)."""
    rng = np.random.default_rng(25)
    new, best = lognormal_grid(rng, 1000, 10), lognormal_grid(rng, 1000, 10)
    tracemalloc.start()
    try:
        acceptance_test(new, best, 0.05, 0.05, 3)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 150e6, f"peak {peak / 1e6:.0f} MB"


@pytest.mark.slow
@pytest.mark.xfail(
    strict=True,
    reason="docs/notes/issues/bootstrap_acceptance_is_anti_conservative.md (Q-STAT-1)",
)
def test_bootstrap_holds_its_level_at_a_later_candidate():
    """Plan Sec. 6 step 5 bounds the total false-acceptance rate by alpha only if each
    candidate is accepted at most at its level. At candidate 6 (level 8.4e-4), with 10
    seeds per arm and case effects shared by both arms, the percentile bootstrap accepts
    a challenger that is better by exactly delta several times its level (normal-theory
    estimate 4.8x; see the review note). Welch on the same data holds the level."""
    rng = np.random.default_rng(26)
    cases, seeds, delta, sims = 8, 10, 0.05, 8000
    boot = welch = 0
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
        v = acceptance_test(*arms, delta, 0.05, 6, rng=rng)
        boot += v.accepted
        welch += acceptance_test(*arms, delta, 0.05, 6, min_bootstrap_seeds=11).accepted
    se = np.sqrt(v.level * (1 - v.level) / sims)
    assert welch / sims < v.level + 4 * se, ("welch", welch / sims, v.level)
    assert boot / sims < v.level + 4 * se, ("bootstrap", boot / sims, v.level)
