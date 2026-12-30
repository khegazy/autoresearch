"""Problems that wait on each other (R5-23, D-040; ``set_waiting``, ``problem.waits_on``; Phase 3).

``lab3`` of ``test_direction_change`` is the lab: P-001 with student1-g1 and P-002 with student2-g1, at phase 3, here with a clock the test controls.
"""

from datetime import timedelta

import autoresearch.flow_tools as ft
import autoresearch.submission as sub_module
import pytest
from autoresearch.digest import DigestState, build_digest
from autoresearch.durable import read_jsonl
from autoresearch.flow_tools import SetWaiting
from autoresearch.pings import Event
from autoresearch.records import (  # fmt: skip
    KINDS,
    Problem,
    WaitsOn,
    append_decision,
    find_record,
    list_records,
    read_decisions,
    waiting_spans,
    write_record,
)
from autoresearch.submission import Refusal

from helpers import Clock, make_agent
from test_console import Rig
from test_direction_change import PHASE_3, events_of, lab3
from test_findings import POSTDOC as POSTDOC_AGENT
from test_findings import READER, everything_an_agent_can_read, pushed, scored
from test_flow_tools import POSTDOC, refused

SECOND = timedelta(
    seconds=5
)  # the times of a problem and a decision are kept to the second, and the test's own work takes a moment


def waiting(lab, problem="P-002", *waits_on, tool="set_waiting", agent=POSTDOC):
    """Call ``set_waiting`` for ``problem``; ``waits_on`` are ``(problem, issue)`` pairs."""
    return lab.call(
        agent,
        tool,
        problem=problem,
        waits_on=[{"problem": p, "issue": i} for p, i in waits_on],
    )


def entries(lab, problem="P-002"):
    return [
        (w.problem, w.issue)
        for w in find_record(lab.notebook, Problem, problem)[0].waits_on
    ]


def lab_with_three(tmp_path, **kwargs):
    lab = lab3(tmp_path, **kwargs)
    write_record(lab.notebook, Problem(id="P-003", originator="postdoc", created_at="2026-12-14T10:00:00Z", question="q3", success_test="s3", baseline="b", site="test"))  # fmt: skip
    return lab


# ------------------------------------------------------------------------------ the tool


def test_the_postdoc_sets_and_clears_what_a_problem_waits_on_and_the_students_are_told(
    tmp_path,
):
    lab = lab3(tmp_path)
    assert waiting(lab, "P-002", ("P-001", "the loss bug")) == {
        "ok": True,
        "problem": "P-002",
        "waits_on": ["P-001"],
    }
    assert entries(lab) == [("P-001", "the loss bug")]
    [d] = [d for d in read_decisions(lab.decisions.path) if d.kind == "waiting"]
    assert (d.by, d.target, d.value) == (
        "postdoc",
        "P-002",
        {"waits_on": [{"problem": "P-001", "issue": "the loss bug"}]},
    )
    [told] = events_of(lab, "problem.waiting")
    assert (
        told["data"]["agent"] == ["student2-g1"]
        and "P-001" in told["summary"]
        and "the loss bug" not in told["summary"]
    )
    assert (
        waiting(lab, "P-002")["waits_on"] == [] and entries(lab) == []
    )  # an empty list clears it
    assert [d.value for d in read_decisions(lab.decisions.path) if d.kind == "waiting"][
        -1
    ] == {"waits_on": []}
    assert len(events_of(lab, "problem.waiting")) == 2


def test_the_student_on_the_problem_and_the_postdoc_see_waits_on_in_lab_state(tmp_path):
    lab = lab3(tmp_path)
    waiting(lab, "P-002", ("P-001", "the <b>loss</b> bug"))
    student = lab.call(make_student(), "lab_state")
    [view] = [p for p in student["problems"] if p["problem"] == "P-002"]
    assert view["waits_on"] == [{"problem": "P-001", "issue": "the <b>loss</b> bug"}]
    assert lab.call(POSTDOC, "lab_state")["waiting"] == {"P-002": view["waits_on"]}
    assert (
        "waits_on" not in lab.call(lab.agent, "lab_state")["problems"][0]
        or lab.call(lab.agent, "lab_state")["problems"][0]["waits_on"] == []
    )  # student1 has no entry on P-001
    other = lab.call(
        lab.agent,
        "post_intent",
        problem="P-001",
        text="try it",
        method_family="m",
        component_changed="c",
        data_used="none",
        links=[],
    )  # the pre-flight shows each other problem's entry
    assert other["ok"] and [r["waits_on"] for r in other["other_problems"]] == [
        view["waits_on"]
    ]


