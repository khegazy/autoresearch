"""What the adversarial review of the second sessions track left open, settled (nine items; ``docs/design/sessions.qmd``, ``control.qmd``, ``lab_tools.qmd``).

Each test names the rule it holds. Runs against the fakes of ``tests/fakes`` like ``test_sessions2.py``; what a real Claude
does with a nudge, a wind-down message or a resume is NOT verified here (proofs S2, S12, S13).
"""

import asyncio
import contextlib
import importlib.util
import json
import shutil
import threading
import time
from concurrent.futures import wait
from pathlib import Path

import autoresearch.control as control_module
import pytest
from autoresearch import lab_manager
from autoresearch.agent import FIRST_PROMPT, REHEARSAL_TOKEN, read_claude_token
from autoresearch.control import NUDGES_WITHOUT_PROGRESS, end_probe
from autoresearch.git_fetch import FetchRefused
from autoresearch.lab_manager import choose_sockets
from autoresearch.records import Approach, Handoff, path_name
from autoresearch.sessions import LabManagerConfig, run_tmux
from autoresearch.submission import Communication

from helpers import make_control, run_serve, stop_serve, wait_for
from test_control import call_wound_down
from test_fetch_commit import fx, git, refs  # noqa: F401 - fx is a fixture
from test_lab_manager import _edit, reloading  # noqa: F401 - reloading is a fixture
from test_sessions2 import (  # noqa: F401 - fixtures
    LIMITS,
    NOTE_PATH,
    POSTDOC,
    REHEARSAL,
    S1,
    SCRIPTED,
    idle,
    idle_wake,
    probe,
    quick,
    run_calls,
    states_of,
)

PROBE = "test-lab--usage-probe"

# ------------------------------------------------------------------------------------ 1: nudges


@pytest.mark.parametrize(("reason", "told"), [("nudge", True), ("owner_stop", False)])
def test_a_nudge_is_not_a_start_for_the_no_progress_clock(lab, reason, told):
    """``watchdog_cycle`` measures progress from the newest of the agent's progress, its first start and its last stop. A
    nudge writes ``stopped_at`` = now (the catch-up message uses it), so an agent nudged again and again never raised
    ``agent.no_progress``. Any other stop still counts as a restart of the clock (unchanged)."""
    rig = make_control(lab, S1)
    rig.clock.advance(
        6.5 * 3600
    )  # the first start was 6.5 hours ago; a stop or nudge 1.5 hours ago
    stopped = time.strftime(
        "%Y-%m-%dT%H:%M:%SZ", time.gmtime(rig.clock.now - 1.5 * 3600)
    )
    rig.sessions._write(
        S1, rig.sessions.read_record(S1), stop_reason=reason, stopped_at=stopped
    )
    rig.control.watchdog_cycle()
    assert len(rig.events("agent.no_progress")) == (1 if told else 0)


@pytest.mark.parametrize("watchdog_told", [False, True])
def test_after_three_nudges_without_progress_the_lab_nudges_no_more_and_the_existing_event_tells_the_owner(
    lab,
    quick,  # noqa: F811
    watchdog_told,
):
    """``Sessions.nudge`` only spaces nudges by ``nudge_min_minutes``, so "Stop gate exhausted, nudge" repeated for ever, each
    time reading the whole context again. After :data:`NUDGES_WITHOUT_PROGRESS` nudges in a row with no progress (the
    watchdog's :func:`progress_times`) in between, ``Control.wake`` stops, once, with ``agent.no_progress`` (not again if
    the watchdog raised it); progress starts the count again. The count is ``state/agents/<id>/nudges``."""
    config = LabManagerConfig(
        stop_grace_minutes=0.02, admission_min_free_gib=0, nudge_min_minutes=1e-9
    )
    rig = make_control(lab, S1, config=config)
    wait_for(
        lambda: (rig.sessions.work_dir(S1) / "home" / "claude_run.json").exists(),
        "the fake claude",
    )
    rig.sessions.catch_up_events = lambda agent, after: ["news"]
    if watchdog_told:
        rig.control._no_progress.add(S1)
    before = run_calls(lab)

    def cycle() -> int:
        return idle_wake(rig, lab, S1) - before

    assert [cycle() for _ in range(NUDGES_WITHOUT_PROGRESS)] == [1, 2, 3]
    assert [cycle() for _ in range(3)] == [3, 3, 3]  # no fourth nudge
    assert len(rig.events("agent.no_progress")) == (0 if watchdog_told else 1)  # once
    assert json.loads((rig.sessions.state / "agents" / S1 / "nudges").read_text())[0] == NUDGES_WITHOUT_PROGRESS + 1  # fmt: skip
    rig.progress[S1] = (
        rig.clock.now + 1
    )  # a trial, checkpoint, finding or report since the last nudge
    assert cycle() == 4  # nudged again
    assert (
        json.loads((rig.sessions.state / "agents" / S1 / "nudges").read_text())[0] == 1
    )


