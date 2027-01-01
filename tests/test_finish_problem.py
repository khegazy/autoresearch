"""Finishing a problem (D-279): the postdoc's ``finish_problem`` request, the professor's approval, and what a finished problem refuses.

An approved closing report ends one approach (D-050), never the problem; ``Submission.closed_problems`` reads the approved
``problem_finished`` requests only. The tools are called through the real handler of ``make_phase1``: P-001, A-001 and student1-g1
with a share of 5 node-hours and 50 trials, a pool of 10 node-hours.
"""

from __future__ import annotations

import re

import pytest
from autoresearch.durable import read_jsonl
from autoresearch.graduation import graduation_report
from autoresearch.pings import EVENTS
from autoresearch.records import (
    Approach,
    ApprovalRequest,
    Request,
    Subject,
    append_decision,
    find_record,
    list_records,
    read_state_json,
)

from helpers import approve, finish_problem, make_phase1
from test_baseline import make_p2
from test_console import Rig, approval, form_hash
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
    mark(lab, "RP-054", value="sent_back_by_professor", stage="full")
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
    ):  # a screen report, another problem's, one the postdoc accepted, one sent back: none ended an approach
        assert "ended an approach" in refused(lab, POSTDOC, "finish_problem", "invalid", problem="P-001", reports=["RP-050", report], reason="r")  # fmt: skip
    assert "once" in refused(lab, POSTDOC, "finish_problem", "invalid", problem="P-001", reports=["RP-050", "RP-050"], reason="r")  # fmt: skip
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


def test_a_finished_problem_refuses_a_new_approach_note_and_leaves_the_approaches_under_way(
    tmp_path,
):
    lab = make_phase1(tmp_path)  # student1 holds 5 node-hours and 50 trials
    before = lab.call(lab.agent, "lab_state")["problems"]
    assert [p["finished"] for p in before] == [False]
    finish_problem(lab)
    assert [p["finished"] for p in lab.call(lab.agent, "lab_state")["problems"]] == [
        True
    ]  # a student can see it
    reason = refused(lab, lab.agent, "write_approach_note", "invalid", **APPROACH)
    assert "finished" in reason and "another problem" in reason
    share = {"problem": "P-001", "node_hours": 6, "trials": 60}
    assert lab.call(POSTDOC, "allocate_budget", student="student1-g1", **share)[
        "ok"
    ]  # a raised share is not refused
    assert lab.call(POSTDOC, "allocate_budget", student=PEER.lab_id, node_hours=1, trials=1, problem="P-001")["ok"]  # fmt: skip
    assert lab.call(lab.agent, "amend_approach", approach="A-001", text="a smaller step", reason="r")["ok"]  # an approach under way is left alone  # fmt: skip


def test_a_handed_approach_on_a_finished_problem_can_go_on(tmp_path):
    """A replaced student's running approach goes to its successor, which needs a share of the finished problem from ``allocate_budget``."""
    lab = make_phase1(tmp_path)
    finish_problem(lab)
    lab.agent_states[lab.agent.lab_id] = "replaced"
    lab.agent_states["student1-g2"] = "running"
    assert "allocate_budget" in lab.flow.close_replaced(lab.agent.lab_id, "student1-g2")
    assert lab.call(POSTDOC, "allocate_budget", problem="P-001", student="student1-g2", node_hours=1, trials=1)["ok"]  # fmt: skip


def test_a_problem_whose_only_approach_was_rejected_can_be_finished(tmp_path):
    lab = make_phase1(tmp_path)
    mark(
        lab, "RP-054", value="rejected_by_professor", stage="full"
    )  # a rejected report ends its approach (``approach_ends``)
    assert file(lab, reports=("RP-054",))["ok"]


def test_a_stop_is_not_a_report_that_finish_problem_accepts(tmp_path):
    """D-283: a stop ends an approach but names no report, so the request cannot list it, and a stopped approach's other reports do not count either."""
    lab = make_phase1(tmp_path)
    mark(
        lab, "RP-050", value="accepted_by_postdoc", stage="full"
    )  # a report of A-001, not an ending one
    append_decision(lab.decisions, kind="approach_stop", by="professor", target="A-001", value={"node_hours_milli": 0, "trials": 0}, reason="r")  # fmt: skip
    assert "ended an approach" in refused(lab, POSTDOC, "finish_problem", "invalid", problem="P-001", reports=["RP-050"], reason="done")  # fmt: skip


