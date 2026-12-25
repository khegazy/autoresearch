"""``alive(pid)`` and ``orphaned(parent)`` for the fake programs, which are copied alone into a test's ``bin`` folder and cannot import ``autoresearch``.

The same judgement as ``autoresearch.lab_manager.process_start`` (a zombie, state ``Z`` in field 3 of ``/proc/<pid>/stat``,
has ended): an orphan that the test worker adopted (``conftest.no_process_outlives_the_tests``) stays a zombie, and
``os.kill(pid, 0)`` would call it alive.

``orphaned`` is how a fake that waits (the fake ``podman-hpc run`` and ``claude``) ends when its parent has: a process whose
parent ended is adopted by the test worker or by process 1, and nothing else would ever end it (a fake ``podman-hpc run`` that
the test run's end left behind lived for 1.5 hours on a login node, 25 Dec 2026).
"""

import os
from pathlib import Path


def alive(pid):
    """Whether process ``pid`` exists and is not a zombie (or dead)."""
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except (FileNotFoundError, ProcessLookupError):
        return False
    return state not in ("Z", "X")


def orphaned(parent):
    """Whether the process that started this one, ``parent`` (``os.getppid()`` read at the start), has ended."""
    return os.getppid() != parent
