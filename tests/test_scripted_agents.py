"""``lab_manager.scripted``: in a test lab one agent slot runs a scripted command with its own role file (package Z3).

Every other agent runs the real ``claude`` with the real token. Runs against the fakes of ``tests/fakes``; the
token file holds ``DUMMY_TOKEN``, a stand-in for a real token. What a real container does is not tested here.
"""

import asyncio
import contextlib
import json
import os
import signal

import autoresearch.sessions as sessions_module
import pytest
import yaml
from autoresearch import lab_manager
from autoresearch.agent import REHEARSAL_TOKEN, read_claude_token
from autoresearch.lab_manager import PUBLIC_REPO, choose_sockets, load_config, start
from autoresearch.sessions import LabManagerConfig, SessionStartError

from helpers import DUMMY_TOKEN, make_control, running_ok, stop_serve, wait_for
from test_lab_manager import _edit
from test_phase1_join import log_in, sockets_up, templated_lab, uds
from test_sessions2 import POSTDOC, S1, SCRIPTED, run_calls

STUDENT3 = "student3-g1"


@pytest.fixture
def role_file(tmp_path):
    """A role file the way the rule wants it: mode 600 in a mode-700 folder outside the repository."""
    folder = tmp_path / "planter"
    folder.mkdir(mode=0o700)
    path = folder / "scenario.md"
    path.write_text("a scenario no other agent may read\n")
    path.chmod(0o600)
    return path


def scripted_sessions(lab, role_file, slot="student3"):
    """A ``Sessions`` whose ``slot`` is scripted; the token file holds the real (dummy) token, as in a mixed test lab."""
    config = LabManagerConfig(stop_grace_minutes=0.02, admission_min_free_gib=0, scripted={slot: {"command": SCRIPTED, "role_file": role_file}})  # fmt: skip
    return lab.sessions(config=config)


def started(lab, sessions, *agent_ids):
    for agent_id in agent_ids:
        sessions.create(agent_id)
        sessions.start(agent_id)
    return {a: lab.container(f"test-lab--{a}") for a in agent_ids}


def test_the_scripted_slot_gets_the_placeholder_and_its_command_and_role_file_and_nobody_else_does(
    lab, role_file
):
    """Tests 1 and 6 of the plan: env file, argv and mounts of the scripted container against the others'."""
    sessions = scripted_sessions(lab, role_file)
    containers = started(lab, sessions, POSTDOC, S1, STUDENT3)
    scripted = containers[STUDENT3]
    assert (
        scripted["env"]["CLAUDE_CODE_OAUTH_TOKEN"] == REHEARSAL_TOKEN
        and scripted["command"] == SCRIPTED
    )
    assert scripted["volumes"]["/opt/lab/role.md"] == str(role_file)
    assert DUMMY_TOKEN not in " ".join(scripted["args"]) + json.dumps(
        scripted["env"]
    )  # the env file's content is in "env"
    for other in (POSTDOC, S1):
        info = containers[other]
        assert (
            info["env"]["CLAUDE_CODE_OAUTH_TOKEN"] == DUMMY_TOKEN
            and info["command"][0] == "claude"
        )
        assert info["volumes"]["/opt/lab/role.md"] == str(lab.root / "roles" / f"{other.split('-')[0].rstrip('0123456789')}.md")  # fmt: skip
        assert (
            str(role_file.parent) not in " ".join(info["args"])
            and SCRIPTED[-1] not in info["args"]
        )
        assert str(role_file) not in info["volumes"].values() and str(role_file.parent) not in info["volumes"].values()  # fmt: skip


@pytest.mark.parametrize(
    ("key", "agent"),
    [("student3", "student3-g2"), ("student", "student5-g1"), ("postdoc", POSTDOC)],
)
def test_a_successor_and_a_role_key_stay_scripted(lab, role_file, key, agent):
    """Test 2: a slot key covers every generation of the slot; a role key covers the role; both start no real claude."""
    sessions = scripted_sessions(lab, role_file, key)
    info = started(lab, sessions, agent)[agent]
    assert (
        info["env"]["CLAUDE_CODE_OAUTH_TOKEN"] == REHEARSAL_TOKEN
        and info["command"] == SCRIPTED
    )
    assert info["volumes"]["/opt/lab/role.md"] == str(role_file)
    assert not list(lab.scratch.glob("agents/*/home/claude_run.json"))


