"""Tests of gate 3, ``git_fetch.fetch_commit``: the bundle container (a fake that runs the same git command), the tree check and the exact refs published."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from autoresearch.durable import JsonlLog
from autoresearch.git_fetch import (
    GITHUB_MAIN_REF,
    FetchRefused,
    bundle_branch,
    fetch_commit,
    record_student_commits,
)
from autoresearch.pulls import adopt_main
from autoresearch.submission import ProjectKeys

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
    os.symlink("/etc/passwd", next(c for c in command if c.endswith(".bundle"))); sys.exit(0)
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

    def fetch(
        self, mode: str = "run", timeout_s: int = 60, branch: str = "idea/1"
    ) -> str:
        (self.bin / "mode").write_text(mode)
        made = bundle_branch(
            fetch_root=self.fetch_root, clone=self.clone, agent_id="student1-g1", branch=branch, podman=str(self.bin / "podman"),
            podman_env={"PATH": os.environ["PATH"], **GIT_IDENTITY}, image="img", flags=["--network=none"],
            container_args=("--memory=4g",), name="test-fetch-student1-g1", timeout_s=timeout_s,
        )  # fmt: skip
        return fetch_commit(
            lab_repo=self.lab, mirror=self.mirror, hidden=self.hidden, fetch_root=self.fetch_root, agent_id="student1-g1",
            branch=branch, protected=["evaluate.py", "data/*"], project=ProjectKeys.model_construct(main_branch="main"), bundle=made,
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
    assert f"refs/lab/student/{commit} {commit}" in refs(fx.lab) and "refs/lab/student" not in refs(fx.mirror)  # fmt: skip
    assert (
        list((fx.fetch_root / "student1-g1").glob("*.bundle")) == []
    )  # the bundle is gone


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
    first = fx.commit(model="x = 2\n")
    fx.fetch()
    git(fx.clone, "reset", "-q", "--hard", "HEAD~1")
    second = fx.commit(model="x = 3\n")
    assert fx.fetch() == second and f"refs/heads/idea/1 {second}" in refs(fx.mirror)
    assert f"refs/lab/student/{first} {first}" in refs(
        fx.lab
    )  # the record keeps the replaced commit (D-179)


def test_a_reviewers_branch_tip_is_recorded_like_a_students(fx):
    """A reviewer's ``submit_checker_trial(branch_tip=True)`` fetches through the same ``fetch_commit``, with its ``review/<RV id>`` branch."""
    git(fx.clone, "branch", "review/RV-001")
    git(fx.clone, "checkout", "-q", "review/RV-001")
    tip = fx.commit(**{"tests__test_new.py": "def test_new():\n    assert True\n"})
    assert fx.fetch(branch="review/RV-001") == tip
    assert f"refs/lab/student/{tip} {tip}" in refs(fx.lab)


def test_a_fetch_records_the_head_and_every_ancestor_that_main_lacks_and_no_commit_main_holds(
    fx,
):
    """Interior commits of a submitted branch are the student's too (D-179): a head with two student commits below it gives three refs, none for ``main``'s commit."""
    held = git(fx.lab, "rev-parse", "main")
    commits = [fx.commit(model=f"x = {i}\n") for i in (1, 2, 3)]
    assert fx.fetch() == commits[-1]
    assert {
        r.split("/")[-1] for r in refs(fx.lab).split() if "refs/lab/student/" in r
    } == set(commits)
    assert f"refs/lab/student/{held}" not in refs(fx.lab)


def test_a_student_who_merged_a_main_the_clone_lacks_gets_no_ref_on_the_owners_commits(
    fx, tmp_path
):
    """``adopt_main`` publishes the new ``main`` to the mirror before it moves the clone's; a failed last step leaves the mirror ahead (D-179). A student who merges it and submits gets refs on their own work only, and the next ``adopt_main`` succeeds."""
    git(fx.lab, "checkout", "-q", "-b", "owner")
    (fx.lab / "owner.py").write_text("y = 1\n")
    git(fx.lab, "add", ".")
    git(fx.lab, "commit", "-qm", "owner work")
    owner = git(fx.lab, "rev-parse", "HEAD")
    git(fx.lab, "checkout", "-q", "main")
    git(fx.lab, "update-ref", GITHUB_MAIN_REF, owner)  # fetched from GitHub
    git(
        fx.lab, "push", "-q", str(fx.mirror), f"{owner}:refs/heads/main"
    )  # the first step of ``adopt_main``
    git(fx.clone, "pull", "-q", "--ff-only", "origin", "main")  # the student merges it
    mine = fx.commit(model="x = 2\n")
    assert fx.fetch() == mine
    assert f"refs/lab/student/{mine}" in refs(fx.lab) and f"refs/lab/student/{owner}" not in refs(fx.lab)  # fmt: skip
    project = ProjectKeys.model_construct(main_branch="main")
    assert adopt_main(tmp_path, project, owner, JsonlLog(tmp_path / "events.jsonl")) and git(fx.lab, "rev-parse", "main") == owner  # fmt: skip


def test_the_record_of_student_commits_is_idempotent_skips_a_missing_commit_and_writes_one_ref_each(
    fx,
):
    tip = fx.commit(model="x = 2\n")
    git(fx.lab, "fetch", "-q", str(fx.clone), "idea/1")
    for _ in range(2):  # the second call changes nothing
        record_student_commits(fx.lab, [tip, tip, "e" * 40, "HEAD", tip.upper(), "refs/heads/main", tip[:12]], "refs/heads/main")  # only a full lower-case id  # fmt: skip
    assert refs(fx.lab).count("refs/lab/student/") == 1 and f"refs/lab/student/{tip} {tip}" in refs(fx.lab)  # fmt: skip
    record_student_commits(fx.lab, [], "refs/heads/main")


