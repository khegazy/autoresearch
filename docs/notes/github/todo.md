---
kind: todo
area: github
status: open
opened: 2026-12-13
---

# What the owner needs to do on GitHub

The agents keep this file current: they update it whenever they open a pull request or
need a repository action that only the owner can take. Done items are deleted. Last
updated 2026-12-16.

## Pull requests

#1 to #25 were merged by 16 Dec 2026. Open:

1. **#26**: Phase 1, round 1 (D-066): candidates and the hidden evaluation, the console, the
   `serve` wiring, the role files and the test lab's runbook, each with its adversarial
   review. Merge it first.
2. **#27**: Phase 1, round 2 (D-067): sessions part 2, the wall proofs, the repaired candidate
   site test, the dress rehearsal and the six lab bugs it found (D-069), and the fix of the CI
   failures of tests that start a real `serve`. Stacked on #26: merge #26 first.
3. **#28**: the docs pages "How research flows" (seven charts) and one page per role on the limits
   that stop cheating. Docs only. Stacked on #27: merge #27 first.
4. **#29**: the console pages (research dashboard, students, experiments with per-seed statistics,
   trials, meetings, timeline) and the summary rule (D-068, D-070). Stacked on #28: merge #28 first.

When there are several, they are stacked: each branch starts from the previous one, so merge
them in the order listed, check that each says "wants to merge ... into `main`" before you
merge it, use "Create a merge commit", and click "Delete branch" afterwards.

## Repository settings

None: Pages publishes from Actions and `main` is protected (checked 15 Dec 2026).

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

- **Weights & Biases upload (Q-UI-4, D-072); optional, off until you do these.** The lab uploads its own numbers of
  finished visible trials to one W&B project.
  1. Choose a W&B entity (your user or a team) and make a **private** project in it. Agents are never told either name.
  2. Make a key, preferably of a team-scoped service account in a team that holds only this project (W&B documents team
     scope and restricted projects, not a single-project key: Q-UI-17), and save it as
     `projects/autoresearch/private/<lab>/secrets/wandb_key` with mode 600 (`chmod 600`), never committed.
  3. Add to the lab's `lab.yaml`: `wandb: {entity: <E>, project: <P>, key_file: secrets/wandb_key, every_minutes: 60}`.
     The lab refuses to start if the key file is not a regular file of yours with mode 600.
  4. Optional check: a throwaway project, then `AUTORESEARCH_WANDB_KEY_FILE=<key file> AUTORESEARCH_WANDB_ENTITY=<E>
     AUTORESEARCH_WANDB_PROJECT=<throwaway> uv run pytest -m site tests/site/test_wandb_site.py -s` (not yet run by anyone).

- **Pings (Q-PLAN-5, item 3).** Phase 1 sends pings to Slack and email. Put the Slack
  webhook in `projects/autoresearch/private/<lab>/secrets/slack_webhook` (mode 600), and
  your email address in the site file's `mail.owner`, before the test lab starts.
