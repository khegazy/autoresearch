---
kind: issue
area: submission
status: open
opened: 2026-12-13
---

# A batch cancelled through the_lab.api frees its slot and its charge without Slurm's word

Found by the review of package 9b (`docs/notes/research/2026-12-13_review_wp9b.md`, M5).
Reasoned from the pinned the_lab.api's code, not measured on Perlmutter.

When every trial of a batch is cancelled, `Submission.follow` calls
`POST /api/v1/experiments/<label>/cancel` (spec Section 4, `queued -> cancelled`). In the
pinned server (`the_lab/runner.py`, `ExperimentRunner.cancel`, about lines 1903 to 1965) a
running Slurm experiment is marked `cancelled` at once, after one `scancel` attempt whose
failure is only printed (`except Exception: print(...)`). No accounting is read for it, so
`meta.slurm_elapsed_s` and `meta.slurm_nodes` never arrive. Two consequences for the lab:

1. **The job cap.** The next step sees the experiment ended, writes `trial.batch_ended` and
   frees the batch's slot. If `scancel` failed, or the job is still `COMPLETING`, Slurm may
   still hold the job while the lab launches another: a fifth job is possible during the
   build. The lab has no Slurm query of its own to notice (spec Section 4, rule 3).
2. **The charge.** A trial cancelled while the lab still saw it `queued` costs nothing
   (`Submission.charges`). If the job had in fact started (a `started` file written after the
   cancel, or the job's start-up time before the first step), the node time it used is charged
   to no one, not even the pool or the site budget. A student can repeat submit-and-cancel;
   each round is small (at most about 30 s of a node after the `cancel` file, plus start-up),
   but it is unbounded in count.

**Proposed fix** (needs the owner's choice, see the review's open questions):

- In the patched the_lab.api, keep a Slurm experiment `running` until `squeue`/`sacct` show
  the job gone, and record its accounting as for any other end (the monitor already does this
  for `CANCELLED` jobs it did not cancel itself); report a failed `scancel` as an error, not a
  cancelled experiment.
- Or, in the lab, stop cancelling through the_lab.api once the experiment has a
  `slurm_job_id` and let the job script skip every cancelled step and exit: the job then ends
  by itself in seconds and its accounting arrives the normal way. Keep the API cancel only for
  an experiment not yet submitted.
- Charge a batch whose trials were all cancelled after its job id appeared at least its
  reserved size until accounting arrives.

Delete this note when one of these is built and tested.

**Ruling of the lead agent (13 Dec 2026):** the reviewer's recommendation. Once an experiment has a
Slurm job id, the lab no longer cancels it through the_lab.api: the job script skips the cancelled
trials' steps and the job ends by itself, so its accounting arrives and is charged. The patched
`cancel` route also reports a failed `scancel`. Built in WP9b part 2 (`plans/wp9b_part2.md`, item 13).
