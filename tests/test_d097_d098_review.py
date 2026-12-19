"""Regression tests of the adversarial review of D-097 (the ``duplicate_open`` refusal names its report and rule) and D-098 (a
compaction while idle is not a turn). Each test states the rule it checks.
"""

import json

import autoresearch.sessions as sessions_module
import pytest
from autoresearch.records import append_decision

from helpers import wait_for
from test_flow_tools import POSTDOC, lab_with, refused, report_args
from test_sessions2 import S1, idle, one, run_calls  # noqa: F401 - fixtures
from test_sessions2_adversarial import _stamp

# ------------------------------------------------------------------------------------ D-097


def test_the_refusal_does_not_call_a_rejected_report_accepted(tmp_path):
    """The refusal says the holding report "is waiting or was accepted"; a report the professor rejected is neither."""
    lab = lab_with(tmp_path)
    args = report_args(lab)
    lab.call(lab.agent, "submit_report", **args)
    append_decision(lab.decisions, kind="mark", by="professor", target="RP-001", value="rejected_by_professor", reason="no", record_sha256="a" * 64)  # fmt: skip
    reason = refused(lab, lab.agent, "submit_report", "duplicate_open", **args)
    assert "accepted" not in reason and "was rejected, so A-001 has ended" in reason, (
        reason
    )


def test_an_approved_report_says_to_send_a_later_stage(tmp_path):
    lab = lab_with(tmp_path)
    args = report_args(lab)
    lab.call(lab.agent, "submit_report", **args)
    append_decision(lab.decisions, kind="mark", by="professor", target="RP-001", value="approved_by_professor", record_sha256="a" * 64)  # fmt: skip
    reason = refused(lab, lab.agent, "submit_report", "duplicate_open", **args)
    assert (
        "RP-001, a screen report of A-001, was approved" in reason
        and "send a later stage" in reason
    ), reason


def test_a_report_still_waiting_is_not_answered_with_send_the_next_stage(tmp_path):
    """A screen report with no verdict yet may come back ``engineer`` (screened again, research_flow.qmd) or ``bad``; telling
    the student to "send the next stage" before the verdict is advice the flow does not support."""
    lab = lab_with(tmp_path)
    args = report_args(lab)
    lab.call(lab.agent, "submit_report", **args)
    reason = refused(lab, lab.agent, "submit_report", "duplicate_open", **args)
    assert (
        "send the next stage" not in reason
        and "RP-001, a screen report of A-001, is waiting for its verdict" in reason
    ), reason


def test_a_revision_cannot_open_a_second_report_of_a_stage(tmp_path):
    """``roles/student.md`` (D-097): "An approach has one report per stage". A revision of a returned ``screen`` report
    that changes its stage to ``full`` must not stand beside a ``full`` report that is still waiting: a revision keeps its stage."""
    lab = lab_with(tmp_path)
    args = report_args(lab)
    assert lab.call(lab.agent, "submit_report", **{**args, "stage": "full"})[
        "ok"
    ]  # RP-001, full, waiting
    assert lab.call(lab.agent, "submit_report", **args)["ok"]  # RP-002, screen
    lab.call(POSTDOC, "record_verdict", report="RP-002", accept=False, reason="redo")
    reason = refused(
        lab,
        lab.agent,
        "submit_report",
        "invalid",
        **{**args, "stage": "full"},
        revises="RP-002",
    )
    assert reason == "a revision keeps the stage of RP-002: screen"


# ------------------------------------------------------------------------------------ D-098

COMPACTION = [
    {
        "type": "system",
        "subtype": "compact_boundary",
        "isMeta": False,
        "timestamp": None,
    },
    {"type": "user", "isCompactSummary": True, "timestamp": None},
    *[{"type": "attachment", "timestamp": None}] * 7,
    {"type": "system", "subtype": "informational", "isMeta": False, "timestamp": None},
]  # the shape of the live compaction (types only), all stamped at the compaction time


def _append(transcript, entries, seconds_ago):
    text = "".join(
        json.dumps({**e, "timestamp": _stamp(seconds_ago)}) + "\n" for e in entries
    )
    with transcript.open("a") as f:
        f.write(text)
    return len(text.encode())


def test_a_compaction_that_fills_the_tail_is_still_not_a_turn(lab, one, monkeypatch):  # noqa: F811
    """D-098 with a tail that holds only compaction entries (a large compaction, or a small ``TRANSCRIPT_TAIL_BYTES``): no
    conversation entry is in the tail, so the code falls back to the file time, which is the compaction time, and the
    deadlock of D-098 returns. Entries that are all later than the stop and none of them a turn are not a turn."""
    monkeypatch.setattr(sessions_module, "IDLE_SECONDS", 300.0)
    idle(one, S1, seconds=2000.0)
    (transcript,) = (one.sessions.work_dir(S1) / "home").glob(
        ".claude/projects/*/*.jsonl"
    )
    _append(transcript, [{"type": "assistant"}], 2001)
    size = _append(transcript, COMPACTION, 600)
    monkeypatch.setattr(sessions_module, "TRANSCRIPT_TAIL_BYTES", size)
    before = run_calls(lab)
    assert one.sessions.nudge(S1, "Wake up.") is True
    wait_for(lambda: run_calls(lab) == before + 1, "the resumed container")


@pytest.mark.parametrize(
    "start",
    [
        {
            "type": "user",
            "origin": {"kind": "task-notification"},
        },  # a background task ended (seen on the live run)
        {"type": "user", "origin": {"kind": "human"}},  # the owner typed
    ],
)
def test_a_message_after_a_compaction_is_a_turn(lab, one, monkeypatch, start):  # noqa: F811
    """Guard: after an idle compaction, a turn that begins with the entry kinds the live transcripts show at a turn start
    still keeps the nudge away."""
    monkeypatch.setattr(sessions_module, "IDLE_SECONDS", 300.0)
    idle(one, S1, seconds=2000.0)
    (transcript,) = (one.sessions.work_dir(S1) / "home").glob(
        ".claude/projects/*/*.jsonl"
    )
    _append(transcript, [{"type": "assistant"}], 2001)
    _append(transcript, COMPACTION, 900)
    _append(
        transcript,
        [
            {"type": "queue-operation"},
            {"type": "attachment"},
            {"type": "api-request"},
            start,
        ],
        600,
    )
    before = run_calls(lab)
    assert one.sessions.nudge(S1, "Wake up.") is False
    assert run_calls(lab) == before


def test_every_own_entry_key_of_claude_code_is_no_turn(lab, one, monkeypatch):  # noqa: F811
    """One list of keys (``sessions.CLAUDE_OWN_ENTRY``) serves ``nudge`` and ``professor_typed``: a user entry that is
    ``isVisibleInTranscriptOnly`` is not a turn either."""
    monkeypatch.setattr(sessions_module, "IDLE_SECONDS", 300.0)
    idle(one, S1, seconds=2000.0)
    (transcript,) = (one.sessions.work_dir(S1) / "home").glob(
        ".claude/projects/*/*.jsonl"
    )
    _append(transcript, [{"type": "assistant"}], 2001)
    _append(transcript, [{"type": "user", "isVisibleInTranscriptOnly": True}], 600)
    before = run_calls(lab)
    assert one.sessions.nudge(S1, "Wake up.") is True
    wait_for(lambda: run_calls(lab) == before + 1, "the resumed container")
