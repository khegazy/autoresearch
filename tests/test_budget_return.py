"""Q-BUDGET-4 (b): the lab lowers a replaced student's share to what it spent, in code, once none of its trials is in flight."""

from __future__ import annotations

from autoresearch.durable import read_jsonl
from autoresearch.flow_tools import FlowTools
from autoresearch.records import Problem, read_decisions
from autoresearch.submission import SubmitTrial

from helpers import end_job, make_phase1, write_file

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
