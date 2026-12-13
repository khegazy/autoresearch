---
kind: research
area: test-problem
status: done
opened: 2026-12-13
---

# Measurements on the 1D Poisson test problem (13 Dec 2026)

Measured by the WP6 coding agent for the build plan's "Measure it yourself" table (rows 1 to
3). Code: `examples/poisson1d/` (public) and the Fourier-feature network and job scripts of
the private test lab (not in this repository). Every run used the code of
`examples/poisson1d/` as first committed, PyTorch 2.15.0 (CUDA 13.2 build) in float32, one NVIDIA A100-SXM4-40GB
per trial, on Perlmutter GPU nodes under the debug QOS. Raw run folders are on scratch
(`$AUTORESEARCH_SCRATCH/runs/wp6/`, regenerable with the commands below).

## Summary

1. **The plain network fails and single-scale Fourier features fail, as the paper says.** On the
   paper's case the plain network has relative L2 error 13.4 on average over 20 seeds (that is
   1340 %, minimum 8.3). Single-scale Fourier features have error 0.35 (sigma = 1) and 0.994
   (sigma = 50), over 10 seeds each.
2. **Multi-scale Fourier features succeed, but about ten times less accurately than the paper's
   single reported run.** Paper scales (1, 10): mean error 1.31e-2 (std 1.0e-2, 10 seeds); the
   best of our own sweep, scales (1, 5): 8.5e-3. The paper reports 1.36e-3 for one run. Our best
   individual seeds (1.5e-3 and 1.1e-3) are of that size. **Where ours differ, ours define the
   test.**
3. **One baseline trial (40,000 iterations) takes 123 s of wall time on one A100 when run alone**
   (119 s of training, 2.98 ms per iteration). The plan's estimate of "seconds to about two
   minutes" holds for the plain network; a Fourier-feature trial takes about 3.3 minutes (packed, four per node).
4. **The baseline's seed-to-seed spread of the log error is 0.30 to 0.63 per problem** (pooled 0.455) over 20
   seeds on each of the three visible problems.

## What was implemented, and where it follows the paper

Source: Wang, Wang and Perdikaris 2021, CMAME 384:113938, arXiv:2012.10047, read from the PDF
text (not from memory). Section 4.1 and Section 2 give the following, which the code uses.

| Item | Paper | Where | Our code |
| --- | --- | --- | --- |
| Equation | u''(x) = f(x), x in (0, 1), u(0) = u(1) = 0 | Sec. 2, Eq. (2.6) | `Poisson1D` |
| True solution | u = sin(2 pi x) + 0.1 sin(50 pi x); f derived from it | Sec. 2, text under Eq. (2.6) | `conf/problem/paper.yaml` (k = 1 and 25 cycles, amplitudes 1 and 0.1) |
| Loss | L = L_b + L_r, mean squared errors, Eqs. (2.7)-(2.8) | Sec. 2 | `train.py`, weights 1 |
| Collocation | N_b = N_r = 128, uniform, redrawn every iteration | Sec. 2, after Eq. (2.8) | 128 residual points; the boundary of an interval is the two points x = 0, 1 |
| Network | tanh, 2-layer, 100 units per hidden layer | Sec. 4 (opening), Sec. 4.1 | `MLP(width=100, depth=2)`; "2-layer" read as 2 hidden layers |
| Initialisation | Glorot normal | Sec. 4 (opening) | `xavier_normal_`, zero biases (biases not stated) |
| Optimiser | Adam, default settings; exponential decay 0.9 every 1,000 iterations | Sec. 4 (opening) | Adam, lr 1e-3, smooth decay (not staircase; the paper does not say) |
| Iterations | 40,000 | Sec. 4.1, Fig. 9 and Fig. 11 captions | `train.steps=40000` |
| Fourier features | gamma(x) = [cos(2 pi B x), sin(2 pi B x)], B entries Gaussian with scale sigma, fixed; shared trunk, outputs concatenated | Sec. 3.3, Eqs. (3.24)-(3.27); Tancik et al. 2020, Eq. (5) | private `FourierMLP`; number of features per branch m = 100 is our choice (not stated in Sec. 4.1) |
| Scales | MFF sigma_1 = 1, sigma_2 = 10; single scale swept over [1, 50], 10 trials | Sec. 4.1, Fig. 10 | own sweep below |
| Error | relative L2 | Sec. 4.1 | `relative_l2` on a fixed grid of 1001 points |

