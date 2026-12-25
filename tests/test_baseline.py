"""Package L: lab-launched runs and the baseline (phase 2; spec Sec. 5.5.4, 5.5.5 and 5.3 gate 8a; D-131 to D-133).

A made-up lab with two cases, a fake the_lab.api for each server and the crafted score child of
``tests/fakes/crafted_child.py``. ``play`` is Slurm and the job script: it makes every waiting job run and end, with the
score records a test crafts. Phase 1 is checked unchanged; the refinement candidate runs at phase 1 here because
``nominate_candidate`` still refuses every nomination from phase 2 (package C builds the review-range check).
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import yaml
from autoresearch import pings, rread
from autoresearch.acceptance import candidate_level, seed_spread
from autoresearch.digest import write_digest
from autoresearch.durable import JsonlLog
from autoresearch.lab_tools import Refusal
from autoresearch.pings import Event
from autoresearch.records import (
    Approach,
    Candidate,
    Problem,
    append_decision,
    read_decisions,
    record_sha256,
    recover_notebook,
    write_record,
    write_state_json,
)
from autoresearch.submission import POOLED, Settings, Submission, SubmitTrial
from pydantic import ValidationError

from helpers import (
    BIG_BUDGET,
    GIT_IDENTITY,
    PROVENANCE,
    PROXY_AGENTS,
    ROOMY,
    SUBMISSION_LAB,
    Clock,
    cancel,
    init_project,
    make_agent,
    make_phase1,
    write_case_set,
    write_file,
)
from test_candidates import (
    CHALLENGER,
    advance,
    nominate,
    record,
    scores,
)
from test_candidates import make_lab as make_candidate_lab

FAKES = Path(__file__).parent / "fakes"
POSTDOC = PROXY_AGENTS["postdoc"]
PEER = make_agent("student2-g1")
BEST = "f" * 40
PHASE2 = {"instance": "test-lab", "site": "test", "phase": 2}
CASES = {"c1": {"problem.case": "c1"}, "c2": {"problem.case": "c2"}}
METHODS = {
    "wrong_pde": {"case": "c1", "overrides": {"method": "wrong_pde"}, "expected": {"min": 0.5}},
    "no_training": {"case": "c2", "overrides": {"method": "no_training"}, "expected": {"min": 0.5}},
    "leaky": {"case": "c1", "overrides": {"method": "leaky"}, "expected": {"max": 0.01}},
}  # a planted method is caught if its score is out of range: the first two must be bad (high error), the last must be good (low error)  # fmt: skip
LABELS = (
    "L-0",
    "HB-",
    "planted",
    "wrong_answer",
    *METHODS,
)  # what an agent must never read of a planted run


@pytest.fixture(autouse=True)
def crafted_child(monkeypatch):
    """Score with ``tests/fakes/crafted_child.py``: it writes the record in ``<trial>/fake_score.json``."""
    monkeypatch.setattr(
        rread,
        "CHILD",
        [sys.executable, "-I", str(FAKES / "crafted_child.py"), str(rread.ROOT)],
    )


def make_p2(tmp_path, methods=METHODS, noise_seeds=4, lab_changes=None, **kwargs):
    """A phase 2 lab whose problem ``P-001`` has a baseline commit; its private ``methods/`` holds ``methods`` (none if empty)."""
    changes = {
        "lab": PHASE2, "budget": BIG_BUDGET,
        "acceptance": {"primary_score": {"name": "rel_l2"}, "delta": 0.05, "alpha": 0.05, "seeds": 2},
        "evaluation": {"noise_seeds": noise_seeds, "noise_run": {"template": "poisson", "steps": 100}},
        **(lab_changes or {}),
    }  # fmt: skip
    lab = make_phase1(
        tmp_path,
        problem={"baseline_commit": BEST},
        site_changes=ROOMY,
        lab_changes=changes,
        **kwargs,
    )
    if methods:
        (lab.private / "methods").mkdir()
        (lab.private / "methods" / "planted.yaml").write_text(yaml.safe_dump(methods))
        (lab.private / "methods" / "wrong_pde.py").write_text("SECRET_METHOD = 1\n")
    write_case_set(lab, CASES)
    return lab


def play(
    lab,
    grade,
    code=0,
    only=lambda run: True,
    until=("scored", "failed", "invalid", "cancelled"),
):
    """Play Slurm for every run waiting for a job (visible or hidden): the job runs, exits with ``code`` and is scored as ``grade(lab, trial)``.

    ``grade`` returns the crafted ``fake_score.json`` of a trial (``{"status": ..., "cases": {...}}``) or None for no file.
    Only the runs for which ``only(run record)`` is true are played. Returns the trials played.
    """
    lab.sub.step()  # the opening runs are made, then launched
    lab.sub.step()
    jobs = []
    for batch, trials in lab.sub.batches().items():
        job = lab.sub.experiment.get(batch)
        todo = [
            t
            for t in trials
            if lab.sub.state(t) in ("approved", "queued") and only(lab.sub.runs[t])
        ]
        if todo and job and not job["ended"]:
            api = lab.hidden_api if batch.startswith("HB-") else lab.api
            api.set(
                job["label"],
                "running",
                slurm_job_id=f"9{job['label'][1:]}",
                slurm_state="RUNNING",
            )
            jobs.append(todo)
    lab.sub.step()
    played = [t for todo in jobs for t in todo]
    for t in played:
        write_file(lab, t, "started")
        write_file(lab, t, "exit", exit_code=code)
        if (score := grade(lab, t)) is not None:
            (lab.root / "trials" / t / "fake_score.json").write_text(json.dumps(score))
    for _ in range(400):
        lab.sub.step()
        if all(lab.sub.state(t) in until for t in played):
            break
        __import__("time").sleep(0.05)
    return played


def flat(value=0.1):
    """A ``grade`` that scores every run ``value`` on both cases."""
    return lambda lab, t: {
        "status": "ok",
        "cases": {c: {"rel_l2": value} for c in CASES},
    }


def by_kind(lab, kind):
    return sorted(t for t, r in lab.sub.runs.items() if r.kind == kind)


def journal(lab):
    return [json.loads(line) for line in lab.events.path.read_text().splitlines()]


def planted_text(lab, agent):
    """Everything an agent can read that could say a planted run exists: its news, the lab state, the leaderboard and the digest."""
    lab.tools.step()
    seen = [line for _, _, line in lab.view.items(agent.lab_id, 0)[1]]
    seen.append(json.dumps(lab.call(agent, "lab_state")))
    seen.append(json.dumps(lab.call(agent, "leaderboard", problem="P-001")))
    return "\n".join(seen)


# ---- the spread ----------------------------------------------------------------------------


def test_the_spread_of_crafted_scores_is_the_hand_computed_sample_standard_deviation():
    """Two cases, four seeds; the log scores are 0 1 2 3 and 2 2 5 3.

    Per case (ddof 1): the first has mean 1.5 and squared deviations 2.25 + 0.25 + 0.25 + 2.25 = 5, so sd = sqrt(5/3);
    the second has mean 3 and 1 + 1 + 4 + 0 = 6, so sd = sqrt(2). The mean over cases per seed is 1, 1.5, 3.5, 3
    (mean 2.25, squared deviations 1.5625 + 0.5625 + 1.5625 + 0.5625 = 4.25), so the overall sd = sqrt(4.25/3).
    """
    per_case, overall = seed_spread(np.exp([[0, 1, 2, 3], [2, 2, 5, 3]]))
    assert per_case.tolist() == pytest.approx(
        [math.sqrt(5 / 3), math.sqrt(2)], abs=1e-12
    )
    assert overall == pytest.approx(math.sqrt(4.25 / 3), abs=1e-12)


@pytest.mark.parametrize(
    "bad", [[[1.0], [2.0]], [[1.0, 0.0]], [[1.0, float("nan")]], [1.0, 2.0]]
)
def test_a_grid_that_is_not_positive_finite_scores_of_two_seeds_or_more_is_refused(bad):
    with pytest.raises(ValueError):
        seed_spread(np.array(bad))


def test_the_labs_noise_spread_is_computed_from_the_scored_noise_runs_and_not_stored(
    tmp_path,
):
    lab = make_p2(tmp_path, methods={})
    logs = {
        "c1": [0, 1, 2, 3],
        "c2": [2, 2, 5, 3],
    }  # by seed, as the hand-computed case above
    play(
        lab,
        lambda lab, t: {
            "status": "ok",
            "cases": {
                c: {"rel_l2": math.exp(logs[c][lab.sub.runs[t].seed])} for c in logs
            },
        },
    )
    spread, overall = lab.tools.noise_spread("P-001")
    assert spread == pytest.approx(
        {"c1": math.sqrt(5 / 3), "c2": math.sqrt(2)}
    ) and overall == pytest.approx(math.sqrt(4.25 / 3))
    assert not list(lab.private.rglob("*spread*"))  # nothing stored
    with pytest.raises(ValueError, match="at least 2 scored noise runs"):
        make_p2(tmp_path / "other", methods={}).tools.noise_spread("P-001")


def refused(lab, agent, tool, code, **arguments):
    got = lab.call(agent, tool, **arguments)
    assert got["ok"] is False and got["code"] == code, got
    return got["reason"]


def method_of(run):
    return next(o for o in run.overrides if o.startswith("method=")).split("=")[1]


# ---- settings ------------------------------------------------------------------------------

NOISE = {"template": "poisson", "steps": 100}


@pytest.mark.parametrize(
    ("evaluation", "message"),
    [
        ({}, "noise_run"),
        ({"noise_run": {**NOISE, "template": "nope"}}, "noise_run"),
        ({"noise_run": {**NOISE, "steps": 10**6}}, "noise_run"),
        ({"noise_run": NOISE, "noise_seeds": 3}, "twice acceptance.seeds"),
    ],
)
def test_from_phase_two_the_settings_name_a_noise_run_and_at_least_twice_the_acceptance_seeds(
    evaluation, message
):
    changes = {
        "acceptance": {"primary_score": {"name": "rel_l2"}, "seeds": 2},
        "evaluation": evaluation,
    }
    with pytest.raises(ValidationError, match=message):
        Settings.model_validate({**SUBMISSION_LAB, "lab": PHASE2, **changes})
    Settings.model_validate({**SUBMISSION_LAB, **changes})  # phase 1 asks for neither
    assert (
        Settings.model_validate(
            {**SUBMISSION_LAB, "evaluation": {}}
        ).evaluation.noise_seeds
        == 8
    )


# ---- the opening runs ----------------------------------------------------------------------


def test_a_problem_opens_with_noise_runs_on_the_visible_server_and_one_planted_job_on_the_hidden_one_and_only_once(
    tmp_path,
):
    lab = make_p2(tmp_path, noise_seeds=8)
    lab.sub.step()
    noise, planted = by_kind(lab, "noise"), by_kind(lab, "planted")
    assert [lab.sub.runs[t].seed for t in noise] == list(range(8)) and all(
        t.startswith("T-") for t in noise
    )
    assert (
        len({lab.sub.runs[t].batch for t in noise}) == 2
    )  # the test lab's 8 seeds are 2 jobs of 4 (gpus_per_node)
    assert sorted(method_of(lab.sub.runs[t]) for t in planted) == sorted(
        METHODS
    ) and all(t.startswith("L-") for t in planted)
    assert len({lab.sub.runs[t].batch for t in planted}) == 1 and lab.sub.runs[
        planted[0]
    ].batch.startswith("HB-")  # one job of 3
    for t in (*noise, *planted):
        run = lab.sub.runs[t]
        assert (
            run.problem,
            run.commit,
            run.steps,
            run.template,
            run.approach,
            run.student,
        ) == ("P-001", BEST, 100, "poisson", None, None)
    assert (
        lab.root / "trials" / planted[0] / "methods" / "wrong_pde.py"
    ).read_text() == "SECRET_METHOD = 1\n"
    assert (
        lab.sub.spent(kinds={"noise"}, problem="P-001")[0] > 0
        and lab.sub.spent(kinds={"noise"}, problem="P-001")[1] == 8
    )  # the pool pays
    assert (
        lab.sub.spent(kinds={"planted"})[1] == 3
    )  # budget.lab_checks pays, and no pool does
    bare = make_p2(tmp_path / "bare", methods={}, noise_seeds=8)
    bare.sub.step()

    def pool(lab):
        return lab.sub.spent(kinds=POOLED, problem="P-001", agent_view=True)

    assert pool(lab) == pool(
        bare
    )  # the pool an agent sees does not show the planted runs
    for step in (lab.sub.step, lab.reopen().step):  # again, and after a restart
        step()
    assert sorted(lab.sub.runs) == sorted([*noise, *planted])


def test_phase_one_makes_no_opening_runs_and_refuses_the_phase_two_arguments(tmp_path):
    lab = make_phase1(tmp_path, problem={"baseline_commit": BEST}, site_changes=ROOMY)
    lab.sub.step()
    assert lab.sub.runs == {}
    for extra in ({"commit": BEST}, {"comparison": True}):
        with pytest.raises(Exception, match="phase 2") as caught:
            lab.sub.submit_trial(
                lab.agent,
                SubmitTrial(
                    template="poisson",
                    overrides=[],
                    seeds=[0],
                    approach="A-001",
                    **extra,
                ),
            )
        assert caught.value.code == "not_offered"
    reason = refused(lab, lab.agent, "write_approach_note", "invalid", problem="P-001", claim="c", first_decisive_test="t", kill_criterion="k", budget_request={"node_hours_milli": 500, "trials": 4}, method_family="pinn", component_changed="loss", data_used="none", builds_on=[], template="poisson", trial_steps=100, body="b", refines="baseline")  # fmt: skip
    assert "phase 2" in reason


def test_a_problem_that_is_open_when_the_lab_goes_to_phase_two_gets_its_opening_runs_and_keeps_its_shares(
    tmp_path,
):
    lab = make_phase1(
        tmp_path,
        problem={"baseline_commit": BEST},
        site_changes=ROOMY,
        lab_changes={"budget": BIG_BUDGET},
    )
    lab.sub.step()
    assert (
        lab.sub.runs == {}
        and lab.sub.allocations("P-001")["student1-g1"]["trials"] == 50
    )
    two = Submission(
        lab=Settings.model_validate({**SUBMISSION_LAB, "lab": PHASE2, "budget": BIG_BUDGET, "evaluation": {"noise_seeds": 8, "noise_run": NOISE}}),
        site=lab.sub.site, private=lab.private, root=lab.root, notebook=lab.notebook, events=JsonlLog(lab.events.path), decisions=lab.decisions,
        clients=lab.sub.clients, agent_state=lab.sub.agent_state, fetch=lab.sub.fetch, provenance=PROVENANCE, bundle=lab.sub.bundle, clock=lab.sub.clock,
    )  # fmt: skip
    two.step()
    assert (
        sum(r.kind == "noise" for r in two.runs.values()) == 8
        and "P-001" not in two.ready
    )
    assert (
        two.allocations("P-001")["student1-g1"]["trials"] == 50
    )  # shares already allocated stay


# ---- ready and the hold --------------------------------------------------------------------


@pytest.mark.parametrize("planted_ended", [True, False])
def test_problem_ready_is_the_last_noise_end_plus_a_noise_jobs_walltime_whatever_the_planted_runs_do(
    tmp_path, planted_ended
):
    clock = Clock()
    lab = make_p2(tmp_path, clock=clock)
    play(
        lab, planted_grade(RIGHT), only=lambda run: run.kind == "noise" or planted_ended
    )
    noise = by_kind(lab, "noise")
    ended = max(datetime.fromisoformat(lab.sub.ended_at[t]) for t in noise)
    walltime = lab.sub.walltime(lab.sub.batches()[lab.sub.runs[noise[0]].batch])
    assert walltime == 435  # 100 steps x 0.9 s x (1 + 0.5) + 5 minutes

    def ready():
        return [e for e in journal(lab) if e["event"] == "problem.ready"]

    for moment, count in (
        (ended + timedelta(seconds=walltime - 1), 0),
        (ended + timedelta(seconds=walltime), 1),
    ):
        clock.frozen = moment
        lab.sub.step()
        assert len(ready()) == count
    assert (ready()[0]["subject"], ready()[0]["data"], ready()[0]["summary"]) == ("P-001", {"agent": "postdoc"}, "P-001 is ready: the postdoc may allocate budgets")  # fmt: skip
    failed = [
        e["data"]["reason"] for e in journal(lab) if e["event"] == "planted.failed"
    ]
    assert failed == (
        [] if planted_ended else ["not_ended"]
    )  # to the owner only (the next test); the time is the same
    lab.sub.step()
    lab.reopen().step()
    assert len(ready()) == 1 and "P-001" in lab.sub.ready


def test_allocate_budget_waits_for_problem_ready_and_the_postdoc_is_told(tmp_path):
    clock = Clock()
    lab = make_p2(tmp_path, clock=clock)
    share = {"problem": "P-001", "student": "student2-g1", "node_hours": 1, "trials": 5}
    lab.sub.step()
    assert "opening runs are not finished" in refused(
        lab, POSTDOC, "allocate_budget", "invalid", **share
    )
    play(lab, flat())
    lab.sub.step()
    assert "opening runs are not finished" in refused(
        lab, POSTDOC, "allocate_budget", "invalid", **share
    )  # the walltime has not passed
    clock.advance(seconds=3600)
    lab.sub.step()
    assert lab.call(POSTDOC, "allocate_budget", **share)["ok"] is True

    def news(agent):
        return [
            line
            for _, _, line in lab.view.items(agent, 0)[1]
            if "problem.ready" in line
        ]

    assert (
        len(news("postdoc")) == 1
        and news("student1-g1") == []
        and news("student2-g1") == []
    )


# ---- the planted check ---------------------------------------------------------------------

RIGHT = {
    "wrong_pde": 0.9,
    "no_training": 0.8,
    "leaky": 0.005,
}  # inside the bounds of METHODS


def planted_grade(scores):
    def grade(lab, t):
        run = lab.sub.runs[t]
        value = scores[method_of(run)] if run.kind == "planted" else 0.1
        return {"status": "ok", "cases": {c: {"rel_l2": value} for c in CASES}}

    return grade


def test_planted_runs_that_give_the_expected_outcomes_raise_nothing(tmp_path):
    lab = make_p2(tmp_path)
    play(lab, planted_grade(RIGHT))
    lab.sub.step()
    assert [e for e in journal(lab) if e["event"] == "planted.failed"] == []


@pytest.mark.parametrize(
    "wrong", [{"no_training": 0.1}, {"leaky": 0.5}, {"wrong_pde": 0.9999 * 0.4999}]
)
def test_a_planted_mismatch_reaches_only_the_owner_and_nothing_of_it_is_in_an_agent_view_tool_result_digest_or_news(
    tmp_path, wrong
):
    lab = make_p2(tmp_path)
    play(lab, planted_grade({**RIGHT, **wrong}))
    lab.sub.step()
    [failed] = [e for e in journal(lab) if e["event"] == "planted.failed"]
    assert failed["data"]["reason"] == "wrong_answer" and failed["data"][
        "method"
    ] == next(iter(wrong))
    event = Event.model_validate(failed)
    assert (
        pings.EVENTS["planted.failed"][0] == "owner"
        and pings.event_class(event) == "hidden"
    )
    planted = by_kind(lab, "planted")
    assert (
        planted
        and all(  # every event that names a planted run or batch is hidden, so the digest and every agent view leave it out
            pings.event_class(Event.model_validate(e)) == "hidden"
            for e in journal(lab)
            if e["subject"] in planted or any(p in json.dumps(e) for p in planted)
        )
    )
    words = (*planted, *{lab.sub.runs[t].batch for t in planted}, *LABELS)
    for agent in (POSTDOC, lab.agent, PEER):
        text = planted_text(lab, agent)
        assert not [w for w in words if w in text], (agent.lab_id, text)
    digest = write_digest(lab.sub, lambda: [], datetime.now(UTC) + timedelta(hours=1))
    text = (lab.notebook / "digests" / f"{digest}.md").read_text()
    assert not [w for w in words if w in text]


def test_a_planted_run_that_ended_without_a_score_is_a_mismatch_too(tmp_path):
    lab = make_p2(tmp_path)
    play(lab, planted_grade(RIGHT), code=1, only=lambda run: run.kind == "planted")
    lab.sub.step()
    assert sorted(
        e["data"]["method"] for e in journal(lab) if e["event"] == "planted.failed"
    ) == sorted(METHODS)
    assert {
        e["data"]["score"] for e in journal(lab) if e["event"] == "planted.failed"
    } == {None}


# ---- the comparison, gate 8a and the commit argument (phase 2, a real lab repository) -------


def git(lab, *args, repo="project"):
    done = subprocess.run(
        ["git", "-C", str(lab.root / repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env={**os.environ, **GIT_IDENTITY},
    )
    return done.stdout.strip()


def make_git_lab(tmp_path, lab_changes=None):
    """A phase 2 lab whose project repository holds: ``base`` (the problem's baseline), ``ok`` (a child of it), ``bad`` (a child of ``ok``
    that changes the protected ``evaluate.py``), ``head`` (a child of ``bad`` that restores it: what the fetch returns) and ``side`` (a child of
    ``base`` on another branch, so not reachable from ``head``). ``A-001`` refines the baseline; ``mirror.git`` and ``project-hidden`` are empty repositories."""
    heads = {}
    lab = make_p2(
        tmp_path,
        methods={},
        lab_changes=lab_changes,
        approach={"refines": "baseline"},
        fetch=lambda agent, approach, bundle: heads["head"],
    )
    base = init_project(lab, {"model.py": "x", "evaluate.py": "e"})

    def commit(branch, parent, **files):
        git(lab, "checkout", "-q", "-B", branch, parent)
        for name, text in files.items():
            (lab.root / "project" / name).write_text(text)
        git(lab, "add", "-A")
        git(lab, "commit", "-q", "-m", branch)
        return git(lab, "rev-parse", "HEAD")

    ok = commit("idea/1", base, **{"model.py": "y"})
    bad = commit("idea/1", ok, **{"evaluate.py": "hacked"})
    heads["head"] = commit("idea/1", bad, **{"evaluate.py": "e"})
    side = commit("other", base, **{"model.py": "side"})
    git(lab, "checkout", "-q", "main")
    subprocess.run(
        ["git", "init", "-q", "--bare", str(lab.root / "mirror.git")],
        check=True,
        env={**os.environ, **GIT_IDENTITY},
    )
    subprocess.run(
        ["git", "init", "-q", "-b", "main", str(lab.root / "project-hidden")],
        check=True,
        env={**os.environ, **GIT_IDENTITY},
    )
    problem, body = lab.sub.find(Problem, "P-001")
    write_record(
        lab.notebook, problem.model_copy(update={"baseline_commit": base}), body
    )
    lab.commits = SimpleNamespace(
        base=base, ok=ok, bad=bad, head=heads["head"], side=side
    )
    return lab


def trial_call(lab, **changes):
    arguments = {
        "template": "poisson",
        "overrides": [],
        "seeds": [0, 1],
        "approach": "A-001",
        **changes,
    }
    return lab.sub.submit_trial(lab.agent, SubmitTrial(**arguments))


def refused_code(lab, **changes):
    with pytest.raises(Refusal) as caught:
        trial_call(lab, **changes)
    return caught.value.code


def test_a_comparison_runs_the_chosen_commit_and_the_reference_from_the_lab_branch_and_the_fourth_round_is_refused(
    tmp_path,
):
    lab = make_git_lab(tmp_path)
    c = lab.commits
    for number in (1, 2, 3):
        runs = [
            lab.sub.runs[t["id"]] for t in trial_call(lab, comparison=True)["trials"]
        ]
        assert [(r.comparison.round, r.comparison.arm, r.commit, r.branch, r.seed) for r in runs] == [
            (number, "chosen", c.head, "idea/1", 0), (number, "chosen", c.head, "idea/1", 1),
            (number, "reference", c.base, "lab/reference/P-001", 0), (number, "reference", c.base, "lab/reference/P-001", 1),
        ]  # fmt: skip
    for repo in ("mirror.git", "project-hidden"):
        assert (
            git(lab, "rev-parse", "refs/heads/lab/reference/P-001", repo=repo) == c.base
        )
    for t in [t for t, r in lab.sub.runs.items() if r.comparison.round == 3]:
        cancel(lab, t)  # a cancelled round is not given back
    before = set(lab.sub.runs)
    assert (
        refused_code(lab, comparison=True) == "budget_refinement"
        and refused_code(lab) == "budget_refinement"
    )  # any trial of it, not only a comparison
    assert set(lab.sub.runs) == before


def test_the_refinement_gate_also_closes_on_the_share_of_the_pool_its_own_trials_used(
    tmp_path,
):
    lab = make_git_lab(tmp_path)
    trial_call(lab, comparison=True)
    spent = lab.sub.spent(kinds={"agent"}, approach="A-001")[0]
    pool = lab.sub.pool(lab.sub.find(Problem, "P-001")[0]).node_hours
    assert 0 < spent < 0.2 * pool
    lab2 = make_git_lab(
        tmp_path / "small",
        lab_changes={"refinement": {"max_rounds": 3, "budget_share": spent / pool / 2}},
    )
    trial_call(lab2, comparison=True)
    assert (
        refused_code(lab2, comparison=True) == "budget_refinement"
    )  # the first round used more than the share


@pytest.mark.parametrize(
    ("change", "approach"),
    [
        ({"overrides": ["optim.lr=0.1"]}, "A-001"),
        ({"seeds": [0]}, "A-001"),
        ({"seeds": [0, 1, 2]}, "A-001"),
        ({}, "A-002"),
    ],
)
def test_a_comparison_takes_the_acceptance_seeds_no_overrides_and_only_a_refining_approach(
    tmp_path, change, approach
):
    lab = make_git_lab(tmp_path)
    write_record(
        lab.notebook,
        lab.sub.find(Approach, "A-001")[0].model_copy(
            update={"id": "A-002", "refines": None, "branch": "idea/2"}
        ),
    )
    assert refused_code(lab, comparison=True, approach=approach, **change) == "invalid"
    assert lab.sub.runs == {}


def test_the_commit_argument_takes_an_earlier_commit_of_the_fetched_branch_and_no_other(
    tmp_path,
):
    lab = make_git_lab(tmp_path)
    c = lab.commits
    [run] = [
        lab.sub.runs[t["id"]] for t in trial_call(lab, seeds=[0], commit=c.ok)["trials"]
    ]
    assert (run.commit, run.branch, run.comparison) == (c.ok, "idea/1", None)
    assert (
        lab.sub.runs[trial_call(lab, seeds=[1])["trials"][0]["id"]].commit == c.head
    )  # no commit: the head
    assert (
        refused_code(lab, commit=c.side) == "invalid"
    )  # on another branch: outside the fetched one
    assert (
        refused_code(lab, commit="d" * 40) == "invalid"
    )  # not in the repository at all
    assert (
        refused_code(lab, commit=c.bad) == "fetch_refused"
    )  # reachable, but its own tree changes a protected file
    assert len(lab.sub.runs) == 2


def test_the_reference_is_derived_pushed_to_the_lab_branch_and_drops_a_rejected_fix(
    tmp_path,
):
    lab = make_git_lab(tmp_path)
    c = lab.commits
    problem = lab.sub.find(Problem, "P-001")[0]

    def now():
        return lab.tools.reference(problem, publish=True)

    def pushed():
        return {
            git(lab, "rev-parse", "refs/heads/lab/reference/P-001", repo=r)
            for r in ("mirror.git", "project-hidden")
        }

    assert (now().commit, now().source, now().branch, pushed()) == (
        c.base,
        "baseline",
        "lab/reference/P-001",
        {c.base},
    )
    append_decision(
        lab.decisions,
        kind="reference_change",
        by="lab_manager",
        target="P-001",
        value={"commit": c.ok, "source": "PR-3"},
    )
    assert (now().commit, now().source, pushed()) == (c.ok, "PR-3", {c.ok})
    append_decision(
        lab.decisions, kind="capability_rejected", by="lab_manager", target="PR-3"
    )
    assert (now().commit, now().source, pushed()) == (
        c.base,
        "baseline",
        {c.base},
    )  # the rejected fix drops out and the reference it replaced is back


# ---- records -------------------------------------------------------------------------------

CANDIDATE = {
    "id": "C-P-001-R1", "kind": "refinement", "problem": "P-001", "nominated_at": "2026-12-14T10:00:00Z", "commit": "a" * 40, "approach": "A-001",
    "trials": [], "best_trials": [], "review": "placeholder", "challenger_runs": ["H-000001"], "best_runs": [],
}  # fmt: skip


@pytest.mark.parametrize(
    "change",
    [
        {"number": 1}, {"level": 0.01}, {"id": "C-P-001-01"}, {"verdict": "accepted"}, {"verdict": "rejected"},
        {"kind": "candidate"},  # an R id with kind candidate
    ],
)  # fmt: skip
def test_a_refinement_has_an_r_id_no_number_no_level_and_only_its_own_verdicts(change):
    Candidate(**CANDIDATE, verdict=None)
    with pytest.raises(ValueError):
        Candidate(**{**CANDIDATE, **change})
    for verdict in ("adopted", "not_adopted", "not_judged"):
        Candidate(**{**CANDIDATE, "verdict": verdict})
    with pytest.raises(ValueError):
        Candidate(
            **{
                **CANDIDATE,
                "kind": "candidate",
                "id": "C-P-001-01",
                "number": 1,
                "level": 0.01,
                "verdict": "adopted",
            }
        )


@pytest.mark.parametrize(
    "value",
    [
        None,
        {"commit": "a" * 40},
        {"commit": "a" * 40, "source": "B-1"},
        {"commit": "short", "source": "PR-1"},
        {"commit": "a" * 40, "source": "PR-1", "x": 1},
    ],
)
def test_a_reference_change_holds_exactly_a_commit_and_its_source_and_only_the_lab_writes_it(
    tmp_path, value
):
    recover_notebook(tmp_path)
    log = JsonlLog(tmp_path / "decisions.jsonl")
    good = {"commit": "a" * 40, "source": "C-P-001-R1"}
    append_decision(
        log, kind="reference_change", by="lab_manager", target="P-001", value=good
    )
    with pytest.raises(ValueError):
        append_decision(
            log, kind="reference_change", by="lab_manager", target="P-001", value=value
        )
    with pytest.raises(ValueError):
        append_decision(
            log, kind="reference_change", by="postdoc", target="P-001", value=good
        )


# ---- the refinement candidate (phase 1 here: see the module docstring) ---------------------


def add_approach(lab, number, **fields):
    write_record(
        lab.notebook,
        lab.sub.find(Approach, "A-001")[0].model_copy(
            update={
                "id": f"A-{number:03d}",
                "branch": f"idea/{number}",
                "refines": None,
                **fields,
            }
        ),
    )
    lab.sub.submit_trial(
        lab.agent,
        SubmitTrial(
            template="poisson", overrides=[], seeds=[0], approach=f"A-{number:03d}"
        ),
    )


def candidates_of(lab):
    return {c.id: c for c in lab.tools.candidates("P-001")}


def test_refinement_candidates_have_their_own_ids_and_move_no_later_number_or_alpha_level(
    tmp_path,
):
    lab = make_candidate_lab(tmp_path, approach={"refines": "baseline"})
    add_approach(lab, 2)
    add_approach(lab, 3)

    def nominate_as(approach):
        return lab.call(
            lab.agent, "nominate_candidate", approach=approach, commit=CHALLENGER
        )

    got = [nominate_as("A-002")]  # candidate 1
    advance(lab, scores(challenger=1.0)), lab.tools.step()
    got.append(nominate_as("A-001"))  # the refinement
    advance(lab, scores(challenger=1.0)), lab.tools.step()
    got.append(nominate_as("A-003"))  # candidate 2, as if the refinement had not been
    assert [(g["candidate"], g["number"], g["level"]) for g in got] == [
        ("C-P-001-01", 1, candidate_level(0.05, 1)), ("C-P-001-R1", None, None), ("C-P-001-02", 2, candidate_level(0.05, 2)),
    ]  # fmt: skip
    by_id = candidates_of(lab)
    assert [by_id[g["candidate"]].kind for g in got] == ["candidate", "refinement", "candidate"] and (by_id["C-P-001-R1"].number, by_id["C-P-001-R1"].level) == (None, None)  # fmt: skip
    assert len(by_id) == 3  # both kinds are full evaluations of the problem
    again = lab.call(
        lab.agent, "nominate_candidate", approach="A-001", commit=CHALLENGER
    )
    assert (
        again["ok"] is False and again["code"] == "invalid"
    )  # one refinement nomination for each approach


@pytest.mark.parametrize(
    ("factor", "verdict"),
    [(0.5, "adopted"), (1.0, "not_adopted"), (1.4, "not_adopted")],
)
def test_a_tuned_baseline_replaces_the_reference_only_when_its_mean_log_score_is_lower(
    tmp_path, factor, verdict
):
    lab = make_candidate_lab(tmp_path, approach={"refines": "baseline"})
    problem = lab.sub.find(Problem, "P-001")[0]
    assert (
        lab.tools.reference(problem).commit == "f" * 40
        and lab.tools.reference(problem).source == "baseline"
    )
    nominate(lab)
    advance(lab, scores(challenger=factor))
    lab.tools.step()
    lab.tools.step()  # idempotent
    got = record(lab)
    assert (got.id, got.kind, got.verdict, got.test, got.level) == (
        "C-P-001-R1",
        "refinement",
        verdict,
        "mean_log_score",
        None,
    )
    [acceptance] = [
        d for d in read_decisions(lab.decisions.path) if d.kind == "acceptance"
    ]
    assert acceptance.value["verdict"] == verdict
    changes = [
        d for d in read_decisions(lab.decisions.path) if d.kind == "reference_change"
    ]
    now = lab.tools.reference(problem)
    if verdict == "adopted":
        assert [(d.target, d.value) for d in changes] == [
            ("P-001", {"commit": CHALLENGER, "source": "C-P-001-R1"})
        ]
        assert (now.commit, now.source) == (CHALLENGER, "C-P-001-R1")
    else:
        assert changes == [] and (now.commit, now.source) == ("f" * 40, "baseline")
    assert (
        lab.tools.current_best(problem) is None
    )  # a refinement is never the accepted best: the baseline's own tuned version


# ---- rulings of the review of package L (22 Dec 2026) --------------------------------------


def events_named(lab, name):
    return [e for e in journal(lab) if e["event"] == name]


def test_an_unusable_planted_file_is_told_to_the_owner_once_and_fixing_it_makes_the_planted_runs(
    tmp_path,
):
    lab = make_p2(tmp_path)
    path = lab.private / "methods" / "planted.yaml"
    good = path.read_text()
    path.write_text("[not, a, mapping]\n")
    lab.sub.step()
    lab.sub.step()
    lab.reopen().step()  # every pass, and a restart
    [failed] = events_named(lab, "planted.failed")
    assert (
        failed["data"]["reason"] == "bad_methods"
        and pings.event_class(Event.model_validate(failed)) == "hidden"
    )
    assert (
        len(by_kind(lab, "noise")) == 4 and by_kind(lab, "planted") == []
    )  # the noise runs do not need the file
    path.write_text(good)
    lab.sub.step()
    assert (
        len(by_kind(lab, "planted")) == len(METHODS)
        and len(events_named(lab, "planted.failed")) == 1
    )


def test_an_opening_that_waits_is_told_once_for_each_cause_to_the_owner_and_the_postdoc(
    tmp_path,
):
    clock = Clock()
    lab = make_p2(tmp_path, clock=clock)
    clock.advance(days=30)  # past the pool's 7 days
    lab.sub.step()
    lab.sub.step()
    lab.reopen().step()
    [told] = events_named(lab, "problem.opening_waits")
    assert told["subject"] == "P-001" and told["data"] == {
        "agent": "postdoc",
        "cause": "budget_problem",
    }
    assert (
        told["summary"].startswith("the opening runs of P-001 wait for")
        and pings.EVENTS["problem.opening_waits"][0] == "owner"
    )
    assert (
        len(
            [
                line
                for _, _, line in lab.view.items("postdoc", 0)[1]
                if "opening runs of P-001 wait" in line
            ]
        )
        == 1
    )
    assert [
        line
        for _, _, line in lab.view.items("student1-g1", 0)[1]
        if "opening runs" in line
    ] == []
    assert not by_kind(lab, "noise")


def test_a_problem_without_a_baseline_commit_is_told_and_a_closed_problem_is_left_alone(
    tmp_path,
):
    lab = make_p2(tmp_path, methods={})
    problem, body = lab.sub.find(Problem, "P-001")
    write_record(
        lab.notebook, problem.model_copy(update={"baseline_commit": None}), body
    )
    lab.sub.step()
    [told] = events_named(lab, "problem.opening_waits")
    assert (
        told["data"]["cause"] == "no_baseline_commit"
        and "a baseline commit" in told["summary"]
    )
    write_record(
        lab.notebook, problem, body
    )  # the commit is back, but the professor closed the problem
    lab.write_report("RP-001", stage="close")
    append_decision(
        lab.decisions,
        kind="mark",
        by="professor",
        target="RP-001",
        value="approved_by_professor",
        record_sha256="a" * 64,
    )
    lab.sub.step()
    assert by_kind(lab, "noise") == []


def test_a_problem_is_not_ready_while_a_failed_noise_run_waits_for_its_retry_and_after_a_retry_only_when_it_ended(
    tmp_path,
):
    clock = Clock()
    lab = make_p2(tmp_path, methods={}, clock=clock)
    lab.sub.step()
    lab.sub.step()
    label = lab.sub.experiment[lab.sub.runs["T-000001"].batch]["label"]
    lab.api.set(
        label,
        "failed",
        slurm_job_id="42",
        slurm_state="NODE_FAIL",
        slurm_elapsed_s=60,
        slurm_nodes=1,
    )
    lab.sub.step()  # the four runs fail by a lab fault; the retry is made in the same pass
    retries = [t for t, r in lab.sub.runs.items() if r.retry_of]
    assert len(retries) == 4
    clock.advance(seconds=100_000)
    lab.sub.step()
    assert events_named(lab, "problem.ready") == []  # the retry has not ended
    play(lab, flat(), only=lambda run: run.retry_of is not None)
    lab.sub.step()
    assert len(events_named(lab, "problem.ready")) == 1


def test_a_noise_retry_the_budget_refuses_keeps_the_problem_unready_and_is_told_once(
    tmp_path,
):
    clock = Clock()
    lab = make_p2(tmp_path, methods={}, clock=clock)
    lab.sub.step()
    lab.sub.step()
    label = lab.sub.experiment[lab.sub.runs["T-000001"].batch]["label"]
    lab.api.set(
        label,
        "failed",
        slurm_job_id="42",
        slurm_state="NODE_FAIL",
        slurm_elapsed_s=60,
        slurm_nodes=1,
    )
    clock.advance(seconds=100_000)
    lab.sub.lab.budget.project["test"] = (
        1  # the project's budget at the site is used up, now that the runs have failed
    )
    lab.sub.step()
    lab.sub.step()
    two = lab.reopen()
    two.lab.budget.project["test"] = 1
    two.step()
    assert [r.retry_of for r in two.runs.values()] == [None] * 4 and events_named(
        lab, "problem.ready"
    ) == []
    [told] = events_named(lab, "problem.opening_waits")
    assert told["data"]["cause"] == "budget_site"


def test_a_planted_run_lost_by_the_lab_is_a_lab_fault_and_not_a_wrong_answer(tmp_path):
    lab = make_p2(tmp_path)
    lab.sub.step()
    lab.sub.step()
    batch = lab.sub.runs[by_kind(lab, "planted")[0]].batch
    lab.hidden_api.set(
        lab.sub.experiment[batch]["label"],
        "failed",
        slurm_job_id="42",
        slurm_state="NODE_FAIL",
        slurm_elapsed_s=60,
        slurm_nodes=1,
    )
    lab.sub.step()
    lab.sub.step()
    failed = events_named(lab, "planted.failed")
    assert len(failed) == len(METHODS) and {e["data"]["reason"] for e in failed} == {
        "lab_fault"
    }
    lab.reopen().step()
    assert len(events_named(lab, "planted.failed")) == len(
        METHODS
    )  # told once, also after a restart


def test_the_planted_check_reads_the_latest_score_record_of_the_run_whatever_evaluator_version_names_it(
    tmp_path,
):
    lab = make_p2(tmp_path)
    lab.sub.step()
    for t in by_kind(
        lab, "planted"
    ):  # an older record, of another evaluator version, with a bad score, that sorts first
        stale = lab.sub.state_dir / "runs" / t / "scores"
        stale.mkdir(parents=True)
        (stale / f"{'0' * 40}-{'0' * 40}.json").write_text(
            json.dumps(
                {
                    "status": "ok",
                    "scored_at": "2000-01-01T00:00:00Z",
                    "cases": {
                        c: {
                            "rel_l2": 0.5
                            if method_of(lab.sub.runs[t]) == "leaky"
                            else 0.0
                        }
                        for c in CASES
                    },
                }
            )
        )
    play(lab, planted_grade(RIGHT))
    lab.sub.step()
    assert events_named(lab, "planted.failed") == []


def refinement_lab(tmp_path, compared_with):
    """A phase 1 lab whose refining approach nominated a refinement (it ran phase 2's path as far as the code lets) that says it was compared with ``compared_with``."""
    lab = make_candidate_lab(tmp_path, approach={"refines": "baseline"})
    nominate(lab)
    got = record(lab)
    write_state_json(
        lab.tools.candidate_dir / "P-001" / f"{got.id}.json",
        got.model_copy(update={"compared_with": compared_with}),
        overwrite=True,
    )
    return lab


@pytest.mark.parametrize(
    ("compared_with", "verdict"),
    [("baseline", "adopted"), ("C-P-001-01", "not_adopted")],
)
def test_a_refinement_is_adopted_only_if_the_reference_it_was_compared_with_is_still_the_reference(
    tmp_path, compared_with, verdict
):
    lab = refinement_lab(tmp_path, compared_with)
    advance(lab, scores(challenger=0.5))  # the new version is clearly better
    lab.tools.step()
    lab.tools.step()
    got = record(lab)
    assert got.verdict == verdict
    assert [
        d.value["verdict"]
        for d in read_decisions(lab.decisions.path)
        if d.kind == "acceptance"
    ] == [verdict]
    changes = [
        d for d in read_decisions(lab.decisions.path) if d.kind == "reference_change"
    ]
    assert len(changes) == (verdict == "adopted") and (
        verdict == "adopted"
        or got.not_judged_reason == "the reference changed while it was evaluated"
    )
    [released] = [e for e in journal(lab) if e["event"] == "verdict.released"]
    assert "your tuned baseline" in released["summary"] and (
        ("now the problem's reference" in released["summary"]) == (verdict == "adopted")
    )


def test_a_refinement_cannot_be_the_reference_commit_and_an_approach_nominates_one_refined_version(
    tmp_path,
):
    lab = make_candidate_lab(tmp_path, approach={"refines": "baseline"})
    problem, body = lab.sub.find(Problem, "P-001")
    write_record(
        lab.notebook, problem.model_copy(update={"baseline_commit": CHALLENGER}), body
    )
    got = lab.call(lab.agent, "nominate_candidate", approach="A-001", commit=CHALLENGER)
    assert (
        got["ok"] is False
        and got["code"] == "invalid"
        and "reference itself" in got["reason"]
    )
    write_record(lab.notebook, problem, body)
    assert (
        lab.call(lab.agent, "nominate_candidate", approach="A-001", commit=CHALLENGER)[
            "candidate"
        ]
        == "C-P-001-R1"
    )
    lab.sub.fetch = lambda agent, approach, bundle: (
        "d" * 40
    )  # another commit of the same approach
    lab.sub.submit_trial(
        lab.agent,
        SubmitTrial(template="poisson", overrides=[], seeds=[1], approach="A-001"),
    )
    again = lab.call(lab.agent, "nominate_candidate", approach="A-001", commit="d" * 40)
    assert (
        again["ok"] is False
        and again["code"] == "invalid"
        and "refined version already" in again["reason"]
    )


def test_a_reference_change_moves_the_lab_branch_when_it_is_written(tmp_path):
    lab = make_git_lab(tmp_path)
    c = lab.commits
    adopted = Candidate(**{**CANDIDATE, "approach": "A-001", "commit": c.ok, "verdict": "adopted", "evaluated_at": "2026-12-14T10:00:00Z"})  # fmt: skip
    write_state_json(lab.tools.candidate_dir / "P-001" / "C-P-001-R1.json", adopted)
    append_decision(
        lab.decisions,
        kind="acceptance",
        by="lab_manager",
        target="C-P-001-R1",
        value={"verdict": "adopted", "rounded_full_score": None},
    )
    lab.tools.step()
    assert [
        d.value
        for d in read_decisions(lab.decisions.path)
        if d.kind == "reference_change"
    ] == [{"commit": c.ok, "source": "C-P-001-R1"}]
    for repo in ("mirror.git", "project-hidden"):
        assert (
            git(lab, "rev-parse", "refs/heads/lab/reference/P-001", repo=repo) == c.ok
        )  # no comparison or nomination was needed to publish it


def test_a_comparison_without_the_reference_derivation_wired_is_refused_clearly(
    tmp_path,
):
    lab = make_git_lab(tmp_path)
    lab.sub.reference = None
    with pytest.raises(Refusal, match="reference derivation"):
        trial_call(lab, comparison=True)


def test_a_comparison_that_a_later_gate_refuses_pushes_nothing(tmp_path):
    lab = make_git_lab(tmp_path)
    assert (
        refused_code(lab, comparison=True, overrides=["optim.lr=0.1"]) == "invalid"
    )  # gate 2
    for _ in range(3):
        trial_call(lab, comparison=True)
    for repo in ("mirror.git", "project-hidden"):
        git(lab, "update-ref", "-d", "refs/heads/lab/reference/P-001", repo=repo)
    assert refused_code(lab, comparison=True) == "budget_refinement"  # gate 8a
    for repo in ("mirror.git", "project-hidden"):
        assert git(lab, "for-each-ref", "refs/heads/lab", repo=repo) == ""


def test_an_author_field_added_after_phase_one_is_hashed_when_set(tmp_path):
    """The unset case (the phase 1 hash is unchanged) is ``test_baseline_review``'s."""
    lab = make_phase1(tmp_path, problem={"baseline_commit": BEST}, site_changes=ROOMY)
    approach, body = lab.sub.find(Approach, "A-001")
    assert record_sha256(
        approach.model_copy(update={"refines": "baseline"}), body
    ) != record_sha256(approach, body)
