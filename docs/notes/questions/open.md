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

## Q-CHARGE-1. Who pays when a job ends and a trial has no `exit` record?

- **Asked by:** the adversarial check of 15 Dec 2026 (`research/2026-12-15_adversarial_check.md`,
  Section 6, Q1).
- **Why it is asked:** today a trial that started but left no `exit` record when its job ended
  (`no_exit`) is charged to the student (spec Section 4). The trial's own code cannot remove or
  block that record: the supervisor that writes it runs outside the container. In practice a
  missing record means the job was preempted, cancelled by an administrator, failed to boot, or the
  lab's supervisor failed.
- **Options:** (a) keep charging the student. (b) Treat `no_exit` as a lab fault: retried once and
  not charged. (c) Split by Slurm's end state: a lab fault for `PREEMPTED`, `BOOT_FAIL` and a
  cancel by an administrator; the student's otherwise.
- **Trade-offs:** (a) is the simplest, and the student pays for faults that are not theirs. (b)
  is fair if a trial really cannot cause it (reasoning, not proven). (c) is the most precise and
  needs the most code.
- **Recommendation:** (b).
- **Meanwhile:** the rule stays (a). One case is already fixed regardless: a step the lab could not
  start is recorded as a lab fault and not charged.
- **Being researched (16 Dec 2026):** a research agent is checking the evidence; the lead will decide from it
  and move this question, unless the evidence shows it needs you.
- **Your answer:**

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
---

## Q-UI-16. May a change of the private repository split an experiment's configurations?

- **Asked by:** the adversarial review of the console pages, 16 Dec 2026.
- **Why:** Revision 1 (R5) makes the evaluator's version part of a configuration's key, so that means of different evaluator versions are never mixed. The key holds the private repository's commit as of the lab's start. When that commit changes between starts (for example after a change of the stand-in's test settings), the same settings show as two configurations on the experiment pages. That tells the stand-in, which reads these pages, that the private repository changed.
- **Options, with the recommendation marked:** (a) Keep it: correctness of the means first; the stand-in learns only that something private changed, not what. (b) Key on the evaluator's own files only (their content hash), so that a change elsewhere in the private repository does not split. **Recommended:** it keeps the means correct and splits only when scoring really changed; it needs a hash of the evaluator files at start.
- **Meanwhile:** (a) is what is built; (b) is not started until you answer.
- **Being researched (16 Dec 2026):** a research agent is checking the evidence; the lead will decide from it
  and move this question, unless the evidence shows it needs you.
- **Your answer:**
