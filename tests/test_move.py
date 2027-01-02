"""Moving a student to another problem (phase 3; spec Sec. 5.2 ``propose_move`` and ``answer_move``; R5-29, D-048).

The lab is :func:`test_flow_tools.lab_with` at ``lab.phase`` 3 with a second problem ``P-002``. ``student1-g1`` has the agreed approach ``A-001``
on ``P-001`` and a share of 5 node-hours and 50 trials there; ``student2-g1`` has no approach.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from autoresearch.digest import write_digest
from autoresearch.durable import read_jsonl
from autoresearch.lab_tools import Refusal
from autoresearch.records import (
    Approach,
    Digest,
    Handoff,
    Move,
    Problem,
    append_decision,
    list_records,
    write_record,
)
from autoresearch.submission import SubmitTrial

from helpers import SUBMISSION_LAB, end_job, finish_problem
from test_flow_tools import (
    APPROACH,
    BLOCKED,
    NOTE,
    PEER,
    POSTDOC,
    candidate,
    lab_with,
    refused,
)
from test_lab_view import news

STUDENT = "student1-g1"
REASON = "P-002 cannot go on until the loss of P-001 is solved"


def moving(tmp_path, ended=True, phase=3):
    """A lab at ``phase`` with ``P-002`` ready; ``A-001`` is ended by a report the professor rejected unless ``ended`` is false."""
    lab = lab_with(
        tmp_path, lab_changes={"lab": {**SUBMISSION_LAB["lab"], "phase": phase}}
    )
    first = lab.sub.find(Problem, "P-001")[0]
    write_record(lab.notebook, first.model_copy(update={"id": "P-002"}))
    lab.sub.ready |= {"P-001", "P-002"}  # the opening runs are over (spec Sec. 5.5.5)
    if ended:
        lab.write_report(
            "RP-001", stage="screen"
        )  # a rejected report ends the approach and leaves its problem open (a closing report would close it)
        append_decision(lab.decisions, kind="mark", by="professor", target="RP-001", value="rejected_by_professor", record_sha256="a" * 64, reason="r")  # fmt: skip
    return lab


def propose(lab, **change):
    return lab.call(
        POSTDOC,
        "propose_move",
        **{"student": STUDENT, "to_problem": "P-002", "reason": REASON, **change},
    )


def answer(
    lab, decision="accept", move="MV-0001", agent=None, reason="I can help there"
):
    return lab.call(
        agent or lab.agent, "answer_move", move=move, decision=decision, reason=reason
    )


def problem_moves(lab):
    return [
        d
        for d in lab.sub.decisions.path.read_text().splitlines()
        if '"problem_move"' in d
    ]


def share(lab, problem="P-001", student=STUDENT):
    return lab.sub.allocations(problem).get(student)


# ----------------------------------------------------------------------------- propose_move


def test_a_proposal_writes_a_move_and_tells_the_student_with_the_reason(tmp_path):
    lab = moving(tmp_path)
    assert propose(lab) == {"ok": True, "move": "MV-0001"}
    [move] = list_records(lab.notebook, Move)
    assert (move.student, move.to_problem, move.status, move.originator) == (
        STUDENT,
        "P-002",
        "open",
        "postdoc",
    )
    [line] = news(lab)["text"].splitlines()[-1:]
    assert (
        "move.proposed MV-0001" in line and REASON in line
    )  # the postdoc's reason reaches the student
    assert "move.proposed" not in news(lab, PEER)["text"]  # a peer is not told
    view = lab.call(lab.agent, "lab_state")
    assert [m["move"] for m in view["moves"]] == ["MV-0001"] and view["moves"][0][
        "to_problem"
    ] == "P-002"
    assert not lab.call(PEER, "lab_state")["moves"]


def test_a_move_is_refused_while_an_approach_is_in_progress_and_allowed_when_it_ended(
    tmp_path,
):
    lab = moving(tmp_path, ended=False)
    assert "A-001 in progress" in refused(lab, POSTDOC, "propose_move", "invalid", student=STUDENT, to_problem="P-002", reason=REASON)  # fmt: skip
    lab.write_report(
        "RP-001", stage="screen"
    )  # a screening report the professor rejected ends the approach too
    append_decision(lab.decisions, kind="mark", by="professor", target="RP-001", value="rejected_by_professor", record_sha256="a" * 64, reason="r")  # fmt: skip
    assert propose(lab)["ok"]


def test_the_other_refusals_of_a_proposal(tmp_path):
    lab = moving(tmp_path)
    refused(
        lab,
        POSTDOC,
        "propose_move",
        "invalid",
        student=STUDENT,
        to_problem="P-001",
        reason=REASON,
    )  # its own problem
    refused(
        lab,
        POSTDOC,
        "propose_move",
        "not_found",
        student=STUDENT,
        to_problem="P-009",
        reason=REASON,
    )
    refused(
        lab,
        POSTDOC,
        "propose_move",
        "invalid",
        student="postdoc",
        to_problem="P-002",
        reason=REASON,
    )  # not a student
    lab.agent_states["student2-g1"] = "replaced"
    refused(
        lab,
        POSTDOC,
        "propose_move",
        "invalid",
        student="student2-g1",
        to_problem="P-002",
        reason=REASON,
    )
    refused(lab, lab.agent, "propose_move", "role", student=STUDENT, to_problem="P-002", reason=REASON)  # only the postdoc proposes  # fmt: skip
    finish_problem(lab, "P-002")
    assert "is closed" in refused(lab, POSTDOC, "propose_move", "invalid", student=STUDENT, to_problem="P-002", reason=REASON)  # the professor closed P-002  # fmt: skip
    assert not list_records(lab.notebook, Move)


def test_one_open_proposal_for_each_student(tmp_path):
    lab = moving(tmp_path)
    assert propose(lab)["ok"]
    assert "MV-0001" in refused(lab, POSTDOC, "propose_move", "invalid", student=STUDENT, to_problem="P-002", reason="again")  # fmt: skip
    assert answer(lab, "decline")["ok"]
    assert propose(lab)["move"] == "MV-0002"  # answered: a new one may follow


# ----------------------------------------------------------------------------- answer_move


def in_flight(lab):
    """The student submits one trial and it runs (as ``test_budget_return``): its charge is not final until the job ends."""
    lab.sub.submit_trial(lab.agent, SubmitTrial(template="poisson", seeds=[0], approach="A-001"))  # fmt: skip
    lab.sub.step()
    lab.api.set("e1", "running", slurm_job_id="42", slurm_state="RUNNING")
    lab.sub.step()


def test_an_accept_leaves_the_old_problem_and_the_lab_returns_the_unspent_share_when_the_trials_end(tmp_path):  # fmt: skip
    lab = moving(tmp_path)
    in_flight(lab)
    propose(lab)
    assert answer(lab) == {"ok": True, "move": "MV-0001", "decision": "accept", "next": "write the handoff note for A-001 now, with write_handoff (one note for each problem you leave); a fresh student takes your place afterwards"}  # fmt: skip
    [decision] = problem_moves(lab)
    assert '"value":"accept"' in decision.replace(" ", "") and "MV-0001" in decision and "I can help there" in decision and "lab_manager" in decision  # fmt: skip
    [move] = list_records(lab.notebook, Move)
    assert (move.status, move.left) == ("accepted", ["P-001"])
    lab.flow.step()
    assert share(lab) == {"problem": "P-001", "node_hours_milli": 5000, "trials": 50}  # a trial of the student is still in flight (D-256)  # fmt: skip
    end_job(lab, "e1")
    for _ in range(5):
        lab.sub.step()
    used, count = lab.sub.spent(student=STUDENT, problem="P-001")
    assert count == 1 and used > 0
    lab.flow.step()
    assert share(lab) == {"problem": "P-001", "node_hours_milli": used, "trials": count}  # the unspent part is back in the pool  # fmt: skip
    [news_] = [e for e in read_jsonl(lab.sub.events.path) if e["event"] == "budget.allocated" and e["data"]["agent"] == "postdoc"]  # fmt: skip
    assert "moved away from P-001: the lab lowered its share" in news_["summary"] and f"{(5000 - used) / 1000:.3f} node-hours and 49 trials" in news_["summary"]  # fmt: skip
    lab.flow.step()  # repeating changes nothing
    assert len([d for d in lab.sub.decisions.path.read_text().splitlines() if '"budget_allocation"' in d and "lab_manager" in d]) == 1  # fmt: skip
    [told] = [
        e for e in read_jsonl(lab.sub.events.path) if e["event"] == "move.answered"
    ]
    assert told["data"]["agent"] == "postdoc" and "allocate" in told["summary"]
    # the next intent is on the new problem: not on the old one, and on the new one only once the postdoc gave a share
    intent = {"text": "a new idea", "problem": "P-001", "method_family": "pinn", "component_changed": "loss", "data_used": "none", "links": []}  # fmt: skip
    assert "write the handoff note for A-001 first" in refused(lab, lab.agent, "post_intent", "invalid", **intent)  # the owed note comes before anything  # fmt: skip
    refused(
        lab, lab.agent, "post_intent", "invalid", **{**intent, "problem": "P-002"}
    )  # no share yet
    assert lab.call(POSTDOC, "allocate_budget", problem="P-002", student=STUDENT, node_hours=2, trials=10)["ok"]  # fmt: skip
    assert "write the handoff note for A-001 first" in refused(lab, lab.agent, "post_intent", "invalid", **{**intent, "problem": "P-002"})  # the note for the problem left comes first; the kept-session test goes on from there  # fmt: skip
    assert lab.sub.allocations("P-002")[STUDENT]["trials"] == 10 and share(lab)["trials"] == count  # one pool does not feed the other  # fmt: skip


def test_no_trial_runs_on_a_left_problem_so_the_share_settles_once_the_flight_ends(tmp_path):  # fmt: skip
    lab = moving(tmp_path)
    in_flight(lab)
    propose(lab)
    answer(lab)
    call = SubmitTrial(template="poisson", seeds=[1], approach="A-001")
    with pytest.raises(Refusal, match="moved away from P-001"):
        lab.sub.submit_trial(lab.agent, call)  # refused while the first trial is still in flight, and the share is still whole  # fmt: skip
    assert share(lab)["trials"] == 50 and len(lab.sub.runs) == 1
    end_job(lab, "e1")
    for _ in range(5):
        lab.sub.step()
    with pytest.raises(Refusal, match="moved away"):
        lab.sub.submit_trial(lab.agent, call)
    lab.flow.step()
    assert share(lab)["trials"] == 1  # settled: nothing new kept the student busy


def test_a_student_that_moved_away_is_refused_new_work_on_the_problem_it_left(tmp_path):
    lab = moving(tmp_path)
    propose(lab)
    answer(lab)
    assert "moved away" in refused(lab, lab.agent, "write_approach_note", "invalid", **{**APPROACH, "problem": "P-001"})  # fmt: skip
    refused(lab, lab.agent, "request_postdoc", "invalid", reason="blocked", problem="P-001", fields=BLOCKED, text="help")  # fmt: skip
    assert "moved away" in refused(lab, POSTDOC, "allocate_budget", "invalid", problem="P-001", student=STUDENT, node_hours=6, trials=60)  # a share there may only be lowered  # fmt: skip
    assert lab.call(POSTDOC, "allocate_budget", problem="P-001", student=STUDENT, node_hours=1, trials=5)["ok"]  # fmt: skip


def test_the_reasons_are_masked_where_they_are_stored_and_shown(tmp_path):
    lab = moving(tmp_path)
    propose(lab, reason="as H-000123 showed, P-002 first")
    answer(lab, "decline", reason="my run L-000007 says otherwise")
    [move] = list_records(lab.notebook, Move)
    assert "H-000123" not in move.reason and "<hidden>" in move.reason
    assert (
        "L-000007" not in problem_moves(lab)[0] and "<hidden>" in problem_moves(lab)[0]
    )
    for e in read_jsonl(lab.sub.events.path):
        assert "H-000123" not in str(e) and "L-000007" not in str(e)
    assert "H-000123" not in str(lab.call(lab.agent, "lab_state")) and "H-000123" not in news(lab)["text"]  # fmt: skip


def test_a_decline_stands_leaves_the_share_alone_and_the_digest_lists_it(tmp_path):
    lab = moving(tmp_path)
    propose(lab)
    before = share(lab)
    assert answer(lab, "decline", reason="my approach needs more time on P-001")["ok"]
    assert share(lab) == before and [
        m.status for m in list_records(lab.notebook, Move)
    ] == ["declined"]
    assert '"value":"decline"' in problem_moves(lab)[0].replace(" ", "")
    intent = {"text": "again", "problem": "P-001", "method_family": "pinn", "component_changed": "loss", "data_used": "none", "links": []}  # fmt: skip
    assert lab.call(lab.agent, "post_intent", **intent)[
        "ok"
    ]  # still on its own problem
    digest, text = lab.sub.find(
        Digest,
        write_digest(lab.sub, lambda: [], datetime.now(UTC) + timedelta(hours=1)),
    )
    assert digest.facts["moves"] == {"MV-0001": f"{STUDENT} to P-002: declined"}
    assert "MV-0001 (student1-g1 to P-002: declined)" in text and "my approach" not in text  # ids only, never the reason  # fmt: skip
    [told] = [
        e for e in read_jsonl(lab.sub.events.path) if e["event"] == "move.answered"
    ]
    assert (
        told["summary"].startswith(f"{STUDENT} declined the move to P-002")
        and "allocate" not in told["summary"]
    )


def test_a_student_answers_only_its_own_open_proposal_once(tmp_path):
    lab = moving(tmp_path)
    propose(lab)
    assert "no move MV-0001" in refused(lab, PEER, "answer_move", "not_found", move="MV-0001", decision="accept", reason="mine now")  # fmt: skip
    refused(
        lab,
        lab.agent,
        "answer_move",
        "not_found",
        move="MV-0009",
        decision="accept",
        reason="x",
    )
    refused(
        lab,
        POSTDOC,
        "answer_move",
        "role",
        move="MV-0001",
        decision="accept",
        reason="x",
    )
    assert (
        not problem_moves(lab) and list_records(lab.notebook, Move)[0].status == "open"
    )
    assert answer(lab, "decline")["ok"]
    assert "answered already" in refused(lab, lab.agent, "answer_move", "invalid", move="MV-0001", decision="accept", reason="x")  # fmt: skip
    assert len(problem_moves(lab)) == 1


def test_an_accept_is_refused_if_an_approach_was_started_after_the_proposal(tmp_path):
    lab = moving(tmp_path)
    propose(lab)
    first = lab.sub.find(Approach, "A-001")[0]
    write_record(
        lab.notebook,
        first.model_copy(update={"id": "A-002", "branch": "idea/2", "claim": "c2"}),
    )
    assert "A-002 in progress" in refused(lab, lab.agent, "answer_move", "invalid", move="MV-0001", decision="accept", reason="x")  # fmt: skip
    assert answer(lab, "decline")["ok"]  # declining is always possible


def test_a_student_that_moved_away_may_move_back_and_owes_no_second_note_for_old_work(tmp_path):  # fmt: skip
    lab = moving(tmp_path)
    assert lab.call(POSTDOC, "set_waiting", **WAIT)[
        "ok"
    ]  # so it keeps its session after the note
    propose(lab)
    answer(lab)
    assert lab.call(POSTDOC, "allocate_budget", problem="P-002", student=STUDENT, node_hours=2, trials=10)["ok"]  # fmt: skip
    assert "P-001" not in lab.view.working_on(STUDENT)
    # while the note is owed: no further proposal, and no approach note from an intent it posted before
    assert "is writing the handoff note it owes after MV-0001" in refused(lab, POSTDOC, "propose_move", "invalid", student=STUDENT, to_problem="P-001", reason=REASON)  # fmt: skip
    assert "write the handoff note for A-001 first" in refused(lab, lab.agent, "write_approach_note", "invalid", **{**APPROACH, "problem": "P-002"})  # fmt: skip
    assert lab.call(lab.agent, "write_handoff", approach="A-001", **NOTE)["ok"]
    assert "not a problem you work on" in refused(lab, lab.agent, "post_intent", "invalid", **{**INTENT, "problem": "P-001"})  # fmt: skip
    got = propose(lab, to_problem="P-001")
    assert got.get("move") == "MV-0002", got  # P-001 is no longer its problem
    assert answer(lab, move="MV-0002")["ok"]
    assert "P-001" in lab.view.working_on(
        STUDENT
    )  # P-001 is its problem again, and P-002 is left
    # the old report that ended A-001 is no reason to rest, and its note is not written twice
    assert lab.view.stop(lab.agent)["decision"] == "block"
    assert "the handoff note for A-001 is written" in refused(lab, lab.agent, "write_handoff", "invalid", approach="A-001", **NOTE)  # fmt: skip
    assert {e["approach"]: e["task"] for e in lab.view.student_view(STUDENT)["approaches"]}["A-001"] == "done; you moved to another problem"  # its own view does not ask for the note again  # fmt: skip
    # away again: nothing is owed for A-001
    assert propose(lab).get("move") == "MV-0003"
    assert "next" not in answer(lab, move="MV-0003")
    assert lab.sub.owed_notes(STUDENT) == [] and list_records(lab.notebook, Move)[-1].notes_due == []  # fmt: skip


# ----------------------------------------------------------------------------- review findings, and the handoff note of a moving student


def test_a_proposal_is_refused_for_a_student_that_does_not_exist_or_is_leaving(tmp_path):  # fmt: skip
    lab = moving(tmp_path)
    assert "not a student that is working" in refused(lab, POSTDOC, "propose_move", "invalid", student="student7-g4", to_problem="P-002", reason=REASON)  # fmt: skip
    assert lab.call(lab.agent, "write_handoff", approach="A-001", **NOTE)[
        "ok"
    ]  # the student is leaving: the lab replaces it within seconds
    assert "give its successor a share of P-002" in refused(lab, POSTDOC, "propose_move", "invalid", student=STUDENT, to_problem="P-002", reason=REASON)  # fmt: skip
    assert list_records(lab.notebook, Move) == []


def test_a_leaving_student_does_not_answer(tmp_path):
    lab = moving(tmp_path)
    propose(lab)
    marker = (
        lab.sub.state_dir / "agents" / STUDENT / "handoff"
    )  # written by hand: write_handoff is refused while the proposal is open
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("problems/P-001/handoff.md")
    assert "you are being replaced" in refused(lab, lab.agent, "answer_move", "invalid", move="MV-0001", decision="accept", reason="x")  # fmt: skip
    assert list_records(lab.notebook, Move)[0].status == "open" and problem_moves(lab) == []  # fmt: skip


def test_a_move_accepted_after_a_stop_still_owes_the_note_of_the_stopped_approach(
    tmp_path,
):
    """D-283: a stop sets the approach ``abandoned``, but it has ended, so the move's ``notes_due`` names it (else the note is lost and the student is never replaced)."""
    lab = moving(tmp_path, ended=False)
    lab.flow.tag_work("professor", "approach_stop", "A-001", "r")
    assert propose(lab)["ok"]
    assert "answer the postdoc's proposal" in refused(lab, lab.agent, "write_handoff", "invalid", approach="A-001", **NOTE)  # fmt: skip
    assert answer(lab)["ok"]
    [move] = list_records(lab.notebook, Move)
    assert move.notes_due == ["A-001"]
    assert lab.route(lab.agent, "GET", "/lab/v1/hooks/stop")[1]["reason"].startswith("Write the handoff note for A-001")  # fmt: skip
    assert lab.call(lab.agent, "write_handoff", approach="A-001", **NOTE)["ok"]


