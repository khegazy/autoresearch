---
kind: research
area: plan
status: open
opened: 2026-12-13
---

# Build effort: tokens and time per agent

This note records how many tokens each build agent used and how long it ran, as
reported by the agent tool when the agent finished. It is the evidence for effort
estimates in the build order and the interface specification (the spec gives the
method; the numbers come from here). Rows are added as agents finish.

Earlier agents of this build (the first plan audit, the site and Claude Code
research, and the spikes before SP-cli) ran before this record was started; their
usage was not recorded and is not estimated here.

| Agent | Model, effort | Tokens | Wall time (s) |
| --- | --- | ---: | ---: |
| Acceptance-rule review | Opus, medium | 99,103 | 2,432 |
| Build-order review | Opus, medium | 181,854 | 399 |
| Interface spec, draft | Opus, high | 355,376 | 1,096 |
| Interface spec, revision 1 | Opus, high | 221,094 | 941 |
| Interface spec, revision 2 | Opus, high | 314,496 | 465 |
| Interface spec, revision 3 (WP2b) | Opus, high | 245,085 | 1,075 |
| Interface spec review (draft) | Opus, medium | 235,624 | 692 |
| Interface spec review (revision 1) | Opus, medium | 180,254 | 545 |
| WP2b review | Opus, medium | 235,765 | 589 |
| WP4 the_lab.api adapter | Sonnet, high | 204,961 | 4,146 |
| WP4 review | Opus, medium | 261,728 | 1,684 |
| WP6 test problem | Sonnet, high | 174,288 | 5,049 |
| WP6 review | Opus, medium | 200,703 | 1,394 |
| WP7 proxy | Sonnet, high | 155,230 | 2,453 |
| WP7 review | Opus, medium | 254,199 | 1,826 |
| WP3b-1 agent image | Sonnet, high | 239,470 | 2,004 |
| WP3b-1 review | Opus, medium | 198,707 | 1,464 |
| WP5 trial template | Sonnet, high | 329,633 | 4,022 |
| Interface spec review (revision 3) | Opus, medium | 257,341 | 720 |
| Interface spec, revision 4 | Opus, high | 340,116 | 413 |

## What the numbers show so far

- A coding package (WP4, WP6, WP7, WP3b-1, WP5) took 155k to 330k tokens and 41 to 84
  minutes. Wall time is dominated by test runs and GPU measurements on
  Perlmutter (WP6, WP5), not by token count.
- Each adversarial review used about as many tokens as the package it reviewed
  (199k to 262k), in 23 to 30 minutes.
- Reading the interface specification costs a reviewer most of its tokens: the
  spec reviews used 180k to 258k tokens in 12 minutes or less each.

These are single measurements per package, so they give an order of magnitude,
not a distribution. The tokens are as the agent tool reports them; I have not
checked how that count splits between input, cached input and output. The spec author is
one agent resumed for each revision; whether its count after a resume includes the earlier
revisions' context is not known.
