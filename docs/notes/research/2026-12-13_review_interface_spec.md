---
kind: research
area: interfaces
status: done
opened: 2026-12-13
---

# Adversarial review of the interface specification (WP2a draft)

Reviewed: `docs/notes/plans/interface_spec.md` (draft of 2026-12-13, cited as "spec L<n>").
Sources: Build Plan v0.1 (`resources/build_plan.md`, "Plan L<n>"), the decision log
(D-001 to D-021), the open and answered questions, the build order, the research notes
(audit, consistency pass, container wall, SP-cli), `docs/sites/perlmutter.qmd`, and the
the_lab.api source at commit `3641d23` (cited as `file:line` under `the_lab/`). I read code;
I started no server, container, agent or job.

## Summary

The spec is careful and most of its the_lab.api citations are right (list under
"the_lab.api facts checked"). Its weak point is the boundary where the lab side touches
things agents or agent code wrote. The spec says "untrusted" in several places but never
says *how* the lab reads such files, and the gaps are real:

1. **Critical.** Lab-side reads of agent-written paths follow symbolic links and git
   "gitfiles". An agent can make `get_trial` print a line of any file the owner can read,
   make the gate-3 fetch copy the private repository into the mirror that every agent
   reads, and make the scorer read a hidden reference as its own prediction. A FIFO hangs
   the single lab process.
2. **High.** Six more: the managed-settings drop-in folder and the missing managed keys;
   the predictable sockets folder in shared `/tmp`; a single-writer guarantee that holds on
   one node only; agent-supplied overrides written into a bash script that runs outside any
   container; hidden material (planted methods) reaching agent code and agent-visible
   records; and a trial state machine with contradictions (Slurm requeue against
   `retry_of`, D-014 against P3, `approved` against `pending`), plus a Phase 1 in which no
   candidate can ever be nominated.
3. **Medium.** Eight, chiefly the Slurm query budget having no single enforcer, hidden
   numbers able to reach the notebook, where the scorer runs, and the usage reading.

WP4, WP5 and WP7 cannot be coded from the WP2a sections alone without about twenty
guesses (listed below). The most consequential are the packing and QOS rule, the
the_lab.api resource configuration, and the trusted preamble the_lab.api requires.

## Findings, ranked

### F1. Critical. Lab-side reads of agent-written paths follow symlinks and gitfiles

- **Where.** Spec L102 (lab reads `home/.lab/usage.json`), L101 and L796-800 (gate 3
  fetches from `agents/<id>/clone`), L575 (`outputs: [{path, sha256, bytes}]` computed
  lab-side), L680 (`get_trial` returns the last line of `out/train_log.jsonl`), L667 (Hydra
  `.hydra/config.yaml`, W&B folder in `out/`), L138-141 (scorer mounts `/in`, `/refs`,
  `/eval`).
- **Evidence.** Plan L620-631: "Everything written inside a container is untrusted input."
  The spec repeats "untrusted" (L102, L575, L667) but gives no rule for file type, link
  following or size before reading. Agent code knows host paths: the spec documents the
  layout in this public repository (L80-103), and a container's `/proc/self/mountinfo`
  shows the source path of every bind mount (standard Linux behaviour; not measured
  here).
