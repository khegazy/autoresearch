---
kind: research
area: console
status: open
opened: 2026-12-15
---
# Adversarial review of `docs/notes/plans/experiment_pages.md` (branch `plan/experiment-pages`, at commit f90e603)

I worked read-only. Each statement below is labelled:
- **verified**: I read the code, the documentation, or the pinned the_lab.api clone.
- **source**: from an external document, which I cite.
- **reasoning**: my own judgment.

The plan is careful in many places. However, one of its load-bearing claims is false: hidden runs do carry an approach id. Its freshness rule can also livelock with the Stop gate. Both must be fixed before three agents build in parallel.

## 1. The most important findings

### 1.1 BLOCKER: hidden runs carry approach ids, so the freshness rule and the experiment pages leak hidden material

**Evidence (verified).**
- `nominate_candidate` (`trial_tools.py`, the `add_batch` call near line 417) creates both arms with `approach=arm_approach`. The challenger arm gets the student's approach. The incumbent arm gets `best.approach`, which is often another student's approach.
- `judge` (near line 567) creates reruns with `approach=first.approach`.
- The `RunRecord` docstring says hidden kinds have no student but may have a problem and an approach.
- Lab-launched `locked_test` (`H-`) and `planted` (`L-`) runs have `approach: null` and a problem. So the plan's "lab runs on P-…" pseudo-experiment (all runs with a null approach on that problem) would collect them too.
- The plan says the opposite at line 499: "Hidden runs are never A's".

**Consequences, if the plan is built as written (reasoning from the code above).**
1. **Refusal text.** `summary_due(A)` would treat an `HB-` batch as a "settled batch of A". The `submit_trial` refusal text "Batch B-… of A-… has settled" would then name an `HB-` id to the student.
2. **Stop gate (b), "trials of A in flight submitted after the last checkpoint".** It would block the student while its candidate's hidden runs run. When the block lifts, the student learns when they ended.
3. **Another student.** The incumbent's student would suddenly have a summary due when someone else nominates, and again when those hidden runs settle.
4. **Trial counts on experiment pages.** The counts would include 2 × cases × k hidden runs (each hidden run is one case and one seed, verified). This reveals the number of hidden cases to the stand-in.
5. **Charges.** `Submission.spent(approach=A)` (plan Section 3.3, header) has no kind filter. It would add measured hidden charges, and for the incumbent arm it charges them to another approach.

**Change to the plan.**
- Every new reader must take an approach's trials from one function:
  - `kind == "agent"` (with `student == owner`) for the freshness rule and the Stop gate;
  - `kind in VISIBLE_KINDS` for pages shown to the stand-in.
- Charges shown to the stand-in must use `spent(student=…, approach=…)`, which already excludes runs with no student (verified), or `kinds=VISIBLE_KINDS`.
- Section 4's tests must plant hidden runs whose `approach` is a live approach, and another whose `approach` is the incumbent's. They must assert that refusal texts, Stop decisions, counts, charges and `summary_due` are identical to a lab without those runs.

### 1.2 BLOCKER: the Stop-gate part of the freshness rule can loop without end and burn account usage

**Evidence (verified).**
- `LabView.post_tool` deletes the Stop-block counter on every tool call ("a tool call ends a run of Stop blocks", `lab_view.py` near line 223).
- The `PostToolUse` hook has no matcher, so it fires after every tool (`agent.py` line 327).
- A lab-tool refusal is returned as HTTP 200 with `ok: false` (`lab_tools.py` near line 259), so it is a successful tool call.
- So the 8-block limit (`STOP_LIMIT`) only fires if the agent makes no tool call between attempts to stop.

**The loop (reasoning).** The plan's new block can only be cleared by a successful `post_checkpoint`.
- A student whose checkpoint is refused (typed digits, caps, a placeholder that does not resolve, an approach it cannot write to) calls a tool, then tries to stop, and is blocked again.
- The counter resets every time, so it never reaches 8. The loop does not end.
- The plan also blocks "even while it has a hold". The holds include `queue_held`, which covers the usage pause. So the lab would keep agents working exactly when it is trying to save usage, and during a wind-down. (The live wind-down bug shows that stops are already fragile.)

