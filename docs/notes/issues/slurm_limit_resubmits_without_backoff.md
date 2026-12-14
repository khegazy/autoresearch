---
kind: issue
area: submission
status: open
opened: 2026-12-13
---

# A batch refused by a Slurm limit is resubmitted at the very next step

Found by the review of package 9b (`docs/notes/research/2026-12-13_review_wp9b.md`, L5).
Reasoned; the existing test
`test_a_failed_submission_is_submit_error_unless_slurm_names_a_limit_and_then_the_batch_tries_again_as_attempt_two`
shows the behaviour (attempt 2 is created in the same pass).

When the patched executor fails an experiment with Slurm's own limit text (`SLURM_LIMIT`), the
trials go back to `pending` with `waiting_for: ["qos_limit"]` (spec Section 4,
`approved -> pending`). `promote` recomputes `qos_limit` from the lab's own count, which does
not know Slurm's limit, so the batch is approved again and `launch` creates attempt N + 1 in
the same pass. While the limit lasts, every step (10 s) makes a new experiment and a new
`sbatch`. the_lab.api's rate limiter bounds the Slurm calls, but the experiments, the events
and the attempts grow without bound, and other batches' submissions share the rate budget.

**Proposed fix:** keep a Slurm-limit hold until another of the lab's jobs ends (a slot really
freed) or a back-off time passes (for example doubling from one `query_interval`), recorded in
the `trial.state` event so a restart keeps it.

**Related evidence (owner's Frontier site test, T8, 13 Dec 2026).** Unpatched the_lab.api at the
pinned commit, after one refused `sbatch`, retried the same submission itself 14 times in about
40 seconds; each retry failed with `mkdir: ... File exists`, because the first attempt had already
made the job folder. The queue had to be paused by hand. The lab's patched executor must not
retry this way either; to be checked when the back-off is written.

Delete this note when the hold has a back-off and a test.

**Ruling of the lead agent (13 Dec 2026):** add a back-off (held batches are retried no more often
than the site's limit allows) before the first unattended run. WP9b part 2, item 15.
