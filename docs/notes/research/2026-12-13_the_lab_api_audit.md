---
kind: research
area: the_lab_api
status: record
opened: 2026-12-13
---
# the_lab.api audit at 3641d23

> Redacted for the public repository: allocation names, login-node names and job ids are
> replaced by `<gpu-allocation>`, `<cpu-allocation>`, `<login-node>` and `<job-id>`.


All code paths below are relative to the clone at `/pscratch/sd/k/khegazy/projects/autoresearch/vendor/the_lab.api` (commit 3641d23). A citation such as `agent_cli.py:921` means `the_lab/agent_cli.py`, line 921. Nothing was modified, and no server, agent or Slurm job was started. I ran two harmless checks: a copy of the launcher's argument parser (built from `the_lab/cli_output.py`) in the existing venv, and `bash -lc` probes of which `python3` a login shell finds.

## Summary

- Most of the plan's code claims hold. Four need correcting: unknown flags are forwarded only when written as `--flag=value` or after `--`; `/loop` is typed only in loop mode, not by default; the MCP bridge (the tool server that gives an agent its lab tools) exposes 58 routes, not about 67; and the wait-wakes-on-messages logic lives in `runner.py:2003-2146`, called from `routes/overview.py:731`.
- **New blocker for Slurm at NERSC beyond P1.** The job wrapper runs a checkout-verification helper with whatever `python3` is on the job's PATH (`executors/slurm.py:893`). That helper needs Python 3.7 or later (`worktree_attestation.py:7`, `:108`). Slurm commands run through `bash -lc` with a reduced environment, which resets PATH to `/usr/bin/python3` 3.6.15 (I reproduced this). Every job would exit with code 125 before the trial starts.
- The P1, P3 and P4 fixes and the Python fix are narrow, about 100 lines in `executors/slurm.py` and `runner.py`. P12, several job steps in one experiment, needs no change to the_lab.api, but the lab's job script must respect three behaviours listed in Section 2.
- **There is no safe non-admin login.** The only other tier is the per-run job token. It is blocked from a short denylist of routes but can still create, start and cancel experiments (`private_app.py:383-403`, `:469-482`). The agent identity header `X-Agent-Id` is not checked against any credential (`routes/agents.py:432-435`). The proxy must hold the admin login, enforce its own allowlist, and set `X-Agent-Id` itself.
- The launcher cannot start Claude Code inside a podman-hpc container without workarounds. Session discovery, resume and cost reporting all read the host's `~/.claude/projects` (`agent_cli.py:235`, `routes/agents.py:557`). Role rules arrive as a tool result, not a system prompt. My judgment is that the lab should launch Claude Code itself and use the_lab.api only to register agents.
- **My recommendation (judgment): patch a pinned copy of the Slurm executor, but let only the lab create experiments, and do not use the_lab.api's agent worktrees.** P14 (separate clones) cannot be met just by changing `agents.py`, because the server runs git, including commits and checkouts, inside each agent's checkout on the agent's behalf (`routes/ideas.py:103,194,1112`).
- Unix socket (a local socket that is a file, so ordinary file permissions control who can connect): `the-lab serve` has no socket option. Running uvicorn directly with `--uds` should work (inference, not tested). The agent-side clients (the MCP bridge, `the-lab wait` and `the-lab messages`) speak only TCP through `urllib` and raw sockets. They would need a small forwarder inside each container, such as socat, or a patch.

## 1. The plan's claims about the_lab.api

"Verified" means I read the cited code and it does what the plan says. "Partly" means the substance is right but a detail or the citation is off.

