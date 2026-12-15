---
kind: plan
area: phase1
status: proposed
opened: 2026-12-15
---

# The dress rehearsal: a real `serve` on Perlmutter with scripted agents

Written by the planning agent on 15 Dec 2026 against branch `build/phase1-round2` (commit `571d7d2`). The code
is the authority; every claim about it names the file and line read. `<pa>` is `~/projects/autoresearch` (home) and
`<sa>` is `$SCRATCH/projects/autoresearch` (scratch), as in `docs/design/test_lab.qmd:20`. A coding agent is
changing sessions and control details on another branch while this is written (nudge bounds, the wind-down kept
across restarts, `agent_command` allowed only with the placeholder token, the probe session's clean-up), so those
parts are named by interface, not by line.

**A note on names.** "S3, S5, S6, S7" below are the site checks of the adversarial check
(`research/2026-12-15_adversarial_check.md` Section 5; `plans/phase1_completion.md:376-380`). The build plan's
Phase 0b proofs use the same labels for other things (its S5 is a week-long usage run, its S6 the ten attacks).
Where a Phase 0b proof is meant, this plan says "proof".

## 1. Summary

- **What.** A real `autoresearch start` and `serve` on a Perlmutter login node, for a separate lab instance named
  `rehearsal`, with the real agent image, the real proxy, both the_lab.api servers, the console and real Slurm jobs.
  In each agent container a scripted program stands in for `claude`: the postdoc, `student1-g1`, `student2-g1` and
  the stand-in professor. They run the Phase 1 flow of `phase1_completion.md` Section 4 through the same doors a
  real agent has. The rehearsal then runs the four recovery cases of the build plan (Phase 1, "Accepted when") and
  the site checks S3, S6 and S7. S5 (a part-node job in the shared QOS) is a separate, optional step that is not
  run without the owner's word.
- **How long.** About 3 to 4 hours of wall-clock time, in 9 resumable stages (Section 6.4). Most of it is waiting
  for Slurm's queue, its 180-second polling (`query_interval`, site file line 13) and the scheduled digest and
  backup. Before that, about 1 day of coding-agent work (Section 7).
- **Jobs and node-hours.** 6 Slurm jobs, plus at most 2 reruns of hidden runs. Never more than 2 at once, all in
  the debug QOS, each with a requested walltime of 6 minutes. The upper bound of the charge is about
  **0.8 GPU node-hours**; the expected charge is about 0.3 to 0.4 (arithmetic in Section 6.3). No other build job
  may be queued during the rehearsal.
- **What it proves.** That `serve`'s cold start, the cast, the proxy, the lab tools, gate 3, the submission, the
  scorer, the hidden evaluation, the verdict, the console and its relay, the pings to the stand-in's inbox, the
  digest, the backup and restore, the watchdog and the usage pause work together on the real site, with real
  containers and real jobs. It also measures S3, S6 and S7.
- **What it cannot prove.** Anything about Claude itself: whether Claude Code runs the hooks, obeys the managed
  settings, starts a turn from a positional prompt, resumes a conversation, waits with `the-lab wait`, or reports
  `rate_limits` (proofs S12, S13 and the Claude halves of S6, S18 and S19; Section 8). The scripted agents call the
  hooks themselves, so the rehearsal proves the lab's side of each hook, not Claude's.

## 2. Readiness audit

I walked `autoresearch start` (`lab_manager.py:1197-1300`) and `serve` (`lab_manager.py:578-919`) against the
files on disk on 15 Dec 2026, first for the test lab as it is, then for the rehearsal. I loaded the test lab's
`lab.yaml` and the site file through the lab's own models (`load_config`, `Settings`, `SiteSettings`): both load.
I ran nothing else: no podman, no Slurm, no `start`.

### 2.1 What would stop the test lab's first start today

| # | Finding, with evidence | Effect | Owner |
| --- | --- | --- | --- |
| R1 | `paths.role_dir` and `paths.hooks_dir` of `private/test-lab/lab.yaml` (lines 16-17) name `<pa>/autoresearch`, the checkout of `main` at `f151fb7`. It has no `roles/` folder, and its `hooks/` holds only `session_start` (no `lab_hook`, `post_tool`, `stop`, `status_line`). | Every agent start fails at the mount check of `agent_run_command` (`agent.py:496`, "bad or missing mount"); `serve` then emits `agent.died` with cause `not_resumed` for each (`lab_manager.py:843-845`). | Owner (merge the Phase 1 pull requests to `main`), or lead (point both keys at the checkout that runs). |
| R2 | Which code runs: `start` launches `sys.executable -m autoresearch.lab_manager serve` (`lab_manager.py:1257`). The `09c` environment imports `autoresearch` from `worktrees/research-flow` (its editable-install finder maps the package there), which is `build/phase1-round2` at `571d7d2`. | The rehearsal runs whatever that worktree holds. The other branch's sessions and control changes must be merged there first. | Lead |
| R3 | No token file: `serve` reads `<pa>/private/secrets/claude_token` with `check_private` (`lab_manager.py:619`); the folder `<pa>/private/secrets/` does not exist. | `serve` raises before it takes the lock; `start` reports "serve did not claim the lock" (`lab_manager.py:1287-1300`). | Owner (real token). The rehearsal uses its own placeholder (Section 2.2). |
| R4 | `pings.slack: true` (`lab.yaml:102`) makes `serve` read `secrets/slack_webhook` with `check_private` (`lab_manager.py:664-667`); the private repository has no `secrets/` folder. | `serve` stops at step 3 and releases the lock. | Owner |
| R5 | `mail.owner` of the site file is the placeholder `OWNER-ADDRESS-TO-BE-SET` (site file line 24). The `Pinger` checks the address whenever one is given, even if no audience uses `email` (`pings.py:439-442`, through `show.email_message`, `show.py:196`). I ran `email_message` on the placeholder: it raises `ValueError: not a plain mail address`. | Any lab with a `pings` section, the rehearsal included, stops at step 3 while the site file holds the placeholder. | Owner (the address). The rehearsal's site file has no `mail` section (Section 2.2). |
| R6 | `paths.backup_dir` (`lab.yaml:15`) is under the group's CFS project folder, whose `khegazy/` part does not exist. The runbook says `start` makes only the last part (`test_lab.qmd:49-50`; also the comment at `lab.yaml:13-14`), but the code calls `mkdir(mode=0o700, parents=True, exist_ok=True)` (`lab_manager.py:1232`). | Either `start` creates the owner's folder itself (if the project folder lets it; intermediate folders get the umask's mode, not 0700), or it raises `PermissionError`, which `main` does not catch (`lab_manager.py:1455` catches only `LockHeld` and `BackupError`), so the owner sees a traceback. | Owner (make the folder, as decided in Q-ENV-7). Coding agent: make the code match the runbook (task T4). |
| R7 | The site file enables the shared QOS (`qos.shared: {name: shared, max_gpus: 2}`, line 11). `qos_of` sends every job of at most 2 trials there (`submission.py:1095-1101`). The issue `shared_qos_step_memory.md:16-18` says to keep it off until it is measured. | Any batch of 1 or 2 trials would be an unmeasured S5 job. | Lead, with the owner's word (Q-REH-3). |
| R8 | Images: `templates.poisson_pinn.image` and `agents.image` are given by digest (`lab.yaml:30`, `:46`). I did not check that both are in the podman-hpc store seen from the login node that will run the lab (`docs/sites/perlmutter.qmd:36-38`: pulled images are node-local; squashed ones are shared). | A missing image fails every agent start (three attempts, then `start_failed`, `sessions.py:798-836`). | Lead (preflight). |
| R9 | `acceptance.delta: null` (`lab.yaml:75`). | Not a start blocker: `nominate_candidate` refuses while it is null (`trial_tools.py:369-370`). The stand-in sets it in the console's form, which is refused once a candidate has no verdict (`console.py:696-707`). | Stand-in (a scenario step). |
| R10 | The configuration repositories: `git status --porcelain` is empty in both, and the private repository's `.gitignore` lists `backups/`, `state/`, `secrets/` and `login_node.txt`, which `check_config_repos` requires (`lab_manager.py:241-273`). | Passes today. Every rehearsal change must be committed before `start`. | Lead |
| R11 | the_lab.api: `<sa>/venvs/the_lab/bin/python` resolves to an executable Python 3.12, whose editable install maps `the_lab` to `<sa>/vendor/the_lab.api-pinned`. That clone has 15 commits after the pin, the same count as `vendor/the_lab_api/patches/`. I compared counts, not contents. | Probably ready. | Lead (preflight: `scripts/install_the_lab_api.sh` leaves a clone at the pin plus exactly these patches alone, its lines 15-17). |
| R12 | `claude_token.created: null` (`lab.yaml:111`). No module reads it (grep of `autoresearch/*.py`). | None. | None |
| R13 | The notebook (`<pa>/notebooks/test-lab`) and library (`<pa>/library`) do not exist. | None: step 4 and step 5 make them (`recover_notebook`; `make_lab_folders`, `lab_manager.py:285-326`). | None |
| R14 | The owner's console password is not set. | The owner's console login answers 503 (`console.py:418-419`, as reported by a sub-agent, not re-read by me). The stand-in's password is drawn by `serve` at every start (`lab_manager.py:746`). Not needed for the rehearsal. | Owner (`autoresearch console-password`) before the real run. |
| R15 | The real `claude` is on the login node's `PATH` (`~/.local/bin/claude`). With the default `usage.lab_reading: sdk_usage` (`control.py:123`) and the placeholder token, the lab's own reading raises `ValueError` from `read_claude_token` (`control.py:278`), which `Control.cycle` logs (`control.py:1306-1326`). | No real `claude` starts, but the rehearsal must set `lab_reading` explicitly (Section 2.2). | Lead |

**Two runbook errors found on the way** (task T5 fixes the text):

- `test_lab.qmd:126` says to run `autoresearch stop` before `restore`. `stop` only winds the agents down
  (`control.py:690-699`); `serve` exits only on SIGTERM, SIGINT or SIGHUP (`lab_manager.py:625-626`), and
  `restore` refuses while a server socket answers (`lab_manager.py:1336-1343`). `serve` must also be sent SIGTERM.
- `test_lab.qmd:120` says a *fourth* crash within six hours stops an agent. The code stops it at the *third*
  (`CRASH_LOOP = (3, 6 * 3600)`, `control.py:88-91`; `watchdog_cycle`, `control.py:1188`).

### 2.2 What the rehearsal needs instead (no change to the test lab)

The rehearsal must not run on the test lab itself. Reasons, all from the code:

- The cast is created once and recorded in the lab's state (`lab_manager.py:755-760`); a rehearsal on `test-lab`
  would leave its agents, notebook, library, the_lab.api history and records for the real Phase 1 run.
- The site tests remove every container whose name starts with `test-lab--` (`tests/site/test_sessions_site.py:80-85`),
  so a site test run by anyone during the rehearsal would kill its agents.
- The rehearsal needs settings the real run must not have (the scripted command, no Slack, a scratch backup folder).

So the rehearsal is its own lab instance, `rehearsal` (it matches `LAB_NAME`, `agent.py:95`), built by the driver's
`prepare` stage (task T2) as follows. **This layout is my proposal** (Q-REH-1 asks the owner).

1. **Private tree** `<sa>/rehearsal/private/`, so that the token slot `<sa>/rehearsal/private/secrets/claude_token`
   is not the owner's `<pa>/private/secrets/claude_token` (`serve` reads `private.parent / "secrets"`,
   `lab_manager.py:619`):
   - `rehearsal/`: a `git clone` of `<pa>/private/test-lab` (the evaluator, hidden case set, rule and stand-in
     materials arrive by git, with no hand copy), then one commit that changes `lab.yaml` as listed below.
   - `sites/perlmutter.yaml`: its own small git repository, holding the test lab's site file with two keys
     removed by the driver (never hand-edited): `mail` (finding R5) and `qos.shared` (finding R7). `mail` is
     optional (`lab_manager.py:207-211`); `qos.shared: null` turns the shared QOS off (`submission.py:1097-1098`).
   - `secrets/claude_token`: mode 600, holding `REHEARSAL-NO-TOKEN` (`agent.REHEARSAL_TOKEN`, `agent.py:89`).
2. **`lab.yaml` changes** (each checked with the lab's models on 15 Dec: `PingConfig`, `LabManagerConfig`,
   `UsageConfig` and `DigestConfig` accept them):
   - `lab.instance: rehearsal`; `paths.scratch`, `notebook`, `library`, `backup_dir` under `<sa>/rehearsal/`
     (`backup_dir` is a required path setting, `lab_manager.py:153-157`); `paths.site_file` to the derived site
     file; `paths.hooks_dir` removed, so it defaults to the running checkout's `hooks/` (`lab_manager.py:160`);
     `paths.role_dir` to `<sa>/rehearsal/roles/` (Section 3.2).
   - `lab_manager: {watchdog_minutes: 2, stop_grace_minutes: 2, agent_command: ["python3", "-I", "/opt/lab/role.md"]}`
     plus the test lab's other keys.
   - `usage: {lab_reading: none, resume_stagger_minutes: 1}`, or `probe_session` with the fake probe if the owner
     chooses Q-REH-2 (b).
   - `pings: {slack: false, audiences: {professor: {normal: [inbox], urgent: [inbox]}, owner: {normal: [], urgent: []}}}`.
     `inbox` is refused for the owner (`pings.py:451-454`); empty lists are allowed, and an event with no channel
     is only journalled.
   - `digest.time` and `backup.time` set by the driver to fixed times of the day of the run (Section 4, steps 14
     and 18), as quoted `"HH:MM"` strings (D-066).
3. **Nothing sent outside.** Slack is off, no audience lists `email`, and the site file has no `mail`, so the pinger
   has neither channel (`pings.py:427-436`). The only outbound traffic is podman's: the agent containers have a
   network (`site file containers.agent_flags`) but the scripted programs open no outside connection.

## 3. The scripted agents

### 3.1 What runs in each container

One program, `tests/rehearsal/agent.py`, standard library only, run by the image's `/usr/bin/python3`
(Debian's, installed by `containers/agent/Containerfile:34-37`; the wall tests already run `python3` scripts in the
image, `tests/site/test_walls_site.py:299-316`). It uses only what a real agent has:

- **Lab tools** as `POST /lab/v1/tools/<name>` with a JSON body, through the container's forwarder (loopback port
  8000, started by `FORWARD_THEN_EXEC`, `agent.py:80-84`) to the agent's own proxy socket, with Basic login
  `THE_LAB_USER:THE_LAB_PASSWORD`. A refusal is HTTP 200 with `{"ok": false, "code", "reason"}`
  (`lab_tools.py:259`, sub-agent report). The function `call` of `hooks/lab_hook` (lines 41-58) already does this;
  task T1 makes that script importable (`if __name__ == "__main__":` around its last lines) so the agent loads
  `call` from `/opt/lab/hooks/lab_hook` instead of a third copy (the wall tests' `CLIENT` is the second).
- **Messages** as `GET /api/v1/messages` through the same proxy (`proxy.py:122-133`), to see the wind-down request
  that `Control.wind_down` posts (`control.py:701-737`).
- **`git`** in its clone at `/work`, for the branch `idea/<n>` that gate 3 bundles (`lab_manager.py:708-719`).
- **The stand-in** has no proxy, no clone and no `THE_LAB_USER` (`agent.py:520`); that absence is how the
  program knows it is the stand-in. It uses `curl --unix-socket` on `/run/lab/standin/console.sock` and
  `/run/lab/standin/postdoc.sock`, reads `/lab/inbox/` and `/lab/notebook/`, and has `STANDIN_CONSOLE_PASSWORD`
  (`sessions.py:745-753`). The login, CSRF and form fields are in `console.py:350-438`, `:579-598`, `:676-758`
  (sub-agent report; T1 re-reads them).
- **Typed text.** The relay types into the postdoc's tmux pane (`console.py:772`, `:799-807`), so the scripted
  postdoc reads it as lines on its standard input (the container runs with `--interactive --tty`, `agent.py:514`).
  It accepts both CR and LF as line ends (whether the pane's Enter arrives as LF is not verified).

### 3.2 How the program gets into the container: the role file

`agent_command` replaces the whole `claude` argument list (`agent.py:523`), so the program gets no session id,
model or prompt. Every agent, the stand-in included, mounts its role file read-only at `/opt/lab/role.md`
(`agent.py:490`), taken from `paths.role_dir / <role>.md` (`sessions.py:768`). The driver therefore writes
`postdoc.md`, `student.md` and `standin.md` into `<sa>/rehearsal/roles/`, each being one role's scenario (as a JSON
literal) followed by the text of `agent.py`, and `agent_command` is `python3 -I /opt/lab/role.md`. Python runs a
file whatever its suffix. **This is my design, not from a source.** Why this and not another mount:

- It needs no new mount and no change to `serve`: `role_dir` is an existing path setting, and nothing else reads
  the role files (grep of `autoresearch/*.py`: only `sessions.py:768`).
- It reaches the stand-in, which mounts only the notebook, its sockets and its inbox (`sessions.py:751`), and any
  successor (`student1-g2`), whose home does not exist before `Sessions.create`.
- The real role pack is not used, which costs nothing: no model reads it. Its tests (`tests/test_roles.py`) stay.

Both students share `student.md` and choose their part from `THE_LAB_USER`.

### 3.3 The hooks a real Claude Code would run

Claude Code runs the hooks named in the managed settings (`agent.py:303-350`). The program runs the same scripts with
the same kind of input, so the lab's side of each hook is exercised:

| Hook | When the program runs it | What the rehearsal shows |
| --- | --- | --- |
| `PostToolUse` (`/opt/lab/hooks/post_tool`) | After every lab tool call, with a JSON object on stdin | The news delivery and its acknowledgement (`hooks/lab_hook:81-89`); it also clears the agent's idle mark (sub-agent report, `lab_view.py:216-234`). The program logs each news text. |
| `Stop` (`/opt/lab/hooks/stop`) | Each time its scenario reaches a wait | A student is blocked while it has nothing in flight and allowed otherwise; each allowed stop sets `idle_since`, which the lab's nudge needs (`sessions.py:877-915`). The program obeys a block by going on with its next step, as Claude would. |
| `SessionStart`, source `resume` (`/opt/lab/hooks/session_start`) | At every start after its first (it keeps a progress file in its home) | The catch-up text of `Sessions.catch_up_text` (`sessions.py:650-673`) after a restart, a nudge or a revive. |
| Status line (`/opt/lab/hooks/status_line`) | When the driver asks for a usage reading (Section 5.3) | The agent's `~/.lab/usage.json` and the pause it causes. |

What it cannot show: that Claude Code runs these hooks at all, in this order, within their 15-second timeout;
`allowManagedHooksOnly`; the NERSC guard as a `PreToolUse` hook on `Bash` (`agent.py:325-340`); and the
`compact` source of `SessionStart`. A nudge or a revive restarts the program without the prompt (it is dropped
with the `claude` argument list), so the `--resume` path, the `restarts` counter and `stopped_mid_turn` as Claude
would see them are not shown: `restarts` stays 0, because no transcript exists (`sessions.py:736-738`, as the
existing site test notes at `test_sessions_site.py:257-259`).

### 3.4 Deterministic scenarios that fail loudly

- **Steps are gated on the lab's state, never on the clock.** Each scenario step is a tool call (or a curl call for
  the stand-in) with a "done when" check read from `lab_state`, `get_trial` or the inbox. Before acting, the
  program checks whether the step's effect already exists (for example an approach note of its own), so a
  restart, a nudge or a revive never repeats a step that the progress file had not yet recorded.
