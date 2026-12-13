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
- **Recommendation:** (a). The code never hard-codes the path. A full directory layout
  (private repository, clones, `.the_lab/` state, notebook, job folders, container storage)
  goes in the interface specification. The consistency pass (item C-01) suggested a
  `private/` folder inside this repository's working tree; I advise against it, because
  this repository is public and one careless `git add` would publish hidden test cases.
- **Your answer:**

## Q-ENV-2. Does the 5-job limit apply to the running lab, or only to the build?

- **Asked by:** lead coding agent, 2026-12-13.
- **Explanation:** You limited me to 5 Slurm jobs queued or running. The plan sets the
  lab's own limit per site in `lab.yaml` (`sites.<site>.max_jobs`). Packed jobs (4 trials
  per Perlmutter node) make 5 jobs equal to 20 GPUs.
- **Options:** (a) the lab's default `max_jobs` is 5 and you raise it when you choose;
  (b) the limit binds only the build.
- **Recommendation:** (a), refined by consistency-pass item C-02: the cap of 5 counts *all*
  of your jobs, including your own interactive ones, and every lab instance on the site.
  So the lab reads your total with one `squeue -u` (which it runs anyway for polling) and
  uses at most a share you set, `lab_job_share` (default 3, leaving 2 for you). The site
  block of `lab.yaml` also names the GPU allocation, `--constraint gpu` and the QOS, and all
  lab batch work (scoring and review tests included) runs on GPU nodes, because the CPU
  allocation has no balance.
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
- **Related findings of the consistency pass (C-14, C-34):** the plan's "45% chance of a
  false win in 10 candidates" assumes independent comparisons; against one shared best a
  simulation gives 27%. At later candidates the rule has almost no power (with 3 seeds,
  candidate 20 needs t > 14). And the graduation boundary test of 400 comparisons is too
  small to check "within one point": about 1,900 are needed for 95% confidence.
- **Your answer:**

## Q-PLAN-2. When does the 20% cap on unseen refinements reset, and what counts?

- **Asked by:** consistency-pass agent (item C-03), filed by the lead coding agent,
  2026-12-13.
- **Explanation:** Line 291 of the plan resets the cap when you *mark a digest as read*;
  line 907 says refinement trials wait "for your next digest". Separately, "refinement" is
  defined so broadly (tuning, fixing, starting a new approach inside an open problem) that
  nearly every student trial counts. Then the whole lab would stop at 20% of each pool until
  you read a digest, which works against your rule that agents do not wait on obvious
  refinements. The unit (node-hours, trials or days) is also unstated.
- **Options:** (a) reset only when you mark a digest read; count, in node-hours, only trials
  of approaches started or changed since that point; exclude approaches the postdoc agreed
  before it, and the baseline. (b) Count every trial, as the text literally says.
- **Recommendation:** (a).
- **Your answer:**

## Q-PLAN-3. How does the stand-in professor reach the console, the postdoc and the pings?

- **Asked by:** consistency-pass agent (item C-04), filed by the lead coding agent,
  2026-12-13.
- **Explanation:** For the test problem, an agent plays you. The plan puts it in its own
  container (it reads student text), but the console, the postdoc's terminal and the pings
  are deliberately reachable from no container, and Slack and email cannot reach an agent.
  It also needs an approval token and a merge right that the plan does not say how to issue.
- **Options:** (a) a test-only set of routes: its own console socket mounted only into its
  container with a token scoped to the test lab, a file inbox in place of Slack and email,
  and a lab-side relay to the postdoc's terminal; removed at graduation. (b) It runs
  outside a container, supervised by the coding agent.
- **Recommendation:** (a). It exercises the same interfaces you will use, which is the point
  of the stand-in.
- **Your answer:**

## Q-PLAN-4. Rulings on the other 36 significant items of the consistency pass

- **Asked by:** consistency-pass agent, filed by the lead coding agent, 2026-12-13.
- **Explanation:** `docs/notes/research/2026-12-13_plan_consistency_pass.md` lists 72 places
  where the plan contradicts itself, leaves a rule open, or looks wrong (5 blockers, 36
  significant, 31 minor), each with a recommendation. The blockers are Q-PLAN-1 to Q-PLAN-3,
  Q-ENV-1 and Q-ENV-2. Items C-06 to C-41 are significant; the most consequential are:
  - C-11 and C-13: the leaderboard order and the key-finding evidence would leak the hidden
    per-case scores that rounding is meant to hide.
  - C-22: lab services on Unix sockets cut the_lab.api's job callbacks from compute nodes.
  - C-26: the skeptic and the investigator would read hidden scorer files while having full
    internet access.
  - C-28: the plan's own rule for switching from patching the_lab.api to the lab's own
    submitter may already be met (the the_lab.api audit disagrees; see D-008 in the log).
  - C-30: Claude Code's own sandbox may be usable on Perlmutter (bubblewrap and socat are
    present), which could restrict agents' network to chosen sites.
- **Options:** (a) the build follows each item's recommendation unless you mark an item
  here; (b) you rule on each item first.
- **Recommendation:** (a). I review each recommendation before building the part it
  touches and record my reading in the build log.
- **Your answer:** (list any item ids you want handled differently)
