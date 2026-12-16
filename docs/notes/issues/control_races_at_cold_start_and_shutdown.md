---
kind: issue
area: control
status: open
opened: 2026-12-13
---

# Windows where control and the cold start or shutdown disagree

Found by the WP9c review (`research/2026-12-13_review_wp9c_control.md`, M5 to M7) and the
adversarial check of 15 Dec 2026 (`research/2026-12-15_adversarial_check.md`, Section 2 bug 1
and Section 3 item 8). None was reproduced; each was reasoned from the code. Fixed since
the first version of this note: `serve`'s shutdown now ends the proxy (requests and
`on_refusal` threads) before it closes the submission and both journals, and closes the
decisions log; `Sessions.resume_all` ends the container of an agent that should not run
only under that agent's lock and after reading its record again.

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
2. **An owner command during cold-start step 12 that lands on an agent about to be started.**
   The control socket is up from step 11, so a `pause` sent while `resume_all` is starting
   agents can be undone by a start that follows it (`resume_all` read the records before).
   `Control.drain` does the check and the start under the agent's lock; `Sessions.start_in_order`
   does not. (The other half, ending the container of an agent the owner resumed, is fixed.)
   Option: let `resume_all` skip an agent whose record changed since it was read, under the
   agent's lock.
3. **A command still running when `serve` stops.** Commands run in worker threads; `serve`'s
   shutdown cancels the socket task but cannot stop a thread, closes `events.jsonl` and releases
   the lock while a long `stop` (wind-down) may still write records and events. A new `serve`
   could start meanwhile. Option: keep a count of running commands and wait for them (they end
   quickly once `sessions.stopping` is set) before closing the log and releasing the lock.
4. **A single-agent `pause <agent>` between the second read and the lock in `usage_cycle`**
   (the residual of bug 1 of the adversarial check, `Control.usage_cycle`). After the lab's
   own usage reading, the unpause reads the records and `pause.json` a second time and then
   takes the lock that writes them. An owner's `pause <agent>` that lands in those few
   microseconds can still be queued again (the report's reasoning, not reproduced);
   `drain` re-reads the record under the agent's lock and drops an agent whose pause is held
   or that the pause called off, which may already stop the start; that was not checked for
   this window. Closing the window itself needs the agent's lock around the second read and
   the queueing, but `drain` takes the control lock and the agent's lock in the opposite
   order, so the two orders must first be made the same.