The first paper-section ambiguity: Eq. (3.9) writes the mapping without the factor 2 pi and Eq.
(3.24) with it. We use Eq. (3.24), as does Tancik et al. 2020 (Eq. (5)). With the factor, sigma
is in cycles per unit length, so (our reasoning) sigma = 10 reaches the fast wave (25 cycles) only
through the tail of the Gaussian. The paper's number of Fourier features m, its learning-rate decay form,
and its random seeds are not stated; they are possible sources of the differences below.

## Measurement 1: plain, single-scale and multi-scale features on the paper's case

### Own scale sweep (3 sweep seeds, 100 to 102, so that selection does not use the seeds of the final comparison)

Relative L2 error on the paper's case. Selected by lowest mean error; the lowest mean of the
log error gives the same winner in each family.

| Model | mean | std | mean log | per seed (100, 101, 102) |
| --- | --- | --- | --- | --- |
| plain | 14.2 | 4.9 | 2.615 | 19.7, 12.5, 10.3 |
| single sigma = 1 | 0.165 | 0.164 | -2.170 | 0.105, 0.35, 0.0404 |
| single sigma = 2 | 0.224 | 0.119 | -1.585 | 0.182, 0.132, 0.358 |
| single sigma = 5 | 0.428 | 0.192 | -0.921 | 0.241, 0.625, 0.418 |
| single sigma = 10 | 0.497 | 0.124 | -0.721 | 0.618, 0.503, 0.369 |
| single sigma = 20 | 0.85 | 0.0868 | -0.166 | 0.947, 0.781, 0.821 |
| single sigma = 30 | 0.973 | 0.0101 | -0.028 | 0.976, 0.981, 0.961 |
| single sigma = 50 | 0.997 | 0.00192 | -0.003 | 0.998, 0.995, 0.998 |
| multi (1, 5) | 0.0059 | 0.00503 | -5.357 | 0.00319, 0.00281, 0.0117 |
| multi (1, 10) | 0.0264 | 0.0209 | -3.873 | 0.0493, 0.00853, 0.0214 |
| multi (1, 20) | 0.0692 | 0.00935 | -2.676 | 0.0792, 0.0679, 0.0606 |
| multi (1, 30) | 0.147 | 0.118 | -2.506 | 0.229, 0.0119, 0.199 |
| multi (1, 50) | 0.297 | 0.307 | -2.391 | 0.268, 0.00464, 0.617 |
| multi (2, 20) | 0.161 | 0.0861 | -1.916 | 0.258, 0.13, 0.0949 |
| multi (5, 30) | 0.446 | 0.181 | -0.879 | 0.237, 0.537, 0.563 |
| multi (5, 50) | 0.4 | 0.251 | -1.141 | 0.11, 0.538, 0.551 |
| multi (10, 50) | 0.711 | 0.124 | -0.351 | 0.827, 0.581, 0.725 |

Chosen: single-scale sigma = 1, multi-scale (1, 5). The sweep is small (3 seeds, coarse grid, one
number of features) and was run on the paper's case only.

### Final comparison (seeds 0 to 9; plain: seeds 0 to 19)

