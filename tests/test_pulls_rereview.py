# ruff: noqa: F811  (``gh``, ``rv`` and ``make_rig`` are fixtures imported for pytest, and each test names one)
"""Second adversarial review of package F: the fixes of the first review and of the security scan (D-143 (19) to (30)).

Written by a reviewer with a fresh context. Each test states the failure it looks for; a test marked ``xfail(strict=True)`` shows a defect that is in
the code now. The rig is ``tests/test_pulls.py``'s: the real checkers and git repositories, and a fake GitHub on ``httpx.MockTransport``.
"""

from __future__ import annotations

import pytest
from autoresearch.lab_tools import Refusal
from autoresearch.pulls import GitHubError
from autoresearch.records import read_decisions

from test_checkers import git, make_rig  # noqa: F401  (``make_rig`` is a fixture)
from test_pulls import (  # noqa: F401  (``gh`` is a fixture)
    EPOCH,
    gh,
    rejected_pull_request,
)
from test_review import rv  # noqa: F401  (``rv`` is a fixture)


def polled(gh, times=1):
    """Run ``times`` polls; return the exceptions that escaped ``step`` (``serve`` logs them and goes on)."""
    escaped = []
    for _ in range(times):
        gh.pulls.next_poll = EPOCH
        try:
            gh.pulls.step()
        except Exception as error:
            escaped.append(error)
    return escaped


# ------------------------------------------------------------------------------------ 1. a rejected change and main


@pytest.mark.xfail(
    strict=True,
    reason="blocked() does not drop a rejected head that main now holds: every new commit on main is blocked",
)
def test_a_rejected_head_that_main_later_holds_does_not_block_all_new_work(gh):
    """The owner reopens PR-7 on GitHub after it was rejected and merges it; the lab adopts the new ``main`` at the next merge it sees (``fetch_main``).

    The lab never polls a closed record, so it does not learn of the reopening. Every later commit descends from ``main``, hence from the rejected
    head, so :meth:`blocked` returns it: no trial can count, no pull request can open, the pending branch is empty. The tree rule already spares a
    tree that ``main`` has ("the owner took the same content", D-143 (29)); the ancestry rule does not spare a head that ``main`` holds.
    """
    rejected = rejected_pull_request(gh)
    gh.fake.pulls[7]["state"] = "open"
    gh.fake.merge(7)  # reopened and merged on GitHub by the owner
    gh.pulls.fetch_main()  # what the poll runs when any pull request is merged
    assert gh.main() == rejected
    later = gh.commit("unrelated.py")  # new work on top of main
    assert gh.pulls.blocked([later]) == set()


def test_a_recommit_buried_under_a_revert_of_a_revert_and_a_merge_is_still_blocked(gh):
    """A fresh branch from ``main``: X has the rejected tree, R reverts it, RR reverts R, and a merge commit with ``main`` buries them all."""
    rejected = rejected_pull_request(gh)
    main = gh.main()
    x = git(gh.project, "commit-tree", f"{rejected}^{{tree}}", "-p", main, "-m", "x")
    r = git(gh.project, "commit-tree", f"{main}^{{tree}}", "-p", x, "-m", "revert x")
    rr = git(
        gh.project, "commit-tree", f"{x}^{{tree}}", "-p", r, "-m", "revert the revert"
    )
    side = git(gh.project, "commit-tree", f"{main}^{{tree}}", "-p", main, "-m", "side")
    merged = git(
        gh.project, "commit-tree", f"{rr}^{{tree}}", "-p", side, "-p", rr, "-m", "merge"
    )
    assert not gh.checkers.ancestor(rejected, merged)
    assert gh.pulls.blocked([merged, r]) == {
        merged,
        r,
    }  # r adds x, whose tree is the rejected one


# ------------------------------------------------------------------------------------ 2. the head on record before the push


