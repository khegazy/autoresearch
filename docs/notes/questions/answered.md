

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
- **Answered 2026-12-13:** MIT. `LICENSE` added and declared in `pyproject.toml` (log
  D-017). The Pages switch is still to do; it is tracked in `github/todo.md`.

## Q-NAME-1. Package name

- **Asked by:** lead coding agent, 2026-12-13.
- **Explanation:** The plan suggests the Python package `hegazylab`. You also want the lab
  to be general and used by other people. I named the package after the repository,
  `autoresearch`, and made "HegazyLab" the display name of a lab instance in `lab.yaml`
  (decision D-002). Renaming later touches every import, so it is cheapest to settle now.
- **Options:** (a) `autoresearch` package, lab name in config; (b) `hegazylab` package.
- **Recommendation:** (a).
- **Your answer:**
- **Answered 2026-12-14:** "Name everything autoresearch, other people will be using this."
  The package stays `autoresearch`; the default display name `lab.name` becomes
  `autoresearch` instead of `HegazyLab`, and the local folder `hegazy_lab/` became
  `autoresearch/` (asked and confirmed 14 Dec). Logs D-035 and D-036.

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
- **Answered 2026-12-14:** "Do option a. This type of interface should be used under a debug
  flag so that future agents can use this autonomous setup when debugging the code."
  The stand-in's routes stay in the code instead of being removed at graduation, and are on
  only when the debug flag is set. The flag is the existing `lab.professor: stand_in`
  (lead agent's proposal, so that one setting decides it). Log D-035.

## Q-STAT-1. The acceptance rule's bootstrap accepts too often: switch to Welch?

- **Asked by:** lead coding agent, 2026-12-13; explained in more detail 2026-12-14.
- **What the rule is for.** Before the lab calls a challenger the new best on a problem, it
  asks whether the improvement could be noise from training seeds. The plan's rule (Section 6,
  steps 1 to 6) runs the challenger and the current best with k seeds each in one batch, scores
  both on the same C evaluation cases, and computes the mean log-ratio of Eq. (1) of the plan,

  $$\Delta = \frac{1}{C}\sum_{c=1}^{C}\left[\frac{1}{k}\sum_{s=1}^{k}\log S^{\mathrm{new}}_{c,s} - \frac{1}{k}\sum_{s=1}^{k}\log S^{\mathrm{best}}_{c,s}\right], \tag{1}$$

  where $S$ is a score (lower is better). A negative $\Delta$ means the challenger is better;
  $\Delta = -0.05$ means about 5% lower error. The challenger is accepted only if a one-sided
  upper confidence bound $U$ on $\Delta$ lies below $-\delta$, where $\delta$ is the smallest
  improvement you care about.
- **What "level" means.** Take a challenger that is better by exactly $\delta$, the borderline
  case. The level is the chance that the rule accepts it as a real improvement. Candidate $i$
  on a problem gets the level
  $$\ell_i = \alpha \cdot \frac{6}{\pi^2 i^2}, \tag{2}$$
  and because $\sum_{i\ge 1} 6/(\pi^2 i^2) = 1$, the levels add up to $\alpha$. That sum is
  the plan's guarantee: over every candidate a problem ever sees, the chance of any false
  acceptance stays below $\alpha$. It holds only if each test really accepts at its own
  level $\ell_i$ or less.
- **What I found.** In simulation, the plan's bootstrap (step 4: resample seeds and cases,
  read off the bound) accepts the borderline challenger more often than its level. Welch's
  test, which the plan already uses below about 8 seeds (step 6), does not. With
  $\alpha = 0.05$ and $\delta = 0.05$:

  | Candidate | Level | Seeds per arm | Cases | Bootstrap accepts | Welch accepts |
  | --- | --- | --- | --- | --- | --- |
  | 1 | 0.0304 | 10 | 8 | 0.0425 (1.4 x) | 0.0283 |
  | 1 | 0.0304 | 20 | 8 | 0.0395 (1.3 x) | 0.0313 |
  | 1 | 0.0304 | 10 | 30 | 0.0543 (1.8 x) | 0.0281 |
  | 6 | 0.00084 | 10 | 8 | 0.00325 (3.8 x) | 0.00085 |

  The candidate-1 rows are from 4,000 bootstrap runs each (standard error 0.0027, so the
  excess is 3 to 9 standard errors); the candidate-6 row is the adversarial review's, from
  20,000 runs. The simulated scores share a case effect between the two arms, as real
  evaluation cases do. Full set-up: the issue `bootstrap_acceptance_is_anti_conservative.md`, deleted when this
  was answered (it is in the git history before D-038).