| Claim | Plan's citation | Result | Actual location | Note |
| --- | --- | --- | --- | --- |
| The launcher copies the admin login into each agent | `agent_cli.py:921` | Verified | `agent_cli.py:921-924`, `:1036`, `:1040`; `local_credentials.py:47-82` | Lines 921-924 copy `THE_LAB_USER` and `THE_LAB_PASSWORD` into the bridge settings. Separately, line 1036 passes the launcher's whole environment to the agent, so removing 921 alone would not help. If those variables are unset and the URL is on the local machine (`localhost`), `load_local_credentials` reads them from `.the_lab/env` (`agent_cli.py:811`). With a URL that is not on the local machine, nothing is read (`local_credentials.py:56-57`), so the launcher passes on only what it is given. |
| The server treats that login as admin | (none) | Verified | `private_app.py:38-44`, `:452-458` | A Basic login sets `auth_tier="admin"`. |
| Hold flag at `runner.py:525`, settable by agents | `runner.py:525` | Verified | `runner.py:524-526`; `routes/experiments.py:241-259` (create merges `req.meta`); `deps.py:173-204` | `queue_hold` is an ordinary `meta` key. It is not among the reserved keys that callers may not set (`LAB_WRITTEN_META_KEYS`, `deps.py:128-147`), and no route manages it. |
| Shared links in each worktree | `agents.py:255`, `:262` | Verified | `agents.py:255-256`, `:262` | These lines link `.claude`, `.mcp.json` and `.the_lab.link`, all relative (`../../../`). The larger sharing is that a worktree shares the main repository's `.git` folder (hooks, config, refs). |
| Permission prompts off by default | `agent_cli.py:113` | Verified | `agent_cli.py:112-113`; `launch_config.py:29-31` | The default is `no_skip_permissions: False`, so the launcher adds `--dangerously-skip-permissions`. |
| `--permissions ask` drops that flag | (none) | Verified | `cli_output.py:121-124`, `agent_cli.py:726` | |
| The launcher forwards unknown flags (`--permission-mode`, `--effort`) | (none) | **Partly** | `agent_cli.py:733-739`, `:116-117`; `cli_output.py:87` | It uses `parse_known_args`, but a space-separated value is taken by the two optional positional arguments. I ran the same parser: `new --permission-mode auto --effort low` gave `prompt_file='auto'` and passed `['--permission-mode', '--effort', 'low']` to Claude. **Use `--permission-mode=auto --effort=low`, or put them after `--`.** Both forms tested correct. |
| `--model` is forwarded unchanged | (none) | Verified | `agent_cli.py:716`, `:114-115` | |
| `/loop` is typed once at start-up | (none) | **Partly** | `agent_cli.py:947-961`; `launch_config.py:29-31` | Only in loop mode (`the-lab-agent loop`, or `--mode loop`). The default mode is `single`. The interval defaults to `15m`. |
| Role rules are delivered as a tool result | `agent_cli.py:944-960` | Verified | `agent_cli.py:947-961` (loop), `:962-973` (single) | In loop mode the first message tells the agent to call `get_instructions`, which returns the role file (`routes/operational.py:59-121`). In single mode Claude gets a temporary file's path and reads it. No `--append-system-prompt` exists anywhere in the code. |
| `THE_LAB_LOCAL_MCP=1` selects a project copy of the bridge | (none) | Verified | `agent_cli.py:906-910` | The copy is `<project>/.claude/skills/lab_api_mcp.py`. A simpler option for trimming tools: the bridge builds its tools from its own route list matched against `/openapi.json` (`lab_api_mcp.py:113-177`, `:339-341`), so a proxy that serves a filtered `/openapi.json` trims the tools with no copy. |
| Tool bridge covers about 67 routes | (none) | **Partly** | `lab_api_mcp.py:113-177`, `:1167`, `:1208` | 58 routes plus 2 local tools (`watch_events`, `watch_keyword`). |
| `git push` from the shared repository | `slurm.py:363-367` | Verified | `executors/slurm.py:363-369`; `runner.py:1300` | `local_repo_dir` is the main repository (`self._store.repo_dir`), so that repository's pre-push hook runs. Also, `runner.py:1232-1238` runs `git add -A; git commit` in the main repository when the experiment has no pinned commit, which runs its commit hooks. |
| The job token is in plain text in the wrapper script | `slurm.py:511-516` | Verified | `executors/slurm.py:511-516`, `:926`; `runner.py:1267-1276` | `THE_LAB_TOKEN` is written as `export K='v'` into `<job_dir>/wrapper.sh`. The wrapper also has `#SBATCH --export=ALL` (`:645`). |
| One experiment is one job at one commit | `slurm.py:813-938` | Verified | `executors/slurm.py:812-939` | One worktree at `git_commit` (`:868`) and one `sbatch` (`:935`). |
| One scheduler poller per job | `runner.py:1382-1506` | Verified | `runner.py:1382-1534`; `executors/slurm.py:952-962`, `:973-981`, `:983-1039` | `squeue -j` every 30 s while PENDING or RUNNING (`:1382`, `:1410`), and every 5 s while COMPLETING or PREEMPTED (`:1490`, `:1506`). After an error it waits 15 to 60 s (`:1406`), and it retries `sacct` every 15 s while accounting lags (`:1519-1534`). One extra `squeue` reads the start time (`:1427-1429`). `restart_count` is a `cat` of a file, not a Slurm query (`slurm.py:1041-1046`). |
| Re-attach to running Slurm jobs after a restart | `runner.py:214-228` | Verified | `runner.py:223-229`, `:409-448` | Run tokens live only in memory and are registered again from `meta` (`:439-441`). Side effect: a re-attached job's checkout is never cleaned up, because the new executor has no `_resolved_bare_path` (`runner.py:1604`, `slurm.py:1199-1201`). I found this by reading. |
| `wait` wakes on messages | `overview.py:678-723` | **Partly** | `routes/overview.py:677-733`; `runner.py:2003-2146` | The route reads the caller's id and role and calls `runner.wait_any`, which wakes on messages (`runner.py:2026`, `:2076-2121`). It wakes only if `X-Agent-Id` is sent. |
| Background wait command (`the-lab wait`) | (none) | Verified | `cli.py:970-1060` | Exit codes: 0 completed, 1 failed or cancelled, 2 timeout or messages arrived. |
| Login-node refusal setting | (none) | Verified | `queue.py:511-518`, `:540-541`; `runner.py:497-500` | Environment variable `THE_LAB_SLURM_ONLY=1`. |
| Resume keeps the id and worktree | (none) | Verified | `agents.py:284-349`; `agent_cli.py:1089-1180` | |
| When the launcher exits, the agent is unregistered and its worktree kept | (none) | Verified | `agent_cli.py:1776-1797` | It sends `DELETE /agents/{id}?keep_worktree=true`. |
| All messages are in one file behind one lock | (none) | Verified | `messages.py:27`, `:64`, `:71`, `:212-227` | `.the_lab/messages.json`, one `threading.Lock`. Writes are delayed and batched for up to 1 s (`THE_LAB_MESSAGES_WRITE_DELAY`), so a crash loses at most about 1 s. |
| One server per repository | (none) | Verified | `private_app.py:64-74` | One repository per process, from `THE_LAB_REPO`. All locks are in-process `threading.Lock`s; there are no file locks. |
| Blocked-files list and git hook | (none) | Verified | `cli.py:460-486` | A pre-commit hook in the main repository's `.git/hooks`. `git commit --no-verify` skips it, and a separate clone does not have it. |
| The authors describe the hook and config risk | `git_ops.py:152-164` | Verified | `git_ops.py:152-163` | |
| The Slurm executor submits on the same machine and reads the shared filesystem | (none) | Verified | `executors/slurm.py:137-141`, `:238`, `:1056-1116` | With `ssh_host: local`, results are **symlinked, not copied**, from the job folder into the experiment folder. |
| Failed submit stays queued and is retried quickly (site test) | (none) | Verified | `runner.py:1306-1309`, `:632-634`; `queue.py:70`; `slurm.py:841` | The status is never set to failed, and the scheduler runs every 2 s. A retry fails on `mkdir` of the leftover job folder (no `-p`). |

