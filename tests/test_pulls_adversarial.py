# ruff: noqa: F811  (``gh``, ``rv`` and ``make_rig`` are fixtures imported for pytest, and each test names one)
"""Adversarial tests of package F (pull requests, the pending branch, the stand-in's buttons; spec Sec. 5.5.6; D-143, D-144).

Written by a reviewer with a fresh context. Each test states the failure it looks for. A test marked ``xfail(strict=True)`` shows a defect
that the code has now: it fails today and turns into an unexpected pass (which fails the suite) once the defect is fixed, so the marker
must then be removed. The rig is ``tests/test_pulls.py``'s: the real checkers and git repositories, and a fake GitHub on ``httpx.MockTransport``.
"""

from __future__ import annotations

import httpx
import pytest
from autoresearch.lab_tools import Refusal
from autoresearch.records import PullRequest, read_decisions

from test_checkers import git, make_rig  # noqa: F401  (``make_rig`` is a fixture)
from test_pulls import (  # noqa: F401  (``gh`` is a fixture)
    EPOCH,
    FakeGitHub,
    gh,
    rejected_pull_request,
    stale,
)
from test_review import rv  # noqa: F401  (``rv`` is a fixture)


def rewritten(gh):
    """Open ``PR-7`` at ``h1``, then rewrite the approach branch to ``h2``, a commit on ``main`` that does not hold ``h1``, and get ``h2`` reviewed.

    Returns ``(h1, h2)``; the next ``gh.open()`` updates ``PR-7`` to ``h2``. A student may rebase or squash the branch at any time (D-143 (2)).
    """
    h1, _ = gh.opened()
    git(gh.project, "checkout", "-q", "--detach", gh.main())
    h2 = gh.commit("other.py")  # pushed to the approach branch on the mirror
    with pytest.raises(Refusal) as refused:
        gh.open()
    assert refused.value.code == "unreviewed"
    gh.review()
    assert not gh.checkers.ancestor(h1, h2)
    return h1, h2


def answering(monkeypatch, gh, odd):
    """Make the fake GitHub answer ``odd(request)`` where that returns a response, and as before elsewhere."""
    real = FakeGitHub.__call__

    def call(self, request):
        return odd(request) or real(self, request)

    monkeypatch.setattr(FakeGitHub, "__call__", call)


# ------------------------------------------------------------------------------------ 1. review coverage and rejection on GitHub's side


@pytest.mark.xfail(
    strict=True,
    reason="Pulls.merge sends the merge without checking that a passed review still covers the head (Pulls.usable)",
)
def test_the_merge_button_refuses_a_head_whose_review_failed_since(gh):
    """A review that fails later takes the head out of the pending branch, but the stand-in's button still merges it on GitHub."""
    stale(gh)
    gh.review("fail")
    (pr,) = gh.pulls.records()
    assert not gh.pulls.usable(pr)  # the lab knows the head is not covered any more
    with pytest.raises(Refusal):
        gh.pulls.merge(7)
    assert not [r for r in gh.fake.requests if r["method"] == "PUT"]


@pytest.mark.xfail(
    strict=True,
    reason="Pulls.merge sends the merge of an open pull request that holds a rejected head (Pulls.blocked is not consulted)",
)
def test_the_merge_button_refuses_a_pull_request_that_holds_a_rejected_head(gh):
    """PR-9 was opened (for example by a second approach built on A-001's branch) before PR-7 was rejected; its head holds PR-7's."""
    rejected = rejected_pull_request(gh)
    descendant = gh.commit("more.py")
    git(gh.project, "push", "-q", gh.bare, f"{descendant}:refs/heads/lab/A-009")
    gh.pulls.save(PullRequest(id="PR-9", created_at="2026-12-22T10:00:00Z", approach="A-001", problem="P-001", author="student1-g1", heads=[descendant], review="RV-001", bug_fix=False, finding=None))  # fmt: skip
    gh.fake.pulls[9] = {"number": 9, "state": "open", "merged": False, "title": "t", "body": "b", "head": {"ref": "lab/A-009", "sha": descendant}, "base": "main"}  # fmt: skip
    assert gh.pulls.blocked([descendant]) == {descendant} and rejected != descendant
    with pytest.raises(Refusal):
        gh.pulls.merge(9)
    assert git(gh.bare, "rev-parse", "refs/heads/main") != descendant


@pytest.mark.xfail(
    strict=True,
    reason="open_pull_request tests ancestry only: a new commit with the tree of a rejected head is pushed and proposed again",
)
def test_a_rejected_change_recommitted_with_the_same_tree_is_refused(gh):
    """The owner closed PR-7. The student makes a new commit with exactly the same files (same parent, new message) and proposes it again."""
    rejected = rejected_pull_request(gh)
    again = git(gh.project, "commit-tree", f"{rejected}^{{tree}}", "-p", f"{rejected}^", "-m", "the same change again")  # fmt: skip
    git(gh.project, "push", "-qf", gh.mirror, f"{again}:refs/heads/idea/1")
    try:
        gh.open()
    except Refusal as refusal:
        if refusal.code != "unreviewed":
            raise
        gh.review()
    with pytest.raises(Refusal) as refused:
        gh.open()
    assert refused.value.code == "invalid"
    assert git(gh.bare, "rev-parse", "refs/heads/lab/A-001") == rejected  # not pushed


