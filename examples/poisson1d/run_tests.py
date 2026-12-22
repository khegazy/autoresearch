"""Hydra entry point of the test lab's code review: run the project's tests and exit with their result.

A reviewer's ``review_test`` trial runs this program in the trial container (``docs/design/test_lab.qmd``, "Review tests").
The lab judges the run by its exit code alone (``Checkers.own_test_runs``): 0 if every selected test passed in every round, 1 otherwise,
including a selection that finds no test (a review needs tests that run). The tests are plain ``unittest`` tests, because the trial
image holds the standard library and no test framework. The test output goes to standard output, which the lab keeps (its tail) in the
trial's logs. The trial writes no ``prediction.npy``, so the scorer ends it ``invalid``: only the exit code counts.

Run from ``examples/`` (or with it on ``PYTHONPATH``)::

    python -m poisson1d.run_tests tests.name=forcing seed=3
"""

import random
import sys
import unittest

import hydra
import numpy as np
import torch
from omegaconf import DictConfig

ROUNDS_MAX = (
    100  # a review's trial is bounded by its walltime; this only catches a typo
)


def run_tests(cfg: DictConfig) -> bool:
    """Load the selected tests and run them ``cfg.tests.rounds`` times; return whether every round passed.

    Parameters
    ----------
    cfg : omegaconf.DictConfig
        Config with ``seed`` and ``tests`` (``rounds``, ``path``, ``pattern``, ``name``; see ``conf/run_tests.yaml``).

    Returns
    -------
    bool
        ``True`` if at least one test ran in every round and none failed or raised.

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
    loader = unittest.TestLoader()
    if t.name:
        loader.testNamePatterns = [f"*{t.name}*"]
    ok = True
    for _ in range(t.rounds):
        random.seed(cfg.seed), np.random.seed(cfg.seed), torch.manual_seed(cfg.seed)
        suite = loader.discover(
            t.path, pattern=t.pattern
        )  # a suite empties itself as it runs: load it again each round
        result = unittest.TextTestRunner(stream=sys.stdout, verbosity=2).run(suite)
        ok = ok and result.wasSuccessful() and result.testsRun > 0
    return ok


@hydra.main(config_path="conf", config_name="run_tests", version_base="1.3")
def main(cfg: DictConfig) -> None:
    """Run the tests in the working directory and exit 0 if they passed, else 1."""
    sys.exit(0 if run_tests(cfg) else 1)


if __name__ == "__main__":
    main()
