"""Finishing a problem (D-279): the postdoc's ``finish_problem`` request, the professor's approval, and what a finished problem refuses.

An approved closing report ends one approach (D-050), never the problem; ``Submission.closed_problems`` reads the approved
``problem_finished`` requests only. The tools are called through the real handler of ``make_phase1``: P-001, A-001 and student1-g1
with a share of 5 node-hours and 50 trials, a pool of 10 node-hours.
"""

from __future__ import annotations

import pytest
from autoresearch.durable import read_jsonl
from autoresearch.pings import EVENTS
from autoresearch.records import ApprovalRequest, append_decision, read_state_json

from helpers import approve, finish_problem, make_phase1
from test_console import Rig, form_hash
from test_flow_tools import APPROACH, PEER, POSTDOC, decisions, refused


def mark(lab, report, value="approved_by_professor", **fields):
    """Write a report of P-001 (a closing one unless ``fields`` say otherwise) and the professor's mark on it."""
    lab.write_report(report, **{"stage": "close", **fields})
    by, extra = (
        ("postdoc", {"verdict": "good"})
        if value == "accepted_by_postdoc"
        else ("professor", {"reason": "r"})
    )
    append_decision(lab.decisions, kind="mark", by=by, target=report, value=value, record_sha256="a" * 64, **extra)  # fmt: skip


def file(lab, reports=("RP-050",), **fields):
    """Call ``finish_problem`` as the postdoc."""
    return lab.call(POSTDOC, "finish_problem", **{"problem": "P-001", "reports": list(reports), "reason": "done", **fields})  # fmt: skip


def test_an_approved_closing_report_alone_does_not_close_a_problem(tmp_path):
    lab = make_phase1(tmp_path)
    mark(lab, "RP-050")
    assert lab.sub.closed_problems() == set()


def test_finish_problem_files_the_request_and_the_professor_is_pinged_urgently(
    tmp_path,
):
    lab = make_phase1(tmp_path)
    mark(lab, "RP-050")
    assert file(lab, reason="nothing further is worth trying") == {
        "ok": True,
        "approval": "AR-0001",
    }
    request = read_state_json(
        lab.private / "state" / "approvals" / "AR-0001.json", ApprovalRequest
    )
    assert (request.requested_by, request.note) == (
        "postdoc",
        "nothing further is worth trying",
    )
    assert (request.subject.type, request.subject.target, request.subject.change) == ("problem_finished", "P-001", {"reports": ["RP-050"]})  # fmt: skip
    [event] = [
        e for e in read_jsonl(lab.sub.events.path) if e["event"] == "approval.needed"
    ]
    assert event["subject"] == "AR-0001" and EVENTS["approval.needed"][:2] == ("professor", True)  # the urgent ping of a finished problem is the one of every approval  # fmt: skip
    assert lab.sub.closed_problems() == set()  # not before the professor decides


def test_finish_problem_refuses_what_is_not_a_finished_problem(tmp_path):
    lab = make_phase1(tmp_path)
    mark(lab, "RP-050")
    mark(lab, "RP-051", stage="screen")
    mark(lab, "RP-052", problem="P-002")
    mark(lab, "RP-053", value="accepted_by_postdoc")
    mark(lab, "RP-054", value="rejected_by_professor")
    refused(
        lab,
        POSTDOC,
        "finish_problem",
        "not_found",
        problem="P-009",
        reports=["RP-050"],
        reason="r",
    )
    refused(
        lab,
        POSTDOC,
        "finish_problem",
        "not_found",
        problem="P-001",
        reports=["RP-090"],
        reason="r",
    )
    refused(
        lab,
        POSTDOC,
        "finish_problem",
        "invalid",
        problem="P-001",
        reports=[],
        reason="r",
    )
    for report in (
        "RP-051",
        "RP-052",
        "RP-053",
        "RP-054",
    ):  # a screen report, another problem's, one not approved, one rejected
        assert report in refused(lab, POSTDOC, "finish_problem", "invalid", problem="P-001", reports=["RP-050", report], reason="r")  # fmt: skip
    refused(
        lab,
        lab.agent,
        "finish_problem",
        "role",
        problem="P-001",
        reports=["RP-050"],
        reason="r",
    )
    assert not list((lab.private / "state" / "approvals").glob("AR-*.json"))
    assert file(lab)["ok"]
    refused(
        lab,
        POSTDOC,
        "finish_problem",
        "duplicate_open",
        problem="P-001",
        reports=["RP-050"],
        reason="r",
    )


def test_an_approval_closes_the_problem_and_a_rejection_or_send_back_does_not(tmp_path):
    lab = make_phase1(tmp_path)
    mark(lab, "RP-050")
    for value in ("reject", "send_back"):
        approve(lab, file(lab)["approval"], value)
        assert lab.sub.closed_problems() == set()  # and the postdoc may file again
    approve(lab, file(lab)["approval"])
    assert lab.sub.closed_problems() == {"P-001"}
    refused(
        lab,
        POSTDOC,
        "finish_problem",
        "invalid",
        problem="P-001",
        reports=["RP-050"],
        reason="again",
    )
    lab.flow.step()  # no step carries out a request of this type
    assert decisions(lab, "pool_extension") == []


def test_a_finished_problem_refuses_a_raised_share_and_a_new_approach_note_but_allows_a_lowered_share(
    tmp_path,
):
    lab = make_phase1(tmp_path)  # student1 holds 5 node-hours and 50 trials
    raised = {"problem": "P-001", "student": PEER.lab_id, "node_hours": 1, "trials": 1}
    assert lab.call(POSTDOC, "allocate_budget", **raised)["ok"]  # open before
    finish_problem(lab)
    assert "finished" in refused(
        lab, POSTDOC, "allocate_budget", "invalid", **{**raised, "node_hours": 2}
    )
    assert "finished" in refused(lab, POSTDOC, "allocate_budget", "invalid", **{**raised, "student": "student1-g1", "node_hours": 6, "trials": 50})  # fmt: skip
    assert lab.call(POSTDOC, "allocate_budget", **{**raised, "student": "student1-g1", "node_hours": 4, "trials": 40})["ok"]  # fmt: skip
    assert "finished" in refused(
        lab, lab.agent, "write_approach_note", "invalid", **APPROACH
    )
    assert lab.call(lab.agent, "amend_approach", approach="A-001", text="a smaller step", reason="r")["ok"]  # an approach already running is left alone  # fmt: skip


@pytest.mark.parametrize("who", ["professor", "stand_in"])
def test_the_two_consoles_show_and_decide_a_finish_request(tmp_path, who):
    lab = make_phase1(tmp_path)
    rig = Rig(tmp_path, who, lab=lab)
    assert rig.login().status_code == 303
    ident = finish_problem(lab, decision=None)
    page = rig.get("/needs").text
    assert (
        f"{ident}: problem_finished P-001" in page
        and "RP-9001" in page
        and "the question is answered" in page
    )
    assert rig.act("/approval", request=ident, sha256=form_hash(rig, ident), button="approve").status_code == 200  # fmt: skip
    assert (
        lab.sub.closed_problems() == {"P-001"}
        and rig.decisions("approval")[0].by == who
    )
