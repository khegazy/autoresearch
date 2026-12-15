---
kind: research
area: plan
status: done
opened: 2026-12-14
---

# Where the 72 items of the plan's consistency pass stand (14 Dec 2026)

The consistency pass of 13 Dec (`2026-12-13_plan_consistency_pass.md`) listed 72 places where
Build Plan v0.1 contradicts itself, leaves a rule open, looks wrong, conflicts with the site or
lacks an input. Three research agents (Opus, high effort) checked every item against what was
specified and built since: the stack top (`build/questions-stat-plan`), the newer branches
`build/09b2-submission` and `build/14-lab-tools`, the plan and its companion files, and public
NERSC, Claude Code and GitHub documentation. Their three reports follow in full; this summary
was written by the lead coding agent, which also checked the findings that touch built code.

## Counts

| Status | Items | Count |
| --- | --- | --- |
| Settled by what was built or specified since | C-01, C-02, C-04 to C-10, C-13, C-15 to C-17, C-19 to C-22, C-24 to C-29, C-31, C-33, C-35, C-37, C-38, C-43, C-44, C-47, C-48, C-51, C-52, C-54, C-56, C-57, C-59, C-63 to C-67, C-70 to C-72 | 46 |
| Can be settled now, without the owner | C-11, C-18, C-30, C-36, C-46, C-49, C-50, C-61, C-62 | 9 |
| Moot | C-42, C-60, C-68, C-69 | 4 |
| Needs the owner | C-03, C-12, C-14, C-23, C-32, C-34, C-39, C-40, C-41, C-45, C-53, C-55, C-58 | 13 |

Many settled items leave a small remainder; each report says what it is.

## What needs the owner

Q-PLAN-4 in `questions/open.md` now lists these 13 with their context. Three are already
asked elsewhere (C-03 is Q-PLAN-2, C-40 is Q-PLAN-5 item 4, C-41 is Q-SEC-1 and Q-PLAN-5), two
are inputs or a test rather than choices (C-39 the Frontier report, C-55 an SSH test from the
laptop), and eight are new choices: C-12, C-14, C-23, C-32, C-34, C-45, C-53, C-58.

## The nine that can be settled now, and where each went

| Item | Fix | Where |
| --- | --- | --- |
| C-30 | Claude Code's sandbox is not a real network limit for agents | Applied: `docs/sites/perlmutter.qmd` Section 3 |
| C-36 | Record that the lab runs against NERSC's written advice, by the owner's decision | Applied: log D-037 |
| C-62 | Define "the compaction test" in the supervised agent session | Applied: `plans/build_order.md` |
| C-11 | Round the full-evaluation score on the log scale | Issue `leaderboard_rounds_the_raw_score.md`; spec revision 6 and package 14's review |
| C-18 | Add proof S20 for the key-finding push | Spec revision 6 (text in part 1, C-18) |
| C-46, C-49, C-50, C-61 | One-line corrections of the plan's own text | The plan is the owner's file in `resources/`; listed here, not edited |

Spec revision 6 also takes: C-29's wording (the usage pause holds the queue), C-45's round cap
for key-finding threads, the small gaps of C-67 and C-71, and C-04's stand-in wording after
D-035 (texts in the reports below).

## Defects in built code found on the way

These were checked by the lead agent before filing:

- **C-23:** the lab's own usage reading may never work with the planned `claude setup-token`
  token, which Claude Code's documentation says lacks the scope the usage report needs. Then
  every usage pause would wait for the owner's `resume`. The code's meter names are also
  unconfirmed. Issue `usage_reading_needs_profile_scope.md`; choice in Q-PLAN-4.
- **C-58:** as built, a candidate's full evaluation is 6 jobs (10 seeds per arm, 4 per job),
  but rule 6 reserves 2 and the build allows 4 in all, so a reservation could never fill.
  Issue `candidate_needs_more_jobs_than_the_cap.md`; choice in Q-PLAN-4.
- **C-11:** the leaderboard rounding above.

## Confidence

