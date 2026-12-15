---
kind: todo
area: github
status: open
opened: 2026-12-13
---

# What the owner needs to do on GitHub

The agents keep this file current: they update it whenever they open a pull request or
need a repository action that only the owner can take. Done items are deleted. Last
updated 2026-12-14.

## Pull requests

None open: #1 to #20 were merged on 14 Dec 2026. New ones are listed here.

When there are several, they are stacked: each branch starts from the previous one, so merge
them in the order listed, check that each says "wants to merge ... into `main`" before you
merge it, use "Create a merge commit", and click "Delete branch" afterwards.

## Repository settings

1. **Turn on GitHub Pages from Actions.** Go to Settings, then Pages, then set Source to
   "GitHub Actions". Until then the docs site builds on every pull request but is not
   published when you merge into `main`. (Left over from Q-GH-1; the license part is answered.)

2. **Protect `main`.** Settings, then Branches (or Rules), then add a rule for `main` that
   requires a pull request and the CI checks (Lint, Tests on Python 3.12 and 3.13,
   docs build). The setup checklist (Step A3) asks for this before any agent starts.
   (Q-PLAN-5, item 2.)

## Outside the repository

- **Home is 95% full.** `myquota` showed 38.1 of 40.0 GiB (95.2%) on 14 Dec 2026. Backups no
  longer go to home (`paths.backup_dir`, D-058), but each lab's private repository and Claude
  Code's own files do, so a few GiB of headroom would help.

- **Q-SEC-1, the agents' Claude account.** You will create a separate account and provide
  its keys (your answer of 14 Dec 2026). Until then S12, S13 and the short S2 wait, and so does
  the Phase 1 run with S2 for one hour and S9 for one day (Q-PLAN-5; S5 is folded into your
  first week of use, Q-PLAN-15). The token goes in
  `projects/autoresearch/private/secrets/claude_token` with mode 600, in a folder with mode
  700 (outside this repository, never committed), as in Q-SEC-1's step 2.

- **Backup folder (Q-ENV-7).** Each lab's `lab.yaml` must name its backup folder, for example
  `paths.backup_dir: <CFS project folder>/khegazy/<project>/backups`. `autoresearch start`
  creates it with mode 700 if it is missing (its parent folders must exist; once,
  `mkdir -p <CFS project folder>/khegazy`), and refuses a folder anyone else can open.

- **Pings (Q-PLAN-5, item 3).** Phase 1 sends pings to Slack and email. Put the Slack
  webhook in `projects/autoresearch/private/<lab>/secrets/slack_webhook` (mode 600), and
  your email address in the site file's `mail.owner`, before the test lab starts.
