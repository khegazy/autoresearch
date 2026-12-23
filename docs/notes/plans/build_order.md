---
kind: plan
area: build
status: open
opened: 2026-12-13
---

# Build order

The order in which the lab is built, as work packages (WP) and spikes (SP, short tests of
an unknown that could invalidate later work). Each names its inputs, what it delivers, the
plan's acceptance test it serves (proofs S1 to S19 and the phases of Build Plan v0.1,
Section 14), and who builds it. A package starts when its inputs exist; packages without a
shared input run in parallel. Revised after the adversarial review
`research/2026-12-13_review_build_order.md` (log D-018 to D-021).

**Constraints.**

- At most 3 build agents at once (planning, coding, adversarial), scheduled in the slot
  table below. Every package ends with an adversarial review whose surviving tests are
  kept.
- At most 4 Slurm jobs queued or running for the whole build, including jobs the lab
  launches while it is being tested (D-020). Each package that submits jobs is given its
  share in the slot table.
- The GPU debug QOS allows 2 running jobs per user (5 queued) and 30 minutes per job.
  Work that needs more uses `shared` or `regular`.
- No lab service listens on TCP at any stage; the_lab.api runs on a Unix socket (D-009,
  D-021).
- No agent runs unattended until the wall proofs (WP9g) pass and the owner approves that
  particular run.
- Nothing of a lab instance's hidden material (ranking, full-evaluation code, hidden cases
  and their ranges, planted checks) enters this public repository (D-019).

## Done

