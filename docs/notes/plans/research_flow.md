---
kind: plan
area: research flow
status: draft; open points are Q-PLAN-2 items 1 to 9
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
  are proposals still waiting for your answer; their labels Q1 to Q9 are the item numbers
  of Q-PLAN-2 in `docs/notes/questions/open.md` (listed under "Open points" at the end).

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
  works on one problem, for all its approaches to that problem, which can take days to
  weeks; several students may share a problem. When a student has finished its problem,
  the lab manager ends that session and starts a **fresh agent** in the slot for the next
  problem (Plan L757, your decision of 13 Dec 2026). Only written material carries over:
  reports, findings, idea notes, code, the library and a handoff note; the conversation
  does not (Plan L769).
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
  S["Lab-side scorer<br/>hidden full evaluation:<br/>candidate and current best,<br/>k seeds each, same batch,<br/>then the acceptance test"]
  S --> L["Leaderboard<br/>every candidate, ranked,<br/>marks the current best"]
  L -.->|rank and rounded score only| A & B & C
  S -- "accepted" --> R["Refinement of the accepted<br/>approach (Q2 to Q7)"]
  R -- "tuned version becomes<br/>the reference" --> L
  classDef open stroke-dasharray: 6 4
  class R open
```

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
  trials["Trials: as many as the student's<br/>allocation allows, reported to no one"]
  screen["Screen: cheap version, 3 seeds,<br/>working evaluation"]
  verdict{"Verdict: student proposes,<br/>skeptic audits, postdoc decides"}
  bad["Bad: stops, failure log kept,<br/>best ones go on the revisit list (Q9)"]
  cand["Candidate: the student names a commit,<br/>it gets number i on the problem"]
  full["Hidden full evaluation and<br/>acceptance test at the level for candidate i"]
  rej["Rejected: listed and ranked<br/>on the leaderboard"]
  best["Accepted: the new current best"]
  refine["Refinement: at most 3 rounds or<br/>20% of the pool, whichever first (Q2 to Q7)"]
  abl["Ablation, by a different student:<br/>which parts carry the gain"]
  close["Close: result card, four checks,<br/>locked test set"]
  next["Next approach (Stage 3, Q1):<br/>read the Good results and Bad logs<br/>on the problem, choose the next idea"]

  idea --> note --> agree --> trials --> screen --> verdict
  verdict -- "Engineer (at most 2 more tries)" --> trials
  verdict -- "Bad" --> bad
  verdict -- "Good" --> cand --> full
  full -- "rejected" --> rej
  full -- "accepted" --> best --> refine --> abl --> close
  bad --> next
  rej --> next
  close --> next
  next --> idea
  classDef open stroke-dasharray: 6 4
  class refine,next,bad open
```

- **Agreement** (Plan L190-198): a new approach needs a posted intent, a pre-flight check
  and a note; the student proceeds unless the postdoc objects within its next two turns. A
  change of direction (Plan L277-286) waits for you; nothing else does.
- **Screen and verdict** (Plan L219-232): *Good* means it beats the baseline's mean by
  more than delta in every screening seed; *Engineer* means it needs tuning or a fix and
  gets at most two more tries; *Bad* means it stops.
- **Candidate and acceptance** (Plan L236-262; `nominate_candidate`, spec Section 5.2): the
  lab launches the challenger's and the current best's seeds on the hidden cases. The test
  is Welch's at the level `alpha * 6 / (pi^2 i^2)` for candidate i (D-038). The baseline
  is the first current best, tuned before any candidate (consistency item C-08).
- **Refinement** (your answers of 14 Dec, Q-PLAN-2): only an accepted approach is refined,
  to show what it can really do, so that a later approach is not judged better only
  because the current best was under-tuned.
- **Ablation and closing** (Plan L298-307).
- **Next approach** is what the plan calls Stage 3 (Plan L265-275). It happens to one
  student when its approach ends, not to the whole lab at once.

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
  loop refinement of A: at most 3 rounds or 20% of the pool (Q2 to Q5)
    A->>S: tuned version against the current version
    S->>L: if better, the tuned version is the reference (Q4)
  end
  B->>S: candidate 2, possibly while A is still refining (Q6)
  S->>S: B against the current best at that moment
  S->>L: rejected: B is listed and ranked, A stays best
  B->>B: next approach (Q1)
```

- Candidate numbers count candidates on the problem from every student, so B's candidate
  is number 2 and is tested at a stricter level than A's (alpha-spending, Plan L256).
- A refinement comparison is not a candidate and takes no number (proposal, Q4).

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
  subgraph PA["Problem 1"]
    A["Student 1"]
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
     may move a student slot, as a fresh agent, to the blocking problem.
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

These are the points still waiting for your answer. Each is written out, with options and
a recommendation, in Q-PLAN-2 of `docs/notes/questions/open.md` (kept in one place so each
answer is recorded once). Their labels in the figures:

| Label | Short title |
| --- | --- |
| Q1 | What Stage 3 is in a lab with no rounds |
| Q2 | What one refinement round is |
| Q3 | Whose budget refinement uses, and when it renews |
| Q4 | How a refined version becomes the reference |
| Q5 | Which cases refinement is judged on |
| Q6 | Whether others' candidates wait during a refinement |
| Q7 | Whether the baseline is refined under the same rule |
| Q8 | The safety net for missed direction changes (not in a figure: it limits new approaches before you have seen them) |
| Q9 | When the revisit list is screened again |
