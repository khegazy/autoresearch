---
kind: research
area: control
status: done
opened: 2026-12-13
---

# Adversarial review of work package 9c (lab manager control)

Reviewed: `build/09b-submission..build/09c-control` (7 commits), with a fresh context, against
`CLAUDE.md`, `docs/design/control.qmd` and the interface specification (Sections 2.3, 4, 7, 8, 9).
Code level of the fixes: research-grade. Each fix has a test that failed on the code before it
(mutation-checked as noted); every finding marked "reasoned" was not reproduced.

## Summary

Four high findings, all fixed: a lab pause that came while a `resume` was starting agents was
undone by the starts still to come; the merged `serve` started the usage and watchdog loop before
cold-start step 12, so the watchdog and `resume_all` both started every agent that had died with
the lab manager; and a lab-wide `pause`, `stop` or `resume` silently ended a `security` or
`usage_dispute` pause, which the specification lets only `resume <agent>` end (and, from the
automated security review, `drain` could still end such a pause that landed after queueing). Five medium
findings are fixed and three narrow races are left in an issue file.

## High

- **H1. A pause during a resume is undone (fixed, c9eb2a0).** `Control.drain` took the due agents
  off the queue, then started them one at a time with only a state check (`paused` or `stopped`)
  outside the agent's lock. Scenario: the owner runs `resume`; while the postdoc starts, the owner
  (or the usage rule) pauses the lab; the pause records every agent `paused` with a new reason;
  `drain` then starts the postdoc and every later agent, because `paused` is a state it starts.
  The lab is "paused" with every agent running. Fix: `_stop_agents` removes the agents from
  `_starting` too, and `drain` checks membership and state and starts under the agent's lock (as
  `Sessions.revive` does). Test: `test_a_lab_pause_during_a_resume_wins_over_the_starts_still_to_come`.
- **H2. Every agent that died with the lab manager is started twice at the cold start (fixed,
  4fedcdb).** The merge put `control.run` at step 11; its first cycle runs at once, while step 12's
  `resume_all` starts agents in a thread. The watchdog takes an agent whose record says `running`
  and whose pane is dead for a crash, starts it and emits `agent.died`; `resume_all` then ends that
  container and starts it again. Each cold start after a node loss also counts one death toward the
  crash loop, so three such restarts in six hours stop the agent as `crash_loop`. Reasoned from the
  code; the test checks the order directly. Fix: the loop starts after step 13 (the control socket
  stays at step 11, as Section 9 says). Test:
  `test_the_watchdog_and_the_usage_rule_start_only_after_the_agents_are_resumed`.
- **H3. Lab-wide commands end a security or dispute pause (fixed, c9eb2a0).** Spec Section 7 (C-29):
  "`resume [<agent>]` (for one agent it also clears a usage dispute or a security pause of that
  agent)"; Section 6 and Section 2.3 rule 4 say the owner clears them with `resume <agent>`. The
  code re-paused every paused agent on a lab-wide `pause` (overwriting `security` with
  `owner_pause`) and restarted every paused agent on a lab-wide `resume`. An agent paused after
  repeated attack refusals came back with the next routine `pause`/`resume`. Fix: a constant
  `HELD = ("security", "usage_dispute")` that lab-wide commands leave alone. Test:
  `test_a_pause_only_resume_agent_ends_survives_a_lab_pause_stop_and_resume`.

