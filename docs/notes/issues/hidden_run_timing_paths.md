---
kind: issue
area: visibility
status: open
opened: 2026-12-15
---

# Ways an agent can still time a hidden run

Found by the adversarial check of 15 Dec 2026 (`research/2026-12-15_adversarial_check.md`,
Section 3, items 1 and 6). The batch-id gap (item 1) is fixed: hidden batches have their own
`HB-` sequence.

1. **Reserved slots.** With `evaluation.verdict_release_minutes` unset, a candidate's job slots
   are freed when its hidden jobs end. A student whose `waiting_for: total_jobs` clears at that
   moment learns how long the hidden runs took. The owner chose release on completion as the
   default (R5-36); the test lab should set the key so the proofs do not depend on it.
2. **The site budget gate** shown to agents uses the measured charges of hidden and planted runs
   (`submission.py`, the site gate), so near exhaustion it flips at a moment that depends on them.
   Either use reserved sizes there or list it among the accepted leaks in the spec.
3. **The length of `nominate_candidate`** grows with the size of the hidden cases while they are
   copied under the lock (`issues/long_waits_under_the_lab_lock.md`).
4. **Not read:** whether the visible the_lab.api server's queue and experiment routes can show a
   hidden job (the patched executor runs `squeue --me`, which sees both servers' jobs). Site check
   S8 of the report settles it.
5. **One scorer slot.** Visible runs are always taken from the scoring queue before hidden ones
   (15 Dec 2026), but a hidden run that is already being scored is not interrupted. A visible
   trial that finishes meanwhile waits for it, by up to two scorer timeouts
   (`evaluation.scorer_timeout_minutes`, two attempts). An agent that compares the delay of its
   own scores with the usual delay can infer that a hidden run was being scored. A second scorer
   slot kept for visible runs, or hidden scoring started only at fixed times, would close it.
   Neither is built.
   Patched hidden scoring (package G, D-141) adds an agent-controlled path to the same slot: the patched evaluator is agent-written code that reads
   hidden cases, so its running time could carry hidden values to anyone who can time the scorer. Three rules close it, all built: (1) the owner
   reads the patch for timing behaviour and the approval page states the channel; (2) an `HW-` scoring starts only when the scorer is idle, so no
   visible scoring is waiting behind it when it starts; (3) each holds the scorer for exactly `evaluation.scorer_timeout_minutes` and is killed
   then if still running, so a visible scoring that arrives meanwhile waits at most that fixed time whatever the patch does. What stays open: the
   number of `HW-` scorings and the fixed holds show as waits in the visible queue to an agent who submits at the right moment, which reveals that
   the owner approved a hidden patched run (the investigator learns that from the approval anyway) and, by repeated probing, roughly how many
   hidden runs the problem has (never their values or their times). The `hidden_patch_run` request itself is invisible to the postdoc, the digest and the
   stand-in (one predicate, `Subject.hidden`), so the moment the owner decides it does not tell them when the holds begin; the investigator still learns the
   outcome through `approval.decided`, as the specification says.
6. **The site budget check** is now owner question Q-BUDGET-3 (item 2 above).
7. **A planted run that is still queued or running after `problem.ready`** (package L, D-131). The noise runs and the planted runs of a
   problem are submitted together but cannot share a job (two servers), so `problem.ready` is fixed by the noise runs and a noise
   job's walltime alone, and the owner gets `planted.failed` (`not_ended`) if a planted run has not ended by then. The planted job
   holds a job slot from its submission, not only when it is late: it can delay other problems' noise jobs and students' visible
   jobs, which then show `waiting_for: total_jobs` (or `qos_limit`) until it ends, so a student can infer that it existed and roughly
   when it ended (items 1 and 5 apply to it). The planted job asks the same walltime as a noise job, so a lab that often sees
   `not_ended` could submit the planted job first (not built). No code change closes this; a slot kept for hidden jobs would.
