

## Q-PLAN-2. What counts as a "refinement", and should its 20% cap stay? (Q8, rewritten; answered 14 Dec 2026)

- **Asked by:** consistency-pass agent (item C-03), filed by the lead coding agent,
  2026-12-13; redefined by a research agent, 2026-12-14
  (`research/2026-12-14_refinement_definition.md`).
- **Status:** Q1 to Q7 and Q9 are answered; they are in `answered.md` (Q-PLAN-2) with your
  answers. Q8 is rewritten below, as you asked. Copy in `plans/research_flow.md`.

**Q8. Should new work you have not seen yet have a spending limit, and in what form?**
(rewritten 14 Dec 2026, at your request: "Explain this more clearly, what is happening and
what is the old cap?")
- **What happens in the lab.** Agents start most work without asking you. A few kinds of
  change must wait for you; the plan calls them *direction changes* (Plan L277-286):
  changing a problem's goal or success test, dropping or defunding an idea or problem you
  started, going against an entry of yours in the decision log, large compute or a change to
  the evaluation, moving budget between problems, or a change the postdoc is unsure about.
  Everything else goes ahead at once, and you see it later, in the daily digest.
- **Where this can go wrong.** Whether a change is a direction change is partly judged by
  the postdoc about its own plans: two rows of the test (going against your decision log,
  and being unsure) rest on its judgement (Plan L288). If it judges wrongly, a change you
  would have stopped runs without you until you read the digest.
- **The old cap.** The plan limited that damage with a spending cap (Plan L291). Work you
  had not yet seen could spend at most 20% of a problem's budget. The plan then called all
  such work "refinement", meaning everything that is not a direction change. The spending
  added up until you marked a digest as read in the console, then started again from zero.
  So a wrongly judged change could use at most 20% of the budget before it stopped and
  waited for you.
- **What changed.** Your answers made "refinement" mean only the tuning of an accepted
  approach, with its own 20% (Q2, Q3). Nothing now limits new approaches you have not seen,
  except the problem's budget. Q8 asks whether to put a limit back on them.
- **An example of (a).** A problem's pool is 100 node-hours. You mark Monday's digest read.
  On Tuesday students start new approaches X and Y. X and Y may spend 20 node-hours
  together; after that, their next trials wait. When you mark Tuesday's digest read, X and Y
  count as seen, they go on, and the count starts again from zero. Work you had already seen,
  refinements and the baseline never wait.
- (a) **The old cap, aimed at unseen new approaches:** 20% of the pool (10% when you are
  away); at the cap only those approaches wait for your next digest read (spec gate 8b).
- (b) A first look per approach: a new approach runs only its first decisive test until
  you have seen it. The agent sizes that test, so nothing bounds the total.
- (c) A fresh-context skeptic checks every new approach against the direction-change test
  before its first trial. Still an agent's judgement, which the plan warns drifts
  (Plan L107), and it costs a skeptic session for every approach.
- (d) No limit: rely on the direction-change test alone. Simplest, but unseen approaches
  could spend the whole pool before you see them.
- *Recommendation:* (a). It is the plan's own safety net, aimed at the work it was meant
  for, it needs one counter, and work you have seen never waits. Its cost: if you read no
  digest for a while, new approaches stop once they reach 20%.

- **Your answer to Q8 (14 Dec 2026, verbatim):** "There should be no limit. Agents should be
  able to explore, I will be checking on the project periodically so if the postdoc fails to
  elevate a direction change I will see it. Direction changes can be good so I don't want to
  hinder good research."
- **Recorded as:** (d). Gate 8b and the settings `budget.unseen_new_share` and
  `away.unseen_new_share` are removed (spec R5-34, D-053). Q-PLAN-2 is now fully answered.

## Q-PLAN-14. What is one round of ablation?

- **Asked by:** lead agent, 2026-12-14, after your answer to Q-PLAN-13.
- **Your words:** "For ablation, there should be at most 3 rounds on the working
  evaluation." "Round" can be read two ways here, and they allow very different amounts of
  work.
- **Options:**
  - (a) **A round is one batch:** the agent runs the ablated versions it has planned (each
    with one part removed or replaced) together with the full approach, `acceptance.seeds`
    seeds each, on the working evaluation, in one batch. After reading the results it may
    plan a further round, for example splitting a part that turned out to matter. At most
    3 such batches; each may hold several ablated versions, as many as the agreed budget
    pays for. This mirrors your definition of a refinement round (Q-PLAN-2 Q2).
  - (b) **A round is one ablated version:** at most 3 parts can be tested, one each. An
    approach with more than 3 parts then cannot be ablated fully (ScientistTwo ran 5 to 6
    ablations per paper; Nam et al., 2026, arXiv:2609.19644, Appendix B, Table 15, as
    cited in Plan L300).
- **Recommendation:** (a). It bounds the back-and-forth while letting one round cover
  every part, and it uses "round" the same way as refinement. The build follows (a) until
  you answer. This is my reading of your words, not a certainty.
- **Your answer (14 Dec 2026, verbatim):** "I like option a, but now limit the rounds to 2 by
  default."
- **Recorded as:** (a), with `ablation.max_rounds` = 2 by default (spec R5-34, D-053).
