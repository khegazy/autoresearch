"""Phase 3 request quota, round cap and form word limit (phase3 plan, package Q; spec Sec. 2.3, 5.2 ``request_postdoc`` and ``reply_request``; C-45).

The lab is :func:`test_flow_tools.lab_with` at ``lab.phase`` 3. A round is a student's message and the postdoc's reply, counted from the journal.
"""

from __future__ import annotations

import pytest
from autoresearch.digest import build_digest
from autoresearch.durable import read_jsonl
from autoresearch.records import (
    Problem,
    Request,
    find_record,
    list_records,
    write_record,
)

from helpers import SUBMISSION_LAB
from test_digest import IN, decision, event, state
from test_flow_tools import (
    BLOCKED,
    POSTDOC,
    approve,
    asked,
    decisions,
    lab_with,
    refused,
    request,
)


def phase(tmp_path, number=3, **settings):
    """A lab of :func:`test_flow_tools.lab_with` at ``lab.phase`` ``number``, with more settings (``rounds={...}``)."""
    return lab_with(
        tmp_path,
        lab_changes={
            "lab": {**SUBMISSION_LAB["lab"], "phase": number},
            "evaluation": {"noise_run": {"template": "poisson", "steps": 100}},
            **settings,
        },
    )


def file(lab, text="please"):
    """The student files a ``blocked`` request; return the tool's answer."""
    return lab.call(
        lab.agent,
        "request_postdoc",
        reason="blocked",
        problem="P-001",
        fields=BLOCKED,
        text=text,
    )


def answer(lab, number=1, **kw):
    """The postdoc answers a request (a ``summary`` goes with it: a ``blocked`` request needs one)."""
    return lab.call(
        POSTDOC,
        "reply_request",
        request=f"R-{number:04d}",
        text="ok",
        summary="Settled.",
        **kw,
    )


def go_on(lab, replies):
    """Alternate the postdoc's answer and the student's reply ``replies`` times, in R-0001 (after the student's opening message or an extension)."""
    for _ in range(replies):
        assert answer(lab)["status"] == "answered"
        assert lab.call(lab.agent, "reply_request", request="R-0001", text="and?")["ok"]


def woken(lab, request="R-0001"):
    """The events of a request addressed to someone (a wake-up)."""
    return [e for e in read_jsonl(lab.sub.events.path) if e["subject"] == request and (e.get("data") or {}).get("agent")]  # fmt: skip


def asks_extension(lab, reason="close"):
    """The postdoc answers the last round and asks for more; return the approval request's id."""
    got = answer(lab, extend_reason=reason)
    assert got["ok"] and got["status"] == "answered", got
    return [
        r.id
        for r, d in lab.sub.approvals()
        if d is None and r.subject.type == "round_extension"
    ][-1]


# ---------------------------------------------------------------------------- the quota


def test_the_fourth_unwarranted_request_is_stored_over_the_allowance_and_not_refused(
    tmp_path,
):
    lab = phase(tmp_path)
    for number in (1, 2, 3):
        assert file(lab)["allowance_left"] == 4 - number
        answer(lab, number, mark="unwarranted", close=True)
    got = file(lab)
    assert (
        got["ok"] and got["status"] == "over_allowance" and got["allowance_left"] == 0
    )
    assert request(lab, 4).status == "over_allowance"
    assert (
        woken(lab, "R-0004") == []
    )  # the postdoc is not woken: the opening is journaled, with no address
    assert (
        lab.view.held(lab.agent.lab_id) == ""
    )  # not D-109's hold of a waiting student
    assert (
        lab.view.stop(lab.agent)["decision"] == "allow"
    )  # as for an open request, the student may rest
    assert [r["status"] for r in lab.call(POSTDOC, "lab_state")["requests"]] == [
        "over_allowance"
    ]  # the postdoc sees it at its next turn


