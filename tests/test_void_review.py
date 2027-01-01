"""The owner's ``void-review`` (D-180; interface spec Sec. 5.5.3, "Voiding"). Research-grade.

The rig is that of ``test_review`` (real git repositories, the real ``Sessions`` over fakes, a reviewer played through its own tools);
``batch`` and ``refused`` are those of ``test_review_early``. The command reaches ``Checkers.void_review`` through ``Control.command``, as
``serve`` wires it (under the lab's lock, ``lab_manager.call_locked``); a test lab of phase 1 refuses it.
"""

# ruff: noqa: F811
from __future__ import annotations

import pytest
from autoresearch import checkers as checkers_module
from autoresearch import lab_manager
from autoresearch.control import Control, UsageConfig
from autoresearch.git_fetch import record_student_commits
from autoresearch.lab_view import ADDRESSED
from autoresearch.pings import emit
from autoresearch.records import Approach, Review, find_record, read_decisions

from test_checkers import git, make_rig  # noqa: F401  (``make_rig`` is a fixture)
from test_review import REPORT, rv, second_approach  # noqa: F401  (``rv`` is a fixture)
from test_review_early import batch, cover, refused
from test_review_main import (
    START,
    approach,
    before_d179,
    changed,
    commit_file,
    merge_main,
    on_main,
    status,
)

REASON = "the lab's copy of the project lacked the review-test runner"


@pytest.fixture
def void(rv):
    """``void(review_id, reason=REASON)``: the owner's command as ``Control.command`` runs it (``{"ok", "reason"}``)."""
    control = Control(rv.sessions, rv.sub.events, UsageConfig(), lambda a: None, lambda by: "", lambda: {}, rv.sessions.sockets, void_review=rv.checkers.void_review)  # fmt: skip
    return lambda review, reason=REASON: control.command(
        "void-review", {"review": review, "reason": reason}
    )


def coverage(rv):
    return rv.checkers.coverage(rv.sub.find(Approach, "A-001")[0])


# ------------------------------------------------------------------------------------ refusals


def test_the_command_refuses_an_unknown_an_unsubmitted_a_passed_and_a_voided_review(
    rv, void
):
    assert "not a review of this lab" in void("RV-009")["reason"]
    assert "not a review of this lab" in void("../RV-001")["reason"]
    rv.nominate(rv.head)  # RV-001 starts and is pending
    pending = void("RV-001")
    assert not pending["ok"] and "not been submitted yet" in pending["reason"], pending
    rv.review("pass")
    passed = void("RV-001")
    assert (
        not passed["ok"] and "did not fail (its verdict is pass)" in passed["reason"]
    ), passed
    assert find_record(rv.p.notebook, Review, "RV-001")[0].voided is None
    cut = rv.commit("a.py", "a = 1\n")
    batch(rv, cut)
    rv.review("fail")  # RV-002
    assert void("RV-002")["ok"]
    again = void("RV-002")
    assert not again["ok"] and "voided already" in again["reason"], again
    assert [e["data"]["agent"] for e in rv.events("review.voided")] == [
        ["student1-g1", "postdoc"]
    ]  # told once, in one event (D-196)


def test_a_review_the_lab_ended_as_not_finished_is_not_a_failed_review_and_has_nothing_to_void(
    rv, void
):
    """D-186: the postdoc read the lab's "not finished" review as a failure and asked for it to be voided; it fails nothing already."""
    assert rv.call(rv.student, "submit_report", **REPORT)["ok"]
    on_main(rv, "evaluate.py", "x = 2\n")
    rv.checkers.step()  # ``main`` moved: the lab ends the review as not finished
    refused = void("RV-001")
    assert not refused["ok"] and "did not fail" in refused["reason"] and "not_finished" in refused["reason"], refused  # fmt: skip
    assert find_record(rv.p.notebook, Review, "RV-001")[0].voided is None