def make_student():
    return make_agent("student2-g1")


@pytest.mark.parametrize(
    ("waits_on", "why"),
    [
        ([("P-002", "x")], "itself"),
        ([("P-001", "x"), ("P-001", "y")], "once"),
        ([("P-009", "x")], "not an open problem"),
    ],
)
def test_each_listed_problem_must_exist_differ_from_the_problem_and_be_listed_once(
    tmp_path, waits_on, why
):
    lab = lab3(tmp_path)
    assert why in refused(lab, POSTDOC, "set_waiting", "invalid", problem="P-002", waits_on=[{"problem": p, "issue": i} for p, i in waits_on])  # fmt: skip
    assert entries(lab) == [] and not events_of(lab, "problem.waiting")


def test_an_unknown_problem_and_a_problem_that_closed_are_refused(tmp_path):
    lab = lab3(tmp_path)
    refused(lab, POSTDOC, "set_waiting", "invalid", problem="P-009", waits_on=[])
    close_problem(lab, "P-001")
    assert "not an open problem" in refused(lab, POSTDOC, "set_waiting", "invalid", problem="P-002", waits_on=[{"problem": "P-001", "issue": "x"}])  # fmt: skip


def test_a_cycle_of_two_and_of_three_is_refused_and_a_chain_is_not(tmp_path):
    lab = lab_with_three(tmp_path)
    assert waiting(lab, "P-001", ("P-002", "a"))["ok"]
    assert "cycle" in refused(lab, POSTDOC, "set_waiting", "invalid", problem="P-002", waits_on=[{"problem": "P-001", "issue": "b"}])  # fmt: skip
    assert waiting(lab, "P-002", ("P-003", "b"))[
        "ok"
    ]  # a chain: P-001 -> P-002 -> P-003
    assert "cycle" in refused(lab, POSTDOC, "set_waiting", "invalid", problem="P-003", waits_on=[{"problem": "P-001", "issue": "c"}])  # fmt: skip
    assert entries(lab, "P-003") == []


def test_only_the_postdoc_has_the_tool_and_only_from_phase_3(tmp_path):
    lab = lab3(tmp_path)
    refused(lab, lab.agent, "set_waiting", "role", problem="P-002", waits_on=[])
    old = lab3(tmp_path / "two", phase=2)
    refused(old, POSTDOC, "set_waiting", "not_offered", problem="P-002", waits_on=[])
    assert "waits_on" not in old.call(make_student(), "lab_state")["problems"][0] and "waiting" not in old.call(POSTDOC, "lab_state")  # fmt: skip


def test_a_missing_waits_on_is_refused_and_does_not_clear_the_entry(tmp_path):
    lab = lab3(tmp_path)
    waiting(lab, "P-002", ("P-001", "x"))
    refused(lab, POSTDOC, "set_waiting", "invalid", problem="P-002")
    assert entries(lab) == [("P-001", "x")]


# ------------------------------------------------------------------------------ the lab clears an entry


def close_problem(lab, problem):
    """A closing report of ``problem`` that the professor approved: a completion summary, which closes the problem."""
    lab.write_report(
        "RP-009",
        originator="student1-g1",
        stage="close",
        problem=problem,
        tags={"problems": [problem]},
    )
    append_decision(lab.decisions, kind="mark", by="professor", target="RP-009", value="approved_by_professor", record_sha256="a" * 64)  # fmt: skip