def test_a_slot_key_wins_over_a_role_key_and_over_the_lab_wide_command(lab, role_file):
    other = ["sh", "-c", "sleep 600"]
    config = LabManagerConfig(stop_grace_minutes=0.02, admission_min_free_gib=0, agent_command=other, scripted={"student3": {"command": SCRIPTED, "role_file": role_file}})  # fmt: skip
    lab.token_file.write_text(
        REHEARSAL_TOKEN + "\n"
    )  # a lab-wide command wants the placeholder in the file
    containers = started(lab, lab.sessions(config=config), STUDENT3, S1)
    assert (
        containers[STUDENT3]["command"] == SCRIPTED
        and containers[S1]["command"] == other
    )
    assert containers[S1]["volumes"]["/opt/lab/role.md"] == str(
        lab.root / "roles" / "student.md"
    )


def test_the_old_lab_wide_rules_hold(lab, role_file):
    """Test 5: the placeholder with a real claude, and a real token with a lab-wide command, are refused; so is a real
    token with a probe command, even in a lab that scripts a slot."""
    with pytest.raises(ValueError, match="must hold the rehearsal placeholder"):
        read_claude_token(lab.token_file, real_claude=False)
    with pytest.raises(ValueError, match="must hold the rehearsal placeholder"):
        read_claude_token(
            lab.token_file,
            real_claude=False,
            probe_command=SCRIPTED,
            slot_scripted=True,
        )
    assert (
        read_claude_token(lab.token_file, real_claude=False, slot_scripted=True)
        == REHEARSAL_TOKEN
    )
    sessions = scripted_sessions(lab, role_file)
    sessions.create(POSTDOC)
    lab.token_file.write_text(
        REHEARSAL_TOKEN + "\n"
    )  # no real token: the postdoc's real claude cannot start
    with pytest.raises(ValueError, match="rehearsal placeholder"):
        sessions.start(POSTDOC)
    assert (
        run_calls(lab) == 0
        and not list((lab.sockets / "env").glob("*"))
        and lab.tmux_sessions() == []
    )


def test_a_role_file_others_can_read_starts_nothing(lab, role_file, caplog):
    sessions = scripted_sessions(lab, role_file)
    sessions.create(STUDENT3)
    for path, mode in ((role_file, 0o644), (role_file.parent, 0o755)):
        old = path.stat().st_mode & 0o777
        path.chmod(mode)
        with pytest.raises(SessionStartError, match="attempt 1 of 3 failed") as raised:
            sessions.start(STUDENT3)
        assert (
            str(role_file) not in str(raised.value) and str(role_file) in caplog.text
        )  # the reason is in the log, not in what an event carries
        path.chmod(old)
    assert (
        run_calls(lab) == 0
        and not list((lab.sockets / "env").glob("*"))
        and lab.tmux_sessions() == []
    )


def test_the_key_is_refused_unless_the_lab_has_a_stand_in_professor_and_the_role_file_is_private_to_the_lab(
    lab, role_file
):
    """Test 3, and the places a role file may not be."""
    lab.write_config(
        scripted={"student3": {"command": SCRIPTED, "role_file": str(role_file)}}
    )
    with pytest.raises(ValueError, match="only in a test lab"):
        load_config(lab.private)
    _edit(lab, lambda d: d["lab"].update(professor="stand_in"))
    assert (
        load_config(lab.private)[0].lab_manager.scripted["student3"].role_file
        == role_file
    )
    for scripted, message in (
        (
            {
                "student3": {
                    "command": SCRIPTED,
                    "role_file": str(PUBLIC_REPO / "roles" / "student.md"),
                }
            },
            "outside the public repository",
        ),
        (
            {"student9": {"command": SCRIPTED, "role_file": str(role_file)}},
            "role or a student slot",
        ),
        ({"student3": {"command": [], "role_file": str(role_file)}}, "at least 1 item"),
        ({"student3": {"command": SCRIPTED, "role_file": "relative.md"}}, "absolute"),
    ):
        _edit(lab, lambda d, s=scripted: d["lab_manager"].update(scripted=s))
        with pytest.raises(ValueError, match=message):
            load_config(lab.private)


def test_a_reload_cannot_change_the_scripted_slots(lab, role_file):
    """Test 4: the token file was checked against the slots at the start."""
    lab.write_config()
    _edit(lab, lambda d: d["lab"].update(professor="stand_in"))
    config, _ = load_config(lab.private)
    before = tuple(
        yaml.safe_load(f.read_text())
        for f in (lab.private / "lab.yaml", config.paths.site_file)
    )
    rig = make_control(lab, POSTDOC, S1, start=False)
    _edit(lab, lambda d: d["lab_manager"].update(watchdog_minutes=7, scripted={"student3": {"command": SCRIPTED, "role_file": str(role_file)}}))  # fmt: skip
    with pytest.raises(ValueError, match=r"lab_manager\.scripted cannot change"):
        lab_manager.reload_config(lab.private, *before, rig.sessions, rig.control)
    assert (
        rig.sessions.config.scripted == {} and rig.sessions.config.watchdog_minutes != 7
    )


