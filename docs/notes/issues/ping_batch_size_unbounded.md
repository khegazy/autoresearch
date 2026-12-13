---
kind: issue
area: pings
status: open
opened: 2026-12-13
---

# A ping batch has no size limit, so one oversized message can block a channel

`Pinger._flush` sends every item queued for a channel in one Slack message or one e-mail.
Section 8 asks for "one message listing each event, with a count", and puts no limit on
the number of lines. After a long outage of a channel (events wait while it fails, retried
at most once an hour), the queue can hold hundreds of items. If Slack refuses the message
for its size, the send fails the same way at every retry: the queue never drains, the
channel stays failed, and every later event on it waits forever.

Evidence: reasoned, not measured. Slack's limit for an incoming webhook's `text` was not
checked (the reviewer read no Slack page for this), and no real Slack is reachable from
the build environment.

Proposed fix (needs the owner, because it departs from "listing each event"): list at most
a fixed number of items (for example 50) and end the message with "and N more events; see
<console>", which is what the backlog summary already does after a cold start.