def test_the_lab_removes_an_entry_when_the_listed_problem_closes_and_keeps_the_others(
    tmp_path,
):
    lab = lab_with_three(tmp_path)
    waiting(lab, "P-002", ("P-001", "a"), ("P-003", "b"))
    lab.flow.step()
    assert entries(lab) == [
        ("P-001", "a"),
        ("P-003", "b"),
    ]  # nothing closed yet: nothing changes
    close_problem(lab, "P-001")
    lab.flow.step()
    assert entries(lab) == [("P-003", "b")]
    d = [d for d in read_decisions(lab.decisions.path) if d.kind == "waiting"][-1]
    assert (d.by, d.value) == (
        "lab_manager",
        {"waits_on": [{"problem": "P-003", "issue": "b"}]},
    ) and "closed" in d.reason
    told = events_of(lab, "problem.waiting")[-1]
    assert told["data"]["agent"] == [
        "postdoc",
        "student2-g1",
    ]  # the lab made the change, so the postdoc is told too
    n = len(read_decisions(lab.decisions.path))
    lab.flow.step()
    assert len(read_decisions(lab.decisions.path)) == n  # once


def test_at_phase_2_the_step_clears_nothing(tmp_path):
    lab = lab3(tmp_path, phase=2)
    write_record(lab.notebook, find_record(lab.notebook, Problem, "P-002")[0].model_copy(update={"waits_on": [WaitsOn(problem="P-001", issue="x")]}))  # fmt: skip
    close_problem(lab, "P-001")
    lab.flow.step()
    assert not [d for d in read_decisions(lab.decisions.path) if d.kind == "waiting"]


def waiting_decisions(lab, by=None):
    return [
        d
        for d in read_decisions(lab.decisions.path)
        if d.kind == "waiting" and by in (None, d.by)
    ]


def crash_once(monkeypatch, name, when=lambda *a, **k: True):
    """Make ``flow_tools.<name>`` raise ``RuntimeError`` at its next call that ``when`` accepts (``serve`` died there), then work again."""
    real, hit = getattr(ft, name), []

    def crashing(*args, **kwargs):
        if not hit and when(*args, **kwargs):
            hit.append(1)
            raise RuntimeError("serve died")
        return real(*args, **kwargs)

    monkeypatch.setattr(ft, name, crashing)


def set_directly(lab, problem, *waits_on):
    """Call ``FlowTools.set_waiting`` itself: the tool handler would turn a crash into an error answer."""
    return lab.flow.set_waiting(
        POSTDOC,
        SetWaiting(
            problem=problem, waits_on=[{"problem": p, "issue": i} for p, i in waits_on]
        ),
    )


def writes_problem(notebook, record, *args, **kwargs):
    return isinstance(record, Problem)


def test_a_crash_between_the_decision_and_the_record_of_a_set_leaves_the_clock_right_and_a_repeat_ends_with_one_decision(
    tmp_path, monkeypatch
):
    lab = lab3(tmp_path, clock=Clock())
    crash_once(monkeypatch, "write_record", writes_problem)
    with pytest.raises(RuntimeError):
        set_directly(lab, "P-002", ("P-001", "x"))
    assert (
        entries(lab) == [] and len(waiting_decisions(lab)) == 1
    )  # the clock reads the decision: stopped, as the postdoc asked
    lab.flow.step()  # the next pass brings the record to the decision, writing no second one
    assert entries(lab) == [("P-001", "x")] and len(waiting_decisions(lab)) == 1


def test_the_labs_repair_of_a_record_after_a_crash_tells_the_students_and_the_postdoc_once(
    tmp_path, monkeypatch
):
    lab = lab3(tmp_path, clock=Clock())
    crash_once(monkeypatch, "write_record", writes_problem)
    with pytest.raises(RuntimeError):
        set_directly(lab, "P-002", ("P-001", "x"))
    assert events_of(lab, "problem.waiting") == []  # the dead call told nobody
    for _ in range(2):
        lab.flow.step()
    [told] = events_of(lab, "problem.waiting")
    assert told["data"]["agent"] == ["postdoc", "student2-g1"] and "P-001" in told["summary"]  # fmt: skip


