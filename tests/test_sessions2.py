"""Sessions, second part (Track C2): first prompts and nudges, the wind-down tool, the Stop gate's holds, the status line, the lab's own usage reading and a fresh student at each approach end.

Runs against the fakes of ``tests/fakes`` like ``test_sessions.py`` and ``test_control.py``. What a real Claude does with a
positional prompt, with a resume that carries one, with the Stop hook and with a status line is NOT verified here
(proofs S2, S12 and S13 need the token); each test names the part that is the lab's own.
"""

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from concurrent.futures import wait
from pathlib import Path

import autoresearch.sessions as sessions_module
import pytest
from autoresearch.agent import (
    FIRST_PROMPT,
    REHEARSAL_TOKEN,
    STANDIN_PROMPT,
    STANDIN_STOP_HOOK,
    STANDIN_STOPPED,
    agent_run_command,
)
from autoresearch.control import Reading, read_pause

from helpers import (
    PROXY_AGENTS,
    events,
    make_control,
    make_phase1,
    run_serve,
    stop_serve,
    wait_for,
)
from test_sessions import STUDENT, claude_args, start

POSTDOC, S1, S2 = "postdoc", "student1-g1", "student2-g1"


def run_calls(lab) -> int:
    """How many containers the fake podman-hpc was asked to start so far."""
    return len([c for c in lab.podman_calls() if c["argv"][0] == "run"])


def idle(rig, agent, seconds=1000.0):
    """Mark ``agent`` as idle since ``seconds`` ago and make the transcript old enough (the lab's own definition, :meth:`Sessions.nudge`)."""
    rig.sessions.idle_since[agent] = when = time.time() - seconds
    for path in (rig.sessions.work_dir(agent) / "home").glob(
        ".claude/projects/*/*.jsonl"
    ):
        os.utime(path, (when, when))  # the turn's last write came before its Stop hook


def idle_wake(rig, lab, agent) -> int:
    """Make ``agent`` idle, run ``Control.wake`` and return how many containers were started so far (:func:`run_calls`).

    A nudge starts a new fake Claude, which writes its transcript, and then ``claude_run.json``, a moment after the container
    exists. That write would end the idleness that the next :func:`idle` makes (a turn began since the Stop hook), and the
    nudge of the next wake would, correctly, wait for the one after. So a nudge is waited for until its fake Claude has written.
    """
    idle(rig, agent)
    run_file = rig.sessions.work_dir(agent) / "home" / "claude_run.json"
    stamp, started = run_file.stat().st_mtime_ns, run_calls(lab)
    rig.control.wake()
    if run_calls(lab) > started:
        wait_for(lambda: run_file.stat().st_mtime_ns > stamp, "the nudged fake claude")
    return run_calls(lab)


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
    assert one.sessions.nudge(S1, "x") is False  # nudge_min_minutes (5) have not passed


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
    one.sessions.tools_listed.add(S1)  # its lab tool server started (D-112)
    idle(one, S1)
    one.sessions.catch_up_events = lambda agent, after: []
    one.control.wake()
    one.sessions.catch_up_events = lambda agent, after: ["news"]
    one.sessions.idle_since.pop(S1)
    one.control.wake()  # news, but the agent is working
    assert run_calls(lab) == 1


def test_an_idle_agent_whose_lab_tools_did_not_start_is_started_again(lab, one, quick):
    """In P-005 (21 Dec 2026) a nudged postdoc's tool servers missed Claude Code's 30 s start limit; its news came by its
    hook, so it had none left, and it rested with a successor waiting for a share (D-112). A start clears the listing."""
    one.sessions.catch_up_events = lambda agent, after: []
    one.sessions.tools_listed.add(S1)
    idle(one, S1)
    one.control.wake()  # its tools started: no news, no nudge
    assert run_calls(lab) == 1
    one.sessions.catch_up_events = lambda agent, after: ["news"]
    run_file = one.sessions.work_dir(S1) / "home" / "claude_run.json"
    stamp = run_file.stat().st_mtime_ns
    one.control.wake()  # news: a nudge, whose start clears the listing (the fake Claude's tool server lists nothing)
    wait_for(lambda: run_calls(lab) == 2, "the nudge for the news")
    wait_for(
        lambda: run_file.stat().st_mtime_ns > stamp, "the nudged fake claude"
    )  # its transcript write would end the next idle (D-157 (e))
    assert S1 not in one.sessions.tools_listed
    one.sessions.catch_up_events = lambda agent, after: []
    idle(one, S1)
    one.control.wake()  # nudge_min_minutes (5) have not passed: no storm
    time.sleep(0.3)
    assert run_calls(lab) == 2
    one.sessions.nudged[S1] = 0.0  # they have passed
    one.control.wake()  # no news, but its lab tools did not start: started again
    wait_for(lambda: run_calls(lab) == 3, "the nudge for the missing tools")