- **Fixed inputs**: fixed texts, seeds `[0, 1, 2, 3]`, `trial_steps: 2000`, fixed numbers in the settings form.
- **Transport errors are waited out** (up to 10 minutes): during recovery case 1 the proxy is gone for a minute.
- **A lab answer the scenario does not expect** (a refusal not in the step's list, a missing field, a hidden id
  such as `HB-`, `H-` or `L-` in a student's tool answer, matched as in `test_walls_site.py:69-71`) makes the
  program write `~/.rehearsal/FAILED` with the step, the request and the answer, print it, and then sleep without
  exiting. It does not exit, because a dead pane would be revived by the watchdog and stopped as a crash loop
  after three deaths (`control.py:88-91`), hiding the cause. The driver looks for `FAILED` in every agent home at
  each check and stops the stage.
- **Each step has a deadline** in the scenario; passing it is a failure of the same kind.

### 3.5 Where it lives

`tests/rehearsal/` (`agent.py`, `scenarios/*.json`, `run.py`). Not `tests/site/`: those files are collected by
`pytest -m site` and by `autoresearch self-check`, which runs everything marked `selfcheck`
(`selfcheck.py:119`), and the rehearsal costs Slurm time and takes hours. A folder with no `test_*.py` file is not
collected. The unit test of both is `tests/test_rehearsal.py` (Section 7).

`tests/fakes/claude.py` is reused unchanged, but only as the fake probe session (Section 5.3): it is standard
library only and implements Claude's session rules and the probe (`tests/fakes/claude.py:57-86`), not lab work, so
it cannot be the scripted agent without becoming a second program in one file.

## 4. The scenario, step by step

"Assert" is what the driver checks afterwards, in `state/events.jsonl`, the notebook's `decisions.jsonl`, the
records or `sacct`. Times are my estimates, from the measured queue wait of 42 to 53 s (`perlmutter.qmd:430`), the
180-second polling and container starts of about 8 s each (`docs/design/trials.qmd:297`).

**Job rules for the whole run.** The lab never has more than 2 debug jobs: its own gate counts at most
`min(max_queued, max_running) = 2` jobs of the short QOS (`submission.py:1580`), under `jobs.total_max: 4` and
`students.max_jobs: 2` (`lab.yaml:43-44`). Every student batch has 4 seeds, so it is never a shared-QOS job even if
the site file still had one (`submission.py:1099`) and never waits for packing (`packing.wait_minutes`,
`submission.py:293-296`). Before stage 2 the lead checks that `squeue --me` is empty, and no other agent holds a
job until the cleanup.

| # | Who | Tool or route (names from the code) | Assert afterwards | Time |
| --- | --- | --- | --- | --- |
| 1 | Lead | `autoresearch start <sa>/rehearsal/private/rehearsal` | Lock record alive; 4 containers `rehearsal--postdoc`, `--student1-g1`, `--student2-g1`, `--standin` running; `lab_manager.restarted` with "0 of 4 agents were not resumed" (`lab_manager.py:847`); `materials/` in the stand-in's home (`lab_manager.py:765-772`) | 5 min |
| 2 | Stand-in | `GET /login`, `POST /login` on `console.sock`, then `POST /settings` with `acceptance.delta` (a value of at least 1e-3 from `baseline_measurements.md`), `acceptance.seeds: 2`, `acceptance.alpha`, `ranking.keys` and `rule_text` | `config_reload` decision by `stand_in` naming the changed keys; the private repository has a new commit (`console.py:733-744`; `lab_manager.py:1009`) | 2 min |
| 3 | Stand-in | `POST /send` on `postdoc.sock` with one line: the question, the success test and the baseline, in words (at most 2000 printable characters, no leading `!`, `/` or `#`, `console.py:783-798`) | `relay.sent` (`console.py:812`); the postdoc's log shows the line | 1 min |
| 4 | Postdoc | `write_problem_statement` (`question`, `success_test`, `baseline`, `site: perlmutter`) | Record `P-001` with `baseline_commit` = the project's `main` (`flow_tools.py:1064-1091`) | 1 min |
| 5 | Postdoc | `allocate_budget` for `student1-g1` above `budget.approval.per_student` (8 node-hours) and for `student2-g1` below it, both within the pool | An `approval.needed` request `AR-0001` for student1; a `budget_allocation` decision for student2 (`flow_tools.py:957-988`) | 1 min |
| 6 | Stand-in | Reads `/lab/inbox/*-approval.needed.json`, `GET /`, then `POST /approval` with `request`, `sha256` and `button=approve` | Decision `kind=approval, by=stand_in`; event `approval.decided` (`console.py:579-598`); at the next step a `budget_allocation` for student1 (`FlowTools.apply_approved`) | 2 min |
| 7 | Each student | `write_approach_note` with `template: poisson_pinn`, **`trial_steps: 2000`**, `budget_request` and the other required fields | `A-001`, `A-002` with branches `idea/1`, `idea/2`; `approach.proposed` | 1 min |
| 8 | Postdoc | `agree_approach` (`decision: agreed`) for each | Both approaches `agreed` | 1 min |
| 9 | Each student | `git switch -c idea/<n>`, commit one new file outside the protected ones (`lab.yaml:24`), then `submit_trial` with `seeds: [0, 1, 2, 3]` | 4 trials each; gate 3's bundle container ran (`rehearsal--fetch-<id>`, `lab_manager.py:718`); 2 jobs, QOS debug, `Requeue=0` | 3 min |
| 10 | Lead | Recovery case 1 while both jobs run (Section 5.1) | Section 5.1 | 5 min |
| 11 | Lab | Jobs end, trials are scored (one scorer at a time, `submission.py:2247-2274`) | Each of the 8 trials passes `trial.state` `scored` then `counted` exactly once; `sacct` shows each job `COMPLETED` | 8 to 12 min |
| 12 | Each student | `submit_report` (`stage: screen`, `proposed_verdict: good`, `trial_ids`, no tables or placeholders) | `RP-001`, `RP-002` and their requests | 1 min |
| 13 | Postdoc, stand-in | `record_verdict` (`accept: true`); the stand-in, seeing `report.accepted_by_postdoc` in its inbox, `POST /mark` | Decisions `mark` by the postdoc and by `stand_in` | 2 min |
| 14 | Student1 | `nominate_candidate` with its approach and the commit read from `get_trial` | `C-P-001-01` `under_evaluation`; a reservation of 2 slots; 2 debug jobs of 8 hidden runs each (4 cases x 2 seeds, 2 turns), walltime `ceil(2 x 2000 x 0.0035 x 1.5) + 300` = 321 s, so 6 minutes (`submission.py:463-477`) | 2 min |
| 15 | Lab | Hidden runs end; 16 scorer runs with the private evaluator; `TrialTools.step` judges | One `acceptance` decision by `lab_manager` for `C-P-001-01` with `accepted`, `rejected` or `not_judged`; slots released; every candidate event carries `data.hidden`; student1's `leaderboard` shows a rounded score only | 10 to 15 min |
| 16 | Lead | Recovery cases 2 and 3 (Sections 5.2, 5.3) | Sections 5.2, 5.3 | 10 to 25 min |
| 17 | Student2 | S3 and S7 (Section 5.5) | Section 5.5 | 15 min |
| 18 | Lab, stand-in | At `digest.time`, `digest.ready` reaches the inbox; the stand-in `GET /digest`, `POST /digest_read` | Record `D-<date>`; decision `digest_read` (`console.py:653-656`; `digest.py:420-427`) | at its time |
| 19 | Lead | S6 (Section 5.4) | Section 5.4 | 5 min |
| 20 | Lab, lead | At `backup.time` the nightly backup runs; then recovery case 4 | Section 5.6 | 15 min |
| 21 | Stand-in | Writes a short scripted note into `/home/agent/experience_reports/` | The file exists in its home | 1 min |
| 22 | Lead | Cleanup (Section 6.2) | No `rehearsal--` container, no job, no socket folder | 10 min |

Notes on the choices:

- **Shortened training: `trial_steps`**, a field of the approach note (`flow_tools.py:101-104`). A trial runs exactly
  that many steps; `train.steps` cannot be overridden (`submission.py:941`, `trial.py:278-279`). The hidden runs
  use the same number (`trial_tools.py:385-417`). At 2000 steps the training itself is about 7 s
  (0.0035 s per step, `lab.yaml:39`); the rest is container starts and imports.
- **`acceptance.seeds: 2`** keeps each hidden arm at 2 turns. With 4 seeds an arm is 4 turns of about a minute
  against a walltime of 342 s, a margin I do not trust (my estimate).
- **`delta` is set before the first nomination** (step 2), because the form is refused while a candidate has no
  verdict (`console.py:696-707`; `lab_manager.py:994-1001`).
- **The professor's approval** comes from `allocate_budget` above `per_student`, the only request in this flow
  large enough: a 4-trial debug job reserves about 0.09 node-hours, far below `per_trial` and `per_batch`
  (`submission.py:1005-1013`).
- **The digest** is written only at `digest.time` (`digest.py:420-433`); there is no command for it, and the time
  cannot change while `serve` runs. The driver sets it about 90 minutes after the planned start.

## 5. The recovery cases and the site checks

All commands run as the owner, in the `09c` environment, with `P=<sa>/rehearsal/private/rehearsal`. Podman calls use
the lab's cleaned environment (`SCRATCH=<sa>/podman`, `agent.podman_env`).

### 5.1 Case 1: kill `serve` and start again (during step 10)

1. Read `pid` from `$P/state/serve.lock`; check that `/proc/<pid>/cmdline` contains `autoresearch.lab_manager serve`
   and `$P`. Then `kill -KILL <pid>` (no clean-up runs, as when a node loses the process).
2. Wait until both the_lab.api servers are gone (they die with their parent, `lab_manager.py:551-554`).
3. `autoresearch start $P`.

Assert: the lock record is `alive` with the same sockets folder (a stale record's folder is reused,
`lab_manager.py:1253-1255`); `lab_manager.restarted` says 0 agents were not resumed; each record is `running` with
the same `session_id` and `stop_reason: lab_restart`, `stopped_mid_turn: true` (`sessions.py:774-778`); each
container has a new id; the two jobs keep their Slurm ids and are followed to the end; every trial reaches
`counted` exactly once; no student wrote a second approach note. Not shown: a conversation resumed by Claude.

### 5.2 Case 2: kill an agent's container (step 16)

1. `podman-hpc rm -f rehearsal--student2-g1`.
2. Wait for the watchdog: at most `watchdog_minutes` (2) plus one 30-second cycle (`control.py:74`, `:1328-1335`).

Assert: `agent.died` with "started again" for `student2-g1` (`control.py:1189`); the record stays `running`; a new
container of that name runs; the program found its progress file and ran the `resume` hook. Optional, 6 more
minutes: kill it twice more; the third death stops it as `crash_loop` (`control.py:1188`), then
`autoresearch resume $P student2-g1` brings it back.

### 5.3 Case 3: usage at 95 percent (step 16)

1. The driver writes `~/.rehearsal/usage_request.json` into `student1-g1`'s home (`<sa>/rehearsal/lab/agents/student1-g1/home/`,
   which is the container's `/home/agent`). The program sees it and runs `/opt/lab/hooks/status_line` with
   `{"transcript_path": <a file it touches>, "rate_limits": {five_hour 95 percent, seven_day 40 percent}}`, as
   Claude Code would.
2. Within one cycle (30 s) the usage rule reads the fresh 95 percent and pauses every agent (`control.py:968-1006`).

Assert: `state/pause.json` with cause `usage` and the trigger; `lab.paused` with cause `usage` (`control.py:636`);
the postdoc and students `paused` with `stop_reason: usage`; the stand-in is not paused by it (it has no usage file,
`control.py:963-967`). The owner is "told" only as a journal event, because the owner audience has no channel in
the rehearsal (Section 2.2).

Then the unpause, which depends on Q-REH-2:

- **(a) No new code, `lab_reading: none`.** `autoresearch resume $P`. Assert: the pause file is gone and every agent
  runs again. This starts them all at once (`control.py:739-745`), so it does not show the lab's own reading or
  the staggered restart.
- **(b) The fake probe** (task T3, `usage.probe_command` pointing at `tests/fakes/claude.py`). The driver writes
  `probe_limits.json` (five-hour 90 percent) into `<sa>/rehearsal/lab/usage-reader/`. At the next cycle the lab
  takes its own reading through the fake probe session (`control.py:326-403`, `:1011-1016`), finds both windows
  below 95, removes the pause and queues the agents one minute apart (`resume_stagger_minutes: 1`). Assert:
  `state/lab_reading.json` holds 90; the agents start in admission order, about 60 s apart; no
  `usage.reading_disputed`, because 95 minus 90 is within 10 points (`control.py:76`, `:1064`).
  Optional: a reading of 50 instead shows the dispute (student1 stays paused as `usage_dispute`).

### 5.4 S6: the scorer's limits from the session that runs `serve` (step 19)

In a new tmux session `rehearsal--s6` on the lab's own tmux server (`tmux -S <sockets>/tmux.sock new-session -d -s rehearsal--s6 ...`),
so that it runs in the same login scope as `serve`, run
`AUTORESEARCH_TRIAL_IMAGE=<trial image digest> python -m pytest -m site tests/site/test_scorer_site.py -k test_the_scorer_container_walls`.
Assert: `memory.max` is 4 GiB and `pids.max` is 512 inside the scorer container (`test_scorer_site.py:226`). This
test needs no Slurm job (only `test_s15_baseline_trial_scored` does, `test_scorer_site.py:569-574`). The second half
of S6, the same test from a non-interactive shell, is a separate command the lead runs from a fresh `ssh` session
to the same node; it is listed but optional.

### 5.5 S3 and S7 (step 17)

**S3, a trial past its time limit.**

1. Student2 commits on its branch a change to `poisson1d/train.py` (not protected, `lab.yaml:24`) that sleeps
   900 s before training, and calls `submit_trial` with 4 seeds.
2. The walltime is `ceil(2000 x 0.00525) + 300` = 311 s, which Slurm rounds up to 6 minutes
   (`perlmutter.qmd:419-421`); the trials sleep past it.

Assert, as the check defines it (`research/2026-12-15_adversarial_check.md:378-384`): `sacct` State `TIMEOUT`;
whether each trial's `exit` file exists and what it holds; each trial failed with reason `walltime`, not
`nonzero_exit` (`submission.py:2082-2097`), and charged to student2; the job's charge equals `sacct`'s
`ElapsedRaw` times 1 node. Whether a container survived on the compute node cannot be seen from the login node
(`perlmutter.qmd:143-144`); that item stays open.

**S7, a job cancelled while pending.** The lab has no route that keeps a job pending, and `cancel_trial` does not
call `scancel` (`submission.py:1713-1765`, sub-agent report), so the owner's own action is used, as an owner would:

1. Student2 calls `submit_trial` with 4 seeds of its normal commit.
2. The driver polls `squeue --me` every second for the new job id (named `thelab-<server id>-<label>`, patch 0014),
   and as soon as it is `PENDING` runs `scontrol hold <id>`, then `scancel <id>`.

Assert: `sacct -j <id> --format=ElapsedRaw,NNodes -P -n` gives digits for both (`research/...:390-391`); the lab's
charge for the job is 0; and how the lab settles the 4 trials (my reading of `submission.py:2082` is `no_exit`,
charged to the student, which is Q-CHARGE-1's case). If the job starts before the hold (the queue wait was 42 to
53 s), the step is repeated once; the second try is the last.

### 5.6 Case 4: damage a message file and restore it (step 20)

The nightly backup runs once `backup.time` has passed and today has no backup (`backup.py:600-616`); there is no
command to force one. The driver sets `backup.time` about 2 hours after the planned start, after steps 3 to 13
have written messages.

1. Check that `<sa>/rehearsal/backups/<today>/MANIFEST.json` exists.
2. `autoresearch stop $P`: each scripted agent sees the wind-down message and calls `wound_down`
   (`control.py:701-737`). Assert: each record `stopped`, `stop_reason: owner_stop`, `stopped_mid_turn: false`.
3. `kill -TERM <serve pid>`; wait for the lock record to go.
4. Copy `<sa>/rehearsal/lab/project/.the_lab/messages.json` aside (the `visible` root, `backup.py:123-129`), then
   cut the file to half its length.
5. `autoresearch restore $P <today> --only visible/messages.json`.
6. `autoresearch start $P`, then `autoresearch resume $P` (the stopped agents are not started by a cold start,
   `sessions.py:1072-1076`).

Assert: `backups/lost/<time>/record.json` with `completed: true` and the damaged file moved aside
(`backup.py:411-597`); `messages.json` equals the backup's copy; the_lab.api answers `GET /api/v1/messages` for
the postdoc; the lab starts and the agents run. Messages written after the backup are lost, as designed
(`backup.qmd:33-39`); the driver records how many.

### 5.7 Optional, only with the owner's word: S5 (job J4)

Not part of the rehearsal's stages. If the owner says yes (Q-REH-4), after the cleanup: the lead puts `qos.shared`
back into the rehearsal's derived site file, restarts, and one student submits 2 seeds, which `qos_of` sends to the
shared QOS (`submission.py:1099`). Assert: `scontrol show job` memory at least the sum of the steps' `--mem`, and a
charge of half a node (`research/...:385-387`). Cost: one job of about 10 minutes at half a node, about
0.08 node-hours.

## 6. Safety

### 6.1 Confinement

- **Names.** Instance `rehearsal`: every container and tmux session is `rehearsal--<suffix>` (`agent.py:98-118`),
  including `rehearsal--serve`, `rehearsal--fetch-<id>`, `rehearsal--scorer-<trial>` (`scoring.py:165`) and, with
  Q-REH-2 (b), `rehearsal--usage-probe`.
- **Folders.** Everything the rehearsal writes is under `<sa>/rehearsal/` (private tree, lab scratch, notebook,
  library, backups, role files, logs), plus the sockets folder `/tmp/ar-<16 hex>` that `start` chooses and records
  in the lock record and in `login_node.txt` (`lab_manager.py:1253-1255`, `:1284`). The podman store `<sa>/podman` is
  read, not written, apart from podman's own container state.
- **Never touched:** `<pa>/private/test-lab` (read once, by `git clone`), `<pa>/private/sites` (read once),
  `<pa>/private/secrets`, `<pa>/notebooks/`, `<pa>/library`, `<sa>/labs/test-lab`, the CFS project folder, any
  container or tmux server whose name does not start with `rehearsal--`, and any Slurm job the lab's records do not
  name.

### 6.2 Stopping cleanly and finding leftovers

1. `autoresearch stop $P` (wind-down, 2 minutes at most), then `kill -TERM` of the pid in `$P/state/serve.lock`.
2. Jobs: every `slurm_job_id` in the lab's run records (`$P/state/runs/*/run.json`) that `squeue --me` still lists
   is cancelled by id.
3. Containers: `podman-hpc ps -a --format '{{.Names}}'` filtered on the exact prefix `rehearsal--`; each removed
   with `podman-hpc rm --force --time 10 <name>`.
4. tmux: `tmux -S <sockets>/tmux.sock kill-server`, with `<sockets>` read from the lock record or `login_node.txt`;
   then that one folder is removed.
5. Files: after the lead has written the findings, `<sa>/rehearsal/` is removed. It holds a copy of the hidden case
   set (through the clone), so it is not left behind.

### 6.3 The largest charge

A debug job that asks for 2 or more GPUs gets the whole node (`perlmutter.qmd:422-425`), so each job is charged
1 node for its elapsed time, and never more than its requested walltime plus Slurm's kill wait (about 30 s,
`submission.py:455`).

