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
    working = scoring.stage_evaluator(
        public, commit, tmp_path / "working", None, (patch, "evaluator")
    )
    hidden = scoring.stage_evaluator(
        public, commit, tmp_path / "hidden", (private, secret), (patch, "evaluator")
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


def test_a_folder_of_the_private_repository_is_staged_as_of_its_commit_not_as_it_is_now(
    tmp_path, repos
):
    """The references of a hidden run (D-185): an edit that is not committed does not change what is scored."""
    public, commit, private, secret, _ = repos
    (private / "cases" / "secret.txt").write_text("edited, not committed")
    staged = scoring.stage_evaluator(
        public, commit, tmp_path / "s", (private, secret, "cases")
    )
    assert (staged / "cases" / "secret.txt").read_text() == "S" and (staged / "evaluator" / "helper.py").is_file()  # fmt: skip
    with pytest.raises(RuntimeError):  # a folder that is in no commit is refused
        scoring.stage_evaluator(
            public, commit, tmp_path / "t", (private, secret, "nothing")
        )


def test_a_patch_that_does_not_apply_leaves_no_folder_and_raises(tmp_path, repos):
    public, commit, _, _, _ = repos
    bad = tmp_path / "bad.diff"
    bad.write_text(patch_text(**{"helper.py": "something else\n"}))
    with pytest.raises(RuntimeError):
        scoring.stage_evaluator(
            public, commit, tmp_path / "x", None, (bad, "evaluator")
        )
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
        "op": "score", "repo": str(public), "commit": commit, "host_path": scoring.HOST_PATH, "private": [str(private), secret], "patch": [str(patch), "evaluator"], "stage": str(kept(box)),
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


# ------------------------------------------------------- what a patch may be, and what a patched tree may hold

LINK = "diff --git a/evaluator/link.py b/evaluator/link.py\nnew file mode 120000\n--- /dev/null\n+++ b/evaluator/link.py\n@@ -0,0 +1 @@\n+/etc/passwd\n\\ No newline at end of file\n"  # fmt: skip
NEW = "diff --git a/evaluator/new.py b/evaluator/new.py\nnew file mode 100755\n--- /dev/null\n+++ b/evaluator/new.py\n@@ -0,0 +1 @@\n+x = 1\n"  # fmt: skip


@pytest.mark.parametrize("text, reason", [
    (LINK, "link"),
    (LINK.replace("120000", "100644").replace("/etc/passwd", "x = 1"), None),  # the same file as a regular one is allowed
    (NEW, None),
    ("diff --git a/evaluator/helper.py b/evaluator/helper.py\nold mode 100644\nnew mode 100755\n", "mode"),
    ("diff --git a/evaluator/helper.py b/evaluator/other.py\nsimilarity index 100%\nrename from evaluator/helper.py\nrename to evaluator/other.py\n", "rename"),
    ("diff --git a/evaluator/helper.py b/evaluator/copy.py\nsimilarity index 100%\ncopy from evaluator/helper.py\ncopy to evaluator/copy.py\n", "copy"),
    ("diff --git a/evaluator/b.bin b/evaluator/b.bin\nnew file mode 100644\nBinary files /dev/null and b/evaluator/b.bin differ\n", "binary"),
    ("", "empty"),
    (patch_text(**{"helper.py": PUBLIC_HELPER}).replace("evaluator/helper.py", "evaluator/../helper.py"), "dots"),
])  # fmt: skip
def test_a_patch_is_read_as_git_reads_it_and_only_a_plain_text_edit_passes(
    tmp_path, text, reason
):
    diff = tmp_path / "p.diff"
    diff.write_text(text)
    if reason is None:
        assert scoring.patch_files(diff, tmp_path, "evaluator")
    else:
        with pytest.raises((ValueError, RuntimeError)):
            scoring.patch_files(diff, tmp_path, "evaluator")


def test_the_names_are_those_of_the_file_lines_that_git_reads_not_those_of_the_header(
    tmp_path,
):
    """A header that names the evaluator over file lines that name another file: git changes the other file, so the folder check must refuse it."""
    diff = tmp_path / "p.diff"
    diff.write_text(patch_text(**{"helper.py": PUBLIC_HELPER}).replace("--- a/evaluator/helper.py\n+++ b/evaluator/helper.py", "--- a/feature.py\n+++ b/feature.py"))  # fmt: skip
    assert scoring.patch_files(diff, tmp_path) == ["feature.py"]
    with pytest.raises(ValueError, match="only evaluator"):
        scoring.patch_files(diff, tmp_path, "evaluator")


def test_patch_files_in_a_folder_inside_a_work_tree_still_returns_every_changed_path(
    tmp_path,
):
    """Without the ceiling git would find ``tree`` and skip the paths outside ``tree/stage`` (the folder ``git apply`` runs in)."""
    repository(tmp_path / "tree", {"x": "x\n"})
    (stage := tmp_path / "tree" / "stage").mkdir()
    diff = tmp_path / "p.diff"
    diff.write_text(patch_text(**{"helper.py": PUBLIC_HELPER, "ev.py": "x\n"}))
    assert scoring.patch_files(diff, stage, "evaluator") == [
        "evaluator/helper.py",
        "evaluator/ev.py",
    ]


def test_a_scope_that_is_one_file_allows_that_file_only(tmp_path):
    diff = tmp_path / "p.diff"
    diff.write_text(patch_text(**{"ev.py": "x\n"}))
    assert scoring.patch_files(diff, tmp_path, "evaluator/ev.py") == ["evaluator/ev.py"]
    with pytest.raises(ValueError):
        scoring.patch_files(
            diff, tmp_path, "evaluator/e"
        )  # a name that only starts the same way


def test_git_is_told_to_make_no_links_and_to_skip_every_path_outside_the_scope(
    tmp_path, repos, monkeypatch
):
    public, commit, _, _, patch = repos
    calls = []
    real = scoring.lab_git
    monkeypatch.setattr(
        scoring, "lab_git", lambda repo, *args: calls.append(args) or real(repo, *args)
    )
    scoring.stage_evaluator(
        public, commit, tmp_path / "staged", None, (patch, "evaluator")
    )
    (apply,) = [
        a
        for a in calls
        if "apply" in a and "--numstat" not in a and "--summary" not in a
    ]
    assert apply[:3] == ("-c", "core.symlinks=false", "apply") and {"--include=evaluator", "--include=evaluator/*", "--exclude=*"} <= set(apply)  # fmt: skip


def test_a_staged_tree_with_a_link_in_it_is_refused_and_leaves_no_folder(tmp_path):
    """A link inside the folder passes the archive's ``data`` filter; the walk after the patch refuses it, since the scorer would follow it on the host."""
    public = tmp_path / "public"
    commit = repository(public, {"evaluator/helper.py": PUBLIC_HELPER})
    (public / "evaluator" / "link.py").symlink_to("helper.py")
    git(public, "add", "-A"), git(public, "commit", "-qm", "link")
    commit = git(public, "rev-parse", "HEAD")
    patch = tmp_path / "patch.diff"
    patch.write_text(patch_text(**{"helper.py": PUBLIC_HELPER}))
    with pytest.raises(RuntimeError, match=r"link\.py"):
        scoring.stage_evaluator(
            public, commit, tmp_path / "x", None, (patch, "evaluator")
        )
    assert not (tmp_path / "x").exists() and not list(tmp_path.glob("x.tmp.*"))
    assert scoring.stage_evaluator(
        public, commit, tmp_path / "y"
    ).is_dir()  # an unpatched export is as before


def test_the_evaluator_is_copied_with_its_links_as_links(lab, monkeypatch):
    """``score_trial`` copies ``eval_src`` for the container; a link must be copied as a link and never followed to the host file it names."""
    box = lab
    seen = []
    real = scoring.shutil.copytree
    monkeypatch.setattr(
        scoring.shutil,
        "copytree",
        lambda *a, **k: seen.append((a[0], k.get("symlinks"))) or real(*a, **k),
    )
    (box.root / "host_secret").write_text("S")
    (box.root / "eval" / "link").symlink_to(box.root / "host_secret")
    scoring.score_trial(box.trials / "T-000001", box.state / "runs" / "T-000001" / "scores", eval_src=box.root / "eval", evaluator="ev.py", version="v1", lab="testlab", podman_scratch=box.root / "podman", flags=["--network=none"], timeout_s=30, keep_dir=kept(box), keep_room=1 << 20)  # fmt: skip
    assert (box.root / "eval", True) in seen
