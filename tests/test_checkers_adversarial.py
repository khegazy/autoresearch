# ruff: noqa: F811  (the fixtures of test_checkers are imported, and tests take them as arguments)
"""Adversarial review of package K (checker sessions, spec Sec. 5.5.1): each test here failed on the package as built (``ee7dd5a``).

The rig is ``test_checkers.make_rig``: the real ``Sessions`` over the fake tmux, podman-hpc and the_lab.api, the submission and the
notebook of ``make_phase1``. No container, Claude or Slurm job runs.
"""

from __future__ import annotations

import json

from autoresearch.records import Audit, append_decision, list_records

from helpers import SUBMISSION_LAB
from test_checkers import (  # noqa: F401  (fixtures)
    audit_fields,
    finish_test_run,
    make_rig,
    review_fields,
    rig,
)


def walk(rig, trial, *states, **data):
    """Move a trial along the state machine from where it is (``pending``) through ``states``."""
    for state in states:
        rig.sub.move([trial], state, **(data if state == states[-1] else {}))


def test_the_end_of_a_checkers_own_trial_is_news_for_it(rig):
    """The Stop rule lets a checker rest while its own trial is in flight (spec Sec. 5.4), so the trial's end must wake it.

    ``LabView.items`` makes ``trial.state`` news only for ``run.kind == "agent"``: a ``review_test`` or ``skeptic_rerun`` that ends is
    never delivered, ``Control.wake`` never nudges the idle checker, its minutes clock runs again, and the lab writes "not finished".
    """
    agent_id = rig.reviewer()
    made = rig.call(
        rig.agent(agent_id), "submit_checker_trial", template="poisson", seeds=[0]
    )
    trial = made["trials"][0]["id"]
    if rig.sub.state(trial) == "pending":
        walk(rig, trial, "approved")
    walk(rig, trial, "queued", "running", "failed", failure="nonzero_exit")
    lines = [line for _, _, line in rig.view.items(agent_id, 0)[1]]
    assert any(trial in line for line in lines), lines


def test_a_record_written_during_a_budget_review_wind_down_is_final(make_rig):
    """A checker stopped as ``budget_review`` may still submit during its grace time (it is told to write a note, and nothing refuses).

    ``finish`` then meets an already stopped session (``ValueError``, logged) and the stop reason stays ``budget_review``; once more
    budget is approved, ``Checkers.step`` removes the marker and the queue starts the finished checker again, which holds its role's
    one slot and is never ended (its usage was reset, so ``over_limit`` is ``None``).
    """
    rig = make_rig(
        budget={**SUBMISSION_LAB["budget"], "review": 0.001},
        checkers={"skeptic": {"max_tool_calls": 3, "max_minutes": 60}},
    )
    agent_id = rig.skeptic()
    rig.sessions.start(agent_id)
    agent = rig.agent(agent_id)
    assert (
        rig.call(agent, "submit_checker_trial", rerun=rig.trial)["code"]
        == "budget_review"
    )
    need = json.loads((rig.sub.state_dir / "agents" / agent_id / "budget_needed").read_text())["need_milli"]  # fmt: skip
    rig.sessions.stop(
        agent_id, reason="budget_review"
    )  # what ``Control.end_checkers`` writes before the wind-down
    assert rig.call(agent, "write_audit", **audit_fields())[
        "ok"
    ]  # submitted in its grace time
    rig.checkers.pool.shutdown(wait=True)
    assert len(list_records(rig.p.notebook, Audit)) == 1
    append_decision(rig.p.decisions, kind="pool_extension", by="postdoc", target="P-001", value={"node_hours_milli": 10000, "trials": 2000, "days": 7, "review_node_hours_milli": need})  # fmt: skip
    rig.checkers.step()
    assert agent_id not in rig.sessions.checker_queue(rig.sessions.load()[0])


def test_a_checker_with_its_record_written_is_never_over_a_budget_limit(make_rig):
    """``over_limit`` ignores a written record: a checker that submits at its last call, before ``finish`` stopped it, is stopped by
    ``end_checkers`` as ``budget_review`` (a stale marker) and later resumed, as above."""
    rig = make_rig(
        budget={**SUBMISSION_LAB["budget"], "review": 0.001},
        checkers={"skeptic": {"max_tool_calls": 2, "max_minutes": 60}},
    )
    agent_id = rig.skeptic()
    rig.sessions.start(agent_id)
    agent = rig.agent(agent_id)
    assert (
        rig.call(agent, "submit_checker_trial", rerun=rig.trial)["code"]
        == "budget_review"
    )
    rig.checkers.pool = type(rig.checkers.pool)(max_workers=1)
    rig.checkers.finish = lambda agent: (
        None
    )  # the stop of ``finish`` has not happened yet
    assert rig.call(agent, "write_audit", **audit_fields())["ok"]
    rig.hook(agent), rig.hook(agent)
    assert rig.checkers.over_limit(agent_id) is None