def test_a_moved_student_rests_while_a_candidate_is_under_evaluation_and_writes_the_note_after_the_release(tmp_path):  # fmt: skip
    """D-283: the gate and ``write_handoff`` share one rule. Without a candidate under evaluation the owed note blocks (the test above, and the stop gate test of the move that keeps its session)."""
    lab = moving(tmp_path)
    cid = candidate(lab)
    assert propose(lab)["ok"] and answer(lab)["ok"]
    assert lab.route(lab.agent, "GET", "/lab/v1/hooks/stop")[1]["decision"] == "allow"  # it rests: the verdict wakes it  # fmt: skip
    reason = refused(
        lab, lab.agent, "write_handoff", "invalid", approach="A-001", **NOTE
    )
    assert cid in reason and "wakes you when the verdict is released" in reason
    assert not list_records(lab.notebook, Handoff)
    append_decision(lab.decisions, kind="acceptance", by="lab_manager", target=cid, value={"verdict": "accepted", "rounded_full_score": -1.5})  # the verdict is released  # fmt: skip
    gate = lab.route(lab.agent, "GET", "/lab/v1/hooks/stop")[1]
    assert (
        gate["decision"] == "block"
        and "Write the handoff note for A-001 (P-001" in gate["reason"]
    )
    assert lab.call(lab.agent, "write_handoff", approach="A-001", **NOTE)["ok"]


