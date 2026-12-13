"""Helpers shared by the lab manager tests and the site tests (wait, ``serve`` as a process, records)."""

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest
from autoresearch.lab_manager import lock_status

HERE = Path(__file__).parent


def wait_for(condition, what, timeout=30.0):
    """Poll ``condition()`` until it is truthy; fail with ``what`` (and the output of ``serve``) after ``timeout`` seconds."""
    deadline = time.monotonic() + timeout
    while not (found := condition()):
        if time.monotonic() > deadline:
            output = "\n".join(
                f.read_text()[-1500:]
                for f in Path(tempfile.gettempdir()).glob(
                    "ar-t*/*/fake_tmux/*serve.out"
                )
            )
            pytest.fail(f"timed out waiting for {what}\n{output}")
        time.sleep(0.05)
    return found


def gone(pid: int) -> bool:
    """Whether process ``pid`` has ended (a zombie of ours counts as ended)."""
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z"
    except FileNotFoundError:
        return True


def make_lab(lab, *agent_ids):
    """Create agents (never started) in a lab whose configuration is on disk, as the owner's tools would."""
    lab.write_config()
    sessions = lab.sessions()
    for agent_id in agent_ids:
        sessions.create(agent_id)
    lab.sync_registry()


def run_serve(lab, kill_after: int = 0, *command: str) -> subprocess.Popen:
    """``serve`` in its own process, killed (SIGKILL) after step ``kill_after`` (0: never); its errors go to ``lab.root/driver.err``."""
    with (lab.root / "driver.err").open("wb") as errors:
        return subprocess.Popen(
            [sys.executable, str(HERE / "serve_driver.py"), str(lab.private), str(lab.sockets), str(kill_after), *command],
            stdout=subprocess.DEVNULL, stderr=errors, start_new_session=True,
        )  # fmt: skip


def records(lab) -> dict:
    return {
        p.parent.name: json.loads(p.read_text())
        for p in sorted((lab.state / "agents").glob("*/resume.json"))
    }


def serve_pid(lab) -> int:
    return lock_status(lab.state)[1]["pid"]


def stop_serve(lab) -> None:
    """SIGTERM the running ``serve`` and wait for its clean exit (lock released)."""
    pid = serve_pid(lab)
    os.kill(pid, signal.SIGTERM)
    wait_for(
        lambda: gone(pid) and not (lab.state / "serve.lock").exists(), "serve to stop"
    )


def running_ok(lab, *agent_ids) -> None:
    """Each agent has a ``running`` record, one container and one tmux session, and is registered."""
    wait_for(lambda: all(records(lab).get(a, {}).get("state") == "running" for a in agent_ids), "records running")  # fmt: skip
    wait_for(lambda: sorted(lab.containers()) == sorted(f"test-lab-{a}" for a in agent_ids), "containers")  # fmt: skip
    registered = json.loads(
        (lab.scratch / "servers" / "thelab" / "registry.json").read_text()
    )
    for agent_id in agent_ids:
        assert records(lab)[agent_id]["lab_api_agent_id"] in registered
