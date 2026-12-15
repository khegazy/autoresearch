"""Sessions, second part (Track C2): first prompts and nudges, the wind-down tool, the Stop gate's holds, the status line, the lab's own usage reading and a fresh student at each approach end.

Runs against the fakes of ``tests/fakes`` like ``test_sessions.py`` and ``test_control.py``. What a real Claude does with a
positional prompt, with a resume that carries one, with the Stop hook and with a status line is NOT verified here
(proofs S2, S12 and S13 need the token); each test names the part that is the lab's own.
"""

import json
import os
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import autoresearch.sessions as sessions_module
import pytest
from autoresearch.agent import FIRST_PROMPT, STANDIN_PROMPT, agent_run_command
from autoresearch.control import Reading, read_pause

from helpers import events, make_control, make_phase1, wait_for
from test_sessions import STUDENT, claude_args, start

POSTDOC, S1, S2 = "postdoc", "student1-g1", "student2-g1"


def run_calls(lab) -> int:
    """How many containers the fake podman-hpc was asked to start so far."""
    return len([c for c in lab.podman_calls() if c["argv"][0] == "run"])


def idle(rig, agent, seconds=1000.0):
    """Mark ``agent`` as idle since ``seconds`` ago and make the transcript old enough (the lab's own definition, :meth:`Sessions.nudge`)."""
    rig.sessions.idle_since[agent] = time.time() - seconds


@pytest.fixture
def quick(monkeypatch):
    """A session is idle at once once its Stop hook has allowed a stop (the real wait is five minutes)."""
    monkeypatch.setattr(sessions_module, "IDLE_SECONDS", 0.0)


@pytest.fixture
def one(lab):
    """A running student, its fake Claude having written the transcript, and the control over it."""
    rig = make_control(lab, S1)
    wait_for(lambda: (lab.scratch / "agents" / S1 / "home" / "claude_run.json").exists(), "the fake claude")  # fmt: skip
    return rig


# ------------------------------------------------------------------------------------ G24


def test_a_start_and_a_resume_carry_the_prompt_and_the_session_id_and_never_continue(
    lab,
):
    sessions = lab.sessions()
    session = sessions.create(STUDENT).session_id
    start(lab, sessions)
    first = claude_args(lab)
    sessions.stop(STUDENT, reason="x")
    start(lab, sessions)
    again = claude_args(lab)
    assert f"--session-id={session}" in first and first[-1] == FIRST_PROMPT
    assert f"--resume={session}" in again and again[-1] == FIRST_PROMPT
    for argv in (first, again):
        assert not [
            a for a in argv if a in ("--continue", "-c") or a.startswith("--continue")
        ]


def test_the_standin_gets_its_own_prompt_and_a_prompt_must_be_text(tmp_path):
    arguments = dict(image="localhost/autoresearch-agent:test", name="lab--standin", agent_id="standin", model="claude-haiku-5-5", effort="low", session_id="0" * 8 + "-0000-4000-8000-" + "0" * 12, resume=False, agent_flags=["--network=none"], env_file=tmp_path / "env", clone=None, home=tmp_path, socket_dir=None, managed_dir=None, role_file=tmp_path / "role.md")  # fmt: skip
    (tmp_path / "role.md").write_text("role")
    (tmp_path / "env").write_text("")
    (tmp_path / "env").chmod(0o600)
    assert agent_run_command(**arguments)[-1] == STANDIN_PROMPT
    assert agent_run_command(**arguments, prompt="Hello")[-1] == "Hello"
    with pytest.raises(ValueError, match="prompt"):
        agent_run_command(**arguments, prompt="  ")


def test_a_nudge_ends_the_idle_session_and_resumes_it_by_id_with_the_text(
    lab, one, quick
):
    before = run_calls(lab)
    idle(one, S1)
    assert one.sessions.nudge(S1, "Wake up.") is True
    wait_for(lambda: run_calls(lab) == before + 1 and lab.containers() == [f"test-lab--{S1}"], "the new container")  # fmt: skip
    argv = claude_args(lab, S1)
    assert (
        f"--resume={one.sessions.read_record(S1).session_id}" in argv
        and argv[-1] == "Wake up."
    )
    record = one.sessions.read_record(S1)
    assert (record.state, record.stop_reason, record.stopped_mid_turn, record.restarts) == ("running", "nudge", False, 1)  # fmt: skip
    assert S1 not in one.sessions.idle_since  # working again


