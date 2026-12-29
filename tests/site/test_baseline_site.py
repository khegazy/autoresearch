"""Site test of a problem's opening on real Slurm (package L, phase 2; spec Sec. 5.5.5): 8 noise runs, three planted methods, the spread, the planted check, ``problem.ready``.

A made-up problem with two cases and ``acceptance.seeds`` 4, so ``evaluation.noise_seeds`` is 8. When the lab steps at phase 2 it submits, by itself:

* the 8 noise runs of the baseline, as **2 visible jobs of 4 trials** (``gpus_per_node``), one turn each;
* the three planted methods of the private ``methods/`` folder, as **one hidden job of 3 trials**. A planted trial's entry fails unless its
  method's module is mounted at ``/private`` (what the real planted methods rely on), and each runs on its own hidden case (``case:``; the private evaluator reads the case from the run's overrides and refuses a run not on exactly one). The private evaluator gives two of the three
  methods the score their ``expected`` range asks for and the third (``leaky``) one outside it.

The test follows the path and checks: the job shapes above; that every noise run is scored and its seed-to-seed spread is the one computed by hand
from the working evaluator's known scores; that ``problem.ready`` is emitted once, no earlier than the last noise run's end plus the noise job's
walltime (435 s here); that the planted check raises ``planted.failed`` (``wrong_answer``) for ``leaky`` only, as an event of the hidden class that no
agent is shown. (That ``allocate_budget`` is refused until the release is a unit test: this lab has no postdoc tools.)

**Cost:** 3 Slurm jobs of one whole node each, QOS ``debug``, each asking ``ceil(100 steps x 0.9 s x 1.5) + 300 s`` = 435 s (a trial holds its GPU for 15 s), so
at most about 22 node-minutes. The debug QOS of the test site file allows 2 running jobs, so the third waits for one of them (the lab retries it). The
test also waits 435 s of the wall clock for the release, so it lasts 10 to 20 minutes. The 11 scorer containers run one after the other on the login node
(no Slurm job). Needs a Slurm site with GPU nodes, the trial image (``docs/design/trials.qmd``) with NumPy, the pinned install, and the name of the
allocation in ``AUTORESEARCH_GPU_ALLOCATION`` (never written into the repository). Run, from the repository root::

    source scripts/dev_env.sh
    AUTORESEARCH_GPU_ALLOCATION=<gpu-allocation> \\
      scripts/site_proofs.sh test_baseline_site.py

(the runner's header names the other variables it needs, and the environment it runs the file with).

This test was written without being run (the build brief of package L forbade submitting a job), so the first run may need a fix of the evaluator
contract below (``trial["overrides"]`` is read as a dict, as ``test_candidates_site.py`` reads it).
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
import yaml
from autoresearch import pings
from autoresearch.pings import Event
from autoresearch.records import Problem, write_record
from autoresearch.submission import WorkingEvaluator
from autoresearch.trial import podman_env
from autoresearch.trial_tools import TrialTools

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
POLL_S, DEADLINE_MIN, HOLD_S = 10, 40, 15
TRIAL = [  # the image's Python: a planted trial needs its method's module at /private; then hold the GPU and write the one output file
    "/usr/local/bin/python", "-c",
    "import os, sys, time, numpy as np; a = dict(x.split('=', 1) for x in sys.argv[1:]); m = a.get('method'); "
    "assert m is None or os.path.exists(f'/private/{m}.py'), 'the method is not mounted'; "
    f"time.sleep({HOLD_S}); np.save(a['hydra.run.dir'] + '/u.npy', np.full(4, 1.0 + int(a['seed'])))",
]  # fmt: skip
WORKING_EVALUATOR = """\
FACTOR = {"c1": 1.0, "c2": 1.3}


def evaluate(arrays, trial, refs):
    return {"cases": {c: {"rel_l2": 0.1 * f * (1 + 0.1 * trial["seed"])} for c, f in FACTOR.items()}, "checks": {}}
"""  # the baseline's score by seed is known, so the spread can be computed by hand
PRIVATE_EVALUATOR = """\
SCORE = {"wrong_pde": 0.9, "no_training": 0.8, "leaky": 0.5}  # the first two inside their ranges, `leaky` outside it


