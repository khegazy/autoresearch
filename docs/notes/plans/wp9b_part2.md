---
kind: plan
area: submission
status: open
opened: 2026-12-14
---

# Work package 9b, part 2: what submission still does not do

Part 1 and part 2 of work package 9b are built and described in `docs/design/submission.qmd`
(scoring, candidate slots, alert holds, packing, retries, the killable reader child, the shared QOS,
cancel after a job id, gate 3 outside the lock, back-off, decision models, the roles, `lab_io`, the
`templates` log, and the site checks). What is left, with where it hooks in (`EXTENSION` marks the code):

1. **Scoring of hidden runs.** `nominate_candidate` (package 14) reserves the slots and makes the hidden
   runs (`Submission.reserve`, then `Submission.add_batch("full_eval", ..., src=<hidden case folder>,
   reservation=<candidate id>)`), and `TrialTools.step` reruns a failed hidden seed once as a new run with
   `retry_of`. Hidden kinds are not scored yet (`Submission.score`, `EXTENSION`: they need the private
   evaluator and the references), so no candidate reaches a verdict.
2. **Rule 6, last sentence.** If one job of a candidate's pair is accepted and the other fails or goes
   back to `pending`, cancel the accepted one. Hook: the reserved-slot branch of `Submission.promote`.
3. **Phase 2 kinds** (`skeptic_rerun`, `review_test`): gate 1 roles and fetch rules, `budget.review`,
   their own tool roles (`Submission.tools`, `check_call`).
4. **Gates 5, 6 and 8** (key-finding, summary, checkpoint, refinement and ablation round limits).
5. **Package 14 hookups** are built (`on_refusal` for the refusal counters, `get_trial`, `nominate_candidate`,
   `allocate_budget` and `extend_pool`, which write the `budget_allocation` and `pool_extension` decisions
   that gate 7 reads); what is left of them is in `wp14_part2.md`.
6. **Patches of the shared the_lab.api clone** (not this package's to change): `cancel` reports a failed
   `scancel` instead of printing it; the job script has `--no-requeue` (rule 1; the pinned executor writes
   `#SBATCH --requeue`, measured).
7. **Restart clean-up** (`HOOK(WP9b)`): remove the fetch and scorer containers a crashed `serve` left;
   today the next `--replace` or the stale-bundle rule does it. Keep the stall counters over a restart if it
   matters.
8. **The import of the bundle** (gate 3.3 to 3.5) runs in `serve`'s process under the lock; move it into the
   reader child.
9. **A charge for a trial cancelled before its start** until its job's accounting arrives (the third
   bullet of the deleted issue `cancelled_experiment_has_no_slurm_evidence`).
10. **Site checks still to make:** the shared QOS, a queued-jobs limit refusal, `NODE_FAIL` and `TIMEOUT`
    accounting, the `started` and `exit` files of a real batch from a compute node, why the `cancel`
    file did not shorten a job whose command was `sleep` (`docs/sites/perlmutter.qmd`, Section 12), and the
    dispatch time with several experiments.

## Review of 15 Dec 2026: left for later

An adversarial review of the submission layer found the defects fixed on this branch and the four points below, which need a decision or a change outside this package.

**Retries and charges (spec Sec. 2.5).** The wording of the spec on what a retried trial costs should say plainly that the student pays once for one result, whether or not the first run was retried. The code does this by charging the retry like any trial of the student and leaving the failed original free (it is a lab fault, and it is left out of the student's counter). Both runs still count against the problem pool and the site. The spec text in Sec. 2.5 should be edited to describe exactly this.

**`cancel_trial` reads files under the lab lock.** For a trial whose experiment exists, `cancel_trial` first runs `read_files`, which waits up to 30 s for the reader child. The whole call runs under the lab lock, so a stalled file system makes every other tool call wait for that time. The read is needed so that a trial that already started is charged and one that already exited is refused. Moving the read before the lock is taken, or answering at once and applying the cancel at the next step, would remove the wait; neither is built.

**`launch` retries and unused ideas.** Each time `launch` tries a batch again (after a connection error or a 5xx answer), it lists all experiments on the server to look for one with its batch id and attempt, and if it creates the idea but the experiment call then fails, the next try creates a second idea that stays unused. The listing grows with the lab's history, and the unused ideas are harmless but clutter the server. A narrower query (if the pinned the_lab.api offered one) or remembering the idea id between tries would fix both.

**Reserved slots and the whole-node QOS.** `promote` counts the slots of a candidate's reservation with the QOS of a whole node (`qos_of(walltime_s, gpus_per_node)`), but the batches that fill them may go to the shared QOS when they are small. The reservation can therefore count against a QOS limit that its jobs never use, and hold a short-QOS slot that stays free in practice. The count errs on the side of waiting, never of exceeding a cap, so it is left until a lab runs candidates in the shared QOS.