def test_a_budget_wait_ends_only_on_an_approval_not_on_room_from_the_checkers_own_runs(
    make_rig,
):
    """Spec Sec. 5.5.1, item 3: "once it is approved, the lab resumes the same session with its limits counted afresh".

    ``Checkers.step`` resumes (and resets the usage) as soon as room >= the refused need. Room also grows when the checker's own
    reserved trial ends cheaper than reserved (here: cancelled before it started), so a checker can get fresh limits with no approval.
    """
    probe = make_rig()
    probe_id = probe.reviewer()
    one = probe.call(probe.agent(probe_id), "submit_checker_trial", template="poisson", seeds=[0])["reserved_node_hours"]  # fmt: skip
    rig = make_rig(
        budget={**SUBMISSION_LAB["budget"], "review": round(one * 1.5, 3)},
        checkers={"reviewer": {"max_tool_calls": 3, "max_minutes": 60}},
    )
    agent_id = rig.reviewer()
    rig.sessions.start(agent_id)
    agent = rig.agent(agent_id)
    first = rig.call(agent, "submit_checker_trial", template="poisson", seeds=[0])
    assert first["ok"], first
    assert (
        rig.call(agent, "submit_checker_trial", template="poisson", seeds=[0])["code"]
        == "budget_review"
    )
    rig.hook(agent), rig.hook(agent), rig.hook(agent)
    rig.sessions.stop(agent_id, reason="budget_review")
    rig.sub.move([first["trials"][0]["id"]], "cancelled")  # its reservation is freed
    rig.checkers.step()
    assert (
        rig.sub.state_dir / "agents" / agent_id / "budget_needed"
    ).exists()  # no approval: still waiting
    assert rig.checkers.usage(agent_id)["calls"] == 3


def test_a_checker_cannot_submit_a_trial_once_its_record_is_written(rig):
    """``submit_checker_trial`` never asks whether the record exists: between the submission and ``finish``'s stop (or in a resumed
    finished checker, above) a reviewer can still spend ``budget.review``."""
    agent_id = rig.reviewer()
    reviewer = rig.agent(agent_id)
    rig.call(reviewer, "submit_checker_trial", template="poisson", seeds=[0])
    finish_test_run(rig, agent_id, exit_code=0)
    rig.checkers.finish = lambda agent: None  # the worker thread has not stopped it yet
    assert rig.call(reviewer, "submit_review", verdict="pass", body="ok")["ok"]
    after = rig.call(reviewer, "submit_checker_trial", template="poisson", seeds=[0])
    assert after["ok"] is False and after["code"] == "invalid", after


def test_a_review_cannot_pass_while_a_test_run_of_its_own_is_in_flight(rig):
    """Spec Sec. 5.5.3, item 4 refuses a pass "while the newest finished one exited nonzero". A reviewer whose newest run is still in
    flight is judged on an older run: its pass ignores the test it is running now (spec gap; the lead's scan, item 1)."""
    agent_id = rig.reviewer()
    reviewer = rig.agent(agent_id)
    rig.call(reviewer, "submit_checker_trial", template="poisson", seeds=[0])
    finish_test_run(rig, agent_id, exit_code=0)
    assert rig.call(reviewer, "submit_checker_trial", template="poisson", seeds=[1])[
        "ok"
    ]
    refused = rig.call(reviewer, "submit_review", verdict="pass", body="ok")
    assert refused["ok"] is False and refused["code"] == "invalid", refused


def test_a_lab_fault_of_a_checkers_trial_is_retried(rig):
    """Spec Sec. 4, rule 2: a lab fault is retried and not charged. ``retry_lab_faults`` passes the checker as ``student`` to
    ``check_budgets``, which has no allocation for it, so every retry is refused with ``budget_student``; the skeptic's one rerun is
    then lost to the lab's fault (a second ``rerun`` is refused)."""
    agent_id = rig.skeptic()
    made = rig.call(rig.agent(agent_id), "submit_checker_trial", rerun=rig.trial)
    trial = made["trials"][0]["id"]
    if rig.sub.state(trial) == "pending":
        walk(rig, trial, "approved")
    walk(rig, trial, "queued", "failed", failure="node_fault")
    rig.sub.retry_lab_faults()
    assert any(r.retry_of == trial for r in rig.sub.runs.values())
