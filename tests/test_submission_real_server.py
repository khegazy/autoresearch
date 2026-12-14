"""Submission against the real, patched the_lab.api servers and a fake Slurm (WP9b; marker ``the_lab_api``).

The unit tests (``tests/test_submission.py``) use an in-memory the_lab.api. This module runs the
same path (resource, idea, experiment, dispatch, job state, accounting, cancel) against the pinned
server started as ``start_server`` starts it, twice (visible and hidden), with the fake ``sbatch``,
``squeue`` and ``sacct`` of ``tests/fakes/fake_slurm.py``. The waits poll a condition with a
generous deadline: the server dispatches an experiment some seconds after it is created.
"""

import importlib.util
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import httpx
import pytest
from autoresearch.lab_manager import start_server
from autoresearch.records import RunResult, read_state_json
from autoresearch.submission import CancelTrial, SubmitTrial, write_lab_files

from helpers import ADMIN, FAKES, GIT_IDENTITY, make_submission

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
DEADLINE_S = 120


def fake_slurm():
    spec = importlib.util.spec_from_file_location("fake_slurm", FAKES / "fake_slurm.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def poll(condition, what, step=None):
    """Poll until ``condition()`` is truthy, calling ``step()`` between looks; fail after :data:`DEADLINE_S`."""
    deadline = time.monotonic() + DEADLINE_S
    while not (found := condition()):
        if time.monotonic() > deadline:
            pytest.fail(f"timed out waiting for {what}")
        if step:
            step()
        time.sleep(1)
    return found


@pytest.fixture
def real(tmp_path):
    """A ``Submission`` over two real servers with a fake Slurm; yields the lab object plus ``scheduler`` and the commit."""
    holder = Path(tempfile.mkdtemp(prefix="ar-r"))
    env = {**os.environ, **GIT_IDENTITY}
    lab = make_submission(
        tmp_path / "lab", clients={}
    )  # replaced below, once the servers run
    for name in ("project", "project-hidden"):
        repo = lab.root / name
        if name == "project":
            for args in (
                ["init", "-q", "-b", "main"],
                ["commit", "-q", "--allow-empty", "-m", "base"],
            ):
                subprocess.run(["git", "-C", repo, *args], check=True, env=env)
        else:
            shutil.rmtree(repo)
            subprocess.run(
                ["git", "clone", "-q", lab.root / "project", repo], check=True, env=env
            )
    commit = subprocess.run(
        ["git", "-C", lab.root / "project", "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    ).stdout.strip()
    write_lab_files(lab.root, "test-lab", "")
    scheduler = fake_slurm().install(tmp_path / "slurm", tmp_path / "home-visible")
    (tmp_path / "home-hidden").mkdir()
    (tmp_path / "home-hidden" / ".bash_profile").write_text(
        (tmp_path / "home-visible" / ".bash_profile").read_text()
    )
    servers, clients = [], {}
    try:
        for key, name, repo in (
            ("visible", "thelab", "project"),
            ("hidden", "thelab-hidden", "project-hidden"),
        ):
            servers.append(
                start_server(
                    name,
                    PYTHON,
                    lab.root / repo,
                    holder,
                    tmp_path / f"home-{key}",
                    ADMIN,
                    "1000/300",
                )
            )
            clients[key] = httpx.Client(transport=httpx.HTTPTransport(uds=str(holder / f"{name}.sock")), base_url="http://thelab", auth=ADMIN, timeout=60)  # fmt: skip
        lab.sub.clients.update(clients)
        lab.sub.fetch = lambda agent, approach: commit
        lab.sub.configure_servers()
        lab.scheduler, lab.commit, lab.api_clients = scheduler, commit, clients
        yield lab
    finally:
        for client in clients.values():
            client.close()
        for server in servers:
            server.terminate()
        for server in servers:
            server.wait(30)
        shutil.rmtree(holder, ignore_errors=True)


def submit(lab, seeds):
    return [
        t["id"]
        for t in lab.sub.submit_trial(
            lab.agent, SubmitTrial(template="poisson", seeds=seeds, approach="A-001")
        )["trials"]
    ]


def experiment(lab, label, server="visible"):
    return lab.api_clients[server].get(f"/api/v1/experiments/{label}").json()


def test_a_batch_runs_from_submission_to_a_measured_charge_on_the_real_server(real):
    lab = real
    ids = submit(lab, [0, 1])
    lab.sub.step()
    label = lab.sub.experiment["B-000001"]["label"]
    exp = experiment(lab, label)
    assert (
        exp["meta"]["lab_batch_id"] == "B-000001"
        and exp["meta"]["EXPECTED_COMMIT"] == lab.commit
    )
    assert exp["meta"]["slurm_options"] == {"time": "00:07:15", "qos": "debug"}
    # The server dispatches after some seconds: sbatch (fake) answers 4242, and the trials are queued.
    poll(
        lambda: [lab.sub.state(t) for t in ids] == ["queued", "queued"],
        "the job to be submitted",
        step=lab.sub.step,
    )
    assert experiment(lab, label)["meta"]["slurm_job_id"] == "4242"
    for trial in ids:  # the job script's files
        (lab.root / "trials" / trial / "started").write_text(
            '{"at": "2026-12-14T10:00:00Z"}'
        )
    lab.sub.step()
    assert [lab.sub.state(t) for t in ids] == ["running", "running"]
    (lab.root / "trials" / ids[0] / "exit").write_text(
        '{"at": "2026-12-14T10:05:00Z", "exit_code": 0}'
    )
    (lab.root / "trials" / ids[1] / "exit").write_text(
        '{"at": "2026-12-14T10:05:00Z", "exit_code": 0}'
    )
    lab.scheduler.set(**{"squeue.out": "4242|RUNNING|2026-01-01T00:00:00\n"})
    lab.sub.step()
    assert [lab.sub.state(t) for t in ids] == ["finished", "finished"]
    lab.scheduler.set(
        **{
            "squeue.out": "",
            "sacct.out": "4242|COMPLETED|0:0|0|2026-01-01T00:00:00|2026-01-01T00:05:03|303|1\n",
        }
    )
    poll(
        lambda: lab.sub.experiment["B-000001"]["ended"],
        "the job's accounting",
        step=lab.sub.step,
    )
    # 303 s on one node is 84.17 milli-node-hours, rounded up to 85 and shared by two trials: 43 each, replacing the reserved 61.
    results = [
        read_state_json(lab.private / "state" / "runs" / t / "result.json", RunResult)
        for t in ids
    ]
    assert [r.charge_node_hours for r in results] == [0.043, 0.043] and {
        r.charge_source for r in results
    } == {"sacct"}
    assert [r.slurm_job_id for r in results] == ["4242", "4242"]
    assert lab.sub.spent(problem="P-001") == (86, 2)
    # A restart of the lab manager finds the same state.
    again = lab.reopen()
    assert [again.state(t) for t in ids] == ["finished", "finished"] and again.spent(
        problem="P-001"
    ) == (86, 2)


def test_cancelling_every_trial_cancels_the_experiment_through_the_real_cancel_route(
    real,
):
    lab = real
    ids = submit(lab, [0, 1])
    lab.sub.step()
    label = lab.sub.experiment["B-000001"]["label"]
    for trial in ids:
        lab.sub.cancel_trial(lab.agent, CancelTrial(trial=trial))
    assert all((lab.root / "trials" / t / "cancel").exists() for t in ids)
    poll(
        lambda: lab.sub.experiment["B-000001"]["ended"],
        "the experiment to end",
        step=lab.sub.step,
    )
    assert experiment(lab, label)["status"] == "cancelled"
    assert lab.sub.spent(problem="P-001") == (0, 0)


def test_a_hidden_kind_goes_to_the_hidden_server_and_never_the_visible_one(real):
    lab = real
    [trial] = lab.sub.add_batch(
        "full_eval",
        template="poisson",
        overrides={},
        seeds=[0],
        steps=100,
        commit=lab.commit,
        branch="main",
    )
    lab.sub.step()
    label = lab.sub.experiment["B-000001"]["label"]
    assert experiment(lab, label, "hidden")["meta"]["lab_batch_id"] == "B-000001"
    assert (
        lab.api_clients["visible"].get("/api/v1/experiments").json()["experiments"]
        == []
    )
    poll(
        lambda: lab.sub.state(trial) == "queued",
        "the hidden job to be submitted",
        step=lab.sub.step,
    )


def test_the_lab_batch_id_finds_an_experiment_made_before_a_crash_and_none_is_made_twice(
    real,
):
    lab = real
    [trial] = submit(lab, [0])
    lab.sub.step()
    # A lab manager that died after the create call and before it wrote the experiment event comes back with no memory of the label.
    again = lab.reopen()
    again.experiment.clear()
    again.step()
    listing = (
        lab.api_clients["visible"].get("/api/v1/experiments").json()["experiments"]
    )
    assert (
        len(listing) == 1
        and again.experiment["B-000001"]["label"] == listing[0]["label"]
    )
    assert again.state(trial) in ("approved", "queued")
