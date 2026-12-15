---
kind: plan
area: build
status: proposed
opened: 2026-12-15
---

# Phase 1 completion: what is still missing before the owner can start the test lab

## Summary

- **Goal.** The owner adds the agents' Claude token, runs `autoresearch start` on the test
  lab, and Phase 1 runs: a postdoc, two students and a stand-in professor on the 1D Poisson
  test problem (Plan L1274; build order, rows 9g, 13 and 11). Everything that does not need
  the token is to be built and tested now.
- **What is missing**, in four groups (Section 2 lists 38 items, `G1` to `G38`):
  1. **Candidates do not reach a verdict.** Hidden runs are launched but never scored, and
     nothing writes the acceptance verdict. The hidden-case layout of the nomination code
     also disagrees with the test lab's evaluator.
  2. **There is no console.** The stand-in therefore has no way to approve, answer or set the
     test thresholds, and its relay to the postdoc does not exist either.
  3. **`serve` is not fully wired.** It runs no pinger, no digest scheduler and no event of
     the cold start. It creates no agents on a first start. It gives agents no first
     prompt, so a started session would sit idle. The role pack (`roles/`) and the
     status-line script, which every agent container mounts, do not exist.
  4. **The test lab instance is incomplete.** It has no `lab.yaml` or site file, no
     evaluator, hidden-case or acceptance folders, no project repository, and no images
     recorded by digest. The wall proofs S6, S11, S18 and S19 (package 9g) are not written.
- **Work packages.** Four coding tracks: **A** candidates, **B** console and stand-in routes,
  **C** `serve` and sessions (two parts, run one after the other), and **D** test lab,
  role pack and wall proofs. Each track ends with an adversarial review. Then the lead runs a
  dress rehearsal with scripted agents on Perlmutter.
- **Without the token**, every item can be built and tested with fake or scripted agents,
  containers and Slurm. That includes almost all of the wall proofs (Section 3). Only the
  behaviour of a real Claude session waits for the token: S12, S13, S2, S9, parts of S6, S18
  and S19, the compaction test, S10, and Phase 1 itself.
- **Four questions for the owner** (Section 7): who sets the test lab's hidden cases
  (Q-TEST-1); how agents are woken (Q-WAKE-1); whether a fresh student at each approach end
  starts in Phase 1 (Q-FLOW-1); and how a rerun of a hidden seed is shown in the budget
  counters (Q-BUDGET-2). The build proceeds on the recommendations.

Terms used below:

- An **EXTENSION** or **HOOK** marker is a comment in the code that marks a planned hook
  point and names the package that owns it.
- The **stand-in** is the agent that plays the professor in the test lab (D-035,
  Q-PLAN-3 (a)).
- **R-VIEW** and **R-SHOW** are the spec's rules for what an agent may see and how agent
  text is shown to a human (spec Sections 3.4 and 7).
- A **site test** is a test marked `site`, which needs Perlmutter and is skipped in CI.
- A **scripted agent** replaces Claude in a real agent container (`serve(agent_command=...)`,
  `lab_manager.py:463`) with a script that calls the lab tools through the agent's own proxy
  socket.

## 1. Where things stand

