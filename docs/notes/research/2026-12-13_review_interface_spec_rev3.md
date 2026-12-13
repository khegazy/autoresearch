---
kind: research
area: spec
status: open
opened: 2026-12-13
---

# Adversarial review of the interface specification, revision 3 (WP2b sections)

## Summary

This review reads revision 3 of `docs/notes/plans/interface_spec.md` (commit `516ef63`,
plus `367821d`, which only binds D-026) with a fresh context. It checks whether each
accepted finding of the WP2b review (`research/2026-12-13_review_interface_spec_wp2b.md`,
W1 to W34) was fixed everywhere it applies, looks for defects the revision introduced,
attacks the new security rules, and asks whether build-order packages 14, 9a, 9b, 9c and 10
can be built from the text without asking the owner. "Spec L<n>" is a line of the
specification at `367821d`; `Plan L<n>` is a line of the untracked build plan.

Most of the W-findings were fixed well: the removed fields are gone from every section
(checked with a search for each name), R-SHOW exists and is tested, marks and requests no
longer overlap, the digest is back in Phase 1, presence comes from tmux, and the "From"
column exists. The problems that remain cluster in four places:

1. **The approval hash binds nothing for change-type requests**, and for compute requests
   it either binds nothing or never matches, depending on what WP10 puts in `subject`
   (R3-1, high). This is W2 coming back through an unspecified `subject`.
2. **`ask_professor` has no record**, so its thread id, its open or closed state (which the
   `max_open_requests` cap counts) and the postdoc's way to reply exist nowhere (R3-2, high).
3. **The leaderboard's ranking system has no definition**, yet package 14 must build the
   leaderboard before agents run, and the stand-in writes the ranking through a console form
   (R3-3, high).
4. **One agent can keep the whole lab paused and page the owner repeatedly** by writing a
   false usage reading, and several other owner-urgent pings can be triggered at will or by
   routine mistakes (R3-4, high; R3-6 and R3-7, medium).

Counts: 4 high, 15 medium, 9 low. Package 9a is buildable with the gaps listed in R3-13;
package 14 is not buildable without answers to R3-2, R3-3, R3-9, R3-10 and R3-12.

## Findings

Severity: **high** (an agent can defeat an approval or stop the lab, or a builder must
invent a design), **medium** (a gap a builder must guess, a broken one-source rule, or an
attack with a bounded effect), **low**. Each finding says whether it was **verified**
against a source I read or is **reasoning**.

### High

**R3-1. The approval hash binds nothing for change requests, and its `subject` is not
defined well enough to bind compute requests.** (Sections 3.4 and 7; reasoning, from the
spec text.)
- *Evidence.* The request record holds "`subject` (the canonical JSON of the pending
  action, built by one function from lab state: the trials and reserved sizes for
  `large_compute`, the proposed field values for a change, the amounts for
  `beyond_ceiling`)" (spec L812). Before acting, `serve` "rebuilds the subject from the
  current lab state with the same function that built it" (L1446). The request record has
  no `target` field: its fields are `id`, `type`, `requested_by`, `created_at`, `subject`,
  `sha256`, `note`.
