---
kind: plan
area: roles
status: draft; requirements collected before the role pack is written (WP10 part 2)
opened: 2026-12-14
---

# Role pack: requirements the role prompts must carry

The role pack is one `<role>.md` per role in `roles/` of this repository, mounted into each
agent's container as `/opt/lab/role.md` and passed to Claude Code with
`--append-system-prompt-file` (spec Section 1.3, `paths.role_dir`). It is not written yet
(build order, package 10 part 2). This file collects the owner's rules that the prompts must
state, so none is lost before then. Each rule names its source.

## Student

1. **Code the next agent can understand** (owner, 14 Dec 2026). A student is replaced by a
   fresh agent at the end of every approach (D-049), so its code must be understandable by
   an agent that never saw its conversation.
   - Write code that works without tricks a reader would have to be told about.
   - When a trick or quirk is unavoidable (a numerical work-around, an order that matters,
     a setting that must match another), document it where it lives, in a comment that
     says what it is and why, and list it in the running handoff note's `traps_in_code`.
   - The owner's code-shape rules for this repository apply to agents' code too: few,
     broad functions; no aliases; docstrings with types, units and shapes; a citation
     for every equation (`CLAUDE.md`, "Code shape").
2. **The running handoff note** (owner, 14 Dec 2026; D-050). At the end of every approach
   (closed, Bad or rejected), before going idle, the student updates its problem's handoff
   note: it starts from the current note, keeps what still holds, removes what its work
   proved wrong, and adds what it learned. Fields: `learned`, `next_ideas`,
   `traps_in_code`, `open_items`. The note has a size limit
   (`communication.handoff_max_chars`), so the student keeps it to what the next agent
   needs.
3. **A fresh student reads first:** its problem's handoff note, then the problem statement,
   the latest reports and the open findings, before posting an intent.

## Code reviewer

1. **Readable by the next agent** (owner, 14 Dec 2026). Besides logic errors, units, shapes
   and boundary cases (Plan L944-950), the reviewer checks that a following agent could
   understand the change without its author: every non-obvious step is explained in a
   comment or listed in the handoff note's `traps_in_code`. An undocumented trick that the
   code depends on is a finding, and the review does not pass until it is documented or
   removed.
