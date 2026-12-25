"""The owner's ``main`` is covered, a clean merge of it is covered, and a reviewer judges only the author's change (D-179). Research-grade.

The rig is ``test_review.rv``: real git repositories. In it ``main`` of the lab's clone stays at the problem's baseline commit and the
student's commits are on ``idea/1``. ``on_main`` makes the owner's commits and ``merge_main`` the student's merge of ``main`` (what the lab's
refusal of a changed protected file tells the student to do).
"""

from __future__ import annotations

import subprocess

import pytest
from autoresearch.records import Approach

from test_checkers import git, make_rig  # noqa: F401  (``make_rig`` is a fixture)
from test_review import rv  # noqa: F401  (``rv`` is a fixture)
from test_review_early import cover

START = {"kind": "request", "requested_by": "lab_manager", "purpose": "p"}


def approach(rv):  # noqa: F811
    return rv.sub.find(Approach, "A-001")[0]


def status(rv, sha, start=None):  # noqa: F811
    return rv.checkers.review_of(approach(rv), [sha], start)[2]


def commit_file(rv, name, text, message):  # noqa: F811
    """Commit ``name`` on the checked-out branch of the lab's clone; return the commit."""
    (rv.project / name).write_text(text)
    git(rv.project, "add", "-A"), git(rv.project, "commit", "-qm", message)
    return git(rv.project, "rev-parse", "HEAD")


def on_main(rv, name, text):  # noqa: F811
    """The owner commits ``name`` to ``main``; the student's branch stays checked out."""
    git(rv.project, "checkout", "-q", "main")
    sha = commit_file(rv, name, text, f"owner {name}")
    git(rv.project, "checkout", "-q", "idea/1")
    return sha


def merge_main(rv, edit=None):  # noqa: F811
    """The student merges ``main`` into the branch and publishes it; ``edit`` (``{file: text}``) is written into the merge first, a hand edit.

    A merge that conflicts is resolved by ``edit`` too (it must name every conflicting file).
    """
    subprocess.run(
        ["git", "-C", rv.project, "merge", "-q", "--no-ff", "--no-commit", "main"],
        capture_output=True,
    )
    for name, text in (edit or {}).items():
        (rv.project / name).write_text(text)
    git(rv.project, "add", "-A"), git(rv.project, "commit", "-qm", "merge main")
    sha = git(rv.project, "rev-parse", "HEAD")
    git(rv.project, "push", "-qf", rv.mirror, f"{sha}:refs/heads/idea/1")
    return sha


def test_a_commit_of_main_is_covered_as_the_owners_own_code(rv):  # noqa: F811
    m1 = on_main(rv, "owner.py", "x = 1\n")
    assert (
        status(rv, m1) == "covered"
        and rv.checkers.coverage(approach(rv)).covered[m1] is None
    )
    assert not rv.pending()


def test_a_clean_merge_of_main_into_a_covered_head_is_covered_without_a_review(rv):  # noqa: F811
    cover(rv, rv.head)
    on_main(rv, "owner.py", "x = 1\n")
    assert status(rv, merge_main(rv)) == "covered" and not rv.pending()


def test_a_merge_with_a_hand_edit_is_not_covered(rv):  # noqa: F811
    cover(rv, rv.head)
    on_main(rv, "owner.py", "x = 1\n")
    assert status(rv, merge_main(rv, {"extra.py": "z = 1\n"})) == "uncovered"


def test_a_merge_with_a_conflict_is_not_covered(rv):  # noqa: F811
    cover(rv, rv.head)
    on_main(rv, "feature.py", "owner's\n")
    cover(rv, commit_file(rv, "feature.py", "student's\n", "student edit"))
    assert status(rv, merge_main(rv, {"feature.py": "resolved\n"})) == "uncovered"


def test_a_merge_of_a_commit_that_is_not_on_main_is_not_covered(rv):  # noqa: F811
    cover(rv, rv.head)
    git(rv.project, "checkout", "-q", "-b", "side", rv.base)
    side = commit_file(rv, "side.py", "y = 1\n", "side")
    git(rv.project, "checkout", "-q", "idea/1")
    git(rv.project, "merge", "-q", "--no-ff", "-m", "merge side", side)
    assert status(rv, git(rv.project, "rev-parse", "HEAD")) == "uncovered"