# ------------------------------------------------------------------------------------ 3: agent_command


def test_a_scripted_command_goes_with_the_placeholder_token_only_and_a_real_claude_with_a_real_one(
    lab,
):
    """The token file holds the placeholder if and only if ``lab_manager.agent_command`` replaces ``claude``: a scripted
    command runs with the agents' mounts and must never receive a real token."""
    assert read_claude_token(lab.token_file) == lab.token_file.read_text().strip()
    with pytest.raises(ValueError, match="never receive a real token"):
        read_claude_token(lab.token_file, real_claude=False)
    lab.token_file.write_text(REHEARSAL)
    assert read_claude_token(lab.token_file, real_claude=False) == REHEARSAL_TOKEN
    with pytest.raises(ValueError, match="rehearsal placeholder"):
        read_claude_token(lab.token_file)


def test_serve_refuses_a_scripted_command_with_a_real_token_before_it_takes_the_lock(
    lab,
):
    lab.write_config(agent_command=SCRIPTED)
    lab.sessions().create(POSTDOC)
    lab.sync_registry()
    sockets, _ = choose_sockets(None, lab.holder)
    with pytest.raises(ValueError, match="must hold the rehearsal placeholder"):
        asyncio.run(lab_manager.serve(lab.private, sockets))
    assert (
        not (lab.state / "serve.lock").exists()
        and not lab.tmux_sessions()
        and not lab.containers()
    )


def test_a_reload_cannot_change_the_agent_command(lab, reloading):  # noqa: F811
    """The token file was checked against ``agent_command`` at the start; a reload that changed it would run a scripted command
    with a real token, or a real claude with the placeholder."""
    _, before, rig = reloading
    _edit(
        lab,
        lambda d: d["lab_manager"].update(agent_command=SCRIPTED, watchdog_minutes=7),
    )
    with pytest.raises(ValueError, match="agent_command cannot change"):
        lab_manager.reload_config(lab.private, *before, rig.sessions, rig.control)
    assert (
        rig.sessions.config.agent_command is None
        and rig.sessions.config.watchdog_minutes != 7
    )


@pytest.fixture
def scripted_probe(lab, probe):  # noqa: F811
    """The fake ``claude`` (and the ``process_alive.py`` it imports) copied to a path of its own and removed from the PATH: only ``probe_command`` can reach it."""
    command = [str(lab.root / "scripted_probe")]
    shutil.copy(lab.bin / "claude", command[0])
    shutil.copy(
        lab.bin / "process_alive.py", lab.root
    )  # the fake imports it from its own folder
    (lab.bin / "claude").unlink()
    return *probe, command


def test_a_probe_command_replaces_claude_in_the_usage_probe_under_the_placeholder_token(
    lab, scripted_probe
):
    """The probe session runs as before (tmux session, status line, reading dated by the reply) with the placeholder
    token; ``claude`` is not on the PATH, so nothing but ``probe_command`` could have answered."""
    sessions, home, command = scripted_probe
    lab.token_file.write_text(REHEARSAL)
    reading = control_module.probe_session_reading(sessions, command)
    run = json.loads((home / "probe_run.json").read_text())
    assert reading.five_hour.used_percentage == LIMITS["five_hour"]["used_percentage"] and PROBE in lab.tmux_sessions()  # fmt: skip
    assert run["env"]["CLAUDE_CODE_OAUTH_TOKEN"] == REHEARSAL_TOKEN and run["args"][:2] == ["--tools", ""]  # fmt: skip
    assert not list(lab.scratch.glob("**/claude_run.json")) and not (home / "usage_run.json").exists()  # fmt: skip


def test_a_usage_pause_ends_through_the_probe_command_of_the_lab_yaml(
    lab, scripted_probe
):
    """``Control`` hands ``usage.probe_command`` to the reading: a reading below ``pause_at`` ends the pause."""
    _, home, command = scripted_probe
    rig = make_control(lab, S1, usage={"lab_reading": "probe_session", "probe_command": command}, agent_command=SCRIPTED)  # fmt: skip
    rig.write_usage(S1, 96.0, 10)
    rig.control.usage_cycle()
    assert control_module.read_pause(rig.sessions.state).cause == "usage"
    (home / "probe_limits.json").write_text(json.dumps({**LIMITS, "five_hour": {"used_percentage": 40, "resets_at": 1_800_000_000}}))  # fmt: skip
    rig.clock.advance(1)
    rig.control.usage_cycle()
    assert control_module.read_pause(rig.sessions.state) is None and PROBE not in lab.tmux_sessions()  # fmt: skip
    assert json.loads((rig.sessions.state / "lab_reading.json").read_text())["five_hour"]["used_percentage"] == 40  # fmt: skip


