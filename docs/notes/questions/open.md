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

## Q-PERM-1. Should the lab's own tools skip Claude Code's auto-mode safety check?

- **Asked by:** the lead agent, 20 Dec 2026, from the live test lab.
- **Why it is asked:** agents run Claude Code in auto mode, where a safety classifier reviews each tool call that no
  permission rule allows. The agents' managed settings have no allow rules, so every lab tool call (`mcp__lab__*`) is
  reviewed. At 18:18 UTC on 20 Dec the classifier refused student2-g10's close report (`submit_report`, stage `close`)
  as "Deception or Mistreatment of Humans". The report held a claim, a summary and trial and candidate ids; I could
  not see what it objected to. The student would not ask the postdoc, because it judged that a way around the
  refusal, so it waited for a person and the Stop gate let it go eight times a turn. This is the only refusal of a lab
  tool in all the lab's sessions so far.
- **Options:**
  - (a) Add the managed allow rule `mcp__lab__*`. Lab tool calls then skip the classifier (Claude Code docs,
    "permission-modes", "How auto mode evaluates actions": calls matching an allow rule "resolve immediately", with
    listed exceptions that do not cover these tools). The lab's tools already enforce the lab's rules: roles,
    placeholders instead of typed numbers, refusal of hidden ids. The `the_lab` message tools and Bash stay reviewed.
  - (b) Keep the classifier on lab tools. The student role now says that a refused lab tool call goes to the postdoc as
    a `blocked` request, so a refusal becomes the postdoc's question instead of a halt.
  - (c) Both: (a) for the tools that only record or read (reports, checkpoints, `lab_state`), and (b) for the rest.
- **Trade-offs:**
  - (a) removes false refusals like this one, and removes the classifier as a second guard on what agents write into
    reports that the professor reads.
  - (b) keeps that second guard, and costs a postdoc round for each false refusal.
  - (c) needs a list of tools to maintain.
- **Recommendation:** (b) for now, because refusals are rare (one so far). Revisit (a) if they recur.
- **Meanwhile:** (b) is built (D-106).
