"""Adversarial tests of the D-160 fix round (``a35ec4a``): the stall rule, the driver's rerun and the planted gate.

Each test states a behaviour the change should have and fails while the change lacks it.
"""

from __future__ import annotations

import json

import pytest
import yaml
from autoresearch.control import read_pause

from helpers import make_control
from test_control import HOUR, POSTDOC, S1, configure
from test_rehearsal_driver import (  # noqa: F401  (fixtures)
    PLANTED_CASES,
    argv,
    boom,
    prepared,
    prepared2,
    rig,
    rr,
    stage_that,
)

# Each test shows a defect found in review (D-160, round 2); strict, so a fix turns it into a failure to remove the mark.
pytestmark = pytest.mark.xfail(
    strict=True, reason="D-160 review, round 2: a defect not yet fixed"
)

MINUTE = 60


def test_lab_stalled_is_not_sent_on_a_progress_reading_older_than_the_students_newest_progress(
    lab,
):
    """``_stall_since`` reads the notebook at most every ``lab_idle_minutes`` (30); the pause reads it again, the warning
    does not. A student that wrote a checkpoint 4 minutes ago is reported as stalled for 2 hours (urgent, to the owner)."""
    two = make_control(lab, POSTDOC, S1)
    configure(two, stall_pause_hours=4)
    two.control.idle()
    two.clock.advance(5 * MINUTE)
    two.progress[S1] = two.clock.now  # a checkpoint at 5 minutes
    for _ in range(
        23
    ):  # to 120 minutes, a cycle every 5 minutes: the notebook was last read at 120
        two.clock.advance(5 * MINUTE)
        two.control.idle()
    assert not two.events("lab.stalled")
    two.clock.advance(MINUTE)
    two.progress[S1] = two.clock.now  # a checkpoint at 121 minutes
    two.clock.advance(4 * MINUTE)
    two.control.idle()  # 125 minutes: 2 hours after the first checkpoint, 4 minutes after the second
    assert not two.events("lab.stalled"), (
        "warned as stalled 4 minutes after a checkpoint"
    )


def test_a_checker_whose_limit_cannot_be_read_does_not_silence_the_lab_idle_and_stall_pings(
    lab,
):
    """``idle`` calls ``over_limit`` for each running checker with no guard; ``Checkers.over_limit`` raises on a damaged
    ``assignment.json`` or ``usage.json`` (``read_state_json``, ``json.loads``). The exception ends ``idle`` before
    ``lab.idle`` and the stall rule, every 30 seconds, for as long as the file stays damaged: nobody is told."""
    two = make_control(lab, POSTDOC, S1, "reviewer-RV-001")
    configure(two, stall_pause_hours=4)

    def damaged(agent):
        raise ValueError("assignment.json: not valid JSON")

    two.control.over_limit = damaged
    for _ in range(10):  # 5 hours
        two.clock.advance(HOUR / 2)
        try:
            two.control.idle()
        except ValueError:
            pass  # ``cycle`` logs it and goes on
    assert two.events("lab.idle") or two.events("lab.stalled"), (
        "5 hours with nothing in flight and no ping"
    )


@pytest.fixture
def started(prepared):  # noqa: F811
    rr.marker(prepared.ctx, "start")
    return prepared


def test_the_drivers_own_pause_is_resumed_by_a_rerun_after_a_rerun_with_serve_down(
    started, monkeypatch
):
    """A rerun while ``serve`` is down prints "not resuming" and deletes ``<stage>.failed.json``, the one record that the pause
    is the driver's. When that rerun fails too, ``abort`` finds the driver's own pause in ``pause.json``, takes it for someone
    else's (``paused: false``), and no later rerun resumes it: the rehearsal cannot go on without a resume by hand."""
    pause_file = started.ctx.state / "pause.json"
    pause_file.parent.mkdir(parents=True, exist_ok=True)

    def lab_cli(ctx, command, *args, **kw):
        started.lab_commands.append((command, *args))
        if command == "pause":
            pause_file.write_text(json.dumps({"cause": "command", "since": "2026-12-24T10:00:00Z", "hold_queue": True, "trigger": None}))  # fmt: skip
        elif command == "resume":
            pause_file.unlink(missing_ok=True)
        return ""

    monkeypatch.setattr(rr, "lab_cli", lab_cli)
    stage_that(monkeypatch, "flow", boom)
    with pytest.raises(SystemExit):
        rr.main(argv(started, "flow"))  # paused by the driver
    monkeypatch.setattr(rr, "serve_record", lambda ctx, required=True: None)
    with pytest.raises(SystemExit):
        rr.main(
            argv(started, "flow")
        )  # serve is down: not resumed, and the stage fails again
    monkeypatch.setattr(rr, "serve_record", lambda ctx, required=True: {"pid": 1})
    stage_that(monkeypatch, "flow", lambda ctx: None)
    rr.main(argv(started, "flow"))  # serve is back
    assert read_pause(started.ctx.state) is None, (
        "the driver's own pause outlived every rerun"
    )


def test_planted_failures_names_nothing_hidden_when_the_methods_file_is_wrong(
    prepared2,  # noqa: F811
):
    """``planted_failures`` calls ``read_planted_methods`` with no guard. Its ``HiddenInputError`` says ``method <name>, case
    <name>`` (only ``kind`` is free of names), a pydantic error quotes the input and a YAML error quotes the line. The error
    reaches ``abort`` (``<stage>.failed.json``, the Slack line) and, not being a ``StageError``, a traceback on stderr."""
    ctx = prepared2.ctx
    cases = ctx.private / "hidden" / rr.raw(ctx.private)["project"]["case_set"]
    cases.mkdir(parents=True)
    (cases / "cases.yaml").write_text(yaml.safe_dump({"c": {"problem.case": "c"}}))
    for folder in ("inputs", "refs"):
        (cases / folder).mkdir()
    (ctx.private / "methods").mkdir(exist_ok=True)
    (ctx.private / "methods" / "planted.yaml").write_text(
        yaml.safe_dump(
            {
                "HIDDEN-METHOD": {
                    "case": "HIDDEN-CASE",
                    "overrides": {"method": "wrong"},
                    "expected": {"min": 0.1, "max": 0.4},
                }
            }
        )
    )
    prepared2.event("planted.failed", "L-000001", hidden=True, **PLANTED_CASES[0][0])
    try:
        text = " ".join(rr.planted_failures(ctx))
    except Exception as error:
        text = f"{type(error).__name__}: {error}"
    assert "HIDDEN" not in text, text
