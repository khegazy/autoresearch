"""Staging with a patch, the copy of a hidden run's outputs, and the real ``score`` child on a staged copy (spec Sec. 5.5.7, items 5 and 7).

The scorer container is the fake ``podman-hpc`` of ``scorer_helpers``; git and the child are the real ones.
"""

import json
import os
import subprocess

import pytest
from autoresearch import rread, scoring
from scorer_helpers import EVALUATOR, stored

from helpers import GIT_IDENTITY, REAL_CHILD

ENV = {**os.environ, **GIT_IDENTITY}
PUBLIC_HELPER, PRIVATE_HELPER = "mark = 'public'\n", "mark = 'private'\n"


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, env=ENV).stdout.strip()  # fmt: skip


def repository(path, files):
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    for name, text in files.items():
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_text(text)
    git(path, "add", "-A"), git(path, "commit", "-qm", "c")
    return git(path, "rev-parse", "HEAD")


def patch_text(**files):
    """A unified diff that replaces the one line of each named evaluator file with ``mark = 'patched'``."""
    return "".join(
        f"diff --git a/evaluator/{n} b/evaluator/{n}\n--- a/evaluator/{n}\n+++ b/evaluator/{n}\n@@ -1 +1 @@\n-{old}+mark = 'patched'\n"
        for n, old in files.items()
    )


@pytest.fixture
def repos(tmp_path):
    """A public repository with ``evaluator/{ev.py,helper.py}`` and a private one whose ``evaluator/helper.py`` differs."""
    public, private = tmp_path / "public", tmp_path / "private"
    commit = repository(
        public,
        {
            "evaluator/ev.py": EVALUATOR + "\nmark = 'public'\n",
            "evaluator/helper.py": PUBLIC_HELPER,
        },
    )
    secret = repository(
        private, {"evaluator/helper.py": PRIVATE_HELPER, "cases/secret.txt": "S"}
    )
    patch = tmp_path / "patch.diff"
    patch.write_text(patch_text(**{"helper.py": PUBLIC_HELPER}))
    return public, commit, private, secret, patch


def test_the_order_is_export_then_patch_then_overlay(tmp_path, repos):
    public, commit, private, secret, patch = repos
    plain = scoring.stage_evaluator(public, commit, tmp_path / "plain")
    working = scoring.stage_evaluator(public, commit, tmp_path / "working", None, patch)
    hidden = scoring.stage_evaluator(
        public, commit, tmp_path / "hidden", (private, secret), patch
    )
    assert (
        plain / "evaluator" / "helper.py"
    ).read_text() == PUBLIC_HELPER  # the unpatched copy is never changed
    assert (
        working / "evaluator" / "helper.py"
    ).read_text() == "mark = 'patched'\n"  # a working-case run: the patch as written
    assert (
        (hidden / "evaluator" / "helper.py").read_text() == PRIVATE_HELPER
    )  # the overlay replaces the patched file: that part is undone
    assert not (
        hidden / "cases"
    ).exists()  # only ``evaluator/`` of the private repository is laid over


def test_a_patch_that_does_not_apply_leaves_no_folder_and_raises(tmp_path, repos):
    public, commit, _, _, _ = repos
    bad = tmp_path / "bad.diff"
    bad.write_text(patch_text(**{"helper.py": "something else\n"}))
    with pytest.raises(RuntimeError):
        scoring.stage_evaluator(public, commit, tmp_path / "x", None, bad)
    assert not (tmp_path / "x").exists() and not list(tmp_path.glob("x.tmp.*"))


def kept(box, trial="T-000001"):
    return box.state / "outputs" / trial


def test_a_scored_hidden_run_keeps_its_outputs_and_inputs_whole(lab):
    box = lab
    record = scoring.score_trial(box.trials / "T-000001", box.state / "runs" / "T-000001" / "scores", eval_src=box.root / "eval", evaluator="ev.py", version="v1", lab="testlab", podman_scratch=box.root / "podman", flags=["--network=none"], timeout_s=30, keep_dir=kept(box), keep_room=1 << 20)  # fmt: skip
    assert record["status"] == "ok"
    assert (kept(box) / "out" / "pred.npy").read_bytes() == (
        box.trials / "T-000001" / "out" / "pred.npy"
    ).read_bytes()
    assert json.loads((kept(box) / "inputs.json").read_text()) == json.loads(
        (box.trials / "T-000001" / "inputs.json").read_text()
    )
    assert not list(kept(box).parent.glob("*.tmp"))