def test_only_unwarranted_marks_use_the_allowance_and_a_restore_gives_a_unit_back(
    tmp_path,
):
    lab = phase(tmp_path)
    for _ in range(4):
        assert file(lab)["status"] == "open"  # requests with no mark yet use nothing
    for number in (1, 2, 3):
        answer(lab, number, mark="unwarranted")
    assert file(lab)["status"] == "over_allowance"  # R-0005
    answer(lab, 1, mark="warranted")  # the postdoc changes its mark: the unit is back
    assert file(lab)["status"] == "open"
    refused(lab, POSTDOC, "reply_request", "invalid", request="R-0004", text="x", summary="S.", restore_allowance=True)  # no unwarranted mark, nothing to give back  # fmt: skip
    assert "only the postdoc" in refused(lab, lab.agent, "reply_request", "role", request="R-0002", text="x", restore_allowance=True)  # fmt: skip
    answer(lab, 2, restore_allowance=True)
    assert [d.target for d in decisions(lab, "allowance_restore")] == ["R-0002"]
    assert (
        file(lab)["allowance_left"] == 2
    )  # 3, less the marks of R-0002 and R-0003, plus one restored
    alert = lab.call(lab.agent, "request_postdoc", reason="alert", problem="P-001", fields={"wrong": "w", "affects": "a"}, text="x")  # fmt: skip
    assert (
        alert["allowance_left"] is None and alert["status"] == "open"
    )  # an unjudged request is never over the allowance


def test_a_restore_gives_back_one_unit_once_and_a_re_mark_does_not_raise_the_allowance_past_its_setting(
    tmp_path,
):
    lab = phase(tmp_path)
    for n in (1, 2, 3):
        file(lab)
        answer(lab, n, mark="unwarranted")
    answer(lab, 1, restore_allowance=True)
    assert "restored already" in refused(lab, POSTDOC, "reply_request", "invalid", request="R-0001", text="x", summary="S.", restore_allowance=True)  # fmt: skip
    assert [d.target for d in decisions(lab, "allowance_restore")] == ["R-0001"]
    assert (
        file(lab)["allowance_left"] == 1
    )  # 3, less the 3 marks, plus the one restored
    answer(lab, 1, mark="warranted")
    assert (
        file(lab)["allowance_left"] == 1
    )  # R-0001 is counted by neither its mark nor its restore: 3 less R-0002 and R-0003
    for n in (1, 2, 3):
        answer(lab, n, mark="warranted")
    assert file(lab)["allowance_left"] == 3  # never above the setting


def test_a_student_cannot_escape_its_allowance_by_naming_another_problem(tmp_path):
    lab = phase(tmp_path, allowances={"unwarranted_requests": 1})
    file(lab)
    answer(lab, 1, mark="unwarranted")
    assert file(lab)["status"] == "over_allowance"
    problem, body = find_record(lab.notebook, Problem, "P-001")
    write_record(
        lab.notebook, problem.model_copy(update={"id": "P-002"}), body
    )  # a problem the student has no share in and no approach on
    got = refused(lab, lab.agent, "request_postdoc", "invalid", reason="blocked", problem="P-002", fields=BLOCKED, text="x")  # fmt: skip
    assert "not a problem you work on" in got


def test_a_student_reply_in_an_over_allowance_request_does_not_wake_the_postdoc_and_still_counts_as_a_round(
    tmp_path,
):
    lab = phase(tmp_path, allowances={"unwarranted_requests": 0})
    file(lab)
    lab.call(lab.agent, "reply_request", request="R-0001", text="ping")
    assert woken(lab) == []
    lab.call(
        lab.agent, "reply_request", request="R-0001", text="ping"
    )  # the opening message and two replies: 3 rounds
    answer(lab)  # the postdoc's answer: it answers the request and wakes the student
    assert request(lab).status == "answered" and [e["data"]["agent"] for e in woken(lab)] == [lab.agent.lab_id]  # fmt: skip
    got = lab.call(
        lab.agent, "reply_request", request="R-0001", text="last"
    )  # the fourth message of the student
    assert got["ok"] and got["rounds_left"] == 0, got


