---
kind: decision
area: build
status: living
opened: 2026-12-13
---

# Build log

The running record of choices made while building the lab, newest last. Each entry says
what was decided, why, and what would reverse it. A choice that needs the owner's answer is
also filed in `docs/notes/questions/open.md` and marked **provisional** here until answered.

## 2026-12-13

**D-001. Work order: evidence before code.** The plan's rules for the coding agent ask for
a consistency pass, then an interface specification and an effort estimate for approval,
before further code (Build Plan v0.1, "Rules for the coding agent" and "Phase 0b"). The
owner asked that work never stop for an answer. So three research notes come first (the
consistency pass, an audit of the_lab.api at `3641d23`, and a survey of Lambda's education
docs and examples), while only the plan-independent foundation is built: packaging, lint,
CI, docs site, notes. *Reverse if:* the owner wants code to wait for every answer.

**D-002. Package name `autoresearch`, lab name a setting (provisional, Q-NAME-1).** The
plan suggests a package called `hegazylab`. The owner wants the lab to be general and
usable by others, and the repository is called `autoresearch`, so the package takes the
repository's name and "HegazyLab" becomes the lab's display name in `lab.yaml`. One name
for the code, one setting for the instance. *Reverse if:* the owner prefers `hegazylab`.

**D-003. Python 3.12 managed by uv; environment and caches on scratch.** The site test ran
the_lab.api on Python 3.12.12 (Perlmutter report, T8), and the system Python is 3.6. uv
pins the interpreter and the lock file; `scripts/dev_env.sh` points its environment, its
caches and pre-commit's cache at `$SCRATCH/projects/autoresearch`, as the owner asked.

**D-004. Tooling copied from neurde.** Same lint (ruff via pre-commit, also in CI), same
docs stack (Quarto with quartodoc, one BibTeX file, published to GitHub Pages by an Actions
workflow), and the same notes layout (`docs/notes/{issues,decisions,plans,research}` with
frontmatter). Departures: docstrings use the NumPy convention, as the owner asked for this
repository (neurde uses Google), and ruff also runs the `S` (security) and `B` (bugbear)
rule sets, because this package guards a security boundary.

**D-005. Code shape.** Owner's instruction during the build: concise code, no aliases, few
broad functions, and no more than 3 or 4 levels of calls to follow. Recorded in `CLAUDE.md`
so every coding agent is bound by it.

**D-006. Acceptance rule built as written; its bootstrap is miscalibrated (Q-STAT-1).**
`autoresearch/acceptance.py` implements Section 6: Eq. (1), the alpha-spending levels
`alpha * 6 / (pi^2 i^2)`, a bootstrap with `ceil(20 / level)` resamples, and Welch's test
below a seed threshold. A trial is one seed scored on every case, so the bootstrap
resamples whole seeds within each arm and cases shared by both arms (Owen 2007). Its
boundary test shows the bootstrap accepts 1.3 to 1.8 times its level; Welch holds it. The
plan's form stays until the owner answers. Welch uses `scipy.stats.ttest_ind` rather than
a hand-written formula, which a test checks against the textbook formula.

**D-007. Lambda survey: no group-meeting website exists to reuse; link to the dashboard.**
Research note `2026-12-13_lambda_education_and_examples.md`. Lambda's education docs do not
cover the_lab.api. No public Lambda repository has a group-meeting view. the_lab.api's own
dashboard already shows threads with members, summaries, conclusions, a per-thread board of
decisions and action items, artifacts and agent costs. So the console will not copy the
dashboard's TypeScript. It links to it, and a meeting is one the_lab.api thread plus a
lab-side markdown record. Sealed positions, approvals and approval marks are the console's
own work, because the_lab.api has neither. `finance-autoresearch` (Apache-2.0) has a
supervisor loop and an outside scorer worth reading before the lab manager is written.

**D-008. Patch a pinned copy of the_lab.api for jobs; the lab launches agents itself.**
Evidence: `research/2026-12-13_the_lab_api_audit.md`. The plan leaves this choice to the
coding agent (Build Plan Sec. 14, change 2).
- *Kept from the_lab.api:* the experiment queue, Slurm monitoring, records, threads and the
  dashboard. Its Slurm executor gets small patches on the pinned commit: no `--partition`
  and an optional `--constraint` (P1); a failed submit is marked failed and cleaned up,
  including the lifecycle lock it otherwise leaves behind (P3); one aggregate scheduler
  query for all jobs (P4); and an explicit Python for job scripts, without which every job
  would run its checkout check on the system's Python 3.6 and fail (a blocker the plan's P
  list missed). Packing trials (P12) needs no patch: one experiment's script may start
  several `srun` steps.
- *Not used:* its agent launcher and agent worktrees. The launcher finds sessions in the
  host's `~/.claude`, delivers the role rules as a tool result, and cannot start Claude
  inside a container, so the lab manager starts each agent in its own container and clone.
  The idea routes that run git in the caller's checkout (`new`, `checkout`, `adopt`,
  `reparent`) are refused by the proxy; the lab copies an agent's branch itself.
- *Proxy:* the_lab.api has no login below administrator, and the agent identity header is
  never checked against a credential. So the proxy holds the admin login, forwards only an
  allowlist of routes, sets `X-Agent-Id` itself, and strips `X-The-Lab-Source` and
  `as_user`. It refuses `POST /experiments/analyze`, which runs scripts on the login node.
- *Disagreement recorded:* the consistency pass (C-28) argues the plan's own rule for
  switching to a lab-side submitter is already met. The audit finds the Slurm patches
  narrow and the rest of the changes on the agent side, which a lab submitter would not
  remove. I follow the audit. *Reverse if:* proof S15 shows the shared poller cannot keep
  scheduler queries within 1 to 2 per minute, or cold start (S16) is unreliable.

**D-009. Container flags for agents and trials (measured).** Evidence:
`research/2026-12-13_perlmutter_container_wall.md`; guide: `docs/sites/perlmutter.qmd`;
held by `tests/site/test_container_wall.py`. Agents run with
`--network pasta:--map-guest-addr,none` (podman's default maps 169.254.1.2 onto the login
node's own address), from an environment built from scratch (podman-hpc turns on home and
scratch mounts from environment variables such as `MOUNT_HOME`), with `SCRATCH` set to
the lab's folder (podman-hpc otherwise writes `$SCRATCH/storage`). Trials run with
`--network none`. No lab service listens on TCP. Agent images prefer IPv4.

**D-010. Site knowledge is documentation and an executable test.** At the owner's request,
everything learned about running on Perlmutter and in containers goes to
`docs/sites/perlmutter.qmd` for people and agents reusing the lab, and every measured claim
there is re-checked by a `site` test that anyone can rerun on a new node.
