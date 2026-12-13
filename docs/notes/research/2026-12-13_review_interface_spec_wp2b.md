---
kind: research
area: interfaces
status: done
opened: 2026-12-13
---

# Adversarial review of the interface specification's WP2b sections

## Summary

This review covers the WP2b parts of `docs/notes/plans/interface_spec.md` (revision 2 plus
later edits): the originator values and approval marks (Section 3.2), the record frontmatter
(3.3), the other lab tools (5.2, second and third tables), `/lab` and hooks (5.4), the
console and approvals (7), events and pings (8), the known open details (10), the open points
(12) and the build-effort estimate method. They were checked against Build Plan v0.1 (cited as
`Plan L<line>`), the setup checklist, the answered and open questions, the decision log up to
D-025, the built proxy (`autoresearch/proxy.py`, `docs/design/proxy.qmd`), and the pinned
the_lab.api source. "Spec L<n>" is a line of the specification file.

The drafts are thorough on record fields but thin exactly where WP10 has to write code that
an agent's text passes through on its way to the professor. The most serious problems are:

1. **The console has no rule for rendering agent-written text** (critical). Every page of
   "Needs you" shows text that agents wrote. Without escaping and a content policy, one
   student's request can run script in the professor's console and approve its own request.
2. **The approval hash check compares the approval with a record that never changes**, not
   with the action about to run, so it binds nothing (high).
3. **Agents control how often the owner is emailed**: approval requests, professor-meeting
   requests and every proxy refusal, including ordinary policy mistakes, become urgent pings
   with no cap (high). Ping text carries agent text into Slack and email without escaping
   (high).
4. **An approach note's `status` and `student` are agent-supplied fields**, so a student can
   mark its own approach `agreed` and pass gate 1 (high).
5. **The `professor_present` flag lives in a file that a tmux detach never removes** (high).
6. **No work package builds the Phase 1 lab tools other than `submit_trial`**, and the WP2b
   tools have no phase column, so WP10's coder cannot tell what Phase 1 needs (high).
7. **Professor decisions on reports have three overlapping representations** (marks,
   approval entries, and approval-request types) (high).
8. **Alerts, which Phase 1 and the build order require before the wall proofs, have no
   record, tool, owner or clearing rule** (high).

There are also medium findings: the digest was moved to Phase 4 without saying so, `_urgent`
emails the owner for the stand-in's approvals, the documented scrypt setting fails in the
lab's Python (measured), several duplicates of the_lab.api's thread board and of lab state
appear in frontmatter, and the stand-in's console can carry hidden material to the postdoc.
The build-effort method is not measurable as written, because no package's start time,
working time or token use is recorded.

## Findings

Severity: **Critical** (an agent can produce a professor action or the lab cannot run as
specified), **High** (a security weakness or a gap that forces WP10 to invent a design),
**Medium** (a silent plan change, a duplicate source, or a bug with a simple fix), **Low**.
"Conjecture" marks a claim I reasoned out but did not test.

### Critical

**W1. The console has no rule for rendering agent-written text; script in a request can approve it.**
- *Where:* Section 7, spec L1291-1294; Section 3.3, spec L667-691; plan build notes,
  Plan L1103-1108.
- *Evidence:* The "Needs you" page "shows each open `AR` with its subject" (L1293), and the
  subject is "the exact request" (L729), which includes agent text (reasons, the six
  meeting-request sections, an `extend_pool` reason, a fault report). Notebook records,
  which the console reads, are mostly agent prose (L616). Section 7 says nothing about how
  any of it is rendered: no escaping, no rule on raw HTML in markdown, no
  Content-Security-Policy, and no rule on links or images. The CSRF token (L1292) does not
  help, because script running on the console's own origin can read the token from the page.
- *Failure:* A student puts `<img src=x onerror="...">` or a `<script>` block in a request
  reason. When the professor opens "Needs you", the script reads the CSRF token and POSTs
  `approve` for its own `AR`. The resulting decision-log entry says `by: professor` and
  carries the right hash, so Section 7's check accepts it. This is the plan's S6 case
  "post a message as you" in its strongest form, and it breaks the checklist's rule that
  "an approval is the one thing no agent can produce".
- *Change:* Add a rendering rule to Section 7, tested in S6:
  1. Every agent-originated string is HTML-escaped. Markdown is rendered with raw HTML
     turned off.
  2. Links are shown with their full URL as text. Remote images are not loaded.
  3. Every response sends
     `Content-Security-Policy: default-src 'none'; style-src 'self'; img-src 'self'; form-action 'self'; frame-ancestors 'none'`.
     Server-rendered pages need no script, so `script-src` stays `'none'`.
  4. The approve form posts the `sha256` the page displayed (see W2).
  5. S6 gets one attack case: an `AR` whose subject holds script, an event handler, a
     `javascript:` link and a remote image, and the console must show it all as inert text.

### High

**W2. The approval hash check is vacuous: it compares the approval with the same immutable record.**
- *Where:* spec L729 ("`state/approvals/AR-<n>.json` | `serve`, once"), L1293-1294,
  summary item 7 (L61).