def test_a_repeated_set_after_a_crash_between_the_two_writes_writes_the_record_and_no_second_decision(
    tmp_path, monkeypatch
):
    lab = lab3(tmp_path, clock=Clock())
    crash_once(monkeypatch, "write_record", writes_problem)
    with pytest.raises(RuntimeError):
        set_directly(lab, "P-002", ("P-001", "x"))
    assert waiting(lab, "P-002", ("P-001", "x"))["ok"]
    assert entries(lab) == [("P-001", "x")] and len(waiting_decisions(lab)) == 1
    assert len(events_of(lab, "problem.waiting")) == 1
    assert waiting(lab, "P-002", ("P-001", "x"))["ok"] and len(waiting_decisions(lab)) == 1 and len(events_of(lab, "problem.waiting")) == 1  # a repeat that changes nothing tells nothing  # fmt: skip


def test_a_crash_before_the_decision_changes_nothing_and_a_repeat_works(
    tmp_path, monkeypatch
):
    lab = lab3(tmp_path, clock=Clock())
    crash_once(
        monkeypatch, "append_decision", lambda *a, **k: k.get("kind") == "waiting"
    )
    with pytest.raises(RuntimeError):
        set_directly(lab, "P-002", ("P-001", "x"))
    assert entries(lab) == [] and waiting_decisions(lab) == []
    assert waiting(lab, "P-002", ("P-001", "x"))["ok"] and entries(lab) == [("P-001", "x")] and len(waiting_decisions(lab)) == 1  # fmt: skip


@pytest.mark.parametrize(
    ("name", "when"),
    [
        ("write_record", writes_problem),
        ("append_decision", lambda *a, **k: k.get("kind") == "waiting"),
    ],
)
def test_a_crash_in_the_labs_clearing_does_not_leave_the_day_clock_stopped_for_ever(
    tmp_path, monkeypatch, name, when
):
    clock = Clock()
    lab = lab3(tmp_path, clock=clock)
    waiting(lab, "P-002", ("P-001", "x"))
    close_problem(lab, "P-001")
    crash_once(monkeypatch, name, when)
    with pytest.raises(RuntimeError):
        lab.flow.step()  # died between the two writes, or before the first
    lab.flow.step()  # restart: the decision and the record are brought together, the clearing is done
    assert entries(lab) == [] and len(waiting_decisions(lab, "lab_manager")) == 1
    clock.advance(days=100)
    assert lab.sub.problem_age(
        find_record(lab.notebook, Problem, "P-002")[0]
    ) > timedelta(days=50)


def test_a_closed_problem_cannot_be_set_to_wait_but_the_lab_may_shorten_its_list(
    tmp_path,
):
    lab = lab_with_three(tmp_path)
    waiting(lab, "P-002", ("P-001", "a"), ("P-003", "b"))
    close_problem(lab, "P-002")
    assert "not an open problem" in refused(lab, POSTDOC, "set_waiting", "invalid", problem="P-002", waits_on=[{"problem": "P-003", "issue": "x"}])  # fmt: skip
    assert waiting(lab, "P-002")["ok"]  # clearing a closed problem is allowed
    waiting(lab, "P-001", ("P-003", "c"))
    close_problem(lab, "P-003")  # P-003 closes while P-001 waits on it; P-001 is open
    lab.flow.step()
    assert entries(lab, "P-001") == []


# ------------------------------------------------------------------------------ the day clock (gate 7)


def test_the_day_clock_stops_while_a_problem_waits_and_runs_again_after(tmp_path):
    clock = Clock()
    lab = lab3(tmp_path, clock=clock)
    problem = lambda: find_record(lab.notebook, Problem, "P-002")[0]  # noqa: E731
    pool = lab.sub.pool(problem()).days
    flows = lambda: lab.sub.check_budgets("agent", problem(), "student2-g1", 0, 1)  # noqa: E731
    clock.advance(days=2)
    waiting(lab, "P-002", ("P-001", "x"))
    clock.advance(days=pool + 5)  # far beyond the pool's days
    assert abs(lab.sub.problem_age(problem()) - timedelta(days=2)) < SECOND
    flows()  # gate 7 does not refuse: the clock stood still
    assert (
        abs(
            lab.call(make_student(), "lab_state")["problems"][0]["pool_left"]["days"]
            - (pool - 2)
        )
        <= 1
    )
    waiting(lab, "P-002")
    clock.advance(days=1)
    assert abs(lab.sub.problem_age(problem()) - timedelta(days=3)) < SECOND
    clock.advance(days=pool)
    with pytest.raises(Refusal) as over:
        flows()
    assert over.value.code == "budget_problem"


