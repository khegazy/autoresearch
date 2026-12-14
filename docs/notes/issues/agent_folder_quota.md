---
kind: issue
area: agent-image
status: open
opened: 2026-12-13
---

# An agent can fill the owner's scratch quota through its clone and home

Found by the WP3b-1 review (`research/2026-12-13_review_wp3b1.md`, H2). An agent's `/work`
and `/home/agent` are read-write folders on Lustre scratch, counted against the owner's
quota, which the lab's own folders (`<sa>/labs/<lab>/`, `<sa>/podman/`) share. A full quota
stops the lab manager's writes. No podman flag bounds a bind mount. Proposed fix (WP3b-2 or
the lab manager's package): `serve` checks each agent folder's size on a timer (under R-READ
listing limits) and pauses an agent past a per-agent cap, raising an owner alert. Delete
this note when that check exists and is tested.
