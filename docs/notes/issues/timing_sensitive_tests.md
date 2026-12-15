---
kind: issue
area: tests
status: open
opened: 2026-12-14
---

# Two tests fail now and then under load

Neither failure touched the code being changed; both pass when run again.

1. `tests/proxy/test_proxy_adversarial.py::test_idle_connections_beyond_the_cap_are_closed_and_others_still_served`
   failed in CI on Python 3.12 for PR #19 (run 49483429025, 15 Dec 2026), whose newest
   commit changed only notes; it passed on Python 3.13 in the same run and in PR #20's run,
   which holds the same code. Only the job's annotation was readable here (no `gh`).
2. `tests/test_lab_manager.py::test_a_crash_with_agents_running_ends_and_resumes_them`
   failed once in a 13-minute local run of five suites together (14 Dec 2026), then passed
   five times out of five alone.

**Likely cause (not confirmed):** both wait on real time (idle timers, process death and
restart) with fixed limits, which a loaded machine or runner can exceed.

**To do:** read each test's waits and replace fixed sleeps or deadlines with polling up to a
generous limit, so the tests stay strict about what happens but not about how fast.
