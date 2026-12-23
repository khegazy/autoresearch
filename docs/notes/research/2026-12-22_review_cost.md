---
kind: research
area: build
status: closed
opened: 2026-12-22
---

# Code review: balancing coverage against cost

Prepared 22 Dec 2026 for the owner's question Q-REVIEW-1. The question and the owner's answer, option (e) with
exemptions for configuration and minor changes, are in `../questions/answered.md`; the build is recorded as the D-134
addendum and D-135's eighth addendum. The numbers from the test lab are aggregates only.
Terms: a *commit* is one saved version of a student's code. A *diff* is the set of lines changed between
two commits. A *review session* is one reviewer agent's run over a range of commits. A commit is
*covered* when a passed review vouches for it, and only trials at covered commits count. A *batch* is
one `submit_trial` call (up to 4 trials in the test lab). A *recheck* is the one further review allowed
after a failed review.

## 1. Summary and recommendation

- **Reviews do find real defects.** All 12 severity-labelled code reviews of the Phase 1 build found at
  least one high-severity defect, and none of the roughly 17 Phase 2 review rounds came back empty.
- **The draft overestimated what a report costs.** In the test lab a report's trials ran at a median of
  1 distinct commit (mean 1.36, maximum 4). Coverage is shared across the whole problem, so the built
  rules would have needed 34 review sessions for 58 reports. The draft estimated 3 to 8 sessions per
  report; the replay gives 0.55 on average and 3 at most.
- **The owner's false-negative worry is about budget, not about the verdict.** As built, a report
  cannot be accepted while its code fails review. So a good approach cannot be *recorded* as bad
  because of a bug the reviewer found. What is lost is budget. When I replayed the test lab, 57 to 70%
  of trials ran before any review saw their code. An approach submitted all its trials within a median
  of 21 minutes, so by the time a report triggered a review, the budget was already spent.

**Recommendation** (my reasoning; it builds on what exists):

1. **Keep rule (a).** A pass vouches only for code the reviewer saw. Reject (b) and (c).
2. **One session can vouch for several commits.** The reviewer gives a verdict for each commit the
   trigger names. Each report or nomination then needs one session at most.
3. **Review early, with a hold.** The first batch at new, unreviewed code runs and starts a review.
   Further batches at that code wait until the review passes. In the replay this raises sessions from
   34 to 42, and cuts the trials run on unreviewed code from 57–70% to 17%.
4. **A review fails only on a blocker or major finding.** Minor findings go to the author.

Together, items 2 to 4 cost about a quarter more review sessions than the build. In return, most
budget is spent on reviewed code. Item 4 keeps a reviewer that always finds *something* from
blocking approaches over minor issues.

## 2. Evidence

### 2.1 How often reviews find real defects (this build)

**Phase 1.** The 12 code-review notes in `docs/notes/research/2026-12-13_review_*.md` label each finding
by severity. The reviews covered packages 1, 3b-1, 4, 5, 6, 7, 8, 9a, 9b, 9c, 10 and 12. I left out the
reviews of the specification and of the build order, which review documents, not code.

| | High | Medium | Low | Total |
| --- | --- | --- | --- | --- |
| All 12 reviews | 24 | 52 | 43 | 119 |
| Per review, median (range) | 1.5 (1–4) | 4.5 (2–8) | 3 (1–7) | 9.5 (6–19) |

Every review had at least one high finding. "High" in these notes means that an agent can cause the
defect at will, or that private data or the lab's accounting is at risk. That is roughly the
reviewer role's "blocker or major".

**Phase 2** (log D-119 to D-142 and the build-order rows). The log records about 17 review rounds:
- one each for the specification and for packages K, A, B and L;
- at least four for C;
- two for D;
- three each for E and G.

In total, about 112 numbered findings or rulings were acted on. No round is recorded as finding
nothing. Package C alone drew 35 rulings. The later rounds kept finding gaps in the coverage rule:
first 8, then 11, then 3, 2, 1 and 1, then 9 after a focused re-review. The log does not label
severity for Phase 2, so I cannot split these into blocker, major and minor.

Two caveats apply. First, these reviews were adversarial and security-focused, and they reviewed lab
infrastructure rather than research code. Second, an agent told to find faults rarely reports none. So
"always finds bugs" is partly a property of the prompt.

### 2.2 How student code evolves (test lab, Phase 1, aggregate numbers only)

**Sources.** I used the test-lab notebook and the lab mirror's git history, both read-only. For the
link between each trial and its commit, I used the run records quoted in the student sessions'
tool results. I found that link for 575 of the 616 agent trials. The data cover 6 problems, 36
approaches with trials and 58 reports that cite trials.