| Model | n | mean | std | min | max | paper (Sec. 4.1) |
| --- | --- | --- | --- | --- | --- | --- |
| plain | 20 | 13.4 | 5.1 | 8.29 | 31.5 | "from 10% to above 100%" (plain and single-scale together; Fig. 10) |
| single sigma = 1 | 10 | 0.352 | 0.24 | 0.0261 | 0.732 | same range, sigma swept over [1, 50] |
| single sigma = 50 | 10 | 0.994 | 0.00451 | 0.984 | 0.999 | Fig. 11b: sigma = 50 gets the fast wave and misses the slow one |
| multi (1, 10), the paper's scales | 10 | 0.0131 | 0.00999 | 0.00149 | 0.0308 | 1.36e-3, one run (Fig. 9, text of Sec. 4.1) |
| multi (1, 5), our sweep's best | 10 | 0.00854 | 0.00763 | 0.00107 | 0.0242 | not in the paper |

Per-seed relative L2 errors (seed: error):

- single sigma = 1: 0: 0.271, 1: 0.732, 2: 0.217, 3: 0.396, 4: 0.211, 5: 0.0261, 6: 0.519, 7: 0.592, 8: 0.526, 9: 0.0275
- single sigma = 50: 0: 0.993, 1: 0.999, 2: 0.995, 3: 0.984, 4: 0.99, 5: 0.999, 6: 0.996, 7: 0.995, 8: 0.997, 9: 0.994
- multi (1, 10): 0: 0.0217, 1: 0.0308, 2: 0.00673, 3: 0.0255, 4: 0.0148, 5: 0.00531, 6: 0.0127, 7: 0.0026, 8: 0.00986, 9: 0.00149
- multi (1, 5): 0: 0.00764, 1: 0.00247, 2: 0.00338, 3: 0.00107, 4: 0.0242, 5: 0.00527, 6: 0.0044, 7: 0.00534, 8: 0.0131, 9: 0.0185
- plain: see Measurement 3, problem `paper`.

How the numbers compare with the paper:

- **Agree.** Multi-scale features beat plain and single-scale features by orders of magnitude, and
  the plain network has errors above 100 %. A least-squares fit of the saved prediction of single
  sigma = 50 (seed 0) onto the two true sine waves gives amplitudes 0.002 (slow, true 1) and 0.100
  (fast, true 0.1): it has the fast wave and misses the slow one, as the paper's Fig. 11b says.
  (This fit is our check, not in the paper.)
- **Differ.** (a) The paper's multi-scale error of 1.36e-3 is one run. Our mean for the same scales is
  1.31e-2, about ten times larger; only 2 of 10 seeds are below 3e-3. (b) The plain network's
  errors (8 to 31 times the norm of u) are larger than the "10%" end of the paper's range. The plain
  network's training loss stays at about 3e6, which equals the mean of f squared (3.04e6), so its
  second derivative stays near zero; with unit loss weights the boundary term (order 10 to 100)
  is negligible next to it, so the boundary values are not enforced either (example: seed 0
  predicts u(0) = 9.7). This is the paper's own loss, Eq. (2.7).
- **Not compared.** The paper reports the single-scale errors only as a figure (Fig. 10); we
  could not read values from it.

Conclusion for the build: our results define the test. The plain network and single-scale features
fail, multi-scale features at scales (1, 5) or (1, 10) succeed with relative L2 error of about
1e-2 and a large seed-to-seed spread (std of the log error about 0.95).

Commands (each trial is one process; `$RUNS` is the run root on scratch, `<private>` is the
private test-lab folder, which is put on `PYTHONPATH` together with `examples/`):

```bash
# plain network, one trial
PYTHONPATH=examples python -m poisson1d.train hydra.run.dir=$RUNS/sweep/plain_seed100 seed=100
# single-scale features, sigma in {1, 2, 5, 10, 20, 30, 50}
PYTHONPATH=examples:<private> python -m poisson1d.train hydra.run.dir=$RUNS/sweep/single1_seed100 \
    seed=100 model._target_=testlab.fourier_features.FourierMLP '+model.sigmas=[1]'
# multi-scale features, sigma pairs as in the table
PYTHONPATH=examples:<private> python -m poisson1d.train hydra.run.dir=$RUNS/final/multi1-5_seed0 \
    seed=0 model._target_=testlab.fourier_features.FourierMLP '+model.sigmas=[1,5]'
```