def test_a_proposal_may_wait_with_a_report_for_the_professors_mark_and_is_accepted_once_the_approach_ended(tmp_path):  # fmt: skip
    lab = moving(tmp_path, ended=False)
    lab.write_report("RP-001", stage="screen")
    assert "A-001 in progress" in refused(lab, POSTDOC, "propose_move", "invalid", student=STUDENT, to_problem="P-002", reason=REASON)  # no mark yet  # fmt: skip
    append_decision(lab.decisions, kind="mark", by="postdoc", target="RP-001", value="accepted_by_postdoc", record_sha256="a" * 64, verdict="bad")  # fmt: skip
    assert propose(lab)[
        "ok"
    ]  # the report waits for the professor, and so does the proposal
    assert "A-001 in progress" in refused(lab, lab.agent, "answer_move", "invalid", move="MV-0001", decision="accept", reason="x")  # fmt: skip
    append_decision(lab.decisions, kind="mark", by="professor", target="RP-001", value="rejected_by_professor", record_sha256="a" * 64, reason="r")  # fmt: skip
    assert "answer the postdoc's proposal MV-0001 first" in refused(lab, lab.agent, "write_handoff", "invalid", approach="A-001", **NOTE)  # fmt: skip
    assert answer(lab)["ok"]


WAIT = {"problem": "P-001", "waits_on": [{"problem": "P-002", "issue": "the loss of P-002 must be settled first"}]}  # fmt: skip
INTENT = {"text": "a new idea", "problem": "P-002", "method_family": "pinn", "component_changed": "loss", "data_used": "none", "links": []}  # fmt: skip


