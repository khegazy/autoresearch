"""Adversarial tests of D-160 (the stall pause, the repeated idle pings, the heartbeat, the rehearsal driver's abort and lease).

Each test states a behaviour the change should have and fails while the change lacks it.
"""

from __future__ import annotations

import pytest
from autoresearch.control import read_pause

from helpers import make_control
from test_control import HOUR, POSTDOC, S1, S2, configure, states

# Each test shows a defect found in review (D-160); strict, so a fix turns it into a failure to remove the mark.
pytestmark = pytest.mark.xfail(
    strict=True, reason="D-160 review: a defect not yet fixed"
)


def test_a_student_the_owner_resumes_after_a_long_single_agent_pause_is_not_paused_as_stalled_at_once(
    lab,
):
    """The stall clock ignores a student's start: an owner who paused one student for 5 hours and resumes it sees the
    whole lab paused as ``stalled`` at the next cycle, before the student could do anything."""
    rig = make_control(lab, POSTDOC, S1)
    configure(rig, stall_pause_hours=4)
    rig.control.pause(S1)  # one agent: no pause.json, so the stall clock is not reset
    rig.clock.advance(5 * HOUR)
    rig.control.idle()
    rig.control.resume(S1)
    assert states(rig)[S1][0] == "running"
    rig.control.idle()
    assert read_pause(rig.sessions.state) is None, (
        "paused as stalled one cycle after the owner's resume"
    )


def test_a_second_student_started_late_is_given_time_before_the_stall_pause(lab):
    """A student that starts (a replacement, a cold start of a second student) has made no progress yet; the stall
    clock counts the lab's last work only, so a lab quiet for hours is paused the moment the new student starts."""
    rig = make_control(lab, POSTDOC, S1)
    rig.sessions.create(S2)
    lab.sync_registry()
    configure(rig, stall_pause_hours=4)
    rig.control.pause(S1)
    rig.clock.advance(5 * HOUR)
    rig.control.idle()  # no running student: nothing is checked
    rig.sessions.start(S2)
    rig.control.idle()
    assert read_pause(rig.sessions.state) is None, (
        "a student that just started was paused as stalled"
    )


def test_the_stall_pause_never_comes_without_a_warning_one_cycle_or_more_before_it(lab):
    """``lab.stalled`` is the warning at half the time; when the clock is already past the whole time (here: a student
    resumed after a long single-agent pause) the warning and the pause come in the same cycle, so nobody can act."""
    rig = make_control(lab, POSTDOC, S1)
    configure(rig, stall_pause_hours=4)
    rig.control.pause(S1)
    rig.clock.advance(5 * HOUR)
    rig.control.resume(S1)
    rig.control.idle()
    assert not (
        rig.events("lab.stalled") and read_pause(rig.sessions.state) is not None
    ), "the warning and the pause in one cycle"


def test_a_busy_but_stuck_lab_with_a_human_professor_is_reminded_more_than_once(lab):
    """Students that take turns without result keep ``lab.idle`` quiet; ``lab.stalled`` is then the only ping, and with
    ``stall_pause_hours: null`` it comes once per spell and is never repeated, nor followed by a pause: the one-ping failure
    of 24 Dec 2026 again, for the 'busy but stuck' case."""
    from test_control import turn

    rig = make_control(lab, POSTDOC, S1)
    for _ in range(30):  # 10 hours, a turn every 20 minutes, no progress
        rig.clock.advance(20 * 60)
        turn(rig, S1)
        rig.control.idle()
    assert len(rig.events("lab.stalled")) >= 2, (
        "one lab.stalled in 10 hours of a stuck lab"
    )


def test_a_lab_whose_checkers_work_is_not_paused_as_stalled(lab):
    """A reviewer working through reviews (three 90-minute reviews in a row on 24 Dec 2026) is work; the stall clock counts
    only trials, candidates and the running students' progress, so the lab is paused in the middle of a review."""
    from test_control import turn

    rig = make_control(lab, POSTDOC, S1, "reviewer-RV-001")
    configure(rig, stall_pause_hours=4)
    for _ in range(14):  # 4 h 40 min, the reviewer takes a turn every 20 minutes
        rig.clock.advance(20 * 60)
        turn(rig, "reviewer-RV-001")
        turn(rig, S1)
        rig.control.idle()
    assert read_pause(rig.sessions.state) is None, "paused while a checker was working"