Sweep: seeds 100 to 102 for the 17 models of the table. Final: seeds 0 to 9 for the four Fourier
models; plain seeds 0 to 19 are the `paper` runs of Measurement 3. Trials were packed four at a
time (one per GPU) in 30-minute debug jobs, submitted as
`sbatch -q debug -C gpu -A <allocation> -N 1 --gpus-per-node 4 -t 00:30:00 ...`, two jobs at a
time. Errors are scored afterwards with `python -m poisson1d.score <run folders>`.

## Measurement 2: how long a trial takes

One plain baseline trial (paper's case, seed 0, 40,000 iterations, 128 residual points per
iteration, width 100, depth 2), one A100-SXM4-40GB, run alone on the node first; then four trials
(seeds 0 to 3) packed on one node, one per GPU.

| Setting | wall time (s) | training time (s) | time per iteration (ms) |
| --- | --- | --- | --- |
| alone, seed 0 | 123.2 | 119.2 | 2.98 |
| packed, seed 0 | 132.5 | 129.3 | 3.23 |
| packed, seed 1 | 132.8 | 129.9 | 3.25 |
| packed, seed 2 | 138.7 | 135.7 | 3.39 |
| packed, seed 3 | 137.0 | 134.5 | 3.36 |

Other measured per-trial times, four trials packed per node: plain network 125 to 128 s of
training (60 trials of Measurement 3), single- or multi-scale Fourier features 197 to 212 s
(group means; 4.9 to 5.3 ms per iteration; 40 final trials and 48 sweep trials). Wall time is
measured inside `train()`: CUDA start-up, building the network, training and writing outputs. It
excludes Python and Hydra start-up, which we did not time.

Reading: the plan's "seconds to about two minutes" is right for the plain baseline and about 1.5
times too short for a Fourier-feature trial. Packing four trials on a node made each about 10 %
slower. The packed and the alone run of seed 0 gave bit-identical predictions (the same error,
8.97), and so did the `paper` seed-0 run of a different job; this is one comparison on one
seed, not the plan's full packed-versus-alone check.

Command: the first line of the plain-baseline command above with `seed=0`, run inside a
debug job (`--gpus-per-node 4`, trial on `CUDA_VISIBLE_DEVICES=0`), then seeds 0 to 3 packed.
Times come from each run's `result.json`.

## Measurement 3: the baseline's seed-to-seed spread

The plain baseline, 20 seeds (0 to 19) on each of the three visible problems. Command, one trial:

```bash
PYTHONPATH=examples python -m poisson1d.train hydra.run.dir=$RUNS/spread/<problem>_seed<k> \
    problem=<paper|visible_b|visible_c> seed=<k>
```

The three problems (conf/problem/): `paper` k = (1, 25), amplitudes (1, 0.1); `visible_b`
k = (1, 15), amplitudes (1, 0.3); `visible_c` k = (2, 35), amplitudes (0.5, 0.1).

| Problem | n | mean error | std | mean of log error | std of log error | Shapiro-Wilk p, log error | Shapiro-Wilk p, error |
| --- | --- | --- | --- | --- | --- | --- | --- |
| paper | 20 | 13.4 | 5.1 | 2.549 | 0.303 | 0.02 | 0.00 |
| visible_b | 20 | 43.5 | 12.1 | 3.719 | 0.374 | 0.00 | 0.05 |
| visible_c | 20 | 36.8 | 18.6 | 3.447 | 0.625 | 0.05 | 0.34 |

Pooled standard deviation of the log error: 0.455. Per-seed errors (seed: error):