@pytest.mark.parametrize("waits", [True, False])
def test_a_student_that_moved_to_the_problem_its_own_waits_on_keeps_its_session_after_the_handoff_note(tmp_path, waits):  # fmt: skip
    lab = moving(tmp_path)
    if waits:
        assert lab.call(POSTDOC, "set_waiting", **WAIT)["ok"]
    propose(lab)
    assert ("you keep this session afterwards" in answer(lab)["next"]) is waits
    [move] = list_records(lab.notebook, Move)
    assert (move.keeps_session, move.notes_due) == (waits, ["A-001"])
    # the note for the problem left comes first: no new intent and no rest without it
    assert lab.call(POSTDOC, "allocate_budget", problem="P-002", student=STUDENT, node_hours=2, trials=10)["ok"]  # fmt: skip
    assert "write the handoff note for A-001 first" in refused(lab, lab.agent, "post_intent", "invalid", **INTENT)  # fmt: skip
    gate = lab.view.stop(lab.agent)
    assert gate["decision"] == "block" and "Write the handoff note for A-001 (P-001" in gate["reason"]  # fmt: skip
    got = lab.call(lab.agent, "write_handoff", approach="A-001", **NOTE)
    marker = lab.sub.state_dir / "agents" / STUDENT / "handoff"
    assert (
        got["ok"] and got["handoff"] == "HO-P-001"
    )  # the note for the problem it leaves is written either way
    assert (lambda m: (m.notes_due, m.noted))(list_records(lab.notebook, Move)[0]) == (
        [],
        ["A-001"],
    )
    if waits:  # the owner's one exception (Q-PLAN-10 (c), R5-30): no marker, so the lab does not replace it
        assert (
            "you keep this session: a problem you left waited on P-002"
            in got["session"]
        )
        assert not marker.exists() and STUDENT not in lab.view.finished_students()
        assert (
            lab.view.stop(lab.agent)["decision"] == "block"
        )  # its ended approach on the problem it left is no reason to rest: it has a share of P-002
        assert lab.call(lab.agent, "post_intent", **INTENT)[
            "ok"
        ]  # it works on, in the same session
        assert "the handoff note for A-001 is written" in refused(lab, lab.agent, "write_handoff", "invalid", approach="A-001", **NOTE)  # one note for a problem left  # fmt: skip
    else:  # any other move: a fresh agent takes the slot, as at every approach end (D-049)
        assert "session" not in got and marker.exists() and STUDENT in lab.view.finished_students()  # fmt: skip
        assert lab.view.stop(lab.agent)["decision"] == "allow"  # it is leaving


