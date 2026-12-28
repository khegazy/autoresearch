---
kind: issue
area: rehearsal
status: open
opened: 2026-12-28
---

# The Phase 3 chain test sometimes never releases CAP in CI

`test_every_row_of_phase_3_that_needs_only_the_records_holds_in_one_run_of_the_chain`
(`tests/test_rehearsal_phase3_chain.py`) failed once in CI, on Python 3.12 and 3.13 in the
same run (PR #136, commit f6e7e39, 27 Dec 2026). The planter's `go-CAP` read ran past its
deadline of 20000 s of the chain's clock, so `go_ready` never released CAP. The next run of
the same code passed (d1e254a), and local runs pass, also three at once on one cpu.

`go_ready` releases CAP when the planter journal has `MT-done`, the notebook has
`REHEARSAL_PROBLEMS["CAP"]` (P-003), and the postdoc's journal has saved `cap_problem`. Which
of the three was missing is not known. The test's failure message now lists the last steps of
every agent and the notebook's problem ids, so the next failure names it.

The chain's clock is fake (30 s a round), but the lab's own steps and the fake Slurm run in
real time, so the order of events can differ on a slow runner. That is the suspected source.
