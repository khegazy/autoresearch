"""Site test of ``Submission`` on real Slurm (package 9b part 2, item 12): the lab's own path, two short debug jobs.

Both servers are the pinned the_lab.api; ``Submission`` makes the experiments, the_lab.api submits them
with the real ``sbatch``, and the trials run in the real trial image on a GPU node. The test measures what
the unit tests can only assume, and prints it (run with ``-s``): the flags of the job script (``wrapper.sh``),
the accounting (``sacct``) against the lab's charge, whether a job ends by itself when every trial of it is
cancelled, and the text of a limit refusal. At most two jobs are submitted: a batch of 4 trials (one whole
node) and a batch of 2 whose trials are cancelled while they run. Needs a Slurm site with GPU nodes, the
trial image (``docs/design/trials.qmd``), the pinned install, and the name of the allocation in
``AUTORESEARCH_GPU_ALLOCATION`` (never written into the repository)::

    source scripts/dev_env.sh
    AUTORESEARCH_GPU_ALLOCATION=<gpu-allocation> \\
      scripts/site_proofs.sh test_submission_site.py

(the runner's header names the other variables it needs, and the environment it runs the file with).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import pytest
from autoresearch.records import RunResult, read_state_json
from autoresearch.submission import SLURM_LIMIT, CancelTrial, SubmitTrial
from autoresearch.trial import podman_env

from helpers import SUBMISSION_LAB, SUBMISSION_SITE, THE_LAB_PYTHON, real_servers

ALLOCATION = os.environ.get("AUTORESEARCH_GPU_ALLOCATION")
SCRATCH = Path(os.environ.get("AUTORESEARCH_SCRATCH", "/nonexistent"))
IMAGE = os.environ.get("AUTORESEARCH_TRIAL_IMAGE", "localhost/autoresearch-trial:wp5")
pytestmark = [
    pytest.mark.site,
    pytest.mark.the_lab_api,
    pytest.mark.skipif(not ALLOCATION, reason="set AUTORESEARCH_GPU_ALLOCATION"),
    pytest.mark.skipif(shutil.which("sbatch") is None, reason="no Slurm"),
    pytest.mark.skipif(shutil.which("podman-hpc") is None, reason="needs podman-hpc"),
    pytest.mark.skipif(
        not THE_LAB_PYTHON.exists(), reason="needs the patched the_lab.api"
    ),
]
POLL_S, DEADLINE_MIN = (
    10,
    40,
)  # a debug job may wait for a node; the job itself runs about a minute
SACCT_FIELDS = "JobID,JobName,QOS,Partition,NNodes,ReqTRES,AllocTRES,Timelimit,Elapsed,ElapsedRaw,State,ExitCode,Submit,Start,End"
TRIAL = [
    "/usr/local/bin/python",
    "-c",
    "import time; time.sleep(40)",
]  # the image's Python: a trial that holds its GPU for 40 s


def site_lab(**site_extra):
    """One lab on scratch (job folders must be visible on compute nodes) with real servers, real Slurm and the real trial image; ``site_extra`` changes the site file."""
    # ``image exists`` and ``image inspect`` do not see an image that only the shared, squashed store holds
    # (built on another login node; docs/sites/perlmutter.qmd, Section 13): the list does, by tag and by digest.
    listed = subprocess.run(
        ["podman-hpc", "images", "--format", "{{.Repository}}:{{.Tag}} {{.Repository}}@{{.Digest}}"],
        env=podman_env(SCRATCH / "podman"), capture_output=True, text=True, check=False,
    ).stdout.split()  # fmt: skip
    if IMAGE not in listed:
        pytest.skip(f"needs the image {IMAGE} (docs/design/trials.qmd)")
    root = SCRATCH / "tmp" / "site-tests"
    root.mkdir(parents=True, exist_ok=True)
    path = Path(tempfile.mkdtemp(dir=root))
    template = {
        **SUBMISSION_LAB["templates"]["poisson"],
        "entry": TRIAL,
        "image": IMAGE,
    }
    site = {
        "account": ALLOCATION, "job_python": str(THE_LAB_PYTHON), "query_interval": 30,
        "containers": {"podman_scratch": str(SCRATCH / "podman"), "trial_flags": ["--network=none", "--gpu"]},
        **site_extra,
    }  # fmt: skip
    try:
        with real_servers(
            path,
            scheduler=False,
            lab_changes={"templates": {"poisson": template}},
            site_changes=site,
        ) as made:
            yield made
    finally:
        shutil.rmtree(path, ignore_errors=True)


@pytest.fixture(scope="module")
def lab():
    yield from site_lab()


@pytest.fixture(scope="module")
def shared_lab():
    """S5 (owner's yes to Q-REH-4, 16 Dec 2026): the site file with the shared QOS on, as the test lab's site file has it."""
    yield from site_lab(
        qos={**SUBMISSION_SITE["qos"], "shared": {"name": "shared", "max_gpus": 2}}
    )


def poll(lab, condition, what):
    """Step the lab every :data:`POLL_S` seconds until ``condition()``; fail after :data:`DEADLINE_MIN` minutes."""
    deadline = time.monotonic() + DEADLINE_MIN * 60
    while not condition():
        if time.monotonic() > deadline:
            pytest.fail(f"timed out waiting for {what}")
        time.sleep(POLL_S)
        lab.sub.step()


def sacct(job_id: str) -> dict[str, str]:
    """The accounting row of a job, from the real ``sacct`` (a job takes a while to show up there)."""
    fields = SACCT_FIELDS.split(",")
    for _ in range(30):
        out = subprocess.run(["sacct", "-j", job_id, "-X", "-P", "-n", "-o", SACCT_FIELDS], capture_output=True, text=True, check=True).stdout.strip()  # fmt: skip
        if out and out.split("|")[fields.index("State")] not in (
            "RUNNING",
            "PENDING",
            "",
        ):
            return dict(zip(fields, out.split("|"), strict=True))
        time.sleep(POLL_S)
    pytest.fail(f"sacct has no finished row for {job_id}")


def mask(text: str) -> str:
    return text.replace(ALLOCATION, "<allocation>")


def report(title: str, values: dict) -> None:
    print(f"\n[{title}]")
    for key, value in values.items():
        print(f"  {key}: {mask(str(value))}")


def charges(lab, ids):
    results = [
        read_state_json(lab.private / "state" / "runs" / t / "result.json", RunResult)
        for t in ids
    ]
    return [round(r.charge_node_hours * 1000) for r in results], {
        r.charge_source for r in results
    }


def wrapper_lines(lab, label):
    [path] = list(lab.root.glob(f"servers/*/jobs/**/{label}/wrapper.sh"))
    return [
        line for line in path.read_text().splitlines() if line.startswith("#SBATCH")
    ]


def test_a_whole_node_batch_gets_the_flags_the_lab_expects_and_is_charged_what_sacct_says(
    lab,
):
    ids = [t["id"] for t in lab.sub.submit_trial(lab.agent, SubmitTrial(template="poisson", seeds=[0, 1, 2, 3], approach="A-001"))["trials"]]  # fmt: skip
    lab.sub.step()
    # The test's own batch: the lab may number another run's batch first (21 Dec: B-000002 was not this test's job).
    batch = lab.sub.runs[ids[0]].batch
    label = lab.sub.experiment[batch]["label"]
    poll(lab, lambda: all(lab.sub.state(t) in ("queued", "running", "finished", "scored", "counted") for t in ids), "the job id")  # fmt: skip
    job_id = (
        lab.api_clients["visible"]
        .get(f"/api/v1/experiments/{label}")
        .json()["meta"]["slurm_job_id"]
    )
    flags = wrapper_lines(lab, label)
    poll(lab, lambda: lab.sub.experiment[batch]["ended"], "the end of the job")
    row = sacct(job_id)
    shown, sources = charges(lab, ids)
    elapsed_s, nodes = int(row["ElapsedRaw"]), int(row["NNodes"])
    job_milli = -(-nodes * elapsed_s * 1000 // 3600)
    report("job 1: 4 trials, debug", {"job id": job_id, "wrapper #SBATCH flags": flags, **{f"sacct {k}": v for k, v in row.items()}, "lab charge per trial (milli-node-hours)": shown, "expected total": job_milli})  # fmt: skip
    assert row["State"] == "COMPLETED" and row["QOS"] == "gpu_debug" and nodes == 1
    assert "gres/gpu=4" in row["ReqTRES"] and "#SBATCH --time=00:07:15" in flags and row["Timelimit"] == "00:08:00"  # fmt: skip
    # measured: Slurm shows the QOS as ``gpu_debug`` for ``--qos=debug`` and rounds the time limit up to a whole minute
    assert sources == {"sacct"} and job_milli <= sum(shown) <= job_milli + len(
        ids
    )  # the lab's charge is sacct's elapsed x nodes, rounded up
    # Each trial's own run ended with exit 0. Not its state: that also holds this test lab's scoring, which fails on
    # its made-up evaluator commit (as in the S5 test below).
    assert all(lab.sub.results[t].exit_code == 0 for t in ids)
    assert lab.sub.experiment[batch]["qos"] == "debug"


def test_cancelling_every_trial_of_a_running_job_lets_the_job_end_by_itself_and_charges_it(
    lab,
):
    # Item 13: the lab does not call the_lab.api's cancel once Slurm has a job (its one scancel is only printed
    # when it fails); the job script ends the trials' steps and the job ends. This is the measurement that backs it.
    ids = [t["id"] for t in lab.sub.submit_trial(lab.agent, SubmitTrial(template="poisson", seeds=[10, 11], approach="A-001"))["trials"]]  # fmt: skip
    lab.sub.step()
    batch = lab.sub.runs[ids[0]].batch  # the test's own batch, as above
    label = lab.sub.experiment[batch]["label"]
    poll(
        lab,
        lambda: all(lab.sub.state(t) == "running" for t in ids),
        "both trials to start",
    )
    for trial in ids:
        lab.sub.cancel_trial(lab.agent, CancelTrial(trial=trial))
    meta = lab.api_clients["visible"].get(f"/api/v1/experiments/{label}").json()["meta"]
    job_id = meta["slurm_job_id"]
    flags = wrapper_lines(lab, label)
    poll(lab, lambda: lab.sub.experiment[batch]["ended"], "the job to end by itself")
    status = (
        lab.api_clients["visible"].get(f"/api/v1/experiments/{label}").json()["status"]
    )
    row = sacct(job_id)
    shown, sources = charges(lab, ids)
    nodes, elapsed_s = int(row["NNodes"]), int(row["ElapsedRaw"])
    report("job 2: 2 trials cancelled while running", {"job id": job_id, "api status": status, "wrapper #SBATCH flags": flags, **{f"sacct {k}": v for k, v in row.items()}, "lab charge per trial (milli-node-hours)": shown})  # fmt: skip
    assert status != "cancelled" and {lab.sub.state(t) for t in ids} == {
        "cancelled"
    }  # the lab never called the API's cancel
    assert sources == {"sacct"} and -(-nodes * elapsed_s * 1000 // 3600) <= sum(
        shown
    )  # charged like any job that ran
    assert (
        "gres/gpu=2" in row["ReqTRES"]
    )  # the request: two GPUs; the allocation line above shows what Slurm billed


def test_a_walltime_above_the_qos_maximum_is_refused_by_sbatch_with_text_the_limit_rule_matches(
    lab,
):
    # A refusal of the submit-count limit (QOSMaxSubmitJobPerUserLimit) needs more queued jobs than the QOS allows,
    # which this test will not queue; the walltime limit of the same QOS is refused the same way, without a job.
    done = subprocess.run(
        ["sbatch", "--test-only", "-A", ALLOCATION, "-C", "gpu", "-q", "debug", "--gres=gpu:4", "--time=00:45:00", "--wrap=true"],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    report("limit refusal (sbatch --test-only, 45 minutes in debug)", {"return code": done.returncode, "stderr": done.stderr.strip(), "stdout": done.stdout.strip()})  # fmt: skip
    if done.returncode == 0:
        pytest.skip("Slurm accepted a 45-minute debug job: no refusal to measure")
    assert done.returncode != 0 and SLURM_LIMIT.search(done.stderr), done.stderr


def gib(tres: str) -> float:
    """The ``mem=`` of a TRES string of ``sacct`` (``...,mem=60G,...``) in GiB."""
    value = dict(part.split("=", 1) for part in tres.split(",") if "=" in part)["mem"]
    return float(value[:-1]) * {"K": 2**-20, "M": 2**-10, "G": 1, "T": 1024}[value[-1]]


def test_s5_a_batch_of_two_in_the_shared_qos_gets_the_memory_its_steps_ask_and_is_charged_half_a_node(
    shared_lab,
):
    """S5: the job script asks Slurm for no memory, while each step asks ``srun --mem`` of 224 GiB x 2/4 / 2 = 56 GiB.

    Open question of ``docs/notes/issues/shared_qos_step_memory.md``: does a shared job get the memory its
    steps ask, so that both steps start? The test prints what Slurm gave and fails if the steps could not run.
    """
    lab = shared_lab
    ids = [t["id"] for t in lab.sub.submit_trial(lab.agent, SubmitTrial(template="poisson", seeds=[0, 1], approach="A-001"))["trials"]]  # fmt: skip
    lab.sub.step()
    batch_id = lab.sub.runs[ids[0]].batch  # the test's own batch, as above
    batch = lab.sub.experiment[batch_id]
    poll(lab, lambda: all(lab.sub.state(t) in ("queued", "running", "finished", "scored", "counted") for t in ids), "the job id")  # fmt: skip
    job_id = lab.api_clients["visible"].get(f"/api/v1/experiments/{batch['label']}").json()["meta"]["slurm_job_id"]  # fmt: skip
    flags = wrapper_lines(lab, batch["label"])
    poll(lab, lambda: lab.sub.experiment[batch_id]["ended"], "the end of the job")
    row = sacct(job_id)
    steps = subprocess.run(["sacct", "-j", job_id, "-P", "-n", "-o", "JobID,ReqMem,AllocTRES,State,ExitCode"], capture_output=True, text=True, check=True).stdout  # fmt: skip
    shown, sources = charges(lab, ids)
    elapsed_s, nodes = int(row["ElapsedRaw"]), int(row["NNodes"])
    half_milli = -(-nodes * elapsed_s * 1000 // (2 * 3600))
    step_gib = SUBMISSION_SITE["node_memory_gib"] * 0.5 / 2
    report("S5: 2 trials, shared QOS", {"job id": job_id, "wrapper #SBATCH flags": flags, **{f"sacct {k}": v for k, v in row.items()}, "sacct steps": steps.strip().replace("\n", " ; "), "trial states": [lab.sub.state(t) for t in ids], "lab charge per trial (milli-node-hours)": shown, "half a node (milli-node-hours)": half_milli, "each step's srun --mem (GiB)": step_gib})  # fmt: skip
    # measured (16 Dec 2026): Slurm shows ``--qos=shared`` as ``gpu_shared``, as it shows ``debug`` as ``gpu_debug``
    assert row["QOS"] == "gpu_shared" and batch["qos"] == "shared"
    assert gib(row["AllocTRES"]) >= 2 * step_gib, (
        "the job got less memory than its two steps ask"
    )
    # Both steps were created and ran: judged by Slurm's step records, because the trials' own states also hold
    # this test lab's scoring, which fails on its made-up evaluator commit.
    ran = [
        line.split("|")
        for line in steps.splitlines()
        if line.split("|")[0]
        .partition(".")[2]
        .isdigit()  # numbered steps, not the job, batch or extern rows
    ]
    assert len(ran) == 2 and all(
        f"mem={step_gib:.0f}G" in r[2] and r[3:5] == ["COMPLETED", "0:0"] for r in ran
    ), steps
    assert sources == {"sacct"} and half_milli <= sum(shown) <= half_milli + len(ids)
