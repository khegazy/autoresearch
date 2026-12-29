"""Site test of a candidate's hidden evaluation on real Slurm (Track A, gaps G1 and G7): one nomination, two jobs, scoring, a verdict.

A made-up candidate with 4 made-up hidden cases and 4 seeds gives each arm 16 trials in one job; the job
script runs them on four lanes, one per GPU, four turns each (``trial.build_script``). Each trial holds its
GPU for a few seconds and writes a small ``u.npy``. Both arms run the one commit of the lab repository (the
baseline commit of the problem is set to it), so the verdict only has to be reached, not to be a particular
one. The test follows the whole path:

* the two jobs are submitted by the real ``sbatch`` together, each with ``Requeue=0`` (patch 15: the script says
  ``--no-requeue``), shown by ``scontrol show job``;
* the trials of an arm start in turns (at most four at a time) and every one of them ends;
* the walltime the lab asked for (``Submission.job_walltime``) is the one Slurm shows, and below 30 minutes;
* the lab's charge of each job is what ``sacct`` says;
* the lab scores each hidden run itself, in the scorer container (the trial image) with a private evaluator
  committed in a private repository (``evaluator/full_eval.py``, which also reads a reference of the case set), and
  ``TrialTools.step`` reaches a verdict (``accepted`` or ``rejected``) and writes the one ``acceptance`` decision.

**Cost:** 2 Slurm jobs of one whole node each, QOS ``debug`` (the walltime is below 30 minutes: ``ceil(100
steps x 0.9 s x 1.5 x 4 turns) + 300 s`` = 840 s, so at most 14 minutes requested per job, 28 node-minutes in
all); they run about 2 to 3 minutes each, four turns of 15 s of work plus the container starts. The 32 scorer
containers run one after the other on the login node (no Slurm job). Needs a Slurm site with GPU nodes, the
trial image (``docs/design/trials.qmd``) with NumPy, the pinned install, and the name of the allocation in
``AUTORESEARCH_GPU_ALLOCATION`` (never written into the repository)::

    source scripts/dev_env.sh
    AUTORESEARCH_GPU_ALLOCATION=<gpu-allocation> \\
      scripts/site_proofs.sh test_candidates_site.py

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
from autoresearch.records import (
    Problem,
    RunResult,
    read_decisions,
    read_state_json,
    write_record,
)
from autoresearch.submission import CancelTrial, SubmitTrial, WorkingEvaluator
from autoresearch.trial import podman_env
from autoresearch.trial_tools import NominateCandidate, TrialTools

from helpers import (
    BIG_BUDGET,
    GIT_IDENTITY,
    SUBMISSION_LAB,
    THE_LAB_PYTHON,
    real_servers,
    write_case_set,
)
from test_fetch_commit import git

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
TRIAL = [  # the image's Python: hold the GPU, then write the one output file the template names
    "/usr/local/bin/python", "-c",
    "import sys, time, numpy as np; a = dict(x.split('=', 1) for x in sys.argv[1:]); "
    f"time.sleep({HOLD_S}); np.save(a['hydra.run.dir'] + '/u.npy', np.full(4, 1.0 + int(a['seed'])))",
]  # fmt: skip
EVALUATOR = """\
import pathlib, random


def evaluate(arrays, trial, refs):
    case = trial["overrides"]["problem.case"]
    if (pathlib.Path(refs) / case / "ref.txt").read_text().strip() != "SECRET-REF":
        raise RuntimeError("the reference of the case was not given")
    value = 0.1 * (1 + 0.2 * int(case[1:])) * (1 + 0.05 * random.random())  # a little spread, so the rule has variation
    return {"cases": {case: {"rel_l2": value}}, "checks": {}}