- **Why it happens (my derivation; it matches the measurements roughly).** In this setting
  the case effects cancel in Eq. (1), so the seeds carry the noise, and the question is how
  wide the bound is compared with the true spread of $\hat\Delta$. Two things make the
  bootstrap bound too narrow.
  1. *The spread is underestimated.* A resample draws k values with replacement from the k
     observed ones, so its variance uses divisor k, not k - 1. The bootstrap standard error
     of a mean is therefore
     $$\mathrm{SE}_{\mathrm{boot}} = \sqrt{\tfrac{k-1}{k}}\;\frac{s}{\sqrt{k}}, \tag{3}$$
     where $s$ is the usual sample standard deviation: 5% too small at $k = 10$.
  2. *The tails are too thin.* The percentile bound behaves like the estimate plus a normal
     quantile $z_{\ell}$ times $\mathrm{SE}_{\mathrm{boot}}$. With the spread itself
     estimated from few seeds, the right multiplier is a Student-t quantile, which is larger:
     at level 0.0304 and 18 degrees of freedom it is 2.00, against $z = 1.88$; at level
     0.00084 it is 3.69 against 3.14. The gap grows as the level shrinks, which is why later
     candidates are hit harder.

  Together, the rate at the borderline is about
  $$P\left(T_{2k-2} > z_{\ell}\sqrt{\tfrac{k-1}{k}}\right), \tag{4}$$
  where $T_{2k-2}$ is a Student-t variable with $2k - 2$ degrees of freedom. Eq. (4) gives
  0.046 for candidate 1 with 10 seeds (measured 0.043 and 0.054), 0.038 with 20 seeds
  (measured 0.040), and 0.0040 for candidate 6 with 10 seeds (measured 0.0033). It does not
  explain why 30 cases accept more often than 8; I have not traced that part.
- **Why it matters.** At candidate 1 the excess is modest: a nominal 3% becomes 4 to 5%. But
  the guarantee of Eq. (2) is a sum over all candidates, and the excess grows as $\ell_i$
  shrinks: 3.8 times at candidate 6, measured, and about 14 times at candidate 20 by the
  review's estimate (not measured). Summed over 200 candidates, the review estimates a total
  false-acceptance chance near 0.16 instead of 0.05. The more candidates a problem sees, the
  more the promise "false wins stay below alpha" fails.
- **Options.**
  - **(a) Welch's t-test at every seed count** (Welch, 1947, Biometrika 34, 28-35). Average
    each seed's log scores over the cases, then compare the two sets of k per-seed values
    with a t-test that allows unequal spreads. It uses the t quantile and the unbiased
    spread, so it avoids both causes above, and it held its level in every row measured
    (slightly below it, which is the safe side). It treats the evaluation cases as fixed:
    it asks whether the challenger is better *on these cases*. Whether that carries over to
    new cases is checked separately, by the hidden full evaluation. Code change: small; the
    rule already has this path.
  - **(b) A studentized bootstrap (bootstrap-t)** (Efron and Tibshirani, 1993, *An
    Introduction to the Bootstrap*, Chapman & Hall). Each resample's estimate is divided by
    its own standard error, which corrects the tails. It keeps resampling cases, so it also
    reflects case-to-case variation. More code, more computation at small levels (the plan
    already draws $20/\ell_i$ resamples), and its accuracy at levels near $10^{-4}$ is not
    established for 10 to 20 seeds.
  - **(c) Keep the bootstrap with a stricter level**, for example dividing $\ell_i$ by a
    factor measured in simulation. Simple, but the factor depends on the seed count, the
    noise and the candidate number, so it would have to be re-measured for each project.
