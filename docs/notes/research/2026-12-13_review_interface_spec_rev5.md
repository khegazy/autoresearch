---
kind: research
area: spec
status: open
opened: 2026-12-13
---

# Adversarial review of the interface specification, revision 5

## Summary

This review reads revision 5 of `docs/notes/plans/interface_spec.md` (commits `726c164` and
`2b0a070` on `build/02c-spec-rev5`) with a fresh context. Revision 5 folds in what packages
3b-1, 5, 8, 9a and 10 (part 1) built and decided. The review checks each changed statement
about built code against `autoresearch/*.py`, searches the whole document for text that
still says the pre-revision thing, attacks the security boundaries the revision touches,
checks every new citation, and checks "Decisions to review first", the changelog and every
table's column count. "Spec L<n>" is a line of the specification at `2b0a070`.

Most of the revision is accurate. The record fields, the decision-log fields, the approval
request, the canonical encoding, the score record, the hidden-event rule, the grouping key,
the cursors, the lock record, the cold-start steps, the resume record, the server
environment and the trial and scorer container flags all match the code. No old name with a
single `-`, no `count` argument of `on_refusal`, no `containers.base_env` or
`login.memory_gib`, and no "replace any agent" text is left outside the changelogs. Every
table has its header's column count (checked by script). Every cited D-number, design-page
section and issue file exists and says what is claimed.

The problems found cluster in three places:

1. **Statements of built behaviour that the code contradicts** (R5-1 to R5-5): the refusal
   monitor is not wired into `serve`, so no refusal pings anyone and no attack pauses an
   agent today; the `srun --export` line names variables to copy instead of setting them;
   the Claude token is not checked before `serve` starts; gate 2 does not call Hydra's
   parser; and hidden runs' `run.json` is not a `RunRecord`.
2. **Owner decisions missing from the list** (R5-6), and one security default that the
   revision's own evidence calls into question (R5-7, Slack).
3. **Small inaccuracies** (R5-8 to R5-20).

No change of revision 5 weakens R-READ, R-VIEW, R-SHOW, the proxy allowlist, the attack and
policy classes, the hidden-run rules, the secret files or the container limits; R-READ,
R-VIEW, R-SHOW and the container limits were tightened. R5-1 is not a weakened rule but a
rule stated as working that is not yet in force.

Counts: 0 high, 7 medium, 13 low. Fixed in the specification: 16 (each with a changelog row
in "Changelog: revision 5"). Left open: 4 (R5-7, R5-19, R5-20, and the lab-name pattern
under R5-8), listed under "Open questions".

## Findings

Severity: **high** (a security rule weakened, or a builder must invent a design),
**medium** (a statement of built behaviour that is false, a missing owner decision, or a
gap a builder would guess), **low**. Each finding says whether it was **checked against
code** (file:line at `2b0a070`) or is **reasoning**.

### Medium

**R5-1. The refusal monitor is described as receiving the proxy's refusals, but `serve`
never passes it.** (Section 5.2, spec L1307-1310; checked against code.) **Fixed.**
- *Evidence.* Spec L1307-1310: "Package 10 built the refusal monitor
  (`pings.RefusalMonitor`) ...; the proxy reports its own refusals to it". In
  `autoresearch/lab_manager.py:466-470` `serve` builds `Proxy(...)` without `on_refusal`, and
  `grep -rn "on_refusal\|RefusalMonitor" autoresearch/` finds no caller outside
  `proxy.py` and `pings.py`. `proxy.py:1184` returns at once when the callback is `None`.
  `docs/notes/plans/build_order.md:49` lists "wiring into `serve`" as package 10, part 2.
- *Effect.* In the lab as built, an `auth` or `framing` refusal raises no
  `security.refused` and five of them pause no agent. Section 6 states the rule as design,
  which is right; Section 5.2 stated it as built.
- *Fix.* Section 5.2 now says the proxy reports to the monitor once package 10's wiring
  commit passes it, and that today no refusal pings or pauses; a Section 12 row "Refusal
  monitor not wired" was added.

