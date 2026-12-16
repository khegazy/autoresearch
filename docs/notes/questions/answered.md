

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
