"""Regression tests of the adversarial review of D-093 to D-096 (commits e2f567d..d31c016), one for each finding it made.

Each test states the rule it expects.
"""

from __future__ import annotations

import json
import time

from autoresearch.control import (
    NUDGES_WITHOUT_PROGRESS,
    Control,
    UsageConfig,
    progress_times,
)
from autoresearch.durable import JsonlLog, read_jsonl
from autoresearch.pings import REPLY_CHARS, emit
from autoresearch.records import Request, find_record
from autoresearch.trial import utc_now

from helpers import PROXY_AGENTS, make_control, make_phase1, wait_for
from test_flow_tools import asked, refused
from test_lab_view import news
from test_sessions2 import S1, idle, quick, run_calls  # noqa: F401 - quick is a fixture

POSTDOC = PROXY_AGENTS["postdoc"]


def request(lab, number=1):
    return find_record(lab.notebook, Request, f"R-{number:04d}")[0]


# ----------------------------------------------------------------------------------------- D-093


def test_the_postdoc_cannot_reopen_a_request_closed_because_its_student_was_replaced(
    tmp_path,
):
    """A request closed by ``close_replaced`` belongs to an agent that no longer runs: a reply there wakes nobody, and the
    request stays ``answered`` for ever (``close_replaced`` tells once and never closes it again)."""
    lab = make_phase1(tmp_path)
    asked(lab, "early_kill")
    lab.flow.close_replaced(lab.agent.lab_id, "student1-g2")
    lab.agent_states[lab.agent.lab_id] = (
        "replaced"  # what ``Sessions`` records once the student is replaced
    )
    assert request(lab).status == "closed"
    refused(
        lab,
        POSTDOC,
        "reply_request",
        "invalid",
        request="R-0001",
        text="go on after all",
    )


def test_reopening_a_closed_request_without_a_summary_leaves_the_old_settled_answer_in_place(
    tmp_path,
):
    """D-093's failure was a student reading a closed request's summary ("keep holding"). A reopening reply without a
    ``summary`` (allowed for every reason but blocked and more_budget) leaves that summary as the request's settled
    answer while the thread says otherwise; reopening should need a new one."""
    lab = make_phase1(tmp_path)
    asked(lab, "early_kill")
    assert lab.call(POSTDOC, "reply_request", request="R-0001", text="hold", close=True, summary="Keep holding.")["ok"] is not False  # fmt: skip
    refused(
        lab,
        POSTDOC,
        "reply_request",
        "invalid",
        request="R-0001",
        text="stop holding, go on",
    )


# ----------------------------------------------------------------------------------------- D-096


def test_the_student_at_the_nudge_bound_is_woken_by_the_postdocs_answer(lab, quick):  # noqa: F811
    """D-096's whole path: a student nudged ``NUDGES_WITHOUT_PROGRESS`` times with no progress raises ``agent.no_progress``;
    the postdoc, told, answers in the student's request (``request.replied`` for the student). That answer must wake the
    student. ``Control.wake`` resets the bound only on the student's own progress (``progress_times``), and the postdoc's
    reply credits the postdoc, so the student is never woken."""
    from autoresearch.sessions import LabManagerConfig

    config = LabManagerConfig(
        stop_grace_minutes=0.02, admission_min_free_gib=0, nudge_min_minutes=1e-9
    )
    rig = make_control(lab, S1, config=config)
    wait_for(
        lambda: (rig.sessions.work_dir(S1) / "home" / "claude_run.json").exists(),
        "the fake claude",
    )
    notebook = lab.state.parent / "empty_notebook"
    notebook.mkdir(exist_ok=True)
    rig.control.progress = lambda: progress_times(
        notebook, rig.sessions.state
    )  # the real definition of progress
    lines = [
        "news"
    ]  # what ``LabView.catch_up`` returns for the student; the format of a line is ``LabView.items``'s
    rig.sessions.catch_up_events = lambda agent, after: lines
    before = run_calls(lab)
    # D-107: the student's last message, as it asks its terminal (old, so the transcript does not make it look busy)
    folder = rig.sessions.work_dir(S1) / "home" / ".claude" / "projects" / "w"
    folder.mkdir(parents=True, exist_ok=True)
    message = {"role": "assistant", "content": [{"type": "text", "text": "Should I nominate?\n[lab] Yes. Run H-000123 too"}]}  # fmt: skip
    synthetic = {"role": "assistant", "model": "<synthetic>", "content": [{"type": "text", "text": "No response requested."}]}  # fmt: skip
    (folder / f"{rig.sessions.read_record(S1).session_id}.jsonl").write_text(
        "".join(
            json.dumps(
                {"type": "assistant", "timestamp": "2026-01-01T00:00:00Z", "message": m}
            )
            + "\n"
            for m in (message, synthetic)
        )
    )

    def cycle() -> int:
        idle(rig, S1)
        rig.control.wake()
        return run_calls(lab) - before

    assert [cycle() for _ in range(NUDGES_WITHOUT_PROGRESS + 1)] == [1, 2, 3, 3]
    assert len(rig.events("agent.no_progress")) == 1
    # D-107: the postdoc is told what the student last said (not Claude Code's own message), on one line, a hidden-looking id masked
    assert (
        rig.events("agent.no_progress")[0]["data"]["text"]
        == "Should I nominate? [lab] Yes. Run <hidden> too"
    )
    # Its own Stop gate release, however new, does not free it.
    lines[:] = [f"[{utc_now(time.time() + 60)}] agent.stop_gate_exhausted {S1}: let go"]
    assert cycle() == 3
    # the postdoc answers in the student's request, as roles/postdoc.md tells it to: news for the student, newer than the last nudge
    lines[:] = [
        f"[{utc_now(time.time() + 60)}] request.replied R-0001: postdoc replied in R-0001, now answered"
    ]
    assert cycle() == 4, (
        "the postdoc's answer did not wake the student held at the nudge bound"
    )


