---
kind: issue
area: control
status: open
opened: 2026-12-14
---

# The lab's own usage reading may never work with the planned Claude token

**Found by:** the consistency-pass status review (item C-23,
`research/2026-12-14_consistency_pass_status.md`). Owner's choice: Q-PLAN-4, item C-23.

**The defect.** Only the lab's own usage reading, or the owner's `resume`, may lift a usage
pause (spec Section 2.3). `control.sdk_usage_reading` takes that reading with
`claude -p /usage`, passing the lab's token as `CLAUDE_CODE_OAUTH_TOKEN`. Claude Code's Agent
SDK reference says the usage report is attached only when the credential "shows a known plan
type or carries the `user:profile` scope", and that "a `claude setup-token` token passed as
`CLAUDE_CODE_OAUTH_TOKEN` doesn't qualify by default, because it carries only the
`user:inference` scope" (<https://code.claude.com/docs/en/agent-sdk/typescript>,
`SDKAssistantMessage`; quoted from a summary of the page, not yet checked verbatim). The
planned token is such a token (Q-SEC-1). If so, every usage pause would wait for the owner.

**A second, smaller defect.** The code recognises a meter as the five-hour window only if its
`kind` contains "five" or "5" (`control.py`, `sdk_usage_reading`), and its test uses the
invented kinds `five_hour` and `seven_day`. The review reports that the same SDK page names
the kinds "such as `session`, `weekly_all`, or `weekly_scoped`"; a second fetch of the page
could not confirm these names. Fix them from the first real reading (proof S13), not from
memory: `session` would be the five-hour window, `weekly_all` the weekly one, and
`weekly_scoped` (one model only) ignored.

**New evidence (owner's Frontier test T7, 13 Dec 2026; account-level, so it holds here).** The
status line of an interactive session with the owner's login receives
`rate_limits.five_hour` and `.seven_day` (`used_percentage`, a whole number, and `resets_at`),
so the meter names are `five_hour` and `seven_day`, which `sdk_usage_reading` already accepts.
The same test's agent read that headless `-p` output has no usage fields (documentation, not
run). A measured alternative, a small session of the lab's own nudged by a one-word
message, is designed in `plans/usage_reading.md`.

**What would settle it.** Proof S13 with the real token: does the status line receive
`rate_limits`, and does `claude -p /usage` return a usage report? Then the owner's choice in
Q-PLAN-4 (his own login for the reading, a separate seat, or no lab reading).
