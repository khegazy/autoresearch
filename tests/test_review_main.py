"""The owner's ``main`` is covered, a clean merge of it is covered, and a reviewer judges only the author's change (D-179). Research-grade.

The rig is ``test_review.rv``: real git repositories. In it ``main`` of the lab's clone stays at the problem's baseline commit and the
student's commits are on ``idea/1``. ``on_main`` makes the owner's commits and ``merge_main`` the student's merge of ``main`` (what the lab's
refusal of a changed protected file tells the student to do).
"""

from __future__ import annotations

import json
import os
import subprocess

import pytest
from autoresearch.git_fetch import record_student_commits
from autoresearch.lab_tools import Refusal
from autoresearch.records import Approach, Report, Review, list_records
from pydantic import ValidationError

from helpers import GIT_IDENTITY, wait_for
from test_checkers import (  # noqa: F401  (``make_rig`` is a fixture)
    finish_test_run,
    git,
    make_rig,
    review_fields,
)
from test_review import REPORT, rv  # noqa: F401  (``rv`` is a fixture)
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
    merge = subprocess.run(
        ["git", "-C", rv.project, "merge", "-q", "--no-ff", "--no-commit", "main"],
        capture_output=True,
        text=True,
        env={
            **os.environ,
            **GIT_IDENTITY,
        },  # a runner with no global git identity cannot merge without it
    )
    assert merge.returncode == 0 or edit, (
        merge.stderr
    )  # only a merge that ``edit`` resolves may conflict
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
    cover(rv, rv.commit("feature.py", "student's\n"))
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
    cover(rv, rv.commit("feature.py", "student's\n"))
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
    sha = rv.commit("own.py", "y = 1\n")
    rv.checkers.review_of(approach(rv), [sha], START)
    detail = rv.assignment("reviewer-RV-001").detail
    assert (
        "diff_base" not in detail and detail["main_commit"] is None
    )  # written, as none: an assignment without the key is from before D-179


@pytest.mark.parametrize("how", ["--no-ff", "--ff-only"])
def test_a_failed_commit_in_the_history_of_a_merge_into_main_stays_failed(rv, how):  # noqa: F811
    """The owner merges (or fast-forwards to) a branch whose history holds a commit a review failed: that commit is not covered by ``main``."""
    failed = rv.head
    rv.scored(failed)
    rv.checkers.review_of(approach(rv), [failed], START)
    rv.review("fail")
    record_student_commits(
        rv.project, [failed], None
    )  # the lab fetched them from the student (the guard's record)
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
    record_student_commits(
        rv.project, [failed, child], None
    )  # the lab fetched them from the student (the guard's record)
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
        and detail["main_commit"] is None
        and "diff_base" not in detail
    )  # main's failed state is no owner's
    assert (
        detail["diff_lines"] == 1
    )  # the full failed..child diff: child.py has one line


def changed(rv, a, b):  # noqa: F811
    return git(rv.project, "diff", "--name-only", a, b).split()


def test_a_branch_fast_forwarded_into_main_puts_no_interior_commit_among_the_owners(rv):  # noqa: F811
    """The author hides a fault in an interior commit and removes it at the head; a pass covers the head only; the owner fast-forwards ``main`` to it."""
    cheat = rv.commit("cheat.py", "LEAK = 1\n")
    head = rv.commit("cheat.py", "LEAK = 0\n")
    cover(rv, head)
    assert status(rv, cheat) != "covered"
    record_student_commits(
        rv.project, [rv.head, cheat, head], None
    )  # the lab fetched them from the student (the guard's record)
    git(rv.project, "checkout", "-q", "main")
    git(rv.project, "merge", "-q", "--ff-only", head)
    git(rv.project, "checkout", "-q", "idea/1")
    own = rv.checkers.coverage(approach(rv)).own
    assert (
        cheat not in own and rv.head not in own
    )  # the author's, though they are on main's chain now
    assert status(rv, cheat) != "covered"
    git(rv.project, "checkout", "-q", "-b", "other", rv.base)
    other = commit_file(rv, "other.py", "x = 1\n", "other")
    git(
        rv.project, "push", "-q", rv.mirror, f"{other}:refs/heads/idea/other"
    )  # a reviewer's clone needs the commit
    cover(rv, other)
    git(
        rv.project, "merge", "-q", "--no-ff", "-m", "merge the interior commit", cheat
    )  # a clean merge of a commit that main holds, but not an owner's state
    assert status(rv, git(rv.project, "rev-parse", "HEAD")) != "covered"
    git(rv.project, "checkout", "-q", "idea/1")
    later = on_main(
        rv, "owner.py", "x = 1\n"
    )  # the owner's commit on top of the fast-forwarded head
    assert later not in rv.checkers.coverage(approach(rv)).own and status(rv, later) != "covered"  # fails closed: the head is not the owner's  # fmt: skip