# ------------------------------------------------------------------------------------ 4. order of writes against GitHub calls, and recovery


@pytest.mark.xfail(
    strict=True,
    reason="push then PATCH: a failed PATCH leaves GitHub at the new head while the record keeps the old one; a close then misses it",
)
def test_a_failed_update_after_the_push_still_puts_the_pushed_head_under_a_later_rejection(gh, monkeypatch):  # fmt: skip
    """The refusal says "nothing was changed", but the branch on GitHub (and so the pull request) already holds the new head."""
    _, h2 = rewritten(gh)
    answering(
        monkeypatch,
        gh,
        lambda r: httpx.Response(502, json={"message": "Bad Gateway"})
        if r.method == "PATCH"
        else None,
    )
    with pytest.raises(Refusal) as refused:
        gh.open()
    assert refused.value.code == "github_unavailable"
    assert (
        git(gh.bare, "rev-parse", "refs/heads/lab/A-001") == h2
    )  # GitHub's pull request shows h2 now
    monkeypatch.undo()
    gh.fake.close_on_github(7)  # the owner closes what he sees: h2
    gh.pulls.next_poll = EPOCH
    gh.pulls.step()
    assert gh.pulls.blocked([h2]) == {h2}


@pytest.mark.xfail(
    strict=True,
    reason="a pull request created on GitHub whose record was lost in a crash is never polled; only the author's next call takes it up",
)
def test_a_pull_request_whose_record_a_crash_lost_is_still_followed(gh, monkeypatch):
    """A crash between ``POST /pulls`` and the record: the owner closes the pull request before the student calls again."""
    gh.commit("change.py")
    with pytest.raises(Refusal):
        gh.open()
    gh.review()

    def crash(pr):
        raise OSError("disk")

    monkeypatch.setattr(gh.pulls, "save", crash)
    with pytest.raises(OSError):
        gh.open()
    monkeypatch.undo()
    assert (
        7 in gh.fake.pulls and not gh.pulls.records()
    )  # on GitHub, unknown to the lab
    gh.fake.close_on_github(7)
    gh.pulls.next_poll = EPOCH
    gh.pulls.step()
    assert "PR-7" in gh.pulls.rejections()


@pytest.mark.xfail(
    strict=True,
    reason="one merged pull request whose main cannot be adopted raises inside the poll loop, so no later pull request is ever polled",
)
def test_a_main_that_cannot_be_adopted_does_not_stop_the_poll_of_the_other_pull_requests(gh):  # fmt: skip
    """GitHub's main was rewritten (it no longer holds the lab's main) when PR-7 merged; PR-8 is closed meanwhile and must still be rejected."""
    gh.opened()
    gh.pulls.save(gh.pulls.records()[0].model_copy(update={"id": "PR-8"}))
    gh.fake.pulls[8] = {**gh.fake.pulls[7], "number": 8, "head": dict(gh.fake.pulls[7]["head"])}  # fmt: skip
    rewritten_main = git(gh.bare, "commit-tree", f"{gh.main()}^{{tree}}", "-m", "history rewritten on GitHub")  # fmt: skip
    git(gh.bare, "update-ref", "refs/heads/main", rewritten_main)
    gh.fake.pulls[7].update(state="closed", merged=True)
    gh.fake.close_on_github(8)
    for _ in range(3):
        gh.pulls.next_poll = EPOCH
        gh.pulls.step()
    assert "PR-8" in gh.pulls.rejections()


def test_a_close_from_the_button_that_crashes_before_the_decision_is_repaired_by_the_poll(gh, monkeypatch):  # fmt: skip
    """``close`` calls GitHub first and writes the decision second; a crash between them must not lose the rejection."""
    sha, _ = gh.opened()
    monkeypatch.setattr(
        gh.pulls, "reject", lambda pr, by: (_ for _ in ()).throw(OSError("crash"))
    )
    with pytest.raises(OSError):
        gh.pulls.close(7, "stand_in")
    monkeypatch.undo()
    assert gh.fake.pulls[7]["state"] == "closed" and not gh.pulls.rejections()
    gh.pulls.next_poll = EPOCH
    gh.pulls.step()
    (decision,) = [d for d in read_decisions(gh.sub.decisions.path) if d.kind == "capability_rejected"]  # fmt: skip
    assert decision.target == "PR-7" and gh.pulls.blocked([sha]) == {sha}
    # (the decision then says ``by: owner`` although the stand-in closed it: recovered, but misattributed)


