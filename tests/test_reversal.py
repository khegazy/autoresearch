"""Reversal, rejection tags and alert holds (Phase 3 plan package DC2; spec Sec. 3.2, Sec. 4; Plan L294, L531).

``lab3`` of ``test_direction_change`` is P-001 with A-001 (student1-g1) and P-002 with A-002 (student2-g1); the tests add A-003, a refinement
of student1-g1 that builds on A-001, and A-004 of student2-g1 that builds on A-001. Trials are planted counted, as a lab that ran for a while holds them.
"""

from types import SimpleNamespace

import pytest
from autoresearch.checkers import Checkers
from autoresearch.durable import read_jsonl
from autoresearch.flow_tools import ClearAlert, WriteHandoff
from autoresearch.lab_tools import Refusal
from autoresearch.lab_view import STUDENT_BLOCK
from autoresearch.records import (
    Alert,
    Approach,
    Candidate,
    Finding,
    Handoff,
    Problem,
    Report,
    Response,
    append_decision,
    find_record,
    list_records,
    read_decisions,
    record_sha256,
    write_record,
    write_state_json,
)
from autoresearch.submission import SubmitTrial
from autoresearch.trial import utc_now
from pydantic import ValidationError

from helpers import init_project, make_agent, plant_lab, plant_run
from test_checkers import git
from test_console import Rig
from test_direction_change import PHASE_3, lab3

NOW = "2026-12-22T10:00:00Z"
CASES = {"c1": {"rel_l2": 0.4}}


def approach(lab, ident, student, builds_on=(), refines=None, status="agreed"):
    write_record(lab.notebook, Approach(
        id=ident, originator=student, created_at=utc_now(), problem="P-001", claim="c", first_decisive_test="t", kill_criterion="k",
        budget_request={"node_hours_milli": 500, "trials": 4}, method_family="m", component_changed="c", data_used="none", builds_on=list(builds_on),
        template="poisson", trial_steps=100, status=status, student=student, branch=f"idea/{ident}", refines=refines,
    ))  # fmt: skip


def planted(lab, ident, student, seed=0, state="counted", **record):
    return plant_run(
        lab,
        "agent",
        seed,
        state=state,
        approach=ident,
        student=student,
        cases=CASES,
        **record,
    )


def world(tmp_path, phase=3):
    """lab3 with A-003 (a refinement of student1-g1 building on A-001) and A-004 (student2-g1, building on A-001), one counted trial each, and A-001's own."""
    lab = lab3(tmp_path, phase=phase)
    approach(lab, "A-003", "student1-g1", builds_on=["A-001"], refines="baseline")
    approach(lab, "A-004", "student2-g1", builds_on=["A-001"])
    lab.t = {name: planted(lab, ident, student, seed) for seed, (name, ident, student) in enumerate((("a1", "A-001", "student1-g1"), ("a2", "A-002", "student2-g1"), ("a3", "A-003", "student1-g1"), ("a4", "A-004", "student2-g1")))}  # fmt: skip
    lab.checkers = Checkers(lab.sub, lab.tools, None)
    return lab


def states(lab):
    return {name: lab.sub.state(t) for name, t in lab.t.items()}


def tagged_events(lab):
    return [e for e in read_jsonl(lab.events.path) if e["event"] == "work.tagged"]


def news_for(lab, student):
    return lab.route(make_agent(student), "GET", "/lab/v1/hooks/post_tool")[1]["text"]


def reject_result(lab, report="RP-001"):
    """The postdoc accepts a report of A-001 and the professor rejects it, through the console's own form; return the rig."""
    lab.write_report(report)
    found, body = find_record(lab.notebook, Report, report)
    append_decision(lab.decisions, kind="mark", by="postdoc", target=report, value="accepted_by_postdoc", verdict="good", record_sha256=record_sha256(found, body))  # fmt: skip
    rig = Rig(lab.root / "console", "professor", lab=lab)
    assert rig.login().status_code == 303
    assert rig.act("/mark", report=report, sha256=record_sha256(found, body), button="reject", reason="the result is wrong").status_code in (200, 303)  # fmt: skip
    return rig


# ---------------------------------------------------------------------------------- the rejection spreads


def test_a_rejected_results_descendant_approach_is_tagged_and_its_student_told(
    tmp_path,
):
    lab = world(tmp_path)
    reject_result(lab)
    tags = lab.sub.tags()
    assert tags["built_on_rejected"] == {
        lab.t["a3"],
        lab.t["a4"],
    }  # A-003 and A-004 build on A-001; the rejected approach itself and A-002 do not
    assert tags["refinement_reversed"] == tags["alert_hold"] == set()
    [news] = tagged_events(lab)
    assert (news["subject"], news["data"]["agent"]) == (
        "A-001",
        ["student1-g1", "student2-g1"],
    )
    assert "work.tagged" in news_for(lab, "student2-g1") and "work.tagged" in news_for(
        lab, "student1-g1"
    )  # told after the next tool call
    lab.checkers.count()
    assert states(lab) == {
        "a1": "counted",
        "a2": "counted",
        "a3": "reviewed",
        "a4": "reviewed",
    }


def test_a_later_mark_that_sends_the_report_back_lifts_the_spread(tmp_path):
    lab = world(tmp_path)
    covered(lab)
    reject_result(lab)
    lab.checkers.count()
    found, body = find_record(lab.notebook, Report, "RP-001")  # fmt: skip
    append_decision(lab.decisions, kind="mark", by="professor", target="RP-001", value="sent_back_by_professor", reason="look again", record_sha256=record_sha256(found, body))  # fmt: skip
    lab.checkers.count()
    assert set(states(lab).values()) == {"counted"}


def test_a_rejection_tags_nothing_at_phase_2(tmp_path):
    lab = world(tmp_path, phase=2)
    reject_result(lab)
    assert lab.sub.tags() == {} and tagged_events(lab) == []
    lab.checkers.count()
    assert set(states(lab).values()) == {"counted"}


# ---------------------------------------------------------------------------------- counting, not scoring


def test_a_tagged_trial_stops_counting_and_its_candidates_rank_is_unchanged(tmp_path):
    lab = plant_lab(tmp_path, lab_changes=PHASE_3)
    lab.checkers = Checkers(lab.sub, lab.tools, None)
    before = lab.tools.ranked("P-001")
    mine = [
        t
        for t, r in lab.sub.runs.items()
        if r.kind == "agent" and r.approach == "A-001" and lab.sub.state(t) == "counted"
    ]
    other = next(
        t
        for t, r in lab.sub.runs.items()
        if r.kind == "agent" and r.approach == "A-002"
    )
    assert mine
    append_decision(lab.decisions, kind="refinement_reversal", by="professor", target="A-001", value={"node_hours_milli": 1, "trials": 1}, reason="a slip")  # fmt: skip
    lab.checkers.count()
    assert {lab.sub.state(t) for t in mine} == {"reviewed"} and lab.sub.state(
        other
    ) == "counted"
    assert all(lab.sub.last[t]["held_by"] == "refinement_reversed" for t in mine)
    assert (
        lab.tools.ranked("P-001") == before
    )  # the score and the verdict are not touched
    lab.checkers.count()  # a second pass changes nothing: the move back is not undone, and not repeated
    assert {lab.sub.state(t) for t in mine} == {"reviewed"}


