---
kind: todo
area: github
status: open
opened: 2026-12-13
---

# What the owner needs to do on GitHub

The agents keep this file current: they update it whenever they open a pull request or
need a repository action that only the owner can take. Done items are deleted. Last
updated 2027-01-02.

## Pull requests

#1 to #169 are merged (#47 went in through #48), the last on 2 Jan 2027. Since 23 Dec 2026 the lead agent merges pull requests
itself, with a merge commit, once each has had its adversarial review, its high-severity security
findings are fixed and CI passes; it tells you after each merge. You may still review or merge any
open pull request yourself. No pull request waits for you now.

## Repository settings

None: Pages publishes from Actions and `main` is protected (checked 15 Dec 2026).

## Outside the repository

- **Install `pybtex` and `defusedxml` in the lab's environment.** The library reads BibTeX with `pybtex` and arXiv's
  reply with `defusedxml`; both are in `pyproject.toml`, but the lab's own Python environment needs them installed
  (for example with `uv sync` in the environment the lab manager runs from).

- **Home space.** `myquota` showed 79% used on 16 Dec 2026, after you freed 7 GiB (it was 95% on 14 Dec).
  Each lab's private repository and Claude Code's own files live on home, so keep a few GiB of headroom.

- **Move the test lab's backups to CFS (Q-ENV-7).** Backups now go to scratch (`<sa>/backups/test-lab`, mode 700),
  which is purged. Someone with rights on the group's CFS project folder must make `<CFS project folder>/<your user name>`
  once; then set `paths.backup_dir` in `lab.yaml` to `<CFS project folder>/<your user name>/<lab>-backups` and restart
  the lab. `autoresearch start` creates the last folder with mode 700 and refuses a folder that others can open.

- **Weights & Biases upload (Q-UI-4, D-072); optional, off until you set it.** The steps are in `docs/user/setup.qmd`,
  step 14. An optional check against a throwaway project: `AUTORESEARCH_WANDB_KEY_FILE=<key file>
  AUTORESEARCH_WANDB_ENTITY=<E> AUTORESEARCH_WANDB_PROJECT=<throwaway> uv run pytest -m site tests/site/test_wandb_site.py -s`
  (not yet run by anyone).

- **Renew the agents' Claude token each year.** `claude setup-token` makes one that lasts a year, and nothing in the
  lab warns you (no code reads a `claude_token` key, and the `claude_token.expiring` ping is never sent). The test
  lab's token was made on 17 Dec 2026, so renew it before 17 Dec 2027 (`docs/user/setup.qmd`, step 4).

- **Set up the dead-man's switch (D-160, built in #58); optional, off until you create the file.** Healthchecks.io is your
  choice of 24 Dec 2026: it expects a request from the lab every minute and alerts you when they stop, which no check inside
  `serve` can do when `serve` itself has died. The lab sends nothing until `private/<lab>/secrets/heartbeat_url` exists
  (mode 600, one `https` URL). The steps are in `docs/user/heartbeat_setup.md`.

- **Read the Q-TEST-1 review.** The independent reviewer's notes for you alone are in
  `<pa>/private/owner_review/Q-TEST-1_review.md`. Q-TEST-1 (the test lab's hidden cases, D-161) is closed once you have read them;
  nothing else waits on it.

- **Answer the open questions** in `docs/notes/questions/open.md` that need you. On 2 Jan 2027 one needs you before
  graduation can go on: **Q-GRAD-13**, because check G2 ended at 1 of 3 runs (D-287) and all graduation runs are stopped. It
  asks for the next step, whether to evaluate run 2's held nomination, and which budget the rule means. Q-GRAD-7 and
  Q-GRAD-10 to Q-GRAD-12 came out of the runs and do not hold up work. Q-GRAD-1, Q-GRAD-3 to Q-GRAD-5, Q-GRAD-8, Q-GRAD-9,
  Q-PERM-2, Q-P3-6 and Q-PG-1 to Q-PG-6 each carry a decision the lead made, which you may change. The build decides the others
  and records each answer in `answered.md`.
