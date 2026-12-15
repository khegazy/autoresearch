---
kind: plan
area: research flow
status: draft; open points are Q8 of Q-PLAN-2, Q-PLAN-13, and the questions listed under Open points
opened: 2026-12-14
---

# How research flows through the lab

## Summary

- The lab works on **problems**. Each problem has a research question, a success test, a
  frozen evaluator, a baseline to beat and a budget pool shared by its students (all
  defined under "The units" below; Plan L161-181).
- **Several students work on one problem at the same time, each on its own approach**, for
  example one on a new loss function and another on a new optimizer. They do not wait for
  each other. There are no lab-wide rounds and no tournament: every approach moves through
  the same checkpoints in its own time (Plan L208, "The stages are checkpoints, not tasks
  handed to students").
- When an approach looks good, its student sends a **candidate** (a commit). The lab, not
  the student, runs it on hidden cases next to the problem's **current best** and applies
  the **acceptance rule**. The rule decides one thing: does the candidate replace the
  current best?
- The **leaderboard** lists every candidate any student has sent, accepted or not, ranked by
  your ranking system, and marks the current best (Plan L234).
- An accepted approach is then **refined** (tuned) so that later approaches are compared
  against what it can really do, ablated, and closed.
- In the figures, solid boxes are decided (in the plan or by your answers). Dashed boxes
  are proposals still waiting for your answer, labelled with their question in
  `docs/notes/questions/open.md`, which is copied under "Open points" at the end. Your answers
  of 14 Dec 2026 to Q-PLAN-2 (Q1 to Q7 and Q9) are drawn as decided.

## The units

| Unit | What it is | Who chooses it |
| --- | --- | --- |
| Direction | A research goal with a success test, lasting weeks. It holds one or more problems, each with its own research question and budget pool. Directions arrive in Phase 3; until then a problem has none | You, with the postdoc |
| Problem | One research question inside a direction, with everything needed to judge answers to it (listed below) | You and the postdoc; a student may propose one |
| Approach | One student's way of attacking a problem: a claim that can be shown false, on its own git branch | The student, agreed with the postdoc |
| Trial | One run: one configuration, one seed | The student, freely, inside its allocation |
| Candidate | A commit the student sends for the hidden full evaluation; numbered 1, 2, 3 ... per problem | The student |

**What a problem fixes.** You and the postdoc write these in the problem statement when
the problem opens; students cannot change them (Plan L175-181; the spec's `problem`
record, Section 3.3, has the fields `question`, `success_test`, `baseline`, `pool` and
`references`).

1. **Research question.** One sentence saying what the problem asks. An illustrative
   example, not a real problem statement: "Can a change to how the PINN is trained lower
   its error on the 1D Poisson test problem at the same training cost?"
2. **Success test.** What result would answer the question, for example "a candidate
   accepted against the tuned baseline". It says when the question is answered; the
   acceptance rule, by contrast, decides which candidate is the current best.
3. **Metric and frozen evaluator.** The score (lower is better) and the code and cases that
   compute it. Nobody in the lab can edit them.
4. **Baseline.** The existing method to beat; tuned before any candidate, it is the first
   current best.
5. **Budget pool.** Node-hours, number of trials and calendar days, shared by the
   problem's students.
6. **Protected files** and **references to read first**.

How a student answers the question is free: which approach, how to implement it, what
trials to run, and when to give up and try another (Plan L183-188).

## Who works on a problem

Opening a problem does not start a new lab or a new postdoc. One lab instance runs per
project and per site (Plan L45), with a fixed cast of agents shared by all its problems
(Plan L114-125):

```mermaid
flowchart TB
  subgraph Lab["One lab instance (one project, one site)"]
    direction TB
    PD["Postdoc: one agent, one conversation,<br/>for every direction and problem"]
    subgraph P1["Problem 1"]
      S1["Student 1"]
      S2["Student 2"]
    end
    subgraph P2["Problem 2"]
      S3["Student 3"]
    end
    SK["Skeptic, code reviewer, investigator:<br/>a fresh session for each task"]
  end
  PD --- P1 & P2
```

- **Postdoc.** One agent with one conversation for the whole lab. It plans and agrees
  approaches with the students on every problem, rules on verdicts and writes the digest.
- **Students.** A fixed number of slots, `students.count` (1 to 8). Each student session
  works on one problem at a time, for one or more approaches, which can take days to
  weeks; several students may share a problem, since a problem can be broad and hard. A
  student may **move to another problem between approaches** (your rule of 14 Dec: the
  postdoc proposes, the student agrees or declines, and if they disagree the student's
  choice stands; see "When problems depend on each other", item 6). **When a student
  finishes an approach** (closed, Bad or rejected), it writes a handoff note with what it
  has learned and what the next agent should know; the lab manager then ends that session
  and starts a **fresh agent** in the slot (your rule of 14 Dec 2026, which replaces the
  plan's "at the end of a problem", Plan L757). The one exception: a student moving to the
  problem its own problem waits on keeps its conversation (Q-PLAN-10 (c), confirmed in
  Q-PLAN-11). Only written material carries over: reports, findings, idea notes, code, the
  library and the problem's **running handoff note**, which each departing student updates
  (what it learned, next ideas, traps in the code, open items); the conversation does not
  (Plan L769). This keeps each conversation short. Students must write code the next agent
  can understand, and document any trick it depends on (`plans/role_pack.md`).
- **Skeptic, code reviewer and investigator.** Started by the lab manager with a fresh
  context for each report, capability or study.
- How the students are spread over the open problems is agreed in the planning discussion
  with the postdoc (Plan L190-198); nothing is assigned. The plan sets no fixed number of
  students per problem.

## Figure 1. The lab at a glance

```mermaid
flowchart LR
  seed["You and the postdoc<br/>open a problem:<br/>research question, success test,<br/>frozen evaluator, baseline,<br/>budget pool"]
  subgraph P["One problem: students work in parallel, without waiting for each other"]
    direction TB
    A["Student A<br/>approach: new loss function"]
    B["Student B<br/>approach: new optimizer"]
    C["Student C<br/>approach: ..."]
  end
  seed --> A & B & C
  A -- "candidate (a commit)" --> S
  B -- "candidate" --> S
  C -- "candidate" --> S
  S["Lab-side scorer<br/>hidden full evaluation:<br/>candidate and current best,<br/>k seeds each, same batch,<br/>then the acceptance test<br/>(a tuned version needs only<br/>a better mean)"]
  S --> L["Leaderboard<br/>every candidate, ranked,<br/>marks the current best"]
  L -.->|rank and rounded score only| A & B & C
  S -- "accepted" --> R["Refinement of the accepted<br/>approach, if it needs it:<br/>at most 3 rounds or 20% of the pool"]
  R -.->|"final tuned version:<br/>one hidden full evaluation"| S
```

- **Every** candidate the scorer judges goes straight to the leaderboard, accepted or not
  (Plan L234): a rejected candidate is never refined, and an accepted one appears at once as
  the current best. Only an accepted one also goes on to refinement.
- Refinement ends by sending its final tuned version back to the scorer for one hidden full
  evaluation; that result reaches the leaderboard by the same arrow, as the current
  best's new version, and does not start another refinement. The tuned version needs only a
  better mean there, not the acceptance test (your answer to Q4).
- Students see the leaderboard's order and each candidate's overall score rounded to
  delta, never the hidden cases or how the rank is computed (Plan L234, L1015-1024).
- A result well above the current best is a **key finding** and is pushed to every
  student at once (Plan L318), so a student working on the optimizer learns about the new
  loss function without waiting for a report.

## Figure 2. The path of one approach

```mermaid
flowchart TD
  idea["Idea: seeded by you, the student's own,<br/>built on others' results, or from the revisit list"]
  note["Approach note: claim, first decisive test,<br/>kill criterion, budget share"]
  agree{"Postdoc agrees?<br/>(after 4 rounds the<br/>student's choice stands)"}
  trials["Trials: as many as the approach's<br/>agreed budget allows; a checkpoint on the<br/>board every quarter of the budget"]
  screen["Screen: cheap version, 3 seeds,<br/>working evaluation, when the student<br/>judges it ready, at the latest at<br/>half of the approach's budget"]
  verdict{"Verdict: student proposes,<br/>skeptic audits, postdoc decides"}
  bad["Bad: stops, failure log kept,<br/>best ones go on the revisit list"]
  cand["Candidate: the student names a commit,<br/>it gets number i on the problem"]
  full["Hidden full evaluation and<br/>acceptance test at the level for candidate i"]
  rej["Rejected: listed and ranked<br/>on the leaderboard"]
  best["Accepted: the new current best"]
  refine["Refinement: at most 3 rounds or<br/>20% of the pool, whichever first"]
  refull["Hidden full evaluation of the<br/>final tuned version: if its mean is better,<br/>it becomes the current best's reference"]
  abl["Ablation, by a fresh agent (Q-PLAN-13):<br/>which parts carry the gain"]
  close["Close: result card, four checks,<br/>locked test set"]
  next["Running handoff note updated, then<br/>a fresh agent in the slot. Next approach (Stage 3):<br/>read the handoff, the Good results and<br/>Bad logs, choose the next idea"]

  idea --> note --> agree --> trials --> screen --> verdict
  verdict -- "Engineer: fix or tune, screen again<br/>(within the budget, at most 5 times)" --> trials
  verdict -- "Bad" --> bad
  verdict -- "Good" --> cand --> full
  full -- "rejected" --> rej
  full -- "accepted" --> best -- "needs tuning" --> refine --> refull --> abl --> close
  best -- "no refinement needed:<br/>student proposes,<br/>postdoc decides" --> abl
  bad --> next
  rej --> next
  close --> next
  next --> idea
  classDef open stroke-dasharray: 6 4
  class abl open
```

- **Agreement** (Plan L190-198): a new approach needs a posted intent, a pre-flight check
  and a note; the student proceeds unless the postdoc objects within its next two turns. A
  change of direction (Plan L277-286) waits for you; nothing else does. Whether new work
  you have not seen yet should have a spending limit is still open (Q8 of Q-PLAN-2).
- **Screen and verdict** (Plan L219-232): *Good* means it beats the baseline's mean by
  more than delta in every screening seed; *Engineer* means it needs tuning or a fix and
  goes back to trials and is screened again, within the approach's agreed budget and at
  most 5 times (your answer to Q-PLAN-8: the count counts screening verdicts, not trials,
  and is only a backstop); *Bad* means it stops. The student decides when to screen, but a
  screening report is due once the approach has spent half of its agreed budget; its next
  trial waits until the report is in (your answer to Q-PLAN-9).
- **Candidate and acceptance** (Plan L236-262; `nominate_candidate`, spec Section 5.2): the
  lab launches the challenger's and the current best's seeds on the hidden cases. The test
  is Welch's at the level `alpha * 6 / (pi^2 i^2)` for candidate i (D-038). The baseline
  is the first current best: it is refined at the start under the same limits as any
  accepted approach, by a student the postdoc assigns, and is not tuned again later (your
  answer to Q7).
- **Refinement** (your answers of 14 Dec 2026, Q-PLAN-2 Q2 to Q7): only an accepted approach
  is refined, to show what it can really do, so that a later approach is not judged better
  only because the current best was under-tuned. Your example: a new optimizer wins, but its
  hyperparameters still need tuning.
  - *Skipping:* some approaches need none, such as adding a weighting or a term to the
    loss. After acceptance the student proposes "refine" or "skip" with a reason, and the
    postdoc decides (the lead agent's rule for your "can be skipped if it is not
    necessary"; D-051).
  - *One round:* trials of variants on the working evaluation (for example a learning-rate
    sweep), then one comparison batch there: the chosen version against the current
    version, `acceptance.seeds` seeds each, run together. The approach's own student runs
    it.
  - *Limits:* at most 3 rounds or 20% of the pool, whichever comes first, for each accepted
    candidate; reading a digest does not renew it.
  - *The end:* the final tuned version gets one hidden full evaluation, in the same batch as
    the current version, counted against `budget.problem.full_evals`. It becomes the
    reference if its mean is better, with no acceptance test (Q4, Q5).
  - *Other students:* their candidates do not wait; each is tested against the current
    best's version at that moment, and the leaderboard records which (Q6).
- **Ablation and closing** (Plan L298-309). Once the approach is accepted and refined (or
  the refinement skipped), its parts are removed or replaced one at a time, each version
  compared with the full approach, to find which parts carry the gain. Example: a new
  optimizer that comes with a warm-up schedule and a new weight decay gives three
  ablations. The developer and the postdoc agree what to ablate; a different agent from the
  developer runs it, so that the developer does not confirm its own result (Plan L301).
  The result is Good or Refine (at most one Refine, kept only if better). Then the approach
  closes with a result card, four checks and a locked test set. Who runs the ablation now
  that every approach end brings a fresh agent, and from which budget, is Q-PLAN-13.
- **Next approach** is what the plan calls Stage 3 (Plan L265-275; your answer to Q1). It
  happens to one student slot when its approach ends, not to the whole lab at once: the fresh
  agent reads the handoff note and everyone's Good results and Bad logs, and agrees its next
  approach with the postdoc. A Bad approach on the revisit list can be chosen again, with a
  larger agreed budget than its first attempt had (your answer to Q9).

## Figure 3. Two students over time

```mermaid
sequenceDiagram
  participant A as Student A (loss function)
  participant B as Student B (optimizer)
  participant S as Scorer (lab side)
  participant L as Leaderboard
  Note over L: current best = tuned baseline
  par each student on its own schedule
    A->>A: trials, screen: Good
  and
    B->>B: trials, screen: Engineer, then Good
  end
  A->>S: candidate 1
  S->>S: A against the baseline, k seeds each, same batch
  S->>L: accepted: A is the current best
  loop refinement of A, if it needs it: at most 3 rounds or 20% of the pool
    A->>A: tune, compare with the current version on the working evaluation
  end
  A->>S: final tuned version: one hidden full evaluation with the current version
  S->>L: if its mean is better, it is the current best's reference
  B->>S: candidate 2, possibly while A is still refining
  S->>S: B against the current best at that moment
  S->>L: rejected: B is listed and ranked, A stays best
  B->>B: handoff note, fresh agent, next approach
  Note over A: ablation by a fresh agent (Q-PLAN-13), then closing
  A->>A: handoff note, fresh agent, next approach
```

- Candidate numbers count candidates on the problem from every student, so B's candidate
  is number 2 and is tested at a stricter level than A's (alpha-spending, Plan L256).
- A refined version is not a candidate and takes no number (your answer to Q4).
- Both students end in "next approach": when an approach is rejected, Bad or closed, the
  student writes its handoff note and a fresh agent takes its slot for the next idea (your
  rule of 14 Dec).

## When problems depend on each other

Problems in one project overlap: a result on one can change another, and one can be stalled
by an issue that another problem covers. The plan's channels already run across the whole
project, not inside one problem. Your answers to Q-PLAN-6 (14 Dec; all three (a), with two
additions) add a record that one problem waits on another, a look at every other problem
before a new approach, a rule for shared fixes, and meetings across problems; your answer to
Q-PLAN-7 lets a candidate be judged on a second problem it addresses, with a refund if it is
accepted there. Spec revisions R5-23 and R5-24 and decisions D-040 and D-041 carry the
details.

```mermaid
flowchart LR
  subgraph PA["Problem 1: broad and hard, several students"]
    A["Student 1"]
    A3["Student 3"]
  end
  subgraph PB["Problem 2"]
    B["Student 2"]
  end
  KF["Key finding:<br/>pushed to every student<br/>and the postdoc"]
  SUM["Completion summary:<br/>acknowledged by every student<br/>whose tags match"]
  PF["Pre-flight before a new approach:<br/>matches across the project, and<br/>every other open problem answered<br/>addresses, informs or unrelated"]
  PEND["Pending branch:<br/>shared code from any problem,<br/>usable before you merge"]
  REF["Bug fix: each problem's current<br/>best re-run with it, then<br/>used as the reference"]
  WAIT["Problem 2 waits on Problem 1:<br/>waits_on set by the postdoc or you,<br/>day clock stopped"]
  CLEAR["Postdoc asked to review:<br/>Problem 1 posts a finding, a summary<br/>or code, or a student says use<br/>Cleared at once if Problem 1 closes"]
  MEET["Meeting: a student may invite<br/>the authors of findings or<br/>reports it cites"]
  MOVE["Student 2 moves to Problem 1<br/>after its approach ends: proposed by<br/>the postdoc, agreed with the student<br/>If they disagree, the student's choice stands"]
  XN["Candidate also judged by<br/>Problem 2's evaluator<br/>Accepted: 25% of the approach's<br/>cost given back"]
  A --> KF --> B
  A --> SUM --> B
  A --> PEND --> B
  PEND --> REF
  B --> PF
  PF -->|addresses or informs| A
  B -->|Blocked request| WAIT
  KF --> CLEAR
  SUM --> CLEAR
  PEND --> CLEAR
  CLEAR -->|still blocked| WAIT
  B --> MEET --> A
  WAIT --> MOVE --> PA
  A -->|candidate that addresses Problem 2| XN
```

What the plan already provided:

- **Key findings** go to every student on the project and to the postdoc when they are
  found, and each student must answer ("use it", "stop or change course", "does not affect
  me", ...) before its next trial (Plan L325-360).
- **Completion summaries** carry tags for problems, components and method families; every
  agent whose tags match must mark it "affects me" or "does not affect me" before its next
  new approach (Plan L403; spec `report.tags`).
- **The pre-flight search** before each new approach covers the intents, findings, reports
  and idea log of the whole project (Plan L439).
- **Shared code** from any problem reaches every student through the pending branch before
  you merge it; a bug fix is announced as a finding (Plan L955-974).
- **The postdoc** hears a student that is *Blocked* or has an *overlap* it could not settle
  (Plan L408-420).
- **A result that affects others** goes to you in a live meeting (Plan L516).
- **Budget** cannot move between problems without you (Plan L285).

What your answers add:

1. **Looking at the other problems before a new approach** (your addition).
   - *What the student sees:* the pre-flight also returns every other open problem of the
     project, with its question, current best, what it waits on and its open *Blocked*
     requests.
   - *What the student answers:* for each one, `addresses` (the approach is shaped to help
     that problem too), `informs` (that problem changed the approach's direction) or
     `unrelated`, with a reason.
   - *What follows:* an `addresses` or `informs` answer tells the postdoc and the students
     on that problem at once, and the closing report must tag that problem, so its students
     must acknowledge the result.
2. **A problem that waits on another (P1).** The postdoc, or you in the console, sets
   `waits_on` on the waiting problem, naming the problem and the issue.
   - *While it waits:* the problem's calendar-day clock stops, its students move to other
     open work on it, the digest shows what it waits on and for how long, and the postdoc
     may propose that a student move to the blocking problem (item 6).
   - *Clearing it* (your addition): the lab asks the postdoc to review the entry each time
     the blocking problem posts a key finding or completion summary or puts code on the
     pending branch, and each time a student on the waiting problem answers "use it" or
     "test it" to a finding from that problem. The postdoc clears it, or keeps it with a
     reason. When the blocking problem closes, the lab clears the entry itself and tells
     the postdoc. Clearing restarts the day clock.
3. **A shared bug fix (P2).** When a bug fix that changes results reaches the pending
   branch, the lab re-runs each problem's current best with the fix, and that run becomes
   the reference, without an acceptance test (a stronger reference only makes the lab
   stricter). Optional capabilities stay off unless a run turns them on, so for them the
   rule that a report names the unmerged code it used (Plan L966, L968) is enough. The
   spec will carry this with the pending-branch section, which is not written yet.
4. **Meetings across problems (P3).** A student may invite the authors of findings or
   reports that its meeting's evidence cites, whatever their problem, within its meeting
   allowance.

5. **A candidate judged on a second problem** (your answer to Q-PLAN-7). An approach still
   belongs to one problem, whose pool pays its trials. If its intent answered `addresses`
   for another problem, its student may also nominate a commit there: that problem's
   evaluator and acceptance rule judge it against that problem's current best, and the
   hidden run uses that problem's candidate numbering and full-evaluation count. If the
   acceptance rule accepts it there, the lab gives back 25% of the node-hours and trials
   charged to the approach, to the student's allocation and the approach's own pool, "as a
   reward and to cover the costs of solving a different issue as well"
   (`budget.cross_problem_refund_share`; spec R5-24, log D-041).

6. **A student moves to another problem** (your rule of 14 Dec 2026). A problem can be broad
   enough for several students, and a time can come when problem P cannot progress until
   problem Q is solved. A student may then move to Q, only between approaches (after its
   approach is closed, Bad or rejected).
   - *Who starts it:* the postdoc proposes the move, with a reason (spec tool
     `propose_move`).
   - *Agreement:* the student accepts or declines, with a reason (`answer_move`); they may
     discuss it first. If they still disagree, the student's choice stands, as for a
     disagreement over an approach (Plan L196), and the decision log and the digest show it
     to you.
   - *Budget:* the student's unspent allocation on P returns to P's pool, and the postdoc
     allocates it a share of Q's pool. No budget moves between problems, so you are not
     needed (Plan L285).
   - *Its memory:* the student writes its handoff note as at every approach end. Moving to
     the problem its own problem waits on, it keeps its conversation; any other move brings a
     fresh agent (your answer to Q-PLAN-10, option (c), confirmed in Q-PLAN-11).

## What changed in my description

- Earlier I described Stage 3 with ScientistTwo's rounds (Nam et al., 2026,
  arXiv:2609.19644, Section 3.3) and called it "tournament selection". That phrase is
  only an analogy in the plan's Connections section (Plan L1522); the lab has no
  tournament and no lab-wide round. ScientistTwo runs one idea pipeline in rounds because
  it has no parallel students; the lab replaces the rounds with students working in
  parallel.
- What carries over from ScientistTwo's evolver is the input to a student's next choice:
  the Good results and the Bad failure logs of everyone on the problem (Plan L270).

## Open points

These are the open questions that change the figures, copied here so they sit next to
them. `docs/notes/questions/open.md` is the source of truth: if the two differ, it wins, and
your answers are recorded there. The recommended option is in bold, and the build follows
it until you answer. Your answers to Q1 to Q7 and Q9 of Q-PLAN-2 are in
`docs/notes/questions/answered.md`.

### Q8 of Q-PLAN-2. Should new work you have not seen yet have a spending limit, and in what form?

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

### Q-PLAN-13. Who runs an accepted approach's ablation, and from which budget?

- **Asked by:** lead agent, 2026-12-14, after your question "Give me more detail about where
  the ablation comes into play. Do students run ablations on approaches?"
- **What an ablation is.** Once an approach is accepted (and refined, if needed), the lab
  learns which of its parts carry the gain by removing or replacing them one at a time and
  comparing each version with the full approach (Plan L298-304, Stage 4). Example: a new
  optimizer that comes with a warm-up schedule and a new weight decay gives three
  ablations: without the warm-up, with the old weight decay, and with the old optimizer but
  the rest kept. ScientistTwo produced 5 to 6 ablations per paper (Nam et al., 2026,
  arXiv:2609.19644, Appendix B, Table 15, as cited in Plan L300). The output is which parts
  matter and a simplified approach.
- **Where it comes in** (Plan L298-309):
  1. *Plan:* the developing student and the postdoc agree which parts to ablate.
  2. *Run:* a different student from the developer runs the ablations, so that the
     developer does not confirm its own result (the plan marks this **Proposed**).
  3. *Verdict:* Good or Refine. A Refine happens at most once and is kept only if a
     comparison judges it better; it counts as one of the 3 refinement rounds if any are
     left (Q2).
  4. *Close:* a result card; four checks (the scores are re-derived, the task specification
     was followed, the references are verified, the written method is compared with the
     code; ScientistTwo Section 4.2, Table 7, as cited in Plan L307); and the final number
     from a locked test set that agents cannot read.
- **So yes, students run ablations.** With only one student, a fresh agent runs them
  (consistency item C-51, settled in the spec).
- **What is open.** The plan was written before your rule that a fresh agent starts at
  every approach end (D-049). "A different student" then meant another student who would
  interrupt its own approach. Now any fresh agent has none of the developer's conversation,
  so it is already independent. Two more points are not settled. The plan does not say whose
  budget pays for ablations. It also does not say whether an approach that changes a single
  part needs one: if its branch changes nothing else, its acceptance test already compared
  it with the current best without that part.
- **Options:**
  - (a) **The ablation is its own piece of work on the problem.** After refinement (or a
    skip), the developer and the postdoc agree the ablation plan. The developer then
    updates the handoff note and its approach ends. The next fresh agent on the problem
    that the postdoc assigns (in any slot, the developer's own included) runs the
    ablations, the one Refine if any, and the close. Its budget is agreed with the postdoc
    from the pool, as for an approach. For an approach that changes a single part, the
    postdoc may record that no ablation is needed.
  - (b) As the plan reads: a student busy with another approach pauses it, runs the
    ablations and returns. Its conversation grows, and its own approach stalls.
  - (c) The developer runs its own ablations before its approach ends. The four checks and
    the code reviewer are the independent checks. Fewer handovers, but this drops the
    plan's guard against self-confirmation.
- **Recommendation:** (a). It keeps the plan's independence at no extra cost and fits your
  replacement rule. It is also where readable code and the handoff note get tested: if the
  fresh agent cannot run the ablations from the code and the note, that is a finding. This
  is my reasoning, not a measurement.

Other open questions in `open.md` that change this flow (not copied here):

- **Q-PLAN-12.** Keep the one exception to replacing a student after each approach (a move
  to the problem its own problem waits on)?
- **Q-SESS-1.** Should the postdoc also be replaced from time to time? Updated for your
  reason for replacing students.
- **Q-PLAN-4.** The acceptance test: C-14 (Welch's test exceeds its level when the two
  spreads differ; explainer in `research/2026-12-14_acceptance_rule_explained.md`), C-12
  and C-34.
- **Q-BUDGET-1.** What a trial's budget check compares.
