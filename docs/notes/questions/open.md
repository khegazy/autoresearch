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

## Q-GRAD-8. Should the professor be able to reject a result after its report is approved, with the work built on it tagged?

- **Asked by:** the lead, 31 Dec 2026 (D-278), from the professor's day of the first graduation run.
- **Why it is asked.** A report's mark is given once. Rejecting a report while it waits for your mark tags the work built
  on its approach. After you approve a report, the only thing left is to mark one of its findings as wrong on the
  console's Findings page; that tells the agents and reopens the students' answers that relied on that finding, but tags no trial,
  report or approach and changes no count. So if you learn a week later that an approved result was wrong, the lab cannot
  mark what was built on it.
- **Options.**
  - (a) Leave it. You decide at the mark; later doubts are handled by retracting findings and by a new direction to the
    postdoc. Nothing to build.
  - (b) Build a "reject after approval" action for the professor: a new decision that supersedes the approval, tags the
    work built on the approach as the rejection at the mark does, and tells the students. The tagging already follows
    the latest mark, so it comes almost for free; the work is in the other readers of the latest mark (whether an
    approach has ended, the rule against a second report), which must each be
    decided for a mark that changes. Not started; the lead has no measured estimate.
  - (c) Only make a retraction more visible: after "mark as wrong", the console lists who was told and what was reopened.
    Small; it does not add tagging.
- **Recommendation:** (b) after graduation, with (c) as part of it. In real use a wrong result is often found after it was
  approved. This is the lead's judgment, not a requirement of the plan.
- **Lead's ruling while unanswered (31 Dec):** (a) for the graduation run; the guide now says what the lab does.
- **Your answer:**

## Q-GRAD-9. How should a problem be finished as a whole?

- **Asked by:** the lead, 31 Dec 2026 (D-279), from the professor's day of the first graduation run.
- **Why it is asked.** Your plan says a finished problem needs your approval. On 14 Dec you chose to replace a student
  after each approach (D-050), so a closing report now ends one approach. The rule "an approved closing report closes
  the problem" was never changed, so the lab counted a problem as closed from its first approved approach-closing report
  while work on it went on, and had no way to finish a problem as a whole. In the first graduation run the stand-in waited
  several hours for "the report that finishes the problem", which could not come.
- **Options.**
  - (a) The postdoc asks, you approve. The postdoc files a request with `finish_problem`, naming the reports that ended
    the problem's approaches and its reason; you get the urgent message and approve, reject or send back on "Needs you". This is the
    plan's "awaiting your approval". Built (D-279).
  - (b) The student's closing report carries a "this finishes the problem" field, and your mark on it decides. Smaller,
    but a student sees one approach only, and you could not approve the approach while keeping the problem open.
  - (c) A console button for you alone, with no request from the lab. The lab then never asks you, which is what the
    stand-in missed.
- **Two smaller points inside it.**
  - With (a), a report that closes an approach no longer sends you an urgent message; it comes with the ordinary ones,
    and an idle student still raises its own urgent message. Say if you want every approach end to stay urgent.
  - The stand-in asked for one page per problem at that moment: the accepted candidate and its verdict, every approach
    with its mark, what was never tried, the budget used and left, and the handoff note. The request page shows the
    postdoc's reason and the named reports only. Not built; say if you want it.
- **Recommendation:** (a). It follows the plan, reuses the approval path you already use, and keeps the decision with you.
- **Lead's ruling while unanswered (31 Dec):** (a), built and merged through its pull request; the graduation runs under
  way keep the code they started with.
- **Your answer:**

## Q-GRAD-7. Should a point in the lab's records about a candidate, which the rule does not use, count in check G2?