def test_a_failed_range_never_fails_a_commit_of_main_and_still_fails_its_own_commits(
    rv,  # noqa: F811
):
    m1 = on_main(rv, "owner.py", "x = 1\n")
    bad = commit_file(rv, "bad.py", "x = 1\n", "bad")
    merged = merge_main(rv, {"extra.py": "z = 1\n"})  # a hand edit: needs a review
    rv.scored(merged)
    rv.checkers.review_of(approach(rv), [merged], START)
    rv.review("fail")
    cov = rv.checkers.coverage(approach(rv))
    assert (
        {bad, merged} <= set(cov.failed) and m1 not in cov.failed and m1 in cov.covered
    )


def test_a_clean_merge_onto_a_failed_head_needs_its_recheck_and_the_reviewer_sees_only_the_authors_change(
    rv,  # noqa: F811
):
    failed = rv.head
    rv.scored(failed)
    rv.checkers.review_of(approach(rv), [failed], START)
    assert (
        "diff_base" not in rv.assignment("reviewer-RV-001").detail
    )  # nothing of main is in the range
    rv.review("fail")
    m1 = on_main(rv, "owner.py", "x = 1\n")
    commit_file(rv, "fix.py", "y = 1\n", "the author's fix")
    merged = merge_main(
        rv
    )  # a clean merge, its first parent the author's fix on the failed head
    assert (
        status(rv, merged) == "uncovered"
    )  # not covered: the failed head still needs its recheck
    assert status(rv, merged, START) == "started"
    detail = rv.assignment("reviewer-RV-002").detail
    assert detail["recheck_of"] == ["RV-001"] and detail["main_commit"] == m1
    assert changed(rv, failed, merged) == [
        "fix.py",
        "owner.py",
    ]  # what the plain range shows
    assert changed(rv, detail["diff_base"], merged) == [
        "fix.py"
    ]  # the author's change alone
    assert (
        git(rv.mirror, "rev-parse", "refs/lab/review-base/RV-002")
        == detail["diff_base"]
    )  # published for the reviewer
    shown = rv.call(rv.agent("reviewer-RV-002"), "lab_state")["assignment"]["review"]
    assert shown["diff_base"] == detail["diff_base"] and shown["main_commit"] == m1 and "refs/lab/review-base/RV-002" in shown["fetch_diff_base"]  # fmt: skip
    rv.review("pass")
    assert status(rv, merged) == "covered" and status(rv, m1) == "covered"


def test_a_merge_that_conflicts_has_no_diff_base_and_the_assignment_names_the_main_commit(
    rv,  # noqa: F811
):
    cover(rv, rv.head)
    m1 = on_main(rv, "feature.py", "owner's\n")
    cover(rv, commit_file(rv, "feature.py", "student's\n", "student edit"))
    base = git(rv.project, "rev-parse", "HEAD")
    merged = merge_main(rv, {"feature.py": "resolved\n"})
    assert status(rv, merged, {**START, "base": base}) == "started"
    detail = rv.assignment("reviewer-RV-003").detail
    assert detail["main_commit"] == m1 and "diff_base" not in detail
    shown = rv.call(rv.agent("reviewer-RV-003"), "lab_state")["assignment"]["review"]
    assert (
        shown["main_commit"] == m1
        and shown["diff_base"] is None
        and shown["fetch_diff_base"] is None
    )


def test_no_diff_base_when_the_head_brings_nothing_from_main(rv):  # noqa: F811
    on_main(
        rv, "owner.py", "x = 1\n"
    )  # main moved, the student's code did not take it in
    sha = commit_file(rv, "own.py", "y = 1\n", "own")
    rv.checkers.review_of(approach(rv), [sha], START)
    detail = rv.assignment("reviewer-RV-001").detail
    assert "diff_base" not in detail and "main_commit" not in detail