**Change to the plan.**
- The freshness condition never overrides `queue_held`, a paused agent, an agent in `Sessions.winding_down`, or a session that is not running.
- Freshness blocks get their own counter that tool calls do not reset (for example at most 3, then allow and raise `agent.stop_gate_exhausted`).
- Alternatively, adopt Q-UI-10 (a), gates only, for Phase 1 and drop Stop-gate part (b).

### 1.3 SHOULD FIX BEFORE CODING: `summary_due` cannot live in `FlowTools`, and the gate is in the wrong place

**Evidence (verified).**
- `flow_tools.py` imports `LabView`. `LabView.__init__` holds only `sub`, `trials` and `sessions`.
- `Submission` imports neither `FlowTools` nor `LabView`, and `TrialTools` imports `Submission`.
- So `Submission.submit_trial`, `TrialTools.nominate_candidate`, `LabView.stop` and `LabView.lab_state` cannot call `FlowTools.summary_due` without a circular import.
- Task rule 9 needs `FlowTools.finished_students`, which `LabView` cannot reach either.

**Change to the plan.**
- Put `summary_due` in `Submission`. It already has `notebook`, `runs`, `last` and `events`.
- Put `flow_status` and `task` in `LabView`.
- Move `finished_students` down to `LabView` or `Submission`, keeping one copy.
- Make the freshness refusal part of `Submission.check_call` (gates 1 and 2). That check runs before `prepare_submit`'s bundle step and the import, which pushes the commit to `mirror.git` (spec gate 3.5). Today the plan places it at gate 6, after gate 3 (`submission.py` line 1004). There, every refused call would bundle, import and publish the commit before being refused.

### 1.4 SHOULD FIX BEFORE CODING: "settled batch" is defined so that one batch demands two to four checkpoints, some before any score exists

**Evidence (verified).**
- `IN_FLIGHT` excludes `finished` (ended, waiting for the scorer).
- In Phase 1, `Submission.score` moves each visible run `scored` → `reviewed` → `counted` (`submission.py` near line 2245).
- The plan takes a batch's time as "the latest `trial.state` event". So:
  - the batch "settles" at `finished`, before any score exists;
  - it becomes due again after each later move.
- Batches that never ran (`rejected`, or cancelled while still `pending`) also demand prose.
- The times compared are second-resolution strings, so a batch can settle in the same second as a checkpoint and the order is ambiguous.

**Change to the plan.**
- **Settled:** every `agent` trial of the approach in the batch is in {`counted`, `invalid`, `failed`, `cancelled`, `rejected`}, no lab-fault retry is pending, and at least one trial started.
- **Its moment:** the journal sequence number of the event that settled it. Compare that with the sequence number of a new `checkpoint.posted` event.
- Keep it in memory, next to `Submission.last`, rather than rescanning `events.jsonl` on every `submit_trial` and Stop hook.

### 1.5 SHOULD FIX BEFORE CODING: the W&B sync design exposes the key, and a simpler design avoids parsing trial-written files with the key present

**Evidence and reasoning.**
1. **The key can be uploaded by the sync itself (reasoning).** The key is in the sync container's environment. The plan's own table says `wandb sync` follows links and paths written in the run. A crafted run that names `/proc/self/environ`, or the env file, as a file to upload would put the key into the owner's project. Anyone the project is shared with could then read it. The mitigation table does not cover this. Whether `wandb sync` uploads absolute paths named in its records is unverified.
2. **The destination may not be fully pinned.**
   - W&B's CLI reference says only that `--project` and `--entity` "override the project/entity for all synced runs", and that `--id` means "Upload to an existing run ID" (source: W&B CLI reference, https://docs.coreweave.com/ref/cli/wandb-sync/, reached by redirect from docs.wandb.ai; read 2026-12-15).
   - Nothing there says that artifacts logged under a fully named `entity/project/name`, or a server address recorded in the run's settings, are overridden. This is unverified and must be in the site test as planted records.
