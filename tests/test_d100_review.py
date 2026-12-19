"""Adversarial review of D-100 (the postdoc's students table shows what each student ``spent``): tests meant to fail."""

from __future__ import annotations

from autoresearch.lab_view import LabView
from autoresearch.submission import SubmitTrial

from helpers import PROXY_AGENTS, end_job, make_phase1

POSTDOC = PROXY_AGENTS["postdoc"]
SHARE = {"problem": "P-001", "student": "student1-g1"}


def settled_replaced_student(tmp_path, lowered=None):
    """student1-g1 runs one trial to its end and is replaced; with ``lowered`` its share is set to that while the trial runs."""
    lab = make_phase1(tmp_path)  # student1-g1 holds 5 node-hours and 50 trials
    lab.sub.submit_trial(lab.agent, SubmitTrial(template="poisson", seeds=[0], approach="A-001"))  # fmt: skip
    lab.sub.step()
    lab.api.set("e1", "running", slurm_job_id="42", slurm_state="RUNNING")
    lab.sub.step()
    lab.agent_states[lab.agent.lab_id] = "replaced"
    if lowered is not None:  # lowering is allowed while trials run (D-099)
        assert lab.call(POSTDOC, "allocate_budget", **SHARE, **lowered)["ok"]
    end_job(lab, "e1")
    for _ in range(5):
        lab.sub.step()
    [row] = [r for r in lab.call(POSTDOC, "lab_state")["students"] if r["student"] == "student1-g1"]  # fmt: skip
    assert (
        row["trials_in_flight"] == 0
        and row["problems"]["P-001"]["spent"]["trials"] == 1
    ), row
    return lab, row


def test_the_postdoc_sees_the_share_beside_what_was_spent(tmp_path):
    """D-100's premise is that the idle budget (share less spent) was invisible; the table shows spent but not the share."""
    _, row = settled_replaced_student(tmp_path)
    assert row["problems"]["P-001"]["share"] == {"node_hours": 5.0, "trials": 50}, row


def test_a_share_already_below_what_was_spent_shows_so_and_raising_it_is_refused(
    tmp_path,
):
    """A share lowered while a trial ran ends below what was spent; the table shows it, so the role's "a share above what it
    spent" does not apply, and setting it to what was spent would be a raise, which D-099 refuses."""
    lab, row = settled_replaced_student(tmp_path, lowered={"node_hours": 0.001, "trials": 1})  # fmt: skip
    budget = row["problems"]["P-001"]
    assert budget["share"]["node_hours"] < budget["spent"]["node_hours"], budget
    got = lab.call(POSTDOC, "allocate_budget", **SHARE, **budget["spent"])
    assert got["ok"] is False and got["code"] == "invalid", got


def test_lab_state_reads_each_students_problems_once(tmp_path, monkeypatch):
    """``problems_of`` re-reads every Approach and Problem record and the decisions file per problem; the row calls it twice."""
    lab = make_phase1(tmp_path)
    calls = []
    original = LabView.problems_of
    monkeypatch.setattr(LabView, "problems_of", lambda self, s: calls.append(s) or original(self, s))  # fmt: skip
    students = lab.call(POSTDOC, "lab_state")["students"]
    assert len(calls) == len(students), calls
