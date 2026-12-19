"""Adversarial review of D-099 (a replaced student's share may only be lowered): tests meant to fail."""

from __future__ import annotations

from pathlib import Path

from autoresearch.records import read_decisions

from test_flow_tools import POSTDOC, approve, decisions, refused, roomy


def test_an_approved_raise_filed_before_the_replacement_is_not_applied_to_the_replaced_student(
    tmp_path,
):
    """A share above ``per_student`` filed while the student ran, approved by the professor after it was replaced.

    ``allocate_budget`` checks the state only when the request is filed; ``apply_approved`` runs ``check_shares`` again
    but not the D-099 check, so the share nobody can use is applied and counts against the pool: the live bug of D-099
    through the approval path.
    """
    lab = roomy(tmp_path)
    got = lab.call(POSTDOC, "allocate_budget", problem="P-001", student="student2-g1", node_hours=9.5, trials=4)  # fmt: skip
    assert got == {"ok": True, "approval": "AR-0001"}, got
    lab.agent_states["student2-g1"] = (
        "replaced"  # replaced while the professor had not yet decided
    )
    approve(lab, "AR-0001")
    lab.flow.step()
    applied = [
        d for d in decisions(lab, "budget_allocation") if d.target == "student2-g1"
    ]
    assert applied == [], applied
    stale = [d for d in read_decisions(lab.decisions.path) if d.kind == "approval" and d.target == "AR-0001" and d.value == "stale"]  # fmt: skip
    assert stale, "the approval should be closed as stale, naming the replacement"


def test_the_postdoc_role_file_says_a_replaced_student_with_no_problems_is_not_waiting():
    """roles/postdoc.md says a student whose ``problems`` list is empty "is waiting for you"; a replaced one is listed too."""
    text = (Path(__file__).parents[1] / "roles" / "postdoc.md").read_text()
    assert "`replaced`" in text


def test_a_student_with_no_resume_record_is_refused_not_a_server_error(tmp_path):
    """In the lab, ``agent_state`` reads the resume record, which every student has from the lab's start; an id with none
    (``student7-g1`` in a lab of three) must be a refusal, not an exception that the handler turns into an HTTP 500."""
    from autoresearch.sessions import ResumeRecordError

    lab = roomy(tmp_path)
    known = lab.sub.agent_state

    def agent_state(agent):
        if agent == "student7-g1":
            raise ResumeRecordError("state/agents/student7-g1/resume.json: missing")
        return known(agent)

    lab.sub.agent_state = agent_state
    reason = refused(lab, POSTDOC, "allocate_budget", "invalid", problem="P-001", student="student7-g1", node_hours=1, trials=1)  # fmt: skip
    assert "not a student of this lab" in reason