- **Recommendation:** (a). It is the simplest correct option, the code already has it, and it
  holds its level. Until you answer, the code keeps the plan's rule, and two tests marked as
  expected failures record the problem so it cannot be forgotten.
- **Related findings of the consistency pass (C-14, C-34):** the plan's "45% chance of a
  false win in 10 candidates" assumes independent comparisons; against one shared best a
  simulation gives 27%. At later candidates the rule has almost no power (with 3 seeds,
  candidate 20 needs t > 14). And the graduation boundary test of 400 comparisons is too
  small to check "within one point": about 1,900 are needed for 95% confidence.
- **Your answer:**
- **Answered 2026-12-14:** "Do option a." `autoresearch/acceptance.py` now uses Welch's test
  at every seed count; the bootstrap, its settings (`acceptance.test`,
  `acceptance.min_bootstrap_seeds`) and the issue are removed, and the two expected-failure
  tests now check that Welch holds its level in the same settings (measured 0.021 to 0.0305
  at level 0.0304 at candidate 1; spec row R5-21; log D-038). The related findings C-14 and
  C-34 stay open under Q-PLAN-4.

## Q-PLAN-6. How should the lab handle problems that depend on each other?

- **Asked by:** lead coding agent, 2026-12-14, from the owner's remark that problems overlap
  and one can be stalled by an issue another covers. Figure and details:
  `plans/research_flow.md`, "When problems depend on each other".
- **Explanation:** Information already crosses problems: key findings go to every student,
  completion summaries reach every student whose tags match, the pre-flight search covers
  the project, and shared code reaches everyone through the pending branch. Three things are
  missing.
- **P1. A problem that waits on another.**
  - (a) **A `waits_on: [P-id]` field on a problem, set by the postdoc through a lab tool
    (or by you), shown in the console and the digest.** While it is set, the waiting
    problem's calendar-day clock stops, its students move to other open work on it (as for
    a waiting direction change, Plan L275), and the postdoc may move a student slot, as a
    fresh agent, to the blocking problem.
  - (b) No new record: the *Blocked* request, key findings and postdoc meetings handle it,
    and the digest lists open Blocked requests.
  - (c) Merge problems that overlap this much into one problem with a wider question.
  - *Recommendation:* (a). One field, and the dependency becomes visible to you; (c) when
    you write the problems, for overlaps you can foresee.
- **P2. A fix from one problem changes another's comparisons.**
  - (a) **When a capability or bug fix that changes results reaches the pending branch,
    the lab re-runs each affected problem's current best with it, and that version becomes
    the reference without an acceptance test** (the same reasoning as Q-PLAN-2, Q4: a
    stronger reference only makes the lab stricter). "Affected" means problems whose
    students' trials used the capability, or every problem for a bug fix.
  - (b) Leave it to the challenger's report, which must name the pending capabilities its
    results used (Plan L966), and to the skeptic.
  - *Recommendation:* (a) for bug fixes; (b) is enough for optional capabilities, which
    stay off unless a run turns them on (Plan L968).
- **P3. Meetings across problems.**
  - (a) **A student may also invite the authors of findings or reports it cites, whatever
    their problem.**
  - (b) Keep the rule: only the postdoc calls meetings across problems.
  - *Recommendation:* (a); it saves a postdoc round trip and stays within the student's
    meeting allowance.
- **Your answer:**
- **Answered 2026-12-14:** "I agree with option in in P1, P2, and P3. When creating a new
  approach other problems should be looked at the approach may change to address multiple
  issues or other probems may inform the direction of the approach. Also, at some point it
  will become clear that a problem is no longer blocking and the waiting boolean should be
  changed." Recorded in spec revision R5-23 and log D-040, and drawn in
  `plans/research_flow.md`:
  - P1: `problem.waits_on` (a list; empty means not waiting) is set and cleared through
    the postdoc's tool `set_waiting` or by you in the console. The lab asks the postdoc to
    review an entry whenever the blocking problem posts a key finding or completion summary
    or puts code on the pending branch, and whenever a student on the waiting problem
    answers "use it" or "test it" to a finding from it. The lab removes the entry itself
    when the blocking problem closes. The day clock stops while the list is not empty.
  - Other problems before a new approach: the pre-flight returns every other open problem,
    and the intent answers each one `addresses`, `informs` or `unrelated` with a reason.
    The first two notify that problem's students and the postdoc, and require the closing
    report to tag that problem. Whether a candidate may also be judged on a problem it
    addresses is asked as Q-PLAN-7.
  - P2: recorded; the spec carries it with the pending-branch section, not yet written.
  - P3: `call_meeting` and spec Decisions row 3 changed.