@pytest.mark.parametrize("how", ["--no-ff", "--ff-only"])
def test_a_failed_commit_in_the_history_of_a_merge_into_main_stays_failed(rv, how):  # noqa: F811
    """The owner merges (or fast-forwards to) a branch whose history holds a commit a review failed: that commit is not covered by ``main``."""
    failed = rv.head
    rv.scored(failed)
    rv.checkers.review_of(approach(rv), [failed], START)
    rv.review("fail")
    git(rv.project, "checkout", "-q", "main")
    git(
        rv.project,
        "merge",
        "-q",
        how,
        *(["-m", "pull request"] if how == "--no-ff" else []),
        "idea/1",
    )
    tip = git(rv.project, "rev-parse", "HEAD")
    git(rv.project, "checkout", "-q", "idea/1")
    cov = rv.checkers.coverage(approach(rv))
    assert failed in cov.failed and failed not in cov.covered
    assert (tip in cov.covered and cov.covered[tip] is None) == (
        how == "--no-ff"
    )  # a merge commit is the owner's; a fast-forward is the failed commit itself
    assert status(rv, failed) == "failed"


def test_a_student_who_merges_a_failed_commit_that_main_holds_in_a_pull_requests_history_is_not_covered(
    rv,  # noqa: F811
):
    failed = rv.head
    rv.scored(failed)
    rv.checkers.review_of(approach(rv), [failed], START)
    rv.review("fail")
    git(rv.project, "checkout", "-q", "main")
    git(rv.project, "merge", "-q", "--no-ff", "-m", "pull request", "idea/1")
    git(rv.project, "checkout", "-q", "-b", "other", rv.base)
    other = commit_file(rv, "other.py", "x = 1\n", "other")
    git(
        rv.project, "push", "-q", rv.mirror, f"{other}:refs/heads/idea/other"
    )  # a reviewer's clone needs the commit
    cover(rv, other)
    git(
        rv.project, "merge", "-q", "--no-ff", "-m", "merge the failed commit", failed
    )  # a clean merge, its second parent a commit of main's history
    assert (
        status(rv, git(rv.project, "rev-parse", "HEAD")) != "covered"
    )  # the failed commit below it keeps it uncovered


def test_a_clean_merge_of_an_unreviewed_interior_commit_of_a_merged_pull_request_is_not_covered(
    rv,  # noqa: F811
):
    """Only the owner's own states (main's first-parent chain) make a merge clean: an interior commit of a merged branch was never judged."""
    git(rv.project, "checkout", "-q", "-b", "pr", rv.base)
    interior = commit_file(rv, "interior.py", "x = 1\n", "interior")
    commit_file(rv, "tip.py", "y = 1\n", "tip")
    git(rv.project, "checkout", "-q", "main")
    git(rv.project, "merge", "-q", "--no-ff", "-m", "pull request", "pr")
    git(rv.project, "checkout", "-q", "idea/1")
    cover(rv, rv.head)
    git(
        rv.project, "merge", "-q", "--no-ff", "-m", "merge an interior commit", interior
    )  # clean, and the commit is on main, but not a state of it
    assert status(rv, git(rv.project, "rev-parse", "HEAD")) == "uncovered"
    assert status(rv, interior) == "uncovered"


def test_main_fast_forwarded_to_an_unreviewed_child_of_a_failed_commit_covers_neither(
    rv,  # noqa: F811
):
    failed = rv.head
    rv.scored(failed)
    rv.checkers.review_of(approach(rv), [failed], START)
    rv.review("fail")
    child = rv.commit("child.py", "x = 1\n")  # on the failed head, never reviewed
    git(rv.project, "checkout", "-q", "main")
    git(rv.project, "merge", "-q", "--ff-only", child)
    git(rv.project, "checkout", "-q", "idea/1")
    cov = rv.checkers.coverage(approach(rv))
    assert (
        failed in cov.failed and failed not in cov.covered and child not in cov.covered
    )
    assert status(rv, child) != "covered"
    assert status(rv, child, START) == "started"  # the recheck of the failed head
    detail = rv.assignment("reviewer-RV-002").detail
    assert (
        detail["recheck_of"] == ["RV-001"]
        and "main_commit" not in detail
        and "diff_base" not in detail
    )  # main's failed state is no owner's
    assert (
        detail["diff_lines"] == 1
    )  # the full failed..child diff: child.py has one line


def changed(rv, a, b):  # noqa: F811
    return git(rv.project, "diff", "--name-only", a, b).split()
