---
kind: questions
area: build
status: living
opened: 2026-12-13
---

# Open questions for the owner

Each question has an id, the agent that asked, the explanation, the options and a
recommendation. Work does not wait: until you answer, the build follows the
recommendation or works on something else. Answer inline under **Your answer**; answered
questions move to `answered.md`. Ids are `Q-<area>-<n>`, so questions from different agents
never collide.

---

## Q-STAT-1. The acceptance rule's bootstrap accepts too often: switch to Welch?

- **Asked by:** lead coding agent, 2026-12-13; explained in more detail 2026-12-14.
- **What the rule is for.** Before the lab calls a challenger the new best on a problem, it
  asks whether the improvement could be noise from training seeds. The plan's rule (Section 6,
  steps 1 to 6) runs the challenger and the current best with k seeds each in one batch, scores
  both on the same C evaluation cases, and computes the mean log-ratio of Eq. (1) of the plan,

  $$\Delta = \frac{1}{C}\sum_{c=1}^{C}\left[\frac{1}{k}\sum_{s=1}^{k}\log S^{\mathrm{new}}_{c,s} - \frac{1}{k}\sum_{s=1}^{k}\log S^{\mathrm{best}}_{c,s}\right], \tag{1}$$

  where $S$ is a score (lower is better). A negative $\Delta$ means the challenger is better;
  $\Delta = -0.05$ means about 5% lower error. The challenger is accepted only if a one-sided
  upper confidence bound $U$ on $\Delta$ lies below $-\delta$, where $\delta$ is the smallest
  improvement you care about.
- **What "level" means.** Take a challenger that is better by exactly $\delta$, the borderline
  case. The level is the chance that the rule accepts it as a real improvement. Candidate $i$
  on a problem gets the level
  $$\ell_i = \alpha \cdot \frac{6}{\pi^2 i^2}, \tag{2}$$
  and because $\sum_{i\ge 1} 6/(\pi^2 i^2) = 1$, the levels add up to $\alpha$. That sum is
  the plan's guarantee: over every candidate a problem ever sees, the chance of any false
  acceptance stays below $\alpha$. It holds only if each test really accepts at its own
  level $\ell_i$ or less.
- **What I found.** In simulation, the plan's bootstrap (step 4: resample seeds and cases,
  read off the bound) accepts the borderline challenger more often than its level. Welch's
  test, which the plan already uses below about 8 seeds (step 6), does not. With
  $\alpha = 0.05$ and $\delta = 0.05$:

  | Candidate | Level | Seeds per arm | Cases | Bootstrap accepts | Welch accepts |
  | --- | --- | --- | --- | --- | --- |
  | 1 | 0.0304 | 10 | 8 | 0.0425 (1.4 x) | 0.0283 |
  | 1 | 0.0304 | 20 | 8 | 0.0395 (1.3 x) | 0.0313 |
  | 1 | 0.0304 | 10 | 30 | 0.0543 (1.8 x) | 0.0281 |
  | 6 | 0.00084 | 10 | 8 | 0.00325 (3.8 x) | 0.00085 |

  The candidate-1 rows are from 4,000 bootstrap runs each (standard error 0.0027, so the
  excess is 3 to 9 standard errors); the candidate-6 row is the adversarial review's, from
  20,000 runs. The simulated scores share a case effect between the two arms, as real
  evaluation cases do. Full set-up: `docs/notes/issues/bootstrap_acceptance_is_anti_conservative.md`.