@pytest.mark.xfail(
    strict=True,
    reason="a failed push leaves the record's head at a commit GitHub never had; the poll does not correct it",
)
def test_a_failed_push_does_not_leave_the_record_at_a_head_github_never_had(gh):
    """The new head h2 is written into ``heads`` before the push (D-143 (28)); the push fails, the refusal says "nothing was changed".

    GitHub still shows h1 and the owner merges h1. The poll finds h1 in ``heads`` and adds nothing, so the record is ``merged`` with ``head`` h2, which
    is not on ``main``: ``reference_runs`` treats h2 as a merged bug fix, and before the merge the pending branch carried h2 as the pull request.
    """
    h1, _ = gh.opened()
    h2 = gh.commit("more.py")
    with pytest.raises(Refusal):
        gh.open()
    gh.review()
    real = gh.pulls.git

    def failing(*args, **kwargs):
        if args[0] == "push":
            raise GitHubError("git push with GitHub failed: the connection was reset")
        return real(*args, **kwargs)

    with pytest.MonkeyPatch.context() as m:
        m.setattr(gh.pulls, "git", failing)
        with pytest.raises(Refusal) as refused:
            gh.open()
    assert (
        refused.value.code == "github_unavailable"
        and "nothing was changed" in refused.value.reason
    )
    assert git(gh.bare, "rev-parse", "refs/heads/lab/A-001") == h1 != h2
    gh.fake.merge(7)  # the owner merges what GitHub shows
    assert not polled(gh)
    (pr,) = gh.pulls.records()
    assert pr.state == "merged" and gh.checkers.ancestor(pr.head, gh.main())


# ------------------------------------------------------------------------------------ 3. GitHub's answers


@pytest.mark.xfail(
    strict=True,
    reason="the poll appends GitHub's head with model_copy (no validation); a non-40-hex sha breaks every later read of the records",
)
def test_a_head_sha_that_is_not_a_full_commit_id_does_not_corrupt_the_record(gh):
    """GitHub's ``head.sha`` is not checked against ``records.Commit`` before it goes into ``heads``: ``checkers.has`` accepts any revision (an abbreviated
    id, a branch name), and ``model_copy(update=...)`` does not validate. The record is written; ``records()`` then raises for every caller (the step,
    the tool, the stand-in's page) until someone edits the file.
    """
    h1, _ = gh.opened()
    gh.fake.pulls[7]["head"]["sha"] = h1[:12]
    polled(gh)
    assert [pr.heads for pr in gh.pulls.records()] == [[h1]]


# ------------------------------------------------------------------------------------ 4. one pull request's failure and the others


@pytest.mark.xfail(
    strict=True,
    reason="only ODD is caught per pull request: a git failure (RuntimeError) in fetch_main stops every later poll, the rejection and the tag step, and the owner is never told",
)
def test_a_git_failure_on_one_merged_pull_request_does_not_stop_the_rejection_of_the_next(
    gh,
):
    """PR-7 merges on GitHub while ``mirror.git`` has a stale ``main.lock`` (a crashed push leaves one): ``fetch_main``'s push to the mirror raises
    ``RuntimeError``, which is not in ``ODD``. PR-8, closed on GitHub, comes after PR-7 and is never rejected, on every poll; ``github.failed`` is never
    sent, because the failure counter is not reached.
    """
    gh.opened()
    gh.pulls.save(gh.pulls.records()[0].model_copy(update={"id": "PR-8"}))
    gh.fake.pulls[8] = {**gh.fake.pulls[7], "number": 8, "head": dict(gh.fake.pulls[7]["head"])}  # fmt: skip
    (gh.p.root / "mirror.git" / "refs" / "heads" / "main.lock").write_text("")
    gh.fake.merge(7)
    gh.fake.close_on_github(8)
    escaped = polled(gh, 4)
    assert escaped  # serve logs each of these and goes on
    rejected = {d.target for d in read_decisions(gh.sub.decisions.path) if d.kind == "capability_rejected"}  # fmt: skip
    assert "PR-8" in rejected or gh.events("github.failed")


def test_the_lost_record_take_up_ignores_a_pull_request_of_another_repository(gh):
    """A pull request from a fork with a lab branch name and a head the lab holds is not taken up (D-143 (21)); a sound fix, kept as a regression test."""
    h1 = gh.commit("change.py")
    gh.fake.pulls[30] = {"number": 30, "state": "closed", "merged": False, "title": "t", "body": "b", "head": {"ref": "lab/A-001", "sha": h1, "repo": {"full_name": "someone/fork"}}, "base": "main"}  # fmt: skip
    assert not polled(gh)
    assert not gh.pulls.records()
    assert "PR-30" not in gh.pulls.rejections()
