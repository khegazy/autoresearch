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

## Q-GRAD-1. Who fixes "the error that counts as having found the improvement", and who judges check G2?

- **Asked by:** the lead, at the start of graduation, 30 Dec 2026 (D-272).
- **Why it is asked.** The plan says the stand-in professor writes four thresholds into the private repository before the
  graduation run. Three existed. The fourth, the error that counts as having found the known improvement, was written nowhere.
  It rests on the hidden measurement of the known improvement, which neither the stand-in (Q-TEST-1) nor the lead may see, and no
  code decides G2: the graduation report counts acceptances and says "owner to judge".
- **Options.**
  - (a) An independent agent, not the lead, fixes the threshold from the private measurements before the runs start, by a rule it
    writes down; after each run a second independent agent compares the run's accepted candidate with it and reports only "yes" or
    "no" and the budget used. This is how the hidden cases were chosen (D-161).
  - (b) You set the number yourself and judge each run from the hidden page of your console.
  - (c) The stand-in sets it. It would then hold a hidden number while it types into the postdoc.
- **Recommendation:** (a); you can read the file and overrule it before the first run ends.
- **Lead's ruling while unanswered (30 Dec):** (a). The file is `graduation/thresholds.yaml` in the test lab's private repository,
  committed on 30 Dec at about 01:25 UTC, before any graduation run existed. The agent found no earlier bound for the known improvement
  and chose its own rule; it says it is unsure because the measured spread rests on three seeds.
- **Your answer:**

## Q-GRAD-2. Your 50 node-hour ceiling for the test is nearly used: may the graduation runs go beyond it?

- **Asked by:** the lead, 30 Dec 2026 (D-272). **This one holds up the second and third graduation runs.**
- **Why it is asked.** You set the test's total at 50 GPU node-hours (Q-PLAN-5, 14 Dec: "The test total gpu node hours is
  50"). The test lab's runs have been charged about 40.9 node-hours (the sum of Slurm's accounting over all its runs, read on
  30 Dec at 02:20 UTC). The boundary test of check G3 needs about 2.2 more. That leaves about 6 node-hours for three
  discovery runs, each of which is a new lab instance with its own budget gate and, by the criterion, a pool of 10 node-hours.
