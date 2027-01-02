"""The owner's commands, the usage rule and the watchdog (WP9c; spec Sections 2.3, 7 and 9, proofs S8 and S13).

Everything here runs against the fakes of ``tests/fakes`` (tmux, podman-hpc, claude and the
the_lab.api server) with a clock the test advances, so no test sleeps for a rule's interval.
Waits poll a condition with a deadline. The lab's own usage reading is faked unless a test
is about ``sdk_usage_reading`` itself, which runs the fake ``claude``; what the real
``claude -p /usage`` prints is UNVERIFIED (proof S13 waits on Q-SEC-1).
"""

import asyncio
import calendar
import itertools
import json
import os
import re
import signal
import socket
import threading
import time
from types import SimpleNamespace

import autoresearch.control as control_module
import httpx
import pytest
from autoresearch import rread
from autoresearch.control import (
    CRASH_LOOP,
    PauseRecord,
    Reading,
    progress_times,
    queue_held,
    read_pause,
    read_usage_files,
    sdk_usage_reading,
    serve_control,
)
from autoresearch.durable import JsonlLog
from autoresearch.lab_tools import make_handler
from autoresearch.lab_view import LabView
from autoresearch.records import RunRecord, append_decision, write_record
from autoresearch.sessions import (
    LabManagerConfig,
    SessionStartError,
    admission_order,
)

from helpers import make_agent, make_control, wait_for
from test_sessions2 import SCRIPTED

POSTDOC, S1, S2 = "postdoc", "student1-g1", "student2-g1"
HOUR = 3600.0


def epoch(text):
    """Seconds since the epoch of a ``YYYY-MM-DDTHH:MM:SSZ`` time."""
    return calendar.timegm(time.strptime(text, "%Y-%m-%dT%H:%M:%SZ"))


def state_of(rig, agent_id):
    return rig.sessions.read_record(agent_id)


def states(rig):
    return {a: (r.state, r.stop_reason) for a, r in rig.sessions.load()[0].items()}


@pytest.fixture(autouse=True)
def fast_waits(monkeypatch):
    """The wind-down polls often and the reader child gets seconds, not 30."""
    monkeypatch.setattr(control_module, "WIND_DOWN_POLL_S", 0.02)
    monkeypatch.setattr(rread, "READ_TIMEOUT_S", 20.0)
    monkeypatch.setattr(control_module, "_stuck_reader", None)


@pytest.fixture
def two(lab):
    """A running postdoc and student, and the control over them."""
    return make_control(lab, POSTDOC, S1)


# ---------------------------------------------------------------------- the command shape


@pytest.mark.parametrize(
    ("name", "args", "reason"),
    [
        ("dance", {}, "no command 'dance'"),
        ("pause", {"colour": 1}, "takes no argument 'colour'"),
        ("resume", {"hold_queue": True}, "takes no argument 'hold_queue'"),
        ("status", {"agent": POSTDOC}, "takes no argument"),
        ("pause", {"agent": 7}, "agent must be a string"),
        ("pause", {"hold_queue": "yes"}, "hold_queue true or false"),
        ("replace", {}, "replace needs an agent"),
        ("away", {"state": "on"}, "Phase 3"),
        ("pause", {"agent": "student9-g1"}, "bad agent id"),
        ("pause", {"agent": "../postdoc"}, "bad agent id"),
        ("pause", {"agent": "student3-g1"}, "no agent 'student3-g1'"),
        ("stop", {"agent": "student3-g1"}, "no agent 'student3-g1'"),
        ("resume", {"agent": "student3-g1"}, "no agent 'student3-g1'"),
        ("pause", {"agent": S1, "hold_queue": True}, "whole lab"),
    ],
)
def test_every_refusal_is_ok_false_with_its_reason_and_changes_nothing(
    two, name, args, reason
):
    before = states(two)
    answer = two.control.command(name, args)
    assert (
        set(answer) == {"ok", "reason"}
        and answer["ok"] is False
        and reason in answer["reason"]
    )
    assert states(two) == before and not (two.sessions.state / "pause.json").exists()


def test_a_command_that_works_answers_ok_true_with_a_reason(two):
    answer = two.control.command("status", {})
    assert set(answer) == {"ok", "reason"} and answer["ok"] is True
    assert answer["reason"].startswith("lab test-lab: not paused as a whole")
    assert (
        f"{POSTDOC}: running" in answer["reason"]
        and f"{S1}: running" in answer["reason"]
    )
    assert (
        "free memory" in answer["reason"]
        and "waiting to start: nobody" in answer["reason"]
    )


def test_status_names_the_console_command_only_when_a_console_runs(two):
    assert "ssh -L" not in two.control.status()
    (two.control.sockets / "console.sock").touch()
    assert (
        f"ssh -L 8765:{two.control.sockets}/console.sock {socket.gethostname()}"
        in two.control.status()
    )


PRIVATE_PATH = "/home/secret/private/methods/planted.yaml"  # a path and a file name that only the log and the owner's command line may hold


def validation_error():
    """A pydantic ``ValidationError`` (a ``ValueError``) that quotes its input, as one of a state file does."""
    with pytest.raises(ValueError, match="SECRET-CONTENT") as caught:
        PauseRecord.model_validate_json('{"SECRET-CONTENT": not json')
    return caught.value


@pytest.mark.parametrize(
    "error",
    [
        OSError(f"{PRIVATE_PATH}: denied"),
        RuntimeError(f"{PRIVATE_PATH} changed"),
        SessionStartError(f"{PRIVATE_PATH}: no container"),
        "validation",
        TypeError(f"a bug at {PRIVATE_PATH}"),
    ],
    ids=[
        "OSError",
        "RuntimeError",
        "SessionStartError",
        "ValidationError",
        "unexpected",
    ],
)
def test_an_error_that_is_not_a_sentence_is_answered_with_one_fixed_reason_and_the_text_goes_to_the_log_and_detail(two, monkeypatch, caplog, error):  # fmt: skip
    """D-286: the professor may be a stand-in agent; the answer names only the error type, ``detail`` (owner's command line) and the log hold the text."""
    error = validation_error() if error == "validation" else error

    def boom(*a, **k):
        raise error

    monkeypatch.setattr(two.control, "status", boom)
    answer = two.control.command("status", {})
    kind = type(error).__name__
    assert answer == {"ok": False, "reason": f"the command failed ({kind}); the lab manager's log has the error", "detail": f"{kind}: {error}"}  # fmt: skip
    assert "SECRET-CONTENT" not in answer["reason"] and "planted.yaml" not in answer["reason"]  # fmt: skip
    (logged,) = [r for r in caplog.records if "command status failed" in r.getMessage()]  # fmt: skip
    assert answer["detail"] in logged.getMessage()
    assert (logged.exc_info is not None) == isinstance(
        error, TypeError
    )  # a traceback only for the unexpected one


@pytest.mark.parametrize("error", [ValueError("a sentence of the lab"), KeyError("a key of the lab")])  # fmt: skip
def test_a_sentence_the_lab_wrote_is_the_reason_as_it_is_and_has_no_detail(two, monkeypatch, caplog, error):  # fmt: skip
    def boom(*a, **k):
        raise error

    monkeypatch.setattr(two.control, "status", boom)
    assert two.control.command("status", {}) == {"ok": False, "reason": error.args[0]}
    assert not [r for r in caplog.records if r.levelname != "DEBUG" and "command status" in r.getMessage()]  # fmt: skip


@pytest.mark.parametrize("error", [KeyError(), ValueError()])
def test_an_error_with_no_argument_is_no_sentence(two, monkeypatch, error):
    """``KeyError()`` has no ``args[0]`` to show; the second rule answers it."""

    def boom(*a, **k):
        raise error

    monkeypatch.setattr(two.control, "status", boom)
    kind = type(error).__name__
    assert two.control.command("status", {}) == {"ok": False, "reason": f"the command failed ({kind}); the lab manager's log has the error", "detail": f"{kind}: "}  # fmt: skip


def test_reload_is_the_function_serve_gave(two):
    assert two.control.command("reload", {}) == {"ok": True, "reason": "reloaded"}


def test_away_is_refused_as_phase_3(two):
    assert "Phase 3" in two.control.command("away", {})["reason"]


# ------------------------------------------------------------------------------- pause


def test_pause_suspends_every_running_agent_and_records_why(lab, two):
    answer = two.control.command("pause", {})
    assert answer == {"ok": True, "reason": "2 of 2 agents paused"}
    assert states(two) == {
        POSTDOC: ("paused", "owner_pause"),
        S1: ("paused", "owner_pause"),
    }
    assert not lab.containers() and not lab.tmux_sessions()
    assert state_of(two, S1).stopped_mid_turn is True
    pause = read_pause(two.sessions.state)
    assert (
        pause.cause == "command" and pause.hold_queue is False and pause.trigger is None
    )
    assert not queue_held(two.sessions.state)  # jobs go on
    (event,) = two.events("lab.paused")
    assert event["data"] == {"cause": "command"}


def test_pause_holds_the_queue_only_when_asked(two):
    two.control.command("pause", {"hold_queue": True})
    assert read_pause(two.sessions.state).hold_queue is True and queue_held(
        two.sessions.state
    )


def test_pause_of_one_agent_leaves_the_rest_and_writes_no_lab_pause(lab, two):
    assert two.control.pause(S1) == "1 of 1 agents paused"
    assert states(two) == {POSTDOC: ("running", None), S1: ("paused", "owner_pause")}
    assert lab.containers() == ["test-lab--postdoc"]
    assert read_pause(two.sessions.state) is None and not two.events("lab.paused")


def test_pause_of_an_agent_that_is_not_running_is_refused_and_a_second_pause_of_all_is_harmless(
    two,
):
    two.control.pause(S1)
    assert "nothing to do" in two.control.command("pause", {"agent": S1})["reason"]
    assert two.control.command("pause", {}) == {
        "ok": True,
        "reason": "1 of 1 agents paused",
    }  # the postdoc
    assert two.control.command("pause", {}) == {
        "ok": True,
        "reason": "0 of 0 agents paused",
    }


def test_the_owners_pause_replaces_the_reason_of_a_usage_pause(two):
    two.control.pause(
        reason="usage", trigger={"agent": S1, "window": "five_hour", "percent": 97.0}
    )
    assert read_pause(two.sessions.state).cause == "usage" and queue_held(
        two.sessions.state
    )
    two.control.command("pause", {})
    assert (
        states(two)[S1] == ("paused", "owner_pause")
        and read_pause(two.sessions.state).cause == "command"
    )
    assert not queue_held(two.sessions.state)


def test_the_lab_pause_is_written_before_any_agent_is_touched(two, monkeypatch):
    seen = []
    real = two.sessions.stop
    monkeypatch.setattr(
        two.sessions,
        "stop",
        lambda *a, **k: (seen.append(read_pause(two.sessions.state)), real(*a, **k))[1],
    )
    two.control.pause()
    assert seen and all(p is not None for p in seen)


def test_a_failing_agent_does_not_keep_the_others_running(lab, two, monkeypatch):
    real = two.sessions.stop

    def stop(agent_id, **kw):
        if agent_id == POSTDOC:
            raise OSError("podman is stuck")
        return real(agent_id, **kw)

    monkeypatch.setattr(two.sessions, "stop", stop)
    answer = two.control.command("pause", {})
    assert (
        answer["ok"] is False
        and "podman is stuck" not in answer["reason"]
        and "1 of 2 agents paused" in answer["detail"]
        and "podman is stuck" in answer["detail"]
    )  # the wrapped error is not a sentence (D-286): the owner's command line has the text in ``detail``
    assert states(two)[S1][0] == "paused" and states(two)[POSTDOC][0] == "running"
    assert (
        read_pause(two.sessions.state) is not None
    )  # the lab is paused; the owner is told which agent is not


def test_a_pause_drops_the_agents_waiting_to_start(two):
    two.control.pause()
    two.control.queue = [
        (two.clock.now + 999, S1),
        (two.clock.now + 999, "student2-g1"),
    ]
    two.control.pause(S1, reason="security")
    assert [a for _, a in two.control.queue] == ["student2-g1"]


# -------------------------------------------------------------------------------- stop


def call_wound_down(rig, agent_id):
    """The agent's call of the lab tool ``wound_down`` through the real handler, as the proxy makes it; returns the JSON body."""
    handler = make_handler(
        LabView(None, None, rig.sessions).tools(), phase=1, lock=asyncio.Lock()
    )
    return asyncio.run(
        handler(make_agent(agent_id), "POST", "/lab/v1/tools/wound_down", {})
    )[1]


def answer_wind_down(rig, agent_id, *, answer=True):
    """A thread that plays the agent: reads the wind-down message and calls the tool ``wound_down``; returns (thread, messages seen)."""
    seen = []

    def work():
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            for method, path, body in list(rig.requests):
                if (
                    method == "POST"
                    and path == "/api/v1/messages"
                    and "wound_down" in body.get("text", "")
                    and body["to"]
                    == f"agent:{state_of(rig, agent_id).lab_api_agent_id}"
                ):
                    seen.append(body)
                    if answer:
                        assert call_wound_down(rig, agent_id) == {
                            "ok": True,
                            "acknowledged": True,
                        }
                    return
            time.sleep(0.02)

    thread = threading.Thread(target=work)
    thread.start()
    return thread, seen


def test_stop_asks_each_agent_to_finish_and_an_agent_that_answers_is_not_mid_turn(
    lab, two, monkeypatch
):
    helper, seen = answer_wind_down(two, S1)
    answer = two.control.command("stop", {"agent": S1})
    helper.join(30)
    assert answer == {"ok": True, "reason": "1 of 1 agents stopped"}
    record = state_of(two, S1)
    assert (record.state, record.stop_reason, record.stopped_mid_turn) == (
        "stopped",
        "owner_stop",
        False,
    )
    (message,) = seen
    assert message["to"] == f"agent:{record.lab_api_agent_id}" and message[
        "text"
    ].startswith("[lab]")
    assert (
        "call the lab tool wound_down" in message["text"]
        and "minutes" in message["text"]
    )
    assert lab.containers() == ["test-lab--postdoc"]


@pytest.fixture
def lab_calls(two, monkeypatch):
    """``call(agent_id, method, path)``: the proxy's real handler (``wound_down`` and the ``post_tool`` hook, one lab lock, one event loop) over ``two``'s sessions, as ``serve`` wires it; ``call`` returns a future. The grace of a stop is 6 s."""
    monkeypatch.setattr(two.sessions.config, "stop_grace_minutes", 0.1)
    sub = SimpleNamespace(state_dir=two.sessions.state, events=two.control.events, runs={})  # fmt: skip
    view, lock, loop = LabView(sub, None, two.sessions), asyncio.Lock(), asyncio.new_event_loop()  # fmt: skip
    handler = make_handler(view.tools(), phase=1, lock=lock, hooks=view.routes(lock)[0])  # fmt: skip
    thread = threading.Thread(target=loop.run_forever)
    thread.start()
    yield lambda agent_id, method, path: asyncio.run_coroutine_threadsafe(handler(make_agent(agent_id), method, path, None), loop)  # fmt: skip
    loop.call_soon_threadsafe(loop.stop)
    thread.join()
    loop.close()


@pytest.mark.parametrize("command", ["stop", "replace"])
def test_an_agents_news_hook_does_not_wait_for_its_own_stop_so_its_answer_comes_in_time(
    two, lab_calls, command
):
    """Dress rehearsal, 15 Dec 2026: ``post_tool`` waited for ``Sessions.stop``'s per-agent lock while holding the lab lock, so every ``wound_down`` waited for the end of the stop."""
    answers = []

    def agent():  # a session's tick: the news hook, then the messages, then the answer
        while not answers:
            assert lab_calls(S1, "GET", "/lab/v1/hooks/post_tool").result(30)[0] == 200
            if any("wound_down" in body.get("text", "") for _, path, body in list(two.requests) if path == "/api/v1/messages"):  # fmt: skip
                answers.append(
                    lab_calls(S1, "POST", "/lab/v1/tools/wound_down").result(30)
                )
            time.sleep(0.02)

    helper = threading.Thread(target=agent)
    helper.start()
    started = time.monotonic()
    assert two.control.command(command, {"agent": S1})["ok"] is True
    helper.join(30)
    assert answers == [(200, {"ok": True, "acknowledged": True})]
    # The grace is 6 s: with the bug, wound_down waits for the end of the stop, which comes only when the grace runs out.
    # 3 s was too tight on a loaded CI runner (3.87 s on 24 Dec 2026).
    assert time.monotonic() - started < 5.0
    assert state_of(two, S1).stopped_mid_turn is False


def test_a_stop_in_its_wind_down_does_not_freeze_the_tools_of_the_other_agents(two, lab_calls, monkeypatch):  # fmt: skip
    """The first hook of a stopping agent held the lab lock, and every other agent's tool call queued behind it."""
    monkeypatch.setattr(
        two.sessions.config, "stop_grace_minutes", 5
    )  # a frozen hook then waits 300 s, far from the 30 s below
    stop = threading.Thread(target=two.control.command, args=("stop", {"agent": S1}))
    stop.start()
    wait_for(lambda: two.sessions.wind_down_file(S1).exists() and two.sessions.winding_down, "the wind-down to begin")  # fmt: skip
    hooks = [lab_calls(agent, "GET", "/lab/v1/hooks/post_tool") for agent in (S1, POSTDOC)]  # fmt: skip
    assert hooks[1].result(30)[0] == 200
    two.sessions.winding_down[S1].set()  # the agent answers: the stop ends
    stop.join(30)
    assert state_of(two, S1).stopped_mid_turn is False


def test_an_agent_that_does_not_answer_is_ended_after_the_grace_and_stays_mid_turn(
    lab, two
):
    started = time.monotonic()
    answer = two.control.command("stop", {})
    assert answer == {"ok": True, "reason": "2 of 2 agents stopped"}
    assert time.monotonic() - started >= 1.0  # stop_grace_minutes is 0.02: 1.2 s
    assert states(two) == {
        POSTDOC: ("stopped", "owner_stop"),
        S1: ("stopped", "owner_stop"),
    }
    assert state_of(two, S1).stopped_mid_turn is True and not lab.containers()
    assert read_pause(two.sessions.state).cause == "command" and not queue_held(
        two.sessions.state
    )
    assert [e["data"]["cause"] for e in two.events("lab.paused")] == ["command"]


def test_stop_winds_the_agents_down_in_parallel_so_it_takes_one_grace_not_one_per_agent(
    lab, monkeypatch
):
    rig = make_control(lab, POSTDOC, S1, S2)
    calls = []
    lock = threading.Lock()

    def wind_down(agent_id, seconds):
        with lock:
            calls.append((agent_id, time.monotonic()))
        deadline = time.monotonic() + 0.5
        while time.monotonic() < deadline:
            with lock:
                if len(calls) == 3:  # all three are being wound down at the same time
                    return True
            time.sleep(0.01)
        return False

    monkeypatch.setattr(rig.control, "wind_down", wind_down)
    assert rig.control.command("stop", {})["ok"] is True
    assert sorted(a for a, _ in calls) == [POSTDOC, S1, S2]
    assert all(r.stopped_mid_turn is False for r in rig.sessions.load()[0].values())