**What was measured:**

| Quantity | Median | Mean | Range |
| --- | --- | --- | --- |
| Commits an approach wrote itself | 0 | 0.67 | 0–5 |
| Distinct commits an approach's trials ran at | 1 | 1.72 | 1–6 |
| Trials per (approach, commit) | 6 | 9.3 | 1–40 |
| Distinct commits per report | 1 | 1.36 | 1–4 |
| Share of a report's trials at its newest commit | 1.0 | 0.77 | 0.03–1 |
| Lines changed, problem start to newest trialled commit | 154 | 140 | 28–215 |
| Lines changed between consecutive trialled commits | 3.5 | 11 | 1–105 |
| Hours from an approach's first trial to its last | 0.35 | — | 0–7 |

**Other observations:**

- **Many approaches wrote no code.** 20 of 36 approaches committed nothing of their own. They ran
  configuration changes on code that another approach had written. The whole lab ran its 575 trials at
  only 37 distinct commits.
- **About a third of reports span several commits.** 18 of 58 reports (31%) cite trials at more than
  one commit. The 7 full-stage reports average 1.86 commits.
- **Most reports add no new code to review.** In time order, 32 of 58 reports cited only commits that
  an earlier report had already cited. Of the rest, 24 added one new commit, 1 added two and 1 added
  three.
- **No commit was labelled as a fix.** None of the 27 commits with an approach label had a message
  that describes a fix. In 10 of 36 approaches the code changed between the first and last trial. I
  cannot tell from the messages whether those changes were fixes. There was no reviewer in Phase 1 to
  prompt any.

### 2.3 Cost of a review session

**Measured** in 36 student sessions of the test lab:
- the median session made 90 tool calls;
- each tool call read about 56,000 input tokens, 98% of them as cache reads (cheaper tokens the model
  has already seen);
- each tool call wrote about 290 output tokens;
- the median peak context was 118,000 tokens.

**Estimated** for a reviewer:
- *Whole-change review* (about 150 lines in 6 files): 40–80 tool calls at 25,000–45,000 input tokens
  each. That is about 1 to 3.6 million input tokens, mostly cache reads, and 12,000 to 23,000 output
  tokens.
- *Incremental review* (a few lines changed since a covered commit): about 20–40 tool calls, or 0.5
  to 1.8 million input tokens.
- *Each extra commit vouched for in the same session*: about 5–10 more tool calls (read its small diff
  and run the tests at it).
- *Wall time*: not measured. A reviewer reads only the diff from the nearest reviewed commit (median 3.5
  lines between trialled commits), so reading should take a few minutes. Most of the wait is the one
  test job the reviewer must finish before a verdict: the queue wait plus one trial, which took minutes
  in the test lab. An earlier draft said 20–60 minutes; that figure had no measurement behind it.

All of these are well inside the limits of 200 tool calls and 90 minutes. One review therefore costs
roughly 0.1 to 0.7 of one student session (an estimate).

### 2.4 Published evidence

