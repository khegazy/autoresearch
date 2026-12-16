---
kind: plan
area: lab
status: proposed
opened: 2026-12-14
---

# Building the owner's decisions of 14 Dec 2026: trial memory and output limits, agent folder limits, crash-loop resume, refused replace, timing tests

This plan covers the six changes the owner has already decided (Q-ENV-6 (a), Q-ENV-5 (a) for
trials and for agents, the related point of Q-CTRL-4, Q-CTRL-5 (b)) and the two timing-sensitive
tests. For each it says what to change, which existing code to reuse, the new settings (one
name, one place), and the tests. Statements marked **(reasoning)** are mine and were not read
from the code, the documentation or a measurement.

## Summary

| Item | Decision | Main change | New setting |
| --- | --- | --- | --- |
| 1 | Q-ENV-6 (a) | `--memory` = job memory / trials in the job; `/tmp` = min(8 GiB, half the share) | site file `job_memory_gib` (int, GiB, required) |
| 2 | Q-ENV-5 (a), trials | Logs through pipes, tail only; `out/` measured at each 30 s check, container killed past `outputs.max_bytes` or 10 000 entries | none (template's `outputs.max_bytes`, R-READ's `scorer.MAX_ENTRIES`) |
| 3 | Q-ENV-5 (a), agents | Watchdog measures clone and home in a reader child; pauses past the limit (`disk`), pings | `lab_manager.agent_folder_max_gib` (float, GiB, default 10) |
| 4 | Q-CTRL-4, related point | `crash_loop` joins `HELD` | none |
| 5 | Q-CTRL-5 (b) | An added agent's socket failure fails only `add_agent`; proxy forgets it; `replace` answers `ok: false`, pings, can be retried | none |
| 6 | issue | Two tests poll up to a generous limit | none |

One new function is shared by items 2 and 3: `trial.tree_usage`, a bounded walk that counts
and adds up sizes without following links.

## 1. Per-trial memory limit (Q-ENV-6 (a))

**Read:** `issues/trial_memory_limit.md`; `trial.TRIAL_LIMITS`, `build_script`, `step_command`,
`run_step`, `__main__` in `autoresearch/trial.py`; `SiteSettings` and the `build_script` call
in `autoresearch/submission.py` (about lines 247-260 and 1093-1097).

