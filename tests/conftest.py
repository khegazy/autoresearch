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
import json
import os
import shutil
import signal
import sys

import autoresearch.rread as rread
import autoresearch.sessions as sessions_module
import pytest

from helpers import FAKES, build_lab


@pytest.fixture(autouse=True)
def fake_rread_child(monkeypatch):
    """Run ``rread``'s children as ``tests/fakes/rread_child.py`` (the real ``files`` operation, a fake ``score``); end every child at the end of the test."""
    monkeypatch.setattr(
        rread,
        "CHILD",
        [sys.executable, "-I", str(FAKES / "rread_child.py"), str(rread.ROOT)],
    )
    started = []

    class Tracked(rread.Child):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            started.append(self)

    monkeypatch.setattr(rread, "Child", Tracked)
    yield
    for child in started:
        child.close()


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
        program = folder / name
        program.write_text(
            f"#!{sys.executable}\n" + (FAKES / f"{source}.py").read_text()
        )
        program.chmod(0o755)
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
