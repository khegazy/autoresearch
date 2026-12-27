---
kind: issue
area: budget
status: open
opened: 2026-12-27
---

# A job whose trials were all cancelled before they started can still be charged

Found by the adversarial review of b54f725 (27 Dec 2026), with a failing test written then and not kept.

- **What happens.** `Submission.charge_is_final` counts a trial that was cancelled before it started as final, at a charge of 0.
  When every trial of a job that Slurm has already accepted is cancelled before any starts, the job can still run.
  `settle_experiment` then charges those trials their share of the measured charge.
- **Why it matters.**
  - `get_trial`'s `charge_final` says true while the charge is still 0 and will change.
  - While the job runs, `charges()` prices the cancelled trials at 0, so the job's reservation drops out of the pool, allocation and site sums.
- **This predates b54f725.** That commit only exposes the predicate to agents, and only the rehearsal's CAP waits read it.
- **Possible fix.** A trial cancelled before it started is final only once its job has ended or was never accepted by Slurm.
  The job's state is in the batch's job record.
