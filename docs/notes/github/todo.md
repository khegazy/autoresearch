---
kind: todo
area: github
status: open
opened: 2026-12-13
---

# What the owner needs to do on GitHub

The agents keep this file current: they update it whenever they open a pull request or
need a repository action that only the owner can take. Done items are deleted. Last
updated 2026-12-19.

## Pull requests

#1 to #38 were merged by 19 Dec 2026. Open:

1. **#39**: the faults of the one-day run in auto mode (S9) and of the live trials after it (D-090 to D-118): a
   `not_judged` commit may be nominated once more, the stand-in is woken by its pings, the postdoc may answer in a closed
   request and hears of a stuck student, less noise reaches the professor, a compaction while idle no longer stops the
   lab from waking an agent, a replaced student's share can no longer be raised, the postdoc sees each share beside what was spent, and an idle lab or student is reported (Q-FLOW-3,
   your rule). Also: a trial waiting for the scorer counts as in flight (D-102), agent-written times are checked so an
   agent cannot switch off the usage pause or the idle pings (D-103, found by an adversarial hunt), an agent is nudged at
   most every 5 minutes rather than 15 (D-104), a reply in a request reaches the other side with its text and a student is
   told no person reads its terminal (D-105), a lab tool refused by Claude Code's safety check goes to the
   postdoc (D-106) and, as you answered Q-PERM-1, is also told to the professor (D-108), the postdoc is told what a stuck
   student last said (D-107), the postdoc can hold a student, and a hold not released in two hours goes to the
   professor (D-109), the postdoc sees the students waiting for a share (D-110), a revised approach note replaces
   the objected one and keeps its objection (D-111), an agent whose lab tools did not start is started again
   (D-112), a student waiting for its candidate's verdict is not reported idle (D-113), `start` survives tmux's
   server exiting under it (D-114), a student just woken is not reported idle (D-115), the lab no longer leaves an image mount behind each container it ends, which had slowed the lab's login node for days (D-117; D-116 was built and reverted), and the site tests are up to date (D-118) with the code and pass on Perlmutter. Ready to merge once CI is green.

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