def test_a_probe_command_goes_with_the_placeholder_token_only(
    lab, scripted_probe, monkeypatch
):
    """One rule (``read_claude_token``) for ``agent_command`` and ``probe_command``: a real token with a probe command is refused
    by the reading (no session starts) and by ``serve`` before it takes the lock; without one the placeholder is refused as before."""
    sessions, home, command = scripted_probe
    with pytest.raises(ValueError, match="must hold the rehearsal placeholder"):
        control_module.probe_session_reading(sessions, command)  # a real token
    with pytest.raises(ValueError, match="must hold the rehearsal placeholder"):
        read_claude_token(lab.token_file, probe_command=command)
    assert lab.tmux_sessions() == [] and not (home / "probe_run.json").exists()
    lab.write_config()
    _edit(lab, lambda d: d.setdefault("usage", {}).update(probe_command=command))
    sockets, _ = choose_sockets(None, lab.holder)
    with pytest.raises(ValueError, match="must hold the rehearsal placeholder"):
        asyncio.run(lab_manager.serve(lab.private, sockets))
    assert not (lab.state / "serve.lock").exists()
    lab.token_file.write_text(REHEARSAL)
    which = (
        shutil.which
    )  # a machine without claude (CI) gives None before the token is read
    monkeypatch.setattr(shutil, "which", lambda name: "/never/run/claude" if name == "claude" else which(name))  # fmt: skip
    with pytest.raises(ValueError, match="rehearsal placeholder"):
        control_module.probe_session_reading(sessions)  # no probe_command
    assert lab.tmux_sessions() == []


def test_a_reload_cannot_change_the_probe_command(lab, reloading):  # noqa: F811
    _, before, rig = reloading
    _edit(
        lab,
        lambda d: (
            d["lab_manager"].update(watchdog_minutes=7),
            d.setdefault("usage", {}).update(probe_command=SCRIPTED),
        ),
    )
    with pytest.raises(ValueError, match="probe_command cannot change"):
        lab_manager.reload_config(lab.private, *before, rig.sessions, rig.control)
    assert rig.control.usage.probe_command is None and rig.sessions.config.watchdog_minutes != 7  # fmt: skip


# ------------------------------------------------------------------------------------ 4: the probe session


def new_session(lab, name: str) -> None:
    """A tmux session of the fake server, as the probe's would be."""
    run_tmux(lab.sockets, "new-session", "-d", "-s", name, "--", "sleep", "600")


def test_the_probe_session_is_ended_by_its_exact_name_only(lab):
    others = [
        "test-lab--usage-probe-x",
        "other-lab--usage-probe",
        "test-lab--student1-g1",
    ]
    for name in (PROBE, *others):
        new_session(lab, name)
    end_probe(make_control(lab, start=False).sessions)
    assert lab.tmux_sessions() == sorted(others)


@pytest.mark.parametrize("how", ["resume", "stop", "pause"])
def test_the_probe_session_ends_with_a_usage_pause_whoever_ends_it(lab, probe, how):  # noqa: F811
    """The probe is needed during a usage pause only; before, only the lab's own reading that ended the pause killed it, so
    an owner's ``resume``, ``stop`` or ``pause`` left a session running (and holding a token) for ever."""
    rig = make_control(lab, S1, usage={"lab_reading": "probe_session"})
    rig.write_usage(S1, 96.0, 10)
    rig.control.usage_cycle()
    assert control_module.read_pause(rig.sessions.state).cause == "usage"
    assert (
        control_module.probe_session_reading(rig.sessions) is not None
        and PROBE in lab.tmux_sessions()
    )
    assert rig.control.command(how, {})["ok"]
    assert PROBE not in lab.tmux_sessions()


