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
sections (notebook records, digest, meetings, approval marks, console login, originator
values, events and pings, what `/lab` loads, the known open details, and the build-effort
estimate) are drafts with their open points listed in Section 12; they are finished before
WP10.

**Revision 1** answers the adversarial review
(`docs/notes/research/2026-12-13_review_interface_spec.md`, findings F1 to F19) under the
lead's rulings. The changelog at the end maps each finding to the section that changed and
lists what was not adopted.

Decisions D-001 to D-021 (`docs/notes/decisions/log.md`) bind this document. Where an open
question in `docs/notes/questions/open.md` decides a rule, the question's recommendation is
followed and the rule is marked **provisional (Q-id)**. Where a consistency-pass item
(`docs/notes/research/2026-12-13_plan_consistency_pass.md`, "C-nn") touches a rule, it is
adopted unless Section 11 says otherwise.

Two facts from the decision log shape WP2a: the_lab.api's job callbacks are removed, so
job state comes from the aggregate scheduler query and per-trial state from files the job
script writes (D-021); and the test problem is split into public code in
`examples/poisson1d/` and private material in `private/test-lab/` (D-019).

Seven choices shape everything else and are listed first for review at the end
("Decisions to review first"):

1. One lab-side process is the single writer of lab files, guarded by a lock record on home.
2. Every lab-side read of a file an agent or a trial could have written follows one rule,
   **R-READ** (Section 9), and the commit fetch runs in a throwaway container.
3. No path of the private repository is bind-mounted into any container; the lab copies the
   minimum each run needs into that run's folder (an amendment of D-013 for the owner).
4. Two the_lab.api servers per lab instance: one agents can reach, one for hidden runs.
5. One trial state machine with no Slurm requeue; retries are new trials.
6. Every number that leaves lab state toward an agent passes one filter, **R-VIEW**
   (Section 3.4): hidden runs show only a verdict and a rounded overall score.
7. Approvals are decision-log entries bound to the hash of the request they approve.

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
| Ids | `<prefix>-<zero-padded integer>`, allocated by the single lab writer as 1 + the largest existing id of that kind. Prefixes in Section 3.2. Runs on the hidden server are numbered `H-000001` in their own sequence, so gaps in the `T-` sequence reveal nothing about hidden runs. **Proposed** |
| Agent ids | `postdoc`; `student<slot>-g<generation>` (slot 1 to 8; a fresh student on the same slot gets the next generation, Plan L757); `skeptic-<target id>`; `reviewer-<RV id>`; `investigator-<IV id>`; `standin` (test labs only). **Proposed** |
| Text encoding | UTF-8, LF line ends. Markdown records use YAML frontmatter between `---` lines |
| Paths in configuration | Absolute. No `~`, no environment variable and no other expansion. **Proposed** |
| Paths in records | Relative to the root they belong to (notebook, library, scratch), never absolute, so a lab can move to another node or user (checklist B2 "Avoid") |

## 1. Processes, layout and mounts [WP2a]

### 1.1 Processes on the login node

| Process | Runs as | Listens on | Notes |
| --- | --- | --- | --- |
| `autoresearch serve` (lab manager, proxy, lab tools, console, pinger, digest builder) | The owner, outside every container, in the lab's tmux session, launched by `autoresearch start` (Section 7) | One Unix socket per agent, the console socket | **Proposed:** one asyncio process, so it is the only writer of every lab file and needs no lock on lab files; the one shared file lock is the Slurm query budget (Section 4.2). A lock record on home stops a second copy on any node (Section 9). No language model inside it (Plan L1356) |
| the_lab.api server, "visible" | Owner, outside containers | `<sockets>/thelab.sock` via `uvicorn the_lab.app:app --uds` (audit §3; SP-uds confirms) | Holds agents' trials, ideas, threads. Reached by agents only through the proxy |
| the_lab.api server, "hidden" | Owner, outside containers | `<sockets>/thelab-hidden.sock` | **Proposed.** Holds every lab-launched run whose details agents must not see: full evaluation, locked test, and runs of the private known-answer and planted methods (D-019). Never proxied. Reason: the_lab.api's list, compare, orient and chart routes would otherwise return hidden runs' metrics and logs to agents, and filtering about 30 read routes is fragile. One server per repository (`private_app.py:64-74`), so it has its own lab-owned clone. **Cost:** a second server process (its memory is measured in S5), a second clone and bare repository, a second poller in the Slurm budget (Section 4.2), one more fetch per candidate, and a second re-attach at cold start. Agents register only on the visible server |
| Agent containers | podman-hpc, one per agent session (Plan L611) | Nothing | Started by `serve` with `env -i` and the site's flags (D-009) |
| Trial and hidden-run containers | podman-hpc inside Slurm job steps on compute nodes | Nothing | `--network=none` (D-009) |
| Scorer and fetch containers | podman-hpc on the login node, started by `serve`, one at a time | Nothing | `--network=none`. The scorer runs here, not in a Slurm job (Section 4.1, "Scorer") |
| tmux | Owner | `<sockets>/tmux.sock` (`tmux -S`) | tmux only, never screen (C-54) |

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
| `<pa>/hegazy_lab/` | home | Public repository: code, role pack, record templates, managed-settings template, lab hook scripts, the trial launcher, the trusted preamble | Developers | `serve` at start; some files are mounted read-only into containers (Section 1.3) |
| `<pa>/private/<lab>/` | home | Private git repository (D-013): `lab.yaml`, `acceptance/` (rule text, ranking system), `evaluator/` (full-evaluation scoring code), `hidden/` (selection and locked cases with references, hidden parameter ranges, or hash manifests of large files, Plan L1033), `methods/` (private known-answer and planted methods, D-019). For the test lab this is `private/test-lab/` | Owner (stand-in for the test lab) | `serve` only. No container mounts any path in it; `serve` copies the minimum a run needs into that run's folder (Section 1.3) |
| `<pa>/private/<lab>/secrets/` | home | `console_password.scrypt`, `console_key`, `thelab_admin`, `slack_webhook`, `github_token` (Phase 2). Git-ignored, mode `0700` (C-41) | Owner | `serve` only |
| `<pa>/private/secrets/claude_token` | home | The Claude token made with `claude setup-token`, mode 600, shared by the owner's lab instances (provisional, Q-SEC-1) | Owner | `serve` only |
| `<pa>/private/<lab>/state/` | home | Lab state: `serve.lock`, `events.jsonl`, `runs/`, `approvals/`, `sealed/`, `agents/` (resume records, proxy tokens), `candidates/`, `proxy/refused.jsonl`, `pings_sent.json`. Git-ignored | `serve` only | `serve` |
| `<pa>/private/<lab>/backups/` | home | Nightly dated copies of `.the_lab/` (both servers) and `state/`, used only by `autoresearch restore` (C-20). Git-ignored | `serve` | Restore command |
| `<pa>/private/sites/<site>.yaml` | home | Site file (Section 2.2), shared by every instance at the site (C-37). Its own small git repository | Owner | `serve` |
| `<pa>/notebooks/<lab>/` | home | Lab notebook git repository, one per instance (C-53): every markdown record of Section 3, `decisions.jsonl` | `serve` only (Plan L561) | Agents (read-only mount), console, owner |
| `<pa>/library/` | home | Library git repository, shared by all projects: `references.bib`, `evidence/` | `serve` (library tools) | Agents (read-only mount) |
| `<sa>/podman/` | scratch | podman-hpc squashed images. Every podman-hpc call runs with `SCRATCH=<sa>/podman` (D-009) | podman-hpc | podman-hpc |
| `<sa>/labs/<lab>/project/` | scratch | Lab-owned clone of the project repository; `THE_LAB_REPO` of the visible server; holds `.the_lab/` | the_lab.api; `serve` (git with hooks off; the fetch container of gate 3) | Visible server |
| `<sa>/labs/<lab>/project-hidden/` | scratch | Same, for the hidden server. Gets commits only from `project/` | Hidden server, `serve` | Hidden server |
| `<sa>/labs/<lab>/mirror.git` | scratch | Bare mirror of `main`, `pending` and every approach branch the lab has fetched. Agents fetch from it (Section 5.4) | `serve` | Agents (read-only mount) |
| `<sa>/labs/<lab>/bare/{visible,hidden}.git` | scratch | the_lab.api `git_repo_path` per server (default under `$HOME`, `executors/slurm.py:169-171`; not namespaced by instance, `:313-320`) | the_lab.api | the_lab.api |
| `<sa>/labs/<lab>/jobs/{visible,hidden}/` | scratch | the_lab.api `remote_base`. Job folder `<remote_base>/<instance id>/<label>/` with checkout `worktree/` (`executors/slurm.py:305-311`, `:836-838`). Never mounted into any container, because `wrapper.sh` holds the job token (Plan L616) | the_lab.api, job script | `serve` |
| `<sa>/labs/<lab>/trials/<T- or H-id>/` | scratch | One folder per trial (Section 4.1): `inputs.json`, staged copies, `started`, `exit`, logs, `out/`, `score/` | `serve`; job script; trial container (own `out/` only); scorer (own `score/result/` only) | `serve` under R-READ |
| `<sa>/labs/<lab>/claude-code/` | scratch | `managed-settings.json` and an empty `managed-settings.d/`, generated by `serve` at every start from the public template (Section 1.4) | `serve` | Agent containers (read-only mount at `/etc/claude-code`) |
| `<sa>/labs/<lab>/agents/<agent id>/clone/` | scratch | The agent's own clone (Plan L612), origin = `mirror.git` | Agent | Fetch container only (gate 3) |
| `<sa>/labs/<lab>/agents/<agent id>/home/` | scratch | The agent's `$HOME` in its container: `.claude/` (session files, needed for resume), `.lab/usage.json` (status-line reading) | Agent | `serve` under R-READ (usage reading, untrusted, Plan L849) |
| `<sockets>` = `/tmp/ar-<16 hex>/` | node-local tmpfs | `thelab.sock`, `thelab-hidden.sock`, `console.sock`, `tmux.sock`, `slurm_budget`, `env/` (transient container env files), `agents/<agent id>/proxy.sock`, `standin/` (test labs) | `serve`, servers, tmux | Owner over SSH forwarding; each agent its own socket folder only |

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

The folder is node-local, because the lab runs on one named login node, Unix sockets on
shared filesystems are not tested here, and a cold start on another node recreates every
socket. Containers have their own `/tmp`, so host `/tmp` is unseen
(`docs/sites/perlmutter.qmd` §3, measured).

### 1.3 Container mounts

Every container is started from `env -i` with only the site file's `containers.base_env`
plus the variables listed, and with only the mounts listed (D-009; podman-hpc otherwise
mounts home or scratch from environment variables, `docs/sites/perlmutter.qmd` §3).

**Rule for private material (amends D-013; needs the owner's approval).** D-013 says the
private repository is "mounted into no container". It stays that way: no path under
`<pa>/private` is bind-mounted into any container. A run that needs private material gets a
copy of the minimum it needs, made by `serve` into that run's own folder under
`<sa>/labs/<lab>/trials/<id>/` just before the run, and removed after it. Secrets reach
containers only through podman's `--env-file` (read on the host, so not a mount and not on
the command line). Copies are never made for a container that runs an agent's commit,
except the hidden cases' **inputs** (never references) that a full evaluation exists to
run on (Plan L238). **Proposed**; recorded as a decision once the owner approves.

| Container | Mount (host → container) | Mode | Environment and flags |
| --- | --- | --- | --- |
| Agent (student, postdoc) | `agents/<id>/clone` → `/work` | rw | `--env-file <sockets>/env/<id>.env` holding `CLAUDE_CODE_OAUTH_TOKEN` (SP-cli) and `THE_LAB_PASSWORD` (the proxy token; the bridge and CLI send user and password as Basic auth, audit §4 item 4). `serve` writes the file with mode 600 just before `podman-hpc run` and deletes it once the container runs. Also `HOME=/home/agent`, `THE_LAB_API_URL=http://127.0.0.1:8000`, `THE_LAB_USER=<agent id>`. No secret is passed with `-e`, because the podman-hpc command line is visible in `ps` (build order WP3b-1). Rotating either token needs a container restart. Plan L625: treat the Claude token as uploadable |
| | `agents/<id>/home` → `/home/agent` | rw | |
| | `<sockets>/agents/<id>/` → `/run/lab/sock/` | ro if S11 shows `connect()` works through a read-only mount, else rw (the folder holds only the socket) | |
| | `<sa>/labs/<lab>/claude-code/` → `/etc/claude-code/` (the whole folder: `managed-settings.json` and the empty `managed-settings.d/`) | ro | Plan L602; SP-cli found both names under `/etc/claude-code` in Claude Code 2.1.336 |
| | `<pa>/hegazy_lab/<hooks folder>` → `/opt/lab/hooks/` | ro | Lab hooks and the status-line script |
| | role file of the agent's role from the role pack → `/opt/lab/role.md` | ro | `--append-system-prompt-file` (SP-cli) |
| | `<pa>/hegazy_lab/<mcp file>` → `/opt/lab/mcp.json` | ro | The two MCP servers of Section 1.4 |
| | NERSC guard hook script → its original absolute path | ro | Perlmutter only (C-21) |
| | `<pa>/notebooks/<lab>` → `/lab/notebook` | ro | **Proposed** |
| | `<pa>/library` → `/lab/library` | ro | **Proposed** |
| | `mirror.git` → `/lab/mirror.git` | ro | **Proposed** |
| | public training data named by the problem statement → `/data` | ro | Only when a problem needs it (Plan L625) |
| Skeptic | As agent, but `/work` is a fresh clone at the audited commit, and no `/data` unless the problem has public data | rw | Gets working-evaluation files and rounded full results only (C-26) |
| Reviewer | As agent; `/work` is a fresh clone on branch `review/<RV id>` at the head of the range | rw | |
| Investigator | As agent without a `/work` clone of agent code; no hidden material (C-26). Reaches saved outputs only through the what-if tool | — | |
| Stand-in professor (test labs) | `<pa>/notebooks/<lab>` → `/lab/notebook` (ro); `<sockets>/standin/` → `/run/lab/standin/` (console socket, postdoc relay socket); `<sa>/labs/<lab>/standin/inbox` → `/lab/inbox` (ro) | | provisional (Q-PLAN-3) |
| Trial (any kind) | `jobs/.../<label>/worktree` → `/work` | ro | `HOME=/tmp`; `--network=none`; GPU flag from the site file; command `<entry[0]> /opt/lab/run_trial.py` (Section 4.1) |
| | `trials/<id>/inputs.json` → `/run/lab/inputs.json` | ro | Written by `serve` (gate 2); no agent string reaches a shell script |
| | `<pa>/hegazy_lab/<launcher>` → `/opt/lab/run_trial.py` | ro | |
| | `trials/<id>/out` → `/out` | rw | The only writable path |
| | public data → `/data` | ro | When the template names data |
| | `trials/<H-id>/cases/` → `/cases` | ro | Kinds `full_eval` and `locked_test` only: copies of the hidden case **inputs** the run needs, never references |
| | `trials/<H-id>/methods/` → `/private`, on `PYTHONPATH` | ro | Kind `planted` only, which runs the problem's baseline commit and never an agent's commit (Section 3.4). Copies of the method files that run names, loaded by `_target_` (D-019) |
| Scorer | `trials/<id>/out` → `/in` | ro | `--network=none` (Plan L620-623). The scorer reads `/in` under R-READ |
| | `trials/<id>/score/eval/` → `/eval` | ro | Copy of the working evaluator at its pinned commit (`git archive` from the lab clone), or of `private/<lab>/evaluator` for hidden kinds |
| | `trials/<id>/score/refs/` → `/refs` | ro | Hidden kinds only: copies of the references of the cases that run used |
| | `trials/<id>/score/result/` → `/result` | rw | The scorer writes one file; `serve` validates it and writes the score record (Section 3.4) |
| Fetch (gate 3) | `agents/<id>/clone` → `/src` | ro | Agent image, `--network=none`, `env -i` plus `HOME=/tmp`, `GIT_CONFIG_NOSYSTEM=1`, `GIT_CONFIG_GLOBAL=/dev/null` (Section 5.3, gate 3) |
| | `<sa>/labs/<lab>/project` → `/dst` | rw | |

