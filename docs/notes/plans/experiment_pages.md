---
kind: plan
area: console
status: proposed
opened: 2026-12-15
---

# Experiment pages, the research dashboard, summaries, meetings and W&B links in the console

Plan only. Nothing here is built. **Read "Revision 1" at the end first: it corrects this text after the adversarial review, and wins where they disagree.** Every claim is marked **[code: path, name]** (read from the code or docs at commit `4a247c8` of branch `plan/experiment-pages`, or from the pinned the_lab.api clone at `vendor/the_lab.api-pinned` on scratch, which is commit `3641d23` plus our 15 patches), **[doc: link]** (an external fact, with its source) or **[reasoning]** (my judgment).

## Summary

1. **Which website gets the information.** I agree with the brief's reading. "The website in this repo" is the_lab.api's own web dashboard. "This website" is our console (`autoresearch/console.py`). The console should carry the kinds of information that dashboard shows, from our lab's own records. We should not embed or proxy the_lab.api's dashboard:
   - It is a JavaScript single-page app. Our console has a no-JavaScript Content-Security-Policy (CSP) and refuses to be framed.
   - It is not built: there is no `npm` on the login node, and no build output exists in the clone.
   - It has admin buttons that would change the lab's queue behind the lab's back.
   - In our lab it would show almost nothing useful. To the_lab.api, each of our Slurm jobs is one "idea" named after the batch id, with one "experiment" whose only metric is a trial count. It has no scores, no seeds, no curves and no approaches.
2. **What "experiment" means here** (Q-UI-1, which recommends this and lets the owner choose otherwise). An *experiment* is one **approach**: one student's line of work on one problem. This is the unit that "has done, is doing, why" and "findings" fit. Inside an experiment page, the runs are grouped by **configuration**: the same code commit, template, overrides and step count, with only the seed differing. Each configuration gets a **per-seed results table** (each seed's score, then the mean and the sample standard deviation with n − 1 in the divisor, n shown, and "not defined" when n = 1), **training curves** and links to each trial's own page, which shows that trial's **logs**.
3. **New pages.** All are server-rendered HTML with no JavaScript. Curves are inline SVG styled only through the console's own stylesheet.
   - `/`: the new research dashboard, in this order: direction, problems, students, future ideas, recent meetings and discussions. A banner at the top links to the old "Needs you" content, which moves to `/needs`.
   - `/students/<agent>`
   - `/experiments` and `/experiments/<A-id>`, plus `/experiments/<P-id>` for the lab's own runs on a problem (baseline, noise)
   - `/trials/<id>`
   - `/meetings` and `/meetings/<id>`
   - `/timeline`
4. **Summaries** (decided by the owner).
   - The lab writes the factual part (states, counts, scores, charges) from its own records. The student writes the prose through **`post_checkpoint`**. This tool is already in the spec (Section 5.2, scheduled for Phase 2), and its record `Checkpoint` already exists in `records.py`. It is brought forward to Phase 1, with one added field, `why`.
   - **Freshness rule:** a summary is out of date once a batch of the approach has settled (no trial of the approach in that batch is still in flight) after the latest checkpoint was posted. While it is out of date, `submit_trial`, `nominate_candidate` and `submit_report` are refused with the existing refusal code `gate_checkpoint`.
   - The Stop gate also blocks a student from stopping while its summary is out of date, or while trials are in flight that were submitted after its latest checkpoint.
   - Typed digits are refused, as everywhere else. A finished experiment's summary is the report that ended it, plus its last checkpoint.