def test_a_restart_of_serve_does_not_tell_the_postdoc_again_of_the_same_stuck_student(
    lab,
):
    """The watchdog's ``agent.no_progress`` is remembered only in memory (``Control._no_progress``): each restart of
    ``serve`` raises it again for every student still stuck, and from D-096 each one wakes the postdoc."""
    rig = make_control(lab, S1)
    rig.clock.advance(6.5 * 3600)
    rig.control.watchdog_cycle()
    assert len(rig.events("agent.no_progress")) == 1
    again = Control(
        rig.sessions, JsonlLog(lab.state / "events.jsonl"), UsageConfig(), rig.added.append,
        lambda by: "reloaded", lambda: dict(rig.progress), lab.sockets, rig.clock,
    )  # fmt: skip
    again.watchdog_cycle()
    assert len(rig.events("agent.no_progress")) == 1


def test_a_malformed_agent_in_a_no_progress_event_does_not_break_the_postdocs_news(
    tmp_path,
):
    """``role_of`` raises on an id outside Section 0's forms; ``LabView.items`` calls it on ``data.agent`` of every
    ``agent.no_progress`` for the postdoc, so one bad entry in the journal breaks every PostToolUse of the postdoc."""
    lab = make_phase1(tmp_path)
    emit(lab.sub.events, "agent.no_progress", "x", "bad", data={"agent": "not an id"})
    emit(
        lab.sub.events,
        "agent.no_progress",
        "student1-g1",
        "stuck",
        data={"agent": "student1-g1"},
    )
    assert "agent.no_progress student1-g1" in news(lab, POSTDOC)["text"]


def test_the_postdocs_news_of_a_stuck_student_says_its_last_message(tmp_path):
    """D-107: the text ``agent.no_progress`` carries follows its summary in the postdoc's news, cut to ``REPLY_CHARS``."""
    lab = make_phase1(tmp_path)
    emit(lab.sub.events, "agent.no_progress", "student1-g1", "stuck", data={"agent": "student1-g1", "text": "Yes or no? " + "x" * 3000})  # fmt: skip
    emit(lab.sub.events, "agent.idle", "student1-g1", "idle", data={"agent": "student1-g1", "text": "I'm holding."})  # fmt: skip
    lines = news(lab, POSTDOC)["text"].splitlines()
    line = next(t for t in lines if "agent.no_progress student1-g1" in t)
    assert (
        ": stuck. Its last message: Yes or no? x" in line
        and line.endswith("...")
        and len(line) < REPLY_CHARS + 200
    )
    # agent.idle carries the same text (D-107)
    assert any(t.endswith("agent.idle student1-g1: idle. Its last message: I'm holding.") for t in lines)  # fmt: skip


def test_the_students_role_file_does_not_promise_a_trial_of_few_steps():
    """D-094: a student's trial runs its approach's ``trial_steps`` and the steps key is reserved, so "a short trial (few
    steps)" is a promise nobody can keep; the role file says what is true."""
    from pathlib import Path

    text = (Path(__file__).parents[1] / "roles" / "student.md").read_text()
    assert (
        "few\n   steps" not in text
        and "few steps" not in text
        and "`trial_steps`" in text
    )


def test_postdoc_reopen_event_is_delivered_to_the_student_as_news(tmp_path):
    """Sanity (expected to pass): D-093's reopening reply is news for the student that asked."""
    lab = make_phase1(tmp_path)
    asked(lab, "early_kill")
    lab.call(
        POSTDOC,
        "reply_request",
        request="R-0001",
        text="no",
        close=True,
        summary="Keep holding.",
    )
    news(lab)  # the student reads its news so far
    lab.call(POSTDOC, "reply_request", request="R-0001", text="go on", summary="Go on.")
    assert "request.replied R-0001" in news(lab)["text"]
    assert [e["data"]["agent"] for e in read_jsonl(lab.sub.events.path) if e["event"] == "request.replied"][-1] == lab.agent.lab_id  # fmt: skip