def ff_main(rv, sha):  # noqa: F811
    """The owner's plain ``git merge`` of a branch fast-forwards ``main`` to ``sha``."""
    git(rv.project, "checkout", "-q", "main")
    git(rv.project, "merge", "-q", "--ff-only", sha)
    git(rv.project, "checkout", "-q", "idea/1")


def test_main_fast_forwarded_to_an_unreviewed_child_of_a_covered_head_does_not_make_it_the_owners(
    rv,  # noqa: F811
):
    """A reviewed head H is covered; the student pushes U on top of it; ``git merge idea/1`` fast-forwards ``main`` to U. U is in no review range."""
    cover(rv, rv.head)
    u = rv.commit("cheat.py", "LEAK = 1\n")
    assert status(rv, u) != "covered"
    record_student_commits(
        rv.project, [rv.head, u], None
    )  # the lab fetched them from the student (the guard's record)
    ff_main(rv, u)
    assert (
        u not in rv.checkers.coverage(approach(rv)).own and status(rv, u) != "covered"
    )
    v = rv.commit(
        "next.py", "y = 1\n"
    )  # the student goes on from U: its review must judge U too
    rv.scored(v)
    assert status(rv, v, START) == "started"
    detail = rv.assignment("reviewer-RV-002").detail
    assert (
        detail["main_commit"] is None and "diff_base" not in detail
    )  # U is no owner's: the reviewer sees it in the diff
    assert detail["diff_lines"] == 2  # cheat.py and next.py, one line each


def test_an_owner_merge_commit_of_a_failure_nothing_rechecked_is_the_owners_code(rv):  # noqa: F811
    """Documented behaviour (D-179): the merge commit M is the owner's code, so the failure it merged is absorbed and a student's clean merge of ``main`` is covered. The owner merges reviewed heads only."""
    failed = rv.head
    rv.scored(failed)
    rv.checkers.review_of(approach(rv), [failed], START)
    rv.review("fail")
    git(rv.project, "checkout", "-q", "main")
    git(
        rv.project,
        "merge",
        "-q",
        "--no-ff",
        "-m",
        "owner merges the failed branch",
        failed,
    )
    m = git(rv.project, "rev-parse", "HEAD")
    git(rv.project, "checkout", "-q", "-b", "other", rv.base)
    other = commit_file(rv, "other.py", "x = 1\n", "other")
    git(
        rv.project, "push", "-q", rv.mirror, f"{other}:refs/heads/idea/other"
    )  # a reviewer's clone needs the commit
    cover(rv, other)
    git(rv.project, "merge", "-q", "--no-ff", "-m", "merge main", "main")
    c = git(rv.project, "rev-parse", "HEAD")
    assert m in rv.checkers.coverage(approach(rv), [c]).own
    assert status(rv, c) == "covered"
    assert status(rv, failed) != "covered"  # the failed commit itself stays failed


