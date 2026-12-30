"""Q-BUDGET-4 (b): the lab lowers a replaced student's share to what it spent, in code, once none of its trials is in flight."""

from __future__ import annotations

import pytest
from autoresearch import flow_tools as flow_module
from autoresearch.durable import read_jsonl
from autoresearch.flow_tools import FlowTools
from autoresearch.records import (
    Approach,
    Candidate,
    Problem,
    append_decision,
    read_decisions,
    write_record,
)
from autoresearch.submission import SubmitTrial
from autoresearch.trial import utc_now

from helpers import SUBMISSION_LAB, end_job, make_phase1, write_file

STUDENT, PROBLEM = "student1-g1", "P-001"


def replaced_with_a_trial_in_flight(tmp_path):
    """student1-g1 (5 node-hours, 50 trials) has one trial running when it is replaced."""
    lab = make_phase1(tmp_path)
    lab.sub.submit_trial(lab.agent, SubmitTrial(template="poisson", seeds=[0], approach="A-001"))  # fmt: skip
    lab.sub.step()
    lab.api.set("e1", "running", slurm_job_id="42", slurm_state="RUNNING")
    lab.sub.step()
    lab.agent_states[STUDENT] = "replaced"
    return lab


def test_a_replaced_student_keeps_its_share_until_its_trials_end_then_it_equals_its_spending(tmp_path):  # fmt: skip
    lab = replaced_with_a_trial_in_flight(tmp_path)
    before = lab.sub.allocations(PROBLEM)[STUDENT]
    assert before == {"problem": PROBLEM, "node_hours_milli": 5000, "trials": 50}
    lab.flow.lower_replaced_shares()
    assert lab.sub.allocations(PROBLEM)[STUDENT] == before  # a trial is in flight

    end_job(lab, "e1")
    for _ in range(5):
        lab.sub.step()
    assert lab.sub.spent(student=STUDENT, problem=PROBLEM) == (
        17,
        1,
    )  # the one trial's charge in milli-node-hours
    problem = lab.sub.find(Problem, PROBLEM)[0]
    assert (
        lab.sub.pool(problem).node_hours - 5000 == 5000
    )  # unallocated before: pool 10000 less the share

    lab.flow.step()
    assert lab.sub.allocations(PROBLEM)[STUDENT] == {"problem": PROBLEM, "node_hours_milli": 17, "trials": 1}  # fmt: skip
    assert (
        lab.sub.pool(problem).node_hours - 17 == 9983
    )  # unallocated after: it grew by 5000 - 17 = 4983
    [decision] = [d for d in read_decisions(lab.sub.decisions.path) if d.by == "lab_manager" and d.target == STUDENT]  # fmt: skip
    assert decision.kind == "budget_allocation"
    [news] = [e for e in read_jsonl(lab.sub.events.path) if e["event"] == "budget.allocated" and e["data"].get("agent") == "postdoc"]  # fmt: skip
    assert "4.983 node-hours and 49 trials" in news["summary"], news

    lab.flow.step()  # repeating changes nothing
    assert len([d for d in read_decisions(lab.sub.decisions.path) if d.by == "lab_manager" and d.target == STUDENT]) == 1  # fmt: skip


def test_a_student_still_running_keeps_its_share(tmp_path):
    lab = make_phase1(tmp_path)
    lab.flow.step()
    assert lab.sub.allocations(PROBLEM)[STUDENT]["trials"] == 50


def test_a_share_is_kept_while_the_replaced_student_is_winding_down(tmp_path):
    """``replaced`` is recorded when the wind-down begins; the share is lowered only after the wind-down's marker is gone."""
    lab = make_phase1(tmp_path)
    lab.agent_states[STUDENT] = "replaced"
    marker = lab.sub.state_dir / "agents" / STUDENT / "wind_down"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("0")
    lab.flow.step()
    assert lab.sub.allocations(PROBLEM)[STUDENT]["trials"] == 50
    marker.unlink()
    lab.flow.step()
    assert lab.sub.allocations(PROBLEM)[STUDENT] == {
        "problem": PROBLEM,
        "node_hours_milli": 0,
        "trials": 0,
    }


