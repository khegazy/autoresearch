---
kind: research
area: plan
status: done
opened: 2026-12-14
---

# What "refinement" should mean in the lab, and whether its 20% cap should stay

## Summary

- **ScientistTwo's refinement is not a kind of work.** It is a *round structure*. After the first evaluation round, an Idea Evolver agent reads every earlier result and proposes new ("evolved") ideas, which are then run by exactly the same implementer as the seed ideas (Nam et al., 2026, arXiv:2609.19644, Section 3.3, equation 3). What makes refinement distinct is where the idea came from and when it is proposed, not how its trials run. Its budget is a count of rounds and candidates, not a share of compute (Appendix A.2). The paper also uses "refine" for every critic-feedback loop in the pipeline, and the "refinement agents" of Table 7 are integrity-repair agents unrelated to research ideas.
- **The plan uses the word for something else.** Line 277 of the plan defines a refinement as everything that is not a direction change. That includes tuning and fixing, which ScientistTwo places in the evaluation stage (its *Engineer* loop, Section 3.2), and it includes starting any new approach. Under that definition the category is indeed "regular work", as the owner suspects, and a cap on it stops most of the lab.
- **What the cap is really for.** The plan introduces the cap as one of four rules that "limit the damage when this test is wrong" (line 288), meaning when the direction-change test misses something. That purpose does not need a "refinement" category at all. It needs a measure of new work the owner has not yet seen.
- **Recommendation (my judgement).** Drop "refinement" as a budget category. Keep the word only as the name of Stage 3, in ScientistTwo's sense. Keep one cap, renamed to a cap on *unseen new approaches*: node-hours of trials whose approach was agreed or amended after the last digest the owner marked read, excluding the baseline. This is the same mechanism the specification already provisionally builds as gate 8, so it costs no new code beyond a rename. If the owner prefers the least machinery, removing the cap entirely (option B below) is defensible; the cost is losing the safety net the plan's own lesson at line 107 asks for.

## 1. What ScientistTwo means by refinement

Source: Nam, Yoon, Pan, Wang, Meng, Ranganathan and Pfister (2026), "ScientistTwo", arXiv:2609.19644, read from the HTML version at https://arxiv.org/html/2609.19644 on 2026-12-13. I did not consult the project page (https://scientist-two.github.io); everything below is from the paper.

### 1.1 The word has several meanings in the paper

1. **Every stage's critic loop.** Table 1 gives each stage a "candidate", a "critic" and a "refine" column, and Figure 4's caption says a candidate "is iteratively refined based on the critic's feedback up to a maximum number of rounds". In this sense refinement is just "fix it and try again".
2. **Engineering inside evaluation (Section 3.2).** When the Subset Critic returns *Engineer* ("shows potential but requires hyperparameter tuning or code adjustments"), a Subset Engineering Agent revises the idea and code. The paper calls this "This refinement loop", bounded by N_eng iterations, after which the idea is marked Bad. Appendix A.2 sets this to "at most two rounds".
3. **The refinement stage (Section 3.3, "Refining Ideas").** This is the stage the plan's Stage 3 is modelled on. Details in 1.2.
4. **Ablation-driven refinement (Section 3.4)** and **review-driven refinement (Section 3.6)**: one revision of the best idea after ablations, and after a meta-review, each kept only if it beats the previous result. Appendix A.2: "we refine the idea at most once" (ablation) and "review-based refinement conducted at most once".
5. **"Refinement agents" in Table 7 (Section 4.2).** These are three integrity aids: a validation filter for rule-violating code ("Spec. Violat."), a citation checker that lets the Writer Agent fix references ("Ref. Verif."), and a method-code audit that lets the Writer Agent fix the method section ("Method-Code"). Section 4.2: "we introduce three dedicated refinement agents alongside careful agent prompt design", and "removing these refinement agents leads to sporadic audit failures". In Table 7, the variant with all three off had 1/50 specification violations, 19/1840 hallucinated references and 39/50 method-code alignment; the full system had 0/49, 0/1814 and 49/49. **This is not idea refinement.** It refines the code's compliance and the paper's text.

### 1.2 The refinement stage (Section 3.3), precisely