@pytest.mark.parametrize("how", ["paused", "stopped", "replaced"])
def test_a_nudge_of_a_paused_stopped_or_replaced_agent_does_nothing(
    lab, one, quick, how
):
    idle(one, S1)
    one.sessions.stop(S1, reason="x", state=how)
    idle(one, S1)
    before, record = run_calls(lab), one.sessions.read_record(S1)
    assert one.sessions.nudge(S1, "Wake up.") is False
    assert run_calls(lab) == before and one.sessions.read_record(S1) == record


def test_a_nudge_of_an_agent_in_the_middle_of_a_turn_does_nothing(
    lab, one, quick, monkeypatch
):
    before = run_calls(lab)
    assert (
        one.sessions.nudge(S1, "x") is False
    )  # no Stop hook has allowed a stop: the turn is not over
    idle(one, S1, seconds=0.0)
    monkeypatch.setattr(sessions_module, "IDLE_SECONDS", 300.0)
    assert (
        one.sessions.nudge(S1, "x") is False
    )  # the stop and the transcript's last write are too young
    assert run_calls(lab) == before


def test_a_nudge_does_not_wait_behind_a_wind_down_and_keeps_its_minimum_interval(
    lab, one, quick
):
    import threading

    idle(one, S1)
    held, release = threading.Event(), threading.Event()

    def hold():
        with one.sessions._lock(
            S1
        ):  # what Sessions.stop holds while it waits for the agent's answer
            held.set()
            release.wait(20)

    thread = threading.Thread(target=hold)
    thread.start()
    held.wait(20)
    assert one.sessions.nudge(S1, "x") is False
    release.set()
    thread.join(20)
    assert one.sessions.nudge(S1, "x") is True
    wait_for(lambda: lab.containers() == [f"test-lab--{S1}"], "the container")
    idle(one, S1)
    assert (
        one.sessions.nudge(S1, "x") is False
    )  # nudge_min_minutes (15) have not passed


def test_events_in_a_burst_give_one_nudge(lab, one, quick):
    one.sessions.catch_up_events = lambda agent, after: [f"line {i}" for i in range(10)]
    idle(one, S1)
    before = run_calls(lab)
    for _ in range(5):  # five cycles, ten events each
        one.control.wake()
    wait_for(lambda: run_calls(lab) == before + 1, "one nudge")
    time.sleep(0.3)
    assert run_calls(lab) == before + 1


def test_an_agent_without_news_or_not_idle_is_not_woken(lab, one, quick):
    one.control.wake()  # idle, no news: nothing
    idle(one, S1)
    one.sessions.catch_up_events = lambda agent, after: []
    one.control.wake()
    one.sessions.catch_up_events = lambda agent, after: ["news"]
    one.sessions.idle_since.pop(S1)
    one.control.wake()  # news, but the agent is working
    assert run_calls(lab) == 1


def test_the_stop_hook_marks_the_end_of_a_turn_and_a_tool_call_the_start_of_the_next(
    tmp_path,
):
    lab = make_phase1(tmp_path)
    assert lab.route(lab.agent, "GET", "/lab/v1/hooks/stop")[1]["decision"] == "block"
    assert (
        lab.agent.lab_id not in lab.sessions.idle_since
    )  # blocked: the agent goes on working
    lab.write_report("RP-001")
    assert (
        lab.route(lab.agent, "GET", "/lab/v1/hooks/stop")[1]["decision"] == "allow"
    )  # a report waits
    assert lab.agent.lab_id in lab.sessions.idle_since
    lab.route(lab.agent, "GET", "/lab/v1/hooks/post_tool")
    assert lab.agent.lab_id not in lab.sessions.idle_since


def test_a_student_let_go_by_the_stop_gate_is_told_so_and_so_woken(tmp_path):
    lab = make_phase1(tmp_path)
    for _ in range(9):
        lab.route(lab.agent, "GET", "/lab/v1/hooks/stop")
    lines = lab.view.catch_up(lab.agent.lab_id, 0)
    assert any("agent.stop_gate_exhausted" in line for line in lines)
    assert lab.agent.lab_id in lab.sessions.idle_since


# ------------------------------------------------------------------------------------ G26

NOW = "2026-12-14T10:00:00Z"


