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

## Review of 15 Dec 2026: left for later

An adversarial review of the lab tools found the defects fixed in the commits of that day. The items below were
judged real but not worth fixing now, or need a decision from the owner.

Typed numbers outside table cells are not refused. The specification requires the rule only for table cells
(and the digest commentary), so a report's `claim`, `summary`, `body` and the keys of a table may hold a typed
number. Refusing every digit there would also refuse prose such as "ten seeds" or "100 steps".

Seed reruns in `TrialTools.step` skip the budget check and the reservation, and the pool count (charged at the
reserved size) rises by one run for every rerun. A student who watches `lab_state` or `read_rules` can therefore
see the pool counter move when a hidden seed failed, which is a timing signal about a hidden run. The fix is to
charge a rerun to the reservation of its candidate, or to leave it out of the agent view; the owner should choose.

The order of writes in `open_request` and in `write_approach_note` is not safe against a failure in between.
`open_request` posts the thread before it writes the request record, so a failure in between leaves a thread
with no request. `write_approach_note` opens the request first and writes the approach record last, so a
failure in between leaves a request and a thread that name an approach with no record, and the next note reuses
the same `A-` id. Writing the records first and posting afterwards, or a write-ahead entry in the journal,
would remove both cases.

`TrialTools.current_best` reads the verdict of a candidate from the candidate record, before the verdict is
released to agents. No tool returns it today, so no agent can see it, but a later tool that shows the current
best must read the released decision instead.

The Stop gate does not build the holds of Phase 1 that the specification lists: a requested budget extension, a
usage pause and a held queue. Its count of blocks in a row lives in memory, so a restart of `serve` resets it.

The proxy's event loop calls `lab_threads()`, which reads the notebook's requests and questions with blocking
file reads when its cache is cold, so the first call after a start can stall every proxied request for the length
of those reads. The cache should be filled in a worker thread at start.

With `evaluation.verdict_release_minutes` null (the owner's chosen default), the slots of a candidate are freed
when its hidden jobs end, which reveals when they finished. That is the same information the owner chose to
release when a candidate completes.
