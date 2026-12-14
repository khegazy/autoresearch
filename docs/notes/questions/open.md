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

## Q-PLAN-2. What counts as a "refinement", and should its 20% cap stay? (your direction given; details and the safety net to confirm)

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
- **Options of 14 Dec (superseded by your direction below):** (a) rename the cap to
  "unseen new approaches"; (b) count only evolved approaches; (c) remove the cap; (d) count
  every trial. Details in `research/2026-12-14_refinement_definition.md`.
- **Your direction, 14 Dec 2026 (verbatim), first answer:** "Refinement here has not been
  thought out thoroughly or integrated correctly. The idea is to refine an idea that has
  been accepted. In this lab plan, refinement will start after the acceptance criteria has
  been satisfied. It will still have the 20% cap, but that will only start being used after
  the acceptance criteria was satisfied the first time. Let me know if you think this is a
  good solution that is more faithful to what scientistTwo is trying to do."
- **Your second answer (verbatim):** "The idea here is to refine an approach that was
  accepted so that it's real capability can be compared against new approaches. A new
  approach may be judged better because the old one was not properly tuned." "To avoid
  spending too much time on refinement, there should be at most 3 rounds of refinement. The
  refinement will stop when its budget has run out or after 3 refinement experiments, which
  comes first." "Remove any unused settings." "'acceptance' means the acceptance rule's
  verdict on a candidate."
- **Why this matches ScientistTwo** (Nam et al., 2026, arXiv:2609.19644). The paper revises
  the selected best idea after it has passed, once after the ablations (Section 3.4) and
  once after the review (Section 3.6), and keeps the revision only if it beats the previous
  version (Appendix A.2). The plan's Stage 4 already has this step (Plan L302, verdict
  *Refine*).
- **Stage 3 becomes "Evolution"** (proposal). The plan's Stage 3 copies ScientistTwo's Idea
  Evolver (Section 3.3): after each evaluation round, the evolver reads every earlier
  result, Good and Bad, with its code and the critic's feedback, and proposes new
  ("evolved") ideas, plus one untried idea from the original list to avoid getting stuck
  near one solution. These run through the same evaluation as any idea; the loop stops at 4
  Good ideas or 4 rounds, with 2 candidates per round (Appendix A.2). It runs before
  anything has passed, so under your definition it is ordinary work, not refinement. The
  paper calls it an "evolutionary loop" producing "evolved ideas", and the plan's own
  connections call it tournament selection from evolutionary computing (Plan L1522). Naming
  Stage 3 "Evolution" keeps "refinement" for one meaning only. (The paper's own heading for
  Section 3.3 is "Refining Ideas", so it uses the word for both.)
- **The rule** (spec gate 8a, provisional):
  1. *Start.* A candidate on problem P that the acceptance rule accepts opens one refinement
     of its approach. Before P's first acceptance there are no refinements.
  2. *What counts as refinement work.* The accepted approach and every approach that
     descends from it (idea graph and `builds_on`, as for direction changes, spec Decisions
     row 2), or whose branch contains the accepted candidate's commit.
  3. *Stop.* After `refinement.max_rounds` (3) rounds or when its trials have spent
     `refinement.budget_share` (0.2) of P's pool, whichever comes first. Later trials of it
     are refused.
- **Proposals for the parts you left open (lead agent; I proceed on these):**
  1. *A round, or "refinement experiment".* Screening trials of variants on the selection
     cases (for example a learning-rate sweep), then one comparison batch: the chosen
     version against the current version, `acceptance.seeds` seeds each, run together.
     Three rounds are three such comparisons. Without the screening part, a round would be
     a single configuration, which is very little tuning.
  2. *The budget.* 20% of the pool for each refinement (each accepted candidate), spent
     whether or not you have read a digest. It is a budget, not the old "unseen" cap, so a
     digest read does not renew it.
  3. *Adopting a refined version.* It replaces the current version, as the version new
     approaches are compared against, if its mean log score (Eq. (1)) is lower in the
     comparison batch. It does not go through the acceptance test and takes no candidate
     number. Reason (my reasoning): a stronger reference can only make the lab reject more,
     never accept a false improvement, and the reference is re-run in every acceptance test
     (plan Sec. 6, step 1), so a lucky comparison does not carry over. This also removes the
     concern I raised earlier: refinements no longer use up the later, stricter candidate
     levels. The acceptance claim ("beat the previous best by delta") stays with the
     original candidate.
  4. *Full evaluation.* Rounds compare on the selection cases; the final version gets one
     hidden full evaluation, counted against `budget.problem.full_evals`, which becomes the
     reference record. This spends one full evaluation per refinement instead of three.
- **The safety net** (spec gate 8b, provisional; your choice). The old cap also limited the
  damage if the direction-change test misses a change (Plan L288): two of that test's rows
  rest on the postdoc judging its own work. Narrowing the cap to refinements removed that.
  A net should (i) not depend on an agent classifying its own work, (ii) not stop work you
  have already seen, (iii) not renew while you are away (Plan L1476), and (iv) need little
  code.
  - **(a) Cap on unseen new approaches.** Trials of approaches agreed or amended since the
    last digest you marked read, other than refinements and the baseline, may spend at most
    `budget.unseen_new_share` (0.2) of the pool (`away.unseen_new_share`, 0.1, when you are
    away); then those trials wait for your next digest read. Work on approaches you have
    seen never waits. Meets (i) to (iv); one counter. Cost: when you are busy for days, new
    approaches pause after 20% while everything else continues.
  - **(b) First look per approach.** A new approach may run only its declared first decisive
    test until it has appeared in a digest you marked read. Bounds each approach but not
    their total, and the agent sets the size of its own first test, so it fails (i).
  - **(c) An independent classifier.** The skeptic, with a fresh context, checks each new
    approach against the direction-change table before its first trial; disagreement makes
    it wait. Catches misses before any compute is spent, but is still an agent's judgement,
    which the plan warns drifts (Plan L107), and costs skeptic time on every approach. It
    meets (ii) and (iv) only.
  - **Recommendation:** (a), which is what the spec now provisionally builds. (c) can be
    added later if misses turn out to be common.
- **Settings.** Removed as unused: `refinement.candidates_per_round` and
  `refinement.stop_after_successes` (the evolver's limits, which nothing read),
  `agents.permission_mode` (one allowed value; the code fixes `--permission-mode=auto`), and
  `agents.claude_code_version` (a second copy of the version set in
  `containers/agent/Containerfile`). Renamed: `budget.unseen_refinement_share` and
  `away.unseen_refinement_share` to `budget.unseen_new_share` and `away.unseen_new_share`.
  New: `refinement.max_rounds` 3 and `refinement.budget_share` 0.2. Every other setting has
  a reader in the code or in a spec rule for Phase 2 or 3 (checked 14 Dec, spec rows against
  the spec text and the code of every unmerged branch). Spec row R5-22, log D-039.
- **Later, in spec revision 6** (no change now): the memo's record fields
  `refinements_underway` and `refinements_spent` (built in `records.py`) keep their names
  but list refinements in the new sense; other new work goes in the digest's work list.
- **To confirm:** proposals 1 to 4 above, and the safety net (a), (b) or (c).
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
    rule that accepts 1.4 times its level (as the plan's bootstrap did, Q-STAT-1) only 26% of the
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