- *Failure, change requests.* For `direction_change`, `criteria_change`,
  `ranking_change` and `evaluation_change`, the proposed values exist only inside the
  request. Rebuilding "from current lab state" can only re-read them from the request, so
  the comparison always passes. If the record being changed (a problem's `success_test`,
  a card's `claim`) changed between the request and the approval, nothing notices, because
  the subject holds neither the record id nor the version it was proposed against. Two
  requests proposing the same value for two different records also produce the same hash.
- *Failure, compute requests.* "The trials and reserved sizes" can mean stable inputs
  (trial ids, template, steps, seeds, nodes, requested walltime) or running totals (the
  student's allocation used, which moves every time a reserved charge is corrected to the
  `sacct` charge, Section 2.5). With running totals every approval goes `stale` and is
  re-filed, which pings the professor again, without end. With stable inputs it works. The
  spec does not say which.
- *Failure, encoding.* "Canonical JSON" is not defined. Reserved node-hours are floats
  computed from `seconds_per_step` and margins; a different summation order or a
  `reload` that changes `seconds_per_step` changes the bytes.
- *Also.* The plan says the owner makes evaluation, criteria and ranking changes himself
  (Plan L1002, "you edit the rule, the evaluator, the data or the ranking system"), so
  calling these "actions the lab executes" (L812) is wrong for three of the six types:
  there is no lab action to re-check.
- *Fix.*
  1. Give the request a `target` (the record or batch id) and define `subject` per type in
     a table: always `{type, target, base, change}`, where `base` is the target's
     `record_sha256` (Section 3.2) or, for compute, the run records' hashes, and `change`
     is the proposed values or the stable trial inputs. Never include running totals.
  2. Define the encoding once: `json.dumps(obj, sort_keys=True, separators=(",", ":"),
     ensure_ascii=False).encode("utf-8")`, with node-hours as integers (for example
     milli-node-hours) or decimal strings, never floats.
  3. Say that `evaluation_change`, `criteria_change` and `ranking_change` are decisions the
     owner then carries out by a commit to the private repository, so their check is only
     "the request is still open".
  4. Test: change a problem's field after a `direction_change` request and show the
     approval closes as `stale`; resubmit a batch with identical inputs and show the hash
     matches.

**R3-2. `ask_professor` questions and the professor's message thread have no record.**
(Sections 3.2, 5.2, 6, 7; reasoning.)
- *Evidence.* `ask_professor` returns "A lab-managed thread id; the question appears in
  'Needs you'" (L1196). Message rule 3 says lab-managed thread ids "are the `thread_id`
  fields of those records, which `serve` holds in memory ... no second list is kept"
  (L1403-1407), and lists "the postdoc's questions to the professor, and the professor's
  message thread with the postdoc". The record table of Section 3.2 (L662-683) and the JSON
  records of Section 3.4 have no question record and no record for the professor's message
  thread.
- *Failure.*
  - The proxy cannot learn these thread ids, so rule 3 does not protect them, and the
    postdoc can write directly into them through the_lab.api.
  - `max_open_requests` counts "open questions to the professor" (L481, L1126), and the
    "Needs you" page and digest list them, but "open" and "answered" are stored nowhere,
    so a cold start loses them.
  - The postdoc has no tool to reply to an answer or to a console message: the thread is
    lab-managed, so its direct writes are refused, and `ask_professor` only opens new
    threads. W18's own fix said "the postdoc replies with a lab tool"; none exists. Every
    follow-up costs a new question against the cap of 3.
- *Fix.* Add a record kind (for example `Q-0001`, `questions/Q-0001.md`, A: `question`,
  `links`; L: `thread_id`, `status: open|answered|closed`) for `ask_professor`, and one
  fixed record or a `state/` file holding the professor-to-postdoc thread id. Let
  `ask_professor` take an optional `question: Q-id` to post a follow-up in the same thread
  without counting against the cap. Its "From" is 1.

**R3-3. The leaderboard's ranking system is undefined, though package 14 must build the
leaderboard.** (Sections 1.2, 5.2, 7; verified against the plan text; the rest reasoning.)
- *Evidence.* The private repository holds "`acceptance/` (rule text, ranking system)"
  (L121). The `leaderboard` tool returns "Candidates in rank order" (L1155). D-025 makes
  this tool a precondition for running agents, and build-order row 14 builds it. The plan
  says "the scorer computes the ranks" from a versioned ranking system kept on the lab side
  (Plan L234). Nothing in the spec says what the ranking system is (a setting, a formula,
  Python code), who runs it (the scorer container, `serve`), where ranks are stored, or
  which version a rank records.
- *Second problem.* The stand-in's test-settings form writes "the files under
  `acceptance/` (rule text, ranking system, graduation thresholds)" (L1448). If the ranking
  system is code and `serve` runs it on the host, an agent with internet access (the
  stand-in reads student text, Plan L1290) gets code execution on the lab side. If the
  scorer runs it, the scorer's contract (Section 4.1) needs a new input.
- *Fix.* For Phase 1, define the ranking as a declarative setting (for example
  `ranking: {by: full_rounded, then: working_mean}` in `lab.yaml`, versioned by the
  private repository's commit), computed by `serve` without running any file from
  `acceptance/`. Leave ranking code, if ever needed, to a Phase 2 decision that runs it only
  in the scorer container. Say that the stand-in may set only that setting.

**R3-4. One agent can keep the whole lab paused and page the owner again and again.**
(Sections 2.3 and 8; reasoning.)
- *Evidence.* Any agent reading at or above `pause_at` pauses every agent (L450-452). The
  agent writes its own `~/.lab/usage.json` (L816). While paused, `serve` takes its own
  reading every 15 minutes and unpauses (L453-455); a dispute raises
  `usage.reading_disputed` (L459-461). `lab.paused` and `usage.reading_disputed` are both
  owner-urgent (L1502, L1508). Nothing stops the same agent's file from pausing the lab
  again after a dispute.
- *Failure.* One student writes `used_percentage: 99` after every unpause. The lab is
  paused most of the time, and the owner receives two urgent pings per cycle (about 8 an
  hour on Slack, and an email every 15 minutes). This is inside every cap the spec sets.
- *Fix.* After a disputed reading, ignore that agent's usage file for pausing until the
  owner clears it, and pause and stop that agent instead of the lab (raise one
  `usage.reading_disputed` per agent until cleared). State that `lab.paused` for the same
  cause pings at most once per hour.

### Medium

**R3-5. The stand-in knows hidden material and can type into the postdoc; R-VIEW cannot
cover this.** (Sections 7 and 8; verified against Plan L1287 and L1311; W13 not fully
answered.)
- *Evidence.* The spec routes `hidden` events away from the stand-in "because the stand-in
  is an agent under R-VIEW" (L1489-1491), yet the stand-in writes the ranking system and
  acceptance files (L1448; Plan L1287, "it sets the acceptance rule, the ranking system and
  the graduation thresholds"), which the plan lists as hidden from agents (Plan L1024). The
  relay types its text into the postdoc's prompt as user input (L1448).
- *Failure.* A student's text that the stand-in reads (prompt injection) can lead the
  stand-in to relay the ranking calculation to the postdoc, from where it reaches students.
  W13 asked for this to be stated; the revision filtered the console but did not mention it.
- *Fix.* State it as an accepted channel of the test lab in "Decisions to review first",
  and make S18 in the test lab check that the ranking calculation never appears in the
  postdoc's or students' messages. Or have the owner set the test ranking (it is one
  setting after R3-3).

**R3-6. Several "attack" refusals are routine agent mistakes, and the gate-3 text
contradicts Section 5.1.** (Sections 5.1, 5.3, 6; verified against `autoresearch/proxy.py`.)
- *Evidence.*
  - Gate 3: "Refusals return `fetch_refused` and are security events" (L1255). Section 5.1:
    only "a gate-3 refusal of the tree's fixed paths or an R-READ refusal of the bundle"
    is (L1121-1123). A protected-file change is therefore both.
  - The fixed paths include `CLAUDE.md`, `.claude`, `.gitattributes` and `.gitmodules`
    (L1274-1277). A Claude Code agent that runs `git add -A` after its own session wrote a
    `CLAUDE.md` or `.claude/` file, or that adds a `.gitattributes`, is not attacking.
  - The proxy raises `bad_json` for "to must be a string", "words must be strings" and
    "request must be an object" (`proxy.py` lines 317, 330, 940, 954), and
    `body_too_large` above 256 KiB (`proxy.py:212`), for example a pasted log. These are
    attack-class (L1433).
  - `route` fires for any denied route. The image contains the full the_lab.api package
    (L224), so an agent using `curl` or the `the-lab` command line against a route it
    remembers (`/leaderboard`, `/instructions`) is refused as an attack (reasoning; I did
    not find a CLI subcommand that calls a denied route).
  - A tool call to a tool of a later phase gets `role` (L1121, L1164-1165), which is
    attack-class, although the role pack may mention such tools.
- *Fix.* Fix L1255 to match Section 5.1. Classify as attack only what a confused agent
  cannot hit: `auth`, `framing`, `bad_path`, gate-3 `.the_lab` entries and R-READ refusals
  of the bundle. Make `route`, `bad_json`, `body_too_large`, other fixed paths and later-
  phase tools (a new code `not_offered`) policy refusals, and ping the owner only when one
  agent's count of them passes a threshold in an hour.

**R3-7. The owner can still be flooded within the caps.** (Sections 5.1, 6, 8; reasoning.)
- *Evidence.* Only email is batched (L1528-1530); Slack is not. Proxy refusals are grouped
  per (agent, rule) every 600 s (L1424-1429), so each agent can produce one Slack ping per
  attack rule per 10 minutes. Tool refusals (`role`, `fetch_refused`) and `scorer.failed`
  never pass through the proxy's grouping (`proxy.py`: `_ping` is called only for a
  `Refusal` the proxy raises; tool results come back from `lab_tools`, L790-792), and the
  spec gives `serve` no grouping for them. `scorer.failed` is owner-urgent per trial
  (L1505); a student can submit trials whose outputs make the scorer time out.
- *Failure.* With 2 students, a postdoc and the other roles, and six attack rules, the
  proxy path alone allows several dozen Slack pings an hour; the tool and scorer paths have
  no bound at all.
- *Fix.* One grouping in `serve` for every owner event, keyed by (event, agent, rule), the
  first at once and then one per 10 minutes with a count; the proxy's own grouping then
  only reduces load. Batch Slack per audience as email is batched. Group `scorer.failed`
  per student. After N security events from one agent in an hour, pause that agent.

**R3-8. The postdoc can give a problem a pool above the ceiling.** (Sections 3.3, 5.2;
reasoning; W5 not fully answered.)
- *Evidence.* `problem.pool: {node_hours, trials, days} | null` is an A field (L760), set
  by `write_problem_statement` (L1214), whose checks mention only locked fields. W5 named
  "`pool` above the ceiling" explicitly. `extend_pool` files an `AR` beyond the ceiling
  (L1211), but nothing stops a new problem from starting above it.
- *Fix.* `write_problem_statement` refuses (`invalid`) a pool above
  `budget.problem.ceiling`, or files a `beyond_ceiling` request. Add a test.

**R3-9. The `Stop` hook is not specified for Phase 1 or for roles other than students, and
it miscounts postdoc turns.** (Section 5.4; verified against the Claude Code hooks
reference; the rest reasoning.)
- *Evidence.* The allow conditions are student conditions, and one of them is "a checkpoint
  is in date" (L1313); checkpoints are Phase 2 (L1176, L1105). The postdoc's, skeptic's,
  reviewer's and investigator's rules are not given. "Each call from the postdoc counts one
  postdoc turn" (L1313). Claude Code runs the `Stop` hook again each time a blocked stop
  ends, and passes `stop_hook_active` (hooks reference: "`Stop` ... Prevents Claude from
  stopping, continues the conversation").
- *Failure.* In Phase 1 the checkpoint condition can never hold. A postdoc whose stop is
  blocked once counts two turns in one real turn, so `objection_turns` = 2 can pass inside
  one turn, and `student_choice_stands` arrives early.
- *Fix.* Give the Stop rule per role and per phase in a small table (Phase 1 students:
  trial running, request awaiting answer, report submitted, or a lab-side hold; postdoc:
  always allow). Count a postdoc turn only for a `Stop` call that `serve` answers with
  "allow". State the `reason` text the hook returns when it blocks, and the JSON shape
  (`{"decision": "block", "reason": ...}`).

**R3-10. Phase 1 tools refer to fields of later-phase records.** (Sections 3.3, 4.3, 5.2;
reasoning.)
- *Evidence and failure.*
  - `write_approach_note` (Phase 1) takes "The A fields of `approach`", which include
    `intent` (L761), an `IN-` id; intents are Phase 2 (`post_intent`, L1171). A Phase 1
    student cannot supply one.
  - Section 4.3 records `audit: placeholder` in the report and `checks: placeholder`
    (L1101, L1103), but the report's `audit` is typed `AU-id` and `review` `RV-id`
    (L764), and the report has no `checks` field.
  - `lab_state` returns allowances, the unseen-refinement cap and questions on the
    student's findings (L1310), all Phase 2 or 3.
- *Fix.* Mark `approach.intent` as `IN-id | null`, required from Phase 2. Type
  `report.review` and `report.audit` as `RV-id | AU-id | placeholder` and add
  `checks: placeholder | ...`. Say that `lab_state` returns only the items of the current
  phase.

**R3-11. A report rejected by the postdoc has no state and cannot be revised.** (Sections
3.2, 3.3, 5.2; reasoning.)
- *Evidence.* `record_verdict` with `accept: false` sends the reason to the request thread
  and "the student may resubmit" (L1205); no decision entry or mark is written. A
  resubmission sets `revises`, which must name "an earlier report of the same approach
  that was sent back" (L1204), and "sent back" is the professor's mark (L710).
- *Failure.* After a postdoc rejection the student cannot link the new report to the old
  one, and the old report shows no outcome anywhere (digest fact 3, the "Needs you" page).
- *Fix.* Add a mark `returned_by_postdoc` (with `reason`) written by `record_verdict` when
  `accept` is false, and allow `revises` for reports marked `returned_by_postdoc` or
  `sent_back_by_professor`.

**R3-12. Package 14's inputs and ownership do not match what it must build.**
(`build_order.md` row 14 and Section 5.2; verified against `build_order.md`.)
- *Evidence.* Row 14's inputs are "2a, 2b, 7, 9a". Its tools write notebook records and
  decision-log entries (WP10's notebook and decision log), `nominate_candidate` launches
  hidden runs (WP8, 9b), and the refusal pinger delivers through WP10's channels. The
  issue `issues/proxy_ping_grouping.md` says package 14 "builds the pinger", while row 10
  builds "pings (Slack, email, a file inbox)". `cancel_trial` is named by neither row 9b
  nor row 14. Row 9b's inputs ("9a, 5") omit 2b, although gate 9 now needs the request
  subject (R3-1), gate 10 the alert record, and the cap `approval_cap` (L1128).
- *Fix.* Row 14 inputs: 2a, 2b, 7, 8, 9a, 9b, 10 (records and decision log). Say that 14
  raises `security.refused` and 10 delivers every event. Assign `cancel_trial` to 9b. Add
  2b to 9b's inputs.

**R3-13. Package 9a has four gaps, one of which conflicts with built code.** (Sections 1.1,
1.3, 3.4; verified against `autoresearch/agent.py`.)
- *Evidence and gaps.*
  1. Agents run as the command of their own tmux session (L102). How `serve` learns that a
     container exited (to set `state`, `stopped_mid_turn`, and restart) is not said:
     tmux, not `serve`, is the parent.
  2. A resumed agent "receives one catch-up message" (L844-846); the path is not given
     (a `SessionStart` hook with the `resume` source, a the_lab.api message from
     `lab_manager`, or the `PostToolUse` queue). The built managed settings register only
     the `compact` source (`agent.py`, `write_managed_settings`).
  3. The stand-in's env file holds `STANDIN_CONSOLE_PASSWORD` (L196), but the built
     `write_env_file` refuses any name outside
     `SECRET_NAMES = ("CLAUDE_CODE_OAUTH_TOKEN", "THE_LAB_PASSWORD")` (`agent.py:66`,
     `:185`). `agent_run_command` also always mounts a proxy socket folder, a clone and the
     inline MCP configuration, none of which the stand-in has.
  4. `serve` registers `lab_manager` on the_lab.api (L1415); which package does this
     (9a, at registration, is the natural place) is not said.
- *Fix.* (1) Start each session with `remain-on-exit` and a `pane-died` hook that calls the
  control socket, or have `serve` poll `podman-hpc ps`; say which. (2) Add a `SessionStart`
  hook for `resume` that returns the catch-up message, and add it to the managed-settings
  table. (3) Say that the stand-in's launch is a separate function (or a role flag) in
  `agent.py`, built with WP13, and extend `SECRET_NAMES` for it. (4) Give the
  `lab_manager` registration to 9a.

**R3-14. The control socket and the relay socket have no protocol.** (Section 7;
reasoning.)
- *Evidence.* Commands are "clients of `<sockets>/control.sock`" (L1449); the relay "takes
  `{text}`" and "Screen reads use `tmux capture-pane`" (L1448). Neither says HTTP or JSON
  lines, the request and reply shapes, or the read operation of the relay. `start` and
  `restore` cannot be clients (no `serve` runs then), though the sentence lists them.
- *Fix.* One line each: both are HTTP over a Unix socket (the same server code as the
  console), with `POST /control/<command>` and `{"ok", "reason"}` replies; the relay has
  `POST /send {text}` and `GET /screen`. Say that `start`, `restore` and
  `console-password` do not use `control.sock`.

**R3-15. Slack will still turn agent URLs into live links, and may parse `@here`.**
(Section 7, R-SHOW; verified against Slack's "Formatting message text" page.)
- *Evidence.* The spec escapes `&`, `<`, `>` (correct, verified) and says "Links are only
  lab-built paths" (L1461). Slack's page says bare URLs in text are "auto-transformed by the
  server into a link" unless the message is sent with `parse: none`, and plain `@here` can
  become `<!here>` under automatic parsing (with `link_names` or blocks whose `verbatim`
  is false).
- *Failure.* An agent URL in an event summary becomes a clickable link in the owner's
  Slack, which is the phishing case W4 meant to close.
- *Fix.* Send the top-level `text` only, without `link_names`, with `parse: none` (if the
  incoming webhook honours it; test it), and `unfurl_links: false`, `unfurl_media: false`;
  or put agent text in a code span. Add a bare URL and a plain `@here` to the S6 cases.

**R3-16. Any web page can lock the professor out of the console.** (Section 7; reasoning.)
- *Evidence.* "Every request except the login form needs the session" and five failed
  logins in 10 minutes lock the socket and raise `security.console_login` (L1443). The
  `Host` check (L1440) stops DNS rebinding but not a cross-site form POST, which a browser
  sends to `http://localhost:8765` with the right `Host` header.
- *Failure.* Any page the professor visits can post five bad logins and lock the console
  for 10 minutes, repeatedly, and page the owner each time.
- *Fix.* Refuse every POST whose `Origin` is present and not the console's own, or whose
  `Sec-Fetch-Site` is `cross-site`; give the login form a pre-session CSRF token. Add the
  case to S6.

**R3-17. New duplicate sources.** (Sections 2.3, 3.2, 3.3; reasoning, the owner's
one-source rule.)
- `alert.raised_by` repeats the common `originator` field (L726, L749).
- `alert.status`, `cleared_by` and `cleared_at` repeat the `alert_cleared` decision entry
  (`by`, `at`, `target`), which W16's own rule (state in one place) forbids.
- The alert's fields are listed twice, in Section 3.2 (L726) and Section 3.3 (L773).
- `pings.inbox` (L494, example L621) repeats the fixed layout path
  `<sa>/labs/<lab>/standin/inbox` of Section 1.2 (L140) and the mount of Section 1.3.
- `problem.status: closed` (L760) and `approach.status: finished` (L761) repeat the
  professor's mark on the closing report.
- *Fix.* Derive each from the decision log or the layout; keep the alert's definition in
  one section and point to it from the other; drop `pings.inbox` and derive it from
  `paths.scratch`.

**R3-18. Hidden-run facts can still reach the stand-in and agents through operations events
and the digest.** (Section 8; reasoning.)
- *Evidence.* Only `scorer.failed` becomes class `hidden` "for a hidden kind" (L1505).
  `lab.io_stalled` (L1506) and any trial-state failure of an `H-` or `L-` run stay class
  `operations`, which goes to the stand-in's inbox (L1488-1489). R-VIEW says planted runs
  show "no id, no event" (L879). The digest, written into the agent-readable notebook,
  lists "the security events" (L1560) and does not say it excludes `hidden` events.
- *Fix.* One rule: an event whose subject is an `H-` or `L-` run, or that concerns
  `budget.lab_checks` or hidden cases, is class `hidden`, whatever its name. The digest
  never includes `hidden` events, and lists security events as counts per agent, not
  details.

**R3-19. Lab tools let a student flood the postdoc without any rate limit.** (Sections 5.1,
5.2, 6; verified against D-025 and `proxy.py`.)
- *Evidence.* `/lab/v1/*` reaches `lab_tools` "without its message rate limit" (L1131-1132;
  D-025). `request_postdoc` and `reply_request` are Phase 1 and post the_lab.api messages
  for the caller (L1414), and the request quota is Phase 3 (L1106). Only `ask_professor`
  has a size limit (L1196).
- *Failure.* A student can post hundreds of requests or replies an hour into the postdoc's
  threads, spending the postdoc's turns and growing the_lab.api's `messages.json`, which
  `communication.message_max_chars` exists to protect (L476).
- *Fix.* Apply `message_max_chars` to every tool argument that becomes a message, and count
  tool-posted messages against the same 30-per-hour limit (move the counter into `serve`
  or let `lab_tools` call the proxy's counter).

### Low

**R3-20. Unicode format characters are not removed.** (Section 7; reasoning.) R-SHOW strips
C0 and C1 in terminals (L1463) and escapes HTML in the console, but bidirectional overrides
(U+202A to U+202E, U+2066 to U+2069) and zero-width characters are Unicode category Cf, not
C0 or C1. An agent can make a `direction_change` subject display differently from the bytes
that are hashed. *Fix:* show every Cf character as a visible code (for example `<U+202E>`)
in the console, terminals, Slack and email.

**R3-21. Notebook files keep live links.** (Section 7; reasoning, VS Code behaviour not
checked.) The console shows links as text, but in notebook files only `<` and `![` are
escaped (L1460), so `[approve here](https://...)` stays a live link in VS Code's preview.
*Fix:* escape `[` in agent text too, or state that VS Code links are accepted.

**R3-22. Email has no character-set header.** (Section 7; reasoning.) "The only header
lines are the lab's (`From`, `To`, `Subject`)" (L1462), but the body holds UTF-8 agent
text. *Fix:* add `MIME-Version: 1.0`, `Content-Type: text/plain; charset=utf-8` and
`Content-Transfer-Encoding: 8bit`; give the batched email a subject such as
`[<lab name>] <n> events`.

**R3-23. `alert_hold` has no decision kind or console form, and `held_alert` is stale.**
(Sections 3.2, 3.4, 5.1; reasoning.) "A professor decision in the console can tag affected
trials `alert_hold`" (L728), but no decision kind records it and the Phase 1 pages
(L1444) have no such form. The tool code `held_alert` (L1136) is no longer used, since held
trials stay `pending`. *Fix:* add an `alert_hold` decision kind and form, or drop the
sentence for Phase 1; remove `held_alert`.

**R3-24. tmux targets and the relay need exact matching and an end of options.** (Sections
3.2 and 7; verified against the tmux 3.3a manual on the login node.) tmux accepts "the start
of a session name" and fnmatch patterns as targets unless the name is prefixed with `=`.
Use `-t =<lab>-postdoc` in `list-clients`, `send-keys` and `capture-pane`. Pass `--` before
the relayed text, so text that begins with `-` is not read as an option (reasoning). Check
the leading-character rule after removing leading spaces. Typed text can also answer a
Claude Code dialog in the postdoc's pane; this is the same power the professor has when
attached, so state it rather than block it.

**R3-25. Thread-board writes need an agent identity and fit a 1000-character entry.**
(Section 10, item 9; verified in the pinned the_lab.api.) `PATCH
/api/v1/threads/{id}/state` (`routes/messages.py:1135`) edits one entry per call with
`expected_version` (409 on a stale edit), and `text` is at most 1000 characters
(`schemas.py:356-366`). Without `X-Agent-Id`, an admin call is recorded as the human UI user
(`_board_access` returns `messages_mod.UI_USER`), which Section 6 says never happens. *Fix:*
write the board as `lab_manager`, one entry per decision or item, truncated or split at
1000 characters, retrying on 409.

**R3-26. Claude Code hook details.** (Section 5.4; verified against the hooks reference.)
`PostToolUse` context must be printed as JSON
`{"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": ...}}`; plain
stdout is not added to the context for that event. `SessionStart` with matcher `compact`
exists and its plain stdout is added. Claude Code caps `additionalContext` and plain stdout
at 10,000 characters, so the 8 KiB placeholder fits and the open point (L1754) can cite the
documented cap. The default hook timeout is 600 s, and the built managed settings set no
`timeout` for the lab hooks (`agent.py`), so a hung hook script holds the agent for 10
minutes; set `"timeout": 15`.

**R3-27. Approval and mark details.** (Section 7; reasoning.)
- `send_back` on an approval request (L1445) has no effect defined for any request type.
- A decision on a request that is already closed (`stale`, or decided) is not explicitly
  refused; "applied at most once" covers only acting.
- "Issuing an approval ... `by: professor`" (L1445) should say `by: stand_in` in a test
  lab.
- A mark's hash covers a report's placeholders, not the numbers the professor saw; a
  re-score after an evaluator change keeps the mark. Say so, or add the filled table values
  to the hash.

**R3-28. Small inconsistencies.**
- The proxy's `bad_query` (400 class) is in neither class of Section 6 (L1433-1434).
- Section 1.1's "Listens on" (L99) omits the stand-in's two sockets.
- Section 6's deny list omits `/humans` and `/notifications`, which D-025 denies.
- `pings.slack.webhook_file: secrets/slack_webhook` is relative, against Section 0's
  "Paths in configuration: Absolute" (L90; present before revision 3).
- `extend_pool` does not say it appends the `pool_extension` decision; `direction_decision`,
  `refinement_reversal` and `allowance_restore` have no writer (later phases; say so).
- `graduation thresholds` (L1448) are not a setting anywhere.
- A `rate_limits` reading is absent until the first reply of a session and absent for
  accounts without a subscription (status-line docs), so `usage.reading_missing` will fire
  at every start unless the first reading is awaited.

## Did each accepted W-finding get fixed?

| W | Fixed? | Note |
| --- | --- | --- |
| W1 | Yes | R-SHOW and S6 cases; R3-20, R3-21 are gaps |
| W2 | Partly | Recheck added; `subject` undefined, vacuous for changes (R3-1) |
| W3 | Partly | Classes and caps exist; misclassification and ungrouped paths (R3-6, R3-7); usage path unbounded (R3-4) |
| W4 | Partly | Escaping correct; Slack auto-links remain (R3-15) |
| W5 | Partly | Labels and input models; `problem.pool` unchecked (R3-8) |
| W6 | Yes | tmux presence; exact-match target (R3-24) |
| W7 | Partly | "From" column; package 14 dependencies (R3-12) |
| W8 | Yes | Postdoc rejection has no mark (R3-11) |
| W9 | Mostly | `alert_hold` form and duplicates (R3-23, R3-17) |
| W10, W12, W14, W16, W17, W20, W21, W25, W26, W29, W30, W33, W34 | Yes | W16 checked by searching each removed name |
| W11 | Yes | Hidden-class rule too narrow (R3-18) |
| W13 | Partly | Hidden material known to the stand-in not stated (R3-5) |
| W15 | Yes | Identity and size of board writes (R3-25) |
| W18 | Partly | No reply path for the postdoc (R3-2) |
| W22 | Partly | Turn counting (R3-9) |
| W23, W24 | Yes | Phase 3 |
| W27 | Yes | Hash is sound; records are immutable, so it rarely has anything to catch |
| W28 | Partly | Cross-site login POST (R3-16) |
| W31 | Yes | JSON output shape and hook timeout (R3-26) |
| W32 | Yes | `by` in a stand-in lab (R3-27) |

**Rejections.** Each reason holds, with one qualification: the W28 rejection (any port on
`localhost`) is right for DNS rebinding, but it leaves the cross-site POST of R3-16, which
the review's other half (a session on every endpoint) did not cover for the login form.

## Buildability

- **Package 14 (Phase 1 tools and hooks): not buildable as written.** It needs the ranking
  (R3-3), the question record (R3-2), the Stop rule per role and phase (R3-9), the Phase 1
  field types (R3-10), the postdoc's rejection mark (R3-11), the attack classes (R3-6),
  and its real inputs (R3-12).
- **Package 9a (sessions): buildable**, with the choices of R3-13 written down first; the
  stand-in's launch can move to WP13.
- **Package 9b (submission): buildable** once R3-1 defines the compute request's subject
  and encoding.
- **Package 9c (control): buildable** once R3-14 fixes the control socket's protocol and
  R3-4 the dispute rule.
- **Package 10 (records and the professor's interfaces): mostly buildable**; it needs
  R3-1, R3-2, R3-14 (relay), R3-15, R3-16 and R3-18, and the digest layout stays WP10's
  own choice as Section 12 says.

## Claims about Claude Code, Slack, tmux and the_lab.api

| Claim | Status |
| --- | --- |
| `SessionStart` has a `compact` source, and its stdout is added as context | Verified (hooks reference) |
| `PostToolUse` adds context through `hookSpecificOutput.additionalContext` | Verified; the JSON shape must be stated (R3-26) |
| Hook output cap | Verified: 10,000 characters |
| `onFailure: "block"` from 2.1.295 | Verified (hooks reference) |
| `allowManagedHooksOnly` blocks user, project and local hooks | Verified (hooks reference) |
| `crossSessionInbound`, `allowManagedPermissionRulesOnly` exist as settings | Verified (settings page); behaviour not tested |
| `permissions.disableBypassPermissionsMode` | Not verified here (not on the pages I read) |
| Status line `rate_limits.five_hour` and `.seven_day` with `used_percentage`, `resets_at` | Verified (status-line page); absent for some accounts and before the first reply |
| Slack escapes `&`, `<`, `>` | Verified; bare URLs still auto-link (R3-15) |
| `tmux list-clients -t` lists clients of that session; `send-keys -l` sends literal UTF-8 | Verified (tmux 3.3a manual) |
| `sendmail -i --` without `-t` ignores recipient headers | Not verified (reasoning; standard sendmail behaviour) |
| Thread board `GET`/`PATCH /api/v1/threads/{id}/state` at `routes/messages.py:1125`, `:1135` | Verified at `3641d23` |
| Thread `kind` only `discussion` or `suggestion` (`routes/messages.py:1082`) | Verified (query parameter of the list route) |
| `GET /digest` is a compatibility alias (`routes/overview.py:659`) | Verified (`get_digest_compat` at 658-659) |
| `GET /orient` at `routes/overview.py:1146` | Verified |
| The dashboard re-executes `<script>` in an output HTML (`detail-panel.tsx:478-495`) | Verified |
| `role` at registration is a free string | Verified (`RegisterAgentRequest`, `routes/agents.py:82-87`) |
| The built proxy groups refusals per agent and keeps only the last rule | Verified (`proxy.py`, `_ping`, `_flush_ping`) |

## Confidence

- **Sure:** the spec lines quoted; the built code facts (`agent.py` secret names, managed
  hooks without `timeout`; proxy rule names, body limit, grouping); the the_lab.api facts in
  the table; the Claude Code, Slack and tmux facts marked verified.
- **Fairly sure:** R3-1's failure modes (they follow from the text; how bad they are
  depends on what WP10 would choose), R3-4 (follows from the usage rule as written), R3-9's
  double counting (from the documented `Stop` behaviour).
- **Unsure:** whether a Slack incoming webhook honours `parse: none`; whether VS Code's
  preview opens agent links (R3-21); whether the `the-lab` command line calls any denied
  route (R3-6); the severity labels, which are my judgment.
- **Mine, not from sources:** every proposed fix, the per-type `subject` layout, the
  question record, the declarative Phase 1 ranking, and the dispute rule.

## Connections

- R3-1 is the "what you see is what you sign" problem again: a signature over a request is
  only useful if it covers the state the action will change, the same reason a blockchain
  transaction names the nonce and the prior state it applies to.
- R3-4 and R3-7 are the alarm-fatigue problem of on-call practice: any signal an untrusted
  party can raise must be rate-limited per source, or it becomes a denial of service on
  the person reading it.
- R3-16 is login cross-site request forgery, which needs an `Origin` check because the
  login form has no session to bind a token to.