def test_a_clean_merge_of_main_is_covered_though_main_holds_a_failure_that_was_rechecked(
    rv,  # noqa: F811
):
    """F failed, its recheck passed at H on top of it, the owner merged H into ``main``: a covered head that merges ``main`` is covered."""
    failed = rv.head
    rv.scored(failed)
    rv.checkers.review_of(approach(rv), [failed], START)
    rv.review("fail")
    fixed = rv.commit("fix.py", "ok = 1\n")
    cover(rv, fixed)  # the recheck passes
    git(rv.project, "checkout", "-q", "main")
    git(rv.project, "merge", "-q", "--no-ff", "-m", "pull request", fixed)
    git(rv.project, "checkout", "-q", "-b", "other", rv.base)
    other = commit_file(rv, "other.py", "x = 1\n", "other")
    git(
        rv.project, "push", "-q", rv.mirror, f"{other}:refs/heads/idea/other"
    )  # a reviewer's clone needs the commit
    cover(rv, other)
    git(rv.project, "merge", "-q", "--no-ff", "-m", "merge main", "main")
    assert status(rv, git(rv.project, "rev-parse", "HEAD")) == "covered"


def before_d179(rv, rid):  # noqa: F811
    """Write assignment ``rid`` as an earlier lab did: with no ``main_commit`` and no ``diff_base``."""
    path = rv.checkers.folder(f"reviewer-{rid}") / "assignment.json"
    old = json.loads(path.read_text())
    old["detail"].pop("main_commit", None), old["detail"].pop("diff_base", None)
    path.write_text(json.dumps(old))


def test_an_old_failed_assignment_with_no_main_commit_still_leaves_mains_commits_the_owners(
    rv,  # noqa: F811
):
    """An assignment from before D-179 has no ``main_commit``, but whose commit is is decided by the first-parent line of its range: ``main``'s commit came in through the merge's second parent."""
    cover(rv, rv.head)
    m1 = on_main(rv, "owner.py", "x = 1\n")
    merged = merge_main(rv, {"extra.py": "z = 1\n"})  # a hand edit: needs a review
    rv.scored(merged)
    rv.checkers.review_of(approach(rv), [merged], {**START, "base": rv.head})
    assert rv.assignment("reviewer-RV-002").detail["main_commit"] == m1
    before_d179(rv, "RV-002")
    rv.review("fail")
    m2 = on_main(rv, "later.py", "y = 1\n")
    cov = rv.checkers.coverage(approach(rv))
    assert (
        merged in cov.failed and m1 not in cov.failed
    )  # the review failed the author's merge, not main's commit
    assert m1 in cov.own and m2 in cov.own and m2 in cov.covered


def test_a_merge_with_main_as_the_first_parent_still_leaves_mains_commits_the_owners_whatever_the_assignment_records(
    rv,  # noqa: F811
):
    """The student merges the branch into ``main`` (``main`` is the first parent): the first-parent line of the range runs through ``main``'s commits, but they are on ``main``'s chain and the lab fetched none of them from a student, so they stay the owner's, for an old assignment (no ``main_commit``) as for a new one (D-179, final rule)."""
    cover(rv, rv.head)
    m1 = on_main(rv, "owner.py", "x = 1\n")
    commit_file(rv, "s1.py", "y = 1\n", "the author's change")
    git(rv.project, "checkout", "-q", "-b", "reversed", "main")
    git(
        rv.project,
        "merge",
        "-q",
        "--no-ff",
        "-m",
        "merge the branch into main",
        "idea/1",
    )
    merged = git(rv.project, "rev-parse", "HEAD")
    git(rv.project, "push", "-qf", rv.mirror, f"{merged}:refs/heads/idea/1")
    git(rv.project, "checkout", "-q", "idea/1")
    rv.scored(merged)
    assert rv.checkers.review_of(approach(rv), [merged], {**START, "base": rv.head})[2] == "started"  # from the covered head, as the author may ask (by default the base is ``main``'s own commit and the range holds none of it)  # fmt: skip
    assert rv.assignment("reviewer-RV-002").detail["main_commit"] == m1
    assert m1 in rv.checkers.coverage(approach(rv)).own
    before_d179(rv, "RV-002")  # the old kind of assignment: no ``main_commit``
    rv.review("pass")
    assert m1 in rv.checkers.coverage(approach(rv)).own


