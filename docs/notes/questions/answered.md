

## Q-GH-1. GitHub Pages and license

- **Asked by:** lead coding agent, 2026-12-13.
- **Explanation:** The docs workflow publishes the site to GitHub Pages when a pull request
  is merged into `main`. That needs a one-time switch in the repository settings
  (Settings, then Pages, then Source: "GitHub Actions"), which only you can flip. Other
  people will use the lab, and a repository without a license cannot legally be reused.
  the_lab.api, which the lab builds on, is MIT.
- **Options:** license (a) MIT, (b) BSD-3-Clause (LBNL's usual choice), (c) none for now.
- **Recommendation:** flip the Pages switch; choose (b) if LBNL's licensing policy applies
  to this work, else (a). I have not added a license file.
- **Your answer:**
- **Answered 2026-12-13:** MIT. `LICENSE` added and declared in `pyproject.toml` (log
  D-017). The Pages switch is still to do; it is tracked in `github/todo.md`.

## Q-NAME-1. Package name

- **Asked by:** lead coding agent, 2026-12-13.
- **Explanation:** The plan suggests the Python package `hegazylab`. You also want the lab
  to be general and used by other people. I named the package after the repository,
  `autoresearch`, and made "HegazyLab" the display name of a lab instance in `lab.yaml`
  (decision D-002). Renaming later touches every import, so it is cheapest to settle now.
- **Options:** (a) `autoresearch` package, lab name in config; (b) `hegazylab` package.
- **Recommendation:** (a).
- **Your answer:**
- **Answered 2026-12-14:** "Name everything autoresearch, other people will be using this."
  The package stays `autoresearch`; the default display name `lab.name` becomes
  `autoresearch` instead of `HegazyLab`, and the local folder `hegazy_lab/` became
  `autoresearch/` (asked and confirmed 14 Dec). Logs D-035 and D-036.

## Q-PLAN-3. How does the stand-in professor reach the console, the postdoc and the pings?

- **Asked by:** consistency-pass agent (item C-04), filed by the lead coding agent,
  2026-12-13.
- **Explanation:** For the test problem, an agent plays you. The plan puts it in its own
  container (it reads student text), but the console, the postdoc's terminal and the pings
  are deliberately reachable from no container, and Slack and email cannot reach an agent.
  It also needs an approval token and a merge right that the plan does not say how to issue.
- **Options:** (a) a test-only set of routes: its own console socket mounted only into its
  container with a token scoped to the test lab, a file inbox in place of Slack and email,
  and a lab-side relay to the postdoc's terminal; removed at graduation. (b) It runs
  outside a container, supervised by the coding agent.
- **Recommendation:** (a). It exercises the same interfaces you will use, which is the point
  of the stand-in.
- **Your answer:**
- **Answered 2026-12-14:** "Do option a. This type of interface should be used under a debug
  flag so that future agents can use this autonomous setup when debugging the code."
  The stand-in's routes stay in the code instead of being removed at graduation, and are on
  only when the debug flag is set. The flag is the existing `lab.professor: stand_in`
  (lead agent's proposal, so that one setting decides it). Log D-035.