def covered(lab):
    """Say that every commit is covered by a passed review, as ``Checkers.coverage`` does for a reviewed range."""
    lab.checkers.coverage = lambda approach, commits: SimpleNamespace(
        covered={c: "RV-001" for c in commits}
    )


def test_an_alert_hold_lifts_when_a_human_clears_the_alert_and_the_trial_then_counts_through_the_usual_checks(
    tmp_path,
):
    lab = world(tmp_path)
    append_decision(lab.decisions, kind="alert_hold", by="stand_in", target="AL-0001", value={"trials": [lab.t["a1"]]}, reason="suspect")  # fmt: skip
    lab.checkers.count()
    assert states(lab)["a1"] == "reviewed"
    append_decision(lab.decisions, kind="alert_cleared", by="professor", target="AL-0001", reason="a false alarm")  # fmt: skip
    lab.checkers.count()
    assert (
        states(lab)["a1"] == "reviewed"
    )  # not covered by a review: the usual checks do not count it
    covered(lab)
    lab.checkers.count()
    assert states(lab)["a1"] == "counted" and "held_by" not in lab.sub.last[lab.t["a1"]]


def test_a_postdocs_clear_lets_new_trials_go_but_does_not_lift_the_professors_hold(
    tmp_path,
):
    lab = world(tmp_path)
    covered(lab)
    write_record(lab.notebook, Alert(id="AL-0001", originator="postdoc", created_at=utc_now(), scope={"paths": ["model.py"]}, reason="a bug", main_commit="a" * 40))  # fmt: skip
    append_decision(lab.decisions, kind="alert_hold", by="professor", target="AL-0001", value={"trials": [lab.t["a1"]]}, reason="suspect")  # fmt: skip
    lab.checkers.count()
    assert states(lab)["a1"] == "reviewed"
    lab.flow.clear_alert(
        make_agent("postdoc"), ClearAlert(alert="AL-0001", reason="looks fine to me")
    )
    lab.checkers.count()
    assert states(lab)["a1"] == "reviewed"  # only a human clear may lift a human hold


def test_a_lifted_tag_does_not_count_a_trial_that_a_rejected_capability_blocks(
    tmp_path,
):
    lab = world(tmp_path)
    covered(lab)
    t = lab.t["a1"]
    append_decision(lab.decisions, kind="alert_hold", by="professor", target="AL-0001", value={"trials": [t]}, reason="suspect")  # fmt: skip
    lab.checkers.count()
    lab.sub.pulls = SimpleNamespace(
        blocked=lambda commits: set(commits), pending=lambda commit: []
    )  # every commit is of a rejected pull request
    append_decision(lab.decisions, kind="alert_cleared", by="professor", target="AL-0001", reason="false alarm")  # fmt: skip
    lab.checkers.count()
    assert lab.sub.state(t) == "reviewed"


def held_then_cleared(lab, student_trial="a2"):
    """Tag one trial with the professor's hold, count (it goes back to ``reviewed``), then let the professor clear the alert."""
    t = lab.t[student_trial]
    write_record(lab.notebook, Alert(id="AL-0001", originator="postdoc", created_at=utc_now(), scope={"data": ["/nowhere"]}, reason="a bug", main_commit="a" * 40))  # fmt: skip  # matches no trial: only the stored list is held
    append_decision(lab.decisions, kind="alert_hold", by="professor", target="AL-0001", value={"trials": [t]}, reason="suspect")  # fmt: skip
    lab.checkers.count()
    assert lab.sub.state(t) == "reviewed"
    append_decision(lab.decisions, kind="alert_cleared", by="professor", target="AL-0001", reason="false alarm")  # fmt: skip
    return t


def test_a_record_that_cannot_be_read_keeps_its_trials_held_and_the_others_tagged(
    tmp_path,
):
    lab = world(tmp_path)
    covered(lab)
    held = held_then_cleared(lab)
    append_decision(lab.decisions, kind="mark", by="professor", target="RP-404", value="rejected_by_professor", reason="x", record_sha256="0" * 64)  # a mark on a report that cannot be read  # fmt: skip
    append_decision(lab.decisions, kind="refinement_reversal", by="professor", target="A-003", value={"node_hours_milli": 1, "trials": 1}, reason="x")  # fmt: skip
    lab.checkers.count()
    assert "underived" in lab.sub.tags()
    assert (
        lab.sub.state(held) == "reviewed"
    )  # its hold is lifted, but a rejection's descendants are unknown: nothing is promoted
    assert (
        states(lab)["a3"] == "reviewed" and states(lab)["a1"] == "counted"
    )  # the readable tag still applies, and what counted stays


def test_an_unreadable_candidate_file_makes_the_result_underived_until_it_is_mended(
    tmp_path,
):
    lab = world(tmp_path)
    covered(lab)
    held = held_then_cleared(lab)
    reject_result(lab)
    bad = lab.tools.candidate_dir / "P-001" / "C-P-001-09.json"
    bad.parent.mkdir(parents=True, exist_ok=True)
    bad.write_text("{not json")
    lab.checkers.count()
    assert "underived" in lab.sub.tags() and lab.sub.state(held) == "reviewed"
    bad.unlink()  # mended: the failed result was not kept, so the next call derives it again
    assert "underived" not in lab.sub.tags()
    lab.checkers.count()
    assert lab.sub.state(held) == "counted"


def test_an_unreadable_alert_holds_every_finished_trial(tmp_path):
    lab = world(tmp_path)
    write_record(lab.notebook, Alert(id="AL-0001", originator="postdoc", created_at=utc_now(), scope={"paths": ["model.py"]}, reason="a bug", main_commit="a" * 40))  # fmt: skip
    append_decision(lab.decisions, kind="alert_hold", by="professor", target="AL-0001", value={"trials": [lab.t["a1"]]}, reason="suspect")  # fmt: skip
    (lab.notebook / "alerts" / "AL-0001.md").write_text("---\nnot: [valid\n---\n")
    lab.checkers.count()
    assert set(states(lab).values()) == {
        "reviewed"
    }  # as ``open_alerts`` holds every new trial for an alert it cannot read


def test_a_human_may_clear_what_only_the_postdoc_cleared_and_needs_you_keeps_it_until_then(
    tmp_path,
):
    lab = world(tmp_path)
    write_record(lab.notebook, Alert(id="AL-0001", originator="postdoc", created_at=utc_now(), scope={"paths": ["model.py"]}, reason="a bug", main_commit="a" * 40))  # fmt: skip
    write_record(lab.notebook, Alert(id="AL-0002", originator="postdoc", created_at=utc_now(), scope={"paths": ["model.py"]}, reason="another", main_commit="a" * 40))  # fmt: skip
    postdoc, professor = make_agent("postdoc"), SimpleNamespace(lab_id="professor")
    lab.flow.clear_alert(postdoc, ClearAlert(alert="AL-0001", reason="fine"))
    lab.flow.clear_alert(postdoc, ClearAlert(alert="AL-0002", reason="fine"))
    with pytest.raises(Refusal, match="already cleared"):
        lab.flow.clear_alert(
            postdoc, ClearAlert(alert="AL-0001", reason="again")
        )  # a second clear by the postdoc is refused
    append_decision(lab.decisions, kind="alert_hold", by="professor", target="AL-0001", value={"trials": [lab.t["a1"]]}, reason="x")  # fmt: skip
    rig = Rig(lab.root / "console", "professor", lab=lab)
    assert rig.login().status_code == 303
    page = rig.get("/needs").text
    assert (
        'name="alert" value="AL-0001"' in page
        and 'name="alert" value="AL-0002"' not in page
    )  # the hold keeps AL-0001 on the page
    lab.flow.clear_alert(
        professor, ClearAlert(alert="AL-0001", reason="really fine")
    )  # the human clear lifts the hold
    with pytest.raises(Refusal, match="already cleared"):
        lab.flow.clear_alert(professor, ClearAlert(alert="AL-0001", reason="again"))
    assert 'name="alert" value="AL-0001"' not in rig.get("/needs").text
    assert (
        len([e for e in read_jsonl(lab.events.path) if e["event"] == "alert.cleared"])
        == 2
    )  # the news went out with each alert's first clear only


