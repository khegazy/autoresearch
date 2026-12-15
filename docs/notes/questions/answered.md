

## Q-PLAN-13. Who runs an accepted approach's ablation, and from which budget?

- **Asked by:** lead agent, 2026-12-14, after your question "Give me more detail about where
  the ablation comes into play. Do students run ablations on approaches?"
- **What an ablation is.** Once an approach is accepted (and refined, if needed), the lab
  learns which of its parts carry the gain by removing or replacing them one at a time and
  comparing each version with the full approach (Plan L298-304, Stage 4). Example: a new
  optimizer that comes with a warm-up schedule and a new weight decay gives three
  ablations: without the warm-up, with the old weight decay, and with the old optimizer but
  the rest kept. ScientistTwo produced 5 to 6 ablations per paper (Nam et al., 2026,
  arXiv:2609.19644, Appendix B, Table 15, as cited in Plan L300). The output is which parts
  matter and a simplified approach.
- **Where it comes in** (Plan L298-309):
  1. *Plan:* the developing student and the postdoc agree which parts to ablate.
  2. *Run:* a different student from the developer runs the ablations, so that the
     developer does not confirm its own result (the plan marks this **Proposed**).
  3. *Verdict:* Good or Refine. A Refine happens at most once and is kept only if a
     comparison judges it better; it counts as one of the 3 refinement rounds if any are
     left (Q2).
  4. *Close:* a result card; four checks (the scores are re-derived, the task specification
     was followed, the references are verified, the written method is compared with the
     code; ScientistTwo Section 4.2, Table 7, as cited in Plan L307); and the final number
     from a locked test set that agents cannot read.
- **So yes, students run ablations.** With only one student, a fresh agent runs them
  (consistency item C-51, settled in the spec).
- **What is open.** The plan was written before your rule that a fresh agent starts at
  every approach end (D-049). "A different student" then meant another student who would
  interrupt its own approach. Now any fresh agent has none of the developer's conversation,
  so it is already independent. Two more points are not settled. The plan does not say whose
  budget pays for ablations. It also does not say whether an approach that changes a single
  part needs one: if its branch changes nothing else, its acceptance test already compared
  it with the current best without that part.
- **Options:**
  - (a) **The ablation is its own piece of work on the problem.** After refinement (or a
    skip), the developer and the postdoc agree the ablation plan. The developer then
    updates the handoff note and its approach ends. The next fresh agent on the problem
    that the postdoc assigns (in any slot, the developer's own included) runs the
    ablations, the one Refine if any, and the close. Its budget is agreed with the postdoc
    from the pool, as for an approach. For an approach that changes a single part, the
    postdoc may record that no ablation is needed.
  - (b) As the plan reads: a student busy with another approach pauses it, runs the
    ablations and returns. Its conversation grows, and its own approach stalls.
  - (c) The developer runs its own ablations before its approach ends. The four checks and
    the code reviewer are the independent checks. Fewer handovers, but this drops the
    plan's guard against self-confirmation.
- **Recommendation:** (a). It keeps the plan's independence at no extra cost and fits your
  replacement rule. It is also where readable code and the handoff note get tested: if the
  fresh agent cannot run the ablations from the code and the note, that is a finding. This
  is my reasoning, not a measurement.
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

## Q-PLAN-12. Keep the one exception to "replace after each approach"?

- **Asked by:** lead agent, 2026-12-14, after your answer to Q-PLAN-11.
- **Explanation:** You answered Q-PLAN-10 with (c): a student moving to the problem its own
  problem waits on keeps its conversation, because it carries what it knows straight back.
  Your answer to Q-PLAN-11 ("Replace after each approach, and make the handoff a running
  note") did not mention this exception, so I kept it (D-050).
- **Options:** (a) keep the exception; (b) no exception: every approach end starts a fresh
  agent, and what the moving student knows goes only through the two problems' handoff notes.
- **Recommendation:** (b), on reflection. The running note now carries what a student has
  learned, so the exception buys little, and it is the one case where a conversation can
  grow across several approaches, which is what you wanted to avoid. One rule is also
  simpler to build and test. This is my reasoning, not a measurement.
- **Your answer (14 Dec 2026, verbatim):** "Q-PLAN-13: option a. For ablation, there should be
  at most 3 rounds on the working evaluation. This number should be set in the lab
  configuration."
- **Recorded as:** (a), with `ablation.max_rounds` = 3 in `lab.yaml`; ablations run on the
  working evaluation (spec R5-33, D-052). What one ablation round is: Q-PLAN-14.