@pytest.mark.parametrize("when", ["after the accept", "cleared after the accept"])
def test_whether_the_session_is_kept_is_settled_when_the_student_accepts(
    tmp_path, when
):
    lab = moving(tmp_path)
    if when == "cleared after the accept":
        assert lab.call(POSTDOC, "set_waiting", **WAIT)["ok"]
    propose(lab)
    answer(lab)
    assert lab.call(POSTDOC, "set_waiting", **{**WAIT, "waits_on": WAIT["waits_on"] if when == "after the accept" else []})["ok"]  # fmt: skip
    got = lab.call(lab.agent, "write_handoff", approach="A-001", **NOTE)
    assert (
        ("session" in got) is (when == "cleared after the accept")
    )  # a wait set after the student agreed keeps no session; one cleared after it takes none away


def test_a_student_with_no_approach_on_the_problem_it_leaves_owes_no_note(tmp_path):
    lab = moving(tmp_path)
    assert lab.call(POSTDOC, "allocate_budget", problem="P-001", student=PEER.lab_id, node_hours=1, trials=5)["ok"]  # fmt: skip
    propose(lab, student=PEER.lab_id)
    got = lab.call(PEER, "answer_move", move="MV-0001", decision="accept", reason="yes")
    assert got["ok"] and "next" not in got
    [move] = list_records(lab.notebook, Move)
    assert (move.left, move.notes_due) == (["P-001"], []) and lab.sub.owed_notes(PEER.lab_id) == []  # fmt: skip