def test_the_reason_must_say_something_and_may_not_name_a_hidden_run(rv, void):
    rv.nominate(rv.head)
    rv.review("fail")
    for (
        reason,
        key,
        text,
    ) in (  # pydantic's error is not a sentence (D-286): its text is in ``detail``; a ``ValueError`` of the lab is the ``reason``
        ("   ", "reason", "reason"),
        ("[lab] it was fine", "detail", "reason"),
        ("see run H-000123", "reason", "hidden run"),
        ("x" * 1001, "detail", "reason"),
    ):
        got = void("RV-001", reason)
        assert not got["ok"] and text in got[key], got
    assert find_record(rv.p.notebook, Review, "RV-001")[0].voided is None
    assert rv.events("review.voided") == [] and read_decisions(rv.sub.decisions.path)[-1].kind != "review_voided"  # nothing was written  # fmt: skip


def test_a_failed_review_with_a_recheck_still_pending_is_refused_until_the_recheck_is_submitted(
    rv, void
):
    rv.nominate(rv.head)
    rv.review("fail")  # RV-001
    assert (
        rv.nominate(rv.commit("fix"))["code"] == "review_pending"
    )  # RV-002, its recheck, pending
    got = void("RV-001")
    assert (
        not got["ok"]
        and "RV-002" in got["reason"]
        and "not submitted yet" in got["reason"]
    ), got
    rv.review(
        "fail"
    )  # the recheck fails (through the lab): the original can be voided now
    assert void("RV-001")["ok"]


def test_a_failed_review_whose_recheck_passed_is_refused_and_the_fix_stays_covered(
    rv, void
):
    rv.nominate(rv.head)
    rv.review("fail")  # RV-001
    fix = rv.commit("fix")
    rv.nominate(fix)
    rv.review("pass")  # RV-002 rechecks RV-001 and passes: the failure is resolved
    got = void("RV-001")
    assert (
        not got["ok"]
        and "RV-002 passed" in got["reason"]
        and "nothing to void" in got["reason"]
    ), got
    assert find_record(rv.p.notebook, Review, "RV-001")[0].voided is None and fix in coverage(rv).covered  # fmt: skip
    assert rv.events("review.voided") == []


def test_a_recheck_that_failed_on_its_merits_after_its_original_was_voided_is_a_first_failure_with_a_recheck(
    rv, void
):
    rv.nominate(rv.head)
    rv.review("fail")  # RV-001, the lab's fault
    first = rv.commit("fix")
    rv.nominate(first)
    rv.review("fail")  # RV-002, the recheck: fails on its merits
    assert (
        rv.nominate(rv.commit("fix again"))["code"] == "review_failed"
    )  # the chain is dead while RV-001 counts
    assert void("RV-001")["ok"]  # allowed: its recheck did not pass
    assert (
        coverage(rv).unresolved["RV-002"][2] is False
    )  # RV-002 is a first failure now: not dead
    second = rv.commit("fix thrice")
    assert (
        rv.nominate(second)["code"] == "review_pending"
    )  # a recheck of RV-002 starts, not review_failed
    again = rv.assignment("reviewer-RV-003")
    assert (
        again.detail["recheck_of"] == ["RV-002"]
        and again.target == f"{rv.base}..{second}"
    )  # not at RV-002's failed head: nothing valid read base..first (D-180, addendum)


def test_a_void_that_crashed_after_the_record_is_finished_by_a_retry_and_a_finished_one_is_refused(
    rv, monkeypatch
):
    rv.nominate(rv.head)
    rv.review("fail")
    real = checkers_module.append_decision
    monkeypatch.setattr(
        checkers_module,
        "append_decision",
        lambda *a, **k: (_ for _ in ()).throw(OSError("disk")),
    )
    with pytest.raises(OSError):
        rv.checkers.void_review("RV-001", REASON)
    monkeypatch.setattr(checkers_module, "append_decision", real)
    assert find_record(rv.p.notebook, Review, "RV-001")[0].voided is not None and not rv.events("review.voided")  # the record only  # fmt: skip
    assert "RV-001" in rv.checkers.void_review("RV-001", "a retry's reason is not used")
    assert read_decisions(rv.sub.decisions.path)[-1].kind == "review_voided"
    told = rv.events("review.voided")
    assert [e["data"]["agent"] for e in told] == [["student1-g1", "postdoc"]] and all(e["data"]["reason"] == REASON for e in told)  # fmt: skip
    with pytest.raises(ValueError, match="voided already"):
        rv.checkers.void_review("RV-001", REASON)
    assert len(rv.events("review.voided")) == 1 and sum(d.kind == "review_voided" for d in read_decisions(rv.sub.decisions.path)) == 1  # fmt: skip