@pytest.fixture
def standin(lab):
    """The stand-in started with its fake Claude: ``(rig, home, inbox)``."""
    password = lab.private / "secrets" / "standin_console_password"
    password.parent.mkdir(mode=0o700, exist_ok=True)
    password.write_text("x")
    password.chmod(0o600)
    (lab.root / "roles" / "standin.md").write_text("role")
    agents = sessions_module.AgentsConfig(image=lab.image, profiles={"testing": {"stand_in": sessions_module.ModelEffort(model="claude-haiku-5-5", effort="low")}})  # fmt: skip
    rig = make_control(lab, "standin", standin_password=password, agents=agents)
    home = lab.scratch / "standin" / "home"
    wait_for(lambda: (home / "claude_run.json").exists(), "the fake claude")
    return rig, home, lab.scratch / "standin" / "inbox"


def wake_standin(lab, standin, transcript=1000.0, stopped=1000.0, **pings):
    """Set the ages (seconds) of the transcript, of the stand-in's stop file (``None``: none) and of each named ping, wake once, and return the nudges made."""
    rig, home, inbox = standin
    for path in home.glob(".claude/projects/*/*.jsonl"):
        os.utime(path, (time.time() - transcript,) * 2)
    stop = home / STANDIN_STOPPED
    stop.parent.mkdir(exist_ok=True)
    stop.unlink(missing_ok=True)
    if stopped is not None:
        stop.touch()
        os.utime(stop, (time.time() - stopped,) * 2)
    for name, age in pings.items():
        (inbox / f"{name}.json").write_text("{}")
        os.utime(inbox / f"{name}.json", (time.time() - age,) * 2)
    rig.clock.now = time.time()
    before = run_calls(lab)
    rig.control.wake()
    time.sleep(0.5)
    return run_calls(lab) - before


def test_an_idle_standin_is_woken_once_by_each_new_ping(lab, standin):
    """D-091: the stand-in has no lab socket, so its stop time is the file its own Stop hook touches and its news is a ping newer than its last nudge (the live run of 18 Dec 2026)."""
    rig = standin[0]
    nudges = rig.control.state / "agents" / "standin" / "nudges"
    assert wake_standin(lab, standin) == 0  # no ping at all
    assert (
        wake_standin(lab, standin, stopped=None, **{"0000000001-a": 500.0}) == 0
    )  # no stop file: never stopped
    assert wake_standin(lab, standin, transcript=400.0, **{"0000000001-a": 500.0}) == 0  # a turn began after the stop (a transcript entry later than the stop)  # fmt: skip
    assert wake_standin(lab, standin, transcript=200.0, stopped=200.0, **{"0000000001-a": 500.0}) == 0  # stopped under IDLE_SECONDS (300 s) ago  # fmt: skip
    assert wake_standin(lab, standin, transcript=400.0, stopped=400.0, **{"0000000001-a": 500.0}) == 1  # a ping that came during the turn, which has ended: one nudge  # fmt: skip
    wait_for(lambda: lab.containers() == ["test-lab--standin"], "the container")
    assert claude_args(lab, "standin")[-1] == STANDIN_PROMPT
    count, at = json.loads(nudges.read_text())
    assert (
        count == 0 and abs(at - time.time()) < 60
    )  # the bound of nudges without progress never counts it
    assert (
        wake_standin(lab, standin, transcript=400.0, stopped=400.0) == 0
    )  # the same ping again: it is older than the last nudge
    rig.sessions.nudged["standin"] = time.time() - 240.0  # nudged 4 minutes ago
    assert wake_standin(lab, standin, transcript=400.0, stopped=400.0, **{"0000000002-b": 0.0}) == 0  # a ping later than the last nudge, but nudge_min_minutes (5) have not passed  # fmt: skip
    rig.sessions.nudged["standin"] = time.time() - 16 * 60.0
    assert (
        wake_standin(lab, standin, transcript=400.0, stopped=400.0) == 1
    )  # the interval has passed: the later ping wakes it
    nudges.unlink()  # a restart that lost the time of the last nudge: the pings still in the inbox wake it once
    rig.sessions.nudged["standin"] = time.time() - 16 * 60.0
    assert wake_standin(lab, standin, transcript=400.0, stopped=400.0) == 1