## 2. Slurm executor: what must change for NERSC

### P1: no `--partition`, and add `--constraint`

- **Where.** `SlurmExecutor.__init__` (`executors/slurm.py:143`, `:152`) and `_build_wrapper` (`:635`). The partition line is always written. `qos` defaults to the partition name (`:152`), so leaving out the partition also changes the default QOS.
- **Patch.** Write `#SBATCH --partition=` only when `partition` is set; stop defaulting `qos` to the partition; add a `constraint` key that writes `#SBATCH --constraint=...`. Check the new key against a strict pattern in `queue._validate_executor_config` (`queue.py:443-509`). Today that function does not check `partition`, `account` or `qos` for line breaks. A line break in any of them would add a line to the wrapper script. Only admins can edit resources (`private_app.py:392`), so this is hygiene. About 10 to 15 lines in two files.
- **Also set.** Use `account: <gpu-allocation>` and an explicit `qos`. The site test showed that `--gres=gpu:N` with no partition line is accepted (Perlmutter report, T8). Set `remote_base` and `git_repo_path` to `$SCRATCH` or CFS; the defaults are under `$HOME` (`slurm.py:169-171`), where the quota is small.
- **Risk.** Low. If `partition` is missing from the configuration it still defaults to `lowprio` (`:143`), so the configuration must say `partition: null` explicitly.

### Python in jobs (blocker not in the plan's P list)

- **Facts.** Slurm commands run as `bash -lc` with an environment reduced to PATH, HOME and a few others (`slurm.py:98-104`, `:238-244`). I ran `env -i HOME=… PATH=/usr/bin:/bin bash -lc 'command -v python3'`, which gives `/usr/bin/python3`, Python 3.6.15. `sbatch` runs in that environment, and `--export=ALL` passes it to the job.
- **Where `python3` is called.** At submit time on the login node: `slurm.py:402` and `:417`. In the job: `:612` and `:893`, which runs `worktree_attestation.py`. That file starts with `from __future__ import annotations` (`:7`) and calls `time.time_ns()` (`:108`, `:117`), so it needs Python 3.7 or later. On 3.6 it stops with a syntax error, and the wrapper exits 125 (`:892-895`).
- **Why the submit-time calls passed in the site test (my inference).** Those calls use `_ssh_plain`, which keeps the server's full environment (`:263-272`). I found that `bash -lc` keeps an existing PATH when the login setup is already present: with my own environment it found the venv's Python 3.12. So the submit-time check passes only if the server was started from a shell where a newer `python3` is first on PATH. The job-time check would fail, which matches Frontier's "job fails on the system's old Python".
- **Fix.**
  - *Configuration only (no patch).* Set `env_vars: {PATH: "<python ≥3.7 bin>:/usr/bin:/bin"}` on the resource. These exports are written at `:649`, before the check at `:718`.
  - *Patch.* Add a `python` setting to the executor and use it at the four call sites. About 6 lines.
  - **Recommendation.** Patch, because the submit-time calls depend on how the server was started.

### P3: a failed submit is marked failed, cleaned up, and not retried quickly

- **Where.**
  - `runner._start_slurm` returns `{"status":"error"}` on any submit exception without changing the record (`runner.py:1306-1309`). The bad-JSON path does the same (`:1283-1285`).
  - `_dispatch_once` only releases the reserved units (`:632-634`, `:647-649`).
  - The scheduler runs every 2 s (`queue.py:70`).
- **Patch.**
  1. *Mark failed.* In both places, call `self._store.update_experiment(label, status="failed", error=..., status_msg=..., finished_at=...)`, as the other early returns already do (`:1165-1169`, `:1212-1219`). About 8 lines.
  2. *Clean up.* In `SlurmExecutor.submit`, put everything after the `mkdir` (`:841`) inside `try/except`. If the checkout was created (`:868`), run `git worktree unlock` and `git worktree remove --force`, and remove the `venv`. Keep the job folder as a record of the failure, in line with the authors' rule at `:840`. About 15 lines. A failed experiment is never dispatched again, so the leftover folder no longer blocks anything.
- **Risks.**
  - A brief scheduler error (for example a slurmctld timeout) now fails the trial for good. The lab layer must decide on resubmission at its own pace.
  - **A crash or timeout during submit keeps a lock folder** (`<bare>.the-lab-lifecycle-lock`) on purpose and never removes it (`slurm.py:173-223`, "no automatic stale-lock removal"). With P3 in place, every later submit fails after 120 s. The lab manager's cold start must detect this folder and clear it after confirming that no git process is running.
  - `create_worktree --lock` (`:388-390`) also leaves a locked checkout registered in the bare repository after a crash.

### P4: one aggregate `squeue` and `sacct` per minute for all jobs

- **Where.** `poll_status` (`slurm.py:952-962`), `start_time` (`:973-981`), `accounting_status` (`:983-1039`) and `cancel` (`:941-950`). Each runs one command per job. The per-job loop is `runner._monitor_slurm_job_inner` (`runner.py:1373-1774`).
- **Patch (smallest).** Keep the per-job loops but serve them from a cache shared by the whole module.
  1. *Status cache.* One `squeue --me --noheader -o '%i|%T|%S'` (with `TZ=UTC SLURM_TIME_FORMAT=standard`) per `max_queries_per_minute` window, protected by a `threading.Lock`. The monitors run in a thread pool through `run_in_executor`. `poll_status` and `start_time` read the cache. A job missing from the output returns `""`, exactly as today.
  2. *Accounting.* `accounting_status` collects the ids that asked during the window into one `sacct --jobs=a,b,c`, or goes through a shared rate limiter.
  3. *Size.* About 50 to 70 lines in `slurm.py`. `runner.py` needs no change, or only a longer `poll_interval`.
