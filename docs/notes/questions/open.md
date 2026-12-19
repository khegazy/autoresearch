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

## Q-FLOW-3. Who is told when the whole lab is idle?

- **Asked by:** the lead agent, 19 Dec 2026, from the live test lab.
- **Why it is asked:** on the test lab, from 09:49 UTC on 19 Dec, no trial ran and no agent had work:
  - The problem had an accepted candidate.
  - The professor had answered "no pool enlargement; reallocate from closed approaches if student2-g7 should run an
    ablation of the x(1-x) factor".
  - The postdoc read that as "only if the professor asks", and left the two new students without a share.
  - The professor was never told that the lab had stopped. The lab has no signal for "nothing is running and every
    student is waiting".
  - The budget was not the cause: D-100 now shows the postdoc the idle budget, and it said it could free some.
- **Options:**
  - (a) After a set time (say one hour) with no trial in flight and every running student without a problem, the lab
    sends the professor an urgent ping, once per idle spell. The professor then gives a direction, asks for the
    ablation, or ends the problem.
  - (b) The postdoc's role says that while budget can be freed and students wait, it gives them the next useful
    work (an ablation, a refinement) without asking.
  - (c) Leave it. An idle lab is for the professor to notice in the digest and on the website.
- **Trade-offs:**
  - (a) keeps research direction with the professor, at the cost of one more ping.
  - (b) keeps the lab busy, but spends budget on work the professor did not ask for.
  - (c) costs nothing and can lose a night, as S9 did.
- **Recommendation:** (a).
- **Meanwhile:** (c). The test lab stays idle until the professor acts.

**Your answer:**
