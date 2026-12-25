# Development guide for autoresearch

This file binds every person and coding agent who changes this repository. The lab built
here runs every future project of its owner, so a mistake here spreads to all of them.

## What this repository is

`autoresearch` is a lab of AI research agents that lives on HPC login nodes (NERSC
Perlmutter first) and submits trials as Slurm jobs. It is a layer on top of Lambda's
[the_lab.api](https://github.com/LambdaLabsML/the_lab.api), pinned to commit `3641d23`.
The design is Build Plan v0.1 and the site evidence is the Perlmutter site test of
13 Dec 2026; both are kept untracked in `resources/` because they name accounts and
internal addresses, and their content is carried into `docs/` as it is built. Where the code departs from the plan,
the reason is in `docs/notes/decisions/`.

## Code shape (the owner's rules)

- **Concise and readable top to bottom.** The owner will change this code himself for
  new problems. A reader must never need to click through more than 3 or 4 functions to
  see what happens.
- **Few, broad functions.** Write functions that are widely applicable and substantial.
  Do not write many functions that each do very little. Split code out only when it is
  reused or is a large, cleanly separable block.
- **No aliases.** No `f2 = f`, no rename-only wrappers, no copying a value into a second
  variable, attribute or default. Every function, value and setting exists once, under one
  name; import or pass the original.
- **Least new code.** Before adding anything, search for an existing capability (this
  package, the_lab.api, Claude Code, an established library) and use or extend it.
- **Robust.** Validate inputs at boundaries, fail loudly with a clear message, behave
  deterministically, and test everything numerical.
- **Documented.** NumPy-style docstrings with types, units and shapes. Cite the source of
  every equation or non-obvious rule in a comment: author, year, venue or arXiv id, and the
  equation, table or section number, e.g. `# Ref: Wang et al. 2021, CMAME 384, Sec. 4.1`.

## Constraints of the build environment

- Code lives in this repository. Large or regenerable files (virtual environment, caches,
  clones of other repositories, test labs) live under `$SCRATCH/projects/autoresearch`.
  Run `source scripts/dev_env.sh` first; it points uv and pre-commit there.
- Do not change files outside the owner's `projects/autoresearch/` folder (which holds this
  repository as `autoresearch/`) and that scratch folder.
- Lab instances' private repositories (lab.yaml, acceptance rule, ranking, hidden cases)
  live in `projects/autoresearch/private/<lab instance>/`: on home, so never purged; never
  inside this public repository; never mounted into a container.
- The NERSC allocation to charge is in `CLAUDE.local.md` (untracked, because this
  repository is public). Never charge any other allocation.
- The build may have at most 4 Slurm jobs queued or running at once (the owner's limit).
- Prefer the `debug` QOS; use `regular` only when a job needs more time.

## Workflow

- `uv run pytest -n auto --dist loadfile` runs the tests in parallel (pytest-xdist; `-n 16` at
  most on a shared login node); `uv run pre-commit run --all-files` runs ruff and the
  hygiene hooks (they also run at every commit and in CI). Tests that need a real site are
  marked `site` and skipped in CI. The tests in `tests/the_lab_api` run, as in CI, with
  `$AUTORESEARCH_SCRATCH/venvs/the_lab/bin/python -m pytest --confcutdir tests/the_lab_api
  tests/the_lab_api`; that Python cannot import `autoresearch` or `tests/helpers.py`.
- A wall-clock bound in a test must sit well above the normal time on a slow, shared runner
  and below the time the bug it guards would take, with a comment giving both; wait for a
  condition with `wait_for` instead of sleeping. Before a pull request that adds or changes
  such a bound, run `scripts/test_slow_runner.sh` on the changed test files (it pins pytest
  to 4 cpus with 8 workers; the full suite takes about 32 minutes that way) (D-165).
- Work on a branch, commit with a descriptive message, and open a pull request. The lead
  agent merges it, with a merge commit, once it has had its adversarial review, its
  high-severity security findings are fixed and CI passes (the owner's decision of
  23 Dec 2026); the owner may also merge. Start the next branch from the most recent one
  instead of waiting.
- After writing a capability, an adversarial agent with a fresh context reviews it and
  writes tests meant to fail; keep the tests that make sense.

## Notes (`docs/notes/`)

Working notes, each a markdown file with a frontmatter block (`kind`, `area`, `status`,
`opened`) and a `# title`:

| Folder | Holds |
| --- | --- |
| `issues/` | Known defects or unsolved problems. Deleted when fixed. |
| `decisions/` | Why something is done a certain way, and what would reverse it. `decisions/log.md` is the running build log. |
| `plans/` | Designs not yet built. |
| `research/` | Dated audits, surveys and measurements, kept as written. |
| `questions/` | Questions for the owner, one file, indexed by id (see below). |
| `github/` | `todo.md`: pull requests ready to merge and repository actions only the owner can take. Kept current by the agents. |

**Questions for the owner** go in `docs/notes/questions/open.md`, never block work.
Each has an id `Q-<area>-<n>` (e.g. `Q-PLAN-3`), the asking agent, a plain explanation,
options with trade-offs, and a recommendation. Work continues on the recommendation or on
other tasks; answered questions move to `docs/notes/questions/answered.md`.