def test_an_alert_the_postdoc_cleared_can_still_be_held_by_the_professor(alerted):
    lab = alerted
    lab.flow.clear_alert(
        make_agent("postdoc"), ClearAlert(alert="AL-0001", reason="fine")
    )
    made = lab.flow.tag_work(
        "professor", "alert_hold", "AL-0001", "the postdoc is wrong"
    )
    assert made["tagged"] == sorted([lab.t["same"], lab.t["same_s2"]])


def test_a_trial_tagged_while_scored_waits_for_the_tag_and_counts_when_it_is_lifted(
    tmp_path,
):
    lab = world(tmp_path)
    t = lab.t["a1"]
    (
        lab.sub.move([t], "reviewed", review="RV-001"),
        lab.sub.move([t], "counted", review="RV-001"),
    )  # already counted: the tag moves it back
    append_decision(lab.decisions, kind="alert_hold", by="professor", target="AL-0001", value={"trials": [t]}, reason="x")  # fmt: skip
    lab.checkers.count()
    assert lab.sub.state(t) == "reviewed"


def test_the_decisions_check_their_value_and_their_writer(tmp_path):
    lab = world(tmp_path)
    for entry in (
        {
            "kind": "alert_hold",
            "by": "professor",
            "target": "AL-0001",
            "value": {"trials": []},
        },  # no reason
        {
            "kind": "alert_hold",
            "by": "postdoc",
            "target": "AL-0001",
            "value": {"trials": []},
            "reason": "r",
        },  # not a human
        {
            "kind": "refinement_reversal",
            "by": "professor",
            "target": "A-003",
            "value": {"trials": 1},
            "reason": "r",
        },  # a key missing
        {
            "kind": "refinement_reversal",
            "by": "professor",
            "target": "A-003",
            "value": "all",
            "reason": "r",
        },
    ):
        with pytest.raises(ValidationError):
            append_decision(lab.decisions, **entry)


# ---------------------------------------------------------------------------------- the alert hold


@pytest.fixture
def alerted(tmp_path):
    """A lab whose project has ``model.py`` on main, one trial at a commit that changed it and one at a commit that left it as it is, and an open alert on it."""
    lab = lab3(tmp_path)
    main = init_project(lab, {"model.py": "x = 1\n", "other.py": "y = 1\n"})
    project = lab.root / "project"
    lab.main, commits = main, {}
    for name, files in (
        ("changed", {"model.py": "x = 2\n"}),
        ("same", {"other.py": "y = 2\n"}),
    ):
        git(project, "checkout", "-q", "-B", name, main)
        for file, text in files.items():
            (project / file).write_text(text)
        git(project, "add", "-A"), git(project, "commit", "-qm", name)
        commits[name] = git(project, "rev-parse", "HEAD")
    write_record(lab.notebook, Alert(id="AL-0001", originator="postdoc", created_at=utc_now(), scope={"paths": ["model.py"]}, reason="a bug", main_commit=main))  # fmt: skip
    lab.t = {
        "changed": planted(lab, "A-001", "student1-g1", 0, commit=commits["changed"]),
        "same": planted(lab, "A-001", "student1-g1", 1, commit=commits["same"]),
        "same_s2": planted(lab, "A-002", "student2-g1", 2, commit=commits["same"]),
        "running": planted(
            lab, "A-001", "student1-g1", 3, state="running", commit=commits["same"]
        ),  # not finished: the gate holds it, the tag does not
        "hidden": plant_run(
            lab,
            "full_eval",
            4,
            state="counted",
            approach="A-001",
            commit=commits["same"],
        ),
    }
    lab.checkers = Checkers(lab.sub, lab.tools, None)
    return lab


def test_an_alert_hold_tags_only_finished_trials_whose_commit_holds_the_suspect_blob(
    alerted,
):
    lab = alerted
    made = lab.flow.tag_work(
        "professor", "alert_hold", "AL-0001", "the file is wrong on main"
    )
    assert made == {"tagged": sorted([lab.t["same"], lab.t["same_s2"]])}
    [decision] = (
        d for d in read_decisions(lab.decisions.path) if d.kind == "alert_hold"
    )
    assert (decision.by, decision.target, decision.value) == (
        "professor",
        "AL-0001",
        {"trials": made["tagged"]},
    )
    assert lab.sub.tags()["alert_hold"] == set(made["tagged"])
    lab.checkers.count()
    assert [
        lab.sub.state(lab.t[k]) for k in ("changed", "same", "same_s2", "hidden")
    ] == ["counted", "reviewed", "reviewed", "counted"]
    [news] = tagged_events(lab)
    assert news["data"]["agent"] == [
        "student1-g1",
        "student2-g1",
    ] and "work.tagged" in news_for(lab, "student2-g1")


def test_an_alert_hold_is_refused_for_a_cleared_alert_and_when_no_finished_trial_holds_the_blob(
    alerted,
):
    lab = alerted
    for t in ("same", "same_s2"):
        lab.sub.move(
            [lab.t[t]], "reviewed", review=None
        )  # a trial that counted, then left: still finished, so still held by the tag
    append_decision(
        lab.decisions,
        kind="alert_cleared",
        by="professor",
        target="AL-0001",
        reason="fixed",
    )
    with pytest.raises(Refusal, match="cleared"):
        lab.flow.tag_work("professor", "alert_hold", "AL-0001", "r")
    write_record(lab.notebook, Alert(id="AL-0002", originator="postdoc", created_at=utc_now(), scope={"paths": ["nothing_here.py"]}, reason="x", main_commit=lab.main))  # fmt: skip
    with pytest.raises(Refusal, match="no finished trial"):
        lab.flow.tag_work("professor", "alert_hold", "AL-0002", "r")
    assert [
        d for d in read_decisions(lab.decisions.path) if d.kind == "alert_hold"
    ] == []


def test_a_trial_running_at_the_hold_is_held_when_it_finishes_on_the_suspect_blob(
    alerted,
):
    lab = alerted
    lab.flow.tag_work("professor", "alert_hold", "AL-0001", "the file is wrong on main")
    t = lab.t[
        "running"
    ]  # at the commit with the suspect blob, not finished at the decision
    for step in ("finished", "scored", "reviewed", "counted"):
        lab.sub.move([t], step, review=None)
    lab.checkers.count()
    assert lab.sub.state(t) == "reviewed" and t in lab.sub.tags()["alert_hold"]


# ---------------------------------------------------------------------------------- the reversal