- **Risks.**
  - A failed aggregate query must raise an error, not return `""`. The runner already treats an exception as "unknown" (`runner.py:1403-1407`) but treats `""` as possibly finished.
  - `squeue --me` needs Slurm 20.11 or later (from memory; NERSC runs a newer version).
  - Every Slurm and git call costs one `bash -lc` start-up, which runs the NERSC login profile, and `restart_count` adds one `cat` every 30 s per job. This is processor load on the login node, not scheduler load.

### P12: one experiment whose script starts several `srun` job steps

- **No change to the_lab.api is needed.** The wrapper runs the experiment script inside the allocation with `bash <job>/script.sh` (`slurm.py:753`), so a lab-written script can start `srun --exact -n1 --gpus=1 ... &` per trial and then `wait`. Allocation size comes from `requirements.units`, which becomes `--gres=gpu:N` (`executors/allocation.py:65-67`, `slurm.py:505`). `meta.slurm_options` sets `ntasks`, `cpus_per_task`, `mem`, `time` and `qos` (`allocation.py:9-12`). Note that `ntasks` defaults to 1 (`allocation.py:60-61`). Agents can also set `qos` and `time` through `slurm_options`, so the proxy must refuse experiment creation, as the plan already says.
- **Behaviours the lab's packed script must respect** (found by reading):
  1. *Do not let one trial fail the whole experiment.* If the log has no JSON line and contains `"Traceback (most recent"`, `"FATAL"` or `"\nError:"` anywhere in `script.log`, the whole experiment is marked failed (`runner.py:1711-1740`). Send each trial's output to its own folder, never to the job's standard output.
  2. *Report status in one place.* Metrics are the last JSON line of `script.log` (`runner.py:1645`, `:1776-1795`). A non-zero exit fails the experiment through `sacct` (`slurm.py:1036-1038`). The script should exit 0 once every trial has run and leave per-trial status to the scorer.
  3. *Write `export` lines only at the top level.* `deps._wrap_script` moves every line starting with `export ` to the top of the script (`deps.py:350-371`), including lines inside `if` blocks or here-documents.
  4. *Keep each attempt's outputs apart.* With `--requeue` (`slurm.py:646`), a restarted job archives only top-level files from a fixed list (`:84-88`, `:687-692`). Per-trial subfolders from the first attempt stay in place, so include `$SLURM_RESTART_COUNT` in output paths.
- **Two commits per batch** (the challenger and the current best) remain two experiments, because the checkout is per experiment (`slurm.py:868`).

### How job scripts invoke Python

- The wrapper is `#!/bin/bash` and is not a login shell. Its environment is the `bash -lc` environment from submit time, so PATH holds system paths only (above).
- The experiment script runs `.the_lab/preamble.sh` first, if present (`deps.py:81-95`), after a guard that requires `THE_LAB_TOKEN` (`deps.py:74-79`). The preamble or the lab's template must name its Python by absolute path, or `module load` one.
- A per-job venv is optional (`base_venv_path`, `slurm.py:523-549`). It runs `python3 -m venv`, which would also find 3.6 unless PATH is fixed.

## 3. Decision input: patch a pinned copy, or the lab submits jobs itself

### Evidence for patching

- What the_lab.api's submit path does and the lab would otherwise rewrite:
  - bare-repository push and per-job checkout at an exact commit (`slurm.py:812-939`);
  - checkout verification (`worktree_attestation.py`);
  - native requeue and preemption tracking by attempt (`slurm.py:651-709`, `runner.py:1492-1575`);
  - results linked from the shared filesystem (`slurm.py:1056-1105`);
  - re-attach after a restart (`runner.py:409-448`), cancel (`runner.py:1845`), metrics extraction, and the dashboard and `wait` integration.
- The faults are narrow. P1 is about 15 lines, P3 about 25, P4 about 60, and the Python fix about 6, all in two files, and P12 needs none.

### Evidence for the lab submitting jobs itself

- The submit path assumes a trusted main repository. It commits there (`runner.py:1232-1238`) and pushes from it with hooks (`slurm.py:363-369`). It writes the run token into `wrapper.sh` and exports the submitting environment (`:511-516`, `:645`).
- Experiments are arbitrary scripts, and the token tier can create them (Section 4). Neither matters if only the lab manager creates experiments, which the plan already requires.
- The token tier also grants the experiment run any non-denylisted route, if trial code could reach the server. It cannot if the server listens only on a Unix socket and the trial container has no network.
- Callbacks from compute nodes (`progress`, `pull`, `slurm_done`, `slurm.py:736-802`) target a TCP address guessed with a UDP `connect` to 8.8.8.8 and port `THE_LAB_PORT`, which defaults to **9000** while the server defaults to 8000 (`runner.py:1189-1201`, `launch_config.py:32`). They are best-effort (`|| true`). If the server listens only on a Unix socket they all fail, and the poller still completes the record. So a socket-only server costs only live progress.

### P14: agents need clones

- The_lab.api creates worktrees for agents inside `.the_lab/agents/<id>` (`agents.py:220-225`).
- The server then runs git inside the caller's checkout for idea routes (`routes/ideas.py:103`, `:194`, `:1112`; `deps.py:31-50`). These include branch creation, merges with stash and commit, and checkout (`git_ops.py` `checkout`, `auto_commit`). The commands are plain `git` with no hook or config hardening (`git_ops.py:12-21`).
- Pointing the registry at an agent-owned clone would therefore make the server run hooks and config that the agent controls, which is worse than worktrees. Keeping worktrees means the agent needs write access to the shared `.git/objects` and `.git/refs`.
- The experiment commit is read from the idea's branch in the **main** repository at dispatch time (`runner.py:1225-1236`). A clone's commits are invisible until the lab fetches them.
- My judgment: give agents clones, register each agent only for identity, block the git-running idea routes at the proxy (`POST /ideas/new`, `/ideas/{id}/checkout`, `/ideas/{id}/adopt`, `/ideas/{id}/reparent`), and have the lab fetch the agent's branch into the main repository before it creates an experiment pinned with `meta.EXPECTED_COMMIT` (`runner.py:61-82`, `:1248-1256`).
- Unverified: whether `git fetch` from an agent-owned clone can run code that the clone's config controls. With modern git, I believe `upload-pack` ignores the risky keys in repository config, but I have not checked this against git's source.