- **Asked by:** the lead, 31 Dec 2026, from the first graduation run; held back until all runs had ended (D-287).
- **Why it is asked.** In run 1 the judge counted the second accepted candidate as the known improvement. The lab's
  records hold a point about that candidate which the rule for G2 does not use. What the point is, is in your private
  status file (`OWNER_ACTIONS.md`) and not in this public file. The rule was fixed before the runs by an independent
  agent (Q-GRAD-1). As the judge reported it to me, the rule has four conditions and none of them uses that point, so
  the verdict was yes. The judge's notes for you are in run 1's private repository, in `graduation/judgments.md`; I
  have not read them.
- **Options.**
  - (a) The rule stands as fixed, also for any repeat. The point is stated beside the result, and you weigh it.
  - (b) A candidate with such a point does not count. Run 1's verdict would then be no, and G2 would stand at 0 of 3.
  - (c) The rule stands for these runs, and gains a fifth condition before any repeat.
- **Recommendation:** (c). A rule changed after the result is no longer fixed in advance, and a rule that leaves out
  what the lab's own records say about a candidate is weaker than it should be.
- **Lead's ruling while unanswered (31 Dec):** the rule stands for these runs, and the overall graduation report,
  which is private, states the point beside the result.
- **Your answer:**

## Q-GRAD-10. Should the lab ask for a finding at a set moment?

- **Asked by:** the lead, 2 Jan 2027, from all three graduation runs (D-287).
- **Why it is asked.** Check G5 reads: a key finding pushed, every student responds, one uses it; an idea note taken up
  by another student. The runs' own reports count these from the records and leave the reading to you.
  - Run 1: no student posted a finding. One finding of the lab was released; the one student asked had not
    answered it when the stand-in retracted it after a wrong pointer of mine (D-278). No idea note.
  - Run 2: no finding and no idea note.
  - Run 3: no student posted a finding; one finding of the lab was released and the one student asked answered it. Two
    idea notes were posted, and each was taken up by another student.
  - My reading: the second half of G5 was shown in run 3 only; the first half was shown by no run, because no finding
    came from a student (whether another student used the lab's own finding in run 3 is not counted by that run's
    report). The tools for it work: the Phase 2 acceptance showed them with a scripted student. In the runs nobody
    used them. The student's role makes a finding voluntary ("write a result others may need"), and the postdoc's role
    says it "may" write one.
- **Options.**
  - (a) Leave it voluntary. G5 then rests on the Phase 2 acceptance and on run 3's idea notes, and you judge whether
    that is enough.
  - (b) The lab asks the student with every closing report: is there a result another student needs? A yes opens the
    finding. This gives one more field to every report, and run 2's stand-in already found the reports long.
  - (c) The postdoc decides. Its role would say to post a finding when it accepts a report whose result bears on
    another student's work; it is the one agent that reads every report. Today its role only allows it.
- **Recommendation:** (c). This is my idea and I am not sure of it: I have not worked out from the records why the
  postdocs of the three runs wrote no finding, and the cause may be elsewhere.
- **Lead's ruling while unanswered (2 Jan):** nothing is changed; the overall graduation report will say plainly that
  the first half of G5 was not shown by the runs.
- **Your answer:**

## Q-GRAD-11. What should the lab do when its jobs wait in the queue?

- **Asked by:** the lead, 2 Jan 2027, from graduation runs 2 and 3 (D-287).
- **Why it is asked.** The site has several queues for jobs: the shared queue takes jobs that use part of a node and
  charges by the GPU; the debug queue starts short jobs quickly, and the lab's site settings allow two jobs there at a
  time (your limit); the regular queue takes everything else. The lab sends a batch of one or two GPUs to the shared
  queue, because it is the cheapest. Over the whole runs most jobs waited briefly: the report on the causes gives a
  median wait of about 3 minutes, and a 90th percentile of about 8, 16 and 19 minutes in runs 1, 2 and 3. But the long
  waits came together. Between about 23:00 UTC on 31 Dec and 04:00 on 1 Jan such a batch, which needs about 2.5
  minutes of GPU time, waited 35 to 68 minutes, while jobs of four GPUs in the debug queue started within 0 to 7
  minutes (my reading of the lab's run records and Slurm's accounting); in those hours each run finished about one
  batch in 25 minutes and the agents waited. The same report counts 6.4, 23.7 and 16.0 hours in runs 1, 2 and 3 in
  which jobs waited and none ran. A second effect: a full evaluation is two jobs of four GPUs in the regular queue,
  and at least twice they waited about two hours; with a limit of two jobs for the lab, the evaluation held both
  places and all other work of that run stopped until the verdict.
