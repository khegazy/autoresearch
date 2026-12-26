---
kind: issue
area: lab-manager
status: open
opened: 2026-12-15
---

# Tool calls can wait a long time for the lab lock

Found by the adversarial check of 15 Dec 2026 (`research/2026-12-15_adversarial_check.md`,
Section 3, item 6). It is not a deadlock.

- `run_steps` holds the lab lock across `Submission.step`. Inside it, a stalled read waits up to
  30 s (`rread.READ_TIMEOUT_S`), a the_lab.api call up to 60 s, and a notebook git command up to
  600 s. Every agent's tool call waits for that time.
- `cancel_trial` reads files under the lock (already listed in `plans/wp9b_part2.md`).
- `submit_report` composes the configuration of its trials under the lock when a template names `config` (D-211): one `rread` child, each distinct (commit, config, overrides) composed once, with its own deadline `min(30, 10 + 0.5 * items)` s (about 0.13 s an item when idle, several times that under load), then `config_unread`. If that is measured as too slow, move it to a `prepare` step as `submit_trial` has (`submission.py`, `Submission.submit_trial`).
- `nominate_candidate` copies the hidden case folder under the lock (`trial_tools.py`, marked
  `EXTENSION(Track A)`), so the call's length also grows with the hidden cases.

**Fix options.** Lower the notebook git timeout; move reads and copies before the lock is taken;
or answer a tool call at once and apply it at the next step.

The same wait can hold back an agent's `wound_down`, whose answer to a stop is due within `stop_grace_minutes`. It only sets an event and needs no lock, so it could be served outside the lock (not done: the long waits above are the cause to remove).
