---
kind: questions
area: build
status: living
opened: 2026-12-13
---

# Open questions for the owner

Each question has an id, the agent that asked, the explanation, the options and a
recommendation. Work does not wait: until you answer, the build follows the
recommendation or works on something else. Answer inline under **Your answer**; answered
questions move to `answered.md`. Ids are `Q-<area>-<n>`, so questions from different agents
never collide.

## Q-GH-2. Should the live test lab open pull requests on GitHub, so the planter's F6 item can run?

- **Asked by:** the lead agent, 25 Dec 2026.
- **Why it is asked:** F6 is the Phase 2 check that a config default changed in a "tidy-up" commit is caught: the
  planter opens a pull request, the code review fails it with a finding on the config file, and nothing is merged
  (D-194). `open_pull_request` exists only when `lab.yaml` has a `github` block, and the live test lab has
  `github: null`. The pull-request code itself passed its live GitHub check on 23 Dec (D-158). The obstacle is that
  the lab's project (`test-problem`) is a local repository with no remote, while the GitHub repository `test_lab` holds
  only a placeholder README. A pull request needs both to share one history.
- **Options:**
  - (a) Put the test problem on GitHub: push `test-problem`'s `main` to `test_lab` (its protected `main` must allow
    that once, by you or by lifting the protection for one push), make it the project's origin, then the lead adds the
    `github` block to `lab.yaml` and restarts `serve`. F6 then runs live, and the stand-in's merge button is exercised.
  - (b) Keep the live lab without GitHub. F6 is checked by the in-process rehearsal only, and the live acceptance
    covers F1 to F5. Phase 2 is then accepted with that gap written down.
- **Recommendation:** (a), because pull requests and the pending branch are part of Phase 2 (package F) and have never
  run inside a live lab with real agents; (b) leaves that path untested until the first real lab.
- **Meanwhile:** the build follows (b). F6 is merged and passes in the rehearsal; the live row prints "not run" until
  the private planter scenario has an F6 item and the lab has GitHub.
- **Your answer:**