def test_a_student_who_branches_from_mains_tip_and_asks_for_a_review_from_the_baseline_cannot_cut_the_owners_chain(
    rv,  # noqa: F811
):
    """The range's first-parent line runs down ``main``'s chain, but the assignment records ``main_commit``, so a failed review fails the student's commit only."""
    m1 = on_main(rv, "owner.py", "x = 1\n")
    git(rv.project, "checkout", "-q", "--detach", m1)
    mine = commit_file(rv, "mine.py", "y = 1\n", "the student's commit on main's tip")
    git(rv.project, "push", "-qf", rv.mirror, f"{mine}:refs/heads/idea/1")
    git(rv.project, "checkout", "-q", "idea/1")
    record_student_commits(
        rv.project, [m1, mine], "refs/heads/main"
    )  # the student also submitted at main's own commit m1: it gets no ref, because main holds it
    assert git(rv.project, "for-each-ref", "refs/lab/student/").count("\n") == 0 and f"refs/lab/student/{mine}" in git(rv.project, "for-each-ref")  # fmt: skip
    rv.scored(mine)
    assert rv.checkers.review_of(approach(rv), [mine], {**START, "base": rv.base})[2] == "started"  # fmt: skip
    assert rv.assignment("reviewer-RV-001").detail["main_commit"] == m1
    rv.review("fail")
    cov = rv.checkers.coverage(approach(rv))
    assert m1 in cov.own and m1 not in cov.failed  # main's chain is still the owner's
    assert mine in cov.failed  # the student's commit is failed


def test_a_student_commit_fast_forwarded_onto_main_that_no_run_submitted_is_taken_for_the_owners(
    rv,  # noqa: F811
):
    """The stated residual (D-179): an interior commit of the student's branch, the head of no run, fast-forwarded onto ``main`` before the guard, has no student ref, so it is taken for the owner's. The same commit, once fetched, is not."""
    git(rv.project, "checkout", "-q", "--detach", rv.base)
    interior = commit_file(rv, "cheat.py", "LEAK = 1\n", "interior")
    head = commit_file(rv, "cheat.py", "LEAK = 0\n", "head")
    git(rv.project, "push", "-qf", rv.mirror, f"{head}:refs/heads/idea/1")
    git(rv.project, "checkout", "-q", "idea/1")
    cover(
        rv, head
    )  # the interior commit is on the first-parent line of the reviewed range
    record_student_commits(rv.project, [head], None)  # the head the lab fetched
    ff_main(rv, head)
    assert interior in rv.checkers.coverage(approach(rv)).own
    record_student_commits(rv.project, [interior], None)
    assert interior not in rv.checkers.coverage(approach(rv)).own


def test_a_commit_the_lab_fetched_from_a_student_is_never_taken_off_the_authors_line_by_main_commit(
    rv,  # noqa: F811
):
    """A ``main`` adopted before the guard was fast-forwarded to U, a student's unreviewed child of the baseline that the lab fetched (so it has a ref). V on top of it fails a review from the baseline: ``main_commit`` is U, but U is the author's."""
    git(rv.project, "checkout", "-q", "--detach", rv.base)
    u = commit_file(rv, "u.py", "u = 1\n", "the student's commit")
    git(
        rv.project, "update-ref", "refs/heads/main", u
    )  # the fast-forward, as a lab before the guard adopted it
    git(
        rv.project, "update-ref", f"refs/lab/student/{u}", u
    )  # what ``fetch_commit`` recorded
    v = commit_file(rv, "v.py", "v = 1\n", "on top of it")
    git(rv.project, "push", "-qf", rv.mirror, f"{v}:refs/heads/idea/1")
    git(rv.project, "checkout", "-q", "idea/1")
    assert u in rv.checkers.coverage(approach(rv)).own  # nothing says otherwise yet
    rv.scored(v)
    assert rv.checkers.review_of(approach(rv), [v], {**START, "base": rv.base})[2] == "started"  # fmt: skip
    assert rv.assignment("reviewer-RV-001").detail["main_commit"] == u
    rv.review("fail")
    cov = rv.checkers.coverage(approach(rv))
    assert u not in cov.own and u not in cov.covered and u in cov.failed


