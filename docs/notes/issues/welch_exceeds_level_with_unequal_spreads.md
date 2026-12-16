---
kind: issue
area: acceptance
status: accepted by the owner (Q-STAT-2 (a), 14 Dec 2026); kept as the record of the known excess
opened: 2026-12-14
---

# Welch's test accepts too often at 4 seeds when the two arms' spreads differ

**Found by:** the adversarial review of
`research/2026-12-14_acceptance_rule_explained.md` (Section 2.6), 14 Dec 2026. Not covered
by the 13 Dec review, whose simulations had equal spreads in both arms (D-038).

**The defect.** Welch's test (Welch 1947, Biometrika 34, 28-35) approximates the
distribution of its statistic by a t-distribution with the Welch-Satterthwaite degrees of
freedom. With 4 seeds per arm, normal noise and one arm's variance r times the other's, the
acceptance rate at the boundary (a challenger better by exactly delta), divided by the
level, is:

| Variance ratio r | Candidate 1 | Candidate 3 | Candidate 5 | Candidate 10 |
| --- | --- | --- | --- | --- |
| 10 | 1.06 | 1.32 | 1.46 | 1.63 |
| 30 | 1.08 | 1.59 | 2.05 | 2.9 |
| 100 | 1.05 | 1.45 | 1.95 | 3.2 |

Summed over 10 candidates, the problem's chance of any false acceptance is 1.09 alpha
(r = 10) and 1.22 alpha (r = 30) instead of at most alpha. Measured by two methods that
agree: independent chi-squared sample variances (2 million draws), and direct
`scipy.stats.ttest_ind(equal_var=False)` simulation (2 million experiments). Ratios this
large are realistic: in the WP6 runs a multi-scale method's per-case log-error spread was
about 1.0 against the baseline's 0.30 to 0.63. With equal spreads Welch stays below its
level (0.84 times at candidate 1).

**Possible fixes, not yet tested** (the lead agent's suggestions, to be simulated before
any is chosen):

1. Use the conservative degrees of freedom min(k_new, k_best) - 1 instead of
   Welch-Satterthwaite's. As the ratio grows without bound, the statistic's exact
   distribution tends to a t-distribution with k - 1 degrees of freedom, so this choice
   is exact in that limit and, by the simulation below, conservative at the ratios
   tried.
2. More seeds when the measured spreads differ by more than a set factor (fits the
   two-stage design of the explainer's D7).
3. Accept the excess and document it: about 1.1 to 1.2 alpha in total.

**Fix 1 simulated (lead agent, 14 Dec 2026).** Same conditional method, 2 million draws per
row, 4 seeds per arm, alpha 0.05; boundary acceptance rate divided by the level at
candidates 1, 3, 5 and 10 (the Welch rows reproduce the review's table):

| Variance ratio r | Welch | Degrees of freedom k - 1 = 3 |
| --- | --- | --- |
| 1 | 0.84, 0.65, 0.58, 0.51 | 0.43, 0.08, 0.03, 0.01 |
| 10 | 1.06, 1.32, 1.46, 1.63 | 0.70, 0.25, 0.12, 0.04 |
| 30 | 1.08, 1.58, 2.04, 2.87 | 0.86, 0.50, 0.31, 0.13 |
| 1000 | 1.01, 1.09, 1.22, 1.65 | 0.99, 0.97, 0.95, 0.88 |

Fix 1 holds the level at every ratio, but it costs much power: with equal spreads a
challenger needs delta plus 2.76, 5.81, 8.18 and 12.99 seed-to-seed standard deviations
for 80% acceptance at candidates 1, 3, 5 and 10, against Welch's 2.38, 4.12, 5.23 and 7.18.
So it is not a free fix at 4 seeds. Script:
`$AUTORESEARCH_SCRATCH/research/2026-12-14_acceptance_explainer/fix1.py`.

**Who decides.** The owner, with C-14 (Q-PLAN-4). Fix 1 costs too much power at 4 seeds to
adopt without the owner; fixes 2 and 3 remain.

**Owner's decision, 14 Dec 2026 (Q-STAT-2, item 1, option (a)):** accept and document the
excess. The owner's reason: earlier leaders stay on the leaderboard and in its records, so a
student can return to a previous approach if it has a reason, and a false acceptance does not
shut out the methods it displaced. D7, the two-stage design, is to be built before NeurDE.

## Unequal seed counts (adversarial check, 15 Dec 2026)

The check of 15 Dec 2026 (`research/2026-12-15_adversarial_check.md`, Section 3 item 3,
gap A) simulated the same boundary case with unequal seed counts, 400 000 draws per row,
normal noise, candidate 1, alpha 0.05 (standard error of each ratio about 0.01). The excess
appears with equal spreads, so it is not covered by the owner's decision above:

| Seeds (challenger, best) | Variance ratio best / challenger | Rate / level |
| --- | --- | --- |
| 4, 4 | 1 | 0.84 |
| 3, 3 | 1 | 0.71 |
| 2, 2 | 1 | 0.49 |
| 2, 8 | 1 | 1.68 |
| 2, 8 | 0.03 | 1.71 |
| 2, 8 | 30 | 0.90 |
| 4, 4 (candidate 3) | 30 | 1.59 |

What the code does about it (both provisional, reversible, open owner questions):

- `acceptance_test` refuses unequal seed counts with a `ValueError` (Q-STAT-4). A failed
  hidden seed must be rerun before a verdict.
- Few seeds do not raise the error rate: rate / level is 0.49 at 2 seeds, 0.71 at 3 and
  0.84 at 4 with equal spreads, so no minimum seed count is enforced. The cost of few seeds
  is power, not a higher chance of false acceptance.
- Near-zero seed variation in both arms is refused below `SEED_SPREAD_RTOL` (Q-STAT-3).