def test_a_note_proposed_before_the_finish_is_not_agreed_after_it_and_the_step_abandons_it(
    tmp_path,
):
    lab = make_phase1(tmp_path)
    note = lab.call(lab.agent, "write_approach_note", **APPROACH)["approach"]
    finish_problem(lab)
    assert f"{note} does not start" in refused(lab, POSTDOC, "agree_approach", "invalid", approach=note, decision="agreed")  # fmt: skip
    assert lab.call(
        POSTDOC, "agree_approach", approach=note, decision="object", reason="r"
    )["ok"]  # an objection stays allowed
    lab.flow.step()  # at once, without the objection turns
    approach = find_record(lab.notebook, Approach, note)[0]
    assert approach.status == "abandoned" and approach.amendments[-1].text == f"P-001 was finished before {note} was agreed, so it is abandoned"  # fmt: skip
    assert [r.status for r in list_records(lab.notebook, Request) if r.fields.get("approach") == note] == ["closed"]  # fmt: skip
    [told] = [e for e in read_jsonl(lab.sub.events.path) if e["event"] == "request.replied" and e["subject"] == note and e["data"]["by"] == "lab_manager"]  # fmt: skip
    assert (
        told["data"]["agent"] == lab.agent.lab_id
        and "another problem" in told["summary"]
    )  # the student is told
    assert decisions(lab, "method_disagreement") == [] and not [e for e in read_jsonl(lab.sub.events.path) if e["event"] == "method.disagreement"]  # fmt: skip


def test_a_note_on_an_open_problem_still_follows_the_normal_window(tmp_path):
    lab = make_phase1(tmp_path)
    note = lab.call(lab.agent, "write_approach_note", **APPROACH)["approach"]
    lab.flow.step()
    assert find_record(lab.notebook, Approach, note)[0].status == "proposed"
    for _ in range(2):
        lab.route(POSTDOC, "GET", "/lab/v1/hooks/stop")
    lab.flow.step()
    assert (
        find_record(lab.notebook, Approach, note)[0].status == "student_choice_stands"
    )
    assert told(lab, note) == [{"agent": lab.agent.lab_id, "by": "lab_manager"}]  # the student is told once, with no finish request  # fmt: skip
    lab.flow.step()
    assert len(told(lab, note)) == 1


def held_note(lab, objected: bool) -> tuple[str, str]:
    """Propose a note, let the postdoc object if ``objected``, open a finish request of P-001 and run the step after the two postdoc turns of the window; return the note and the request ids."""
    note = lab.call(lab.agent, "write_approach_note", **APPROACH)["approach"]
    if objected:
        assert lab.call(POSTDOC, "agree_approach", approach=note, decision="object", reason="r")["ok"]  # fmt: skip
    request = finish_problem(lab, decision=None)
    for _ in range(2):
        lab.route(POSTDOC, "GET", "/lab/v1/hooks/stop")
    lab.flow.step()
    return note, request


def told(lab, note: str) -> list[dict]:
    """Return the ``data`` of the ``request.replied`` events the lab manager addressed about ``note``: what wakes its student."""
    return [e["data"] for e in read_jsonl(lab.sub.events.path) if e["event"] == "request.replied" and e["subject"] == note and e["data"]["by"] == "lab_manager"]  # fmt: skip


def disagreements(lab) -> int:
    """Count the ``method_disagreement`` decisions and ``method.disagreement`` events."""
    return len(decisions(lab, "method_disagreement")) + len([e for e in read_jsonl(lab.sub.events.path) if e["event"] == "method.disagreement"])  # fmt: skip


@pytest.mark.parametrize("objected", [False, True])
def test_an_open_finish_request_holds_the_window_of_a_proposed_note_and_an_approval_abandons_it(tmp_path, objected):  # fmt: skip
    """D-286: past its two postdoc turns the note stays proposed, with no disagreement written, while the request is open; the approval then abandons it."""
    lab = make_phase1(tmp_path)
    note, request = held_note(lab, objected)
    assert find_record(lab.notebook, Approach, note)[0].status == "proposed" and disagreements(lab) == 0  # fmt: skip
    lab.flow.step()  # held again at every step
    assert find_record(lab.notebook, Approach, note)[0].status == "proposed"
    approve(lab, request)
    lab.flow.step()
    assert find_record(lab.notebook, Approach, note)[0].status == "abandoned" and disagreements(lab) == 0  # fmt: skip


@pytest.mark.parametrize("value", ["reject", "send_back"])
@pytest.mark.parametrize("objected", [False, True])
def test_after_a_rejection_or_send_back_the_held_window_expires_as_before(tmp_path, objected, value):  # fmt: skip
    """D-286: the hold ends with the decision; at the next step the note stands, and a disagreement is written only if the postdoc objected."""
    lab = make_phase1(tmp_path)
    note, request = held_note(lab, objected)
    assert find_record(lab.notebook, Approach, note)[0].status == "proposed"  # held while the request is open  # fmt: skip
    approve(lab, request, value)
    lab.flow.step()
    assert find_record(lab.notebook, Approach, note)[0].status == "student_choice_stands"  # fmt: skip
    assert len(decisions(lab, "method_disagreement")) == objected and disagreements(lab) == 2 * objected  # fmt: skip


