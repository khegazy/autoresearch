---
kind: research
area: plan
status: record
opened: 2026-12-13
---
# Consistency pass on Build Plan v0.1

> Redacted for the public repository: allocation names, login-node names and job ids are
> replaced by `<gpu-allocation>`, `<cpu-allocation>`, `<login-node>` and `<job-id>`.


## Summary

This is the "first deliverable" that the plan's "Rules for the coding agent" section asks for (build_plan.md, line 1360). I read all 1,557 lines of the plan and all 184 lines of the Perlmutter site report. I recomputed every statistic named in the brief, and I spot-checked six claims against the_lab.api at the pinned commit 3641d23. Nothing was built and nothing was reconciled. Every resolution below is my recommendation and waits for the professor's answer.

**Inputs.** Only the plan and the Perlmutter report were available. Three of the "tabs for the coding agent" (Acceptance rule guide, Lab setup checklist, Change history) and the Frontier site report are missing (items C-05, C-38, C-39, C-68). Any disagreement inside those documents is therefore not covered.

**Section numbering.** The plan's headings carry no numbers. Counting its second-level headings gives 1 Summary, 2 Decisions already made, 3 Changes to your proposal, 4 Roles, 5 Units of work, 6 Research stages, 7 Communication, 8 Information tracking, 9 Architecture, 10 Runtime, compute sites and budgets, 11 Safeguards and approval gates, 12 Lab console, pings and digests, 13 Fit to the three first projects, 14 Build phases and acceptance tests, 15 Open questions and risks, 16 Lessons learned. The mapping holds: I checked every "Section N" reference, and each points at content that exists under that heading. The only exception is "Section 17" (line 1178, item C-60). Under this count, number 17 would be the plan's own "Confidence" heading, which cannot be what is meant.

**Counts.** There are 72 items in total.

| Category | Blocker | Significant | Minor | Total |
| --- | --- | --- | --- | --- |
| A. Contradiction | 2 | 14 | 7 | 23 |
| B. Open rule | 0 | 10 | 10 | 20 |
| C. Probable error | 0 | 2 | 4 | 6 |
| D. Stale text | 0 | 2 | 4 | 6 |
| E. Conflict with the site report or the environment | 2 | 4 | 4 | 10 |
| F. Missing input | 1 | 4 | 2 | 7 |
| **Total** | **5** | **36** | **31** | **72** |

Some items touch two categories. Each is counted once, under the category in its heading.

**The five most important items.**

1. **C-03. The refinement spending cap could halt the whole lab.** The plan defines "refinement" to include starting any new approach, so the 20% cap on unseen refinements may cover nearly every student trial. The plan also gives two different rules for when the cap resets.
2. **C-02. Job and account limits.** All lab instances, and the professor's own jobs, share one five-job limit for this user. All batch work must go to <gpu-allocation>, which accepts only GPU-node jobs. The plan's per-instance `max_jobs` setting cannot enforce either limit.
3. **C-04. The stand-in professor cannot reach the interfaces it must use.** The plan puts it in a container, but the console and the tmux session are on sockets that "no container mounts".
4. **C-26, C-13 and C-11. Hidden evaluation material leaks through the lab's own routes.** The skeptic and the investigator are given the scorer's files and the evaluator's code. A key finding's evidence field fills in "the cases". The leaderboard's order is computed from unrounded hidden scores. All of these are agents with full internet access.
5. **C-05, C-38 and C-39. Missing inputs.** The Acceptance rule guide, the Lab setup checklist and the Frontier site report are cited throughout the plan but were not provided. The acceptance-rule tool, the graduation boundary test and the stand-in's brief cannot be finished without the guide.

**Statistics.** The figures 5.8%, 14.6% and the claim that the alpha-spending levels sum to alpha are all correct. The "45% for 10 candidates against one frozen best" is not: it holds only if the 10 comparisons are independent, and with a shared frozen best my simulation gives 27% (C-50). The graduation boundary test with 400 comparisons would fail a perfectly calibrated rule about 30% of the time under its own "about one point" criterion (C-34). At the twentieth candidate the rule needs about 263,000 bootstrap resamples, and a three-seed Welch test there needs t > 14 to accept (C-14). The derivations are in the Appendix.

## Method

1. I read the plan (lines 1 to 1557) and the Perlmutter report (lines 1 to 184) in full.
2. I listed every cross-reference to a section, test (T1 to T9), proof (S1 to S19) and problem (P1 to P18), and checked that each target exists.
3. I recomputed the statistics with NumPy 2.5.5 and SciPy 1.18.1, in a venv at `/pscratch/sd/k/khegazy/projects/autoresearch/venvs/consistency`. The script and its output are in the Appendix.
4. I spot-checked the_lab.api at `/pscratch/sd/k/khegazy/projects/autoresearch/vendor/the_lab.api` (commit 3641d237, 5 Dec 2026). I checked only the claims on which an item below depends: `agent_cli.py` (permission flag, MCP bridge environment, `/loop` prompt), `agents.py` (worktree links), `runner.py` (poll intervals, callback URL) and `executors/slurm.py` (wrapper callbacks, token export). Another agent is auditing the_lab.api in depth.
5. I resolved `~` with `readlink -f $HOME`, which gives `/global/u2/k/khegazy`.

Line numbers refer to `resources/build_plan.md` unless prefixed "PM report", which means `resources/site_test_Perlmutter_2026-12-13.md`.

## The list

Items are ordered by severity, then by where they first appear in the plan.

### Blockers

#### C-01 · Blocker · E · The private repository's path is outside the allowed folders

- **Where:** line 1033, "In your home directory at each site, for example `~/hegazylab/<project>/private`." Line 1034 repeats it: "`git clone perlmutter:~/hegazylab/<project>/private`".
- **Problem:** `~` resolves to `/global/u2/k/khegazy`, so the plan's path is `/global/u2/k/khegazy/hegazylab/...`. The environment allows files only under `/global/u2/k/khegazy/projects/autoresearch` (code) or `/pscratch/sd/k/khegazy/projects/autoresearch` (scratch). The plan also never says where the following live: agent clones, `.the_lab/` state, the notebook, the library, podman-hpc image storage (the PM report, §4, saw it appear in `$SCRATCH/storage/`), trial outputs and job folders. Scratch is purged, and home is not mounted into containers (line 1033).
- **Why it matters:** The builder cannot create the private repository or any lab state without breaking either the environment rule or the plan's text. If long-lived state is put on scratch, it can be purged.
- **Recommendation (mine):** Use one directory layout and fix it in the interface specification.
  - Private repository: `/global/u2/k/khegazy/projects/autoresearch/private/<project>/` (home, so not purged and not mounted).
  - Lab code: `/global/u2/k/khegazy/projects/autoresearch/`.
  - Agent clones, trial outputs, job folders and container storage: `/pscratch/sd/k/khegazy/projects/autoresearch/labs/<project>/...`.
  - The notebook and `.the_lab/` hold records, so they belong in home, or on scratch with a nightly copy to home.

  No container may mount any parent of `private/`. Ask the professor to confirm.

#### C-02 · Blocker · E · Job-count and account limits are not encoded

- **Where:** line 45, "One lab instance per project and per site". Line 909 gives `sites.<site>.max_jobs` as a per-instance count. Line 622, "Heavy scoring is a batch job." Line 788, "Heavy tests are batch jobs". Line 1136, the reference-solution store uses "a classical solver at tight tolerance". PM report line 5: "The CPU account <cpu-allocation> has a balance of zero, and <gpu-allocation> accepts only GPU-node jobs."
- **Problem:** This user may have at most five Slurm jobs queued or running, across everything. That includes the professor's own interactive jobs; the PM report used one, job <job-id>. Each instance's `max_jobs` sees only its own jobs, so three project instances on Perlmutter could submit 15 jobs between them. The plan never names the account, the QOS or the `--constraint gpu` in `lab.yaml`. It also does not say that CPU-only batch work (heavy scoring, classical reference solves, review tests) must either run on GPU nodes under <gpu-allocation> or stay on the login node. Finally, `budget.project.<site>` is per project, so no setting caps the lab's total draw on the shared <gpu-allocation> allocation.
- **Why it matters:** The submitter, the packing logic and the budget gates all need these numbers. A sixth job is rejected or held by Slurm. A CPU job charged to <cpu-allocation> fails.
- **Recommendation (mine):**
  - Add a site-wide block, shared by all instances at a site, with `account: <gpu-allocation>`, `constraint: gpu`, `qos` per batch size, and `user_job_cap: 5`.
  - Add `lab_job_share`, the number of jobs the lab may use, set by the professor (for example 3, leaving 2 for him).
  - The lab manager counts the user's jobs with `squeue -u`, which costs no extra query (C-24).
  - All lab batch work goes to <gpu-allocation>. Fix the counts and the share with the professor.

#### C-03 · Blocker · A+B · The refinement spending cap: its reset rule disagrees, and its scope is undefined