def test_the_standin_starts_with_a_stop_hook_that_touches_its_stop_file(lab, standin):
    """D-091: the lab adds the hook to the stand-in's user settings, once, beside the folders it already adds."""
    _, home, _ = standin
    settings = json.loads((home / ".claude" / "settings.json").read_text())
    assert settings["hooks"]["Stop"] == [{"hooks": [STANDIN_STOP_HOOK]}]
    assert STANDIN_STOPPED in STANDIN_STOP_HOOK["command"] and STANDIN_STOP_HOOK["command"].endswith("; true")  # fmt: skip
    assert settings["permissions"]["additionalDirectories"]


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


def test_the_stop_gate_holds_for_an_extension_that_awaits_an_answer_and_not_once_it_is_answered(
    tmp_path,
):
    from autoresearch.records import Request, write_record

    lab = make_phase1(tmp_path)
    assert stop_answer(lab) == "block"
    fields = dict(originator="student1-g1", created_at=NOW, reason="more_budget", problem="P-001", fields={}, student="student1-g1", judged=True, round_cap=2)  # fmt: skip
    for status, answer in (
        ("open", "allow"),
        ("held", "allow"),
        ("answered", "block"),
        ("closed", "block"),
    ):  # spec Sec. 5.4: "one of its requests awaits an answer"
        write_record(lab.notebook, Request(id="R-0001", status=status, **fields))
        assert stop_answer(lab) == answer, status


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


# ------------------------------------------------------------------------------------ G28

import autoresearch.control as control_module  # noqa: E402
from autoresearch.control import (  # noqa: E402
    FUTURE_SKEW_S,
    OWN_READING_S,
    probe_session_reading,
)

from helpers import DUMMY_TOKEN  # noqa: E402


@pytest.fixture
def probe(lab, monkeypatch):
    """The probe's home with the status-line script in the hooks folder, and a probe that answers in a fraction of a second."""
    shutil.copy(STATUS_LINE, lab.root / "hooks" / "status_line")
    monkeypatch.setattr(control_module, "PROBE_POLL_S", 0.05)
    monkeypatch.setattr(control_module, "PROBE_TIMEOUT_S", 30.0)
    sessions = lab.sessions()
    home = sessions.root / "usage-reader"
    home.mkdir(parents=True, mode=0o700)
    (home / "probe_limits.json").write_text(
        json.dumps(LIMITS)
    )  # what the fake session's status line is told
    return sessions, home


def test_the_probe_session_reads_the_limits_with_the_agents_token_and_is_kept(
    lab, probe
):
    sessions, home = probe
    reading = probe_session_reading(sessions)
    assert (reading.five_hour.used_percentage, reading.five_hour.resets_at, reading.seven_day.resets_at) == (45, 1_800_000_000, 1_800_400_000)  # fmt: skip
    run = json.loads((home / "probe_run.json").read_text())
    assert (
        run["env"]["CLAUDE_CODE_OAUTH_TOKEN"] == DUMMY_TOKEN
    )  # the agents' token file, read by the shell
    assert run["env"]["HOME"] == str(home) and run["args"][:2] == ["--tools", ""] and DUMMY_TOKEN not in " ".join(run["args"])  # fmt: skip
    assert lab.tmux_sessions() == ["test-lab--usage-probe"]
    time.sleep(
        1.1
    )  # "at" has whole seconds: the second request must not be satisfied by the first reply
    probe_session_reading(sessions)
    transcript = (home / ".claude" / "projects" / "-probe" / "probe.jsonl").read_text()
    assert transcript.count('"reply"') == 2 and lab.tmux_sessions() == [
        "test-lab--usage-probe"
    ]  # one session, two requests
    assert (
        DUMMY_TOKEN
        not in (lab.sockets / "fake_tmux" / "test-lab--usage-probe.json").read_text()
    )