- **Options.**
  - (a) Raise the ceiling for graduation. The upper bound is 12 node-hours a run (the pool and the lab's own checks), 36 for
    three runs, so a total of about 80. The likely use is far lower: the old lab's first problem reached its first accepted
    candidate with about 1.3 node-hours of student trials.
  - (b) Keep 50. The first run gets what is left, about 6 node-hours; the second and third cannot run, and check G2 ("at
    least 2 of 3 runs") cannot be decided.
  - (c) Keep 50 and give each run about 2 node-hours. This changes the criterion's budget.
- **Recommendation:** (a).
- **Lead's ruling while unanswered (30 Dec):** (b) until you answer. The first run starts with what is left as its project
  budget, so nothing is charged beyond 50; the second and third wait for your answer.
- **Update, 30 Dec 12:10 UTC (D-274).** You asked why graduation would pass 50 and how the hours were used. The old test lab
  used 43.1 node-hours on 21 problems before and beside graduation (students' trials 22.0, full evaluations of candidates 13.1,
  noise runs 3.8, the boundary test 2.2, reruns and planted checks 1.9); the first graduation run has used 4.7. One training
  run holds one GPU for about 2.5 minutes. A further option came out of that:
  - (d) Cap every graduation run at 6 node-hours: about 61 in total. This is now my recommendation instead of (a).
  - (e) First build and measure GPU sharing for the test problem (several trials on one GPU), then run the second and third
    runs at a fraction of the cost. It delays graduation and makes those runs differ from the first.
  The first run is paused since 12:05 UTC at 4.7 of its 6 node-hours, because of Q-GRAD-6.
- **Your answer:**

## Q-GRAD-3. Is a new lab instance with two students, no scripted student and no GitHub the right "fresh start"?

- **Asked by:** the lead, 30 Dec 2026 (D-272).
- **Why it is asked.** Check G2 asks for three independent runs "from a fresh start". The test lab's notebook holds 21 problems,
  its postdoc has a kept session and its own memory notes, and the stand-in has read all of it, so a new problem in that lab is
  not independent of the earlier ones.
- **Options.**
  - (a) A new instance for each run: an empty notebook, library and state, new agents, and a project repository that holds only
    the baseline. The private settings, the hidden case set and the thresholds are the same in all three. Two students; the
    scripted student of the acceptance runs is left out, because one of its planted items is close to the known answer; no GitHub
    pull requests, so the three runs need no three base branches.
  - (b) As (a), with pull requests on GitHub against one base branch per run.
  - (c) A new problem in the existing lab (not independent).
- **Recommendation:** (a).
- **Lead's ruling while unanswered (30 Dec):** (a). The runs go one after another. A run ends when its G2 outcome is settled or its
  budget or its seven days end; the professor's day (G6) is held in the first run after its outcome is settled.
- **Your answer:**

## Q-GRAD-4. Which student requests may wait for the postdoc's next batch?

- **Asked by:** the lead, 30 Dec 2026 (D-273).
- **Why it is asked.** From phase 3 the postdoc reads "ordinary" student requests in batches, at most once in
  `communication.postdoc_batch_minutes` (60 by default; Plan L428, D-268). The first graduation run was the first live use. One
  student sent a `blocked` request at 03:33 UTC and the other an `early_kill` request at 03:49; both then waited, nothing ran, and
  the lab sat idle until the lab's own idle notice fired at 04:19 and the stand-in passed it on. The postdoc answered both at 04:20.
  The first request waited 47 minutes and the second 31.
- **Options.**
  - (a) `blocked` and `early_kill` wake the postdoc at once; `problem_change`, `early_success`, `overlap` and `refinement` stay
    batched.
  - (b) As (a), and `early_success` also wakes it at once. It has the same fields as `early_kill`; no wait on one has been seen.
  - (c) Keep all six batched and lower the setting (15 minutes, say) in each lab's file.
  - (d) No batching (`postdoc_batch_minutes: 0`).
- **Recommendation:** (a). It follows what was seen and keeps the batching for the requests that block no one.
- **Lead's ruling while unanswered (30 Dec):** (a), built in D-273. The first graduation run keeps the code it started with; the
  change goes live before the second run.
- **Your answer:**

## Q-GRAD-5. Does the boundary test's reading from 4000 comparisons decide check G3?

- **Asked by:** the lead, 30 Dec 2026 (D-273).
- **Why it is asked.** Check G3 passes when the share accepted at the boundary "matches the stated rate to about one point". The
  first reading, from the plan's "about 400 comparisons", was 0.0100 against the stated 0.0304: fewer false wins than stated, and
  not within one point. I looked into it because the same summary's resamples disagreed with it. With 400 comparisons the share
  has a chance error of 0.85 points, so that number of comparisons cannot decide "about one point". From the same 200 baseline
  runs, 4000 comparisons give 0.0280, 20000 give 0.0271 and 80000 give 0.0256, all within one point. I changed the summary to 4000 comparisons
  after seeing the first reading, which is why you are asked.
- **Options.**
  - (a) The reading from 4000 comparisons decides: G3 is met (0.0280 against 0.0304).
  - (b) The first reading stands: G3 is not met by the letter, although the rule accepts fewer false wins than it states.
  - (c) A second, independent pool of 200 baseline runs (about 2 node-hours) and both pools read with 4000 comparisons.
- **Recommendation:** (a). The pool and the acceptance rule are unchanged; more comparisons from the same runs measure the same
  rate with less chance error.
- **Lead's ruling while unanswered (30 Dec):** (a). Both readings are in D-273; the graduation report's G3 row gives the number of
  comparisons and says "owner to judge", and it cannot show the first reading, because the summary file was written again.
- **Your answer:**

## Q-GRAD-6. Do the build's own site tests count under your 50 node-hour ceiling?

- **Asked by:** the lead, 30 Dec 2026 (D-274). **This one holds the first graduation run, which is paused.**
- **Why it is asked.** Your answer of 14 Dec was "The test total gpu node hours is 50", to a question about "the test's total",
  which fixed the test lab's budgets and the graduation run's length. I counted the test lab and the graduation instances under
  it: 47.8 node-hours on 30 Dec at 12:10 UTC. The build's site tests (the machinery proofs, which run as a separate instance)
  used another 2.7 node-hours on the same allocation, which I had not counted. With them the total is 50.5.
- **Options.**
  - (a) They do not count: the ceiling is for the test lab and graduation. The first run may use the 1.3 node-hours left of its 6.
  - (b) They count: the ceiling is reached, and the first run stays stopped unless you raise the ceiling (Q-GRAD-2).
- **Recommendation:** (a), by the wording of the question you answered; but it is your allocation.
- **Lead's ruling while unanswered (30 Dec):** (b) in effect: the first run's agents are stopped and nothing more is charged
  until you answer. The run keeps its state and resumes where it was.
- **Your answer:**