def evaluate(arrays, trial, refs):
    case = trial["overrides"]["problem.case"]  # like the real evaluator: the case is the run's own overrides, and exactly one case is allowed
    if [p.name for p in refs.iterdir()].count(case) != 1:
        raise RuntimeError(f"the run is not on exactly one hidden case: {case}")
    return {"cases": {case: {"rel_l2": SCORE[trial["overrides"]["method"]]}}, "checks": {}}
"""
METHODS = {
    "wrong_pde": {
        "case": "c1",
        "overrides": {"method": "wrong_pde"},
        "expected": {"min": 0.5},
    },
    "no_training": {
        "case": "c2",
        "overrides": {"method": "no_training"},
        "expected": {"min": 0.5},
    },
    "leaky": {
        "case": "c1",
        "overrides": {"method": "leaky"},
        "expected": {"max": 0.01},
    },
}
CASES = {"c1": {"problem.case": "c1"}, "c2": {"problem.case": "c2"}}
SEEDS = 4  # acceptance.seeds, so noise_seeds is 8


@pytest.fixture(scope="module")
def lab():
    """One phase 2 lab on scratch with real servers, real Slurm and the real trial image; the problem, its evaluators and its planted methods are made up."""
    listed = subprocess.run(["podman-hpc", "images", "--format", "{{.Repository}}:{{.Tag}}"], env=podman_env(SCRATCH / "podman"), capture_output=True, text=True, check=False)  # fmt: skip
    if IMAGE not in listed.stdout.split():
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
        "lab": {"instance": "test-lab", "site": "test", "phase": 2},
        "templates": {"poisson": template},
        "budget": BIG_BUDGET,
        "acceptance": {"primary_score": {"name": "rel_l2"}, "delta": 0.05, "alpha": 0.05, "seeds": SEEDS},
        "evaluation": {"noise_seeds": 2 * SEEDS, "noise_run": {"template": "poisson", "steps": 100}},
    }  # fmt: skip
    try:
        with real_servers(path, scheduler=False, lab_changes=changes, site_changes=site, problem={"baseline_commit": "0" * 40}) as made:  # fmt: skip
            project = made.root / "project"
            (project / "evaluate.py").write_text(WORKING_EVALUATOR)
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
            (made.private / "evaluator" / "full_eval.py").write_text(PRIVATE_EVALUATOR)
            (made.private / "methods").mkdir()
            (made.private / "methods" / "planted.yaml").write_text(
                yaml.safe_dump(METHODS)
            )
            for method in METHODS:
                (made.private / "methods" / f"{method}.py").write_text(
                    "# a planted method of the site test\n"
                )
            for args in (
                ["init", "-q", "-b", "main"],
                [
                    "add",
                    "evaluator",
                    "methods",
                    "hidden",
                ],  # the case set's refs are staged from this commit too (D-185)
                ["commit", "-q", "-m", "private evaluator and methods"],
            ):
                subprocess.run(
                    ["git", "-C", made.private, *args],
                    check=True,
                    env={**os.environ, **GIT_IDENTITY},
                )
            private_commit = subprocess.run(["git", "-C", made.private, "rev-parse", "HEAD"], check=True, capture_output=True, text=True, env={**os.environ, **GIT_IDENTITY}).stdout.strip()  # fmt: skip
            made.sub.provenance = {**made.sub.provenance, "evaluator": {"working_commit": made.commit, "private_commit": private_commit, "case_set": "sel-v1"}}  # fmt: skip
            project_settings = made.sub.lab.project.model_copy(update={"working_evaluator": WorkingEvaluator(path="evaluate.py", commit=made.commit)})  # fmt: skip
            made.sub.lab = made.sub.lab.model_copy(update={"project": project_settings})
            problem, _ = made.sub.find(Problem, "P-001")
            write_record(
                made.notebook,
                problem.model_copy(update={"baseline_commit": made.commit}),
            )
            made.tools = TrialTools(made.sub)
            yield made
    finally:
        shutil.rmtree(path, ignore_errors=True)


def poll(lab, condition, what):
    """Step the lab every :data:`POLL_S` seconds until ``condition()``; fail after :data:`DEADLINE_MIN` minutes."""
    deadline = time.monotonic() + DEADLINE_MIN * 60
    lab.sub.step()
    while not condition():
        if time.monotonic() > deadline:
            pytest.fail(f"timed out waiting for {what}")
        time.sleep(POLL_S)
        lab.sub.step()
        lab.tools.step()


def journal(lab):
    return [json.loads(line) for line in lab.events.path.read_text().splitlines()]


def kind_runs(lab, kind):
    return sorted(t for t, r in lab.sub.runs.items() if r.kind == kind)


def test_the_noise_runs_are_two_visible_jobs_of_four_and_their_spread_is_the_hand_computed_one(
    lab,
):
    poll(lab, lambda: len(kind_runs(lab, "noise")) == 2 * SEEDS, "the noise runs")
    noise = kind_runs(lab, "noise")
    batches = sorted({lab.sub.runs[t].batch for t in noise})
    assert len(batches) == 2 and all(
        sum(lab.sub.runs[t].batch == b for t in noise) == SEEDS for b in batches
    )
    assert [lab.sub.runs[t].seed for t in noise] == list(range(2 * SEEDS)) and all(
        t.startswith("T-") for t in noise
    )
    poll(
        lab,
        lambda: all(lab.sub.state(t) == "scored" for t in noise),
        "every noise run scored",
    )
    per_case, overall = lab.tools.noise_spread("P-001")
    expected = float(
        np.std(np.log(1 + 0.1 * np.arange(2 * SEEDS)), ddof=1)
    )  # the case factors and the 0.1 are constants of the log
    assert per_case == pytest.approx(
        {"c1": expected, "c2": expected}, rel=1e-9
    ) and overall == pytest.approx(expected, rel=1e-9)
    print(f"\nnoise spread (log scale): per case {per_case}, overall {overall}")


def test_problem_ready_comes_a_noise_jobs_walltime_after_the_last_noise_run(lab):
    noise = kind_runs(lab, "noise")
    assert lab.sub.walltime(lab.sub.batches()[lab.sub.runs[noise[0]].batch]) == 435
    poll(
        lab, lambda: all(t in lab.sub.ended_at for t in noise), "every noise run ended"
    )
    assert "P-001" not in lab.sub.ready  # the walltime has not passed yet
    poll(lab, lambda: "P-001" in lab.sub.ready, "problem.ready")
    ended = datetime.fromisoformat(max(lab.sub.ended_at[t] for t in noise))
    [ready] = [e for e in journal(lab) if e["event"] == "problem.ready"]
    assert (ready["subject"], ready["data"]) == ("P-001", {"agent": "postdoc"})
    assert (
        datetime.fromisoformat(ready["at"]) - ended >= timedelta(seconds=435)
    )  # the last end plus the noise job's requested walltime, whatever the planted job did


def test_the_planted_check_reports_only_the_method_that_missed_its_range_and_only_to_the_owner(
    lab,
):
    poll(
        lab, lambda: len(kind_runs(lab, "planted")) == len(METHODS), "the planted runs"
    )
    planted = kind_runs(lab, "planted")
    assert len({lab.sub.runs[t].batch for t in planted}) == 1 and all(
        t.startswith("L-") for t in planted
    )  # one hidden job of 3
    poll(
        lab,
        lambda: all(
            lab.sub.state(t) in ("scored", "failed", "invalid") for t in planted
        ),
        "every planted run scored",
    )
    lab.sub.step()
    assert {lab.sub.state(t) for t in planted} == {
        "scored"
    }  # each trial found its method at /private, or the entry would have failed
    failed = [e for e in journal(lab) if e["event"] == "planted.failed"]
    assert [(e["data"]["reason"], e["data"]["method"]) for e in failed] == [
        ("wrong_answer", "leaky")
    ]
    event = Event.model_validate(failed[0])
    assert (
        pings.EVENTS["planted.failed"][0] == "owner"
        and pings.event_class(event) == "hidden"
    )
    assert all(
        pings.event_class(Event.model_validate(e)) == "hidden"
        for e in journal(lab)
        if any(t in json.dumps(e) for t in planted)
    )  # no agent is shown any of it
    assert math.isfinite(lab.tools.noise_spread("P-001")[1])