def test_the_probe_home_has_the_first_run_state_and_the_session_starts_in_a_folder_that_is_not_the_home(
    lab, probe
):
    sessions, home = probe
    probe_session_reading(sessions)
    state = json.loads((home / ".claude.json").read_text())
    assert state["hasCompletedOnboarding"] is True
    assert state["projects"] == {str(home / "work"): {"hasTrustDialogAccepted": True}}
    run = json.loads((home / "probe_run.json").read_text())
    assert run["cwd"] == str(
        home / "work"
    ) and '"skipAutoPermissionPrompt": true' in " ".join(run["args"])


def test_a_probe_session_that_does_not_answer_is_no_reading(lab, probe, monkeypatch):
    sessions, home = probe
    (home / "probe_limits.json").unlink()  # the fake session stays silent
    monkeypatch.setattr(control_module, "PROBE_TIMEOUT_S", 1.0)
    assert probe_session_reading(sessions) is None


def test_a_probe_home_the_lab_cannot_write_is_no_reading_not_an_exception(lab, probe):
    """A failure to make ``<home>/work`` or ``.claude.json`` is a failed reading, so ``usage.reading_missing`` is raised (D-074, review)."""
    sessions, home = probe
    home.chmod(0o500)
    try:
        assert probe_session_reading(sessions) is None and lab.tmux_sessions() == []
    finally:
        home.chmod(0o700)


def lab_reading(rig, five=96.0, five_resets=None, seven=10.0, age=0.0):
    """The lab's last good reading, as ``usage_cycle`` keeps it in ``state/lab_reading.json``."""
    when = rig.clock.now - age
    reading = control_module.Reading(at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(when)), five_hour={"used_percentage": five, "resets_at": five_resets}, seven_day={"used_percentage": seven, "resets_at": when + 9e5})  # fmt: skip
    (rig.sessions.state / "lab_reading.json").write_text(reading.model_dump_json())
    return reading


@pytest.fixture
def paused(lab, monkeypatch):
    """A lab paused for usage (the postdoc's and a student's files said 96%), with the lab's own reading faked."""
    rig = make_control(lab, POSTDOC, S1, usage={"lab_reading": "probe_session"})
    rig.write_usage(S1, 96.0, 10)
    rig.control.usage_cycle()
    assert read_pause(rig.sessions.state).trigger["window"] == "five_hour"
    rig.answers = []  # what the next own readings will be: Reading objects or None
    monkeypatch.setattr(
        control_module,
        "probe_session_reading",
        lambda sessions, probe_command=None: rig.answers.pop(0),
    )
    return rig


def cycle_after(rig, seconds):
    rig.clock.advance(seconds)
    rig.control.usage_cycle()


def test_a_probe_reading_below_the_limit_ends_a_usage_pause_and_the_probe_is_ended(
    lab, probe
):
    _, home = (
        probe  # the fixture's probe home is that of every ``Sessions`` of this lab
    )
    rig = make_control(lab, S1, usage={"lab_reading": "probe_session"})
    rig.write_usage(S1, 96.0, 10)
    rig.control.usage_cycle()
    assert read_pause(rig.sessions.state) is not None
    (home / "probe_limits.json").write_text(json.dumps({**LIMITS, "five_hour": {"used_percentage": 40, "resets_at": 1_800_000_000}}))  # fmt: skip
    cycle_after(rig, 1)
    assert (
        read_pause(rig.sessions.state) is None
    )  # the lab's own reading, 40%, ended it
    assert "test-lab--usage-probe" not in lab.tmux_sessions()
    assert json.loads((rig.sessions.state / "lab_reading.json").read_text())["five_hour"]["resets_at"] == 1_800_000_000  # fmt: skip