def test_the_reversal_cancels_a_trial_whose_submission_is_unsettled_as_cancel_trial_does(
    tmp_path,
):
    lab = world(tmp_path)
    t = planted(lab, "A-003", "student1-g1", 8, state="pending", batch="B-000009")
    lab.sub.move([t], "approved"), lab.sub.move([t], "submit_unknown")
    lab.flow.tag_work("professor", "refinement_reversal", "A-003", "a slip")
    assert (
        t in lab.sub.cancel_asked
    )  # applied when the submission settles, as for the student's own cancel


def test_the_write_off_is_the_charge_at_the_reversal_and_the_page_shows_the_current_charge_beside_it(
    tmp_path,
):
    lab = world(tmp_path)
    live = planted(lab, "A-003", "student1-g1", 7, state="running", batch="B-000009")
    lab.flow.tag_work("professor", "refinement_reversal", "A-003", "a slip")
    at_reversal = lab.sub.spent(kinds={"agent"}, approach="A-003")
    (lab.sub.state_dir / "runs" / live / "result.json").write_text(
        lab.sub.dump_result(live, charge_source="sacct", charge_node_hours=0.01)
    )  # the job's accounting arrives after the cancel
    [decision] = [
        d for d in read_decisions(lab.decisions.path) if d.kind == "refinement_reversal"
    ]
    assert decision.value == {
        "node_hours_milli": at_reversal[0],
        "trials": at_reversal[1],
    }
    rig = Rig(lab.root / "console", "professor", lab=lab)
    assert rig.login().status_code == 303
    page = rig.get("/experiments/A-003").text
    assert (
        "written off at the reversal (node-hours)" in page
        and "node-hours charged" in page
    )


def test_a_rejection_spreads_to_a_refinement_of_the_rejected_approachs_candidate_and_to_an_ablation_of_it(
    tmp_path,
):
    lab = world(tmp_path)
    write_state_json(lab.tools.candidate_dir / "P-001" / "C-P-001-01.json", Candidate(id="C-P-001-01", problem="P-001", number=1, nominated_at=NOW, level=0.05, commit="e" * 40, approach="A-001", trials=[lab.t["a1"]], best_trials=[], review="passed", challenger_runs=[], best_runs=[], verdict="accepted", rounded_full_score=-1.5, evaluated_at=NOW))  # fmt: skip
    approach(lab, "A-006", "student2-g1", refines="C-P-001-01")
    approach(lab, "A-007", "student2-g1")
    write_record(
        lab.notebook,
        find_record(lab.notebook, Approach, "A-007")[0].model_copy(
            update={"ablates": "A-001"}
        ),
    )
    refinement, ablation = (
        planted(lab, "A-006", "student2-g1", 9),
        planted(lab, "A-007", "student2-g1", 10),
    )
    reject_result(lab)
    assert {refinement, ablation} <= lab.sub.tags()["built_on_rejected"]


def test_the_reversal_writes_off_exactly_the_refinements_spent_node_hours_and_stops_it(
    tmp_path,
):
    lab = world(tmp_path)
    live = planted(lab, "A-003", "student1-g1", 7, state="running")
    finding = Finding(id="F-0001", originator="student1-g1", created_at=NOW, problems=["P-001"], claim="c", category="method_works", evidence_trial_ids=[lab.t["a3"]], responses={"student2-g1": Response(response="use", reason="r", at=NOW)})  # fmt: skip
    write_record(lab.notebook, finding)
    assert (
        lab.sub.spent(kinds={"agent"}, approach="A-003")[0] > 50
    )  # the counted trial's 0.05 node-hours and the running one's reservation
    made = lab.flow.tag_work("professor", "refinement_reversal", "A-003", "a bad slip")
    spent = lab.sub.spent(
        kinds={"agent"}, approach="A-003"
    )  # what the stopped approach spent: the counted trial's 50 milli-node-hours, the cancelled one's reservation given back
    assert spent == (50, 2)
    [decision] = (
        d for d in read_decisions(lab.decisions.path) if d.kind == "refinement_reversal"
    )
    assert (decision.target, decision.value, decision.reason) == ("A-003", {"node_hours_milli": spent[0], "trials": spent[1]}, "a bad slip")  # fmt: skip
    assert (
        lab.sub.spent(kinds={"agent"}, approach="A-003") == spent
    )  # nothing is refunded: the charge stays, and is now recorded as written off
    assert made == {"tagged": sorted([lab.t["a3"], live])}
    assert find_record(lab.notebook, Approach, "A-003")[0].status == "abandoned"
    assert lab.sub.state(live) == "cancelled"  # a trial not yet finished is stopped
    with pytest.raises(Refusal) as refused:
        lab.sub.submit_trial(
            make_agent("student1-g1"),
            SubmitTrial(template="poisson", seeds=[0], approach="A-003"),
        )
    assert refused.value.code == "approach_not_agreed"
    [news] = tagged_events(
        lab
    )  # the approach's student, and the student whose `use` rests on its finding
    assert news["subject"] == "A-003" and news["data"]["agent"] == ["student1-g1", "student2-g1"] and "F-0001" in news["summary"]  # fmt: skip
    lab.checkers.count()
    assert states(lab)["a3"] == "reviewed" and states(lab)["a1"] == "counted"
    with pytest.raises(Refusal, match="not a refinement that is still running"):
        lab.flow.tag_work("professor", "refinement_reversal", "A-003", "again")
    with pytest.raises(Refusal, match="not a refinement that is still running"):
        lab.flow.tag_work(
            "professor", "refinement_reversal", "A-001", "not a refinement"
        )


# ---------------------------------------------------------------------------------- the console


def test_the_consoles_forms_reverse_and_hold_with_csrf_for_both_consoles(tmp_path):
    lab = world(tmp_path)
    write_record(lab.notebook, Alert(id="AL-0001", originator="postdoc", created_at=utc_now(), scope={"paths": ["model.py"]}, reason="a bug", main_commit="a" * 40))  # fmt: skip
    rig = Rig(lab.root / "console", "stand_in", lab=lab)
    assert rig.login().status_code == 303
    page = rig.get("/experiments/A-003").text
    assert 'action="/reverse"' in page and 'value="A-003"' in page
    assert (
        'action="/reverse"' not in rig.get("/experiments/A-001").text
    )  # not a refinement
    assert 'action="/hold"' in rig.get("/needs").text
    assert (
        rig.post("/reverse", {"approach": "A-003", "reason": "no csrf"}).status_code
        == 403
    )
    assert (
        rig.post(
            "/reverse", {"csrf": "wrong", "approach": "A-003", "reason": "x"}
        ).status_code
        == 403
    )
    assert (
        rig.act("/reverse", approach="A-003").status_code == 400
    )  # a reason is needed
    done = rig.act("/reverse", approach="A-003", reason="the slip <b>again</b>")
    assert done.status_code in (200, 303)
    [decision] = rig.decisions("refinement_reversal")
    assert (decision.by, decision.target) == ("stand_in", "A-003")
    lab.checkers.count()
    shown = rig.get("/experiments/A-003").text
    assert (
        "refinement_reversed" in shown
        and lab.t["a3"] in shown
        and 'action="/reverse"' not in shown
    )
    assert "refinement_reversed" in rig.get(f"/trials/{lab.t['a3']}").text
    assert rig.act("/reverse", approach="A-003", reason="twice").status_code == 409


