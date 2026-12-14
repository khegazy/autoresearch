---
kind: issue
area: trials
status: open
opened: 2026-12-13
---

# A trial can fill the lab's scratch quota while it runs

Found by the review of WP5 (`docs/notes/research/2026-12-13_review_wp5.md`, finding M1).
Reasoned, not measured.

## The problem

A trial writes to two places on the lab's scratch folder, and neither has a limit while the
trial runs:

1. `trials/<id>/out/`, the container's only writable mount. `outputs.max_bytes` (interface
   specification Sec. 4.1) is checked only after the trial, by the scorer, and then makes the
   trial `invalid`; it does not stop the writing.
2. `trials/<id>/stdout.log` and `stderr.log`, which the job script fills with whatever the
   container prints (podman passes the container's output through; a container limit on
   file size does not apply to it).

Both are on the same per-user scratch quota (bytes and number of files) as the lab's own state
under `<sa>/labs/<lab>/`. Agent code that writes many small files, or prints without end, for
the length of a debug job could exhaust that quota. The lab's durable writes (records,
`started`, `exit`, `inputs.json` of the next trial) would then fail for every agent, not only
for the one that caused it. On an exclusive GPU node the other limits (memory, processes)
only hurt the same batch; this one reaches the whole lab.

## Options

1. **Size limit per file**: `--ulimit fsize=<bytes>` in `TRIAL_LIMITS` bounds each file the
   container writes into `/out`. It bounds neither the number of files nor the logs.
2. **A bounded `out/` file system**: mount a size-limited tmpfs or a loop-mounted image file as
   `/out` and copy the allowed files to scratch after the step (the supervisor would copy only
   `outputs.files`, `train_log.jsonl` and `.hydra/config.yaml`, within `max_bytes`). Bounds
   bytes and files; costs node memory (tmpfs) or setup work (loop device, needs privileges
   podman-hpc may not give).
3. **Watch and kill**: the supervisor, at each 30 s check, sums the size and the file count of
   `out/` and the logs, and kills the container past a limit (as for a cancel). Bounds the
   damage to about 30 s of writing; needs a walk of `out/` every 30 s, which itself must be
   bounded.
4. **Logs through a pipe**: the supervisor reads the step's output through a pipe and keeps
   only the last N bytes (the specification shows agents only the last 50 lines, 8 KiB).

Recommendation (my reasoning): 4 for the logs and 3 for `out/`, both in `run_step`, with the
limits from the template (`max_bytes`) and a file-count limit from R-READ; then a site test
that a trial writing past the limit is killed and its siblings finish.