- **Reviews find fewer defects than people expect.** Developers name defect-finding as the main goal of
  review, but reviews find fewer defects than expected. Much of their value is in understanding the
  code (Bacchelli and Bird, 2013, ICSE, pp. 712–721,
  [doi:10.1109/ICSE.2013.6606617](https://doi.org/10.1109/ICSE.2013.6606617)).
- **Most findings do not change behaviour.** 75% of the defects that reviews find affect evolvability
  (how easily the code can be read and changed), not what the program does (Mäntylä and Lassenius,
  2009, IEEE TSE 35(3), pp. 430–448,
  [author's page](https://mmantyla.github.io/wiki/What+Types+of+Defects+Are+Really+Discovered+in+Code+Reviews%253F.html)).
  This is why I tie the fail rule to severity.
- **Skipping review has a measurable cost.** In Qt, VTK and ITK, components with low review coverage or
  low participation had up to 2 and 5 more post-release defects, respectively (McIntosh et al., 2014,
  MSR, pp. 192–201, [doi:10.1145/2597073.2597076](https://doi.org/10.1145/2597073.2597076)).
- **Reviewing slowly finds more.** At a review rate of 200 lines an hour or less, reviews found more
  than half of the code defects (Kemerer and Paulk, 2009, IEEE TSE 35(4), pp. 534–550,
  [doi:10.1109/TSE.2009.27](https://doi.org/10.1109/TSE.2009.27); abstract only, which I did not check
  against the full text).
- **Large reviews find less per line.** The SmartBear study of a Cisco team found that the density of
  defects found falls beyond 200–400 lines per review and above about 500 lines an hour
  ([SmartBear](https://smartbear.com/learn/code-review/best-practices-for-peer-code-review/); a
  vendor white paper, not peer-reviewed). The lab's whole changes (28–215 lines) and its increments
  (median 3.5 lines) are below that range.
- **LLM reviewers in industry.** 73.8% of an LLM reviewer's comments were resolved, but pull requests
  took longer to close (5 h 52 min rose to 8 h 20 min), and developers reported faulty or irrelevant
  comments (Cihan et al., 2025, ICSE-SEIP, [arXiv:2412.18531](https://arxiv.org/abs/2412.18531)).
- **LLM reviewers on a benchmark.** On 1,000 real pull requests, current LLM review systems
  "underperform". Combining several reviews raised F1 (a combined score of precision and recall) by up
  to 43.67% (Zeng et al., 2025, [arXiv:2509.01494](https://arxiv.org/abs/2509.01494); preprint).
- **Wrong results without errors are common in ML code.** In Keras and TensorFlow, 77 reproducible
  bugs gave wrong behaviour with no crash and no error message (Tambon et al., 2024, Empirical Software
  Engineering 29(1), art. 10, [doi:10.1007/s10664-023-10389-6](https://doi.org/10.1007/s10664-023-10389-6)).
  This is the kind of bug that makes a good approach look bad.

All of these studies concern human reviewers or other settings. How far they carry over to an LLM
reviewer of research code is my conjecture.

## 3. Designs compared

The session counts and the "trials on unreviewed code" figures come from my replay of the test lab's
timeline. The replay assumes that every review passes and that coverage is shared across the problem.
For designs without a hold, the range covers a review delay of 0 to 60 minutes. Designs with a hold
assume that students wait for the review.

| Design | Catches | Lets through | Sessions (replay) | Trials on unreviewed code | Change to package C | Spec |
| --- | --- | --- | --- | --- | --- | --- |
| (a) As built | Bugs in any cited commit, before a claim | Budget spent on buggy code before the report | 34; at most 3 per report | 326–400 (57–70%) | None | — |
| (b) The last commit vouches for all | Bugs in the last commit | Results from code no reviewer saw | 31 | as (a) | Drop the tree rule in `cover`; weakens D-135 | Revert D-135 (1) |
| (c) Cite only trials at reviewed commits | As (a) | As (a); about 23% of a report's trials must be rerun or dropped | ≤ (a) | as (a) | Refuse in `submit_report` | New refusal |
| Per-commit verdicts in one session | As (a) | As (a) | 31; at most 1 per report | as (a) | Small (Section 5) | 5.5.3 items 2 and 4 |
| Early review, no hold | Bugs after the first batch | Most of the budget: whole approaches run within 21 min | 36 | 301–371 (52–65%) | Trigger in `submit_trial` | New trigger |
| **Early review with hold at each new commit, plus per-commit verdicts** | Bugs before the second batch on any new code | One batch per new code version | **42** | **98 (17%)** | Moderate (Section 5) | New trigger and refusal |
| Hold at the first new code only | As above, for the first version | Later code changes until the report | 37 | 142 (25%) | As above | As above |
| Depth by risk | — | A bug in a file classed as low-risk | — | — | Needs a classifier of files (new code) | New rule |
| Review budget per approach, student's choice | What the student asks to review | What the student does not ask to review | Set by the budget | Depends on the student | New counter and refusal | New setting |
| Fail only on blocker or major | Same defects | Minor issues, which go to the author as news | Fewer rechecks | — | A check in `submit_review` | Item 4, role file |

**Depth by risk.** The lab cannot tell reliably which files hold data loading, the loss or the seeds.
The tool-call limit already grows with the diff, and the seventh addendum (C1) already makes each
review start from the nearest covered commit. In effect, a small change already gets a small review.

**Budget per approach.** A budget that students spend at their own discretion conflicts with
Q-TRUST-7, under which review is mandatory at every claim. `request_review` already exists for
reviews that students ask for, and the hold limits how many can be open at once.

## 4. Recommended design

1. **Coverage stays (a).** A pass covers its head, any commit with the same files, and each commit it
   explicitly vouches for.
2. **Per-commit vouching.**
   - Each trigger passes the uncovered commits it needs into the assignment (`detail["commits"]`):
     a report passes its trial and candidate commits; a nomination passes its one commit.
   - The reviewer reads `git log -p base..head` and submits `vouched`: the commits it passes, in
     addition to the head.
   - Each vouched commit needs a finished, passing `review_test` at it.
   - The review's verdict and its failed range are unchanged. If the reviewer finds a fault in an
     intermediate commit that a later commit fixed, that commit is simply left out of `vouched`.
3. **Early review with a hold** (phase 2, agent trials). When `submit_trial` is called at a commit
   that is not covered:
   1. *First batch at this commit:* the batch runs, and the lab starts a review, unless another review
      of the same approach is pending. In that case the call is refused with `unreviewed`. This stops
      a student from making a new commit for every batch.
   2. *Later batch, review pending:* refused with `unreviewed`, naming the review.
   3. *The code failed review:* refused with `review_failed`.
   Configuration-only batches at covered code are never held.
4. **Fail threshold.**
   - Each finding's `severity` must be `blocker`, `major` or `minor`.
   - A `pass` is refused when any finding is a blocker or major.
   - A `fail` is refused when there is none.
   - The rule that an undocumented trick fails the review (R5-31) stays, as a major finding.
5. **Budget after a failed review.** The postdoc's role file says that, after a failed review, it
   should consider giving the approach rerun budget with `allocate_budget`. This protects a good
   approach whose bug was found late. It is role text only.
6. **The report and nomination triggers stay.** With the hold in place, they usually find the code
   already covered and start nothing.

## 5. Changes to package C

All line counts below are estimates.

- **`records.py`:**
  - `Review.vouched: list[str]` (an author field);
  - `ReviewFinding.severity` becomes `Literal["blocker", "major", "minor"]`.
- **`Checkers.coverage`:**
  - the line that builds `cover[rid]` also adds `vouched` commits that lie in the range and in the
    assignment's `commits`;
  - `pending` also lists the assignment's `commits`;
  - the coverage rule's paragraph gains "or a commit the pass vouched for";
  - the model-based randomized test gains vouched commits. About 5 lines plus the tests.
- **`Checkers.review_of` and `report_review`:** take the list of commits and store it in `detail`.
  `report_review` passes the report's commits, not only the tip. About 10 lines.
- **`Checkers.submit_review`:** checks the vouched commits and the severity rule. About 15 lines.
- **`submit_checker_trial`:** the reviewer may name one of `detail["commits"]`. This reuses package L's
  check of `commit`. About 5 lines.
- **`Submission.submit_trial`** (the hold): `review_of` with a `start` of kind `first_batch` for the
  first batch, otherwise `Checkers.require` with no `start`. Both refusals already exist. About 10
  lines.
- **Role files:**
  - `reviewer.md`: per-commit vouching and the severity rule;
  - `student.md`, line 84: "your first batch on new code starts its review; further batches wait for
    it";
  - `postdoc.md`: rerun budget after a failed review.
  The role-file tests must be run.
- **Possibly a recheck setting.** Early reviews make the one-recheck limit (D-135, further addendum,
  ruling 1) bite sooner: two failures end an approach before it has really been tested. A setting
  `checkers.reviewer.max_rechecks` (default 1, as built) would change the `dead` test in `unresolved`.
  This is for the owner to decide.
- **Spec:**
  - Section 5.5.3: item 1 (the new trigger), item 2 (vouched commits are covered), item 4 (a test at
    each vouched commit) and item 5;
  - the `review` record row;
  - the `submit_trial`, `submit_review` and `submit_checker_trial` rows;
  - a D-134 addendum.

Because the hold adds a trigger, it partly reverses the owner's Q-TRUST-7 choice of (b) over (a). It
therefore needs the owner's explicit assent.

## 6. Confidence

- **Measured (sure):**
  - the Phase 1 severity counts (from the 12 review notes);
  - the test-lab counts in Section 2.2;
  - the token counts per tool call of the student sessions.
- **Counted by hand (fairly sure):**
  - the Phase 2 rounds and findings. The log is prose, and my grouping into rounds may be off by one
    or two;
  - the link between trials and commits, which I recovered for 575 of 616 trials. A few trialled
    commits are missing from the mirror.
- **Estimated:** the reviewer's tool calls, tokens and wall time; the review delay (not measured); the line counts in Section 5.
- **Replay assumptions:** every review passes; students wait under a hold; the timeline is Phase 1's,
  when students had no reason to change their behaviour for review.
- **Conjecture (mine):**
  - that research problems with longer trials and more code would show larger gains from per-commit
    vouching and a smaller cost from the hold;
  - that the human-review literature carries over to LLM reviewers;
  - that the fail threshold reduces false failures without letting real bugs through.
- **Not representative:** the test lab is a small problem whose trials take minutes, run with a
  stand-in professor. Its commit counts are low, and the observation that no fix commits were made
  says little about real labs.
