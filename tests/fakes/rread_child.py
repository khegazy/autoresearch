"""A stand-in for ``autoresearch.rread``'s child (tests replace ``rread.CHILD`` with it; see ``conftest.py``).

``files`` is the real operation. ``score`` does not run a container: it behaves as the file
``<trial folder>/fake_score`` says (one word; ``ok`` when the file is absent), and writes
the record atomically like ``score_trial``:

* ``ok`` or ``invalid``: a record with that status.
* ``failed``: a ``failed`` record (``scorer_error``).
* ``nothing``: exits with code 1 and no record.
* ``hang``: sleeps until killed.
* ``count``: like ``ok``, after appending one line to ``<trial folder>/fake_score_runs``.

Every ``score`` call also writes its request to ``<trial folder>/fake_score_request.json``.
"""

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from autoresearch import rread


def fake_score(request: dict) -> None:
    kwargs = request["kwargs"]
    folder = Path(kwargs["trial_dir"])
    (folder / "fake_score_request.json").write_text(json.dumps(request))
    mode = (
        (folder / "fake_score").read_text().strip()
        if (folder / "fake_score").exists()
        else "ok"
    )
    if mode == "hang":
        time.sleep(3600)
    if mode == "nothing":
        sys.exit(1)
    if mode == "count":
        with (folder / "fake_score_runs").open("a") as runs:
            runs.write("x\n")
    status = {"invalid": "invalid", "failed": "failed"}.get(mode, "ok")
    record = {
        "trial": folder.name, "evaluator_version": kwargs["version"], "case_set": kwargs["case_set"],
        "status": status, "invalid_reason": "fake" if status == "invalid" else None,
        "failure": "scorer_error" if status == "failed" else None,
        "detail": "fake failure" if status == "failed" else "", "cases": [], "checks": [], "outputs": {},
        "scored_at": "2026-12-13T00:00:00Z",
    }  # fmt: skip
    scores = Path(kwargs["scores_dir"])
    scores.mkdir(parents=True, exist_ok=True)
    tmp = scores / f".{kwargs['version']}.tmp"
    tmp.write_text(json.dumps(record))
    os.replace(tmp, scores / f"{kwargs['version']}.json")


rread.OPS["score"] = fake_score
rread.main()