3. **Machine details go to W&B (reasoning; contents not verified for the pinned W&B version).** W&B's run metadata normally includes the host name, the user, paths, the git remote and the GPU model. A shared project would then show compute-node names.
4. **Agents learn the owner's W&B account (verified).** `get_trial` returns `result.model_dump()` whole (`trial_tools.py`, `get_trial`). So the plan's `RunResult.wandb_run` would give every agent the owner's W&B entity and project. Agents have full internet access (verified: `docs/sites/perlmutter.qmd` lines 61 and 67).
5. **Upload times can carry hidden timing (reasoning).** The plan syncs after a terminal state such as `scored`. Visible scoring can wait behind a hidden run being scored (verified: `issues/hidden_run_timing_paths.md`, item 5). So W&B update times can carry hidden-scoring timing into a third-party, shareable site.
6. **The plan misquotes the owner.** The owner's condition is "key never in an agent or trial container". The plan (line 569, and Q-UI-4 (b) in `open.md`) presents it as "never enters a container".

**A simpler, safer design (reasoning).**
- The lab itself uploads only numbers it already reads safely:
  - each metric's curve, from `out/train_log.jsonl` through the same R-READ `series` read the console needs;
  - the lab-measured scores per case, the charges and the settings, from records the lab already trusts.
- The upload uses the W&B Python library in a lab process on the login node, with `--id` set from the trial id.
- No trial-written W&B file is ever parsed with the key present, and the key never enters any container.
- **Cost:** about one function plus settings, reusing `series`. Track C shrinks: no sync image, no `stage` operation, no container.
- **What the owner loses:** W&B's system metrics, media, tables and artifacts written by the trial's own `wandb.log` calls, and the trial's own config dump.

**Change to the plan.**
- Make the lab-side upload the recommendation in Q-UI-4. It changes the owner's "offline logging in the trial", so ask him.
- Keep `wandb_run` out of `result.json`: compute the address from settings plus trial id, and record sync status in a lab-only event.
- Sync at fixed times (for example hourly), not at each scored trial.

### 1.6 SHOULD FIX BEFORE CODING: the digit rule makes checkpoints hard to write, and the plan describes the rule wrongly

**Evidence (verified).**
- `typed_digits` refuses any digit outside a placeholder that resolves or an existing id.
- Placeholders exist only for score measures (`{{T-…:metric}}`) and `{{C-…:full}}`.
- So a checkpoint cannot say "rel_l2" outside a placeholder, "lr 1e-3", "fp16", "2D", "ResNet-50" or "3 seeds".
- `submit_report` digit-checks only table cells (`leaves(a.tables)`), not `claim` or `summary`.
- So the plan's "Typed digits are refused, as everywhere else" is false. The finished summary (the report) may carry typed numbers while the ongoing one may not.

**Why it matters (reasoning).** Combined with a hard gate on `submit_trial` and finding 1.2, an agent that cannot phrase its prose stops being productive.

**Change to the plan.** Pick one rule for all student prose and ask the owner. Two options:
- (a) Digits are allowed in checkpoint prose, as in approach notes and report claims, and the page labels the text "typed by the student".
- (b) Add placeholders for settings (`{{T-…:override.<key>}}`), filled from `RunRecord.overrides`.

### 1.7 SHOULD FIX BEFORE CODING: the direction, ideas and thread summaries are write-only, and several requested items are silently dropped

**Write-only records (verified).** No agent reads `Direction` or `IdeaNote`: the plan adds no read path, and `lab_state` is extended only for student approach entries. So the owner's direction and ideas would reach nobody in the lab. The owner asked for "the list of ideas that will be considered in the future". Nothing in the plan makes the lab consider them.

**the_lab.api items dropped.** Section 1.1's table lists these, but Section 3 builds none of them:
- Overview key figures: experiments done and running, the number since the last best, active ideas;
- the metrics-over-time chart across experiments;
- the Queue view.

Request 1 says "make sure this website contains this information". These are dropped without a note or a question.

**Thread summaries.** `close_request` closes most requests itself (verified), and replies by the postdoc leave a request `answered`, not `closed` (`reply_request`). So `closing_summary` will rarely exist.

**Change to the plan.**
- Add the open idea notes and the current direction to the postdoc's `lab_state`. This is small and uses the existing record reads.
- Build the three dashboard items, or list them as dropped and ask.
- Also require the summary when the postdoc answers a `blocked` or `more_budget` request.

### 1.8 SHOULD FIX BEFORE CODING: the parallel tracks contradict each other at three points