def stop_answer(lab, view=None):
    return (view or lab.view).stop(lab.agent)["decision"]


def test_the_stop_gate_holds_for_an_extension_that_was_asked_for_and_is_not_closed(
    tmp_path,
):
    from autoresearch.records import Request, write_record

    lab = make_phase1(tmp_path)
    assert stop_answer(lab) == "block"
    fields = dict(originator="student1-g1", created_at=NOW, reason="more_budget", problem="P-001", fields={}, student="student1-g1", judged=True, round_cap=2)  # fmt: skip
    write_record(lab.notebook, Request(id="R-0001", status="answered", **fields))
    assert (
        stop_answer(lab) == "allow"
    )  # answered, not closed: the extension is not yet given
    write_record(lab.notebook, Request(id="R-0001", status="closed", **fields))
    assert stop_answer(lab) == "block"
    write_record(
        lab.notebook,
        Request(id="R-0002", status="answered", **{**fields, "reason": "blocked"}),
    )
    assert (
        stop_answer(lab) == "block"
    )  # an answered request of another reason holds nothing


@pytest.mark.parametrize(
    "pause",
    [
        dict(
            cause="usage", hold_queue=False
        ),  # a usage pause (the queue is held for it)
        dict(cause="command", hold_queue=True),  # the owner's pause with --hold-queue
    ],
)
def test_the_stop_gate_holds_for_a_usage_pause_and_for_a_held_queue(tmp_path, pause):
    from autoresearch.control import PauseRecord
    from autoresearch.trial import write_durable

    lab = make_phase1(tmp_path)
    assert stop_answer(lab) == "block"
    write_durable(
        lab.sub.state_dir / "pause.json",
        PauseRecord(since=NOW, **pause).model_dump_json(),
    )
    assert stop_answer(lab) == "allow"
    (lab.sub.state_dir / "pause.json").unlink()
    write_durable(
        lab.sub.state_dir / "pause.json",
        PauseRecord(cause="command", since=NOW, hold_queue=False).model_dump_json(),
    )  # paused, queue not held
    assert stop_answer(lab) == "block"


def test_the_count_of_stop_blocks_survives_a_restart_and_a_tool_call_ends_it(tmp_path):
    from autoresearch.lab_view import LabView

    lab = make_phase1(tmp_path)
    assert [stop_answer(lab) for _ in range(5)] == ["block"] * 5
    fresh = LabView(
        lab.sub, lab.tools, lab.sessions
    )  # what serve builds after a restart
    assert [stop_answer(lab, fresh) for _ in range(3)] == ["block"] * 3
    assert (
        stop_answer(lab, fresh) == "allow"
    )  # the ninth stop, not the fifth after the restart
    assert len(events(lab, "agent.stop_gate_exhausted")) == 1
    assert stop_answer(lab, fresh) == "block"
    fresh.post_tool(lab.agent)
    assert not fresh.blocks_file("student1-g1").exists()


def test_a_damaged_count_of_blocks_starts_again(tmp_path):
    lab = make_phase1(tmp_path)
    stop_answer(lab)
    lab.view.blocks_file("student1-g1").write_text("not a number")
    assert (
        stop_answer(lab) == "block"
        and lab.view.blocks_file("student1-g1").read_text() == "1"
    )


# ------------------------------------------------------------------------------------ G27

STATUS_LINE = Path(__file__).parents[1] / "hooks" / "status_line"
LIMITS = {"five_hour": {"used_percentage": 45, "resets_at": 1_800_000_000}, "seven_day": {"used_percentage": 23.5, "resets_at": 1_800_400_000}}  # fmt: skip


def status_line(home, event):
    """Run ``hooks/status_line`` as Claude Code does, with ``home`` as ``HOME``; return the finished process."""
    return subprocess.run([sys.executable, "-I", str(STATUS_LINE)], input=json.dumps(event), capture_output=True, text=True, env={"HOME": str(home), "PATH": "/usr/bin:/bin"}, timeout=30)  # fmt: skip


def transcript(home, age):
    """A transcript file whose last write was ``age`` seconds ago; return its path and its time."""
    path = home / ".claude" / "projects" / "-work" / "s.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}\n")
    when = int(time.time() - age)
    os.utime(path, (when, when))
    return path, when


