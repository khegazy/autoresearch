---
kind: issue
area: test-problem
status: open
opened: 2026-12-13
---

# Test problem: open items for the trial template, scorer and stand-in professor

Found by the adversarial review of WP6 (`research/2026-12-13_review_wp6.md`). None blocks
the build now; each has an owner package. Delete an item when it is fixed.

1. **The scorers trust the run folder (WP8).** The public `score_run` and the private
   full-evaluation scorer read the problem (and the seed) from the run's own
   `config.yaml`, which trial code wrote, and they follow symbolic links. The lab's scorer
   must take the problem and seed from its own record (`inputs.json`, interface
   specification Sec. 4) and read every trial file under R-READ (Sec. 9).
2. **Output format (WP5, WP8).** The entry point writes `prediction.npz`, a zip archive,
   so a size cap on the file does not cap what it unpacks to. The interface specification
   lists `.npy`. Choose one in WP5 and make the entry point and scorer agree.
3. **Hydra's default run folder is under the current folder (WP5).** Without
   `hydra.run.dir`, a run writes `outputs/` wherever it starts, which may be home. The trial
   template must set it; a direct run by a person should also default to scratch.
4. **Two copies of the run's config.** The entry point writes `config.yaml` and Hydra writes
   `.hydra/config.yaml`. Keep one (owner's rule: one source of truth).
5. **CI tests an unpinned CPU torch.** The test job installs CPU torch on top of the lock
   file, so CI can test a different torch than the lock pins for the GPU build.
6. **The public docs name the known answer and its tuned scales.** `docs/design/
   test_problem.qmd` and the measurements note describe multi-scale Fourier features and
   the scales (1, 5). The plan accepts that agents know this answer from training, and S18
   does not list it as hidden, but a test lab whose agents can read this repository
   (they have internet access) gets the tuned scales for free. Decide in WP13 whether the
   test lab's discovery check needs the scales hidden; if so, move the tuned values to
   `private/test-lab/`.
7. **Planted methods not yet built (WP13).** The shortcut (hard-coded visible frequency)
   and the leaky loss (a term built from the answer) listed in D-019 and the plan's
   planted checks are not in `private/test-lab/` yet.
8. **The baseline's score is dominated by its boundary values (stand-in professor,
   WP13).** With the paper's unit loss weights (Wang et al. 2021, Eqs. 2.3, 2.7-2.8), the
   residual term (about mean f² = 3.0e6) swamps the boundary term (about 1e2), so the plain
   network ends with a straight-line offset: a fit of a + b x to its error explains
   99.3-99.95% of the squared error on all 20 seeds of the paper's case (review, baseline
   diagnosis). A student who weights or hard-codes the boundary would gain a factor of
   about 10 without finding Fourier features. That is a credible approach the plan
   welcomes, but it also shifts what "the known improvement" must beat. The stand-in
   professor should decide, before the thresholds are fixed, whether the baseline gets a
   boundary weight or hard-coded boundary values.
9. **Gap to the paper's multi-scale result.** Ours: 1.3e-2 for scales (1, 10); the paper's
   single run: 1.36e-3. The authors' public code standardises the input and omits 2π in
   its features (so its sigma = 10 is about 5.5 in our convention), uses 50 features per
   scale and one hidden layer after them, and N(0, 1) biases. Untested candidate
   explanations; the plan's rule makes our measurement define the test.
