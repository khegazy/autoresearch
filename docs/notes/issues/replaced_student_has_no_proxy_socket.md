---
kind: issue
area: lab-manager
status: open
opened: 2026-12-13
---

# A student made by `replace` has no proxy socket until `serve` restarts

Found by the WP9a builder (`docs/design/sessions.qmd`, Section 11) and confirmed by the WP9a
review (`docs/notes/research/2026-12-13_review_wp9a.md`). `Proxy(agents, ...)` fixes its set
of agents when it is built at cold-start step 11, so `Sessions.replace` creates the successor
(`student1-g2`) but the running proxy serves no `agents/student1-g2/proxy.sock`. If the
successor were started before the next cold start, its container would run, but every call to
the lab (MCP bridge, CLI, hooks) would fail, because the forwarder in the container connects to
a socket that does not exist. Nothing starts the successor today (`replace` only creates it),
so no agent is harmed yet; the gap opens when WP9c's `replace` command also starts it.

Options:

1. Give `Proxy` an `add_agent(agent)` (and `serve_proxy` a way to bind one more socket while
   running). Smallest change for WP9c; the proxy (WP7) owns the code.
2. Restart the proxy task inside `serve` after a replace. Drops every agent's open connection
   for a moment.

Recommendation: option 1, done by WP9c together with the `replace` command, with a test that
a successor started after `replace` reaches the lab.
