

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

## Q-PLAN-9. When must a student screen its approach?

- **Asked by:** lead coding agent, 2026-12-14, from your question: "In the trials box, can the
  student keep trying to improve the idea until it thinks it is worthy of a screen, or does
  the screening happen once the first usable instance of the trail is complete?"
- **Explanation:**
  - *What the plan says.* The student chooses. Trials inside an approach need nobody's
    consent ("A change inside an approach needs nobody's consent", Plan L196), and the
    screen is a cheap 3-seed test (Plan L222) that the student runs when it proposes a
    verdict in a screening report. Nothing in the plan triggers a screen after the first
    working version.
  - *What keeps the work visible meanwhile.* The approach note names a "first decisive test"
    and a kill criterion (Plan L194). A checkpoint is due at least every quarter of the
    student's node-hours, with the best result so far (Plan L198, L321), and the lab
    manager compares that result with the current best (Plan L392). A result well above
    the current best is pushed to everyone as a key finding.
  - *The gap.* No rule says when the screen must happen. A student can spend most of its
    budget before the skeptic and the postdoc give a verdict, which leaves no budget for the
    *Engineer* returns you just chose to allow (Q-PLAN-8 (c)).
- **Options:**
  - (a) Keep the plan: the student screens when it judges the approach ready; checkpoints
    and the budget bound the rest.
  - (b) **A screening report is due by the time the approach has spent half of its agreed
    budget** (a setting, `screen.due_share`, 0.5); at that point the lab holds its next
    trial until the report is in, as it does for a late checkpoint.
  - (c) The screen is the approach note's first decisive test: due as soon as that test has
    run.
- **Recommendation:** (b). The student still decides when its idea is ready, but the review
  comes while half the budget is left for fixing. (c) is stricter and can judge an idea on
  its first rough version.
- **Your answer:**
- **Answered 2026-12-14:** "screening report due at half the budget" (option (b)). Spec
  gate 6 and setting `screen.due_share` = 0.5 (R5-28), log D-047.

## Q-PLAN-10. When a student moves to another problem, does it keep its conversation?

- **Asked by:** lead coding agent, 2026-12-14, from your rule of the same day: "students
  should be able to switch between problems after they finish an approach. This switching
  should be started by the postdoc, but the student and postdoc should agree. If they don't
  agree then use your rule of going with the student." The rule is recorded (spec R5-29,
  log D-048); this question is only about the student's memory.
- **Explanation:** On 13 Dec you decided that a student that has *finished* its problem is
  replaced by a fresh agent, because long conversations degrade (Plan L757, with sources at
  L759-763) and only written material carries over (Plan L769). A move is different: the
  problem is not finished, the student moves because its problem waits on the other one, and
  it may come back. What it learned about why its problem is blocked is exactly what helps
  on the other problem.
- **Options:**
  - (a) **The same agent and conversation move.** It writes a handoff note for the problem
    it leaves, so the students still there can continue. Its conversation keeps growing;
    Claude Code summarizes it when it gets long.
  - (b) A fresh agent in the same slot, started with the student's handoff note, its
    checkpoints and reports. Clean context, but what was not written down is lost.
  - (c) (a) when it moves to a problem its own problem waits on (`waits_on`), (b) otherwise.
- **Recommendation:** (a). A move happens only between approaches, the handoff note keeps
  the old problem going, and your 13 Dec rule still applies when a problem is finished. The
  evidence behind that rule is about long inputs in general (Plan L765), and a move does not
  make the conversation longer than a long problem would.
- **Your answer:**
- **Answered 2026-12-14:** "option C. I still want student agents to be replaced when they
  finish an approach. That studen agent should write down what it has learned and
  information that the following agent should have. This keeps agents from running too long
  and loosing context." Recorded as: a fresh agent at every approach end, from the
  student's handoff note (which gains a `learned` field), except that a student moving to
  the problem its own problem waits on keeps its conversation. How the two parts fit is
  confirmed in Q-PLAN-11. Spec R5-30, log D-049.

## Q-PLAN-11. Confirm: a student is replaced at the end of every approach, except on a move to the problem its own problem waits on

- **Asked by:** lead coding agent, 2026-12-14, to confirm how two parts of your answer to
  Q-PLAN-10 fit together: "option C" and "I still want student agents to be replaced when
  they finish an approach. That studen agent should write down what it has learned and
  information that the following agent should have."
- **Explanation:** The plan's rule of 13 Dec replaced a student when it finished its
  *problem*, keeping one conversation for all its approaches to that problem (Plan L757).
  Your answer replaces it at the end of each *approach*. A move happens only at the end of
  an approach, so option (c) then reads as one exception: a student moving to the problem
  its own problem waits on keeps its conversation; every other approach end (staying on
  the same problem, or moving to any other problem) brings a fresh agent, which starts
  from the handoff note the student wrote.
- **Options:** (a) as just described (built that way now); (b) replacement at every
  approach end with no exception, so option (c) never applies; (c) replacement at the end
  of each problem, as on 13 Dec, plus option (c) for moves.
- **Recommendation:** (a), which is my reading of your words.
- **Your answer:**
- **Answered 2026-12-14:** "Replace after each approach, and make the handoff a running note."
  After the lead agent's arguments for and against, which recommended (a) with a running
  note. Recorded as (a), keeping the one exception you chose in Q-PLAN-10 (c): a student
  moving to the problem its own problem waits on keeps its conversation. The handoff becomes
  one running note per problem (spec R5-31, log D-050).

## Q-PLAN-2. What counts as a "refinement", and should its 20% cap stay? (Q1 to Q7 and Q9 answered 14 Dec 2026; Q8 still open in `open.md`)

- **Asked by:** consistency-pass agent (item C-03), filed by the lead coding agent,
  2026-12-13; redefined by a research agent, 2026-12-14
  (`research/2026-12-14_refinement_definition.md`).
- **Explanation:** Line 277 of the plan calls everything that is not a direction change a
  "refinement", including tuning, fixing and starting any new approach. That is ordinary
  work, so a 20% cap on unseen refinements would stop most of the lab until you read a
  digest, against your rule that agents do not wait on obvious refinements (line 51). The
  plan also gives two reset rules (line 291: when you mark a digest read; line 907: at your
  next digest) and no unit. ScientistTwo, which Stage 3 copies, means something narrower:
  after each evaluation round, an evolver reads all earlier results and proposes new
  ("evolved") ideas, which then run exactly like any other idea (Nam et al., 2026,
  arXiv:2609.19644, Section 3.3). Its budget is rounds and candidates (4 rounds, 2 per
  round, stop at 4 successes; Appendix A.2), not a share of compute, and it has no human, so
  nothing in it is "unseen". The plan says the cap exists to limit damage when the
  direction-change test misses something (line 288). That purpose needs a count of new work
  you have not seen, not a "refinement" category.
- **Options of 14 Dec (superseded by your direction below):** (a) rename the cap to
  "unseen new approaches"; (b) count only evolved approaches; (c) remove the cap; (d) count
  every trial. Details in `research/2026-12-14_refinement_definition.md`.
- **Your direction, 14 Dec 2026 (verbatim), first answer:** "Refinement here has not been
  thought out thoroughly or integrated correctly. The idea is to refine an idea that has
  been accepted. In this lab plan, refinement will start after the acceptance criteria has
  been satisfied. It will still have the 20% cap, but that will only start being used after
  the acceptance criteria was satisfied the first time. Let me know if you think this is a
  good solution that is more faithful to what scientistTwo is trying to do."
- **Your second answer (verbatim):** "The idea here is to refine an approach that was
  accepted so that it's real capability can be compared against new approaches. A new
  approach may be judged better because the old one was not properly tuned." "To avoid
  spending too much time on refinement, there should be at most 3 rounds of refinement. The
  refinement will stop when its budget has run out or after 3 refinement experiments, which
  comes first." "Remove any unused settings." "'acceptance' means the acceptance rule's
  verdict on a candidate."
- **Decided by your answers:** only an approach the acceptance rule has accepted is
  refined; refinement stops after 3 rounds or when its budget runs out, whichever comes
  first; unused settings are removed (done: spec row R5-22, D-039).
- **How the lab's research flows,** with figures: `docs/notes/plans/research_flow.md`. The
  items below are labelled Q1 to Q9 in its figures. Each has a recommendation; the build
  follows it until you answer.


**Q1. What is Stage 3 in a lab with no rounds?** The plan's Stage 3 (Plan L265-275) copies
ScientistTwo's evolver (Nam et al., 2026, arXiv:2609.19644, Section 3.3): one pipeline
runs ideas in rounds, and after each round an agent reads all Good results and Bad failure
logs and proposes the next ideas. The lab has no rounds: students work in parallel and
each approach ends at its own time.
- (a) **Keep it as a checkpoint of one student slot, renamed "Next approach":** when a
  student's approach ends (Bad, rejected, or closed), the student updates the problem's
  running handoff note and is replaced by a fresh agent (D-049, D-050). The fresh agent
  reads the handoff note and the Good results and Bad logs of everyone on the problem, and
  agrees its next approach with the postdoc; after 4 rounds of disagreement the student's
  choice stands (Plan L196). The approach may build on others' results, be a seeded idea,
  or come from the revisit list. At this point the postdoc may instead propose that the
  slot move to another problem (your answer to Q-PLAN-10).
- *Updated 14 Dec 2026* for your later answers on replacement and moves; the choice
  between (a) and (b) is unchanged.
- (b) Drop Stage 3 as a stage and keep only the plan's "Changing course" rule (Plan L196).
- *Recommendation:* (a). It keeps what the evolver adds (reading everyone's results before
  choosing) without rounds.
- **Your answer (14 Dec 2026):** option (a).

**Q2. What is one refinement round?**
- (a) **Trials of variants on the working evaluation (the cases students can see and run;
  for example a learning-rate sweep), then one comparison batch on the working evaluation:
  the chosen version against the current version, `acceptance.seeds` seeds each, run
  together.** Three rounds are three comparisons. The approach's own student runs it (the
  approach has not ended, so the student is not yet replaced); Stage 4's one "Refine" after
  ablation (Plan L302) counts as one of the three if any are left.
- (b) One round is one configuration and one comparison. Very little tuning in 3 rounds.
- *Recommendation:* (a).
- *Corrected 14 Dec 2026:* an earlier version of (a) said "selection cases"; those are
  hidden cases that only the scorer runs (Plan L232). It also said "screening trials",
  which could be confused with the approach's screen (Stage 2).
- **Your answer (14 Dec 2026, verbatim):** "Refinement is for approaches that were accepted
  but need improvement to accurately demonstrate their impact. For example, picking a new
  optimizer; the new one works the best, but now the hyperparameters need some tuning. One
  round would be "Trials of variants on the working evaluation (the cases students can see
  and run; for example a learning-rate sweep), then one comparison batch on the working
  evaluation: the chosen version against the current version, acceptance.seeds seeds each,
  run together." Some approaches do not need refinement, such as adding a weighting
  structure or a term to the loss. Refinement can be skipped if it is not necessary."
  Also: "Give me more detail about where the ablation comes into play. Do students run
  ablations on approaches?" (answered in Q-PLAN-13 and `plans/research_flow.md`).
- **Recorded as:** (a), and refinement may be skipped. *The lead agent's call:* after
  acceptance the student proposes "refine" (with what it will tune) or "skip" (with a
  reason), and the postdoc decides, as for a verdict; a skip is a `refinement_skip`
  decision that the digest shows you (spec R5-32, D-051).

**Q3. Whose budget does refinement use, and does it renew?**
- (a) **20% of the problem's pool for each accepted candidate, spent whether or not you
  have read a digest; a digest read does not renew it.**
- (b) 20% of the pool in total for all refinements on the problem.
- *Recommendation:* (a). Each new current best deserves a fair tuning; the pool and the
  limit of 10 full evaluations per problem bound the total.
- **Your answer (14 Dec 2026):** option (a).

**Q4. How does a refined version become the reference?** (answered: option (a))
- (a) **If its mean log score (Eq. (1)) is lower than the current version's in the
  comparison batch, it replaces it, with no acceptance test and no candidate number.**
  Reason (my reasoning): a stronger reference can only make the lab reject more, never
  accept a false improvement; the reference is re-run in every acceptance test (plan
  Sec. 6, step 1), so a lucky comparison does not carry over; and refinements do not use
  up the stricter levels of later candidates. The claim "beat the previous best by delta"
  stays with the original candidate.
- (b) It must pass the acceptance rule like any candidate. Small tuning gains below delta
  would then be lost, and each refinement takes a candidate number.
- *Recommendation:* (a).
- **Answered 14 Dec 2026:** "option a" (your reply to the question on Figure 1, whose only
  open choice was Q4). A tuned version replaces the current version if its mean log score is
  lower in the comparison batch, with no acceptance test and no candidate number (spec gate
  8a, R5-26; log D-045).

**Q5. Which cases is refinement judged on?**
- (a) **Rounds compare on the working evaluation; the final tuned version then gets one
  hidden full evaluation on the selection cases, in the same batch as the current version,
  counted against `budget.problem.full_evals`. Under your answer to Q4, it becomes the
  reference if its mean there is better.**
- (b) Every round is a hidden full evaluation: up to 3 of the problem's 10 full evaluations
  per refinement.
- *Recommendation:* (a).
- *Corrected 14 Dec 2026:* an earlier version of (a) said the rounds compare on the
  "selection cases", which are hidden (Plan L232).
- **Your answer (14 Dec 2026):** option (a).

**Q6. Do other students' candidates wait while an approach is refined?**
- (a) **No. A candidate sent during a refinement is tested against the current best's
  version at that moment; the leaderboard records which version it was compared with.**
- (b) Yes, candidates on the problem wait until the refinement ends. Fairer comparisons,
  but students stall, against the lab's asynchronous design.
- *Recommendation:* (a).
- **Your answer (14 Dec 2026):** option (a).

**Q7. Is the baseline refined under the same rule?** The plan tunes the baseline with the
same trial budget as a new approach and tunes it again the first time an approach beats
it (Plan L223; the spec makes the tuned baseline the first current best, item C-08).
- (a) **Treat the baseline as the first accepted approach: it is refined at the start,
  under the same limits (3 rounds, 20%), by a student the postdoc assigns, and the "tune
  again when first beaten" rule is dropped.** One rule for every current best.
- (b) Keep the plan's two baseline rules beside refinement.
- *Recommendation:* (a).
- **Your answer (14 Dec 2026):** option (a).

**Q8. The safety net for a missed direction change.** The old cap also limited the damage
if the direction-change test misses a change (Plan L288); two of that test's rows rest on
the postdoc judging its own work. Limiting the cap to refinement removed that.
- (a) **A cap on unseen new approaches:** approaches agreed since the last digest you
  marked read, other than refinements and the baseline, may spend at most 20% of the pool
  (10% when you are away); then only they wait for your next digest read. Work you have
  seen never waits. One counter (spec gate 8b, provisional).
- (b) A first look per approach: a new approach runs only its first decisive test until
  you have seen it. The agent sizes that test itself, and nothing bounds the total.
- (c) A fresh-context skeptic checks every new approach against the direction-change test
  before its first trial. Still an agent's judgement, which the plan warns drifts
  (Plan L107), and it costs skeptic time on every approach.
- *Recommendation:* (a).
- **Your answer (14 Dec 2026):** "Explain this more clearly, what is happening and what is the old cap?" Rewritten and kept open in `open.md` (Q-PLAN-2, Q8).

**Q9. When is the revisit list screened again?** The plan screens the best Bad approaches
again "at a longer budget each round" (Plan L226), but there are no rounds.
- (a) **A student may choose a revisit item as its next approach (Q1), with a larger
  agreed budget than its first attempt had.**
- (b) Every revisit item is screened again at each daily digest.
- *Recommendation:* (a).
- **Your answer (14 Dec 2026):** option (a).

## Q-PLAN-13. Who runs an accepted approach's ablation, and from which budget?

- **Asked by:** lead agent, 2026-12-14, after your question "Give me more detail about where
  the ablation comes into play. Do students run ablations on approaches?"
- **What an ablation is.** Once an approach is accepted (and refined, if needed), the lab
  learns which of its parts carry the gain by removing or replacing them one at a time and
  comparing each version with the full approach (Plan L298-304, Stage 4). Example: a new
  optimizer that comes with a warm-up schedule and a new weight decay gives three
  ablations: without the warm-up, with the old weight decay, and with the old optimizer but
  the rest kept. ScientistTwo produced 5 to 6 ablations per paper (Nam et al., 2026,
  arXiv:2609.19644, Appendix B, Table 15, as cited in Plan L300). The output is which parts
  matter and a simplified approach.
- **Where it comes in** (Plan L298-309):
  1. *Plan:* the developing student and the postdoc agree which parts to ablate.
  2. *Run:* a different student from the developer runs the ablations, so that the
     developer does not confirm its own result (the plan marks this **Proposed**).
  3. *Verdict:* Good or Refine. A Refine happens at most once and is kept only if a
     comparison judges it better; it counts as one of the 3 refinement rounds if any are
     left (Q2).
  4. *Close:* a result card; four checks (the scores are re-derived, the task specification
     was followed, the references are verified, the written method is compared with the
     code; ScientistTwo Section 4.2, Table 7, as cited in Plan L307); and the final number
     from a locked test set that agents cannot read.
- **So yes, students run ablations.** With only one student, a fresh agent runs them
  (consistency item C-51, settled in the spec).
- **What is open.** The plan was written before your rule that a fresh agent starts at
  every approach end (D-049). "A different student" then meant another student who would
  interrupt its own approach. Now any fresh agent has none of the developer's conversation,
  so it is already independent. Two more points are not settled. The plan does not say whose
  budget pays for ablations. It also does not say whether an approach that changes a single
  part needs one: if its branch changes nothing else, its acceptance test already compared
  it with the current best without that part.
