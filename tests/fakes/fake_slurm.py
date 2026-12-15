"""A fake Slurm for the tests: ``sbatch``, ``squeue``, ``sacct``, ``scancel`` and ``scontrol`` scripts and a ``.bash_profile`` that puts them first on PATH.

Used by ``tests/the_lab_api/conftest.py`` (the patched server alone) and by the submission tests
with the real server (``tests/test_submission_real_server.py``). The executor passes a reduced
environment, and a login shell may rebuild PATH, so the PATH entry goes into a ``.bash_profile``
in the server's HOME, the same way a real user's profile would change it. Each fake appends its
command line to ``calls.log`` and reads what to answer from files in the fake's folder.
"""

from __future__ import annotations

from pathlib import Path

_SBATCH = """#!/bin/bash
echo "sbatch $*" >> @DIR@/calls.log
grep '^#SBATCH' "${@: -1}" >> @DIR@/sbatch_directives.log
echo "SLURM_CONF=${SLURM_CONF:-unset}" >> @DIR@/slurm_conf.log
case "$(cat @DIR@/sbatch.mode)" in
  ok) echo 4242 ;;
  fail) echo "sbatch: error: Batch job submission failed" >&2; exit 1 ;;
  limit) echo "sbatch: error: Batch job submission failed: QOSMaxSubmitJobPerUserLimit" >&2; exit 1 ;;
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
            tmp = self.dir / f".{name}.tmp"
            tmp.write_text(text)
            tmp.replace(
                self.dir / name
            )  # atomic: a fake that reads it at this moment sees the old or the new answer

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


def install(folder: Path, home: Path) -> Scheduler:
    """Write the fake commands into ``folder`` and a ``.bash_profile`` in ``home`` that finds them first."""
    folder.mkdir(parents=True, exist_ok=True)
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
    home.mkdir(parents=True, exist_ok=True)
    (home / ".bash_profile").write_text(f'export PATH="{folder}:$PATH"\n')
    return Scheduler(folder)
