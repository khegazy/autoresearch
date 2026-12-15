---
kind: issue
area: submission
status: open
opened: 2026-12-15
---

# A step's `srun --mem` in a job of part of a node, and a step `srun` cannot create

Found by the adversarial review of the `srun --mem` change (15 Dec 2026).

1. **Shared QOS.** `Submission.launch` gives each trial `node_memory_gib x 1024 x f // n` MiB, with
   `f < 1` for a job in the shared QOS. The job script the patched the_lab.api writes asks only for
   `--ntasks=1` and `--gres=gpu:n`, with no `--mem` and no CPU count. If Slurm gives such a job only
   its default memory per CPU, a step's `--mem` exceeds the job's memory. Nothing is measured: the
   whole-node case is (`docs/sites/perlmutter.qmd` Section 6). Fix options: write the job's memory
   explicitly (the patched executor has a `mem` key), or measure the shared QOS first (plan
   `phase1_completion.md`, job J4). Until then, keep the shared QOS off in a lab's site file.
2. **`srun` failing to create the step is still charged to the student.** A step that cannot be
   started by the supervisor (an exception, a missing `srun`, a job script of an older version) is
   now a lab fault (`exit` with `lab_fault`, settled as `node_fault`). When `srun` itself cannot
   create the step (memory not available), it prints `srun: error: ...` and returns a nonzero code,
   which settles as `nonzero_exit`. Its text is not used: it arrives in the same pipe as the trial's
   output, so a trial could print `srun: error: Unable to create step` and gain a free retry. Signals
   a trial cannot forge, none measured: `srun --label` puts `<task>: ` before every line of task
   output, so only `srun`'s own lines would start with `srun:` (needs a site check, and changes
   every log line); or the step's record in Slurm accounting (`sacct`), which exists only if the step
   started. Until one is measured, this case stays charged to the student.