- **Why it happens (my derivation; it matches the measurements roughly).** In this setting
  the case effects cancel in Eq. (1), so the seeds carry the noise, and the question is how
  wide the bound is compared with the true spread of $\hat\Delta$. Two things make the
  bootstrap bound too narrow.
  1. *The spread is underestimated.* A resample draws k values with replacement from the k
     observed ones, so its variance uses divisor k, not k - 1. The bootstrap standard error
     of a mean is therefore
     $$\mathrm{SE}_{\mathrm{boot}} = \sqrt{\tfrac{k-1}{k}}\;\frac{s}{\sqrt{k}}, \tag{3}$$
     where $s$ is the usual sample standard deviation: 5% too small at $k = 10$.
  2. *The tails are too thin.* The percentile bound behaves like the estimate plus a normal
     quantile $z_{\ell}$ times $\mathrm{SE}_{\mathrm{boot}}$. With the spread itself
     estimated from few seeds, the right multiplier is a Student-t quantile, which is larger:
     at level 0.0304 and 18 degrees of freedom it is 2.00, against $z = 1.88$; at level
     0.00084 it is 3.69 against 3.14. The gap grows as the level shrinks, which is why later
     candidates are hit harder.

  Together, the rate at the borderline is about
  $$P\left(T_{2k-2} > z_{\ell}\sqrt{\tfrac{k-1}{k}}\right), \tag{4}$$
  where $T_{2k-2}$ is a Student-t variable with $2k - 2$ degrees of freedom. Eq. (4) gives
  0.046 for candidate 1 with 10 seeds (measured 0.043 and 0.054), 0.038 with 20 seeds
  (measured 0.040), and 0.0040 for candidate 6 with 10 seeds (measured 0.0033). It does not
  explain why 30 cases accept more often than 8; I have not traced that part.
- **Why it matters.** At candidate 1 the excess is modest: a nominal 3% becomes 4 to 5%. But
  the guarantee of Eq. (2) is a sum over all candidates, and the excess grows as $\ell_i$
  shrinks: 3.8 times at candidate 6, measured, and about 14 times at candidate 20 by the
  review's estimate (not measured). Summed over 200 candidates, the review estimates a total
  false-acceptance chance near 0.16 instead of 0.05. The more candidates a problem sees, the
  more the promise "false wins stay below alpha" fails.
- **Options.**
  - **(a) Welch's t-test at every seed count** (Welch, 1947, Biometrika 34, 28-35). Average
    each seed's log scores over the cases, then compare the two sets of k per-seed values
    with a t-test that allows unequal spreads. It uses the t quantile and the unbiased
    spread, so it avoids both causes above, and it held its level in every row measured
    (slightly below it, which is the safe side). It treats the evaluation cases as fixed:
    it asks whether the challenger is better *on these cases*. Whether that carries over to
    new cases is checked separately, by the hidden full evaluation. Code change: small; the
    rule already has this path.
  - **(b) A studentized bootstrap (bootstrap-t)** (Efron and Tibshirani, 1993, *An
    Introduction to the Bootstrap*, Chapman & Hall). Each resample's estimate is divided by
    its own standard error, which corrects the tails. It keeps resampling cases, so it also
    reflects case-to-case variation. More code, more computation at small levels (the plan
    already draws $20/\ell_i$ resamples), and its accuracy at levels near $10^{-4}$ is not
    established for 10 to 20 seeds.
  - **(c) Keep the bootstrap with a stricter level**, for example dividing $\ell_i$ by a
    factor measured in simulation. Simple, but the factor depends on the seed count, the
    noise and the candidate number, so it would have to be re-measured for each project.
- **Recommendation:** (a). It is the simplest correct option, the code already has it, and it
  holds its level. Until you answer, the code keeps the plan's rule, and two tests marked as
  expected failures record the problem so it cannot be forgotten.
- **Related findings of the consistency pass (C-14, C-34):** the plan's "45% chance of a
  false win in 10 candidates" assumes independent comparisons; against one shared best a
  simulation gives 27%. At later candidates the rule has almost no power (with 3 seeds,
  candidate 20 needs t > 14). And the graduation boundary test of 400 comparisons is too
  small to check "within one point": about 1,900 are needed for 95% confidence.
- **Your answer:**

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
  - **(a)** Keep the cap, renamed to *unseen new approaches*: count, in node-hours, trials of
    approaches agreed or amended after the last digest you marked read, excluding the
    baseline; 20% of the problem's node-hour pool (10% when away); reset only when you mark a
    digest read. "Refinement" stays only as Stage 3's name, in ScientistTwo's sense, and
    tuning and fixing belong to Stage 2's Engineer verdict. This is what the specification
    already builds provisionally (gate 8), so it costs no new code. Work on approaches you
    have seen never waits; new approaches wait when you are busy.
  - **(b)** ScientistTwo's definition: count only *evolved* approaches, those that build on an
    earlier approach with a screening verdict. Fewer waits than (a), but the link is written
    by the agent, so the cap is easy to avoid, and fresh approaches, where a missed direction
    change is most likely, are not counted.
  - **(c)** Remove the category and the cap. Only the direction-change test makes work wait;
    pools, allocations and large-compute approvals bound the rest. Least code and none of
    your attention, but if the test misses a direction change, agents can spend the whole
    pool on it before you see it, and it reverses your 14 Dec setting.
  - **(d)** Count every trial, as the text literally says. The lab halts at 20% of each pool
    until you read a digest.
  - **Separately:** the settings `refinement.candidates_per_round`, `max_rounds` and
    `stop_after_successes` copy ScientistTwo's round limits, but nothing reads them. Keep and
    enforce them as a limit on evolved approaches per round, or remove them.