**Evidence (verified from the plan).**
1. `task` is computed by Track B in `lab_state` (plan lines 188 and 587), yet Track A tests its priority order (plan line 614).
2. Track A's `POST /idea` and `POST /direction` would write `IdeaNote` and `Direction` records beside Track B's `post_idea_note`. That is two writers of one record.
3. `lab_state(agent, arguments)` needs a proxy `Agent`. The console has none, so Track A would build fake agents.

**The "serve passes LabView" join step is unneeded (verified).** `Console` already holds `self.flow` (`console.py` line 258), and `FlowTools` holds `self.view` (the `LabView`).

**Files touched by two tracks.**
- `records.py`: Tracks B and C.
- `submission.py`: Tracks B and C.
- `rread.py` (the `OPS` dict versus `read_files`): Tracks A and C.
- `lab_view.py`: Tracks A and B.

Section 3 below gives a contract.

## 2. Remaining findings

### Hidden-material leaks

1. **The stand-in's timeline filter fails open (should fix; verified).** `event_class` returns `None` for events not in `EVENTS`, such as `postdoc.turn`, `trial.submit_intent` and `trial.experiment`. The plan's stand-in filter ("not hidden and not an owner class") lets `None` through. Use an allowlist of event names for the stand-in instead.
2. **The stand-in timeline and the trial pages show exact times of `waiting_for` changes (should fix; reasoning).** A reservation hold clearing marks the end of hidden jobs (`hidden_run_timing_paths.md` item 1). Agents see only the current state. The stand-in would see the history with timestamps.
   - For the stand-in, show state changes only, without `waiting_for` history.
   - State in the plan that test labs must set `evaluation.verdict_release_minutes`.
3. **Options (b) and (c) of Q-UI-3 are the same option (should fix; verified).** Each hidden run is exactly one (case, seed) (`nominate_candidate` builds `seeds` and `overrides` case-major). So "per-run values" in (b) are already per-case values, which (c) was meant to exclude.
   - Seeing unreleased verdicts can also leak timing through the owner's own actions (marks, messages, approvals), which the release grid exists to prevent (reasoning).
   - Recommend: show hidden numbers only after release, on a separate `/hidden` page with no forms.
   - Have `/message` refuse text that contains any number shown on that page. This is cheap because the console knows those numbers.
4. **The dashboard's "pool exhausted" inherits a known leak (can fix during coding; verified).** It comes from `problem_view`'s `next_trial_blocked_by`, which includes `budget_site`. That check uses measured hidden charges (`check_budgets`, the `self.spent(site=...)` line; open question Q-BUDGET-3). The stand-in inherits the leak. Label it as accepted, or show only `budget_problem` and `budget_student`.
5. **The P pseudo-experiment collects hidden runs (blocker; same fix as 1.1).** `/experiments/P-…` must filter by `VISIBLE_KINDS`, because `locked_test` and `planted` runs have a problem and a null approach.
6. **The stand-in reads pages as text (can fix during coding; reasoning).** It reads them with `curl` (verified: `roles/standin.md`). Inline SVG with up to 400 points per line would add tens of kilobytes of noise to an agent's context.
   - Omit the SVG for the stand-in and show the legend table only.
   - Update `roles/standin.md`, which names "Needs you" as a page.
7. **Agent text can pose as the lab (should fix; reasoning).** Checkpoints, ideas and thread summaries are new agent text shown to the stand-in, which is an agent. Refuse new fields that begin with `[lab]`, `[professor]` or `[stand-in]`, and show each block of agent text under "written by <agent>". I could not find "item 19" in `docs/notes/issues/phase1_round1_leftovers.md` at this commit; it has 18 items. It was added on another branch (`docs/research-flow-and-roles`, items 19 to 21) and is not yet on this one. The prefix check in `Proxy.text_rules` covers size and mentions only (verified).
8. **Digits in ideas (can fix during coding; reasoning).** Q-UI-6 recommends allowing them. That lets a student put typed results in front of the professor, bypassing the lab-filled rule. Prefer the same rule as checkpoints (finding 1.6).

### The W&B sync