@pytest.mark.parametrize("dies_at", ["append_decision", "rewrite"])
def test_an_answer_cut_short_by_a_crash_is_completed_by_the_repeated_answer(tmp_path, monkeypatch, dies_at):  # fmt: skip
    import autoresearch.flow_tools as flow_tools

    lab = moving(tmp_path)
    propose(lab)

    def crash(*args, **kwargs):
        raise KeyboardInterrupt("serve died")

    with monkeypatch.context() as m:
        m.setattr(*((flow_tools, "append_decision") if dies_at == "append_decision" else (lab.flow, "rewrite")), crash)  # fmt: skip
        with pytest.raises(KeyboardInterrupt):
            answer(lab)
    assert (
        list_records(lab.notebook, Move)[0].status == "open"
    )  # the record is written last, so the proposal is still open
    assert len(problem_moves(lab)) == (0 if dies_at == "append_decision" else 1)
    if (
        dies_at == "rewrite"
    ):  # the decision stands: a different answer now would put two answers in the log
        assert "answered already (accept)" in refused(lab, lab.agent, "answer_move", "invalid", move="MV-0001", decision="decline", reason="x")  # fmt: skip
    assert answer(lab)["ok"]
    assert list_records(lab.notebook, Move)[0].status == "accepted" and len(problem_moves(lab)) == 1  # fmt: skip
    told = [e for e in read_jsonl(lab.sub.events.path) if e["event"] == "move.answered"]
    assert len(told) == (1 if dies_at == "append_decision" else 2)  # the decision comes first; a crash after the news repeats it, with the same answer  # fmt: skip


def test_the_share_of_the_problem_left_settles_while_the_student_runs_trials_on_the_new_one(tmp_path):  # fmt: skip
    lab = moving(tmp_path)
    in_flight(lab)
    propose(lab)
    answer(lab)
    end_job(lab, "e1")
    for _ in range(5):
        lab.sub.step()
    [trial] = list(
        lab.sub.runs
    )  # a trial of the same student in flight on P-002: the old run copied under a new id
    lab.sub.runs["T-elsewhere"] = lab.sub.runs[trial].model_copy(update={"problem": "P-002"})  # fmt: skip
    lab.sub.last["T-elsewhere"] = {**lab.sub.last[trial], "state": "running"}
    lab.flow.step()
    assert (
        share(lab)["trials"] == 1
    )  # busy is counted for each problem: the unspent share of P-001 is back in its pool


# ----------------------------------------------------------------------------- the phase gate


