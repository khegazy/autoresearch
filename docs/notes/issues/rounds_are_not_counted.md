---
kind: issue
area: spec, gate 8
status: open; specified in spec revision 6 (Section 5.3, gate 8a; Section 5.5.4), built by package L
opened: 2026-12-14
---

# The spec does not say how the lab counts a round

Gate 8a refuses a trial once a refinement has used `refinement.max_rounds` rounds, and an
ablation once it has used `ablation.max_rounds` rounds (spec Section 5.3; R5-32, R5-33).
The owner defined a refinement round as trials of variants, then one comparison batch
(Q-PLAN-2 Q2), and an ablation round the same way (Q-PLAN-14 (a); at most 2 by default).
No tool or record says which batch is a round's comparison batch, so the lab cannot count
rounds and the gate cannot be enforced.

**Proposed fix (lead agent, not yet specified):** the trial tool that launches a batch takes
a flag marking it as the comparison batch of a refinement or ablation round, and the lab
counts those batches per approach. The flag is refused on an approach that is neither a
refinement nor an ablation, and once the count reaches the limit. Revision 6 should write
this into Section 5.2 with a test that the fourth round is refused.
