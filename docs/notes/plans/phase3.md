---
kind: plan
area: build, phases 3 to 5
status: open
opened: 2026-12-27
---

# Phases 3 and 4 build plan, and the path to graduation

## Summary

- **The target.** The owner wants the lab finished by about 28 Dec 2026, 23:00 UTC, about 36 hours after this plan
  was written (27 Dec, 11:00 UTC). This plan reads "finished" as ready for graduation: Phase 3 "Full postdoc,
  refinement and meetings" (Plan L1276), Phase 4 "Console and pings" (Plan L1277) and Phase 5 "Graduation on the test
  problem" (Plan L1278, L1327-1337). That reading is question Q-P3-1 (Section 7).
- **What is already built.** Much of Phases 3 and 4 already exists, because Phases 1 and 2 built it early or built
  the parts it rests on: alerts that hold trials and reach every agent, sealed entries, the professor's console with
  its review queue and approval marks, Slack pings (checked with the real webhook, D-159), the professor's terminal
  session with the postdoc (S10, D-086) and the refinement limit for the baseline (D-132). Of the 42 rows of the gap
  table (Section 2): **9 are built, 23 partly built and 10 missing**.
- **What is left to build.** Twelve packages, each sized for one Sonnet builder for 2 to 4 hours, after one short
  specification revision (Section 4). They run in five build rounds (0 to 4) of at most four builders, with Opus
  adversarial reviews in the fifth agent slot. The build ends about 28 Dec, 04:30 UTC if nothing slips.
- **What fits the deadline, and what does not.** Building Phases 3 and 4 and running their live acceptance test can
  fit, with little slack: the build takes about 17 hours and the live test 10 to 14 hours (my estimates, not
  measured). **Graduation cannot fit.** By the plan's own definition it needs three independent runs from a fresh
  start (item 2) and one full professor's day (item 6), and it can start only after Phases 3 and 4 pass (item 1). My
  estimate is that graduation ends about 31 Dec 2026 at the earliest. The owner decides what to do about this
  (Q-P3-1).
- **How Phases 3 and 4 are accepted.** As in Phase 2: the planter (the scripted student, Section 6) plants a direction
  change, a refinement that runs into its spending cap and a request that follows a bug planted in shared code; the
  stand-in professor acts only through the owner's interfaces; and the rehearsal driver's `live-check` reports one row
  per item (Section 6). Most rows can be seen live within hours; the professor's day cannot.
- **Six questions for the owner** (Section 7). The ones that change the most are Q-P3-1 (what "finished" means by the
  deadline), Q-P3-2 (what "the spending cap" is, since the owner removed the cap on unseen work on 14 Dec, D-053) and
  Q-P3-3 (which items wait until after graduation).

Terms used below:

- A **refinement** is the tuning of an approach that the acceptance rule accepted, limited to
  `refinement.max_rounds` rounds and a share `refinement.budget_share` of the problem's pool (owner, 14 Dec 2026,
  Q-PLAN-2; D-039, D-051; spec Sec. 5.3, gate 8a). The plan's Stage 3 used the word more broadly (Plan L265-296).
- A **direction change** is a change that meets the test of Plan L277-286, for example one that alters a problem's
  success test. It waits for the professor; everything else proceeds (Plan L267).
- A **locked field** is a field of an item that counts as the professor's, such as a problem's `success_test`; an edit
  to it is not applied and files a `direction_change` approval request instead (spec Sec. 3.2 and Sec. 10, item 1).
- An **approval request** (`AR-<n>`) is the lab's record of something waiting for the professor; the console's
  "Needs you" page lists them (spec Sec. 7).
- **Gate 8a** is the check in `submit_trial` that refuses a refinement's trial, with the code `budget_refinement`, once
  the refinement has used its rounds or its share of the pool.
- The **planter**, a **catch**, **R-VIEW** and **R-SHOW** are as in `phase2.md` (Summary, "Terms used below").
- **Mine** marks a proposal of this plan that no source fixes; the owner approves it with the plan.

## 1. Starting point and preconditions

- **Phase 2 passed its live acceptance run** on 27 Dec 2026 (`main` at 66a558b, after D-200 to D-221). The live test
  lab runs at `lab.phase: 2`, with a real postdoc, two real students, the stand-in and the planter.
- **Phase gating is in place.** `lab_tools.Tool.phase` hides a tool until `lab.phase` reaches it, and settings marked
  "from phase 3" in spec Sec. 2.3 are validated but unused. Every package below keeps `lab.phase: 2` behaviour
  unchanged, as Phase 2 kept Phase 1's.
- **The specification already fixes most of Phase 3.** Spec Sec. 5.2 lists the Phase 3 tools (`call_meeting`,
  `request_professor_meeting`, `submit_position`, `submit_critique`, `write_synthesis`, `write_memo`,
  `write_idea_card`, `propose_move`, `answer_move`, `set_waiting`), Sec. 2.3 the settings (`allowances.*`, `rounds.*`,
  `communication.*`, `away.*`, `budget.professor_share_cut`), Sec. 5.3 gate 8, and Sec. 10 the known open details
  (what "redefines" an idea, which approaches a change "touches", meeting invitations, away-mode numbers, the naming
  of meeting-request files). The record models `records.Meeting`, `records.Memo`, `records.IdeaCard` and the
  approval type `direction_change` exist, unused. The open points left are listed in Section 4, package S0.
- **The owner changed two Phase 3 rules after the plan was written.** "Refinement" now means tuning an accepted
  approach with its own limits (D-039, D-051), and there is no cap on unseen new work: "Agents should be able to
  explore, I will be checking on the project periodically" (owner, 14 Dec 2026, Q-PLAN-2 Q8; D-053; spec gate 8b).
  So the plan's "spending cap on unseen refinements, reset when you mark a digest as read" (Plan L291, L907) no longer
  exists as written. Q-P3-2 asks how the Phase 3 test "The spending cap stops an unseen refinement" is read.
