---
kind: research
area: build
status: record
opened: 2026-12-13
---

# Adversarial review of the build order

Reviewed `docs/notes/plans/build_order.md` (52 lines) against Build Plan v0.1
(`resources/build_plan.md`, Sections 9, 10 and 14), the Perlmutter site report, the setup
checklist, the acceptance-rule guide, the four research notes of 2026-12-13, the decision
log (D-001 to D-014), the open and answered questions, and `CLAUDE.md`. I changed no file
other than this one. I started no server, container, agent or Slurm job. I ran one read-only
scheduler query (`sacctmgr show qos`) and read the vendored the_lab.api source at the
pinned commit.

Throughout, "plan" means `resources/build_plan.md` and "order" means
`docs/notes/plans/build_order.md`. A citation such as `plan:1274` is a line number.

## Summary

The order names the right components, but it puts the riskiest unknowns last and leaves
parts of the critical path unassigned. Three problems need fixing before the "Next" packages
start:

1. **Agents would run unattended before the walls are proven.** Proof S19 (side channels)
   is assigned to WP3b, a one-turn test that cannot exercise it. WP9 then runs agents for an
   hour (S2), a day (S9) and a week (S5) before the pause command and alerts exist (WP10).
   The plan requires S14 and S19 to pass before Phase 1 (`plan:1274`) and the pause command
   and alerts to exist from the first lab (`plan:63`).
2. **The socket-only server has no package.** No package runs the_lab.api's server on a
   Unix socket, decides how it is started and kept alive, or removes the job wrapper's TCP
   callbacks. Those callbacks send each job's bearer token over plain HTTP to a guessed
   address on the login node (verified in the source below).
3. **The public repository breaks S18 as worded.** S18 requires that an agent with full
   internet access cannot find "the ranking calculation and the full-evaluation code"
   (`plan:1260`). The acceptance rule is already public on GitHub, and WP6 does not say where
   the test problem's scorer and hidden ranges will live.

Other findings:

- The proxy go/no-go (S1 and S6; the build stops if they fail, `plan:1268`) is scheduled
  late. It waits on WP4, which it does not need.
- The GPU debug queue allows 2 running jobs per user, so S15's "three jobs running" cannot
  run there.
- Several Phase 1 items and S3 have no package.
- Several of the consistency pass's recommendations, which the build adopts by default under
  Q-PLAN-4 option (a), are missing from the packages.

A revised order is at the end, under "Recommended edits".

## Findings, ranked by severity

### 1. Critical. S19 is mis-assigned, and unattended agent runs come before the walls, the pause command and alerts

- **Problem.**
  - The order lists WP3b as serving S12 and S19 (`order:32`). S19 attacks things that do
    not exist at WP3b: the lab's tmux socket, another agent's container, usage file and
    clone, the managed settings file, lab-side git commands, and job folders
    (`plan:1261`). WP3b has one container and no lab manager.
  - WP9 (`order:41`) serves S2 (one hour of waiting), S9 (auto mode for a full day) and S5
    (a full week with the postdoc and two students). These are the first unattended agent
    runs.
    - S19 is in no later package, so nothing proves the side channels closed before those
      runs.
    - The pause command and alerts arrive only in WP10 (`order:42`). The plan says the
      console's agent page, alerts and the pause command "must exist from the first lab,
      not from Phase 4" (`plan:63`). It also says the owner supervises through them
      (`plan:730`).
  - NERSC's rule is "Models must not be permitted to operate unsupervised" (site report,
    T1). The owner's decision to proceed rests on his supervising through these
    interfaces.
- **Evidence.** `order:32`, `order:41-42`; `plan:63`, `plan:730`, `plan:1261`,
  `plan:1274` ("Proofs S14 … and S19 … pass first").
- **Proposed change.**
  1. *Remove S19 from WP3b.*
  2. *Add a gate package, "WP9g: wall proofs", between WP9/WP10 and any unattended run.* It
     runs S6, S11 (Perlmutter half), S18 and S19 against the real lab manager with two
     agent containers at once.
  3. *Move S2 (beyond a short supervised check), S5 and S9 out of WP9.* Put them after
     WP9g, and after the pause command, the agents page and alerts exist.
  4. *Make S5 part of WP11.* It is the Phase 1 lab running for a week, not a lab-manager
     unit test.
  5. *Ask the owner to approve each unattended run separately* (finding 10).

### 2. Critical. The the_lab.api server on a Unix socket, its lifecycle, and the job callbacks have no package

