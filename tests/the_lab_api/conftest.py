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

import os
import subprocess
import sys
from pathlib import Path

import pytest

_SBATCH = """#!/bin/bash
echo "sbatch $*" >> @DIR@/calls.log
grep '^#SBATCH' "${@: -1}" >> @DIR@/sbatch_directives.log
echo "SLURM_CONF=${SLURM_CONF:-unset}" >> @DIR@/slurm_conf.log
case "$(cat @DIR@/sbatch.mode)" in
  ok) echo 4242 ;;
  fail) echo "sbatch: error: Batch job submission failed" >&2; exit 1 ;;
  timed_out) echo "sbatch: error: Batch job submission failed: Socket timed out on send/recv operation" >&2; exit 1 ;;
  no_id) echo "sbatch: unexpected banner" ;;
  hang) exec sleep 60 ;;
  submit_then_hang) echo submitted >> @DIR@/submitted; exec sleep 60 ;;
esac
"""
# squeue and sacct answer from <tool>.out (or <tool>.byname for --name queries)
# after <tool>.delay seconds.
_QUERY = """#!/bin/bash
echo "@TOOL@ $*" >> @DIR@/calls.log
sleep "$(cat @DIR@/@TOOL@.delay 2>/dev/null || echo 0)"
case "$*" in *--name*) cat @DIR@/@TOOL@.byname 2>/dev/null ;; *) cat @DIR@/@TOOL@.out 2>/dev/null ;; esac
exit "$(cat @DIR@/@TOOL@.rc 2>/dev/null || echo 0)"
"""
_LOG_ONLY = """#!/bin/bash
echo "@TOOL@ $*" >> @DIR@/calls.log
"""


class Scheduler:
    """The fake scheduler's folder: set its answers, read the calls it received."""

    def __init__(self, folder: Path) -> None:
        self.dir = folder

    def set(self, **files: str) -> None:
        """Write answer files, e.g. ``set(**{"sbatch.mode": "fail", "squeue.out": "..."})``."""
        for name, text in files.items():
            (self.dir / name).write_text(text)

    def calls(self, tool: str) -> list[str]:
        """Command lines received by ``tool``, in order."""
        log = self.dir / "calls.log"
        lines = log.read_text().splitlines() if log.exists() else []
        return [line for line in lines if line.split()[0] == tool]

    def slurm_conf_seen(self) -> list[str]:
        """The SLURM_CONF value (or ``unset``) that each sbatch call ran with."""
        log = self.dir / "slurm_conf.log"
        return log.read_text().splitlines() if log.exists() else []

    def directives(self) -> list[str]:
        """The ``#SBATCH`` lines of every script given to sbatch."""
        log = self.dir / "sbatch_directives.log"
        return log.read_text().splitlines() if log.exists() else []


@pytest.fixture(autouse=True)
def fresh_query_cache():
    """The executor shares one squeue/sacct result per scheduler (P4); no test may see another's."""
    slurm = pytest.importorskip("the_lab.executors.slurm")
    slurm._QUERIES.clear()
    slurm._ASKED.clear()


@pytest.fixture
def scheduler(tmp_path, monkeypatch) -> Scheduler:
    """Fake Slurm commands that the executor's ``bash -lc`` finds first."""
    folder = tmp_path / "fake_slurm"
    folder.mkdir()
    for tool, template in (
        ("sbatch", _SBATCH),
        ("squeue", _QUERY),
        ("sacct", _QUERY),
        ("scancel", _LOG_ONLY),
        ("scontrol", _LOG_ONLY),
    ):
        script = folder / tool
        script.write_text(
            template.replace("@DIR@", str(folder)).replace("@TOOL@", tool)
        )
        script.chmod(0o755)
    (folder / "sbatch.mode").write_text("ok")
    home = tmp_path / "home"
    home.mkdir()
    (home / ".bash_profile").write_text(f'export PATH="{folder}:$PATH"\n')
    monkeypatch.setenv("HOME", str(home))
    found = subprocess.run(
        ["bash", "-lc", "command -v sbatch"], capture_output=True, text=True, check=True
    )
    assert found.stdout.strip() == str(folder / "sbatch"), (
        "fake sbatch is not first on PATH"
    )
    return Scheduler(folder)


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
