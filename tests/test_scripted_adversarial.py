"""Adversarial tests of ``lab_manager.scripted`` (package Z3), written by a reviewer with a fresh context.

A test marked ``xfail(strict=True)`` shows a defect found in the review; it passes once the defect is fixed (and then the
mark must go). The others pin behaviour the review checked and found sound. Every container runs as the owner's uid
(``--userns=keep-id``), so file modes do not keep one agent out of a file another agent's mount shows it: only the mounts do.
"""

import os
import signal

import pytest
from autoresearch.lab_manager import load_config
from autoresearch.sessions import LabManagerConfig

from helpers import make_control, wait_for
from test_lab_manager import _edit
from test_scripted_agents import (  # noqa: F401  (role_file is the fixture)
    STUDENT3,
    role_file,
    scripted_sessions,
)
from test_sessions2 import POSTDOC, S1, SCRIPTED


def private_file(folder, name="scenario.md", text="the planter's scenario\n"):
    """A mode-600 file in a new mode-700 folder ``folder``: what ``ScriptedAgent.check_role_file`` accepts."""
    folder.mkdir(mode=0o700, parents=True)
    path = folder / name
    path.write_text(text)
    path.chmod(0o600)
    return path


@pytest.mark.xfail(
    strict=True,
    reason="a failed restart of the scripted slot puts check_private's message, which names the role file, into an "
    "agent.died event that the stand-in's inbox and the agents' catch-up read",
)
def test_a_failed_restart_of_the_scripted_slot_names_no_role_file_in_an_event(
    lab,
    role_file,  # noqa: F811
):
    config = LabManagerConfig(stop_grace_minutes=0.02, admission_min_free_gib=0, scripted={"student3": {"command": SCRIPTED, "role_file": role_file}})  # fmt: skip
    rig = make_control(lab, POSTDOC, STUDENT3, config=config)
    os.kill(lab.container(f"test-lab--{STUDENT3}")["pid"], signal.SIGKILL)
    wait_for(lambda: not rig.sessions.is_running(STUDENT3), "the scripted pane to die")
    role_file.chmod(
        0o644
    )  # e.g. the owner edited the scenario with a tool that reset its mode
    rig.control.watchdog_cycle()
    died = rig.events("agent.died")
    assert died, "the failed restart was reported"
    for event in died:
        assert str(role_file.parent) not in str(event), event


@pytest.mark.parametrize(
    "where",
    [
        pytest.param(
            "token",
            marks=pytest.mark.xfail(
                strict=True,
                reason="the Claude token file passes check_role_file and is mounted at /opt/lab/role.md of the scripted container",
            ),
        ),
        pytest.param(
            "notebook",
            marks=pytest.mark.xfail(
                strict=True,
                reason="a role file under the notebook, which every agent mounts, is accepted: the other agents can read it",
            ),
        ),
        pytest.param(
            "other agent's home",
            marks=pytest.mark.xfail(
                strict=True,
                reason="a role file in another agent's read-write home is accepted: that agent can read it, or swap it for a "
                "link between the check and the mount",
            ),
        ),
    ],
)
def test_a_role_file_another_container_can_reach_or_a_secret_is_refused(lab, where):
    """Only the public repository is refused (``LabYaml``); every other place an agent's mount shows, and every lab secret, passes."""
    if where == "token":
        path = lab.token_file
    elif where == "notebook":
        path = private_file(lab.root / "notebook" / "planter")
    else:
        path = private_file(lab.scratch / "agents" / S1 / "home" / "planter")
    sessions = scripted_sessions(lab, path)
    sessions.create(STUDENT3)
    try:
        sessions.start(STUDENT3)
    except ValueError:
        return  # refused: what the test wants
    mounted = lab.container(f"test-lab--{STUDENT3}")["volumes"]["/opt/lab/role.md"]
    assert mounted != str(path), (
        f"{where}: {path} was mounted into the scripted container"
    )


@pytest.mark.xfail(
    strict=True,
    reason="load_config (and serve's check before the lock) accepts a role file path that agent_run_command refuses as a "
    "mount, so every start of the slot fails later, with an event that names the path",
)
def test_a_role_file_path_that_cannot_be_mounted_is_refused_by_load_config(
    lab, tmp_path
):
    path = private_file(
        tmp_path / "planter scenarios"
    )  # a space: podman's -v cannot take it
    lab.write_config(
        scripted={"student3": {"command": SCRIPTED, "role_file": str(path)}}
    )
    _edit(lab, lambda d: d["lab"].update(professor="stand_in"))
    with pytest.raises(ValueError):
        load_config(lab.private)


# ------------------------------------------------------------------ checked and found sound


@pytest.mark.parametrize(
    "path",
    ["{public}/../{public_name}/roles/student.md", "{link}/roles/student.md"],
)
def test_the_public_repository_is_refused_through_dot_dot_and_a_linked_parent(
    lab, tmp_path, path
):
    from autoresearch.lab_manager import PUBLIC_REPO

    link = tmp_path / "link"
    link.symlink_to(PUBLIC_REPO)
    role = path.format(public=PUBLIC_REPO, public_name=PUBLIC_REPO.name, link=link)
    lab.write_config(scripted={"student3": {"command": SCRIPTED, "role_file": role}})
    _edit(lab, lambda d: d["lab"].update(professor="stand_in"))
    with pytest.raises(ValueError, match="outside the public repository"):
        load_config(lab.private)


def test_a_linked_role_file_or_folder_starts_nothing_and_writes_no_env_file(
    lab,
    role_file,  # noqa: F811
    tmp_path,
):
    for target in (role_file, role_file.parent):
        link = tmp_path / f"link-{target.name}"
        link.symlink_to(target)
        path = link if target == role_file else link / role_file.name
        sessions = scripted_sessions(lab, path)
        if not (lab.state / "agents" / STUDENT3).exists():
            sessions.create(STUDENT3)
        with pytest.raises(ValueError, match="of yours with mode"):
            sessions.start(STUDENT3)
    assert not list((lab.sockets / "env").glob("*")) and lab.tmux_sessions() == []


@pytest.mark.parametrize(
    "key",
    [
        "student0",
        "student9",
        "student10",
        "Student3",
        "student3-g2",
        "lab_manager",
        "student|postdoc",
        "",
    ],
)
def test_a_bad_key_is_refused(role_file, key):  # noqa: F811
    with pytest.raises(ValueError, match="role or a student slot"):
        LabManagerConfig(scripted={key: {"command": SCRIPTED, "role_file": role_file}})
