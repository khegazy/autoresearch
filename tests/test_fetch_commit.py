"""Tests of gate 3, ``git_fetch.fetch_commit``: the bundle container (a fake that runs the same git command), the tree check and the exact refs published."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from autoresearch.git_fetch import FetchRefused, fetch_commit

from helpers import GIT_IDENTITY

ENV = {**os.environ, **GIT_IDENTITY}
# Runs the container command's git step on the host with the mounts mapped back: /src is the clone, /out the folder given.
FAKE = f"""#!{sys.executable}
import json, os, subprocess, sys
args = sys.argv[1:]
here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, "calls.jsonl"), "a") as log:
    log.write(json.dumps(args) + "\\n")
if args[0] == "rm":
    sys.exit(0)
mode = open(os.path.join(here, "mode")).read().strip()
mounts = {{v.split(":")[1]: v.split(":")[0] for v in (args[i + 1] for i, a in enumerate(args) if a == "-v")}}
command = args[args.index("git"):]
command = [mounts.get(c, c).replace("/out/", mounts["/out"] + "/") for c in command]
if mode == "hang":
    import time; time.sleep(30)
if mode == "nobundle":
    sys.exit(0)
if mode == "symlink":
    os.symlink("/etc/passwd", os.path.join(mounts["/out"], "branch.bundle")); sys.exit(0)
sys.exit(subprocess.run(command).returncode)
"""


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
        env=ENV,
    )
    return done.stdout.strip()


class Fixture:
    """A lab repository on ``main``, its mirror and hidden repository, and an agent's clone of it."""

    def __init__(self, tmp_path: Path) -> None:
        self.lab, self.mirror, self.hidden = (
            tmp_path / "project",
            tmp_path / "mirror.git",
            tmp_path / "project-hidden",
        )
        self.fetch_root, self.clone, self.bin = (
            tmp_path / "fetch",
            tmp_path / "clone",
            tmp_path / "bin",
        )
        self.lab.mkdir()
        git(self.lab, "init", "-q", "-b", "main")
        (self.lab / "evaluate.py").write_text("score = 1\n")
        (self.lab / "model.py").write_text("x = 1\n")
        git(self.lab, "add", ".")
        git(self.lab, "commit", "-qm", "base")
        subprocess.run(
            ["git", "clone", "-q", "--bare", self.lab, self.mirror], check=True, env=ENV
        )
        subprocess.run(
            ["git", "clone", "-q", self.lab, self.hidden], check=True, env=ENV
        )
        subprocess.run(
            ["git", "clone", "-q", self.mirror, self.clone], check=True, env=ENV
        )
        git(self.clone, "checkout", "-qb", "idea/1")
        self.bin.mkdir()
        (self.bin / "podman").write_text(FAKE)
        (self.bin / "podman").chmod(0o755)
        (self.bin / "mode").write_text("run")

    def commit(self, **files: str | None) -> str:
        """Commit files (path with ``/`` as ``__``; ``None`` deletes) on the agent's branch; return the commit."""
        for name, text in files.items():
            path = self.clone / name.replace("__", "/")
            if text is None:
                git(self.clone, "rm", "-q", name.replace("__", "/"))
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
        git(self.clone, "add", "-A")
        git(self.clone, "commit", "-qm", "work", "--allow-empty")
        return git(self.clone, "rev-parse", "HEAD")

    def fetch(self, mode: str = "run", timeout_s: int = 60) -> str:
        (self.bin / "mode").write_text(mode)
        return fetch_commit(
            lab_repo=self.lab, mirror=self.mirror, hidden=self.hidden, fetch_root=self.fetch_root, clone=self.clone,
            agent_id="student1-g1", branch="idea/1", protected=["evaluate.py", "data/*"], main_branch="main",
            podman=str(self.bin / "podman"), podman_env={"PATH": os.environ["PATH"], **GIT_IDENTITY}, image="img",
            flags=["--network=none"], container_args=("--memory=4g",), name="test-fetch-student1-g1", timeout_s=timeout_s,
        )  # fmt: skip

    def calls(self) -> list[list[str]]:
        return [
            json.loads(line)
            for line in (self.bin / "calls.jsonl").read_text().splitlines()
        ]


@pytest.fixture
def fx(tmp_path):
    return Fixture(tmp_path)


def refs(repo: Path) -> str:
    return git(repo, "for-each-ref", "--format=%(refname) %(objectname)")


def test_a_clean_branch_is_bundled_checked_and_published_as_exact_refs_only(fx):
    commit = fx.commit(model="x = 2\n")
    assert fx.fetch() == commit
    assert f"refs/heads/idea/1 {commit}" in refs(
        fx.mirror
    ) and "refs/lab/incoming" not in refs(fx.mirror)
    assert f"refs/lab/incoming/student1-g1 {commit}" in refs(fx.hidden)
    assert "refs/heads/idea/1" not in refs(fx.hidden)
    assert f"refs/lab/incoming/student1-g1 {commit}" in refs(fx.lab)
    assert not (fx.fetch_root / "student1-g1").exists()  # the bundle's folder is gone


