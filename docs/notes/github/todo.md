---
kind: todo
area: github
status: open
opened: 2026-12-13
---

# What the owner needs to do on GitHub

The agents keep this file current: they update it whenever they open a pull request or
need a repository action that only the owner can take. Done items are deleted. Last
updated 2026-12-23 (after #50).

## Pull requests

#1 to #50 are merged (#47 went in through #48). Since 23 Dec 2026 the lead agent merges pull requests
itself, with a merge commit, once each has had its adversarial review, its high-severity security
findings are fixed and CI passes; it tells you after each merge. You may still review or merge any
open pull request yourself. No pull request waits for you now.

## Repository settings

None: Pages publishes from Actions and `main` is protected (checked 15 Dec 2026).

## Outside the repository

- **Install `pybtex` and `defusedxml` in the lab's environment.** The library reads BibTeX with `pybtex` and arXiv's
  reply with `defusedxml`; both are in `pyproject.toml`, but the lab's own Python environment needs them installed
  (for example with `uv sync` in the environment the lab manager runs from).

- **Raise `lab.phase` to 2 for the acceptance run, when the lead tells you.** Do not do it before then: from phase 2 the
  lab refuses to load unless every checker role has a model (D-149), and the opening runs of each problem start at once.

- **Run the live GitHub checks of package F (pull requests), once you have saved both tokens.** They need your
  fine-grained token and the merge token, on a real repository: `tests/site/test_pulls_site.py` (its header gives the
  command). It makes and deletes its own throw-away branches and never touches `main`. Also check by hand that `main`
  of that repository is protected against the lab's token.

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

- **Answer the open questions** in `docs/notes/questions/open.md` that need you (none on 23 Dec 2026). The build
  decides the others and records each answer in `answered.md`.
