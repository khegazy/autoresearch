---
kind: todo
area: github
status: open
opened: 2026-12-13
---

# What the owner needs to do on GitHub

The agents keep this file current: they update it whenever they open a pull request or
need a repository action that only the owner can take. Done items are deleted. Last
updated 2026-12-17.

## Pull requests

#1 to #34 were merged by 17 Dec 2026. Open:

1. **#35**: agents are woken when there is news for them (the postdoc for its students' requests, a student for the
   postdoc's answer; D-078); an unsupported model is refused at start-up (S9); the S2 and S9 site tests; a command
   just after `start` waits for the lab manager; two rehearsal fixes; the faults the first live run of the test lab
   found (D-080 to D-085). Ready to merge once CI is green.
2. **#36** (stacked on #35): the postdoc's notes record the professor's own words when it says an idea came from
   the professor, and those words are shown in the console and the digest (D-086). Merge after #35.

When there are several, they are stacked: each branch starts from the previous one, so merge
them in the order listed, check that each says "wants to merge ... into `main`" before you
merge it, use "Create a merge commit", and click "Delete branch" afterwards.

## Repository settings

None: Pages publishes from Actions and `main` is protected (checked 15 Dec 2026).

## Outside the repository

- **Home is 95% full.** `myquota` showed 38.1 of 40.0 GiB (95.2%) on 14 Dec 2026. Backups no
  longer go to home (`paths.backup_dir`, D-058), but each lab's private repository and Claude
  Code's own files do, so a few GiB of headroom would help.

- **Backup folder (Q-ENV-7).** Each lab's `lab.yaml` must name its backup folder, for example
  `paths.backup_dir: <CFS project folder>/khegazy/<project>/backups`. `autoresearch start`
  creates it with mode 700 if it is missing (its parent folders must exist; once,
  `mkdir -p <CFS project folder>/khegazy`), and refuses a folder anyone else can open.

- **Weights & Biases upload (Q-UI-4, D-072); optional, off until you set it.** The steps are on the page "Your setup steps"
  (`docs/user/setup.qmd`, Section 3). An optional check against a throwaway project: `AUTORESEARCH_WANDB_KEY_FILE=<key file>
  AUTORESEARCH_WANDB_ENTITY=<E> AUTORESEARCH_WANDB_PROJECT=<throwaway> uv run pytest -m site tests/site/test_wandb_site.py -s`
  (not yet run by anyone).

- **Pings (Q-PLAN-5, item 3).** Phase 1 sends pings to Slack and email. Put the Slack
  webhook in `projects/autoresearch/private/<lab>/secrets/slack_webhook` (mode 600), and
  your email address in the site file's `mail.owner`, before the test lab starts.
