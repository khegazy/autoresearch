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

## Q-PLAN-2. What counts as a "refinement", and should its 20% cap stay? (your direction given; Q1 to Q9 open, see `plans/research_flow.md`)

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
- **Decided by your answers:** only an approach the acceptance rule has accepted is
  refined; refinement stops after 3 rounds or when its budget runs out, whichever comes
  first; unused settings are removed (done: spec row R5-22, D-039).
- **How the lab's research flows,** with figures: `docs/notes/plans/research_flow.md`. The
  items below are labelled Q1 to Q9 in its figures. Each has a recommendation; the build
  follows it until you answer.

**Q1. What is Stage 3 in a lab with no rounds?** The plan's Stage 3 (Plan L265-275) copies
ScientistTwo's evolver (Nam et al., 2026, arXiv:2609.19644, Section 3.3): one pipeline
runs ideas in rounds, and after each round an agent reads all Good results and Bad failure
logs and proposes the next ideas. The lab has no rounds: students work in parallel and
each approach ends at its own time.
- (a) **Keep it as a checkpoint of one student, renamed "Next approach":** when a
  student's approach ends (Bad, rejected, or closed), the student and the postdoc read the
  Good results and Bad logs of everyone on the problem and choose its next approach, which
  may build on others' results, be a seeded idea, or come from the revisit list.
- (b) Drop Stage 3 as a stage and keep only the plan's "Changing course" rule (Plan L196).
- *Recommendation:* (a). It keeps what the evolver adds (reading everyone's results before
  choosing) without rounds.

**Q2. What is one refinement round?**
- (a) **Screening trials of variants on the selection cases (for example a learning-rate
  sweep), then one comparison batch: the chosen version against the current version,
  `acceptance.seeds` seeds each, run together.** Three rounds are three comparisons. The
  approach's own student runs it; Stage 4's one "Refine" after ablation (Plan L302) counts
  as one of the three if any are left.
- (b) One round is one configuration and one comparison. Very little tuning in 3 rounds.
- *Recommendation:* (a).

**Q3. Whose budget does refinement use, and does it renew?**
- (a) **20% of the problem's pool for each accepted candidate, spent whether or not you
  have read a digest; a digest read does not renew it.**
- (b) 20% of the pool in total for all refinements on the problem.
- *Recommendation:* (a). Each new current best deserves a fair tuning; the pool and the
  limit of 10 full evaluations per problem bound the total.

**Q4. How does a refined version become the reference?**
- (a) **If its mean log score (Eq. (1)) is lower than the current version's in the
  comparison batch, it replaces it, with no acceptance test and no candidate number.**
  Reason (my reasoning): a stronger reference can only make the lab reject more, never
  accept a false improvement; the reference is re-run in every acceptance test (plan
  Sec. 6, step 1), so a lucky comparison does not carry over; and refinements do not use
  up the stricter levels of later candidates. The claim "beat the previous best by delta"
  stays with the original candidate.
- (b) It must pass the acceptance rule like any candidate. Small tuning gains below delta
  would then be lost, and each refinement takes a candidate number.
- *Recommendation:* (a).
- **Answered 14 Dec 2026:** "option a" (your reply to the question on Figure 1, whose only
  open choice was Q4). A tuned version replaces the current version if its mean log score is
  lower in the comparison batch, with no acceptance test and no candidate number (spec gate
  8a, R5-26; log D-045).

**Q5. Which cases is refinement judged on?**
- (a) **Rounds compare on the selection cases; the final version gets one hidden full
  evaluation, counted against `budget.problem.full_evals`, which becomes its reference
  record.**
- (b) Every round on the hidden cases: up to 3 of the problem's 10 full evaluations per
  refinement.
- *Recommendation:* (a).

**Q6. Do other students' candidates wait while an approach is refined?**
- (a) **No. A candidate sent during a refinement is tested against the current best's
  version at that moment; the leaderboard records which version it was compared with.**
- (b) Yes, candidates on the problem wait until the refinement ends. Fairer comparisons,
  but students stall, against the lab's asynchronous design.
- *Recommendation:* (a).

**Q7. Is the baseline refined under the same rule?** The plan tunes the baseline with the
same trial budget as a new approach and tunes it again the first time an approach beats
it (Plan L223; the spec makes the tuned baseline the first current best, item C-08).
- (a) **Treat the baseline as the first accepted approach: it is refined at the start,
  under the same limits (3 rounds, 20%), and the "tune again when first beaten" rule is
  dropped.** One rule for every current best.
- (b) Keep the plan's two baseline rules beside refinement.
- *Recommendation:* (a).

