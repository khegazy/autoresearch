"""Fixtures for the session tests: fake ``tmux``, ``podman-hpc``, ``claude`` and the_lab.api.

The fakes are the programs in ``tests/fakes/``, written with the test interpreter's shebang
into a ``bin`` folder that goes first on ``PATH``. ``lab`` builds a whole lab instance in a
temporary folder: private repository with ``lab.yaml``, state, scratch, mirror, role files,
a mode-600 token file holding a dummy token, a sockets folder (short path, because a Unix
socket path may be at most 107 bytes), and a ``Sessions`` object whose the_lab.api is an
in-process fake. Everything it started is killed at the end of the test.
"""

from __future__ import annotations

import contextlib
import gc
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import weakref
from pathlib import Path

import autoresearch.rread as rread
import autoresearch.scoring as scoring
import autoresearch.sessions as sessions_module
import httpx
import pytest
from autoresearch.lab_manager import start_server

from helpers import (
    ADMIN,
    FAKES,
    GIT_IDENTITY,
    SUBREAPER,
    THE_LAB_PYTHON,
    build_lab,
    child_subreaper,
    descendants,
)

INFRASTRUCTURE = re.compile(
    r"multiprocessing\.(resource_tracker|forkserver)"
)  # Python's helpers of this worker, not a test's


@pytest.fixture(autouse=True)
def collect_garbage_after_each_test():
    """Collect garbage at the end of every test, so that a ``ResourceWarning`` (an unclosed socket; the suite turns warnings into errors) fails the test that leaked, not a later one that happened to run when the collector did."""
    yield
    gc.collect()


@pytest.fixture(autouse=True)
def fake_rread_child(request, monkeypatch):
    """Run ``rread``'s children as ``tests/fakes/rread_child.py`` (the real ``files`` operation, a fake ``score``); end every child at the end of the test. Not in a test marked ``site``, which runs the real child."""
    started = []
    if not request.node.get_closest_marker("site"):
        monkeypatch.setattr(
            rread,
            "CHILD",
            [sys.executable, "-I", str(FAKES / "rread_child.py"), str(rread.ROOT)],
        )

        class Tracked(rread.Child):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                started.append(self)

        monkeypatch.setattr(rread, "Child", Tracked)
    yield
    for child in started:
        child.close()


def pytest_report_header():
    """Say at the top of the run when the leftover-process check cannot run (the run is not on Linux)."""
    return (
        None
        if SUBREAPER
        else "no leftover-process check: it needs Linux (prctl PR_SET_CHILD_SUBREAPER and /proc)"
    )


@pytest.fixture(scope="session", autouse=True)
def no_process_outlives_the_tests():
    """Fail the run (this worker's, under xdist) if a process that a test started is still alive at the end; kill it first.

    The worker becomes a child subreaper (``prctl(PR_SET_CHILD_SUBREAPER)``, Linux; ``man 2 prctl``), so every process
    a test started, however deeply and however its command line reads (``/tmp/ar-t*`` sockets only, an ``rread`` child),
    is a descendant of the worker even after its parent ended; ``descendants`` lists them at the end. The ``lab`` fixture
    ends its own fakes after each test, so what is left here is a test's helper that nothing ended. Python's own helper
    processes of this worker (``INFRASTRUCTURE``) are not a test's, and only a process found here is killed.

    Adopted orphans that end stay zombies until their (now) parent waits, and a test that polls ``os.kill(pid, 0)`` or a
    fake's ``alive`` would see them as alive: a thread of this fixture waits for them every 10 ms. A zombie that is a
    ``subprocess.Popen`` child of this worker is left to its ``Popen``: its return code is the owner's to read, and a test
    may keep it a zombie on purpose.
    """
    if not SUBREAPER:
        yield
        return
    child_subreaper(True)
    popens: weakref.WeakValueDictionary[int, subprocess.Popen] = (
        weakref.WeakValueDictionary()
    )
    popen_init, stop = subprocess.Popen.__init__, threading.Event()

    def tracked_init(self, *args, **kwargs):
        popen_init(self, *args, **kwargs)
        popens[self.pid] = self

    def reap():
        while not stop.wait(0.01):
            with contextlib.suppress(ChildProcessError):  # no child at all
                if zombie := os.waitid(
                    os.P_ALL, 0, os.WEXITED | os.WNOHANG | os.WNOWAIT
                ):
                    popen = popens.get(zombie.si_pid)
                    if (
                        popen is None or popen.returncode is not None
                    ):  # not a ``Popen`` child (or its pid is reused)
                        os.waitpid(zombie.si_pid, os.WNOHANG)

    reaper = threading.Thread(target=reap, daemon=True)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(subprocess.Popen, "__init__", tracked_init)
        reaper.start()
        yield
    stop.set()
    reaper.join()
    left: dict[int, str] = {}
    for _ in range(3):  # a killed process's own children are adopted too: look again
        found = {pid: line for pid, (state, line) in descendants().items() if state != "Z" and not INFRASTRUCTURE.search(line)}  # fmt: skip
        if not found:
            break
        left |= found
        for pid in found:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
        time.sleep(0.1)
    assert not left, "tests left processes running (now killed):\n" + "\n".join(f"{pid}: {line[:120]}" for pid, line in left.items())  # fmt: skip