- **Trigger.** It starts after the initial evaluation round: "In the initial evaluation round (k=0), ScientistTwo executes the top-N_0 seed ideas", and then "In refinement round k ≥ 1" the evolver runs (Section 3.3, "Exploration and Exploitation").
- **Inputs.** "all historic execution traces" from earlier rounds. Each trace is the idea, its results, its code, the critic's decision and the critic's feedback. The Idea Evolver "analyzes both successful results (d^h = Good) and diagnostic failure logs (d^h = Bad) to propose refined hypotheses".
- **Outputs.** A set of N_k "evolved ideas", complemented by N_e "previously unevaluated seed ideas drawn from H_0 in descending order of novelty score", because "Relying exclusively on A_Evolve risks trapping the optimization process in local optima". The seeds are taken from the list made in Section 3.1, not newly written.
- **How the candidates run.** "For each candidate h ∈ H_k, ScientistTwo invokes A_Coder to evaluate the idea" (equation 3). A_Coder is the whole Section 3.2 pipeline (subset run, critic, Engineer loop, full-set run), abstracted into one agent "to streamline subsequent rounds of idea improvement" (equation 2). **So refinement-stage trials are ordinary evaluation trials.** The only difference is the origin of the idea being tested.
- **Stopping rule.** "This evolutionary loop iterates until S successful ideas (d^h = Good) are collected, or the maximum refinement limit K is reached." Written out (Section 3.3):

  ```latex
  \sum_{i=0}^{k}\sum_{h\in\mathcal{H}_i}\mathbb{I}\left(d^h=\mathrm{Good}\right)\ \ge\ S \tag{1}
  ```

  where H_i is the candidate set of round i, d^h the critic's decision on idea h, and I the indicator function. If round K ends with no Good idea, the whole run stops. Afterwards a Selector Agent picks the best Good idea for ablation.
- **Settings (Appendix A.2).** "In each idea experimentation round, we evaluate two candidates: one selected from the seed ideas and the other an evolved idea. We run this experimentation loop for up to four rounds, terminating early once four successful ideas are obtained."
- **Cost.** Figure 11(b) caption: "Idea refinement accounts for the majority of overall time and computational cost, primarily driven by iterative idea evolution and experimental execution." Section 4.2 (Figure 10) reports that gains are "most pronounced during the early refinement stages" and that later best ideas are "substantially more likely to be drawn from evolved candidates".

### 1.3 What is distinct about it

| Property | Evaluation (Section 3.2) | Refinement stage (Section 3.3) |
| --- | --- | --- |
| Unit | One idea | One round of candidates |
| Where the idea comes from | The ranked seed list | The evolver, reading all earlier traces, plus the next seeds |
| How its trials run | A_Coder | The same A_Coder |
| Budget | N_eng engineering iterations per idea (2) | Rounds and candidates per round (4 rounds, 2 per round) |
| Stop | Good, Bad, or N_eng reached | S Good ideas (4), or K rounds |
| Separate compute budget | None stated | None stated |

There is no human in ScientistTwo, so it has no notion of work "unseen" by anyone. A cap on unseen refinement is the lab's own invention, not something taken from the paper.

### 1.4 What I could not verify

- Appendix A.2 does not say whether "up to four rounds" includes the initial round k = 0, nor what the evolved candidate is in round 0, when no traces exist yet. I read "two candidates: one ... seed ... and the other an evolved idea" as N_e = 1 and N_k = 1 for k ≥ 1; that mapping is my inference.
- Table 7 rendered partly garbled in the HTML. The four rows and their numbers above are as extracted; the order of the three tick columns (Spec. Violat., Ref. Verif., Method-Code) is my reading of the header.
- I did not read the PDF, so I cannot rule out differences between the HTML and PDF versions.

## 2. How the plan uses the word, and the problems

Plan = `hegazy_lab/resources/build_plan.md`; spec = `docs/notes/plans/interface_spec.md` in this worktree.

### 2.1 The plan's uses