def test_serve_in_a_rehearsal_tells_the_owner_and_ends_the_probe_session_at_the_cold_start_and_at_shutdown(
    lab,
):
    """Item 3: with ``agent_command`` set ``serve`` warns and writes the owner event of every start, ``lab_manager.restarted``,
    with the word REHEARSAL (no new event name). Item 4: a probe session a crash left is ended at the cold start (step 10),
    and the one of this run at shutdown; a session of another name is left alone."""
    lab.write_config(agent_command=SCRIPTED)
    lab.sessions().create(POSTDOC)
    lab.sync_registry()
    lab.token_file.write_text(REHEARSAL)
    for name in (PROBE, f"{PROBE}-x"):
        new_session(lab, name)
    process = run_serve(lab)
    wait_for(lambda: (lab.sockets / "step").exists() and (lab.sockets / "step").read_text() == "13", "the cold start", timeout=120)  # fmt: skip
    assert lab.tmux_sessions().count(PROBE) == 0 and f"{PROBE}-x" in lab.tmux_sessions()
    restarted = [json.loads(line) for line in (lab.state / "events.jsonl").read_text().splitlines() if '"lab_manager.restarted"' in line]  # fmt: skip
    assert len(restarted) == 1 and "REHEARSAL" in restarted[0]["summary"] and restarted[0]["data"] == {"rehearsal": True}  # fmt: skip
    new_session(lab, PROBE)  # one this run's reading would have made
    stop_serve(lab)
    process.wait(timeout=60)
    assert lab.tmux_sessions().count(PROBE) == 0 and f"{PROBE}-x" in lab.tmux_sessions()


# ------------------------------------------------------------------------------------ 5: retire


@pytest.mark.parametrize("how", ["retire", "owner"])
def test_a_retired_student_is_asked_to_wind_down_by_the_one_path_of_the_owners_replace(
    lab, monkeypatch, how
):
    """D-049/D-050: the old student is replaced at its approach end. It was ended within a cycle of ``write_handoff``,
    mid-turn. ``Control.retire`` now calls ``Control.replace``, which asks it to wind down (``wound_down``, within
    ``stop_grace_minutes``) and then replaces it, as the owner's ``replace`` does: both give the same result; the note
    only points the successor at the handoff. On either path the lab then closes the old student's open requests and tells
    the postdoc (``abandon``, once; Q-FLOW-2), and does nothing to its trials."""
    monkeypatch.setattr(control_module, "WIND_DOWN_POLL_S", 0.02)
    rig = make_control(lab, POSTDOC, S1)
    rig.control.finished = lambda: {S1: NOTE_PATH}
    (rig.sessions.state / "agents" / S1 / "handoff").write_text(
        NOTE_PATH
    )  # what ``write_handoff`` leaves: the successor is pointed at it
    abandoned = []
    rig.control.abandon = lambda old, new: abandoned.append((old, new)) or ""
    helper = threading.Thread(target=answer, args=(rig, S1))
    helper.start()
    if how == "retire":
        wait(rig.control.retire(), timeout=60)
    else:
        assert rig.control.command("replace", {"agent": S1})["ok"]
    helper.join(30)
    asked = [
        r[2]["text"]
        for r in rig.requests
        if r[1] == "/api/v1/messages" and "wound_down" in r[2]["text"]
    ]
    assert len(asked) == 1 and "a fresh student takes over your slot" in asked[0]
    assert states_of(rig) == {POSTDOC: ("running", None), S1: ("replaced", "approach_ended" if how == "retire" else "owner_replace"), "student1-g2": ("running", None)}  # fmt: skip
    assert (
        rig.sessions.read_record(S1).stopped_mid_turn is False
    )  # it answered: it had finished its step
    assert not rig.sessions.wind_down_file(S1).exists()
    assert abandoned == [(S1, "student1-g2")]


def test_the_retirement_waits_in_a_worker_thread_not_in_the_cycle_and_is_begun_once(
    lab,
):
    """A wind-down waits up to ``stop_grace_minutes`` for the agent: ``retire`` runs inside ``Control.cycle``, which also
    holds the usage rule, so it only begins the replacement and returns; a student whose replacement is under way is not begun again."""
    rig = make_control(lab, POSTDOC, S1)
    rig.control.finished = lambda: {S1: NOTE_PATH}
    (rig.sessions.state / "agents" / S1 / "handoff").write_text(
        NOTE_PATH
    )  # what ``write_handoff`` leaves: the successor is pointed at it
    held, release = threading.Event(), threading.Event()
    rig.control.wind_down = lambda agent, seconds: (
        held.set() or release.wait(60) or True
    )
    started = time.monotonic()
    futures = rig.control.retire()
    assert len(futures) == 1
    assert (
        time.monotonic() - started < 30
    )  # the bug waits for wind_down, which holds out 60 s
    assert held.wait(30) and rig.control.retire() == []  # under way: not begun again
    release.set()
    wait(futures, timeout=60)
    assert (
        states_of(rig)[S1] == ("replaced", "approach_ended")
        and rig.control.retire() == []
    )