5. **Per-student dashboard** (owner's requirement). One row per student, showing:
   - its problem;
   - its current task, worked out from records by a fixed priority list;
   - a one-sentence summary, which is the approach's `claim`, capped at one line of 200 characters for new notes;
   - the approach's status in the research flow, worked out from the approach status, report stages, the postdoc's verdicts, the professor's marks and the candidate states;
   - the agent's session state.

   Each row links to `/students/<agent>`. The data comes from `LabView.lab_state`, extended so that the students see the same task and status the professor sees.
6. **Direction, problems and future ideas** (owner's requirement).
   - **Direction:** a `Direction` record exists in code, but nothing can write one before Phase 3. I recommend a console form that lets the owner set it now (Q-UI-5).
   - **Problems:** shown from the `Problem` records through `problem_view`.
   - **Future ideas:** today only the handoff note's `next_ideas` and the approach notes still awaiting agreement exist. I recommend bringing the spec's Phase 2 idea-note tools (`post_idea_note`, `set_idea_note_status`) forward without their similarity check, plus a console form for the owner (Q-UI-6).
7. **Meetings** (owner's request). The `Meeting` record exists, but `call_meeting` and `write_synthesis` are not built; the spec schedules them for Phase 3. Today's meeting-like exchanges are the request threads and question threads on the visible the_lab.api server.
   - **Now:** a "Meetings and discussions" list of those threads. Each row has a lab-written factual header and links to a detail page showing the messages as inert text.
   - **Summaries:** the postdoc writes one when it closes a request (`reply_request(close=True, summary=...)`).
   - **Later:** meeting records join the same list, with the postdoc's synthesis as their summary. Building them now is Q-UI-7; I recommend keeping them in Phase 3.
8. **Weights & Biases (W&B)** (decided by the owner: option (a)).
   - Trials log offline into `out/wandb/`. The lab sets the offline mode itself.
   - After a visible trial ends, the lab copies only that trial's W&B folder into a staging folder, under the safe-read rule R-READ, regular files only.
   - It runs `wandb sync` with forced entity, project and run id, inside a lab-run container. That container has network access and only the staged copy mounted read-only; no lab folder is mounted.
   - The run's address is stored in the trial's `result.json`. Hidden kinds are never synced. The feature is off unless `lab.yaml` sets `wandb`.
   - One tension needs the owner (Q-UI-4): the API key has to be inside that sync container. Running the sync outside a container would keep the key out of containers but expose the login node to the files a trial wrote, which is worse.
9. **Smaller gaps.** The timeline page is included (it is small). Per-agent token use is deferred (Q-UI-9). No trustworthy per-agent count exists: the lab's own reading is account-wide percentages, and the agents' self-reports are unverified.

---

## 1. Inventory of the_lab.api's dashboard, and what our lab can show

### 1.1 What the pinned dashboard shows (read from its source)

Primary sections [code: `dashboard/src/components/nav-rail.tsx`, `PRIMARY`]: Overview, Messages, Artifacts, Database, Queue. Utility views [code: `dashboard/src/app.tsx`, `utilityViews`]: Agents, Sandbox, Prompts, Stats, API. Also an inspector for ideas and experiments, a log viewer, a "Live monitor" sidebar and a public demo page. The README's pane table lists Filters, Metrics, Scatter, Table, Graph, Timeline, Log, Detail, Agents, Queue, Messages, Sandbox, Prompts, Task, Stats, Suggest and API [code: `README.md`, lines 169-191].

| the_lab.api view | What it shows | Source | Console today | Our lab's source | Wall concern |
| --- | --- | --- | --- | --- | --- |
| Overview key figures | Best value of the chosen metric, experiments done and running, number since the last best, active ideas, agent cost | `app.tsx` `Overview` | Leaderboard only | `TrialTools.ranked`, `Submission.last`, `scoring` records | The best *hidden* number must stay rounded for the stand-in |
| Metrics chart / Scatter | One metric over time **across experiments** (each experiment is one point), and two metrics plotted against each other. Not curves within a run | `components/chart-panel/metrics-chart.tsx`, `lib/chart-data.ts` `resolveNumericValue` | No | Score records under `state/runs/<id>/scores/` | Visible runs only, for the stand-in |
| Database / Table | Sortable table of experiments and ideas with their metrics | `views/database-view.tsx`, `components/table-panel.tsx` | No | `Submission.runs`, `results`, score records | Same |
| Graph (DAG) | Ideas as a graph of branches | `views/dag-view.tsx` | No | `Approach.builds_on` (could show lineage; not planned now) | None |
| Idea detail | Hypothesis, status, branch and its diff, parents, experiment counts by status, notes by level, best metric, conclusion, timeline/grouped view | `components/detail-panel.tsx` (lines ~770-1000) | No | Approach note (claim, plan body, status), checkpoints, reports | Agent text shown inert |
| Experiment detail | Status, metric badge, description, Slurm state/job/attempt/restarts, tags, latest progress JSON, metrics JSON, meta JSON, created/dispatched/started/finished/runtime, ETA, mentions in threads, buttons for output, log, script, files | `detail-panel.tsx` `ExperimentItem` (lines 1958-2143) | No | Run record (`run.json`), `result.json` (job id, start, end, exit code, charge), `trial.state` events, trial folder logs, `out/train_log.jsonl` | Hidden runs: owner only |
| Log view (the "Timeline" pane) | Lab-wide feed of ideas, experiments and notes, with filters | `views/log-view.tsx` | No (only the daily digest) | `state/events.jsonl` with `pings.event_class` | Hidden events: owner only |
| Queue | Running and queued experiments, priority, resources, pause/resume, cancel | `views/queue-view.tsx` | No | `Submission.last` (states, `waiting_for`), `Submission.experiment` | Hidden batches (`HB-`): owner only. **No buttons**: the lab is the only writer |
| Messages | Threads, inbox, claims, unread counts | `views/messages-view.tsx` | Message box to the postdoc only | Threads on the visible the_lab.api server; `Request`/`Question` records give the lab-managed ones | Agent text shown inert |
| Agents | Sessions, cost, input/output/cache tokens | `views/agents-view.tsx` (`HistoryData.totals`) | Agents page (role, state, last activity, refusal counts, buttons) | Session records (`Sessions.load`), proxy request log; **no token counts** (Section 6) | the_lab.api's numbers come from agents it launched; we do not use its launcher, so they would be empty |
| Stats | API request timing, agent cost over time | `views/stats-view.tsx` | No | Not needed | — |
| Artifacts | `.the_lab/artifacts` tree; markdown, images, HTML in a sandboxed frame | `views/artifacts-view.tsx` | No | We do not use it; reports live in the notebook | — |
| Prompts, Sandbox, API, Settings | Admin editors | `views/prompts-view.tsx`, `sandbox-view.tsx`, `api-view.tsx` | No | Not applicable: the lab owns prompts and walls | Must never be reachable |
| Public demo | Status counts, completion rate, chosen metric distributions | `the_lab/public_demo.py`, `public_demo.html` | No | Not needed | — |

What our lab adds that the_lab.api has no notion of: problems, approaches and their research-flow stages, candidates and the hidden acceptance test, budgets, requests to the postdoc, and per-seed statistics.

### 1.2 Embed, proxy or re-implement?

**Recommendation: re-implement the useful views in the console, from the lab's own records.** Keep the_lab.api's dashboard as an optional, owner-only raw view of the *visible* server, reached by its own tunnel, if it is ever built. Do not link it from the console.

Reasons:

- **The CSP and framing make embedding impossible.** The console sends `default-src 'none'; style-src 'self'; form-action 'self'; frame-ancestors 'none'` [code: `autoresearch/show.py`, `CONSOLE_CSP`]. This blocks scripts and frames. The dashboard sends `frame-ancestors 'self'` [code: `the_lab/browser_security.py`, `DEFAULT_CSP`], so it cannot be framed by another origin either. Proxying it through the console would put the dashboard's scripts on the console's origin, where they could read the console's CSRF tokens and submit forms. That would break the console's whole security model [reasoning].
- **It is not built.** The clone holds no build output, and the login node has no `npm` or `node` (checked). `docs/design/the_lab_api.qmd` Section 7 lists "the dashboard build" as not tested. Spec Section 7 makes the dashboard conditional on that build.
- **It would show the wrong things.** `Submission.launch` creates one the_lab.api idea per batch, with `description: batch`, and one experiment described as `batch B-…` whose script is the lab's job script [code: `submission.py`, `launch`]. The experiment's log is the job script's own output, not the trials' logs. Its metrics are the job's last JSON line, `{"lab_batch": ..., "trials": n}` [code: `docs/design/trials.qmd` Section 2, step 4]. Scores, seeds, approaches and candidates are not in the_lab.api at all.
- **It has write actions.** Cancel, priority, pause/resume, prompt and sandbox editors [code: `queue-view.tsx` imports `cancelExperiment`, `pauseQueue`, `setExperimentPriority`; `prompts-view.tsx`; `sandbox-view.tsx`]. Using them would change the_lab.api's state behind `serve`, the lab's single writer [reasoning].
- **The hidden server's dashboard would show hidden material** (the case overrides of hidden batches in their job scripts). It must never be tunnelled for the stand-in. The spec already says the stand-in sees experiments only through the console [doc: spec Section 7, "Stand-in (1)"].
- **A correction for the spec.** Spec Section 7 says the pinned dashboard "runs scripts found in an experiment's output HTML" (review W33). At the pinned commit, the output frame is `sandbox="allow-same-origin allow-downloads"`, which does not allow scripts [code: `detail-panel.tsx`, `OutputDocFrame`]. The rule built on that claim (never write agent-derived content into the_lab.api's experiment folders) is still prudent. The spec row should be corrected when Section 7 is edited (Section 9 below).

---

## 2. Units: what each page is about

Units of the lab [doc: `docs/notes/plans/research_flow.md`, "The units"; spec Section 3.4]:

| Unit | Id | Record |
| --- | --- | --- |
| Direction | `DIR-` | `records.Direction` (Phase 3) |
| Problem | `P-` | `records.Problem` |
| Approach | `A-` | `records.Approach` (student, claim, branch, status) |
| Trial | `T-` (visible), `H-`/`L-` (hidden) | `state/runs/<id>/run.json` (`RunRecord`), `result.json` (`RunResult`), `scores/*.json` |
| Batch | `B-` (visible), `HB-` (hidden) | `RunRecord.batch`; one Slurm job, which may hold several `submit_trial` calls of the same commit and template (packing) [code: `submission.py`, `submit_trial` gate 7] |
| Candidate | `C-P-…` | `state/candidates/<P>/C-*.json` (`Candidate`) |

**Decision (Q-UI-1):** experiment = approach; configuration = a group of trials inside it.

A configuration is the set of an approach's trials that share `(kind, template, sorted overrides, commit, steps)` [reasoning]. One `submit_trial` call is one configuration over a list of seeds [code: `submission.py`, `SubmitTrial` has `template`, `overrides`, `seeds`, `approach`]. A later call with the same settings and new seeds joins the same configuration, which is right: more seeds of the same thing.

Why not the alternatives:

- **Batch** is a packing artefact. One job may hold unrelated calls of the same commit.
- **Trial** has one seed, so no table.
- **Configuration as the experiment** fits the per-seed table but not "what it has done, what it's doing, and why … findings". It would also make every `submit_trial` call need its own prose.

A configuration has no id of its own. It is named by its first trial id (for example "configuration T-000123"), which never changes because ids only grow. So no new record or field is needed for grouping.

Lab-launched visible runs (baseline, noise, `boundary_test` and the like) have `approach: null` [code: `records.RunRecord` docstring]. They are shown as a pseudo-experiment per problem at `/experiments/<P-id>` ("lab runs on P-001"), because the baseline's per-seed table is what candidates are compared with.

---

## 3. Pages

All pages are built by `Console`, so every string passes `Console.t` (`show(..., "html_text" | "html_markdown")`). For the stand-in, `Console.t` also replaces hidden ids [code: `console.py`, `Console.t`]. No page has a `style` attribute, a `<script>` or an external asset.

### 3.1 `/`: the research dashboard (new first page)

**Decision:** the dashboard becomes the first page, `/`. The current "Needs you" content moves to `/needs`, and a banner at the top of `/` shows its counts ("2 approvals, 1 question, 0 alerts, 1 report need you") with a link. The Agents page stays as it is: it is the operational page (pause, stop, replace, refusal counts) and covers every role, not only students.

Why: the owner asked for "the dashboard" to state these things. Putting them on the landing page means one route change (`ACTION_PAGE` values go from `/` to `/needs`) and no new top-level concept [reasoning].

Order on the page (owner's order): direction, problems, students, future ideas, then the ten most recent meetings and discussions (with a link to `/meetings`).

#### Direction

- **What exists.**
  - `records.Direction` (`title`, `goal`), described as "Phase 3" [code: `records.py`, `Direction`].
  - `Problem.direction` is nullable, and `write_problem_statement` refuses a non-null direction ("directions are a phase 3 record") [code: `flow_tools.py`, `write_problem_statement`].
  - The tool `write_direction` (postdoc) is scheduled for Phase 3 [doc: spec Section 5.2 table, row `write_direction, write_idea_card`].
  - A `direction_change` approval type exists for edits to the professor's locked fields [code: `records.Subject.type`; spec Section 3.4].
  - Nothing writes a `Direction` today, so **no direction exists in any lab now**.
- **Proposal, least new code (Q-UI-5).**
  - A form, `POST /direction` (owner console only), with `title` (one line, at most 120 characters) and `goal` (at most 1000 characters). It writes a new `Direction` record with `originator: professor` and the next `DIR-` id, using `write_record`. Each change is a new record.
  - The dashboard shows the newest record with its `created_at`, and "previous: DIR-01 (date)". No git query is needed for the "last change".
  - Problems stay unlinked to it (their `direction` stays null) until Phase 3 adds `write_direction` and links.
  - Without a direction record, the section says: "No direction is set. Directions arrive in Phase 3; the lab's work is the problems below."
  - The text is the professor's own, but it is still shown through `t()`.
  - The stand-in sees the section but not the form. The direction is not hidden material.
- **What later phases add:** the postdoc's `write_direction`, problems linked to a direction, `goal` as a locked field changed only through `direction_change` [doc: spec Section 10, item 1].

#### Problems

One block per `Problem` record [code: `records.Problem`]:

- id, question, success test, baseline;
- status (below);
- pool used and left, from `LabView.problem_view` `pool_left` [code: `lab_view.py`, `problem_view`], which counts hidden runs at their reserved size, so it is safe for the stand-in;
- the students on it: approach owners and `Submission.allocations` keys, as `lab_state` computes them;
- current best: the accepted candidate from `TrialTools.ranked`, rounded;
- links to the problem's students, `/experiments?problem=P-…`, `/leaderboard#P-…` and `/experiments/P-…` (the lab runs).

**Status of a problem today:** the record says "whether it is closed is derived, not stored" [code: `records.Problem` docstring], but no rule derives it in code. What can be shown today:

- "open";
- "pool exhausted" (`problem_view` `next_trial_blocked_by` with a budget code);
- days left;
- "current best: baseline" or "current best: C-…".

"Waiting on another problem" (D-040) and "finished" (success test met) have no field and no code. They arrive with the phase that builds them, and the plan does not invent them.

**Change needed:** `problem_view(problem, student)` must accept `student=None`. In that case it skips the allocation and the per-student gate. Small; Track A.

**Owner and stand-in:** both see this, through `t()`. The owner also sees the pool charged to hidden runs at their measured size (`Submission.spent(kinds=POOLED, problem=...)` without `agent_view`), labelled "measured". The stand-in sees only the `agent_view=True` figure that `problem_view` already uses [code: `submission.py`, `spent`].

#### Students

One row per student (`role_of(agent) == "student"`; records from `self.control.sessions.load()` as the Agents page does [code: `console.py`, `render` `/agents`]). Columns:

| Column | Source and rule |
| --- | --- |
| Student | Agent id, linking to `/students/<agent>`. |
| Problem | The problem of its current approach, else its allocation's problem (`lab_state` `problems`). |
| Task now | The first rule that matches, from `lab_state` (extended, Track B) and the candidates. The list follows this table. |
| Trying | The current approach's `claim`: one line, at most 200 characters, shown inert. New approach notes are refused if the claim has more than one line or more than 200 characters (in `write_approach_note`). Older claims are cut at the first line or at 200 characters, with "…". The field exists [code: `records.Approach.claim`]; the student's role file already defines it as "a claim that an experiment could show false" [code: `roles/student.md`]. |
| Flow status | Section 3.1.1. |
| Summary | "current", or "out of date since `<time>` (`B-…` settled)", from `FlowTools.summary_due` (Section 5). |
| Session | `ResumeRecord.state` (`running`, `paused`, `stopped`, `replaced`) and `stop_reason` [code: `sessions.py`, `ResumeRecord`]. |

The "Task now" rules, in order (the first that matches wins):

1. The session is not `running`: "paused" or "stopped (reason)".
2. The approach is `proposed`: "waiting for the postdoc to agree to A-… (request R-…)".
3. A `large_compute` approval waits: "waiting for your approval AR-…".
4. A report of the approach has no mark, or is `accepted_by_postdoc`: "report RP-… (stage) awaiting the postdoc's verdict" or "… awaiting your mark".
5. A report was `returned_by_postdoc` or `sent_back_by_professor`: "revising report RP-…".
6. A candidate of the approach is `under_evaluation`: "candidate C-… under hidden evaluation".
7. Trials are in flight: "running n trials of configuration T-… in batch B-… (n queued, m running)". This uses `lab_state` `trials_in_flight` and `RunRecord.batch`.
8. A request is open or held: "waiting on request R-… (reason)".
9. The approach has ended (`approach_ended`) and the handoff is not written: "writing the handoff note". With the handoff written: "done; waiting to be replaced" (`FlowTools.finished_students`).
10. Otherwise: "working (no trial in flight)", followed by the checkpoint's `next_step` (inert).

#### 3.1.1 Flow status of an approach

The status is worked out in one place, `LabView.lab_state` (Track B). The student sees the same status in its own `lab_state`.

| Status shown | Rule (records) | Exists today? |
| --- | --- | --- |
| proposed | `Approach.status == "proposed"` | Yes |
| agreed (the postdoc objected, the student's choice stands) | `status == "student_choice_stands"` | Yes |
| exploring (before screening) | Agreed, no report yet | Yes |
| screening | Latest report `stage == "screen"`, not yet marked | Yes [code: `records.Report.stage`] |
| engineering | Latest mark `accepted_by_postdoc` with `verdict == "engineer"` (the mark decision carries `verdict`) [code: `flow_tools.py`, `record_verdict`] | Yes. The cap of five engineer rounds (D-046) is not enforced in code |
| good, candidate next | Verdict `good` and no candidate yet | Yes |
| bad | Verdict `bad` | Yes |
| in refinement | Verdict `refine`, or a released `accepted` candidate of the approach with no later closing or ablation report | Partly. Verdict and candidate are yes. Refinement rounds, the 20% limit and `refinement_skip` (D-051), and the memo's `refinements_underway` are Phase 2 |
| candidate under hidden evaluation / accepted (current best) / candidate rejected | `TrialTools.ranked` `status` (released verdicts only) | Yes |
| full report / ablation / closing | Latest report `stage` of `full`, `ablation` or `close` | The stages exist. Ablation by another agent (Q-PLAN-13) and the locked test at closing are not built |
| awaiting your mark / sent back by you | `current_mark` value | Yes |
| ended (rejected or closed) | `approach_ended(report, mark)` [code: `lab_view.py`] | Yes |
| abandoned | `status == "abandoned"` | Yes |

The session state is shown in its own column, not mixed into the flow status.

**Stand-in:** sees all of this. None of it is hidden, because candidate verdicts come only from `ranked`, which shows only released verdicts.

#### Future ideas

What exists [code: grep of `autoresearch/`]:

- `Handoff.next_ideas` (built, Phase 1; one note per problem) [code: `records.Handoff`, `flow_tools.write_handoff`].
- Approach notes with status `proposed`: work about to start.
- The "revisit list" of research_flow.md (Bad approaches worth another try). It is no record; it can be derived as "approaches whose accepted verdict is `bad`".
- `records.IdeaNote` (idea text of 1 to 3 sentences, `prompted_by`, `belongs_to: P-…|DIR-…|outside`, status `open|promoted|parked|dropped`, `status_reason`, `comments`). No tool writes it; its tools `post_idea_note`, `comment_idea_note`, `set_idea_note_status` and `similar_idea_notes` are Phase 2 [doc: spec Section 5.2].
- `records.IdeaCard` (Phase 3, `write_idea_card`).
- the_lab.api's own ideas are our batches, not research ideas. They are not shown.

**Proposal, smallest (Q-UI-6).** Bring forward two Phase 2 tools, reusing `IdeaNote` unchanged. The spec's similarity check (`similar_idea_notes`, `confirm_new`) stays in Phase 2.

- `post_idea_note` (student, postdoc): `idea`, `prompted_by`, `belongs_to`. It writes `ideas/` → `idea_log/N-….md` with the originator set by the lab. Caps: at most 3 lines and 600 characters.
- `set_idea_note_status` (postdoc): `note`, `status`, `reason`.
- Console form `POST /idea` (owner and stand-in): the same fields, `originator` `professor` or `stand_in`.
- "Taken by" is derived: an approach whose `builds_on` names the `N-` id [code: `records.Approach.builds_on`]. The spec derives it from intents, which are Phase 2.
- Status words shown: open as "proposed", promoted as "taken", parked, dropped.
- Digits in idea text: Q-UI-6 recommends allowing them, as in approach notes. An idea is a plan, not a result.

The dashboard lists open ideas, grouped by problem: idea notes, then each handoff's `next_ideas`, then the derived revisit list, then proposed approach notes. All of it is shown inert. The stand-in sees all of it.

### 3.2 `/students/<agent>`

- **Approach notes:** current first, past ones collapsed with `<details>`, which needs no JavaScript. Each shows claim, first decisive test, kill criterion, plan body through `html_markdown`, amendments and objections.
- **The summary** (Section 5) with its staleness.
- **Its experiments:** rows linking to `/experiments/A-…`.
- **Open requests and approvals waiting:** `lab_state` `requests`, `approvals_waiting`, `report_marks`.
- **Budget:** `problem_view(p, student)` `allocation_left`, plus `Submission.spent(student=..., problem=...)` used.
- **Recent events:** the last 50 events whose `data.agent` is the student or whose subject is one of its trial, approach, report or request ids. They are read from the tail of `state/events.jsonl` (Section 3.7).
- **Messages it sent:** the last 10, via the_lab.api `GET /api/v1/messages/search?from_agent=<its the_lab.api id>&limit=10` [code: `the_lab/routes/messages.py`, `search_messages`]. The call is made outside the lab lock, with a 5 s timeout, and its text is shown inert. Unverified: that the admin login sees every thread through this search. If it does not, the section says "not available".
- **Session state:** from the Agents page data.

### 3.3 `/experiments` and `/experiments/<A-id | P-id>`

**List.** One row per approach (and one per problem for lab runs). Filters: `?problem=`, `?student=`. Columns:

- problem, approach (link), student;
- trying (the one-line claim);
- flow status;
- running/finished/failed trial counts;
- the best configuration's mean ± SD of the primary score;
- node-hours charged;
- summary freshness;
- last change.

**Detail page, in this order:**

1. **Header:** claim, decisive test, kill criterion, flow status, branch, student, charge so far (`Submission.spent(approach=...)`; `spent` accepts run-record fields as filters [code: `submission.py`, `spent`, `**where`]).
2. **Summary.** The lab's facts first:
   - trials by state;
   - configurations finished and running;
   - the best configuration's mean;
   - candidates and their released status;
   - charge.

   Then the student's latest checkpoint (Section 5): `tried`, `dead_ends`, `next_step`, `why`, placeholders filled by `FlowTools.fill`, with its time and staleness. For an ended approach, the report that ended it comes first: claim, summary and tables filled, verdict and marks.
3. **Candidates:** rows from `TrialTools.ranked` for this approach. For a released candidate the owner's row links to the hidden-detail page (R8; D-076).
4. **Configurations, newest first.** Each has:
   - settings: template, overrides (inert), commit (12 characters), steps, batch ids;
   - the per-seed table (Section 3.5);
   - the curves (Section 3.6).

   At most 8 configurations and 32 trials are expanded per page. Older ones are listed with links to their trials. This bounds the file reads (Section 3.7).

### 3.4 `/trials/<id>`

- Run record (settings, seed, commit, kind, `retry_of`).
- State history: the `trial.state` events of this trial, with `waiting_for` and `failure`.
- Result facts: Slurm job id, started, finished, exit code, charge and its source (`reserved` or `sacct`) [code: `records.RunResult`].
- Failure reason (`Submission.last[trial]["failure"]`).
- Score record per case, chosen like `TrialTools.score` [code: `trial_tools.py`, `score`].
- Curves.
- Tails of `stdout.log`, `stderr.log` and `supervisor.log` (the last 200 lines or 32 KiB each, in `<pre>`, inert).
- W&B link if `wandb_run` is set (Section 7).

The logs and their location are documented in `docs/design/trials.qmd` Section 2, step 5 [code]. Note that `get_trial` already shows agents the last line of `out/train_log.jsonl` and the stderr tail [code: `trial_tools.py`, `get_trial`].

### 3.5 The per-seed table

- **Rows:** one per trial of the configuration, by seed: seed, trial id (link), state, failure, the primary score, the other measures of the score record, elapsed time, charge, W&B link.
- **The value of one trial** for a measure is its mean over the cases of its score record. This is the rule the acceptance test already uses for a run [code: `trial_tools.py`, `grid`; `working_mean`].
- **Which trials count:** only those whose score record has `status: ok`. Failed, invalid, cancelled and in-flight trials are listed without a value. A trial retried after a lab fault shows "retried as T-…", and only the retry counts.
- **A repeated seed** is listed twice, counted twice and marked "seed repeated", because two identical seeds make the spread look smaller [reasoning].
- **Summary rows**, for each measure:
  - n;
  - mean: arithmetic, `statistics.mean`;
  - SD: sample standard deviation with Bessel's correction, divisor n − 1, `statistics.stdev`.

  With n = 1 the SD cell says "not defined (n = 1)". With n = 0 there are no summary rows. Sources: Python, `statistics.stdev`, "sample standard deviation" [doc: https://docs.python.org/3/library/statistics.html#statistics.stdev]; NIST/SEMATECH e-Handbook, Section 1.3.5.6, "Measures of Scale" [doc: https://www.itl.nist.gov/div898/handbook/eda/section3/eda356.htm; not opened for this plan, cite after checking].
- **A log-scale row** for the primary score (Q-UI-2 recommends it): mean and SD of the natural log of the per-trial value. This is the scale on which the acceptance rule compares arms [code: `acceptance.py` docstring, Eq. (1) of Build Plan Section 6]. The leaderboard's `full_score` is the exponential of the mean log [code: `trial_tools.py`, `ranked`].
- **Formatting:** values with 4 significant figures (`f"{v:.4g}"`). Numbers are made by lab code, never taken from agent text.
- **Code shape:** the table and its statistics are one function, `seed_table(rows, measures) -> str` in `console.py`. It is tested numerically: known samples, n = 1, n = 0, a failed trial, a retry and a duplicate seed.

### 3.6 Curves (decided by the plan, not an owner question)

The owner confirmed this on 15 December 2026 (D-068): fixed server-drawn images first; scripts on the curve and experiment pages only later, if images prove limiting, under the conditions of `decisions/console_scripts.md`. Lay the pages out so that a scripted chart could later replace an image without moving anything else.

- **Source:** `out/train_log.jsonl`. The spec defines it: "one line per logged step: `step`, `loss` and any training measures" [doc: spec Section 4.1, `out/` contents]. The test problem writes `step`, `loss` and `lr` [code: `examples/poisson1d/train.py`]. It is read while a trial runs too, so a running trial shows its curve so far, with "as of `<time>`" and a "reload" link (no automatic refresh).
- **Drawing:** inline `<svg viewBox="0 0 640 240">`, one chart per measure.
  - Charts are drawn for `loss` first, then up to 3 other numeric keys, in the order of their first appearance.
  - Inside a chart there is one `<polyline>` per seed. The x axis is the step, linear.
  - The y axis is logarithmic (base 10) when every value is above zero, else linear. Five tick labels are written by the lab as `<text>`.
  - Seed lines differ by CSS classes `s0` to `s7`. Each class sets a stroke colour and a dash pattern in `/style.css`, so the lines can be told apart without colour.
  - The legend is an HTML table under the chart: seed, trial link, last value.
  - Measure names come from the trial, so they go through `t()`.
- **Downsampling:** at most 200 buckets per seed and measure. Each bucket keeps its minimum and maximum, so spikes survive. The first and last points are always kept. Non-finite values are dropped and counted ("3 points not finite").
- **CSP:**
  - Inline SVG markup is part of the document, not a fetched resource, so `default-src 'none'` does not block it [reasoning; CSP Level 3, https://www.w3.org/TR/CSP3/, which governs fetches, inline scripts and inline styles].
  - `style-src 'self'` would block `style="…"` attributes. The charts therefore use no `style` attribute and no presentation-attribute colours, only classes from `/style.css`, which `'self'` allows.
  - A test asserts that no `style=` and no `<script` appears on any page, and that the CSP header is unchanged.
  - Unverified: rendering in a real browser through the SSH tunnel (it would be the first item of the owner's manual check).
- **Code shape:** one function, `curves_svg(series: dict[seed, list[(step, value)]], name: str) -> str` in `console.py`. Tests cover scaling, the log/linear choice, downsampling bounds, empty input and non-finite values.

### 3.7 Doing the work without holding the lab lock long

The issue: tool calls wait for the lab lock while long reads run under it [doc: `docs/notes/issues/long_waits_under_the_lab_lock.md`]. Today every console page renders inside `run_locked(self.lock, self.render, ...)` [code: `console.py`, `answer`].

The new pages run in three steps, in one broad method `Console.view(page, ident, csrf)`:

1. **Collect, under the lock**, through `run_locked`, in memory only:
   - `lab_state` per student;
   - copies of the relevant `RunRecord`, `RunResult` and `last` entries;
   - the score records of the shown trials (small lab-written JSON files under `state/`, read under the lock as `TrialTools.score` already does);
   - notebook records.

   It returns plain dicts and never touches a trial folder.
2. **Read trial files, outside the lock**, through **one** `rread.Child` with the `files` operation and its 30 s deadline [code: `rread.py`, `read_files`, `READ_TIMEOUT_S`].
   - `read_files` gets a per-label mode, `request["as"] = {label: "json" | "tail" | "series"}`; `json` is the default, so the current callers are unchanged.
   - `tail` returns the last N lines, at most 32 KiB, decoded with replacement and cleaned.
   - `series` parses `train_log.jsonl` up to 8 MiB (`trial_tools.LOG_READ_CAP`) and returns the downsampled points. This keeps the child's output under its 1 MiB cap (`rread.OUTPUT_CAP`): 32 trials × 4 measures × 400 points is about 0.5 MB.
   - A file that grows while it is read (a running trial) is read up to its size at open, and the partial last line is dropped. The current `read_file` refuses a size change [code: `scorer.py`, `read_file`], so the `series` and `tail` modes take the prefix instead.
   - If the child times out, the page renders without curves and logs and says so. A stuck child is remembered as in `control.read_usage_files`, and nothing is read while it lives [code: `control.py`, `_stuck_reader`].
   - the_lab.api message reads (student page, meeting pages) also happen here, with a 5 s timeout.
3. **Compose the HTML**, with no lock.

Events for `/timeline` and the student page are read from the tail of `state/events.jsonl`. `durable.read_jsonl` gains `tail_bytes=None`: it seeks to `size − tail_bytes` and skips the first partial line. Default 2 MiB.

Call depth: `answer` → `view` → (`collect` | `rread.Child` | `seed_table` | `curves_svg`). That is three levels, within the owner's 3 to 4 [doc: `CLAUDE.md`].

### 3.8 `/meetings` and `/meetings/<id>` (owner's request)

**What exists today** [code: grep of `autoresearch/`]:

- `records.Meeting` exists (type, problem, invitees, figures, convener, professor, thread id, round, status, outcome, board). Nothing writes it. `call_meeting` and `write_synthesis` appear nowhere in the code, and the spec schedules both for Phase 3 [doc: spec Section 5.2 rows `call_meeting`, `write_synthesis`, column "From" = 3; Section 10, item 9 for the board].
- I checked the decision log rather than assume: D-040 and D-046 to D-048 concern problem dependencies, the Engineer cap, the screening due date and moving between problems. None of them is a meeting decision, and none built meeting code.
- **Meeting-like exchanges that do exist:**
  1. Request threads between a student and the postdoc: `request_postdoc` opens a thread titled `<reason> <number>`, `reply_request` posts in it, and the postdoc closes it with `close=True` [code: `flow_tools.py`, `open_request`, `reply_request`]. Request reasons include `approach_note` (the approach's agreement and objections) and `report_verdict` (verdict discussions).
  2. Question threads between the postdoc and the professor (`ask_professor`, `Question.thread_id`).
  3. The professor's thread with the postdoc (`state/professor_thread.json`).
  4. Any other thread agents opened on the visible the_lab.api server.

  The lab-managed ones are listed by `FlowTools.lab_threads` [code: `flow_tools.py`, `lab_threads`]. All messages live on the visible server, never the hidden one.

**Now (step a).** `/meetings` lists one row per lab-managed thread, newest first. Columns:

- date;
- kind: the request's reason or "question";
- participants;
- problem;
- message count;
- state: the `Request.status` (`open|held|answered|closed`) or `Question.status`;
- outcome, for example "approach agreed", "verdict engineer (RP-…)", "closed by the postdoc".

The header comes from records only. The message count and participants come from the_lab.api `GET /api/v1/threads/{id}`, outside the lock (Section 3.7, step 2). Other threads follow, with title, participants and count only.

`/meetings/<R-…|Q-…|thread number>` shows the factual header, the summary (below) and the messages, each inert, in order.

**Who writes the summary (Q-UI-8; recommendation).**

- The lab's factual header is always there.
- When the postdoc closes a request with `reply_request(close=True, ...)`, it must also pass `summary` (one paragraph, at most 600 characters, digits refused by `typed_digits` except placeholders and ids). It is stored on the `Request` record as a new postdoc-owned field `closing_summary`.
- Requests closed by the lab itself (`close_request` after an agreement or a verdict [code: `flow_tools.py`, `close_request`]) need no prose: their outcome is the verdict or agreement and its reason, which the header shows.
- This is the smallest change: one optional argument on an existing tool and one field. The alternative, a header only, cannot say what was decided in a `blocked` or `more_budget` thread.

**Later (step b, Phase 3, unless Q-UI-7 moves it).** `Meeting` records join the same list. Their detail page shows the postdoc's synthesis (`outcome`, decisions, action items, questions for the professor) and the board copied at closing.

**Stand-in:** sees the list and the messages through `t()`. No hidden id can occur, because agents never see one, and `t()` replaces any that does. A thread on the hidden server does not exist.

### 3.9 `/timeline` (included)

The newest 200 events from the tail of `state/events.jsonl`. Columns: time, event, subject, summary (inert). Filter `?kind=<prefix>`, for example `trial`, `approval`, `report`.

- **Owner:** every event.
- **Stand-in:** only events whose `pings.event_class` is neither `hidden` nor in `pings.OWNER_CLASSES` (`usage`, `allocation`, `security`, `hidden`) [code: `pings.py`, `event_class`, `OWNER_CLASSES`]. The text also passes `Console.t`.

---

## 4. Hidden material: what each console may show

The stand-in is an agent; the owner is not. The rules extend `Console.t`, `STANDIN_HIDDEN_PROPOSALS` and the existing test [code: `console.py`; `tests/test_console.py`, `test_the_standins_pages_hold_no_hidden_id_no_unrounded_score_and_no_ranking_key`].

| Item | Owner console | Stand-in console |
| --- | --- | --- |
| Visible trials (`T-`, kinds in `scoring.VISIBLE_KINDS`): settings, scores, curves, logs, W&B link | Yes | Yes. Visible working scores are already shown to agents unrounded [code: `trial_tools.py`, `working_mean` docstring] |
| Hidden runs (`H-`, `L-`; kinds `full_eval`, `locked_test`, `planted`), batches (`HB-`) | Yes, but only after the candidate's verdict is released, on the separate page `/hidden/<C-id>` with no form (R8; D-076; the collapsed block of the first draft was dropped) | Never: no id, no count, no time, no charge, no log |
| `/trials/H-…`, `/trials/L-…` | Shown | 404 with exactly the text of an unknown id ("no such trial"), so the two cannot be told apart (as `get_trial` does) |
| Candidate status and score | Released verdict and rounded score from `ranked`. Before release the owner sees nothing more (R8; D-076); after release, the hidden-detail page adds the statistic, bound and run scores | `ranked` only: released verdicts, rounded scores |
| Ranking keys, acceptance rule text | Not on these pages (they are on the owner's own files) | Never |
| Pool spent | Measured and agent-view | Agent-view only (`problem_view`) |
| Events (timeline, student page) | All | Not `hidden` and not owner classes |
| Agent text (claims, summaries, ideas, messages, logs) | Inert (`show`) | Inert, and hidden ids replaced |
| Direction form, owner's idea form | Yes | Idea form yes (`originator: stand_in`), direction form no |

**Tests to write first** (Track A, file `tests/test_console_pages.py`):

1. The stand-in test is extended. It plants a lab with:
   - a candidate with two hidden arms whose scores are distinctive, such as `0.123456789`;
   - a hidden run's `stdout.log` containing `HIDDEN-CASE-MARK`;
   - an `HB-` batch;
   - ranking keys;
   - a `budget.lab_checks` event.

   It then fetches every page in `console.PAGES` and every link found on them: student, experiment, trial and meeting pages, the timeline and the dashboard. It asserts:
   - no `(?<![A-Z])(?:[HL]|HB)-[0-9]{6,}`;
   - not `0.123456789`, nor `0.12345`, nor the exponential or log of either at 4 significant figures;
   - not `HIDDEN-CASE-MARK`;
   - no ranking key;
   - no `budget.lab_checks`.
2. `/trials/H-000001` and `/trials/T-999999` on the stand-in give identical bodies and status codes.
3. The owner's console shows the hidden block, and its unreleased verdict only inside `<details>`.
4. Agent text with `<script>`, `onerror`, `javascript:`, a remote image and U+202E, placed in a claim, a checkpoint, an idea, a log line, a measure name in `train_log.jsonl` and a thread message, is inert on every new page (extends `assert_inert` [code: `tests/test_console.py`]).
5. No page has `style=` or `<script`, and every response carries `CONSOLE_CSP`.

---

## 5. The ongoing summary (decided by the owner; the rules are this plan's)

### Record and tool

**Record:** the existing `records.Checkpoint` [code: `records.py`, `Checkpoint`; spec Section 3.3 row `checkpoint`]. Student-written fields (A):

| Field | Meaning on the page | Cap |
| --- | --- | --- |
| `tried` | What it has done, and what each step showed | ≤ 8 items, each one line of ≤ 240 characters |
| `best_trial_ids` | Its best trials | Must be visible trials of the approach |
| `dead_ends` | What did not work | ≤ 8 items, each one line of ≤ 240 characters |
| `next_step` | What it is doing now | ≤ 400 characters |
| **`why`** (new) | Why it is doing that | ≤ 400 characters |

All prose together is at most 2000 characters. Lab fields (L), filled at write:

- `budget_used`: `Submission.spent(student=..., approach=...)` in node-hours and trials;
- `scores`: the working value of each `best_trial_ids` entry;
- `current_best`: from `problem_view`, rounded.

`open_questions_on_own_findings` stays empty until Phase 2. There is no body.

**Tool:** `post_checkpoint` (student), brought forward from Phase 2 [doc: spec Section 5.2]. Arguments: `approach`, `tried`, `best_trial_ids`, `dead_ends`, `next_step`, `why`. It returns the `CP-` id with its snapshots.

Checks:

- the approach is the caller's and is agreed;
- the caps;
- every placeholder resolves to a scored visible trial of this approach (as `FlowTools.resolve` does for reports);
- `typed_digits` finds no digit outside placeholders and existing ids [code: `flow_tools.py`, `typed_digits`].

It writes the record with one notebook commit, as `write_record` does.

**Why this and not a new field:** the record and the tool are already specified, the semantics fit (done, doing, why, dead ends), and the history is kept, one record per update [reasoning]. The "finished" summary needs no new field: it is the report that ended the approach (its `claim`, `summary` of at most 5 lines and 2000 characters, placeholder tables, verdict and marks) [code: `records.Report`].

**Filling placeholders for display:** `FlowTools.fill(text) -> str` (new, beside `typed_digits`). It replaces each `{{T-…:m}}` with the trial's mean over cases of measure `m` from its `agent_view` score record, and each `{{C-…:full}}` with the released rounded score. Anything else stays as it was typed. The same values are shown to both consoles. The console uses it for reports, checkpoints, digest commentary and thread summaries. It fixes a gap too: today the console shows report placeholders unfilled [code: `console.py`, `render` `/`, `t(r.claim, True)`].

### Freshness rule (enforced)

Definitions, for approach A:

- A **settled batch** of A is a batch that holds trials of A, none of which is in `CANCELLABLE` [code: `submission.py`, `CANCELLABLE`].
- Its **time** is the latest `trial.state` event among those trials.
- `summary_at(A)` is the `created_at` of A's newest checkpoint.
- `FlowTools.summary_due(A) -> {"since": time, "batch": B-id} | None` is not `None` when A has a settled batch newer than `summary_at(A)`. Hidden runs are never A's (they have `H-` ids and the candidate's arms), so the rule reveals nothing about hidden timing [reasoning].

Where it is enforced:

1. **`submit_trial`:** refused with the existing code `gate_checkpoint` [code: `lab_tools.py`, refusal codes] while `summary_due(A)` is set. The reason is: "Batch B-… of A-… has settled since your last summary. Call post_checkpoint (what you tried and what it showed, dead ends, what you do next and why), then submit." It sits where the spec's gates 5 and 6 are marked EXTENSION [code: `submission.py`, `submit_trial`]. That is a departure from the spec's Phase 2 rule "checkpoint due at `checkpoint_share` of the allocation" (C-19), to be recorded as a decision. The spec's rule can be added in Phase 2 as a second trigger.
2. **`nominate_candidate` and `submit_report`:** the same refusal, so a report or candidate always follows a current summary.
3. **Stop gate:** a student is blocked, even while it has a hold such as trials in flight, when either:
   - `summary_due(A)` is set; or
   - A has trials in flight that were submitted after `summary_at(A)`. That is, after submitting it must say what is running and why before it waits.

   The text names `post_checkpoint`. The existing eight-blocks limit and its event `agent.stop_gate_exhausted` still apply [code: `lab_view.py`, `stop`, `STOP_LIMIT`].
4. **`lab_state`:** returns `summary_due` per approach, so the student sees it at every start.

Result: the summary is updated at least once per submit-and-wait cycle, after submitting (doing and why) and after results (what it showed). This is the owner's "updated as the agent runs experiments". Q-UI-10 asks whether the Stop-gate part is too strict.

**What the console shows when the summary is out of date:** a line in the `err` CSS class above the student's prose, "Out of date since `<time>`: batch B-… settled after this summary", and "out of date" in the dashboard and experiment-list columns. The lab's factual part is always current, because it is computed at page time.

**Role files:** `roles/student.md` gains a "Your summary" section (when, what each field means, no typed numbers), and the Stop section's text changes. `roles/postdoc.md` gains the `summary` argument of `reply_request` and `set_idea_note_status`.

---

## 6. Token use per agent: deferred (Q-UI-9)

What exists:

- The lab's own reading, `state/lab_reading.json`, has the account's five-hour and seven-day percentages [code: `control.py`, around line 1086, `Reading`].
- The agents' own `~/.lab/usage.json`, written by `hooks/status_line`, holds the same account-wide percentages and is untrusted [code: `hooks/status_line`, `control.read_usage_files`].
- All agents share one account, so per-agent percentages do not exist.
- Claude Code's status-line input also carries `cost.total_cost_usd` (an estimate per session that resets at `/clear`) and the *current* context's token counts, not cumulative totals [doc: https://code.claude.com/docs/en/statusline, the table of fields].
- the_lab.api's Agents view reads token totals only for agents it launched, which we do not use.

Smallest later step: the status line also writes `cost_usd`, the `Reading` model gains an optional field, and `Control` keeps the last readings for the Agents page. They would be labelled "agent-reported, estimate". The account-wide lab reading could be shown on the Agents page at once; it is a three-line addition, offered as an option in Track A.

---

## 7. Weights & Biases (decided: option (a); replaced by D-072, option C)

*Replaced: the owner chose option C of Q-UI-4 (16 Dec 2026) and D-072 records what was built. The text below is the first design, kept as history.*

The spec already reserves `wandb: {entity, project, key_file} or null` in `lab.yaml`, set to null in Phase 1. It lists the upload as an open point: "only a copy staged under R-READ, never for hidden kinds, and only in a container, because `wandb sync` follows links (review M2)" [doc: spec Section 2.3 row `wandb`; Section 12; Section 4.1 `out/` contents].

### 7.1 Flow

1. **Trials.** When `wandb` is set, the trial container gets `-e WANDB_MODE=offline -e WANDB_DIR=/out -e WANDB_SILENT=true`, beside the existing `-e HOME=/tmp` [code: `trial.py`, around line 566, the `podman-hpc run` argument list; its test compares the list]. The project's code calls `wandb.init` as usual and writes `out/wandb/offline-run-*/`. Offline mode keeps the run local, and `wandb sync <run folder>` uploads it later [doc: https://docs.wandb.ai/support/run_wandb_offline; https://docs.wandb.ai/support/save_metrics_offline_sync_them_wb_later].

   Note: the W&B folder counts toward `out/` limits, which the scorer also enforces: 10 000 entries and depth 8 [code: `scorer.py`, `MAX_ENTRIES`, `MAX_DEPTH`]. A run that logs many media files can make its trial `invalid`. `docs/design/trials.qmd` must say so.
2. **Which runs.** A run is uploaded only if its kind is in `scoring.VISIBLE_KINDS`, its id starts with `T-`, it is in a terminal state (`scored`, `counted`, `failed`, `invalid`), and `wandb` is set. The check reuses `VISIBLE_KINDS` and does not copy it. Hidden kinds are never uploaded, whatever they wrote.
3. **Staging (R-READ).** A new `rread` operation, `stage`, runs in a killable child with a 30 s deadline. It does:
   - `list_tree(out/wandb)` (no link followed, regular files only, caps on entries and depth) [code: `scorer.py`, `list_tree`];
   - refuses the whole run if it is over `wandb.max_bytes` (default 64 MiB) or `wandb.max_files` (default 2000), or if it holds an `.html` file;
   - copies each file with `read_file` into a fresh mode-700 folder `<scratch>/wandb_stage/<trial>/`.
4. **Sync.** One at a time, polled once per `Submission.step` pass as the scorer is (`self.scorer` pattern), in a new method `Submission.sync`. It runs a named `podman-hpc run --rm` of a pinned W&B image with:
   - the agent containers' network (`--network pasta:--map-guest-addr,none`: internet, no route to host services) [code: `docs/sites/perlmutter.qmd` Section 3];
   - the trial wall's kernel limits (no capabilities, no new privileges, read-only image, process limit);
   - the staged folder mounted read-only, and no other mount;
   - the key in a mode-600 env file written for this run and deleted after.

   The command is `wandb sync --entity <E> --project <P> --id <run id> /stage/offline-run-*`. The flags force entity, project and run id: `--entity` and `--project` "override" the values in the file, and `--id` "upload[s] to an existing run ID" [doc: https://docs.coreweave.com/ref/cli/wandb-sync/, the W&B CLI reference, reached by redirect from docs.wandb.ai; read 2026-12-15]. **Unverified:** that `--id` creates the run when it does not exist, and which characters a run id accepts. A site test must settle both; the fallback id is the trial id in lower case without the hyphen. Timeout 10 min, killed by container name as the scorer is [code: `docs/sites/perlmutter.qmd` Section 8, item 2].
5. **Record.** After exit 0, `result.json` gains `wandb_run: "<entity>/<project>/runs/<id>"` (`RunResult`, written by `dump_result`). The console links `https://wandb.ai/<that>`. The address is built by the lab from owner settings and the trial id, never parsed from the sync's output. On failure, it is tried again with back-off (1, 4, 16 minutes), then the owner gets `wandb.failed` (owner, operations; new row in `pings.EVENTS`) and the console shows "W&B upload failed". It never touches the trial's state, score or charge.
6. **Off by default:** `wandb: null`. A test proves that with `null` no `WANDB_*` variable reaches the container and no `stage` or `sync` runs.

### 7.2 Attack surface of syncing what a trial wrote

| What a malicious trial could put in its offline run | Effect if synced on the login node | Mitigation in the plan |
| --- | --- | --- |
| Links, or file records naming absolute paths (artifacts, `files/`) | Upload of lab files: the private repository, hidden cases, secrets. Review M2 notes that `wandb sync` follows links | Staging copies regular files only, without following links. The container mounts only the copy, so any path resolves inside the image |
| A crafted `.wandb` record stream (a binary record log parsed by W&B's sync code) | A parser bug could run code with the owner's rights on the login node, which would be total compromise | The parser runs only inside the container: no lab mount, no capabilities, seccomp, memory and process limits. The worst case is the container's network and the key (next row) |
| Records naming another entity, project or run id | Writing into other projects the key can reach | `--entity`, `--project` and `--id` are forced |
| The key itself, read by a compromised sync container | Misuse of the W&B account | Use a W&B **service-account** key limited to one project (owner action; the scoping is to be confirmed in W&B's team settings). Residual risk: that project's data |
| HTML or markdown panels | Phishing the owner on wandb.ai | `.html` files are refused at staging. The curves the console draws remain the lab's; W&B shows trial-reported numbers, labelled so on the console |
| Huge or numerous files | Disk and time | Caps at staging, one sync at a time, timeout |

**Tension for the owner (Q-UI-4).** The brief says the key "never enters a container". With the sync in a container, the key must be inside that one lab-run container, though never in a trial or agent container. The alternative, running the sync on the login node so the key stays outside containers, puts the file parser on the login node, which is the worse risk. A third option avoids both but costs more code: a no-network container converts the offline run into plain numbers, and lab code on the login node uploads them with the key. It needs W&B's file format, which W&B does not document as a public API. Recommendation: the key in the sync container only, with a project-scoped service-account key.

### 7.3 What the owner must supply

- A W&B entity (team or user) and a **private** project.
- An API key, preferably a service account limited to that project, saved as `<private>/secrets/wandb_key` (mode 600; never committed, never mounted in a trial or agent container).
- The `lab.yaml` settings: `wandb: {entity: <E>, project: <P>, key_file: secrets/wandb_key, max_bytes: 67108864, max_files: 2000}`.
- Agreement to build and pin a small sync image (pinned W&B version, by digest, like the other images [code: `docs/sites/perlmutter.qmd` Section 13]).
- The project's training code must call `wandb.init`. The lab only sets offline mode.

---

## 8. Work breakdown (three parallel tracks, then serial work)

The interfaces are fixed first, in one small commit on the shared branch, so the tracks can work against them:

- `FlowTools.fill(text) -> str`;
- `FlowTools.summary_due(approach) -> dict | None`;
- the `lab_state` student approach entries gain `flow_status`, `task`, `summary_due` and `one_line`;
- `RunResult.wandb_run: str | None = None`;
- the `rread` files request gains `"as": {label: "json" | "tail" | "series"}`.

No two tracks edit the same function.

### Track A: console pages, drawing and reads

- **Files:** `autoresearch/console.py`, `autoresearch/rread.py` (`read_files` only), `autoresearch/durable.py` (`read_jsonl`), `autoresearch/lab_view.py` (`problem_view` only), `tests/test_console_pages.py` (new), `tests/test_console.py` (route moves and the stand-in test), `tests/test_rread.py`.
- **New or changed functions (few, broad):**
  - `Console.answer`: routes and path ids. `PAGES` gains `/needs`, `/students`, `/experiments`, `/trials`, `/meetings` and `/timeline`; ids are matched with `^/(students|experiments|trials|meetings)/([A-Za-z0-9-]+)$`.
  - `Console.view(page, ident, csrf)`: collect, read, compose (Section 3.7).
  - `Console.collect(page, ident)`: under the lock.
  - Module functions `seed_table`, `curves_svg`.
  - `Console.act`: `/direction` and `/idea` actions.
  - `render`: `/` becomes `/needs`.
  - `rread.read_files`: modes.
  - `durable.read_jsonl(tail_bytes=)`.
  - `problem_view(student=None)`.
  - Optional: the lab reading on the Agents page.
- **Tests to write first:**
  - every page of Section 3 renders from a planted lab;
  - the hidden-material tests of Section 4;
  - numerical tests of `seed_table` (mean, SD with n − 1, n = 1, n = 0, retries, a repeated seed, the log row) and of `curves_svg` (scaling, log choice, at most 400 points per series, non-finite values);
  - an rread `series` read of a file that grows while it is read, and a stuck child;
  - no `style=` or `<script`;
  - a page whose file read times out still renders;
  - the student-row "task" priority order, with fake `lab_state` dicts;
  - a POST `/direction` writes a `Direction` record with `originator: professor`, and the stand-in's is refused.
- **Acceptance check:** `uv run pytest tests/test_console*.py tests/test_rread.py` passes. A manual pass on the test lab through `ssh -L` shows every page in a real browser, curves included.

### Track B: summary, flow status, ideas, thread summaries

- **Files:** `autoresearch/records.py` (`Checkpoint`: add `why`; `Request`: add `closing_summary`), `autoresearch/flow_tools.py`, `autoresearch/submission.py` (`submit_trial` only: the gate call), `autoresearch/trial_tools.py` (`nominate_candidate` only), `autoresearch/lab_view.py` (`stop`, `lab_state`), `autoresearch/lab_tools.py` (codes, if needed), `roles/student.md`, `roles/postdoc.md`, tests.
- **New or changed functions:**
  - `FlowTools.post_checkpoint`;
  - `FlowTools.post_idea_note`, `FlowTools.set_idea_note_status`;
  - `FlowTools.fill`, `FlowTools.summary_due`;
  - `FlowTools.reply_request`: `summary` required with `close`;
  - `FlowTools.write_approach_note`: one-line claim of at most 200 characters;
  - `FlowTools.submit_report`: the gate;
  - `FlowTools.tools()`: the three new tools, offered in Phase 1;
  - `LabView.stop`: the two new block conditions;
  - `LabView.lab_state`: `flow_status`, `task`, `summary_due`, `one_line`.
- **Tests to write first:**
  - the `post_checkpoint` caps, typed digits, placeholders of another approach refused, trial ids of another approach refused;
  - `summary_due` with batches settling one after another, retries after lab faults, and a batch whose last trial is cancelled;
  - `submit_trial`, `nominate_candidate` and `submit_report` refused with `gate_checkpoint` while the summary is due, and accepted after a checkpoint;
  - the Stop gate blocks when trials were submitted after the last checkpoint, and allows stopping after one;
  - the eight-block exhaustion still fires;
  - `flow_status`, one case per row of the table in Section 3.1.1;
  - `fill`: a visible trial, a released candidate, and an unreleased or hidden one left as typed;
  - `reply_request(close=True)` without `summary` is refused;
  - idea notes: roles, caps, "taken" derived from `builds_on`;
  - a real-server flow test (`tests/test_flow_real_server.py` pattern) for `post_checkpoint`.
- **Acceptance check:** `uv run pytest tests/test_flow_tools.py tests/test_lab_view.py tests/test_submission*.py tests/test_trial_tools.py tests/test_roles.py` passes, and the rehearsal driver's student still completes a cycle once its script posts checkpoints.

### Track C: W&B upload

**Replaced by D-072 (16 Dec 2026): the owner chose option C of Q-UI-4, so the lab uploads its own numbers and there is no sync container, `stage` operation, staging or `RunResult.wandb_run`. The text below, and Section 7, are kept as the history of the first design.**

- **Files:** `autoresearch/submission.py` (`Settings`: a new `WandbSettings(Keys)`; new method `Submission.sync`; `step` calls it), `autoresearch/records.py` (`RunResult.wandb_run`), `autoresearch/trial.py` (the container env lines), `autoresearch/rread.py` (new `stage` operation and its `OPS` entry), `autoresearch/scoring.py` (new `sync_wandb(stage_dir, settings, key_file, timeout_s)`, modelled on `score_trial`'s container run and kill), `autoresearch/pings.py` (`EVENTS` row `wandb.failed`), `containers/` (sync image recipe), tests, `tests/site/test_wandb_site.py` (`site` marker).
- **Tests to write first:**
  - off by default (no env, no child);
  - hidden kinds never staged, even when their `out/wandb` exists;
  - staging refuses links, an `.html` file, too many files and too many bytes;
  - the argument list of the sync container: forced `--entity`, `--project` and `--id`; only the stage mounted; the network flag; no lab path;
  - the key file is read with `check_private`, and the env file is mode 600 and deleted;
  - retries and back-off, then `wandb.failed`;
  - `wandb_run` written only after exit 0;
  - one sync at a time, polled, never under a long wait;
  - the site test: a real offline run synced to a throwaway project; whether `--id` creates the run; the accepted id characters.
- **Acceptance check:** the unit tests pass. The site test passes once the owner supplies a key. A planted malicious run (a link to a lab file, a run record naming another project) uploads nothing outside the configured project.

### Serial work after the tracks

1. **Join:**
   - `serve` passes `LabView` to `Console` (`lab_manager.serve` wiring);
   - the console uses `fill`, `summary_due` and the `lab_state` keys, and links `wandb_run`;
   - the rehearsal's scripted student posts checkpoints;
   - the whole suite and `uv run pre-commit run --all-files` pass.
2. **Adversarial review** with a fresh context (`CLAUDE.md`, Workflow). It targets: hidden leakage on the new pages, the freshness rule (can a student dodge it), the staging and sync wall, and the lock (a page that holds it while reading files).
3. **Spec, design pages, user page, decisions and questions** (Section 9).

---

## 9. Spec and documentation changes

**`docs/notes/plans/interface_spec.md`:**

- **Section 7**
  - "Pages in Phase 1": add the dashboard, `/needs`, students, experiments, trials, meetings and timeline pages, and their R-VIEW rules (Section 4).
  - "the_lab.api's dashboard": not embedded; owner-only optional tunnel to the visible server only; correct the W33 claim about scripts in output frames.
  - "Agents": token use stays deferred.
- **Section 3.3**
  - `checkpoint` row: the `why` field, the caps, Phase 1.
  - `request` row: `closing_summary` (P).
  - `idea_note` row: Phase 1 tools, "taken" derived from `builds_on`.
  - `direction` row: may be written by the professor from the console in Phase 1.
  - `approach` row: `claim` is one line of at most 200 characters.
- **Section 3.4:** `RunResult.wandb_run`.
- **Section 2.3:** the `wandb` row, now Phase 1 and optional: `entity`, `project`, `key_file`, `max_bytes`, `max_files`.
- **Section 4.1:** `out/` contents, the W&B upload and its effect on the `out/` limits.
- **Section 5.2:** `post_checkpoint`, `post_idea_note` and `set_idea_note_status` move to "From 1". `reply_request` gains `summary`. `lab_state` gains the new keys.
- **Section 5.3:** gate 6 redefined by the settled-batch rule (C-19's share rule kept for Phase 2).
- **Section 5.4:** the Stop rule's two new block conditions.
- **Section 8:** the event `wandb.failed`.
- **Section 12:** the W&B open point closed.
- A revision-6 changelog row.

**Design pages:**

- `docs/design/console.qmd`: pages, data flow and lock, curves, R-VIEW per page, what is not built.
- `docs/design/lab_tools.qmd`: the new tools, the gate, the Stop rule, `lab_state` keys.
- `docs/design/records.qmd`: checkpoint, idea note, request summary, run result.
- `docs/design/trials.qmd`: W&B env and limits.
- `docs/design/submission.qmd`: the sync step.

**New user page**, `docs/guide/console.qmd` ("Using the console", added to the navbar in `docs/_quarto.yml`):

- run `autoresearch status` on the login node (it prints the forwarding command);
- from the laptop, `ssh -L 8765:<sockets folder>/console.sock <login node>` (the command printed);
- open `http://localhost:8765`;
- log in with the console password (`autoresearch console-password`);
- a tour of each page and what "out of date" means;
- that W&B links open W&B's own site.

The page must not name any node or allocation.

**Decisions** (`docs/notes/decisions/log.md`):

- the console re-implements rather than embeds;
- experiment = approach;
- the freshness rule replaces gate 6's Phase 2 share rule for now;
- the Phase 2 tools brought forward;
- the W&B sync design.

**Questions:** Section 10, copied into `docs/notes/questions/open.md`.

---

## 10. Questions for the owner

Work proceeds on each recommendation.

**Q-UI-1. What is an "experiment"?**
- (a) An approach, with per-seed tables per configuration inside it. **Recommended**: it carries the summary's "done, doing, why, findings", and it matches the_lab.api's idea-and-experiments structure.
- (b) A configuration (one `submit_trial` setting over several seeds) as its own page. Each would then need its own prose, through a new `submit_trial` argument and a findings tool.
- (c) A batch. A packing detail; it mixes unrelated calls.
- (d) A trial. One seed; no table.

**Q-UI-2. Mean and SD on which scale?**
- (a) Arithmetic only.
- (b) Arithmetic for every measure, plus a mean and SD of log score row for the primary score, the scale the acceptance rule uses. **Recommended.**
- (c) Log only. Harder to read.

**Q-UI-3. Hidden evaluation detail on the owner's console?**
- (a) None; released and rounded only, as today.
- (b) Per-run and per-seed values, mean and SD, and the unreleased verdict, statistic and bound, in a collapsed block marked "never quote to the lab". **Recommended.** Risk: hidden numbers retyped into a message to the postdoc.
- (c) Also per-case values. Shows the hidden cases' structure; not recommended.

**Q-UI-4. Where does the W&B key live during a sync?**
- (a) Only inside the lab's own sync container, which mounts only the staged run, with a project-scoped service-account key. **Recommended.**
- (b) On the login node, with the sync run there. The key never enters a container, but the parser of trial-written files runs with your rights next to the lab.
- (c) A no-network container converts the run to numbers, and the login node uploads them. Safest, but more code, and it depends on W&B's undocumented file format.

**Q-UI-5. A direction now?**
- (a) Wait for Phase 3; the dashboard says "not set".
- (b) A console form for you to write a `Direction` record now, shown on the dashboard. **Recommended**: one action and an existing record. Problems are linked to it later, in Phase 3.

**Q-UI-6. A list of future ideas now?**
- (a) Show only what exists: handoff `next_ideas`, the derived revisit list, proposed approach notes.
- (b) Also bring the Phase 2 idea-note tools forward without the similarity check, with a console form for you. **Recommended.**

Sub-question: should digits be allowed in idea text? Recommended: yes, as in approach notes, since ideas are plans, not results.

**Q-UI-7. Build `call_meeting` and `write_synthesis` now?**
- (a) Keep them in Phase 3 and show threads with summaries now. **Recommended**: meetings need rounds, deadlines, invitee rules, the skeptic's critique and board writes with versioned retries, which is several hundred lines and a real-server test.
- (b) Build them now. Delays the rest of this work.

**Q-UI-8. Summaries of today's threads?**
- (a) A factual header from records only.
- (b) Header, plus a one-paragraph summary required when the postdoc closes a request (`reply_request(close=True, summary=...)`), with typed digits refused. **Recommended.**

**Q-UI-9. Token use per agent?**
- (a) Defer. **Recommended.** Only account-wide percentages are trustworthy today.
- (b) Show each session's self-reported cost estimate from the status line, labelled "agent-reported".

Tell us what "token use" should mean for you: share of the account's limits, or cost per session.

**Q-UI-10. How strict is the summary rule?**
- (a) Gates only: summary due after each settled batch, before the next submit, candidate or report.
- (b) Gates, plus the Stop gate after each submission. **Recommended**: the page then always says what is running and why.
- (c) Also a summary at least every 24 hours while trials run. Mostly redundant with (b).

---

## Confidence

**Sure** (read from code):
- What the_lab.api's dashboard shows, and that it is not built here.
- How our batches appear in the_lab.api.
- The console's CSP and its single-lock rendering.
- Where trial logs and `train_log.jsonl` live, and how `get_trial` reads them.
- The score record shape and `agent_view`.
- That `Checkpoint`, `IdeaNote`, `Meeting` and `Direction` exist as records with no tool writing them.
- That `call_meeting` and `write_synthesis` are not built.
- That `reply_request` is how the postdoc closes a request.
- The Stop gate's structure.
- `spent(agent_view=True)` for pool figures.
- That `wandb sync` has `--id`, `--project` and `--entity` overrides (W&B's CLI reference).

**Unsure:**
- Whether `wandb sync --id` creates a missing run, and which run-id characters W&B accepts (needs the site test).
- Whether W&B service-account keys can be limited to one project.
- That the admin login can read every thread and search by `from_agent` on the_lab.api.
- Real-browser rendering of the inline SVG through the tunnel (reasoned from CSP Level 3, not tried).
- The NIST handbook section number (link not opened).
- Whether the freshness rule makes students post too many checkpoints. Each is a notebook commit under the lab lock, and commits can be slow (`long_waits_under_the_lab_lock.md`). If so, batch the commit, or relax rule (b) of Q-UI-10.
- How long `read_files` in `series` mode takes on a busy Lustre for 32 large logs; the 30 s deadline bounds it.

**Judgment** (mine):
- experiment = approach;
- the dashboard replaces `/` and Needs-you moves to `/needs`;
- the caps (200, 240, 400, 600, 2000 characters; 8 configurations and 32 trials per page; 200 buckets);
- min/max downsampling;
- W&B staging limits (64 MiB, 2000 files, no HTML).

## Connections

- `autoresearch/console.py` (pages, `Console.t`), `show.py` (`show`, `CONSOLE_CSP`).
- `lab_view.py` (`lab_state`, `problem_view`, `stop`, `approach_ended`; `submission.CANCELLABLE`), `trial_tools.py` (`ranked`, `score`, `grid`, `get_trial`), `scoring.py` (`VISIBLE_KINDS`, `agent_view`, the container-run pattern).
- `submission.py` (`runs`, `last`, `results`, `experiment`, `spent`, `step`, `submit_trial`, `launch`), `rread.py` (`Child`, `read_files`), `scorer.py` (`read_file`, `list_tree`, limits), `durable.py` (`read_jsonl`).
- `flow_tools.py` (`typed_digits`, `resolve`, `reply_request`, `write_approach_note`, `lab_threads`), `records.py` (`Checkpoint`, `IdeaNote`, `Meeting`, `Direction`, `Request`, `RunResult`), `pings.py` (`event_class`, `OWNER_CLASSES`, `EVENTS`), `control.py` (`read_usage_files`, `Reading`), `trial.py` (container env).
- Spec Sections 2.3, 3.3, 3.4, 4.1, 5.2 to 5.4, 7, 8 and 12; `docs/design/console.qmd`, `trials.qmd`, `the_lab_api.qmd`; `docs/notes/plans/research_flow.md`; `docs/notes/issues/long_waits_under_the_lab_lock.md`.
- Pinned the_lab.api: `dashboard/src/app.tsx`, `components/nav-rail.tsx`, `components/detail-panel.tsx`, `views/*.tsx`, `the_lab/browser_security.py`, `the_lab/routes/messages.py`, `README.md`.

### Critical Files for Implementation
- autoresearch/console.py
- autoresearch/flow_tools.py
- autoresearch/lab_view.py
- autoresearch/submission.py
- autoresearch/rread.py

---

## Revision 1 (15 December 2026): corrections after the adversarial review

An independent reviewer checked this plan against the code before any coding
(`research/2026-12-15_console_plan_review.md`). **Where this revision and the text above
disagree, this revision wins.** Coding agents read this section first.

### R1. Hidden runs carry approach ids (the plan's line "Hidden runs are never A's" is wrong)

`nominate_candidate` gives both arms of a hidden evaluation an approach id (the challenger's, and
for the incumbent arm the approach of the current best, often another student's), and reruns keep
it. Lab runs (`locked_test`, `planted`) have a problem and no approach.

- One function is the only source of "the trials of an approach":
  `Submission.approach_trials(approach, kinds)`. The freshness rule and the Stop gate pass
  `{"agent"}`. Pages shown to the stand-in pass `VISIBLE_KINDS`. Only the owner's console may ask
  for more.
- `/experiments/P-…` filters by `VISIBLE_KINDS`.
- Charges shown to the stand-in use `spent(student=…, approach=…)` or `kinds=VISIBLE_KINDS`.
- Tests plant hidden runs whose approach is a live approach, and others whose approach is the
  incumbent's, and assert that refusal texts, Stop decisions, counts, charges and `summary_due`
  are the same as in a lab without those runs.

### R2. The freshness rule: gates only, and it can never trap an agent

Q-UI-10 is settled as option (a) for this build: **gates only**. The Stop gate is not changed.
(The review showed that a Stop-gate block cleared only by a successful checkpoint can loop without
end, because every tool call resets the Stop counter, and that it would keep agents running
during a usage pause or a wind-down.)

- `summary_due(approach)` is `None` unless the approach is `agreed` or `student_choice_stands`,
  has not ended (`approach_ended`), and its student is not `replaced`.
- **Settled batch:** every `agent` trial of the approach in the batch is in `counted`, `invalid`,
  `failed`, `cancelled` or `rejected`, no lab-fault retry is pending, and at least one trial
  started. Its moment is the journal sequence number of the event that settled it, compared with
  the sequence number of a new journal-only event `checkpoint.posted`. Kept in memory beside
  `Submission.last`; no rescan of the journal per call.
- The refusal is part of `Submission.check_call` (before the bundle and import of gate 3), and of
  `nominate_candidate` and `submit_report`. The refusal text names only `B-` batches of kind
  `agent`.
- `post_checkpoint` accepts approaches that are `agreed` or `student_choice_stands`.
- The decision entry must say that D-047's screening rule is untouched, and that this departs
  from spec gate 6 and D-046 (a checkpoint at each quarter of the budget) until Phase 2.

### R3. Where the new functions live (no circular import)

- `Submission`: `approach_trials`, `summary_due`.
- `LabView`: `student_view(student) -> dict` (the student part of today's `lab_state`, which
  `lab_state` then calls; the console calls it directly, no fake `Agent`); each approach entry
  gains `flow_status`, `task`, `summary_due`, `one_line`. `finished_students` moves here (one
  copy). `problem_view(problem, student: str | None)`.
- `FlowTools`: `fill(text)` (also shows the evaluator version of the values it fills),
  `post_idea_note(originator, idea, prompted_by, belongs_to)` and
  `write_direction(originator, title, goal)`; the tool wrappers and the console forms both call
  these, so each record has one writer.
- The console reaches `LabView` through `self.flow.view`; the plan's "serve passes LabView" join
  step is dropped.
- One page builder in the console: the old pages and the new ones go through the same
  collect, read, compose path.

### R4. Digits in student prose (owner question Q-UI-11; proceeds on the recommendation)

`typed_digits` refuses every digit outside a placeholder, and placeholders exist only for scores,
so a summary could not say "lr 1e-3" or "ResNet-50"; and report claims and summaries are not
digit-checked today, so the plan's "as everywhere else" was wrong. Recommendation, built unless
the owner says otherwise: checkpoint and idea prose **may contain digits**, as approach notes and
report claims may; every block of agent prose is shown under the line "written by <agent>, not
checked by the lab"; the factual part beside it is lab-composed. New agent text fields refuse a
leading `[lab]`, `[professor]` or `[stand-in]`.

### R5. Statistics

- The log row is the acceptance rule's own per-seed variable: per trial, the mean over cases of
  the log of each case's score; then the mean and the n − 1 standard deviation across seeds. The
  row is left out if any score is 0 or below.
- A repeated seed counts once: the latest scored trial of that seed; the others are listed as
  "repeat, not counted".
- The configuration key also holds the working evaluator's commit and case set, `template_sha256` (the `lab.yaml` commit for an old record), the site file's commit and `data_sha256` (changed from `evaluator` and `config_commits` by Q-UI-16, D-073). Scores of
  different evaluator versions are never mixed in one mean: the version is a column, and rows
  that differ from the newest version are left out of the mean. Overrides are compared by key.
- Each table says "n of m" (values used, trials listed).

### R6. Reading logs and curves

- Curve data is rounded to 6 significant figures in the child, 100 buckets per line, and read by
  one child per configuration, so the output stays under `rread.OUTPUT_CAP`.
- `tail` mode reads from the end with its own `fstat` and positioned read under the no-follow
  rules; `series` mode on a file over 8 MiB reads the last 8 MiB, drops the first partial line and
  labels the curve "last part only".
- `train_log.jsonl` lines: only top-level objects; keys of at most 64 characters from
  `[A-Za-z0-9_./-]`, the first 16 distinct keys only; values finite `int` or `float`, not `bool`;
  `step` a non-negative integer, sorted, the last value kept for a repeated step; integer strings
  and nesting bounded; everything else counted and reported as dropped.
- Each page has a time budget and renders what it has.
- Records are read once per page and passed down, not once per student.
- Threads are read with `peek=1` and paged; a plain read would mark messages delivered.
- No agent string in any SVG attribute; the curve classes go in the `CSS` constant of
  `console.py`; `CONSOLE_CSP` is in `show.py`.

### R7. The stand-in's console

- The timeline uses an allowlist of event names (the filter in the plan let unknown events
  through).
- No history of `waiting_for` changes and no times of them; state changes only.
- No SVG (the stand-in reads pages as text): the legend table only. `roles/standin.md` is updated
  for the moved "Needs you" page.
- Dashboard "blocked by" shows only `budget_problem` and `budget_student` (the site budget leaks
  hidden charges, Q-BUDGET-3).

### R8. The owner's hidden detail (Q-UI-3 restated)

Each hidden run is one case and one seed, so "per-run values" are per-case values: options (b)
and (c) were the same. New recommendation: hidden numbers appear only **after the verdict is
released**, on a separate page `/hidden` with no forms; `/message` refuses text that contains a
number shown on that page. The owner chose this, option (b), on 16 Dec 2026; it is built as
`/hidden/<C-id>` and every owner text box (`console.TEXT_FIELDS`), not only `/message` (D-076).

### R9. Direction, ideas and discussion summaries must reach the lab

- The current direction and the open idea notes are added to the postdoc's `lab_state`
  (recommendation of Q-UI-12; students see the ideas of their own problem).
- The direction form says "changes take effect at once and are not approved" (the Phase 3
  `direction_change` approval is not built).
- A closing summary is also required when the postdoc answers a `blocked` or `more_budget`
  request, since most requests are closed by the lab itself and would otherwise have none.

### R10. Items of the_lab.api's dashboard that the first draft dropped

Added to the research dashboard: key figures (experiments finished and running, the number since
the last current best, open ideas), a chart of each problem's score over time across experiments
(server-drawn, visible working-evaluation means only), and a queue view (pending, queued and
running batches with their holds; for the stand-in without hold history).

### R11. Weights & Biases: held for the owner (Q-UI-4 restated)

The review found that the approved design (the trial logs offline; the lab runs `wandb sync` on
the trial's files in a container that holds the key) lets a crafted run make the sync upload the
key itself, may not pin the destination, sends machine details to W&B, and would show agents the
owner's W&B entity and project through `get_trial`. Safer design, recommended: **the lab
uploads, from the login node, numbers it already reads safely** (each curve from
`out/train_log.jsonl` through the `series` read, the lab-measured scores, charges and settings),
with the run id set from the trial id; no trial-written W&B file is parsed, and the key enters no
container. The owner loses what a trial's own `wandb.log` would add (system metrics, media,
tables, artifacts, its config dump). Either way: no W&B field in `result.json` (the address is
computed from settings and the trial id), uploads at fixed times, never hidden kinds, off by
default. **Track C does not start until the owner chooses.**

### R12. Tracks

- **Track A** (console): `console.py` only, `rread.read_files` modes (`json`, `tail`
  `{"text", "truncated"}`, `series` `{measure: {"points": [[step, value], …], "dropped": int}}`),
  `problem_view`, `roles/standin.md`, and the shared planted-lab fixture with hidden runs that
  carry approach ids.
- **Track B** (records and rules): `records.py` (`Checkpoint.why`, `Request.closing_summary`,
  the `checkpoint.posted` event), `Submission.approach_trials`, `summary_due`, `check_call`,
  `LabView.student_view` and the status and task rules, `FlowTools.fill`, `post_checkpoint`,
  `post_idea_note`, `set_idea_note_status`, `write_direction`, `reply_request(summary=)`, the
  student and postdoc role files.
- The signatures above are committed first as stubs on the shared branch; then A and B run in
  parallel; then the join, the spec rows and the design pages, serially.
- Out of scope: the lab reading on the Agents page and per-agent token use (Q-UI-9).

### New questions for the owner (copied to `questions/open.md`)

- **Q-UI-11. May students type numbers in summaries and ideas?** (a) Yes, shown as "written by
  the student, not checked by the lab". **Recommended.** (b) No: add placeholders for settings.
- **Q-UI-12. Who sees the direction and the ideas?** (a) You only. (b) The postdoc sees the
  direction and all open ideas; students see the ideas of their problem. **Recommended**, so the
  lab acts on them.
- **Q-UI-13. "Specific task it is working on":** (a) the lab's view of what the student is doing
  or waiting on (for example "4 trials running"). (b) The student's own words for its current
  step, from its latest summary. (c) Both, the lab's line first. **Recommended.**
- **Q-UI-14. Will the W&B project ever be shared or public, and may agents know its name?** If it
  may be shared, node names and upload times are scrubbed. Recommended default: private, and
  agents are not told.
