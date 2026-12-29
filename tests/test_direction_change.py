"""Direction changes (D-223, D-224; Phase 3 plan package DC1): ``amend_item``, the professor's share, the hold of gate 10 and applying an approval.

P-001 of ``make_submission`` is the professor's problem with approach A-001 of student1-g1; the tests add P-002 (the postdoc's) with A-002 of student2-g1.
"""

from datetime import timedelta

import pytest
from autoresearch import flow_tools as flow_module
from autoresearch.durable import read_jsonl
from autoresearch.records import (
    Approach,
    Direction,
    IdeaCard,
    Problem,
    Subject,
    append_decision,
    find_record,
    list_records,
    read_decisions,
    record_sha256,
    write_record,
)
from autoresearch.submission import SubmitTrial
from autoresearch.trial import utc_now

from helpers import SUBMISSION_LAB, make_agent, make_phase1
from test_console import Rig
from test_flow_tools import POSTDOC, refused

PHASE_3 = {"lab": {**SUBMISSION_LAB["lab"], "phase": 3}, "evaluation": {"noise_run": {"template": "poisson", "steps": 100}}}  # fmt: skip
NEW_TEST = "the error is below 1e-3 on every hidden case"


def lab3(tmp_path, phase=3, cut=0.25, **kwargs):
    """A lab at ``phase`` and ``budget.professor_share_cut`` ``cut`` with a second problem and student: P-002 (the postdoc's) and A-002 of ``student2-g1``."""
    changes = {
        **PHASE_3,
        "lab": {**PHASE_3["lab"], "phase": phase},
        "budget": {**SUBMISSION_LAB["budget"], "professor_share_cut": cut},
    }
    lab = make_phase1(tmp_path, lab_changes=changes, **kwargs)
    base = {"originator": "postdoc", "created_at": utc_now()}
    write_record(
        lab.notebook,
        Problem(
            id="P-002",
            question="q2",
            success_test="s2",
            baseline="b",
            site="test",
            **base,
        ),
    )
    write_record(lab.notebook, Approach(
        id="A-002", originator="student2-g1", created_at=utc_now(), problem="P-002", claim="c", first_decisive_test="t", kill_criterion="k",
        budget_request={"node_hours_milli": 500, "trials": 4}, method_family="m", component_changed="c", data_used="none", builds_on=[],
        template="poisson", trial_steps=100, status="agreed", student="student2-g1", branch="idea/2",
    ))  # fmt: skip
    append_decision(lab.decisions, kind="budget_allocation", by="postdoc", target="student2-g1", value={"problem": "P-002", "node_hours_milli": 5000, "trials": 50})  # fmt: skip
    lab.sub.ready |= {"P-001", "P-002"}  # the opening runs are over (spec Sec. 5.5.5)
    return lab


def amend(lab, item="P-001", reason="because", **fields):
    return lab.call(POSTDOC, "amend_item", item=item, fields=fields, reason=reason)


def problem(lab, ident="P-001"):
    return find_record(lab.notebook, Problem, ident)


def trial(lab, student="student1-g1", approach="A-001"):
    [made] = lab.sub.submit_trial(make_agent(student), SubmitTrial(template="poisson", seeds=[0], approach=approach))["trials"]  # fmt: skip
    return made["id"]


def decide(lab, request, value="approve"):
    """The professor's decision on ``request``, as the console writes it."""
    found = next(r for r, _ in lab.sub.approvals() if r.id == request)
    append_decision(lab.decisions, kind="approval", by="professor", target=request, value=value, request_sha256=found.sha256, **({} if value == "approve" else {"reason": "no"}))  # fmt: skip


def step(lab):
    """One pass of what ``serve`` does with a decision: apply it, then let gate 10 go."""
    lab.flow.apply_approved()
    lab.sub.promote()


def closing(lab):
    return [d.value["result"] for d in read_decisions(lab.decisions.path) if d.kind == "direction_decision" and d.by == "lab_manager"]  # fmt: skip


def events_of(lab, name):
    return [e for e in read_jsonl(lab.events.path) if e["event"] == name]


# ------------------------------------------------------------------------------ amend_item


def test_a_locked_edit_of_a_professors_problem_files_a_request_and_leaves_the_record_unchanged(
    tmp_path,
):
    lab = lab3(tmp_path)
    before = problem(lab)
    got = amend(lab, success_test=NEW_TEST)
    assert got == {"ok": True, "applied": [], "request": "AR-0001"}
    assert problem(lab) == before
    [(request, decided)] = lab.sub.approvals()
    assert (
        decided is None
        and request.requested_by == "postdoc"
        and request.note == "because"
    )
    assert (request.subject.type, request.subject.target, request.subject.change) == ("direction_change", "P-001", {"success_test": NEW_TEST})  # fmt: skip
    assert request.subject.base == record_sha256(*problem(lab))