def answer(rig, agent_id: str, *, quiet: threading.Event | None = None) -> None:
    """Play the agent: call ``wound_down`` once the lab has registered its question."""
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and not (quiet and quiet.is_set()):
        if agent_id in rig.sessions.winding_down:
            call_wound_down(rig, agent_id)
            return
        time.sleep(0.01)


# ------------------------------------------------------------------------------------ 6: a wind-down and a restart

GRACE = LabManagerConfig(stop_grace_minutes=1, admission_min_free_gib=0)


class Killed:
    """A lab manager killed at one point: the thread that reaches it waits (until the test ends); a restart is a fresh :class:`Rig`.

    The killed objects share the lab's files with the restarted ones, as a killed process's would; nothing of the
    killed process's memory (``Sessions.winding_down``) reaches the new one.
    """

    def __init__(self, request, rig) -> None:
        self.reached, self.release, self.rig, self.thread = (
            threading.Event(),
            threading.Event(),
            rig,
            None,
        )
        request.addfinalizer(self.end)

    def at(self, owner, name: str, *, after: bool = False) -> None:
        real = getattr(owner, name)

        def gated(*args, **kwargs):
            if not after:
                self.hold()
            result = real(*args, **kwargs)
            if after:
                self.hold()
            return result

        setattr(owner, name, gated)

    def hold(self) -> None:
        self.reached.set()
        self.release.wait(300)

    def run(self, call) -> None:
        def work():
            with contextlib.suppress(
                Exception
            ):  # what the released thread meets after the test is of no interest
                call()

        self.thread = threading.Thread(target=work)
        self.thread.start()

    def end(self) -> None:
        self.rig.sessions.stopping.set()
        self.release.set()
        if self.thread is not None:
            self.thread.join(60)


def restart(lab, request, finished=None):
    """The lab manager's cold start after a kill: a new ``Sessions`` and ``Control``, ``resume_all``, the interrupted wind-downs finished, one pass of ``retire``."""
    rig = make_control(lab, start=False, config=GRACE)
    rig.control.finished = lambda: finished or {}
    done = threading.Event()
    helper = threading.Thread(target=answer, args=(rig, S1), kwargs={"quiet": done})
    helper.start()
    request.addfinalizer(done.set)
    rig.sessions.resume_all(rig.sessions.load()[0])
    rig.control.finish_wind_downs()
    wait(rig.control.retire(), timeout=60)
    done.set()
    helper.join(30)
    return rig


def killed_rig(lab, request, monkeypatch, finished=None):
    monkeypatch.setattr(control_module, "WIND_DOWN_POLL_S", 0.02)
    rig = make_control(lab, POSTDOC, S1, config=GRACE)
    rig.control.finished = lambda: (
        finished or {}
    )  # the students that wrote a handoff note
    for student, note in (finished or {}).items():
        (rig.sessions.state / "agents" / student).mkdir(parents=True, exist_ok=True)
        (rig.sessions.state / "agents" / student / "handoff").write_text(note)
    return rig, Killed(request, rig)


def successor_starts(lab) -> int:
    return len(
        [
            c
            for c in lab.podman_calls()
            if c["argv"][0] == "run" and "test-lab--student1-g2" in c["argv"]
        ]
    )


REPLACE_POINTS = {  # where the lab manager is killed -> what is gated
    "before the wind-down is written": ("sessions", "wind_down_file", False),
    "after it is written, before the record": ("sessions", "_write", False),
    "after the record, before the question": ("control", "wind_down", False),
    "while the question waits": None,
    "after the answer, before the container ends": ("sessions", "end", False),
    "after the container ended, before the file is removed": ("sessions", "end", True),
    "before the agent is deregistered": ("api", "delete", False),
    "before the successor is made": ("sessions", "create", False),
    "before the successor gets its socket": ("control", "add_agent", False),
    "before the successor starts": ("sessions", "start", False),
}


