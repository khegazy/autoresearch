

## Q-PLAN-10. When a student moves to another problem, does it keep its conversation?

- **Asked by:** lead coding agent, 2026-12-14, from your rule of the same day: "students
  should be able to switch between problems after they finish an approach. This switching
  should be started by the postdoc, but the student and postdoc should agree. If they don't
  agree then use your rule of going with the student." The rule is recorded (spec R5-29,
  log D-048); this question is only about the student's memory.
- **Explanation:** On 13 Dec you decided that a student that has *finished* its problem is
  replaced by a fresh agent, because long conversations degrade (Plan L757, with sources at
  L759-763) and only written material carries over (Plan L769). A move is different: the
  problem is not finished, the student moves because its problem waits on the other one, and
  it may come back. What it learned about why its problem is blocked is exactly what helps
  on the other problem.
- **Options:**
  - (a) **The same agent and conversation move.** It writes a handoff note for the problem
    it leaves, so the students still there can continue. Its conversation keeps growing;
    Claude Code summarizes it when it gets long.
  - (b) A fresh agent in the same slot, started with the student's handoff note, its
    checkpoints and reports. Clean context, but what was not written down is lost.
  - (c) (a) when it moves to a problem its own problem waits on (`waits_on`), (b) otherwise.
- **Recommendation:** (a). A move happens only between approaches, the handoff note keeps
  the old problem going, and your 13 Dec rule still applies when a problem is finished. The
  evidence behind that rule is about long inputs in general (Plan L765), and a move does not
  make the conversation longer than a long problem would.
- **Your answer:**
- **Answered 2026-12-14:** "option C. I still want student agents to be replaced when they
  finish an approach. That studen agent should write down what it has learned and
  information that the following agent should have. This keeps agents from running too long
  and loosing context." Recorded as: a fresh agent at every approach end, from the
  student's handoff note (which gains a `learned` field), except that a student moving to
  the problem its own problem waits on keeps its conversation. How the two parts fit is
  confirmed in Q-PLAN-11. Spec R5-30, log D-049.
