---
kind: issue
area: trials
status: open
opened: 2026-12-15
---

# A trial can hold scratch space that its `out/` folder does not show

Found by the adversarial review of Track A (`tests/test_trial_adversarial_review.py`). The
trial supervisor (`trial.run_step`) measures `out/` with `trial.tree_usage`, which walks the
names in the folder and adds up what each regular file holds. Two ways of using disk space
do not show in such a walk, so the limit `outputs.max_bytes` does not stop them.

1. **A file that was unlinked but is still open.** A trial opens a file in `out/`, writes to
   it, removes its name and keeps writing. The blocks stay in use for as long as the file is
   open, but no name leads to them, so `out/` looks empty. The test
   `test_space_held_by_an_unlinked_open_file_in_out_counts_against_max_bytes` pins this and is
   marked `xfail(strict=True)`: when a fix makes it pass, pytest reports an unexpected pass
   and the mark must be removed.
2. **Writing between two checks.** The supervisor measures every 30 seconds. A trial can
   write a large file and delete it again inside one interval, or write faster than the
   limit can be enforced, so the quota can be exceeded for up to one interval before the
   next check. The trial's own files never show at all if it deletes them before the check.

The loss is scratch quota, not the lab's records: a trial that fills the quota can make
later writes of other jobs fail until the trial ends or the job's walltime is reached.

Options, none built.

- **Scan `/proc/<pid>/fd` of the job's processes.** A link in `/proc/<pid>/fd` to a file whose
  target ends in ` (deleted)` and lies below `out/` is a file of case 1. The supervisor can
  add its size (`os.fstat` on the descriptor) to the total at each check. This needs the
  trial's processes to be visible from the supervisor (the container runs in a user
  namespace, so it must be checked on the site that `/proc/<pid>/fd` is readable), and it
  does nothing for case 2.
- **Lustre project quotas.** A quota on the project id of the trial's folder counts every
  block however it is held, and stops the write itself (the trial gets an error, with no
  interval to wait). Setting a project id and its limit needs an administrator, and it is
  not known whether the site offers project quotas on this file system.
- **Watch the user's quota usage.** The supervisor (or the lab manager) reads the user's
  usage on the scratch file system (for Lustre, `lfs quota`) at each check and stops the
  newest trials when it passes a share. It sees both cases, but it cannot tell which trial
  caused the growth, and it measures all of the user's files, not only the trials'.

Recommendation (not tested): scan `/proc/<pid>/fd` first if the site allows it, because it
needs no administrator; ask for project quotas for the long term.
