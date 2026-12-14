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

Revision 4 of the interface specification (Sections 6 and 8) pings an attack-class
refusal (`auth`, `framing`) at once and a policy refusal only past an hourly count per
agent, so each refusal's rule must reach `serve` intact.

**Fix (spec revision 4, Section 6):** remove the grouping from the proxy. `_ping` calls
`on_refusal` once per refusal with count 1, and `_flush_ping`, the timers and the per-agent
ping state go; `serve` groups every owner event once, keyed (event, agent, rule), so there is
one grouping, not two. The same package lets the `lab_tools` handler count tool-posted
messages against the proxy's per-agent message-write counter (review R3-19). Tests: one
attack-class refusal followed by a policy refusal reaches `on_refusal` as two calls with their
own rules; a message posted by a lab tool counts towards the 30-per-hour limit. Owner:
build-order package 14, which raises the security events; package 10 delivers them.