### P5 and P15: TCP port or Unix socket

- **Server.** `the-lab serve` accepts only host and port (`cli.py:1893-1896`, `:2078-2127`). Its default bind is `127.0.0.1`. Every user on a login node can reach that address, so the server login is the only barrier, as P5 says.
  - The app takes its settings from environment variables (`THE_LAB_REPO`, `THE_LAB_USER`, `THE_LAB_PASSWORD`, `private_app.py:38-44`, `:64`). So `uvicorn the_lab.app:app --uds <dir>/lab.sock` should work. This is my inference; I did not run it.
  - Over a Unix socket, uvicorn reports no client address (from my memory of uvicorn; not checked). The no-login local-operator mode would then refuse everything (`local_access.py:21-23`, `private_app.py:439-441`), so the login must be set.
  - Running uvicorn directly skips writing `.the_lab/env` and `runtime.json` (`cli.py:2041-2052`). That is desirable here, because `.the_lab/env` holds the password.
- **Agent-side clients.**
  - The MCP bridge uses `urllib.request` (`lab_api_mcp.py:227`, `:723`) and a hand-written WebSocket over `socket.create_connection((host, port))` (`:781-795`, `:896-915`).
  - `the-lab wait` uses `urllib` (`cli.py:948-955`, `:1019-1021`), and `the-lab messages` uses a WebSocket (`cli.py:1358`).
  - None of them can reach a Unix socket. Options: a forwarder inside each container (socat, which exists on the host, or about 20 lines of Python) from `127.0.0.1:PORT` to the mounted proxy socket; or a patch to the clients. A loopback port inside a container with its own network namespace is private to that container. I did not check that podman-hpc on Perlmutter gives each container its own network namespace.

### Recommendation (my judgment)

**Patch a pinned copy of the Slurm executor (P1, P3, P4 and the Python fix). Use the_lab.api for the queue, monitoring and records. Let only the lab manager create experiments, from lab-written templates. Do not use the_lab.api's launcher or agent worktrees for agents.** The three strongest reasons:

1. The NERSC faults are small and local (about 100 lines in `slurm.py` and `runner.py`). The parts they sit in (requeue tracking, re-attach, results on the shared filesystem, checkout at a commit) are the hard parts to rewrite.
2. P12 needs no change. One experiment can run a packed script of `srun` steps today, so the plan's switching condition ("cannot run several trials inside one job") is not met.
3. The real problems are on the agent side, not the submit side: self-asserted identity, git inside agent checkouts, and TCP-only clients. Writing a separate submitter would not fix them, and the proxy and lab-run experiment creation fix them whichever way jobs are submitted.

I would switch to a lab-owned submitter if the P4 cache cannot keep total queries within 1 to 2 per minute in proof S15, or if the lifecycle-lock behaviour under crashes makes cold start (S16) unreliable.

## 4. Auth model

### How credentials are issued and checked

1. **Admin login.** The username and password come from the environment variables `THE_LAB_USER` and `THE_LAB_PASSWORD` when the server starts (`private_app.py:38-44`).
   - Every request must send this login as Basic authentication (`:452-458`). It is compared in constant time, and the result is `auth_tier="admin"`.
   - If no login is set, only direct loopback connections without forwarding headers are accepted (`private_app.py:439-442`; `local_access.py:21-46`).
   - `the-lab serve` saves the login in plain text in `.the_lab/env`, readable only by its owner (`local_credentials.py:25-44`, called at `cli.py:2043`).
2. **Run tokens.** The runner makes 16 random bytes per Slurm run (`runner.py:1261-1263`) and keeps them in an in-memory set (`token_registry.py:24-45`), dropped when the run ends (`runner.py:1369-1371`).
   - A token gives `auth_tier="experiment"`, which is refused only on the denylist at `private_app.py:383-403`: prompt edits, sandbox, stats, resources, queue configuration, pause and resume, task, metric directions, chat, reload, and `/openapi.json` and `/docs`.
   - Everything else is open to a token, including experiment creation, start, rerun, cancel, messages and threads.
   - No route issues a token.
3. **Agent identity.** The `X-Agent-Id` header is looked up in the registry (`private_app.py:511-535`) and is not checked against any credential. The code says so: "`X-Agent-Id` is self-asserted" (`routes/agents.py:432-435`).
   - The message sender is taken from it (`routes/messages.py:41-47`).
   - The role is whatever the caller declared when registering (`routes/agents.py:98-150`, `agents.py:228-229`).
   - A request with the admin login and no `X-Agent-Id` counts as the dashboard user if it also sends `X-The-Lab-Source: dashboard`. That user may post as a named human (`as_user`, `routes/messages.py:50-74`) and write artifacts (`routes/experiments.py:1198-1209`).

### Is there a non-admin tier for the proxy or agents?

No usable one. The run-token tier can create and start experiments, and tokens can be minted only inside the server process. The proxy must hold the admin login and enforce its own allowlist. It must also:

1. **Set the agent's identity itself.** Remove any client-sent `X-Agent-Id` and set it from the agent's own credential. Remove `X-The-Lab-Source` and any `as_user` field.
2. **Serve a filtered `/openapi.json`,** so the MCP bridge builds only the allowed tools (`lab_api_mcp.py:212-245`, `:339-341`).
3. **Allow long requests.** Allow WebSocket upgrades if the watch tools are kept. Allow `wait` requests to stay open for at least the `timeout` plus 30 s (`cli.py:1021`); the server allows up to 86 400 s (`routes/overview.py:680`).
4. **Accept the agent's credential in Basic form.** The bridge and the CLI send Basic authentication from `THE_LAB_USER` and `THE_LAB_PASSWORD` when both are set (`lab_api_mcp.py:700-705`, `cli.py:1002-1007`). A per-agent username and token in those two variables therefore works with no client change.