def test_a_commit_that_the_labs_main_holds_gets_no_ref_and_one_it_lacks_does(fx):
    """A student who submits at ``main``'s own commit, or a pre-guard fast-forward of ``main``, must not give an owner commit a student ref (D-179)."""
    held, tip = git(fx.lab, "rev-parse", "main"), fx.commit(model="x = 2\n")
    git(fx.lab, "fetch", "-q", str(fx.clone), "idea/1")
    record_student_commits(fx.lab, [held, tip], "refs/heads/main")
    assert f"refs/lab/student/{tip} {tip}" in refs(fx.lab) and f"refs/lab/student/{held}" not in refs(fx.lab)  # fmt: skip
    git(
        fx.lab, "update-ref", "refs/heads/main", tip
    )  # main moves to it later: the ref stays, and nothing new is written for it
    record_student_commits(fx.lab, [held, tip], "refs/heads/main")
    assert refs(fx.lab).count("refs/lab/student/") == 1


@pytest.mark.parametrize(
    "change",
    [{"evaluate.py": "score = 99\n"}, {"evaluate.py": None}, {"data__case.npy": "x"}],
    ids=["edited", "deleted", "added under a protected glob"],
)
def test_a_changed_protected_file_is_refused_and_nothing_is_published(fx, change):
    refused = fx.commit(**change)
    with pytest.raises(
        FetchRefused, match=r"protected.*merge main into your branch"
    ) as caught:
        fx.fetch()
    assert caught.value.attack is False
    assert f"refs/lab/student/{refused} {refused}" in refs(
        fx.lab
    )  # a refused commit is a student's too (D-179)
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
    [removed] = [c for c in fx.calls() if c[0] == "rm"]
    run = fx.calls()[0]
    assert (
        removed[:3] == ["rm", "--force", "--time=0"]
        and removed[3] == run[run.index("--name") + 1]
    )
    assert removed[3].startswith("test-fetch-student1-g1-")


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
        bundle_branch(
            fetch_root=fx.fetch_root, clone=fx.clone, agent_id="student1-g1", branch="idea/1", podman=str(fx.bin / "podman"),
            podman_env={"PATH": os.environ["PATH"], **GIT_IDENTITY}, image="img", flags=flags, container_args=(),
            name="test-fetch-student1-g1",
        )  # fmt: skip
    assert not (fx.bin / "calls.jsonl").exists()


def test_a_container_that_leaves_no_bundle_is_a_refusal_not_a_crash(fx):
    fx.commit(model="x = 2\n")
    with pytest.raises(FetchRefused) as caught:
        fx.fetch("nobundle")
    assert caught.value.attack is False and "refs/heads/idea/1" not in refs(fx.mirror)


def test_two_fetches_of_one_agent_do_not_share_a_bundle_or_a_container_name_and_a_stale_bundle_is_removed(
    fx,
):
    fx.commit(model="x = 2\n")
    (fx.bin / "mode").write_text("run")
    out = fx.fetch_root / "student1-g1"
    out.mkdir(parents=True)
    stale, young = out / "old.bundle", out / "young.bundle"
    stale.write_text("x")
    young.write_text("x")
    os.utime(stale, (time.time() - 7200,) * 2)
    kwargs = dict(
        fetch_root=fx.fetch_root, clone=fx.clone, agent_id="student1-g1", branch="idea/1", podman=str(fx.bin / "podman"),
        podman_env={"PATH": os.environ["PATH"], **GIT_IDENTITY}, image="img", flags=["--network=none"], container_args=(),
        name="test-fetch-student1-g1",
    )  # fmt: skip
    first, second = bundle_branch(**kwargs), bundle_branch(**kwargs)
    names = [c[c.index("--name") + 1] for c in fx.calls()]
    assert (
        first != second and first.exists() and second.exists() and len(set(names)) == 2
    )
    assert (
        not stale.exists() and young.exists()
    )  # only a bundle over an hour old is stale


@pytest.mark.parametrize("name", ["main", "release/1.0", "idea-1"])
def test_a_branch_name_git_accepts_is_a_main_branch(name):
    project = {
        "case_set": "c",
        "working_evaluator": {"path": "e.py", "commit": "a" * 40},
    }
    assert ProjectKeys.model_validate({**project, "main_branch": name}).main_ref == f"refs/heads/{name}"  # fmt: skip


@pytest.mark.parametrize(
    "name",
    ["", "-x", "a..b", "a b", "main\n--not", "refs/heads/x.lock", "a~1", "@{-1}"],
)
def test_a_name_git_refuses_is_not_a_main_branch(name):
    project = {
        "case_set": "c",
        "working_evaluator": {"path": "e.py", "commit": "a" * 40},
    }
    with pytest.raises(ValueError, match="valid git branch name"):
        ProjectKeys.model_validate({**project, "main_branch": name})


def test_a_missing_git_is_a_refusal_of_the_branch_name_not_a_crash(monkeypatch):
    def no_git(*args, **kwargs):
        raise FileNotFoundError("git")

    monkeypatch.setattr(subprocess, "run", no_git)
    with pytest.raises(ValueError, match="could not be checked"):
        ProjectKeys.model_validate({"main_branch": "main", "case_set": "c", "working_evaluator": {"path": "e.py", "commit": "a" * 40}})  # fmt: skip