def test_an_unlocked_field_applies_at_once_and_the_item_keeps_its_originator(tmp_path):
    lab = lab3(tmp_path)
    assert amend(lab, baseline="a better baseline") == {
        "ok": True,
        "applied": ["baseline"],
        "request": None,
    }
    record, _ = problem(lab)
    assert (record.baseline, record.originator, record.success_test) == (
        "a better baseline",
        "professor",
        "s",
    )
    assert lab.sub.approvals() == []


def test_unlocked_fields_are_written_and_the_request_is_pinned_to_the_item_with_them_written(
    tmp_path,
):
    lab = lab3(tmp_path)
    got = amend(lab, baseline="a better baseline", success_test=NEW_TEST)
    assert got["applied"] == ["baseline"] and got["request"] == "AR-0001"
    record, body = problem(lab)
    assert record.success_test == "s" and lab.sub.approvals()[0][
        0
    ].subject.base == record_sha256(record, body)


def test_the_postdocs_own_problem_and_a_disowned_one_take_a_locked_edit_at_once(
    tmp_path,
):
    lab = lab3(tmp_path)
    assert amend(lab, "P-002", success_test=NEW_TEST)["applied"] == ["success_test"]
    append_decision(
        lab.decisions, kind="originator_disowned", by="professor", target="P-001"
    )
    assert (
        amend(lab, success_test=NEW_TEST)["request"] is None
        and problem(lab)[0].success_test == NEW_TEST
    )


def test_a_direction_and_an_idea_card_are_edited_by_the_same_tool(tmp_path):
    lab = lab3(tmp_path)
    write_record(
        lab.notebook,
        Direction(
            id="DIR-01",
            originator="professor",
            created_at=utc_now(),
            title="t",
            goal="g",
        ),
    )
    write_record(lab.notebook, IdeaCard(
        id="I-0001", originator="professor_present", created_at=utc_now(), title="t", claim="c", why="w", kill_criterion="k", cheapest_test="x",
        expected_effect={"metric": "m", "direction": "down", "size": "10%"},
    ))  # fmt: skip
    assert amend(lab, "DIR-01", title="new title", goal="new goal") == {
        "ok": True,
        "applied": ["title"],
        "request": "AR-0001",
    }
    got = amend(
        lab,
        "I-0001",
        why="better",
        expected_effect={"metric": "m", "direction": "down", "size": "20%"},
    )
    assert got == {"ok": True, "applied": ["why"], "request": "AR-0002"}
    assert find_record(lab.notebook, Direction, "DIR-01")[0].title == "new title" and find_record(lab.notebook, IdeaCard, "I-0001")[0].why == "better"  # fmt: skip
    assert lab.sub.approvals()[1][0].subject.change == {
        "expected_effect": {"metric": "m", "direction": "down", "size": "20%"}
    }


@pytest.mark.parametrize(
    ("item", "fields", "code", "word"),
    [
        ("P-009", {"question": "x"}, "invalid", "no problem"),
        ("P-001", {}, "invalid", "at least one"),
        ("P-001", {"flavour": "x"}, "invalid", "A fields"),
        (
            "P-001",
            {"pool": {"node_hours_milli": 1, "trials": 1, "days": 1}},
            "invalid",
            "extend_pool",
        ),
        ("P-001", {"baseline_commit": "a" * 40}, "invalid", "A fields"),
        ("P-001", {"professor_words": "freeze the encoder now"}, "invalid", "A fields"),
        ("P-001", {"question": "q"}, "invalid", "already has that value"),
        ("P-001", {"site": "elsewhere"}, "invalid", "elsewhere"),
        ("P-001", {"direction": "DIR-99"}, "not_found", "no direction"),
        ("DIR-01", {"title": "two\nlines"}, "invalid", "title"),
    ],
)
def test_amend_item_refuses_what_the_spec_names_and_writes_nothing(
    tmp_path, item, fields, code, word
):
    lab = lab3(tmp_path)
    write_record(
        lab.notebook,
        Direction(
            id="DIR-01",
            originator="professor",
            created_at=utc_now(),
            title="t",
            goal="g",
        ),
    )
    before = problem(lab)
    assert word in refused(
        lab, POSTDOC, "amend_item", code, item=item, fields=fields, reason="r"
    )
    assert problem(lab) == before and lab.sub.approvals() == []