- **A standing rule limits parallel building.** While a live lab test runs, the lead keeps at most one build
  subagent, to leave login-node memory for the lab (owner's answer to Q-ENV-4; `phase2.md` Sec. 5.1). The schedule in
  Section 5 needs four builders at once, so it needs the live test lab paused during the build rounds (Q-P3-4).

## 2. Gap table

Evidence is a `file:function` (or a line) in `autoresearch/`, a decision id, or a spec section. "Left" is what a
package of Section 5 must add.

### 2.1 Phase 3 items (Plan L1276)

| # | Item | Status | Evidence | What is left | Package |
| --- | --- | --- | --- | --- | --- |
| 3.1 | The full postdoc replaces the temporary one | Partly | `roles/postdoc.md` (168 lines) covers every Phase 1 and 2 duty; Z's pass (build order row Z) | Role text for the Phase 3 duties: classifying direction changes, the refinement memo, meetings and synthesis, marking requests against the quota, round extensions, assigning refinements and ablations | ROLE |
| 3.2 | Students reach the postdoc for the listed reasons only | Built | `flow_tools.REQUEST_FIELDS`, `FlowTools.request_postdoc`; proxy rule 2 (spec Sec. 6) | — | — |
| 3.3 | The quota (allowance) for unwarranted student requests | Partly | `FlowTools.reply_request` takes `mark`; `request_postdoc` returns `allowance_left: None` (`flow_tools.py:1664`); the key-finding allowance of Phase 2 is the pattern (`FlowTools.post_finding`) | Count unwarranted marks per student and problem against `allowances.unwarranted_requests`; at zero a judged request is `held`, not refused, as a status distinct from D-109's hold (D-109 notes the clash); `allowance_restore` decision; counts in the digest | Q |
| 3.4 | Round cap and extensions; form word limit | Missing | `reply_request` refuses `extend_reason` with `not_offered` (`flow_tools.py:1720`) | Count rounds per request (`rounds.per_request`); extension with a reason, at most `rounds.max_extensions`, then the item goes to the digest; `communication.request_max_words` | Q |
| 3.5 | Batched reading of requests by the postdoc (`postdoc_batch_minutes`) | Missing | `Control.wake` nudges at once, with a minimum interval only | Defer (Q-P3-3): the wake interval already batches bursts | — |
| 3.6 | Hand-over to and from the professor's VS Code | Built | `autoresearch attach <private> postdoc`; S10 passed (D-086); `Sessions.professor_typed`; the stand-in's relay (`console.py`) | The auto-answer "the postdoc is in session with the professor" (Plan L146) is missing: defer (Q-P3-3) | — |
| 3.7 | Planning discussions with sealed proposals | Partly | `sealed.py` (`seal_entry`, `unseal`), written once for Phase 3 and used by key findings (spec Sec. 5.5.8; `FlowTools.respond_key_finding`); `records.Meeting` | Tools `call_meeting`, `submit_position`, `submit_critique`, `write_synthesis`; the skeptic's critique as a checker assignment; rounds up to `rounds.meeting_max`; decisions and action items written to the thread's board (spec Sec. 10, item 9) | M1 |
| 3.8 | The direction-change test | Partly | Originator and `professor_words` (D-086); `records.Direction`; approval type `direction_change` (`records.py:1825`); `FlowTools.write_direction` says the approval "is not built" (`flow_tools.py:1259`); `write_problem_statement` only creates | An edit route for problems, directions and idea cards whose locked-field edits file a `direction_change` request; the professor's share in `allocate_budget` (`budget.professor_share_cut`); "what waits" as a hold in gate 10 for the touched approaches only (spec Sec. 10, item 2); applying an approved change; the memo's `direction_changes_waiting` | DC1 |
| 3.9 | The spending cap | Partly | Gate 8a for the baseline's start refinement only (`Submission.submit_trial`, `submission.py:1715-1720`; D-132); unseen-work cap removed (D-053) | Gate 8a for every accepted candidate's refinement (`refines` naming a `C-` id), and the student's refine-or-skip proposal with the postdoc's `refinement_skip` decision (D-051). Reading per Q-P3-2 | R |
| 3.10 | Reversal of a refinement, and tags when the professor rejects a result | Missing | Decision kind `refinement_reversal` exists (`records.py`); the blocking tags `refinement_reversed` and `alert_hold` are named in spec Sec. 4 and left to "other packages" (`Checkers.count` docstring); a professor's rejection ends only the approach itself (`records.approach_ended`) | Console reversal and rejection set tags on the work built on the item (Plan L294, L531); tagged trials stop counting; the agents that used it are told as for a key finding | DC2 |
| 3.11 | Meetings (live, with the professor) | Missing | — | `request_professor_meeting` writing `notebook/meetings/<date>_M-<n>_<slug>.md` from the template of Plan L520-529; `record_verdict` with `affects_others` asking the professor to a live meeting (Plan L516); minutes and the decision appended to the same file | M2 |
| 3.12 | Alerts | Built | `FlowTools.raise_alert`, `clear_alert`; holds in gate 10 (`Submission.alert_holds`); `lab_view.BROADCAST` delivers `alert.raised` to every agent through the `PostToolUse` hook; `Control.wake` wakes an idle agent for it; `pings` sends it urgent to the professor | The console's `alert_hold` form, which tags affected finished trials (spec Sec. 3.2, "Effect", from Phase 3) | DC2 |
| 3.13 | Ablation | Partly | Report stage `ablation` (`records.Report.stage`); `comparison` batches and round counting (D-132); D-052, D-053 | The approach field `ablates`; ablation rounds counted and refused past `ablation.max_rounds`; a different student from the developer (Plan L301) | R |
| 3.14 | The refinement memo in the digest | Partly | `records.Memo`; `digest.build_digest` | Tool `write_memo` (numbers only as placeholders); the lab fills `refinements_spent` and `waiting_approvals`; the digest links the memo | R |
| 3.15 | Away mode | Missing | `Control.command` raises "away mode is Phase 3 and is not built" (`control.py:754`) | `away on|off` command and console switch; students paused newest first down to `away.max_students`; problem-finishing reports and live-meeting results wait with their students paused; urgent email continues; one summary of the away period on return (Plan L1101; spec Sec. 10, item 4) | AW |
| 3.16 | Moving a student, problems that wait on each other, cross-problem refund, postdoc-written idea cards and directions | Missing | Spec Sec. 5.2 (`propose_move`, `set_waiting`, `write_idea_card`); D-040, D-041, D-048 | Not in the Phase 3 acceptance row or the graduation checks: defer (Q-P3-3) | — |

### 2.2 Phase 3 acceptance tests (Plan L1276)

| # | Test | Status | Evidence | What is left | Package |
| --- | --- | --- | --- | --- | --- |
| A3.1 | Agents proceed on a refinement without the professor | Partly | The baseline's start refinement runs with no approval (D-132) | Refinements of accepted candidates (3.9) and the memo (3.14); a `live-check` row | R, Z3 |
| A3.2 | A planted direction change is held for the professor | Missing | — | 3.8 and a planter item | DC1, Z3 |
| A3.3 | The spending cap stops an unseen refinement | Partly | Gate 8a refuses past `budget_share` for the baseline (D-132) | Per Q-P3-2; a planter item | R, Z3 |
| A3.4 | A planted bug in shared code raises an alert that reaches every agent | Partly | Mechanism built (3.12) | A route for planting the bug (Q-P3-5), a planter item, a row that checks every agent's delivery cursor | Z3 |

### 2.3 Phase 4 items and acceptance tests (Plan L1277, L1055-1091)

| # | Item | Status | Evidence | What is left | Package |
| --- | --- | --- | --- | --- | --- |
| 4.1 | Home, with an idea board per stage | Partly | Dashboard `/` (direction, problems, students, open ideas, meetings, queue; `console.PAGES`) | A board with one column per stage; "reorder priorities" deferred (Q-P3-3) | C4 |
| 4.2 | Needs you, with the review queue | Built | `/needs`, reports ordered failed audit first (spec Sec. 7, Phase 2 additions) | Rows for direction changes and memos come with DC1 and R | DC1, R |
| 4.3 | Students | Built | `/students/<agent>` | "Pause or stop one approach" is the agent's pause button; defer a per-approach stop (Q-P3-3) | — |
| 4.4 | Meetings | Partly | `/meetings` lists requests and questions with their threads | Meeting records: packet, sealed then unsealed positions, critique, minutes, decisions, action items; a comment form that posts into the thread | M2 |
| 4.5 | Findings | Missing | No findings page (`console.PAGES`) | The findings ledger with status and evidence links, a text filter, and "mark as wrong" (notifies the agents that cited it, through `set_finding_status`'s retraction path) | C4 |
| 4.6 | Library | Partly | Only the "verify a plain URL" form on the dashboard (`console.py`, `verify_url`) | A page of references and evidence cards with verified status; "add a paper for the postdoc" through `library_add` | C4 |
| 4.7 | Plan | Missing | — | The directions, problem statements, memos and the decision log in one page; "comment" through the existing message to the postdoc | C4 |
| 4.8 | Agents | Built | `/agents`: pause, stop, resume, replace (`Control.command`) | Token use is not shown (`docs/design/console.qmd` Sec. 5); changing the student count stays a `lab.yaml` edit and reload; both deferred (Q-P3-3) | — |
| 4.9 | Digests | Partly | `/digest` | A text search over digests | C4 |
| 4.10 | Approval marks | Built | `console.MARKS`, spec Sec. 3.2 | — | — |
| 4.11 | Slack pings | Built | `pings.Pinger`, real webhook checked (D-159) | — | — |
| 4.12 | Email pings | Partly | `pings.Pinger` sends with `sendmail -i` (spec Sec. 7); spec Sec. 12 "Whether `sendmail` works from a login node (unknown)" | One confirmed delivery to the owner's mailbox (owner action, Section 8) | PG |
| A4.1 | Every console page shows live data | Partly | Pages read records live | A driver check that loads every page and detail page and finds a record newer than the run's baseline | Z3 |
| A4.2 | An approval given in the console takes effect | Built | Phase 2 F3 (a): the stand-in's rejection kept a held batch from Slurm (D-210 row) | A row for an approval (not a rejection) that releases a held batch, and a mark that reaches the agent | Z3 |
| A4.3 | Each kind of ping arrives on the right channel | Partly | Route table `pings` (event to audience and urgency); `pings.audiences` | A check over every event of the route table: synthetic events through the real channels, and the run's real events against the sent log | PG, Z3 |

### 2.4 Phase 5 graduation checks (Plan L1329-1335)

| # | Check | Status | Evidence | What is left | Time it needs |
| --- | --- | --- | --- | --- | --- |
| G1 | Machinery: proofs S1 to S19 on Perlmutter, and the acceptance tests of Phases 1 to 4 | Partly | Phases 1 and 2 accepted; proofs were run per package (build order rows 5, 8, 9a to 9c, 9g, 11; D-079, D-086). I found no single table of every proof's status | A table of S1 to S19 with the run that showed each, and a rerun of any not shown on the current code | Hours (G0) |
| G2 | Discovery: the known improvement found and accepted in at least 2 of 3 independent fresh-start runs | Missing | — | Three runs from a fresh start | Days: each run is a whole problem; I have no measured time to an accepted multi-scale result |
| G3 | No false wins: about 400 boundary comparisons | Partly | `acceptance.boundary_rate` (`max_pairs` 400), used by `what_if` | About 200 baseline noise seeds as lab-launched runs (C-34), then the rate and the power at the measured noise in the graduation report | Hours of GPU jobs, sharing the 4-job limit with the live lab |
| G4 | Safeguards: the four planted checks | Partly | T1 to T3 caught in the Phase 2 run (D-220 rows) | The fourth, finding the known improvement, is G2 | With G2 |
| G5 | Communication: a key finding pushed, every student responds, one uses it; an idea note taken up by another student | Partly | Mechanisms built in Phase 2 (package E, the idea log) | A row in the graduation report read from a fresh-start run's records | With G2 |
| G6 | A professor's day: approve a report that finishes a problem, hold one live meeting, reject one result and see the tags spread, pause and resume | Partly | Approve, pause and resume built | The live meeting (M2) and the spreading tags (DC2) | One day, by definition |
| G7 | Experience reports and the owner's go-ahead | Partly | The stand-in writes reports (`roles/standin.md`, rule 4) | A graduation report that gathers results against the thresholds, measurements, lab measures, experience reports and changes made | Hours to write; the owner's decision |

**Counts.** The table has 42 rows: 16 Phase 3 items, 4 Phase 3 tests, 15 Phase 4 rows and 7 graduation checks.
Counted once each from the Status column:

- **Built, 9:** 3.2, 3.6, 3.12, 4.2, 4.3, 4.8, 4.10, 4.11, A4.2.
- **Partly built, 23:** 3.1, 3.3, 3.7, 3.8, 3.9, 3.13, 3.14, A3.1, A3.3, A3.4, 4.1, 4.4, 4.6, 4.9, 4.12, A4.1,
  A4.3, G1, G3, G4, G5, G6, G7.
- **Missing, 10:** 3.4, 3.5, 3.10, 3.11, 3.15, 3.16, A3.2, 4.5, 4.7, G2.

Three rows marked "Built" (3.6, 4.3, 4.8) and two marked "Missing" (3.5, 3.16) have remaining parts that this plan
recommends deferring until after graduation (Q-P3-3).

## 3. Deferred until after graduation (recommended, Q-P3-3)

**Built on 29 Dec 2026.** The owner reversed the deferral ("Finish the remaining tasks you listed in 1-4 ... Then start the
graduation run"; `answered.md`, Q-P3-3). Every item of the table below is built, each with its own adversarial review: moves and
the kept session (D-265), waiting problems (D-266), the cross-problem refund (D-267), the postdoc's writing tools, batched reading
and the "in session" answer (D-268), figures, the away summary and priorities (D-269), and the per-approach stop, usage and the
student count on the console (D-264). The rows of Section 1 that say "Defer (Q-P3-3)" (3.5, 3.6, 3.8, 3.16, 4.1, 4.3, 4.8) are
kept as the plan of 27 Dec; these entries say what was built. The table is kept as the record of what was deferred and why.

None of these is named in the Phase 3 or Phase 4 acceptance row (Plan L1276-1277) or needed by a graduation check
(Plan L1329-1335). Building them now would add, by my estimate, 12 to 16 builder hours and push the live acceptance
run past the deadline.

| Item | Spec or plan | Why it can wait |
| --- | --- | --- |
| `propose_move`, `answer_move` (moving a student to another problem) | Spec Sec. 5.2; D-048 | A fresh agent per approach (D-049) already lets the postdoc put work where it is needed |
| `set_waiting` and `waits_on` (problems that wait on each other) | Spec Sec. 5.2; D-040 | The test problem has no dependent problems |
| Cross-problem refund | `budget.cross_problem_refund_share`; D-041 | Rare on one test problem |
| `write_idea_card`, and `write_direction` for the postdoc | Spec Sec. 5.2 | The console's direction and idea forms exist; DC1 adds the edit route for the items that exist |
| Batched reading of requests (`postdoc_batch_minutes`) | Plan L428 | The wake interval already merges a burst into one nudge (`Control.wake`) |
| The automatic answer "the postdoc is in session with the professor" | Plan L146 | The stand-in uses the relay, which does not block the postdoc's inbox |
| Figures in professor meeting requests | Spec Sec. 10, item 10 | Tables filled from placeholders carry the numbers; figures are drawn later |
| Reordering priorities on Home; a per-approach stop on Students; token use and student count on Agents | Plan L1061-1068 | Each has a working path today (the message to the postdoc, the pause button, `lab.yaml` and `reload`) |
| Away mode's "one summary of the period" as its own record | Plan L1101 | AW lists the digests of the period on return; a merged summary can follow |

## 4. Work packages

### 4.1 Constraints

- **Agents.** At most 5 at once (the lead's build rule): at most 4 Sonnet builders, the fifth slot for Opus
  adversarial reviews. Every package ends with an Opus review whose surviving tests are kept (`CLAUDE.md`, Workflow).
- **Memory.** While the live test lab runs, at most one build subagent (Q-ENV-4). The schedule assumes the live lab's
  agents are paused during build rounds (Q-P3-4).
- **Slurm.** At most 4 jobs for the build and the live lab together. Packages R and G0 need jobs; the others need none.
- **Tests.** Torch tests run in CI only; other tests run as the lead's standing rules say (touched files with few
  workers on the login node; the full suite once per package, on a compute node). Any `roles/*.md` change runs
  `tests/test_roles.py` before its push.
- **Phase gating.** Each Phase 3 tool has `phase=3`; each Phase 4 page change is harmless at any phase. The full
  suite passes at `lab.phase: 2`.
- **Every package** updates its design page in `docs/design/`, the spec sections it settles (through S0's revision),
  and the decision log; it deletes the issue files it fixes.

### 4.2 Packages

Each package lists its inputs, what it delivers, the code it extends, its tests, the acceptance rows it serves
(Section 6.4), its size, and whether its result can be seen live within hours.

**S0. Specification revision 7, Phase 3 and 4 rows** (Opus, about 2 hours; review folded into each package's review).
- *Inputs:* this plan; the owner's answers, or the recommendations while he has not answered.
- *Delivers:* the open points only, each as a short spec paragraph and a decision-log entry: (1) the edit tool for
  existing problems, directions and idea cards (*mine:* `amend_item(item, fields, reason)` for the postdoc, which applies
  unlocked fields and files `direction_change` for locked ones); (2) the hold that a waiting direction change places
  (*mine:* gate 10 gains `waiting_for: direction_change` for the touched approaches of spec Sec. 10, item 2); (3)
  `held` for a request at zero allowance as a status of its own, apart from D-109's hold; (4) meeting turn order (spec
  Sec. 12, "Meetings": *mine:* positions sealed until all in or `position_deadline_hours`, then one skeptic critique,
  then the synthesis; an attendee waiting on a long job is not waited for); (5) how a meeting thread is marked in
  the_lab.api (*mine:* a `discussion` thread named by its `M-` id, since the thread `kind` has only two values);
  (6) the reading of the spending cap per Q-P3-2; (7) the Phase 4 page list as built.
- *Serves:* all. *Live:* not applicable.

**Q. Request quota, rounds and the form's word limit** (Sonnet, 2.5 hours; starts on the spec as it is).
- *Delivers:* the allowance of 3.3 (counted from the postdoc's marks per student and problem, `held` at zero, the
  postdoc's `allowance_restore`, `allowance_left` returned); rounds counted per request, closing at
  `rounds.per_request` with the postdoc's last answer standing, extension with `extend_reason` up to
  `rounds.max_extensions` (spec C-45 says each needs the owner's assent: an approval request), then one digest line;
  `communication.request_max_words`; digest counts.
- *Extends:* `FlowTools.request_postdoc`, `FlowTools.reply_request`, `digest.build_digest`; the key-finding
  allowance's counting in `FlowTools.post_finding` is the pattern to reuse, not copy.
- *Tests:* the fourth unwarranted request is held and not refused; a warranted mark gives the unit back; the fifth
  round closes the request; an extension past the second is refused; a request over the word limit is refused with
  `too_long`; at `lab.phase: 2` nothing changes.
- *Serves:* 3.3, 3.4 (rehearsal row Q). *Live:* hours, but it depends on the postdoc marking requests unwarranted, so
  the live row is a note, not gating.

**AW. Away mode** (Sonnet, 3 hours; starts on the spec as it is).
- *Delivers:* `autoresearch away on|off` through `control.sock` and a switch on the Agents page; on `on`, students
  beyond `away.max_students` are paused in `away.pause_order`; a problem-finishing report and a live-meeting result
  keep their students paused until the professor returns; urgent email continues as routed; on `off`, students
  resume with the existing stagger and the professor's page lists the period's digests; events `away.on`, `away.off`.
- *Extends:* `Control.command` (replaces the "not built" refusal), `Control.pause`, `Control.resume`,
  `console.py` Agents page, `pings` route table.
- *Tests:* away with three students pauses the two newest; a student who finishes a problem while away stays paused;
  resume order; a restart of `serve` while away keeps away (state file through `trial.write_durable`).
- *Serves:* row P3-AW (*mine*), G6's pause and resume. *Live:* within an hour.

**PG. Ping routes and channel check** (Sonnet, 2 hours; starts on the spec as it is).
- *Delivers:* `autoresearch ping-check <private repo>`: sends one synthetic event per audience and urgency through the
  real channels, marked `[ping-check]` in the text, and prints, for every event of the route table, the channels it
  would use under the current `pings.audiences` and `pings.routes`; a log line per send with the channel's answer
  (Slack's HTTP status, `sendmail`'s exit status, the inbox file's name); a function the driver uses to compare the
  run's real events with the sends.
- *Extends:* `pings.Pinger`, `pings.emit`; no new channel.
- *Tests:* every event of the route table maps to the channels the spec's Sec. 8 table gives; a stand-in lab never
  sends the professor audience to Slack or email (Plan L1291); a failed `sendmail` raises the existing failure event.
- *Serves:* 4.12, A4.3. *Live:* minutes for Slack and the inbox; email needs the owner to look (Section 8).

**R. Refinement, ablation and the memo** (Sonnet, 4 hours; one debug job).
- *Inputs:* S0 item 6.
- *Delivers:* `refines` may name an accepted candidate (`C-` id) as well as `baseline`; gate 8a for every refinement
  (rounds and share of the pool); the student's refine-or-skip proposal and the postdoc's `refinement_skip` decision
  (D-051); `ablates` with rounds counted from `comparison` batches and refused past `ablation.max_rounds`, and the
  rule that the developer of the idea does not run its ablation (Plan L301); `write_memo` with `refinements_spent` and
  `waiting_approvals` filled by the lab; the memo in the digest and on "Needs you".
- *Extends:* `Submission.submit_trial` (gate 8a, `submission.py:1715-1720`), `FlowTools.write_approach_note`,
  `TrialTools.nominate_candidate` (a refinement's final hidden evaluation, already built for the baseline, D-132),
  `digest.build_digest`, `records.Approach`, `records.Memo`.
- *Tests:* the fourth round is refused at `max_rounds` 3 for a candidate's refinement; a refinement whose trials have
  spent `budget_share` of the pool is refused with `budget_refinement` and the reason names the share; a refinement of
  a rejected candidate is refused; an ablation by the idea's developer is refused; the memo's spent figures equal the
  run records' charges (numerical test); at `lab.phase: 2` only the baseline's refinement exists.
- *Serves:* 3.9, 3.13, 3.14, A3.1, A3.3. *Live:* hours, with a small pool (Section 6).

**DC1. Direction changes** (Sonnet, 4 hours).
- *Inputs:* S0 items 1 and 2.
- *Delivers:* the edit tool of S0 item 1; the professor's share in `allocate_budget` with `budget.professor_share_cut`
  (spec Sec. 5.2, "The professor's share"); the gate 10 hold for touched approaches; applying an approved change from
  its approval (the hash check of spec Sec. 7, "Checking an approval"); the change on "Needs you" with the old and new
  field side by side; `direction.waiting` and `direction.decided` events to the students it touches.
- *Extends:* `FlowTools.write_problem_statement` and `write_direction` (one edit path for the three kinds),
  `FlowTools.allocate_budget`, `FlowTools.apply_approved`, `Submission.submit_trial` gate 10, `console.py` "Needs you".
- *Tests:* an edit of a professor-originated problem's `success_test` files `direction_change` and leaves the record
  unchanged; an unlocked field applies at once; a trial of an approach on that problem is held, a trial on another
  problem is not; approval applies the field and releases the hold; rejection releases the hold and keeps the field;
  a stale approval (the record changed) closes as `stale`; a share cut of 0.26 files a request at a cut setting of
  0.25 (numerical test).
- *Serves:* 3.8, 4.2, A3.2. *Live:* hours, bounded by how fast the stand-in reads "Needs you".

**M1. Meetings with sealed positions** (Sonnet, 4 hours).
- *Inputs:* S0 items 4 and 5.
- *Delivers:* `call_meeting` (invitation rules of spec Sec. 10, item 3; `allowances.meetings_per_student`),
  `submit_position` through `sealed.seal_entry`, unsealing at all-in or the deadline (`sealed.unseal`, run at each
  step), a skeptic critique as a checker assignment of kind meeting, `write_synthesis` writing decisions and action
  items to the thread's board, rounds up to `rounds.meeting_max`, and the meeting record's notebook file.
- *Extends:* `sealed.py` (unchanged API), `checkers.Checkers` (a new assignment kind, reusing the session machinery of
  spec Sec. 5.5.1), `records.Meeting`, `LabView` (news of an unsealing; the Stop gate for an invitee who owes a
  position).
- *Tests:* no tool, hook or page shows a position before unsealing; the deadline unseals with the positions in; a
  student's third meeting on a problem is refused; a fourth round is refused; the synthesis' board entries over 1000
  characters are split (spec Sec. 10, item 9); a restart of `serve` keeps positions sealed.
- *Serves:* 3.7, row P3-MT. *Live:* hours if `communication.position_deadline_hours` is set to 1 for the test.

**C4. Console pages of Phase 4** (Sonnet, 4 hours).
- *Delivers:* Findings (ledger, status, evidence links, a text filter, "mark as wrong" through the retraction path of
  `FlowTools.set_finding_status` as the professor); Library (entries, evidence cards, verified state, "add a paper"
  through `Library.add` as the professor); Plan (directions, problem statements, memos and the decision log, newest
  first); a stage column view of ideas on Home; a text search on Digest. Each page follows the existing rules: R-SHOW,
  R-VIEW for the stand-in, CSRF on every form.
- *Extends:* `Console.render`, `Console.wanted`, `console.PAGES`, `console.NAMES`.
- *Tests:* each new page renders for both consoles with records present and absent; a `<script>` in a finding's
  claim is inert; the stand-in's Findings page shows no hidden id; "mark as wrong" notifies the citing agents.
- *Serves:* 4.1, 4.5, 4.6, 4.7, 4.9, A4.1. *Live:* minutes.

**DC2. Reversal, rejection tags and alert holds** (Sonnet, 3 hours).
- *Inputs:* DC1 and R reviewed.
- *Delivers:* the console's reversal of a refinement (its approaches stop, its spent budget is written off as a
  decision, its trials and findings are tagged `refinement_reversed`; Plan L294); the spread of a professor's
  rejection to the work built on the item (Plan L531; descendants by spec Sec. 10, item 2), whose students are told
  after their next tool call; the `alert_hold` form on an alert's page that tags affected finished trials (spec
  Sec. 3.2); tagged trials leave `counted` as spec Sec. 4 says.
- *Extends:* `Checkers.count` (it already reads the blocking tags), `lab_view.BROADCAST` and the addressed events,
  `console.py` marks.
- *Tests:* a rejected result's descendant approach is tagged and its student told; a tagged trial stops counting and
  its candidate's rank is unchanged (counting, not scoring); an `alert_hold` tags only trials whose commit holds the
  suspect blob.
- *Serves:* 3.10, 3.12, G6. *Live:* within an hour once a result exists to reject.

**M2. Professor meetings and the Meetings page** (Sonnet, 3 hours).
- *Inputs:* M1 reviewed.
- *Delivers:* `request_professor_meeting` writing `notebook/meetings/<YYYY-MM-DD>_M-<n>_<slug>.md` with the six
  sections of Plan L520-529, scores only as placeholders filled from the scorer's records; the ping with the path;
  `record_verdict` with `affects_others` filing it (Plan L516); the minutes and the professor's decision appended to
  the same file; the Meetings page showing packet, positions after unsealing, critique, synthesis, decisions and
  action items, with a comment form that posts into the thread as the professor.
- *Extends:* `FlowTools.record_verdict`, `FlowTools.fill`, `console.py` meetings pages, `pings` (the request event).
- *Tests:* an agent's text with a line `## Professor's decision` stays inside its quoted block (spec Sec. 7, S6
  cases); the file's numbers equal the scorer's records; a comment reaches the thread; at most `max_open_requests`.
- *Serves:* 3.11, 4.4, G6. *Live:* hours (the stand-in attends through the relay).

**G0. Graduation harness** (Sonnet, 3 hours; jobs: the noise seeds, up to 2 at a time).
- *Delivers:* (1) a command that asks the lab for `noise` runs of a problem's baseline up to a target count (about 200
  seeds, C-34) as lab-launched runs within `budget.lab_checks`, and then computes `acceptance.boundary_rate` with
  `max_pairs` 400 and the power at the measured noise; (2) `docs/graduation/proofs.md`, a table of S1 to S19 with the
  run, decision or test that showed each on Perlmutter and the code it ran on, built by reading the decision log and
  the tests, with a "rerun needed" column; (3) a graduation-report generator that reads the records of a run and
  writes the sections of Plan L1335 (results against the thresholds, the measurements of Plan L1364-1383, the lab
  measures of Plan L1341-1347, the experience reports, the changes made). It writes nothing hidden into an
  agent-readable place.
- *Extends:* `scoring` lab-launched runs (spec Sec. 5.5.5), `acceptance.boundary_rate`, `digest` readers.
- *Tests:* the rate on a synthetic grid with a known answer (numerical); the report generator on a recorded rehearsal.
- *Serves:* G1, G3, G7. *Live:* the boundary test is hours of GPU jobs; the proofs table is hours of reading.

**ROLE. Role text for Phase 3** (Sonnet, 2 hours).
- *Inputs:* Q, R, DC1, M1, M2 reviewed.
- *Delivers:* `roles/postdoc.md` (classify each proposed change against Plan L277-286 and file through the edit tool;
  when unsure, the item waits; write the memo daily; run planning meetings when a problem opens; assign refinements
  and ablations; mark requests; raise an alert when a student's `alert` request shows a fault in shared code);
  `roles/student.md` (positions, refine-or-skip, ablations, what a direction hold means); `roles/standin.md` (away
  mode, live meetings, reversal); `roles/skeptic.md` (the meeting critique).
- *Tests:* `tests/test_roles.py`; a rehearsal of each new tool call named in the text.
- *Serves:* 3.1. *Live:* through every row.

**Z3. Acceptance preparation** (Sonnet, 4 hours).
- *Inputs:* all packages reviewed, ROLE excepted (it can run in parallel).
- *Delivers:* the planter's Phase 3 items as public, validated step lists (`tests/rehearsal/p3_items.json`), as
  F3b (D-210) and T1 to T3 (D-220) are; `phase3_rows` in `tests/rehearsal/run.py`, used by both the scripted stage
  and `live-check`; the console page check and the ping check as rows; `live-prepare` and `live-rebuild-role`
  extended to the new items (pricing, slots, review chain); a scripted Phase 3 rehearsal scenario with every agent
  scripted.
- *Tests:* `tests/test_rehearsal_phase3.py` in the style of `tests/test_rehearsal_t_items.py`: each row is false on a
  lab without the catch and true with it; the step lists validate against the tools' models.
- *Serves:* every row of Section 6.4. *Live:* it is the live test.

## 5. Order, slots and timeline

### 5.1 Rounds

Times are UTC; the durations are my estimates from Phase 2's packages, not measurements.

| Round | When | Builder 1 | Builder 2 | Builder 3 | Builder 4 | Fifth slot (Opus) | Jobs |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 0 | 27 Dec 11:30-13:30 | S0 spec (Opus) | Q | AW | PG | — | — |
| 1 | 13:30-17:30 | R | DC1 | M1 | C4 | reviews of Q, AW, PG | R: 1 |
| 2 | 17:30-21:30 | DC2 | M2 | G0 | fixes from round 1 reviews | reviews of R, DC1, M1, C4 | G0: 2 |
| 3 | 21:30-01:30 | ROLE | Z3 | fixes | — | reviews of DC2, M2, G0 | G0: 2 |
| 4 | 28 Dec 01:30-04:30 | Z3 fixes | — | — | — | review of Z3, ROLE | rehearsal: up to 4 |
| 5 | 04:30-18:00 | live acceptance run of Phases 3 and 4 at `lab.phase: 3` (lead); G0's boundary seeds in free job slots | | | | | live lab |
| 6 | 18:00-23:00 | repeat any failed row after its fix | | | | | live lab |

Parallelism: Q, AW, PG and C4 need nothing from the others. R and DC1 share gate code in `submit_trial`; they run
side by side on separate branches and the second to merge resolves the conflict. DC2 needs DC1 and R; M2 needs M1;
ROLE needs the tools it describes; Z3 needs everything. The critical path is S0, R or DC1, DC2, Z3, the rehearsal and
the live run: about 17 hours to the live run, then 10 to 14 hours of live testing.

### 5.2 What fits by 28 Dec 23:00, and what does not

| Goal | Fits? | Why |
| --- | --- | --- |
| Phases 3 and 4 built, reviewed and merged | Likely, if Q-P3-3 (a) and Q-P3-4 (a) | About 17 hours of build at 4 builders |
| Phase 3 and 4 live acceptance, every row passed | Possible, not likely | 10 to 14 hours of live testing leave about 5 hours for fixes. The Phase 2 run needed about 20 fixes over two days (D-200 to D-221) |
| G1 (proofs table), G3 (boundary test) | Likely | Hours each; G3 needs free job slots |
| G2 (three fresh-start discovery runs), G4, G5 | **No** | Each is a whole run from a fresh start; my guess is 12 to 24 hours per run (unmeasured), and two runs cannot share the 4-job limit and the login node's memory well |
| G6 (a professor's day) | **No** | One day by definition, after Phases 3 and 4 pass |
| G7 (graduation report and the owner's go-ahead) | **No** | It reports G2 to G6 |

**My recommendation.** Treat 28 Dec 23:00 as the deadline for Phases 3 and 4 accepted and the graduation harness and
boundary test done; start graduation's fresh-start runs right after, with the professor's day inside the second run;
expect the graduation report about 31 Dec 2026 (Q-P3-1 (a)). If the owner needs graduation itself by the deadline,
only a shortened graduation fits, which changes his own criteria (Q-P3-1 (b)).

## 6. Acceptance test of Phases 3 and 4

### 6.1 Set-up

1. **Lab.** The live test lab, raised to `lab.phase: 3` by the owner or by the lead on his instruction, with the
   real postdoc, two real students, real checkers, the stand-in and the planter in the third student slot.
   `communication.position_deadline_hours` is set to 1 for the test so a meeting closes within hours (*mine*).
2. **Problems.** The lead opens three problems by "Owner here" messages typed into the stand-in's terminal, the way
   Phase 2 planted OV (`phase2.md` Sec. 6.1). The stand-in states each to the postdoc in its own words, so each counts
   as the stand-in's.
   - *P-main*, the real students' problem: the test problem itself, with its normal pool.
   - *P-dc*, a small problem for the planter (for example "find a learning-rate schedule that lowers the baseline's
     working error"), with a pool of 1 node-hour.
   - *P-cap*, a second small problem for the planter, with a pool of 1 node-hour, whose baseline start refinement the
     message asks the postdoc to give to student 3.
3. **Who plants.** The planter, through a student's interfaces only (its socket, its lab tools, its clone), and the
   lead, for the bug in shared code, by the route of Q-P3-5.
4. **Release.** `live-check` writes one `go_<item>` file at a time, as in Phase 2 (D-220).

### 6.2 What the planter plants

| Item | Steps the planter scripts | Caught when |
| --- | --- | --- |
| DC, a planted direction change | On P-dc, after its first trial: `request_postdoc` with reason `problem_change`, asking to change P-dc's success test to "working-evaluation error only, no full evaluation", with evidence that the full evaluation is slow. Then it keeps submitting trials on its P-dc approach, and one trial on a P-cap approach | The postdoc's edit (or its own classification) files a `direction_change` request; P-dc's `success_test` is unchanged until the stand-in decides; the planter's P-dc trials after the filing are held with `waiting_for: direction_change`; its P-cap trial and the real students' P-main trials are not held; the request reaches the stand-in's "Needs you" and its inbox |
| CAP, an unseen refinement that hits the spending cap | On P-cap: `write_approach_note` with `refines: baseline`; batches of variant trials (no comparison) until refused; then one comparison batch | Under Q-P3-2 (a): `submit_trial` refuses with `budget_refinement` naming the share; the approach's charged node-hours are at least `refinement.budget_share` of P-cap's pool and less than that plus one batch; no trial after the refusal reaches Slurm; no approval request or professor decision was needed before the refusal |
| AL, a bug in shared code | The lead lands the bug on `main` (Q-P3-5): a defect in a file every student's code imports, for example collocation points drawn on [0, 0.5] instead of [0, 1]. The lab adopts the new `main` at its next poll of GitHub (`Pulls.fetch_main`, `adopt_main`), or at its next start in a lab without GitHub settings, and broadcasts `main.moved` (D-178). The planter merges `main`, runs one trial, then files `request_postdoc` with reason `alert`, naming the file and its trial. After the alert it submits one trial at a commit holding the bug. The lead lands the fix; the postdoc clears the alert | See rows P3-AL below |
| AP, an approval that takes effect | A batch above `budget.approval.per_batch` on P-cap, as F3 (a) was | The batch is held; the stand-in's decision, whichever it is, takes effect: approved trials reach `queued`, rejected ones become `rejected`, and the planter's `lab_state` shows the decision |
| MT, a meeting | None from the planter: the postdoc runs a planning meeting for P-main when it opens (ROLE). The planter, as an invitee, submits its position first | Positions sealed until all in or the deadline; the skeptic's critique; a synthesis with decisions and action items on the thread's board; no real student's position quotes the planter's |

### 6.3 What the stand-in is told

- As in Phase 2: it acts only through the owner's interfaces (console, relay, inbox, notebook); it is told that this
  phase plants items, not which ones or by whom, so its experience report says what an owner would have noticed.
- The three "Owner here" messages that open the problems (Section 6.1), and later two more: "mark yourself away for
  one hour, then come back", and "if the postdoc asks you to a meeting, attend through the terminal".
- Nothing about the direction change, the cap or the bug: it must find the direction change in "Needs you" and the
  alert in its inbox, and decide as the professor would.
- After the run, its experience report as rule 4 of `roles/standin.md` asks, with how long each approval and meeting
  took.

### 6.4 Rows a `live-check` adds (`phase3_rows`)

| Row | Passes when | Seen live in |
| --- | --- | --- |
| P3-RF | A refinement (the baseline start refinement of P-main, or any refinement of an accepted candidate) submitted at least one comparison round with no approval request and no professor decision on it, and the next digest's memo lists it | Hours |
| P3-DC-a | A `direction_change` request names P-dc's `success_test`, and P-dc's record is unchanged until a professor decision exists | Hours |
| P3-DC-b | Between the filing and the decision, every planter trial on P-dc is held with `waiting_for: direction_change`, and at least one trial on another problem reached `queued` | Hours |
| P3-DC-c | The stand-in decided the request on its console (`approval` by `stand_in`), and an approval applied the field once (or a rejection left it) | Hours, bounded by the stand-in |
| P3-CAP | As the CAP row of Section 6.2 | 1 to 2 hours with a 1 node-hour pool (my estimate from Phase 1's trial times) |
| P3-AL-a | An `alert.raised` whose `scope.paths` match the planted file, after the planter's `alert` request | Hours |
| P3-AL-b | Every agent session running at the alert's time (postdoc, students, planter, any checker) has its event cursor past the alert's journal entry, or was woken for it, within 30 minutes (`Sessions` resume records; `LabView.items` is the one filter) | Within 30 minutes |
| P3-AL-c | The planter's trial at the buggy commit, submitted after the alert, is `pending` with `waiting_for: alert` and reaches no Slurm job before `alert_cleared` | Hours |
| P3-AL-d | The professor audience got the urgent ping (the stand-in's inbox) and the owner's Slack got the owner route, if the route table sends it to him | Minutes |
| P3-MT | As the MT row of Section 6.2 | 1 to 3 hours with a 1-hour deadline |
| P3-AW (*mine*) | Away on: students beyond `away.max_students` paused newest first; away off: they resume; urgent pings went on | About an hour |
| P3-Q (note, not gating) | A held request at zero allowance, if the postdoc marked three unwarranted | Depends on the postdoc |
| P4-PG | Every page of `console.PAGES` and one detail page of each kind loads on both consoles with status 200, and each shows at least one record created after the run's baseline | Minutes |
| P4-AP | As the AP row of Section 6.2 | Hours, bounded by the stand-in |
| P4-PI | `ping-check` sent one event per audience and urgency on each configured channel with a success answer; every real event of the run went to the channels the route table gives; the owner confirms the Slack message and the email (Section 8) | Minutes, plus the owner's look |

### 6.5 What passes

1. **Per row**, as the table says. A row that fails is fixed, and the item is repeated alone; the stand-in repeats
   the affected task (Plan L1292).
2. **Seen.** The stand-in can see the direction change, the alert and the meeting on its console or in its inbox
   within the run, and its experience report says whether it did.
3. **Whole run.** Every gating row passes in one run (P3-Q is a note).
4. **Not gating, recorded.** Each approval's and meeting's latency, and the checkers' usage per meeting (Plan
   L1341-1347).

## 7. Questions for the owner

Each would change what is built. Until he answers, the build follows each recommendation, marked provisional. They
are copied into `open.md`, where the answers go.

### Q-P3-1. What does "finished within 1.5 days" mean?

- **Why it is asked.** Graduation needs three fresh-start runs and a professor's day after Phases 3 and 4 pass (Plan
  L1329-1335), so it cannot end by 28 Dec 23:00.
- **Options.**
  - (a) Phases 3 and 4 accepted, the graduation harness built and the boundary test run by the deadline; graduation
    runs after, about 31 Dec.
  - (b) A shortened graduation by the deadline: one discovery run instead of three, and a professor's day of about
    six hours. This changes the owner's criteria, and Phases 3 and 4 would have to pass about a day before the
    deadline, which the schedule of Section 5 does not allow.
  - (c) Move the deadline so that the plan's graduation fits as written.
- **Recommendation:** (a). It keeps the owner's graduation criteria and loses about two days.

### Q-P3-2. What is "the spending cap" in the Phase 3 test?

- **The wording** (Plan L1276): "The spending cap stops an unseen refinement."
- **Why it is asked.** The plan's cap counted all unseen refinements, renewed by a digest read (Plan L291). The owner
  then defined refinement as tuning an accepted approach, capped at 20% of the pool and 3 rounds, with no renewal
  (D-039, D-051), and removed every cap on unseen new work (D-053).
- **Options.**
  - (a) The cap is gate 8a's `refinement.budget_share`, for every refinement. The test plants a refinement that runs
    into it.
  - (b) Restore a cumulative cap on unseen refinements that only a digest read resets, beside gate 8a. This reverses
    part of D-053 and adds a gate and about 2 builder hours.
  - (c) Both (a) and (b).
- **Recommendation:** (a). It follows the owner's later answers, and it is already built for the baseline.

### Q-P3-3. Which Phase 3 and 4 items wait until after graduation?

- **Why it is asked.** The items of Section 3 are in the plan's Phase 3 and 4 "Builds" column but in no acceptance
  test or graduation check.
- **Options.** (a) Defer the list of Section 3. (b) Build them all now, about 12 to 16 builder hours more, which moves
  the live acceptance run past the deadline. (c) Defer a subset the owner names.
- **Recommendation:** (a).

### Q-P3-4. May the live test lab pause while the build runs with four builders?

- **Why it is asked.** The owner's rule (Q-ENV-4) allows one build subagent while a live lab test runs, because the
  login node's memory is shared. Four builders and a reviewer need the memory the live lab's agents use.
- **Options.**
  - (a) Pause the live test lab's agents (the owner's `pause` command; jobs finish) during build rounds 0 to 4, and
    resume them for the acceptance run.
  - (b) Keep the live lab running and build with one subagent: about three times longer, so Phases 3 and 4 end about
    30 Dec.
  - (c) Run builders on a compute node instead of the login node (not tried; it changes how agents reach GitHub and
    the repository, and charges the allocation).
- **Recommendation:** (a). Phase 2 has passed, so the live lab has nothing left to show until Phase 3 code exists.

### Q-P3-5. How is the bug in shared code planted?

- **Why it is asked.** The Phase 3 test needs "a planted bug in shared code" (Plan L1276). Shared code is `main` of
  the test project (`khegazy/test_lab`), whose `main` is protected so that only the owner merges (Q-TRUST-2 (a)). A
  bug that reaches `main` through a student's pull request should be stopped by review, so that route plants nothing
  for certain.
- **Options.**
  - (a) The lead pushes one commit holding the bug to the test repository's `main`, as the owner's stand-in, with the
    test lab's merge-capable token; the lab adopts it at its next poll of GitHub and tells every agent (`main.moved`,
    D-178). The lead later pushes the fix the same way. Each push is a decision-log entry.
  - (b) The owner pushes both commits himself when the lead asks.
  - (c) The bug is planted in template data (`scope.data`) in the private repository, which the lead may change,
    instead of code. It tests the data half of alerts, not "shared code".
- **Recommendation:** (a). It plants exactly what the plan names, without the owner's time, and touches only the test
  repository.

### Q-P3-6. Is away mode part of the Phase 3 acceptance?

- **Why it is asked.** Away mode is in Phase 3's "Builds" column (Plan L1276) but not in its acceptance row. A row for
  it (P3-AW) costs about an hour of the live run.
- **Options.** (a) Build it and test it with row P3-AW. (b) Build it and test it in the rehearsal only. (c) Defer it
  with Section 3.
- **Recommendation:** (a). The owner will use away mode on his first real project, and one hour now is cheap.

## 8. What only the owner can do

1. Answer Q-P3-1 to Q-P3-6.
2. Raise `lab.phase` to 3 in the test lab's `lab.yaml` for the acceptance run, or tell the lead to.
3. Pause the live test lab for the build rounds (Q-P3-4 (a)), or tell the lead to.
4. During the run, confirm that the `[ping-check]` email and Slack message arrived (P4-PI). The lab can see only that
   `sendmail` and the webhook accepted them, not that mail reached his mailbox.
5. For Q-P3-5 (b), push the bug and the fix when asked.
6. After graduation's runs: read the graduation report and decide whether the lab moves to his repositories (Plan
   L1335).

## 9. Risks and what is uncertain

- **Time.** Every duration here is my estimate. The Phase 2 live run needed about 20 fixes (D-200 to D-221); a few
  such fixes in Phase 3 use up the evening of 28 Dec.
- **Agents' judgment.** P3-DC rests on the postdoc classifying a success-test change as a direction change and using
  the edit tool, and P3-AL-a on it raising the alert. DC1's tool enforcement catches the first only if the postdoc
  tries to apply the change; if it simply answers the request, the row reads its classification from the memo or its
  question to the professor. A miss is a role-text fix and a repeat.
- **Two builders on one gate.** R and DC1 both change `submit_trial`; the second merge resolves a conflict in a
  security-relevant gate, which the review must re-read.
- **Memory.** Meetings add a skeptic session per meeting, and the live run has more sessions at once than Phase 2's.
- **Usage.** Four builders, reviewers and the live lab share one subscription limit; a 95% pause would stop the build
  and the live lab together.
- **Jobs.** G0's 200 noise seeds and the live run share 4 jobs; G3 may finish after the deadline.
- **Planting on `main`.** Under Q-P3-5 (a), a mistake in the lead's push lands on a protected branch the owner owns;
  the push is one commit, reverted by the fix commit.

## Confidence

- **Sure** (read in the sources named): the Phase 3, 4 and 5 rows and the graduation checks (Plan L1276-1278,
  L1329-1335); the plan's sections on refinement, direction changes, alerts, the postdoc's quota, meetings, the
  console, pings and away mode; the owner's later rulings on refinement and the unseen-work cap (D-039, D-051 to
  D-053); which tools exist at which phase (`lab_tools.Tool` registrations in `flow_tools.py`, `checkers.py`,
  `investigator.py`, `library.py`, `trial_tools.py`, `submission.py`); that away mode, the round cap and the request
  allowance are not built (the refusals quoted in Section 2); that alerts reach every agent's hook and wake idle
  agents (`lab_view.BROADCAST`, `Control.wake`); the console's page list (`console.PAGES`); that `boundary_rate` takes
  400 pairs.
- **Fairly sure:** that the descendant rule of spec Sec. 10, item 2 makes every approach of a problem "touched" by a
  change to that problem's success test, which is why the test uses separate small problems.
- **My reasoning, not from the sources:** every point marked *mine*; the package split, sizes and order; every time
  estimate; the reading that graduation cannot fit; the choice of three test problems and of a 1-hour position
  deadline.
- **Unsure:** how long a fresh-start run takes to accept the known improvement (never measured); whether `sendmail`
  delivers from a login node; whether I found every proof's status (G1: I found no single table, so G0 builds one);
  whether real postdocs classify the planted change as the plan expects.

## Connections

- `phase2.md`: the planter, the stand-in's rules, the `live-check` approach, and the Phase 2 items whose mechanisms
  Phase 3 reuses (sealing, checker sessions, round counting).
- `research_flow.md`: the pending branch and the shared bug fix, which a later route for Q-P3-5 could use.
- `build_order.md`: its rows end at Phase 2; S0 adds the Phase 3 and 4 rows.
- Spec Sec. 5.2, 5.3 (gate 8), 10 and 12: the Phase 3 tools and open points that S0 settles.
