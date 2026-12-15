"""Tests of ``rread``'s ``score`` operation (the scorer as a killable child) and of ``scoring.stage_evaluator``.

The scorer container is the fake ``podman-hpc`` of ``scorer_helpers`` (``lab`` fixture); the
child is the lab's own, so the request, the staging and the record are the real ones.
"""

import contextlib
import os
import subprocess

import pytest
from autoresearch import rread, scoring
from scorer_helpers import EVALUATOR, FLAGS, stored

from helpers import GIT_IDENTITY, REAL_CHILD

ENV = {**os.environ, **GIT_IDENTITY}


def git(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env=ENV,
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    """A git repository holding the evaluator ``ev.py``; returns ``(path, commit)``."""
    path = tmp_path / "project"
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    (path / "ev.py").write_text(EVALUATOR)
    (path / "other.txt").write_text("x")
    git(path, "add", ".")
    git(path, "commit", "-qm", "evaluator")
    return path, git(path, "rev-parse", "HEAD")


def request_for(box, repo, commit, **changes):
    kwargs = {
        "trial_dir": str(box.trials / "T-000001"), "scores_dir": str(box.state / "runs" / "T-000001" / "scores"),
        "eval_src": str(box.root / "staged" / commit), "evaluator": "ev.py", "version": commit, "case_set": "sel-v1",
        "refs_src": None, "lab": "testlab", "podman_scratch": str(box.root / "podman"), "flags": FLAGS, "timeout_s": 30, "attempts": 2,
        **changes,
    }  # fmt: skip
    return {
        "op": "score",
        "kwargs": kwargs,
        "repo": str(repo),
        "commit": commit,
        "host_path": scoring.HOST_PATH,
    }


def test_stage_evaluator_exports_the_commit_once_and_whole(tmp_path, repo):
    path, commit = repo
    dest = tmp_path / "evaluator" / commit
    assert scoring.stage_evaluator(path, commit, dest) == dest
    assert (dest / "ev.py").read_text() == EVALUATOR and (dest / "other.txt").exists()
    (path / "ev.py").write_text("changed")
    git(path, "commit", "-qam", "later")
    (dest / "marker").write_text("m")
    scoring.stage_evaluator(path, commit, dest)  # an existing folder is left alone
    assert (dest / "marker").exists() and (dest / "ev.py").read_text() == EVALUATOR
    assert [p.name for p in dest.parent.iterdir()] == [
        commit
    ]  # no partial folder or archive is left behind


def test_stage_evaluator_removes_what_a_killed_child_left_of_this_commit_only(
    tmp_path, repo
):
    path, commit = repo
    dest = tmp_path / "evaluator" / commit
    other = (
        tmp_path / "evaluator" / ("b" * 40 + ".tmp.7")
    )  # another commit's partial folder is not touched
    stale = [dest.with_name(f"{commit}.tmp.12345"), dest.with_name(f"{commit}.tmp.tar")]
    other.mkdir(parents=True)
    stale[0].mkdir()
    (stale[0] / "half.py").write_text("x")
    stale[1].write_text("half an archive")
    scoring.stage_evaluator(path, commit, dest)
    assert sorted(p.name for p in dest.parent.iterdir()) == sorted([commit, other.name])


@pytest.mark.parametrize(
    "commit", ["main", "abc", "g" * 40, "A" * 40, "a" * 41, "../" + "a" * 37]
)
def test_stage_evaluator_takes_only_a_full_lowercase_hash(tmp_path, repo, commit):
    with pytest.raises(ValueError, match="full commit hash"):
        scoring.stage_evaluator(repo[0], commit, tmp_path / "x")
    assert not (tmp_path / "x").exists()


def test_stage_evaluator_leaves_no_folder_when_git_cannot_archive(tmp_path, repo):
    with pytest.raises(RuntimeError, match="git archive failed"):
        scoring.stage_evaluator(repo[0], "0" * 40, tmp_path / "evaluator" / "x")
    assert not (tmp_path / "evaluator" / "x").exists()


def test_the_score_child_stages_the_evaluator_scores_and_writes_the_record(
    lab, repo, monkeypatch
):
    path, commit = repo
    monkeypatch.setattr(rread, "CHILD", REAL_CHILD)
    child = rread.Child(request_for(lab, path, commit), 60)
    child.wait()
    assert child.returncode == 0, child.stderr
    record = stored(lab, version=commit)
    assert (
        record["status"] == "ok"
        and record["evaluator_version"] == commit
        and record["case_set"] == "sel-v1"
    )
    assert (lab.root / "staged" / commit / "ev.py").exists()


def test_the_score_child_finds_the_podman_of_the_parent_not_one_of_its_own_environment(
    lab, repo, monkeypatch
):
    path, commit = repo
    monkeypatch.setattr(rread, "CHILD", REAL_CHILD)
    request = request_for(lab, path, commit)
    assert (
        request["host_path"] == scoring.HOST_PATH != os.environ["PATH"]
    )  # the fake podman is on the test's HOST_PATH only
    child = rread.Child(request, 60)
    child.wait()
    assert child.returncode == 0 and len(lab.calls()) >= 1


def test_a_scorer_that_always_crashes_is_a_failed_record_not_a_child_crash(
    lab, repo, monkeypatch
):
    path, commit = repo
    lab.mode("crash")
    monkeypatch.setattr(rread, "CHILD", REAL_CHILD)
    child = rread.Child(request_for(lab, path, commit), 60)
    child.wait()
    assert child.returncode == 0 and stored(lab, version=commit)["status"] == "failed"


def test_a_child_whose_container_hangs_is_killed_at_its_deadline_and_writes_no_record(
    lab, repo, monkeypatch
):
    path, commit = repo
    lab.mode("hang")
    monkeypatch.setattr(rread, "CHILD", REAL_CHILD)
    child = rread.Child(
        request_for(lab, path, commit, timeout_s=30), 3
    )  # the child's own deadline is shorter than the scorer's
    child.wait()
    child.close()
    assert child.timed_out
    assert not (lab.state / "runs" / "T-000001" / "scores" / f"{commit}.json").exists()
    for pid_file in lab.log.glob(
        "pid"
    ):  # the fake "container" lives in a session of its own, as podman's does: end it
        with contextlib.suppress(ProcessLookupError):
            os.kill(int(pid_file.read_text()), 9)