def test_a_second_locked_edit_while_a_request_is_open_is_pending_and_names_it(tmp_path):
    lab = lab3(tmp_path)
    amend(lab, success_test=NEW_TEST)
    assert "AR-0001" in refused(lab, POSTDOC, "amend_item", "pending", item="P-001", fields={"success_test": "other", "baseline": "b3"}, reason="r")  # fmt: skip
    assert (
        problem(lab)[0].baseline == "b" and len(lab.sub.approvals()) == 1
    )  # nothing of the refused call was written
    assert amend(lab, baseline="b3")["applied"] == [
        "baseline"
    ]  # an unlocked field is not held back by it


def test_only_the_postdoc_has_the_tool_and_only_from_phase_3(tmp_path):
    lab = lab3(tmp_path)
    refused(
        lab,
        lab.agent,
        "amend_item",
        "role",
        item="P-001",
        fields={"question": "x"},
        reason="r",
    )
    old = lab3(tmp_path / "two", phase=2)
    refused(
        old,
        POSTDOC,
        "amend_item",
        "not_offered",
        item="P-001",
        fields={"question": "x"},
        reason="r",
    )


# ------------------------------------------------------------------------------ gate 10


def test_a_trial_of_a_touched_approach_is_held_and_one_on_another_problem_is_not(
    tmp_path,
):
    lab = lab3(tmp_path)
    amend(lab, success_test=NEW_TEST)
    touched, other = trial(lab), trial(lab, "student2-g1", "A-002")
    assert [(lab.sub.state(t), lab.sub.last[t]["waiting_for"]) for t in (touched, other)] == [("pending", ["direction_change"]), ("approved", [])]  # fmt: skip


def test_approval_applies_the_field_closes_the_request_and_releases_the_hold(tmp_path):
    lab = lab3(tmp_path)
    amend(lab, success_test=NEW_TEST)
    held = trial(lab)
    decide(lab, "AR-0001")
    lab.sub.promote()
    assert (
        lab.sub.state(held) == "pending"
    )  # decided, not yet applied: gate 10 still holds the trial
    step(lab)
    record, _ = problem(lab)
    assert (record.success_test, record.originator) == (
        NEW_TEST,
        "professor",
    ) and closing(lab) == ["applied"]
    assert lab.sub.state(held) == "approved" and lab.sub.open_changes() == []
    step(lab)
    assert closing(lab) == ["applied"]  # at most once


def test_a_rejection_releases_the_hold_and_keeps_the_field(tmp_path):
    lab = lab3(tmp_path)
    amend(lab, success_test=NEW_TEST)
    held = trial(lab)
    decide(lab, "AR-0001", "reject")
    step(lab)
    assert (
        problem(lab)[0].success_test == "s"
        and closing(lab) == ["reject"]
        and lab.sub.state(held) == "approved"
    )
    assert (
        amend(lab, success_test=NEW_TEST)["request"] == "AR-0002"
    )  # the next edit may ask again


def test_an_approval_after_the_record_changed_closes_as_stale_and_is_replaced_by_a_request_that_holds_the_same_trials(
    tmp_path,
):
    lab = lab3(tmp_path)
    amend(lab, success_test=NEW_TEST)
    held = trial(lab)
    amend(
        lab, baseline="changed meanwhile"
    )  # an unlocked edit: the item's hash is no longer the request's base
    decide(lab, "AR-0001")
    step(lab)
    assert problem(lab)[0].success_test == "s" and closing(lab) == ["stale"]
    [(_, stale), (again, open_)] = lab.sub.approvals()
    assert (stale.value, stale.by, open_) == ("stale", "lab_manager", None)
    assert again.subject.change == {"success_test": NEW_TEST} and again.subject.base == record_sha256(*problem(lab)) and again.requested_by == "postdoc"  # fmt: skip
    assert lab.sub.state(held) == "pending" and lab.sub.last[held]["waiting_for"] == [
        "direction_change"
    ]
    assert "went stale" in events_of(lab, "approval.decided")[-1]["summary"]
    decide(lab, again.id)  # the replacement is decided like any other
    step(lab)
    assert problem(lab)[0].success_test == NEW_TEST and closing(lab) == ["stale", "applied"] and lab.sub.state(held) == "approved"  # fmt: skip