def test_at_phase_2_the_forms_are_absent_and_the_posts_are_refused_and_nothing_is_written(
    tmp_path,
):
    lab = world(tmp_path, phase=2)
    write_record(lab.notebook, Alert(id="AL-0001", originator="postdoc", created_at=utc_now(), scope={"paths": ["model.py"]}, reason="a bug", main_commit="a" * 40))  # fmt: skip
    rig = Rig(lab.root / "console", "professor", lab=lab)
    assert rig.login().status_code == 303
    assert 'action="/reverse"' not in rig.get("/experiments/A-003").text and 'action="/hold"' not in rig.get("/needs").text  # fmt: skip
    assert rig.act("/reverse", approach="A-003", reason="x").status_code == 409
    assert rig.act("/hold", alert="AL-0001", reason="x").status_code == 409
    assert (
        rig.decisions("refinement_reversal") == rig.decisions("alert_hold") == []
        and tagged_events(lab) == []
    )
    assert find_record(lab.notebook, Approach, "A-003")[0].status == "agreed"
    append_decision(lab.decisions, kind="alert_hold", by="professor", target="AL-0001", value={"trials": [lab.t["a1"]]}, reason="x")  # fmt: skip
    assert lab.sub.tags() == {}
    lab.checkers.count()
    assert set(states(lab).values()) == {
        "counted"
    }  # a decision of an earlier phase changes no state


def test_the_touched_items_include_an_approach_and_the_work_built_on_it(tmp_path):
    lab = world(tmp_path)
    approach(lab, "A-005", "student2-g1", builds_on=["A-004"])  # two steps down
    assert sorted(a.id for a in lab.sub.touched("A-001")) == [
        "A-001",
        "A-003",
        "A-004",
        "A-005",
    ]
    assert [a.id for a in lab.sub.touched("A-002")] == ["A-002"]
    assert not any(lab.sub.tags().values())  # no decision, no tag


# ---------------------------------------------------------------------------------- stopping one approach


def test_a_stop_ends_one_approach_cancels_its_unfinished_trials_and_leaves_its_work_counting(
    tmp_path,
):
    lab = world(tmp_path)
    live = planted(lab, "A-001", "student1-g1", 7, state="running", batch="B-000009")
    with pytest.raises(Refusal, match="needs a reason"):
        lab.flow.tag_work("professor", "approach_stop", "A-001")
    assert find_record(lab.notebook, Approach, "A-001")[0].status == "agreed" and lab.sub.state(live) == "running"  # a refusal changes nothing  # fmt: skip
    assert lab.flow.tag_work("professor", "approach_stop", "A-001", "no longer promising") == {"tagged": []}  # fmt: skip
    [decision] = [
        d for d in read_decisions(lab.decisions.path) if d.kind == "approach_stop"
    ]
    assert (decision.by, decision.target, decision.reason) == (
        "professor",
        "A-001",
        "no longer promising",
    )
    assert find_record(lab.notebook, Approach, "A-001")[0].status == "abandoned"
    assert (
        lab.sub.state(live) == "cancelled" and lab.sub.state(lab.t["a1"]) == "counted"
    )
    assert not any(
        lab.sub.tags().values()
    )  # nothing is tagged, and no reversal is written
    with pytest.raises(Refusal) as refused:
        lab.sub.submit_trial(
            make_agent("student1-g1"),
            SubmitTrial(template="poisson", seeds=[0], approach="A-001"),
        )
    assert refused.value.code == "approach_not_agreed"
    [news] = tagged_events(lab)
    assert (news["subject"], news["data"]["agent"], news["data"]["tag"]) == (
        "A-001",
        ["postdoc", "student1-g1"],
        "approach_stop",
    )
    assert "student2-g1" not in news["data"]["agent"]
    told = news_for(lab, "student1-g1")
    assert (
        "work.tagged" in told and "The professor's reason: no longer promising" in told
    )
    with pytest.raises(Refusal, match="is not an approach that is still running"):
        lab.flow.tag_work("professor", "approach_stop", "A-001", "again")


def test_the_stop_news_tells_the_student_to_write_its_handoff_note(tmp_path):
    """D-283: the one announcement names the ended approach and the handoff note; an event summary is cut to 200 characters, so the text before the reason is short."""
    lab = world(tmp_path)
    lab.flow.tag_work("professor", "approach_stop", "A-001", "stale")
    [news] = tagged_events(lab)
    assert news["summary"].startswith("the professor stopped A-001 after ") and news["summary"].endswith("it has ended, so student1-g1 writes its handoff note (write_handoff; no closing report).")  # fmt: skip
    assert news["data"]["text"] == "stale" and "The professor's reason: stale" in news_for(lab, "student1-g1")  # fmt: skip
    assert "write_handoff" in news_for(lab, "student1-g1")
    note = WriteHandoff(
        approach="A-001",
        learned=["l"],
        next_ideas=["n"],
        traps_in_code=["t"],
        open_items=["o"],
    )
    assert lab.flow.write_handoff(make_agent("student1-g1"), note)["handoff"] == "HO-P-001"  # no report: the stop is the end  # fmt: skip
    lab.flow.tag_work("professor", "refinement_reversal", "A-003", "wrong")
    assert "was reversed and has ended, so student1-g1 writes its handoff note" in tagged_events(lab)[-1]["summary"]  # fmt: skip


def test_the_whole_reason_of_a_stop_reaches_the_student_and_the_postdoc_with_hidden_ids_masked(
    tmp_path,
):
    """An event summary is cut at 200 characters, so the reason travels as the event's text; an event naming a hidden run id is hidden, so the id is masked first."""
    lab = world(tmp_path)
    reason = "x" * 290 + " the run H-000123 decided it"
    lab.flow.tag_work("professor", "approach_stop", "A-001", reason)
    for agent in ("student1-g1", "postdoc"):
        told = news_for(lab, agent)
        assert "The professor's reason: " + "x" * 290 + " the run <hidden> decided it" in told and "H-000123" not in told  # fmt: skip
    [decision] = [
        d for d in read_decisions(lab.decisions.path) if d.kind == "approach_stop"
    ]
    assert decision.reason == reason  # the decision log keeps what the professor wrote


def handoff_note(approach="A-001"):
    return WriteHandoff(approach=approach, learned=["l"], next_ideas=["n"], traps_in_code=["t"], open_items=["o"])  # fmt: skip


def stop_gate(lab, student="student1-g1"):
    return lab.route(make_agent(student), "GET", "/lab/v1/hooks/stop")[1]


def test_a_stop_leads_through_the_gate_and_write_handoff_to_a_finished_student(
    tmp_path,
):
    """The real path of D-283: ``tag_work`` (stop), the Stop gate asks for the note, ``write_handoff``, the gate lets the student rest, ``finished_students``. The retire step itself is tested with ``test_phase1_round2``."""
    lab = world(tmp_path)
    lab.flow.tag_work("professor", "approach_stop", "A-001", "not promising")
    assert stop_gate(lab) == {"decision": "block", "reason": "Write the handoff note for A-001: call write_handoff; no closing report is needed."}  # fmt: skip
    assert "student1-g1" not in lab.view.finished_students()
    lab.flow.write_handoff(make_agent("student1-g1"), handoff_note())
    assert "student1-g1" in lab.view.finished_students() and stop_gate(lab)["decision"] == "allow"  # fmt: skip