- **Recommendation:** (a), and remove the unused round settings. The choice between (a)
  and (c) is how much you trust the direction-change test; (a) keeps a net that does not
  depend on an agent classifying its own work. This is a research agent's judgement, not a
  measurement.
- **Your answer:**

## Q-PLAN-4. The consistency-pass items that still need you (13 of 72)

- **Asked by:** consistency-pass agent, filed by the lead coding agent, 2026-12-13; reduced
  and explained 2026-12-14 from `research/2026-12-14_consistency_pass_status.md`.
- **Explanation:** Three research agents checked all 72 items against what was specified and
  built since 13 Dec. 46 are settled, 4 are moot, and 9 could be settled without you (three
  are applied, the rest go into spec revision 6 or are one-line fixes to your plan file). The
  13 below need you. For each: the problem, an example of when it bites, the options, and a
  recommendation. The status note has the full evidence under each item id.
- **Already asked elsewhere** (answer there):
  - **C-03**, the refinement cap: Q-PLAN-2. **C-40**, the test problem's compute ceiling:
    Q-PLAN-5 item 4. **C-41**, credentials: the Claude token is Q-SEC-1; Slack and email are
    Q-PLAN-5 item 3; GitHub is C-32 below; a Weights & Biases key is needed only from Phase 2.
- **Inputs or a test, not choices:**
  - **C-39, the Frontier site report.** Needed only before Phase 7 (Frontier). Supply it or
    run the Frontier site test then.
  - **C-55, reaching the lab's login node from your laptop.** The console and the postdoc's
    terminal live on one named login node, but `perlmutter.nersc.gov` sends you to a random
    one. A two-minute test: add a `Host` entry to your laptop's `~/.ssh/config` with
    `HostName <the lab's node>` and `ProxyJump perlmutter.nersc.gov`, run the forwarding
    command `autoresearch status` prints, and open `http://localhost:8765`. Tell me whether it
    worked.