**Q8. The safety net for a missed direction change.** The old cap also limited the damage
if the direction-change test misses a change (Plan L288); two of that test's rows rest on
the postdoc judging its own work. Limiting the cap to refinement removed that.
- (a) **A cap on unseen new approaches:** approaches agreed since the last digest you
  marked read, other than refinements and the baseline, may spend at most 20% of the pool
  (10% when you are away); then only they wait for your next digest read. Work you have
  seen never waits. One counter (spec gate 8b, provisional).
- (b) A first look per approach: a new approach runs only its first decisive test until
  you have seen it. The agent sizes that test itself, and nothing bounds the total.
- (c) A fresh-context skeptic checks every new approach against the direction-change test
  before its first trial. Still an agent's judgement, which the plan warns drifts
  (Plan L107), and it costs skeptic time on every approach.
- *Recommendation:* (a).

**Q9. When is the revisit list screened again?** The plan screens the best Bad approaches
again "at a longer budget each round" (Plan L226), but there are no rounds.
- (a) **A student may choose a revisit item as its next approach (Q1), screened at a
  longer budget than before.**
- (b) Every revisit item is screened again at each daily digest.
- *Recommendation:* (a).

- **Your answer:**

## Q-PLAN-4. The consistency-pass items that still need you (C-12, C-14, C-34)

- **Asked by:** consistency-pass agent, filed by the lead coding agent, 2026-12-13; reduced
  and explained 2026-12-14 from `research/2026-12-14_consistency_pass_status.md`.
- **Status, 14 Dec 2026:** your answers to C-32, C-39, C-45, C-53, C-55 and C-58 are in
  `answered.md`; C-23 is merged into Q-SEC-1, as you asked. Three remain.