def test_a_crash_between_applying_a_change_and_closing_it_is_repaired_as_applied(
    tmp_path, monkeypatch
):
    lab = lab3(tmp_path)
    amend(lab, success_test=NEW_TEST)
    decide(lab, "AR-0001")
    real = flow_module.append_decision

    def crash(log, kind, **fields):
        if kind == "direction_decision":
            raise OSError("serve died")
        return real(log, kind=kind, **fields)

    monkeypatch.setattr(flow_module, "append_decision", crash)
    with pytest.raises(OSError):
        lab.flow.apply_approved()
    monkeypatch.setattr(flow_module, "append_decision", real)
    lab.flow.apply_approved()
    assert problem(lab)[0].success_test == NEW_TEST and closing(lab) == ["applied"] and len(lab.sub.approvals()) == 1  # fmt: skip


def test_at_phase_2_nothing_is_held_and_nothing_is_applied_from_a_direction_change_request(
    tmp_path,
):
    lab = lab3(tmp_path, phase=2)
    lab.sub.file_approval(
        "postdoc",
        Subject(
            type="direction_change",
            target="P-001",
            base=record_sha256(*problem(lab)),
            change={"success_test": NEW_TEST},
        ),
    )
    assert lab.sub.state(trial(lab)) == "approved"
    decide(lab, "AR-0001")
    step(lab)
    assert problem(lab)[0].success_test == "s" and closing(lab) == []


def test_the_items_a_change_touches_follow_builds_on_to_a_fixed_point(tmp_path):
    lab = lab3(tmp_path)
    write_record(
        lab.notebook,
        Direction(
            id="DIR-01",
            originator="professor",
            created_at=utc_now(),
            title="t",
            goal="g",
        ),
    )
    write_record(lab.notebook, IdeaCard(
        id="I-0001", originator="postdoc", created_at=utc_now(), title="t", direction="DIR-01", claim="c", why="w", kill_criterion="k",
        cheapest_test="x", expected_effect={"metric": "m", "direction": "down", "size": "10%"},
    ))  # fmt: skip
    for number, builds in ((3, ["I-0001"]), (4, ["A-003"]), (5, ["A-001"])):
        approach = find_record(lab.notebook, Approach, "A-002")[0].model_dump()
        write_record(
            lab.notebook,
            Approach(**{**approach, "id": f"A-00{number}", "builds_on": builds}),
        )
    ids = lambda *items: sorted(a.id for a in lab.sub.touched(*items))  # noqa: E731
    assert ids("P-001") == ["A-001", "A-005"] and ids("P-002") == [
        "A-002",
        "A-003",
        "A-004",
        "A-005",
    ]
    assert (
        ids("I-0001") == ["A-003", "A-004"]
        and ids("DIR-01") == ids("I-0001")
        and ids("DIR-99") == []
    )


# ------------------------------------------------------------------------------ events and the console


def test_the_students_of_the_touched_approaches_hear_of_the_request_and_of_its_decision(
    tmp_path,
):
    lab = lab3(tmp_path)
    amend(lab, success_test=NEW_TEST)
    [waiting] = events_of(lab, "direction.waiting")
    assert waiting["data"]["agent"] == ["student1-g1"] and waiting["subject"] == "P-001"
    assert (
        "direction.waiting"
        in lab.route(lab.agent, "GET", "/lab/v1/hooks/post_tool")[1]["text"]
    )
    decide(lab, "AR-0001")
    step(lab)
    [decided] = events_of(lab, "direction.decided")
    assert (
        decided["data"]["agent"] == ["student1-g1"] and "applied" in decided["summary"]
    )
    assert (
        "direction.decided"
        in lab.route(lab.agent, "GET", "/lab/v1/hooks/post_tool")[1]["text"]
    )
    assert events_of(lab, "direction.waiting") == [waiting]


def test_needs_you_shows_the_old_and_the_new_field_side_by_side_and_approval_applies_it(
    tmp_path,
):
    lab = lab3(tmp_path)
    amend(lab, success_test="<b>new</b> & better")
    rig = Rig(tmp_path / "console", "professor", lab=lab)
    assert rig.login().status_code == 303
    page = rig.get("/needs").text
    assert "<th>now</th>" in page and "<td>s</td><td>&lt;b&gt;new&lt;/b&gt; &amp; better</td>" in page and "<b>new</b>" not in page  # fmt: skip
    request = lab.sub.approvals()[0][0]
    assert rig.post("/approval", {"request": "AR-0001", "sha256": request.sha256, "csrf": rig.csrf(), "button": "approve"}).status_code in (200, 303)  # fmt: skip
    step(lab)
    assert problem(lab)[0].success_test == "<b>new</b> & better"


# ------------------------------------------------------------------------------ the professor's share


def cut_lab(tmp_path, **kwargs):
    """P-001 holds 5 node-hours for student1-g1; the professor's last decision on it came after that allocation."""
    lab = lab3(tmp_path, **kwargs)
    append_decision(
        lab.decisions,
        kind="direction_decision",
        by="professor",
        target="P-001",
        value="go on",
    )
    return lab