## Q-PLAN-7. May a candidate also be judged on a second problem it addresses?

- **Asked by:** lead coding agent, 2026-12-14, from the owner's answer to Q-PLAN-6 ("the
  approach may change to address multiple issues"). Figure: `plans/research_flow.md`, "When
  problems depend on each other" (dashed box).
- **Explanation:** Before a new approach, its student now answers, for every other open
  problem, whether the approach `addresses` it, `informs` it or is `unrelated` (spec R5-23).
  An approach still belongs to one problem: that problem's pool pays for its trials, and its
  candidates are judged on that problem's leaderboard. If the approach also solves a second
  problem, nothing yet lets its candidate be judged there, because each problem has its own
  evaluator, current best and pool.
- **Options:**
  - (a) **The student may also nominate the same commit on a problem its intent answered
    `addresses`, once the postdoc agrees.** That problem's evaluator and acceptance rule
    judge it against that problem's current best, and that problem's pool pays the hidden
    run. No trials move between pools.
  - (b) No cross nomination. A student on the second problem who answers "use it" to the
    finding or summary takes the commit up as its own approach there, and nominates it.
  - (c) An approach may belong to several problems, with its budget split between their
    pools.
- **Recommendation:** (a). It costs one hidden run on the second problem and no new agent
  work. (b) is slower and spends a second student's budget re-running the same commit.
  (c) moves budget between problems, which the plan reserves for you (Plan L285).
- **Your answer:**
- **Answered 2026-12-14:** "If the student comes up with a solution that solves an issue in
  another problem, it can be benchmarked against the other problem's evaluator. If it
  succeeds then you should give the student 25% of the cost for the approach back as a
  reward and to cover the costs of solving a different issue as well." Close to option (a),
  without the postdoc's agreement, and with a refund (spec R5-24, log D-041):
  `nominate_candidate` takes an optional `problem`, which must be one the approach's intent
  answered `addresses`; that problem's evaluator, acceptance rule, candidate numbering and
  full-evaluation count apply. If that problem's acceptance rule accepts the candidate, the
  lab credits `budget.cross_problem_refund_share` = 0.25 of the node-hours and trials
  charged to the approach back to the student's allocation and the approach's own pool,
  once per other problem. The lead agent's readings, to be corrected if wrong: "succeeds"
  means accepted by that problem's acceptance rule; "the cost for the approach" is what
  was charged to the approach up to the verdict; the refund comes from no other problem's
  pool; the hidden run on the other problem is paid by that problem's pool, as I had
  recommended.

## Q-PLAN-4 (part). Consistency-pass items C-32, C-39, C-45, C-53, C-55, C-58