**R5-2. The trial step's `srun --export` is written as a list of names, which copies the
job's `HOME` and `SCRATCH`; the code sets values.** (Section 4.1 "Script", spec L1160;
Section 1.3; checked against code.) **Fixed.**
- *Evidence.* Spec L1160: "`srun --ntasks=1 --nodes=1 --gpus=1 --exact
  --export=PATH,HOME,SCRATCH,USER`". Slurm's `--export=<names>` copies those variables'
  values from the caller's environment, which in a batch job are the owner's `HOME` and
  `SCRATCH`. `trial.py:417-420` builds `--export=PATH=/usr/bin:/bin,HOME=<podman_scratch>,
  SCRATCH=<podman_scratch>,USER=<name>` from `trial.container_env` (`trial.py:356-368`).
  Section 1.3 says every podman-hpc call has `HOME` and `SCRATCH` set to
  `containers.podman_scratch` and attributes this to `agent.podman_env`, which has no
  `USER` (`agent.py:84-101`); compute nodes use `trial.container_env`.
- *Effect.* A builder following the text would give podman-hpc on compute nodes the owner's
  real `SCRATCH` (its image store, `docs/sites/perlmutter.qmd` §2-3), so the step would not
  find the lab's squashed image, and podman-hpc's state would land outside the lab's folder.
- *Fix.* Section 4.1 now gives the values and their source, and says Slurm adds its own
  `SLURM_*` and `CUDA_VISIBLE_DEVICES`; Section 1.3 names `trial.container_env`.

**R5-3. `serve` does not refuse to start when the Claude token fails the secret-file
check.** (Section 1.2 "Secret files", spec L147-156; checked against code.) **Fixed.**
- *Evidence.* The paragraph says every secret file "must pass `agent.check_private`" and
  "`serve` refuses to start, naming the file, if one fails". Only the admin login is
  checked before the lock is claimed (`lab_manager.py:405-408`). The Claude token is checked
  inside `Sessions.start` (`sessions.py:633`), at each agent start; the error is caught by
  `start_in_order` (`sessions.py:821-827`), logged, and `serve` goes on. The env files are
  checked when written (`agent.py:205`, `:404`). D-029 makes the same claim as the spec.
- *Also.* The paragraph says "with mode 600"; `check_private` (`agent.py:158-182`) refuses
  any group or other bit, so 400 also passes. Not weaker, but not what the text says.
- *Fix.* The paragraph now says that the admin login stops the start, that the token and env
  files are checked at each agent start (that agent does not start; `serve` goes on), and
  "mode 600 or stricter". D-029's sentence is the lead's to correct (I may not edit the log).

**R5-4. Gate 2 says each value "is parsed with Hydra's own override parser", but no lab code
calls Hydra.** (Section 5.3, gate 2, spec L1393-1394; checked against code.) **Fixed.**
- *Evidence.* `trial.override_arg` (`trial.py:124-161`) is a regular-expression allowlist
  plus a `float()` test for `null`, `nan` and `inf`; `trial.py` is standard library only.
  Hydra's parser is used only in a unit test (`tests/test_trial.py:150-166`, with
  `pytest.importorskip`), which checks that each accepted value reads as one finite scalar.
  The revision also removed "Hydra's override parser call (WP5)" from Confidence as done.
- *Effect.* Package 9b would believe the gate runs Hydra's parser on agent input, and the
  safety in fact rests on the allowlist plus a test that is skipped where Hydra is not
  installed.
- *Fix.* Gate 2 now says what the function is and what the test checks.

**R5-5. Hidden runs' `run.json` is written by `scoring.launch_hidden_run` with eight
fields, not as a `records.RunRecord`.** (Section 3.4, spec L855-865; checked against code.)
**Fixed** (as a Section 12 row; the code change is package 9b's).
- *Evidence.* Revision 5 says "A lab-launched run has `student: null`, and may have
  `problem` and `approach` null (`records.RunRecord`; D-030)". `scoring.py:329-337` writes
  `run.json` for `H-` and `L-` runs with `trial`, `kind`, `commit`, `submitted_at`,
  `template`, `overrides`, `seed` and `steps` only; `records.RunRecord`
  (`records.py:1107-1148`) requires 22 fields and would refuse it. `overrides` there is the
  `inputs.json` mapping, while `RunRecord.overrides` is `list[str]`.
- *Effect.* Two writers of one file with two shapes (one source of truth broken); a reader
  that validates run records with `RunRecord`, as Section 3.4 implies, fails on every
  hidden run.
- *Fix.* Section 12 row "Run records of hidden runs". Open for the lead: file an issue for
  package 9b.

**R5-6. "Decisions to review first" omits two scoring rules that move cost to the student or
narrow the plan.** (Decisions; Sections 2.3, 4, 4.1; reasoning from D-028.) **Fixed.**
- *Evidence.* D-028 sets "a failure the trial can cause is `invalid`, never
  `scorer_error`", including any `ValueError` the evaluator raises
  (`scorer.py:385-396`); `invalid` is an ordinary, charged result and is not retried, while
  `scorer_error` is not charged (Section 4, rule 2; Plan L886). Phase 1 also accepts `npy`
  only (`scoring.py:152-157`), though Plan L620 lists `safetensors` and HDF5. Neither is in
  items 27 to 33.
- *Effect.* An evaluator bug that raises `ValueError` charges the student; a project whose
  outputs are not `npy` cannot run in Phase 1. Both are owner-visible policy.
- *Fix.* Item 34 added.

**R5-7. Slack's `parse: none` is now doubted by the revision's own evidence, but
`pings.slack_code_spans` stays `false`.** (Sections 2.3, 7, 12; reasoning from
`docs/design/records.qmd` Section 7 and `show.py:139-162`.) **Not fixed: needs a decision.**
- *Evidence.* Revision 5 adds that Slack's documentation "describes `parse` for the Web API,
  not for incoming webhooks, and says plain URLs stay clickable even with parsing off, so a
  bare URL in agent text will probably become a link". `slack_payload`'s docstring says the
  same. The R-SHOW Slack rule's stated goal is that "a bare URL ... is not turned into a
  link". With the default `false`, a student's URL probably reaches the professor's and
  owner's Slack as a live link.
- *Effect.* R-SHOW's Slack row probably does not hold by default. This is not a weakening
  made by the revision (the rule and default are revision 4's), but the revision records
  evidence against it and keeps the default. See Open question 1.

### Low

**R5-8. The name-collision example uses an id that is not an agent id, and "the first `--`
always ends the lab name" is false.** (Section 1.1, spec L109; checked against
`records.py:56-59` and reasoning.) **Fixed.**
- The example "lab `x` with agent `skeptic-postdoc`" comes from the issue; under Section 0
  a skeptic id is `skeptic-<RP- or F-id>`, and `records.AGENT_RE` refuses `skeptic-postdoc`.
  A real collision with valid ids: lab `x`'s fetch container for its postdoc and lab
  `x-fetch`'s postdoc are both `x-fetch-postdoc`.
- `lab.instance` is `[a-z0-9-]+`, so a lab named `x-` gives `x---postdoc`, whose first `--`
  is inside the lab name. Uniqueness still holds, because every suffix (`serve`,
  `scorer-...`, `fetch-...`, an agent id) starts with a letter; the text now says that.
- The row said "Package 9a built a single `-`"; the scorer's `<lab>-scorer-<id>` is
  package 8's (`scoring.py:162`), so 9c must also change `scoring.py`. Fixed in Section 1.1
  and the Section 12 row.

**R5-9. The job script's first line after the preamble is not `cd`.** (Section 4.1 "Script";
checked: `trial.py:331-335` writes `code="$(pwd -P)"` before `cd`.) **Fixed.**

**R5-10. Gate 9's trials are not sorted by the canonical encoding.** (Section 3.4 subject
table; checked: `records.py:1234` sorts by `json.dumps(t, sort_keys=True)`, whose
separators and `ensure_ascii` differ from the canonical encoding.) A second implementation
following the text would order differently and hash differently. **Fixed** (the text names
the actual key and the one function).

**R5-11. Section 4.1 runs the scorer as `python -I -B`; Section 1.3 and the code use the
trial image's `<entry[0]>`.** (Checked: `scoring.py:192`.) **Fixed.**

**R5-12. `write_durable`'s users are listed as "records, sessions, scoring and the trial
supervisor"; the lock record (`lab_manager.py:229`, `:241`) and pings (`pings.py:616`,
`:656`) use it too.** (Checked.) **Fixed.**

**R5-13. "`reason` on the others" for the marks' extra field; `approved_by_professor` has
none.** (Section 3.2; checked: `records.py:961-967`.) **Fixed.**

**R5-14. E-mail "body lines are cut at 200 characters"; they are split, nothing is lost.**
(Section 7; checked: `show.py:198-203`.) **Fixed.**

**R5-15. Section 9 lists the cold-start hooks as "3, 4, 5, 7, 8, parts of 10, 11 and 13";
the code also leaves hooks in steps 2 (the takeover's entry and event) and 12 (the owner's
ping).** (Checked: `lab_manager.py:420-421`, `:483`.) **Fixed.**

**R5-16. Item 30 quotes "one message listing each event" as item 19's; that phrase is in
Section 8, Limits 3 of revision 4, not in item 19.** (Checked in the text.) **Fixed.**

**R5-17. Summary choice 6 (R-VIEW, "every number ...") does not mention the revision's
widening to hidden runs' logs and outputs, which item 29 says widens it.** (Checked in the
text.) **Fixed.**

**R5-18. The stand-in row cites `SECRET_NAMES` at `agent.py:66`; it is at `agent.py:71`.**
(Checked; pre-existing, found by the search for old text.) **Fixed.**

**R5-19. The test-lab example's `overridable` names keys the built test problem does not
have.** (Section 2.4; checked against `examples/poisson1d/conf/config.yaml`.) The revision
says the example was "updated to the built test problem", but `optim.*`, `loss.*`,
`features.*` and `data.n_collocation` do not exist there; its keys are `model.*`,
`train.*`, `problem`, `seed` and `device`. **Not fixed**: choosing which keys agents may
override is a design choice (Open question 2).

**R5-20. `sessions.py` accepts agent ids wider than Section 0.** (Checked:
`sessions.py:72` accepts `(skeptic|reviewer|investigator)-[A-Za-z0-9]+(-...)*`, so
`skeptic-postdoc` passes, while `records.AGENT_RE` (`records.py:56-59`) requires
`skeptic-RP-nnn` or `skeptic-F-nnnn`.) Two patterns for one id (one source of truth).
Single hyphens still hold, so the `--` rule is safe. **Not fixed** (code, not
specification); the lead should file an issue so that `sessions.py` imports
`records.AGENT_RE`.

## Checks that found nothing

- **Code against spec, matched:** `records.py` kinds and fields (19), `tool_input`,
  `canonical_sha256` (refuses floats, tuples, non-string keys), `Decision.verdict` and
  `reason`, `ApprovalRequest` (type and target only in `subject`, `requested_by` may be
  `lab_manager`), `Subject` change keys per type, `RunRecord` (`student`, `problem`,
  `approach` nullable; `retry_of` `T-` only, marked as a departure); `pings.py` grouping key
  `(event, agent, rule or cause, audience)`, `lab.paused` hourly, `channel_failed` never
  grouped, cursors `<audience>/<channel>`, inbox without window, owner audience refuses
  `inbox`, unknown route events refused, `slack_code_spans` default `false`, hidden rule
  (`data.hidden`, table class, `(?<![A-Z])[HL]-[0-9]{6,}`); `proxy.py` `on_refusal(agent,
  rule, detail)` from a worker thread, below 500; `show.py` Cf, Cs, Zl, Zp shown, Cc removed
  except newline and tab, markdown with headings off, notebook escapes `\`, `<`, `[`;
  `scoring.py` score record fields, `failed` never replaces a stored result, `agent_view`
  fails closed, scorer flags and `CONTAINER_LIMITS`, `--replace`, `rm --force --time=0`;
  `trial.py` `TRIAL_LIMITS`, `WEAKENING_FLAG`, `inputs.json` fields, `started` without
  `gpu`, repeated `podman-hpc kill`, launcher re-renders overrides, `+key` gap;
  `lab_manager.py` lock by `os.link` and `flock`, `took_over_from`, server environment and
  `PR_SET_PDEATHSIG`, dead `serve` pane removed, `paths.*` keys and defaults, `extra=
  "ignore"`; `sessions.py` transcript check, `restarts`, stop reasons, 404 fallback,
  `lab_manager_api_id`, 8 KiB catch-up, students-only `replace`, `free_memory_gib`.
- **Contradictions searched:** `<lab>-` names, `=<lab>` targets, `node_hours` against
  `node_hours_milli` (the remaining node-hours uses are tool arguments and `budget.*`
  settings, which the revision explicitly leaves), `fetch_refused`/`fetch_attack`,
  `on_refusal` with `count`, `base_env`, `memory_gib`, `replace`, `cancel_trial`,
  `bad_path`.
- **Citations:** D-026 to D-030; `agent_image.qmd` Section 7; `trials.qmd` Sections 3, 4,
  5, 7; `scorer.qmd` Sections 2, 3, 7, 8; `sessions.qmd` Sections 2.1, 3, 5, 6, 7, 9;
  `records.qmd` Sections 2, 6, 7; the nine issue files; Q-SESS-1, Q-ENV-5 and Q-ENV-6 exist
  and say what is cited. "Widens choice 6" (item 29) correctly means Summary choice 6.
- **Tables:** every row has its header's column count, before and after the fixes.

## Open questions

1. **Slack default (R5-7).** Options: (a) set `pings.slack_code_spans` to `true` by default
   until a test against a real incoming webhook shows `parse: none` and the unfurl switches
   are honoured; (b) keep `false` and run that test before the first Slack ping; (c) keep
   `false` and accept live links from agent text. Recommendation: (a), because R-SHOW
   should fail closed and code spans cost only readability. This changes a default the
   owner sees, so it is his decision.
2. **Example `overridable` keys (R5-19).** Options: (a) `["model.*", "train.lr",
   "train.lr_decay", "train.lr_decay_every", "train.n_residual"]` (`train.steps` is the
   steps key and is refused anyway); (b) `["model.*", "train.*"]` and rely on gate 2's
   seed and step refusal. Recommendation: (a), the narrowest list that lets a student tune
   the method. The lead or WP6's owner should choose.
3. **Lab-name pattern (R5-8).** `[a-z0-9-]+` admits a leading or trailing `-`; a leading
   `-` would make container and tmux names start with `-`, which `trial._ID` already
   refuses in `scoring.py`. Options: (a) `[a-z0-9]+(-[a-z0-9]+)*`, which also forbids `--`
   in one pattern; (b) keep the pattern and the separate `--` check. Recommendation: (a).
4. **D-029's secret-file sentence (R5-3)** says `serve` refuses to start for any failed
   secret file; either the decision log is corrected to match the code, or package 9c moves
   the Claude-token check before the lock. Recommendation: move the check (fail early,
   naming the file), since a bad token stops every agent anyway.

## Confidence

- *Sure (checked against code at `2b0a070`):* R5-1 to R5-5 and R5-8 to R5-20, each with the
  file and line given.
- *Sure from Slurm's documented behaviour, not run here:* that `--export=<names>` copies the
  caller's values (R5-2). I did not run a job to show the image-store failure; that effect
  is reasoning.
- *Reasoning:* R5-6 (which changes the owner must approve is a judgment) and R5-7 (rests on
  package 10's reading of Slack's documentation, which I did not re-read).
- *Not checked:* the_lab.api line citations carried over from earlier revisions, and the
  build plan's line numbers (`resources/` is untracked and was not read).

## Connections

- R5-1 is the gap between a library being built and a system being protected by it: a
  security monitor that nothing calls is the same as none, which is why "as built" claims
  need a call site, not only a function.
- R5-2 is the classic environment-propagation trap of batch systems: a list of names
  exports the caller's values, so isolation needs explicit values.