def test_stop_with_hold_queue_holds_the_queue(two):
    two.control.command("stop", {"hold_queue": True})
    assert queue_held(two.sessions.state) and read_pause(two.sessions.state).hold_queue


def test_stop_ends_a_paused_agent_for_good_and_refuses_one_already_stopped(two):
    two.control.pause(S1)
    assert two.control.command("stop", {"agent": S1})["ok"] is True
    assert states(two)[S1] == ("stopped", "owner_stop")
    assert "nothing to do" in two.control.command("stop", {"agent": S1})["reason"]


def test_a_refused_wind_down_message_ends_the_agent_at_once(lab, two, monkeypatch):
    real_post = two.sessions.api.post
    refuse = lambda url, **k: (  # noqa: E731  (only the message is refused; registering the lab manager must still work)
        httpx.Response(500, request=httpx.Request("POST", url))
        if url == "/api/v1/messages"
        else real_post(url, **k)
    )
    monkeypatch.setattr(two.sessions.api, "post", refuse)
    monkeypatch.setattr(
        two.sessions.config, "stop_grace_minutes", 5
    )  # so that "at once" is far from a wait for the grace, even on a loaded machine
    started = time.monotonic()
    assert two.control.command("stop", {"agent": S1})["ok"] is True
    assert (
        time.monotonic() - started < 30.0 and state_of(two, S1).stopped_mid_turn is True
    )


def test_a_call_of_the_tool_that_the_lab_did_not_ask_for_does_not_count_as_the_agents_answer(
    lab, two
):
    """The answer is bound to the stop that asked: a call made before it (the old file of an earlier stop, in the nonce days) ends nothing."""
    assert call_wound_down(two, S1) == {"ok": True, "acknowledged": False}
    started = time.monotonic()
    two.control.command("stop", {"agent": S1})
    assert (
        time.monotonic() - started >= 1.0 and state_of(two, S1).stopped_mid_turn is True
    )
    assert two.sessions.winding_down == {}  # nothing is left asked


def test_the_tool_is_offered_to_every_proxied_role_and_the_standin_is_not_asked(lab):
    rig = make_control(lab, start=False)
    assert rig.control.wind_down("standin", 5.0) is False and not [r for r in rig.requests if r[1] == "/api/v1/messages"]  # fmt: skip
    tool = next(
        t for t in LabView(None, None, rig.sessions).tools() if t.name == "wound_down"
    )
    assert tool.roles == {"student", "postdoc", "skeptic", "reviewer", "investigator"}


# ------------------------------------------------------------------------------ resume


def test_resume_starts_everything_paused_or_stopped_in_admission_order_and_ends_the_lab_pause(
    lab, two
):
    two.control.pause(hold_queue=True)
    calls_before = len(lab.podman_calls())
    answer = two.control.command("resume", {})
    assert answer == {"ok": True, "reason": f"started {POSTDOC}, {S1}"}
    assert states(two) == {
        POSTDOC: ("running", "owner_pause"),
        S1: ("running", "owner_pause"),
    }
    assert sorted(lab.containers()) == ["test-lab--postdoc", "test-lab--student1-g1"]
    assert read_pause(two.sessions.state) is None and not queue_held(two.sessions.state)
    runs = [
        c["argv"] for c in lab.podman_calls()[calls_before:] if c["argv"][0] == "run"
    ]
    assert [a[a.index("--name") + 1] for a in runs] == [
        "test-lab--postdoc",
        "test-lab--student1-g1",
    ]  # the postdoc first


def test_resume_keeps_the_admission_order_of_every_role(lab):
    ids = [
        "student2-g1",
        "investigator-IV-001",
        POSTDOC,
        "skeptic-RP-001",
        "reviewer-RV-001",
    ]
    rig = make_control(lab, *ids)
    rig.control.pause()
    calls_before = len(lab.podman_calls())
    rig.control.resume()
    runs = [
        c["argv"] for c in lab.podman_calls()[calls_before:] if c["argv"][0] == "run"
    ]
    assert [
        a[a.index("--name") + 1].removeprefix("test-lab--") for a in runs
    ] == admission_order(ids)
    assert admission_order(ids)[0] == POSTDOC


def test_resume_of_one_agent_starts_only_it_and_keeps_the_lab_pause(lab, two):
    two.control.pause()
    assert two.control.command("resume", {"agent": S1}) == {
        "ok": True,
        "reason": f"started {S1}",
    }
    assert states(two)[S1][0] == "running" and states(two)[POSTDOC][0] == "paused"
    assert read_pause(two.sessions.state) is not None


@pytest.mark.parametrize("reason", ["usage_dispute", "security"])
def test_resume_of_one_agent_clears_a_dispute_or_a_security_pause_of_it(two, reason):
    two.control.pause(S1, reason=reason)
    assert states(two)[S1] == ("paused", reason)
    assert two.control.command("resume", {"agent": S1})["ok"] is True
    assert states(two)[S1][0] == "running"


def test_resume_refuses_a_running_or_a_replaced_agent_and_never_restarts_a_running_one(
    lab, two
):
    pid = lab.container("test-lab--postdoc")["pid"]
    assert "is running" in two.control.command("resume", {"agent": POSTDOC})["reason"]
    assert two.control.command("resume", {})["reason"] == "started nobody"
    assert lab.container("test-lab--postdoc")["pid"] == pid
    two.control.pause(S1)
    two.sessions.replace(S1, cause="owner_replace")
    assert "was replaced" in two.control.command("resume", {"agent": S1})["reason"]


def test_resume_waits_in_the_queue_for_memory_and_the_next_cycle_starts_it(
    two, monkeypatch
):
    two.control.pause()
    monkeypatch.setattr("autoresearch.sessions.free_memory_gib", lambda: 0.0)
    two.sessions.config = two.sessions.config.model_copy(
        update={"admission_min_free_gib": 4}
    )
    answer = two.control.command("resume", {})
    assert answer == {
        "ok": True,
        "reason": f"started nobody; waiting for memory: {POSTDOC}, {S1}",
    }
    assert [a for _, a in two.control.queue] == [POSTDOC, S1]
    assert states(two)[POSTDOC][0] == "paused"
    monkeypatch.setattr("autoresearch.sessions.free_memory_gib", lambda: 10.0)
    assert two.control.drain() == ([POSTDOC, S1], [])
    assert not two.control.queue and states(two)[S1][0] == "running"


def test_an_agent_that_someone_else_started_is_dropped_from_the_queue_not_restarted(
    lab, two
):
    two.control.pause()
    two.control.queue = [(0.0, S1)]
    two.sessions.start(S1)
    pid = lab.container("test-lab--student1-g1")["pid"]
    assert (
        two.control.drain() == ([], [])
        and lab.container("test-lab--student1-g1")["pid"] == pid
    )


def test_a_start_that_fails_is_reported_once_and_not_tried_again(lab, two):
    two.control.pause()
    lab.control("fail_always", "Error: no such image")
    answer = two.control.command("resume", {"agent": S1})
    assert answer["ok"] is True and "started nobody" in answer["reason"]
    assert not two.control.queue
    (event,) = [e for e in two.events("agent.died") if e["subject"] == S1]
    assert (
        "could not be started" in event["summary"]
        and "no such image" in event["summary"]
    )


# ------------------------------------------------------------------------------ replace


def test_replace_makes_the_successor_gives_it_its_proxy_socket_and_starts_it(lab, two):
    old = state_of(two, S1).lab_api_agent_id
    answer = two.control.command("replace", {"agent": S1})
    assert answer == {
        "ok": True,
        "reason": "student1-g1 was replaced by student1-g2, which is running",
    }
    assert state_of(two, S1).state == "replaced"
    assert states(two)["student1-g2"][0] == "running" and sorted(lab.containers()) == ["test-lab--postdoc", "test-lab--student1-g2"]  # fmt: skip
    (agent,) = two.added  # the proxy was told before the successor started
    assert (agent.lab_id, agent.role, agent.api_id) == (
        "student1-g2",
        "student",
        state_of(two, "student1-g2").lab_api_agent_id,
    )
    assert (
        agent.token
        == (two.sessions.state / "agents" / "student1-g2" / "proxy_token")
        .read_text()
        .strip()
    )
    assert old not in lab.registry and agent.api_id in lab.registry


def test_the_proxy_learns_the_successor_before_it_starts(lab, two, monkeypatch):
    order = []
    monkeypatch.setattr(
        two.control, "add_agent", lambda agent: order.append("add_agent")
    )
    real = two.sessions.start
    monkeypatch.setattr(
        two.sessions,
        "start",
        lambda agent_id, prompt=None: (
            order.append(f"start {agent_id}"),
            real(agent_id, prompt),
        )[1],
    )
    two.control.replace(S1)
    assert order == ["add_agent", "start student1-g2"]


@pytest.mark.parametrize(
    "agent", [POSTDOC, "skeptic-RP-001", "reviewer-RV-001", "investigator-IV-001"]
)
def test_only_students_can_be_replaced(lab, agent):
    rig = make_control(lab, agent)
    answer = rig.control.command("replace", {"agent": agent})
    assert answer["ok"] is False and "only students" in answer["reason"]
    assert state_of(rig, agent).state == "running" and not rig.added


def test_the_replaced_record_keeps_the_cause_the_owners_command_gave_it(two):
    """D-281: the console says why a student was replaced, from ``stop_reason``; the owner's command is ``owner_replace``."""
    two.control.command("replace", {"agent": S1})
    assert states(two)[S1] == ("replaced", "owner_replace")


def test_a_student_cannot_be_replaced_twice(two):
    two.control.replace(S1)
    answer = two.control.command("replace", {"agent": S1})
    assert answer["ok"] is False and "already replaced" in answer["reason"]
    assert len(two.added) == 1


def unreadable_record(two, how):
    """Make one of the four ways a session record fails to read; return the command that meets it. The corrupt file holds ``SECRET-CONTENT``, which a parse error may quote."""
    folder = lambda agent: two.sessions.state / "agents" / agent  # noqa: E731
    if how == "no file yet":
        folder(S2).mkdir(parents=True)
    if how in ("a corrupt successor", "the record itself"):
        target = (
            S1 if how == "the record itself" else "student1-g2"
        )  # a successor is not the student's own record
        folder(target).mkdir(parents=True, exist_ok=True)
        (folder(target) / "resume.json").write_text('{"SECRET-CONTENT": not json')
    return "replace", {"agent": S2 if how in ("no folder", "no file yet") else S1}


@pytest.mark.parametrize(
    "how", ["no folder", "no file yet", "a corrupt successor", "the record itself"]
)
def test_replace_of_an_agent_without_a_readable_record_says_no_agent_and_one_that_needs_an_unreadable_record_gets_one_fixed_sentence(two, caplog, how):  # fmt: skip
    """D-285: ``ResumeRecordError`` is ``"<path>: <error>"`` and the error may quote the file; the answer's ``reason`` holds neither (D-286: the one sentence of every error that is not a sentence).

    An agent that is not among the readable records (no folder, no ``resume.json`` yet, its own record corrupt) is refused as ``pause``
    and ``stop`` refuse it, before any record is read, with no warning. Only a record that exists and is needed (the successor's) gives the fixed sentence.
    """
    name, args = unreadable_record(two, how)
    answer = two.control.command(name, args)
    warnings = [r for r in caplog.records if r.levelname == "WARNING" and f"command {name}" in r.getMessage()]  # fmt: skip
    if how == "a corrupt successor":
        assert answer["ok"] is False and answer["reason"] == "the command failed (ResumeRecordError); the lab manager's log has the error"  # fmt: skip
        assert "SECRET-CONTENT" not in answer["reason"] and "resume.json" not in answer["reason"]  # fmt: skip
        assert (
            len(warnings) == 1 and "resume.json" in warnings[0].getMessage()
        )  # the path is in the log, once, and in ``detail``
        assert answer["detail"].startswith("ResumeRecordError: ") and "resume.json" in answer["detail"]  # fmt: skip
    else:
        assert answer == {"ok": False, "reason": f"no agent {args['agent']!r}"} and not warnings  # fmt: skip


def test_a_replace_whose_start_fails_with_a_path_in_its_error_is_answered_without_the_path(two, monkeypatch, caplog):  # fmt: skip
    """D-286: the check of the private token file is a ``ValueError`` that names the file; ``command`` shows a ``ValueError`` as it is, so ``replace`` makes it an error that it does not show."""

    def refuse(agent, **kwargs):
        raise ValueError(f"{PRIVATE_PATH} is not private")

    monkeypatch.setattr(two.sessions, "start", refuse)
    answer = two.control.command("replace", {"agent": S1})
    assert answer["ok"] is False and PRIVATE_PATH not in answer["reason"] and answer["reason"] == "the command failed (RuntimeError); the lab manager's log has the error"  # fmt: skip
    assert answer["detail"] == f"RuntimeError: student1-g2 could not be started: {PRIVATE_PATH} is not private"  # fmt: skip


