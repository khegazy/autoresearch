---
kind: issue
area: submission
status: open
opened: 2026-12-15
---

# A step's `srun --mem` in a job of part of a node, and a step `srun` cannot create

Found by the adversarial review of the `srun --mem` change (15 Dec 2026).

1. **Shared QOS: measured, closed (S5, 16 Dec 2026).** A job of 2 trials gets half the node's memory (112.25 GiB)
   although its script asks for none, and both 56 GiB steps start (`docs/sites/perlmutter.qmd`, Section 15). The
   shared QOS can be turned back on in a lab's site file (Q-REH-3). What is left: the margin is 256 MiB, so
   `node_memory_gib` must stay at 224.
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