def test_a_settled_share_is_not_counted_again_at_each_step_and_is_found_again_after_a_restart(tmp_path, monkeypatch):  # fmt: skip
    lab = replaced_with_a_trial_in_flight(tmp_path)
    end_job(lab, "e1")
    for _ in range(5):
        lab.sub.step()
    counted = []
    real = lab.sub.spent
    monkeypatch.setattr(lab.sub, "spent", lambda **where: counted.append(where) or real(**where))  # fmt: skip
    lab.flow.step()  # lowers the share
    lab.flow.step()  # finds the lowered share at what was spent
    assert len(counted) == 2
    for _ in range(3):
        lab.flow.step()
    assert len(counted) == 2, "a settled share is counted again"
    restarted = FlowTools(lab.sub, lab.tools, lab.view, lab.flow.messenger)
    restarted.step()  # memory is gone: counted once more, nothing changes
    restarted.step()
    assert len(counted) == 3
    assert lab.sub.allocations(PROBLEM)[STUDENT] == {"problem": PROBLEM, "node_hours_milli": 17, "trials": 1}  # fmt: skip
    assert len([d for d in read_decisions(lab.sub.decisions.path) if d.by == "lab_manager" and d.target == STUDENT]) == 1  # fmt: skip


def test_a_share_lowered_to_a_reserved_charge_is_lowered_again_when_the_charge_settles_lower(
    tmp_path,
):
    """A trial that fails with ``nonzero_exit`` is charged its reserved size until its job ends; the lab cannot cache that share."""
    lab = replaced_with_a_trial_in_flight(tmp_path)
    [trial] = [t for t, r in lab.sub.runs.items() if r.student == STUDENT]
    write_file(lab, trial, "exit", exit_code=1)
    lab.sub.step()  # the trial failed; its job is still reported running
    assert lab.sub.state(trial) == "failed" and not lab.sub.charge_is_final(trial)
    reserved = lab.sub.spent(student=STUDENT, problem=PROBLEM)
    lab.flow.step()
    assert lab.sub.allocations(PROBLEM)[STUDENT]["node_hours_milli"] == reserved[0]
    lab.flow.step()  # the share is at what was spent, but the charge may still fall: not remembered
    end_job(lab, "e1", elapsed_s=1)
    for _ in range(5):
        lab.sub.step()
    assert lab.sub.charge_is_final(trial)
    measured = lab.sub.spent(student=STUDENT, problem=PROBLEM)
    assert measured[0] < reserved[0]
    lab.flow.step()  # no restart
    assert lab.sub.allocations(PROBLEM)[STUDENT]["node_hours_milli"] == measured[0]
    news = [e for e in read_jsonl(lab.sub.events.path) if e["event"] == "budget.allocated" and e["data"].get("agent") == "postdoc"]  # fmt: skip
    assert len(news) == 2


# ------------------------------------------------------------------------ the cross-problem refund (R5-24, D-041)


