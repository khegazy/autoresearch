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
| WP5 review | Opus, medium | 200,191 | 1,656 |
| WP8 scorer | Sonnet, high | 71,399 (low: the agent's context was likely compacted, so the count may be partial) | 2,346 |
| WP9a sessions | Sonnet, high | 246,261 | 5,191 |
| WP8 review | Opus, medium | 210,364 | 1,573 |
| WP10 records (library part) | Sonnet, high | 146,991 | 2,798 |
| WP10 review | Opus, medium | 217,062 | 1,551 |
| WP9a review | Opus, medium | 261,736 | 2,219 |
| Spec revision 5 (with follow-up) | Opus, high | 335,263 | 933 |
| Spec revision 5 review | Opus, medium | 306,518 | 678 |
| WP12 backup and restore | Sonnet, high | 302,117 | 2,124 |
| WP12 review | Opus, medium | 173,951 | 1,797 |
| WP9b submission (part 1) | Sonnet, high | 102,867 (low: the agent's context was likely compacted, so the count may be partial) | 3,603 |
| WP9b review | Opus, medium | 256,342 | 1,633 |
| WP9c control | Sonnet, high | 221,746 | 3,195 |
| WP9c review | Opus, medium | 278,131 | 3,520 |
| WP9b submission (part 2) | Sonnet, high | 214,464 | 5,513 |
| Package 14 lab tools, Phase 1 | Sonnet, high | 167,606 | 5,479 |
| Q-PLAN-2 research (refinement in ScientistTwo) | Opus, medium | 107,472 | 200 |
| Consistency-pass status, C-01 to C-23 | Opus, high | 253,509 | 541 |
| Consistency-pass status, C-24 to C-41 | Opus, high | 219,791 | 477 |
| Consistency-pass status, C-42 to C-72 | Opus, high | 184,683 | 556 |

## What the numbers show so far

- A coding package (WP4, WP6, WP7, WP3b-1, WP5, WP9a, WP10 part 1, WP12, WP9c) took 147k to
  330k tokens and 35 to 87 minutes. WP8's 71k is probably an undercount (see its row). Wall time
  is dominated by test runs and GPU measurements on Perlmutter (WP6, WP5) and, for WP9a,
  by the session tests (about 12 minutes per full-suite run), not by token count.
- Each adversarial review of a package (WP4 to WP9c) used 174k to 278k tokens, in 23 to 59
  minutes. The longest, WP9c's, started the 22-minute full suite twice (it stopped the first run).
- Reading the interface specification costs a reviewer most of its tokens: the
  spec reviews used 180k to 258k tokens in 12 minutes or less each.

These are single measurements per package, so they give an order of magnitude,
not a distribution. The tokens are as the agent tool reports them; I have not
checked how that count splits between input, cached input and output. The spec author is
one agent resumed for each revision; whether its count after a resume includes the earlier
revisions' context is not known.
