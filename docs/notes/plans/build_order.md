---
kind: plan
area: build
status: open
opened: 2026-12-13
---

# Build order

The order in which the lab is built, as work packages (WP). Each names its inputs, what
it delivers, the plan's acceptance test it serves (proofs S1 to S19 and the phases of
Build Plan v0.1, Section 14), and who builds it. A package starts when its inputs exist;
packages without a shared input run in parallel. Constraints: at most 3 agents at once, at
most 4 Slurm jobs at once, and every package ends with an adversarial review whose
surviving tests are kept.

## Done

| WP | Delivers | Status |
| --- | --- | --- |
| 0 | Repository foundation: packaging, lint, CI, docs site, notes | PR #1 |
| 1 | Acceptance rule (`autoresearch/acceptance.py`), calibrated and reviewed | PR #1; bootstrap calibration waits on Q-STAT-1 |
| 3a | Container wall on a login node, measured; guide and site tests | `docs/sites/perlmutter.qmd`, `tests/site/` |

## Next

| WP | Delivers | Inputs | Serves | Builder |
| --- | --- | --- | --- | --- |
| 2 | **Interface specification** (Phase 0 deliverable): directory layout; `lab.yaml` schema as a pydantic model; record formats (idea card, idea note, problem statement, approach note, checkpoint, report, audit, memo, digest, run record); trial states; lab tool signatures; proxy route allowlist; approval token; events and pings; resume record; how lab files are flushed | Plan, audit, consistency pass, container note, answered questions | Everything after it | Opus planning agent, then an adversarial check; owner approves |
| 4 | **Pinned the_lab.api** with patches as files in this repository, applied to commit `3641d23` by an install script: no `--partition`, optional `--constraint` (P1); a failed submit marked failed with its folder, worktree and lifecycle lock cleaned (P3); one aggregate scheduler query for all jobs (P4); an explicit Python for job scripts. Adapter tests on each behaviour | Audit | S15, Phase 1 | Sonnet coding agent |
| 6 | **The test problem**: a 1D Poisson physics-informed network (plain network, single-scale and multi-scale Fourier features), one Hydra entry point that writes outputs and never a score, an exact scorer, and the measurements the plan requires: the three methods over several seeds, the trial time on one GPU, and the baseline's seed spread over 20 seeds | Plan Sec. 14, "The test problem" and "Measure it yourself" | Phases 1 and 5 | Sonnet coding agent, GPU jobs (debug queue) |
| 3b | **Agent image and a logged-in agent turn in a container** (S12): the Claude Code binary, Python 3, an IPv4 preference, a TCP-to-socket forwarder for the_lab.api's tools; then one reply and one tool call inside the container. Needs the owner's Claude token (question to file) | WP3a | S12, S19 | Lead agent, supervised |

## After those

| WP | Delivers | Inputs | Serves |
| --- | --- | --- | --- |
| 5 | Trial job template: each trial in its own container with the network off, several trials per job as `srun` steps, outputs in per-trial folders | 2, 4 | S14, S17 |
| 7 | Proxy on a Unix socket: route allowlist, agent identity set by the proxy, header and field stripping, per-agent tokens as files | 2, 4 | S1, S6, S11 |
| 8 | Scorer: safe formats only, own container, re-scoring saved outputs, lab-launched hidden runs | 2, 5, 6 | S7, S18 |
| 9 | Lab manager core: agents started, stopped and resumed in their own containers and clones; resume records; one-command cold start; usage reading and the 95% pause; memory admission rule; `submit_trial` with budgets, job caps and the large-compute gate | 2, 3b, 4, 7 | S2, S4, S5, S8, S9, S13, S16 |
| 10 | Records and the professor's interfaces: notebook (git), decision log, run record, daily digest, the "Needs you" page, pings (Slack, email, and a file inbox for the stand-in professor) | 2, 9 | S10, Phase 1 |
| 11 | Phase 1 end to end on the test problem with a temporary postdoc, two students and a stand-in professor | all above | Phase 1 |

Phases 2 to 5 (trust and knowledge, full postdoc, console, graduation) follow Section 14
of the plan and are planned once Phase 1 passes.

## Owner decisions this order assumes

- The interface specification is drafted and built on without waiting; changes the owner
  asks for are applied afterwards (the owner's instruction not to block on answers).
- Frontier is Phase 7 and is not built before then.
