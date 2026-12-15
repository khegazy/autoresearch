"""Adversarial review of Track B (agent folder limits, held crash_loop, repeatable replace).

Each test here failed on the code it was written against (HEAD b283433); see the review report
for the scenario behind each. They use the fakes of ``tests/fakes`` like ``tests/test_control.py``;
the race an agent can provoke during a folder walk (renaming folders) is made with the
``vanish`` marker of ``tests/fakes/rread_child.py``.
"""

import autoresearch.control as control_module
import pytest
from autoresearch import rread

from helpers import make_control

POSTDOC, S1 = "postdoc", "student1-g1"
GIB = 2**30


@pytest.fixture(autouse=True)
def fast_waits(monkeypatch):
    monkeypatch.setattr(control_module, "WIND_DOWN_POLL_S", 0.02)
    monkeypatch.setattr(rread, "READ_TIMEOUT_S", 20.0)
    monkeypatch.setattr(control_module, "_stuck_reader", None)


@pytest.fixture
def two(lab):
    return make_control(lab, POSTDOC, S1)


def states(rig):
    return {a: (r.state, r.stop_reason) for a, r in rig.sessions.load()[0].items()}


def sparse(path, size):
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


def between_watchdogs(rig):
    """One control cycle that is not a watchdog cycle (the 30 s re-measure of marked agents)."""
    rig.control._next_watchdog = rig.clock() + 3600
    rig.control.cycle()


# ------------------------------------------------------------------ the backstop never fires


def test_the_backstop_pauses_an_agent_with_three_times_the_file_limit(two):
    limit(two, files=10)
    for i in range(35):
        (folders_of(two, S1)[1] / f"f{i}").write_text("x")
    two.control.watchdog_cycle()
    two.control.watchdog_cycle()
    assert states(two)[S1] == ("paused", "disk")


def test_the_backstop_pauses_an_agent_with_three_times_the_size_limit_in_small_files(
    two,
):
    limit(two)
    for i in range(10):
        sparse(folders_of(two, S1)[0] / f"part{i}.bin", int(0.3 * GIB))
    two.control.watchdog_cycle()
    two.control.watchdog_cycle()
    assert states(two)[S1] == ("paused", "disk")


# ------------------------------------------------- a raced walk clears the mark of a full agent


def test_a_walk_the_agent_raced_does_not_clear_its_mark(two):
    limit(two)
    clone = folders_of(two, S1)[0]
    sparse(clone / "big.bin", int(1.5 * GIB))
    two.control.watchdog_cycle()
    assert list(two.sessions.folder_over) == [S1]
    (clone / "vanish").write_text("")  # the agent renames folders during the walk
    between_watchdogs(two)
    assert list(two.sessions.folder_over) == [S1]  # still 1.5 GiB: the mark stays
    assert [e["data"]["over"] for e in two.events("agent.folder_limit")] == [True]


# ------------------------------------------- the backstop overwrites a pause made meanwhile


def test_the_backstop_never_replaces_a_security_pause_made_during_the_measurement(two, monkeypatch):  # fmt: skip
    limit(two)
    sparse(folders_of(two, S1)[0] / "big.bin", int(2.5 * GIB))
    two.control.watchdog_cycle()  # marked
    real = rread.Child

    def child(request, timeout_s):
        if (
            request["op"] == "usage"
        ):  # the proxy's monitor pauses S1 while the walk runs
            two.control.pause(S1, reason="security")
        return real(request, timeout_s)

    monkeypatch.setattr(rread, "Child", child)
    two.control.watchdog_cycle()
    assert states(two)[S1] == ("paused", "security")
    two.control.pause()
    two.control.resume()  # a lab-wide resume must not restart a security pause
    assert states(two)[S1] == ("paused", "security")


# ----------------------------------------- a disk-paused agent is unmarked after a lab resume


def test_an_agent_resumed_after_a_disk_pause_is_marked_again_before_the_next_watchdog(
    two,
):
    limit(two)
    big = folders_of(two, S1)[0] / "big.bin"
    sparse(big, int(2.5 * GIB))
    two.control.watchdog_cycle()
    two.control.watchdog_cycle()
    assert states(two)[S1] == ("paused", "disk")
    sparse(big, int(1.5 * GIB))  # still over the limit
    two.control.pause()
    two.control.resume()
    assert states(two)[S1][0] == "running"
    between_watchdogs(
        two
    )  # up to watchdog_minutes (30) may pass before the next watchdog
    assert list(two.sessions.folder_over) == [S1]  # else submit_trial works meanwhile


# ------------------------------------------------- resume of an agent that never started


def test_the_owner_can_resume_a_student_of_the_cold_start_that_never_started(lab):
    rig = make_control(lab, POSTDOC)
    rig.sessions.create(
        S1
    )  # its first start failed before the record changed (e.g. the token)
    lab.sync_registry()
    assert states(rig)[S1] == ("stopped", "created")
    answer = rig.control.command("resume", {"agent": S1})
    assert answer["ok"] is True, answer["reason"]
    assert states(rig)[S1][0] == "running"


# --------------------------------------------- two replace commands start the successor twice


def test_a_replace_retried_while_the_first_waits_for_the_socket_does_not_restart_the_successor(two, monkeypatch):  # fmt: skip
    calls = []

    def add_agent(
        agent,
    ):  # the first call waits for its socket; the owner retries meanwhile
        calls.append(agent.lab_id)
        if len(calls) == 1:
            two.control.command("replace", {"agent": S1})

    monkeypatch.setattr(two.control, "add_agent", add_agent)
    two.control.replace(S1)
    record = two.sessions.read_record("student1-g2")
    assert record.state == "running"
    assert (
        record.stop_reason != "lab_restart"
    )  # the second start ended the first session