### Routes an allowlist proxy would forward (from the decorators)

All paths start with `/api/v1`. "Git" marks routes that run git inside the caller's checkout.

| Category | Method and path |
| --- | --- |
| Messages | `POST /messages`; `GET /messages`; `GET /messages/search`; `GET /messages/requests`; `GET /messages/{id}`; `PATCH /messages/{id}/request`; `POST /messages/{id}/claim`; `POST /messages/{id}/read`; `POST /messages/{id}/delivered`; `POST /messages/read`; `POST /messages/read_all`; `POST /messages/ack`; `GET /humans`; `GET /ideas/{id}/mentions`; `GET /notifications`; WebSocket `/messages/ws`. Deny `DELETE /messages/{id}` (`routes/messages.py:925`) |
| Threads | `GET /threads`; `POST /threads`; `GET /threads/{id}`; `PATCH /threads/{id}`; `GET /threads/{id}/state`; `PATCH /threads/{id}/state`; `POST /threads/{id}/join`; `POST /threads/{id}/leave`; `POST /threads/{id}/members` (`routes/messages.py:946-1296`) |
| Ideas (read) | `GET /ideas`; `GET /ideas/search`; `GET /ideas/{id}`; `GET /ideas/{id}/full`; `GET /ideas/{id}/parent`; `GET /ideas/{id}/tree`; `GET /ideas/{id}/diff`; `GET /ideas/{id}/notes` |
| Ideas (write, no git) | `POST /ideas/suggest`; `POST /ideas/{id}/note`; `POST /ideas/{id}/conclude`; `POST /ideas/{id}/abandon`; `POST /ideas/{id}/reopen` (check before allowing; `routes/ideas.py:824-935`) |
| Ideas (git, decide under P14) | `POST /ideas/new`; `POST /ideas/{id}/checkout`; `POST /ideas/{id}/adopt`; `POST /ideas/{id}/reparent` |
| Experiments and metrics (read) | `GET /experiments`; `GET /experiments/list`; `GET /experiments/log`; `GET /experiments/tags`; `GET /experiments/compare`; `GET /experiments/compare-curves`; `GET /experiments/{ref}`; `GET /experiments/{ref}/meta`, `/log`, `/script`, `/output`, `/progress`, `/progress/list`, `/timeseries`, `/list`; `GET /ideas/{id}/experiments`; `GET /ideas/{id}/experiments/{ref}`, `/log`, `/progress`; `GET /leaderboard`; `GET /leaderboard/aggregate`; `GET /leaderboard/compare`; `GET /digest`; `GET /orient`; `GET /orient/list`; `GET /backlog`; `GET /graph`; `GET /chart-data`; `GET /reference-index`; `GET /filters`, `/filters/check`, `/filters/vocabulary`, `/filters/{ref}`; `GET /queue` (read only) |
| Wait and instructions | `GET /wait`; `GET /instructions`; `GET /config` (check its contents first) |
| Search | `GET /ideas/search`; `GET /messages/search`; `GET /leaderboard/search` |
| Agents (read) | `GET /agents`. Deny `POST /agents/register` and `DELETE /agents/{id}` (lab manager only). `GET /agents/{id}`, `/output` and `/history` only for the caller itself (`routes/agents.py:446-901`) |
| Always deny | All experiment writes (`POST /ideas/{id}/experiments`, `/experiments/batch`, `/experiments/clone`, `/{ref}/start`, `/rerun`, `/cancel`, `/requeue`, `/priority`, `/progress`, `/pull`, `/slurm_done`, `/reload`, `/recover-*`, `DELETE /experiments/{ref}`, tag writes); **`POST /experiments/analyze`**, which runs a script from `.the_lab/artifacts/trace_tools` as the lab account (`routes/experiments.py:728-825`); everything on the admin denylist; `/resources`, `/queue/*` writes, `/prompts` writes, `/task` PUT, `/sandbox`, `/stats`, `/chat`, `/events`, `/ws`, `/ws-session`, `/dashboard/*`, `/artifacts*`, `/git/*`, `/openapi.json` (serve the filtered copy instead) |

## 5. Agent launcher

### How it works

1. **Arguments.** It parses its own options and passes unknown ones on (`agent_cli.py:697-739`). It reads saved launch settings (`launch_config.py:29-31`, `:191-250`).
2. **Role prompt.** It reads `.the_lab/PROMPT[.<role>].md` (`agent_cli.py:832-852`, `prompts.py:47-60`), appends `PROMPT_api.md`, and writes a temporary file `/tmp/the-lab-prompt-*.md` that is never deleted (`:864-866`, `:882-885`, `:969-971`).
3. **MCP configuration.** It writes `/tmp/the-lab-mcp-*.json`, readable only by its owner and removed at exit through `atexit`, so not after `SIGKILL` (`:149-165`). The file names the API URL and the login, and starts the bridge as `python3 <site-packages>/the_lab/agent_skills/skills/lab_api_mcp.py` (`:925-929`). The bridge needs **Python 3.9 or later** (`str.removeprefix`, `lab_api_mcp.py:904`). It fetches `/openapi.json` at start and reloads itself if its own source file changes (`lab_api_mcp.py:8-13`).
4. **Registration.** It calls `POST /agents/register` with role, pid and host (`agent_cli.py:1181-1200`). The server creates branch `agent_init_<id>` and a worktree at `.the_lab/agents/<id>` (`agents.py:188-239`).
5. **Start.** It runs `claude [--dangerously-skip-permissions] [--model M] <forwarded flags> --mcp-config <file> -- <prompt>` (`:110-123`) under a pseudo-terminal (`:1366-1391`), with the agent's worktree as working directory (`:1316`). It keeps a screen copy with `pyte` and logs changed lines to `<worktree>/.the_lab/agents/<id>/output.log` (`:1350-1362`, `:1541-1573`).
6. **Exit.** It unregisters the agent and keeps the worktree (`:1776-1797`).