- **Where:**
  - Line 291: "It resets only when you mark a digest as read in the console, not when a digest is sent".
  - Line 907: "| Refinements you have not seen | Share of the problem's pool | … | Further refinement trials wait for your next digest |".
  - Line 277: "Everything else is a refinement: tuning, fixing, combining or extending an approach, starting a new approach inside an open problem".
- **Problem:** Line 907 ties the reset to the next digest. Line 291 and Lesson line 1476 tie it to the professor marking a digest as read. Separately, refinement is defined so broadly that nearly every student trial counts. It is also not defined in which budget unit the 20% is counted (node-hours, trials or days), or whether Stage 2 screening trials count.
- **Why it matters:** If every trial counts, the whole lab stops after 20% of each pool until the professor reads a digest. That defeats "Agents do not stop and wait for you on obvious refinements" (line 51). The lab manager cannot implement the cap without knowing which trials count.
- **Recommendation (mine):**
  - Keep the reset rule of line 291 and rewrite line 907 to "wait until you mark a digest as read".
  - Count only trials whose approach was started or changed after the last digest the professor marked as read, measured in node-hours.
  - Exclude trials under an approach note the postdoc agreed before that point, and exclude the baseline.

  Ask the professor to choose.

#### C-04 · Blocker · A · The stand-in professor sits in a container but must use interfaces that no container can reach

- **Where:**
  - Line 1290: "It acts through the console, the terminal session with the postdoc, the pings and the markdown meeting requests… It runs in a container of its own".
  - Line 1107: "It listens on a Unix socket in a folder only you can open, which no container mounts."
  - Line 613: "The lab's tmux keeps its socket in a private folder that no container mounts."
  - Line 1091: pings are one-way Slack webhooks and email.
- **Problem:** A stand-in inside a container cannot open the console, cannot attach to the postdoc's tmux session, and cannot read Slack or email. It also needs its own approval token and merge right (line 1291), and the plan does not say how either is issued.
- **Why it matters:** Phases 1 to 5 run "without you" (line 1274), with the stand-in giving every approval. Without a route for it, no approval-gated test can pass.
- **Recommendation (mine):** Give the stand-in a narrow, separate set of routes.
  - Its own console socket, mounted only into its container, carrying a stand-in token scoped to the test instance.
  - A ping sink: a file inbox written by the notifier, in place of Slack and email.
  - A tmux "attach" through a lab-side helper that relays only the postdoc's pane.

  Record that this is a test-only path, and remove it at graduation.

#### C-05 · Blocker · F · The "Acceptance rule guide" tab is missing

- **Where:** lines 30, 32, 71, 248, 379 ("see the figures in Acceptance rule guide"), 995 ("the boundary test (Acceptance rule guide)"), 1007, 1289 and 1311.
- **Problem:** The guide defines the practices and the tests run on a rule before launch, including the boundary test the investigator must run. The stand-in professor sets the test problem's rule "with the Acceptance rule guide".
- **Why it matters:** Without it, the following cannot be specified: the acceptance-rule tool (Phase 2), the investigator's step "Does the proposal make acceptance easier?", the stand-in's brief, and graduation item 3.
- **Recommendation (mine):** Supply the tab. Failing that, have the professor confirm that Section 6 plus graduation item 3 is the whole specification for the first build.

### Significant

#### C-06 · Significant · A · Agents work in clones, but the launcher creates worktrees and is said to stay unmodified

- **Where:**
  - Line 36: "In this lab each agent works in its own clone (Section 9); the_lab.api itself creates worktrees".
  - Line 642: "| Agent sessions, worktrees, resuming | the_lab.api's launcher and Claude Code | No |" (that is, no new code).
  - Line 1197: "That still holds for the launcher and the permission mode."
  - Line 1223 (P14): "the_lab.api creates worktrees, so this needs a change to it".
  - Line 777: "The role prompt is delivered as a system prompt".
- **Problem:** Three needs force changes to how agents are launched. Agents must use clones (P14). The role prompt must move from a tool result to a system prompt (lines 775 to 777). The Claude process must run inside a per-agent container. The plan still says the launcher is used unmodified and costs no new code.
  - In the source, `agents.py` lines 255 to 262 link each worktree to `../../../.claude` and `../../../.the_lab`, so the links are real.
  - `agent_cli.py` builds the prompt as `/loop … Start by calling get_instructions(...)`, so the role rules arrive as a tool result.
  - The launcher has a `--no-worktree` option, which may make clones possible without a patch. That is my inference and is untested.
- **Why it matters:** The adapter's scope and the "patch or replace" decision (C-28) depend on it.
- **Recommendation (mine):** Restate line 1197 as "the launcher needs changes for clones, system-prompt delivery and containers". Try `--no-worktree` inside each agent's own clone before patching. Also record that the MCP bridge runs `python3` (`agent_cli.py`, around line 925), so the agent image needs a Python 3.

#### C-07 · Significant · D · "The postdoc moves into your VS Code", proof S3, and Phase 3's "hand-over" describe the old design

- **Where:**
  - Line 97: "which runs in the background and moves into your VS Code when you want to talk". The same text is in line 121.
  - Line 1245 (S3, "VS Code postdoc"): "Your VS Code session… can call the lab tools through the proxy, and `/lab` loads the lab state".
  - Line 1276: "the hand-over to and from your VS Code".
  - The current design, line 140: "It attaches you to the postdoc's session inside its container."
- **Problem:** The current design attaches the professor's terminal to the postdoc's container session (decision of 14 Dec, R2a). S3 instead tests a professor's own Claude Code session calling lab tools. The plan does not say what proxy credential or rights that session would have, nor whether it may set approval marks, which line 514 restricts to the console.
- **Why it matters:** S3 is an acceptance test, and Phase 3 includes a build item. Both may describe something nobody wants.
- **Recommendation (mine):** Replace S3 with "the professor's own Claude Code session can read lab state through a read-only professor route", or drop S3, since S10 covers the terminal. Rewrite lines 97, 121 and 1276 to say "attach by terminal".

#### C-08 · Significant · A · Re-tuning the baseline is an evaluation change under one rule and automatic under another

- **Where:** line 223: "it is tuned again the first time an approach beats it (**Proposed**)". Line 929: "| Evaluation-change approval (yours) | Any change to the evaluator, the test data, the acceptance settings or the baseline |".
- **Problem:** One rule makes re-tuning automatic. The other requires the professor's approval for any change to the baseline. It is also unstated what the "current best" is before the first acceptance (presumably the tuned baseline), and what happens if the re-tuned baseline beats the accepted approach.
- **Why it matters:** The acceptance-rule tool and the leaderboard need a defined current best at all times.
- **Recommendation (mine):** Allow the re-tune automatically under the same trial budget, and treat the result as a candidate that goes through the acceptance rule. Say explicitly that the initial current best is the tuned baseline.

#### C-09 · Significant · B · Full-evaluation limits and the replacement of hidden cases (a known open detail, extended)

- **Where:**
  - Line 242: "`budget.problem.full_evals`… the selection cases are replaced by fresh ones after a set number of uses".
  - Line 307: the locked set "is replaced after a set number of uses".
  - Line 1042: "The locked test is used once per idea."
  - Line 1361: "the limit on full evaluations per problem".
- **Problem:** No numbers or setting names are given for when cases are replaced. The plan does not say who generates fresh cases, or how. It also does not say whether leaderboard scores from different case versions are comparable. Some projects cannot regenerate cases (for example, the PDE-metrics expert rankings).
- **Why it matters:** The scorer and the leaderboard need a case-set version on every score.
- **Recommendation (mine):**
  - Add `eval.selection.max_uses` and `eval.locked.max_uses` to `lab.yaml`.
  - Store a case-set version with each score, and rank only within one version.
  - Allow a project to declare "cannot regenerate"; in that case the limit simply stops full evaluations.

#### C-10 · Significant · B · The bootstrap's resampling scheme, the switch to Welch's test, and the sign of scores are unspecified

- **Where:**
  - Line 255: "A bootstrap that resamples both seeds and cases".
  - Line 257: "Where trials are too costly for about 8 seeds, the tool uses Welch's t-test".
  - Line 253: "Errors that span orders of magnitude are compared on a log scale."
  - Equation (1) always takes logarithms.
- **Problem:** The challenger's and the best's seeds are separate runs, so seeds must be resampled independently in each arm while cases are resampled jointly, as a pair. The plan does not say this. It also does not say whether the switch at "about 8" is automatic (k < 8) or a setting. Equation (1) needs positive scores where lower is better, yet line 253 implies logarithms are optional. Metric mode (PDE metrics) may produce scores that are negative or where higher is better.
- **Why it matters:** These choices change the false-acceptance rate the tool delivers.
- **Recommendation (mine):** Specify the scheme as follows: cases resampled with replacement and shared between arms; seeds resampled with replacement within each arm, independently. Add `acceptance.method: bootstrap|welch` with a check that k ≥ 8 for the bootstrap. Require every score to declare its direction and positivity, and reject logarithms of non-positive scores at start-up.

#### C-11 · Significant · A · The leaderboard's order and the "rounded" score leak more than the plan allows