**Where the job's memory comes from.** The lab side knows the trial count (`build_script` gets
`trial_ids`) but not the job's memory: the job is submitted with no `--mem`
(`submission.py` passes only `time` and `qos`). Every job is a whole-node job: `SiteSettings.qos`
has only `full_node` and `short`, no shared QOS. A site-file key is therefore the simplest
deterministic source. Discovering the memory at run time in the job (`SLURM_MEM_PER_NODE`, or
the job's cgroup `memory.max`) is not measured on Perlmutter, and would add code to the
standalone `trial.py`. That alternative is under Open points.

**New setting.** `job_memory_gib: int = Field(ge=1)` in `SiteSettings`
(`autoresearch/submission.py`), required, no default (a guessed number must not reach a real
lab; the same reasoning as `paths.backup_dir`, D-058). Meaning: the memory, in GiB, that the
trials of one job may use together, which is the node's memory available to jobs minus headroom
for the supervisors and `srun`. Spec Section 2.2 gets a row and Section 2.4's example gets the
key. The Perlmutter value is to be measured (S17); until then the private site file holds a
provisional value written by the owner.

**Code changes (`autoresearch/trial.py`).**
- `TRIAL_LIMITS`: remove the `--tmpfs=/tmp:...,size=8g` entry. Add one constant
  `TMP_MAX_MIB = 8192  # provisional, as before` next to it.
- `build_script(..., gpus_per_node, job_memory_gib)`: refuse a `job_memory_gib` that is not an
  int ≥ 1 (`ValueError`). Compute `memory_mib = job_memory_gib * 1024 // len(trial_ids)`. Pass it
  to each supervisor as a new positional argument after the podman scratch folder:
  `trial.py step CODE TRIAL_DIR PODMAN_SCRATCH MEMORY_MIB FLAG...`.
- `run_step(code_dir, trial_dir, podman_scratch, memory_mib, flags, poll_s)` passes
  `memory_mib` to `step_command`.
- `step_command(code_dir, trial_dir, podman_scratch, memory_mib, flags, name)` appends, after
  `*TRIAL_LIMITS` (so a site flag cannot undo them; podman takes the last of each):
  `f"--memory={memory_mib}m"` and
  `f"--tmpfs=/tmp:rw,nosuid,nodev,size={min(TMP_MAX_MIB, memory_mib // 2)}m"`.
- `__main__`: parse `int(sys.argv[5])` as `memory_mib`; flags start at `sys.argv[6:]`; update
  the usage text.
- Update the comment above `TRIAL_LIMITS` and the docstrings of `build_script`,
  `step_command` and `run_step`.

**The memory-backed `/tmp`.** tmpfs pages are charged to the memory cgroup of the process that
writes them (Linux `Documentation/admin-guide/cgroup-v2.rst`, "Memory Ownership"), so whatever a
trial writes to `/tmp` comes out of its own `--memory` share and cannot hurt a sibling
**(reasoning from the kernel documentation, not measured with podman-hpc)**. The size of
`/tmp` is a cap, not a reservation. The only risk left is that a small share could be taken
entirely by `/tmp`; capping `/tmp` at half the share keeps at least half for the process
**(reasoning; the "half" is my choice)**. With four trials and a share above 16 GiB, `/tmp`
stays 8 GiB as today.

**Caller (`autoresearch/submission.py`).** The `build_script(...)` call passes
`job_memory_gib=self.site.job_memory_gib`.

**Tests (`tests/test_trial.py`).**
- `test_each_trial_gets_the_jobs_memory_divided_by_the_trials_in_it`, parametrized over 1 to 4
  trials with `job_memory_gib=200`: each supervisor line of the script carries
  `200 * 1024 // n`.
- `test_the_memory_flag_and_tmp_size_follow_the_share`, parametrized `(memory_mib, tmp)` over
  `(65536, 8192)`, `(16384, 8192)`, `(4096, 2048)`: `step_command` holds `--memory=<m>m` and
  `--tmpfs=...size=<tmp>m` after `TRIAL_LIMITS`.
- `test_the_podman_command_has_exactly_the_expected_flags_and_mounts`: update the expected
  list with the two flags.
- `test_build_script_refuses_what_a_shell_could_misread`: add `{"job_memory_gib": 0}` and
  `{"job_memory_gib": "64"}`.
- `test_the_memory_share_reaches_podman`: a two-trial script run through the fake `srun` and
  `podman-hpc`; each recorded `run` call holds `--memory=<job_memory_gib*1024//2>m`.
- `tests/site/test_trial_site.py` (S17, site only, not run in this build): a trial that
  allocates past its share is killed alone and its siblings finish. Also update its
  `build_script` call, and that of `tests/site/test_scorer_site.py`.
- `tests/helpers.py`: `SUBMISSION_SITE` gains `"job_memory_gib": 200`. The existing
  `script_for` helper in `test_trial.py` passes it.

## 2. Trial output limits (Q-ENV-5 (a), trial part)

**Read:** `issues/trial_output_is_unbounded_on_scratch.md`; `run_step`, `build_script` in
`trial.py`; `scorer.list_tree`, `MAX_ENTRIES`, `DEFAULT_MAX_BYTES` in `scorer.py`;
`Submission.read_trial_files` (`submission.py` about line 1240); spec Section 4 table and 4.1.

**The limits and where they come from.** `trial.py` must stay standard-library only (it runs as
`job_python -I` on compute nodes and inside containers), so it cannot import `scorer.py`, which
imports NumPy. The supervisor therefore reads both limits from the trial's `inputs.json`, which
it already parses:
- `outputs.max_bytes`: the template's value. In `Submission`'s `create_run` call
  (`submission.py` about line 807) pass `outputs={"max_bytes": DEFAULT_MAX_BYTES, **tpl.outputs,
  "max_entries": MAX_ENTRIES}`, importing both constants from `autoresearch.scorer`
  (`submission.py` already imports `read_file` from it). A template without `max_bytes` thus gets
  the spec's 2 GiB default from its one home, and the entry limit is R-READ's 10 000 from its
  one home. The scorer is unchanged: it still reads `max_bytes` and its own `MAX_ENTRIES`.
- `write_inputs` validates at the boundary: `outputs.max_bytes` and `outputs.max_entries` must
  be ints ≥ 1, otherwise `ValueError`. Two existing callers pass `outputs` without them and must
  be updated: `tests/test_submission.py` about line 1209 and `tests/site/test_trial_site.py` line 141.

**New function (`trial.py`), shared with item 3.**

    def tree_usage(root: Path, max_entries: int, max_bytes: int) -> tuple[int, int]:
        """Count the entries below root and add up the sizes of its regular files, without
        following links; stop as soon as either total passes its limit. Returns (entries, bytes).
        ..."""

It is iterative, not recursive, because a trial can nest more folders than Python's recursion
limit. Each folder is opened with `os.open(path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW)` and
listed with `os.scandir(fd)`, as in R-READ step 5. Every entry counts, including links,
FIFOs and folders. `st_size` of each regular file (from `entry.stat(follow_symlinks=False)`) is
added, the same measure as the scorer's `max_bytes` check. An entry that vanishes during the
walk (`FileNotFoundError`) is skipped. Any other `OSError` (a folder made unreadable, a path too
long) is raised to the caller. The walk visits at most `max_entries + 1` entries, which bounds
its cost. NumPy docstring with the R-READ reference.

**Changes to `run_step`.**
1. **Logs through pipes, tail only.** Start the step with `stdout=PIPE, stderr=PIPE`. Two
   daemon threads drain the pipes (`for chunk in iter(lambda: pipe.read1(1 << 16), b"")`),
   each into its own `bytearray`, keeping only the last `LOG_TAIL_BYTES` (new constant,
   `1 << 20`, provisional; agents are shown only the last 8 KiB, spec Section 4.2, so 1 MiB
   leaves room for the owner's debugging). At every check and at the end, the supervisor
   rewrites `stdout.log` and `stderr.log` from the tails with `write_durable`, so agents can
   follow a running trial and neither file grows past the tail. After the step ends, the
   threads are joined with `timeout=poll_s`. **(Reasoning:** podman's `conmon` might keep the
   pipe's write end open after `srun` returns. Not measured, so the supervisor must not wait for
   ever.)
2. **The supervisor's own output.** `build_script` redirects each supervisor to
   `{trial_id}/supervisor.log` (`> ... 2>&1`), which only ever holds a traceback, instead of
   `stdout.log`/`stderr.log`, which the supervisor now writes itself. Its output must still
   not go to `script.log`, where an `Error:` line fails the whole experiment (spec 4.1, "Step
   output").
3. **Watch `out/`.** At each `TimeoutExpired`, until a reason is found, call
   `tree_usage(trial_dir / "out", max_entries, max_bytes)`. Past either limit, or on an
   `OSError` (fail closed: the trial made its own `out/` unmeasurable), set `reason`, for example
   `"out/ holds more than 2147483648 bytes (outputs.max_bytes)"`, `"out/ holds more than 10000
   entries"` or `"out/ cannot be measured (EACCES)"`. The existing kill block runs when
   `cancel.exists() or reason`, by name, at every check until the step ends. This reuses the
   measured cancel path (WP5 H1).
4. **Record.** At the end, if `reason` is set, append
   `f"\n[lab] the trial was stopped: {reason}\n"` to the stderr tail before the last rewrite,
   so it is the last line agents see. The `exit` file keeps its three keys.

**How a killed trial is recorded.** The killed step ends with a nonzero code, so
`Submission.read_trial_files` already moves it `running → failed` with `failure: nonzero_exit`
(spec Section 4, existing row). That is the right outcome kind: the trial's own code caused it,
so it is charged and not retried (rule 2 retries only `node_fault`, `submit_lost`,
`scorer_error`, `lab_io`). No new state, failure kind or record field is needed, and
`submission.py`'s state logic is unchanged. A trial that passes a limit and ends before the
next check ends `finished` and is then made `invalid` by the scorer, as today.

**Tests (`tests/test_trial.py`).** The stub entry gains two overrides, `fill=<bytes>` (writes
one file of that size into `out/`, then sleeps) and `files=<n>` (makes n files, then sleeps).
- `test_tree_usage_counts_entries_and_bytes_without_following_links`: a tree with files of
  known sizes, a folder, a symlink to a large folder outside and a FIFO gives the exact
  `(entries, bytes)`. The link counts one entry and no bytes.
- `test_tree_usage_stops_just_past_a_limit`: with 100 files and `max_entries=10`, the result
  is 11 entries. With `max_bytes` below one file's size, it stops after that file.
- `test_tree_usage_walks_a_chain_deeper_than_the_recursion_limit`: 2 000 nested folders give
  2 000 entries and no `RecursionError`.
- `test_tree_usage_raises_on_a_folder_it_cannot_list` (`chmod 000`; skipped as root):
  `PermissionError`.
- `test_a_trial_that_writes_past_max_bytes_is_killed_and_its_sibling_finishes` (`poll_s=0.2`,
  `max_bytes` 1000): the killed trial's code is nonzero, its `exit` file exists, the last line
  of `stderr.log` names `outputs.max_bytes`, and the sibling returns 0.
- `test_a_trial_that_makes_too_many_files_is_killed`: same, with `max_entries` 50.
- `test_an_out_folder_that_cannot_be_measured_kills_the_trial`: the stub makes an `out/sub`
  of mode 000.
- `test_the_logs_keep_only_the_tail` (`LOG_TAIL_BYTES` monkeypatched to 1000; `run_step` runs
  in-process): the stub prints 5 000 numbered bytes to each stream. Each log equals the last
  1 000 bytes printed.
- `test_the_logs_are_written_while_the_trial_runs`: a sleeping stub prints one line. Polling up
  to 30 s finds it in `stdout.log` before the step ends.
- `test_write_inputs_refuses_bad_fields_and_leaves_nothing`: add `outputs` without `max_bytes`,
  with `max_entries=0`, and with `max_bytes="big"`.
- Update the script text expected at `test_trial.py` lines 271-272 (`supervisor.log`) and keep
  the assertion at line 430 that `stdout.log` and `stderr.log` exist.
- Site test (S14 or S17, not run in this build): a trial writing past `max_bytes` on a GPU node
  is killed within one check, and its siblings finish.

## 3. Agent folder size limits (Q-ENV-5 (a), agent part)

**Read:** `issues/agent_folder_quota.md`; `Control.watchdog_cycle`, `read_usage_files`,
`_READER`, `_stuck_reader`, `HELD`, `pause` in `autoresearch/control.py`; `LabManagerConfig` in
`autoresearch/sessions.py`; spec Section 9 R-READ steps 5 and 6.

**New setting.** `agent_folder_max_gib: float = Field(10, gt=0)` in `LabManagerConfig`
(`autoresearch/sessions.py`), read as `self.sessions.config.agent_folder_max_gib`. It holds the
bytes in one agent's clone and home together; the default is provisional. The entry limit is
R-READ's `scorer.MAX_ENTRIES` (10 000), so the walk is bounded as the spec's listing rule
requires, and no second setting is added. Spec Section 2.3 gets the row
`lab_manager.agent_folder_max_gib`.

**Running the walk out of process (R-READ step 6).** `serve` must not walk agent-written folders
itself. `read_usage_files` already starts a `python -I` child with a 30 s timeout and tracks a
stuck child in `_stuck_reader`. Factor that block (Popen, `communicate` with
`READER_TIMEOUT_S`, kill, close pipes, record the stuck child, `TimeoutError`) out into one
function, `run_reader(code: str, args: list[str], request: object) -> object`, which returns
the child's parsed JSON. `read_usage_files` then calls it with `_READER`. This is a split
because the block is reused, and both readers keep sharing one stuck-child guard, which is
right because they read the same file system. A second child program, `_MEASURE`, loads
`tree_usage` with `runpy.run_path(trial.__file__, run_name="reader")` (stdlib only, as `_READER`
loads `scorer.py`). For each agent it walks the clone and then the home with the limits left
over, treats a missing folder as empty, and answers `{agent: [entries, bytes]}`, or
`{agent: "<errno name>"}` if a folder cannot be listed. It never echoes agent content.

**Watchdog step 4 ("Folders"), in `watchdog_cycle` after the dead-pane, no-progress and memory
steps.** For the agents whose record is `running`:
`run_reader(_MEASURE, [trial.__file__, str(scorer.MAX_ENTRIES), str(int(limit_gib * 2**30))],
{a: [root/agents/a/clone, root/agents/a/home]})`. Then:
- On `TimeoutError`: emit `lab.io_stalled` once (source `folders`), as `usage_cycle` does, and
  pause nobody.
- An agent past either limit, or with an unlistable folder (fail closed; **reasoning**: an
  unmeasurable folder could hide data), is paused with
  `self.pause(agent, reason="disk")`, which reuses `_stop_agents` and `Sessions.stop`. Then
  `emit(self.events, "agent.paused", agent, "<agent> is paused: its clone and home hold more than
  <limit> (<n> entries, <x> GiB)", data={"agent": agent, "cause": "disk"})`. `agent.paused` is an
  existing urgent owner event. A failure to pause one agent is logged and does not stop the
  others.
- Add `"disk"` to `HELD`, so a lab-wide `resume` leaves the agent paused and only
  `resume <agent>` ends it **(reasoning: the owner must clean the folder first; a lab-wide
  resume would only let it write again until the next check)**. If it is still over the limit,
  the next watchdog pauses it again.
- Update the docstring of `watchdog_cycle` (step 4) and the module docstring's list of stop
  reasons.

**Tests (`tests/test_control.py`).**
- `test_an_agent_whose_folders_pass_the_limit_is_paused_and_the_owner_is_pinged`: with
  `agent_folder_max_gib` set to 1 KiB, a 4 KiB file in S1's clone. After `watchdog_cycle`, S1 is
  `("paused", "disk")`, the postdoc runs, and one `agent.paused` event has cause `disk`.
- `test_clone_and_home_count_together`: 600 bytes in each against a 1 KiB limit pauses.
- `test_too_many_files_pause_the_agent`: `scorer.MAX_ENTRIES` monkeypatched to 20, and 30
  files in the home.
- `test_links_in_an_agent_folder_are_counted_not_followed`: a link from the home to a large
  folder outside does not pause.
- `test_a_folder_that_cannot_be_listed_pauses_the_agent` (mode 000 subfolder; skipped as root).
- `test_paused_and_stopped_agents_are_not_measured`.
- `test_a_stuck_folder_reader_raises_io_stalled_once_and_pauses_nobody`: `_MEASURE`
  monkeypatched to sleep and `READER_TIMEOUT_S` small. Two cycles give one event.
- Parametrize `test_a_pause_only_resume_agent_ends_survives_a_lab_pause_stop_and_resume` and
  `test_resume_of_one_agent_clears_a_dispute_or_a_security_pause_of_it` with `"disk"`.
- The existing usage-file tests stay green after the `run_reader` refactor.

## 4. Lab-wide `resume` skips `crash_loop` (Q-CTRL-4, related point)

**Code (`autoresearch/control.py`).** Add `"crash_loop"` to `HELD`. `drain` already drops a
`HELD` agent unless the owner's `resume <agent>` recorded its `stopped_at` in `_owner_resumed`
(`resume` does that for a named agent). `_stop_agents` already ignores `stopped` agents for a
lab-wide pause or stop. No other line changes. Update the comment above `HELD` ("pauses and
stops that only the owner's `resume <agent>` ends") and the `resume` docstring. The spec
(Section 7, Commands) already says this (R5-36).

**Tests (`tests/test_control.py`).**
- `test_a_lab_wide_resume_leaves_a_crash_loop_agent_stopped_and_resume_agent_starts_it`: drive
  S1 into `crash_loop` as the existing test does, then `pause()` and `resume()`. The postdoc is
  running, S1 is `("stopped", "crash_loop")`, and the answer does not name S1. `resume(S1)`
  starts it.
- The existing `test_the_third_death_within_six_hours_...` and
  `test_an_agent_the_owner_resumes_after_a_crash_loop_is_counted_afresh` stay unchanged.

## 5. A failed `replace` socket is refused, not fatal (Q-CTRL-5 (b))

**Read:** `issues/added_agent_socket_failure_stops_serve.md`; `Proxy._register`,
`Proxy.add_agent`, `serve_proxy`, `serve_unix` in `autoresearch/proxy.py`; `Control.replace`;
`Sessions.replace`; `add_agent` in `lab_manager.serve`.

**Proxy (`autoresearch/proxy.py`).**
- `serve_proxy`: keep a dict `added: dict[asyncio.Task, asyncio.Future]` from each task made
  for a queued agent to its `bound` future. When a task ends, discard it from `tasks`. If it is
  in `added` and its `bound` future was failed or cancelled (the socket was never bound; `one`
  and `serve_unix` always settle `bound` before a task ends), retrieve the task's exception,
  log it, and continue. Otherwise call `task.result()` as now, so a failure of a cold-start
  agent, or of any agent after its socket was bound, still ends `serve_proxy` (the cold-start
  rule is kept). Update the docstring.
- `Proxy.add_agent`: wrap `await bound` in `try/except BaseException`. On failure, undo
  `_register` inline and re-raise: delete `self.agents[lab_id]` and `self._counters[lab_id]`,
  pop both ids from `self._api_ids`, remove them from `self._postdoc`, and recompute
  `self._roles = {a.role for a in self.agents.values()}`. A retry then passes `_register`. Add
  to the docstring that a failed call leaves the proxy as before.

**Control (`autoresearch/control.py`).** In `replace`, wrap `self.add_agent(...)`. On an
exception, `emit(self.events, "agent.died", new, "<new> could not get its proxy socket (<error>);
the replace was refused and <new> stays stopped; run replace <agent> again", data={"agent": new})`
(the existing owner event for an agent that could not start) and raise `RuntimeError` with the
same text. `command` turns it into `ok: false`. The successor stays `stopped` with
`stop_reason: created`, which `resume_all` starts at the next cold start.

**Retry (`autoresearch/sessions.py`, `Sessions.replace`).** Today a second `replace <old>`
raises "already replaced". Make it repeatable in the one case left by a refused socket: if the
successor's record exists and is `stopped` with `stop_reason` `created` (made, never started),
return its id instead of raising. A successor that has started still raises. This follows the
method's own rule that every step may be repeated.

**`lab_manager.py`.** No change: `add_agent` already forwards the proxy's error to the command's
thread, and `serve` now keeps running because `serve_proxy` no longer ends.

**Tests.**
- `tests/proxy/test_proxy_serve.py`: replace
  `test_a_socket_folder_that_cannot_be_made_fails_the_waiting_call_and_the_proxy_stops` with
  `test_a_socket_that_cannot_be_made_fails_only_the_waiting_call`, parametrized over a socket
  folder of mode 0755 and a `proxy.sock` that is a folder (bind fails). The call raises
  (`PermissionError` / `OSError`). Afterwards an existing agent is still served (one request
  answers 200), `served.task.done()` is false, and `"student3-g1"` and `"bold_lynx"` are in
  neither `proxy.agents` nor `proxy._api_ids`.
- Same file, `test_an_added_agent_can_be_added_again_after_its_socket_failed`: fix the folder
  mode and add again; the socket exists and answers.
- Same file: keep or add a test that a cold-start agent's folder of the wrong mode still ends
  `serve_proxy`.
- `tests/test_control.py`: `test_a_replace_whose_socket_fails_is_refused_pings_the_owner_and_can_be_retried`
  makes `add_agent` raise `PermissionError` once and then succeed. The first command is
  `ok: false` naming `replace student1-g1`, student1-g2 is `("stopped", "created")`, and one
  `agent.died` event is about student1-g2. The second command is `ok: true` and student1-g2 is
  running. Extend `test_a_proxy_that_cannot_add_the_socket_leaves_a_successor_that_the_cold_start_starts`
  with the event. `test_a_student_cannot_be_replaced_twice` stays as is (the successor runs).
- `tests/test_sessions.py`: `test_replace_refuses_everything_but_students_and_a_second_replace`
  now expects the second call to return `"student1-g2"` while it is unstarted, and to raise
  "already replaced" once it has been started.
- `tests/test_lab_manager.py`: `test_a_replace_whose_socket_cannot_be_made_is_refused_and_serve_keeps_running`
  runs a real `serve`, makes `<sockets>/agents/student1-g2` with mode 0755, and sends
  `replace student1-g1`, which answers `ok: false`. `status` still answers `ok: true` and the
  lock is alive. After `chmod 0700`, `replace student1-g1` answers `ok: true` and student1-g2
  is running (waits poll, as in item 6).

## 6. Timing-sensitive tests

Neither failure's output was kept, so which wait failed is not known. Both tests already check
the right things; the change is in how long they wait, not in what they assert.

1. `tests/proxy/test_proxy_adversarial.py::test_idle_connections_beyond_the_cap_are_closed_and_others_still_served`.
   It gives each of the last five connections a fixed 5 s `recv` timeout and assumes they are
   the ones closed ("accepted in order"). On a loaded runner the server may not have accepted
   them within 5 s. Change: poll all `MAX_CONNECTIONS + 5` held connections up to one 60 s
   deadline, checking each with `conn.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT)` (`b""` or
   `ConnectionResetError` means closed, `BlockingIOError` means open, a 0.05 s sleep between
   rounds), until five are closed. Then assert that exactly five are closed and
   `MAX_CONNECTIONS` are still open. This is stricter than today (it also checks that no
   connection under the cap was closed) and no longer depends on the accept order or on speed.
   The two follow-up requests are unchanged; the client already has a 60 s timeout.
2. `tests/test_lab_manager.py::test_a_crash_with_agents_running_ends_and_resumes_them`. Every
   wait already polls through `helpers.wait_for`, but with 10 s ("servers to die") and 30 s
   (default) limits. A second cold start (two the_lab.api servers, ending the old containers,
   resuming two sessions) can take longer on a loaded machine **(reasoning)**. Change: pass
   `timeout=60` to "servers to die" and `timeout=120` to "the first cold start", "claude" and
   "new containers". `running_ok`'s own 30 s waits then run only after the containers exist.
   The assertions are unchanged. `wait_for` already prints `serve`'s output on failure, so a
   future failure names its step. (A single higher default in `helpers.wait_for` would be one
   place, but it would put `tests/helpers.py` in both tracks; see Tracks.)

## Spec revisions (`docs/notes/plans/interface_spec.md`)

The latest revision entry is R5-37. New rows in "Changelog: revision 5":

| Source | Change | Sections |
| --- | --- | --- |
| R5-38 (owner, 14 Dec) | Trial limits as built (Q-ENV-6 (a), Q-ENV-5 (a) trial part). Site key `job_memory_gib` (int, GiB, required): each trial container gets `--memory` = `job_memory_gib` × 1024 / the trials in its job (MiB) and a `/tmp` of min(8 GiB, half that), after the site's flags. The supervisor reads the step's output through pipes and keeps the last 1 MiB of each of `stdout.log` and `stderr.log`, rewritten at each 30 s check; its own output goes to `supervisor.log`. At each check it measures `out/` (`trial.tree_usage`: no link followed, stops past a limit) and kills the container by name past `outputs.max_bytes` or 10 000 entries, or if `out/` cannot be measured; the trial ends `failed: nonzero_exit` and the last line of `stderr.log` names the limit. `inputs.json` `outputs` always holds `max_bytes` (default 2 GiB) and `max_entries` (R-READ's 10 000) (D-061) | 1.3, 2.2, 2.4, 4, 4.1, 12 |
| R5-39 (owner, 14 Dec) | Agent folders, resume and replace as built (Q-ENV-5 (a) agent part, Q-CTRL-4, Q-CTRL-5 (b)). `lab_manager.agent_folder_max_gib` (float, default 10): the watchdog measures each running agent's clone and home together in R-READ's reader child (30 s timeout, `lab.io_stalled` on a stall) and pauses an agent past it, past 10 000 entries, or with an unlistable folder, as `disk`, raising `agent.paused` (cause `disk`); `disk` and `crash_loop` end only by `resume <agent>`. A `replace` whose socket cannot be bound is refused (`ok: false`, `agent.died` for the successor); the proxy forgets the successor, `serve` runs on, and `replace <old>` again retries while the successor has never started (D-061) | 2.3, 6, 7, 8, 9, 12 |

Text changes those rows imply:
- **1.3, Trial row:** `TRIAL_LIMITS` no longer holds `/tmp`. Add the memory flag and the `/tmp` rule.
- **2.2:** add a row for `job_memory_gib`. **2.4:** add the key to the example, as
  `job_memory_gib: <measured in S17>`.
- **2.3:** add a row for `lab_manager.agent_folder_max_gib`.
- **4, "Size" row:** a running trial is stopped at the next check, and a finished one is
  `invalid` as before.
- **4.1:** add `supervisor.log` to the folder listing. In "Step output", the logs are the last
  1 MiB.
- **7, Commands:** the `replace` retry.
- **8, events table:** `agent.paused` causes become (`usage_dispute`, `security`, `disk`).
- **9, R-READ step 6:** name the folder measurement among the reader child's reads.
- **12:** remove the "Scratch quota (Q-ENV-5)" and "Trial memory (Q-ENV-6 …)" rows. Add one
  row: "podman-hpc's `--memory` under Slurm on compute nodes, and the Perlmutter
  `job_memory_gib`, are measured in S17".

## Decision-log entry (`docs/notes/decisions/log.md`)

**D-061. Trial and agent limits, crash-loop resume and a refused replace, as built (owner,
14 Dec 2026; Q-ENV-6 (a), Q-ENV-5 (a), Q-CTRL-4, Q-CTRL-5 (b)).**

- **Trial memory.** Each trial container gets `--memory` equal to the site's new
  `job_memory_gib` divided by the trials in its job. The share is computed by `build_script` and
  passed to each supervisor. `/tmp` is min(8 GiB, half the share), because tmpfs pages count
  against the container's own memory.
- **Trial output.** The supervisor keeps only a 1 MiB tail of each log, read through pipes. At
  each 30 s check it measures `out/` with a bounded walk that follows no link, and kills the
  container through the cancel path past the template's `max_bytes` or R-READ's 10 000
  entries. Such a trial ends `failed: nonzero_exit`, charged and not retried, with the reason
  as the last line of `stderr.log`. No new state or failure kind was needed.
- **Agent folders.** The watchdog measures each running agent's clone and home together in
  the R-READ reader child, and pauses an agent past `lab_manager.agent_folder_max_gib`, past
  10 000 entries, or whose folders cannot be listed, as `disk`, with `agent.paused` to the owner.
- **Held reasons.** `disk` and `crash_loop` join `security` and `usage_dispute` as the
  reasons only `resume <agent>` ends.
- **Refused replace.** A `replace` whose new socket cannot be bound now fails only that call.
  The proxy forgets the successor, `serve` keeps running, the owner gets `agent.died`, and
  `replace <old>` again retries while the successor has never started.
- **Tests.** The two timing-sensitive tests now poll up to a generous limit.
- *Reverse if:* S17 shows podman-hpc's `--memory` is not enforced or conflicts with Slurm's
  limit on compute nodes (then use Slurm's per-step `--mem`). Also reverse if the walks prove
  too slow on Lustre for 30 s (then measure less often or with a per-agent quota).

## Issue files to delete (when their tests pass)

- `docs/notes/issues/trial_memory_limit.md`: its S17 check moves to spec Section 12.
- `docs/notes/issues/trial_output_is_unbounded_on_scratch.md`
- `docs/notes/issues/agent_folder_quota.md`
- `docs/notes/issues/added_agent_socket_failure_stops_serve.md`
- `docs/notes/issues/timing_sensitive_tests.md`: delete once both tests are changed. A
  further flake would be a new issue.

## Two coding tracks

| Track | Items | Files |
| --- | --- | --- |
| A | 1, 2 | `autoresearch/trial.py`, `autoresearch/submission.py`, `tests/test_trial.py`, `tests/test_submission.py`, `tests/helpers.py` (`SUBMISSION_SITE`), `tests/site/test_trial_site.py`, `tests/site/test_scorer_site.py`, `docs/design/trials.qmd`, `docs/design/submission.qmd` if it lists the site keys; deletes the two trial issues |
| B | 3, 4, 5, 6 | `autoresearch/control.py`, `autoresearch/proxy.py`, `autoresearch/sessions.py`, `tests/test_control.py`, `tests/test_sessions.py`, `tests/proxy/test_proxy_serve.py`, `tests/proxy/test_proxy_adversarial.py`, `tests/test_lab_manager.py`, `docs/design/control.qmd`, `docs/design/proxy.qmd`, `docs/design/sessions.qmd` (new key); deletes the other three issues |

- **The one dependency.** Track B's item 3 calls `trial.tree_usage`, which Track A writes.
  Track A makes `tree_usage` and its four tests its first commit, and pushes it. Track B does
  items 4, 5 and 6 first, then rebases on that commit (or starts from it) before item 3. Track B
  never edits `trial.py`.
- **Shared files.** The spec, the decision log and `docs/notes/github/todo.md` are touched by
  both tracks. Neither track edits them. One final docs commit, after both tracks are merged,
  writes R5-38, R5-39, D-061 and the todo entry.
- **`tests/helpers.py`.** Only Track A edits it. That is why item 6 passes explicit timeouts
  in `test_lab_manager.py` instead of raising `wait_for`'s default.
- **`todo.md` entry (owner action).** Add `job_memory_gib` to the private Perlmutter site file
  before the next start; a missing key now stops `serve`.

## Open points

1. **Required `job_memory_gib`.** A required key stops every site file without it; a default
   would let a lab run on a guessed number. Recommendation: required, with a `todo.md` entry
   for the owner. The alternative is reading the job's memory at run time in the supervisor
   (`SLURM_MEM_PER_NODE`, or the job cgroup's `memory.max`). Neither is measured on Perlmutter,
   and both add code to the standalone `trial.py`. Recommendation: the site key now, and
   revisit if S17 shows a reliable variable.
2. **Not measured.** The Perlmutter value of `job_memory_gib`, and whether podman-hpc's
   `--memory` is enforced under Slurm's cgroup on compute nodes, are both for S17. Whether to
   add `--memory-swap` equal to `--memory` is also open. Recommendation: no, unless S17 shows
   swap on GPU nodes.
3. **The `/tmp` rule.** "Half the share" is my choice; any rule below the share works.
   Recommendation: keep it, it only matters below 16 GiB per trial.
4. **Pipe EOF on a compute node.** Whether the pipes reach EOF promptly when the step ends
   (podman's `conmon` may hold them) is not measured, hence the bounded join.
   Recommendation: check in the S14 site test.
5. **10 000 entries for agents.** This limit for clone and home together comes from R-READ, as
   asked. A long-lived clone with many loose git objects, or a large `~/.claude`, may pass it
   in normal work. Recommendation: keep it and record counts in the test lab. If it binds,
   add a `lab_manager` entry setting and accept a longer walk. The 10 GiB byte default is a
   guess. Also open: whether 10 000-entry walks of every agent fit in 30 s on Lustre.
6. **Watchdog cadence.** `watchdog_minutes` defaults to 30, so a fast writer can write a lot
   between checks. The owner chose "on its watchdog cycle". Recommendation: build it there;
   if the test lab shows fast writers, lower `watchdog_minutes` or measure in `usage_cycle`'s
   30 s loop.
7. **Unlistable folder.** Fail-closed (pause) is my reasoning. The other choice is to report and
   not pause. Recommendation: pause; the ping names the error.
8. **`disk` in `HELD`.** This is my reasoning, not the owner's words. Recommendation: held.
9. **Class of `agent.paused`.** It is in the "security" class in the events table, and a disk
   pause is operational. Recommendation: reuse it and accept the label, rather than add an
   event.
10. **How the owner retries.** A refused replace is retried as `replace <old agent>`. A
    `resume <new agent>` before that would start it without a socket; it is not guarded.
    Recommendation: the refusal message names the retry command. Guarding `resume` of a
    never-started successor is left for later.
11. **The 60 s `add_agent` timeout.** If `add_agent`'s 60 s wait in `lab_manager` times out
    while the bind later succeeds, the command reports a failure for an agent the proxy then
    serves. This is rare **(reasoning)**. Recommendation: leave it; a retried `replace` then
    fails on the duplicate id, and the next cold start starts the successor.
12. **Leftover spec row.** Section 12's "Proxy" row still names `add_agent` and the deleted
    `issues/replaced_student_has_no_proxy_socket.md`. Recommendation: drop that sentence in the
    final docs commit.

### Critical Files for Implementation
- autoresearch/trial.py
- autoresearch/control.py
- autoresearch/proxy.py
- autoresearch/submission.py
- autoresearch/sessions.py

## Revision 1, after the adversarial review (15 Dec 2026)

An adversarial reviewer checked this plan against `main` and against the two branches it will
be built on, `build/09b2-submission` and `build/14-lab-tools`. Every change below was accepted
and overrides the text above where they differ. Line numbers are from the review.

1. **Memory share follows the job's real memory (blocker).** 09b2 adds a shared QOS
   (`SharedQos`, `qos_of`, `node_share`), so a small batch no longer has a whole node, and
   `job_memory_gib / n` would give each trial more than the job holds. Instead:
   - the site key is `node_memory_gib` (int, GiB, required): the memory of one node that jobs
     may use;
   - `Submission` computes `memory_mib = node_memory_gib * 1024 * node_share(n) // n`, where
     `node_share` already exists;
   - that value goes to `build_script` as one more lab-made podman flag, `--memory=<m>m`, placed
     after the site's flags. It is not a new positional argument, so `trial.py step`'s
     arguments, `run_step` and `__main__` stay unchanged. A job already queued with an old
     script keeps working after an upgrade;
   - tests cover a whole-node job and a 2-trial shared-QOS job.
   - The test lab's value is set by the builder from NERSC's published node memory (cited) and
     marked provisional. The site check in item 14 below measures it.
2. **Reuse 09b2's reader child.** Drop `run_reader` and `_MEASURE`:
   - add a `usage` operation to `rread.OPS` that calls `trial.tree_usage` for each agent;
   - the watchdog runs it through `rread.Child(..., rread.READ_TIMEOUT_S)` and keeps the
     `Child` so that a cycle is skipped while an older one is still alive;
   - port `read_usage_files` to the same child and delete `control._READER` and
     `READER_TIMEOUT_S`, so one timeout and one reader remain.
   - Track B therefore edits `rread.py`.
3. **`outputs` defaults in `scoring.create_run`**, the one place a run is made, not at
   `Submission`'s call.
4. **No `/tmp` rule.** Keep `--tmpfs=/tmp:...,size=8g` in `TRIAL_LIMITS`. tmpfs pages count
   against the container's own `--memory`, so a trial that fills `/tmp` past its share is
   killed alone. `TMP_MAX_MIB` and its test are dropped.
5. **A refused successor is never started by accident.** A lab-wide `resume` skips agents with
   `stop_reason == "created"`. `resume <agent>` of such an agent is refused with "run replace
   <old> again". There is a test for each.
6. **The folder step runs before the memory step** in `watchdog_cycle`. That step returns early
   when `free_memory_gib` fails, and that must not switch the disk limit off. A test makes
   `free_memory_gib` raise.
7. **A separate file-count limit for agents:** `lab_manager.agent_folder_max_files` (int,
   provisional default 200 000). git alone may keep up to 6 700 loose objects before it packs
   them (`gc.auto`). R-READ's 10 000 bounds the reading of untrusted folders and stays the
   limit for trial `out/`. The walk time on Lustre is measured in the test lab.
8. **Logs survive the supervisor's end.**
   - Empty `stdout.log` and `stderr.log` are written when the step starts.
   - A `SIGTERM` handler does a final rewrite and writes the `exit` file (Slurm sends `SIGTERM`
     at walltime and waits `KillWait` before `SIGKILL`).
   - A rewrite is skipped when nothing new has arrived.
9. **No change in place to the proxy's maps.** `_register` and its undo build new dicts and
   sets and assign them. 14's lab-tool threads iterate `_api_ids` (`text_rules`), and a change
   in place could raise "dictionary changed size during iteration" there.
10. **`Proxy.add_agent` is idempotent.** It returns at once when the same agent is already
    registered and its socket is bound, so a retry after `lab_manager`'s 60 s timeout and a
    late bind succeeds.
11. **Smaller `serve_proxy` change.** No `added` dict. Inside `one()`, a `bound` future that
    failed before the socket was bound is logged and the function returns. `exception()` is
    never called on a cancelled future.
12. **The folder stall has its own once-flag.** `self._stalled` is reset by `usage_cycle` every
    30 s.
13. **Stronger tests:**
    - while the trial prints, its logs stay at most the tail plus the reason line;
    - the supervisor finishes when a leftover process still holds the pipe after `srun`
      returns (the fake podman exits while its container keeps running);
    - the folder walk runs out of process (`trial.tree_usage` made to raise in the parent);
    - the `[lab] the trial was stopped` line appears in `get_trial`'s tail once 14 lands;
    - `"disk"` is added only to the pause test, and `crash_loop` keeps its own test.
14. **One site check before merge.** One short debug-QOS job on the GPU allocation, within the
    4-job limit: a 2-trial batch where one trial allocates past its share. It passes if that
    trial is killed alone and the other finishes. This checks that podman-hpc enforces
    `--memory` inside a Slurm step. S17 measures the rest.
15. **References updated after the merges.** `read_trial_files` becomes `read_files` /
    `apply_files` in 09b2. The spec revision and decision ids are the next free ones when the
    docs commit is written.
16. **`tree_usage`'s docstring says why it does not reuse `scorer.list_tree`:** `scorer.py`
    imports NumPy and is mounted alone in its container, and `trial.py` must stay
    standard-library only. A trial whose `out/` is deeper than `scorer.MAX_DEPTH` is also
    killed, because the scorer would refuse it.
17. **Documented:** a later owner `pause <agent>` replaces a `disk` or `security` reason with
    `owner_pause`.
18. **The bounded join's reason is corrected.** On a node, Slurm forwards `srun`'s output, so
    nothing outside holds the pipe. The bound is there for the test fake and for safety.

**Open points after the review.** Only open point 8 needs the owner: whether a `disk` pause
should outlast a lab-wide `resume`. It is asked as Q-CTRL-8, and the build goes ahead on the
recommendation (held). Open points 1 to 4, 7 and 9 to 12 are settled by the changes above.
Open point 5 is settled by change 7, and the owner is told. Open point 6 was already the
owner's choice.

**Build order.** Coding starts after `build/09b2-submission` and `build/14-lab-tools` have
`main` merged in, and builds on top of them.

**Addendum to item 6 (15 Dec 2026).** A third test failed once under load, while two test
processes ran at the same time during the 09b2 merge. It passed when its file was run alone:
`tests/test_submission_scoring.py::test_a_batch_whose_job_ended_while_a_read_stalled_is_settled_at_a_later_step_not_failed_as_no_exit`.
It uses a 0.3 s reader-child timeout to make a read stall. Track B adds it to
`timing_sensitive_tests.md` and gives it the same treatment, but only where the short timeout
is not itself the thing being tested. A stall must still be made reliably, for example with
the fake child's "hang" mode, not by racing a short deadline.

## Revision 2, after the owner's answer to Q-CTRL-8 (15 Dec 2026)

The owner's answer, verbatim: "If an agent goes past its folder size, then the agent should clean
up and remove some folders, rather than sitting idly and doing nothing. Therefore, the agent
should be resumed and made to make space." This replaces item 3's pause, and revision items 7
and 8's `disk` hold:

1. **Over the limit.** An agent whose clone and home pass `agent_folder_max_gib` or
   `agent_folder_max_files`, or whose folders cannot be listed, keeps running. It is marked
   as over its folder limit and told, through the lab's existing channel to agents, its
   measured size and the limits, and that it must delete files until it is under them.
   `lab_state` shows the same.
2. **Made to make space.** While the agent is marked, its `submit_trial` is refused with that
   reason.
3. **Cleared quickly.** Marked agents alone are measured again on the 30 s control cycle,
   through the same reader child and never more than one child at a time. The mark clears at
   the first measurement under both limits.
4. **Owner notices.** The owner gets a non-urgent notice when an agent is marked and when the
   mark clears.
5. **Backstop (Q-CTRL-9 (a), the owner's answer of 15 Dec 2026).** At twice either limit the agent is
   paused as `disk`, with the urgent `agent.paused`. `disk` is not held: a lab-wide `resume`
   restarts the agent, which is then marked and told again. `crash_loop` stays held
   (Q-CTRL-4).

**Site check additions after the Track A review (15 Dec 2026).** The same short debug-QOS job
for item 14 also answers three questions that the review of the trial supervisor left open.
First, whether podman-hpc's `conmon` keeps a container log file that grows without bound
when a trial prints for hours, and where that file lives (the supervisor keeps only the last
1 MiB of each stream, but a second copy on scratch would be unbounded). Second, whether
rootless podman-hpc enforces `--memory` at all, which needs cgroups v2 delegation of the
memory controller to the user's slice; item 14's killed-alone result answers it, and a
failure means the per-trial memory limit is not a wall. Third, the memory a shared-QOS job
actually gets (read it from the job's cgroup, not from the request), compared with
`node_memory_gib / gpus_per_node` per GPU, which is what `Submission.launch` divides.
