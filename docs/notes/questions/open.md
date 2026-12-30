---
kind: questions
area: build
status: living
opened: 2026-12-13
---

# Open questions for the owner

Each question has an id, the agent that asked, the explanation, the options and a
recommendation. Work does not wait: until you answer, the build follows the
recommendation or works on something else. Answer inline under **Your answer**; answered
questions move to `answered.md`. Ids are `Q-<area>-<n>`, so questions from different agents
never collide.

## Q-P3-6. Is away mode part of the Phase 3 acceptance?

- **Asked by:** the lead, from the Phase 3 plan (`docs/notes/plans/phase3.md`, Sec. 7), 27 Dec 2026.
- **Why it is asked.** Away mode is in Phase 3's "Builds" column (Plan L1276) but not in its acceptance row. A row for
  it (P3-AW) costs about an hour of the live run.
- **Options.** (a) Build it and test it with row P3-AW. (b) Build it and test it in the rehearsal only. (c) Defer it
  with Section 3.
- **Recommendation:** (a). The owner will use away mode on his first real project, and one hour now is cheap.
- **Lead's ruling while unanswered (27 Dec):** yes, away mode is tested live, about one hour, since it is cheap and is part of G6.
- **Your answer:**

## Q-PG-1. Should a problem's stopped day clock have an upper limit?

- **Asked by:** the lead, from the review of the waiting-problems package (D-266), 29 Dec 2026.
- **Why it is asked.** While a problem waits on another (`set_waiting`), its day clock stops (R5-23). Nothing limits how long. A
  postdoc could keep a problem's days from running out by keeping a wait in place.
- **Options.** (a) Leave it: every wait is a `waiting` decision you see, and the digest lists each waiting problem. (b) The lab asks
  the postdoc to review a wait every N days it lasts. (c) The waited time that counts is capped, for example at the pool's own days.
- **Recommendation:** (a) now, (b) if a real project shows waits that last.
- **Lead's ruling while unanswered (29 Dec):** (a).
- **Your answer:**

## Q-PG-2. Is "reorder priorities" the right reading: your order of the open ideas, as advice to the postdoc?

- **Asked by:** the lead, when building the deferred console items (D-269), 29 Dec 2026.
- **Why it is asked.** The plan's Home page lets the professor "reorder priorities" (C-67, item 9), but no record had a priority and
  the spec defined none. The lead built: "move up" and "move down" beside each open idea on Home; the order is one decision of kind
  `priority`; the postdoc sees it in its lab state and is told when it changes; nothing is refused because of it.
- **Options.** (a) Keep it as advice. (b) Make it binding: the postdoc may not give work on a lower idea while a higher one has none.
  (c) Order problems, not ideas.
- **Recommendation:** (a). The postdoc is told to say why when it departs from your order, and you see that in its messages.
- **Lead's ruling while unanswered (29 Dec):** (a).
- **Your answer:**

## Q-PG-3. May the postdoc propose a move while the student's report still waits for your mark?

- **Asked by:** the lead, when joining moves with waiting problems (D-265), 29 Dec 2026.
- **Why it is asked.** R5-29 says a student may move "between approaches". A student between approaches writes its handoff note and is
  replaced within seconds (D-049), so a proposal made after the end would reach a student that is already leaving, and your
  exception (a student that moves to a problem its own waits on keeps its session, Q-PLAN-10 (c)) could never apply. The lead
  therefore allows the proposal once a report of the approach waits for your mark. The student can accept only after the approach
  has ended, and it answers before it writes its note.
- **Options.** (a) Keep this. (b) Propose only after the end; the lab then holds the replacement for a time you set, in case a
  proposal comes.
- **Recommendation:** (a). It needs no waiting time and changes nothing for a student that is not asked to move.
- **Lead's ruling while unanswered (29 Dec):** (a).
- **Your answer:**

## Q-PG-4. What limits a candidate that is judged on another problem?

- **Asked by:** the lead, from the review of the cross-problem refund (D-267), 29 Dec 2026.
- **Why it is asked.** A student may have its candidate judged on another problem its intent addresses (R5-24); each such judging
  uses that problem's full evaluations and pool. The review showed one student could use them up. The lead set: one such
  nomination for each approach on each other problem (a candidate the lab could not judge does not count, and two of those end it);
  and the refunds of one approach together never exceed what it spent. Your answer Q-PLAN-7 (a) also asks for the postdoc's
  agreement before such a nomination; that step is not built, and the postdoc hears of it at the refund.
- **Options.** (a) Keep the limit of one and build no agreement step. (b) Add the postdoc's agreement as a request the student files
  first. (c) Another limit that you name.
- **Recommendation:** (b) after graduation, if cross-problem candidates turn out to be used; (a) until then.
- **Lead's ruling while unanswered (29 Dec):** (a).
- **Your answer:**

## Q-PG-5. Should a new title for your direction need your approval in every tool?

- **Asked by:** the lead, from the review of the postdoc's writing tools (D-268), 29 Dec 2026.
- **Why it is asked.** When the postdoc writes a new direction in its own words, the lab asks you before the title and goal of your
  current direction change. The older tool `amend_item` changes the title of your direction at once (it asks only for the goal and
  the other fields that were protected from the start). The two paths differ.
- **Options.** (a) Leave it: a title is a label, and the goal is protected in both. (b) Protect the title in `amend_item` too.
- **Recommendation:** (b); it is one entry in the list of protected fields. Not done unasked, because it changes a rule you set (R-APPROVE).
- **Lead's ruling while unanswered (29 Dec):** (a), unchanged behaviour.
- **Your answer:**

## Q-PG-6. When every trial of a queued job is cancelled, should the lab cancel the job itself?

- **Asked by:** the lead, from the follow-ups of live testing (D-270, item 3; D-256), 29 Dec 2026.
- **Why it is asked.** If a student cancels every trial of a job that Slurm has accepted but not started, the job's whole
  reservation stays counted until the job has run, which can be hours in the queue (D-256). The lab does not use the Slurm job id
  for this today, although the job interface already returns it.
- **Options.** The costs below are the builder's reading of the job interface, not measured.
  - (a) The lab cancels the queued job through the job interface, so the reservation is released at once. Cost: if the job starts
    between the lab's check and the cancel, the cancel drops that job's accounting, so a hard budget could under-count by seconds
    of node time; a failed cancel can only be reported.
  - (b) The lab prices such a job at what an empty job can cost, still not final. Cost: a chosen constant inside a hard budget.
  - (c) Leave it as D-256 has it: the reservation stays counted until the job has run.
- **Recommendation:** (a), after graduation, with the under-count bounded by a test against the real scheduler.
- **Lead's ruling while unanswered (29 Dec):** (c). It over-counts for a time and never under-counts.
- **Your answer:**
