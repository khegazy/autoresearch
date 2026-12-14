---
kind: research
area: interfaces
status: done
opened: 2026-12-13
---

# Second adversarial review of the interface specification (revision 1)

Reviewed: `docs/notes/plans/interface_spec.md`, revision 1 (cited as "spec L<n>"), diffed
against revision 0. Also read: the first review
(`2026-12-13_review_interface_spec.md`, findings F1 to F19), the_lab.api at `3641d23`
(cited as `file:line` under `the_lab/`), the WP4 worktree in progress
(`worktrees/04-the-lab-api`: `docs/design/the_lab_api.qmd`, `autoresearch/git_fetch.py`),
and `docs/sites/perlmutter.qmd`. I started no server, container, job or agent. Local checks
ran with the lab venv's Python 3.12.16 on the login node (kernel 6.4, glibc 2.38, git
2.51.0); "measured" below means one of those checks.

## Summary

Revision 1 closes most of the first review's findings on paper. Five of the fixes do not
hold as written, and the revision opens one new high-severity hole:

1. **New, high.** The gate-3 fetch container mounts the whole lab clone `project/`
   read-write. That folder holds the clone's `.git/config`, the trusted preamble
   `.the_lab/preamble.sh`, and all of the visible server's state. Any code execution
   inside that container therefore becomes code execution on the host as the owner. It
   also becomes a way to publish the_lab.api's state to every agent through `mirror.git`.
   The container's value comes from mounting nothing worth writing, and this mount gives
   that up. A bundle file written to an empty folder closes it with less code.
2. **F10 not fixed, high.** The token bucket as specified (capacity 10, refill 2 per
   minute) allows 20 commands in a 5-minute window, not 10. The bucket also does not match
   the WP4 patch being written, which shares queries inside one process only. The lab
   manager cannot import the patched function, because the_lab.api lives in a separate
   virtual environment.
3. **F7 not fixed, high.** `submit_unknown` is settled twice, once by the lab after one poll
   and once by WP4's P3 patch after two polls. The lab's single check can retry a job that
   exists, so the trial runs twice. Cold-start reconciliation has no rule for a batch whose
   experiment `failed`, or for a batch with several experiments. `cancel_trial` on one
   trial of a packed batch is undefined. A candidate's two jobs, submitted "together or not
   at all" under first-come-first-served slots, can wait forever.
4. **F1 partly fixed, medium.** R-READ can be implemented with the `O_NOFOLLOW` walk, but
   the `openat2` path cannot be used from Python 3.12 or glibc 2.38 (measured). A thread
   timeout does not stop a blocked read, and some reads of agent- or trial-written data
   are not covered by R-READ.
5. **F6 partly fixed, medium.** Full-evaluation runs still leak through timing, charges and
   rerun ids. Planted runs share the `H-` number sequence, so gaps in a student's own `H-`
   ids reveal that planted runs exist. That contradicts R-VIEW.
6. **F5 mostly fixed, medium.** No agent string reaches a shell. However, the job script
   runs outside any container with the agent's checkout as its working folder. Dictionary
   values in overrides can also carry `_target_` past gate 2.

## Findings

Severity is my judgment. "Not fixed" marks a first-review finding whose fix leaves a gap.
"New" marks a problem the revision introduced or the first review missed. Each finding
ends with a proposed change.

### High

**H1 (new). The fetch container mounts the lab clone read-write, so code execution in it
reaches the host and every agent.**

- **Where.** Spec L188-189 (`agents/<id>/clone` → `/src` ro; `<sa>/labs/<lab>/project` →
  `/dst` rw), L1045-1056 (gate 3.3 to 3.5), L112 (`project/` holds `.the_lab/`).