@pytest.mark.parametrize("room", [0, 10])
def test_nothing_is_kept_beyond_the_room_and_no_partial_copy_is_left(lab, room):
    box = lab
    scoring.score_trial(box.trials / "T-000001", box.state / "runs" / "T-000001" / "scores", eval_src=box.root / "eval", evaluator="ev.py", version="v1", lab="testlab", podman_scratch=box.root / "podman", flags=["--network=none"], timeout_s=30, keep_dir=kept(box), keep_room=room)  # fmt: skip
    assert stored(box)["status"] == "ok"  # the score does not depend on the copy
    assert not list((box.state / "outputs").glob("*"))


def test_a_failed_scoring_keeps_nothing(lab):
    box = lab
    box.mode("crash")
    scoring.score_trial(box.trials / "T-000001", box.state / "runs" / "T-000001" / "scores", eval_src=box.root / "eval", evaluator="ev.py", version="v1", lab="testlab", podman_scratch=box.root / "podman", flags=["--network=none"], timeout_s=30, attempts=1, keep_dir=kept(box), keep_room=1 << 20)  # fmt: skip
    assert stored(box)["status"] == "failed" and not kept(box).exists()


def test_a_file_changed_after_it_was_scored_is_not_kept(tmp_path):
    folder = tmp_path / "T-000001"
    (folder / "out").mkdir(parents=True)
    (folder / "out" / "a.bin").write_bytes(b"new")
    (folder / "inputs.json").write_text("{}")
    record = {"outputs": {"a.bin": "0" * 64}}
    assert scoring.keep_outputs(folder, record, tmp_path / "kept", 1 << 20) is False
    assert not (tmp_path / "kept").exists() and not list(tmp_path.glob("kept*"))


def test_the_score_child_scores_a_staged_copy_with_the_patch_and_removes_the_copy(
    lab, repos, monkeypatch
):
    """The real child, as for an ``HW-`` run: the saved copy is staged as a trial folder, scored with the patched evaluator and the private overlay, then removed."""
    box = lab
    public, commit, private, secret, patch = repos
    scoring.score_trial(box.trials / "T-000001", box.state / "runs" / "T-000001" / "scores", eval_src=box.root / "eval", evaluator="ev.py", version="v1", lab="testlab", podman_scratch=box.root / "podman", flags=["--network=none"], timeout_s=30, keep_dir=kept(box), keep_room=1 << 20)  # fmt: skip
    stage_to = box.trials / "HW-000001"
    request = {
        "op": "score", "repo": str(public), "commit": commit, "host_path": scoring.HOST_PATH, "private": [str(private), secret], "patch": str(patch), "stage": str(kept(box)),
        "kwargs": {
            "trial_dir": str(stage_to), "scores_dir": str(box.state / "what_if" / "HW-000001" / "T-000001"), "eval_src": str(box.root / "staged" / "hw"),
            "evaluator": "evaluator/ev.py", "version": "hw-version", "case_set": "sel-v1", "refs_src": None, "lab": "testlab",
            "podman_scratch": str(box.root / "podman"), "flags": ["--network=none"], "timeout_s": 30, "attempts": 1,
        },
    }  # fmt: skip
    monkeypatch.setattr(rread, "CHILD", REAL_CHILD)
    child = rread.Child(request, 60)
    child.wait()
    assert child.returncode == 0, child.stderr
    record = json.loads(
        (
            box.state / "what_if" / "HW-000001" / "T-000001" / "hw-version.json"
        ).read_text()
    )
    assert record["status"] == "ok"
    assert not stage_to.exists()  # removed after the scoring
    assert (kept(box) / "out" / "pred.npy").exists()  # the saved copy itself stays
    assert (
        box.root / "staged" / "hw" / "evaluator" / "helper.py"
    ).read_text() == PRIVATE_HELPER
    assert not (
        box.state / "runs" / "T-000001" / "scores" / "hw-version.json"
    ).exists()  # never where a trial's score is read
