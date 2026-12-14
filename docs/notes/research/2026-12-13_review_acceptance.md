---
kind: research
area: acceptance
status: record
opened: 2026-12-13
---

# Adversarial review of the acceptance rule

Reviewed `autoresearch/acceptance.py` and `tests/test_acceptance.py` against Build Plan v0.1,
Sec. 6 ("Acceptance rule", steps 1-6 and Eq. (1)) and graduation item 3. New tests are in
`tests/test_acceptance_adversarial.py`. Tests named under a finding fail on the code of
2026-12-13 and are left failing on purpose (no xfail). The code was not changed.

## Findings, by severity

### 1. High: the bootstrap's excess false acceptance grows with the candidate number, so alpha-spending no longer bounds the total rate

- **What is wrong.** Step 5 bounds the problem-wide false-acceptance rate by alpha only if
  candidate i is accepted at most at its level `alpha * 6 / (pi^2 i^2)`. The known issue
  (`docs/notes/issues/bootstrap_acceptance_is_anti_conservative.md`) measured the
  percentile bootstrap at candidate 1 only (1.3-1.8x the level). The excess is not a
  constant factor: it grows as the level shrinks, because the percentile bound uses a
  normal-like tail with the seed variance shrunk by `(k-1)/k`, while the true pivot has
  Student-t tails, and the gap between the two tails widens far out.
- **Measurement** (10 seeds per arm, 8 cases, case effect N(0, 0.3^2) shared by both arms,
  seed effect N(0, 0.1^2), cell noise N(0, 0.05^2), challenger better by exactly
  delta = 0.05, alpha = 0.05; same model as the issue note):

  | Candidate | Level | Sims | Bootstrap rate | Ratio to level | Welch rate (same data) |
  | --- | --- | --- | --- | --- | --- |
  | 1 | 0.0304 | 4000 | 0.0405 | 1.3 | 0.0300 |
  | 6 | 8.44e-4 | 8000 (test) | 0.0029 (23 accepts) | 3.4 | below level + 4 SE (that assertion passes) |
  | 6 | 8.44e-4 | 20000 (script) | 0.00325 (65 accepts) | 3.8 | 0.00085 (17 accepts) |

- **Normal-theory estimate (my derivation, not from a paper).** If the bootstrap bound is
  roughly `Delta_hat + z_{1-L} sqrt((k-1)/k) * SE_hat` and `(Delta_hat - Delta)/SE_hat`
  follows Student's t with `2k-2` degrees of freedom (equal seed variance, case effects
  cancelling), the false-acceptance rate is `F_t(-z_{1-L} sqrt((k-1)/k); 2k-2)`. For
  k = 10 this gives 1.5x the level at candidate 1 (matches the 1.3-1.4x measured), 4.8x at
  candidate 6, 14x at candidate 20 and 72x at candidate 100. Summed over candidates 1-200
  it gives a problem-wide rate of about 0.16 for alpha = 0.05 (k = 10) and 0.085 (k = 20),
  instead of at most 0.05.
- **Failing test.** `test_bootstrap_holds_its_level_at_a_later_candidate` (slow, about
  3 min).
- **Reproduction.** Run that test; it reports `('bootstrap', 0.002875, 0.000844)`.
- **Suggested fix.** Same options as the issue note, with a stronger case for option 1
  (Welch at every seed count), which held its level in the same simulation. A
  studentized bootstrap would have to be shown to hold its level at levels near 1e-5,
  which needs a very large simulation. Graduation item 3 tests only one level (candidate
  1 at the boundary); it should also test a late candidate, or the rule should use a
  method whose tail is calibrated by construction.

### 2. Medium: zero seed variance is accepted, by both methods