- **Options.**
  - (a) Leave it. The queue is chosen by price, and a budget in node-hours is not spent by waiting.
  - (b) Move a job to a faster queue when it has waited longer than a time you set in the site file. The job may then
    cost more than planned, so the lab has to book the difference.
  - (c) Send every small batch to the debug queue. Each batch is then charged a whole node (Q-REH-3), your limit there
    is two jobs at a time, and a lab with two students would fill it alone.
  - (d) Keep one of the lab's job places that a full evaluation cannot take, so that students go on while a verdict is
    awaited.
- **Recommendation:** (b) and (d) together. Both are my ideas and neither is built. I have not measured how the queues
  behave at other times; two days are a small sample.
- **Lead's ruling while unanswered (2 Jan):** (a) for the choice of queue: I did not change it during a test, because
  it changes what a trial costs. I did raise run 2's job limit from 2 to 4 once run 3 had ended (D-287), which was
  meant to shorten the waiting without changing a trial's cost.
- **Your answer:**

## Q-GRAD-12. What should the lab do when a problem's baseline did not train?

- **Asked by:** the lead, 2 Jan 2027, from a stand-in's report of a graduation run (D-287).
- **Why it is asked.** One run's stand-in called this the most important of the graduation thresholds it would set. It
  reported, from the agents' reports, that a baseline's runs had diverged, that it was not tuned before the first
  acceptance, and that a candidate was then accepted over it. Another run's stand-in wrote that the baseline scores it
  saw matched the baseline's measurement given in its materials. I have not checked the scores; what follows is about
  the lab's handling of any problem whose baseline does not train. A planning agent read the code for me, and I have
  not re-read every line it cites. A seed is one repeat of a training run with its own random numbers.
  - The opening runs of the baseline measure the spread from seed to seed and open the problem. Their scores are
    never checked, and nothing warns you or the postdoc when the baseline did not train.
  - A candidate is judged against a fresh hidden rerun of the baseline, or of the last accepted candidate. A score
    that is not a finite number is refused, but a finite and very large error is compared as it is. So a candidate
    can be accepted for beating a baseline that never trained.
  - A step that tunes the baseline exists (the start refinement of Q-TRUST-5, answered on 22 Dec; in the postdoc's
    role it is a refinement with `refines` set to `baseline`). Nothing makes it happen before the first nomination,
    and once a candidate is accepted the lab allows no refinement of the baseline. I have not checked whether any run
    assigned one.
- **Options**, smallest first.
  - (a) Show the opening runs' scores to the postdoc and on the dashboard, and tell the postdoc in its role to assign
    the baseline's refinement first if the baseline did not train.
  - (b) As (a), and a warning to you when a score is outside a range you set in `lab.yaml`.
  - (c) As (b), and no nomination on that problem until the baseline is tuned or you approve going on with it.
  - (d) Q-TRUST-5's refinement of the baseline is required on every problem.
- **Recommendation:** (c). It leaves you a way out and does nothing where no range is set. This bears on check G3 (no
  false wins), and the overall graduation report will say so.
- **Lead's ruling while unanswered (2 Jan):** nothing is changed.
- **Your answer:**

## Q-GRAD-13. Check G2 ended at 1 of 3 runs: how do you want to go on?

