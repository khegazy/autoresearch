---
kind: research
area: acceptance
status: done
opened: 2026-12-14
---

# The acceptance rule explained: Welch's test, the shrinking levels, the graduation boundary test, and the choices that need you

Written 14 Dec 2026 by a research agent for the owner, in answer to "I do not understand
this Welch's test sufficiently" and to "I don't understand [C-34], explain more carefully
and clearly". It treats 4 seeds per arm as the main case, because seeds per arm will be a
per-lab setting, the build uses 4, and one NeurDE seed needs 2 full nodes. Every number
below comes from a computation I ran (Section 8 says how) or from a cited source. Anything
that is my own idea or reasoning, rather than from a source, is marked *(mine)*.

## Summary

- **What the rule does.** When a challenger is nominated, the lab trains it and the current
  best with k seeds each, scores both on the same evaluation cases, and computes the average
  log-ratio of their errors, $\hat\Delta$. It accepts the challenger only if it is confident,
  at a small error probability called the *level*, that the true log-ratio is below $-\delta$
  (better by more than the smallest improvement that counts). "Confident" is decided by
  Welch's t-test, which is the ordinary two-sample t-test with one change: it does not
  assume the two methods have the same seed-to-seed spread.
- **Why the bar is high at 4 seeds.** Two things multiply. (1) The level shrinks with each
  candidate on a problem, as $0.0304/i^2$ at $\alpha = 0.05$, so that all false acceptances
  together stay below $\alpha$. (2) With 4 seeds per arm, the noise itself must be estimated
  from only 8 numbers, and a t-distribution with 3 to 6 degrees of freedom has very heavy
  tails at levels of $10^{-3}$ to $10^{-4}$. To be accepted 80% of the time, a challenger
  must beat the best by $\delta$ plus 2.4, 4.1, 5.2 or 7.2 seed-to-seed standard deviations
  at candidates 1, 3, 5 or 10. If the noise were known exactly, it would be 1.9 to 3.0.
  On the test problem's measured noise, that is an error ratio of 0.53 at candidate 1 and
  0.16 at candidate 10.
- **C-34 in one paragraph.** Graduation item 3 checks that the rule really accepts a
  borderline challenger no more often than its level. Run with 400 comparisons it is too
  small to see the size of error it was meant to catch, its "within about one point" band
  is two-sided although only a too-high rate is a problem (Welch at 4 seeds accepts only
  0.84 times its level when both spreads are equal), and "a copy shifted by delta" is degenerate if it means
  the same runs (the rule then rejects every time). The earlier numbers in C-34 are right;
  at 4 seeds the fresh-run cost falls from 75 to 30 node-hours. I recommend reusing a pool
  of baseline seeds (Section 4.6).
- **A limit of Welch's test found in review.** It is an approximation. With 4 seeds, when one
  arm's seed-to-seed variance is 10 to 30 times the other's, it accepts 1.3 to 2.9 times its
  level at candidates 3 to 10, so the problem's total chance of a false acceptance is about
  1.1 to 1.2 times $\alpha$ instead of at most $\alpha$ (Section 2.6). With equal spreads it
  stays below its level.
- **Decisions for you (Section 5):** how $\alpha$ is spread over candidates (C-14); seeds per
  arm; whether cases may count as replicates; paired seeds; the values of $\alpha$ and
  $\delta$; the boundary test (C-34); and whether to add seeds only when the answer is
  unclear. Each has options and a recommendation.
- **Alternatives to Welch (Section 6).** A permutation test cannot work at these levels with
  4 seeds: its smallest possible p-value is 1/70. Paired seeds help only if the challenger's
  and the best's errors are strongly correlated seed by seed (correlation above about 0.3
  at candidate 1 and above about 0.75 at candidate 10). My two recommendations, both
  selectable beside Welch, are: **a two-stage design** (4 seeds, then 4 more only when the
  answer is unclear), which in simulation gives close to the power of 8 seeds for 4.8 to 7.9
  seeds per arm on average; and, **only for problems whose cases are trained
  separately with independent seeds**, a test that counts each case as a replicate, which
  brings the bar at candidate 5 from 5.2 down to 2.9 standard deviations (with 8 cases).

## 1. The question the rule answers, with a worked example

A *trial* trains one model with one random seed and scores it on every evaluation case.
Scores are errors: positive, lower is better. For candidate number $i$ on a problem, the lab
runs the challenger ("new") and the current best ("best") with $k$ seeds each, in the same
batch, on the same $C$ cases (plan, Sec. 6, steps 1-2, `resources/build_plan.md` L252-253).
The question is:

> Is the challenger's error lower than the best's by more than a factor $e^{-\delta}$, on
> these cases, beyond what seed-to-seed noise could produce?

**Illustrative example (made-up numbers, not measurements).** $C = 3$ cases, $k = 4$ seeds
per arm, $\delta = 0.05$ (about 5%), $\alpha = 0.05$. Relative errors:

| Case | Best, seeds 1-4 | New, seeds 1-4 |
| --- | --- | --- |
| 1 | 0.020, 0.026, 0.017, 0.023 | 0.014, 0.017, 0.012, 0.016 |
| 2 | 0.110, 0.140, 0.095, 0.125 | 0.083, 0.098, 0.071, 0.090 |
| 3 | 0.0050, 0.0062, 0.0041, 0.0058 | 0.0036, 0.0043, 0.0031, 0.0040 |

The cases differ by a factor of 30 in error; that is why the rule works on log errors and
compares the two arms on the same cases. The example is carried through Section 2 and the
result is checked against `autoresearch/acceptance.py`.

## 2. Welch's test from the ground up

### 2.1 One number per seed

For each seed $s$ of an arm, average its log errors over the cases:

$$x_s = \frac{1}{C}\sum_{c=1}^{C} \log S_{c,s}. \tag{1}$$

In the example, the best's four per-seed values are $-3.806, -3.566, -3.975, -3.667$ and the
new's are $-4.128, -3.949, -4.281, -4.022$. The mean log-ratio of the plan (Eq. (1) of
`build_plan.md`, L260) is the difference of the arm means,

$$\hat\Delta = \bar x^{\mathrm{new}} - \bar x^{\mathrm{best}}, \qquad \bar x = \frac{1}{k}\sum_{s=1}^{k} x_s, \tag{2}$$

because averaging over cases and over seeds commute. Example: $\hat\Delta = -4.0950 - (-3.7536)
= -0.341$, so the challenger's error is about $e^{-0.341} = 0.71$ times the best's.

Why this throws nothing useful away *(mine, standard reasoning)*: a case that is hard for
everyone (case 2) adds the same amount to both arms and cancels in Eq. (2). What remains
random is which seeds each arm happened to draw. So the seeds are the replicates, and the
cases are fixed: the test asks "better on these cases", and the hidden full evaluation asks
whether that carries over to new cases (D-038).

### 2.2 How uncertain $\hat\Delta$ is

Let $s^2_{\mathrm{new}}$ and $s^2_{\mathrm{best}}$ be the sample variances of the per-seed
values (divisor $k-1$). The estimated standard error of $\hat\Delta$ is

