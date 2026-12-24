"""The leftover-process check of ``conftest.py``: the worker adopts orphans, finds them whatever their command line, and reaps what it adopts."""

import os
import signal
import subprocess
import sys
import time

import pytest

from helpers import SUBREAPER, descendants

pytestmark = pytest.mark.skipif(
    not SUBREAPER, reason="needs Linux (child subreaper, /proc)"
)


def test_an_orphan_that_names_no_test_folder_is_a_descendant_with_its_command_line():
    """The shell ends at once and its background ``sleep`` (a command line with no path of the test) is adopted by this worker."""
    pid = int(
        subprocess.run(
            ["sh", "-c", "sleep 61 >/dev/null 2>&1 & echo $!"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    )
    try:
        assert descendants()[pid] == ("S", "sleep 61")
    finally:
        os.kill(pid, signal.SIGKILL)


def test_an_adopted_zombie_is_waited_for_and_a_popen_child_keeps_its_return_code():
    """A killed orphan does not stay a zombie (a poll of ``os.kill(pid, 0)`` would call it alive); a killed ``Popen`` child, left unwaited for a while, still reports -9, not 0."""
    orphan = int(
        subprocess.run(
            ["sh", "-c", "sleep 62 >/dev/null 2>&1 & echo $!"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    )
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(62)"])
    os.kill(orphan, signal.SIGKILL), child.kill()
    deadline = time.monotonic() + 5
    while orphan in descendants() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert orphan not in descendants()
    assert child.wait() == -signal.SIGKILL