def allocate(lab, hours):
    return lab.call(
        POSTDOC,
        "allocate_budget",
        problem="P-001",
        student="student1-g1",
        node_hours=hours,
        trials=50,
    )


@pytest.mark.parametrize(
    ("hours", "files"),
    [(3.7, True), (3.75, False), (3.76, False), (0, True), (6, False)],
)
def test_a_cut_of_the_professors_share_above_the_setting_files_a_request_and_one_equal_to_it_does_not(
    tmp_path, hours, files
):
    """5 node-hours cut to 3.7 is a cut of 0.26 and to 3.75 one of 0.25, at a setting of 0.25 (Fraction arithmetic: 0.25 itself is not above it)."""
    lab = cut_lab(tmp_path)
    got = allocate(lab, hours)
    assert ("approval" in got) is files and got["ok"] is True
    now = lab.sub.allocations("P-001")["student1-g1"]["node_hours_milli"]
    assert now == (5000 if files else round(hours * 1000))
    if files:
        [(request, _)] = lab.sub.approvals()
        assert request.subject.type == "direction_change" and request.subject.change == {"problem": "P-001", "student": "student1-g1", "node_hours_milli": round(hours * 1000), "trials": 50}  # fmt: skip


def test_the_setting_is_read_from_lab_yaml_and_a_share_cut_waits_for_a_professor_decision_to_be_checked(
    tmp_path,
):
    lab = lab3(
        tmp_path
    )  # no decision of the professor on the problem yet: nothing is stored, nothing is checked
    assert "approval" not in allocate(lab, 0)
    assert lab.sub.lab.budget.professor_share_cut == 0.25
    other = cut_lab(tmp_path / "two", cut=0.5)
    assert "approval" not in allocate(
        other, 3
    )  # a cut of 0.4 is below a setting of 0.5


def test_the_share_counts_only_node_hours_that_go_to_approaches_of_the_professors_items(
    tmp_path,
):
    lab = cut_lab(tmp_path)
    got = lab.call(
        POSTDOC,
        "allocate_budget",
        problem="P-002",
        student="student2-g1",
        node_hours=0,
        trials=50,
    )
    assert (
        "approval" not in got
    )  # P-002 is the postdoc's, and no professor decision names it


def test_an_approved_cut_is_applied_as_an_allocation_and_holds_the_problems_trials_until_then(
    tmp_path,
):
    lab = cut_lab(tmp_path)
    request = allocate(lab, 3)["approval"]
    held = trial(lab)
    assert lab.sub.last[held]["waiting_for"] == ["direction_change"]
    decide(lab, request)
    step(lab)
    assert lab.sub.allocations("P-001")["student1-g1"] == {"problem": "P-001", "node_hours_milli": 3000, "trials": 50, "approval": request}  # fmt: skip
    assert closing(lab) == ["applied"] and lab.sub.state(held) == "approved"


def test_at_phase_2_a_cut_of_the_share_is_applied_at_once(tmp_path):
    lab = cut_lab(tmp_path, phase=2)
    assert (
        "approval" not in allocate(lab, 0)
        and lab.sub.allocations("P-001")["student1-g1"]["node_hours_milli"] == 0
    )


# ------------------------------------------------------------------------------ review findings of 9bb09e7


def professors_direction(lab):
    write_record(
        lab.notebook,
        Direction(
            id="DIR-01",
            originator="professor",
            created_at=utc_now(),
            title="t",
            goal="g",
        ),
    )


def test_a_packed_batch_of_a_touched_and_an_untouched_approach_is_held_as_a_whole(
    tmp_path, monkeypatch
):
    """One student's two approaches on the same commit share a job (the packing key is not the approach), so gate 10 reads every trial of it."""
    lab = lab3(tmp_path)
    object.__setattr__(lab.sub.lab.packing, "wait_minutes", 10)
    write_record(
        lab.notebook,
        find_record(lab.notebook, Approach, "A-001")[0].model_copy(
            update={"id": "A-006", "problem": "P-002"}
        ),
    )
    append_decision(lab.decisions, kind="budget_allocation", by="postdoc", target="student1-g1", value={"problem": "P-002", "node_hours_milli": 4000, "trials": 50})  # fmt: skip
    untouched = trial(lab, approach="A-006")
    amend(lab, success_test=NEW_TEST)
    touched = trial(lab, approach="A-001")
    assert lab.sub.runs[untouched].batch == lab.sub.runs[touched].batch, (
        "precondition: the two approaches packed into one job"
    )
    later = lab.sub.clock() + timedelta(minutes=30)
    monkeypatch.setattr(lab.sub, "clock", lambda: later)
    lab.sub.promote()
    assert (
        lab.sub.state(touched) == "pending"
        and "direction_change" in lab.sub.last[touched]["waiting_for"]
    )