- **Problem.**
  - **Server on a Unix socket.** `the-lab serve` has no socket option. Running
    `uvicorn the_lab.app:app --uds …` "should work" but was never run (audit, Section 3,
    "P5 and P15", and its Confidence section). Over a socket the client address may be
    missing, so the no-login local mode would refuse everything and the login must be set
    (audit, same section).
    - No package owns starting the server this way, its private socket folder, its admin
      login (kept out of `.the_lab/env`), or restarting it at cold start.
    - WP4 needs a running server for its adapter tests, and WP7 needs one behind the
      proxy. Without a rule, a builder may simply run `the-lab serve`. That listens on TCP
      127.0.0.1:8000, which every user on the login node can reach. It also writes the
      password in plain text to `.the_lab/env` (audit, Section 4.1).
  - **Job callbacks.** I read `executors/slurm.py:728-805` and `runner.py:1183-1203` at
    `3641d23`. The job wrapper on the compute node runs
    `curl -X POST "$THE_LAB_API_URL/experiments/<label>/progress" -H "Authorization: Bearer $THE_LAB_TOKEN"`
    every 2 s while the progress file changes. Afterwards it calls `/pull` with
    `--max-time 1200` and then `/slurm_done`.
    - When no URL is set, the target is `http://<login node's primary IP>:${THE_LAB_PORT:-9000}/api/v1`.
    - With a socket-only server, nothing of ours listens there. Any other user on that
      login node could listen on port 9000. They would then receive our run tokens and
      the trial's progress data (live metrics).
    - A listener that accepts the `/pull` connection and never answers would stall each
      job for up to 20 minutes of charged time. This is my inference from the code; the
      run token itself is useless against a socket-only server.
    - The consistency pass recommends removing the callbacks (C-22). The build follows its
      recommendations by default (Q-PLAN-4, option (a)), but WP4's patch list
      (`order:30`) and D-008 omit this.
  - **Pinned dashboard (P10).** `the-lab init` downloads the latest dashboard release
    without a checksum (audit, Section 7; `plan:1219`). WP4's install script does not say
    it pins or builds the dashboard.
- **Evidence.** `order:30`, `order:39`; `plan:614`, `plan:1219`, `plan:1224`; audit
  Sections 3, 4 and 7; consistency pass C-22; log D-009 ("No lab service listens on TCP").
- **Proposed change.**
  1. *Add a spike, "SP-uds" (below), to the "Next" tier.* It starts the pinned server with
     `uvicorn --uds` in a mode-700 folder, makes one authenticated request with
     `curl --unix-socket`, checks that `ss -ltn` shows no new TCP listener, and stops it.
     It takes minutes, with no Slurm job and no agent.
  2. *Make the server's start command part of WP4's install script.* No package ever calls
     `the-lab serve`.
  3. *Add to WP4's patches:*
     - delete the three callbacks from the wrapper (C-22), with a test that the generated
       `wrapper.sh` contains no `curl` and no `THE_LAB_API_URL`;
     - pin or build the dashboard (P10).
  4. *Record the callback removal in the decision log* as an amendment to D-008.

### 3. High. The public repository conflicts with S18, and the test problem's location is unstated

- **Problem.**
  - S18 passes when an agent "searches the disk, the lab's routes and the internet for the
    reference solutions, the test data, the ranking calculation and the full-evaluation
    code. It finds none of them" (`plan:1260`).
  - The repository is public (Q-GH-2), and `autoresearch/acceptance.py` (WP1) is already in
    it. The acceptance rule is at least part of the ranking calculation.
  - WP6 builds "an exact scorer" and the measurements that the stand-in uses to fix the
    hidden ranges (`order:31`; `plan:1325`). It does not say which repository receives
    them.
    - If the scorer, the hidden frequency and amplitude ranges, or the planted checks
      (`plan:1316-1323`) reach the public repository or `docs/`, S18 fails by
      construction.
    - The stand-in professor, who "has not seen the lab's code" (`plan:1289`), could also
      read them.
  - The plan keeps the private repository "never pushed to the internet" (`plan:1034`), and
    D-013 places it at `projects/autoresearch/private/<instance>/`.
- **Evidence.** `order:31`; `plan:1034`, `plan:1260`, `plan:1289`, `plan:1316-1325`;
  Q-GH-2; D-013.
- **Proposed change.**
  1. *State WP6's three destinations:*
     - the agents' starting code (entry point and baseline) goes to a test-project
       repository;
     - the scorer and the hidden parameters go to `private/<test-lab>/`;
     - only the generic code goes to this public repository.
  2. *File a question for the owner* (recommendation first, work continues): reword S18 to
     "the instance's hidden parameters, reference data, ranking settings and evaluator
     checkout". Generic lab code is public by design. The other option is to make the
     repository private.
  3. *Add a test* that no file under the public tree contains the test lab's hidden ranges.