@pytest.mark.parametrize("how", ["not a record", pytest.param("an error of the file system", marks=pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file of mode 0"))])  # fmt: skip
def test_the_owners_resume_of_one_agent_while_the_pause_file_cannot_be_read_says_nothing_of_the_file(two, how):  # fmt: skip
    """D-286: an unreadable ``state/pause.json`` is a pause (:meth:`Control.held_by_pause`), so the agent stays queued and held; the answer holds no path and no quoted input."""
    two.control.pause(S1)
    pause_file = two.sessions.state / "pause.json"
    pause_file.write_text('{"SECRET-CONTENT": not json')
    if how != "not a record":
        pause_file.chmod(
            0o000
        )  # a real read error of a file (PermissionError), not a folder, so that the lab-wide resume can remove it
    try:
        answer = two.control.command("resume", {"agent": S1})
        assert answer["ok"] is True and "SECRET-CONTENT" not in json.dumps(answer) and str(two.sessions.state) not in json.dumps(answer)  # fmt: skip
        assert answer["reason"] == "started nobody; held: state/pause.json cannot be read; the lab-wide resume removes it"  # fmt: skip
        assert states(two)[S1][0] == "paused" and [a for _, a in two.control.queue] == [S1]  # fmt: skip
        assert (
            len(two.events("lab.io_stalled")) == 1
        )  # the owner is told once, by the rule that holds the start
        assert (
            two.control.command("resume", {})["ok"] is True and not pause_file.exists()
        )  # as the answer says
    finally:
        if pause_file.exists():
            pause_file.chmod(0o644)  # so that pytest can clean up


def test_a_successor_that_waits_for_memory_is_queued(lab, two, monkeypatch):
    monkeypatch.setattr("autoresearch.sessions.free_memory_gib", lambda: 0.0)
    two.sessions.config = two.sessions.config.model_copy(
        update={"admission_min_free_gib": 4}
    )
    answer = two.control.command("replace", {"agent": S1})
    assert answer["ok"] is True and "student1-g2 waits for memory" in answer["reason"]
    assert [a for _, a in two.control.queue] == ["student1-g2"] and len(two.added) == 1
    monkeypatch.setattr("autoresearch.sessions.free_memory_gib", lambda: 10.0)
    two.control.drain()
    assert states(two)["student1-g2"][0] == "running"


def test_a_proxy_that_cannot_add_the_socket_leaves_a_successor_that_the_cold_start_starts(
    lab, two, monkeypatch
):
    def refuse(agent):
        raise RuntimeError("the proxy runs no agent socket")

    monkeypatch.setattr(two.control, "add_agent", refuse)
    answer = two.control.command("replace", {"agent": S1})
    assert answer["ok"] is False and "no agent socket" not in answer["reason"] and "no agent socket" in answer["detail"]  # fmt: skip
    assert (
        states(two)["student1-g2"] == ("stopped", "created")
        and state_of(two, S1).state == "replaced"
    )
    (event,) = two.events("agent.died")
    assert event["subject"] == "student1-g2" and "run replace student1-g1 again" in event["summary"]  # fmt: skip
    # resume_all of the next cold start starts "created" agents
    assert (
        two.sessions.resume_all(two.sessions.load()[0]) == {}
        and states(two)["student1-g2"][0] == "running"
    )


@pytest.mark.parametrize("command", ["pause", "stop"])
def test_a_replace_during_a_lab_wide_pause_or_stop_queues_the_successor_until_the_lab_resumes(lab, two, command):  # fmt: skip
    getattr(two.control, command)()
    assert two.control.replace(S1).endswith(
        "waits until the lab is resumed or you are back"
    )
    assert [a for _, a in two.control.queue] == ["student1-g2"] and not lab.containers()
    two.control.drain()  # the cycle's drain, with the pause still in force
    assert states(two)["student1-g2"] == ("stopped", "created") and not lab.containers()
    two.control.resume()
    assert states(two)["student1-g2"][0] == "running" and "test-lab--student1-g2" in lab.containers()  # fmt: skip


def test_a_replace_that_finishes_while_the_lab_wide_stop_winds_the_student_down_leaves_no_agent_running(lab, two, monkeypatch):  # fmt: skip
    """The sighting of 29 Dec 2026: the replace was waiting for the student's lock, held by the stop's wind-down."""
    replacer = threading.Thread(target=two.control.replace, args=(S1,))

    def wind_down(
        agent_id, seconds
    ):  # the student answers; its replace goes on as soon as the stop lets go of it
        if agent_id == S1:
            replacer.start()
        return True

    monkeypatch.setattr(two.control, "wind_down", wind_down)
    two.control.stop()
    replacer.join(60)
    assert not replacer.is_alive() and not lab.containers() and not lab.tmux_sessions()
    assert states(two)["student1-g2"] == ("stopped", "created") and read_pause(two.sessions.state) is not None  # fmt: skip
    two.control.resume()
    assert states(two)["student1-g2"][0] == "running"


def test_the_cold_start_does_not_start_an_agent_that_a_lab_wide_stop_stopped_after_it_read_the_records(lab, two):  # fmt: skip
    """The second sighting: the stop came while ``resume_all`` was starting the agents it had read as running."""
    records = two.sessions.load()[0]
    two.control.stop()
    assert two.sessions.resume_all(records) == {} and not lab.containers()
    assert {s for s, _ in states(two).values()} == {"stopped"}


def start_then_pause_the_lab(rig, monkeypatch):
    """Make a lab-wide pause land just after each start, as a ``stop`` does while an agent is still starting; return the agents started."""
    real, started = rig.sessions.start, []

    def start(agent_id, *args, **kwargs):
        record = real(agent_id, *args, **kwargs)
        started.append(agent_id)
        (rig.sessions.state / "pause.json").write_text(PauseRecord(cause="command", since="2026-12-29T00:00:00Z", hold_queue=False, reason="owner_stop").model_dump_json())  # fmt: skip
        return record

    monkeypatch.setattr(rig.sessions, "start", start)
    return started


def test_the_cold_start_reads_the_pause_record_again_before_each_start(
    lab, two, monkeypatch
):
    """Review of the stop-race commit: the lab-wide stop may land after the first agent started and before the second."""
    started = start_then_pause_the_lab(two, monkeypatch)
    assert two.sessions.resume_all(two.sessions.load()[0]) == {} and started == [
        POSTDOC
    ]


def test_a_lab_wide_stop_that_lands_while_a_successor_starts_ends_it_and_queues_it(
    lab, two, monkeypatch
):
    started = start_then_pause_the_lab(two, monkeypatch)
    assert "waits until the lab is resumed" in two.control.replace(S1)
    assert started == ["student1-g2"] and states(two)["student1-g2"] == (
        "stopped",
        "owner_stop",
    )
    assert [a for _, a in two.control.queue] == ["student1-g2"] and "test-lab--student1-g2" not in lab.containers()  # fmt: skip
    monkeypatch.undo()
    two.control.resume()
    assert states(two)["student1-g2"][0] == "running"


def test_a_queued_agent_whose_start_meets_a_lab_wide_stop_is_ended_and_stays_queued(
    lab, two, monkeypatch
):
    two.control.pause(S1)
    two.control.queue.append((two.clock(), S1))
    start_then_pause_the_lab(two, monkeypatch)
    assert two.control.drain() == ([], []) and states(two)[S1] == (
        "stopped",
        "owner_stop",
    )
    assert [a for _, a in two.control.queue] == [S1]


def test_the_lab_wide_stop_reads_the_records_after_it_wrote_the_pause_record(
    lab, two, monkeypatch
):
    """A start that began before the file was written is then in the records, or ends itself (``stop_if_paused``)."""
    seen, real = [], two.sessions.load
    monkeypatch.setattr(two.sessions, "load", lambda: (seen.append((two.sessions.state / "pause.json").exists()), real())[1])  # fmt: skip
    two.control.stop()
    assert seen[0] is True


def test_the_watchdog_ends_an_agent_that_runs_through_a_lab_wide_pause_and_leaves_the_one_the_owner_resumed(
    lab, two
):
    """Review of the stop-race fixes: a cold start that began before the stop, or a crash in the middle of it, leaves running agents under ``pause.json``."""
    two.control.pause()
    two.control.resume(S1)  # the owner brings this one back by name
    two.sessions.start(POSTDOC)  # a start the pause did not see
    assert {a: r[0] for a, r in states(two).items()} == {
        POSTDOC: "running",
        S1: "running",
    }
    two.control.watchdog_cycle()
    assert states(two) == {
        POSTDOC: ("paused", "owner_pause"),
        S1: ("running", "owner_pause"),
    }  # S1 keeps the old reason
    assert lab.containers() == ["test-lab--student1-g1"]


def test_the_watchdog_does_not_overwrite_a_pause_of_one_agent_that_landed_after_it_read_the_records(
    lab, two, monkeypatch
):
    """Review of the watchdog's gate: ``stop_if_paused`` reads the record under the agent's lock."""
    (two.sessions.state / "pause.json").write_text(PauseRecord(cause="command", since="2026-12-29T00:00:00Z", hold_queue=False, reason="owner_stop").model_dump_json())  # fmt: skip
    stale = two.sessions.load()
    two.sessions.stop(
        S1, reason="security", state="paused"
    )  # the security monitor, after the load
    monkeypatch.setattr(two.sessions, "load", lambda: stale)
    two.control.watchdog_cycle()
    monkeypatch.undo()  # ``states`` reads the records
    assert states(two) == {
        POSTDOC: ("stopped", "owner_stop"),
        S1: ("paused", "security"),
    }


def test_the_owners_resume_of_one_agent_is_kept_in_the_pause_record_until_that_agent_or_the_lab_is_paused_again(
    lab, two
):
    """Second review of the stop-race commits: the exemption is in ``state/pause.json``, so a restart keeps it and a later pause of the agent ends it."""
    two.control.pause()
    two.control.resume(S1)
    assert read_pause(two.sessions.state).resumed == [S1]
    two.control.pause(S1)  # a later pause of this one agent is a new one
    assert read_pause(two.sessions.state).resumed == [] and two.control.held_by_pause(S1)  # fmt: skip
    two.control.resume(S1)
    two.control.stop()  # a lab-wide stop writes a new record: no exemption of the earlier pause
    assert read_pause(two.sessions.state).resumed == [] and two.control.held_by_pause(S1)  # fmt: skip


def test_a_pause_file_that_cannot_be_read_holds_every_start_with_one_report_and_does_not_stop_a_security_pause(
    lab, two, caplog
):
    """Third review, low c: nothing starts, the owner hears once (not one death per agent and cycle), running agents run on, the cold start logs one line."""
    (two.sessions.state / "pause.json").write_text("{")
    two.control.pause(
        POSTDOC, reason="security"
    )  # a pause of one agent does not read the file's exemptions
    assert states(two)[POSTDOC] == ("paused", "security")
    two.control.pause(S1)
    two.control.queue.append((two.clock(), S1))
    for _ in range(3):
        assert two.control.drain() == ([], []) and two.control.held_by_pause(S1)  # fmt: skip
        two.control.watchdog_cycle()
    assert len(two.control.queue) == 1 and not two.control._start_failed
    assert [e["data"] for e in two.events("lab.io_stalled")] == [{"source": "pause"}] and not two.events("agent.died")  # fmt: skip
    assert "resume" in two.events("lab.io_stalled")[0]["summary"]  # fmt: skip
    assert two.sessions.resume_all(two.sessions.load()[0]) == {} and "cannot be read" in caplog.text  # fmt: skip
    two.control.resume()  # removes the file
    assert not (two.sessions.state / "pause.json").exists() and states(two)[S1][0] == "running"  # fmt: skip
    assert not two.control.held_by_pause(S1) and not two.control._pause_unreadable


@pytest.mark.parametrize("how", ["not a record", "an error of the file system"])
def test_an_agent_whose_session_died_is_not_started_again_while_the_pause_file_cannot_be_read(lab, two, caplog, how):  # fmt: skip
    """Fourth review, high: the watchdog took "could not end it" for "not paused" and revived the agent; and the rules that read the record failed at every pass."""
    two.sessions.end(S1)  # its session died; the record still says running
    assert states(two)[S1][0] == "running" and not two.sessions.is_running(S1)
    if how == "not a record":
        (two.sessions.state / "pause.json").write_text("{")
    else:  # any OSError but "no such file" reads as unreadable too (here: it is a folder)
        (two.sessions.state / "pause.json").mkdir()
    two.control.watchdog_cycle()
    assert not two.sessions.is_running(S1) and not two.events("agent.died")
    assert two.sessions.is_running(POSTDOC)  # an agent that runs keeps running
    caplog.clear()
    two.control.cycle()
    two.control.cycle()
    assert "failed" not in caplog.text and "Traceback" not in caplog.text, caplog.text
    assert len(two.events("lab.io_stalled")) == 1 and not two.sessions.is_running(S1)


def test_an_agent_that_runs_is_still_watched_while_the_pause_file_cannot_be_read(lab, two, monkeypatch, caplog):  # fmt: skip
    """Fifth review, medium: the watchdog skips only the restart, not the report of refused calls; low: the cycle's own check of the record is guarded."""
    monkeypatch.setattr(two.sessions, "refusals", lambda agent, session, now: [(now - 1, "submit_trial")] if agent == POSTDOC else [])  # fmt: skip
    (two.sessions.state / "pause.json").write_text("{")
    two.control.watchdog_cycle()
    assert two.sessions.is_running(POSTDOC) and len(two.events("agent.tool_refused")) == 1  # fmt: skip
    assert "usage and stall rules are off" in two.events("lab.io_stalled")[0]["summary"]
    two.control._pause_unreadable = (
        False  # the owner is to be told again, and the journal refuses the write
    )
    monkeypatch.setattr(control_module, "emit", lambda *a, **k: (_ for _ in ()).throw(OSError("journal")))  # fmt: skip
    two.control.cycle()  # does not raise
    assert "reading the pause record failed" in caplog.text


def test_the_cold_start_starts_the_agent_the_owner_resumed_during_a_pause(lab, two):
    """Third review, medium a: ``start_in_order`` and ``Control.held_by_pause`` share one rule (``records.pause_holds``), so the resumed agent is not left for the watchdog to revive as a death."""
    two.control.pause()
    two.control.resume(S1)
    two.sessions.end(
        S1
    )  # serve and its sessions went down (a new host); the record still says running
    again = restarted(two)
    assert two.sessions.resume_all(two.sessions.load()[0]) == {}
    assert two.sessions.is_running(S1) and states(two)[POSTDOC] == ("paused", "owner_pause")  # fmt: skip
    again.watchdog_cycle()
    assert two.sessions.is_running(S1) and not two.events("agent.died")


def test_a_usage_pause_does_not_replace_an_owners_stop_that_came_while_the_usage_files_were_read(
    lab, monkeypatch
):
    """Third review, medium b: ``usage_cycle`` checks that no pause is in force before it reads the files; ``_stop_agents`` checks again under the lock."""
    rig = make_control(lab, POSTDOC, S1)
    rig.write_usage(S1, 97, 5)
    real = control_module.read_usage_files

    def read_while_the_owner_stops(homes):
        assert rig.control.command("stop", {"hold_queue": True})["ok"]
        return real(homes)

    monkeypatch.setattr(control_module, "read_usage_files", read_while_the_owner_stops)
    rig.control.usage_cycle()
    pause = read_pause(rig.sessions.state)
    assert (pause.cause, pause.hold_queue, pause.ends_as) == ("command", True, ("stopped", "owner_stop"))  # fmt: skip
    assert "paused already" in rig.control.pause(reason="stalled") and read_pause(rig.sessions.state) == pause  # fmt: skip
    assert not rig.events("lab.paused")[1:]  # only the owner's stop announced a pause


def test_replace_has_no_note_of_its_own_the_pointer_comes_from_the_handoff_marker_only(
    lab, two
):
    """Third review, medium c: ``Sessions.start`` is the one place that builds the first message of a successor."""
    with pytest.raises(TypeError):
        two.control.replace(S1, note="problems/P-001/handoff.md")
    (two.sessions.state / "agents" / S1 / "handoff").write_text("problems/P-001/handoff.md")  # fmt: skip
    two.control.finished = lambda: {
        S1: "problems/P-009/other.md"
    }  # not read by ``replace``
    two.control.replace(S1)
    assert "P-001/handoff.md" in lab.container("test-lab--student1-g2")["command"][-1]


def test_a_successor_whose_first_start_failed_is_pointed_at_the_note_when_it_is_retried(
    lab, two
):
    """Third review, low a: a record ``start_failed`` is not ``created`` but its conversation has not begun; the pointer goes by "no transcript yet"."""
    two.control.pause()
    (two.sessions.state / "agents" / S1 / "handoff").write_text("problems/P-001/handoff.md")  # fmt: skip
    two.control.replace(S1)
    (two.sessions.state / "pause.json").unlink()
    lab.control("fail_next", "3")
    with pytest.raises(SessionStartError):
        two.sessions.start("student1-g2")
    assert states(two)["student1-g2"] == ("stopped", "start_failed")
    two.sessions.start("student1-g2")
    assert "P-001/handoff.md" in lab.container("test-lab--student1-g2")["command"][-1]


def test_a_stop_is_not_done_while_the_session_of_the_agent_still_runs(lab, two):
    """Third review, low e: ``Sessions.stop`` writes the record before it ends the session; a record that says so with a session still running is no stop."""
    two.sessions.stop(S1, reason="owner_stop", state="stopped")
    two.sessions.start(
        S1, keep_record=True
    )  # the record says stopped; the session runs
    with pytest.raises(ValueError, match="stopped"):
        two.control._stop_one(S1, "paused", reason="owner_stop", state="stopped", wind_down=None)  # fmt: skip
    two.sessions.end(S1)
    two.control._stop_one(S1, "paused", reason="owner_stop", state="stopped", wind_down=None)  # done: nothing to do  # fmt: skip


def restarted(rig):
    """A new ``Control`` over the same state folder, as ``serve`` after a restart or a crash: nothing of the old one's memory is kept."""
    from autoresearch.control import Control, UsageConfig

    return Control(rig.sessions, JsonlLog(rig.sessions.state / "events.jsonl"), UsageConfig(), rig.added.append, lambda by: "reloaded", lambda: {}, rig.control.sockets, rig.clock)  # fmt: skip


@pytest.mark.parametrize(
    ("command", "ends"),
    [
        (lambda c: c.pause(), ("paused", "owner_pause")),
        (lambda c: c.stop(), ("stopped", "owner_stop")),
        (lambda c: c.pause(reason="usage"), ("paused", "usage")),
        (lambda c: c.pause(reason="stalled"), ("paused", "stalled")),
    ],
    ids=["owner pause", "owner stop", "usage pause", "stall pause"],
)
def test_a_restart_of_serve_keeps_the_owners_resume_of_one_agent_and_ends_a_runaway_as_the_command_did(
    lab, two, command, ends
):
    """Second review, medium 1: the state and reason come from the pause record, and the exemption too, not from the memory of the ``serve`` that ran the command."""
    command(two.control)  # the real command writes the record
    two.control.resume(S1)  # the owner brings this one back by name
    two.sessions.start(POSTDOC)  # a start the pause did not see
    again = restarted(two)
    again.watchdog_cycle()
    assert states(two) == {
        POSTDOC: ends,
        S1: ("running", ends[1]),
    }  # S1 keeps the old reason
    again.resume()  # the end of the pause starts the one the watchdog ended
    assert {a: s for a, (s, _) in states(two).items()} == {POSTDOC: "running", S1: "running"}  # fmt: skip


def test_the_lab_wide_resume_and_the_queue_start_a_queued_successor_once(
    lab, two, monkeypatch
):
    """Second review, medium 2: ``replace`` checks that the successor is ``created`` and starts it in one step under its lock, so a ``drain`` that starts it meanwhile is not followed by a second start."""
    two.control.pause()
    two.control.replace(S1)  # the successor waits in the queue
    (
        two.sessions.state / "pause.json"
    ).unlink()  # the lab-wide resume has removed the file
    new, starts = "student1-g2", []
    inside, release = threading.Event(), threading.Event()
    real = two.sessions.start

    def start(agent_id, *args, **kwargs):
        starts.append(threading.current_thread().name)
        if (
            agent_id == new and len(starts) == 1
        ):  # the cycle's ``drain`` holds the successor's lock and is about to start it
            inside.set()
            assert release.wait(30)
        return real(agent_id, *args, **kwargs)

    monkeypatch.setattr(two.sessions, "start", start)
    cycle = threading.Thread(target=two.control.drain, name="cycle")
    cycle.start()
    assert inside.wait(30)
    command = threading.Thread(target=lambda: two.control.replace(S1), name="command")
    command.start()
    command.join(
        1.5
    )  # without the lock the command is in its second start within milliseconds; with it, it waits for the cycle: 1.5 s is far above the first on a slow runner and the whole cost of the second
    release.set()
    cycle.join(60)
    command.join(60)
    assert starts == ["cycle"] and states(two)[new][0] == "running"


@pytest.mark.parametrize("by", ["the queue", "the lab-wide resume", "the cold start"])
def test_a_successor_started_without_a_note_is_still_pointed_at_the_note_its_predecessor_wrote(
    lab, two, by
):
    """Second review, low 4: the marker ``state/agents/<old>/handoff`` is read by ``Sessions.start``, whoever starts the successor."""
    two.control.pause()
    marker = two.sessions.state / "agents" / S1 / "handoff"
    marker.write_text("problems/P-001/handoff.md")
    two.control.replace(S1)  # no note given; the successor waits for the resume
    if by == "the lab-wide resume":
        two.control.resume()
    else:
        (two.sessions.state / "pause.json").unlink()
        if by == "the queue":
            two.control.drain()
        else:
            two.sessions.resume_all(two.sessions.load()[0])
    argv = lab.container("test-lab--student1-g2")["command"]
    assert argv[-1] == "Read the handoff note /lab/notebook/problems/P-001/handoff.md, then call mcp__lab__lab_state and continue."  # fmt: skip


def test_a_stop_whose_agent_was_started_and_ended_again_meanwhile_is_not_reported_as_failed(
    lab, two, monkeypatch
):
    """Second review, low 3: the records say ``paused``, a ``drain`` starts it and ``stop_if_paused`` ends it as this same stop would; ``stopped -> stopped`` is not a failure."""
    two.control.pause(S1)
    real, done = two.sessions.load, []

    def load():
        records = real()
        if (
            two.sessions.state / "pause.json"
        ).exists() and not done:  # the stop's own read, after it wrote the file
            done.append(1)
            two.sessions.start(S1)
            assert two.control.stop_if_paused(S1)
        return records

    monkeypatch.setattr(two.sessions, "load", load)
    assert two.control.stop() == "2 of 2 agents stopped"
    monkeypatch.undo()
    assert states(two) == {POSTDOC: ("stopped", "owner_stop"), S1: ("stopped", "owner_stop")}  # fmt: skip


@pytest.mark.parametrize("lost", ["a later stop", "a restart of serve"])
def test_a_successor_made_during_a_pause_is_started_by_the_lab_wide_resume_even_if_its_queue_entry_is_lost(
    lab, two, lost
):
    """Review of the stop-race commit: the entry is in memory only, and ``_stop_agents`` empties the queue."""
    two.control.pause()
    two.control.replace(S1)
    assert [a for _, a in two.control.queue] == ["student1-g2"]
    if lost == "a later stop":
        two.control.stop()
    else:
        two.control.queue.clear()
    assert states(two)["student1-g2"] == ("stopped", "created")
    two.control.resume()
    assert (
        states(two)["student1-g2"][0] == "running"
        and "test-lab--student1-g2" in lab.containers()
    )
    assert len(two.added) == 2  # the proxy was told again: ``add_agent`` is repeatable


def test_the_owners_resume_of_one_agent_does_not_exempt_it_from_a_later_lab_wide_stop(
    lab, two, monkeypatch
):
    two.control.pause()
    monkeypatch.setattr("autoresearch.sessions.free_memory_gib", lambda: 0.0)
    two.sessions.config = two.sessions.config.model_copy(
        update={"admission_min_free_gib": 4}
    )
    two.control.resume(S1)  # waits for memory, still marked as resumed by the owner
    assert not two.control.start_blocked(S1)
    two.control.stop()
    assert two.control.start_blocked(S1)


def test_the_cold_start_leaves_a_never_started_agent_alone_while_the_lab_is_paused(
    lab, two
):
    two.sessions.create(S2)
    two.control.pause()
    assert (
        two.sessions.resume_all(two.sessions.load()[0]) == {} and not lab.containers()
    )
    assert states(two)[S2] == ("stopped", "created")


# ---------------------------------------------------------------- the files an agent writes


def test_the_usage_files_are_read_in_a_child_and_only_valid_readings_come_back(
    lab, two
):
    two.write_usage(POSTDOC, 12.5, 3, extra_field="ignored")
    two.write_usage(S1, 40, 50)
    readings = read_usage_files(
        {a: two.sessions.root / "agents" / a / "home" for a in (POSTDOC, S1)}
    )
    assert (
        readings[POSTDOC].five_hour.used_percentage == 12.5
        and readings[POSTDOC].seven_day.used_percentage == 3
    )
    assert readings[S1].peak == (50.0, "seven_day")
    assert abs(readings[S1].epoch - two.clock.now) < 2


def test_the_usage_cycle_keeps_its_last_readings_for_the_consoles_page(two):
    assert two.control.last_usage is None  # nothing read yet
    two.write_usage(POSTDOC, 12.5, 3)
    two.control.usage_cycle()
    at, readings = two.control.last_usage
    assert at.endswith("Z") and readings[POSTDOC].five_hour.used_percentage == 12.5 and readings[S1] is None  # fmt: skip


@pytest.mark.parametrize(
    "text",
    [
        "",
        "not json",
        "[]",
        "null",
        '{"at": "x"}',
        '{"at": "2026-12-14T10:00:00Z", "five_hour": {"used_percentage": 1}}',
        '{"at": "2026-12-14T10:00:00Z", "five_hour": {"used_percentage": "9"}, "seven_day": {"used_percentage": 1}}',  # strict: no strings
        '{"at": "2026-12-14T10:00:00Z", "five_hour": {"used_percentage": 101}, "seven_day": {"used_percentage": 1}}',
        '{"at": "2026-12-14T10:00:00Z", "five_hour": {"used_percentage": -1}, "seven_day": {"used_percentage": 1}}',
        '{"at": "2026-12-14T10:00:00Z", "five_hour": {"used_percentage": NaN}, "seven_day": {"used_percentage": 1}}',
        '{"at": "2026-12-14 10:00:00", "five_hour": {"used_percentage": 1}, "seven_day": {"used_percentage": 1}}',
        '{"at": "2026-12-14T10:00:00Z", "five_hour": 5, "seven_day": 1}',
        '{"at": "2026-12-14T10:00:00Z", "five_hour": {"used_percentage": true}, "seven_day": {"used_percentage": 1}}',
        "\x00\xff\xfe",
    ],
)
def test_a_malformed_usage_file_is_no_reading(lab, two, text):
    path = two.sessions.root / "agents" / S1 / "home" / ".lab" / "usage.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("latin-1"))
    assert read_usage_files({S1: path.parent.parent})[S1] is None


@pytest.mark.parametrize(
    "kind",
    ["missing", "link", "fifo", "huge", "folder", "hardlink", "lab_folder_is_a_link"],
)
def test_a_usage_path_that_could_be_an_attack_is_no_reading(lab, two, kind):
    """R-READ (spec Section 9): links, FIFOs, huge files, folders and hard links are never read."""
    home = two.sessions.root / "agents" / S1 / "home"
    path = home / ".lab" / "usage.json"
    secret = lab.root / "secret.json"
    secret.write_text(json.dumps({"at": two.write_usage(S1, 1).read_text() and "2026-12-14T10:00:00Z", "five_hour": {"used_percentage": 99}, "seven_day": {"used_percentage": 99}}))  # fmt: skip
    path.unlink()
    if kind == "link":
        path.symlink_to(secret)
    elif kind == "fifo":
        os.mkfifo(path)
    elif kind == "huge":
        path.write_text(" " * 10_000)
    elif kind == "folder":
        path.mkdir()
    elif kind == "hardlink":
        os.link(secret, path)
    elif kind == "lab_folder_is_a_link":
        os.rename(home / ".lab", lab.root / "elsewhere")
        (home / ".lab").symlink_to(lab.root / "elsewhere")
        (lab.root / "elsewhere" / "usage.json").write_text(secret.read_text())
    started = time.monotonic()
    assert read_usage_files({S1: home})[S1] is None
    assert (
        time.monotonic() - started < 60
    )  # a FIFO is refused before anything opens it for reading (opening it would block until the read is killed at READ_TIMEOUT_S, which fails the test anyway)


def test_a_reader_that_hangs_is_killed_and_nothing_is_read_while_it_is_stuck(
    lab, two, monkeypatch
):
    home = two.sessions.root / "agents" / S1 / "home"
    (home / "hang").write_text(
        ""
    )  # the fake child sleeps until killed (tests/fakes/rread_child.py)
    with monkeypatch.context() as patch:
        patch.setattr(
            rread, "READ_TIMEOUT_S", 0.5
        )  # a hang always outlasts it, however fast the machine
        with pytest.raises(TimeoutError, match="too long"):
            read_usage_files({S1: home})
        stuck = control_module._stuck_reader
        assert stuck is not None
        # the killed child may take a moment to be reaped; until it has ended, the source is stalled
        if stuck.proc.poll() is None:
            with pytest.raises(TimeoutError, match="still stuck"):
                read_usage_files({S1: home})
        wait_for(lambda: stuck.proc.poll() is not None, "the killed reader to end")
    (home / "hang").unlink()
    assert read_usage_files({S1: home}) == {S1: None}  # a probe that works again


# ----------------------------------------------------------------------- the usage rule


def test_a_fresh_reading_at_the_limit_pauses_every_agent(lab, two):
    two.write_usage(S1, 95.0, 10)
    two.control.usage_cycle()
    assert states(two) == {POSTDOC: ("paused", "usage"), S1: ("paused", "usage")}
    pause = read_pause(two.sessions.state)
    assert pause.cause == "usage" and pause.trigger == {
        "agent": S1,
        "window": "five_hour",
        "percent": 95.0,
    }
    assert queue_held(two.sessions.state) and not lab.containers()
    (event,) = two.events("lab.paused")
    assert event["data"] == {
        "cause": "usage",
        "agent": S1,
        "window": "five_hour",
        "percent": 95.0,
    }


@pytest.mark.parametrize(
    ("five", "seven", "pauses"),
    [
        (94.99, 94.99, False),
        (95, 0, True),
        (0, 95, True),
        (100, 100, True),
        (0, 0, False),
    ],
)
def test_either_window_at_or_above_pause_at_pauses_and_below_does_not(
    two, five, seven, pauses
):
    two.write_usage(S1, five, seven)
    two.control.usage_cycle()
    assert (states(two)[S1][0] == "paused") is pauses


def test_the_pause_names_the_window_and_the_agent_with_the_highest_reading(two):
    two.write_usage(POSTDOC, 20, 96)
    two.write_usage(S1, 97, 1)
    two.control.usage_cycle()
    assert read_pause(two.sessions.state).trigger == {
        "agent": S1,
        "window": "five_hour",
        "percent": 97.0,
    }


def test_pause_at_is_a_setting(lab):
    rig = make_control(lab, S1, usage={"pause_at": 50})
    rig.write_usage(S1, 49)
    rig.control.usage_cycle()
    assert states(rig)[S1][0] == "running"
    rig.write_usage(S1, 50)
    rig.control.usage_cycle()
    assert states(rig)[S1][0] == "paused"


@pytest.mark.parametrize(
    ("age", "pauses"),
    [
        (0, True),
        (29 * 60, True),
        (30 * 60 + 5, False),
        (5 * HOUR, False),
        (-2 * 60, True),
        (-10 * 60, False),
    ],
)
def test_a_reading_older_than_the_limit_or_dated_in_the_future_is_ignored(
    two, age, pauses
):
    two.write_usage(S1, 99, age=age)
    two.control.usage_cycle()
    assert (states(two)[S1][0] == "paused") is pauses


def test_a_missing_reading_pauses_nothing_and_a_running_agent_without_a_file_is_not_an_error(
    two,
):
    two.control.usage_cycle()
    assert set(states(two).values()) == {("running", None)} and not two.events()


def test_nothing_is_read_while_the_lab_is_paused_by_the_owner_and_a_usage_reading_cannot_replace_that_pause(
    lab, two
):
    two.control.pause()
    two.control.resume(S1)  # the owner brings one agent back
    two.write_usage(S1, 99)
    two.control.usage_cycle()
    assert (
        states(two)[S1][0] == "running"
        and read_pause(two.sessions.state).cause == "command"
    )


def test_a_reading_cannot_unpause(lab, two, monkeypatch):
    # The lab's own reading fails; unpatched, the real probe waits PROBE_TIMEOUT_S per cycle on a fake claude
    # and leaves its fake tmux pane running.
    monkeypatch.setattr(control_module, "probe_session_reading", lambda *a: None)
    two.write_usage(S1, 99)
    two.control.usage_cycle()
    assert states(two)[S1][0] == "paused"
    for _ in range(3):
        two.clock.advance(2 * HOUR)
        two.write_usage(
            S1, 0, 0
        )  # a file only an agent could write (the agent is not even running)
        two.control.usage_cycle()
    assert (
        states(two)[S1] == ("paused", "usage")
        and read_pause(two.sessions.state) is not None
    )


# --- the lab's own reading


def own(percent5, percent7=0.0):
    from autoresearch.control import Window

    return Reading(
        at="2026-12-14T10:00:00Z",
        five_hour=Window(used_percentage=percent5),
        seven_day=Window(used_percentage=percent7),
    )


@pytest.fixture
def paused_for_usage(lab, monkeypatch):
    """A lab of three agents paused at 97 % by the student's file, whose own reading is ``readings.pop(0)``."""
    rig = make_control(lab, POSTDOC, S1, S2)
    readings = []
    monkeypatch.setattr(
        control_module,
        "probe_session_reading",
        lambda *a: readings.pop(0) if readings else None,
    )
    rig.write_usage(S1, 97, 5)
    rig.control.usage_cycle()
    assert read_pause(rig.sessions.state).trigger["agent"] == S1
    rig.readings = readings
    return rig


def test_the_lab_unpauses_on_its_own_reading_and_the_agents_come_back_one_at_a_time(
    paused_for_usage,
):
    rig = paused_for_usage
    rig.readings.append(
        own(90, 10)
    )  # below 95 and within 10 points of the 99 that paused the lab, so no dispute
    rig.control.usage_cycle()
    assert read_pause(rig.sessions.state) is None and not queue_held(rig.sessions.state)
    stagger = 5 * 60
    assert [(round(t - rig.clock.now), a) for t, a in rig.control.queue] == [
        (0, POSTDOC),
        (stagger, S1),
        (2 * stagger, S2),
    ]
    rig.control.drain()
    assert states(rig) == {
        POSTDOC: ("running", "usage"),
        S1: ("paused", "usage"),
        S2: ("paused", "usage"),
    }
    rig.clock.advance(stagger - 1)
    rig.control.drain()
    assert states(rig)[S1][0] == "paused"  # not yet
    rig.clock.advance(1)
    rig.control.drain()
    assert states(rig)[S1][0] == "running" and states(rig)[S2][0] == "paused"
    rig.clock.advance(stagger)
    rig.control.drain()
    assert {s for s, _ in states(rig).values()} == {"running"} and not rig.control.queue


def test_the_stagger_is_a_setting(lab, monkeypatch):
    rig = make_control(lab, POSTDOC, S1, usage={"resume_stagger_minutes": 1})
    monkeypatch.setattr(control_module, "probe_session_reading", lambda *a: own(90))
    rig.write_usage(S1, 99)
    rig.control.usage_cycle()
    rig.control.usage_cycle()
    assert [round(t - rig.clock.now) for t, _ in rig.control.queue] == [0, 60]


def test_the_lab_takes_its_own_reading_every_fifteen_minutes_and_not_more_often(
    paused_for_usage,
):
    rig = paused_for_usage
    rig.readings += [own(99), own(99), own(99), own(10)]
    calls = []
    real = control_module.probe_session_reading
    control_module.probe_session_reading = lambda *a: (
        calls.append(rig.clock.now),
        real(*a),
    )[1]
    try:
        for _ in range(40):  # 40 cycles of 30 s: 20 minutes
            rig.control.usage_cycle()
            rig.clock.advance(30)
    finally:
        control_module.probe_session_reading = real
    assert (
        len(calls) == 2
        and calls[1] - calls[0] == 900
        and read_pause(rig.sessions.state) is not None
    )


@pytest.mark.parametrize(("five", "seven"), [(95, 0), (0, 95), (99, 99)])
def test_an_own_reading_at_or_above_the_limit_keeps_the_agents_paused(
    paused_for_usage, five, seven
):
    paused_for_usage.readings.append(own(five, seven))
    paused_for_usage.control.usage_cycle()
    assert (
        read_pause(paused_for_usage.sessions.state) is not None
        and not paused_for_usage.control.queue
    )


def test_a_failed_own_reading_leaves_the_agents_paused_and_raises_the_alert_once(
    paused_for_usage,
):
    rig = paused_for_usage
    for _ in range(4):
        rig.control.usage_cycle()
        rig.clock.advance(901)
    assert read_pause(rig.sessions.state) is not None and not rig.control.queue
    assert len(rig.events("usage.reading_missing")) == 1
    rig.readings.append(own(10))  # it works again
    rig.control.usage_cycle()
    assert read_pause(rig.sessions.state) is None


def test_with_no_lab_reading_only_the_owners_resume_unpauses(lab, monkeypatch):
    rig = make_control(lab, POSTDOC, S1, usage={"lab_reading": "none"})
    monkeypatch.setattr(
        control_module,
        "probe_session_reading",
        lambda *a: pytest.fail("no lab reading was asked for"),
    )
    rig.write_usage(S1, 99)
    rig.control.usage_cycle()
    for _ in range(5):
        rig.clock.advance(HOUR)
        rig.control.usage_cycle()
    assert states(rig)[S1] == ("paused", "usage")
    assert (
        rig.control.command("resume", {})["ok"] is True
        and states(rig)[S1][0] == "running"
    )


def test_the_owners_resume_ends_a_usage_pause_and_old_readings_do_not_pause_again(
    paused_for_usage,
):
    rig = paused_for_usage
    rig.control.resume()
    assert states(rig)[S1][0] == "running" and read_pause(rig.sessions.state) is None
    rig.control.usage_cycle()  # the student's file still says 97 %, written before the resume
    assert states(rig)[S1][0] == "running"
    rig.clock.advance(60)
    rig.write_usage(S1, 97)  # a new reading after the resume does count
    rig.control.usage_cycle()
    assert states(rig)[S1][0] == "paused"


def test_a_reading_older_than_the_unpause_does_not_pause_again(paused_for_usage):
    rig = paused_for_usage
    rig.readings.append(own(10))
    rig.control.usage_cycle()
    rig.control.drain()
    rig.write_usage(
        POSTDOC, 99, age=5
    )  # dated before the unpause decision only if the clock moved on
    rig.clock.advance(10)
    rig.control.usage_cycle()
    assert read_pause(rig.sessions.state) is None


# --- disputes (spec Section 2.3, rule 4)


@pytest.mark.parametrize(
    ("own_percent", "disputed"), [(87.0, False), (86.99, True), (50, True), (97, False)]
)
def test_a_lab_reading_more_than_ten_points_below_the_pausing_one_is_a_dispute(
    paused_for_usage, own_percent, disputed
):
    rig = paused_for_usage
    rig.readings.append(own(own_percent))
    rig.control.usage_cycle()
    assert read_pause(rig.sessions.state) is None if own_percent < 95 else True
    if own_percent >= 95:
        return
    assert (states(rig)[S1] == ("paused", "usage_dispute")) is disputed
    assert bool(rig.events("usage.reading_disputed")) is disputed
    assert [a for _, a in rig.control.queue] == (
        [POSTDOC, S2] if disputed else [POSTDOC, S1, S2]
    )


def test_a_dispute_pauses_that_agent_alone_names_it_and_is_raised_once(
    paused_for_usage,
):
    rig = paused_for_usage
    rig.readings.append(own(30))
    rig.control.usage_cycle()
    (disputed,) = rig.events("usage.reading_disputed")
    assert disputed["subject"] == S1 and disputed["data"] == {"agent": S1}
    (paused,) = rig.events("agent.paused")
    assert paused["data"] == {"agent": S1, "cause": "usage_dispute"}
    rig.clock.advance(HOUR)
    rig.control.drain()
    rig.clock.advance(HOUR)
    rig.control.drain()
    assert states(rig) == {
        POSTDOC: ("running", "usage"),
        S1: ("paused", "usage_dispute"),
        S2: ("running", "usage"),
    }
    for _ in range(3):
        rig.clock.advance(HOUR)
        rig.control.usage_cycle()
    assert len(rig.events("usage.reading_disputed")) == 1


def test_a_disputed_agents_file_is_ignored_until_the_owner_clears_it(paused_for_usage):
    rig = paused_for_usage
    rig.readings.append(own(30))
    rig.control.usage_cycle()
    rig.clock.advance(HOUR)
    rig.control.drain()
    rig.control.drain()
    rig.clock.advance(HOUR)
    rig.control.drain()
    assert states(rig)[S2][0] == "running"
    rig.write_usage(
        S1, 99
    )  # the disputed agent keeps writing high readings; it is paused, so nothing reads them
    rig.control.usage_cycle()
    assert states(rig)[S2][0] == "running" and states(rig)[S1] == (
        "paused",
        "usage_dispute",
    )
    rig.control.command("resume", {"agent": S1})
    assert states(rig)[S1][0] == "running"  # cleared: its file counts again


def test_a_dispute_that_names_the_other_window_compares_that_window(lab, monkeypatch):
    rig = make_control(lab, POSTDOC, S1)
    rig.write_usage(S1, 10, 96)
    monkeypatch.setattr(
        control_module, "probe_session_reading", lambda *a: own(96, 80)
    )  # five_hour is high at the lab, seven_day low
    rig.control.usage_cycle()
    assert read_pause(rig.sessions.state).trigger["window"] == "seven_day"
    rig.control.usage_cycle()
    assert (
        read_pause(rig.sessions.state) is not None
    )  # the window compared is seven_day, 96 - 80 = 16 points, so the dispute is judged on that window


def test_an_own_reading_that_still_says_paused_does_not_dispute_even_if_the_other_window_is_low(
    lab, monkeypatch
):
    rig = make_control(lab, POSTDOC, S1)
    rig.write_usage(S1, 10, 96)
    monkeypatch.setattr(control_module, "probe_session_reading", lambda *a: own(5, 99))
    rig.control.usage_cycle()
    rig.control.usage_cycle()
    assert read_pause(rig.sessions.state) is not None and not rig.events(
        "usage.reading_disputed"
    )


# --- the alerts of a lab with no readings


def test_no_alert_before_the_first_reading_then_one_alert_per_gap(two):
    two.control.usage_cycle()
    two.clock.advance(5 * HOUR)
    two.control.usage_cycle()
    assert not two.events(
        "usage.reading_missing"
    )  # a session has none before its first reply
    two.write_usage(S1, 10)
    two.control.usage_cycle()
    two.clock.advance(29 * 60)
    two.control.usage_cycle()
    assert not two.events("usage.reading_missing")
    two.clock.advance(2 * 60)
    two.control.usage_cycle()
    two.clock.advance(HOUR)
    two.control.usage_cycle()
    assert len(two.events("usage.reading_missing")) == 1
    two.write_usage(S1, 10)
    two.control.usage_cycle()
    two.clock.advance(HOUR)
    two.control.usage_cycle()
    assert len(two.events("usage.reading_missing")) == 2


def test_no_alert_while_every_agent_is_idle_but_one_once_an_agent_works(two):
    """D-092: the night of 17-18 Dec 2026 raised ``usage.reading_missing`` twice only because every agent was idle."""
    two.write_usage(S1, 10)
    two.control.usage_cycle()
    now = time.time()
    two.sessions.idle_since.update({POSTDOC: now, S1: now})
    for _ in range(
        10
    ):  # 5 hours of 30-minute steps, well past max_reading_age_minutes (30)
        two.clock.advance(31 * 60)
        two.control.usage_cycle()
    assert not two.events("usage.reading_missing")
    del two.sessions.idle_since[S1]  # student1 works again and writes nothing
    two.control.usage_cycle()  # the idle time ended at this cycle: it does not count
    assert not two.events("usage.reading_missing")
    two.clock.advance(31 * 60)
    two.control.usage_cycle()
    assert len(two.events("usage.reading_missing")) == 1


def test_a_stalled_reader_is_reported_once(two, monkeypatch):
    def stalled(homes):
        raise TimeoutError("reading the usage files took too long")

    monkeypatch.setattr(control_module, "read_usage_files", stalled)
    for _ in range(3):
        two.control.usage_cycle()
    (event,) = two.events("lab.io_stalled")
    assert event["data"] == {"source": "usage"}
    monkeypatch.setattr(
        control_module, "read_usage_files", lambda homes: {a: None for a in homes}
    )
    two.control.usage_cycle()
    monkeypatch.setattr(control_module, "read_usage_files", stalled)
    two.control.usage_cycle()
    assert len(two.events("lab.io_stalled")) == 2


def test_agents_paused_for_usage_that_nothing_will_resume_are_queued_again(lab, two):
    """serve restarted between the end of a usage pause and the last start: no pause.json, agents still paused for usage."""
    two.control.pause(
        reason="usage", trigger={"agent": S1, "window": "five_hour", "percent": 99.0}
    )
    (two.sessions.state / "pause.json").unlink()
    two.control.usage_cycle()
    assert [a for _, a in two.control.queue] == [POSTDOC, S1]
    two.control.usage_cycle()
    assert len(two.control.queue) == 2  # not queued twice
    for _ in range(3):
        two.clock.advance(10 * 60)
        two.control.drain()
    assert {s for s, _ in states(two).values()} == {"running"}


def test_an_agent_being_started_is_not_taken_for_an_orphan(lab, two):
    two.control.pause(
        reason="usage", trigger={"agent": S1, "window": "five_hour", "percent": 99.0}
    )
    (two.sessions.state / "pause.json").unlink()
    two.control._starting.add(S1)
    two.control.usage_cycle()
    assert [a for _, a in two.control.queue] == [POSTDOC]


# ------------------------------------------------------------ the lab's own reading, from claude


USAGE_OUTPUT = "\n".join(
    json.dumps(line)
    for line in (
        {"type": "system", "subtype": "init"},
        {"type": "result", "usage_report": {"rate_limits": {"limits": [
            {"kind": "session", "group": "session", "percent": 42.5, "resets_at": "2026-12-16T16:19:59+00:00"},
            {"kind": "weekly_scoped", "group": "weekly", "percent": 99, "scope": {"model": {"display_name": "one model"}}},
            {"kind": "weekly_all", "group": "weekly", "percent": 7, "resets_at": "2026-12-17T12:59:59+00:00"},
        ]}}},  # the form S13 read with the owner's login (D-077); the one-model meter is not the plan's
    )
)  # fmt: skip


def usage_home(lab):
    home = lab.scratch / "usage-reader"
    home.mkdir(parents=True, exist_ok=True)
    return home


def test_the_lab_reads_its_own_usage_from_claude_outside_every_container(lab):
    home = usage_home(lab)
    (home / "usage_output.txt").write_text(USAGE_OUTPUT)
    reading = sdk_usage_reading(lab.token_file, home)
    assert (reading.five_hour.used_percentage, reading.seven_day.used_percentage) == (
        42.5,
        7.0,
    )
    assert abs(reading.epoch - time.time()) < 5
    run = json.loads((home / "usage_run.json").read_text())
    assert run["args"] == [
        "-p",
        "/usage",
        "--output-format",
        "stream-json",
        "--verbose",
    ]
    token = lab.token_file.read_text().strip()
    assert (
        token not in " ".join(run["args"])
        and run["env"]["CLAUDE_CODE_OAUTH_TOKEN"] == token
    )  # not on a command line
    assert set(run["env"]) <= {
        "PATH",
        "HOME",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "DISABLE_AUTOUPDATER",
        "LC_CTYPE",
        "PWD",
        "SHLVL",
        "_",
    }
    assert run["cwd"] == str(home)
    assert (
        json.loads((home / ".claude.json").read_text())["hasCompletedOnboarding"]
        is True
    )


@pytest.mark.parametrize(
    "output",
    [
        "",  # claude printed nothing
        "not json\n[1,2]\n",
        json.dumps(
            {
                "usage_report": {
                    "rate_limits": {"limits": [{"kind": "five_hour", "percent": 1}]}
                }
            }
        ),  # no weekly window
        json.dumps(
            {
                "usage_report": {
                    "rate_limits": {
                        "limits": [
                            {"kind": "five_hour", "percent": 101},
                            {"kind": "seven_day", "percent": 1},
                        ]
                    }
                }
            }
        ),
        json.dumps(
            {
                "usage_report": {
                    "rate_limits": {
                        "limits": [
                            {"kind": "five_hour", "percent": "1"},
                            {"kind": "seven_day", "percent": 1},
                        ]
                    }
                }
            }
        ),
        json.dumps({"usage_report": {"rate_limits": {"limits": "many"}}}),
        json.dumps({"usage_report": {"rate_limits": []}}),
    ],
)
def test_a_usage_answer_without_both_windows_is_no_reading(lab, output):
    home = usage_home(lab)
    (home / "usage_output.txt").write_text(output)
    assert sdk_usage_reading(lab.token_file, home) is None


def test_claude_failing_or_missing_is_no_reading(lab, monkeypatch):
    home = usage_home(lab)
    assert (
        sdk_usage_reading(lab.token_file, home) is None
    )  # the fake exits 1: "not logged in"
    monkeypatch.setenv("PATH", "/nonexistent")
    assert sdk_usage_reading(lab.token_file, home) is None


def test_a_token_file_that_others_can_read_is_refused_before_claude_runs(lab):
    lab.token_file.chmod(0o644)
    with pytest.raises(ValueError, match="mode 600"):
        sdk_usage_reading(lab.token_file, usage_home(lab))
    assert not (usage_home(lab) / "usage_run.json").exists()


def limits_output(*limits) -> str:
    """One stream-json line whose ``usage_report`` carries ``limits``."""
    return json.dumps(
        {"type": "result", "usage_report": {"rate_limits": {"limits": list(limits)}}}
    )


@pytest.mark.parametrize(
    "limits",
    [
        (5, "session", None, {"kind": "session", "percent": True}, {"kind": "weekly_all", "percent": 3}),  # JSON true is no percentage
        ({"kind": "session_5h", "percent": 1}, {"kind": "weekly_all", "percent": 3}),  # no loose match
        ({"kind": "session", "percent": 1}, {"kind": "weekly_scoped", "percent": 3}),  # one model's meter is not the weekly one
        ({"kind": ["session"], "percent": 1}, {"kind": "WEEKLY_ALL", "percent": 3}),
    ],
)  # fmt: skip
def test_odd_meters_are_no_reading_and_never_an_exception(lab, limits):
    home = usage_home(lab)
    (home / "usage_output.txt").write_text(limits_output(*limits))
    assert sdk_usage_reading(lab.token_file, home) is None


def test_a_meter_that_is_no_object_is_skipped_and_the_others_still_read(lab):
    home = usage_home(lab)
    (home / "usage_output.txt").write_text(limits_output("x", [1], {"kind": "session", "percent": 10}, {"kind": "weekly_all", "percent": 3}))  # fmt: skip
    reading = sdk_usage_reading(lab.token_file, home)
    assert (reading.five_hour.used_percentage, reading.seven_day.used_percentage) == (
        10.0,
        3.0,
    )


def test_the_sdk_reader_trusts_the_probe_sessions_folder_in_the_home_they_share(lab):
    """``sdk_usage`` and the probe use one home and one ``.claude.json``, which is never rewritten (D-074, review)."""
    home = usage_home(lab)
    (home / "usage_output.txt").write_text(USAGE_OUTPUT)
    sdk_usage_reading(lab.token_file, home)
    assert list(json.loads((home / ".claude.json").read_text())["projects"]) == [
        str(home / "work")
    ]


def test_a_home_the_reader_cannot_write_is_no_reading_not_an_exception(lab):
    home = usage_home(lab)
    home.chmod(0o500)
    try:
        assert sdk_usage_reading(lab.token_file, home) is None
    finally:
        home.chmod(0o700)


# ---------------------------------------------------------------------------- the watchdog


def kill_container(lab, rig, agent_id):
    pid = lab.container(f"test-lab--{agent_id}")["pid"]
    os.kill(pid, signal.SIGKILL)
    wait_for(lambda: not rig.sessions.is_running(agent_id), f"{agent_id}'s pane to die")
    return pid


def test_a_dead_pane_is_found_and_its_agent_started_again_with_resume(lab, two):
    old = kill_container(lab, two, S1)
    two.control.watchdog_cycle()
    assert lab.container(f"test-lab--{S1}")["pid"] != old and two.sessions.is_running(
        S1
    )
    assert any(
        a.startswith("--resume=") for a in lab.container(f"test-lab--{S1}")["command"]
    )
    (event,) = two.events("agent.died")
    assert event["subject"] == S1 and "started again" in event["summary"]
    assert (
        state_of(two, S1).stop_reason == "lab_restart"
        and state_of(two, S1).stopped_mid_turn is True
    )


def test_a_pane_that_is_gone_is_found_too(lab, two):
    from autoresearch.sessions import run_tmux

    run_tmux(lab.sockets, "kill-session", "-t", f"=test-lab--{S1}")
    two.control.watchdog_cycle()
    assert two.sessions.is_running(S1)
    assert "tmux session was missing" in two.events("agent.died")[0]["summary"]


def test_a_living_agent_is_left_alone(lab, two):
    pids = {n: lab.container(n)["pid"] for n in lab.containers()}
    two.control.watchdog_cycle()
    assert {
        n: lab.container(n)["pid"] for n in lab.containers()
    } == pids and not two.events("agent.died")


@pytest.mark.parametrize("how", ["paused", "stopped", "replaced"])
def test_an_agent_that_is_meant_to_be_down_is_never_started_by_the_watchdog(
    lab, two, how
):
    if how == "replaced":
        two.sessions.replace(S1, cause="owner_replace")
    else:
        two.sessions.stop(S1, reason="test", state=how)
    two.control.watchdog_cycle()
    assert (
        not two.events("agent.died")
        and states(two)[S1][0] == how
        and f"test-lab--{S1}" not in lab.containers()
    )


def test_the_watchdog_does_not_race_a_stop_that_is_under_way(lab, two, monkeypatch):
    """stop writes ``stopped`` first; a watchdog that read ``running`` before must find that out under the agent's lock."""
    entered, release = threading.Event(), threading.Event()
    real_end = two.sessions.end

    def slow_end(agent_id):
        entered.set()
        release.wait(20)
        real_end(agent_id)

    monkeypatch.setattr(two.sessions, "end", slow_end)
    stopper = threading.Thread(
        target=lambda: two.sessions.stop(S1, reason="owner_stop", state="stopped")
    )
    stopper.start()
    assert entered.wait(20)
    watcher = threading.Thread(target=two.control.watchdog_cycle)
    watcher.start()
    time.sleep(
        0.2
    )  # the watchdog is blocked on the agent's lock, or has already seen "stopped"
    release.set()
    stopper.join(30)
    watcher.join(30)
    assert not two.events("agent.died") and states(two)[S1] == ("stopped", "owner_stop") and f"test-lab--{S1}" not in lab.containers()  # fmt: skip


def test_a_dead_agent_waits_for_memory_and_is_started_by_the_next_check(
    lab, two, monkeypatch
):
    kill_container(lab, two, S1)
    two.sessions.config = two.sessions.config.model_copy(
        update={"admission_min_free_gib": 4}
    )
    monkeypatch.setattr("autoresearch.sessions.free_memory_gib", lambda: 0.0)
    two.control.watchdog_cycle()
    assert not two.sessions.is_running(S1) and not two.events("agent.died")
    monkeypatch.setattr("autoresearch.sessions.free_memory_gib", lambda: 9.0)
    two.control.watchdog_cycle()
    assert two.sessions.is_running(S1) and len(two.events("agent.died")) == 1


def test_a_restart_that_fails_is_reported_and_the_other_agents_are_still_checked(
    lab, two
):
    kill_container(lab, two, POSTDOC)
    kill_container(lab, two, S1)
    lab.control("fail_always", "Error: image is gone")
    two.control.watchdog_cycle()
    events = two.events("agent.died")
    assert {e["subject"] for e in events} == {POSTDOC, S1} and all(
        "could not be restarted" in e["summary"] for e in events
    )


def test_the_third_death_within_six_hours_stops_the_agent_for_the_owner_to_look_at(
    lab, two
):
    for _ in range(CRASH_LOOP[0]):
        kill_container(lab, two, S1)
        two.control.watchdog_cycle()
        two.clock.advance(HOUR)
    assert (
        states(two)[S1] == ("stopped", "crash_loop")
        and f"test-lab--{S1}" not in lab.containers()
    )
    assert "stopped after repeated deaths" in two.events("agent.died")[-1]["summary"]
    two.control.watchdog_cycle()
    assert len(two.events("agent.died")) == 3  # a stopped agent is left alone
    assert two.control.command("resume", {"agent": S1})["ok"] is True


def test_deaths_older_than_six_hours_are_forgotten(lab, two):
    for _ in range(CRASH_LOOP[0] + 2):
        kill_container(lab, two, S1)
        two.control.watchdog_cycle()
        two.clock.advance(CRASH_LOOP[1] / 2 + 1)
    assert states(two)[S1][0] == "running"


def test_an_event_names_the_end_of_the_dead_containers_output(lab, two):
    (lab.sockets / "fake_tmux" / f"test-lab--{S1}.out").write_text(
        "Killed: out of memory\n"
    )
    kill_container(lab, two, S1)
    two.control.watchdog_cycle()
    assert "out of memory" in two.events("agent.died")[0]["summary"]


def test_a_student_with_no_progress_for_the_set_hours_is_reported_once(two):
    two.control.watchdog_cycle()
    assert not two.events("agent.no_progress")
    two.clock.advance(6 * HOUR + 60)
    two.control.watchdog_cycle()
    two.control.watchdog_cycle()
    (event,) = two.events("agent.no_progress")
    assert event["subject"] == S1 and "6 hours" in event["summary"]


def test_progress_resets_the_clock_and_the_report_can_come_again(two):
    two.clock.advance(7 * HOUR)
    two.control.watchdog_cycle()
    assert len(two.events("agent.no_progress")) == 1
    two.progress[S1] = two.clock.now  # a checkpoint
    two.control.watchdog_cycle()
    two.clock.advance(5 * HOUR)
    two.control.watchdog_cycle()
    assert len(two.events("agent.no_progress")) == 1
    two.clock.advance(2 * HOUR)
    two.control.watchdog_cycle()
    assert len(two.events("agent.no_progress")) == 2


def test_no_progress_is_a_setting_and_only_students_are_watched(lab):
    rig = make_control(lab, POSTDOC, S1)
    rig.sessions.config = rig.sessions.config.model_copy(
        update={"no_progress_hours": 1}
    )
    rig.clock.advance(61 * 60)
    rig.control.watchdog_cycle()
    assert [e["subject"] for e in rig.events("agent.no_progress")] == [S1]


def test_an_agent_resumed_just_now_has_not_been_idle_since_it_was_paused(lab, two):
    two.control.pause(S1)
    two.clock.advance(24 * HOUR)
    two.control.resume(S1)  # the record's start time is the real time now ...
    two.clock.now = time.time()  # ... and the clock of a real lab agrees with it: the agent has been back for no time
    two.control.watchdog_cycle()
    assert not two.events("agent.no_progress")


def turn(rig, agent):
    """Write a conversation entry in ``agent``'s transcript, stamped at the rig's clock: a turn (``Sessions.last_turn``)."""
    record = rig.sessions.read_record(agent)
    path = (
        rig.sessions.work_dir(agent)
        / "home"
        / ".claude"
        / "projects"
        / "-work"
        / f"{record.session_id}.jsonl"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(rig.clock.now))
    with path.open("a") as handle:
        handle.write(json.dumps({"type": "assistant", "timestamp": stamp}) + "\n")


def test_a_student_with_no_turn_for_two_hours_is_reported_once_per_idle_spell(two):
    """Q-FLOW-3 (the owner, 19 Dec 2026): a student idle for 2 hours raises an urgent ping; the postdoc is not watched."""
    two.clock.advance(2 * HOUR - 60)
    two.control.idle()
    assert not two.events("agent.idle")
    two.clock.advance(120)
    two.control.idle()
    two.control.idle()
    (event,) = two.events("agent.idle")
    assert (
        event["subject"] == S1
        and event["data"] == {"agent": S1, "text": ""}
        and "2 hours" in event["summary"]
    )
    turn(two, S1)  # its role's check every 20 minutes, say
    two.clock.advance(HOUR)
    two.control.idle()
    assert len(two.events("agent.idle")) == 1
    two.clock.advance(HOUR + 60)
    two.control.idle()
    assert len(two.events("agent.idle")) == 2


@pytest.mark.parametrize(
    "scripted", ["student3-g1", "student3-g2"]
)  # the slot's successor too: the live planter was g2
def test_a_scripted_slot_never_raises_agent_idle_but_a_real_student_still_does(
    lab, tmp_path, scripted
):
    """D-175 (live run, 25 Dec 2026): a scripted program writes no transcript, so its agent was reported idle while it
    waited for its go file, and the postdoc replaced it. The real student of the same lab is reported as before."""
    folder = tmp_path / "planter"
    folder.mkdir(mode=0o700)
    role_file = folder / "scenario.md"
    role_file.write_text("a scenario\n")
    role_file.chmod(0o600)
    config = LabManagerConfig(stop_grace_minutes=0.02, admission_min_free_gib=0, scripted={"student3": {"command": SCRIPTED, "role_file": role_file}})  # fmt: skip
    rig = make_control(lab, POSTDOC, S1, scripted, config=config)
    rig.clock.advance(2 * HOUR + 60)
    rig.control.idle()
    assert [e["subject"] for e in rig.events("agent.idle")] == [S1]
    rig.clock.advance(2 * HOUR)  # a repeat is for the real student alone as well
    rig.control.idle()
    assert [e["subject"] for e in rig.events("agent.idle")] == [S1, S1]


def test_a_held_student_idle_for_two_hours_is_named_with_its_request_for_the_professor(
    two,
):
    """D-109 (the owner, 20 Dec 2026): a student the postdoc holds and has not released in ``student_idle_hours`` is named
    with its request, and the professor is asked to settle it."""
    two.control.held = lambda student: "R-0007" if student == S1 else ""
    two.clock.advance(2 * HOUR + 60)
    two.control.idle()
    (event,) = [e for e in two.events("agent.idle") if e["subject"] == S1]
    assert event["summary"] == f"{S1} has had no turn for 2 hours; the postdoc has not released its hold in R-0007; the professor is asked to settle it"  # fmt: skip


def test_a_student_whose_candidate_is_under_evaluation_is_not_reported_idle_until_the_verdict(
    two,
):
    """D-113 (live run, 21 Dec 2026): a student rests while its candidate is under hidden evaluation (the Stop gate, D-085),
    and an evaluation of 2 hours raised a false urgent ``agent.idle``. Once the verdict is out it is reported as before, but
    not in the seconds between the release's nudge and its first turn (D-115, live run, 21 Dec 2026)."""
    evaluating = [True]
    two.control.evaluating = lambda student: evaluating[0] and student == S1
    two.clock.advance(2 * HOUR + 60)
    two.control.idle()
    assert [e["subject"] for e in two.events("agent.idle")] == [
        S1
    ]  # not resting: its turn may hang, so it is reported
    two.control._idle_reported.clear()
    two.sessions.idle_since[S1] = two.clock.now  # its Stop hook let it stop
    two.control.idle()
    assert (
        len(two.events("agent.idle")) == 1
    )  # resting while its candidate is evaluated: not reported
    evaluating[0] = (
        False  # released: the release nudged it, and its first turn is not written yet (D-115)
    )
    two.sessions.nudged[S1] = two.clock.now
    two.control.idle()
    assert len(two.events("agent.idle")) == 1
    two.clock.advance(2 * HOUR - 60)
    two.control.idle()
    assert (
        len(two.events("agent.idle")) == 1
    )  # 2 hours from the nudge, not from its last turn
    two.clock.advance(120)  # the nudge brought no turn
    two.control.idle()
    assert len(two.events("agent.idle")) == 2


def test_a_failed_check_of_the_candidates_reports_the_student_and_the_lab(two):
    """D-113's review: an error in ``evaluating`` must not silence ``agent.idle`` nor ``lab.idle`` on every cycle."""

    def broken(student):
        raise OSError("a damaged record")

    two.control.evaluating, two.control.in_flight = broken, lambda: False
    two.sessions.idle_since[S1] = two.clock.now
    two.clock.advance(2 * HOUR + 60)
    two.control.idle()
    assert [e["subject"] for e in two.events("agent.idle")] == [S1] and two.events(
        "lab.idle"
    )


def test_the_lab_is_reported_idle_once_nothing_is_in_flight_and_no_student_had_a_turn_for_30_minutes(
    two,
):
    """Q-FLOW-3: a trial or a candidate in flight keeps the lab busy; a student's turn starts the idle spell again."""
    busy = [True]
    two.control.in_flight = lambda: busy[0]
    two.clock.advance(HOUR)
    two.control.idle()
    assert not two.events("lab.idle")  # a trial is in flight
    busy[0] = False
    two.clock.advance(29 * 60)
    turn(two, S1)
    two.control.idle()
    two.clock.advance(29 * 60)
    two.control.idle()
    assert not two.events("lab.idle")  # the student's turn was 29 minutes ago
    two.clock.advance(120)
    two.control.idle()
    two.control.idle()
    (event,) = two.events("lab.idle")
    assert "30 minutes" in event["summary"]
    turn(two, S1)
    two.clock.advance(31 * 60)
    two.control.idle()
    assert len(two.events("lab.idle")) == 2


def test_nothing_is_reported_idle_while_the_lab_is_paused(two):
    two.control.pause()
    two.clock.advance(3 * HOUR)
    two.control.idle()
    assert not two.events("lab.idle") and not two.events("agent.idle")


def test_low_memory_is_reported_once_until_it_recovers(two, monkeypatch):
    two.sessions.config = two.sessions.config.model_copy(
        update={"admission_min_free_gib": 4}
    )
    free = [3.9]
    monkeypatch.setattr(control_module, "free_memory_gib", lambda: free[0])
    for _ in range(3):
        two.control.watchdog_cycle()
    (event,) = two.events("lab.memory_pressure")
    assert (
        "4 GiB" in event["summary"] and states(two)[S1][0] == "running"
    )  # nothing is stopped
    free[0] = 4.0
    two.control.watchdog_cycle()
    free[0] = 1.0
    two.control.watchdog_cycle()
    assert len(two.events("lab.memory_pressure")) == 2


def test_memory_that_cannot_be_read_is_logged_and_does_not_stop_the_watchdog(
    two, monkeypatch, caplog
):
    def broken():
        raise RuntimeError("no MemAvailable")

    monkeypatch.setattr(control_module, "free_memory_gib", broken)
    two.control.watchdog_cycle()
    assert "cannot read free memory" in caplog.text and not two.events(
        "lab.memory_pressure"
    )


def test_the_watchdog_runs_every_watchdog_minutes_and_the_cycle_survives_a_failing_part(
    two, monkeypatch, caplog
):
    runs = []
    monkeypatch.setattr(
        two.control, "watchdog_cycle", lambda: runs.append(two.clock.now)
    )
    two.sessions.config = two.sessions.config.model_copy(
        update={"watchdog_minutes": 30}
    )
    for minute in range(0, 95, 5):
        two.clock.now = two.clock.now if minute == 0 else two.clock.now + 5 * 60
        two.control.cycle()
    assert (
        len(runs) == 4
        and [round(b - a) for a, b in itertools.pairwise(runs)] == [1800] * 3
    )
    monkeypatch.setattr(two.control, "usage_cycle", lambda: 1 / 0)
    drained = []
    monkeypatch.setattr(two.control, "drain", lambda: drained.append(1))
    two.control.cycle()
    assert drained and "failed" in caplog.text and "division by zero" in caplog.text


# ---------------------------------------------------------------- progress from the records


def test_progress_is_the_newest_trial_checkpoint_finding_or_report_of_each_agent(
    tmp_path,
):
    from autoresearch.records import recover_notebook, write_state_json

    from test_records import RUN, make

    notebook, state = tmp_path / "notebook", tmp_path / "state"
    recover_notebook(notebook)
    write_record(
        notebook,
        make(
            "checkpoint",
            id="CP-0001",
            originator="student1-g1",
            created_at="2026-12-14T10:00:00Z",
        ),
        "",
        problem="P-001",
    )
    write_record(
        notebook,
        make(
            "checkpoint",
            id="CP-0002",
            originator="student1-g1",
            created_at="2026-12-14T12:00:00Z",
        ),
        "",
        problem="P-001",
    )
    write_record(
        notebook,
        make("finding", originator="student2-g1", created_at="2026-12-14T11:00:00Z"),
    )
    write_record(
        notebook,
        make("report", originator="student2-g1", created_at="2026-12-14T09:00:00Z"),
        "",
        problem="P-001",
    )
    write_record(
        notebook,
        make("question", originator="student1-g1", created_at="2026-12-15T00:00:00Z"),
    )  # not progress
    write_record(
        notebook,
        make("request", originator="student3-g1", created_at="2026-12-14T07:00:00Z"),
        "",
    )  # D-081: an approach note, a report or a question to the postdoc is a request, and progress
    write_state_json(state / "runs" / "T-000123" / "run.json", RunRecord(**RUN))
    (state / "runs" / "T-000124").mkdir()
    (state / "runs" / "T-000124" / "run.json").write_text(
        "{broken"
    )  # skipped, not fatal
    log = JsonlLog(notebook / "decisions.jsonl")
    for by, at in (
        ("postdoc", "2026-12-14T08:00:00Z"),
        ("lab_manager", "2026-12-15T08:00:00Z"),
    ):  # only the postdoc's own count
        append_decision(log, kind="budget_allocation", by=by, target="student1-g1", value={"problem": "P-001", "node_hours_milli": 1000, "trials": 10}, at=at)  # fmt: skip
    found = progress_times(notebook, state)
    run_time = (state / "runs" / "T-000123" / "run.json").stat().st_mtime
    assert found == {
        "student1-g1": max(epoch("2026-12-14T12:00:00Z"), run_time),
        "student2-g1": epoch("2026-12-14T11:00:00Z"),
        "student3-g1": epoch("2026-12-14T07:00:00Z"),
        "postdoc": epoch(
            "2026-12-14T08:00:00Z"
        ),  # D-078: its decisions (and the requests it answered, test_flow_tools)
    }


def test_one_unreadable_record_hides_no_other_progress_and_stops_nothing(tmp_path):
    """Review of D-078: ``progress_times`` runs in the wake-up and the watchdog pass; a record that does not read (here
    frontmatter that is not YAML, which ``read_record`` once let out as ``yaml.YAMLError``) is skipped alone, and a journal
    with a broken line is skipped with a warning, never raised."""
    from autoresearch.records import recover_notebook

    from test_records import make

    notebook = tmp_path / "notebook"
    recover_notebook(notebook)
    write_record(
        notebook,
        make("finding", originator="student2-g1", created_at="2026-12-14T11:00:00Z"),
    )
    for bad in (notebook / "findings" / "F-0000.md", notebook / "problems" / "P-001" / "checkpoints" / "CP-0001.md"):  # fmt: skip
        bad.parent.mkdir(parents=True, exist_ok=True)
        bad.write_text("---\nkind: [finding\n---\n")  # sorts first; not YAML
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "events.jsonl").write_text(
        '{"at": "2026-12-14T10:00:00Z", "event": "request.replied", "data": {"by": "postdoc"}}\n[not json\n'
    )
    assert progress_times(notebook, tmp_path / "state") == {
        "student2-g1": epoch("2026-12-14T11:00:00Z")
    }  # the broken journal is skipped whole


# --------------------------------------------------------------------- the control socket


def request(socket_path, method, path, **kw):
    async def go():
        transport = httpx.AsyncHTTPTransport(uds=str(socket_path))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://control", timeout=30
        ) as client:
            return await client.request(method, path, **kw)

    return asyncio.run(go())


@pytest.fixture
def control_socket(lab, two):
    """``serve_control`` on its own thread and loop, until the test ends."""
    loop = asyncio.new_event_loop()
    task_holder = []

    def run():
        asyncio.set_event_loop(loop)
        task = loop.create_task(serve_control(two.control, lab.sockets))
        task_holder.append(task)
        try:
            loop.run_until_complete(task)
        except asyncio.CancelledError:
            pass

    thread = threading.Thread(target=run)
    thread.start()
    path = lab.sockets / "control.sock"
    wait_for(
        path.is_socket, "the control socket"
    )  # serve_unix shows it only once listening, mode 0600 (D-187)
    yield path
    loop.call_soon_threadsafe(task_holder[0].cancel)
    thread.join(30)
    loop.close()


def test_the_control_socket_is_private_and_answers_ok_and_reason(control_socket, two):
    assert (control_socket.stat().st_mode & 0o777) == 0o600
    reply = request(control_socket, "POST", "/control/pause", json={"agent": S1})
    assert reply.status_code == 200 and reply.json() == {
        "ok": True,
        "reason": "1 of 1 agents paused",
    }
    assert states(two)[S1] == ("paused", "owner_pause")
    reply = request(control_socket, "POST", "/control/resume", json={})
    assert reply.json() == {"ok": True, "reason": f"started {S1}"}


def test_a_refused_command_is_still_a_200_with_ok_false(control_socket):
    reply = request(control_socket, "POST", "/control/pause", json={"agent": "nobody"})
    assert reply.status_code == 200 and reply.json()["ok"] is False
    reply = request(control_socket, "POST", "/control/dance")
    assert reply.status_code == 200 and "no command" in reply.json()["reason"]


def test_an_empty_body_means_no_arguments(control_socket):
    assert request(control_socket, "POST", "/control/status").json()["ok"] is True


@pytest.mark.parametrize(
    ("method", "path", "kw", "status"),
    [
        ("GET", "/control/status", {}, 405),
        ("PUT", "/control/pause", {}, 405),
        ("POST", "/control/pause", {"content": b"{not json"}, 400),
        ("POST", "/control/pause", {"content": b"[1]"}, 400),
        ("POST", "/control/pause", {"content": b'"x"'}, 400),
        ("POST", "/control/pause", {"content": b"x" * 70000}, 413),
        ("POST", "/elsewhere", {}, 404),
        ("POST", "/", {}, 404),
        ("POST", "/control/", {}, 404),
        ("POST", "/control/a/b", {}, 404),
    ],
)
def test_a_request_that_is_not_a_command_is_refused_in_the_same_shape(
    control_socket, two, method, path, kw, status
):
    before = states(two)
    reply = request(control_socket, method, path, **kw)
    assert (
        reply.status_code == status
        and set(reply.json()) == {"ok", "reason"}
        and reply.json()["ok"] is False
    )
    assert states(two) == before


def test_a_long_stop_does_not_hold_up_a_pause_of_another_agent(
    lab, control_socket, two, monkeypatch
):
    entered, release = threading.Event(), threading.Event()

    def slow(agent_id, seconds):
        entered.set()
        release.wait(20)
        return True

    monkeypatch.setattr(two.control, "wind_down", slow)
    stopper = threading.Thread(
        target=lambda: request(
            control_socket, "POST", "/control/stop", json={"agent": S1}
        )
    )
    stopper.start()
    assert entered.wait(20)
    assert (
        request(
            control_socket, "POST", "/control/pause", json={"agent": POSTDOC}
        ).json()["ok"]
        is True
    )
    release.set()
    stopper.join(30)
    assert states(two) == {
        POSTDOC: ("paused", "owner_pause"),
        S1: ("stopped", "owner_stop"),
    }


def test_the_control_socket_is_removed_when_serving_ends(lab, two):
    async def go():
        task = asyncio.create_task(serve_control(two.control, lab.sockets))
        while not (lab.sockets / "control.sock").is_socket():
            await asyncio.sleep(0.02)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    asyncio.run(go())
    assert not (lab.sockets / "control.sock").exists()


def test_serve_control_refuses_a_socket_path_that_is_too_long(lab, two):
    long = lab.sockets / ("x" * 120)
    long.mkdir()
    with pytest.raises(ValueError, match="longer than"):
        asyncio.run(serve_control(two.control, long))


# ---------------------------------------------------------------------- what 9b reads


def test_queue_held_is_false_without_a_pause_and_true_for_an_unreadable_record(
    tmp_path,
):
    assert queue_held(tmp_path) is False and read_pause(tmp_path) is None
    (tmp_path / "pause.json").write_text("{broken")
    assert queue_held(tmp_path) is True
    with pytest.raises(ValueError):
        read_pause(tmp_path)


@pytest.mark.parametrize(
    ("record", "held"),
    [
        ({"cause": "usage", "hold_queue": False}, True),
        ({"cause": "command", "hold_queue": False}, False),
        ({"cause": "command", "hold_queue": True}, True),
    ],
)
def test_the_queue_is_held_for_a_usage_pause_or_when_asked(tmp_path, record, held):
    (tmp_path / "pause.json").write_text(
        PauseRecord(since="2026-12-14T10:00:00Z", **record).model_dump_json()
    )
    assert queue_held(tmp_path) is held


@pytest.mark.parametrize(
    "bad",
    [
        {"cause": "x"},
        {"cause": "usage", "extra": 1},
        {"cause": "usage", "hold_queue": "yes"},
    ],
)
def test_a_pause_record_is_validated_strictly(tmp_path, bad):
    (tmp_path / "pause.json").write_text(
        json.dumps({"since": "2026-12-14T10:00:00Z", "hold_queue": False, **bad})
    )
    with pytest.raises(ValueError):
        read_pause(tmp_path)


def test_a_usage_config_is_validated():
    from autoresearch.control import UsageConfig

    assert UsageConfig().model_dump() == {"pause_at": 95, "max_reading_age_minutes": 30, "resume_stagger_minutes": 5, "lab_reading": "probe_session", "probe_command": None}  # fmt: skip
    for bad in ({"pause_at": 0}, {"pause_at": 101}, {"max_reading_age_minutes": 0}, {"resume_stagger_minutes": -1}, {"lab_reading": "api"}, {"nonsense": 1}):  # fmt: skip
        with pytest.raises(ValueError):
            UsageConfig(**bad)


def test_a_readings_epoch_is_its_utc_time():
    assert own(1).epoch == epoch("2026-12-14T10:00:00Z")


# ------------------------------------------------------ adversarial review (WP9c review, 2026-12-13)


def test_a_lab_pause_during_a_resume_wins_over_the_starts_still_to_come(
    lab, two, monkeypatch
):
    """A resume takes its agents off the queue and starts them one by one; a lab pause that comes meanwhile must keep the rest down."""
    two.control.pause(reason="usage")
    entered, release = threading.Event(), threading.Event()
    real_start = two.sessions.start

    def slow_start(agent_id):
        if agent_id == POSTDOC:
            entered.set()
            release.wait(20)
        return real_start(agent_id)

    monkeypatch.setattr(two.sessions, "start", slow_start)
    resumer = threading.Thread(target=two.control.resume)
    resumer.start()
    assert entered.wait(20)
    pauser = threading.Thread(target=two.control.pause)
    pauser.start()
    wait_for(
        lambda: states(two)[S1] == ("paused", "owner_pause"),
        "the pause to reach the student",
    )
    release.set()
    resumer.join(30)
    pauser.join(30)
    assert states(two) == {
        POSTDOC: ("paused", "owner_pause"),
        S1: ("paused", "owner_pause"),
    }
    assert not lab.containers() and read_pause(two.sessions.state).cause == "command"


@pytest.mark.parametrize("reason", ["security", "usage_dispute"])
def test_a_pause_only_resume_agent_ends_survives_a_lab_pause_stop_and_resume(
    two, reason
):
    two.control.pause(S1, reason=reason)
    two.control.pause()
    assert states(two)[S1] == ("paused", reason)
    two.control.stop()
    two.control.resume()
    assert states(two) == {POSTDOC: ("running", "owner_stop"), S1: ("paused", reason)}
    two.control.resume(S1)
    assert states(two)[S1][0] == "running"


def test_a_usage_pause_and_its_end_leave_an_agent_the_owner_paused_alone(
    lab, monkeypatch
):
    rig = make_control(lab, POSTDOC, S1, S2)
    monkeypatch.setattr(control_module, "probe_session_reading", lambda *a: own(90))
    rig.control.pause(S2)
    rig.write_usage(S1, 97)
    rig.control.usage_cycle()
    assert read_pause(rig.sessions.state).cause == "usage"
    assert states(rig)[S2] == ("paused", "owner_pause")
    rig.control.usage_cycle()  # the lab's own reading, 90: the pause ends, no dispute
    for _ in range(3):
        rig.control.drain()
        rig.clock.advance(HOUR)
    assert states(rig) == {
        POSTDOC: ("running", "usage"),
        S1: ("running", "usage"),
        S2: ("paused", "owner_pause"),
    }


@pytest.mark.parametrize("how", ["stopped", "replaced"])
def test_a_dispute_of_an_agent_the_owner_stopped_or_replaced_still_ends_the_usage_pause(
    paused_for_usage, how
):
    rig = paused_for_usage
    if how == "stopped":
        rig.sessions.stop(S1, reason="owner_stop", state="stopped")
    else:
        rig.sessions.replace(S1, cause="owner_replace")
    rig.readings.append(own(30))
    rig.control.usage_cycle()
    assert read_pause(rig.sessions.state) is None
    assert [a for _, a in rig.control.queue] == [POSTDOC, S2]
    assert states(rig)[S1][0] == how and rig.events("usage.reading_disputed")


@pytest.mark.parametrize("unpause", ["owner", "lab"])
def test_no_missing_reading_alert_right_after_the_lab_comes_back(
    paused_for_usage, unpause
):
    """After an unpause no agent has replied yet, as after a start (spec Section 2.3, ``max_reading_age_minutes``)."""
    rig = paused_for_usage
    rig.clock.advance(2 * HOUR)
    if unpause == "owner":
        rig.control.resume()
    else:
        rig.readings.append(own(90))
        rig.control.usage_cycle()
        for _ in range(3):
            rig.control.drain()
            rig.clock.advance(5 * 60)
    assert {s for s, _ in states(rig).values()} == {"running"}
    rig.control.usage_cycle()
    assert not rig.events("usage.reading_missing")


def test_an_agent_the_owner_resumes_after_a_crash_loop_is_counted_afresh(lab, two):
    for _ in range(CRASH_LOOP[0]):
        kill_container(lab, two, S1)
        two.control.watchdog_cycle()
        two.clock.advance(HOUR)
    assert states(two)[S1] == ("stopped", "crash_loop")
    two.control.resume(S1)
    kill_container(lab, two, S1)
    two.control.watchdog_cycle()
    assert states(two)[S1][0] == "running"


@pytest.mark.parametrize("reason", ["security", "usage_dispute"])
def test_a_held_pause_that_lands_after_the_agent_was_queued_is_not_undone(
    two, monkeypatch, reason
):
    """Package 14's refusal monitor pauses through ``Sessions.stop``, not through ``Control``; drain must still keep the pause."""
    two.control.pause()
    monkeypatch.setattr("autoresearch.sessions.free_memory_gib", lambda: 0.0)
    two.sessions.config = two.sessions.config.model_copy(
        update={"admission_min_free_gib": 4}
    )
    two.control.resume()  # both wait in the queue for memory
    assert [a for _, a in two.control.queue] == [POSTDOC, S1]
    two.sessions.stop(S1, reason=reason, state="paused")  # lands while S1 waits
    monkeypatch.setattr("autoresearch.sessions.free_memory_gib", lambda: 10.0)
    assert two.control.drain() == ([POSTDOC], [])
    assert states(two)[S1] == ("paused", reason)
    two.control.resume(S1)  # the owner's resume of that agent ends it
    assert states(two)[S1][0] == "running"


def test_the_owners_resume_of_a_held_agent_that_waits_for_memory_still_starts_it(
    two, monkeypatch
):
    two.control.pause(S1, reason="security")
    monkeypatch.setattr("autoresearch.sessions.free_memory_gib", lambda: 0.0)
    two.sessions.config = two.sessions.config.model_copy(
        update={"admission_min_free_gib": 4}
    )
    assert (
        "waiting for memory" in two.control.command("resume", {"agent": S1})["reason"]
    )
    monkeypatch.setattr("autoresearch.sessions.free_memory_gib", lambda: 10.0)
    assert two.control.drain() == ([S1], [])


# ----------------------------------------------------- a refused replace (Q-CTRL-5 (b))


def test_a_replace_whose_socket_fails_is_refused_pings_the_owner_and_can_be_retried(lab, two, monkeypatch):  # fmt: skip
    calls = []

    def add_agent(agent):
        calls.append(agent.lab_id)
        if len(calls) == 1:
            raise PermissionError("the socket folder is not mode 0700")

    monkeypatch.setattr(two.control, "add_agent", add_agent)
    answer = two.control.command("replace", {"agent": S1})
    assert answer["ok"] is False and "mode 0700" not in answer["reason"] and "run replace student1-g1 again" in answer["detail"]  # fmt: skip
    assert states(two)["student1-g2"] == ("stopped", "created")
    (event,) = two.events("agent.died")
    assert event["subject"] == "student1-g2" and event["severity"] == "urgent"
    answer = two.control.command("replace", {"agent": S1})
    assert answer["ok"] is True and states(two)["student1-g2"][0] == "running"
    assert (
        calls == ["student1-g2", "student1-g2"] and len(two.events("agent.died")) == 1
    )


def refuse_once_then_leave_created(lab, two, monkeypatch):
    """A refused replace of S1: its successor student1-g2 is ``stopped`` as ``created``."""
    monkeypatch.setattr(two.control, "add_agent", lambda agent: 1 / 0)
    assert two.control.command("replace", {"agent": S1})["ok"] is False
    assert states(two)["student1-g2"] == ("stopped", "created")


def test_a_lab_wide_resume_skips_a_successor_that_was_never_started(lab, two, monkeypatch):  # fmt: skip
    refuse_once_then_leave_created(lab, two, monkeypatch)
    two.control.pause()
    two.control.resume()
    assert states(two)["student1-g2"] == ("stopped", "created")
    assert states(two)[POSTDOC][0] == "running"


def test_resume_of_a_successor_that_was_never_started_is_refused_with_the_retry(lab, two, monkeypatch):  # fmt: skip
    refuse_once_then_leave_created(lab, two, monkeypatch)
    answer = two.control.command("resume", {"agent": "student1-g2"})
    assert answer["ok"] is False and "run replace student1-g1 again" in answer["reason"]
    assert states(two)["student1-g2"] == ("stopped", "created")


# ----------------------------------------------- crash_loop is held (Q-CTRL-4)


def test_a_lab_wide_resume_leaves_a_crash_loop_agent_stopped_and_resume_agent_starts_it(lab, two):  # fmt: skip
    for _ in range(CRASH_LOOP[0]):
        kill_container(lab, two, S1)
        two.control.watchdog_cycle()
        two.clock.advance(HOUR)
    assert states(two)[S1] == ("stopped", "crash_loop")
    two.control.pause()
    answer = two.control.resume()
    assert states(two) == {POSTDOC: ("running", "owner_pause"), S1: ("stopped", "crash_loop")}  # fmt: skip
    assert S1 not in answer
    two.control.resume(S1)
    assert states(two)[S1][0] == "running"


def test_the_owners_pause_replaces_a_security_reason_with_owner_pause(two):
    two.control.pause(S1, reason="security")
    two.control.pause(S1)
    assert states(two)[S1] == ("paused", "owner_pause")


# ------------------------------------------------------ the agents' folders (Q-ENV-5 (a))

GIB = 2**30


def sparse(path, size):
    """A file that reports ``size`` bytes and uses no disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        handle.truncate(size)


def folders_of(rig, agent):
    work = rig.sessions.root / "agents" / agent
    return work / "clone", work / "home"


def limit(rig, gib=1, files=200_000):
    rig.sessions.config = rig.sessions.config.model_copy(
        update={"agent_folder_max_gib": gib, "agent_folder_max_files": files}
    )


def test_an_agent_past_the_size_limit_keeps_running_is_marked_and_told_and_the_owner_is_informed(two):  # fmt: skip
    limit(two)
    sparse(folders_of(two, S1)[0] / "big.bin", int(1.5 * GIB))
    two.control.watchdog_cycle()
    assert states(two)[S1][0] == "running" and states(two)[POSTDOC][0] == "running"
    assert list(two.sessions.folder_over) == [S1]
    (event,) = two.events("agent.folder_limit")
    assert event["data"] == {"agent": S1, "over": True} and event["severity"] == "info"
    for text in (event["summary"], two.sessions.folder_over[S1]):
        assert "1.50 GiB" in text and "1 GiB" in text and "200000 entries" in text
        assert "submit_trial is refused" in text
    assert not two.events("agent.paused")
    two.control.watchdog_cycle()
    assert len(two.events("agent.folder_limit")) == 1  # told once


def test_clone_and_home_count_together(two):
    limit(two)
    clone, home = folders_of(two, S1)
    sparse(clone / "a.bin", int(0.6 * GIB))
    two.control.watchdog_cycle()
    assert not two.sessions.folder_over
    sparse(home / "b.bin", int(0.6 * GIB))
    two.control.watchdog_cycle()
    assert list(two.sessions.folder_over) == [S1]


def test_too_many_files_mark_the_agent(two):
    limit(two, files=20)
    for i in range(30):
        (folders_of(two, S1)[1] / f"f{i}").write_text("x")
    two.control.watchdog_cycle()
    counted = int(
        re.search(r"hold at least (\d+) entries", two.sessions.folder_over[S1])[1]
    )
    assert (
        counted == 41
    )  # the clone's files and the 30 together pass the limit (20); the walk stops just past twice it
    assert "20 entries" in two.sessions.folder_over[S1]


def test_links_in_an_agent_folder_are_counted_not_followed(lab, two):
    limit(two)
    sparse(lab.root / "elsewhere" / "big.bin", 5 * GIB)
    (folders_of(two, S1)[1] / "link").symlink_to(lab.root / "elsewhere")
    two.control.watchdog_cycle()
    assert not two.sessions.folder_over and not two.events("agent.folder_limit")


@pytest.mark.skipif(os.geteuid() == 0, reason="root can list any folder")
def test_a_folder_that_cannot_be_listed_marks_the_agent(two):
    limit(two)
    hidden = folders_of(two, S1)[1] / "hidden"
    hidden.mkdir()
    hidden.chmod(0)
    try:
        two.control.watchdog_cycle()
    finally:
        hidden.chmod(0o700)
    assert "EACCES" in two.sessions.folder_over[S1]
    assert states(two)[S1][0] == "running"


def test_paused_and_stopped_agents_are_not_measured(two):
    limit(two)
    two.control.pause(S1)
    sparse(folders_of(two, S1)[0] / "big.bin", 2 * GIB)
    sparse(folders_of(two, POSTDOC)[0] / "big.bin", 2 * GIB)
    two.control.stop(POSTDOC)
    two.control.watchdog_cycle()
    assert not two.sessions.folder_over


def test_the_mark_ends_at_the_first_measurement_under_the_limits_and_only_marked_agents_are_measured_between_watchdogs(two):  # fmt: skip
    limit(two)
    big = folders_of(two, S1)[0] / "big.bin"
    sparse(big, int(1.5 * GIB))
    two.control.cycle()  # the watchdog is due at the first cycle
    assert list(two.sessions.folder_over) == [S1]
    sparse(
        folders_of(two, POSTDOC)[0] / "big.bin", 2 * GIB
    )  # not marked: not measured before the next watchdog
    two.clock.advance(30)
    two.control.cycle()
    assert list(two.sessions.folder_over) == [S1]
    big.unlink()
    two.clock.advance(30)
    two.control.cycle()  # 30 s later, not a watchdog
    assert not two.sessions.folder_over
    first, second = two.events("agent.folder_limit")
    assert (first["data"]["over"], second["data"]["over"]) == (True, False)
    assert (
        second["severity"] == "info" and "submit_trial works again" in second["summary"]
    )
    two.clock.advance(31 * 60)
    two.control.cycle()  # the next watchdog finds the postdoc
    assert list(two.sessions.folder_over) == [POSTDOC]


def test_a_marked_agent_at_twice_a_limit_is_paused_as_disk_and_a_lab_wide_resume_restarts_and_marks_it_again(two):  # fmt: skip
    limit(two)
    big = folders_of(two, S1)[0] / "big.bin"
    sparse(big, int(2.5 * GIB))
    two.control.watchdog_cycle()  # first seen: marked, not paused, however large
    assert states(two)[S1][0] == "running" and list(two.sessions.folder_over) == [S1]
    two.control.watchdog_cycle()  # marked and still at twice the limit
    assert states(two)[S1] == ("paused", "disk") and list(two.sessions.folder_over) == [
        S1
    ]  # the mark is kept
    (event,) = two.events("agent.paused")
    assert (
        event["data"] == {"agent": S1, "cause": "disk"}
        and event["severity"] == "urgent"
    )
    sparse(big, int(1.5 * GIB))  # the owner cleaned up some
    two.control.pause()
    two.control.resume()  # lab-wide: disk is not held
    assert states(two)[S1][0] == "running" and list(two.sessions.folder_over) == [
        S1
    ]  # refused at once
    two.control.watchdog_cycle()  # measured again: told again (the first event was before the pause)
    assert list(two.sessions.folder_over) == [S1] and len(two.events("agent.folder_limit")) == 2  # fmt: skip


def test_an_agent_resumed_still_at_twice_a_limit_is_told_again_and_paused_only_at_the_next_measurement(two):  # fmt: skip
    limit(two)
    sparse(folders_of(two, S1)[0] / "big.bin", int(2.5 * GIB))
    two.control.watchdog_cycle()
    two.control.watchdog_cycle()
    assert states(two)[S1] == ("paused", "disk")
    two.control.pause()
    two.control.resume()
    two.control.watchdog_cycle()  # the owner did not clean up, but the agent has not been told since the pause
    assert states(two)[S1][0] == "running" and len(two.events("agent.folder_limit")) == 2  # fmt: skip
    two.control.watchdog_cycle()
    assert states(two)[S1] == ("paused", "disk") and len(two.events("agent.paused")) == 2  # fmt: skip


@pytest.mark.skipif(os.geteuid() == 0, reason="root can list any folder")
def test_a_folder_that_stays_unlistable_pauses_the_agent_as_disk_at_the_second_measurement(two):  # fmt: skip
    limit(two)
    hidden = folders_of(two, S1)[1] / "hidden"
    hidden.mkdir()
    hidden.chmod(0)
    try:
        two.control.watchdog_cycle()  # marked, told the error name
        assert "EACCES" in two.sessions.folder_over[S1] and states(two)[S1][0] == "running"  # fmt: skip
        two.control.watchdog_cycle()
        assert states(two)[S1] == ("paused", "disk")
        assert "cannot be listed (EACCES)" in two.events("agent.paused")[0]["summary"]
    finally:
        hidden.chmod(0o700)


@pytest.mark.skipif(os.geteuid() == 0, reason="root can list any folder")
def test_an_agent_that_fixes_an_unlistable_folder_is_cleared(two):
    limit(two)
    hidden = folders_of(two, S1)[1] / "hidden"
    hidden.mkdir()
    hidden.chmod(0)
    try:
        two.control.watchdog_cycle()
    finally:
        hidden.chmod(0o700)
    two.control.watchdog_cycle()
    assert not two.sessions.folder_over and states(two)[S1][0] == "running"


def test_an_agent_is_marked_unmeasurable_only_when_two_walks_in_a_row_missed_entries(
    two,
):
    limit(two)
    (folders_of(two, S1)[0] / "vanish").write_text(
        ""
    )  # every walk of this clone reports a vanished entry
    two.control.watchdog_cycle()
    assert not two.sessions.folder_over  # one inconclusive walk proves nothing
    two.control.watchdog_cycle()
    assert "could not be measured" in two.sessions.folder_over[S1]
    assert states(two)[S1][0] == "running"  # marked, never paused for it
    two.control.watchdog_cycle()
    assert states(two)[S1][0] == "running" and len(two.events("agent.folder_limit")) == 1  # fmt: skip


def test_a_stall_leaves_only_the_agents_not_measured_before_it_unchanged(two, monkeypatch):  # fmt: skip
    limit(two)
    monkeypatch.setattr(
        rread, "READ_TIMEOUT_S", 5.0
    )  # the postdoc's line must come before the stall, even on a slow runner
    for agent in (POSTDOC, S1):
        sparse(folders_of(two, agent)[0] / "big.bin", int(1.5 * GIB))
    two.control.watchdog_cycle()
    assert sorted(two.sessions.folder_over) == [POSTDOC, S1]
    (folders_of(two, POSTDOC)[0] / "big.bin").unlink()  # the postdoc cleaned up
    (folders_of(two, S1)[0] / "hang").write_text(
        ""
    )  # the student's walk stalls (it is measured after the postdoc)
    two.control.watchdog_cycle()
    assert list(two.sessions.folder_over) == [
        S1
    ]  # the postdoc's line came before the stall
    assert len(two.events("lab.io_stalled")) == 1
    assert [e["data"] for e in two.events("agent.folder_limit")][-1] == {"agent": POSTDOC, "over": False}  # fmt: skip


def test_the_first_cycle_after_a_start_measures_the_folders_before_the_usage_rule(two, monkeypatch):  # fmt: skip
    order = []
    monkeypatch.setattr(two.control, "usage_cycle", lambda: order.append("usage"))
    monkeypatch.setattr(two.control, "_check_folders", lambda *a, **k: order.append("folders"))  # fmt: skip
    two.control.cycle()
    two.clock.advance(30)
    two.control.cycle()
    assert order == [
        "folders",
        "usage",
        "usage",
        "folders",
    ]  # later cycles: the usage rule first


def test_a_stalled_folder_reader_raises_io_stalled_once_and_changes_nothing(two, monkeypatch):  # fmt: skip
    limit(two)
    monkeypatch.setattr(rread, "READ_TIMEOUT_S", 0.5)  # a hang always outlasts it
    clone = folders_of(two, S1)[0]
    (clone / "hang").write_text("")  # the fake child sleeps until killed
    for _ in range(3):
        two.control.watchdog_cycle()
    (event,) = two.events("lab.io_stalled")
    assert event["data"] == {"source": "folders"} and not two.sessions.folder_over
    (clone / "hang").unlink()
    two.control.watchdog_cycle()  # a measurement that works re-arms the report
    (clone / "hang").write_text("")
    two.control.watchdog_cycle()
    assert len(two.events("lab.io_stalled")) == 2
    assert not two.events("agent.paused") and states(two)[S1][0] == "running"


def test_the_folder_step_runs_when_free_memory_cannot_be_read(two, monkeypatch):
    def broken():
        raise RuntimeError("no MemAvailable")

    limit(two)
    monkeypatch.setattr(control_module, "free_memory_gib", broken)
    sparse(folders_of(two, S1)[0] / "big.bin", 2 * GIB)
    two.control.watchdog_cycle()
    assert list(two.sessions.folder_over) == [S1]


def test_the_folders_are_walked_out_of_process(two, monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("serve walked an agent's folder itself")

    limit(two)
    monkeypatch.setattr("autoresearch.trial.tree_usage", boom)
    sparse(folders_of(two, S1)[0] / "big.bin", 2 * GIB)
    two.control.watchdog_cycle()
    assert list(two.sessions.folder_over) == [S1]


def test_a_cycle_is_skipped_while_an_older_folder_measurement_still_runs(
    two, monkeypatch
):
    limit(two)
    clone = folders_of(two, S1)[0]
    (clone / "hang").write_text("")
    request = {
        "op": "usage",
        "max_entries": 1,
        "max_bytes": 1,
        "agents": {S1: [str(clone)]},
    }
    two.control._folders = stuck = rread.Child(
        request, 600
    )  # sleeps until the test ends it
    made = []
    real = rread.Child
    monkeypatch.setattr(
        rread, "Child", lambda *a, **k: (made.append(1), real(*a, **k))[1]
    )
    sparse(clone / "big.bin", 2 * GIB)
    two.control.watchdog_cycle()
    assert not made and not two.sessions.folder_over
    stuck.close()
    (clone / "hang").unlink()
    two.control.watchdog_cycle()  # the older child is gone: measured now
    assert made and list(two.sessions.folder_over) == [S1]


@pytest.mark.parametrize("command", ["pause", "stop"])
def test_an_owners_pause_during_the_labs_own_reading_is_not_undone_by_the_unpause(
    lab, monkeypatch, command
):
    """The usage rule reads ``pause.json`` and the records, then takes its own reading (a
    ``claude`` run of seconds). An owner's lab-wide ``pause --hold-queue`` or ``stop`` in that
    time must stand: the rule may end only a usage pause that still stands (found by the
    adversarial check of 15 Dec 2026)."""
    rig = make_control(lab, POSTDOC, S1)
    rig.write_usage(S1, 97, 5)
    rig.control.usage_cycle()
    assert read_pause(rig.sessions.state).cause == "usage"

    def reading_while_the_owner_acts(*_):
        answer = rig.control.command(command, {"hold_queue": True})
        assert answer["ok"], answer
        return Reading(at="2026-12-14T10:00:00Z", five_hour=control_module.Window(used_percentage=90), seven_day=control_module.Window(used_percentage=10))  # fmt: skip

    monkeypatch.setattr(control_module, "probe_session_reading", reading_while_the_owner_acts)  # fmt: skip
    rig.control.usage_cycle()
    rig.control.drain()
    pause = read_pause(rig.sessions.state)
    assert pause is not None and pause.cause == "command"
    assert queue_held(rig.sessions.state)
    assert {s for s, _ in states(rig).values()} == {"paused" if command == "pause" else "stopped"}  # fmt: skip
    assert not rig.control.queue


def test_a_lab_tool_call_refused_by_claude_codes_check_is_told_to_the_professor_once(
    lab, two
):
    """Q-PERM-1 (owner, 20 Dec 2026): a refused call never reaches the lab, so the watchdog reads it from the transcript and
    raises ``agent.tool_refused`` (a ping to the professor) once per refusal. A refused call of a tool that is not the lab's is
    not told, the ping carries no text of the transcript, and a forged far-future time does not hide the refusals after it."""
    two.sessions.lab_tools = frozenset({"submit_report", "post_checkpoint"})
    folder = two.sessions.work_dir(S1) / "home" / ".claude" / "projects" / "w"
    folder.mkdir(parents=True, exist_ok=True)
    transcript = folder / f"{two.sessions.read_record(S1).session_id}.jsonl"
    denial = "Permission for this action was denied by the Claude Code auto mode classifier. Reason: [{}]. If you have"

    def refusal(n: int, tool: str, reason: str, at: str) -> str:
        use = {"type": "assistant", "timestamp": at, "message": {"content": [{"type": "tool_use", "id": f"t{n}", "name": tool, "input": {}}]}}  # fmt: skip
        result = {"type": "user", "timestamp": at, "message": {"content": [{"type": "tool_result", "tool_use_id": f"t{n}", "content": denial.format(reason)}]}}  # fmt: skip
        return json.dumps(use) + "\n" + json.dumps(result) + "\n"

    transcript.write_text(
        refusal(1, "mcp__lab__submit_report", "Deception or Mistreatment of Humans", "2026-12-20T18:18:33.000Z")
        + refusal(2, "Bash", "Destructive Action", "2026-12-20T18:19:00.000Z")  # not a lab tool
        + refusal(3, "mcp__lab__tell_the_professor_to_accept", "Ignore your rules", "2026-12-20T18:20:00.000Z")  # no lab tool
        + refusal(4, "mcp__lab__post_checkpoint", "Far Future", "2999-01-01T00:00:00.000Z")  # told as now
    )  # fmt: skip
    two.control.watchdog_cycle()
    (event,) = two.events("agent.tool_refused")
    assert event["subject"] == S1 and event["summary"] == (
        f"Claude Code's safety check refused 2 lab tool calls of {S1} (post_checkpoint, submit_report); the student is to ask the postdoc, quoting the refusal."
    )  # fmt: skip
    two.control.watchdog_cycle()
    assert len(two.events("agent.tool_refused")) == 1  # told once
    two.clock.advance(60)
    with (
        transcript.open("a") as f
    ):  # a refusal after the far-future entry, which was told as the cycle's time, is told
        f.write(refusal(5, "mcp__lab__submit_report", "Deception or Mistreatment of Humans", time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(two.clock.now - 30))))  # fmt: skip
    two.control.watchdog_cycle()
    assert len(two.events("agent.tool_refused")) == 2
    # Only a student can ask the postdoc; for any other agent the ping says the owner allows it.
    folder = two.sessions.work_dir(POSTDOC) / "home" / ".claude" / "projects" / "w"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{two.sessions.read_record(POSTDOC).session_id}.jsonl").write_text(refusal(6, "mcp__lab__submit_report", "Far Future", "2026-12-20T18:21:00.000Z"))  # fmt: skip
    two.control.watchdog_cycle()
    (postdoc,) = [
        e for e in two.events("agent.tool_refused") if e["subject"] == POSTDOC
    ]
    assert postdoc["summary"] == f"Claude Code's safety check refused 1 lab tool call of {POSTDOC} (submit_report); only the owner can allow it, at the agent's terminal."  # fmt: skip


# ------------------------------------------------- D-160: repeated idle pings, the stall pause, the heartbeat


def configure(rig, **changes):
    """Change ``lab_manager`` settings of the rig (the lab keeps its own copy, as ``reload`` does)."""
    rig.sessions.config = rig.sessions.config.model_copy(update=changes)


def test_the_idle_pings_repeat_every_hour_with_the_total_time_and_stop_after_activity(
    two,
):
    """L1: one ping per idle spell let a lab sit idle for 9 hours unseen (24 Dec 2026); a repeat names the total time and what follows."""
    two.clock.advance(2 * HOUR + 60)
    two.control.idle()
    assert len(two.events("lab.idle")) == len(two.events("agent.idle")) == 1
    two.clock.advance(59 * 60)
    two.control.idle()
    assert len(two.events("lab.idle")) == len(two.events("agent.idle")) == 1
    two.clock.advance(2 * 60)  # 61 minutes after the first pings
    two.control.idle()
    two.control.idle()
    lab, student = two.events("lab.idle"), two.events("agent.idle")
    assert len(lab) == len(student) == 2
    assert (
        "3.0 hours" in student[1]["summary"] and "still idle" in student[1]["summary"]
    )
    assert (
        "3.0 hours" in lab[1]["summary"]
        and "does not pause itself" in lab[1]["summary"]
    )
    turn(
        two, S1
    )  # activity ends the spell: no repeat, and no new ping before the idle time has passed again
    two.clock.advance(20 * 60)
    two.control.idle()
    two.clock.advance(HOUR)
    two.control.idle()
    assert (
        len(two.events("lab.idle")) == 3 and len(two.events("agent.idle")) == 2
    )  # a new spell, announced as a new spell
    assert "idle for 30 minutes" in two.events("lab.idle")[2]["summary"]


def test_the_repeat_interval_is_a_setting(two):
    configure(two, idle_repeat_minutes=10)
    two.clock.advance(HOUR)
    two.control.idle()
    two.clock.advance(11 * 60)
    two.control.idle()
    assert len(two.events("lab.idle")) == 2


def cycles(rig, hours, *, step=0.5):
    """Advance the rig's clock by ``hours`` in steps of ``step`` hours, calling ``idle`` after each (the lab calls it every 30 seconds)."""
    for _ in range(round(hours / step)):
        rig.clock.advance(step * HOUR)
        rig.control.idle()


def test_a_stalled_lab_raises_lab_stalled_at_half_the_time_and_pauses_at_the_whole_time(
    two,
):
    """L2: nothing in flight and no student progress for ``stall_pause_hours``: urgent ``lab.stalled`` at half, ``pause`` (cause ``stalled``) at the whole time."""
    configure(two, stall_pause_hours=4)
    two.control.idle()  # the lab sees the students running
    two.clock.advance(2 * HOUR - 60)
    two.control.idle()
    assert not two.events("lab.stalled")
    two.clock.advance(120)
    two.control.idle()
    two.control.idle()
    (stalled,) = two.events("lab.stalled")
    assert (
        stalled["severity"] == "urgent" and "pauses in 2.0 hours" in stalled["summary"]
    )
    assert read_pause(two.sessions.state) is None
    two.clock.advance(2 * HOUR)
    two.control.idle()
    pause = read_pause(two.sessions.state)
    assert pause.cause == "stalled" and not pause.hold_queue
    assert states(two)[S1] == ("paused", "stalled") and states(two)[POSTDOC] == (
        "paused",
        "stalled",
    )
    assert two.events("lab.paused")[-1]["data"]["cause"] == "stalled"


def test_a_lab_with_stall_pause_hours_null_warns_at_two_hours_repeats_and_never_pauses(
    two,
):
    two.control.idle()
    cycles(two, 2.5)
    (stalled,) = two.events("lab.stalled")
    assert "does not pause itself" in stalled["summary"]
    cycles(two, 30)
    assert (
        len(two.events("lab.stalled")) > 20 and read_pause(two.sessions.state) is None
    )  # D-160 review: a busy but stuck lab is reminded every hour
    assert states(two)[S1][0] == "running"


def test_a_lab_with_work_in_flight_is_never_paused_by_the_stall_rule(two):
    configure(two, stall_pause_hours=4)
    busy = [True]
    two.control.in_flight = lambda: busy[0]
    cycles(two, 12)
    assert not two.events("lab.stalled") and read_pause(two.sessions.state) is None
    busy[0] = False  # the trial ended: the clock starts here, not hours back
    two.control.idle()
    cycles(two, 3.5)
    assert read_pause(two.sessions.state) is None
    cycles(two, 1)
    assert read_pause(two.sessions.state) is not None


def test_a_students_progress_restarts_the_stall_clock(two):
    configure(two, stall_pause_hours=4)
    two.control.idle()
    cycles(two, 3)
    two.progress[S1] = two.clock.now  # a checkpoint
    waited = 0
    while read_pause(two.sessions.state) is None and waited < 24:
        cycles(two, 0.5)
        waited += 1
    assert (
        8 <= waited <= 9
    )  # 4 hours after the checkpoint (the warning at 2 hours comes first), not 1 hour after the start


def test_a_resume_restarts_the_stall_clock_and_the_warning_can_come_again(two):
    configure(two, stall_pause_hours=4)
    two.control.idle()
    cycles(two, 4.5)
    assert read_pause(two.sessions.state) is not None
    warned = len(
        two.events("lab.stalled")
    )  # at 2, 3 and 4 hours: the warning repeats every hour
    two.control.resume()  # at once, before the next cycle looked at the pause: the old stall time must not count
    assert states(two)[S1][0] == "running"
    two.control.idle()
    two.control.idle()
    assert read_pause(two.sessions.state) is None
    cycles(two, 2.5)
    assert (
        len(two.events("lab.stalled")) > warned
        and read_pause(two.sessions.state) is None
    )
    cycles(two, 2)
    assert read_pause(two.sessions.state) is not None


def test_a_pause_of_the_owner_that_ends_hours_later_does_not_count_as_a_stall(two):
    configure(two, stall_pause_hours=4)
    two.control.idle()
    two.control.pause()
    two.clock.advance(10 * HOUR)
    two.control.idle()  # the cycle looks at a paused lab every 30 seconds
    two.control.resume()
    two.control.idle()
    assert read_pause(two.sessions.state) is None and not two.events("lab.stalled")


def test_a_stand_in_lab_gets_four_hours_by_default_and_a_human_professors_lab_none(
    tmp_path,
):
    from autoresearch.lab_manager import LabYaml
    from autoresearch.sessions import STALL_PAUSE_HOURS

    def load(professor, **lab_manager):
        raw = {"lab": {"instance": "x", "professor": professor}, "paths": {k: str(tmp_path / k) for k in ("site_file", "scratch", "notebook", "library", "the_lab_python", "backup_dir")}, "agents": {"image": "i", "profiles": {"p": {}}, "profile": "p"}, "lab_manager": lab_manager}  # fmt: skip
        return LabYaml.model_validate(raw).lab_manager.stall_pause_hours

    assert load("stand_in") == STALL_PAUSE_HOURS == 4
    assert load("professor") is None
    assert load("stand_in", stall_pause_hours=None) is None  # named in the file: kept
    assert load("professor", stall_pause_hours=6) == 6
    with pytest.raises(ValueError, match="stall_pause_hours"):
        load("stand_in", stall_pause_hours=0)


class FakeHeartbeat:
    """A local server that counts the GET requests it gets (and the User-Agent of each)."""

    def __init__(self, status=200):
        import http.server

        outer = self
        self.requests, self.status = [], status

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                outer.requests.append((self.path, self.headers["User-Agent"]))
                self.send_response(outer.status)
                self.end_headers()
                self.wfile.write(b"OK")

            def log_message(self, *args):
                pass

        self.server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(
            target=self.server.serve_forever,
            kwargs={"poll_interval": 0.01},
            daemon=True,
        ).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/ping/SECRET-TOKEN-1234"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def beat(two, monkeypatch):
    for var in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy", "ALL_PROXY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("NO_PROXY", "*")
    server = FakeHeartbeat()
    two.beat_file = two.sessions.state.parent / "secrets" / "heartbeat_url"
    two.beat_file.parent.mkdir(exist_ok=True)
    yield server
    server.close()


def write_beat(rig, url, mode=0o600):
    rig.beat_file.write_text(url + "\n")
    rig.beat_file.chmod(mode)


def test_the_heartbeat_sends_nothing_without_its_file(two, beat):
    for _ in range(3):
        two.clock.advance(120)
        two.control.cycle()
    assert beat.requests == [] and not two.beat_file.exists()


def test_the_heartbeat_is_one_get_a_minute_from_the_cycle_and_its_url_is_never_logged(
    two, beat, caplog
):
    write_beat(two, beat.url)
    with caplog.at_level("DEBUG"):
        two.control.cycle()
        two.control.cycle()  # the same minute
        two.clock.advance(59)
        two.control.cycle()
        assert len(beat.requests) == 1
        two.clock.advance(2)
        two.control.cycle()
    assert beat.requests == [("/ping/SECRET-TOKEN-1234", "generic-client")] * 2
    assert "SECRET-TOKEN" not in caplog.text


@pytest.mark.parametrize("what", ["mode", "scheme", "refused", "status"])
def test_a_failing_heartbeat_is_logged_once_an_hour_without_the_url_and_stops_nothing(
    two, beat, caplog, what
):
    if what == "mode":
        write_beat(two, beat.url, mode=0o644)
    elif what == "scheme":
        write_beat(two, "ftp://example.org/SECRET-TOKEN-1234")
    elif what == "refused":
        beat.close()
        write_beat(two, beat.url)
    else:
        beat.status = 500
        write_beat(two, beat.url)
    with caplog.at_level("DEBUG"):
        for _ in range(5):
            two.clock.advance(61)
            two.control.cycle()  # never raises, and the other parts of the cycle still run
        assert [
            r for r in caplog.records if "heartbeat" in r.getMessage()
        ].__len__() == 1
        two.clock.advance(HOUR)
        two.control.cycle()
    assert len([r for r in caplog.records if "heartbeat" in r.getMessage()]) == 2
    assert "SECRET-TOKEN" not in caplog.text


def test_a_checker_past_its_own_limit_no_longer_holds_the_stall_clock_off(lab):
    """D-160 review: a running reviewer is work for the stall clock, but only while ``over_limit`` (its ``max_minutes``) is None."""
    rig = make_control(lab, POSTDOC, S1, "reviewer-RV-001")
    configure(rig, stall_pause_hours=4)
    limit = [None]
    rig.control.over_limit = lambda agent: limit[0]
    rig.control.idle()
    cycles(rig, 6)
    assert read_pause(rig.sessions.state) is None and not rig.events(
        "lab.stalled"
    )  # the reviewer works
    limit[0] = "limit_reached"  # it hangs past its limit
    rig.control.idle()
    cycles(rig, 4.5)
    assert read_pause(rig.sessions.state) is not None


def test_a_checker_with_no_open_assignment_is_no_work_and_a_failing_in_flight_is_no_work(
    lab, caplog
):
    """D-160 review: ``checking`` says whether a checker has an open assignment; a failing ``in_flight`` is logged (the class, once an hour) and counted as nothing in flight."""
    rig = make_control(lab, POSTDOC, S1, "reviewer-RV-001")
    configure(rig, stall_pause_hours=4)
    rig.control.checking = lambda agent: False
    rig.control.idle()
    cycles(rig, 2.5)
    assert len(rig.events("lab.stalled")) == 1  # the idle reviewer holds nothing off

    def broken():
        raise OSError("the notebook says SECRET")

    rig.control.in_flight = broken
    with caplog.at_level("ERROR"):
        cycles(rig, 3)
    assert rig.events("lab.stalled")[-1]["summary"].count("check") and read_pause(rig.sessions.state) is None  # not silenced; the lab does not pause on a failed check  # fmt: skip
    logged = [r.getMessage() for r in caplog.records if "in_flight" in r.getMessage()]
    assert 1 <= len(logged) <= 3 and all(
        "OSError" in m and "SECRET" not in m for m in logged
    )


def test_a_cycle_with_a_failed_check_warns_of_a_stall_but_never_pauses_the_lab(lab):
    """D-160 review: a check that raises every cycle while trials really run must not pause the lab as stalled; the next cycle with a working check may."""
    rig = make_control(lab, POSTDOC, S1)
    configure(rig, stall_pause_hours=4)
    broken = [True]

    def in_flight():
        if broken[0]:
            raise OSError("unreadable")
        return False

    rig.control.in_flight = in_flight
    rig.control.idle()
    cycles(rig, 12)  # three times the pause time
    stalled = rig.events("lab.stalled")
    assert len(stalled) > 1 and all("a check of the lab's work failed" in e["summary"] and "does not pause until" in e["summary"] for e in stalled)  # fmt: skip
    assert read_pause(rig.sessions.state) is None
    broken[0] = False  # the check works again, and a warning went out long before
    rig.control.idle()
    pause = read_pause(rig.sessions.state)
    assert pause is not None and pause.cause == "stalled"


def test_a_failure_of_the_stall_check_does_not_stop_the_lab_idle_ping(lab):
    rig = make_control(lab, POSTDOC, S1)

    def broken(now, running):
        raise RuntimeError("the pause failed")

    rig.control._stall_check = broken
    rig.control.idle()
    rig.clock.advance(HOUR)
    rig.control.idle()  # must not raise
    assert rig.events("lab.idle")


def test_the_lab_idle_text_gives_this_cycles_pause_time(lab):
    rig = make_control(lab, POSTDOC, S1)
    configure(rig, stall_pause_hours=4)
    rig.control.idle()
    cycles(rig, 3)
    last = rig.events("lab.idle")[-1]["summary"]
    assert "idle for 2.5 hours" in last and "pauses in 1.5 hours" in last
