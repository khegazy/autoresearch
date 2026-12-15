---
kind: research
area: build
status: open
opened: 2026-12-15
---

# Adversarial check of the plans and the code, 15 Dec 2026

This is the report of an independent reviewer that started with no knowledge of the build. It
worked on the branch `build/adversarial-check`, which starts at commit 7bda79e (the tip of
PR #24). Four helper reviewers, each with one slice of the brief, read the code without
changing it; the reviewer checked their proposed fixes, applied five of them, and wrote this
report.

Every claim carries one of three labels:

- **verified**: the reviewer ran it or read it; a file and line, or a test name, follows.
- **from a source**: a document outside the repository says so; the citation follows.
- **reasoning**: an argument from the code or from general knowledge that was not run.

Line numbers refer to the branch after the fixes of Section 2.

## 1. Summary: the five most important findings

1. **An owner's `pause` or `stop` could be undone by the lab itself.** The usage rule read the
   pause state, then spent seconds on its own usage reading, then removed `pause.json` and
   queued every agent, whatever the owner had done in between. This is fixed (Section 2,
   bug 1).
2. **Three write paths lost or corrupted facts.** A trial stopped for an `out/` limit could
   be recorded as a success; a crash at one point of `launch` left trials at their reserved
   charge for good; an event appended after `serve` closed its journals was written into an
   unrelated file. All three are fixed (Section 2, bugs 2 to 4).
3. **Agents can count hidden and planted batches.** Every batch, visible or hidden, takes
   its id from one `B-` sequence, and an agent reads the batch id of its own trials. The gaps
   in the numbers show when hidden and planted batches were made, which the specification says
   must not be shown. This needs a small design change and is not fixed (Section 3, item 1).
4. **The Phase 1 plan cannot reach a verdict as written.** The test lab starts with
   `delta: null`, nomination refuses while `delta` is unset, and the form that sets it writes
   a key that `reload_config` refuses to reload. The plan also charges hidden runs for one
   case when they run every case, and `serve` refuses to start without a token file even for
   the rehearsal that is meant to need none (Section 4).
5. **The acceptance rule computes what it says, but its error rate is higher than documented
   in one more situation.** The Welch bound matches the primary formulas to nine digits.
   With unequal seed counts (2 against 8) and equal spreads it accepts about 1.7 times its
   level, which the known issue does not cover, and the function accepts unequal seed counts
   without a warning (Section 3, item 3).

## 2. Bugs fixed

Each test was run against the code before the fix and failed there, and passes after it
(**verified**: the run of all five on the unfixed code gave 6 failures, one per test case).

| # | Severity | Where | Failing scenario | Fix | Commit | Test |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | High | `autoresearch/control.py:912-920` and `:933-934` (`usage_cycle`) | The lab is paused for usage. While the rule takes the lab's own usage reading (a `claude` run of seconds), the owner runs `pause --hold-queue` or `stop`. The reading comes back below `pause_at`; the rule deletes the owner's `pause.json` and queues every agent, and `drain` starts them. | After the reading, the rule reads the records and `pause.json` again and ends only a usage pause that still stands, for agents still paused for usage; it checks `pause.json` once more under the lock that writes it. | 6400d5a | `tests/test_control.py::test_an_owners_pause_during_the_labs_own_reading_is_not_undone_by_the_unpause` (two cases) |
| 2 | Medium | `autoresearch/trial.py:756-757` (`run_step`, inner `record`) | A check finds `out/` past a limit just as the trial ends by itself with code 0. The kill by name finds no container, `srun` returns 0, `out/` is cleared, and `exit` holds `exit_code: 0` next to the line "the trial was stopped". The lab then moves the trial to `finished` and scores an empty folder. | When a stop reason exists and the code is 0, `exit` records 1. | 12d0b0f | `tests/test_trial.py::test_a_trial_that_ends_by_itself_after_a_limit_was_passed_is_not_recorded_as_a_success` |
| 3 | Medium | `autoresearch/submission.py:1719-1723` (`launch`) | `serve` dies after the `trial.experiment` event is appended and before the trials' `result.json` get the experiment's label. After the restart the journal says the batch is launched, so the label is never written, the job's measured charge finds no trial to go to, and the trials stay at `charge_source: reserved`. | The `result.json` files are written before the event. A crash then falls before the event, and the next step repeats the launch, which finds the experiment by its batch id. | 30e539d | `tests/test_submission.py::test_a_crash_between_the_experiment_event_and_result_json_still_gets_the_measured_charge` |
| 4 | Medium | `autoresearch/durable.py:127-132` (`JsonlLog.close`) | `serve` closes `events.jsonl` while a command or tool thread still emits an event. The operating system gives the freed descriptor number to the next file opened, and the late event line is appended to that file. | `close` marks the log closed under its lock; a later append raises `OSError`; a second `close` does nothing. | 7f6db6a | `tests/test_durable.py::test_an_append_after_close_is_refused_and_never_reaches_another_file` |
| 5 | Low to medium | `autoresearch/pings.py:236-238` (`emit`) | A postdoc raises an alert whose reason holds a line break followed by `[lab] ...`. The event summary keeps the break, and every student's hook text shows a second line that looks written by the lab. | `emit` joins the summary into one line before cutting it to 200 characters (the specification already says a summary is one line). | cf313aa | `tests/test_lab_view.py::test_an_event_summary_cannot_start_a_line_of_its_own_in_the_hook_text` |

Limits of these fixes:

- Bug 1: a single-agent `pause <agent>` that lands in the few microseconds between the second
  read of the records and the lock can still be queued again (**reasoning**). Closing that
  needs the per-agent lock, which `drain` takes in the opposite order, so it is left for the
  lead (Section 3, item 8).
- Bug 2: `run_step` still *returns* 0 in this case; only the `exit` file changed. No caller
  uses the return value for the trial's state (**verified**: `submission.py` reads `exit`).
- Bug 4 removes the corruption only. `serve` still closes its journals before all threads
  have ended (Section 3, item 8).

One commit adds a test and no code: f962d59,
`tests/test_acceptance_adversarial.py::test_bound_matches_welch_satterthwaite_without_scipy_stats`
(four cases), described in Section 3, item 3.

## 3. Changes the lead should make

Most important first. Effort: small is under an hour, medium is a few hours, large is a day
or more.

### 1. Batch ids let an agent count hidden and planted batches

- **What is wrong.** `add_batch` numbers every batch from one sequence:
  `next_state_id("B", (r.batch for r in self.runs.values()))` (**verified**:
  `submission.py:1157`). `get_trial` returns the run record, which includes `batch`, and the
  same id is the experiment's description on the visible the_lab.api server.
- **Evidence.** A scratch test submitted a visible trial, made a `full_eval` batch, and
  submitted a second visible trial; the agent read `B-000001` and `B-000003` (**verified**:
  the test text is in Appendix A; it fails on the current code).
- **Why it matters.** The specification (Section 3.4) says planted runs have no visible id
  and that the timing of hidden runs is not shown. A student who submits a cheap trial every
  few minutes learns when each hidden batch and each rerun of a failed hidden seed was made.
- **Proposed change.** Give batches on the hidden server their own prefix (for example `HB-`)
  and sequence: a `WIDTH` entry, `RunRecord.batch` accepting both, `add_batch` choosing by
  `kind in RUN_PREFIX`, and `event_class` treating `HB-` ids as hidden.
- **Files.** `submission.py`, `records.py`, `pings.py`, `scoring.py`, tests. **Effort:** medium.

### 2. Events about a hidden evaluation are not marked hidden

- **What is wrong.** `trial.reservation`, `trial.reserved`, `trial.reservation_filled` and
  `trial.reservation_released`, and `trial.experiment` and `trial.batch_ended` of a hidden
  batch, carry no `data.hidden`, so `event_class` returns `None` for them (**verified**: a
  scratch test, Appendix A, fails; emit sites near `submission.py:1182, 1343, 1357, 1547,
  1724, 1950`).
- **Why it does not leak today.** No delivery table lists these event names (**verified** by
  reading `pings.py` and `lab_view.py`). The wall holds because of an allowlist, not because
  of the fail-closed rule that `event_class` documents.
- **Proposed change.** Add `"hidden": True` to the data of those emits before Track A of the
  Phase 1 plan adds candidate events. First check that `Submission.load` accepts the extra
  key when it replays the journal; this was not checked.
- **Files.** `submission.py`, `tests/test_trial_tools.py`. **Effort:** small.

### 3. Acceptance rule: sound arithmetic, three gaps

- **Checked and correct (verified).** The upper bound equals
  `mean(x) - mean(y) + t(1 - level, f) * sqrt(a + b)`, with `a = s_x^2 / n_x`,
  `b = s_y^2 / n_y` and `f = (a + b)^2 / (a^2 / (n_x - 1) + b^2 / (n_y - 1))`, to a relative
  error below 1e-9 in four cases, with the t quantile taken from the incomplete beta function
  and no call into `scipy.stats` (the new test). The formula for `f` is the approximation of
  Welch (1947, Biometrika 34(1-2), 28-35) and Satterthwaite (1946, Biometrics Bulletin 2(6),
  110-114) (**from a source**, but see the next bullet). The one-sided direction is right: the
  rule accepts when the upper bound on Delta is below `-delta`. The levels
  `alpha * 6 / (pi^2 i^2)` sum to `alpha`.
- **Not done: equation numbers.** The brief asked for the equation numbers of the two papers.
  The reviewer could not open either paper and gives none. The lead should read both and add
  the numbers to `acceptance.py` and to the new test's docstring.
- **Gap A: unequal seed counts raise the error rate (verified by simulation, 400 000 draws
  per row, normal noise, equal spreads unless stated).** Acceptance rate at the boundary
  divided by the level, candidate 1:

  | Seeds (new, best) | Variance ratio best/new | Rate / level |
  | --- | --- | --- |
  | 4, 4 | 1 | 0.84 |
  | 2, 2 | 1 | 0.49 |
  | 3, 3 | 1 | 0.71 |
  | 2, 8 | 1 | 1.68 |
  | 2, 8 | 0.03 | 1.71 |
  | 2, 8 | 30 | 0.90 |
  | 4, 4 | 30 (candidate 3) | 1.59 |

  The last row reproduces the known issue's 1.59. The 2-against-8 rows are new: the excess
  appears with *equal* spreads. The standard error of each ratio is about 0.01. The script is
  `acc.py` in the reviewer's scratch folder `tmp/adversarial-check/main/`.
  **Proposed change:** `acceptance_test` refuses unequal seed counts unless a caller passes
  an explicit flag, or the caller (the unbuilt verdict writer) guarantees equal counts after
  reruns of failed seeds; add the rows to
  `issues/welch_exceeds_level_with_unequal_spreads.md`. **Effort:** small.
- **Gap B: the "no seed variation" guard is exact equality.** `np.ptp(...) == 0` refuses
  identical per-seed means, but an arm whose seeds differ by one rounding unit passes and is
  accepted with a bound equal to the statistic (**verified**: scores `[[1, 1 + 1e-15]]`
  against `[[2, 2]]` returned `accepted=True`, with SciPy warning of precision loss). A
  method that ignores its seed but has run-to-run rounding noise would be accepted on any
  improvement larger than `delta`. **Proposed change:** refuse when the spread of the
  per-seed means of both arms is below a stated relative tolerance, and say in the docstring
  what the tolerance is for. **Effort:** small. This is a question for the owner (Section 6,
  Q2), because a tolerance is a new setting.
- **Gap C: power at small seed counts.** With 2 seeds per arm the degrees of freedom are
  near 1 and the bound is very wide (the 2, 2 row accepts at half its level at the boundary).
  The explainer note covers 4 seeds; the lab should refuse `acceptance.seeds < 3`, or the
  design page should state what 2 seeds can detect (**reasoning**).
- **Duplicated formula (verified).** The level is computed in `acceptance.py:132` and again
  in `trial_tools.py:368`. Under the owner's one-source rule, move it into one function in
  `acceptance.py` and call it from both. **Effort:** small.
- **A weak test (verified by arithmetic).**
  `test_welch_holds_its_level_at_a_later_candidate` runs 8 000 simulations at level 8.4e-4,
  so it expects about 7 acceptances and passes for anything below about 13; it would not
  notice an error rate 1.6 times the level. Raise the count or state the factor it can detect.

### 4. Fault classification: lab faults charged to the student

- **`no_exit` and step-launch failures.** `run_step` writes `started` before it builds and
  starts the step (**verified**: `trial.py:716` and `:774`). An exception there (a
  refused flag, a missing `srun`, an unreadable `inputs.json`) leaves `started`, no `exit`,
  and the trial becomes `no_exit` when the job ends. `settle_experiment` maps every Slurm end
  state other than `TIMEOUT*` and `NODE_FAIL*` to `no_exit`, including `PREEMPTED`,
  `BOOT_FAIL` and a cancel by an administrator (**verified**: `submission.py:1924`). A trial
  runs in its own process namespace with no capabilities and cannot signal the supervisor, so
  a missing `exit` is in practice the lab's or Slurm's fault (**reasoning**). The
  specification (Section 4) charges `no_exit` to the student. **Proposed change:** wrap the
  step start in a `try` that writes `exit` with a `lab_fault` text, map it to a lab fault in
  `apply_files`, and decide `no_exit` with the owner (Section 6, Q1). **Effort:** medium.
- **The `walltime` label can be lost to a race (reasoning; needs site check S3).** At the
  time limit Slurm signals the job's processes. If `srun` ends before the supervisor's
  handler runs, the handler writes `exit` with `srun`'s nonzero code and the lab settles
  `nonzero_exit`, never `walltime`. The same holds for a dying node and `node_fault`.
  **Proposed change:** in `settle_experiment`, when the job's Slurm state is `NODE_FAIL*` or
  `TIMEOUT*`, relabel that job's `nonzero_exit` trials whose `exit` time is at the job's end.
- **`io_stalls` never resets (verified: `submission.py:1865-1866`, no reset anywhere).** Two
  unrelated 30-second read stalls hours apart fail a healthy running trial as `lab_io`. The
  specification says "timed out twice", so the code matches the text; the rule itself is the
  problem. **Proposed change:** clear the count when a read succeeds. **Effort:** small.
- **`podman-hpc kill` in the supervisor has no timeout (verified: `trial.py:829-833`).**
  A hung podman-hpc blocks the watch loop, so logs stop, cancel is not seen and the step's end
  is not noticed until the walltime. Add `timeout=poll_s`. **Effort:** small.
- **`out/` is not measured after the step ends (verified by reading the loop).** What a trial
  writes in its last 30 seconds is never measured or cleared by the supervisor; the scorer's
  size check still refuses it, but the bytes stay on scratch. Add one final measurement.

### 5. Assumptions about podman-hpc on compute nodes

Each row is a claim the code rests on, the evidence in `docs/sites/perlmutter.qmd`, and the
site check of Section 5 that would settle it.

| Claim | Evidence that exists | Gap | Check |
| --- | --- | --- | --- |
| `/tmp` is a `tmpfs` capped at 8 GiB, charged to the step's memory | "`--read-only` with a `--tmpfs` for `/tmp` also works" (Section 6); the charge is marked reasoning | The size cap and the memory charge were never measured in a step | S1 |
| A trial has a usable `/dev/shm` | None. Trials pass `--read-only-tmpfs=false` and no `--tmpfs=/dev/shm` (**verified**: `trial.py:71`); the agent container adds one explicitly (`agent.py:66`) | PyTorch `DataLoader` workers pass batches through `/dev/shm`. If it is read-only or 64 MB, a trial with workers fails with a bus error (**reasoning**; the Poisson test problem may not use workers) | S1 |
| `--ulimit=nproc` counts "all of the user's processes on the node" | One measurement: the 45th fork failed under `nproc=64` | The explanation is an inference. Since Linux 5.14 the count is kept per user namespace (**reasoning from memory of the kernel's `ucounts` change; not verified**), and all rootless containers of one user share podman's namespace, which would also explain 20 "other" processes. The practical statement (sibling trials share one limit) holds under both readings, but whether the supervisors and `srun` count differs | S2 |
| `--pids-limit=4096` is still passed | Measured as ignored in a step | A dead flag that reads as a wall (`trial.py:72`, `docs/design/trials.qmd:96`). Remove it or mark it inert in the design page | none |
| A whole-node job's steps can each take `node_memory_gib * 1024 // n` MiB | 229 802 MiB measured for the job; 224 chosen | Whether four steps at 57 344 MiB all start was not measured; if they do not fit, every step fails and every trial is charged | S4 |
| Part-node (shared QOS) jobs get `f` times the memory | Marked "not measured" | Known issue `shared_qos_step_memory.md` | S5 |
| The container is gone after the supervisor's kill by name | Measured for `SIGTERM` to `srun` followed by `podman-hpc kill` | Not measured at the walltime, when Slurm kills the supervisor first and nobody kills by name | S3 |
| `exit` is absent at a timeout | Not measured ("`NODE_FAIL` and `TIMEOUT` accounting were never measured") | See item 4 | S3 |
| The seccomp profile path exists on compute nodes | Site test S14 passed on a compute node on 15 Dec with the walls | None | none |
| The scorer's and agents' `--memory` and `--pids-limit` hold | Measured on a login node (`memory.max` 4 GiB, `pids.max` 512), where they run | They depend on the login session delegating the controllers. If `serve` is ever started outside an interactive login (for example from a scheduled job), they may be ignored silently (**reasoning**) | S6 |

**Proposed change:** add S1 to S6 to the Phase 1 plan's job list (they fit in two debug
jobs), and have `selfcheck` read `memory.max` inside a throwaway scorer container at start so
a silent loss of the limit is seen. **Effort:** medium.

### 6. Work under the lab lock, and one more hidden-timing path

- **Long blocking under the one lock (verified by reading).** `run_steps` holds the lab lock
  across `submission.step`, which can wait 30 s per stalled read (`READ_TIMEOUT_S`), 60 s per
  the_lab.api call, and up to 600 s for a notebook git command. Every agent tool call waits
  for that time. This is not a deadlock. Record it as an issue with the worst-case bound and
  lower the notebook git timeout.
- **`nominate_candidate` copies the hidden case folder under the lock (verified:
  `trial_tools.py:361`).** The call's duration grows with the size of the hidden
  cases, which an agent can time, and every other tool call waits. Copy outside the lock or
  link instead of copying.
- **Reserved slots (reasoning).** With `verdict_release_minutes` unset, a candidate's slots
  are freed when its hidden jobs end, so the moment a student's `waiting_for: total_jobs`
  clears shows how long the hidden runs took. The test lab should set the key.
- **Site budget gate (verified: `submission.py:807-811`).** The gate shown to agents uses
  measured hidden and planted charges, so near exhaustion it flips at a moment that depends
  on them. Either list it among the accepted leaks in the specification or use reserved sizes.

### 7. Crash safety not yet covered

- **`recover_notebook` has no caller (verified: only tests call it).** A stale
  `.git/index.lock` after a crash makes every later notebook commit fail. The plan lists this
  as G20; it should come before any long run.
- **Scorer and reader children outlive a killed `serve` (verified by reading
  `rread.py:116-139`).** The child's deadline is enforced only by the parent's `poll`. The
  clean-up is an unbuilt hook at `lab_manager.py:610` and is not in the plan's gap list.
- **The notebook git repository sets no `core.fsync` (verified: none in `git_fetch.py`).**
  Whether git's default leaves loose objects unsynced was not checked against git's
  documentation; if it does, a node crash can leave an acknowledged commit pointing at missing
  objects. Check the documentation and set `core.fsync=all` for the notebook if so.

### 8. Shutdown and cold-start ordering

- **Shutdown (verified by reading `lab_manager.py:669-700`).** `submission.close()` and
  `events.close()` run before in-flight proxy requests and `on_refusal` threads have ended,
  and the decisions log opened at `lab_manager.py:578` is never closed. Cancel and await the
  proxy first, then close.
- **`resume_all` (verified: `sessions.py:936` onward).** It ends containers of agents that
  are not wanted, without the agent's lock, from records read before the control socket came
  up. An owner's `resume <agent>` during that step can have its container removed. Take the
  agent's lock and read the record again. Add this to
  `issues/control_races_at_cold_start_and_shutdown.md`.
- **Single-agent pause during the unpause** (the residual of bug 1).

### 9. Drift between the specification, the design pages and the code

All **verified** by reading both sides.

- Specification row R5-39 says a template's `outputs.max_bytes` is required
  (`interface_spec.md` near line 2640); the code defaults it to 2 GiB (`scorer.py:52`).
- The specification's trial row still says "4096 processes" (near line 226); the code sets
  `--ulimit=nproc=16384` and there is no revision row for commit da7326d.
- The specification names `autoresearch init` (near line 1672), a command that does not exist.
- `cancel_trial`'s docstring says a running step gets `SIGTERM`; the supervisor runs
  `podman-hpc kill`, which sends `SIGKILL`.
- The comment at `sessions.py:433` marks a hook as unbuilt that `lab_manager.py:849` wires.
- `acceptance.py`'s module docstring says a column is "one trained model evaluated on every
  case"; under plan item G1 each case is trained separately.
- Rows R5-38, R5-40 and R5-41 match the code.

### 10. Code shape

- **Duplicated values (verified).** The acceptance level formula (item 3) is the only value
  the reviewer found defined twice with nothing tying the copies together. `TRIAL_FAULT_ERRNOS` is copied into `scorer.py` on
  purpose, with a test that the copies agree; that one is acceptable.
- **Not audited.** The reviewer did not count small functions or measure call depth across
  the package. A scan for one-line aliases (`name = other_name` at module level) found none
  (**verified** by grep). This item needs its own pass.

### 11. Tests that depend on timing

All **verified** by reading; none was seen to fail.

- `tests/test_records.py:399` and `:416` sleep 0.2 s and then expect a child started with
  `argv[0] = "git"` to be visible. On a slow runner the child may not have replaced its
  program yet, and the first test would fail with "did not raise". Wait until
  `/proc/<pid>/cmdline` starts with `git`.
- `tests/test_lab_manager.py:214` gives six children 3 s to import the package and race for
  the lock, then lets the winner go. A child that imports more slowly than that (a cold file
  system) finds the lock free and also wins. Have each child report "ready" before `go`.
- `tests/test_trial.py:787` asserts that the logs are empty 0.3 s after `started`, with a
  fake start delay of 1.0 s; the margin is 0.7 s.
- The fakes: `tests/fakes/podman_hpc.py` ignores every limit flag, so no test can pass
  because a fake honours a limit the machine ignores; equally, no non-site test proves any
  limit. The fake reports "name already in use" like the real tool. The fake `claude`'s
  `/usage` output format is marked unverified in its own docstring.

## 4. Review of `phase1_completion.md`

**Wrong or missing, most important first.**

1. **No path sets `delta` while the lab runs (verified).** G34 starts the test lab with
   `delta: null`; `nominate_candidate` refuses then (`trial_tools.py:334`); G16's form writes
   `lab.yaml` and reloads, but `reload_config` refuses any key outside `agents`,
   `lab_manager` and `usage` (`lab_manager.py:725-731`), and `Submission` keeps the settings
   it read at start. Add a gap for reloading the test-settings keys, with a rule for
   candidates already under evaluation (Section 6, Q4), and give it to one track.
2. **G1 scales only the walltime (verified: `trial_tools.py:338-356`,
   `submission.py:419-439`).** Quote, budget check, reservation and charge are per seed and
   derive from the walltime, so all four must use `cases x steps`. With the plan's own figure
   of about 200 s per training, four cases need about 1 500 s and five reach the debug QOS's
   30 minutes (**reasoning**). G1 should also fix the case-file format and say which record
   holds the case, because the evaluator reads the case from `overrides`, which G1 leaves
   empty.
3. **`serve` needs a token file for the token-free rehearsal (verified:
   `lab_manager.py:499`).** Add a dummy token file to G34 and check that it never reaches a
   real `claude`.
4. **Track C1 creates the cast before Track C2 defines the stand-in (verified:
   `sessions.py:284-292` accepts session roles only).** Move G29 into C1 or have G21 skip the
   stand-in.
5. **Missing gaps (verified).** The removal of the_lab.api's lifecycle lock at cold start
   (`lab_manager.py:535`); the clean-up of scorer children after a kill (`lab_manager.py:610`);
   the `relay.sent` event, which is in no delivery table.
6. **Track overlap the plan does not name (verified by matching gaps to files).**
   `lab_manager.py` (A, B and C), `records.py` (A, B, C2), `lab_view.py` (A and C),
   `lab_tools.py` (C2, no owner), `sessions.py` and `agent.py` (B and C), `selfcheck.py`
   (D, no owner), `tests/fakes/*` and `tests/test_lab_manager.py` (A, B, C), and the decision
   log and revision table, where three agents would each take D-065 and R5-42. Name one owner
   per file and reserve id ranges per track.
7. **Job budget (reasoning).** The counts respect the limit of four and the debug QOS's two
   running jobs. The rehearsal uses all four, so the plan should say that no other build
   agent may hold a job then. Round 1 can exceed the three-agent limit the plan cites.

**The unverified assumptions.**

- **`claude --resume <id> "<prompt>"` (from a source).** Claude Code's command-line
  reference, <https://code.claude.com/docs/en/cli-reference>, fetched 15 Dec 2026 by a helper
  reviewer, lists `claude -r "<session>" "query"` as "Resume session by ID or name", beside
  `claude "query"` as "Start interactive session with initial prompt". The row has no `-p`,
  so it is interactive. The page does not say in words that the prompt starts a turn, so
  site test S12 should still confirm it. The same page says `--continue` skips sessions whose
  first prompt was `/loop`; the lab resumes by id, so it is unaffected, and nobody should
  switch to `--continue`.
- **G1's "one run per seed covering every case" (reasoning).** It fits the scorer's result
  shape and the rule's (cases, seeds) grid, and seeds stay independent. The plan does not
  compare it with one run per (case, seed) packed into one job per arm (Section 6, Q3).
- **Token split of the wall proofs (reasoning).** Sound, with one addition to the "needs a
  real session" column: that a session cannot print or send out its own token.

## 5. Site checks to run on Perlmutter

None was run. `<gpu-allocation>` stands for the allocation in `CLAUDE.local.md`; `<image>`
for the trial image; `$W` for the trial walls of `TRIAL_LIMITS`. S1, S2 and S4 fit in one
debug job; S3 is a second one.

- **S1, `/tmp` and `/dev/shm` in a trial step.** Inside a job
  (`salloc -A <gpu-allocation> -q debug -C gpu -N 1 --gpus-per-node 4 -t 20`):
  `srun --ntasks=1 --nodes=1 --gpus=1 --exact --mem=16G podman-hpc run --rm --network=none $W <image> sh -c 'df -h /tmp /dev/shm; touch /dev/shm/x && echo shm-writable; dd if=/dev/zero of=/tmp/a bs=1M count=9000; echo dd=$?; cat /sys/fs/cgroup/memory.current'`.
  It settles whether `/tmp` stops at 8 GiB, whether `/dev/shm` is writable and how large it
  is, and (by repeating with `--mem=4G`) whether `/tmp` pages count against the step.
- **S2, what `nproc` counts.** In the same job, start two containers with
  `--ulimit=nproc=200:200`, each in its own step; in the first run 150 `sleep` processes, in
  the second count how many forks succeed, and at the same time run
  `sh -c 'for i in $(seq 300); do sleep 60 & done; wait'` *outside* any container. If the
  second container stops near 50, containers share one count; if the outside loop is
  unaffected, the supervisors are not counted.
- **S3, the time limit.** Submit one job through the test lab whose template walltime is
  shorter than the trial's sleep. Afterwards:
  `cat <trial>/exit <trial>/supervisor.log; sacct -j <id> --format=JobID,State,ExitCode,ElapsedRaw -P`
  and, from a second job on the same node if possible, `podman-hpc ps -a`. It settles whether
  `exit` exists at a timeout, which code it holds, and whether a container survives.
- **S4, four steps at the computed memory.** In a whole-node job:
  `scontrol show job $SLURM_JOB_ID | grep -o "mem=[^,]*"`, then four parallel
  `srun --ntasks=1 --nodes=1 --gpus=1 --exact --mem=57344M true & ... ; wait; echo $?`.
- **S5, memory of a part-node job** (shared QOS): the same `scontrol` line in a one-GPU job.
- **S6, the scorer's limits as `serve` starts it.** From the tmux session that will run
  `serve`: `tests/site/test_scorer_site.py` (`pytest -m site tests/site/test_scorer_site.py`),
  and once more from a non-interactive shell (`ssh <login-node> 'cd ... && pytest -m site ...'`).
- **S7, zero elapsed time.** `sacct -j <id of a job cancelled while pending> --format=ElapsedRaw,NNodes -P -n`
  confirms both fields are digits, so the job is charged 0.
- **S8, the visible server and hidden jobs.** With one hidden job queued, call the visible
  the_lab.api's queue and experiment routes through an agent's proxy socket and confirm the
  hidden job is absent. The patched executor runs `squeue --me`, which sees both servers'
  jobs; whether the routes filter by server was not read.

## 6. Questions for the owner

**Q1. Should `no_exit` be charged to the student?**
- (a) Keep charging it (today's rule). Simple, but the student pays for preemption, a
  cancel by an administrator, and lab errors at step start.
- (b) Treat `no_exit` as a lab fault: retried and not charged. A student could not cause it
  on purpose as far as the reviewer can see (reasoning), so this opens no free retries.
- (c) Split by Slurm's end state: lab fault for `PREEMPTED`, `BOOT_FAIL`, `CANCELLED by`;
  student's otherwise.
- **Recommendation: (b)**, with the `lab_fault` text of item 4 so the cause is recorded.

**Q2. May the acceptance rule refuse near-zero seed variation, with a tolerance?**
- (a) Keep exact equality. No new setting; rounding noise passes as seed variation.
- (b) Refuse when both arms' per-seed spread is below a relative tolerance (for example
  1e-9 of the mean log score). One new constant; a truly low-noise method is refused and
  needs the "rule without seed noise" the error message already mentions.
- **Recommendation: (b).**

**Q3. Layout of hidden runs (plan item G1).**
- (a) One run per seed that loops over the cases (the plan). New launcher contract and
  evaluator; a failed case reruns every case of that seed.
- (b) One run per (case, seed), packed in waves into one job per arm. Keeps the evaluator
  and the override path; a failed case reruns alone; the job script changes.
- **Recommendation:** decide after a short prototype of (b); the reviewer is not confident
  which needs less new code.

**Q4. May test settings change while a candidate is under evaluation?**
- (a) Refuse the form until every candidate has a verdict. One rule per verdict.
- (b) Apply the change to later nominations only. More flexible; two rules live at once.
- **Recommendation: (a).**

**Q5. Unequal seed counts in the acceptance test.**
- (a) Refuse them. A failed hidden seed must then be rerun before a verdict.
- (b) Allow them and document the excess (about 1.7 times the level at 2 against 8).
- **Recommendation: (a).**

## 7. What was checked and found sound

- **Budget arithmetic (verified by reading).** `reserved_milli`, `job_milli`, `quote` and the
  measured share use integers and `Fraction` and round up at every division; the shares of a
  job sum to at most `n - 1` thousandths of a node-hour above its size. No double charge was
  found: a cancelled-before-start trial costs 0, a retried lab fault charges the student once.
  The pool an agent sees charges hidden runs at their reserved size, so it does not move
  with a hidden run's duration.
- **Supervisor concurrency (verified by reading).** The re-entrant lock makes the signal
  handler safe, the reason line is not duplicated, temporary names are per thread, and the
  kill is repeated until the step ends.
- **Lock order (verified by reading).** The only nesting is agent lock, then `Control._lock`;
  no path holds `Control._lock` while calling into `Sessions`.
- **Durable writes (verified by reading and existing tests).** `write_durable` syncs the file
  and the folder; `JsonlLog` repairs a torn tail; `launch` is repeatable after a crash
  between the intent event and the experiment's creation.
- **Walls (verified by reading and existing tests).** Hook delivery filters hidden kinds;
  hidden and unknown trial ids give the same refusal; the leaderboard returns only released
  verdicts and never the ranking keys; `read_rules` returns no ranking; the digest holds ids
  and counts only; `show()` removes control characters and shows bidirectional characters as
  codes; trial containers mount only their own folder.
- **Acceptance arithmetic** (item 3).

**Not covered:** `backup.py` restore, `pings.py` locking, the proxy's allowlist and identity
code beyond its route sets, the digest scheduler, most design pages, and code shape beyond
the items listed.

## 8. Confidence

- **Sure:** the five fixed bugs (each has a test that failed before and passes after); the
  Welch arithmetic; the batch-id leak; the plan's `delta` and token-file problems; every line
  marked verified.
- **Fairly sure:** the classification findings of item 4 other than the walltime race; the
  simulation table (one seed, 400 000 draws per row).
- **Unsure:** everything marked reasoning in item 5, above all the explanation of what
  `nproc` counts, which rests on the reviewer's memory of the kernel and on no document;
  the walltime race, which depends on the order in which Slurm delivers signals; whether
  git leaves objects unsynced by default.
- **Not done:** the equation numbers of Welch (1947) and Satterthwaite (1946); a full audit
  of code shape; any measurement on the machine.

Test totals of the last full non-site run on this branch: 3267 passed, 33 skipped, 61 deselected (the site tests), 1 expected failure, in 30 minutes 40 seconds, at commit f962d59 (**verified**).

## Appendix A. Failing tests for items 1 and 2 (not committed)

Both belong in `tests/test_trial_tools.py`, use `make_phase1` from `tests/helpers.py` and the
`submit` helper of `tests/test_lab_view.py`, and fail on the current code.

```python
def test_batch_ids_of_visible_trials_do_not_count_hidden_batches(tmp_path):
    lab = make_phase1(tmp_path)
    [first] = submit(lab, seeds=(0,))
    lab.sub.move([first], "approved")  # so the next call cannot join its batch
    lab.sub.add_batch("full_eval", template="poisson", overrides={}, seeds=[0], steps=100, commit="e" * 40, branch="main", problem="P-001", src=lab.cases)  # fmt: skip
    [second] = submit(lab, seeds=(1,))
    seen = [lab.call(lab.agent, "get_trial", trial=t)["run"]["batch"] for t in (first, second)]
    numbers = [int(b.split("-")[1]) for b in seen]
    assert numbers[1] - numbers[0] == 1, seen


def test_batch_and_reservation_events_of_a_hidden_evaluation_are_class_hidden(tmp_path):
    from autoresearch.durable import read_jsonl
    from autoresearch.pings import Event, event_class

    lab = make_phase1(tmp_path)
    lab.sub.reserve("C-P-001-01", 1, 600)
    lab.sub.add_batch("full_eval", template="poisson", overrides={}, seeds=[0], steps=100, commit="e" * 40, branch="main", problem="P-001", src=lab.cases, reservation="C-P-001-01")  # fmt: skip
    lab.sub.release("C-P-001-01")
    events = [Event.model_validate(e) for e in read_jsonl(lab.sub.events.path)]
    about = [e for e in events if e.event.startswith("trial.reserv")]
    assert about and all(event_class(e) == "hidden" for e in about)
```