- **New choices:**
  - **C-23, how the lab reads your Claude usage. Important.** The lab pauses agents at 95% of
    your plan's limits, and only the lab's own reading (or your `resume`) may unpause them,
    because agents could write a false file. Claude Code's documentation says a `claude setup-token`
    token, the kind planned for the agents (Q-SEC-1), does not get the usage report by default.
    *When it bites:* the weekly window reaches 95% on Saturday; the limit resets Monday, but
    the lab's reading returns nothing, so agents stay paused until you type `resume`.
    *Options:* (a) take the lab's reading with your own interactive login on the login node,
    outside every container; (b) give the lab its own full login (a separate seat, Q-SEC-1
    option b); (c) no lab reading: every unpause is yours. *Recommendation:* check first in
    the supervised session (proof S13) what the token really gets; then (a) for Phase 1 and
    (b) before week-long runs. Issue `usage_reading_needs_profile_scope.md`.
  - **C-58, a candidate needs more jobs than the build allows.** As built, each arm of a full
    evaluation runs 10 seeds packed 4 to a job, so a candidate is 6 jobs, but the build's cap
    is 4 jobs in all and rule 6 reserves only 2. *When it bites:* the first nomination in the
    test lab either waits forever or runs in waves while no student can start a job.
    *Options:* (a) 8 seeds per arm during the build, so a candidate is exactly 4 jobs (less
    statistical power); (b) keep 10 and run in waves; (c) one multi-node job per arm (Phase 2
    work). *Recommendation:* (a) for the build; in every case the tool refuses clearly when a
    candidate cannot fit. Issue `candidate_needs_more_jobs_than_the_cap.md`.
  - **C-14, the acceptance rule's bar rises fast with each candidate.** To keep the chance of
    any false acceptance below alpha, candidate *i* is tested at a level that shrinks like
    1/*i*². With Welch's test, to be accepted 80% of the time a challenger must beat the best
    by delta plus this many seed-to-seed standard deviations:

    | Seeds per arm | Candidate 1 | Candidate 5 | Candidate 10 |
    | --- | --- | --- | --- |
    | 3 | 2.9 | 6.9 | 9.9 |
    | 10 | 1.3 | 2.0 | 2.3 |

    *When it bites:* a project with hour-long trials affords about 3 seeds and stops
    accepting anything after a few candidates. *Options:* (a) keep the plan's levels (the
    spec caps a problem at 10 candidates; the first 10 levels use only 94% of alpha);
    (b) since the cap is 10, give every candidate alpha/10 (then 1.7 deviations at every
    candidate with 10 seeds: harder for candidate 1, easier from candidate 3 on);
    (c) control the expected share of false acceptances instead of the chance of any
    (online false-discovery-rate control, Javanmard and Montanari, 2018, arXiv:1603.09000):
    more power, a weaker promise; (d) more seeds for long-trial projects. *Recommendation:*
    (a) for the test lab; decide per project when you set its rule.
  - **C-34, the graduation boundary test is too small and, as worded, degenerate.** It runs
    the baseline against a copy whose scores are better by exactly delta and checks the
    acceptance rate is "within about one point" of the stated level, over 400 comparisons.
    400 comparisons fail a perfectly calibrated rule a quarter to a third of the time, and catch a
    rule that accepts 1.4 times its level (as the bootstrap does, Q-STAT-1) only 26% of the
    time. The "copy" must be an independent re-run with scores multiplied by e^(-delta), not
    the same runs shifted (that is a wording fix). Fresh runs cost about 75 node-hours.
    *Options:* (a) run about 200 baseline seeds once (about 2 node-hours) and draw thousands
    of comparisons from them, judged with an exact binomial interval (the reuse makes the
    interval somewhat too narrow); (b) 1,200 to 2,000 fresh comparisons (225 to 375
    node-hours); (c) keep 400 fresh, with an exact interval (catches only gross errors).
    *Recommendation:* (a).
  - **C-12, what the postdoc writes while you are attached.** Items the postdoc writes while
    your terminal is attached count as yours unless you click "not mine", and items that are
    yours are protected (agents cannot edit their claims; cutting their budget waits for
    you). *When it bites:* you leave the terminal attached overnight, and everything the
    postdoc writes until morning is protected as yours. *Options:* (a) as specified;
    (b) nothing counts as yours until you confirm it in the console (one click per item);
    (c) count you present only if your terminal had input in the last 30 minutes (untested:
    relies on tmux reporting a client's last activity). *Recommendation:* (c), else (b).
  - **C-32, GitHub identity for the lab's pull requests (Phase 2).** On GitHub the right to
    push a branch is the same permission that allows merging ("Contents: write"), unless
    `main` is protected. *Options:* (a) a machine account for the lab (GitHub allows one free
    one) with a token limited to the project repository, and `main` protected so only your
    review merges; (b) your own account with a protected `main` (the history then mixes you
    and the lab); (c) no token: the lab writes the branch and you open the pull request.
    *Recommendation:* (a) for real projects; protect this repository's `main` now (it is on
    your to-do list).
  - **C-45, the cap on long agent-to-agent exchanges.** You decided four rounds per request,
    which the postdoc may extend; the spec adds "at most two extensions" (12 rounds), after
    which the request goes to your digest with the postdoc's last answer standing.
    *Options:* (a) keep the two-extension cap; (b) no cap, bounded only by tokens.
    *Recommendation:* (a): it changes no outcome and makes sure you see long disputes.
  - **C-53, where the notebook and library are copied off Perlmutter.** Both live only in
    your Perlmutter home; if it is lost, every lab record goes with it. *Options:* (a) your
    laptop as the hub over SSH, as for the private repository; (b) a private GitHub
    repository (an exception to "nothing through GitHub"); (c) no remote during the build.
    *Recommendation:* (c) now, (a) before the first real project; decide with Q-BACKUP-1.
- **Recommendation:** answer the new choices by id, for example "C-23 a, C-58 a"; any item
  you leave unanswered is built on its recommendation, which I record in the build log first.
- **Your answer:**

## Q-SEC-1. A Claude credential for agents in containers, and approval for the first test turn

- **Asked by:** lead coding agent, 2026-12-13.
- **Explanation:** Proof S12 of the plan (a logged-in agent completes one reply and one tool
  call inside its container) is the biggest unknown left: if it fails, the container design
  changes. An agent in a container cannot use your interactive login, which lives in your
  home folder that no container mounts. The plan's route is a one-year token made with
  `claude setup-token` (NERSC's Claude Code page recommends it for sessions without a
  browser), stored on the lab side and given only to Claude Code inside each container.
  Agents have full internet access, so anything mounted into a container could be uploaded;
  the plan accepts this for the token alone and replaces it on a schedule.
- **What I need:** (1) that you run `claude setup-token` yourself and save the token in
  `projects/autoresearch/private/secrets/claude_token` with permissions 600 (readable only
  by you); and (2) your approval for me to run a short, supervised test in this session: one
  container, one prompt, one tool call, then stop, using your subscription for a few
  thousand tokens. No agent runs unattended until Phase 1.
- **Options:** (a) as above; (b) use a separate Claude account or seat for agents, so
  agent usage and a leaked token never touch your own seat; (c) defer S12.
- **Recommendation:** (a) for the test. Consider (b) before real projects, because a token
  inside a container with internet access is the one secret the walls cannot protect.
- **Your answer:**

## Q-PLAN-5. Approvals the build will need later

- **Asked by:** lead coding agent, 2026-12-13 (from the build-order review, finding 10).
- **Explanation:** None of these blocks work now. Each will block a later package if it
  arrives late, so they are asked together, now.
  1. **Unattended runs.** Your go-ahead, separately, for S2 (one hour), S9 (one day) and S5
     (one week) in WP11. S5 uses your Claude seat for a week, and the lab pauses its own
     use at 95% of the seat's limit; Q-SEC-1's option of a separate seat matters here.
  2. **Branch protection and identities.** The setup checklist (Step A3) asks for branch
     protection on `main` of this repository and of the test-project repository before any
     agent starts, a GitHub machine account for the lab manager, and a separate merge
     identity for the stand-in professor (C-32).
  3. **Pings.** A Slack webhook and an email route, or a decision that Phase 1 uses only
     the file inbox (C-41).
  4. **Compute ceiling.** The test's total in GPU node-hours (C-40), which fixes WP9b's
     budgets and WP11's length.
- **Recommendation:** (1) decide when WP9g passes; I will ask again then. (2) Turn on
  branch protection for `main` now (listed in `github/todo.md`); defer the machine
  account to WP9a. (3) File inbox only for Phase 1. (4) 50 GPU node-hours for Phase 1,
  revised after WP6 measures the trial time. This number is my guess, not a measurement.
- **Your answer:**

## Q-ENV-4. Does the 3-agent limit count the lab's own agents?

- **Asked by:** lead coding agent, 2026-12-13 (from the build-order review, finding 11).
- **Explanation:** Your build instructions allow at most 3 subagents at once
  (paraphrased; the original wording is in the first build message). Phase 1 runs at least
  four Claude sessions of the lab itself (a postdoc, two students, a stand-in professor).
- **Options:** (a) the limit is for the build's own subagents; the lab's sessions under
  test do not count; (b) everything counts, so Phase 1 runs with a smaller cast or no build
  subagents at the same time.
- **Recommendation:** (a), and while a lab test runs I keep at most one build subagent,
  to leave login-node memory for the lab (the node has about 30 GiB, shared).
- **Your answer:**

## Q-SPEC-1. Approve the interface specification (WP2a)

- **Asked by:** lead coding agent, 2026-12-13.
- **Explanation:** The interface specification (`plans/interface_spec.md`) fixes the
  layout, configuration, records, trial states, lab tools and proxy that WP4, WP5, WP7 and
  later packages are built against. It was drafted, reviewed adversarially
  twice (`research/2026-12-13_review_interface_spec.md`, 19 findings;
  `research/2026-12-13_review_interface_spec_rev1.md`, a second pass on the fixes) and
  revised after each; the changelogs at its end map findings to sections. The build continues on it
  (D-018). The choices that most need you are listed once, in its section "Decisions to
  review first" (16 items; cited by name below, because numbers change between revisions). The ones that change an earlier decision or rule, or accept a risk, are:
  1. "Private material is copied per run": private material is copied into each run, never mounted. This amends D-013's
     wording ("mounted into no container") without weakening it.
  2. "Failed seeds": a seed that fails twice leaves the candidate not judged, and a candidate not
     judged spends no part of alpha. The alpha accounting is the agent's reasoning, not a
     source.
  3. "Candidate reservation" and `jobs.total_max`: during the build, students' jobs and
     the lab's jobs share the cap of 4, first
     come first served, so a student waiting on the cap can infer that lab jobs run.
  4. "Hidden results are released at fixed times": hidden-run verdicts are released hourly (`verdict_release_hours` = 1), so
     an evaluation's finish time leaks about 2 bits per candidate; daily release would
     remove those bits but allow each student about one verdict a day.
  5. "Running a peer's code is an accepted risk": an agent that runs a peer's code in its own container lets that code act as
     itself through the proxy; accepted for Phase 1 with a logged proxy and a role-prompt
     rule (run peer code only as trials).
- **Options:** (a) approve as is, with later changes by your comments; (b) approve WP2a
  sections only and hold WP2b for review; (c) hold everything for your review.
- **Recommendation:** (b). The pull request for the specification is the place to comment;
  merging it is the approval.
- **Your answer:**

## Q-ENV-5. How should the lab keep agents and trials from filling the scratch quota?

- **Asked by:** lead coding agent, 2026-12-13 (from the WP3b-1 and WP5 reviews).
- **Explanation:** Agents' clones and homes, and running trials' `out/` and logs, live on
  your scratch space, which has one quota per user. The lab's own state on scratch shares
  that quota. One agent or one trial that writes without limit would make every later write
  of the lab fail. No podman flag limits a bind-mounted folder, and Perlmutter scratch has no
  per-folder quota (reasoning from the podman and NERSC documentation; not measured).
  Details: `docs/notes/issues/agent_folder_quota.md` and
  `docs/notes/issues/trial_output_is_unbounded_on_scratch.md`.
- **Options:**
  (a) The lab enforces limits itself: the trial supervisor keeps only the tail of each log
  through a pipe and kills the container once `out/` passes the template's `max_bytes` or a
  file count; `serve` measures each agent's clone and home on its watchdog cycle and pauses
  the agent past a limit (a new `lab_manager` setting). Some code in 9b and 9c.
  (b) Only measure and alert: the owner is pinged, nothing is stopped. Least code, but a fast
  writer can fill the quota between two checks.
  (c) Put agent and trial folders on a filesystem with its own quota (for example a loop-
  mounted image file). Strong isolation, but needs privileges the lab does not have.
- **Recommendation:** (a). The build continues on it; the limits are set provisionally and
  measured in the test lab.
- **Your answer:**

## Q-ENV-6. Should each trial get a memory limit?

- **Asked by:** lead coding agent, 2026-12-13 (from the WP5 review).
- **Explanation:** Several trials share one GPU node's job. Today a trial has no memory
  limit of its own, so one trial that allocates without bound could make the kernel kill
  its siblings. Its `/tmp` is memory-backed (8 GiB at most), which counts against memory too.
  The trial's process limit is 4096. These numbers are provisional.
- **Options:** (a) `--memory` per trial = the job's memory divided by the number of trials
  in it, so one trial cannot take a sibling's share (a few lines in `trial.py`, measured in
  S17); (b) no per-trial limit, relying on Slurm's limit for the whole job, which protects
  the node but not the siblings.
- **Recommendation:** (a), with the per-trial share checked in the S17 packing test. This is
  my reasoning; I have not measured how podman-hpc's memory limit interacts with Slurm's on
  compute nodes.
- **Your answer:**

## Q-SESS-1. Should the postdoc (or another fixed role) be replaceable?

- **Asked by:** lead coding agent, 2026-12-13 (from WP9a).
- **Explanation:** The specification's `replace <agent>` command (Section 9, Commands) says
  "stop it and start a fresh agent of the same role". The plan replaces students only, with
  a new generation on the same slot when a problem is finished (Plan, "Fresh students"). WP9a
  built `replace` for students only. The postdoc, skeptic, reviewer and investigator have one
  fixed id each, so a fresh agent would reuse the old one's id, record and the_lab.api
  registration. A postdoc whose conversation has gone bad can still be stopped and started
  again, but that resumes the same conversation.
- **Options:** (a) students only, as built; a postdoc's fresh start is a manual step (stop it,
  move its transcript aside, start it), documented in the operations guide; (b) give fixed
  roles generations too (`postdoc-g2`), which changes every place that addresses `postdoc` by
  name (the proxy's identity table, `role:` addressing, hooks, the console).
- **Recommendation:** (a). The plan gives no reason to replace the postdoc, and (b) touches
  many interfaces for a case nobody has asked for. The spec's wording would change to
  "students only" in revision 5. This is my reasoning, not a measurement.
- **Your answer:**

## Q-PING-1. Should Slack pings put agent text in code spans until a webhook test passes?

- **Asked by:** lead coding agent, 2026-12-13 (from the review of specification revision 5,
  finding R5-7).
- **Explanation:** Pings to Slack carry text that agents wrote (R-SHOW renders it). The lab
  sends it with `"parse": "none"` and link unfurling off, so that a bare URL or `@here` in
  agent text stays plain text. The evidence gathered in revision 5 suggests Slack's incoming
  webhooks may still turn bare URLs into links. The setting `pings.slack_code_spans` puts
  agent text inside code spans, where Slack never makes links or mentions. Code spans are
  slightly harder to read.
- **Options:** (a) `true` by default until a test with a real webhook shows `parse: none`
  is honoured, then `false`; (b) `false` by default, accepting that a link in agent text may
  be clickable in Slack until that test.
- **Recommendation:** (a), so the rule fails closed. The specification now says `true`
  (revision 5); the build follows that until you answer. This is my reasoning; no webhook
  was tested.
- **Your answer:**

## Q-BACKUP-1. Should the nightly backups also be copied off Perlmutter?

- **Asked by:** lead coding agent, 2026-12-13 (from WP12, `docs/design/backup.qmd`).
- **Explanation:** `serve` writes a dated backup of the lab's state and both the_lab.api stores
  every night to `private/<lab>/backups/` on your Perlmutter home, and keeps 14. They are in
  no git repository. A loss of home (or of the folder) loses the backups with the lab.
- **Options:** (a) leave it during the build; (b) copy the newest backup to your laptop each
  night with `rsync` over SSH, as the plan does for the private repository (Plan L1034).
- **Recommendation:** (a) for the build, (b) before the first real project. The backups hold
  credentials (proxy tokens, the servers' admin login), so the laptop copy must stay private.
- **Your answer:**

## Q-ENV-7. Home is 95% full: where should backups live?

- **Asked by:** lead coding agent, 2026-12-13 (from WP12).
- **Explanation:** `myquota` on 13 Dec 2026 showed home at 38.0 of 40.0 GiB (95%), after I
  removed about 0.9 GiB of stray virtual environments that build agents had left in the
  worktrees. The rest is your own files. NERSC grants home quota increases only in "extremely
  unusual circumstances" (NERSC documentation, Global Homes). The spec puts each lab's
  private repository and its nightly backups on home, because home is never purged.
  Fourteen hard-linked backups cost little when little changes, but a real lab's
  `.the_lab/` size is not yet measured. If home fills, `serve`'s durable writes fail.
- **Options:** (a) keep `backups/` on home and free space; (b) move `backups/` to a project
  (CFS) folder, which is not purged; (c) keep it on home and measure at the end of Phase 1.
- **Recommendation:** (c) for the build, and free a few GiB of home before Phase 1 runs
  unattended. This is my reasoning; the real backup size is unmeasured.
- **Your answer:**

## Q-BUDGET-1. What does a trial's budget check compare: its share of the job, or the whole job?

- **Asked by:** lead coding agent, 2026-12-13 (from WP9b and its review).
- **Explanation:** Several trials (seeds) share one GPU node's job. Before a job's accounting
  arrives, the lab reserves its whole size (nodes × walltime) against the student's budget. WP9b
  divides that among the job's trials: each trial's reserved size is its share, rounded up, and
  `budget.per_trial` is compared with that share, while `budget.per_batch` is compared with the
  whole job. Since the review, cancelling some trials before they start no longer shrinks what
  the job reserves. One consequence: submitting four seeds and cancelling three leaves one trial
  holding a whole node, without a `per_trial` approval; `per_batch` still bounds the money.
- **Options:** (a) the share, as built, with the spec stating that `per_batch` bounds the money;
  (b) the whole job per trial, more conservative, which charges a one-seed and a four-seed call
  the same per trial and makes `per_trial` approvals more frequent.
- **Recommendation:** (a). The reviewer agrees. This is a judgement about incentives, not a
  measurement.
- **Your answer:**

## Q-CTRL-1. How does the lab ask an agent to wind down before a `stop`?

- **Asked by:** WP9c builder, 2026-12-13; written up by the lead coding agent.
- **Explanation:** The spec says `stop` winds each agent down before ending it, but names no
  channel. 9c sends a message from the `lab_manager` identity through the_lab.api asking the
  agent to save its work and then `touch ~/.lab/wound_down.<nonce>`. The lab watches for that
  file (without following links) for `stop_grace_minutes`, then ends the container. If the
  message is refused, the agent is ended at once.
- **Options:** (a) the message and nonce file, as built; (b) typing the request into the agent's
  terminal, rejected because a typed Enter can answer a pending permission prompt; (c) a lab
  tool `wound_down` that the agent calls, which needs package 14's tools.
- **Recommendation:** (a) now, and move to (c) when package 14's lab tools exist, because a tool
  call is logged and cannot be confused with an ordinary file.
- **Your answer:**

## Q-CTRL-2. What should the lab do when the login node runs low on memory?

- **Asked by:** WP9c builder, 2026-12-13; written up by the lead coding agent.
- **Explanation:** The watchdog measures free memory as the smaller of the kernel's
  `MemAvailable` and the tightest cgroup limit above the lab manager. On the login node this was
  23.8 GiB (the user slice's 30 GiB limit) while `MemAvailable` was 382.6 GiB. Below the
  configured floor it emits the event `lab.memory_pressure` and does nothing else.
- **Options:** (a) the event only, as built; (b) also pause the newest student; (c) stop it.
- **Recommendation:** (a), then add (b) once the event has been seen in real use, so the
  threshold is set from evidence rather than guessed.
- **Your answer:**

## Q-CTRL-3. Should a pause end the agent's container, or freeze it?

- **Asked by:** WP9c builder, 2026-12-13; written up by the lead coding agent.
- **Explanation:** 9c's pause ends the container (SIGTERM, then 10 s) and records the agent
  `paused`. A resume starts it again, and Claude Code resumes its saved conversation. The
  alternative, `podman pause`, freezes the processes in place, but it is unmeasured whether it
  works rootless under podman-hpc, and a frozen container still holds its memory.
- **Options:** (a) end the container, as built; (b) `podman pause` after measuring it on
  Perlmutter.
- **Recommendation:** (a). A pause that frees memory is more useful on a shared login node.
- **Your answer:**

## Q-CTRL-4. Should the owner's `resume` restart agents one by one?

- **Asked by:** WP9c builder, 2026-12-13; written up by the lead coding agent.
- **Explanation:** When the usage rule unpauses the lab, agents restart staggered, so they do
  not all spend usage at once. The owner's `resume` restarts every paused agent at once, and also
  clears a usage dispute.
- **Options:** (a) all at once, as built; (b) the same stagger as the usage unpause.
- **Related:** a lab-wide `resume` also restarts agents the watchdog stopped as `crash_loop`
  (three deaths in 6 hours). The spec does not say whether it should; 9c restarts them, with a
  fresh death count. The alternative is to restart them only by `resume <agent>`.
- **Recommendation:** (a), because the owner chose the moment; and restart `crash_loop` agents
  only when named, so a lab-wide resume does not bring back an agent that keeps crashing.
- **Your answer:**

## Q-CTRL-5. Should a failed `replace` stop the whole lab manager?

- **Asked by:** WP9c reviewer, 2026-12-13; written up by the lead coding agent.
- **Explanation:** When the owner replaces a student, the proxy opens a socket for the new
  student while the lab runs. If that socket cannot be opened (for example a full or broken
  sockets folder), the proxy task fails and `serve` shuts the whole lab down, as a test now
  asserts (issue `added_agent_socket_failure_stops_serve.md`).
- **Options:** (a) stop the lab, as built: a proxy that cannot open sockets is unhealthy; (b)
  refuse only the `replace`, leave the new student stopped, and ping the owner.
- **Recommendation:** (b). One student's socket should not end every other agent's work, and
  the owner can retry the `replace`.
- **Your answer:**