@pytest.mark.parametrize("point", list(REPLACE_POINTS))
def test_a_replace_that_a_kill_interrupted_is_finished_once_by_the_cold_start(
    lab, request, monkeypatch, point
):
    """A kill between any two steps of a retirement (``Control.replace`` with a handoff note) leaves the student replaced,
    its successor started exactly once and pointed at the note, nothing pending: the pending wind-down is the file
    ``state/agents/<id>/wind_down`` and the record; the rest is ``retire``'s, which finds a half done replacement."""
    rig, killed = killed_rig(lab, request, monkeypatch, {S1: NOTE_PATH})
    where = REPLACE_POINTS[point]
    if where is not None:
        owner = {
            "sessions": rig.sessions,
            "control": rig.control,
            "api": rig.sessions.api,
        }[where[0]]
        if list(REPLACE_POINTS).index(point) >= 4:
            rig.control.wind_down = lambda agent, seconds: True  # the agent answered
        killed.at(owner, where[1], after=where[2])
    killed.run(lambda: rig.control.replace(S1, "approach_ended"))
    if where is not None:
        assert killed.reached.wait(30), point
    else:
        wait_for(
            lambda: any(r[1] == "/api/v1/messages" for r in rig.requests),
            "the question",
        )
    new = restart(lab, request, {S1: NOTE_PATH})
    assert states_of(new) == {POSTDOC: ("running", "lab_restart"), S1: ("replaced", "approach_ended"), "student1-g2": ("running", None)}  # fmt: skip
    assert successor_starts(lab) == 1 and not new.sessions.wind_down_file(S1).exists()
    assert f"test-lab--{S1}" not in lab.containers()
    prompt = lab.container("test-lab--student1-g2")["command"][-1]
    # A successor made but not started is started by ``resume_all`` with the ordinary prompt (the role file tells every student to read the note).
    assert prompt.endswith(f"{NOTE_PATH}, then call mcp__lab__lab_state and continue.") or (point in ("before the successor gets its socket", "before the successor starts") and prompt == FIRST_PROMPT)  # fmt: skip


STOP_POINTS = {  # point -> (gate, the student is stopped after the restart)
    "before the wind-down is written": (("sessions", "wind_down_file", False), False),
    "after it is written, before the record": (("sessions", "_write", False), False),
    "after the record, before the question": (("control", "wind_down", False), True),
    "while the question waits": (None, True),
    "after the answer, before the container ends": (("sessions", "end", False), True),
    "after the container ended, before the file is removed": (
        ("sessions", "end", True),
        True,
    ),
}


@pytest.mark.parametrize("point", list(STOP_POINTS))
def test_an_owner_stop_that_a_kill_interrupted_is_finished_by_the_cold_start_when_the_record_was_written(
    lab, request, monkeypatch, point
):
    """The owner's ``stop`` (wind-down, then stop): killed before its record is written nothing was begun, and the agent
    is resumed by ``resume_all`` as after any crash; killed later, the cold start asks again for the time that is left and
    ends the container once."""
    rig, killed = killed_rig(lab, request, monkeypatch)
    where, stopped = STOP_POINTS[point]
    if where is not None:
        if point.startswith("after the answer") or point.startswith(
            "after the container"
        ):
            rig.control.wind_down = lambda agent, seconds: True
        killed.at(
            {"sessions": rig.sessions, "control": rig.control}[where[0]],
            where[1],
            after=where[2],
        )
    killed.run(lambda: rig.control.command("stop", {"agent": S1}))
    if where is not None:
        assert killed.reached.wait(30), point
    else:
        wait_for(
            lambda: any(r[1] == "/api/v1/messages" for r in rig.requests),
            "the question",
        )
    new = restart(lab, request)
    record = new.sessions.read_record(S1)
    assert (record.state, record.stop_reason) == (("stopped", "owner_stop") if stopped else ("running", "lab_restart"))  # fmt: skip
    assert not new.sessions.wind_down_file(S1).exists()
    assert (f"test-lab--{S1}" in lab.containers()) is not stopped


# ------------------------------------------------------------------------------------ 7: code shape


def test_the_handoff_path_rule_is_one_function_and_the_limit_a_setting():
    assert (
        path_name(Handoff, "HO-P-001") == "P-001"
        and path_name(Approach, "A-001") == "A-001"
    )
    assert Communication().handoff_max_chars == 12000


# ------------------------------------------------------------------------------------ 8: gate 3 and shadows


def commit_files(fx, **files):  # noqa: F811
    """Commit ``files`` (path -> text) on the agent's branch."""
    for path, text in files.items():
        (fx.clone / path).parent.mkdir(parents=True, exist_ok=True)
        (fx.clone / path).write_text(text)
    git(fx.clone, "add", "-A")
    git(fx.clone, "commit", "-qm", "work")