### Environment variables it sets

Claude Code receives the launcher's whole environment (`:1036`), plus:

- `THE_LAB_API_URL` and `PYTHONUNBUFFERED`;
- `THE_LAB_USER` and `THE_LAB_PASSWORD`, if present;
- `THE_LAB_API_INSECURE` (for HTTPS on localhost);
- `THE_LAB_AGENT_ID` and `THE_LAB_AGENT_WORKTREE` (`:914-924`, `:1040-1045`, `:1199-1200`).

It reads `THE_LAB_LOCAL_MCP`, `THE_LAB_SANDBOX`, `THE_LAB_INTERVAL` and `CODEX_HOME`.

### Session ids and resume

- **Storage.** The_lab.api stores no session id. Sessions are found by scanning `~/.claude/projects/<working-folder path with every non-alphanumeric character replaced by '-'>/<session>.jsonl` (`agent_cli.py:225-238`, `:328-402`; `agent_sessions.py:129-185`). The agent id is taken from the working folder with the pattern `.the_lab/agents/<id>` (`:238`, `:392-399`).
- **Resume.** `the-lab-agent resume <id>` (`:1089-1180`):
  1. finds the session's JSONL file;
  2. refuses if the agent's process is still alive on this host;
  3. calls `/agents/register` with `resume_agent_id`, which recreates the worktree if it is missing (`agents.py:284-349`);
  4. moves the JSONL file next to the worktree's project folder;
  5. launches `claude --resume <id>`.
- **Costs and output pages** also read the server's own `~/.claude/projects` (`routes/agents.py:75`, `:292`, `:546-575`).

### What it writes to disk

- On the host: `/tmp` prompt and MCP files; the output log inside the worktree.
- On the server side: `registry.json`, `history.json` (last 200 agents), `archive/<id>/`, the worktree and the `agent_init_<id>` branch.
- It also moves session files in `~/.claude/projects` and may edit `.the_lab/agent_costs.json` (`:1205-1225`).

### Can it start Claude Code inside a podman-hpc container?

Not cleanly. There is no wrapper hook other than its own bwrap sandbox (`:1288-1312`). Possible workarounds:

1. **Put a `claude` wrapper script first on PATH.** `_agent_binary` uses `shutil.which("claude")` (`:58-62`, `:892-895`). The wrapper would call `podman-hpc run … claude "$@"`. The MCP file in `/tmp` and the bridge's path in site-packages must then be mounted at the same paths. The bridge needs Python 3.9 or later inside the image. Session files land in the container's `~/.claude`, so the launcher's listing, resume and cost features break unless that folder is mounted at the host path, which conflicts with giving each agent its own home folder.
2. **Run the whole launcher inside the container.** The container would then need the_lab installed with Python 3.10 or later, a TCP route to the API, and permission to call `/agents/register` itself. That lets an agent pick its own role and create worktrees.

My judgment: the lab should **replace the launcher for agents**.

- *Register.* The lab manager calls `POST /agents/register` with the admin login, for identity only.
- *Start.* It runs `podman-hpc run … claude --permission-mode=auto --model=… --effort=… --append-system-prompt-file=<role> --mcp-config <file> [--resume <sid>]` itself.
- *Record.* It keeps its own resume record, as the plan proposes.

This also fixes P18 (role rules that disappear when Claude Code summarizes a long conversation), because the role becomes part of the system prompt. The flag `--append-system-prompt-file` is from my memory of the Claude Code CLI and must be checked against its reference. The launcher's own value is mostly the registration-and-worktree flow that P14 replaces.

## 6. Storage

### Layout under `<repo>/.the_lab/` (from the paths in the code)

- **Experiments.** `experiments/<idea>/idea.json`, `notes.json`, and `<seq>/{experiment.json, script.sh, script.log, script.err, *.metrics.jsonl}` (`store.py:1-20`, `:337-355`). With `shared_fs`, the result files in `<seq>/` are **symlinks into the Slurm job folder** under `remote_base` (`slurm.py:1056-1105`).
- **Messages.** `messages.json`: every message and thread, one JSON document (`messages.py:27`, `:64`).
- **Agents.** `agents/registry.json`, `agents/history.json`, `agents/archive/<id>/`, and `agents/<id>/`, the worktrees (`agents.py:9-19`).
- **Configuration.** `queue.json` (resources and queue settings, `queue.py:76-77`); `PROMPT*.md` (roles); `task.json`; `metric_directions.json`; `filters.json`; `dashboard_views.json`; `launch.json`; `instance.id`; `preamble.sh`, `bin/` and `blocked_files.txt`; `artifacts/`.
- **Logs and statistics.** `events.jsonl` (event journal, `ws.py:68`); `api_stats.json`, whose replay buffer can hold request bodies (`private_app.py:390`); `agent_costs.json`; `artifact_edits.jsonl`.
- **Secrets.** `env` (admin password in plain text), `tls/` and `sandbox/runtime.json`.
- **Local runs.** `worktrees/`.
- **Outside `.the_lab`.** The main `.git`, whose refs include `idea/*` and `agent_init_*`; `.git/info/exclude` gets `.the_lab/` added (`store.py:158-168`). For Slurm, the bare repository (`git_repo_path`, default `~/.thelab/repo.git`) and job folders (`remote_base`, default `$HOME/.thelab/jobs/<instance>/<label>`, `slurm.py:169-171`, `:305-311`). Claude sessions are in `~/.claude/projects/`.

### Formats and locking

