---
kind: issue
area: submission
status: open
opened: 2026-12-13
---

# Gate 3's fetch runs under the lab's one lock and can stall the lab for minutes

Found by the review of package 9b (`docs/notes/research/2026-12-13_review_wp9b.md`, L4).
Reasoned, not measured.

Every tool call runs under the lab's lock (`lab_tools.run_locked`), and `submit_trial` runs
gate 3 (`git_fetch.fetch_commit`) inside it. The bundle container may take `timeout_s` = 300 s,
and the `podman-hpc rm` after a timeout has no time limit; each `lab_git` call may take up to
600 s. While one student's fetch runs, every other tool call and the step loop
(`Submission.step`: following jobs, approvals, holds, launches) wait. A student whose clone is
large or slow to bundle (a confused agent can do this) delays everyone's trials. The event
loop itself is not blocked (the work is in a worker thread), and no cap or budget is at risk:
the lock only makes the lab slower.

**Proposed fix:** run the bundle container (step 1 of `fetch_commit`, which writes only
`fetch/<agent>/`) before taking the lock, after gates 1 and 2, and take the lock for the
import, the tree check, the pushes and the remaining gates. The order of gates is unchanged.
Give the `podman-hpc rm` a timeout. Spec Section 9 ("every write serialized") allows this,
because the bundle step writes no lab file.

Delete this note when the fetch's container step runs outside the lock.

**Ruling of the lead agent (13 Dec 2026):** the fetch container step runs outside the lock (it
writes only `fetch/<agent>/`); the import and pushes stay serialized. WP9b part 2, item 14.
