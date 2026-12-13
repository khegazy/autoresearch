"""``scripts/install_the_lab_api.sh`` refuses a clone that is not exactly the pin plus the patches.

Each test copies the installed, patched clone (found from ``the_lab.__file__``), changes
one thing and runs the script on the copy. The script must stop before it installs
anything; a control first shows that the copy itself carries exactly the patch series.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

the_lab = pytest.importorskip("the_lab")

pytestmark = pytest.mark.the_lab_api

REPO = Path(__file__).resolve().parents[2]
PIN = "3641d237d4d223b6bd0d7f5c1f3a0a73d8e59ceb"
URL = "https://github.com/LambdaLabsML/the_lab.api.git"
GIT_ENV = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def git(repo: Path, *args: str, stdin: str | None = None) -> str:
    return subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@localhost",
            *args,
        ],
        input=stdin,
        capture_output=True,
        text=True,
        check=True,
        env=GIT_ENV,
    ).stdout


def patch_ids(texts: list[str]) -> list[str]:
    return [
        subprocess.run(
            ["git", "patch-id", "--stable"],
            input=t,
            capture_output=True,
            text=True,
            check=True,
            env=GIT_ENV,
        ).stdout.split()[0]
        for t in texts
    ]


@pytest.fixture
def copy(tmp_path) -> Path:
    """A copy of the installed clone at its HEAD, with GitHub as origin, as the script expects."""
    source = Path(the_lab.__file__).resolve().parents[1]
    target = tmp_path / "clone"
    subprocess.run(
        ["git", "clone", "-q", str(source), str(target)], check=True, env=GIT_ENV
    )
    git(target, "checkout", "-q", "--detach", git(source, "rev-parse", "HEAD").strip())
    git(target, "remote", "set-url", "origin", URL)
    # Control: the copy is the pin plus exactly the vendored series, so a refusal below
    # is caused by the one change each test makes.
    commits = git(target, "rev-list", "--reverse", f"{PIN}..HEAD").split()
    patches = sorted((REPO / "vendor" / "the_lab_api" / "patches").glob("*.patch"))
    assert patch_ids([git(target, "show", c) for c in commits]) == patch_ids(
        [p.read_text() for p in patches]
    ), (
        "the installed clone does not carry the vendored patches; rerun the install script"
    )
    return target


def run_install(clone: Path, tmp_path: Path) -> subprocess.CompletedProcess:
    # A scratch root of its own, so that nothing could touch the real environment.
    env = {**os.environ, "AUTORESEARCH_SCRATCH": str(tmp_path / "scratch")}
    return subprocess.run(
        [
            str(REPO / "scripts" / "install_the_lab_api.sh"),
            "--no-dashboard",
            str(clone),
        ],
        capture_output=True,
        text=True,
        env=env,
        check=False,
        timeout=120,
    )


def test_an_empty_commit_on_top_of_the_series_is_refused(copy, tmp_path):
    """An empty commit has no patch id, so it once slipped through the comparison."""
    git(copy, "commit", "-q", "--allow-empty", "-m", "extra")
    done = run_install(copy, tmp_path)
    assert done.returncode != 0
    assert "plus exactly the patches" in done.stderr


def test_a_merge_commit_on_top_of_the_series_is_refused(copy, tmp_path):
    head = git(copy, "rev-parse", "HEAD").strip()
    side = git(
        copy, "commit-tree", f"{head}^{{tree}}", "-p", head, "-m", "side"
    ).strip()
    git(copy, "merge", "-q", "--no-ff", "-m", "merge", side)
    done = run_install(copy, tmp_path)
    assert done.returncode != 0
    assert "plus exactly the patches" in done.stderr


def test_an_untracked_module_in_the_clone_is_refused(copy, tmp_path):
    (copy / "the_lab" / "stray.py").write_text("print('not reviewed')\n")
    done = run_install(copy, tmp_path)
    assert done.returncode != 0
    assert "untracked" in done.stderr