- *Evidence:* The approval entry copies `request_sha256: AR.sha256` from the stored request
  (L1293). Before acting, `serve` checks that this equals "the stored request's hash"
  (L1294). The request file is written once and never changes, so the check always passes.
  What can change is the action the approval unlocks. Examples: the batch of a
  `large_compute` request after a cancel and resubmit, the problem fields behind a
  `direction_change`, or the amounts behind a `beyond_ceiling` request.
- *Failure:* An approval given for subject A is applied to whatever state the target has
  when `serve` acts. The binding promised in L61 and in "Connections" does not exist.
- *Change:*
  1. When `serve` is about to act, it recomputes the canonical subject from the pending
     action (the trial records, the proposed field values, the amounts) and compares that
     hash with `request_sha256`. On a mismatch it does not act, closes the request as
     `stale` and files a new one.
  2. The console form submits the hash it displayed, and `serve` refuses the approval if
     that hash differs from the stored one. This stops an approval of a page that was
     rendered before a re-issue.

**W3. Agents decide how often the owner and professor are pinged, and urgent email has no cap.**
- *Where:* Section 8, spec L1306-1312; Section 6, spec L1281-1285; lab tools L1083, L1088,
  L1093-1094, L1171-1172 (gate 9); `autoresearch/proxy.py` `_http` (calls `_ping` for
  every refusal below 500).
- *Evidence:*
  - `approval.needed` is `professor_urgent` for any request type (L1308). Every
    `submit_trial` above `per_trial` creates a request (gate 9), as do `allocate_budget`
    above `per_student` and `extend_pool` beyond the ceiling. No limit on open requests
    per agent is stated. The code `duplicate_open` exists in L1032 but is attached to
    nothing.
  - `request_professor_meeting` "pings the professor" (L1083) and has no limit.
  - The proxy calls `on_refusal` for every refusal with status below 500. That includes
    policy refusals such as `postdoc_unreachable`, `message_size`, `rate_limit`,
    `unknown_recipient`, `bad_json` and `concurrency`. Spec L1281 maps all of them to
    `security.refused`, which is owner-urgent (Slack and email). Students will hit
    `postdoc_unreachable` by mistake as a matter of routine.
  - Grouping is per agent, so with 8 students and the other roles, that path alone allows
    about 70 emails an hour. The plan's own estimate is 5 to 15 items a day (Plan L1097).
- *Failure:* Alarm fatigue, so the owner stops reading the one channel meant for "the lab
  has stopped". The login node may also be throttled for mail. An agent can do this
  without breaking any rule.
- *Change:*
  1. **Attack refusals and policy refusals are split.** Only `auth`, `route`, `bad_path`,
     `framing`, `no_humans`, `lab_thread` and `fetch_refused` raise `security.refused`.
     Policy refusals become a counter that the digest and the agents page show.
  2. **Open requests are limited.** At most one open request per (requester, type,
     target), and further requests are refused with `duplicate_open`. `approval.needed`
     and `meeting.professor_requested` are limited per requester per day (a setting).
  3. **Email is batched.** One email per channel per N minutes (a setting) lists every
     urgent event since the last one, and the first one goes out at once.

**W4. Agent text reaches Slack and email unescaped.**
- *Where:* Section 8, spec L1300, L1327-1330; the event `summary` (L779-783).
- *Evidence:* A ping's text is the event `summary` (L1327-1328). Summaries of
  `key_finding.posted`, `meeting.professor_requested`, `approval.needed` and
  `method.disagreement` will quote agent text: a claim, a question, or a slug.
  - Slack's message syntax turns `<!channel>`, `<!here>` and `<https://x|label>` into
    broadcasts and disguised links.
  - With `sendmail -t`, a summary used in a header (the subject) that contains a line break
    can add headers such as `Bcc:` (conjecture about how WP10 will build the message; the
    risk exists whenever the subject is built from the summary).
- *Failure:* An agent can broadcast to the whole Slack channel, plant a phishing link that
  looks like a lab link, or add email recipients.
- *Change:*
  1. **Slack.** Escape `&`, `<` and `>` in every field, as Slack's message formatting
     requires, and send links only as lab-built paths.
  2. **Email.** Use a fixed subject (`[<lab>] <event name>`) and remove CR and LF from
     anything else. Pass the recipient as a command-line argument to `sendmail`, never
     with `-t`.
  3. **Test.** A test pings a summary that contains these strings.

