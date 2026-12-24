"""``alive(pid)`` for the fake programs, which are copied alone into a test's ``bin`` folder and cannot import ``autoresearch``.

The same judgement as ``autoresearch.lab_manager.process_start`` (a zombie, state ``Z`` in field 3 of ``/proc/<pid>/stat``,
has ended): an orphan that the test worker adopted (``conftest.no_process_outlives_the_tests``) stays a zombie, and
``os.kill(pid, 0)`` would call it alive.
"""

from pathlib import Path


def alive(pid):
    """Whether process ``pid`` exists and is not a zombie (or dead)."""
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except (FileNotFoundError, ProcessLookupError):
        return False
    return state not in ("Z", "X")
