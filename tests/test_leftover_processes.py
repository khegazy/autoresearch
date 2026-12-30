"""The leftover-process checks of ``conftest.py``: the worker adopts orphans and finds them whatever their command line, a test that leaves one fails by name, and nothing in it takes a ``Popen`` child's exit status. A worker that is killed runs no check, so the fake tmux panes end by themselves."""

import contextlib
import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time

import pytest

from helpers import (
    FAKES,
    HERE,
    LINUX,
    descendants,
    gone,
    make_control,
    processes_under,
    reap_orphan_zombies,
    wait_for,
    write_fake,
)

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


def test_a_test_that_leaves_a_process_in_its_folder_fails_by_name_and_the_process_is_killed(
    tmp_path,
):
    """A nested pytest run (this ``conftest.py`` loaded as a plugin) of a test that starts a ``sleep`` and never ends it."""
    (tmp_path / "test_leak.py").write_text("import subprocess\n\n\ndef test_leak(tmp_path):\n    subprocess.Popen(['sleep', '63'], cwd=tmp_path)\n")  # fmt: skip
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "test_leak.py", "-q", "-p", "no:cacheprovider", "-p", "conftest", "--basetemp", "inner"],
        cwd=tmp_path, env={**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, [str(HERE), os.environ.get("PYTHONPATH")]))},
        capture_output=True, text=True, timeout=120,
    )  # fmt: skip
    assert done.returncode == 1 and "test_leak.py::test_leak left processes running (now killed)" in done.stdout + done.stderr  # fmt: skip
    assert "sleep 63" in done.stdout and not [p for p, line in processes_under(tmp_path) if "sleep 63" in line]  # fmt: skip


def test_podman_hpcs_image_mount_outlives_the_run_and_does_not_fail_it(tmp_path):
    """A nested pytest run (as above) whose test leaves an orphan named ``squashfuse_ll``, as a site test's container start does
    through ``squash_mount.sh`` (D-218): the run passes and the process is left alive. Killed, the mount of the image's layer is
    dead and every later container of the image on the node fails to start (29 Dec 2026)."""
    (tmp_path / "test_mount.py").write_text(
        "import subprocess\n\n\ndef test_mount():\n"
        "    done = subprocess.run(['bash', '-c', 'exec -a squashfuse_ll sleep 66 >/dev/null 2>&1 & echo $!'], capture_output=True, text=True, check=True)\n"
        "    open('pid', 'w').write(done.stdout)\n"
    )  # fmt: skip
    try:
        done = subprocess.run(
            [sys.executable, "-m", "pytest", "test_mount.py", "-q", "-p", "no:cacheprovider", "-p", "conftest", "--basetemp", "inner"],
            cwd=tmp_path, env={**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, [str(HERE), os.environ.get("PYTHONPATH")]))},
            capture_output=True, text=True, timeout=120,
        )  # fmt: skip
        assert done.returncode == 0, done.stdout + done.stderr
        pid = int((tmp_path / "pid").read_text())
        assert not gone(pid) and descendants()[pid][1] == "squashfuse_ll 66"
    finally:
        for pid, _ in processes_under(tmp_path):  # its working folder is this test's
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)


def test_a_fake_container_ends_with_the_pane_that_runs_it(lab):
    """Killing the pane's wrapper (as an end of the test run would) leaves no ``podman-hpc run`` and no ``claude`` behind."""
    make_control(lab, "postdoc")
    wrapper = json.loads(
        (lab.sockets / "fake_tmux" / "test-lab--postdoc.json").read_text()
    )["pid"]
    pids = [
        pid for pid, _ in processes_under(lab.root) if pid != wrapper
    ]  # the fake podman-hpc run and the fake claude
    assert len(pids) >= 2
    os.kill(wrapper, signal.SIGKILL)
    wait_for(lambda: all(gone(pid) for pid in pids), "the container's processes to end")