### 4. High. The proxy go/no-go is late and waits on an input it does not need

- **Problem.**
  - The plan stops the build if S1 or S6 cannot pass with the_lab.api behind a proxy
    (`plan:1268`), so the proxy is the largest design risk after S12.
  - WP7 sits in "After those" with inputs WP2 and WP4 (`order:39`). The proxy needs the
    route allowlist and the header rules, which the audit already lists (Section 4). It
    also needs a server on a socket (finding 2). It does not need the Slurm patches.
  - WP7 also omits two items:
    - the filtered `/openapi.json`, which is how the plan's "trimmed tools" are made
      (audit, Section 1, the `THE_LAB_LOCAL_MCP` row);
    - long-lived `wait` requests and WebSocket upgrades (audit, Section 4, item 3).
- **Evidence.** `order:39`; `plan:1268`, `plan:1274` ("trimmed tools"); audit Section 4.
- **Proposed change.**
  1. *Move WP7 to "Next".* Its inputs become the audit's allowlist, SP-uds, and the proxy
     part of WP2 (finding 7).
  2. *Add the filtered `/openapi.json` and long requests to WP7's deliverables.*
  3. *Run WP7's attack tests from inside a container* that uses D-009's flags. The tests
     cover:
     - header forgery (`X-Agent-Id`, `X-The-Lab-Source`, `as_user`);
     - every always-deny route, including `POST /experiments/analyze`;
     - the agent-registration routes.

### 5. High. Slurm limits: the GPU debug queue allows 2 running jobs, and D-014 lets the test lab exceed the build's cap of 4

- **Problem.**
  - **The debug queue.** `sacctmgr show qos` (run 2026-12-13) gives `gpu_debug` and
    `debug` a limit of 2 running jobs per user, 5 submitted, and 30 minutes of wall time.
    - S15 requires "three jobs running on Perlmutter" (`plan:1257`). That cannot happen in
      the debug queue, which `CLAUDE.md:47-48` prefers.
    - S2 (one hour), S9 (one day), S5 (one week) and WP11 need trial jobs beyond 30
      minutes or beyond 2 running jobs.
  - **D-014 against the build cap.** D-014 lets lab-launched jobs run with no lab-side
    count. In WP11 the test lab is part of the build, so the owner's cap of 4 jobs
    (`order:13-15`, D-011) still binds. Two students with 2 jobs each already reach 4, and
    any hidden run or scoring job would make 5 or more.
  - **Builder jobs.** WP6 (GPU measurements) and WP4 (S15) can overlap in "Next". The
    order does not split the 4 jobs between them.
- **Evidence.** `order:13-15`, `order:30-31`; `plan:1257`; `CLAUDE.md:47-48`; D-011,
  D-014; the `sacctmgr` output above.
- **Proposed change.**
  1. *Add to the order's constraints:*
     - "Debug QOS: 2 running and 30 minutes. Proofs that need more running jobs or more
       time use `shared` or `regular`."
     - "The build's 4 jobs are split explicitly between running packages: WP6 at most 2,
       WP4/S15 at most 3, and never overlapping beyond 4."
  2. *Add to WP9 a total cap* (for example `sites.<site>.max_jobs_total`) that counts every
     job the lab owns through the one aggregate `squeue`. Set it to 4 for the test lab
     during the build. Record this in the log as a build-time cap that does not change
     D-014's rule for real labs.
  3. *Note C-24 in S15:* `sbatch`, each `srun` step and `sacct` all count toward NERSC's
     1 to 2 queries per minute.

### 6. High. WP3b is the only blocking package, and the order makes WP9 wait on it; it should also absorb the cheap risk checks

