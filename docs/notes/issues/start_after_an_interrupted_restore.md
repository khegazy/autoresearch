---
kind: issue
area: backup
status: open
opened: 2026-12-13
---

# `start` does not refuse a lab whose last restore was interrupted

Found by the WP12 review (`research/2026-12-13_review_wp12.md`, M3). Reasoned, not run.

`autoresearch restore` writes `backups/lost/<UTC time>/record.json` with `completed: false`
before it changes anything, moves every changed and new live file aside, copies the backup's
files in, and rewrites the record with `completed: true` (`backup.restore`, steps 3 to 6). If
the process dies between the moves and the end of the copies (a killed shell, a node restart,
a full home quota), the live trees hold neither the old state nor the backup's: some files
are in `lost/`, and the backup's are not all back. The record says so, and running the same
restore again finishes the job (tested).

Nothing makes the owner run it again. `autoresearch start` does not look at `backups/lost/`,
so a lab can be started on half a restore: the_lab.api would read a store with experiments
missing, and the cold start would reconcile against a `state/` that never existed.

Options:

1. `start` refuses while the newest `backups/lost/*/record.json` has `completed: false`, and
   names the restore command that finishes it (about six lines in `start`, one test).
2. Leave it to the owner, who saw the restore fail.

Recommendation: option 1, together with open question 5 of `design/backup.qmd` (package 10's
cold start reporting a restore), because both read the same record.

**Ruling of the lead agent (13 Dec 2026):** option 1, built by package 9c (which owns
`start`), together with the cold-start event of `design/backup.qmd` question 5 (WP10 part 2).
