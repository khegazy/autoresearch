

## Q-PLAN-11. Confirm: a student is replaced at the end of every approach, except on a move to the problem its own problem waits on

- **Asked by:** lead coding agent, 2026-12-14, to confirm how two parts of your answer to
  Q-PLAN-10 fit together: "option C" and "I still want student agents to be replaced when
  they finish an approach. That studen agent should write down what it has learned and
  information that the following agent should have."
- **Explanation:** The plan's rule of 13 Dec replaced a student when it finished its
  *problem*, keeping one conversation for all its approaches to that problem (Plan L757).
  Your answer replaces it at the end of each *approach*. A move happens only at the end of
  an approach, so option (c) then reads as one exception: a student moving to the problem
  its own problem waits on keeps its conversation; every other approach end (staying on
  the same problem, or moving to any other problem) brings a fresh agent, which starts
  from the handoff note the student wrote.
- **Options:** (a) as just described (built that way now); (b) replacement at every
  approach end with no exception, so option (c) never applies; (c) replacement at the end
  of each problem, as on 13 Dec, plus option (c) for moves.
- **Recommendation:** (a), which is my reading of your words.
- **Your answer:**
- **Answered 2026-12-14:** "Replace after each approach, and make the handoff a running note."
  After the lead agent's arguments for and against, which recommended (a) with a running
  note. Recorded as (a), keeping the one exception you chose in Q-PLAN-10 (c): a student
  moving to the problem its own problem waits on keeps its conversation. The handoff becomes
  one running note per problem (spec R5-31, log D-050).

## Q-PLAN-2. What counts as a "refinement", and should its 20% cap stay? (Q1 to Q7 and Q9 answered 14 Dec 2026; Q8 still open in `open.md`)

- **Asked by:** consistency-pass agent (item C-03), filed by the lead coding agent,
  2026-12-13; redefined by a research agent, 2026-12-14
  (`research/2026-12-14_refinement_definition.md`).
- **Explanation:** Line 277 of the plan calls everything that is not a direction change a
  "refinement", including tuning, fixing and starting any new approach. That is ordinary
  work, so a 20% cap on unseen refinements would stop most of the lab until you read a
  digest, against your rule that agents do not wait on obvious refinements (line 51). The
  plan also gives two reset rules (line 291: when you mark a digest read; line 907: at your
  next digest) and no unit. ScientistTwo, which Stage 3 copies, means something narrower:
  after each evaluation round, an evolver reads all earlier results and proposes new
  ("evolved") ideas, which then run exactly like any other idea (Nam et al., 2026,
  arXiv:2609.19644, Section 3.3). Its budget is rounds and candidates (4 rounds, 2 per
  round, stop at 4 successes; Appendix A.2), not a share of compute, and it has no human, so
  nothing in it is "unseen". The plan says the cap exists to limit damage when the
  direction-change test misses something (line 288). That purpose needs a count of new work
  you have not seen, not a "refinement" category.
- **Options of 14 Dec (superseded by your direction below):** (a) rename the cap to
  "unseen new approaches"; (b) count only evolved approaches; (c) remove the cap; (d) count
  every trial. Details in `research/2026-12-14_refinement_definition.md`.
- **Your direction, 14 Dec 2026 (verbatim), first answer:** "Refinement here has not been
  thought out thoroughly or integrated correctly. The idea is to refine an idea that has
  been accepted. In this lab plan, refinement will start after the acceptance criteria has
  been satisfied. It will still have the 20% cap, but that will only start being used after
  the acceptance criteria was satisfied the first time. Let me know if you think this is a
  good solution that is more faithful to what scientistTwo is trying to do."
- **Your second answer (verbatim):** "The idea here is to refine an approach that was
  accepted so that it's real capability can be compared against new approaches. A new
  approach may be judged better because the old one was not properly tuned." "To avoid
  spending too much time on refinement, there should be at most 3 rounds of refinement. The
  refinement will stop when its budget has run out or after 3 refinement experiments, which
  comes first." "Remove any unused settings." "'acceptance' means the acceptance rule's
  verdict on a candidate."