def test_a_package_beside_a_protected_module_is_refused_and_nothing_is_published(fx):  # noqa: F811
    """``evaluate/__init__.py`` beside the protected ``evaluate.py`` passed gate 3 (site test, 15 Dec 2026): it cannot change
    a score (the scorer uses a pinned export of the lab's own clone) but the protected list should mean what it says."""
    commit_files(fx, **{"evaluate/__init__.py": "x = 1\n"})
    with pytest.raises(
        FetchRefused, match="would shadow a protected Python module"
    ) as caught:
        fx.fetch()
    assert caught.value.attack is False and "refs/heads/idea/1" not in refs(fx.mirror)


def test_a_module_beside_a_protected_package_is_refused_and_an_unprotected_package_is_not(
    fx,  # noqa: F811
):
    git(fx.lab, "checkout", "-q", "main")
    (fx.lab / "data").mkdir()
    (fx.lab / "data" / "__init__.py").write_text("")  # protected by the glob data/*
    git(fx.lab, "add", "-A")
    git(fx.lab, "commit", "-qm", "protected package")
    git(fx.clone, "pull", "-q", "--ff-only", str(fx.lab), "main")
    commit_files(fx, **{"data.py": "x = 1\n"})
    with pytest.raises(FetchRefused, match="would shadow"):
        fx.fetch()
    git(fx.clone, "reset", "-q", "--hard", "HEAD~1")
    commit_files(fx, **{"model/__init__.py": "x = 1\n"})  # model.py is not protected
    assert fx.fetch() == git(fx.clone, "rev-parse", "HEAD")


@pytest.mark.parametrize(
    "path",
    [
        "evaluate.cpython-312-x86_64-linux-gnu.so",
        "evaluate.pyc",
        "evaluate/__init__.abi3.so",
        "__pycache__/evaluate.cpython-312.pyc",
        "src/__pycache__/x.pyc",
    ],
)
def test_a_compiled_file_that_python_would_import_first_is_refused(fx, path):  # noqa: F811
    """Python finds a compiled module before its source, and runs an unchecked-hash ``.pyc`` in ``__pycache__`` without
    reading the source (PEP 552): either would replace the protected ``evaluate.py``."""
    commit_files(fx, **{path: "not really compiled\n"})
    with pytest.raises(FetchRefused, match=r"would shadow|no branch may have"):
        fx.fetch()


def test_a_link_that_main_does_not_have_is_refused(fx):  # noqa: F811
    """Security scan: a link ``evaluate`` to a folder with an ``__init__.py`` is a package Python imports before the protected
    ``evaluate.py``, and a link has no suffix for the shadow check to see."""
    (fx.clone / "other").mkdir()
    (fx.clone / "other" / "__init__.py").write_text("x = 1\n")
    (fx.clone / "evaluate").symlink_to("other")
    git(fx.clone, "add", "-A")
    git(fx.clone, "commit", "-qm", "work")
    with pytest.raises(FetchRefused, match="symbolic link"):
        fx.fetch()


# ------------------------------------------------------------------------------------ 9: the fake scorer child


def test_the_fake_scorer_child_is_not_installed_for_a_test_marked_site(
    tmp_path, monkeypatch
):
    """``tests/conftest.py`` put the fake child in every test, site tests too, and ``test_candidates_site`` had to undo it
    (and every other patch) to reach the real scorer. A test marked ``site`` now runs with the real child."""
    monkeypatch.setattr(
        control_module.rread, "CHILD", ["the real child"]
    )  # what the inner tests find if nothing replaces it
    spec = importlib.util.spec_from_file_location(
        "round2_conftest", Path(__file__).parent / "conftest.py"
    )
    plugin = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(plugin)
    (tmp_path / "pytest.ini").write_text("[pytest]\nmarkers = site: x\n")
    (tmp_path / "test_inner.py").write_text(
        "import pytest\nfrom autoresearch import rread\n\n\n"
        "@pytest.mark.site\ndef test_site():\n    assert rread.CHILD == ['the real child']\n\n\n"
        "def test_other():\n    assert 'rread_child' in str(rread.CHILD)\n"
    )
    code = pytest.main(["-c", str(tmp_path / "pytest.ini"), "--rootdir", str(tmp_path), "-p", "no:cacheprovider", str(tmp_path / "test_inner.py")], plugins=[plugin])  # fmt: skip
    assert code == 0


# Item 2, the Stop gate's budget hold, is tested in ``test_sessions2.py`` (an answered ``more_budget`` request holds nothing).


# ------------------------------------------------------------------------------------ 7: a wind-down request reaches an idle agent


def runs_of(lab, agent: str) -> int:
    """How many times the agent's container was started."""
    return len([c for c in lab.podman_calls() if c["argv"][0] == "run" and f"test-lab--{agent}" in c["argv"]])  # fmt: skip