9. **Several W&B facts are unchecked (should fix; source and reasoning).** Whether a W&B service-account key can be limited to one project is unverified (the plan says so). Whether `--id` creates a missing run is unverified. Whether sync honours a server address recorded in the run is unverified. All belong in the site test, with planted malicious records: absolute paths, `/proc/self/environ`, another entity in an artifact name, and a recorded server address.
10. **Offline mode cannot be forced from outside the trial's code (reasoning).** The trial's code can pass `mode="online"` itself. What actually keeps trials offline is the trial container's `--network=none`, which `check_wall_flags` enforces (verified). The plan should say that the network wall, not the environment variable, is the control.
11. **Trial-reported curves on W&B can be bogus (can fix during coding; reasoning).** Under the plan's design they come from the trial. The lab-side design (finding 1.5) uploads lab-measured scores beside the trial's curves, which reduces this.

### The freshness rule and the Stop gate

12. **Approaches nobody can update stay due forever (blocker as part of 1.2).** An abandoned approach, or the approach of a student replaced mid-way, can have a batch settle afterwards.
    - `post_checkpoint` would refuse: either the status is wrong, or `mine` returns `not_found` for the successor. Verified: `Control.replace` gives the successor none of the predecessor's work.
    - Then `summary_due` stays set forever, and the pages say "out of date" forever.
    - Fix: `summary_due` is `None` unless the approach is `agreed` or `student_choice_stands`, has not ended (`approach_ended`), and its student is not `replaced`.
13. **`post_checkpoint` must accept `student_choice_stands` (can fix during coding).** The plan says only "agreed". `nominate_candidate` and `submit_report` accept both (verified).
14. **Each checkpoint is a git commit under the lab lock (should fix).** `write_record` commits (verified), and git may take up to 600 s (`long_waits_under_the_lab_lock.md`). Stop-gate rule (b) doubles the commits per cycle.
    - An agent told to wind down will try `post_checkpoint` before `wound_down`, adding lab-lock work to the path the live wind-down bug is about.
    - Allow the stop during a wind-down (finding 1.2), and say this in the student's role text.
15. **The departure from the spec must be recorded (can fix during coding).** The plan departs from spec gate 6 (C-19, a checkpoint due at a share of the allocation), D-046 ("a checkpoint goes to the board every quarter of the budget") and D-047 (screening due). It says so, but the decision entry must keep D-047's screening rule untouched.

### Work under the lab lock and denial of service

16. **The curve data overflows the child's output cap (should fix; verified cap, my arithmetic).** 32 trials × 4 measures × 400 points is 51,200 points. Full-precision JSON pairs are about 25 bytes each, so the output is about 1.3 MB. That is more than `rread.OUTPUT_CAP` (1 MiB), so the child would be killed and the largest pages would show no curves.
    - Round values to 6 significant figures in the child, use 100 buckets, or run one child per configuration.
17. **Large files give nothing (should fix; verified).** `open_regular` and `read_file` refuse a file larger than the cap, and refuse one that changes while it is read. So a `train_log.jsonl` over 8 MiB, or a large `stdout.log`, gives nothing.
    - The `tail` mode needs its own `fstat` and positioned read from the end, under the same no-follow rules.
    - The `series` mode needs a stated rule for files over 8 MiB (for example: the last 8 MiB, dropping the first partial line, labelled "last part only").
18. **Hostile `train_log.jsonl` content (should fix; reasoning).**
    - Python's `json` accepts `NaN` and `Infinity`.
    - `true` is an `int` subclass.
    - Integer strings over 4,300 digits raise `ValueError`.
    - Huge integers overflow `float`.
    - Deep nesting raises `RecursionError`.
    - Steps can be negative, repeated, out of order or missing.
    - A trial can log millions of distinct key names.

    The plan should specify:
    - only top-level object lines are read;
    - keys are at most 64 characters from `[A-Za-z0-9_./-]`, and only the first 16 distinct keys are tracked;
    - values are finite `int` or `float`, not `bool`;
    - `step` is a non-negative integer, sorted, with the last value kept for a repeated step;
    - everything else is counted and reported.