- **Decided by your answers:** only an approach the acceptance rule has accepted is
  refined; refinement stops after 3 rounds or when its budget runs out, whichever comes
  first; unused settings are removed (done: spec row R5-22, D-039).
- **How the lab's research flows,** with figures: `docs/notes/plans/research_flow.md`. The
  items below are labelled Q1 to Q9 in its figures. Each has a recommendation; the build
  follows it until you answer.


**Q1. What is Stage 3 in a lab with no rounds?** The plan's Stage 3 (Plan L265-275) copies
ScientistTwo's evolver (Nam et al., 2026, arXiv:2609.19644, Section 3.3): one pipeline
runs ideas in rounds, and after each round an agent reads all Good results and Bad failure
logs and proposes the next ideas. The lab has no rounds: students work in parallel and
each approach ends at its own time.
- (a) **Keep it as a checkpoint of one student slot, renamed "Next approach":** when a
  student's approach ends (Bad, rejected, or closed), the student updates the problem's
  running handoff note and is replaced by a fresh agent (D-049, D-050). The fresh agent
  reads the handoff note and the Good results and Bad logs of everyone on the problem, and
  agrees its next approach with the postdoc; after 4 rounds of disagreement the student's
  choice stands (Plan L196). The approach may build on others' results, be a seeded idea,
  or come from the revisit list. At this point the postdoc may instead propose that the
  slot move to another problem (your answer to Q-PLAN-10).
- *Updated 14 Dec 2026* for your later answers on replacement and moves; the choice
  between (a) and (b) is unchanged.
- (b) Drop Stage 3 as a stage and keep only the plan's "Changing course" rule (Plan L196).
- *Recommendation:* (a). It keeps what the evolver adds (reading everyone's results before
  choosing) without rounds.
- **Your answer (14 Dec 2026):** option (a).

**Q2. What is one refinement round?**
- (a) **Trials of variants on the working evaluation (the cases students can see and run;
  for example a learning-rate sweep), then one comparison batch on the working evaluation:
  the chosen version against the current version, `acceptance.seeds` seeds each, run
  together.** Three rounds are three comparisons. The approach's own student runs it (the
  approach has not ended, so the student is not yet replaced); Stage 4's one "Refine" after
  ablation (Plan L302) counts as one of the three if any are left.
- (b) One round is one configuration and one comparison. Very little tuning in 3 rounds.
- *Recommendation:* (a).
- *Corrected 14 Dec 2026:* an earlier version of (a) said "selection cases"; those are
  hidden cases that only the scorer runs (Plan L232). It also said "screening trials",
  which could be confused with the approach's screen (Stage 2).
- **Your answer (14 Dec 2026, verbatim):** "Refinement is for approaches that were accepted
  but need improvement to accurately demonstrate their impact. For example, picking a new
  optimizer; the new one works the best, but now the hyperparameters need some tuning. One
  round would be "Trials of variants on the working evaluation (the cases students can see
  and run; for example a learning-rate sweep), then one comparison batch on the working
  evaluation: the chosen version against the current version, acceptance.seeds seeds each,
  run together." Some approaches do not need refinement, such as adding a weighting
  structure or a term to the loss. Refinement can be skipped if it is not necessary."
  Also: "Give me more detail about where the ablation comes into play. Do students run
  ablations on approaches?" (answered in Q-PLAN-13 and `plans/research_flow.md`).
- **Recorded as:** (a), and refinement may be skipped. *The lead agent's call:* after
  acceptance the student proposes "refine" (with what it will tune) or "skip" (with a
  reason), and the postdoc decides, as for a verdict; a skip is a `refinement_skip`
  decision that the digest shows you (spec R5-32, D-051).

**Q3. Whose budget does refinement use, and does it renew?**
- (a) **20% of the problem's pool for each accepted candidate, spent whether or not you
  have read a digest; a digest read does not renew it.**
- (b) 20% of the pool in total for all refinements on the problem.
- *Recommendation:* (a). Each new current best deserves a fair tuning; the pool and the
  limit of 10 full evaluations per problem bound the total.
- **Your answer (14 Dec 2026):** option (a).