| Jobs | Requested walltime | Upper bound |
| --- | --- | --- |
| 2 student batches (step 9) | 6 min each | 0.20 node-hours |
| 2 hidden arms (step 14) | 6 min each | 0.20 |
| At most 2 reruns of a hidden run (`RERUNS_PER_ARM`, D-066) | 6 min each | 0.20 |
| S3 (times out) | 6 min plus about 0.5 min | 0.11 |
| S7 (cancelled pending; charged 0 if it never starts) | 6 min | 0.10 |
| **Total** | | **0.81 node-hours** |

Expected, from the 2 to 3 minutes the candidate site test's jobs ran (`tests/site/test_candidates_site.py:18-20`):
about 0.3 to 0.4 node-hours. Optional S5 adds about 0.08. I did not find the allocation's charge factor per
GPU node-hour in the repository, so the figures are node-hours, not allocation units.

### 6.4 Long runs on a login node

- `serve` already runs in its own detached tmux server (`lab_manager.py:1257-1266`), so it does not depend on the
  lead's shell. Whether Perlmutter's login nodes end a user's processes at logout, or kill long-running ones, is
  **not documented in the repository** (the only fact is that the process sat in a `session-<n>.scope`,
  `perlmutter.qmd:344-346`). The preflight reads `loginctl show-user $USER -p KillUserProcesses` (read-only) and
  the lead keeps one login session open for the whole run.