def refund_lab(tmp_path, share=0.25, phase=3, trials=8):
    """A lab whose A-001 (student1-g1, on P-001) ran ``trials`` trials; P-002, P-003 and P-004 exist. Every job ran 60 s on one node and its charge is measured."""
    changes = {"lab": {**SUBMISSION_LAB["lab"], "phase": phase}, "budget": {**SUBMISSION_LAB["budget"], "cross_problem_refund_share": share}}  # fmt: skip
    lab = make_phase1(tmp_path, lab_changes=changes)
    for number in (2, 3, 4):
        write_record(lab.notebook, Problem(id=f"P-{number:03d}", question="q", success_test="s", baseline="b", site="test", originator="postdoc", created_at=utc_now()))  # fmt: skip
    lab.sub.ready |= {"P-001", "P-002", "P-003", "P-004"}
    made = lab.sub.submit_trial(lab.agent, SubmitTrial(template="poisson", seeds=list(range(trials)), approach="A-001"))["trials"]  # fmt: skip
    lab.sub.step()
    labels = [f"e{n}" for n in range(1, -(-trials // 4) + 1)]  # four trials to a job
    for label in labels:
        lab.api.set(label, "running", slurm_job_id="42", slurm_state="RUNNING")
    lab.sub.step()
    for label in labels:
        end_job(lab, label)
    for _ in range(5):
        lab.sub.step()
    assert len(made) == trials and all(
        lab.sub.charge_is_final(t["id"]) for t in made
    )  # every charge is measured
    return lab


def judged(
    lab,
    problem,
    verdict="accepted",
    number=1,
    approach="A-001",
    released=True,
    nominated_at=None,
):
    """Write a candidate of ``approach`` on ``problem`` with ``verdict``, and its ``acceptance`` entry if ``released``, as the lab does."""
    ident = f"C-{problem}-{number:02d}"
    record = Candidate(id=ident, problem=problem, number=number, nominated_at=nominated_at or utc_now(), level=0.01, commit="e" * 40, approach=approach, trials=[], best_trials=[], review="placeholder", challenger_runs=[], best_runs=[], verdict=verdict)  # fmt: skip
    path = lab.tools.candidate_dir / problem / f"{ident}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(record.model_dump_json())
    if released:
        append_decision(lab.decisions, kind="acceptance", by="lab_manager", target=ident, value={"verdict": verdict, "rounded_full_score": 0.1})  # fmt: skip
    return ident


def refunds(lab):
    return [d for d in read_decisions(lab.sub.decisions.path) if d.kind == "budget_allocation" and d.value.get("refund")]  # fmt: skip


def news(lab):
    return [e for e in read_jsonl(lab.sub.events.path) if e["event"] == "budget.allocated" and "accepted on" in e["summary"]]  # fmt: skip


def test_an_acceptance_on_another_problem_credits_a_quarter_of_the_charge_to_the_share_and_the_pool_once(tmp_path):  # fmt: skip
    lab = refund_lab(tmp_path)
    assert lab.sub.spent(kinds={"agent"}, student=STUDENT, problem=PROBLEM, approach="A-001") == (40, 8)  # two jobs of 20 milli-node-hours each; what the refund is a quarter of  # fmt: skip
    problem = lab.sub.find(Problem, PROBLEM)[0]
    pool = lab.sub.pool(problem)
    ident = judged(lab, "P-002")
    lab.flow.step()
    [decision] = refunds(lab)
    assert (decision.by, decision.target, decision.kind) == ("lab_manager", STUDENT, "budget_allocation")  # fmt: skip
    assert decision.value == {"problem": PROBLEM, "node_hours_milli": 5000 + 10, "trials": 50 + 2, "refund": {"candidate": ident, "node_hours_milli": 10, "trials": 2}}  # 40 / 4 and 8 / 4  # fmt: skip
    assert ident in decision.reason and "P-002" in decision.reason
    assert lab.sub.allocations(PROBLEM)[STUDENT]["trials"] == 52
    after = lab.sub.pool(problem)
    assert (after.node_hours - pool.node_hours, after.trials - pool.trials, after.days) == (10, 2, pool.days)  # fmt: skip
    [told] = news(lab)
    assert told["data"]["agent"] == [STUDENT, "postdoc"] and "0.010 node-hours and 2 trials" in told["summary"] and ident in told["summary"]  # fmt: skip
    assert not any(h in told["summary"] for h in ("H-", "L-", "HB-", "HW-")) and len(told["summary"]) < 200  # fmt: skip
    lab.flow.step()  # a repeated pass
    again = FlowTools(
        lab.sub, lab.tools, lab.view, lab.flow.messenger
    )  # a restart: nothing is kept in memory, the log decides
    again.step()
    assert (
        len(refunds(lab)) == 1
        and len(news(lab)) == 1
        and lab.sub.pool(problem) == after
    )


def test_a_lab_fault_trial_adds_nothing_to_the_charge_a_refund_and_its_cap_rest_on(
    tmp_path,
):
    """A trial lost by a lab fault was never charged to the student: with the whole charge refunded (share 1), the student gets back what it paid and no more."""
    lab = refund_lab(tmp_path, share=1.0)
    faulty = next(t for t, r in lab.sub.runs.items() if r.kind == "agent")
    lab.sub.last[faulty]["failure"] = (
        "node_fault"  # a trial of the approach lost by a lab fault
    )
    paid = lab.sub.spent(
        kinds={"agent"}, student=STUDENT, problem=PROBLEM, approach="A-001"
    )
    everything = lab.sub.spent(kinds={"agent"}, problem=PROBLEM, approach="A-001")
    assert (
        paid[0] < everything[0] and paid[1] < everything[1]
    )  # the lab fault is in the second only
    assert (
        lab.sub.spent(kinds={"agent"}, problem=PROBLEM, approach="A-001", charged=True)
        == paid
    )  # whoever ran the trials
    judged(lab, "P-002")
    judged(lab, "P-003", number=2)
    lab.flow.step()
    first, second = refunds(lab)
    assert (
        first.value["refund"]["node_hours_milli"],
        first.value["refund"]["trials"],
    ) == paid
    assert (
        second.value["refund"]["node_hours_milli"],
        second.value["refund"]["trials"],
    ) == (0, 0)  # the cap: used less what is back


@pytest.mark.parametrize(
    "case", ["own problem", "rejected", "not released", "share 0", "phase 2"]
)
def test_no_refund_for_an_acceptance_on_the_own_problem_a_verdict_that_is_not_an_acceptance_or_not_released_a_share_of_0_or_before_phase_3(tmp_path, case):  # fmt: skip
    lab = refund_lab(tmp_path, share=0 if case == "share 0" else 0.25, phase=2 if case == "phase 2" else 3)  # fmt: skip
    problem = "P-001" if case == "own problem" else "P-002"
    judged(lab, problem, verdict="rejected" if case == "rejected" else "accepted", released=case != "not released")  # fmt: skip
    before = lab.sub.pool(lab.sub.find(Problem, PROBLEM)[0])
    lab.flow.step()
    assert refunds(lab) == [] and news(lab) == [] and lab.sub.pool(lab.sub.find(Problem, PROBLEM)[0]) == before  # fmt: skip
    assert lab.sub.allocations(PROBLEM)[STUDENT]["trials"] == 50
    control = refund_lab(
        tmp_path / "control"
    )  # the same acceptance, with the one thing that stopped the refund put right, is credited
    judged(control, "P-002")
    control.flow.step()
    assert len(refunds(control)) == 1


def test_a_second_other_problem_credits_again_but_a_second_acceptance_on_the_same_one_does_not(tmp_path):  # fmt: skip
    lab = refund_lab(tmp_path)
    first = judged(lab, "P-002")
    lab.flow.step()
    judged(lab, "P-002", number=2)  # the same other problem again
    lab.flow.step()
    assert [d.value["refund"]["candidate"] for d in refunds(lab)] == [first]
    second = judged(lab, "P-003")
    lab.flow.step()
    got = refunds(lab)
    assert [d.value["refund"]["candidate"] for d in got] == [first, second]
    assert got[1].value["trials"] == 54 and got[1].value["node_hours_milli"] == 5020  # the share carries both credits  # fmt: skip
    assert lab.sub.pool(lab.sub.find(Problem, PROBLEM)[0]).trials == 2000 + 4


def test_the_credit_is_cut_down_to_whole_milli_node_hours_and_trials(tmp_path):
    lab = refund_lab(tmp_path, share=0.3, trials=3)
    assert lab.sub.spent(kinds={"agent"}, student=STUDENT, problem=PROBLEM, approach="A-001") == (18, 3)  # 18 x 0.3 = 5.4 and 3 x 0.3 = 0.9  # fmt: skip
    judged(lab, "P-002")
    lab.flow.step()
    [decision] = refunds(lab)
    assert decision.value["refund"] == {"candidate": "C-P-002-01", "node_hours_milli": 5, "trials": 0}  # fmt: skip


def test_a_replaced_student_is_not_given_the_credit_only_the_pool_and_the_postdoc_hears(tmp_path):  # fmt: skip
    lab = refund_lab(tmp_path)
    lab.agent_states[STUDENT] = "replaced"
    lab.flow.lower_replaced_shares()  # the lab lowers its share to what it spent (D-099): the credit does not raise it again
    share = lab.sub.allocations(PROBLEM)[STUDENT]["trials"]
    pool = lab.sub.pool(lab.sub.find(Problem, PROBLEM)[0])
    judged(lab, "P-002")
    lab.flow.step()
    [decision] = refunds(lab)
    assert decision.value["trials"] == share and decision.value["refund"]["trials"] == 2  # D-099: a replaced share is never raised  # fmt: skip
    assert lab.sub.pool(lab.sub.find(Problem, PROBLEM)[0]).trials == pool.trials + 2
    [told] = news(lab)
    assert told["data"]["agent"] == "postdoc" and "cannot use them" in told["summary"]


def test_a_student_whose_share_the_postdoc_took_back_gets_no_share_from_the_credit(tmp_path):  # fmt: skip
    lab = refund_lab(tmp_path)
    append_decision(lab.decisions, kind="budget_allocation", by="postdoc", target=STUDENT, value={"problem": PROBLEM, "node_hours_milli": 0, "trials": 0})  # fmt: skip
    judged(lab, "P-002")
    lab.flow.step()
    [decision] = refunds(lab)
    assert (decision.value["node_hours_milli"], decision.value["trials"]) == (0, 0)


def test_a_later_pool_extension_holds_the_earlier_refund_and_a_refund_after_it_adds(tmp_path):  # fmt: skip
    lab = refund_lab(tmp_path)
    problem = lab.sub.find(Problem, PROBLEM)[0]
    judged(lab, "P-002")
    lab.flow.step()
    now = lab.sub.pool(problem)  # what the postdoc sees, refund included
    append_decision(lab.decisions, kind="pool_extension", by="postdoc", target=PROBLEM, value={"node_hours_milli": now.node_hours + 1000, "trials": now.trials + 10, "days": now.days})  # fmt: skip
    assert lab.sub.pool(problem).trials == now.trials + 10  # not counted twice
    judged(lab, "P-003")
    lab.flow.step()
    assert lab.sub.pool(problem).trials == now.trials + 10 + 2


def test_the_setting_has_a_default_of_a_quarter_and_refuses_a_value_outside_0_to_1():
    from autoresearch.submission import Settings

    assert (
        Settings.model_validate(SUBMISSION_LAB).budget.cross_problem_refund_share
        == 0.25
    )
    with pytest.raises(ValueError, match="cross_problem_refund_share"):
        Settings.model_validate({**SUBMISSION_LAB, "budget": {**SUBMISSION_LAB["budget"], "cross_problem_refund_share": 1.5}})  # fmt: skip


def test_the_credit_rests_on_the_trials_made_by_the_nomination_and_waits_until_their_charges_are_final(tmp_path):  # fmt: skip
    lab = refund_lab(tmp_path)
    lab.sub.fetch = lambda agent, approach, bundle: "d" * 40
    lab.sub.submit_trial(lab.agent, SubmitTrial(template="poisson", seeds=[9], approach="A-001"))  # one more trial, still pending  # fmt: skip
    judged(lab, "P-002")
    lab.flow.step()
    assert refunds(lab) == [] and news(lab) == []  # its charge may still change
    lab.sub.step()
    lab.api.set("e3", "running", slurm_job_id="43", slurm_state="RUNNING")
    lab.sub.step()
    end_job(lab, "e3")
    for _ in range(5):
        lab.sub.step()
    lab.flow.step()
    [decision] = refunds(lab)
    assert decision.value["refund"]["trials"] == 2  # a quarter of 9 trials, cut down
    lab.flow.step()
    assert len(refunds(lab)) == 1


def test_a_trial_made_after_the_nomination_adds_nothing_to_the_credit(tmp_path):
    lab = refund_lab(tmp_path)
    runs = sorted(lab.sub.runs)
    for later in runs[4:]:  # four of the eight trials come after the nomination
        lab.sub.runs[later].submitted_at = "2999-01-01T00:00:00Z"
    judged(lab, "P-002", nominated_at="2998-01-01T00:00:00Z")
    lab.flow.step()
    [decision] = refunds(lab)
    assert decision.value["refund"] == {"candidate": "C-P-002-01", "node_hours_milli": 5, "trials": 1}  # the first job: a quarter of 20 and of 4  # fmt: skip


def test_the_refunds_of_one_approach_together_never_exceed_what_it_was_charged(
    tmp_path,
):
    lab = refund_lab(
        tmp_path, share=0.6
    )  # charged 40 milli-node-hours and 8 trials: 24 and 4 for the first problem
    for problem in ("P-002", "P-003", "P-004"):
        judged(lab, problem)
        lab.flow.step()
    got = [d.value["refund"] for d in refunds(lab)]
    assert [(r["node_hours_milli"], r["trials"]) for r in got] == [(24, 4), (16, 4), (0, 0)]  # the second is cut to what is left, the third to nothing  # fmt: skip
    assert (
        len(news(lab)) == 2
    )  # a refund cut to zero says nothing, but its decision is written once
    lab.flow.step()
    assert len(refunds(lab)) == 3


def test_a_takeover_keeps_the_earlier_students_trials_in_the_amount(tmp_path):
    lab = refund_lab(tmp_path)
    approach, body = lab.sub.find(Approach, "A-001")
    write_record(lab.notebook, approach.model_copy(update={"student": "student2-g1"}), body)  # the trials were made by student1-g1  # fmt: skip
    judged(lab, "P-002")
    lab.flow.step()
    [decision] = refunds(lab)
    assert (decision.target, decision.value["refund"]["node_hours_milli"], decision.value["refund"]["trials"]) == ("student2-g1", 10, 2)  # fmt: skip


def test_a_crash_between_the_news_and_the_decision_repeats_the_news_and_credits_once(tmp_path, monkeypatch):  # fmt: skip
    lab = refund_lab(tmp_path)
    judged(lab, "P-002")
    real = flow_module.append_decision

    def crash(*args, **kwargs):
        raise OSError("the log could not be written")

    monkeypatch.setattr(flow_module, "append_decision", crash)
    with pytest.raises(OSError, match="could not be written"):
        lab.flow.step()
    assert len(news(lab)) == 1 and refunds(lab) == []
    monkeypatch.setattr(flow_module, "append_decision", real)
    lab.flow.step()
    lab.flow.step()
    assert (
        len(news(lab)) == 2 and len(refunds(lab)) == 1
    )  # the news repeats, the credit is made once