$$\mathrm{SE} = \sqrt{\frac{s^2_{\mathrm{new}}}{k_{\mathrm{new}}} + \frac{s^2_{\mathrm{best}}}{k_{\mathrm{best}}}}. \tag{3}$$

Example: $s_{\mathrm{new}} = 0.145$, $s_{\mathrm{best}} = 0.177$, so
$\mathrm{SE} = \sqrt{0.145^2/4 + 0.177^2/4} = 0.114$.

### 2.3 Why a t-distribution and not a normal one

If the true spreads were known, $(\hat\Delta - \Delta)/\mathrm{SE}$ would be a standard
normal variable for normally distributed per-seed values. Because SE is itself estimated
from the same few seeds, it is sometimes much too small by chance, and the ratio then has
heavier tails than a normal: Student's t-distribution (Student 1908, Biometrika 6(1), 1-25).
How heavy depends on how many numbers the spread was estimated from, counted as *degrees of
freedom* $\nu$. The fewer, the heavier. Table 1 shows the multiplier needed for a one-sided
bound at the levels used here; it is the heart of the problem at 4 seeds.

**Table 1.** One-sided quantile $t_{1-\ell,\nu}$ (SciPy `stats.t.ppf`) at the level $\ell_i$
of candidate $i$, $\alpha = 0.05$ (Eq. (7) below).

| Candidate (level) | Normal | $\nu = 2$ | $\nu = 3$ | $\nu = 6$ | $\nu = 10$ | $\nu = 18$ |
| --- | --- | --- | --- | --- | --- | --- |
| 1 (0.0304) | 1.88 | 3.87 | 2.93 | 2.30 | 2.11 | 2.00 |
| 3 (0.00338) | 2.71 | 12.11 | 6.71 | 4.05 | 3.40 | 3.06 |
| 5 (0.00122) | 3.03 | 20.24 | 9.56 | 5.01 | 4.02 | 3.52 |
| 10 (0.000304) | 3.43 | 40.54 | 15.29 | 6.55 | 4.92 | 4.15 |

With 4 seeds per arm, $\nu$ lies between 3 and 6 (next section). At candidate 10 the
multiplier is then 6.6 to 15.3 instead of 3.4.

### 2.4 Welch's degrees of freedom (Welch-Satterthwaite)

The variance estimate $V = \mathrm{SE}^2 = a_1 s_1^2 + a_2 s_2^2$ (with $a_j = 1/k_j$) is a sum
of two independent pieces, each a scaled chi-squared variable with $f_j = k_j - 1$ degrees of
freedom when the per-seed values are normal. Satterthwaite (1946, Biometrics Bulletin 2(6),
110-114) approximated such a sum by a single scaled chi-squared variable with $\nu$ degrees of
freedom, choosing $\nu$ so that the mean and variance match. The derivation is short. A
variance estimate with $f$ degrees of freedom has $\mathrm{Var}(s^2) = 2\sigma^4/f$. So

$$\mathrm{E}[V] = \sum_j a_j\sigma_j^2, \qquad \mathrm{Var}[V] = \sum_j \frac{2a_j^2\sigma_j^4}{f_j}, \tag{4}$$

and a scaled chi-squared variable with mean $\mathrm{E}[V]$ and $\nu$ degrees of freedom has
variance $2\,\mathrm{E}[V]^2/\nu$. Setting the two variances equal and replacing each
$\sigma_j^2$ by its estimate gives Welch's degrees of freedom (Welch 1947, Biometrika 34(1-2),
28-35; the same formula is in the NIST/SEMATECH e-Handbook of Statistical Methods, Sec.
7.3.1):

$$\nu = \frac{\left(s_1^2/k_1 + s_2^2/k_2\right)^2}{\dfrac{(s_1^2/k_1)^2}{k_1-1} + \dfrac{(s_2^2/k_2)^2}{k_2-1}}. \tag{5}$$

Here $j = 1, 2$ labels the two arms (new and best), $k_j$ is its number of seeds and $s_j^2$
its sample variance from Section 2.2. $\nu$ always lies between $\min(k_1,k_2) - 1$ and
$k_1 + k_2 - 2$: with equal seeds per arm it is largest when the two spreads are equal, and it
falls toward $k - 1$ of the dominating arm when one arm's spread dominates.
Example: $\nu = 5.76$, between 3 and 6.

### 2.5 The bound and the decision

The one-sided upper confidence bound on $\Delta$ at level $\ell$ is

$$U = \hat\Delta + t_{1-\ell,\,\nu}\,\mathrm{SE}, \tag{6}$$

and the challenger is accepted if and only if $U < -\delta$. This is the same as the test
statistic $t = (\hat\Delta + \delta)/\mathrm{SE}$ falling below $-t_{1-\ell,\nu}$. The code
does exactly this through `scipy.stats.ttest_ind(..., equal_var=False, alternative="less")`
and its `confidence_interval(1 - level).high`.

**Example carried through.** $t = (-0.341 + 0.05)/0.114 = -2.55$.

| Candidate | Level $\ell_i$ | $t_{1-\ell,\,5.76}$ | $U$ | $U < -0.05$? |
| --- | --- | --- | --- | --- |
| 1 | 0.0304 | 2.325 | $-0.0755$ | accepted |
| 2 | 0.00760 | 3.412 | $+0.0489$ | rejected |
| 3 | 0.00338 | 4.123 | $+0.130$ | rejected |
| 5 | 0.00122 | 5.129 | $+0.245$ | rejected |
| 10 | 0.000304 | 6.753 | $+0.431$ | rejected |

`acceptance_test` returns the same bounds ($-0.0755$, $+0.0489$, $+0.1301$ for candidates 1
to 3). The same data, a 29% lower error measured on 4 seeds, are accepted as the first
candidate and rejected as the second.

### 2.6 Why "unequal variances"

