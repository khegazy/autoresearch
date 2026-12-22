---
kind: research
area: phase2
status: done
opened: 2026-12-22
---

# Phase 2 spikes SP-det and SP-lookup (22 Dec 2026)

## Summary

Two of the three spikes of the Phase 2 plan (`plans/phase2.md`, Sec. 5.3) ran on 22 Dec 2026, and both
answered yes. **SP-det:** two trials of the test problem's baseline with the same commit, seed and
configuration, run through the lab's real trial path on a GPU node, wrote byte-identical outputs.
**SP-lookup:** a login-node process reached the arXiv API and Crossref, and matching on title and the
first author's surname verified 20 real references and rejected 5 altered ones. The third spike, SP-gh,
waits for the test repository's token (owner actions); a merge in the test repository with the build's
own GitHub connection worked (`questions/answered.md`, Q-TRUST-2). One part of SP-gh is answered: `gh`, which spec revision 6 has `serve` call,
is not installed on the login node the build uses, so package F must install it under the scratch folder or
call GitHub's REST API directly.

## SP-det: is a trial repeatable bit for bit?

- **What ran.** One GPU debug job on the trial image pinned in the test lab's `lab.yaml`, submitted
  through `autoresearch.trial` and the patched the_lab.api exactly as `tests/site/test_trial_site.py`
  does: two trials, both the test problem's baseline on the paper's case, seed 0, 40 000 steps, packed in
  one job (a temporary test reusing that file's `run_batch`; not committed).
- **Result.** `prediction.npy`, `config.yaml`, `train_log.jsonl` and `train.log` were byte-identical
  (equal SHA-256). Both scored a relative L2 error of 8.967360431618667, the same as the 13 Dec runs
  (`docs/design/trials.qmd`, packing table; `research/2026-12-13_review_wp6.md`, item M4, which also found
  two CUDA repeats bit-identical for the plain and the multi-scale network). Only `result.json` differed:
  it holds timings. The job took 236 s from submission to the end of the test.
- **Why it holds.** The test problem sets `torch.use_deterministic_algorithms(True)` and
  `CUBLAS_WORKSPACE_CONFIG` (WP6 review, M4). The lab does not; a student's code that drops these, or uses
  an operation without a deterministic kernel, may not repeat.
- **What it means for package D** (the "no effect" signal, plan Sec. 2.7). The signal compares the
  template's declared output files, never `result.json`. Identical outputs across the values of a swept key
  are evidence the key had no effect. Differing outputs prove nothing when the code is not deterministic,
  so the signal can only raise a flag, never clear a claim, and code that is not deterministic makes it
  silent (missed cases only, no false flags).

## SP-lookup: can the lab verify a reference?

- **What ran.** A script (standard library only) on a login node fetched 25 references, one request every
  3.1 s (arXiv asks for at most one every 3 s): 16 by arXiv id from `export.arxiv.org/api/query` and 9 by
  DOI from `api.crossref.org/works/`. A reference passed when the normalised titles' `difflib` ratio was at
  least 0.9 and the first author's surname matched. The User-Agent was generic; nothing about the owner or
  the project was sent.
- **Real references (20).** All verified, ratios 0.99 to 1.0. The 0.99 is Welch (1947), whose Crossref
  title carries a scanning error ("VARLANCES"), so an exact match would have failed it.
- **Altered references (5).** All rejected: a wrong title on a real arXiv id (ratio 0.24), a wrong first
  author (surname mismatch), an arXiv id that does not exist (no entry), a DOI that does not exist
  (HTTP 404), and a swapped id (ratio 0.20).
- **Speed.** 0.05 to 0.3 s per request.
- **For package B.** The threshold has a wide margin on both sides here (altered titles below 0.25, real
  ones at 0.99 or more), but 25 cases are few. The lab's parser must not use the standard library's XML
  parser on arXiv's Atom reply (it does not guard against entity expansion); use `defusedxml` or a parser
  with entities off. The spike ran on a login node other than the test lab's; both sit on the same
  network, which is an assumption, not a measurement.

## Where this note is unsure

- SP-det is one pair of runs of one model; the 13 Dec measurements add three more pairs. It says nothing
  about students' models.
- SP-lookup's titles and surnames for the 20 real references were written from memory and then confirmed
  by the lookups themselves (all matched); they are well-known papers, but the test set is small.