- **Evidence.**
  - the_lab.api reads its trusted preamble from the server's repository,
    `local_repo_dir/.the_lab/preamble.sh` (`executors/slurm.py:433-456`). If that file is
    a link, the_lab.api resolves it and links the job's copy to the target. It also
    copies `.the_lab/bin/*` into every job. Each job's wrapper sources the preamble on the
    compute node, outside any container, as the owner (`deps.py:85-96`).
  - `serve` rewrites the preamble only at start (spec L255, L1295).
  - Host-side git runs in the same clone: gate 3.4's content check, gate 3.5's push, the
    `git archive` of the working evaluator (spec L185), and the_lab.api's own pushes and
    worktree commands. A repository's own `.git/config` can name programs that git runs.
    One example is `log.showSignature=true` with `gpg.program=<path>`, which `git log`
    obeys. WP4's `HARDENED_CONFIG` (`autoresearch/git_fetch.py`) overrides only six keys,
    and the_lab.api runs git with none of them.
  - Gate 3.4 checks only the commits in `main..incoming` against path names. A container
    that can run code can point `refs/lab/incoming/<agent>` at a commit holding copies of
    `.the_lab/` files under harmless names. That commit passes gate 3.4 and is pushed to
    `mirror.git`, which every agent mounts.
- **Failure.** One code-execution bug in git's handling of an untrusted local source
  repository becomes host code execution on every later job and leaks the_lab.api state
  (all agents' messages and threads) to all agents. Running git inside the container is
  what lets that bug fire: `git fetch /src` starts `upload-pack` in `/src`, which reads the
  agent's `/src/.git/config`. *Conjecture:* I know of no such bug in git 2.45.1 or later,
  or in the 2.39.4 backports. The container exists to survive exactly this kind of bug, and
  the read-write mount removes that protection.
- **Proposed change.** The least code, with no staging repository:
  1. **In the container.** Mount `/src` read-only and an empty, lab-created `trials`-style
     folder read-write as `/out`. Run
     `git -C /src bundle create /out/x.bundle refs/heads/<branch>` with WP4's hardened
     settings. Nothing else is mounted.
  2. **On the host.** Read the bundle under R-READ with a size cap. Then run
     `lab_git(project, "fetch", "/…/x.bundle", "+refs/heads/<branch>:refs/lab/incoming/<agent>")`.
     A bundle is a data file, so no untrusted configuration is read. `transfer.fsckObjects`
     checks every object, and `lab_git` already sets it.
  3. **Tidy up.** Delete the bundle afterwards.

  If the owner keeps fetching into a mounted repository, it must be a throwaway bare
  repository, never `project/`, and the host must import from it as a bundle in the same
  way.

**H2 (F10 not fixed). The token bucket's arithmetic allows twice the limit, and the bucket
does not exist in the WP4 patch.**

- **Where.** Spec L882-904; L284 (`poll_seconds` 180).
- **Evidence.**
  1. *Arithmetic.* A bucket with capacity C and refill rate r allows C + r·T commands in
     any window of length T. With C = 10 and r = 2/min over T = 5 min, that is
     10 + 10 = **20**. The spec states "10 commands in any 5-minute window".
  2. *WP4 design.* Patch 3 shares one result per tool among "all executors for the same
     scheduler". It uses a per-key lock held across the call and `query_interval`
     (default 60 s, not 180). It is in-process, has no file bucket, and does not route
     `sbatch` or `scancel` (`docs/design/the_lab_api.qmd`, "Patch 3").
  3. *Lab side.* "The lab's own `sacct` imports and calls the same function" (L887). WP4
     says "Nothing is installed into the lab's own environment. The pinned copy lives in a
     separate clone and a separate virtual environment" (`the_lab_api.qmd` §1). The import
     cannot work, so the lab would need a second copy of the bucket, which breaks the
     one-source rule.
  4. *Timeout.* If the token wait happens inside the_lab.api's `sbatch` call, which has a
     timeout, then a long wait for a token reads as "sbatch timed out". That gives a false
     `submit_unknown` for a job that was never submitted. *Conjecture:* this depends on
     where WP4 places the wait.
- **Failure.** S15 can fail by a factor of 2 under bursts, for example several completions
  after an outage. The spec and WP4 are drifting apart on a WP2a rule.
- **Proposed change.**
  - Replace the bucket with a sliding-window log. The file under `flock` holds the
    timestamps of the last 10 commands, and a command waits until the oldest is more than
    300 s old. This is the same amount of code, and it enforces exactly "10 in any 5
    minutes".
  - Put the wait before any subprocess timeout starts.
  - Have the lab run no Slurm command of its own: read charges from the experiments'
    `sacct` results that the_lab.api already fetches, so there is one caller.
  - Name one setting for the poll interval. Either the site file's `poll_seconds` is
    written into the_lab.api's `query_interval` by `serve`, or the spec adopts WP4's name.
  - Hand the rule to WP4 now, because its patch is being written.

**H3 (F7 not fixed). `submit_unknown` is settled in two places, and the lab's settlement can
run a trial twice.**

- **Where.** Spec L786-787, L1307.
- **Evidence.** The WP4 P3 design keeps an unconfirmed experiment `running` with
  `meta.slurm_submit_unknown`. It looks for job `thelab-<label>` in `squeue`, then in
  `sacct`, "and again after one `query_interval`", and only then fails it. The task also
  restarts after a server restart (`the_lab_api.qmd`, "Patch 4"). The spec instead has
  `serve` decide at "the next aggregate poll": if no job is seen, it marks the trial
  `failed: submit_lost` and retries automatically.
- **Failure.** Slurm can accept a job whose `sbatch` client timed out. The job may then not
  yet show in the first `squeue --me` (*conjecture* about controller latency). The lab
  retries, the original job also runs, and the trial runs twice. That breaks rule 1 ("a
  trial runs at most once") and double-charges. The same logic also exists twice, against
  the one-source rule.
- **Proposed change.** `serve` derives `submit_unknown → queued | failed` only from the
  experiment status that P3 settles, and adds no query of its own. Delete "WP4 defines the
  query" (L787).

**H4 (F7 not fixed). Cold-start reconciliation, cancellation and candidate pairs have
missing cases.**

- **Where.** Spec L1300-1307 (reconcile), L798 (cancel), L347 and L1420-1422 ("together or
  not at all"), L784 (`approved → pending`).
- **Failure cases.**
  1. *Experiment failed before the state was written.* `sbatch` is refused for a QOS limit,
     and P3 marks the experiment `failed` and removes its folder. `serve` then crashes
     before it appends `pending`. Cold start finds one `failed` experiment for the batch,
     but the three listed cases are "none", "pending" and "started". Under the nearest
     reading ("none"), it resubmits, which happens to be right. Under "started" it appends
     `queued`, and the trial then fails `no_exit` and is charged to the student.
  2. *Several experiments per batch.* After `approved → pending → approved`, one batch id
     has a failed experiment and a new one. "List the experiments with that
     `meta.lab_batch_id`" then returns two, and no rule covers that. A crash during the
     second attempt can lead to a third experiment.
  3. *Unconfirmed experiment at cold start.* An experiment created with unknown submission
     counts as "already started → queued". If P3 later fails it, the lab records
     `failed: no_exit` instead of `submit_lost`, so there is no automatic retry and the
     student is charged.
  4. *Cancelling one trial of a packed batch.* `cancel_trial` acts on one trial, but
     the_lab.api cancels a whole experiment, which kills its siblings. How one `srun` step
     is cancelled is not specified.
  5. *Cancelling from `submit_unknown`.* The trial becomes `cancelled` while a job may
     exist. Nothing cancels it by name, so it runs and charges.
  6. *Candidate pair.* The two hidden jobs need two free slots at once, but slots are
     shared first come, first served (`jobs.total_max` 4, debug `max_running` 2).
     Single-job student submissions can keep the pair waiting forever. If one `sbatch` of
     the pair is accepted and the other is refused (QOS), the table returns one to
     `pending`, which breaks "together or not at all", and no rule cancels the first.
  7. *Scorer killed by a crash.* Cold start does not re-score `finished` trials or remove a
     leftover scorer container. It also does not delete leftover `cases/`, `score/refs/`
     and `methods/` copies, which are hidden material on scratch (L848-854 say "removed
     after", which a crash skips).
- **Proposed change.**
  - Put an attempt number in the experiment meta (`lab_batch_id`, `attempt`). Reconcile on
    the highest attempt, and treat `failed` the same as "none".
  - Make `cancel_trial` cancel only trials in `pending` or `approved`. A queued or running
    trial is cancelled by cancelling its batch, and only when every trial of the batch
    belongs to the caller. Otherwise refuse.
  - Add `submit_unknown → cancelled` only after P3 settles.
  - Reserve the slots for a nominated candidate: no new student job starts while a
    candidate pair waits for slots that the cap could give it.
  - Add to cold start: remove hidden copies in every trial folder whose trial is not
    `queued` or `running`, kill any leftover scorer or fetch container by name, and
    re-queue scoring for `finished` trials.

### Medium

**M1 (F1 not fixed). R-READ as written: one path cannot be used, and the timeout does not
do what it says.**

- **Where.** Spec L1236-1253.
- **Evidence (measured).**
  - Python 3.12.16 has no `os.openat2`, and glibc 2.38 exports no `openat2` symbol. The
    kernel (6.4) supports the syscall, but only through `ctypes` and a hand-built
    `struct open_how`.
  - `os.open(name, O_RDONLY|O_NOFOLLOW|O_NONBLOCK, dir_fd=d)` refuses a link (ELOOP) and
    opens a FIFO without blocking.
  - `os.open` **ignores `dir_fd` when the name is absolute**. A test opening
    `/etc/hostname` with `dir_fd` set went to the absolute path.
- **Gaps.**
  1. *Two code paths.* "`openat2` where available" means two implementations for one rule.
     Only the `O_NOFOLLOW` walk works without `ctypes`.
  2. *Absolute names and `..`.* The walk must refuse any component that is empty, `.`,
     `..` or contains `/`. Otherwise a name taken from a config or a listing escapes the
     trusted folder.
  3. *Device files.* `O_NONBLOCK` stops a FIFO from blocking the open, but opening a
     character device still runs its driver's `open`. It is safer to open with
     `O_PATH|O_NOFOLLOW`, `fstat`, refuse anything that is not a regular file, and only
     then reopen with `/proc/self/fd/<n>` for reading. `O_PATH` is available (measured);
     with `O_PATH`, a link opens as itself, so the `S_ISLNK` check must come first.
     *Conjecture:* rootless podman usually cannot create real device nodes, so this is
     defence in depth.
  4. *Timeout.* `asyncio.wait_for(asyncio.to_thread(...))` returns at the timeout, but the
     thread stays blocked in the kernel. A blocked Lustre read is not affected by
     `O_NONBLOCK`, which only matters for FIFOs, sockets and devices. Each stall uses up one
     worker of the default executor (32 at most). Enough stalls block every `to_thread`
     call in `serve`. At exit, the interpreter joins executor threads, so `serve` cannot
     stop either.
  5. *No limit on entries.* Trial code can create millions of files in `out/`, and agent
     code can do the same in its home. `scandir` then walks all of them.
- **Proposed change.**
  - Remove `openat2` from the rule.
  - Add the name check.
  - Use `O_PATH`, then `fstat`, then reopen.
  - Run R-READ on a dedicated executor of a few threads. After a timeout, mark that source
    "stalled", do not read it again until it answers, and raise an owner event.
  - Cap listings at 10 000 entries and depth at 8.
  - State that a timeout is not the agent's fault: the result is `failed: lab_io`, not
    `invalid`, and the student is not charged.

**M2 (F1 not fixed). Reads of agent- or trial-written data that R-READ does not cover.**

The spec lists these and cites R-READ correctly: `usage.json` (L408, L714), `out/`
outputs, `config.yaml` and hashes (L707), score files (L708), `started` and `exit`
(L876), `train_log.jsonl` and the `stderr.log` tail (L877-878), the clone shape check
(L1042), and the scorer's `/in` (L184). These are missing or mis-scoped:

1. *Host git in the lab clone after the fetch* (gate 3.4, 3.5, the evaluator's
   `git archive`). That clone was writable from the container (H1). With H1's bundle
   change, the remaining read is the bundle file, which should be read under R-READ.
2. *The offline W&B folder in `out/`* (L863; `wandb` L450). Who uploads it, and how, is not
   said. `wandb sync` follows links. It must read only a copy staged under R-READ, never
   for hidden kinds.
3. *the_lab.api's `git worktree add` of the agent commit* (`executors/slurm.py:388`) runs
   on the host with the system git configuration. On this login node that configuration
   defines `filter.lfs.*` with `required=true` (measured: `git config --system --list`),
   and `/usr/bin/git-lfs` exists. A committed `.gitattributes` with `filter=lfs`
   therefore runs git-lfs on the host over agent-chosen files. git-lfs reads `.lfsconfig`
   from the checkout for its server URL. *Conjecture:* git-lfs limits `.lfsconfig` to a
   safe list of keys, so this is an outbound request or a failed checkout, not code
   execution. Fix: add `.gitattributes`, `.lfsconfig` and `.gitmodules` to gate 3.4's
   fixed list, or run both servers with `GIT_CONFIG_NOSYSTEM=1`. Gate 3.5 already uses it
   for the lab's own pushes, so the rule is not applied consistently.
4. *`session_id` in `resume.json`* (L720). Its source is not given. If it is read from
   `~/.claude/` in the agent home, that read is of an agent-writable tree and needs
   R-READ.
5. *`inputs.json`* sits in a lab-only folder (`trials/<id>/`, mode 0700). Only the trial
   container mounts it, read-only, as a single file. Nothing agent-controlled can write it
   between `serve` writing it and the job reading it. No gap here.

**M3 (F6 not fixed). Full-evaluation runs still leak through side channels; `H-` gaps reveal
planted runs.**

- **Where.** Spec L69 (one `H-` sequence for every hidden-server run), L763 (the nominator
  sees run ids and "whether each run is still in flight"), L764 (planted runs: "their
  existence is not shown"), L589 (full evaluations are charged to the problem pool, which
  `lab_state` shows, L1081), L818 (failed seeds are rerun as new runs), L962 (leaderboard
  shows `not_judged`).
- **Channels.** Agent code in a `full_eval` run reads `/cases` by design (Plan L238), and
  it can encode what it reads in any of these:
  1. *Finish time.* It sleeps for a data-dependent time, and the nominator polls "in
     flight".
  2. *Charge.* Elapsed time in `sacct` changes the pool used, which `lab_state` shows. No
     rounding of shown budgets is specified.
  3. *Deliberate failures.* Each failed seed creates a new, visible rerun id, about 1 bit
     per seed (20 seeds per candidate). Two failures give `not_judged`, which is visible.
  4. *The rounded score* (accepted by the plan).
- **Size of the leak.** *My estimate, not measured:* tens of bits per candidate beyond the
  rounded score, with up to 10 candidates per problem. That is enough to leak hidden
  parameter values at low precision.
- **Planted runs.** They take `H-` ids from the same sequence. A student who sees `H-000040`
  and then `H-000047` for two of its own nominations learns that 6 other hidden runs
  happened. Other students' full evaluations are visible on the leaderboard, so the
  remainder are planted runs. This contradicts L764.
- **Not a leak.** `not_found` uses the same text for unknown and un-nominated ids, so it
  leaks nothing by itself. Agent containers mount no Slurm client and have no munge key,
  so `squeue`/`sacct` from containers is not a channel. *Conjecture:* not measured.
  Concurrent jobs on a shared node could form a covert channel. *Conjecture:* bandwidth
  small.
- **Proposed change.**
  - Give planted runs their own prefix, or random ids, never shown.
  - R-VIEW shows the nominator only "under evaluation" or "decided", with no run ids, no
    per-run status and no rerun ids.
  - Release the verdict no earlier than the reserved walltime after nomination.
  - Every agent-visible counter charges hidden runs at their reserved size. The true
    `sacct` charge stays lab-side.
  - Show `not_judged` without a reason.

**M4 (F5 not fixed). The job script runs outside the container in the agent's checkout, and
override values can carry `_target_`.**

- **Where.** Spec L859 (script), L861 (launcher), L1030-1037 (gate 2).
- **Evidence.**
  - The wrapper runs `cd "{worktree_dir}"` and then `bash "{remote_job_dir}/script.sh"`
    (`executors/slurm.py:713-750`), outside any container, as the owner.
  - The spec's script uses "Python from the site file's `job_python`" (L859).
  - Hydra override values may be dictionaries, for example `model.sub={_target_: ...}`.
    Gate 2 checks keys, and the key `model.sub` matches `model.*`.
- **Failure.**
  - Any `job_python -c` or `-m` call in `script.sh` puts the working folder on `sys.path`.
    A `json.py` committed at the repository root then runs as the owner on the compute
    node, outside the container. Programs run by script path, such as podman-hpc, are not
    affected.
  - A dictionary value names a class that no committed config names, which bypasses the
    "configuration that names a class must be committed" rule (L1036). This is a
    review-bypass problem, not a host one, because the value only reaches code inside the
    container.
- **Shell.** No shell runs between `wrapper.sh` and the container entry other than
  the_lab.api's `bash` for `wrapper.sh` and `script.sh`, and those hold only lab values.
  The wrapper's `export {k}={v!r}` (`executors/slurm.py:514-516`) uses Python `repr`, which
  is not shell-safe quoting. It is safe only because no `env_vars` value comes from an
  agent; WP4 should keep it that way.
- **Proposed change.**
  - Make `script.sh` start with `cd <trial folder>` and run every host Python with `-I`.
  - Refuse override values that parse to a dictionary or list containing a `_target_` key
    at any depth.
  - Drop the launcher's "checks it again against the template" (L861). The container has
    no template to check against, so the check only repeats gate 2.

**M5 (new). Peer branches in the mirror run as the peer that executes them.**

- **Where.** Spec L114, L1086, L225-234.
- **Failure.** Gate 3.4 refuses only Claude Code configuration paths. Agent A's branch can
  hold a `conftest.py`, a `sitecustomize.py`, a `Makefile` target or a training script.
  Agent B fetches it from `/lab/mirror.git` and runs it, for example with `pytest` or to
  reproduce a result. The code then runs in B's container with B's proxy socket and token
  in its environment, so it can submit trials charged to B, post findings, and send
  messages as B. The proxy cannot tell this apart, because the socket names B.
- **Proposed change.** Decide and state the rule. The cheapest is: agents read peers'
  branches only with `git show` and `git diff` and never run them outside a trial. Write
  this into the role pack and into S19's attacks. The stricter option is to run peer code
  only as a trial. Either way, list it in Section 1.4's three layers.

**M6 (new). The push to `mirror.git` has no stated refspec, and the fetch refspec is not
forced.**

- **Where.** Spec L1048, L1053.
- **Failure.**
  - `fetch ... <ref>:refs/lab/incoming/<agent id>` has no `+`, so an agent that rebases or
    amends gets a non-fast-forward refusal. That refusal is `fetch_refused`, a security
    event, and pings the owner. Rebasing is routine, so false alarms follow.
  - Gate 3.5 says "push to `mirror.git`" without naming source and destination refs. A
    mirror-style push would also publish `refs/lab/incoming/*` of commits that gate 3.4
    *refused*, and the_lab.api's `agent_init_*` branches.
  - WP4's `fetch_agent_branch` already uses `+refs/heads/<branch>:refs/agents/<agent>/<name>`,
    so the spec and code disagree on the ref name.
  - Who writes `pending` (L114) is not said.
- **Proposed change.**
  - Fetch with `+` and WP4's ref name.
  - Push exactly
    `+refs/lab/incoming/<agent>:refs/heads/<approach branch>` after gate 3.4 passes.
  - Say who writes `pending`, or drop it.

**M7 (new, conditional on S11). A read-write socket-folder mount lets an agent fill
node-local `/tmp`.**

- **Where.** Spec L163 ("else rw").
- **Failure.** `<sockets>` is on the login node's tmpfs, which uses memory. A rw mount lets
  an agent write gigabytes there, against `login.memory_gib` 30.
- **Evidence (my reasoning, not measured).** On Linux, `connect()` to a Unix socket checks
  write permission on the socket inode, and the read-only check in `sb_permission` covers
  only regular files, folders and links. A read-only mount is therefore likely to work.
- **Proposed change.** If S11 needs rw, mount the socket file itself rather than its
  folder.

### Low

- **L1 (over-building).**
  - *Two fetch designs.* The spec's container and WP4's host-side `fetch_agent_branch`
    cover the same task. Pick one; H1's bundle uses both.
  - *Two settlements of `submit_unknown`* (H3).
  - *Two R-READ paths* (M1).
  - *The launcher's second check* (M4).
  - *Fields duplicated in `resume.json`.* `clone`, `home` and `container` (L719-722) can be
    derived from the agent id and the layout, so they are duplicate state.
    `last_submitted_trial` duplicates the run records.
  - *The `branch` argument of `submit_trial`* (L958). It must equal a value the lab
    derives (gate 3.1), so it is an input that can only be wrong. Drop it.
- **L2.** "Scorer and fetch containers ... one at a time" (L86) does not say whether the
  limit is shared. If it is, a 10-minute scorer run blocks every `submit_trial`.
- **L3.** Gate 3.4's fixed list writes `.the_lab/` with a slash. It must also catch a
  *file or link* named `.the_lab`. the_lab.api replaces such a link before staging
  (`executors/slurm.py:440-446`), so this is defence in depth.

## Status of the first review's findings in focus

| Finding | Status after revision 1 |
| --- | --- |
| F1 | Rule added; implementation gaps and coverage gaps (M1, M2); the fetch fix opened H1 |
| F5 | Shell removed from the agent-string path; working folder and dictionary values remain (M4) |
| F6 | Mounts fixed; side channels and `H-` gaps remain (M3) |
| F7 | Main contradictions fixed; settlement, reconciliation, cancel and pair cases remain (H3, H4) |
| F10 | One enforcer named, but its arithmetic is wrong and it does not match WP4 (H2) |

## Confidence

- **Sure (read or measured):**
  - the_lab.api code cited above: preamble staging, wrapper `cd` into the worktree,
    `export {v!r}`, `link_results` skipping `worktree`;
  - WP4's Patch 3 and Patch 4 wording and `git_fetch.py` as they stand in the worktree
    today (uncommitted, so they may change);
  - Python 3.12 has no `openat2`, glibc 2.38 has no wrapper, `dir_fd` is ignored for
    absolute names, `O_NONBLOCK` opens a FIFO at once, `O_PATH` exists;
  - the login node's system git config enables git-lfs with `required=true`;
  - the bucket arithmetic in H2.
- **Fairly sure, from general Linux and git knowledge, not tested here:**
  - a thread blocked in a filesystem read cannot be cancelled, and the default executor
    is joined at exit;
  - repository-local config keys such as `gpg.program` with `log.showSignature` make
    host git run a program;
  - `connect()` through a read-only bind mount works.
- **Unsure or conjecture:**
  - whether any current git has a code-execution bug when fetching from a crafted local
    repository (H1 assumes one may exist; I know of none after 2.45.1 and the 2.39.4
    backports, and the agent image's git version is not pinned in the spec);
  - git-lfs's `.lfsconfig` safe list;
  - the leak bandwidth in M3;
  - whether Slurm can accept a job whose `sbatch` timed out and miss it in the next
    `squeue` (H3);
  - where WP4 will place the token wait.

## Connections

- H1 is the usual rule for sandboxes that hand results back: the sandbox should return
  inert data (a bundle) to a trusted importer, not write into trusted state. The same
  pattern appears in build systems that fetch untrusted sources into a scratch store and
  import by content hash.
- M3 is the covert-channel problem of multilevel security. Bandwidth falls only when every
  observable (timing, resource use, error state) is quantized, as rounding to `delta`
  already does for the score (Dwork et al., 2015, *Science* 349, 636-638, "The reusable
  holdout", which the spec cites for the same reason).
- H2's correction (a sliding-window log instead of a bucket) is the standard way to
  enforce "at most N in any window" exactly. A token bucket enforces a long-run rate
  plus a burst allowance.