def test_at_phase_two_the_tools_do_not_exist_and_the_views_show_nothing_of_moves(
    tmp_path,
):
    lab = moving(tmp_path, phase=2)
    names = {t["name"] for r in (POSTDOC, lab.agent) for t in lab.list(r)}
    assert not {"propose_move", "answer_move"} & names
    refused(
        lab,
        POSTDOC,
        "propose_move",
        "not_offered",
        student=STUDENT,
        to_problem="P-002",
        reason=REASON,
    )
    refused(
        lab,
        lab.agent,
        "answer_move",
        "not_offered",
        move="MV-0001",
        decision="accept",
        reason="x",
    )
    assert "moves" not in lab.call(lab.agent, "lab_state")
    _, text = lab.sub.find(
        Digest,
        write_digest(lab.sub, lambda: [], datetime.now(UTC) + timedelta(hours=1)),
    )
    assert "Moves between problems" not in text


def test_each_role_is_offered_its_own_move_tool_at_phase_three(tmp_path):
    lab = moving(tmp_path)
    assert {t["name"] for t in lab.list(POSTDOC)} >= {"propose_move"} and "answer_move" not in {t["name"] for t in lab.list(POSTDOC)}  # fmt: skip
    assert {t["name"] for t in lab.list(lab.agent)} >= {"answer_move"} and "propose_move" not in {t["name"] for t in lab.list(lab.agent)}  # fmt: skip


def test_the_note_of_another_problem_does_not_write_the_marker_while_the_note_after_a_move_is_owed(tmp_path):  # fmt: skip
    """D-286: the student left P-001 by a move (A-001's note is owed); A-002, on the problem it moved to, ends afterwards. Writing A-002's note first must not make the student leave with A-001's note unwritten."""
    lab = moving(tmp_path)
    proposal = propose(lab)
    assert proposal["ok"], proposal
    assert answer(lab)["ok"]
    second, body = lab.sub.find(Approach, "A-001")
    write_record(lab.notebook, second.model_copy(update={"id": "A-002", "problem": "P-002", "status": "abandoned"}), body)  # fmt: skip  # as a stop leaves it (D-283)
    append_decision(lab.decisions, kind="approach_stop", by="professor", target="A-002", value={"node_hours_milli": 0, "trials": 0}, reason="r")  # fmt: skip
    [move] = list_records(lab.notebook, Move)
    assert move.notes_due == ["A-001"] and "A-001" in lab.view.stop(lab.agent)["reason"]  # the gate asks for A-001 first  # fmt: skip
    got = lab.call(lab.agent, "write_handoff", approach="A-002", **NOTE)  # but the student writes A-002's note  # fmt: skip
    assert "A-001 (P-001)" in got["next"] and not lab.sub.leaving(STUDENT), got  # fmt: skip
    assert "A-001" in lab.view.stop(lab.agent)["reason"]
    last = lab.call(lab.agent, "write_handoff", approach="A-001", **NOTE)
    assert "next" not in last and lab.sub.leaving(STUDENT) and lab.view.stop(lab.agent)["decision"] == "allow"  # fmt: skip


def test_a_student_that_keeps_its_session_is_never_told_that_the_lab_replaces_it(tmp_path):  # fmt: skip
    """A move that keeps the session with two notes owed (P-001 waits on P-002; A-003 on P-003 was stopped): neither answer says the lab replaces the student."""
    lab = moving(tmp_path)
    assert lab.call(POSTDOC, "set_waiting", **WAIT)["ok"]
    third, body = lab.sub.find(Approach, "A-001")
    write_record(lab.notebook, third.model_copy(update={"id": "A-003", "problem": "P-003", "status": "abandoned"}), body)  # fmt: skip  # as a stop leaves it (D-283)
    write_record(lab.notebook, lab.sub.find(Problem, "P-001")[0].model_copy(update={"id": "P-003", "waits_on": []}))  # fmt: skip
    lab.sub.ready.add("P-003")
    append_decision(lab.decisions, kind="approach_stop", by="professor", target="A-003", value={"node_hours_milli": 0, "trials": 0}, reason="r")  # fmt: skip
    assert propose(lab)["ok"] and answer(lab)["ok"]
    [move] = list_records(lab.notebook, Move)
    assert move.keeps_session and move.notes_due == ["A-001", "A-003"], move
    first = lab.call(lab.agent, "write_handoff", approach="A-001", **NOTE)
    assert first["next"] == "write the handoff note for A-003 (P-003) too; you keep this session after the last note", first  # fmt: skip
    last = lab.call(lab.agent, "write_handoff", approach="A-003", **NOTE)
    assert last["session"] == "you keep this session: a problem you left waited on P-002 when you moved there" and "next" not in last, last  # fmt: skip
    assert not lab.sub.leaving(STUDENT)


