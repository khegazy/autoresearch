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
import copy
import gc
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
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
    LINUX,
    THE_LAB_PYTHON,
    build_lab,
    child_subreaper,
    descendants,
    processes_under,
    reap_orphan_zombies,
    write_fake,
)

# Git runs ``git maintenance run --auto`` detached after a commit, merge or fetch (git-config(1): ``maintenance.auto``,
# ``maintenance.autoDetach``). The detached child is an orphan that this worker, a child subreaper, adopts, and each one
# became a zombie: one per commit, hundreds within one long test. Tests need no maintenance, so it is off for every git
# a test starts that inherits this environment.
os.environ.update(
    GIT_CONFIG_COUNT="1",
    GIT_CONFIG_KEY_0="maintenance.auto",
    GIT_CONFIG_VALUE_0="false",
)

# Not a test's: Python's helpers of this worker, and podman-hpc's mount of a squashed image layer. ``squash_mount.sh``
# (D-218) starts ``squashfuse_ll`` to serve the layer for the life of podman's namespace; the worker adopts it only because
# it is a child subreaper. Killed at the end of a site test file, it left the layer's mount dead ("transport endpoint is
# not connected"), and the later containers of that image on the node failed to start (first site proof run, 29 Dec 2026).
INFRASTRUCTURE = re.compile(
    r"multiprocessing\.(resource_tracker|forkserver)|^(\S*/)?squashfuse_ll "  # the program's own name, not an argument
)


@pytest.fixture(autouse=True)
def no_process_outlives_its_test(request):
    """Fail the test that leaves a process running in its ``tmp_path`` (named in a command line, or the working folder); kill it first.

    ``no_process_outlives_the_tests`` looks only when the worker ends and names no test, and not at all when the worker is
    killed first: a fake ``podman-hpc run`` of ``test_a_pause_drops_the_agents_waiting_to_start`` then lived 1.5 hours (25 Dec 2026).
    It is torn down after the test's other fixtures: ``lab`` is not autouse, and ``fake_rread_child`` (which ends the ``rread`` children) requests this one, so pytest sets this one up first. (Autouse fixtures of one file are set up in alphabetical order, not the order written, so the dependency is what holds the order.)
    """
    yield
    folder = request.node.funcargs.get("tmp_path")
    if folder is None or not LINUX:
        return
    # Normal time: one look (0.06 s, nearly all of it the scan; median of 249 tests on 2 cpus with 4 workers, longest 0.1 s):
    # nothing is left. A process left on purpose is still there after any wait, because nothing ends it. The 3 s only has to
    # cover a killed process that has not finished ending on a slow, shared runner.
    deadline = time.monotonic() + 3
    while (left := processes_under(folder)) and time.monotonic() < deadline:
        time.sleep(0.05)
    for pid, _ in left:
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)
    assert not left, f"{request.node.nodeid} left processes running (now killed):\n" + "\n".join(f"{pid}: {line[:120]}" for pid, line in left)  # fmt: skip


@pytest.fixture(autouse=True)
def collect_garbage_after_each_test():
    """Collect garbage at the end of every test, so that a ``ResourceWarning`` (an unclosed socket; the suite turns warnings into errors) fails the test that leaked, not a later one that happened to run when the collector did."""
    yield
    gc.collect()


@pytest.fixture(autouse=True)
def fake_rread_child(request, monkeypatch, no_process_outlives_its_test):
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
        if LINUX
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

    Adopted orphans that end are reaped after each test (:func:`reap_adopted_zombies`): left as zombies until the worker
    ended, they reached thousands in a full run, and a shared login node's staff asked for them to stop (25 Dec 2026).

    A worker that is killed runs no teardown; the fake tmux panes (a session each) then end by themselves, because they
    watch the pid that this fixture exports in ``AUTORESEARCH_TEST_WORKER``.
    """
    if not LINUX:
        yield
        return
    child_subreaper(True)
    os.environ["AUTORESEARCH_TEST_WORKER"] = str(
        os.getpid()
    )  # the fake tmux panes end when this process does (``tests/fakes/tmux.py``)
    yield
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


DRIVER: dict[
    str, tuple[object, object]
] = {}  # the rehearsal driver's names before a test: (the object, a copy of a dict, list or set)


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item):
    """Before a test's fixtures: note the names of the rehearsal driver not yet seen (:func:`pytest_runtest_teardown`)."""
    names = vars(sys.modules["rehearsal_run"]) if "rehearsal_run" in sys.modules else {}
    DRIVER.update({n: (v, copy.copy(v) if isinstance(v, (dict, list, set)) else None) for n, v in names.items() if n not in DRIVER})  # fmt: skip


@pytest.hookimpl(trylast=True)
def pytest_runtest_teardown(item):
    """After a test's fixtures are undone: fail the test if it left the rehearsal driver (``tests/rehearsal/run.py``, one module per process as ``rehearsal_run``) changed.

    A test's patch of the driver must be undone with the test (the ``monkeypatch`` fixture). A ``pytest.MonkeyPatch()`` made by
    hand was never undone: it left ``list_records`` a fake for every later test of the worker, and the Phase 3 chain then failed
    now and then in CI, whenever xdist ran it after that file (27-29 Dec 2026, D-257). Checked: every name still bound to the
    same object, and the module's dicts, lists and sets unchanged. Two hooks and no fixture, because a fixture would end
    before a ``monkeypatch`` that an autouse fixture set up ahead of it. The changed names are forgotten, so only the test
    that leaked fails.
    """
    names = vars(sys.modules["rehearsal_run"]) if DRIVER else {}
    changed = sorted(n for n, (value, was) in DRIVER.items() if names.get(n) is not value or (was is not None and value != was))  # fmt: skip
    for name in changed:
        del DRIVER[name]
    assert not changed, f"this test left the rehearsal driver changed: {changed}"


@pytest.fixture(autouse=True)
def reap_adopted_zombies():
    """After each test, reap the adopted orphans that have ended (:func:`helpers.reap_orphan_zombies`)."""
    yield
    if LINUX:
        reap_orphan_zombies()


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
