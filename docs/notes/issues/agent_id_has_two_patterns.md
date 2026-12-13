---
kind: issue
area: sessions
status: open
opened: 2026-12-13
---

# The agent id has two patterns that disagree

Found by the review of specification revision 5 (finding R5-20,
`docs/notes/research/2026-12-13_review_interface_spec_rev5.md`).

- `autoresearch/sessions.py` (`_AGENT_ID`, package 9a) accepts `skeptic-`, `reviewer-` or
  `investigator-` followed by any hyphen-joined words of letters and digits. Its tests accept
  `skeptic-T-000001`, `skeptic-C-3-17` and also `skeptic-postdoc`.
- `autoresearch/records.py` (`AGENT_RE`, package 10) accepts only `skeptic-RP-<n>` or
  `skeptic-F-<n>`, `reviewer-RV-<n>`, `investigator-IV-<n>`, and adds `standin`.
- Spec Section 0 says `skeptic-<target id>`, `reviewer-<RV id>`, `investigator-<IV id>` and
  `standin`. The skeptic's targets (which record kinds it audits) decide which of the two is
  right.

One value defined twice is a bug (owner's rule: one source of truth). **Fix (package 9c):**
settle the skeptic's target kinds against Section 0 and the audit tool (`write_audit`,
Section 5.2), keep the one pattern in `records.py`, and make `sessions.role_of` use it,
with the session tests' ids changed to valid ones.
