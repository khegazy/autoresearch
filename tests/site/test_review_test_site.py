"""Site test of the test lab's review-test entry (``examples/poisson1d/run_tests.py``, interface spec Sec. 5.5.3, item 4) in the real trial image.

The unit tests (``tests/test_poisson1d_run_tests.py``) run the entry with the development environment's Python. This test runs it in the
trial image, as a ``review_test`` trial does, with the checkout read-only at ``/work``, no network and the trial's resource limits, and checks
what only the image can show: that the standard-library test runner, torch and Hydra are all there (the image has no test framework), that
the exit codes are 0 for passing tests and 1 for a failing one or none, and that nothing is written outside ``/out``. It runs on the login
node, with no Slurm job. Needs podman-hpc and the trial image (``docs/design/trials.qmd``)::

    source scripts/dev_env.sh
    AUTORESEARCH_TRIAL_IMAGE=<trial image> \\
      $AUTORESEARCH_SCRATCH/venvs/09c/bin/python -m pytest -m site tests/site/test_review_test_site.py -s

The one-job check through the lab's own ``submit_checker_trial`` (``review_test`` on a debug node) belongs to package Z's rehearsal.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest
from autoresearch.trial import TRIAL_LIMITS, podman_env

SCRATCH = Path(os.environ.get("AUTORESEARCH_SCRATCH", "/nonexistent"))
IMAGE = os.environ.get("AUTORESEARCH_TRIAL_IMAGE", "localhost/autoresearch-trial:wp5")
EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
pytestmark = [
    pytest.mark.site,
    pytest.mark.skipif(shutil.which("podman-hpc") is None, reason="needs podman-hpc"),
]


def run_in_image(
    out: Path, *overrides: str, work: Path = EXAMPLES
) -> subprocess.CompletedProcess:
    """Run ``python -P poisson1d/run_tests.py`` in the trial image with ``work`` at ``/work`` (read-only) and ``out`` at ``/out``."""
    command = [
        "podman-hpc", "run", "--rm", "--network=none", *TRIAL_LIMITS, "-e", "HOME=/tmp", "-e", "PYTHONDONTWRITEBYTECODE=1",
        "--workdir", "/work", "-v", f"{work}:/work:ro", "-v", f"{out}:/out", IMAGE, "/usr/local/bin/python", "-P", "poisson1d/run_tests.py",
        "hydra.run.dir=/out", *overrides,
    ]  # fmt: skip
    return subprocess.run(
        command,
        env=podman_env(SCRATCH / "podman"),
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )


@pytest.fixture
def out():
    """A folder on scratch for the trial's ``/out`` (a compute node must see it, as for a real trial)."""
    root = SCRATCH / "tmp" / "site-tests"
    root.mkdir(parents=True, exist_ok=True)
    path = Path(tempfile.mkdtemp(dir=root))
    yield path
    shutil.rmtree(path, ignore_errors=True)


def test_the_projects_tests_pass_in_the_trial_image_and_a_selection_without_tests_fails(
    out,
):
    done = run_in_image(out, "seed=1", "tests.name=forcing")
    print(done.stdout[-600:], done.stderr[-600:])
    assert done.returncode == 0 and "OK" in done.stderr, (
        done.stderr
    )  # the report is on standard error (D-149)
    assert (out / ".hydra").is_dir()  # Hydra wrote only below /out
    assert run_in_image(out, "tests.name=no_such_test").returncode == 1


def test_a_failing_test_in_the_image_exits_one(out, tmp_path):
    work = tmp_path / "work"
    shutil.copytree(EXAMPLES / "poisson1d", work / "poisson1d", dirs_exist_ok=True)
    (work / "poisson1d" / "tests" / "test_bad.py").write_text("import unittest\n\nclass T(unittest.TestCase):\n    def test_bad(self):\n        self.assertEqual(1, 2)\n")  # fmt: skip
    done = run_in_image(out, work=work)
    assert (
        done.returncode == 1 and "FAILED" in done.stderr and "test_bad" in done.stderr
    ), done.stderr[-600:]  # a reviewer sees which test failed