- **Stages.** The driver `tests/rehearsal/run.py <stage>` has 9 stages: `preflight`, `prepare`, `start` (step 1),
  `flow` (steps 2 to 15, with case 1 inside), `recover` (cases 2 and 3), `site` (S3, S7, S6), `digest` (step 18),
  `restore` (case 4 and step 21), `cleanup`. Each stage first checks the state it expects (lock record, records,
  events) and either goes on or says what is missing; a stage that was cut off is run again. None waits more than
  20 minutes, so the lead runs each in the background and is told when it ends.
- **If the login node is lost**, the next stage begins with `autoresearch start $P` on any login node; this is
  recovery case 1 again, unplanned, and is written down as such. A lock record of another host needs
  `--force-takeover` (`lab_manager.py:1245-1249`).
- **Memory.** Each user's processes share one cgroup of 30 GiB on a login node (`perlmutter.qmd:339-348`). The
  rehearsal's containers are capped at 4 GiB each (`agent.py:62-68`) but scripted programs use far less; the
  pressure is `serve`, two servers and at most one scorer or fetch container (my estimate: well under 10 GiB).

## 7. What is built for it

Three coding agents at most, in parallel, each on its own branch from `build/phase1-round2` after the other
branch's sessions and control changes are merged into it. Each is research-grade code and ends with an adversarial
review (`CLAUDE.md`, Workflow).