def test_the_tree_of_the_owners_own_commit_is_never_a_failed_tree(rv):  # noqa: F811
    """D-182 (C3): the owner's code is never failed, and neither is its tree. The student fails a range that holds a commit with exactly
    the tree of the owner's ``m1``; the range's other commit changes the tree, so it is a failed tree, and that one commit's tree is not."""
    m1 = on_main(rv, "owner.py", "x = 1\n")
    tree = git(rv.project, "rev-parse", f"{m1}^{{tree}}")
    same = git(rv.project, "commit-tree", tree, "-p", rv.head, "-m", "the owner's tree")
    git(rv.project, "push", "-qf", rv.mirror, f"{same}:refs/heads/idea/1")
    rv.scored(same)
    rv.checkers.review_of(approach(rv), [same], START)
    rv.review("fail")
    cov = rv.checkers.coverage(approach(rv))
    assert {rv.head, same} <= set(cov.failed)  # the student's commits are failed ...
    assert (
        git(rv.project, "rev-parse", f"{rv.head}^{{tree}}") in cov.failed_trees
    )  # ... a tree the owner never had is a failed tree
    assert tree not in cov.failed_trees  # ... and the owner's tree is not


# ------------------------------------------------------------------ a head older than main's protected files (D-184)
# The rig's protected file is ``evaluate.py``; the owner changing it on ``main`` is the owner adding the review-test runner in the live lab.


def test_a_report_review_at_a_head_that_lacks_mains_protected_file_starts_no_reviewer(
    rv,  # noqa: F811
):
    on_main(rv, "evaluate.py", "x = 2\n")
    refused = rv.call(rv.student, "submit_report", **REPORT)
    assert refused["code"] == "invalid" and not rv.pending(), refused
    assert "evaluate.py" in refused["reason"] and "merge main" in refused["reason"] and "may question trials that ran before you merged main" in refused["reason"]  # fmt: skip
    assert not [
        r for r in list_records(rv.p.notebook, Report) if r.id != "RP-001"
    ]  # no report was written
    with pytest.raises(
        Refusal, match="merge main"
    ) as caught:  # a review of another kind is refused too, with no word about trials
        rv.checkers.review_of(approach(rv), [rv.head], START)
    assert "trials" not in str(caught.value) and not rv.pending()


def test_a_head_that_holds_mains_protected_files_is_reviewed_as_before(rv):  # noqa: F811
    on_main(rv, "evaluate.py", "x = 2\n")
    merged = merge_main(rv)
    assert status(rv, merged, START) == "started" and rv.pending() == [
        "reviewer-RV-001"
    ]


def test_a_pending_review_whose_head_lacks_mains_protected_file_is_ended_as_not_finished(
    rv,  # noqa: F811
):
    assert rv.call(rv.student, "submit_report", **REPORT)["ok"]
    assert rv.pending() == ["reviewer-RV-001"]
    rv.sessions.start(
        "reviewer-RV-001"
    )  # the lab's queue does this when the slot is free
    rv.checkers.step()  # main has not moved: the review goes on
    assert rv.pending() == ["reviewer-RV-001"]
    on_main(rv, "evaluate.py", "x = 2\n")
    rv.checkers.step()
    assert not rv.pending()
    (review,) = list_records(rv.p.notebook, Review)
    assert (review.originator, review.verdict) == ("lab_manager", "not_finished")
    assert [f.description for f in review.findings] == ["not finished: the head fails the lab's tree check against main: evaluate.py is protected: it must be the same as on main; merge main into your branch"]  # fmt: skip
    wait_for(lambda: rv.sessions.read_record("reviewer-RV-001").state == "stopped", "the reviewer's session to end")  # fmt: skip
    cov = rv.checkers.coverage(approach(rv))
    assert (
        not cov.failed and not cov.failed_trees and not cov.unresolved
    )  # it fails nothing of the author's
    merged = merge_main(
        rv
    )  # the author merges main: the next review is a first review, not a recheck
    assert status(rv, merged, START) == "started"
    assert rv.assignment("reviewer-RV-002").detail["recheck_of"] == []