Nothing else is mounted. In particular no container mounts any path under `<pa>/private`,
a job folder, another agent's folders or `trials/` folders, the the_lab.api sockets, or
`<sockets>/tmux.sock`. Hidden runs' outputs (`trials/<H-id>/out`) are mounted only into
their own scorer.

### 1.4 Agent image and Claude Code settings

C-21 asks the specification to answer each point; the answers are **Proposed** and are
proven by SP-agent and S12.

| Item | Value |
| --- | --- |
| Base | `python:3.12-slim` (used in the container-wall test, D-009), pinned by digest in `lab.yaml` `agents.image` |
| Contents | `git`, `socat` (the forwarder; SP-fwd checks that another container cannot reach it), Claude Code at `agents.claude_code_version` (SP-cli checked 2.1.336; pin it, because a version that does not know a managed key ignores it silently, SP-cli), Python 3.10 or later with the_lab.api at `3641d23` (the bridge needs 3.9 or later and `the-lab wait` needs the full package, audit §7), the lab's tool client `autoresearch-tools`, `/usr/bin/python3` for the NERSC hook. No token, key or lab path is baked in. The same image serves the fetch container |
| Per-agent Claude folder | `~/.claude` lives in the mounted agent home, so `claude --resume` finds the session after the container is recreated (SP-agent tests this) |
| Mounted, not baked | Managed settings, lab hooks, role file, MCP file, NERSC guard hook (Section 1.3), so one image serves every role and site |
| IPv4 | `/etc/gai.conf` prefers IPv4 (D-009) |
| Entrypoint | Starts `socat TCP-LISTEN:8000,bind=127.0.0.1,fork UNIX-CONNECT:/run/lab/sock/proxy.sock` (audit §3: the bridge and CLI speak TCP only), then `exec claude --permission-mode=auto --model=<id> --effort=<level> --append-system-prompt-file=/opt/lab/role.md --mcp-config=/opt/lab/mcp.json --strict-mcp-config --setting-sources=<value> [--resume=<session id> --system-prompt-snapshot=off]` (flags from SP-cli; the `=` form is required, audit §1). A resumed session gets `--system-prompt-snapshot=off`, because otherwise it keeps the first system prompt until it compacts, so a changed role file would not reach it (SP-cli, "Not shown here") |
| MCP servers | `the_lab` (the_lab.api bridge, which builds its tools from the proxy's filtered `/openapi.json`, `lab_api_mcp.py:113-177`) and `lab` (`autoresearch-tools`, which builds its tools from `GET /lab/v1/tools`, so the image need not change when a tool changes). `--strict-mcp-config` makes these the only MCP servers, so a `.mcp.json` in `/work` is ignored |

**Managed settings** (`/etc/claude-code/managed-settings.json`). The keys Plan L602
requires, plus the lab's hooks:

| Key | Value | Source |
| --- | --- | --- |
| `allowManagedHooksOnly` | `true` | Plan L602 |
| `crossSessionInbound` | `"refuse"` | Plan L602 |
| `permissions.deny` | `["SendMessage", "ListAgents"]` | Plan L602 |
| `hooks` | NERSC's site hook (C-21); `PostToolUse`, `Stop` and the `SessionStart` hook for the `compact` source, each a command under `/opt/lab/hooks/` (Section 5.4) | Plan L602; Section 5.4 |
| `statusLine` | Command `/opt/lab/hooks/status_line`, which writes `~/.lab/usage.json` | Plan L848 |

SP-cli found each key name in the 2.1.336 binary but did not test behaviour. The exact JSON
shapes are fixed by WP3b-1 against the pinned version.

**Project files arriving from peers' branches** (`.claude/`, `.mcp.json`, `CLAUDE.md`,
`CLAUDE.local.md`). Three layers keep them from taking effect:

1. `--setting-sources` excludes `project` and `local`. If SP-agent shows that an empty value
   is accepted, it also drops `user`, whose file lives in the agent-writable home.
2. `--strict-mcp-config` ignores `.mcp.json`; `allowManagedHooksOnly` ignores hooks from any
   other settings file.
3. Gate 3 refuses any fetched commit that adds or changes these paths at any depth (Section
   5.3), so they never reach `mirror.git`. This also covers `CLAUDE.md`, which
   `--setting-sources` may not govern.

**For SP-agent (WP3b-2) to verify**, in a real session in the container:

1. The managed file is honoured from the read-only folder mount, and writing a file into
   `/etc/claude-code/managed-settings.d/` from inside the container fails. If any other
   path that Claude Code reads with managed precedence is writable, the agent container
   gets `--read-only` with a tmpfs for `/tmp`.
2. `allowManagedHooksOnly`, `crossSessionInbound` and the deny entries behave as Plan L602
   assumes.
3. Which `--setting-sources` value excludes project settings, whether an empty value is
   accepted, and whether `CLAUDE.md` in `/work` is still loaded.
4. `--strict-mcp-config` ignores a `.mcp.json` in `/work`.
5. `--resume` with `--system-prompt-snapshot=off` picks up a changed role file.
6. podman-hpc passes `--env-file`, and the token works from `CLAUDE_CODE_OAUTH_TOKEN`.
7. The status-line script receives `rate_limits`.

### 1.5 the_lab.api files the lab owns [WP2a]

| File | Rule |
| --- | --- |
| `.the_lab/preamble.sh` in both lab clones | Required. The create route wraps every script with a `source .the_lab/preamble.sh` block (`routes/experiments.py:192`, `deps.py:82-96`), and the executor refuses to submit without a trusted preamble in the server's repository (`executors/slurm.py:429-436`), then copies it over whatever the experiment's commit ships (`:437-460`). `serve` writes it at every start from the public repository (fixed content, at first a comment only), overwriting what is there. Gate 3 also refuses commits touching `.the_lab/` |
| `.the_lab/instance.id` in both lab clones | Written by `serve` before a server's first start: `<lab>` for the visible server, `<lab>-hidden` for the hidden one. Otherwise the server creates a random 8-hex id (`store.py:143-151`), which then names the job folders (`executors/slurm.py:306-311`). WP4 checks that the_lab.api accepts these values |

## 2. Configuration [WP2a]

### 2.1 Rules

| Rule | Detail |
| --- | --- |
| Two files | The site file `<pa>/private/sites/<site>.yaml` holds center facts shared by every instance at that site (C-37). `<pa>/private/<lab>/lab.yaml` holds everything about one instance. No key appears in both |
| How the lab finds them | The private repository path is the one command-line argument: `autoresearch start <pa>/private/<lab>`. `lab.yaml` is read from there and names the site file. **Proposed**, departing slightly from D-013 ("the location is a lab.yaml setting"), because a file cannot usefully name its own folder; other users still choose their own path |
| Validation | Both files are pydantic models with `extra="forbid"`; unknown keys, missing keys and wrong types fail at start or reload, naming the key. `null` placeholders that the lab needs (for example `acceptance.delta` before it is measured) stop the start with a list of what is missing |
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
| `max_queries_per_minute` | float, Slurm commands from the login node per minute, averaged over 5 minutes, all commands of both servers and the lab together | 2 | Plan L910; C-24. Enforced by one budget (Section 4.2) |
| `poll_seconds` | int, interval of each the_lab.api server's aggregate `squeue --me` (P4 patch) | 180 | **Proposed**: fits the budget of Section 4.2 |
| `sacct_minutes` | int | 60 | C-24 |
| `job_python` | absolute path to Python ≥ 3.10 on compute nodes | `<sa>/python/.../bin/python3.12` | audit §2 "Python in jobs" |
| `containers.tool` | `podman-hpc` or `apptainer` | `podman-hpc` | Plan L603 |
| `containers.podman_scratch` | path | `<sa>/podman` | D-009 |
| `containers.base_env` | map | `{HOME: /tmp, PATH: /usr/bin:/bin}` | D-009 |
| `containers.agent_flags` | list[str] | `["--network=pasta:--map-guest-addr,none"]` | D-009 |
| `containers.trial_flags` | list[str] | `["--network=none", "--gpu"]` | D-009; GPU flag verified in S14 |
| `containers.scorer_flags` | list[str] | `["--network=none"]` | D-009; also used by the fetch container |
| `login.node` | str | the named login node (private file only) | Plan L724 |
| `login.memory_gib` | float | 30 | PM report T2c; C-70 |
| `site_hook` | path or null | NERSC guard script path | C-21 |

Running two instances at one site shares the Slurm command budget. Until a second instance
runs at a site, one instance uses the whole budget; a split rule is **Open**.

### 2.3 `lab.yaml` schema

Settings the plan names keep the plan's name. Settings named here are **Proposed** with the
default shown. A blank "From phase" means Phase 1.

**Identity and paths**

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `schema_version` | int | 1 | |
| `lab.name` | str | `HegazyLab` | Display name (D-002, provisional Q-NAME-1) |
| `lab.instance` | str `[a-z0-9-]+` | — | Instance id used in paths, container names and the_lab.api `instance.id` (Section 1.5) |
| `lab.site` | str | — | Must match a site file |
| `lab.professor` | `professor` or `stand_in` | `professor` | `stand_in` enables the test-only routes (provisional Q-PLAN-3) |
| `lab.phase` | int 1..5 | 1 | Build phase (Plan L1272). Selects the Phase 1 placeholders of Section 4.3 (C-33) and which sections are required (Section 2.1). Raised by the owner when the phase's tools exist |
| `paths.site_file` | absolute path | — | |
| `paths.scratch` | absolute path | — | `<sa>/labs/<lab>` |
| `paths.notebook` | absolute path | — | |
| `paths.library` | absolute path | — | |

The sockets folder is not a setting; it is chosen at start (Section 1.2).

**Project and templates**

| Key | Type | Meaning |
| --- | --- | --- |
| `project.repo` | str (URL or path) | Source of the lab-owned clones |
| `project.main_branch` | str | Default `main` |
| `project.working_evaluator` | {path: str, commit: sha} | Visible evaluation code pinned for the scorer (Plan L705) |
| `project.protected_files` | list[glob] | Files no fetched commit may change; checked at gate 3 (Plan L181). Added to the fixed list of gate 3 |
| `templates.<name>.entry` | list[str] | Command run in the trial container, programs by absolute path (C-72). `entry[0]` must be the trial image's Python, which also runs the lab's launcher (Section 4.1) |
| `templates.<name>.image` | str | Trial image, pinned by digest |
| `templates.<name>.overridable` | list[glob] | Hydra keys and config groups an agent may override. A group choice such as `model=fourier_multi` selects a committed config file, whose `_target_` code review sees (the public entry point loads its model by `_target_`, D-019). `hydra.*`, `*._target_` and the seed and step keys are never overridable by agents. Lab-launched kinds (`baseline`, `noise`, `planted`, Section 3.4) may override any key |
| `templates.<name>.seed_key` | str | Hydra key the lab sets from `seeds` |
| `templates.<name>.steps_key` | str | Hydra key the lab sets from the approach note's `trial_steps` |
| `templates.<name>.max_steps` | int | Plan's `budget.trial.steps`, kept per template because step counts differ between templates. A longer trial needs a new approach note (Plan L901) |
| `templates.<name>.seconds_per_step` | float or null | Measured on the baseline (C-25); start refused while null |
| `templates.<name>.walltime_margin` | float | 0.5: requested walltime = steps × seconds_per_step × (1 + margin) + 5 minutes |
| `templates.<name>.outputs` | {format: `npy`\|`safetensors`\|`hdf5`, files: list[glob], max_bytes: int = 2 GiB} | What the scorer accepts (Plan L620; Section 4.1) |
| `templates.<name>.data` | list[path] | Public data mounted at `/data` |

**Agents and models**

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `students.count` | int 1..8 | 2 | Plan L56; owner default 2 (D-011). The console shows it and does not set it (C-59) |
| `students.max_jobs` | int | 2 | Jobs a student launched itself, queued or running. Lab-launched jobs have no lab-side count (D-014). Replaces the plan's `sites.<site>.max_jobs` |
| `jobs.total_max` | int or null | 4 during the build, null afterwards | Every Slurm job of the instance, queued or running, lab-launched included (D-020). Trials past the cap stay `pending` in the pending list (D-014). Students' own jobs and lab jobs share it first come, first served, except that a candidate's challenger and current-best jobs are submitted together or not at all (**Proposed**) |
| `agents.permission_mode` | `auto` | `auto` | Plan L64; passed as `--permission-mode=auto`. Other values are refused until reviewed |
| `agents.image` | str | — | Agent image by digest |
| `agents.claude_code_version` | str | — | Pinned Claude Code version (Section 1.4) |
| `agents.profile` | str | `testing` | Active profile (Plan L819) |
| `agents.profiles.<name>.<role>` | {model: full id, effort: `low`\|`medium`\|`high`\|`xhigh`\|`max`} | — | Roles: `postdoc`, `student`, `skeptic`, `reviewer`, `investigator`, `stand_in` (C-56). Full model ids only (Plan L821); a profile missing a role is refused |
| `agents.overrides` | map from role or agent id to {model, effort} | `{}` | Plan L820 |
| `agents.supported_models` | list[str] | `[claude-opus-5-5, claude-sonnet-5-5, claude-haiku-5-5, claude-fable-5-2]` | Ids accepted for auto mode (Plan L823); anything else is refused at start |

**Budgets** (Plan L899-911)