- **Asked by:** consistency-pass agent, filed by the lead coding agent, 2026-12-13; the rest of
  Q-PLAN-4 (C-12, C-14, C-34) is still open, and C-23 joined Q-SEC-1.
  - **C-39, the Frontier site report.** Needed only before Phase 7 (Frontier). Supply it or
    run the Frontier site test then.
    - **Answered 2026-12-14:** "Ignore Frontier for now, another agent will take your final product and then adapt it to Frontier later."
    - **Done:** Nothing for Frontier is built; `lab.site` lists `frontier` for the later agent (spec R5-25, D-042).
  - **C-55, reaching the lab's login node from your laptop.** The console and the postdoc's
    terminal live on one named login node, but `perlmutter.nersc.gov` sends you to a random
    one. A two-minute test: add a `Host` entry to your laptop's `~/.ssh/config` with
    `HostName <the lab's node>` and `ProxyJump perlmutter.nersc.gov`, run the forwarding
    command `autoresearch status` prints, and open `http://localhost:8765`. Tell me whether it
    worked.
    - **Answered 2026-12-14:** "I have many projects to work on, and if I am always logged onto the same node then all of my projects will only be on a single node. This is limiting especially when that node is busy from other people. Instead, the user should specify which machine the lab is running on (Perlmutter, Frontier, local) and in the case of the firs 2, the node that the lab starts on needs to be recorded somewhere easy for me to find. Then, when I want to work on this project, I will find the node and ssh into it myself."
    - **Done:** The fixed `login.node` setting is removed. `autoresearch start` writes `~/projects/autoresearch/private/<lab>/login_node.txt` (mode 600) with the node, a shell command and the console forwarding command; `cat ~/projects/autoresearch/private/*/login_node.txt` lists every lab. `lab.site` names the machine (`perlmutter`, `frontier` or `local`); only Perlmutter is built, and `local` needs its own site design. Code and test on branch `build/owner-answers-q-plan-4` (spec R5-25, D-042).
  - **C-58, a candidate needs more jobs than the build allows.** As built, each arm of a full
    evaluation runs 10 seeds packed 4 to a job, so a candidate is 6 jobs, but the build's cap
    is 4 jobs in all and rule 6 reserves only 2. *When it bites:* the first nomination in the
    test lab either waits forever or runs in waves while no student can start a job.
    *Options:* (a) 8 seeds per arm during the build, so a candidate is exactly 4 jobs (less
    statistical power); (b) keep 10 and run in waves; (c) one multi-node job per arm (Phase 2
    work). *Recommendation:* (a) for the build; in every case the tool refuses clearly when a
    candidate cannot fit. Issue `candidate_needs_more_jobs_than_the_cap.md`.
    - **Answered 2026-12-14:** "The number of seeds used should be a parameter set in the configuration for each lab setup. When this eventually works with NeurDE, running a single seed is expensive, each one requires 2 entire nodes, so 10 seeds for each approach is way too expensive. For now limit yourself to 4 seeds during testing. If you need more seeds to test statistics you can do that, but in general only run 4."
    - **Done:** `acceptance.seeds` is a required setting of each lab, with no default; test labs use 4, so a candidate is the 2 reserved jobs. The issue `candidate_needs_more_jobs_than_the_cap.md` keeps the clear refusal and the multi-node seed design for NeurDE (spec R5-25, D-042).
  - **C-32, GitHub identity for the lab's pull requests (Phase 2).** On GitHub the right to
    push a branch is the same permission that allows merging ("Contents: write"), unless
    `main` is protected. *Options:* (a) a machine account for the lab (GitHub allows one free
    one) with a token limited to the project repository, and `main` protected so only your
    review merges; (b) your own account with a protected `main` (the history then mixes you
    and the lab); (c) no token: the lab writes the branch and you open the pull request.
    *Recommendation:* (a) for real projects; protect this repository's `main` now (it is on
    your to-do list).
    - **Answered 2026-12-14:** "Option b for now, record option a as a potential future fix."
    - **Done:** Phase 2 uses a token of your own account limited to the project repository, with `main` protected; a machine account for the lab is recorded as a possible later change (spec `github` row, R5-25).
  - **C-45, the cap on long agent-to-agent exchanges.** You decided four rounds per request,
    which the postdoc may extend; the spec adds "at most two extensions" (12 rounds), after
    which the request goes to your digest with the postdoc's last answer standing.
    *Options:* (a) keep the two-extension cap; (b) no cap, bounded only by tokens.
    *Recommendation:* (a): it changes no outcome and makes sure you see long disputes.
    - **Answered 2026-12-14:** "Option a"
    - **Done:** The cap of two extensions stays as specified (`rounds.max_extensions` 2).
  - **C-53, where the notebook and library are copied off Perlmutter.** Both live only in
    your Perlmutter home; if it is lost, every lab record goes with it. *Options:* (a) your
    laptop as the hub over SSH, as for the private repository; (b) a private GitHub
    repository (an exception to "nothing through GitHub"); (c) no remote during the build.
    *Recommendation:* (c) now, (a) before the first real project; decide with Q-BACKUP-1.
    - **Answered 2026-12-14:** "c for now, then a"
    - **Done:** No remote copy of the notebook and library during the build; your laptop as the hub over SSH before the first real project (with Q-BACKUP-1).

