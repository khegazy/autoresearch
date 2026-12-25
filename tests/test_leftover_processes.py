"""The leftover-process check of ``conftest.py``: the worker adopts orphans and finds them whatever their command line, and nothing in it takes a ``Popen`` child's exit status."""

import importlib.util
import os
import signal
import subprocess
import threading
import time

import pytest

from helpers import FAKES, LINUX, descendants, gone, reap_orphan_zombies, wait_for

pytestmark = pytest.mark.skipif(
    not LINUX, reason="needs Linux (child subreaper, /proc)"
)


def orphan(seconds: int) -> int:
    """Start ``sleep <seconds>`` whose shell ends at once, so the ``sleep`` is adopted by this worker; return its pid."""
    done = subprocess.run(["sh", "-c", f"sleep {seconds} >/dev/null 2>&1 & echo $!"], capture_output=True, text=True, check=True)  # fmt: skip
    return int(done.stdout)


def test_an_orphan_that_names_no_test_folder_is_a_descendant_with_its_command_line():
    pid = orphan(61)  # a command line with no path of the test
    try:
        assert descendants()[pid] == ("S", "sleep 61")
    finally:
        os.kill(pid, signal.SIGKILL)


def test_an_adopted_zombie_counts_as_ended_for_the_lab_the_helpers_and_the_fakes():
    """The worker never waits for what it adopts, so a killed orphan stays a zombie: ``os.kill(pid, 0)`` would call it alive."""
    spec = importlib.util.spec_from_file_location(
        "process_alive", FAKES / "process_alive.py"
    )
    fakes = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fakes)
    pid = orphan(62)
    assert fakes.alive(pid) and not gone(pid)
    os.kill(pid, signal.SIGKILL)
    deadline = time.monotonic() + 30
    while descendants()[pid][0] != "Z" and time.monotonic() < deadline:
        time.sleep(0.02)
    assert descendants()[pid][0] == "Z" and gone(pid) and not fakes.alive(pid)


def test_a_child_of_the_worker_keeps_its_exit_status_while_other_threads_are_busy():
    """Nothing in the worker waits for a child but its owner (a thread that did, once, made ``false`` exit 0)."""
    stop = threading.Event()

    def busy():
        while not stop.is_set():
            sum(range(10000))

    hogs = [threading.Thread(target=busy) for _ in range(3)]
    for hog in hogs:
        hog.start()
    try:
        assert {subprocess.run(["false"]).returncode for _ in range(100)} == {1}
    finally:
        stop.set()
        for hog in hogs:
            hog.join()


def test_an_adopted_orphan_that_ended_is_reaped_but_a_popen_child_keeps_its_exit_status():
    """Adopted zombies are reaped after each test (25 Dec 2026: they reached thousands in a full run on a login node), and a
    child that a live ``Popen`` owns is left to it, so its exit status is not lost."""
    pid = orphan(0)
    owned = subprocess.Popen(["sh", "-c", "exit 3"])
    wait_for(lambda: descendants().get(pid, ("Z",))[0] == "Z" and descendants().get(owned.pid, ("",))[0] == "Z", "both to end")  # fmt: skip
    assert reap_orphan_zombies() >= 1
    assert pid not in descendants() and owned.pid in descendants()
    assert owned.wait(timeout=10) == 3