**Q4. How does a refined version become the reference?** (answered: option (a))
- (a) **If its mean log score (Eq. (1)) is lower than the current version's in the
  comparison batch, it replaces it, with no acceptance test and no candidate number.**
  Reason (my reasoning): a stronger reference can only make the lab reject more, never
  accept a false improvement; the reference is re-run in every acceptance test (plan
  Sec. 6, step 1), so a lucky comparison does not carry over; and refinements do not use
  up the stricter levels of later candidates. The claim "beat the previous best by delta"
  stays with the original candidate.
- (b) It must pass the acceptance rule like any candidate. Small tuning gains below delta
  would then be lost, and each refinement takes a candidate number.
- *Recommendation:* (a).
- **Answered 14 Dec 2026:** "option a" (your reply to the question on Figure 1, whose only
  open choice was Q4). A tuned version replaces the current version if its mean log score is
  lower in the comparison batch, with no acceptance test and no candidate number (spec gate
  8a, R5-26; log D-045).

**Q5. Which cases is refinement judged on?**
- (a) **Rounds compare on the working evaluation; the final tuned version then gets one
  hidden full evaluation on the selection cases, in the same batch as the current version,
  counted against `budget.problem.full_evals`. Under your answer to Q4, it becomes the
  reference if its mean there is better.**
- (b) Every round is a hidden full evaluation: up to 3 of the problem's 10 full evaluations
  per refinement.
- *Recommendation:* (a).
- *Corrected 14 Dec 2026:* an earlier version of (a) said the rounds compare on the
  "selection cases", which are hidden (Plan L232).
- **Your answer (14 Dec 2026):** option (a).

**Q6. Do other students' candidates wait while an approach is refined?**
- (a) **No. A candidate sent during a refinement is tested against the current best's
  version at that moment; the leaderboard records which version it was compared with.**
- (b) Yes, candidates on the problem wait until the refinement ends. Fairer comparisons,
  but students stall, against the lab's asynchronous design.
- *Recommendation:* (a).
- **Your answer (14 Dec 2026):** option (a).

**Q7. Is the baseline refined under the same rule?** The plan tunes the baseline with the
same trial budget as a new approach and tunes it again the first time an approach beats
it (Plan L223; the spec makes the tuned baseline the first current best, item C-08).
- (a) **Treat the baseline as the first accepted approach: it is refined at the start,
  under the same limits (3 rounds, 20%), by a student the postdoc assigns, and the "tune
  again when first beaten" rule is dropped.** One rule for every current best.
- (b) Keep the plan's two baseline rules beside refinement.
- *Recommendation:* (a).
- **Your answer (14 Dec 2026):** option (a).

**Q8. The safety net for a missed direction change.** The old cap also limited the damage
if the direction-change test misses a change (Plan L288); two of that test's rows rest on
the postdoc judging its own work. Limiting the cap to refinement removed that.
- (a) **A cap on unseen new approaches:** approaches agreed since the last digest you
  marked read, other than refinements and the baseline, may spend at most 20% of the pool
  (10% when you are away); then only they wait for your next digest read. Work you have
  seen never waits. One counter (spec gate 8b, provisional).
- (b) A first look per approach: a new approach runs only its first decisive test until
  you have seen it. The agent sizes that test itself, and nothing bounds the total.
- (c) A fresh-context skeptic checks every new approach against the direction-change test
  before its first trial. Still an agent's judgement, which the plan warns drifts
  (Plan L107), and it costs skeptic time on every approach.
- *Recommendation:* (a).
- **Your answer (14 Dec 2026):** "Explain this more clearly, what is happening and what is the old cap?" Rewritten and kept open in `open.md` (Q-PLAN-2, Q8).

**Q9. When is the revisit list screened again?** The plan screens the best Bad approaches
again "at a longer budget each round" (Plan L226), but there are no rounds.
- (a) **A student may choose a revisit item as its next approach (Q1), with a larger
  agreed budget than its first attempt had.**
- (b) Every revisit item is screened again at each daily digest.
- *Recommendation:* (a).
- **Your answer (14 Dec 2026):** option (a).