def test_the_fallback_restarts_the_agents_one_at_a_time_after_the_labs_own_last_reset_time(
    paused,
):
    rig = paused
    reset = rig.clock.now + 3600
    rig.answers += [
        lab_reading(rig, 96.0, five_resets=reset)
    ]  # still above the limit: stays paused, but the lab has read a reset time
    cycle_after(rig, 1)
    assert read_pause(rig.sessions.state) is not None
    rig.answers += [None, None, None]  # then the reading fails
    cycle_after(rig, OWN_READING_S + 1)
    assert (
        read_pause(rig.sessions.state) is not None
        and len(rig.events("usage.reading_missing")) == 1
    )
    cycle_after(
        rig, reset - rig.clock.now + FUTURE_SKEW_S - 10
    )  # not yet: the reset plus the tolerance of clocks
    assert read_pause(rig.sessions.state) is not None
    cycle_after(
        rig, OWN_READING_S
    )  # the next reading of the lab's own, which fails again
    assert read_pause(rig.sessions.state) is None
    times = sorted(t for t, _ in rig.control.queue)
    assert [a for _, a in sorted(rig.control.queue)] == [POSTDOC, S1] and times[1] - times[0] == 300  # one every resume_stagger_minutes  # fmt: skip


@pytest.mark.parametrize(
    "last", ["none", "ended_before_the_pause", "only_the_other_window"]
)
def test_the_fallback_trusts_only_a_reset_time_the_lab_read_that_lies_after_the_pause_began(
    paused, last
):
    rig = paused
    if (
        last == "ended_before_the_pause"
    ):  # a window that had ended before the agents hit the limit
        lab_reading(rig, five_resets=rig.clock.now - 7200)
    elif (
        last == "only_the_other_window"
    ):  # the five-hour window caused the pause; the weekly reset says nothing of it
        lab_reading(rig, five_resets=None)
    rig.write_usage(S1, 99.0, 10)
    rig.answers += [None] * 3
    for _ in range(3):
        cycle_after(rig, 10 * 3600)
    assert (
        read_pause(rig.sessions.state) is not None
    )  # an agent's file (its resets_at was 1) never restarts anyone


# ------------------------------------------------------------------------------------ G30

NOTE_PATH = "problems/P-001/handoff.md"


@pytest.fixture
def ending(lab, monkeypatch):
    """A running postdoc and student whose approach ended and who wrote its handoff note (the control's ``finished`` says so)."""
    rig = make_control(lab, POSTDOC, S1)
    rig.control.finished = lambda: {S1: NOTE_PATH}
    (rig.sessions.state / "agents" / S1 / "handoff").write_text(
        NOTE_PATH
    )  # what ``write_handoff`` leaves: the successor is pointed at it
    rig.asked = []  # the wind-downs the control asked for: (agent, seconds); the agent answers at once
    monkeypatch.setattr(rig.control, "wind_down", lambda agent, seconds: rig.asked.append((agent, seconds)) or True)  # fmt: skip
    return rig


def retire(rig):
    """Run ``Control.retire`` and wait for the replacements it began (they run in worker threads)."""
    wait(rig.control.retire(), timeout=60)


def states_of(rig):
    return {a: (r.state, r.stop_reason) for a, r in rig.sessions.load()[0].items()}


def test_a_student_that_wrote_its_handoff_is_replaced_once_and_its_successor_is_pointed_at_the_note(
    lab, ending
):
    retire(ending)
    assert states_of(ending) == {POSTDOC: ("running", None), S1: ("replaced", "approach_ended"), "student1-g2": ("running", None)}  # fmt: skip
    argv = lab.container("test-lab--student1-g2")["command"]
    assert (
        argv[-1]
        == f"Read the handoff note /lab/notebook/{NOTE_PATH}, then call mcp__lab__lab_state and continue."
    )
    runs = run_calls(lab)
    for _ in range(
        3
    ):  # the next passes find the successor started: no second replacement
        retire(ending)
    assert run_calls(lab) == runs and len(ending.added) == 1