The classic two-sample (Student) test pools both arms' spreads into one estimate, which is
exact only if both methods have the same seed-to-seed spread. A new method can easily be
more or less stable than the best (in the WP6 runs behind D-024, single-scale features
with scale 50 had a log-error spread of 0.005 over 10 seeds and scale 1 had 1.2;
`runs/wp6/final_summary.md` in the build's scratch folder). When spreads differ,
the pooled test's false-acceptance rate can be far from its level; Welch's (1938, Biometrika
29(3-4), 350-362; 1947) proposal largely avoids this by keeping the two variances separate in
Eq. (3) and paying for it with fewer degrees of freedom in Eq. (5). When the spreads are in
fact equal, Welch is slightly *conservative*: it accepts less often than its level. Computed
for normal noise with equal spreads, Welch's acceptance rate at the boundary is 0.84 times the
level at candidate 1 with 4 seeds (0.0255 against 0.0304), and 0.65 times at candidate 3.
This matters for C-34 (Section 4.4).

Welch's test is an approximation, not exact, and at 4 seeds and the small levels used here
it can *exceed* its level when the spreads differ. Computed the same way for normal noise,
with one arm's variance 10 times the other's (standard deviations differing by a factor of
3.2), the boundary acceptance rate is 1.06, 1.32, 1.46 and 1.63 times the level at
candidates 1, 3, 5 and 10; with a variance ratio of 30 it is 1.08, 1.59, 2.05 and 2.9 times.
Summed over the first 10 candidates, the chance of a false acceptance on the problem is then
1.09 $\alpha$ (ratio 10) and 1.22 $\alpha$ (ratio 30) instead of at most $\alpha$. At a ratio
of 1,000 the rate is back near the level at candidate 1 (1.01 times) but still above it at
later candidates (1.09, 1.22 and 1.65 times at candidates 3, 5 and 10; lead agent's
recomputation, 2 million draws, issue `welch_exceeds_level_with_unequal_spreads.md`). In the
limit of an infinite ratio, $\nu$ tends to 3 and the t-distribution with 3 degrees of
freedom becomes exact. Spreads this different are
realistic: in the WP6 runs the multi-scale method's per-case log-error spread was about 1.0
against the baseline's 0.30-0.63. The worst case is therefore a challenger, or a best, that
is several times noisier than the other.

### 2.7 What it assumes

1. **Independent seeds.** Each trial's per-seed value is independent of the others, in and
   across arms. Shared state between trials (a cache, a reused checkpoint, packed trials
   that disturb each other) breaks this; the plan's "Measure it yourself" table already asks
   for a packed-against-alone check.
2. **Roughly normal per-seed values.** Even for normal $x_s$, Welch's t-distribution is an
   approximation (Sections 2.4 and 2.6); for skewed or heavy-tailed $x_s$ it is worse.
   Averaging over cases helps (central-limit reasoning, *mine*). On the test problem the
   per-case log errors were not clearly normal (the Shapiro-Wilk test of normality gave
   p-values of 0.0003-0.05, D-024; a small p-value means the data are unlikely to be normal), but the
   per-seed case averages I computed from the same 20 runs give Shapiro p = 0.56 and skew
   0.02. Section 4.6 reports a direct check of Welch on those 20 values.
3. **Fixed cases.** The verdict is about these cases, not about the population of cases.
4. **The scores are what they claim.** A diverged or missing seed must count as a failure,
   not be dropped (acceptance-rule guide, "Dropping failed seeds"); the code refuses masked
   or non-finite grids.

### 2.8 What "level" means

The *null hypothesis* is "the challenger is not better by more than $\delta$": $\Delta \ge
-\delta$. A *false acceptance* is accepting when the null is true. Its probability is
largest at the *boundary*, $\Delta = -\delta$ exactly, and smaller for challengers that are
no better or worse. The *level* $\ell_i$ is the false-acceptance probability allowed at the
boundary. For example, with 4 seeds and the test problem's noise, a challenger with no real
improvement ($\Delta = 0$) is accepted at candidate 1 with probability 0.014, about half the
boundary rate of 0.026 (simulation, Section 8).

## 3. Why the level shrinks as $\alpha\cdot 6/(\pi^2 i^2)$, and what it costs

### 3.1 The rule

Candidate $i$ on a problem is tested at

$$\ell_i = \alpha\,\frac{6}{\pi^2 i^2} \tag{7}$$

(plan, Sec. 6, step 5, L256). Let $A_i$ be the event "candidate $i$ is falsely accepted".
The chance of at least one false acceptance on the problem is bounded by the sum of the
individual chances (Boole's inequality, the basis of the Bonferroni correction):

$$P\Big(\bigcup_i A_i\Big) \le \sum_{i=1}^{\infty} P(A_i) \le \sum_{i=1}^{\infty}\ell_i = \alpha\,\frac{6}{\pi^2}\sum_{i=1}^{\infty}\frac{1}{i^2} = \alpha, \tag{8}$$

using $\sum_i 1/i^2 = \pi^2/6$ (Euler, "De summis serierum reciprocarum", Commentarii
academiae scientiarum Petropolitanae 7, 123-134, 1740, presented 1735; Euler Archive E41).
Two properties make Eq. (8) attractive: it holds however many candidates come, and it holds
whatever the dependence between the tests (they share the current best). Its price is that
each later candidate must clear a higher bar. The spec caps a problem at 10 full evaluations
(`budget.problem.full_evals` = 10), so only the first 10 levels are ever used; they add up
to 0.942 $\alpha$.

### 3.2 What it costs at 4 seeds and fewer

I computed, for Welch's test as built, the improvement beyond $\delta$ that a challenger needs
to be accepted 80% of the time. It is in units of $\sigma$, the seed-to-seed standard
deviation of one arm's case-averaged log error (Eq. (1)), assumed equal in both arms and
normal. ("80% of the time" is the *power*.)

**Table 2.** Required true improvement beyond $\delta$, in units of $\sigma$, for 80%
acceptance. Left: the plan's levels (Eq. (7)); right: every candidate at $\alpha/10$
(option b of C-14). $\alpha = 0.05$.

| Seeds per arm | Cand. 1 | Cand. 3 | Cand. 5 | Cand. 10 | Every candidate at $\alpha/10$ |
| --- | --- | --- | --- | --- | --- |
| 2 | 8.8 | 61.6 | 157 | 569 | 43.1 |
| 3 | 3.27 | 7.29 | 10.7 | 18.2 | 6.31 |
| **4** | **2.38** | **4.12** | **5.23** | **7.18** | **3.76** |
| 6 | 1.75 | 2.62 | 3.07 | 3.74 | 2.46 |
| 8 | 1.46 | 2.09 | 2.38 | 2.79 | 1.98 |
| 10 | 1.28 | 1.79 | 2.02 | 2.33 | 1.70 |

The 2-seed row is rough: Welch's degrees of freedom can then fall to 1, and the Monte Carlo
average is dominated by rare draws.

**Table 3.** The same if $\sigma$ were known exactly (a z-test), which isolates the cost of
estimating the noise from the same seeds.

| Seeds per arm | Cand. 1 | Cand. 3 | Cand. 5 | Cand. 10 | $\alpha/10$ |
| --- | --- | --- | --- | --- | --- |
| 2 | 2.72 | 3.55 | 3.87 | 4.27 | 3.42 |
| 3 | 2.22 | 2.90 | 3.16 | 3.49 | 2.79 |
| 4 | 1.92 | 2.51 | 2.74 | 3.02 | 2.42 |
| 6 | 1.57 | 2.05 | 2.24 | 2.47 | 1.97 |
| 8 | 1.36 | 1.78 | 1.94 | 2.13 | 1.71 |
| 10 | 1.21 | 1.59 | 1.73 | 1.91 | 1.53 |

The z-test values follow from a one-line derivation: $\hat\Delta$ has standard deviation
$\sigma\sqrt{2/k}$; acceptance needs $\hat\Delta < -\delta - z_{1-\ell}\,\sigma\sqrt{2/k}$; for
80% power the true $\Delta$ must sit $z_{0.8}\,\sigma\sqrt{2/k}$ below that, so

$$d_{\mathrm{req}} = \left(z_{1-\ell} + z_{0.8}\right)\sqrt{2/k}. \tag{9}$$

### 3.3 Why few seeds hurt so much

Compare Tables 2 and 3 at 4 seeds: at candidate 1 the Welch bar is 1.2 times the known-noise
bar (2.38 against 1.92), at candidate 10 it is 2.4 times (7.18 against 3.02). Two effects:

1. **Heavy tails at tiny levels (Table 1).** The level falls by a factor of 100 from
   candidate 1 to 10. The normal quantile grows from 1.88 to 3.43, but the t quantile with
   3 degrees of freedom grows from 2.93 to 15.3. The t-distribution's tail falls off only as a
   power of $t$ (as $t^{-\nu}$), not exponentially, so a small $\nu$ makes far-out quantiles
   explode *(standard property; the exponent is my statement of it)*.
2. **Welch's $\nu$ is often near its floor.** With 4 seeds, chance alone often makes one
   arm's spread larger, and $\nu$ then drops toward 3 (Eq. (5)).

With 2 seeds per arm $\nu$ can fall to 1, where the quantile at candidate 10 is 1047: the
rule then accepts essentially nothing after candidate 1.

### 3.4 In real units

The test problem's baseline (20 seeds, 3 visible cases, D-024 runs; Section 8) has
$\sigma = 0.246$ for the case-averaged log error. With $k = 4$, $\delta = 0.05$, the
challenger's true error must be at most these fractions of the best's to be accepted 80% of
the time: 0.53 (candidate 1), 0.35 (3), 0.26 (5), 0.16 (10). On the test problem this is
harmless, because the planted improvement is about a factor of 1000 (13.4 against 0.013,
D-024). On NeurDE it depends on $\sigma$, which has not been measured.

### 3.5 Correction to the earlier C-14 table

The C-14 table in `open.md` and in the consistency status note is labelled "with Welch's
test", but it was computed with the pooled Student t-test with $2k-2$ degrees of freedom
(I reproduce it exactly that way: 2.90, 6.94, 9.89 for 3 seeds; 1.28, 1.99, 2.28 for 10).
Welch's degrees of freedom are smaller, so the true bars of the rule as built are higher:
for 3 seeds 3.27, 10.7 and 18.2 at candidates 1, 5 and 10 (not 2.9, 6.9, 9.9); for 10 seeds
1.28, 2.02, 2.33 (almost unchanged). Option (b)'s "4.8 deviations with 3 seeds" is 6.31 with
Welch; its "1.69 with 10 seeds" is 1.70.

## 4. C-34: the graduation boundary test, explained carefully

### 4.1 What the plan says

Graduation item 3 (`resources/build_plan.md` L1331):

> "**No false wins.** The rule is tested at its boundary: the baseline against a copy of
> itself whose scores are shifted by exactly delta. Across at least 400 such comparisons,
> the share accepted matches the stated rate to about one point. A plain
> baseline-against-baseline test cannot check the rate, because the rule demands a margin
> and would accept almost nothing there. The rule's power at the measured noise is reported
> as well. This is cheap here because trials are short."

The "Measure it yourself" table (L1373) lists the same test as the way to measure the rule's
false-acceptance rate, and the acceptance-rule guide (test 1, L85-87) says "Use about 400
comparisons, which pins a 5% rate to about one point".

### 4.2 What the test is for

Everything in Section 3 assumes that the rule accepts a borderline challenger at most at its
level. That is a property of the rule *and* of the real noise (not normal, maybe
heavy-tailed, maybe with dependence between packed trials). The boundary test is the one
direct check on real trials: build many comparisons in which the challenger is better by
exactly $\delta$, and count how often the rule accepts. If the count is clearly above the
level, the promise of Eq. (8) is broken. When this was written, the bootstrap was in use and
accepted 1.3 to 1.8 times its level (Q-STAT-1); with Welch the question is only whether real
noise breaks Welch's assumptions.

### 4.3 Why 400 comparisons are too few

Each comparison is accepted or not, so the number accepted out of $N$ is binomial. If the
true acceptance rate is $p$, the measured rate has standard error

$$\mathrm{SE}(\hat p) = \sqrt{\frac{p(1-p)}{N}}. \tag{10}$$

The rate the test can actually measure is candidate 1's, $p = \ell_1 = 0.0304$ (Section 4.5).
At $N = 400$, Eq. (10) gives 0.86 percentage points; the expected count is only 12 acceptances.
"Within about one point" is therefore a band of about $\pm 1.2$ standard errors, and
(exact binomial, SciPy):

- **A perfect rule fails it often.** If the rule accepts exactly 3.04%, the measured rate
  falls within one point 75% of the time, so it fails 25% of the time. (At 5%, the guide's
  example, it is 70%, a 30% failure rate.) For one point to be a two-standard-error band,
  $N = 4p(1-p)/0.01^2$ = 1,179 at 3.04% and 1,900 at 5%.
- **A bad rule passes it often.** Test "the rate is no higher than the level" with a
  one-sided exact binomial test at 2.5%: reject the rule if 20 or more of 400 are accepted.
  A rule that really accepts 1.4 times its level (as the bootstrap did) is caught 26% of the
  time; at 1.8 times, 69%; at 2 times, 84%. With 1,180 comparisons: 59%, 98%, 100%. With
  2,000: 83%. With 4,000: 98%.

All figures of the earlier C-34 text (70% and 75%; 1,900 and 1,180; 26%, 59%, 83%, 98%; 84%)
are correct; I recomputed each.

### 4.4 Why the pass band should be one-sided

Only a rate *above* the level breaks the promise. A rate below it costs power but is safe.
Welch at 4 seeds with normal noise accepts 0.84 times its level at candidate 1 (0.0255),
0.5 points below 3.04%. A two-sided band fails this correct rule more often than a
perfectly calibrated one: at $N = 400$, a true rate of 0.0255 lands within one point of
3.04% only 66% of the time (against 75%). So the criterion should read "not detectably above
the level", tested one-sided as in Section 4.3. *(mine)*

### 4.5 Two wording problems

1. **"A copy of itself whose scores are shifted".** If the copy is the *same runs* with
   every log score lowered by $\delta$, then $\hat\Delta = -\delta$ exactly, both arms have the
   same spread, and $U = -\delta + t\,\mathrm{SE} > -\delta$: the rule rejects every time, and
   the measured rate is 0 whatever the rule is (checked: 0 acceptances in 2,000 random
   grids with `acceptance_test`). The earlier text said the result "depends only on how ties
   are broken"; for Welch it is certain rejection (a correction). The copy
   must be an *independent re-run* of the baseline with fresh seeds, whose scores are then
   multiplied by $e^{-\delta}$ (a shift of $-\delta$ in log units). That builds a challenger
   whose true $\Delta$ is exactly $-\delta$ and whose noise is real.
2. **"The stated rate".** The level falls with the candidate number. A test can only measure
   the first candidate's (0.0304); at candidate 20 (level $7.6\times10^{-5}$), 400 comparisons
   expect 0.03 acceptances. Later levels must be checked by simulation from the measured
   noise.

### 4.6 Options and their costs at 4 seeds

Costs use the measured baseline trial time, 123 s on one A100, plus about 10% when packed 4 to
a node (D-024). One fresh comparison at 4 seeds per arm is 8 trials.

| Option | What | Cost (test problem) | What it can detect |
| --- | --- | --- | --- |
| (a) Pool and reuse | Run a pool of baseline seeds once; draw many comparisons from it, each with 8 distinct seeds (4 "best", 4 "challenger" with scores $\times e^{-\delta}$) | 200 seeds: 1.9 node-hours | See below; good for 1.4-fold errors at candidate 1 |
| (b) Fresh, large | 1,200 to 2,000 independent comparisons | 90 to 150 node-hours (225 to 375 at 10 seeds) | 1.4-fold: 59% to 83% |
| (c) Fresh, 400 | As in the plan, but one-sided exact test | 30 node-hours (75 at 10 seeds) | 1.4-fold: 26%; 2-fold: 84% |

What I measured about option (a) *(simulations, Section 8)*:

- **It is unbiased but its uncertainty is not binomial.** Drawing comparisons from a pool
  of 200 normal values, the average rate equals that of fresh draws (0.83 and 0.84 times
  the level at candidate 1). What varies is the pool: across 60 random 200-seed pools, the
  rate ranged from 0.78 to 0.88 times the level (10th to 90th percentile, including some
  Monte Carlo noise). For comparison, 400 fresh comparisons give roughly 0.64 to 1.36 times
  (10th to 90th percentile, normal approximation to Eq. (10)), for a rule whose true rate is
  exactly its level. So a 200-seed pool is far more informative than 400 fresh
  comparisons, but its uncertainty must be reported as pool-to-pool spread (estimated by
  resampling the pool itself), not as a binomial interval. This replaces the earlier text's
  "the binomial interval is somewhat too narrow" with a way to measure the right one.
- **A 20-seed pool is too small at later candidates.** With 20-seed normal pools the range
  was 0.70-0.97 at candidate 1 and 0.24-1.07 at candidate 3.
- **First real check.** Using the 20 baseline seeds already run (D-024, 3 visible cases),
  Welch with 4 seeds accepted at the boundary 1.00, 1.14 and 1.18 times the level at
  candidates 1, 2, 3 (400,000 draws each). That is at the upper edge of what 20-seed normal
  pools give (90th percentiles 0.97, 1.02, 1.07). It may be chance or a sign that the real
  noise is slightly less kind than normal; 20 seeds cannot tell. A 200-seed pool would.

For NeurDE, 200 seeds at 2 nodes each is out of reach. There, the 20 or more baseline seeds
the plan already requires ("Measure it yourself", L1372) can serve as the pool, with the
wide spread above stated, plus a simulation at the measured $\sigma$ for later candidates.

## 5. Decisions that need you

### D1. How the false-acceptance budget is spread over candidates (C-14)

- **The problem.** $\alpha$ is a total. Spending it as $1/i^2$ favours the first candidates
  and makes later ones very hard at 4 seeds (Table 2: 2.4 rising to 7.2 standard deviations).
- **When it bites.** On a problem where the first few candidates fail and the real
  improvement comes as candidate 6: it needs 5.5+ deviations instead of 2.4.
- **Options.**
  - (a) Keep $\alpha\cdot 6/(\pi^2 i^2)$. Works for any number of candidates; wastes 6% of
    $\alpha$ under the cap of 10.
  - (b) $\alpha/K$ for each of at most $K$ candidates, with $K$ = `budget.problem.full_evals`
    (10). Valid by Eq. (8) with a finite sum. At 4 seeds: 3.76 deviations at every
    candidate; harder than (a) for candidates 1 and 2, easier from candidate 3 on. Raising
    the cap later means the levels already spent cannot be changed; the remaining budget
    can be split over the new candidates (*mine*).
  - (c) Online false-discovery-rate control. It bounds the *expected share* of accepted
    candidates that are false, not the chance of any false acceptance. Its rules
    ("alpha-investing", Foster and Stine 2008, J. R. Stat. Soc. B 70(2), 429-444; its
    generalization by Aharoni and Rosset 2014, J. R. Stat. Soc. B 76(4), 771-794; Javanmard
    and Montanari 2018, Ann. Statist. 46(2), 526-554, arXiv:1603.09000)
    raise the next levels after each acceptance. Javanmard and Montanari prove false-
    discovery-rate control when the p-values of true nulls are independent of the others
    (abstract); here each candidate gets fresh seeds, which I think satisfies that (*mine,
    not checked against the paper's conditions in detail*). Its gain comes after
    acceptances; when acceptances are rare it behaves much like (a) (*mine*). The promise is
    weaker: with many accepted candidates, some false ones are expected.
  - (d) Raise $\alpha$ (D5).
- **Recommendation (my judgement).** (b) $\alpha/K$ with $K$ the cap. The cap already exists,
  and (b) removes the steep climb that makes candidates 5 to 10 nearly hopeless at 4 seeds.
  Keep (a) for labs with no cap. (c) only if you accept that a fraction of accepted results
  may be false, for example on exploratory problems where the hidden full evaluation is the
  real gate.

### D2. Seeds per arm

- **The problem.** Power grows fast from 2 to 6 seeds and slowly after (Table 2). 2 seeds is
  unusable (8.8 deviations at candidate 1, 62 at candidate 3).
- **When it bites.** NeurDE: one seed is 2 full nodes for one trial time $T$, so one
  candidate costs $2 \times k \times 2T = 16T$ node-hours at $k = 4$, $24T$ at $k = 6$.
- **Options.** 3, 4, 6 or 8; or the two-stage design of D7 (4, then up to 8).
- **Recommendation (my judgement).** Never fewer than 4. 4 for the build. For NeurDE, D7
  (two-stage) rather than a fixed 6 or 8, after measuring $\sigma$ on 20 baseline seeds.

### D3. Whether cases can add statistical power

- **The problem.** Welch uses one number per seed, so 4 seeds give at most 6 degrees of
  freedom however many cases there are. Cases could add degrees of freedom only if the
  seed-to-seed noise on different cases is independent, that is, if a seed has no "global"
  effect shared by all its cases.
- **When it helps.** Write a per-arm log error as case effect + seed effect $b_s$ (variance
  $\sigma_b^2$) + seed-by-case noise (variance $\sigma_e^2$). If $\sigma_b = 0$, every
  (case, seed) cell is a replicate, and the test can use $2C(k-1)$ degrees of freedom: 48
  for $C = 8$, $k = 4$. The bar at 80% power drops from 2.38 to 1.96 deviations at
  candidate 1 and from 5.23 to 2.88 at candidate 5, close to the known-noise values.
- **When it is wrong.** If $\sigma_b > 0$, the cell test underestimates the noise. In
  simulation ($k = 4$, $C = 8$), with 10% of the per-seed variance from a seed effect it
  accepted 1.2 times its level at candidate 1 and 1.6 times at candidate 5; with 30%, 1.7
  and 3.6 times.
- **What the data say.** On the test problem's 20 seeds × 3 cases, the seed effect is
  estimated as zero (F-test p = 0.67; correlations between cases across seeds 0.03, 0.09,
  -0.26), but the one-sided 95% upper bound on its share is 0.40. The data alone cannot
  justify the cell test. In those runs each case was a separate training, so a zero seed
  effect is also plausible by construction. For NeurDE, one model is evaluated on every
  trajectory, so a seed effect is likely (*conjecture*).
- **Options.** (a) Welch only (now). (b) Add the cell test as a selectable criterion,
  allowed only when each case is trained separately with an independent seed per case, so
  $\sigma_b = 0$ holds by design rather than by a preliminary test. (A preliminary test of
  $\sigma_b = 0$ followed by pooling distorts the level; this is a classic warning about
  "testing then pooling" that I state from memory, not verified.) (c) A full mixed model
  (seed and seed-by-case random effects) fitted by restricted maximum likelihood with small-
  sample degrees of freedom (Kenward and Roger 1997, Biometrics 53(3), 983-997): it uses
  the right error term automatically, but when $\sigma_b > 0$ its degrees of freedom fall
  back toward Welch's, so it gains little exactly when the gain is needed (*mine*).
- **Recommendation (my judgement).** (b), for the test problem and any problem trained per
  case. Not for NeurDE.

### D4. Paired seeds

- **The problem.** If the challenger and the best are run with the *same* seeds (same data
  order, same initial weights where shapes match), their errors may be correlated seed by
  seed, and the difference per seed is less noisy.
- **Is it valid?** Yes. A paired t-test on the per-seed differences $x^{\mathrm{new}}_s -
  x^{\mathrm{best}}_s$ needs only that the pairs be independent of each other; correlation
  within a pair is what it exploits, and its level does not depend on it (standard result;
  *mine to apply here*). It needs equal seeds per arm.
- **What it costs.** The differences have $k-1 = 3$ degrees of freedom at 4 seeds, fewer
  than Welch's 3 to 6. With correlation $\rho$, the paired test's required effect is its
  $\rho = 0$ value times $\sqrt{1-\rho}$ (the per-seed difference has variance
  $2\sigma^2(1-\rho)$), so it beats Welch at 4 seeds (Table 4) only if $\rho$ exceeds
  $1 - (\text{Welch}/\text{paired at }\rho=0)^2$: 0.28 at candidate 1, 0.53 at candidate 3,
  0.62 at candidate 5 and 0.72 at candidate 10.

**Table 4.** Paired t-test, 4 seeds, required improvement beyond $\delta$ (units of
$\sigma$) for 80% acceptance, against Welch's (last column).

| Candidate | $\rho=0$ | 0.3 | 0.5 | 0.7 | 0.9 | Welch |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 2.80 | 2.35 | 1.98 | 1.54 | 0.89 | 2.38 |
| 3 | 6.01 | 5.03 | 4.25 | 3.29 | 1.90 | 4.12 |
| 5 | 8.48 | 7.10 | 6.00 | 4.65 | 2.68 | 5.23 |
| 10 | 13.5 | 11.3 | 9.54 | 7.39 | 4.27 | 7.18 |

- **Recommendation (my judgement).** Do not switch now. A challenger that changes the
  architecture draws a different random stream for its weights, so I expect small $\rho$
  (*conjecture*). Measure $\rho$ once in the test lab (a refinement with the same
  architecture is the best case), and add the paired test as a criterion only if
  $\rho$ above about 0.75 is seen (the break-even at candidate 10 is 0.72).

### D5. The values of $\alpha$ and $\delta$

- **$\alpha$.** At 4 seeds, raising $\alpha$ from 0.05 to 0.10 or 0.20 lowers the bar at
  candidate 1 from 2.38 to 1.95 or 1.54 deviations, and at candidate 10 from 7.18 to 6.13 or
  5.23. The gain is modest because the tails, not $\alpha$, dominate. A larger $\alpha$ fits
  problems where a false acceptance is cheap to undo (the next candidate is compared against
  it anyway, and the hidden full evaluation is a second gate) *(mine)*.
- **$\delta$.** A scientific choice, the smallest gain that matters to you, not a statistical
  one. It is also the rounding step of scores shown to agents (spec, `acceptance.delta`).
  The bar in Table 2 is *beyond* $\delta$, so a larger $\delta$ raises the bar one-for-one.
- **Recommendation.** Keep $\alpha = 0.05$ for the test lab; set $\delta$ per project from the
  science, and $\alpha$ by how costly a false acceptance is there.

### D6. The graduation boundary test (C-34)

- **Options:** Section 4.6 (a), (b), (c).
- **Recommendation (my judgement).** (a) with 200 seeds on the test problem (1.9
  node-hours), a one-sided criterion, the pool-to-pool spread reported, the copy built from
  independent re-runs scaled by $e^{-\delta}$, and later candidates checked by simulation at
  the measured noise. Whatever you choose for D7 or D3 must pass the same test.

### D7. Adding seeds only when the answer is unclear

- **The problem.** Most candidates are not better. Running all of them at a fixed, large $k$
  wastes most of the compute; running them at a small $k$ misses real gains.
- **A two-stage design (my construction from standard parts).** Stage 1: 4 seeds per arm.
  Accept if Welch's bound at level $\ell_1$ is below $-\delta$. Stop and reject ("futility")
  if $\hat\Delta > -\delta$. Otherwise run 4 more seeds per arm and test all 8 at level
  $\ell_2$, with $\ell_1 + \ell_2 = \ell_i$. The design accepts only if look 1 accepts or
  look 2 accepts, so by the same union bound as Eq. (8) its false-acceptance rate is at most
  $P(\text{look 1 accepts}) + P(\text{look 2 accepts}) \le \ell_1 + \ell_2 = \ell_i$, whatever
  the dependence between the looks. Here "look 2 accepts" means the 8-seed test as if it
  were always run; the futility stop only removes acceptances, so it can only lower the rate.
  This holds to the extent that each Welch look holds its own level (Section 2.6).
- **Simulated (normal noise, $\sigma = 0.246$, $\delta = 0.05$, $\ell_1 = \ell_i/4$,
  $\ell_2 = 3\ell_i/4$; 400,000 runs each).**

| Candidate 1, true $\Delta$ | Fixed 4: accepted | Fixed 8: accepted | Two-stage: accepted | Two-stage: mean seeds per arm |
| --- | --- | --- | --- | --- |
| +0.10 (worse) | 0.0035 | 0.0012 | 0.0013 | 4.8 |
| 0 (no change) | 0.014 | 0.011 | 0.010 | 5.5 |
| $-0.05$ (boundary) | 0.026 | 0.029 | 0.025 | 6.0 |
| $-0.30$ | 0.23 | 0.50 | 0.46 | 7.4 |
| $-0.50$ | 0.58 | 0.94 | 0.92 | 6.9 |
| $-0.80$ | 0.94 | 1.00 | 1.00 | 5.2 |

  At candidate 5, for $\Delta = -0.80$: fixed 4 accepts 0.28, fixed 8 0.97, two-stage 0.96
  with 7.6 seeds on average (at candidate 5 the mean ranges from 4.8 seeds for a worse
  challenger to 7.9 for $\Delta = -0.50$). Splitting the level evenly
  ($\ell_1 = \ell_2 = \ell_i/2$) gave lower power and fewer seeds (candidate 1: 0.40 against
  0.46 at $\Delta = -0.30$, 0.88 against 0.92 at $\Delta = -0.50$). All boundary rates stayed
  at or below the level (equal spreads only; unequal spreads were not simulated).
- **Reading.** Against a fixed 8, the two-stage design keeps nearly all the power and
  saves about 30% of seeds on candidates that are no better (5.5 instead of 8). Against a
  fixed 4, it costs 40% more on those candidates and doubles the chance of accepting a
  gain of 0.30. The futility rule can be made stricter to save more on bad candidates, at
  some power cost (not simulated).
- **Recommendation (my judgement).** Add this as a selectable criterion (`welch_two_stage`
  with $k_1$, $k_2$ and the level split as settings) and use it for NeurDE. It needs the
  scheduler to launch a second batch for the same candidate, which is new machinery.

## 6. Alternatives to Welch, assessed

| Method | What it promises | What it assumes | Cost at 4 seeds | As a selectable criterion? |
| --- | --- | --- | --- | --- |
| Welch (built) | Level held approximately; at 4 seeds it exceeds small levels by up to about 2-3 times when the spreads differ several-fold (Section 2.6) | Independent, roughly normal per-seed values | Baseline | Yes (default) |
| Paired t (D4) | Exact level; gains with correlation | Same seeds both arms; pairs independent | Worse than Welch unless $\rho >$ 0.3-0.7 | Yes, if $\rho$ is measured high |
| Permutation | Exact level without normality | Exchangeable seeds under the null | Cannot accept beyond candidate 1 | No (at 4-6 seeds) |
| Cases as replicates (D3) | Much more power | No seed effect ($\sigma_b = 0$) | Same compute | Yes, for per-case training only |
| Mixed model (D3 c) | Uses both kinds of variation | Normal random effects | Same compute; little gain when $\sigma_b > 0$ | Possible, low priority |
| Bayesian | A probability that the challenger is better | A prior | Same compute | Not recommended now |
| Two-stage (D7) | Level held as far as Welch holds it; power near 8 seeds | As Welch | 4.8-7.9 seeds per arm on average | Yes (recommended) |
| Always-valid sequential | Level held at any stopping time | As stated by each method | Pays for flexibility in power | Not at these seed counts |

**Permutation test.** Under the null "no difference after shifting the challenger by
$\delta$", every split of the 8 per-seed values into two groups of 4 is equally likely, so the
p-value is the share of the $\binom{8}{4} = 70$ splits that look at least as good for the
challenger as the observed one (Ernst 2004, Statistical Science 19(4), 676-685). The smallest
possible one-sided p-value is $1/70 = 0.0143$. Candidate 1's level is 0.0304, so only the two
most extreme splits can ever be accepted; candidate 2's level, 0.0076, is below $1/70$, so
**from candidate 2 on the test can never accept, whatever the data.** A paired (sign-flip)
version has $2^4 = 16$ arrangements and a smallest p-value of 0.0625, above every level. The
smallest two-sample p-value is $1.1\times10^{-3}$ at 6 seeds (usable to candidate 5),
$7.8\times10^{-5}$ at 8 (to candidate 19). So it is exact but useless at 4 seeds.

**Bayesian alternatives.** A Bayesian analysis (for example Kruschke 2013, J. Exp. Psychol.
Gen. 142(2), 573-603) reports the posterior probability that $\Delta < -\delta$. With flat
priors on the means and spreads, its answer is close to Welch's, because Welch's test is an
approximation to the same unequal-variance problem (the Behrens-Fisher problem); it gains
power only through informative priors, most usefully a prior on $\sigma$ from earlier runs
(*mine*). That is the same bet as "estimate the noise from the baseline's 20 pilot seeds and
reuse it", which assumes the challenger is no noisier than the baseline. A new method can
easily be noisier (Section 2.6), and a Bayesian rule gives no frequentist guarantee on false
acceptances, which is what Eq. (8) needs. Not recommended now.

**Sequential designs.** Wald's sequential probability ratio test (1945, Ann. Math. Statist.
16(2), 117-186) and Stein's two-stage test (1945, Ann. Math. Statist. 16(3), 243-258,
"whose power is independent of the variance", which picks the second-stage size from the
first stage's spread) are the classic sources. Group-sequential designs fix a few looks in
advance with boundaries chosen to hold the level (Pocock 1977, Biometrika 64(2), 191-199;
O'Brien and Fleming 1979, Biometrics 35(3), 549-556; Lan and DeMets 1983, Biometrika 70(3),
659-663, who spend the level over looks with a "spending function"). The two-stage design of
D7 is the simplest member of this family, with a Bonferroni split instead of the sharper
boundaries those papers derive (a sharper split could give a little more power; not
computed). *Always-valid* tests and confidence sequences (Johari et al. 2022, Operations
Research 70(3), 1806-1821, arXiv:1512.04922; Howard et al. 2021, Ann. Statist. 49(2),
1055-1080, arXiv:1810.08240) allow stopping after any seed at all, but pay for that
freedom with wider bounds; with at most 8 to 12 seeds per arm, a planned two-stage design
should be better (*my judgement, not computed*).

**My recommendations.** (1) Keep Welch as the default. (2) Add the two-stage design (D7) as a
selectable criterion; it is the only option that cuts cost per decision without weakening
the guarantee, and it matters most when a seed costs 2 nodes. (3) Add the cases-as-replicates
test (D3 b) as a selectable criterion for problems trained per case. Each must pass the
boundary test (D6) before a lab uses it.

## 7. Corrections to earlier notes

- The C-14 table ("with Welch's test") used the pooled Student t-test; Welch's bars are
  higher at few seeds (Section 3.5).
- The C-34 claim that a same-runs shifted copy "depends only on how ties are broken" is
  wrong for Welch: it rejects every time (Section 4.5).
- The C-34 cost of 75 node-hours assumed 10 seeds; at 4 seeds it is 30 (Section 4.6).
- The acceptance-rule guide calls boundary comparisons "pure-noise comparisons" and checks
  "a 5% rule"; the rate the test measures is candidate 1's level, 3.04% at $\alpha = 0.05$.

## 8. How the numbers were computed

All with SciPy 1.18.1 and NumPy 2.5.5 (venv `09c`), except the scoring of the D-024 runs,
which needed PyTorch (venv `wp6`). Scripts are in the session scratch folder
`/tmp/claude-102585/s/823775693004/scratchpad/` (not durable): `explainer_numbers.py`
(worked example, Tables 1-3, Section 3.5, D5), `c34_numbers.py` (Section 4.3, costs),
`alternatives.py` (Table 4, D3, D7, permutation counts, the 20-seed check),
`pool_artifact.py` (pool spreads), `components.py` (variance components).

- **Welch power (Tables 2, D5).** With $\sigma = 1$ in both arms, $\hat\Delta$ is normal and
  independent of the two sample variances. I drew 400,000 pairs of sample variances
  ($\chi^2_{k-1}/(k-1)$), computed SE and $\nu$ from Eqs. (3) and (5), and averaged
  $\Phi\big((d - t_{1-\ell,\nu}\mathrm{SE})/\sqrt{2/k}\big)$ over them; $d$ for 80% was found
  by root-finding. A direct check with `scipy.stats.ttest_ind` (200,000 simulated
  experiments, 4 seeds, candidate 1) gave 0.7998 acceptance at the computed $d$ and 0.0256
  at the boundary.
- **Pooled and paired t (Section 3.5, Table 4).** Noncentral t distribution with $2k-2$
  (pooled) or $k-1$ (paired) degrees of freedom; the paired difference has variance
  $2\sigma^2(1-\rho)$.
- **Binomial figures (Section 4.3).** Exact binomial probabilities; the one-sided test
  rejects at the smallest count $c$ with $P(X \ge c) \le 0.025$ at $p = 0.0304$.
- **Costs.** trials × 123 s × 1.10 / 4 trials per node / 3600.
- **D-024 runs.** The 60 runs in `$SCRATCH/.../runs/wp6/spread` (3 visible problems × 20
  seeds), scored with `poisson1d.problem.relative_l2` on the saved `prediction.npz` (an
  older format than the current `score_run` reads); per-case standard deviations 0.303,
  0.374, 0.625 match D-024. Variance components from a two-way analysis of variance (seed
  mean square 0.181 on 19 degrees of freedom, seed-by-case 0.221 on 38).
- **Simulations (D3, D7, Section 4.6).** Normal noise, fixed random seeds; D3 200,000 runs
  per setting, D7 400,000, pool spreads 60 pools × 50,000 comparisons, the 20-seed check
  400,000 comparisons of 8 distinct seeds.

## Confidence

- **Sure.** The worked example (checked against `acceptance_test`). That a same-runs
  shifted copy is always rejected (Eq. (6); and `acceptance_test` rejected 2,000 of 2,000
  random 3-case, 4-seed grids against their own copy scaled by $e^{-0.05}$). Tables 1 to 4, the
  binomial figures, the costs and the permutation counts: computed, and the Welch power
  method checked by direct simulation. The correction to the C-14 table (reproduced the old
  values exactly with the pooled test). All citations listed below were checked against
  Crossref or arXiv metadata (authors, title, journal, volume, issue, pages, year) on
  14 Dec 2026.
- **Fairly sure.** The D7 and D3 simulations, which assume normal noise with equal spreads;
  real noise would shift the numbers somewhat.
- **Unsure.** Whether the real noise makes Welch slightly anti-conservative at candidates 2
  and 3 (1.14 and 1.18 times on 20 seeds): 20 seeds cannot tell. How different the two arms'
  spreads will be in practice; when they differ several-fold, Welch at 4 seeds exceeds the
  later candidates' levels even for normal noise (Section 2.6). The size of $\sigma$ and
  of the seed effect for NeurDE. Whether online false-discovery-rate control's independence
  condition holds exactly in the lab.
- **Not verified.** I did not read the full texts of the cited papers, so I cite no equation
  numbers from them; descriptions of their content come from titles, abstracts (Javanmard
  and Montanari) and general knowledge. The warning about "test then pool" is from memory.
- **Mine, not from sources.** The one-sided pass criterion; the pool-to-pool way of
  reporting option (a); the two-stage design as specified; restricting the cell test to
  per-case training; the expectations about $\rho$ and about online false-discovery-rate
  gains; all recommendations.

## Connections

- **Your structure-retrieval work.** Eq. (8) is the same union bound used when scanning many
  candidate structures; online false-discovery-rate control is the sequential version of
  Benjamini-Hochberg, which you may know from multiple-peak or multiple-pixel testing.
- **Variance components.** D3 is the classic nested-design question of which mean square is
  the right error term; Satterthwaite's 1946 paper was written for exactly that.
- **Clinical trials.** D7 borrows interim analyses with futility stopping, where each
  patient is expensive, as each NeurDE seed is.
- **The hidden full evaluation.** Welch treats cases as fixed; generalisation to new cases is
  judged separately, which is why D3's extra power does not replace that gate.

## References

- Welch, B. L. (1938). The significance of the difference between two means when the
  population variances are unequal. Biometrika 29(3-4), 350-362. doi:10.1093/biomet/29.3-4.350
- Welch, B. L. (1947). The generalization of "Student's" problem when several different
  population variances are involved. Biometrika 34(1-2), 28-35. doi:10.1093/biomet/34.1-2.28
- Satterthwaite, F. E. (1946). An approximate distribution of estimates of variance
  components. Biometrics Bulletin 2(6), 110-114. doi:10.2307/3002019
- Student (1908). The probable error of a mean. Biometrika 6(1), 1-25. doi:10.2307/2331554
- NIST/SEMATECH e-Handbook of Statistical Methods, Sec. 7.3.1, "Do two processes have the
  same mean?", https://www.itl.nist.gov/div898/handbook/prc/section3/prc31.htm (read
  14 Dec 2026; gives the Welch-Satterthwaite formula)
- Euler, L. (1740). De summis serierum reciprocarum. Commentarii academiae scientiarum
  Petropolitanae 7, 123-134 (Euler Archive E41, https://scholarlycommons.pacific.edu/euler-works/41/)
- Foster, D. P., and Stine, R. A. (2008). α-investing: a procedure for sequential control of
  expected false discoveries. J. R. Stat. Soc. B 70(2), 429-444.
  doi:10.1111/j.1467-9868.2007.00643.x
- Aharoni, E., and Rosset, S. (2014). Generalized α-investing: definitions, optimality
  results and application to public databases. J. R. Stat. Soc. B 76(4), 771-794.
  doi:10.1111/rssb.12048
- Javanmard, A., and Montanari, A. (2018). Online rules for control of false discovery rate
  and false discovery exceedance. Ann. Statist. 46(2), 526-554. doi:10.1214/17-AOS1559,
  arXiv:1603.09000
- Ernst, M. D. (2004). Permutation methods: a basis for exact inference. Statistical Science
  19(4), 676-685. doi:10.1214/088342304000000396
- Kenward, M. G., and Roger, J. H. (1997). Small sample inference for fixed effects from
  restricted maximum likelihood. Biometrics 53(3), 983-997. doi:10.2307/2533558
- Kruschke, J. K. (2013). Bayesian estimation supersedes the t test. J. Exp. Psychol. Gen.
  142(2), 573-603. doi:10.1037/a0029146
- Wald, A. (1945). Sequential tests of statistical hypotheses. Ann. Math. Statist. 16(2),
  117-186. doi:10.1214/aoms/1177731118
- Stein, C. (1945). A two-sample test for a linear hypothesis whose power is independent of
  the variance. Ann. Math. Statist. 16(3), 243-258. doi:10.1214/aoms/1177731088
- Pocock, S. J. (1977). Group sequential methods in the design and analysis of clinical
  trials. Biometrika 64(2), 191-199. doi:10.1093/biomet/64.2.191
- O'Brien, P. C., and Fleming, T. R. (1979). A multiple testing procedure for clinical
  trials. Biometrics 35(3), 549-556. doi:10.2307/2530245
- Lan, K. K. G., and DeMets, D. L. (1983). Discrete sequential boundaries for clinical
  trials. Biometrika 70(3), 659-663. doi:10.1093/biomet/70.3.659
- Johari, R., Koomen, P., Pekelis, L., and Walsh, D. (2022). Always valid inference:
  continuous monitoring of A/B tests. Operations Research 70(3), 1806-1821.
  doi:10.1287/opre.2021.2135, arXiv:1512.04922
- Howard, S. R., Ramdas, A., McAuliffe, J., and Sekhon, J. (2021). Time-uniform,
  nonparametric, nonasymptotic confidence sequences. Ann. Statist. 49(2), 1055-1080.
  doi:10.1214/20-AOS1991, arXiv:1810.08240
