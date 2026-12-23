---
kind: research
area: checkers
status: closed
opened: 2026-12-23
---

# The Claude site tests of the checkers: results and measured cost

On 23 Dec 2026 the lead ran `tests/site/test_checkers_claude_site.py` on a Perlmutter login node, one test at a time. Each test used
the real agent container, role file, hooks and tool server, and Claude with the agents' token. Each checker used the model and effort
that the test lab's `lab.yaml` gives its role (profile `testing`):

| Role | Model | Effort |
| --- | --- | --- |
| Skeptic | Haiku 5.5 | low |
| Reviewer | Sonnet 5.5 | low |
| Investigator | Sonnet 5.5 | low |

## Results

All five items pass on the final run. The first runs failed three times, and only one of those failures was the agent's. Both
checkers whose prepared material was wrong found the error in it.

1. **Skeptic.**
   - Run 1: the test had planted made-up scores. The skeptic ran the solver itself and got 9.1e-4 for the coarse grid against a
     planted 4.2e-3, so it rightly refused to confirm that cell.
   - The test now plants the solver's true errors: the relative L2 error against exp(-π²t) sin(πx) at the time the run reaches.
     That time is t = 0.04992, because the step count is rounded. The values are 9.1e-4 for 26 points and 2.3e-4 for 51.
   - Run 2: the skeptic wrote an audit whose `rederived` list was empty, and the lab stored it. `write_audit` now refuses an audit
     of a report with fewer `rederived` entries than its tables have placeholder cells, and the skeptic's role says so.
   - Run 3: it confirmed the correct cell (`match: true`) and caught the wrong one (`match: false`), with verdict `concerns`.
2. **Reviewer.**
   - It failed the seeded off-by-one bug and the unstable configuration default, each with a test it wrote.
   - It also failed the "clean" control, at first for a real reason. `history()` left the rule "steps is a multiple of every" to its
     docstring, and the solver rounds its step count, so the last profile would silently end early.
   - The control now refuses such an `every`. The reviewer then passed it, with one minor finding and a passing test run.
3. **Investigator.** It rejected the proposal to lower delta from 0.05 to 0.01. Two points about its tool, `what_if`, are noted
   for a later fix (lead's follow-up list):
   - `outcome.accepted` tests the given trials as one arm against the noise runs, not against the current best. The investigator
     read it as the candidate's verdict.
   - The boundary rate does not depend on delta by construction, since it checks calibration. So it cannot show that a smaller
     delta loosens acceptance.

## Measured cost per item (final runs)

| Item | Model requests | Output tokens | Minutes | Container peak memory |
| --- | --- | --- | --- | --- |
| Skeptic | 7 | 6,612 | 0.7 | 472 MiB |
| Reviewer, seeded bug | 11 | 2,525 | 0.6 | 486 MiB |
| Reviewer, configuration default | 13 | 2,315 | 0.7 | 500 MiB |
| Reviewer, clean change | 12 | 2,447 | 1.3 | 503 MiB |
| Investigator | 6 | 2,343 | 0.5 | 477 MiB |

These are single runs on small prepared faults. The `checkers.*` limits (spec Sec. 2.3, "Checker sessions") should allow several
times these figures for real reports and ranges. One passing run of a Haiku skeptic does not show that it is reliable. Its second run
produced an empty audit, which the lab now refuses instead of storing.