def test_a_crash_between_the_steps_of_the_replacement_is_finished_by_the_next_pass_and_not_repeated(lab, ending, monkeypatch):  # fmt: skip
    calls = []

    def add_agent(agent):
        calls.append(agent.lab_id)
        if len(calls) == 1:
            raise OSError(
                "killed here"
            )  # after the record was replaced and the successor made, before it started

    monkeypatch.setattr(ending.control, "add_agent", add_agent)
    retire(ending)
    assert states_of(ending)[S1] == ("replaced", "approach_ended") and states_of(ending)["student1-g2"] == ("stopped", "created")  # fmt: skip
    retire(ending)
    assert states_of(ending)["student1-g2"] == ("running", None)
    assert lab.container("test-lab--student1-g2")["command"][-1].endswith(f"{NOTE_PATH}, then call mcp__lab__lab_state and continue.")  # fmt: skip
    runs = run_calls(lab)
    retire(ending)
    assert calls == ["student1-g2", "student1-g2"] and run_calls(lab) == runs and len(states_of(ending)) == 3  # fmt: skip


def test_nobody_is_replaced_while_the_lab_is_paused_or_when_the_student_is_not_there(
    lab, ending
):
    ending.control.pause()
    retire(ending)
    assert states_of(ending)[S1][0] == "paused"
    ending.control.finished = lambda: {
        S1: NOTE_PATH,
        "student9-g1": NOTE_PATH,
    }  # and a note of a student the lab does not have
    ending.control.command("resume", {})
    retire(ending)
    assert states_of(ending)[S1] == ("replaced", "approach_ended") and "student9-g2" not in states_of(ending)  # fmt: skip


# ------------------------------------------------------------------------------------ G40

SCRIPTED = [
    "sh",
    "-c",
    "echo scripted > $HOME/scripted.txt; sleep 600",
]  # what plays the agent in a rehearsal
REHEARSAL = REHEARSAL_TOKEN + "\n"


def no_real_claude(lab) -> None:
    """The fake ``claude`` on the containers' PATH writes ``claude_run.json`` into its home when it runs: none did."""
    assert not list(lab.scratch.glob("agents/*/home/claude_run.json"))


def test_with_the_placeholder_token_and_a_scripted_command_no_real_claude_runs(lab):
    sessions = lab.sessions(agent_command=SCRIPTED)  # writes the placeholder token
    sessions.create(S1)
    sessions.start(S1)
    wait_for(lambda: (lab.scratch / "agents" / S1 / "home" / "scripted.txt").exists(), "the scripted command")  # fmt: skip
    assert lab.container(f"test-lab--{S1}")["command"] == SCRIPTED and lab.container(f"test-lab--{S1}")["env"]["CLAUDE_CODE_OAUTH_TOKEN"] == REHEARSAL_TOKEN  # fmt: skip
    no_real_claude(lab)
    sessions.stop(S1, reason="owner", state="stopped")
    sessions.start(S1)  # a resume runs the scripted command again, not claude
    no_real_claude(lab)


def test_a_real_claude_is_refused_with_the_placeholder_token_and_nothing_is_started(
    lab,
):
    lab.token_file.write_text(REHEARSAL)
    sessions = lab.sessions()  # no agent_command
    sessions.create(S1)
    with pytest.raises(ValueError, match="rehearsal placeholder"):
        sessions.start(S1)
    assert run_calls(lab) == 0 and lab.tmux_sessions() == [] and not list((lab.sockets / "env").glob("*"))  # fmt: skip
    assert sessions.read_record(S1).state == "stopped"


