---
kind: issue
area: lab-manager
status: open
opened: 2026-12-13
---

# Container names `<lab>-<agent id>` can collide between two lab instances

Found by the WP9a review (`docs/notes/research/2026-12-13_review_wp9a.md`); reasoned, not
seen. Each lab instance has its own tmux server, but podman's container names are shared by
all of one user's containers on a node. Spec Section 1.1 names a container `<lab>-<agent id>`,
and both parts may contain hyphens, so two different pairs can give one name: lab `x` with
agent `skeptic-postdoc` (a valid skeptic id) and lab `x-skeptic` with agent `postdoc` both give
`x-skeptic-postdoc`. Then `Sessions.end` of one lab, which every start and every cold start
calls, would kill the other lab's agent (`podman-hpc rm --force`).

Only the owner names lab instances and the lab draws skeptic ids, so this needs two labs of
one owner with unlucky names on the same login node; the damage would be one agent killed and
restarted in the other lab.

Options:

1. Join with a separator no id contains: agent ids already forbid `--` (single hyphens only),
   so `<lab>--<agent id>` is unambiguous if lab instance names also forbid `--`. Changes the
   spec's names (Section 1.1) and every tmux target.
2. Forbid lab instance names that end in a role word followed by `-` patterns; awkward and
   easy to get wrong.

Recommendation: option 1, decided by the owner because it changes Section 1.1.
