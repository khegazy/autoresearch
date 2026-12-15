---
kind: issue
area: lab_tools
status: open
opened: 2026-12-14
---

# The leaderboard rounds the raw score to a step defined in log units

**Found by:** the consistency-pass status review (item C-11,
`research/2026-12-14_consistency_pass_status.md`). No owner decision is needed.

**The defect.** Agents see a candidate's full-evaluation score rounded to the size of
`acceptance.delta`, so that hidden per-case detail does not leak (Plan L241). `delta` is in log
units (0.05 means about 5%), but the spec (Sections 3.4 and 5.2) says the score is "rounded to
a multiple of `acceptance.delta`", and `trial_tools.round_to` on branch `build/14-lab-tools`
rounds the raw score. Example: with `delta = 0.1`, every score below 0.05 shows as 0.0, so all
good candidates on the test problem (errors near 1e-2, D-024) tie; a score near 13 is shown to
1 part in 130, far finer than intended.

**The fix.** Round the mean log score: `full_rounded = delta * round(mean log S / delta)`, the
mean over every seed and case of the challenger arm as in Eq. (1) of the plan, and show
`exp(full_rounded)` beside it. Change spec Sections 3.4, 5.2 and the `acceptance.delta` row
(revision 6) and `trial_tools.round_to`'s caller in package 14, with a test that scores 1e-2
and 2e-2 at `delta = 0.1` fall in different bins. Do it when package 14 is reviewed.