def test_the_labs_own_usage_reading_does_not_start_claude_with_the_placeholder_token(
    lab, probe, monkeypatch
):
    sessions, home = probe
    lab.token_file.write_text(REHEARSAL)
    real, ran = subprocess.run, []
    monkeypatch.setattr(control_module.subprocess, "run", lambda argv, *a, **k: (ran.append(argv), real(argv, *a, **k))[1])  # fmt: skip
    with pytest.raises(
        ValueError, match="rehearsal placeholder"
    ):  # a wrong configuration, loud: set usage.lab_reading to none
        probe_session_reading(sessions)
    with pytest.raises(ValueError, match="rehearsal placeholder"):
        control_module.sdk_usage_reading(lab.token_file, home)
    assert not [a for a in ran if "claude" in str(a)] and lab.tmux_sessions() == [] and not (home / "probe_run.json").exists()  # fmt: skip


def test_serve_starts_a_rehearsal_lab_on_the_placeholder_token_and_the_lab_yaml_command(
    lab,
):
    lab.write_config(agent_command=SCRIPTED)
    lab.sessions().create(POSTDOC)
    lab.sync_registry()
    lab.token_file.write_text(REHEARSAL)
    process = run_serve(lab)
    wait_for(lambda: (lab.sockets / "step").exists() and (lab.sockets / "step").read_text() == "13", "the cold start", timeout=120)  # fmt: skip
    wait_for(lambda: (lab.scratch / "agents" / POSTDOC / "home" / "scripted.txt").exists(), "the scripted command", timeout=60)  # fmt: skip
    no_real_claude(lab)
    stop_serve(lab)
    process.wait(timeout=60)


@pytest.mark.parametrize("what", ["request", "report", "approach"])
def test_an_idle_postdoc_is_woken_by_a_students_request_report_or_approach_note(lab, quick, tmp_path, what):  # fmt: skip
    """D-078: ``Control.wake`` with the real filter of ``LabView.items`` over a real journal: the postdoc is nudged once the student sends it something."""
    from test_flow_tools import BLOCKED, lab_with, propose, report_args

    rig, flow = make_control(lab, POSTDOC), lab_with(tmp_path / "flow")
    rig.sessions.catch_up_events = flow.view.catch_up
    wait_for(lambda: (lab.scratch / "agents" / POSTDOC / "home" / "claude_run.json").exists(), "the fake claude")  # fmt: skip
    rig.sessions.tools_listed.add(POSTDOC)  # its lab tool server started (D-112)
    idle(rig, POSTDOC)
    before = run_calls(lab)
    rig.control.wake()
    assert run_calls(lab) == before  # nothing sent yet
    if what == "request":
        assert flow.call(flow.agent, "request_postdoc", reason="blocked", problem="P-001", fields=BLOCKED, text="stuck")["ok"]  # fmt: skip
    elif what == "approach":
        assert propose(flow)
    else:
        propose(flow)
        flow.call(
            PROXY_AGENTS["postdoc"],
            "agree_approach",
            approach="A-001",
            decision="agreed",
        )
        assert flow.call(flow.agent, "submit_report", **report_args(flow))["ok"]
    rig.control.wake()
    wait_for(lambda: run_calls(lab) == before + 1, "the nudge")


