---
kind: questions
area: build
status: living
opened: 2026-12-13
---

# Open questions for the owner

Each question has an id, the agent that asked, the explanation, the options and a
recommendation. Work does not wait: until you answer, the build follows the
recommendation or works on something else. Answer inline under **Your answer**; answered
questions move to `answered.md`. Ids are `Q-<area>-<n>`, so questions from different agents
never collide.

---

## Q-PLAN-1. Three inputs the plan relies on are missing

- **Asked by:** lead coding agent, 2026-12-13.
- **Explanation:** The plan tells the coding agent to build from "Sections 4 to 14 and the
  other two tabs", namely the *Acceptance rule guide* and the *Lab setup checklist*, and
  from "the two site reports". Only the plan and the Perlmutter report are in `resources/`.
  The Frontier report, the two tabs and the *Change history* tab are absent. The
  acceptance-rule guide matters most: it holds the boundary tests the acceptance-rule tool
  must pass, and the stand-in professor needs it.
- **Options:** (a) you add them to `resources/`; (b) the build goes on without them, and
  the acceptance-rule tests are written from the plan's Section 6 and graduation item 3.
- **Recommendation:** (a) when convenient. Until then, (b). Frontier is Phase 7 anyway.
- **Your answer:**

## Q-NAME-1. Package name

- **Asked by:** lead coding agent, 2026-12-13.
- **Explanation:** The plan suggests the Python package `hegazylab`. You also want the lab
  to be general and used by other people. I named the package after the repository,
  `autoresearch`, and made "HegazyLab" the display name of a lab instance in `lab.yaml`
  (decision D-002). Renaming later touches every import, so it is cheapest to settle now.
- **Options:** (a) `autoresearch` package, lab name in config; (b) `hegazylab` package.
- **Recommendation:** (a).
- **Your answer:**

## Q-ENV-1. Where a lab's private repository lives

- **Asked by:** lead coding agent, 2026-12-13.
- **Explanation:** The plan keeps each lab's private material (lab.yaml, acceptance rule,
  ranking, hidden cases) in `~/hegazylab/<project>/private`, because home is not purged and
  no container mounts it. You told me not to write outside this repository and
  `$SCRATCH/projects/autoresearch`. Scratch is purged after weeks without access, which is
  acceptable for the test lab but not for a real project's hidden test set.
- **Options:** (a) the location is a setting; the test lab uses scratch; real projects
  use home, which you create yourself; (b) everything on scratch, with your laptop clone as
  the only durable copy; (c) a CFS project folder readable only by you.
- **Recommendation:** (a). The code never hard-codes the path.
- **Your answer:**

## Q-ENV-2. Does the 5-job limit apply to the running lab, or only to the build?

- **Asked by:** lead coding agent, 2026-12-13.
- **Explanation:** You limited me to 5 Slurm jobs queued or running. The plan sets the
  lab's own limit per site in `lab.yaml` (`sites.<site>.max_jobs`). Packed jobs (4 trials
  per Perlmutter node) make 5 jobs equal to 20 GPUs.
- **Options:** (a) the lab's default `max_jobs` is 5 and you raise it when you choose;
  (b) the limit binds only the build.
- **Recommendation:** (a). The lab enforces it, so it never surprises you.
- **Your answer:**

## Q-GH-1. GitHub Pages and license

- **Asked by:** lead coding agent, 2026-12-13.
- **Explanation:** The docs workflow publishes the site to GitHub Pages when a pull request
  is merged into `main`. That needs a one-time switch in the repository settings
  (Settings, then Pages, then Source: "GitHub Actions"), which only you can flip. Other
  people will use the lab, and a repository without a license cannot legally be reused.
  the_lab.api, which the lab builds on, is MIT.
- **Options:** license (a) MIT, (b) BSD-3-Clause (LBNL's usual choice), (c) none for now.
- **Recommendation:** flip the Pages switch; choose (b) if LBNL's licensing policy applies
  to this work, else (a). I have not added a license file.
- **Your answer:**

## Q-GH-2. The repository is public; the plan and site reports are kept out of it

- **Asked by:** lead coding agent, 2026-12-13.
- **Explanation:** `github.com/khegazy/autoresearch` is public. The build plan and the
  Perlmutter site report name your NERSC allocations, internal login-node IP addresses and
  job ids, and the plan links a private review. I did not commit `resources/` (it is in
  `.gitignore`), and the allocation name sits in an untracked `CLAUDE.local.md`. Their
  design content is carried into `docs/` as each part is built, without those details.
  Research notes by agents are checked for such details before they are committed.
- **Options:** (a) keep as is; (b) make the repository private and commit `resources/`;
  (c) commit a redacted copy of the plan.
- **Recommendation:** (a), or (b) if you would rather keep the plan under version control.
  Note that GitHub Pages on a private repository needs a paid plan.
- **Your answer:**

## Q-STAT-1. The acceptance rule's bootstrap accepts too often: switch to Welch?

- **Asked by:** lead coding agent, 2026-12-13.
- **Explanation:** I built the acceptance rule as Section 6 states it and tested it the way
  graduation item 3 asks: a challenger better by exactly delta should be accepted at the
  stated level. With 10 to 20 seeds, the bootstrap accepts it 1.3 to 1.8 times as often
  (for example 5.4% at a stated 3.0%). Welch's test on per-seed scores, which the plan uses
  for fewer than about 8 seeds, holds its level everywhere I measured. Details and numbers:
  `docs/notes/issues/bootstrap_acceptance_is_anti_conservative.md`. The rule is yours to
  set, so I have not changed it.
- **Options:** (a) Welch at every seed count; (b) a studentized bootstrap; (c) keep the
  bootstrap with a tightened level.
- **Recommendation:** (a). It is simpler, it holds its level, and the hidden full
  evaluation already tests whether a result carries over to new cases. Until you answer,
  the code keeps the plan's rule and the defect is pinned by a test.
- **Your answer:**