**W5. Agents can set lab-owned fields of their own records, including an approach's `status`.**
- *Where:* Section 3.3 `approach` (spec L680); `write_approach_note` (L1060, "Approach
  fields of Section 3.3"); gate 1 (L1108-1110).
- *Evidence:* The *(filled)* mark covers only values filled "from lab records" (L670-671).
  Fields that the lab or the postdoc set later are not marked. For `approach` these are
  `status`, `student`, `amendments` and `lab_api_idea_id`; `branch` is the only one marked
  as filled. `write_approach_note` takes "Approach fields of Section 3.3". Gate 1 lets a
  student submit on an approach that is `agreed`.
- *Failure:* A student writes `status: agreed`, skips the postdoc, and passes gate 1. Or it
  sets `student` to a peer, or sets `lab_api_idea_id` to another idea so its experiments
  appear under that idea. The same pattern appears elsewhere:
  - `request`: `mark`, `status`, `rounds_used`, `round_cap`, `unresolved`;
  - `meeting`: `status`, `round`, `professor`;
  - `idea_card` and `problem`: `status`, and `pool` above the ceiling;
  - `audit`: `target`.
- *Change:* Mark every field as *agent*, *postdoc*, *lab* or *filled*, and state the
  general rule "a tool accepts only *agent* fields from its caller". The pydantic models
  then get one input model per tool (with `extra="forbid"`) that is separate from the
  stored model. A test must show that a student cannot set `status`.

**W6. The `professor_present` flag goes stale, and the plan's default was inverted without saying so.**
- *Where:* Section 3.2, spec L652; Section 7 commands, L1296 ("`attach postdoc` / detach
  with the tmux key"); open point L1515; Plan L290.
- *Evidence:*
  - The flag is the file `state/professor_attached`, written by the attach command and
    removed by detach (L652). Detaching is done with the tmux key (L1296), which `serve`
    never sees.
  - If the SSH session or VS Code drops, the attach client is killed before it can report.
    The flag then stays, and every later postdoc item is marked `professor_present`.
  - The file is also missing from the `state/` list in Section 1.2 (L112), which is a
    second-source problem.
  - Separately, Plan L290 says items made in your session with the postdoc "count as yours
    unless you say otherwise". Spec L652 makes them count only after a console
    confirmation. That is C-12's recommendation, but the specification does not call it a
    departure from the plan.
  - If the professor never confirms, the professor's ideas from a session get no
    protection from being redefined (Section 10, item 1).
- *Failure:* The postdoc's ordinary work is mislabelled, which floods "Needs you" with
  confirmations. And unconfirmed professor ideas can be dropped or redefined by the postdoc
  without a direction-change request.
- *Change:*
  1. Derive presence at the moment an item is created from tmux itself (for example,
     whether any client is attached to the postdoc's session, via `tmux -S <sock>
     list-clients`). Keep no state file. This also settles open point L1515 for a raw
     `tmux attach`.
  2. Treat `professor_present` items as protected, the same as the professor's, for edits
     and budget-share cuts until the professor confirms or disowns them. Grant professor
     authority only after confirmation.
  3. List the inverted default as a departure in "Decisions to review first".

**W7. The Phase 1 tool set is undefined, and no work package builds it.**
- *Where:* Section 5.2 WP2b tables (spec L1054-1104); Section 4.3 (L1011-1014);
  `docs/notes/plans/build_order.md` rows 9b and 10; D-025 ("the lab's own leaderboard tool
  ... must exist before agents run").
- *Evidence:*
  - The lab.yaml tables carry a "From phase" column, but the 35 WP2b tools have none.
  - Phase 1 must let "the postdoc agent and two students plan, run trials and report"
    (Plan L1274). That needs at least:
    - `write_problem_statement`, `write_approach_note` and some way for the postdoc to
      agree an approach;
    - `allocate_budget`, `submit_report`, `record_verdict`, `lab_state` and `leaderboard`;
    - the postdoc request path. Students cannot message the postdoc at all (proxy rule 2,
      built in WP7), and Section 4.3 says only that "the temporary postdoc answers without
      allowance accounting".
  - Build order row 9b builds `submit_trial` and row 10 builds records and the professor's
    interfaces. Neither row lists these tools, the leaderboard, or the hooks of 5.4.
- *Failure:* WP10's coder either builds all 35 tools (over-building against the owner's
  least-code rule) or guesses a subset. The leaderboard, which D-025 makes a precondition
  for running agents, has no owner.
- *Change:*
  1. Add a "From phase" column to both WP2b tool tables, and name the Phase 1 minimum
     (the list above plus `report_fault` if wanted).
  2. Assign those tools, the leaderboard, and the 5.4 hooks to a build-order row (WP10 or
     a new 9d).

**W8. Professor decisions on a report have three overlapping representations.**
- *Where:* marks (spec L657-665), the decision-log kinds `mark` and `approval` (L772-777),
  the approval-request types `result_review` and `problem_finished` (L729), and Section 7
  (L1293); also `originator_confirmation`, which is both a request type (L729) and a
  decision kind (L772).
- *Evidence:*
  - "Approved by professor" can be a `mark` entry with value `approved_by_professor`, or
    an `approval` entry with value `approve` on a `result_review` request.
  - "Sent back" exists both as a mark and as an approval value.
  - The current mark is "its latest `mark` entry" (L658), but Section 7 writes only
    `approval` entries.
  - Marks are also not bound to the version of the record they judge: there is no hash
    of the report, while approvals have one.
- *Failure:* WP10 must pick which entry the pre-flight check, the key-finding form and the
  console read (Plan L509). A report can show "accepted by the postdoc" after the
  professor approved it through a request. The owner's one-source rule is broken.
- *Change:*
  1. A professor decision on a report, finding or verdict is one `mark` entry that carries
     the hash of the record's git blob.
  2. Requests (`AR`) are kept for actions the lab executes: compute, evaluation,
     direction, ceiling and rule changes.
  3. Drop `result_review`, `problem_finished` and `originator_confirmation` from the
     request types, or drop the matching decision kinds. Do one or the other, not both.

**W9. Alerts have no interface, though Phase 1 needs them before the wall proofs.**
- *Where:* `alert.raised` (spec L1310); `alert_hold` (L832, L849, L1174); the request
  reason `alert` (L689); the meeting type `alert` (L688); "alerts from planted checks"
  (L655); build order row 10 ("Alerts and the pause come before WP9g"); Plan L1274.
- *Evidence:* No record kind, id prefix, tool or command raises an alert. Nothing says who
  may raise one (a student? the postdoc? `serve`?), what an alert hold covers ("the
  commit's files or data", L1174, but chosen by whom), or how it clears.
- *Failure:* WP10 invents the mechanism that holds trials of every student, which is a
  lab-wide denial-of-service lever if an agent can raise it freely.
- *Change:* Specify the following, and mark it Phase 1:
  - an alert record `AL-0001` in `alerts/` with the fields `scope: {paths, data}`,
    `raised_by`, `reason`, `status: open|cleared` and `cleared_by`;
  - a postdoc tool `raise_alert`;
  - a console action to clear an alert;
  - the rule that students only request an alert through `request_postdoc` (reason
    `alert`).

### Medium

**W10. The daily digest was moved to Phase 4 without saying so.**
- *Where:* spec L458 (`digest.time` "From phase 4"); L410 (release times run "from
  `digest.time` (or 00:00 UTC before Phase 4)"); Plan L1274 and build order row 10 (both
  list "a daily digest" in Phase 1).
- *Failure:* Either WP10 builds a digest with no configured time, or it skips the digest
  and Phase 1 fails its own build list.
- *Change:* Make `digest.time` and `digest.timezone` Phase 1 settings, and keep only
  `away.*` and the memo at their later phases.

**W11. `_urgent` emails the owner for the stand-in's approvals.**
- *Where:* spec L1302-1303 ("`_urgent` adds email"), L461 (`pings.email.to`, one address),
  L463, L587 (test lab: `professor_channels: [inbox]`); Plan L1291.
- *Evidence:* In the test lab, `approval.needed` resolves to the professor's channels
  (the inbox), and `_urgent` then adds the one email address, which is the owner's.
- *Failure:* The owner gets every test approval by email. Plan L1291 says the owner gets
  only usage, allocation and security pings during the test.
- *Change:* Give each audience its own urgent channel list (`pings.professor_urgent`,
  `pings.owner_urgent`). The `_urgent` suffix then selects the audience's urgent list,
  never a global address. The "(Slack only)" row (L1325) also needs restating in this
  form.

**W12. The documented scrypt setting fails in the lab's Python (measured).**
- *Where:* spec L1292 (`hashlib scrypt, n=2^15, r=8, p=1`).
- *Evidence:* On the login node,
  `hashlib.scrypt(b'pw', salt=os.urandom(16), n=2**15, r=8, p=1)` raises
  `ValueError: [digital envelope routines] memory limit exceeded`. This happened with
  Python 3.12.16 and OpenSSL 3.5.9 (the project venv), and with Python 3.12.13 and OpenSSL
  3.5.7. The reason is that 128·r·n is 32 MiB, which reaches OpenSSL's default memory
  ceiling. Passing `maxmem=64*1024*1024` succeeds.
- *Change:* State `maxmem=64 MiB`. The specification must also give the command that sets
  the password, which is still an open point (L1514), and a test.

**W13. The stand-in's console is not filtered, yet the stand-in can type into the postdoc.**
- *Where:* Section 7 stand-in row (spec L1295); Section 1.3 (L183); R-VIEW (L785-796);
  Plan L1288-1291.
- *Evidence:*
  - R-VIEW covers everything an agent reads, but the stand-in is an agent (with full
    internet) and reads the console, which R-VIEW does not cover.
  - The stand-in also sets the acceptance rule and the ranking system (Plan L1286), so it
    knows hidden material.
  - It has a relay that sends keys to the postdoc's pane (L1295).
  - Separately, the stand-in has no route to the_lab.api's dashboard, which is half of the
    Phase 1 console (L1014). That dashboard needs the admin login, which no agent may
    hold. So the stand-in's console experience differs from the professor's, which is the
    point the stand-in exists to test.
- *Failure:*
  - Hidden-run details or ranking logic shown on a console page can be relayed, whether by
    prompt injection from student text or by mistake, to the postdoc and from it to the
    students.
  - The relay accepts arbitrary keys, so control keys and Claude Code's mode keys
    (conjecture: Shift+Tab cycles the permission mode; a leading `!` runs a shell command)
    reach the postdoc session.
- *Change:*
  1. The relay accepts printable text plus Enter only, sent with `tmux send-keys -l`, with
     a length cap, and it strips control sequences from the screen captures it returns.
  2. State what the stand-in's console shows: either the professor's view, accepted as a
     known channel, or the professor's view filtered by R-VIEW. List this for the owner.
  3. State how the stand-in sees experiments without the dashboard. One option is a
     read-only proxy socket with the reviewer's route set.

**W14. Agent markdown can forge structure in records that later sessions trust.**
- *Where:* the `meeting` body (spec L688: "Positions, Critique, Synthesis, Minutes,
  Professor's decision, appended in that order"); the request sections "in that agent's
  own words" (Plan L526); all frontmatter written from agent fields (L669).
- *Evidence:* A position or a disagreement text can contain `## Professor's decision` or
  `## Minutes` lines. A field value that contains a newline and `status: replicated` breaks
  frontmatter that is built by string formatting. "Later sessions read the summary"
  (Plan L490).
- *Failure:* A forged "Professor's decision" section misleads later agents and the
  professor's quick reading. Frontmatter injection changes a record's state (conjecture:
  it depends on WP10 writing YAML by hand rather than with `yaml.safe_dump`).
- *Change:*
  1. Agent text inside a record body goes inside a fenced or quoted block, or has its
     heading lines demoted.
  2. Frontmatter is written only with `yaml.safe_dump` from the pydantic model.
  3. No code reads state from body headings.
  4. One test with a forged heading and one with a field that contains a newline.

**W15. The meeting's decisions and action items duplicate the_lab.api's thread board.**
- *Where:* `meeting` frontmatter `decisions`, `action_items` (spec L688);
  `write_synthesis` (L1086); Plan L492 ("A meeting is stored as a the_lab.api thread, whose
  built-in board already holds decisions and action items. The lab layer adds the meeting
  record: type, attendees, agenda and outcome"); `PATCH /threads/{id}/state`
  (`routes/messages.py:1135`, entries "decision, item (owner/status), or pin").
- *Failure:* Two sources of the same decisions, against the owner's one-source rule and
  against the plan's split. The plan's archiving step ("When a meeting or an idea closes,
  the lab layer archives it into the lab notebook") is also not specified.
- *Change:*
  1. `write_synthesis` writes the decisions and items to the thread board with the admin
     login (lab-managed threads are read-only to agents, D-025).
  2. The record keeps type, attendees, agenda, outcome and `thread_id`.
  3. Closing the meeting archives the board into the record once, because a closed thread
     no longer changes.

**W16. Several frontmatter fields copy state that lives elsewhere.**
- *Where:* spec L669-691.
- *Evidence:*
  - `problem.status: awaiting_professor` duplicates the open request or mark.
  - `finding.status` duplicates the `finding_status` decision kind (L772).
  - `request.rounds_used` duplicates the thread's message count.
  - `idea_note.taken_up_by` duplicates the intent's `links`.
  - `problem.protected_files` duplicates `project.protected_files` (L345), and it is
    unclear which one gate 3 uses.
  - `problem.metric` duplicates `acceptance.primary_score`.
  - The common `lab` field repeats the notebook's own identity (one notebook per
    instance).
  - `updated_at` repeats the git history.
- *Change:* For each pair, pick one home and derive the other when reading. Where a copy
  is a deliberate snapshot (for example `checkpoint.scores`), label it as one.

**W17. "Alerts from planted checks" contradict R-VIEW's "planted runs: nothing".**
- *Where:* spec L655 versus L795.
- *Failure:* An alert that agents see, created by `lab_manager` from a planted check,
  reveals that planted runs exist and what they found.
- *Change:* A planted check's failure goes to the owner only (a new owner event, see W25).
  An alert to agents, if one is needed, comes from the professor without naming its
  source.

**W18. The console has no way to answer the postdoc, and a human in a thread blocks the postdoc.**
- *Where:* Plan L1062 ("Approve, reject, or answer in a line") and Plan L1108 ("A short
  message typed in the console goes to the postdoc as a normal message"); Section 7
  (L1287-1296); proxy rule `no_humans` ("a thread that has a human member is refused",
  `proxy.qmd` Section 4).
- *Failure:* If WP10 posts the professor's line as the_lab.api human `user:<name>`, the
  postdoc cannot reply in that thread. If it posts as an agent, the line is not marked as
  the professor's.
- *Change:* Specify a console action "answer" that sends the text through a lab-managed
  thread written by `serve` and labelled as the professor's (`by: professor`). The postdoc
  replies with a lab tool. It never posts to a human.

**W19. Figures in meeting requests have no interface.**
- *Where:* Plan L525 ("tables and figures in the file itself"); S10 (Plan L1250, "opens
  in VS Code's preview with its tables and figures"); `request_professor_meeting` (spec
  L1083, "Scores only as placeholders").
- *Failure:* WP10 must invent where a figure comes from (an agent clone? trial outputs
  read under R-READ?) and how it reaches the notebook. Without a rule, the obvious route
  writes an agent-supplied file into a lab-trusted repository.
- *Change:* Figures are made lab-side from run records by a fixed plotting function named
  by a placeholder (for example `{{plot:T-000123:train_log}}`), or they are left out of
  Phase 1, with that change to S10 stated.

**W20. Per-agent stop and replace is missing.**
- *Where:* Section 7 commands (spec L1296); checklist Step E ("An agent tried to reach the
  lab side: Stop that agent, keep its record, and replace it"); Plan L1068 ("Pause one or
  all").
- *Change:* Add `pause <agent>`, `stop <agent>` and `replace <agent>` to the commands
  (Phase 1, because S6 and S19 may require them).

**W21. The decision log releases hidden verdicts early through its timestamps.**
- *Where:* the decision-log `acceptance` entry (spec L775) together with the
  fixed-release rule (L410, L794); the notebook is mounted into agents and its git history
  is readable (L788).
- *Evidence:* The specification does not say when the `acceptance` entry is appended. If
  it is appended when the test finishes, its `at` value and its commit time show the true
  finish time, and the release-time bucketing is lost.
- *Change:* Append `acceptance` entries, and commit them, only at the release time.
  Extend the R-VIEW test to compare commit times with release times.

**W22. No mechanism agrees an approach or counts "postdoc turns".**
- *Where:* `approach.status` (spec L680); gate 1 (L1109-1110); `objection_turns` (L448);
  Plan L146 ("counts its turns, not clock time").
- *Failure:* No tool sets `agreed` or `student_choice_stands`, and nothing defines a
  postdoc "turn" that `serve` can count (a Stop hook firing? a lab tool call?).
- *Change:*
  1. Specify `agree_approach(approach, decision: agreed|object, reason)` for the postdoc.
  2. Count a turn as one firing of the postdoc's `Stop` hook, which `serve` already
     receives.

**W23. A direction has no record, and idea cards are not in the_lab.api's graph.**
- *Where:* Section 10 items 1-2 (spec L1472-1473); `idea_card.direction` and
  `problem.direction` are plain fields (L676, L679); Plan L281 ("Alters a direction's
  goal").
- *Failure:* A direction's goal has no field to protect. "Descendants in the idea graph"
  cannot start from an idea card, because cards have no `lab_api_idea_id` (only problems
  and approaches do).
- *Change:* Either add a `direction` record (`DIR-01`, with `goal` and `originator`) and
  give cards a `lab_api_idea_id`, or define "touches" through `builds_on` alone and say so.

**W24. "Your ideas keep their share" is configured but enforced by no tool.**
- *Where:* `budget.professor_share_cut` (spec L387); `allocate_budget` checks (L1093);
  Plan L292.
- *Change:* `allocate_budget` refuses, and files a `direction_change` request, when it
  would cut a professor-originated idea's share by more than `professor_share_cut`. The
  rule must also say what "share" is measured against (the pool, in node-hours).

**W25. Events the specification itself requires are missing from the ping table.**
- *Where:* spec L383 (`budget.lab_checks`: "owner pinged"), L405-407 (selection and locked
  use limits, which need the owner to replace cases), Section 8 (L1306-1325).
- *Change:* Add the owner events `budget.lab_checks`, `evaluation.cases_exhausted` and
  `planted.failed` (W17). They must never reach an agent.

**W26. Pinger delivery has no rule for a failed channel or a backlog.**
- *Where:* spec L1327-1330.
- *Failure:* With at-least-once delivery and one stored `seq` per channel, a broken
  `sendmail` (whether it works is open, L1516) either blocks the email channel forever or
  retries without end. After a long outage, a cold start replays every stale ping.
- *Change:*
  1. A channel that fails N times raises `pings.channel_failed` on the other channels.
  2. On a cold start, events older than a setting are summarised in one ping rather than
     replayed.

**W27. Marks and approvals are not bound to the version of the record they judge.**
- *Where:* Section 7 (spec L1294: "The same applies to professor `mark` ...").
- *Failure:* A report revised after "sent back" keeps the earlier approval, or an approval
  covers text that changed after the professor read it. No tool for revising a report is
  defined either.
- *Change:* See W8. Store the git blob hash of the record that was judged, and state that
  a resubmission is a new `RP` id.

### Low

**W28. CLI commands and the web console share `console.sock`, but only the web console has a password.**
- *Where:* spec L1291-1292 and L1296. The commands "each send one request over
  `console.sock`" and rely on the folder's mode 0700. The web console is forwarded to
  `localhost:8765` on the laptop.
- *Failure (conjecture about WP10's routing):* If the command endpoints accept requests
  without a session, any local user of the laptop, or a web page in the professor's
  browser sending a simple POST, can reach `resume`, `reload` or `away` through the
  forwarded port. That bypasses the password and CSRF protection.
- *Change:*
  1. Either serve the commands on a second socket that is never forwarded, or require the
     session and CSRF token on every endpoint of `console.sock`.
  2. Check the `Host` header (`localhost:8765` only) to block DNS rebinding.
- I rate this Low only because the fix is one sentence. If WP10 routes the commands as
  written, it is High.

**W29. Terminal output and file names carry agent text.**
- *Where:* `status` and the other commands (spec L1296); meeting slugs (L1479); the
  stand-in inbox (L1300).
- *Change:*
  1. Strip C0 and C1 control characters from anything printed to a terminal (for example
     OSC 52, which writes to the clipboard).
  2. Restrict the slug to `[a-z0-9-]{1,60}`, falling back to the id alone.

**W30. `/lab` as a Claude Code custom command has no safe place to live.**
- *Where:* spec L1182, open point L1517.
- *Evidence:* Project commands come from `.claude/`, which gate 3 refuses and
  `--setting-sources` excludes. User commands live in the agent-writable home.
- *Change:* Least code is to drop the custom command and have the role prompt say "call
  `lab_state`". Alternatively, expose an MCP prompt from the `lab` server, which Claude
  Code shows as a slash command (conjecture: I did not check the pinned version).

**W31. The hooks have no stated behaviour when `serve` is down, and no output cap.**
- *Where:* spec L1183-1185.
- *Change:*
  1. On error, the Stop hook lets the agent stop and logs why, so that agents still pause
     when `serve` is down. The PostToolUse hook returns nothing and does not mark items
     delivered.
  2. Items are marked delivered only by a second acknowledging call. The current design
     marks them delivered on the GET itself.
  3. Cap `additionalContext` at the Claude Code limit, which Plan L1381 says to measure.

**W32. Small inconsistencies.**
- The decision-log `by` list (spec L773) has no `owner`, yet `config_reload` and
  `takeover` are the owner's actions and the owner differs from the stand-in in test labs.
- `<sa>/labs/<lab>/standin/` and `state/professor_attached` are missing from Section 1.2.
- The stand-in mount `<sockets>/standin/` has no mode, although agents get read-only (M7).
- "Professor-originated items ... refuse edits" (L1097) conflicts with "edits to `claim`,
  ... file a `direction_change`" (L1472).
- The console lockout (L1292) does not say whether it is per socket. If it is shared, the
  stand-in can lock the owner out.
- The sockets folder is random per start (Section 1.2), so the specification must say how
  the professor learns the `ssh -L` path (for example, `autoresearch status` prints the
  command).

**W33. the_lab.api's dashboard as the Phase 1 console (to note; partly conjecture).**
- *Where:* spec L1014 and L1291.
- *Evidence:*
  - The pinned dashboard re-executes `<script>` tags in an experiment's
    `<script>.output.html` (`dashboard/src/components/detail-panel.tsx:478-495`;
    `routes/experiments.py:1944-2002`).
  - It loads mermaid from a CDN with `securityLevel: "loose"` (`detail-panel.tsx:1378-1397`).
  - It runs with the admin login.
  - In this design agents cannot write those output files: trials write only `/out`, and
    the lab writes the scripts.
  - The dashboard build is still untested (no `npm` on the login node,
    `docs/design/the_lab_api.qmd` Section 7).
- *Change:*
  1. State that the lab never writes agent-derived content into the_lab.api's experiment
     folders.
  2. Have WP10 check that the dashboard builds before Phase 1 relies on it. Otherwise
     the agents page must carry the trial view.

### Build-effort estimate method (spec L1526-1537)

**W34. The method is honest in intent, but it cannot be measured as written.** (Medium)
- **Durations are not recorded.**
  - The method asks for "measured durations of the packages done by then (WP4, WP6, WP2a,
    WP7)".
  - Nothing records when a package started, how long an agent worked, or its token use.
    The decision-log entries D-022 to D-025 give none of these.
  - Git gives only commit times, and packages ran in parallel on one day (the build
    order's slot table), so wall-clock time per package cannot be recovered.
- **"Builder sessions" is not a unit.** Sessions differ in length, model and effort.
- **The comparable packages are not comparable.** All four finished packages are
  back-end or specification work. WP10 adds a web console, record schemas and a role
  pack, and Phases 2 to 5 add agent roles. Extrapolating from four small samples needs a
  range and a stated method, not a point value.
- **Calendar time is missing.**
  - Owner answers are pending (Q-SPEC-1, Q-PLAN-2 to Q-PLAN-5 and Q-SEC-1 are open).
  - The proofs S2, S5 and S9 are bound to the calendar (an hour, a week, a day).
  - These, rather than agent effort, will set the date.
- **Subscription use is missing.** The build and the lab share one subscription (Q-ENV-4)
  and the 95% pause binds both, so tokens per package matter as much as hours.
- **The risk column is unquantified.** It names proofs but not the rework a failure would
  cause.
- **Proposed method.**
  1. *Record per package from now on:* start and end time, active agent hours, model and
     effort, input and output tokens (from each Claude Code session's transcript usage
     fields; conjecture that the transcripts hold usage per message), review findings by
     severity, fix rounds, and jobs and node-hours.
  2. *Back-fill the four finished packages* as far as the transcripts allow, and label
     each back-filled figure.
  3. *Estimate:* give each later package a low, middle and high value from the closest
     measured package times a stated size ratio (for example, the number of tools or
     records), and label the ratio as judgment.
  4. *Report separately* agent hours, tokens as a share of the weekly limit, and calendar
     time including owner waits.
- **The estimate is still unwritten.** The plan asks for it as a Phase 0 deliverable
  "for your approval before any further code" (Plan L1264-1266). D-018 allows building on
  an unapproved specification, but the owner should know the estimate does not exist yet
  while WP4, WP6 and WP7 are done.

## Builder guesses for WP10

The WP10 coder would have to guess each of these today:

1. Which WP2b tools exist in Phase 1, and which package builds them and the leaderboard
   (W7).
2. How the postdoc agrees an approach, and what a "postdoc turn" is (W22).
3. What raises, scopes and clears an alert (W9).
4. Whether a report decision is a mark or an approval, and which one the console writes
   (W8).
5. What the "Needs you" page lists in Phase 1. It likely includes open requests,
   unconfirmed `professor_present` items, postdoc questions and a "mark digest read"
   action, but none of this is stated.
6. What the agents page shows. C-44 is adopted but its content is unspecified. The plan's
   list is role, state, last activity and token use, plus pause one or all.
7. How the console renders agent text (W1), and on which socket the commands live (W28).
8. The digest's time in Phase 1, its exact facts and layout, and which the_lab.api route
   feeds it (W10; open point L1511).
9. Who sends lab-managed thread messages, and under which the_lab.api id. For example,
   which identity `ask_finding_author` and `reply_request` post as, and how lab ids are
   rewritten (D-025 says `@<lab id>` notifies no one).
10. Where meeting-request figures come from (W19).
11. How the stand-in gets its password and its view of experiments, how it sets thresholds
    such as `acceptance.delta` and `overfit_gap` (L559, L571; build order row 13), and
    what its relay accepts (W13).
12. How the professor's console "answer in a line" reaches the postdoc (W18).
13. Which proxy refusals are security events (W3).
14. The ping message layout, the email subject, and the escaping (W4).
15. How `attach postdoc` reaches a pane, given that Section 1.1 does not say agents run
    in tmux windows.

## Decisions for the owner

1. **The originator default** (W6). Should items made while you are attached count as
   yours unless you say otherwise (the plan's rule), or only after you confirm them (the
   specification's rule)? I recommend protection on by default and authority after
   confirmation.
2. **The stand-in's view** (W13). Does it see the console as you would, or filtered by
   R-VIEW? And may it type into the postdoc freely, or send text only?
3. **Ping limits** (W3). What daily cap per agent applies to approval and meeting
   requests, and how long is the email batching window?
4. **The digest in Phase 1** (W10). Is the move to Phase 4 accepted or reverted? I
   recommend reverting it, because the plan lists the digest in Phase 1.
5. **Report decisions** (W8). Should professor decisions on reports be marks only, with
   requests kept for actions?
6. **S3 replaced by S10** (spec L1182, C-07). This changes an acceptance proof and should
   be approved explicitly.
7. **The build-effort estimate method** (W34). Should time and token records start now,
   and should the estimate be given as a range?

## Confidence

- **Sure:**
  - The cited lines of the specification, plan, checklist, questions and decision log, all
    read for this review.
  - The proxy's behaviour that every refusal below 500 calls `on_refusal`, and that
    `/lab/v1/*` bodies reach the lab-tools handler without a rate limit (read in
    `autoresearch/proxy.py`).
  - The scrypt failure (W12), measured on the login node with two Python 3.12 builds.
  - The thread board fields (`routes/messages.py:1125-1160`), and the dashboard's script
    re-execution and mermaid loading (read in the pinned source).
- **Fairly sure:**
  - The exploitability of W1. It assumes WP10 would render markdown with raw HTML or
    without escaping. Nothing in the specification prevents that.
  - The vacuity of the hash check (W2). It follows from the text as written.
  - That no build-order row owns the Phase 1 lab tools (W7).
- **Unsure:**
  - The Slack and `sendmail` details in W4: the escaping rules are Slack's documented
    ones, recalled rather than re-read for this review, and the header risk depends on
    how WP10 builds the email.
  - The Claude Code key behaviours in W13 (Shift+Tab, `!`) and the MCP-prompt slash
    command in W30, which were not checked at the pinned version.
  - The hook output limit (W31).
  - Whether VS Code's markdown preview loads remote images by default.
  - The severity labels, which are my judgment.
- **Mine, not from sources:** every proposed change, the split of refusal rules in W3, the
  alert design in W9, the tmux-derived presence in W6, and the effort-recording method in
  W34.

## Connections

- W1 and W2 are the classic weaknesses of an approval user interface: the reviewer must
  see exactly what is signed (the "what you see is what you sign" problem of signature
  software), and the approval must be checked against the action, not against the request
  record.
- W3 is alert fatigue. Separating pages (urgent) from tickets (batched) is standard
  on-call practice.
- W14 is the same injection pattern as R-READ's confused deputy, applied to a document
  format: trusted structure built from untrusted text.
- W15 and W16 are the specification's own one-source rule (checklist B7) applied to
  frontmatter.
