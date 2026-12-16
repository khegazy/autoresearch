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
- **Your answer (14 Dec 2026, verbatim):** "I will try to create a new account and provide
  keys for that account. Wait on this until I can create the account."
- **Status:** waiting for you. Read as option (b) for the token, and for the usage reading
  too: the lab should read the new account's usage, not your own. S12, S13 and the short S2
  wait until you provide the keys; no work depends on them before package 3b-2.

---

## Q-TEST-1. Who sets the test lab's hidden cases?

- **Asked by:** planning agent of Phase 1 completion, 2026-12-15 (`plans/phase1_completion.md`
  Section 7).
- **Why it is asked:** `hidden_cases.yaml` and `docs/design/test_problem.qmd` Section 2 say the
  stand-in professor sets the hidden frequency and amplitude ranges. The spec keeps every piece of
  hidden material away from the stand-in, because it is an agent under the visibility rule and it
  types into the postdoc's session.
- **Options:** (a) the lead agent fixes the ranges and the number of cases now, by a rule written
  before any result is seen, and commits them to the private repository; the stand-in never sees
  them. (b) You set them yourself (about 10 minutes). (c) The stand-in sets them through a form,
  so it knows the answer key.
- **Trade-offs:** (a) is fast and keeps the wall, but the builder chooses the test it is judged
  by. (b) avoids that at a small cost of your time. (c) opens a leak the wall proofs would have to
  accept.
- **Recommendation:** (a) for Phase 1, which tests the machinery; (b) before the graduation run.
- **Meanwhile:** the build writes the ranges as in (a).
- **Your answer:**

---

## Q-WAKE-1. How are agents kept moving: a `/loop` interval, or the lab's own wake-up?

- **Asked by:** planning agent of Phase 1 completion, 2026-12-15.
- **Why it is asked:** the plan says the launcher types `/loop` once at start "with an interval you
  choose", and agents wait with a background `the-lab wait`. No interval was chosen, and today an
  agent's session starts with no prompt at all, so it would sit idle.