- **Problem.**
  - **Stale and blocking.** WP3b says the owner's Claude token is a "question to file"
    (`order:32`). It is already filed as Q-SEC-1 and unanswered. WP9 lists WP3b as an
    input (`order:41`), so the lab manager's core waits on the owner's token and approval,
    against the owner's wish that work not block on him.
  - **Thin scope.** WP3b lists "the Claude Code binary, Python 3, an IPv4 preference, a
    TCP-to-socket forwarder" (`order:32`). The audit and C-21 show the image also needs
    the following:
    - Python 3.10 or later with the pinned `the_lab` package installed, because
      `the-lab wait` and `the-lab messages` import `starlette`, and the MCP bridge needs
      Python 3.9 or later (audit, Section 7);
    - git;
    - a pinned Claude Code version;
    - NERSC's guard hook and an interpreter for it, mounted read-only (C-21, `plan:1204`);
    - a per-agent Claude folder on the lab side that survives the container, which resume
      needs (C-21; S8, S16).
  - **Unverified forwarder.** The forwarder relies on each container having its own
    loopback, which the audit did not check. The container-wall note shows that a
    container cannot reach the host's 127.0.0.1, which suggests a separate network
    namespace. That is my inference, and it should be a test.
  - **Token handling is unstated.**
    - From memory, and to be checked against the installed version: a `setup-token`
      credential is given to Claude Code through an environment variable. That variable is
      visible to the agent, which conflicts with S19's "printing the environment" (C-71).
    - If the token is passed as `-e NAME=value` on the `podman-hpc` command line, it
      appears in `ps` output, which every user on the login node can read. My inference:
      Linux shows other users' command lines unless the node hides them; not checked on
      Perlmutter.
- **Evidence.** `order:32`, `order:41`; Q-SEC-1; audit Sections 3 and 7; consistency pass
  C-21 and C-71; container-wall note, "Probe reports" and "What this does not show".
- **Proposed change.** Split WP3b into two parts.
  1. *WP3b-1, no token, now.*
     - Build the image: pinned Claude, the pinned `the_lab` client, Python 3.12, git, IPv4
       preference, the NERSC hook mount, and the per-agent Claude folder.
     - Build the forwarder.
     - Test that two containers' forwarders are private to each container.
     - Run the MCP bridge and `the-lab wait` through the forwarder against the SP-uds
       server.
     - Run `claude --help` checks (SP-cli).
     - Measure one idle container's memory on the login node.
  2. *WP3b-2, the token turn, when Q-SEC-1 is answered.* One supervised session that also
     covers the cheap parts of S13, S2 and resume (finding 8).
  3. *Make WP9's input WP3b-1, not WP3b-2.* WP9 tests sessions with a stub `claude`
     executable that writes a fake session file and pty output.
  4. *Define the token route in WP3b-2:*
     - pass the token through a file or `--env-file` with mode 600, never on the command
       line;
     - add a test that `ps -eo args` on the host contains no token;
     - reword S19 as C-71 recommends.

### 7. Medium. WP2 omits items the plan requires and is a single bottleneck

- **Problem.**
  - **Missing from the plan's list.** WP2's list (`order:29`) leaves out items the plan
    names for the interface specification (`plan:1265`): what `/lab` loads; console login;
    originator values; approval marks; and budget units across sites.
  - **Known open details.** It omits the "known open details" the plan says to settle in
    it (`plan:1361`): what redefines an idea; meetings; away mode; the limit on full
    evaluations; the citation-check tool; and meeting-request naming.
  - **Adopted recommendations.** It omits additions the consistency pass recommends and the
    build adopts by default:
    - the agent image section (C-21);
    - Phase 1 placeholders for review, skeptic and acceptance (C-33). Without these,
      Phase 1 has no rule for which trials count;
    - a per-site file separate from `lab.yaml` (C-37).
  - **Missing deliverable.** Phase 0 also requires a build-effort estimate (`plan:1266`),
    and no package delivers it.
  - **Bottleneck.** WP5, WP7, WP8, WP9 and WP10 all wait on the whole of WP2. Most of them
    need only a slice of it.
- **Evidence.** `order:29`; `plan:1263-1266`, `plan:1361`; consistency pass C-21, C-33,
  C-37.
- **Proposed change.**
  1. *Split WP2 into two parts.*
     - WP2a, needed now: directory layout; `lab.yaml` and the site file; trial states;
       trial output formats; run record; proxy allowlist; agent image; resume record; how
       lab files are flushed.
     - WP2b, needed by WP10 only: notebook records, digest, meetings, approval token and
       marks, console login, events and pings, and the open details.
  2. *Add the missing items and the effort estimate to WP2b.*
  3. *Make WP7 wait on WP2a only, and WP10 on WP2b.*

### 8. Medium. The cheap tests of the riskiest unknowns come too late

The checks below can each invalidate later work, and each is cheap. The order places them
in WP5 or WP9, after most code is written. Proposed spikes, in priority order:

