"""Registration of agents on the real, patched the_lab.api server (WP9a; marker ``the_lab_api``).

The unit tests (``tests/test_sessions.py``) register against an in-process fake. This module
checks the same calls against the pinned, patched server of ``scripts/install_the_lab_api.sh``,
started the way the lab manager starts it (``start_server``), on a Unix socket. It runs in the
test environment, not in the server's: only the server's Python is used. Skipped without it.
"""

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import httpx
import pytest
from autoresearch.lab_manager import start_server

from helpers import ADMIN, GIT_IDENTITY, make_control

STUDENT = "student1-g1"
PYTHON = (
    Path(os.environ.get("AUTORESEARCH_SCRATCH", "/nonexistent"))
    / "venvs"
    / "the_lab"
    / "bin"
    / "python"
)
pytestmark = [
    pytest.mark.the_lab_api,
    pytest.mark.skipif(
        not PYTHON.exists(),
        reason="needs the patched the_lab.api (scripts/install_the_lab_api.sh)",
    ),
]


@pytest.fixture
def api(lab):
    """The real server on ``<sockets>/thelab.sock`` for a fresh repository, and a client of it."""
    repo = lab.root / "server_repo"
    repo.mkdir()
    for args in (
        ["init", "-q", "-b", "main"],
        ["commit", "-q", "--allow-empty", "-m", "initial"],
    ):
        subprocess.run(
            ["git", "-C", repo, *args], check=True, env={**os.environ, **GIT_IDENTITY}
        )
    home = Path(tempfile.mkdtemp(prefix="ar-h"))
    server = start_server("thelab", PYTHON, repo, lab.sockets, home, ADMIN, "10/300")
    client = httpx.Client(transport=httpx.HTTPTransport(uds=str(lab.sockets / "thelab.sock")), base_url="http://thelab", auth=ADMIN, timeout=60)  # fmt: skip
    yield client
    client.close()
    server.terminate()
    server.wait(30)
    shutil.rmtree(home, ignore_errors=True)


def test_create_registers_the_agent_with_its_role_and_no_process(lab, api):
    sessions = lab.sessions(api=api)
    record = sessions.create(STUDENT)
    server_side = api.get(f"/api/v1/agents/{record.lab_api_agent_id}")
    assert server_side.status_code == 200
    body = server_side.json()
    assert body["role"] == "student" and not body.get("pid") and not body.get("host")


def test_a_registration_the_server_lost_is_made_again_and_the_record_follows(lab, api):
    sessions = lab.sessions(api=api)
    record = sessions.create(STUDENT)
    assert (
        sessions.ensure_registered(STUDENT) == record
    )  # already known: nothing changes
    assert api.delete(f"/api/v1/agents/{record.lab_api_agent_id}").status_code == 200
    again = sessions.ensure_registered(STUDENT)
    assert api.get(f"/api/v1/agents/{again.lab_api_agent_id}").status_code == 200
    assert sessions.read_record(STUDENT).lab_api_agent_id == again.lab_api_agent_id


def test_replace_retires_the_old_registration_and_makes_a_new_one(lab, api):
    sessions = lab.sessions(api=api)
    old = sessions.create(STUDENT)
    assert sessions.replace(STUDENT) == "student1-g2"
    assert api.get(f"/api/v1/agents/{old.lab_api_agent_id}").status_code == 404
    new = sessions.read_record("student1-g2")
    assert api.get(f"/api/v1/agents/{new.lab_api_agent_id}").status_code == 200
    assert new.state == "stopped" and sessions.read_record(STUDENT).state == "replaced"


def test_the_lab_manager_identity_is_registered_once(lab, api):
    sessions = lab.sessions(api=api)
    first = sessions.lab_manager_api_id()
    assert sessions.lab_manager_api_id() == first
    assert api.get(f"/api/v1/agents/{first}").json()["role"] == "lab_manager"
    api.delete(f"/api/v1/agents/{first}")
    assert api.get(f"/api/v1/agents/{sessions.lab_manager_api_id()}").status_code == 200


def test_the_wind_down_message_of_the_lab_manager_reaches_the_agent_on_the_real_server(
    lab, api
):
    """Package 9c: ``Control.wind_down`` posts as ``lab_manager`` (``X-Agent-Id``); the agent finds the message and its nonce file name."""
    rig = make_control(lab, STUDENT, start=False, api=api)
    student = rig.sessions.read_record(STUDENT).lab_api_agent_id
    assert rig.control.wind_down(STUDENT, 0.2) is False  # nobody touches the file
    seen = api.get("/api/v1/messages", headers={"X-Agent-Id": student})
    assert (
        seen.status_code == 200
        and "wound_down." in seen.text
        and "[lab] The owner is stopping the lab" in seen.text
    )