def test_the_fake_panes_end_when_the_worker_that_started_them_is_killed(tmp_path):
    """A nested pytest run (as above) starts a lab's agent in a fake pane and kills itself (SIGKILL) in the test, as an
    interrupted run does to its xdist workers (execnet kills a worker that is still in a test): no fixture ends the
    fakes, and each pane is a detached session of its own, so nothing but the pane itself can end it (25-26 Dec 2026:
    panes and ``podman-hpc`` left with parent 1 for hours). The processes of the lab must be gone a moment later."""
    (tmp_path / "test_killed.py").write_text(
        "import os, signal\nfrom pathlib import Path\nfrom helpers import make_control\n\n\n"
        "def test_killed(lab):\n    make_control(lab, 'postdoc')\n"
        "    Path(__file__).with_name('holder').write_text(str(lab.holder))  # the lab's folder outside tmp_path\n"
        "    os.kill(os.getpid(), signal.SIGKILL)\n"
    )  # fmt: skip
    try:  # the run, too, is inside: a timeout or a run that dies before it writes ``holder`` still reaches the cleanup
        done = subprocess.run(
            [sys.executable, "-m", "pytest", "test_killed.py", "-q", "-p", "no:cacheprovider", "-p", "conftest", "--basetemp", "inner"],
            cwd=tmp_path, env={**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, [str(HERE), os.environ.get("PYTHONPATH")]))},
            capture_output=True, text=True, timeout=120,
        )  # fmt: skip
        assert done.returncode == -signal.SIGKILL, done.stdout + done.stderr
        wait_for(
            lambda: not processes_under(tmp_path),
            "the killed run's fake panes, containers and agents to end",
        )
    finally:  # the fakes are what this test is about: never leave them, nor the lab's folder, if they did not end
        for pid, _ in processes_under(tmp_path):
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
        if (tmp_path / "holder").exists():
            shutil.rmtree((tmp_path / "holder").read_text(), ignore_errors=True)


def test_a_pane_started_after_its_worker_has_ended_is_killed_with_all_its_processes(
    tmp_path,
):
    """The worker is gone before the pane's first look (a run killed while the ``tmux`` client still runs, or before the wrapper
    starts): the wrapper must still end its command and the command's own children, which share its process group."""
    worker = subprocess.Popen(["true"])
    worker.wait()
    write_fake(tmp_path, "tmux", "tmux")
    (tmp_path / "main").mkdir()
    try:
        subprocess.run(
            [tmp_path / "tmux", "-S", str(tmp_path / "main" / "tmux.sock"), "new-session", "-d", "-s", "x", "-c", str(tmp_path), "--", "sh", "-c", "sleep 65 & wait"],
            env={**os.environ, "AUTORESEARCH_TEST_WORKER": str(worker.pid)}, check=True, timeout=30,
        )  # fmt: skip
        wait_for(
            lambda: not processes_under(tmp_path),
            "the pane and its processes to end",
            timeout=10,
        )
    finally:
        for pid, _ in processes_under(tmp_path):
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)


def test_only_a_program_named_squashfuse_ll_is_spared_not_one_with_that_word_as_an_argument(request):  # fmt: skip
    # The leak check's own pattern, from this folder's conftest.py as pytest loaded it: ``import conftest`` gives whichever conftest.py was loaded last.
    (conftest,) = [p for p in request.config.pluginmanager.get_plugins() if getattr(p, "__file__", None) and os.path.samefile(p.__file__, os.path.join(os.path.dirname(__file__), "conftest.py"))]  # fmt: skip

    assert conftest.INFRASTRUCTURE.search("squashfuse_ll -o ro /a /b") and conftest.INFRASTRUCTURE.search("/usr/bin/squashfuse_ll /a /b")  # fmt: skip
    for leak in ("sleep 600 /tmp/x/squashfuse_ll z", "python -m autoresearch.lab_manager serve /x/squashfuse_ll y", "squashfuse_ll2 /a"):  # fmt: skip
        assert not conftest.INFRASTRUCTURE.search(leak), leak
