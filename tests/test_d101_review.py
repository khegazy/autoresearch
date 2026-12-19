"""Adversarial review of D-101 (``Control.idle``, ``lab.idle``/``agent.idle``, ``pings.ALSO_TO_OWNER``): tests meant to fail."""

import json
import time

import pytest

from helpers import make_control

POSTDOC, S1, S2 = "postdoc", "student1-g1", "student2-g1"
MINUTE = 60.0


def turn(rig, agent):
    """Write a conversation entry in ``agent``'s transcript, stamped at the rig's clock (as ``tests/test_control.py``)."""
    record = rig.sessions.read_record(agent)
    path = rig.sessions.work_dir(agent) / "home" / ".claude" / "projects" / "-work" / f"{record.session_id}.jsonl"  # fmt: skip
    path.parent.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(rig.clock.now))
    with path.open("a") as handle:
        handle.write(json.dumps({"type": "assistant", "timestamp": stamp}) + "\n")


def events(rig, name):
    path = rig.control.events.path
    return [e for e in map(json.loads, path.read_text().splitlines()) if e["event"] == name] if path.exists() else []  # fmt: skip


def test_lab_idle_is_not_reported_twice_in_one_idle_spell_when_the_student_with_the_newest_turn_stops(
    lab,
):
    """Once per idle spell (Q-FLOW-3). The spell is keyed on ``since``, the newest activity of the running students; when the
    student with the newest turn leaves ``running`` (owner stop, pause for disk, replacement), ``since`` falls back to an
    older time, differs from the one reported, and a second urgent ``lab.idle`` goes out although nothing happened."""
    rig = make_control(lab, POSTDOC, S1, S2)
    rig.clock.advance(MINUTE)
    turn(rig, S1)  # S1's turn is the newest activity
    rig.clock.advance(31 * MINUTE)
    rig.control.idle()
    assert len(events(rig, "lab.idle")) == 1
    rig.sessions.stop(S1, reason="owner_stop")
    rig.clock.advance(MINUTE)
    rig.control.idle()
    assert (
        len(events(rig, "lab.idle")) == 1
    )  # the same idle spell: no second urgent ping


@pytest.fixture
def env(tmp_path, monkeypatch):
    from test_pings import Env

    e = Env(tmp_path, monkeypatch)
    yield e
    e.slack.shutdown()
    e.slack.server_close()


def test_an_overridden_idle_event_in_a_stand_in_lab_does_not_break_the_pinger(env):
    """``pings.routes`` may send ``lab.idle`` to the owner. In a stand-in lab ``route`` turns a research event for the owner
    into the stand-in's inbox but keeps ``owner_event`` true, so it is grouped; the owner's copy (``ALSO_TO_OWNER``) was merged
    into the group as bare channel names and queued as ``professor/slack``, which raised in ``_flush`` and pinned the owner's
    cursor. The copy is now left out of a grouped event: the override decides where it goes."""
    env.ev("lab.idle", "lab", "the lab has been idle for 30 minutes")
    pinger = env.pinger(
        env.standin_config(routes={"lab.idle": {"audience": "owner"}}), standin=True
    )
    pinger.step()
    pinger.step()
    assert [f["event"] for f in env.inbox_files()] == ["lab.idle"]
    assert (
        not {"professor/slack", "professor/email", "owner/slack", "owner/email"}
        & env.cursor().keys()
    ), env.cursor()


def test_a_failure_of_in_flight_does_not_silence_the_idle_student_ping(lab):
    """``in_flight`` (``LabView.in_flight``: every run, then ``ranked`` of every problem, read without the lab's lock from the
    control thread) is called before the student check; when it raises (a malformed candidate file, a dict changed during
    iteration), ``idle`` stops there and ``agent.idle`` is never checked either, for as long as the fault lasts."""
    rig = make_control(lab, POSTDOC, S1)

    def broken() -> bool:
        raise ValueError("a malformed candidate record")

    rig.control.in_flight = broken
    rig.clock.advance(2 * 3600 + MINUTE)
    rig.control.cycle()  # logs the failure of ``idle``, as ``serve`` does every 30 s
    assert events(rig, "agent.idle")
