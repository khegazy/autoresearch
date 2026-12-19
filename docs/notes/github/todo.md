---
kind: todo
area: github
status: open
opened: 2026-12-13
---

# What the owner needs to do on GitHub

The agents keep this file current: they update it whenever they open a pull request or
need a repository action that only the owner can take. Done items are deleted. Last
updated 2026-12-18.

## Pull requests

#1 to #36 were merged by 18 Dec 2026. Open:

1. **#37**: the "Using the lab" pages rebuilt as step-by-step instructions for colleagues, with a collapsed box of
   exact commands in each step, and example `lab.yaml` and site files (D-087). Ready to merge once CI is green.
2. **#38** (stacked on #37): two faults of the live test lab. A job's walltime follows the commit's own run time, so a
   slower challenger's hidden job no longer times out (D-088); an idle agent is woken by its transcript's newest entry,
   not the file's time (D-089). Merge after #37.
3. **#39** (stacked on #38): the faults of the one-day run in auto mode (S9) and of the live trials after it (D-090 to
   D-096): a `not_judged` commit may be nominated once more, the stand-in is woken by its pings, the postdoc may answer in
   a closed request and hears of a stuck student, and less noise reaches the professor. Merge after #38.

When there are several, they are stacked: each branch starts from the previous one, so merge
them in the order listed, check that each says "wants to merge ... into `main`" before you
merge it, use "Create a merge commit", and click "Delete branch" afterwards.

## Repository settings

None: Pages publishes from Actions and `main` is protected (checked 15 Dec 2026).

## Outside the repository

- **Home space.** `myquota` showed 79% used on 16 Dec 2026, after you freed 7 GiB (it was 95% on 14 Dec).
  Each lab's private repository and Claude Code's own files live on home, so keep a few GiB of headroom.

- **Move the test lab's backups to CFS (Q-ENV-7).** Backups now go to scratch (`<sa>/backups/test-lab`, mode 700),
  which is purged. Someone with rights on the group's CFS project folder must make `<CFS project folder>/<your user name>`
  once; then set `paths.backup_dir` in `lab.yaml` to `<CFS project folder>/<your user name>/<lab>-backups` and restart
  the lab. `autoresearch start` creates the last folder with mode 700 and refuses a folder that others can open.

- **Set the hidden cases yourself before the graduation run (Q-TEST-1).** The build set the test lab's hidden cases
  by a rule for Phase 1, so that the lab is not judged by a test its builder chose. Replace them with your own
  (about 10 minutes): the format is in `docs/user/setup.qmd`, step 9.

- **Slack webhook for the test lab (Q-PLAN-5, item 3).** Make a Slack incoming webhook and save its address in
  `<pa>/private/test-lab/secrets/slack_webhook` (mode 600, folder mode 700). Then set `pings.slack: true` and the
  owner's audience to `{normal: [slack], urgent: [slack, email]}` in `lab.yaml`, and commit. Until then `slack` is
  `false`: urgent pings go by email and normal ones are not sent. `mail.owner` in the site file already holds your
  address.

- **Weights & Biases upload (Q-UI-4, D-072); optional, off until you set it.** The steps are in `docs/user/setup.qmd`,
  step 14. An optional check against a throwaway project: `AUTORESEARCH_WANDB_KEY_FILE=<key file>
  AUTORESEARCH_WANDB_ENTITY=<E> AUTORESEARCH_WANDB_PROJECT=<throwaway> uv run pytest -m site tests/site/test_wandb_site.py -s`
  (not yet run by anyone).

- **Renew the agents' Claude token each year.** `claude setup-token` makes one that lasts a year, and nothing in the
  lab warns you (no code reads a `claude_token` key, and the `claude_token.expiring` ping is never sent). The test
  lab's token was made on 17 Dec 2026, so renew it before 17 Dec 2027 (`docs/user/setup.qmd`, step 4).

- **Answer the open questions** in `docs/notes/questions/open.md` that need you. The build decides the others and
  records each answer in `answered.md`.
