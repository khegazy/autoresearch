---
kind: issue
area: records
status: open
opened: 2026-12-13
---

# `retry_of` accepts only trial ids, but hidden runs are retried too

Specification Section 4, rule 2 (revision 5): a failed run is retried as a new run of the
same letter, and `retry_of` names the run it retries. That includes hidden candidate seeds
(`H-`) and planted checks (`L-`). `records.RunRecord.retry_of` is typed `ident("T") | None`
(`autoresearch/records.py`), so the record of a hidden retry would be refused.

**Fix:** `retry_of` accepts an id of the same letter as the record's own id, with a test for
each letter and a test that a different letter is refused. Package 9b if its submission path
creates retries; otherwise the package that does (ruling of the lead agent, 13 Dec 2026).
