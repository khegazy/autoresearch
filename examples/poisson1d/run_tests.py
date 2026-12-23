"""Hydra entry point of the test lab's code review: run the project's tests and exit with their result.

A reviewer's ``review_test`` trial runs this program in the trial container (``docs/design/test_lab.qmd``, "Review tests").
The lab judges the run by its exit code alone (``Checkers.own_test_runs``): 0 if every selected test passed in every round, 1 otherwise,
including a selection that runs no test (a review needs tests that run: skipped tests and expected failures do not count). The tests are plain ``unittest`` tests, because the trial
image holds the standard library and no test framework. The test output goes to standard error (as ``unittest``'s own does), whose tail the lab keeps in the
trial's logs and ``get_trial`` shows: the names of the failed tests are there. The trial writes no ``prediction.npy``, so the scorer ends it ``invalid``: only the exit code counts.

Run from ``examples/`` with ``-P``, so that Python never puts the working folder or this file's folder on the import path (the
folder holds the code under review, and a ``types.py`` there would replace the real one before this file runs)::

    python -P poisson1d/run_tests.py tests.name=forcing seed=3
"""

import json
import random
import secrets
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import hydra
import numpy as np
import torch
from omegaconf import DictConfig, OmegaConf

CWD = Path.cwd()  # the tree under review: on the import path of the child only, just before it loads the tests
ROUNDS_MAX = (
    100  # a review's trial is bounded by its walltime; this only catches a typo
)


def child() -> None:
    """Run the tests of the job on standard input in this process; write the completion record last (see :func:`run_tests`)."""
    job = json.load(sys.stdin)
    t, ran, ok = job["tests"], 0, True
    # The tests import the code under review: every module this program needs is loaded by now.
    sys.path.insert(0, str(CWD))
    loader = unittest.TestLoader()
    if t["name"]:
        loader.testNamePatterns = [f"*{t['name']}*"]
    for _ in range(t["rounds"]):
        random.seed(job["seed"]), np.random.seed(job["seed"]), torch.manual_seed(job["seed"])  # fmt: skip
        suite = loader.discover(
            t["path"], pattern=t["pattern"]
        )  # a suite empties itself as it runs: load it again each round
        result = unittest.TextTestRunner(stream=sys.stderr, verbosity=2).run(suite)
        ran = result.testsRun - len(result.skipped) - len(result.expectedFailures)
        ok = ok and result.wasSuccessful() and ran > 0  # skipped tests prove nothing
    Path(job["record"]).write_text(json.dumps({"nonce": job["nonce"], "ok": ok}))


def run_tests(cfg: DictConfig) -> bool:
    """Run the selected tests ``cfg.tests.rounds`` times in a child process; return whether every round passed.

    The tests run in a child so that code under review cannot end this program with a pass: an import-time ``sys.exit(0)`` or
    ``os._exit(0)`` ends the child before it writes its completion record. The parent generates a nonce, gives it to the child on standard
    input (not on its command line or environment), and passes only if the record exists, carries the nonce and says ``ok``. A round passes
    only if at least one test ran that was not skipped or an expected failure. This does not stop in-process forgery: the verdict is
    computed in the process that runs the code under test, so any code the tests import can patch ``unittest`` (the runner, the
    result or the nonce's reader) and forge a pass. Reading the tests for that is the reviewer's job. Both processes run
    with ``-P``, and the child puts the working folder on the import path only once every module of this program is loaded.

    Parameters
    ----------
    cfg : omegaconf.DictConfig
        Config with ``seed`` and ``tests`` (``rounds``, ``path``, ``pattern``, ``name``; see ``conf/run_tests.yaml``).

    Returns
    -------
    bool
        ``True`` if the child's record is genuine and every round passed.

    Raises
    ------
    ValueError
        If ``seed`` is not a non-negative integer or ``tests.rounds`` is not in ``1..ROUNDS_MAX``.
    """
    t = cfg.tests
    if not (isinstance(cfg.seed, int) and cfg.seed >= 0):
        raise ValueError(f"seed must be a non-negative integer, got {cfg.seed!r}")
    if not (isinstance(t.rounds, int) and 1 <= t.rounds <= ROUNDS_MAX):
        raise ValueError(
            f"tests.rounds must be an integer in 1..{ROUNDS_MAX}, got {t.rounds!r}"
        )
    nonce = secrets.token_hex(16)
    with tempfile.TemporaryDirectory() as folder:
        job = {"seed": cfg.seed, "tests": OmegaConf.to_container(t), "nonce": nonce, "record": str(Path(folder) / "record.json")}  # fmt: skip
        done = subprocess.run(  # noqa: S603
            [sys.executable, "-P", __file__, "--child"],
            input=json.dumps(job), text=True, check=False,
        )  # fmt: skip
        try:
            record = json.loads(Path(job["record"]).read_text())
        except (OSError, ValueError):
            return False
    return done.returncode == 0 and record.get("nonce") == nonce and record.get("ok") is True  # fmt: skip


@hydra.main(config_path="conf", config_name="run_tests", version_base="1.3")
def main(cfg: DictConfig) -> None:
    """Run the tests in the working directory and exit 0 if they passed, else 1."""
    sys.exit(0 if run_tests(cfg) else 1)


if __name__ == "__main__":
    if not sys.flags.safe_path:  # a check of the entry only: without -P a module of the tree has already run by now
        sys.exit("run_tests: start it with python -P (see the docstring)")
    child() if sys.argv[1:] == ["--child"] else main()
