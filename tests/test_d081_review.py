"""Adversarial review of D-081: who sees a problem, ``budget.allocated``, the ``blocked`` check and ``read_rules`` templates."""

from __future__ import annotations

import json

import pytest
from autoresearch.pings import EVENTS

from test_flow_tools import PEER, POSTDOC, alert_lab, lab_with, problem_args, refused


def stop(lab, agent):
    return lab.route(agent, "GET", "/lab/v1/hooks/stop")[1]["decision"]


def shares(lab, agent_id):
    return [line for line in lab.view.catch_up(agent_id, 0) if "budget.allocated" in line]  # fmt: skip


# ------------------------------------------------------------------ blocked check (expected to pass)


@pytest.mark.parametrize(
    "fields",
    [
        {"attempts": ["a", "\t\n"], "searched": "s"},
        {"attempts": [" ", "b"], "searched": ["s"]},
        {"attempts": ["a", "b"], "searched": "   "},
        {"attempts": ["a", "b"], "searched": [None]},
        {"attempts": ["a", "b"], "searched": {"where": "x"}},
        {"attempts": None, "searched": "s"},
        {"attempts": ["a", ["b"]], "searched": "s"},
        {"attempts": ["a"], "searched": ["s", "t"]},
    ],
)
def test_blocked_refuses_whitespace_and_non_strings_anywhere(tmp_path, fields):
    lab = lab_with(tmp_path)
    refused(lab, lab.agent, "request_postdoc", "invalid", reason="blocked", problem="P-001", fields=fields, text="t")  # fmt: skip


def test_blocked_takes_three_attempts_and_one_sentence(tmp_path):
    lab = lab_with(tmp_path)
    got = lab.call(lab.agent, "request_postdoc", reason="blocked", problem="P-001", fields={"attempts": ["a", "b", "c"], "searched": "s"}, text="t")  # fmt: skip
    assert got["ok"], got


# ------------------------------------------------------------------ budget.allocated (expected to pass)


def test_budget_allocated_is_registered_and_not_broadcast(tmp_path):
    assert "budget.allocated" in EVENTS
    lab = alert_lab(tmp_path)
    assert lab.call(POSTDOC, "allocate_budget", problem="P-001", student=PEER.lab_id, node_hours=1, trials=2)["ok"]  # fmt: skip
    assert len(shares(lab, PEER.lab_id)) == 1
    assert shares(lab, lab.agent.lab_id) == [] and shares(lab, POSTDOC.lab_id) == []


def test_problem_opened_reaches_no_agent(tmp_path):
    lab = alert_lab(tmp_path)
    assert lab.call(POSTDOC, "write_problem_statement", **problem_args())["ok"]
    for agent in (lab.agent, PEER, POSTDOC):
        assert not [
            x for x in lab.view.catch_up(agent.lab_id, 0) if "problem.opened" in x
        ]


# ------------------------------------------------------------------ read_rules leaks (expected to pass)


def test_read_rules_templates_name_nothing_the_lab_keeps(tmp_path):
    lab = lab_with(tmp_path)
    for agent in (lab.agent, PEER, POSTDOC):
        got = lab.call(agent, "read_rules")
        for template in got["templates"].values():
            assert set(template) == {
                "overridable",
                "max_steps",
                "seconds_per_step",
                "data",
                "config",  # D-211: which Hydra file the config check composes
            }
        text = json.dumps(got)
        for word in (
            "entry",
            "image",
            "ranking",
            "hidden",
            "refs",
            "lab_checks",
            "private",
        ):
            assert f'"{word}' not in text, word


# ------------------------------------------------------------------ findings (expected to FAIL now)


def test_a_zero_share_is_no_work_so_the_student_may_stop(tmp_path):
    """A share of 0 node-hours and 0 trials (``AllocateBudget`` allows ``ge=0``; it is the only way to take a share
    back) leaves the problem in ``problems_of``: the student is blocked at Stop STOP_LIMIT times with nothing it can run."""
    lab = alert_lab(tmp_path)
    assert lab.call(POSTDOC, "allocate_budget", problem="P-001", student=PEER.lab_id, node_hours=0, trials=0)["ok"]  # fmt: skip
    assert stop(lab, PEER) == "allow"


def test_a_zero_share_does_not_wake_the_student_as_a_gift(tmp_path):
    lab = alert_lab(tmp_path)
    assert lab.call(POSTDOC, "allocate_budget", problem="P-001", student=PEER.lab_id, node_hours=0, trials=0)["ok"]  # fmt: skip
    assert shares(lab, PEER.lab_id) == []


def test_the_postdoc_can_see_which_students_have_no_share(tmp_path):
    """Nothing wakes a student that has no share, and the student may stop: only the postdoc can end that.
    The postdoc's ``lab_state`` table of students must say which have no share (else a fresh lab, or a successor
    after a replacement, waits for ever: the postdoc waits for approach notes, the students for a share)."""
    lab = alert_lab(tmp_path)
    assert stop(lab, PEER) == "allow"
    table = lab.call(POSTDOC, "lab_state")["students"]
    # lab_view.py postdoc table: students = those with an approach or a share, so PEER is not listed at all
    assert PEER.lab_id in [r["student"] for r in table], table
