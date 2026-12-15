"""Site test of a candidate's hidden jobs on real Slurm (Track A, gaps G1 and G7): one nomination, two jobs.

A made-up candidate with 4 made-up hidden cases and 4 seeds gives each arm 16 trials in one job; the job
script runs them on four lanes, one per GPU, four turns each (``trial.build_script``). The trials only hold
their GPU for a few seconds, so the test measures the lab's side and Slurm's:

* the two jobs are submitted by the real ``sbatch`` together, each with ``Requeue=0`` (patch 15: the script says
  ``--no-requeue``), shown by ``scontrol show job``;
* the trials of an arm start in turns (at most four at a time) and every one of them ends;
* the walltime the lab asked for (``Submission.job_walltime``) is the one Slurm shows, and below 30 minutes;
* the lab's charge of each job is what ``sacct`` says.

It does not score: scoring a hidden run needs the scorer image and a private evaluator, which belong to the
private test lab and are exercised by ``tests/site/test_scorer_site.py``; the verdict logic is tested with a
fake Slurm in ``tests/test_candidates.py``. At most two jobs are submitted. Needs a Slurm site with GPU nodes,
the trial image (``docs/design/trials.qmd``), the pinned install, and the name of the allocation in
``AUTORESEARCH_GPU_ALLOCATION`` (never written into the repository)::

    source scripts/dev_env.sh
    AUTORESEARCH_GPU_ALLOCATION=<gpu-allocation> \\
      $AUTORESEARCH_SCRATCH/venvs/09b2/bin/python -m pytest -m site tests/site/test_candidates_site.py -s
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import pytest
from autoresearch.agent import podman_env
from autoresearch.records import RunResult, read_state_json
from autoresearch.submission import CancelTrial, SubmitTrial
from autoresearch.trial_tools import NominateCandidate, TrialTools

from helpers import (
    BIG_BUDGET,
    SUBMISSION_LAB,
    THE_LAB_PYTHON,
    real_servers,
    write_case_set,
)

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
POLL_S, DEADLINE_MIN = 10, 40
HOLD_S = 15  # how long a trial holds its GPU
TRIAL = ["/usr/local/bin/python", "-c", f"import time; time.sleep({HOLD_S})"]
CASES = {f"c{i}": {"problem.case": f"c{i}"} for i in range(1, 5)}
SEEDS = 4


@pytest.fixture(scope="module")
def lab():
    """One lab on scratch with real servers, real Slurm and the real trial image; the case set is made up."""
    exists = subprocess.run(["podman-hpc", "image", "exists", IMAGE], env=podman_env(SCRATCH / "podman"), check=False)  # fmt: skip
    if exists.returncode != 0:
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
    }  # fmt: skip
    changes = {
        "templates": {"poisson": template},
        "budget": BIG_BUDGET,
        "acceptance": {"primary_score": {"name": "rel_l2"}, "delta": 0.05, "alpha": 0.05, "seeds": SEEDS},
    }  # fmt: skip
    try:
        with real_servers(path, scheduler=False, lab_changes=changes, site_changes=site, problem={"baseline_commit": "0" * 40}) as made:  # fmt: skip
            made.cases = made.private / "hidden" / "sel-v1"
            write_case_set(made, CASES)
            yield made
    finally:
        shutil.rmtree(path, ignore_errors=True)


def poll(lab, condition, what):
    """Step the lab every :data:`POLL_S` seconds until ``condition()``; fail after :data:`DEADLINE_MIN` minutes."""
    deadline = time.monotonic() + DEADLINE_MIN * 60
    while not condition():
        if time.monotonic() > deadline:
            pytest.fail(f"timed out waiting for {what}")
        time.sleep(POLL_S)
        lab.sub.step()


def test_a_candidate_runs_as_two_jobs_that_cannot_be_requeued_and_turn_their_trials_over_four_lanes(
    lab,
):
    visible = lab.sub.submit_trial(lab.agent, SubmitTrial(template="poisson", seeds=[0], approach="A-001"))["trials"][0]["id"]  # fmt: skip
    lab.sub.cancel_trial(
        lab.agent, CancelTrial(trial=visible)
    )  # only so that the commit counts as run: nothing is submitted
    got = TrialTools(lab.sub).nominate_candidate(lab.agent, NominateCandidate(approach="A-001", commit=lab.commit))  # fmt: skip
    hidden = [t for t in lab.sub.runs if t.startswith("H-")]
    assert len(hidden) == 2 * len(CASES) * SEEDS
    batches = sorted({lab.sub.runs[t].batch for t in hidden})
    assert len(batches) == 2  # one job per arm
    wall = lab.sub.reservations[got["candidate"]]["walltime_s"]
    assert (
        wall == lab.sub.job_walltime("poisson", 100, len(CASES) * SEEDS)
        and wall < 30 * 60
    )
    poll(lab, lambda: all(b in lab.sub.experiment for b in batches), "both experiments")
    jobs = {}
    for batch in batches:
        label = lab.sub.experiment[batch]["label"]
        poll(lab, lambda label=label: lab.api_clients["hidden"].get(f"/api/v1/experiments/{label}").json()["meta"].get("slurm_job_id"), "the job id")  # fmt: skip
        jobs[batch] = lab.api_clients["hidden"].get(f"/api/v1/experiments/{label}").json()["meta"]["slurm_job_id"]  # fmt: skip
    for batch, job_id in jobs.items():
        shown = subprocess.run(["scontrol", "show", "job", job_id], capture_output=True, text=True, check=True).stdout  # fmt: skip
        print(f"\n[{batch} job {job_id}]\n  " + " ".join(line for line in shown.split() if line.startswith(("Requeue", "TimeLimit", "QOS", "NumNodes"))))  # fmt: skip
        assert "Requeue=0" in shown
    poll(
        lab,
        lambda: all(lab.sub.experiment[b]["ended"] for b in batches),
        "both jobs to end",
    )
    for batch in batches:
        trials = [t for t in hidden if lab.sub.runs[t].batch == batch]
        assert {lab.sub.state(t) for t in trials} <= {"finished", "scored"}
        starts = sorted(lab.sub.results[t].started_at for t in trials)
        assert (
            starts[-1] > starts[0]
        )  # not all at once: later turns start after earlier ones ended
        row = subprocess.run(["sacct", "-j", jobs[batch], "-X", "-P", "-n", "-o", "ElapsedRaw,NNodes,State"], capture_output=True, text=True, check=True).stdout.strip().split("|")  # fmt: skip
        elapsed, nodes, state = int(row[0]), int(row[1]), row[2]
        assert (
            state == "COMPLETED" and elapsed < wall and elapsed >= 3 * HOLD_S
        )  # four turns of HOLD_S each, the last three at least
        charged = sum(read_state_json(lab.private / "state" / "runs" / t / "result.json", RunResult).charge_node_hours for t in trials)  # fmt: skip
        assert charged * 3600 == pytest.approx(
            nodes * elapsed, abs=len(trials) * 3.6
        )  # the charge is sacct's elapsed x nodes