def test_a_void_that_crashed_before_its_event_tells_both_in_one_event_on_a_retry(
    rv, monkeypatch
):
    rv.nominate(rv.head)
    rv.review("fail")
    real = checkers_module.emit
    monkeypatch.setattr(
        checkers_module, "emit", lambda *a, **k: (_ for _ in ()).throw(OSError("disk"))
    )
    with pytest.raises(OSError):
        rv.checkers.void_review("RV-001", REASON)
    monkeypatch.setattr(checkers_module, "emit", real)
    rv.checkers.void_review("RV-001", REASON)
    assert [e["data"]["agent"] for e in rv.events("review.voided")] == [["student1-g1", "postdoc"]]  # fmt: skip


def test_a_journal_of_the_two_event_form_is_read_as_told_and_a_half_told_void_tells_the_rest(
    rv,
):
    """D-196: before, ``review.voided`` was one event for each addressee; such a journal must still count as told."""
    rv.nominate(rv.head)
    rv.review("fail")
    kept = {"approach": "A-001", "reason": REASON}
    emit(rv.sub.events, "review.voided", "RV-001", "old form", data={"agent": "student1-g1", **kept})  # fmt: skip
    rv.checkers.void_review("RV-001", REASON)
    assert [e["data"]["agent"] for e in rv.events("review.voided")] == ["student1-g1", ["postdoc"]]  # fmt: skip
    with pytest.raises(ValueError, match="voided already"):
        rv.checkers.void_review("RV-001", REASON)


def test_a_lab_without_code_review_and_a_lab_that_is_not_running_refuse_the_command(
    rv, tmp_path
):
    bare = Control(rv.sessions, rv.sub.events, UsageConfig(), lambda a: None, lambda by: "", lambda: {}, rv.sessions.sockets)  # fmt: skip
    got = bare.command("void-review", {"review": "RV-001", "reason": REASON})
    assert not got["ok"] and "no code review" in got["reason"], got
    for args in (
        {"review": "RV-001"},
        {"review": 1, "reason": "r"},
        {"review": "RV-001", "reason": "r", "agent": "postdoc"},
    ):
        assert not bare.command("void-review", args)["ok"]
    with pytest.raises(
        SystemExit
    ) as error:  # no ``serve`` runs: the command writes nothing itself and says so
        lab_manager.main(["void-review", str(tmp_path), "RV-001", "--reason", REASON])
    assert "no lab manager runs" in str(error.value.code)


# ------------------------------------------------------------------------------------ the effect


def test_a_voided_failure_no_longer_refuses_a_batch_and_coverage_lists_no_such_review(
    rv, void
):
    bad = rv.commit("a.py", "a = 1\n")
    batch(rv, bad)
    rv.review("fail")  # RV-001, which the lab, not the code, failed
    assert refused(rv, bad, seeds=[1]).code == "review_failed"
    assert bad in coverage(rv).failed and "RV-001" in coverage(rv).unresolved
    assert void("RV-001")["ok"]
    cov = coverage(rv)
    assert not cov.failed and not cov.failed_trees and not cov.unresolved and not cov.overlap and not cov.rechecks  # fmt: skip
    assert batch(rv, bad, seeds=[1])["trials"] and rv.pending() == [
        "reviewer-RV-002"
    ]  # a fresh early review of the same code
    rv.review("pass")
    assert batch(rv, bad, seeds=[2])["trials"] and bad in coverage(rv).covered


def test_a_voided_failure_does_not_count_toward_two_failed_reviews_that_end_the_approach(
    rv, void
):
    bad = rv.commit("a.py", "a = 1\n")
    batch(rv, bad)
    rv.review("fail")  # RV-001
    assert void("RV-001")["ok"]
    git(rv.project, "reset", "-q", "--hard", rv.base)
    second = rv.commit("a.py", "a = 2\n")
    batch(rv, second)
    rv.review("fail")  # RV-002: one failed review that counts
    git(rv.project, "reset", "-q", "--hard", rv.base)
    third = rv.commit("a.py", "a = 3\n")
    assert batch(rv, third)["trials"] and rv.pending() == ["reviewer-RV-003"]  # without the void: "after two failed reviews the approach has ended"  # fmt: skip
    rv.review("fail")
    git(rv.project, "reset", "-q", "--hard", rv.base)
    error = refused(rv, rv.commit("a.py", "a = 4\n"))
    assert (
        error.code == "review_failed"
        and "RV-002" in error.reason
        and "RV-003" in error.reason
    ), error  # two that count end it