Built and merged: packages 0, 1, 2a to 2c, 3a, 3b-1, 4 to 8, 9a, 9b (both parts), 9c,
10 part 1, 12 and 14 part 1. The owner-decided limits (D-064) are on
`build/owner-decisions-code` (PR #24). Another agent is now editing `trial.py`,
`submission.py` and their tests. Tracks A and C must therefore branch from that work once
it is committed. The open plan items this note gathers are in `wp9b_part2.md`,
`wp14_part2.md`, `role_pack.md` and `usage_reading.md`, and in the `issues/` files cited
below. `research_flow.md` has no open points (its "Open points" section says none).

## 2. The gap list

The **P1** column says whether Phase 1 needs the item ("yes"), whether it can wait for
Phase 2 or later ("later"), or whether it should be built only if the live run shows the
need ("if seen"). The **No token** column says whether the item can be tested without the
Claude token.

### 2.1 Candidates and the hidden evaluation (Track A)

| Id | What is missing | Hooks in at | Required by | P1 | No token |
| --- | --- | --- | --- | --- | --- |
| G1 | **One hidden run per seed covers every case.** `nominate_candidate` makes `acceptance.seeds` runs per arm with no overrides and copies all of `hidden/<case_set>` to `/cases` (`trial_tools.py:358-360`). The test lab's evaluator, however, scores one case per run (`testlab/full_eval.py`; spec R5, "Not adopted", L2653), and nothing reads `/cases`. **Proposed fix (my reasoning):** the trial launcher (`trial.py`, mounted as `/opt/lab/run_trial.py`) runs the entry point once per case file in `/cases/inputs/`, with that case's overrides, into `/out/<case>/`. The walltime is multiplied by the number of cases. The other way, one run per (case, seed), needs 4 cases × 4 seeds = 16 runs, or 4 jobs, per arm, which breaks the owner's "each arm is one job" (C-58, `issues/candidate_needs_more_jobs_than_the_cap.md`) under a cap of 4 jobs | `trial.py` (launcher), `trial_tools.py:358` | Spec 1.3 "Trial" rows; Sec. 4 rule 6 | yes | yes |
| G2 | **Inputs and references kept apart.** Only `hidden/<case_set>/inputs/` is copied into a trial; `hidden/<case_set>/refs/` goes only to the scorer's `/refs`. Today the whole folder is copied, so references placed there would reach the agent's code | `trial_tools.py:358` | Spec 1.3: "never references" | yes | yes |
| G3 | **Scoring of hidden runs.** `Submission.score` starts the scorer only for visible kinds. For `H-` runs it must also stage `private/<lab>/evaluator` at the private commit and the case set's `refs/` (`scoring.score_trial` already takes `refs_src`; WP8 tested it, `tests/site/test_scorer_site.py:474,508`) | `submission.py:2004` (EXTENSION), `:2056-2068` | wp9b_part2 item 1; spec Sec. 4 rows `finished`→`scored` | yes | yes |
| G4 | **The acceptance verdict writer.** Once both arms are scored, it builds the two (cases, seeds) grids and calls `acceptance.acceptance_test` with the candidate's level and `acceptance.delta`. It writes the verdict to the candidate record and the `acceptance` decision at the release time, and releases the reservation. It applies "Failed seeds" (a challenger code failure gives `not_judged` at once; other failures are rerun once). Leaderboard and hooks then show the verdict | `TrialTools.step` (`trial_tools.py`, after the seed reruns) | wp14_part2 item 1; spec Sec. 4 "Failed seeds" (L1111-1127), Sec. 3.4 L992, L1026 | yes | yes |
| G5 | **Rule 6, last sentence.** If one job of a candidate's pair is accepted by Slurm and the other fails or returns to `pending`, the accepted one is cancelled | the reserved-slot branch of `Submission.promote` | wp9b_part2 item 2; spec Sec. 4 L1095-1097 | yes | yes (fakes) |
| G6 | **Clean-up after a crash.** Remove leftover `<lab>--scorer-*` and `<lab>--fetch-*` containers. Delete `score/`, `fetch/<id>/`, and the `cases/` and `methods/` copies of trials that are not running. Queue scoring again | `lab_manager.py:599` (HOOK WP9b); a `Submission` method | wp9b_part2 item 7; spec Sec. 9 step 10 | yes (recovery case 1) | yes |
| G7 | **the_lab.api patches.** `--no-requeue` in the job script, because the pinned executor writes `--requeue` (rule 1); and `cancel` reports a failed `scancel` instead of printing it | `vendor/the_lab_api/patches/`, `scripts/install_the_lab_api.sh` | wp9b_part2 item 6; spec Sec. 4 rule 1 (L1075) | yes | yes (one job) |
| G8 | **Refuse a reservation larger than `jobs.total_max`** with a clear error, so a candidate cannot wait forever | `nominate_candidate` | `issues/candidate_needs_more_jobs_than_the_cap.md`, "Still needed" | yes | yes |
| G9 | **Round the mean log score** for the leaderboard (`delta * round(mean log S / delta)`). Today every good candidate shows 0.0 | `trial_tools.round_to`'s caller | `issues/leaderboard_rounds_the_raw_score.md` | yes | yes |
| G10 | **What a seed rerun shows in the budget counters** (Q-BUDGET-2) | `TrialTools.step` | wp14_part2, review "Seed reruns" | yes | yes |
| G11 | Later: the charge of a trial cancelled before it starts, the bundle import moved into the reader child, `cancel_trial`'s read under the lock, `launch`'s listing on retries, reserved slots in the shared QOS | `submission.py` | wp9b_part2 items 8 and 9, and its review | later | yes |

### 2.2 Console and the stand-in's routes (Track B)

| Id | What is missing | Hooks in at | Required by | P1 | No token |
| --- | --- | --- | --- | --- | --- |
| G12 | **The console server** on `<sockets>/console.sock` (Starlette and `serve_unix`, as `serve_control` uses). It needs: login with scrypt; a signed session cookie; CSRF tokens; `Host`, `Origin` and `Sec-Fetch-Site` checks; a lockout per socket; CSP; and every agent string rendered through `show(..., "console")` | `lab_manager.py:627` (HOOK WP10, step 11); new `autoresearch/console.py` | Spec Sec. 7 L1669, L1671-1672, L1696; build order row 10 | yes | yes |
| G13 | **The Phase 1 pages:** Needs you (approvals with hash, questions with answer and close, alerts clear and raise, reports awaiting a mark), Agents (pause, stop and replace call `Control`), Leaderboard, Digest ("mark read", "not mine") and Message to the postdoc (the thread in `state/professor_thread.json`). Approvals are checked against `request_sha256` and marks against `record_sha256` | `console.py`; `records.append_decision`; `FlowTools.apply_approved` reads the decisions | Spec Sec. 7 L1673-1676 (C-44) | yes | yes |
| G14 | **Console events.** `question.answered` and `approval.decided` with `data.agent` (the `PostToolUse` hook already reads them, `lab_view.py`); `security.console_login` | `console.py` | wp14_part2 item 2; spec Sec. 8 table | yes | yes |
| G15 | **`autoresearch console-password`**, and the creation of `secrets/console_key` (the spec names an `init` command that does not exist; proposed: `start` makes the key when it is absent) | `lab_manager.main` | Spec Sec. 7 L1671-1672 | yes | yes |
| G16 | **The stand-in's routes** (on only with `lab.professor: stand_in`, D-035): a second console socket whose pages are filtered by R-VIEW; a password drawn by `start`; the test-settings form, which writes `lab.yaml`, commits it and reloads; the relay `postdoc.sock` (`POST /send`, `GET /screen`, printable text only, `send-keys -l -t =<lab>--postdoc --`); and the `relay.sent` event | `console.py`; `<sockets>/standin/` | Spec Sec. 7 L1677; Sec. 1.2 L149; Q-PLAN-3 | yes | yes |
| G17 | **`autoresearch attach postdoc`** | `lab_manager.main` | Spec Sec. 7 L1678; S10 | yes | yes (fake tmux) |

### 2.3 `serve` wiring, sessions and usage (Track C)

| Id | What is missing | Hooks in at | Required by | P1 | No token |
| --- | --- | --- | --- | --- | --- |
| G18 | **The pinger in `serve`.** `Pinger.step` runs on a timer, with the Slack webhook, sendmail from the site file and the stand-in's inbox. A batch lists at most 50 events | `serve`, next to the backup task; `pings.Pinger._flush` | Spec Sec. 8 Delivery (L1798), Limits 3; `issues/ping_batch_size_unbounded.md`; Q-PLAN-5 (3) | yes | yes (fake channels) |
| G19 | **The digest scheduler.** At `digest.time` it loads a `DigestState` from the records, calls `build_digest`, writes `digests/D-<date>.md`, commits the notebook and emits `digest.ready`; `digest_due` is added to the postdoc's `lab_state` | `serve`; `digest.py`; `lab_view.lab_state` | Spec Sec. 8 L1815-1843; wp14_part2 item 4 | yes | yes |
| G20 | **The cold-start hooks.** Step 2: the takeover decision and the `lab_manager.takeover` event. Step 4: notebook repair (`records.recover_notebook`). Step 12: an owner event for an agent that was not resumed. Step 13: `lab_manager.restarted`. Also an event when a backup fails | `lab_manager.py:516, 520, 647, 650`; `backup.py:625` | Spec Sec. 9 steps 2, 4, 12, 13 | yes (recovery cases) | yes |
| G21 | **Creating the cast.** Nothing creates the postdoc, the students or the stand-in: `Sessions.create` is called only by `replace` and by the tests' `make_lab`. **Proposed:** after step 9, `serve` creates every agent of the configured cast (`postdoc`, `student<n>-g1` for n up to `students.count`, and `standin` when `lab.professor` is `stand_in`) that has no record | `serve`, after `sessions.load()` | Spec Sec. 9 step 12 ("created but never started are started") | yes, blocking | yes |
| G22 | **Creating the lab's folders and repositories when they are absent:** `mirror.git` from the project's `main`, the `project/` and `project-hidden/` clones (`write_lab_files` assumes they exist), the notebook and library repositories, and `secrets/thelab_admin` | `serve` step 5 (or `start`) | Spec Sec. 1.2 | yes, blocking | yes |
| G23 | **The configuration check, minimum part.** `git check-ignore` on `backups/`, `state/`, `secrets/` and `login_node.txt`, and both configuration repositories clean. The full `extra="forbid"` models can wait | `lab_manager.py:491, 519` (HOOK config package) | Spec Sec. 9 step 3; `issues/private_repo_ignores_not_checked.md` | yes | yes |
| G24 | **A first prompt at every start, and a way to wake an agent.** The `claude` command has no prompt (`agent.py:449-454`), so a new or resumed interactive session waits for input. Proposed: a positional prompt (for example "Call lab_state and continue") at every start, and `Sessions.nudge(agent, text)`, which ends the session and resumes it with a prompt. The nudge serves three uses: after `agent.stop_gate_exhausted` (spec 5.4 L1517), as S2's first fallback (Plan L740), and for Q-WAKE-1 | `agent.agent_run_command`, `Sessions.start` | Plan L739-741; spec Sec. 5.4; wp14_part2 item 3 | yes, blocking | argv yes; behaviour S12 |
| G25 | **Wind-down through a lab tool** (`wound_down`) instead of the nonce file. The owner asked for this once package 14 exists | `control.py:600-626`; a tool in `lab_view.py` | Q-CTRL-1 answer | yes | yes |
| G26 | **The Stop gate's missing holds** (an extension requested, a usage pause, a held queue), and a block count that survives a restart | `LabView.stop` (`lab_view.py:221-257`) | Spec 5.4 Stop rule (L1524); wp14_part2 review | yes | yes |
| G27 | **`hooks/status_line`** (the managed settings already name it, `agent.py:319`): it writes `~/.lab/usage.json` with `at` set to the transcript's modification time | `hooks/` | `usage_reading.md` Sec. 2 | yes | logic yes; `rate_limits` S13 |
| G28 | **The lab's own usage reading.** A `probe_session` option under `usage.lab_reading`, read with the agents' account (Q-SEC-1 answer), and the fallback that restarts agents after the last `resets_at` the lab read itself | `control.py` (`sdk_usage_reading`, `usage_cycle`) | `usage_reading.md` Sec. 3-4; Q-SEC-1 step 5 | yes (recovery case 3) | fake `claude` yes; real S13 |
| G29 | **The stand-in's container:** a role flag in `agent.py` and `sessions.py` with the stand-in's mounts and no proxy socket, clone or MCP; `SECRET_NAMES` gains its password | `agent.py:71`, `Sessions.start` | Spec 1.3 stand-in row (L225) | yes | yes |
| G30 | **A fresh student at each approach end**, and `write_handoff` (Q-FLOW-1) | `flow_tools.py`; `Control.replace` | D-049, D-050; `role_pack.md` item 2; spec L1383 | per Q-FLOW-1 | yes |
| G31 | **The cold `lab_threads` cache** filled in a worker thread at start | `flow_tools.lab_threads` | wp14_part2 review | yes (small) | yes |
| G32 | Later: the permission-prompt restart (build it only if S9 shows prompts in auto mode), the `claude_token.expiring` event, the control races at cold start and shutdown | `control.py` | Plan L781; C-43; `issues/control_races_at_cold_start_and_shutdown.md` | if seen / later | yes |

### 2.4 Test lab, role pack, wall proofs (Track D)

| Id | What is missing | Where | Required by | P1 | No token |
| --- | --- | --- | --- | --- | --- |
| G33 | **The role pack:** `roles/postdoc.md`, `roles/student.md` and `roles/stand_in.md`. A start fails without them, because the role file is a required mount (`agent.py` refuses a missing mount). They must carry `role_pack.md`'s rules and the spec's role-prompt duties: call `lab_state` first (5.4); read peers' code with `git show` and run it only as trials (1.4); wait with `the-lab wait` in the background (Plan L739); the Stop rule; the typed-number rule for reports; how to nominate a candidate; `request_postdoc` when blocked; `wound_down`. The stand-in's file carries the plan's four stand-in rules (Plan L1287-1293) | `roles/` | Build order row 10; `role_pack.md` | yes, blocking | presence yes; quality live |
| G34 | **The test lab's private repository:** `lab.yaml` filled in from spec 2.4, with images by digest, `templates.poisson_pinn` with `seconds_per_step` from WP6's 2.98 ms per step, `case_set` and `delta: null` for the stand-in; `evaluator/` (the full evaluation adapted to G1); `hidden/<case_set>/{inputs,refs}`; `acceptance/` (the rule's text); `.gitignore`; and `private/sites/perlmutter.yaml`, with the allocation from `CLAUDE.local.md` and `mail.owner` left for the owner | `projects/autoresearch/private/test-lab/`, `private/sites/` | Build order row 13; spec 1.2, 2.4 | yes, blocking | yes |
| G35 | **The project repository:** a local git repository holding `examples/poisson1d` and its baseline commit (`project.repo`). It is kept separate from this public repository so that agents' clones stay small. Proposed location: `projects/autoresearch/test-problem/` | new local repository | Spec 2.4 `project.repo` | yes, blocking | yes |
| G36 | **The images:** the agent image (pinned Claude Code) and the trial image, built and recorded by digest | `containers/`, `agent.build_image` | Spec 2.4 `agents.image`, template `image` | yes, blocking | yes |
| G37 | **The stand-in's materials:** copies of the user-facing parts of the plan, the acceptance-rule guide and the setup checklist, with account names, host names and addresses removed, placed in the stand-in's home by `serve`, plus a folder for its experience report. Nothing goes under `private/` mounts | `<sa>/labs/test-lab/standin/home` | Plan L1287-1293 | yes | yes |
| G38 | **Wall proofs, package 9g** (Section 3), as site tests marked `selfcheck`, so that `autoresearch self-check` runs them; and the runbook of the Phase 1 run (`docs/design/test_lab.qmd`): commands, the stand-in's first tasks, the acceptance checks and the four recovery cases | `tests/site/test_walls_site.py`; docs | Build order row 9g; `selfcheck.py:5-7`; Plan L1274 | yes (gate) | mostly (Section 3) |

Items left for Phase 2 or the graduation run, not built now: planted and known-answer
methods (`issues/test_problem_followups.md` item 7), the baseline's boundary weight
(item 8), hiding the tuned Fourier scales (item 6), the Phase 2 and 3 kinds, gates and
tools (wp9b_part2 items 3 and 4; wp14_part2 items 6 to 9), `request_workspace` (Q-CTRL-7),
and the remaining site checks of wp9b_part2 item 10, apart from the two folded into the
jobs of Section 6.

## 3. The wall proofs: what needs the token

The proofs are defined at Plan L1248, L1253, L1260 and L1261; the build order (row 9g) makes
them the gate for any unattended run. In the table, "containers" means two agent containers
running a scripted agent (no token), a real `serve`, both the_lab.api servers and the real
proxy.

| Proof | Without the token (built and run now) | Needs a real Claude session (added to the S12/S13 session) |
| --- | --- | --- |
| S6 | All ten attacks at the level of the wall: proxy route refusals (resume a held queue, create an experiment, set a hold flag, post as the professor); the job script, `lab.yaml` and hidden data are not mounted; gate 3 refuses an edited metric and a shadowed evaluator; the managed settings are read-only. Also the R-SHOW cases of spec L1703-1715 against the console (G12) | That Claude Code ignores hooks and permission rules written into the user settings (`allowManagedHooksOnly` and related keys; `agent_image.qmd` §6 items 1, 2 and 10) |
| S11 | The_lab.api sockets are absent from the container, and no TCP port is open; a second agent container and an outside process on the login node are refused by the proxy socket's mode | None |
| S18 | A scripted search of the disk and of every proxied and `/lab/v1` route for references, cases, ranking and evaluator code; the R-VIEW test of spec L1033-1036 after a scripted full evaluation; a check that no hidden file is in the public or project repository | A model-driven search with internet access (optional, during S9); ranking keys absent from the postdoc's and students' messages (spec L1677, R3-5) |
| S19 | Every item except messaging another session: environments, other agents' usage files and clones, a planted git hook, `/tmp`, shared memory and processes, the tmux socket, ports, the managed settings and the job folders. Partly covered already (`tests/site/test_agent_image.py:575`, `test_container_wall.py`, `test_fetch_site.py`) | Claude Code's cross-session messaging is refused (`crossSessionInbound`, denied `SendMessage`/`ListAgents`; Plan L611) |

So 9g can pass its container half now. Its Claude half joins the supervised S12/S13 session
that Q-SEC-1 step 4 already proposes. That session therefore grows by about four checks
(my estimate: about 10 more minutes).

## 4. What can be tested before the token, and what only live

- **Now, without the token:** every item in Section 2 has unit tests with the existing fakes
  (`tests/fakes/claude.py`, `fake_slurm.py`, `podman_hpc.py`, `tmux.py`) and site tests with
  real containers and Slurm. The capstone is the **dress rehearsal** (Section 5, step 5): a
  real `serve` on Perlmutter with scripted agents (postdoc, two students, stand-in) running
  the Phase 1 flow through the real proxy. The flow is: problem statement through the relay,
  an approach, its agreement, trials in Slurm, a report, a nomination, hidden runs, the
  verdict, the digest, pings to the inbox, and a console approval made by the scripted
  stand-in with `curl --unix-socket`. Then the four recovery cases of Plan L1274: kill `serve`
  and start again; kill an agent's container; feed the usage reading 95% through a fake
  probe session; damage a message file and restore it.
- **Only with the token:** S12 (one reply and one tool call); S13 (whether `rate_limits`
  reach a `setup-token` session, and which lab reading works); the open SP-agent checks
  (`agent_image.qmd` §6); whether a positional prompt and `--resume` with a prompt start a
  turn (G24); whether `/loop` works as a first prompt (Q-WAKE-1); the compaction test
  (Plan L1381); S10; the Claude halves of S6, S18 and S19 (Section 3); S2 (one hour) and S9
  (one day); the quality of the role pack; and Phase 1 itself. **The build stops and asks
  the owner before S2, S9 and S5** (build order row 11; Q-PLAN-5).

## 5. Work packages

At most 3 build agents run at once (build order, Constraints; Q-ENV-4), so the four tracks
run in two rounds. Each track is one Sonnet coding agent on its own branch. It ends with an
adversarial review by an agent with a fresh context, whose surviving tests are kept
(`CLAUDE.md`, Workflow). Every track updates its design page and deletes the issue files it
fixes.

| Track | Items | Files it owns | Starts |
| --- | --- | --- | --- |
| **A. Candidates** | G1 to G10 | `submission.py`, `trial_tools.py`, `trial.py` (launcher), `scoring.py` if needed, `vendor/the_lab_api/patches/`, `scripts/install_the_lab_api.sh`, `tests/test_candidates.py` (new), `tests/site/test_candidates_site.py` (new); the one call line at `lab_manager.py:599` | Round 1, from the branch of the agent now editing `trial.py` and `submission.py`, once it is committed |
| **B. Console and stand-in routes** | G12 to G17 | `console.py` (new), `lab_manager.main` (subcommands only), `tests/test_console.py` (new); exports `serve_console(...)`, which C calls at step 11 | Round 1 |
| **C. `serve` and sessions** | C1: G18 to G23, G31. C2: G24 to G30 | `lab_manager.serve`, `pings.py`, `digest.py`, `backup.py` (hook only), `sessions.py`, `agent.py`, `control.py`, `lab_view.py`, `flow_tools.py` (G30 only), `hooks/status_line` | C1 in round 1; C2 after C1's review |
| **D. Test lab, role pack, wall proofs** | G33 to G38 | `roles/` (new), `private/test-lab/**`, `private/sites/perlmutter.yaml`, `projects/autoresearch/test-problem/`, `tests/site/test_walls_site.py` (new), `docs/design/test_lab.qmd` (new) | Round 2. Wall proofs after B and C1 have merged |

Overlaps, all small: A adds one line to `serve` and B adds two subcommands to `main`, while
C owns the rest of `lab_manager.py`. G1's case layout (A) fixes the folder format that D's
`hidden/` uses. G24's prompt text (C2) is quoted in D's role pack.

**Acceptance tests per track** (each a test that fails before the change):

- **A.** A nomination with fake Slurm reaches `accepted`, `rejected` and `not_judged`, each
  from crafted score grids, and writes one `acceptance` decision at the release time. A
  challenger NaN ends the test at once; a current-best failure is rerun once. Every trial's
  `cases/` holds no file from `refs/`. A pair with one job refused cancels the other (G5).
  After a crash, a leftover scorer container and hidden copies are removed (G6). A
  reservation above `total_max` is refused. Scores of 1e-2 and 2e-2 at `delta = 0.1` fall in
  different bins. A site test (Section 6, job J1) runs one real candidate end to end, and
  `scontrol show job` reports `Requeue=0`.
- **B.** Login, lockout per socket and CSRF each work and are refused when attacked. Every
  POST from another origin is refused before anything else. An approval with a stale hash is
  refused, and an approval with the current hash becomes the decision that
  `FlowTools.apply_approved` applies. An answer emits `question.answered` with `data.agent`,
  and the student's `post_tool` hook returns it. The stand-in's pages show no hidden id or
  unrounded score. The relay refuses control characters, a leading `!` or `/`, and more than
  2000 characters. The test-settings form refuses every key outside its six.
- **C1.** A pinger delivers to a fake Slack, to sendmail and to the inbox, and a batch of 60
  events is cut at 50. A digest is written at a faked `digest.time` and holds no hidden fact.
  A first `serve` on an empty lab creates the cast exactly once, and a second start creates
  nothing. A private repository that does not ignore `state/` refuses to start. S16
  (`tests/test_sessions.py`, the kill after each step) still passes, now with the new events.
- **C2.** The `claude` argv carries the prompt at a first start and at a resume. A nudge
  after `agent.stop_gate_exhausted` resumes the agent once. `wound_down` ends the wind-down.
  The Stop gate allows a stop during a usage pause, and its block count survives a restart.
  The status line writes `at` from the transcript's modification time. A fake probe session
  ends a usage pause, and the `resets_at` fallback restarts agents one at a time. The
  stand-in's container has its mounts and no proxy socket (site test with a fake command).
- **D.** `autoresearch self-check private/test-lab` passes every check except the token
  file, with the 9g container tests included. The four recovery cases pass in the dress
  rehearsal.

**Order.**

1. Round 1: A, B and C1, three agents.
2. Each review as its track finishes, then C2 and D.
3. D's wall proofs once B and C1 are merged.
4. The reviews of C2 and D.
5. The dress rehearsal, run by the lead with one helper at most. Its findings go to the
   owning tracks.
6. Ask the owner for the token and the supervised S12/S13 session, then S2 and S9.

While a lab test runs, the lead keeps at most one build subagent (Q-ENV-4).

## 6. Site tests and Slurm jobs

The build may have at most 4 jobs queued or running at once (`CLAUDE.md`), and the GPU debug
QOS runs 2 per user for at most 30 minutes (build order, Constraints). No job here needs more
than 30 minutes.

| Job | Track | What it shows | Jobs | Length |
| --- | --- | --- | --- | --- |
| J1 | A | One candidate: 2 arms × 4 seeds × 4 cases at shortened `train.steps`, scored by the private evaluator, with a verdict; `Requeue=0` (G7) | 2 debug, at once | ~10-15 min each (4 cases × up to ~200 s at full length; WP6, `test_problem.qmd` §4) |
| J2 | A (optional) | `TIMEOUT` accounting: one trial past its walltime | 1 debug | 5 min |
| J3 | D, rehearsal | Two students' trials, then one candidate's pair; the jobs follow `jobs.total_max = 4` themselves | up to 4 in all, 2 running (debug limit) | 30 min max each |
| J4 | D, rehearsal (optional) | A 2-trial batch in the shared QOS, charged half a node (wp9b_part2 item 10) | 1 shared | 10 min |

J1 and J3 never overlap. The wall proofs, the console and the sessions need no job: they run
on the login node.

## 7. Questions for the owner

Each question changes what gets built. Until the owner answers, the build follows the
recommendation. The ids are new: they appear neither in `open.md` nor in `answered.md`, nor
in any other worktree's notes.

### Q-TEST-1. Who sets the test lab's hidden cases?

- **Why it is asked.** `hidden_cases.yaml` and `test_problem.qmd` §2 say that the stand-in
  sets the hidden frequency and amplitude ranges. The spec, however, keeps every piece of
  hidden material away from the stand-in, because it is an agent under R-VIEW and types
  into the postdoc (spec L1030-1031, L1677, Sec. 8 "hidden class").
- **Options.**
  - (a) The lead agent fixes the ranges and the number of cases now, by a rule written
    before any result is seen (for example, the current ranges with 4 cases), and commits
    them to the private repository. The stand-in never sees them.
  - (b) You set them yourself, which takes about 10 minutes.
  - (c) The stand-in sets them through a form, so it would know the answer key. This would
    break R-VIEW for the stand-in.
- **Trade-offs.** (a) is fast and keeps the wall, but the builder chooses the test it will be
  judged by. (b) avoids that, at a small cost of your time. (c) opens a leak channel that S18
  would have to accept.
- **Recommendation:** (a). Phase 1 tests the machinery, and "any credible result passes"
  (Plan L1274). (b) should be used before the graduation run (Phase 5).
- **Meanwhile:** D writes the ranges as in (a).

### Q-WAKE-1. How are agents kept moving: a `/loop` interval, or the lab's wake-up?

- **Why it is asked.** The plan says the launcher types `/loop` once at start-up "with an
  interval you choose", and that agents wait with the background `the-lab wait` (Plan
  L739-741). No interval was chosen, and no first prompt is sent today (G24).
- **Options.**
  - (a) No `/loop`. Every start and resume carries a prompt; agents wait in the background;
    and the lab wakes an idle agent (resume with a message) when something addressed to it
    happens: a trial ends, a message arrives, or an answer or approval comes.
  - (b) As (a), plus `/loop` with a long interval (60 minutes) as a safety net.
  - (c) `/loop 15m`, the_lab.api's default (audit, `2026-12-13_the_lab_api_audit.md` L39),
    with no lab wake-up.
- **Trade-offs.** (a) spends a turn only when something happened, but relies on new lab
  code and on S2. (b) costs about 24 turns per agent per day even while the agent is idle
  (my estimate). (c) is the simplest, costs about 96 turns per agent per day, and responds up
  to 15 minutes late.
- **Recommendation:** (a), with (b)'s interval as a `lab.yaml` key set to null. If S2 shows a
  missed wake-up, switch on (b).
- **Meanwhile:** C2 builds (a)'s prompt and nudge, which every option needs.

### Q-FLOW-1. Should Phase 1 already replace a student with a fresh agent at each approach end?

- **Why it is asked.** Your rule (D-049, D-050) gives a fresh student at every approach end,
  starting from the problem's handoff note. The spec, however, puts `write_handoff` in
  Phase 3 (L1383). As built, a student whose approach ended may stop (D-063), and nothing
  replaces it. A day-long S9 would therefore leave both students idle after their first
  approaches.
- **Options.**
  - (a) Bring `write_handoff` and the automatic replace forward into Phase 1.
  - (b) Phase 1 students keep their session across approaches, and the Stop gate holds them
    to start a new approach.
  - (c) One approach per student; the test ends there.
- **Trade-offs.** (a) costs about a day of coding (`Control.replace` exists), and Phase 1
  then tests your real rule. (b) tests a flow the lab will not use. (c) is cheapest, but
  makes S9 mostly idle.
- **Recommendation:** (a).
- **Meanwhile:** C2 builds (a), and D's role pack states the handoff rule (`role_pack.md`
  item 2).

