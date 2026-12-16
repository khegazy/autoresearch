"""A stand-in for ``rread``'s child whose ``score`` operation writes crafted score records (tests replace ``rread.CHILD`` with it).

Like ``rread_child.py``, but a ``score`` call writes the record that the trial's folder says: the file
``<trial folder>/fake_score.json`` holds ``{"status": "ok" | "invalid" | "failed", "cases": {case: {measure: value}}}``
(``ok`` with no cases when the file is absent). Every call also writes its request to
``<trial folder>/fake_score_request.json``. ``files`` is the real operation.
"""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from autoresearch import rread


def crafted_score(request: dict) -> None:
    kwargs = request["kwargs"]
    folder = Path(kwargs["trial_dir"])
    # Written whole (a reader waits for the name, then parses it): a slow CI runner read it half written.
    (folder / "fake_score_request.json.tmp").write_text(json.dumps(request))
    os.replace(
        folder / "fake_score_request.json.tmp", folder / "fake_score_request.json"
    )
    crafted = (
        json.loads((folder / "fake_score.json").read_text())
        if (folder / "fake_score.json").exists()
        else {}
    )
    status = crafted.get("status", "ok")
    record = {
        "trial": folder.name, "evaluator_version": kwargs["version"], "case_set": kwargs["case_set"],
        "status": status, "invalid_reason": "fake" if status == "invalid" else None,
        "failure": "scorer_error" if status == "failed" else None,
        "detail": "fake failure" if status == "failed" else "",
        "cases": crafted.get("cases", {}) if status == "ok" else {}, "checks": {}, "outputs": {},
        "scored_at": "2026-12-13T00:00:00Z",
    }  # fmt: skip
    scores = Path(kwargs["scores_dir"])
    scores.mkdir(parents=True, exist_ok=True)
    tmp = scores / f".{kwargs['version']}.tmp"
    tmp.write_text(json.dumps(record))
    os.replace(tmp, scores / f"{kwargs['version']}.json")


rread.OPS["score"] = crafted_score
rread.main()