def test_a_recheck_of_a_failure_whose_original_was_voided_covers_nothing_if_it_starts_at_the_failed_head_and_a_later_one_starts_at_the_baseline(
    rv, void
):
    """RV-001 fails on base..first, its recheck RV-002 fails on first..second, the owner voids RV-001: no valid review read base..first (D-180, addendum)."""
    first = rv.head
    rv.nominate(first)
    rv.review("fail")  # RV-001
    second = rv.commit("fix")
    rv.nominate(second)
    rv.review("fail")  # RV-002
    assert void("RV-001")["ok"]
    assert (
        coverage(rv).unresolved["RV-002"][3] is False
    )  # its base, ``first``, is not sound
    third = rv.commit("fix thrice")
    rv.checkers.assign(  # a recheck as an earlier lab started it, at the failed head
        "reviewer", target=f"{second}..{third}", kind="request", inputs=[], problem="P-001",
        detail={"author": "student1-g1", "approach": "A-001", "purpose": "p", "requested_by": "lab_manager", "recheck_of": ["RV-002"], "commits": [third]},
    )  # fmt: skip
    rv.review("pass")  # RV-003 passes on second..third
    assert third not in coverage(rv).covered and first not in coverage(rv).covered


def test_a_recheck_started_after_the_void_starts_where_a_first_review_does_and_its_pass_covers(
    rv, void
):
    rv.nominate(rv.head)
    rv.review("fail")  # RV-001, base..first
    second = rv.commit("fix")
    rv.nominate(second)
    rv.review("fail")  # RV-002, first..second
    assert void("RV-001")["ok"]
    third = rv.commit("fix thrice")
    assert rv.nominate(third)["code"] == "review_pending"
    again = rv.assignment("reviewer-RV-003")
    assert again.detail["recheck_of"] == ["RV-002"] and again.target == f"{rv.base}..{third}"  # fmt: skip
    rv.review("pass")
    cov = coverage(rv)
    assert third in cov.covered and not cov.unresolved


def test_the_live_shape_a_failure_on_a_merge_of_main_voided_then_its_recheck_starts_at_the_baseline_and_shows_the_reviewer_only_the_authors_change(
    rv, void
):
    """RV-001 fails on baseline..M (M the student's merge of ``main``), its recheck RV-002 fails on M..U, the owner voids RV-001, and the next recheck starts at the baseline."""
    m1 = on_main(rv, "owner.py", "x = 1\n")
    commit_file(rv, "s1.py", "y = 1\n", "the author's change")
    merged = merge_main(rv)
    rv.scored(merged)
    assert status(rv, merged, START) == "started"
    rv.review("fail")  # RV-001
    u = rv.commit("u.py", "u = 1\n")
    rv.scored(u)
    assert status(rv, u, START) == "started"
    assert rv.assignment("reviewer-RV-002").target == f"{merged}..{u}"
    rv.review("fail")  # RV-002
    assert void("RV-001")["ok"]
    v = rv.commit("v.py", "v = 1\n")
    rv.scored(v)
    assert status(rv, v, START) == "started"
    again = rv.assignment("reviewer-RV-003")
    assert again.detail["recheck_of"] == ["RV-002"] and again.target == f"{m1}..{v}"  # fmt: skip  # from the newest covered commit, the owner's own, as a first review starts
    assert (
        "owner.py" not in changed(rv, m1, v) and again.detail["main_commit"] is None
    )  # the reviewer's diff holds none of main's commits
    rv.review("pass")
    assert v in coverage(rv).covered