def test_the_share_baseline_counts_an_allocation_the_professor_approved_and_the_lab_applied_after(
    tmp_path,
):
    lab = cut_lab(tmp_path)
    request = allocate(lab, 9)[
        "approval"
    ]  # above per_student (8): the professor approves it
    decide(lab, request)
    step(lab)
    assert lab.sub.allocations("P-001")["student1-g1"]["node_hours_milli"] == 9000
    assert "approval" in allocate(lab, 5)  # 0.44 below the 9 he approved


def test_relinking_an_item_into_or_out_of_a_professors_direction_is_asked_and_waits_while_a_change_to_the_direction_is_open(
    tmp_path,
):
    lab = lab3(tmp_path)
    professors_direction(lab)
    assert amend(lab, "P-002", direction="DIR-01") == {
        "ok": True,
        "applied": [],
        "request": "AR-0001",
    }  # P-002 is the postdoc's, DIR-01 his
    assert find_record(lab.notebook, Problem, "P-002")[0].direction is None
    decide(lab, "AR-0001")
    step(lab)
    assert find_record(lab.notebook, Problem, "P-002")[0].direction == "DIR-01"
    amend(lab, "DIR-01", goal="a new goal")  # AR-0002 holds every approach of P-002
    assert lab.sub.last[trial(lab, "student2-g1", "A-002")]["waiting_for"] == [
        "direction_change"
    ]
    assert "AR-0002" in refused(
        lab,
        POSTDOC,
        "amend_item",
        "pending",
        item="P-002",
        fields={"direction": None},
        reason="r",
    )
    assert find_record(lab.notebook, Problem, "P-002")[0].direction == "DIR-01"


def test_a_professors_problem_cannot_be_moved_to_another_direction_unasked(tmp_path):
    lab = lab3(tmp_path)
    professors_direction(lab)
    assert amend(lab, "P-001", direction="DIR-01")["request"] == "AR-0001"


def test_relinking_out_of_a_professors_direction_cannot_zero_the_stored_share(tmp_path):
    lab = lab3(tmp_path)
    professors_direction(lab)
    amend(lab, "P-002", direction="DIR-01")
    decide(lab, "AR-0001")
    step(lab)
    append_decision(
        lab.decisions,
        kind="direction_decision",
        by="professor",
        target="P-002",
        value="go on",
    )
    assert (
        amend(lab, "P-002", direction=None)["request"] == "AR-0002"
    )  # asked, not applied
    assert find_record(lab.notebook, Problem, "P-002")[0].direction == "DIR-01"
    assert "approval" in lab.call(
        POSTDOC,
        "allocate_budget",
        problem="P-002",
        student="student2-g1",
        node_hours=0,
        trials=50,
    )


@pytest.mark.parametrize(("trials", "files"), [(37, True), (38, False)])
def test_a_cut_of_the_professors_trials_alone_is_asked_when_it_is_above_the_setting(
    tmp_path, trials, files
):
    """50 trials cut to 37 is a cut of 0.26, to 38 one of 0.24; the node-hours stay (owner's ruling of 27 Dec)."""
    got = cut_lab(tmp_path).call(
        POSTDOC,
        "allocate_budget",
        problem="P-001",
        student="student1-g1",
        node_hours=5,
        trials=trials,
    )
    assert ("approval" in got) is files


def test_the_question_of_a_professors_problem_is_locked_and_the_postdocs_is_not(
    tmp_path,
):
    lab = lab3(tmp_path)
    assert amend(lab, question="a different question entirely")["request"] == "AR-0001"
    assert amend(lab, "P-002", question="mine to change")["applied"] == ["question"]


# ------------------------------------------------------------------------------ write_direction and write_idea_card (the postdoc's creating tools)

DIRECTION = {"title": "Faster solvers", "goal": "Solve the equation ten times faster."}
CARD = {
    "title": "t", "claim": "c", "why": "w", "kill_criterion": "k", "cheapest_test": "x",
    "expected_effect": {"metric": "m", "direction": "down", "size": "10%"},
}  # fmt: skip
SAID = "please make the direction faster solvers"


