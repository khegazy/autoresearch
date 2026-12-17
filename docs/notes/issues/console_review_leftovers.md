---
kind: issue
area: console
status: open
opened: 2026-12-16
---

# Problems left open by the reviews of the console pages and the summary rule

Found by the two adversarial reviews of the console branch (Track B, and the joined console), 15 and 16 Dec 2026
(decision D-070). None of them is a known way to break the lab; each is a limit or an unmeasured cost.

1. **Lookalike letters are not caught by the tag check.** `records.prose` refuses a line of agent text that starts
   with `[lab]`, `[professor]` or `[stand-in]`, after NFKC normalisation and with format characters removed. A tag
   spelled with a letter of another script that looks Latin (for example a Cyrillic small a, U+0430) passes, and a
   reader could take the line for the lab's. The docstring states the limit. Fix options: refuse any line that starts
   with `[` and a word of mixed scripts, or map confusable letters with the Unicode confusables table (Unicode
   Technical Standard #39, Section 4, <https://www.unicode.org/reports/tr39/#Confusable_Detection>) before the check.
   The second needs a data file or a library.
2. **`Intent.text` still has the old one-line check.** It uses the pattern `^[^\n\r]*$` and not `records.prose`
   with `ONE_LINE` (`records.BREAKS`), so it would accept other line breaks (for example U+2028) and a forged tag.
   No tool writes intents yet (they are Phase 2: `interface_spec.md`, the table of what is off in Phase 1), so
   nothing is exposed today. Fix, before intents are built: declare `text` as `Line`, as a checkpoint's list items
   are.
3. **How long the console holds the lab lock with thousands of trials is not measured.** `/experiments`, the
   dashboard and the experiment pages build their page from every trial record of the lab under the lab lock (`Console.render`; the trials' own files are read outside it, in `Console.read`). The tests use labs
   of tens of trials. A lab of a few thousand trials could make each page load hold the lock long enough to delay
   the agents' tools (`long_waits_under_the_lab_lock.md` describes the same kind of delay). Measure with a planted
   lab of 5000 trials before Phase 2; if it is slow, read the records outside the lock or keep an index.
4. **A lab-fault retry may make the scripted rehearsal's student owe a second summary.** The rehearsal scenarios
   (`tests/rehearsal/scenarios/student.json` step `11b-checkpoint`, and `student2.json`) post one summary after each
   batch settles. If the lab retries a trial after a lab fault, the batch may settle again after that summary, and
   the next `submit_trial`, `nominate_candidate` or `submit_report` of the scenario is refused with
   `gate_checkpoint`. The next rehearsal on the console branch will show whether this happens; if it does, the
   scenario should post a summary whenever the refusal names a batch.
5. **Two questions for the owner shape the pages** (`questions/open.md`): `Q-UI-15` (how many significant figures
   the tables show) and `Q-UI-16` (a configuration key that a private commit can split). `Q-UI-16` is decided and built (D-073); the pages follow
   the recommendation for `Q-UI-15` until it is answered.
6. **Agents can see the private repository's commit.** `get_trial` returns the whole run record, with
   `config_commits` and the evaluator's `private_commit`, to every student (`trial_tools.py`, `get_trial`), and
   each `config_reload` entry of the decision log names the commits. An agent learns only when the private
   repository changed, not what changed. Fix if it matters: leave those fields out of what `get_trial` returns
   and out of the log entry (found by the research for Q-UI-16, 16 Dec 2026).
7. **A trial can make a sibling's `exit` record fail to write** by filling the scratch quota with a file it
   deletes but keeps open (`trial_disk_use_outside_names.md`); `trial.record` only prints the error. The
   sibling is then settled as `no_exit` and charged (Q-CHARGE-1). Not tested; reasoning from the code and from
   NERSC's quota rule that "no new data can be written" over quota (https://docs.nersc.gov/filesystems/quotas/).
