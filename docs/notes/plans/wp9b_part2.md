---
kind: plan
area: submission
status: open
opened: 2026-12-14
---

# Work package 9b, part 2: what submission does not do yet

Part 1 (`docs/design/submission.qmd`) builds the tools, the gates of Phase 1, budgets, caps,
approvals, cancellation and the path from a request to a finished job. This note lists what is
left, in the order I would build it, each with where it hooks in (`EXTENSION` marks the code).

1. **Scoring glue.** After a trial is `finished`, call `scoring.score_trial` (login node, one at a
   time) and move it to `scored` or `invalid`, or `failed` with `scorer_error` after two tries
   (Section 4; the scorer's own failure record exists). Phase 1 then moves `scored` to `reviewed`
   and `counted` by the placeholders of Section 4.3. Hook: `Submission.follow`, after
   `read_trial_files`. Needs the evaluator copies (`git archive` of
   `project.working_evaluator.commit`) staged in `score/eval/`.
2. **Hidden-run creation for candidates** (`nominate_candidate`, package 14 or 11): call
   `Submission.add_batch("full_eval", ..., src=<hidden case folder>)`; `add_batch` is ready, the
   candidate record and `seed_reruns` are not. A failed hidden seed is rerun once as a new run with
   `retry_of` (`RunRecord.retry_of` already accepts an id of the same letter).
3. **Candidate slot reservation (rule 6).** `promote` must keep two job slots free for a
   nominated candidate's pair and release them when both jobs are accepted or after their reserved
   walltime. Hook: the `EXTENSION` note in `Submission.promote`.
4. **Alert holds (gate 10).** An open alert whose `scope.paths` matches a blob of the trial's commit
   (same blob as in `main`) or whose `scope.data` the template uses leaves the trial `pending` with
   `waiting_for: alert`. Needs the alert records read through `records.read_record`.
5. **Packing across calls and `packing.wait_minutes`.** A part-filled batch waits up to the pack
   wait for trials of the same commit and template, then goes. Today one call is one batch.
6. **Automatic retries (rule 2).** After `node_fault`, `submit_lost`, `scorer_error` or `lab_io`
   create a new trial with `retry_of` through `add_batch` (not charged to the student; the ledger
   already leaves these failures out of the student's counter).
7. **R-READ step 6.** The `started` and `exit` files and the scorer's reads are read in the lab
   manager's process; a stalled file system would block the step loop (issue
   `scoring_can_block_serve`). Move the reads into a child process that `serve` kills after 30 s,
   and add `lab_io` after two timeouts.
8. **Phase 2 kinds** (`skeptic_rerun`, `review_test`): gate 1 roles and fetch rules, `budget.review`,
   their own tool roles. The budget model already has `review` and `lab_checks`.
9. **Gates 5, 6 and 8** (key-finding, summary, checkpoint, refinement and ablation round limits) and the usage and
   lab-wide pause in gate 4 (package 9c).
10. **Shared QOS** (`f = gpus / gpus_per_node`): a template that asks for fewer GPUs than a node.
    Reserved size and charge both change.
11. **Package 14 hookups:** `on_refusal` for the policy-refusal counters, `get_trial`,
    `nominate_candidate` and `allocate_budget` / `extend_pool`, which write the `budget_allocation`
    and `pool_extension` decisions that gate 7 reads (conventions in the design page, Section 11).
12. **Site checks still to make** (need a Slurm job): the `sbatch` flags the patched executor
    produces for four GPUs of a whole node, the real `sacct` charge, the real text of a QOS limit
    refusal (to confirm the regular expression `SLURM_LIMIT`), the `started` and `exit` files from a
    real batch on a compute node, and the dispatch time with several experiments.

## Added after the adversarial review (rulings of the lead agent, 13 Dec 2026)

13. **Cancel after a job id exists** (`issues/cancelled_experiment_has_no_slurm_evidence.md`):
    skip the cancelled trials' steps instead of cancelling the experiment; the patched `cancel`
    reports a failed `scancel`.
14. **Gate 3's container step outside the lock** (`issues/fetch_holds_the_lab_lock.md`).
15. **Back-off for batches refused by a Slurm limit** (`issues/slurm_limit_resubmits_without_backoff.md`).
16. **Decision values as models.** `budget_allocation` and `pool_extension` values become models in
    `records.py`, validated when the decision is appended, so gate 7 never reads a malformed one.
17. **Skeptic and reviewer roles.** Until Phase 2 they are refused with `role` (spec Section 5.3,
    gate 1) and do not see `submit_trial` in the tool list.
18. **An unreadable trial file** (`OSError`, for example `EIO`) is `failed: lab_io`, not charged
    to the student (with item 7).
19. **`templates` missing from `lab.yaml`**: log loudly at cold start until the full configuration
    model makes it required.
