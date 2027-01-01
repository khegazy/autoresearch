"""A stand-in for ``autoresearch.rread``'s child (tests replace ``rread.CHILD`` with it; see ``conftest.py``).

``files``, ``usage`` and ``diff`` are the real operations, except that ``files`` and ``diff`` sleep until killed (a
read stuck on a stalled file system) if any folder of the request holds a file named ``hang``,
and ``usage`` does the same when it reaches a folder that holds one (the agents before it have
printed their lines). For ``usage``, a measured folder holding a file named ``vanish`` reports
what a walk raced by an agent that renames its folders reports (everything missed, one entry
vanished).
``score`` does not run a container: it behaves as the file
``<trial folder>/fake_score`` says (one word; ``ok`` when the file is absent), and writes
the record atomically like ``score_trial``:

* ``ok`` or ``invalid``: a record with that status.
* ``failed``: a ``failed`` record (``scorer_error``).
* ``nothing``: exits with code 1 and no record.
* ``hang``: sleeps until killed.
* ``count``: like ``ok``, after appending one line to ``<trial folder>/fake_score_runs``.

Every ``score`` call also writes its request to ``<trial folder>/fake_score_request.json``.
A request with ``stage`` (a patched scoring of the investigator, spec Sec. 5.5.7) first copies that folder to ``trial_dir``, as the real child does,
and writes the request to ``<scores_dir>.request.json`` too, because ``trial_dir`` is removed after the scoring.

``wandb`` is the real operation (the real W&B library; a test puts ``WANDB_MODE=offline`` in the child's environment), except
that ``FAKE_WANDB`` in the child's environment can say ``fail`` (exit with code 3, no line) or ``hang`` (start the library's
service process with a real ``wandb.init``, then sleep until killed).
"""

import json
import os
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from autoresearch import rread


def fake_score(request: dict) -> None:
    kwargs = request["kwargs"]
    folder = Path(kwargs["trial_dir"])
    if request.get(
        "stage"
    ):  # an ``HW-`` scoring: the saved copy becomes the trial folder (the real child also removes it afterwards, which a test reads from the request below)
        shutil.copytree(request["stage"], folder, dirs_exist_ok=True)
        sidecar = Path(kwargs["scores_dir"])
        sidecar.parent.mkdir(parents=True, exist_ok=True)
        sidecar.with_name(sidecar.name + ".request.json").write_text(
            json.dumps(request)
        )
    # Written whole (a reader waits for the name, then parses it): a slow CI runner read it half written.
    (folder / "fake_score_request.json.tmp").write_text(json.dumps(request))
    os.replace(
        folder / "fake_score_request.json.tmp", folder / "fake_score_request.json"
    )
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
        "detail": "fake failure" if status == "failed" else "", "cases": {}, "checks": {}, "outputs": {},
        "scored_at": "2026-12-13T00:00:00Z",
    }  # fmt: skip
    scores = Path(kwargs["scores_dir"])
    scores.mkdir(parents=True, exist_ok=True)
    tmp = scores / f".{kwargs['version']}.tmp"
    tmp.write_text(json.dumps(record))
    os.replace(tmp, scores / f"{kwargs['version']}.json")


def hanging(operation):
    """Wrap a real operation: sleep until killed when a folder named in the request holds a file ``hang``."""

    def run(request: dict) -> None:
        def folders(value):  # every string of the request that names a folder
            if isinstance(value, str):
                yield value
            elif isinstance(value, dict):
                for item in value.values():
                    yield from folders(item)
            elif isinstance(value, list):
                for item in value:
                    yield from folders(item)

        if any((Path(f) / "hang").exists() for f in folders(request)):
            time.sleep(3600)
        operation(request)

    return run


def raced_tree_usage(real):
    """Wrap ``trial.tree_usage`` with the ``hang`` and ``vanish`` markers (see the module docstring)."""

    def run(root, *args, **kwargs):
        if (Path(root) / "hang").exists():
            time.sleep(3600)
        found = real(root, *args, **kwargs)
        return (
            (0, 0, found[2], found[3] + 1)
            if (Path(root) / "vanish").exists()
            else found
        )

    return run


def faulty_wandb(real):
    """Wrap the real ``wandb`` operation with the ``FAKE_WANDB`` modes (see the module docstring)."""

    def run(request: dict) -> None:
        mode = os.environ.get("FAKE_WANDB")
        if mode == "fail":
            sys.exit(3)
        if mode == "hang":
            import wandb

            wandb.init(project="p", settings=wandb.Settings(console="off", silent=True))
            time.sleep(3600)
        real(request)

    return run


from autoresearch import trial  # noqa: E402

trial.tree_usage = raced_tree_usage(trial.tree_usage)
rread.OPS["score"] = fake_score
rread.OPS["files"] = hanging(rread.OPS["files"])
rread.OPS["wandb"] = faulty_wandb(rread.OPS["wandb"])
rread.OPS["diff"] = hanging(rread.OPS["diff"])
rread.main()