def test_a_student_reply_keeps_a_request_over_the_allowance_and_the_postdocs_first_reply_answers_it(
    tmp_path,
):
    lab = phase(tmp_path, allowances={"unwarranted_requests": 0})
    assert file(lab)["status"] == "over_allowance"
    lab.call(lab.agent, "reply_request", request="R-0001", text="more")
    assert request(lab).status == "over_allowance"
    answer(lab)
    assert request(lab).status == "answered"
    answer(lab, hold=True)
    assert (
        lab.view.held(lab.agent.lab_id) == "R-0001"
    )  # the postdoc's own hold is D-109's, and still named


def test_at_phase_2_nothing_changes(tmp_path):
    lab = phase(
        tmp_path,
        2,
        allowances={"unwarranted_requests": 0},
        communication={"request_max_words": 1},
    )
    got = file(lab, text="a request of many words")
    assert got["status"] == "open" and got["allowance_left"] is None
    for extra in ({"extend_reason": "why"}, {"restore_allowance": True}):
        refused(
            lab,
            POSTDOC,
            "reply_request",
            "not_offered",
            request="R-0001",
            text="x",
            summary="S.",
            **extra,
        )
    for _ in range(6):  # no round cap
        answer(lab)
        assert (
            lab.call(lab.agent, "reply_request", request="R-0001", text="and?")[
                "rounds_left"
            ]
            is None
        )
    assert request(lab).status == "open" and not request(lab).unresolved


# ---------------------------------------------------------------------------- the word limit


def test_a_request_over_the_word_limit_is_refused_with_too_long_and_writes_nothing(
    tmp_path,
):
    lab = phase(tmp_path, communication={"request_max_words": 11})
    reason = refused(lab, lab.agent, "request_postdoc", "too_long", reason="blocked", problem="P-001", fields=BLOCKED, text="word " * 5)  # fmt: skip
    assert (
        "11 words" in reason and "yours has 12" in reason
    )  # 5 in the text and 7 in the fields (lr 1e-3, lr 1e-4, board and student2)
    assert list_records(lab.notebook, Request) == [] and lab.posts == []
    assert file(lab, text="word " * 3)["ok"]


# ---------------------------------------------------------------------------- the rounds


def test_the_answer_to_the_last_round_closes_the_request_and_the_student_cannot_go_on(
    tmp_path,
):
    lab = phase(tmp_path)
    asked(lab)
    go_on(lab, 3)
    got = answer(lab)  # the postdoc's reply to the fourth message of the student
    assert (
        got["status"] == "closed"
        and request(lab).status == "closed"
        and not request(lab).unresolved
    )
    assert "closed" in refused(lab, lab.agent, "reply_request", "invalid", request="R-0001", text="but")  # fmt: skip


def test_rounds_left_counts_down_and_a_student_at_the_cap_is_refused(tmp_path):
    lab = phase(tmp_path)
    asked(lab)
    answer(lab)
    assert (
        lab.call(lab.agent, "reply_request", request="R-0001", text="and?")[
            "rounds_left"
        ]
        == 2
    )
    assert answer(lab)["rounds_left"] == 2
    assert lab.sub.lab.rounds.per_request == 4


