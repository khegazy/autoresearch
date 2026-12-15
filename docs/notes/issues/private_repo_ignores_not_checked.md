---
kind: issue
area: configuration
status: open
opened: 2026-12-13
---

# Nothing checks that the private repository ignores `backups/`, `state/` and `secrets/`

Spec Section 1.2 says these folders of `<pa>/private/<lab>/` are git-ignored. No code creates
or checks the private repository's `.gitignore` (review of WP12,
`docs/notes/research/2026-12-13_review_wp12.md`). Backups hold proxy tokens and the servers'
`.the_lab/env` credentials, so a `git add -A` in the private repository could commit secrets.

**Fix (ruling of the lead agent, 13 Dec 2026):** the configuration package's clean-repository
check runs `git check-ignore` on `backups/`, `state/`, `secrets/` and `login_node.txt`
(written by `start`, C-55) at cold start and refuses
to start if any of them is not ignored, with a test for each folder.
