"""Real-Slurm check of the patched the_lab.api on a GPU debug node (marker ``site``).

Needs a login node of a Slurm site, the pinned install's Python, and the name of the
allocation to charge in ``AUTORESEARCH_GPU_ALLOCATION`` (the allocation is never written
into the repository). Run, from the repository root:

    AUTORESEARCH_GPU_ALLOCATION=<gpu-allocation> \\
      $AUTORESEARCH_SCRATCH/venvs/the_lab/bin/python -m pytest -m site tests/the_lab_api -s

It submits one 5-minute job to the ``debug`` QOS and one submission that Slurm refuses.
The job is cancelled if it does not finish within 25 minutes.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import pytest

slurm = pytest.importorskip("the_lab.executors.slurm")
runner_module = pytest.importorskip("the_lab.runner")
store_module = pytest.importorskip("the_lab.store")
queue_module = pytest.importorskip("the_lab.queue")

ALLOCATION = os.environ.get("AUTORESEARCH_GPU_ALLOCATION")
pytestmark = [
    pytest.mark.site,
    pytest.mark.the_lab_api,
    pytest.mark.skipif(
        not hasattr(slurm, "SubmissionUnconfirmed"), reason="unpatched the_lab"
    ),
    pytest.mark.skipif(not ALLOCATION, reason="set AUTORESEARCH_GPU_ALLOCATION"),
    pytest.mark.skipif(
        subprocess.run(["which", "sbatch"], capture_output=True).returncode != 0,
        reason="no Slurm",
    ),
]


@pytest.fixture
def tmp_path():
    """A folder on scratch in place of pytest's, which is usually in the login node's ``/tmp``.

    The job folders, the bare repository and the interpreter link of ``python_path`` must
    be visible on the compute node; in ``/tmp`` the job cannot even open its log and
    ends ``FAILED`` at once. The conftest fixtures built on ``tmp_path`` use this one.
    """
    root = Path(os.environ["AUTORESEARCH_SCRATCH"]) / "tmp" / "site-tests"
    root.mkdir(parents=True, exist_ok=True)
    path = Path(tempfile.mkdtemp(dir=root))
    yield path
    shutil.rmtree(path, ignore_errors=True)


def make(tmp_path, lab_repo, python_path, qos):
    store = store_module.Store(lab_repo["path"])
    idea = store.create_idea("e2e", [], "main")
    store.save_idea(idea)
    exp = store.create_experiment(
        idea["id"],
        "e2e",
        meta={"git_branch": "main", "git_commit": lab_repo["commit"]},
        trusted_meta=True,
    )
    script = lab_repo["path"] / exp["script"]
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text("nvidia-smi -L\necho '{\"value\": 1.0}'\n")
    resource = queue_module.Resource(
        name="gpu-debug",
        kind="slurm",
        unit_kind="gpu",
        capacity=1,
        executor_config={
            "ssh_host": "local",
            "account": ALLOCATION,
            "qos": qos,
            "constraint": "gpu",
            "time": "00:05:00",
            "python": python_path,
            "query_interval": 30,
            "git_repo_path": str(tmp_path / "bare.git"),
            "remote_base": str(tmp_path / "jobs"),
        },
    )
    runner = runner_module.ExperimentRunner(store)
    return store, exp, resource, runner


def test_a_refused_submission_is_failed_and_cleaned_up(tmp_path, lab_repo, python_path):
    store, exp, resource, runner = make(
        tmp_path, lab_repo, python_path, qos="no_such_qos"
    )

    async def scenario():
        await runner.reattach_running()
        return await runner._start_slurm(exp["label"], exp, resource, [0], {})

    result = asyncio.run(scenario())
    assert result["status"] == "error"
    assert "Batch job submission failed" in result["reason"], (
        "not refused by sbatch itself"
    )
    assert "slurm.conf" not in result["reason"]
    assert store.get_experiment(exp["label"])["status"] == "failed"
    assert not list((tmp_path / "jobs").glob(f"*/{exp['label']}"))
    assert not Path(str(tmp_path / "bare.git") + ".the-lab-lifecycle-lock").exists()
    me = os.environ["USER"]
    assert (
        subprocess.run(
            ["squeue", "-u", me, "-h", "-n", f"thelab-{exp['label']}"],
            capture_output=True,
            text=True,
        ).stdout.strip()
        == ""
    )


def test_a_job_is_tracked_to_completion_by_the_shared_query(
    tmp_path, lab_repo, python_path, monkeypatch
):
    queries: list[str] = []
    monkeypatch.setenv("THE_LAB_SLURM_RATE_FILE", str(tmp_path / "rate"))
    monkeypatch.setenv(
        "THE_LAB_SLURM_RATE", "10/300"
    )  # the site's limit, shared by all servers
    for name in ("_ssh", "_ssh_plain"):
        real = getattr(slurm.SlurmExecutor, name)

        def logged(self, cmd, *args, _real=real, **kwargs):
            if "squeue" in cmd or "sacct" in cmd or "sbatch" in cmd:
                queries.append(
                    cmd.split("--", 1)[0].split()[-1]
                    if "sbatch" not in cmd
                    else "sbatch"
                )
            return _real(self, cmd, *args, **kwargs)

        monkeypatch.setattr(slurm.SlurmExecutor, name, logged)
    store, exp, resource, runner = make(tmp_path, lab_repo, python_path, qos="debug")
    job_id = None

    async def scenario():
        nonlocal job_id
        await runner.reattach_running()
        result = await runner._start_slurm(exp["label"], exp, resource, [0], {})
        assert result["status"] == "running", result
        job_id = result["slurm_job_id"]
        deadline = time.monotonic() + 25 * 60
        while time.monotonic() < deadline:
            await asyncio.sleep(10)
            status = store.get_experiment(exp["label"])["status"]
            if status != "running":
                return status
        return "timeout"

    started = time.monotonic()
    try:
        status = asyncio.run(scenario())
    finally:
        if job_id:
            subprocess.run(
                ["scancel", job_id], capture_output=True
            )  # no-op once finished
    record = store.get_experiment(exp["label"])
    print(
        f"status={status} slurm_state={record['meta'].get('slurm_state')} calls={queries}"
    )
    assert status == "completed", record.get("error")
    assert list((tmp_path / "jobs").glob("**/script.log"))
    # Tracked from submission to the end: one sbatch, and squeue at most once per 30 s interval.
    elapsed = time.monotonic() - started
    assert queries.count("sbatch") == 1
    assert 1 <= queries.count("squeue") <= elapsed / 30 + 2
    # Every scheduler command took a slot (the file holds the last 300 s, at most 10), and the
    # accounting of the finished job gave the charge's two factors.
    assert 1 <= len((tmp_path / "rate").read_text().split()) <= 10
    assert record["meta"]["slurm_nodes"] == 1
    assert record["meta"]["slurm_elapsed_s"] >= 1