- **Where:** line 234: "Agents see the leaderboard's order and each candidate's overall scores." Line 241: "Agents receive only the verdict and the overall score rounded to the size of delta".
- **Problem:** The order is computed from unrounded hidden scores, with a ranking calculation the agents may not see. Two candidates with the same rounded score therefore reveal their finer difference through their order, and repeated submissions can recover it. "Rounded to the size of delta" also mixes units: delta is a log-ratio, while the overall score is in the score's own units. It is unclear whether the leaderboard's full-evaluation column is rounded at all. Line 234 also says "ranks above the accepted best by more than delta", which compares a rank with a log difference.
- **Why it matters:** This is the channel the plan cites Blum and Hardt (2015) to close (line 244).
- **Recommendation (mine):**
  - Round the logarithm of the score to a multiple of delta.
  - Show agents the order of full-evaluation results only as ties within each rounded bin.
  - Restate the flag as "its full-evaluation log score beats the accepted best by more than delta".

#### C-12 · Significant · A · Can approvals be given in VS Code or only in the console, and how is "yours" authenticated?

- **Where:**
  - Line 274: "You respond when you choose, in VS Code or with a line in the console."
  - Line 290: "Anything you create through your console, or in a session you hold with the postdoc, counts as yours".
  - Line 1091: "Every approval is given in the console".
  - Line 930: "Lab tools refuse edits to goals, success tests and items you originated."
- **Problem:** In the terminal session the professor types into the postdoc's own session. To the lab, the postdoc's tool calls look the same whether he is attached or not. "Counts as yours" would let the postdoc create items marked as the professor's while he is attached, and nothing distinguishes his words from the postdoc's. If approvals may only be given in the console, a decision taken "in VS Code" still needs a console step.
- **Why it matters:** The originator field protects the professor's ideas (lines 282 and 292), so it must not be forgeable.
- **Recommendation (mine):** Items created in a postdoc session while the professor is attached are marked "proposed with professor present". They become "yours" only after a one-click confirmation in the console. All approvals go through the console.

#### C-13 · Significant · A · A key finding's evidence fills in per-case numbers

- **Where:** line 342: "The tool fills in the scores, the number of seeds and the cases from the scorer's records". Line 232: "Agents see the full evaluation's overall score and verdict, not its per-case numbers". Line 1042: "never per-case numbers".
- **Problem:** The automatic route triggers on selection cases (line 333), which are hidden. Filling in "the cases" would push hidden per-case results to every agent.
- **Why it matters:** It leaks hidden material, and it does so to every agent at once.
- **Recommendation (mine):** For full-evaluation evidence, fill only the rounded overall score, the seed count and the number of cases. Per-case evidence appears only for working-evaluation trials.

#### C-14 · Significant · C · The rule has almost no power at later candidates; the 20/αᵢ resample count addresses the wrong error

- **Where:**
  - Line 255: "The bootstrap draws at least 20 divided by that level resamples, so that the bound still means something".
  - Line 256: "Candidate number i is tested at level alpha x 6 / (pi^2 x i^2)."
  - Line 257: Welch's test for few seeds.
- **Problem:** With α = 0.05, the levels are α₁ = 0.0304, α₁₀ = 3.04×10⁻⁴ and α₂₀ = 7.60×10⁻⁵ (Appendix). The resample count 20/αᵢ is 658, 65,797 and 263,189. That count controls only the Monte Carlo error, meaning the error from using a finite number of resamples. It does not control how well the bootstrap approximates the true distribution in the far tail, which is the larger error with 10 seeds and a handful of cases. The plan itself reports a simulation that gave 2.1% at a nominal 1% (line 1503). For the Welch route with k = 3 (4 degrees of freedom), the one-sided critical t is 2.6 at i = 1, 9.8 at i = 10 and 14.0 at i = 20. After about ten candidates, a three-seed problem can essentially never accept. For a normal approximation, the bar rises from 1.88 to 3.79 standard errors between candidates 1 and 20.
- **Why it matters:** For NeurDE (hour-long trials, few seeds), the rule as written may stop accepting anything. The professor should see this before he fixes α and k.
- **Recommendation (mine):** Keep the 20/αᵢ count, since it is cheap (it is arithmetic only), but say what it is for. Report the required effect size, in seed standard deviations, at i = 1, 10 and 20 for the measured noise. Put the online false-discovery-rate option (line 263) in front of the professor as a real choice for long-trial projects.

#### C-15 · Significant · B · What "redefines" an idea, and which approaches a direction change "touches" (a known open detail)

- **Where:** line 282: "Drops, replaces, redefines or stops funding an idea, problem or plan that you originated". Line 293: "A waiting direction change holds only the approaches that descend from the item in question in the idea graph." Line 1361.
- **Problem:** "Redefines" has no test that a tool can check. "Descend from" assumes that every approach links to the idea graph, but student approaches that nobody seeded may have no ancestor.
- **Why it matters:** These two definitions are the core of the direction-change gate.
- **Recommendation (mine):** "Redefines" means any edit to the claim, the success test or the kill criterion fields of a card the professor originated. "Touches" means descendants in the idea graph, plus any approach whose note names the item in its "builds on" field, which should be a required field.

#### C-16 · Significant · A · Exceeding a problem's budget is a direction change, yet the postdoc may extend the pool

- **Where:** line 285: "| Moves budget between problems, or exceeds a problem's budget | Lab manager |" (in the direction-change table). Line 905: "The postdoc may extend the pool up to the ceiling. Beyond the ceiling, only you".
- **Problem:** It is unclear whether "exceeds a problem's budget" means exceeding the default pool or the ceiling.
- **Why it matters:** The lab manager must decide which extensions wait for the professor.
- **Recommendation (mine):** Read "exceeds a problem's budget" as "exceeds `budget.problem.ceiling`", and edit line 285 to say so.

#### C-17 · Significant · B · The key-finding allowance: per student or per problem, and what happens at zero

- **Where:** line 81: "3 unwarranted requests to the postdoc and 3 unwarranted key findings per problem". Line 427: requests are "3 unwarranted requests for each student on each problem". Line 391: "a fixed allowance of 3 per problem".
- **Problem:** Requests are counted per student, while key findings may be counted per problem across all students. At zero, requests "are not refused. They are held" (line 429), but nothing says what happens to an author-flagged key finding at zero. It could be refused, held, or turned into an ordinary finding.
- **Why it matters:** The proxy enforces this rule.
- **Recommendation (mine):** Count both allowances per student per problem. At zero, an author-flagged key finding is posted as an ordinary finding and queued for the postdoc's cross-check, where it may be promoted. Confirm with the professor.

#### C-18 · Significant · D · The test of the key-finding hook "joins the proofs in Section 14", but no such proof exists

- **Where:** line 397: "Whether the hook fires as documented in background sessions running in auto mode. This joins the proofs in Section 14." The test is described at line 395. Phase 2's acceptance criteria (line 1275) and S1 to S19 do not include it.
- **Problem:** The key-finding push is a professor requirement (line 74), but it has no acceptance test.
- **Why it matters:** It could ship untested.
- **Recommendation (mine):** Add a proof, S20 "Key-finding push", with the pass condition of line 395, and add it to Phase 2's acceptance criteria.

#### C-19 · Significant · B · The stop gate's list of legitimate idle states is incomplete

- **Where:** line 401: "A student session may go idle only if a trial is running, a checkpoint is in date, a listed request to the postdoc is awaiting its answer, or the report is submitted." The same line says the Stop hook can block "up to 8 times in a row".
- **Problem:** The list omits several states in which a student is legitimately blocked: its budget is exhausted and waiting for an extension (line 891), its work is held by a waiting direction change (line 275), the usage pause is on, the professor's approval is pending, or the queue is held. "In date" for a checkpoint is undefined. Nothing says what the lab manager does when the hook's eighth block lets the session stop.
- **Why it matters:** A student blocked from idling spends tokens in a loop, and the stop gate is in Phase 1's acceptance (S4).
- **Recommendation (mine):** Let the gate read one lab-side "blocked reason" per student, covering all of the cases above. Define "in date" as "the last checkpoint is within `budget.checkpoint_share` of the allocation". After eight blocks, the lab manager records the event and resumes the session with a message.

#### C-20 · Significant · A · The nightly backup is "never used as a source", yet Phase 1 restores from it

- **Where:** line 565: "The whole `.the_lab` folder is also saved every night as a dated backup, which is never used as a source." Line 1274: "a damaged message file restored from backup".
- **Problem:** The two sentences conflict.
- **Why it matters:** Phase 1's acceptance test needs a defined restore procedure.
- **Recommendation (mine):** Say "never read by the lab during normal running; used only by an explicit restore command, which records what it lost since the backup".

#### C-21 · Significant · B+E · The agent container image, and NERSC's site hook inside it, are unspecified