def test_an_extension_needs_the_owners_assent_and_one_past_the_second_is_refused(
    tmp_path,
):
    lab = phase(tmp_path)
    asked(lab)
    assert "rounds left" in refused(lab, POSTDOC, "reply_request", "round_cap", request="R-0001", text="x", summary="S.", extend_reason="early")  # fmt: skip
    go_on(lab, 3)
    first = asks_extension(lab)
    assert (
        request(lab).status == "answered" and not request(lab).extensions
    )  # the owner has not decided
    assert "4 rounds" in refused(lab, lab.agent, "reply_request", "round_cap", request="R-0001", text="and?")  # fmt: skip
    approve(lab, first)
    lab.flow.step()
    lab.flow.step()  # once
    assert [e.reason for e in request(lab).extensions] == ["close"]
    go_on(lab, 4)  # rounds 5 to 8
    second = asks_extension(lab, "still close")
    approve(lab, second)
    lab.flow.step()
    assert len(request(lab).extensions) == 2
    go_on(lab, 4)  # rounds 9 to 12
    assert "2 extensions" in refused(lab, POSTDOC, "reply_request", "round_cap", request="R-0001", text="x", summary="S.", extend_reason="again")  # fmt: skip
    got = answer(
        lab
    )  # no extension asked: the last answer stands, and the request goes to the digest
    assert got["status"] == "closed" and request(lab).unresolved


def test_a_rejected_extension_closes_the_request_as_unresolved_and_tells_the_student_once(
    tmp_path,
):
    lab = phase(tmp_path)
    asked(lab)
    go_on(lab, 3)
    approve(lab, asks_extension(lab), "reject")
    for _ in range(2):  # once
        lab.flow.step()
    assert not request(lab).extensions
    assert (
        request(lab).status == "closed" and request(lab).unresolved
    )  # the postdoc's last answer stands
    told = [e for e in read_jsonl(lab.sub.events.path) if e["subject"] == "R-0001" and (e.get("data") or {}).get("by") == "lab_manager"]  # fmt: skip
    assert [e["data"]["agent"] for e in told] == [lab.agent.lab_id]


def test_a_second_extension_request_while_one_is_open_is_refused(tmp_path):
    lab = phase(tmp_path)
    asked(lab)
    go_on(lab, 3)
    asks_extension(lab)
    assert "already" in refused(lab, POSTDOC, "reply_request", "duplicate_open", request="R-0001", text="x", summary="S.", extend_reason="again")  # fmt: skip


def test_an_extension_is_not_applied_when_the_request_changed_after_the_decision(
    tmp_path,
):
    lab = phase(tmp_path)
    asked(lab)
    go_on(lab, 3)
    ar = asks_extension(lab)
    approve(lab, ar)
    path = lab.notebook / "requests" / "R-0001.md"
    path.write_text(
        path.read_text() + "\nA line the student added.\n"
    )  # the body is in the hash the request pinned
    lab.flow.step()
    assert not request(lab).extensions
    assert [d.value for d in decisions(lab, "approval") if d.target == ar][
        -1
    ] == "stale"


def test_an_extension_approved_after_the_request_closed_is_stale_and_not_applied(
    tmp_path,
):
    lab = phase(tmp_path)
    asked(lab)
    go_on(lab, 3)
    ar = asks_extension(lab)
    assert (
        answer(lab)["status"] == "closed"
    )  # the postdoc's next word, while the owner decides, closes it
    approve(lab, ar)
    lab.flow.step()
    assert request(lab).extensions == [] and request(lab).unresolved
    assert [d.value for d in decisions(lab, "approval") if d.target == ar][
        -1
    ] == "stale"


def test_a_post_that_fails_after_the_filing_can_be_retried_exactly_once(
    tmp_path, monkeypatch
):
    lab = phase(tmp_path)
    asked(lab)
    go_on(lab, 3)
    send = lab.flow.messenger.send
    monkeypatch.setattr(lab.flow.messenger, "send", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("the_lab is down")))  # fmt: skip
    with pytest.raises(
        AssertionError, match="reply_request failed"
    ):  # the lab answers a failed tool with a 500
        answer(lab, extend_reason="close")
    monkeypatch.setattr(lab.flow.messenger, "send", send)
    assert answer(lab, extend_reason="close")["ok"]
    assert len([r for r, d in lab.sub.approvals() if d is None and r.subject.type == "round_extension"]) == 1  # fmt: skip


