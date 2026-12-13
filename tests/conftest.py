"""Fixtures shared by the scorer tests.

Every test run loads this file, including ``tests/the_lab_api`` under the_lab.api's own
Python, which cannot import ``autoresearch``; so it imports only the standard library and
pytest at the top, and the scorer's modules inside the fixture.
"""

import json
from types import SimpleNamespace

import pytest


@pytest.fixture
def lab(tmp_path, monkeypatch):
    """A trials folder with trial ``T-000001`` (a small prediction), a state folder, the fake podman."""
    from autoresearch import scoring

    from scorer_helpers import EVALUATOR, FAKE_PODMAN, make_trial

    bin_dir, log = tmp_path / "bin", tmp_path / "log"
    for name in ("bin", "log", "trials", "state", "eval", "podman"):
        (tmp_path / name).mkdir()
    (tmp_path / "eval" / "ev.py").write_text(EVALUATOR)
    (bin_dir / "podman-hpc").write_text(FAKE_PODMAN.replace("@LOG@", str(log)))
    (bin_dir / "podman-hpc").chmod(0o755)
    (log / "modes").write_text("ok")
    monkeypatch.setattr(scoring, "HOST_PATH", str(bin_dir))
    box = SimpleNamespace(
        root=tmp_path, trials=tmp_path / "trials", state=tmp_path / "state", log=log
    )
    box.mode = lambda *modes: (log / "modes").write_text(" ".join(modes))
    box.calls = lambda: [
        json.loads(p.read_text()) for p in sorted(log.glob("call_*.json"))
    ]
    make_trial(box)
    return box