- paper: 0: 8.97, 1: 14.1, 2: 13.6, 3: 13, 4: 15.2, 5: 31.5, 6: 13.3, 7: 9.81, 8: 10.4, 9: 11.3, 10: 11.5, 11: 14.2, 12: 21.2, 13: 12.9, 14: 8.6, 15: 13.3, 16: 12.6, 17: 11.8, 18: 8.29, 19: 13.5
- visible_b: 0: 45.5, 1: 41.6, 2: 51.1, 3: 12.4, 4: 60.5, 5: 50.9, 6: 59.3, 7: 51.1, 8: 40.8, 9: 30, 10: 27.2, 11: 23.3, 12: 44.5, 13: 45.6, 14: 54.6, 15: 43.2, 16: 51, 17: 43.5, 18: 48.3, 19: 45.1
- visible_c: 0: 15.7, 1: 39.1, 2: 25.8, 3: 54, 4: 10.9, 5: 35.3, 6: 48.5, 7: 42.7, 8: 50.8, 9: 28.2, 10: 61.1, 11: 40.6, 12: 56.3, 13: 21.3, 14: 70.4, 15: 12.2, 16: 57.8, 17: 9.68, 18: 15.2, 19: 41

Reading:

- The acceptance rule works on log scores (`autoresearch/acceptance.py`). On that scale the
  baseline's noise is a standard deviation of 0.30 to 0.63 per problem. A change of delta = 0.05
  (5 %, the plan's starting value) is far below it, so with these numbers delta and the seed
  count must be set from this spread, as the plan intends.
- **Derived, not measured:** if the cases were independent, the statistic Delta of the rule
  between two arms of 10 seeds each, on three cases, would have standard deviation
  sqrt(2 x 0.455^2 / (10 x 3)) = 0.118 (script `spread.py` of the private test lab).
- The log scores are not clearly bell-shaped: the Shapiro-Wilk test rejects normality at the 5 %
  level for `paper` (p = 0.02) and `visible_b` (p < 0.005), and is borderline for `visible_c`
  (p = 0.05). The plan's false-acceptance calculation assumes bell-shaped noise, so this should
  be revisited when its boundary test is run. `visible_b` has one low outlier (seed 3, 12.4
  against a median near 45).
- The plain baseline is so far from the truth (error 10 to 70 times the norm of u) that its
  scores are driven by the unenforced boundary values and by the scale of the loss, more than
  by how well it learns the waves. The stand-in professor may prefer a baseline with a boundary
  weight (for example lambda_b larger), as the paper's general formulation allows through weights
  lambda_b and lambda_r (Sec. 2, text before Eq. (2.6)); loss weighting is also one of the plan's
  credible improvements; we did not change
  the baseline.

## Confidence

- **Sure of:** the numbers above are what the code produced (per-seed values are listed; scripts
  and run folders exist); the paper facts in the table were read from the PDF text; the exact
  scorer and the problem are tested (`tests/test_poisson1d.py`).
- **Less sure of:** whether the difference from the paper's multi-scale error (1.31e-2 against
  1.36e-3) comes from our choices where the paper is silent (number of features, decay form,
  bias initialisation, float32, seeds) or from the paper reporting a favourable run; we did not
  test either explanation. The sweep used 3 seeds and one number of features, so the best scales
  are tentative. The packing comparison is a single seed. We could not read the paper's Fig. 10
  values.
- **Our own ideas, not from the paper:** the reading of "2-layer" as two hidden layers; the
  choice of m = 100 features; the least-squares check of single sigma = 50; the suggestion of a
  boundary weight.

## Connections

- The multi-scale network is the known answer planted in the test lab; the paper's scales
  (1, 10) and our (1, 5) are both within its reach, so the "error that counts as having found
  the improvement" threshold of the plan should sit well below the single-scale and plain errors,
  for instance near 0.05 on this case, and above the multi-scale spread (0.001 to 0.03).
  This is a suggestion for the stand-in professor, not a decision.
- `docs/notes/decisions/log.md` D-019 (what is public and what is private).
