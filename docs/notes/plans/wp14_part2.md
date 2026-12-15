---
kind: plan
area: lab-tools
status: open
opened: 2026-12-14
---

# Work package 14, part 2: what the lab tools do not do yet

Part 1 (`docs/design/lab_tools.qmd`) builds the transport additions, the trial tools, `lab_state`,
the three hooks, the Phase 1 flow tools and the security events. This note lists what is left, in
the order I would build it, each with where it hooks in.

1. **The writer of the acceptance verdict.** The leaderboard and the hooks show a verdict only once an
   `acceptance` decision exists. Scoring glue (item 1 of `wp9b_part2.md`) must run the acceptance rule on the
   hidden results and write that decision.
2. **Events the console must emit.** `question.answered` and `approval.decided`, each with `data.agent`, so
   that the PostToolUse hook can tell the agent. Only `report.marked` is emitted today.
3. **Stop gate: resume with a message.** After the stop gate is exhausted (`agent.stop_gate_exhausted`),
   package 9c's session code should resume the agent with a message. The hook side is done.
4. **Digest scheduler and `digest_due`.** Nothing yet creates digests on a timer for
   `write_digest_commentary` to comment on.
5. **Rule 6, last sentence** (cancel the accepted job of a candidate's pair when the other one fails or goes
   back to `pending`) is item 2 of `wp9b_part2.md`; `nominate_candidate` already calls `reserve` and
   `add_batch(..., reservation=...)`.
6. **Rule parts that belong to Phase 2 and 3:** request allowances and word limits, held requests, the
   round cap and extension, the audit requirement in `record_verdict`, the `affects_others` meeting,
   key-finding and compact content, finding questions, the unseen-refinement cap, the professor's share,
   and problem edit and `direction_change`.
7. **Phase 2 and 3 tools** (`write_memo`, `request_professor_meeting`, finding tools and the rest of the
   Section 5.2 rows whose "From" is 2 or 3).
8. **Text rules for the other proxy fields.** `Messenger` checks `text` and `title`; a tool that starts
   to post `tldr`, `summary` or `conclusion` passes them through the same `Proxy.text_rules` call.
9. **The sentence rule for numbers in words.** `typed_digits` cannot refuse "zero point nine". If that
    matters, the check belongs in the report review of Phase 2 (a reviewer reads the table against the
    placeholders).