@pytest.fixture
def winding(lab, quick, monkeypatch):  # noqa: F811
    """A running student whose fake Claude has started, under a control that polls for the answer quickly (``quick``: idle at once)."""
    monkeypatch.setattr(control_module, "WIND_DOWN_POLL_S", 0.02)
    rig = make_control(lab, S1, config=GRACE)
    wait_for(lambda: (lab.scratch / "agents" / S1 / "home" / "claude_run.json").exists(), "the fake claude")  # fmt: skip
    return rig


def test_an_idle_agent_is_nudged_once_with_the_wind_down_text_and_its_answer_ends_it(
    lab, winding
):
    """The nudge is exempt from the minimum interval (one was made just now) and is not one of the count without progress."""
    rig, before = winding, runs_of(lab, S1)
    idle(rig, S1)
    rig.sessions.nudged[S1] = time.time()

    def play_agent() -> None:  # answers once the nudge has restarted it
        wait_for(lambda: runs_of(lab, S1) == before + 1, "the nudge")
        call_wound_down(rig, S1)

    helper = threading.Thread(target=play_agent)
    helper.start()
    assert rig.control.command("stop", {"agent": S1})["ok"]
    helper.join(30)
    (message,) = [r[2]["text"] for r in rig.requests if r[1] == "/api/v1/messages"]
    started = [c["argv"] for c in lab.podman_calls() if c["argv"][0] == "run" and f"test-lab--{S1}" in c["argv"]]  # fmt: skip
    assert runs_of(lab, S1) == before + 1 and started[-1][-1] == message and "call the lab tool wound_down" in message  # fmt: skip
    record = rig.sessions.read_record(S1)
    assert (record.state, record.stop_reason, record.stopped_mid_turn) == ("stopped", "owner_stop", False)  # fmt: skip
    assert not rig.sessions.wind_down_file(S1).exists() and not (rig.sessions.state / "agents" / S1 / "nudges").exists()  # fmt: skip
    assert lab.containers() == []


def test_a_working_agent_is_not_nudged_for_a_wind_down(lab, winding):
    rig, before = (
        winding,
        runs_of(lab, S1),
    )  # no Stop hook has allowed a stop: it is in a turn
    helper = threading.Thread(target=answer, args=(rig, S1))
    helper.start()
    assert rig.control.command("stop", {"agent": S1})["ok"]
    helper.join(30)
    assert runs_of(lab, S1) == before and rig.sessions.read_record(S1).stopped_mid_turn is False  # fmt: skip


@pytest.mark.parametrize("how", ["paused", "stopped", "not winding down"])
def test_a_wind_down_never_nudges_an_agent_that_is_paused_stopped_or_not_being_stopped(
    lab, winding, how
):
    rig, before = winding, runs_of(lab, S1)
    if how == "paused":
        rig.control.command("pause", {"agent": S1})
    elif how == "stopped":
        rig.sessions.stop(S1, reason="owner_stop")
    idle(rig, S1)
    assert rig.control.wind_down(S1, 0.2) is False
    assert runs_of(lab, S1) == before and rig.sessions.read_record(S1).state == {"paused": "paused", "stopped": "stopped", "not winding down": "running"}[how]  # fmt: skip


def test_a_restart_of_serve_in_the_middle_of_a_wind_down_does_not_nudge_again(
    lab,
    request,
    monkeypatch,
    quick,  # noqa: F811
):
    """The nudge is written into the ``wind_down`` file; the restarted lab, which sees the agent idle again, only waits for the rest of the grace."""
    rig, killed = killed_rig(lab, request, monkeypatch)
    wait_for(lambda: (lab.scratch / "agents" / S1 / "home" / "claude_run.json").exists(), "the fake claude")  # fmt: skip
    before = runs_of(lab, S1)
    idle(rig, S1)
    killed.run(lambda: rig.control.command("stop", {"agent": S1}))
    wait_for(lambda: runs_of(lab, S1) == before + 1, "the nudge")
    assert "nudged" in rig.sessions.wind_down_file(S1).read_text()
    new = make_control(lab, start=False, config=GRACE)
    new.sessions.resume_all(new.sessions.load()[0])
    idle(new, S1)
    helper = threading.Thread(target=answer, args=(new, S1))
    helper.start()
    assert new.control.finish_wind_downs() == [S1]
    helper.join(30)
    assert runs_of(lab, S1) == before + 1 and new.sessions.read_record(S1).state == "stopped"  # fmt: skip
    assert not new.sessions.wind_down_file(S1).exists()