def test_a_student_whose_note_is_held_may_rest_and_is_held_no_more_after_a_rejection(
    tmp_path,
):
    """D-286: the postdoc objected and the window is held, so the student cannot act; the Stop gate must not block it 8 times and let it go over and over. Its approach A-001 is given to a peer first, so that no ended approach of the student asks it for a handoff note."""
    lab = make_phase1(tmp_path)
    lab.flow.rewrite(find_record(lab.notebook, Approach, "A-001")[0].model_copy(update={"student": PEER.lab_id}))  # fmt: skip
    note, request = held_note(lab, objected=True)
    stops = [
        lab.route(lab.agent, "GET", "/lab/v1/hooks/stop")[1]["decision"]
        for _ in range(10)
    ]
    assert stops == ["allow"] * 10 and not [e for e in read_jsonl(lab.sub.events.path) if e["event"] == "agent.stop_gate_exhausted"]  # fmt: skip
    approve(lab, request, "reject")
    lab.flow.step()
    assert (
        find_record(lab.notebook, Approach, note)[0].status == "student_choice_stands"
    )
    assert told(lab, note) == [{"agent": lab.agent.lab_id, "by": "lab_manager"}]  # the expiry wakes the resting student, once  # fmt: skip
    lab.flow.step()
    assert len(told(lab, note)) == 1
    assert lab.route(lab.agent, "GET", "/lab/v1/hooks/stop")[1]["decision"] == "block"  # not held any more: it goes on with its approach  # fmt: skip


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


def shown(page: str) -> str:
    """The text of an HTML page as a person reads it: tags replaced by a space."""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page))


@pytest.mark.parametrize("who", ["professor", "stand_in"])
def test_the_finish_request_says_what_approving_does_and_the_pages_show_the_problem_finished(tmp_path, who):  # fmt: skip
    """D-280: the request carries the lab's sentence (not for another type); once approved, every page that lists the problem says so."""
    lab = make_phase1(tmp_path)
    rig = Rig(tmp_path, who, lab=lab)
    assert rig.login().status_code == 303
    pages = ("/", "/plan", "/experiments", "/experiments/P-001", "/experiments/A-001", "/students/student1-g1")  # fmt: skip
    ident = finish_problem(lab, decision=None)
    needs = shown(rig.get("/needs").text)
    assert "Approving finishes this problem: no new approach is taken on it, the approaches under way go on to their end, and the decision cannot be taken back." in needs  # fmt: skip
    assert all("P-001 (finished)" not in shown(rig.get(path).text) for path in pages)
    approve(lab, ident)
    assert "cannot be taken back" not in shown(
        rig.get("/needs").text
    )  # a decided request is no longer listed
    assert all(re.search(r"P-001 \(finished\)|\(lab runs\) problem finished", shown(rig.get(path).text)) for path in pages), [p for p in pages if "finished)" not in shown(rig.get(p).text)]  # fmt: skip


def test_a_request_of_another_type_carries_no_finish_sentence(tmp_path):
    lab = make_phase1(tmp_path)
    rig = Rig(tmp_path, "professor", lab=lab)
    assert rig.login().status_code == 303
    approval(lab)
    assert "Approving finishes" not in shown(rig.get("/needs").text)


def test_a_second_decision_on_a_finish_request_is_refused_and_the_problem_stays_finished(
    tmp_path,
):
    lab = make_phase1(tmp_path)
    rig = Rig(tmp_path, "professor", lab=lab)
    assert rig.login().status_code == 303
    ident = finish_problem(lab)
    got = rig.act("/approval", request=ident, sha256=lab.sub.approvals()[0][0].sha256, button="reject", reason="undo")  # fmt: skip
    assert got.status_code == 409 and lab.sub.closed_problems() == {"P-001"}


def test_the_g6_row_agrees_with_closed_problems_on_duplicates_send_back_and_a_later_stale_entry(tmp_path):  # fmt: skip
    """D-280: the report and the lab apply one rule (``finished_problems``)."""
    lab = make_p2(tmp_path, methods={}, noise_seeds=4)

    def g6() -> str:
        text = graduation_report(lab.notebook, lab.private / "state", None, "test-lab").read_text()  # fmt: skip
        return next(row for row in text.splitlines() if row.startswith("| G6"))

    def ask(target: str) -> str:
        return lab.sub.file_approval("postdoc", Subject(type="problem_finished", target=target, base="0" * 64, change={"reports": ["RP-001"]}))  # fmt: skip

    first, second = ask("P-001"), ask("P-001")
    approve(lab, first)
    approve(lab, second)
    approve(lab, ask("P-002"), "send_back")
    assert lab.sub.closed_problems() == {"P-001"} and "1 problem finished (P-001)" in g6()  # fmt: skip
    for ident in (
        first,
        second,
    ):  # a later lab entry on the same request replaces the approval
        append_decision(lab.decisions, kind="approval", by="lab_manager", target=ident, value="stale", reason="x", request_sha256="0" * 64)  # fmt: skip
    assert lab.sub.closed_problems() == set() and "no problem finished" in g6()