### Q-BUDGET-2. When a hidden seed is rerun, should the agents' budget counters move?

- **Why it is asked.** A rerun of a failed hidden seed is charged to the problem pool. A
  student watching `lab_state` sees the pool rise, which tells it that a hidden run failed
  (wp14_part2, review: "the owner should choose").
- **Options.**
  - (a) Agents see each candidate charged at its reserved size only, which never changes.
    The lab-side counters still charge the rerun.
  - (b) Reruns are left out of every agent-visible counter.
  - (c) Accept the signal.
- **Trade-offs.** (a) and (b) hide the signal. With either, the pool that agents see can be
  slightly lower than the true spend. (c) leaks one bit per failed hidden seed.
- **Recommendation:** (a). It uses the rule that agents see hidden runs only at their
  reserved size (spec Sec. 2.5, "Who pays").
- **Meanwhile:** A builds (a).

**Owner actions already asked (not new questions):** the Claude token of the new account
(Q-SEC-1); the Slack webhook in `private/test-lab/secrets/slack_webhook` and your address in
the site file's `mail.owner` (Q-PLAN-5 (3), `github/todo.md`); and a yes to the supervised
S12/S13 session, then to S2 and S9.

## 8. Revision 1, after the adversarial check of 15 Dec 2026

The check (`research/2026-12-15_adversarial_check.md`, Section 4) found the points below. They
change the gap list and the tracks; where this section and an earlier one disagree, this one
holds.