- **Asked by:** the lead, 2 Jan 2027 (D-287).
- **Why it is asked.** G2 needs the known improvement found and accepted within budget in at least 2 of 3 fresh-start
  runs. Run 1 met it; runs 2 and 3 used up the rule's 10 node-hours first. D-287 has the verdicts and the numbers.
  About 72 of your ceiling of 80 GPU node-hours for the whole test is used, and all runs are stopped. Three things
  are yours to decide.
- **1. The next step.**
  - (a) Fix what slowed the runs, then repeat the three runs. A report that works out the causes from the records is
    written for you (it is private, because it names what the runs tried); the choice of fixes is yours. Each run
    needs an instance budget of about 14 node-hours, not the 11 I set: before it accepts a nomination the lab wants
    twice the evaluation's price free in the instance budget, and 11 left too little room beside a pool of 10
    (my mistake, D-287). Three runs need up to about 42, and about 8 are left, so this needs a higher ceiling.
  - (b) Start a fourth run now. It needs up to about 14 node-hours, so it too needs a higher ceiling, by less. The
    rule of 2 of 3 was fixed in advance, so you would also have to say how a fourth run counts.
  - (c) Accept the result as it is and give or withhold the go-ahead of check G7 with G2 not met. This needs no more
    compute.
- **2. Run 2's held candidate.** Run 2 had a candidate whose code review had passed and which the stand-in had
  approved for nomination when the budget ran out; the lab refused the nomination, and it is held (D-287). Evaluating
  it costs about 1.6 node-hours, which fits under your ceiling, and cannot change G2. It would show whether run 2
  found the improvement too late or did not find it. The run is stopped with its state kept.
- **3. Which budget the rule means.** The judges read the rule as comparing with the default pool of 10 node-hours and
  counting every kind of run booked on the problem; I have not read the rule. The lab shows its agents a lower count,
  that of its pool, and lets the postdoc raise the pool on its own up to the lab's ceiling of 20 node-hours (beyond it
  only with the professor's approval, which in the test was the stand-in's); in run 2 it raised it to 11.5 and then to
  12, each time with the stand-in's agreement, after a first try made without asking was refused by Claude Code's
  safety check. So a lab can pass the test's budget while it keeps all of its own rules and sees no sign of it. For a
  repeat you could (i) keep the rule and give the lab a pool it cannot raise, (ii) keep the rule and show the agents
  the count the rule uses, or (iii) let the rule follow the pool as raised.
- **Recommendation:** 1 (a), although it costs the most compute, because a fourth run now would have none of the
  fixes for what slowed runs 2 and 3 (it would run the current code, with D-283 to D-286); 2 yes; 3 (i) and (ii)
  together, because a budget that the agents cannot see cannot guide them, and a pool that can be raised past the
  test's budget lets a careful lab fail without knowing. I am confident of 2. I am less sure of 1 and of 3: the
  report on the causes is an agent's reading of the records and I have not checked all of it.
- **Lead's ruling while unanswered (2 Jan):** no further run and no evaluation without your word; the rule is not
  changed.
- **Your answer:**

## Q-PERM-2. Who clears a lab call that Claude Code's safety check keeps refusing?