def test_the_live_shape_a_voided_legacy_review_on_a_merge_of_main_leaves_mains_chain_the_owners(
    rv, void
):
    """RV-002 (assigned before D-179: no ``main_commit``) failed on base..M, M a student's merge of ``main`` (the second parent), and the owner voided it. ``main``'s chain is still the owner's code (D-179 addendum)."""
    cover(rv, rv.head)
    m1 = on_main(rv, "owner.py", "x = 1\n")
    merged = merge_main(rv, {"extra.py": "z = 1\n"})  # a hand edit: needs a review
    rv.scored(merged)
    rv.checkers.review_of(approach(rv), [merged], {**START, "base": rv.head})
    before_d179(rv, "RV-002")
    rv.review("fail")
    assert void("RV-002")["ok"]
    assert m1 in coverage(rv).own
    v = rv.commit("v.py", "v = 1\n")
    rv.scored(v)
    assert status(rv, v, START) == "started"
    assert rv.assignment("reviewer-RV-003").target.startswith(
        m1
    )  # from the owner's own commit: main's commits are below it
    w = rv.commit("w.py", "w = 1\n")
    rv.scored(w)
    rv.checkers.review_of(
        approach(rv), [w], {**START, "base": rv.head}
    )  # from an older base, as the author may ask
    detail = rv.assignment("reviewer-RV-004").detail
    assert detail["main_commit"] == m1 and detail["diff_base"] and "owner.py" not in changed(rv, detail["diff_base"], w)  # fmt: skip


def test_a_commit_that_only_a_voided_review_read_is_not_the_owners_though_main_holds_it(
    rv, void
):
    """RV-001 fails on base..first; ``main`` (adopted before the guard) is fast-forwarded to ``first``; RV-002 fails on first..second; the owner voids RV-001. The voided review's range still says ``first`` is the author's."""
    first = rv.head
    rv.nominate(first)
    rv.review("fail")  # RV-001
    record_student_commits(
        rv.project, [first], None
    )  # the lab fetched it from the student
    git(rv.project, "update-ref", "refs/heads/main", first)
    second = rv.commit("fix")
    rv.nominate(second)
    rv.review("fail")  # RV-002
    assert void("RV-001")["ok"]
    cov = coverage(rv)
    assert first not in cov.own and first not in cov.covered


def test_voiding_a_review_that_read_mains_chain_leaves_the_chain_the_owners(rv, void):
    """D-179, final rule: ``main``'s chain is the owner's whatever a review of the student's read of it. O1, O2, O3 are the owner's; RV-001 fails on a student's A1 above O2 from the baseline (O2 on its line); C above O3 fails RV-002 from the baseline; the owner voids RV-001. O2 and O3 are in ``own`` and not failed, before and after, and C is failed."""
    o1, o2, o3 = (on_main(rv, f"o{i}.py", f"x = {i}\n") for i in (1, 2, 3))
    for name, on in (("a1", o2), ("c", o3)):
        git(rv.project, "checkout", "-q", "--detach", on)
        sha = commit_file(rv, f"{name}.py", "y = 1\n", name)
        git(rv.project, "push", "-qf", rv.mirror, f"{sha}:refs/heads/idea/1")
        git(rv.project, "checkout", "-q", "idea/1")
        record_student_commits(
            rv.project, [sha], None
        )  # the lab fetched it from the student
        rv.scored(sha)
        assert rv.checkers.review_of(approach(rv), [sha], {**START, "base": rv.base})[2] == "started"  # fmt: skip
        rv.review("fail")
        cov = coverage(rv)
        assert {o1, o2, o3} <= cov.own.keys() and not {o1, o2, o3} & cov.failed.keys()  # fmt: skip
        assert sha in cov.failed
    assert void("RV-001")["ok"]
    cov = coverage(rv)
    assert {o1, o2, o3} <= cov.own.keys() and not {o1, o2, o3} & cov.failed.keys() and sha in cov.failed  # fmt: skip


def test_request_review_for_a_failure_with_an_unsound_base_takes_the_baseline_or_a_covered_head_not_the_failed_head(
    rv, void
):
    rv.nominate(rv.head)
    rv.review("fail")  # RV-001
    second = rv.commit("fix")
    rv.nominate(second)
    rv.review("fail")  # RV-002, a recheck
    assert void("RV-001")["ok"]  # RV-002 is a first failure, its base unread
    third = rv.commit("fix thrice")

    def recheck(base):
        return rv.call(rv.student, "request_review", commit_range=f"{base}..{third}", purpose="p", recheck_of="RV-002")  # fmt: skip

    refused = recheck(second)
    assert refused["code"] == "invalid" and "baseline commit or the head of a passed review" in refused["reason"], refused  # fmt: skip
    started = recheck(rv.base)
    assert started["ok"] and started["status"] == "started", started
    assert rv.assignment("reviewer-RV-003").detail["recheck_of"] == ["RV-002"] and rv.assignment("reviewer-RV-003").target == f"{rv.base}..{third}"  # fmt: skip