19. **The 30 s read deadline may be too short (reasoning).** Parsing up to 32 × 8 MiB of JSON lines in Python in 30 s is borderline on a busy file system. Give each page a time budget and render partial results.
20. **The collect step repeats work under the lock (can fix during coding; verified call pattern).** It calls `lab_state` once per student. Each call does several `list_records` (whole-folder notebook reads) plus `problem_view`, `spent` and `ranked`, all under the lab lock, on every dashboard load. Compute the records once per page and pass them in.
21. **Reading a thread changes its state (should fix; verified in the pinned `routes/messages.py`, `get_thread`).** `GET /api/v1/threads/{id}` acknowledges delivery to the caller unless `peek=1` is given, and returns at most 200 messages.
    - Use `peek=1` and page with `before_id`.
    - Whether the console's identity can read every thread and use `search?from_agent=` is unverified (the plan says so).
22. **Two page builders (can fix during coding; code shape).** `Console.view` beside `Console.render` gives two builders. Fold the old pages into the same collect, read, compose path, or keep one `render` with a collect step.

### Inline SVG and the CSP

23. **The CSP claim is correct (verified).** The constant `CONSOLE_CSP` is in `show.py`, not `console.py`. Its value is `default-src 'none'; style-src 'self'; form-action 'self'; frame-ancestors 'none'`. Inline SVG elements are document markup, so no fetch is involved (reasoning on the CSP Level 3 specification, https://www.w3.org/TR/CSP3/).
    - The stylesheet is the Python constant `CSS` in `console.py`, so the `s0` to `s7` classes go there.
    - Rule: no agent string in any attribute. Class names come from the seed index, numbers are formatted by the lab, and measure names appear only as `<text>` content through `t()`.
    - Real-browser rendering is untested (leftovers item 10).

### Units and statistics

24. **The log row does not match the acceptance rule (should fix; verified).** `acceptance.py` computes each seed's value as the mean over cases of log S (`new_log.mean(axis=0)`), and Welch's test compares these. The plan's row takes the log of the per-trial mean over cases. That is a different number (Jensen's inequality).
    - Use the mean over cases of the log of each case's score, per trial, then the mean and the n − 1 SD across seeds. That is exactly the per-seed variable of the acceptance test.
    - Skip the row if any value is 0 or below. `acceptance.py` refuses those values.
25. **A repeated seed is counted twice (should fix; verified from the plan).** The plan's own reason ("two identical seeds make the spread look smaller") argues for counting it once. Count the latest scored trial of each seed, and list the others as "repeat, not counted".
26. **The configuration key is too narrow (should fix; verified `RunRecord` fields).**
    - It must also hold `evaluator`, `config_commits` and `data_sha256`. Otherwise "only the seed differs" is false.
    - Scores must not mix evaluator versions. `TrialTools.score` picks each trial's newest version, so trials re-scored at different times mix versions. Group by score version, or show it as a column and leave mismatched rows out of the mean.
    - Sorting overrides changes their meaning if a key repeats. Normalise by key, or confirm that gate 2 refuses repeated keys. I did not check this.
27. **Show "n of m".** Failed, invalid and in-flight trials are listed without a value. Python's `statistics.stdev` is the sample SD with n − 1 (source: Python documentation, https://docs.python.org/3/library/statistics.html#statistics.stdev). The NIST link is unopened, as the plan says.
28. **No existing wall changes.** Visible per-seed scores are already shown to agents unrounded (verified: `working_mean` docstring, `get_trial`), and the plan adds no mean or SD to `lab_state`.
29. **"Fill at display" changes with re-scoring (can fix during coding).** The spec says the report page shows the evaluator version of the values it fills (spec line 768). `FlowTools.fill` must return or show that version.

### Bringing Phase 2 and 3 tools forward

30. **The plan keeps the spec's checks for the brought-forward tools (verified, spec Section 5.2).**
    - Dropping `similar_idea_notes` and `confirm_new` removes an anti-duplication check, not an anti-cheating one.
    - `post_checkpoint`'s spec check, "trial ids belong to the approach", is kept.
    - The owner writing a `Direction` with `originator: professor` is allowed: `Originator` accepts `professor` and `stand_in` (verified, `records.py`).
    - The spec's Phase 3 rule that the direction's `goal` is a locked field changed through `direction_change` is not built. The form must say "changes take effect at once and are not approved".
31. **No agent reads checkpoints, ideas or thread summaries in this plan (verified).** So none is an agent-to-agent channel. The only agent reader is the stand-in (items 7 and 8).

### Code shape

