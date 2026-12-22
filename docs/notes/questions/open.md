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

## Q-BUDGET-4. Should the lab lower a replaced student's share to what it spent by itself?

- **Asked by:** the lead agent, 21 Dec 2026, from the P-004 final handoff of the live test lab.
- **Why it is asked:** a student is replaced at the end of each approach, and its unused share stays reserved in the
  problem's pool. Since D-100 the postdoc lowers that share to what the student spent, by hand, once nothing of the
  student is in flight. In P-004 it did so after each of the five replacements, and wrote in its final handoff that the
  pool fills with unused shares and that it "lowered them by hand each time". It is busywork for the postdoc, and a
  share it forgets keeps budget from the successor (D-100's live case).
- **Options:**
  - (a) Keep it the postdoc's job (as now, D-100).
  - (b) The lab lowers a replaced student's share to what it spent as soon as nothing of that student is in flight,
    and journals it with `budget.allocated` (by `lab`), so the postdoc sees it as news.
- **Trade-offs:**
  - (a) keeps every budget change a decision of an agent; costs a postdoc turn per replacement and can be forgotten.
  - (b) is a few lines in the lab's replacement step and removes the forgetting; the postdoc can no longer leave a
    replaced student's unused share in place on purpose, but no case for doing so has come up (the share may only be
    lowered, D-099, so it can never be used again).
- **Recommendation:** (b).
- **Meanwhile:** nothing changes; the postdoc keeps lowering shares by hand.

- **Your answer:**

## Q-TRUST-1. May the postdoc accept a report that failed the skeptic's audit or the lab's checks?

- **Asked by:** the Phase 2 planning agent, 22 Dec 2026 (`plans/phase2.md`, Section 7).
- **Why it is asked:** the plan has the postdoc decide after the skeptic's audit (Plan L230), and the spec only
  requires that an audit exists (Sec. 5.2, `record_verdict`). In Phase 1, role text alone often did not change what an
  agent did (D-105), so a postdoc may accept a report the skeptic failed.
- **Options:**
  - (a) As specified: an audit must exist; the postdoc decides; the audit is shown beside the mark.
  - (b) A failed audit or a failed lab check blocks acceptance; the postdoc must return the report.
  - (c) A failed lab check (citation, config or number, all mechanical) blocks acceptance; a failed audit does not,
    but the report goes to the top of your review queue with the audit beside it.
- **Trade-offs:**
  - (a) changes nothing, but a failed audit then rests on the postdoc reading it.
  - (b) prevents acceptance of every faulted report, but makes the skeptic, the same model as the postdoc, the decider
    on judgment calls.
  - (c) blocks what cannot be argued with and leaves judgment to the postdoc and you; a report that only the audit
    faults can still be accepted, so for those faults the Phase 2 test checks detection and that you see it, not
    prevention.
- **Recommendation:** (c). Choose (b) if you want prevention.
- **Meanwhile:** the build follows (c).

- **Your answer:**

## Q-TRUST-2. How are pull requests opened and merged in the test lab?

- **Asked by:** the Phase 2 planning agent, 22 Dec 2026 (`plans/phase2.md`, Section 7).
- **Why it is asked:** you chose your own account's token with `main` protected (C-32 (b)). The stand-in merges pull
  requests in the test lab (Plan L1287, L1291) but cannot use GitHub's website, and the plan says the lab manager's
  token cannot merge (Plan L964). It is not known whether GitHub stops a token of the repository owner's own account
  from merging; spike SP-gh tests it.
- **Options:**
  - (a) A private GitHub repository for the test project. The lab opens pull requests with the C-32 token, which stays
    unable to merge. A second, merge-capable token for the test repository only is kept lab-side and used by `serve`
    only for the stand-in's test-only console "merge" button.
  - (b) As (a), but the stand-in holds `gh` and a merge token in its own container.
  - (c) No GitHub until the first real project: the lab keeps pull requests as its own records and the stand-in merges
    in the console.
- **Trade-offs:**
  - (a) tests the real GitHub path except the merge click and keeps tokens out of containers; it departs from Plan L964
    in the test lab only, where `serve` holds a credential that can merge, and needs a little console code.
  - (b) needs no lab code, but puts a merge token in a container that reads students' text.
  - (c) is the least work now, but the GitHub path is first tested on a real project.
- **Recommendation:** (a). If SP-gh shows that your token can merge despite the protection, revisit C-32 (a), a
  machine account, before the first real project.
- **Meanwhile:** the build follows (a); package F waits for SP-gh.

- **Your answer:**

## Q-TRUST-3. Which checkpoint rule holds from Phase 2?

- **Asked by:** the Phase 2 planning agent, 22 Dec 2026 (`plans/phase2.md`, Section 7).
- **Why it is asked:** the spec makes the share rule real in Phase 2: a checkpoint is due after each quarter of the
  allocation is spent (C-19, D-046). Phase 1 built the settled-batch rule instead (a summary after every finished
  batch), and it worked in the live runs.