def test_serve_refuses_a_role_file_others_can_read_before_it_takes_the_lock(
    lab, role_file
):
    lab.write_config(
        scripted={"student3": {"command": SCRIPTED, "role_file": str(role_file)}}
    )
    _edit(lab, lambda d: d["lab"].update(professor="stand_in"))
    role_file.chmod(0o644)
    sockets, _ = choose_sockets(None, lab.holder)
    with pytest.raises(
        ValueError, match="must be a regular file of yours with mode 600"
    ):
        asyncio.run(lab_manager.serve(lab.private, sockets))
    assert (
        not (lab.state / "serve.lock").exists()
        and not lab.tmux_sessions()
        and not lab.containers()
    )


def test_serve_refuses_a_role_file_in_a_mounted_folder_or_with_the_secrets_before_it_takes_the_lock(
    lab, tmp_path
):
    for folder in (
        lab.root / "notebook" / "planter",
        lab.token_file.parent / "planter",
    ):
        folder.mkdir(mode=0o700, exist_ok=True)
        path = folder / "scenario.md"
        path.write_text("x\n")
        path.chmod(0o600)
        lab.write_config(
            scripted={"student3": {"command": SCRIPTED, "role_file": str(path)}}
        )
        _edit(lab, lambda d: d["lab"].update(professor="stand_in"))
        sockets, _ = choose_sockets(None, lab.holder)
        with pytest.raises(ValueError, match="lies in"):
            asyncio.run(lab_manager.serve(lab.private, sockets))
        assert not (lab.state / "serve.lock").exists() and not lab.containers()


def test_serve_refuses_a_role_file_in_the_standin_materials_a_templates_data_path_or_the_wandb_key_folder_before_the_lock(
    lab, tmp_path
):
    """What a copy (the stand-in's materials) or a trial's mount (a template's ``data``) shows a container is as reachable as a mount."""
    data = tmp_path / "templatedata"
    for folder in (lab.private / "standin_materials", data, lab.private / "keys"):
        path = folder / "planter" / "scenario.md"
        path.parent.mkdir(mode=0o700, parents=True)
        path.write_text("x\n")
        path.chmod(0o600)
        lab.write_config(
            scripted={"student3": {"command": SCRIPTED, "role_file": str(path)}}
        )
        _edit(lab, lambda d: (d["lab"].update(professor="stand_in"), d.update(templates={"t": {"data": [str(data)]}}, wandb={"entity": "e", "project": "p", "key_file": "keys/wandb_key"})))  # fmt: skip
        sockets, _ = choose_sockets(None, lab.holder)
        with pytest.raises(ValueError, match="lies in"):
            asyncio.run(lab_manager.serve(lab.private, sockets))
        assert not (lab.state / "serve.lock").exists() and not lab.containers()


@contextlib.contextmanager
def no_container_expected():
    """Give a start 0.3 s to bring up a container, in a block where none may appear (the fake podman-hpc sleeps).

    The module's own value holds elsewhere: a start that must succeed gets as long as a loaded machine needs, which can be more than 0.3 s.
    """
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(sessions_module, "START_TIMEOUT_S", 0.3)
        yield