The lead agent checked: the C-23 documentation claim (supported, through a summary of the
page rather than its verbatim text; the meter names could not be confirmed); the code behind
C-23 (`control.py`, which matches "five", "seven" and "week" in a meter's name); and that no
report copies an allocation, node name or internal address. The C-58 job count is read from
the code, not run. The rest rests on the three reports, whose own confidence sections follow.

## Consistency pass status, items C-01 to C-23

Status of the five blockers (C-01 to C-05) and the significant items C-06 to C-23 of
`docs/notes/research/2026-12-13_plan_consistency_pass.md`, checked on 13 Dec 2026 (evening)
against the stacked worktree `questions-stat-plan` (top commit `debc24d`), the two newer
branches `09b2-submission` (top `9f5b17c`) and `14-lab-tools` (top `6dc469a`), the plan and
its companion files in `resources/`, and public Claude Code documentation.

Conventions used below.

- "Spec" is `docs/notes/plans/interface_spec.md` (revision 5) in the `questions-stat-plan`
  worktree; line numbers refer to that file.
- "Plan L*n*" is line *n* of `resources/build_plan.md`.
- "D-0nn" is an entry of `docs/notes/decisions/log.md`.
- Code paths without a worktree name are in `questions-stat-plan`; code that exists only on a
  newer branch is named with its branch.
- Allocation names and login-node names are never written here; `<gpu-allocation>` stands in.

### Summary table

| Id | Short title | Status | One-line reason |
| --- | --- | --- | --- |
| C-01 | Private repository path outside the allowed folders | 1. Settled | Owner's answer to Q-ENV-1 (D-013) and spec Section 1.2 fix one layout under the allowed folders; only the stand-in rows' wording and home-quota pressure (Q-ENV-7) remain |
| C-02 | Job-count and account limits not encoded | 1. Settled | Site file holds account, constraint and QOS limits; owner set 2 jobs per student and only student-launched jobs count (D-011, D-014); a 4-job total cap holds during the build (D-020); all built |
| C-03 | Refinement spending cap: reset rule and scope | 4. Needs the owner | Still open as Q-PLAN-2; the specification builds option (a) provisionally and the gate is not coded |
| C-04 | Stand-in professor cannot reach console, terminal, pings | 1. Settled | Owner answered Q-PLAN-3 with option (a), kept as a debug mode (D-035); spec Section 7 specifies the routes; spec wording still says "removed at graduation" |
| C-05 | Acceptance rule guide missing | 1. Settled | The guide was supplied (Q-PLAN-1, D-011) and covers the boundary test and the rule's checklist |
| C-06 | Clones vs. worktrees; launcher "unmodified" | 1. Settled | D-008: the lab does not use the_lab.api's launcher; it starts each agent in its own container and clone (D-026, D-029) |
| C-07 | "Postdoc moves into your VS Code", proof S3 | 1. Settled | Spec replaces S3 by S10 (terminal attach), which matches the owner's own 13 Dec decision on how he talks to the postdoc |
| C-08 | Re-tuning the baseline: automatic or evaluation change | 1. Settled | Spec Section 11 row C-08: a re-tuned baseline enters as a candidate; built code takes the baseline commit as current best until a candidate is accepted |
| C-09 | Full-evaluation limits and replacement of hidden cases | 1. Settled | Settings, case-set version on every score, and an owner event at exhaustion are specified; the use counter is not yet coded |
| C-10 | Bootstrap resampling scheme, Welch switch, score sign | 1. Settled | Resampling scheme fixed (D-006), positivity and direction enforced in code and config; which test to use is Q-STAT-1, tracked there |
| C-11 | Leaderboard order and "rounded" score leak | 2. Can be settled now | Order now uses only rounded and visible values, but spec and built code round the raw score to a step given in log units, which is the unit error C-11 named |
| C-12 | Approvals in VS Code or console; how "yours" is authenticated | 4. Needs the owner | Approvals are console-only (settled); whether items the postdoc writes while he is attached count as his by default is a choice the spec lists for him (Decisions item 17) |
| C-13 | Key finding's evidence fills in per-case numbers | 1. Settled | Spec `finding` record: per-case values only for working-evaluation trials; full evaluations give only the rounded overall score |
| C-14 | Rule has almost no power at later candidates | 4. Needs the owner | A statistical design choice (how the false-acceptance budget is spread over candidates, seeds per candidate), not settled by Q-STAT-1 |
| C-15 | What "redefines" an idea; what a direction change "touches" | 1. Settled | Spec Section 10, items 1 and 2; `builds_on` is a required field of the approach record and is built |
| C-16 | Exceeding a problem's budget vs. postdoc extending the pool | 1. Settled | Spec reads "exceeds" as exceeding `budget.problem.ceiling`; built in `flow_tools.extend_pool` on `14-lab-tools` |
| C-17 | Key-finding allowance per student or per problem; at zero | 1. Settled | Spec counts per student per problem, matching how the plan reads the same 14 Dec sentence for requests; at zero the finding is posted as ordinary and queued for the postdoc |
| C-18 | Key-finding hook "joins the proofs", but no proof exists | 2. Can be settled now | Still no proof in any list; add one, with the plan's own pass condition |
| C-19 | Stop gate's list of legitimate idle states | 1. Settled | Spec Section 5.4 stop rule covers the missing states; built on `14-lab-tools`; "resume with a message" after 8 blocks is still to build |
| C-20 | Backup "never used as a source" vs. restore | 1. Settled | Spec Section 1.2 and D-032: backups are read only by `autoresearch restore`, which records what was lost; built |
| C-21 | Agent image and NERSC hook inside it unspecified | 1. Settled | Spec Section 1.4 answers every point; image built (D-026); behaviour checks wait for SP-agent, which needs Q-SEC-1 |
| C-22 | Unix sockets break the_lab.api callbacks and MCP bridge | 1. Settled | Callbacks removed by patch 0005 (D-021); the bridge reaches the proxy through an in-container TCP-to-socket forwarder (D-026) |
| C-23 | How usage is read; the SDK `/usage` route | 4. Needs the owner | Built as specified, but Claude Code's documentation says a `claude setup-token` token cannot return the `/usage` report, and the code expects window names the documentation does not use |

Counts: 17 settled, 2 can be settled now, 0 moot, 4 need the owner (C-03, C-12, C-14, C-23).

---

### C-01 · Private repository path outside the allowed folders

- **Status:** 1. Settled.
- **Evidence:**
  - D-013 records the owner's answer to Q-ENV-1: each lab instance's private repository is
    `projects/autoresearch/private/<lab instance>/`, on home, outside the public repository,
    mounted into no container.
  - Spec Section 1.2 (lines 119-184) gives one table with every location the pass asked
    for: private repository (line 129), secrets (130-131), lab state (132), backups (133),
    site file (134), notebook and library on home (135-136), podman image storage, lab
    clones, mirror, job folders, trial folders, agent clones and agent homes on scratch
    (137-147), and the sockets folder in node-local `/tmp` (149).
  - Spec Section 1.3 (line 196 onward) keeps every path under `private/` unmounted; runs get
    copies.
  - Long-lived the_lab.api state (`.the_lab/`) lives on scratch but is copied nightly to
    home by `autoresearch/backup.py` (D-032), which is the pass's second option.
- **What remains:**
  - The stand-in rows (spec line 148, also lines 223, 391, 1639, 2011) still say "test labs
    only" and "removed at graduation". D-035 says revision 6 replaces this with "kept as a
    debug mode under `lab.professor: stand_in`". This is a wording update already decided.
  - Home is 95% full (Q-ENV-7, open). That question decides where backups live, not this
    item.
- **Confidence:** High. I read the layout table and D-013 directly.

### C-02 · Job-count and account limits are not encoded

- **Status:** 1. Settled.
- **Evidence:**
  - Spec Section 2.2 (lines 348-372): the site file, shared by all instances at a site,
    holds `account` (the GPU allocation, written only in the private file), `constraint:
    gpu`, `qos.short` with Slurm's measured limits (`max_running` 2, `max_queued` 5) and
    `qos.shared`. So every batch job goes to GPU nodes under `<gpu-allocation>`.
  - Owner's answers: at most 2 jobs per student (Q-ENV-2, D-011); only jobs a student
    launches count against it (Q-ENV-3, D-014). Jobs the lab launches have no lab-side count
    and wait in the pending list when Slurm refuses them (D-014).
  - During the build, `jobs.total_max` = 4 caps every job of the instance (D-020; spec line
    429), so the owner's own jobs keep a slot under Slurm's per-user limits.
  - Built: `submission.py` in `09b2-submission` enforces `students.max_jobs`,
    `jobs.total_max` and the short QOS limits (around lines 1294-1333); D-033 reports a
    randomized test that never exceeded 4 jobs, or 2 for a student.
  - CPU-only work: the scorer runs in a container on the login node (D-028), not as a batch
    job, so nothing is charged to the CPU account. A scorer that needs a GPU is a Phase 2 open
    point (spec Section 12, "Heavy scoring").
- **What remains:** How two instances at one site share the Slurm command budget and the
  per-user job limits is marked **Open** in spec Section 2.2 (after line 372) and Section
  12 ("Slurm budget"). It matters only when a second instance runs at Perlmutter, which is
  not planned before the first real project.
- **Confidence:** High for what is built. I did not re-measure Slurm's QOS limits.

### C-03 · The refinement spending cap: reset rule and scope

- **Status:** 4. Needs the owner (open as Q-PLAN-2).
- **Evidence:** `docs/notes/questions/open.md`, Q-PLAN-2 (no answer). Spec Section 5.3,
  gate 8 (lines 1460-1463) builds option (a) on paper, marked provisional. The code has only
  an extension point: `submission.py:855` says gates 5, 6 and 8 are for phases 2 and 3, and
  `docs/design/submission.qmd` line 75 says the same. Research note
  `docs/notes/research/2026-12-14_refinement_definition.md` gives the background.
- **Context and options:**
  - *The problem.* The plan sets a cap: work the owner has not yet seen may spend at most 20%
    of a problem's budget before it waits for him (Plan L291, L907). But the plan defines
    "refinement" as everything that is not a direction change, including tuning, fixing and
    starting any new approach (Plan L277). Read literally, almost every trial counts.
  - *When it bites.* A problem has a 20 node-hour pool. Two students start approaches on
    Monday and the owner is travelling until Friday. After 4 node-hours of ordinary trials,
    every further trial waits until he opens the console and marks a digest read. The lab
    sits idle for days, which contradicts his rule that agents do not wait on obvious
    refinements (Plan L51).
  - *Also unsettled:* the reset (Plan L291 says "when you mark a digest read", L907 says "your
    next digest") and the unit (node-hours, trials or days).
  - *Options* (from Q-PLAN-2):
    - (a) Count only trials of approaches agreed or amended after the last digest he marked
      read, in node-hours, excluding the baseline; 20% of the pool (10% in away mode); reset
      only when he marks a digest read. Work he has seen never waits.
    - (b) Count only "evolved" approaches, those that build on an earlier screened approach
      (the narrower meaning in ScientistTwo, Nam et al. 2026, arXiv:2609.19644, Sec. 3.3, as
      cited in Q-PLAN-2). Fewer waits, but the link is written by the agent, so it is easy to
      avoid.
    - (c) Remove the cap. Only the direction-change test makes work wait. Least code, but a
      missed direction change can use the whole pool before he sees it.
    - (d) Count every trial, as written. The lab halts at 20% of each pool until he reads a
      digest.
  - *Recommendation (Q-PLAN-2's):* (a), and remove the unused round settings
    `refinement.candidates_per_round`, `max_rounds`, `stop_after_successes` (spec line 480),
    which nothing reads.
  - *Built meanwhile:* nothing in code; the specification describes (a).
- **Confidence:** High that it is open and that the gate is not coded.

### C-04 · The stand-in professor cannot reach the interfaces it must use

- **Status:** 1. Settled.
- **Evidence:** Owner's answer to Q-PLAN-3 in `answered.md`: "Do option a. This type of
  interface should be used under a debug flag so that future agents can use this autonomous
  setup when debugging the code." D-035 records it, with the flag `lab.professor: stand_in`.
  Spec Section 7, row "Stand-in" (line 1639), specifies its own console socket and password
  (its approval route, entries `by: stand_in`), a relay to the postdoc's terminal, and a file
  inbox for pings; Section 1.3 (line 223) gives its mounts. `pings.py` already routes the
  professor audience to the inbox in a stand-in lab (D-030).
- **What remains:**
  - Spec revision 6 must replace "provisional (Q-PLAN-3)", "test labs only" and "removed at
    graduation" (lines 148, 223, 391, 1639, 2011) with the debug-mode rule of D-035.
  - The stand-in's routes are built by WP13, not yet started (no stand-in code outside
    `pings.py` and `records.py` on any branch).
  - Its merge right for pull requests is part of Q-PLAN-5, item 2 (C-32, outside this range).
- **Confidence:** High.

### C-05 · The "Acceptance rule guide" tab is missing

- **Status:** 1. Settled.
- **Evidence:** `resources/acceptance_rule_guide.md` exists (140 lines). D-011 records it as
  supplied (Q-PLAN-1). It contains the review checklist, the boundary test with 400
  comparisons, the known-improvement, planted-fault, cost and sensitivity tests, and the list
  "What a complete rule states". These are the inputs the pass said were missing for the
  acceptance-rule tool, the investigator's check, the stand-in's brief and graduation item 3.
- **What remains:** Nothing for this item. The guide itself says the Section 6 rule "has not
  been run" and asks whether the bootstrap behaves with few seeds; that is Q-STAT-1. Whether
  400 comparisons are enough is item C-34 (outside this range).
- **Confidence:** High.

### C-06 · Agents work in clones, but the launcher creates worktrees and is "unmodified"

- **Status:** 1. Settled.
- **Evidence:** D-008 ("Not used: its agent launcher and agent worktrees ... the lab manager
  starts each agent in its own container and clone"). D-029: `autoresearch/sessions.py`
  starts, stops, resumes and replaces agents. Spec Section 1.2 (line 146): each agent's own
  clone under scratch. Spec Section 1.4 (line 256): the role file is delivered with
  `--append-system-prompt-file`, so it is a system prompt, not a tool result. The image
  carries a full Python for the MCP bridge (spec line 252; `containers/agent/Containerfile`).
- **What remains:** The plan's own sentences (Plan L642, L1197) still say "unmodified" and
  "no new code". The plan is the owner's untracked document; the specification and D-008
  supersede it, so no ruling is needed.
- **Confidence:** High.

### C-07 · "The postdoc moves into your VS Code", proof S3 and Phase 3's "hand-over"

- **Status:** 1. Settled.
- **Evidence:** The owner's design for talking to the postdoc is to attach his VS Code
  terminal to the postdoc's running session (Plan L136-141, "as you decided on 13 Dec 2026").
  Spec Section 5.4, row "Professor's session" (line 1483), and "Decisions to review first"
  item 21 (line 2140): his own Claude Code session gets no proxy route, and S3 is replaced by
  S10 (terminal attach). `autoresearch attach postdoc` is specified in spec Section 7 (line
  1640).
- **What remains:** The plan's lines L97, L121, L1245 (S3) and L1276 still use the old
  wording. The owner can still ask for a read-only professor route when he approves the
  specification (Q-SPEC-1, item 21), but nothing he decided needs it.
- **Confidence:** High that the specification and the owner's design agree. I judged this
  settled because S3 tests a route no decision of his asks for.

### C-08 · Re-tuning the baseline: automatic under one rule, an evaluation change under another

- **Status:** 1. Settled.
- **Evidence:** Spec Section 11, row C-08 (line 1995): "a re-tuned baseline enters as a
  candidate through `nominate_candidate`; the initial current best is the tuned baseline".
  So re-tuning changes no evaluator, data or acceptance setting; it produces a candidate,
  which the acceptance rule judges like any other. On `14-lab-tools`,
  `docs/design/lab_tools.qmd` lines 58-59: "The current best is the best accepted candidate,
  else the problem's `baseline_commit`", implemented in `trial_tools.nominate_candidate`.
- **What remains:** The baseline tuning rule itself is Phase 2 (Plan L1275) and is not yet
  specified beyond that row. When it is written, it should say that the tuned baseline's
  settings are committed, so that "the problem's `baseline_commit`" and "the tuned baseline"
  are the same thing.
- **Confidence:** High for the reconciliation; the Phase 2 text does not exist yet.

### C-09 · Full-evaluation limits and the replacement of hidden cases

- **Status:** 1. Settled.
- **Evidence:** Spec Section 2.3 (lines 472-474): `evaluation.selection_max_uses` = 20,
  `evaluation.locked_uses_per_idea` = 1, `evaluation.locked_max_uses` = 10. Section 10,
  item 5 (line 1971): `budget.problem.full_evals` = 10; every score records its case-set
  version and ranks compare within one version. Section 3.4 (lines 855, 881): `case_set` on
  every score record. Section 8 (line 1727): `evaluation.cases_exhausted` goes to the owner,
  who replaces cases by a commit to the private repository; a project that cannot regenerate
  cases simply does not, and full evaluations stop. Built: `case_set` in `scorer.py` and
  `scoring.py`; the `full_evals` cap in `trial_tools.nominate_candidate` (`14-lab-tools`,
  line 335); the event in `pings.py:80`.
- **What remains:** No code counts uses of the selection or locked cases yet
  (`selection_max_uses` and `locked_max_uses` were not found in any branch's
  `autoresearch/`), so nothing raises `evaluation.cases_exhausted`. That is a build item, not
  a ruling.
- **Confidence:** High.

### C-10 · Bootstrap resampling scheme, the switch to Welch's test, and the sign of scores

- **Status:** 1. Settled (the choice of test is Q-STAT-1, tracked there).
- **Evidence:**
  - Resampling: D-006, "the bootstrap resamples whole seeds within each arm and cases shared
    by both arms (Owen 2007)", built in `autoresearch/acceptance.py`.
  - Sign and positivity: `acceptance.py` lines 7 and 190 refuse non-finite or non-positive
    scores; spec line 464, `acceptance.primary_score` = `{name, lower_is_better: true,
    positive: true}`.
  - Switch: spec line 467 makes the test a setting, `acceptance.test: welch | bootstrap`,
    with `acceptance.min_bootstrap_seeds` = 8 used only for the bootstrap (line 470).
- **What remains:**
  - The code still switches automatically by seed count (`acceptance.py:144`) and has no
    `test` argument; spec line 467 says one must be added. This follows from the answer to
    Q-STAT-1 (bootstrap is anti-conservative; Welch recommended).
  - A metric-mode project whose score can be negative or higher-is-better would need a
    transformation; the configuration refuses it today, which is the safe behaviour.
- **Confidence:** High.

### C-11 · The leaderboard's order and the "rounded" score leak more than the plan allows

- **Status:** 2. Can be settled now.
- **Evidence:**
  - The order leak is closed. Spec line 469 and `submission.py` (`14-lab-tools`, line 241)
    order candidates by `ranking.keys` = `[full_rounded, working_mean]`; on `14-lab-tools`,
    `trial_tools.ranked` (around lines 188-230) sorts on the rounded full score and then on
    the working mean, which agents already see, and gives equal ranks to ties. So the order
    carries no hidden digit beyond the rounded value.
  - The unit error remains. `acceptance.delta` is in log units (spec line 465), and spec
    Section 3.4 (line 994) and Section 5.2 (line 1303) say the overall score is "rounded to a
    multiple of `acceptance.delta`". The built `trial_tools.round_to` (`14-lab-tools`, line
    81) returns `round(value / step) * step` on the raw score.
  - Concrete failure (my arithmetic). D-024 measured relative L2 errors of about 1e-2 for
    good methods and 13.4 for the plain network. With delta = 0.1 (a plausible log-unit
    value; it is not set yet), every score below 0.05 rounds to 0.0, so all good candidates
    show the same score and tie. A score near 13 is shown to 0.1, about 1 part in 130, much
    finer than the "size of delta" the plan intends (Plan L241).
  - The plan's flag "ranks above the accepted best by more than delta" (Plan L234) is not in
    the specification (not found by search).
- **Proposed change:**
  - Spec Section 3.4, row "`full_eval` and `locked_test` runs" (line 994), replace "the
    overall full-evaluation score rounded to a multiple of `acceptance.delta`" with: "the
    overall full-evaluation score on the log scale, `full_rounded = delta * round(mean log S /
    delta)`, where the mean runs over every seed and case of the challenger arm as in Eq. (1)
    of the plan, shown together with `exp(full_rounded)`". Make the same change in Section
    5.2 (line 1303) and in the `acceptance.delta` row (line 465).
  - Code: `trial_tools.round_to` is applied to `math.log(score)`, or the verdict writer
    (not built; `docs/notes/plans/wp14_part2.md` item 2) stores the log value. Add a test
    with scores 1e-2 and 2e-2 and delta 0.1 that must give different bins.
  - Add the flag in Plan L234's sense to the skeptic's inputs (Phase 2): "the lab manager
    flags a candidate whose rounded full-evaluation log score is lower than the accepted
    best's by more than delta, with at least k seeds, while the acceptance rule rejected it".
- **Confidence:** High that the built rounding is on the raw scale. That the change has one
  sensible answer is my judgment: rounding on the log scale is the only reading in which
  "rounded to the size of delta" has consistent units.

### C-12 · Approvals in VS Code or only the console, and how "yours" is authenticated

- **Status:** 4. Needs the owner.
- **Evidence:** Approvals: spec Section 7 (rows "Issuing an approval" and "Checking an approval", lines 1636-1637) gives one route, the console form
  bound to the request's hash; this half is settled and agrees with Plan L1091. Originator:
  spec Section 3.2 (lines 736-745) marks items the postdoc creates while a tmux client is
  attached to its session as `professor_present`, counted as the owner's unless he clicks
  "not mine"; the digest lists them. Spec Section 11 (line 1999) and "Decisions to review
  first" item 17 (line 2122) say C-12's recommendation was not adopted and ask him. The
  plan's rule is itself marked **Proposed** (Plan L288-290), so it is not one of his
  decisions.
- **Context and options:**
  - *The problem.* When the owner attaches his terminal to the postdoc, his words and the
    postdoc's own actions travel through the same session. The lab cannot tell "the owner
    told the postdoc to write this idea card" from "the postdoc wrote it while he happened to
    be attached".
  - *When it bites.* He attaches in the evening, talks for ten minutes, and leaves the VS Code
    terminal open overnight. Every idea card or problem the postdoc writes until morning
    counts as his. Items that count as his are protected: no agent may edit their claim or
    success test, and cutting their budget becomes a direction change that waits for him. So
    the postdoc's own ideas would be shielded from the students and from budget review, and
    his digest would show work he never asked for as his.
  - *Why it matters.* The originator field is what protects his ideas (Plan L282, L292). If it
    is assigned too freely it protects the wrong things; if too strictly, his real ideas from
    a conversation are unprotected until he clicks.
  - *Options:*
    - (a) As specified: counts as his unless he says "not mine". No extra clicks; wrong
      attributions persist until he reviews the digest.
    - (b) C-12's recommendation: marked "proposed with professor present"; counts as his only
      after one click in the console. Never wrong, but costs a click per item, and an
      unconfirmed real idea of his is unprotected meanwhile.
    - (c) (a) with a tighter presence test: count as present only if his terminal sent input
      within the last N minutes, not merely if it is attached. This is my suggestion. It
      assumes tmux reports a client's last activity time (its `client_activity` format
      variable), which I did not test.
  - *Recommendation:* (c) with N = 30 minutes, the same window the spec already uses for the
    stand-in's presence (spec line 740). It keeps (a)'s low cost and removes the overnight
    case. If (c) proves impractical, (b).
  - *Built meanwhile:* the `professor_present` value and the `originator_disowned` decision
    kind exist in `records.py` (lines 73 and 1014); presence detection is not built.
- **Confidence:** High on the facts; the recommendation is my judgment.

### C-13 · A key finding's evidence fills in per-case numbers

- **Status:** 1. Settled.
- **Evidence:** Spec Section 3.3, record `finding` (line 831): lab-filled `evidence` holds
  `n_seeds`, `n_cases`, `working_scores`, `full_rounded`, with "per-case values for
  working-evaluation trials only, C-13". R-VIEW (lines 984-997) allows per-case scores only
  for visible-server runs and only the rounded overall score for hidden runs.
- **What remains:** The finding tools are Phase 2 and not built. When built, the rounding
  must follow the corrected rule of C-11.
- **Confidence:** High.

### C-14 · The rule has almost no power at later candidates

- **Status:** 4. Needs the owner.
- **Evidence:** Plan L255-257 (levels `alpha * 6 / (pi^2 i^2)`, `20 / level` resamples).
  Spec line 1971 caps full evaluations at 10 per problem, "because later candidates have
  little power" (marked as the spec author's reasoning). Spec lines 465-468: `alpha` 0.05,
  `seeds` 10, `test: welch` (provisional, Q-STAT-1). Q-STAT-1 deals with the bootstrap
  accepting too often; it does not change how fast the levels shrink.
- **Context and options:**
  - *The problem.* To keep the chance of any false acceptance on a problem below alpha
    (0.05), the plan gives candidate *i* a level that shrinks like 1/*i*², so each later
    candidate must clear a higher bar. A "level" here is the chance that the rule accepts a
    challenger that is better by exactly delta (the smallest improvement that counts).
  - *How large the bar is.* I computed, for Welch's test with *k* seeds per arm, the true
    improvement beyond delta that is accepted 80% of the time. It is in units of sigma, the
    seed-to-seed standard deviation of one arm's case-averaged log score. (Noncentral t
    distribution with 2*k* - 2 degrees of freedom; script
    `/tmp/claude-102585/s/823775693004/scratchpad/power_c14.py`.)

    | Seeds per arm | Candidate 1 | Candidate 5 | Candidate 10 | Candidate 20 |
    | --- | --- | --- | --- | --- |
    | 3 | 2.90 | 6.94 | 9.89 | 14.03 |
    | 5 | 1.94 | 3.44 | 4.23 | 5.13 |
    | 10 (spec default) | 1.28 | 1.99 | 2.28 | 2.58 |
    | 20 | 0.88 | 1.30 | 1.46 | 1.62 |

    The one-sided critical t values match the pass: 2.59, 9.80 and 13.98 for 3 seeds at
    candidates 1, 10 and 20.
  - *When it bites.* NeurDE-like projects, with hour-long trials, can afford about 3 seeds.
    There, the tenth candidate must beat the best by delta plus about 10 sigma. D-024
    measured a per-case log-error spread of 0.30 to 0.63 for the test problem's baseline
    over 20 seeds; if sigma were near 0.3, that is about 3 in log units, a factor of 20 in
    error. (Whether averaging over cases makes sigma smaller is not measured; this
    illustration is my assumption.) Such a project would stop accepting anything after a few
    candidates.
  - *Options:*
    - (a) Keep the plan's sequence with the cap of 10 candidates and 10 seeds (as
      specified). With 10 seeds the bar at candidate 10 is delta + 2.3 sigma. Note that the
      first 10 levels use only 94% of alpha (sum of 6/(pi² i²) for i = 1 to 10 is 0.942), so
      6% of the budget is never spent.
    - (b) Because the cap is a hard limit, give every candidate the same level alpha / 10
      (a Bonferroni split over a known maximum; my suggestion). With 10 seeds, every
      candidate then needs delta + 1.69 sigma for 80% acceptance; with 3 seeds, delta + 4.8
      sigma. Candidate 1 becomes harder (1.69 against 1.28 sigma); candidates 3 and later
      become easier. Raising the cap later means re-planning the levels.
    - (c) Online false-discovery-rate control (Javanmard and Montanari, 2018,
      arXiv:1603.09000, cited in Plan L263 and the acceptance-rule guide, row 6). It bounds
      the expected fraction of accepted results that are false, rather than the chance of
      any false acceptance. More power at later candidates; a weaker promise.
    - (d) More seeds for long-trial projects, which costs compute per candidate.
  - *Separately, a wording fix that needs no ruling:* the `20 / level` resample count only
    limits the error from using finitely many resamples; it does not make the bootstrap's
    tail accurate (Plan L255's "so that the bound still means something"). If Q-STAT-1 is
    answered with Welch, the count is moot.
  - *Recommendation:* decide this per project when the rule is set, using the guide's
    known-improvement test at candidates 1 and 20 (acceptance-rule guide, "Tests to run on
    the rule before launch", test 2). For the test lab, (a) is adequate. For long-trial
    projects, consider (b) or (c). This is my judgment, not a measurement.
  - *Built meanwhile:* `acceptance.py` implements the plan's sequence; `nominate_candidate`
    returns `level` and `required_effect` (spec line 1302), which lets agents see the rising
    bar.
- **Confidence:** High for the computed table, which assumes normal seed noise with equal
  spreads. The scale of sigma for real projects is unknown.

### C-15 · What "redefines" an idea, and which approaches a direction change "touches"

- **Status:** 1. Settled.
- **Evidence:** Spec Section 10, item 1 (line 1967): "redefines" is any edit to the
  `claim`, `success_test`, `kill_criterion` or `expected_effect` of a card or problem, or the
  `goal` of a direction, whose originator counts as the owner's. Item 2 (line 1968):
  "touches" is descendants in the idea graph plus every approach whose `builds_on` names the
  item or a descendant, transitively. The approach record has `builds_on` as a required
  field (spec line 829), built in `records.py:269`.
- **What remains:** An approach with an empty `builds_on` and no seeded ancestor is touched
  by nothing. That is the gap the unseen-work cap (C-03) is meant to cover, so it depends on
  Q-PLAN-2. Both rules are Phase 3 and not coded.
- **Confidence:** High.

### C-16 · Exceeding a problem's budget is a direction change, yet the postdoc may extend the pool

- **Status:** 1. Settled.
- **Evidence:** Spec line 446: `budget.problem.ceiling`, "Beyond it only the professor;
  exceeding it is a direction change (C-16)". Built on `14-lab-tools`:
  `flow_tools.extend_pool` (around lines 922-957) applies an extension within the ceiling as
  a decision and files a `beyond_ceiling` approval request above it.
- **What remains:** Plan L285 still says "exceeds a problem's budget"; the specification is
  the operative text.
- **Confidence:** High.

### C-17 · The key-finding allowance: per student or per problem, and what happens at zero

- **Status:** 1. Settled.
- **Evidence:**
  - The owner's 14 Dec setting (Plan L81) reads verbatim: "3 unwarranted requests to the
    postdoc and 3 unwarranted key findings per problem." The plan reads the first half of
    that same sentence as "3 unwarranted requests for each student on each problem, as you
    decided" (Plan L427). Reading the second half the same way gives per student per
    problem.
  - Spec line 508: `allowances.unwarranted_key_findings` = 3, "Per student per problem
    (C-17)". Spec line 1334 (`post_finding`): at zero, a `key: true` finding "is posted as
    ordinary and queued for the postdoc's cross-check", the same pattern as held requests
    (Plan L429).
- **What remains:** Phase 2 build. If the owner meant one shared allowance for all students
  on a problem, he should say so; I found nothing suggesting that.
- **Confidence:** Medium-high. The parallel reading is strong but is an inference about his
  intent.

### C-18 · The key-finding hook "joins the proofs", but no such proof exists

- **Status:** 2. Can be settled now.
- **Evidence:** Plan L395 gives the test and its pass condition; Plan L397 says "This joins
  the proofs in Section 14", but S1 to S19 (Plan L1243 onward) and Phase 2's criteria (Plan
  L1275) do not include it. No proof named S20 or "key-finding push" exists in `docs/` (only
  the consistency pass mentions it). The delivery mechanism, the PostToolUse hook, is now
  built on `14-lab-tools` (`hooks/lab_hook`, `lab_view.py`; `docs/design/lab_tools.qmd`
  lines 70-85).
- **Proposed change:**
  - In `docs/notes/plans/build_order.md`, add to the Phase 2 rows a proof "S20. Key-finding
    push": "With two students, student A posts a key finding while student B is in the
    middle of a task. B's context shows the finding after its next tool call, B's next trial
    is refused until it responds, and a later retraction reaches B and reopens its response.
    In a second run, B asks A a question on the finding's thread: the gate lets B submit
    while the question is open, A is told of the question, and the gate applies to B again
    once A answers" (Plan L395).
  - Add to the SP-agent checklist (spec Section 1.4, list after line 294) one item: "a
    PostToolUse hook's `additionalContext` reaches the model in a background session in auto
    mode" (Plan L397's open point). It can be tested with Phase 1's existing deliveries
    (trial states), before key findings exist.
- **Confidence:** High that no proof exists. The wording above is the plan's own.

### C-19 · The stop gate's list of legitimate idle states is incomplete

- **Status:** 1. Settled.
- **Evidence:**
  - Spec Section 5.4 stop rule (lines 1486-1494) allows a student to stop when a trial is
    in flight, a request awaits an answer, a report is submitted, or a lab-side hold applies
    (budget exhausted with an extension requested, a direction change pending, usage pause,
    an approval pending, queue held). "In date" for a checkpoint is defined by
    `budget.checkpoint_share` (line 452; gate 6, line 1456). After 8 blocks in a row the lab
    records `agent.stop_gate_exhausted` and resumes the session with a message (line 1479).
  - Built on `14-lab-tools`, `lab_view.stop` (lines 220-248): allows while a trial is
    `pending`, `approved`, `submit_unknown`, `queued` or `running`, while a request is open
    or held, while an approval request is undecided, or while a report is not returned.
    Queue holds and the queue part of usage pauses keep trials `pending`, so they are
    covered; a paused agent's container is ended (D-034), so the gate does not apply.
- **What remains:** "Resume with a message" after the eighth block is not built
  (`docs/notes/plans/wp14_part2.md`, item 4). The Phase 2 rule (checkpoint, open question on
  own finding) is not built.
- **Confidence:** High.

### C-20 · The nightly backup is "never used as a source", yet Phase 1 restores from it

- **Status:** 1. Settled.
- **Evidence:** Spec line 133: backups are "used only by `autoresearch restore` (C-20)".
  D-032: `autoresearch/backup.py` writes verified nightly copies; `autoresearch restore
  <date> [--only NAME]` verifies the backup, refuses while the lab runs, moves anything it
  replaces into `backups/lost/<time>/`, and writes a record of what was lost. Built in the
  stacked worktree.
- **What remains:** Where backups live given that home is 95% full (Q-ENV-7) and whether
  they are copied off Perlmutter (Q-BACKUP-1) are separate open questions.
- **Confidence:** High.

### C-21 · The agent container image, and NERSC's site hook inside it, are unspecified

- **Status:** 1. Settled.
- **Evidence:** Spec Section 1.4 (lines 244-325) answers each point: base
  `python:3.12-slim` pinned by digest; Claude Code pinned (2.1.336, by SHA-256 in
  `containers/agent/Containerfile`); git, socat, the_lab.api's client; a full
  `/usr/bin/python3` for the NERSC hook, which is mounted read-only at its original path
  (Section 1.3, line 215) and wrapped by `lab-guard` so a failure blocks; IPv4 preference;
  `~/.claude` in the mounted per-agent home on scratch so resume works. D-026 records the
  build and its review. `agent.write_managed_settings` (`agent.py:242-300`) takes the
  site's hook path.
- **What remains:** The behaviour checks of SP-agent (spec lines 294-324: managed settings
  honoured, hook blocking, resume, token from the env file, status line) need a real Claude
  token, which waits on Q-SEC-1. The guard is a filter of command text, not a wall (D-026).
- **Confidence:** High that it is specified and built; behaviour unverified.

### C-22 · Unix sockets break the_lab.api's compute-node callbacks and its MCP bridge

- **Status:** 1. Settled.
- **Evidence:** D-021 and patch
  `vendor/the_lab_api/patches/0005-Slurm-jobs-make-no-callbacks-to-the-API-server-D-021.patch`
  remove the job callbacks; job state comes from the shared scheduler query (patch 0003) and
  the job folders (spec Section 4.2). The MCP bridge keeps speaking HTTP to
  `127.0.0.1:8000` inside the container, where `socat` forwards to the proxy's Unix socket
  (D-026; spec line 256). D-023 records `uvicorn --uds` working for the servers.
- **What remains:** Nothing for this item.
- **Confidence:** High.

### C-23 · How usage is read: the SDK `/usage` route

- **Status:** 4. Needs the owner.
- **Evidence:**
  - Specified: spec line 463, `usage.lab_reading: sdk_usage`; usage rule (lines 482-500):
    any agent reading at 95% pauses the lab, but only the lab's own reading or the owner's
    `resume` unpauses.
  - Built: `autoresearch/control.py`, `sdk_usage_reading` (lines 254-320) runs
    `claude -p /usage --output-format stream-json` with the Claude token file passed as
    `CLAUDE_CODE_OAUTH_TOKEN`. Its docstring marks it UNVERIFIED (S13).
  - New fact 1. Claude Code's Agent SDK reference, `SDKAssistantMessage`
    (https://code.claude.com/docs/en/agent-sdk/typescript#sdkassistantmessage), says the
    `usage_report` is attached only when "the credential shows a known plan type or carries
    the `user:profile` scope", and: "A `claude setup-token` token passed as
    `CLAUDE_CODE_OAUTH_TOKEN` doesn't qualify by default, because it carries only the
    `user:inference` scope." The lab's token is planned to be exactly such a token (Q-SEC-1;
    spec line 131). So the lab's own reading will most likely always be missing.
  - New fact 2. The same page (`SDKUsageReport`) gives the meter kinds as "such as `session`,
    `weekly_all`, or `weekly_scoped`". The code classifies a row as the five-hour window only
    if its kind contains "five" or "5" (`control.py:302`), so `session` is never recognised,
    and a `weekly_scoped` row (one model only) could be taken as the weekly window if it comes
    first. The test (`tests/test_control.py:1176-1177`) uses invented kinds `five_hour` and
    `seven_day`.
  - Resolved wording: the plan's "Pro, Max and Ultra" (Plan L851) matches the current
    status-line page (https://code.claude.com/docs/en/statusline, "Rate limit usage"); the
    site report's "Pro/Max" was the shortened form.
- **Context and options:**
  - *The problem.* The lab pauses agents at 95% of the owner's Claude plan limits, a rule he
    confirmed. Pausing uses readings that agents' status lines write. Unpausing was meant to
    use a reading the lab takes itself, because agents can write false files. That reading
    needs a credential the planned token does not have.
  - *When it bites.* On Saturday the weekly window reaches 95% and the lab pauses. The limit
    resets on Monday, but the lab's own reading returns nothing, so agents stay paused until
    the owner types `resume`. If agents' status lines also get no `rate_limits` with the
    setup token (not documented either way; to be checked in S13), the lab never pauses at
    95% and runs until Claude Code itself stops at the limit.
  - *Options:*
    - (a) Take the lab's reading with the owner's interactive login on the login node (his
      own `~/.claude` credentials, which carry `user:profile`), outside every container. It
      works with the documented route. Each reading would start a short Claude Code session
      in his home folder; whether that leaves a session file each time was not checked.
    - (b) Give the lab its own full login (a separate account or seat, Q-SEC-1 option (b)),
      signed in interactively once in a lab-only home. Separates agent usage from his seat;
      costs a seat.
    - (c) Accept no lab reading (`usage.lab_reading: none`): pauses come from agents'
      status lines, and only his `resume` unpauses. No new code; every pause needs him.
  - *Recommendation:* first check in S13 whether the status line receives `rate_limits` with
    the setup token. Then (a) for Phase 1, and (b) before week-long runs (S5).
  - *Can be fixed now without him:* classify meter kinds as documented: `session` as the
    five-hour window, `weekly_all` as the weekly window, and ignore `weekly_scoped`; change the
    test's sample kinds to the documented ones.
  - *Built meanwhile:* the whole usage rule, the SDK reading as described, and the fail-safe
    behaviour (no reading keeps agents paused and raises `usage.reading_missing`).
- **Confidence:** High that the documentation says setup tokens do not qualify (quoted
  above). Medium on how the `/usage` output looks in `claude -p` stream-json, which is
  undocumented beyond the SDK type. Unknown whether status-line `rate_limits` appear with a
  setup token.

---

### Confidence

- **Sure:** the evidence cited for the 17 settled items. I read each cited specification
  row, decision entry, design page or code location myself. The C-11 unit error in the
  built rounding (`trial_tools.round_to` on the raw score). The C-23 documentation quotes,
  read on 13 Dec 2026 from code.claude.com. The C-14 table, computed with SciPy in the
  consistency venv.
- **Fairly sure:** C-17's reading of the owner's 14 Dec sentence (an inference from the
  plan's parallel wording). That C-07 needs no ruling, because the owner's own design is
  terminal attach.
- **Unsure:** whether agents' status lines receive `rate_limits` with a setup token (C-23);
  whether tmux's client activity time can serve as a presence test (C-12, my suggestion);
  the size of sigma for real projects (C-14).
- **Not checked:** I ran no Slurm jobs, containers or Claude sessions. I did not read the
  full code of every module, only the places each item depends on. Items marked "built" were
  confirmed by reading code, not by running tests.
- **My own ideas, not from sources:** C-12 option (c); C-14 option (b) and the observation that
  the first 10 levels spend only 94% of alpha; C-23 options (a) and (b) as framed; the
  proposed texts for C-11 and C-18 (C-18's wording is the plan's).

## Consistency pass, items C-24 to C-41: what is settled and what needs the owner

Written 13 Dec 2026 by a research agent, read-only. Sources: the consistency pass
(`docs/notes/research/2026-12-13_plan_consistency_pass.md`), the interface specification
revision 5 (`docs/notes/plans/interface_spec.md`, cited "spec" with line numbers in the
`questions-stat-plan` worktree), the build log (`docs/notes/decisions/log.md`, cited D-0nn),
`docs/notes/questions/open.md` and `answered.md`, code in the three worktrees
(`questions-stat-plan`, `09b2-submission`, `14-lab-tools`), the plan and setup checklist in
`resources/` (cited "Plan L<line>", "checklist"), and the public NERSC, Claude Code and
GitHub pages named in each item. Allocation and node names are written `<gpu-allocation>`
and `<login-node>`.

One caveat applies to every "settled" row: the specification itself awaits the owner's
approval (Q-SPEC-1). "Settled" here means the specification and the code agree on one rule
and nothing else in the notes contradicts it.

### Summary table

| Id | Short title | Status | One-line reason |
| --- | --- | --- | --- |
| C-24 | Every Slurm command counts toward NERSC's query rate | Settled (one site question left) | One shared limiter of 10 commands per 300 s covers every `squeue`, `sacct`, `sbatch` and `scancel`; the lab runs none itself. Whether in-job `srun` steps count is open and only NERSC can say |
| C-25 | The large-compute gate needs a size before the job runs | Settled (Q-BUDGET-1 left) | Gates use the reserved size (walltime × nodes × factor); walltime comes from `seconds_per_step`; a "who pays" table exists. The share-versus-whole-job detail is already asked as Q-BUDGET-1 |
| C-26 | Skeptic and investigator receive hidden material | Settled in the specification | Skeptic gets working-evaluation files and rounded full results only; investigator gets no hidden material. Not built yet (Phase 2) |
| C-27 | Two processes for changing the evaluation | Settled in the specification | `report_fault` is the single route; a student's patch is only an attachment |
| C-28 | "Patch the_lab.api or write our own submitter" | Settled | The plan leaves this to the coding agent; D-008 chose patching, D-023 built 14 patches, checked on real Slurm |
| C-29 | Pause, stop and the project ceiling act on different things | Settled (one wording fix) | Three commands are specified and built (D-034); the spec's line on the usage pause should say it also holds the queue, as the code does |
| C-30 | Agents' network: can it be limited at Perlmutter? | Can be settled now | Factual: the tools exist on the login node, but Claude Code's sandbox limits only shell commands, is "not a security boundary", and is not in the agent image. Correct the wording; an egress limit stays a later, optional choice |
| C-31 | When code review is triggered | Settled in the specification | Review at the author's request and at report submission; nomination needs a passed range; a passed range covers every commit in it |
| C-32 | GitHub identity, token rights, repository | Needs the owner | Only the owner can create a machine account, protect `main` and issue the token; a token that can push can also merge |
| C-33 | Phase 1 runs before review, skeptic and acceptance tools exist | Settled (Q-STAT-1 left) | Phase 1 placeholders are specified and built; which statistical test Phase 1 acceptance uses is Q-STAT-1 |
| C-34 | Graduation's boundary test is too small and degenerate as worded | Needs the owner | How strict the test is, how many comparisons, and whether runs may be reused are cost-versus-confidence choices; nothing in the spec or code addresses them |
| C-35 | How lab files are flushed to disk | Settled | Write rules in spec Section 9 and one write function (`trial.write_durable`) used everywhere |
| C-36 | NERSC's rules forbid unsupervised agents | Can be settled now | The owner already decided (Plan L64, L730); the decision log does not record it. Add a log entry |
| C-37 | `lab.yaml` per project versus private repository per instance | Settled | Site file shared by all instances at a site plus one `lab.yaml` per instance, in spec and code |
| C-38 | Lab setup checklist missing | Settled | Supplied (Q-PLAN-1, D-011) |
| C-39 | Frontier site report missing | Needs the owner (input only, by Phase 7) | Still missing; nothing before Phase 7 needs it |
| C-40 | Test problem's compute ceiling not given | Needs the owner | Still null; the lab refuses to start without it (Q-PLAN-5 item 4) |
| C-41 | Credentials and endpoints | Needs the owner | Where they are stored is settled; none has been supplied (no `private/secrets/` folder exists) |

Counts: settled 11, can be settled now 2, moot 0, needs the owner 5.

---

### C-24. NERSC counts every Slurm command, not only polling, toward its query rate

**Status:** Settled by what was built, with one question only NERSC can answer.

**Evidence.**
- NERSC asks users to limit "the rate at which your jobs query the batch system to an
  aggregate of 1 - 2 times / minutes" and says "This includes all Slurm queries such as
  `squeue`, `sbatch`, `srun`, or other Slurm commands" (NERSC, *Best practices*, section
  "Limit Your Queries to the Batch System", <https://docs.nersc.gov/jobs/best-practices/>,
  read 13 Dec 2026).
- Spec Section 4.2 (lines 1189-1223): every `squeue`, `sacct`, `sbatch` and `scancel` passes
  one sliding-window limiter, at most 10 commands in any 300 s for the whole instance (both
  the_lab.api servers share one log file under `flock`). The limit is the site-file key
  `slurm_rate: 10/300` (spec line 359), "2 per minute averaged over 5 minutes", which is the
  pass's recommended averaging.
- Built: patch `vendor/the_lab_api/patches/0010-Slurm-executor-one-shared-rate-limit-on-every-schedu.patch`
  (D-023), verified on real Slurm for one job (1 `sbatch`, 2 `squeue`, 1 `sacct`).
- The lab runs no Slurm command of its own: a search of `autoresearch/` in all three worktrees
  finds no call to `squeue`, `sacct`, `sbatch` or `scancel`. Charges come from the_lab.api's
  shared `sacct` (spec line 687), which replaces the pass's separate hourly `sacct`. The job
  cap of C-02 is counted from lab records, not from `squeue` (D-033).

**What remains.**
- The `srun` steps that start each trial inside a packed job run on the compute node, outside
  the limiter. The spec marks "whether NERSC counts in-job step launches" as **Open** (spec
  lines 1221-1222, Section 12 line 2024). The NERSC page does not say. The same page's "Task
  Packing" section recommends "multiple `srun` commands in the same job script", which
  suggests NERSC expects in-job steps; that is my inference, not NERSC's statement.
- The burst is bounded: at most `gpus_per_node` = 4 steps per job and `jobs.total_max` = 4
  jobs, so at most 16 step launches if all four jobs start at once.
- Only a help-desk ticket settles it. The site report leaves sending help-desk questions to
  the owner, so the owner may want to add this question to that ticket. Nothing needs to be
  built meanwhile.

**Confidence.** High that the limiter and the "no lab Slurm command" rule are as described (I
read the patch and searched the code). Not verified: two servers sharing one rate file on
real Slurm, and `flock` across login nodes (D-023 lists both as not yet verified).

### C-25. The large-compute gate needs a size before the job runs

**Status:** Settled by what was built, except for a sub-choice already asked as Q-BUDGET-1.

**Evidence.**
- Gates compare the **reserved size**, defined as requested walltime × nodes × charge factor;
  budgets are debited the reserved size at submission and corrected to the actual charge when
  Slurm's accounting arrives (spec lines 687-689).
- Walltime is derived from a measured time per step: `templates.<name>.seconds_per_step`
  (spec line 418; the lab refuses to start while it is null) and `walltime_margin` 0.5, giving
  walltime = steps × seconds_per_step × 1.5 + 5 minutes (spec line 419). Built in
  `autoresearch/submission.py:346-353` (`09b2-submission`), and documented in
  `docs/design/submission.qmd` line 106.
- "Who pays" (spec line 690): student trials from the student's allocation; a candidate's
  hidden runs and re-runs of the current best from the problem pool; planted and known-answer
  runs from `budget.lab_checks`; review tests and skeptic re-runs from `budget.review`.
  `lab_checks` exists in code (`09b2-submission`, `submission.py:187`); the `budget.review`
  check is marked "EXTENSION (Phase 2)" (`submission.py:710`), which matches the phase.

**What remains.**
- Q-BUDGET-1 (open): whether a trial's budget check compares its share of the job or the whole
  job. Already explained in `open.md`; I do not repeat it here.
- The graduation boundary test (C-34) is not in the "who pays" table. If it runs as fresh
  trials it costs tens of node-hours (C-34), so the table should name its pool once C-34 is
  decided.
- `seconds_per_step` must be set from the baseline timing before the test lab starts. D-024
  measured 123 s for one 40,000-step baseline trial on one A100 (about 10% more with four per
  node), so the value is available; it is a configuration step, not a decision.

**Confidence.** High for what is specified and built. I did not check that the Phase 2
`budget.review` path exists, because it is not supposed to yet.

### C-26. The skeptic and the investigator receive hidden material while holding internet access

**Status:** Settled in the specification (both roles are Phase 2 and not built yet).

**Evidence.**
- Spec line 220: the skeptic "Gets working-evaluation files and rounded full results only
  (C-26)", with a fresh clone at the audited commit.
- Spec line 222: the investigator runs "without a `/work` clone of agent code; no hidden
  material (C-26). Reaches saved outputs only through the what-if tool."
- Spec line 1304: the `what_if` tool returns "Accept/reject outcomes and rounded scores under
  the proposal; no references"; evaluator patches are not accepted (review F9).
- Spec Section 11 (line 1982) lists C-26 as adopted, "the investigator reads no hidden code".
- R-VIEW (spec line 994) limits every view of a hidden run to a verdict and a score rounded to
  a multiple of `acceptance.delta`.

**What remains.**
- This departs from the plan, which gives the investigator "the evaluator's code" (Plan L989).
  The pass asked whether the investigator may read hidden code at all. The spec answered "no";
  the owner confirms it by approving the spec (Q-SPEC-1). The cost of "no" is that an
  investigator studying an evaluation change cannot read the full-evaluation code it is
  judging; it sees only outcomes through `what_if`.
- Agents keep full internet access (C-30), so this rule is what protects hidden material.

**Confidence.** High that the spec says this. Nothing is built to test against.

### C-27. Two different processes for changing the evaluation

**Status:** Settled in the specification.

**Evidence.** Spec line 1369: `report_fault` (students and postdoc) takes `suspected_fault`,
`evidence`, `affected_results` and an optional `patch_path`, and is the "Single route for
evaluation changes (C-27)". The patch is an attachment, as the pass recommended. Spec line
2466 ties the professor's change to the investigator's study. Listed as adopted in spec
Section 11. Phase 2.

**What remains.** Nothing for the spec. Plan L929 still describes the other route, but the
plan is a fixed input and the spec is the binding document.

**Confidence.** High.

### C-28. The rule for "patch the_lab.api or write our own submitter" is already met

**Status:** Settled.

**Evidence.**
- The plan leaves this choice to the coding agent (Plan, Section 14, change 2; quoted in D-008).
- D-008 chose to patch a pinned copy, recorded the pass's disagreement, and gave a reversal
  condition: "proof S15 shows the shared poller cannot keep scheduler queries within 1 to 2 per
  minute, or cold start (S16) is unreliable."
- D-008 also corrects one premise of the pass: packing several trials into one job (P12)
  "needs no patch: one experiment's script may start several `srun` steps". WP5 built that
  script (D-027).
- D-021 and D-023: callbacks removed, 14 patches in `vendor/the_lab_api/patches/`, applied by
  a script that refuses anything but the pin plus the series, verified on real Slurm. The
  patches touch the Slurm executor, the runner's handling of uncertain submissions and one
  dashboard download (P10); agent launching is not patched but simply not used (D-008).

**What remains.** Run S15 and S16 and check them against D-008's reversal condition. Spec
Section 11 records "Decided by D-008; not reopened" (line 1996).

**Confidence.** High that the decision is made and built. Whether patching stays cheaper as
the_lab.api moves past the pin is judgment, not measurement.

### C-29. "Pause", "stop" and the project ceiling act on different things

**Status:** Settled by what was built, with one wording fix in the spec.

**Evidence.**
- Spec line 1640 defines `pause [<agent>] [--hold-queue]` (agents suspended; jobs continue
  unless `--hold-queue`), `stop [<agent>] [--hold-queue]` (wind down and exit, resumable) and
  `resume`, and says "a site ceiling holds only that site's new trials". These are the pass's
  three commands.
- Built in `autoresearch/control.py` (D-034), with a lab-wide pause recorded in
  `state/pause.json`.

**Proposed change (wording only).** The spec says "The usage pause uses `pause`" (line 1640),
which by its own definition means the queue continues. The code also holds the queue during a
usage pause: `control.queue_held` returns true when `pause.cause == "usage"`
(`autoresearch/control.py:189-198`), and spec line 1052 lists "usage pause" among the holds on
pending trials. Replace the sentence in line 1640 with: "The usage pause acts as
`pause --hold-queue`: running jobs continue and pending trials wait until it ends
(`control.queue_held`)." This differs from the pass's recommendation (queue continues), but
agents cannot submit while paused, so the difference covers only trials already pending.

**Not part of this item.** Whether a pause ends the agent's container or freezes it is
Q-CTRL-3.

**Confidence.** High; I read the function and both spec lines.

### C-30. Agents' network: the plan says it cannot be limited, but the site report found the tools present

**Status:** Can be settled now (a factual correction); a real egress limit is an optional
later choice.

**Evidence.**
- On the login node today: `/usr/bin/bwrap` (bubblewrap 0.11.0) and `/usr/bin/socat` exist
  (`command -v bwrap socat`, `bwrap --version`, run 13 Dec 2026).
- Claude Code's own docs:
  - Linux needs "bubblewrap and socat" (<https://code.claude.com/docs/en/sandbox-setup>,
    "Prerequisites").
  - The sandbox covers only the Bash, PowerShell and Monitor tools. "Claude's file and web
    tools, such as Read, Edit, Write, WebFetch, and WebSearch, run outside the sandbox", and
    so do hooks and local MCP servers (<https://code.claude.com/docs/en/sandbox-reference>,
    "What runs outside the sandbox").
  - "Bash sandboxing isn't a security boundary. Anyone who can choose the commands Claude
    runs ... can get around it. ... To limit what Claude Code itself can reach, run it in a
    container or virtual machine" (<https://code.claude.com/docs/en/sandboxing>).
  - Network filtering is a proxy that "checks hostnames, which can leave room for domain
    fronting" (sandbox reference, "Sandbox network proxy").
  - In an unprivileged container bubblewrap can fail ("Can't mount proc"), and the fix,
    `sandbox.enableWeakerNestedSandbox`, "exposes process information"
    (<https://code.claude.com/docs/en/sandbox-troubleshooting>).
- The lab's agents run inside podman-hpc, so the sandbox would have to run inside the
  container. The agent image installs `ca-certificates curl git python3 socat` and no
  bubblewrap (`containers/agent/Containerfile` line 37). The container also runs with
  `--cap-drop=all`, `no-new-privileges` and podman's seccomp profile (spec line 256). Whether
  bubblewrap can create its namespaces under those flags was not tested. My guess is that it
  cannot without loosening them, but that is a conjecture.
- Agents keep WebFetch and WebSearch: the managed settings deny only `SendMessage` and
  `ListAgents` (`14-lab-tools`, `autoresearch/agent.py:289`).

**Proposed change.** Plan L940 and L1201 say the tools "are not installed". The plan is a
fixed input, so the correction belongs in the spec or the Perlmutter site page
(`docs/sites/perlmutter.qmd` Section 3, after the network row). Proposed text: "Agents have
full outbound network access. Claude Code's Bash sandbox (bubblewrap and socat, both present
on Perlmutter login nodes) would limit only shell commands, not Claude Code's own web tools,
and its documentation says it is not a security boundary. It is not installed in the agent
image and is untested inside podman-hpc. A real limit on agents' network would need a
container-level allowlist, which podman-hpc's `pasta` network does not provide. Hidden
material is therefore kept out of every agent container (spec Section 1.3, C-26)."

**Optional later choice for the owner (not needed now).** If he later wants agents limited to
Anthropic and package mirrors, the route would be a container with no network at all plus a
lab-side allowlisting proxy reached through a socket, as the lab already does for the_lab.api.
That is my idea, not from a source, and it would be a new security-critical component. The
plan's choice of full access stands until then.

**Confidence.** High for the documentation quotes and the login-node check. Unsure whether
bubblewrap works inside the agent container; not tested, because starting a container is
outside this task.

### C-31. When code review is triggered

**Status:** Settled in the specification (Phase 2 to build).

**Evidence.**
- Triggers: the author's `request_review` (spec line 1364), and `submit_report`, which "from
  Phase 2 starts the code review of the whole change since the problem's start" (spec line
  1361). There is no trigger at a trial's first run on unreviewed code.
- `nominate_candidate` requires the commit to lie in a passed review range (spec line 1302),
  which is the pass's "limit it to commits nominated as candidates".
- "a passed range covers every commit in it" (spec line 1068).
- Listed as adopted in spec Section 11.

**What remains.** Nothing in the spec. Plan L16 and L945 still read otherwise, but the plan is
not edited.

**Confidence.** High.

### C-32. The GitHub identity, token rights and repository for pull requests are unspecified

**Status:** Needs the owner.

**Evidence.**
- Spec: `github: {repo, token_file}`, Phase 2 (line 541); the token lives in
  `private/<lab>/secrets/github_token` (line 130).
- Checklist Step A3: a "GitHub token that can open pull requests and cannot merge", and "Protect
  the main branch so that only your account merges"; "Set branch protection on the main branch
  before any agent starts."
- GitHub's documentation confirms the pass's unchecked claim. Creating a pull request needs
  the fine-grained permission "Pull requests: write", while merging one needs "Contents: write"
  (<https://docs.github.com/en/rest/authentication/permissions-required-for-fine-grained-personal-access-tokens>).
  Pushing the pending branch also needs "Contents: write". So any token able to push a branch
  can merge, unless branch protection or a ruleset stops it.
- GitHub's terms allow "no more than one free machine account in addition to your free
  Personal Account", and its owner "is ultimately responsible for the machine's actions"
  (GitHub Terms of Service, Section B.3,
  <https://docs.github.com/en/site-policy/github-terms/github-terms-of-service>).
- Open: Q-PLAN-5 item 2, and `docs/notes/github/todo.md` "Repository settings" item 2
  (protect `main`). Not done as of today.

**Context and options.**
- *The problem.* In Phase 2 the lab manager opens pull requests for new capabilities, and only
  the owner may merge them. On GitHub, the right to push a branch also gives the right to merge
  unless `main` is protected. Example: if the lab manager used a token of the owner's own
  account, an agent that tricked the lab manager into a merge call would merge as the owner,
  and GitHub would see nothing wrong.
- *Why it matters.* Without this, the attack test "an agent ... merge[s] a pull request. Each
  must be blocked" (checklist, setup step A5) cannot pass, and graduation item 6 needs a
  stand-in that may merge in the test repository only.
- *Options.*
  1. A machine account for the lab manager, a fine-grained token limited to the project
     repository, and protection of `main` that requires an approving review. The owner is the
     only reviewer, so he alone can merge. Costs the owner's one free machine account; a
     second identity for the stand-in would need a second account or a paid seat.
  2. The owner's own account with a fine-grained token, and `main` protected by a ruleset that
     requires review. A pull request's author cannot approve it, so the owner could not merge
     his own lab's pull requests without bypassing the rule himself. Simpler to set up, but it
     muddles who did what in the history.
  3. Defer pull requests: Phase 2 writes the pending branch locally and the owner opens the
     pull request himself. No token at all, at the price of a manual step.
- *Recommendation.* Option 1 for the real lab; for the test lab, the same machine account as
  author and the owner, or option 3, in place of a second merge identity for the stand-in.
  Protect `main` of this repository now (cost: one settings change). This is my judgment; I
  did not test the exact ruleset behaviour on a personal repository.
- *Built meanwhile.* Only the configuration key and the secrets path. Nothing uses a token yet.

**Confidence.** High on GitHub's permission split (documentation). Unsure how rulesets with a
bypass list behave on a personal (not organization) repository; check on GitHub before relying
on option 1's exact setup.

### C-33. Phase 1 runs the full loop before Phase 2 builds the review, skeptic and acceptance tools

**Status:** Settled by what was built, except the acceptance test itself (Q-STAT-1).

**Evidence.**
- Spec Section 4.3 (lines 1225-1240): while `lab.phase` is 1, code review is an automatic pass
  recorded as `review: placeholder`, the skeptic is not run (`audit: placeholder`), and
  acceptance uses the built rule (`autoresearch/acceptance.py`) instead of the pass's fixed
  k = 3 comparison, "because the tool now exists".
- Built: `review`, `audit` and `checks` default to `placeholder` in `records.py:368-370`
  (`14-lab-tools`); the placeholder pass is recorded at nomination (`submission.py:1824`).
  `lab.phase` is a configuration key (spec line 392).

**What remains.** The spec calls Phase 1's test "the provisional Welch test", but until Q-STAT-1
is answered the code keeps the plan's rule (bootstrap at 8 seeds or more, Welch below; D-006,
`acceptance.py:78`). Which test Phase 1 uses is therefore Q-STAT-1, already asked.

**Confidence.** High.

### C-34. Graduation's boundary test is too small to check its own criterion, and is degenerate as worded

**Status:** Needs the owner.

**Evidence.**
- Plan L1331 (graduation item 3) asks for at least 400 comparisons of the baseline against "a
  copy of itself whose scores are shifted by exactly delta", matching the stated rate "to about
  one point". The acceptance-rule guide, supplied later, says the same: "Use about 400
  comparisons, which pins a 5% rate to about one point" (guide, "Tests to run on the rule before
  launch", item 1), and gives the uncertainty as "1.1 points at N = 400" (guide, line 50).
- Nothing in the spec, the code or the notes defines the test further. Only
  `issues/bootstrap_acceptance_is_anti_conservative.md` (line 77) and Q-STAT-1 mention it.
- I recomputed the pass's figures (SciPy 1.18.1, binomial distribution):
  - With 400 comparisons and a perfectly calibrated rule, the measured rate lands within ±1
    percentage point of the true rate 70% of the time at 5%, and 75% at the first candidate's
    level 3.04%.
  - For ±1 point to be a two-standard-error band you need 4p(1-p)/0.01² comparisons: 1,900 at
    5%, 1,180 at 3.04%.
  - My addition: suppose the rule really accepts 1.4 times its level, as the plan's bootstrap
    did in simulation at candidate 1 (0.0425 against 0.0304, Q-STAT-1 table). A one-sided
    binomial check at the 2.5% level catches that only 26% of the time with 400 comparisons,
    59% with 1,180, 83% with 2,000 and 98% with 4,000. A rule at twice its level is caught 84%
    of the time with 400.
  - Cost with fresh runs: 400 comparisons × 2 arms × 10 seeds = 8,000 trials. At the measured
    123 s per trial plus 10% when packed four to a node (D-024), that is about 75 node-hours
    of <gpu-allocation>. The pass's 67 assumed 2 minutes per trial.

**Context and options.**
- *The problem.* The boundary test is the one direct check that the acceptance rule's promised
  false-acceptance rate is real for this problem's noise. "Boundary" means the challenger is
  better by exactly the smallest improvement that counts (delta), the case where the rule
  should accept at exactly its stated rate. Four things are unsettled:
  1. *Size and pass band.* 400 comparisons give a standard error of about one point, so "within
     one point" fails a perfect rule about a quarter to a third of the time, and still misses a
     rule that is 40% too lenient most of the time.
  2. *Which rate.* The level falls with each candidate (3.04% for the first at alpha = 0.05,
     0.08% for the sixth). The test can only measure the first candidate's level; later levels
     are far too small for any affordable count (at the 20th candidate, 400 comparisons expect
     0.03 acceptances).
  3. *Degenerate copy.* If the "copy" is the same runs with scores shifted, every paired
     difference is exactly −delta, the spread is zero, and the result depends only on how
     ties are broken. The copy must be an independent re-run of the baseline with its scores
     multiplied by e^(−delta), since delta is in log units. This point has one sensible answer
     and needs no decision.
  4. *Cost.* Fresh runs cost about 75 node-hours, more than Q-PLAN-5's suggested 50 node-hours
     for all of Phase 1 (C-40).
- *Why it matters.* As worded, graduation could fail a good rule or pass a lenient one by
  chance, and the run could use up the test's whole compute ceiling.
- *Options.*
  - (a) **Pool and resample** (the pass's recommendation). Run about 200 baseline seeds once
    (about 2 node-hours at the measured trial time) and draw thousands of comparisons by
    picking disjoint seed sets from that pool. Test at the first candidate's level, pass if
    that level lies inside the 95% Clopper–Pearson interval (an exact binomial confidence
    interval). Cheap and large. The comparisons share seeds, so they are correlated and the
    binomial interval is somewhat too narrow; this must be stated in the graduation report.
  - (b) **Fresh runs, larger count.** About 1,200 to 2,000 independent comparisons at the
    first candidate's level. Statistically clean, but roughly 225 to 375 node-hours by the
    arithmetic above. Probably too expensive for a test problem.
  - (c) **Keep 400 fresh comparisons**, but replace "about one point" with the Clopper–Pearson
    interval. About 75 node-hours, and it catches only gross miscalibration (twice the level),
    not the 1.3 to 1.8 times found in Q-STAT-1.
  - In every option, later candidates' levels are checked by simulation from the measured
    noise, not with trials.
- *Recommendation.* (a), with point 3 fixed as described. It is the only option that checks
  the calibration problem of Q-STAT-1 at an affordable cost. This is my judgment; whether the
  correlation from reuse matters at this size was not measured.
- *Built meanwhile.* Nothing. The decision is also tied to Q-STAT-1: if the bootstrap is kept,
  a test able to detect a 1.4-fold excess matters more.

**Confidence.** High for the binomial numbers (recomputed). The 75 node-hour cost assumes the
baseline trial time of D-024 and four trials per node; I am unsure how much the reuse in option
(a) understates the uncertainty.

### C-35. How lab files are flushed to disk

**Status:** Settled.

**Evidence.** Spec Section 9 "Write rules (C-35, adopted)" (line 1873 onward): temporary file
in the same folder, flush, `fsync`, `os.replace`, `fsync` of the folder; append-only JSON Lines
with a sequence number and `fsync` per line; acknowledgement only after the record is on disk.
One function, `trial.write_durable` (`autoresearch/trial.py:102-122`), used by records,
sessions, the lock record, pings, scoring and the trial supervisor. D-029: the S16 site test
kills `serve` after each cold-start step and checks the next start. D-032: home is GPFS (hard
links and `flock` work), scratch is Lustre.

**What remains.** Nothing for this item. (The notebook's half-made-commit rule departs from
Plan L800 for a stated reason; spec line 1879.)

**Confidence.** High.

### C-36. NERSC's written rules forbid unsupervised agents, and its page recommends manual mode

**Status:** Can be settled now: record the owner's existing decision in the build log.

**Evidence.**
- NERSC today, unchanged since the site report: "Models must not be permitted to operate
  unsupervised" (<https://docs.nersc.gov/development/coding-agents/>), and "We recommend using
  the default `Manual` permission mode on NERSC systems and reviewing Claude Code's proposed
  actions" (<https://docs.nersc.gov/development/coding-agents/claude-code/>). The Claude Code
  page now also describes auto mode ("a background classifier reviewing actions before they
  run") but still recommends Manual. Both pages read 13 Dec 2026.
- The owner's decision is in the plan: "Supervision on the clusters: You supervise the agents
  yourself, through the console and a terminal. The plan does not wait for an answer from the
  centers" and "Agents run in auto mode" (Plan L63-64), and "You decided on 13 Dec 2026 to
  supervise the agents yourself" (Plan L730).
- Built: agents start with `--permission-mode=auto` (`autoresearch/agent.py:450`), and
  `agents.permission_mode` refuses other values (spec line 430).
- Not recorded: no build-log entry mentions NERSC's rule or the decision to proceed (search of
  `docs/notes/decisions/log.md` for "unsupervised" and "supervise" finds nothing relevant).

**Proposed change.** Add a log entry, for example: "D-0nn. The lab runs against NERSC's written
advice, by the owner's decision. NERSC states that models must not operate unsupervised and
recommends Claude Code's Manual permission mode (pages read 13 Dec 2026). The owner decided on
13 Dec 2026 to supervise the agents himself through the console and a terminal, and to run
agents in auto mode inside containers, without waiting for NERSC (Plan L63-64, L730). Unattended
runs (S2, S9, S5) still need his go-ahead (Q-PLAN-5 item 1). *Reverse if:* NERSC answers that
this setup is not allowed."

**What remains for the owner.** Nothing new: Q-PLAN-5 item 1 (go-ahead for unattended runs)
and the choice of whether to send the site report's help-desk question already cover it.

**Confidence.** High on the quotes and the missing log entry.

### C-37. `lab.yaml` is per project, but the private repository is per lab instance

**Status:** Settled.

**Evidence.** Spec line 340: "The site file `<pa>/private/sites/<site>.yaml` holds center facts
shared by every instance at that site (C-37). `<pa>/private/<lab>/lab.yaml` holds everything
about one instance. No key appears in both." Spec line 134 places the site file. The code
loads `lab.yaml` and the site file it names (`autoresearch/lab_manager.py:169`).

**What remains.** Until the configuration package exists, two partial models read the site
file: `lab_manager.SiteYaml` (`lab_manager.py:161`, with its own default `slurm_rate`) and
`submission.SiteSettings` (`submission.py:250`). The code marks this as a HOOK for the
configuration package. It is not an inconsistency of the plan, but it is two places that
describe one file, and they should be merged when that package is written.

**Confidence.** High.

### C-38. The Lab setup checklist tab is missing

**Status:** Settled.

**Evidence.** Q-PLAN-1 answered: "The acceptance-rule guide and the lab setup checklist are now
in `resources/`" (D-011). The file `resources/lab_setup_checklist.md` exists and I read its
Step A3.

**Confidence.** High.

### C-39. The Frontier site report is missing

**Status:** Needs the owner, as an input, not a decision; not needed before Phase 7.

**Evidence.** D-011: "The Frontier site report is still missing and must arrive before Phase 7."
`resources/` holds no Frontier report. The build order says "Frontier is Phase 7 and is not
built before then" (`docs/notes/plans/build_order.md` line 118).

**Context.** Frontier is the second site (Oak Ridge). Its report fixes the container
(Apptainer) flags and the facts that plan items P2, P5, P6, P8 and P9 cite. Without it, those
parts of the plan are unchecked. Nothing in Phases 1 to 6 depends on it. The owner either
supplies the report or runs the Frontier site test before Phase 7; there is no option to choose
between. No open question asks for it; I suggest adding it to Q-PLAN-5's list so it is not
forgotten.

**Confidence.** High.

### C-40. The test problem's compute ceiling has not been given

**Status:** Needs the owner.

**Evidence.** Spec line 448: `budget.project.<site>` is "the test's ceiling from the owner (C-40;
start refused while null)"; the example `lab.yaml` keeps `project: {perlmutter: null}` (line
628). Q-PLAN-5 item 4 asks for it, unanswered. The other half of C-40, the lab's share of the
job cap, is settled: 2 jobs per student and 4 in total during the build (Q-ENV-2, Q-ENV-3;
D-014, D-020).

**Context and options.**
- *The problem.* The test lab needs a total budget in GPU node-hours of <gpu-allocation> for the
  whole test (Plan L87, L1325). The stand-in professor sets the graduation budget inside it.
  The lab refuses to start while it is unset.
- *A scale for the number.* A baseline trial takes 123 s on one A100, about 10% more when four
  share a node (D-024), so one node-hour is about 100 baseline trials. Fourier-feature trials
  take about 200 s. The graduation boundary test alone costs about 75 node-hours with fresh runs
  or about 2 with pooled runs (C-34).
- *Options.* Q-PLAN-5 suggests 50 node-hours for Phase 1, revised after the first measurements.
  The alternative is to set the number for the whole test now, including graduation's three
  discovery runs and the boundary test.
- *Recommendation.* Answer Q-PLAN-5 item 4 with a Phase 1 number now (50 is the lead agent's
  guess, not a measurement), and set the graduation total after C-34 is decided, because the
  boundary test's design changes the total by a factor of about 30.
- *Built meanwhile.* The budget code is built and refuses to start without the number.

**Confidence.** High on the facts; the 50 node-hours is a guess by the lead agent, as
Q-PLAN-5 says.

### C-41. Credentials and endpoints

**Status:** Needs the owner (supply them); where they are kept is settled.

**Evidence.**
- Storage is settled: `private/<lab>/secrets/`, git-ignored, mode 0700, read only by `serve`
  (spec line 130, which cites C-41). The env file given to an agent container holds only
  `CLAUDE_CODE_OAUTH_TOKEN` and `THE_LAB_PASSWORD` (spec line 256).
- Not supplied: `projects/autoresearch/private/` holds only `test-lab/`, with no `secrets/`
  folder, and no `private/secrets/claude_token` exists (listed 13 Dec 2026). `docs/notes/github/todo.md`
  still lists the Claude token as to do.
- `/usr/sbin/sendmail` exists on the login node, so the specified email route (spec line 369)
  has a program to call. Whether mail from a login node reaches an outside inbox was not tested.

**Context and options.** Each credential is needed at a different phase, and each is already
asked in an open question:

| Credential | Needed by | Open question | Recommendation already on file |
| --- | --- | --- | --- |
| Claude token (`claude setup-token`, valid one year) | First agent turn (S12), so before Phase 1 | Q-SEC-1 | Make it and approve one supervised test; consider a separate Claude seat for agents before real projects, because the token is the one secret inside a container with internet access |
| Slack webhook and email address | Pings, Phase 1 | Q-PLAN-5 item 3, Q-PING-1 | Phase 1 uses only the file inbox |
| GitHub account and token | Pull requests, Phase 2 | Q-PLAN-5 item 2, C-32 | Machine account, fine-grained token, `main` protected |
| Weights & Biases entity and key | Uploads, Phase 2 | none | `wandb: null` in Phase 1 (spec line 542); ask before Phase 2 |

The only real choice here is Q-SEC-1's separate seat; the rest are inputs. Nothing new needs
to be asked except, before Phase 2, the W&B entity and key.

**Confidence.** High that none is supplied (checked the folder). I did not test email delivery.

---

### Confidence

**Sure of.**
- The status of every item rests on text I read in the spec, the build log, the open and
  answered questions and the code, with the line numbers given. For C-24, C-25, C-29, C-33,
  C-35, C-36 and C-37 I also read the code that implements the rule.
- The quotes from NERSC, Claude Code and GitHub documentation, all read on 13 Dec 2026.
- The login-node checks (`bwrap`, `socat`, `sendmail` present; no `private/secrets/`).
- The binomial figures in C-34, recomputed with SciPy 1.18.1.

**Unsure of.**
- C-24: whether NERSC counts in-job `srun` steps; only a help-desk answer settles it.
- C-30: whether Claude Code's sandbox can run inside the agent container with its current
  flags; untested, and I started no container.
- C-32: how GitHub rulesets with a bypass list behave on a personal repository.
- C-34: how much reusing pooled seeds understates the uncertainty in option (a), and the 75
  node-hour estimate, which assumes the measured baseline trial time and four trials per node.
- "Settled in the specification" for C-26, C-27 and C-31 means specified, not built: those
  roles and tools are Phase 2. All "settled" items still depend on the owner approving the
  specification (Q-SPEC-1).

**Ideas that are mine, not from a source.** The allowlisting-proxy route for limiting agents'
network (C-30); the inference that NERSC's "Task Packing" advice implies in-job steps are
acceptable (C-24); the options and recommendation in C-32; the detection-power figures in C-34.

## Consistency-pass status, items C-42 to C-72 (the minor items)

Checked on 13 Dec 2026 (Pacific time) against:

- the stack top, worktree `questions-stat-plan` at `debc24d`;
- the branch `09b2-submission` at `9f5b17c`;
- the branch `14-lab-tools` at `6dc469a`;
- the plan `resources/build_plan.md`, which is unchanged since the pass (1,557 lines, modified 13 Dec 07:30).

"Spec" means `docs/notes/plans/interface_spec.md` (revision 5). "Plan Lnnn" means a line of the build plan. Section 11 of the spec ("Consistency-pass items this specification touches", lines 1980 to 2000) lists the items it adopted.

Most plan-wording items need no plan edit to build, because the spec has replaced the plan as the document the build follows. For those items I say whether the spec already carries the corrected rule. Where it does not, I give the one-line fix.

### Summary table

| Id | Short title | Status | One-line reason |
| --- | --- | --- | --- |
| C-42 | Decision dates one day ahead | Moot | The lab's decision log is not seeded from the plan, and the owner's own answers are dated 14 Dec as well. |
| C-43 | "No logins" and the token's schedule | Settled | Spec has `claude_token.created/lifetime_days/warn_days`, the expiry ping, and "treat the Claude token as uploadable". |
| C-44 | Console's first build omits the agents page | Settled | Spec Section 7 lists the Phase 1 pages, the Agents page among them. |
| C-45 | Loop caps disagree | Needs the owner | The two-extension cap is still marked "needs the owner's assent". Key-finding threads also have no cap in the spec. |
| C-46 | Two lists have the wrong count | Can be settled now | This is a plan-only wording fix. |
| C-47 | Noise tool "spread used in equation (1)" | Settled | Spec Section 11 adopts the corrected wording. |
| C-48 | Units of the key-finding threshold | Settled | Spec `acceptance.key_finding_se_multiple` defines it as recommended. |
| C-49 | 14.6% is a bound | Can be settled now | This is a plan-only wording fix, and I recomputed the numbers. |
| C-50 | 45% assumes independence | Can be settled now | This is a plan-only wording fix. I recomputed the numbers, and the acceptance guide already gives this caveat. |
| C-51 | Ablations with one student | Settled | Spec Section 11: with one student, a fresh agent runs the ablations. |
| C-52 | Resume or replace a sent-back student | Settled | Spec Section 3.2: a `sent_back_by_professor` mark resumes the same student. |
| C-53 | Notebook per project or per instance, and which remote | Needs the owner (not urgent) | Per instance is settled. The off-site remote for the notebook and library is not, and it belongs with Q-BACKUP-1. |
| C-54 | screen mangles podman-hpc | Settled | The spec says tmux only, and the code uses tmux only. |
| C-55 | Reaching a named login node from outside | Needs the owner (a test, not a choice) | Only a test from the laptop settles it. The spec lists it as open. |
| C-56 | Testing profile lists four roles | Settled | Spec lists six roles, and a profile missing one is refused. |
| C-57 | Poll intervals | Settled | The query-rate arithmetic was redone on shared scheduler queries (Patch 3). Only the plan's line is stale. |
| C-58 | Node counts for a 10+10 comparison | Needs the owner | New conflict: as built, a candidate is 6 jobs, but the spec reserves 2 and the build cap is 4. |
| C-59 | Console "changes the student count" | Settled | Spec: the console shows the count and does not set it. |
| C-60 | "Section 17" does not exist | Moot | The plan's own rule makes the site-test subsection win wherever another section disagrees. |
| C-61 | "S11 to S16" leaves out S10 | Can be settled now | This is a plan-only wording fix. |
| C-62 | "The compaction test" is undefined | Can be settled now | The hook is specified and built, but no proof observes it in a real session. One added row clause fixes that. |
| C-63 | Meetings per student and invitees | Settled | Spec Section 10 item 3 and the `call_meeting` row. |
| C-64 | Away-mode numbers | Settled | Spec `away.*` settings and Section 10 item 4. |
| C-65 | Citation-check tool | Settled | Spec Section 10 item 6 and the `library_verify` row. |
| C-66 | Meeting-request file naming | Settled | Spec Section 10 item 8 adopts a variant that uses one folder. |
| C-67 | Bundle of unnamed settings | Settled, with two small gaps | Seven of the nine have names and defaults. When the day clock starts is stated only in the 09b2 design page, and "priorities" is undefined. |
| C-68 | Change history tab missing | Moot | It is not needed to build, and the owner declared the inputs complete (D-011). |
| C-69 | Review ids and architecture diagram missing | Moot | Spec Section 1 carries the architecture as tables, and the review ids are labels only. |
| C-70 | 30 GiB, not 30 GB | Settled | The spec and the code use GiB. |
| C-71 | How Claude Code reads the token | Settled, with one wording gap | The token goes in as `CLAUDE_CODE_OAUTH_TOKEN` through an env file. The S19 wording was not adjusted. |
| C-72 | `bash -lc` rebuilds PATH | Settled | Spec: job scripts call programs by absolute path, and host Python runs as `job_python -I`. |

**Counts:**

- Settled: 18.
- Can be settled now: 5.
- Moot: 4.
- Needs the owner: 4. These are C-45, C-53, C-55 and C-58; C-55 is a test, not a decision.

---

### C-42 · The decision dates are one day ahead of the plan's own date

- **Status:** Moot.
- **Evidence:**
  - The lab's runtime decision log (`notebook/decisions.jsonl`, spec lines 962 to 979) records only decisions made while the lab runs. Nothing seeds it from the plan's "Decisions already made" table.
  - The build log (`docs/notes/decisions/log.md`) cites the plan by line, not by the plan's dates.
  - The pass's premise was "today is 13 Dec on this machine". That is true in Pacific time but not in UTC. As I write, the machine reads 13 Dec 20:14 PST, which is 14 Dec 04:14 UTC.
  - The owner's own answers are recorded as "Answered 2026-12-14" (`answered.md`, lines 28 and 48). The date the plan uses is therefore the date the owner works in.
- **What remains:** Nothing for the build. One oddity, which is my observation only: the plan file was saved at 07:30 PST on 13 Dec, which was still 13 Dec in UTC, yet it cites decisions "on 14 Dec". It does not affect anything that is built.
- **Confidence:** High that nothing in the lab depends on these dates. I do not know why the plan says 14 Dec.

### C-43 · "Agents hold no logins", the token file, and the token's expiry

- **Status:** Settled. Only the token's existence and its first test remain provisional, under Q-SEC-1, which is a separate question.
- **Evidence:**
  - The `claude_token.created`, `.lifetime_days` and `.warn_days` settings have defaults of none, 365 and 30. The spec says "Expiry computed from the creation date (C-43)" (spec line 540, with the example at line 675).
  - The ping `claude_token.expiring` goes to the owner (spec line 1723). It is registered in code at `autoresearch/pings.py:77`.
  - The token enters the container only through a mode-600 env file, and the spec says "Plan L625: treat the Claude token as uploadable" (spec line 208). The plan's claim "a file that only Claude Code reads" is therefore no longer used. Spec line 208 also says "Rotating either token needs a container restart".
- **What remains:**
  - The expiry check is specified but not yet built. `claude_token.created` is not read by any code on the three branches; I searched `git grep` for `lifetime_days`.
  - Plan L14 still says "They hold no logins". If the plan is ever revised, the one-line fix is "They hold no lab logins; each holds the shared Claude token."
- **Confidence:** High.

### C-44 · The console's first build omits the agent page

- **Status:** Settled.
- **Evidence:**
  - Spec Section 7, "Pages in Phase 1 (C-44 …)", at line 1635, lists the Needs-you, Agents, Leaderboard and Digest pages and a message box.
  - The Phase 1 row at spec line 1240 lists the "Needs you", agents, leaderboard and digest pages.
  - Spec Section 11 records "C-44 · Adopted, with the Phase 1 pages specified".
- **What remains:** Nothing in the spec. The console is not yet built, and that is build work, not an open rule.
- **Confidence:** High.

### C-45 · The loop caps disagree in detail

- **Status:** Needs the owner. This is a one-word assent, plus one gap that can be fixed without him.
- **Evidence:**
  - The spec carries `rounds.per_request` = 4, `rounds.max_extensions` = 2 and `rounds.meeting_max` = 3 "counting the first" (spec lines 511 to 513 and 679).
  - The row for `max_extensions` says "needs the owner's assent (C-45)".
  - The `reply_request` row (spec line 1352) implements the cap: "an extension adds `per_request` rounds, ≤ `max_extensions`, then the item goes to the digest".
  - Key-finding threads have no round cap in the spec. The `ask_finding_author` and `answer_finding_question` rows (spec lines 1338 and 1339) cap only the number of questions (`questions_per_finding` = 2), not rounds. They also say nothing about the author extending.
- **Context and options:**
  - **The problem.** The owner decided (Plan L75): "Four rounds per request, which the postdoc can extend if it judges it worthwhile." He set no upper limit. The plan then added "up to two extensions" as a **Proposed** detail (Plan L402), and the spec adopted it.
  - **An example of when it bites.** A student and the postdoc disagree about a method. After 4 + 4 + 4 = 12 rounds, the postdoc cannot extend again, and the request goes to the owner's digest as one line. The postdoc's last answer stands.
  - **Why it matters.** Without a ceiling, two agent sessions can keep replying to each other and spend tokens unprompted (Plan L372). With the ceiling, the owner sees long disputes in the digest instead of their never ending.
  - **Option (a): two extensions, as specified.** A long exchange is always cut off and surfaced to the owner.
  - **Option (b): no maximum, as the owner's original decision says.** The postdoc alone decides how long a dispute runs, and the only bound is the token budget.
  - **Recommendation:** (a). It changes no outcome, because the request still closes with the postdoc's answer, and it guarantees that the owner sees disputes that run long.
  - **Fix that needs no owner.** Add to the `answer_finding_question` row: "From Phase 2: round cap `rounds.per_request` per question, where a round is one question and its answer. The author may extend it with a one-line reason, at most `rounds.max_extensions` times. After that either side calls a meeting (Plan L372)."
- **Built provisionally:** Nothing yet. The round cap is Phase 3 (`14-lab-tools/docs/notes/plans/wp14_part2.md`, item 7).
- **Confidence:** High that the spec flags this as needing assent. Medium that the key-finding cap was simply missed rather than deliberately dropped; I found no ruling either way.

### C-46 · Two lists have the wrong count

- **Status:** Can be settled now. This is a plan-only wording fix.
- **Evidence:**
  - Plan L150 reads "Three further points:" and is followed by four bullets (L152 to L155).
  - Plan L288 reads "Four rules limit the damage" and is followed by five bullets (L290 to L294).
  - The spec does not restate either count, and nothing built depends on them.
- **Proposed change:** In the plan, replace "Three further points:" with "Four further points:" at L150, and "Four rules limit the damage" with "Five rules limit the damage" at L288.
- **Confidence:** High.

### C-47 · The noise tool stores "the spread used in equation (1)"

- **Status:** Settled.
- **Evidence:**
  - Spec Section 11 (lines 1983 and 1984) adopts C-47 with the corrected text: "the noise tool stores the per-seed standard deviation of the log score per case and overall".
  - That quantity is what C-48's threshold needs: the standard error of the difference of two k-seed means is σ·√(2/k).
- **What remains:** The noise tool is not built. When it is, its output record should be defined in the spec's record tables, because today the rule lives only in the Section 11 sentence.
- **Confidence:** High.

### C-48 · The units of the automatic key-finding threshold

- **Status:** Settled.
- **Evidence:**
  - `acceptance.key_finding_se_multiple` = 2 (spec line 471) defines the margin as "max(delta, this × standard error of the difference of two k-seed means, log units) (C-48)". This is the pass's recommendation word for word.
  - It is in the test-lab example at spec line 644, marked "from phase 2".
- **Confidence:** High.

### C-49 · The 14.6% figure is a bound

- **Status:** Can be settled now. This is a plan-only wording fix.
- **Evidence:**
  - I recomputed both figures (SciPy, in the consistency venv). The bound is α·H₁₀ = 0.05 × 2.929 = 0.1464, where H₁₀ = 1 + 1/2 + … + 1/10. The exact rate for independent tests is 1 − ∏ᵢ(1 − α/i) = 0.1379.
  - The spec and the built rule do not use this figure. `autoresearch/acceptance.py` implements the α·6/(π²i²) spending of Plan L256, which this item does not dispute.
- **Proposed change:** At Plan L256 (and in the repetitions at L1452 and L1496), replace "this lets the total rate grow without limit: 14.6% after 10 candidates at alpha = 5%" with "this lets the bound on the total rate grow without limit: 14.6% after 10 candidates at alpha = 5% (13.8% exactly if the tests are independent)".
- **Confidence:** High.

### C-50 · "45% against one frozen best" is the figure for independent comparisons

- **Status:** Can be settled now. This is a plan-only wording fix.
- **Evidence:**
  - I recomputed the figures:
    - P(t₄ > 2) = 0.0581.
    - 1 − (1 − 0.0581)¹⁰ = 0.450 when the comparisons are independent.
    - P(t₄ > √2) = 0.115, which applies if the margin meant 2 standard errors of one mean.
    - A Monte Carlo run with 200,000 repetitions (3 seeds per side, ten challengers against one shared best, Welch statistic above 2) gives 27.2% for at least one false win. The pass reported 27.3%.
  - The acceptance rule guide, added after the pass, already says this. Its line 45 reads: "This treats the comparisons as independent. Against one frozen best they are correlated, so read it as a rough figure."
  - The built rule does not use a "2 standard errors" margin.
- **Proposed change:** At Plan L250, replace the last sentence with: "Ten candidates have about a 45% chance of at least one false win if each is compared with a fresh measurement of the best, and about 27% against one frozen measurement." In the sentence before it, write "a margin of 2 standard errors of the difference".
- **Confidence:** High for the arithmetic. The Monte Carlo figure carries about ±0.1 point of sampling error.

### C-51 · Ablations need "a different student", but the student count may be 1

- **Status:** Settled.
- **Evidence:** Spec Section 11 (lines 1984 and 1985) adopts "C-51 (with one student a fresh agent runs the ablations)".
- **What remains:** The rule lives only in that Section 11 sentence. The ablation stage (Plan "Stage 4") is not specified in the tool tables yet. When it is, the spec should say which role the fresh agent has; I suggest a fresh student generation on the same slot. It should also say whether that agent counts against `students.count` and login-node admission. Plan L301 itself marks the "different student" rule as **Proposed**.
- **Confidence:** High that the rule is adopted. Its details are not yet specified.

### C-52 · Resume or replace a student whose report is sent back

- **Status:** Settled.
- **Evidence:**
  - Spec Section 3.2 (lines 777 and 778) says: "A `sent_back_by_professor` mark resumes the same student (C-52)."
  - Spec Section 11 repeats it.
  - The `replace` command is limited to students (spec Decisions item 33, line 2183; Q-SESS-1), which is consistent with this rule.
- **Confidence:** High.

### C-53 · Notebook and library: per project or per instance, and which remote

- **Status:** Needs the owner, but not urgently. The per-instance part is settled.
- **Evidence:**
  - Spec line 135 makes the notebook "one per instance (C-53)" at `<pa>/notebooks/<lab>/`.
  - Spec line 136 makes the library `<pa>/library/`, "shared by all projects" at a site.
  - No remote for either is named anywhere in the spec (I searched for "remote", "push" and "laptop").
  - Frontier is not in the spec, and its site report "must arrive before Phase 7" (D-011).
- **Context and options:**
  - **The problem.** The notebook and the library are git repositories that live only in the owner's Perlmutter home. The plan proposed that both sites push them to "one remote" (Plan L859, **Proposed**) but never said where that remote is. The private repository's rule is "Never pushed to the internet. Your laptop is the backup and the hub" (Plan L1034).
  - **When it bites.**
    - If the Perlmutter home is lost or corrupted, every lab record goes with it: idea cards, findings, reports and the decision log. Q-BACKUP-1 raises the same risk for the nightly backups.
    - When Frontier is added, a library shared by two sites needs one place where both meet.
  - **Option (a): the laptop as hub over SSH, as for the private repository.** Nothing goes to the internet. The owner must pull regularly, and a library edited at two sites needs merging on the laptop.
  - **Option (b): a private GitHub repository.** It is automatic and off-site. But the notebook holds agent-written text and the decision log, so the plan's "nothing through GitHub" rule would need an exception.
  - **Option (c): no remote during the build.**
  - **Recommendation:** (c) during the build, then (a) before the first real project. Decide it together with Q-BACKUP-1, because both are "what leaves Perlmutter, and where it goes".
- **Built provisionally:** Per-instance notebooks with no remote.
- **Confidence:** High on what the spec says. The recommendation is my judgment.

### C-54 · screen mangles podman-hpc commands

- **Status:** Settled.
- **Evidence:**
  - Spec line 113: "tmux only, never screen (C-54)".
  - `autoresearch/sessions.py` drives tmux (`run_tmux`, line 248), and no code on the stack top mentions screen.
- **Confidence:** High.

### C-55 · Reaching a named login node from outside NERSC was not verified

- **Status:** Needs the owner. It needs a two-minute test from his laptop, not a decision.
- **Evidence:**
  - Spec Section 12 (line 2012) still lists it as open: "Whether SSH forwarding of a Unix socket works from the laptop through a jump host (C-55)".
  - The console is reached with `ssh -L 8765:<sockets>/console.sock <login node>` (spec line 1631), and that must be the node where `serve` runs.
  - The Perlmutter report confirms only `ssh <login-node>` from another login node (PM report, T2a and T2b).
  - NERSC's connection page (https://docs.nersc.gov/connect/, read 13 Dec 2026) names only `perlmutter.nersc.gov` behind a load balancer ("New connections will be assigned a random node"). It does not say whether individual login nodes accept connections from outside.
  - I could not test from here. Public DNS resolvers are unreachable from the login node, and the sshd configuration is root-only, so I could not read whether Unix-socket forwarding is allowed.
- **Context and options:**
  - **The problem.** The postdoc's tmux session, the console socket and the lab live on one login node. A new SSH connection usually lands on a different node.
  - **When it bites.** The first time the owner opens the console or attaches to the postdoc from VS Code (proof S10).
  - **The test.** Put this in the laptop's `~/.ssh/config`: a `Host` entry for the lab node with `HostName <login-node>` and `ProxyJump perlmutter.nersc.gov`. Then run `autoresearch status` on Perlmutter to get the forwarding command, run that command from the laptop, and open `http://localhost:8765`.
    - If it works, write it into `docs/sites/perlmutter.qmd` Section 4 and S10.
    - If it fails, a fallback is a two-hop forward, from the laptop to any login node and from there to the lab node. This fallback is my suggestion and is untested.
- **Built provisionally:** `autoresearch status` prints the forwarding command (spec line 1631).
- **Confidence:** Medium. A jump through `perlmutter.nersc.gov` is standard OpenSSH and should work, because login-to-login SSH works. That is reasoning, not a test.

### C-56 · The testing profile lists only four roles

- **Status:** Settled.
- **Evidence:**
  - Spec line 434 names the roles `postdoc`, `student`, `skeptic`, `reviewer`, `investigator` and `stand_in` (C-56) and says "a profile missing a role is refused".
  - The test-lab example gives `investigator` Sonnet at low effort and `stand_in` Sonnet at medium effort (spec lines 618 and 619), as recommended.
- **Confidence:** High.

### C-57 · Inconsistent poll intervals

- **Status:** Settled. The rule and the arithmetic are settled; only the plan's own line is stale.
- **Evidence:**
  - `docs/design/the_lab_api.qmd` (lines 75 to 92, "Patch 3: shared scheduler queries") states the upstream cadence correctly: "one `squeue -j` … and one `sacct` per job every 30 seconds (`slurm.py:952-1039`)".
  - Patch 3 then makes all pollers share one `squeue --me` and one `sacct`, each reused for `query_interval` = 180 s.
  - Spec Section 4.2 recomputes the query rate on that basis (worst 300 s window, `THE_LAB_SLURM_RATE` = 10/300). The per-job poll cadence therefore no longer drives the query rate.
- **What remains:** The optional plan fix. Plan L865 would read: "the_lab.api starts one poller per job (every 30 s while it runs, 5 s while it finishes, 15 to 60 s after an error; Verified in source); the patched executor answers them all from one shared `squeue` and `sacct` per `query_interval`."
- **Confidence:** High.

### C-58 · The node counts for a 10-plus-10 seed comparison

- **Status:** Needs the owner. This is a new conflict between the spec, the built code and the build's job cap.
- **Evidence:**
  - Spec Section 11 says: "C-58 · The challenger and the current best run as two experiments submitted together; one lab-written two-commit job is left for Phase 2."
  - Rule 6 (spec lines 1091 to 1098) and the `nominate_candidate` row (spec line 1302) reserve "the two job slots" of a candidate.
  - The built code does not make two jobs:
    - `Submission.lanes` splits seeds "into batches of at most `gpus_per_node` (one batch is one job on one node, Sec. 4.1)" (`09b2-submission/autoresearch/submission.py:934-964`).
    - `nominate_candidate` calls `add_batch("full_eval", …, seeds=list(range(k)))` once per arm (`14-lab-tools/autoresearch/trial_tools.py:359`).
    - With the test lab's `acceptance.seeds` = 10 and `gpus_per_node` = 4 (spec lines 641 and 553), each arm is 3 jobs (4 + 4 + 2 trials). A candidate is therefore **6 jobs**.
  - The build cap is `jobs.total_max` = 4, lab jobs included (spec line 429; D-020, from the owner's Q-ENV-2 answer).
  - `Submission.reserve(owner, jobs, …)` holds a candidate's batches "until all of them exist and every slot is free" (`09b2-submission/docs/design/submission.qmd` Section 10). Nothing calls it yet; it is marked EXTENSION.
  - I found no issue or plan note that records this mismatch. `wp9b_part2.md` item 3 still says "two job slots".
- **Context and options:**
  - **The problem.** The spec assumes a candidate's two arms are two jobs, but packing makes them six single-node jobs.
    - If `nominate_candidate` reserves 6 slots under a cap of 4, the reservation can never fill, and the candidate waits forever.
    - If it reserves 2, the other 4 jobs queue first come, first served. The arms then finish in waves, and while they run no student job can start.
  - **Accounting.** The charge is unaffected. Each 2-trial batch goes to the shared QOS at half a node, so a candidate costs 2.5 + 2.5 = 5 node-equivalents of walltime, which matches the plan's "5 Perlmutter nodes". The job count is what breaks.
  - **When it bites.** The first nomination in the test lab (Phase 1, package 14 part 2, when `reserve` is wired).
  - **Why it matters.** A candidate that never runs stalls the test problem. Waves stretch a candidate's wall time and keep students idle. Rule 6's purpose, that no wait an agent sees should depend on how long a hidden run took (spec Section 3.4), assumes the arms start together.
  - **Option (a): set `acceptance.seeds` to 8 during the build.** Each arm is then 2 full jobs, so a candidate is exactly 4 jobs, the whole cap. It starts together, and students wait for the length of one evaluation. The cost is lower power: 8 seeds instead of 10, and the Welch test's degrees of freedom fall from 18 to 14.
  - **Option (b): reserve `ceil(k / gpus_per_node)` jobs per arm, and run in waves when that exceeds `jobs.total_max`.** This keeps k = 10 but weakens rule 6's timing guarantee and blocks students longer.
  - **Option (c): let lab-launched candidate jobs go past the cap.** This breaks the owner's 4-job limit (D-011), so it is not recommended.
  - **Option (d): one multi-node job per arm, with up to 4 trials per node across 3 nodes.** A candidate is then 2 jobs, as the spec assumes. This is the plan's lab-written job, which the spec deferred to Phase 2, and it is new code in the trial launcher.
  - **Recommendation (mine):** (a) for the build. In any case, fix the spec's rule 6 to say "`ceil(k / gpus_per_node)` job slots per arm", and have `nominate_candidate` refuse with a clear error when that total exceeds `jobs.total_max`, so the stall cannot happen silently. Revisit (d) when the build cap is lifted.
- **Built provisionally:** Packing and `reserve` exist (09b2). `nominate_candidate` launches the arms but does not reserve yet (14).
- **Confidence:** High on the job arithmetic, which comes from the code and the spec's defaults. I have not run a nomination end to end. That the reservation would stall at 6 > 4 is my reading of `reserve`'s documented rule, not a test.

### C-59 · The console "changes the student count"

- **Status:** Settled.
- **Evidence:** Spec line 427 says `students.count`: "The console shows it and does not set it (C-59)". `lab.yaml` is the one home, and a reload applies it.
- **Confidence:** High.

### C-60 · "Section 17" does not exist

- **Status:** Moot.
- **Evidence:**
  - The sentence at Plan L1178 ends: "If a sentence there still disagrees, this subsection is the current statement, and the coding agent reports the sentence." So for building, it does not matter which sections were updated: the site-test subsection wins.
  - The spec now carries the site facts with sources, in `docs/sites/perlmutter.qmd` and spec Sections 1 and 2.
  - The pass said section 17 "cannot be what is meant". That is not certain. Counting the plan's second-level headings, section 17 is "Confidence", and its NERSC row reads "The site tests of 13 Dec 2026 confirmed the main ones" (Plan L1500). That row looks updated for the site tests, so "Section 17" may be correct as written. This is my reading, not confirmed by the owner.
- **What remains:** Nothing for the build. No owner question is needed.
- **Confidence:** High that it is moot for the build. Which sections the author meant is unknown.

### C-61 · "Proofs S11 to S16 cover these" leaves out S10

- **Status:** Can be settled now. This is a plan-only wording fix.
- **Evidence:** Plan L1235 lists "… and proof S10. Proofs S11 to S16 below cover these." S10 is defined at Plan L1252, and the build order assigns proofs separately (`build_order.md`).
- **Proposed change:** In the plan, replace "Proofs S11 to S16 below cover these." with "Proofs S10 to S16 below cover these."
- **Confidence:** High.

### C-62 · "The compaction test" is named but not defined

- **Status:** Can be settled now.
- **Evidence:**
  - The mechanism is specified and built:
    - The `SessionStart` hook with source `compact` returns "the role summary and open key findings (Plan L778)" (spec line 1480).
    - The 14-lab-tools branch builds the text (`autoresearch/lab_view.py:254`).
    - The stack tests that the hook asks for it after a compaction (`tests/test_lab_manager.py:797`).
  - No proof observes it in a real session. Plan L1381 asks to "Observe each in a real session at the installed version (S13, S19 and the compaction test)". The build order's supervised agent row (`build_order.md` line 66) covers S12, S13 and S2 but not compaction.
- **Proposed change:** Append to the "agent (S12, S13, S2 short, resume)" row of `build_order.md` (line 66): "; after a forced `/compact`, the agent restates its role rules, receives the compaction text from the `SessionStart` hook, and calls `lab_state` (the plan's compaction test, Plan L1381)". It costs a few minutes in the same supervised session, which waits on Q-SEC-1.
- **Confidence:** High.

### C-63 · Meetings a student may call, and who may be invited

- **Status:** Settled.
- **Evidence:**
  - Spec Section 10, item 3 (line 1969).
  - The `allowances.meetings_per_student` = 2 setting (spec line 510).
  - The `call_meeting` row: "invitees limited to students on the problem; the postdoc is always invited; the skeptic joins for the critique (C-63)" (spec line 1356).
  - This is a Phase 3 feature and is not built.
- **Confidence:** High.

### C-64 · The numbers for away mode

- **Status:** Settled.
- **Evidence:** `away.max_students`, `away.pause_order` and `away.unseen_refinement_share` default to 1, `newest_first` and 0.1 (spec line 532, and Section 10 item 4 at line 1970). This is Phase 3.
- **What remains:** `away.unseen_refinement_share` scales a cap that is itself provisional under Q-PLAN-2 (C-03). If that cap changes, this number should be re-read.
- **Confidence:** High.

### C-65 · Which tool runs the citation check

- **Status:** Settled.
- **Evidence:** Spec Section 10 item 6 (line 1972) and the `library_verify` row (spec line 1377) specify a lab-side lookup in the arXiv API or the Crossref REST API, with results cached in the library (C-65). This is Phase 2.
- **Confidence:** High.

### C-66 · Folder and file naming for meeting requests

- **Status:** Settled, with a variant of the recommendation.
- **Evidence:**
  - Spec Section 10 item 8 (line 1974) sets `notebook/meetings/<YYYY-MM-DD>_M-<n>_<slug>.md`. It uses one folder instead of C-66's `requests/`, because the request file is the meeting's record, and frontmatter `professor: requested` marks it.
  - Spec Section 11 records "Naming adopted, one folder".
- **Confidence:** High.

### C-67 · A bundle of unnamed settings

- **Status:** Settled, with two small gaps that can be closed without the owner.
- **Evidence (each of the nine):**
  1. The batch interval is `communication.postdoc_batch_minutes` = 60 (spec line 519).
  2. The "turn" is `communication.objection_turns` = 2, where a turn is one firing of the postdoc's `Stop` hook (line 520).
  3. The key-finding deadline is `communication.key_finding_response_hours` = 24 (line 517).
  4. The no-progress ping is `lab_manager.no_progress_hours` = 6, where progress is "No trial, checkpoint, finding or report" (line 528).
  5. The digest time is `digest.time` = 07:00 in `America/Los_Angeles` (line 531).
  6. The professor's share is `budget.professor_share_cut` = 0.25 (line 453).
  7. The review budget is `budget.review` = 2 node-hours per problem (line 450).
  8. When a problem's calendar-day clock starts is **not in the spec**. The built code counts "days since the problem was opened" (`09b2-submission/docs/design/submission.qmd`, line 127).
  9. "Priorities" (Plan L1061, the Phase 4 Home page's "reorder priorities") is **not defined** anywhere.
- **Proposed change:**
  - (a) In the spec's `budget.problem.default` row (line 445), add: "`days` counts calendar days since the problem record was created (as built in 09b2)."
  - (b) Add to spec Section 12 under Console: "What 'priorities' on the Phase 4 Home page are (an order of directions or problems) and what reads them; Phase 4."
- **Confidence:** High.

### C-68 · The Change history tab is missing

- **Status:** Moot.
- **Evidence:**
  - The plan says this tab is for the professor and not needed to build (Plan L88 and L1426).
  - After Q-PLAN-1 the owner declared the build's inputs complete (D-011, `log.md` line 105). Only the Frontier report is still due, before Phase 7.
  - C-60, the one item it would have helped, is moot.
- **Confidence:** High.

### C-69 · The second review's item ids and simulation, and the architecture diagram, are missing

- **Status:** Moot.
- **Evidence:**
  - The spec carries the architecture in text: the components, owners and sockets in Section 1.1 (lines 105 onward), the layout in 1.2, and the containers in 1.3.
  - No diagram exists in `docs/`, and none is needed to build.
  - The review ids in the plan's P-table are labels only (Plan L32: the reviews are not needed).
  - The owner declared the inputs complete (D-011).
- **What remains:** Optional. A diagram for `docs/design/index.qmd` would help readers, but it is documentation, not a consistency issue.
- **Confidence:** High.

### C-70 · Login-node memory is 30 GiB, not 30 GB

- **Status:** Settled.
- **Evidence:**
  - Spec line 530 has `lab_manager.admission_min_free_gib` ("GiB per C-70"), with the cgroup `memory.max` read in bytes.
  - `autoresearch/control.py:723` and `:968` compare `free_memory_gib()` with it.
  - The measured value is 30 GiB (spec line 530; D-029).
- **Confidence:** High.

### C-71 · The Claude token file versus how Claude Code reads a token

- **Status:** Settled, with one wording gap.
- **Evidence:**
  - The token reaches Claude Code as the environment variable `CLAUDE_CODE_OAUTH_TOKEN`. It comes from a mode-600 env file that `serve` deletes once the container runs, and never as a `-e` flag, because `ps` shows command lines (spec line 208; `docs/design/agent_image.qmd` line 71).
  - The variable's name comes from the Claude Code CLI spike (`research/2026-12-13_spike_claude_cli.md`, lines 38 and 45).
  - It is to be proved by S12 item 6 (spec line 316), which waits on Q-SEC-1.
  - The pass's worry is therefore confirmed: an agent that prints its environment sees its own Claude token, and also its own proxy password `THE_LAB_PASSWORD`.
- **What remains:** The S19 wording. Neither the spec nor `build_order.md` (line 92, row 9g) adjusts S19's "shows nothing of the lab side". Proposed text for the 9g row: "S19's environment check passes when the agent sees only its own `CLAUDE_CODE_OAUTH_TOKEN` and its own `THE_LAB_PASSWORD`, and nothing of another agent or of the lab side."
- **Confidence:** High on the mechanism as specified. That the token works this way inside the container is unproven until S12.

### C-72 · `bash -lc` rebuilds PATH

- **Status:** Settled.
- **Evidence:**
  - `templates.<name>.entry` is "Command run in the trial container, programs by absolute path (C-72)" (spec line 411).
  - The job script uses "Programs by absolute path; any Python on the host runs as `job_python -I` (C-72; audit §2)" (spec line 1166).
  - The trial logic moved from shell to Python in WP5 (D-027).
- **Confidence:** High.

---

### Confidence

**Sure:**

- What the spec, the decision log and the question files say, quoted by line from the three branches named at the top.
- That the plan is unchanged since the pass.
- The arithmetic for C-49 and C-50, which I recomputed with NumPy and SciPy (the Monte Carlo figure carries about ±0.1 point).
- The job arithmetic of C-58, which follows directly from `Submission.lanes` and the spec's test-lab defaults (`acceptance.seeds` = 10, `gpus_per_node` = 4, `jobs.total_max` = 4).

**Fairly sure, from reasoning rather than test:**

- That C-58's reservation would stall rather than fall back. I read `reserve`'s rule; nothing calls it yet, so it has not run.
- That a ProxyJump through `perlmutter.nersc.gov` will reach a named login node (C-55).

**Not checked:**

- Anything from outside NERSC (C-55). Public DNS and the sshd configuration are not reachable from the login node.
- Whether any later branch beyond the three named changes these answers.
- Why the plan dates decisions 14 Dec (C-42). It does not matter for the build.

**Judgment calls that are mine:**

- C-53: no remote during the build, then the laptop.
- C-58: option (a), `acceptance.seeds` = 8 during the build.
- C-60: reading "Section 17" as possibly the Confidence section.
- C-67: the proposed spec text.