| Key | Unit | Test-lab value | At the limit | From phase |
| --- | --- | --- | --- | --- |
| `budget.approval.per_trial` | node-hours, reserved share | 0.5 | Trial waits for approval | |
| `budget.approval.per_batch` | node-hours, reserved | 2 | Batch waits | |
| `budget.approval.per_student` | node-hours | 8 | Allocation waits | |
| `budget.problem.default` | {node_hours, trials, days} | {10, 2000, 7} | New trials on the problem pause; postdoc may extend up to the ceiling | |
| `budget.problem.ceiling` | {node_hours, trials, days} | {20, 4000, 14} | Beyond it only the professor; exceeding it is a direction change (C-16) | |
| `budget.problem.full_evals` | count of candidates | 10 | Section 10 | |
| `budget.project.<site>` | node-hours | the test's ceiling from the owner (C-40; start refused while null) | New trials at the site pause, owner pinged | |
| `budget.lab_checks` | node-hours per problem | 2 | Planted and known-answer runs (kind `planted`) wait; owner pinged. Never shown to agents (review F6) | |
| `budget.review` | node-hours per problem | 2 | Code-review tests and skeptic re-runs charge here (Plan L788) | 2 |
| `budget.unseen_refinement_share` | share of the problem's node-hours | 0.2 | Section 5.3, gate 8; provisional (Q-PLAN-2) | 3 |
| `budget.checkpoint_share` | share of the student's allocation | 0.25 | Checkpoint due (C-19) | 2 |
| `budget.professor_share_cut` | share | 0.25 | Cutting a professor-originated idea's share by more than this is a direction change (Plan L292) | |

**Packing, usage, acceptance and evaluation**

| Key | Type | Default | Meaning | From phase |
| --- | --- | --- | --- | --- |
| `packing.wait_minutes` | int | 5 | Plan's `sites.<site>.pack_wait`: a part-filled batch is held this long (Plan L883) | |
| `usage.pause_at` | percent | 95 | Plan L911; the rule below | |
| `usage.max_reading_age_minutes` | int | 30 | Older readings ignored; no fresh reading → alert, agents stay paused (Plan L851) | |
| `usage.resume_stagger_minutes` | int | 5 | Agents resume one at a time after an unpause (Plan L850) | |
| `usage.lab_reading` | `sdk_usage` or `none` | `sdk_usage` | The reading `serve` takes itself (C-23). With `none`, only the owner's `resume` unpauses | |
| `acceptance.primary_score` | {name: str, lower_is_better: true, positive: true} | — | Eq. (1) needs positive, lower-is-better scores (C-10) | |
| `acceptance.delta` | float, log units | null until measured (Plan L1372) | Smallest improvement that counts; also the rounding step of scores shown to agents (C-11) | |
| `acceptance.alpha` | float | 0.05 | Per-problem false-acceptance rate | |
| `acceptance.seeds` | int, k | 10 | Seeds per arm for a candidate batch | |
| `acceptance.test` | `welch` or `bootstrap` | `welch` | provisional (Q-STAT-1 (a)); needs a `test` argument added to `autoresearch/acceptance.py` | |
| `acceptance.min_bootstrap_seeds` | int | 8 | Used only when `test: bootstrap` (`acceptance.py:59`) | |
| `acceptance.key_finding_se_multiple` | float | 2 | Automatic key-finding margin = max(delta, this × standard error of the difference of two k-seed means, log units) (C-48) | 2 |
| `evaluation.selection_max_uses` | int | 20 | Full evaluations before selection cases are replaced (C-9) | |
| `evaluation.locked_uses_per_idea` | int | 1 | Plan L1042 | |
| `evaluation.locked_max_uses` | int | 10 | Per project; then the locked set is replaced or the project declares it cannot be (C-9) | |
| `evaluation.overfit_gap` | float, log units, or null | null until the stand-in sets it (Plan L1325) | Working-minus-full gap that flags a candidate to the skeptic | 2 |
| `evaluation.scorer_timeout_minutes` | int | 10 | A scorer run longer than this is killed and counts as a scorer error (Section 4) | |
| `screen.seeds` | int | 3 | Plan L225 | |
| `screen.engineer_rounds` | int | 2 | Plan L227 | |
| `refinement.candidates_per_round`, `.max_rounds`, `.stop_after_successes` | int | 2, 4, 4 | Plan L296 | |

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
4. **Dispute.** When the lab's own reading is more than 10 percentage points below the reading
   that caused a pause, `serve` raises `usage.reading_disputed`, naming the agent whose
   file it was.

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
| `communication.message_max_chars` | 4000 | Any the_lab.api message from an agent (protects `messages.json`, audit §1) | |
| `communication.key_finding_response_hours` | 24 | Seal deadline for responses (Plan L356) | 2 |
| `communication.position_deadline_hours` | 12 | Meeting positions | 3 |
| `communication.postdoc_batch_minutes` | 60 | Postdoc reads batched requests (Plan L428) | 3 |
| `communication.objection_turns` | 2 | Postdoc turns before a new approach proceeds (Plan L196) | |

**Lab manager, digest, away mode, pings, credentials**

| Key | Default | Meaning | From phase |
| --- | --- | --- | --- |
| `lab_manager.watchdog_minutes` | 30 | Interval of the scheduled check where the site allows one (Plan L717) | |
| `lab_manager.no_progress_hours` | 6 | No trial, checkpoint, finding or report for this long → ping (Plan L1088) | |
| `lab_manager.stop_grace_minutes` | 10 | Wind-down time before a session is ended (Plan L751) | |
| `lab_manager.admission_min_free_gib` | 4 | Free memory below this delays session starts, postdoc first (Plan L787; GiB per C-70) | |
| `digest.time`, `digest.timezone` | `07:00`, `America/Los_Angeles` | Plan L1095 | 4 |
| `away.max_students`, `away.pause_order`, `away.unseen_refinement_share` | 1, `newest_first`, 0.1 | C-64 | 4 |
| `pings.slack` | {webhook_file: `secrets/slack_webhook`} or null | | |
| `pings.email` | {to: str, sendmail: path} or null | Address only in the private file | |
| `pings.inbox` | path or null | File inbox for the stand-in (provisional Q-PLAN-3) | |
| `pings.professor_channels`, `pings.owner_channels` | lists of `slack`\|`email`\|`inbox` | Where "professor" and "owner" events go (Section 8). In a test lab the professor is the stand-in, and the owner still gets usage, allocation and security alerts (Plan L1291) | |
| `pings.routes` | map event → list of `professor`\|`owner`\|`professor_urgent`\|`owner_urgent` | Section 8 defaults; `_urgent` adds email | |
| `claude_token.created`, `.lifetime_days`, `.warn_days` | —, 365, 30 | Expiry computed from the creation date (C-43) | |
| `github` | {repo, token_file} or null | Phase 2 (C-32) | 2 |
| `wandb` | {entity, project, key_file} or null | Working-evaluation uploads only (Plan L707) | |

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
max_queries_per_minute: 2
poll_seconds: 180
sacct_minutes: 60
job_python: <sa>/python/cpython-3.12/bin/python3.12
containers:
  tool: podman-hpc
  podman_scratch: <sa>/podman
  base_env: {HOME: /tmp, PATH: /usr/bin:/bin}
  agent_flags: ["--network=pasta:--map-guest-addr,none"]
  trial_flags: ["--network=none", "--gpu"]
  scorer_flags: ["--network=none"]
login: {node: <login-node>, memory_gib: 30}
site_hook: /global/common/software/nersc/agents/hooks/nersc_filesystem_guard.py
```

`<pa>/private/test-lab/lab.yaml` (`<pa>` and `<sa>` stand for the absolute paths of
Section 1.2; the private file holds them written out). Keys marked "from phase n", and the
sections from `github` on, may be left out while `lab.phase` is 1 (Section 2.1):

```yaml
schema_version: 1
lab: {name: HegazyLab, instance: test-lab, site: perlmutter, professor: stand_in, phase: 1}
paths:
  site_file: <pa>/private/sites/perlmutter.yaml
  scratch: <sa>/labs/test-lab
  notebook: <pa>/notebooks/test-lab
  library: <pa>/library
project:
  repo: <test-problem repository from WP6>
  main_branch: main
  working_evaluator: {path: poisson/eval_working.py, commit: <sha>}
  protected_files: ["poisson/eval_working.py", "conf/eval/**"]
templates:
  poisson_pinn:
    entry: ["/usr/local/bin/python", "-m", "poisson.train"]
    image: <trial image>@sha256:<digest>
    overridable: ["model.*", "optim.*", "loss.*", "features.*", "data.n_collocation"]
    seed_key: seed
    steps_key: trainer.steps
    max_steps: 20000
    seconds_per_step: null        # measured by WP6 before launch
    walltime_margin: 0.5
    outputs: {format: npy, files: ["pred_*.npy"], max_bytes: 2147483648}
    data: []
students: {count: 2, max_jobs: 2}
jobs: {total_max: 4}             # the build's limit (D-020); null after the build
agents:
  permission_mode: auto
  image: <agent image>@sha256:<digest>
  claude_code_version: <pinned version>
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
  project: {perlmutter: null}     # the owner's ceiling for the test (C-40)
  lab_checks: 2
  professor_share_cut: 0.25
  review: 2                       # from phase 2
  checkpoint_share: 0.25          # from phase 2
  unseen_refinement_share: 0.2    # from phase 3
packing: {wait_minutes: 5}
usage: {pause_at: 95, max_reading_age_minutes: 30, resume_stagger_minutes: 5, lab_reading: sdk_usage}
acceptance:
  primary_score: {name: rel_l2_error, lower_is_better: true, positive: true}
  delta: null                     # stand-in sets from the measured spread
  alpha: 0.05
  seeds: 10
  test: welch                     # provisional, Q-STAT-1
  min_bootstrap_seeds: 8
  key_finding_se_multiple: 2      # from phase 2
evaluation:
  selection_max_uses: 20
  locked_uses_per_idea: 1
  locked_max_uses: 10
  scorer_timeout_minutes: 10
  overfit_gap: null               # from phase 2; stand-in sets before graduation
screen: {seeds: 3, engineer_rounds: 2}
refinement: {candidates_per_round: 2, max_rounds: 4, stop_after_successes: 4}
communication:
  message_max_chars: 4000
  objection_turns: 2
  claim_max_chars: 240            # from phase 2
  key_finding_response_hours: 24  # from phase 2
  request_max_words: 200          # from phase 3
  position_deadline_hours: 12     # from phase 3
  postdoc_batch_minutes: 60       # from phase 3
lab_manager: {watchdog_minutes: 30, no_progress_hours: 6, stop_grace_minutes: 10, admission_min_free_gib: 4}
pings:
  slack: {webhook_file: secrets/slack_webhook}
  email: {to: <owner email>, sendmail: /usr/sbin/sendmail}
  inbox: <sa>/labs/test-lab/standin/inbox
  professor_channels: [inbox]
  owner_channels: [slack]
  routes: {}                      # empty = the defaults of Section 8
