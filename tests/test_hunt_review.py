"""Tests of the adversarial hunt for halts, hangs and cheats (20 Dec 2026): two agent-written times the lab believed.

1. A usage reading whose ``at`` matches the time pattern but is no real date (month 13) made ``Reading.epoch`` raise in
   every ``usage_cycle``, so no other agent's reading was looked at: a 99 % reading never paused the lab.
2. A far-future entry in a file named like the student's transcript (in any project folder of its home), or a file time
   set ahead, made the student look active for good: ``agent.idle`` and ``lab.idle`` were never raised.
"""

from __future__ import annotations

import json
import os
import time
from datetime import UTC, datetime

import pytest
from autoresearch.control import Reading
from autoresearch.sessions import FUTURE_SKEW_S
from pydantic import ValidationError

from helpers import make_control
from test_d101_review import events

POSTDOC, S1 = "postdoc", "student1-g1"


def test_a_usage_reading_with_a_date_that_cannot_exist_is_not_valid_and_does_not_stop_the_usage_rule(
    lab,
):
    with pytest.raises(ValidationError):
        Reading.model_validate({"at": "2026-13-45T10:00:00Z", "five_hour": {"used_percentage": 1.0}, "seven_day": {"used_percentage": 1.0}})  # fmt: skip
    rig = make_control(lab, POSTDOC, S1)
    rig.write_usage(POSTDOC, 99.0, 10)  # the postdoc's real reading is over the limit
    path = rig.write_usage(S1, 1.0, 1.0)
    path.write_text(json.dumps({**json.loads(path.read_text()), "at": "2026-13-45T10:00:00Z"}))  # fmt: skip
    rig.control.cycle()
    assert rig.events("lab.paused")


@pytest.mark.parametrize("decoy", ["entry", "file_time"])
def test_a_far_future_time_in_the_students_home_does_not_hide_it_from_the_idle_checks(
    lab, decoy
):
    rig = make_control(lab, POSTDOC, S1)
    record = rig.sessions.read_record(S1)
    fake = rig.sessions.work_dir(S1) / "home" / ".claude" / "projects" / "decoy" / f"{record.session_id}.jsonl"  # fmt: skip
    fake.parent.mkdir(parents=True, exist_ok=True)
    if decoy == "entry":
        fake.write_text(json.dumps({"type": "user", "timestamp": "9999-12-31T23:59:59Z"}) + "\n")  # fmt: skip
    else:  # no timestamp at all: the file's time stands in, and ``touch -d`` sets it ahead
        fake.write_text("{}\n")
        os.utime(fake, (4e9, 4e9))
    rig.clock.advance(5 * 3600)
    rig.control.cycle()
    assert events(rig, "agent.idle") and events(rig, "lab.idle")


def test_a_job_time_that_cannot_exist_is_replaced_by_the_present_time():
    from autoresearch.submission import Submission

    assert Submission.time_of({"at": "2026-12-20T10:00:00Z"}) == "2026-12-20T10:00:00Z"
    for bad in ("2026-13-45T10:00:00Z", None, 7):
        assert Submission.time_of({"at": bad}) != bad


def test_one_far_future_entry_does_not_hide_the_real_turns_of_the_transcript(lab):
    """Only the future entry is dropped: the student's real last turn still counts, so a working student is not nudged."""
    rig = make_control(lab, POSTDOC, S1)
    record = rig.sessions.read_record(S1)
    path = rig.sessions.work_dir(S1) / "home" / ".claude" / "projects" / "real" / f"{record.session_id}.jsonl"  # fmt: skip
    path.parent.mkdir(parents=True, exist_ok=True)
    # The real entry is stamped from the clock, not a fixed date. The fake agent's own transcript has no timestamped entry, so
    # ``last_turn`` takes that file's time for it; a fixed "2026-12-31T00:00:00Z" stopped being later than that file time
    # when the day came, and the test failed in CI (D-276).
    now = time.time()
    real = now + FUTURE_SKEW_S / 2  # believed (within the skew), and later than the file time of the fake agent's transcript  # fmt: skip
    path.write_text("".join(json.dumps({"type": "user", "timestamp": t}) + "\n" for t in (datetime.fromtimestamp(real, UTC).isoformat(), "9999-12-31T23:59:59Z")))  # fmt: skip
    assert rig.sessions.last_turn(S1, record.session_id, now) == pytest.approx(
        real, abs=1e-3
    )