- **What is wrong.** When every seed gives the same scores (most likely because the seed
  never reaches the trial), seed noise cannot be estimated. Both methods then return
  `upper_bound == statistic` and accept any challenger better by more than delta. Welch
  also emits scipy's "catastrophic cancellation" and "invalid value" RuntimeWarnings,
  which crash any caller running with warnings as errors (this repo's pytest config does).
  The caller asked that this case fail closed; the plan does not address it, so the
  requirement is the reviewer's proposal.
- **Failing tests.** `test_zero_seed_variance_fails_closed[3]` (Welch, fails with the
  RuntimeWarning), `test_zero_seed_variance_fails_closed[10]` (bootstrap, accepts).
- **Reproduction.**
  `acceptance_test(np.tile([[0.5],[1],[1.5]], 3), np.tile([[1.],[2],[3]], 3), 0.05, 0.05, 1)`
  returns `accepted=True, upper_bound=-0.693`.
- **Suggested fix.** In `_check_grid` or right after it, raise `ValueError` when an arm's
  per-seed means (Welch) or columns (bootstrap) are all identical, with a message pointing
  at seeding. Raising is better than silently rejecting, because a broken seed is a setup
  error the professor should see.

### 3. Medium: masked arrays are silently unmasked

- **What is wrong.** `np.asarray(scores, dtype=float)` drops a `numpy.ma` mask, so a
  missing score's hidden fill value is scored as if real. A caller that marks failed
  trials with a mask gets a verdict computed on placeholder numbers.
- **Failing test.** `test_masked_array_is_refused`.
- **Reproduction.** Mask one entry of a 3 x 10 grid whose data are 0.5; the statistic is
  `log(0.5)` exactly, i.e. the masked value was used.
- **Suggested fix.** In `_check_grid`: `if np.ma.isMaskedArray(scores): raise ValueError(...)`.

### 4. Low: memory grows as cases x 4096 x seeds per block

- **What is wrong.** `grid[:, seeds]` builds a `(cases, b, seeds)` array per arm, with
  `b` up to 4096. Measured peak: 427 MB for 1000 cases x 10 seeds, 853 MB for 2000 cases;
  10^4 cases x 20 seeds would need several GB per arm. The comment "blocks bound memory to
  4096 resamples" is true only per case and seed.
- **Failing test.** `test_bootstrap_memory_does_not_scale_with_cases_times_block`
  (threshold 150 MB at 1000 x 10).
- **Suggested fix.** Count how often each seed is drawn,
  `w = (np.eye(k)[seeds]).sum(axis=1) / k` with shape `(b, k)`, then
  `per_case = w @ grid.T` with shape `(b, cases)`. Same draws, same result up to rounding,
  memory `b x cases`. Also note the cost at late candidates: candidate 100 draws 6.6e6
  resamples (10 s for 30 x 10); candidate 1000 would draw 6.6e8 (a 5 GB `draws` array and
  hours). The plan's `budget.problem.full_evals` should cap the candidate number, and the
  module could refuse levels whose resample count exceeds a stated limit.

### 5. Low: narrow integer candidates overflow silently

- **What is wrong.** `candidate**2` is computed in the candidate's dtype. `np.int32(70000)`
  squares to 605,032,704 after wraparound, so the level is 8.1x too lenient, with no error.
  `np.int32(65536)` gives a division by zero. Realistic candidate numbers are far below
  this, so the practical risk is small.
- **Failing test.** `test_level_is_exact_for_a_narrow_integer_candidate`.
- **Suggested fix.** `candidate = int(candidate)` after validation, then use it.

### 6. Low: some invalid candidates are not refused with the documented ValueError

- **What is wrong.** `True` passes as candidate 1 (a flag passed in the wrong position
  would be accepted silently). `np.inf` raises `OverflowError` from `int()`; `np.nan`
  raises numpy's `ValueError` without the module's message.
- **Failing tests.** `test_invalid_candidate_is_refused_with_value_error[True|inf|nan]`.
- **Suggested fix.** Check `isinstance(candidate, bool)` and `np.isfinite(candidate)`
  before `int(candidate)`, i.e. accept only `numbers.Integral` (excluding bool) or
  integral finite floats.

## Checked and cleared

- **Eq. (1) with unequal seed counts.** `new_log.mean() - best_log.mean()` equals the
  mean over cases of per-arm seed means, because each grid is rectangular
  (`test_statistic_is_eq1_with_unequal_seed_counts`).
- **Alpha-spending level** `alpha * 6 / (pi^2 i^2)`, the resample count `ceil(20/level)`
  (checked at candidate 20), the bound direction (accept iff upper < -delta, strict), and
  `delta = 0` (identical arms give upper = 0, not accepted).
- **Bootstrap index handling.** A plain-loop reference that draws the same random numbers
  reproduces the module's bound to 1e-12 with 4 cases, 9 vs 12 seeds and two blocks: case
  indices are shared by both arms, seed columns are drawn independently per arm and
  shared across cases (`test_bootstrap_index_handling_matches_plain_loop`).
- **Quantile choice.** `np.quantile(..., 1 - level, method="higher")` with `ceil(20/level)`
  draws leaves about 20 draws above the bound; no off-by-one that matters.
- **Welch variant.** Per-seed log scores averaged over cases, unequal-variance t, one-sided;
  the existing test checks the bound against the textbook formula. New property tests
  check arm swap, case and seed permutation invariance, growth of the bound with the
  candidate number and independence from delta (`test_welch_invariances`).
- **Shift equivariance** of statistic and bound for both methods
  (`test_shifting_the_challenger_shifts_statistic_and_bound`, hypothesis, 1-5 cases,
  2-11 seeds per arm).
- **Input forms.** Integer arrays, nested lists, Fortran order, strided views, `np.int64`,
  `np.uint8` and integral floats as candidate give the same verdict
  (`test_input_layout_and_types_do_not_change_the_verdict`). Layout changes the last bits
  of the floats through numpy's summation order; not a defect.
- **Determinism.** An int seed and a Generator built from it agree; repeated calls agree.
- **One case, two seeds, huge and tiny magnitudes** (1e300, 1e-300): no crash, log scale
  handles them.
- **Method switch** at `min(seeds) < min_bootstrap_seeds` matches step 6.

## Not bugs, but worth a decision

- `min_bootstrap_seeds` is not validated; 0 or 2 runs the bootstrap on 2 seeds.
- The default `rng=0` makes every call use the same random stream. Verdicts are
  reproducible, as intended; the Monte Carlo errors of successive candidates are then
  correlated, which is harmless at 20/level resamples.
- The switch at 8 seeds changes what is inferred: Welch treats cases as fixed, the
  bootstrap resamples them. Two arms near the boundary can flip verdict when a seed is
  added. This follows the plan as written.

## Confidence

- **Sure:** findings 2-6 are reproduced by deterministic tests and the cause is read
  directly in the code. The index handling of the bootstrap is right (exact match with an
  independent loop).
- **Fairly sure:** finding 1. The candidate-6 rate (23 accepts in 8000, expected about 7 at
  the level) is about 5 standard errors above the level. The growth with candidate number
  is consistent with my normal-theory estimate (4.8x predicted, 3.4-3.8x measured at
  candidate 6). That estimate is my own derivation and assumes normal seed noise and
  cancelling case effects; with heavier-tailed real seed noise the excess could be larger.
  The 14x and 72x figures at candidates 20 and 100 are extrapolations from it, not
  measurements: a candidate-20 simulation was started and stopped as too slow (about 1 h).
- **Unsure:** whether the owner wants zero seed variance refused (finding 2) or accepted as
  a genuinely deterministic method; I proposed refusing. The 150 MB memory threshold in
  finding 4 is my choice, not a plan requirement.