- **H4. A held pause that lands after the agent was queued is undone (fixed, b556c35; raised by
  the automated security review of c9eb2a0).** `resume` and `usage_cycle` queue agents from
  records read earlier; `drain` then checked only that the record still said `paused` or
  `stopped`. Package 14's refusal monitor pauses an agent with `Sessions.stop(reason="security")`
  directly, which does not touch `Control`'s queue, so a security or dispute pause that landed
  while the agent waited (for memory, or for its stagger slot) was ended by the next `drain`.
  Fix: `drain` is now the one place that decides whether an agent may start again. Under the
  agent's lock it reads the record and skips a `HELD` pause unless the owner's `resume <agent>`
  ended that very pause (`resume` records the pause's `stopped_at`). The lab-wide `resume` no
  longer filters `HELD` agents itself. Tests:
  `test_a_held_pause_that_lands_after_the_agent_was_queued_is_not_undone` (fails on c9eb2a0) and
  `test_the_owners_resume_of_a_held_agent_that_waits_for_memory_still_starts_it` (a guard that
  the owner's own resume still works). A new held pause within the same second as the owner's
  resume would share its `stopped_at` (records keep whole seconds); I judged that window
  negligible and did not test it.

## Medium

- **M1. A usage pause takes over an owner's pause of one agent (fixed, c9eb2a0).** The usage pause
  re-paused agents the owner had paused, giving them the reason `usage`, so the usage unpause
  restarted them. Fix: a usage pause pauses running agents only. Test:
  `test_a_usage_pause_and_its_end_leave_an_agent_the_owner_paused_alone`.
- **M2. A dispute of an agent the owner stopped or replaced never ends the usage pause (fixed,
  c9eb2a0).** The dispute called `Sessions.stop(agent, state="paused")`, which raises for a
  `stopped` or `replaced` record; the cycle logged the error every 15 minutes and `pause.json`
  stayed, so the whole lab stayed paused until the owner resumed it. Fix: the dispute pauses the
  agent only if it is still paused; the dispute event is raised either way. Test:
  `test_a_dispute_of_an_agent_the_owner_stopped_or_replaced_still_ends_the_usage_pause`.
- **M3. `usage.reading_missing` right after every unpause (fixed, c9eb2a0).** The time of the last
  fresh reading survived the pause, and readings older than the unpause are ignored, so the first
  cycle after an unpause or the owner's `resume` raised an urgent ping although no agent had
  replied yet. The specification exempts the time before the first reading after a start
  (Section 2.3, `max_reading_age_minutes`); the fix treats an unpause the same way. Test:
  `test_no_missing_reading_alert_right_after_the_lab_comes_back` (both the owner's resume and the
  lab's own unpause).
- **M4. A failed task stops the clean-up of `serve` (fixed, 4fedcdb).** The wait raised a failed
  task's error with `task.result()`; the `finally` block then awaited the same task with only
  `CancelledError` suppressed, so the error was raised again and the rest of the clean-up (backups,
  proxy, servers, lock release) was skipped. This applied to the control socket (new) and the
  proxy task (from 9a). Test: `test_a_control_socket_that_cannot_be_served_still_releases_the_lock`.
- **M5. `reload` reports success for changes it ignores (fixed, 4fedcdb).** `reload_config` compared
  `LabYaml` and `SiteYaml`, whose `extra="ignore"` drops every key they do not name, so a change of
  `budget`, `templates` or the site's `account` (read by `Submission` at start) was answered
  "reloaded" and never applied. It now compares the files as `serve` read them. Test:
  `test_reload_refuses_a_change_of_a_key_the_lab_manager_model_does_not_name`.
- **M6. A crash half-way through a lab-wide pause leaves agents running under `pause.json` (not
  fixed; issue `control_races_at_cold_start_and_shutdown.md`, item 1).** Reasoned.
- **M7. An owner command during cold-start step 12 can be undone by `resume_all` (not fixed; same
  issue, item 2).** Reasoned.
- **M8. A command thread can outlive `serve` (not fixed; same issue, item 3).** Reasoned.

## Low

- **L1. The crash-loop count survived the stop (fixed, c9eb2a0).** After the owner resumed a
  `crash_loop` agent, its first death stopped it again (four deaths in the window). Test:
  `test_an_agent_the_owner_resumes_after_a_crash_loop_is_counted_afresh`.
- **L2. The fetch container used the start-time image after a `reload` (fixed, 4fedcdb, no
  dedicated test).** It now reads `sessions.agents.image`, as the agent containers do. A second
  `loop = asyncio.get_running_loop()` that shadowed the first was removed.
- **L3. A failed socket of a replaced student stops `serve` (not fixed; issue
  `added_agent_socket_failure_stops_serve.md`).** The current test asserts this behaviour, so it
  is a design choice I disagree with rather than an oversight.
- **L4. Test hygiene (fixed, 7508ffd).** `test_a_reader_that_hangs...` called `monkeypatch.undo()`,
  which also undid the autouse fixture; it now uses `monkeypatch.context()`.
- **L5. The third death restarts the agent and then stops it (not fixed).** `revive` starts the
  agent before the watchdog counts the death, so a crash-looping agent gets one needless start.
  Harmless apart from the cost of one start.
- **L6. The watchdog can wait on an agent's lock for a whole wind-down (not fixed).** If a `stop`
  starts after the watchdog read the records, `revive` waits for the stop's grace
  (`stop_grace_minutes`), and the usage rule waits with it, because both run in one cycle.
- **L7. A lab-wide `resume` restarts `crash_loop` agents (not changed; unsure).** The specification
  does not say; the design page says "the owner resumes it". I left it, since the owner chose the
  moment.

## Checked and found sound

The cgroup walk (`max`, a missing `memory.max`, an unreadable one, a `0::/` root entry, cgroup v1
without a `0::` line, a `..` in the path); `lab_name` and `LAB_NAME` (no `--` in a lab name, tmux
exact `=` targets); `interrupted_restore` and `start`'s refusal; the control socket's 0600 mode
inside the 0700 folder and its error shapes; the usage thresholds and ages against Section 2.3;
`queue_held` in `Submission.promote`.

## Confidence

- **Sure:** H1, H3, H4, M1 to M5 and L1 (each reproduced by a test that failed before the fix and
  passes after it; the tests were also run against the reverted code where noted in the report).
- **Fairly sure:** H2's effect on a real lab. The test proves the order; that the race produces a
  double start was reasoned from the code and the fakes' timing, not observed.
- **Unsure:** whether the specification means a lab-wide `resume` to keep `crash_loop` agents
  down (L7), and whether the owner wants a replaced student's socket failure to stop the lab (L3).

## Connections

- `docs/design/control.qmd` (updated for H2 and H3), `docs/notes/issues/` (the two new issues).
- Package 14 wires the refusal monitor's `pause(agent, reason="security")`; H3's fix is what keeps
  that pause in force.
