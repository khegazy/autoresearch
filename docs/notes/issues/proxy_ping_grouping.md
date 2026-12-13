---
kind: issue
area: proxy
status: open
opened: 2026-12-13
---

# The proxy's refusal pings can hide an attack behind a later ordinary refusal

`Proxy._ping` and `Proxy._flush_ping` (`autoresearch/proxy.py`) keep one counter per
agent and remember only the last refusal. When an agent's ping window is closed, all its
refusals until the window reopens are reported as one event carrying the last refusal's
rule. An agent that probes a forbidden route and then makes one ordinary mistake (a
message one character too long) is therefore reported under the ordinary rule, with a
count.

Revision 3 of the interface specification (Sections 6 and 12) pings only attack-type
refusals (`auth`, `route`, `bad_path`, `framing`, `bad_json`, `body_too_large`, the
tool's `role` refusal, and gate-3 tamper refusals) and counts the rest for the digest.
That needs the grouping key to be (agent, rule), so each rule's count and detail reach
the pinger separately.

**Fix:** key `_counters` by `(lab_id, rule)` and flush each key on its own; add a test
that one attack-type refusal followed by an ordinary one produces two events. Owner:
build-order package 14, which builds the pinger that receives `on_refusal`.