32. **One function for idea writing; the console reaches `LabView` through `self.flow.view`.** The plan's join step is unneeded (findings 1.8 and 1.3).
33. **The plan's lab-side W&B option was rejected on a wrong premise (reasoning).** Q-UI-4 (c) says it "depends on W&B's undocumented file format". The lab-side upload described in finding 1.5 reads `train_log.jsonl`, the spec's own format, and needs no W&B file format at all.
34. **Optional additions widen the tracks.** Track A's optional "lab reading on the Agents page", and Section 6, add scope beyond the owner's requests. Keep them out of these tracks.

### Owner-request coverage, clause by clause

35. Request 1:
    - "contains this information" from the_lab.api: partly. The Overview figures, the metrics chart over time and the Queue view are dropped (finding 1.7).
    - "items in 2 work": trials, settings, per-seed scores, curves and logs are covered.
    - "link to W&B": covered.
    - Per-seed table with mean and SD: covered.
    - The ongoing summary, running and finished: covered. The finished summary's "results and findings" rely on the report, whose claim and summary may carry typed numbers (finding 1.6).
36. Request 2:
    - Problem, one-sentence approach, click-through and status: covered.
    - "Specific task it is working on": the plan substitutes a lab-derived state ("running n trials of configuration T-…"). The owner's words are, verbatim: "specific task it is working on". This may mean the research task (the checkpoint's `next_step`). Ask him.
    - "In refinement": the refinement rounds behind it are Phase 2. Today the status can only come from a `refine` verdict, and the plan says so.
    - W&B: see finding 1.5. "Upload by the lab from the login node" fits the lab-side design better than a container.
37. Request 3: the direction (finding 1.7, and Q-UI-5), the problems with their question (covered), and the future ideas (write-only; finding 1.7).
38. Request 4: "a section that has all the past meetings ... click on a row (meeting) and see the summary". Only request and question threads exist, and summaries will be rare (finding 1.7). The owner should hear plainly that real meetings do not exist before Phase 3 unless Q-UI-7 (b).

## 3. Interface contract to fix before the tracks start

Commit these signatures and fields first, on the shared branch, with stubs that raise `NotImplementedError`.

1. **`Submission` (owner: Track B).**
   - `Submission.approach_trials(approach: str, kinds: frozenset[str]) -> list[str]`: the one source for "trials of an approach". Freshness passes `{"agent"}`. Pages pass `VISIBLE_KINDS`, or all kinds only for the owner.
   - `Submission.summary_due(approach: str) -> dict | None` returning `{"batch": "B-…", "seq": int}`.
2. **`LabView` (owner: Track B).**
   - `LabView.student_view(student: str) -> dict`: the student part of today's `lab_state`, which `lab_state` then calls.
   - Each approach entry gains `flow_status: str`, `task: str`, `summary_due: dict | None` and `one_line: str`. The console calls this; no fake `Agent` is needed.
   - `finished_students` moves here.
3. **`LabView.problem_view(problem, student: str | None)` (owner: Track A).** It is the only change Track A makes in `lab_view.py`, and Track B does not touch it.
4. **`FlowTools` (owner: Track B).**
   - `FlowTools.fill(text: str) -> str`, which also shows the evaluator version of the values it fills.
   - `FlowTools.post_idea_note(originator: str, idea, prompted_by, belongs_to) -> str`. The tool wrapper and the console form both call it.
   - `FlowTools.write_direction(originator: str, title, goal) -> str`, called by the console form.
5. **Records (owner: Track B, one commit).**
   - `Checkpoint.why: str` (A).
   - `Request.closing_summary: str | None` (P).
   - A `checkpoint.posted` event, added to `pings.EVENTS` as journal-only.
   - Track C adds no field to `RunResult` (finding 1.5). If the owner keeps the plan's design, the field lives in a lab-only file instead.
6. **`rread` (owner: Track A).**
   - `read_files` gains `request["as"]` with modes `json`, `tail` and `series`.
   - The output schemas:
     - `tail`: `{"text": str, "truncated": bool}`.
     - `series`: `{measure: {"points": [[step, value], …], "dropped": int}}`, with values rounded to 6 significant figures.
   - Track C adds only a new `OPS` entry, in a separate commit, or none under the lab-side design.