def test_a_failed_start_of_the_scripted_slot_leaves_the_same_record_and_event_as_a_container_that_did_not_come_up(lab, role_file):  # fmt: skip
    """The role check fails where a launch fails: same exception type and text (apart from the name), same record (state
    ``stopped``, ``stop_reason`` ``start_failed``), same ``agent.died`` event text and data keys; only the log has the reason."""
    rig = make_control(lab, STUDENT3, S1, start=False, config=LabManagerConfig(stop_grace_minutes=0.02, admission_min_free_gib=0, scripted={"student3": {"command": SCRIPTED, "role_file": role_file}}))  # fmt: skip
    outcome = {}
    for agent in (
        STUDENT3,
        S1,
    ):  # S1 is an ordinary agent; its container will not come up, STUDENT3's role file will not pass
        if agent == STUDENT3:
            role_file.chmod(0o644)
        else:
            lab.control(
                "delay", "30"
            )  # the fake podman-hpc sleeps (a control file), so no container appears
        with pytest.raises(SessionStartError) as raised, no_container_expected():
            rig.sessions.start(agent)
        record = rig.sessions.read_record(agent).model_dump()
        outcome[agent] = {k: v for k, v in record.items() if k not in ("session_id", "lab_api_agent_id", "started_at", "stopped_at")} | {"text": str(raised.value).replace(agent, "AGENT")}  # fmt: skip
        assert record["state"] == "stopped" and record["stop_reason"] == "start_failed"
    assert (
        outcome[STUDENT3] == outcome[S1]
        and "attempt 1 of 3 failed" in outcome[S1]["text"]
    )
    assert str(role_file) not in outcome[STUDENT3]["text"]
    died = {}  # the watchdog's restart of a dead agent puts the same error in agent.died
    for agent in (STUDENT3, S1):
        lab.control("delay", "0")
        role_file.chmod(0o600)
        rig.sessions.start(agent)
        os.kill(lab.container(f"test-lab--{agent}")["pid"], signal.SIGKILL)
        wait_for(lambda a=agent: not rig.sessions.is_running(a), "the container to die")
        role_file.chmod(0o644) if agent == STUDENT3 else lab.control("delay", "30")
        with no_container_expected():
            rig.control.watchdog_cycle()
        event = rig.events("agent.died")[-1]
        died[agent] = {
            "summary": event["summary"].replace(agent, "AGENT"),
            "data": sorted(event["data"]),
        }
        lab.control("delay", "0")
    assert (
        died[STUDENT3] == died[S1] and "could not be restarted" in died[S1]["summary"]
    )


def test_serve_runs_a_stand_in_lab_with_one_scripted_student_and_no_agent_or_page_can_tell(
    lab, role_file
):
    """End to end: the postdoc and the stand-in run the fake ``claude`` with the real token, student1 the scripted command. Which
    slot is scripted is for the owner alone: after the start nothing the stand-in or an agent can read (the event journal, which the
    pinger routes to the stand-in's inbox and the catch-up and ``lab_state`` read, the inbox, the notebook, the stand-in's console
    pages, the other agents' homes) says that any agent is scripted or names the role file or its folder."""
    templated_lab(lab, standin=True)
    _edit(lab, lambda d: d["lab_manager"].update(scripted={"student1": {"command": SCRIPTED, "role_file": str(role_file)}}))  # fmt: skip
    lab.sockets = start(lab.private, base=lab.holder)
    sockets_up(lab, standin=True)
    running_ok(lab, POSTDOC, S1, "standin")
    scripted = lab.container(f"test-lab--{S1}")
    assert (
        scripted["env"]["CLAUDE_CODE_OAUTH_TOKEN"] == REHEARSAL_TOKEN
        and scripted["command"] == SCRIPTED
    )
    for other in (POSTDOC, "standin"):
        assert (
            lab.container(f"test-lab--{other}")["env"]["CLAUDE_CODE_OAUTH_TOKEN"]
            == DUMMY_TOKEN
        )
    log = lab.state / "events.jsonl"
    wait_for(
        lambda: log.exists() and '"lab_manager.restarted"' in log.read_text(),
        "the owner event of the start",
    )
    wait_for(
        lambda: (lab.scratch / "agents" / S1 / "home" / "scripted.txt").exists(),
        "the scripted command",
    )
    client = uds(lab.sockets / "standin" / "console.sock")
    assert (
        log_in(
            client,
            (lab.private / "secrets" / "standin_console_password").read_text().strip(),
        ).status_code
        == 303
    )
    seen = {"events": log.read_text(), **{page: client.get(page).text for page in ("/", "/agents", "/timeline", "/digest", "/settings")}}  # fmt: skip
    for folder in (lab.scratch / "standin", lab.root / "notebook", lab.scratch / "agents" / POSTDOC):  # fmt: skip
        for path in folder.rglob("*"):
            if path.is_file() and path.stat().st_size < 1_000_000:
                seen[str(path)] = path.read_text(errors="replace")
    assert (
        S1 in seen["/agents"] and "lab_manager.restarted" in seen["events"]
    )  # the pages and the journal were read, not empty
    for name, text in seen.items():
        for word in (
            "scripted",
            "TEST LAB",
            "planter",
            "scenario",
            str(role_file.parent),
        ):
            assert word not in text.replace("scripted.txt", ""), (name, word)
    for other in (POSTDOC, "standin"):
        info = lab.container(f"test-lab--{other}")
        assert str(role_file.parent) not in " ".join(info["args"]) + json.dumps(
            info["volumes"]
        )
    stop_serve(lab)
