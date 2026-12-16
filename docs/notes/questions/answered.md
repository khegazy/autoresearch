

## Q-CHARGE-1. Who pays when a job ends and a trial has no `exit` record?

- **Asked by:** the adversarial check of 15 Dec 2026 (`research/2026-12-15_adversarial_check.md`,
  Section 6, Q1).
- **Why it is asked:** today a trial that started but left no `exit` record when its job ended
  (`no_exit`) is charged to the student (spec Section 4). The trial's own code cannot remove or
  block that record: the supervisor that writes it runs outside the container. In practice a
  missing record means the job was preempted, cancelled by an administrator, failed to boot, or the
  lab's supervisor failed.
- **Options:** (a) keep charging the student. (b) Treat `no_exit` as a lab fault: retried once and
  not charged. (c) Split by Slurm's end state: a lab fault for `PREEMPTED`, `BOOT_FAIL` and a
  cancel by an administrator; the student's otherwise.
- **Trade-offs:** (a) is the simplest, and the student pays for faults that are not theirs. (b)
  is fair if a trial really cannot cause it (reasoning, not proven). (c) is the most precise and
  needs the most code.
- **Recommendation:** (b).
- **Meanwhile:** the rule stays (a). One case is already fixed regardless: a step the lab could not
  start is recorded as a lab fault and not charged.
- **Decided by the lead agent, 16 Dec 2026**, on your instruction of 16 Dec 2026 (verbatim): "Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me." Answer: a variant of (c), from research (16 Dec 2026). A trial's own code can cause a missing `exit` record in
  one way: by filling the scratch disk quota with a file it deletes but keeps open
  (`issues/trial_disk_use_outside_names.md`), which makes the supervisor's write fail; that job still ends
  `COMPLETED`. It cannot end its step through memory (Slurm kills the processes but keeps the step,
  https://slurm.schedmd.com/cgroup.conf.html, ConstrainRAMSpace; measured, `perlmutter.qmd` Section 6), nor
  through processes, signals or the record path (walls measured, same section). So (b) would give that trial
  free reruns. **Rule:** a trial with no `exit` record whose job ended `CANCELLED*`, `FAILED`, `PREEMPTED`,
  `BOOT_FAIL` or `DEADLINE` is a lab fault (retried once, not charged): states a trial cannot produce, since the
  job script ends `exit 0` and the lab's own cancels are settled earlier (`submission.py`, `cancel_unpaired`).
  `COMPLETED`, `OUT_OF_MEMORY` and any other state stay `no_exit`, charged to the student. `TIMEOUT` and
  `NODE_FAIL` keep their labels. Job states: https://slurm.schedmd.com/sacct.html#SECTION_JOB-STATE-CODES.
  To build: the label in `Submission.settle_experiment` and `LAB_FAULTS`, with tests and the spec's Section 4.

## Q-UI-16. May a change of the private repository split an experiment's configurations?

- **Asked by:** the adversarial review of the console pages, 16 Dec 2026.
- **Why:** Revision 1 (R5) makes the evaluator's version part of a configuration's key, so that means of different evaluator versions are never mixed. The key holds the private repository's commit as of the lab's start. When that commit changes between starts (for example after a change of the stand-in's test settings), the same settings show as two configurations on the experiment pages. That tells the stand-in, which reads these pages, that the private repository changed.
- **Options, with the recommendation marked:** (a) Keep it: correctness of the means first; the stand-in learns only that something private changed, not what. (b) Key on the evaluator's own files only (their content hash), so that a change elsewhere in the private repository does not split. **Recommended:** it keeps the means correct and splits only when scoring really changed; it needs a hash of the evaluator files at start.
- **Meanwhile:** (a) is what is built; (b) is not started until you answer.
- **Decided by the lead agent, 16 Dec 2026**, on your instruction of 16 Dec 2026 (verbatim): "Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me." Answer: a variant of (b), from research (16 Dec 2026). The console groups only visible trials, and those are
  scored by the working evaluator (`project.working_evaluator.commit`), never by the private evaluator, so a
  hash of the private evaluator's files would key on the wrong thing. What decides a visible score is the
  working evaluator's commit, the case set, and the trial template in `lab.yaml` (entry, image, seed and step
  keys, outputs, data paths, workdir, evaluator path). **Rule:** the configuration key holds those, with a
  SHA-256 of the template stored in each run record, instead of the private repository's commits; old records
  fall back to the `lab.yaml` commit. The research also found that agents can already see the private
  repository's commit (in `get_trial`'s run record and in each `config_reload` entry of the decision log), so
  the split revealed nothing new; that is recorded in `issues/console_review_leftovers.md`.
