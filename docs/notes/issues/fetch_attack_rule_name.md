---
kind: issue
area: proxy
status: open
opened: 2026-12-13
---

# No code reports the `fetch_attack` refusal rule yet

Section 6 of the interface specification makes a gate-3 refusal of a `.the_lab` tree entry,
or an R-READ refusal of a bundle, an attack, but gives it the same rule name,
`fetch_refused`, as the policy refusals of the same gate. `pings.ATTACK_RULES` therefore
uses a new name, `fetch_attack`, for the attack case (`docs/design/records.qmd`, Section 6).
Nothing in the repository produces `fetch_attack` today (`grep -rn fetch_attack autoresearch`
finds only `pings.py`), so until the lab tool that runs the fetch reports it, such an attack
counts as a policy refusal and never pauses the agent.

Proposed fix: the package that wires the fetch tool raises `fetch_attack` for those two
cases, with a test that five of them pause the agent; and the specification names the rule
(a question for the owner, listed in the WP10 review report).