7. **Who edits which function.**
   - `Submission.check_call` and `step`: Track B edits `check_call`; Track C edits `step` and `Settings`. Agree the merge order.
   - `console.py`: Track A only.
   - `roles/*.md`: Track B, plus Track A for `roles/standin.md`.
   - The spec: the serial step only.
8. **Test fixture (owner: Track A, shared).** A planted-lab fixture that includes hidden runs carrying approach ids (finding 1.1). Both Track A and Track B use it.

## 4. Claims I checked

**Found correct (verified).**
- the_lab.api, in the pinned clone:
  - `frame-ancestors 'self'` in `browser_security.py`;
  - `sandbox="allow-same-origin allow-downloads"` in `detail-panel.tsx`;
  - `PRIMARY` in `nav-rail.tsx`;
  - no `dashboard/dist` folder;
  - the routes `GET /api/v1/threads/{id}` and `GET /api/v1/messages/search` (with `from_agent`).
- Console and records:
  - The `CONSOLE_CSP` value.
  - Every console page renders under `run_locked`.
  - `Console.t` replaces `_HIDDEN_ID`.
  - `STANDIN_HIDDEN_PROPOSALS`, and the existing stand-in test.
  - `Checkpoint`, `IdeaNote`, `Direction` and `Meeting` exist, and no tool writes them.
  - `gate_checkpoint` exists in `lab_tools.py`.
- Trials and scores:
  - `get_trial` reads the last line of `train_log.jsonl` and the tail of `stderr.log` under R-READ.
  - `problem_view`'s `pool_left` uses `agent_view=True`.
  - `spent(**where)` accepts `approach`.
  - `typed_digits` behaves as the plan describes.
- Flow:
  - `STOP_LIMIT` is 8.
  - The postdoc closes requests with `reply_request(close=True)`.
  - `lab_threads` and `close_request` exist.
- The `wandb sync` options `--id`, `--project` and `--entity` exist as described (source cited in finding 1.5).

**Found wrong.**
- Line 499, that hidden runs are never an approach's (finding 1.1).
- "Typed digits are refused, as everywhere else" (finding 1.6).
- The log scale "on which the acceptance rule compares arms" (item 24).
- The output-size estimate of 0.5 MB (item 16).
- Q-UI-4's quotation of the owner (finding 1.5).
- `summary_due` living in `FlowTools` (finding 1.3).

**Could not check.**
- That `write_problem_statement` refuses a direction.
- That the console's identity on the_lab.api sees every thread.
- What W&B's sync does with absolute paths, a recorded server address, or artifact names.
- Whether `--id` creates a run.
- How W&B service-account keys can be scoped.
- W&B's metadata contents.
- Real-browser SVG rendering.
- Whether gate 2 refuses repeated override keys.
- `Submission.launch`'s description fields.

## 5. Questions only the owner can answer, which the plan does not ask

1. **W&B design.** "Offline logging in the trial", with a sync that parses trial-written W&B files while holding your key? Or the lab uploads, from the login node, curves it reads from `train_log.jsonl` plus the lab-measured scores, with the key never in any container? The second loses W&B media, system metrics and the trial's own config.
2. **Agents and the W&B project.** May agents know your W&B entity and project names? Will the project ever be shared or public? If so, compute-node names and upload times must be scrubbed.
3. **"Specific task".** You wrote "specific task it is working on". Did you mean the student's own description of its current step (from its checkpoint), or the lab's view of what it is waiting on?
4. **Direction and ideas.** Should the direction you set, and the ideas you or the students post, be shown to the postdoc (and students), so the lab acts on them? Or are they a record for you only?
5. **Digits in prose.** May students type numbers (settings such as learning rates, names such as "ResNet-50") in summaries and ideas, shown labelled as student-typed? Or must every number be lab-filled, even where no placeholder exists for it?
6. **Timing of hidden detail.** Should your console show hidden-evaluation detail only after a verdict is released, so your own actions cannot reveal its timing to the lab?
7. **Stopping.** May the Stop gate ever keep an agent running during a usage pause or a wind-down to get a summary written? (Recommended: no.)
8. **Missing dashboard items.** Do you want the_lab.api's Overview figures, the metrics-over-time chart and the Queue view on the dashboard? The plan inventories them but does not build them.