# ------------------------------------------------------------------------------------ 3. workflow files


def test_a_merge_commit_that_brings_in_a_workflow_is_refused(gh):
    """An "evil merge": the merge commit itself adds ``.github/workflows/x.yml``; neither parent touches ``.github``."""
    git(gh.project, "checkout", "-q", "-b", "side", gh.main())
    side = gh.commit("side.py")
    git(gh.project, "checkout", "-q", "work")
    gh.commit("change.py")
    git(gh.project, "merge", "-q", "--no-commit", "--no-ff", side)
    (gh.project / ".github" / "workflows").mkdir(parents=True)
    (gh.project / ".github" / "workflows" / "x.yml").write_text("on: push\n")
    git(gh.project, "add", "-A")
    git(gh.project, "commit", "-qm", "merge side")
    head = git(gh.project, "rev-parse", "HEAD")
    git(gh.project, "push", "-qf", gh.mirror, f"{head}:refs/heads/idea/1")
    with pytest.raises(Refusal) as refused:
        gh.open()
    assert refused.value.code == "invalid" and ".github" in refused.value.reason
    assert gh.fake.requests == []


# ------------------------------------------------------------------------------------ 6. the token


def test_a_token_with_a_character_httpx_cannot_send_never_reaches_the_error(gh):
    """A token file with a stray non-ASCII character: the error names the failure, never the token."""
    path = gh.p.private / "secrets" / "github_token"
    path.write_text("fake-token-éCCC333\n")
    path.chmod(0o600)
    with pytest.raises(Exception) as raised:
        gh.pulls.call("GET", "/pulls/1")
    assert "CCC333" not in str(raised.value) and "CCC333" not in repr(raised.value)


# ------------------------------------------------------------------------------------ 7. answers of GitHub's API


@pytest.mark.xfail(
    strict=True,
    reason="the list answer is not validated: an object where a list is expected raises KeyError instead of github_unavailable",
)
def test_an_unexpected_list_answer_is_a_refusal_not_a_crash(gh, monkeypatch):
    gh.commit("change.py")
    with pytest.raises(Refusal):
        gh.open()
    gh.review()
    answering(
        monkeypatch,
        gh,
        lambda r: httpx.Response(200, json={"message": "unexpected"})
        if r.method == "GET" and r.url.path.endswith("/pulls")
        else None,
    )
    with pytest.raises(Refusal) as refused:
        gh.open()
    assert refused.value.code == "github_unavailable"


@pytest.mark.xfail(
    strict=True,
    reason="the poll answer is not validated: a list where an object is expected raises AttributeError, which the poll does not count as a failure",
)
def test_an_unexpected_poll_answer_counts_as_a_failed_poll(gh, monkeypatch):
    gh.opened()
    answering(
        monkeypatch,
        gh,
        lambda r: httpx.Response(200, json=[])
        if r.method == "GET" and r.url.path.endswith("/pulls/7")
        else None,
    )
    gh.pulls.next_poll = EPOCH
    gh.pulls.step()
    assert gh.pulls.failures == 1


@pytest.mark.xfail(
    strict=True,
    reason="'merged' is read for truth, not checked to be the boolean true: a non-boolean value is taken as a merge",
)
def test_a_poll_answer_whose_merged_is_not_a_boolean_is_not_a_merge(gh, monkeypatch):
    gh.opened()
    answering(
        monkeypatch,
        gh,
        lambda r: httpx.Response(
            200, json={"number": 7, "state": "open", "merged": "false"}
        )
        if r.method == "GET" and r.url.path.endswith("/pulls/7")
        else None,
    )
    gh.pulls.next_poll = EPOCH
    gh.pulls.step()
    assert [p.state for p in gh.pulls.records()] == ["open"]


# ------------------------------------------------------------------------------------ robustness of the tag


@pytest.mark.xfail(
    strict=True,
    reason="only the newest head is kept reachable (refs/lab/pulls/PR-n); once an older rejected head is pruned, Pulls.blocked raises",
)
def test_an_older_head_that_is_no_longer_in_the_clone_does_not_break_the_tag(gh):
    """``PullRequest.heads`` keeps every head, but ``refs/lab/pulls/PR-<n>`` is moved to the newest; a pruned older head makes ``merge-base`` fail."""
    h1, h2 = rewritten(gh)
    gh.open()
    assert gh.pulls.records()[0].heads == [h1, h2]
    gh.fake.close_on_github(7)
    gh.pulls.next_poll = EPOCH
    gh.pulls.step()
    git(
        gh.project, "branch", "-D", "work"
    )  # the only branch of the lab's clone that held h1
    git(gh.project, "reflog", "expire", "--expire=now", "--all")
    git(gh.project, "gc", "-q", "--prune=now")
    assert not gh.checkers.has(h1)
    gh.pulls.memo.clear()
    assert gh.pulls.blocked([gh.base, h2]) == {h2}
