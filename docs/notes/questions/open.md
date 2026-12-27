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

## Q-P3-1. What does "finished within 1.5 days" mean?

- **Asked by:** the lead, from the Phase 3 plan (`docs/notes/plans/phase3.md`, Sec. 7), 27 Dec 2026.
- **Why it is asked.** Graduation needs three fresh-start runs and a professor's day after Phases 3 and 4 pass (Plan
  L1329-1335), so it cannot end by 28 Dec 23:00.
- **Options.**
  - (a) Phases 3 and 4 accepted, the graduation harness built and the boundary test run by the deadline; graduation
    runs after, about 31 Dec.
  - (b) A shortened graduation by the deadline: one discovery run instead of three, and a professor's day of about
    six hours. This changes the owner's criteria, and Phases 3 and 4 would have to pass about a day before the
    deadline, which the schedule of Section 5 does not allow.
  - (c) Move the deadline so that the plan's graduation fits as written.
- **Recommendation:** (a). It keeps the owner's graduation criteria and loses about two days.
- **Your answer:**

## Q-P3-2. What is "the spending cap" in the Phase 3 test?

- **Asked by:** the lead, from the Phase 3 plan (`docs/notes/plans/phase3.md`, Sec. 7), 27 Dec 2026.
- **The wording** (Plan L1276): "The spending cap stops an unseen refinement."
- **Why it is asked.** The plan's cap counted all unseen refinements, renewed by a digest read (Plan L291). The owner
  then defined refinement as tuning an accepted approach, capped at 20% of the pool and 3 rounds, with no renewal
  (D-039, D-051), and removed every cap on unseen new work (D-053).
- **Options.**
  - (a) The cap is gate 8a's `refinement.budget_share`, for every refinement. The test plants a refinement that runs
    into it.
  - (b) Restore a cumulative cap on unseen refinements that only a digest read resets, beside gate 8a. This reverses
    part of D-053 and adds a gate and about 2 builder hours.
  - (c) Both (a) and (b).
- **Recommendation:** (a). It follows the owner's later answers, and it is already built for the baseline.
- **Your answer:**

## Q-P3-3. Which Phase 3 and 4 items wait until after graduation?

- **Asked by:** the lead, from the Phase 3 plan (`docs/notes/plans/phase3.md`, Sec. 7), 27 Dec 2026.
- **Why it is asked.** The items of Section 3 are in the plan's Phase 3 and 4 "Builds" column but in no acceptance
  test or graduation check.
- **Options.** (a) Defer the list of Section 3. (b) Build them all now, about 12 to 16 builder hours more, which moves
  the live acceptance run past the deadline. (c) Defer a subset the owner names.
- **Recommendation:** (a).
- **Your answer:**

## Q-P3-4. May the live test lab pause while the build runs with four builders?

- **Asked by:** the lead, from the Phase 3 plan (`docs/notes/plans/phase3.md`, Sec. 7), 27 Dec 2026.
- **Why it is asked.** The owner's rule (Q-ENV-4) allows one build subagent while a live lab test runs, because the
  login node's memory is shared. Four builders and a reviewer need the memory the live lab's agents use.
- **Options.**
  - (a) Pause the live test lab's agents (the owner's `pause` command; jobs finish) during build rounds 0 to 4, and
    resume them for the acceptance run.
  - (b) Keep the live lab running and build with one subagent: about three times longer, so Phases 3 and 4 end about
    30 Dec.
  - (c) Run builders on a compute node instead of the login node (not tried; it changes how agents reach GitHub and
    the repository, and charges the allocation).
- **Recommendation:** (a). Phase 2 has passed, so the live lab has nothing left to show until Phase 3 code exists.
- **Lead's ruling while unanswered (27 Dec):** the live lab keeps running, because it is idle between acceptance runs and Q-ENV-4 (a) counts only the build's own agents; the lead watches the login node's memory and pauses the lab's agents if it runs short.
- **Your answer:**

## Q-P3-5. How is the bug in shared code planted?

- **Asked by:** the lead, from the Phase 3 plan (`docs/notes/plans/phase3.md`, Sec. 7), 27 Dec 2026.
- **Why it is asked.** The Phase 3 test needs "a planted bug in shared code" (Plan L1276). Shared code is `main` of
  the test project (`khegazy/test_lab`), whose `main` is protected so that only the owner merges (Q-TRUST-2 (a)). A
  bug that reaches `main` through a student's pull request should be stopped by review, so that route plants nothing
  for certain.
- **Options.**
  - (a) The lead pushes one commit holding the bug to the test repository's `main`, as the owner's stand-in, with the
    test lab's merge-capable token; the lab adopts it at its next poll of GitHub and tells every agent (`main.moved`,
    D-178). The lead later pushes the fix the same way. Each push is a decision-log entry.
  - (b) The owner pushes both commits himself when the lead asks.
  - (c) The bug is planted in template data (`scope.data`) in the private repository, which the lead may change,
    instead of code. It tests the data half of alerts, not "shared code".
- **Recommendation:** (a). It plants exactly what the plan names, without the owner's time, and touches only the test
  repository.
- **Your answer:**

## Q-P3-6. Is away mode part of the Phase 3 acceptance?

- **Asked by:** the lead, from the Phase 3 plan (`docs/notes/plans/phase3.md`, Sec. 7), 27 Dec 2026.
- **Why it is asked.** Away mode is in Phase 3's "Builds" column (Plan L1276) but not in its acceptance row. A row for
  it (P3-AW) costs about an hour of the live run.
- **Options.** (a) Build it and test it with row P3-AW. (b) Build it and test it in the rehearsal only. (c) Defer it
  with Section 3.
- **Recommendation:** (a). The owner will use away mode on his first real project, and one hour now is cheap.
- **Lead's ruling while unanswered (27 Dec):** yes, away mode is tested live, about one hour, since it is cheap and is part of G6.
- **Your answer:**