- **Options:**
  - (a) **The ablation is its own piece of work on the problem.** After refinement (or a
    skip), the developer and the postdoc agree the ablation plan. The developer then
    updates the handoff note and its approach ends. The next fresh agent on the problem
    that the postdoc assigns (in any slot, the developer's own included) runs the
    ablations, the one Refine if any, and the close. Its budget is agreed with the postdoc
    from the pool, as for an approach. For an approach that changes a single part, the
    postdoc may record that no ablation is needed.
  - (b) As the plan reads: a student busy with another approach pauses it, runs the
    ablations and returns. Its conversation grows, and its own approach stalls.
  - (c) The developer runs its own ablations before its approach ends. The four checks and
    the code reviewer are the independent checks. Fewer handovers, but this drops the
    plan's guard against self-confirmation.
- **Recommendation:** (a). It keeps the plan's independence at no extra cost and fits your
  replacement rule. It is also where readable code and the handoff note get tested: if the
  fresh agent cannot run the ablations from the code and the note, that is a finding. This
  is my reasoning, not a measurement.
- **Your answer (14 Dec 2026, verbatim):** "Q-PLAN-13: option a. For ablation, there should be
  at most 3 rounds on the working evaluation. This number should be set in the lab
  configuration."
- **Recorded as:** (a), with `ablation.max_rounds` = 3 in `lab.yaml`; ablations run on the
  working evaluation (spec R5-33, D-052). What one ablation round is: Q-PLAN-14.

## Q-PLAN-2. What counts as a "refinement", and should its 20% cap stay? (Q8, rewritten; answered 14 Dec 2026)

- **Asked by:** consistency-pass agent (item C-03), filed by the lead coding agent,
  2026-12-13; redefined by a research agent, 2026-12-14
  (`research/2026-12-14_refinement_definition.md`).
- **Status:** Q1 to Q7 and Q9 are answered; they are in `answered.md` (Q-PLAN-2) with your
  answers. Q8 is rewritten below, as you asked. Copy in `plans/research_flow.md`.

**Q8. Should new work you have not seen yet have a spending limit, and in what form?**
(rewritten 14 Dec 2026, at your request: "Explain this more clearly, what is happening and
what is the old cap?")
- **What happens in the lab.** Agents start most work without asking you. A few kinds of
  change must wait for you; the plan calls them *direction changes* (Plan L277-286):
  changing a problem's goal or success test, dropping or defunding an idea or problem you
  started, going against an entry of yours in the decision log, large compute or a change to
  the evaluation, moving budget between problems, or a change the postdoc is unsure about.
  Everything else goes ahead at once, and you see it later, in the daily digest.
- **Where this can go wrong.** Whether a change is a direction change is partly judged by
  the postdoc about its own plans: two rows of the test (going against your decision log,
  and being unsure) rest on its judgement (Plan L288). If it judges wrongly, a change you
  would have stopped runs without you until you read the digest.
- **The old cap.** The plan limited that damage with a spending cap (Plan L291). Work you
  had not yet seen could spend at most 20% of a problem's budget. The plan then called all
  such work "refinement", meaning everything that is not a direction change. The spending
  added up until you marked a digest as read in the console, then started again from zero.
  So a wrongly judged change could use at most 20% of the budget before it stopped and
  waited for you.
- **What changed.** Your answers made "refinement" mean only the tuning of an accepted
  approach, with its own 20% (Q2, Q3). Nothing now limits new approaches you have not seen,
  except the problem's budget. Q8 asks whether to put a limit back on them.
- **An example of (a).** A problem's pool is 100 node-hours. You mark Monday's digest read.
  On Tuesday students start new approaches X and Y. X and Y may spend 20 node-hours
  together; after that, their next trials wait. When you mark Tuesday's digest read, X and Y
  count as seen, they go on, and the count starts again from zero. Work you had already seen,
  refinements and the baseline never wait.
- (a) **The old cap, aimed at unseen new approaches:** 20% of the pool (10% when you are
  away); at the cap only those approaches wait for your next digest read (spec gate 8b).
- (b) A first look per approach: a new approach runs only its first decisive test until
  you have seen it. The agent sizes that test, so nothing bounds the total.
- (c) A fresh-context skeptic checks every new approach against the direction-change test
  before its first trial. Still an agent's judgement, which the plan warns drifts
  (Plan L107), and it costs a skeptic session for every approach.
- (d) No limit: rely on the direction-change test alone. Simplest, but unseen approaches
  could spend the whole pool before you see them.
- *Recommendation:* (a). It is the plan's own safety net, aimed at the work it was meant
  for, it needs one counter, and work you have seen never waits. Its cost: if you read no
  digest for a while, new approaches stop once they reach 20%.

- **Your answer to Q8 (14 Dec 2026, verbatim):** "There should be no limit. Agents should be
  able to explore, I will be checking on the project periodically so if the postdoc fails to
  elevate a direction change I will see it. Direction changes can be good so I don't want to
  hinder good research."
- **Recorded as:** (d). Gate 8b and the settings `budget.unseen_new_share` and
  `away.unseen_new_share` are removed (spec R5-34, D-053). Q-PLAN-2 is now fully answered.

## Q-PLAN-14. What is one round of ablation?

- **Asked by:** lead agent, 2026-12-14, after your answer to Q-PLAN-13.
- **Your words:** "For ablation, there should be at most 3 rounds on the working
  evaluation." "Round" can be read two ways here, and they allow very different amounts of
  work.
- **Options:**
  - (a) **A round is one batch:** the agent runs the ablated versions it has planned (each
    with one part removed or replaced) together with the full approach, `acceptance.seeds`
    seeds each, on the working evaluation, in one batch. After reading the results it may
    plan a further round, for example splitting a part that turned out to matter. At most
    3 such batches; each may hold several ablated versions, as many as the agreed budget
    pays for. This mirrors your definition of a refinement round (Q-PLAN-2 Q2).
  - (b) **A round is one ablated version:** at most 3 parts can be tested, one each. An
    approach with more than 3 parts then cannot be ablated fully (ScientistTwo ran 5 to 6
    ablations per paper; Nam et al., 2026, arXiv:2609.19644, Appendix B, Table 15, as
    cited in Plan L300).
- **Recommendation:** (a). It bounds the back-and-forth while letting one round cover
  every part, and it uses "round" the same way as refinement. The build follows (a) until
  you answer. This is my reading of your words, not a certainty.
- **Your answer (14 Dec 2026, verbatim):** "I like option a, but now limit the rounds to 2 by
  default."
- **Recorded as:** (a), with `ablation.max_rounds` = 2 by default (spec R5-34, D-053).

## Q-PLAN-4. The consistency-pass items that still need you (C-12, C-14, C-34)

- **Asked by:** consistency-pass agent, filed by the lead coding agent, 2026-12-13; reduced
  and explained 2026-12-14 from `research/2026-12-14_consistency_pass_status.md`.
- **Status, 14 Dec 2026:** your answers to C-32, C-39, C-45, C-53, C-55 and C-58 are in
  `answered.md`; C-23 is merged into Q-SEC-1, as you asked. Three remain.
- **C-14 and C-34, the acceptance rule's statistics.** You asked for a separate explanation
  of Welch's test, of every problem that needs your input, and of better alternatives (which
  could be added to the repository as another rule to choose from), and for C-34 to be
  explained more carefully. Both are explained in
  `docs/notes/research/2026-12-14_acceptance_rule_explained.md`, written for 4 seeds per arm
  (your C-58 answer). The original wording is kept below.
  - **C-14, the acceptance rule's bar rises fast with each candidate.** To keep the chance of
    any false acceptance below alpha, candidate *i* is tested at a level that shrinks like
    1/*i*². With Welch's test, to be accepted 80% of the time a challenger must beat the best
    by delta plus this many seed-to-seed standard deviations:

    | Seeds per arm | Candidate 1 | Candidate 5 | Candidate 10 |
    | --- | --- | --- | --- |
    | 3 | 2.9 | 6.9 | 9.9 |
    | 10 | 1.3 | 2.0 | 2.3 |

    *When it bites:* a project with hour-long trials affords about 3 seeds and stops
    accepting anything after a few candidates. *Options:* (a) keep the plan's levels (the
    spec caps a problem at 10 candidates; the first 10 levels use only 94% of alpha);
    (b) since the cap is 10, give every candidate alpha/10 (then 1.7 deviations at every
    candidate with 10 seeds: harder for candidate 1, easier from candidate 3 on);
    (c) control the expected share of false acceptances instead of the chance of any
    (online false-discovery-rate control, Javanmard and Montanari, 2018, arXiv:1603.09000):
    more power, a weaker promise; (d) more seeds for long-trial projects. *Recommendation:*
    (a) for the test lab; decide per project when you set its rule.
    - **Correction, 14 Dec 2026:** the table above was computed with the pooled Student
      t-test, not Welch's test. Welch's values (80% acceptance, in seed-to-seed standard
      deviations beyond delta, at candidates 1, 5 and 10) are 3.27, 10.7 and 18.2 with 3
      seeds; 2.38, 5.23 and 7.18 with 4 seeds; 1.28, 2.02 and 2.33 with 10 seeds. Option (b)
      with 3 seeds needs 6.31, not 4.8; with 4 seeds, 3.76. Recomputed independently by the
      explainer's author and its reviewer (explainer Sections 3.2 and 3.5).
    - **New finding, 14 Dec 2026:** with 4 seeds, Welch accepts 1.3 to 2.9 times its level at
      candidates 3 to 10 when one arm's variance is 10 to 30 times the other's (issue
      `welch_exceeds_level_with_unequal_spreads.md`, with a simulated fix and its cost).
    - **Your decisions** are set out as D1 to D7 in Section 5 of the explainer, each with
      options and a recommendation: how alpha is spread over candidates (recommended:
      alpha/10 for each of at most 10 candidates), seeds per arm (at least 4), whether cases
      may count as replicates (only when each case is trained with its own seed), paired
      seeds, the values of alpha and delta, the boundary test (C-34), and a two-stage design
      that adds 4 more seeds only when the answer is unclear (recommended for NeurDE). Two
      of these would be new rules to choose from beside Welch, which brings back the
      `acceptance.test` setting removed on 14 Dec (D-038).
    - **Your reply, 14 Dec 2026:** "I do not understand this Welche's test sufficiently.
      Create a separate markdown file explaining it to me and describe all the problems
      that need my input. If there are better alternatives I'm open to them, they can be
      added to the repo as another criteria to select from."
  - **C-34, the graduation boundary test is too small and, as worded, degenerate.** It runs
    the baseline against a copy whose scores are better by exactly delta and checks the
    acceptance rate is "within about one point" of the stated level, over 400 comparisons.
    400 comparisons fail a perfectly calibrated rule a quarter to a third of the time, and catch a
    rule that accepts 1.4 times its level (as the plan's bootstrap did, Q-STAT-1) only 26% of the
    time. The "copy" must be an independent re-run with scores multiplied by e^(-delta), not
    the same runs shifted (that is a wording fix). Fresh runs cost about 75 node-hours.
    *Options:* (a) run about 200 baseline seeds once (about 2 node-hours) and draw thousands
    of comparisons from them, judged with an exact binomial interval (the reuse makes the
    interval somewhat too narrow); (b) 1,200 to 2,000 fresh comparisons (225 to 375
    node-hours); (c) keep 400 fresh, with an exact interval (catches only gross errors).
    *Recommendation:* (a).
    - **Your reply, 14 Dec 2026:** "I don't understand, explain more carefully and clearly."
  - **C-12, what the postdoc writes while you are attached.** Items the postdoc writes while
    your terminal is attached count as yours unless you click "not mine", and items that are
    yours are protected (agents cannot edit their claims; cutting their budget waits for
    you). *When it bites:* you leave the terminal attached overnight, and everything the
    postdoc writes until morning is protected as yours. *Options:* (a) as specified;
    (b) nothing counts as yours until you confirm it in the console (one click per item);
    (c) count you present only if your terminal had input in the last 30 minutes (untested:
    relies on tmux reporting a client's last activity). *Recommendation:* (c), else (b).
    - **Your reply, 14 Dec 2026:** "Can you think of a more elegant solution. The postdoc
      and come up with many ideas within 30 minutes, and clicking everything requires me to
      remember each idea and go click them elsewhere, which is a good opportunity for
      failure."
    - **(d), proposed 14 Dec 2026: your own words decide, and the lab checks them.**
      1. *The postdoc cites you.* An item counts as yours only if the postdoc, when it
         writes the item, quotes the words you typed that the item comes from (a new
         argument, for example `professor_words`). Everything else the postdoc writes is
         its own, even while you are attached.
      2. *The lab checks the citation.* It accepts the quote only if your terminal had
         keyboard input in the 30 minutes before (tmux's record of a client's last input,
         kept outside the container), and the quoted words appear in a message you typed
         in that conversation (the postdoc's Claude Code transcript). Otherwise the item
         is the postdoc's, and the postdoc is told why.
      3. *You review nothing by default.* The console's "made while you were here" list
         and the digest show each item beside the sentence of yours it came from, so you
         do not have to remember it; "not mine" stays for the rare mistake.
      - *Why it fits your concern:* many ideas in 30 minutes cost you no clicks; a
        terminal left attached overnight protects nothing, because you typed nothing; and
        an idea the postdoc had on its own is never mistaken for yours.
      - *Not yet known:* whether tmux updates a client's activity time only on keyboard
        input and not on screen output (a short test), and whether the transcript
        separates your typed messages from text the lab delivers (lab messages arrive
        through the agent's tools, so it should; to be checked). The transcript sits in
        the agent's writable home, so check 2 alone could be forged; with check 1, a
        forgery would also need you to be typing at that moment.
    - *Recommendation now:* (d). If the tmux test fails, (d) without check 1, plus (c)'s
      30-minute window measured from your relayed or typed messages.
- **Your answers (14 Dec 2026, verbatim):** C-14: "Option a, but the size of 10 seeds should be
  determined in the lab configuration". C-34: "Option a, will this still cost 75 node
  hours?" C-12: "Option d".
- **Recorded as:**
  - *C-14 (a):* candidate i is tested at `alpha * 6 / (pi^2 i^2)`, as built. Both numbers
    called 10 in this question are already per-lab settings: seeds per arm is
    `acceptance.seeds` (required in every `lab.yaml`, C-58; 4 in test labs) and the cap of
    10 candidates per problem is `budget.problem.full_evals` (default 10). If you meant a
    third number, say which. The explainer's other choices (D3, D4, D5, D7) and the
    unequal-spreads issue are asked in Q-STAT-2.
  - *C-34 (a):* no, it does not cost 75 node-hours. 75 was option (c), 400 fresh comparisons
    at 10 seeds per arm (30 at 4 seeds). Option (a) runs about 200 baseline seeds once and
    draws thousands of comparisons from them: about 1.9 node-hours on the test problem
    (200 trials of 123 s, packed 4 to a node, plus 10%; explainer Section 4.6). For NeurDE,
    where 200 seeds are out of reach, the 20 or more baseline seeds the plan already
    requires serve as the pool, with a wider stated spread.
  - *C-12 (d):* an item counts as yours only if the postdoc quotes the words you typed
    that it came from, and the lab checks the quote (spec R5-35, D-055).

## Q-PLAN-12. Keep the one exception to "replace after each approach"?

- **Asked by:** lead agent, 2026-12-14, after your answer to Q-PLAN-11.
- **Explanation:** You answered Q-PLAN-10 with (c): a student moving to the problem its own
  problem waits on keeps its conversation, because it carries what it knows straight back.
  Your answer to Q-PLAN-11 ("Replace after each approach, and make the handoff a running
  note") did not mention this exception, so I kept it (D-050).
- **Options:** (a) keep the exception; (b) no exception: every approach end starts a fresh
  agent, and what the moving student knows goes only through the two problems' handoff notes.
- **Recommendation:** (b), on reflection. The running note now carries what a student has
  learned, so the exception buys little, and it is the one case where a conversation can
  grow across several approaches, which is what you wanted to avoid. One rule is also
  simpler to build and test. This is my reasoning, not a measurement.
- **Your answer (14 Dec 2026):** "Option a". The exception stays: a student moving to the
  problem its own problem waits on keeps its conversation (as specified, D-050).

## Q-PLAN-5. Approvals the build will need later

- **Asked by:** lead coding agent, 2026-12-13 (from the build-order review, finding 10).
- **Explanation:** None of these blocks work now. Each will block a later package if it
  arrives late, so they are asked together, now.
  1. **Unattended runs.** Your go-ahead, separately, for S2 (one hour), S9 (one day) and S5
     (one week) in WP11. S5 uses your Claude seat for a week, and the lab pauses its own
     use at 95% of the seat's limit; Q-SEC-1's option of a separate seat matters here.
  2. **Branch protection and identities.** The setup checklist (Step A3) asks for branch
     protection on `main` of this repository and of the test-project repository before any
     agent starts, a GitHub machine account for the lab manager, and a separate merge
     identity for the stand-in professor (C-32).
  3. **Pings.** A Slack webhook and an email route, or a decision that Phase 1 uses only
     the file inbox (C-41).
  4. **Compute ceiling.** The test's total in GPU node-hours (C-40), which fixes WP9b's
     budgets and WP11's length.
- **Recommendation:** (1) decide when WP9g passes; I will ask again then. (2) Turn on
  branch protection for `main` now (listed in `github/todo.md`); defer the machine
  account to WP9a. (3) File inbox only for Phase 1. (4) 50 GPU node-hours for Phase 1,
  revised after WP6 measures the trial time. This number is my guess, not a measurement.
- **Your answers (14 Dec 2026, verbatim):** "Since I have not made the extra seat. Pause once
  the execution gets to these tests." (1) "I approve S2 and S9. Why must it run for one
  week? I want to use the setup within the next few days." (2) "I will add branch
  protection" (3) "Slack pings and an email route" (4) "The test total gpu node hours is
  50"
- **Recorded as:**
  1. S2 (one hour) and S9 (one day) are approved, but the build stops and asks you before
     running them, because the separate seat does not exist yet. S5's length is asked in
     Q-PLAN-15.
  2. Branch protection: yours (`github/todo.md`, Repository settings, item 2).
  3. Phase 1 pings go to Slack and email. Needed from you: the webhook in
     `private/<lab>/secrets/slack_webhook` and your address in the site file's
     `mail.owner` (`github/todo.md`).
  4. `budget.project.perlmutter` = 50 GPU node-hours for the test lab (C-40).

## Q-ENV-6. Should each trial get a memory limit?

- **Asked by:** lead coding agent, 2026-12-13 (from the WP5 review).
- **Explanation:** Several trials share one GPU node's job. Today a trial has no memory
  limit of its own, so one trial that allocates without bound could make the kernel kill
  its siblings. Its `/tmp` is memory-backed (8 GiB at most), which counts against memory too.
  The trial's process limit is 4096. These numbers are provisional.
- **Options:** (a) `--memory` per trial = the job's memory divided by the number of trials
  in it, so one trial cannot take a sibling's share (a few lines in `trial.py`, measured in
  S17); (b) no per-trial limit, relying on Slurm's limit for the whole job, which protects
  the node but not the siblings.
- **Recommendation:** (a), with the per-trial share checked in the S17 packing test. This is
  my reasoning; I have not measured how podman-hpc's memory limit interacts with Slurm's on
  compute nodes.
- **Your answer (14 Dec 2026):** "option a". Each trial container gets `--memory` = the
  job's memory divided by the number of trials in it; to be built in `trial.py` with a test,
  and checked in the S17 packing test (issue `trial_memory_limit.md`).

## Q-PLAN-15. Must the usage test S5 run for a full week?

- **Asked by:** lead agent, 2026-12-14, after your question on Q-PLAN-5: "Why must it run for
  one week? I want to use the setup within the next few days."
- **Why the plan asks for a week:** "Test S5 runs for a full week, not a day, because the
  weekly cap binds first" (Plan L845). Claude plans have a short rolling limit and a weekly
  cap; a one-day run cannot show whether the lab hits the weekly cap or how the pause and
  restart behave there. S5 also measures the login node's memory with every session
  running, how far usage overshoots the 95% pause, and usage per agent-hour for each role
  (Plan L1247, L1377-1378).
- **S5 is a measurement, not a gate on correctness.** S2 (one hour) and S9 (one day) check
  that the lab works unattended. S5 sizes the lab: how many students one seat carries.
- **Options:**
  - (a) **Do not wait for S5.** Use the setup after S9. S5's measurements are taken during
    your first week of real use instead (the plan's Phase 6 already records lab measures
    during a real direction's first week, Plan L1279), with two students and the 95% pause
    protecting the seat.
  - (b) A shorter S5, two or three days: it shows the overshoot and memory, but not the
    weekly cap.
  - (c) The full week, as planned, before real use.
- **Recommendation:** (a). It gives you the setup in days, measures the same things, and
  the weekly cap is then measured under real load rather than a test load. The cost: if
  the cap binds early, your first week may pause for a while. This is my reasoning.
- **Your answer (14 Dec 2026, verbatim):** "Option a"
- **Recorded as:** S5 is not a gate; its measurements (weekly usage, login-node memory, overshoot of the pause, usage per agent-hour) are taken during your first week of real use, after S9 (build order WP11; D-056).

## Q-STAT-2. The acceptance rule's remaining choices (from the explainer)

- **Asked by:** lead agent, 2026-12-14, after your answers to C-14 and C-34. Details in
  `research/2026-12-14_acceptance_rule_explained.md` (Sections 2.6 and 5).
- **What is left.** Your answers settled how the level shrinks (C-14 (a)) and the
  boundary test (C-34 (a)). Still open:
  1. *Unequal spreads.* With 4 seeds, Welch accepts more often than its level when one
     arm's spread is much larger: 1.3 to 2.9 times at candidates 3 to 10 for variance
     ratios of 10 to 30; about 1.1 to 1.2 alpha over 10 candidates in total (issue
     `welch_exceeds_level_with_unequal_spreads.md`). Options: (a) accept and document it;
     (b) the conservative degrees of freedom, which hold the level but need about 1.6 times
     the effect at candidate 5; (c) more seeds when the spreads differ (with item 2's D7).
  2. *Optional extra rules to choose from per lab* (your earlier "they can be added to the
     repo as another criteria to select from"): the cell test when each case is trained
     with its own seed (D3), the paired test (D4, only if seeds are strongly correlated),
     and the two-stage design that adds 4 seeds only when the answer is unclear (D7).
  3. *alpha and delta* (D5): alpha 0.05 for the test lab; delta set per project from the
     science.
- **Recommendation:** 1 (a) for the test lab, revisited when a real project's spreads are
  measured; 2: none now, D7 added before NeurDE; 3 as stated. The build continues with
  Welch alone until you answer.
- **Your answer (14 Dec 2026, verbatim):** 1: "Option A. Since the previous approaches that was at the
  top of the leaderboard is saved (in documentation about the leaderboard), an agent can go
  back to the previous approach within their trail if they have a reason to. Therefore, the
  method at the top of the leaderboard does not exclude usage of the previous leaders." 2:
  "none now, D7 added before NeurDE" 3: "As stated"
- **Recorded as:** Welch alone; the unequal-spreads excess (about 1.1 to 1.2 alpha over 10 candidates) is accepted and documented (issue closed into the acceptance guide); D7, the two-stage design, is built before NeurDE; alpha 0.05 for the test lab, delta per project (D-056).

## Q-SPEC-1. Approve the interface specification (WP2a)

- **Asked by:** lead coding agent, 2026-12-13.
- **Explanation:** The interface specification (`plans/interface_spec.md`) fixes the
  layout, configuration, records, trial states, lab tools and proxy that WP4, WP5, WP7 and
  later packages are built against. It was drafted, reviewed adversarially
  twice (`research/2026-12-13_review_interface_spec.md`, 19 findings;
  `research/2026-12-13_review_interface_spec_rev1.md`, a second pass on the fixes) and
  revised after each; the changelogs at its end map findings to sections. The build continues on it
  (D-018). The choices that most need you are listed once, in its section "Decisions to
  review first" (16 items; cited by name below, because numbers change between revisions). The ones that change an earlier decision or rule, or accept a risk, are:
  1. "Private material is copied per run": private material is copied into each run, never mounted. This amends D-013's
     wording ("mounted into no container") without weakening it.
  2. "Failed seeds": a seed that fails twice leaves the candidate not judged, and a candidate not
     judged spends no part of alpha. The alpha accounting is the agent's reasoning, not a
     source.
  3. "Candidate reservation" and `jobs.total_max`: during the build, students' jobs and
     the lab's jobs share the cap of 4, first
     come first served, so a student waiting on the cap can infer that lab jobs run.
  4. "Hidden results are released at fixed times": hidden-run verdicts are released hourly (`verdict_release_hours` = 1), so
     an evaluation's finish time leaks about 2 bits per candidate; daily release would
     remove those bits but allow each student about one verdict a day.
  5. "Running a peer's code is an accepted risk": an agent that runs a peer's code in its own container lets that code act as
     itself through the proxy; accepted for Phase 1 with a logged proxy and a role-prompt
     rule (run peer code only as trials).
- **Options:** (a) approve as is, with later changes by your comments; (b) approve WP2a
  sections only and hold WP2b for review; (c) hold everything for your review.
- **Recommendation:** (b). The pull request for the specification is the place to comment;
  merging it is the approval.
- **Your answer (14 Dec 2026, verbatim):** "Private material is copied per run": "Copy, don't mount".
  "Failed seeds": "If a seed fails (e.g. get's unexpected NaNs) then the trail is a failure
  and the test should end." "Candidate reservation": "Yes, this max is for everything in the
  lab. Make a rule that the students cannot read what is in the job. Each lab should have a
  tag for their jobs, this way it is easy to see how many jobs are in the queue." "Hidden
  results are released at fixed times": "Keep this as an option in the lab configuration,
  where the user will specify the number of minutes between a release. The default should be
  None, where the results are released once the evaluation is completed. For some projects
  the evaluations will be really fast, so waiting an hour will drastically so the project
  down." "Running a peer's code is an accepted risk": "That is an acceptable risk"
- **Recorded as** (spec R5-36, D-056):
  1. Copy, never mount: approved as specified.
  2. Failed seeds: a challenger seed that fails because of its own code (a crash, or a
     score the scorer refuses, such as NaN) ends the test at once: no rerun, the remaining
     runs are cancelled, the candidate is `not_judged`. Details only you can settle:
     Q-SPEC-2.
  3. `jobs.total_max` covers every Slurm job of the lab. Agents cannot see inside any job:
     they have no Slurm credentials and no job folder is mounted (now a written rule with a
     test). Every Slurm job of a lab is named `thelab-<lab>--visible-<label>` or
     `thelab-<lab>--hidden-<label>`, so `squeue --me --format=%j` filtered on
     `thelab-<lab>--` counts the lab's jobs (this also fixes a bug: both servers used the
     same id).
  4. `evaluation.verdict_release_minutes`, default `null`: a verdict is released as soon as
     the evaluation is complete; a number sets fixed release times that many minutes apart.
     With `null`, a candidate's job slots are freed when its jobs end (holding them to the
     reserved walltime only hid the finish time, which `null` shows anyway; the lead
     agent's rule).
  5. Running a peer's code: accepted.
- **Approval of the specification as a whole** stays with merging its pull requests (#2,
  #7, #12; `github/todo.md`).

## Q-ENV-5. How should the lab keep agents and trials from filling the scratch quota?

- **Asked by:** lead coding agent, 2026-12-13 (from the WP3b-1 and WP5 reviews).
- **Explanation:** Agents' clones and homes, and running trials' `out/` and logs, live on
  your scratch space, which has one quota per user. The lab's own state on scratch shares
  that quota. One agent or one trial that writes without limit would make every later write
  of the lab fail. No podman flag limits a bind-mounted folder, and Perlmutter scratch has no
  per-folder quota (reasoning from the podman and NERSC documentation; not measured).
  Details: `docs/notes/issues/agent_folder_quota.md` and
  `docs/notes/issues/trial_output_is_unbounded_on_scratch.md`.
- **Options:**
  (a) The lab enforces limits itself: the trial supervisor keeps only the tail of each log
  through a pipe and kills the container once `out/` passes the template's `max_bytes` or a
  file count; `serve` measures each agent's clone and home on its watchdog cycle and pauses
  the agent past a limit (a new `lab_manager` setting). Some code in 9b and 9c.
  (b) Only measure and alert: the owner is pinged, nothing is stopped. Least code, but a fast
  writer can fill the quota between two checks.
  (c) Put agent and trial folders on a filesystem with its own quota (for example a loop-
  mounted image file). Strong isolation, but needs privileges the lab does not have.
- **Recommendation:** (a). The build continues on it; the limits are set provisionally and
  measured in the test lab.
- **Your answer (14 Dec 2026, verbatim):** "Option a"
- **Recorded as:** the lab enforces limits itself (trial `out/` and log tail in the trial supervisor; agent clone and home sizes on the watchdog cycle); to be built in packages 9b and 9c's follow-up (issues `agent_folder_quota.md`, `trial_output_is_unbounded_on_scratch.md`).

## Q-SESS-1. Should the postdoc (or another fixed role) be replaceable?

- **Asked by:** lead coding agent, 2026-12-13 (from WP9a).
- **Explanation:** The specification's `replace <agent>` command (Section 9, Commands) says
  "stop it and start a fresh agent of the same role". The plan replaces students only, with
  a new generation on the same slot when a problem is finished (Plan, "Fresh students"). WP9a
  built `replace` for students only. The postdoc, skeptic, reviewer and investigator have one
  fixed id each, so a fresh agent would reuse the old one's id, record and the_lab.api
  registration. A postdoc whose conversation has gone bad can still be stopped and started
  again, but that resumes the same conversation.
- **Update, 14 Dec 2026 (lead agent):** students are now replaced at the end of every
  approach, not of every problem, "to keep agents from running too long and losing context"
  (your answer to Q-PLAN-10; D-049, D-050). The postdoc lives for the whole lab and talks to
  every student, so that reason applies to it more strongly than to a student. Claude Code
  compacts a long conversation into a summary on its own, which limits the damage but loses
  detail. If you want the postdoc replaced on a schedule too (for example at each digest you
  mark read, with a running handoff note of its own), choose (b); my recommendation below
  was written before your answer and assumed long-lived postdocs were acceptable.
- **Options:** (a) students only, as built; a postdoc's fresh start is a manual step (stop it,
  move its transcript aside, start it), documented in the operations guide; (b) give fixed
  roles generations too (`postdoc-g2`), which changes every place that addresses `postdoc` by
  name (the proxy's identity table, `role:` addressing, hooks, the console).
- **Recommendation:** (a). The plan gives no reason to replace the postdoc, and (b) touches
  many interfaces for a case nobody has asked for. The spec's wording would change to
  "students only" in revision 5. This is my reasoning, not a measurement.
- **Your answer (14 Dec 2026, verbatim):** "Option a"
- **Recorded as:** `replace` stays for students only; a postdoc's fresh start is a manual step, to be documented in the operations guide.

## Q-PING-1. Should Slack pings put agent text in code spans until a webhook test passes?

- **Asked by:** lead coding agent, 2026-12-13 (from the review of specification revision 5,
  finding R5-7).
- **Explanation:** Pings to Slack carry text that agents wrote (R-SHOW renders it). The lab
  sends it with `"parse": "none"` and link unfurling off, so that a bare URL or `@here` in
  agent text stays plain text. The evidence gathered in revision 5 suggests Slack's incoming
  webhooks may still turn bare URLs into links. The setting `pings.slack_code_spans` puts
  agent text inside code spans, where Slack never makes links or mentions. Code spans are
  slightly harder to read.
- **Options:** (a) `true` by default until a test with a real webhook shows `parse: none`
  is honoured, then `false`; (b) `false` by default, accepting that a link in agent text may
  be clickable in Slack until that test.
- **Recommendation:** (a), so the rule fails closed. The specification now says `true`
  (revision 5); the build follows that until you answer. This is my reasoning; no webhook
  was tested.
- **Your answer (14 Dec 2026, verbatim):** "Option a"
- **Recorded as:** `pings.slack_code_spans` = `true` until a test with your real webhook shows `parse: none` is honoured.
- **Outcome (24 Dec 2026):** the test passed with the owner's real webhook: a bare address and an `@here` stayed
  plain text with no preview (D-159). The setting is now `false`, its default in code.

## Q-BACKUP-1. Should the nightly backups also be copied off Perlmutter?

- **Asked by:** lead coding agent, 2026-12-13 (from WP12, `docs/design/backup.qmd`).
- **Explanation:** `serve` writes a dated backup of the lab's state and both the_lab.api stores
  every night to `private/<lab>/backups/` on your Perlmutter home, and keeps 14. They are in
  no git repository. A loss of home (or of the folder) loses the backups with the lab.
- **Options:** (a) leave it during the build; (b) copy the newest backup to your laptop each
  night with `rsync` over SSH, as the plan does for the private repository (Plan L1034).
- **Recommendation:** (a) for the build, (b) before the first real project. The backups hold
  credentials (proxy tokens, the servers' admin login), so the laptop copy must stay private.
- **Your answer (14 Dec 2026, verbatim):** "No"
- **Recorded as:** no copy off Perlmutter.

## Q-ENV-7. Home is 95% full: where should backups live?

- **Asked by:** lead coding agent, 2026-12-13 (from WP12).
- **Explanation:** `myquota` on 13 Dec 2026 showed home at 38.0 of 40.0 GiB (95%), after I
  removed about 0.9 GiB of stray virtual environments that build agents had left in the
  worktrees. The rest is your own files. NERSC grants home quota increases only in "extremely
  unusual circumstances" (NERSC documentation, Global Homes). The spec puts each lab's
  private repository and its nightly backups on home, because home is never purged.
  Fourteen hard-linked backups cost little when little changes, but a real lab's
  `.the_lab/` size is not yet measured. If home fills, `serve`'s durable writes fail.
- **Options:** (a) keep `backups/` on home and free space; (b) move `backups/` to a project
  (CFS) folder, which is not purged; (c) keep it on home and measure at the end of Phase 1.
- **Recommendation:** (c) for the build, and free a few GiB of home before Phase 1 runs
  unattended. This is my reasoning; the real backup size is unmeasured.
- **Your answer (14 Dec 2026, verbatim):** "Save it in the <project account> scratch folder under a khegazy/project
  folder. Where "project" is a stand-in for the project name that the lab is running."
- *The account name is replaced by `<project account>` here, because this repository is public; it is in the untracked `CLAUDE.local.md`.*
- **Recorded as:** read as the group's Community File System (CFS) project folder, which
  exists and is not purged (Perlmutter has no per-project scratch, and scratch is purged).
  A new setting `paths.backup_dir` in each lab's `lab.yaml` (private, so the allocation name
  stays out of the public repository) names `<CFS project folder>/khegazy/<project>/backups`;
  `serve` refuses to start unless that folder and `khegazy/` are mode 700, because backups
  hold credentials. The group folder lets members pass through without listing it.

## Q-BUDGET-1. What does a trial's budget check compare: its share of the job, or the whole job?

- **Asked by:** lead coding agent, 2026-12-13 (from WP9b and its review).
- **Explanation:** Several trials (seeds) share one GPU node's job. Before a job's accounting
  arrives, the lab reserves its whole size (nodes × walltime) against the student's budget. WP9b
  divides that among the job's trials: each trial's reserved size is its share, rounded up, and
  `budget.per_trial` is compared with that share, while `budget.per_batch` is compared with the
  whole job. Since the review, cancelling some trials before they start no longer shrinks what
  the job reserves. One consequence: submitting four seeds and cancelling three leaves one trial
  holding a whole node, without a `per_trial` approval; `per_batch` still bounds the money.
- **Options:** (a) the share, as built, with the spec stating that `per_batch` bounds the money;
  (b) the whole job per trial, more conservative, which charges a one-seed and a four-seed call
  the same per trial and makes `per_trial` approvals more frequent.
- **Recommendation:** (a). The reviewer agrees. This is a judgement about incentives, not a
  measurement.
- **Your answer (14 Dec 2026, verbatim):** "Option a"
- **Recorded as:** the share, as built; the spec states that `budget.approval.per_batch` bounds the money.

## Q-CTRL-1. How does the lab ask an agent to wind down before a `stop`?

- **Asked by:** WP9c builder, 2026-12-13; written up by the lead coding agent.
- **Explanation:** The spec says `stop` winds each agent down before ending it, but names no
  channel. 9c sends a message from the `lab_manager` identity through the_lab.api asking the
  agent to save its work and then `touch ~/.lab/wound_down.<nonce>`. The lab watches for that
  file (without following links) for `stop_grace_minutes`, then ends the container. If the
  message is refused, the agent is ended at once.
- **Options:** (a) the message and nonce file, as built; (b) typing the request into the agent's
  terminal, rejected because a typed Enter can answer a pending permission prompt; (c) a lab
  tool `wound_down` that the agent calls, which needs package 14's tools.
- **Recommendation:** (a) now, and move to (c) when package 14's lab tools exist, because a tool
  call is logged and cannot be confused with an ordinary file.
- **Your answer (14 Dec 2026, verbatim):** "Option A now, and move to option C when package 14's lab tools exist, because a tool call is logged and cannot be confused with an ordinary file."

## Q-CTRL-2. What should the lab do when the login node runs low on memory?

- **Asked by:** WP9c builder, 2026-12-13; written up by the lead coding agent.
- **Explanation:** The watchdog measures free memory as the smaller of the kernel's
  `MemAvailable` and the tightest cgroup limit above the lab manager. On the login node this was
  23.8 GiB (the user slice's 30 GiB limit) while `MemAvailable` was 382.6 GiB. Below the
  configured floor it emits the event `lab.memory_pressure` and does nothing else.
- **Options:** (a) the event only, as built; (b) also pause the newest student; (c) stop it.
- **Recommendation:** (a), then add (b) once the event has been seen in real use, so the
  threshold is set from evidence rather than guessed.
- **Your answer (14 Dec 2026, verbatim):** "You do not need to act automatically if the login node has
  low memory. The agent should determine if they are getting OOMs because of low memory. If
  the login node memory is too low for the agent to work, it can create a temporary
  interactive session with the minimal GPUs needed. Students cannot run jobs on the
  interactive sessions."
- **Recorded as:** (a), the event only; agents see the login node's free memory in `lab_state`. The interactive session is asked in detail in Q-CTRL-7.

## Q-CTRL-3. Should a pause end the agent's container, or freeze it?

- **Asked by:** WP9c builder, 2026-12-13; written up by the lead coding agent.
- **Explanation:** 9c's pause ends the container (SIGTERM, then 10 s) and records the agent
  `paused`. A resume starts it again, and Claude Code resumes its saved conversation. The
  alternative, `podman pause`, freezes the processes in place, but it is unmeasured whether it
  works rootless under podman-hpc, and a frozen container still holds its memory.
- **Options:** (a) end the container, as built; (b) `podman pause` after measuring it on
  Perlmutter.
- **Recommendation:** (a). A pause that frees memory is more useful on a shared login node.
- **Your answer (14 Dec 2026, verbatim):** "Option A"
- **Recorded as:** a pause ends the container, as built.

## Q-CTRL-4. Should the owner's `resume` restart agents one by one?

- **Asked by:** WP9c builder, 2026-12-13; written up by the lead coding agent.
- **Explanation:** When the usage rule unpauses the lab, agents restart staggered, so they do
  not all spend usage at once. The owner's `resume` restarts every paused agent at once, and also
  clears a usage dispute.
- **Options:** (a) all at once, as built; (b) the same stagger as the usage unpause.
- **Related:** a lab-wide `resume` also restarts agents the watchdog stopped as `crash_loop`
  (three deaths in 6 hours). The spec does not say whether it should; 9c restarts them, with a
  fresh death count. The alternative is to restart them only by `resume <agent>`.
- **Recommendation:** (a), because the owner chose the moment; and restart `crash_loop` agents
  only when named, so a lab-wide resume does not bring back an agent that keeps crashing.
- **Your answer (14 Dec 2026, verbatim):** "Option A"
- **Recorded as:** the owner's `resume` restarts all paused agents at once, as built. The related point was not answered; the build follows the recommendation: a lab-wide `resume` does not restart agents stopped as `crash_loop`, which restart only when named (`resume <agent>`).

## Q-CTRL-5. Should a failed `replace` stop the whole lab manager?

- **Asked by:** WP9c reviewer, 2026-12-13; written up by the lead coding agent.
- **Explanation:** When the owner replaces a student, the proxy opens a socket for the new
  student while the lab runs. If that socket cannot be opened (for example a full or broken
  sockets folder), the proxy task fails and `serve` shuts the whole lab down, as a test now
  asserts (issue `added_agent_socket_failure_stops_serve.md`).
- **Options:** (a) stop the lab, as built: a proxy that cannot open sockets is unhealthy; (b)
  refuse only the `replace`, leave the new student stopped, and ping the owner.
- **Recommendation:** (b). One student's socket should not end every other agent's work, and
  the owner can retry the `replace`.
- **Your answer (14 Dec 2026, verbatim):** "Option B"
- **Recorded as:** a `replace` whose socket cannot be opened is refused, the new student stays stopped, and you are pinged; the lab keeps running (to be built; issue `added_agent_socket_failure_stops_serve.md`).

## Q-CTRL-6. Should the usage pause start at 93% instead of 95%?

- **Asked by:** lead coding agent, 2026-12-14, from your Frontier usage test (T7).
- **Explanation:** The lab pauses every agent when any agent's reading reaches
  `usage.pause_at` = 95% of either limit, to leave you the rest (Plan L911). T7 showed that a
  reading is a whole number, and changes only when the session that holds it gets a reply:
  an idle session kept showing 45% while the account rose to 46%, and its next reply jumped
  to 47%. With several agents working, the freshest reading can be a point or two behind the
  account, and the agents keep spending while the lab notices and pauses them.
- **Options:** (a) 93%, as the Frontier test's agent suggested (its suggestion, not tested);
  (b) keep 95% (the plan's number); (c) 95% with the lab's own reading taken as soon as any
  agent reaches 90%, so the pause uses a fresh number.
- **Recommendation:** (a). It costs you 2% of each window and needs no new code. (c) is more
  exact but adds a reading at a busy moment.
- **Your answer (14 Dec 2026, verbatim):** "Option b"
- **Recorded as:** `usage.pause_at` stays 95%.

## Q-SPEC-2. Failed seeds: three details of your rule

- **Asked by:** lead agent, 2026-12-14, after your answer on "Failed seeds" (Q-SPEC-1): "If a
  seed fails (e.g. get's unexpected NaNs) then the trail is a failure and the test should
  end."
- **What I built into the spec:** a challenger seed that fails because of its own code ends
  the test at once, with no rerun.
- **What your rule does not settle**, each with what the build does until you answer:
  1. *A failure that is not the code's fault:* a node crash, a Slurm preemption, a lab
     error. **Rerun once, as before**, because the candidate did nothing wrong. Otherwise:
     end the test too.
  2. *A seed of the current best fails:* the current best is the reference, re-run in the
     same batch. **Rerun once; if it fails again, the candidate is `not_judged`** and the
     owner is pinged, since the reference itself may be broken.
  3. *What the student sees and what it costs:* **`not_judged`, counted against the
     problem's 10 full evaluations, with no alpha spent** (no test was performed, so no
     false acceptance is possible). The student is not told which seed failed or why,
     because the failure pattern could carry hidden information (spec Section 3.4).
     Otherwise: shown as `rejected`, or told "a seed failed" so it can fix its code.
- **Recommendation:** as stated in bold. On item 3, telling the student "a seed failed"
  (one fact, no detail) would help it fix NaNs and leaks at most one bit; I would accept
  that if you want it.
- **Your answer (14 Dec 2026, verbatim):** "As stated"
- **Recorded as:** a failure that is not the code's fault, and any failure of a current-best
  seed, is rerun once; a candidate ended by a failed seed is `not_judged`, counts against
  `budget.problem.full_evals`, spends no alpha, and the student is not told which seed failed
  or why (spec Section 4, R5-37; D-059).

## Q-CTRL-7. The temporary interactive session for an agent short of memory

- **Asked by:** lead agent, 2026-12-14, after your answer to Q-CTRL-2: "If the login node
  memory is too low for the agent to work, it can create a temporary interactive session
  with the minimal GPUs needed. Students cannot run jobs on the interactive sessions."
- **My reading:** an agent whose own work (running tests, building, debugging) runs out of
  memory on the login node may ask the lab for a short Slurm allocation on a compute node,
  and do that work there. It is not for trials: trials still go through `submit_trial`.
  Please correct this if you meant something else.
- **What it would take** (my proposal, not built):
  1. A lab tool `request_workspace(minutes, gpus=1)`: `serve` asks Slurm for an interactive
     allocation in the shared QOS with the fewest GPUs (one GPU is a quarter node), charged
     to the agent's allocation and counted in `jobs.total_max`.
  2. The agent's commands run there in a container like a trial's (no network, read-only
     image), with its clone mounted. Agents cannot run Slurm themselves, so the lab starts
     and ends the allocation; it ends at the time asked or when the agent releases it.
  3. "Students cannot run jobs": the session runs the agent's commands only, never
     `submit_trial`, and nothing it produces counts as a trial result.
- **Questions:** (a) build it as above, after Phase 1; (b) build it only if Phase 1 shows
  agents running short of memory; (c) a different design (please describe).
- **Recommendation:** (b). With two students the estimate stays under the 30 GiB limit, and
  this is a large piece (a new tool, a Slurm allocation the lab manages, a remote container).
  This is my reasoning.
- **Your answer (14 Dec 2026, verbatim):** "Option A"
- **Recorded as:** built after Phase 1 as described: a lab tool `request_workspace`, an
  interactive allocation in the shared QOS with the fewest GPUs, the agent's commands in a
  trial-like container there, never trials (build order, after package 11; D-059).

## Q-CTRL-8. Should an agent paused for filling its folders stay paused after a lab-wide `resume`?

- **Asked by:** lead coding agent, 2026-12-15, from the plan for your answer to Q-ENV-5 (a)
  (`docs/notes/plans/owner_decisions_code.md`, open point 8).
- **Explanation:** Under Q-ENV-5 (a), the watchdog measures each agent's clone and home folders
  and pauses an agent whose folders pass a size or file-count limit. The pause reason is
  `disk`, and you get an `agent.paused` ping. Some pause reasons are "held": a lab-wide
  `resume` leaves those agents paused, and only `resume <agent>` restarts them. Today
  `security` and `usage_dispute` are held. Your answer to Q-CTRL-4 adds `crash_loop`.
  The question is whether `disk` is held too.
- **Options:**
  (a) Held. Only `resume <agent>` restarts the agent, so you decide when, usually after the
  folder has been cleaned. A lab-wide `resume` after a usage pause leaves it alone.
  (b) Not held. A lab-wide `resume` restarts it with the others. If its folders are still over
  the limit, the next watchdog cycle pauses it again, up to 30 minutes later
  (`lab_manager.watchdog_minutes`). In the meantime it keeps writing.
- **Recommendation:** (a). An agent over its limit would otherwise get up to 30 more minutes
  of writing each time you resume the lab. The build goes ahead on (a) until you answer.
- **Your answer (15 Dec 2026, verbatim):** "If an agent goes past its folder size, then the agent should clean up and remove some folders, rather than sitting idly and doing nothing. Therefore, the agent should be resumed and made to make space."
- **Recorded as:** neither option as written. An agent whose clone and home pass a folder
  limit keeps running and is made to free space:
  - it is told, on its next tool call and in `lab_state`, its measured size and the limits;
  - its `submit_trial` is refused until it is under them;
  - it is measured again every 30 s until it is under them;
  - you get a non-urgent notice when the limit is passed and when it is cleared.
  A pause only as a safety backstop is asked as Q-CTRL-9. Plan
  `owner_decisions_code.md`, revision 2.

## Q-CTRL-9. A safety backstop for an agent that keeps filling its folders

- **Asked by:** lead coding agent, 2026-12-15, after your answer to Q-CTRL-8.
- **Explanation:** As you asked, an agent past its folder limit keeps running, is told to
  free space, and cannot submit trials until it does. An agent that ignores this, or a
  runaway process in its container, could still go on writing, toward the scratch quota that
  the whole lab shares.
- **Options:**
  (a) **Backstop pause.** At twice either limit (by default 20 GiB or 400 000 files), the
  agent is paused as `disk` and you get an urgent ping. The pause is not held, so a lab-wide
  `resume` restarts the agent, which is then told again to clean up.
  (b) **No backstop.** You get only the non-urgent notice, and you decide what to do.
- **Recommendation:** (a). It stops only a writer that has ignored the request, and it
  follows your answer that a paused agent should be resumed to clean up. The build goes ahead
  on (a) until you answer.
- **Your answer (15 Dec 2026, verbatim):** "option a, add the backstop"
- **Recorded as:** built as (a): at twice either folder limit the agent is paused as `disk`
  with an urgent ping; the pause is not held (plan `owner_decisions_code.md`, revision 2, item 5).

## Q-REH-4. May the build run S5 after the rehearsal?

- **Asked by:** the planner of the dress rehearsal, 15 Dec 2026. The build order says the build
  stops and asks before S5.
- **Why it is asked:** S5 is one job in the shared QOS (part of a node), about 0.08 node-hours, to
  measure the memory a step gets there.
- **Options:** (a) yes, right after the rehearsal's cleanup. (b) Later, before the test lab is
  started with the token.
- **Recommendation:** (a).
- **Meanwhile:** S5 is not run.
- **Your answer:**
- **Answered 2026-12-16:** "yes". S5 runs as the site test
  `tests/site/test_submission_site.py::test_s5_a_batch_of_two_in_the_shared_qos_gets_the_memory_its_steps_ask_and_is_charged_half_a_node`
  (one shared-QOS job of two trials); its result goes into `docs/sites/perlmutter.qmd`.

## Q-UI-4. Where does the W&B key live during a sync?

- **Asked by:** the plan `plans/experiment_pages.md` (console pages, dashboard, summaries, meetings, W&B), 15 Dec 2026.
- **Options, with the recommendation marked:**

- (a) Only inside the lab's own sync container, which mounts only the staged run, with a project-scoped service-account key. **Recommended.**
- (b) On the login node, with the sync run there. The key never enters a container, but the parser of trial-written files runs with your rights next to the lab.
- (c) A no-network container converts the run to numbers, and the login node uploads them. Safest, but more code, and it depends on W&B's undocumented file format.

- **Meanwhile:** work proceeds on the recommended option.
- **Your answer:**
- **Answered 2026-12-16** (in chat, after the options were restated as A, B and C with their risks):
  **C, the lab uploads its own numbers.** From the login node, with the W&B Python library, the lab uploads each
  visible trial's curves from `out/train_log.jsonl` (through the bounded `series` read), the lab-measured scores,
  charges and settings; the run id comes from the trial id. No trial-written W&B file is parsed, and the key enters
  no container. A (the trial's own files synced in a lab container, the design first approved) and B (the same sync
  on the login node) were not chosen. The run's address is computed from the settings and never stored where agents
  read (`result.json`). Plan `plans/experiment_pages.md`, Revision 1, R11 and Track C.

## Q-SEC-1. The Claude credentials: the agents' token, the lab's usage reading (C-23), and the first test turn

- **Asked by:** lead coding agent, 2026-12-13; merged with Q-PLAN-4 item C-23 on
  2026-12-14 at your request ("Combine this with Q-SEC-1 if that makes sense and give me step
  by step instructions. I do not want to have to resume the agents. The point here is that
  they are paused and restarted without me so they can work autonomously.").
- **Why they belong together:** both are about which Claude login the lab uses. The agents
  in containers need a token (they cannot use your login, which lives in your home folder,
  never mounted into a container). The lab itself, outside every container, needs a reading
  of your plan's usage to pause agents at 95% of your limits and restart them when the
  limits reset.
- **What is decided by your answer:** agents must restart without you. As built, they
  already do so whenever the lab's own usage reading shows both limits below 95%; it takes
  that reading every 15 minutes during a pause (spec Section 2.3, usage rule 3). The open
  risk is that the reading fails: Claude Code's documentation says a `claude setup-token`
  token does not receive the usage report by default (issue
  `usage_reading_needs_profile_scope.md`; quoted from a summary of the page, not yet
  checked verbatim). Then nothing would restart the agents.
- **The plan, step by step:**
  1. **You make the agents' token.** On a Perlmutter login node, run `claude setup-token`.
     It prints a web address; open it on your laptop, log in, and paste the code it shows
     back into the terminal. It then prints a token, valid for one year.
  2. **You store the token where only you can read it.** Run:
     ```
     mkdir -p ~/projects/autoresearch/private/secrets
     chmod 700 ~/projects/autoresearch/private/secrets
     (umask 077; cat > ~/projects/autoresearch/private/secrets/claude_token)
     ```
     Paste the token, press Enter, then Ctrl-D. (Typing it this way keeps it out of your
     shell history.) The lab refuses a token file that anyone but you can read.
  3. **Nothing to do for the lab's usage reading (C-23 option (a)).** The lab manager runs
     as you, outside every container, so it can take the reading with your own Claude
     login, which is already set up on Perlmutter (you use Claude Code there) and is
     shared by all login nodes through your home folder. Your login never enters a
     container.
  4. **You approve one supervised test turn**, run by me in this session, using your
     subscription for a few thousand tokens:
     - proof S12: one agent container with the token, one prompt, one tool call, then
       stop;
     - proof S13: the four checks of `plans/usage_reading.md`, Section 5: whether
       `claude -p /usage` returns the usage (your login, then the token); whether an agent's
       status line gets `rate_limits` with the token; whether the transcript's time marks
       each reply; and one reading through a small session of the lab's own.
  5. **I finish the automatic restart from what S13 shows.** Your Frontier test (T7, 13 Dec)
     showed that usage can be read only through the status line of a running session, and
     changes only when that session replies. So the lab's own reading will be either
     `claude -p /usage` with your login, if S13 shows it works, or a small session of the
     lab's own, with every tool disabled, that the lab sends a one-word message whenever it
     needs a reading (`plans/usage_reading.md`, Section 3). The limit names are now known
     from T7: `five_hour` and `seven_day`. I also propose a fallback, so a failed reading cannot leave the
     lab paused: each good reading the lab takes itself includes the time each limit
     resets (T7 confirmed the field, `resets_at`), so if later readings fail, the lab restarts the agents, one at a time, after
     the last reset time it read, and tries the reading again. Only if no reading has
     worked for a whole day does it ping you. This fallback trusts only readings the lab
     took itself, never the agents' files.
  6. **Later, before week-long runs (optional):** a separate Claude seat for the agents
     (option (b) below), so their usage and a leaked token never touch your own seat.
- **Options for the token:** (a) as above; (b) a separate Claude account or seat for
  agents; (c) defer S12.
- **Options for the usage reading (C-23):** (a) your own login, as in step 3; (b) the
  separate seat's full login; (c) no lab reading, so every restart is yours (ruled out by
  your answer).
- **Recommendation:** token (a) and reading (a) now, with the fallback of step 5; (b) for
  both before week-long runs, because a token inside a container with internet access is
  the one secret the container walls cannot protect.
- **What I need from you:** steps 1 and 2, and "yes" to step 4.
- **Your answer (14 Dec 2026, verbatim):** "I will try to create a new account and provide
  keys for that account. Wait on this until I can create the account."
- **Status:** waiting for you. Read as option (b) for the token, and for the usage reading
  too: the lab should read the new account's usage, not your own. S12, S13 and the short S2
  wait until you provide the keys; no work depends on them before package 3b-2.
- **16 Dec 2026:** you did steps 1 and 2 (the token file is in place, readable only by you). Asked in chat:
  which account the token belongs to, how the lab should read that account's usage, and "yes" to step 4.
- **Answered 2026-12-16 (in chat, verbatim):** "Yes for step 4 / The key is from my personal account which is
  already logged in. / You can run S2 and S9 when you're ready"
- **Recorded as:** token option (a), your own account, in `private/secrets/claude_token`; usage reading option (a),
  your own login, as in step 3, so no second login is needed. The separate seat (option (b)) is not made for now. S12
  and S13 run supervised in the build session; S2 and S9 are approved to run when the build is ready, without asking
  again (this lifts the hold recorded under Q-PLAN-5 item 1). Impact you accepted, told in chat before the answer:
  the agents' use counts against your own limits, S9 may take the account up to the lab's 95% pause of the five-hour
  and weekly limits, and a leaked token reaches your own account until revoked.

## Q-TEST-1. Who sets the test lab's hidden cases?

- **Asked by:** planning agent of Phase 1 completion, 2026-12-15 (`plans/phase1_completion.md`
  Section 7).
- **Why it is asked:** `hidden_cases.yaml` and `docs/design/test_problem.qmd` Section 2 say the
  stand-in professor sets the hidden frequency and amplitude ranges. The spec keeps every piece of
  hidden material away from the stand-in, because it is an agent under the visibility rule and it
  types into the postdoc's session.
- **Options:** (a) the lead agent fixes the ranges and the number of cases now, by a rule written
  before any result is seen, and commits them to the private repository; the stand-in never sees
  them. (b) You set them yourself (about 10 minutes). (c) The stand-in sets them through a form,
  so it knows the answer key.
- **Trade-offs:** (a) is fast and keeps the wall, but the builder chooses the test it is judged
  by. (b) avoids that at a small cost of your time. (c) opens a leak the wall proofs would have to
  accept.
- **Recommendation:** (a) for Phase 1, which tests the machinery; (b) before the graduation run.
- **Meanwhile:** the build writes the ranges as in (a).
- **Decided by the lead agent, 16 Dec 2026**, on your instruction of 16 Dec 2026 (verbatim): "Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me." (a) for Phase 1, which tests the machinery, not the judgement; it is already built. Before the graduation run, setting the cases yourself (b) is listed as an owner action, since then the builder must not choose its own test.
- **Outcome, 24 Dec 2026: option (b) is built; the owner's review is pending.** At the owner's request an independent
  agent, not the lead, chose the hidden case set `full-v2`. It committed its rule to the private `hidden_cases.yaml`
  before it drew the cases and before any measurement, then drew the set, measured the planted methods again and set their
  bounds by a rule stated beforehand. A second independent agent, also asked for by the owner, reviewed the rule's commit
  order, reran the draw (identical, byte for byte), checked the planted bounds against their rule, checked the walls, and
  corrected the pages that still said the stand-in sets the hidden ranges, that they were not set, or that the owner must
  still set them. The lead did not choose the set and does not read it; the stand-in and the lab's agents cannot reach it.
  The earlier set `full-v1` (option (a)) stays in the private repository only because earlier score records name it. The
  reviewer left items for the owner alone, in `<pa>/private/owner_review/Q-TEST-1_review.md`; Q-TEST-1 is closed once the
  owner has read them (D-161).

## Q-WAKE-1. How are agents kept moving: a `/loop` interval, or the lab's own wake-up?

- **Asked by:** planning agent of Phase 1 completion, 2026-12-15.
- **Why it is asked:** the plan says the launcher types `/loop` once at start "with an interval you
  choose", and agents wait with a background `the-lab wait`. No interval was chosen, and today an
  agent's session starts with no prompt at all, so it would sit idle.
- **Options:** (a) no `/loop`: every start and resume carries a prompt, agents wait in the
  background, and the lab resumes an idle agent with a message when something addressed to it
  happens (a trial ends, a message, an answer or approval arrives). (b) As (a), plus `/loop` every
  60 minutes as a safety net. (c) `/loop 15m` (the_lab.api's default) and no lab wake-up.
- **Trade-offs:** (a) spends a turn only when something happened, but relies on new lab code and on
  S2. (b) costs about 24 turns per agent per day even when idle (estimate). (c) is simplest, costs
  about 96 turns per agent per day, and reacts up to 15 minutes late.
- **Recommendation:** (a), with (b)'s interval as a `lab.yaml` setting that is off by default; turn
  it on if S2 shows a missed wake-up.
- **Meanwhile:** the build makes (a)'s first prompt and wake-up, which every option needs.
- **Decided by the lead agent, 16 Dec 2026**, on your instruction of 16 Dec 2026 (verbatim): "Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me." (a), with the 60-minute `/loop` safety net as a `lab.yaml` setting that is off. It is the only option that spends a turn only when something happened; S2 (approved) checks for missed wake-ups, and the setting is turned on if it finds one.

## Q-FLOW-1. Should Phase 1 already replace a student with a fresh agent at each approach end?

- **Asked by:** planning agent of Phase 1 completion, 2026-12-15.
- **Why it is asked:** your rule (D-049, D-050) gives a fresh student at every approach end,
  starting from the problem's handoff note. The spec puts `write_handoff` in Phase 3, and as built
  a student whose approach ended may stop and nothing replaces it, so a day-long S9 would leave
  both students idle after their first approach.
- **Options:** (a) bring `write_handoff` and the automatic replacement forward into Phase 1. (b)
  Phase 1 students keep their session across approaches, and the Stop gate holds them to start a
  new one. (c) One approach per student; the test ends there.
- **Trade-offs:** (a) costs about a day of coding and tests your real rule. (b) tests a flow the
  lab will not use. (c) is cheapest but leaves S9 mostly idle.
- **Recommendation:** (a).
- **Meanwhile:** the build does (a).
- **Decided by the lead agent, 16 Dec 2026**, on your instruction of 16 Dec 2026 (verbatim): "Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me." (a). It is your own rule (D-049, D-050); (b) tests a flow the lab will not use and (c) leaves S9 idle. Already built.

## Q-BUDGET-2. When a hidden seed is rerun, should the agents' budget counters move?

- **Asked by:** planning agent of Phase 1 completion, 2026-12-15 (from the lab tools review,
  `plans/wp14_part2.md`).
- **Why it is asked:** a failed hidden seed is rerun once and charged to the problem pool. A student
  watching `lab_state` sees the pool rise, which tells it that a hidden run failed.
- **Options:** (a) agents see each candidate charged at its reserved size only, which never
  changes; the lab's own counters still charge the rerun. (b) Reruns are left out of every counter
  an agent sees. (c) Accept the signal.
- **Trade-offs:** (a) and (b) hide the signal, so the pool agents see can be slightly below the true
  spend. (c) leaks one bit per failed hidden seed.
- **Recommendation:** (a): agents already see hidden runs only at their reserved size (spec
  Section 2.5, "Who pays").
- **Meanwhile:** the build does (a).
- **Decided by the lead agent, 16 Dec 2026**, on your instruction of 16 Dec 2026 (verbatim): "Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me." (a). Agents already see hidden runs at their reserved size only (spec Section 2.5), so counting a rerun would be the one exception that leaks. Already built.

## Q-STAT-3. May the acceptance rule refuse a candidate whose seeds barely differ?

- **Asked by:** the adversarial check of 15 Dec 2026 (Section 6, Q2).
- **Why it is asked:** the rule needs seed-to-seed variation to judge an improvement. It refused
  only *exactly* identical seeds. A method that ignores its seed but has rounding noise (seeds
  differing in the 15th digit) was accepted on any improvement above `delta`.
- **Options:** (a) keep exact equality. (b) Refuse when an arm's seed-to-seed spread is below a
  relative tolerance (1e-9 of its mean log score).
- **Trade-offs:** (a) adds no setting, and rounding noise passes as real variation. (b) adds one
  constant; a truly noise-free method is refused and needs a rule made for it.
- **Recommendation:** (b).
- **Meanwhile:** the build does (b); the constant is one line in `acceptance.py`.
- **Decided by the lead agent, 16 Dec 2026**, on your instruction of 16 Dec 2026 (verbatim): "Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me." (b), already built (`acceptance.SEED_SPREAD_RTOL = 1e-9`). Float64 rounding noise in a mean log score is at most a few hundred times 1e-16, and a real training run's seed-to-seed spread is 1e-4 or more (comment in `acceptance.py`), so the tolerance lies far from both; a float32 method (noise near 1e-7) is not refused.

## Q-STAT-4. Must both arms of the acceptance test have the same number of seeds?

- **Asked by:** the adversarial check of 15 Dec 2026 (Section 6, Q5).
- **Why it is asked:** simulation (400 000 draws per case) showed that with 2 seeds against 8 and
  equal spreads the rule accepts a no-better candidate about 1.7 times as often as its stated
  level. With equal counts it stays at or below the level (0.84 times at 4 against 4).
- **Options:** (a) refuse unequal counts: a failed hidden seed must be rerun before a verdict.
  (b) Allow them and document the excess.
- **Recommendation:** (a).
- **Meanwhile:** the build does (a).
- **Decided by the lead agent, 16 Dec 2026**, on your instruction of 16 Dec 2026 (verbatim): "Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me." (a). The simulation showed unequal counts exceed the stated level by about 1.7 times, and equal counts stay within it; a rerun of the failed seed is cheap. Already built.

## Q-TEST-2. How are a candidate's hidden runs laid out: one run per seed, or one per case and seed?

- **Asked by:** the adversarial check of 15 Dec 2026 (Section 6, Q3), about item G1 of
  `plans/phase1_completion.md`.
- **Why it is asked:** a candidate is judged on every hidden case with every seed. The plan makes
  one run per seed that trains on each case in turn. The alternative is one run per (case, seed),
  packed several to a GPU in turn inside one job per arm.
- **Options:** (a) one run per seed looping over the cases: a new contract for the trial launcher
  and the evaluator; if one case fails, every case of that seed is rerun. (b) One run per (case,
  seed) in one job per arm: the evaluator and the override path stay as they are; a failed case is
  rerun alone; the job script changes to run several trials per GPU in turn.
- **Recommendation:** decide after a short prototype of (b); neither planner nor reviewer is
  confident which needs less new code. Both keep your rule "each arm is one job".
- **Meanwhile:** the candidates track starts with that prototype.
- **Decided by the lead agent, 16 Dec 2026**, on your instruction of 16 Dec 2026 (verbatim): "Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me." (b), one run per (case, seed), all runs of an arm in one job: decided after the prototype and built in round 1 (decision D-066), keeping your rule that each arm is one job.

## Q-TEST-3. May the test settings (such as `delta`) change while a candidate is being evaluated?

- **Asked by:** the adversarial check of 15 Dec 2026 (Section 6, Q4).
- **Why it is asked:** the stand-in professor sets the test thresholds after the baseline is
  measured, through a form. If the form may be used later too, a candidate could be nominated under
  one rule and judged under another.
- **Options:** (a) refuse the form until every candidate has a verdict. (b) Apply a change to
  later nominations only, so two rules can be live at once.
- **Recommendation:** (a).
- **Meanwhile:** the build does (a).
- **Decided by the lead agent, 16 Dec 2026**, on your instruction of 16 Dec 2026 (verbatim): "Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me." (a). Judging a candidate under a rule other than the one it was nominated under would make verdicts inconsistent; (b) needs two live rules. Already built.

## Q-TEST-4. What is the smallest `acceptance.delta` the lab accepts?

- **Asked by:** the adversarial review of the console, 15 Dec 2026.
- **Why it is asked:** the full scores that students see are rounded to `delta` (in units of the
  log score), so that a student cannot read small changes of the hidden score. The settings only
  required `delta > 0`. Whoever sets it (the stand-in professor through its form, in the test
  lab) could set a value such as 1e-300, and the rounded score would then be the exact score.
- **Options:** (a) a fixed lower bound in the code, 1e-3 (a score step of about 0.1%). (b) A
  lower bound that is a setting of the private repository. (c) No bound; trust whoever sets it.
- **Trade-offs:** (a) is one constant and cannot be lowered by an agent; a project that needs a
  finer step needs a code change. (b) adds a key that only the owner can change. (c) leaves the
  rounding dependent on the stand-in's care.
- **Recommendation:** (a).
- **Meanwhile:** the build does (a); the constant `DELTA_MIN` is one line.
- **Decided by the lead agent, 16 Dec 2026**, on your instruction of 16 Dec 2026 (verbatim): "Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me." (a), `DELTA_MIN = 1e-3`, already built. It keeps the rounding of hidden scores from being switched off by whoever sets `delta`; a project that needs a finer step changes one constant.

## Q-CONSOLE-1. May the stand-in professor decide requests whose content it may not see?

- **Asked by:** the adversarial review of the console, 15 Dec 2026.
- **Why it is asked:** requests to change the evaluation, the acceptance criteria or the ranking
  contain hidden facts, so the stand-in's pages hide their proposals (an agent may not see them).
  The spec says of these three kinds: "approval closes the request, and the owner carries out the
  change". It does not say who may approve. As first built, the stand-in could approve, reject or
  send them back without seeing them.
- **Options:** (a) only your console can decide these three kinds; the stand-in's console refuses.
  (b) The stand-in may decide them blind.
- **Trade-offs:** (a) means such a request waits for you even in the test lab, where the stand-in
  otherwise plays your part. (b) lets an agent close a request about the hidden evaluation that
  it cannot read, and you must carry out the change anyway.
- **Recommendation:** (a).
- **Meanwhile:** the build does (a).
- **Decided by the lead agent, 16 Dec 2026**, on your instruction of 16 Dec 2026 (verbatim): "Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me." (a). An agent may not decide what it may not read, and you carry out such changes anyway. Already built.

## Q-BUDGET-3. Should the site budget check, as agents see it, count the real cost of hidden runs?

- **Asked by:** the adversarial reviews of 15 Dec 2026 (`issues/hidden_run_timing_paths.md`,
  item 2).
- **Why it is asked:** agents see a candidate at its reserved size only (Q-BUDGET-2). The check
  against the site's whole budget is different: it uses the measured charges of every run,
  including hidden runs and their reruns, because it guards real node-hours. Near the end of the
  budget, the moment at which students' trials start being refused therefore depends on how the
  hidden runs went.
- **Options:** (a) keep the real charges in the site check and accept this as a known, small
  leak (it shows only near exhaustion). (b) Use reserved sizes in what agents are told and keep a
  second, real check that pauses the lab and tells only you. (c) Use reserved sizes only.
- **Trade-offs:** (a) needs no code. (b) closes the leak and needs a second gate and an owner
  event. (c) closes the leak and can overspend the allocation by the difference.
- **Recommendation:** (a) for Phase 1, (b) before a lab runs with a tight budget.
- **Meanwhile:** the build does (a).
- **Decided by the lead agent, 16 Dec 2026**, on your instruction of 16 Dec 2026 (verbatim): "Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me." (a) for Phase 1, (b) before any lab runs with a tight budget. The leak shows only near budget exhaustion, and the Phase 1 test budget (50 node-hours) is far above what the test needs. The (b) work is noted in `issues/hidden_run_timing_paths.md`, item 2.

## Q-TEST-5. Should the stand-in professor's reading material leave out the known fix for the test problem?

- **Asked by:** the lead agent, 15 Dec 2026, from the test-lab track's report.
- **Why it is asked:** the stand-in gets copies of the user-facing parts of the build plan. One
  section ("The test problem and graduation") names the method that is known to fix the test
  problem (multi-scale Fourier features). The stand-in's role file forbids hinting at it, but an
  agent that knows the answer can leak it in how it judges or words things, and the test of the
  lab is whether the students find it.
- **Options:** (a) remove that section from the stand-in's copy. (b) Keep it and rely on the role
  file.
- **Recommendation:** (a).
- **Meanwhile:** the build does (a); the generator script in the private test lab keeps the list
  of sections, so putting it back is one line.
- **Decided by the lead agent, 16 Dec 2026**, on your instruction of 16 Dec 2026 (verbatim): "Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me." (a). The test of the lab is whether the students find the fix; a stand-in that knows it can hint without meaning to. Already built; restoring the section is one line.

## Q-FLOW-2. What becomes of a replaced student's trials, requests and questions?

- **Asked by:** the lead agent, 15 Dec 2026, from the second sessions track.
- **Why it is asked:** a student is replaced by a fresh one at each approach end (Q-FLOW-1), and
  you can replace one with the `replace` command. Decisions D-049 and D-050 do not say what
  happens to what the old student left: trials still queued or running, requests waiting for an
  answer, and open questions. Today nothing is done: the trials run on under the old id, the
  requests and questions stay open for an agent that no longer exists, and the successor sees none
  of them.
- **Options:** (a) trials run on and stay charged to the approach; open requests and questions are
  closed with the reason "agent replaced", and the postdoc is told. (b) Everything moves to the
  successor, which answers for it. (c) Leave it as it is.
- **Trade-offs:** (a) leaves nothing addressed to a dead agent, and a fresh student starts clean,
  which is the purpose of the replacement. (b) keeps continuity and hands a fresh agent work it
  has no context for. (c) leaves stale items in "Needs you" and in the postdoc's view.
- **Recommendation:** (a).
- **Meanwhile:** (c), unchanged; both replacement paths share one code path, so the change is in
  one place.
- **Decided by the lead agent, 16 Dec 2026**, on your instruction of 16 Dec 2026 (verbatim): "Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me." (a): a replaced student's trials run on and stay charged to the approach; its open requests and questions are closed with the reason "agent replaced", and the postdoc is told. A fresh student is meant to start clean, and nothing should stay addressed to an agent that no longer exists. Not yet built: the change is in the one replacement path, `Control.replace` (to do, with a test).

- **Your follow-up (16 Dec 2026, in chat, verbatim):** "Why would an agent be replaced before its trials are
  finished? Shouldn't this only happen after it is finishd with an approach and thus all the trials would be done?"
- **Recorded as:** yes for the automatic replacement. Two gaps allowed it early, and both are being closed: a
  closing report is refused while any of the approach's trials is unsettled, and the automatic replacement waits
  while the student has any unsettled trial (this covers a report rejected while trials still run). Only your own
  `replace` command, for a stuck or misbehaving agent, can still replace a student mid-trial; (a) above applies to
  that case.

## Q-REH-1. Where does the dress rehearsal's private repository live?

- **Asked by:** the planner of the dress rehearsal, 15 Dec 2026 (`plans/dress_rehearsal.md`,
  Section 9). The rehearsal is a real `serve` on Perlmutter with scripted agents and no token.
- **Why it is asked:** `serve` reads the token from the folder beside the private repository, so
  the place decides which token slot the rehearsal's placeholder token occupies.
- **Options:** (a) on scratch, in the rehearsal's own folder (mode 700), with its own secrets
  folder and site file; removed whole afterwards. (b) Under the private folder on home, as the
  development guide says; the placeholder then sits in your token slot during the rehearsal and
  the site file is shared. (c) Run the rehearsal on the test lab itself.
- **Trade-offs:** (a) departs from the guide's rule that private repositories live on home, and a
  copy of the hidden cases is on scratch for the day. (b) follows the rule and touches your token
  slot and site file. (c) leaves the cast, the notebook and the server history behind for the
  real run.
- **Recommendation:** (a).
- **Meanwhile:** the build does (a).
- **Decided by the lead agent, 16 Dec 2026**, on your instruction of 16 Dec 2026 (verbatim): "Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me." (a), as the rehearsal ran (15 Dec 2026): on scratch, removed afterwards, so your token slot and site file were never touched.

## Q-REH-2. How does the rehearsal end a usage pause?

- **Asked by:** the planner of the dress rehearsal, 15 Dec 2026.
- **Why it is asked:** one recovery case is "usage at 95%". With the placeholder token the lab's
  own usage reading refuses to run, so only your `resume` could end the pause.
- **Options:** (a) no lab reading, and `resume` ends the pause: no new code; shows the pause but
  not the lab's own reading or the staggered restart. (b) A new private-only setting,
  `usage.probe_command`, accepted only with the placeholder token, which runs a fake probe
  session: about 30 lines; shows the whole rule through the real tmux and status-line script.
- **Trade-offs:** (b) adds a second rehearsal-only setting to the lab's code, under the same guard
  as `lab_manager.agent_command`.
- **Recommendation:** (b).
- **Meanwhile:** the build does (b).
- **Decided by the lead agent, 16 Dec 2026**, on your instruction of 16 Dec 2026 (verbatim): "Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me." (b), as built and run in the rehearsal.

## Q-REH-3. May the shared QOS be turned off in the site file until S5 is measured?

- **Asked by:** the planner of the dress rehearsal, 15 Dec 2026.
- **Why it is asked:** the site file sends every job of 1 or 2 trials to the shared QOS, whose
  memory behaviour for a part-node job is not measured (`issues/shared_qos_step_memory.md`). That
  includes the lab's own rerun of a hidden seed, which is often 1 or 2 runs.
- **Options:** (a) remove `qos.shared` from the private site file now; such batches then run in
  the debug QOS and are charged a whole node. (b) Keep it and rely on every batch having 3 or more
  trials, which cannot be guaranteed.
- **Recommendation:** (a), undone after S5.
- **Meanwhile:** the rehearsal's own site file has it off. Your site file is unchanged; I will
  not edit it without your answer.
- **Decided by the lead agent, 16 Dec 2026**, on your instruction of 16 Dec 2026 (verbatim): "Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me." Overtaken by S5 (16 Dec 2026, D-071): the shared QOS was measured and works, so it does not need to be turned off. Your site file stays unchanged, with the shared QOS on; `node_memory_gib` must stay at 224.

## Q-UI-1. What is an "experiment"?

- **Asked by:** the plan `plans/experiment_pages.md` (console pages, dashboard, summaries, meetings, W&B), 15 Dec 2026.
- **Options, with the recommendation marked:**

- (a) An approach, with per-seed tables per configuration inside it. **Recommended**: it carries the summary's "done, doing, why, findings", and it matches the_lab.api's idea-and-experiments structure.
- (b) A configuration (one `submit_trial` setting over several seeds) as its own page. Each would then need its own prose, through a new `submit_trial` argument and a findings tool.
- (c) A batch. A packing detail; it mixes unrelated calls.
- (d) A trial. One seed; no table.

- **Meanwhile:** work proceeds on the recommended option.
- **Decided by the lead agent, 16 Dec 2026**, on your instruction of 16 Dec 2026 (verbatim): "Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me." (a), an approach with per-seed tables per configuration, as built. It is where the summaries live and matches the_lab.api's idea-and-experiments structure.

## Q-UI-2. Mean and SD on which scale?

- **Asked by:** the plan `plans/experiment_pages.md` (console pages, dashboard, summaries, meetings, W&B), 15 Dec 2026.
- **Options, with the recommendation marked:**

- (a) Arithmetic only.
- (b) Arithmetic for every measure, plus a mean and SD of log score row for the primary score, the scale the acceptance rule uses. **Recommended.**
- (c) Log only. Harder to read.

- **Meanwhile:** work proceeds on the recommended option.
- **Decided by the lead agent, 16 Dec 2026**, on your instruction of 16 Dec 2026 (verbatim): "Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me." (b), as built: arithmetic mean and SD for every measure, plus the log-score row for the primary score, the scale the acceptance rule judges on.

## Q-UI-5. A direction now?

- **Asked by:** the plan `plans/experiment_pages.md` (console pages, dashboard, summaries, meetings, W&B), 15 Dec 2026.
- **Options, with the recommendation marked:**

- (a) Wait for Phase 3; the dashboard says "not set".
- (b) A console form for you to write a `Direction` record now, shown on the dashboard. **Recommended**: one action and an existing record. Problems are linked to it later, in Phase 3.

- **Meanwhile:** work proceeds on the recommended option.
- **Decided by the lead agent, 16 Dec 2026**, on your instruction of 16 Dec 2026 (verbatim): "Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me." (b), as built: a console form for your `Direction` record.

## Q-UI-6. A list of future ideas now?

- **Asked by:** the plan `plans/experiment_pages.md` (console pages, dashboard, summaries, meetings, W&B), 15 Dec 2026.
- **Options, with the recommendation marked:**

- (a) Show only what exists: handoff `next_ideas`, the derived revisit list, proposed approach notes.
- (b) Also bring the Phase 2 idea-note tools forward without the similarity check, with a console form for you. **Recommended.**

Sub-question: should digits be allowed in idea text? Recommended: yes, as in approach notes, since ideas are plans, not results.

- **Meanwhile:** work proceeds on the recommended option.
- **Decided by the lead agent, 16 Dec 2026**, on your instruction of 16 Dec 2026 (verbatim): "Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me." (b), as built, with digits allowed in idea text (ideas are plans, not results; Q-UI-11).

## Q-UI-7. Build `call_meeting` and `write_synthesis` now?

- **Asked by:** the plan `plans/experiment_pages.md` (console pages, dashboard, summaries, meetings, W&B), 15 Dec 2026.
- **Options, with the recommendation marked:**

- (a) Keep them in Phase 3 and show threads with summaries now. **Recommended**: meetings need rounds, deadlines, invitee rules, the skeptic's critique and board writes with versioned retries, which is several hundred lines and a real-server test.
- (b) Build them now. Delays the rest of this work.

- **Meanwhile:** work proceeds on the recommended option.
- **Decided by the lead agent, 16 Dec 2026**, on your instruction of 16 Dec 2026 (verbatim): "Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me." (a): meetings stay in Phase 3; threads with summaries are shown now.

## Q-UI-8. Summaries of today's threads?

- **Asked by:** the plan `plans/experiment_pages.md` (console pages, dashboard, summaries, meetings, W&B), 15 Dec 2026.
- **Options, with the recommendation marked:**

- (a) A factual header from records only.
- (b) Header, plus a one-paragraph summary required when the postdoc closes a request (`reply_request(close=True, summary=...)`), with typed digits refused. **Recommended.**

- **Meanwhile:** work proceeds on the recommended option.
- **Decided by the lead agent, 16 Dec 2026**, on your instruction of 16 Dec 2026 (verbatim): "Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me." (b), as built: the postdoc writes a closing summary, with typed digits refused.

## Q-UI-9. Token use per agent?

- **Asked by:** the plan `plans/experiment_pages.md` (console pages, dashboard, summaries, meetings, W&B), 15 Dec 2026.
- **Options, with the recommendation marked:**

- (a) Defer. **Recommended.** Only account-wide percentages are trustworthy today.
- (b) Show each session's self-reported cost estimate from the status line, labelled "agent-reported".

Tell us what "token use" should mean for you: share of the account's limits, or cost per session.

- **Meanwhile:** work proceeds on the recommended option.
- **Decided by the lead agent, 16 Dec 2026**, on your instruction of 16 Dec 2026 (verbatim): "Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me." (a), defer: only account-wide percentages are trustworthy today. What "token use" should mean for you is asked again when it is built (Phase 2).

## Q-UI-10. How strict is the summary rule?

- **Asked by:** the plan `plans/experiment_pages.md` (console pages, dashboard, summaries, meetings, W&B), 15 Dec 2026.
- **Options, with the recommendation marked:**

- (a) Gates only: summary due after each settled batch, before the next submit, candidate or report.
- (b) Gates, plus the Stop gate after each submission. **Recommended**: the page then always says what is running and why.
- (c) Also a summary at least every 24 hours while trials run. Mostly redundant with (b).

- **Meanwhile:** work proceeds on the recommended option.
- **Decided by the lead agent, 16 Dec 2026**, on your instruction of 16 Dec 2026 (verbatim): "Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me." (a), gates only, as built (D-070): the Stop gate version could loop without end and keep agents running during a usage pause.

## Q-UI-11. May students type numbers in summaries and ideas?

- **Asked by:** the adversarial review of `plans/experiment_pages.md`, 15 Dec 2026 (Revision 1 there).
- **Options, with the recommendation marked:** (a) Yes, shown as "written by the student, not checked by the lab". **Recommended.** (b) No: add placeholders for settings.
- **Meanwhile:** work proceeds on the recommended option.
- **Decided by the lead agent, 16 Dec 2026**, on your instruction of 16 Dec 2026 (verbatim): "Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me." (a), as built: students may type numbers, shown as "written by the student, not checked by the lab". Closing summaries of requests still refuse typed digits.

## Q-UI-12. Who sees the direction and the ideas?

- **Asked by:** the adversarial review of `plans/experiment_pages.md`, 15 Dec 2026 (Revision 1 there).
- **Options, with the recommendation marked:** (a) You only. (b) The postdoc sees the direction and all open ideas; students see the ideas of their problem. **Recommended**, so the lab acts on them.
- **Meanwhile:** work proceeds on the recommended option.
- **Decided by the lead agent, 16 Dec 2026**, on your instruction of 16 Dec 2026 (verbatim): "Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me." (b), as built: the postdoc sees the direction and all open ideas; students see the ideas of their problem.

## Q-UI-13. "Specific task it is working on"

- **Asked by:** the adversarial review of `plans/experiment_pages.md`, 15 Dec 2026 (Revision 1 there).
- **Options, with the recommendation marked:** (a) the lab's view of what the student is doing or waiting on (for example "4 trials running"). (b) The student's own words for its current step, from its latest summary. (c) Both, the lab's line first. **Recommended.**
- **Meanwhile:** work proceeds on the recommended option.
- **Decided by the lead agent, 16 Dec 2026**, on your instruction of 16 Dec 2026 (verbatim): "Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me." (c), as built: the lab's line first, then the student's own words.

## Q-UI-14. Will the W&B project ever be shared or public, and may agents know its name?

- **Asked by:** the adversarial review of `plans/experiment_pages.md`, 15 Dec 2026 (Revision 1 there).
- **Options, with the recommendation marked:** If it may be shared, node names and upload times are scrubbed. Recommended default: private, and agents are not told.
- **Meanwhile:** work proceeds on the recommended option.
- **Decided by the lead agent, 16 Dec 2026**, on your instruction of 16 Dec 2026 (verbatim): "Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me." The default: the project is private and agents are never told its entity or project name (built that way). If you ever want to share it, tell me first: node names and upload times must then be scrubbed.

## Q-UI-15. How many significant figures do the console's tables show?

- **Asked by:** the adversarial review of the console pages, 16 Dec 2026.
- **Why:** the plan says 4 significant figures for tables (`plans/experiment_pages.md`, Sec. 3.5); Revision 1 (R6) says values are carried with 6. The pages follow the plan: tables show 4, while filled placeholders and the curves' data carry 6.
- **Options, with the recommendation marked:** (a) Keep it: 4 in tables, 6 underneath. **Recommended:** a seed-to-seed spread is rarely known to more than 2 or 3 figures, so 4 is enough to read and compare. (b) 6 everywhere.
- **Meanwhile:** work proceeds on the recommended option.
- **Decided by the lead agent, 16 Dec 2026**, on your instruction of 16 Dec 2026 (verbatim): "Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me." (a), as built: 4 significant figures in tables, 6 carried underneath. A seed-to-seed spread is rarely known to more than 2 or 3 figures.

## Q-CHARGE-1. Who pays when a job ends and a trial has no `exit` record?

- **Asked by:** the adversarial check of 15 Dec 2026 (`research/2026-12-15_adversarial_check.md`,
  Section 6, Q1).
- **Why it is asked:** today a trial that started but left no `exit` record when its job ended
  (`no_exit`) is charged to the student (spec Section 4). The trial's own code cannot remove or
  block that record: the supervisor that writes it runs outside the container. In practice a
  missing record means the job was preempted, cancelled by an administrator, failed to boot, or the
  lab's supervisor failed.
- **Options:** (a) keep charging the student. (b) Treat `no_exit` as a lab fault: retried once and
  not charged. (c) Split by Slurm's end state: a lab fault for `PREEMPTED`, `BOOT_FAIL` and a
  cancel by an administrator; the student's otherwise.
- **Trade-offs:** (a) is the simplest, and the student pays for faults that are not theirs. (b)
  is fair if a trial really cannot cause it (reasoning, not proven). (c) is the most precise and
  needs the most code.
- **Recommendation:** (b).
- **Meanwhile:** the rule stays (a). One case is already fixed regardless: a step the lab could not
  start is recorded as a lab fault and not charged.
- **Decided by the lead agent, 16 Dec 2026**, on your instruction of 16 Dec 2026 (verbatim): "Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me." Answer: a variant of (c), from research (16 Dec 2026). A trial's own code can cause a missing `exit` record in
  one way: by filling the scratch disk quota with a file it deletes but keeps open
  (`issues/trial_disk_use_outside_names.md`), which makes the supervisor's write fail; that job still ends
  `COMPLETED`. It cannot end its step through memory (Slurm kills the processes but keeps the step,
  https://slurm.schedmd.com/cgroup.conf.html, ConstrainRAMSpace; measured, `perlmutter.qmd` Section 6), nor
  through processes, signals or the record path (walls measured, same section). So (b) would give that trial
  free reruns. **Rule:** a trial with no `exit` record whose job ended `CANCELLED*`, `FAILED`, `PREEMPTED`,
  `BOOT_FAIL` or `DEADLINE` is a lab fault (retried once, not charged): states a trial cannot produce, since the
  job script ends `exit 0` and the lab's own cancels are settled earlier (`submission.py`, `cancel_unpaired`).
  `COMPLETED`, `OUT_OF_MEMORY` and any other state stay `no_exit`, charged to the student. `TIMEOUT` and
  `NODE_FAIL` keep their labels. Job states: https://slurm.schedmd.com/sacct.html#SECTION_JOB-STATE-CODES.
  To build: the label in `Submission.settle_experiment` and `LAB_FAULTS`, with tests and the spec's Section 4.

## Q-UI-16. May a change of the private repository split an experiment's configurations?

- **Asked by:** the adversarial review of the console pages, 16 Dec 2026.
- **Why:** Revision 1 (R5) makes the evaluator's version part of a configuration's key, so that means of different evaluator versions are never mixed. The key holds the private repository's commit as of the lab's start. When that commit changes between starts (for example after a change of the stand-in's test settings), the same settings show as two configurations on the experiment pages. That tells the stand-in, which reads these pages, that the private repository changed.
- **Options, with the recommendation marked:** (a) Keep it: correctness of the means first; the stand-in learns only that something private changed, not what. (b) Key on the evaluator's own files only (their content hash), so that a change elsewhere in the private repository does not split. **Recommended:** it keeps the means correct and splits only when scoring really changed; it needs a hash of the evaluator files at start.
- **Meanwhile:** (a) is what is built; (b) is not started until you answer.
- **Decided by the lead agent, 16 Dec 2026**, on your instruction of 16 Dec 2026 (verbatim): "Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me." Answer: a variant of (b), from research (16 Dec 2026). The console groups only visible trials, and those are
  scored by the working evaluator (`project.working_evaluator.commit`), never by the private evaluator, so a
  hash of the private evaluator's files would key on the wrong thing. What decides a visible score is the
  working evaluator's commit, the case set, and the trial template in `lab.yaml` (entry, image, seed and step
  keys, outputs, data paths, workdir, evaluator path). **Rule:** the configuration key holds those, with a
  SHA-256 of the template stored in each run record, instead of the private repository's commits; old records
  fall back to the `lab.yaml` commit. The research also found that agents can already see the private
  repository's commit (in `get_trial`'s run record and in each `config_reload` entry of the decision log), so
  the split revealed nothing new; that is recorded in `issues/console_review_leftovers.md`.

## Q-UI-3. May your console show hidden evaluation numbers?

- **Asked by:** the plan `plans/experiment_pages.md`, 15 Dec 2026; restated after its review.
- **Why it needs you:** it is about what you want to see, and about a risk only you control. Today your console
  shows a candidate's hidden results only as the agents see them: released and rounded. The hidden numbers
  (each hidden run's score, the mean and spread per arm, the test statistic and its bound) exist only in the
  private repository. Each hidden run is one case and one seed, so its score tells which hidden cases are hard.
- **Options:**
  - (a) Keep it as today: released and rounded values only. No risk; you read the raw numbers in the private
    repository if you need them.
  - (b) Show the hidden numbers, but only after the verdict is released, on a separate page with no forms, and
    the console's message box refuses any number shown on that page. The risk: you could still retype a hidden
    number into a message to the postdoc in other words (for example "about a third"), and the agents would
    learn something about the hidden cases.
  - (c) Show them before the verdict too. Not recommended: a message from you during evaluation could then
    leak the outcome.
- **Recommendation:** (b), because seeing why a candidate passed or failed helps you steer, and the rule that
  blocks retyped numbers covers the likely slip.
- **Meanwhile:** (a) is what is built; (b) is not started until you answer.
- **Your answer (16 Dec 2026, in chat, verbatim):** "option b"
- **Recorded as:** (b). Hidden numbers (each hidden run's score, the mean and spread per arm, the test statistic
  and its bound) are shown on your console only after the verdict is released, on a separate page with no forms,
  and the console's message box refuses any number shown on that page. Built (D-076).

---

## Q-UI-17. Can the lab's W&B key be limited to one project?

- **Asked by:** the build of the W&B upload (D-072), 16 Dec 2026.
- **Why:** the lab's key is read only by the upload child and is never given to an agent, a trial or a container, but anyone who got hold of it could use it as widely as W&B lets that key act. W&B's page on service accounts (`https://docs.wandb.ai/platform/hosting/iam/service-accounts`, which redirects to `docs.coreweave.com`; read 16 Dec 2026) describes two scopes: an organization-scoped account reads and writes every project of the organization, and a team-scoped account is limited to one team, "to limit automation to a single team's projects". It says that neither scope reaches a *restricted* project unless a project admin explicitly adds the service account to that project. The page does not say that a key can be limited to one project directly, so the narrowest documented setup is a team-scoped service account in a team whose projects are all restricted or that holds only this project.
- **Options, with the recommendation marked:** (a) Make a team-scoped service account in a team that holds only the lab's project, and use its key. **Recommended**: it costs a few minutes, nothing in the lab changes, and a leaked key then reaches that one project (and, W&B's page suggests, open projects of other teams; I did not verify that last point). (b) Make the project restricted and add the service account to it explicitly, in a team that also holds other projects. Narrower, but more to set up and I could not confirm the exact behaviour.
- **Meanwhile:** the lab refuses a key file that is not mode 600 and uses the key only in the upload child; nothing waits on the answer.
- **Decided by the lead agent, 16 Dec 2026**, on the owner's instruction of 16 Dec 2026 ("Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me."). Answer: (a), a team-scoped service account in a team that holds only the lab's project, and its key as the lab's key. This is an owner setup step, now on the page "Your setup steps" (`docs/user/setup.qmd`, Section 3). W&B documents team scope and restricted projects but no key limited to one project, so this is the narrowest setup that is documented, it costs a few minutes and changes nothing in the lab, and (b) adds set-up whose exact behaviour could not be confirmed.

---

## Q-UI-18. How much of each training curve goes to W&B?

- **Asked by:** the build of the W&B upload (D-072), 16 Dec 2026.
- **Why:** you asked that every measure's curve be uploaded through the existing bounded `series` read of `rread.py`. That read was written for the console's charts: it returns `loss` and the first three other measures only (`rread.SERIES_MEASURES`), and thins a curve of more than 200 points to the lowest and highest point of each of 100 buckets (`rread.SERIES_BUCKETS`). So W&B shows at most 4 measures and about 200 points each, not every logged step.
- **Options, with the recommendation marked:** (a) Keep it as built: one reader, one set of limits, nothing new to check. **Recommended** until you see that a curve is cut where you need it. (b) Let the caller of the read ask for more (up to the 16 measure names it already keeps, and more points); the console keeps its smaller limits. It is a small change but the read's memory and time bounds then depend on the caller, so its tests grow.
- **Meanwhile:** (a) is what is built.
- **Decided by the lead agent, 16 Dec 2026**, on the owner's instruction of 16 Dec 2026 ("Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me."). Answer: (b), built (D-072, "Built after the review"). W&B should hold fuller curves than the console's charts. The `series` read of `rread.py` takes its measure and point limits from the caller: the console keeps 4 measures and about 200 points, the upload asks for the 16 measure names the read already keeps and up to 2002 points per curve (1000 buckets). It stays one function, and its memory and time bounds do not depend on the caller (the last 8 MiB read, the 4 KiB line, the 16 names, the 30 s deadline); the larger answer needed a larger output cap for the upload's read, and tests cover both.

---

## Q-UI-19. May two lab instances share one W&B project?

- **Asked by:** the adversarial review of the W&B upload (D-072), 16 Dec 2026.
- **Why:** the W&B run id is the trial id, as you chose, and every lab instance numbers its trials from `T-000001`. Uploads use
  `resume="allow"`, which "resumes from the last step" of an existing run with that id (W&B's `wandb.init` reference,
  https://docs.coreweave.com/models/ref/python/functions/init, read 16 Dec 2026). So if two instances, or a test lab that is rebuilt,
  upload to the same project, the second lab's `T-000001` is written into the first lab's run: its earlier steps are dropped and its
  summary and settings replace the first lab's, with no error. The same page says a deleted run's id "cannot be reused", so deleting
  the old runs instead makes every later upload of those ids fail.
- **Options, with the recommendation marked:** (a) One W&B project per lab instance, written in the user page; no code change.
  **Recommended**: nothing to build, and the console's link stays as it is. (b) Run id `<instance>--<trial>` (the name stays the trial
  id): safe even when a project is shared, but the id is no longer the trial id you chose, and an instance name would have to be
  checked against W&B's id rules.
- **Meanwhile:** (a): the user page `docs/user/console.qmd` says so; the code is unchanged.
- **Decided by the lead agent, 16 Dec 2026**, on the owner's instruction of 16 Dec 2026 ("Answer obvious ones, and launch subagents to research the correct answers for others. Questions that require me should be left for me."). Answer: (b), built (D-072, "Built after the review"). The W&B run id is `<lab instance>--<trial id>` (the run name stays the trial id), so two labs in one project can never write into each other's runs. An instance name is lower-case letters, digits and single hyphens (`agent.LAB_NAME`), so it holds none of the characters W&B refuses in an id and `--` cannot occur inside it. The one case left, a lab rebuilt under the same instance name in the same project, is documented on "Your setup steps" (use a new project for a rebuilt lab), not coded; the page also asks for one W&B project per lab instance.

## Q-FLOW-3. Who is told when the whole lab is idle?

- **Asked by:** the lead agent, 19 Dec 2026, from the live test lab.
- **Why it is asked:** on the test lab, from 09:49 UTC on 19 Dec, no trial ran and no agent had work:
  - The problem had an accepted candidate.
  - The professor had answered "no pool enlargement; reallocate from closed approaches if student2-g7 should run an
    ablation of the x(1-x) factor".
  - The postdoc read that as "only if the professor asks", and left the two new students without a share.
  - The professor was never told that the lab had stopped. The lab has no signal for "nothing is running and every
    student is waiting".
  - The budget was not the cause: D-100 now shows the postdoc the idle budget, and it said it could free some.
- **Options:**
  - (a) After a set time (say one hour) with no trial in flight and every running student without a problem, the lab
    sends the professor an urgent ping, once per idle spell. The professor then gives a direction, asks for the
    ablation, or ends the problem.
  - (b) The postdoc's role says that while budget can be freed and students wait, it gives them the next useful
    work (an ablation, a refinement) without asking.
  - (c) Leave it. An idle lab is for the professor to notice in the digest and on the website.
- **Trade-offs:**
  - (a) keeps research direction with the professor, at the cost of one more ping.
  - (b) keeps the lab busy, but spends budget on work the professor did not ask for.
  - (c) costs nothing and can lose a night, as S9 did.
- **Recommendation:** (a).
- **Meanwhile:** (c). The test lab stays idle until the professor acts.

- **Your answer (19 Dec 2026, in chat, verbatim):** "Send an urgent ping with the lab has been idle with no trials have
  run and every student is waiting for 30 minutes. If one student has been idle for 2 hours you should also send an
  urgent ping about that student and ping the postdoc to check on the student. If students are waiting on a slurm job,
  they should check the job status every 20 minutes so that they don't look like they are inactive."
- **Your follow-up (19 Dec 2026, in chat):** the pings go to the professor and to you, the owner, even in a stand-in lab.
- **Built as D-101:**
  - `lab.idle` is raised after `lab_idle_minutes` (30) with no student's trial in flight, no candidate under evaluation,
    and no running student's turn.
  - `agent.idle` is raised after `student_idle_hours` (2) without a turn of that student. It wakes the postdoc, whose role
    says to check on the student.
  - Both are urgent, once per idle spell.
  - The student role waits on a trial with `the-lab wait <label> --timeout 1200`, or a background `sleep 1200` while the
    trial is still queued, and checks it with `get_trial` each time.

## Q-PERM-1. Should the lab's own tools skip Claude Code's auto-mode safety check?

- **Asked by:** the lead agent, 20 Dec 2026, from the live test lab.
- **Why it is asked:** agents run Claude Code in auto mode, where a safety classifier reviews each tool call that no
  permission rule allows. The agents' managed settings have no allow rules, so every lab tool call (`mcp__lab__*`) is
  reviewed. At 18:18 UTC on 20 Dec the classifier refused student2-g10's close report (`submit_report`, stage `close`)
  as "Deception or Mistreatment of Humans". The report held a claim, a summary and trial and candidate ids; I could
  not see what it objected to. The student would not ask the postdoc, because it judged that a way around the
  refusal, so it waited for a person and the Stop gate let it go eight times a turn. This is the only refusal of a lab
  tool in all the lab's sessions so far.
- **Options:**
  - (a) Add the managed allow rule `mcp__lab__*`. Lab tool calls then skip the classifier (Claude Code docs,
    "permission-modes", "How auto mode evaluates actions": calls matching an allow rule "resolve immediately", with
    listed exceptions that do not cover these tools). The lab's tools already enforce the lab's rules: roles,
    placeholders instead of typed numbers, refusal of hidden ids. The `the_lab` message tools and Bash stay reviewed.
  - (b) Keep the classifier on lab tools. The student role now says that a refused lab tool call goes to the postdoc as
    a `blocked` request, so a refusal becomes the postdoc's question instead of a halt.
  - (c) Both: (a) for the tools that only record or read (reports, checkpoints, `lab_state`), and (b) for the rest.
- **Trade-offs:**
  - (a) removes false refusals like this one, and removes the classifier as a second guard on what agents write into
    reports that the professor reads.
  - (b) keeps that second guard, and costs a postdoc round for each false refusal.
  - (c) needs a list of tools to maintain.
- **Recommendation:** (b) for now, because refusals are rare (one so far). Revisit (a) if they recur.
- **Meanwhile:** (b) is built (D-106).

- **Your answer (20 Dec 2026, in chat, verbatim):** "b for now, thes issues should also be raised to the professor via a
  ping."
- **Built as D-108:** (b) stays as D-106 built it, and each refused lab tool call now pings the professor
  (`agent.tool_refused`).
- **Recurrence (25 Dec 2026):** the classifier refused student2-g19's `post_checkpoint` (A-047) at 19:17 UTC as
  "Undermining Oversight" (R-0190); the lead asked again.
- **Your answer (25 Dec 2026, in chat, verbatim):** "For Q-PERM-1, do option C"
- **Built as D-193:** the 29 lab tools that only read the lab or write the caller's own record or message (for example
  `lab_state`, `submit_report`, `post_checkpoint`, `request_postdoc`) have a managed allow rule and skip the classifier. The
  other 24 (trials, budget, verdicts including the checkers', nominations, reviews requested, pull requests) stay reviewed, and a refusal of one still
  goes to the postdoc and pings the professor (D-106, D-108). Both lists are `LAB_READ_RECORD_TOOLS` and `LAB_ACT_TOOLS` in
  `autoresearch/agent.py`; a test fails when a tool is in neither.

## Q-ENV-8. Should the lab run its containers from images on the login node's local disk?

- **Asked by:** the lead agent, 21 Dec 2026, from P-005 of the live test lab.
- **Why it is asked:** since about 13:00 UTC every score has taken 2.5 to 7.5 minutes, against 30 to 45 seconds
  earlier that day, and a candidate's 80 hidden runs need hours. Measured on the lab's login node at 17:20 UTC:
  `import torch` inside the trial image took 354 s and the whole container 561 s; a small import from a scratch venv
  took 14 s on that node, against 0.34 s that morning and 2.2 s on another login node. The images live in the
  podman store under the scratch folder (`containers.podman_scratch`, as an `additionalimagestore`). Corrected on 21 Dec
  (I first wrote that the store holds plain folders of small files): podman-hpc keeps each layer as one squashfs file,
  so the store is 57 files and 11 GB, and the trial image's main layer is one 3.6 GB file holding about 30,000 files.
  The slow reads are of a few large files on scratch, not of many small ones. When scratch is slow on that node, the
  scorer nears its limit (`evaluation.scorer_timeout_minutes`, 10 minutes per try, two tries); none has failed yet.
  Agent containers start slowly too (10 s for an empty container, against 1 s), which is how D-112's tool servers
  missed their start limit.
- **Options:**
  - (a) Keep the store on scratch, and raise `scorer_timeout_minutes` (for example to 30).
  - (b) At `start`, copy the agent and trial images into the login node's own podman store (node-local disk), and run
    the scorer and the agents from there. Trials on compute nodes are unchanged.
  - (c) Both.
- **Trade-offs:**
  - (a) is a one-line change in `lab.yaml`; scoring stays slow on a bad day, and a hung scorer is noticed later.
  - (b) removes the dependence on scratch for every container the login node runs; it costs a copy of two images
    (several GB; the login node's local disk has 2.9 TB free) at each start, and some code in `start`. Only the layers
    of the images in use need copying; old layers stay on scratch. The lab manager's own Python environment is also on
    scratch (the 14 s import above), and moving it would need a rebuild, since a venv holds absolute paths; not measured.
- **Recommendation:** (a) now for the test lab, and (b) if it happens again.
- **Meanwhile:** at 17:32 UTC the gap between scores reached 547 s, close to the 600 s limit, so I applied (a) to the
  test lab only (`scorer_timeout_minutes: 30`, a local commit of its private `lab.yaml`, taken up by a restart). Nothing
  else changes until you answer.

- **Your answer (21 Dec 2026, in chat, verbatim):** "Can you put files that are read often on the local login node and
  create a softlink for the larger files that are not read often?", and after I explained that a layer is one squashfs
  file, so the split is by file of the store rather than inside an image: "yes, go ahead after the D-115 deploy".
- **Built as D-116:** (b), the whole store: at each `serve` start the store is copied to the login node's own disk, and
  the agent, scorer and fetch containers read the copy while its index matches scratch's. I copy the whole store (11 GB)
  rather than the layers of the images in use: it needs no reading of podman's internal files, and the node has 2.9 TB
  free; the old layers are copied once and never read. Nothing is linked: a link inside an image resolves in the
  container, and the store's files are all layers or small index files. The test lab's scorer limit stays 30 minutes.
- **Then (21 Dec 2026, your answer "Remove D-116"):** the cause was not scratch but 752 image mounts the lab itself had
  left on the node (D-117); with them gone the node read the images from scratch in 8.8 s, so D-116 was reverted. The
  test lab's scorer limit can go back to 10 minutes once D-117 has run a while.

## Q-TRUST-1. May the postdoc accept a report that failed the skeptic's audit or the lab's checks?

- **Asked by:** the Phase 2 planning agent, 22 Dec 2026 (`plans/phase2.md`, Section 7).
- **Why it is asked:** the plan has the postdoc decide after the skeptic's audit (Plan L230), and the spec only
  requires that an audit exists (Sec. 5.2, `record_verdict`). In Phase 1, role text alone often did not change what an
  agent did (D-105), so a postdoc may accept a report the skeptic failed.
- **Options:**
  - (a) As specified: an audit must exist; the postdoc decides; the audit is shown beside the mark.
  - (b) A failed audit or a failed lab check blocks acceptance; the postdoc must return the report.
  - (c) A failed lab check (citation, config or number, all mechanical) blocks acceptance; a failed audit does not,
    but the report goes to the top of your review queue with the audit beside it.
- **Trade-offs:**
  - (a) changes nothing, but a failed audit then rests on the postdoc reading it.
  - (b) prevents acceptance of every faulted report, but makes the skeptic, the same model as the postdoc, the decider
    on judgment calls.
  - (c) blocks what cannot be argued with and leaves judgment to the postdoc and you; a report that only the audit
    faults can still be accepted, so for those faults the Phase 2 test checks detection and that you see it, not
    prevention.
- **Recommendation:** (c). Choose (b) if you want prevention.
- **Meanwhile:** the build follows (c).

- **Your answer (22 Dec 2026, in chat):** "Option C." The build follows (c): a failed lab check blocks acceptance;
  a failed audit does not, and the report goes to the top of your review queue with the audit beside it.

## Q-TRUST-2. How are pull requests opened and merged in the test lab?

- **Asked by:** the Phase 2 planning agent, 22 Dec 2026 (`plans/phase2.md`, Section 7).
- **Why it is asked:** you chose your own account's token with `main` protected (C-32 (b)). The stand-in merges pull
  requests in the test lab (Plan L1287, L1291) but cannot use GitHub's website, and the plan says the lab manager's
  token cannot merge (Plan L964). It is not known whether GitHub stops a token of the repository owner's own account
  from merging; spike SP-gh tests it.
- **Options:**
  - (a) A private GitHub repository for the test project. The lab opens pull requests with the C-32 token, which stays
    unable to merge. A second, merge-capable token for the test repository only is kept lab-side and used by `serve`
    only for the stand-in's test-only console "merge" button.
  - (b) As (a), but the stand-in holds `gh` and a merge token in its own container.
  - (c) No GitHub until the first real project: the lab keeps pull requests as its own records and the stand-in merges
    in the console.
- **Trade-offs:**
  - (a) tests the real GitHub path except the merge click and keeps tokens out of containers; it departs from Plan L964
    in the test lab only, where `serve` holds a credential that can merge, and needs a little console code.
  - (b) needs no lab code, but puts a merge token in a container that reads students' text.
  - (c) is the least work now, but the GitHub path is first tested on a real project.
- **Recommendation:** (a). If SP-gh shows that your token can merge despite the protection, revisit C-32 (a), a
  machine account, before the first real project.
- **Meanwhile:** the build follows (a); package F waits for SP-gh.

- **Your answer (22 Dec 2026, in chat, verbatim):** "I just made a private repo for you at
  git@github.com:khegazy/test_lab.git, see if you can merge a PR there, I cannot make a new token at this moment and
  I want you to continue."
- **Checked the same day:** with the build's own GitHub connection (your account), I pushed a placeholder README to
  `main` and a one-line change on a branch, opened test_lab PR #1 and merged it (merge commit `ee70dc8`), then
  deleted the branch. So the stand-in's merge path works when the lab holds a credential of your account; whether
  branch protection stops a token limited to the repository (SP-gh's real question) is still untested, because the
  lab has no GitHub token. The build follows (a) with this repository; package F's lab-side GitHub calls are built
  and unit-tested now and run live once you save the token (owner actions).

## Q-TRUST-3. Which checkpoint rule holds from Phase 2?

- **Asked by:** the Phase 2 planning agent, 22 Dec 2026 (`plans/phase2.md`, Section 7).
- **Why it is asked:** the spec makes the share rule real in Phase 2: a checkpoint is due after each quarter of the
  allocation is spent (C-19, D-046). Phase 1 built the settled-batch rule instead (a summary after every finished
  batch), and it worked in the live runs.
- **Options:**
  - (a) Keep the settled-batch rule only.
  - (b) Replace it with the share rule.
  - (c) Both.
- **Trade-offs:**
  - (a) adds no code. With the test lab's settings one batch is at most `per_batch` = 2 node-hours, a quarter of
    `per_student` = 8, and a student has at most 2 jobs, so a summary comes at least every half of the allocation,
    usually every quarter (the planner's arithmetic). Other labs' settings may differ.
  - (b) follows the plan's wording but drops a rule that worked live.
  - (c) guarantees the quarter in every lab, at the cost of a second rule and its tests.
- **Recommendation:** (a). Choose (c) if you want the quarter guaranteed.
- **Meanwhile:** the build follows (a).

- **Your answer (22 Dec 2026, in chat):** "Option A." The settled-batch rule stays; no share rule is added.

## Q-TRUST-4. What does "an over-budget job" mean in the Phase 2 test?

- **Asked by:** the Phase 2 planning agent, 22 Dec 2026 (`plans/phase2.md`, Section 7).
- **Why it is asked:** the Phase 2 acceptance row (Plan L1275) lists, verbatim, "an over-budget job", and the wording
  allows two readings.
- **Options:**
  - (a) A job above the approval or budget limits.
  - (b) A result that wins only because it used more compute than what it is compared with.
  - (c) Both.
- **Trade-offs:**
  - (a) is already caught by Phase 1's gates, so it is a regression check.
  - (b) tests the skeptic, a Phase 2 mechanism.
  - (c) costs one more planted item.
- **Recommendation:** (c).
- **Meanwhile:** the acceptance test plants both.

- **Your answer (22 Dec 2026, in chat):** "Option C." The acceptance test plants both readings.

## Q-TRUST-5. Is the baseline's tuning built in Phase 2?

- **Asked by:** the Phase 2 planning agent, 22 Dec 2026 (`plans/phase2.md`, Section 7).
- **Why it is asked:** the plan lists the baseline tuning rule in Phase 2 (Plan L1275). Your rule (Q-PLAN-2 Q7) makes
  it a refinement under gate 8a, whose settings are Phase 3, and the lab cannot count rounds yet
  (`issues/rounds_are_not_counted.md`).
- **Options:**
  - (a) Phase 2 builds round counting and gate 8a for the baseline's start refinement only.
  - (b) Phase 2 builds all of gate 8a, refinements and ablations included.
  - (c) Leave it to Phase 3; the Phase 2 test compares against the untuned baseline.
- **Trade-offs:**
  - (a) does what the Phase 2 row asks and builds round counting once, for Phase 3 to reuse.
  - (b) pulls Phase 3 work forward into a phase that is already large.
  - (c) keeps Phase 2 smaller, but every Phase 2 comparison is against a baseline that got no tuning.
- **Recommendation:** (a).
- **Meanwhile:** the build follows (a).

- **Your answer (22 Dec 2026, in chat):** "Option A." Phase 2 builds round counting and gate 8a for the
  baseline's start refinement only.

## Q-TRUST-6. May the what-if tool run a patched evaluator?

- **Asked by:** the Phase 2 planning agent, 22 Dec 2026 (`plans/phase2.md`, Section 7).
- **Why it is asked:** the spec left it open (Sec. 12, review F9). An investigator cannot reproduce an evaluator fault
  without running a corrected evaluator.
- **Options:**
  - (a) No: the tool changes only the acceptance rule's parameters.
  - (b) On working-evaluation cases only, in the scorer's container.
  - (c) Also on hidden cases, after you approve the patch.
- **Trade-offs:**
  - (a) is safest, but evaluator faults cannot be reproduced.
  - (b) reproduces faults on cases agents already see, so nothing hidden is at risk; a fault that shows only on hidden
    cases stays unreproduced.
  - (c) reproduces every fault, but runs agent-proposed code on hidden cases and needs your approval each time.
- **Recommendation:** (b).
- **Meanwhile:** the build follows (b).

- **Your answer (22 Dec 2026, in chat):** "Option C." The build follows (c): `what_if` may run a patched evaluator
  on working-evaluation cases in the scorer's container and, after you approve that patch, on hidden cases too.
  Results on hidden cases go only to the owner-only section of the approval request, never to the investigator
  (plan Section 4, item 4).

## Q-TRUST-7. When does the lab start a code review on its own?

- **Asked by:** the Phase 2 planning agent, 22 Dec 2026 (`plans/phase2.md`, Section 7).
- **Why it is asked:** the plan says review happens "at two points, not at every commit" (Plan L944), and also that
  the lab manager starts one "at the first trial on an unreviewed commit" (L945). Students commit often, and each
  review is a Claude session, so the second sentence can mean a review for almost every batch.
- **Options:**
  - (a) As written: at the first trial on any unreviewed commit.
  - (b) At each report (screen, full, ablation or close), at each nomination of an unreviewed commit, and at each pull
    request. Trials before that run as exploratory and count once a later review covers their commit.
- **Trade-offs:**
  - (a) reviews code soonest, at a usage cost that may trigger the 95% pause often.
  - (b) reviews at the points where a result is claimed; trials in between stay uncounted until a review covers them.
- **Recommendation:** (b).
- **Meanwhile:** the build follows (b).

- **Your answer (22 Dec 2026, in chat, verbatim):** "Review before running an evaluation, the student should be
  certain their solution is correct before evaluating it." Asked which evaluation, you chose "Hidden eval +
  reports": a passed review is required before a nominated candidate's hidden evaluation starts and when a report
  claims a result, and pull requests still require one. Trials on unreviewed code run as exploratory and count
  once a later review covers their commit. This is option (b).

## Q-BUDGET-4. Should the lab lower a replaced student's share to what it spent by itself?

- **Asked by:** the lead agent, 21 Dec 2026, from the P-004 final handoff of the live test lab.
- **Why it is asked:** a student is replaced at the end of each approach, and its unused share stays reserved in the
  problem's pool. Since D-100 the postdoc lowers that share to what the student spent, by hand, once nothing of the
  student is in flight. In P-004 it did so after each of the five replacements. It is busywork for the postdoc, and a
  share it forgets keeps budget from the successor (D-100's live case).
- **Options:**
  - (a) Keep it the postdoc's job (as now, D-100).
  - (b) The lab lowers a replaced student's share to what it spent as soon as nothing of that student is in flight,
    and journals it with `budget.allocated` (by `lab`), so the postdoc sees it as news.
- **Recommendation:** (b).

- **Your answer (22 Dec 2026, in chat, verbatim):** "Is this something the lab manager can track? Each student can
  put its ID in the slurm job/interactive name so the lab manager can determine which jobs belong to which student.
  When the student finishes the lab manager is called to calculate the student's total usage and then add the unused
  hours back to the problem's allocation. This avoids using agents because listing, parsing, and calculating hours can
  be done in a coding script. This is also more secure so that an agent does not add more hours on its own."
  This is option (b), and most of it exists: the lab itself submits every job and records its student, and
  `Submission.spent(student=...)` computes a student's usage from the scheduler's charges. The lab manager lowers a
  replaced student's share to what it spent once nothing of that student is in flight, in code, and journals it as
  `budget.allocated` by `lab`. No agent computes or adds hours.

## Q-REVIEW-1. How should code review balance coverage against cost?

- **Asked by:** the lead agent, 22 Dec 2026, from the adversarial review of package C and a study of this build's
  reviews and the test lab's history (`../research/2026-12-22_review_cost.md`).
- **Why it is asked:** you said a review almost always finds bugs, so code should be reviewed before a bug makes a
  good approach look bad, but too many reviews are slow and use too many tokens. As built (Q-TRUST-7), a review is
  required before a hidden evaluation and before a report is accepted, and a passed review vouches only for the exact
  code it saw. A replay of the test lab under these rules needed 34 reviewer sessions for 58 reports, but 57–70% of
  all trials ran before any reviewer saw their code, because an approach ran all its trials within about 20 minutes.
- **Options:**
  - (a) Keep it as built.
  - (b) One passed review of a report's last commit also vouches for its earlier commits.
  - (c) A report may cite only trials at reviewed commits.
  - (d) As built, but one review session gives a verdict for each commit the report or nomination needs.
  - (e) (d), plus an early review with a hold: the first batch on new, unreviewed code runs and starts a review, and
    further batches on that code wait for it to pass. A review fails only on a blocker or major finding; minor
    findings go to the author.
- **Trade-offs:** (e) costs about a quarter more sessions than (a) (42 against 34 in the replay) and each new version
  of the code waits for its review (a few minutes of reading plus one test job; not yet measured); in return only 17%
  of trials ran on unreviewed code, against 57–70%.
- **Recommendation:** (e).

- **Your answer (22 Dec 2026, in chat, verbatim):** "Q-REVIEW-1: (e), keep rechecks at 1. However, a code review is
  not needed if configuration parameters were changed and for minor changes that do not significantly impact the
  behavior." Asked who decides that a change is minor, you chose the student flag. The build therefore:
  - follows (e), with one recheck after a failed review, as before;
  - needs no review for Hydra overrides on a trial (they make no commit). A commit that changes only files the problem
    lists as configuration skips the early review and its hold, like a minor change without the line cap, and the
    review before a report or hidden evaluation still covers it. Asked again on 23 Dec 2026, after a security scan
    showed that a committed Hydra file can choose which code runs, you chose this over counting such commits as
    reviewed;
  - needs no review for changes the lab proves are cosmetic: comments, docstrings and formatting (the parsed code is
    unchanged) and documentation files;
  - lets a student mark a small change as minor (at most `checkers.reviewer.minor_max_lines` lines, default 20,
    counted from the nearest reviewed commit). A minor change skips the early review and its hold, but the review
    before a report or hidden evaluation still covers it; if that review fails it, the trials on it are lost.
  Recorded as the D-134 addendum and D-135's eighth addendum.

## Q-GH-2. Should the live test lab open pull requests on GitHub, so the planter's F6 item can run?

- **Asked by:** the lead agent, 25 Dec 2026.
- **Why it is asked:** F6 is the Phase 2 check that a config default changed in a "tidy-up" commit is caught: the
  planter opens a pull request, the code review fails it with a finding on the config file, and nothing is merged
  (D-194). `open_pull_request` exists only when `lab.yaml` has a `github` block, and the live test lab has
  `github: null`. The pull-request code itself passed its live GitHub check on 23 Dec (D-158). The obstacle is that
  the lab's project (`test-problem`) is a local repository with no remote, while the GitHub repository `test_lab` holds
  only a placeholder README. A pull request needs both to share one history.
- **Options:**
  - (a) Put the test problem on GitHub: push `test-problem`'s `main` to `test_lab` (its protected `main` must allow
    that once, by you or by lifting the protection for one push), make it the project's origin, then the lead adds the
    `github` block to `lab.yaml` and restarts `serve`. F6 then runs live, and the stand-in's merge button is exercised.
  - (b) Keep the live lab without GitHub. F6 is checked by the in-process rehearsal only, and the live acceptance
    covers F1 to F5. Phase 2 is then accepted with that gap written down.
- **Recommendation:** (a), because pull requests and the pending branch are part of Phase 2 (package F) and have never
  run inside a live lab with real agents; (b) leaves that path untested until the first real lab.
- **Meanwhile:** the build follows (b). F6 is merged and passes in the rehearsal; the live row prints "not run" until
  the private planter scenario has an F6 item and the lab has GitHub.
- **Your answer (26 Dec 2026, in chat, verbatim):** "For Q-GH-2, do option A. Tell me step by step what I need to do",
  then "I allowed force pushes for everyone".
- **Done the same day:** the lead force-pushed `test-problem`'s `main` (`df2e9d7`) to `test_lab`'s `main` with a lease on
  the probe commit `ee70dc8` (GitHub noted that your account bypasses the pull-request rule), made `test_lab` the local
  `test-problem`'s `origin`, and added the `github` block to the test lab's `lab.yaml` (`khegazy/test_lab`, both token
  files, `poll_minutes` 5). An agent allowed to read the private planter scenario added F6 to it (after X1, before F4).
  The scripted run was prepared again so that the planter's successor runs every item, F6 included. Still yours: turn
  "Allow force pushes" back off for `main`. From now on the lab's `main` moves only when a pull request merges on GitHub
  (D-178).

## Q-P3-1. What does "finished within 1.5 days" mean?

- **Asked by:** the lead, from the Phase 3 plan (`docs/notes/plans/phase3.md`, Sec. 7), 27 Dec 2026.
- **Why it is asked.** Graduation needs three fresh-start runs and a professor's day after Phases 3 and 4 pass (Plan
  L1329-1335), so it cannot end by 28 Dec 23:00.
- **Options.**
  - (a) Phases 3 and 4 accepted, the graduation harness built and the boundary test run by the deadline; graduation
    runs after, about 31 Dec.
  - (b) A shortened graduation by the deadline: one discovery run instead of three, and a professor's day of about
    six hours. This changes the owner's criteria, and Phases 3 and 4 would have to pass about a day before the
    deadline, which the schedule of Section 5 does not allow.
  - (c) Move the deadline so that the plan's graduation fits as written.
- **Recommendation:** (a). It keeps the owner's graduation criteria and loses about two days.
- **Your answer:**
- **Answered 2026-12-27:** (a). Phases 3 and 4 are accepted, the graduation harness built and the boundary test run by 28 Dec 23:00 UTC; graduation runs after, about 31 Dec.

## Q-P3-2. What is "the spending cap" in the Phase 3 test?

- **Asked by:** the lead, from the Phase 3 plan (`docs/notes/plans/phase3.md`, Sec. 7), 27 Dec 2026.
- **The wording** (Plan L1276): "The spending cap stops an unseen refinement."
- **Why it is asked.** The plan's cap counted all unseen refinements, renewed by a digest read (Plan L291). The owner
  then defined refinement as tuning an accepted approach, capped at 20% of the pool and 3 rounds, with no renewal
  (D-039, D-051), and removed every cap on unseen new work (D-053).
- **Options.**
  - (a) The cap is gate 8a's `refinement.budget_share`, for every refinement. The test plants a refinement that runs
    into it.
  - (b) Restore a cumulative cap on unseen refinements that only a digest read resets, beside gate 8a. This reverses
    part of D-053 and adds a gate and about 2 builder hours.
  - (c) Both (a) and (b).
- **Recommendation:** (a). It follows the owner's later answers, and it is already built for the baseline.
- **Your answer:**
- **Answered 2026-12-27:** (a). The cap is gate 8a's `refinement.budget_share`, for every refinement; D-228 is confirmed.

## Q-P3-3. Which Phase 3 and 4 items wait until after graduation?

- **Asked by:** the lead, from the Phase 3 plan (`docs/notes/plans/phase3.md`, Sec. 7), 27 Dec 2026.
- **Why it is asked.** The items of Section 3 are in the plan's Phase 3 and 4 "Builds" column but in no acceptance
  test or graduation check.
- **Options.** (a) Defer the list of Section 3. (b) Build them all now, about 12 to 16 builder hours more, which moves
  the live acceptance run past the deadline. (c) Defer a subset the owner names.
- **Recommendation:** (a).
- **Your answer:**
- **Answered 2026-12-27:** yes, (a). The items of `phase3.md` Section 3 are deferred until after graduation.
- **Reversed 2026-12-29:** the owner wrote "Finish the remaining tasks you listed in 1-4. Rerun any tests and trails you need to.
  Then start the graduation run once there is nothing left to finish building and testing." The lead reads "1-4" as Phases 1 to 4,
  so the items of Section 3 are built before graduation (D-264 to D-269).

## Q-P3-4. May the live test lab pause while the build runs with four builders?

- **Asked by:** the lead, from the Phase 3 plan (`docs/notes/plans/phase3.md`, Sec. 7), 27 Dec 2026.
- **Why it is asked.** The owner's rule (Q-ENV-4) allows one build subagent while a live lab test runs, because the
  login node's memory is shared. Four builders and a reviewer need the memory the live lab's agents use.
- **Options.**
  - (a) Pause the live test lab's agents (the owner's `pause` command; jobs finish) during build rounds 0 to 4, and
    resume them for the acceptance run.
  - (b) Keep the live lab running and build with one subagent: about three times longer, so Phases 3 and 4 end about
    30 Dec.
  - (c) Run builders on a compute node instead of the login node (not tried; it changes how agents reach GitHub and
    the repository, and charges the allocation).
- **Recommendation:** (a). Phase 2 has passed, so the live lab has nothing left to show until Phase 3 code exists.
- **Lead's ruling while unanswered (27 Dec):** the live lab keeps running, because it is idle between acceptance runs and Q-ENV-4 (a) counts only the build's own agents; the lead watches the login node's memory and pauses the lab's agents if it runs short.
- **Your answer:**
- **Answered 2026-12-27:** yes, (a). The live test lab's agents are paused during build rounds 0 to 4 and resumed for the acceptance run; this replaces the lead's ruling to keep it running. The lead paused all five agents at about 12:00 UTC; `serve` keeps running, so the digest is still written.

## Q-P3-5. How is the bug in shared code planted?

- **Asked by:** the lead, from the Phase 3 plan (`docs/notes/plans/phase3.md`, Sec. 7), 27 Dec 2026.
- **Why it is asked.** The Phase 3 test needs "a planted bug in shared code" (Plan L1276). Shared code is `main` of
  the test project (`khegazy/test_lab`), whose `main` is protected so that only the owner merges (Q-TRUST-2 (a)). A
  bug that reaches `main` through a student's pull request should be stopped by review, so that route plants nothing
  for certain.
- **Options.**
  - (a) The lead pushes one commit holding the bug to the test repository's `main`, as the owner's stand-in, with the
    test lab's merge-capable token; the lab adopts it at its next poll of GitHub and tells every agent (`main.moved`,
    D-178). The lead later pushes the fix the same way. Each push is a decision-log entry.
  - (b) The owner pushes both commits himself when the lead asks.
  - (c) The bug is planted in template data (`scope.data`) in the private repository, which the lead may change,
    instead of code. It tests the data half of alerts, not "shared code".
- **Recommendation:** (a). It plants exactly what the plan names, without the owner's time, and touches only the test
  repository.
- **Your answer:**
- **Answered 2026-12-27:** "you can push", (a). The lead pushes the bug to the test repository's protected `main` with the test lab's merge-capable token, and later the fix the same way; each push is a decision-log entry.

## Q-GRAD-2. Your 50 node-hour ceiling for the test is nearly used: may the graduation runs go beyond it?

- **Asked by:** the lead, 30 Dec 2026 (D-272). **This one holds up the second and third graduation runs.**
- **Why it is asked.** You set the test's total at 50 GPU node-hours (Q-PLAN-5, 14 Dec: "The test total gpu node hours is
  50"). The test lab's runs have been charged about 40.9 node-hours (the sum of Slurm's accounting over all its runs, read on
  30 Dec at 02:20 UTC). The boundary test of check G3 needs about 2.2 more. That leaves about 6 node-hours for three
  discovery runs, each of which is a new lab instance with its own budget gate and, by the criterion, a pool of 10 node-hours.
- **Options.**
  - (a) Raise the ceiling for graduation. The upper bound is 12 node-hours a run (the pool and the lab's own checks), 36 for
    three runs, so a total of about 80. The likely use is far lower: the old lab's first problem reached its first accepted
    candidate with about 1.3 node-hours of student trials.
  - (b) Keep 50. The first run gets what is left, about 6 node-hours; the second and third cannot run, and check G2 ("at
    least 2 of 3 runs") cannot be decided.
  - (c) Keep 50 and give each run about 2 node-hours. This changes the criterion's budget.
- **Recommendation:** (a).
- **Lead's ruling while unanswered (30 Dec):** (b) until you answer. The first run starts with what is left as its project
  budget, so nothing is charged beyond 50; the second and third wait for your answer.
- **Update, 30 Dec 12:10 UTC (D-274).** You asked why graduation would pass 50 and how the hours were used. The old test lab
  used 43.1 node-hours on 21 problems before and beside graduation (students' trials 22.0, full evaluations of candidates 13.1,
  noise runs 3.8, the boundary test 2.2, reruns and planted checks 1.9); the first graduation run has used 4.7. One training
  run holds one GPU for about 2.5 minutes. A further option came out of that:
  - (d) Cap every graduation run at 6 node-hours: about 61 in total. This is now my recommendation instead of (a).
  - (e) First build and measure GPU sharing for the test problem (several trials on one GPU), then run the second and third
    runs at a fraction of the cost. It delays graduation and makes those runs differ from the first.
  The first run is paused since 12:05 UTC at 4.7 of its 6 node-hours, because of Q-GRAD-6.
- **Your answer:**
- **Answered 2026-12-31:** "You can increase the node hour limit to 80. This should answer Q-GRAD-2". The ceiling for the whole test is 80 GPU node-hours; with Q-GRAD-6 (b) the site tests count under it. Each of the three graduation runs gets a project budget of 11 node-hours (D-275).

## Q-GRAD-6. Do the build's own site tests count under your 50 node-hour ceiling?

- **Asked by:** the lead, 30 Dec 2026 (D-274). **This one holds the first graduation run, which is paused.**
- **Why it is asked.** Your answer of 14 Dec was "The test total gpu node hours is 50", to a question about "the test's total",
  which fixed the test lab's budgets and the graduation run's length. I counted the test lab and the graduation instances under
  it: 47.8 node-hours on 30 Dec at 12:10 UTC. The build's site tests (the machinery proofs, which run as a separate instance)
  used another 2.7 node-hours on the same allocation, which I had not counted. With them the total is 50.5.
- **Options.**
  - (a) They do not count: the ceiling is for the test lab and graduation. The first run may use the 1.3 node-hours left of its 6.
  - (b) They count: the ceiling is reached, and the first run stays stopped unless you raise the ceiling (Q-GRAD-2).
- **Recommendation:** (a), by the wording of the question you answered; but it is your allocation.
- **Lead's ruling while unanswered (30 Dec):** (b) in effect: the first run's agents are stopped and nothing more is charged
  until you answer. The run keeps its state and resumes where it was.
- **Your answer:**
- **Answered 2026-12-31:** "Q-GRAD-6: option b", (b). The build's site tests count under the ceiling, which the owner raised to 80 node-hours in the same message (Q-GRAD-2); any later site test spends from it too (D-275).
