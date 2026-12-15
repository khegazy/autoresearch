---
kind: todo
area: github
status: open
opened: 2026-12-13
---

# What the owner needs to do on GitHub

The agents keep this file current: they update it whenever they open a pull request or
need a repository action that only the owner can take. Done items are deleted. Last
updated 2026-12-13.

## Pull requests

Pull requests are stacked: each branch starts from the previous one, so merge them in the
order listed. Every branch contains the whole branch before it, so no merge conflicts.

1. **Check that the pull request merges into `main`.** Only #1 does at first; each later one
   points at the branch before it, and merged as it is it would land in that branch, not in
   `main`. After you merge one, click **"Delete branch"**: GitHub then retargets the next
   pull request to `main`. If it does not, click "Edit" next to the next one's title and set
   its base to `main`. Each should say "wants to merge ... into `main`" before you merge it.
2. **Use "Create a merge commit".** "Rebase and merge" and "Squash and merge" give the commits
   new ids, so the next pull request would show the merged commits again (no conflict, but a
   confusing review).
3. **Merging #2, #7 and #12 is your approval of the interface specification** (Q-SPEC-1).

| PR | Branch | What it holds | Ready to merge? |
| --- | --- | --- | --- |
| [#1](https://github.com/khegazy/autoresearch/pull/1) | `build/00-foundation` | Repository foundation (packaging, ruff, pre-commit, CI, docs site, notes); acceptance rule and its tests; Perlmutter container guide and site tests; development rules | **Yes.** All checks pass (lint, tests on Python 3.12 and 3.13, docs build). |
| [#2](https://github.com/khegazy/autoresearch/pull/2) | `build/02a-interface-spec` | The interface specification (WP2a; WP2b draft) and its adversarial review | **After #1, and after you review it.** Merging is your approval (Q-SPEC-1). Start with its section "Decisions to review first". Reviewed twice; both reviews and their fixes are in it. |
| [#3](https://github.com/khegazy/autoresearch/pull/3) | `build/04-the-lab-api` | The pinned the_lab.api with 14 patches, its install script, the hardened bundle fetch, adapter tests, a CI job; adversarial review; D-023 | **After #2.** All checks pass, including its new the_lab.api job. |
| [#4](https://github.com/khegazy/autoresearch/pull/4) | `build/06-test-problem` | The Poisson test problem, its tests and the plan's measurements; adversarial review; D-024 | **After #3.** All checks pass. |
| [#5](https://github.com/khegazy/autoresearch/pull/5) | `build/07-proxy` | The proxy between agents and the_lab.api, its tests (fake and real server), its adversarial review; D-025 | **After #4.** All checks pass. |
| [#6](https://github.com/khegazy/autoresearch/pull/6) | `build/03b-agent-image` | The agent container image and its launch command, site tests on Perlmutter, its adversarial review (seccomp, read-only image, limits); D-026 | **After #5.** All checks pass. |
| [#7](https://github.com/khegazy/autoresearch/pull/7) | `build/02b-interface-spec` | Interface specification revisions 3 and 4: the WP2b sections (professor's interfaces, records, pings, Phase 1 tools) after two adversarial reviews; build-order package 14; build-effort record | **After #6, and after you review it** (with #2: "Decisions to review first", items 15 onward). |
| [#8](https://github.com/khegazy/autoresearch/pull/8) | `build/05-trial-template` | The trial template (batch script, supervised steps, launcher, trial image), the S14 site test on GPU nodes, packed-vs-alone measurement, its adversarial review (seccomp, kill retry, Hydra values); D-027 | **After #7.** All checks pass. Open questions Q-ENV-5 and Q-ENV-6 do not block it. |
| [#9](https://github.com/khegazy/autoresearch/pull/9) | `build/08-scorer` | The scorer (safe `.npy` reading in a hardened container, score records, re-scoring, lab-launched hidden runs), S15's score part, its adversarial review; D-028 | **After #8.** All checks pass. |
| [#10](https://github.com/khegazy/autoresearch/pull/10) | `build/09a-sessions` | Agent sessions in tmux and containers (start, stop, resume, replace, memory admission, catch-up hook), the lab manager's lock, servers and cold start (`autoresearch start`, `serve`), site tests on a login node, its adversarial review; D-029 | **After #9.** All checks pass. Q-SESS-1 does not block it. |
| [#11](https://github.com/khegazy/autoresearch/pull/11) | `build/10-records` | Typed records with ownership and hashes, notebook commits, the one text renderer (R-SHOW), events, ping delivery and the daily digest as library modules (WP10, part 1); the proxy reports every refusal once under its own rule; its adversarial review; D-030 | **After #10.** All checks pass. Console pages and the role pack come in part 2. |
| [#12](https://github.com/khegazy/autoresearch/pull/12) | `build/02c-spec-rev5` | Interface specification revision 5: the spec brought in line with what packages 3b-1, 5, 8, 9a and 10 built and the lead agent's rulings; its adversarial review; D-031; Q-PING-1; build-effort record | **After #11, and after you review it.** All checks pass. Read "Decisions to review first", items 27 to 34. Q-SESS-1 and Q-PING-1 do not block it. |
| [#13](https://github.com/khegazy/autoresearch/pull/13) | `build/12-backup` | Nightly backup written by `serve`, `autoresearch restore` (whole or one file) and `autoresearch self-check`; Perlmutter file-system notes; its adversarial review; D-032 | **After #12.** All checks pass. Q-BACKUP-1 and Q-ENV-7 do not block it. |
| [#14](https://github.com/khegazy/autoresearch/pull/14) | `build/09b-submission` | Lab tools behind the proxy; `submit_trial` with every Phase 1 gate, budgets, job caps and hash-bound approvals; `cancel_trial`; following and charging jobs; the gate-3 fetch container; its adversarial review; D-033 | **After #13.** All checks pass. Q-BUDGET-1 does not block it. |
| [#15](https://github.com/khegazy/autoresearch/pull/15) | `build/09c-control` | Owner commands (`pause`, `stop`, `resume`, `replace`, `reload`, `status`), the usage pause, the watchdog, `<lab>--<suffix>` names, cgroup-aware free memory, the queue hold in submission; its adversarial review; D-034 | **After #14.** All checks pass. (Its first CI run failed: a parallel `stop` made two threads write the same file through one temporary name; fixed.) Q-CTRL-1 to Q-CTRL-5 do not block it. |
| [#16](https://github.com/khegazy/autoresearch/pull/16) | `build/questions-stat-plan` | Notes, plus the folder rename: Q-STAT-1 explained in full, Q-PLAN-2 redefined from how ScientistTwo uses refinement, your answers to Q-NAME-1 and Q-PLAN-3 (D-035), the folder renamed to `autoresearch/` (D-036), the consistency pass re-checked (Q-PLAN-4 rewritten, D-037, three issues) | **After #15.** All checks pass. No code changes. |
| [#17](https://github.com/khegazy/autoresearch/pull/17) | `build/acceptance-welch` | Your answer to Q-STAT-1: the acceptance rule uses Welch's test at every seed count; the bootstrap, its two settings and its issue removed; the expected-failure tests now check that Welch holds its level; D-038. Also your answers on Q-PLAN-2 recorded: refinement of accepted approaches (3 rounds, 20%), a proposed safety net, four unused settings removed, spec gate 8 split (provisional), D-039 | **After #16.** Q-PLAN-2 still asks you to confirm four details and the safety net; they do not block it. |
| [#18](https://github.com/khegazy/autoresearch/pull/18) | `build/research-flow` | Notes only: `docs/notes/plans/research_flow.md`, how research flows through the lab, in three figures (the lab, one approach, two students over time); Q-PLAN-2 re-asked as Q1 to Q9, labelled in the figures; who works on a problem; problems that depend on each other (Q-PLAN-6 and Q-PLAN-7 answered: spec R5-23 and R5-24, log D-040 and D-041) | **After #17.** No code changes. |
| [#19](https://github.com/khegazy/autoresearch/pull/19) | `build/owner-answers-q-plan-4` | Your answers to Q-PLAN-4 and Q-ENV-4: `start` records the lab's login node in `private/<lab>/login_node.txt` (code and test); `acceptance.seeds` required per lab; spec R5-25, log D-042; C-23 merged into Q-SEC-1 with steps; a new proposal for C-12; the acceptance-rule explainer for C-14 and C-34 | **After #18.** |
| [#20](https://github.com/khegazy/autoresearch/pull/20) | `build/fix-server-ids` | Bug fix: the visible and hidden servers get distinct instance ids (`<lab>--visible`, `<lab>--hidden`), so their Slurm jobs cannot share a name; `thelab-<lab>--` tags a lab's jobs (Q-SPEC-1); D-057. Required `paths.backup_dir` in lab.yaml, checked private on start, backup, restore and self-check (Q-ENV-7, D-058, D-060). Q-SPEC-2 and Q-CTRL-7 recorded (D-059) | **After #19.** CI passes. |

## Repository settings

1. **Turn on GitHub Pages from Actions.** Go to Settings, then Pages, then set Source to
   "GitHub Actions". Until then the docs site builds on every pull request but is not
   published when you merge into `main`. (Left over from Q-GH-1; the license part is answered.)

2. **Protect `main`.** Settings, then Branches (or Rules), then add a rule for `main` that
   requires a pull request and the CI checks (Lint, Tests on Python 3.12 and 3.13,
   docs build). The setup checklist (Step A3) asks for this before any agent starts.
   (Q-PLAN-5, item 2.)

## Outside the repository

- **Home is 95% full (Q-ENV-7).** `myquota` showed 38.0 of 40.0 GiB on 13 Dec 2026, after the
  build's stray virtual environments (about 0.9 GiB) were removed. Each lab keeps its private
  repository and nightly backups on home, so please free a few GiB before the test lab runs.

- **Q-SEC-1, the agents' Claude account.** You will create a separate account and provide
  its keys (your answer of 14 Dec 2026). Until then S12, S13 and the short S2 wait, and so do
  the unattended runs S2, S9 and S5 (Q-PLAN-5). The token goes in
  `projects/autoresearch/private/secrets/claude_token` (outside this repository, never
  committed), as in Q-SEC-1's step 2.

- **Backup folder (Q-ENV-7).** Each lab's `lab.yaml` must name its backup folder, for example
  `paths.backup_dir: <CFS project folder>/khegazy/<project>/backups`. `autoresearch start`
  creates it with mode 700 if it is missing (its parent folders must exist; once,
  `mkdir -p <CFS project folder>/khegazy`), and refuses a folder anyone else can open.

- **Pings (Q-PLAN-5, item 3).** Phase 1 sends pings to Slack and email. Put the Slack
  webhook in `projects/autoresearch/private/<lab>/secrets/slack_webhook` (mode 600), and
  your email address in the site file's `mail.owner`, before the test lab starts.