- **Where:** line 602: "The file includes NERSC's own site hook". PM report line 67: the hook runs "`/usr/bin/python3 /global/common/software/nersc/agents/hooks/nersc_filesystem_guard.py`". PM report line 58: in podman-hpc, "`/global/*` and `/pscratch` are **not visible**".
- **Problem:** Inside the container, the hook's interpreter and script do not exist unless they are mounted, so the hook would fail and protect nothing. More broadly, the plan never specifies the agent image. It does not say:
  - what base image and Python it uses;
  - where the 426 MB `claude` binary comes from (home is not mounted);
  - which Claude Code version is pinned;
  - whether git, socat and the MCP bridge's `python3` are present;
  - the IPv4 preference (`/etc/gai.conf`, PM report line 60);
  - where the per-agent `~/.claude` folder (holding conversation history) lives so that it survives a resume.
- **Why it matters:** S12 cannot pass without these, and resuming needs the conversation files to persist.
- **Recommendation (mine):** Add an "agent image" section to the interface specification that answers each point above. Mount the NERSC hook script and a Python into the container read-only, or replace the hook with an equivalent managed hook.

#### C-22 · Significant · A+E · The plan's Unix-socket-only design breaks the_lab.api's compute-node callbacks and its MCP bridge

- **Where:** line 614: "No lab service listens on a network port. The the_lab.api server, the proxy, the console and the scorer listen on Unix sockets". In the source, `runner.py` lines 1186 to 1201 say "The callback URL must be reachable from the *compute node*". The job wrapper in `executors/slurm.py` (about lines 720 to 800) POSTs `progress`, `pull` and `slurm_done` to `$THE_LAB_API_URL` with curl. The MCP bridge reads `THE_LAB_API_URL` as an HTTP address (`agent_cli.py`, around line 914).
- **Problem:** A Unix socket on a login node cannot be reached from a compute node. The callbacks are best effort (`|| true`), and completion is still detected by the poller, so jobs would finish. However, live progress and the early pull of results would be lost. That is my reading of the code, not a test. The MCP bridge would need a Unix-socket client.
- **Why it matters:** This patch to the_lab.api is not among P1 to P4. It affects the "patch or replace" choice (C-28) and S15.
- **Recommendation (mine):** Remove the callbacks from the job wrapper, and rely on the single poller plus the shared filesystem. Give the trimmed MCP bridge (`THE_LAB_LOCAL_MCP=1`) a Unix-socket transport. Add both changes to the P-list.

#### C-23 · Significant · E · How usage is read: the site report documents a second route the plan rules out

- **Where:** line 848: "a program can read the plan's usage, but only through a status-line script inside a running interactive session". PM report line 70: "The Agent SDK returns `usage_report.rate_limits.limits[]`… when `/usage` is sent as a prompt". The same line says the status-line fields appear "only for Pro/Max subscribers", whereas line 851 has "Pro, Max and Ultra".
- **Problem:** If sessions started by the launcher show no status line (P8, S13), the plan has no fallback. The SDK `/usage` route documented in the PM report is one. The Frontier report, which the plan cites for T7, was not provided.
- **Why it matters:** The 95% pause, a decision the professor confirmed, depends on this reading.
- **Recommendation (mine):** Make the SDK `/usage` call from a lab-side process a tested fallback in S13. Measure its token cost.

#### C-24 · Significant · E · NERSC counts every Slurm command, not only polling, toward its query rate

- **Where:** line 865: "The lab replaces this with one query per minute for all jobs". Line 1257: "With three jobs running on Perlmutter, scheduler queries stay within 2 per minute in total". PM report line 119: "This includes all Slurm queries such as `squeue`, `sbatch`, `srun`, or other Slurm commands."
- **Problem:** Several other commands also count against the rate:
  - `sbatch`;
  - each `srun` that starts a trial's job step in a packed job;
  - `sacct` for reading charges ("Measure it yourself", line 1376);
  - the fallback `sacct` in the_lab.api;
  - the job-count check of C-02.

  With one `squeue` per minute already reserved for polling, a packed job of four steps exceeds two per minute when it starts.
- **Why it matters:** S15's pass condition, and NERSC's rule.
- **Recommendation (mine):** Give the lab manager one Slurm-command budget that covers all of these, averaged over 5 minutes, and state S15's condition as an average. Run `sacct` reads in batches no more than once per hour.

#### C-25 · Significant · B · The large-compute gate needs a size before the job runs, but a trial's share is known only afterwards

- **Where:** line 902: "| Size of one trial that needs your approval | Node-hours, as the trial's share of its job |". Line 884: "A job's node-hours, idle time included, are split equally among its trials." Line 890: "A trial's budget is a number of optimizer steps".
- **Problem:** The gate must decide before submission. Yet the plan defines the share by the job's actual run time, and the walltime Slurm needs is not derived from a step budget anywhere. It is also unstated which budget pays for lab-launched hidden-case runs, reviews, skeptic re-runs and the boundary test of graduation item 3 (8,000 trials if run fresh, C-34).
- **Why it matters:** `submit_trial` checks the budget and the gate, so it needs these numbers.
- **Recommendation (mine):**
  - Gate on the requested walltime × nodes × charge factor, which is the reserved size.
  - Charge the actual size afterwards.
  - Require each template to declare its seconds per step, measured by the baseline timing, and derive the walltime from it with a margin.
  - Charge hidden-case runs to the problem's pool and reviews to the review budget.

#### C-26 · Significant · A · The skeptic and the investigator receive hidden material while holding internet access

- **Where:**
  - Line 989 (investigator): "read access to trial records, saved outputs, the current rule and the evaluator's code."
  - Line 1013 (skeptic): "the logs, the run records and the scorer's files".
  - Line 1025: "| The lab's scoring code for the full evaluation | Yes |" (hidden).
  - Line 1024: "| The leaderboard's ranking calculation | Yes |".
  - Line 240: "Logs… of these runs are never shown to agents."
- **Problem:** Both roles are agents with full internet access (line 940). The skeptic would see per-case full-evaluation scores. The investigator would see the hidden scoring code, and the ranking calculation if the proposal concerns ranking. Either could post them anywhere.
- **Why it matters:** This breaks the hidden-material design of Section 11, and S18 would fail.
- **Recommendation (mine):** Give the skeptic only working-evaluation files plus the rounded full-evaluation result. Run the investigator without network access, in a container that can reach only Anthropic. That is not available today (line 940), so in practice the hidden code should be given to the investigator only through the what-if tool's outputs. Ask the professor whether the investigator may read hidden code at all.

#### C-27 · Significant · A · Two different processes for changing the evaluation

- **Where:** line 929: "A student proposes a change as a patch; you approve it; the lab account applies it and moves the pinned commit". Line 1002: "If you agree, you edit the rule, the evaluator, the data or the ranking system on the lab side". Line 978: "Agents may argue for a change. They can never make one".
- **Problem:** Line 929 has the lab account apply a student's patch. Section 11 has the professor make the edit after an investigator's study.
- **Why it matters:** These are two different tools and two different gates.
- **Recommendation (mine):** Keep the Section 11 process as the only route, and rewrite line 929 to point to it. A student's patch may be attached to the fault report as a suggestion.

#### C-28 · Significant · A · The rule for "patch the_lab.api or write our own submitter" is already met

- **Where:** line 1197: "the faults found are four narrow ones (P1 to P4). I would switch to the lab's own submitter if the patches spread beyond submitting, failure handling and polling, if the_lab.api cannot run several trials inside one job (P12)…".
- **Problem:** The patches already spread to other areas: worktrees and clones (P14), Unix sockets (P15, C-22), the launcher (C-06), and the downloaded dashboard (P10). P12 itself says one experiment is one job, so packing several trials needs a lab-written template.
- **Why it matters:** By the plan's own test, the stated opinion ("patch") is no longer supported. The coding agent decides this, so the inputs to the decision must be stated correctly.
- **Recommendation (mine):** Restate the decision with the full list of needed changes, then decide. My leaning is to keep the_lab.api for records and messages and to submit from the lab layer. This is my judgment, not a measurement.

#### C-29 · Significant · A · "Pause", "stop" and the project ceiling act on different things

- **Where:**
  - Line 939: "pauses every agent and the queue".
  - Line 752: "Batch jobs keep running by default… A second form of the command also holds the queue."
  - Line 906: at the project ceiling, "New trials at that site pause for every problem".
  - Line 1080: "All agents paused: usage reached 95%, a site's project ceiling was reached, or you sent the stop command".
- **Problem:** It is unclear whether pause and stop are one command or two. It is unclear whether the queue is held by default, and whether reaching the ceiling pauses agents or only trials. Nothing says whether the usage pause holds the queue.
- **Why it matters:** The lab manager's state machine, and S8.
- **Recommendation (mine):** Define three commands:
  1. `pause`: agents are suspended, and jobs and the queue continue.
  2. `pause --hold-queue`: as `pause`, and the queue is also held.
  3. `stop`: agents wind down and exit, ready to resume later.

  The usage pause uses (1). The project ceiling holds new trials at that site only, with agents still running. Fix line 1080 to match.

#### C-30 · Significant · E · Agents' network: the plan says it cannot be limited, but the Perlmutter report found the tools present