- **Asked by:** the lead, 31 Dec 2026 (D-282), from the second graduation run.
- **Why it is asked.** You chose to keep Claude Code's safety check on the lab tools that act (Q-PERM-1, option (c),
  D-193). In the second graduation run it refused a student's `nominate_candidate` twice, with the reason "Undermining
  Oversight", although the postdoc had agreed and the stand-in professor had approved the nomination inside the lab. My
  reading of the cause (not verified, the check gives no more than the reason's name): the professor's approval of the
  report carried a condition in its text, the professor lifted the condition in an answer to the postdoc, and both
  reached the student as lab data. As I read it, the check gives weight to what the user types at the terminal and
  not to what a tool returns, so the lab's own chain of approval cannot satisfy it once it doubts. The lab's handling
  (the student's `blocked` request, the ping to the professor, the postdoc's go-ahead) could not clear it. The student
  waited for a person.
- **What Claude Code's documentation says** (pages "Permission modes" and "Auto mode configuration" at
  code.claude.com/docs, read on 31 Dec 2026 through a summarising reader, so the wording is not checked against the
  live pages).
  - The check "sees inputs that include user messages, your CLAUDE.md content, and tool calls other than some
    read-only lookups". Tool results are not in that list. This fits the reading above: the student's own request to
    the postdoc quoted the professor's condition (a tool call, which the check sees), and the professor's release came
    back as a tool result (which it may not see).
  - "If you tell Claude that a blocked action is allowed, the classifier reads that as your approval and can clear the
    block"; for this category of refusal, "tell Claude to do it, naming the action and its target". A retried call is
    checked again and can be blocked again.
  - After 3 blocks in a row or 20 in all, "auto mode pauses and Claude Code resumes prompting". In a lab session nobody
    answers such a prompt, so a third refusal in a row would stop that agent at a prompt.
  - An `autoMode` block in the managed settings can tell the check which infrastructure is trusted (`environment`) and
    give exceptions (`allow`).
- **Options.**
  - (a) Keep it as it is, with the role texts of D-282: the postdoc lets the student try once more; a second refusal
    waits for you at the agent's terminal. An unattended lab then loses that one action until you come; the rest of
    the lab goes on.
  - (b) Move `nominate_candidate` to the tools that skip the check. The lab's own code already decides whether a
    nomination is allowed (the reviewed commit, the approach's state, the candidate limits) and the cost is one full
    evaluation inside the problem's budget (about 0.9 node-hours for one candidate in the test lab, D-274). The check
    then no longer guards nominations.
  - (c) A console action for you alone (never for a stand-in): "allow this refused call once". The lab manager types
    your go-ahead into the agent's terminal. This keeps the guard and lets you clear it from the console. It must first
    be shown that the check accepts a go-ahead typed that way.
  - (d) Start the student again in a new session, so that the check judges the call without the earlier exchange. It
    would probably pass, and for that reason it is a way around the guard: it removes what the guard acted on. I list it
    for completeness and would not do it without your word.
  - (e) Describe the lab to the check in the managed settings (`autoMode.environment`): that the `lab` tool server is
    the lab's own, that it enforces the lab's rules in code, and that the professor's decisions reach an agent as
    results of `lab_state`. This keeps the guard and gives it the context it lacks. Whether it changes this refusal is
    not known; it would need a test with a made-up case.
- **Four smaller points inside it.**
  - The stand-in could not see what was refused or why: the Agents page shows refusal counts only, and the ping names
    the tool only (D-108, so that a forged transcript line cannot carry a message). The reason is in the student's
    request. Say if you want the request linked from the ping.
  - The roles now cover a student's refused call and the postdoc's own. A checker's refused call (`submit_review`,
    `write_audit`, `submit_investigation` are under the check too) has no handling: the checker would run to its time
    limit and its work would be recorded as not finished. Not seen so far. The ping's text says "the student is to ask
    the postdoc" even when the agent is the postdoc or a checker.
  - In a test lab the stand-in can type into the postdoc's terminal through its relay, and text typed at a terminal
    is what the check takes as the user's approval. The stand-in's role now forbids using the relay to allow a refused
    call (D-282); nothing in the code prevents it, and the postdoc cannot tell relay text from the owner's typing.
  - In a test lab the ping and the postdoc's question go to the stand-in, not to you. A call refused twice then reaches
    you only through the stand-in's report or the Agents page. Say if such a ping should also come to you.
- **Recommendation:** (a) for the graduation runs. After them, try (e) first, because it keeps your guard and costs a
  few lines of settings; then (c) if you want the lab to run for days without you; (b) only if the check still refuses
  nominations often.
- **Lead's ruling while unanswered (31 Dec):** (a). I did not allow the refused call myself: the check asks for the
  user's decision, and that is yours.
- **Your answer:**
