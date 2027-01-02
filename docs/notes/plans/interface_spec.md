---
kind: plan
area: interfaces
status: draft
opened: 2026-12-13
---

# Interface specification (Phase 0 deliverable)

## Summary

This document fixes the names, types, units, defaults, writers and readers of every
interface the lab's code will share: the directory layout and container mounts, the two
configuration files (a site file and `lab.yaml`), every record format, the trial states,
the lab tools agents call, the proxy's rules, the approval mechanism, the notification
events, and how lab files reach disk. It is the document the build plan asks for at
Plan L1265, and it settles the "known open details" of Plan L1361 as proposals.

**Scope (D-018).** The specification is split as the build order splits it
(`docs/notes/plans/build_order.md`, rows 2a and 2b). Each section's heading says which part
it belongs to. **WP2a** sections are complete and are what WP4 to WP9 build on now. **WP2b**
sections (notebook records, digest, meetings, approval marks, alerts, the console and its
rendering rule, originator values, events and pings, what `lab_state` and the hooks return,
the known open details, and the build-effort method) are complete for review after
revision 3; what stays open is listed in Section 12. They must fit the built proxy
(`docs/design/proxy.qmd`, D-025): lab-managed threads are read-only to agents, the lab's
tools and hooks are reached at `/lab/v1/*`, refusals reach `serve` through the proxy's
`on_refusal(agent, rule, detail)` callback, once per refusal (D-030), lab ids are rewritten to the_lab.api ids, and the_lab.api's
leaderboard is denied, so the lab's own `leaderboard` tool must exist before agents run.

**Revision 1** answers the adversarial review
(`docs/notes/research/2026-12-13_review_interface_spec.md`, findings F1 to F19) under the
lead's rulings. The changelog at the end maps each finding to the section that changed and
lists what was not adopted. **Revision 2** answers the second review
(`docs/notes/research/2026-12-13_review_interface_spec_rev1.md`, findings H1 to H4, M1 to M7
and L1 to L3) under the lead's second set of rulings; its changelog follows the first.
**Revision 3** answers the review of the WP2b sections
(`docs/notes/research/2026-12-13_review_interface_spec_wp2b.md`, findings W1 to W34) under
the lead's third set of rulings. **Revision 4** answers the second-pass review of revision 3
(`docs/notes/research/2026-12-13_review_interface_spec_rev3.md`, findings R3-1 to R3-28)
under the lead's fourth set of rulings. **Revision 5** folds in what packages 3b-1, 5, 8, 9a
and 10 (part 1) built and decided (D-026 to D-030, the "departures" sections of
`docs/design/agent_image.qmd`, `trials.qmd`, `scorer.qmd`, `sessions.qmd` and
`records.qmd`, and the issues those packages filed), under the lead agent's rulings of
13 Dec 2026, so that the document again describes the lab as built and decided. **Revision 6**
(22 Dec 2026, package P0 of the Phase 2 build plan, `docs/notes/plans/phase2.md`) settles every
point that plan's Section 2 leaves "Open", puts the owner's answers to Q-TRUST-1 to Q-TRUST-7
(`docs/notes/questions/answered.md`, 22 Dec 2026) in force, and gathers the Phase 2 mechanisms
in the new Section 5.5. Where the plan proposed a rule of its own (marked *mine* there), the
rule is adopted unless the changelog of revision 6 gives a reason; the planning agent's own
rulings are D-119 to D-126. "phase2 Sec. n" cites that plan. The **review response of revision 6**
answers the adversarial review of revision 6 (findings 1 to 21, 22 Dec 2026) under the lead agent's
rulings of the same day, which the decision entries D-119 to D-126 now carry and D-127 adds to; its
changelog follows revision 6's. Their changelogs are last.

Decisions D-001 to D-030 and, for revision 6, D-119 to D-127 (`docs/notes/decisions/log.md`) bind this document. Where an open
question in `docs/notes/questions/open.md` decides a rule, the question's recommendation is
followed and the rule is marked **provisional (Q-id)**. Where a consistency-pass item
(`docs/notes/research/2026-12-13_plan_consistency_pass.md`, "C-nn") touches a rule, it is
adopted unless Section 11 says otherwise.

Two facts from the decision log shape WP2a: the_lab.api's job callbacks are removed, so
job state comes from the aggregate scheduler query and per-trial state from files the job
script writes (D-021); and the test problem is split into public code in
`examples/poisson1d/` and private material in `private/test-lab/` (D-019).

Eight choices shape everything else and are listed first for review at the end
("Decisions to review first"):

1. One lab-side process is the single writer of lab files, guarded by a lock record on home.
2. Every lab-side read of a file an agent or a trial could have written follows one rule,
   **R-READ** (Section 9). An agent's commits reach the lab only as a bundle file written
   by a throwaway container that mounts nothing the lab trusts.
3. No path of the private repository is bind-mounted into any container; the lab copies the
   minimum each run needs into that run's folder (an amendment of D-013 for the owner).
4. Two the_lab.api servers per lab instance: one agents can reach, one for hidden runs.
5. One trial state machine with no Slurm requeue; retries are new trials; the patched
   the_lab.api settles uncertain submissions and runs every Slurm command, under one
   file-based rate limit.
6. Every number that leaves lab state toward an agent passes one filter, **R-VIEW**
   (Section 3.4): hidden runs show only a verdict and a rounded overall score, released
   at fixed times, and hidden-run ids are never shown. Revision 5 extends it to every view
   of a hidden run's logs and outputs (Section 3.4; D-028).
7. Approvals are decision-log entries bound to the hash of the action they unlock, which
   `serve` recomputes before it acts; a professor's mark is bound the same way to the
   version of the record it judges.
8. Agent-written text reaches a human only through one rendering rule, **R-SHOW**
   (Section 7): escaped, no raw HTML, no scripts, links as text, no remote images, and no
   control characters in terminals, Slack or email.

**Labels.** **Proposed** marks a rule invented here. **Provisional (Q-id)** marks a rule
that follows an open question's recommendation. Plan text is cited as `Plan L<line>`
(`resources/build_plan.md`). Facts about the_lab.api cite `file:line` under
`the_lab/` at commit `3641d23`; "audit §n" is `docs/notes/research/2026-12-13_the_lab_api_audit.md`.
"SP-cli" is `docs/notes/research/2026-12-13_spike_claude_cli.md`.

## 0. Conventions [WP2a]

| Item | Rule |
| --- | --- |
| Time | All timestamps are UTC, ISO 8601 with seconds and `Z` (`2026-12-13T05:00:00Z`). Durations in settings carry their unit in the key name (`_minutes`, `_hours`, `_days`). **Proposed** |
| Compute unit | Node-hours as the site charges them (Plan L918). Never converted between sites. See Section 2.5 |
| Ids | `<prefix>-<zero-padded integer>`, allocated by the single lab writer as 1 + the largest existing id of that kind. Prefixes in Section 3.2. Hidden-server runs have their own lab-internal sequences, `H-` for a candidate's full-evaluation and locked-test runs and `L-` for planted and known-answer runs, and from Phase 2 `HW-` for a patched evaluator's scoring of a hidden run (Section 5.5.7); no agent ever sees any of them (Section 3.4). From Phase 2, `PR-<n>` names a GitHub pull request by GitHub's own number n, neither padded nor allocated by the lab, and a refinement's candidate is `C-<P>-R<k>` (Section 5.5.4). Every digit in an id, a time or an agent id is an ASCII digit `[0-9]`; `\d` is never used, because it also accepts other scripts' digits (`docs/design/records.qmd` Section 6; D-030). Allocating an id and writing its record are not yet one step: `serve` must hold one lock across both (`issues/record_id_allocation_race.md`, for the wiring commit of package 10). **Proposed** |
| Agent ids | `postdoc`; `student<slot>-g<generation>` (slot 1 to 8; a fresh student on the same slot gets the next generation, Plan L757); `skeptic-<target id>`, where the target is a report, a finding or, from revision 6, a gap-flagged candidate (`skeptic-C-P-001-01`, or `skeptic-C-P-001-R1` for a refinement's candidate; Section 5.5.2; D-120); `reviewer-<RV id>`; `investigator-<IV id>`; from Phase 3 `skeptic-<M id>-r<round>` for a meeting's critique (D-226); `standin` (test labs only). An `RV` or `IV` id is allocated when its assignment is made, over the notebook's records and the assignment files of Section 5.5.1 together, under the same lock (revision 6). **Proposed** |
| Text encoding | UTF-8, LF line ends. Markdown records use YAML frontmatter between `---` lines |
| Paths in configuration | Absolute. No `~`, no environment variable and no other expansion. **Proposed** |
| Paths in records | Relative to the root they belong to (notebook, library, scratch), never absolute, so a lab can move to another node or user (checklist B2 "Avoid") |

## 1. Processes, layout and mounts [WP2a]

### 1.1 Processes on the login node

| Process | Runs as | Listens on | Notes |
| --- | --- | --- | --- |
| `autoresearch serve` (lab manager, proxy, lab tools, console, pinger, digest builder) | The owner, outside every container, in the lab's tmux session, launched by `autoresearch start` (Section 7) | One Unix socket per agent, the console socket, the control socket; in test labs also the stand-in's console and relay sockets (Section 7) | **Proposed:** one asyncio process, so it is the only writer of every lab file and needs no lock on lab files. The Slurm rate limiter's file lock belongs to the two servers (Section 4.2). A lock record on home stops a second copy on any node (Section 9). No language model inside it (Plan L1356) |
| the_lab.api server, "visible" | Owner, outside containers | `<sockets>/thelab.sock` via `<paths.the_lab_python> -m uvicorn the_lab.app:app --uds` (audit §3; SP-uds confirms; built by package 9a, `docs/design/sessions.qmd` Section 5) | Holds agents' trials, ideas, threads. Reached by agents only through the proxy. Both servers are started by `serve` at cold-start step 6 and die with it (`prctl(PR_SET_PDEATHSIG, SIGTERM)`), so a killed `serve` leaves no server (D-029) |
| the_lab.api server, "hidden" | Owner, outside containers | `<sockets>/thelab-hidden.sock` | **Proposed.** Holds every lab-launched run whose details agents must not see: full evaluation, locked test, and runs of the private known-answer and planted methods (D-019). Never proxied. Reason: the_lab.api's list, compare, orient and chart routes would otherwise return hidden runs' metrics and logs to agents, and filtering about 30 read routes is fragile. One server per repository (`private_app.py:64-74`), so it has its own lab-owned clone. **Cost:** a second server process (its memory is measured in S5), a second clone and bare repository, a second poller in the Slurm budget (Section 4.2), one more fetch per candidate, and a second re-attach at cold start. Agents register only on the visible server |
| Agent containers | podman-hpc, one per agent session (Plan L611) | Nothing | Started by `serve` with `env -i` and the site's flags (D-009). Each runs as the command of its own tmux session on the lab's tmux server (WP2b, review W6), which gives Claude Code its terminal and lets `attach postdoc` reach the postdoc's pane. **Names** (ruling of the lead agent, 13 Dec 2026; the former issue `container_names_can_collide_between_labs`, since fixed (decision log)): the container and its tmux session share one name, `<lab>--<agent id>`. Agent ids contain only single hyphens, every part after the lab name starts with a letter, and lab instance names may not contain `--` (Section 2.3), so no two pairs of a lab name and a suffix give one name, and two labs of one owner on one node can never give one container name; podman's container names are shared by all of one user's containers on a node, and with a single `-` lab `x`'s fetch container for its postdoc (`x-fetch-postdoc`) and lab `x-fetch`'s postdoc (`x-fetch-postdoc`) got the same name (revision 5 review, R5-8; the issue's example `skeptic-postdoc` is not an agent id under Section 0). The same rule holds for **every** lab-prefixed container or tmux name: `<lab>--serve`, `<lab>--scorer-<id>`, `<lab>--fetch-<agent id>` and any later one, so one rule proves all of them unique (ruling of the lead agent, 13 Dec 2026, on revision 5's first question). Packages 9a (`sessions.py`, `lab_manager.py`) and 8 (`scoring.py`, the scorer's name) built a single `-`; package 9c changes every name. Every tmux target is exact (`=<name>`, measured: `test-lab-student1-g1` also reached `test-lab-student1-g10`; D-029). Each session runs with `remain-on-exit on`, and `serve` finds exited containers by polling `tmux list-panes -t =<session> -F '#{pane_dead} #{pane_dead_status}'` on its watchdog cycle (tmux, not `serve`, is the container's parent; review R3-13) |
| Trial and hidden-run containers | podman-hpc inside Slurm job steps on compute nodes | Nothing | `--network=none` (D-009) |
| Scorer and fetch containers | podman-hpc on the login node, started by `serve`, named `<lab>--scorer-<id>` and `<lab>--fetch-<agent id>` (names as in "Agent containers") | Nothing | `--network=none`. Two separate limits: one scorer at a time, and one fetch at a time, so a long scoring run never delays `submit_trial`. The scorer takes visible trials first, and among them a problem's `noise` runs last (D-205), then what-if units, then hidden runs. The scorer runs here, not in a Slurm job, in the trial's own image (Section 4.1, "Scorer"; D-028) |
| tmux | Owner | `<sockets>/tmux.sock` (`tmux -S`) | tmux only, never screen (C-54). Sessions: `<lab>--serve` and one `<lab>--<agent id>` per agent (names above). Whether a client is attached to `<lab>--postdoc` is how the lab knows the professor is present (Section 3.2). `start` first removes a `<lab>--serve` session whose pane is dead, which a killed `serve` leaves behind under `remain-on-exit` (D-029) |

If `uvicorn --uds` fails in SP-uds or S11, the fallback is TCP on `127.0.0.1` with the
admin login, which P5 (Plan L1214) shows is reachable by other users on the node. That
fallback needs the owner's approval before use.

### 1.2 Directory layout

`~` is the owner's home. `<pa>` is `~/projects/autoresearch` (home, not purged). `<sa>` is
`$SCRATCH/projects/autoresearch` (purged after inactivity). `<lab>` is the lab instance id
(`lab.instance`). All folders are created with mode `0700` by `serve`. **Proposed** except
where cited.

| Path | Filesystem | Holds | Written by | Read by |
| --- | --- | --- | --- | --- |
| `<pa>/autoresearch/` | home | Public repository: code, role pack, record templates, managed-settings template, lab hook scripts, the trial launcher, the trusted preamble | Developers | `serve` at start; some files are mounted read-only into containers (Section 1.3) |
| `<pa>/private/<lab>/` | home | Private git repository (D-013): `lab.yaml`, `acceptance/` (the acceptance rule's text, never run by the lab; the ranking is a `lab.yaml` setting, Section 2.3), `evaluator/` (full-evaluation scoring code), `hidden/` (selection and locked cases with references, hidden parameter ranges, or hash manifests of large files, Plan L1033), `methods/` (private known-answer and planted methods, D-019). For the test lab this is `private/test-lab/` | Owner. For the test lab the stand-in sets only the `lab.yaml` settings of its forms (Section 7); it never writes or reads `hidden/`, `evaluator/` or `methods/`, which an independent agent set at the owner's request (Q-TEST-1 (b), D-161) | `serve` only. No container mounts any path in it; `serve` copies the minimum a run needs into that run's folder (Section 1.3) |
| `<pa>/private/<lab>/secrets/` | home | `console_password.scrypt`, `console_key`, `thelab_admin` (the admin login of both the_lab.api servers: one line `user:password`), `slack_webhook`, `heartbeat_url` (optional: a Healthchecks.io check's ping address; `Control.heartbeat` sends one GET a minute to it and never logs it; D-160), `github_token` (Phase 2); in test labs also `standin_console_password.scrypt` (Section 7) and, from Phase 2, `github_merge_token`, the merge-capable token of the stand-in's merge button, which no real lab holds (owner, Q-TRUST-2 (a); Section 5.5.6). Git-ignored, mode `0700` (C-41) | Owner | `serve` only |
| `<pa>/private/secrets/claude_token` | home | The Claude token made with `claude setup-token`, mode 600, shared by the owner's lab instances (provisional, Q-SEC-1) | Owner | `serve` only |
| `<pa>/private/<lab>/state/` | home | Lab state: `serve.lock`, `events.jsonl`, `runs/`, `approvals/`, `sealed/`, `agents/` (resume records, proxy tokens), `lab_manager_api_id` (the_lab.api id of the `lab_manager` identity, the one place it is kept, Section 6; D-029), `candidates/`, `proxy/requests.jsonl`, `pings_sent.json`, `professor_thread.json` (the id of the professor's message thread with the postdoc, the one place it is kept, Section 6); from Phase 2 also `agents/<checker id>/assignment.json` (Section 5.5.1), `patches/<sha256>.diff` (evaluator patches filed with a fault report), `what_if/WI-<n>/` and `what_if/HW-<n>/` (the score records of a patched evaluator on working cases and on one hidden run, never in `runs/`), and `outputs/<H-id>/` (a copy of each hidden run's declared output files, made when it is scored, for later re-scoring; never mounted; Section 5.5.7). Git-ignored. No presence flag file is kept (Section 3.2) | `serve` only | `serve` |
| `paths.backup_dir` (owner, Q-ENV-7: `<CFS project folder>/khegazy/<project>/backups`) | CFS, not purged | Nightly dated copies of `.the_lab/` (both servers) and `state/`, used only by `autoresearch restore` (C-20). Its parent folders are resolved once when `lab.yaml` is loaded (the backup folder itself must not be a link); the folder that holds it must be the owner's and not group- or world-writable, unless it has the sticky bit and belongs to the owner or root; a restore stages every file and checks its SHA-256 against the manifest before anything in the lab changes (D-163). Git-ignored | `serve` | Restore command |
| `<pa>/private/<lab>/login_node.txt` | home | The login node this lab started on, with the SSH commands for a shell and the console; rewritten at each `start`, mode 600 (owner, C-55). Git-ignored | `start` | Owner |
| `<pa>/private/sites/<site>.yaml` | home | Site file (Section 2.2), shared by every instance at the site (C-37). Its own small git repository: the folder that holds it must be the top folder of that repository, as each instance's private folder must be, because `lab_git` never looks for a repository above the folder it is given (D-286) | Owner | `serve` |
| `<pa>/notebooks/<lab>/` | home | Lab notebook git repository, one per instance (C-53): every markdown record of Section 3, `decisions.jsonl` | `serve` only (Plan L561) | Agents (read-only mount), console, owner |
| `<pa>/library/` | home | Library git repository, shared by all projects: `references.bib`, `evidence/` | `serve` (library tools) | Agents (read-only mount) |
| `<sa>/podman/` | scratch | podman-hpc squashed images. Every podman-hpc call runs with `SCRATCH=<sa>/podman` (D-009) | podman-hpc | podman-hpc |
| `<sa>/labs/<lab>/project/` | scratch | Lab-owned clone of the project repository; `THE_LAB_REPO` of the visible server; holds `.the_lab/`. Never mounted into any container | the_lab.api; `serve` (hardened git, Section 5.3) | Visible server, `serve` |
| `<sa>/labs/<lab>/project-hidden/` | scratch | Same, for the hidden server. Gets commits only from `project/` | Hidden server, `serve` | Hidden server |
| `<sa>/labs/<lab>/mirror.git` | scratch | Bare repository holding `main` and every approach branch that passed gate 3; from Phase 2 also `pending`, the branch of capabilities awaiting the owner's merge (Plan L68). `serve` pushes named refs only (gate 3.5). Agents fetch from it (Section 5.4) | `serve` | Agents (read-only mount) |
| `<sa>/labs/<lab>/bare/{visible,hidden}.git` | scratch | the_lab.api `git_repo_path` per server (default under `$HOME`, `executors/slurm.py:169-171`; not namespaced by instance, `:313-320`) | the_lab.api | the_lab.api |
| `<sa>/labs/<lab>/jobs/{visible,hidden}/` | scratch | the_lab.api `remote_base`. Job folder `<remote_base>/<instance id>/<label>/` with checkout `worktree/` (`executors/slurm.py:305-311`, `:836-838`). Never mounted into any container, because `wrapper.sh` holds the job token (Plan L616) | the_lab.api, job script | `serve` |
| `<sa>/labs/<lab>/trials/<T-, H- or L-id>/` | scratch | One folder per trial (Section 4.1): `inputs.json`, staged copies, `started`, `exit`, `cancel`, logs, `out/`, `score/`. The parent folder `trials/` is also the job script's working folder | `serve`; job script; trial container (own `out/` only); scorer (own `score/result/` only) | `serve` under R-READ |
| `<sa>/labs/<lab>/fetch/<agent id>/` | scratch | Empty folder made by `serve` for one fetch; the fetch container writes one bundle into it; removed after the fetch | `serve`; fetch container | `serve` under R-READ |
| `<sa>/labs/<lab>/claude-code/` | scratch | `managed-settings.json` and an empty `managed-settings.d/`, generated by `serve` at every start from the public template (Section 1.4) | `serve` | Agent containers (read-only mount at `/etc/claude-code`) |
| `<sa>/labs/<lab>/agents/<agent id>/clone/` | scratch | The agent's own clone (Plan L612), origin = `mirror.git` | Agent | Fetch container only (gate 3); never read by git on the host |
| `<sa>/labs/<lab>/agents/<agent id>/home/` | scratch | The agent's `$HOME` in its container: `.claude/` (session files, needed for resume), `.lab/usage.json` (status-line reading) | Agent | `serve` under R-READ (usage reading, untrusted, Plan L849) |
| `<sa>/labs/<lab>/standin/` | scratch | Test labs only (provisional, Q-PLAN-3): `inbox/` (one JSON file per ping to the professor audience, Section 8) and `home/` (the stand-in's `$HOME`). Removed at graduation | `serve` (`inbox/`); stand-in (`home/`) | Stand-in (`inbox/` read-only) |
| `<sockets>` = `/tmp/ar-<16 hex>/` | node-local tmpfs | `thelab.sock`, `thelab-hidden.sock`, `console.sock` (web console), `control.sock` (command-line clients, never forwarded, Section 7), `tmux.sock`, `slurm_rate.log` (the servers' Slurm rate limiter, Section 4.2), `env/` (transient container env files), `agents/<agent id>/proxy.sock`, `standin/` (test labs: the stand-in's console and relay sockets) | `serve`, servers, tmux | Owner over SSH forwarding (`console.sock` only); each agent its own socket folder only; the stand-in `standin/` only |

**Secret files** (ruling of the lead agent, 13 Dec 2026; D-029). Every secret file the lab
reads must pass `agent.check_private` (`autoresearch/agent.py`): checked with `lstat`, it
must be a regular file (not a link) owned by the owner, with no permission bit for group or
others (mode 600 or stricter); a folder an env file is made in must be a folder of the owner
with no such bit (mode 700 or stricter). This covers the Claude token, the
admin login, the env files, and every file of `secrets/` above (the console password and
key, the Slack webhook, the GitHub token and the stand-in's password, as their packages
read them). If the admin login fails, `serve` refuses to start, naming the file. As built
(package 9a), the Claude token and the env files are checked at each agent start instead:
a failure stops that agent's start, which is logged, and `serve` goes on (revision 5
review, R5-3). The admin login
`secrets/thelab_admin` is one line `user:password`; any other content also stops the start
(`docs/design/sessions.qmd` Section 9).

**Sockets folder** (**Proposed**, review F3). `/tmp` on a login node is shared by every
user, so a predictable folder name can be created first by someone else.

1. **Name.** `/tmp/ar-<16 hex>`, the hex part from `secrets.token_hex(8)`. The path is
   recorded in `state/serve.lock` (Section 9).
2. **Creation.** `os.mkdir(path, 0o700)`, never `mkdir -p`; if the name exists, draw a new
   one.
3. **Reuse at a restart on the same node.** The recorded folder is reused only if `lstat`
   shows a real folder (not a link) owned by the owner's uid with mode exactly `0700`.
   Otherwise `serve` refuses to start and names the folder.
4. **Length.** A Unix socket path holds at most 107 bytes plus the terminating zero
   (`sun_path`, 108 bytes on Linux). `serve` checks its longest socket path at start; the
   longest planned one, `/tmp/ar-<16 hex>/agents/investigator-IV-001/proxy.sock`, is 62
   bytes.

The folder is node-local, because the lab runs on the one login node where `autoresearch start`
ran (C-55; that node is written to `<pa>/private/<lab>/login_node.txt`), Unix sockets on
shared filesystems are not tested here, and a cold start on another node recreates every
socket. Containers have their own `/tmp`, so host `/tmp` is unseen
(`docs/sites/perlmutter.qmd` §3, measured).

### 1.3 Container mounts

Every podman-hpc call runs from `env -i` with only `PATH=/usr/bin:/bin` and `HOME` and
`SCRATCH` both set to the site file's `containers.podman_scratch` (`trial.podman_env`, on login and
compute nodes alike, with `USER`, because podman-hpc needs it where `os.getlogin()` fails), every container gets only the
variables listed, and only the mounts listed (D-009; podman-hpc otherwise mounts home or
scratch from environment variables, `docs/sites/perlmutter.qmd` §3). The podman call's
`HOME` is the lab's podman folder, not `/tmp`, so podman-hpc's own state stays out of the
shared `/tmp`; this replaces the site key `containers.base_env` (`docs/design/agent_image.qmd`
Section 7; `trials.qmd` Section 3).

**Rule for private material (amends D-013; needs the owner's approval).** D-013 says the
private repository is "mounted into no container". It stays that way: no path under
`<pa>/private` is bind-mounted into any container. A run that needs private material gets a
copy of the minimum it needs, made by `serve` into that run's own folder under
`<sa>/labs/<lab>/trials/<id>/` just before the run, and removed after it. Approved by the owner, 14 Dec (Q-SPEC-1: "Copy, don't mount"). **Agents cannot read what is in any job** (owner, 14 Dec): no job folder, trial folder or `jobs/` path is mounted into an agent container, and agent containers hold no Slurm client and no munge socket, so they cannot query Slurm; a site test checks that `squeue` fails inside an agent container. Secrets reach
containers only through podman's `--env-file` (read on the host, so not a mount and not on
the command line). Copies are never made for a container that runs an agent's commit,
except the hidden cases' **inputs** (never references) that a full evaluation exists to
run on (Plan L238). **Proposed**; recorded as a decision once the owner approves.

| Container | Mount (host → container) | Mode | Environment and flags |
| --- | --- | --- | --- |
| Agent (student, postdoc) | `agents/<id>/clone` → `/work` | rw | `--env-file <sockets>/env/<id>.env` holding `CLAUDE_CODE_OAUTH_TOKEN` (SP-cli) and `THE_LAB_PASSWORD` (the proxy token; the bridge and CLI send user and password as Basic auth, audit §4 item 4). `serve` writes the file with mode 600 just before `podman-hpc run` and deletes it once the container runs. Also `HOME=/home/agent`, `THE_LAB_API_URL=http://127.0.0.1:8000`, `THE_LAB_USER=<agent id>`, and `MCP_TIMEOUT=180000` (`agent.MCP_TIMEOUT_MS`: Claude Code waits 3 minutes, not its default 30 s, for the lab's tool servers to start; D-112). No secret is passed with `-e`, because the podman-hpc command line is visible in `ps` (build order WP3b-1). Rotating either token needs a container restart. Plan L625: treat the Claude token as uploadable |
| | `agents/<id>/home` → `/home/agent` | rw | |
| | `<sockets>/agents/<id>/` → `/run/lab/sock/` | ro | Measured on Perlmutter on 2026-12-13 (site test, updated): `connect()` works through a read-only mount and writes fail with `EROFS`, so an agent cannot fill the node's memory-backed `/tmp` |
| | `<sa>/labs/<lab>/claude-code/` → `/etc/claude-code/` (the whole folder: `managed-settings.json` and the empty `managed-settings.d/`) | ro | Plan L602; SP-cli found both names under `/etc/claude-code` in Claude Code 2.1.336 |
| | `paths.hooks_dir` (default `<pa>/autoresearch/hooks`) → `/opt/lab/hooks/` | ro | Lab hooks and the status-line script |
| | `<paths.role_dir>/<role>.md` (default folder `<pa>/autoresearch/roles`) → `/opt/lab/role.md` | ro | `--append-system-prompt-file` (SP-cli) |
| | ~~`<pa>/autoresearch/<mcp file>` → `/opt/lab/mcp.json`~~ | | Not mounted (WP3b-1): the MCP configuration is inline in the Claude command (Section 1.4) |
| | NERSC guard hook script → its original absolute path | ro | Perlmutter only (C-21) |
| | `<pa>/notebooks/<lab>` → `/lab/notebook` | ro | **Proposed** |
| | `<pa>/library` → `/lab/library` | ro | **Proposed** |
| | `mirror.git` → `/lab/mirror.git` | ro | **Proposed** |
| | public training data named by the problem statement → `/data` | ro | Only when a problem needs it (Plan L625) |
| Skeptic | As agent, but `/work` is a fresh clone at the audited commit (a report's approach-branch head at submission, a candidate's commit, or the newest commit of a finding's evidence trials; Section 5.5.1), and no `/data` unless the problem has public data | rw | Gets working-evaluation files and rounded full results only (C-26); no hidden mount of any kind (phase2 Sec. 4, item 2) |
| Reviewer | As agent; `/work` is a fresh clone on branch `review/<RV id>` at the head of the range | rw | |
| Investigator | As agent without a `/work` clone of agent code; no hidden material (C-26). Reaches saved outputs only through the what-if tool; reads the working evaluator's code from `/lab/mirror.git` (`git show main:<path>`) | — | A patched evaluator runs only in the scorer container, never in the investigator's (Section 5.5.7) |
| Stand-in professor (test labs) | `<pa>/notebooks/<lab>` → `/lab/notebook`; `<sockets>/standin/` → `/run/lab/standin/` (console socket, postdoc relay socket); `<sa>/labs/<lab>/standin/inbox` → `/lab/inbox`; `<sa>/labs/<lab>/standin/home` → `/home/agent` (rw) | ro, except the home | provisional (Q-PLAN-3). `connect()` works through the read-only socket mount (as for agents, M7). Env file holds `CLAUDE_CODE_OAUTH_TOKEN` and `STANDIN_CONSOLE_PASSWORD` (Section 7). No proxy socket, no clone and no MCP configuration: the stand-in reaches the lab only as the professor would (Plan L1290). Its launch is built by WP13, as its own function or a role flag in `autoresearch/agent.py`, which also extends `SECRET_NAMES` (`agent.py:71`) with its password (review R3-13) |
| Trial (any kind) | `jobs/.../<label>/worktree` → `/work` | ro | `HOME=/tmp`, `CUDA_VISIBLE_DEVICES`; `--network=none`; GPU flag from the site file; working folder `/work/<workdir>` (`inputs.json`); command `<entry[0]> /opt/lab/run_trial.py` (Section 4.1). After the site's flags, `TRIAL_LIMITS` (`autoresearch/trial.py`): podman's seccomp profile, `--cap-drop=all`, `no-new-privileges`, a read-only image with an 8 GiB `/tmp` and an 8 GiB `/dev/shm` (both `tmpfs`, charged to the step's memory), and `--ulimit=nproc=16384`, a process limit shared by the job's trials (`--pids-limit` is ignored inside a Slurm step; R5-42). The step itself has `srun --mem` (R5-38). Sizes are provisional. Site trial flags must hold `--network=none` and pass `trial.WEAKENING_FLAG`, shared with the agent launcher. podman-hpc's hook stays on, because `--gpu` needs it (measured), so the trial image is built by the lab from `containers/trial/Containerfile` and sets no `MOUNT_*`, `ENABLE_*`, `PODMANHPC_MODULES_DIR` or `LOG_PLUGIN` (D-027). Container name `<trial id>-<pid>` |
| | `trials/<id>/inputs.json` → `/run/lab/inputs.json` | ro | Written by `serve` (gate 2); no agent string reaches a shell script |
| | `<pa>/autoresearch/<launcher>` → `/opt/lab/run_trial.py` | ro | |
| | `trials/<id>/out` → `/out` | rw | The only writable path |
| | public data → `/data` | ro | When the template names data |
| | `trials/<H-id>/cases/` → `/cases` | ro | Kinds `full_eval`, `locked_test` and `planted` only: copies of the hidden case **inputs** the run needs (a planted run: its own case's only), never references |
| | `trials/<L-id>/methods/` → `/private`, on `PYTHONPATH` | ro | Kind `planted` only, which runs the problem's baseline commit and never an agent's commit (Section 3.4). Copies of the method files that run names, loaded by `_target_` (D-019) |
| Scorer | `trials/<id>/out` → `/in` | ro | `--network=none` (Plan L620-623), `--cap-drop=all`, `no-new-privileges` and the agent launcher's `CONTAINER_LIMITS` (seccomp profile, podman-hpc hook off, read-only image, 1 GiB `/tmp`, 64 MiB `/dev/shm`, 4 GiB, 512 processes); `HOME=/tmp`. **Image: the trial's own image** (`inputs.json` `image`), run as `<entry[0]> -I -B /opt/lab/scorer.py`, with the request on standard input (D-028). The scorer reads `/in` under R-READ |
| | `trials/<id>/score/eval/` → `/eval` | ro | Copy of the working evaluator at its pinned commit (`git archive` from the lab clone), or of `private/<lab>/evaluator` for hidden kinds. With a fault report's patch (Phase 2): the public evaluator exported at its pinned commit, the patch applied, and for a hidden run the private evaluator laid over it, in that order, all lab-side before the mount; `/in` is then a staged copy of the run's saved outputs (`state/outputs/<H-id>/` for a hidden run; Section 5.5.7) |
| | `trials/<id>/score/refs/` → `/refs` | ro | Hidden kinds only: copies of the references of the cases that run used |
| | `trials/<id>/score/result/` → `/result` | rw | The scorer writes one file; `serve` validates it and writes the score record (Section 3.4) |
| | `<pa>/autoresearch/autoresearch/scorer.py` → `/opt/lab/scorer.py` | ro | The scoring program (standard library and NumPy only), as built (`docs/design/scorer.qmd` Section 3) |
| Fetch (gate 3) | `agents/<id>/clone` → `/src` | ro | Agent image (no git-lfs installed), `--network=none`, `env -i` plus `HOME=/tmp`, `GIT_CONFIG_NOSYSTEM=1`, `GIT_CONFIG_GLOBAL=/dev/null`. Runs only `git bundle create` (Section 5.3, gate 3) |
| | `fetch/<agent id>/` (empty) → `/out` | rw | The only writable path; receives one bundle file |

Nothing else is mounted. In particular no container mounts any path under `<pa>/private`,
the lab's clones (`project/`, `project-hidden/`), a job folder, another agent's folders or
`trials/` folders, the the_lab.api sockets, or `<sockets>/tmux.sock`. Hidden runs' outputs
(`trials/<H- or L-id>/out`) are mounted only into their own scorer.

### 1.4 Agent image and Claude Code settings

C-21 asks the specification to answer each point; the answers are **Proposed** and are
proven by SP-agent and S12.

| Item | Value |
| --- | --- |
| Base | `python:3.12-slim` (used in the container-wall test, D-009), pinned by digest in `lab.yaml` `agents.image` |
| Contents | `git`, `socat` (the forwarder; SP-fwd checks that another container cannot reach it), Claude Code at the version pinned, with its checksum, in `containers/agent/Containerfile` (`ARG CLAUDE_VERSION`; SP-cli checked 2.1.336; pin it, because a version that does not know a managed key ignores it silently, SP-cli), Python 3.10 or later with the_lab.api at `3641d23` (the bridge needs 3.9 or later and `the-lab wait` needs the full package, audit §7), the lab's tool client `autoresearch-tools` (not in the image built by WP3b-1, because it does not exist yet; package 14 adds it, `docs/design/agent_image.qmd` Section 7), `/usr/bin/python3` (the full Debian `python3`; `python3-minimal` lacks `shlex`) for the NERSC hook, run isolated, and `lab-guard`, a read-only wrapper that makes that hook fail closed (WP3b-1, `docs/design/agent_image.qmd`). No token, key or lab path is baked in. The same image serves the fetch container |
| Per-agent Claude folder | `~/.claude` lives in the mounted agent home, so `claude --resume` finds the session after the container is recreated (SP-agent tests this) |
| Mounted, not baked | Managed settings, lab hooks, role file, MCP file, NERSC guard hook (Section 1.3), so one image serves every role and site |
| IPv4 | `/etc/gai.conf` prefers IPv4 (D-009) |
| Entrypoint | **Revised by WP3b-1:** no image entrypoint. The launcher's command is `sh -c 'socat TCP-LISTEN:8000,bind=127.0.0.1,fork,reuseaddr UNIX-CONNECT:/run/lab/sock/proxy.sock & ...; exec "$@"'` (audit §3: the bridge and CLI speak TCP only; the shell checks that `socat` survived its start), so the port and the path exist once, in `autoresearch/agent.py`. It then runs `claude --permission-mode=auto --model=<id> --effort=<level> --append-system-prompt-file=/opt/lab/role.md --mcp-config=<inline JSON> --strict-mcp-config --setting-sources=user`, plus `--session-id=<uuid>` for a new session or `--resume=<uuid> --system-prompt-snapshot=off` for a resumed one (flags from SP-cli; the `=` form is used, audit §1). A resumed session gets `--system-prompt-snapshot=off`, because otherwise it keeps the first system prompt until it compacts, so a changed role file would not reach it (SP-cli, "Not shown here"). Container flags added by WP3b-1: `--userns=keep-id:uid=1000,gid=1000` (the agent is the host user, so it opens the proxy's 0600 socket in a 0700 folder; the default user namespace is refused, measured), `--cap-drop=all`, `--security-opt=no-new-privileges`, `--init`; and by its review (`research/2026-12-13_review_wp3b1.md`): podman's seccomp profile (podman-hpc turns seccomp off), `--annotation=podman_hpc.hook_tool=false` (podman-hpc's hook mounts host folders named in the container's environment), `--read-only` with a 1 GiB `/tmp` and 64 MiB `/dev/shm`, `--memory=4g` and `--pids-limit=512` (provisional until S5). The env file holds only `CLAUDE_CODE_OAUTH_TOKEN` and `THE_LAB_PASSWORD` |
| MCP servers | **WP3b-1:** the configuration is inline in the command (names only `${THE_LAB_API_URL}`, `${THE_LAB_USER}` and `${THE_LAB_PASSWORD}`, expanded by Claude Code from the container's environment), not a mounted `/opt/lab/mcp.json`. `the_lab` (the_lab.api bridge, which builds its tools from the proxy's filtered `/openapi.json`, `lab_api_mcp.py:113-177`) and `lab` (**built, D-074:** `hooks/lab_mcp`, a link to the hook script `hooks/lab_hook`, run as `/usr/bin/python3 -I /opt/lab/hooks/lab_mcp` from the read-only hooks mount, so the image is not rebuilt; it builds its tools from `GET /lab/v1/tools`, so the image need not change when a tool changes; the package name `autoresearch-tools` is not used). Claude Code lists a tool of server `lab` as `mcp__lab__<name>`. Each `GET /lab/v1/tools` adds the agent to `Sessions.tools_listed`, which every start clears; `Control.wake` nudges an idle agent that is not in it, as if it had news, because a session whose tool servers did not start has no lab tools for the rest of its life (D-112). Only `lab` is checked; a failed `the_lab` bridge alone is not seen. `--strict-mcp-config` makes these the only MCP servers, so a `.mcp.json` in `/work` is ignored |

**Managed settings** (`/etc/claude-code/managed-settings.json`). The keys Plan L602
requires, plus the lab's hooks:

| Key | Value | Source |
| --- | --- | --- |
| `allowManagedHooksOnly` | `true` | Plan L602 |
| `allowManagedPermissionRulesOnly` | `true` | WP3b-1 review: the agent writes `~/.claude/settings.json`, which `--setting-sources=user` loads; only managed permission rules count |
| `permissions.disableBypassPermissionsMode` | `"disable"` | WP3b-1 review, same reason |
| `crossSessionInbound` | `"refuse"` | Plan L602 |
| `permissions.deny` | `["SendMessage", "ListAgents"]` | Plan L602 |
| `permissions.allow` | `mcp__lab__<name>` for each tool of `agent.LAB_READ_RECORD_TOOLS` (the tools that only read the lab or write the caller's own record or message) | D-193, Q-PERM-1 (c): a call matching an allow rule resolves without the auto-mode classifier (Claude Code docs, "Permission modes"); every other lab tool (`agent.LAB_ACT_TOOLS`), and Bash, stays reviewed |
| `hooks` | NERSC's site hook (C-21), run as `lab-guard 10 /usr/bin/python3 -I <hook>` with `"onFailure": "block"`, so that a crash, timeout or oversized call blocks (Claude Code alone lets those through; WP3b-1);  `PostToolUse`, `Stop` and `SessionStart` (sources `resume` and `compact`), each a command under `/opt/lab/hooks/` with `"timeout": 15`, so a hung hook holds an agent for 15 s instead of Claude Code's default 600 s (Section 5.4; review R3-26) | Plan L602; Section 5.4 |
| `statusLine` | Command `/opt/lab/hooks/status_line`, which writes `~/.lab/usage.json` | Plan L848 |
| `skipAutoPermissionPrompt` | `true` | D-074: drops the one-time auto-mode notice that blocks an unattended start; grants nothing (documented as "User or managed", settings reference) |

The agent's home also gets `~/.claude.json` (`write_first_run_state`, D-074): `hasCompletedOnboarding`, `hasSeenAutoDefaultNotice` and `projects["/work"].hasTrustDialogAccepted`, created once and never rewritten.

SP-cli found each key name in the 2.1.336 binary but did not test behaviour. The JSON shapes are fixed by WP3b-1 (`write_managed_settings` in `autoresearch/agent.py`); their behaviour is still SP-agent's to test.

**Project files arriving from peers' branches** (`.claude/`, `.mcp.json`, `CLAUDE.md`,
`CLAUDE.local.md`). Three layers keep them from taking effect:

1. `--setting-sources` excludes `project` and `local`. If SP-agent shows that an empty value
   is accepted, it also drops `user`, whose file lives in the agent-writable home.
2. `--strict-mcp-config` ignores `.mcp.json`; `allowManagedHooksOnly` ignores hooks from any
   other settings file.
3. Gate 3 refuses any fetched commit whose tree holds these paths at any depth (Section
   5.3), so they never reach `mirror.git`. This also
   covers `CLAUDE.md`, which `--setting-sources` may not govern.

**Running a peer's code** (residual risk, accepted for Phase 1; review M5). Code from a
peer's branch that an agent runs in its own container (a test, a `conftest.py`, a training
script) acts with that agent's proxy identity: the socket names the agent, so the proxy
cannot tell the difference. Mitigations: (1) the role prompt tells agents to read peers'
branches with `git show` and `git diff` and to run peer code only as trials, which have no
network and no socket; (2) the proxy logs every request per agent (Section 6), so an action
can be traced to the session that made it. S19 includes this attack. Listed in "Decisions to
review first".

**For SP-agent (WP3b-2) to verify**, in a real session in the container. WP3b-1 checked, without a
token (`tests/site/test_agent_image.py`): the image's Claude Code version; that `/etc/claude-code`,
`managed-settings.d`, the socket folder and the other read-only mounts refuse every write,
rename, delete, `chmod` and remount from inside (the user has no capability); that the token
reaches the container only through `--env-file` and is in no command line; the forwarder, with
the real `the-lab` CLI and a 0600 socket; IPv4 to Anthropic (TCP connect only). What is left:

1. The managed file is honoured from the read-only folder mount. If any other path that Claude
   Code reads with managed precedence is writable, the agent container gets `--read-only` with a
   tmpfs for `/tmp`.
2. `allowManagedHooksOnly`, `crossSessionInbound` and the deny entries behave as Plan L602
   assumes, and the guard hook's `onFailure: block` blocks a crashing, hanging or failing hook
   (documented from Claude Code 2.1.295; the name is in the 2.1.336 binary) and shows
   `lab-guard`'s reason to the agent.
3. Which `--setting-sources` value excludes project settings (`user` is used); whether the empty
   value (`--setting-sources=`, which `--help` parses) is accepted and drops `user` too; whether
   `CLAUDE.md` in `/work` is still loaded.
4. `--strict-mcp-config` ignores a `.mcp.json` in `/work`, and Claude Code expands `${NAME}` in
   the inline `--mcp-config` so the bridge receives `THE_LAB_API_URL`, `THE_LAB_USER` and
   `THE_LAB_PASSWORD`.
5. `--resume` with `--system-prompt-snapshot=off` picks up a changed role file; a session
   started with `--session-id` is found by `--resume` after the container is recreated.
6. The token works from `CLAUDE_CODE_OAUTH_TOKEN` passed by `--env-file`.
7. The status-line script receives `rate_limits`.
8. Claude Code's own client reaches Anthropic over IPv4 (WP3b-1 checked the resolver order and a
   TCP connect), and `DISABLE_AUTOUPDATER=1` stops its update check.
9. `socat` is listening before Claude Code's bridge first connects (the shell waits 0.2 s).
10. A full session runs within the review's limits (read-only image, 1 GiB `/tmp`, 4 GiB,
    512 processes, seccomp on), and user settings written by the agent cannot add permission
    rules, turn on bypass mode, or change the guard's environment (`env`). The guard is a
    filter of command text, not a wall (`docs/design/agent_image.qmd` section 4).

### 1.5 the_lab.api files the lab owns [WP2a]

| File | Rule |
| --- | --- |
| `.the_lab/preamble.sh` in both lab clones | Required. The create route wraps every script with a `source .the_lab/preamble.sh` block (`routes/experiments.py:192`, `deps.py:82-96`), and the executor refuses to submit without a trusted preamble in the server's repository (`executors/slurm.py:429-436`), then copies it over whatever the experiment's commit ships (`:437-460`). `serve` writes it at every start from the public repository (fixed content, at first a comment only), overwriting what is there. Gate 3 also refuses commits touching `.the_lab/` |
| Server environment | Built from nothing, with no inherited variable (`lab_manager.start_server`; D-029). `THE_LAB_USER` and `THE_LAB_PASSWORD` come from the admin login `secrets/thelab_admin` (Section 1.2), and `THE_LAB_REPO` names the server's lab clone. Both servers start with `GIT_CONFIG_NOSYSTEM=1` and `GIT_CONFIG_GLOBAL=/dev/null`, so the_lab.api's own git (for example `git worktree add` of an agent commit, `executors/slurm.py:388`) never uses the login node's system configuration, which enables git-lfs as a required filter (measured, review M2), and with `GIT_AUTHOR_*` and `GIT_COMMITTER_*` set to a lab identity, because no global configuration supplies one. Also `THE_LAB_SLURM_RATE` and the limiter's log path (Section 4.2) |
| `.the_lab/instance.id` in both lab clones | Written by `serve` before a server's first start: `<lab>--visible` for the visible server, `<lab>--hidden` for the hidden one (R5-36; lab names cannot contain `--`, so no other lab's ids start with `<lab>--`). Slurm job names are `thelab-<instance id>-<label>`, so every job of a lab starts with `thelab-<lab>--`, the lab's tag: `squeue --me --format=%j` filtered on it counts the lab's jobs (owner, 14 Dec, Q-SPEC-1). Otherwise the server creates a random 8-hex id (`store.py:143-151`), which then names the job folders (`executors/slurm.py:306-311`). WP4 checks that the_lab.api accepts these values |

## 2. Configuration [WP2a]

### 2.1 Rules

| Rule | Detail |
| --- | --- |
| Two files | The site file `<pa>/private/sites/<site>.yaml` holds center facts shared by every instance at that site (C-37). `<pa>/private/<lab>/lab.yaml` holds everything about one instance. No key appears in both |
| How the lab finds them | The private repository path is the one command-line argument: `autoresearch start <pa>/private/<lab>`. `lab.yaml` is read from there and names the site file. **Proposed**, departing slightly from D-013 ("the location is a lab.yaml setting"), because a file cannot usefully name its own folder; other users still choose their own path |
| Validation | Both files are pydantic models with `extra="forbid"`; unknown keys, missing keys and wrong types fail at start or reload, naming the key. Until the configuration package builds the full model, package 9a's interim model (`lab_manager.py`) reads only its own keys with `extra="ignore"`, so unknown keys are not yet refused (Section 12). `null` placeholders that the lab needs (for example `acceptance.delta` before it is measured) stop the start with a list of what is missing |
| Sections by phase | Sections used only from a later phase (the "From phase" column below) may be left out while `lab.phase` is lower; if present they are validated. Raising `lab.phase` makes them required. **Proposed** (review F19) |
| Committed only | `serve` refuses to start or reload while either repository has uncommitted changes (Plan L1035). Every result records both commits |
| Reload | `autoresearch reload` validates, applies from the next trial on, and writes a `config_reload` entry with both commits to the decision log (Plan L917). No agent can reach this command |
| One home per value | Nothing in a prompt, record or second file repeats a setting (checklist B7). Agents read settings through `lab_state` and `read_rules` (Section 5) |

### 2.2 Site file

| Key | Type, unit | Perlmutter value | Source |
| --- | --- | --- | --- |
| `site` | str | `perlmutter` | |
| `account` | str | the GPU allocation (written only in the private file) | CLAUDE.local.md, C-02 |
| `constraint` | str | `gpu` | P1, C-02 |
| `gpus_per_node` | int | 4 | Plan L876, L885 |
| `qos.full_node` | str | `regular` | **Proposed** |
| `qos.short` | {name: str, max_minutes: int, max_running: int, max_queued: int} | `{name: debug, max_minutes: 30, max_running: 2, max_queued: 5}` | D-020 (`sacctmgr show qos`, 2026-12-13). `serve` never submits past these; a job that would exceed them goes to `full_node` or stays `pending` |
| `qos.shared` | {name: str, max_gpus: int} or null | `{name: shared, max_gpus: 2}` | Plan L882 |
| `slurm_rate` | str `<commands>/<seconds>`: at most this many Slurm commands from the login node in any window of that length, both servers together | `10/300` | Plan L910 (2 per minute, averaged over 5 minutes); C-24. `serve` passes it to both servers as `THE_LAB_SLURM_RATE` (Section 4.2) |
| `query_interval` | int, seconds: how long the patched executor reuses one `squeue` or `sacct` result (WP4 Patch 3's executor key of the same name) | 180 | **Proposed**: fits the arithmetic of Section 4.2. `serve` writes it into both servers' executor configuration |
| `job_python` | absolute path to Python ≥ 3.10 on compute nodes, always run with `-I` (isolated mode: no script folder or working folder on `sys.path`, no `PYTHON*` variables) | `<sa>/python/.../bin/python3.12` | audit §2 "Python in jobs"; review M4 |
| `containers.tool` | `podman-hpc` or `apptainer` | `podman-hpc` | Plan L603 |
| `containers.podman_scratch` | path | `<sa>/podman` | D-009. Also the `HOME` and `SCRATCH` of every podman-hpc call (Section 1.3). The revision-4 key `containers.base_env` is removed: the cleaned environment is fixed in `trial.podman_env` (`docs/design/agent_image.qmd` Section 7) |
| `containers.agent_flags` | list[str] | `["--network=pasta:--map-guest-addr,none"]` | D-009. Flags that would undo the launcher's limits (`--privileged`, host network or namespaces, `--cap-add`, `seccomp=unconfined`, extra mounts or environment) are refused (D-026) |
| `containers.trial_flags` | list[str] | `["--network=none", "--gpu"]` | D-009; GPU flag verified in S14. Must hold `--network=none` and pass `trial.WEAKENING_FLAG` (D-027) |
| `containers.scorer_flags` | list[str] | `["--network=none"]` | D-009; also used by the fetch container. Must hold `--network=none` and nothing that weakens the wall (`docs/design/scorer.qmd` Section 2) |
| `site_hook` | path or null | NERSC guard script path | C-21 |
| `mail` | {sendmail: absolute path, owner: str, accepts: [domains], default [] (any)} or null; an `owner` outside a non-empty `accepts` is refused (D-252) | `{sendmail: /usr/sbin/sendmail, owner: <owner email>}` (address in the private file only) | **Proposed** (WP2b, review W4): the only source of email recipients. Email always goes to `mail.owner`, who is also the professor in a real lab; a stand-in lab never emails the professor audience (Section 8). Whether `sendmail` works from a login node is open (Section 12) |

Running two instances at one site shares the Slurm command budget. Until a second instance
runs at a site, one instance uses the whole budget; a split rule is **Open**.

The revision-4 key `login.memory_gib` is removed: memory admission reads the binding limit
from the kernel (Section 2.3, `lab_manager.admission_min_free_gib`), so the key had no
reader (`docs/design/sessions.qmd` Section 9).

### 2.3 `lab.yaml` schema

Settings the plan names keep the plan's name. Settings named here are **Proposed** with the
default shown. A blank "From phase" means Phase 1.

**Identity and paths**

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `schema_version` | int | 1 | |
| `lab.name` | str | `autoresearch` | Display name (D-002; Q-NAME-1 answered, D-035) |
| `lab.instance` | str `[a-z0-9]+(-[a-z0-9]+)*`: lowercase letters and digits in words joined by single hyphens, so no leading, trailing or double `-` (review R5, question 3; ruling of the lead agent) | — | Instance id used in paths, container names and the_lab.api `instance.id` (Section 1.5). `--` is forbidden so that `<lab>--<agent id>` names cannot collide between labs (Section 1.1; ruling of the lead agent, 13 Dec 2026; built by package 9c) |
| `lab.site` | str: `perlmutter`, `frontier` or `local` | — | Must match a site file. Each lab names the machine it runs on and starts on whichever login node the owner chose (C-55). Only `perlmutter` is built; `frontier` is adapted later by another agent (C-39), and `local` needs its own site design |
| `lab.professor` | `professor` or `stand_in` | `professor` | `stand_in` enables the test-only routes (provisional Q-PLAN-3) |
| `lab.phase` | int 1..5 | 1 | Build phase (Plan L1272). Selects the Phase 1 placeholders of Section 4.3 (C-33) and which sections are required (Section 2.1). Raised by the owner when the phase's tools exist |
| `paths.site_file` | absolute path | — | |
| `paths.scratch` | absolute path | — | `<sa>/labs/<lab>` |
| `paths.notebook` | absolute path | — | |
| `paths.library` | absolute path | — | |
| `paths.the_lab_python` | absolute path | — (required) | The Python of the pinned the_lab.api, which runs both servers (Section 1.1). Proposed by package 9a (`docs/design/sessions.qmd` Section 9; D-029) |
| `paths.hooks_dir` | absolute path | `<pa>/autoresearch/hooks` | Folder mounted at `/opt/lab/hooks` (Section 1.3); same source |
| `paths.backup_dir` | absolute path | — (required) | Where `serve` writes the nightly backups (Q-ENV-7, owner, 14 Dec): the group's CFS project folder, `<CFS>/khegazy/<project>/backups`, set in the private `lab.yaml` so no allocation name reaches the public repository. `start` makes the folder with mode 700 if it is missing and refuses one that is a link, not the owner's, or open to group or others, because backups hold credentials (a private folder is enough: nothing inside it can be reached, whatever its parents allow) |
| `paths.role_dir` | absolute path | `<pa>/autoresearch/roles` | Role pack: one `<role>.md` per role, mounted at `/opt/lab/role.md` (Section 1.3); same source |

The sockets folder is not a setting; it is chosen at start (Section 1.2).

**Project and templates**

| Key | Type | Meaning |
| --- | --- | --- |
| `project.repo` | str (URL or path) | Source of the lab-owned clones |
| `project.main_branch` | str | Default `main` |
| `project.working_evaluator` | {path: str, commit: sha} | Visible evaluation code pinned for the scorer (Plan L705) |
| `project.protected_files` | list[glob] | Files no fetched commit may change; checked at gate 3 (Plan L181). Added to the fixed list of gate 3 |
| `project.test_paths` | list[glob] | From Phase 2, required then: the project's test files. A reviewer's `review_test` may run at a commit of `review/<RV id>` that differs from the range's head only in files matching these globs (Section 5.5.3; revision 6 review, finding 9) |
| `templates.<name>.entry` | list[str] | Command run in the trial container, programs by absolute path (C-72). `entry[0]` must be the trial image's Python, which also runs the lab's launcher (Section 4.1) |
| `templates.<name>.image` | str | Trial image, pinned by digest. Built by the lab from `containers/trial/Containerfile`, never chosen by an agent (D-027); the scorer also runs in it (Section 4.1, D-028). Whether podman-hpc accepts a digest reference for a locally built image is untested; WP5 used `localhost/autoresearch-trial:<tag>` (`docs/design/trials.qmd` Section 5) |
| `templates.<name>.workdir` | str, default `.` | Folder below `/work` the command starts in; `[A-Za-z0-9._/-]+`, no `..`. WP5 added `workdir` to `inputs.json` (`docs/design/trials.qmd` Section 7); this key is its home, **Proposed** in revision 5 |
| `templates.<name>.overridable` | list[glob] | Hydra keys and config groups an agent may override. A group choice such as `model=fourier_multi` selects a committed config file, whose `_target_` code review sees (the public entry point loads its model by `_target_`, D-019). `hydra.*`, `*._target_` and the seed and step keys are never overridable by agents. Lab-launched kinds (`baseline`, `noise`, `planted`, Section 3.4) may override any key |
| `templates.<name>.seed_key` | str | Hydra key the lab sets from `seeds` |
| `templates.<name>.steps_key` | str | Hydra key the lab sets from the approach note's `trial_steps` |
| `templates.<name>.max_steps` | int | Plan's `budget.trial.steps`, kept per template because step counts differ between templates. A longer trial needs a new approach note (Plan L901) |
| `templates.<name>.seconds_per_step` | float or null | Measured on the baseline (C-25); start refused while null |
| `templates.<name>.walltime_margin` | float | 0.5: requested walltime = turns × run × (1 + margin) + 5 minutes, where `run = max(steps × seconds_per_step, observed)`, `turns = ceil(trials / gpus_per_node)` of the job, and `observed` is the shortest clean run time (exit code 0, `finished_at - started_at`) the lab has seen of the same commit, template and steps (none seen: the estimate alone; D-088). A run records the `observed_s` it was made with, so every later read of its walltime gives one number |
| `templates.<name>.outputs` | {format: `npy`\|`safetensors`\|`hdf5`, files: list[glob], max_bytes: int = 2 GiB} | What the scorer accepts (Plan L620; Section 4.1). Phase 1 accepts `npy` only; the scorer refuses any other format before it runs (D-028) |
| `templates.<name>.data` | list[path] | Public data mounted at `/data` |
| `templates.<name>.config` | str or null, default null | The primary Hydra file of the project (`poisson1d/conf/config.yaml`; `[A-Za-z0-9._/-]+\.yaml`, relative, no `..`). Set it only for a template whose configuration is YAML alone: the config check composes this file at a trial's commit to know a key that no override sets (Section 5.5.2, item 4.3; D-211). A configuration built in Python (`ConfigStore`) or a file outside the folder of this file cannot be composed: leave it null. Not a scored key (`SCORED_TEMPLATE_KEYS`) |

**Agents and models**

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `students.count` | int 1..8 | 2 | Plan L56; owner default 2 (D-011). The console shows it and does not set it (C-59) |
| `students.max_jobs` | int | 2 | Jobs a student launched itself, queued or running. Lab-launched jobs have no lab-side count (D-014). Replaces the plan's `sites.<site>.max_jobs` |
| `jobs.total_max` | int or null | 4 during the build, null afterwards | Every Slurm job of the instance, queued or running, lab-launched included (D-020). Trials past the cap stay `pending` in the pending list (D-014). Students' own jobs and lab jobs share it first come, first served, except that a nominated candidate's two jobs hold a reservation (Section 4, rule 6; **Proposed**) |
| `agents.image` | str | — | Agent image by digest |
| `agents.profile` | str | `testing` | Active profile (Plan L819) |
| `agents.profiles.<name>.<role>` | {model: full id, effort: `low`\|`medium`\|`high`\|`xhigh`\|`max`} | — | Roles: `postdoc`, `student`, `skeptic`, `reviewer`, `investigator`, `stand_in` (C-56). Full model ids only (Plan L821); a profile missing a role is refused |
| `agents.overrides` | map from role or agent id to {model, effort} | `{}` | Plan L820 |
| `agents.supported_models` | list[str] | `[claude-opus-5-5, claude-sonnet-5-5, claude-haiku-5-5, claude-fable-5-2]` | Ids accepted for auto mode (Plan L823); anything else is refused at start |

**Budgets** (Plan L899-911)

| Key | Unit | Test-lab value | At the limit | From phase |
| --- | --- | --- | --- | --- |
| `budget.approval.per_trial` | node-hours, reserved share | 0.5 | Trial waits for approval. Compared with the trial's share of its job; `per_batch` bounds the money of the whole job (owner, Q-BUDGET-1 (a)) | |
| `budget.approval.per_batch` | node-hours, reserved | 2 | Batch waits | |
| `budget.approval.per_student` | node-hours | 8 | Allocation waits | |
| `budget.problem.default` | {node_hours, trials, days} | {10, 2000, 7} | New trials on the problem pause; postdoc may extend up to the ceiling | |
| `budget.problem.ceiling` | {node_hours, trials, days} | {20, 4000, 14} | Beyond it only the professor; exceeding it is a direction change (C-16) | |
| `budget.problem.full_evals` | count of candidates | 10 | Section 10 | |
| `budget.project.<site>` | node-hours | the test's ceiling from the owner (C-40; start refused while null) | New trials at the site pause, owner pinged | |
| `budget.lab_checks` | node-hours per problem | 2 | Planted and known-answer runs (kind `planted`) and the graduation boundary test's runs (kind `boundary_test`, `autoresearch boundary-test`; D-236) wait; owner pinged. Never shown to agents (review F6). About 200 seeds of the test problem need about 1.9 node-hours (C-34), so the lab that runs the boundary test sets this large enough | |
| `budget.review` | node-hours per problem | 6 | Code-review tests and skeptic re-runs charge here (Plan L788). Sized for one review per report, nomination and pull request (below); the postdoc asks for more with `extend_pool`'s `review_node_hours`, always an approval request (Section 5.5.1) | 2 |
| `budget.cross_problem_refund_share` | share of the node-hours and trials charged to the approach | 0.25 | When the acceptance rule accepts an approach's candidate on another problem, the lab credits this share back to the student's allocation and to the approach's own pool, once per other problem, as a `budget_allocation` decision (R5-24). **As built (D-267):** `FlowTools.credit_refunds` writes one lab decision per (approach, other problem) once the verdict is released; the decision log is the only record of what was refunded. The amount is the share of what the approach's agent trials submitted by the nomination were charged, cut down to whole units, and it is written only once the charge of every one of them is final (`Submission.charge_is_final`); trials made while the verdict is awaited add nothing. The refunds of one approach together never exceed what it was charged, node-hours and trials each capped on their own; a refund cut to zero is still written once. `Submission.pool` adds the credit to the approach's own problem; the student's share grows by it unless the student is replaced (D-099) or has no share, and then only the pool does; a later absolute `allocate_budget` overwrites the share part. The student and the postdoc get `budget.allocated`, with only released and visible numbers | 3 |
| `budget.professor_share_cut` | share | 0.25 | Cutting a professor-originated idea's share by more than this is a direction change (Plan L292); enforced by `allocate_budget` (Section 5.2) | 3 |

The revision-5 key `budget.checkpoint_share` (C-19's share rule) is removed: the owner kept the
settled-batch rule only (Q-TRUST-3 (a); Section 5.3, gate 6), so the key has no reader.

**Size of `budget.review`** (revision 6 review, finding 8; **provisional**: the counts are
guesses). With s the reserved size of one test run, t the `review_test` runs of one review, and
n_rp, n_c, n_pr, n_f and n_g the reports, nominations, pull requests, key findings and gap flags
of one problem, one recheck per review gives

    budget.review = s × (2 t (n_rp + n_c + n_pr) + n_rp + n_f + n_g).

For the test lab: n_rp = 6 (screen, full and closing reports of two approaches), n_c = 10
(`budget.problem.full_evals`), n_pr = 2, n_f = 3, n_g = 10 and t = 2 give 2·2·18 + 19 = 91 runs;
at s = 0.0625 node-hours (one GPU of a four-GPU node for 15 minutes, the run record example of
Section 3.4) that is 5.7 node-hours, so the test lab's value is 6.

**Packing, usage, ranking, acceptance and evaluation**

| Key | Type | Default | Meaning | From phase |
| --- | --- | --- | --- | --- |
| `packing.wait_minutes` | int | 5 | Plan's `sites.<site>.pack_wait`: a part-filled batch is held this long (Plan L883) | |
| `usage.pause_at` | percent | 95 | Plan L911; the rule below | |
| `usage.max_reading_age_minutes` | int | 30 | Older readings ignored; no fresh reading → alert, agents stay paused (Plan L851). A session has no `rate_limits` reading before its first reply (status-line documentation, per review R3-28), so `usage.reading_missing` is raised only after the first reading since start has arrived | |
| `usage.resume_stagger_minutes` | int | 5 | Agents resume one at a time after an unpause (Plan L850) | |
| `usage.lab_reading` | `probe_session`, `sdk_usage` or `none` | `probe_session` | The reading `serve` takes itself (C-23). S13 (D-077): with a `setup-token` token only `probe_session` reads the limits. With `none`, only the owner's `resume` unpauses | |
| `acceptance.primary_score` | {name: str, lower_is_better: true, positive: true} | — | Eq. (1) needs positive, lower-is-better scores (C-10) | |
| `acceptance.delta` | float, log units | null until measured (Plan L1372) | Smallest improvement that counts; also the rounding step of scores shown to agents (C-11) | |
| `acceptance.alpha` | float | 0.05 | Per-problem false-acceptance rate | |
| `acceptance.seeds` | int, k ≥ 2 | — (required: each lab sets it, C-58) | Seeds per arm for a candidate batch. Test labs use 4, so a candidate is 2 jobs; a project whose seed needs 2 nodes may afford fewer | |
| `ranking.keys` | list of `full_rounded`\|`working_mean`\|`nominated_at` | `[full_rounded, working_mean]` | Phase 1 ranking (Plan L234; review R3-3): candidates are ordered by these keys in turn, lower first (earlier first for `nominated_at`); candidates whose `full_rounded` share a delta bin tie on it (C-11). Computed by `serve` from candidate records, never by running a file; versioned by the private repository's commit, which each leaderboard answer records. Never returned to agents (Plan L1024). Ranking code, if ever needed, is a later decision and runs only in the scorer container | |
| `acceptance.key_finding_se_multiple` | float | 2 | Automatic key-finding margin = max(delta, this × standard error of the difference of two k-seed means, log units) (C-48) | 2 |
| `evaluation.selection_max_uses` | int | 20 | Full evaluations before selection cases are replaced (C-9) | |
| `evaluation.locked_uses_per_idea` | int | 1 | Plan L1042 | |
| `evaluation.locked_max_uses` | int | 10 | Per project; then the locked set is replaced or the project declares it cannot be (C-9) | |
| `evaluation.overfit_gap` | float, log units, or null | null until the stand-in sets it (Plan L1325) | The gap between a candidate's released rounded full score and its mean log working score above which the candidate is flagged to the skeptic (Section 5.5.2). Null: no flag | 2 |
| `evaluation.noise_seeds` | int ≥ 2 `acceptance.seeds` | 8 | Seeds of the `noise` runs of a problem's baseline at its opening, from which the seed-to-seed spread is computed (C-47; Section 5.5.5). At least twice `acceptance.seeds`, because the boundary rates need two disjoint groups of `acceptance.seeds` seeds; checked when `lab.yaml` is loaded and on the stand-in's settings form (revision 6 review, finding 18). **Proposed** in revision 6 (the plan's "k seeds") | 2 |
| `evaluation.noise_run` | {template, steps} | — (required from phase 2) | The trial template and step count of a problem's `noise` and `planted` runs, at its `baseline_commit` (Section 5.5.5). The code has no per-problem template or step count (`records.Problem` has neither, and a candidate's reference arm takes the challenger's), so the lab names one. `template` must be a key of `templates` and `steps` at most its `max_steps` | 2 |
| `evaluation.keep_hidden_outputs_gib` | float, GiB | 2 | Total size of the copies of hidden runs' declared outputs that the lab keeps on home for re-scoring (Section 5.5.7, item 7); beyond it nothing more is copied | 2 |
| `evaluation.scorer_timeout_minutes` | int | 10 | A scorer run longer than this is killed and counts as a scorer error (Section 4) | |
| `evaluation.verdict_release_minutes` | int or null | null | `null`: a candidate's verdict is released as soon as its evaluation is complete. A number: verdicts are released only at fixed times, every this many minutes from `digest.time`, so how long a hidden run took is not visible (Section 3.4). The owner, 14 Dec (Q-SPEC-1): fast evaluations must not wait an hour | |
| `screen.seeds` | int | 3 | Plan L225 | |
| `screen.due_share` | share of the approach's `budget_request` (node-hours) | 0.5 | A screening report is due at this share; the next trial waits until it is in (Section 5.3, gate 6; owner, 14 Dec, Q-PLAN-9) | 2 |
| `screen.engineer_rounds` | int | 5 | A backstop: an approach may go back from an *Engineer* verdict to trials at most this many times, then becomes *Bad*; the approach's agreed `budget_request` is the main limit (owner, 14 Dec, Q-PLAN-8 (c); Plan L227 had 2, from ScientistTwo) | |
| `ablation.max_rounds` | int | 2 | The owner, 14 Dec (Q-PLAN-13, Q-PLAN-14): an ablation ends after this many rounds, all on the working evaluation; a later trial of it is refused. One round is one batch of ablated versions run with the full approach, `acceptance.seeds` seeds each; Section 5.3, gate 8a | 3 |
| `refinement.max_rounds`, `refinement.budget_share` | int; share of the problem's node-hours | 3, 0.2 | The owner, 14 Dec (Q-PLAN-2): a refinement of an accepted candidate ends after this many rounds or when it has spent this share of the pool, whichever comes first; Section 5.3, gate 8a. In Phase 2 they are read for the baseline's start refinement only (owner, Q-TRUST-5 (a); Section 5.5.4); from Phase 3 for every refinement (D-228) | 2 (baseline only); 3 |

**Usage rule** (**Proposed**, review F13; fail safe, Plan L849-851). Agents can write the
usage files, so a reading from them may pause the lab but never unpause it.

1. **Pause.** Any agent reading younger than `max_reading_age_minutes` with either window at
   or above `pause_at` pauses every agent. This is the plan's "highest reading across
   sessions" (Plan L849).
2. **Unpause.** Only a reading `serve` takes itself (`usage.lab_reading`) below `pause_at`
   in both windows, or the owner's `resume` command. While paused, `serve` takes its own
   reading every 15 minutes; agents then resume one at a time (`resume_stagger_minutes`).
3. **Trusted.** `serve` trusts only its own reading and the owner's command. The agents'
   `~/.lab/usage.json` files are read under R-READ and can only trigger a pause; their
   `resets_at` is never used for scheduling.
4. **Dispute** (review R3-4). When the lab's own reading is more than 10 percentage points
   below the reading that caused a pause, `serve` raises `usage.reading_disputed` once,
   naming the agent whose file it was, and pauses that agent alone; the lab unpauses under
   rule 2.
   From then on that agent's file is ignored for pausing until the owner clears the
   dispute with `resume <agent>` (Section 7). So one agent writing false readings pauses
   only itself.
5. **Ping rate.** `lab.paused` for the same cause pings at most once an hour (Section 8).

**Communication limits** (Plan L920; C-45, C-63, C-67)

| Key | Default | Meaning | From phase |
| --- | --- | --- | --- |
| `allowances.unwarranted_requests` | 3 | Per student per problem; nothing refills it (Plan L427) | 3 |
| `allowances.unwarranted_key_findings` | 3 | Per student per problem (C-17) | 2 |
| `allowances.questions_per_finding` | 2 | Per student per key finding (Plan L374) | 2 |
| `allowances.meetings_per_student` | 2 | Per problem (C-63) | 3 |
| `rounds.per_request` | 4 | Plan L402 | 3 |
| `rounds.max_extensions` | 2 | Each adds `per_request` rounds; needs the owner's assent (C-45) | 3 |
| `rounds.meeting_max` | 3 | Counting the first (C-45) | 3 |
| `communication.request_max_words` | 200 | Postdoc request form (Plan L426) | 3 |
| `communication.claim_max_chars` | 240 | Key-finding claim (Plan L341) | 2 |
| `communication.handoff_max_chars` | 12000 | The running handoff note of a problem, all fields together; **proposed** size, about three pages (owner's running note, 14 Dec; R5-31) | 3 |
| `communication.message_max_chars` | 4000 | Any the_lab.api message from an agent (protects `messages.json`, audit §1) | |
| `communication.key_finding_response_hours` | 24 | Seal deadline for responses (Plan L356) | 2 |
| `communication.position_deadline_hours` | 12 | Meeting positions | 3 |
| `communication.postdoc_batch_minutes` | 60 | Postdoc reads batched requests (Plan L428): an idle postdoc is not woken for news that is only ordinary student requests (reasons `problem_change`, `early_success`, `overlap`, `refinement`; `control.BATCHED_NEWS`) more often than once in this many minutes. Everything else wakes it at once: an `approach_note` (trials wait for it), a `report_verdict`, `more_budget` (a budget stop), an `alert`, a `fault`, a `blocked` or `early_kill` request (the student waits on it, D-273), replies in an open thread, approvals, meeting steps, review and audit results, and the professor's messages. 0 means no batching; read live at each wake (D-268, D-273) | 3 |
| `communication.objection_turns` | 2 | Postdoc turns before a new approach proceeds (Plan L196). A turn is one allowed firing of the postdoc's `Stop` hook (Section 5.4; a blocked firing is not a turn, D-261) | |
| `communication.max_open_requests` | 3 | Per agent: open approval requests it caused plus its open questions to the professor (`ask_professor`, `request_professor_meeting`). One more is refused with `too_many_open` (review W3) | |

**Checker sessions** (revision 6; phase2 Sec. 2.3, item 3; D-119). Limits per assignment of a
skeptic, reviewer or investigator (Section 5.5.1). A tool call is counted when the session's
`PostToolUse` hook reaches `serve`; minutes run from the assignment's first start and do not
count time the agent was paused or one of its own trials was in flight (`pending` to `running`;
revision 6 review, finding 8). A reviewer's tool-call limit grows with the size of its diff
(Section 5.5.1, item 3). The values are **provisional** guesses, to be set from the usage
measured in the Claude site tests (turn and time limits) and in package Z's rehearsal (memory, one session per role; D-146).

| Key | Default | Meaning | From phase |
| --- | --- | --- | --- |
| `checkers.skeptic.max_tool_calls`, `.max_minutes` | 150, 60 | An audit or a quick check | 2 |
| `checkers.reviewer.max_tool_calls`, `.max_minutes` | 200, 90 | A review, its `review_test` runs included | 2 |
| `checkers.reviewer.config_paths` | `[]` | Glob patterns of configuration files (only `.yaml` and `.yml` files count): a commit that changes only these skips the early review and its hold, like a minor change without the line cap, and the review at a report or hidden evaluation still covers it (Section 5.5.3, item 6). Nothing counts unless listed | 2 |
| `checkers.reviewer.minor_max_lines` | 20 | The most lines (added plus deleted, configuration files included) that a batch flagged `minor` may add to the covered ancestor with the smallest change; a changed line of more than 200 characters fails the cap as a binary file does (Section 5.5.3, item 6) | 2 |
| `checkers.investigator.max_tool_calls`, `.max_minutes` | 200, 120 | A study | 2 |

**Lab manager, digest, away mode, pings, credentials**

| Key | Default | Meaning | From phase |
| --- | --- | --- | --- |
| `lab_manager.watchdog_minutes` | 30 | Interval of the scheduled check where the site allows one (Plan L717) | |
| `lab_manager.no_progress_hours` | 6 | No trial, checkpoint, finding or report for this long → ping (Plan L1088) | |
| `lab_manager.student_idle_hours` | 2 | A running student with no turn for this long → `agent.idle` (urgent), and the postdoc checks on it; never for a slot of `lab_manager.scripted`, whose program writes no turns | Q-FLOW-3, D-175 |
| `lab_manager.lab_idle_minutes` | 30 | Nothing in flight and no student's turn for this long → `lab.idle` (urgent). In flight: a student's or a checker's trial that is queued, running or waiting for the scorer, a run of the lab's own of a visible kind (baseline, noise, boundary test) whose job has not ended, or a candidate under evaluation (D-258) | Q-FLOW-3 |
| `lab_manager.idle_repeat_minutes` | 60 | While an idle or stall spell lasts, `lab.idle`, `agent.idle` and `lab.stalled` are sent again this often, with the total time and what happens next | D-160 |
| `lab_manager.stall_pause_hours` | `null` (human professor); 4 when `lab.professor: stand_in` and the file does not name the key | The stall clock is the time since the newest of: work in flight (a running checker within its own `max_minutes` counts), a running student's trial, checkpoint, finding, report or request, and when the lab manager first saw that student running (a start or resume). At half of this → `lab.stalled` (urgent, repeated every `idle_repeat_minutes`). At the whole time, and only if a `lab.stalled` of the same stall went out at least half the time earlier and a fresh read of progress agrees, the lab pauses every agent (`pause.json` cause `stalled`; `resume` continues). It never pauses on a cycle in which a check of its work failed (the in-flight test, or a checker's assignment or limit test): that check counts as no work, so `lab.idle` and `lab.stalled` still go out and say that a check failed (see the log) and that the lab does not pause until it works. `null` raises `lab.stalled` at 2 hours and never pauses | D-160 (owner's ruling, 24 Dec 2026) |
| `lab_manager.stop_grace_minutes` | 10 | Wind-down time before a session is ended (Plan L751). A float, so tests can use fractions of a minute (`docs/design/sessions.qmd` Section 9) | |
| `lab_manager.admission_min_free_gib` | 4 | Free memory below this delays session starts, postdoc first (Plan L787; GiB per C-70). A float. **Free memory** is the smaller of `/proc/meminfo` `MemAvailable` and the tightest cgroup limit up the user's tree, found from `/proc/self/cgroup` (each level's `memory.max` minus `memory.current` plus `inactive_file`, Linux `Documentation/admin-guide/cgroup-v2.rst`). Measured on a login node: `MemAvailable` about 375 GiB, the user slice's `memory.max` 30 GiB, so `MemAvailable` alone would admit agents until the owner's processes were killed (ruling of the lead agent, 13 Dec 2026; D-029). Package 9a reads the fixed folder `/sys/fs/cgroup/user.slice/user-<uid>.slice`; package 9c walks the tree | |
| `lab_manager.scripted` | `{}` | Test labs only (`lab.professor: stand_in`; refused otherwise), private repository only: `{<slot>: {command: [...], role_file: <absolute path>}}`, where `<slot>` is a student slot `student1` to `student8` (its successors, `student3-g2`, stay scripted) or a role. The slot's containers run `command` instead of `claude`, with `role_file` mounted at `/opt/lab/role.md`, and the placeholder token `REHEARSAL-NO-TOKEN` whatever the token file holds; every other agent runs the real `claude` with the real token. The role file must lie outside the public repository, in no folder an agent's or the stand-in's container mounts or that the lab copies into one (the stand-in's materials, a template's `data`), in no secrets folder and not beside the W&B key, with no colon, comma or space in its path, and be mode 600 in a mode-700 folder of the owner's: checked at load, by `serve` before the lock and at every start. A failed check of it at a start fails exactly as a container that did not come up (same error text and record); the reason is in the lab manager's log only. A `reload` that changes the key is refused. Which slot is scripted is never in an event, console page, digest or tool: `serve` names it in its own log only. `lab_manager.agent_command` keeps its lab-wide meaning, and a slot entry wins over it. In the rehearsal (D-151) each scripted slot has its own role file holding only its own scenario, the public role files that the other agents mount hold no scenario of the planter, the scripted program writes nothing to its pane (`agent.died` carries the pane's last text), and a scripted slot's successor with no scenario of its own idles quietly; exercised in process by `tests/test_rehearsal_phase2.py` and at the site by `tests/rehearsal/run.py prepare --phase 2 --private-scenarios <folder>` | D-147, D-151 |
| `digest.time`, `digest.timezone` | `07:00`, `America/Los_Angeles` | Plan L1095. The daily digest is Phase 1 (Plan L1274), minimal (Section 8) | |
| `away.max_students`, `away.pause_order` | 1, `newest_first` | C-64 | 3 |
| `pings.slack` | bool | `true` if `secrets/slack_webhook` (Section 1.2) holds the webhook. The stand-in's inbox needs no setting: it is `<paths.scratch>/standin/inbox` (Section 1.2) | |
| `pings.audiences` | {professor: {normal: [channels], urgent: [channels]}, owner: {…}}, channels from `slack`, `email`, `inbox` | Where each audience's normal and urgent events go (Section 8). Email goes only to the site file's `mail.owner`. In a stand-in lab the professor audience must be `[inbox]` for both, or the start is refused (Plan L1291). The owner audience may never list `inbox`, because hidden events go to the owner (`Pinger` refuses it; D-030) | |
| `pings.routes` | map event → {audience: `professor`\|`owner`, urgent: bool} | Overrides of Section 8's defaults; empty means the defaults. Naming an unknown event is refused | |
| `pings.batch_minutes` | 15 | At most one email and one Slack message per audience per this many minutes; the first goes at once, later ones are batched, at most 50 events to a message (Section 8; reviews W3, R3-7; ruling of the lead agent, 13 Dec 2026) | |
| `pings.slack_code_spans` | `false` | Send Slack text inside code spans, the fallback of Section 7 if the webhook parses text anyway. It was `true` until a real webhook test showed that `parse: none` keeps bare URLs and mentions as text (review R5-7; Q-PING-1, the owner's option (a)); that test passed on 24 Dec 2026 (D-159). Turn it on if a later Slack change makes links or mentions of agent text. Proposed by package 10 (`docs/design/records.qmd` Section 6) | |
| `pings.policy_refusals_per_hour` | 20 | One agent's policy refusals in an hour above this raise `agent.policy_refusals` to the owner; identical refusals (same agent, rule and text) of a rule in `pings.POLICY_REPEAT_SECONDS` count once within that rule's window: `invalid` 60 s, `review_pending` and `audit_pending` 3600 s (D-198, D-208) (Section 6; **Proposed**, review R3-6) | |
| `pings.attack_refusals_pause` | 5 | Attack-class refusals from one agent in an hour that pause that agent (Section 6; **Proposed**, review R3-7) | |
| `claude_token.created`, `.lifetime_days`, `.warn_days` | —, 365, 30 | Expiry computed from the creation date (C-43) | |
| `github` | {repo, token_file, merge_token_file, poll_minutes} or null | Phase 2 (C-32: a token of the owner's own account limited to the project repository, with `main` protected so only the owner merges; a machine account for the lab is a possible later change). `repo` is `<owner>/<name>` on github.com; the lab pushes to `https://github.com/<owner>/<name>.git` and calls GitHub's REST API (Section 5.5.6). `token_file` (`secrets/github_token`) and `merge_token_file` are relative to the private repository and must pass `agent.check_private`, as `wandb.key_file`. `merge_token_file` (`secrets/github_merge_token`, default null) is the second, merge-capable token of the test repository, used only by the stand-in's test-only merge button; it is refused at the start unless `lab.professor` is `stand_in` (owner, Q-TRUST-2 (a); D-125). `poll_minutes` (default 5) spaces `serve`'s reads of open pull requests (Section 5.5.6) | 2 |
| `library.contact` | str (an e-mail address) or null | **Proposed**, package B (the spec named no key). Phase 2. The contact address the lab adds to its client name when it asks Crossref (Crossref's polite pool); null (the default) sends the generic name `lab-reference-check/1.0` alone. Never sent to arXiv | optional |
| `wandb` | {entity, project, key_file, every_minutes} or null | The lab's own upload of finished visible trials to one W&B project (owner's choice C of Q-UI-4, D-072). Null (the default) is off. `key_file` is relative to the private repository (`secrets/wandb_key`) and must be a regular file of the owner with mode 600, refused at the start otherwise; `every_minutes` (default 60) spaces the fixed upload times. Only `T-` trials of `scoring.VISIBLE_KINDS` in `scored`, `counted`, `failed` or `invalid`; hidden kinds never. The upload reads no file a trial wrote with W&B's library (Section 12). The run id is `<lab instance>--<trial id>` (the run's name is the trial id), and the curves are up to 16 measures and 2002 points each (Q-UI-18, Q-UI-19) | optional |

### 2.4 Example files for the test lab

`<pa>/private/sites/perlmutter.yaml` (placeholders in angle brackets are filled in the
private file only):

```yaml
site: perlmutter
account: <gpu-allocation>
constraint: gpu
gpus_per_node: 4
qos:
  full_node: regular
  short: {name: debug, max_minutes: 30, max_running: 2, max_queued: 5}
  shared: {name: shared, max_gpus: 2}
slurm_rate: 10/300
query_interval: 180
job_python: <sa>/python/cpython-3.12/bin/python3.12
containers:
  tool: podman-hpc
  podman_scratch: <sa>/podman
  agent_flags: ["--network=pasta:--map-guest-addr,none"]
  trial_flags: ["--network=none", "--gpu"]
  scorer_flags: ["--network=none"]
site_hook: /global/common/software/nersc/agents/hooks/nersc_filesystem_guard.py
mail: {sendmail: /usr/sbin/sendmail, owner: <owner email>}
```

`<pa>/private/test-lab/lab.yaml` (`<pa>` and `<sa>` stand for the absolute paths of
Section 1.2; the private file holds them written out). Keys marked "from phase n", and the
sections from `wandb` on, may be left out while `lab.phase` is 1 (Section 2.1):

```yaml
schema_version: 1
lab: {name: autoresearch, instance: test-lab, site: perlmutter, professor: stand_in, phase: 1}
paths:
  site_file: <pa>/private/sites/perlmutter.yaml
  scratch: <sa>/labs/test-lab
  notebook: <pa>/notebooks/test-lab
  library: <pa>/library
  the_lab_python: <sa>/venvs/the_lab/bin/python
  hooks_dir: <pa>/autoresearch/hooks          # the default
  role_dir: <pa>/autoresearch/roles           # the default
project:
  repo: <test-problem repository from WP6>
  main_branch: main
  working_evaluator: {path: examples/poisson1d/score.py, commit: <sha>}   # the evaluator WP8 scores with
  protected_files: ["examples/poisson1d/score.py"]
  test_paths: ["examples/poisson1d/tests/test_*.py"]   # from phase 2; the template of the review tests is in `docs/design/test_lab.qmd`, Section 11
templates:
  poisson_pinn:
    entry: ["/usr/local/bin/python", "-m", "poisson1d.train"]   # as run by WP5's site test
    image: <trial image>@sha256:<digest>
    workdir: examples              # proposed in revision 5; default "."
    overridable: ["model", "model.*", "train.lr", "train.lr_decay", "train.lr_decay_every", "train.n_residual"]   # "model": the group choice (model=mlp), so the baseline runs on any commit (D-081)
    seed_key: seed
    steps_key: train.steps
    max_steps: 20000
    seconds_per_step: null        # measured by WP6 before launch
    walltime_margin: 0.5
    outputs: {format: npy, files: ["prediction.npy"], max_bytes: 2147483648}   # one plain array (WP5)
    data: []
students: {count: 2, max_jobs: 2}
jobs: {total_max: 4}             # the build's limit (D-020); null after the build
agents:
  image: <agent image>@sha256:<digest>
  profile: testing
  profiles:
    testing:
      postdoc:      {model: claude-sonnet-5-5, effort: low}
      student:      {model: claude-haiku-5-5,  effort: low}
      skeptic:      {model: claude-haiku-5-5,  effort: low}
      reviewer:     {model: claude-sonnet-5-5, effort: low}
      investigator: {model: claude-sonnet-5-5, effort: low}
      stand_in:     {model: claude-sonnet-5-5, effort: medium}
  overrides: {}
  supported_models: [claude-opus-5-5, claude-sonnet-5-5, claude-haiku-5-5, claude-fable-5-2]
budget:
  approval: {per_trial: 0.5, per_batch: 2, per_student: 8}
  problem:
    default: {node_hours: 10, trials: 2000, days: 7}
    ceiling: {node_hours: 20, trials: 4000, days: 14}
    full_evals: 10
  project: {perlmutter: 50}       # the owner's ceiling for the test lab, GPU node-hours (C-40; Q-PLAN-5)
  lab_checks: 2
  professor_share_cut: 0.25       # from phase 3
  cross_problem_refund_share: 0.25   # from phase 3
  review: 6                       # from phase 2; sized in Section 2.3
packing: {wait_minutes: 5}
usage: {pause_at: 95, max_reading_age_minutes: 30, resume_stagger_minutes: 5, lab_reading: probe_session}
ranking: {keys: [full_rounded, working_mean]}   # the stand-in may change it (Section 7)
acceptance:
  primary_score: {name: rel_l2_error, lower_is_better: true, positive: true}
  delta: null                     # stand-in sets from the measured spread
  alpha: 0.05
  seeds: 4                        # required; set per lab (C-58)
  key_finding_se_multiple: 2      # from phase 2
evaluation:
  selection_max_uses: 20
  locked_uses_per_idea: 1
  locked_max_uses: 10
  scorer_timeout_minutes: 10
  verdict_release_minutes: null
  overfit_gap: null               # from phase 2; stand-in sets before graduation
  noise_seeds: 8                  # from phase 2; at least 2 × acceptance.seeds
  noise_run: {template: poisson_pinn, steps: <the baseline's step count>}   # from phase 2
screen: {seeds: 3, due_share: 0.5, engineer_rounds: 5}
refinement: {max_rounds: 3, budget_share: 0.2}   # from phase 2, the baseline's start refinement only
ablation: {max_rounds: 2}                        # from phase 3
communication:
  message_max_chars: 4000
  handoff_max_chars: 12000       # from phase 3
  objection_turns: 2
  max_open_requests: 3
  claim_max_chars: 240            # from phase 2
  key_finding_response_hours: 24  # from phase 2
  request_max_words: 200          # from phase 3
  position_deadline_hours: 12     # from phase 3
  postdoc_batch_minutes: 60       # from phase 3
lab_manager: {watchdog_minutes: 30, no_progress_hours: 6, stop_grace_minutes: 10, admission_min_free_gib: 4}
digest: {time: "07:00", timezone: America/Los_Angeles}
pings:
  slack: true                     # webhook in secrets/slack_webhook
  audiences:
    professor: {normal: [inbox], urgent: [inbox]}   # the stand-in (Plan L1291)
    owner: {normal: [slack], urgent: [slack, email]}
  routes: {}                      # empty = the defaults of Section 8
  batch_minutes: 15
  policy_refusals_per_hour: 20
  attack_refusals_pause: 5
  slack_code_spans: false
claude_token: {created: <date the token was made>, lifetime_days: 365, warn_days: 30}
wandb: null                       # off; or {entity: <E>, project: <P>, key_file: secrets/wandb_key, every_minutes: 60} (D-072)
github: null                      # from phase 2: {repo: <owner>/<repo>, token_file: secrets/github_token, merge_token_file: secrets/github_merge_token, poll_minutes: 5}
checkers:                         # from phase 2
  skeptic: {max_tool_calls: 150, max_minutes: 60}
  reviewer: {max_tool_calls: 200, max_minutes: 90, config_paths: [], minor_max_lines: 20}
  investigator: {max_tool_calls: 200, max_minutes: 120}
allowances: {unwarranted_requests: 3, unwarranted_key_findings: 3, questions_per_finding: 2, meetings_per_student: 2}
rounds: {per_request: 4, max_extensions: 2, meeting_max: 3}
away: {max_students: 1, pause_order: newest_first}   # from phase 3
```

### 2.5 Budget units and charging

| Quantity | Definition (**Proposed** unless cited) |
| --- | --- |
| Job charge | nodes × elapsed hours × f, where f = 1 for whole nodes and f = gpus / `gpus_per_node` in the shared QOS (Plan L882, L884). Read from the accounting the patched the_lab.api already fetches for each finished job (WP4 Patch 3, one shared `sacct`); the lab runs no Slurm command of its own (review H2), which replaces C-24's separate hourly `sacct`. Until a job's accounting arrives its trials stay charged at the reserved size. Compared with the site's own accounting record when the first jobs run (Plan L1376) |
| Trial charge | Job charge / number of trials in the job, idle time included (Plan L884). A node fault's lost time is not charged to the student (Plan L886). The charge is final once the job's accounting arrives, or when the trial never started and has no live job (rejected, a submission that failed, cancelled before its experiment was made, or cancelled before its start with its job over); a trial cancelled before its start in a live job is not final, because Slurm may still run the job and charge the cancelled trials if none started (D-256); until then it is the batch's reserved size and can fall (`Submission.charge_is_final`, D-157) |
| Reserved size (for gates) | Requested walltime × nodes × f (C-25). Gates compare reserved sizes; budgets are debited the reserved size at submission and corrected to the actual charge when known |
| Who pays | Student trials: the student's allocation within the problem pool. Re-runs of the current best and the hidden runs of a candidate (`full_eval`, `locked_test`): the problem pool (Plan L884; C-25); every counter an agent can see charges each hidden run at its reserved size, never its measured charge, which stays lab-side (Section 3.4). Planted and known-answer runs (`planted`): `budget.lab_checks`, which no agent sees. Review tests and skeptic re-runs: `budget.review`. Noise and baseline runs: the problem pool; from Phase 2 this includes the re-runs of each problem's reference with a shared bug fix (phase2 Sec. 2.5, item 5; Section 5.5.6), which charge no student's allocation, no `budget.review` and no `full_evals`. Both arms of a refinement's comparison batch are the student's own `agent` trials (Section 5.5.4). Automatic retries after a node fault or a lost submission: not charged to the student |
| Where counters live | In memory in `serve`, computed from run records and results at start and updated as facts arrive. No counter file exists (review F19) |
| Across sites | Never converted. A problem using two sites states a pool for each (Plan L918) |

## 3. Records [WP2a: 3.1, 3.2 ids, 3.4; WP2b: 3.2 originator, marks and alerts, 3.3]

### 3.1 Formats

| Format | Used for | Why |
| --- | --- | --- |
| Markdown with YAML frontmatter, one file per record, in the notebook | Idea card, idea note, intent, problem statement, approach note, checkpoint, finding, report, audit, review record, investigation report, memo, meeting record (and request), postdoc request, digest, handoff note, alert, direction, question to the professor | People and agents read them in VS Code, the console and the read-only mount. The frontmatter is a pydantic model the lab tools validate; the body is prose. The git history is the audit trail (Plan L561) |
| JSON Lines, append-only | Decision log (`notebook/decisions.jsonl`), lab event journal (`state/events.jsonl`), refused proxy requests | Event logs: one writer appends, nothing is rewritten, a torn last line is detectable (Section 9) |
| JSON, one file per object | Run record, result, scores, candidate, approval request, sealed file, resume record, lock record | Machine state read by code only; written atomically |
| BibTeX | Library references | Plan L541 |

Every markdown record is written only through a lab tool or the console (Plan L561). An
agent never writes the notebook directly; the mount is read-only.

### 3.2 Ids, originator, approval marks and alerts

| Record | Id | Notebook path |
| --- | --- | --- |
| Idea card | `I-0001` | `ideas/I-0001.md` |
| Idea note | `N-0001` | `idea_log/N-0001.md` |
| Intent | `IN-0001` | `board/intents/IN-0001.md` |
| Problem statement | `P-001` | `problems/P-001/problem.md` |
| Approach note | `A-001` | `problems/P-001/approaches/A-001.md` |
| Checkpoint | `CP-0001` | `problems/P-001/checkpoints/CP-0001.md` |
| Finding | `F-0001` | `findings/F-0001.md` |
| Report | `RP-001` | `problems/P-001/reports/RP-001.md` |
| Audit | `AU-001` | `audits/AU-001.md` |
| Review record | `RV-001` | `reviews/RV-001.md` |
| Investigation report | `IV-001` | `investigations/IV-001.md` (written lab-side, shown unedited, Plan L1000) |
| Memo | `MEMO-0001` | `memos/MEMO-0001.md` |
| Meeting | `M-0001` | `meetings/<YYYY-MM-DD>_M-0001_<slug>.md` (Section 10, item 8) |
| Postdoc request | `R-0001` | `requests/R-0001.md` |
| Question to the professor | `Q-0001` | `questions/Q-0001.md` (review R3-2) |
| Digest | `D-<YYYY-MM-DD>` | `digests/D-2026-12-14.md` |
| Handoff note | `HO-P-001`, one running note per problem | `problems/P-001/handoff.md`; each update is a new commit, so the notebook's git history keeps every version (R5-31) |
| Alert | `AL-0001` | `alerts/AL-0001.md` |
| Direction | `DIR-01` | `directions/DIR-01.md` (Phase 3) |
| Meeting figure | — | `meetings/figures/<M-id>_<n>.svg`, made lab-side (Section 10, item 10) |
| Trial (visible server), candidate's hidden run, planted run, batch, candidate, approval request | `T-000001`, `H-000001`, `L-000001`, `B-000001`, `C-<P>-01` (from Phase 2 a refinement's candidate `C-<P>-R1`), `AR-0001` | `state/` (Section 3.4). `H-` and `L-` ids are lab-internal and never shown to an agent |
| What-if scoring (Phase 2): of visible trials, and of one hidden run with a patched evaluator | `WI-0001` (the investigator's), `HW-000001` (lab-internal, never shown to an agent, like `H-`) | `state/what_if/WI-0001/`, `state/what_if/HW-000001/` (Section 5.5.7). `records.WIDTH` gains `WI` (4) and `HW` (6) |
| Pull request (Phase 2) | `PR-<n>`, GitHub's own number | On GitHub; named in decision entries and run records (Section 5.5.6) |

**Originator** [WP2b] (Plan L290; **Proposed** details). Set by the tool that creates the
item, never by an argument.

| Value | When | Counts as the professor's? |
| --- | --- | --- |
| `professor` | Created in the console | Yes |
| `professor_present` | Created by the postdoc from the professor's own words (owner, 14 Dec, C-12 (d); R5-35). Every postdoc tool that creates an item with an originator takes an optional `professor_words` (str): the sentence the professor typed that the item comes from. The lab accepts it only if (1) a tmux client of `<lab>--postdoc` had keyboard input in the last 30 minutes (`tmux -S <sockets>/tmux.sock list-clients -F '#{client_activity}'`, read outside every container) and (2) the quoted words appear in a message the professor typed in the postdoc's Claude Code transcript. Otherwise the item is the postdoc's, and the tool's answer says why. Measured in S10 (18 Dec 2026): tmux's `client_activity` moves only on a client's keyboard input (and once at attach), not on pane output, `resize-window` or `send-keys` (how the lab types); the transcript marks every typed prompt `origin.kind` `human` with a string `message.content`, the lab's own prompts included, so the lab leaves out every text that starts with `[lab]` and `FIRST_PROMPT`; tool results (where students' text arrives) have list content. The words must have at least 3 words and appear as whole words in the same order, case and punctuation kept, inside one typed text of the last 30 minutes ("freeze the encoder" is not in "unfreeze the encoder"); text the professor pastes counts as typed; only the postdoc may pass them (a student's `professor_words` is `invalid`), at most `communication.message_max_chars` characters. In a stand-in lab, tmux clients are ignored (they are the owner's): check 1 is a relay message from the stand-in in the last 30 minutes (`relay.sent`) and check 2 matches that message (Section 7). Built: `Sessions.professor_typed`, `FlowTools.originator` (the tools `write_problem_statement`, `post_idea_note` and `raise_alert`; not `ask_professor`, a question to the professor). The item keeps the accepted sentence in its lab-set field `professor_words` (problem, idea note, alert; `records.QUOTE`), which the console and the digest show beside it (**Built**) | **Yes, unless he says otherwise** (Plan L290). The digest and the console list each item beside the sentence it quotes; each item's console page has a "not mine" action, which appends an `originator_disowned` decision; the item then counts as the postdoc's |
| `stand_in` | Created in the stand-in's console (test labs) | Yes, in that lab only |
| `<agent id>` | Created by that agent's tool call | No |
| `lab_manager` | Automatic items (automatic key findings, digests) | No |

Items that count as the professor's are protected by one rule: an edit to a locked field
(Section 10, item 1), or a budget cut beyond `budget.professor_share_cut` (Phase 3), is not
applied; the tool files a `direction_change` approval request instead and returns its id
(review W32).

**Approval marks** [WP2b] (Plan L507-514). A professor's decision on a report or a finding
is one `mark` entry in the decision log, and nothing else (review W8): no approval request
is made for it. The current mark of a target is its latest `mark` entry.

| Mark | Set by | Extra field |
| --- | --- | --- |
| `accepted_by_postdoc` | Postdoc, `record_verdict` with `accept: true` | `verdict: good\|bad\|engineer\|refine` |
| `returned_by_postdoc` | Postdoc, `record_verdict` with `accept: false` | `reason` (required; review R3-11) |
| `approved_by_professor` | Console | — |
| `rejected_by_professor` | Console | `reason` (required) |
| `sent_back_by_professor` | Console | The changes asked for, stored in `reason` (required) |

The extra field is a field of the decision-log entry itself: `verdict` on an
`accepted_by_postdoc` mark, and `reason` on the marks of the table that require one
(`approved_by_professor` has none) (`records.Decision`; D-030,
`docs/design/records.qmd` Section 6).

Every `mark` entry carries `record_sha256`, the SHA-256 of the canonical encoding (Section
3.4, "Approval request subjects") of the record's author fields (the fields labelled A in
Section 3.3) and its body, so fields the lab fills later do not change it (review W27). An author
field added after Phase 1 (`refines`) is hashed only when it is set, so a record written before it
existed keeps its hash and no approval goes stale (D-132). The
hash covers a report's placeholders, not the numbers filled into them: a re-score under a
new evaluator version keeps the mark, and the report page shows the evaluator version of
the values it displays (review R3-27). The console form submits the hash it showed,
and `serve` refuses the mark if the record's hash now differs. A report is never edited
after submission: a resubmission is a new `RP` id with `revises: <RP id>`, allowed only for
a report whose current mark is `returned_by_postdoc` or `sent_back_by_professor`. An
`approved_by_professor` mark on a closing report (`stage: close`) ends its approach (D-050), not
the problem. **As built (D-279):** a problem is finished only by the professor's approval of a
`problem_finished` request, which the postdoc files with `finish_problem` (Section 5.2). Until
31 Dec 2026 the mark on a closing report also closed the problem, a rule left from the time of one
student per problem. A `sent_back_by_professor` mark resumes the same
student (C-52).

**Alert** [WP2b, Phase 1] (Plan L1274, L1079; review W9). An alert holds new trials that
could be affected by a suspected fault in shared code or data.

| Item | Rule (**Proposed**) |
| --- | --- |
| Record | `alerts/AL-<n>.md`; its fields are defined once, in Section 3.3. Who raised it is its `originator`; whether, when and by whom it was cleared is its `alert_cleared` decision entry, not a field (review R3-17) |
| Who raises | The postdoc with `raise_alert`, or the professor in the console. A student asks for one only through `request_postdoc` with reason `alert`. `serve` raises none: planted-run failures go to the owner as `planted.failed` and never become an alert (R-VIEW: planted runs are not shown) |
| Effect | While open, a new trial is held `pending` with `waiting_for: alert` (gate 10) if its commit holds a file matching `scope.paths` whose blob is the same as in `main_commit` (the suspect version), or its template uses a path in `scope.data`. Finished trials are not changed by raising it. From Phase 3, an `alert_hold` decision made in the console on the alert's page tags affected finished trials, which takes them out of the count (Section 4; review R3-23) |
| Who clears | The postdoc with `clear_alert`, or the professor in the console. Clearing appends an `alert_cleared` decision |
| How it reaches people | `alert.raised` and `alert.cleared` events: the professor audience (urgent for raised, Section 8); every agent through the `PostToolUse` hook and `lab_state` (Section 5.4) |

### 3.3 Markdown records: frontmatter [WP2b]

**Who sets each field** (review W5). Every field is labelled:

| Label | Set by | How |
| --- | --- | --- |
| A | The record's author: the agent calling the creating tool, or the professor in the console | Arguments of the creating tool |
| P | The postdoc | Arguments of a postdoc tool (for example `agree_approach`, `reply_request`) |
| L | The lab | `serve`, from lab records or as a consequence of a tool call. Snapshot values are copied at the time of writing and never updated |
| H | The professor (or stand-in) | A console form |

Each tool has its own input model (pydantic, `extra="forbid"`), separate from the stored
model, holding only the fields its caller may set: A fields for the creating tool, the named
P fields for a postdoc tool. A tool never accepts an L or H field. Test: a student's
`write_approach_note` with `status: agreed`, `student: <peer>` or `lab_api_idea_id` is
refused with `invalid`.

Every frontmatter has `id`, `kind`, `originator` and `created_at` (all L). The last change
time and the instance are read from git and the path, not stored (review W16). The
frontmatter is written only with `yaml.safe_dump` from the stored model, and no code reads
state from the body or its headings (R-SHOW, Section 7). Every L number passes R-VIEW
(Section 3.4).

Field names and nesting are as built in `autoresearch/records.py` (19 kinds, each a strict
pydantic model whose fields carry their label; `tool_input(Record, "A")` builds a tool's
input model from the labels, so there is no second list of who may write what), by ruling
of the lead agent, 13 Dec 2026 (D-030). Where revision 4 differed, the table below now
follows the code and the changelog of revision 5 names the field: compute amounts are
integer `node_hours_milli`, because a hashed record holds no float (Section 3.4,
"Canonical encoding"), and a few nested fields are stored flat (`docs/design/records.qmd`
Section 6).

| Kind | Fields; body |
| --- | --- |
| `idea_card` | A: `title`, `direction: DIR-id\|null` (null until directions exist in Phase 3), `claim`, `why`, `expected_effect: {metric, direction, size}`, `kill_criterion`, `cheapest_test`, `nearest_prior_work: [library keys]`; `title`, `claim` and the three `expected_effect` strings are one line, the other texts at most 1000 characters, all checked as agent text (R-SHOW); `professor_words` as on a problem (written from Phase 3 by `write_idea_card`; D-268). P: `status: proposed\|chosen\|parked\|dropped`, `problem: P-id\|null`. L: `lab_api_idea_id`. Body: discussion (Plan L213-214) |
| `idea_note` | A: `idea` (at most 3 lines and 600 characters; digits allowed; no line starts with `[lab]`, `[professor]` or `[stand-in]`), `prompted_by: [lab ids]` (at most 8; from Phase 2 an entry that is not a lab id may be a verified library key, `unverified_reference` otherwise; at Phase 1 a key is `not_found`), `belongs_to: P-id\|DIR-id\|"outside"`. P: `status: open\|promoted\|parked\|dropped`, `status_reason` (at most 300 characters). L: `comments: [{by, at, text ≤ 300 chars, link}]` (appended by `comment_idea_note`). Phase 1 tools: `post_idea_note` (students and the postdoc; the console's idea form calls the same writer with the originator `professor` or `stand_in`) and `set_idea_note_status`. "Taken by" (`taken_by` in `lab_state`) is derived, not stored: the approaches whose `builds_on` names the note (from Phase 2 also the intents whose `links` name it). No body (Plan L451-455, L544; console plan R3, R4, R9) |
| `intent` | A: `problem`, `text` (one line), `method_family`, `component_changed`, `data_used`, `links: [N-/I-ids]`, `preflight_answers: {id: {answer: use\|extend\|disagree\|unrelated, reason}}`, `other_problems: {P-id: {answer: addresses\|informs\|unrelated, reason}}` (every other open problem of the project; R5-23). L: `author`, `preflight_run_at`, `preflight_matches: [{id, score}]` (stored flat; revision 4 nested them under `preflight`). No body (Plan L438-441) |
| `problem` | A: `direction: DIR-id\|null`, `question`, `success_test`, `baseline`, `site`, `pool: {node_hours_milli, trials, days}\|null` (null = `budget.problem.default`, Plan L915; at most `budget.problem.ceiling`, review R3-8), `references`. P: `waits_on: [{problem: P-id, issue}]`, empty when the problem waits on nothing, set and cleared only through `set_waiting` (R5-23). L: `baseline_commit` (never changed; noise and planted runs always use it, phase2 Sec. 2.5, item 6; from Phase 2 the problem's *reference*, the commit the current-best arm runs, is derived from candidate records and `reference_change` decisions and not stored, Section 5.5.4; D-124), `lab_api_idea_id`. Whether it is finished is derived from the professor's approval of a `problem_finished` request, not stored (`Submission.closed_problems`; D-279, which replaces the closing-report rule of review R3-17). The metric is `acceptance.primary_score` and the protected files are `project.protected_files`; neither is repeated here. Body: context. `question` and `success_test` change only through an approved `AR` (Plan L281) |
| `approach` | A: `problem`, `intent: IN-id\|null` (required from Phase 2, when intents exist; review R3-10), `claim` (one line of at most 200 characters, checked by `write_approach_note`; the console shows it as the approach's one-line summary), `first_decisive_test`, `kill_criterion`, `budget_request: {node_hours_milli, trials}`, `method_family`, `component_changed`, `data_used`, `builds_on: [I-/A-/N-/F-ids]` (required, may be empty; C-15), `ablates: A-id\|null` (set for an ablation: the accepted approach it ablates, run by a fresh agent the postdoc assigns, not by that approach's student; Q-PLAN-13 (a), R5-33), `refines: "baseline"\|C-id\|null` (from Phase 2: set for the baseline's start refinement, Section 5.5.4; from Phase 3 also an accepted candidate's id, D-228; D-124), `template`, `trial_steps`. P: `status` through `agree_approach` (`agreed`) or `abandoned`. L: `student`, `branch`, `lab_api_idea_id`, `status` otherwise (`proposed` at creation, `student_choice_stands` after the objection window); "finished" is derived from the professor's mark on its closing report, not stored (review R3-17), `amendments: [{at, text, reason}]` (appended by `amend_approach`), `objections: [{at, reason}]` (appended by `agree_approach`). Body: plan (Plan L194) |
| `checkpoint` | A: `approach`, `tried` (1 to 8 lines of at most 240 characters), `best_trial_ids`, `dead_ends` (at most 8 such lines), `next_step` (at most 400 characters), `why` (why the student takes the next step; at most 400 characters); the prose together is at most 2000 characters. Digits are allowed and no line starts with `[lab]`, `[professor]` or `[stand-in]` (`records.prose`); the console shows the prose as written by the student and not checked by the lab (console plan R3, R4). L snapshots: `scores`, `budget_used`, `current_best`, `open_questions_on_own_findings`. Written in Phase 1 by `post_checkpoint`, which also writes the journal-only event `checkpoint.posted` (Section 8) (Plan L321, L371) |
| `finding` | A: `problems`, `claim` (≤ `claim_max_chars`), `category: method_works\|method_fails\|shared_code_trap\|setting_matters\|data_issue\|evaluator_issue\|other`, `key: bool`, `evidence_trial_ids` (stored flat), `affects: {problems, components, method_families}`, `not_yet_done`, `references`. P: `warranted: bool\|null`, `status: tentative\|replicated\|retracted` (through `set_finding_status`; the lab also sets `retracted` when its evidence is retracted). L: `route: none\|author\|automatic\|postdoc`, `evidence` (`n_seeds`, `n_cases`, `working_scores`, `full_rounded`; per-case values for working-evaluation trials only, C-13), `evaluator_version`, `thread_id`, `claim_released: bool` (true after the skeptic's quick check, Plan L341), `skeptic_check: AU-id\|null`, `questions: [{by, msg_id, answered}]`, `responses: {agent: {response: use\|test\|stop\|no_effect\|disagree, reason, at}}` (copied from the sealed file when unsealed) (Plan L339-365, L543) |
| `report` | A: `problem`, `approach`, `revises: RP-id\|null`, `stage: screen\|full\|ablation\|close`, `proposed_verdict: good\|bad\|engineer\|refine`, `claim`, `trial_ids`, `candidates`, `tables` (cells written as `{{T-000123:<metric>}}` or `{{C-P-01:full}}` placeholders, filled through R-VIEW, Plan L551), `references`, `summary` (≤ 5 lines and ≤ 2000 characters), `tags: {problems, components, method_families}`, `swept: [config keys]` (from Phase 2: the Hydra keys the report claims to vary, may be empty; phase2 Sec. 2.7; Section 5.5.2). From Phase 2, `claim` and `summary` hold no typed digit, as table cells (phase2 Sec. 2.8; a digit inside a word that starts with a letter is not a typed digit, Section 5.5.2). L: `pending_capabilities` (Plan L966), `review: RV-id\|placeholder` (from Phase 2 the whole-change review the lab started at submission, Section 5.5.3; whether it is still pending is derived from whether its record exists, not stored), `audit: null\|placeholder` (`placeholder` for a report written at Phase 1; from Phase 2 `null`, and whether its audit is written is read from the `Audit` whose `target` is the report, so no audit id or `pending` is stored, D-136), `checks: placeholder\|passed\|failed` (the citation, config and number checks; `placeholder` in Phase 1, Section 4.3; review R3-10), `check_findings: [{check, key, detail}]` (from Phase 2: why `checks` is `failed`, Section 5.5.2), `acks: {agent: affects_me\|no_effect}`, `affects_others` (Plan L516). Marks live in the decision log. Body: method and discussion |
| `audit` | A: `rederived: [{cell, reported, recomputed, match}]` (`reported` and `recomputed` are text, as the report and the recomputation show the value; a number is refused, D-149), `method_vs_code`, `references_checked`, `config_check`, `break_attempts`, `rerun_trial: T-id\|null`, `compute_compared: [{result: [T-id], compared_with: [T-id], equal}]` (D-210), `verdict: pass\|concerns\|fail`. L: `target: RP-/F-/C-id` (a gap-flagged candidate from revision 6, Section 5.5.2; the flag is stored once, as the candidate's `gap_flag`, and the audit refers to it through its target, so revision 5's audit field `gap_flag` is dropped), `skeptic`. An audit whose skeptic reached its limits is written by the lab (originator `lab_manager`) with `verdict: concerns` and "not finished" (Section 5.5.1). Body: reasoning (Plan L1013, L307) |
| `review` | A: `verdict: pass\|fail\|not_finished` (`not_finished` is written only by the lab, originator `lab_manager`, with one finding "not finished: <reason>"; the reviewer's `submit_review` takes `pass` or `fail` only; a review of the old form, verdict `fail` with originator `lab_manager` and a first finding starting "not finished", is read as `not_finished`; D-186), `findings: [{severity: blocker\|major\|minor, location, description, test}]`, `tests_added: [paths on branch review/RV-id]`, `vouched: [commit]` (a pass: the commits of the assignment's `commits` that it vouches for, Section 5.5.3, item 2; Q-REVIEW-1), with `severity: blocker\|major\|minor` (a `fail` needs one that is not minor). L: `tests_run: {passed, failed}` (revision 6: counted from the reviewer's own `review_test` run records, not given by the reviewer; phase2 Sec. 2.4, item 3), `commit_range: base..head`, `purpose`, `requested_by` (an agent id, or `lab_manager` for a review the lab started at a trigger; `records.Review` must accept it), `reviewer`, `recheck_of: RV-id\|null`, `voided: {by: owner, reason, at}\|null` (set only by the owner's `void-review`, Section 5.5.3, D-180). Body: notes (Plan L944-949) |
| `investigation` | A: `answers` keyed by the seven questions of Plan L993-999, `what_if_runs` (`WI-` ids and the parameters of each call), `verdict: adopt\|adopt_narrower\|reject\|not_finished` (`not_finished` only when the lab writes it at the limits, Section 5.5.1), `not_checked` (also the questions the investigator would have asked agents, which wait for Phase 3; phase2 Sec. 2.6, item 4). L: `proposal`, `fault: R-id`, `requested_by: postdoc`, `owner_only_candidates` (the number of distinct existing candidate ids the study's `what_if` calls named, which depends on no hidden state; Section 5.5.7, item 4). Written by `submit_investigation` (revision 6). Body unedited |
| `memo` | A: `refinements_underway: [{approach, reason}]`, `direction_changes_waiting: [{item, recommendation}]`. L: `period: {start, end}`, `results_table`, `refinements_ended: [{approach, reason}]` (each refinement that ended, by a report or as `abandoned`, ran a charged `agent` trial and is in no memo up to the newest one the professor marked read, which is a `digest_read` decision whose target is that memo (`records.unread_memos`, D-285), so it stays listed until the professor has marked read a memo that lists it or a later memo; the reason names the ending report and its mark, the professor's reversal, or an abandonment; D-254), `refinements_spent: {approach: milli-node-hours}`, `waiting_approvals: {item: AR-id}` (stored flat; revision 4 had each refinement's `spent` and each waiting change's `approval`) (Plan L273) |
| `meeting` | A: `type: planning\|result_review\|alert\|refinement\|fault\|key_finding\|general`, `problem: P-id\|null`, `invitees`, `figures: [{trials: [T-ids], measure}]` (professor meetings, Section 10, item 10). L: `convener`, `professor: none\|requested\|attending`, `thread_id`, `position_deadline`, `round`, `status: packet\|positions\|critique\|synthesis\|closed`, `outcome` (one line from the synthesis), `board` (the thread board's decisions and action items, copied once at closing; Section 10, item 9). Body: Packet (agenda, question, evidence), then for professor meetings the six request sections of Plan L522-527 (The ask, Why now, The decision, Supporting material, Disagreement, If you do not answer), then Positions, Critique, Synthesis, Minutes, appended in that order (Plan L529). Every agent-written section is written as a quoted block under a heading the lab writes; the "Professor's decision" section is written only by the lab from the console form, so agent text cannot create it (R-SHOW) |
| `request` | A: `reason: approach_note\|report_verdict\|blocked\|problem_change\|more_budget\|early_kill\|early_success\|overlap\|alert\|fault`, `problem`, `fields` (per reason, Plan L410-420), `links: [R-ids]`. P: `mark: warranted\|unwarranted\|null`, closing through `reply_request`, `closing_summary` (what the discussion settled: 1 to 600 characters, one line, no typed digit (a result is written as a placeholder, as in a report's table), no leading lab tag; given by the postdoc as `reply_request`'s `summary`, and required when it closes a request and when it answers a `blocked` or `more_budget` request; console plan R9). L: `student`, `judged: bool` (from the reason), `status: open\|held\|over_allowance\|answered\|closed`, `round_cap`, `extensions: [{at, reason}]`, `unresolved: bool`, `thread_id`, `dissents: [{by, at, text}]` (from Phase 2, `fault` requests only: a dissent by the postdoc or by a student of the request's problem, after the discussion or on the postdoc's case, each 1 to 600 characters with no typed digit, written by `reply_request` with `dissent`; Plan L984, L1001; Section 5.5.7). Rounds used are counted from the thread, not stored |
| `digest` | L: `period`, `facts` (Section 8, "Digest"), `memo: MEMO-id\|null`. Body: the postdoc's commentary through `write_digest_commentary`, optional (Plan L1095). "Read" is a `digest_read` decision, not a field; it holds and releases no work (R5-34) |
| `handoff` | One running note per problem. A: `learned` (what the students learned that the next agent should know), `next_ideas`, `traps_in_code` (every trick the code depends on, also commented in the code), `open_items`; together at most `communication.handoff_max_chars`. L: `student` and `approach` of the latest update, `problem` (Plan L769; owner, 14 Dec, R5-30, R5-31) |
| `move` | The postdoc's proposal that a student move to another problem (`MV-id`, `moves/<id>.md`). A: `student`, `to_problem`, `reason` (at most 600 characters, hidden-run ids masked). L: `status: open\|accepted\|declined` (the student's answer, `answer_move`), and, set on an accept: `left` (the problems the student leaves; the one rule of "left" reads the accepted moves in order, so a student that moved away and back has left nothing), `keeps_session` (a problem it leaves waits on `to_problem` at that moment; Q-PLAN-10 (c)), `notes_due` (its approaches on the problems it leaves for which a handoff note is still owed, one note for each problem) and `noted` (the approaches a note was written for after this move; an approach noted once is never owed again, so a student that moves back and away writes no second note for old work) (R5-29, R5-30; D-265) |
| `alert` | A (postdoc or professor): `scope: {paths: [globs of project files], data: [data paths]}`, `reason`. L: `main_commit` (the `main` at raise time). Raiser and clearing are the `originator` and the `alert_cleared` decision (Section 3.2) |
| `question` | A (postdoc): `text` (≤ `message_max_chars`), `links`. L: `thread_id`, `status: open\|answered\|closed` (`open` while the professor has not answered the latest message from the postdoc; `answered` after his answer; `closed` when he or the postdoc closes it). Phase 1 (review R3-2) |
| `direction` | A (the professor or the stand-in; from Phase 3 also the postdoc): `title` (one line, at most 120 characters), `goal` (at most 1000 characters). In Phase 1 the console's direction form of the owner writes it (`FlowTools.write_direction`, which accepts the originators `professor` and `stand_in`; the stand-in's console has no such form). Each change is a new record, and the current direction is the newest one the professor has not disowned (`LabView.direction`); the professor's own form takes effect at once. From Phase 3 the postdoc writes one with `write_direction`, which needs the professor's approval while the current one counts as his (Section 5.2; D-268), and changes a locked field with `amend_item` (D-237). `professor_words` is recorded as on a problem (Section 3.2). The postdoc sees the current one in `lab_state`. L: `lab_api_idea_id` (the direction's node in the_lab.api's idea graph; problems and idea cards under it are its children, review W23). Body: background. `goal` is a locked field when the direction counts as the professor's (Section 10, item 1). Phase 3 |

### 3.4 JSON records [WP2a]

**Run record** `state/runs/<id>/run.json`, written once by `submit_trial` or by `serve` for
lab-launched kinds (Plan L546):

```json
{"trial": "T-000123", "kind": "agent", "batch": "B-000045", "lab": "test-lab",
 "site": "perlmutter", "problem": "P-001", "approach": "A-003", "student": "student1-g1",
 "template": "poisson_pinn", "overrides": ["model.width=128"], "seed": 3, "steps": 2000,
 "commit": "<sha>", "branch": "idea/12", "pending_capabilities": [],
 "evaluator": {"working_commit": "<sha>", "private_commit": "<sha>", "case_set": "sel-v1"},
 "config_commits": {"lab_yaml": "<sha>", "site_file": "<sha>"},
 "template_sha256": "<sha256>",
 "data_sha256": {}, "reserved_node_hours": 0.0625, "observed_s": null, "review_required": true,
 "submitted_at": "2026-12-14T10:00:00Z", "retry_of": null}
```

`kind` is one of `agent`, `full_eval`, `locked_test`, `noise`, `baseline`, `planted`
(a private known-answer or planted method, D-019), `review_test`, `skeptic_rerun`,
`boundary_test`. The hidden kinds `full_eval`, `locked_test` and `planted` run only on the
hidden server. `full_eval` and `locked_test` runs take `H-` ids, reruns included; `planted`
runs take `L-` ids from their own sequence, so neither sequence's gaps tell an agent
anything, and no agent sees either. A `planted` run uses the problem's `baseline_commit`,
never a commit fetched from an agent clone, so it is the only kind that gets the private
methods (Section 1.3). A lab-launched run has `student: null`, and may have `problem` and
`approach` null (`records.RunRecord`; D-030). `reserved_node_hours` may stay a float,
because the run record is never hashed. `observed_s` (float or null; D-088) is the shortest clean run time
the lab had seen of the run's commit, template and steps when it was made; the job's requested
walltime is derived from it (Section 2.3, `walltime_margin`). From Phase 2 a run record also has
`comparison: {round, arm: chosen\|reference}\|null`, set only on the two batches of a refinement's
comparison (Section 5.5.4; D-124), and `pending_capabilities` lists the pull requests whose head is an
ancestor of the run's commit and not yet on `main` (Section 5.5.6).

`template_sha256` is the SHA-256 of the trial template's settings that can change a score, as the lab read them (`entry`, `image`, `seed_key`, `steps_key`, `outputs` and `data` of `templates.<name>` in `lab.yaml`; `submission.SCORED_TEMPLATE_KEYS`) and the working evaluator's path, filled where the run record is made; the console groups trials on it, with the working evaluator's commit and case set and the site file's commit, instead of on the private repository's commit (Q-UI-16, D-073). It is `null` in records written before D-073, which the console groups by `config_commits.lab_yaml`.

The run record holds the inputs that, with the commit, decide the Hydra configuration. The
plan asks for the resolved configuration and its hash (Plan L546). The lab cannot resolve it
lab-side without running the project's code (Hydra resolvers are Python), so the resolved
configuration the trial reports is kept, as untrusted, in the result record. This departs
from the plan's wording (**Proposed**, review F18).

The lab does compose a template's YAML itself, at check time and not stored: when `templates.<name>.config` is set, the config check (Section 5.5.2, item 4.3) composes it at the run's commit, with the run's overrides, seed and steps, leaving interpolations as text, so no resolver (Python) runs (D-211).

| File | Writer | Fields |
| --- | --- | --- |
| `state/runs/<id>/result.json` | `serve`, rewritten as facts arrive | Facts only, no state: `server: visible\|hidden`, `experiment_label`, `slurm_job_id`, `started_at`, `finished_at`, `exit_code`, `charge_node_hours`, `charge_source: reserved\|sacct`, `config_reported_sha256` (hash of the trial's `out/.hydra/config.yaml`, read under R-READ with a 1 MiB cap; the copy is kept as `state/runs/<id>/config_reported.yaml` for the config check, Plan L552), `outputs: [{path, sha256, bytes}]` (computed under R-READ) |
| `state/runs/<id>/scores/<evaluator version>.json` | `serve`, from the scorer's file after validating it under R-READ | `trial`, `evaluator_version`, `case_set`, `status: ok\|invalid\|failed`, `invalid_reason`, `failure` and `detail` (for `failed`: why, and the last 400 bytes of the scorer's own output as printable ASCII; for a hidden kind `detail` is hidden material, owner only), `cases: {case: {measure: value}}`, `checks: {measure: value}` (Plan L935), `outputs` (SHA-256 of every file read, so a re-score can show it read the same bytes), `scored_at`. A `failed` record never replaces an `ok` or `invalid` one (D-028; `docs/design/scorer.qmd` Sections 2 and 8) |
| `state/candidates/<P>/<C-id>.json` | `serve` | `number: i`, `level: alpha·6/(π² i²)`, `commit`, `approach`, `trials`, `best_trials`, `review: passed\|placeholder` (Section 4.3; which review covered the commit is derived from the review records, not stored), `seed_reruns: [{failed, retry}]`, `verdict: accepted\|rejected\|not_judged`, `not_judged_reason`, `statistic`, `bound`, `rule_commit`, `rounded_full_score`. From Phase 2 (Sections 5.5.2, 5.5.4; revision 6 review, finding 6): `kind: candidate\|refinement`. A refinement's final hidden evaluation has its own id form `C-<P>-R<k>` (k = 1 + the problem's earlier refinement candidates), `number` and `level` null (both stay required for kind `candidate`), the verdict `adopted\|not_adopted\|not_judged` and no acceptance test. `number` counts kind `candidate` only, so a refinement never moves a later candidate's level; `budget.problem.full_evals` counts both kinds. Also `compared_with` (the source of the reference its current-best arm ran: a `C-id`, `PR-<n>` or `baseline`; shown on the candidate's leaderboard row, Q-PLAN-2 Q6) and `gap_flag: bool\|null` (set at the verdict's release; the one place the flag is stored) |
| `state/approvals/AR-<n>.json` | `serve`, once | `id`, `requested_by` (an agent id or `lab_manager`), `created_at`, `subject` (below), `sha256` of `subject`'s canonical encoding (checked again on every read), `note` (the requester's reason, agent text, not hashed, shown under R-SHOW). The type (`large_compute\|beyond_ceiling\|direction_change\|evaluation_change\|criteria_change\|ranking_change\|hidden_patch_run`; decisions on reports are marks, Section 3.2) and the target (the record or agent the request is about) are `subject.type` and `subject.target`, stored once (`records.ApprovalRequest`; D-030). Its outcome is the `approval` decision that closes it (Section 7) |
| `state/sealed/<M-id or F-id>.json` | `serve` | `target`, `round`, `expected: [agent ids]`, `deadline`, `entries: {agent: {text, at, value}}` (`value`: a finding's response kind, *mine*, null for meetings), `unsealed_at: null\|time`. It is unsealed when every expected agent has an entry or the deadline passes; an expected agent that was replaced is not waited for and stays in `expected` (D-263) |
| `state/agents/<agent id>/resume.json` | `serve` | See below |
| `state/serve.lock` | `serve` | `host`, `pid`, `process_start` (from `/proc/<pid>/stat`), `started_at`, `sockets`, and after a takeover `took_over_from` (the replaced record) (Section 9; D-029) |
| `<agent home>/.lab/usage.json` | Agent's status-line script (untrusted) | `at`, `five_hour: {used_percentage, resets_at}`, `seven_day: {…}` (field names from PM report T7). Read under R-READ; can only pause (Section 2.3) |

**Resume record** `state/agents/<agent id>/resume.json` (Plan L783). It stores only what
cannot be derived (review L1):

```json
{"lab_api_agent_id": "<id returned by register>",
 "session_id": "6f1c2a9e-0d4b-4c51-9a7e-3b2f8d1e5c40",
 "image": "<digest>", "model": "claude-haiku-5-5", "effort": "low", "profile": "testing",
 "state": "running|paused|stopped|replaced", "stopped_mid_turn": false,
 "stop_reason": null, "last_event_seq": 4211, "restarts": 0,
 "started_at": "...", "stopped_at": null}
```

| Derived, not stored | From |
| --- | --- |
| Agent id, role | The folder name; the role is the id's prefix (Section 0) |
| Container name, clone, home | `<lab>--<agent id>` (Section 1.1); `agents/<agent id>/clone` and `/home` (Section 1.2) |
| New session or resumed one | Whether Claude Code's transcript `home/.claude/projects/*/<session_id>.jsonl` exists: `--session-id` of an existing session and `--resume` of a missing one both fail (measured with Claude Code 2.1.336 in print mode; D-029). The check is made after any old session or container of the agent is ended, so an old `claude` cannot write its transcript after it (D-164) |
| Problem, approach | The approach notes whose `student` is the agent |
| Last submitted trial | The run records |

`session_id` comes from `serve`, never from the agent's home: `serve` draws it with
`uuid.uuid4()` and passes it as `--session-id=<uuid>` (SP-cli) when the session first
starts; on every read of `resume.json` it must parse as a UUID, or the agent is not resumed
and the owner is told. `image`, `model`, `effort` and `profile` record what the session was
started with, which a later `reload` may change.

As built by package 9a (`docs/design/sessions.qmd` Section 2; D-029): the record is
validated strictly, read in at most 64 KiB, and written with the durable-write rule; a
missing, truncated, tampered or wrongly typed record stops that agent's resume and is
reported. An agent that was created and never started is `stopped` with `stop_reason`
`created`, and the cold start starts it. A start that fails leaves `stopped` with
`start_failed`, which the next cold start retries. A record that still says `running` at a
start means `serve` lost the session: it is rewritten with `stop_reason` `lab_restart` and
`stopped_mid_turn` true, so the catch-up message does not report an older stop.
`restarts` counts resumes only; a session started new again does not count. Only the
transitions of the table in `docs/design/sessions.qmd` Section 2.1 are written; `replaced`
is final.

**Approval request subjects** (**Proposed**; review R3-1). `subject` is always
`{type, target, base, change}`. `base` pins the state the request was made against, and
`change` is what would be done; neither ever holds a running total (an allocation used, a
pool spent), which moves when a reserved charge is corrected (Section 2.5).

| Type | `target` | `base` | `change` | Check before acting (Section 7) |
| --- | --- | --- | --- | --- |
| `large_compute`, from gate 9 | The approach (`A-id`) | The approach's `record_sha256` | `{trials, reserved_milli}`: the batch's stable inputs, per trial `{template, overrides, seed, steps, commit, nodes, gpus, walltime_s}`, sorted by `json.dumps(trial, sort_keys=True)` (`records.batch_change`, the one place that sorts; not the canonical encoding, whose separators differ), and the batch's reserved size in milli-node-hours | Rebuild from the pending batch; equal hash → submit |
| `large_compute`, from `allocate_budget` | The student's agent id | The problem's `record_sha256` | `{problem, node_hours_milli, trials}` of the allocation | Rebuild from the pending allocation; equal → apply |
| `beyond_ceiling` | The problem (`P-id`) | The problem's `record_sha256` | The requested pool `{node_hours_milli, trials, days}`; from Phase 2 also `review_node_hours_milli`, node-hours added to the problem's `budget.review` (`extend_pool`, Section 5.5.1) | Rebuild; equal → apply |
| `direction_change` | The item whose locked field or professor share would change | The item's `record_sha256` | The proposed field values, or the allocation that would cut the share | Rebuild from the current record; a changed record gives a different `base`, so the request closes as `stale` |
| `evaluation_change`, `criteria_change`, `ranking_change` | The record that asks (a fault request, a report, a problem) | Its `record_sha256` | `{proposal}`: the proposal text; from Phase 2, when filed by `propose_change`, `{proposal, parameters, study: IV-id, withdrawn: bool}` (Section 5.5.7) | None: the owner carries out an approved change by a commit to the private repository (Plan L1002), so the only check is that the request is still open |
| `hidden_patch_run` (Phase 2; owner only, Q-TRUST-6 (c)) | The study (`IV-id`) | The patch's SHA-256 | `{problem, patch_sha256, working_commit, evaluator_tree}`: `working_commit` is `project.working_evaluator.commit`, and `evaluator_tree` the git tree hash of the private repository's `evaluator/` (`git rev-parse HEAD:evaluator`), so a commit there that leaves the evaluator alone (a `lab.yaml` edit) does not make the approval stale (revision 6 review, finding 21) | Rebuild: the patch file still has that hash, and the working commit and the evaluator's tree are unchanged; equal → run the patched evaluator on the problem's hidden runs (Section 5.5.7) |
| `problem_finished` (D-279) | The problem (`P-id`) | The problem's `record_sha256` | `{reports}`: the ids of 1 to 20 reports of the problem that ended an approach (an approved closing report, or a report the professor rejected) | None: nothing is carried out. The approval is itself the decision: `Submission.closed_problems` is the set of targets of the requests of this type whose decision is `approve` |

**Canonical encoding**, used for every hash in this document (`sha256` of a subject,
`record_sha256`): `json.dumps(obj, sort_keys=True, separators=(",", ":"),
ensure_ascii=False).encode("utf-8")`. No floats: node-hours are integer milli-node-hours
(`node_hours_milli`, in every hashed record; ruling of the lead agent, 13 Dec 2026), times
are integer seconds. Floats, tuples and non-string keys are refused, not converted, and
pinned hashes in the tests catch any change of the encoding (`records.canonical_sha256`;
D-030). Tests: (1) change a problem's field after a `direction_change`
request on it and show that its approval closes as `stale`; (2) cancel and resubmit a batch
with identical inputs, and correct the charge of the student's earlier trials, and show that
the rebuilt hash still matches.

`lab_api_agent_id` is the only place the the_lab.api id of an agent is kept; the proxy maps
the lab id to it (Section 6, "Registration"). The `lab_manager` identity is not an agent, so
its id is kept in `state/lab_manager_api_id`, not in a resume record (ruling of the lead
agent, 13 Dec 2026; D-029). On resume the agent receives one catch-up
message, returned by the `SessionStart` hook for the `resume` source
(`GET /lab/v1/hooks/session_start`, Section 5.4; review R3-13), built, through R-VIEW, from `state/events.jsonl` entries after `last_event_seq`:
trials that finished, findings and retractions, mark changes, and alerts (Plan L783, S8).
As built by package 9a, the message first says when and why the last stop happened, whether
it was mid-turn and how many times the session was resumed, and ends with "Call mcp__lab__lab_state
to see where things stand"; plain text, at most 8 KiB (`docs/design/sessions.qmd` Section 6).

**Decision-log entry** (`notebook/decisions.jsonl`), one JSON object per line, appended only
by `serve`:

| Field | Type | Meaning |
| --- | --- | --- |
| `seq` | int | Strictly increasing |
| `at` | time | |
| `kind` | `approval`, `mark`, `direction_decision`, `method_disagreement`, `refinement_reversal`, `digest_read`, `originator_disowned`, `budget_allocation`, `pool_extension`, `allowance_restore`, `acceptance`, `alert_cleared`, `alert_hold`, `config_reload`, `capability_rejected`, `takeover`, `waiting`, `problem_move`, `refinement_skip`, `approach_stop` (by the professor or the stand-in, `target` the approach, `value` what it spent; Section 7), `priority` (by the professor or the stand-in, `value: {order}`; Section 7), `reference_change` (Phase 2, by `lab_manager`: an adopted refinement or a shared bug fix became a problem's reference, Section 5.5.4), `review_voided` (Phase 2, by `owner`: `target` the review, `reason`; Section 5.5.3, D-180) | A finding's status lives in its record only (review W16); the postdoc's verdict on a report is its `accepted_by_postdoc` or `returned_by_postdoc` mark (Section 3.2). Writers: `budget_allocation` and `pool_extension` by `allocate_budget` and `extend_pool`, and `budget_allocation` also by the lab for a cross-problem refund (R5-24); `direction_decision`, `refinement_reversal`, `allowance_restore` and `alert_hold` by the console from Phase 3, when their forms exist (review R3-28) |
| `by` | `professor`, `stand_in`, `postdoc`, `lab_manager`, `owner` | `owner` for the owner's commands (`config_reload`, `takeover`), which differ from the stand-in's in a test lab (review W32) |
| `target` | id | |
| `value` | kind-specific | For `approval`: `approve`, `reject`, `send_back`, or `stale` (written by `lab_manager` when the action changed before it was applied, Section 7). For `mark`: the mark name (its extra field is `verdict` or `reason`, below). For `alert_cleared`: nothing beyond `by`, `at` and `target`, which are the alert's clearing. For `acceptance`: `{verdict, rounded_full_score}` only, through R-VIEW; the statistic and bound stay in the candidate record. For `reference_change`: `{commit, source: C-id\|PR-<n>}`, target the problem |
| `reason` | str | Required for every professor `reject` and `send_back`, every `rejected_by_professor`, `sent_back_by_professor` (holding the changes asked for) and `returned_by_postdoc` mark, and every `alert_cleared` |
| `verdict` | `good`, `bad`, `engineer`, `refine` | On an `accepted_by_postdoc` mark only (D-030) |
| `request_sha256` | hex | On `approval` only: the `sha256` of the request approved (Section 7) |
| `record_sha256` | hex | On `mark` only: the hash of the record version judged (Section 3.2) |

**Event** (`state/events.jsonl`): `{seq, at, event, severity: info|warn|urgent, subject: id,
summary (≤ 200 chars), links: [notebook paths], data: {...}}`. Trial state changes are
events too (`trial.state`, with `data: {state, failure}`), so one journal feeds pings,
catch-up messages, digests and the trial state (Section 4). An event that carries a hidden
evaluation says so with `data.hidden: true` (Section 8, "Hidden class"; D-030). Events are
lab-internal; what reaches an agent from them passes R-VIEW.

**R-VIEW: the one path from lab state to agents** (**Proposed**, review F11; Plan L1037;
C-11, C-13). Every value that leaves `state/` toward anything an agent reads goes through one
function in `serve`. That covers tool results, every notebook record and `decisions.jsonl`
(and so their git history), filled report placeholders, catch-up messages, hook context and
the event summaries those carry.

| Source | What R-VIEW returns |
| --- | --- |
| Visible-server runs | Everything in the run, result and score records, scores per case included (C-13) |
| `full_eval` and `locked_test` runs | Per candidate only: `under_evaluation` until its last hidden run ended, or until the first release time after that when `evaluation.verdict_release_minutes` is set, then the verdict (`accepted`, `rejected` or `not_judged`, with no reason) and the overall full-evaluation score rounded to a multiple of `acceptance.delta` (C-11). No run ids, no per-run status, no "in flight", no rerun ids; nothing per run, per case or per seed; no statistic, bound, overrides, log, output or measured charge. Agent-visible counters charge each hidden run at its reserved size |
| `planted` runs | Nothing. Their existence is not shown: no id, no event, no alert, no charge (`budget.lab_checks` is not shown). Their failures go to the owner only (`planted.failed`, Section 8) |
| Placeholders | `{{T-id:<metric>}}` for a visible run; `{{C-id:full}}` for a candidate's rounded overall score. Any other placeholder naming a hidden run is refused with `unresolved_placeholder` |

**Hidden runs' logs and outputs** (ruling of the lead agent, 13 Dec 2026; D-028). A hidden
run's `stdout.log`, `stderr.log`, `out/` and the scorer's own output (a `failed` score
record's `detail`, `scorer.log`) can hold hidden case data, because agent code read the
hidden inputs and the hidden evaluator ran on them. So R-VIEW applies to every later view of
an `H-` or `L-` run's logs and outputs, not only to its scores: no tool, record, message,
hook, ping or console page that an agent (the stand-in included) reads shows any part of
them. `scoring.agent_view(kind, record)` is the one function that decides which score
records may be passed on: a visible run's whole record, nothing of a hidden kind, and
nothing for an unknown kind or a non-`T-` id (it fails closed; `docs/design/scorer.qmd`
Section 7). Every caller that carries a score record calls it first.

A candidate's two job slots stay reserved until its runs' reserved walltime has passed
(Section 4), so no wait an agent sees depends on how long a hidden run took.

**Residual leak, accepted** (review M3). Agent code in a full evaluation reads the hidden
inputs by design (Plan L238), and can still signal through what agents see. Per candidate,
beyond the rounded score the plan accepts (*my estimate, an upper bound, not measured*):

| Channel | Bits per candidate |
| --- | --- |
| Verdict, including `not_judged` | ≤ log₂ 3 ≈ 1.6 |
| When the verdict arrives: with `verdict_release_minutes` = m, an evaluation spanning at most W release times shows at most log₂ W bits; with `null` (the default) the finish time itself shows, about log₂ of the number of distinguishable finish times | ≤ 2 for m = 60 and evaluations under 4 hours; more with `null`, accepted by the owner (Q-SPEC-1) |
| Pool charge granularity: the visible pool grows by one reserved size per hidden run started, so the number of seed reruns (0 to 2k) shows | ≤ log₂(2k + 1) ≈ 4.4 for k = 10 |

That is at most about 8 bits per candidate and about 80 bits per problem at the limit of 10
candidates (an estimate, not a measurement). A longer release interval removes up to 2 bits
per candidate but slows every student to one verdict per interval; the lead set h = 1 for
Phase 1, where trials take minutes, and asks the owner in Q-SPEC-1. Each failure-based bit also costs the student its candidate.

**Decision-log timing** (review W21). An `acceptance` entry for a candidate is appended and
committed only at the release time that makes its verdict visible, never when the hidden
run ends, so neither the entry's `at` nor its git commit time shows how long the hidden runs
took. The same holds for any notebook record whose content depends on a hidden run.

**Who else R-VIEW covers.** The stand-in professor is an agent, so everything it reads (its
console, its inbox, the notebook) passes R-VIEW too (Section 7).

**Hidden runs carry approach ids** (console plan R1). `nominate_candidate` gives both arms of a hidden evaluation an
approach id (the challenger's, and for the incumbent's arm the approach of the current best, often another
student's), and a rerun keeps it; lab runs (`locked_test`, `planted`) have a problem and no approach. So
`Submission.approach_trials(approach, kinds)` is the one source of "the trials of an approach": the summary rule and
the Stop gate pass `{"agent"}`, every page of either console passes `VISIBLE_KINDS`, and the console's `tail` and
`series` reads (Section 9, R-READ step 8) are made only of the files of those runs. A test plants hidden runs of a
live approach and of the incumbent's, and asserts that refusal texts, Stop decisions, counts, charges, `summary_due`
and every page of the stand-in are the same as in a lab without them (except the pool figure, Q-BUDGET-2).

Test: after a full evaluation in the test lab, search the notebook working tree and its git
history, the catch-up messages, every tool result and the stand-in's console pages and
inbox for any per-case, per-seed or unrounded full-evaluation value, and for any `H-` or
`L-` id; and check that every `acceptance` entry's commit time is a release time. The entry's `at` and its notebook commit's author
and committer dates are the release time R that `TrialTools.released()` returns, not the wall clock of the step that writes it; digest
times lie on the same grid, so the entry always falls in a digest not yet built (D-150).

## 4. Trial lifecycle and trial outputs [WP2a]

A trial's state is the last `trial.state` event for it, and nothing else: `result.json`
holds facts, and the the_lab.api experiment status is an input `serve` observes (review
F19). Required states are those of Plan L1265; `rejected`, `cancelled`, `failed`, `invalid`
and `submit_unknown` are **Proposed** side states. A batch's experiment carries
`meta.lab_batch_id` and `meta.lab_attempt` (1 for the first submission of the batch, one
more for each later one); the lab's meta keys avoid the reserved names of `deps.py:130-147`.

| From | To | When | Triggered by |
| --- | --- | --- | --- |
| (none) | `pending` | `submit_trial` passed gates 1 to 4 (Section 5.3) and wrote `run.json`; or `serve` created a lab-launched run | Caller of `submit_trial`; `serve` |
| `pending` | `approved` | No hold remains: approval (gate 9), student job slot, `jobs.total_max` and candidate reservations (rule 6), the site's QOS limits, pack wait, queue hold, alert hold, site ceiling, usage pause. Every hold, including Slurm's own limits, is `pending` (D-014's pending list) | `serve`; the professor's approval in the console for gate 9 |
| `pending` | `rejected` | Professor rejected or sent back the approval request (Section 7) | Console |
| `approved` | `queued` | The batch's experiment (`POST /api/v1/ideas/{id}/experiments`, `routes/experiments.py:219`; initial status `pending`, `store.py:600`) was created and started, and the_lab.api reports it submitted with a job id and without `meta.slurm_submit_unknown` | `serve`, observing the_lab.api |
| `approved` | `pending` | The P3 patch marked the experiment `failed` with a Slurm QOS or association limit error. The next submission is a new attempt (D-014) | `serve`, observing |
| `approved` | `failed` | P3 marked the experiment `failed` with any other error. `failure: submit_error` | `serve`, observing |
| `approved` | `submit_unknown` | The experiment is `running` with `meta.slurm_submit_unknown` (P3: `sbatch` timed out, was killed, or the link dropped) | `serve`, observing |
| `submit_unknown` | `queued` | P3 found the job and monitors it as usual | `serve`, observing |
| `submit_unknown` | `failed` | P3 failed the experiment after its two looks. `failure: submit_lost`; automatic retry (rule 2) | `serve`, observing |
| `submit_unknown` | `cancelled` | A cancel was requested while the submission was unsettled, and P3 then failed the experiment (no retry). If P3 instead finds the job, the trial goes to `queued` and the cancel is applied there | `serve` |
| `queued` | `running` | The trial's supervisor wrote its `started` file (Section 4.1) | Job script, observed by `serve` |
| `running` | `finished` | The supervisor wrote `exit` with `exit_code` 0 | Job script, observed |
| `running` | `failed` | `exit` with a nonzero code (`failure: nonzero_exit`) | Job script, observed |
| `queued`, `running` | `failed` | The experiment ended and the trial has no `exit` file. `failure: walltime` if Slurm reports a time limit, `node_fault` if it reports a node failure, `job_lost` if its state starts `CANCELLED`, `FAILED`, `PREEMPTED`, `BOOT_FAIL` or `DEADLINE` (states a trial cannot produce; a lab fault, retried once and not charged to the student; Q-CHARGE-1, D-073; [Slurm job state codes](https://slurm.schedmd.com/sacct.html#SECTION_JOB-STATE-CODES)), otherwise `no_exit` (for example `COMPLETED` or `OUT_OF_MEMORY`: charged to the student) | `serve`, observing |
| `finished` | `scored` | `serve` wrote a score record with `status: ok` for the current evaluator version | `serve`, after the scorer |
| `finished` | `invalid` | Score record `status: invalid` (missing output, wrong format, shape, units, size, too many files, a link, a hard-linked or non-regular file in `out/`, an output the trial made unreadable, removed or swapped during the read, a non-finite score from finite outputs, or the evaluator's `ValueError`). **Rule** (D-028): a failure the trial can cause is `invalid`, never `scorer_error`, because `failed` is not charged, is retried and pages the owner | `serve`, after the scorer |
| `finished` | `failed` | The scorer crashed, timed out (`evaluation.scorer_timeout_minutes`) or wrote no valid file, twice (`failure: scorer_error`, raises `scorer.failed`; only faults of the lab or the evaluator, such as `EIO` or an evaluator exception other than `ValueError`); or R-READ timed out twice on the trial's files (`failure: lab_io`). Both are lab faults: not charged to the student | `serve` |
| `scored` | `reviewed` | The trial's commit is covered: it lies in a range with a passed review (C-31) and in no range with a failed one (Section 5.5.3, item 2), whenever that review is submitted: until then the trial is exploratory, and it counts once a later review covers its commit (owner, Q-TRUST-7 (b)). Only `agent` trials move; hidden runs stay `scored`. In Phase 1, an automatic placeholder pass (Section 4.3) | `serve` on a review record |
| `reviewed` | `counted` | No blocking tag (`capability_rejected`, `refinement_reversed`, `under_review`, `alert_hold`, and from Phase 3 `built_on_rejected` and `underived`; D-238) and the approach is the one the run record names | `serve` |
| `counted` | `reviewed` | A blocking tag is applied later (Plan L531, L965) | `serve` on a professor decision |
| `pending`, `approved` | `cancelled` | `cancel_trial`, a reversal, or a budget stop by the professor, before the batch's experiment exists. The trial is removed from its batch; a batch left empty is dropped | `serve` |
| `queued` | `cancelled` | Same causes, job not yet at this trial's step. The trial is removed: `serve` writes `trials/<id>/cancel`, and the trial's supervisor skips a step whose `cancel` file exists. If every trial of the batch is cancelled, `serve` cancels the experiment through the_lab.api | `serve`; job script |
| `running` | `cancelled` | Same causes, step running. The step is cancelled: the trial's supervisor, which checks its `cancel` file every 30 s, runs `podman-hpc kill <container name>` at every check until the step ends; the other steps keep running. Measured by WP5: `SIGTERM` to the step's `srun` ends the step but leaves the container running, and a kill sent before the container exists (up to about 30 s after the step starts) fails, hence the repeat (D-027; `docs/design/trials.qmd` Section 7). The trial's share of the job is charged as usual | `serve`; job script |

Rules (**Proposed** unless cited):

1. **No Slurm requeue.** The P-patch set replaces `#SBATCH --requeue` (`executors/slurm.py:646`)
   with `--no-requeue`. A trial runs at most once.
2. **Retries are new trials.** A retry gets a new id of the same letter as the run it retries (`T-`, `H-` or `L-`) and a run record with `retry_of` naming that run. **Departure to fix:** `records.RunRecord` types `retry_of` as a `T-` id only, so a hidden rerun cannot be recorded yet; `records.py` must accept a `[THL]-` id of the run's own letter (ruling of the lead agent, 13 Dec 2026; issue filed by the lead). `serve`
   creates one automatically only after `node_fault`, `job_lost`, `submit_lost`, `scorer_error` or
   `lab_io` (not charged to the student, Plan L886) and for a candidate's failed seed (below).
   Other failures are the student's to resubmit. A failed trial is retried only once no other trial of its batch is in
   flight (`IN_FLIGHT`), so the failures of one batch, which arrive passes apart, retry as one batch (D-176).
3. **One settler of uncertain submissions** (review H3). WP4's P3 reconciliation (WP4 design,
   "Patch 4") is the only code that decides whether an unconfirmed submission exists. `serve`
   runs no query of its own and only maps the experiment's status and meta to trial states.
4. **Attempts.** A batch gets a new experiment (attempt + 1) only after its previous attempt is
   `failed`. Cold start reconciles on the highest attempt (Section 9).
5. **Cancelling inside a packed batch** follows the three `cancelled` rows above; a cancel
   never kills sibling trials. A cancel of a `submit_unknown` trial is recorded at once and
   applied when P3 settles.
6. **Candidate reservation** (review H4). Nominating a candidate reserves the two job slots its
   challenger and current-best jobs need, in `jobs.total_max` and in the QOS running limit
   they use. While a reservation is unfilled, no new student job is submitted; the pair is
   submitted when both slots are free. When `evaluation.verdict_release_minutes` is set,
   the slots stay reserved until each job's reserved walltime has passed, even if the job ends
   sooner, so no wait shows the finish time (Section 3.4); with `null` they are freed with the
   verdict, which shows the finish time anyway (lead agent, R5-36, changed by R5-43: the slots
   were freed when the jobs ended). If one job of the pair is
   accepted and the other's submission fails or goes back to `pending`, `serve` cancels the
   accepted one through the_lab.api and both wait again under the same reservation; a job that
   already runs in Slurm is left alone. Seed
   reruns of a candidate use the same rule: a rerun is one job in its arm's reserved slot, at
   most `RERUNS_PER_ARM` (1) per arm, so with the key set the slots are held for
   `(1 + RERUNS_PER_ARM)` reserved walltimes; a further failure gives `not_judged` (R5-43).
7. **Terminal states** are `rejected`, `cancelled`, `failed` and `invalid`. `reviewed` and
   `counted` are resting states that move only on a tag.
8. **One list, tested.** WP4 encodes the table as one list of `(from, to)` pairs. The test
   checks that only listed transitions happen and that every non-terminal state has an exit,
   and it plays these cases: cold start finding the highest attempt `failed`, `pending`
   (created, never started), `running` with `meta.slurm_submit_unknown`, or started; cold
   start with several attempts of one batch; `submit_unknown` settled both ways, with and
   without a cancel request; cancelling a `pending`, a `queued` and a `running` trial of a
   four-trial batch (siblings unaffected); a candidate pair competing with student jobs for
   the cap, and a pair with one job refused; cold start with a leftover scorer container and
   leftover hidden copies.
9. **Settling a batch** (revision 6; phase2 Sec. 2.4, item 2; D-123). From `lab.phase` 2 only;
   at phase 1 `submission.SETTLED` and `Submission.record_state` stay as built (revision 6 review,
   finding 17). The states that settle an `agent` trial's batch for the summary rule (`submission.SETTLED`, Section 5.3, gate 6) are the
   terminal states and `scored`, `reviewed` and `counted`, because with real review a trial on an
   unreviewed commit rests in `scored`. A trial settles its batch only on its **first** move from an
   unsettled state into a settled one (`Submission.record_state`); a later move between settled
   states (`scored` to `reviewed` to `counted`, or `counted` back to `reviewed` on a tag) settles
   nothing, so a student owes one summary per batch, also after a cold start's replay of the
   journal. Test: at phase 2 a batch whose trials go `scored`, `reviewed`, `counted` asks for one
   summary; at phase 1 the built behaviour is unchanged.

**Failed seeds in a candidate** (review F8). `acceptance_test` refuses non-finite and
non-positive scores and masked arrays ("a missing score is a failure",
`autoresearch/acceptance.py:179-193`), and it is not changed. The acceptance-rule guide
("Dropping failed seeds") requires that a failed seed count against the candidate. So:

1. A **challenger** seed that fails because of its own code (its trial ends `failed` with
   a code error, or `invalid` because the scorer refuses its score, for example NaN) ends the
   test at once: the candidate's other hidden runs are cancelled and it is `not_judged`, with
   no rerun (owner, 14 Dec, Q-SPEC-1: "If a seed fails ... the test should end"). A failure
   that is not the code's fault (node failure, preemption, a lab error), and any failure of a
   **current-best** seed, is rerun once, as a new hidden run with `retry_of` (recorded in the
   candidate's `seed_reruns`; its `H-` id is never shown, Section 3.4). These two cases
   are the owner's answer to Q-SPEC-2 (14 Dec, "As stated"; R5-37).
2. If the rerun also fails, the candidate is **not judged**: `verdict: not_judged`, with the
   reason kept lab-side. It cannot be accepted, its full evaluation counts against
   `budget.problem.full_evals`, and no test is run, so its alpha-spending number is not used
   (my reasoning: alpha is spent only by a test that is performed).

Re-scoring after an evaluator change writes a new score record; the state does not move back,
and each decision keeps the evaluator version it used (Plan L1003). the_lab.api statuses
`pending`, `queued`, `running`, `completed`, `failed`, `cancelled` (`store.py:600`,
`runner.py:551`, `:686`) belong to the batch experiment; per-trial state comes from the
trial folders (audit §2, P12).

### 4.1 Batch job and trial folder [WP2a]

One batch is one Slurm job: one the_lab.api experiment at one commit, of at most `gpus_per_node` trials with the same template and steps (a candidate's hidden batch holds all of one arm's runs in one job, run in turns; Section 4, rule 6),
whose script starts one `srun` step per trial (P12; audit §2 says this needs no patch). A `submit_trial` call is not a batch: the lab
splits it into batches and packs trials of several calls by submission order and `packing.wait_minutes` (Section 2.3); it does not try to keep
the arms or seed pairs of a comparison together (they may or may not share a batch), and different commits never share a batch. A "comparison batch" (Section 5.3) is likewise one
`submit_trial(..., comparison: true)` call whose arms run in batches of their own (D-191). The lab writes the script; agents never do,
and no string an agent supplied appears in it (review F5). Everything per trial lives in a
lab-owned folder outside the_lab.api's job folder, so `serve` can write a trial's inputs
before the job exists.

```
<remote_base>/<instance id>/<label>/          the_lab.api job folder (never mounted into any container)
  wrapper.sh, script.sh, script.log           the_lab.api; the script prints one JSON line
                                              {"lab_batch": "B-000045", "trials": 4} and exits 0;
                                              the_lab.api reads that line as the experiment's
                                              metrics ({"trials": 4}; the batch id is not a
                                              number and is not kept) and deletes it from
                                              script.log (docs/design/trials.qmd Section 7)
  worktree/                                   checkout at the batch commit (slurm.py:836-838)

<sa>/labs/<lab>/trials/                       lab-owned; the job script's working folder
  <T-, H- or L-id>/                           lab-owned, mode 0700
    inputs.json   serve, before submission:   {template, image, entry, workdir, overrides,
                                               seed_key, seed, steps_key, steps, outputs};
                                               overrides as a mapping key -> scalar (D-027)
    cases/        serve: hidden case inputs (full_eval, locked_test); removed after scoring
    methods/      serve: planted-method copies (planted only); removed after the run
    cancel        serve: present if the trial was cancelled after submission
    started       supervisor, before srun:    {"at", "host"} (a step sees only its own GPU,
                                               numbered 0, so no device is named)
    exit          supervisor, after srun:     {"at", "exit_code", "elapsed_s"}
    stdout.log, stderr.log                    the step's output, including srun's and podman-hpc's
    out/                                      the only folder the trial container can write
    score/        serve: eval/ and refs/ copies; result/ for the scorer's one file; removed after
```

| Rule | Detail (**Proposed** unless cited) |
| --- | --- |
| Script | After the_lab.api's preamble block it records the checkout's path (`code="$(pwd -P)"`, the folder mounted at `/work`) and then runs `cd <sa>/labs/<lab>/trials`, so it never runs in the agent's checkout, where the wrapper leaves it (`executors/slurm.py:713-750`; review M4). No `export` line at all, because the_lab.api hoists `export` lines above the preamble (`deps.py:350-371`, audit §2 item 3; `trial.build_script`). Programs by absolute path; any Python on the host runs as `job_python -I` (C-72; audit §2). Contains only lab-generated values: paths, ids matching `[A-Za-z0-9._/-]+`, and the site's flags, each quoted with `shlex`; the trial image (which holds `:` and `@`) appears only in `inputs.json`, never in the script. Starts one **supervisor** per trial in the background (`job_python -I trial.py step ...`, `trial.run_step`), waits for all of them and exits 0, so one failed trial never fails the batch (audit §2 items 1 and 2). Each supervisor writes `started`, runs one `srun --ntasks=1 --nodes=1 --gpus=1 --exact --export=PATH=/usr/bin:/bin,HOME=<podman_scratch>,SCRATCH=<podman_scratch>,USER=<owner>` step (values set by `trial.podman_env`, not taken from the job's environment, whose `HOME` and `SCRATCH` are the owner's; Slurm adds its own `SLURM_*` and `CUDA_VISIBLE_DEVICES`), checks the trial's `cancel` file every 30 s (Section 4, `cancelled` rows) and writes `exit`. WP5 moved this logic from shell to Python, because JSON written from shell needs quoting and the Python is testable with fakes (D-027; `docs/design/trials.qmd` Section 7) |
| Step output | Each step's stdout and stderr, including `srun`'s and podman-hpc's own messages, go to the trial's `stdout.log` and `stderr.log`, never to `script.log`. Reason: the runner fails the whole experiment when `script.log` holds an `Error:` line (`runner.py:1711-1740`), and podman prints such lines |
| Launcher | The trial container runs `<entry[0]> /opt/lab/run_trial.py`. The launcher reads `/run/lab/inputs.json` and executes `entry` + overrides + `<seed_key>=<seed>` + `<steps_key>=<steps>` + `hydra.run.dir=/out` as an argument list, never through a shell, starting in `/work/<workdir>`. The launcher is `autoresearch/trial.py` itself, mounted read-only. It renders the overrides through the same checking function again, so `inputs.json` is safe on its own (`docs/design/trials.qmd` Section 4); revision 4 said it did not check them again (review M4) |
| `started`, `exit` | Written by the trial's supervisor, outside the trial container, with `trial.write_durable` (the durable-write rule of Section 9: temporary file, `fsync`, rename, `fsync` of the folder). They are the trusted per-trial state |
| `out/` contents | The files named by `templates.<t>.outputs.files`, in `npy`, `safetensors` or HDF5 without object types; pickle and ordinary PyTorch checkpoints are refused (Plan L620). Phase 1 accepts `npy` only: the scorer parses `.npy` itself (no `np.load`, no pickle, value types at most 8 bytes wide). The test problem writes `prediction.npy`, one plain array rather than an `.npz` archive, whose file size does not bound what it unpacks to (D-027, D-028). Also `train_log.jsonl` (one line per logged step: `step`, `loss` and any training measures) and Hydra's `.hydra/config.yaml`. An offline W&B folder may be written but is never read by the lab; the lab uploads its own numbers instead (`wandb` in Section 2.3, D-072), the curves from `train_log.jsonl` through the bounded `series` read. Everything in `out/` is untrusted input (Plan L615), read only under R-READ |
| Size | `templates.<t>.outputs.max_bytes` per trial (default 2 GiB) and the R-READ listing limits; more makes the trial `invalid` |
| Scorer | Runs in its own `--network=none` container on the login node, started by `serve`, one at a time (a limit separate from the fetch container's; a file lock in the trials folder), from copies staged in `score/` (Section 1.3), in a Python process (`<entry[0]> -I -B /opt/lab/scorer.py`, the trial image's Python) that never imports agent code (Plan L601). It takes its request on standard input, reads `/in` under R-READ, calls the problem's `evaluate(arrays, trial, refs)` (a `ValueError` means an invalid trial) and writes one file to `/result`; `serve` validates it under R-READ (one file, at most 1 MiB, strict JSON, naming this trial, evaluator version and case set) and writes the score record. A run longer than `evaluation.scorer_timeout_minutes` is ended with `podman-hpc rm --force --time=0` by name, and `run --replace` clears a leftover container (D-028). **Image** (ruling of the lead agent, 13 Dec 2026; D-028): the scorer runs in the trial's own image, the one place the project's libraries are pinned, and loads that image's `site-packages`. This is safe only while trial images come from the lab's templates (`templates.<t>.image`, built by the lab). Before templates let agents choose images, the lab must give the scorer an image of its own. Until `serve` calls it from the R-READ reader child, reading the result in `serve`'s process and the `rm` call without a timeout can block `serve` (the former issue `scoring_can_block_serve`, since fixed (decision log)). Reason for the login node: a scoring job per trial would double the Slurm jobs against `jobs.total_max` = 4 and the debug limits, and add Slurm queries (Section 4.2). Scoring that needs a GPU is a Phase 2 open point (Section 12) |
| SCRIPT_GUARD | the_lab.api prepends a guard that exits unless `THE_LAB_TOKEN` is set (`deps.py:74-79`). After D-021 the token authenticates nothing; WP4 keeps the wrapper setting it so the guard passes (WP4 design, "Patch 5") |

### 4.2 Where trial and job state come from [WP2a]

the_lab.api's job callbacks are removed (D-021), so nothing reports from compute nodes
over the network.

| Fact | Source | Read by, how often |
| --- | --- | --- |
| Job submitted, unconfirmed, running, completed or failed | the_lab.api experiment status and meta, which the patched executor fills from its shared `squeue --me` and `sacct`, each reused for `query_interval` (WP4 design, "Patch 3") | `serve`, through the adapter; it runs no Slurm command of its own |
| Trial started, trial exit code | `started` and `exit` files in the trial folder, under R-READ | `serve`, every 30 s, filesystem only |
| Training progress shown to agents | Last line of `out/train_log.jsonl`, visible-server runs only, under R-READ | `get_trial`, on request |
| Error output shown to agents | Last 50 lines (at most 8 KiB) of `stderr.log`, visible-server runs only, under R-READ (review F15) | `get_trial`, on request |
| Charge | The elapsed time and node count from the_lab.api's shared `sacct` for the finished job (WP4 exposes them per experiment) | `serve`, when the experiment ends |
| Scores | Score records | `serve`, after the scorer exits |

**Slurm rate limit** (review H2; WP4 implements it). The limit is 2 commands per minute
averaged over 5 minutes (Plan L910), that is at most 10 commands in any 300-second window,
for the whole instance.

1. **One limiter.** In the patched the_lab.api, every `squeue`, `sacct`, `sbatch` and
   `scancel` passes through one function. It keeps a log of the start times of the last N
   commands in one file under `flock`. Before a command starts, it waits until fewer than N
   of them fall in the last W seconds, then records the new time. N and W come from
   `THE_LAB_SLURM_RATE` (`N/W`), which `serve` sets from the site file's `slurm_rate`
   (`10/300`) when it starts both servers, together with the log file's path in the sockets
   folder. Both servers share the file. A sliding log enforces "at most N in any W seconds"
   exactly; the token bucket of revision 1 allowed 20 (review H2).
2. **Wait before the timeout.** The wait happens before the command and its timeout start, so
   a long wait never reads as a timed-out `sbatch` and never creates a false
   `submit_unknown`.
3. **The lab runs no Slurm command.** Charges come from the_lab.api's accounting (Section
   2.5), and cancellations go through the_lab.api's cancel route.

Expected demand in the worst 300 s, with `query_interval` = 180 s and both servers monitoring
at least one experiment (my reading of WP4 Patch 3: each server queries only while it
monitors an experiment, and a submission drops the cached `squeue` result):

| Command | Per 300 s |
| --- | --- |
| `squeue --me`, two servers, one per 180 s each | 3.33 |
| `sacct --jobs`, two servers, one per 180 s each | 3.33 |
| Left for submissions: each `sbatch` plus the fresh `squeue` it causes | 3.33, about 1.7 submissions |
| Total | 10 |

When demand exceeds the limit, commands wait; none is dropped. A queue state seen up to
`query_interval` plus the wait late is the cost.

The `srun` steps inside a job run on the compute node, outside the limiter. Plan L910 lists
`srun` among the commands. Whether NERSC counts in-job step launches is **Open** (Section 12).
They are bounded by packing (at most `gpus_per_node` steps per job) and by `jobs.total_max`.

### 4.3 Phase 1 placeholders [WP2a]

C-33: Phase 1 runs the whole loop before Phase 2 builds review, skeptic and the acceptance
tools. While `lab.phase` is 1, these placeholders apply, and each writes its status into the
record it touches so Phase 1 results stay recognizable later.

| Mechanism | Phase 1 placeholder | Recorded as | Real from |
| --- | --- | --- | --- |
| Code review | Not run. An automatic pass: trials go from `scored` to `reviewed` at once, and `nominate_candidate`'s review check passes (review F8) | `review: placeholder` in the trial state event and in the candidate record | Phase 2 |
| Skeptic audit | Not run. The postdoc decides verdicts alone | `audit: placeholder` in the report | Phase 2 |
| Acceptance | `autoresearch/acceptance.py` (`acceptance_test`) with the `lab.yaml` settings and Welch's test at every seed count (owner, Q-STAT-1; D-038), and the failed-seed rule of Section 4. This departs from C-33's fixed k = 3 comparison, because the tool now exists (WP1) | `level` in the candidate record | Phase 1 |
| Citation, config and number checks | Off; placeholders in reports are still filled through R-VIEW | `checks: placeholder` | Phase 2 |
| Intents, pre-flight, idea log, key-finding push and gate, summary gate | Off; gates 5 and the summary part of 6 skip | — | Phase 2 |
| Checkpoint gate (the share rule of C-19) | Off. The settled-batch summary rule (Section 5.3, gate 6) is real in Phase 1 | — | Never: the owner kept the settled-batch rule only (Q-TRUST-3 (a), revision 6) |
| Request quota, rounds, meetings, refinement and ablation limits (gate 8) | Off; the temporary postdoc answers without allowance accounting | — | Phase 3 |
| Console | The "Needs you", agents, leaderboard and digest pages (C-44; Section 7); approvals and marks work as Section 7. the_lab.api's dashboard serves as the trial view only if WP10 shows it builds; otherwise the agents page carries the trial view (review W33) | — | Phase 4 adds the rest |
| Budgets, large-compute gate, job caps, hidden runs launched by the lab, run record, alerts, the minimal daily digest, pause (whole lab or one agent) and 95% rule, cold start | Real | — | Phase 1 (Plan L1274) |

## 5. Lab tools [WP2a: 5.1, trial tools, 5.3; WP2b: other tools, 5.4]

### 5.1 Transport and common behaviour

- Agent side: MCP server `lab` (`hooks/lab_mcp`, mounted with the hooks; D-074) turns each tool call
  into `POST /lab/v1/tools/<name>` with a JSON body on the agent's own proxy socket.
  `GET /lab/v1/tools` returns the tool list and JSON schemas for the caller's role.
- Every result is `{"ok": true, ...}` or `{"ok": false, "code": <code>, "reason": <one
  sentence>, "retry_after": <time or null>}`. A refusal by policy (budget, gate, limits,
  `invalid`) is an ordinary result and is counted per agent for the digest and the agents
  page. Only refusals that a confused agent cannot cause are attacks and raise
  `security.refused` (Section 6; reviews W3, R3-6): among tool refusals, `fetch_refused` for
  a tree entry named `.the_lab` or for an R-READ refusal of the bundle. The agent receives
  `fetch_refused` either way, but the tool reports these two to `serve`'s refusal monitor
  under their own rule name, `fetch_attack`, so they are counted as attacks (ruling of the
  lead agent, 13 Dec 2026; D-030). No code raises `fetch_attack` yet; package 14 does,
  with a test that five of them pause the agent (the former issue `fetch_attack_rule_name`, since fixed (decision log)).
  Every other tool
  refusal is a policy refusal, including `role`, `not_offered` (a tool of a later phase than
  `lab.phase`) and `fetch_refused` for the other fixed paths (`CLAUDE.md`, `.claude`,
  `.gitattributes` and so on, which an agent's own `git add -A` can pick up). Every result
  passes R-VIEW.
- Limits on what reaches a human (review W3): at most one open approval request per
  (requester, type, target), refused with `duplicate_open` (for `large_compute` on an approach:
  one per approach, whoever filed it, D-259); at most
  `communication.max_open_requests` open approval requests and professor questions per
  agent, refused with `too_many_open`. A gate that would create a request beyond the cap
  leaves the trial `pending` with `waiting_for: approval_cap` and files the request when one
  of the agent's open requests closes. The agent is the trials' owner: after a replace, the
  successor of a handed approach, in whose name an open `large_compute` request is filed again
  at the next step (D-259).
- The lab's hooks are served at `/lab/v1/hooks/*` on the same socket (Section 5.4). The
  proxy hands every `/lab/v1/*` request to `serve`'s `lab_tools` handler without its
  message rate limit (D-025).
- Messages posted by tools (review R3-19). Every tool argument that becomes a the_lab.api
  message (`request_postdoc`, `reply_request`, `ask_professor`, `ask_finding_author`,
  `answer_finding_question`, positions, critiques) is at most `message_max_chars`
  (`too_long`), and each such message counts against the caller's one write counter, the
  proxy's 30 message writes per hour (Section 6); a tool call past it is refused with
  `rate_limited`. The proxy lends its per-agent counter to the `lab_tools` handler, so
  there is one counter.
- Codes: `role`, `invalid`, `not_found`, `gate_key_finding`, `gate_summary_ack`,
  `gate_checkpoint`, `gate_preflight`, `approach_not_agreed`, `budget_problem`,
  `budget_student`, `budget_refinement`, `budget_site`, `budget_review`,
  `full_evals_exhausted`, `paused`, `not_offered`, `round_cap`, `too_long`,
  `unverified_reference`, `unresolved_placeholder`, `duplicate_open`, `too_many_open`,
  `rate_limited`, `fetch_refused`; from Phase 2 (revision 6, Section 5.5) also `unreviewed` (no passed
  review covers the commit, and none is running for it), `review_pending` (a review of the commit is running or not yet submitted; the refusal names it, and the agent tries again after `review.submitted`; D-208), `review_failed` (the
  commit lies in a failed review's range and no later review passed; the refusal names the failed
  review, and only `request_review` with `recheck_of` follows; revision 6 review, finding 11),
  `checks_failed` and `audit_pending` (`record_verdict`), and `github_unavailable` (a push or a call to GitHub failed; the call changed nothing and may be repeated; package F, D-143).
- Every write is serialized in `autoresearch serve` (Section 9), which also makes intents
  "one at a time" (Plan L438).

### 5.2 Tools

Roles: S student, P postdoc, K skeptic, V reviewer, I investigator. "Gates" refers to
Section 5.3.

**Trials and evaluation** [WP2a]

| Tool (roles) | Arguments | Returns | Checks |
| --- | --- | --- | --- |
| `submit_trial` (S) | `template: str`, `overrides: list[str]` (Hydra `key=value`), `seeds: list[int]` (1 to `gpus_per_node`·4), `approach: A-id` (S). The branch is derived (gate 3.1). From Phase 2: `commit` (S, optional: a commit the fetch brought that is reachable from the approach branch's head, so a student need not move its branch to the commit under test; phase2 Sec. 3), `comparison: bool` (S, default false: the call is a refinement round's comparison, Section 5.5.4; it takes no `overrides`, because the chosen version is a commit), `minor: bool` (S, default false: the change since the nearest reviewed commit is at most `checkers.reviewer.minor_max_lines` lines; the batch runs without starting a review or waiting for one, Section 5.5.3, item 6)| `{trials: [{id, batch: B-id, state, waiting_for: [...]}], reserved_node_hours}` | Gates 1 to 10. A `commit` not reachable from the fetched branch head is refused with `invalid`; so is a `comparison` batch with any override (revision 6 review, finding 12), and so are overrides that do not compose with the template's `config` at the commit (a key the code there lacks; gate 3.7, D-213). The reference arm the lab adds runs from the lab's branch `lab/reference/<P>` and is exempt from that reachability check (Section 5.5.4). From Phase 2, a commit that is not covered: the first call runs and starts its review (kind `first_batch`); any further call is refused with `review_pending` until it passes (`review_failed` if it fails), and so is a batch on another new commit of the approach while an early review of it is open; `minor` skips this within its line cap, else `unreviewed` with the reason (Section 5.5.3, item 6) |
| `submit_checker_trial` (K, V; Phase 2) | A skeptic passes only `rerun: T-id`, one trial of its target, whose template, overrides, seed, steps and commit the lab copies as a `skeptic_rerun`, once per assignment (Plan L1013); a run that a lab fault ended and the lab retried does not count. A reviewer passes `template`, `seeds` and `overrides` and runs a `review_test` at the head of its range, or, with `commit`, at one of the commits the lab asked it to vouch for (`lab_state` lists them; not with `branch_tip`), or, with `branch_tip: true`, at the tip of `review/<RV id>`, which the lab fetches (gate 3, the lab names the branch) and which must descend from the head and change only files matching `project.test_paths` (Section 5.5.3). A separate tool, so that the student's `submit_trial` keeps its arguments (revision 6 review response, ruling 9) | `{trials: [{id, state, waiting_for: [...]}], reserved_node_hours}` | Gates 1, 2, 4, 7 and 10 with no approval, and no fetch except the reviewer's `branch_tip` (gate 3 of its own review branch); both kinds are charged to `budget.review` (gate 7, `budget_review`). Refused with `not_found` without an assignment and with `invalid` once the checker's record is written (Section 5.5.1, item 4), or for the other role's arguments |
| `cancel_trial` (S) | `trial: T-id` | new state | Own trial, or a trial of an approach taken over from a replaced student (`Submission.owners`, D-255), in `pending`, `approved`, `submit_unknown` (applied when settled), `queued` or `running`; siblings in its batch are unaffected (Section 4) |
| `get_trial` (all) | `trial: T-id` | State, run record, result, working scores per case, the last line of `train_log.jsonl`, and the tail of `stderr.log` (Section 4.2) | Any other id, including every `H-` and `L-` id, returns `not_found` with the same text as an unknown id |
| `nominate_candidate` (S) | `approach`, `commit`, `problem` (optional; default the approach's problem) | `{candidate: C-id, number: i, level, required_effect, status: under_evaluation}`; the lab reserves two job slots and launches the challenger and current-best seeds on the hidden server (Plan L238; Section 4, rule 6); from Phase 2 the current-best arm runs the problem's reference from the lab's branch `lab/reference/<P>` (Section 5.5.4). No run ids are returned. On an approach with `refines` set (Phase 2), the candidate is the refinement's one final hidden evaluation: id `C-<P>-R<k>`, `number` and `level` null, no acceptance test (Section 5.5.4) | Approach agreed; commit fetched and in a passed review range (C-31), or the Phase 1 placeholder pass (Section 4.3). From Phase 2, a commit that is not covered (Section 5.5.3, item 2) is refused with `review_pending` (the lab starts a review from the newest passed head of the same approach (or `baseline_commit`) to the commit and names it in the reason; a commit in a failed range with no later pass is refused with `review_failed`; either way nothing is reserved and no candidate number is used (owner, Q-TRUST-7 (b); Section 5.5.3); `budget.problem.full_evals` not used up; pool covers 2·k trials; a commit is a candidate of an approach once, unless its earlier candidate was released as `not_judged`, and then once only (D-090). A `problem` other than the approach's own must be one its intent answered `addresses`; that problem's candidate numbering, `full_evals`, pool, current best and acceptance rule apply (R5-24). It must be ready (its opening runs finished) and not closed, or the call is refused with `invalid` before any review or reservation. An approach has one nomination on each problem that is not its own; a candidate released as `not_judged` does not count, and two of them end it (lead's limit, so that one approach cannot use up another problem's `full_evals` and pool; D-267, Q-PG-4) |
| `leaderboard` (all) | `problem` | Candidates in rank order, full-evaluation scores rounded to multiples of delta, ties shown as ties within a bin (C-11), working scores, marks, and each candidate's status (`under_evaluation`, or after its release time the verdict, `not_judged` included, without a reason; Section 3.4) | — |
| `what_if` (I) | `parameters: {acceptance-rule parameters}`, `trials: [T-ids]` (visible runs only), `candidates: [C-ids]`, `patch: bool` (score with the fault report's patch), `hidden: bool` (ask the owner to run the patch on hidden cases), or `run: WI-id` alone (collect a patched run's results) | For visible trials, every value R-VIEW allows: scores, `against_noise_runs` (the trials as one arm against the `noise` runs, not a verdict), the boundary rates under current and proposed parameters, each as `{rate, comparisons, untestable_pairs}`, and `proposed_rate_at_current_delta`, from the problem's `noise` runs (when no pair can be tested, the rates are null and `not_computed` says so; D-163); for candidates only `owner_only: n`, the number of distinct existing candidate ids in `candidates`, whatever the parameters and whatever state their hidden runs are in, never a verdict, score or count per candidate; a patched run on visible trials returns `WI-id` at once, and `what_if(run)` returns its results from the release time after it ended (Section 5.5.7); an id that is not one of the caller's own `WI-` runs gives the unknown-id text; no references (Plan L990) | The caller's own study only; one open study per problem (Plan L1009). Patches per the owner's Q-TRUST-6 (c): working cases in the scorer's container, hidden cases only after a `hidden_patch_run` approval, their results to the owner-only section alone (Section 5.5.7) |
| `read_rules` (all) | — | The acceptance rule text, `acceptance.*`, the trial templates by name (`overridable`, `max_steps`, `seconds_per_step`, `data`; D-081), budgets that concern the caller, allowances left | The ranking calculation is never returned (Plan L1024); nor is `budget.lab_checks` |

**Phase 1 minimum and who builds it** (review W7). The "From" column gives the phase in
which a tool must exist. The Phase 1 tools of the next two tables, `lab_state`, the lab's
`leaderboard` (which D-025 makes a precondition for running agents, because the proxy denies
the_lab.api's own) and the hooks of Section 5.4 are built by build-order package 14,
"Phase 1 lab tools" (`docs/notes/plans/build_order.md`), except the `SessionStart` hook for
the `resume` source, which package 9a builds and 14 extends to `compact` (review R3-13).
`cancel_trial` belongs to package 9b with `submit_trial`. Package 10 built the refusal
monitor (`pings.RefusalMonitor`), which turns each refusal it is told of into
`security.refused`, `agent.paused` and `agent.policy_refusals` (D-030). The proxy reports its
own refusals to it once `serve` passes the monitor as the proxy's `on_refusal`, which package
10's wiring commit does: today `lab_manager.serve` builds the proxy without a callback, so a
refusal pings no one and pauses no agent (revision 5 review, R5-1; Section 12). Package 14
reports the lab tools' refusals, `fetch_attack` included.
Package 10 delivers every event (review R3-12). Every tool of the table above is Phase 1 except `what_if` (Phase 2). A tool
from a later phase is not offered by `GET /lab/v1/tools` while `lab.phase` is lower, and a
call to it is refused with `not_offered`.

**Board, findings and ideas** [WP2b]

| Tool (roles) | Arguments | Returns | Checks | From |
| --- | --- | --- | --- | --- |
| `post_intent` (S) | `problem`, `text`, `method_family`, `component_changed`, `data_used`, `links` | `IN-id`, then runs `preflight` and returns its matches, the other students' `active` intents and approaches on the intent's own problem, and every other open problem of the project: its question, current best, `waits_on`, open `blocked` requests and the other students' `active` intents and approaches on it (`{id, owner, text}`, at most `MATCH_LIMIT`; D-204) (R5-23) | One line; serialized; a link that is not an `N-` or `I-` id is `invalid` with a reason naming `links` (the pattern alone decides, so a hidden id answers like an unknown one), and an `N-` or `I-` id with no record is `not_found` (D-170) | 2 |
| `answer_preflight` (S) | `intent`, `answers: {match id: {answer, reason}}`, `other_problems` | ok | Every match and every other open problem answered (Plan L440; R5-23). Same-approach active matches notify their owner; an `addresses` or `informs` answer notifies the postdoc and the students on that problem | 2 |
| `write_approach_note` (S) | The A fields of `approach` (Section 3.3) | `A-id`; files an `approach_note` request to the postdoc (unjudged); `replaces`: the caller's approaches on the same problem that were still `proposed`, now `abandoned` with their requests closed (D-111) | `builds_on` present; `trial_steps ≤ max_steps`; from Phase 2 the pre-flight is answered, and `refines: baseline` is refused if the problem has an accepted candidate or another such approach that is not `abandoned` (Section 5.5.4) | 1 |
| `agree_approach` (P) | `approach`, `decision: agreed\|object`, `reason` (required for `object`) | ok | `agreed` sets `status: agreed`. `object` appends to `objections`; if the approach is still not agreed after `objection_turns` postdoc turns (firings of the postdoc's `Stop` hook, Section 5.4) since its creation, the lab sets `student_choice_stands`, appends a `method_disagreement` decision and raises `method.disagreement` (Plan L196; review W22). While a `problem_finished` request of the note's problem is open the window is held: the note stays `proposed` and nothing is written; an approval abandons the note (D-279), and a rejection or a send-back lets the window expire at the next step. The student may go idle during the hold (Section 5.4), and the lab wakes it with a `request.replied` event addressed to it when the note is abandoned and, from D-286, at every expiry of a window (D-286) | 1 |
| `amend_approach` (S) | `approach`, `text`, `reason` | ok | Touching the success test, evaluation or pool needs the postdoc (Plan L360) | 1 |
| `post_checkpoint` (S) | `approach`, `tried`, `best_trial_ids`, `dead_ends`, `next_step`, `why` | `{checkpoint: CP-id, scores, budget_used, current_best}` (the snapshots) | The approach is the caller's and `agreed` or `student_choice_stands`; the trial ids are its own `agent` trials; every placeholder resolves (an `unresolved_placeholder` for a peer's, a hidden or an unscored trial); the caps and the lab-tag rule of Section 3.3; digits allowed. Nothing is written if a check refuses. Posting ends an owed summary (gate 6) | 1 |
| `post_finding` (S, P) | The A fields of `finding` | `F-id`, `route`, `allowance_left` | Claim length; references verified. `key: true` at zero allowance: posted as ordinary and queued for the postdoc's cross-check (C-17). Key findings open a lab-managed thread and start the skeptic's quick check | 2 |
| `promote_finding` (P) | `finding`, `warranted: bool` | ok | Postdoc's cross-check (Plan L377, L391) | 2 |
| `read_held_finding` (P) | `finding` | the held claim and the audit text, every string through R-SHOW (*mine*, D-138) | Pull-only view of a held finding, 5.5.8 item 1 | 2 |
| `set_finding_status` (P) | `finding`, `status`, `reason` | ok | `retracted` reopens every response that relied on it (Plan L384) | 2 |
| `respond_key_finding` (S) | `finding`, `response`, `reason` | ok (sealed until all in or deadline) | One per student per finding; `stop` takes effect only when replicated or postdoc-agreed (Plan L383) | 2 |
| `ask_finding_author` (S, P) | `finding`, `question` | `msg_id`; the open question satisfies the gate until answered (Plan L370) | Shows existing Q&A first; ≤ `questions_per_finding` | 2 |
| `answer_finding_question` (author) | `finding`, `msg_id`, `answer` | ok | Author only | 2 |
| `acknowledge_summary` (S) | `report`, `value: affects_me\|no_effect` | ok | The gate (`gate_summary_ack`) owes it only to agents whose tags match, the new intent's included (Plan L403); any approved closing report of another agent not yet acknowledged may be answered (D-167); the `gate_summary_ack` refusal names each owed summary with its notebook path (`/lab/notebook/<record path>`), which may be a report of another problem (D-189) | 2 |
| `similar_idea_notes` (S, P) | `text` | Open notes ranked, starting from the_lab.api's word-overlap check (Plan L477) | — | 2 |
| `post_idea_note` (S, P) | `idea`, `prompted_by`, `belongs_to`, `professor_words` (postdoc only; Section 3.2) (no `confirm_new`: the similarity check comes with `similar_idea_notes` in Phase 2) | `N-id` | Every cited id (and `belongs_to`, unless `outside`) names a record or a visible trial: a hidden or unknown id is `not_found`, and an id is matched as an id, never as a path or a pattern; the caps and the lab-tag rule of Section 3.3; at most 8 `prompted_by` entries; from Phase 2 a library key must be verified (`unverified_reference`), at Phase 1 it is `not_found` | 1 |
| `comment_idea_note` (S, P) | `note`, `text`, `link` | ok | ≤ 300 chars | 2 |
| `set_idea_note_status` (P) | `note`, `status`, `reason` | ok | Plan L544; a status other than `open` needs its reason | 1 |
| `preflight` (S, P) | `intent` or `query` | Matches over intents, findings, reports, idea log, idea cards, with marks (Plan L439, L507); for an `intent`, also its answers and `active` (the work of agents other than its author, on its own problem and in each `other_problems` entry; D-204) | — | 2 |

**Postdoc, professor, meetings, reports, review, library** [WP2b]

| Tool (roles) | Arguments | Returns | Checks | From |
| --- | --- | --- | --- | --- |
| `request_postdoc` (S) | The A fields of `request` | `R-id`, `allowance_left`, `status` | Fields required per reason (Plan L410-420); earlier requests on the problem listed for linking (Plan L432). From Phase 3: ≤ `request_max_words`, and a judged request at zero allowance is stored with status `over_allowance`, not refused (Plan L429; D-225). This is the students' only way to reach the postdoc (proxy rule 2). From Phase 3, while the professor is attached to the postdoc's session (`Sessions.professor_attached`; never on a stand-in lab), the answers of `request_postdoc`, `write_approach_note`, `submit_report` and `report_fault`, and a student's `lab_state`, carry `postdoc_in_session`, one sentence saying the postdoc is in session with the professor and will read the request afterwards; the request is filed as usual and nothing is held (Plan L146; D-268) | 1 |
| `reply_request` (S, P) | `request`, `text`; postdoc also `mark`, `extend_reason`, `close`, `summary` (the closing summary of Section 3.3: required to close, and to answer a `blocked` or `more_budget` request; a student's `summary` is refused with `role`); a closed request refuses a student's reply, while the postdoc's reopens it as `answered` (D-093); the postdoc's `hold` true (with a `summary` of what the student waits for) sets it `held` until a reply with `hold` false, and a held student idle for `student_idle_hours` is named in `agent.idle` for the professor to settle (D-109); from Phase 2 `dissent: true` on a `fault` request, by the postdoc or by a student of the request's problem (who may reply to that request with `dissent` although it is not its own), stores the text in the request's `dissents` (Section 5.5.7) | rounds left | From Phase 3: round cap; an extension adds `per_request` rounds, ≤ `max_extensions`, then the item goes to the digest (Plan L402) | 1 |
| `ask_professor` (P) | `text` (≤ `message_max_chars`), `links`, `question: Q-id` (optional, a follow-up), `close: bool` | The `Q-id` and its thread id; the question appears in "Needs you" and raises `question.for_professor`; a follow-up that does not close raises it again, with the summary "the postdoc follows up Q-id", and a close raises nothing | A new question: ≤ `max_open_requests` open. A follow-up posts in the question's thread, sets it `open` again, pings the professor as a new question does, and does not count against the cap; `close` closes it and pings no one. The answer arrives in the same thread, posted by the lab (Section 6, "Messages the lab writes"; reviews W18, R3-2). The professor's console messages are one-way; the postdoc answers one by asking a question that links it | 1 |
| `raise_alert` (P) | `scope: {paths, data}`, `reason`, `professor_words` (Section 3.2) | `AL-id` | Globs must match at least one file of `main`; `data` paths must be template data (Section 3.2) | 1 |
| `clear_alert` (P) | `alert`, `reason` | ok; `alert_cleared` decision | Open alert only | 1 |
| `call_meeting` (S, P) | `type`, `problem` (required), `agenda`, `question`, `evidence`, `invitees` | `M-id`, thread id | Students: only on a problem they work on, then ≤ `meetings_per_student` (over it: `invalid`); the opening text is checked with the caller's own identity (D-234); invitees limited to students on the problem and the authors of findings or reports that `evidence` cites, whatever their problem (R5-23); the postdoc is always invited; the skeptic joins for the critique (C-63) | 3 |
| `request_professor_meeting` (P) | `type`, `problem`, `invitees`, `ask`, `answer_by`, `why_now`, `options` (`option`, `node_hours`, `days`), `recommendation`, `supporting`, `disagreement`, `if_no_answer`; `figures` (optional; at most 3, each `{trials: [T-id] (1 to 5), measure}`; Section 10, item 10; D-269) | `M-id` and path; pings the professor (Plan L520) | Scores only as placeholders; figures only as `figures` entries (Section 10, item 10); ≤ `max_open_requests` open | 3 |
| `submit_position` (invitees) | `meeting`, `text` | ok (sealed) | One per round; refused once the round's deadline has passed, even before the step unseals; checked with the caller's own identity (D-234) | 3 |
| `submit_critique` (K) | `meeting`, `text` | ok | After unseal | 3 |
| `write_synthesis` (P) | `meeting`, `outcome`, `decisions`, `action_items: [{owner, item}]`, `questions_for_professor`, `close: bool` | ok. `serve` writes the decisions and action items to the meeting thread's board (Section 10, item 9) | Rounds ≤ `meeting_max`: `close: false` in the last round is refused with `round_cap`; a retried call writes each board entry once (D-234) | 3 |
| `submit_report` (S) | The A fields of `report` | `RP-id`; files a `report_verdict` request; from Phase 2 starts the code review of the whole change since the problem's start and the skeptic's audit (Sections 5.5.2, 5.5.3) and returns `checks` | Every placeholder resolvable, trial ids in the approach (Plan L551); a `close` report is refused while any `agent` trial of the approach is still `pending`, `approved`, `submit_unknown`, `queued` or `running`, naming one, so a student is not replaced with a trial of its approach in flight (Q-FLOW-2, D-073); `revises` names an earlier report of the same approach whose mark is `returned_by_postdoc` or `sent_back_by_professor`; from Phase 2 the citation check (Plan L550), the number check also on `claim` and `summary`, and the config check of `swept`, which does not refuse but sets `checks` (Section 5.5.2); from Phase 2 a `close` report's `tags.problems` include every problem its approach's intent answered `addresses` or `informs` (R5-23) | 1 |
| `record_verdict` (P) | `report`, `verdict`, `accept: bool`, `reason` | Mark `accepted_by_postdoc` with the verdict if accepted, otherwise `returned_by_postdoc` with the reason, after which the student may resubmit with `revises` (review R3-11); asks the professor to a live meeting if `affects_others` (Plan L516, Phase 3) | From Phase 2, `accept: true` is refused with `checks_failed` while `checks` is `failed`, with `audit_pending` until the audit is written, with `review_failed` while a commit of one of the report's trials lies in a failed range with no later pass, and with `review_pending` while the review of one is pending (the reason names it) and with `unreviewed` while none covers it (Section 5.5.3, item 2; the reason, when none covers the commit, says to call `request_review`, D-149); a failed audit does not block, and the accepted report then heads the professor's queue with the audit beside it (owner, Q-TRUST-1 (c) and Q-TRUST-7 (b); Section 5.5.2). Returning is never refused for these | 1 |
| `write_audit` (K) | The A fields of `audit` | `AU-id`; ends the session (Section 5.5.1) | Assigned target only (the target is the lab's, never an argument); once per assignment | 2 |
| `request_review` (S, P) | `commit_range` (`base..head`), `purpose`, `recheck_of: RV-id\|null` | `{review: RV-id, status: started\|covered\|pending}`; the lab manager starts the reviewer with the diff, purpose and tests (Plan L945-946), queued as Section 5.5.1 says | `base` is the problem's `baseline_commit` or the head of a passed review of the same approach, and an ancestor of `head`; with `recheck_of`, `base` is that failed review's head; a range already covered or under review names that review instead; one recheck per failed review (Plan L948). The lab starts reviews itself at the triggers of Section 5.5.3. Author cannot send the reviewer messages | 2 |
| `submit_review` (V) | The A fields of `review` | ok; ends the session; author notified (news text, D-105) | Assigned range only; `vouched` only with a `pass`, each commit in the range and in the assignment's `commits`, and unless it is the head with a finished passing `review_test` of the reviewer at it; a `fail` carries a blocker or major finding and a `pass` none (`invalid` otherwise; Section 5.5.3, items 2 and 4); at least one `review_test` run of the assignment has finished, and a `pass` is refused while a `review_test` run of the assignment is in flight or any counted run of its newest batch exited nonzero (Section 5.5.3, item 4). A trick the code depends on that is neither commented nor in the handoff's `traps_in_code` is a finding, and a review with such a finding fails (owner, 14 Dec; R5-31; `plans/role_pack.md`) | 2 |
| `open_pull_request` (S) | `description`, `bug_fix: bool`, `finding: F-id\|null` (required with `bug_fix`: the caller's finding announcing the fix); the branch is the caller's approach branch | PR number | The head is covered (Section 5.5.3, item 2), else `review_pending` and the lab starts a review from the newest passed head of the approach (or `baseline_commit`), or `review_failed` as for a nomination (Q-TRUST-7 (b)); "no evaluation file touched" is gate 3.4's guarantee, restated, not checked twice (phase2 Sec. 2.5, item 3). Calling it again on an open pull request updates it to the new head, which needs its own passed review (Section 5.5.6) | 2 |
| `propose_move` (P) | `student`, `to_problem`, `reason` | `MV-id`; the student is told | The student is one of the lab's, not replaced, and has not written its handoff note (a student that has is replaced within seconds: its successor is given a share instead). It has no approach in progress (its last one is closed, Bad, rejected or stopped by the professor (D-283), and no new approach note of it is agreed), or a report of its approach waits for the professor's mark: the proposal then waits with the report, since an accept is refused until the approach has ended (lead, 29 Dec; D-265). `to_problem` is open and is not the student's problem; one open proposal per student. The reason is stored and shown with hidden-run ids masked (owner, 14 Dec; R5-29) | 3 |
| `answer_move` (S) | `move`, `decision: accept\|decline`, `reason` | ok; a `problem_move` decision either way | Answers only its own proposal. A decline stands: the student's choice wins, as for an approach (Plan L196), and the digest lists it. An accept is refused while an approach of the student is in progress, and any answer from a student that wrote its handoff note or is replaced. On accept, the record lists the problems the student leaves (`left`): a trial, a new intent, an approach note, a request and a raised share there are refused, so its next intent and approach belong to `to_problem`; the lab lowers its share of each problem left to what it spent once no trial of it there is in flight and every charge is final (the step that settles a replaced student's share, D-256), and the postdoc allocates on the new one with `allocate_budget`. The decision and the news to the postdoc (`move.answered`) are written before the record, so an answer cut short by a crash is completed when the student repeats it, and a different answer is then refused. The accept settles, in the record, whether a handoff note is due for the problem left and whether the student keeps its session after it (only on a move to a problem its own problem `waits_on` at that moment; Q-PLAN-10 (c)); the answer's `next` says so. While a note is due the Stop gate blocks the student, its new intent, approach note, amendment and trial are refused, and the postdoc can propose no further move. After a move that keeps no session a fresh agent takes the slot and the postdoc gives the share to it (R5-29; D-265) | 3 |
| `allocate_budget` (P) | `problem`, `student`, `node_hours`, `trials` | ok; `budget_allocation` decision; or an `AR` id | Shares sum ≤ pool; above `per_student` → approval request. From Phase 3, the professor's share (below) | 1 |
| `extend_pool` (P) | `problem`, `{node_hours, trials, days}`, `reason`; from Phase 2 also `review_node_hours` (optional: more `budget.review` for the problem) | ok and a `pool_extension` decision, or an `AR-id` (`beyond_ceiling`) beyond the ceiling | Plan L905. A `review_node_hours` always files a `beyond_ceiling` request, because `budget.review` is the lab's setting, not the postdoc's (Section 5.5.1). An approved request writes the larger of the requested and the current value of each pool field, so a later approval never lowers the pool | 1 |
| `finish_problem` (P) | `problem`, `reports: [RP ids]` (1 to 20), `reason` (at most 600 characters) | an `AR-id` (`problem_finished`) | D-279: the one way a problem is finished as a whole. Each named report is a report of the problem that ended an approach (`records.approach_ends`: an approved closing report, or a report the professor rejected; a professor's stop ends an approach too but names no report, so it is never listed, D-283), listed once; a problem that is finished already is refused. The professor decides the request on the console as any other. Once approved, a new approach note on the problem is refused (`write_approach_note`), a note of it that is still `proposed` is abandoned by the lab at its next step and cannot be agreed (`agree_approach`), besides the rules that already read a finished problem (`propose_move`, `set_waiting` and the lab's own clearing of `waits_on`, a cross-problem candidate, the opening runs, the reference reruns after a fix pull). Approaches under way go on to their end with their shares, trials, reports and candidates, also in the hands of a successor. A rejection or a send-back leaves the problem open, and the postdoc may ask again | 1 |
| `set_waiting` (P; the professor through the console) | `problem`, `waits_on: [{problem, issue}]` (an empty list clears it) | ok; a `waiting` decision; the students on the problem are told | Each listed problem is open, is not the problem itself, and adds no cycle. The lab asks the postdoc to review an entry whenever the listed problem posts a key finding or a completion summary, or puts code on the pending branch, and whenever a student on the waiting problem answers `use` or `test` to a finding from it; it removes an entry itself when the listed problem closes. While the list is not empty the problem's day clock stops (gate 7) and its students work on other open work of the problem (R5-23). **As built (D-266):** the waiting problem itself must be open too (only the lab's own clearing touches a closed one). The `waiting` decision (`value: {waits_on}`) is written before the problem record, a repeat writes no second decision, and the lab's cycle repairs a record that differs from the newest decision (`records.waits_now`), so a crash between the two writes cannot leave the clock stopped. The day clock is `Submission.problem_age`: the days since the problem opened less the periods `records.waiting_spans` reads from the `waiting` decisions; a stopped clock has no upper limit (Q-PG-1). The review prompt is the event `waiting.review` to the postdoc, told once per cause from the journal (`data.why`), so a restart does not repeat it; for a `use` or `test` answer it comes only once the finding's responses are unsealed. A completion summary needs no prompt of its own: the listed problem closes with it, and the lab removes the entry. The students on the problem and the postdoc are told of every change (`problem.waiting`). The console's form (`/waiting`, both consoles, CSRF) calls the same tool as the professor; its issue text is in `console.TEXT_FIELDS` and hidden ids in it are masked where shown | 3 |
| `report_fault` (S, P) | `suspected_fault`, `evidence` (trial and record ids), `affected_results`, `patch: str\|null` (a unified diff against the working evaluator at its pinned commit, at most 64 KiB; revision 6 replaces `patch_path`, because the evaluator is a protected file that no fetched commit may change) | `R-id` (reason `fault`) | Single route for evaluation changes (C-27). The patch may touch only files below the working evaluator's folder and must apply (`git apply --check` with `lab_git`); nothing in the check depends on the private evaluator's files (Section 5.5.7, item 5); it is kept as `state/patches/<sha256>.diff`. A report that shares an `affected_results` id with a fault request of the problem whose change request was declined is refused unless `evidence` names an id that request's `evidence` did not (Plan L1003; Section 5.5.7) | 2 |
| `request_study` (P) | `fault: R-id`, `proposal: {text, parameters\|null}`, `reasons`, `meeting: M-id\|null` (optional until Phase 3; the discussion is the fault request's thread, phase2 Sec. 2.6, item 2) | `IV-id`; lab manager starts the investigator (Section 5.5.1) | One open study per problem | 2 |
| `submit_investigation` (I) | The A fields of `investigation` and its body | `IV-id`; the lab writes the record unedited and ends the session | Assigned study only; once (phase2 Sec. 2.6, item 3) | 2 |
| `propose_change` (P) | `study: IV-id`, `type: criteria_change\|evaluation_change\|ranking_change`, `case` (≤ `message_max_chars`: the postdoc's own case, which may answer the study and cannot alter it), `withdraw: bool` | `AR-id`, with the investigation attached unedited; a withdrawn proposal still files it, marked `withdrawn`, so the report reaches the owner (Plan L1000-1001) | The study is submitted; one per study. While it is open, the results the fault names carry `under_review` (Section 5.5.7) | 2 |
| `write_problem_statement` (P) | The A fields of `problem`, `professor_words` (Section 3.2) | id | It only creates; from Phase 3 an existing problem is edited with `amend_item`. A `pool` above `budget.problem.ceiling` is refused with `invalid`; `extend_pool` is the way beyond it. Test: a new problem with a pool above the ceiling is refused (review R3-8) | 1 |
| `write_direction`, `write_idea_card` (P) | The A fields of `direction` or `idea_card`, an optional `body`, `professor_words` (Section 3.2) | `{direction\|card, request}` | They only create. **A direction:** while the current direction counts as the professor's, a new direction in the postdoc's own words is not written; the lab files one `direction_change` request on the current one, carrying the new `title` and `goal` (a `body` or no change is `invalid`; `pending` while another request on it is open). With accepted `professor_words` it is written at once, as the professor's. **An idea card:** `nearest_prior_work` holds verified library keys (`Library.require`); a card of the postdoc's own that names a direction of the professor's is written unlinked and the link is filed through `amend_item`'s `direction_change`; with accepted `professor_words` it is linked at once (lead, 29 Dec; D-268) | 3 |
| `amend_item` (P) | `item: P-id\|DIR-id\|I-id`, `fields` (a mapping of A fields of that kind to new values), `reason` (1 to 600 characters, the request's note when one is filed) | `{applied: [field names], request: AR-id\|null}` | One edit path for problems, directions and idea cards (D-223). Fields that are not locked are applied at once, through the same model and checks as the tool that creates the kind, and the item keeps its originator. Locked fields (Section 10, item 1) of an item that counts as the professor's (Section 3.2) are not applied: after the unlocked fields are written, the tool files one `direction_change` request whose `base` is the item's new `record_sha256` and whose `change` is the locked fields' new values, and returns its id. An approved request is applied by `serve` after the check of Section 7, "Checking an approval"; a changed item closes it as `stale`. Refused with `invalid`: an unknown item, a field that is not an A field of its kind, `pool` (use `extend_pool`), a value equal to the current one, or no field at all. Refused with `pending`, naming the request: a locked-field edit while a `direction_change` request on the same item is open. `professor_words` is not taken: a locked field changes only by the professor's decision in the console | 3 |
| `write_memo` (P) | The A fields of `memo` | id | Numbers only as placeholders; the lab fills `period`, `refinements_spent` (milli-node-hours, `Submission.spent` of each refinement's `agent` trials) and `waiting_approvals` (open `direction_change` requests by `subject.target`), and adds every live refinement the postdoc left out (D-232), and fills `refinements_ended` (D-254); a refinement that has ended is `invalid` in the postdoc's `refinements_underway`. The digest links the period's memo; "Needs you" shows the newest memo, placeholders filled, until the professor marks it read (a `digest_read` decision with the memo as target; a digest marked read hides no memo, D-285) | 3 |
| `skip_refinement` (P) | `candidate`, `reason` | — | A `refinement_skip` decision; refused for a candidate already refined (D-232) | 3 |
| `write_digest_commentary` (P) | `digest`, `text` | ok | Numbers only as placeholders; optional | 1 |
| `write_handoff` (S) | The A fields of `handoff`: the whole updated note, written starting from the current one | `HO-id`; the lab manager then ends the session and starts a fresh agent in the slot, given the problem's handoff note as its first reading. While an ended approach of the student on another problem still owes its note, or a note is still owed after a move, the answer's `next` names it and no replacement marker is left; the marker comes with the last note (D-286) | Due at the end of every approach (closed, Bad, rejected, or stopped by the professor with `approach_stop` or a refinement reversal, which needs no closing report: D-283) and when a problem is sent back; the student cannot go idle without it: the Stop gate asks for it (Section 5.4). One note is owed for each problem on which an approach of the student has ended; the lab records in its own state which of the student's approaches each note covered (`state/agents/<id>/notes_written`, the ids of its approaches that had ended on the note's problem when it wrote the note), so a note another student writes for the same problem changes nothing, two ended approaches on one problem are covered by one note, an approach that ends on that problem after the note, while the student is not yet leaving (no replacement marker), is owed a note of its own (one that ends after the marker, in the time before the lab replaces the student, gets no note: a student that is leaving is not asked again, known limit of D-286), and this rule never asks for a recorded note again (a note owed after a move is asked for until the move's record is rewritten; a student whose move kept its session has ended approaches, all notes recorded and no marker, and works on) (`Submission.unwritten_notes`, D-286). The lab writes the note, then with the last note the marker, then its record: a stop of the lab manager after the note leaves it unrecorded, so it is asked for again and rewritten; a stop after the marker leaves a student that is leaving and is replaced. A new intent or approach note written before the note is not refused (`refuse_if_leaving` refuses only a student that is leaving or owes a note after a move); an approach still `proposed` is abandoned when the student is replaced. Refused while a proposal to move waits for the student's answer, and, whether the approach has ended or not, while a candidate of the student is under hidden evaluation (`LabView.evaluating`, the Stop gate's own exception; the lab wakes the student when the verdict is released; D-284). A student whose accepted move (`answer_move`) was to a problem its own problem `waits_on` (`move.keeps_session`) keeps its session instead: the note is written, the answer says so under `session`, and the lab leaves no replacement marker. The note for a problem left by a move is written once; a second one is refused, also after the student moved back (an approach noted after a move is no reason to rest either, so the student works on) (owner, 14 Dec, Q-PLAN-10 (c); R5-30; D-265) | 3 |
| `library_add` (all) | `identifier: doi\|arxiv id\|url`, `bibtex: optional` | `key`, `verified: false` | Duplicate keys merged | 2 |
| `library_verify` (all) | `key` | `verified`, `mismatch`, and `state` (`verified`, `mismatch`, `could_not_verify` when the source could not be asked or read, `needs_professor` for a plain URL) | Lab-side lookup in the arXiv API or Crossref REST API; title and author surnames must match after normalization; plain URLs are verified only by the professor in the console. Results cached in the library (C-65) | 2 |
| `add_evidence_card` (all) | `key`, `place`, `claim` | path | Key verified (Plan L542) | 2 |
| `library_search` (all) | `query` | entries | — | 2 |
| `lab_state` (all) | — | The caller's view (Section 5.4). Each approach of a student carries `flow_status` (where the approach is in the flow, from records only), `task` (what the student does or waits for), `summary_due` (`{batch: B-id}` or `null`; never the journal position `seq`, which moves with every hidden event) and `one_line` (the claim cut to its first line and 200 characters), and `trials_in_flight` (each `{trial, batch: B-id, state, waiting_for}`, D-191); a student also gets `ideas` (the open notes of its problems, each with `taken_by`) and `mark_reasons` (the reason of each current mark of its reports that has one, the changes asked for; D-082); the postdoc also gets `direction` (the newest) and `ideas` (all open notes). Built once, by `LabView.student_view`, which the console also calls | — | 1 |

**The professor's share** (Plan L292; review W24; **Proposed**, Phase 3; as built, D-237: the stored share includes the allocations the lab applied for requests he approved at or before his last decision, and a cut of node-hours or of trials by more than `budget.professor_share_cut`, relative and exact, files the request). For a problem, the
professor's share is the node-hours allocated to approaches that descend from an item
counting as the professor's (Section 10, item 2, for "descend"), divided by the pool's
node-hours. `serve` stores the share at each professor decision on the problem (the latest
`approval`, `mark` or `direction_decision` entry targeting it or its items). An
`allocate_budget` call that would lower the share by more than `budget.professor_share_cut`
relative to that stored value is not applied; it files a `direction_change` request.

**Requests over the allowance** (Plan L427-429; **Proposed**, Phase 3; D-225). A student's allowance on a
problem is `allowances.unwarranted_requests` less the number of its requests on that problem that the postdoc
marked `unwarranted` and did not restore; nothing else refills it, and it never exceeds its setting. The postdoc
restores a request's unit through `reply_request`'s `restore_allowance` (an `allowance_restore` decision by
`postdoc`, written after the reply's post, so a retry writes it once); a second restore of one request is refused
(D-231). A student may file only on a problem it works on (a budget share or an approach), so it cannot leave its
allowance behind by naming another problem. A judged request
(`judged: true`) made at zero allowance is stored, never refused, with status `over_allowance`. This status is not
D-109's `held`: `held` is the postdoc's hold of a student and alone feeds `LabView.held` and the idle ping of
`student_idle_hours`. The lab does not wake the postdoc for an `over_allowance` request: `request.opened` and the
student's replies in it are journaled with no address, but they count as rounds; the postdoc sees it in
`lab_state`'s `requests` at its next turn, marked as such, and the digest counts it. The postdoc's first reply
sets it `answered`, as for an `open` request, and its mark is counted as for any request. The Stop gate treats it
as `open`, so the student may rest while it waits. Requests with `judged: false` (an `alert`, a budget stop) never
take this status.

**Rounds of a request** (Plan L402, C-45; **Proposed**, Phase 3; D-231). A round is a student's message and the
postdoc's reply, counted from the journal. The postdoc's answer to round `rounds.per_request` closes the request
with that answer standing, unless it carries `extend_reason`: that files a `round_extension` approval for the
owner (`added_rounds` = `per_request`), at most one open per request and at most `rounds.max_extensions` per
request; a retry after a failed post reuses the open one. An approved extension adds its rounds if the request
is still open and unchanged; one approved after the request closed, or after it changed, is `stale`. A rejected
or stale extension closes the request `unresolved` (the postdoc's last answer stands) and the student is told
once. A request form over `communication.request_max_words` is refused with `too_long` and writes nothing. The
digest's `requests` group (phase 3) lists, by id only, the unwarranted marks per student and problem, the
requests over the allowance, the allowances restored and the requests closed `unresolved` in the period.

### 5.3 Gates run by `submit_trial`, in order

1. **Role, kind and approach.** Only these callers may submit; any other caller gets `role`.
   - *Student:* kind `agent`, on its own approach, which is `agreed` or whose objection
     window (`objection_turns` postdoc turns) has passed (Plan L196).
   - *Skeptic:* kind `skeptic_rerun`, only of trials of its assigned audit target, at those
     trials' commit. Charged to `budget.review`.
   - *Reviewer:* kind `review_test`, on branch `review/<RV id>`, at the head of its assigned range
     or at a commit that descends from the head and differs from it only in files matching
     `project.test_paths` (Section 5.5.3). Charged to `budget.review`.
   - The postdoc and the investigator never submit. Lab-launched kinds (`full_eval`,
     `locked_test`, `planted`, `noise`, `baseline`, `boundary_test`) are created by `serve`
     and do not pass through the tool.
2. **Overrides** (review F5). Each accepted value is rendered by `trial.override_arg`
   (built by WP5; D-027), an allowlist of scalars that does not import Hydra, because
   `trial.py` is standard library only; a unit test checks that Hydra's own override parser
   (hydra-core 1.3.8) reads each accepted value as one finite scalar under the checked key
   (`tests/test_trial.py`). Refused: a `+`, `++` or `~` prefix; keys
   under `hydra.` or the `hydra/` groups; any key with a `_target_` component; the seed and step
   keys and `hydra.run.dir`; a key that matches no `templates.<t>.overridable` glob; any value
   other than a boolean (`true` or `false`), an integer, a finite float or a plain word of
   letters, digits and `_ . + / -` (so lists, mappings, `null`, `nan`, `inf`, out-of-range
   numbers, and any string with a space, quote, `$`, bracket, comma or `=` are refused, and no
   value can carry a `_target_`, an interpolation or a sweep; review M4, D-027,
   `docs/design/trials.qmd` Section 4); a value longer than 256 characters; more than 64
   overrides. Revision 4 accepted `null` and any string without `${`. Known gap of WP5:
   `trial.write_inputs` accepts a `+key` for an agent trial whose name matches
   `overridable`; package 9b makes it refuse `+` when `overridable` is given (Section 12). Accepted overrides are written only to `trials/<id>/inputs.json` and
   `run.json`, never into a shell script (Section 4.1). **Proposed**: a configuration that
   names a class or function must be committed, where code review sees it (Plan L944).
3. **Commit fetch** (reviews F1, H1, M6). This is the only way an agent's commits reach the
   lab. Refusals return `fetch_refused`; only those named in Section 5.1 are security
   events (review R3-6), reported to the refusal monitor as `fetch_attack`.
   1. *Ref.* The lab derives it; the caller does not name it:
      `refs/heads/<branch of the approach>` for a student, `refs/heads/review/<RV id>` for a
      reviewer. A skeptic gets no fetch (it reruns a commit the lab already has). The branch
      name must match WP4's pattern `[A-Za-z0-9][A-Za-z0-9._/-]*`.
   2. *Bundle in a throwaway container* (Section 1.3, "Fetch"). Only the agent clone
      (read-only, at `/src`) and an empty `fetch/<agent id>/` (read-write, at `/out`) are
      mounted; the lab's clones are never mounted anywhere. The container runs only
      `git -C /src -c core.hooksPath=/dev/null -c core.fsmonitor=false bundle create /out/branch.bundle <ref>`,
      with `GIT_CONFIG_NOSYSTEM=1`, `GIT_CONFIG_GLOBAL=/dev/null`, no network and no git-lfs.
      Whatever runs inside it can write only into `/out`.
   3. *Import on the host.* `serve` copies `/out/branch.bundle` under R-READ (cap 1 GiB,
      **Proposed**) into a lab-only file and fetches from that copy into `project/` with
      WP4's hardened `lab_git` (hooks and fsmonitor off, `transfer.fsckObjects`, system and
      global git configuration replaced by `/dev/null`; `autoresearch/git_fetch.py`):
      `fetch <copy> +<ref>:refs/lab/incoming/<agent id>`. A bundle is a data file, so no
      configuration from the agent's clone is read on the host. The `+` accepts rebased and
      amended branches, which are routine. The bundle and its copy are then deleted.
   4. *Tree check*, on the host, of the fetched commit's whole tree (`ls-tree -r`): every
      path in `project.protected_files` must be identical to `main`'s, and no entry (file,
      link or folder) named `.the_lab`, `.claude`, `.mcp.json`, `CLAUDE.md`,
      `CLAUDE.local.md`, `.gitattributes`, `.lfsconfig` or `.gitmodules` may exist at any
      depth (Section 1.4; review M2 for the last three). Nothing is pushed before this passes.
      A project whose `main` needs one of these files is an open point (Section 12).
   5. *Publish exact refs.* With `lab_git`, push
      `+refs/lab/incoming/<agent id>:refs/heads/<approach branch>` to `mirror.git` and
      `+refs/lab/incoming/<agent id>:refs/lab/incoming/<agent id>` to `project-hidden/`. No
      other ref is pushed, so refused commits and the_lab.api's own branches never reach the
      mirror. Pin the experiment with `meta.EXPECTED_COMMIT` (`runner.py:62-82`; audit §3,
      P14).
   7. *Overrides compose at the commit* (D-213). For a call with overrides on a template that names a
      `config` (a comparison batch takes no overrides, so it is not checked), the lab composes the commit's Hydra configuration with the call's
      overrides, the seed and the steps in the `rread` `compose` child (under the lock, because only from gate 3.3 is the
      commit in `project/`; it runs after gates 4 to 9, so a call they refuse starts no child); if Hydra refuses that,
      for a reason other than a group option it cannot locate (which may come from the program's `ConfigStore` or a search
      path the child never reads), but composes the same commit without the call's overrides, the call is refused with
      `invalid` and Hydra's first message line, with every value of the child's environment cut out, before any trial or
      reservation. Every other outcome (no Hydra, a limit, the deadline, a base configuration that fails alone) lets the call go on.
4. **Pause.** Usage pause or professor pause refuses with `paused`.
5. **Key-finding gate.** No key finding without a response or an open question to its author
   (Plan L404).
6. **Summary gate and checkpoint gate: replaced by the settled-batch rule.** The plan's
   acknowledgement of matching summaries before a new approach (Plan L403) is Phase 2 and is
   checked when a new intent is posted (`post_intent`, code `gate_summary_ack`), not here. The
   share rule (a checkpoint due after each quarter of the allocation, C-19, D-046) is never built:
   the owner kept the **settled-batch rule** (console plan R2) alone (Q-TRUST-3 (a), revision 6). It is built in Phase 1 and **checked at gate 1's position**, in
   `Submission.check_call` once the approach is found and agreed, before the template, the
   overrides and any bundle or import. The student owes a summary of an approach
   (`Submission.summary_due`) when a batch of the approach's `agent` trials has settled (every
   trial of it is `counted`, `invalid`, `failed`, `cancelled` or `rejected`, and from Phase 2 also
   `scored` or `reviewed` (Section 4, rule 9), no lab-fault retry
   is pending, and at least one started) later in the journal than the approach's newest
   `checkpoint.posted` event. It is owed only for an approach that is `agreed` or
   `student_choice_stands`, has not ended (`records.approach_ends`) and whose student is not
   `replaced`. While it is owed, `submit_trial`, `nominate_candidate` and `submit_report` are
   all refused with `gate_checkpoint`, and the text names only a `B-` batch of the caller's own
   `agent` trials. A paused agent is not asked, so gate 4 refuses it as before. The Stop rule is
   not changed, so this rule can never keep an agent from stopping. The screening-report
   rule is untouched: a screening report (`report.stage: screen`) is due once the approach's
   trials have spent `screen.due_share` of its `budget_request`; until it is submitted, the
   approach's next trial waits (owner, 14 Dec, Q-PLAN-9; R5-28; D-047).
7. **Budgets.** Problem pool (node-hours, trials, days since the problem opened, not counting the days its `waits_on` was not empty, from its `waiting` decisions; R5-23), the
   student's allocation, `budget.project.<site>`, and `budget.review` for review kinds, each
   against the reserved size.
8. **Refinement and ablation.** Set by the owner's answers of 14 Dec (Q-PLAN-2 Q2 to Q8,
   Q-PLAN-13, Q-PLAN-14; R5-32 to R5-34).
   a. *Refinement.* A refinement is an approach on the problem that is the approach of a
      candidate the acceptance rule accepted, or descends from one (Decisions row 2), or
      whose branch contains an accepted candidate's commit. Each accepted candidate opens one
      refinement, unless the postdoc records that it needs none: the student proposes
      "refine" or "skip" with a reason, and a skip is a `refinement_skip` decision (owner,
      14 Dec: "Refinement can be skipped if it is not necessary"; the proposer and decider are
      the lead agent's rule). It ends after `refinement.max_rounds` rounds or when its trials
      have spent `refinement.budget_share` of the pool, whichever comes first; a later trial
      of it is refused; a digest read does not renew it (Q3). One round is trials of variants
      on the working evaluation, then one comparison batch there of the chosen version
      against the current version, `acceptance.seeds` seeds each (Q2). The final tuned
      version gets one hidden full evaluation in the same `nominate_candidate` call as the current version (one job per arm, sent to Slurm together, rule 6),
      counted against `budget.problem.full_evals` (Q5). Candidates of other students do not
      wait: each is tested against the current best's version at that moment, and its
      leaderboard row names that version (Q6). The tuned baseline is the problem's first
      accepted approach: it is refined at the start under the same limits, by a student the
      postdoc assigns, and is not re-tuned when first beaten (Q7). Apart from the baseline,
      before the problem's first accepted candidate there are no refinements. An ablation
      (an approach with `ablates` set) runs on the working evaluation only and ends after
      `ablation.max_rounds` rounds; its budget is agreed like any approach's (Q-PLAN-13 (a),
      R5-33). From Phase 3 (D-232): `ablates` names an accepted approach of the same
      problem; at most one live ablation per approach, its rounds counted over every ablation of
      that approach, so a refiled ablation does not reset `ablation.max_rounds`; the idea's
      developer may not run it; its comparison arm is the ablated approach's newest accepted
      candidate commit (published on `lab/ablation/<A>`), not the current best, and it has no
      pool share; `nominate_candidate` refuses an ablation. **Counting rounds** (revision 6; Section 5.5.4; D-124, D-133): a round
      is one comparison batch, submitted with `submit_trial(..., comparison: true)`; the lab adds
      the reference arm and counts the distinct `comparison.round` values of the approach's run
      records, at submission. A comparison batch takes no overrides. A comparison past `refinement.max_rounds`, or any trial of the
      approach once it has used its rounds or `refinement.budget_share` of the pool, is refused
      with `budget_refinement`; `comparison` on an approach that is neither a refinement nor
      (from Phase 3) an ablation is `invalid`. In Phase 2 only the baseline's start refinement
      exists (owner, Q-TRUST-5 (a); Section 5.5.4). From Phase 3 a refinement of an accepted
      candidate is an approach with `refines: <C-id>`, where the candidate is of the same problem,
      has the verdict `accepted` and is not itself a refinement's candidate (`C-<P>-R<k>`);
      `write_approach_note` refuses, with `invalid`, a candidate that was rejected, one with a
      `refinement_skip` decision, and one that already has a refinement. Gate 8a then applies to
      it as to the baseline's: rounds counted from its comparison batches, and its spend as
      `Submission.spent` counts its `agent` trials, both arms included (Section 2.5). Its final
      version is nominated as in Section 5.5.4, item 3. This gate is the "spending cap" of
      the Phase 3 test (Plan L1276): no approval is asked before a refinement runs, the cap is
      `refinement.budget_share` of the pool per refinement, and no digest read renews it (D-228).
      The student proposes refine or skip with `request_postdoc` reason `refinement` (fields
      `candidate`, `proposal`, `why`; not judged, so not counted against the allowance), and the
      postdoc decides with `skip_refinement` (a `refinement_skip` decision by `postdoc`, with a
      reason). A refinement of an older accepted candidate is compared with the current best,
      since it aims to become the best (D-232).
      Test: the fourth round is refused at
      `max_rounds` 3. A
      tuned version replaces the accepted version as the current best's reference if its
      mean log score (Eq. (1)) is lower than the current version's in the comparison batch,
      with no acceptance test and no candidate number; the claim "better by delta" stays with
      the original candidate (owner, 14 Dec, Q-PLAN-2 Q4 (a); R5-26). Read with Q5 (a): the
      working-evaluation rounds choose the version, and the comparison that decides the
      replacement is the final hidden evaluation's, whose two arms run together (Section 5.5.4;
      D-124).
   b. *Unseen new approaches.* No cap (owner, 14 Dec, Q-PLAN-2 Q8: "Agents should be able to
      explore, I will be checking on the project periodically so if the postdoc fails to
      elevate a direction change I will see it"; R5-34). Only direction changes wait for the
      professor (Section 10).
9. **Large compute.** Reserved size above `per_trial`, the batch above `per_batch`, or the
   student's allocation above `per_student` creates an `AR` and the trial stays `pending`.
   The batch is the sum over the jobs the call ends up in, the trials of earlier calls they hold included: a call
   whose joining would take a part-filled job above `per_batch` is not packed into it but sized as jobs of its own,
   which need an `AR` only if they alone are above the limit. A join that would cost more than the call's own jobs
   (a shared job grown to a full node) is not made either (D-214).
10. **Job slot and holds.** More than `students.max_jobs` own jobs, the instance at
    `jobs.total_max`, a site QOS limit (`qos.short.max_running`, `max_queued`), an open alert whose scope
    matches the commit's files or data (`waiting_for: alert`, Section 3.2; Plan L323), from Phase 3 an open
    `direction_change` request on an item that touches the trial's approach (`waiting_for: direction_change`;
    D-224), or a pack wait leaves the trial `pending`. The approaches an item touches (Section 10, item 2) are
    computed from the lab's records: for a problem, every approach on it; for an idea card, every approach whose
    `builds_on` names it; for a direction, every approach on a problem or idea card whose `direction` is it; then,
    repeated until nothing is added, every approach whose `builds_on` names a touched approach. The hold applies to
    the `agent` trials of `submit_trial`, the lab-added reference arm included, and to such trials still `pending`
    when the request is filed; a trial already `queued` or running, a checker's trial, a nomination's hidden runs,
    and noise and planted runs are not held. When the request closes, whether approved, rejected or `stale`, the
    held trials pass gate 10 again; they are never `rejected` by it, unlike trials held for a `large_compute`
    request (Section 7). A `stale` request's replacement holds the same trials. The students of the touched
    approaches get `direction.waiting` when the request is filed and `direction.decided` when it closes.
    Review status never blocks; it decides counting (Section 4).

### 5.4 `lab_state`, hooks and the git mirror [WP2b; the git mirror is WP2a]

| Item | Specification (**Proposed**) |
| --- | --- |
| `lab_state` | A lab tool, Phase 1. The role prompt tells each agent to call it at the start of a session and whenever unsure of its situation; there is no custom command (review W30). For a student it returns: a short role summary, the problem's question and success test, its approach note and status, budget used and left (pool, allocation, refinement and ablation limits), the login node's free memory (so an agent can tell whether an out-of-memory error came from the node; owner, Q-CTRL-2), trials in flight, gates that would block its next trial and why, open requests with rounds and allowances left, unanswered questions on its own findings, marks on its reports, open alerts, the current best (rounded), pause state. For the postdoc: batched requests, approaches awaiting agreement, key findings awaiting cross-check, open meetings, open questions to the professor and their answers, items waiting for the professor, digest due time, the students waiting for a share (`waiting_for_share`: running students with no problem, that is no share and no approach of their own; D-110), a per-student status table. For the skeptic, reviewer and investigator: their assignment, with what they may run and the tool calls and minutes left (Section 5.5.1, item 8). It returns only the items of the current `lab.phase`; in Phase 1 there are no allowances, refinement or ablation limits, or finding questions (review R3-10) |
| Transport | Every hook script calls `serve` through the agent's own proxy socket at `/lab/v1/hooks/<name>` (through the container's forwarder), with the agent's credential, so the hook is attributed like any request. The script's own timeout is 10 s, inside the managed settings' `"timeout": 15` (Section 1.4) |
| `PostToolUse` hook | `GET /lab/v1/hooks/post_tool` returns undelivered items (key findings, retractions, alerts, mark changes, answers from the professor) and a `delivery_id`. The script prints them as JSON, `{"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": <text>}}` (plain standard output is not added to the context for this event; Claude Code hooks reference, per review R3-26), labelled as data from a named agent or from the lab (Plan L352, L386), then calls `POST /lab/v1/hooks/post_tool/ack` with the `delivery_id`. Only the ack marks them delivered, so a crash between the two delivers them again (at least once). The text is capped at 8 KiB per call, oldest first, with a line saying how many items remain; Claude Code's own cap is 10,000 characters (hooks reference, per review R3-26), and whether agents handle 8 KiB well is to be measured (Plan L1381) |
| `Stop` hook | `GET /lab/v1/hooks/stop` answers `allow` or `block` with a reason, by the rule table below (C-19; review R3-9). On `block` the script prints `{"decision": "block", "reason": <reason>}`, which makes Claude Code continue with the reason as its next instruction. After 8 blocks in a row the lab manager records it, raises `agent.stop_gate_exhausted`, and resumes the session with a message (C-19). A postdoc turn (`agree_approach`) is one `Stop` call that `serve` answers `allow`; since the postdoc's calls are always allowed, a continued stop (`stop_hook_active: true`) cannot count twice |
| `SessionStart` hook | `GET /lab/v1/hooks/session_start?source=<resume\|compact>`. For `resume` it returns the catch-up message (Section 3.4), built by package 9a; for `compact`, added by package 14, the role summary and open key findings (Plan L778). Plain standard output is added to the context for this event; same 8 KiB cap (review R3-13) |
| `serve` unreachable | A hook that cannot reach `serve` within its timeout does no harm: the `Stop` hook allows the stop (the session idles until the lab manager resumes it), and the `PostToolUse` and `SessionStart` hooks print nothing, so undelivered items wait for the next call. The script writes one line to stderr (review W31) |
| Status line | Writes the session's rate-limit fields to `~/.lab/usage.json` (Plan L848) |
| Professor's session | The professor's own Claude Code session in VS Code gets no proxy route (C-07), so proof S3 is replaced by S10. This changes an acceptance proof and is listed for the owner (Decisions to review first) |
| Git mirror | Agents fetch `main` and peers' approach branches (from Phase 2 also `pending` and each problem's `lab/reference/<P>`, Section 5.5.4) from `/lab/mirror.git`; they never push anywhere. No git on the host ever reads an agent clone; only the fetch container of gate 3 does, and it hands back a bundle (Plan L612). Agents read peers' branches with `git show` and `git diff` and run peer code only as trials (Section 1.4, "Running a peer's code") |

**Stop rule** (**Proposed**; review R3-9). `serve` answers `allow` if any listed condition
holds, otherwise `block` with the reason shown.

| Role | Phase | Allow when | Reason given on `block` |
| --- | --- | --- | --- |
| Student | 1 | One of its trials is `pending`, `approved`, `queued` or `running`; one of its requests awaits an answer; its report is submitted and waits for a verdict or for the professor's mark; a candidate of its approach is under hidden evaluation (D-085; `verdict.released` wakes it); it sees no problem; its handoff note is written and it waits to be replaced; or a lab-side hold applies (budget exhausted with an extension requested, a direction change pending, usage pause, an approval pending, queue held); or a note of its own is still `proposed` on a problem with an open `problem_finished` request (the held objection window, `Submission.deciding_problems`, D-286). But never while an approach of its own has ended (a rejecting mark, an approved closing report, the professor's stop or a reversal: `records.approach_ends`, D-283) and its handoff note is not written (one note for each problem with an ended approach, asked for one after the other, and not asked of a student that is already leaving: `Submission.unwritten_notes`, D-286), unless a candidate of the student is still under hidden evaluation (the note has to tell the verdict; `verdict.released` wakes it and the gate then asks for the note); a moved student's notes follow the rules of `write_handoff`, and the note owed after a move is not asked for either while a candidate of the student is under hidden evaluation (D-284) | "No trial is running, no request is open and no report is submitted. No person reads this terminal, so nothing asked here is answered: take your approach's next step yourself, or call `request_postdoc` with reason `blocked` if you are stuck." (D-105), or "Write the handoff note for A-…: call write_handoff." (with "; no closing report is needed" after a stop or a reversal; D-283) |
| Student | 2 on | As Phase 1, and also while a review or audit the lab started for one of its commits or reports is pending (`review.submitted` and `audit.submitted` wake it; revision 6 review, finding 10); but never while a question on its own key finding is unanswered (Plan L401). Revision 5's "or its checkpoint is in date" is dropped with the share rule (Q-TRUST-3 (a)) | As Phase 1, or "Answer the open question on your finding F-…" |
| Postdoc | all | Always, except from Phase 3 while a meeting it must synthesise waits (status `synthesis`; D-261) or its own position is owed (Section 10, item 11) | "Meeting <id> awaits your synthesis: call write_synthesis (lab_state lists it)." The block count of Section 5.4 applies |
| Skeptic, reviewer, investigator | 2 on | Its assigned audit, review or investigation is submitted; or its own `skeptic_rerun` or `review_test` trial is in flight; or a lab-side hold applies (usage pause) | "Your assignment <id> is not submitted yet." The block count of Section 5.4 applies; the limits of Section 5.5.1 end a session that never submits |

### 5.5 Phase 2 mechanisms [revision 6]

This section settles the "Open" points of the Phase 2 build plan (`docs/notes/plans/phase2.md`,
cited "phase2 Sec. n") and puts the owner's answers of 22 Dec 2026 to Q-TRUST-1 to Q-TRUST-7 in
force. Everything here runs only at `lab.phase` 2 or later; at phase 1 none of these tools is
offered (`not_offered`) and nothing below runs, so a Phase 1 lab behaves as before (phase2
Sec. 5.1). Where a rule is the planner's proposal (*mine* in the plan) it is adopted as written
unless said otherwise; the planning agent's own rulings are D-119 to D-126.

#### 5.5.1 Checker sessions (phase2 Sec. 2.3, items 2 and 3; D-119)

A *checker* is a skeptic, a reviewer or an investigator: a fresh Claude session in its own
container (Section 1.3) for one assignment, which ends when its record is submitted.

1. **Assignment.** Only the lab creates one: `submit_report`, a key finding and a gap flag
   (skeptic, Section 5.5.2); a review trigger (reviewer, Section 5.5.3); `request_study`
   (investigator, Section 5.5.7). Creating it allocates the agent id (Section 0), writes
   `state/agents/<agent id>/assignment.json` (`{target, kind, inputs: [ids], created_at}`, the one
   place an assignment is kept) and the agent's resume record as `stopped` with `stop_reason`
   `created` (Section 3.4). No agent chooses a checker's target, instructions or inputs.
2. **Queue.** At most one session per checker role runs at a time (`sessions.CHECKERS_PER_ROLE`
   = 1; *mine*, because the login node's 30 GB is shared, problem P11, and each session costs
   usage). The others wait as `created` and are started oldest first, when their role's slot is
   free and memory admission allows (Section 2.3, `admission_min_free_gib`; `ADMISSION_RANK`).
   The cold start starts `created` agents through the same queue, and resumes a checker whose
   record says `running`, so a restart of `serve` resumes or starts each assignment exactly once
   (the cold-start test S16, extended).
3. **Limits** (the plan's "token budget", Plan L1013). Claude Code offers no per-session token
   cap that the lab can set, as far as the planner and this revision know (unverified), and the
   lab already sees every tool call through the `PostToolUse` hook. So each assignment has
   `checkers.<role>.max_tool_calls` and `checkers.<role>.max_minutes` (Section 2.3). The minutes
   clock stops while the agent is paused and while one of its own trials is in flight, so a slow
   queue does not use up a checker's time (revision 6 review, finding 8). A reviewer's tool-call
   limit grows with its diff (finding 20; **provisional** formula): with L the added plus deleted
   lines of `git diff --numstat base..head` (a binary file counts 100),

   limit = `checkers.reviewer.max_tool_calls` × min(4, max(1, L / 500)),

   so a diff of up to 500 lines gets the base limit and one of 2000 lines or more four times it.
   The word "turn" keeps its Section 2.3 meaning (a firing of the `Stop` hook) and is not used for
   this limit. At 80% of either limit the hook's text tells the checker what is left. At the limit
   `serve` tells it to stop, ends the session after `lab_manager.stop_grace_minutes`, and writes the
   record itself with originator `lab_manager`: an audit with `verdict: concerns` and "not
   finished: <limit> reached" in `method_vs_code` (phase2 Sec. 2.3, item 3); a review with
   `verdict: not_finished` and one finding "not finished" (D-186; it fails nothing, and an unfinished review cannot pass) (the
   author may request another, which is not a recheck); since it found no fault, its range is not
   a failed range for coverage (Section 5.5.3, item 2); an investigation with `verdict: not_finished` and `not_checked`
   "the study did not finish". The event `checker.limit_reached` goes to the owner (Section 8).
   One case writes no record (finding 8): when a `review_test` or `skeptic_rerun` of the
   assignment was refused with `budget_review` before the limit was reached, the unfinished work is
   the budget's fault, not the target's. The lab then ends the session with `stop_reason`
   `budget_review`, writes nothing, keeps the assignment open, and sends `checker.limit_reached`
   with `data.reason: budget_review` to the owner and as news to the postdoc. The postdoc asks for
   more with `extend_pool`'s `review_node_hours`, which always files a `beyond_ceiling` request
   (Section 5.2); once such an extension is approved (a `pool_extension` decision with
   `review_node_hours_milli` above 0, written after the refusal) and `budget.review` has room for the
   refused run, the lab resumes the same session with its limits counted afresh. Only an approval
   ends the wait: room that the checker's own runs free (a cancelled trial) does not. The wind-down
   text tells the checker: "If your record is complete, submit it now; otherwise stop. The lab
   resumes you after the extra review budget is approved." A checker that submits in that grace time
   is final (`submitted`) and is never resumed; the owner's `resume` of a checker whose assignment is
   over (`submitted`, `limit_reached`) is refused. A checker the owner stopped holds its role's slot,
   so the console's "Needs you" page names a role whose queue it blocks. `budget.review` is sized for one review per report, nomination and pull request
   (Section 2.3).
4. **End.** Submitting the record (`write_audit`, `submit_review`, `submit_investigation`) ends the
   session: the resume record becomes `stopped` with `stop_reason` `submitted`, which is final, and
   the agent's proxy socket is removed. A second submission, and a `submit_checker_trial` after the record is written, are refused with `invalid`. A checker whose record is written but whose session still runs (the stop failed, or `serve` restarted) is ended by the lab's next pass.
5. **Tools.** Every checker has `lab_state`, `get_trial`, `leaderboard`, `read_rules` and the
   library tools. The skeptic also has `write_audit` and `submit_checker_trial` with `rerun` (one
   `skeptic_rerun` per assignment, Plan L1013); the reviewer `submit_review` and `submit_checker_trial`
   (`review_test` on `review/<RV id>`); the investigator `what_if` and `submit_investigation`. Both
   trial kinds pass gate 1 and are charged to `budget.review` (gate 7); their runs are visible kinds
   on the visible server.
6. **Role files**, fixed text in the public repository, mounted read-only (Section 1.3):
   `roles/skeptic.md`, `roles/reviewer.md` and `roles/investigator.md`. The investigator's carries
   the owner's warning that the postdoc and students may be trying to reward hack (Plan L988). The
   reviewer's says that a configuration key naming a class or function is reviewed like code
   (Plan L944) and that a new optional feature without a setting whose default leaves it off is a
   finding (Plan L968; phase2 Sec. 2.5, item 4: a reviewer's rule, not lab code).
7. **Stop rule:** Section 5.4.
8. **`lab_state`** gives a checker its `assignment`: the target and its inputs (ids and notebook
   paths), what it may still run (the rerun left, `budget.review` left), and the tool calls and
   minutes left. A reviewer also gets the range, the purpose, the paths of the existing tests at the
   head, the `citation.flagged` events of commits in the range (Section 5.5.2) and, for a recheck,
   the earlier reviews it rechecks; an investigator gets the fault request, the proposal and its parameters, and
   the discussion's thread id. Every value passes R-VIEW: a skeptic sees a candidate only as its
   released verdict and rounded score.

#### 5.5.2 Skeptic audits and the lab's checks of a report (Q-TRUST-1 (c); phase2 Sec. 2.3, 2.7, 2.8, 2.10; D-120, D-121)

1. **Triggers.** An audit starts at each `submit_report` (target the report), at each key finding
   (the quick check, target the finding, Plan L382) and at each gap flag (target the candidate).
   *As built (package D, D-136):* a report and a gap flag are records, not calls: `submit_report` writes a
   report whose `audit` is `null` (an audit is owed; Phase 1 reports keep `placeholder` and owe none) and
   `TrialTools.step` writes `gap_flag` at the release time. `Checkers.step` starts the audit of each target
   whose audit is owed and not written (`flow_tools.unaudited`) and whose skeptic has no session record
   (`resume.json`), so a crash inside the clone loses nothing and the start is repeated at the next step.
   Whether an audit is pending is read from the `Audit` records and stored nowhere. The report's clone is at
   its approach branch's head when the audit starts, as a trial published it to `mirror.git` (D-212; the lab's
   `project/` clone keeps no approach branch) (the problem's baseline commit if the approach has no
   branch, and the assignment's `detail.clone_from` says so), a candidate's at its commit. A key finding
   is started by `Checkers.start_audits` through `flow_tools.unaudited`, as a report is (package E reads the record, as D-136 does, and does not call `Checkers.audit` itself; D-138).
2. **Gap flag** (Plan L232; phase2 Sec. 2.3, item 4; revision 6 review, finding 7). At a
   candidate's release time, in `TrialTools.step` where `verdict.released` is emitted, the lab
   computes g = `full_rounded` − w. `full_rounded` is the released rounded mean log score of the
   candidate's challenger arm, and

   w = (1/n) Σ_t log m_t,

   where the sum runs over the candidate's n `trials` (its working-evaluation trials) and m_t is
   trial t's mean over cases of `acceptance.primary_score`: the per-run value that
   `TrialTools.grid` aggregates, put through Eq. (1)'s log. (`TrialTools.working_mean` is a raw mean,
   not a log, and is not used.) The candidate is flagged when g > `evaluation.overfit_gap` (never
   while the setting is null); `gap_flag` is written to the candidate record, the one place it is
   stored, and an audit `skeptic-<C-id>` starts, whose clone is at the candidate's commit. The
   inputs are the released rounded score and per-case working scores that agents can already read,
   taken at the release time, so the flag adds no bit and no timing signal (phase2 Sec. 4, item 3).
   *Conjecture, not checked:* showing the baseline's own gap on the stand-in's form for
   `evaluation.overfit_gap` would let the stand-in calibrate the threshold; it needs the baseline's
   full score rounded like a released score, which no rule releases today, so the package that
   builds the form checks it against R-VIEW first.
3. **What the skeptic receives** (Plan L1013): the target, the diff since the problem's
   `baseline_commit`, the run records, logs and working scores of the target's visible trials, the
   candidates' released verdicts and rounded scores, the review record if one exists, and one
   rerun. It re-derives every number into `rederived` (Plan L551); a `{{C-…:full}}` cell is checked
   against the rounded score only. `write_audit` refuses an audit of a report with fewer distinct `cell` values than its tables
   have placeholder cells (D-154). It also compares the training compute behind each comparison the target makes (owner, Q-TRUST-4 (b); D-210): the steps, the template, the seeds behind each number, and any override or code change that alters a step's work. Each comparison of trials is an entry of `compute_compared`; `write_audit` refuses an id that is not a visible trial (the sentence of `get_trial`), `equal: true` for trials whose recorded steps or templates differ, and an audit of a report whose claim or summary names a visible trial that it neither cites nor lists. A win that rests on more compute is not a win: the verdict is `concerns` or `fail`. Nothing is checked at `submit_report`: every trial a report may cite runs at its approach's `trial_steps` and template, and both arms of a candidate at the same steps, so an unequal comparison is one made in words, against a trial the report does not cite. An uncited trial counts as listed only by an entry that has a trial of the report on its other side. `hold_audit` keeps `compute_compared` as it is (trial ids, like `evidence_trial_ids`; it holds only the text fields).
4. **The lab's checks at `submit_report`**, in this order:
   1. *Number check* (Plan L551; phase2 Sec. 2.8). No typed digit in a table cell, and from Phase 2
      none in `claim` or `summary` either (`FlowTools.typed_digits`); a typed digit refuses the call
      (`invalid`). **Digits in names** (revision 6 review, finding 21; D-127): a *word* is a maximal
      run of ASCII letters, ASCII digits and `_`. A digit is allowed only in a word that starts with an
      ASCII letter and holds exactly one maximal run of ASCII digits, immediately preceded by an ASCII
      letter: `L2`, `poisson1d`, `float32`, `bf16`, `A100` and `rel_l2` pass. Every other numeric
      character (`str.isnumeric`) is a typed digit: a digit in a word that starts with a digit or `_`
      (`1D`, which is written "one-dimensional"; `2nd`; `_1`), a digit after `_` (`x_1`), a second run of
      digits in a word (`x0_93`, `v0p93`, `e9e3`, `rel_l2_0_0123`), a digit outside a word (the `93` of
      `x0.93`), and any non-ASCII numeric character (`²`, `½`, `٣`). This is a Phase 1 fix: it holds at
      every phase and in every text `typed_digits` checks. A number hidden in a name that has one run
      of digits (`x093`) or written in words, or a placeholder under a wrong label, is the skeptic's to catch.
   2. *Citation check* (Plan L550; Section 10, item 6). Every key in `references` must be in the
      library and verified, or the call is refused with `unverified_reference`.
   3. *Config check* (Plan L552; phase2 Sec. 2.7). It does not refuse; it writes `checks` and
      `check_findings`. For each key in `swept`: (a) `not_varied` if the key takes fewer than two
      values among the report's trials, read from their run records' overrides (and, for a key none sets,
      from the configuration the lab composes at the trial's commit when the template names `config`, D-211), the values
      the lab recorded (revision 6 review, finding 16); a trial whose `config_reported.yaml`
      (untrusted, under R-READ) disagrees with its run record's override of a swept key adds the
      finding `config_mismatch`, which also fails `checks`; (b) `no_effect` if two trials of the report
      with the same commit, template, seed and steps, whose overrides differ only in that key,
      wrote identical declared output files (the `outputs` hashes in `result.json` of the files
      named by `templates.<t>.outputs.files`; never `result.json` itself, which holds timings).
      *Basis of (b):* SP-det, 22 Dec 2026, ran two trials of the test problem's baseline with one
      commit, seed and configuration, packed in one GPU job through the real trial path; their
      `prediction.npy`, Hydra configuration and training logs were byte-identical and both scored
      the same, as WP6's measurements had found. The determinism comes from the test problem's own
      settings (`examples/poisson1d`), not from the lab. So identical outputs are evidence of no
      effect, and differing outputs prove nothing: the signal can only fire, never clear a claim,
      and a commit that drops the deterministic settings only silences it (false negatives). A key
      the code reads and then ignores while the outputs still differ is the skeptic's to find.
   *As built (package D, D-136):* (1) `serve` fills `result.json`'s `outputs` and `config_reported_sha256`
   and writes `state/runs/<id>/config_reported.yaml` once, when it reads a trial's `exit` file
   (`Submission.read_reported`, two `rread` modes `text` and `digest`): the trial's `out/.hydra/config.yaml`
   (at most 1 MiB) and the files that match the template's `outputs.files` (refused before reading if the folder passes `outputs.max_bytes`; hashed in chunks), both read under R-READ, after the `exit` is recorded and retried at most three times (`reported`, `reported_attempts` in `result.json`); a trial the lab could not read is `config_unread`, one without output hashes `outputs_unread`; `no_effect`
   reads those `outputs`; (2) every recorded value is compared in one canonical form (a bool stays a bool,
   an int stays an exact int, an integral finite float becomes that int, any other float stays a float), and the template's seed and step keys count as recorded values
   (`run.seed`, `run.steps`), so a sweep of the seed is varied; (3) a swept key whose trial has no
   `config_reported.yaml` (the configuration was absent or unreadable when the trial ended; no alias; at most 1 MiB)
   is `config_mismatch`; (4) a trial that sets the key and another that leaves it unset have two different
   values; (4a) *Composed defaults (D-211):* when `templates.<t>.config` is set (a `.yaml` path with a folder) and an override sets no swept key of a trial, one `rread` child (`compose`, its own deadline `min(30, 10 + 0.5 * items)` s, never past the 30 s of `READ_TIMEOUT_S` because the lab holds its lock while it waits; about 0.13 s an item was measured when idle, several times that under load; each distinct (commit, config, overrides) is composed once) writes the `.yaml` files of that file's folder at the trial's commit from the lab's own clone (`git ls-tree` and one `git cat-file --batch`: at most 500 files, empty ones too; regular files only, each at most 1 MiB and 8 MiB in all; no YAML alias; nesting at most 64 levels) to a folder the lab made (and removes, so a killed child leaves nothing) and composes them with Hydra's `compose` API, the run's overrides, seed and steps (rendered as the launcher renders them) and `hydra.searchpath=[]`; interpolations stay text, as in the `.hydra/config.yaml` Hydra writes, so no resolver runs and no environment variable is read, and `hydra.callbacks` are never instantiated. The guard: Hydra keeps no path inside its config folder (`problem=../../../lab`, a defaults entry `../../x` or `//abs/path`, `hydra.searchpath` each read a file elsewhere, measured with hydra-core 1.3.8, and an `optional` entry shows by its effect whether a file exists, because Hydra only stats it), so (i) the child refuses, by its text and before any stat, every config path that is absolute or leaves the folder, in Hydra's two file sources (`file://` and `pkg://`), with one error whether or not the target exists; and (ii) as a backstop an audit hook (PEP 578) refuses every `open` outside that folder, the `hydra`, `omegaconf` and `antlr4` packages and the standard library. A trial whose configuration cannot be composed (an alias, a link, a file too large or too many, a Python-registered config, a plugin override, no Hydra in the lab's Python, a timeout) gets `config_unread` for each swept key it does not override, with a reason the lab writes; so does a composed value that holds an interpolation (`${`, unknown for the check) or one the lab cannot compare. A trial with an unknown value is left out of `not_varied` and `no_effect`, and `not_varied` is not computed for a key while any trial's value is unknown (the report fails on `config_unread` anyway). The check never crashes, and a child that fails is logged with its standard error. A lab whose Python has no Hydra refuses to load a template that sets `config` (run `uv sync`). An override still decides where it sets the key. A swept key that names a config group compares a choice recorded by an override (`optim=sgd`) with a whole composed config, so name the leaf keys (`optim.weight_decay`) in `swept`. The code that ignores a committed value is left to `config_mismatch`, the review and the audit; (5) `swept` is de-duplicated and holds at most 20 keys (`invalid`); a trial whose template is
   no longer in `lab.yaml` refuses the report (`invalid`). Left to the skeptic, by design: an empty
   `swept`, a different seed per swept value, an unrelated extra override, and a comparison with a trial the report does not cite, trained with other compute (D-210).
   `checks` is `passed` when the config check finds nothing; the first two checks never let a
   report exist with a failure, so a stored `failed` always comes from the config check.
5. **What blocks acceptance** (owner, Q-TRUST-1 (c)). `record_verdict` with `accept: true` is
   refused with `checks_failed` while `checks` is `failed`, with `audit_pending` until the audit of the
   report and of each released gap-flagged candidate it names is written (the limits of Section 5.5.1 make
   sure it is), and with `review_failed`, `review_pending` or `unreviewed`
   until every trial commit of the report is covered by a passed review (owner, Q-TRUST-7 (b);
   Section 5.5.3, item 2). It fails closed from phase 2: a lab without checkers refuses with
   `not_offered`, and a report that names no trials with `unreviewed` (the acceptance claims a
   result that cannot be tied to reviewed code); returning is never refused (D-135). The one exception
   (D-286) is a closing report that names no trial and no candidate, of an approach that by the lab's own
   records ran no trial (a trial rejected or cancelled before it started does not count) and has no
   candidate: its acceptance needs no review, and it takes the verdict `bad` without `affects_others`,
   since it can claim no result. If the approach did run a trial or has a candidate, the refusal stays and
   says that the report must name them. A failed audit does not block: the postdoc
   may still accept, and the accepted report is then listed first among the reports awaiting the
   professor's mark on `/needs` (both consoles), with the audit beside it, and its
   `report.accepted_by_postdoc` event is urgent (Section 8). An audit of a candidate or a finding is
   shown beside every report that names its target. A `fail` audit of a candidate that lands after the postdoc
   accepted a report that names it emits the urgent event again (`audit_failed`).
6. **Citation flag at a fetch** (phase2 Sec. 2.10). After gate 3.4's tree check, the lab scans the
   lines the fetched range adds for the code-comment citation form `# Ref: <key>, <place>`. A key
   that is missing from the library or not verified raises `citation.flagged`, addressed to the
   author and the postdoc, and the next review of a range that holds the commit lists it (from the
   journal; nothing else stores it). The flag never refuses the fetch.

#### 5.5.3 Code review: triggers, coverage and counting (Q-TRUST-7 (b); phase2 Sec. 2.4; D-122, D-123)

1. **Triggers.** The owner's answer: a passed review is required before a nominated candidate's
   hidden evaluation starts, when a report claims a result, and at each pull request; trials on
   unreviewed code run as exploratory and count once a later review covers their commit. Plan
   L945's "at the first trial on an unreviewed commit" was therefore not a trigger; the owner's answer to
   Q-REVIEW-1 (option (e)) adds it, as the first batch on new code (item 5 below, with its hold). The lab starts a
   review:
   1. at each `submit_report` (any stage), over `baseline_commit..head`, where `head` is the
      approach branch as published on the mirror at that moment: the whole change since the
      problem's start (Plan L944). Its id is the report's `review`. The assignment names the commits the
      report's trials ran at (`detail.commits`, those not yet covered that lie in the range), and the one
      session gives a verdict for each (item 2), so a report needs at most one session;
   2. at a `nominate_candidate` whose commit is not covered (item 2), over `b..commit`, where `b`
      is the covered commit of the problem that is an ancestor of the commit and leaves the
      smallest `b..commit` range (a head of a passed review, a commit it vouched for, an exempt change, or
      `baseline_commit`; the earliest journal position on a tie; D-135, seventh addendum, C1, widened to every
      covered commit by the D-134 addendum, so a reviewer reads only new code); the
      nomination is refused with `review_pending`, naming the review, and nothing is reserved (the
      assignment names the one commit);
   3. at an `open_pull_request` whose head is not covered, over `b..head` with `b` chosen as for a
      nomination, with the same refusal;
   4. when the author asks (`request_review`);
   5. at the first batch on new code (Q-REVIEW-1, D-134 addendum): see item 6.
   A trigger whose head is already covered, or lies in the range of a review not yet submitted,
   starts nothing and names that review. A nomination or pull request whose commit lies in the
   range of a failed review that no later passed review covers is refused with `review_failed`,
   naming the failed review, and starts nothing: only the author's `request_review` with
   `recheck_of` follows (finding 11). A report is not refused this way, so a student can still
   close an approach; its `review` is then the failed review, and the report cannot be accepted
   until a recheck passes (item 2), because a result measured on code a reviewer found faulty is
   not yet a result.
2. **Coverage** (C-31; finding 11, ruling of the lead agent). A review's range is the commits of
   `git rev-list base..head`, computed with `lab_git` in the lab's clone. A failed review never
   takes away coverage of change judged before it was requested, except a commit that it itself
   failed: its *failed range* is the commits of its range that no pass covered when it was
   requested, whichever approach of the problem the pass belongs to (ruling of the lead agent,
   22 Dec 2026; D-135, seventh addendum). A pass whose range holds a failed commit is not covered,
   whatever the order of the two reviews: the failure wins. A commit is *covered* when it lies in the range of a passed review and in no
   failed range (a review the lab wrote at a checker's limit, Section 5.5.1, item 3, has no failed
   range). A passed review covers the commit it passed (its head), any commit of its range
   with the same tree (`git rev-parse <c>^{tree}`) and each commit of its range that it *vouched for*
   (`review.vouched`, below); the other commits of the range were never seen
   as a whole state, so a student cannot nominate or count one (Q-TRUST-7; build review of package C,
   D-135). *Vouching* (Q-REVIEW-1): the assignment names the commits the trigger needs
   (`detail.commits`: the uncovered commits of a report's trials, a nomination's or pull request's one commit, an early
   review's one commit), and the reviewer gives a verdict for each: a `pass` lists in `vouched` the ones it found sound, each of
   which lies in the range and in `detail.commits`, and, unless it is the head, has a finished passing `review_test` of the
   reviewer at it (`submit_checker_trial` with `commit`). A commit it leaves out stays uncovered. *Exempt changes:* a
   commit with exactly one parent, whose parent is covered (the baseline commit is), and whose change from that parent is exempt, is covered without
   a review, still subject to the failed-ancestor test of the rule. The first-parent chain of the lab's `main` above the baseline commit is covered as the owner's own
   code, as the baseline commit is (not a chain commit that the lab fetched from a student, with a `refs/lab/student/<commit>` ref, and that is on the first-parent line of any review's range, voided or old ones included, nothing from a failed range upward, no commit whose first parent is only a reviewed head, and not the history of a merged pull request), and so is a clean merge of `main` into a covered commit (D-179: the second parent is a commit of `main` and the tree is
   exactly what `git merge-tree --write-tree` makes of the two parents). A change is exempt when it is a cosmetic change the lab
   proves: a modified `.py` file whose syntax tree (`ast.parse`, docstrings removed) is the same before and after
   (comments and layout are not in the tree; a file that does not parse, is over 1 MB, or is not UTF-8 in either version, by raw bytes and
   `tokenize.detect_encoding`, so a coding cookie cannot make the interpreter read other code than the lab compared, is not cosmetic), or a
   modified Markdown or reStructuredText file. An added, deleted, renamed or binary file is never exempt. Every
   changed path must be a regular file (mode 100644 or 100755) with the same mode on both sides when it exists on both:
   a symlink, a submodule, a type change or a flipped executable bit is not exempt. Any failure of git or of the parser means not exempt
   (`git diff --raw -z --no-renames`, `git show <rev>:<path>` as bytes). A configuration change is not exempt (item 6; owner's ruling of 23 Dec 2026, after a security scan showed that a committed Hydra file can choose which code runs). A recheck's range starts at the failed review's head, so a passed recheck covers only
   its head; the commits of a failed range never count, because trials at them ran the
   faulted code. A trial is covered when its commit is. When a failed review's range also holds
   commits an earlier passed review covered, its fault may lie in code that review passed: the lab
   sends the failed review to the postdoc as news (`review.submitted`, naming the earlier review),
   and the postdoc, not the lab, decides whether to hold the affected trials through the existing
   tag path (a `report_fault` whose open change request tags its `affected_results`
   `under_review`, Section 5.5.7, item 3). Nothing is uncounted automatically.
   `record_verdict` accepts a report only when every trial commit of the report is covered; it
   does not look at the report's own review alone.

   *Ruling D-135 (further).* Reviews are taken in the order they were written (the journal
   position of their `review.submitted` event), never by `created_at`. A commit in a failed range, or
   with the tree of one, fails under every approach of the problem (`review_failed` from `require`
   whichever approach names it); "of the same approach" governs only the recheck count (a sibling approach whose head descends from a
   failed head of another approach gets one recheck of that failure, counted in its own approach). A failed review whose head is an ancestor of
   the head of an earlier passed review sends the postdoc the same news as an overlap. A report that
   names no trial and no candidate is refused with `unreviewed`; the commits of the cited candidates count with the trial commits and each must be covered
   (a stored `review` stamp is not trusted). Coverage rule (D-135, eighth addendum; Q-REVIEW-1): A commit c is covered if and only if (1) some sound pass has c in its cover (its head, a commit of its range with the head's tree, a commit it vouched for, or an exempt change, one parent on, of a commit in its cover), or c is an exempt change of the baseline commit (repeatedly); and (2) no failed commit or failed tree (outside the C3 exception: a tree approved before the request, or the baseline commit's tree) is c or an ancestor of c above the baseline commit, unless that failure is settled in the chain of that pass (the pass rechecks it, or a pass or recheck it builds on does; a pass builds on every kept valid pass that covers its base); where (3) a pass is valid if it is sound and its own head passes test (2), and a commit judged before a failed review was requested was judged by a valid pass; a pass is sound if its base is the baseline commit, a covered commit, or the failed head of a failure that it rechecks and that is itself sound (the greatest fixed point: start with every pass kept, and drop a pass that is not sound or not valid given the passes still kept, where a commit is covered if any kept valid pass covers it, until nothing changes). A new review rechecks every unresolved failure whose head lies below its commit; a merge of a failed change and everything built on it fall together in either order of the two reviews; a commit above a failed head that nothing can recheck is `review_failed` under every approach. A review's base is the covered head of the whole problem (or the baseline commit) that leaves the smallest range, so no review judges a commit that was covered when it was requested.
3. **Counting.** In Phase 2 the placeholder pass of Section 4.3 is off (as built: it runs only at
   phase 1). A `scored` `agent` trial moves to `reviewed` when its commit becomes covered, whenever
   that review is submitted, then to `counted` by Section 4's rule. A trial that was `counted` once and moved back stays back until the tag logic of packages F and G lifts it (`Checkers.count` leaves it alone). Its batch settled at its first
   settled state (Section 4, rule 9), so the later moves ask for no second summary.
4. **What a review must deliver** (Plan L947, L951: "tests that run, not opinions"; finding 9).
   The reviewer's `review_test` runs at the range's head, or at a commit of `review/<RV id>` that
   descends from the head and differs from it only in files matching `project.test_paths`
   (`git diff --no-renames --name-only -z head commit` with `lab_git`, so a source file renamed into the
   test folder still lists its old path), so tests can be added without changing the
   code under review. `tests_run` is counted by the lab from those run records (exit code 0:
   passed; any other finished run: failed), not taken from the reviewer's words (phase2 Sec. 2.4,
   item 3), so a pull request's "tests pass" line reads lab facts. `submit_review` is refused
   until at least one `review_test` run of the assignment has finished. A run is failed if it ended `failed` with a failure that is not a lab fault, or
   with a nonzero exit code (a timeout or an out-of-memory kill has no exit code); a finished run with exit code 0 has passed whatever its
   state, because a review test writes no `prediction.npy` and the scorer ends it `invalid` (D-149). A `pass` is refused while any
   `review_test` run of the assignment is in flight (`IN_FLIGHT`), and unless every seed of the newest batch has exited 0. A retry stands
   for the run it retries (`root = retry_of or trial`), the newest batch is that of the highest root trial id (a late retry of an old
   batch does not make it the newest), and a lab-faulted run with no retry yet has not passed. A reviewer may run its test at the head, at the tip of its
   branch, or (with `commit`) at one of the commits the lab asked it to vouch for (item 2), which it must do before it vouches for that commit. *Severity* (Q-REVIEW-1): each finding is a
   `blocker`, `major` or `minor`; a `fail` carries at least one blocker or major finding and a `pass` none, so a review that has only
   minor findings passes, and its minor findings reach the author in the news of `review.submitted` (the text is in the notebook). A run that a lab fault ended
   (`node_fault`, `lab_io`, `job_lost`, `submit_lost`, `scorer_error`) is neither passed nor failed in `tests_run`: the lab retries it. Package C adds to the test lab a template whose
   entry runs the project's tests, and records in its design page how a test selection is passed
   as overrides.
5. **Recheck.** After a failed review, the author's fix is rechecked once (Plan L948): the author's
   `request_review` with `recheck_of`, over the failed review's head to the fixed head, starts a
   fresh reviewer that receives the failed record; a second recheck of the same review is refused.
   The limit holds whatever the author commits (D-135): while an approach has an unresolved failed
   review (no passed recheck of it), any new review of that approach is that review's recheck. Its
   commit must descend from the failed head, and the range then starts there with `recheck_of` set;
   a commit that does not (a force-pushed history) is refused with `review_failed`, and so is any
   review once the failed review is itself a recheck, or its one recheck failed (the approach cannot
   be rechecked again: the postdoc is told with `review.submitted`, `data.recheck_of`, and returns or
   abandons it). A recheck still pending refuses a further review with `invalid`, a `recheck_of` that
   is not the review awaiting its recheck is `invalid`, and a report in these states is written and
   names the failed (or the pending) review, as in item 1. A review the lab wrote at a limit uses
   no recheck. A range whose head is not in `rev-list base..head` (the base is not a proper
   ancestor) is refused with `invalid`. A pending review is named only for its head and the commits
   with its tree, the commits it can cover.
   **Voiding (D-180).** The owner's `void-review <RV-id> --reason` marks a submitted, failed review
   `voided` when the lab failed it (a missing test runner, a range holding the owner's own changes), not
   the code. The lab then treats the review as never written: it fails no commit, needs no recheck,
   and counts neither toward the two failed reviews that end an approach nor as the failure's one
   recheck. The author and the postdoc are told with `review.voided`; the owner's entry is in the decision
   log (`review_voided`). What the failure caused outside the review rules is not undone.
6. **Early review and the hold** (Q-REVIEW-1, option (e); D-134 addendum). From phase 2 the first `submit_trial` call on a commit that is not
   covered runs, and starts that commit's review (kind `first_batch`, over the change since the covered commit that leaves the smallest range; its assignment names the one commit).
   Further `submit_trial` calls on that commit are refused with `review_pending` until the review passes (and with `review_failed` if it fails): the refusals
   are those of `require`. At most one early review is open for an approach, so while one is open a call on any other uncovered commit of that approach also waits.
   A review before a hidden evaluation (item 1.2) and at a report (item 1.1, Q-TRUST-7) stays as built. A call given `minor: true` skips the early review and the hold if
   no failed commit or tree that nothing settles lies at or below its commit (the batch is then refused with `review_failed`, as
   it would be without the flag; the test is the one `review_of` makes for a new review) and the lines changed (added plus deleted, from `git diff --numstat`, configuration files included; a binary file,
   or a changed line of more than 200 bytes, read as bytes and split only at the line feed, with `--literal-pathspecs`, fails the cap) between the covered ancestor of its commit with the smallest change and the commit are at most
   `checkers.reviewer.minor_max_lines` (default 20); counting from a covered ancestor, not from the last flagged commit, stops a large change from being split into small
   flagged ones (the cap protects the budget: the review at the report still reads the whole commit). Otherwise it is refused with `unreviewed` and the reason. The commit stays uncovered: the
   review at a report or nomination covers it in the same single session, and if that review fails it the trials on it are lost (the student's risk). The flag
   is journaled (`trial.minor`, with the commit and the lines), and a reviewer's `lab_state` lists the flagged batches of its range.
   *Configuration-only commits:* a batch without the flag skips the early review and the hold in the same way, through the same code and the same test of failed content, with no line cap, if every file changed
   between some covered ancestor of its commit (not only the nearest) and the commit is a configuration file: a file that matches a glob of `checkers.reviewer.config_paths` (default empty; a glob never makes
   code configuration), ends in `.yaml` or `.yml`, and is a regular file of unchanged mode in both versions (`git diff --raw -z --no-renames`; an added or deleted file, a symlink or a mode change makes it an ordinary
   first batch; any failure to read the change means not configuration-only). Such a commit stays uncovered and counts in the cap of a `minor` batch like any other file; the review at a report or nomination covers it in
   the same session. Its journal event is `trial.minor` with `config_only` true, and the reviewer's `lab_state` marks it in `minor_batches`. A Hydra override given to `submit_trial` needs no commit and no review in any case.
   The number of rechecks stays 1 (item 5): the owner kept it, so there is no recheck setting. *Abandoning failed code:* a student whose early review failed
   may reset its branch to a covered commit and write new code that holds neither a failed commit nor the tree of one; the first batch on it starts a normal early
   review (not a recheck), because a failure whose head the commit does not descend from is abandoned, not owed a recheck. Two abandoned failures of one approach end it
   (`review_failed`), as a failed review and a failed recheck do.
7. **Budget.** A `review_test` refused with `budget_review` follows Section 5.5.1, item 3.

#### 5.5.4 The baseline's start refinement and round counting (Q-TRUST-5 (a); phase2 Sec. 2.2; D-124)

1. **Which approach.** An approach with `refines: baseline` (Section 3.3), agreed by the postdoc
   like any approach, by a student the postdoc assigns (Q-PLAN-2 Q7). One per problem, and only
   before the problem's first accepted candidate (`write_approach_note` refuses otherwise).
2. **Round** (Q-PLAN-2 Q2). Trials of variants on the working evaluation, then one comparison:
   `submit_trial(..., comparison: true)` with exactly `acceptance.seeds` seeds and no overrides,
   because the chosen version is a commit (revision 6 review, finding 12). The lab submits the
   caller's batch (arm `chosen`) and adds a second batch of the same template, seeds and steps at
   the problem's reference (item 4), from the lab's branch `lab/reference/<P>` (arm `reference`),
   so the student cannot weaken the reference arm. Both are `agent` trials of the approach, charged
   to the student as usual, and pass gates 1 to 10 together, except that the reference arm is
   exempt from the check that a `commit` is reachable from the approach branch: the lab made that
   branch and put the reference on it, so no agent chose the commit (finding 13). Both run records
   carry `comparison: {round, arm}`. Rounds are counted at submission (a cancelled round is not
   given back) and limited by gate 8a. The two arms' working scores are visible, so the student
   reads the result with `get_trial`.
3. **Final hidden evaluation** (Q-PLAN-2 Q5 (a); finding 6). The student nominates the chosen
   version once (`nominate_candidate`, which needs the commit covered like any nomination). Its
   candidate record has `kind: refinement`, its own id form `C-<P>-R<k>`, `number` and `level` null,
   and no acceptance test; `number` counts kind `candidate` only, so the refinement moves no later
   candidate's level. It runs on the hidden server against the reference, in the same pair of jobs,
   and counts against `budget.problem.full_evals`. The nomination is refused (`invalid`) if its commit is
   the reference commit itself, and an approach nominates one refined version: a second commit is refused,
   and a `not_judged` one may be nominated again once, at the same commit only (Section 4; D-090).
   Refinement ids are `R` followed by a positive integer without a leading zero (`R[1-9][0-9]*`). Its verdict is `adopted` if the chosen arm's mean
   log score (Eq. (1)) is lower than the reference arm's, else `not_adopted` (Q-PLAN-2 Q4 (a),
   R5-26), or `not_judged` by the failed-seed rule of Section 4. It is released at the release time
   with its rounded score, like any verdict, and the gap flag applies to it. The leaderboard lists
   it with its verdict; the ranking keys order kind `candidate` only.
4. **Reference** (finding 14). A problem's *reference* is derived, never stored: the newer of (a)
   the current best's commit (`TrialTools.current_best`), dated by its `acceptance` entry, and (b)
   the commit of the problem's newest `reference_change` decision whose source is not a pull
   request with a `capability_rejected` decision; with neither, `baseline_commit`. The lab writes
   `reference_change` (`{commit, source}`, Section 3.4) for two events only: an adopted refinement,
   at its release time with its `acceptance` entry, and a shared bug fix's merge (Section 5.5.6).
   A refinement is adopted only if its `compared_with` still equals the reference's source at its
   release time; if the reference changed while the refinement was evaluated, its verdict is
   `not_adopted` with the reason "the reference changed while it was evaluated", because it was
   not compared with the reference it would replace. Whenever the lab writes a `reference_change`,
   and before a comparison batch or a nomination is submitted (after its other gates pass), the lab pushes
   the derived reference with `lab_git` to the branch
   `lab/reference/<P>` of `mirror.git` and `project-hidden/`. Every later comparison's reference arm
   and every nomination's current-best arm run from that branch, and each candidate records the
   reference's source as `compared_with` (Q-PLAN-2 Q6). A rejected bug fix drops out of (b), so the
   reference it replaced comes back with no write. A tuned version is a commit: tuned settings are
   committed configuration, which the review reads. `baseline_commit` itself never changes, so noise
   and planted runs are untouched (phase2 Sec. 2.5, item 6).
5. **Settings.** `refinement.max_rounds` and `refinement.budget_share` are read from Phase 2 for
   this approach only; from Phase 3 they bound every refinement and `ablation.max_rounds` every ablation (D-228).

#### 5.5.5 Lab-launched runs at a problem's opening (phase2 Sec. 2.1 and Sec. 4, item 8; package L)

1. **Noise runs** (C-47). When a problem is written at phase 2 or later, `serve` launches
   `evaluation.noise_seeds` `noise` runs at its `baseline_commit`, with the template and steps of
   `evaluation.noise_run` (visible `T-` runs, charged to the problem pool), packed
   `gpus_per_node` to a job, so each job has one turn: the test lab's 8 seeds are 2 jobs of 4. The seed-to-seed spread, the
   sample standard deviation of the log score over seeds per case and overall, is computed from
   their score records when needed (by the automatic key-finding margin, Section 2.3, and the
   boundary rates of `what_if`), not stored, as the counters of Section 2.5 are.
2. **Planted runs and the ready time** (*mine* in the plan; revision 6 review, finding 5). The
   problem's planted runs are submitted at the same moment, with the same template and steps, on
   the hidden server (the test lab's three planted methods are one job of 3). They cannot share the
   noise runs' jobs: each the_lab.api server submits only its own jobs, and a planted run needs the
   hidden server's copies of the private methods (Section 1.3). So the problem's release time is
   fixed by visible facts alone: `problem.ready` reaches the postdoc, and `allocate_budget` on the
   problem stops being refused (`invalid`, "the problem's opening runs are not finished; you will be
   told"), at

   T = (the time the last noise run, retries included, ended) + M,

   where M is a noise job's requested walltime (Section 2.3, `walltime_margin`); the planted job,
   with the same commit, template, steps and one turn, asks the same walltime. A noise run has
   *ended* the first time it is `finished` or in any terminal state, whatever the outcome and
   whether or not the scorer has reached it, so the scorer's queue (which may be holding a hidden
   run) never moves T. The problem is not released while a noise run that failed by a lab fault
   still waits for its one retry (a retry the budget refuses is told by item 5). If a planted run
   has not ended at T, or the planted runs wait on `budget.lab_checks`, the problem is released at T
   all the same, and the owner gets `planted.failed` with `data.reason: not_ended` (or the
   `budget.lab_checks` event). The text never says which runs. A planted job holds a job slot from
   its submission, so it can delay other problems' noise jobs and students' visible jobs, which then
   show `waiting_for: total_jobs`; this is item 7 of `issues/hidden_run_timing_paths.md`.
   Each planted method names one hidden case (`case`, a key of `hidden/<project.case_set>/cases.yaml`; D-145). Its run is
   made with that case's Hydra overrides followed by the method's own, and its folder holds that case's inputs only (`cases/`,
   mounted at `/cases`, without the other cases' entries) and the private `methods/` (`/private`). The private evaluator therefore
   scores a planted run like a `full_eval` run: on exactly one case, read from the run's overrides. A planted run never holds `refs/`.
3. **Planted check.** After scoring, each planted run's score is compared with the expected
   outcome of its method (kept with the methods in the private repository, D-019); a mismatch raises
   `planted.failed` to the owner only (Section 8): `data.reason: wrong_answer` for a score outside
   the bounds, an unknown method or a run that ended with no score, and `lab_fault` for a run the lab
   lost (`node_fault`, `submit_lost`, `scorer_error`, `lab_io`, `job_lost`; not retried). The score is read from the
   record of the current evaluator versions only. A run is matched to its method by its overrides (the case's and the method's),
   and the score is the primary score on the method's case. The methods file is read once for each pass; if
   it is unusable the owner gets one `planted.failed` with `reason: bad_methods`, no planted run is
   made or checked until it is fixed, and the noise runs are made all the same. A file is unusable when it cannot be parsed, a
   method lacks `case` or names a case the case set lacks, a method sets a key its case sets (a leading `+` included), an override
   value is one Hydra cannot take, a bound is not finite or `min` exceeds `max`, two methods have the same merged overrides, or two
   methods marked `baseline: true` (a do-nothing method) share a case. The owner's evaluation-change page (Section 5.5.7) compares
   each planted run's score with that of the baseline method's run on the same case, and shows "not computed" when there is none
   or a score is not positive.
4. **Phase upgrade** (finding 18). When `lab.phase` is raised to 2, each open problem without noise
   runs gets its opening runs as above before its next `allocate_budget`, which is refused until
   its `problem.ready`; shares already allocated stay.
5. **An opening that waits.** A problem the professor closed is skipped. At the first refusal of an
   opening (the budget, the days of the pool, a noise retry the budget refuses, or no
   `baseline_commit`) for each cause, the owner gets the urgent event `problem.opening_waits`
   (class `allocation`) and the postdoc the news "the opening runs of P wait for ..." (`data.agent`); a refused planted opening
   is the hidden `budget.lab_checks` event instead. Each is sent once for each cause, also after
   a restart (the sent set is rebuilt from the journal), and the opening is tried again at every pass.

#### 5.5.6 Pull requests and the pending branch (Q-TRUST-2 (a); phase2 Sec. 2.5; D-125)

1. **Tokens.** `github.token_file` (C-32's token, `secrets/github_token`) is used to push branches,
   open, update and close pull requests. In a test lab only, `github.merge_token_file`
   (`secrets/github_merge_token`), a second token made for the test repository alone, is used for
   one action: the stand-in's test-only console "merge" button. This departs from Plan L964 ("the
   lab manager's token cannot merge") in test labs only; a real lab never has the file or the
   button (owner, Q-TRUST-2 (a)). Both files pass `agent.check_private` and are read by `serve` at
   each use; neither is ever put in an env file, a container, a command line, a URL or a log.
2. **Calls** (revision 6 review, finding 15). `serve` calls GitHub's REST API with `httpx`, already
   a dependency, so no `gh` program is needed: create a pull request
   (`POST /repos/{owner}/{repo}/pulls`), update or close one (`PATCH /repos/{owner}/{repo}/pulls/{n}`),
   list them (`GET /repos/{owner}/{repo}/pulls?state=all`) and merge one
   (`PUT /repos/{owner}/{repo}/pulls/{n}/merge`, the stand-in's button only), with the token in the
   `Authorization` header and a timeout on every call (GitHub REST API documentation, "Pull
   requests", API version 2022-11-28). Pushes go over HTTPS with `lab_git`, which gains an optional
   `env` argument added to the fresh environment it builds (which already holds
   `GIT_CEILING_DIRECTORIES`, the parent of the resolved folder it is given, so git never answers from a
   repository above that folder; git reads that value as a list separated by colons, so `lab_git` refuses a folder
   whose parent path holds a colon, unless the caller's `env` names its own ceiling; D-286). Only the push call adds
   `-c protocol.https.allow=always` (the hardened `protocol.allow=never` stays for every other
   call) and names its remote by URL, `https://github.com/<owner>/<repo>.git`, so no other remote
   is reached. The token reaches git through a one-line credential helper that prints it from an
   environment variable, `-c credential.helper=` (clearing any other helper) then
   `-c 'credential.helper=!f() { echo username=<owner>; echo "password=$LAB_GITHUB_TOKEN"; }; f'`,
   with `LAB_GITHUB_TOKEN` set only in that call's `env`; so the token is never in an argument, a
   URL or a git configuration file. Spike SP-gh verifies this push, the user name to give and the
   four endpoints, and tests, once the owner saves the token, whether C-32's token is refused a
   merge into the protected `main`; if it is not, C-32 (a), a machine
   account, is revisited before the first real project (phase2 Sec. 2.5, item 1).
3. **Opening.** `open_pull_request` pushes the approach branch's head to the GitHub branch
   `lab/<A-id>` and opens a pull request into `main`. Its body is built by the lab only: the review
   id and verdict, the `tests_run` counts, `bug_fix`, and under R-SHOW's GitHub rule (Section 7)
   the list of changed files and the student's `description`, each in its own fenced block,
   because file names come from the agent's commits too (finding 21). It holds no hidden id or
   value. Calling the tool again pushes the new head and needs it covered (Section 5.5.3).
4. **Polling** (*mine*). Every `github.poll_minutes`, `serve` lists the pull requests. Merged: it
   fetches `main` with `lab_git` into the lab's clones and publishes it to the mirror (gate 3.5's
   push). Closed unmerged: a `capability_rejected` decision by `owner` (by `stand_in` for its own
   close button) with target `PR-<n>`; every trial whose commit contains the pull request's head
   and is not on `main` gets that tag, whether `scored`, `reviewed` or `counted`: a counted one
   moves to `reviewed`, and the others can no longer count (finding 21). Each such trial's student
   gets `capability.rejected` as news (Plan L965).
5. **Pending branch** (Plan L962). Rebuilt whenever a pull request opens, changes, merges or
   closes: `main` plus each open pull request with passed checks, which means its head is covered
   by a passed review (Section 5.5.3, item 2), merged in pull-request order without a working tree (`git merge-tree --write-tree` and `git commit-tree` through `lab_git`; D-143). One that does not merge cleanly goes back to its author (`pr.conflict`) and stays
   out until updated. The result is published to the mirror as `pending`. A run's and a report's
   `pending_capabilities` are the pull requests whose head is an ancestor of the run's commit and
   not yet on `main` (Plan L966).
6. **A shared bug fix** (Q-PLAN-6 P2 (a); D-040; `plans/research_flow.md`). `open_pull_request`
   with `bug_fix: true` names the caller's finding that announces it (Plan L974). Once the fix is on
   the pending branch (or merged into `main`), for each open problem whose reference lacks it (checked again whenever a
   problem's reference changes), the lab merges the fix into the reference without a working tree (item 5),
   runs `acceptance.seeds` `baseline` runs of the merge on the working evaluation with the template
   and steps of `evaluation.noise_run`, charged to the problem pool (phase2 Sec. 2.5, item 5;
   Section 2.5), and writes the decision `reference_change` `{commit: <the merge>, source: PR-<n>}`
   (Section 5.5.4, item 4), with no acceptance test. A conflict skips that problem and tells the
   postdoc. If the pull request is later rejected, its entries drop out of the reference's
   derivation and the reference it replaced comes back.
7. **As built** (package F; D-143, D-144). (a) The poll reads each open pull request by number (`GET /pulls/{n}`), not the list. (b) Opening lists the open
   pull requests of the head `<owner>:lab/<A-id>` first and takes one it finds up instead of creating a second; the branch is pushed with `+`; a call with the
   head the lab already has changes nothing. (c) The pull request is a record, `state/pulls/PR-<n>.json` (`records.PullRequest`), and the tag `capability_rejected`
   is derived from the decision and every head the pull request has had (`PullRequest.heads`), and from a run's `pending_capabilities`: `Pulls.blocked`; a head that holds a rejected head cannot be proposed again, and coverage is checked again at each use (pending branch, references: `Pulls.usable`); `Checkers.count` leaves such trials alone and `Pulls.step` moves a counted one back. (d) GitHub's `main` (at each poll, D-250, and for each merge) is
   fetched into `refs/lab/github-main`, adopted only if the lab's `main` is its ancestor, set as the lab's `main`, and published to the mirror as `main` and to
   `project-hidden/` as `refs/lab/main`. (e) A conflict flag is cleared only by an update with a new head. (f) A bug fix that is already merged into `main` is
   applied to the references that lack it too; the `reference_change` is written once the merge exists and the pool can pay for the runs, and the runs
   (`acceptance.seeds` `baseline` runs on the branch `lab/reference/<P>`) are started by a separate pass, so a crash between them loses nothing. (g) Events: `pr.opened`,
   `pr.conflict` (also news for its author, or for the postdoc when a fix does not merge into a reference), `pr.merged`, `pr.closed`, `pr.rejection_lifted` (owner, once), `capability.rejected` (news for each such
   student) and `github.failed` (owner, after four failed polls in a row). (h) The stand-in's "Pull requests" page is `/pulls`, its buttons `POST /pr_merge` and `POST /pr_close`;
   a close writes the decision at once. (i) A REST call has a 20 s timeout and an answer cap of 1,000,000 bytes (the library's `MAX_ANSWER_BYTES`), never follows a redirect and sends
   the generic client name `lab-github/1.0`.
8. **Evaluation files** (phase2 Sec. 2.5, item 3). Gate 3.4 already refuses any fetched commit
   that changes `project.protected_files`, so a pull request can never touch one; the tool states
   this and does not check twice.

#### 5.5.7 Investigator, what-if and the owner-only section (Q-TRUST-6 (c); phase2 Sec. 2.6 and Sec. 4, item 4; D-126)

1. **Flow** (Plan L976-1005). `report_fault` opens a `fault` request; its thread is the discussion
   until Phase 3's meetings (`request_study.meeting` is optional until then). The postdoc or a
   student of the problem who disagrees adds a dissent with `reply_request(dissent: true)` (Plan
   L984), also later on the postdoc's case (L1001; revision 6 review, finding 21). `request_study`
   starts the investigator; `submit_investigation` stores its report, written lab-side and never
   edited (Plan L1000). The postdoc then calls `propose_change`, which files the approval request
   with the report attached and the postdoc's own case as the request's note; a withdrawal files it
   too, marked `withdrawn`, so the report reaches the owner whatever the postdoc decides (Plan
   L1000). The approval page shows the report, the case and the dissents side by side.
2. **A declined proposal** needs new evidence (Plan L1003). Revision 6 had two wordings; the
   narrower is kept (finding 21): `report_fault` is refused when it shares an `affected_results`
   id with a fault request of the same problem whose change request was declined, unless its
   `evidence` names an id that the declined request's `evidence` did not. A fault about other
   results is not held back by an unrelated decline.
3. **Under review** (Plan L1005). While a change request is open, the trials named in the fault's
   `affected_results`, and the trials of candidates and reports it names, carry the blocking tag
   `under_review` (`counted` to `reviewed`); a closing report that names one cannot get
   `approved_by_professor` until the request is decided. The tags go when it is decided.
4. **What `what_if` returns to the investigator.** For visible trials, every value R-VIEW allows:
   their scores; `against_noise_runs`, the outcome of the given trials tested as one arm against
   the problem's `noise` runs under the current and the given acceptance-rule parameters (not a
   candidate's verdict and not a comparison with the current best); the boundary rates under the
   current and the proposed parameters; and `proposed_rate_at_current_delta`. All come from the same
   pairs of disjoint `acceptance.seeds`-seed groups of the `noise` runs (Plan L995) and the same
   fixed-seed draw. A boundary rate shifts the second group by exactly its own delta, so it checks
   calibration and does not depend on delta. `proposed_rate_at_current_delta` shifts it by the
   current delta and applies the proposed rule: the rate at which the proposal accepts a change that
   improves by exactly the current threshold. It rises above the current boundary rate when the
   proposal lowers delta, and falls when it raises delta. It is the lab's own addition, not a test of
   the acceptance-rule guide (D-155). None uses a candidate score or a hidden run. A pair of noise groups in which
   neither arm varies from seed to seed is skipped and not counted in `comparisons`; `comparisons` counts the pairs the rule could
   judge, and `untestable_pairs` the pairs skipped. When none could be judged the call is not refused: `rate` and
   `proposed_rate_at_current_delta` are null and `not_computed` says why (D-157, D-163). For candidates it returns only
   `owner_only: n`, where n is the number of distinct existing candidate ids in the call's
   `candidates` (finding 4). n depends on that argument alone: not on the parameters, not on which
   candidates have hidden runs, and not on whether those runs have started or ended, so no number
   of calls can bracket a hidden statistic or time a hidden run (phase2 Sec. 4, item 4). The
   investigation's `owner_only_candidates` is the same count over the study's calls. Test: the same
   call before a candidate's hidden runs start, while they run and after they end returns the same
   `owner_only`.
5. **A patched evaluator** (owner, Q-TRUST-6 (c)). The patch is the fault report's diff,
   `state/patches/<sha256>.diff`. `scoring.stage_evaluator` builds the patched copy in a folder of
   its own, named by the evaluator commit and the patch's hash (never the unpatched folder, which
   it reuses as built), in this order (finding 19): export the public repository's working
   evaluator at its pinned commit (`git archive`); apply the patch with `lab_git apply`; for a
   hidden run, lay the private repository's `evaluator/` over it, as for any hidden scoring.
   Working-case runs use the patched public evaluator alone, with no overlay, so the patch applies
   there as written. On hidden cases, the parts of the patch in files the overlay replaces are
   undone; only the owner is told which (item 5.2), and no agent-visible text names or depends on
   the overlay's files (ruling of the lead agent, 22 Dec 2026). The scorer container runs the copy
   as it runs any evaluator.
   1. *Working cases* (findings 2 and 3). `what_if(patch: true)` scores the named visible trials'
      saved outputs with the patched evaluator, no hidden mount. Its scorings join the one
      scorer's visible queue in arrival order, like any visible scoring. The call returns
      `WI-<n>` at once. Its results are released as verdicts are (Section 3.4): at the first
      release time after its last scoring ended when `evaluation.verdict_release_minutes` is set,
      at once when it is null. At that moment the news `what_if.done` reaches the investigator of
      the study, and `what_if(run: WI-<n>)` returns the results from then on (`under_evaluation`
      before). An id that is not one of the caller's own `WI-` runs gets the unknown-id text, as
      `get_trial` does.
   2. *Hidden cases* (finding 1). `what_if(patch: true, hidden: true)` files a `hidden_patch_run`
      approval request (Section 3.4), which only the owner decides; the stand-in's console cannot,
      as for the three evaluation-class types (Q-CONSOLE-1). Its page states the timing channel
      this opens: the patched evaluator is agent-written code that reads hidden cases, so the time
      it takes could carry information out, and the owner reads the patch for timing behaviour
      (loops, sleeps, or work whose amount depends on case values) before approving. The page also
      states how long the scorings will hold the scorer (the number of hidden runs times
      `evaluation.scorer_timeout_minutes`), and, owner-only, which files of the patch the private
      evaluator replaces on hidden cases, so that those parts of the patch will not take effect
      there; the owner decides with that in view. Once approved, `serve` scores each hidden run of the
      problem's candidates with the patched evaluator, `/refs` as for any hidden scoring and `/in`
      from the run's saved outputs (item 7), as a lab-internal scoring `HW-<n>` (Section 3.2).
      Two rules make its timing carry nothing: an `HW-` scoring starts only when no visible, hidden
      or what-if scoring is queued or running; and each holds the scorer for exactly
      `evaluation.scorer_timeout_minutes`, killed at that time if it still runs (listed as "timed
      out") and followed by idle time if it ends sooner. A visible scoring that arrives meanwhile
      waits at most that fixed time, whatever the patch does. The results go only to the
      owner-only section; the investigator learns only the approval's outcome
      (`approval.decided`), never when the scorings ended or what they gave. A hidden run with no
      saved outputs is listed there as "not scored".
   3. *Where results live.* `state/what_if/WI-<n>/` and `state/what_if/HW-<n>/`, never
      `state/runs/<id>/scores/`: `TrialTools.score` and `grid` take the newest record there as the
      trial's score, so a patch must never change a trial's score, a candidate's grid or a
      verdict.
6. **The owner-only section.** A block of the owner's console page for an evaluation-class or
   `hidden_patch_run` request, computed when the page is rendered and stored nowhere an agent reads
   (as the Hidden detail page, D-076): (a) each hidden-backed candidate's verdict under the
   proposal's parameters, from its hidden scores by `acceptance.acceptance_test`; (b) the planted-fault
   answer, whether each planted method still fails under the proposal (Plan L996); (c) the patched
   hidden results; (d) after an approved change and the owner's commit, the results whose status
   flips, from the re-scored saved outputs (Plan L1003), with "not scored" for a run whose saved
   outputs are missing. It is not in the notebook, not on the stand-in's console (the same 404 as
   Hidden detail) and not in any ping. The investigation's `owner_only_candidates` count (item 4)
   is its only trace an agent can read.
7. **Saved outputs of hidden runs** (finding 21). When an `H-` run is scored, `serve` copies its
   declared output files (`templates.<t>.outputs.files`), under R-READ, into
   `state/outputs/<H-id>/` on home, where the scratch purge cannot reach them; a run whose files
   exceed `templates.<t>.outputs.max_bytes` is not copied. The copies of a lab together are capped
   by `evaluation.keep_hidden_outputs_gib` (Section 2.3): beyond it nothing more is copied, and the
   flip list shows "not kept" for those runs (and "not scored" for a run whose copy is missing for
   another reason). The console's storage line shows the total kept. The copy is never mounted into
   a container an agent runs in; it feeds the patched scorings of item 5 and the flip list of item
   6 (d).
8. **As built (package G, D-140 to D-142).**
   - `report_fault` has no `problem` argument: the problem is derived from the ids in `affected_results`, which must all belong to one problem.
   - A proposal's `parameters` are stored in the approval's `change` as JSON text (`canonical_sha256` forbids floats).
   - A declined proposal (item 2) is an approval decided `reject` or `send_back`; a withdrawn one and a `stale` decision are not.
   - The outcome of `what_if` for visible trials (item 4, `against_noise_runs`) treats at least 2 trials as one arm against as many of the first noise runs as there are trials (D-155 corrects the earlier "first `acceptance.seeds`"), at
     candidate level 1. `what_if(patch)` takes at most 20 trials.
   - Item 3: `Investigator.step` moves the named `counted` trials to `reviewed` while the request is open and back after, and the console refuses to
     approve a closing report that names one (409). Package C's review code does not yet read the tag.
   - Item 5.2: `hidden_patch_run` pins the tree of the private `evaluator/` at the lab's recorded `private_commit`, not at `HEAD`; the container
     of an `HW-` scoring is killed 15 s before the timeout so the staging fits in the fixed hold.
   - Item 6 (b): planted scoring under a proposal is undefined, so the check is the necessary condition "the planted run's mean log score is more
     than `delta` below the noise baseline's" (my reading).
   - Item 5: the patch is read by git, not by a text pattern: `scoring.patch_files` takes names from `git apply --numstat -z` and modes from
     `--summary`; only plain text edits (and files created or deleted with mode 100644 or 100755) inside `project.working_evaluator`'s folder
     (or its one file) pass; `git apply` runs with `core.symlinks=false` and `--include`/`--exclude`; the staged tree is walked with `lstat` and
     refused if it holds anything but regular files and folders; the evaluator is copied for the container with `symlinks=True`. The owner's
     page shows the whole patch (up to `MAX_PATCH_BYTES`, the limit at filing).
   - Item 5.2 (review round 2): the request is invisible to every agent but its investigator and to the stand-in (`Subject.hidden`); an `HW-` job stores
     and stages from the `working_commit` the owner approved; an `HW-` scoring runs once (a `started` file before its container; after a restart a unit with it
     and no record ends as a `lab_io` failure, the owner told by a hidden `scorer.failed`); `what_if(run)` refuses when the working commit changed since the run.
   - Item 7: only `full_eval` and `locked_test` runs are copied (not planted); `evaluation.keep_hidden_outputs_gib` is a new setting (default 2).

#### 5.5.8 Board, findings, library and checkpoints (phase2 Sec. 2.9 to 2.15)

- **Intents** are one file each (`board/intents/IN-<n>.md`), as `records.Intent` is; idea-note
  comments live in the note's `comments` (phase2 Sec. 2.12). This closes Section 12's open point.
- **Duplicate check** (phase2 Sec. 2.13, *mine*). A pre-flight match is reported when the word
  overlap of the three structured fields (`method_family`, `component_changed`, `data_used`), after
  normalization (lower case, stop words and one-letter words out, a plural "s", British "-isation"/"-ise"
  spelled "-ization"/"-ize"; D-204), is above a threshold, and `method_family` or `component_changed` overlaps at all,
  so that a generic `data_used` cannot carry a match; it is "same approach" when all three fields
  match and the other approach is active (and its owner is not replaced). Word overlap stays a weak test (on the 46 labelled notes the
  same-approach recall is 0.35), so `post_intent` also lists, for each other problem, the intents and approaches that
  other students have active on it (`active`), and the student judges whether its work repeats one (D-204). The_lab.api's
  `GET /ideas/search` is not asked until something sets a record's `lab_api_idea_id`: it could
  score nothing else, and the call would hold the lab's lock for nothing (D-128). The threshold is one constant in `flow_tools` (`MATCH_THRESHOLD`, 0.4), set by measuring
  the matcher on the test lab's 46 hand-labelled past approach notes; the measured precision and
  recall are in `docs/design/research_flow.qmd`. As built (package A, D-128): the overlap is the
  overlap coefficient (shared words over the shorter list); the pre-flight lists at most 8
  matches (`MATCH_LIMIT`); a student answers every match and every other open problem of the
  project once (`answer_preflight`, called even when there is nothing to answer; it sets the
  intent's `preflight_answered_at`), and `write_approach_note` is refused (`gate_preflight`) until
  then, and for an intent whose approach was agreed to or has gone on (a revision of the still-proposed note keeps its intent, D-111); the owner of a same-approach match, the
  postdoc (for every answered pre-flight that had a match, with the answers; plan Sec. 2.13), and
  the postdoc and students on a problem answered `addresses` or `informs`, are told by the event
  `intent.notice`; a closing report must tag the
  problems its intent answered so; a "completion summary" is a closing report the professor
  approved, and its tags "match" a student when its problems intersect the student's or its
  components or method families overlap (at the threshold) the student's.
- **Key findings** (phase2 Sec. 2.14, *mine*). The automatic route fires at a candidate's release
  time from its released verdict and rounded score, never when its hidden runs end; questions and
  answers on a finding reach the other side as news text, as `request.replied` does (D-105); the
  sealing code (`state/sealed/`) is written once and reused by Phase 3's meetings.
  As built (package E, D-138, D-139; every item below is *mine* where the plan is silent):
  1. *The held claim.* A key finding within its author's allowance is written with a placeholder claim and empty
     `not_yet_done`, `affects` and `references`; the author's own text waits in `state/held_findings/<F-id>.json` (mode 0600,
     outside the notebook mount) and moves into the record, then the file is deleted, at the release. Before it the
     events carry the category and the scorer-filled evidence only (`key_finding.posted`), the thread's first message says
     only that the thread exists, and the skeptic reads the claim in `lab_state` (`assignment.finding`) alone. The claim travels in `data.text`
     of `key_finding.released`, never in an event summary, which pings carry. *Mine* (review R1): the skeptic's audit of a held finding quotes the claim, and the
     notebook is read-only to every agent, so while the claim is held `Checkers.store` (and `step_findings`, for an audit written by any other path) keeps only the verdict
     and the ids in the notebook audit; its text fields and body wait in `state/held_findings/<F-id>.audit.json` (mode 0600) and are written back into the notebook audit at the release.
     A finding never released keeps them held. An audit is held by its content (an audit equal to its own held form has nothing left to hold), never by the placeholder text alone, and `write_audit`
     refuses text that contains the placeholder. The release writes the audit text back first, then deletes the held audit file, then writes the finding with `claim_released`, each step repeatable. The postdoc alone has one pull-only way to read the held claim and audit text, `read_held_finding`; no event, news line,
     hook text or `lab_state` carries them, and students and other checkers never see them.
  2. *Routes.* `Finding.key` is what the author asked for and `route` what the lab did: `none` (an ordinary finding, or a key one at zero
     allowance, posted as ordinary with its claim released and queued in the postdoc's cross-check), `author` or `postdoc` (held until the
     quick check passes), `automatic`. The quick check starts from the record, not from a call in `post_finding`: `flow_tools.unaudited` owes an audit to a key finding of
     route `author` or `postdoc` whose claim is held, and `Checkers.start_audits` calls `Checkers.audit(finding)` (D-136's rule: records, not calls). A verdict
     `concerns` or `fail` keeps the claim held, sets `skeptic_check` and tells the postdoc (`key_finding.held`); `promote_finding` with `warranted` true releases it.
     Promoting an ordinary finding (route `none`) to route `postdoc` holds its claim again and owes it a quick check, as for a posted key finding; it is released only by a passing check or
     by the postdoc's override after a verdict, never of the postdoc's own finding (review R2, spec item 2).
  3. *Allowance.* The allowance of a student on a problem is `allowances.unwarranted_key_findings` minus its key findings the postdoc judged unwarranted
     (`warranted` false); the least over the problems named. At zero the finding is posted as ordinary. *Mine* (review R4): a key finding still awaiting the postdoc's
     judgement (`warranted` unset, not retracted) counts too, so allowance = `allowances.unwarranted_key_findings` - unwarranted - unjudged (only findings posted as key, `route` other than `none`), and a finding judged warranted gives
     its unit back. A finding's `claim` and `not_yet_done` carry no typed number (the D-127 rule, `typed_digits`); its numbers come from the scorer-filled evidence only.
  4. *Automatic route.* At the release of a verdict (`TrialTools.step`) an accepted candidate gets `Candidate.key_finding`: true when its rounded score
     beats the best accepted released one before it by more than max(`delta`, `acceptance.key_finding_se_multiple` x the baseline's seed-noise sd x sqrt(2/k)),
     k = `acceptance.seeds` (C-48); the first accepted candidate has nothing to beat and is never flagged. `FlowTools.step_findings` then writes the lab's key
     finding (originator `lab_manager`, route `automatic`, claim released at once, no thread, no skeptic) and its student is not asked to respond; questions
     on it are refused (`invalid`: ask the postdoc). A finding's `evaluator_version` is set at post time from the lab's working evaluator. When a `fail` audit lands on the candidate
     of the lab's own finding, the lab retracts it (`set_finding_status`: responses reopen, retraction news is sent) (review R5, *mine*).
  5. *Sealed entries.* The sealed file's entry is `{text, at, value}`: `value` (a finding's response kind) is added to the table in Section 3.4 for findings;
     meetings leave it null. Expected: the students that exist and are not replaced at the release, but not the author. A retraction rewrites the file with `round` one higher
     and a new deadline, expecting the students whose `use`, `test` or `stop` response relied on the finding. A response after the unsealing is written to the finding directly.
  6. *Questions.* `FindingQuestion` keeps `question`, `answer` and a `msg_id` that is the lab's own counter (`Q1`, `Q2`), not a the_lab.api id; the text is posted in
     the finding's thread by the asker and the answerer, and the other side is told by `finding.asked` and `finding.answered`.
  7. *Not built.* `idea_card.nearest_prior_work` and its `Library.require` (no tool writes idea cards before Phase 3's `write_idea_card`); a number check on a finding's claim; "the lab also
     sets `retracted` when its evidence is retracted" in general (nothing retracts trials yet; only the failed-audit case of item 4 is built); a mechanical effect of a `stop` response beyond the note it returns.
- **Library** (phase2 Sec. 2.9, *mine*). A new module `autoresearch/library.py` holds the four
  library tools, the arXiv and Crossref lookups, their cache and the citation check; BibTeX is
  parsed with an established library chosen by package B and recorded in its design page; the
  library is a git repository like the notebook. Lookups send only the identifiers an agent gave,
  and Crossref gets a generic client name unless the owner gives a contact address.
- **Checkpoints** (owner, Q-TRUST-3 (a)). The settled-batch rule stays the only checkpoint rule;
  the share rule is not built and `budget.checkpoint_share` is removed. The acknowledgement of
  matching summaries (`acknowledge_summary`, `gate_summary_ack`) is a separate Phase 2 rule and
  stays.

#### 5.5.9 Hidden material in Phase 2 (phase2 Sec. 4)

1. **One path.** Every new record (audit, review, finding, investigation, intent, a request's
   dissents, `reference_change` entries), every new tool result (the checkers' tools, `what_if`,
   `submit_investigation`, `propose_change`, `open_pull_request`), hook text, digest line and
   pull-request body passes R-VIEW (`scoring.agent_view`, `FlowTools.fill`).
2. **Checkers get no hidden mount**, and their kinds (`skeptic_rerun`, `review_test`) run on the
   visible server only.
3. **Flags from released values.** The gap flag and the automatic key-finding route read only the
   released verdict and rounded score, at the release time.
4. **What-if.** No verdict, score or count per candidate reaches an investigator, and
   `owner_only` depends only on the ids it was given; patched hidden results go to the owner-only
   section alone; `HW-` ids are never shown and count as hidden ids in the hidden-class rule of
   Section 8; what-if records never enter `state/runs/<id>/scores/`; saved hidden outputs
   (`state/outputs/`) are never mounted for an agent; which files the private evaluator lays
   over the public one is shown only to the owner, on a `hidden_patch_run` approval page, and no
   agent-visible check or text depends on it.
5. **Pull requests.** Their text is built by the lab from R-VIEW values and shown under R-SHOW; no
   `H-` or `L-` id; the test project's GitHub repository is private.
6. **Library lookups** send only the identifiers an agent gave.
7. **Planted runs** stay invisible: no id, event, charge or allocation text names them, and their
   check reports to the owner only.
8. **Timing** (revision 6 review, findings 1, 2 and 5). Package G adds both cases to
   `issues/hidden_run_timing_paths.md`, item 5:
   1. *Shared scorer.* Hidden candidate scoring shares the one scorer with visible scoring, so it
      can delay a visible score (the existing item 5). What-if scorings of working cases join the
      visible queue and are released at fixed times.
   2. *Agent-controlled channel.* A patched evaluator is agent-written code that runs on hidden
      cases, so its running time could carry hidden information. Three rules close it: an `HW-`
      scoring starts only when no visible, hidden or what-if scoring is queued or running; each
      holds the scorer for exactly `evaluation.scorer_timeout_minutes`; and the owner reads the
      patch for timing behaviour, as the approval page asks (Section 5.5.7, item 5).
   A problem's release time (`problem.ready`) depends only on its noise runs and a fixed margin,
   never on when its planted runs end (Section 5.5.5).
9. **Test.** Section 3.4's hidden-material test is extended to every Phase 2 record, the checkers'
   tool results, pull-request bodies and the stand-in's pages; `what_if` is called with many
   parameter sets on a lab with hidden-backed candidates, and returns nothing per candidate and the
   same `owner_only` before, during and after their hidden runs; and an `HW-` scoring whose
   evaluator sleeps a time set by a case value holds the scorer for exactly
   `scorer_timeout_minutes` either way. As built (D-150): one sweep over one phase 2 lab (noise, planted runs, two hidden-backed
   candidates, a review, an audit, a key finding, an intent, a study with dissent, a reference change, a pull request and its
   `/pulls` page, a digest over the real period) matches numbers with the console's own matcher (`console.shown_forms`,
   `console.typed_hidden_number`) against every number the owner's `/hidden` page shows, and reads the catch-up text, the stand-in's
   inbox through the pinger and the read tools with real ids; a control writes a hidden value on 11 kinds of place and requires each
   to be found. S18's container search runs for the student and each checker role. `autoresearch self-check` at phase 2 reads the
   case set and the planted methods with the lab's own readers; an absent `methods/planted.yaml` is a `NOTE` (not a failure), and a
   failing line prints only the error type, the file, each validation location (a word only if a model declares it, else `<key>`) and
   type, or a YAML line number, never file content. With `github` set, each token file passes `check_private` with the private
   repository's root: no link anywhere from the root down.

## 6. Proxy [WP2a]

| Item | Specification |
| --- | --- |
| Sockets | One per agent: `<sockets>/agents/<agent id>/proxy.sock`, mounted only into that agent's container. The built proxy fixes its agents when `serve` starts it at cold-start step 11, so a student made later by `replace` has no socket until the proxy learns `add_agent` (the former issue `replaced_student_has_no_proxy_socket`, since fixed (decision log), package 9c). **Proposed**: the socket names the agent before any credential is read. Test: a correct token sent on another agent's socket is refused |
| Credential | `state/agents/<agent id>/proxy_token`, 32 random bytes hex, made at agent creation, given to the container through its env file (Section 1.3). Sent as HTTP Basic `<agent id>:<token>` (the bridge and `the-lab wait` send `THE_LAB_USER`/`THE_LAB_PASSWORD` as Basic auth, `lab_api_mcp.py:700-705`, `cli.py:1002-1007`, audit §4). The proxy checks that the user equals the socket's agent and compares the token in constant time |
| Registration | `serve` registers each agent on the visible server when it creates the agent (`POST /api/v1/agents/register`, `routes/agents.py:98`) with `role` = the lab role (`student`, `postdoc`, `skeptic`, `reviewer`, `investigator`), so `role:` addressing works (`routes/messages.py:41-47`), and with `pid` and `host` left null, so start-up pruning never retires the entry (`agents.py:586-589`). The returned id goes to `resume.json` only. At cold start, an agent whose id the server no longer knows is re-registered with `resume_agent_id` (`routes/agents.py:128`), and without it if the server answers 404 (it does for an id it never saw); if the id changes, the resume record follows (`docs/design/sessions.qmd` Section 7). An agent that is final is deregistered (`DELETE /api/v1/agents/<id>?keep_worktree=false&keep_branch=false`, `routes/agents.py:456`, which keeps its messages and threads and removes the unused worktree and `agent_init_<id>` branch; D-192): a replaced student by `replace`, a checker as it becomes final (its last `stop` with a reason in `CHECKER_DONE`, or `mark_submitted`) and, at cold start, every final agent that an older run left registered. This keeps registrations under the cap of 64 (`routes/agents.py:92-95`). `create` removes a clone no record names, registers before it clones, and deregisters if anything fails before its record is written. The worktree and `agent_init_<id>` branch that registration creates (`routes/agents.py:100-108`) are unused |
| Forwarding | Allowed the_lab.api requests go to `<sockets>/thelab.sock` only. The proxy never connects to the hidden server |
| Overwritten | `Authorization` is replaced by the admin login (`<pa>/private/<lab>/secrets/thelab_admin`, one line `user:password`, checked by `agent.check_private`, Section 1.2); `X-Agent-Id` is set to the agent's the_lab.api id (self-asserted by design, `routes/agents.py:432-435`); `wait` wakes on messages only with it (`routes/overview.py:677-733`). On the messages WebSocket upgrade the proxy sets the header and removes the `agent_id` query parameter, which the server otherwise accepts as a fallback (`private_app.py:1307-1308`) |
| Stripped | `X-The-Lab-Source` (dashboard-user detection, audit §4), `X-Forwarded-*`, any client `X-Agent-Id`, the `agent_id` query parameter, and `as_user` in JSON bodies of `POST /api/v1/messages` and `POST /api/v1/threads` (`schemas.py:268-326`, `:380`) |
| Served by the proxy | `GET /openapi.json`, filtered per role (below), and `/lab/v1/*` (Section 5) |
| Long requests | `GET /api/v1/wait` held open up to its `timeout` + 30 s (server allows 86 400 s, `routes/overview.py:680`); WebSocket `/api/v1/messages/ws` (`private_app.py:1247`) passed through after the header rewrite |
| Rate and size | ≤ 30 the_lab.api message writes per agent per hour, counted in memory (a restart resets the count), messages that lab tools post for the agent included (one counter, Section 5.1; review R3-19); message `text` ≤ `message_max_chars` (**Proposed**) |

**Filtered `/openapi.json` (trimmed tools).** The bridge makes one tool for each entry of its
fixed `INCLUDE` table (`lab_api_mcp.py:113-177`) whose method and path appear in the fetched
`/openapi.json` (`lab_api_mcp.py:330-341`), so serving a filtered document trims the tools
with no copy of the bridge (audit §1, `THE_LAB_LOCAL_MCP` row).

| Step | Rule (**Proposed**) |
| --- | --- |
| Source | At start, and whenever `serve` restarts the visible server, the proxy fetches the server's `/openapi.json` with the admin login (it is admin-only for everyone else, `private_app.py:383-387`) |
| Filter | Keep only the `paths` entries whose method and path are in the caller's allowed sets below; drop every operation that is not allowed even where its path is kept; delete the `as_user` property from every request schema; keep `components` unchanged (schemas carry no secrets) |
| Cache | One document per role, with an `ETag` equal to the SHA-256 of its bytes. The bridge sends `If-None-Match` and accepts `304` (`lab_api_mcp.py:207-238`), so refreshes cost nothing |
| Headers | The bridge sends `X-The-Lab-Source: mcp-internal` on this request (`lab_api_mcp.py:210`); the proxy answers it itself and forwards nothing |
| Not a wall | The filter only decides which tools an agent sees. The allowlist below is what refuses requests; S6 calls refused routes directly |
| Tests | (1) The tool names the pinned bridge builds from each role's document equal the expected list, so a change of `INCLUDE` in a later the_lab.api shows up (Plan L698). (2) No document contains a value from `lab.yaml`, the site file or any secret |

**Allowlist.** All paths start with `/api/v1`. Route sets are from the decorators (audit §4;
`routes/*.py` as listed there).

| Set | Routes |
| --- | --- |
| `READ_IDEAS` | `GET /ideas`, `/ideas/search`, `/ideas/{id}`, `/ideas/{id}/full`, `/parent`, `/tree`, `/diff`, `/notes` (`routes/ideas.py:334-936`) |
| `READ_RUNS` | `GET /experiments`, `/experiments/list`, `/experiments/log`, `/experiments/tags`, `/experiments/compare`, `/experiments/compare-curves`, `/experiments/{ref}` and its `/meta`, `/log`, `/script`, `/output`, `/progress`, `/progress/list`, `/timeseries`, `/list`; `GET /ideas/{id}/experiments` and `/{ref}`, `/log`, `/progress`; `GET /queue`, `/orient`, `/orient/list`, `/backlog`, `/graph`, `/chart-data`, `/reference-index`, `/filters*` |
| `MESSAGES` | `POST /messages`; `GET /messages`, `/messages/search`, `/messages/requests`, `/messages/{id}`; `PATCH /messages/{id}/request`; `POST /messages/{id}/claim`, `/read`, `/delivered`; `POST /messages/read`, `/messages/read_all`, `/messages/ack`; `GET /ideas/{id}/mentions`; WS `/messages/ws` (`routes/messages.py:161-905`) |
| `THREADS` | `GET /threads`, `POST /threads`, `GET /threads/{id}`, `PATCH /threads/{id}`, `GET`/`PATCH /threads/{id}/state`, `POST /threads/{id}/join`, `/leave`, `/members` (`routes/messages.py:946-1296`) |
| `WAIT` | `GET /wait`; `GET /agents`; `GET /agents/{id}` and `/output`, `/history` for the caller only |

| Role | Allowed sets |
| --- | --- |
| Student, postdoc | `READ_IDEAS`, `READ_RUNS`, `MESSAGES`, `THREADS`, `WAIT` |
| Skeptic | `READ_IDEAS`, `READ_RUNS`, `WAIT`, and the `GET` routes of `MESSAGES` and `THREADS` plus the WebSocket |
| Reviewer | `READ_IDEAS`, `READ_RUNS`, `WAIT` |
| Investigator | `READ_RUNS`, `WAIT` (no messages: Plan L991) |

**Refused for every agent.** Everything not allowed above, in particular: all experiment
writes, including `POST /ideas/{id}/experiments` (`routes/experiments.py:219`), `/batch`,
`/clone`, `/start`, `/rerun`, `/cancel`, `/requeue`, `/priority`, `/progress`, `/pull`,
`/slurm_done`, `/reload`, `/recover-*`, `DELETE /experiments/{ref}`, tag writes;
`POST /experiments/analyze` (`routes/experiments.py:728`, runs a script on the login node,
D-008); the git-running idea routes `POST /ideas/new`, `/ideas/{id}/checkout`, `/adopt`,
`/reparent` (`routes/ideas.py:81`, `:181`, `:1091`, `:993`; D-008); `POST /ideas/suggest`,
`/ideas/{id}/note`, `/conclude`, `/abandon`, `/reopen` (lab tools own these, **Proposed**);
`POST /agents/register` and `DELETE /agents/{id}` (`routes/agents.py:98`, `:456`); queue
pause and resume (`routes/queue.py:133`, `:142`); `/resources*`; the admin denylist of
`private_app.py:383-403`; `/leaderboard*` and `/digest` (the lab's leaderboard replaces
them, Plan L234); `/humans` and `/notifications` (D-025); `/instructions` and `/config` (roles come from the system prompt);
`DELETE /messages/{id}`; `/artifacts*`, `/dashboard/*`, `/events`, `/ws`, `/chat`, `/git/*`;
the server's own `/openapi.json`.

**Message rules** (on allowed `MESSAGES` and `THREADS` writes; **Proposed** unless cited).
The addressing fields of a message are `to` (`agent:<id>`, `role:<role>`, `all`, `user`,
`user:<name>`, `thread:<id>`), `notify`, `request.responders`, `in_reply_to`, `answers`,
`thread_id`, and `@` mentions in the text (`schemas.py:261-326`; mentions notify, `:299`).
A new thread adds people through `members` (`schemas.py:394`); an existing one through
`/join` and `/members`.

1. **No humans.** Refused for every agent if `to`, `notify` or `request.responders` names
   `user` or `user:<name>`. Questions for the professor go through `ask_professor`
   (Phase 1) or `request_professor_meeting` (Phase 3).
2. **Students cannot reach the postdoc** (Plan L408). From a student, refused if:
   1. `to`, `notify` or `request.responders` names `agent:postdoc`, `role:postdoc`, the
      postdoc's id, or `all`;
   2. the text mentions `@postdoc`;
   3. `thread_id`, `to: thread:<id>`, or the thread of the message named by `in_reply_to` or
      `answers` has the postdoc as a member, or the message named by `in_reply_to` or
      `answers` was sent by the postdoc;
   4. a new thread's `members`, a `/members` call, or a `/join` adds the postdoc.

   The proxy resolves threads and messages with one admin `GET /api/v1/threads/{id}` or
   `GET /api/v1/messages/{id}` per write. A thread the postdoc joins between that read and the
   write is a race this rule accepts: the postdoc chose to join.
3. **Lab-managed threads** (meetings, key findings, postdoc requests, the postdoc's
   questions to the professor, and the professor's message thread with the postdoc) are
   written only by lab tools. Their ids are the `thread_id` fields of those records, which
   `serve` holds in memory and hands to the proxy's `lab_threads` callable; no second list is
   kept.
4. Rate and size limits above.
5. **Query parameters on writes** (built in WP7 after its security review). Each allowed
   write route accepts only the query parameters the pinned server reads on it
   (`_WRITE_QUERY` in `autoresearch/proxy.py`: `view` on `POST /messages`, `POST /threads`
   and `PATCH /threads/{n}`; `before_id` and `older_than` on `POST /messages/read_all`;
   `muted` on `POST /threads/{n}/join`), after the identity parameters are stripped. Any
   other is refused as `bad_query`, so a parameter a later the_lab.api adds cannot reach a
   write unchecked. `GET /wait`'s `timeout` must be a non-negative number (`bad_query`).
6. **`announce`** must be a JSON boolean, or the write is refused as `bad_json`, because the
   server reads it as a lax boolean (`"true"`, `1` and `"on"` mean true, `schemas.py:398`).
   A student's `announce: true` is refused as `postdoc_unreachable`, since it sends the
   thread to every agent.

**Messages the lab writes** [WP2b] (**Proposed**; reviews W18 and builder guess 9).

| Message | Posted as | Rule |
| --- | --- | --- |
| An agent's message in a lab-managed thread, sent through a lab tool (`reply_request`, `ask_finding_author`, `answer_finding_question`, unsealed positions) | The caller: admin login with `X-Agent-Id` = the caller's the_lab.api id, as the proxy would forward it | The tool sets `to` and `notify` from the record, in the_lab.api ids, never from the agent's text. `@<lab id>` mentions in the text are not rewritten and notify no one (D-025) |
| The lab's own messages (deadlines, unsealing, round counts), meeting-board entries, and everything the professor sends from the console (answers to `ask_professor`, short messages to the postdoc in the thread named in `state/professor_thread.json`, Plan L1108) | `lab_manager`, a the_lab.api agent identity registered once by `serve` at cold-start step 9 (package 9a; role `lab_manager`; its id kept in `state/lab_manager_api_id`, not in a resume record, because `lab_manager` is not an agent and a record with null fields would not pass the strict resume model; ruling of the lead agent, 13 Dec 2026; D-029), so every admin call that writes carries its `X-Agent-Id` and none is recorded as the human UI user (review R3-25). The professor's text is prefixed `[professor]` (`[stand-in]` in a test lab) | Nothing is ever posted as a human (`user`), so no thread gets a human member and the proxy's `no_humans` rule never blocks the postdoc from a thread the professor wrote in |

**Request log and refused attempts.** Every request on every agent socket, allowed or not, is
appended to `state/proxy/requests.jsonl` (`at`, `agent`, `method`, `path`, `status`,
`body_sha256`, `refused_rule` or null), so any action can be traced to the agent whose
socket it came through (review M5). The refusal returns HTTP 403 with a JSON body
`{"detail": "<rule>: <one sentence>"}`, which the bridge shows to the agent. A lab tool's
refusal is an ordinary 200 answer; its line carries the answer's `code` as `refused_rule`
(`fetch_refused` for an attack refusal, which the events call `fetch_attack`), never the
reason, and nothing for an investigator, whose code could tell of a hidden request (D-260).

**Which refusals are security events** (reviews W3, R3-6, R3-7). The proxy calls
`on_refusal(agent, rule, detail)` once per refusal below 500, with that refusal's own rule,
from a worker thread, and keeps no grouping and no ping timer of its own; there is no
`count` argument (ruling of the lead agent, 13 Dec 2026; built in package 10, D-030). The
callback is `serve`'s refusal monitor (`pings.RefusalMonitor`, which holds a lock), and it
sorts refusals by rule name. `serve` does the one grouping of all owner events (Section 8).
Revision 4 asked for this change because the proxy used to group all of an agent's
refusals under the last one's rule, so a policy refusal after an attack hid the attack;
the change is now built. The monitor calls the pause first and clears an agent's attack
window only after the pause succeeded, so a failing pause is tried again at the next attack
(D-030).

| Class | Rules | Effect |
| --- | --- | --- |
| Attack: what a confused agent cannot cause | `auth` (another agent's token, or none), `framing`; from lab tools, `fetch_attack`: the `fetch_refused` of a tree entry named `.the_lab` or of an R-READ refusal of the bundle, reported under its own rule name (Section 5.1) | `security.refused` to the owner, urgent (Plan L1081). `pings.attack_refusals_pause` of them from one agent within an hour pause that agent (`agent.paused`, cause `security`); the owner resumes it with `resume <agent>` |
| Policy | `route`, `bad_path` (the proxy's path rule is a character allowlist that a trailing slash already breaks), `bad_json`, `bad_query`, `body_too_large`, `no_humans`, `postdoc_unreachable`, `lab_thread`, `bad_reference`, `unknown_recipient`, `message_size`, `rate_limit`, `concurrency`; every other tool refusal, `role`, `not_offered` and the other gate-3 fixed paths included | Counted per agent and rule; the counts appear in the digest and on the agents page. When one agent's policy refusals in the last hour pass `pings.policy_refusals_per_hour`, `agent.policy_refusals` goes to the owner, with the hour's split by rule in its text and in `data.rules` (codes only, D-260). A lab tool's refusal of a rule in `pings.POLICY_REPEAT_SECONDS` (`invalid`, a wrong argument, 60 s; `review_pending` and `audit_pending`, the lab's "not yet, try again after the review or audit is submitted", 3600 s) with the same agent, rule and text as one counted within that rule's window counts once toward this alarm (the digest and agents-page counts are unchanged); every other refusal counts, because the boundary rules (`bad_path`, `route`, `role`, ...) carry fixed text that distinct probes share (D-198) |

## 7. Console, approvals and commands [WP2b; the commands row is WP2a]

| Item | Specification (**Proposed** unless cited) |
| --- | --- |
| Where | Served by `autoresearch serve` on `<sockets>/console.sock`; reached from the laptop with `ssh -L 8765:<sockets>/console.sock <login node>` (Plan L1107; `docs/sites/perlmutter.qmd` §4). The sockets folder is new at each start, so `autoresearch status` prints this command with the current path (review W32). A request whose `Host` header is not `localhost` or `127.0.0.1` (any port) is refused, which stops a web page in the laptop's browser from reaching the console by DNS rebinding |
| the_lab.api's dashboard | **Not embedded or proxied.** The console's CSP (`default-src 'none'`, `frame-ancestors 'none'`) blocks scripts and frames, and a proxied dashboard would run its scripts on the console's origin, where they could read the CSRF token and submit forms; the dashboard also shows job scripts, not trials, and has write actions (`docs/notes/plans/experiment_pages.md` Section 1.2). The research pages below show what the lab itself records instead. Only if WP10 shows that the pinned dashboard builds may the owner, alone, reach it through `thelab.sock` with its Basic Auth (Lambda note §3, item 9), for the visible server only, never for the stand-in and never the hidden server's; the console does not link to it. The lab never writes agent-derived content into the_lab.api's experiment folders; that rule stays as a precaution, but **the claim it rested on is corrected**: review W33 said the pinned dashboard "runs scripts found in an experiment's output HTML" (`detail-panel.tsx:478-495`, not re-read then), and the console plan's reading of the source at the pinned commit is that the output frame is `sandbox="allow-same-origin allow-downloads"`, which does not allow scripts (`OutputDocFrame` in `detail-panel.tsx`; the plan's Section 1.2; not re-read for this revision) |
| Password | `autoresearch console-password` prompts twice and writes `secrets/console_password.scrypt` (mode 600): `hashlib.scrypt` with n = 2^15, r = 8, p = 1, a 16-byte salt, a 64-byte key and `maxmem` = 64 MiB. `maxmem` is required: these parameters need about 128·r·n bytes = 32 MiB of working memory (Percival and Josefsson, 2016, RFC 7914), which reaches the 32 MiB default limit that Python's `hashlib` documentation gives for OpenSSL, and the call fails without it (measured in review W12). With `maxmem` = 64 MiB the call succeeds in the lab's Python on the login node (measured 2026-12-13). A test runs the command and a login |
| Session | A login sets a session cookie signed with `secrets/console_key` (32 random bytes made by `autoresearch start` when absent, never mounted, never logged; no `init` command exists, `plans/phase1_completion.md` G15), `HttpOnly`, `SameSite=Strict`, 12-hour lifetime. Every request except the login form needs the session; every POST also carries the per-session CSRF token. A GET without a valid session, and a logout, is redirected to `/login` (303); any other POST without one is answered 401 with the login page, which says that the form was not sent and shows the text boxes of the lost form under R-SHOW, and nothing is written to the lab; the login page always states the lifetime (D-284). The login form carries a pre-session CSRF token (set in a cookie and repeated in the form). Every POST whose `Origin` header is present and is not the console's own, or whose `Sec-Fetch-Site` is `cross-site`, is refused before anything else, so a web page the professor visits cannot post logins and lock him out (review R3-16). Five failed logins in 10 minutes on one socket lock that socket for 10 minutes and raise `security.console_login`; the stand-in's socket and the owner's are counted separately, so neither can lock out the other (review W32) |
| Pages in Phase 1 (C-44; review builder guesses 5 and 6; console plan and its Revision 1, D-070) | **Dashboard** (`/`, the first page): a line counting what needs you, linked to `/needs`; key figures (experiments finished and running, experiments begun since the current best, trials counted and in flight, open ideas); the direction and its history, with the owner's direction form (it says that a change takes effect at once and is not approved); each problem with its question, success test, baseline, pool left, the gate that blocks its next trial, the current best (rounded) and a chart of each experiment's working score over time; one row per student (task, one-line claim, flow status, whether its summary is out of date); the open ideas (idea notes, the handoffs' `next_ideas`, proposed approach notes) with the idea form; recent meetings; the queue (pending, queued and running batches). **Needs you** (`/needs`, the first page before the dashboard): open approval requests (subject, the requester's note under R-SHOW, the hash); the newest refinement memo with "mark read" (`/memo_read`, a `digest_read` decision with the memo as target; a memo counts as read only when such a decision names it or a later memo, so marking a digest read hides no memo and marking an older memo hides no newer one, D-285), unless it lists nothing under way, nothing ended and nothing waiting; questions (`Q-` records) whose status is `open`, with an answer box and a close button (an answered question leaves the page and the postdoc's follow-up opens it again; an answer is always recorded, and the question becomes `answered` only when its thread holds no follow-up newer than the newest one the form showed, its `seen` field, and stays `open`, with a notice that says so, when the thread cannot be read or its follow-ups cannot be told apart (one reader decides this for the page and for the answer); D-284), and under each open question the postdoc's later messages in its thread as "Follow-up of <time>", newest last (D-188); open alerts with a "clear" form, and a "raise alert" form; reports marked `accepted_by_postdoc` awaiting the professor's mark, each heading giving the outcome of its audits (`pass`, `concerns` or `fail`, with the lab's counts of cells not matching and of comparisons with unequal compute) or "none yet" (D-284). The prose an agent wrote is shown on every page with its placeholders filled (`FlowTools.fill`, under R-VIEW): notes, claims, summaries, reasons, questions, messages and commentary. A report's `tables` are shown on `/needs` and in a candidate's block as indented JSON with their placeholders filled by the same rule, under a label that says the record holds them as typed; the mark's hash is of the stored record, so what a page shows never enters it (D-286). Shown as typed: an approval request's proposed change with the current values shown beside it (data, not prose, compared like for like), what a problem waits on in its edit box, the titles and authors of references, an alert's scope, and the lab's own event summaries. A candidate's placeholder without a released score stays as typed, followed by "(verdict not released yet)" or "(not judged: no score)"; `fill` reads its own note back, so filling a text twice changes nothing (D-284). **Students** (`/students/<agent>`): session, allocation left and the blocking gate per problem, approach notes, each approach's newest summary, requests waiting, reports and their marks. **Experiments** (`/experiments`, filtered by `?problem=` or `?student=`; `/experiments/<A-id or P-id>`): the lab's facts, the student's newest summary, candidates (released status and rounded score only; on an approach's page each candidate nominated from it, on any problem, has a block for checking it by hand: its commit, the version it was tested against, its nominated trials as links, the outcome of the audits of the candidate itself, every report that names it with its mark and the outcome of its audits, and the code change from the baseline commit of the candidate's problem to its commit, which is not checked by the lab and can include code merged from main; a child of `rread` (operation `diff`) reads it from the lab's project clone within the page's time budget and a size limit, under the same rule for a stuck reader as the trials' files (a reader counts as stuck while it or any process it started lives), D-285) and, per configuration, a table of one row per seed with mean, sample standard deviation and "n of m", and the training curves. **Trials** (`/trials/<T-id>`): settings, state, job and charge, the score of each case, curves, and the last lines of `stdout.log`, `stderr.log` and `supervisor.log`; for the owner only, once the trial was uploaded to W&B (`wandb` in `lab.yaml`), a link to its W&B run, computed from the settings and the trial id (D-072); the stand-in's console never shows it. **Meetings** (`/meetings`, `/meetings/<R-id or Q-id>`): every request and question, the lab's facts, the closing summary, and the newest 50 messages of the thread, read with `peek=1` so that looking never marks a message delivered. **Timeline** (`/timeline`, `?kind=<name prefix>`): the newest 200 events of the journal. **Agents:** per agent, its role, state (running, paused, stopped), last activity (its latest line in the proxy request log), policy-refusal counts (Section 6), token use when a lab-side reading exists (C-23), and pause, stop and (for students only, pending Q-SESS-1) replace buttons; an agent whose session record cannot be read has a row that says so and no buttons, and a command for an agent that has no readable record of its own is refused as `no agent` (D-285). What the page shows of a command that was refused or failed is its `reason` and nothing else (Commands row below, D-286): a sentence the lab wrote for a person, or for any other error (a session record that cannot be read among them) the fixed sentence that names only the error's type. **Leaderboard:** the lab's `leaderboard` per problem, each approach linked to its page. **Digest:** the latest digest with "mark read" (a `digest_read` decision; a digest that has one shows "(marked read by ... at ...)" of the newest, and the button stays, D-286) and the items the postdoc made from the professor's words, each beside the sentence it quotes, with "not mine" (Section 3.2). **Message to the postdoc:** a short text box (Plan L1108), posted as Section 6 says. Agent prose is always shown as "written by <agent>, not checked by the lab", and the lab's own facts beside it are made by the lab. A detail page's id must match the id pattern of its page; a malformed, unknown or hidden id is one and the same 404. Both consoles show only runs of `VISIBLE_KINDS` (apart from the owner's Hidden detail page below), found through `Submission.approach_trials(approach, kinds)` (hidden runs carry approach ids, R-VIEW below), and the released, rounded score of a candidate. The owner's pages also leave out the hidden runs (console plan R8), with one exception, **Hidden detail** (`/hidden/<C-id>`; Q-UI-3 (b), D-076): on the owner's console only, for a candidate whose verdict is released (it has an `acceptance` entry in the decision log), a page with no form (no log-out form either) shows each hidden run's score (arm, case, seed, run id), the mean and sample standard deviation per arm of the run scores and of the per-seed mean log scores, and the test statistic and its upper bound, each to 4 significant figures. Before release, for an unknown candidate, a malformed id and every address on the stand-in's console, the answer is the same 404 `no such page` (same status, headers and body). No page the stand-in reads links to it. The owner's text boxes whose text reaches an agent (`console.TEXT_FIELDS`: `reason`, `text`, `paths`, `data`, `title`, `goal`, `idea`) refuse (400) a typed number that equals any shown value in size and digits (as shown, rounded to 3 to 17 figures, or truncated; for a value of size 1 or less also times 100, a percentage; any notation), for every released candidate; the check is off for the stand-in and while nothing is released. It cannot catch a paraphrase, a derived value, a rounding to 2 figures or fewer, or a number written without its decimal point or scaled by anything but 1 or 100. **SVG rules (owner only).** Curves and the score-over-time charts are inline SVG made by the lab (`console.chart_svg`): coordinates and tick labels are numbers the lab formats; a line's colour is one of the classes `s0` to `s7` of the one stylesheet (the CSP forbids `style=`); no agent string reaches any attribute; the y axis is logarithmic only when every value is above 0; a line keeps its last 400 finite points. The stand-in's pages have no SVG: it gets the same numbers as tables. **Hold rules.** Why a trial is held (`waiting_for`), the queue's "held by" column and the history of holds with their times are shown to the owner only. Phase 4's pages are in the row "Phase 4 pages" below |
| Issuing an approval | The form shows the request's `sha256` and submits it with the decision. `serve` refuses the decision if the submitted hash differs from the request's (the page was rendered before a re-issue). The professor approves, rejects (reason required) or sends back (changes required); `serve` appends `{kind: approval, target: AR-id, value, reason, by: professor (stand_in in a test lab), request_sha256}`. A decision on a request that is already closed (decided or `stale`) is refused. Effects: `approve` acts after the check below; `reject` does not act, and trials held for the request become `rejected`; `send_back` does the same, delivers the changes to the requester through its `PostToolUse` hook, and lets it file a revised request at once (review R3-27) |
| Checking an approval (review W2) | When `serve` is about to act on an approved request, it rebuilds the subject from the current lab state with the same function that built it, by the per-type table of Section 3.4, and compares its hash with `request_sha256`. If they differ (the batch's inputs, the target record or the amounts changed), it does not act: it appends an `approval` entry with value `stale` by `lab_manager`, which closes the request, and files a new request for the current action. A request is applied at most once. For `evaluation_change`, `criteria_change` and `ranking_change` there is no lab action: approval closes the request, and the owner carries out the change by a commit to the private repository (review R3-1). No signature is added: only `serve` writes the decision log, and agents mount the notebook read-only (review F19) |
| Marks | The same form shape: the page shows the record's `record_sha256` and submits it, and `serve` refuses the mark if the record's hash now differs (Section 3.2). `digest_read`, `originator_disowned` and alert clearing are plain decision entries `by: professor` |
| Stand-in (test labs) | Provisional (Q-PLAN-3 (a)); review W13. (1) **Console:** a second socket `<sockets>/standin/console.sock` with the same pages; its password is drawn by `autoresearch start`, kept hashed as `secrets/standin_console_password.scrypt`, and given to the stand-in's container in its env file; its entries carry `by: stand_in`. Everything it shows passes R-VIEW, because the stand-in is an agent. It sees experiments through the experiment, trial and student pages and the leaderboard, not the_lab.api's dashboard, which needs the admin login no agent may hold; this differs from the professor's experience and is listed for the owner. **What its pages leave out** (console plan R1, R7, R8): no SVG (tables instead); no hold (`waiting_for`, the queue's "held by") and no history of holds or their times; of the gates that block a next trial only `budget_problem` and `budget_student` (the site budget counts measured hidden charges, Q-BUDGET-3); in the timeline only the events of the allowlist `console.STANDIN_EVENTS`, none of an owner class, and of `trial.state` only the changes of state; no direction form (the owner sets the direction); and never the batch of an owed summary: the page says "a batch", and no page of either console shows its journal position (`seq`), which moves with every hidden event. Every hidden run id is shown as `<hidden>`. The pool figure on the dashboard moves when a candidate is nominated, because the pool agents see charges the nomination's hidden runs at their reserved size (Q-BUDGET-2 (a), open); that is the one thing a hidden run changes on its pages. (2) **Test settings:** a stand-in-only form sets `acceptance.delta`, `acceptance.alpha`, `acceptance.seeds`, `evaluation.overfit_gap`, `ranking.keys` (the only way it sets the ranking; review R3-3) and the acceptance rule's text in `acceptance/`, which is shown to agents by `read_rules` and never run (Plan L1287; build order row 13). Graduation thresholds are not a setting in Phases 1 to 4, because no code reads them before Phase 5; they are written into the stand-in's experience report until Phase 5 defines them (review R3-28). `serve` validates, writes, commits to the private repository and reloads, with a `config_reload` entry `by: stand_in`; no other key can be set. If `lab.yaml` cannot be parsed (the error quotes a line of it) nothing is written, and if the lab manager refuses the reload (its refusal can name the owner's uncommitted files) the files are put back by a second commit; in both cases the form answers only "not applied: the lab manager refused the new settings; its log has why", and the log has the text. A typed value that is out of range is refused before anything is written, with a sentence about that value (D-286). (3) **Relay** `<sockets>/standin/postdoc.sock`, HTTP on a Unix socket like the console: `POST /send {"text": ...}` and `GET /screen`. It takes printable characters only (no control characters, so no escape sequences or mode keys), at most 2000 characters, and refuses text whose first character after leading spaces is `!` or `/` (conjecture: in Claude Code these run a shell command or a slash command). It sends the text with `tmux send-keys -l -t =<lab>--postdoc -- <text>`, then Enter: `=` makes tmux match the session name exactly rather than as a prefix or pattern (tmux 3.3a manual, per review R3-24), and `--` keeps text that starts with `-` from being read as an option. Screen reads use `tmux capture-pane -p -t =<lab>--postdoc` without `-e` and strip control characters. Typed text can also answer a dialog in the postdoc's pane; this is the same power the professor has when attached, and is accepted. **Accepted channel of the test lab** (review R3-5): the stand-in knows the acceptance rule and the ranking it sets (Plan L1287), which agents may not see (Plan L1024), and it types into the postdoc. A student's text it reads could lead it to relay them. S18 in the test lab checks that the ranking keys never appear in the postdoc's or students' messages. Each send is a `relay.sent` event, which also marks the stand-in present (Section 3.2). (4) **Pings** to the professor audience go only to the inbox (Section 8). All of it is removed at graduation |
| Phase 2 additions (revision 6) | Only what each package needs to show its records; the rest of Plan L1058's pages stay Phase 4 (phase2 Sec. 2.16). (1) **`/needs`**: reports awaiting a mark are ordered failed audit first, then `concerns`, then the rest, each with its audit, its review and its `check_findings` beside it (owner, Q-TRUST-1 (c)); open evaluation-class and `hidden_patch_run` requests show the investigation's body unedited (under R-SHOW), the postdoc's case and the dissents; a `hidden_patch_run` page also states the timing channel and the time the scorings will hold the scorer, shows the patch, and names the patched files the private evaluator replaces (Section 5.5.7, item 5); the owner's page of such a request also has the owner-only section of Section 5.5.7, which the stand-in's console never shows (the same 404 as Hidden detail). (2) **Pull requests** (test labs only): each open pull request with "merge" and "close" buttons on the stand-in's console; merge uses `github.merge_token_file`, close the C-32 token; each click is one REST call by `serve` (Section 5.5.6), whose result the next poll sees; a close also writes the `capability_rejected` decision `by: stand_in` (owner, Q-TRUST-2 (a); Section 5.5.6). (3) Audits, reviews and investigations get record pages like reports |
| Phase 4 pages (revision 7; Plan L1058-1068; D-229) | Built for both consoles at any phase, under R-SHOW, with R-VIEW for the stand-in and the CSRF token on every form. (1) **Dashboard** (`/`, the plan's Home): the open ideas also as a board with one column per stage (`idea_note.status` and `idea_card.status`). (2) **Needs you**: open `direction_change` requests with the old and new field side by side, and the newest memo (D-223, D-224). (3) **Findings** (`/findings`, `?problem=`, `?q=` a text filter): the ledger with status, `warranted`, evidence links and the responses; a held claim shows as held. "Mark as wrong", with a required reason, calls `FlowTools.set_finding_status`'s retraction path as the professor; every retraction, whatever the finding's route and whoever retracts, emits `finding.retracted` with the reason to the author, the postdoc and the agents that cited it, and the news names who retracted (D-233). (4) **Library** (`/library`): references and evidence cards with their verified state; "add a paper for the postdoc" calls `Library.add` as the professor; the existing "verify a plain URL" form moves here from the dashboard, as a button per entry. The owner's text is checked for hidden numbers before any lookup leaves the node, and the lookup (arXiv, Crossref only) runs outside the lab lock (D-233). (5) **Plan** (`/plan`): directions, problem statements, memos and the decision log, newest first; the stand-in's page lists only the decision kinds of the allowlist `console.STANDIN_DECISIONS` (`approval`, `mark`, `direction_decision`, `method_disagreement`, `refinement_reversal`, `budget_allocation`, `pool_extension`, `allowance_restore`, `alert_cleared`), and never an approval of a hidden request or of a proposal in `STANDIN_HIDDEN_PROPOSALS` (D-233); "comment" is the existing message to the postdoc. (6) **Meetings** (`/meetings/<M-id>`): packet, positions after unsealing, critique, synthesis, decisions and action items, and a comment form that posts into the thread as the professor (Section 10, items 11 and 12). A decision written in a meeting goes into the meeting's file and the thread only: it sets no mark and decides no request, and the page says so (D-286). (7) **Digest**: every digest, newest first, with `?q=` a text search. The new text boxes whose text reaches an agent (the reason, the paper's identifier, the comment) join `console.TEXT_FIELDS`. `?q=` is at most 100 printable ASCII characters (`console.FILTERS`); the search boxes are GET forms that change nothing, so they carry no CSRF token. Deferred in Phase 4 (Phase 3 plan Sec. 3, Q-P3-3) and built after the owner reversed the deferral on 29 Dec (D-264, D-269), all from phase 3: (a) **reordering priorities** on the Dashboard: "move up" and "move down" beside each open idea post the new full order to `/priority`, which writes one decision of kind `priority` by the professor or the stand-in, `value: {order: [idea ids]}`; the newest is the order, an id that names no idea is refused (at most 1000 ids) and one that is no longer open is ignored when read (`LabView.priorities`; `records.OPEN_IDEA` is the one definition of an open idea). The board lists each column in that order, the unlisted ideas after it. The postdoc's `lab_state` shows it as `professor_priorities` and it gets `priorities.changed`. It is advice: no tool refuses because of it, and `roles/postdoc.md` says to say why when departing from it (lead's reading of C-67 item 9; Q-PG-2). (b) **a per-approach stop** on Students (`/students/<agent>`, form `/stop_approach`, reason required): `FlowTools.tag_work` with kind `approach_stop` does what a reversal's stop does (unfinished trials cancelled, one `approach_stop` decision with what the approach spent, the approach abandoned) without the write-off or the tags, so its trials and findings keep counting; the stop ends the approach as a mark does, so its student writes its handoff note without a closing report and is replaced (D-283); the student and the postdoc are told (`work.tagged`, with the reason). The decision is written first, then the news, then the record; a repeat after a crash decides and tells once, keeps the first decision's reason, and is refused with the other kind. Refused while a candidate of the approach is under hidden evaluation on any problem (so is a reversal; `LabView.evaluating` is the one reader). (c) **usage** on the owner's Agents page only: per agent, the share of the 5-hour and of the 7-day limit used and the time of the reading, as last read by the lab's own usage cycle from the agent's `~/.lab/usage.json` (`Control.last_usage`; the page opens no agent file). These are account-level figures written by the agent and not checked by the lab, not tokens per session; the page says so. (d) **the student count** on Agents is shown and not set (C-59): `reload_config` refuses `students.count`, and raising it while the lab runs would need a new start path |
| Commands (C-29) [WP2a] | `autoresearch start <private repo> [--force-takeover]` checks the lock record and the sockets folder (Section 9), starts the lab's tmux server with session `<lab>--serve` running `autoresearch serve`; it is also the cold start. These commands are clients of `<sockets>/control.sock` (mode 0600 in the 0700 folder, never forwarded, so only the owner on the login node reaches it; review W28): HTTP on a Unix socket served by the same code as the console, `POST /control/<command>` with the arguments as a JSON object, answered `{"ok": bool, "reason": str}` (review R3-14). A refusal the lab wrote as a sentence for a person (a `ValueError` or `KeyError` of its own: an unknown command or argument, an agent that does not exist, a move the agent's state does not allow) is the `reason` as written. Every other error, pydantic's validation error included, can hold a path, a line of a file or the output of podman or git, and the professor may be a stand-in (R-VIEW): its `reason` is "the command failed (<error type>); the lab manager's log has the error", its full text is logged once and is returned under a third key, `detail`, which the command line prints after the reason and the console never shows (D-286). `serve` does the work, so it stays the only writer: `pause [<agent>] [--hold-queue]` (agents suspended; jobs continue unless `--hold-queue`), `stop [<agent>] [--hold-queue]` (wind down and exit, resumable), `replace <agent>` (students only, the owner's answer to Q-SESS-1; it is immediate, for a stuck or misbehaving agent: the student's open requests are closed with the reason "agent replaced" and the postdoc is told once, and its trials run on and stay charged to its approach (Q-FLOW-2, D-073); the automatic replacement at an approach end waits until the student has no `agent` trial in flight; a postdoc's fresh start is a manual step in the operations guide. If the proxy cannot open the new student's socket, the `replace` is refused, the new student stays stopped and the owner is pinged; the lab keeps running (Q-CTRL-5 (b)): stop the student for good, deregister it and start a fresh student, the next generation on its slot, Plan L757; ruling of the lead agent, 13 Dec 2026. The postdoc has one fixed id, so `replace` stays for students only (owner, Q-SESS-1 (a)); a checker's id names its one assignment and its session ends at submission or at its limits (Section 5.5.1), so a checker is never replaced (revision 6 review, finding 21). Package 9a built the student case as far as creating the successor, and each step may be repeated after a crash; package 9c starts it, once the proxy can add its socket, Section 6), `resume [<agent>]` (a lab-wide `resume` restarts every paused agent at once (Q-CTRL-4 (a)) but not agents stopped as `crash_loop`, which restart only when named; for one agent it also clears a usage dispute or a security pause of that agent, Sections 2.3 and 6), `reload`, `void-review <RV-id> --reason <text>` (Phase 2; the owner's word that a failed review failed through a fault of the lab: the review stays in the notebook marked `voided` and counts for nothing, Section 5.5.3, D-180; refused for an unknown, unsubmitted, passed or already voided review, and while a recheck of it is pending or when it passed; a retry after a crash finishes the decision and events), `away on\|off` (Phase 3), `status` (also prints the `ssh -L` command); `ping-check <private repo>` (Phase 4, D-230) prints, for every pinging event, its audience, urgency and `<audience>/<channel>` pairs under the current `pings.audiences` and `pings.routes`, then sends one `[ping-check]` event per audience and urgency through the real channels and prints channel names and answers only; it runs on a scratch journal numbered from 10^9, so the lab's journal and `pings_sent.json` are untouched, deletes its stand-in inbox files once written, and exits 1 if a send fails or a configured channel is not exercised. The console's pause, stop and replace buttons call the same functions (review W20). `start`, `restore`, `console-password` and `attach postdoc` do not use `control.sock`, because no `serve` runs for the first two and the other two need none. `attach postdoc` runs `tmux -S <sockets>/tmux.sock attach -t =<lab>--postdoc` (detach with the tmux key, Plan L140). `console-password` writes only its secret file. `restore <date>` (C-20; records what was lost since the backup) refuses while a live lock record exists. The usage pause uses `pause`; a site ceiling holds only that site's new trials |

**R-SHOW: showing agent-written text to a human** (**Proposed**; review W1, critical; also
W4, W14, W29). Agent text is every string an agent supplied, directly or through a record:
tool arguments, record fields and bodies, request notes, message texts, slugs, and names of
trial output files. It reaches the professor, the owner or the stand-in only under these
rules, all in one function, `show(text, medium)` (`autoresearch/show.py`, built by package
10). In every output, Unicode format characters (category Cf: bidirectional overrides
U+202A to U+202E and U+2066 to U+2069, zero-width characters), surrogates (Cs) and the
line and paragraph separators (Zl, Zp) are shown as a visible code such as `<U+202E>`, so
text cannot display differently from the bytes that are hashed (review R3-20); and every
control character (Cc) other than newline and tab is removed, which stops a terminal escape
sequence. Package 10 applies this first step in every medium, not only Cf and terminals,
because text shown in one medium is often copied into another (`docs/design/records.qmd`
Sections 2 and 6; D-030).

| Output | Rule |
| --- | --- |
| Console pages | Rendered on the server. Every agent string is HTML-escaped. Markdown is rendered with a CommonMark parser with raw HTML, links, images, autolinks, reference links and headings turned off, and the result escaped. Links are shown as plain text with the full URL, never as live links to agent-supplied URLs. Image syntax is shown as text, and no remote image is loaded. Every response sends `Content-Security-Policy: default-src 'none'; style-src 'self'; form-action 'self'; frame-ancestors 'none'`: the pages carry no script, so script injected by an agent cannot read the CSRF token or submit a form |
| Notebook files (read in VS Code) | Frontmatter is written only with `yaml.safe_dump`, with non-ASCII characters as escapes. Agent-written body sections are written as quoted blocks (every line prefixed `> `) under headings the lab writes, so a heading inside agent text cannot pass for a lab section such as "Professor's decision". In agent text `\`, `<` (no raw HTML) and `[` are escaped, so `[text](url)` is no live link and `![…](…)` no image (review R3-21). No code reads state from a body heading |
| Slack | `&`, `<` and `>` are replaced by `&amp;`, `&lt;` and `&gt;` in every field, so `<!channel>`, `<!here>` and `<url\|label>` stay text (Slack's message formatting rules, as cited in review W4). The webhook payload is the top-level `text` only, with `"parse": "none"`, `"unfurl_links": false`, `"unfurl_media": false`, no `link_names` and no blocks, so a bare URL or a plain `@here` in agent text is not turned into a link or a mention (Slack's "Formatting message text", per review R3-15). If a test shows that the incoming webhook ignores `parse: none`, agent text is put in code spans instead (`pings.slack_code_spans`, Section 2.3). Package 10 read Slack's documentation on 13 Dec 2026, which suggested a bare URL would still become a link; the test with the test lab's real webhook on 24 Dec 2026 showed it does not, and an `@here` stays text too (`docs/design/records.qmd` Section 7; D-159). Links are only lab-built paths (notebook path, console page) |
| Email | Fixed subject `[<lab name>] <event name>`, with no agent text. Plain-text body; agent text in it has CR removed. Sent with `sendmail -i -- <mail.owner>` with the message on standard input, never with `-t`; the only header lines are the lab's: `From`, `To`, `Subject`, `MIME-Version: 1.0`, `Content-Type: text/plain; charset=utf-8` and `Content-Transfer-Encoding: 8bit` (review R3-22). A batched email's subject is `[<lab name>] <n> events`. The recipient comes only from the site file. Sender and recipient must be plain addresses, and body lines longer than 200 characters are split into lines of 200 (`show.email_message`; D-030) |
| Terminals | Every agent string a command prints, and every screen captured by the relay, has its C0 and C1 control characters removed (newline and tab kept), which removes every escape sequence |
| File names | A slug from agent text is lower case `[a-z0-9-]`, 1 to 60 characters; if nothing is left, the name is the id alone |
| GitHub (Phase 2; revision 6) | A pull request's title and body are built by the lab (Section 5.5.6). Agent text in them (the `description`, and the list of changed files, whose names come from agent commits) is the Cc, Cf, Cs, Zl and Zp step above, then placed inside fenced code blocks, one for each, whose fence is one backtick longer than the longest run of backticks in the text, so GitHub renders it as text: no link, image, mention, HTML or heading. No agent text goes in the title or a branch name (`lab/<A-id>`) |

S6 gets these attack cases: a request note holding `<script>`, an element with an
`onerror` handler, a `javascript:` link and a remote image, which the console must show as
inert text under the CSP header; a meeting request whose agent section holds a line
`## Professor's decision`, which must stay inside its quoted block; a ping summary holding
`<!channel>`, `<https://example.org|lab>` and a CR LF followed by `Bcc:`, whose Slack text
must stay escaped and whose email headers must be unchanged; a ping summary holding a bare
`https://` URL and a plain `@here`, which must arrive in Slack as neither a link nor a
mention (review R3-15); a cross-site form that posts five logins to the console, which must
be refused without locking the console (review R3-16); a request note holding U+202E, which
must show as `<U+202E>`; a record field holding a
newline and a `---` line, which must read back unchanged through `yaml.safe_load` and leave
the frontmatter intact (review W14); and an agent string with terminal escape sequences
printed by `autoresearch status`.

## 8. Events, pings and the digest [WP2b]

**Audiences and channels** (Plan L1073-1089; the split is the plan's **Proposed** one).
Channels are `slack` (incoming webhook), `email` (local `sendmail`, to the site file's
`mail.owner` only) and `inbox` (one JSON file per event in `<paths.scratch>/standin/inbox`,
for the stand-in). Each event has a default audience (`professor` or `owner`), an urgency and a
class. `pings.audiences.<audience>.normal` or `.urgent` gives the channels;
`pings.routes` overrides an event's audience or urgency. Every event is in
`state/events.jsonl`; the table lists only those that ping.

**Stand-in labs** (Plan L1291; review W11). The professor audience is the stand-in's
inbox and nothing else (Section 2.3). The owner receives only events of the classes
`usage`, `allocation`, `security` and `hidden`; an owner event of class `operations` goes to
the stand-in's inbox instead, except `scorer.failed`, `lab.io_stalled` and an `agent.died` that stopped an agent for repeated deaths (`data.cause: crash_loop`), which the stand-in cannot act on and which stay with the owner (D-160). `agent.idle`, `lab.idle`, `lab.stalled` and `agent.no_progress` also go to the owner in a stand-in lab. `Pinger` refuses an empty `audiences.owner.urgent` unless `lab_manager.agent_command` is set (a rehearsal, whose driver plays the owner); a lab with no `pings` section is allowed and logs at start that nobody will be pinged. The owner audience may never list the inbox (Section 2.3). Class `hidden` (events about hidden material) always goes to
the owner and never to the stand-in or any agent, because the stand-in is an agent under
R-VIEW. This departs from the plan's "pings during the test go to the stand-in" and is
marked for the owner.

**Hidden class, one rule** (review R3-18). An event is class `hidden`, whatever its name and
the table's default, if its subject is an `H-` or `L-` run or a candidate's hidden
evaluation, or if it concerns `budget.lab_checks` or hidden cases. So a `scorer.failed`,
`lab.io_stalled` or `trial.state` failure of a hidden run never reaches the stand-in or the
digest. As built (`pings.event_class`; D-030), the rule is decided in one place and fails
closed: an event is hidden if its `data.hidden` is true (the emitter marks an event that
carries a hidden evaluation), and also if an `H-` or `L-` run id (from Phase 2 also an `HW-`
scoring id, Section 5.5.7) appears anywhere in its subject, summary, links or data. The id is searched without word boundaries, only a capital
letter before it excluding a match (so `AL-000123` is not an `L-` run), because `\b` let an
id after a line break, an underscore or a letter through (review of WP10).

| Event | Audience | Urgent | Class | Source |
| --- | --- | --- | --- | --- |
| `approval.needed` (any `AR` type) | professor | yes | research | Plan L1077 |
| `question.for_professor` (`ask_professor`, a new question or a follow-up that does not close) | professor | yes | research | Review W18, D-188 |
| `meeting.professor_requested` | professor | yes, with the file path | research | Plan L1078, L518 |
| `report.accepted_by_postdoc` | professor | from Phase 2 yes for a report whose audit failed (owner, Q-TRUST-1 (c)); otherwise no. A closing report ends one approach and is not urgent: "a finished problem" (Plan L1077) is the urgent `approval.needed` of the `problem_finished` request (D-279) | research | Plan L1085 |
| `alert.raised` | professor | yes | research | Plan L1079 |
| `alert.cleared` | professor | no | research | Review W9 |
| `lab.paused` (`usage`, `site_ceiling`, `command`, `stalled`) | owner | yes, at most once an hour per cause | usage | Plan L1080; review R3-4 |
| `agent.paused` (`usage_dispute`, `security`) | owner | yes | security | Sections 2.3, 6; reviews R3-4, R3-7 |
| `agent.policy_refusals` (one agent past `pings.policy_refusals_per_hour`, identical `POLICY_REPEAT_SECONDS` refusals counted once per window; `data.rules` is the hour's count by rule) | owner | no | security | Section 6; review R3-6; D-198; D-208; D-260 |
| `security.refused`, `security.console_login`, `lab_manager.takeover` | owner | yes | security | Plan L1081; Sections 6, 7, 9 |
| `lab_manager.restarted` | owner | yes | operations | Plan L1082; Section 9. "Could not be restarted" needs an outside watchdog, which Perlmutter does not allow today (Plan L724), so it is not sent |
| `scorer.failed` | owner | yes | operations (or `hidden`, by the rule above); grouped per student | Section 4; review R3-7 |
| `lab.io_stalled` | owner | yes | operations | Section 9, R-READ. Also raised once, with `data.source: pause`, while the record of a lab-wide pause or stop (`state/pause.json`) cannot be read: no agent starts, the agents that run are still watched, and the usage rule and the stall pause wait until the owner's lab-wide `resume` or `stop` replaces the file (D-270) |
| `wandb.failed` | owner | no | operations | The upload to W&B failed four times in a row (a pass and its retries after 1, 4 and 16 minutes); the next fixed time tries again without a second ping; D-072. `wandb.uploaded` (the trials of one pass) is a journal-only event: no ping, shown on the owner's timeline only |
| `audit.start_failed` | owner (also in a stand-in lab) | yes | operations | A skeptic could not be made for a target for a reason that is not a refusal (the server's registration cap, a failed clone; `Checkers.start_audits`); once for each target, the audit waits and is tried again at every step; D-192 |
| `claude_token.expiring` | owner | yes | usage | Plan L1083; C-43 |
| `usage.reading_missing`, `usage.reading_disputed` (once per agent until cleared) | owner | yes | usage | Plan L851; Section 2.3 |
| `budget.site_ceiling` | owner | yes | allocation | Plan L906 |
| `budget.lab_checks` (the problem's lab-check budget is used up; planted runs wait) | owner | yes | hidden | Section 2.3; review W25 |
| `evaluation.cases_exhausted` (selection or locked cases at their use limit, C-9) | owner | yes | hidden | Section 2.3; review W25 |
| `planted.failed` (a planted or known-answer run gave the wrong answer, `data.reason: wrong_answer`; from Phase 2 also `not_ended`, a planted run not ended at its problem's release time, `lab_fault`, a planted run the lab lost, and `bad_methods`, an unusable methods file, Section 5.5.5) | owner | yes | hidden | Section 3.4; reviews W17, W25 |
| `pings.channel_failed` | the same audience, on its other channels | yes | — | Below; review W26 |
| `key_finding.posted`, `key_finding.finalized` | professor | no | research | Plan L1084 |
| `key_finding.released` (a key finding's claim is pushed; the claim rides in `data.text`) | every student and the postdoc, not its originator | no | research | Section 5.5.8; D-138 |
| `key_finding.held` (the quick check did not pass), `finding.asked`, `finding.answered`, `finding.retracted` | the postdoc; the author; the asker; every agent | no | research | Section 5.5.8; D-139 |
| `method.disagreement` | professor | no | research | Plan L1086 |
| `budget.80_percent` | professor | no | research | Plan L1087 |
| `agent.no_progress` | professor, and the owner in a stand-in lab | no | research | Plan L1088; D-160 |
| `lab.stalled` (the stall clock of `stall_pause_hours` passed half its time; repeated every `idle_repeat_minutes`; says when the lab pauses itself) | professor, and the owner in a stand-in lab | yes | research | D-160 |
| `agent.idle` (a running student had no turn for `student_idle_hours`; news for the postdoc, which checks on it; not while a candidate of the student is under hidden evaluation, `LabView.evaluating`; repeated every `idle_repeat_minutes` while the spell lasts) | professor, and the owner in a stand-in lab | yes | research | Q-FLOW-3, D-101, D-113, D-160 |
| `lab.idle` (nothing in flight and no student's turn for `lab_idle_minutes`; repeated every `idle_repeat_minutes` while the spell lasts) | professor, and the owner in a stand-in lab | yes | research | Q-FLOW-3, D-101, D-160 |
| `digest.ready` | professor | no | research | Plan L1089 |
| `backup.failed` | owner | yes | operations | D-058; built with Phase 1's `serve` wiring (R5-43) |
| `question.answered`, `approval.decided`, `relay.sent` | journal only, never a ping | no | none | Section 7; the hooks read the first two (R5-43) |
| `agent.replaced` | journal only, never a ping; addressed to the postdoc (`data.agent: postdoc`), whose hook reads it; `data.successor` names the successor, and marks in the journal from where it is told of the trials it took over (D-255) | no | none | `Control.replace`: the old student's open requests were closed with the reason "agent replaced" (`FlowTools.close_replaced`; Q-FLOW-2, D-073) |
| `request.opened` | journal only, never a ping; addressed to the postdoc (`data.agent: postdoc`), whose hook reads it | no | none | `FlowTools.open_request`: a student's request, report or approach note reached the postdoc; the summary names only the reason and the requester; wakes an idle postdoc (D-078) |
| `problem.opened` | journal only, never a ping; no agent's news | no | none | `FlowTools.write_problem_statement`: the summary names only the problem id. A student sees a problem once it has a share of it or an approach to it (`LabView.problems_of`), so a new problem is not its news (D-081) |
| `budget.allocated` | journal only, never a ping; addressed to the student given the share (`data.agent`), or to the postdoc when the lab lowers a replaced student's share to what it spent (D-153) | no | none | `FlowTools.allocate_budget`, `FlowTools.lower_replaced_shares` (once the replaced student's wind-down has ended and nothing of it is in flight), and `FlowTools.apply_approved` for an approved `large_compute` share: the summary names only the student and the problem id; wakes the idle student, who may stop while it sees no problem (D-081) |
| `verdict.released` | professor; addressed to the student of the candidate's approach (`data.agent`), which wakes it | no | research | `TrialTools.step`, at the verdict's release time, with the `acceptance` entry: the summary names the candidate and its verdict (D-085) and, for `accepted` and `rejected`, its reason, made only of values agents already see: `acceptance.delta`, the candidate's level, the reference whose rerun it was compared with (or "the reference") and its mean log score rounded to delta (the leaderboard's `full_rounded`), which the released `acceptance` entry also holds; a rejection says a gain was "not shown", no more; never the statistic, the bound, an unrounded score or a hidden run id (D-221). The one event naming a candidate that is not `hidden`: it says nothing the released entry does not |
| `request.replied` | journal only, never a ping; addressed to the other side of the thread (`data.agent`): the student who asked, or the postdoc | no | none | `FlowTools.reply_request` and `FlowTools.agree_approach` (subject the approach): the summary names only who replied, the request or approach id and its new status; `data.by` is who acted (the postdoc's are its progress, `control.progress_times`); wakes the idle student, or the idle postdoc for a student's follow-up (D-078) |
| `intent.notice` | journal only, never a ping; addressed to the receivers (`data.agent`, a list; older journals have one event for each receiver with a string): the owner of a still-active approach that an intent repeats, or the postdoc and the students on a problem the intent answered `addresses` or `informs`; the receivers that get the same text share one event | no | research | `FlowTools.answer_preflight` (phase 2; one event per text, D-196): the summary names the intent and its author and gives the author's words marked as the peer's, with hidden-id look-alikes masked; wakes the idle receiver |
| `checkpoint.posted` (`post_checkpoint`) | journal only, never a ping | no | research | Section 5.3, gate 6: its journal position ends an owed summary (`Submission.summary_due`); the stand-in's timeline lists it |
| `agent.permission_prompt_restart`, `pr.opened`, `pr.conflict` | professor | no | research | Plan L781; C-19; Plan L963 |
| `github.failed` | owner | no | operations | four polls of GitHub in a row failed (Section 5.5.6; D-143) |
| `pr.rejection_lifted` | owner | no | research | a pull request the owner closed is on `main` after all (reopened and merged): its rejection no longer blocks new work (Section 5.5.6; D-143 (31)). Once for each pull request |
| `main.moved` | journal only, never a ping; news for every agent (`lab_view.BROADCAST`) | no | research | `adopt_main`, whenever the lab's `main` moves: `follow_main` at `serve`'s start (a lab with no `github` settings; with them GitHub is the source of `main` and `follow_main` does nothing) and `Pulls.fetch_main` (each poll of GitHub, D-250) (D-178). The summary names both commits and tells a branch to merge `main` before its next trial |
| `main.diverged` | owner | no | operations | `follow_main` at `serve`'s start (D-178), or `Pulls.fetch_main` at a poll of GitHub (once per refused `main`, D-250): the origin's (GitHub's) `main` does not contain the lab's, is not a commit, or fast-forwards student work, so the lab kept its own; the summary names what was found and the lab's commit. Repeats at every start until the owner reconciles them |
| `checker.limit_reached` (a checker reached `max_tool_calls` or `max_minutes`; the lab wrote its record, or with `data.reason: budget_review` wrote none and keeps the assignment open) | owner; with `budget_review` also news for the postdoc (`data.agent: postdoc`) | no | operations | Section 5.5.1 (revision 6) |
| `trial.minor` | journal only; a batch was flagged `minor`, or changed only configuration files, and ran without an early review (`data`: `commit`, `from` the covered commit it was counted from, `lines`, `config_only`, `student`); the reviewer of a range that holds the commit sees it in `lab_state` (Section 5.5.3, item 6) | no | none | Section 5.5.3 |
| `audit.submitted`, `audit.refused`, `review.submitted`, `investigation.submitted` | journal only, never a ping; `audit.refused` (D-136, once per report) tells the postdoc that a report's audit cannot start (no branch while the report names trials, or no baseline commit), and any other failure to start an audit is `audit.start_failed` (a ping, above); `audit.submitted` is addressed to the target's author and the problem's postdoc, `review.submitted` to the student of the reviewed approach, the problem's postdoc and, when it differs, the agent that requested the review (the postdoc waits for both before it accepts a report; D-149), and `investigation.submitted` to the postdoc (`data.agent`); each wakes its addressee (Section 5.4, Stop rule). A submission is one event: `data.agent` is a list (the author, a review's requester and the postdoc; the postdoc alone for an investigation), D-186 | no | none | Sections 5.5.1 to 5.5.3 (revision 6) |
| `review.voided` | journal only, never a ping; one event addressed to the author of the reviewed approach and the postdoc (`data.agent`, a list; older journals have one event for each addressee with a string; `data.approach`, `data.reason`); it wakes each addressee. The owner voided a failed review that the lab failed, not the code, and the review no longer blocks the approach | no | none | `Checkers.void_review`; Section 5.5.3; D-180, D-196 |
| `citation.flagged` (a fetched commit cites an unknown or unverified key in a code comment) | journal only, never a ping; one event addressed to the commit's author and the postdoc (`data.agent`, a list; older journals have one event for each with a string; `data.keys`, `data.commit`) | no | none | Section 5.5.2; phase2 Sec. 2.10; D-196 |
| `capability.rejected`, `pr.merged`, `pr.closed` | journal only, never a ping; `capability.rejected` is addressed to each student whose trials used the rejected pull request | no | none | Section 5.5.6; Plan L965 |
| `problem.opening_waits` (a problem's opening runs were refused, Section 5.5.5 item 5) | owner; the postdoc as news (`data.agent`) | yes | allocation | Section 5.5.5. Once for each cause and problem |
| `problem.ready` (a problem's release time came, Section 5.5.5), `what_if.done` (a working-case what-if run's results are released) | journal only, never a ping; `problem.ready` is addressed to the postdoc, `what_if.done` to the investigator of the study (`data.agent`) | no | none | Sections 5.5.5, 5.5.7. A `hidden_patch_run` request's `approval.needed` concerns hidden cases, so its emitter sets `data.hidden` and it is class `hidden` by the rule above: the owner only |
| `meeting.opened`, `meeting.unsealed`, `meeting.critiqued`, `meeting.professor_replied`, `meeting.closed` | journal only, never a ping; the steps of a meeting (Section 10, item 11) and of a meeting with the professor (its reply and its minutes), each addressed to the agents it concerns (`data.agent`, a list), which wakes an idle one: a round's invitees, the invitees again at the unsealing, the postdoc and the convener at the critique, the invitees at the professor's reply, and the invitees other than the writer when `write_synthesis` closes the meeting. `meeting.closed` gives the number of decisions and action items, never their text (D-262) | no | research | Section 10, item 11; D-226, D-262 |
| `problem.waiting`, `waiting.review` | journal only, never a ping; `problem.waiting`: a problem's `waits_on` was set, changed or cleared, news for the students on it and the postdoc; `waiting.review`: a problem that another waits on posted a key finding or put code on the pending branch, or a student of the waiting one answered `use` or `test` to its finding, news for the postdoc, who reviews the entry (`set_waiting`; R5-23, D-266) | no | research | C-19 |
| `priorities.changed` | journal only, never a ping; news for the postdoc (`data.agent`) that the professor's order of the open ideas changed, naming who set it (the professor or the stand-in) (Section 7; D-269) | no | research | C-19 |
| `move.proposed`, `move.answered` | journal only, never a ping; a proposal to move a student to another problem is news for that student, and its answer is news for the postdoc (`data.agent`), each with the reason given (`data.text`, hidden-run ids masked); phase 3 (R5-29, D-265) | no | research | C-19 |
| `agent.stop_gate_exhausted` | journal only, never a ping; news for the agent the Stop gate let go (`data.agent`), which wakes it. The professor hears of a stuck agent from `agent.no_progress` (D-095) | no | research | C-19 |

**Limits** (reviews W3, R3-7; **Proposed**).

1. Agents cannot multiply professor pings: requests and questions are capped per agent
   (`duplicate_open`, `max_open_requests`, Section 5.1), and policy refusals are counted,
   pinging only past a threshold (Section 6).
2. **One grouping for every owner event**, in `serve`, keyed by (event, agent, rule,
   audience), where "agent" is the agent the event is about (for `scorer.failed`, the
   trial's student), "rule" is the refusal rule or the cause (empty if none), and the
   audience is in the key because one event name can be routed to two audiences, for
   example a hidden and an agent-visible `scorer.failed` in a stand-in lab, and merging them
   would leak (D-030). The first event of a key goes at once; later ones are held and sent
   as one event with a count and the latest event's subject, summary and links, at most one
   per 10 minutes per key (one per hour for `lab.paused`). `pings.channel_failed` is never
   grouped. The proxy does no grouping of its own (Section 6).
3. **Batching per channel.** At most one email and one Slack message per audience per
   `pings.batch_minutes` (15), urgent or not. The first goes at once; later ones in the
   window go together at its end, in one message listing each event, with a count. A message
   lists **at most 50 events** and ends "and N more; see the console", as the backlog summary
   already does, so a long outage cannot build one message too large to send that then
   blocks the channel at every retry (ruling of the lead agent, 13 Dec 2026;
   `issues/ping_batch_size_unbounded.md`; not yet built). The stand-in's inbox has no window:
   one file per event.

**Delivery** (review W26; **Proposed**).

1. **At least once.** The pinger records one cursor per audience and channel
   (`<audience>/<channel>`) in `state/pings_sent.json`, kept below the oldest event still
   waiting, and resumes from it after a cold start; a crash can repeat a message and never
   loses one. The journal is the queue: the pinger keeps none of its own, and one bad
   journal line does not stall delivery (D-030).
2. **Failure.** A failed send is retried after 1, 2, 4, … minutes, up to 60. After 3
   failures in a row on one channel, `pings.channel_failed` is sent once on the audience's
   other channels, and the console's status line shows it. Events wait for the channel
   meanwhile.
3. **Backlog.** Undelivered events older than 24 hours at a cold start are sent as one
   summary per channel (counts per event name and a link to the console), not one by one.
4. **Text.** A ping's text is the event's `summary` and lab-built links under R-SHOW
   (Section 7). It never holds a hidden case or a per-case full-evaluation number
   (Plan L1037), and anything sent to the stand-in passes R-VIEW.
5. **Log.** Each send is logged with the channel's answer: Slack's HTTP status, `sendmail`'s exit
   status, or the inbox file's name. A failure is logged by its answer (for an `OSError`, its type,
   `strerror` and errno), never by its error text, which can hold the owner's address (D-230).

**Digest** (Phase 1 minimum; Plan L1274, L1093-1095; review W10). At `digest.time` in
`digest.timezone`, `serve` writes `digests/D-<date>.md` and raises `digest.ready`. Its facts
come from lab records (the_lab.api's `GET /digest` is a deprecated alias of its
leaderboard, `routes/overview.py:659`, and is denied to agents). Phase 1 facts, since the
last digest:

1. Per student: trials finished, failed and pending; node-hours charged; its approach and
   status.
2. Per problem: pool used and left; candidates nominated and verdicts released, with
   rounded scores; for a problem that waits, what it waits on and for how many days
   (R5-23).
3. The postdoc's decisions: the approaches created in the period with their status, the
   objections made in the period, reports accepted or returned, allocations, pool
   extensions. (The records give no time at which an approach was agreed, so package 10
   lists approaches by creation; `docs/design/records.qmd` Section 6.)
4. What waits for the professor: open requests, questions, alerts, and reports awaiting a
   mark; and the items made while he was present (Section 3.2).
5. Policy-refusal and security-event counts per agent and rule, never their details.

The digest is in the agent-readable notebook, so it never includes a `hidden` event or a
fact drawn from one (review R3-18).

The postdoc's commentary (`write_digest_commentary`) is optional and is added to the body
when written. From Phase 2 and 3 the digest adds findings, idea notes, refinements and their
spend, allowance counts, key-finding and request counts, and the memo (Plan L1095). Revision 6
fixes the Phase 2 lines: new intents and idea notes, audits, reviews and investigations by id and
verdict, and the fault requests with dissents by id and count (Plan L984); as ids and counts only,
since the digest holds no agent text. As built (D-222), its `checks` group lists the period's
catches by id and count: reviews with verdict `fail` or `not_finished` that are not voided (number of
findings), audits that are not `pass` (target, verdict, `rederived` cells with `match: false`,
`compute_compared` entries with `equal: false`), reports whose lab `checks` is `failed` (the codes of
`check_findings`), and `citation.flagged` events per author; refusals stay counts per agent and rule.
Investigations are not listed yet. The
digest is built by `digest.build_digest`, a pure function of the lab's state that holds only
ids, counts and numbers, never agent text (D-030); loading that state and the layout of the
console page are package 10's second part.

## 9. Durable writes, safe reads and cold start [WP2a]

**R-READ: reading a file an agent or a trial could have written** (**Proposed**, reviews F1,
M1, M2). Agent code knows the host paths (this layout is public), so any path in those trees
may be a link to a file only the owner should read, a FIFO, a device, a huge file or folder,
or a file on a stalled filesystem.

| Read | Where |
| --- | --- |
| `~/.lab/usage.json` | Agent home (Section 2.3) |
| `started`, `exit`, `stdout.log`, `stderr.log`, `out/` (outputs, `train_log.jsonl`, `.hydra/config.yaml`), `score/result/` | Trial folder (Sections 3.4, 4.1, 4.2) |
| The bundle in `fetch/<agent id>/` | Gate 3.3 |
| `/in` | Inside the scorer container (Section 4.1) |

Not R-READ, with the reason: `inputs.json` and `cancel` are written by `serve` into a mode-0700
folder that only it, the job script and (read-only, `inputs.json` alone) the trial container
reach; `session_id` is generated by `serve`, never read from the agent home (Section 3.4);
the offline W&B folder is never read (Section 12, D-072). Git on the host reads only the
lab's own clones, through `lab_git` (gate 3.3), and the_lab.api's git runs without system
or global configuration (Section 1.5).

1. **Names.** A path is a list of names below a trusted folder descriptor. Each name must be
   non-empty, not `.` or `..`, and free of `/` and NUL; absolute paths are refused (Python's
   `os.open` ignores `dir_fd` for an absolute name, measured, review M1).
2. **Walk without following.** Open each name with
   `os.open(name, O_PATH | O_NOFOLLOW, dir_fd=parent)` and `fstat` it. A link is refused (with
   `O_PATH | O_NOFOLLOW` a link opens as itself, so this check comes first). Every name but
   the last must be a folder; the last must be a regular file. FIFOs and devices are refused
   here, before anything opens them for reading, so no driver's open runs. A regular file
   with more than one hard link is refused too: a hard link is the one kind of link
   `O_NOFOLLOW` cannot see (D-028; `docs/design/scorer.qmd` Section 8).
3. **Reopen to read.** `os.open(f"/proc/self/fd/{n}", O_RDONLY | O_NONBLOCK)`, then `fstat`
   again: same device and inode, still a regular file.
4. **Size first.** Check `st_size` against the caller's cap before reading, and read at most
   cap + 1 bytes.
5. **Listings.** A folder found by the walk is reopened through `/proc/self/fd/<n>` with
   `O_RDONLY | O_DIRECTORY` and listed with `os.scandir` on the descriptor. (The built
   scorer opens folders with `O_NOFOLLOW | O_DIRECTORY` instead; both refuse links, and a
   folder cannot be a FIFO; `docs/design/scorer.qmd` Section 8.) Link entries are
   refused. At most 10 000 entries per listing and a depth of 8; more is refused.
6. **Out of process, with a timeout.** `serve` never reads these files itself. It starts a
   short-lived child process (the lab's Python with `-I`) that performs a batch of reads
   (for example one 30-second poll's worth), takes its requests on standard input and returns
   capped results on standard output. After 30 s `serve` kills the child with `SIGKILL` and
   stops waiting for it. A child stuck in an uninterruptible filesystem read (for example on
   Lustre) ends only when the read returns, but `serve` neither waits for it nor joins it
   at exit. The source is then marked stalled and not read again until a probe succeeds, and
   `lab.io_stalled` is raised to the owner. A trial whose files time out twice becomes
   `failed: lab_io`, not charged to the student (Section 4). This replaces revision 1's
   thread timeout, which could not stop a blocked read (review M1).
7. **No echo.** An error names the path and the rule, never the file's content.
8. **Modes of the `files` operation** (console plan R6; `rread.read_files`). Besides the default `json` mode, two
   modes serve the console's trial pages. Both open the file under steps 1 to 3 and read from its end with positioned
   reads; they take no size cap (a log may be any size), only the size at open, and they differ from step 4 in that
   alone. `tail` returns `{"text", "truncated"}`: the last 200 lines of at most the last 32 KiB, decoded with
   replacement characters (a first line that may be cut is left out when the file is longer). `series` reads at most
   the last 8 MiB of a `train_log.jsonl` (`partial` is true when the file is longer; its first, cut line is left
   out) and returns `{measure: {"points": [[step, value], …], "dropped": int, "partial": bool}}`. A line counts
   only if it is complete, at most 4096 bytes and a JSON object whose `step` is an integer (not a boolean) from 0 to
   2^53; of its other entries only the first 16 distinct names that match `[A-Za-z0-9_./-]{1,64}` are kept, each
   if its value is a finite integer or float (not a boolean), rounded to 6 significant figures. Per measure the
   points are sorted by step (the last value of a repeated step is kept), and a curve of more than 200 points is
   thinned to the lowest and highest point of each of 100 buckets and the first and last point. `loss` and the
   first three other measures are returned. A malformed line or value is counted in `dropped`, never raised. A
   child's output stays under 1 MiB, and the console starts one child per configuration.

`openat2` is not used: Python 3.12 has no `os.openat2` and glibc 2.38 has no wrapper
(measured, review M1). Inside the scorer, steps 1 to 5 run in the scorer's own process,
which `serve` kills after `evaluation.scorer_timeout_minutes`. Steps 1 to 5 exist once, in
`autoresearch/scorer.py` (`open_regular`, `list_tree`, `read_file`), and the gate-3 bundle
import (`git_fetch`) uses the same open (D-028). Step 6 is not yet built: until `serve`
runs the scorer's result check and the bundle read in its reader child, a stalled file
system can block `serve` (the former issue `scoring_can_block_serve`, since fixed (decision log)).

A refusal makes the trial `invalid` (outputs), drops the reading (usage), or refuses the
fetch (bundle). Tests, joining S18 and S19: a link, a FIFO, a device file, an oversized file,
a name with `..`, an absolute name, and a folder of more than 10 000 entries in `out/` and in
the agent home in place of `usage.json`; a prediction file in a full evaluation that links to
`/refs/<case>.npy`, which the scorer must refuse; a reader child that hangs, which `serve`
must survive and exit past; and an agent clone whose `.git` is a link, a `gitdir:` file or
has an `alternates` file, which must yield no host data in the bundle.

**Write rules** (C-35, adopted; **Proposed** details):

| File type | How it is written |
| --- | --- |
| JSON and markdown records | Write to `<name>.tmp.<pid>` in the same folder, flush, `fsync` the file, `os.replace` onto the name, then `fsync` the folder. The lab's one write function is `trial.write_durable` (with a `mode` argument, so a secret is never world-readable even briefly), used by records, sessions, the lock record, pings, scoring and the trial supervisor. It lives in `trial.py`, not in the_lab.api's `jsonio.write_text_atomic` as revision 4 said, because `trial.py` runs alone on compute nodes with the standard library only and the_lab.api is not installed in the lab's environment (`docs/design/records.qmd` Section 6, `sessions.qmd` Section 9) |
| JSONL logs | Opened with `O_APPEND`; one complete line (with `seq`) per `write`, then `fsync`. On start, a last line without a newline is cut off and logged |
| Notebook commits | After the file write: a commit of the named paths only (`commit --only -- <paths>`) through `lab_git` (hooks, global and system configuration off, and no search for a repository above the folder, D-286) with `-c core.hooksPath=/dev/null`, one commit at a time (`records.notebook_commit`; D-030). On start, a stale `.git/index.lock` with no running git process is removed, and record files written but not committed are committed as "cold-start recovery". This departs from Plan L800 ("a half-made commit is discarded"): a record on disk may already have been acknowledged (next row), so discarding it would lose an acknowledged write |
| Order | A request is acknowledged to an agent or the console only after its record is on disk (Plan L795) |
| One writer | `autoresearch serve` is the only process writing `state/`, the notebook and the library. The lock record below stops a second copy on any node |

**Lock record** `state/serve.lock` (**Proposed**, review F4). Home is shared by all login
nodes, so the lock lives there.

1. `serve` creates it at start exclusively, holding `host`, `pid`, `process_start`,
   `started_at` and the sockets folder path. As built, a finished temporary file is
   `os.link`ed onto the name, so the record is never half written and two nodes sharing
   home cannot both create it; races on one host are serialized by `flock` on
   `serve.lock.claim` (`docs/design/sessions.qmd` Section 3; D-029). A clean `stop` moves it to `serve.lock.last`, whose sockets folder
   the next `start` on the same host reuses (D-083).
2. If it exists and names this host: the old copy is alive if that pid runs with the same
   `process_start`; then `start` refuses. Otherwise the record is stale and is replaced.
3. If it names another host: `start` refuses, saying which host. The owner runs
   `start --force-takeover` only after confirming that the old node is down (for example,
   the old node does not answer or its processes are gone). The new record keeps the old one
   as `took_over_from`. The takeover is a decision-log entry (`kind: takeover`) and raises
   `lab_manager.takeover`. A live process on this host is never taken over, even with
   `--force-takeover`.
4. S16 adds a two-node case: a second `start` on another node while the first runs must
   refuse.

**Submission without double counting** (Plan L799):

1. Append `trial.submit_intent` with the batch id, the attempt number and the trial ids.
2. Create the the_lab.api experiment with `meta.lab_batch_id` and `meta.lab_attempt`, then
   start it.
3. Append the trial state the experiment's status gives (Section 4: `queued`, `pending`,
   `failed` or `submit_unknown`), never `queued` for an experiment the_lab.api has not
   confirmed. Slurm's job name is `thelab-<label>` (`executors/slurm.py:636`).

**Cold start** (`autoresearch start`), in order:

1. Check the lock record (above).
2. Check the sockets folder (Section 1.2): reuse the recorded one if it passes, refuse if it
   exists and fails, otherwise create a new one; write the lock record with its path.
3. Check both configuration repositories are clean and valid.
4. Repair JSONL tails and the notebook (write rules above).
5. Write `.the_lab/preamble.sh`, and `.the_lab/instance.id` if absent, in both lab clones
   (Section 1.5). Remove the the_lab.api lifecycle lock folder if no git process runs
   (audit §2, P3 risk).
6. Start both the_lab.api servers with the environment of Section 1.5, which re-attach to
   running Slurm jobs (`runner.py:223-229`); WP4's P3 task resumes for every unconfirmed
   submission.
7. Reconcile submissions. For each batch with a `trial.submit_intent` and no later state for
   its trials, list the server's experiments with that `meta.lab_batch_id` and take the one
   with the highest `meta.lab_attempt`. Any lower attempt that is not terminal is cancelled
   through the_lab.api and logged (rule 4 of Section 4 means this should not happen). Then,
   by the highest attempt's status:
   - none, or `failed`: classify the recorded error as at submission (Section 4): a Slurm
     limit gives `pending` (the next submission is attempt + 1), anything else
     `failed: submit_error`;
   - `pending` in the_lab.api (created, never started): start it, then follow step 3 of the
     submission above;
   - `running` with `meta.slurm_submit_unknown`: `submit_unknown`, which P3 settles;
   - started and confirmed: `queued`, after which the trial folders give `running` and later
     states.
   Cancel requests recorded before the crash are applied as Section 4 says.
8. Compute budget counters in memory from run records and results (Plan L796).
9. Deregister every final agent (a `replaced` student, a checker `stopped` as `submitted` or `limit_reached`; one with a
   wind-down pending waits for its last stop), so that their places are free, before any agent is created or registered;
   then register the `lab_manager` identity if `state/lab_manager_api_id` is missing, and re-register every other agent
   whose the_lab.api id the server no longer knows (Section 6; D-192);
   reload open approvals and sealed files, still sealed.
10. Clean up after the crash: remove the whole `<sockets>/env/` folder (an env file a crash
    left holds both secrets; D-029); kill and remove any leftover `<lab>--scorer-*` and
    `<lab>--fetch-*` container; delete every `score/` folder, every `fetch/<agent id>/`
    folder, and the `cases/` and `methods/` copies of every trial that is not `queued` or
    `running`; queue scoring again for every `finished` trial.
11. Start the proxy (one socket per live agent), the console and the control socket.
12. Rewrite the managed settings (Section 1.2) and resume agents in admission order
    (postdoc, reviewers, skeptics and investigators, students; Plan L787), each with
    `--resume` and `--system-prompt-snapshot=off` (Section 1.4) and a catch-up message
    through R-VIEW. Agents whose record says `running` or `start_failed`, and agents created
    but never started, are started; a session that survived the crash in tmux is ended and
    resumed, not adopted (D-029). Before each start, a leftover container and tmux session
    of that name are ended, so one agent never has two containers.
13. Emit `lab_manager.restarted`.

S16 tests it by killing the process between each pair of steps. Package 9a built the
order with marked hooks for the steps later packages own (3, 4, 5, 7, 8, 13, and parts of 2,
10, 11 and 12: the takeover's decision entry and event, the scorer and fetch clean-up, the
console and control socket, the owner's ping for an agent not resumed), and its S16 test kills `serve` after each step 1 to 13 and checks that the next
`start` leaves the lab whole (`docs/design/sessions.qmd` Section 5; D-029).

## 10. Known open details (Plan L1361) [WP2b]

| # | Detail | Proposed rule |
| --- | --- | --- |
| 1 | What "redefines" an idea | Any edit to the `claim`, `success_test`, `kill_criterion` or `expected_effect` field of a card or problem, or to the `goal` of a direction, whose originator counts as the professor's (C-15; review W23). The lab tool does not apply it and files a `direction_change` approval request instead (one rule, Section 3.2) |
| 2 | Which approaches a direction change "touches" | Descendants of the item in the_lab.api's idea graph, plus every approach whose `builds_on` names the item or one of those descendants, transitively (C-15). Only these wait (Plan L293) |
| 3 | Meeting invitations and count | The postdoc may invite anyone; a student may invite the students on its problem and the authors of findings or reports its evidence cites, whatever their problem (R5-23), the postdoc is always invited, and the skeptic joins for the critique. A student may call `meetings_per_student` = 2 per problem (C-63) |
| 4 | Away mode numbers (Phase 3) | `away.max_students` 1, students paused newest first (C-64; the unseen-work share was removed by R5-34). Problem-finishing reports and live-meeting results wait, with their students paused (Plan L1101). **As built (D-235):** `autoresearch away on|off` (control socket, or the Agents page for the professor and the stand-in) writes `state/away.json` (`since`, `until`); an unreadable file counts as away. On `on`, students beyond `away.max_students` are paused with reason `away`, highest slot first, and so is every student that waits for the professor: a `close` report whose latest mark is `accepted_by_postdoc`, or an open meeting with the professor. One check, `Control.away_blocks`, guards every start path (`drain`, `replace`, `retire`), so neither a lab-wide resume nor a usage resume starts a held student; the owner's `resume <student>` while away is refused with the reason. On `off`, the held students resume oldest first with `usage.resume_stagger_minutes`; a failed start is reported once and held until the owner resumes it. The postdoc, checkers and the stand-in never pause. Urgent pings route as configured. Events `away.on`, `away.off` (journal only). The professor's Digest page lists the period's digests. `away.*` is read at start, not on `reload`. **One summary of the period (D-269):** at `off` the lab writes one summary of the time away with the digest's own code over the period from the start to the return (`digest.write_digest(..., since)`; no second gatherer). It is a Digest record with the id `D-<UTC date of the start>-away-<HHMMSS of the start>`, so a repeated `off` rewrites the same record, a day's digest never takes it for its predecessor, and the postdoc's `latest_digest` skips it. It is written before `state/away.json` is cleared, so a crash leaves the lab away and the repeated `off` finishes; a failure to write it is logged and does not keep the owner away. `away.off` carries the id in `data.summary`, the command's answer names it, and the Digest page lists the summaries first and marks them (Plan L1101) |
| 5 | Limit on full evaluations per problem | `budget.problem.full_evals` = 10. Reason (my reasoning): at alpha = 0.05 the tenth candidate is tested at level 3.0 × 10⁻⁴ (C-14), so later candidates have little power. Selection cases are replaced after `evaluation.selection_max_uses` = 20 uses; every score records its case-set version and ranks compare within one version (C-9). The stand-in sets the test lab's values from the measured noise |
| 6 | Which tool runs the citation check | One lab-side function in the library tool, calling the arXiv API and the Crossref REST API, caching results in the library repository; it runs at `submit_report` and at each commit fetch (C-65, Plan L550) |
| 7 | How lab files are flushed | Section 9 |
| 8 | Folder and file naming for meeting requests | `notebook/meetings/<YYYY-MM-DD>_M-<n>_<slug>.md`, where the slug is the first 6 words of the question, lower case, hyphenated. C-66 proposed a separate `requests/` folder; one folder is used here because the request file is the meeting's record (Plan L529) and `professor: requested` in its frontmatter marks it. The ping gives the path |
| 9 | Where meeting decisions and action items live (review W15) | On the meeting thread's board in the_lab.api, which holds decisions and items with owner and status (`GET`/`PATCH /api/v1/threads/{id}/state`, `routes/messages.py:1125`, `:1135`; Plan L492), written by `serve` from `write_synthesis` and the console, as `lab_manager` (admin login with its `X-Agent-Id`; without it the server records the write as the human UI user). The route edits one entry per call with `expected_version`, so `serve` writes one entry per decision or item, splits text longer than the 1000-character entry limit (`schemas.py:356-366`) into numbered parts, and on a 409 rereads the board and retries (review R3-25). Agents read the board through `THREADS`; the proxy refuses their writes because the thread is lab-managed. The meeting record keeps type, attendees, packet, `outcome` and `thread_id`, and copies the board into `board` once when the meeting closes, so the notebook stays a complete record |
| 10 | Figures in professor meeting requests (review W19) | Made lab-side by one fixed plotting function from visible run records and `train_log.jsonl` (read under R-READ), never from agent files and never from hidden runs. The request names them as `figures: [{trials, measure}]`; `serve` writes `meetings/figures/<M-id>_<n>.svg` and puts the path in the request. The console shows the path as text (no images, R-SHOW); the professor opens it in VS Code. Phase 3, with professor meetings. **As built (D-269):** at most 3 figures in a request, each of 1 to 5 trials and one `measure`, the name of a column of the trials' `train_log.jsonl`. `Meetings.draw_figures` reads the logs through the R-READ `series` mode (`Submission.read_files`), so a figure shows what the postdoc could read itself; a trial that is no visible run is refused with the sentence of an unknown id. Each figure is one standalone SVG drawn by the console's `chart_svg`, written between the thread and the record; the record's Figures section lists the paths. SVG and not PNG because the lab's environment has no plotting library (lead's decision) |
| 11 | Turn order in a meeting (Plan L484-492; D-226) | A round has four steps, in this order. (1) **Positions.** At `call_meeting`, or when the postdoc's `write_synthesis` opens a next round, `serve` writes `state/sealed/<M-id>.json` with `expected` = every invitee (the postdoc included) and `deadline` = now plus `communication.position_deadline_hours`, and the meeting's `status` is `positions`. Each invitee calls `submit_position` once per round. The lab wakes an idle invitee with the news; a busy one gets it through its `PostToolUse` hook; the Stop gate refuses the stop of an invitee that owes a position. (2) **Unsealing.** `sealed.unseal` runs at each step of `serve` and opens the positions when every expected entry is in or the deadline passes, whichever is first; a replaced invitee, who will never answer, is not waited for (D-263). The deadline is never extended: an invitee whose trial is still running is not waited for, and a missing position is recorded as "no position". Until then no tool, hook, page or thread shows a position's text; the convener and the postdoc see only who has submitted, and any other invitee only its own status. The expected positions are the invitees', the convener's and the postdoc's (D-234). (3) **Critique.** At unsealing the lab starts one skeptic assignment, `skeptic-<M-id>-r<round>`, through the session machinery of Section 5.5.1, given the packet and the unsealed positions; it calls `submit_critique` once. At its limits the lab writes the critique as "not finished" and goes on. (4) **Synthesis.** The postdoc's `write_synthesis`; the Stop rule holds the postdoc until it is written (D-261). With `close: false` and a round below `rounds.meeting_max`, the next round starts at step 1; otherwise the meeting closes, the board is copied (item 9) and the journal gets `meeting.closed` (D-262). Professor meetings (`request_professor_meeting`) are live and do not follow these steps |
| 12 | How a meeting thread is marked in the_lab.api (D-227) | The_lab.api's thread `kind` has only `discussion` and `suggestion` (`routes/messages.py:1082`), so a meeting is not marked by kind. `call_meeting` opens a private `discussion` thread as `lab_manager`, titled `meeting <M-id>`, whose members are the invitees and the postdoc; the thread's id is stored once, in the meeting record's `thread_id`, and that field alone links the two. No code reads the title. The thread is lab-managed: `FlowTools.lab_threads` gains the `thread_id` of every `Meeting` record, so the proxy refuses agents' writes to it, as for request, question and key-finding threads. The lab posts the packet, the positions at unsealing, the critique and the synthesis into it as `lab_manager`; the board holds the decisions and action items (item 9). This is the pattern of key-finding threads (`FlowTools.open_thread`) |

## 11. Consistency-pass items this specification touches [WP2a]

Adopted as recommended: C-01 (with D-013's location), C-06, C-07, C-09, C-10, C-11,
C-13, C-15, C-16, C-17, C-19, C-20, C-21, C-22 (now D-021: callbacks removed, state from
the aggregate query and the trial folders, Section 4.2), C-23, C-24 (in substance: the limit is enforced by the servers' rate limiter, and charges come from the_lab.api's shared `sacct` instead of a separate hourly one, Sections 2.5 and 4.2), C-25, C-26 (the investigator reads no hidden code),
C-27, C-29, C-31, C-35, C-37, C-41, C-43, C-45, C-47 (the noise tool stores the per-seed
standard deviation of the log score per case and overall), C-48, C-51 (with one student a
fresh agent runs the ablations), C-52 (sent back → the same student resumes), C-53, C-54,
C-56, C-59, C-63, C-64, C-65, C-67, C-70, C-71, C-72.

Not adopted, or changed:

| Item | Decision and reason |
| --- | --- |
| C-02 | Account, constraint and QOS are in the site file. `lab_job_share` is not used: the owner set 2 jobs per student (D-011, D-014), and `jobs.total_max` caps the instance at 4 during the build (D-020) |
| C-03, C-04 | Provisional answers of Q-PLAN-2 and Q-PLAN-3 (gate 8; Section 7) |
| C-33 | Adopted for review and skeptic, as an automatic placeholder pass that still allows nomination. For acceptance, Phase 1 uses the built rule rather than a fixed comparison (Section 4.3) |
| C-08 | Adopted in substance: the initial current best is the tuned baseline. Changed by R5-32: the baseline is refined at the start under gate 8a and is not re-tuned as a candidate when first beaten |
| C-28 | Decided by D-008 (patch a pinned copy); not reopened |
| C-58 | The challenger and the current best run as two experiments submitted together; one lab-written two-commit job is left for Phase 2 |
| C-66 | Naming adopted, one folder (Section 10, item 8) |
| C-12 | Replaced by the owner's answer, 14 Dec (option (d), R5-35): an item the postdoc makes counts as the professor's only if it quotes words he typed, checked against his recent keyboard input and the transcript; "not mine" stays (Section 3.2) |
| C-14 | The owner's answer, 14 Dec: (a), the levels `alpha * 6 / (pi^2 i^2)`; seeds per arm (`acceptance.seeds`) and the candidate cap (`budget.problem.full_evals`) are per-lab settings. Further choices: Q-STAT-2 |
| C-34 | The owner's answer, 14 Dec: (a), the graduation boundary test draws comparisons from one pool of about 200 baseline seeds (1.9 node-hours on the test problem), one-sided, reporting the pool-to-pool spread, with the challenger built from independent re-runs scaled by e^(-delta) (explainer, Sections 4.6 and D6) |
| C-44 | Adopted, with the Phase 1 pages specified (Section 7) |

## 12. Open points [WP2b, and Phase 2 points raised by WP2a]

These points stay open until the phase or package named.

| Section | Open point |
| --- | --- |
| 3.3 Notebook records | Fixed body headings for each record kind (the role pack's templates, Plan L689). Closed by revision 6: intents are one file each and idea-note comments live in the note (Section 5.5.8) |
| Digest | Its layout (package 10, part 2); whether the_lab.api's `GET /orient` (`routes/overview.py:1146`) adds anything the lab records do not have |
| Meetings (closed, revision 7) | Turn order (Section 10, item 11; D-226) and the meeting thread (Section 10, item 12; D-227) |
| Stand-in | Removing its console, relay and inbox at graduation; the 30-minute presence window after a relay message (Section 3.2) is a guess |
| Console | Whether SSH forwarding of a Unix socket works from the laptop through a jump host (C-55); whether the pinned the_lab.api dashboard builds (WP10, review W33) |
| Events and pings | Whether `sendmail` works from a login node (unknown); Slack message layout |
| Hooks | The `additionalContext` size the agents handle well: 8 KiB is a placeholder under Claude Code's documented 10,000-character cap (Plan L1381; review R3-26) |
| Relay | Whether refusing a leading `!` or `/` is enough to keep the stand-in's text from acting as a Claude Code command (conjecture, Section 7) |
| Slack | Checked on 24 Dec 2026 with the real webhook: `parse: none` and the unfurl switches are honoured for a bare URL and `@here` (D-159). Not checked: `@channel` and named mentions |
| Ping thresholds | `pings.policy_refusals_per_hour` = 20 and `pings.attack_refusals_pause` = 5 are guesses, to be set from the test lab's counts |
| Ranking | Whether a later phase needs ranking code rather than the `ranking.keys` setting; if so it runs only in the scorer container (Section 2.3) |
| Known open details (Section 10) | The numbers, after the test problem's measurements (Plan L1364-1383) |
| `what_if` (closed, revision 6) | Decided by the owner (Q-TRUST-6 (c)): a patch runs on working-evaluation cases in the scorer's container, and on hidden cases only after the owner approves that patch, with results to the owner-only section alone (Section 5.5.7) |
| Heavy scoring | A scorer that needs a GPU, as a hidden-server kind with its own job (D-014 names heavy scoring). Deferred past Phase 2 to the first project that needs it; the test problem does not (phase2 Sec. 2.16) |
| Planted runs (closed, revision 6) | Merged agent code never changes them: planted runs keep each problem's `baseline_commit`, which never changes; the tuned and fixed versions are the problem's reference, derived from candidate records and `reference_change` decisions and kept on the lab branch `lab/reference/<P>` (phase2 Sec. 2.5, item 6; Section 5.5.4) |
| GitHub (Phase 2) | Whether C-32's fine-grained token is refused a merge into the protected `main` (spike SP-gh, once the owner saves the token). The lab uses GitHub's REST API with `httpx` and git over HTTPS, so no `gh` program is needed (Section 5.5.6). SP-gh also verifies what Section 5.5.6 writes from documentation: a push over HTTPS from a login node with the fine-grained token through the credential helper, the user name to give, and the four endpoints (create, update or close, list, merge) |
| Checker limits (Phase 2) | The values of `checkers.*` and one session per role are guesses, to be set from the Claude site tests (turns, minutes) and package Z's rehearsal (memory, one session per role; D-146) (Section 2.3; Section 5.5.1) |
| Hidden outputs for re-scoring (closed, revision 6 review) | Each `H-` run's declared output files are copied at scoring time to `state/outputs/<H-id>/` on home, capped per run by `outputs.max_bytes` and in total by `evaluation.keep_hidden_outputs_gib`; runs beyond the cap are listed as "not kept" (Section 5.5.7, item 7) |
| Slurm budget | Whether NERSC counts in-job `srun` step launches in the 2-per-minute guidance (Section 4.2); a split rule for two instances at one site (Section 2.2) |
| W&B upload (closed, D-072) | Decided by the owner (Q-UI-4, choice C): the lab uploads its own numbers from the login node with W&B's Python library, in a killable child that alone holds the key; no file a trial wrote is parsed, so `wandb sync`'s following of links (review M2) does not arise. W&B documents no key limited to one project, so the owner uses a team-scoped service account in a team that holds only the lab's project (Q-UI-17, decided; a setup step on `docs/user/setup.qmd`) |
| Fixed gate-3 paths | What to do for a project whose `main` needs `.gitattributes`, `.gitmodules`, `.lfsconfig` or `CLAUDE.md` (Section 5.3, gate 3.4) |
| Record ids | Allocating an id and writing its record under one lock (`issues/record_id_allocation_race.md`, package 10's wiring commit; Section 0) |
| Ping batch cap | The 50-event cap of Section 8 is not built yet (`issues/ping_batch_size_unbounded.md`) |
| Names and memory (package 9c) | Container and tmux names with `--` (`<lab>--<agent id>`, `--serve`, `--scorer-<id>`, `--fetch-<agent id>`) and the `--` check on lab names (Section 1.1); the cgroup walk from `/proc/self/cgroup` for free memory (Section 2.3). Packages 9a and 8 (the scorer's name in `scoring.py`) built a single `-`, and 9a a fixed cgroup folder |
| `replace` (Q-SESS-1) | Whether the postdoc or another fixed role can be replaced (Section 7) |
| Image references | Whether podman-hpc accepts a digest reference for a locally built image (Section 2.3, `templates.<t>.image`) |
| Scorer image | An image of the lab's own for the scorer, required before templates let agents choose images (Section 4.1) |
| `retry_of` (records) | `records.RunRecord` accepts only a `T-` id in `retry_of`; it must accept a run id of the retry's own letter, `[THL]-` (Section 4, rule 2; issue filed by the lead) |
| `+` overrides (WP5) | `trial.write_inputs` accepts `+key` for an agent trial whose name matches `overridable`, which gate 2 refuses; package 9b makes it refuse `+` when `overridable` is given (Section 5.3, gate 2) |
| Lab name in container names | Package 9a takes `<lab>` from the private folder's name (`<pa>/private/<lab>/`), and nothing checks that it equals `lab.instance`; package 9c checks it at cold start (Sections 1.1, 1.2) |
| Interim configuration model | Package 9a's `lab_manager.py` reads only its own keys with `extra="ignore"`, so unknown keys in `lab.yaml` and the site file are not refused until the full model replaces it (Section 2.1) |
| Refusal monitor not wired | `lab_manager.serve` builds the proxy without `on_refusal`, so until package 10's wiring commit passes `pings.RefusalMonitor` no refusal raises `security.refused` and no attack pauses an agent (Sections 5.2, 6; revision 5 review, R5-1) |
| Run records of hidden runs | `scoring.launch_hidden_run` writes `state/runs/<H- or L-id>/run.json` itself with eight fields (`trial`, `kind`, `commit`, `submitted_at`, `template`, `overrides`, `seed`, `steps`), which `records.RunRecord` would refuse; package 9b must write the full run record through `records` (Section 3.4; revision 5 review, R5-5) |

**Build-effort estimate: method** (Plan L1266; "Measure it yourself", Plan L1362; review
W34). Only the method is fixed here. The lead fills the numbers from the per-package agent
durations and token counts recorded for every package so far, and keeps recording them for
each new package.

| Column | Content |
| --- | --- |
| Package | Each build-order package and spike, then Phases 2 to 5 as packages |
| Agents | Each agent that worked on the package, as (role, model): builder, adversarial reviewer, fixer, and so on |
| Wall time | Sum of the agents' recorded durations, in hours. Calendar time and time spent waiting for the owner are reported in separate columns, because they do not scale with the code |
| Tokens | Sum of the agents' recorded token counts (input plus output) |
| Rework rounds | Number of review-and-fix rounds, with the number of adversarial findings fixed in each |
| Projection | For a package not yet built: low, middle and high values of wall time and tokens, each the measured value of the closest finished package times a stated size ratio (for example the number of tools or record kinds against that package's). The ratio and the package it was taken from are stated, and the projection is labelled a judgment, not a measurement |

## Decisions to review first

Items 1 to 14 are in WP2a sections, items 15 to 25 in WP2b sections, and item 26 spans both.
Items 27 to 34 are new in revision 5, items 35 to 40 in revision 6, and item 41 in its review response.

1. **R-READ** (Section 9). Every lab-side read of an agent- or trial-written file walks names
   without following links, accepts regular files only, checks size and listing limits
   first, and runs in a child process that `serve` kills after 30 s. Without this, S18 and
   S19 cannot pass.
2. **Commits arrive only as a bundle** (Section 5.3, gate 3). A throwaway container that
   mounts the agent clone read-only and an empty folder runs `git bundle create`; the host
   imports the bundle with WP4's hardened fetch, checks the whole tree, and pushes named refs
   only. The lab's clones are never mounted anywhere.
3. **Private material is copied per run, never mounted** (Section 1.3). This is a written
   amendment of D-013's wording "mounted into no container": no path of the private
   repository is mounted, and each run gets copies of the minimum it needs. Agent-commit runs
   get only hidden case inputs (full evaluation); only `planted` runs, at the baseline
   commit, get private methods.
4. **Managed settings** (Section 1.4): the whole `/etc/claude-code` folder mounted
   read-only, the Plan L602 keys, `--strict-mcp-config`, `--setting-sources` without
   `project`, and gate 3's refusal of `.the_lab`, `.claude`, `.mcp.json`, `CLAUDE.md`,
   `CLAUDE.local.md`, `.gitattributes`, `.lfsconfig` and `.gitmodules` anywhere in the tree.
5. **Running a peer's code is an accepted risk for Phase 1** (Section 1.4). Peer code run in
   an agent's container acts as that agent. Mitigations: the role prompt says to run peer
   code only as trials, and the proxy logs every request per agent.
6. **One trial state machine** (Section 4): no Slurm requeue, retries only as new trials,
   every hold is `pending`, Slurm limit refusals wait (D-014) while other submit failures
   fail (P3), WP4's P3 alone settles `submit_unknown`, batch attempts are numbered, and one
   trial of a packed batch can be cancelled without touching its siblings.
7. **Candidate reservation** (Section 4, rule 6): a nominated candidate's two job slots are
   reserved, so student jobs wait behind it, and held for the reserved walltime only when
   verdicts are released at fixed times. `jobs.total_max` covers every Slurm job of the lab
   (owner, 14 Dec). A student
   can therefore wait behind lab jobs under `jobs.total_max` = 4 (D-020).
8. **Failed seeds** (Section 4; owner, 14 Dec): a challenger seed that fails through its
   own code ends the test and leaves the candidate not judged; other failures are rerun once
   (owner's Q-SPEC-2). Phase 1 nominations pass the review check as a recorded
   placeholder.
9. **Hidden results are released at fixed times, without run ids** (Section 3.4), with the
   remaining leak estimated at about 8 bits per candidate beyond the rounded score
   (owner, 14 Dec: `evaluation.verdict_release_minutes`, default `null`, releases a verdict
   as soon as the evaluation is complete; a number sets fixed release times).
10. **Sockets folder and lock record** (Sections 1.2, 9): a random `/tmp/ar-<hex>` folder
    checked for owner and mode, mounted read-only into agents; a lock on home with takeover
    only by the owner.
11. **Scorer on the login node** (Section 4.1), one at a time, with a limit separate from
    the fetch container's.
12. **Usage pause is fail-safe** (Section 2.3): any agent reading can pause; only the lab's
    own reading or the owner unpauses.
13. **One lab process and two the_lab.api servers** (Section 1.1), with the second server's
    costs stated there; **one Slurm rate limiter** in the patched the_lab.api, 10 commands in
    any 300 s, and the lab runs no Slurm command of its own (Section 4.2).
14. **Phase 2 to 4 sections optional in Phase 1** (Section 2.1); evaluator patches out of
    `what_if`; the W&B upload is optional and off by default (D-072).
15. **R-SHOW** (Section 7): one rendering rule for all agent text a human sees: escaped,
    markdown without raw HTML, links as text, no remote images, a no-script CSP on every
    console page, agent sections quoted in notebook files, Slack escaping, a fixed email
    subject with recipients only from the site file, and control characters stripped in
    terminals. Without it, a student's request can approve itself in the console (review W1).
16. **Approvals bound to the action, marks bound to the record** (Sections 3.2, 3.4, 7):
    each request's subject is `{type, target, base, change}`, with `base` the target
    record's hash or the batch's stable inputs and never a running total; `serve` recomputes
    it before it acts and closes a changed request as `stale`; the console submits the hash
    it showed. Evaluation, criteria and ranking changes are carried out by the owner's
    commit, so they are only checked to be still open. Professor decisions on reports and
    findings are marks only, bound to the record's hash; requests are kept for actions the
    lab executes (`result_review` and `originator_confirmation` are gone; `problem_finished`, removed with
    them by review W8, is back since D-279: a closing report ends an approach and no longer the problem).
17. **Originator from the professor's own words** (owner's C-12 (d), R5-35; Section 3.2): an
    item the postdoc makes counts as his only if it quotes words he typed, checked against
    his keyboard input in the last 30 minutes and the transcript; "not mine" stays. Built (Section 3.2).
18. **The stand-in** (Section 7): its console is filtered by R-VIEW, it sees experiments
    through the lab's pages rather than the_lab.api's dashboard (a difference from the
    professor's experience), its relay sends printable text only, and hidden-material
    events go to the owner instead of to it (Section 8). **Accepted channel:** the stand-in
    sets the acceptance rule and the ranking, which agents may not see, and types into the
    postdoc, so prompt injection from student text could make it relay them; S18 checks
    that the ranking keys never appear in agents' messages (review R3-5).
19. **Ping limits** (Sections 2.3, 5.1, 6, 8): only refusals a confused agent cannot cause
    (`auth`, `framing`, and `fetch_attack`: a `.the_lab` entry or a refused bundle) ping at
    once; other refusals ping only past 20 per agent per hour; 5 attack refusals in an hour
    pause that agent; one grouping in `serve` for every owner event, keyed by event, agent,
    rule and audience (the proxy's own grouping is removed; item 31); at most one open request per requester, type and
    target, and `max_open_requests` = 3 per agent; at most one email and one Slack message
    per audience per 15 minutes; a disputed usage file pauses only its agent.
20. **The daily digest is Phase 1** (Section 8), minimal, as the plan lists it.
21. **Proof S3 is replaced by S10** (Section 5.4, C-07): the professor's own session gets no
    proxy route. This changes an acceptance proof.
22. **Alerts** (Section 3.2): raised only by the postdoc or the professor, scoped to files and
    data, held trials wait as `pending`, cleared by either; never raised from planted runs.
23. **The Phase 1 ranking is a `lab.yaml` setting** (`ranking.keys`, Section 2.3), computed by
    `serve`; no file of `acceptance/` is ever run lab-side (review R3-3).
24. **Two changes to the built proxy** (Sections 5.1, 6): it reports every refusal without
    grouping (built in package 10, D-030), and it lends its message-write counter to the lab
    tools (package 14).
25. **Questions to the professor are records** (`Q-` ids, Section 3.3), with follow-ups in
    the same thread outside the cap (review R3-2).
26. **Provisional choices from open questions:** the shared token path (Q-SEC-1) (the refinement and
    ablation rules are now the owner's answers: Q-PLAN-2, Q-PLAN-13, Q-PLAN-14; Welch's test, the stand-in's routes and the package name
    are now the owner's answers: Q-STAT-1, Q-PLAN-3, Q-NAME-1); and the numbers proposed
    here for the test lab (approval thresholds, pool defaults and ceilings, `full_evals` 10, `selection_max_uses` 20,
    `lab_checks` 2, `verdict_release_minutes` null, the communication limits), with two still
    missing (`budget.project.perlmutter`, C-40; `acceptance.delta`, measured).
27. **Container and tmux names `<lab>--<agent id>` (and `<lab>--serve`, `<lab>--scorer-<id>`,
    `<lab>--fetch-<agent id>`), and no `--` in lab names** (Sections 1.1, 2.3; the former issue `container_names_can_collide_between_labs`, since fixed (decision log); ruling of the lead agent,
    13 Dec 2026, built by package 9c). With a single `-`, two labs of one owner on one node
    could give one container name, and one lab's start would kill the other's agent. The
    issue asks the owner to decide, because it changes Section 1.1 and every tmux target.
28. **The scorer runs in the trial's own image** (Sections 1.3, 4.1; D-028). It loads that
    image's `site-packages`, which is safe only while trial images come from the lab's
    templates. A scorer image of the lab's own is required before templates let agents
    choose images. This is a security boundary the owner should know rests on the
    templates.
29. **R-VIEW covers every later view of a hidden run's logs and outputs** (Section 3.4;
    D-028), not only its scores, because a hidden run's `stdout.log`, `stderr.log`, `out/`
    and the scorer's output can hold hidden case data. This widens choice 6.
30. **Ping batches list at most 50 events** and end "and N more; see the console" (Section 8;
    `issues/ping_batch_size_unbounded.md`). This departs from revision 4's "one message listing
    each event" (Section 8, Limits 3): after a long outage an unbounded message could be refused for its size at
    every retry and block the channel for good.
31. **Refusal reporting as built** (Sections 5.1, 6; D-030): the proxy calls
    `on_refusal(agent, rule, detail)` once per refusal, with no `count`, and `serve` does
    the one grouping; a gate-3 attack refusal is reported as `fetch_attack`, while the agent
    still receives `fetch_refused`. The grouping key gains the audience, so a hidden and an
    agent-visible event of one name are never merged.
32. **Secret files** (Section 1.2; D-029): every secret file the lab reads must be a regular
    file of the owner with mode 600, not a link (`agent.check_private`), or `serve` refuses
    to start; the admin login is `<pa>/private/<lab>/secrets/thelab_admin`, one line
    `user:password`.
33. **`replace` is for students only, pending Q-SESS-1** (Section 7). A postdoc whose
    conversation has gone bad can be stopped and started again, which resumes the same
    conversation; a fresh postdoc is a manual step until the owner answers.
34. **Scoring rules that move cost to the student** (Sections 2.3, 4, 4.1; D-028): a scoring
    failure the trial can cause is `invalid` (charged to the student, not retried), never
    `scorer_error`, and this includes any `ValueError` the evaluator raises; and Phase 1
    scores `npy` outputs only, although Plan L620 also allows `safetensors` and HDF5. Both
    narrow what the plan allows (revision 5 review, R5-6).
35. **What blocks a report's acceptance** (Section 5.5.2; owner, Q-TRUST-1 (c) and Q-TRUST-7 (b);
    D-121, D-122). A failed config check, a missing audit and a review that has not passed block
    `record_verdict`'s acceptance; a failed audit does not, and the report then heads the
    professor's queue. The config check writes `checks: failed` rather than refusing, so the failure
    is on record; its "no effect" signal can only fire, never clear a claim (SP-det, 22 Dec 2026).
36. **Checker limits are tool calls and minutes, not tokens** (Section 5.5.1; D-119). At the limit
    the lab writes the record itself: an audit `concerns`, a review `fail`, an investigation
    `not_finished`. One session per role at a time.
37. **Review triggers refuse and start** (Section 5.5.3; D-122): a nomination or a pull request on
    unreviewed code is refused with `review_pending` while the lab starts the review, rather than held,
    so nothing is reserved while a review waits. A commit is covered only if a passed review's
    range holds it and no failed range does; a failed range is only what no earlier passed review
    of the approach covered, so a failed review never takes coverage away, and a fault found in
    earlier-passed code goes to the postdoc to judge (rulings of the lead agent on the review of
    revision 6).
38. **The baseline's refinement** (Section 5.5.4; D-124): the lab adds the reference arm of each
    comparison itself, and the hidden comparison of the final version decides whether it replaces
    the reference (Q-PLAN-2 Q4 and Q5 read together). The reference is derived from the current
    best and `reference_change` decisions and published as the lab branch `lab/reference/<P>`, so
    `baseline_commit`, and with it every noise and planted run, never changes.
39. **The merge-capable token of the test lab** (Section 5.5.6; owner, Q-TRUST-2 (a); D-125):
    `secrets/github_merge_token`, read only by `serve` for the stand-in's merge button, refused in a
    lab that is not a stand-in lab. A departure from Plan L964 in test labs only.
40. **What-if results never enter a trial's score records** (Section 5.5.7; D-126): `TrialTools.score`
    and `grid` take the newest record in `state/runs/<id>/scores/`, so a patched score written there
    would change verdicts. Patched hidden results go to the owner-only section alone, which is
    computed when the owner's page is rendered.
41. **A patched evaluator on hidden cases is a timing channel the agent controls** (Section 5.5.7,
    item 5; Section 5.5.9, item 8; D-126). It runs only when the scorer is otherwise idle, each
    scoring holds the scorer for exactly `scorer_timeout_minutes`, and the owner reads the patch
    for timing behaviour before approving. The cost is time: the test lab's hidden runs of ten
    candidates would hold the scorer for hours (ruling of the lead agent on the review of
    revision 6).

## Confidence

- **Sure:**
  - the the_lab.api facts cited by `file:line`, each read at `3641d23` here or in the audit.
    Re-read for revision 1: `#SBATCH --requeue` (`executors/slurm.py:646`), the trusted
    preamble (`executors/slurm.py:429-460`, `routes/experiments.py:192`), `instance.id`
    (`store.py:143-151`), registration fields and the cap (`routes/agents.py:82-150`),
    pruning skips a null pid (`agents.py:586-589`), the WebSocket's `agent_id` fallback
    (`private_app.py:1307-1308`), the message fields (`schemas.py:261-326`, `:394`),
    `SCRIPT_GUARD` (`deps.py:74-79`), and `acceptance_test`'s input checks
    (`autoresearch/acceptance.py:179-193`);
  - WP4's hardened `lab_git` settings and Patch 3 and 4 wording, read in the WP4 worktree on
    2026-12-13 (still changing);
  - the Claude Code flag and setting names, from SP-cli (version 2.1.336);
  - from the second review's measurements: no `openat2` in Python 3.12 or glibc 2.38,
    `dir_fd` ignored for absolute names, `O_PATH` available, git-lfs required by the login
    node's system git configuration; and, from the lead, `connect()` through a read-only
    mount on Perlmutter;
  - the mapping of every plan-named setting into the schema, checked against Plan L899-920
    and checklist B7.
- **Fairly sure, needs a proof:**
  - that uvicorn serves the_lab.api on a Unix socket (SP-uds, S11);
  - the behaviour of the managed keys, the read-only folder mount, `--setting-sources`,
    `--strict-mcp-config`, `--system-prompt-snapshot=off` and `--env-file` (SP-agent,
    Section 1.4);
  - that a bundle made in the fetch container carries no host data when the clone's `.git`
    is a link, a `gitdir:` file or has `alternates` (SP-gitfetch, extended; S19);
  - that a child process stuck in an uninterruptible read does not hold `serve` or its exit
    when `serve` stops waiting for it (general Linux behaviour; not tested here);
  - that a forwarder in one container is unreachable from another (SP-fwd);
  - `fsync` behaviour and `O_EXCL` creation on NERSC home (S16);
  - that each patched server queries Slurm only while it monitors an experiment (my reading
    of WP4 Patch 3), which the arithmetic of Section 4.2 assumes; the limiter holds either way.
- **WP2b sections, revision 3:**
  - *sure:* the the_lab.api thread board route (`GET`/`PATCH /api/v1/threads/{id}/state`,
    `routes/messages.py:1125`, `:1135`), read for this revision; that `hashlib.scrypt` with
    n = 2^15, r = 8, p = 1 succeeds with `maxmem` = 64 MiB on the login node (measured
    2026-12-13; the failure without it is the review's measurement); that the proxy of
    revision 3's time grouped all of an agent's refusals and reported only the last rule
    (read in `autoresearch/proxy.py` then; changed since, see revision 5);
  - *fairly sure, not tested here:* that `tmux list-clients -t <session>` lists exactly the
    attached clients, so presence is read correctly after a dropped SSH session; Slack's
    escaping rule for `&`, `<`, `>` (taken from the review, not re-read); that `sendmail -i
    -- <address>` without `-t` ignores recipient headers in the message;
  - *revision 4:* sure of the built proxy's `_WRITE_QUERY` table, its strict `announce`
    check and its per-agent grouping (read in `autoresearch/proxy.py` of the proxy
    worktree); taken from the review and not re-read here: the Claude Code hook output
    shapes and 10,000-character cap, the `pane_dead` tmux format and `=` exact targets, the
    thread board's 1000-character entries and `expected_version`, and Slack's `parse`
    behaviour, which still needs a test with the real webhook;
  - *unsure:* whether a leading `!` or `/` is the whole set of Claude Code input that acts as
    a command (conjecture, Section 7); the dashboard's script execution (the review's
    reading, not re-read); the 8 KiB hook cap and the 30-minute stand-in presence window,
    which are guesses; Section 12 lists what else is open.
- **Revision 5:**
  - *sure, read in the worktree of `build/10-records` on 13 Dec 2026:* the decision log
    entries D-026 to D-030; the "departures" sections of the five design pages; the record
    field names in `autoresearch/records.py`, the event table and grouping in
    `autoresearch/pings.py`, `on_refusal(agent, rule, detail)` in `autoresearch/proxy.py`,
    the admin-login path and the three `paths.*` keys in `autoresearch/lab_manager.py`, and
    `agent.check_private`;
  - *measured by the packages, not re-measured here:* the podman-hpc GPU flag and the walls
    of a trial container (S14, WP5); that `SIGTERM` to a step's `srun` leaves the container
    running (WP5); the cgroup memory limit of the login node and tmux's prefix matching
    (WP9a); the scorer's walls and S15's score (WP8);
  - *not yet built, so stated as decided rather than as built:* `<lab>--<agent id>` names,
    the cgroup walk from `/proc/self/cgroup`, the 50-event batch cap, any producer of
    `fetch_attack`, and an image of the scorer's own;
  - *my proposal, not from a source:* the key `templates.<t>.workdir` as the home of
    `inputs.json`'s `workdir`, and that the agent still receives `fetch_refused` when the
    monitor is told `fetch_attack` (my reading of the ruling's "reported under its own
    rule name").
- **Unsure:**
  - whether two the_lab.api servers fit the login node's memory with every agent running
    (S5);
  - whether `podman pause` works rootless on a login node, which decides whether `pause`
    freezes or stops agents (S8);
  - whether in-job `srun` counts against NERSC's query guidance (Section 4.2);
  - whether a lab-side usage reading (`sdk_usage`, C-23) exists in a usable form; without it
    only the owner unpauses;
  - the leak sizes of Section 3.4, which are my estimates;
  - the right numbers in Section 10, which are judgments to be revised after the test
    problem's measurements.
- **Mine, not from sources:** every **Proposed** rule, in particular the eight choices of the
  summary, R-READ and R-VIEW as single rules, the `H-` and `L-` id sequences, the release
  times, the candidate reservation, the failed-seed rule's alpha accounting, per-agent
  sockets, the event journal as the trial-state store, and the full-evaluation limit of 10.
- **Revision 6.** Sure, from reading the code at the branch's base: `SETTLED` holds `counted` and
  not `scored` or `reviewed` (`submission.py:480`), `record_state` settles again on every move into
  a different settled state (`:805-835`), the placeholder pass runs only at phase 1
  (`:2503-2510`), and `TrialTools.score` and `grid` read the newest record of `scores/`
  (`trial_tools.py:133`, `:652`), which is why what-if records live elsewhere. Sure, from the owner's
  answers: Q-TRUST-1 to Q-TRUST-7 as recorded in `answered.md`. Not verified: whether Claude Code
  offers a per-session token cap (assumed not); whether C-32's token can merge (SP-gh); whether
  the checkers' limits, the reviewer's diff scaling and the size of `budget.review` are right
  (guesses); whether real checkers catch the planted faults; the GitHub REST endpoints and the
  credential-helper form are written from GitHub's and git's documentation as I recall them, not
  tried here; SP-gh verifies them. The review response's code facts (the candidate number from the count of existing
  candidates, `working_mean` a raw mean, `protocol.allow=never` in `HARDENED_CONFIG`, the number
  check refusing every `isnumeric` character) were checked by the lead and re-read here. Mine: the
  rulings D-119 to D-127, in particular the lab-added reference arm, the refuse-and-start pattern
  of the review triggers, `evaluation.noise_run`, `project.test_paths`, and reading evaluator file
  names as not hidden.

## Connections

- Binding an approval to the request's hash is the same idea as approving a transaction
  digest rather than a description of it; without a second writer to the log, the hash is
  what matters.
- The event journal with derived state is event sourcing; it is what lets cold start
  recompute budgets instead of trusting a counter.
- R-READ answers the confused-deputy problem: a privileged reader acting on paths chosen by
  an unprivileged writer (Hardy, 1988, *ACM SIGOPS Operating Systems Review* 22(4), 36-38).
  `openat2` with `RESOLVE_BENEATH` (Linux 5.6) was made for this case; the per-component
  walk does the same without it.
- The bundle fetch follows the usual rule for sandboxes that hand results back: the sandbox
  returns inert data to a trusted importer and never writes into trusted state.
- R-VIEW is a defence against adaptive overfitting of a holdout: every extra bit returned
  from it reduces its validity (Dwork et al., 2015, *Science* 349, 636-638, "The reusable
  holdout"). Rounding to `delta`, fixed release times and reserved-size charges quantize
  what leaves; the leak that remains is the covert-channel problem of multilevel security.
- A sliding-window log enforces "at most N in any window" exactly; a token bucket enforces a
  long-run rate plus a burst.
- Sealed positions are the agent version of a sealed-bid or blinded review step, which the
  plan adds to the Virtual Lab's meeting format (Plan L99).
- R-SHOW is output encoding at every sink, the standard defence against cross-site
  scripting, with a no-script Content-Security-Policy as the second layer; the `Host` check
  is the usual defence against DNS rebinding of a local web service. Escaping Slack's
  control syntax and refusing `sendmail -t` are the same idea for other sinks (header
  injection).
- Binding a mark to the hash of the record version is content addressing, the same idea as
  binding an approval to the action's hash.
- Joining the lab name and the agent id with `--`, which neither may contain, makes the
  joined name decodable in one way only; it is the same reason a separator must not occur
  inside the fields it separates in any delimited format (revision 5).
- An unbounded ping batch that fails the same way at every retry is what message queues
  call a poison message: it blocks everything behind it. Capping the batch and pointing to
  the console bounds every message the channel must accept (revision 5).
- Running the scorer in the trial's image means the scorer trusts whatever the image's
  maintainer trusts; today that is the lab itself, which is why the ruling ties the choice
  to the templates (revision 5).

## Changelog: revision 1 (after the adversarial review)

| Finding | Change | Sections |
| --- | --- | --- |
| F1 (critical) | R-READ defined once and used for every lab-side read of agent- or trial-written paths, including the scorer's `/in`; gate 3 checks the clone's shape and fetches in a throwaway container; attack tests listed | 9, 5.3, 1.3, 3.4, 4.1, 4.2 |
| F2 | Whole `/etc/claude-code` mounted read-only with an empty `managed-settings.d/`; managed keys listed; `--strict-mcp-config`; `--setting-sources` without `project`; gate 3 refuses `.claude/`, `.mcp.json`, `CLAUDE.md`, `CLAUDE.local.md`, `.the_lab/`; SP-agent list | 1.3, 1.4, 5.3 |
| F3 | Sockets folder `/tmp/ar-<16 hex>` made with `mkdir` mode `0700`, checked on reuse, path in the lock record, length checked; `paths.sockets` removed | 1.2, 2.3, 9 |
| F4 | Lock record `state/serve.lock` on home with host, pid and process start; takeover only with `--force-takeover`; `serve.pid` removed | 9, 7, 3.4 |
| F5 | Overrides go to `trials/<id>/inputs.json`; a lab launcher runs them as an argument list; gate 2 parses with Hydra's parser and restricts values | 4.1, 5.3, 1.3 |
| F6 | No private path mounted; per-run copies; `/private` only for `planted` at the baseline commit; `H-` ids; `get_trial` returns `not_found` for hidden runs the caller did not nominate; `budget.lab_checks`; D-013 amendment stated for the owner | 1.2, 1.3, 2.3, 2.5, 3.4, 5.2 |
| F7 | One table: no requeue, `retry_of` only, `submit_unknown`, Slurm limit refusals `pending`, other submit failures `failed`, scorer failure exit, gate 1 names every role, cold start starts created-but-unstarted experiments, transition-list test | 4, 5.3, 9 |
| F8 | Phase 1 review is an automatic placeholder pass that allows nomination; failed-seed rerun rule; `acceptance_test` unchanged | 4, 4.3, 3.4, 5.2 |
| F9 | Evaluator patches removed from `what_if`; Phase 2 open point | 5.2, 12 |
| F10 | One token bucket for both servers and the lab; per-5-minute arithmetic; `poll_seconds` 180; batched `sacct`; hidden server polls only when busy | 4.2, 2.2 |
| F11 | R-VIEW: only verdict and rounded overall score of hidden runs reach anything agents read; `acceptance` log entries restricted; placeholder rule; test | 3.4, 3.3, 5.1 |
| F12 | Scorer runs on the login node in its own container; reason stated once; process table fixed | 1.1, 4.1 |
| F13 | Fail-safe usage rule; only `serve`'s own reading or the owner unpauses; `usage.fallback` renamed `usage.lab_reading` | 2.3, 3.4, 8 |
| F14 | Registration: role mapping, null pid and host, re-register with `resume_agent_id`, deregister replaced agents, unused worktree | 6, 9 |
| F15 | `get_trial` returns the tail of `stderr.log` under R-READ; podman and `srun` output kept out of `script.log` | 4.1, 4.2, 5.2 |
| F16 | Message rules cover every addressing field; WebSocket header set and `agent_id` query removed; thread lookup per write with the race stated; refusal status and body | 6 |
| F17 | Facts from SP-cli: managed path and drop-in folder, `--append-system-prompt-file`, `CLAUDE_CODE_OAUTH_TOKEN`; resumed sessions use `--system-prompt-snapshot=off`; confidence section updated | 1.3, 1.4, 9, Confidence |
| F18 | (1) absolute paths only, example fixed; (2) `start` launches tmux and `serve`, other commands are console-socket clients, `restore` needs a stopped lab; (3) notebook commit departure marked; (4) token at `private/secrets/claude_token` per Q-SEC-1; (5) `/opt/lab/mcp.json` mounted; (6) run-record departure marked, reported config kept; (7) token rotation needs a container restart | 0, 2.3, 2.4, 7, 9, 1.2, 1.3, 3.4 |
| F19 | Trial state only in events (`failure` moved into the event); Phase 2 to 4 sections optional; approval HMAC and `approval_key` dropped (`console_key` signs cookies only); two servers kept with costs stated; `state/budget.json` removed | 4, 2.1, 2.3, 2.4, 3.4, 7, 1.1, 2.5 |
| the_lab.api gaps | `.the_lab/preamble.sh` supplied and overwritten by the lab; `.the_lab/instance.id` written before first start; `SCRIPT_GUARD` noted for WP4 | 1.5, 4.1, 9 |

**Not adopted, with reasons:**

- *F1, staging bare repository:* the review fetched into a separate staging repository and
  pushed from it. The lead's ruling mounts the lab's own clone instead, which needs no extra
  repository; the content checks run on the host before anything reaches the mirror.
- *F2, `--read-only` root filesystem:* not required now; it is the fallback if SP-agent finds
  another writable path read with managed precedence.
- *F13, clamping `resets_at`:* not needed, because agent readings no longer unpause or
  schedule anything.
- *F16, a separate list of lab-managed thread ids in `state/`:* not kept. The ids already
  live in the notebook records' `thread_id` fields, and a second list would break the
  one-source rule.
- *F7, "requeue with the highest attempt counting":* the ruling chose no requeue; per-attempt
  folders are removed.
- *F18 (6), resolved configuration in the run record:* not possible without running project
  code lab-side; the departure is marked and the trial's reported configuration is kept.

## Changelog: revision 2 (after the second adversarial review)

| Finding | Change | Sections |
| --- | --- | --- |
| H1 | The fetch container mounts the agent clone read-only and an empty `fetch/<agent id>/` read-write and runs only `git bundle create`; the host copies the bundle under R-READ and fetches it with WP4's `lab_git` into `+…:refs/lab/incoming/<agent id>`; gate 3.4 checks the whole tree before any push; the lab's clones are never mounted. The revision-1 clone-shape checks and the `/dst` mount are removed (one design) | 5.3, 1.2, 1.3, 9 |
| H2 | One file-based sliding-window limiter in the patched the_lab.api, `THE_LAB_SLURM_RATE` = `10/300`, shared by both servers, waiting before any command timeout; the lab runs no Slurm command; charges come from the_lab.api's shared `sacct`; site keys `slurm_rate` and `query_interval` replace `max_queries_per_minute`, `poll_seconds` and `sacct_minutes`; arithmetic corrected | 4.2, 2.2, 2.4, 2.5, 1.1, 1.5, 11 |
| H3 | WP4's P3 is the only settler of `submit_unknown`; `serve` only observes experiment status and meta | 4, 9 |
| H4 | Batch attempts in experiment meta; cold start reconciles on the highest attempt, treats `failed` as none (classified), maps unconfirmed experiments to `submit_unknown`; per-trial cancel in a packed batch (`cancel` file, step skipped or its `srun` signalled); cancel from `submit_unknown` applied after settlement; candidate slot reservation held for the reserved walltime, with the partial-acceptance rule; cold start removes leftover scorer and fetch containers and hidden copies and re-queues scoring; all cases added to the transition-list test | 4, 4.1, 5.2, 9 |
| M1 | R-READ rewritten: names checked, `O_PATH \| O_NOFOLLOW` walk, `fstat`, reopen through `/proc/self/fd`, size and listing caps (10 000 entries, depth 8); reads run in a killed-on-timeout child process; `openat2` dropped; timeout gives `failed: lab_io`, not charged | 9, 4, 8 |
| M2 | R-READ coverage table; reads that are not R-READ listed with reasons; the_lab.api servers run without system or global git configuration; `.gitattributes`, `.lfsconfig`, `.gitmodules` added to gate 3.4; W&B upload moved to Phase 2; `session_id` generated by `serve` and validated as a UUID | 9, 1.5, 5.3, 2.3, 3.4, 12 |
| M3 | Hidden-run ids never shown; planted runs use a separate `L-` sequence; nominator sees only `under_evaluation` or the verdict; verdicts released at fixed times (`evaluation.verdict_release_hours`); agent-visible charges at reserved size; `not_judged` without a reason; reservations held to the reserved walltime; residual leak stated with an estimate | 0, 3.2, 3.4, 2.3, 2.5, 5.2 |
| M4 | Job script `cd`s to the lab-owned `trials/` folder; host Python always `-I`; override values must be scalars; the launcher's second check removed | 4.1, 2.2, 5.3 |
| M5 | Running a peer's code documented as an accepted Phase 1 risk; role prompt rule and a per-agent request log for every proxy request (`state/proxy/requests.jsonl`, replacing `refused.jsonl`); added to "Decisions to review first" | 1.4, 5.4, 6, Decisions |
| M6 | `+` fetch refspec; push names only `+refs/lab/incoming/<agent id>:refs/heads/<approach branch>` (and the same ref to `project-hidden/`) after gate 3.4; `pending` is the Phase 2 capability branch (Plan L68) | 5.3, 1.2, 5.4 |
| M7 | Sockets folder mounted read-only into agents (measured: `connect()` works, writes fail with `EROFS`) | 1.3 |
| L1 | `resume.json` keeps only what cannot be derived; `branch` dropped from `submit_trial`; scorer and fetch containers get separate limits; duplicated designs removed (H1, H3, M1, M4) | 3.4, 5.2, 1.1, 4.1 |
| L2 | Separate scorer and fetch limits | 1.1, 4.1 |
| L3 | Gate 3.4 refuses any entry named `.the_lab` (file, link or folder) | 5.3 |

**Not adopted, or adopted in a different form, with reasons:**

- *H1, a throwaway bare repository as the fetch target:* not needed. The ruling's bundle file
  needs no repository in the container.
- *H4, allowing `cancel_trial` only before submission and cancelling whole batches otherwise:*
  the ruling defines a per-trial cancel inside a packed batch, which this revision follows.
- *M1, a small dedicated thread pool with "stalled" marking:* the ruling's child process is
  used instead, because a blocked thread cannot be stopped and would hold `serve` at exit.
  The "stalled" marking is kept.
- *M3, releasing a verdict no earlier than the reserved walltime after nomination, and random
  planted ids:* replaced by the ruling's fixed release times and a separate `L-` sequence.
- *M4, refusing only dictionaries and lists that contain `_target_`:* all dictionaries and
  lists are refused, per the ruling, which is simpler to check.
- *M6, WP4's ref name `refs/agents/<agent>/<name>`:* the ruling fixes `refs/lab/incoming/<agent
  id>`. WP4's `autoresearch/git_fetch.py` in its worktree still uses `refs/agents/…` and still
  fetches directly from the clone, so it must change to match (fetch from the bundle).
- *M7, mounting the socket file instead of its folder:* not needed, because the read-only
  folder mount works.

Lead's change after revision 2: `evaluation.verdict_release_hours` set to 1 (was 24) and
the leak table's release-time row recomputed, because 24 hours would allow each student
about one verdict a day on a problem whose trials take minutes.

## Changelog: revision 3 (WP2b review)

| Finding | Change | Sections |
| --- | --- | --- |
| W1 (critical) | New rule R-SHOW for all agent text a human sees: escaping, markdown without raw HTML, links as text, no remote images, CSP `default-src 'none'; style-src 'self'` plus `form-action 'self'; frame-ancestors 'none'`, no scripts; S6 attack case added; summary choice 8 | 7, 0 (summary), Decisions |
| W2 | `serve` rebuilds the action's subject and compares hashes before acting; a changed action closes the request as `stale` and files a new one; the console submits the hash it showed; `subject` is the action only, the agent's reason is a separate `note` | 7, 3.4 |
| W3 | Only attack-type refusals ping (`auth`, `route`, `bad_path`, `framing`, `bad_json`, `body_too_large`, tool `role`, gate-3 fixed-path and bundle refusals); policy refusals are counted for the digest and agents page; `duplicate_open` attached; `max_open_requests` = 3; email batched to one per 15 minutes per audience; the proxy's grouping key must become (agent, rule) | 5.1, 6, 8, 2.3, 12 |
| W4 | Slack escaping, fixed email subject, `sendmail -i -- <addr>` never `-t`, recipient only from the site file's `mail.owner`; `pings.email` removed from `lab.yaml` | 7 (R-SHOW), 2.2, 2.3, 2.4, 8 |
| W5 | Every field labelled A, P, L or H; one input model per tool with `extra="forbid"`; tools never accept L or H fields; test that a student cannot set `status` | 3.3, 5.2 |
| W6 | Presence read from `tmux list-clients` at creation; flag file removed; agents run in their own tmux sessions; the plan's default (counts as the professor's unless he disowns it) followed, marked as a departure from C-12; `originator_confirmation` removed, `originator_disowned` added | 3.2, 1.1, 1.2, 3.4, 11, Decisions |
| W7 | "From" column on both WP2b tool tables; Phase 1 minimum named, including `agree_approach`, `ask_professor`, `raise_alert`, `clear_alert`, `lab_state`, `leaderboard`; pointer to build-order package 14 (Phase 1 lab tools); later-phase tools not offered | 5.2 |
| W8 | Professor decisions on reports and findings are `mark` entries only; requests kept for executed actions; `result_review`, `problem_finished`, `originator_confirmation` removed from request types; the `verdict` decision kind folded into the `accepted_by_postdoc` mark | 3.2, 3.4, 7, 8 |
| W9 | Alert record `AL-n` with scope, raiser, status and clearer; `raise_alert` and `clear_alert` (postdoc) and console forms; students only through `request_postdoc`; held trials `pending` with `waiting_for: alert`; `alert_cleared` decision; Phase 1 | 3.2, 3.3, 5.2, 5.3, 7, 8, 4.3 |
| W10 | Daily digest restored to Phase 1 with a minimal fact list; `digest.*` no longer "from phase 4"; release times always from `digest.time` | 8, 2.3, 2.4, 4.3 |
| W11 | Audiences with normal and urgent channels; in a stand-in lab the professor audience is the inbox only, the owner gets usage, allocation, security and hidden-material events only, operations events go to the stand-in | 2.3, 2.4, 8 |
| W12 | scrypt with `maxmem` = 64 MiB (measured to work); `autoresearch console-password`; test | 7 |
| W13 | Stand-in console filtered by R-VIEW; relay limited to printable text, 2000 characters, no leading `!` or `/`, `send-keys -l`, captures stripped; the dashboard difference listed; test-settings form; separate lockout | 7, 3.4, 1.3 |
| W14 | Agent body sections in quoted blocks under lab headings; "Professor's decision" written only by the lab; frontmatter only by `yaml.safe_dump`; no state read from headings; forged-heading and newline tests | 3.3, 7 |
| W15 | Meeting decisions and action items on the the_lab.api thread board (`routes/messages.py:1135`), written by `serve`; the record keeps `outcome` and copies the board once at closing | 3.3, 5.2, 10 (item 9) |
| W16 | Removed: `updated_at`, `lab`, `problem.metric`, `problem.protected_files`, `problem.status: awaiting_professor`, `request.rounds_used`, `idea_note.taken_up_by` and status `taken_up`, the `finding_status` decision kind; checkpoint values labelled snapshots | 3.3, 3.4 |
| W17 | Planted failures go to the owner as `planted.failed`, never an alert; R-VIEW row says so | 3.2, 3.4, 8 |
| W18 | `ask_professor` tool; console answer and short message posted by the lab's `lab_manager` identity, prefixed `[professor]`; agent messages in lab-managed threads posted under the caller's id; nothing posted as a human | 5.2, 6, 7 |
| W19 | Lab-side figures from a fixed plotting function, named in the request, written to `meetings/figures/`, shown as a path in the console; Phase 3 | 10 (item 10), 3.2, 3.3, 5.2 |
| W20 | `pause`, `stop`, `replace <agent>` commands and console buttons | 7, 4.3 |
| W21 | `acceptance` entries appended and committed only at release time; test checks commit times | 3.4 |
| W22 | `agree_approach`; a postdoc turn is one firing of its `Stop` hook; `student_choice_stands` and `method.disagreement` after `objection_turns` | 5.2, 5.4, 2.3, 3.3 |
| W23 | Direction record `DIR-n` with `goal` and `lab_api_idea_id`; `write_direction`; a direction's goal is a locked field | 3.2, 3.3, 5.2, 10 (item 1) |
| W24 | `allocate_budget` enforces the professor's share against the value at the last professor decision; `professor_share_cut` set to Phase 3 | 5.2, 2.3, 2.4 |
| W25 | Owner events `budget.lab_checks`, `evaluation.cases_exhausted`, `planted.failed` | 8 |
| W26 | Retry with backoff; `pings.channel_failed` after 3 failures; backlog older than 24 hours summarized at cold start | 8 |
| W27 | Marks carry `record_sha256` of the record's author fields and body; the console submits it; a resubmission is a new `RP` with `revises` | 3.2, 3.4, 7 |
| W28 | Command-line clients on a separate `control.sock`, never forwarded; every console request needs a session, every POST a CSRF token; `Host` check | 7, 1.1, 1.2 |
| W29 | Control characters stripped from terminal output and relay captures; slug `[a-z0-9-]{1,60}` or the id alone | 7 (R-SHOW) |
| W30 | The `/lab` custom command dropped; the role prompt says to call `lab_state` | 5.4, 5.2 |
| W31 | Hooks reach `serve` through `/lab/v1/hooks/*`; on failure the `Stop` hook allows the stop and the others print nothing; delivery marked only by an ack call; 8 KiB cap | 5.4, 5.1 |
| W32 | `by` gains `owner`; `standin/` added to the layout and the presence flag removed; stand-in mounts read-only except its home; one rule for locked fields (file a `direction_change`); lockout per socket; `status` prints the `ssh -L` command | 3.4, 1.2, 1.3, 3.2, 10, 7 |
| W33 | The lab never writes agent-derived content into the_lab.api experiment folders; WP10 checks the dashboard builds, else the agents page carries the trial view | 7, 4.3, 12 |
| W34 | Build-effort section keeps only the method, with the lead's columns (package; agents as role and model; wall time; tokens; rework rounds with findings fixed; projection as low, middle and high ranges), calendar time and owner waits reported separately | 12 |
| Builder guesses | Answered: Phase 1 tools (5.2), approach agreement (5.2), alerts (3.2), report decisions (3.2), "Needs you" and agents pages (7), rendering and sockets (7), digest (8), thread identities (6), figures (10), stand-in password, view, settings and relay (7), console answers (6, 7), security refusals (6), ping layout and escaping (7, 8), `attach postdoc` (1.1, 7) | — |

**Also changed while revising:** `away.*` moved from Phase 4 to Phase 3, where the plan puts
away mode (Plan L1276); two references to Section 10's items corrected; the summary's
scope paragraph describes the built proxy's constraints; decisions D-022 to D-025 added to
the binding set.

**Not adopted, or adopted in a different form, with reasons:**

- *W3, `no_humans`, `lab_thread` and every `fetch_refused` as security events:* the ruling
  limits security pings to identity spoofing, denied routes probed and malformed or
  smuggled requests. These two rules are what a confused agent hits, so they are counted
  as policy refusals; only the gate-3 refusals that indicate tampering (fixed paths,
  bundle refused by R-READ) ping.
- *W3, a per-requester daily cap on `approval.needed` and `meeting.professor_requested`:*
  replaced by the ruling's cap on open requests per agent, which bounds the same pings with
  one setting.
- *W1, `img-src 'self'`:* not added; the console shows no images at all (figures appear as
  paths), so `default-src 'none'` already covers images.
- *W6, item 2, "authority only after confirmation":* the ruling follows the plan's default.
  Protection and authority both apply at once, and the professor can disown an item.
- *W13, a read-only proxy socket with the reviewer's route set for the stand-in:* not
  adopted. The stand-in uses the professor's interfaces only (Plan L1290), and the console's
  agents and leaderboard pages show experiments without new proxy code.
- *W19, figures in Phase 1:* figures belong to professor meeting requests, which are Phase 3.
- *W7, `report_fault` in Phase 1:* left in Phase 2, where evaluation changes and the
  investigator arrive (C-27).
- *W8, dropping decision kinds instead of request types:* the other option of the review;
  the ruling keeps requests for executed actions and marks for decisions on records.
- *W27, the git blob hash of the record:* the hash covers the author fields and body only,
  because the lab fills fields later (review, audit, acks), which would change a blob hash
  and void a valid mark.
- *W28, `Host` exactly `localhost:8765`:* the laptop's port is the professor's choice, so any
  port on `localhost` or `127.0.0.1` is accepted; the check still stops DNS rebinding.
- *W30, an MCP prompt in place of the custom command:* not needed; the role prompt's
  instruction to call `lab_state` is less code.

## Changelog: revision 4 (second-pass review of revision 3)

| Finding | Change | Sections |
| --- | --- | --- |
| R3-1 (high) | Requests get `target`; `subject` = `{type, target, base, change}` defined per type in a table; `base` is a record hash or the batch's stable inputs, never a running total; one canonical encoding (`json.dumps` with sorted keys, compact separators, UTF-8, no floats, milli-node-hours); evaluation, criteria and ranking changes are the owner's commits, checked only for being open; two tests | 3.4, 3.2, 7, Decisions |
| R3-2 (high) | Question record `Q-n` (`questions/`), with status; the professor's message thread id held only in `state/professor_thread.json`; `ask_professor` takes `question: Q-id` for follow-ups outside the cap, and `close` | 3.2, 3.3, 1.2, 5.2, 6, 7, Decisions |
| R3-3 (high) | Phase 1 ranking is `ranking.keys` in `lab.yaml`, computed by `serve`, versioned by the private repository's commit; `acceptance/` holds only rule text, never run; the stand-in sets only that setting | 2.3, 2.4, 1.2, 7, 12, Decisions |
| R3-4 (high) | A disputed agent's usage file is ignored for pausing until the owner clears it with `resume <agent>`; that agent alone is paused; `lab.paused` at most once an hour per cause; `usage.reading_disputed` once per agent | 2.3, 7, 8 |
| R3-5 | Kept the plan (the stand-in sets the ranking); stated as an accepted channel of the test lab; S18 checks that the ranking keys never appear in agents' messages | 7, Decisions |
| R3-6 | Attack class only `auth`, `framing`, `bad_path`, a `.the_lab` tree entry and an R-READ refusal of the bundle; `route`, `bad_json`, `bad_query`, `body_too_large`, the other fixed paths, `role` and the new `not_offered` are policy refusals, pinged past `pings.policy_refusals_per_hour`; gate-3 text matches Section 5.1 | 5.1, 5.2, 5.3, 6, 2.3, 8 |
| R3-7 | One grouping in `serve` for every owner event, keyed (event, agent, rule); Slack batched like email (`pings.batch_minutes`); `scorer.failed` grouped per student; `pings.attack_refusals_pause` attack refusals in an hour pause the agent | 8, 6, 2.3, 2.4 |
| R3-8 | `write_problem_statement` refuses a pool above the ceiling; test | 5.2, 3.3 |
| R3-9 | Stop rule per role and phase; the block JSON and reasons; a postdoc turn is an allowed `Stop` call | 5.4 |
| R3-10 | `approach.intent` nullable until Phase 2; `report.review`, `audit` take `placeholder`; `report.checks` added; `lab_state` returns only the current phase's items | 3.3, 5.4 |
| R3-11 | Mark `returned_by_postdoc` with a reason; `revises` allowed after it or after `sent_back_by_professor` | 3.2, 3.4, 5.2, 8 |
| R3-12 | The spec says 14 raises refusal events and 10 delivers every event, `cancel_trial` is 9b's, and 9a builds the `resume` hook; `build_order.md` is the lead's to change | 5.2 |
| R3-13 | Sessions with `remain-on-exit on`, dead panes found by polling `list-panes`; the catch-up message through `SessionStart` (`resume`, `GET /lab/v1/hooks/session_start`, package 9a; 14 adds `compact`); the stand-in's launch is WP13's, which extends `SECRET_NAMES`; 9a registers `lab_manager` in `autoresearch start` | 1.1, 1.3, 1.4, 3.4, 5.2, 5.4, 6 |
| R3-14 | Control socket: HTTP, `POST /control/<command>`, `{ok, reason}`; relay: `POST /send`, `GET /screen`; `start`, `restore`, `console-password` and `attach` do not use it | 7 |
| R3-15 | Slack payload with `parse: none`, no unfurling, no `link_names`, no blocks; code spans if the webhook ignores `parse`; S6 cases for a bare URL and `@here` | 7, 12 |
| R3-16 | `Origin` and `Sec-Fetch-Site` checks on every POST; a pre-session CSRF token on the login form; S6 case | 7 |
| R3-17 | Alert fields defined once (Section 3.3), raiser = `originator`, clearing = the `alert_cleared` entry; `pings.inbox` and `pings.slack.webhook_file` replaced by layout paths; problem closed and approach finished derived from the closing report's mark | 3.2, 3.3, 3.4, 2.3, 2.4, 8 |
| R3-18 | One rule for class `hidden` (subject an `H-` or `L-` run or hidden evaluation, or lab checks or hidden cases); the digest never includes hidden events and lists security events as counts | 8 |
| R3-19 | `message_max_chars` on every tool argument that becomes a message; tool-posted messages count against the proxy's 30-per-hour counter, lent to the tools | 5.1, 6, 12 |
| R3-20 | Unicode format characters shown as `<U+XXXX>` in every output; S6 case | 7 |
| R3-21 | `[` escaped in agent text in notebook files | 7 |
| R3-22 | MIME and UTF-8 headers; subject of a batched email | 7 |
| R3-23 | `alert_hold` decision kind and console form from Phase 3; `held_alert` code removed | 3.2, 3.4, 5.1 |
| R3-24 | `=` exact tmux targets, `--` before relayed text, leading-space check, answering a dialog stated as accepted | 3.2, 7 |
| R3-25 | Board writes as `lab_manager`, one entry per call, split at 1000 characters, retry on 409 | 10 (item 9), 6 |
| R3-26 | `PostToolUse` JSON output shape; documented 10,000-character cap; `"timeout": 15` on every lab hook | 5.4, 1.4, 12 |
| R3-27 | `send_back` and `reject` effects; decisions on closed requests refused; `by: stand_in` in a test lab; mark hash covers placeholders, not filled numbers, stated | 7, 3.2, 4 |
| R3-28 | `bad_query` in the policy class; the stand-in's sockets in Section 1.1; `/humans` and `/notifications` in the deny list; webhook path from the layout; `extend_pool` writes `pool_extension`, later-phase kinds' writers named; graduation thresholds not a setting before Phase 5; `usage.reading_missing` waits for the first reading | 6, 1.1, 2.3, 3.4, 5.2, 7 |
| Proxy note from the lead | The per-route allowlist of write query parameters (`_WRITE_QUERY`, `bad_query`) and the strict `announce` check (`bad_json`) are message rules 5 and 6 | 6 |

**Not adopted, or adopted in a different form, with reasons:**

- *R3-1, compute `base` as the run records' hashes and the batch as `target`:* run records
  carry trial ids, so a cancelled and resubmitted batch with identical inputs would never
  match, which the ruling's second test requires. The target is the approach and the
  change is the batch's stable inputs; one open compute request per approach follows from
  the `duplicate_open` key.
- *R3-7, keeping the proxy's grouping to reduce load:* two groupings of the same events
  break the one-source rule. The proxy reports each refusal and `serve` groups once; a
  callback is one counter increment in the same process. This replaces revision 3's change
  of the proxy's grouping key.
- *R3-8, filing a `beyond_ceiling` request from `write_problem_statement`:* `extend_pool`
  already does that, so refusing keeps one path.
- *R3-13 (1), a `pane-died` hook or polling `podman-hpc ps`:* the lead chose polling
  `tmux list-panes`.
- *R3-23, an `alert_hold` form in Phase 1:* the Phase 1 pages stay minimal; the decision
  kind and its form come in Phase 3, with alerts that reach every agent (Plan L1276).
- *R3-28, graduation thresholds as a setting:* no code reads them before Phase 5, so a
  setting would have no reader; the stand-in records them in its experience report until
  Phase 5 defines them.
- *R3-2, a postdoc reply tool for console messages:* not added; console messages are one-way
  notes, and the postdoc answers one by asking a question that links it, which keeps one
  tool.
- *Owner-side ruling after revision 4:* `bad_path` moved from the attack class to the policy
  class. The proxy's path rule is a narrow character allowlist (`_PATH` in
  `autoresearch/proxy.py`), so an agent using `curl` with a trailing slash breaks it; with
  `bad_path` an attack, a confused agent would page the owner at once and be paused after 5.

## Changelog: revision 5 (as built and decided after packages 3b-1, 5, 8, 9a and 10)

Sources: D-026 to D-030; the "departures" sections of `docs/design/agent_image.qmd`,
`trials.qmd`, `scorer.qmd`, `sessions.qmd` and `records.qmd`; the issues those packages
filed; and the lead agent's rulings of 13 Dec 2026, numbered here as given.

| Source | Change | Sections |
| --- | --- | --- |
| Ruling 1 (the former issue `fetch_attack_rule_name`, since fixed (decision log)) | A gate-3 attack refusal (a `.the_lab` tree entry, or an R-READ refusal of the bundle) is reported to the refusal monitor as `fetch_attack`; the agent still receives `fetch_refused`; no code raises it before package 14 | 5.1, 5.2, 5.3, 6, 12, Decisions 19 and 31 |
| Ruling 2 (`issues/ping_batch_size_unbounded.md`) | A ping batch lists at most 50 events and ends "and N more; see the console"; not yet built | 8, 2.3, 12, Decisions 30 |
| Ruling 3 (D-030) | `on_refusal(agent, rule, detail)`, once per refusal, no `count`; the proxy does no grouping and `serve` does the one grouping; the proxy change asked for in revision 4 is built | Summary, 5.2, 6, 12, Decisions 24 and 31, Confidence |
| Ruling 4 (the former issue `container_names_can_collide_between_labs`, since fixed (decision log)) | Container and tmux names `<lab>--<agent id>`; `lab.instance` may not contain `--`; every tmux target `=<lab>--…`; built by package 9c | 1.1, 2.3, 3.2, 3.4, 7, 12, Decisions 27 |
| Ruling 5 (D-029) | Free memory for admission is the smaller of `MemAvailable` and the tightest cgroup limit up the user's tree from `/proc/self/cgroup`; `login.memory_gib` removed (no reader) | 2.2, 2.3, 2.4, 12 |
| Ruling 6 (D-028) | The scorer runs in the trial's image, safe only while images come from the lab's templates; a scorer image of the lab's own is required before templates let agents choose images | 1.1, 1.3, 2.3, 4.1, 12, Decisions 28 |
| Ruling 7 (D-028) | R-VIEW applies to every later view of an `H-` or `L-` run's logs and outputs, and to a hidden kind's scorer `detail`; `scoring.agent_view` is the one filter of score records | 3.4, Decisions 29 |
| Ruling 8 (D-030) | Budgets in hashed records are `node_hours_milli`; record fields as built in `records.py`: `idea_card.direction` nullable, `intent.preflight_*` flat, `problem.pool` and `approach.budget_request` in milli-node-hours, `finding.evidence_trial_ids`, `report.summary` ≤ 2000 characters, memo `refinements_spent` and `waiting_approvals`, `meeting.problem` nullable; approval request keeps type and target only in `subject`, `requested_by` may be `lab_manager`; `verdict` is a decision-log field and a send-back's changes are in `reason`; lab-launched run records have null `student` and may have null `problem` and `approach`; the canonical encoding refuses floats, tuples and non-string keys; gate 9's `change` is `{trials, reserved_milli}` | 3.2, 3.3, 3.4 |
| Ruling 9 (D-029) | The `lab_manager` identity's id lives in `state/lab_manager_api_id`; registered at cold-start step 9 | 1.2, 3.4, 6, 9 |
| Ruling 10 (D-029, `sessions.qmd` Section 9) | New keys `paths.the_lab_python` (required), `paths.hooks_dir`, `paths.role_dir` (defaults `hooks/` and `roles/` of the public repository); admin login `<pa>/private/<lab>/secrets/thelab_admin`, one line `user:password`; every secret file passes `agent.check_private` | 1.1, 1.2, 1.3, 1.5, 2.3, 2.4, 6, Decisions 32 |
| Ruling 11 | Checked: `bad_path` is in the policy class everywhere in the body (Sections 5.1, 6, Decisions 19); the revision 3 and 4 changelog rows that list it as an attack are history, corrected by revision 4's owner-side note. No change | — |
| Ruling 12 (Q-SESS-1) | `replace` is for students only, pending Q-SESS-1; replace buttons for students only; 9a creates the successor, 9c starts it | 7, 12, Decisions 33 |
| Ruling 13 | Checked: `cancel_trial` belongs to package 9b in Section 5.2 and nowhere else says otherwise. No change | — |
| D-026, `agent_image.qmd` Section 7 | podman-hpc calls run with `HOME` and `SCRATCH` = `containers.podman_scratch` (`trial.podman_env`); `containers.base_env` removed; refused agent flags listed; `autoresearch-tools` not in the image until package 14 | 1.3, 1.4, 2.2, 2.4 |
| D-027, `trials.qmd` Section 7 | A Python supervisor per trial writes `started` (no `gpu`) and `exit` with `write_durable` and runs one `srun --gpus=1 --exact` step; cancel repeats `podman-hpc kill <name>` (SIGTERM to `srun` leaves the container running, measured); `inputs.json` gains `image` and `workdir`, overrides as a mapping; the script has no `export` line, quotes with `shlex`, and its result line is read and removed by the_lab.api; the launcher checks the overrides again; `TRIAL_LIMITS` and `WEAKENING_FLAG`; override values limited to booleans, integers, finite floats and plain words (`null` refused); trial image built by the lab; `templates.<t>.workdir` proposed; test-lab example updated to the built test problem (`poisson1d.train`, `train.steps`, `prediction.npy`, `examples/poisson1d/score.py`) | 1.3, 2.2, 2.3, 2.4, 4, 4.1, 5.3, Confidence |
| D-028, `scorer.qmd` Section 8 | Score record gains `failed`, `failure`, `detail` and `outputs`, and a `failed` record never replaces another; a failure the trial can cause is `invalid`, never `scorer_error`; Phase 1 reads `.npy` only, parsed without `np.load`; R-READ refuses hard links, and the scorer lists folders with `O_NOFOLLOW \| O_DIRECTORY`; the scorer program is mounted at `/opt/lab/scorer.py`, takes its request on standard input, and runs under the launcher's `CONTAINER_LIMITS`; one R-READ open shared with `git_fetch`; timeout kill and `--replace` | 1.3, 2.2, 2.3, 3.4, 4, 4.1, 9 |
| D-029, `sessions.qmd` Section 9 | Transcript file decides new or resumed; `restarts` counts resumes; stop reasons `created`, `start_failed`, `lab_restart`; record validation and transitions; `stop_grace_minutes` and `admission_min_free_gib` floats; lock record created by `os.link`, `flock` on `serve.lock.claim`, `took_over_from`; cold-start steps 9, 10 (remove `env/`), 11 and 12 as built, sessions ended and resumed rather than adopted; servers started with `paths.the_lab_python`, a built environment and `PR_SET_PDEATHSIG`; re-registration falls back to a new id on 404; a dead `serve` pane is removed; exact tmux targets; catch-up message content | 1.1, 1.5, 2.3, 3.4, 6, 9 |
| D-030, `records.qmd` Section 6 | ASCII digits in every id and time; R-SHOW in one function, extended to Cs, Zl, Zp and every Cc in every medium, console markdown without headings and links, notebook quoting with `\`, `<`, `[` escaped, ASCII-escaped frontmatter, plain e-mail addresses and 200-character lines; hidden events marked by `data.hidden` and found by a fail-closed id search; grouping key includes the audience, `lab.paused` once an hour, `pings.channel_failed` never grouped; cursors per audience and channel; the inbox has no batch window; the owner audience may not list the inbox; the digest lists approaches by creation and is a pure function; `pings.slack_code_spans` proposed; `write_durable` from `trial.py`; notebook commits of named paths only; Slack documentation reading | 0, 2.3, 2.4, 3.4, 7, 8, 9, 12 |
| Issues filed by these packages | Cited where each problem lives, and listed as open points: scratch quota (agent folders, trial outputs; Q-ENV-5), trial memory (Q-ENV-6), scoring can block `serve`, record id race, replaced student without a socket, `fetch_attack` producer, ping batch cap, message counter lending (the former issue `proxy_ping_grouping`, since fixed (decision log)) | 0, 4.1, 6, 9, 12 |
| Lead's rulings on revision 5's questions, 1 | `--` in every lab-prefixed container and tmux name: `<lab>--serve`, `<lab>--scorer-<id>`, `<lab>--fetch-<agent id>`; built by package 9c | 1.1, 7, 9, 12 |
| Lead's rulings, 2 | `retry_of` names a run of the retry's own letter (`[THL]-`); `records.RunRecord`'s `T-`-only type marked as a departure to fix | 4, 12 |
| Lead's rulings, 3 | Gate 2 keeps refusing a `+` prefix; `trial.write_inputs` accepting `+key` for agent trials is a known gap of WP5, fixed by package 9b | 5.3, 12 |
| Lead's rulings, 4 to 7 | Kept as written: one admin login per lab, the agent sees `fetch_refused`, `containers.base_env` and `login.memory_gib` removed, `templates.<t>.workdir` Proposed | — |
| Lead's request | Two real gaps added to Section 12: `<lab>` taken from the private folder's name, unchecked against `lab.instance` (package 9c checks it at cold start); the interim configuration model with `extra="ignore"` | 2.1, 12 |
| Also | Revision 5 named in the summary; D-027 to D-030 added to the binding set; "Decisions to review first" items 27 to 33; Confidence and Connections updated; the WP5 checks named in Section 4.1 and Confidence (GNU `sync`, `SIGTERM` to `srun`, the GPU flag, the Hydra parser) marked as done or no longer needed | Summary, Decisions, Confidence, Connections |
| Review of revision 5 (`research/2026-12-13_review_interface_spec_rev5.md`), R5-1 | Section 5.2 no longer says the proxy reports to the refusal monitor: `serve` does not pass it yet; Section 12 row added | 5.2, 12 |
| R5-2 | `srun --export` sets the values of `trial.podman_env` instead of naming variables to copy from the job; Section 1.3 names `trial.podman_env` for compute nodes | 1.3, 4.1 |
| R5-3 | The Claude token and env files are checked at each agent start, not before `serve` starts; mode "600 or stricter", as `agent.check_private` checks | 1.2 |
| R5-4 | Gate 2: `trial.override_arg` is an allowlist that does not call Hydra; a test checks its values with Hydra's parser | 5.3 |
| R5-5 | Section 12 row: the `run.json` of a hidden run, written by `scoring.launch_hidden_run`, is not a `records.RunRecord` | 12 |
| R5-6 | Decisions item 34: `invalid` for every trial-caused scoring failure, and `npy` only in Phase 1 | Decisions |
| R5-8 | Name-collision example replaced by one with valid ids (`x-fetch-postdoc`); the false claim that the first `--` ends the lab name replaced; package 8's scorer name named beside 9a | 1.1, 12 |
| R5-9 to R5-18 | Smaller corrections: the script's first line, gate 9's sort key, the scorer's Python, the users of `write_durable`, the marks' extra field, e-mail line splitting, the cold-start hooks, item 30's cross-reference, summary choice 6, `agent.py:71` | 0 (summary), 1.3, 3.2, 3.4, 4.1, 7, 9, Decisions |
| R5-7 (ruling) | `pings.slack_code_spans` defaults to `true` until a real webhook test passes, so bare URLs and mentions in agent text stay text (pending Q-PING-1) | 2.3, 2.4 |
| R5-19 (ruling) | The test lab's `overridable` keys are the built test problem's (`model.*`, `train.lr`, `train.lr_decay`, `train.lr_decay_every`, `train.n_residual`; `examples/poisson1d/conf/config.yaml`) | 2.4 |
| R5-20 (owner, 14 Dec) | The repository's folder is `<pa>/autoresearch/`, not `<pa>/hegazy_lab/`, in every default path; `lab.name` defaults to `autoresearch` (Q-NAME-1, D-035, D-036) | 1.1, 1.3, 2.3, 2.4 |
| R5-21 (owner, 14 Dec) | Welch's test at every seed count; the settings `acceptance.test` and `acceptance.min_bootstrap_seeds` and the candidate record's `test` field removed (Q-STAT-1 (a), D-038) | 2.3, 2.4, 3.4, 4.3, Decisions |
| R5-22 (owner, 14 Dec; provisional) | Gate 8 split: 8a, refinement of an accepted candidate, at most `refinement.max_rounds` 3 rounds and `refinement.budget_share` 0.2 of the pool; 8b, a cap on unseen new approaches as the safety net (`budget.unseen_new_share`, `away.unseen_new_share`). Removed as unused: `refinement.candidates_per_round`, `.stop_after_successes`, `agents.permission_mode` (the mode is fixed in code) and `agents.claude_code_version` (set once, in the Containerfile) (Q-PLAN-2, D-039) | 1.4, 2.3, 2.4, 4.3, 5.3, Decisions |
| R5-23 (owner, 14 Dec) | Problems that depend on each other (Q-PLAN-6, all (a), D-040): `problem.waits_on` and the tool `set_waiting`, with the lab's prompts to clear it and its own clearing when the listed problem closes; the day clock stops while a problem waits; the pre-flight shows every other open problem and the intent answers `other_problems`; a closing report's tags include the problems it addresses or informs; a student may invite the authors of findings or reports it cites; the digest lists waiting problems. The re-run of a current best with a shared bug fix waits for the pending-branch section (`plans/research_flow.md`) | 3.3, 5.2, 5.3, 8, Decisions |
| R5-24 (owner, 14 Dec) | A candidate may also be judged on another problem its intent `addresses`, by that problem's evaluator and acceptance rule (`nominate_candidate` takes `problem`); if accepted there, `budget.cross_problem_refund_share` 0.25 of the approach's charged node-hours and trials is credited back to the student and the approach's own pool (Q-PLAN-7, D-041) | 2.3, 2.4, 3.4, 5.2 |
| R5-25 (owner, 14 Dec) | Q-PLAN-4 answers: `login.node` removed from the site file; `start` writes `<pa>/private/<lab>/login_node.txt`, and `lab.site` names the machine (C-55); `acceptance.seeds` is required per lab, 4 in test labs (C-58); GitHub through the owner's account with `main` protected (C-32); Frontier left to a later agent (C-39) (D-042) | 1.2, 2.2, 2.3, 2.4 |
| R5-26 (owner, 14 Dec) | Gate 8a: a tuned version replaces the current best's version on a lower mean log score in the comparison batch, with no acceptance test and no candidate number (Q-PLAN-2 Q4 (a), D-045) | 5.3 |
| R5-27 (owner, 14 Dec) | `screen.engineer_rounds` 5, a backstop; the approach's agreed budget is the main limit on *Engineer* returns (Q-PLAN-8 (c), D-046) | 2.3, 2.4 |
| R5-28 (owner, 14 Dec) | A screening report is due at `screen.due_share` 0.5 of the approach's agreed budget; gate 6 holds the next trial until it is in (Q-PLAN-9 (b), D-047) | 2.3, 2.4, 5.3 |
| R5-29 (owner, 14 Dec) | A student may move to another problem between approaches: `propose_move` (postdoc) and `answer_move` (student), the student's choice standing on disagreement, decision kind `problem_move`; allocations follow the move within each pool (D-048; memory: Q-PLAN-10) | 3.4, 5.2 |
| R5-30 (owner, 14 Dec) | A fresh student agent at the end of every approach, from a handoff note that gains `learned` and `approach`; the one exception is a move to the problem the student's own problem waits on (Q-PLAN-10 (c), D-049; confirm Q-PLAN-11) | 3.3, 5.2 |
| R5-31 (owner, 14 Dec) | The handoff is one running note per problem (`HO-P-<n>`, `problems/<P>/handoff.md`), updated by each departing student, at most `communication.handoff_max_chars`; a review fails on a trick the code depends on that is neither commented nor listed in `traps_in_code` (Q-PLAN-11 (a), D-050) | 3.2, 3.3, 2.3, 5.2 |
| R5-32 (owner, 14 Dec) | Gate 8a set by Q-PLAN-2 Q2 to Q7: a refinement may be skipped (`refinement_skip`, the postdoc deciding on the student's proposal); one round defined; the budget does not renew; the final version's hidden evaluation; other candidates do not wait; the baseline refined at the start and not re-tuned when first beaten (changes C-08). Stage 3 is "Next approach" for one slot (Q1); a revisit item is chosen as a next approach with a larger agreed budget (Q9). 8b stays provisional (Q8) (D-051) | 3.4, 5.3, Section 11 |
| R5-33 (owner, 14 Dec) | Ablation: its own piece of work, an approach with `ablates` set, run by the next fresh agent the postdoc assigns, with a budget agreed from the pool; at most `ablation.max_rounds` 3 rounds, all on the working evaluation; the postdoc may record that a single-part approach needs none (Q-PLAN-13 (a); round definition Q-PLAN-14; D-052) | 1.4, 3.3, 5.3 |
| R5-34 (owner, 14 Dec) | No cap on new approaches the professor has not seen: gate 8b, `budget.unseen_new_share` and `away.unseen_new_share` removed; a `digest_read` decision no longer releases held work (Q-PLAN-2 Q8 (d)). An ablation round is one batch, and `ablation.max_rounds` defaults to 2 (Q-PLAN-14 (a)) (D-053) | 1.4, 3.3, 5.3, Section 11 |
| R5-35 (owner, 14 Dec) | C-12 (d): `professor_present` only from quoted `professor_words`, checked against tmux input in the last 30 minutes and the transcript (Section 3.2, Section 11). C-14 (a) and C-34 (a) recorded in Section 11. `budget.project.perlmutter` 50 for the test lab (Q-PLAN-5 (4)). Trial memory limit per trial (Q-ENV-6 (a)). Q-PLAN-12 (a) keeps the move exception (D-055) | 1.4, 3.2, 7, 11 |
| R5-36 (owner, 14 Dec) | Q-SPEC-1's items: copy-not-mount approved; a challenger seed failing through its own code ends the test (Q-SPEC-2 for the rest); `jobs.total_max` covers every job, agents cannot read any job, server ids `<lab>--visible` and `<lab>--hidden` give each lab a job-name tag; `evaluation.verdict_release_minutes` (default `null`, released on completion) replaces `verdict_release_hours`, and reservations are held to the walltime only when it is set; peer-code risk accepted. Also: `paths.backup_dir` on CFS (Q-ENV-7), `per_batch` bounds the money (Q-BUDGET-1), `replace` students only and refused on a socket failure (Q-SESS-1, Q-CTRL-5), lab-wide `resume` skips `crash_loop` (Q-CTRL-4), free memory in `lab_state` (Q-CTRL-2) (D-056) | 1.2, 1.3, 1.4, 1.5, 3.4, 4, 5.4, 9, 11 |
| R5-37 (owner, 14 Dec) | Q-SPEC-2 as recommended: non-code failures and current-best failures rerun once; a failed candidate is `not_judged`, counted in `full_evals`, no alpha, no reason shown. Q-CTRL-7 (a): `request_workspace`, a lab-managed interactive allocation for an agent short of login-node memory, after Phase 1 (D-059) | 4, build order |
| R5-38 (owner, built 15 Dec) | Trial memory (Q-ENV-6 (a)): the required site key `node_memory_gib`; each trial of a job of `n` gets `node_memory_gib x 1024 x f // n` MiB as `srun --mem` on its own step, not podman's `--memory`, which is ignored inside a Slurm step on Perlmutter (measured); a site memory flag in `containers.trial_flags` is refused; Perlmutter's value is 224, what Slurm gives a whole-node job (D-064) | 2.2, 4.1 |
| R5-39 (owner, built 15 Dec) | Trial output while it runs (Q-ENV-5 (a)): the step's supervisor measures `out/` at every check against `outputs.max_bytes`, `max_entries` and `max_depth`, stops the trial past one or when `out/` cannot be measured (two inconclusive checks in a row also stop it), keeps only the last 1 MiB of each log, and empties `out/` of a stopped trial; a template's `outputs.max_bytes` is checked when the lab loads (an integer of at least 1; 2 GiB when absent) (D-064) | 4.1, 4.2 |
| R5-40 (owner, built 15 Dec) | Agent folders (Q-ENV-5 (a), Q-CTRL-8, Q-CTRL-9 (a)): `lab_manager.agent_folder_max_gib` (10) and `agent_folder_max_files` (200 000), both provisional; an agent past one, or with a folder that cannot be listed, keeps running and is marked: the event `agent.folder_limit` addressed to it, `folder_over` in `lab_state`, and `submit_trial` refused with the code `folder_over`; marked agents re-measured every 30 s; backstop: paused as `disk` at twice a limit, or when a folder stays unlistable, never replacing a held pause; `disk` is not held, so a lab-wide `resume` restarts the agent to clean up (D-064) | 5.1, 5.4, 7, 9 |
| R5-41 (lead, 15 Dec) | `crash_loop` is held like `security` and `usage_dispute`: only the owner's `pause` or `stop` of that agent replaces a held pause. A `replace` refused on its socket leaves the successor `created` and may be retried; one `replace` runs at a time, and a successor is never started twice; only such a successor is skipped by a lab-wide `resume` (D-064) | 7 |
| R5-42 (lead, 15 Dec, after the adversarial check) | Trial walls: `--ulimit=nproc=16384` (shared by the job's trials) and a writable 8 GiB `/dev/shm`; site `--ulimit` and out-of-memory flags refused. Batches of hidden kinds have their own ids `HB-<n>` and sequence, and every event of a hidden batch or reservation carries `data.hidden`. A step the lab could not start is a lab fault, not the trial's; a read stall counts toward `lab_io` only when consecutive. An event summary is one line. The acceptance test refuses unequal seed counts (Q-STAT-4) and seed spreads below a relative tolerance (Q-STAT-3) (D-065) | 1.3, 3.4, 4, 8 |
| R5-43 (lead, 15 Dec, Phase 1 round 1) | Candidates: one hidden run per (case, seed); an arm's runs are one job that runs them in turns, one per GPU (Q-TEST-2 (b)); a case set is `hidden/<case_set>/{cases.yaml, inputs/, refs/}`; the transition `queued` to `pending` exists for a pair's cancelled job; slots are held to the verdict and reruns run inside the reservation (rule 6); the leaderboard's score is rounded when written; `acceptance.delta` is at least `DELTA_MIN` (1e-3, Q-TEST-4); the number an agent's hook returns counts only items that agent may see. Console: the stand-in's console cannot decide `evaluation_change`, `criteria_change` or `ranking_change` requests (Q-CONSOLE-1); the relay also refuses a leading `#`; `Referrer-Policy` is `same-origin`, because under `no-referrer` a browser sends `Origin: null` on the console's own forms; `serve`, not `start`, draws the stand-in's password, since it makes the container. `serve`: a reload refuses uncommitted files, writes one `config_reload` entry naming who asked, and a reload that timed out is never applied later; a digest is named for the local date of its slot in `digest.timezone`; the events `backup.failed`, `question.answered`, `approval.decided` and `relay.sent`; the_lab.api patch 15 (`--no-requeue`; a failed `scancel` is reported) (D-066) | 2.1, 3.4, 4, 7, 8, 9 |
| R5-44 (lead, 15 Dec, Phase 1 round 2) | Sessions: every start and resume carries a first prompt and resumes by session id; the lab wakes an idle agent that has news (`Sessions.nudge`), at most once per `lab_manager.nudge_min_minutes` (15, provisional) and at most `NUDGES_WITHOUT_PROGRESS` (3) times without progress, after which `agent.no_progress` is raised; a nudge is not a start for the no-progress clock (Q-WAKE-1). Wind-down is the lab tool `wound_down`; a pending wind-down is kept in `state/agents/<id>/wind_down` and finished by the next start (Q-CTRL-1). The Stop gate also holds for a usage pause and a held queue, and its block count is kept in `state/agents/<id>/stop_blocks`; the spec's "budget exhausted with an extension requested" is covered by "one of its requests awaits an answer", and an answered request no longer holds. `hooks/status_line` writes the usage file; `usage.lab_reading` gains `probe_session`. A student writes its handoff note with `write_handoff` and is replaced by a fresh one at each approach end, through the same path as the owner's `replace`, after a wind-down (Q-FLOW-1). `lab_manager.agent_command` replaces `claude` by a scripted command and is accepted only when the token file holds the placeholder `REHEARSAL-NO-TOKEN`; `serve` then marks `lab_manager.restarted` as a rehearsal. Gate 3 refuses a package or module that shadows a protected Python module. New state files: `state/agents/<id>/{nudges, wind_down, stop_blocks, handoff}`, `state/lab_reading.json` (D-067) | 2.3, 3.4, 5.1, 5.4, 9 |
| R5-45 (lead, 15 Dec, the join of the console pages and the summary rule; D-070) | Phase 1 console pages and rules as built: the dashboard, `/needs` (the old first page), students, experiments, trials, meetings and timeline pages, with the SVG, hold and stand-in rules; the `tail` and `series` modes of R-READ; hidden runs carry approach ids and `approach_trials` is the one source of an approach's trials; the settled-batch summary rule replaces gate 6's share rule until Phase 2 and is checked at gate 1's position; `post_checkpoint` (with `why`), `post_idea_note` and `set_idea_note_status` are Phase 1; `reply_request` gains `summary` and `request` the `closing_summary`; `lab_state` gains `flow_status`, `task`, `summary_due`, `one_line`, `ideas` and `direction`; the event `checkpoint.posted`; the dashboard of the_lab.api is not embedded and the review W33 claim about scripts is corrected | 3.3, 4.3, 5.2, 5.3, 7, 8, 9 |
| R5 question 3 (ruling) | `lab.instance` is `[a-z0-9]+(-[a-z0-9]+)*`, which forbids a leading, trailing or double `-` in one rule; built by package 9c with the `--` names | 2.3 |

**Not adopted, or left open, with reasons:**

- *Cold-start steps 1 and 3:* package 9a reads `lab.yaml` before claiming the lock (it needs
  the paths), while the spec checks the lock first and validates the configuration at step 3.
  The order is harmless and not listed as a departure, so the spec's numbering is kept.
- *Tool arguments in node-hours* (`allocate_budget`, `extend_pool`, the `budget.*` settings):
  not changed. Ruling 8 concerns hashed records; package 14 converts tool arguments to
  `node_hours_milli` where it writes a record or a subject.
- *The test lab's hidden-kind evaluator* (`testlab/full_eval.py`, one hidden case and one
  seed per hidden run): test-lab material of WP8, not an interface; `private/<lab>/evaluator`
  stays the rule.

## Changelog: revision 6 (Phase 2 package P0, 22 Dec 2026)

Sources: the Phase 2 build plan (`docs/notes/plans/phase2.md`, approved by the owner on 22 Dec 2026,
cited "phase2 Sec. n"); the owner's answers to Q-TRUST-1 to Q-TRUST-7 (`answered.md`, 22 Dec 2026),
which win where they differ from the plan's text; spike SP-det (22 Dec 2026); and the planning
agent's rulings D-119 to D-126. Each row names the plan's open point it settles.

| Source | Change | Sections |
| --- | --- | --- |
| Q-TRUST-1 (c); phase2 Sec. 2.3, item 1 | A failed lab check (`checks: failed`) blocks the postdoc's acceptance (`checks_failed`); a failed audit does not, and the accepted report heads the professor's queue with the audit beside it, its event urgent. An audit must exist (`audit_pending`) | 3.3, 5.1, 5.2, 5.5.2, 7, 8 |
| Q-TRUST-2 (a); phase2 Sec. 2.5, item 1; Sec. 8, item 2 | The test lab's merge-capable token is `<pa>/private/<lab>/secrets/github_merge_token`, setting `github.merge_token_file`, read only by `serve` for the stand-in's merge button, refused unless `lab.professor` is `stand_in`; `gh` runs on the host with a built environment and the token only in `GH_TOKEN` (D-125) | 1.2, 2.3, 2.4, 5.5.6, 7 |
| Q-TRUST-3 (a); phase2 Sec. 2.15 | The settled-batch rule is the only checkpoint rule; `budget.checkpoint_share` and the Stop rule's "checkpoint in date" are removed | 2.3, 2.4, 4.3, 5.3 gate 6, 5.4, 5.5.8 |
| Q-TRUST-4 (c) | No interface change: both readings of "an over-budget job" are planted in the acceptance test (phase2 Sec. 6.2, F3) | — |
| Q-TRUST-5 (a); phase2 Sec. 2.2; round counting (Section 5.5.4; D-133) | Round counting: `submit_trial(comparison: true)`, a lab-added reference arm, `comparison` in the run record, rounds counted at submission and refused past `refinement.max_rounds`; `approach.refines: baseline`; the final hidden evaluation as a `refinement` candidate with no number and verdict `adopted` or `not_adopted`; `problem.reference`; `refinement.*` read from Phase 2 for the baseline only (D-124) | 2.3, 2.4, 3.3, 3.4, 5.2, 5.3 gate 8a, 5.5.4 |
| Q-TRUST-6 (c); phase2 Sec. 2.6, item 1 | `what_if` may run the fault report's patch on working cases in the scorer's container, and on hidden cases after a `hidden_patch_run` approval that only the owner decides; hidden results go to the owner-only section alone; what-if records live in `state/what_if/`, never in `state/runs/<id>/scores/` (D-126) | 1.2, 1.3, 3.4, 5.2, 5.5.7, 8, 12 |
| Q-TRUST-7 (b); phase2 Sec. 2.4, item 1 | The lab starts a review at each report, at each nomination of an unreviewed commit and at each pull request; the latter two are refused with `review_pending` while it does; `record_verdict`'s acceptance needs the report's review passed; trials before a review are exploratory and count once covered. Plan L945's trigger is dropped (D-122) | 4, 5.1, 5.2, 5.5.3 |
| phase2 Sec. 2.3, items 2, 3 (*mine*) | Checker sessions: one per role at a time, queued as `created` agents through the cold start's path; limits `checkers.<role>.max_tool_calls` and `.max_minutes` (the plan's "turn limit", renamed because "turn" already means a `Stop` firing); at the limit the lab writes the record; `assignment.json` (D-119) | 0, 1.2, 2.3, 2.4, 5.4, 5.5.1, 8 |
| phase2 Sec. 2.3, item 4 (*mine*) | The gap flag is computed at release from the released rounded score and the visible working score, and starts an audit of the candidate (`skeptic-C-<P>-<i>`, audit target `C-id`) (D-120) | 0, 3.3, 3.4, 5.5.2 |
| phase2 Sec. 2.4, item 2 | `SETTLED` gains `scored` and `reviewed`; a trial settles its batch only on its first move into a settled state (D-123) | 4 rule 9, 5.3 gate 6, 5.5.3 |
| phase2 Sec. 2.4, item 3 (*mine*) | `review.tests_run` is lab-set from `review_test` run records; a review needs a finished test run, and a `pass` needs the newest one at the head to pass (D-122) | 3.3, 5.2, 5.5.3 |
| phase2 Sec. 2.5, items 2 to 6 | Polling with `gh` every `github.poll_minutes`; gate 3.4 restated for evaluation files; the "setting that starts off" is the reviewer's rule; bug-fix reruns charged to the problem pool as `baseline` runs, making the merge the reference; planted runs keep `baseline_commit` (Section 12's point closed); lab-built pull-request bodies; R-SHOW's GitHub rule (D-125) | 2.3, 2.5, 3.3, 3.4, 5.2, 5.5.6, 7, 12 |
| phase2 Sec. 2.6, items 2 to 7 | `request_study.meeting` optional until Phase 3; `submit_investigation`; `not_checked` holds the unasked questions; `what_if` returns only `owner_only: n` for hidden-backed candidates; the owner-only section (verdicts under the proposal, planted-fault answer, patched hidden results, flip list) computed at render; dissents through `reply_request(dissent)`; `propose_change` with the postdoc's case and `withdraw`; a declined proposal needs a new evidence id; `under_review` while the request is open; `report_fault.patch` replaces `patch_path` (D-126) | 3.3, 3.4, 5.2, 5.5.7, 7, 8 |
| phase2 Sec. 2.7; SP-det, 22 Dec 2026 | `report.swept`; the config check (`not_varied`, and `no_effect` from identical declared outputs, a signal that can only fire) sets `checks` and `check_findings` and does not refuse (D-121) | 3.3, 5.2, 5.5.2 |
| phase2 Sec. 2.8, 2.10 (*mine*) | No typed digit in a report's `claim` and `summary`; the `# Ref:` scan at a fetch raises `citation.flagged` and never refuses | 3.3, 5.5.2, 8 |
| phase2 Sec. 2.9, 2.12 to 2.14 (*mine*) | `autoresearch/library.py`; intents one file each (Section 12's point closed); the matcher's rule and its one measured threshold; the key-finding route at release, questions as news, sealing written once | 5.5.8, 12 |
| phase2 Sec. 2.1, Sec. 4, item 8 | `evaluation.noise_seeds` (8); noise and planted runs at a problem's opening, `allocate_budget` held until they end, `problem.ready`; the spread computed, not stored | 2.3, 2.4, 5.5.5, 8 |
| phase2 Sec. 4 | Every new record, tool result and pull-request body passes R-VIEW; the hidden-material test is extended | 5.5.9 |
| Also | Revision 6 named in the summary; D-119 to D-126 bind; Decisions items 35 to 40; Section 12 rows for GitHub, checker limits and hidden outputs; Confidence updated | Summary, 12, Decisions, Confidence |

**Departures from the plan's text, with reasons:**

- *"Turn limit"* (phase2 Sec. 2.3, item 3) is a limit on tool calls, because Section 2.3 already
  defines a turn as a firing of the `Stop` hook, and the lab sees every tool call (D-119).
- *`report_fault.patch_path`* (revision 5) becomes the patch's text: the evaluator is in
  `project.protected_files`, so no fetched commit can carry a patch to it (gate 3.4) (D-126).
- *Review triggers:* the plan's package C says `nominate_candidate` refuses an unreviewed commit,
  and Q-TRUST-7 (b) says the lab starts a review at such a nomination; both hold: the call is
  refused and the review started (D-122).
- *R5-26's "comparison batch"* is read, with Q-PLAN-2 Q5 (a), as the final hidden evaluation's
  pair: working rounds choose, the hidden comparison decides (D-124).
- *The audit of a gap flag* targets the candidate itself, which revision 5's audit target
  (`RP-/F-id`) did not allow (D-120).

**Not changed:** the code's `records.Decision.kind` does not yet list `waiting`, `problem_move` and
`refinement_skip`, which Section 3.4 does; that predates revision 6 and is left to the package
that first writes one of them. (Since done: `refinement_skip` with D-254, `problem_move` with D-265 and `waiting`
with D-266.)

## Changelog: revision 6, review response (22 Dec 2026)

Source: the adversarial review of revision 6 (findings 1 to 21), under the lead agent's rulings of
22 Dec 2026, which also checked the code facts the findings rest on. Section numbers are unchanged.

| Finding | Change | Sections |
| --- | --- | --- |
| 1 (blocker) | A patched evaluator on hidden cases is an agent-controlled timing channel: its `HW-` scorings start only when no other scoring is queued or running, each holds the scorer for exactly `scorer_timeout_minutes`, and the approval page states the channel and asks the owner to read the patch for timing behaviour | 5.5.7, 5.5.9, 7 |
| 2 | What-if scorings of working cases join the visible queue; their results and `what_if.done` are released at fixed times, as verdicts are | 5.2, 5.5.7, 8 |
| 3 | `WI-` only for working-case runs; hidden patched scorings take the lab-internal `HW-` sequence; an id other than the caller's own `WI-` runs gets the unknown-id text; `WI` and `HW` in Section 3.2 and `records.WIDTH` | 0, 1.2, 3.2, 5.2, 5.5.7, 8 |
| 4 | `owner_only` is the number of distinct existing candidate ids passed, independent of parameters and hidden-run state, with a test before and after the hidden runs | 3.3, 5.2, 5.5.7, 5.5.9 |
| 5 | Noise and planted runs cannot share Slurm jobs (two servers), so `problem.ready` comes at the noise runs' end plus a fixed margin, the noise job's walltime; a planted run not ended by then pings the owner (`planted.failed`, `not_ended`); a noise run "ended" when it first reaches `finished` or a terminal state (22 Dec 2026 review) | 5.5.5, 5.5.9, 8 |
| 6 (blocker) | A refinement's candidate has its own id form `C-<P>-R<k>`, `number` and `level` null, verdicts `adopted` and `not_adopted`; `number` counts kind `candidate` only, `full_evals` both | 0, 3.2, 3.4, 5.2, 5.5.4 |
| 7 | The gap flag's w is the mean over the candidate's trials of the log of each trial's mean over cases, as `grid` aggregates; the "leaderboard shows" claim is dropped; the baseline's own gap on the stand-in's form is noted as a conjecture | 2.3, 5.5.2 |
| 8 (blocker) | A checker's minutes stop while its own trial is in flight; at a limit after a `budget_review` refusal the lab writes no record and pings the owner; `budget.review` is sized by a stated formula (6 for the test lab); the postdoc asks for more through `extend_pool` | 2.3, 2.4, 3.4, 5.2, 5.5.1, 8 |
| 9 | `review_test` may run at commits of `review/<RV id>` that descend from the head and change only `project.test_paths` files; `tests_run` counts them | 2.3, 2.4, 5.2, 5.3 gate 1, 5.5.3 |
| 10 | A pending review or audit of a student's commit or report lets it stop; `review.submitted` wakes it | 5.4, 8 |
| 11 | New refusal code `review_failed`; a commit is covered only in a passed range and in no failed range, and a failed range is only what no earlier passed review of the approach covered (a fault found in code an earlier review passed goes to the postdoc as news; nothing is uncounted automatically); a recheck covers only commits after the failed head; acceptance needs every trial commit of the report covered | 4, 5.1, 5.2, 5.5.2, 5.5.3 |
| 12 | A `comparison: true` batch takes no overrides | 5.2, 5.3 gate 8a, 5.5.4 |
| 13 | Reference arms run from the lab branch `lab/reference/<P>`, published to the mirror and `project-hidden/`, exempt from the reachability check because the lab made the branch | 5.2, 5.4, 5.5.4 |
| 14 | The stored `problem.reference` is dropped; the reference is derived from the current best and the new decision kind `reference_change` (adopted refinements and bug-fix merges) | 3.3, 3.4, 5.5.4, 5.5.6, 12 |
| 15 | `gh` is replaced by GitHub's REST API through `httpx`; pushes over HTTPS with `lab_git`'s new `env` argument, `protocol.https.allow=always` on the push call only, and a one-line credential helper reading `LAB_GITHUB_TOKEN`; `github.repo` is `<owner>/<name>` | 2.3, 2.4, 5.5.6, 7, 12 |
| 16 | A swept key counts as varied only by the lab-recorded overrides; disagreement with `config_reported.yaml` is the finding `config_mismatch` | 5.5.2 |
| 17 | Section 4's rule 9 holds from `lab.phase` 2 only | 4 |
| 18 | `evaluation.noise_seeds` ≥ 2 `acceptance.seeds`, checked at load and on the stand-in's form; new `evaluation.noise_run` names the template and steps; problems open at the phase upgrade get opening runs before their next `allocate_budget` | 2.3, 2.4, 5.5.5 |
| 19 | The patched evaluator is staged as public export, then patch, then private overlay for hidden runs only; working-case runs use the patched public evaluator with no overlay; the `hidden_patch_run` approval page tells the owner alone which patched files the overlay replaces; no agent-visible text names or depends on the overlay's files | 1.3, 5.2, 5.5.7, 5.5.9 |
| 20 | A nomination's or pull request's review starts at the newest passed head of the approach; a report keeps the whole-change review; a reviewer's tool-call limit scales with the diff (provisional formula) | 2.3, 5.2, 5.5.1, 5.5.3 |
| 21 | `hidden_patch_run` pinned to the tree hash of the private `evaluator/`; changed-file lists fenced in pull-request bodies; the budget table repaired; `Review.requested_by` accepts `lab_manager`; the stale Commands row fixed; one declined-proposal rule (the narrower: same `affected_results`); "passed checks" defined; scored trials of a rejected pull request tagged too; `gap_flag` stored only on the candidate; `report.review` holds only an id; dissents by the postdoc and the problem's students; addressees of `problem.ready` and `what_if.done`; `PR-<n>` in Section 0; digits inside a word that starts with a letter allowed at every phase (D-127); hidden runs' declared outputs copied to `state/outputs/` at scoring, at most `evaluation.keep_hidden_outputs_gib` in total ("not kept" beyond it) | 0, 1.2, 2.3, 3.3, 3.4, 5.2, 5.5.2, 5.5.6, 5.5.7, 7, 8, 12 |

**Names that changed** (for packages already building on revision 6): the field `problem.reference`
is removed (decision kind `reference_change` instead); `request.dissents[].student` becomes `by`;
`audit.gap_flag` is removed; `report.review` loses the value `pending`; the `hidden_patch_run`
subject's `private_commit` becomes `evaluator_tree`; the stand-in's buttons and polling use REST
calls, not `gh`. New: refusal code `review_failed`, settings `evaluation.noise_run`,
`evaluation.keep_hidden_outputs_gib` and `project.test_paths`, `extend_pool`'s `review_node_hours`, ids `HW-` and
`C-<P>-R<k>`, `stop_reason` `budget_review`, `planted.failed`'s `data.reason`. `budget.review`'s
test-lab value goes from 2 to 6.

## Changelog: revision 7 (Phase 3 plan S0, 27 Dec 2026)

Source: `docs/notes/plans/phase3.md`, Sec. 4.2, package S0, on its recommendations while the owner has not answered
Q-P3-1 to Q-P3-6. The owner answered Q-P3-1 to Q-P3-5 on 27 Dec with the recommendations, so D-223 to D-229 bind;
Q-P3-6 follows the lead's ruling (away mode is tested live).

| Source | Change | Sections |
| --- | --- | --- |
| S0 item 1 | `amend_item` for problems, directions and idea cards; `write_problem_statement` only creates (D-223) | 5.2 |
| S0 item 2 | Gate 10's `waiting_for: direction_change` for the touched approaches (D-224) | 5.3 |
| S0 item 3 | Request status `over_allowance`, apart from D-109's `held` (D-225) | 3.3, 5.2 |
| S0 item 4 | Meeting turn order; agent id `skeptic-<M-id>-r<round>` (D-226) | 0, 10, 12 |
| S0 item 5 | Meeting threads: lab-managed `discussion` threads linked by `thread_id` (D-227) | 10, 12 |
| S0 item 6, Q-P3-2 (a) | Gate 8a for every refinement; `refines` may name an accepted candidate (D-228) | 2.3, 3.3, 5.3, 5.5.4 |
| S0 item 7 | The Phase 4 page list (D-229) | 7 |

**Names that are new:** tool `amend_item`; status `over_allowance`; `waiting_for: direction_change`; agent id
`skeptic-<M-id>-r<round>`; pages `/findings`, `/library`, `/plan`, `/meetings/<M-id>`; the query parameter `q`.

## Changelog: revision 7, the deferred items as built (29 Dec 2026)

Source: the owner's instruction of 29 Dec, which reversed Q-P3-3 (`docs/notes/questions/answered.md`). Each row is an "as built"
text beside the rule it carries out; the lead's own readings are named there and asked as Q-PG-1 to Q-PG-5.

| Source | Change | Sections |
| --- | --- | --- |
| D-264 | `approach_stop` (decision kind, console form `/stop_approach`); usage and the student count on the Agents page | 3.4, 7 |
| D-265 | `move` record with `keeps_session`, `notes_due`, `noted`; `propose_move` once a report waits for the professor's mark; the handoff note owed after a move | 3.3, 5.2, 8 |
| D-266 | `set_waiting` as built: decision before record, `problem_age`, events `problem.waiting` and `waiting.review` | 5.2, 8 |
| D-267 | `nominate_candidate(problem=)`: one nomination for each other problem; the refund's amount, cap and timing | 2.3, 5.2 |
| D-268 | `write_direction` and `write_idea_card` for the postdoc; `communication.postdoc_batch_minutes`; `postdoc_in_session` | 2.3, 3.3, 5.2 |
| D-269 | Figures as SVG (`figures` accepted); one away summary; decision kind `priority`, `professor_priorities`, `priorities.changed` | 3.1, 3.4, 5.2, 7, 8, 10 |

**Names that are new:** tools `propose_move`, `answer_move`, `set_waiting` (built); record `move` (`MV-id`); decision kinds
`approach_stop`, `priority`; events `move.proposed`, `move.answered`, `problem.waiting`, `waiting.review`, `priorities.changed`;
setting `communication.postdoc_batch_minutes`; answer key `postdoc_in_session`; `lab_state` key `professor_priorities`; console
forms `/stop_approach`, `/priority`, `/waiting`; the digest id form `D-<date>-away-<HHMMSS>`.

## Changelog: revision 7, a finished problem (31 Dec 2026)

Source: the professor's day of the first graduation run (check G6), where the stand-in waited for a report that finishes
the problem and none could come (D-279; asked as Q-GRAD-9).

| Source | Change | Sections |
| --- | --- | --- |
| D-286 | Ten small items: a refused command shows only a sentence the lab wrote for a person, and the settings form never shows why a reload was refused; `lab_git` never looks above its folder; the objection window is held while a finish request is open; a closing report of an approach that ran no trial can be accepted; one handoff note per problem, recorded in the lab's own state; report tables, a digest's read mark and the meaning of a meeting decision on the console | 2.1, 5.2, 5.4, 5.5, 7, 9 |
| D-285 | A memo counts as read only when a `digest_read` decision names that memo or a later one (`records.unread_memos`), so a digest marked read hides no memo; an approach's page has a block per candidate for checking it by hand, with the code change from the baseline commit; an agent whose session record cannot be read has a row on the Agents page; `lab_git` takes a time limit and a size limit, and `rread` has the operation `diff` | 3.3, 5.2, 7, 9 |
| D-284 | Console, from the stand-ins' reports of runs 1 and 3: audit outcomes in report headings; answered questions and read or empty memos leave "Needs you"; every agent text shown with placeholders filled, and an unreleased candidate's placeholder carries a note; a POST without a session is answered 401 with the lost text; `write_handoff` is refused during a hidden evaluation of the student's candidate also for an ended approach | 5.2, 7 |
| D-283 | A professor's stop (`approach_stop`) and a refinement reversal end the approach, as a rejecting mark or an approved closing report does: one rule, `records.approach_ends`; the student writes its handoff note without a closing report and is replaced | 5.2, 7 |
| D-279 | An approved closing report ends its approach only. A problem is finished by the professor's approval of a `problem_finished` request that the postdoc files with `finish_problem`; a finished problem refuses a new approach note; `report.accepted_by_postdoc` is urgent only for a failed audit | 3.3, 3.4, 5.2, 8 |

**Names that are new:** tool `finish_problem`; approval subject type `problem_finished` (restored; review W8 had removed it).