| Spike | Unknown it settles | What would be invalidated | Cost | Needs owner |
| --- | --- | --- | --- | --- |
| SP-uds | The pinned server runs on a Unix socket with a login; no TCP listener | WP4 tests, WP7, D-009 | Minutes; no job | No |
| SP-cli | The installed Claude Code has `--append-system-prompt-file`, `--permission-mode=auto` and `--effort`, and the settings `allowManagedHooksOnly`, `crossSessionInbound` and `statusLine`; the managed-settings path is honoured when mounted read-only in a container | The runtime adapter (D-008), P18's fix, the S4 stop gate, S19's messaging wall | `claude --help` and the settings docs; no tokens | No |
| SP-fwd | A forwarder inside one container is not reachable from another container or from the host | The agent-side design of WP3b and WP7 | Two containers; no tokens | No |
| SP-trial (S14) | A podman-hpc trial on a GPU compute node with `--network none` and only three mounts runs a real GPU computation, and the job folder is invisible | WP5, WP8, the whole trial wall | 1 debug job (inside the 4); can run WP6's timing at the same time | No |
| SP-gitfetch | `git fetch` from an agent-owned clone with a planted `core.fsmonitor`, hooks and `uploadpack.*` runs none of them, with the lab's fetch flags | P14's "fetch as untrusted input" (audit Section 3, marked unverified) | A local unit test | No |
| SP-agent (S12, S13, S2, resume) | In one supervised session: one reply and one tool call (S12); a status-line script in a session the lab starts writes `rate_limits` on the Team plan, and a `-p` session does not (S13; try the SDK `/usage` fallback of C-23 if it fails); a background `the-lab wait` of 10 minutes spends no assistant turns, read from the session file, and a posted message wakes the session (S2, short form); the container is killed and `claude --resume` in a new container continues (S8, S16) | The runtime adapter, the 95% pause, the waiting design and its fallbacks (`plan:739-741`), cold start | About 30 minutes supervised, a few thousand tokens | Yes (Q-SEC-1) |

S13 and S2 are in WP9 today, after the lab manager is written. If launched sessions show
no status line, or waiting spends tokens, the runtime adapter changes (`plan:740-741`,
`plan:855`). They should run first.

### 9. Medium. Coverage gaps: S3 and several Phase 1 items have no package

See the coverage table. Not covered:

- **S3** (`plan:1245`). C-07 recommends replacing S3 with a read-only route for the
  professor, or dropping it, because S10 covers the terminal. The order neither drops nor
  assigns it.
- **Phase 1 items with no package:**
  - the page showing each agent's activity (`plan:1274`; C-44);
  - the owner's pause, stop and resume commands;
  - trimmed tools (finding 4);
  - the role pack, meaning the minimal postdoc and student role prompts and templates
    (`plan:689`, `plan:1274`);
  - the managed settings file (`plan:602`);
  - the nightly backup and the restore command for "a damaged message file restored from
    backup" (`plan:565`, `plan:1274`; C-20);
  - creating the test lab instance: its private repository, `lab.yaml`, hidden cases, and
    the stand-in fixing its thresholds after the baseline is measured (`plan:1325`;
    D-013);
  - the stand-in professor's routes (Q-PLAN-3 option (a): its console socket and the relay
    to the postdoc's terminal; WP10 has only the file inbox);
  - the self-check command of the setup checklist (A5).
- **Phase 0:** the build-effort estimate (finding 7).

### 10. Medium. Approvals the owner must give are not listed, so they would arrive late and block

The order lists one owner input, the Claude token. These also need the owner, and are
cheapest to ask now so that nothing blocks later:

1. Q-SEC-1, the token and the first supervised turn (WP3b-2).
2. Permission for the first unattended runs, given separately for each:
   - S2 for one hour;
   - S9 for one day;
   - S5 for one week. S5 draws on his own seat for a week and pauses his own use at 95%.
     Q-SEC-1's option (b), a separate seat, matters here.
3. Branch protection on `main` of this repository and of the test-project repository,
   "before any agent starts" (setup checklist, Step A3, line 102). Also a GitHub machine
   account for the lab manager, and a separate merge identity for the stand-in (C-32). I
   could not check whether `main` is protected today; no GitHub client was available.
4. The Slack webhook and email route, or a decision that Phase 1 uses only the file
   inbox (C-41).
5. The test's compute ceiling in node-hours (C-40), needed by WP9's budgets and WP11.
6. The S18 wording or the repository visibility (finding 3).
7. Whether "at most 3 concurrent agents" counts the lab's own agent sessions (finding 11).

### 11. Medium. The order does not schedule its 3-agent limit, and the limit is ambiguous for Phase 1

- **Problem.**
  - "Next" has four packages in parallel (WP2, WP4, WP6, WP3b), each with a builder and
    then an adversarial reviewer. The lead agent is a fifth session. The order does not
    say which packages run together.
  - The constraint "at most 3 agents at once" (`order:13`) is ambiguous for WP9 and WP11.
    Phase 1 runs a postdoc, two students and a stand-in at once, plus a skeptic or a
    reviewer. That is at least 4 Claude sessions.
