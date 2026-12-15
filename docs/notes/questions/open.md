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

## Q-SPEC-2. Failed seeds: three details of your rule

- **Asked by:** lead agent, 2026-12-14, after your answer on "Failed seeds" (Q-SPEC-1): "If a
  seed fails (e.g. get's unexpected NaNs) then the trail is a failure and the test should
  end."
- **What I built into the spec:** a challenger seed that fails because of its own code ends
  the test at once, with no rerun.
- **What your rule does not settle**, each with what the build does until you answer:
  1. *A failure that is not the code's fault:* a node crash, a Slurm preemption, a lab
     error. **Rerun once, as before**, because the candidate did nothing wrong. Otherwise:
     end the test too.
  2. *A seed of the current best fails:* the current best is the reference, re-run in the
     same batch. **Rerun once; if it fails again, the candidate is `not_judged`** and the
     owner is pinged, since the reference itself may be broken.
  3. *What the student sees and what it costs:* **`not_judged`, counted against the
     problem's 10 full evaluations, with no alpha spent** (no test was performed, so no
     false acceptance is possible). The student is not told which seed failed or why,
     because the failure pattern could carry hidden information (spec Section 3.4).
     Otherwise: shown as `rejected`, or told "a seed failed" so it can fix its code.
- **Recommendation:** as stated in bold. On item 3, telling the student "a seed failed"
  (one fact, no detail) would help it fix NaNs and leaks at most one bit; I would accept
  that if you want it.
- **Your answer:**

## Q-CTRL-7. The temporary interactive session for an agent short of memory

- **Asked by:** lead agent, 2026-12-14, after your answer to Q-CTRL-2: "If the login node
  memory is too low for the agent to work, it can create a temporary interactive session
  with the minimal GPUs needed. Students cannot run jobs on the interactive sessions."
- **My reading:** an agent whose own work (running tests, building, debugging) runs out of
  memory on the login node may ask the lab for a short Slurm allocation on a compute node,
  and do that work there. It is not for trials: trials still go through `submit_trial`.
  Please correct this if you meant something else.
- **What it would take** (my proposal, not built):
  1. A lab tool `request_workspace(minutes, gpus=1)`: `serve` asks Slurm for an interactive
     allocation in the shared QOS with the fewest GPUs (one GPU is a quarter node), charged
     to the agent's allocation and counted in `jobs.total_max`.
  2. The agent's commands run there in a container like a trial's (no network, read-only
     image), with its clone mounted. Agents cannot run Slurm themselves, so the lab starts
     and ends the allocation; it ends at the time asked or when the agent releases it.
  3. "Students cannot run jobs": the session runs the agent's commands only, never
     `submit_trial`, and nothing it produces counts as a trial result.
- **Questions:** (a) build it as above, after Phase 1; (b) build it only if Phase 1 shows
  agents running short of memory; (c) a different design (please describe).
- **Recommendation:** (b). With two students the estimate stays under the 30 GiB limit, and
  this is a large piece (a new tool, a Slurm allocation the lab manages, a remote container).
  This is my reasoning.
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
- **Your answer (14 Dec 2026, verbatim):** "I will try to create a new account and provide
  keys for that account. Wait on this until I can create the account."
- **Status:** waiting for you. Read as option (b) for the token, and for the usage reading
  too: the lab should read the new account's usage, not your own. S12, S13 and the short S2
  wait until you provide the keys; no work depends on them before package 3b-2.
