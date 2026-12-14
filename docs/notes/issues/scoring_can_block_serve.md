---
kind: issue
area: scorer
status: open
opened: 2026-12-13
---

# Scoring can block `serve` on a stalled filesystem or a hung podman-hpc

Found by the review of WP8 (`docs/notes/research/2026-12-13_review_wp8.md`, finding F10).
Reasoned, not measured.

`scoring.score_trial` runs in the calling process. Two of its steps have no bound on how
long they take:

1. **The result check.** `scorer.validate_result` reads `trials/<id>/score/result/` (on
   scratch) with `list_tree` and `read_file` in the caller's own process. Interface
   specification Section 9, R-READ step 6, says `serve` never reads files a container wrote
   itself: a short-lived child with `-I` does the reads and is killed after 30 s, because a
   read stuck on Lustre cannot be interrupted. The design page (`docs/design/scorer.qmd`,
   Section 8) does not list this as a departure.
2. **The kill after a timeout.** `podman-hpc rm --force --time=0 <name>` runs with
   `subprocess.run` and no `timeout`. If podman-hpc hangs (for example on its own lock or a
   stalled image store), so does the caller.

The scorer container itself is bounded (`timeout_s`), and the reads inside it are in the
container's process, so neither problem lets a trial read anything it should not. The
risk is availability: one stuck scoring would stop the whole lab while `serve` waits.

**Proposed fix, when `serve` exists (build order 9):** call `score_trial` from the R-READ
reader child of spec Section 9 step 6 (or a worker process with the same kill-after-timeout
rule), and give the `rm` call a timeout whose expiry is recorded as `failed: lab_io`. Until
`serve` exists there is no caller to block.
