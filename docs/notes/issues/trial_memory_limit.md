---
kind: issue
area: trials
status: open; decided (Q-ENV-6 (a)), not built
opened: 2026-12-14
---

# Trials have no memory limit of their own

Several trials share one GPU node's job, and `TRIAL_LIMITS` in `autoresearch/trial.py` sets
no `--memory`, so one trial that allocates without bound can make the kernel kill its
siblings. The owner chose Q-ENV-6 (a) on 14 Dec 2026: each trial container gets `--memory`
equal to the job's memory divided by the number of trials in it.

**To build:** pass the per-trial share to the trial launcher (the job knows its memory and
its trial count), add the flag next to `--pids-limit`, and test that the flag is present
and equals the share. Its memory-backed `/tmp` (8 GiB at most) counts against the same
limit, so a share below about 10 GiB needs a smaller `/tmp`. The S17 packing test then
checks on a GPU node that a trial exceeding its share is killed alone. Not yet measured:
how podman-hpc's memory limit interacts with Slurm's on compute nodes.
