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

---

## Q-UI-3. May your console show hidden evaluation numbers?

- **Asked by:** the plan `plans/experiment_pages.md`, 15 Dec 2026; restated after its review.
- **Why it needs you:** it is about what you want to see, and about a risk only you control. Today your console
  shows a candidate's hidden results only as the agents see them: released and rounded. The hidden numbers
  (each hidden run's score, the mean and spread per arm, the test statistic and its bound) exist only in the
  private repository. Each hidden run is one case and one seed, so its score tells which hidden cases are hard.
- **Options:**
  - (a) Keep it as today: released and rounded values only. No risk; you read the raw numbers in the private
    repository if you need them.
  - (b) Show the hidden numbers, but only after the verdict is released, on a separate page with no forms, and
    the console's message box refuses any number shown on that page. The risk: you could still retype a hidden
    number into a message to the postdoc in other words (for example "about a third"), and the agents would
    learn something about the hidden cases.
  - (c) Show them before the verdict too. Not recommended: a message from you during evaluation could then
    leak the outcome.
- **Recommendation:** (b), because seeing why a candidate passed or failed helps you steer, and the rule that
  blocks retyped numbers covers the likely slip.
- **Meanwhile:** (a) is what is built; (b) is not started until you answer.
- **Your answer:**