def test_the_container_gets_only_the_clone_read_only_and_an_empty_out_folder_with_no_network(
    fx,
):
    fx.commit(model="x = 2\n")
    fx.fetch()
    args = fx.calls()[0]
    assert (
        args[:2] == ["run", "--rm"]
        and "--network=none" in args
        and "--cap-drop=all" in args
        and "--memory=4g" in args
    )
    assert [args[i + 1] for i, a in enumerate(args) if a == "-v"] == [
        f"{fx.clone}:/src:ro",
        f"{fx.fetch_root}/student1-g1:/out",
    ]
    assert args[args.index("git") :][:7] == [
        "git",
        "-C",
        "/src",
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "core.fsmonitor=false",
    ]
    assert ["GIT_CONFIG_NOSYSTEM=1", "GIT_CONFIG_GLOBAL=/dev/null"] == [
        args[i + 1] for i, a in enumerate(args) if a == "-e"
    ][1:]


def test_an_amended_branch_replaces_the_old_one(fx):
    fx.commit(model="x = 2\n")
    fx.fetch()
    git(fx.clone, "reset", "-q", "--hard", "HEAD~1")
    second = fx.commit(model="x = 3\n")
    assert fx.fetch() == second and f"refs/heads/idea/1 {second}" in refs(fx.mirror)


@pytest.mark.parametrize(
    "change",
    [{"evaluate.py": "score = 99\n"}, {"evaluate.py": None}, {"data__case.npy": "x"}],
    ids=["edited", "deleted", "added under a protected glob"],
)
def test_a_changed_protected_file_is_refused_and_nothing_is_published(fx, change):
    fx.commit(**change)
    with pytest.raises(FetchRefused, match="protected") as caught:
        fx.fetch()
    assert caught.value.attack is False
    assert "refs/heads/idea/1" not in refs(
        fx.mirror
    ) and "refs/lab/incoming" not in refs(fx.lab) + refs(fx.hidden)


@pytest.mark.parametrize(
    "name",
    [
        ".claude__settings.json",
        "sub__CLAUDE.md",
        "CLAUDE.local.md",
        ".gitattributes",
        ".lfsconfig",
        ".gitmodules",
        ".mcp.json",
        "a__b__.claude__x",
    ],
)
def test_a_fixed_forbidden_name_at_any_depth_is_a_policy_refusal(fx, name):
    fx.commit(**{name: "x\n"})
    with pytest.raises(FetchRefused) as caught:
        fx.fetch()
    assert caught.value.attack is False and "refs/heads/idea/1" not in refs(fx.mirror)


@pytest.mark.parametrize("name", [".the_lab__preamble.sh", "deep__.the_lab__x"])
def test_a_the_lab_entry_is_an_attack_and_leaves_no_ref(fx, name):
    fx.commit(**{name: "x\n"})
    with pytest.raises(FetchRefused) as caught:
        fx.fetch()
    assert caught.value.attack is True and "refs/lab/incoming" not in refs(fx.lab)


def test_a_forbidden_name_that_is_a_link_is_refused_too(fx):
    (fx.clone / ".mcp.json").symlink_to("/etc/passwd")
    fx.commit()
    with pytest.raises(FetchRefused):
        fx.fetch()


def test_a_branch_that_does_not_exist_is_refused_with_gits_message(fx):
    git(fx.clone, "branch", "-m", "idea/other")
    with pytest.raises(FetchRefused, match="could not bundle"):
        fx.fetch()


def test_a_bundle_that_r_read_refuses_is_an_attack(fx):
    fx.commit(model="x = 2\n")
    with pytest.raises(FetchRefused) as caught:
        fx.fetch("symlink")
    assert caught.value.attack is True and "refs/heads/idea/1" not in refs(fx.mirror)


def test_a_hanging_bundle_step_times_out_and_the_container_is_removed_by_name(fx):
    fx.commit(model="x = 2\n")
    with pytest.raises(FetchRefused, match="longer than 1 s"):
        fx.fetch("hang", timeout_s=1)
    assert ["rm", "--force", "--time=0", "test-fetch-student1-g1"] in fx.calls()


@pytest.mark.parametrize(
    "flags",
    [
        [],
        ["--network=host"],
        ["--network=none", "--privileged"],
        ["--network=none", "-v=/:/host"],
    ],
)
def test_site_flags_that_would_open_the_fetch_container_are_refused_before_it_runs(
    fx, flags
):
    # Review of package 9b: the fetch container's flags come from the site file
    # (containers.scorer_flags), so they are checked like the scorer's and the trials'.
    fx.commit(model="x = 2\n")
    (fx.bin / "mode").write_text("run")
    with pytest.raises(ValueError, match="weakens the wall"):
        fetch_commit(
            lab_repo=fx.lab, mirror=fx.mirror, hidden=fx.hidden, fetch_root=fx.fetch_root, clone=fx.clone,
            agent_id="student1-g1", branch="idea/1", protected=[], main_branch="main",
            podman=str(fx.bin / "podman"), podman_env={"PATH": os.environ["PATH"], **GIT_IDENTITY}, image="img",
            flags=flags, container_args=(), name="test-fetch-student1-g1",
        )  # fmt: skip
    assert not (fx.bin / "calls.jsonl").exists()


def test_a_container_that_leaves_no_bundle_is_a_refusal_not_a_crash(fx):
    fx.commit(model="x = 2\n")
    with pytest.raises(FetchRefused) as caught:
        fx.fetch("nobundle")
    assert caught.value.attack is False and "refs/heads/idea/1" not in refs(fx.mirror)