- Principle 7 (line 17) and the decisions table (line 51, row 11 at line 107): agents carry on with "obvious refinements"; a direction change waits. Line 107 gives the reason for a written test: "'Obvious' judged by an agent alone will drift over time".
- Line 58: refinement is one of four stages, "checkpoints an approach passes, not tasks handed out".
- Stage 3 (lines 265 to 296): the trigger is the end of a screening round or a surprising result (line 269); students and postdoc "propose evolved ideas, drops and new seeds", citing Section 3.3 (line 270). Line 277 then defines the category: "Everything else is a refinement: tuning, fixing, combining or extending an approach, starting a new approach inside an open problem, and stopping an approach that an agent originated."
- The cap: line 81 (setting decided by the owner), line 291 (20% of the problem's budget, cumulative, reset when the owner marks a digest read), line 893, line 907 (`budget.unseen_refinement_share`, waits "for your next digest"), line 1101 (a tighter cap in away mode), line 1276 (Phase 3 acceptance: "The spending cap stops an unseen refinement"), line 1476 (lesson: caps reset only when the owner acts).
- Reporting: the refinement memo inside the digest (line 273), the digest's "refinements under way and what they have spent" (line 1095), reversal (lines 274, 294).
- ScientistTwo's settings as config (line 296); the spec carries them as `refinement.candidates_per_round`, `.max_rounds`, `.stop_after_successes` (spec Section 2 table, and the example `lab.yaml`).

### 2.2 Where the plan departs from ScientistTwo

1. **Category versus round.** ScientistTwo's refinement is a round of evolved candidates (Section 3.3). The plan's is a residual category of changes, "everything else" (line 277).
2. **Tuning and fixing.** The plan counts them as refinement (line 277). ScientistTwo puts them in evaluation, as the Engineer loop (Section 3.2), and the plan itself does the same at Stage 2's *Engineer* verdict. The same trial is thus in two stages.
3. **New approaches.** The plan counts every new approach (line 277). In ScientistTwo, only evolved ideas, built from earlier traces, are refinement; fresh seeds are mixed in on purpose, as exploration.
4. **Evolver outputs.** Line 270 has the evolver produce "evolved ideas, drops and new seeds". In the paper it produces evolved ideas only; seeds come from the existing ranked list, and drops are the critic's Bad verdicts in Section 3.2.
5. **Budget.** ScientistTwo bounds refinement by rounds and candidates (Appendix A.2), and refinement is the majority of its compute (Figure 11b). The plan bounds *unseen* refinement by a compute share. These answer different questions: how much to search, and how much to spend before the owner looks.
6. **Line 296** says "1 new seed"; the paper says "one selected from the seed ideas", which are previously generated, not new. Minor.
7. **Line 1522** describes refinement as evolving "from the best survivors", like tournament selection. The evolver reads Bad failure logs as well as Good results (Section 3.3). I did not check the co-scientist citation on that line.

### 2.3 Concrete problems

1. **The cap covers almost everything (consistency pass C-03).** Since line 277 makes every non-direction-change a refinement, a literal cap stops the lab at 20% of each pool until the owner reads a digest. That contradicts line 51 ("Agents do not stop and wait for you on obvious refinements").
2. **Two reset rules.** Line 291 resets on marking a digest read; line 907 says "your next digest". Line 1476 and the spec (gate 8; `digest_read` decision, spec Section 3) follow line 291.
3. **No unit.** Line 291 says "20% of the problem's budget", which has three units (line 891). The spec chose node-hours provisionally (gate 8; the setting's unit column).
4. **No checkable boundary.** "Obvious refinement" versus ordinary work is not decidable by a tool. The spec's provisional gate 8 already stopped using the category: it counts "trials of approaches started or amended after the last digest the professor marked read", which is a test on approach records, not on whether a change is a refinement.
5. **Dead settings.** `refinement.candidates_per_round`, `max_rounds` and `stop_after_successes` appear only in the spec's configuration table and example; no gate or tool in the spec reads them (search of the spec on 2026-12-13). Either something enforces them or they should go, under the owner's one-source-of-truth rule.
6. **Purpose not stated next to the rule.** Line 288 says the cap limits damage "when this test is wrong". The category name ("refinement") hides that purpose and invites the broad reading.

## 3. Candidate definitions

Each definition is stated so that a tool can check it against records the spec already has: an approach's `builds_on`, `status`, `amendments` and originator (spec Section 3, `approach` record), the screening verdicts, and the `digest_read` decisions.

### A. ScientistTwo's definition: an evolved approach

*Definition.* A refinement is an approach whose `builds_on` names an earlier approach on the same problem that already has a screening verdict, proposed after that verdict. Tuning and fixing inside an approach are the evaluation stage's Engineer loop, not refinement.

- **The cap counts:** node-hours of trials of evolved approaches agreed after the last digest read. Optionally, also a count: at most `refinement.candidates_per_round` evolved approaches per problem between reads, which gives the dead settings a job.
- **Unit and reset:** node-hours (or approaches); resets on `digest_read`.
- **Code:** small. It changes gate 8's selection to filter on `builds_on`, and uses the round settings already in the spec.
- **Owner attention:** less than C, because fresh approaches never wait.
- **Risk:** a student can avoid the cap by leaving `builds_on` empty, so a new approach that is in fact derived goes uncounted. `builds_on` is written by the agent, so the check rests on the agent's honesty. Fresh approaches, the most likely place for a missed direction change, are not capped.

### B. No category and no cap

*Definition.* "Refinement" is only the name of Stage 3. Work waits for the owner only if the direction-change test (line 277's table) says so. All other spending is bounded by the ordinary budgets: the problem pool, each student's allocation, the large-compute approvals, and the checkpoint rule (line 907's table).

- **The cap counts:** nothing; gate 8, `budget.unseen_refinement_share` and `away.unseen_refinement_share` are removed. Away mode tightens with fewer students instead (line 1101 already has that).
- **Code:** negative: one gate and two settings fewer, and one fewer Phase 3 acceptance test (line 1276).
- **Owner attention:** none beyond direction changes and approvals.
- **Risk:** if the direction-change test misses something, agents can spend up to the whole pool (and the postdoc can extend it to the ceiling) on it before the owner reads a digest. This is the drift that line 107 warns about. It reverses a setting the owner chose on 14 Dec 2026 (line 81).

### C. Cap on unseen new approaches (recommended)

*Definition.* The category is renamed from "refinement" to "new approach not yet seen": an approach whose agreement (`agreed` or `student_choice_stands`) or latest amendment came after the last digest the owner marked read. Trials inside approaches the owner has already seen in a read digest never count, and neither does the baseline.

- **The cap counts:** node-hours of trials of such approaches, cumulative, as a share of the problem's node-hour pool (20%; 10% in away mode).
- **Reset:** only on a `digest_read` decision by the owner (line 291 and line 1476; line 907 is reworded to match).
- **Code:** none beyond a rename. It is the spec's provisional gate 8 exactly; the setting could be renamed `budget.unseen_new_approach_share`. Stage 3's text at line 277 is rewritten so that "refinement" no longer names a budget category.
- **Owner attention:** reading a digest releases the cap. Students may keep working on approaches already seen, so a busy week halts only new approaches, not the lab.
- **Risk:** tuning inside an already-seen approach is unbounded except by the pool, which is acceptable because tuning cannot change a direction. An amendment that changes an agent-originated approach's claim counts again, as it should. A student can still start many small approaches below 20%; the digest lists them.

### D. Count every trial, as line 277 and line 291 literally say

Listed for completeness; this is the original Q-PLAN-2 option (b). The whole lab halts at 20% of each pool until the owner reads a digest. No new code, the most owner attention, and it contradicts line 51.

## 4. Recommendation

**C, with the Stage 3 text redefined in ScientistTwo's sense.** Concretely:

1. Stage 3 keeps its name and its loop (trigger, read Good and Bad results, propose evolved approaches and next seeds). "Refinement" then means what Section 3.3 means by it: a round of evolved approaches. Tuning and fixing move back to the Engineer verdict of Stage 2, where the plan already has them.
2. The line 277 sentence "Everything else is a refinement" becomes "Everything else proceeds without you", so no category hangs on it.
3. The cap is kept, renamed, and stated with its purpose: it bounds spending on new approaches the owner has not seen, as a net under the direction-change test (line 288).
4. Either the `refinement.*` round settings are enforced (for example, the postdoc's Stage 3 memo lists at most that many evolved approaches per problem per round), or they are removed. I lean to removing them, because nothing in the plan says the owner wants the lab's search bounded by rounds, and the pool already bounds it. **This point needs the owner's choice.**

**Why.**

- *From the sources:* ScientistTwo's refinement differs from evaluation only by the origin of the idea (Section 3.3, equation 3), and its budget is rounds, not compute (Appendix A.2). So the paper gives no basis for a compute cap on "refinement", and no help in drawing a line between refinement and ordinary work, because it has none.
- *From the plan:* the cap exists to limit damage from a wrong direction-change test (line 288) and because agents' judgement drifts (line 107). Both reasons are about unseen *new* work, which is what C counts.
- *My judgement:* a missed direction change is far more likely to enter as a new or amended approach than as tuning inside an approach the owner has seen. That is why C counts those and nothing else. I have no data for this; it is reasoning.
- *Why not B:* it is simpler, and if the owner trusts the direction-change test it is a fair choice. It removes the one limit that does not depend on an agent classifying its own work, and it reverses the owner's 14 Dec setting.
- *Why not A:* it relies on `builds_on`, which agents write, so the cap would be easy to avoid by mistake or on purpose.

**What is mine versus the sources.** Sections 1 and 1.3 are from the paper, with the gaps listed in 1.4. Section 2 cites the plan and spec by line and section. The four definitions, their costs and risks, and the recommendation are my own judgement. The cost estimates are from reading the spec, not from code.

## 5. Drop-in replacement for Q-PLAN-2

```markdown
## Q-PLAN-2. What counts as a "refinement", and should its 20% cap stay?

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
- **Options:**
  (a) Keep the cap, renamed to *unseen new approaches*: count, in node-hours, trials of
  approaches agreed or amended after the last digest you marked read, excluding the
  baseline; 20% of the problem's node-hour pool (10% when away); reset only when you mark a
  digest read. "Refinement" stays only as Stage 3's name, in ScientistTwo's sense, and
  tuning and fixing belong to Stage 2's Engineer verdict. This is what the specification
  already builds provisionally (gate 8), so it costs no new code. Work on approaches you
  have seen never waits; new approaches wait when you are busy.
  (b) ScientistTwo's definition: count only *evolved* approaches, those that build on an
  earlier approach with a screening verdict. Fewer waits than (a), but the link is written
  by the agent, so the cap is easy to avoid, and fresh approaches, where a missed direction
  change is most likely, are not counted.
  (c) Remove the category and the cap. Only the direction-change test makes work wait;
  pools, allocations and large-compute approvals bound the rest. Least code and none of
  your attention, but if the test misses a direction change, agents can spend the whole
  pool on it before you see it, and it reverses your 14 Dec setting.
  (d) Count every trial, as the text literally says. The lab halts at 20% of each pool
  until you read a digest.
  Separately: the settings `refinement.candidates_per_round`, `max_rounds` and
  `stop_after_successes` copy ScientistTwo's round limits, but nothing reads them. Keep and
  enforce them as a limit on evolved approaches per round, or remove them.
- **Recommendation:** (a), and remove the unused round settings. The choice between (a)
  and (c) is how much you trust the direction-change test; (a) keeps a net that does not
  depend on an agent classifying its own work. This is a research agent's judgement, not a
  measurement.
- **Your answer:**
```

## Confidence

- **Sure:** the quotations and settings from Sections 3.2, 3.3, 3.4, 3.6, 4.2 (Table 7, Figures 10 and 11) and Appendix A.2 of the paper's HTML version; the plan line numbers and wording cited; that spec gate 8 already counts approaches started or amended since the last digest read; and that no spec gate or tool reads the `refinement.*` round settings.
- **Unsure:** whether Appendix A.2's four rounds include round 0, and what the evolved candidate is in round 0; the exact column mapping of Table 7, whose HTML is garbled; whether the PDF differs from the HTML. I did not read the project page.
- **My reasoning, not sourced:** that missed direction changes enter mainly through new or amended approaches; the code and attention costs of each option; and the recommendation itself.

## Connections

- **Multi-fidelity search.** ScientistTwo's rounds (screen on a subset, scale the Good ones, evolve from all traces) resemble successive halving, which the plan already cites for its revisit list (line 1517).
- **Exploration and exploitation.** ScientistTwo's mix of one evolved idea and one fresh seed per round is a fixed exploration ratio. The plan's per-student reading lists (Section 6, "Students that are the same model") serve the same goal by a different means.