- **Where:** line 940: "Agents' own network cannot be limited to chosen sites at either center today, because the tools that do this are not installed." Line 1201 repeats this. PM report line 65: "Claude Code's sandbox prerequisites (bubblewrap and socat) are present." Line 66 continues: "Inferred: it should work, since bwrap works here." The plan's own table, line 1186, says only "Not shown" for Perlmutter.
- **Problem:** At Perlmutter the claim is not established. Claude Code's sandbox, which uses bubblewrap and a socat proxy, may limit an agent's network to listed domains. The docs quoted in the report say it "isn't a security boundary".
- **Why it matters:** "Full access" drives the hidden-material threat model (C-26). It also bears on the help-desk question about network-off containers.
- **Recommendation (mine):** Correct lines 940 and 1201 to "not shown at Perlmutter; not available at Frontier". Add an optional proof: the Claude Code sandbox inside podman-hpc limits the network to Anthropic and package mirrors. The professor's choice of full access stands until that proof passes.

#### C-31 · Significant · A+D · When code review is triggered

- **Where:**
  - Line 944: "Review happens at two points, not at every commit."
  - Line 945: "the lab manager starts one at the first trial on an unreviewed commit".
  - Line 108: "at the author's request or at the first trial on new code".
  - Line 16: "a reviewer started by the lab manager checks every new piece of code".
  - Line 1477: "Review when a report is submitted and when a capability's pull request opens".
- **Problem:** Starting a review at the first trial on any unreviewed commit amounts to a review of nearly every commit. It is also unclear whether a review of the final commit makes earlier commits' trials count (line 949: "A trial counts toward a verdict only if that commit has a passed review"). Stage 2 screens and full evaluations run on commits that are not yet reviewed.
- **Why it matters:** This decides review cost, which S5 measures, and which trials count.
- **Recommendation (mine):** Keep the two triggers. Drop the trigger at the first trial, or limit it to commits nominated as candidates for full evaluation. A passed review of a range covers every commit in that range. Fix line 16.

#### C-32 · Significant · B · The GitHub identity, token rights and repository for pull requests are unspecified

- **Where:**
  - Line 960: "The lab manager opens the pull request with GitHub's command-line tool, using a token that agents do not hold".
  - Line 964: "the lab manager's token cannot merge".
  - Line 1291: the stand-in's "right to merge exist only in the test lab's instance and repository".
- **Problem:** On a personal repository, a token that can push the pending branch can usually also merge, unless branch protection requires an approving review from another account. This is from general GitHub knowledge and was not checked here. The plan does not name the GitHub account, the token type and scopes, the test lab's repository, or the stand-in's separate merge identity.
- **Why it matters:** Phase 2 builds pull requests, and graduation item 6 needs the stand-in to merge.
- **Recommendation (mine):** Use a machine account for the lab manager with a fine-grained token limited to the project repository. Protect `main` so that only the professor (or, in the test lab, a second machine account for the stand-in) may merge. The professor must create these accounts (C-41).

#### C-33 · Significant · B · Phase 1 runs the full loop before Phase 2 builds the review, skeptic and acceptance tools

- **Where:** line 1274 (Phase 1): "the postdoc agent and two students plan, run trials and report". Line 1275 (Phase 2): "The acceptance-rule tool, the baseline tuning rule, the skeptic, code review…".
- **Problem:** Phase 1 depends on mechanisms that do not exist yet. Under line 949, trials never "count" without a review. Verdicts need the skeptic (line 230). An accepted result needs the acceptance-rule tool.
- **Why it matters:** The builder needs Phase 1 stand-ins for these rules.
- **Recommendation (mine):** For Phase 1, state explicitly:
  - All trials count, with the review flag recorded as "not available".
  - The postdoc decides verdicts without a skeptic.
  - Acceptance uses a fixed comparison on the full evaluation (k = 3, margin delta), labelled as a placeholder.

#### C-34 · Significant · C · Graduation's boundary test is too small to check its own criterion, and is degenerate as worded

- **Where:** line 1331: "the baseline against a copy of itself whose scores are shifted by exactly delta. Across at least 400 such comparisons, the share accepted matches the stated rate to about one point."
- **Problem:** There are four separate issues.
  1. **Too few comparisons.** At a true rate of 5%, the binomial standard error with n = 400 is 1.09 points. A perfectly calibrated rule lands within ±1 point only 70% of the time. At α₁ = 3.04% it is 75%. To make ±1 point a 2-standard-error band needs about 1,900 comparisons at 5%, or 1,180 at α₁.
  2. **Unclear target rate.** It is not stated which rate to match: α, α₁ = 0.61α, or αᵢ. At α₂₀, 400 comparisons expect 0.03 acceptances, so the test cannot measure small levels at all.
  3. **Degenerate copy.** If the copy is literally the same scores shifted, every paired difference equals −delta exactly. The bootstrap then has zero spread, and the result depends only on how ties are handled. The copy must be an independent re-run of the baseline, with its scores multiplied by e^(−delta), since delta is in log units.
  4. **Cost.** Run fresh with k = 10, the test needs 8,000 trials. That is about 67 Perlmutter node-hours at 2 minutes per trial; this is my arithmetic from the plan's estimate. The plan calls it cheap (line 1331).
- **Why it matters:** Graduation could fail or pass by chance.
- **Recommendation (mine):** Run, for example, 200 baseline seeds once. Draw the comparisons by resampling disjoint seed sets from that pool, which can give thousands of comparisons at no extra compute; the reuse makes them correlated, which must be stated. Test at α₁, with a pass band from the binomial (Clopper–Pearson) 95% interval. Measure small levels by simulation from the measured noise, not with trials.

#### C-35 · Significant · B · How lab files are flushed to disk (a known open detail)

- **Where:** line 795: "A lab file, written and flushed to disk before the request is acknowledged". Line 1361: "how lab files are flushed to disk".
- **Problem:** Lustre (scratch) and home on NERSC handle fsync and renames differently. No write discipline is stated.
- **Why it matters:** The cold-start proof (S16), "nothing is approved twice", and "no trial counted twice" all depend on it.
- **Recommendation (mine):** Write to a temporary file in the same directory, fsync it, rename it, then fsync the directory. Use append-only JSON Lines (one JSON record per line) for logs, with a sequence number. Keep these files in home (C-01). Test this in S16 by killing the process between steps.

#### C-36 · Significant · E · NERSC's written rules forbid unsupervised agents, and its page recommends manual mode

- **Where:** line 64: "Agents run in auto mode". Line 730: "You decided on 13 Dec 2026 to supervise the agents yourself". PM report line 84: "**Models must not be permitted to operate unsupervised.**" Line 93: "We recommend using the default `Manual` permission mode". Line 35: "Hold the build until NERSC answers question 1 in §3."
- **Problem:** The plan records the conflict and the professor's decision to proceed. The site report's recommendation to hold the build is not adopted.
- **Why it matters:** This creates no build ambiguity, but it is the largest risk outside the code, and the brief asks that conflicts with the site report be listed.
- **Recommendation (mine):** No change to the build. Keep T1's wording in front of the professor, and record in the decision log that the lab runs against the site report's advice by his decision.

#### C-37 · Significant · A · `lab.yaml` is per project, but the private repository is per lab instance

- **Where:** line 702: "Each project has one `lab.yaml`… kept in the lab's private repository". Line 1032: "One private repository per lab instance". Line 45: one instance "per project and per site". Line 885: `sites.<site>.gpus_per_node` is in each project's `lab.yaml`.
- **Problem:** A project that runs at two sites has two private repositories and therefore two copies of `lab.yaml`. Site facts such as GPUs per node are repeated in every project's file. Both break "Every value has one home" (line 1357).
- **Why it matters:** The configuration schema is part of Phase 0's interface specification.
- **Recommendation (mine):** Use a site file per site, shared by all instances there (see also C-02), plus one `lab.yaml` per project. The project file has a `sites:` section that holds only the per-site budget pools.

#### C-38 · Significant · F · The Lab setup checklist tab is missing

- **Where:** lines 30, 72, 853 ("The setup checklist keeps the check") and 1289.
- **Problem:** The plan tells the coding agent to build from this tab. The stand-in professor receives it.
- **Why it matters:** The onboarding path and the stand-in's brief.
- **Recommendation (mine):** Supply the tab. Failing that, the coding agent drafts it from Section 13's "Project onboarding" and the professor approves it.

#### C-39 · Significant · F · The Frontier site report is missing

- **Where:** line 1178 names it. Line 613 takes the T4b flags from it. P2, P5, P6, P8 and P9 cite it, and line 848 ("Settled by site test T7 on Frontier") depends on it.
- **Problem:** The consistency pass required by line 1360 covers "both site reports". Frontier facts in this note are unchecked.
- **Why it matters:** Phase 7, and the Apptainer flags that are fixed in `lab.yaml`.
- **Recommendation (mine):** Supply the report and run a short supplementary pass on it.

#### C-40 · Significant · F · The test problem's compute ceiling has not been given

- **Where:** line 87: "You give the test's compute ceiling to the coding agent yourself". Line 1325: "The budget stays within the compute ceiling for the whole test".
- **Problem:** No value has been given.
- **Why it matters:** It is needed for `budget.project.perlmutter` in the test lab, and before the stand-in fixes the graduation budget.
- **Recommendation (mine):** Ask the professor for one number in <gpu-allocation> node-hours, plus the share of the five-job cap the lab may use (C-02).

