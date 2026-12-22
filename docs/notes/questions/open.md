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
