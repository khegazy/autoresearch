---
kind: issue
area: acceptance
status: open
opened: 2026-12-13
---

# The acceptance rule's bootstrap accepts more often than its level

**Status:** open, waiting for the owner (question Q-STAT-1). The rule is not used by any
lab yet.

## Summary

The plan's acceptance rule (Build Plan v0.1, Sec. 6, step 4) bounds Delta of Eq. (1) with
a percentile bootstrap that resamples cases and seeds, and accepts a challenger when the
upper bound is below `-delta`. A challenger that is better by exactly `delta` should then
be accepted at the rate the level states. In simulation it is accepted **1.3 to 1.8 times
as often**. Welch's test on per-seed scores, which the plan uses only for few seeds, holds
its level at every seed count measured.

## Measurement

`autoresearch/acceptance.py` at the commit that adds this note; `alpha = 0.05`, candidate
1, so the level is `0.05 * 6 / pi^2 = 0.0304`; `delta = 0.05`. Each arm's log score is
`1 + a_c + b_s + e_cs` with a case effect `a_c ~ N(0, 0.3^2)` shared by both arms, a seed
effect `b_s ~ N(0, 0.1^2)`, cell noise `e_cs ~ N(0, 0.05^2)`, and the challenger shifted by
`-delta`. The script is the `boundary_rate` helper in `tests/test_acceptance.py`.

| Seeds per arm | Cases | Simulations | Bootstrap rate | Welch rate | Level |
| --- | --- | --- | --- | --- | --- |
| 3 | 5 | 6000 | (Welch is used) | 0.0217 | 0.0304 |
| 10 | 8 | 4000 / 20000 | 0.0425 | 0.0283 | 0.0304 |
| 20 | 8 | 4000 / 20000 | 0.0395 | 0.0313 | 0.0304 |
| 10 | 30 | 4000 / 20000 | 0.0543 | 0.0281 | 0.0304 |

The binomial standard error at 4000 simulations is 0.0027, so the bootstrap's excess is 3
to 9 standard errors. `test_bootstrap_does_not_exceed_its_level_at_the_boundary` is a
strict expected failure that holds this measurement; it will fail (as an unexpected pass)
once the rule is fixed, as a reminder to remove the mark.

### Later candidates (adversarial review, same day)

The independent review (`research/2026-12-13_review_acceptance.md`) measured candidate 6,
whose level is 8.4e-4, with 10 seeds and 8 cases over 20,000 simulations: the bootstrap
accepted at 0.00325, **3.8 times its level**, while Welch accepted at 0.00085. Its
normal-theory estimate, not a measurement, is 14 times the level at candidate 20 and 72
times at candidate 100, which would put the false-acceptance rate summed over 200
candidates near 0.16 at a nominal alpha of 0.05. The excess therefore grows exactly where
alpha-spending needs each level to hold. `test_bootstrap_holds_its_level_at_a_later_candidate`
is a second strict expected failure that holds this.

## Likely cause (conjecture, not tested)

With 10 to 20 seeds, a percentile bootstrap treats the observed spread of the seeds as if
it were exact. Its variance is smaller than the unbiased estimate by the factor
`(k - 1) / k`, and its tails are those of the sample, not the heavier tails of Student's t
that a small sample calls for. In this simulation the case effects are shared by both arms
and cancel in Delta, so the seeds carry all the noise and the shortfall shows fully. The
plan's own Confidence section anticipated a problem of this kind at small levels, from a
review's simulation that was not re-run.

## Options

1. **Welch at every seed count** (recommended). It treats the evaluation cases as fixed,
   which matches what the comparison is about: the same cases, scored for both arms. It
   held its level in every row above (slightly conservative at 3 and 10 seeds, because
   with equal seed counts its estimated degrees of freedom fall below the pooled test's).
   It assumes per-seed mean log scores are roughly normal; averaging over cases helps.
   Generalization to new cases is tested separately, by the hidden full evaluation.
2. **A studentized bootstrap (bootstrap-t)**, which corrects the tails. More code, and its
   behaviour at the small levels of later candidates (level 7.6e-5 at candidate 20) is
   itself unproven.
3. **Keep the bootstrap and tighten its level** by an empirical factor. Simple, but the
   factor depends on the noise and the seed count.

Whichever is chosen, the graduation boundary test (plan, Sec. 14, item 3) measures it on
real trial scores.