def test_a_student_with_a_live_second_approach_and_a_stopped_older_one_writes_the_note_and_the_live_one_is_handed_on(tmp_path):  # fmt: skip
    """A lab run before the change holds the stop decision for an older approach while the student works on A-003: the gate asks for the note, ``write_handoff`` succeeds, and ``close_replaced`` hands A-003 (not the stopped A-001) to the successor."""
    lab = world(tmp_path)
    append_decision(lab.decisions, kind="approach_stop", by="professor", target="A-001", value={"node_hours_milli": 0, "trials": 0}, reason="r")  # fmt: skip
    lab.flow.rewrite(find_record(lab.notebook, Approach, "A-001")[0].model_copy(update={"status": "abandoned"}))  # fmt: skip
    assert "A-001" in stop_gate(lab)["reason"]
    assert lab.flow.write_handoff(make_agent("student1-g1"), handoff_note())["handoff"] == "HO-P-001"  # fmt: skip
    lab.agent_states.update({"student1-g1": "replaced", "student1-g2": "running"})
    lab.flow.close_replaced("student1-g1", "student1-g2")
    owner = lambda ident: find_record(lab.notebook, Approach, ident)[0].student  # noqa: E731
    assert (owner("A-003"), owner("A-001")) == ("student1-g2", "student1-g1")


def test_a_normal_replacement_hands_on_the_live_approach_and_the_successor_is_not_asked_for_the_old_note(tmp_path):  # fmt: skip
    """Regression guard for reading every report: A-001 ended by a rejected report of student1-g1 and its note is written; ``close_replaced`` hands the live A-003 to student1-g2, whose first Stop answer is the ordinary block, not a note for A-001."""
    lab = world(tmp_path)
    reject_result(lab)
    assert "A-001" in stop_gate(lab)["reason"]
    lab.flow.write_handoff(make_agent("student1-g1"), handoff_note())
    lab.agent_states.update({"student1-g1": "replaced", "student1-g2": "running"})
    lab.flow.close_replaced("student1-g1", "student1-g2")
    owner = lambda ident: find_record(lab.notebook, Approach, ident)[0].student  # noqa: E731
    assert (owner("A-003"), owner("A-001")) == ("student1-g2", "student1-g1")
    first = stop_gate(lab, "student1-g2")
    assert first == {"decision": "block", "reason": STUDENT_BLOCK}, first


def two_problems(lab, how):
    """Give student1-g1 an approach on P-002 (A-002, taken over from student2-g1) and end it and A-001, on P-001, by ``how``: two stops, or a rejecting mark on A-001 and a stop of A-002 (D-286)."""
    lab.flow.rewrite(find_record(lab.notebook, Approach, "A-002")[0].model_copy(update={"student": "student1-g1"}))  # fmt: skip
    if how == "marks":
        reject_result(lab)
    else:
        lab.flow.tag_work("professor", "approach_stop", "A-001", "first")
    lab.flow.tag_work("professor", "approach_stop", "A-002", "second")


def notes(lab):
    """Return ``{problem: (student, approach)}`` as the problems' handoff notes name them."""
    return {h.problem: (h.student, h.approach) for h in list_records(lab.notebook, Handoff)}  # fmt: skip


@pytest.mark.parametrize("how", ["stops", "marks"])
def test_two_ended_approaches_on_two_problems_owe_two_notes_asked_for_one_after_the_other(tmp_path, how):  # fmt: skip
    """D-286: the gate asks for the first note; after it the student is not leaving and is asked for the second; the marker and the replacement come with the second. The first version asked for one note only."""
    lab = world(tmp_path)
    two_problems(lab, how)
    student, ended = make_agent("student1-g1"), "; no closing report is needed"
    asked = stop_gate(lab)
    assert (
        asked["decision"] == "block"
        and "Write the handoff note for A-001" in asked["reason"]
    )
    first = lab.flow.write_handoff(student, handoff_note("A-001"))
    assert first["handoff"] == "HO-P-001" and "A-002 (P-002)" in first["next"]
    assert not lab.sub.leaving("student1-g1") and "student1-g1" not in lab.view.finished_students()  # fmt: skip
    assert stop_gate(lab) == {"decision": "block", "reason": "Write the handoff note for A-002: call write_handoff" + ended + "."}  # fmt: skip
    task = {a["approach"]: a["task"] for a in lab.view.student_view("student1-g1")["approaches"]}  # the column follows the one rule: A-001's note is recorded, A-002's is still owed  # fmt: skip
    assert task["A-001"] == "done; its handoff note is written" and task["A-002"] == "writing the handoff note", task  # fmt: skip
    last = lab.flow.write_handoff(student, handoff_note("A-002"))
    assert last["handoff"] == "HO-P-002" and "next" not in last
    assert lab.sub.leaving("student1-g1") and "student1-g1" in lab.view.finished_students() and stop_gate(lab)["decision"] == "allow"  # fmt: skip
    assert notes(lab) == {"P-001": ("student1-g1", "A-001"), "P-002": ("student1-g1", "A-002")}  # fmt: skip
    again = lab.flow.write_handoff(student, handoff_note("A-002"))  # a call after the marker is not refused: it rewrites the note and the marker, as before D-286  # fmt: skip
    assert again == last and lab.sub.leaving("student1-g1") and stop_gate(lab)["decision"] == "allow"  # fmt: skip
    planted(lab, "A-003", "student1-g1", 7, state="running", batch="B-000009")  # an approach that ends after the marker, with a trial in flight: no note is asked for it (known limit, D-286)  # fmt: skip
    append_decision(lab.decisions, kind="approach_stop", by="professor", target="A-003", value={"node_hours_milli": 0, "trials": 0}, reason="late")  # fmt: skip
    shown = {
        a["approach"]: a["task"]
        for a in lab.view.student_view("student1-g1")["approaches"]
    }
    assert "student1-g1" not in lab.view.finished_students() and shown["A-003"] == "done; waiting to be replaced", shown  # fmt: skip
    assert asked["reason"] == "Write the handoff note for A-001 on P-001 (you owe notes on 2 problems, one after the other): call write_handoff" + ("" if how == "marks" else ended) + "."  # fmt: skip


@pytest.mark.parametrize("problems", [1, 2])
def test_a_crash_before_the_marker_leaves_an_unrecorded_note_asked_for_again_and_a_crash_after_it_a_leaving_student(tmp_path, monkeypatch, problems):  # fmt: skip
    """D-286: ``write_handoff`` writes the note, then the marker, then the record. A crash at the marker leaves the note unrecorded, so the gate asks for it again and the repeat writes the marker and the record; a crash at the record leaves the marker, so the student is leaving and is replaced."""
    lab = world(tmp_path)
    student = make_agent("student1-g1")
    if problems == 2:
        two_problems(lab, "stops")
        lab.flow.write_handoff(student, handoff_note("A-001"))
    else:
        lab.flow.tag_work("professor", "approach_stop", "A-001", "first")
    last = "A-002" if problems == 2 else "A-001"

    def dies(*args, **kwargs):
        raise OSError("serve died")

    with monkeypatch.context() as patched:
        patched.setattr(
            "autoresearch.flow_tools.write_durable", dies
        )  # the marker's write
        with pytest.raises(OSError, match="serve died"):
            lab.flow.write_handoff(student, handoff_note(last))
    assert len(notes(lab)) == problems and not lab.sub.leaving("student1-g1")  # the note is written, unrecorded, and there is no marker  # fmt: skip
    assert last not in lab.sub.notes_written("student1-g1") and [a.id for a, _ in lab.sub.unwritten_notes("student1-g1")] == [last]  # fmt: skip
    assert f"Write the handoff note for {last}" in stop_gate(lab)["reason"] and "student1-g1" not in lab.view.finished_students()  # fmt: skip
    assert "next" not in lab.flow.write_handoff(student, handoff_note(last))
    assert last in lab.sub.notes_written("student1-g1") and lab.sub.leaving("student1-g1") and "student1-g1" in lab.view.finished_students() and stop_gate(lab)["decision"] == "allow"  # fmt: skip


