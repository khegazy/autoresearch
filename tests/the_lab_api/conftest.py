"""Fixtures for the tests of the patched the_lab.api (marker ``the_lab_api``).

These tests import ``the_lab`` from the pinned, patched install made by
``scripts/install_the_lab_api.sh`` and run with that environment's Python, for
example ``$AUTORESEARCH_SCRATCH/venvs/the_lab/bin/python -m pytest tests/the_lab_api``.
In any other environment each module skips itself.

The fake scheduler puts ``sbatch``, ``squeue``, ``sacct``, ``scancel`` and
``scontrol`` scripts first on the PATH that the executor's ``bash -lc`` sees. The
executor passes a reduced environment, and a login shell may rebuild PATH, so the
PATH entry goes into a ``.bash_profile`` in a temporary HOME, the same way a
real user's profile would change it. Each fake appends its command line to
``calls.log`` and reads what to answer from files in the fake's folder.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "fake_slurm", Path(__file__).parents[1] / "fakes" / "fake_slurm.py"
)
fake_slurm = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(fake_slurm)


@pytest.fixture(autouse=True)
def fresh_query_cache():
    """The executor shares one squeue/sacct result per scheduler (P4); no test may see another's."""
    slurm = pytest.importorskip("the_lab.executors.slurm")
    slurm._QUERIES.clear()
    slurm._ASKED.clear()


@pytest.fixture
def scheduler(tmp_path, monkeypatch) -> fake_slurm.Scheduler:
    """Fake Slurm commands that the executor's ``bash -lc`` finds first."""
    home = tmp_path / "home"
    scheduler = fake_slurm.install(tmp_path / "fake_slurm", home)
    monkeypatch.setenv("HOME", str(home))
    found = subprocess.run(
        ["bash", "-lc", "command -v sbatch"], capture_output=True, text=True, check=True
    )
    assert found.stdout.strip() == str(scheduler.dir / "sbatch"), (
        "fake sbatch is not first on PATH"
    )
    return scheduler


@pytest.fixture
def python_path(tmp_path) -> str:
    """A Python 3 interpreter path that is not the bare name ``python3``."""
    link = tmp_path / "pyenv" / "bin" / "python-configured"
    link.parent.mkdir(parents=True)
    link.symlink_to(os.path.realpath(sys.executable))
    return str(link)


@pytest.fixture
def lab_repo(tmp_path) -> dict:
    """A git repository with one commit, as the lab's main repository."""
    repo = tmp_path / "repo"
    repo.mkdir()
    env = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}

    def git(*args: str) -> str:
        done = subprocess.run(
            [
                "git",
                "-C",
                str(repo),
                "-c",
                "user.name=t",
                "-c",
                "user.email=t@localhost",
                *args,
            ],
            capture_output=True,
            text=True,
            check=True,
            env={**os.environ, **env},
        )
        return done.stdout.strip()

    git("init", "-q", "-b", "main")
    (repo / "solver.py").write_text("print('hi')\n")
    git("add", ".")
    git("commit", "-qm", "base")
    return {"path": repo, "branch": "main", "commit": git("rev-parse", "HEAD")}
