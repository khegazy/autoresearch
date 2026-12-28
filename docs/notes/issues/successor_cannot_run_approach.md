---
kind: issue
area: flow
status: open
opened: 2026-12-28
---

# A successor cannot run its predecessor's approach, and a replaced student's refinement blocks the problem

Found in the live Phase 3 acceptance run (28 Dec 2026, P3-RF).

- **What happens.**
  - A replaced student's approaches keep `student` set to the old id.
  - `Submission.submit_trial` (gate 1) and `FlowTools.mine` refuse every other student with `not_found`, so the successor cannot submit on, amend or report on the approach. The `amend_approach` comment "the successor inherits the approach (D-219)" is therefore wrong.
  - `write_approach_note` allows one approach per problem that refines the baseline. An `agreed` refinement of a replaced student counts toward that limit, so no one can run that refinement or file a new one.
- **Live case.**
  - A-084 refined P-016's baseline and belonged to student2-g27, which was replaced.
  - Its successor, student2-g28, was refused both a new refinement and a round on A-084 (R-0315, R-0319).
  - The professor's `refinement_reversal` tag ended A-084 and freed the slot (14:02 UTC), but it also wrote off A-084's spend as a stopped refinement.
- **Options.**
  - (a) At replace, hand the old student's open approaches to the successor: set `student` and keep the branch. The handoff note already carries the plan (D-084).
  - (b) Let the baseline-refinement limit skip approaches whose owner was replaced.
  - (a) keeps one owner for every live approach. (b) leaves orphan `agreed` approaches that the memo and the console still show.
- **Recommendation.** (a), with a test that a successor's round on the inherited refinement is accepted.