- **C-14 and C-34, the acceptance rule's statistics.** You asked for a separate explanation
  of Welch's test, of every problem that needs your input, and of better alternatives (which
  could be added to the repository as another rule to choose from), and for C-34 to be
  explained more carefully. Both are explained in
  `docs/notes/research/2026-12-14_acceptance_rule_explained.md`, written for 4 seeds per arm
  (your C-58 answer). The original wording is kept below.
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
    - **Correction, 14 Dec 2026:** the table above was computed with the pooled Student
      t-test, not Welch's test. Welch's values (80% acceptance, in seed-to-seed standard
      deviations beyond delta, at candidates 1, 5 and 10) are 3.27, 10.7 and 18.2 with 3
      seeds; 2.38, 5.23 and 7.18 with 4 seeds; 1.28, 2.02 and 2.33 with 10 seeds. Option (b)
      with 3 seeds needs 6.31, not 4.8; with 4 seeds, 3.76. Recomputed independently by the
      explainer's author and its reviewer (explainer Sections 3.2 and 3.5).
    - **New finding, 14 Dec 2026:** with 4 seeds, Welch accepts 1.3 to 2.9 times its level at
      candidates 3 to 10 when one arm's variance is 10 to 30 times the other's (issue
      `welch_exceeds_level_with_unequal_spreads.md`, with a simulated fix and its cost).
    - **Your decisions** are set out as D1 to D7 in Section 5 of the explainer, each with
      options and a recommendation: how alpha is spread over candidates (recommended:
      alpha/10 for each of at most 10 candidates), seeds per arm (at least 4), whether cases
      may count as replicates (only when each case is trained with its own seed), paired
      seeds, the values of alpha and delta, the boundary test (C-34), and a two-stage design
      that adds 4 more seeds only when the answer is unclear (recommended for NeurDE). Two
      of these would be new rules to choose from beside Welch, which brings back the
      `acceptance.test` setting removed on 14 Dec (D-038).
    - **Your reply, 14 Dec 2026:** "I do not understand this Welche's test sufficiently.
      Create a separate markdown file explaining it to me and describe all the problems
      that need my input. If there are better alternatives I'm open to them, they can be
      added to the repo as another criteria to select from."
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
    - **Your reply, 14 Dec 2026:** "I don't understand, explain more carefully and clearly."
  - **C-12, what the postdoc writes while you are attached.** Items the postdoc writes while
    your terminal is attached count as yours unless you click "not mine", and items that are
    yours are protected (agents cannot edit their claims; cutting their budget waits for
    you). *When it bites:* you leave the terminal attached overnight, and everything the
    postdoc writes until morning is protected as yours. *Options:* (a) as specified;
    (b) nothing counts as yours until you confirm it in the console (one click per item);
    (c) count you present only if your terminal had input in the last 30 minutes (untested:
    relies on tmux reporting a client's last activity). *Recommendation:* (c), else (b).
    - **Your reply, 14 Dec 2026:** "Can you think of a more elegant solution. The postdoc
      and come up with many ideas within 30 minutes, and clicking everything requires me to
      remember each idea and go click them elsewhere, which is a good opportunity for
      failure."
    - **(d), proposed 14 Dec 2026: your own words decide, and the lab checks them.**
      1. *The postdoc cites you.* An item counts as yours only if the postdoc, when it
         writes the item, quotes the words you typed that the item comes from (a new
         argument, for example `professor_words`). Everything else the postdoc writes is
         its own, even while you are attached.
      2. *The lab checks the citation.* It accepts the quote only if your terminal had
         keyboard input in the 30 minutes before (tmux's record of a client's last input,
         kept outside the container), and the quoted words appear in a message you typed
         in that conversation (the postdoc's Claude Code transcript). Otherwise the item
         is the postdoc's, and the postdoc is told why.
      3. *You review nothing by default.* The console's "made while you were here" list
         and the digest show each item beside the sentence of yours it came from, so you
         do not have to remember it; "not mine" stays for the rare mistake.
      - *Why it fits your concern:* many ideas in 30 minutes cost you no clicks; a
        terminal left attached overnight protects nothing, because you typed nothing; and
        an idea the postdoc had on its own is never mistaken for yours.
      - *Not yet known:* whether tmux updates a client's activity time only on keyboard
        input and not on screen output (a short test), and whether the transcript
        separates your typed messages from text the lab delivers (lab messages arrive
        through the agent's tools, so it should; to be checked). The transcript sits in
        the agent's writable home, so check 2 alone could be forged; with check 1, a
        forgery would also need you to be typing at that moment.
    - *Recommendation now:* (d). If the tmux test fails, (d) without check 1, plus (c)'s
      30-minute window measured from your relayed or typed messages.
- **Your answer:**

## Q-SEC-1. The Claude credentials: the agents' token, the lab's usage reading (C-23), and the first test turn

- **Asked by:** lead coding agent, 2026-12-13; merged with Q-PLAN-4 item C-23 on
  2026-12-14 at your request ("Combine this with Q-SEC-1 if that makes sense and give me step
  by step instructions. I do not want to have to resume the agents. The point here is that
  they are paused and restarted without me so they can work autonomously.").
- **Why they belong together:** both are about which Claude login the lab uses. The agents
  in containers need a token (they cannot use your login, which lives in your home folder,
  never mounted into a container). The lab itself, outside every container, needs a reading
  of your plan's usage to pause agents at 95% of your limits and restart them when the
  limits reset.
- **What is decided by your answer:** agents must restart without you. As built, they
  already do so whenever the lab's own usage reading shows both limits below 95%; it takes
  that reading every 15 minutes during a pause (spec Section 2.3, usage rule 3). The open
  risk is that the reading fails: Claude Code's documentation says a `claude setup-token`
  token does not receive the usage report by default (issue
  `usage_reading_needs_profile_scope.md`; quoted from a summary of the page, not yet
  checked verbatim). Then nothing would restart the agents.
- **The plan, step by step:**
  1. **You make the agents' token.** On a Perlmutter login node, run `claude setup-token`.
     It prints a web address; open it on your laptop, log in, and paste the code it shows
     back into the terminal. It then prints a token, valid for one year.
  2. **You store the token where only you can read it.** Run:
     ```
     mkdir -p ~/projects/autoresearch/private/secrets
     chmod 700 ~/projects/autoresearch/private/secrets
     (umask 077; cat > ~/projects/autoresearch/private/secrets/claude_token)
     ```
     Paste the token, press Enter, then Ctrl-D. (Typing it this way keeps it out of your
     shell history.) The lab refuses a token file that anyone but you can read.
  3. **Nothing to do for the lab's usage reading (C-23 option (a)).** The lab manager runs
     as you, outside every container, so it can take the reading with your own Claude
     login, which is already set up on Perlmutter (you use Claude Code there) and is
     shared by all login nodes through your home folder. Your login never enters a
     container.
  4. **You approve one supervised test turn**, run by me in this session, using your
     subscription for a few thousand tokens:
     - proof S12: one agent container with the token, one prompt, one tool call, then
       stop;
     - proof S13: the four checks of `plans/usage_reading.md`, Section 5: whether
       `claude -p /usage` returns the usage (your login, then the token); whether an agent's
       status line gets `rate_limits` with the token; whether the transcript's time marks
       each reply; and one reading through a small session of the lab's own.
  5. **I finish the automatic restart from what S13 shows.** Your Frontier test (T7, 13 Dec)
     showed that usage can be read only through the status line of a running session, and
     changes only when that session replies. So the lab's own reading will be either
     `claude -p /usage` with your login, if S13 shows it works, or a small session of the
     lab's own, with every tool disabled, that the lab sends a one-word message whenever it
     needs a reading (`plans/usage_reading.md`, Section 3). The limit names are now known
     from T7: `five_hour` and `seven_day`. I also propose a fallback, so a failed reading cannot leave the
     lab paused: each good reading the lab takes itself includes the time each limit
     resets (T7 confirmed the field, `resets_at`), so if later readings fail, the lab restarts the agents, one at a time, after
     the last reset time it read, and tries the reading again. Only if no reading has
     worked for a whole day does it ping you. This fallback trusts only readings the lab
     took itself, never the agents' files.
  6. **Later, before week-long runs (optional):** a separate Claude seat for the agents
     (option (b) below), so their usage and a leaked token never touch your own seat.
- **Options for the token:** (a) as above; (b) a separate Claude account or seat for
  agents; (c) defer S12.
- **Options for the usage reading (C-23):** (a) your own login, as in step 3; (b) the
  separate seat's full login; (c) no lab reading, so every restart is yours (ruled out by
  your answer).
- **Recommendation:** token (a) and reading (a) now, with the fallback of step 5; (b) for
  both before week-long runs, because a token inside a container with internet access is
  the one secret the container walls cannot protect.
- **What I need from you:** steps 1 and 2, and "yes" to step 4.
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

## Q-CTRL-6. Should the usage pause start at 93% instead of 95%?

- **Asked by:** lead coding agent, 2026-12-14, from your Frontier usage test (T7).
- **Explanation:** The lab pauses every agent when any agent's reading reaches
  `usage.pause_at` = 95% of either limit, to leave you the rest (Plan L911). T7 showed that a
  reading is a whole number, and changes only when the session that holds it gets a reply:
  an idle session kept showing 45% while the account rose to 46%, and its next reply jumped
  to 47%. With several agents working, the freshest reading can be a point or two behind the
  account, and the agents keep spending while the lab notices and pauses them.
- **Options:** (a) 93%, as the Frontier test's agent suggested (its suggestion, not tested);
  (b) keep 95% (the plan's number); (c) 95% with the lab's own reading taken as soon as any
  agent reaches 90%, so the pause uses a fresh number.
- **Recommendation:** (a). It costs you 2% of each window and needs no new code. (c) is more
  exact but adds a reading at a busy moment.
- **Your answer:**

## Q-PLAN-8. Should an *Engineer* verdict be limited to two more tries, when the budget already limits trials?

- **Asked by:** lead coding agent, 2026-12-14, from your question on Figure 2 of
  `plans/research_flow.md`: "trails have as many as is allowed by the budget, but then there
  is an "engineer" arrow that says "at most 2 more tries". That doesn't make sense to me, why
  is it limited by 3 tries?"
- **Explanation:**
  - *What the two limits count.* The trials box counts trials, bounded by compute. The
    *Engineer* limit counts screening verdicts: each is a formal review in which the student
    proposes Good, Bad or Engineer, the skeptic audits it and the postdoc decides. An
    *Engineer* verdict sends the approach back to fix or tune and screen again, as many
    trials as its budget allows; after two such returns, a third *Engineer* becomes *Bad*.
    So an approach gets at most three screening verdicts, not three trials. The figure did
    not make this clear.
  - *Where the limit comes from.* The plan copied it (Plan L227) from ScientistTwo, where
    an idea that "shows potential but requires hyperparameter tuning or code adjustments" is
    revised at most two times and then marked Bad (Nam et al., 2026, arXiv:2609.19644,
    Section 3.2 and Appendix A.2, per `research/2026-12-14_refinement_definition.md`).
    ScientistTwo states no compute budget per idea, so that count is its only limit.
  - *Why it is questionable here.* The lab already limits compute: each approach note states
    a `budget_request`, which the postdoc agrees to, and the student's allocation and the
    problem's pool cap it. A fixed count adds a second limit that can stop a cheap approach
    with budget left after its third review.
  - *What the count still does.* It bounds the number of skeptic audits and postdoc
    decisions on one approach, and it forces a stop on an approach that keeps "almost
    working". Agents tend to want "one more fix", and Bad approaches still go on the revisit
    list (Q9), so stopping is not permanent.
- **Options:**
  - (a) **Drop the count; the approach's agreed budget is the limit.** An *Engineer*
    approach goes on until its `budget_request` is spent, or the postdoc rules Bad; more
    budget goes through `amend_approach`, which the postdoc sees. The setting
    `screen.engineer_rounds` is removed.
  - (b) Keep the count of 2, as a setting (`screen.engineer_rounds`, already in the spec),
    and draw it as "at most 2 more screening verdicts".
  - (c) Both: the budget, plus a larger count (for example 5) as a backstop against endless
    reviews.
- **Recommendation:** (a). One limit, in the unit you already manage (compute), agreed per
  approach; the postdoc can still rule Bad at any verdict, and the kill criterion in the
  approach note still applies. The figure now says what the count counts while you decide.
- **Your answer:**