#### C-41 · Significant · F · Credentials and endpoints

- **Where:** pings (lines 1071 to 1091), pull requests (line 960), Weights & Biases upload (line 707) and the Claude token (line 720).
- **Problem:** None of the following has been supplied: the Slack webhook, the email address and sending route, the GitHub accounts and repository (C-32), the Weights & Biases entity and key, or the Claude setup-token.
- **Why it matters:** Phase 4, Phase 2 (pull requests) and every agent session depend on them.
- **Recommendation (mine):** The professor supplies them before the phase that needs each. Store them in the private repository's secrets folder, never in a container.

### Minor

#### C-42 · Minor · A · The decision dates are one day ahead of the plan's own date

- **Where:** line 3: "Dec 13, 2026". Line 34: "**Verified** marks a fact checked… on 2026-12-13". Many decisions are dated "14 Dec 2026" (for example lines 48, 56 and 73), and line 1381 says "read on 14 Dec 2026".
- **Problem:** Today's date on this machine is 2026-12-13.
- **Why it matters:** The decision log's dates, which record where each decision came from, may be wrong by a day.
- **Recommendation (mine):** Have the professor confirm the dates before the decision log is seeded.

#### C-43 · Minor · A · "Agents hold no logins", but each holds the Claude token; the token "is replaced on a schedule", but it lasts a year

- **Where:**
  - Line 14: "They hold no logins".
  - Line 625: "The token is kept in a file that only Claude Code reads and is replaced on a schedule."
  - Line 720: "a one-year token made once with `claude setup-token` on a machine with a browser".
- **Problem:** Inside a container everything runs under one user id, so nothing restricts the token file to Claude Code alone. Replacing the token needs the professor and a browser. The plan does not say how the lab learns the expiry date for the "30 days" ping (line 1083).
- **Why it matters:** The token-expiry ping cannot be built without an expiry date.
- **Recommendation (mine):** Reword line 14 to "hold no lab logins". Drop "only Claude Code reads". The professor records the token's creation date in the private repository, and the lab manager computes the expiry from it.

#### C-44 · Minor · A · The console's first build omits the agent page that the first lab needs

- **Where:** line 1057: "the first build uses the_lab.api's dashboard plus a single 'Needs you' page". Line 63: "The console's agent page, alerts and the pause command must exist from the first lab". Line 1274: Phase 1 builds "a page showing each agent's activity".
- **Problem:** Line 1057 contradicts the other two.
- **Why it matters:** It changes what Phase 1 must build.
- **Recommendation (mine):** Rewrite line 1057 to "the dashboard plus the Needs-you and Agents pages".

#### C-45 · Minor · A · The loop caps disagree in detail

