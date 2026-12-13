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