claude_token: {created: <date the token was made>, lifetime_days: 365, warn_days: 30}
wandb: null
github: null                      # from phase 2
allowances: {unwarranted_requests: 3, unwarranted_key_findings: 3, questions_per_finding: 2, meetings_per_student: 2}
rounds: {per_request: 4, max_extensions: 2, meeting_max: 3}
digest: {time: "07:00", timezone: America/Los_Angeles}
away: {max_students: 1, pause_order: newest_first, unseen_refinement_share: 0.1}
```

### 2.5 Budget units and charging

| Quantity | Definition (**Proposed** unless cited) |
| --- | --- |
| Job charge | nodes × elapsed hours × f, where f = 1 for whole nodes and f = gpus / `gpus_per_node` in the shared QOS (Plan L882, L884). Read from `sacct` in hourly batches (C-24); compared with the site's own accounting record when the first jobs run (Plan L1376) |
| Trial charge | Job charge / number of trials in the job, idle time included (Plan L884). A node fault's lost time is not charged to the student (Plan L886) |
| Reserved size (for gates) | Requested walltime × nodes × f (C-25). Gates compare reserved sizes; budgets are debited the reserved size at submission and corrected to the actual charge when known |
| Who pays | Student trials: the student's allocation within the problem pool. Re-runs of the current best and the hidden runs of a candidate (`full_eval`, `locked_test`): the problem pool (Plan L884; C-25). Planted and known-answer runs (`planted`): `budget.lab_checks`, which no agent sees. Review tests and skeptic re-runs: `budget.review`. Noise and baseline runs: the problem pool. Automatic retries after a node fault or a lost submission: not charged to the student |
| Where counters live | In memory in `serve`, computed from run records and results at start and updated as facts arrive. No counter file exists (review F19) |
| Across sites | Never converted. A problem using two sites states a pool for each (Plan L918) |

## 3. Records [WP2a: 3.1, 3.2 ids, 3.4; WP2b: 3.2 originator and marks, 3.3]

### 3.1 Formats

| Format | Used for | Why |
| --- | --- | --- |
| Markdown with YAML frontmatter, one file per record, in the notebook | Idea card, idea note, intent, problem statement, approach note, checkpoint, finding, report, audit, review record, investigation report, memo, meeting record (and request), postdoc request, digest, handoff note | People and agents read them in VS Code, the console and the read-only mount. The frontmatter is a pydantic model the lab tools validate; the body is prose. The git history is the audit trail (Plan L561) |
| JSON Lines, append-only | Decision log (`notebook/decisions.jsonl`), lab event journal (`state/events.jsonl`), refused proxy requests | Event logs: one writer appends, nothing is rewritten, a torn last line is detectable (Section 9) |
| JSON, one file per object | Run record, result, scores, candidate, approval request, sealed file, resume record, lock record | Machine state read by code only; written atomically |
| BibTeX | Library references | Plan L541 |

Every markdown record is written only through a lab tool or the console (Plan L561). An
agent never writes the notebook directly; the mount is read-only.

### 3.2 Ids, originator and approval marks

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
| Meeting | `M-0001` | `meetings/<YYYY-MM-DD>_M-0001_<slug>.md` (Section 10, item 7) |
| Postdoc request | `R-0001` | `requests/R-0001.md` |
| Digest | `D-<YYYY-MM-DD>` | `digests/D-2026-12-14.md` |
| Handoff note | `HO-001` | `problems/P-001/handoffs/HO-001.md` |
| Trial (visible server), hidden run, batch, candidate, approval request | `T-000001`, `H-000001`, `B-000001`, `C-<P>-01`, `AR-0001` | `state/` (Section 3.4) |

**Originator** [WP2b draft] (Plan L290; C-12; **Proposed**). Set by the tool that creates the item, never
by an argument.

| Value | When | Counts as the professor's? |
| --- | --- | --- |
| `professor` | Created in the console | Yes |
| `professor_present` | Created by the postdoc while the professor is attached to its session (the attach command writes `state/professor_attached` with a start time; detach removes it) | Only after the professor confirms it in the console, which writes an `originator_confirmation` decision |
| `stand_in` | Created in the stand-in's console (test labs) | Yes, in that lab only |
| `<agent id>` | Created by that agent's tool call | No |
| `lab_manager` | Automatic items (automatic key findings, alerts from planted checks, digests) | No |

**Approval marks** [WP2b draft] (Plan L507-514). Stored once, as `mark` entries in the decision log; the
current mark of a target is its latest `mark` entry.

| Mark | Set by | Extra field |
| --- | --- | --- |
| `accepted_by_postdoc` | Postdoc, `record_verdict` | — |
| `approved_by_professor` | Console | date |
| `rejected_by_professor` | Console | `reason` (required) |
| `sent_back_by_professor` | Console | `changes` (required) |

### 3.3 Markdown records: frontmatter [WP2b draft]

Every frontmatter has `id`, `kind`, `originator`, `created_at`, `updated_at`, `lab`, and the
writing tool fills them. Fields marked *(filled)* are written by the tool from lab records;
an agent cannot supply them. Every filled number passes R-VIEW (Section 3.4). Body sections
are listed after the semicolon.

| Kind | Frontmatter fields (beyond the common ones); body |
| --- | --- |
| `idea_card` | `title`, `direction`, `claim`, `why`, `expected_effect: {metric, direction, size}`, `kill_criterion`, `cheapest_test`, `nearest_prior_work: [library keys]`, `status: proposed\|chosen\|parked\|dropped`, `problem: P-id\|null`; body: discussion (Plan L213-214) |
| `idea_note` | `idea` (1 to 3 sentences), `prompted_by: [T-/F-ids or library keys]`, `belongs_to: P-id\|direction name\|"outside"`, `status: open\|taken_up\|promoted\|parked\|dropped`, `status_reason`, `taken_up_by: IN-id\|null`, `comments: [{by, at, text ≤ 300 chars, link}]`; no body (Plan L451-455, L544) |
| `intent` | `problem`, `author`, `text` (one line), `method_family`, `component_changed`, `data_used`, `links: [N-/I-ids]`, `preflight: {run_at, matches: [{id, score}], answers: {id: {answer: use\|extend\|disagree\|unrelated, reason}}}` *(matches filled)*; no body (Plan L438-441) |
| `problem` | `direction`, `question`, `success_test`, `metric`, `baseline`, `baseline_commit` *(filled)*, `site`, `pool: {node_hours, trials, days}\|null` (null = `budget.problem.default`, Plan L915), `protected_files`, `references`, `status: open\|awaiting_professor\|closed`, `lab_api_idea_id` *(filled)*; body: context. `question`, `success_test`, `metric` change only through an approved `AR` (Plan L281) |
| `approach` | `problem`, `student`, `intent`, `claim`, `first_decisive_test`, `kill_criterion`, `budget_request: {node_hours, trials}`, `method_family`, `component_changed`, `data_used`, `builds_on: [I-/A-/N-/F-ids]` (required, may be empty; C-15), `template`, `trial_steps`, `status: proposed\|agreed\|student_choice_stands\|abandoned\|finished`, `lab_api_idea_id`, `branch` *(filled)*, `amendments: [{at, text, reason}]`; body: plan (Plan L194) |
| `checkpoint` | `approach`, `tried`, `best_trial_ids`, `dead_ends`, `next_step`, `scores` *(filled)*, `budget_used` *(filled)*, `current_best` *(filled)*, `open_questions_on_own_findings` *(filled)* (Plan L321, L371) |
| `finding` | `problems`, `claim` (≤ `claim_max_chars`), `category: method_works\|method_fails\|shared_code_trap\|setting_matters\|data_issue\|evaluator_issue\|other`, `key: bool`, `route: none\|author\|automatic\|postdoc`, `evidence: {trial_ids, n_seeds, n_cases, working_scores, full_rounded}` *(filled except trial ids; per-case values for working-evaluation trials only, C-13)*, `status: tentative\|replicated\|retracted`, `affects: {problems, components, method_families}`, `not_yet_done`, `references`, `evaluator_version` *(filled)*, `thread_id` *(filled)*, `claim_released: bool` (true after the skeptic's quick check, Plan L341), `skeptic_check: AU-id\|null`, `warranted: bool\|null` (postdoc), `questions: [{by, msg_id, answered}]`, `responses: {agent: {response: use\|test\|stop\|no_effect\|disagree, reason, at}}` (copied from the sealed file when unsealed) (Plan L339-365, L543) |
| `report` | `problem`, `approach`, `stage: screen\|full\|ablation\|close`, `proposed_verdict: good\|bad\|engineer\|refine`, `claim`, `trial_ids`, `candidates`, `tables` (cells written as `{{T-000123:<metric>}}` or `{{C-P-01:full}}` placeholders, filled by the tool through R-VIEW, Plan L551), `references`, `pending_capabilities` *(filled, Plan L966)*, `review: RV-id` *(filled)*, `audit: AU-id` *(filled)*, `summary` (≤ 5 lines), `tags: {problems, components, method_families}`, `acks: {agent: affects_me\|no_effect}` *(filled)*, `affects_others` *(filled, Plan L516)*; body: method and discussion |
| `audit` | `target: RP-/F-id`, `skeptic`, `rederived: [{cell, reported, recomputed, match}]`, `method_vs_code`, `references_checked`, `config_check`, `break_attempts`, `rerun_trial: T-id\|null`, `gap_flag: bool`, `verdict: pass\|concerns\|fail`; body: reasoning (Plan L1013, L307) |
| `review` | `commit_range: base..head`, `purpose`, `requested_by`, `reviewer`, `verdict: pass\|fail`, `findings: [{severity, location, description, test}]`, `tests_added: [paths on branch review/RV-id]`, `tests_run: {passed, failed}`, `recheck_of: RV-id\|null`; body: notes (Plan L944-949) |
| `investigation` | `proposal`, `requested_by: postdoc`, `answers` keyed by the seven questions of Plan L993-999, `what_if_runs`, `verdict: adopt\|adopt_narrower\|reject`, `not_checked`; body unedited |
| `memo` | `period: {start, end}`, `results_table` *(filled)*, `refinements_underway: [{approach, reason, spent}]` *(spent filled)*, `direction_changes_waiting: [{item, recommendation, approval: AR-id}]` (Plan L273) |
| `meeting` | `type: planning\|result_review\|alert\|refinement\|fault\|key_finding\|general`, `convener`, `professor: none\|requested\|attending`, `problem`, `invitees`, `thread_id` *(filled)*, `position_deadline`, `round`, `status: packet\|positions\|critique\|synthesis\|closed`, `decisions`, `action_items: [{owner, item}]`, `questions_for_professor`; body: Packet (agenda, question, evidence), then for professor meetings the six request sections of Plan L522-527 (The ask, Why now, The decision, Supporting material, Disagreement, If you do not answer), then Positions, Critique, Synthesis, Minutes, Professor's decision, appended in that order (Plan L529) |
| `request` | `student`, `problem`, `reason: approach_note\|report_verdict\|blocked\|problem_change\|more_budget\|early_kill\|early_success\|overlap\|alert\|fault`, `fields` (per reason, Plan L410-420), `links: [R-ids]`, `judged: bool` *(filled from reason)*, `status: open\|held\|answered\|closed`, `rounds_used`, `round_cap`, `extensions: [{at, reason}]`, `mark: warranted\|unwarranted\|null`, `unresolved: bool`, `thread_id` *(filled)* |
| `digest` | `period`, `facts` *(filled: refinements and spend, postdoc decisions, verdicts, new findings and idea notes, budget used, full evaluations per problem, allowance counts, next step per student, items waiting for the professor, key-finding and request counts)*, `memo: MEMO-id`; body: postdoc commentary (Plan L1095). "Read" is a `digest_read` decision, not a field |
| `handoff` | `student`, `problem`, `next_ideas`, `traps_in_code`, `open_items` (Plan L769) |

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
 "data_sha256": {}, "reserved_node_hours": 0.0625, "review_required": true,
 "submitted_at": "2026-12-14T10:00:00Z", "retry_of": null}
```

`kind` is one of `agent`, `full_eval`, `locked_test`, `noise`, `baseline`, `planted`
(a private known-answer or planted method, D-019), `review_test`, `skeptic_rerun`,
`boundary_test`. The hidden kinds `full_eval`, `locked_test` and `planted` run only on the
hidden server and take `H-` ids. A `planted` run uses the problem's `baseline_commit`,
never a commit fetched from an agent clone, so it is the only kind that gets the private
methods (Section 1.3).

The run record holds the inputs that, with the commit, decide the Hydra configuration. The
plan asks for the resolved configuration and its hash (Plan L546). The lab cannot resolve it
lab-side without running the project's code (Hydra resolvers are Python), so the resolved
configuration the trial reports is kept, as untrusted, in the result record. This departs
from the plan's wording (**Proposed**, review F18).