def test_two_waits_add_up_and_a_second_listed_problem_does_not_start_another_span(
    tmp_path,
):
    clock = Clock()
    lab = lab_with_three(tmp_path, clock=clock)
    waiting(lab, "P-002", ("P-001", "x"))
    clock.advance(days=1)
    waiting(
        lab, "P-002", ("P-001", "x"), ("P-003", "y")
    )  # still waiting: the span goes on
    clock.advance(days=1)
    waiting(lab, "P-002")
    clock.advance(days=4)
    waiting(lab, "P-002", ("P-003", "y"))
    clock.advance(days=1)
    spans = waiting_spans(read_decisions(lab.decisions.path), "P-002")
    assert [e is not None for _, e in spans] == [True, False]
    assert abs(spans[0][1] - spans[0][0] - timedelta(days=2)) < SECOND


# ------------------------------------------------------------------------------ the lab's prompts to the postdoc


def reviews(lab):
    return [
        (e["subject"], e["data"]["on"], e["data"]["agent"])
        for e in events_of(lab, "waiting.review")
    ]


def test_a_key_finding_of_the_listed_problem_asks_the_postdoc_to_review_the_entry_and_one_elsewhere_does_not(
    tmp_path,
):
    lab = lab3(tmp_path, clock=Clock())
    waiting(lab, "P-002", ("P-001", "x"))
    pushed(
        lab
    )  # student1-g1's key finding on P-001, which passed its quick check and was pushed
    assert reviews(lab) == [("P-002", "P-001", "postdoc")]
    assert "waits on P-001" in events_of(lab, "waiting.review")[0]["summary"]
    assert (
        "waiting.review"
        in lab.route(POSTDOC_AGENT, "GET", "/lab/v1/hooks/post_tool")[1]["text"]
    )
    pushed(
        lab,
        agent=READER,
        problems=["P-002"],
        trials=[scored(lab, "student2-g1", "A-002", 1)],
    )  # nothing waits on P-002
    assert len(reviews(lab)) == 1


def test_a_use_or_test_answer_of_a_student_on_the_waiting_problem_asks_for_a_review_and_other_answers_do_not(
    tmp_path,
):
    lab = lab3(tmp_path, clock=Clock())
    waiting(lab, "P-002", ("P-001", "x"))
    finding = pushed(lab)
    before = len(reviews(lab))
    assert lab.call(
        READER, "respond_key_finding", finding=finding, response="no_effect", reason="r"
    )["ok"]
    assert len(reviews(lab)) == before
    second = pushed(lab, claim="another claim")
    assert lab.call(
        READER, "respond_key_finding", finding=second, response="use", reason="r"
    )["ok"]
    assert (
        reviews(lab)[-1] == ("P-002", "P-001", "postdoc")
        and "answered use" in events_of(lab, "waiting.review")[-1]["summary"]
    )


def test_no_review_prompt_shows_a_sealed_answer_and_each_answer_is_told_once_when_it_is_public(
    tmp_path,
):
    """While the responses are sealed no event may show that, or what, a student answered; the unsealing tells once for each ``use`` or ``test``, a later answer at once."""
    lab = lab3(tmp_path, clock=Clock())
    lab.sessions.load = lambda: (
        {a: None for a in ("postdoc", "student1-g1", "student2-g1", "student3-g1")},
        {},
    )  # a third student, who is slow
    append_decision(lab.decisions, kind="budget_allocation", by="postdoc", target="student3-g1", value={"problem": "P-002", "node_hours_milli": 5000, "trials": 50})  # fmt: skip
    waiting(lab, "P-002", ("P-001", "x"))
    finding = pushed(lab)
    posted = reviews(lab)  # the prompt for the key finding itself
    assert lab.call(READER, "respond_key_finding", finding=finding, response="use", reason="r")["ok"]  # fmt: skip
    lab.flow.step()
    assert reviews(
        lab
    ) == posted and "student2-g1 answered" not in everything_an_agent_can_read(lab)
    lab.sub.clock.__self__.advance(hours=25)  # past the deadline: unsealed
    lab.flow.step()
    [asked] = [
        e for e in events_of(lab, "waiting.review") if "answered" in e["summary"]
    ]
    assert (asked["subject"], asked["data"]["agent"]) == ("P-002", "postdoc") and "student2-g1 answered use" in asked["summary"]  # fmt: skip
    lab.flow.step()
    assert len(reviews(lab)) == len(posted) + 1  # once
    assert lab.call(make_agent("student3-g1"), "respond_key_finding", finding=finding, response="test", reason="r")["ok"]  # fmt: skip
    assert len(reviews(lab)) == len(posted) + 2 and "student3-g1 answered test" in events_of(lab, "waiting.review")[-1]["summary"]  # fmt: skip