| WP | Delivers | Status |
| --- | --- | --- |
| 0 | Repository foundation: packaging, lint, CI, docs site, notes, license | PR #1 |
| SP | uds, cli, fwd, gitfetch done (research notes, WP4, site tests) | PR #1 to #3 |
| 2a | Interface specification, two adversarial reviews | PR #2 |
| 4 | Pinned the_lab.api: 14 patches, install script, hardened bundle fetch, adapter tests; reviewed | PR #3 |
| 6 | Test problem (public baseline, entry point, working evaluation; private Fourier features and full evaluation) and the plan's measurements; reviewed | PR #4 |
| 7 | Proxy on Unix sockets: allowlist, identity, message rules, filtered OpenAPI, request log; reviewed | PR #5 |
| 3b-1 | Agent image and its launch command (no token); site tests; reviewed | PR #6 |
| 2b | Interface specification revisions 3 and 4 (WP2b sections); two reviews; package 14 added | PR #7 |
| 5 | Trial template: batch script, supervised steps, launcher, trial image; S14 on GPU nodes; reviewed | PR #8 |
| 8 | Scorer: safe `.npy` reading in a hardened container, score records, re-scoring, lab-launched hidden runs; S15's score part; reviewed | PR #9 |
| 9a | Sessions and the cold start: tmux and containers, resume records, memory admission, `autoresearch start`, `serve`; site tests; reviewed | PR #10 |
| 10 (part 1) | Records, R-SHOW, events, pings and the digest as library modules; the proxy reports each refusal once; reviewed. Part 2 (console pages, role pack, wiring into `serve`) is open | PR #11 |
| 2c | Interface specification revision 5 (as built after 3b-1 to 10, the lead's rulings); reviewed | PR #12 |
| 12 | Nightly backup, restore, self-check; reviewed | PR #13 |
| 9b (part 1) | Lab tools transport, `submit_trial` gates, budgets, caps, approvals, `cancel_trial`, following and charging; reviewed. Part 2 in `plans/wp9b_part2.md` | PR #14 |
| 9b (part 2) | The rest of the submission layer: scoring, candidate slots, alert holds, packing, retries, the shared QOS; reviewed. What is left is in `plans/wp9b_part2.md` | PR #21 |
| 14 (part 1) | Phase 1 lab tools, `lab_state`, the hooks, the flow tools, security events; reviewed. What is left is in `plans/wp14_part2.md` | PR #22 |
| Owner decisions | Trial memory (`srun --mem`) and output limits, agent folder limits (Q-CTRL-8, Q-CTRL-9), held crash loops, a retried `replace`; reviewed (D-064) | PR #24 |
| Phase 1, round 1 | Candidates and the hidden evaluation, the console and the stand-in's routes, `serve` wiring (pinger, digest, cast, folders, configuration check, reload of test settings), the role files and the test lab's repositories; each reviewed (D-066). Left: sessions part 2 (prompt, nudge, replacement), images, wall proofs, site runs | PR #26 |
| Phase 1, round 2 | Sessions part 2 (first prompt, wake-up, wind-down tool, Stop gate, status line, the lab's usage reading, fresh student and handoff, placeholder token), images, the token-free wall proofs, the candidate site test run on Perlmutter; each reviewed (D-067). Left: the dress rehearsal, then everything that needs the token | PR #27 |
| 9c | Owner commands, usage pause, watchdog, lab-wide names, cgroup free memory, queue hold; reviewed | PR #15 |
| 1 | Acceptance rule (`autoresearch/acceptance.py`) | PR #1. Reviewed. Welch's test at every seed count since the owner's answer to Q-STAT-1 (D-038; PR #17) |
| 3a | Container wall on a login node, measured; guide and site tests | `docs/sites/perlmutter.qmd`, `tests/site/` |

## Spikes (first, because each is cheap and can invalidate later work)

| SP | Settles | Would invalidate | Cost | Owner needed |
| --- | --- | --- | --- | --- |
| uds | The pinned server runs under `uvicorn --uds` with its login, and nothing listens on TCP | WP4's tests, WP7, D-009 | Minutes, no job | No |
| cli | The installed Claude Code has the flags and settings the runtime adapter needs (`--append-system-prompt-file`, the permission mode, `--effort`, `allowManagedHooksOnly`, `statusLine`, the cross-session messaging setting), and a managed settings file mounted read-only in a container is honoured | D-008's runtime adapter, the S4 stop gate, S19's messaging wall | `claude --help` and the docs, no token | No |
| fwd | A TCP-to-socket forwarder inside one container cannot be reached from another container or from the host | WP3b-1, WP7 | Two containers, no token | No |
| trial (S14) | A trial in podman-hpc on a GPU node, network off, three mounts, runs a GPU computation and cannot see the job folder | WP5, WP8 | 1 debug job; shares the job with WP6's timing | No |
| gitfetch | Fetching an agent's commits runs none of the agent's code: the commits arrive only as a git bundle (interface spec, gate 3), copied under R-READ and fetched with hardened git; a planted `core.fsmonitor`, hooks, filters or lfs config fire nothing | P14 (audit Sec. 3, unverified) | A unit test | No |
| agent (S12, S13, S2 short, resume) | One supervised session: a reply and a tool call (S12); the status line writes `rate_limits` in a session the lab starts, and the four checks of `plans/usage_reading.md` Section 5 (S13); a 10-minute background wait spends no turns and a posted message wakes it (S2, short); a killed container resumes with `claude --resume`; after a forced `/compact` the agent restates its role rules, receives the compaction text from the `SessionStart` hook and calls `lab_state` (the plan's compaction test, Plan L1381; consistency item C-62) | The runtime adapter, the 95% pause, waiting, cold start | About 30 supervised minutes | Yes, Q-SEC-1 |

## Next

| WP | Delivers | Inputs | Serves | Builder |
| --- | --- | --- | --- | --- |
| 2a | **Interface specification, part needed now** (Phase 0): directory layout; `lab.yaml` as a pydantic model plus a separate per-site file (C-37); trial states and trial output formats; run record; resume record; how lab files are flushed; proxy route allowlist and the filtered `/openapi.json`; agent image contents (C-21); Phase 1 placeholders for review, skeptic and acceptance (C-33); budget units across sites | Plan, audit, consistency pass, container note, answered questions | WP4 onward | Opus planning agent, then an adversarial check; owner approves (D-018) |
| 4 | **Pinned the_lab.api**, patches as files in this repository applied to `3641d23` by an install script: no `--partition`, optional `--constraint` (P1); a failed submit marked failed with its folder, worktree and lifecycle lock cleaned (P3); one aggregate scheduler query (P4); an explicit Python in job scripts; **job callbacks removed**, progress read by polling (D-021); the dashboard pinned (P10); the server's Unix-socket start command (SP-uds). Adapter tests on each; S15's submit, fail and poll-rate parts | Audit, SP-uds | S15, Phase 1 | Sonnet coding agent |
| 6 | **The test problem**: a 1D Poisson physics-informed network (plain network, single-scale and multi-scale Fourier features), one Hydra entry point that writes outputs and never a score, an exact scorer, and the plan's measurements (three methods over several seeds, trial time on one GPU, the baseline's spread over 20 seeds). Destinations (D-019): baseline, entry point and working evaluation in `examples/poisson1d/`; full evaluation and the known-answer and planted methods in `private/test-lab/` | Plan Sec. 14, "The test problem" and "Measure it yourself" | Phases 1 and 5 | Sonnet coding agent; at most 2 GPU debug jobs |
| 3b-1 | **Agent image without a token**: Claude Code at a pinned version, Python 3.10 or later with the pinned `the_lab` client, git, an IPv4 preference, a forwarder (SP-fwd), the NERSC guard hook and managed settings mounted read-only, a per-agent Claude folder for resume. The token goes in through a mode-600 file, never `-e` on the command line, with a test that `ps` shows no token | WP3a, SP-cli, SP-fwd | S12 (without the turn) | Lead agent |
| 7 | **Proxy on a Unix socket**: route allowlist, the filtered `/openapi.json` (trimmed tools), agent identity set by the proxy, header and field stripping, per-agent tokens as files, long requests (`wait`, WebSockets). The go/no-go: the build stops if S1 or S6 fails | 2a, SP-uds | S1, S6, S11 | Sonnet coding agent |

## After those

| WP | Delivers | Inputs | Serves |
| --- | --- | --- | --- |
| 2b | **Interface specification, rest**: notebook records, digest, meetings, approval token and marks, console login, originator values, events and pings, what `/lab` loads, and the plan's "known open details" (what redefines an idea, away mode, the full-evaluation limit, the citation-check tool, meeting-request naming); the build-effort estimate | 2a | WP10 |
| 3b-2 | SP-agent, once Q-SEC-1 is answered | 3b-1, Q-SEC-1 | S12, S13, S2 (short) |
| 5 | Trial job template: each trial in its own container, network off, several trials per job as `srun` steps, outputs in per-trial folders | 2a, SP-trial, 4 | S14, S17 |
| 8 | Scorer: safe formats only, its own container, re-scoring saved outputs, lab-launched hidden runs; S15's score part | 2a, 5, 6 | S7, S15 |
| 9a | Lab manager, sessions: agents started, stopped and resumed in their own containers and clones; resume records; one-command cold start; memory admission rule | 2a, 3b-1, 4, 7 | S8, S16 |
| 9b | Lab manager, submission: `submit_trial` and `cancel_trial` with budgets, the student's 2-job cap, a total job cap (4 during the build, D-020) and the large-compute gate with hash-bound approvals (spec Section 7) | 2b, 9a, 5 | S4, S9 (machinery) |
| 9c | Lab manager, control: usage reading and the 95% pause (after 3b-2), the owner's pause, stop and resume commands | 9a, 3b-2 | S13, Phase 1 |
| 10 | Records and the professor's interfaces: notebook (git), decision log, run record, daily digest, the "Needs you" page, the page showing each agent's activity (C-44), a minimal role pack for the postdoc and students (carrying the rules collected in `plans/role_pack.md`), pings (Slack, email, a file inbox for the stand-in), the stand-in's console routes (Q-PLAN-3). Alerts and the pause come before WP9g. S10 also checks C-12 (d)'s two assumptions: tmux's client activity time changes only on keyboard input, and the transcript separates the professor's typed messages from lab text (R5-35) | 2b, 9a | S10, Phase 1 |
| 12 | Backup and restore: the nightly backup and the restore command (C-20); the setup checklist's self-check | 9a | Phase 1 recovery cases |
| 14 | **Phase 1 lab tools** (interface spec Section 5, the tools marked Phase 1): the leaderboard (agents lose the_lab.api's, D-025), `lab_state`, the read tools, `nominate_candidate`, and the other Phase 1 tools behind the proxy's `/lab/v1` hook; the `PostToolUse`, `Stop` and compaction hooks (spec Section 5.4; 9a builds the `resume` hook); security events raised by tools and the proxy's grouping fix (`issues/proxy_ping_grouping.md`), delivered by 10; each tool's caller rules and R-VIEW filter tested | 2a, 2b, 7, 8, 9a, 9b, 10 | Phase 1, S1 |
| 9g | **Wall proofs** with two agent containers: S6, S11, S18 and S19 on Perlmutter. Gate for any unattended run | 7, 8, 9a to 9c, 10, 14 | S6, S11, S18, S19 |
| 13 | Test lab instance: its private repository, `lab.yaml`, hidden cases; the stand-in fixes its thresholds after the baseline is measured | 6, 9g | Phase 1 |
| 11 | Phase 1 end to end on the test problem with a temporary postdoc, two students and a stand-in professor; S2 for one hour and S9 for one day (approved, Q-PLAN-5), and no separate S5: its measurements (weekly usage, login-node memory, the pause's overshoot, usage per agent-hour) are taken during the owner's first week of real use (Q-PLAN-15 (a)). **The build stops and asks the owner before running S2, S9 or S5**, because the agents' separate account does not exist yet (Q-PLAN-5, Q-SEC-1) | all above | Phase 1, S2, S5, S9 |

Phases 3 to 5 (full postdoc, console, graduation) follow Section 14 of the plan and are
planned once Phase 2 passes.

## Phase 2: trust and knowledge

Planned in `plans/phase2.md` (approved by the owner on 22 Dec 2026; rounds and slots in its
Section 5.2, acceptance test in its Section 6) and specified by interface spec revision 6
(Section 5.5). It starts after P-006 runs from start to finish with no new fault (order of
21 Dec 2026). Every package keeps `lab.phase: 1` behaviour unchanged, ends with an adversarial
review, updates its design page, the spec sections it settles and the decision log, deletes the
issue files it fixes, and runs `tests/test_roles.py` after any change to `roles/*.md`.

| WP | Delivers | Inputs | Serves | Builder, round |
| --- | --- | --- | --- | --- |
| P0 | Interface spec revision 6: every open point of the plan's Section 2 and the owner's answers Q-TRUST-1 to Q-TRUST-7 settled (spec Section 5.5); these rows; D-119 to D-127; the review response to its adversarial review (findings 1 to 21, 22 Dec 2026) | Plan, owner's answers | All | Opus planning, round 0; Opus review, round 1 |
| SP-det | Whether two runs of one commit, seed and configuration write identical outputs on a GPU node. **Done 22 Dec 2026:** identical declared outputs (the test problem's own deterministic settings), so the config check's "no effect" signal is built and can only fire (spec Section 5.5.2) | — | D | Lead, 1 debug job |
| SP-lookup | Whether `serve`'s process on a login node reaches the arXiv API and Crossref, at what rate, and whether title and surname matching verifies 20 known references and rejects 5 altered ones. **Done 22 Dec 2026:** 25 of 25 as expected (title ratio at least 0.9 and the first author's surname; real ones 0.99 to 1.0, altered ones at most 0.24 or not found), 0.05 to 0.3 s a request; `gh` is not installed on the login node the build uses (`research/2026-12-22_phase2_spikes.md`) | — | B | Lead, no job |
| SP-gh | Whether C-32's fine-grained token, limited to the test repository, can push over HTTPS from a login node through the credential helper (and which user name to give) and use the four REST endpoints of spec Section 5.5.6 (create, update or close, list, merge), but is refused a merge into the protected `main` | The owner's token (`secrets/github_token`) | F, C-32 | Lead with the owner, no job |
| A | Board: `post_intent`, `answer_preflight`, `preflight`, `acknowledge_summary` (`gate_summary_ack`), `comment_idea_note`, `similar_idea_notes`; the matcher (spec Section 5.5.8) with its threshold measured on the 46 hand-labelled past approach notes; "taken by" from intents; digest lines for intents and ideas; the handoff refusal text of plan Section 3 (it names the candidate under evaluation and says its verdict wakes the student). A Phase 1 fix with its test row: `FlowTools.typed_digits` allows an ASCII digit inside a word that starts with an ASCII letter (`L2`, `poisson1d`, `float32`) and still refuses `1D`, `x0.93`'s `93` and non-ASCII numerals (spec Section 5.5.2, item 4; D-127). Role text for students and the postdoc, including one item from the live run of 22 Dec 2026: the postdoc told a student to write its handoff before its approach had ended, and the lab refused correctly; `roles/postdoc.md` says a student writes its handoff only after a closing report of its approach was approved by the professor, or a report of it was rejected | P0 draft | OV | Sonnet, round 1. **Built 22 Dec 2026** on branch `build/p2-a-board` (threshold 0.4, D-128); adversarial review done, its fixes built |
| B | `autoresearch/library.py`: the four library tools, the arXiv and Crossref lookups and their cache, the citation check at `submit_report` (`unverified_reference`) and the `# Ref:` scan at each fetch (`citation.flagged`); the console form that verifies a plain URL; library keys allowed in idea notes and reports. **Built 22 Dec 2026** on branch `build/p2-b-library` (`docs/design/library.qmd`, decision D-129); its adversarial review is next | P0 draft, SP-lookup | F5 | Sonnet, round 1 |
| K | Checker sessions (spec Section 5.5.1): assignments, the queue of one per role, the limits `checkers.*` and the lab-written record at a limit, the `lab_state` view and the Stop rule; `write_audit`, `submit_review`, `submit_investigation`; kinds `skeptic_rerun` (with `rerun`) and `review_test` through gate 1 and charged to `budget.review`; `AGENT_RE` and `Audit.target` accept candidate targets (`C-P-001-01` and `C-P-001-R1`), and `Audit.gap_flag` is dropped; `Review.requested_by` accepts `lab_manager`; the minutes clock paused while the checker's own trial is in flight, the reviewer's limit scaled by its diff, and no record at a limit after a `budget_review` refusal; `extend_pool`'s `review_node_hours`; role files `roles/skeptic.md`, `roles/reviewer.md`, `roles/investigator.md` (the last with the owner's reward-hacking warning, Plan L988) | P0 reviewed | Checker parts of F1, F2, F4, F6, T3 | Sonnet, round 2. **Built 22 Dec 2026 on `build/p2-k-checkers`** (`autoresearch/checkers.py`, `docs/design/checkers.qmd`, D-130), adversarial review answered (the lead's ten rulings applied; the checker's trial tool is `submit_checker_trial`, and the student's `submit_trial` is unchanged). `roles/skeptic.md` tells the skeptic to treat letter-prefixed digit runs such as `x093` in a claim as possible numbers (package A's review of D-127). Left to other packages: the triggers (C, D, G), `what_if` and the study's `owner_only_candidates` count (G) |
| L | Lab-launched runs and the baseline (spec Sections 5.5.4, 5.5.5): noise runs (`evaluation.noise_seeds`) and planted runs at a problem's opening, `allocate_budget` held until they end, the spread computed from noise runs, the planted check with `planted.failed`; `approach.refines`, `submit_trial`'s `comparison` (no overrides) with the lab-added reference arm run from the lab branch `lab/reference/<P>`, round counting and gate 8a for the baseline only, the `refinement` candidate, and the reference derived from the current best and the new decision kind `reference_change`; `submit_trial`'s `commit`; `evaluation.noise_run` and the check `noise_seeds` ≥ 2 `acceptance.seeds`; `problem.ready` at the noise runs' end plus a noise job's walltime; opening runs at the phase upgrade. Code changes: in `records.py`, `Candidate.id` also accepts `C-P-<n>-R<k>`, `number` and `level` become optional (required for kind `candidate`), and `kind`, `compared_with` and `gap_flag` are added with the verdicts `adopted` and `not_adopted`; `Decision.kind` gains `reference_change`; in `trial_tools.py`, `nominate_candidate` numbers kind `candidate` only and counts both kinds against `full_evals`, the current-best arm runs from `lab/reference/<P>`, and `ranked` orders kind `candidate` only; the placeholder and lab-id patterns accept the new id form. Adds the case of a later planted run to `issues/hidden_run_timing_paths.md` and deletes `issues/rounds_are_not_counted.md` | P0 reviewed; Q-BUDGET-4 if answered | T1, T2; inputs of E and G | Sonnet, round 3; 2 then 1 debug jobs. **Built 22 Dec 2026** on `build/p2-l-baseline` (D-131 to D-133; not merged, adversarial review pending); the site test `tests/site/test_baseline_site.py` passed on 22 Dec 2026 (3 passed in 553 s: 8 noise seeds as 2 visible jobs of 4, the 3 planted methods as 1 hidden job, the noise spread computed by hand, the `problem.ready` timing, and `planted.failed` for the leaky method only); full suite 4358 passed |
| C | Code review (spec Section 5.5.3): the triggers (report, nomination and pull request refused with `unreviewed` while the review starts), `request_review` with one recheck, coverage by `rev-list`, the `scored` to `reviewed` move, coverage with failed ranges (refusal code `review_failed`; a failed range is only what no earlier passed review covered, and a fault in earlier-passed code goes to the postdoc as news), ranges from the approach's newest passed head, `review_test` at test-only commits (`project.test_paths`), the student's Stop rule while a review or audit is pending, `SETTLED` and the first-settle rule of `Submission.record_state` at phase 2 only (spec Section 4, rule 9), `tests_run` from `review_test` runs, `record_verdict`'s `unreviewed`; a test template for the test lab | K reviewed | F4, F6, T3 | Sonnet, round 4; 1 debug job. **Built 22 Dec 2026 on `build/p2-c-review`** (`autoresearch/checkers.py`, `docs/design/checkers.qmd` Section 9, D-134): the triggers, `request_review`, coverage by `rev-list` with failed ranges, `review_test` at the tip of the review branch (`branch_tip`), counting, the student's Stop rule, `SETTLED_FROM_2` and the first-settle rule, `record_verdict`'s `unreviewed`/`review_failed`, and the test template (`examples/poisson1d/run_tests.py`, `docs/design/test_lab.qmd` Section 11); the site test is written (`tests/site/test_review_test_site.py`) and not run. Merged with package E's branch (22 Dec 2026), then built on it: the greatest fixed point, "a covered commit" and the baseline's tree (D-135, eighth addendum), and the owner's answer to Q-REVIEW-1 (D-134 addendum: early review with a hold, per-commit verdicts, severity, exemptions, the student's `minor` flag; `tests/test_review_early.py`). Then the owner's ruling of 23 Dec 2026 (D-134, third addendum): a configuration-only commit is not exempt; it skips the early review and its hold like a `minor` batch with no line cap, and the review at a report covers it. Reviewed and merged (#49, 23 Dec 2026). Z6's review found that a real review could never pass (a `review_test` ends `invalid`); fixed in the Phase 2 branch (D-149). Left: a refinement nomination's end-to-end test (needs package L merged); the blocking tags of `counted` (F, G) |
| D | Skeptic triggers and the lab's checks (spec Section 5.5.2): audits at `submit_report`, at key findings and at the gap flag; the number check on `claim` and `summary`; `report.swept` and the config check with `not_varied` (from the lab-recorded overrides), `no_effect` and `config_mismatch`; `record_verdict`'s `checks_failed` and `audit_pending`; the failed-audit ordering of `/needs` and the urgent event; the residual and boundary checks in the test problem's evaluators | K, B reviewed; SP-det | F1, F2, F3, T2 | Sonnet, round 4; 1 debug job. **Built 22 Dec 2026** on `build/p2-d-skeptic` (`Checkers.audit` and `Checkers.start_audits`, `FlowTools.config_findings`, `TrialTools` gap flag, `extra_checks` in `examples/poisson1d`; `docs/design/checkers.qmd` Section 8, D-136 and D-137); adversarial review answered (pending derived from the `Audit` records, the session record as "started", one canonical form for recorded values, flagged candidates block acceptance, the writer of `config_reported.yaml`, `outputs` and `config_reported_sha256` built in `Submission.read_reported`; D-136). The private full evaluator needs the `extra_checks` call |
| E | Key findings and the Phase 2 gates: the finding tools, the claim held until the quick check passes, sealed responses, the automatic route at release, hook delivery, questions and answers as news, gate 5, gate 6 kept as the settled-batch rule (Q-TRUST-3 (a)), the Phase 2 Stop rule, digest counts; `post_finding` and `idea_card.nearest_prior_work` call `Library.require` on their references (spec line ~1429); **built 22 Dec 2026** on `build/p2-e-findings` (`flow_tools.py` finding tools and `step_findings`, `sealed.py`, `Submission.owed_responses` and gate 5, `LabView` news, Stop rule and views, digest counts, the `Candidate.key_finding` flag in `TrialTools.step`; `tests/test_findings.py`; `docs/design/research_flow.qmd` "Key findings (Phase 2)"; D-138 and D-139). Round 2 (the review's R1 to R5, tests in `tests/test_findings_review.py`): the held finding's audit text kept out of the notebook until the release and read by the postdoc alone (`read_held_finding`), promote-to-postdoc holds and checks, the number rule on claims, unjudged findings count against the allowance, the lab retracts its own finding when its candidate's audit fails. Not built: `idea_card.nearest_prior_work`'s `Library.require` (no idea-card tool before Phase 3); the general retraction when evidence is retracted | D, L reviewed | The key-finding part of the Phase 2 list | Sonnet, round 6 |
| F | Pull requests and the pending branch (spec Section 5.5.6): `open_pull_request` with `bug_fix`, GitHub's REST API through `httpx` and HTTPS pushes through `lab_git`'s new `env` argument and a credential helper (no `gh`), changed-file lists fenced, polling, the pending branch, conflicts, merges fetched back, `capability_rejected` tags and alerts, `pending_capabilities`, bug-fix reruns of each reference charged to the pool, the stand-in's merge and close buttons with `github.merge_token_file` (test labs only), R-SHOW's GitHub rule **Built 23 Dec 2026 on `build/p2-f-github`** (`autoresearch/pulls.py`, `docs/design/pulls.qmd`, D-143, D-144): every item of the row; `tests/test_pulls.py` runs the path against a fake GitHub; the site test is written (`tests/site/test_pulls_site.py`) and not run. Reviewed twice, fixes in (D-144, items 1 to 37), merged into the Phase 2 branch. Left: the live SP-gh checks (a push from a login node with the real token, and whether the token is refused a merge into the protected `main`, which the site test does not touch); the blocking tags `alert_hold` and `refinement_reversed` stay with their packages. | C reviewed; SP-gh | F6 | Sonnet, round 6 |
| G | Investigator and what-if (spec Section 5.5.7): `report_fault` with `patch`, `request_study`, `what_if` (visible values, `owner_only: n`, patched runs on working cases, `hidden_patch_run`), records in `state/what_if/`, `submit_investigation`, `propose_change`, dissents, the new-evidence rule, `under_review` tags, the owner-only section on the owner's console, the boundary rates from noise runs; `owner_only` from the ids given only; working-case scorings in the visible queue, released at fixed times; `HW-` scorings run only when the scorer is idle and padded to `scorer_timeout_minutes`, with the timing channel stated on the approval page; the staging order (export, patch, private overlay for hidden runs only), with the overlaid patched files shown to the owner alone on the approval page; `hidden_patch_run` pinned to the evaluator's tree hash; hidden outputs copied to `state/outputs/` at scoring, capped by `evaluation.keep_hidden_outputs_gib` ("not kept" beyond it, total on the console's storage line); `records.WIDTH` gains `WI` (4) and `HW` (6). Adds patched hidden scoring, as an agent-controlled timing channel with its three rules, to `issues/hidden_run_timing_paths.md`, item 5 **Built 22 Dec 2026** on `build/p2-g-investigator` (`autoresearch/investigator.py`, D-140 to D-142, `docs/design/checkers.qmd` Section 7; not merged, adversarial review pending; no site test run: `tests/site/` has none for G, and the scorer paths run against a fake podman). The `under_review` tag is applied by `Investigator.step` and the console, since package C's review code does not read it yet. | K, L reviewed | X1; the investigator part of the Phase 2 list | Sonnet, round 6 |
| Z | Acceptance preparation: planted runs need case inputs and a private evaluator that scores them; define both. Per-agent scripted commands and role files for test labs, the planter's scenario and planted methods in the private repository, one consistent pass over `roles/postdoc.md` and `roles/student.md`, the self-check and S18 extended to Phase 2, the hidden-material test of spec Section 5.5.9, and a full Phase 2 rehearsal with every agent scripted; then the Claude site tests and the acceptance run (lead). **Built 23 Dec 2026 on `build/p2-phase2`**, each task reviewed and its fixes in: Z1 planted runs on one hidden case (D-145), Z3 the scripted slot (D-147), Z5 the hidden-material sweep, S18 for the checkers and the phase 2 self-check (D-150), Z6 the role pass, the checker models and the Claude site tests of the checkers (D-149), Z4 the Phase 2 rehearsal in process and the driver's phase 2 mode (D-151). Left: the site rehearsal (J6), the Claude site tests run one at a time with the lab's model, F6's scenario, and the acceptance run | All reviewed | All | Sonnet, round 8; lead, rounds 9 and 10 |

**After Phase 1 (owner, Q-CTRL-7 (a)):** a lab tool `request_workspace(minutes, gpus=1)` for an agent
whose own work runs short of login-node memory. `serve` asks Slurm for an interactive allocation
in the shared QOS with the fewest GPUs, charged to the agent's allocation and counted in
`jobs.total_max`; the agent's commands run there in a trial-like container (no network,
read-only image, its clone mounted); the lab ends it at the time asked or on release. It never
runs `submit_trial`, and nothing it produces counts as a trial result.

## Slot table (3 build agents, 4 jobs)

| Now | Agent 1 | Agent 2 | Agent 3 | Jobs |
| --- | --- | --- | --- | --- |
| Round 1 | WP2a draft (Opus) | WP4 with SP-uds and SP-gitfetch (Sonnet) | WP6 (Sonnet) | WP6: 2 (debug allows 2 running) |
| Round 2 | WP2a review (Opus) | WP4 review (Opus) | WP6 review (Opus) | SP-trial: 1 |
| Round 3 | WP7 (Sonnet) | WP5 (Sonnet) | WP2b draft (Opus) | WP5: 2 |

The lead agent runs SP-cli, SP-fwd and WP3b-1 itself between rounds; they need no job.

## Owner decisions this order assumes

- The interface specification is built on before the owner approves it; changes he asks
  for are applied afterwards (D-018).
- The consistency pass's recommendations C-07 (S3 replaced by a read-only route for the
  professor, or dropped), C-20, C-21, C-22, C-23, C-33, C-37 and C-44 are built as
  recommended, per Q-PLAN-4's recommendation (a), until he rules otherwise.
- The approvals the build needs later are asked now, in Q-PLAN-5, so none blocks when it
  is reached.
- Frontier is Phase 7 and is not built before then.