"""  # the private evaluator: it needs the case's reference, and its score never depends on the arm
CASES = {f"c{i}": {"problem.case": f"c{i}"} for i in range(1, 5)}
SEEDS = 4


@pytest.fixture(scope="module")
def lab():
    """One lab on scratch with real servers, real Slurm and the real trial image; the case set is made up."""
    listed = subprocess.run(["podman-hpc", "images", "--format", "{{.Repository}}:{{.Tag}}"], env=podman_env(SCRATCH / "podman"), capture_output=True, text=True, check=False)  # fmt: skip
    if (
        IMAGE not in listed.stdout.split()
    ):  # ``image exists`` misses a migrated image (perlmutter.qmd Section 16)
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
            project = (
                made.root / "project"
            )  # the scorer exports the working evaluator's commit: an empty tree is no archive
            (project / "evaluate.py").write_text(
                "# the place of the working evaluator; the private evaluator is laid over this export\n"
            )
            git(project, "add", "evaluate.py")
            git(project, "commit", "-qm", "working evaluator")
            made.commit = git(project, "rev-parse", "HEAD")
            git(
                made.root / "project-hidden", "fetch", "-q", str(project), "HEAD"
            )  # the hidden server's clone must hold it too
            made.sub.fetch = lambda agent, approach, bundle: made.commit
            made.cases = made.private / "hidden" / "sel-v1"
            write_case_set(made, CASES)
            (made.private / "evaluator").mkdir()
            (made.private / "evaluator" / "full_eval.py").write_text(EVALUATOR)
            for args in (
                ["init", "-q", "-b", "main"],
                ["add", "evaluator", "hidden"],
                ["commit", "-q", "-m", "private evaluator"],
            ):  # the scorer exports the private evaluator and the case set's refs from this commit (D-185)
                subprocess.run(
                    ["git", "-C", made.private, *args],
                    check=True,
                    env={**os.environ, **GIT_IDENTITY},
                )
            private_commit = subprocess.run(["git", "-C", made.private, "rev-parse", "HEAD"], check=True, capture_output=True, text=True, env={**os.environ, **GIT_IDENTITY}).stdout.strip()  # fmt: skip
            made.sub.provenance = {**made.sub.provenance, "evaluator": {"working_commit": made.commit, "private_commit": private_commit, "case_set": "sel-v1"}}  # fmt: skip
            project = made.sub.lab.project.model_copy(update={"working_evaluator": WorkingEvaluator(path="evaluate.py", commit=made.commit)})  # fmt: skip
            made.sub.lab = made.sub.lab.model_copy(update={"project": project})
            problem, _ = made.sub.find(Problem, "P-001")
            write_record(
                made.notebook,
                problem.model_copy(update={"baseline_commit": made.commit}),
            )  # the current best is the one commit there is
            made.tools = TrialTools(made.sub)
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
        lab.tools.step()


def test_a_candidate_runs_as_two_jobs_that_cannot_be_requeued_and_turn_their_trials_over_four_lanes(
    lab,
):
    visible = lab.sub.submit_trial(lab.agent, SubmitTrial(template="poisson", seeds=[0], approach="A-001"))["trials"][0]["id"]  # fmt: skip
    lab.sub.cancel_trial(
        lab.agent, CancelTrial(trial=visible)
    )  # only so that the commit counts as run: nothing is submitted
    got = lab.tools.nominate_candidate(lab.agent, NominateCandidate(approach="A-001", commit=lab.commit))  # fmt: skip
    hidden = [t for t in lab.sub.runs if t.startswith("H-")]
    assert len(hidden) == 2 * len(CASES) * SEEDS
    batches = sorted({lab.sub.runs[t].batch for t in hidden})
    assert len(batches) == 2  # one job per arm
    wall = lab.sub.reservations[got["candidate"]]["walltime_s"]
    assert (
        wall
        == lab.sub.job_walltime(
            lab.sub.lab.templates["poisson"], 100, len(CASES) * SEEDS
        )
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
        assert {lab.sub.state(t) for t in trials} <= {
            "finished",
            "scored",
        }  # the job has ended; scoring follows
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
    # the lab scores every hidden run itself with the private evaluator and the case's reference, then judges
    poll(
        lab,
        lambda: lab.tools.candidates()[0].verdict is not None,
        "the scores and the verdict",
    )
    [candidate] = lab.tools.candidates()
    assert candidate.verdict in ("accepted", "rejected"), candidate.not_judged_reason
    for t in hidden:
        record = lab.tools.score(t, raw=True)
        assert lab.sub.state(t) == "scored" and set(record["cases"]) == {next(o.split("=")[1] for o in lab.sub.runs[t].overrides if o.startswith("problem.case="))}  # fmt: skip
    assert [d.value["verdict"] for d in read_decisions(lab.decisions.path) if d.kind == "acceptance"] == [candidate.verdict]  # fmt: skip
