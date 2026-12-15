---
kind: issue
area: submission
status: open
opened: 2026-12-14
---

# A candidate's full evaluation needs six jobs, but the build allows four

**Found by:** the consistency-pass status review (item C-58,
`research/2026-12-14_consistency_pass_status.md`). Owner's choice: Q-PLAN-4, item C-58.
Read from the code before the two branches were joined; since the join `nominate_candidate` calls `Submission.reserve`.

**The defect.** Rule 6 and `nominate_candidate` (spec Sections 4 and 5.2) reserve "two job
slots" for a candidate: one for the challenger, one for the current best. As built, seeds are
packed at most `gpus_per_node` (4) to a job (`Submission.lanes`, branch
`build/09b2-submission`), and `nominate_candidate` launches each arm with
`acceptance.seeds` = 10 seeds (branch `build/14-lab-tools`). Each arm is therefore 3 jobs
(4 + 4 + 2 trials) and a candidate is 6. The build allows 4 jobs in all (`jobs.total_max`,
D-020). Reserving 6 slots under a cap of 4 never fills, so the candidate waits forever;
reserving 2 lets the arms run in waves while no student job can start. The charge is not
affected.

**Owner's answer (14 Dec 2026, C-58).** `acceptance.seeds` is a required setting of each lab
(spec R5-25), and the build and test labs use 4 seeds, so each arm is one job and a candidate
is the 2 reserved jobs. More seeds may be run only to test the statistics. The owner's real
project (NeurDE) needs 2 full nodes per seed, so one seed is not one GPU there.

**Still needed.** Rule 6 reserves `ceil(k / gpus_per_node)` slots per arm (done: `nominate_candidate` passes
`2 x` the number of batches of one arm to `Submission.reserve`). It should also refuse with a clear
error when the total exceeds `jobs.total_max`, so a stall cannot happen silently (not done). Seeds that
need several nodes each (one multi-node job per seed or per arm) are a template and site design for
NeurDE, not yet specified.
