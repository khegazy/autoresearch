---
kind: issue
area: submission
status: open
opened: 2026-12-14
---

# A candidate's full evaluation needs six jobs, but the build allows four

**Found by:** the consistency-pass status review (item C-58,
`research/2026-12-14_consistency_pass_status.md`). Owner's choice: Q-PLAN-4, item C-58.
Read from the code; not run, because nothing calls `Submission.reserve` yet.

**The defect.** Rule 6 and `nominate_candidate` (spec Sections 4 and 5.2) reserve "two job
slots" for a candidate: one for the challenger, one for the current best. As built, seeds are
packed at most `gpus_per_node` (4) to a job (`Submission.lanes`, branch
`build/09b2-submission`), and `nominate_candidate` launches each arm with
`acceptance.seeds` = 10 seeds (branch `build/14-lab-tools`). Each arm is therefore 3 jobs
(4 + 4 + 2 trials) and a candidate is 6. The build allows 4 jobs in all (`jobs.total_max`,
D-020). Reserving 6 slots under a cap of 4 never fills, so the candidate waits forever;
reserving 2 lets the arms run in waves while no student job can start. The charge is not
affected.

**Needed whatever the owner chooses.** Rule 6 should reserve `ceil(k / gpus_per_node)` slots
per arm, and `nominate_candidate` should refuse with a clear error when the total exceeds
`jobs.total_max`, so the stall cannot happen silently. The owner chooses between 8 seeds
during the build (a candidate is then exactly 4 jobs), running in waves, or one multi-node job
per arm (Phase 2 work).