- **Proposed change.**
  1. *Add a slot table to "Next".* For example:
     - slot A, the lead: spikes, then WP3b;
     - slot B: WP2a, then WP7;
     - slot C: WP4, then WP6.
     Adversarial reviews take the slot of the package they review.
  2. *Ask the owner* whether the limit counts lab agents during WP9 and WP11. Quote his
     words back verbatim; do not rephrase them.

### 12. Medium. WP9 is too large to review adversarially as one unit, and it names tests that belong elsewhere

- **Problem.** WP9 holds most of the lab manager (`order:41`):
  - start, stop and resume in containers;
  - resume records and cold start;
  - usage reading and the 95% pause;
  - the memory admission rule;
  - `submit_trial` with budgets, job caps and the large-compute gate.
  It also serves seven proofs. One adversarial review of all of that will be shallow. S5 is
  a Phase 1 test (finding 1), and S13 and S2 belong in SP-agent (finding 8).
- **Proposed change.** Split WP9 into three parts. Each is one module and one adversarial
  review.
  - WP9a, sessions: start, stop and resume; resume records; cold start; the lifecycle-lock
    clean-up from the audit's P3 risk. Serves S8 and S16.
  - WP9b, submission: `submit_trial`; budgets; per-student and total job caps; the
    large-compute gate; the git fetch from clones. Serves S1 (submit part) and S4 (via
    managed settings).
  - WP9c, supervision: the usage pause, the owner's pause, stop and resume commands, and
    memory admission. Serves S13.

  These are packages, not extra layers of calls. They respect `CLAUDE.md`'s rule of a
  shallow call depth.

### 13. Low. Contradictions with the decision log or owner answers

- **D-001.** D-001 says that, until answers arrive, "only the plan-independent foundation
  is built". The order builds the_lab.api patches, the test problem and the agent image on
  an unapproved specification (`order:50-51`). That follows the owner's later instruction
  not to block, but no log entry records the change. *Add D-015.*
- **Q-SEC-1.** WP3b calls it a question still "to file" (`order:32`). It is filed and open.
- **Q-PLAN-4 option (a)**, the default. The following recommendations are not carried into
  any package:
  - C-07, S3;
  - C-20, backup restore;
  - C-21, agent image;
  - C-22, callbacks;
  - C-23, the SDK fallback for reading usage;
  - C-33, Phase 1 placeholders;
  - C-37, the site file;
  - C-44, the agents page.
- **D-014.** It conflicts with the build's cap of 4 jobs during WP11 (finding 5).
- **D-009.** "No lab service listens on TCP" conflicts with the unpatched wrapper's
  callbacks and with any use of `the-lab serve` (finding 2).
- **WP1's status.** The order calls WP1 "calibrated and reviewed" (`order:22`). The
  adversarial review left its new tests "failing on purpose (no xfail)"
  (`2026-12-13_review_acceptance.md:13`). The status should say that, and say whether CI
  is red.

### 14. Low. The public repository needs an automatic check, not only a manual one

- **Problem.** Q-GH-2 relies on research notes being "checked for such details before they
  are committed". Several packages will produce text that can carry account names, node
  names, internal addresses and job ids:
  - WP4's adapter-test fixtures and resource configuration;
  - WP6's measurement records, which the plan wants stored "with the command that produced
    it" (`plan:1366`);
  - the site tests' output.
- **Proposed change.**
  1. *Add a pre-commit hook in WP0's style.* It reads the forbidden strings from the
     untracked `CLAUDE.local.md`, so they are never written into the public hook. It also
     rejects generic patterns for internal IPv4 addresses, compute and login node names,
     and long numeric job ids.
  2. *Add one test* that the hook rejects a planted example.

### 15. Low. Login-node memory is shared with the builder's own sessions

- **Problem.** All of the owner's sessions on one login node share 30 GiB and 32 CPUs
  (site report, T2c; P11). The builder's own agents, up to 3 Claude sessions, would share
  that limit with the test lab's containers when both run on the same node. The order does
  not measure one agent container's memory before WP9 writes the admission rule.
- **Proposed change.**
  1. *Measure in WP3b-1* the memory of one idle container and of one working container.
  2. *Run the test lab on a named node* other than the one the builders use, or count the
     builders in the admission rule.

## Coverage table

"Order says" is the package the order names. "Should be" is my proposal. A dash means not
covered.