## Q-ENV-4. Does the 3-agent limit count the lab's own agents?

- **Asked by:** lead coding agent, 2026-12-13 (from the build-order review, finding 11).
- **Explanation:** Your build instructions allow at most 3 subagents at once
  (paraphrased; the original wording is in the first build message). Phase 1 runs at least
  four Claude sessions of the lab itself (a postdoc, two students, a stand-in professor).
- **Options:** (a) the limit is for the build's own subagents; the lab's sessions under
  test do not count; (b) everything counts, so Phase 1 runs with a smaller cast or no build
  subagents at the same time.
- **Recommendation:** (a), and while a lab test runs I keep at most one build subagent,
  to leave login-node memory for the lab (the node has about 30 GiB, shared).
- **Your answer:**
- **Answered 2026-12-14:** "Option a". The 3-agent limit counts only the build's own
  subagents; the lab's sessions under test do not count. While a lab test runs, the lead
  agent keeps at most one build subagent (D-042).

## Q-PLAN-8. Should an *Engineer* verdict be limited to two more tries, when the budget already limits trials?

- **Asked by:** lead coding agent, 2026-12-14, from your question on Figure 2 of
  `plans/research_flow.md`: "trails have as many as is allowed by the budget, but then there
  is an "engineer" arrow that says "at most 2 more tries". That doesn't make sense to me, why
  is it limited by 3 tries?"
- **Explanation:**
  - *What the two limits count.* The trials box counts trials, bounded by compute. The
    *Engineer* limit counts screening verdicts: each is a formal review in which the student
    proposes Good, Bad or Engineer, the skeptic audits it and the postdoc decides. An
    *Engineer* verdict sends the approach back to fix or tune and screen again, as many
    trials as its budget allows; after two such returns, a third *Engineer* becomes *Bad*.
    So an approach gets at most three screening verdicts, not three trials. The figure did
    not make this clear.
  - *Where the limit comes from.* The plan copied it (Plan L227) from ScientistTwo, where
    an idea that "shows potential but requires hyperparameter tuning or code adjustments" is
    revised at most two times and then marked Bad (Nam et al., 2026, arXiv:2609.19644,
    Section 3.2 and Appendix A.2, per `research/2026-12-14_refinement_definition.md`).
    ScientistTwo states no compute budget per idea, so that count is its only limit.
  - *Why it is questionable here.* The lab already limits compute: each approach note states
    a `budget_request`, which the postdoc agrees to, and the student's allocation and the
    problem's pool cap it. A fixed count adds a second limit that can stop a cheap approach
    with budget left after its third review.
  - *What the count still does.* It bounds the number of skeptic audits and postdoc
    decisions on one approach, and it forces a stop on an approach that keeps "almost
    working". Agents tend to want "one more fix", and Bad approaches still go on the revisit
    list (Q9), so stopping is not permanent.
- **Options:**
  - (a) **Drop the count; the approach's agreed budget is the limit.** An *Engineer*
    approach goes on until its `budget_request` is spent, or the postdoc rules Bad; more
    budget goes through `amend_approach`, which the postdoc sees. The setting
    `screen.engineer_rounds` is removed.
  - (b) Keep the count of 2, as a setting (`screen.engineer_rounds`, already in the spec),
    and draw it as "at most 2 more screening verdicts".
  - (c) Both: the budget, plus a larger count (for example 5) as a backstop against endless
    reviews.
- **Recommendation:** (a). One limit, in the unit you already manage (compute), agreed per
  approach; the postdoc can still rule Bad at any verdict, and the kill criterion in the
  approach note still applies. The figure now says what the count counts while you decide.
- **Your answer:**
- **Answered 2026-12-14:** "option c". The approach's agreed budget is the main limit, and
  `screen.engineer_rounds` becomes a backstop of 5 *Engineer* returns (the example in the
  option; you gave no number, so 5 stands until you change it). Spec R5-27, log D-046.