def write_fake(folder: Path, name: str, source: str) -> None:
    """Write ``tests/fakes/<source>.py`` as the program ``folder/name``, with the test interpreter's shebang."""
    program = folder / name
    program.write_text(f"#!{sys.executable}\n" + (FAKES / f"{source}.py").read_text())
    program.chmod(0o755)


@pytest.fixture(autouse=True)
def fake_host_podman(request, tmp_path_factory, monkeypatch):
    """Put the fake ``podman-hpc`` on the cleaned ``PATH`` that the lab's own ``podman-hpc`` calls use (``scoring.HOST_PATH``), so that no test other than a ``site`` test runs the host's real one (it fails on a compute node, where ``USER`` is not set). A test that sets ``HOST_PATH`` itself overrides this."""
    if request.node.get_closest_marker("site"):
        return
    folder = tmp_path_factory.getbasetemp() / "host_bin"
    if not folder.exists():  # one per worker
        folder.mkdir()
        write_fake(folder, "podman-hpc", "podman_hpc")
    monkeypatch.setattr(scoring, "HOST_PATH", f"{folder}:/usr/bin:/bin")
    # The processes that a test starts (``serve`` in a tmux pane, ``serve_driver.py``) get the same value from ``tests/host_podman/sitecustomize.py``.
    monkeypatch.setenv("AUTORESEARCH_TEST_HOST_PATH", scoring.HOST_PATH)
    monkeypatch.setenv(
        "PYTHONPATH",
        os.pathsep.join(
            filter(
                None, [str(FAKES.parent / "host_podman"), os.environ.get("PYTHONPATH")]
            )
        ),
    )


@pytest.fixture
def fakebin(tmp_path, monkeypatch):
    """Put the fake tmux, podman-hpc, claude and the_lab Python first on ``PATH``; return their folder."""
    folder = tmp_path / "bin"
    folder.mkdir()
    for name, source in (
        ("tmux", "tmux"),
        ("podman-hpc", "podman_hpc"),
        ("claude", "claude"),
        ("the_lab_python", "the_lab_python"),
    ):
        write_fake(folder, name, source)
    monkeypatch.setenv("PATH", f"{folder}:{os.environ['PATH']}")
    return folder


@pytest.fixture
def lab(tmp_path, fakebin, monkeypatch):
    """A complete lab instance (see :class:`Lab`) with every fake process killed at the end."""
    for name, value in (
        ("START_POLL_S", 0.02),
        ("TERM_SECONDS", 2),
        ("ADMISSION_POLL_S", 0.05),
    ):
        monkeypatch.setattr(sessions_module, name, value)  # the fakes are fast
    built = build_lab(tmp_path, fakebin)
    holder = built.holder
    yield built
    for folder in holder.glob(
        "*/fake_tmux"
    ):  # panes outlive the lab manager, like the real tmux server's
        for file in folder.glob("*.json"):
            info = json.loads(file.read_text())
            for pid in (info.get("child"), info.get("pid")):
                with contextlib.suppress(ProcessLookupError, TypeError):
                    os.kill(pid, signal.SIGKILL)
    for name in built.containers():
        with contextlib.suppress(ProcessLookupError):
            os.kill(built.container(name)["pid"], signal.SIGKILL)
    for pid in built.processes():
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)
    shutil.rmtree(holder, ignore_errors=True)


@pytest.fixture
def api(lab):
    """The real, patched the_lab.api on ``<sockets>/thelab.sock`` for a fresh repository, and an admin client of it (skipped without the pinned install)."""
    if not THE_LAB_PYTHON.exists():
        pytest.skip("needs the patched the_lab.api (scripts/install_the_lab_api.sh)")
    repo = lab.root / "server_repo"
    repo.mkdir()
    for args in (
        ["init", "-q", "-b", "main"],
        ["commit", "-q", "--allow-empty", "-m", "initial"],
    ):
        subprocess.run(
            ["git", "-C", repo, *args], check=True, env={**os.environ, **GIT_IDENTITY}
        )
    home = Path(tempfile.mkdtemp(prefix="ar-h"))
    server = start_server(
        "thelab", THE_LAB_PYTHON, repo, lab.sockets, home, ADMIN, "10/300"
    )
    client = httpx.Client(transport=httpx.HTTPTransport(uds=str(lab.sockets / "thelab.sock")), base_url="http://thelab", auth=ADMIN, timeout=60)  # fmt: skip
    yield client
    client.close()
    server.terminate()
    server.wait(30)
    shutil.rmtree(home, ignore_errors=True)