| File | Writer | Fields |
| --- | --- | --- |
| `state/runs/<id>/result.json` | `serve`, rewritten as facts arrive | Facts only, no state: `server: visible\|hidden`, `experiment_label`, `slurm_job_id`, `started_at`, `finished_at`, `exit_code`, `charge_node_hours`, `charge_source: reserved\|sacct`, `config_reported_sha256` (hash of the trial's `out/.hydra/config.yaml`, read under R-READ with a 1 MiB cap; the copy is kept as `state/runs/<id>/config_reported.yaml` for the config check, Plan L552), `outputs: [{path, sha256, bytes}]` (computed under R-READ) |
| `state/runs/<id>/scores/<evaluator version>.json` | `serve`, from the scorer's file after validating it under R-READ | `trial`, `evaluator_version`, `case_set`, `status: ok\|invalid`, `invalid_reason`, `cases: {case: {measure: value}}`, `checks: {measure: value}` (Plan L935), `scored_at` |
| `state/candidates/<P>/C-<P>-<i>.json` | `serve` | `number: i`, `level: alpha·6/(π² i²)`, `commit`, `approach`, `trials`, `best_trials`, `review: passed\|placeholder` (Section 4.3), `seed_reruns: [{failed, retry}]`, `verdict: accepted\|rejected\|not_judged`, `not_judged_reason`, `statistic`, `bound`, `test`, `rule_commit`, `rounded_full_score` |
| `state/approvals/AR-<n>.json` | `serve`, once | `id`, `type: large_compute\|evaluation_change\|direction_change\|problem_finished\|criteria_change\|ranking_change\|beyond_ceiling\|originator_confirmation\|result_review`, `requested_by`, `created_at`, `subject` (the exact request), `sha256` of the canonical JSON of `subject` |
| `state/sealed/<M-id or F-id>.json` | `serve` | `target`, `round`, `expected: [agent ids]`, `deadline`, `entries: {agent: {text, at}}`, `unsealed_at: null\|time` |
| `state/agents/<agent id>/resume.json` | `serve` | See below |
| `state/serve.lock` | `serve` | `host`, `pid`, `process_start` (from `/proc/<pid>/stat`), `started_at`, `sockets` (Section 9) |
| `<agent home>/.lab/usage.json` | Agent's status-line script (untrusted) | `at`, `five_hour: {used_percentage, resets_at}`, `seven_day: {…}` (field names from PM report T7). Read under R-READ; can only pause (Section 2.3) |

**Resume record** `state/agents/<agent id>/resume.json` (Plan L783):

```json
{"agent": "student1-g1", "role": "student", "lab_api_agent_id": "<id returned by register>",
 "session_id": "<Claude Code session id>", "container": "test-lab-student1-g1",
 "image": "<digest>", "model": "claude-haiku-5-5", "effort": "low", "profile": "testing",
 "clone": "agents/student1-g1/clone", "home": "agents/student1-g1/home",
 "problem": "P-001", "approach": "A-003", "last_submitted_trial": "T-000123",
 "state": "running|paused|stopped|replaced", "stopped_mid_turn": false,
 "stop_reason": null, "last_event_seq": 4211, "restarts": 0,
 "started_at": "...", "stopped_at": null}
```

`lab_api_agent_id` is the only place the the_lab.api id of an agent is kept; the proxy maps
the lab id to it (Section 6, "Registration"). On resume the agent receives one catch-up
message built, through R-VIEW, from `state/events.jsonl` entries after `last_event_seq`:
trials that finished, findings and retractions, mark changes, and alerts (Plan L783, S8).

**Decision-log entry** (`notebook/decisions.jsonl`), one JSON object per line, appended only
by `serve`:

| Field | Type | Meaning |
| --- | --- | --- |
| `seq` | int | Strictly increasing |
| `at` | time | |
| `kind` | `approval`, `mark`, `verdict`, `direction_decision`, `method_disagreement`, `refinement_reversal`, `digest_read`, `originator_confirmation`, `budget_allocation`, `pool_extension`, `allowance_restore`, `acceptance`, `config_reload`, `capability_rejected`, `finding_status`, `takeover` | |
| `by` | `professor`, `stand_in`, `postdoc`, `lab_manager` | |
| `target` | id | |
| `value` | kind-specific | For `approval`: `approve`, `reject` or `send_back`. For `acceptance`: `{verdict, rounded_full_score}` only, through R-VIEW; the statistic and bound stay in the candidate record |
| `reason` | str | Required for every professor `reject` and `send_back` |
| `request_sha256` | hex | On `approval` only: the `sha256` of the request approved (Section 7) |

**Event** (`state/events.jsonl`): `{seq, at, event, severity: info|warn|urgent, subject: id,
summary (≤ 200 chars), links: [notebook paths], data: {...}}`. Trial state changes are
events too (`trial.state`, with `data: {state, failure}`), so one journal feeds pings,
catch-up messages, digests and the trial state (Section 4). Events are lab-internal; what
reaches an agent from them passes R-VIEW.

**R-VIEW: the one path from lab state to agents** (**Proposed**, review F11; Plan L1037;
C-11, C-13). Every value that leaves `state/` toward anything an agent reads goes through one
function in `serve`. That covers tool results, every notebook record and `decisions.jsonl`
(and so their git history), filled report placeholders, catch-up messages, hook context and
the event summaries those carry.

| Source | What R-VIEW returns |
| --- | --- |
| Visible-server runs | Everything in the run, result and score records, scores per case included (C-13) |
| `full_eval` and `locked_test` runs | The candidate's verdict and its overall full-evaluation score rounded to a multiple of `acceptance.delta` (C-11). Nothing per run, per case or per seed; no statistic, bound, overrides, log, output, charge or state detail. To the student who nominated the candidate, also the run ids and whether each run is still in flight |
| `planted` runs | Nothing. Their existence is not shown: no id, no event, no charge (`budget.lab_checks` is not shown) |
| Placeholders | `{{T-id:<metric>}}` for a visible run; `{{C-id:full}}` for a candidate's rounded overall score. Any other placeholder naming a hidden run is refused with `unresolved_placeholder` |

Test: after a full evaluation in the test lab, search the notebook working tree and its git
history, the catch-up messages and every tool result for any per-case, per-seed or
unrounded full-evaluation value, and for any `H-` id of a planted run.

## 4. Trial lifecycle and trial outputs [WP2a]

A trial's state is the last `trial.state` event for it, and nothing else: `result.json`
holds facts, and the the_lab.api experiment status is an input `serve` observes (review
F19). Required states are those of Plan L1265; `rejected`, `cancelled`, `failed`, `invalid`
and `submit_unknown` are **Proposed** side states.

| From | To | When | Triggered by |
| --- | --- | --- | --- |
| (none) | `pending` | `submit_trial` passed gates 1 to 4 (Section 5.3) and wrote `run.json`; or `serve` created a lab-launched run | Caller of `submit_trial`; `serve` |
| `pending` | `approved` | No hold remains: approval (gate 9), student job slot, `jobs.total_max`, the site's QOS limits, pack wait, queue hold, alert hold, site ceiling, usage pause. Every hold, including Slurm's own limits, is `pending` (D-014's pending list) | `serve`; the professor's approval in the console for gate 9 |
| `pending` | `rejected` | Professor rejected the approval request | Console |
| `approved` | `queued` | The batch's the_lab.api experiment was created (`POST /api/v1/ideas/{id}/experiments`, `routes/experiments.py:219`; initial status `pending`, `store.py:600`), started, and `sbatch` returned a job id | `serve` |
| `approved` | `pending` | `sbatch` refused the job for a Slurm QOS or association limit. Retried with backoff (D-014) | `serve` |
| `approved` | `failed` | Any other certain submission failure. `failure: submit_error`; the P3 patch marks the experiment failed and cleans up | `serve` |
| `approved` | `submit_unknown` | `sbatch` timed out, so whether a job exists is unknown | `serve` |
| `submit_unknown` | `queued` or `failed` | At the next aggregate poll: a job for the experiment exists → `queued`; none → `failed` with `failure: submit_lost` and an automatic retry. WP4 defines the query; it counts in the Slurm budget (Section 4.2) | `serve` |
| `queued` | `running` | The job script wrote the trial's `started` file | Job script, observed by `serve` |
| `running` | `finished` | The job script wrote `exit` with `exit_code` 0 | Job script, observed |
| `running` | `failed` | `exit` with a nonzero code (`failure: nonzero_exit`) | Job script, observed |
| `queued`, `running` | `failed` | The aggregate poll shows the job ended and the trial has no `exit` file. `failure: walltime` if Slurm reports a time limit, `node_fault` if it reports a node failure, otherwise `no_exit` | `serve` |
| `finished` | `scored` | `serve` wrote a score record with `status: ok` for the current evaluator version | `serve`, after the scorer |
| `finished` | `invalid` | Score record `status: invalid` (missing output, wrong format, shape, units, size, or a link or non-regular file in `out/`) | `serve`, after the scorer |
| `finished` | `failed` | The scorer crashed, timed out (`evaluation.scorer_timeout_minutes`) or wrote no valid file, twice. `failure: scorer_error`; raises `scorer.failed` to the owner, because the scorer is lab code | `serve` |
| `scored` | `reviewed` | The trial's commit lies in a range with a passed review (C-31: a passed range covers every commit in it). In Phase 1, an automatic placeholder pass (Section 4.3) | `serve` on a review record |
| `reviewed` | `counted` | No blocking tag (`capability_rejected`, `refinement_reversed`, `under_review`, `alert_hold`) and the approach is the one the run record names | `serve` |
| `counted` | `reviewed` | A blocking tag is applied later (Plan L531, L965) | `serve` on a professor decision |
| `pending`, `approved`, `queued`, `running`, `submit_unknown` | `cancelled` | Agent's `cancel_trial`, reversal, budget stop by the professor | `serve` |

Rules (**Proposed** unless cited):

1. **No Slurm requeue.** The P-patch set replaces `#SBATCH --requeue` (`executors/slurm.py:646`)
   with `--no-requeue`. A trial runs at most once.
2. **Retries are new trials.** A retry gets a new id and a run record with `retry_of`. `serve`
   creates one automatically only after `node_fault` or `submit_lost` (not charged to the
   student, Plan L886) and for a candidate's failed seed (below). Other failures are the
   student's to resubmit.
3. **Terminal states** are `rejected`, `cancelled`, `failed` and `invalid`. `reviewed` and
   `counted` are resting states that move only on a tag.
4. **One list.** WP4 encodes the table as one list of `(from, to)` pairs. A test checks that
   only listed transitions happen and that every non-terminal state has an exit.

**Failed seeds in a candidate** (review F8). `acceptance_test` refuses non-finite and
non-positive scores and masked arrays ("a missing score is a failure",
`autoresearch/acceptance.py:179-193`), and it is not changed. The acceptance-rule guide
("Dropping failed seeds") requires that a failed seed count against the candidate. So:

1. A challenger or current-best seed that ends `failed` or `invalid` is rerun once, as a new
   trial with `retry_of` (recorded in the candidate's `seed_reruns`).
2. If the rerun also fails, the candidate is **not judged**: `verdict: not_judged`, with the
   reason. It cannot be accepted, its full evaluation counts against
   `budget.problem.full_evals`, and no test is run, so its alpha-spending number is not used
   (my reasoning: alpha is spent only by a test that is performed).

Re-scoring after an evaluator change writes a new score record; the state does not move back,
and each decision keeps the evaluator version it used (Plan L1003). the_lab.api statuses
`pending`, `queued`, `running`, `completed`, `failed`, `cancelled` (`store.py:600`,
`runner.py:551`, `:686`) belong to the batch experiment; per-trial state comes from the
trial folders (audit §2, P12).

### 4.1 Batch job and trial folder [WP2a]

One batch is one the_lab.api experiment at one commit whose script starts one `srun` step per
trial (P12; audit §2 says this needs no patch). The lab writes the script; agents never do,
and no string an agent supplied appears in it (review F5). Everything per trial lives in a
lab-owned folder outside the_lab.api's job folder, so `serve` can write a trial's inputs
before the job exists.

```
<remote_base>/<instance id>/<label>/          the_lab.api job folder (never mounted into any container)
  wrapper.sh, script.sh, script.log           the_lab.api; script.log ends with one JSON line
                                              {"lab_batch": "B-000045", "trials": 4} and exit 0
  worktree/                                   checkout at the batch commit (slurm.py:836-838)

<sa>/labs/<lab>/trials/<T- or H-id>/          lab-owned, mode 0700
  inputs.json     serve, before submission:   {template, entry, overrides, seed_key, seed,
                                               steps_key, steps, outputs}
  cases/          serve: hidden case inputs (full_eval, locked_test); removed after scoring
  methods/        serve: planted-method copies (planted only); removed after the run
  started         job script, before srun:    {"at", "host", "gpu"}
  exit            job script, after srun:     {"at", "exit_code", "elapsed_s"}
  stdout.log, stderr.log                      the step's output, including srun's and podman-hpc's
  out/                                        the only folder the trial container can write
  score/          serve: eval/ and refs/ copies; result/ for the scorer's one file; removed after
```

| Rule | Detail (**Proposed** unless cited) |
| --- | --- |
| Script | Lines starting with `export` only at top level (`deps.py:350-371`, audit §2 item 3). Programs by absolute path, Python from the site file's `job_python` (C-72; audit §2). Contains only lab-generated values: paths, ids matching `[A-Za-z0-9._/-]+`, and the site's flags. One failed trial never fails the batch: the script waits for every step and exits 0 (audit §2 items 1 and 2) |
| Step output | Each step's stdout and stderr, including `srun`'s and podman-hpc's own messages, go to the trial's `stdout.log` and `stderr.log`, never to `script.log`. Reason: the runner fails the whole experiment when `script.log` holds an `Error:` line (`runner.py:1711-1740`), and podman prints such lines |
| Launcher | The trial container runs `<entry[0]> /opt/lab/run_trial.py`. The launcher reads `/run/lab/inputs.json`, checks it again against the template, and executes `entry` + overrides + `<seed_key>=<seed>` + `<steps_key>=<steps>` + `hydra.run.dir=/out` as an argument list, never through a shell (review F5) |
| `started`, `exit` | Written by the job script outside the trial container with the durable-write rule of Section 9: write a temporary file, `sync <file>` (GNU coreutils `sync` with a file argument calls `fsync`; WP5 checks the compute nodes' version), `mv`, `sync <folder>`. They are the trusted per-trial state |
| `out/` contents | The files named by `templates.<t>.outputs.files`, in `npy` (loaded with `allow_pickle=False`), `safetensors` or HDF5 without object types; pickle and ordinary PyTorch checkpoints are refused (Plan L620). Also `train_log.jsonl` (one line per logged step: `step`, `loss` and any training measures), Hydra's `.hydra/config.yaml`, and an optional offline W&B folder. Everything in `out/` is untrusted input (Plan L615), read only under R-READ |
| Size | `templates.<t>.outputs.max_bytes` per trial (default 2 GiB); larger output makes the trial `invalid` |
| Scorer | Runs in its own `--network=none` container on the login node, started by `serve`, one at a time, from copies staged in `score/` (Section 1.3), in a Python process that never imports agent code (Plan L601). It reads `/in` under R-READ and writes one file to `/result`; `serve` validates it and writes the score record. Reason for the login node: a scoring job per trial would double the Slurm jobs against `jobs.total_max` = 4 and the debug limits, and add Slurm queries (Section 4.2). Scoring that needs a GPU is a Phase 2 open point (Section 12) |
| SCRIPT_GUARD | the_lab.api prepends a guard that exits unless `THE_LAB_TOKEN` is set (`deps.py:74-79`). After D-021 the token authenticates nothing; WP4 keeps the wrapper setting it so the guard passes |

### 4.2 Where trial and job state come from [WP2a]

the_lab.api's job callbacks are removed (D-021), so nothing reports from compute nodes
over the network.

| Fact | Source | Read by, how often |
| --- | --- | --- |
| Job pending, running, completed or failed | the_lab.api experiment status, which the P4 patch fills from one aggregate `squeue --me` per server per `poll_seconds` | `serve`, through the adapter, after each poll; it runs no Slurm command of its own for this |
| Trial started, trial exit code | `started` and `exit` files in the trial folder, under R-READ | `serve`, every 30 s, filesystem only |
| Training progress shown to agents | Last line of `out/train_log.jsonl`, visible-server runs only, under R-READ | `get_trial`, on request |
| Error output shown to agents | Last 50 lines (at most 8 KiB) of `stderr.log`, visible-server runs only, under R-READ (review F15) | `get_trial`, on request |
| Charge | `sacct` for all finished jobs at once | Every `sacct_minutes` (C-24) |
| Scores | Score records | `serve`, after the scorer exits |

**Slurm query budget** (**Proposed**, review F10). The limit is 2 commands per minute averaged
over 5 minutes (Plan L910), that is 10 commands in any 5-minute window, for both servers and
the lab together.

1. **One owner.** The P4 patch routes every `squeue`, `sbatch`, `scancel` and `sacct` of the
   patched executor through one function. The lab's own `sacct` imports and calls the same
   function. The function takes a token from a bucket kept in `<sockets>/slurm_budget`
   under `fcntl.flock` (capacity 10, refilled at `max_queries_per_minute`), and waits when
   the bucket is empty. `serve` creates the bucket at start; it is the one shared lock.
2. **Batched accounting.** P4 also batches the executor's per-job `sacct` calls
   (`executors/slurm.py:983-1039`; `runner.py:1519-1534`): one `sacct -j <ids>` per poll,
   only when a job left `squeue`, never a 15-second retry per job.
3. **Hidden server polls only when busy.** It polls only while it has a non-terminal
   experiment.

| Command | Worst case per 5 minutes |
| --- | --- |
| `squeue`, visible server, every 180 s | 1.67 |
| `squeue`, hidden server, every 180 s while busy | 1.67 |
| `sacct` for completions, at most one per poll per server | 3.33 |
| `sacct` for charges, hourly | 0.08 |
| `sbatch` and `scancel`, what is left | 3.25 |
| Total | 10 |

The `srun` steps inside a job run on the compute node and cannot take tokens from a
login-node file. Plan L910 lists `srun` among the commands. Whether NERSC counts in-job step
launches is **Open** (Section 12). They are bounded by packing (at most `gpus_per_node`
steps per job) and by `jobs.total_max`.

### 4.3 Phase 1 placeholders [WP2a]

C-33: Phase 1 runs the whole loop before Phase 2 builds review, skeptic and the acceptance
tools. While `lab.phase` is 1, these placeholders apply, and each writes its status into the
record it touches so Phase 1 results stay recognizable later.

| Mechanism | Phase 1 placeholder | Recorded as | Real from |
| --- | --- | --- | --- |
| Code review | Not run. An automatic pass: trials go from `scored` to `reviewed` at once, and `nominate_candidate`'s review check passes (review F8) | `review: placeholder` in the trial state event and in the candidate record | Phase 2 |
| Skeptic audit | Not run. The postdoc decides verdicts alone | `audit: placeholder` in the report | Phase 2 |
| Acceptance | `autoresearch/acceptance.py` (`acceptance_test`) with the `lab.yaml` settings and the provisional Welch test, and the failed-seed rule of Section 4. This departs from C-33's fixed k = 3 comparison, because the tool now exists (WP1) | `test` and `level` in the candidate record | Phase 1 |
| Citation, config and number checks | Off; placeholders in reports are still filled through R-VIEW | `checks: placeholder` | Phase 2 |
| Intents, pre-flight, idea log, key-finding push and gate, summary gate | Off; gates 5 and the summary part of 6 skip | — | Phase 2 |
| Checkpoint gate | Off | — | Phase 2 |
| Request quota, rounds, meetings, unseen-refinement cap (gate 8) | Off; the temporary postdoc answers without allowance accounting | — | Phase 3 |
| Console | the_lab.api dashboard plus the "Needs you" and agents pages (C-44); approvals work as Section 7 | — | Phase 4 adds the rest |
| Budgets, large-compute gate, job caps, hidden runs launched by the lab, run record, pause and 95% rule, cold start | Real | — | Phase 1 (Plan L1274) |

## 5. Lab tools [WP2a: 5.1, trial tools, 5.3; WP2b: other tools, 5.4]

### 5.1 Transport and common behaviour

- Agent side: MCP server `lab` (`autoresearch-tools` in the image) turns each tool call
  into `POST /lab/v1/tools/<name>` with a JSON body on the agent's own proxy socket.
  `GET /lab/v1/tools` returns the tool list and JSON schemas for the caller's role.
- Every result is `{"ok": true, ...}` or `{"ok": false, "code": <code>, "reason": <one
  sentence>, "retry_after": <time or null>}`. A refusal by policy (budget, gate) is an
  ordinary result. A refusal by role or route is also logged as a security event (Section 6).
  Every result passes R-VIEW.
- Codes: `role`, `invalid`, `not_found`, `gate_key_finding`, `gate_summary_ack`,
  `gate_checkpoint`, `gate_preflight`, `approach_not_agreed`, `budget_problem`,
  `budget_student`, `budget_refinement`, `budget_site`, `budget_review`,
  `full_evals_exhausted`, `paused`, `held_alert`, `round_cap`, `too_long`,
  `unverified_reference`, `unresolved_placeholder`, `duplicate_open`, `rate_limited`,
  `fetch_refused`.
- Every write is serialized in `autoresearch serve` (Section 9), which also makes intents
  "one at a time" (Plan L438).

### 5.2 Tools

Roles: S student, P postdoc, K skeptic, V reviewer, I investigator. "Gates" refers to
Section 5.3.

**Trials and evaluation** [WP2a]

| Tool (roles) | Arguments | Returns | Checks |
| --- | --- | --- | --- |
| `submit_trial` (S; K for `skeptic_rerun`; V for `review_test`) | `template: str`, `overrides: list[str]` (Hydra `key=value`), `seeds: list[int]` (1 to `gpus_per_node`·4), `approach: A-id` (S), `branch: str = approach branch` | `{trials: [{id, state, waiting_for: [...]}], reserved_node_hours}` | Gates 1 to 10 |
| `cancel_trial` (S) | `trial: T-id` | new state | Own trial, not finished |
| `get_trial` (all) | `trial: T- or H-id` | For visible-server runs: state, run record, result, working scores per case, the last line of `train_log.jsonl`, and the tail of `stderr.log` (Section 4.2). For hidden runs: what R-VIEW returns | An `H-` id the caller did not nominate, or an unknown id, returns `not_found` with the same text, so hidden runs cannot be enumerated |
| `nominate_candidate` (S) | `approach`, `commit` | `{candidate: C-id, number: i, level, required_effect, trials}`; the lab launches the challenger and current-best seeds on the hidden server (Plan L238) | Approach agreed; commit fetched and in a passed review range (C-31), or the Phase 1 placeholder pass (Section 4.3); `budget.problem.full_evals` not used up; pool covers 2·k trials |
| `leaderboard` (all) | `problem` | Candidates in rank order, full-evaluation scores rounded to multiples of delta, ties shown as ties within a bin (C-11), working scores, marks, verdicts including `not_judged` | — |
| `what_if` (I) | `proposal: {acceptance-rule parameters}`, `trials: [T-ids]` | Accept/reject outcomes and rounded scores under the proposal; no references (Plan L990) | One open study per problem (Plan L1009). Evaluator patches are not accepted in Phase 1 (review F9; Section 12) |
| `read_rules` (all) | — | The acceptance rule text, `acceptance.*`, budgets that concern the caller, allowances left | The ranking calculation is never returned (Plan L1024); nor is `budget.lab_checks` |

**Board, findings and ideas** [WP2b draft]

| Tool (roles) | Arguments | Returns | Checks |
| --- | --- | --- | --- |
| `post_intent` (S) | `problem`, `text`, `method_family`, `component_changed`, `data_used`, `links` | `IN-id`, then runs `preflight` and returns its matches | One line; serialized |
| `answer_preflight` (S) | `intent`, `answers: {match id: {answer, reason}}` | ok | Every match answered (Plan L440). Same-approach active matches notify their owner |
| `write_approach_note` (S) | Approach fields of Section 3.3 | `A-id`; files a `approach_note` request to the postdoc (unjudged) | Pre-flight answered; `builds_on` present; `trial_steps ≤ max_steps` |
| `amend_approach` (S) | `approach`, `text`, `reason` | ok | Touching the success test, evaluation or pool needs the postdoc (Plan L360) |
| `post_checkpoint` (S) | `approach`, `tried`, `best_trial_ids`, `dead_ends`, `next_step` | `CP-id` with filled fields | Trial ids belong to the approach |
| `post_finding` (S, P) | `claim`, `category`, `evidence_trial_ids`, `affects`, `not_yet_done`, `references`, `key: bool` | `F-id`, `route`, `allowance_left` | Claim length; references verified. `key: true` at zero allowance: posted as ordinary and queued for the postdoc's cross-check (C-17). Key findings open a lab-managed thread and start the skeptic's quick check |
| `promote_finding` (P) | `finding`, `warranted: bool` | ok | Postdoc's cross-check (Plan L377, L391) |
| `set_finding_status` (P; lab manager) | `finding`, `status`, `reason` | ok | `retracted` reopens every response that relied on it (Plan L384) |
| `respond_key_finding` (S) | `finding`, `response`, `reason` | ok (sealed until all in or deadline) | One per student per finding; `stop` takes effect only when replicated or postdoc-agreed (Plan L383) |
| `ask_finding_author` (S, P) | `finding`, `question` | `msg_id`; the open question satisfies the gate until answered (Plan L370) | Shows existing Q&A first; ≤ `questions_per_finding` |
| `answer_finding_question` (author) | `finding`, `msg_id`, `answer` | ok | Author only |
| `acknowledge_summary` (S) | `report`, `value: affects_me\|no_effect` | ok | Only agents whose tags match (Plan L403) |
| `similar_idea_notes` (S, P) | `text` | Open notes ranked, starting from the_lab.api's word-overlap check (Plan L477) | — |
| `post_idea_note` (S, P) | `idea`, `prompted_by`, `belongs_to`, `confirm_new: bool` | `N-id` | `confirm_new` required if similar open notes exist |
| `comment_idea_note` (S, P) | `note`, `text`, `link` | ok | ≤ 300 chars |
| `set_idea_note_status` (P; S for `taken_up` only via an intent link) | `note`, `status`, `reason` | ok | Plan L544 |
| `preflight` (S, P) | `intent` or `query` | Matches over intents, findings, reports, idea log, idea cards, with marks (Plan L439, L507) | — |

**Postdoc, meetings, reports, review, library** [WP2b draft]

| Tool (roles) | Arguments | Returns | Checks |
| --- | --- | --- | --- |
| `request_postdoc` (S) | `reason`, `problem`, `fields`, `links: [R-ids]` | `R-id`, `allowance_left`, `status` | Fields required per reason (Plan L410-420); ≤ `request_max_words`; earlier requests on the problem listed for linking (Plan L432). Judged requests at zero allowance are `held` (Plan L429) |
| `reply_request` (S, P) | `request`, `text`; postdoc also `mark`, `extend_reason`, `close` | rounds left | Round cap; extension adds `per_request` rounds, ≤ `max_extensions`, then the item goes to the digest (Plan L402) |
| `call_meeting` (S, P) | `type`, `problem`, `agenda`, `question`, `evidence`, `invitees` | `M-id`, thread id | Students: ≤ `meetings_per_student`, invitees limited to students on the problem; the postdoc is always invited; the skeptic joins for the critique (C-63) |
| `request_professor_meeting` (P) | Meeting fields plus the six request sections | `M-id` and path; pings the professor (Plan L520) | Scores only as placeholders |
| `submit_position` (invitees) | `meeting`, `text` | ok (sealed) | One per round |
| `submit_critique` (K) | `meeting`, `text` | ok | After unseal |
| `write_synthesis` (P) | `meeting`, `decisions`, `action_items`, `questions_for_professor`, `close: bool` | ok | Rounds ≤ `meeting_max` |
| `submit_report` (S) | Report fields | `RP-id`; starts the code review of the whole change since the problem's start and the skeptic's audit; files a `report_verdict` request | Citation check (library keys verified), every placeholder resolvable, trial ids in the approach (Plan L550-551) |
| `record_verdict` (P) | `report`, `verdict`, `accept: bool`, `reason` | Mark `accepted_by_postdoc` if accepted; asks the professor to a live meeting if `affects_others` (Plan L516) | Audit present (from Phase 2) |
| `write_audit` (K) | Audit fields | `AU-id` | Assigned target only |
| `request_review` (S, P) | `commit_range`, `purpose` | `RV-id`; the lab manager starts the reviewer with the diff, purpose and tests (Plan L945-946) | Author cannot send the reviewer messages |
| `submit_review` (V) | Review fields | ok; author notified; one recheck | Assigned range only |
| `open_pull_request` (S) | `branch`, `description` | PR number (Phase 2) | Passed review; no evaluation file touched (Plan L961) |
| `allocate_budget` (P) | `problem`, `student`, `node_hours`, `trials` | ok; `budget_allocation` decision | Shares sum ≤ pool; above `per_student` → approval request |
| `extend_pool` (P) | `problem`, `{node_hours, trials, days}`, `reason` | ok or `AR-id` beyond the ceiling | Plan L905 |
| `report_fault` (S, P) | `suspected_fault`, `evidence`, `affected_results`, `patch_path: optional` | `R-id` (reason `fault`) | Single route for evaluation changes (C-27) |
| `request_study` (P) | `proposal`, `reasons`, `meeting` | `IV-id`; lab manager starts the investigator | One open study per problem |
| `write_problem_statement`, `write_idea_card` (P) | Fields of Section 3.3 | id | Professor-originated items and locked fields refuse edits (Plan L281-282) |
| `write_memo`, `write_digest_commentary` (P) | Memo fields; `digest`, `text` | id | Numbers only as placeholders |
| `write_handoff` (S) | Handoff fields | `HO-id` | Problem finished or sent back |
| `library_add` (all) | `identifier: doi\|arxiv id\|url`, `bibtex: optional` | `key`, `verified: false` | Duplicate keys merged |
| `library_verify` (all) | `key` | `verified`, `mismatch` | Lab-side lookup in the arXiv API or Crossref REST API; title and author surnames must match after normalization; plain URLs are verified only by the professor in the console. Results cached in the library (C-65) |
| `add_evidence_card` (all) | `key`, `place`, `claim` | path | Key verified (Plan L542) |
| `library_search` (all) | `query` | entries | — |
| `lab_state` (all) | — | The `/lab` view (Section 5.4) | — |

### 5.3 Gates run by `submit_trial`, in order

1. **Role, kind and approach.** Only these callers may submit; any other caller gets `role`.
   - *Student:* kind `agent`, on its own approach, which is `agreed` or whose objection
     window (`objection_turns` postdoc turns) has passed (Plan L196).
   - *Skeptic:* kind `skeptic_rerun`, only of trials of its assigned audit target, at those
     trials' commit. Charged to `budget.review`.
   - *Reviewer:* kind `review_test`, only at commits in its assigned range, on branch
     `review/<RV id>`. Charged to `budget.review`.
   - The postdoc and the investigator never submit. Lab-launched kinds (`full_eval`,
     `locked_test`, `planted`, `noise`, `baseline`, `boundary_test`) are created by `serve`
     and do not pass through the tool.
2. **Overrides** (review F5). Each override is parsed with Hydra's own override parser (WP5
   confirms the call against the pinned Hydra). Refused: a `+`, `++` or `~` prefix; keys
   under `hydra.` or the `hydra/` groups; any key ending in `_target_`; the seed and step
   keys; a key that matches no `templates.<t>.overridable` glob; a value containing `${`
   (interpolations and resolvers); a value longer than 256 characters; more than 64
   overrides. Accepted overrides are written only to `trials/<id>/inputs.json` and
   `run.json`, never into a shell script (Section 4.1). **Proposed**: a configuration that
   names a class or function must be committed, where code review sees it (Plan L944).
3. **Commit fetch** (review F1). Refusals return `fetch_refused` and are security events.
   1. *Branch.* The ref must be the caller's own: `refs/heads/<branch of the approach>` for a
      student, `refs/heads/review/<RV id>` for a reviewer; a skeptic gets no fetch (it reruns
      a commit the lab already has).
   2. *Clone shape*, checked on the host by walking from the clone's folder under R-READ:
      `.git` must be a real folder (not a link, not a `gitdir:` file), and
      `.git/objects/info/alternates` must not exist.
   3. *Fetch in a throwaway container* (Section 1.3, "Fetch"): only the agent clone
      (read-only, at `/src`) and the lab's `project/` clone (at `/dst`) are mounted, so any
      link to a host path dangles. Inside it:
      `git -C /dst -c core.hooksPath=/dev/null fetch --no-tags /src <ref>:refs/lab/incoming/<agent id>`.
   4. *Content.* On the host, in the lab's clone: refuse if any commit in
      `main..incoming` adds or changes `project.protected_files`, or any of the fixed paths
      `.claude/`, `.mcp.json`, `CLAUDE.md`, `CLAUDE.local.md`, `.the_lab/` at any depth
      (Section 1.4).
   5. *Publish.* Push to `mirror.git` and to `project-hidden/` with hooks off,
      `GIT_CONFIG_NOSYSTEM=1` and `GIT_CONFIG_GLOBAL=/dev/null`, and pin the experiment with
      `meta.EXPECTED_COMMIT` (`runner.py:62-82`; audit §3, P14). The lab's meta keys avoid the
      reserved names of `deps.py:130-147`.
4. **Pause.** Usage pause or professor pause refuses with `paused`.
5. **Key-finding gate.** No key finding without a response or an open question to its author
   (Plan L404).
6. **Summary gate and checkpoint gate.** No unacknowledged matching summary before a new
   approach (Plan L403); a checkpoint is due when node-hours since the last checkpoint reach
   `checkpoint_share` × allocation (C-19).
7. **Budgets.** Problem pool (node-hours, trials, days since the problem opened), the
   student's allocation, `budget.project.<site>`, and `budget.review` for review kinds, each
   against the reserved size.
8. **Unseen refinements.** Provisional (Q-PLAN-2 (a)): trials of approaches started or amended
   after the last digest the professor marked read count, in node-hours, against
   `unseen_refinement_share` of the pool; approaches agreed before that point and the baseline
   do not count. At the cap the trial waits (`pending`, `waiting_for: digest_read`).
9. **Large compute.** Reserved size above `per_trial`, the batch above `per_batch`, or the
   student's allocation above `per_student` creates an `AR` and the trial stays `pending`.
10. **Job slot and holds.** More than `students.max_jobs` own jobs, the instance at
    `jobs.total_max`, a site QOS limit (`qos.short.max_running`, `max_queued`), an alert hold on the
    commit's files or data (Plan L323), or a pack wait leaves the trial `pending`.
    Review status never blocks; it decides counting (Section 4).

### 5.4 `/lab`, hooks and the git mirror [WP2b draft; the git mirror is WP2a]

| Item | Specification (**Proposed**) |
| --- | --- |
| `/lab` | A Claude Code custom command that tells the agent to call `lab_state`. For a student it returns: a short role summary, the problem's question and success test, its approach note and status, budget used and left (pool, allocation, unseen-refinement cap), trials in flight, gates that would block its next trial and why, open requests with rounds and allowances left, unanswered questions on its own findings, marks on its reports, active alerts, the current best (rounded), pause state. For the postdoc: batched requests, key findings awaiting cross-check, open meetings, items waiting for the professor, digest due time, a per-student status table. For the skeptic, reviewer and investigator: their assignment. C-7: the professor's own session gets no proxy route; S3 is replaced by S10 |
| `PostToolUse` hook | `GET /lab/v1/hooks/post_tool` returns undelivered key findings, retractions, alerts and mark changes as `additionalContext`, labelled as data from a named agent (Plan L352, L386), and marks them delivered |
| `Stop` hook | `GET /lab/v1/hooks/stop` returns `allow` if any of: a trial is running, a checkpoint is in date, a listed request awaits its answer, the report is submitted, or a lab-side blocked reason holds (budget exhausted and an extension requested, held by a direction change, usage pause, approval pending, queue held) (C-19). It blocks while a question on the agent's own key finding is unanswered (Plan L401). After 8 blocks the lab manager records it and resumes the session with a message (C-19) |
| Compaction hook | A `SessionStart` hook for the `compact` source (name to verify in SP-agent) returns the role summary and open key findings (Plan L778) |
| Status line | Writes the session's rate-limit fields to `~/.lab/usage.json` (Plan L848) |
| Git mirror | Agents fetch `main`, `pending` and peers' approach branches from `/lab/mirror.git`; they never push anywhere. The lab never runs git on the host inside an agent clone; its only access is the fetch container of gate 3 (Plan L612) |

## 6. Proxy [WP2a]

| Item | Specification |
| --- | --- |
| Sockets | One per agent: `<sockets>/agents/<agent id>/proxy.sock`, mounted only into that agent's container. **Proposed**: the socket names the agent before any credential is read. Test: a correct token sent on another agent's socket is refused |
| Credential | `state/agents/<agent id>/proxy_token`, 32 random bytes hex, made at agent creation, given to the container through its env file (Section 1.3). Sent as HTTP Basic `<agent id>:<token>` (the bridge and `the-lab wait` send `THE_LAB_USER`/`THE_LAB_PASSWORD` as Basic auth, `lab_api_mcp.py:700-705`, `cli.py:1002-1007`, audit §4). The proxy checks that the user equals the socket's agent and compares the token in constant time |
| Registration | `serve` registers each agent on the visible server when it creates the agent (`POST /api/v1/agents/register`, `routes/agents.py:98`) with `role` = the lab role (`student`, `postdoc`, `skeptic`, `reviewer`, `investigator`), so `role:` addressing works (`routes/messages.py:41-47`), and with `pid` and `host` left null, so start-up pruning never retires the entry (`agents.py:586-589`). The returned id goes to `resume.json` only. At cold start, an agent whose id is missing is re-registered with `resume_agent_id` (`routes/agents.py:128`). A replaced agent is deregistered (`routes/agents.py:456`), which keeps registrations under the cap of 64 (`routes/agents.py:92-95`). The worktree and `agent_init_<id>` branch that registration creates (`routes/agents.py:100-108`) are unused |
| Forwarding | Allowed the_lab.api requests go to `<sockets>/thelab.sock` only. The proxy never connects to the hidden server |
| Overwritten | `Authorization` is replaced by the admin login (`secrets/thelab_admin`); `X-Agent-Id` is set to the agent's the_lab.api id (self-asserted by design, `routes/agents.py:432-435`); `wait` wakes on messages only with it (`routes/overview.py:677-733`). On the messages WebSocket upgrade the proxy sets the header and removes the `agent_id` query parameter, which the server otherwise accepts as a fallback (`private_app.py:1307-1308`) |
| Stripped | `X-The-Lab-Source` (dashboard-user detection, audit §4), `X-Forwarded-*`, any client `X-Agent-Id`, the `agent_id` query parameter, and `as_user` in JSON bodies of `POST /api/v1/messages` and `POST /api/v1/threads` (`schemas.py:268-326`, `:380`) |
| Served by the proxy | `GET /openapi.json`, filtered per role (below), and `/lab/v1/*` (Section 5) |
| Long requests | `GET /api/v1/wait` held open up to its `timeout` + 30 s (server allows 86 400 s, `routes/overview.py:680`); WebSocket `/api/v1/messages/ws` (`private_app.py:1247`) passed through after the header rewrite |
| Rate and size | ≤ 30 the_lab.api message writes per agent per hour, counted in memory (a restart resets the count); message `text` ≤ `message_max_chars` (**Proposed**) |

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
them, Plan L234); `/instructions` and `/config` (roles come from the system prompt);
`DELETE /messages/{id}`; `/artifacts*`, `/dashboard/*`, `/events`, `/ws`, `/chat`, `/git/*`;
the server's own `/openapi.json`.

**Message rules** (on allowed `MESSAGES` and `THREADS` writes; **Proposed** unless cited).
The addressing fields of a message are `to` (`agent:<id>`, `role:<role>`, `all`, `user`,
`user:<name>`, `thread:<id>`), `notify`, `request.responders`, `in_reply_to`, `answers`,
`thread_id`, and `@` mentions in the text (`schemas.py:261-326`; mentions notify, `:299`).
A new thread adds people through `members` (`schemas.py:394`); an existing one through
`/join` and `/members`.

1. **No humans.** Refused for every agent if `to`, `notify` or `request.responders` names
   `user` or `user:<name>`. Questions for the professor go through
   `request_professor_meeting`.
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
3. **Lab-managed threads** (meetings, key findings, postdoc requests) are written only by lab
   tools. Their ids are the `thread_id` fields of those notebook records, which `serve` holds
   in memory; no second list is kept.
4. Rate and size limits above.

**Refused attempts.** Every refusal by route, role, identity mismatch or message rule is
appended to `state/proxy/refused.jsonl` (`at`, `agent`, `method`, `path`, `rule`,
`body_sha256`) and raises `security.refused`, which pings the owner by Slack and email
(Plan L1081). Pings are grouped per agent: the first at once, then at most one per 10
minutes with a count. The refusal returns HTTP 403 with a JSON body
`{"detail": "<rule>: <one sentence>"}`, which the bridge shows to the agent. Gate refusals of
lab tools are not security events, except `fetch_refused`.

## 7. Console, approvals and commands [WP2b draft; the commands row is WP2a]

| Item | Specification (**Proposed** unless cited) |
| --- | --- |
| Where | Served by `autoresearch serve` on `<sockets>/console.sock`; reached from the laptop with `ssh -L 8765:<sockets>/console.sock <login node>` (Plan L1107; `docs/sites/perlmutter.qmd` §4). the_lab.api's dashboard is reached the same way through `thelab.sock`, with its Basic Auth (Lambda note §3, item 9) |
| Login | Password checked against `secrets/console_password.scrypt` (hashlib `scrypt`, n=2^15, r=8, p=1, 16-byte salt). Success sets a session cookie signed with `secrets/console_key` (32 random bytes made by `autoresearch init`, never mounted, never logged), `HttpOnly`, `SameSite=Strict`, 12-hour lifetime. Every POST carries a per-session CSRF token. Five failed logins in 10 minutes lock the console for 10 minutes and raise `security.console_login` |
| Issuing an approval | The "Needs you" page shows each open `AR` with its subject. The owner approves, rejects (reason required) or sends back (changes required). `serve` appends a decision-log entry `{kind: approval, target: AR-id, value, reason, by: professor, request_sha256: AR.sha256}` |
| Checking an approval | Before acting, `serve` checks that `request_sha256` equals the stored request's hash (an approval of A never covers an altered A) and that the request is still open; a used approval is never applied twice (the request closes with the entry). No signature is added: only `serve` writes the decision log, and agents mount the notebook read-only (review F19). The same applies to professor `mark`, `digest_read` and `originator_confirmation` entries |
| Stand-in (test labs) | provisional (Q-PLAN-3 (a)): a second console socket `<sockets>/standin/console.sock` mounted only into the stand-in's container, with its own password; its entries carry `by: stand_in`. A relay socket `<sockets>/standin/postdoc.sock` exposes only the postdoc's tmux pane (send keys, read screen). Pings to the professor go to `pings.inbox`. All three are removed at graduation |
| Commands (C-29) [WP2a] | `autoresearch start <private repo> [--force-takeover]` checks the lock record and the sockets folder (Section 9), creates the lab's tmux session and runs `autoresearch serve` in it; it is also the cold start. `pause [--hold-queue]` (agents suspended; jobs continue unless `--hold-queue`), `stop [--hold-queue]` (agents wind down and exit, resumable), `resume`, `reload`, `attach postdoc` / detach with the tmux key (Plan L140), `away on\|off`, `status` are clients: each sends one request over `console.sock` (the sockets folder's mode `0700` admits only the owner) and `serve` does the work, so `serve` stays the only writer. `restore <date>` (C-20; records what was lost since the backup) refuses while a live lock record exists. The usage pause uses `pause`; a site ceiling holds only that site's new trials |

## 8. Events and pings [WP2b draft]

Channels: `slack` (incoming webhook), `email` (local `sendmail`), `inbox` (one JSON file per
event in `pings.inbox`, for the stand-in). "Professor" and "owner" resolve through
`pings.professor_channels` and `pings.owner_channels`; `_urgent` adds email
(Plan L1073-1089; the split is the plan's **Proposed** one). Every event is in
`state/events.jsonl`; the table lists only those that ping.

| Event | Route | Source |
| --- | --- | --- |
| `approval.needed` (any `AR` type) | professor_urgent | Plan L1077 |
| `meeting.professor_requested` | professor_urgent, with the file path | Plan L1078, L518 |
| `alert.raised` | professor_urgent | Plan L1079 |
| `lab.paused` (`usage`, `site_ceiling`, `command`) | owner_urgent | Plan L1080 |
| `security.refused`, `security.console_login` | owner_urgent | Plan L1081 |
| `lab_manager.restarted`, `lab_manager.takeover` | owner_urgent | Plan L1082; Section 9. "Could not be restarted" needs an outside watchdog, which Perlmutter does not allow today (Plan L724), so it is not sent |
| `scorer.failed` | owner_urgent | Section 4 |
| `claude_token.expiring` | owner_urgent | Plan L1083; C-43 |
| `usage.reading_missing`, `usage.reading_disputed` | owner_urgent | Plan L851; Section 2.3 |
| `budget.site_ceiling` | owner_urgent | Plan L906 |
| `key_finding.posted`, `key_finding.finalized` | professor | Plan L1084 |
| `report.accepted_by_postdoc` | professor | Plan L1085 |
| `method.disagreement` | professor | Plan L1086 |
| `budget.80_percent` | professor | Plan L1087 |
| `agent.no_progress` | professor | Plan L1088 |
| `digest.ready` | professor | Plan L1089 |
| `agent.permission_prompt_restart`, `agent.stop_gate_exhausted`, `pr.opened`, `pr.conflict` | professor (Slack only) | Plan L781; C-19; Plan L963 |

Delivery is at least once: the pinger records the last delivered `seq` per channel in
`state/pings_sent.json` and resumes from it after a cold start. A ping's text is the event's
`summary` and links; it never holds a hidden case or a per-case full-evaluation number
(Plan L1037).

## 9. Durable writes, safe reads and cold start [WP2a]

**R-READ: reading a file an agent or a trial could have written** (**Proposed**, review F1).
Applies to every lab-side read under an agent's clone or home, a trial folder (`out/`,
`started`, `exit`, logs, the scorer's `result/`), and, inside the scorer container, `/in`.
Agent code knows the host paths (this layout is public), so any path in those trees may be
a link to a file only the owner should read, a FIFO, or a device.

1. **No links.** Open each path component from a trusted folder descriptor with
   `O_NOFOLLOW` (`os.open(name, flags, dir_fd=...)`), or with `openat2` and
   `RESOLVE_NO_SYMLINKS | RESOLVE_BENEATH` where available (Linux 5.6 or later). A link at any
   component is refused. Folder listings use `os.scandir` on the descriptor and refuse link
   entries.
2. **Regular files only.** Open with `O_NONBLOCK` so a FIFO cannot block the open, then
   `fstat` the descriptor and refuse anything that is not a regular file.
3. **Size first.** Check `st_size` against the caller's cap before reading, and read at most
   cap + 1 bytes.
4. **Timeout.** Run the read in a worker thread with a timeout (30 s), so a stalled
   filesystem cannot stop the single `serve` process.
5. **No echo.** An error names the path and the rule, never the file's content.

A refusal makes the trial `invalid` (outputs), drops the reading (usage), or refuses the
fetch (clone shape, gate 3). Tests: a link, a FIFO, a device file and an oversized file in
`out/`, in the agent home in place of `usage.json`, and as `.git` in a clone (a link and a
`gitdir:` file), plus an `alternates` file; and a prediction file in a full evaluation that
links to `/refs/<case>.npy`, which the scorer must refuse. These join S18 and S19.

**Write rules** (C-35, adopted; **Proposed** details):

| File type | How it is written |
| --- | --- |
| JSON and markdown records | Write to `<name>.tmp.<pid>` in the same folder, flush, `fsync` the file, `os.replace` onto the name, then `fsync` the folder. the_lab.api's `jsonio.write_text_atomic(..., fsync=True)` does all but the folder `fsync` (`jsonio.py:47-63`); the lab's one write function calls it and adds the folder `fsync` |
| JSONL logs | Opened with `O_APPEND`; one complete line (with `seq`) per `write`, then `fsync`. On start, a last line without a newline is cut off and logged |
| Notebook commits | After the file write: `git -c core.hooksPath=/dev/null add <file>` and `commit`. On start, a stale `.git/index.lock` with no running git process is removed, and record files written but not committed are committed as "cold-start recovery". This departs from Plan L800 ("a half-made commit is discarded"): a record on disk may already have been acknowledged (next row), so discarding it would lose an acknowledged write |
| Order | A request is acknowledged to an agent or the console only after its record is on disk (Plan L795) |
| One writer | `autoresearch serve` is the only process writing `state/`, the notebook and the library. The lock record below stops a second copy on any node |

**Lock record** `state/serve.lock` (**Proposed**, review F4). Home is shared by all login
nodes, so the lock lives there.

1. `serve` creates it at start with `O_CREAT | O_EXCL` and the durable-write rule, holding
   `host`, `pid`, `process_start`, `started_at` and the sockets folder path. A clean `stop`
   removes it.
2. If it exists and names this host: the old copy is alive if that pid runs with the same
   `process_start`; then `start` refuses. Otherwise the record is stale and is replaced.
3. If it names another host: `start` refuses, saying which host. The owner runs
   `start --force-takeover` only after confirming that the old node is down (for example,
   the old node does not answer or its processes are gone). The takeover is a decision-log
   entry (`kind: takeover`) and raises `lab_manager.takeover`.
4. S16 adds a two-node case: a second `start` on another node while the first runs must
   refuse.

**Submission without double counting** (Plan L799):

1. Append `trial.submit_intent` with the batch id and trial ids.
2. Create the the_lab.api experiment with `meta.lab_batch_id`, then start it.
3. Append `trial.state queued` with the experiment label, or `pending`, `failed` or
   `submit_unknown` as Section 4 says. Slurm's job name is `thelab-<label>`
   (`executors/slurm.py:636`).

**Cold start** (`autoresearch start`), in order:

1. Check the lock record (above).
2. Check the sockets folder (Section 1.2): reuse the recorded one if it passes, refuse if it
   exists and fails, otherwise create a new one; write the lock record with its path.
3. Check both configuration repositories are clean and valid.
4. Repair JSONL tails and the notebook (write rules above).
5. Write `.the_lab/preamble.sh`, and `.the_lab/instance.id` if absent, in both lab clones
   (Section 1.5). Remove the the_lab.api lifecycle lock folder if no git process runs
   (audit §2, P3 risk).
6. Create the Slurm budget file; start both the_lab.api servers, which re-attach to running
   Slurm jobs (`runner.py:223-229`).
7. Reconcile submissions. For each `trial.submit_intent` without a later state, list the
   server's experiments with that `meta.lab_batch_id`:
   - none: create and start it again;
   - one still `pending` in the_lab.api (created but never started): start it, then append
     `queued`;
   - one already started: append `queued`.

   Trials in `submit_unknown` are settled at the first aggregate poll (Section 4).
8. Compute budget counters in memory from run records and results (Plan L796).
9. Re-register agents whose the_lab.api id is missing (Section 6); reload open approvals
   and sealed files, still sealed.
10. Start the proxy and console.
11. Resume agents in admission order (postdoc, reviewers, skeptics and investigators,
    students; Plan L787), each with `--resume` and `--system-prompt-snapshot=off` (Section
    1.4) and a catch-up message through R-VIEW.
12. Emit `lab_manager.restarted`.

S16 tests it by killing the process between each pair of steps.

## 10. Known open details (Plan L1361) [WP2b draft]

| # | Detail | Proposed rule |
| --- | --- | --- |
| 1 | What "redefines" an idea | Any edit to the `claim`, `success_test`, `kill_criterion` or `expected_effect` field of a card or problem whose originator counts as the professor's (C-15). The lab tool refuses it and files a `direction_change` approval request |
| 2 | Which approaches a direction change "touches" | Descendants of the item in the_lab.api's idea graph, plus every approach whose `builds_on` names the item or one of those descendants, transitively (C-15). Only these wait (Plan L293) |
| 3 | Meeting invitations and count | The postdoc may invite anyone; a student may invite the students on its problem, the postdoc is always invited, and the skeptic joins for the critique. A student may call `meetings_per_student` = 2 per problem (C-63) |
| 4 | Away mode numbers | `away.max_students` 1, students paused newest first, `away.unseen_refinement_share` 0.1 (C-64). Problem-finishing reports and live-meeting results wait, with their students paused (Plan L1101) |
| 5 | Limit on full evaluations per problem | `budget.problem.full_evals` = 10. Reason (my reasoning): at alpha = 0.05 the tenth candidate is tested at level 3.0 × 10⁻⁴ (C-14), so later candidates have little power. Selection cases are replaced after `evaluation.selection_max_uses` = 20 uses; every score records its case-set version and ranks compare within one version (C-9). The stand-in sets the test lab's values from the measured noise |
| 6 | Which tool runs the citation check | One lab-side function in the library tool, calling the arXiv API and the Crossref REST API, caching results in the library repository; it runs at `submit_report` and at each commit fetch (C-65, Plan L550) |
| 7 | How lab files are flushed | Section 9 |
| 8 | Folder and file naming for meeting requests | `notebook/meetings/<YYYY-MM-DD>_M-<n>_<slug>.md`, where the slug is the first 6 words of the question, lower case, hyphenated. C-66 proposed a separate `requests/` folder; one folder is used here because the request file is the meeting's record (Plan L529) and `professor: requested` in its frontmatter marks it. The ping gives the path |

## 11. Consistency-pass items this specification touches [WP2a]

Adopted as recommended: C-01 (with D-013's location), C-06, C-07, C-09, C-10, C-11, C-12,
C-13, C-15, C-16, C-17, C-19, C-20, C-21, C-22 (now D-021: callbacks removed, state from
the aggregate query and the trial folders, Section 4.2), C-23, C-24, C-25, C-26 (the investigator reads no hidden code),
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
| C-08 | Adopted in substance: a re-tuned baseline enters as a candidate through `nominate_candidate`; the initial current best is the tuned baseline |
| C-28 | Decided by D-008 (patch a pinned copy); not reopened |
| C-58 | The challenger and the current best run as two experiments submitted together; one lab-written two-commit job is left for Phase 2 |
| C-66 | Naming adopted, one folder (Section 10, item 8) |

## 12. Open points [WP2b, and Phase 2 points raised by WP2a]

The WP2b sections above are drafts. These points stay open until the WP2b pass, which comes
before WP10 (build order, row 2b), or until the phase named.

| Section | Open point |
| --- | --- |
| 3.3 Notebook records | Fixed body headings for each record kind (the role pack's templates, Plan L689); whether intents and idea-note comments need one file each or fit a JSONL log |
| Digest | Which the_lab.api route feeds the facts: `GET /digest` is a deprecated alias of the leaderboard (`routes/overview.py:659`), so the facts come from `GET /orient` (`routes/overview.py:1146`) plus lab records (Lambda note §4, item 5). Exact fact list and layout |
| Meetings | Turn order for positions, critique and synthesis when an attendee is waiting on a long job (Plan L492); how a meeting is marked in the_lab.api, whose thread `kind` is only `discussion` or `suggestion` (`routes/messages.py:1082`, Lambda note §3) |
| Approvals (Section 7) | Removing the stand-in's console and sockets at graduation |
| Console login | The command that sets the password; whether SSH forwarding of a Unix socket works from the laptop through a jump host (C-55) |
| Originator values | Detecting that the professor is attached when he uses raw `tmux attach` instead of `autoresearch attach` (the flag depends on the command) |
| Events and pings | Whether `sendmail` works from a login node (unknown); Slack message layout; the grouping window for repeated pings |
| `/lab` | Final contents per role after the minimal role pack (WP10) is written; where a managed custom command is installed |
| Known open details (Section 10) | The numbers, after the test problem's measurements (Plan L1364-1383) |
| `what_if` (Phase 2) | Whether evaluator patches return, and how: run only on working-evaluation cases, or only after the owner approves the patch (review F9) |
| Heavy scoring (Phase 2) | A scorer that needs a GPU, as a hidden-server kind with its own job (D-014 names heavy scoring) |
| Planted runs (Phase 2) | Whether merged agent code on `main` changes which commit planted runs use (Section 3.4) |
| Slurm budget | Whether NERSC counts in-job `srun` step launches in the 2-per-minute guidance (Section 4.2); a split rule for two instances at one site (Section 2.2) |

**Build-effort estimate** (Plan L1266). To be written in the WP2b pass, in this form, from
measured durations of the packages done by then (WP4, WP6, WP2a, WP7) rather than from the
reviewer's guess of "several weeks" (Plan L1266; "Measure it yourself", Plan L1362):

| Column | Content |
| --- | --- |
| Package | Each WP and spike of the build order, then Phases 2 to 5 as packages |
| Builder sessions | Coding-agent sessions, with the model, from the durations of comparable finished packages |
| Review sessions | One adversarial review per package, plus fix rounds as observed so far |
| Jobs and node-hours | Within `jobs.total_max` and the debug limits (D-020) |
| Owner time | Approvals and supervised runs (Q-PLAN-5, Q-SEC-1) |
| Risk | The proof whose failure would change the package (S1, S6, S11, S12, S14 to S16) |

## Decisions to review first

Items 1 to 12 are in WP2a sections; items 13 and 14 span both.

1. **R-READ and the fetch container** (Sections 9, 5.3). Every lab-side read of an
   agent- or trial-written path refuses links, non-regular files and oversized files, with a
   timeout; the commit fetch runs in a throwaway container. Without this, S18 and S19 cannot
   pass.
2. **Private material is copied per run, never mounted** (Section 1.3). This is a written
   amendment of D-013's wording "mounted into no container": no path of the private
   repository is mounted, and each run gets copies of the minimum it needs. Agent-commit runs
   get only hidden case inputs (full evaluation); only `planted` runs, at the baseline
   commit, get private methods.
3. **Managed settings** (Section 1.4): the whole `/etc/claude-code` folder mounted
   read-only, the Plan L602 keys, `--strict-mcp-config`, `--setting-sources` without
   `project`, and gate 3's refusal of `.claude/`, `.mcp.json`, `CLAUDE.md` and `.the_lab/`.
4. **One trial state machine** (Section 4): no Slurm requeue, retries only as new trials,
   `submit_unknown` for timed-out submissions, every hold is `pending`, and Slurm limit
   refusals wait (D-014) while other submit failures fail (P3).
5. **Failed seeds** (Section 4): a failed seed is rerun once; a second failure leaves the
   candidate not judged. Phase 1 nominations pass the review check as a recorded
   placeholder.
6. **Sockets folder and lock record** (Sections 1.2, 9): a random `/tmp/ar-<hex>` folder
   checked for owner and mode; a lock on home with takeover only by the owner.
7. **Scorer on the login node** (Section 4.1), one at a time, to keep Slurm jobs and queries
   down.
8. **Usage pause is fail-safe** (Section 2.3): any agent reading can pause; only the lab's
   own reading or the owner unpauses.
9. **One lab process and two the_lab.api servers** (Section 1.1), with the second server's
   costs stated there.
10. **Slurm query budget** (Section 4.2): one token bucket shared by both servers and the lab,
    `poll_seconds` 180.
11. **`jobs.total_max` = 4 shared first come, first served** between students' jobs and lab
    jobs during the build (D-020), with a candidate's two jobs submitted together or not at
    all (Section 2.3). A student can therefore wait behind lab jobs.
12. **Phase 2 to 4 sections optional in Phase 1** (Section 2.1), and evaluator patches out of
    `what_if` until Phase 2.
13. **Approvals bound to the request's hash**, without a signature, and the
    `professor_present` originator that needs console confirmation (Sections 3.2, 7).
14. **Provisional choices from open questions:** Welch's test (Q-STAT-1), the unseen-refinement
    count (Q-PLAN-2), the stand-in's routes (Q-PLAN-3), the package name (Q-NAME-1), the
    shared token path (Q-SEC-1); and the numbers proposed here for the test lab (approval
    thresholds, pool defaults and ceilings, `full_evals` 10, `selection_max_uses` 20,
    `lab_checks` 2, the communication limits), with two still missing
    (`budget.project.perlmutter`, C-40; `acceptance.delta`, measured).

## Confidence

- **Sure:**
  - the the_lab.api facts cited by `file:line`, each read at `3641d23` here or in the audit.
    Re-read for this revision: `#SBATCH --requeue` (`executors/slurm.py:646`), the trusted
    preamble (`executors/slurm.py:429-460`, `routes/experiments.py:192`), `instance.id`
    (`store.py:143-151`), registration fields and the cap (`routes/agents.py:82-150`),
    pruning skips a null pid (`agents.py:586-589`), the WebSocket's `agent_id` fallback
    (`private_app.py:1307-1308`), the message fields (`schemas.py:261-326`, `:394`),
    `SCRIPT_GUARD` (`deps.py:74-79`), and `acceptance_test`'s input checks
    (`autoresearch/acceptance.py:179-193`);
  - the Claude Code flag and setting names, from SP-cli (version 2.1.336);
  - the mapping of every plan-named setting into the schema, checked against Plan L899-920
    and checklist B7.
- **Fairly sure, needs a proof:**
  - that uvicorn serves the_lab.api on a Unix socket and that `connect()` works through a
    read-only mount (SP-uds, S11);
  - the behaviour of the managed keys, the read-only folder mount, `--setting-sources`,
    `--strict-mcp-config`, `--system-prompt-snapshot=off` and `--env-file` (SP-agent,
    Section 1.4);
  - the podman-hpc GPU flag (S14);
  - that the fetch container and the host-side checks stop the link, `gitdir:` and
    `alternates` attacks (SP-gitfetch, extended; S19). The review's reading that git's local
    transport follows them is untested; the rule refuses them either way;
  - that a forwarder in one container is unreachable from another (SP-fwd);
  - `fsync` behaviour and `O_EXCL` creation on NERSC home (S16);
  - that GNU `sync <file>` is available on compute nodes (WP5);
  - Hydra's override parser call (WP5).
- **WP2b sections** are drafts; Section 12 lists what is open in them.
- **Unsure:**
  - whether two the_lab.api servers fit the login node's memory with every agent running
    (S5);
  - whether `podman pause` works rootless on a login node, which decides whether `pause`
    freezes or stops agents (S8);
  - whether in-job `srun` counts against NERSC's query guidance (Section 4.2);
  - whether a lab-side usage reading (`sdk_usage`, C-23) exists in a usable form; without it
    only the owner unpauses;
  - that a student waiting on `jobs.total_max` can infer that lab jobs run; this is accepted
    as a small side channel;
  - the right numbers in Section 10, which are judgments to be revised after the test
    problem's measurements.
- **Mine, not from sources:** every **Proposed** rule, in particular the seven choices of the
  summary, R-READ and R-VIEW as single rules, the `H-` id sequence, the failed-seed rule's
  alpha accounting, per-agent sockets, the event journal as the trial-state store, and the
  full-evaluation limit of 10.

## Connections

- Binding an approval to the request's hash is the same idea as approving a transaction
  digest rather than a description of it; without a second writer to the log, the hash is
  what matters.
- The event journal with derived state is event sourcing; it is what lets cold start
  recompute budgets instead of trusting a counter.
- R-READ answers the confused-deputy problem: a privileged reader acting on paths chosen by
  an unprivileged writer (Hardy, 1988, *ACM SIGOPS Operating Systems Review* 22(4), 36-38).
  `openat2` with `RESOLVE_BENEATH` was added in Linux 5.6 for this case.
- R-VIEW is a defence against adaptive overfitting of a holdout: every extra bit returned
  from it reduces its validity (Dwork et al., 2015, *Science* 349, 636-638, "The reusable
  holdout"). Rounding to `delta` is the plan's version of that defence, and it only works if
  every path out is rounded.
- Sealed positions are the agent version of a sealed-bid or blinded review step, which the
  plan adds to the Virtual Lab's meeting format (Plan L99).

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
