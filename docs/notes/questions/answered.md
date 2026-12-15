

## Q-PLAN-9. When must a student screen its approach?

- **Asked by:** lead coding agent, 2026-12-14, from your question: "In the trials box, can the
  student keep trying to improve the idea until it thinks it is worthy of a screen, or does
  the screening happen once the first usable instance of the trail is complete?"
- **Explanation:**
  - *What the plan says.* The student chooses. Trials inside an approach need nobody's
    consent ("A change inside an approach needs nobody's consent", Plan L196), and the
    screen is a cheap 3-seed test (Plan L222) that the student runs when it proposes a
    verdict in a screening report. Nothing in the plan triggers a screen after the first
    working version.
  - *What keeps the work visible meanwhile.* The approach note names a "first decisive test"
    and a kill criterion (Plan L194). A checkpoint is due at least every quarter of the
    student's node-hours, with the best result so far (Plan L198, L321), and the lab
    manager compares that result with the current best (Plan L392). A result well above
    the current best is pushed to everyone as a key finding.
  - *The gap.* No rule says when the screen must happen. A student can spend most of its
    budget before the skeptic and the postdoc give a verdict, which leaves no budget for the
    *Engineer* returns you just chose to allow (Q-PLAN-8 (c)).
- **Options:**
  - (a) Keep the plan: the student screens when it judges the approach ready; checkpoints
    and the budget bound the rest.
  - (b) **A screening report is due by the time the approach has spent half of its agreed
    budget** (a setting, `screen.due_share`, 0.5); at that point the lab holds its next
    trial until the report is in, as it does for a late checkpoint.
  - (c) The screen is the approach note's first decisive test: due as soon as that test has
    run.
- **Recommendation:** (b). The student still decides when its idea is ready, but the review
  comes while half the budget is left for fixing. (c) is stricter and can judge an idea on
  its first rough version.
- **Your answer:**
- **Answered 2026-12-14:** "screening report due at half the budget" (option (b)). Spec
  gate 6 and setting `screen.due_share` = 0.5 (R5-28), log D-047.