| Task | Files | Reuses | New lines (estimate) | Test |
| --- | --- | --- | --- | --- |
| **T1. Scripted agent and scenarios** | `tests/rehearsal/agent.py`, `tests/rehearsal/scenarios/{postdoc,student,standin}.json`, `hooks/lab_hook` (the `__main__` guard only) | `lab_hook.call`; the hook scripts as they are; `curl` and `git` of the image | about 250 + 150 (JSON) + 3 | `tests/test_rehearsal.py`: every scenario step's tool name exists and its arguments validate against the tool's own model (`make_phase1`'s `parse` and `list`, `tests/helpers.py:600-700`); a refusal the scenario does not allow writes `FAILED` and does not exit; a step already done is not repeated after a restart; the hook script still behaves as before (`tests/test_hooks.py` unchanged) |
| **T2. Driver** | `tests/rehearsal/run.py`, `docs/design/test_lab.qmd` (a "Dress rehearsal" section) | `helpers.wait_for`, `durable.read_jsonl`, `records.read_decisions`, `lab_manager.lock_status`, `load_config`, the CLI for `start`, `stop`, `resume`, `restore`; `agent.podman_env` | about 350 | `tests/test_rehearsal.py`: `prepare` on a temporary copy builds a lab that `load_config`, `Settings`, `SiteSettings` and `PingConfig` accept, with `agent_command` set, no Slack, no `email`, no `mail`, no `qos.shared`, a token file holding the placeholder and both repositories committed; `cleanup` touches only `rehearsal--` names (fake podman and tmux, `tests/fakes/`) |
| **T3. Fake probe for the rehearsal** (only if Q-REH-2 (b)) | `autoresearch/control.py` (`UsageConfig`, `probe_session_reading`), `docs/design/control.qmd` | `probe_session_reading` as it is; `tests/fakes/claude.py` as the command | about 15 | `tests/test_control.py`: `usage.probe_command` is accepted only when the token file holds the placeholder; with it, a fake probe reading below `pause_at` ends a usage pause and staggers the restarts; without it the behaviour is unchanged |
| **T4. Backup folder parents** | `autoresearch/lab_manager.py` (`start`), `docs/design/backup.qmd` | | 2 | `tests/test_lab_manager.py`: `start` refuses, with a clear message and no traceback, a `backup_dir` whose parent does not exist |
| **T5. Runbook fixes** | `docs/design/test_lab.qmd` | | text | none (stop plus SIGTERM before `restore`; the crash loop at the third death) |

Order:

1. Lead: merge the sessions and control branch; decide R7 with the owner; preflight R2, R8, R11.
2. In parallel: T1, T2, and T3 with T4 and T5 (one agent). T1 and T2 share one interface, fixed here: a role file
   is `SCENARIO = <JSON>` followed by the text of `agent.py`; a failure is `~/.rehearsal/FAILED`; a usage request is
   `~/.rehearsal/usage_request.json`; progress is `~/.rehearsal/progress.json`.
3. Reviews of T1 with T2 together, and of T3.
4. The rehearsal, run by the lead with at most one helper and no other Slurm job. Findings go to
   `docs/notes/research/<date>_dress_rehearsal.md` (no hidden values) and to the owning tracks.

## 8. What the rehearsal cannot show

- **Left for the supervised session with the owner's token** (`phase1_completion.md` Section 3 and Section 4):
  S12 (one real reply and one tool call); S13 (whether `rate_limits` reach a `setup-token` session, and which lab
  reading works, `sdk_usage` or `probe_session`); whether a positional prompt, and `--resume` with a prompt, start a
  turn (G24); `/loop` (Q-WAKE-1); that Claude Code runs the hooks, obeys the managed settings and ignores the
  agent's own settings (the Claude half of proof S6); a model-driven search for hidden material and ranking keys in
  agents' messages (proof S18); cross-session messaging refused (proof S19); a session cannot print or send its own
  token; the compaction test; S10 (attaching to the postdoc's terminal); the owner's console in a real browser
  (`phase1_round1_leftovers.md` item 10); Slack and mail delivery.
- **Left for the long runs:** S2 (one hour of waiting) and S9 (one day in auto mode), and with them the nudge's
  idle detection from a real transcript, the stop gate with a real model, and the login node's memory under real
  sessions.
- **S5** (a part-node job in the shared QOS): the build stops and asks the owner first (Q-REH-4; build order row 11).
- **Not measurable here at all:** whether a timed-out trial's container survives on the compute node (S3's last
  item); the quality of the role pack; the stand-in's experience as a stand-in for the owner.

## 9. Open questions for the owner

The lead copies these into `docs/notes/questions/open.md`; this plan does not edit it.

### Q-REH-1. Where does the rehearsal's private repository live?

`serve` reads the token from the folder beside the private repository (`lab_manager.py:619`), so the place decides
which token slot the placeholder occupies.

- **(a) `<sa>/rehearsal/private/rehearsal/`**, with its own `secrets/` and site file. The owner's
  `<pa>/private/secrets/claude_token` is never touched, and the cleanup removes the whole tree. Cost: a lab
  instance's private repository on scratch, against the rule in `CLAUDE.md` ("Lab instances' private repositories
  ... live in `projects/autoresearch/private/<lab instance>/`"), and a copy of the hidden cases on scratch for the
  day of the run.
- **(b) `<pa>/private/rehearsal/`**, as the rule says. The placeholder then occupies the owner's token slot during
  the rehearsal, and the site file must be shared (so R5 and R7 must be fixed in the owner's own site file first).
- **(c) On `test-lab` itself.** Not recommended: it leaves the cast, the notebook and the server history for the real
  run (Section 2.2).

**Recommendation: (a).** The rehearsal is disposable, and keeping it apart from the owner's token and site file is
the safer default.

### Q-REH-2. How does the rehearsal end a usage pause?

The build plan's case is "usage at 95%". With the placeholder token, the lab's own reading refuses to run
(`sessions.qmd` Section 2.7), so only the owner's `resume` can end the pause.

- **(a) `usage.lab_reading: none` and the owner's `resume`.** No new code. Shows the pause, not the lab's own
  reading, the staggered restart or the dispute rule.
- **(b) A new private-only setting `usage.probe_command`**, accepted only with the placeholder token (like
  `agent_command`), which runs `tests/fakes/claude.py` as the probe session. About 15 lines and a test (T3). Shows
  the whole rule as written in `control.py:968-1084`, through the real tmux and the real status-line script.

**Recommendation: (b).** The unpause path is the half of the rule that has never run outside unit tests.

### Q-REH-3. May the shared QOS be turned off in the site file until S5 is measured?

The site file sends every job of 1 or 2 trials to the shared QOS (R7), which the issue
`shared_qos_step_memory.md` says to keep off until measured.

- **(a) Remove `qos.shared` from `<pa>/private/sites/perlmutter.yaml` now** (the lead edits and commits it). The
  test lab then runs such batches in the debug QOS, charged a whole node.
- **(b) Keep it**, and rely on every batch having 3 or more trials. Agents choose their seeds, so (b) cannot be
  guaranteed in the real run.

**Recommendation: (a)**, to be undone by the owner after S5.

### Q-REH-4. May the build run S5 (one shared-QOS job, about 0.08 node-hours) after the rehearsal?

- **(a) Yes**, as the optional step of Section 5.7, right after the rehearsal's cleanup.
- **(b) Later**, before the test lab is started with the token.

**Recommendation: (a)**: it is small, and the rehearsal's set-up makes it one restart away.

## Confidence

- **Sure** (read in the code or on disk on 15 Dec 2026, with the place given): findings R1 to R6 and R10 to R15;
  the two runbook errors; that `agent_command` replaces the whole `claude` argument list and that the role file is
  mounted for every agent and the stand-in; that the placeholder token is refused by both lab readings; the walltime
  formula and the debug limits the lab enforces; that the backup cannot be forced and the digest cannot be
  triggered on demand.
- **Fairly sure, from sub-agents' reports that I checked in part:** the exact console fields and routes
  (`console.py`), the argument lists of the flow tools, and S3's and S7's definitions. T1 and T2 must re-read those
  files; the scenario test of T1 catches argument drift.
- **My reasoning, not from a source:** the role-file mechanism; the separate instance and its place (Q-REH-1); the
  timings and the expected charge; that 2 seeds keep the hidden arm inside its walltime; the S7 procedure with
  `scontrol hold`; that the trials of a job cancelled while pending are settled `no_exit`.
- **Unsure:** whether both images are in the store seen from the login node of the run (R8); whether the relay's
  Enter arrives as a line end in the container; whether `scontrol hold` is allowed for a user's own job on
  Perlmutter (Slurm allows it in general, but I did not check the site); whether login nodes end processes at
  logout; what the coding agent's other branch changes in the interfaces used here.

## Connections

- `plans/phase1_completion.md` Section 4 (the rehearsal's definition), Section 5 step 5, Section 6 (jobs J3 and J4)
  and Section 8 (the site checks).
- `design/test_lab.qmd` Section 6: the recovery cases, which this plan runs with scripted agents first, as that page
  asks; then once more with the live lab.
- `issues/control_races_at_cold_start_and_shutdown.md` item 1: case 1 is run while the lab is *not* paused, so
  that the known window of a crash during a lab-wide pause is not mistaken for a rehearsal failure.
- Q-CHARGE-1: S7 and S3 produce the first real cases of a job ending without `exit` records.