def test_two_owed_failures_one_with_a_sound_base_and_one_without_are_rechecked_from_where_a_first_review_starts(
    rv, void
):
    """A-001: RV-001 and its recheck RV-002 fail, RV-001 is voided (RV-002's base is unread). A-002: RV-003 fails on base..c1 (a sound base). A review of A-001 that names RV-003 must not start at c1."""
    c1 = rv.head
    rv.nominate(c1)
    rv.review("fail")  # RV-001, A-001
    c2 = rv.commit("fix")
    rv.nominate(c2)
    rv.review("fail")  # RV-002, A-001's recheck
    assert void("RV-001")["ok"]
    nominate_two = second_approach(rv, c1)
    assert nominate_two()["code"] == "review_pending"
    rv.review("fail")  # RV-003, A-002 over base..c1
    c3 = rv.commit("fix thrice")
    rv.scored(c3)
    first = rv.sub.find(Approach, "A-001")[0]
    got = rv.checkers.review_of(first, [c3], {**START, "recheck_of": "RV-003"})
    assert got[2] == "started"
    detail = rv.assignment("reviewer-RV-004").detail
    assert sorted(detail["recheck_of"]) == ["RV-002", "RV-003"]
    assert (
        rv.assignment("reviewer-RV-004").target == f"{rv.base}..{c3}"
    )  # not c1..c3, which would leave base..c1 of RV-002 unread


def test_a_voided_failed_recheck_leaves_its_failure_open_for_a_new_recheck(rv, void):
    rv.nominate(rv.head)
    rv.review("fail")  # RV-001
    rv.nominate(rv.commit("fix"))
    rv.review("fail")  # RV-002, its one recheck, also failed (the lab's fault)
    assert (
        rv.nominate(rv.commit("fix again"))["code"] == "review_failed"
    )  # the chain is dead
    assert void("RV-002")["ok"]
    fix = rv.commit("fix thrice")
    assert (
        rv.nominate(fix)["code"] == "review_pending"
    )  # RV-001 is open for its one recheck again
    again = rv.assignment("reviewer-RV-003")
    assert (
        again.detail["recheck_of"] == ["RV-001"] and again.target == f"{rv.head}..{fix}"
    )
    rv.review("pass")
    assert fix in coverage(rv).covered and not coverage(rv).unresolved


def test_the_record_stays_as_written_with_the_owners_mark_the_decision_is_logged_and_the_author_and_postdoc_are_told(
    rv, void
):
    rv.nominate(rv.head)
    rv.review("fail")
    before, body = find_record(rv.p.notebook, Review, "RV-001")
    answer = void("RV-001")
    assert answer["ok"] and "student1-g1" in answer["reason"], answer
    after, new_body = find_record(rv.p.notebook, Review, "RV-001")
    assert new_body == body and after.model_dump(
        exclude={"voided"}
    ) == before.model_dump(exclude={"voided"})
    assert (after.voided.by, after.voided.reason) == ("owner", REASON) and after.voided.at.endswith("Z")  # fmt: skip
    entry = read_decisions(rv.sub.decisions.path)[-1]
    assert (entry.kind, entry.by, entry.target, entry.reason) == ("review_voided", "owner", "RV-001", REASON)  # fmt: skip
    told = rv.events("review.voided")
    assert [e["data"]["agent"] for e in told] == [["student1-g1", "postdoc"]]
    assert all(e["subject"] == "RV-001" and "voided" in e["summary"] and e["data"]["approach"] == "A-001" and e["data"]["reason"] == REASON for e in told)  # fmt: skip
    assert "no longer blocks A-001" in told[0]["summary"] and REASON[:20] in told[0]["summary"] and "review.voided" in ADDRESSED  # the hook delivers it, and it wakes its addressee  # fmt: skip