def test_a_crash_after_the_unsealing_loses_no_answer_prompt_and_a_repeat_sends_none_twice(
    tmp_path, monkeypatch, caplog
):
    lab = lab3(tmp_path, clock=Clock())
    lab.sessions.load = lambda: ({a: None for a in ("postdoc", "student1-g1", "student2-g1", "student3-g1")}, {})  # fmt: skip
    waiting(lab, "P-002", ("P-001", "x"))
    finding = pushed(lab)
    assert lab.call(READER, "respond_key_finding", finding=finding, response="use", reason="r")["ok"]  # fmt: skip
    lab.sub.clock.__self__.advance(hours=25)  # past the deadline
    real = ft.FlowTools.review_answers
    hit = []

    def dies(self, *args):
        if not hit:
            hit.append(1)
            raise RuntimeError("serve died")
        return real(self, *args)

    monkeypatch.setattr(ft.FlowTools, "review_answers", dies)
    lab.flow.step()  # unsealed and told, then failed before the prompts; the pass logs one finding's failure and goes on (D-270)
    assert hit and "settling its responses failed" in caplog.text
    for _ in range(2):
        lab.flow.step()
    assert (
        len(
            [
                e
                for e in events_of(lab, "waiting.review")
                if "student2-g1 answered use" in e["summary"]
            ]
        )
        == 1
    )


def test_a_hidden_id_in_an_issue_is_masked_where_it_is_shown(tmp_path):
    lab = lab3(tmp_path)
    waiting(lab, "P-002", ("P-001", "see H-000123 for it"))
    [view] = [p for p in lab.call(make_student(), "lab_state")["problems"] if p["problem"] == "P-002"]  # fmt: skip
    assert view["waits_on"][0]["issue"] == "see <hidden> for it" and "H-000123" not in str(lab.call(POSTDOC, "lab_state"))  # fmt: skip


def count_journal_reads(monkeypatch, lab):
    """Count the reads of the event journal that ``Submission`` makes from now on."""
    real, reads = sub_module.read_jsonl, []

    def counting(path, *args, **kwargs):
        reads.append(path) if path == lab.events.path else None
        return real(path, *args, **kwargs)

    monkeypatch.setattr(sub_module, "read_jsonl", counting)
    return reads


def test_many_passes_with_a_waiting_problem_and_an_unsealed_finding_read_no_journal_and_a_restart_tells_nothing_twice(
    tmp_path, monkeypatch
):
    lab = lab3(tmp_path, clock=Clock())
    waiting(lab, "P-002", ("P-001", "x"))
    finding = pushed(lab)
    assert lab.call(READER, "respond_key_finding", finding=finding, response="use", reason="r")["ok"]  # fmt: skip
    lab.flow.step()  # unsealed (the students on the problem have answered): the answers are told
    told = len(reviews(lab))
    reads = count_journal_reads(monkeypatch, lab)
    for _ in range(5):
        lab.flow.step()
    assert reads == [] and len(reviews(lab)) == told
    again = (
        lab.reopen()
    )  # a restart of serve: what was told is read from the journal once
    for e in events_of(lab, "waiting.review"):
        again.ask_waiting_review(e["data"]["on"], e["data"]["why"])
    assert len(reviews(lab)) == told and len(reads) == 1  # the restart's own load


def test_the_pending_branch_prompt_goes_to_the_postdoc_once_for_a_new_pull_request(
    tmp_path,
):
    lab = lab3(tmp_path)
    waiting(lab, "P-002", ("P-001", "x"))
    lab.sub.ask_waiting_review("P-001", "put code of PR-1 on the pending branch")
    assert reviews(lab) == [("P-002", "P-001", "postdoc")]
    lab.sub.ask_waiting_review("P-003", "has nothing")
    assert len(reviews(lab)) == 1