- **Options:** (a) no `/loop`: every start and resume carries a prompt, agents wait in the
  background, and the lab resumes an idle agent with a message when something addressed to it
  happens (a trial ends, a message, an answer or approval arrives). (b) As (a), plus `/loop` every
  60 minutes as a safety net. (c) `/loop 15m` (the_lab.api's default) and no lab wake-up.
- **Trade-offs:** (a) spends a turn only when something happened, but relies on new lab code and on
  S2. (b) costs about 24 turns per agent per day even when idle (estimate). (c) is simplest, costs
  about 96 turns per agent per day, and reacts up to 15 minutes late.
- **Recommendation:** (a), with (b)'s interval as a `lab.yaml` setting that is off by default; turn
  it on if S2 shows a missed wake-up.
- **Meanwhile:** the build makes (a)'s first prompt and wake-up, which every option needs.
- **Your answer:**

---

## Q-FLOW-1. Should Phase 1 already replace a student with a fresh agent at each approach end?

- **Asked by:** planning agent of Phase 1 completion, 2026-12-15.
- **Why it is asked:** your rule (D-049, D-050) gives a fresh student at every approach end,
  starting from the problem's handoff note. The spec puts `write_handoff` in Phase 3, and as built
  a student whose approach ended may stop and nothing replaces it, so a day-long S9 would leave
  both students idle after their first approach.
- **Options:** (a) bring `write_handoff` and the automatic replacement forward into Phase 1. (b)
  Phase 1 students keep their session across approaches, and the Stop gate holds them to start a
  new one. (c) One approach per student; the test ends there.
- **Trade-offs:** (a) costs about a day of coding and tests your real rule. (b) tests a flow the
  lab will not use. (c) is cheapest but leaves S9 mostly idle.
- **Recommendation:** (a).
- **Meanwhile:** the build does (a).
- **Your answer:**

---

## Q-BUDGET-2. When a hidden seed is rerun, should the agents' budget counters move?

- **Asked by:** planning agent of Phase 1 completion, 2026-12-15 (from the lab tools review,
  `plans/wp14_part2.md`).
- **Why it is asked:** a failed hidden seed is rerun once and charged to the problem pool. A student
  watching `lab_state` sees the pool rise, which tells it that a hidden run failed.
- **Options:** (a) agents see each candidate charged at its reserved size only, which never
  changes; the lab's own counters still charge the rerun. (b) Reruns are left out of every counter
  an agent sees. (c) Accept the signal.
- **Trade-offs:** (a) and (b) hide the signal, so the pool agents see can be slightly below the true
  spend. (c) leaks one bit per failed hidden seed.
- **Recommendation:** (a): agents already see hidden runs only at their reserved size (spec
  Section 2.5, "Who pays").
- **Meanwhile:** the build does (a).
- **Your answer:**

---

## Q-CHARGE-1. Who pays when a job ends and a trial has no `exit` record?

- **Asked by:** the adversarial check of 15 Dec 2026 (`research/2026-12-15_adversarial_check.md`,
  Section 6, Q1).
- **Why it is asked:** today a trial that started but left no `exit` record when its job ended
  (`no_exit`) is charged to the student (spec Section 4). The trial's own code cannot remove or
  block that record: the supervisor that writes it runs outside the container. In practice a
  missing record means the job was preempted, cancelled by an administrator, failed to boot, or the
  lab's supervisor failed.
- **Options:** (a) keep charging the student. (b) Treat `no_exit` as a lab fault: retried once and
  not charged. (c) Split by Slurm's end state: a lab fault for `PREEMPTED`, `BOOT_FAIL` and a
  cancel by an administrator; the student's otherwise.
- **Trade-offs:** (a) is the simplest, and the student pays for faults that are not theirs. (b)
  is fair if a trial really cannot cause it (reasoning, not proven). (c) is the most precise and
  needs the most code.
- **Recommendation:** (b).
- **Meanwhile:** the rule stays (a). One case is already fixed regardless: a step the lab could not
  start is recorded as a lab fault and not charged.
- **Your answer:**

---

## Q-STAT-3. May the acceptance rule refuse a candidate whose seeds barely differ?

- **Asked by:** the adversarial check of 15 Dec 2026 (Section 6, Q2).
- **Why it is asked:** the rule needs seed-to-seed variation to judge an improvement. It refused
  only *exactly* identical seeds. A method that ignores its seed but has rounding noise (seeds
  differing in the 15th digit) was accepted on any improvement above `delta`.
- **Options:** (a) keep exact equality. (b) Refuse when an arm's seed-to-seed spread is below a
  relative tolerance (1e-9 of its mean log score).
- **Trade-offs:** (a) adds no setting, and rounding noise passes as real variation. (b) adds one
  constant; a truly noise-free method is refused and needs a rule made for it.
- **Recommendation:** (b).
- **Meanwhile:** the build does (b); the constant is one line in `acceptance.py`.
- **Your answer:**

---

## Q-STAT-4. Must both arms of the acceptance test have the same number of seeds?

- **Asked by:** the adversarial check of 15 Dec 2026 (Section 6, Q5).
- **Why it is asked:** simulation (400 000 draws per case) showed that with 2 seeds against 8 and
  equal spreads the rule accepts a no-better candidate about 1.7 times as often as its stated
  level. With equal counts it stays at or below the level (0.84 times at 4 against 4).
- **Options:** (a) refuse unequal counts: a failed hidden seed must be rerun before a verdict.
  (b) Allow them and document the excess.
- **Recommendation:** (a).
- **Meanwhile:** the build does (a).
- **Your answer:**

---

## Q-TEST-2. How are a candidate's hidden runs laid out: one run per seed, or one per case and seed?

- **Asked by:** the adversarial check of 15 Dec 2026 (Section 6, Q3), about item G1 of
  `plans/phase1_completion.md`.
- **Why it is asked:** a candidate is judged on every hidden case with every seed. The plan makes
  one run per seed that trains on each case in turn. The alternative is one run per (case, seed),
  packed several to a GPU in turn inside one job per arm.
- **Options:** (a) one run per seed looping over the cases: a new contract for the trial launcher
  and the evaluator; if one case fails, every case of that seed is rerun. (b) One run per (case,
  seed) in one job per arm: the evaluator and the override path stay as they are; a failed case is
  rerun alone; the job script changes to run several trials per GPU in turn.
- **Recommendation:** decide after a short prototype of (b); neither planner nor reviewer is
  confident which needs less new code. Both keep your rule "each arm is one job".
- **Meanwhile:** the candidates track starts with that prototype.
- **Your answer:**

---

## Q-TEST-3. May the test settings (such as `delta`) change while a candidate is being evaluated?

- **Asked by:** the adversarial check of 15 Dec 2026 (Section 6, Q4).
- **Why it is asked:** the stand-in professor sets the test thresholds after the baseline is
  measured, through a form. If the form may be used later too, a candidate could be nominated under
  one rule and judged under another.
- **Options:** (a) refuse the form until every candidate has a verdict. (b) Apply a change to
  later nominations only, so two rules can be live at once.
- **Recommendation:** (a).
- **Meanwhile:** the build does (a).
- **Your answer:**

---

## Q-TEST-4. What is the smallest `acceptance.delta` the lab accepts?

- **Asked by:** the adversarial review of the console, 15 Dec 2026.
- **Why it is asked:** the full scores that students see are rounded to `delta` (in units of the
  log score), so that a student cannot read small changes of the hidden score. The settings only
  required `delta > 0`. Whoever sets it (the stand-in professor through its form, in the test
  lab) could set a value such as 1e-300, and the rounded score would then be the exact score.
- **Options:** (a) a fixed lower bound in the code, 1e-3 (a score step of about 0.1%). (b) A
  lower bound that is a setting of the private repository. (c) No bound; trust whoever sets it.
- **Trade-offs:** (a) is one constant and cannot be lowered by an agent; a project that needs a
  finer step needs a code change. (b) adds a key that only the owner can change. (c) leaves the
  rounding dependent on the stand-in's care.
- **Recommendation:** (a).
- **Meanwhile:** the build does (a); the constant `DELTA_MIN` is one line.
- **Your answer:**

---

## Q-CONSOLE-1. May the stand-in professor decide requests whose content it may not see?

- **Asked by:** the adversarial review of the console, 15 Dec 2026.
- **Why it is asked:** requests to change the evaluation, the acceptance criteria or the ranking
  contain hidden facts, so the stand-in's pages hide their proposals (an agent may not see them).
  The spec says of these three kinds: "approval closes the request, and the owner carries out the
  change". It does not say who may approve. As first built, the stand-in could approve, reject or
  send them back without seeing them.
- **Options:** (a) only your console can decide these three kinds; the stand-in's console refuses.
  (b) The stand-in may decide them blind.
- **Trade-offs:** (a) means such a request waits for you even in the test lab, where the stand-in
  otherwise plays your part. (b) lets an agent close a request about the hidden evaluation that
  it cannot read, and you must carry out the change anyway.
- **Recommendation:** (a).
- **Meanwhile:** the build does (a).
- **Your answer:**

---

## Q-BUDGET-3. Should the site budget check, as agents see it, count the real cost of hidden runs?

- **Asked by:** the adversarial reviews of 15 Dec 2026 (`issues/hidden_run_timing_paths.md`,
  item 2).
- **Why it is asked:** agents see a candidate at its reserved size only (Q-BUDGET-2). The check
  against the site's whole budget is different: it uses the measured charges of every run,
  including hidden runs and their reruns, because it guards real node-hours. Near the end of the
  budget, the moment at which students' trials start being refused therefore depends on how the
  hidden runs went.
- **Options:** (a) keep the real charges in the site check and accept this as a known, small
  leak (it shows only near exhaustion). (b) Use reserved sizes in what agents are told and keep a
  second, real check that pauses the lab and tells only you. (c) Use reserved sizes only.
- **Trade-offs:** (a) needs no code. (b) closes the leak and needs a second gate and an owner
  event. (c) closes the leak and can overspend the allocation by the difference.
- **Recommendation:** (a) for Phase 1, (b) before a lab runs with a tight budget.
- **Meanwhile:** the build does (a).
- **Your answer:**

---

## Q-TEST-5. Should the stand-in professor's reading material leave out the known fix for the test problem?

- **Asked by:** the lead agent, 15 Dec 2026, from the test-lab track's report.
- **Why it is asked:** the stand-in gets copies of the user-facing parts of the build plan. One
  section ("The test problem and graduation") names the method that is known to fix the test
  problem (multi-scale Fourier features). The stand-in's role file forbids hinting at it, but an
  agent that knows the answer can leak it in how it judges or words things, and the test of the
  lab is whether the students find it.
- **Options:** (a) remove that section from the stand-in's copy. (b) Keep it and rely on the role
  file.
- **Recommendation:** (a).
- **Meanwhile:** the build does (a); the generator script in the private test lab keeps the list
  of sections, so putting it back is one line.
- **Your answer:**

---

## Q-FLOW-2. What becomes of a replaced student's trials, requests and questions?

- **Asked by:** the lead agent, 15 Dec 2026, from the second sessions track.
- **Why it is asked:** a student is replaced by a fresh one at each approach end (Q-FLOW-1), and
  you can replace one with the `replace` command. Decisions D-049 and D-050 do not say what
  happens to what the old student left: trials still queued or running, requests waiting for an
  answer, and open questions. Today nothing is done: the trials run on under the old id, the
  requests and questions stay open for an agent that no longer exists, and the successor sees none
  of them.
- **Options:** (a) trials run on and stay charged to the approach; open requests and questions are
  closed with the reason "agent replaced", and the postdoc is told. (b) Everything moves to the
  successor, which answers for it. (c) Leave it as it is.
- **Trade-offs:** (a) leaves nothing addressed to a dead agent, and a fresh student starts clean,
  which is the purpose of the replacement. (b) keeps continuity and hands a fresh agent work it
  has no context for. (c) leaves stale items in "Needs you" and in the postdoc's view.
- **Recommendation:** (a).
- **Meanwhile:** (c), unchanged; both replacement paths share one code path, so the change is in
  one place.
- **Your answer:**

---

## Q-REH-1. Where does the dress rehearsal's private repository live?

- **Asked by:** the planner of the dress rehearsal, 15 Dec 2026 (`plans/dress_rehearsal.md`,
  Section 9). The rehearsal is a real `serve` on Perlmutter with scripted agents and no token.
- **Why it is asked:** `serve` reads the token from the folder beside the private repository, so
  the place decides which token slot the rehearsal's placeholder token occupies.
- **Options:** (a) on scratch, in the rehearsal's own folder (mode 700), with its own secrets
  folder and site file; removed whole afterwards. (b) Under the private folder on home, as the
  development guide says; the placeholder then sits in your token slot during the rehearsal and
  the site file is shared. (c) Run the rehearsal on the test lab itself.
- **Trade-offs:** (a) departs from the guide's rule that private repositories live on home, and a
  copy of the hidden cases is on scratch for the day. (b) follows the rule and touches your token
  slot and site file. (c) leaves the cast, the notebook and the server history behind for the
  real run.
- **Recommendation:** (a).
- **Meanwhile:** the build does (a).
- **Your answer:**

---

## Q-REH-2. How does the rehearsal end a usage pause?

- **Asked by:** the planner of the dress rehearsal, 15 Dec 2026.
- **Why it is asked:** one recovery case is "usage at 95%". With the placeholder token the lab's
  own usage reading refuses to run, so only your `resume` could end the pause.
- **Options:** (a) no lab reading, and `resume` ends the pause: no new code; shows the pause but
  not the lab's own reading or the staggered restart. (b) A new private-only setting,
  `usage.probe_command`, accepted only with the placeholder token, which runs a fake probe
  session: about 30 lines; shows the whole rule through the real tmux and status-line script.
- **Trade-offs:** (b) adds a second rehearsal-only setting to the lab's code, under the same guard
  as `lab_manager.agent_command`.
- **Recommendation:** (b).
- **Meanwhile:** the build does (b).
- **Your answer:**

---

## Q-REH-3. May the shared QOS be turned off in the site file until S5 is measured?

- **Asked by:** the planner of the dress rehearsal, 15 Dec 2026.
- **Why it is asked:** the site file sends every job of 1 or 2 trials to the shared QOS, whose
  memory behaviour for a part-node job is not measured (`issues/shared_qos_step_memory.md`). That
  includes the lab's own rerun of a hidden seed, which is often 1 or 2 runs.
- **Options:** (a) remove `qos.shared` from the private site file now; such batches then run in
  the debug QOS and are charged a whole node. (b) Keep it and rely on every batch having 3 or more
  trials, which cannot be guaranteed.
- **Recommendation:** (a), undone after S5.
- **Meanwhile:** the rehearsal's own site file has it off. Your site file is unchanged; I will
  not edit it without your answer.
- **Your answer:**

---

## Q-UI-1. What is an "experiment"?

- **Asked by:** the plan `plans/experiment_pages.md` (console pages, dashboard, summaries, meetings, W&B), 15 Dec 2026.
- **Options, with the recommendation marked:**

- (a) An approach, with per-seed tables per configuration inside it. **Recommended**: it carries the summary's "done, doing, why, findings", and it matches the_lab.api's idea-and-experiments structure.
- (b) A configuration (one `submit_trial` setting over several seeds) as its own page. Each would then need its own prose, through a new `submit_trial` argument and a findings tool.
- (c) A batch. A packing detail; it mixes unrelated calls.
- (d) A trial. One seed; no table.

- **Meanwhile:** work proceeds on the recommended option.
- **Your answer:**

---

## Q-UI-2. Mean and SD on which scale?

- **Asked by:** the plan `plans/experiment_pages.md` (console pages, dashboard, summaries, meetings, W&B), 15 Dec 2026.
- **Options, with the recommendation marked:**

- (a) Arithmetic only.
- (b) Arithmetic for every measure, plus a mean and SD of log score row for the primary score, the scale the acceptance rule uses. **Recommended.**
- (c) Log only. Harder to read.

- **Meanwhile:** work proceeds on the recommended option.
- **Your answer:**

---

## Q-UI-3. Hidden evaluation detail on the owner's console?

- **Asked by:** the plan `plans/experiment_pages.md` (console pages, dashboard, summaries, meetings, W&B), 15 Dec 2026.
- **Options, with the recommendation marked:**

- (a) None; released and rounded only, as today.
- (b) Per-run and per-seed values, mean and SD, and the unreleased verdict, statistic and bound, in a collapsed block marked "never quote to the lab". **Recommended.** Risk: hidden numbers retyped into a message to the postdoc.
- (c) Also per-case values. Shows the hidden cases' structure; not recommended.

- **Meanwhile:** work proceeds on the recommended option.
- **Your answer:**

---

## Q-UI-5. A direction now?

- **Asked by:** the plan `plans/experiment_pages.md` (console pages, dashboard, summaries, meetings, W&B), 15 Dec 2026.
- **Options, with the recommendation marked:**

- (a) Wait for Phase 3; the dashboard says "not set".
- (b) A console form for you to write a `Direction` record now, shown on the dashboard. **Recommended**: one action and an existing record. Problems are linked to it later, in Phase 3.

- **Meanwhile:** work proceeds on the recommended option.
- **Your answer:**

---

## Q-UI-6. A list of future ideas now?

- **Asked by:** the plan `plans/experiment_pages.md` (console pages, dashboard, summaries, meetings, W&B), 15 Dec 2026.
- **Options, with the recommendation marked:**

- (a) Show only what exists: handoff `next_ideas`, the derived revisit list, proposed approach notes.
- (b) Also bring the Phase 2 idea-note tools forward without the similarity check, with a console form for you. **Recommended.**

Sub-question: should digits be allowed in idea text? Recommended: yes, as in approach notes, since ideas are plans, not results.

- **Meanwhile:** work proceeds on the recommended option.
- **Your answer:**

---

## Q-UI-7. Build `call_meeting` and `write_synthesis` now?

- **Asked by:** the plan `plans/experiment_pages.md` (console pages, dashboard, summaries, meetings, W&B), 15 Dec 2026.
- **Options, with the recommendation marked:**

- (a) Keep them in Phase 3 and show threads with summaries now. **Recommended**: meetings need rounds, deadlines, invitee rules, the skeptic's critique and board writes with versioned retries, which is several hundred lines and a real-server test.
- (b) Build them now. Delays the rest of this work.

- **Meanwhile:** work proceeds on the recommended option.
- **Your answer:**

---

## Q-UI-8. Summaries of today's threads?

- **Asked by:** the plan `plans/experiment_pages.md` (console pages, dashboard, summaries, meetings, W&B), 15 Dec 2026.
- **Options, with the recommendation marked:**

- (a) A factual header from records only.
- (b) Header, plus a one-paragraph summary required when the postdoc closes a request (`reply_request(close=True, summary=...)`), with typed digits refused. **Recommended.**

- **Meanwhile:** work proceeds on the recommended option.
- **Your answer:**

---

## Q-UI-9. Token use per agent?

- **Asked by:** the plan `plans/experiment_pages.md` (console pages, dashboard, summaries, meetings, W&B), 15 Dec 2026.
- **Options, with the recommendation marked:**

- (a) Defer. **Recommended.** Only account-wide percentages are trustworthy today.
- (b) Show each session's self-reported cost estimate from the status line, labelled "agent-reported".

Tell us what "token use" should mean for you: share of the account's limits, or cost per session.

- **Meanwhile:** work proceeds on the recommended option.
- **Your answer:**

---

## Q-UI-10. How strict is the summary rule?

- **Asked by:** the plan `plans/experiment_pages.md` (console pages, dashboard, summaries, meetings, W&B), 15 Dec 2026.
- **Options, with the recommendation marked:**

- (a) Gates only: summary due after each settled batch, before the next submit, candidate or report.
- (b) Gates, plus the Stop gate after each submission. **Recommended**: the page then always says what is running and why.
- (c) Also a summary at least every 24 hours while trials run. Mostly redundant with (b).

- **Meanwhile:** work proceeds on the recommended option.
- **Your answer:**

---

## Q-UI-11. May students type numbers in summaries and ideas?

- **Asked by:** the adversarial review of `plans/experiment_pages.md`, 15 Dec 2026 (Revision 1 there).
- **Options, with the recommendation marked:** (a) Yes, shown as "written by the student, not checked by the lab". **Recommended.** (b) No: add placeholders for settings.
- **Meanwhile:** work proceeds on the recommended option.
- **Your answer:**

---

## Q-UI-12. Who sees the direction and the ideas?

- **Asked by:** the adversarial review of `plans/experiment_pages.md`, 15 Dec 2026 (Revision 1 there).
- **Options, with the recommendation marked:** (a) You only. (b) The postdoc sees the direction and all open ideas; students see the ideas of their problem. **Recommended**, so the lab acts on them.
- **Meanwhile:** work proceeds on the recommended option.
- **Your answer:**

---

## Q-UI-13. "Specific task it is working on"

- **Asked by:** the adversarial review of `plans/experiment_pages.md`, 15 Dec 2026 (Revision 1 there).
- **Options, with the recommendation marked:** (a) the lab's view of what the student is doing or waiting on (for example "4 trials running"). (b) The student's own words for its current step, from its latest summary. (c) Both, the lab's line first. **Recommended.**
- **Meanwhile:** work proceeds on the recommended option.
- **Your answer:**

---

## Q-UI-14. Will the W&B project ever be shared or public, and may agents know its name?

- **Asked by:** the adversarial review of `plans/experiment_pages.md`, 15 Dec 2026 (Revision 1 there).
- **Options, with the recommendation marked:** If it may be shared, node names and upload times are scrubbed. Recommended default: private, and agents are not told.
- **Meanwhile:** work proceeds on the recommended option.
- **Your answer:**

---

## Q-UI-15. How many significant figures do the console's tables show?

- **Asked by:** the adversarial review of the console pages, 16 Dec 2026.
- **Why:** the plan says 4 significant figures for tables (`plans/experiment_pages.md`, Sec. 3.5); Revision 1 (R6) says values are carried with 6. The pages follow the plan: tables show 4, while filled placeholders and the curves' data carry 6.
- **Options, with the recommendation marked:** (a) Keep it: 4 in tables, 6 underneath. **Recommended:** a seed-to-seed spread is rarely known to more than 2 or 3 figures, so 4 is enough to read and compare. (b) 6 everywhere.
- **Meanwhile:** work proceeds on the recommended option.
- **Your answer:**

---

## Q-UI-16. May a change of the private repository split an experiment's configurations?

- **Asked by:** the adversarial review of the console pages, 16 Dec 2026.
- **Why:** Revision 1 (R5) makes the evaluator's version part of a configuration's key, so that means of different evaluator versions are never mixed. The key holds the private repository's commit as of the lab's start. When that commit changes between starts (for example after a change of the stand-in's test settings), the same settings show as two configurations on the experiment pages. That tells the stand-in, which reads these pages, that the private repository changed.
- **Options, with the recommendation marked:** (a) Keep it: correctness of the means first; the stand-in learns only that something private changed, not what. (b) Key on the evaluator's own files only (their content hash), so that a change elsewhere in the private repository does not split. **Recommended:** it keeps the means correct and splits only when scoring really changed; it needs a hash of the evaluator files at start.
- **Meanwhile:** (a) is what is built; (b) is not started until you answer.
- **Your answer:**

---

## Q-UI-17. Can the lab's W&B key be limited to one project?

- **Asked by:** the build of the W&B upload (D-072), 16 Dec 2026.
- **Why:** the lab's key is read only by the upload child and is never given to an agent, a trial or a container, but anyone who got hold of it could use it as widely as W&B lets that key act. W&B's page on service accounts (`https://docs.wandb.ai/platform/hosting/iam/service-accounts`, which redirects to `docs.coreweave.com`; read 16 Dec 2026) describes two scopes: an organization-scoped account reads and writes every project of the organization, and a team-scoped account is limited to one team, "to limit automation to a single team's projects". It says that neither scope reaches a *restricted* project unless a project admin explicitly adds the service account to that project. The page does not say that a key can be limited to one project directly, so the narrowest documented setup is a team-scoped service account in a team whose projects are all restricted or that holds only this project.
- **Options, with the recommendation marked:** (a) Make a team-scoped service account in a team that holds only the lab's project, and use its key. **Recommended**: it costs a few minutes, nothing in the lab changes, and a leaked key then reaches that one project (and, W&B's page suggests, open projects of other teams; I did not verify that last point). (b) Make the project restricted and add the service account to it explicitly, in a team that also holds other projects. Narrower, but more to set up and I could not confirm the exact behaviour.
- **Meanwhile:** the lab refuses a key file that is not mode 600 and uses the key only in the upload child; nothing waits on the answer.
- **Your answer:**

---

## Q-UI-18. How much of each training curve goes to W&B?

- **Asked by:** the build of the W&B upload (D-072), 16 Dec 2026.
- **Why:** you asked that every measure's curve be uploaded through the existing bounded `series` read of `rread.py`. That read was written for the console's charts: it returns `loss` and the first three other measures only (`rread.SERIES_MEASURES`), and thins a curve of more than 200 points to the lowest and highest point of each of 100 buckets (`rread.SERIES_BUCKETS`). So W&B shows at most 4 measures and about 200 points each, not every logged step.
- **Options, with the recommendation marked:** (a) Keep it as built: one reader, one set of limits, nothing new to check. **Recommended** until you see that a curve is cut where you need it. (b) Let the caller of the read ask for more (up to the 16 measure names it already keeps, and more points); the console keeps its smaller limits. It is a small change but the read's memory and time bounds then depend on the caller, so its tests grow.
- **Meanwhile:** (a) is what is built.
- **Your answer:**

---

## Q-UI-19. May two lab instances share one W&B project?

- **Asked by:** the adversarial review of the W&B upload (D-072), 16 Dec 2026.
- **Why:** the W&B run id is the trial id, as you chose, and every lab instance numbers its trials from `T-000001`. Uploads use
  `resume="allow"`, which "resumes from the last step" of an existing run with that id (W&B's `wandb.init` reference,
  https://docs.coreweave.com/models/ref/python/functions/init, read 16 Dec 2026). So if two instances, or a test lab that is rebuilt,
  upload to the same project, the second lab's `T-000001` is written into the first lab's run: its earlier steps are dropped and its
  summary and settings replace the first lab's, with no error. The same page says a deleted run's id "cannot be reused", so deleting
  the old runs instead makes every later upload of those ids fail.
- **Options, with the recommendation marked:** (a) One W&B project per lab instance, written in the user page; no code change.
  **Recommended**: nothing to build, and the console's link stays as it is. (b) Run id `<instance>--<trial>` (the name stays the trial
  id): safe even when a project is shared, but the id is no longer the trial id you chose, and an instance name would have to be
  checked against W&B's id rules.
- **Meanwhile:** (a): the user page `docs/user/console.qmd` says so; the code is unchanged.
- **Your answer:**

---

## Q-UI-4 and Q-UI-3, restated after the review

- **Q-UI-4 is answered (16 Dec 2026, option C below; moved to `answered.md`).** Restated text, kept for Q-UI-3's context: The design you approved (the trial logs offline; the lab runs `wandb sync` on the trial's files in a container that holds your key) can be made to upload the key itself by a crafted run, may not pin the destination, and sends machine details to W&B. Options: (a) keep it, with a site test of planted malicious runs first. (b) The lab uploads, from the login node, the numbers it already reads safely (curves from `out/train_log.jsonl`, lab-measured scores, charges, settings); no trial-written W&B file is parsed and the key enters no container; you lose what a trial's own `wandb.log` would add (system metrics, media, tables, artifacts). **Recommended: (b).** The W&B work does not start until you choose.
- **Q-UI-3 (hidden detail on your console), restated.** Each hidden run is one case and one seed, so per-run values are per-case values. New recommendation: hidden numbers only after the verdict is released, on a separate page with no forms, and the message box refuses a number shown there. Not built until you answer.
- **Q-UI-10 is settled** as option (a), gates only: the review showed that blocking an agent from stopping until it writes a summary can loop without end and would keep agents running during a usage pause.
- **Your answer:**

---
