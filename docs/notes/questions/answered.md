---
kind: questions
area: build
status: living
opened: 2026-12-13
---

# Answered questions

Questions moved here from `open.md` once the owner answered, with the answer and what the
build did with it. Newest last.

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
- **Answered 2026-12-13:** the owner added `acceptance_rule_guide.md` and
  `lab_setup_checklist.md` to `resources/`. The Frontier site report and the Change
  history tab are still absent: Change history is for the owner, not the builder, and the
  Frontier report is needed only for Phase 7 (log D-011).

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
- **Answered 2026-12-13:** "The build can run at most 4 and the running lab should use 2
  student agents with a max of 2 jobs each." The build's limit in `CLAUDE.local.md` is 4
  jobs; the lab's defaults are 2 students and 2 jobs per student (log D-011). The follow-up
  on lab-launched jobs is Q-ENV-3.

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
- **Answered 2026-12-13** (labelled Q-ENV-2 in the message, taken as Q-ENV-1): "I moved
  the repo into the new "hegazy_lab" folder. You can make any changes inside of the
  autoresearch folder. Therefore you can place any private repos in autoresearch." Private
  repositories go in `projects/autoresearch/private/<lab instance>/`, beside the public
  repository's working tree (`projects/autoresearch/hegazy_lab`), never inside it. The
  path is a setting in `lab.yaml` (log D-013).

## Q-ENV-3. Which jobs count against a student's 2?

- **Asked by:** lead coding agent, 2026-12-13, following your answer to Q-ENV-2.
- **Your words:** "the running lab should use 2 student agents with a max of 2 jobs each".
- **Explanation:** Besides students' own trials, the lab itself launches jobs: the hidden
  full-evaluation runs for a student's candidate, heavy scoring, code-review tests, and the
  baseline's noise estimate. Your cap per student does not say where these go.
- **Options:** (a) a job launched for a student's candidate counts against that student's
  2; the lab's own jobs wait for a free slot, so the lab never runs more than 4 jobs in
  total; (b) the lab's own jobs have a separate allowance of N jobs.
- **Recommendation:** (a): the total stays at 4, inside your limit of 5. This is what the
  build implements until you answer.
- **Your answer:**
- **Answered 2026-12-13:** "Only jobs that the student itself launches for investigation
  should count against its limit of 2. Jobs launched by the lab do not have a limit on the
  number of jobs." Implemented as: the per-student cap of 2 counts only the student's own
  trial jobs; lab-launched jobs (hidden full evaluations, heavy scoring, review tests,
  baseline noise runs) have no lab-side count limit. Slurm's own limits still apply: a job
  the scheduler refuses stays in the lab's pending list and is resubmitted (log D-014).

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
- **Answered 2026-12-13:** option (a). `resources/` and `CLAUDE.local.md` stay untracked;
  their content reaches `docs/` without allocation names, internal addresses or job ids,
  and research notes are checked for such details before each commit.
