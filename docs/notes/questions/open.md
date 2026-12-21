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

## Q-BUDGET-4. Should the lab lower a replaced student's share to what it spent by itself?

- **Asked by:** the lead agent, 21 Dec 2026, from the P-004 final handoff of the live test lab.
- **Why it is asked:** a student is replaced at the end of each approach, and its unused share stays reserved in the
  problem's pool. Since D-100 the postdoc lowers that share to what the student spent, by hand, once nothing of the
  student is in flight. In P-004 it did so after each of the five replacements, and wrote in its final handoff that the
  pool fills with unused shares and that it "lowered them by hand each time". It is busywork for the postdoc, and a
  share it forgets keeps budget from the successor (D-100's live case).
- **Options:**
  - (a) Keep it the postdoc's job (as now, D-100).
  - (b) The lab lowers a replaced student's share to what it spent as soon as nothing of that student is in flight,
    and journals it with `budget.allocated` (by `lab`), so the postdoc sees it as news.
- **Trade-offs:**
  - (a) keeps every budget change a decision of an agent; costs a postdoc turn per replacement and can be forgotten.
  - (b) is a few lines in the lab's replacement step and removes the forgetting; the postdoc can no longer leave a
    replaced student's unused share in place on purpose, but no case for doing so has come up (the share may only be
    lowered, D-099, so it can never be used again).
- **Recommendation:** (b).
- **Meanwhile:** nothing changes; the postdoc keeps lowering shares by hand.

- **Your answer:**

## Q-ENV-8. Should the lab run its containers from images on the login node's local disk?

- **Asked by:** the lead agent, 21 Dec 2026, from P-005 of the live test lab.
- **Why it is asked:** since about 13:00 UTC every score has taken 2.5 to 7.5 minutes, against 30 to 45 seconds
  earlier that day, and a candidate's 80 hidden runs need hours. Measured on the lab's login node at 17:20 UTC:
  `import torch` inside the trial image took 354 s and the whole container 561 s; a small import from a scratch venv
  took 14 s on that node, against 0.34 s that morning and 2.2 s on another login node. The images live in the
  podman store under the scratch folder (`containers.podman_scratch`, as an `additionalimagestore`). Corrected on 21 Dec
  (I first wrote that the store holds plain folders of small files): podman-hpc keeps each layer as one squashfs file,
  so the store is 57 files and 11 GB, and the trial image's main layer is one 3.6 GB file holding about 30,000 files.
  The slow reads are of a few large files on scratch, not of many small ones. When scratch is slow on that node, the
  scorer nears its limit (`evaluation.scorer_timeout_minutes`, 10 minutes per try, two tries); none has failed yet.
  Agent containers start slowly too (10 s for an empty container, against 1 s), which is how D-112's tool servers
  missed their start limit.
- **Options:**
  - (a) Keep the store on scratch, and raise `scorer_timeout_minutes` (for example to 30).
  - (b) At `start`, copy the agent and trial images into the login node's own podman store (node-local disk), and run
    the scorer and the agents from there. Trials on compute nodes are unchanged.
  - (c) Both.
- **Trade-offs:**
  - (a) is a one-line change in `lab.yaml`; scoring stays slow on a bad day, and a hung scorer is noticed later.
  - (b) removes the dependence on scratch for every container the login node runs; it costs a copy of two images
    (several GB; the login node's local disk has 2.9 TB free) at each start, and some code in `start`. Only the layers
    of the images in use need copying; old layers stay on scratch. The lab manager's own Python environment is also on
    scratch (the 14 s import above), and moving it would need a rebuild, since a venv holds absolute paths; not measured.
- **Recommendation:** (a) now for the test lab, and (b) if it happens again.
- **Meanwhile:** at 17:32 UTC the gap between scores reached 547 s, close to the 600 s limit, so I applied (a) to the
  test lab only (`scorer_timeout_minutes: 30`, a local commit of its private `lab.yaml`, taken up by a restart). Nothing
  else changes until you answer.

- **Your answer:**
