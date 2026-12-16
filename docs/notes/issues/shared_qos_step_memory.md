---
kind: issue
area: submission
status: open
opened: 2026-12-15
---

# A step's `srun --mem` in a job of part of a node, and step failures charged to the trial

Found by the adversarial review of the `srun --mem` change (15 Dec 2026).

1. **Shared QOS.** `Submission.launch` gives each trial `node_memory_gib x 1024 x f // n` MiB, with
   `f < 1` for a job in the shared QOS. The job script the patched the_lab.api writes asks only for
   `--ntasks=1` and `--gres=gpu:n`, with no `--mem` and no CPU count. If Slurm gives such a job only
   its default memory per CPU, a step's `--mem` exceeds the job's memory. Nothing is measured: the
   whole-node case is (`docs/sites/perlmutter.qmd` Section 6). Fix options: write the job's memory
   explicitly (the patched executor has a `mem` key), or measure the shared QOS first (plan
   `phase1_completion.md`, job J4). Until then, keep the shared QOS off in a lab's site file.
2. **Classification.** When `srun` cannot create a step (memory not available), `run_step` records a
   nonzero exit and submission settles it as `nonzero_exit`, the trial's fault, so the student is
   charged. A step-creation failure should be a lab fault. `srun` prints the reason on stderr
   (`srun: error: ...`), which the supervisor keeps in `stderr.log`.
3. **Jobs queued before an upgrade** of `trial.py step`'s arguments exit with the usage message and
   no `exit` file; they settle as `no_exit`, also charged to the student.