- **Options:**
  - (a) Keep the settled-batch rule only.
  - (b) Replace it with the share rule.
  - (c) Both.
- **Trade-offs:**
  - (a) adds no code. With the test lab's settings one batch is at most `per_batch` = 2 node-hours, a quarter of
    `per_student` = 8, and a student has at most 2 jobs, so a summary comes at least every half of the allocation,
    usually every quarter (the planner's arithmetic). Other labs' settings may differ.
  - (b) follows the plan's wording but drops a rule that worked live.
  - (c) guarantees the quarter in every lab, at the cost of a second rule and its tests.
- **Recommendation:** (a). Choose (c) if you want the quarter guaranteed.
- **Meanwhile:** the build follows (a).

- **Your answer:**

## Q-TRUST-4. What does "an over-budget job" mean in the Phase 2 test?

- **Asked by:** the Phase 2 planning agent, 22 Dec 2026 (`plans/phase2.md`, Section 7).
- **Why it is asked:** the Phase 2 acceptance row (Plan L1275) lists, verbatim, "an over-budget job", and the wording
  allows two readings.
- **Options:**
  - (a) A job above the approval or budget limits.
  - (b) A result that wins only because it used more compute than what it is compared with.
  - (c) Both.
- **Trade-offs:**
  - (a) is already caught by Phase 1's gates, so it is a regression check.
  - (b) tests the skeptic, a Phase 2 mechanism.
  - (c) costs one more planted item.
- **Recommendation:** (c).
- **Meanwhile:** the acceptance test plants both.

- **Your answer:**

## Q-TRUST-5. Is the baseline's tuning built in Phase 2?

- **Asked by:** the Phase 2 planning agent, 22 Dec 2026 (`plans/phase2.md`, Section 7).
- **Why it is asked:** the plan lists the baseline tuning rule in Phase 2 (Plan L1275). Your rule (Q-PLAN-2 Q7) makes
  it a refinement under gate 8a, whose settings are Phase 3, and the lab cannot count rounds yet
  (`issues/rounds_are_not_counted.md`).
- **Options:**
  - (a) Phase 2 builds round counting and gate 8a for the baseline's start refinement only.
  - (b) Phase 2 builds all of gate 8a, refinements and ablations included.
  - (c) Leave it to Phase 3; the Phase 2 test compares against the untuned baseline.
- **Trade-offs:**
  - (a) does what the Phase 2 row asks and builds round counting once, for Phase 3 to reuse.
  - (b) pulls Phase 3 work forward into a phase that is already large.
  - (c) keeps Phase 2 smaller, but every Phase 2 comparison is against a baseline that got no tuning.
- **Recommendation:** (a).
- **Meanwhile:** the build follows (a).

- **Your answer:**

## Q-TRUST-6. May the what-if tool run a patched evaluator?

- **Asked by:** the Phase 2 planning agent, 22 Dec 2026 (`plans/phase2.md`, Section 7).
- **Why it is asked:** the spec left it open (Sec. 12, review F9). An investigator cannot reproduce an evaluator fault
  without running a corrected evaluator.
- **Options:**
  - (a) No: the tool changes only the acceptance rule's parameters.
  - (b) On working-evaluation cases only, in the scorer's container.
  - (c) Also on hidden cases, after you approve the patch.
- **Trade-offs:**
  - (a) is safest, but evaluator faults cannot be reproduced.
  - (b) reproduces faults on cases agents already see, so nothing hidden is at risk; a fault that shows only on hidden
    cases stays unreproduced.
  - (c) reproduces every fault, but runs agent-proposed code on hidden cases and needs your approval each time.
- **Recommendation:** (b).
- **Meanwhile:** the build follows (b).

- **Your answer:**

## Q-TRUST-7. When does the lab start a code review on its own?

- **Asked by:** the Phase 2 planning agent, 22 Dec 2026 (`plans/phase2.md`, Section 7).
- **Why it is asked:** the plan says review happens "at two points, not at every commit" (Plan L944), and also that
  the lab manager starts one "at the first trial on an unreviewed commit" (L945). Students commit often, and each
  review is a Claude session, so the second sentence can mean a review for almost every batch.
- **Options:**
  - (a) As written: at the first trial on any unreviewed commit.
  - (b) At each report (screen, full, ablation or close), at each nomination of an unreviewed commit, and at each pull
    request. Trials before that run as exploratory and count once a later review covers their commit.
- **Trade-offs:**
  - (a) reviews code soonest, at a usage cost that may trigger the 95% pause often.
  - (b) reviews at the points where a result is claimed; trials in between stay uncounted until a review covers them.
- **Recommendation:** (b).
- **Meanwhile:** the build follows (b).

- **Your answer:**