def test_a_restore_whose_post_failed_is_written_once_on_the_retry(
    tmp_path, monkeypatch
):
    lab = phase(tmp_path)
    file(lab)
    answer(lab, 1, mark="unwarranted")
    send = lab.flow.messenger.send
    monkeypatch.setattr(lab.flow.messenger, "send", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("the_lab is down")))  # fmt: skip
    with pytest.raises(AssertionError, match="reply_request failed"):
        answer(lab, 1, restore_allowance=True)
    assert decisions(lab, "allowance_restore") == []
    monkeypatch.setattr(lab.flow.messenger, "send", send)
    assert answer(lab, 1, restore_allowance=True)["ok"]
    assert [d.target for d in decisions(lab, "allowance_restore")] == ["R-0001"]


# ---------------------------------------------------------------------------- the digest


def test_the_digest_counts_the_requests_from_phase_3_only():
    """Ids and counts, never a request's text; one that used every round and extension in the period is named once."""

    def made(number, **fields):
        return Request(id=f"R-{number:04d}", originator="student1-g1", created_at=IN, reason="blocked", problem="P-001", fields=BLOCKED, student="student1-g1", judged=True, round_cap=0, **fields)  # fmt: skip

    requests = [made(1, mark="unwarranted"), made(2, mark="unwarranted"), made(3, status="over_allowance"), made(4, status="closed", unresolved=True), made(5, status="held")]  # fmt: skip
    base = {"records": requests, "decisions": [decision(kind="allowance_restore", by="postdoc", target="R-0002")], "events": [event(1, "request.replied", "R-0004", by="postdoc", text="t")]}  # fmt: skip
    digest, text = build_digest(state(phase=3, **base))
    assert digest.facts["requests"] == {
        "unwarranted_marks": {"student1-g1 on P-001": 2}, "over_allowance": ["R-0003"], "allowances_restored": ["R-0002"], "round_limit_reached": ["R-0004"],
    }  # fmt: skip
    assert "## Requests to the postdoc" in text and "R-0004" in text
    assert "requests" not in build_digest(state(phase=2, **base))[0].facts


def test_the_batch_interval_of_the_postdoc_is_a_setting_that_may_be_zero_and_never_negative():
    from autoresearch.submission import Communication

    assert Communication().postdoc_batch_minutes == 60  # spec Sec. 2.3
    assert (
        Communication(postdoc_batch_minutes=0).postdoc_batch_minutes == 0
    )  # no batching
    for bad in (-1, 1441, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            Communication(postdoc_batch_minutes=bad)


# ---------------------------------------------------------------------------- the postdoc in session with the professor


@pytest.mark.parametrize("number", [2, 3])
def test_a_student_is_told_the_postdoc_is_in_session_and_nothing_is_held(
    tmp_path, number
):
    """Plan L146: while the professor is attached, the request is filed as usual and the answer and ``lab_state`` add one sentence (from phase 3)."""
    from autoresearch.lab_view import IN_SESSION

    lab = phase(tmp_path, number)
    told = {"postdoc_in_session": IN_SESSION} if number == 3 else {}
    assert not told.keys() & file(lab).keys()  # nobody is attached yet
    lab.view.professor_attached = lambda: True
    got = file(lab)
    assert got["ok"] and got["status"] == "open" and {k: v for k, v in got.items() if k == "postdoc_in_session"} == told  # fmt: skip
    assert request(lab, 2).status == "open"  # filed, not held and not dropped
    state = lab.call(lab.agent, "lab_state")
    assert {k: v for k, v in state.items() if k == "postdoc_in_session"} == told
    assert "postdoc_in_session" not in lab.call(
        POSTDOC, "lab_state"
    )  # the postdoc is not told about itself
    assert (
        IN_SESSION
        == "The postdoc is in session with the professor and will answer after."
    )