def test_a_not_finished_review_is_read_as_one_whether_the_lab_wrote_it_before_or_after_d186(
    rv,  # noqa: F811
):
    """D-186: ``verdict: fail`` with the lab's one "not finished" finding (the old form, kept in live notebooks) reads as ``not_finished``; a reviewer's own ``fail`` stays one."""
    assert rv.call(rv.student, "submit_report", **REPORT)["ok"]
    on_main(rv, "evaluate.py", "x = 2\n")
    rv.checkers.step()
    path = rv.p.notebook / "reviews" / "RV-001.md"
    assert "verdict: not_finished" in path.read_text()
    path.write_text(path.read_text().replace("verdict: not_finished", "verdict: fail"))
    (review,) = list_records(rv.p.notebook, Review)
    assert review.verdict == "not_finished"
    cov = rv.checkers.coverage(approach(rv))
    assert not cov.failed and not cov.unresolved
    own = {**review.model_dump(), "originator": "reviewer-RV-001", "verdict": "fail"}
    assert (
        Review.model_validate(own).verdict == "fail"
    )  # only the lab's record counts as not finished
    damaged = {**review.model_dump(), "verdict": "fail", "findings": {"x": 1}}
    with pytest.raises(
        ValidationError
    ):  # a hand-damaged file is a validation error that readers skip, not a KeyError
        Review.model_validate(damaged)


def link_head(rv):  # noqa: F811
    """Commit, on the student's branch, a symbolic link named like a package that shadows the protected ``evaluate.py``; return the commit.

    ``check_tree`` refuses it with a text that names no protected file (a link that ``main`` does not have), so it is a pathless refusal.
    """
    (rv.project / "evaluate").mkdir()
    os.symlink("../evaluate.py", rv.project / "evaluate" / "__init__.py")
    sha = commit_file(rv, "link.txt", "x\n", "a link")
    git(rv.project, "push", "-qf", rv.mirror, f"{sha}:refs/heads/idea/1")
    return sha


def test_a_refusal_of_the_tree_check_that_names_no_file_also_starts_no_reviewer_and_ends_a_pending_one(
    rv,  # noqa: F811
):
    """D-184 fails closed: every refusal of ``check_tree`` counts, not only a changed protected file."""
    sha = link_head(rv)
    with pytest.raises(Refusal, match="symbolic link or a submodule"):
        rv.checkers.review_of(approach(rv), [sha], START)
    assert not rv.pending()
    rv.checkers.assign("reviewer", target=f"{rv.base}..{sha}", kind="nomination", inputs=[], problem="P-001", detail={"author": "student1-g1", "approach": "A-001", "purpose": "p", "requested_by": "lab_manager"})  # fmt: skip  # a review that began before the head was refused
    rv.sessions.start("reviewer-RV-001")
    rv.checkers.step()
    assert not rv.pending()
    (review,) = list_records(rv.p.notebook, Review)
    assert review.originator == "lab_manager" and review.findings[0].description.startswith("not finished: the head fails the lab's tree check against main: ") and "symbolic link" in review.findings[0].description  # fmt: skip
    wait_for(lambda: rv.sessions.read_record("reviewer-RV-001").state == "stopped", "the reviewer's session to end")  # fmt: skip


