---
kind: issue
area: control
status: open
opened: 2026-12-13
---

# Three narrow windows where control and the cold start or shutdown disagree

Found by the WP9c review (`research/2026-12-13_review_wp9c_control.md`, M5 to M7). None was
fixed, because each needs a design choice rather than a local change; each was reasoned from
the code, not reproduced.

1. **A crash half-way through a lab-wide pause.** `Control._stop_agents` writes
   `state/pause.json` first, then each agent's record in parallel. If `serve` dies between the
   two (the window is milliseconds, unless an agent's lock is held by a start or a wind-down of
   minutes), the cold start's `resume_all` starts every agent whose record still says
   `running`, and nothing finishes the pause: `pause.json` says the lab is paused, the usage
   rule reads nothing while it exists, and those agents run. An agent the owner brought back
   with `resume <agent>` also says `running` during a lab pause, so the cold start cannot tell
   the two apart from the records alone. Options: record the pause's target agents in
   `pause.json` and have step 12 pause them; or have `resume_all` skip `running` agents while
   `pause.json` exists, and record a per-agent resume separately.
2. **An owner command during cold-start step 12.** The control socket is up from step 11, so a
   `pause` sent while `resume_all` is starting agents can be undone by a start that follows it
   (`resume_all` read the records before). `Control.drain` now does the check and the start
   under the agent's lock; `Sessions.start_in_order` does not. Option: let `resume_all` skip an
   agent whose record changed since it was read, under the agent's lock.
3. **A command still running when `serve` stops.** Commands run in worker threads; `serve`'s
   shutdown cancels the socket task but cannot stop a thread, closes `events.jsonl` and releases
   the lock while a long `stop` (wind-down) may still write records and events. A new `serve`
   could start meanwhile. Option: keep a count of running commands and wait for them (they end
   quickly once `sessions.stopping` is set) before closing the log and releasing the lock.
