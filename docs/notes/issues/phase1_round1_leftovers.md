---
kind: issue
area: phase1
status: open
opened: 2026-12-15
---

# What Phase 1's first round left open

Found by the coding tracks and their adversarial reviews of 15 Dec 2026 (D-066). None blocks the
test lab's first start.

1. **`students.count` has no default.** Spec 2.3 says "int 1..8, default 2". A `lab.yaml` without
   a `students` section creates no cast and logs a warning. Following the spec changes about 27
   container assertions in `tests/test_lab_manager.py`, whose labs rely on having no cast, and
   `count` cannot be 0. The test lab sets the key, so it is not affected.
2. **The charge of a job cancelled as it starts.** `cancel_unpaired` reads the experiment's state
   from the_lab.api and leaves a running job alone. A job that starts between that read and the
   cancel is cancelled, its trials run again under the same ids, and the cancelled attempt's
   `sacct` time is not charged. A ledger per attempt would be needed.
3. **Not verified on the real server:** that the_lab.api's experiment status `running` means the
   job runs in Slurm (taken from the fakes and from `follow`), and whether `scancel` of a job that
   has just ended exits non-zero (patch 15 would then answer 502 once).
4. **A job sent back for a Slurm limit** under a reservation is cancelled and resubmitted with
   only the back-off of D-014 as pacing; it has no count.
5. **`clean_after_crash`** recognises the lab's orphaned reader children by parent process 1, so
   it misses them under a subreaper, and there is a small window between reading `/proc` and the
   kill in which a reused process id could be hit.
6. **An agent can acknowledge news it was not yet told,** up to what the lab would tell it now,
   and so skip its own news. It cannot learn anything from this.
7. **The stand-in's folder has no size limit:** it is excluded from the folder watchdog, because
   it has no clone and no agent home in the usual place.
8. **`add_agent`** waits 60 s for the lab lock and, unlike a reload, is still applied if the wait
   times out (it is documented as repeatable).
9. **The settings form rewrites `lab.yaml` without its comments** (`yaml.safe_dump`). A kill
   after its commit and before the reload leaves committed settings with no `config_reload` entry.
10. **The console has not been opened in a real browser,** the relay's new refusals have not been
    tried against a real tmux pane, and the stand-in's container has been tested only through its
    argument list.
11. **The verdict release grid** restarts at each day's `digest.time` when the interval does not
    divide a day. The spec's wording ("every this many minutes from `digest.time`") also allows a
    continuous grid.
12. **Hidden-case copy under the lab lock** (`issues/long_waits_under_the_lab_lock.md`) is
    unchanged.

## Added by round 2 (sessions part 2, images, wall proofs)

13. **A retired student that is idle may never see the wind-down request.** The request arrives
    as a message through the_lab.api, and an idle session does not look. It would then wait the
    whole grace period and be ended. Waking it for the request (the nudge) would close this. Not
    verified with a real Claude session.
14. **Replacements run one at a time** (`_replace_lock`), so a long wind-down delays your `replace`
    command and other retirements by up to the wind-down timeout each.
15. **A graceful shutdown of `serve` during a wind-down** cuts the wait short and ends the agent.
    A kill of `serve` is handled: the pending wind-down is kept in the lab's state and finished at
    the next start.
16. **What becomes of a replaced student's trials, requests and questions** was owner question
    Q-FLOW-2; decided and built (D-073).
17. **The "idle" rule of the wake-up** (the Stop hook allowed a stop, no transcript write since,
    300 s of quiet) is reasoning. Whether Claude Code writes its transcript while idle, or stays
    quiet for 5 minutes in the middle of a turn, needs the supervised session.
18. **Not run:** `autoresearch self-check` as one command; an image referenced by digest on a
    compute node; the wall-proof row for a package that shadows a protected module, since the
    refusal was added.
19. **A message prefix is not proof of its sender** (found while the role pages were written,
    15 Dec). The role files tell an agent that a message starting with `[lab]` is from the lab
    manager, and the console prefixes `[professor]` or `[stand-in]`. No proxy rule refuses an
    agent's own message that starts with one of these prefixes, so one agent could imitate the lab
    manager or the professor to another. The sender id that the_lab.api records is still correct.
    Proposed fix (not built): the proxy refuses an agent message whose text starts with `[lab]`,
    `[professor]` or `[stand-in]`, with a test.
20. **The role files promise more number checks than the code has.** `typed_digits` refuses typed
    numbers only in a report's table cells and in the digest commentary; verdict reasons, report
    summaries and messages are free text. Either the role files or the checks should change.
21. **The stand-in's outbound network is as open as the other agents'**, and this repository is
    public, so a stand-in could read the design pages (reasoning from the network settings, not
    tested). Its materials are built without the known fix; the network is not closed.
