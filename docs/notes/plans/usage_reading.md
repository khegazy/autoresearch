---
kind: plan
area: control
status: built; settled by proof S13 (D-077)
opened: 2026-12-14
---

# Reading the Claude plan's usage, revised from a measured test

## Summary

- **What was measured.** On 13 Dec 2026 the owner ran a usage test (T7 of the Frontier site
  test, kept untracked in `resources/` because it names accounts and hosts) on his own Claude
  account, a Team plan. Usage limits belong to the account, not the machine, so the result
  holds on Perlmutter. The Perlmutter site test took T7 from the documentation only.
- **What it shows.** A program can read both limits, but only through the status line of a
  running interactive session, only after that session's first reply, and the numbers change
  only when that session itself gets a reply. Between replies, the status line's timer re-runs
  the script with the old numbers.
- **What changes in the lab.**
  1. The agents' status-line script, not yet written (`hooks/status_line`), must date its
     reading by the session's last reply, not by the time the script ran.
  2. The lab's own reading, which alone may end a usage pause, may not work as built
     (`claude -p /usage`). A small session of the lab's own, nudged with a one-word message
     when a reading is needed, is the measured way. S13 decides between the two.
  3. That reading also gives each limit's reset time, which the lab can trust because it
     took the reading itself. This makes the automatic restart of Q-SEC-1, step 5, concrete.
  4. The readings are whole percentages and can lag by a point or more, which bears on the
     95% threshold (Q-CTRL-6).

## 1. The evidence

Observed by the owner on 13 Dec 2026, in an interactive session started with a settings file
whose status line was a capture script with `refreshInterval: 30`:

| Observation | Value |
| --- | --- |
| `rate_limits` before the session's first reply | absent |
| `rate_limits` after it | `five_hour: {used_percentage: 45, resets_at: <Unix seconds>}`, `seven_day: {used_percentage: 23, resets_at: ...}` |
| Agreement with `/usage` in another session | exact: `5 hour: 45% \| weekly: 23%` |
| Fields per window | only `used_percentage` (a whole number) and `resets_at` |
| Other top-level input fields | `context_window`, `cost`, `cwd`, `effort`, `exceeds_200k_tokens`, `fast_mode`, `model`, `output_style`, `scratchpad_dir`, `session_id`, `thinking`, `transcript_path`, `version`, `workspace` |
| Idle session, 16 minutes, 37 timer runs, while other sessions used the plan | every run repeated 45% / 23%, while `/usage` elsewhere rose to 46% / 24% |
| After one reply in the idle session | five-hour jumped to 47% at once; weekly stayed at 23% (unexplained) |
| `claude auth status --json` | `subscriptionType: team`; no usage fields |
| A CLI `usage` subcommand | none |

The status-line documentation lists `rate_limits` "only for claude.ai Pro, Max, and Ultra
subscribers" (<https://code.claude.com/docs/en/statusline>); this test shows a Team plan gets
it too. The same test's agent read that headless `-p` output, hook inputs, OpenTelemetry
metrics and `claude auth status` carry no usage fields (documentation, not tested). The
lab's current reading, `claude -p /usage --output-format stream-json`, rests on a different
documentation page, the Agent SDK's `usage_report`, which a `setup-token` token does not
receive (S13, Section 5).

## 2. The agents' status line (`hooks/status_line`, not yet written)

- **Input.** The JSON above on standard input. **Output file:** `~/.lab/usage.json` in the
  `control.Reading` shape: `at`, `five_hour.used_percentage`, `seven_day.used_percentage`,
  plus `resets_at` for each (ignored by the lab for agents' readings, which it never trusts
  for anything but a pause).
- **The reading's time.** `at` is the modification time of `transcript_path` (the session's
  transcript, appended at every message), not the time the script runs. The timer re-runs the
  script with old numbers, so stamping "now" would make a stale reading look fresh, and the
  lab's 30-minute age limit (`usage.max_reading_age_minutes`) would never discard it. This
  is the lead agent's design; that the transcript changes at every reply is to be checked
  in S13.
- **Before the first reply** there is no `rate_limits`; the script writes nothing.
- **What it prints** (the status line itself): the two percentages, so the owner sees them in
  an attached session.

## 3. The lab's own reading

Only a reading the lab takes itself may end a usage pause (spec Section 2.3, usage rule 2),
because agents could write a false file. Two ways, to be settled by S13:

1. **`sdk_usage` (as built):** `claude -p /usage --output-format stream-json --verbose`, run by
   `serve` outside every container. Unverified; it may return nothing (Section 1).
2. **`probe_session` (proposed):** `serve` keeps one small interactive Claude session of its
   own in a tmux window outside every container, with every tool disabled and a status line
   that writes to a file in `state/`. When it needs a reading, it sends the session a
   one-word message (`tmux send-keys`) and reads the file once the transcript shows the reply.
   Measured to work (Section 1). Cost: one short reply per reading, every 15 minutes during a
   pause only. Its login is the owner's own (C-23 (a)), or the agents' seat if one is added
   (Q-SEC-1 (b)); either way it must be a login of the account whose usage the agents spend.

`usage.lab_reading` then takes `sdk_usage`, `probe_session` or `none`, and the default becomes
whichever S13 shows to work.

## 4. Restarting without the owner

- During a usage pause, the lab's own reading every 15 minutes ends the pause once both
  limits are below `usage.pause_at` (as built).
- **New:** the lab's own reading also carries `resets_at`. If later readings fail, the lab
  restarts the agents one at a time after the latest reset time it read itself, then tries
  the reading again; it pings the owner only if no reading has worked for a day. This
  changes the rule "the lab never schedules by `resets_at`" (`control.Reading`) for the lab's
  own readings only; agents' `resets_at` stays ignored.

## 5. What S13 showed (16 Dec 2026, D-077)

1. `claude -p /usage` returns the usage with the owner's interactive login, as
   `rate_limits.limits[]` with kinds `session`, `weekly_all` and `weekly_scoped` (one model), and
   nothing with a `setup-token` token.
2. The status line in an agent container run with the token receives `rate_limits`
   (`five_hour`, `seven_day`).
3. The transcript's modification time changed with the reply and not during 40 s without one.
4. One probe-session reading worked end to end in 4 s.

So the lab reads through the probe session by default (`usage.lab_reading: probe_session`).

## Confidence

- **Sure (measured):** the input fields and their agreement with `/usage` (T7); that a
  `setup-token` token gets `rate_limits` in the status line but none from `claude -p /usage`,
  and the probe reading end to end (S13).
- **Unsure:** why the weekly figure lagged `/usage` by a point (T7); whether the weekly
  `group` will gain other kinds later. The transcript-time design is mine.