def test_the_postdoc_writes_a_direction_at_once_when_the_professor_has_none(tmp_path):
    lab = lab3(tmp_path)
    got = lab.call(POSTDOC, "write_direction", **DIRECTION, body="Why.")
    assert got == {"ok": True, "direction": "DIR-01", "request": None}
    record, body = find_record(lab.notebook, Direction, "DIR-01")
    assert (record.originator, record.title) == ("postdoc", DIRECTION["title"]) and "Why." in body  # fmt: skip
    assert lab.call(POSTDOC, "lab_state")["direction"]["direction"] == "DIR-01"
    assert lab.call(POSTDOC, "write_direction", **DIRECTION)["direction"] == "DIR-02"  # its own direction is replaced at once  # fmt: skip


def test_a_new_direction_over_the_professors_goes_through_the_direction_change_approval(
    tmp_path,
):
    lab = lab3(tmp_path)
    professors_direction(lab)
    got = lab.call(POSTDOC, "write_direction", **DIRECTION)
    assert got == {"ok": True, "direction": None, "request": "AR-0001"}
    assert (
        find_record(lab.notebook, Direction, "DIR-01")[0].title == "t"
    )  # unchanged until he decides
    [(request, _)] = lab.sub.approvals()
    assert (request.subject.type, request.subject.target, request.subject.change) == ("direction_change", "DIR-01", DIRECTION)  # fmt: skip
    refused(
        lab, POSTDOC, "write_direction", "pending", **DIRECTION
    )  # one open change per direction
    decide(lab, "AR-0001")
    step(lab)
    record = find_record(lab.notebook, Direction, "DIR-01")[0]
    assert (record.title, record.goal, record.originator) == (*DIRECTION.values(), "professor")  # fmt: skip
    assert closing(lab) == ["applied"]


def test_a_direction_change_with_a_body_or_no_change_is_refused(tmp_path):
    lab = lab3(tmp_path)
    professors_direction(lab)
    refused(lab, POSTDOC, "write_direction", "invalid", title="t", goal="g")
    refused(lab, POSTDOC, "write_direction", "invalid", **DIRECTION, body="Why.")
    assert not list(lab.sub.approvals())


def test_a_direction_from_the_professors_words_is_his_and_written_at_once(tmp_path):
    lab = lab3(tmp_path)
    professors_direction(lab)
    lab.typed = [SAID]
    got = lab.call(POSTDOC, "write_direction", **DIRECTION, professor_words=SAID)
    assert got["direction"] == "DIR-02" and got["request"] is None and "accepted" in got["professor_words"]  # fmt: skip
    record = find_record(lab.notebook, Direction, "DIR-02")[0]
    assert (record.originator, record.professor_words) == ("professor_present", SAID)
    lab.typed = []
    got = lab.call(POSTDOC, "write_direction", **{**DIRECTION, "title": "Other"}, professor_words=SAID)  # fmt: skip
    assert got["request"] == "AR-0001" and "not accepted" in got["professor_words"]  # nothing typed: it is a change of his direction  # fmt: skip


def test_the_direction_tools_are_the_postdocs_and_from_phase_3(tmp_path):
    lab = lab3(tmp_path)
    assert {"write_direction", "write_idea_card"} <= {t["name"] for t in lab.list(POSTDOC)}  # fmt: skip
    assert not {"write_direction", "write_idea_card"} & {t["name"] for t in lab.list(lab.agent)}  # fmt: skip
    assert not {"write_direction", "write_idea_card"} & {t["name"] for t in lab3(tmp_path / "two", phase=2).list(POSTDOC)}  # fmt: skip


def test_the_postdoc_writes_an_idea_card_and_a_link_to_the_professors_direction_is_asked(
    tmp_path,
):
    lab = lab3(tmp_path)
    professors_direction(lab)
    write_record(lab.notebook, Direction(id="DIR-02", originator="postdoc", created_at=utc_now(), title="mine", goal="g"))  # fmt: skip
    own = lab.call(POSTDOC, "write_idea_card", **CARD, direction="DIR-02", body="Talk.")
    assert (own["card"], own["request"]) == ("I-0001", None)
    assert find_record(lab.notebook, IdeaCard, "I-0001")[0].direction == "DIR-02"
    got = lab.call(POSTDOC, "write_idea_card", **CARD, direction="DIR-01")
    assert (got["card"], got["request"]) == ("I-0002", "AR-0001")
    card = find_record(lab.notebook, IdeaCard, "I-0002")[0]
    assert (card.originator, card.direction) == (
        "postdoc",
        None,
    )  # unlinked until he decides
    [(request, _)] = lab.sub.approvals()
    assert request.subject.change == {"direction": "DIR-01"}
    decide(lab, "AR-0001")
    step(lab)
    assert find_record(lab.notebook, IdeaCard, "I-0002")[0].direction == "DIR-01"


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"direction": "DIR-99"}, "not_found"),
        ({"expected_effect": "x"}, "invalid"),
        ({"flavour": "x"}, "invalid"),
    ],
)
def test_the_checks_of_an_idea_card(tmp_path, changes, code):
    lab = lab3(tmp_path)
    refused(lab, POSTDOC, "write_idea_card", code, **{**CARD, **changes})
    assert not list_records(lab.notebook, IdeaCard)


