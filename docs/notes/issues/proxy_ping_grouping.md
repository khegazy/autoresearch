---
kind: issue
area: proxy
status: open
opened: 2026-12-13
---

# Messages that lab tools post are not counted against the proxy's message limit

The proxy counts each agent's message writes against a per-agent limit (30 an hour).
Messages that an agent posts through a lab tool (`/lab/v1/*`) do not pass through the
proxy's message route, so they are not counted. An agent could exceed the limit by posting
through tools.

**Fix (spec revision 4, Section 6; review R3-19):** the `lab_tools` handler counts every
tool-posted message against the proxy's per-agent message-write counter. Test: a message
posted by a lab tool counts towards the 30-per-hour limit. Owner: build-order package 14,
which builds the lab tools.

The earlier part of this issue, that the proxy grouped an agent's refusals and reported them
under the last refusal's rule, is fixed: the proxy calls `on_refusal(agent, rule, detail)` once
per refusal, and `autoresearch.pings.RefusalMonitor` counts each under its own rule.