@pytest.mark.parametrize(
    ("what", "woken"),
    [
        ("problem_change", False),
        ("blocked", True),
        ("approach", True),
        ("report", True),
    ],
)
def test_an_idle_postdoc_waits_for_its_batch_of_ordinary_requests_but_not_for_a_student_who_waits_on_it(lab, quick, tmp_path, what, woken):  # fmt: skip
    """Plan L428, ``communication.postdoc_batch_minutes``: a ``problem_change`` request waits for the next batch; a ``blocked`` request (D-273), an approach note (no trial before it is agreed) and a report (waits for its mark) wake the postdoc at once."""
    from test_flow_tools import BLOCKED, lab_with, propose, report_args

    rig, flow = make_control(lab, POSTDOC), lab_with(tmp_path / "flow")
    rig.sessions.catch_up_events = flow.view.catch_up
    wait_for(lambda: (lab.scratch / "agents" / POSTDOC / "home" / "claude_run.json").exists(), "the fake claude")  # fmt: skip
    rig.sessions.tools_listed.add(POSTDOC)
    rig.control.batch_seconds = lambda: 3600.0
    nudges = rig.control.state / "agents" / POSTDOC / "nudges"
    nudges.parent.mkdir(parents=True, exist_ok=True)
    nudges.write_text(
        json.dumps([1, rig.clock.now - 600])
    )  # nudged ten minutes ago, inside the batch
    if what == "problem_change":
        assert flow.call(flow.agent, "request_postdoc", reason="problem_change", problem="P-001", fields={"change": "a wider grid", "evidence": "the error is flat on this one"}, text="please look")["ok"]  # fmt: skip
    elif what == "blocked":
        assert flow.call(flow.agent, "request_postdoc", reason="blocked", problem="P-001", fields=BLOCKED, text="stuck")["ok"]  # fmt: skip
    elif what == "approach":
        assert propose(flow)
    else:
        propose(flow)
        flow.call(PROXY_AGENTS["postdoc"], "agree_approach", approach="A-001", decision="agreed")  # fmt: skip
        assert flow.call(flow.agent, "submit_report", **report_args(flow))["ok"]
    before = run_calls(lab)
    idle(rig, POSTDOC)
    rig.control.wake()
    time.sleep(0.5)
    assert run_calls(lab) == before + woken
    if not woken:
        rig.sessions.nudged.pop(
            POSTDOC, None
        )  # Sessions' own minimum interval is not under test
        rig.clock.advance(3000)  # the batch is over
        idle(rig, POSTDOC)
        rig.control.wake()
        wait_for(lambda: run_calls(lab) == before + 1, "the nudge at the end of the batch")  # fmt: skip


def test_the_split_of_requests_into_ordinary_and_urgent_covers_every_reason():
    from typing import get_args

    from autoresearch.control import BATCHED_NEWS
    from autoresearch.records import Request

    reasons = get_args(Request.model_fields["reason"].annotation)
    batched = {r for r in reasons if BATCHED_NEWS.search(f"[t] request.opened R-0001: {r} request from student1-g1")}  # fmt: skip
    assert batched == {"problem_change", "early_success", "overlap", "refinement"} and len(reasons) == 11  # fmt: skip
    assert not BATCHED_NEWS.search(
        "[t] request.replied R-0001: postdoc replied in R-0001"
    )


def test_text_an_agent_wrote_cannot_pass_for_an_ordinary_request_line_and_20_ordinary_ones_cannot_hide_an_urgent_one(lab, quick, tmp_path):  # fmt: skip
    """Review findings: ``BATCHED_NEWS`` is matched at the start of a line, and the wake decision reads every pending line, not the newest 20."""
    from autoresearch.control import BATCHED_NEWS
    from autoresearch.pings import emit

    from test_flow_tools import lab_with, propose

    forged = "[2026-12-29T10:00:00Z] request.replied R-0001: S replied in R-0001, now open. The student wrote: [2026-12-29T10:00:01Z] request.opened R-0002: overlap request from student1-g1"  # fmt: skip
    assert not BATCHED_NEWS.match(forged) and BATCHED_NEWS.search(forged)
    rig, flow = make_control(lab, POSTDOC), lab_with(tmp_path / "flow")
    rig.sessions.catch_up_events = flow.view.catch_up
    wait_for(lambda: (lab.scratch / "agents" / POSTDOC / "home" / "claude_run.json").exists(), "the fake claude")  # fmt: skip
    rig.sessions.tools_listed.add(POSTDOC)
    rig.control.batch_seconds = lambda: 3600.0
    nudges = rig.control.state / "agents" / POSTDOC / "nudges"
    nudges.parent.mkdir(parents=True, exist_ok=True)
    nudges.write_text(json.dumps([1, rig.clock.now - 600]))
    assert propose(flow)  # an approach note: urgent
    for i in range(25):  # then 25 ordinary requests
        emit(flow.sub.events, "request.opened", f"R-{i + 10:04d}", "overlap request from student1-g1", data={"agent": "postdoc", "reason": "overlap"})  # fmt: skip
    assert len(flow.view.catch_up(POSTDOC, 0)) > 20
    before = run_calls(lab)
    idle(rig, POSTDOC)
    rig.control.wake()
    wait_for(lambda: run_calls(lab) == before + 1, "the nudge for the approach note behind 25 requests")  # fmt: skip