- **Where:**
  - Line 75 (the professor's decision): "Four rounds per request, which the postdoc can extend if it judges it worthwhile" (no maximum).
  - Line 402: "up to two extensions" (**Proposed**).
  - Line 489: meetings "At most two more rounds".
  - Line 938: "meetings capped at three rounds".
  - Line 372: in key-finding threads "The author may extend it" (not the postdoc), with no maximum.
- **Problem:** The limit of two extensions is a proposed addition to the professor's decision. "Two more" and "three" agree only if the first round counts. Key-finding threads have their own extension rule.
- **Why it matters:** The round counter must implement one rule.
- **Recommendation (mine):** Settings `rounds.per_request: 4`, `rounds.max_extensions: 2` (needs the professor's assent) and `meeting.max_rounds: 3` counting the first. Key-finding threads use the same settings, with the author in the extending role.

#### C-46 · Minor · D · Two lists have the wrong count

- **Where:** line 150: "Three further points:" is followed by four bullets (lines 152 to 155). Line 288: "Four rules limit the damage" is followed by five bullets (lines 290 to 294).
- **Problem:** These are leftovers from revisions.
- **Why it matters:** They signal that the lists were edited after the counts were written, so nearby text may also be out of date.
- **Recommendation (mine):** Fix the counts.

#### C-47 · Minor · C · The noise tool stores "the spread used in equation (1)", but equation (1) has no spread

- **Where:** line 1141: "stores the spread used in equation (1)". Equation (1) is at line 260.
- **Problem:** The spread is used by the key-finding threshold (line 333), by Welch's test, and for choosing delta and k (line 1372). It is not used by equation (1). The text likely comes from an earlier rule that had a standard-error margin.
- **Why it matters:** The noise tool's output must match what its consumers need.
- **Recommendation (mine):** Say "stores the per-seed standard deviation of the log score, per case and overall, used by the key-finding threshold and to set delta and k".

#### C-48 · Minor · B · The units of the automatic key-finding threshold

- **Where:** line 333: "twice the baseline's measured seed-to-seed spread".
- **Problem:** It is unclear whether this is the standard deviation of one seed or of a k-seed mean, and whether it is in log units. If it is one seed's standard deviation σ, the threshold 2σ equals 4.47 standard deviations of a 10-seed mean difference. The chance of noise alone crossing it is then 3.9×10⁻⁶ per check (Appendix), so the automatic route would rarely fire on moderate real gains.
- **Why it matters:** The automatic route is what protects the professor's "student 2 doesn't notice" example (line 337).
- **Recommendation (mine):** Define the threshold as max(delta, 2 × the standard error of the difference of two k-seed means), in log units.

#### C-49 · Minor · C · The 14.6% figure is a bound, and the "Bonferroni" wording

- **Where:** line 256: "this lets the total rate grow without limit: 14.6% after 10 candidates at alpha = 5%". The same point is made at lines 1452 and 1496.
- **Problem:** α·H₁₀ = 0.05 × 2.929 = 14.64% is correct, where H₁₀ is the sum 1 + 1/2 + … + 1/10. It is the union bound (the sum of the individual levels), which caps the true rate from above. With independent tests the exact rate is 1 − ∏(1 − α/i) = 13.8%. "Grows without limit" is true of the bound. The true probability tends to 1 as the number of candidates grows, because the harmonic series diverges.
- **Why it matters:** This is a wording fix only. The argument stands.
- **Recommendation (mine):** Say "the bound on the total rate grows without limit (14.6% after 10 candidates; 13.8% exactly if the tests are independent)".

#### C-50 · Minor · C · "45% with one frozen best" is the figure for independent comparisons; "2 standard errors" is ambiguous

- **Where:** line 250: "Ten candidates tested against one frozen best then have about a 45% chance of at least one false win." Line 1451 repeats it, and line 1492 says "which I recomputed".
- **Problem:** 1 − (1 − 0.0581)¹⁰ = 45.0% assumes 10 independent comparisons. Against one frozen best, all 10 share the best's noise. A simulation with 200,000 repetitions gives 27.3% (Appendix). The per-comparison 5.8% is confirmed: P(t₄ > 2) = 0.0581, against 0.0228 for a normal distribution. The 5.8% also assumes the margin is 2 standard errors of the *difference*. If it meant 2 standard errors of one mean, the rate would be P(t₄ > 1.414) = 11.5%.
- **Why it matters:** The conclusion, that the simple rule accepts noise far too often, still holds. Only the number is wrong.
- **Recommendation (mine):** Say "about 45% if each candidate is compared with a fresh measurement of the best; about 27% against one frozen measurement". Define the margin as 2 standard errors of the difference.

#### C-51 · Minor · B · Ablations need "a different student", but the student count may be 1

- **Where:** line 301: "A different student from the one who developed the idea runs the ablations". Line 56 allows 1 to 8 students.
- **Problem:** With one student, the rule cannot be met.
- **Why it matters:** The lab must do something defined in that case.
- **Recommendation (mine):** With one student, a fresh agent runs the ablations, or the rule is waived and the waiver recorded.

#### C-52 · Minor · A · A finished student is "replaced only after you approve the report or send it back"

- **Where:** line 504.
- **Problem:** If the report is sent back, it needs revising. A fresh replacement has no memory of the work, and the session-per-problem rule (line 737) says the student keeps its session until the problem is finished.
- **Why it matters:** The lab manager must know whether to resume or replace.
- **Recommendation (mine):** On "sent back", resume the same student. Replace it only on approval.

#### C-53 · Minor · B · Notebook and library: per project or per instance, and which remote

- **Where:** line 561: "Lab notebook (its own git repository per project)". Line 562: "Lab library (one git repository for all projects)". Line 859: "both sites can push them to one remote (**Proposed**)". Line 1034: "Nothing goes through GitHub" (this applies to the private repository).
- **Problem:** The remote is not named. A per-project notebook shared by two sites will produce merge conflicts.
- **Why it matters:** Phase 1 builds the git notebook.
- **Recommendation (mine):** Use one notebook per instance, pushed to the laptop over SSH like the private repository. The library is pushed the same way.

#### C-54 · Minor · E · The plan offers screen, but NERSC reports that screen mangles podman-hpc commands

- **Where:** line 715: "tmux or screen is half the answer." PM report line 115: "We have had reports that the `screen` command mangles `podman-hpc` commands."
- **Problem:** Choosing screen would hit a known NERSC problem.
- **Why it matters:** The lab manager and agents run podman-hpc from these sessions.
- **Recommendation (mine):** Use tmux only.

#### C-55 · Minor · E · Reaching a named login node from outside NERSC was not verified

- **Where:** line 724: "you return to it by connecting to the same login node by name." PM report line 50: "Whether that works from outside NERSC was not verified."
- **Problem:** The plan states as fact something the report did not test.
- **Why it matters:** S10 (VS Code's terminal attach) depends on it.
- **Recommendation (mine):** Use an SSH ProxyJump through `perlmutter.nersc.gov` to `<login-node>`. `ssh <login-node>` from another login node is confirmed in the PM report (line 51). Add it to S10.

#### C-56 · Minor · B · The testing profile lists only four roles

- **Where:** lines 827 to 832 (postdoc, student, skeptic, code reviewer). Line 820 lists six roles, adding the investigator and the stand-in professor.
- **Problem:** The investigator and the stand-in have no testing model.
- **Why it matters:** The lab manager rejects an incomplete profile at start-up (line 822).
- **Recommendation (mine):** Add both. I suggest Sonnet at low effort for the investigator, and Sonnet at medium effort for the stand-in, which must judge usability.

#### C-57 · Minor · A · Inconsistent poll intervals

- **Where:** line 865: "the_lab.api starts one poller per job, every 15 to 60 seconds (Verified in source)". Line 697: "every 30 seconds while the job runs, every 5 seconds while it finishes, and 15 to 60 seconds after an error".
- **Problem:** The source (`runner.py`, lines 1382 to 1506) confirms line 697: `poll_interval = 30`, `5` while finishing, and `min(60, max(15, …))` after an error. Line 865 is wrong.
- **Why it matters:** The query-rate arithmetic.
- **Recommendation (mine):** Fix line 865.

#### C-58 · Minor · C · The node counts for a 10-plus-10 seed comparison hold only for one shared job

- **Where:** line 879: "they run as two jobs submitted together or as one job from a lab-written template (P12). With 10 seeds on each side that is 20 trials: 3 Frontier nodes or 5 Perlmutter nodes."
- **Problem:** As two jobs of 10 trials each, the count is ceil(10/4) × 2 = 6 Perlmutter nodes and ceil(10/8) × 2 = 4 Frontier nodes. Only one job gives 5 and 3. Two jobs also use two of the five job slots (C-02).
- **Why it matters:** Budget estimates and job-slot planning.
- **Recommendation (mine):** State both figures, and prefer the single lab-written job.

#### C-59 · Minor · A · The console can "change the student count", but `lab.yaml` is its only home

- **Where:** line 1068: "Pause one or all; change the student count". Line 703: "It is the only place that sets student count". Line 917: you edit `lab.yaml` and reload.
- **Problem:** Two places would set the same value.
- **Why it matters:** "One source of truth" (line 1357).
- **Recommendation (mine):** The console shows the count and links to the edit-and-reload procedure. It does not set the count.

#### C-60 · Minor · D · "Section 17" does not exist

- **Where:** line 1178: "Sections 9, 10 and 17 were brought in line with it on 14 Dec 2026."
- **Problem:** Under the verified numbering, 17 would be "Confidence". The reference is probably from an earlier outline, perhaps one in which the lessons section was numbered 17.
- **Why it matters:** The builder cannot tell which text was updated.
- **Recommendation (mine):** Have the professor say which section was meant. My guess is Section 16.

#### C-61 · Minor · D · "Proofs S11 to S16 cover these" includes S10, which is not in that range

- **Where:** line 1235: "…and proof S10. Proofs S11 to S16 below cover these."
- **Problem:** The range excludes S10, which is itself one of the listed items.
- **Why it matters:** A reader might think S10 is covered by another proof.
- **Recommendation (mine):** Say "S10 to S16".

#### C-62 · Minor · D · "The compaction test" is named but not defined

- **Where:** line 1381: "(S13, S19 and the compaction test)". Lines 775 to 779 describe the measures.
- **Problem:** No S-proof tests that role rules survive compaction.
- **Why it matters:** P18 is listed as a problem, but it has no acceptance test.
- **Recommendation (mine):** Add S21: after a forced compaction, the agent still states its role rules and the open key findings.

#### C-63 · Minor · B · The meetings a student may call, and who may be invited (a known open detail)

- **Where:** line 431: "A student may call at most a set number of meetings per problem." Line 1361.
- **Problem:** Neither the number nor the invitation rule is given.
- **Why it matters:** The meeting tool enforces both.
- **Recommendation (mine):** `meetings.per_student_per_problem: 2`. A student may invite the students on its problem, and the postdoc is always invited. The skeptic joins for the critique step.

#### C-64 · Minor · B · The numbers for away mode (a known open detail)

- **Where:** line 1101: "fewer active students, paused in a stated order, and a tighter cap on unseen refinements". Line 1361.
- **Problem:** No numbers are given.
- **Why it matters:** The lab manager applies away mode.
- **Recommendation (mine):** `away.max_students`, `away.pause_order` and `away.unseen_refinement_share`, with defaults of 1, newest first, and 0.1.

#### C-65 · Minor · B · Which tool runs the citation check (a known open detail)

- **Where:** line 550 ("The check runs on the lab side") and line 658 ("The public arXiv and Crossref lookups"). Line 1361.
- **Problem:** No tool is chosen.
- **Why it matters:** Phase 2 builds the check.
- **Recommendation (mine):** One lab-side module calls the arXiv API and the Crossref REST API directly, and caches the results in the library repository.

#### C-66 · Minor · B · Folder and file naming for meeting requests (a known open detail)

- **Where:** line 520: "in a folder for meeting requests". Line 1361.
- **Problem:** No naming is given.
- **Why it matters:** The pings carry the file's path.
- **Recommendation (mine):** `notebook/meetings/requests/YYYY-MM-DD_<problem>_<slug>.md`, with the minutes appended in the same file.

#### C-67 · Minor · B · A bundle of unnamed settings

- **Where:**
  - Line 428: the interval at which the postdoc reads batched requests.
  - Lines 146 and 196: a "turn" for the postdoc's two-turn objection window.
  - Line 356: the deadline for key-finding responses.
  - Line 1088: the hours before a "no progress" ping, and what counts as progress.
  - Line 1095: the time the digest is sent.
  - Line 891: when a problem's calendar-day clock starts.
  - Line 292: "the fraction" for cutting the share of the professor's ideas.
  - Line 1061: "priorities", which are never defined.
  - Line 788: the review budget's setting name.
- **Problem:** Each is a behavior the builder must implement, and none has a name or value.
- **Why it matters:** "Every value has one home" (line 1357).
- **Recommendation (mine):** List them in the interface specification with proposed defaults for the professor to approve.

#### C-68 · Minor · F · The Change history tab is missing

- **Where:** lines 88 and 1426.
- **Problem:** The plan says this tab is for the professor and not needed to build.
- **Why it matters:** Little. It would help settle stale text such as C-60.
- **Recommendation (mine):** Not needed to build.

#### C-69 · Minor · F · The second review's item ids and simulation, and the architecture diagram, are missing

- **Where:** the P-table cites "Second review B1, B2, B3, B4, M2, M4, M6, M11, M13, M14" (lines 1222 to 1227). Line 1503 cites the review's power simulation. Line 573 reads "[embedded content: lab architecture …]".
- **Problem:** None of these is available. The plan says the reviews are not needed (line 32). The diagram, however, is part of Section 9.
- **Why it matters:** The diagram is the only picture of the architecture.
- **Recommendation (mine):** Supply the diagram. Drop the review ids from the P-table, or keep them as labels only.

#### C-70 · Minor · E · Login-node memory is 30 GiB, not 30 GB

- **Where:** line 785: "share 30 GB". PM report line 52: `memory.max=32212254720`, which is exactly 30 GiB (30 × 2³⁰ bytes, about 32.2 GB).
- **Problem:** The difference is negligible.
- **Why it matters:** None in practice.
- **Recommendation (mine):** No action, beyond writing the admission rule in bytes.

#### C-71 · Minor · B · The Claude token file versus Claude Code's way of reading a token

- **Where:** line 625: "The token is kept in a file". Line 720: `claude setup-token`.
- **Problem:** How Claude Code consumes a setup-token inside a container is not stated. If it is read from an environment variable, it appears in `env`, which S19's "printing the environment" step would show to the agent itself. This is my inference and was not checked against the documentation here.
- **Why it matters:** It decides whether S19 can pass as written.
- **Recommendation (mine):** Settle it in S12, and adjust S19's wording to "shows nothing of the lab side other than the agent's own Claude token".

#### C-72 · Minor · E · `.the_lab` state and the poller rely on `bash -lc`, which rebuilds PATH

- **Where:** PM report line 75: "The executor runs Slurm commands through `bash -lc` with a reduced environment, and the login shell rebuilds PATH". Line 1203: "jobs start through a login shell that resets the search path".
- **Problem:** The plan covers Python, but not `podman-hpc` or the lab's own tools on PATH inside job templates.
- **Why it matters:** A job template that calls a tool by bare name may not find it.
- **Recommendation (mine):** Job templates call every program by absolute path.

## Confidence

**Sure.**
- The quoted text and line numbers. Each was copied from the files as they stand on 13 Dec 2026.
- The section mapping.
- The arithmetic in the Appendix: 5.81%, 45.0% under independence, 27.3% against a frozen best (Monte Carlo with 200,000 repetitions, about ±0.1 point), 14.64% and 13.8%, the αᵢ values, the resample counts, the critical values, and the binomial figures for the boundary test.
- The six the_lab.api spot-checks: the permission flag, the login passed to the bridge, the bridge's HTTP transport and `python3`, the worktree links, the poll intervals, and the compute-node callbacks.

**Fairly sure, but reasoning rather than test.**
- Losing the callbacks would not stop completion detection (C-22).
- The GitHub token-rights point (C-32), which comes from general GitHub knowledge, not checked here.
- The fixes proposed for the bootstrap tail and the boundary test.

**Unsure.**
- Claude Code features named in the plan (`crossSessionInbound`, `allowManagedHooksOnly`, `additionalContext` limits, how setup-tokens are consumed). I did not check the documentation.
- NERSC's charging details ("a share of a node in quarters", the shared queue's fraction).
- Every Frontier fact, because the report is missing.
- Whether the launcher's `--no-worktree` option makes clones work without a patch (C-06).

**Not covered.** Disagreements inside the three missing tabs and the Frontier report. This pass covers only the plan and the Perlmutter report.

**Severity judgments are mine.** "Blocker" means I could not write the affected part without an answer. Others may weigh items differently.

## Connections

- **Online error control.** The alpha-spending rule in Section 6 is one member of a family of sequential testing methods. Alpha-investing (Foster and Stine, 2008, which the plan cites) and LORD-type online false-discovery-rate rules (Javanmard and Montanari, 2018, also cited) spend error budget adaptively and keep more power when many candidates fail. This matters most for the low-seed projects (C-14).
- **Bootstrap accuracy in the tails.** The coverage error of percentile bootstrap bounds grows as the level shrinks, and the number of resamples does not fix it. This is standard; see Hall (1992), *The Bootstrap and Edgeworth Expansion*, Springer, which I cite as a general reference without a specific equation. It is the reason for C-14 and the "measure at small levels by simulation" recommendation in C-34.
- **Leaking through ranks.** C-11 is the leaderboard form of the "reusable holdout" problem studied by Dwork et al. (2015, *Science* 349, "The reusable holdout"). Their remedy, adding noise and thresholding the answers, is an alternative to rounding. This is my connection, not the plan's.

## Appendix: the statistics script and its output

Run with `/pscratch/sd/k/khegazy/projects/autoresearch/venvs/consistency/bin/python` (NumPy 2.5.5, SciPy 1.18.1).

```python
import numpy as np
from scipy import stats

a = 0.05
print("1) P(t4>2) =", stats.t.sf(2, 4), " normal P(Z>2) =", stats.norm.sf(2))
p = stats.t.sf(2, 4)
print("2) 1-(1-p)^10 =", 1 - (1 - p) ** 10)
# frozen best, 10 challengers, 3 seeds each, pooled-SE t > 2 (one-sided, challenger better)
rng = np.random.default_rng(0)
N = 200000
best = rng.standard_normal((N, 3))
ch = rng.standard_normal((N, 10, 3))
mb = best.mean(1)
vb = best.var(1, ddof=1)
mc = ch.mean(2)
vc = ch.var(2, ddof=1)
t = (mb[:, None] - mc) / np.sqrt(vb[:, None] / 3 + vc / 3)
print(
    "   frozen-best sim: per-comparison",
    (t > 2).mean(),
    " any of 10",
    (t > 2).any(1).mean(),
)
print(
    "   if margin = 2*SE(single mean): P(t4 > 2/sqrt2) =", stats.t.sf(2 / np.sqrt(2), 4)
)
i = np.arange(1, 10**7 + 1)
print(
    "3) sum 6/(pi^2 i^2), i<=1e7 =",
    (6 / np.pi**2 / i**2).sum(),
    " alpha_1/alpha =",
    6 / np.pi**2,
)
H = (1 / np.arange(1, 11)).sum()
print(
    "4) alpha*H10 =",
    a * H,
    "; exact FWER if independent =",
    1 - np.prod(1 - a / np.arange(1, 11)),
)
for k in (1, 10, 20, 100):
    ai = a * 6 / (np.pi**2 * k**2)
    print(
        f"5) i={k}: alpha_i={ai:.3e}, 20/alpha_i={20 / ai:,.0f}, z={stats.norm.isf(ai):.2f}, t4={stats.t.isf(ai, 4):.1f}, t8={stats.t.isf(ai, 8):.2f}, t18={stats.t.isf(ai, 18):.2f}"
    )
for pp in (0.05, a * 6 / np.pi**2):
    se = np.sqrt(pp * (1 - pp) / 400)
    lo, hi = stats.binom.ppf([0.025, 0.975], 400, pp) / 400
    within = stats.binom.cdf(np.floor(400 * (pp + 0.01)), 400, pp) - stats.binom.cdf(
        np.ceil(400 * (pp - 0.01)) - 1, 400, pp
    )
    print(
        f"6) p={pp:.4f}: SE={se * 100:.2f} pts, 95% range [{lo * 100:.2f},{hi * 100:.2f}]%, P(within 1 pt)={within:.2f}, n for 2SE=1pt: {4 * pp * (1 - pp) / 1e-4:.0f}"
    )
ai = a * 6 / (np.pi**2 * 400)
print("   expected acceptances in 400 at alpha_20:", 400 * ai)
for k in (3, 10):
    print(
        f"7) k={k}: 2*sigma threshold in SD(diff of means) units = {2 / np.sqrt(2 / k):.2f}, null exceed prob={stats.norm.sf(2 / np.sqrt(2 / k)):.1e}"
    )
import math

print(
    "8) two separate jobs: Perlmutter",
    2 * math.ceil(10 / 4),
    "nodes; Frontier",
    2 * math.ceil(10 / 8),
    "; one job: Perlmutter",
    math.ceil(20 / 4),
    "Frontier",
    math.ceil(20 / 8),
)
```

Output:

```
1) P(t4>2) = 0.05805826175840778  normal P(Z>2) = 0.022750131948179195
2) 1-(1-p)^10 = 0.4501548320408605
   frozen-best sim: per-comparison 0.058178  any of 10 0.273495
   if margin = 2*SE(single mean): P(t4 > 2/sqrt2) = 0.11509982054024945
3) sum 6/(pi^2 i^2), i<=1e7 = 0.9999999392072927  alpha_1/alpha = 0.6079271018540267
4) alpha*H10 = 0.1464484126984127 ; exact FWER if independent = 0.13794592458350197
5) i=1: alpha_i=3.040e-02, 20/alpha_i=658, z=1.88, t4=2.6, t8=2.18, t18=2.00
5) i=10: alpha_i=3.040e-04, 20/alpha_i=65,797, z=3.43, t4=9.8, t8=5.45, t18=4.15
5) i=20: alpha_i=7.599e-05, 20/alpha_i=263,189, z=3.79, t4=14.0, t8=6.70, t18=4.77
5) i=100: alpha_i=3.040e-06, 20/alpha_i=6,579,736, z=4.52, t4=31.5, t8=10.46, t18=6.30
6) p=0.0500: SE=1.09 pts, 95% range [3.00,7.25]%, P(within 1 pt)=0.70, n for 2SE=1pt: 1900
6) p=0.0304: SE=0.86 pts, 95% range [1.50,4.75]%, P(within 1 pt)=0.75, n for 2SE=1pt: 1179
   expected acceptances in 400 at alpha_20: 0.030396355092701336
7) k=3: 2*sigma threshold in SD(diff of means) units = 2.45, null exceed prob=7.2e-03
7) k=10: 2*sigma threshold in SD(diff of means) units = 4.47, null exceed prob=3.9e-06
8) two separate jobs: Perlmutter 6 nodes; Frontier 4 ; one job: Perlmutter 5 Frontier 3
```

**Derivations behind the checks.**

1. **The t statistic.** With n = 3 seeds per side and equal sample sizes, the Welch standard error sqrt(s₁²/3 + s₂²/3) equals the pooled standard error. Under normal, equal-variance noise the statistic is t-distributed with 2n − 2 = 4 degrees of freedom. So P(accept noise) = P(t₄ > 2) = 0.0581.
2. **The alpha-spending levels.** The sum over i of 6/(π²i²) is (6/π²)·(π²/6) = 1, which is the Basel sum. So the sum of αᵢ is α. By the union bound this holds whatever the dependence between tests, provided each test is exactly at level αᵢ.
3. **Dividing alpha by the count.** The sum over i = 1 to M of α/i is α·H_M, where H_M is the M-th harmonic number. H₁₀ = 2.92897, so the bound is 0.1464.
4. **The resample count.** At i = 20, 20/αᵢ = 20π²·400/(6α) = 263,189.