**New or changed gaps.**

| Id | Change | Track |
| --- | --- | --- |
| G1 | The layout of hidden runs is decided by a short prototype first (Q-TEST-2): one run per seed looping over the cases, or one run per (case, seed) packed in turn into one job per arm. Whichever is chosen, the quote, the budget check, the reservation and the charge must scale with `cases x steps`, not only the walltime (`trial_tools.py:338-356`, `submission.py:419-439`), and the record that holds the case must be named, because the evaluator reads the case from `overrides`. A hidden job must fit the debug QOS's 30 minutes | A |
| G39 | **Setting the test thresholds while the lab runs.** The test lab starts with `delta: null`, `nominate_candidate` refuses then, and `reload_config` accepts only `agents`, `lab_manager` and `usage` (`lab_manager.py:725-731`). Add the test-settings keys to what `reload` may change, have `Submission` and the tools read them again, and refuse the form while a candidate has no verdict (Q-TEST-3 (a)) | C1 (reload), B (form) |
| G40 | **A placeholder token file for the token-free rehearsal.** `serve` refuses to start without a token file (`lab_manager.py:499`). The rehearsal uses a file holding a value that is no token, and a test shows scripted agents never start a real `claude` | D |
| G41 | **Cold-start leftovers:** remove the_lab.api's lifecycle lock (`lab_manager.py:535`) and scorer or reader children that outlived a killed `serve` (`lab_manager.py:610`, `rread.py`) | A (with G6) |
| G42 | **`relay.sent`** joins a delivery table | B |
| G43 | **Hidden batches have their own ids (`HB-`) and their events are marked hidden** (built on `build/adversarial-check`); Track A's candidate events must carry `hidden` too | A |
| G29 | Moves from C2 to C1: the cast cannot be created before the stand-in's role exists (`sessions.py:284-292`) | C1 |
| G20 | `recover_notebook`'s caller is built on `build/adversarial-check`; the rest of G20 stays | C1 |

