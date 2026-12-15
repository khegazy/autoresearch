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

## Q-CTRL-8. Should an agent paused for filling its folders stay paused after a lab-wide `resume`?

- **Asked by:** lead coding agent, 2026-12-15, from the plan for your answer to Q-ENV-5 (a)
  (`docs/notes/plans/owner_decisions_code.md`, open point 8).
- **Explanation:** Under Q-ENV-5 (a), the watchdog measures each agent's clone and home folders
  and pauses an agent whose folders pass a size or file-count limit. The pause reason is
  `disk`, and you get an `agent.paused` ping. Some pause reasons are "held": a lab-wide
  `resume` leaves those agents paused, and only `resume <agent>` restarts them. Today
  `security` and `usage_dispute` are held. Your answer to Q-CTRL-4 adds `crash_loop`.
  The question is whether `disk` is held too.
- **Options:**
  (a) Held. Only `resume <agent>` restarts the agent, so you decide when, usually after the
  folder has been cleaned. A lab-wide `resume` after a usage pause leaves it alone.
  (b) Not held. A lab-wide `resume` restarts it with the others. If its folders are still over
  the limit, the next watchdog cycle pauses it again, up to 30 minutes later
  (`lab_manager.watchdog_minutes`). In the meantime it keeps writing.
- **Recommendation:** (a). An agent over its limit would otherwise get up to 30 more minutes
  of writing each time you resume the lab. The build goes ahead on (a) until you answer.
- **Your answer:**