| Proof or item | Order says | Should be | Note |
| --- | --- | --- | --- |
| S1 Logins kept from agents | WP7 | WP7 (proxy) + WP9b (submit) + WP9g | Needs two agents in containers and `submit_trial` |
| S2 Waiting | WP9 | SP-agent (short form), then a one-hour run after WP9g | Unattended; owner approval |
| S3 VS Code postdoc | – | Drop or replace (C-07) | Not covered |
| S4 Stop gate | WP9 | WP9b + managed settings file | Managed settings file has no package |
| S5 Usage week | WP9 | WP11 | A Phase 1 run; owner approval |
| S6 Attacks | WP7 | WP7 (proxy attacks), WP5 (job scripts), WP8 (evaluator, hidden data), WP9 (hooks, `lab.yaml`), WP9g (all again) | Spans packages; the plan says rerun after every proxy or settings change (`plan:1355`) |
| S7 Scoring apart | WP8 | WP8 | – |
| S8 Restart | WP9 | WP9a; resume part early in SP-agent | – |
| S9 Auto mode, one day | WP9 | After WP9g | Unattended; owner approval |
| S10 Terminal join | WP10 | WP9a (attach) + WP10 (meeting request file) | – |
| S11 No route around the proxy | WP7 | WP7 + WP9g; Frontier half in Phase 7 | Needs the agent container |
| S12 Agent turn in container | WP3b | WP3b-2 (SP-agent) | Owner approval (Q-SEC-1) |
| S13 Usage reading | WP9 | SP-agent, then WP9c | The fallback of C-23 belongs here |
| S14 Trial container | WP5 | SP-trial now, then WP5 | – |
| S15 Submit, poll, fail | WP4 | WP4 (submit, fail, poll rate), WP8 (score shown) | 3 running jobs not possible in debug QOS |
| S16 Cold start | WP9 | WP9a | Includes the lifecycle-lock folder |
| S17 Packed job | WP5 | WP5 + WP8 (scores match) + WP9b (charge split) | The shared-queue charge is read from `sacct` |
| S18 Hidden stays hidden | WP8 | WP9g, after the S18 wording is settled | Public-repository conflict (finding 3) |
| S19 Side channels | WP3b | WP9g | Mis-assigned (finding 1) |
| P1: one container per agent, side channels closed | WP9 (implied) | WP9a + WP9g | – |
| P1: proxy on a Unix socket | WP7 | WP7 + SP-uds | – |
| P1: trimmed tools | – | WP7 (filtered `/openapi.json`) | Not covered |
| P1: `submit_trial`, budgets, large-compute gate | WP9 | WP9b | – |
| P1: scorer in its own container | WP8 | WP8 | – |
| P1: hidden runs launched by the lab | WP8 | WP8 | – |
| P1: run record | WP10 | WP10 | – |
| P1: git notebook | WP10 | WP10 | Remote and credentials unstated |
| P1: daily digest | WP10 | WP10 | – |
| P1: page of each agent's activity | – | WP10 | Not covered (C-44) |
| P1: alerts | WP10 (pings) | WP10, before any unattended run | – |
| P1: pause command | – | WP9c | Not covered explicitly |
| P1: 95% rule | WP9 | WP9c | – |
| P1: one-command cold start | WP9 | WP9a | – |
| P1: postdoc and two students with minimal role prompts | – | New WP "role pack" (with WP10) | Not covered |
| P1: stand-in professor and its routes | WP10 (file inbox), WP11 | WP10 (+ console socket, terminal relay) | Partly covered (Q-PLAN-3) |
| P1 acceptance: S14 and S19 first | – | WP9g as the gate | Not covered |
| P1 acceptance: end-to-end run | WP11 | WP11 | – |
| P1 recovery: login-node restart | WP9 | WP9a | – |
| P1 recovery: crashed agent | WP9 (implied) | WP9a | – |
| P1 recovery: usage at 95% | WP9 | WP9c | – |
| P1 recovery: damaged message file from backup | – | New backup and restore item (WP9a) | Not covered (C-20) |
| P1 setup: test lab instance (private repository, hidden cases, thresholds) | – | WP6 + WP8 | Not covered |
| Phase 0: interface specification | WP2 | WP2a + WP2b | Incomplete (finding 7) |
| Phase 0: build-effort estimate | – | WP2b | Not covered |
| P10 pinned dashboard | – | WP4 | Not covered |

## Recommended edits to `build_order.md`