def test_the_status_line_dates_its_reading_by_the_transcript_not_by_the_clock(tmp_path):
    path, when = transcript(tmp_path, age=7200)
    done = status_line(
        tmp_path,
        {"session_id": "s", "transcript_path": str(path), "rate_limits": LIMITS},
    )
    assert (
        done.returncode == 0
        and done.stdout.strip() == "5h 45% | 7d 23.5%"
        and not done.stderr
    )
    written = tmp_path / ".lab" / "usage.json"
    reading = Reading.model_validate_json(
        written.read_text()
    )  # the lab's own model of the file
    assert reading.epoch == when and reading.five_hour.used_percentage == 45 and reading.seven_day.used_percentage == 23.5  # fmt: skip
    assert (
        json.loads(written.read_text())["five_hour"]["resets_at"] == 1_800_000_000
    )  # kept in the file; ignored for an agent's reading
    assert stat.S_IMODE(written.stat().st_mode) == 0o600 and [p.name for p in written.parent.iterdir()] == ["usage.json"]  # fmt: skip


def test_an_old_reading_is_discarded_by_the_labs_age_limit_a_new_one_pauses(lab):
    """The point of dating by the transcript: the timer re-runs the script on old numbers, and the lab must not see them as new."""
    rig = make_control(lab, S1)
    home = rig.sessions.root / "agents" / S1 / "home"
    for age in (
        7200,
        10,
    ):  # two hours old: no reading; ten seconds old: 99% pauses the lab
        path, _ = transcript(home, age)
        done = status_line(home, {"transcript_path": str(path), "rate_limits": {n: {**w, "used_percentage": 99} for n, w in LIMITS.items()}})  # fmt: skip
        assert done.returncode == 0 and not done.stderr
        rig.control.usage_cycle()
        assert (read_pause(rig.sessions.state) is not None) is (age == 10)
        path.unlink()


def test_before_the_first_reply_nothing_is_written(tmp_path):
    path, _ = transcript(tmp_path, age=1)
    done = status_line(tmp_path, {"transcript_path": str(path), "session_id": "s"})
    assert (
        done.returncode == 0
        and done.stdout == ""
        and done.stderr == ""
        and not (tmp_path / ".lab").exists()
    )


@pytest.mark.parametrize(
    "limits",
    [
        {"five_hour": LIMITS["five_hour"]},  # a window missing
        {**LIMITS, "five_hour": {"used_percentage": 101, "resets_at": 1}},
        {**LIMITS, "five_hour": {"used_percentage": True, "resets_at": 1}},
        {**LIMITS, "seven_day": {"used_percentage": "50", "resets_at": 1}},
        {**LIMITS, "seven_day": {"used_percentage": float("nan"), "resets_at": 1}},
        {**LIMITS, "seven_day": {"used_percentage": 5}},
    ],
)
def test_a_malformed_input_writes_nothing_and_never_breaks_the_session(
    tmp_path, limits
):
    path, _ = transcript(tmp_path, age=1)
    done = status_line(tmp_path, {"transcript_path": str(path), "rate_limits": limits})
    assert done.returncode == 0 and done.stdout == "" and done.stderr.startswith("status_line:") and not (tmp_path / ".lab").exists()  # fmt: skip


def test_a_missing_transcript_or_a_bad_input_writes_nothing(tmp_path):
    for event in (
        {"rate_limits": LIMITS},
        {"transcript_path": str(tmp_path / "none.jsonl"), "rate_limits": LIMITS},
    ):
        done = status_line(tmp_path, event)
        assert (
            done.returncode == 0
            and done.stderr.startswith("status_line:")
            and not (tmp_path / ".lab").exists()
        )
    done = subprocess.run([sys.executable, "-I", str(STATUS_LINE)], input="[1]", capture_output=True, text=True, env={"HOME": str(tmp_path)})  # fmt: skip
    assert done.returncode == 0 and "not a JSON object" in done.stderr


def test_the_managed_settings_name_the_script_that_exists():
    from autoresearch.agent import write_managed_settings

    assert STATUS_LINE.stat().st_mode & 0o100  # executable
    folder = Path(tempfile.mkdtemp())
    write_managed_settings(folder)
    assert json.loads((folder / "managed-settings.json").read_text())["statusLine"]["command"] == f"/opt/lab/hooks/{STATUS_LINE.name}"  # fmt: skip