- **Formats.** JSON files, written by writing a temporary file and renaming it over the old one, without `fsync` by default (`jsonio.py:32-63`). JSONL for logs.
- **Locking.** All locks are `threading.Lock` inside the one server process: store (`store.py:129`), messages (`messages.py:71`), registry (`agents.py:63-64`), queue configuration (`queue.py:111`). There are no file locks. Memory is the source of truth between writes: messages are flushed at most once per second, and the registry and queue are cached.
- **Consequences.** Only one server process may run per repository. The lab layer must change state only through the API, never by writing these files.

### What a nightly backup must copy

1. **`.the_lab/` except reconstructible checkouts.** Leave out `agents/<id>/` and `worktrees/`. But a running agent's uncommitted work lives in its worktree, or in its clone under P14, so back those up separately if wanted. Keep `env`, `tls/` and `api_stats.json` out of any shared backup.
2. **Main repository refs.** `git bundle` of `--all`.
3. **Slurm job folders under `remote_base`, with symlinks followed or the folders copied whole.** The experiment folders hold only symlinks to them.
4. **Claude session files** for each agent's home, for resume.

Each file is consistent on its own, but files are not consistent with each other while the server runs. Pausing the queue during the copy is the simple guard (my judgment).

## 7. Other things that would surprise a builder

- **Network calls.**
  - `the-lab init` downloads the dashboard from the **latest** GitHub release of `LambdaLabsML/the_lab.api`, falling back to `main`. That is not the pinned commit, and the download has no checksum (`cli.py:162-205`, `:526`, `:1610-1727`).
  - An install from a source checkout skips the download (`cli.py:177-181`). Instead the server runs `npx vite build` at start-up if Node 18 or later and Vite are present (`cli.py:639-680`, `:2071-2073`).
  - To pin (P10): build once with `./build-dashboard.sh` from the pinned clone, which runs `npm run build` and needs `npm install` first, or run `the-lab fetch-dashboard --tag <tag>` (`cli.py:1745`) and check the file by hand.
  - The runner opens a UDP socket to 8.8.8.8 to learn its own IP address (`runner.py:1194-1196`). A UDP `connect` sends no packet.
  - `/api/v1/chat` uses the `anthropic` package with the operator's key, and is admin-only (`private_app.py:398`).
  - The dashboard's content-security policy allows `cdn.jsdelivr.net` (`browser_security.py:42`); that request comes from the browser.
  - No telemetry is sent anywhere. "Telemetry" in the code means local counters in `api_stats.json` (`api_telemetry.py`, `stats.py`).
- **Background work.**
  - Server: the scheduler loop every 2 s (`runner.py:473-493`); one monitor task per Slurm job; a thread that delays message writes (`messages.py:307`); an event-journal writer thread (`ws.py:68`); a statistics flush thread (`stats.py:274`, `:298`); a startup clean-up thread (`private_app.py:963`).
  - Launcher: screen-relay, keyboard-relay and log threads.
  - MCP bridge: a refresh thread that fetches `/openapi.json` again (`lab_api_mcp.py:1316`).
- **Python versions.**
  - Server: 3.10 or later (`pyproject.toml`).
  - MCP bridge: 3.9 or later, started as bare `python3`.
  - Checkout-verification helper on login and compute nodes: 3.7 or later.
  - The client commands `the-lab wait` and `the-lab messages` import `starlette` through `local_access.py` (`cli.py:15`), so the full package is needed wherever they run.
- **Git runs in places an agent can write.** The server runs git inside agent worktrees (Section 3). Agents share `.claude`, which also holds the local bridge copy that reloads itself when changed (`agents.py:255`; `lab_api_mcp.py:8-13`).
- **Limits and defaults.** At most 64 registered agents (`routes/agents.py:93`). Jobs use `--requeue` and `--export=ALL` by default (`slurm.py:645-646`). Experiment timeouts have a default cap that can be changed through an environment variable (`runner.py:170-189`).
- **Identity.** Roles and agent ids are whatever the caller declares (Section 4). A student could register as `postdoc` if registration were not limited to the lab manager.
- **Lost state after a restart.** Run tokens are kept only in memory (`token_registry.py:17-20`). They are restored for re-attached Slurm jobs, but the checkouts of re-attached jobs are never cleaned up (Section 1).

## Confidence

- **Verified by reading the code at 3641d23:** every row marked Verified or Partly in Section 1; the auth tiers and denylist; the route list (from the decorators in `routes/*.py` and `private_app.py`); the executor and runner behaviour behind P1, P3, P4 and P12; the storage layout and locks; the launcher's flow.
- **Verified by running:** the argument-forwarding behaviour (on a copy of the launcher's parser options using the real `cli_output.Parser`, Python 3.12, not by calling `_main`); and `env -i … bash -lc` finding `/usr/bin/python3` 3.6.15 while a full login environment keeps a venv's Python 3.12 first.
- **Inferred and not tested:**
  - that every job would exit 125 on Python 3.6 at NERSC (the syntax error is certain; the job PATH comes from my reading plus the `bash -lc` probe);
  - that uvicorn serves the app on a Unix socket and reports no client address there;
  - the line counts for each patch;
  - that `git fetch` from an agent clone is safe with current git;
  - that podman-hpc gives each container its own loopback network;
  - whether `--append-system-prompt-file` exists in the installed Claude Code.
- **Not read closely:** `sandbox.py`, `sandbox_guest.py` (the site tests show they cannot run), `collab.py`, the Codex paths, the dashboard sources, and most of `routes/experiments.py` beyond the routes cited.

## Connections

- Proofs S1, S6, S11 and S19 test the proxy rules in Section 4: setting `X-Agent-Id`, stripping `X-The-Lab-Source`, and denying `/experiments/analyze` and experiment writes.
- Proof S15 is where the P3 and P4 patches and the Python fix get measured. Proof S16 (cold start) must handle the retained lifecycle lock folder.
- Proof S17 (packed job) must check the four packed-script behaviours in Section 2.
- P18 (role rules lost when Claude Code summarizes a long conversation) is solved by the lab launching Claude Code itself with the role in the system prompt, not by the_lab.api's launcher.