def test_a_crash_after_the_marker_leaves_a_leaving_student_that_is_replaced(tmp_path, monkeypatch):  # fmt: skip
    lab = world(tmp_path)
    lab.flow.tag_work("professor", "approach_stop", "A-001", "first")

    real = lab.sub.notes_written

    def dies(student, add=()):
        if add:
            raise OSError("serve died")
        return real(student)

    monkeypatch.setattr(
        lab.sub, "notes_written", dies
    )  # the record (the call with ``add``) is written after the marker
    with pytest.raises(OSError, match="serve died"):
        lab.flow.write_handoff(make_agent("student1-g1"), handoff_note("A-001"))
    assert lab.sub.leaving("student1-g1") and "student1-g1" in lab.view.finished_students() and stop_gate(lab)["decision"] == "allow"  # fmt: skip


def test_an_approach_that_ends_after_the_note_of_its_problem_is_owed_its_own_note_while_another_note_is_still_owed(tmp_path):  # fmt: skip
    """A note covers the approaches that had ended on its problem when it was written (``Submission.notes_written``), so a later end there is not hidden while another note is owed."""
    lab = world(tmp_path)
    two_problems(lab, "stops")
    student = make_agent("student1-g1")
    lab.flow.write_handoff(
        student, handoff_note("A-001")
    )  # P-001 is noted, P-002 is owed
    lab.flow.tag_work(
        "professor", "refinement_reversal", "A-003", "wrong"
    )  # A-003, on P-001, ends now
    assert (
        "Write the handoff note for A-003" in stop_gate(lab)["reason"]
    )  # the gate asks for A-003 (P-001) and A-002 (P-002) in the order of their files
    first = lab.flow.write_handoff(student, handoff_note("A-003"))
    assert "A-002 (P-002)" in first["next"] and not lab.sub.leaving("student1-g1")
    assert "Write the handoff note for A-002" in stop_gate(lab)["reason"]
    assert "next" not in lab.flow.write_handoff(student, handoff_note("A-002"))
    assert lab.sub.leaving("student1-g1") and notes(lab)["P-001"] == ("student1-g1", "A-003")  # fmt: skip


def test_a_peer_rewriting_the_problems_note_does_not_make_the_students_first_note_owed_again(tmp_path):  # fmt: skip
    """The note ``HO-P-001`` is shared by the problem's students: what this student has written is the lab's own file (``Submission.notes_written``), not the note's ``student``."""
    lab = world(tmp_path)
    two_problems(lab, "stops")
    student = make_agent("student1-g1")
    lab.flow.write_handoff(student, handoff_note("A-001"))
    write_record(lab.notebook, Handoff(id="HO-P-001", originator="student2-g1", created_at=utc_now(), student="student2-g1", approach="A-004", problem="P-001", learned=["the peer's"]))  # fmt: skip
    assert (
        "Write the handoff note for A-002" in stop_gate(lab)["reason"]
    )  # the first note is not asked for again
    assert (
        lab.flow.write_handoff(student, handoff_note("A-002"))["handoff"] == "HO-P-002"
    )
    assert find_record(lab.notebook, Handoff, "HO-P-001")[0].learned == ["the peer's"]  # the peer's note is not overwritten  # fmt: skip
    assert lab.sub.leaving("student1-g1") and "student1-g1" in lab.view.finished_students() and stop_gate(lab)["decision"] == "allow"  # fmt: skip


@pytest.mark.parametrize(
    "damage", ["missing", "not json", "not a list of ids", "an object", "a string"]
)
def test_a_missing_or_malformed_record_of_the_written_notes_asks_for_the_note_again_and_raises_nothing(tmp_path, caplog, damage):  # fmt: skip
    lab = world(tmp_path)
    two_problems(lab, "stops")
    lab.flow.write_handoff(make_agent("student1-g1"), handoff_note("A-001"))
    written = lab.sub.state_dir / "agents" / "student1-g1" / "notes_written"
    if damage == "missing":
        written.unlink(missing_ok=True)
    else:
        written.parent.mkdir(parents=True, exist_ok=True)
        written.write_text(
            {
                "not json": "{oops",
                "not a list of ids": "[1, 2]",
                "an object": '{"A-000001": 1}',
                "a string": '"A-000001"',
            }[damage]
        )
    assert (
        "Write the handoff note for A-001" in stop_gate(lab)["reason"]
    )  # asked again, never skipped
    assert (damage == "missing") == ("unreadable" not in caplog.text)  # a warning for a damaged file, none for a missing one  # fmt: skip
    lab.flow.write_handoff(
        make_agent("student1-g1"), handoff_note("A-001")
    )  # the repeat rewrites the file
    assert written.read_text() == '["A-001"]' and "Write the handoff note for A-002" in stop_gate(lab)["reason"]  # the file is the lab's: a JSON list of approach ids  # fmt: skip


def test_a_damaged_record_of_the_written_notes_logs_one_warning_however_often_it_is_read(tmp_path, caplog):  # fmt: skip
    """``warn_once`` is a module-level cache keyed on its arguments: the path is unique to this test, and the same damaged file gives the same arguments."""
    lab = world(tmp_path)
    written = lab.sub.state_dir / "agents" / "student1-g1" / "notes_written"
    written.parent.mkdir(parents=True, exist_ok=True)
    written.write_text("{oops")
    for _ in range(3):
        assert lab.sub.notes_written("student1-g1") == set()
    assert caplog.text.count("is unreadable") == 1


def test_while_a_candidate_is_under_evaluation_neither_note_is_asked_for_and_after_the_verdict_both_are(tmp_path):  # fmt: skip
    lab = world(tmp_path)
    two_problems(lab, "stops")
    write_state_json(lab.tools.candidate_dir / "P-001" / "C-P-001-01.json", Candidate(id="C-P-001-01", problem="P-001", number=1, nominated_at=NOW, level=0.05, commit="e" * 40, approach="A-001", trials=[lab.t["a1"]], best_trials=[], review="passed", challenger_runs=[], best_runs=[], verdict="accepted", rounded_full_score=-1.5, evaluated_at=NOW))  # fmt: skip
    assert stop_gate(lab) == {"decision": "allow", "reason": ""}
    for ident in ("A-001", "A-002"):
        with pytest.raises(Refusal, match="under hidden evaluation"):
            lab.flow.write_handoff(make_agent("student1-g1"), handoff_note(ident))
    assert not notes(lab) and not lab.sub.leaving("student1-g1")
    append_decision(lab.decisions, kind="acceptance", by="lab_manager", target="C-P-001-01", value={"verdict": "accepted", "rounded_full_score": -1.5})  # the verdict is released  # fmt: skip
    assert "Write the handoff note for A-001" in stop_gate(lab)["reason"]
    lab.flow.write_handoff(make_agent("student1-g1"), handoff_note("A-001"))
    assert "Write the handoff note for A-002" in stop_gate(lab)["reason"]
    lab.flow.write_handoff(make_agent("student1-g1"), handoff_note("A-002"))
    assert "student1-g1" in lab.view.finished_students() and len(notes(lab)) == 2  # fmt: skip