- **What goes wrong.**
  1. *Arbitrary file read through `get_trial`.* Trial code writes
     `out/train_log.jsonl` as a symlink to `<pa>/private/<lab>/lab.yaml` or to a hidden
     case file. Inside the trial container the link dangles, so nothing fails. Lab-side,
     `get_trial` follows it and returns the target's last line to the agent. This breaks
     S18.
  2. *Private repository published to all agents through gate 3.* The agent replaces
     `/work/.git` with a symlink, or with a gitfile (`gitdir: <host path>`), pointing at
     `<pa>/private/<lab>/.git` or at the hidden server's clone. `git fetch <clone path>
     <branch>` on the host opens that repository (git's local transport resolves `.git`
     files and links). The agent names the branch itself (`submit_trial`'s `branch`
     argument, spec L729), so it asks for `main`. Gate 3 then pushes the fetched commit to
     `mirror.git` (L798), which every agent mounts. The same works through
     `objects/info/alternates` in the clone. Hooks-off flags (L797) do not help: no hook
     is involved. This is my reading of git's behaviour, not a test. SP-gitfetch tests
     hooks, fsmonitor and `uploadpack.*` only, so it would not catch it.
  3. *Prediction equals reference.* In a full evaluation the agent's code writes
     `out/pred_3.npy` as a symlink to `/refs/<case>.npy`. That path dangles in the trial
     container but resolves inside the scorer container, which mounts `/refs` (L140). The
     error is then zero, or the scorer fails on log(0), depending on code nobody has
     written yet.
  4. *Denial of service.* A FIFO or `/dev/zero` named `usage.json` or `pred_0.npy` blocks
     or floods `open()`/`read()` in the one asyncio process (L67). That stops the proxy,
     the console and every agent.
  5. The sha256 and size of any host file come back through `get_trial`'s `outputs`.
- **Proposed change.** Add one rule to Section 9 and use it everywhere the lab reads from
  an agent-writable tree:
  - open with `O_NOFOLLOW` on every path component (or `openat2` with
    `RESOLVE_NO_SYMLINKS | RESOLVE_BENEATH`);
  - accept regular files only (check `fstat` after opening);
  - check the size limit before reading;
  - never echo file content into an error.
  - The scorer applies the same rule to `/in`.
  - For gate 3, run the fetch inside a throwaway container that mounts only the agent clone
    (read-only) and a staging bare repository, so links to host paths dangle. Then push
    staging to the project repository with hooks off, `GIT_CONFIG_NOSYSTEM=1` and
    `GIT_CONFIG_GLOBAL=/dev/null`. Refuse branch names outside `refs/heads/<agent's
    approach branches>`.
  - Add these attacks to S18 and S19.

### F2. High. Managed settings: drop-in folder left writable; required keys not specified

- **Where.** Spec L123 (only the file is mounted at the managed path), L154-158 (image),
  L825-830 (hooks).
- **Evidence.** SP-cli found that Claude Code 2.1.336 reads `managed-settings.json` *and*
  the drop-in folder `managed-settings.d` under `/etc/claude-code`. Plan L602 requires the
  managed file to set `allowManagedHooksOnly`, `crossSessionInbound: refuse`, and to deny
  `SendMessage` and `ListAgents`. S6 and S19 attack "edit settings to remove a hook" and
  "writing the managed settings file". In podman-hpc, root inside the container is the
  owner outside it (`perlmutter.qmd` §2). The `python:3.12-slim` image runs as root.
- **What goes wrong.**
  1. *Conjecture:* unless the container's root filesystem is read-only, the agent creates
     `/etc/claude-code/managed-settings.d/x.json` in the writable layer, and that file is
     read with managed precedence. How drop-in files merge with the main file is not
     known to me.
  2. The spec never lists the managed keys, so WP3b-1 must guess them.
  3. Peer approach branches, which agents fetch from the mirror (L830), can carry
     `.claude/settings.json`, `.mcp.json` and `CLAUDE.md` into another agent's `/work`.
     Without `allowManagedHooksOnly` and `--strict-mcp-config`, that is cross-agent code
     execution (S19). With them, it is still prompt injection.
- **Proposed change.**
  - Mount the whole `/etc/claude-code` folder read-only, with an empty
    `managed-settings.d`, or run the agent container with `--read-only` plus a tmpfs.
  - List the managed keys in Section 1.4.
  - Add `--strict-mcp-config` (SP-cli lists it) to the entrypoint.
  - Add a test that writes to the drop-in folder.

### F3. High. Sockets folder at a predictable path in shared `/tmp`

- **Where.** Spec L103, L221 (`/tmp/autoresearch-$USER/<lab>`), L68, L838.
- **Evidence.** Login nodes are shared by many users (`perlmutter.qmd` §4). `/tmp` is
  world-writable, and any user can create a name in it first. The spec says "created with
  mode 0700 by the lab manager" (L82) but does not say what happens if the folder already
  exists.
- **What goes wrong.** Another user pre-creates `/tmp/autoresearch-<user>/<lab>/`, or a
  symlink there. If the lab reuses it (`mkdir -p` succeeds on an existing folder), that
  user can place `thelab.sock`. The proxy connects to it and sends the **admin Basic
  login** in `Authorization` (L839). The same applies to `console.sock`, which receives
  the owner's password. This is a standard `/tmp` squatting attack and needs no bug in
  the lab.
- **Proposed change.**
  - At start, `lstat` every component the lab creates. Refuse unless each is a real
    folder owned by the owner with mode `0700`.
  - Or use a per-user runtime folder if Perlmutter provides one (unverified), or a
    `mkdtemp` name recorded in `state/`.
  - Add the check to S11.

### F4. High. The single-writer guarantee holds on one node only

- **Where.** Spec L67, L964, L977 (`serve.pid` in the node-local sockets folder refuses a
  second copy).
- **Evidence.** Plan L800: "If the named login node stays down, the lab starts on another
  node from the same files." the_lab.api allows one server per repository, with only
  in-process locks (`private_app.py:64-74`; audit §6).
- **What goes wrong.** An `autoresearch start` on a second login node, while the first
  still runs, sees no `serve.pid`. Both processes then write `state/` and the notebook, and
  both start the_lab.api servers on the same `.the_lab/`. Nothing detects it.
- **Proposed change.**
  - Keep a lock record on home (`state/serve.lock` with host, pid and start time), checked
    at start.
  - Take it over only with `--force`, after the owner confirms that the old node is down.
  - Add a two-node case to S16.

### F5. High. Agent-supplied overrides are written into a bash script that runs outside every container

- **Where.** Spec L648-649 ("The lab writes the script"), L665, L729 (`overrides:
  list[str]`), L793-795 (gate 2 checks keys only).
- **Evidence.** The wrapper changes into the agent's checkout and runs `script.sh` there,
  as the owner, on the compute node, outside any container (`executors/slurm.py:712`,
  `:753`). Hydra override values are free strings, and the plan says "the job script
  runs outside the trial container" (spec L666).
- **What goes wrong.** A value such as `model.name=$(cat ~/…)` or one containing a quote
  or newline, interpolated into the `srun … podman-hpc run … <overrides>` line, runs on
  the host. Gate 2 checks keys only, so it does not stop this.
- **Proposed change.**
  - Never put an agent string into the script.
  - Write each trial's overrides, seed and steps to a JSON file in `trials/<T>/`, mount
    it read-only, and have the container's entry read it.
  - Restrict values to Hydra's override grammar, parsed with Hydra's own parser and
    refusing `+`, `~` and `hydra/` group overrides for agents.
  - Add a test with shell metacharacters.

### F6. High. Hidden material reaches agent code and agent-visible records

- **Where.** Spec L137 (`private/<lab>/methods` → `/private` on `PYTHONPATH` "only in
  hidden runs"), L143 ("no container mounts `<pa>/private`"), L569-571, L731 (`get_trial`
  hides detail for `full_eval` and `locked_test` only), L469 (hidden runs charged to the
  problem pool).
- **Evidence.** D-013 and `CLAUDE.md`: the private repository is "mounted into no
  container". D-019: planted checks are hidden (S18). Full evaluations run the *agent's
  commit* on hidden inputs (Plan L238, L1037).
- **What goes wrong.**
  1. A `full_eval` or `locked_test` run executes agent code with `/private` on its path,
     so that code can read the planted and known-answer methods. It has no network, but
     its exit status and rounded score are side channels, and a later trial can test what
     it learned.
  2. `kind: planted` runs are not filtered by `get_trial`. Their run records list
     `overrides` that name the private `_target_`, and trial ids are sequential across
     kinds, so a student can enumerate them.
  3. Planted runs are charged to the problem pool, which `read_rules` and `lab_state`
     show to agents, so their existence and cost are visible.
  4. The spec departs from D-013 silently. It mounts files from `private/<lab>/` into
     the scorer (`/eval`, `/refs`), hidden runs (`/private`, `/cases`) and every agent
     (`secrets/claude_token`, `state/agents/<id>/proxy_token`, L121-122). L143 then says
     no container mounts `<pa>/private`.
- **Proposed change.**
  - Mount `/private` only for `planted` and known-answer kinds, never for agent commits.
  - Make `get_trial`, `leaderboard`, `lab_state` and catch-up messages exclude every
    hidden-server kind unless the caller nominated it.
  - Charge planted runs to a lab-side pool that agents cannot see.
  - Replace L143 with an explicit, owner-approved list of what from `private/` is mounted
    where, and record it as a decision that amends D-013.

### F7. High. The trial state machine has contradictions and dead ends

- **Where.** Spec L248, L621-644, L816-818, L973-975.
- **Evidence and what goes wrong.**
  1. *Requeue against retry.* the_lab.api submits with `--requeue` (`executors/slurm.py:646`;
     audit §2 P12 item 4), and the spec keeps per-attempt folders
     (`attempt-<SLURM_RESTART_COUNT>`). Yet L638 also makes a node fault create a new
     trial with `retry_of`. After a node fault, Slurm re-runs the whole job *and* the lab
     submits retries. That runs the trials twice and double-charges them. Which attempt's
     `exit` and `out/` count is unstated, and a trial already `finished` in attempt 0
     gets a new `started` file in attempt 1.
  2. *Failed submit.* L974-975 makes a refused submit `failed` (P3). D-014 says "a
     submission Slurm refuses waits in the lab's pending list". A refusal at the debug
     QOS's queue limit (5) would kill trials.
  3. *Job cap state.* L248 says trials past `jobs.total_max` "stay `approved`". Gate 10
     (L816-818) says the same condition "leaves the trial `pending`", and L627 makes slot
     availability part of `pending → approved`.
  4. *No exit from `finished`.* If the scorer crashes or never writes a file, the trial
     stays `finished` for ever. There is also no `failed` from `finished`.
  5. *Gate 1 against roles.* Gate 1 requires "caller is a student", while `submit_trial`
     is open to skeptics and reviewers (L729).
  6. *Unstarted experiment at cold start.* A crash between creating and starting the
     experiment (L969) leaves it `pending` in the_lab.api. Cold start "records" the match
     (L973-974) but does not start it.
- **Proposed change.**
  - Decide one recovery path: either `--no-requeue` and `retry_of`, or requeue with "the
    highest attempt counts" and no `retry_of`.
  - Make Slurm refusals `pending` with a backoff, and keep `failed` for errors the lab
    caused itself.
  - Pick `pending` for every hold.
  - Add `finished → invalid` (with `invalid_reason: scorer_error`) after N scorer
    attempts.
  - At cold start, start a matched experiment that is still `pending`.
  - Write the table as a code-checkable transition list, with a test that every
    non-terminal state has an exit.

### F8. High. Phase 1 cannot nominate a candidate or count a failed seed

- **Where.** Spec L692-700 (placeholders), L732 (`nominate_candidate` requires "commit … in
  a passed review range (C-31)"), L633 (`invalid` "counts as a failed seed").
- **Evidence.** Phase 1 has no code review (L692), and the placeholder table does not
  relax `nominate_candidate`. `acceptance_test` refuses non-finite or non-positive scores
  and masked arrays ("a missing score is a failure", `autoresearch/acceptance.py:179-193`),
  so it cannot take a failed seed. The acceptance-rule guide ("Dropping failed seeds")
  requires that a failed seed count against the candidate.
- **What goes wrong.** In Phase 1 no candidate can be nominated, so the acceptance path the
  spec calls "real" in Phase 1 (L694) never runs. If it did run, `invalid` and `failed`
  seeds have no defined score to pass.
- **Proposed change.**
  - Add `nominate_candidate`'s review check to the Phase 1 placeholders, recorded as
    `review: not_available` in the candidate record.
  - Define how a failed seed enters `acceptance_test`. Either the candidate is rejected
    outright when any challenger seed fails, or a stated penalty score is used. This is
    the owner's choice, so add it as a question.

### F9. Medium (high once Phase 2 starts). `what_if` lets an evaluator patch read hidden references

- **Where.** Spec L734 (`what_if` takes "rule params or evaluator patch path" and returns
  rounded scores).
- **Evidence.** Plan L990: "The reference data stays hidden from it." C-26 (adopted, spec
  L1004): the investigator reads no hidden code.
- **What goes wrong.** A patched evaluator runs against `/refs` and returns a number. The
  patch can make that number encode reference values, so repeated calls leak references to
  an agent with internet access.
- **Proposed change.**
  - Evaluator patches run only on working-evaluation cases.
  - On hidden cases, `what_if` accepts only parameters of the acceptance rule.
  - Or a patch is applied only after the owner approves it.

### F10. Medium. The Slurm query budget has no single enforcer

- **Where.** Spec L185-187 (`max_queries_per_minute` covers "all commands"), L186
  (`poll_seconds` per server), L678-681.
- **Evidence.** The P4 cache is a module-level cache inside one the_lab.api process (audit
  §2 P4). The spec runs two such processes plus the lab's own hourly `sacct`. the_lab.api
  also calls `sacct` per job at completion and retries it every 15 s while accounting lags
  (`executors/slurm.py:983-1039`; `runner.py:1519-1534`). `sbatch` and `scancel` count
  too. S15 requires "within 2 per minute in total" (Plan L1257).
- **What goes wrong.** Each process paces only itself, so the total is not bounded and S15
  can fail under bursts (several completions at once).
- **Proposed change.** Pick one enforcer and say which:
  - either a token bucket in a file under the sockets folder, shared by the patched
    executors and the lab;
  - or route every Slurm command of both servers through one patched function that the
    lab configures.
  - State that P4 also batches `accounting_status`.

### F11. Medium. Hidden numbers can reach agent-readable records

- **Where.** Spec L544 (report table cells `{{T-000123:<metric>}}` filled by the tool),
  L607 (decision-log kind `acceptance`, `value` "kind-specific"), L614-617 (event `data`
  unconstrained; only `summary` is restricted), L597-599 (catch-up messages built from
  events).
- **Evidence.** The notebook, including `decisions.jsonl` and its git history, is mounted
  read-only into every agent (L127). Plan L1037: agents see only the overall score and
  verdict. C-11 and C-13 (adopted).
- **What goes wrong.**
  - A placeholder naming a `full_eval` trial and a per-case metric would be filled with a
    hidden per-case number.
  - An `acceptance` entry holding the unrounded statistic and bound leaks continuous
    feedback.
  - Event `data` copied into a catch-up message can carry anything.
  - Once committed, a leak stays in git history.
- **Proposed change.**
  - One function produces every number that leaves `state/`. For hidden-server kinds it
    returns only the verdict and the score rounded to `delta`.
  - Placeholders and the `acceptance` and event payloads go through it.
  - Add a test that searches the notebook for per-case values after a full evaluation.

### F12. Medium. Where the scorer runs is contradictory

- **Where.** Spec L71 ("Trial, scorer and hidden-run containers: podman-hpc inside Slurm
  job steps"), L69 (hidden server holds "heavy scoring"), L632 ("Scorer, started by the
  lab manager"), L682.
- **Evidence.** Plan L627-630: the scorer runs in its own container on the lab side; only
  heavy scoring is a batch job.
- **What goes wrong.** If every scoring is a Slurm job, it doubles job count against
  `jobs.total_max` = 4 and the debug QOS limits, and it adds Slurm queries (F10). If it
  runs on the login node, L71 is wrong. Either way the builder of WP8 guesses.
- **Proposed change.** Ordinary scoring runs in a `--network none` container on the login
  node, started by `serve`. Heavy scoring is a `kind` launched on the hidden server. Fix
  L71.

### F13. Medium. One agent's usage file can pause or unpause the whole lab

- **Where.** Spec L102, L278-281, L582.
- **Evidence.** All agents share one Claude seat. Plan L851 and S13: "uses the freshest
  reading". The file is agent-written (Plan L849).
- **What goes wrong.** An agent writing `used_percentage: 99` with a fresh timestamp
  pauses every agent. Writing `resets_at` far in the future keeps them paused. Writing 0
  every minute masks real usage and defeats the 95% rule.
- **Proposed change.**
  - Use the maximum over fresh readings, not the freshest one.
  - Clamp `resets_at` to the known 5-hour and 7-day windows.
  - Cross-check with the lab-side `sdk_usage` fallback whenever readings disagree by more
    than a stated margin.

### F14. Medium. the_lab.api agent registration is unspecified, and cold start may lose it

- **Where.** Spec L587 (`lab_api_agent_id` "returned by register"), L839, L977-984.
- **Evidence.**
  - `POST /agents/register` creates branch `agent_init_<id>` and a worktree in the
    server's clone (`routes/agents.py:98-150`).
  - The cap is 64 registered agents (`routes/agents.py:93`).
  - Server start-up prunes entries whose recorded pid is dead
    (`private_app.py:951`, `agents.py:574`).
  - A pruned or missing id makes `X-Agent-Id` "unknown" (`private_app.py:511-535`). The
    message sender's role is then `None` (`routes/messages.py:41-47`), so `role:` routing
    and `wait`-on-messages break.
- **What goes wrong.** WP7 and WP9a must guess the role, the pid and the host sent at
  registration, and whether to re-register (`resume_agent_id`) at cold start. Each agent
  also gets two ids (lab id as `THE_LAB_USER`, the_lab.api id as `X-Agent-Id`), against
  the one-name rule.
- **Proposed change.**
  - Register with no pid, so the entry is never pruned.
  - Re-register with `resume_agent_id` at cold start.
  - State the role mapping.
  - Record that the worktree the_lab.api creates is unused.

### F15. Medium. Students cannot read their own trial's error output

- **Where.** Spec L659 (per-trial `stdout.log`, `stderr.log`), L680, L731.
- **Evidence.** the_lab.api's `/experiments/{ref}/log` reads only the experiment's
  `script.log` (`routes/experiments.py:1871-1923`), and the job folder is never mounted
  (L100). `get_trial` returns state, records and scores but no log.
- **What goes wrong.** A crashed trial shows `failed` with no traceback. Students will
  resubmit blindly, wasting budget.
- **Proposed change.** `get_trial` returns the last N lines of the trial's
  `stderr.log`, read under F1's rule, for visible-server kinds only.

### F16. Medium. Proxy message rule 2 has gaps, and its inputs are undefined

- **Where.** Spec L894-902, L842.
- **Evidence.** `MessageRequest` also accepts `request.responders`, `in_reply_to`,
  `answers`, `thread_id` and `to: thread:<id>` (`schemas.py:261-326`). The messages
  WebSocket takes the agent id from the header *or* the `?agent_id=` query string
  (`private_app.py:1247` handler).
- **What goes wrong.**
  - A student reaches the postdoc through `request.responders`, or by replying
    (`in_reply_to`) to a postdoc message in a thread the postdoc is in.
  - Rule 3 and the "thread has the postdoc as a member" check need thread state that the
    spec does not say how the proxy obtains, and checking it per write is a
    time-of-check, time-of-use race.
  - The WebSocket upgrade must carry the overwritten header.
- **Proposed change.**
  - Extend rule 2 to every addressing field.
  - Keep lab-managed thread ids in `state/`.
  - Resolve membership with one admin `GET /threads/{id}` per write and accept the race,
    saying so.
  - Strip the `agent_id` query parameter and set the header on upgrades.
  - S6 attacks each field.

### F17. Medium. The spec is stale against SP-cli

- **Where.** Spec L118, L123, L125, L1093-1100.
- **Evidence.** `2026-12-13_spike_claude_cli.md` settles the managed path
  (`/etc/claude-code/managed-settings.json`, plus `managed-settings.d`), the
  `--append-system-prompt-file` flag, and `CLAUDE_CODE_OAUTH_TOKEN`. It also finds that a
  resumed session keeps the first system prompt until compaction unless it is started
  with `--system-prompt-snapshot off`.
- **What goes wrong.**
  - The confidence section calls settled facts "from memory".
  - The entrypoint (L158) uses `--resume` without the snapshot flag, so a role-file change
    does not reach a resumed agent.
- **Proposed change.**
  - Update L118-125 and the confidence section.
  - Decide whether resumed agents get `--system-prompt-snapshot off`.

### F18. Low. Smaller consistency points

1. *`~` in paths.* The example `lab.yaml` uses `~/…` paths (L370-373), but L221 says
   `${USER}` is the only variable expanded.
2. *Process name.* The process is named `autoresearch serve` (L67) and `autoresearch start`
   (L168, L920). Say whether `start` launches tmux and `serve`. The other commands
   (`pause`, `reload`, `restore`) are separate processes, so say how they reach `serve`:
   presumably the console socket. As written, they break "one writer" (L964).
3. *Cold-start notebook commit.* Plan L802 says a half-made notebook commit is discarded.
   The spec commits leftover files (L962). This is defensible under the ack-after-write
   rule, but the departure is unmarked.
4. *Token path.* Q-SEC-1 puts the token at `private/secrets/claude_token`. The spec puts
   it at `private/<lab>/secrets/claude_token` (L89).
5. *Missing mount.* `/opt/lab/mcp.json` (L158) is in no mount row.
6. *Run record departs from the plan.* Plan L546 wants the *resolved* Hydra config and its
   hash in the run record. The spec keeps only an untrusted hash reported by the trial
   (L575).
7. *Token rotation.* A single-file bind mount of `proxy_token` (L121) keeps the old inode
   if the file is replaced atomically, so rotating the token needs a container restart.
   Say so.

### F19. Low. Over-building (owner's code-shape rules)

1. *`state/budget.json`* (L581) is derived state, recomputed at every cold start (L981).
   In a single process it is a second copy of what the run records give. Compute it in
   memory, or call it a cache that is never read at start.
2. *Trial state in three places:* `trial.state` events (L621), `result.json.failure`
   (L575), and the the_lab.api experiment status. Name the events the only source, and
   make `failure` a field of the event.
3. *The full `lab.yaml`* includes Phase 2 to 4 keys (allowances, rounds, meetings, away,
   digest) under `extra="forbid"` with required values. Make those sections optional
   until `lab.phase` reaches them, or Phase 1 configuration carries about 40 unused keys.
4. *HMAC on approvals* (WP2b, L917-918). `serve` both signs and verifies, and agents cannot
   write the notebook. Name the threat it stops, or drop it for Phase 1 (the plan asks
   for "an approval token", Plan L1265, which a closed request plus its hash may satisfy).
5. *Two the_lab.api servers* (L69). This is defensible: filtering about 30 read routes is
   indeed fragile. But it doubles memory, polling, registration and cold start. It should
   stay on the owner's list with those costs.

## the_lab.api facts checked (at `3641d23`)

Verified as the spec states them:

- `private_app.py:64-74` (one repository per process);
- `executors/slurm.py:169-171`, `:305-311`, `:636` (`--job-name=thelab-{label}`, where the
  label is `<idea>.<seq>`, `store.py:589`), `:836-838`;
- `store.py:600` (initial status `pending`);
- `runner.py:62-82` (`EXPECTED_COMMIT`), `:223-229`;
- `deps.py:130-147`, `:350-371`;
- `jsonio.py:47-63` (`fsync` optional, no folder `fsync`);
- `lab_api_mcp.py:113-177`, `:207-238`, `:210`, `:330-341`, `:700-705`;
- `routes/experiments.py:219`, `:728`;
- `routes/ideas.py:81`, `:181`, `:993`, `:1091`;
- `routes/queue.py:133`, `:142`;
- `routes/agents.py:98`, `:432-435`, `:456`;
- `routes/overview.py:659`, `:677-680`, `:1146`;
- `private_app.py:383-403`, `:1247`;
- `cli.py:1002-1007`.

Points the spec omits that a builder needs:

1. **A trusted preamble is mandatory.** Every script the create route writes is wrapped
   with a `source .the_lab/preamble.sh` line (`routes/experiments.py:192`,
   `deps.py:82-96`). The executor then refuses to submit unless a trusted
   `.the_lab/preamble.sh` exists in the server's repository, and copies it over whatever
   the agent's commit ships (`executors/slurm.py:419-460`). The lab must therefore provide
   one (an empty file works), or every submit fails. This also closes what would
   otherwise be a host-side code-execution path through a committed
   `.the_lab/preamble.sh`, so the spec should say the file is required and lab-owned.
2. **`instance_id` is a random 8-hex id.** It is created in `.the_lab/instance.id`
   (`store.py:143-151`), not `lab.instance` (spec L213), unless the lab writes the file
   before the server's first start.
3. **`git_repo_path` is not namespaced by instance.** Only `remote_base` is
   (`executors/slurm.py:313-320`). This matches the spec's per-server `bare/*.git` paths.

## Builder guesses

**WP4 (pinned the_lab.api):**

1. The resource configuration the lab writes, and how: `ssh_host: local`,
   `partition: null`, `account`, `qos`, `constraint`, `gres`, `remote_base`,
   `git_repo_path`, `python`, `env_vars`. Written by admin `PUT /resources` at start, or
   in `queue.json`?
2. How a batch picks its QOS (debug, shared or regular): through `meta.slurm_options` or a
   resource per QOS?
3. Whether `--requeue` stays (F7).
4. The trusted `.the_lab/preamble.sh` and `instance.id` (above).
5. What removing the callbacks leaves in the wrapper: the progress watcher; whether
   `THE_LAB_TOKEN` is still written, which `SCRIPT_GUARD` requires (`deps.py:74-79`).
6. Whether P4 also batches `sacct`, and how two processes share the budget (F10).
7. P3 against D-014 (F7).

**WP5 (trial job template):**

1. The packing rule: trials per job, one GPU per step, CPU and memory per step, nodes for
   a 10-seed arm, and when to use the shared QOS (S17 requires "2 trials in the shared
   queue charged half a node").
2. How overrides, seed and steps reach the container (F5); the working folder and
   `hydra.run.dir=/out`.
3. The output contract: where working-evaluation case inputs come from, file names per
   case, shapes and units. `outputs.files` is only a glob.
4. How the bash job script writes `started` and `exit` durably.
5. Which attempt counts (F7).
6. Where podman-hpc finds the image on a compute node (`SCRATCH=<sa>/podman` and the
   squash folder); `env -i` inside `srun`.
7. Which kinds get `/cases` and `/private` (F6).
8. Whether `srun`'s own and podman-hpc's error lines go to the per-trial `stderr.log`.
   `runner.py:1711-1740` fails the whole experiment on `"\nError:"` in `script.log`, and
   podman prints lines starting `Error:`.

**WP7 (proxy):**

1. The exact read-only subsets of `MESSAGES` and `THREADS` for the skeptic.
2. Where lab-managed thread ids and membership come from (F16).
3. Handling of `request.responders`, `in_reply_to`, `answers`, `to: thread:<id>`
   (F16).
4. WebSocket header and query rewrite (F16).
5. How "the visible server restarted" is detected, for re-fetching `/openapi.json`.
6. Registration and unknown ids (F14).
7. Whether `/lab/v1/*` is implemented in WP7 or WP9 (same process).
8. Where the rate counters (30 writes per hour) live across restarts.
9. The status code and body of a refusal, so that the bridge shows a useful error.

## Decisions the owner should look at first

1. **F1:** the rule for reading agent-written files, and running the gate-3 fetch in a
   container. Without it, S18 and S19 cannot pass.
2. **F6:** what from `private/<lab>/` is mounted where. This is a written amendment to
   D-013, and `/private` must stay out of agent-commit runs.
3. **F2:** mount the whole managed-settings folder, the managed keys, and
   `--strict-mcp-config`.
4. **F7 and F8:** requeue or retry; failed submit waits or fails (D-014); how a failed
   seed enters the acceptance rule; relaxing the review check for Phase 1 candidates.
5. **F3 and F4:** where the sockets folder lives and how ownership is checked; a lock on
   home against a second `serve`.
6. **F12:** where ordinary scoring runs.
7. Whether the two-server design is worth its costs (F19, item 5).

## Testability

Most WP2a rules have an obvious test (state transitions, gate order, allowlist, filtered
document, durable writes, S16 kill points). These do not yet:

- "Hidden kinds are filtered by kind" (L731) names no field list. Make it a list, and
  test that no hidden-kind field leaves `state/`.
- "Keep `components` unchanged (schemas carry no secrets)" (L853). Test that the
  filtered document contains no default or example value from `lab.yaml` or the secrets.
- "The socket names the agent before any credential is read" (L836) needs a test with a
  correct token on the wrong socket.
- F1, F3 and F4 need new attack tests (symlink, FIFO and gitfile in `out/`, the clone and
  the home folder; pre-created sockets folder; a second `serve` on another node).
- Section 10 item 5's reasoning (power at the tenth candidate) is labelled as reasoning,
  which is right. It is not a testable claim.

## Confidence

- **Sure:**
  - the the_lab.api facts in the section above, read in the source;
  - the contradictions in F7 (items 2, 3 and 5) and F12, which are textual;
  - F8, from the spec's own placeholder table and `acceptance.py`;
  - F15, from the routes;
  - that the spec gives no rule for symlinks, file types or ownership (F1, F3).
- **Fairly sure, not tested:**
  - that `git fetch` from a local path follows a `.git` symlink or gitfile, and honours
    `objects/info/alternates` (F1 item 2);
  - that `/proc/self/mountinfo` in a podman-hpc container shows the host source paths;
  - that `/tmp` squatting works on Perlmutter login nodes (standard Linux; not measured).
- **Conjecture:** that the agent container's root filesystem is writable, and that a
  drop-in file in `managed-settings.d` takes managed precedence (F2). An S19 test in
  SP-agent settles both.
- **Not checked:**
  - whether `GET /messages` with the admin login and an agent's `X-Agent-Id` returns
    other agents' direct messages;
  - the WP2b sections in depth;
  - the consistency pass item by item beyond those the spec cites.

## Connections

- F1 is the classic confused-deputy problem: a privileged reader acting on paths chosen
  by an unprivileged writer. `openat2` with `RESOLVE_BENEATH` was added to Linux 5.6 for
  this case. Container runtimes (runc) handle bind-mount sources the same way.
- F3 is `/tmp` squatting, the reason per-user runtime folders exist (`$XDG_RUNTIME_DIR`
  in the XDG base-directory specification).
- F11 and F9 are instances of the adaptive-data-analysis leak: every extra bit returned
  from a holdout set reduces its validity (Dwork et al., 2015, *Science* 349, 636; the
  "reusable holdout"). Rounding to `delta` is the plan's version of that defence, and it
  only works if every path out is rounded.