def reviewer_ended_as_not_finished(rv, agent_id="reviewer-RV-001"):  # noqa: F811
    """Assert that the lab ended the review as not finished and made its session final (the queue never starts it); return the review."""
    assert not rv.pending()
    (review,) = list_records(rv.p.notebook, Review)
    assert review.originator == "lab_manager" and review.findings[0].description.startswith("not finished: the head fails the lab's tree check against main: ")  # fmt: skip
    wait_for(lambda: (r := rv.sessions.read_record(agent_id)).state == "stopped" and r.stop_reason == "submitted", "the reviewer's session to be made final")  # fmt: skip
    assert not [
        a
        for a in rv.sessions.checker_queue(rv.sessions.load()[0])
        if a.startswith("reviewer-")
    ]  # a skeptic may wait: it is not this review's
    return review


def test_a_reviewer_cannot_submit_a_pass_for_a_head_that_main_has_left_behind(rv):  # noqa: F811
    """M1: the up to 10 s between ``main`` moving and the next ``step``."""
    assert rv.call(rv.student, "submit_report", **REPORT)["ok"]
    rv.sessions.start("reviewer-RV-001")
    reviewer = rv.agent("reviewer-RV-001")
    rv.call(reviewer, "submit_checker_trial", template="poisson", seeds=[0])
    finish_test_run(rv, "reviewer-RV-001", 0)
    on_main(rv, "evaluate.py", "x = 2\n")
    refused = rv.call(reviewer, "submit_review", **review_fields(verdict="pass", findings=[], tests_added=[]))  # fmt: skip
    assert refused["code"] == "invalid" and "tree check against main" in refused["reason"] and "evaluate.py is protected" in refused["reason"]  # fmt: skip
    assert rv.pending() == ["reviewer-RV-001"]
    rv.checkers.step()  # the next step ends it
    reviewer_ended_as_not_finished(rv)


def test_a_reviewer_waiting_in_the_queue_is_ended_at_a_stale_head_and_never_started(rv):  # noqa: F811
    assert rv.call(rv.student, "submit_report", **REPORT)["ok"]
    assert (
        rv.sessions.read_record("reviewer-RV-001").stop_reason == "created"
    )  # waiting for a slot
    on_main(rv, "evaluate.py", "x = 2\n")
    rv.checkers.step()
    reviewer_ended_as_not_finished(rv)


def test_a_paused_reviewer_is_ended_at_a_stale_head(rv):  # noqa: F811
    assert rv.call(rv.student, "submit_report", **REPORT)["ok"]
    rv.sessions.start("reviewer-RV-001")
    rv.sessions.stop("reviewer-RV-001", reason="security", state="paused")
    on_main(rv, "evaluate.py", "x = 2\n")
    rv.checkers.step()
    reviewer_ended_as_not_finished(rv)


def test_an_error_of_the_tree_checks_git_calls_is_a_refusal_that_names_it(rv):  # noqa: F811
    """L5: fail closed, and never skip the rest of ``step``'s block for the reviewer."""
    assert rv.checkers.tree_refusal(rv.head) is None
    assert "could not run" in rv.checkers.tree_refusal(
        "f" * 40
    )  # a commit the lab's clone does not have


def test_a_trial_at_an_earlier_commit_that_main_has_left_behind_says_whose_tree_failed(
    rv,  # noqa: F811
):
    """Q-0031: the file matches ``main`` at the head, but not at the earlier commit the student named."""
    on_main(rv, "evaluate.py", "x = 2\n")
    merged = merge_main(rv)
    rv.sub.fetch = lambda agent, approach, bundle: merged
    with pytest.raises(Refusal) as caught:
        rv.submit(commit=rv.head)
    assert caught.value.code == "fetch_refused"
    assert caught.value.reason.startswith(f"commit {rv.head[:12]} is an earlier commit than the head, and its own tree is checked against the current main: evaluate.py is protected")  # fmt: skip