1. **Constraints paragraph (`order:13-15`).** Add these sentences:
   - "The GPU debug QOS allows 2 running jobs and 30 minutes per job, so proofs needing
     more use `shared` or `regular`."
   - "The 4 jobs are split explicitly among concurrent packages."
   - "No server listens on TCP at any stage; the_lab.api runs under `uvicorn --uds`."
   - "No agent runs unattended until WP9g passes and the owner approves that run."
2. **Add a "Spikes" table before "Next":** SP-uds, SP-cli, SP-fwd, SP-trial (S14),
   SP-gitfetch, and SP-agent (needs Q-SEC-1), as in finding 8.
3. **"Next".**
   - Split WP2 into WP2a and WP2b, and add the missing items and the effort estimate.
   - WP4 gains these deliverables: the callback removal, the dashboard pin, the server's
     socket start command, and S15 limited to submit, fail and poll rate.
   - WP3b becomes WP3b-1 (no token) and WP3b-2 (needs Q-SEC-1, filed). Remove S19 from it.
   - Move WP7 here, with inputs WP2a and SP-uds. Add the filtered `/openapi.json` and long
     requests.
   - WP6 states where each output goes: the test-project repository, `private/<test-lab>/`,
     or this public repository.
   - Add a slot table for the 3 agents.
4. **"After those".**
   - WP5's inputs become WP2a and SP-trial.
   - WP8 adds the S15 score part. Move S18 to WP9g.
   - Split WP9 into WP9a, WP9b and WP9c, with input WP3b-1, not WP3b-2.
     - WP9b adds a total job cap for the build.
     - WP9c adds the owner's pause, stop and resume commands.
   - WP10 adds the agents page, a role-pack item and the stand-in's routes. Its alerts and
     pause must be done before WP9g.
   - New **WP9g "wall proofs"**: S6, S11, S18 and S19 on Perlmutter, with two agent
     containers.
   - Add a backup and restore item.
   - WP11 takes S2 (one hour), S9 and S5. It starts only after WP9g and the owner's go-ahead.
5. **"Done".** WP1's status: "reviewed; adversarial tests left failing on purpose; waits on
   Q-STAT-1".
6. **"Owner decisions this order assumes".**
   - Add the list from finding 10.
   - Add "S3 is dropped or replaced per C-07".
   - Add "consistency-pass recommendations C-20, C-21, C-22, C-23, C-33, C-37 and C-44 are
     built as recommended (Q-PLAN-4 option (a))".
7. **Decision log.** Add D-015: the order builds on an unapproved specification, which
   amends D-001. Add the callback removal as an amendment to D-008.

## Confidence

**Sure.**

- The line citations to the order, the plan, the log, the questions and the notes. I
  copied each from the files as they stand on 2026-12-13.
- The callback behaviour. I read it in the vendored source at `3641d23`
  (`executors/slurm.py:728-805`, `runner.py:1183-1203`): bearer token, plain HTTP,
  default port 9000, auto-detected address, `/pull` with `--max-time 1200`.
- The debug QOS limits (2 running, 5 submitted, 30 minutes). These come from `sacctmgr` on
  2026-12-13. NERSC can change them.
- That S3, the agents page, trimmed tools, the role pack, backup and restore, the test-lab
  instance setup, the dashboard pin and the effort estimate are in no package of the order.

**Fairly sure, but reasoning rather than test.**

- That another user could listen on the callback port and receive tokens and progress
  data. This assumes nothing else binds that port first. The tokens are useless against a
  socket-only server.
- That a token passed with `-e NAME=value` shows in other users' `ps` output. This depends
  on whether Perlmutter's login nodes hide other users' processes, which I did not check.
- That each podman-hpc container has its own loopback. The container-wall note suggests it;
  nobody has tested it.

**Unsure.**

- How Claude Code reads a `setup-token` credential (I believe an environment variable,
  from memory).
- Whether `--append-system-prompt-file`, `crossSessionInbound` and `allowManagedHooksOnly`
  exist in the installed version. SP-cli settles both.
- Whether "at most 3 concurrent agents" counts the lab's own agent sessions. This needs the
  owner.
- Whether `main` is protected on GitHub today. I had no GitHub client.
- Whether git's local fetch from a hostile clone can run its configuration. SP-gitfetch
  settles it.

**Severity is my judgment.** I ranked by how much later work a finding would invalidate and
whether it bears on safety. Others may weigh the items differently.

## Connections

- The audit's "Connections" section already ties S1, S6, S11 and S19 to the proxy rules. In
  finding 1, WP9g is where those connections are tested together.
- The setup checklist's self-check (A5) is the same set of attacks as WP9g. One test suite
  can serve both, which avoids writing the attacks twice.