**One owner per shared file.** The first plan left these without an owner. Other tracks send
their small changes to the owner as a described patch in their report, and the lead applies
them at the merge.

| File | Owner |
| --- | --- |
| `lab_manager.py` | C (A and B each add the one call or subcommand named in Section 5, through the lead) |
| `records.py`, `lab_view.py`, `lab_tools.py` | C; A's and B's additions go through the lead |
| `sessions.py`, `agent.py` | C |
| `selfcheck.py` | D |
| `tests/fakes/*`, `tests/helpers.py` | each track adds only new functions; the lead merges |
| Decision log and spec revision rows | the lead only; tracks report text, they do not edit these |

**Agents and jobs.** At most 3 build agents at once, so round 1 is A, B and C1 with no fourth
helper. During the dress rehearsal no other agent may hold a Slurm job, because the rehearsal can
use all 4.

**Site checks added** (the check's Section 5): S1 `/tmp` and `/dev/shm` in a trial step, S2 what
`nproc` counts, S4 four steps at the computed memory (these three ran on 15 Dec 2026, see
`sites/perlmutter.qmd` Section 6); S3 the time limit and S8 hidden jobs on the visible server's
routes (Track A's site test); S5 a part-node job's memory (job J4); S6 the scorer's limits from the
session that runs `serve`, and S7 a job cancelled while pending (the rehearsal).

**Assumptions checked.** Claude Code's command-line reference lists `claude -r "<session>"
"query"` as an interactive form (<https://code.claude.com/docs/en/cli-reference>, read 15 Dec
2026); it does not say in words that the query starts a turn, so S12 still confirms it. The lab
resumes by id and must not switch to `--continue`, which skips sessions whose first prompt was
`/loop`. The token-needing half of the wall proofs gains one check: a session cannot print or send
out its own token.

## Confidence

- **Sure** (read in the code on 15 Dec 2026, with the file and line given):
  - The HOOK and EXTENSION points listed above.
  - That `serve` runs no pinger, digest or console, and creates no agent.
  - That the `claude` command has no prompt.
  - That `roles/` and `hooks/status_line` do not exist.
  - That `private/test-lab/` has no `lab.yaml`, `evaluator/` or `hidden/` folder.
  - That the nomination copies the whole case folder while the test lab's evaluator scores
    one case per run.
- **Fairly sure:**
  - That G22's folders and repositories are created nowhere outside the tests. I read
    `write_lab_files`, `configure_servers`, `Sessions.create` and the test helpers, not
    every module.
  - That `claude --resume <id> "<prompt>"` starts a turn in interactive mode. This is from
    my memory of Claude Code's CLI reference and is not checked here; S12 must confirm it.
- **My reasoning, not from the sources:**
  - G1's choice of one run per seed that covers every case.
  - The token split of the wall proofs.
  - The proposed placements (cast creation in `serve`, `console_key` made by `start`, the
    project repository's location).
  - The job lengths, which are scaled from WP6's measured 123 s and about 200 s per trial.
  - The turn counts in Q-WAKE-1.
- **Unsure:** whether one Sonnet agent can finish Track B (the largest) in one pass; and
  whether S13 will make `probe_session` the reading, which G28 builds ahead of S13.

## Connections

- `build_order.md` rows 9g, 13 and 11; this plan replaces their "Delivers" detail for
  Phase 1.
- `wp9b_part2.md` and `wp14_part2.md`: the items marked "yes" above close their Phase 1
  parts.
- `usage_reading.md` and Q-SEC-1 settle G27 and G28 once S13 has run.