def test_a_note_written_before_a_move_is_not_owed_again_after_it(tmp_path):  # fmt: skip
    """D-286: A-001 (P-001) and A-003 (P-003) have ended; the student writes A-001's note, which asks for A-003's and writes no marker, and the postdoc then proposes a move. The move owes A-003's note only: the gate does not ask for A-001 again, which would rewrite ``HO-P-001`` over what a peer wrote."""
    lab = moving(tmp_path)
    third, body = lab.sub.find(Approach, "A-001")
    write_record(lab.notebook, third.model_copy(update={"id": "A-003", "problem": "P-003", "status": "abandoned"}), body)  # fmt: skip  # as a stop leaves it (D-283)
    write_record(lab.notebook, lab.sub.find(Problem, "P-001")[0].model_copy(update={"id": "P-003", "waits_on": []}))  # fmt: skip
    lab.sub.ready.add("P-003")
    append_decision(lab.decisions, kind="approach_stop", by="professor", target="A-003", value={"node_hours_milli": 0, "trials": 0}, reason="r")  # fmt: skip
    first = lab.call(lab.agent, "write_handoff", approach="A-001", **NOTE)
    assert "A-003 (P-003)" in first["next"] and lab.sub.notes_written(STUDENT) == {"A-001"}  # fmt: skip
    assert propose(lab)["ok"] and answer(lab)["ok"]
    [move] = list_records(lab.notebook, Move)
    assert move.notes_due == ["A-003"], move
    gate = lab.view.stop(lab.agent)
    assert "A-003" in gate["reason"] and "A-001" not in gate["reason"], gate
    last = lab.call(lab.agent, "write_handoff", approach="A-003", **NOTE)
    assert "next" not in last and lab.sub.leaving(STUDENT)


def ended_on_p003(lab):
    """Give the student A-003 on a new problem P-003, stopped by the professor (as a stop leaves it, D-283); P-001 waits on P-002."""
    assert lab.call(POSTDOC, "set_waiting", **WAIT)["ok"]
    third, body = lab.sub.find(Approach, "A-001")
    write_record(lab.notebook, third.model_copy(update={"id": "A-003", "problem": "P-003", "status": "abandoned"}), body)  # fmt: skip
    write_record(lab.notebook, lab.sub.find(Problem, "P-001")[0].model_copy(update={"id": "P-003", "waits_on": []}))  # fmt: skip
    lab.sub.ready.add("P-003")
    append_decision(lab.decisions, kind="approach_stop", by="professor", target="A-003", value={"node_hours_milli": 0, "trials": 0}, reason="r")  # fmt: skip


def test_a_student_that_moves_back_after_a_kept_session_is_not_asked_for_a_recorded_note_and_is_not_replaced(tmp_path):  # fmt: skip
    """D-286: "every note recorded and no marker" is the state of a kept session, not a crash: after the move back the list is empty, the gate asks for nothing, and no marker is written."""
    lab = moving(tmp_path)
    ended_on_p003(lab)
    assert "A-003 (P-003)" in lab.call(lab.agent, "write_handoff", approach="A-001", **NOTE)["next"]  # fmt: skip
    assert propose(lab)["ok"] and answer(lab)["ok"]
    assert list_records(lab.notebook, Move)[0].keeps_session
    assert "session" in lab.call(lab.agent, "write_handoff", approach="A-003", **NOTE)
    assert propose(lab, to_problem="P-001").get("move") == "MV-0002"
    assert answer(lab, move="MV-0002")["ok"]
    marker = lab.sub.state_dir / "agents" / STUDENT / "handoff"
    assert lab.sub.unwritten_notes(STUDENT) == [] and lab.sub.owed_notes(STUDENT) == []
    assert "handoff note" not in lab.view.stop(lab.agent)["reason"] and not marker.exists() and not lab.sub.leaving(STUDENT)  # fmt: skip


def test_a_kept_session_is_not_asked_for_the_note_of_the_problem_it_moved_to_again(tmp_path):  # fmt: skip
    """The move to P-002 keeps the session and owes A-001's note; A-002, on P-002, ends afterwards and its note is written first (it names A-001 as still owed); after A-001's note A-002 is not asked for again and no marker exists. (A move to a problem on which the student already has an ended approach is refused, so A-002 ends after the move.)"""
    lab = moving(tmp_path)
    assert lab.call(POSTDOC, "set_waiting", **WAIT)["ok"]
    assert propose(lab)["ok"] and answer(lab)["ok"]
    second, body = lab.sub.find(Approach, "A-001")
    write_record(lab.notebook, second.model_copy(update={"id": "A-002", "problem": "P-002", "status": "abandoned"}), body)  # fmt: skip
    append_decision(lab.decisions, kind="approach_stop", by="professor", target="A-002", value={"node_hours_milli": 0, "trials": 0}, reason="r")  # fmt: skip
    [move] = list_records(lab.notebook, Move)
    assert move.keeps_session and move.notes_due == ["A-001"], move
    assert "A-001 (P-001)" in lab.call(lab.agent, "write_handoff", approach="A-002", **NOTE)["next"]  # fmt: skip
    assert "session" in lab.call(lab.agent, "write_handoff", approach="A-001", **NOTE)
    marker = lab.sub.state_dir / "agents" / STUDENT / "handoff"
    assert lab.sub.unwritten_notes(STUDENT) == [] and "handoff note" not in lab.view.stop(lab.agent)["reason"] and not marker.exists()  # fmt: skip