def test_one_ended_approach_and_two_on_one_problem_owe_one_note_and_the_marker_comes_with_it(tmp_path):  # fmt: skip
    """The single-approach path is unchanged (no ``next``), and two ended approaches of one problem settle with one note: asking for both would ask again for the first, whose note the second overwrites."""
    lab = world(tmp_path)
    lab.flow.tag_work("professor", "approach_stop", "A-001", "first")
    lab.flow.tag_work("professor", "refinement_reversal", "A-003", "second")
    assert "A-001" in stop_gate(lab)["reason"] and "owe notes" not in stop_gate(lab)["reason"]  # fmt: skip
    assert lab.flow.write_handoff(make_agent("student1-g1"), handoff_note("A-003")) == {"handoff": "HO-P-001", "path": "problems/P-001/handoff.md"}  # fmt: skip
    assert lab.sub.leaving("student1-g1") and stop_gate(lab)["decision"] == "allow"


@pytest.mark.parametrize(
    ("kind", "ident", "student"),
    [
        ("approach_stop", "A-001", "student1-g1"),
        ("refinement_reversal", "A-003", "student1-g1"),
    ],
)
def test_a_crash_between_the_writes_of_a_stop_leaves_a_retry_that_tells_once_and_decides_once(
    tmp_path, monkeypatch, kind, ident, student
):
    lab = world(tmp_path)
    planted(lab, ident, student, 7, state="running", batch="B-000009")
    real, calls = lab.flow.rewrite, []

    def dies_once(record):
        calls.append(record.id)
        if len(calls) == 1:
            raise OSError("serve died")
        return real(record)

    monkeypatch.setattr(lab.flow, "rewrite", dies_once)
    with pytest.raises(OSError, match="serve died"):
        lab.flow.tag_work("professor", kind, ident, "no longer promising")
    assert (
        find_record(lab.notebook, Approach, ident)[0].status == "agreed"
    )  # the record is last, so the retry is still accepted
    assert len(tagged_events(lab)) == 1 and len([d for d in read_decisions(lab.decisions.path) if d.kind == kind]) == 1  # fmt: skip
    other = "approach_stop" if kind == "refinement_reversal" else "refinement_reversal"
    with pytest.raises(Refusal, match=f"is being stopped as {kind}|is not a refinement"):  # the decision stands: the other kind would tell the students something else  # fmt: skip
        lab.flow.tag_work("professor", other, ident, "another reason")
    lab.flow.tag_work("professor", kind, ident, "another reason")
    assert [d.reason for d in read_decisions(lab.decisions.path) if d.kind == kind] == ["no longer promising"]  # fmt: skip
    assert find_record(lab.notebook, Approach, ident)[0].status == "abandoned"
    assert len(tagged_events(lab)) == 1 and len([d for d in read_decisions(lab.decisions.path) if d.kind == kind]) == 1  # fmt: skip


@pytest.mark.parametrize(
    "judged_on", ["P-001", "P-002"]
)  # its own problem, or another one it addresses (R5-24)
def test_a_stop_waits_for_the_verdict_of_a_candidate_under_evaluation_and_is_allowed_after_it(tmp_path, judged_on):  # fmt: skip
    lab = world(tmp_path)
    write_record(lab.notebook, find_record(lab.notebook, Problem, "P-001")[0].model_copy(update={"id": "P-002"}))  # fmt: skip
    write_state_json(lab.tools.candidate_dir / judged_on / f"C-{judged_on}-01.json", Candidate(id=f"C-{judged_on}-01", problem=judged_on, number=1, nominated_at=NOW, level=0.05, commit="e" * 40, approach="A-001", trials=[lab.t["a1"]], best_trials=[], review="passed", challenger_runs=[], best_runs=[], verdict="accepted", rounded_full_score=-1.5, evaluated_at=NOW))  # fmt: skip
    with pytest.raises(Refusal, match="wait for its verdict") as refused:
        lab.flow.tag_work("professor", "approach_stop", "A-001", "enough")
    assert refused.value.code == "invalid" and "accepted" not in str(refused.value)  # the same sentence for every outcome: it shows nothing the agents may not see  # fmt: skip
    assert find_record(lab.notebook, Approach, "A-001")[0].status == "agreed" and not tagged_events(lab)  # fmt: skip
    append_decision(lab.decisions, kind="acceptance", by="lab_manager", target=f"C-{judged_on}-01", value={"verdict": "accepted", "rounded_full_score": -1.5})  # the verdict is released  # fmt: skip
    lab.flow.tag_work("professor", "approach_stop", "A-001", "enough")
    assert find_record(lab.notebook, Approach, "A-001")[0].status == "abandoned" and lab.sub.state(lab.t["a1"]) == "counted"  # the trials keep counting  # fmt: skip


def test_the_students_page_has_a_stop_form_for_both_consoles_with_csrf_and_a_reason(
    tmp_path,
):
    for who in ("professor", "stand_in"):
        lab = world(tmp_path / who)
        rig = Rig(lab.root / "console", who, lab=lab)
        assert rig.login().status_code == 303
        page = rig.get("/students/student2-g1").text
        assert (
            'action="/stop_approach"' in page
            and 'value="A-004"' in page
            and 'value="A-002"' in page
        )
        assert (
            rig.post("/stop_approach", {"approach": "A-004", "reason": "x"}).status_code
            == 403
        )  # no CSRF token
        assert (
            rig.post(
                "/stop_approach", {"csrf": "wrong", "approach": "A-004", "reason": "x"}
            ).status_code
            == 403
        )
        assert (
            rig.act("/stop_approach", approach="A-004").status_code == 400
        )  # a reason is needed
        assert rig.act("/stop_approach", approach="A-404", reason="x").status_code in (
            404,
            409,
        )
        assert (
            rig.decisions("approach_stop") == []
        )  # every refusal above left the log alone
        assert rig.act(
            "/stop_approach", approach="A-004", reason="the slip <b>again</b>"
        ).status_code in (200, 303)
        [decision] = rig.decisions("approach_stop")
        assert (decision.by, decision.target) == (who, "A-004")
        assert 'value="A-004"' not in rig.get("/students/student2-g1").text and 'value="A-002"' in rig.get("/students/student2-g1").text  # fmt: skip
        assert (
            rig.act("/stop_approach", approach="A-004", reason="twice").status_code
            == 409
        )


def test_the_stop_form_is_absent_for_an_ended_approach_and_at_phase_2_and_the_post_is_refused(
    tmp_path,
):
    lab = world(tmp_path)
    reject_result(
        lab
    )  # the professor rejects the report of A-001: its approach has ended
    rig = Rig(lab.root / "console2", "professor", lab=lab)
    assert rig.login().status_code == 303
    page = rig.get("/students/student1-g1").text
    assert 'value="A-001"' not in page and 'value="A-003"' in page
    assert rig.act("/stop_approach", approach="A-001", reason="x").status_code == 409
    old = world(tmp_path / "old", phase=2)
    rig = Rig(old.root / "console", "professor", lab=old)
    assert rig.login().status_code == 303
    assert 'action="/stop_approach"' not in rig.get("/students/student1-g1").text
    assert rig.act("/stop_approach", approach="A-001", reason="x").status_code == 409
    assert (
        rig.decisions("approach_stop") == []
        and find_record(old.notebook, Approach, "A-001")[0].status == "agreed"
    )