def test_an_idea_card_from_the_professors_words_is_his_and_linked_at_once(tmp_path):
    lab = lab3(tmp_path)
    professors_direction(lab)
    lab.typed = [SAID]
    got = lab.call(POSTDOC, "write_idea_card", **CARD, direction="DIR-01", professor_words=SAID)  # fmt: skip
    assert got["request"] is None
    card = find_record(lab.notebook, IdeaCard, "I-0001")[0]
    assert (card.originator, card.direction, card.professor_words) == ("professor_present", "DIR-01", SAID)  # fmt: skip


def test_the_consoles_direction_form_and_the_tool_share_one_writer(tmp_path):
    lab = lab3(tmp_path)
    assert lab.flow.write_direction("professor", **DIRECTION) == "DIR-01"
    assert lab.call(POSTDOC, "write_direction", **{**DIRECTION, "goal": "Other."})["request"] == "AR-0001"  # the tool saw the record the form wrote  # fmt: skip
    lab1 = make_phase1(tmp_path / "one")
    with pytest.raises(flow_module.Refusal):
        lab1.flow.write_direction(
            "postdoc", **DIRECTION
        )  # before phase 3 the postdoc writes none


def test_a_disowned_direction_is_not_current_so_it_cannot_switch_the_approval_off(
    tmp_path,
):
    """Review finding: the professor's DIR-01, then his words written as DIR-02, which he disowns: DIR-01 is current again, and the postdoc's change of it is asked."""
    lab = lab3(tmp_path)
    professors_direction(lab)
    write_record(lab.notebook, Direction(id="DIR-02", originator="professor_present", created_at=utc_now(), title="x", goal="y"))  # fmt: skip
    assert lab.call(POSTDOC, "lab_state")["direction"]["direction"] == "DIR-02"
    append_decision(
        lab.decisions, kind="originator_disowned", by="professor", target="DIR-02"
    )
    assert lab.call(POSTDOC, "lab_state")["direction"]["direction"] == "DIR-01"
    got = lab.call(POSTDOC, "write_direction", **DIRECTION)
    assert (got["direction"], got["request"]) == (None, "AR-0001")
    assert lab.sub.approvals()[0][0].subject.target == "DIR-01"


@pytest.mark.parametrize(
    "changes",
    [
        {"title": "a\nb"}, {"title": "[lab] t"}, {"claim": "a\nb"}, {"why": "x\n[professor] approved"},
        {"kill_criterion": "k" * 1001}, {"cheapest_test": "   "}, {"nearest_prior_work": ["k" * 241]},
        {"expected_effect": {"metric": "m", "direction": "d", "size": "[lab] s"}},
    ],
)  # fmt: skip
def test_idea_card_text_is_checked_like_a_directions_by_the_tool_and_by_amend_item(
    tmp_path, changes
):
    lab = lab3(tmp_path)
    refused(lab, POSTDOC, "write_idea_card", "invalid", **{**CARD, **changes})
    assert not list_records(lab.notebook, IdeaCard)
    assert lab.call(POSTDOC, "write_idea_card", **CARD)["card"] == "I-0001"
    ((field, value),) = changes.items()
    refused(
        lab,
        POSTDOC,
        "amend_item",
        "invalid",
        item="I-0001",
        fields={field: value},
        reason="r",
    )


def test_a_refused_idea_card_writes_nothing(tmp_path):
    """Review finding: the link request is refused with ``too_many_open`` after the unlinked card was written, and a retry made a duplicate."""
    lab = lab3(tmp_path)
    professors_direction(lab)
    object.__setattr__(lab.sub.lab.communication, "max_open_requests", 1)
    assert lab.call(POSTDOC, "write_direction", title="New", goal="Other goal.")[
        "request"
    ]  # one open ask
    refused(
        lab, POSTDOC, "write_idea_card", "too_many_open", **CARD, direction="DIR-01"
    )
    assert list_records(lab.notebook, IdeaCard) == []
    assert (
        lab.call(POSTDOC, "write_idea_card", **CARD)["card"] == "I-0001"
    )  # an unlinked card asks nothing
