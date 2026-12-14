---
kind: issue
area: records
status: open
opened: 2026-12-13
---

# Allocating a record id and writing the record are not one step

`records.next_id` returns 1 + the largest id found on disk, and `records.write_record`
writes the file later. Two callers that allocate an id of the same kind before either has
written get the same id, and the second `write_record` replaces the first record without
an error (records are rewritten in place on updates, so the write cannot refuse an existing
file).

Evidence: reasoned from the code. Within one `serve` process this needs two tool calls
handled concurrently, in threads or across an `await` between the two calls; that wiring
does not exist yet (package 10, second part).

Proposed fix: the wiring commit allocates and writes under one lock (for example by
holding a per-kind lock across `next_id` and the first `write_record`), and a test runs two
creating tools at once and checks that both records exist.