# ------------------------------------------------------------------------------ the digest


def digest_of(lab, phase=3):
    records = [r for k in KINDS.values() for r in list_records(lab.notebook, k)]
    events = [Event.model_validate(e) for e in read_jsonl(lab.events.path)]
    return build_digest(DigestState(since="2000-01-01T00:00:00Z", until="2100-01-01T00:00:00Z", day="2026-12-14", events=events, decisions=read_decisions(lab.decisions.path), records=records, approval_requests=[], runs=[], charges={}, pools={}, candidates=[], refusals={}, phase=phase))  # fmt: skip


def test_the_digest_lists_the_problems_that_wait_with_the_ids_and_the_days_never_the_issue(
    tmp_path,
):
    lab = lab_with_three(tmp_path)
    waiting(lab, "P-002", ("P-001", "SECRET-ISSUE words"))
    waiting(lab, "P-003", ("P-002", "y"))
    waiting(lab, "P-003")
    digest, text = digest_of(lab)
    assert digest.facts["problems_waiting"] == {
        "P-002": {
            "on": ["P-001"],
            "days": digest.facts["problems_waiting"]["P-002"]["days"],
        }
    }
    assert digest.facts["problems_waiting"]["P-002"]["days"] >= 0
    assert "## Problems that wait on others" in text and "P-002 waits on P-001, for" in text and "SECRET-ISSUE" not in text and "P-003 waits" not in text  # fmt: skip
    assert "problems_waiting" not in digest_of(lab, phase=2)[0].facts


# ------------------------------------------------------------------------------ the consoles


@pytest.mark.parametrize("who", ["professor", "stand_in"])
def test_both_consoles_set_and_clear_what_a_problem_waits_on_with_the_csrf_token(
    tmp_path, who
):
    lab = lab3(tmp_path)
    rig = Rig(tmp_path / "console", who, lab=lab)
    assert rig.login().status_code == 303
    page = rig.get("/").text
    assert 'action="/waiting"' in page and "Waits on: no problem" in page
    assert (
        rig.post(
            "/waiting", {"problem": "P-002", "waits_on": "P-001: the <b>loss</b> bug"}
        ).status_code
        == 403
    )  # no token
    assert entries(lab) == []
    assert rig.act(
        "/waiting", problem="P-002", waits_on="P-001: the <b>loss</b> bug"
    ).status_code in (200, 303)
    assert entries(lab) == [("P-001", "the <b>loss</b> bug")]
    d = [d for d in read_decisions(lab.decisions.path) if d.kind == "waiting"][-1]
    assert d.by == who
    page = rig.get("/").text
    assert (
        "Waits on: P-001" in page
        and "<b>loss</b>" not in page
        and "&lt;b&gt;loss&lt;/b&gt;" in page
    )
    assert events_of(lab, "problem.waiting")[-1]["data"]["agent"] == [
        "postdoc",
        "student2-g1",
    ]
    assert rig.act("/waiting", problem="P-002", waits_on="").status_code in (200, 303)
    assert entries(lab) == []


def test_a_console_refusal_is_shown_and_writes_nothing_and_the_form_exists_only_from_phase_3(
    tmp_path,
):
    lab = lab3(tmp_path)
    rig = Rig(tmp_path / "console", "professor", lab=lab)
    assert rig.login().status_code == 303
    for text in ("P-002: itself", "P-009: nobody", "P-001 no colon"):
        assert rig.act("/waiting", problem="P-002", waits_on=text).status_code in (
            400,
            409,
        )
    assert entries(lab) == [] and not [
        d for d in read_decisions(lab.decisions.path) if d.kind == "waiting"
    ]
    old = Rig(tmp_path / "old", "professor", lab=lab3(tmp_path / "two", phase=2))
    assert old.login().status_code == 303
    assert 'action="/waiting"' not in old.get("/").text
    assert old.act("/waiting", problem="P-002", waits_on="P-001: x").status_code == 404
    assert PHASE_3["lab"]["phase"] == 3
