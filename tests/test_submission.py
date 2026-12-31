"""Tests of ``autoresearch.submission``: the gates of spec Sec. 5.3 in order, budgets, caps, approvals, cancellation and the state machine.

The_lab.api is an in-memory fake here (``helpers.FakeLabApi``); ``test_submission_real_server.py``
runs the same path against the pinned server.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest
from autoresearch.lab_tools import TOOLS_PATH, Refusal, make_handler
from autoresearch.records import (
    Approach,
    RunRecord,
    RunResult,
    append_decision,
    read_decisions,
    read_state_json,
    write_record,
)
from autoresearch.submission import (
    CANCELLABLE,
    TERMINAL,
    TRANSITIONS,
    CancelTrial,
    SubmitTrial,
    Template,
    milli,
    reserved_milli,
    walltime_s,
    write_lab_files,
)

from helpers import (
    ROOMY,
    SUBMISSION_LAB,
    Clock,
    cancel,
    cap_config,
    end_job,
    events,
    make_agent,
    make_phase1,
    make_submission,
    refusal,
    running_job,
    states,
    submit,
    write_file,
)

TEMPLATE = Template.model_validate(SUBMISSION_LAB["templates"]["poisson"])


# --- arithmetic ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "config",
    [None, "conf/config.yaml", "poisson1d/conf/config.yaml", "a.b/c-d_e/config.yaml"],
)
def test_a_template_config_is_a_relative_yaml_path_or_null(config):
    template = SUBMISSION_LAB["templates"]["poisson"]
    assert Template.model_validate({**template, "config": config}).config == config
    assert Template.model_validate(template).config is None  # optional


@pytest.mark.parametrize(
    "config",
    [
        "/abs.yaml",
        "../c.yaml",
        "a/../../c.yaml",
        "c.yaml",  # no folder
        "config.yaml",
        "c.json",
        "c.yml",
        "c.yaml/",
        "a b.yaml",
        "a/$x.yaml",
        "",
        "conf",
    ],
)
def test_a_template_config_that_leaves_the_project_or_is_not_a_yaml_path_is_refused(
    config,
):
    with pytest.raises(ValueError, match="config"):
        Template.model_validate(
            {**SUBMISSION_LAB["templates"]["poisson"], "config": config}
        )


@pytest.mark.parametrize(
    ("hours", "expected"),
    [
        (0.5, 500),
        (2, 2000),
        ("0.001", 1),
        (0, 0),
        (8.25, 8250),
        (0.1 + 0.2, None),
        (0.0004, None),
        (-1, None),
    ],
)
def test_node_hours_become_exact_milli_node_hours_or_are_refused(hours, expected):
    if expected is None:
        with pytest.raises(ValueError, match="milli-node-hours"):
            milli(hours)
    else:
        assert milli(hours) == expected


@pytest.mark.parametrize(
    ("steps", "sps", "margin", "seconds"),
    [
        (100, 0.9, 0.5, 435),
        (1, 0.1, 0.5, 301),
        (50, 1.1, 0.0, 355),
        (1000, 0.9, 0.5, 1650),
        (1, 1.0, 0.0, 301),
    ],
)
def test_walltime_is_steps_times_seconds_times_margin_rounded_up_plus_five_minutes(
    steps, sps, margin, seconds
):
    template = TEMPLATE.model_copy(
        update={"seconds_per_step": sps, "walltime_margin": margin}
    )
    assert (
        walltime_s(template, steps) == seconds
    )  # 50 x 1.1 is 55.00000000000001 as a float: it must not round up to 56


@pytest.mark.parametrize(
    ("observed", "turns", "seconds"),
    [
        (None, 1, 435),  # no history: the template's 100 x 0.9 s = 90 s a run
        (60.0, 1, 435),  # a commit faster than the estimate does not shrink it
        (90.0, 1, 435),
        (245.0, 1, 668),  # 245 x 1.5 = 367.5 s, rounded up, and 300 s
        (
            245.0,
            10,
            3975,
        ),  # the live case: 40 runs on 4 GPUs are 10 turns of 245 s, above the 2450 s that timed out
        (0.1, 3, 705),
    ],
)
def test_walltime_uses_the_slower_of_the_estimate_and_the_observed_run_time(
    observed, turns, seconds
):
    assert walltime_s(TEMPLATE, 100, turns, observed) == seconds


def test_the_live_case_needed_more_than_the_walltime_it_got():
    live = TEMPLATE.model_copy(
        update={"seconds_per_step": 0.0035, "walltime_margin": 0.5}
    )
    assert (
        walltime_s(live, 40000, 10) == 2400
    )  # what the lab asked: 10 x 140 x 1.5 + 300
    assert (
        walltime_s(live, 40000, 10, 245.0) == 3975 > 2450
    )  # what it needed was about 2450


def test_observed_time_is_the_shortest_clean_run_of_the_same_commit_template_and_steps(
    tmp_path,
):
    lab = make_submission(tmp_path)
    sub = lab.sub
    first = [t["id"] for t in submit(lab, seeds=[0, 1, 2])["trials"]]
    commit = sub.runs[first[0]].commit
    assert sub.observed_s(commit, "poisson", 100) is None  # nothing has run
    times = [  # (start, finish, exit code): a first-turn run, a second-turn run that covers both turns, a crash
        ("2026-12-14T10:00:00Z", "2026-12-14T10:04:05Z", 0),
        ("2026-12-14T10:00:00Z", "2026-12-14T10:08:10Z", 0),
        ("2026-12-14T10:00:00Z", "2026-12-14T10:00:20Z", 1),
    ]
    for trial, (start, end, code) in zip(first, times, strict=True):
        sub.dump_result(trial, started_at=start, finished_at=end, exit_code=code)
    assert (
        sub.observed_s(commit, "poisson", 100) == 245.0
    )  # not 490 and not the crash's 20 s
    assert sub.observed_s("0" * 40, "poisson", 100) is None  # another commit
    assert sub.observed_s(commit, "poisson", 99) is None  # other steps
    assert sub.observed_s(commit, "other", 100) is None  # another template


def test_a_hidden_runs_time_never_sizes_what_an_agent_sees_and_a_reservation_never_looks_it_up(
    tmp_path,
):
    """Security review of D-088. (1) An agent's quote and charge come from visible runs only: a hidden run's duration
    moving them would tell the agent when hidden runs of its commit ran and how long they took. (2) A batch made under
    a reservation asks exactly what the reservation was sized with: ``observed_s=None`` there means "none known", and
    looking the history up again could ask a longer walltime than the reservation holds."""
    lab = make_submission(tmp_path)
    sub = lab.sub
    [hidden] = sub.add_batch("full_eval", template="poisson", overrides={}, seeds=[0], steps=100, commit="e" * 40, branch="main")  # fmt: skip
    sub.dump_result(hidden, started_at="2026-12-14T10:00:00Z", finished_at="2026-12-14T10:04:05Z", exit_code=0)  # fmt: skip
    assert (
        sub.observed_s("e" * 40, "poisson", 100) is None
    )  # a hidden run is never counted
    [visible] = sub.add_batch("baseline", template="poisson", overrides={}, seeds=[1], steps=100, commit="e" * 40, branch="main")  # fmt: skip
    assert sub.runs[visible].observed_s is None and sub.walltime([visible]) == 435
    sub.reserve("C-P-001-01", 1, 435)
    [held] = sub.add_batch("full_eval", template="poisson", overrides={}, seeds=[2], steps=100, commit="e" * 40, branch="main", reservation="C-P-001-01")  # fmt: skip
    assert sub.runs[held].observed_s is None and sub.walltime([held]) == 435


def test_a_slow_commit_gets_a_longer_walltime_and_it_stays_what_the_run_was_made_with(
    tmp_path,
):
    lab = make_submission(tmp_path)
    sub = lab.sub
    first = submit(lab)["trials"][0]["id"]
    assert sub.walltime([first]) == 435 and sub.runs[first].observed_s is None
    sub.dump_result(
        first,
        started_at="2026-12-14T10:00:00Z",
        finished_at="2026-12-14T10:04:05Z",
        exit_code=0,
    )
    second = submit(lab, seeds=[1])["trials"][0]["id"]
    assert sub.runs[second].observed_s == 245.0
    assert sub.walltime([second]) == 668 and sub.runs[second].reserved_node_hours == reserved_milli(668, 1) / 1000  # the charge uses the same seconds  # fmt: skip
    assert sub.qos_of(sub.walltime([second]), 1) == sub.qos_of(668, 1)
    sub.dump_result(first, started_at="2026-12-14T10:00:00Z", finished_at="2026-12-14T10:01:00Z", exit_code=0)  # history now says 60 s  # fmt: skip
    assert sub.observed_s(sub.runs[first].commit, "poisson", 100) == 60.0
    assert sub.walltime([second]) == 668 and sub.walltime([first]) == 435  # a run keeps the number it was made with  # fmt: skip


@pytest.mark.parametrize(
    ("seconds", "trials", "expected"),
    [
        (3600, 1, 1000),
        (3601, 1, 1001),
        (3600, 4, 250),
        (3601, 4, 251),
        (435, 1, 121),
        (435, 4, 31),
        (1, 4, 1),
        (14400, 4, 1000),
    ],
)
def test_a_trials_reserved_size_is_its_share_of_the_jobs_walltime_rounded_up(
    seconds, trials, expected
):
    assert reserved_milli(seconds, trials) == expected


# --- the state machine ---------------------------------------------------------------------


def test_every_non_terminal_state_has_an_exit_and_every_cancellable_state_can_be_cancelled():
    every = {a for a, _ in TRANSITIONS if a} | {b for _, b in TRANSITIONS}
    for state in every - TERMINAL:
        assert any(a == state for a, _ in TRANSITIONS), f"{state} has no exit"
    for state in CANCELLABLE:
        assert (state, "cancelled") in TRANSITIONS
    assert not any(a in TERMINAL for a, _ in TRANSITIONS), "a terminal state moves on"
    assert {"rejected", "cancelled", "failed", "invalid"} == TERMINAL


def test_a_move_outside_the_list_raises_and_an_unchanged_hold_writes_no_event(tmp_path):
    lab = make_submission(tmp_path)
    [trial] = submit(lab)["trials"]
    t = trial["id"]
    with pytest.raises(ValueError, match="not a transition"):
        lab.sub.move([t], "running")
    before = len(events(lab))
    lab.sub.move([t], lab.sub.state(t), waiting_for=lab.sub.last[t]["waiting_for"])
    assert len(events(lab)) == before


# --- gate 1: role, kind and approach --------------------------------------------------------


def test_a_submission_creates_pending_trials_a_run_record_and_a_trial_folder_and_is_approved_when_nothing_holds(
    tmp_path,
):
    lab = make_submission(tmp_path)
    result = submit(lab, seeds=[3, 5], overrides=["model.width=64"])
    assert [t["state"] for t in result["trials"]] == ["approved", "approved"]
    assert result["trials"][0]["waiting_for"] == []
    assert (
        result["reserved_node_hours"] == 2 * 0.061
    )  # 435 s on one node shared by two trials: 61 milli each
    first = result["trials"][0]["id"]
    run = read_state_json(
        lab.private / "state" / "runs" / first / "run.json",
        __import__("autoresearch.records", fromlist=["RunRecord"]).RunRecord,
    )
    assert (
        run.kind,
        run.student,
        run.problem,
        run.approach,
        run.seed,
        run.steps,
        run.overrides,
    ) == ("agent", "student1-g1", "P-001", "A-001", 3, 100, ["model.width=64"])
    assert (run.commit, run.branch, run.batch, run.reserved_node_hours) == (
        "e" * 40,
        "idea/1",
        "B-000001",
        0.061,
    )
    inputs = json.loads((lab.root / "trials" / first / "inputs.json").read_text())
    assert (
        inputs["seed"] == 3
        and inputs["steps"] == 100
        and inputs["overrides"] == {"model.width": 64}
    )
    assert [e["data"]["state"] for e in events(lab) if e["subject"] == first] == [
        "pending",
        "approved",
    ]


def test_seeds_beyond_gpus_per_node_make_further_batches(tmp_path):
    lab = make_submission(tmp_path)
    ids = [t["id"] for t in submit(lab, seeds=range(6))["trials"]]
    assert [lab.sub.runs[t].batch for t in ids] == ["B-000001"] * 4 + ["B-000002"] * 2
    assert (
        lab.sub.runs[ids[0]].reserved_node_hours == 0.031
        and lab.sub.runs[ids[5]].reserved_node_hours == 0.061
    )


@pytest.mark.parametrize("who", ["postdoc", "skeptic", "reviewer"])
def test_only_a_student_submits_and_a_phase_two_role_is_neither_offered_nor_let_through(
    tmp_path, who
):
    lab = make_submission(tmp_path)
    handler = make_handler(lab.sub.tools(), phase=1, lock=asyncio.Lock())
    other = make_agent("x-" + who, who)
    body = {"template": "poisson", "seeds": [0], "approach": "A-001"}
    status, listed = asyncio.run(handler(other, "GET", TOOLS_PATH, None))
    status_call, answer = asyncio.run(
        handler(other, "POST", f"{TOOLS_PATH}/submit_trial", body)
    )
    assert (status, listed["tools"], status_call) == (200, [], 200)
    assert (answer["ok"], answer["code"]) == (False, "role")
    assert lab.sub.runs == {}


def test_an_unknown_approach_and_a_peers_approach_look_alike(tmp_path):
    lab = make_submission(tmp_path)
    unknown, peer = (
        refusal(lab, approach="A-009"),
        refusal(lab, agent=make_agent("student2-g1")),
    )
    assert unknown.code == peer.code == "not_found"
    assert (
        unknown.reason.split()[-1] != peer.reason.split()[-1]
    )  # the id differs; nothing else tells them apart
    assert lab.sub.runs == {}


@pytest.mark.parametrize(
    ("status", "code"),
    [
        ("proposed", "approach_not_agreed"),
        ("abandoned", "approach_not_agreed"),
        ("agreed", None),
        ("student_choice_stands", None),
    ],
)
def test_the_approach_must_be_agreed_or_have_passed_its_objection_window(
    tmp_path, status, code
):
    lab = make_submission(tmp_path, approach={"status": status})
    if code:
        assert refusal(lab).code == code
    else:
        assert submit(lab)["trials"]


def test_the_template_must_be_the_approachs_and_the_steps_within_its_maximum(tmp_path):
    lab = make_submission(tmp_path, approach={"trial_steps": 20001})
    assert refusal(lab).code == "invalid"  # 20001 > max_steps
    lab = make_submission(tmp_path / "b")
    other = {
        "templates": {
            **SUBMISSION_LAB["templates"],
            "other": SUBMISSION_LAB["templates"]["poisson"],
        }
    }
    lab2 = make_submission(tmp_path / "c", lab_changes=other)
    assert refusal(lab2, template="other").code == "invalid"
    assert refusal(lab, template="nope").code == "invalid"


@pytest.mark.parametrize("seeds", [[], list(range(17)), [1, 1], [-1], [0, 1, 1]])
def test_seeds_are_one_to_four_nodes_worth_of_distinct_non_negative_integers(
    tmp_path, seeds
):
    lab = make_submission(tmp_path)
    assert refusal(lab, seeds=seeds).code == "invalid"
    assert lab.sub.runs == {}


def test_sixteen_seeds_are_accepted(tmp_path):
    assert len(submit(make_submission(tmp_path), seeds=range(16))["trials"]) == 16


# --- gate 2: overrides ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "override",
    [
        "+model.width=1",
        "++model.width=1",
        "~model.width",
        "hydra.run.dir=/x",
        "hydra=x",
        "model._target_=os.system",
        "seed=1",
        "trainer.steps=5",
        "other.key=1",
        "model.width",
        "model.width=${oc.env:HOME}",
        "model.width=[1,2]",
        "model.width={a: 1}",
        "model.width=a b",
        "model.width=" + "x" * 257,
    ],
)
def test_an_override_the_spec_forbids_is_invalid_and_leaves_nothing_behind(
    tmp_path, override
):
    lab = make_submission(tmp_path)
    assert refusal(lab, overrides=[override]).code == "invalid"
    assert lab.sub.runs == {} and list((lab.root / "trials").iterdir()) == []


def test_more_than_64_overrides_or_a_key_given_twice_is_invalid(tmp_path):
    lab = make_submission(tmp_path)
    assert (
        refusal(lab, overrides=[f"model.k{i}=1" for i in range(65)]).code == "invalid"
    )
    assert refusal(lab, overrides=["model.a=1", "model.a=2"]).code == "invalid"
    assert submit(lab, overrides=[f"model.k{i}=1" for i in range(64)])["trials"]


# --- the gates run in the spec's order ------------------------------------------------------


def test_gates_report_the_first_failure_in_spec_order(tmp_path):
    calls = []

    def fetch(agent, approach, bundle):
        calls.append(approach.id)
        raise Refusal("fetch_refused", "no")

    lab = make_submission(
        tmp_path, fetch=fetch, agent_state={"student1-g1": "paused"}, pool=None
    )
    assert (
        refusal(lab, overrides=["seed=1"]).code == "invalid" and calls == []
    )  # gate 2 before the fetch
    assert refusal(lab).code == "fetch_refused" and calls == [
        "A-001"
    ]  # gate 3 before the pause
    ok = make_submission(tmp_path / "ok", agent_state={"student1-g1": "paused"})
    assert refusal(ok).code == "paused"


def test_a_paused_student_with_no_budget_is_told_it_is_paused_before_the_budget(
    tmp_path,
):
    lab = make_submission(
        tmp_path,
        agent_state={"student1-g1": "paused"},
        lab_changes=cap_config(budget__project={"test": 0}),
    )
    assert refusal(lab).code == "paused"


# --- gate 7: budgets ------------------------------------------------------------------------
# One trial of 100 steps reserves 121 milli-node-hours (435 s on a node alone).


def tight(**budget):
    """``lab_changes`` with a smaller part of ``budget``."""
    changes = json.loads(json.dumps(SUBMISSION_LAB))
    for path, value in budget.items():
        node = changes["budget"]
        *parents, key = path.split("__")
        for p in parents:
            node = node[p]
        node[key] = value
    return changes


@pytest.mark.parametrize(("pool", "fits"), [(0.121, True), (0.120, False)])
def test_the_problem_pool_admits_a_call_that_fits_exactly_and_refuses_one_milli_hour_more(
    tmp_path, pool, fits
):
    lab = make_submission(
        tmp_path,
        lab_changes=tight(
            problem__default={"node_hours": pool, "trials": 10, "days": 7}
        ),
    )
    if fits:
        assert submit(lab)["reserved_node_hours"] == 0.121
    else:
        assert refusal(lab).code == "budget_problem"


def test_the_problem_pool_counts_trials_and_days_and_an_extension_raises_it(tmp_path):
    lab = make_submission(
        tmp_path,
        lab_changes=tight(problem__default={"node_hours": 10, "trials": 1, "days": 7}),
    )
    submit(lab)
    assert refusal(lab).code == "budget_problem"  # one trial allowed, one used
    append_decision(
        lab.decisions,
        kind="pool_extension",
        by="postdoc",
        target="P-001",
        value={"node_hours_milli": 10000, "trials": 2, "days": 7},
    )
    assert submit(lab, seeds=[1])["trials"]
    old = make_submission(
        tmp_path / "old",
        lab_changes=tight(problem__default={"node_hours": 10, "trials": 10, "days": 7}),
    )
    lab_old_problem = old.notebook / "problems" / "P-001" / "problem.md"
    lab_old_problem.write_text(
        re.sub(  # the first date is ``created_at``; matching it, not today's date, holds across midnight
            r"\d{4}-\d{2}-\d{2}",
            (datetime.now(UTC) - timedelta(days=8)).strftime("%Y-%m-%d"),
            lab_old_problem.read_text(),
            count=1,
        )
    )
    assert refusal(old).code == "budget_problem"  # open for 8 days, pool allows 7


def test_the_students_allocation_is_a_budget_of_its_own(tmp_path):
    lab = make_submission(tmp_path)
    append_decision(
        lab.decisions,
        kind="budget_allocation",
        by="postdoc",
        target="student1-g1",
        value={"problem": "P-001", "node_hours_milli": 120, "trials": 5},
    )
    assert (
        refusal(lab).code == "budget_student"
    )  # the latest allocation is 120 milli, a trial reserves 121
    append_decision(
        lab.decisions,
        kind="budget_allocation",
        by="postdoc",
        target="student1-g1",
        value={"problem": "P-001", "node_hours_milli": 121, "trials": 5},
    )
    assert submit(lab)["trials"]
    assert refusal(lab, seeds=[1]).code == "budget_student"
    nobody = make_submission(tmp_path / "n")
    nobody.decisions.path.write_text("")
    assert refusal(nobody).code == "budget_student"  # no allocation at all


def test_the_projects_budget_at_the_site_is_the_last_budget_checked(tmp_path):
    lab = make_submission(tmp_path, lab_changes=tight(project={"test": 0.12}))
    assert refusal(lab).code == "budget_site"
    both = make_submission(
        tmp_path / "b",
        lab_changes=tight(
            project={"test": 0.12},
            problem__default={"node_hours": 0.1, "trials": 5, "days": 7},
        ),
    )
    assert refusal(both).code == "budget_problem"  # the pool is checked before the site


def test_a_cancelled_trial_gives_its_reserved_size_back(tmp_path):
    lab = make_submission(
        tmp_path,
        lab_changes=tight(
            problem__default={"node_hours": 0.121, "trials": 10, "days": 7}
        ),
    )
    [t] = submit(lab)["trials"]
    assert refusal(lab, seeds=[1]).code == "budget_problem"
    lab.sub.cancel_trial(lab.agent, CancelTrial(trial=t["id"]))
    assert submit(lab, seeds=[1])["trials"]


def test_a_lab_fault_is_not_charged_to_the_student_but_still_to_the_pool(tmp_path):
    lab = make_submission(tmp_path)
    [t] = submit(lab)["trials"]
    lab.sub.move([t["id"]], "queued")
    lab.sub.move([t["id"]], "failed", failure="node_fault")
    assert lab.sub.spent(student="student1-g1", problem="P-001") == (0, 0)
    assert lab.sub.spent(problem="P-001") == (121, 1)


# --- gate 10: job slots and holds -----------------------------------------------------------


def launch_all(lab):
    """Run one step: approvals, holds, experiments."""
    lab.sub.step()


def test_a_student_has_at_most_max_jobs_jobs_and_the_third_waits_until_one_ends(
    tmp_path,
):
    lab = make_submission(tmp_path, site_changes=ROOMY)
    first, second, third = (submit(lab, seeds=[i])["trials"][0] for i in range(3))
    assert (first["state"], second["state"], third["state"]) == (
        "approved",
        "approved",
        "pending",
    )
    assert third["waiting_for"] == ["student_jobs"]
    launch_all(lab)
    assert sorted(lab.api.experiments) == [
        "e1",
        "e2",
    ]  # the third batch is not launched
    end_job(lab, "e1")
    launch_all(lab)
    assert lab.sub.state(third["id"]) == "approved" and sorted(lab.api.experiments) == [
        "e1",
        "e2",
        "e3",
    ]


def test_the_student_cap_counts_only_the_students_own_jobs_and_the_total_cap_counts_every_job(
    tmp_path,
):
    lab = make_submission(
        tmp_path, site_changes=ROOMY, lab_changes=cap_config(jobs__total_max=3)
    )
    for i in range(
        2
    ):  # two jobs the lab launches itself: no student, so they never count against a student's two
        lab.sub.add_batch(
            "noise",
            template="poisson",
            overrides={},
            seeds=[i],
            steps=100,
            commit="e" * 40,
            branch="main",
        )
    lab.sub.promote()
    mine = [submit(lab, seeds=[i])["trials"][0] for i in range(2)]
    assert (mine[0]["state"], mine[1]["state"]) == (
        "approved",
        "pending",
    )  # 3 jobs in all: the total cap, not the student cap
    assert mine[1]["waiting_for"] == ["total_jobs"]
    assert lab.sub.last[mine[0]["id"]]["waiting_for"] == []
    assert (
        states(lab)["T-000001"] == "approved" and states(lab)["T-000002"] == "approved"
    )


def test_with_no_total_cap_only_the_student_cap_applies(tmp_path):
    lab = make_submission(
        tmp_path, site_changes=ROOMY, lab_changes=cap_config(jobs__total_max=None)
    )
    for i in range(3):
        lab.sub.add_batch(
            "noise",
            template="poisson",
            overrides={},
            seeds=[i],
            steps=100,
            commit="e" * 40,
            branch="main",
        )
    lab.sub.promote()
    assert all(lab.sub.state(t) == "approved" for t in lab.sub.runs)


@pytest.mark.parametrize(
    "pause",
    [
        {"cause": "command", "since": "2026-12-13T00:00:00Z", "hold_queue": True},
        {"cause": "usage", "since": "2026-12-13T00:00:00Z", "hold_queue": False},
        "not json",  # an unreadable record holds the queue: pausing too much is the safe error
    ],
)
def test_a_held_queue_keeps_new_trials_pending_until_the_hold_is_lifted(
    tmp_path, pause
):
    lab = make_submission(tmp_path, site_changes=ROOMY)
    record = lab.private / "state" / "pause.json"
    record.write_text(pause if isinstance(pause, str) else json.dumps(pause))
    trial = submit(lab)["trials"][0]
    assert (trial["state"], trial["waiting_for"]) == ("pending", ["queue_hold"])
    record.unlink()  # the owner's resume, or the lab's own reading below the limit
    lab.sub.promote()
    assert (lab.sub.state(trial["id"]), lab.sub.last[trial["id"]]["waiting_for"]) == (
        "approved",
        [],
    )


def test_a_lab_paused_without_hold_queue_lets_trials_go_on(tmp_path):
    lab = make_submission(tmp_path, site_changes=ROOMY)
    (lab.private / "state" / "pause.json").write_text(
        json.dumps(
            {"cause": "command", "since": "2026-12-13T00:00:00Z", "hold_queue": False}
        )
    )
    assert submit(lab)["trials"][0]["state"] == "approved"


def test_the_short_qos_limits_hold_a_job_but_a_long_job_uses_the_other_qos(tmp_path):
    site = {
        "qos": {
            "full_node": "regular",
            "short": {
                "name": "debug",
                "max_minutes": 30,
                "max_running": 2,
                "max_queued": 1,
            },
        }
    }
    lab = make_submission(
        tmp_path,
        site_changes=site,
        lab_changes=cap_config(students__max_jobs=5, jobs__total_max=None),
    )
    one = submit(lab, seeds=[0])["trials"][0]
    two = submit(lab, seeds=[1])["trials"][0]
    assert (one["state"], two["state"], two["waiting_for"]) == (
        "approved",
        "pending",
        ["qos_limit"],
    )
    # 1300 steps ask for 2055 s, more than the 30 minutes of the debug QOS: that job uses the regular QOS, whose limits are not the debug ones.
    long_lab = make_submission(
        tmp_path / "long",
        site_changes=site,
        approach={"trial_steps": 1300},
        lab_changes=tight(approval__per_trial=5),
    )
    a, b = (submit(long_lab, seeds=[i])["trials"][0] for i in range(2))
    assert (a["state"], b["state"]) == ("approved", "approved")
    assert (
        long_lab.sub.qos_of(long_lab.sub.walltime([a["id"]]), 1) == "regular"
        and lab.sub.qos_of(lab.sub.walltime([one["id"]]), 1) == "debug"
    )


def test_a_batch_moves_whole_and_a_held_batch_does_not_hold_up_a_younger_one_that_can_run(
    tmp_path,
):
    lab = make_submission(
        tmp_path, site_changes=ROOMY, lab_changes=cap_config(students__max_jobs=1)
    )
    a = submit(lab, seeds=[0, 1])["trials"]
    b = submit(lab, seeds=[2, 3])["trials"]
    assert {t["state"] for t in a} == {"approved"} and {t["state"] for t in b} == {
        "pending"
    }
    lab.sub.add_batch(
        "noise",
        template="poisson",
        overrides={},
        seeds=[9],
        steps=100,
        commit="e" * 40,
        branch="main",
    )
    lab.sub.promote()
    assert (
        lab.sub.state("T-000005") == "approved"
    )  # the lab's own job has no student cap


# --- gate 9: large compute and approvals ----------------------------------------------------


def large(lab, **kwargs):
    """Submit a trial of 20000 steps: 27300 s, 7.6 node-hours, far above ``per_trial``."""
    return submit(lab, **kwargs)["trials"]


@pytest.fixture
def big(tmp_path):
    """A lab (with the flow tools, for a replace) whose approach asks for 20000 steps and whose student has a large allocation."""
    lab = make_phase1(
        tmp_path,
        approach={"trial_steps": 20000},
        lab_changes=tight(
            problem__default={"node_hours": 100, "trials": 100, "days": 7},
            project={"test": 1000},
        ),
    )
    append_decision(
        lab.decisions,
        kind="budget_allocation",
        by="postdoc",
        target="student1-g1",
        value={"problem": "P-001", "node_hours_milli": 100000, "trials": 50},
    )
    return lab


def approvals(lab):
    return lab.sub.approvals()


def decide(lab, request, value, **fields):
    append_decision(
        lab.decisions,
        kind="approval",
        by="professor",
        target=request.id,
        value=value,
        request_sha256=fields.pop("sha", request.sha256),
        **fields,
    )


def test_a_trial_above_per_trial_files_one_request_and_waits_for_it(big):
    [trial] = large(big)
    assert (trial["state"], trial["waiting_for"]) == ("pending", ["approval"])
    [(request, decision)] = approvals(big)
    assert (
        decision is None
        and request.id == "AR-0001"
        and request.requested_by == "student1-g1"
    )
    assert (request.subject.type, request.subject.target) == ("large_compute", "A-001")
    assert (
        request.subject.change["reserved_milli"] == 7584
        and request.subject.change["trials"][0]["walltime_s"] == 27300
    )
    assert [e["event"] for e in events(big, "approval.needed")] == ["approval.needed"]
    big.sub.step()
    assert big.api.experiments == {} and big.sub.state(trial["id"]) == "pending"


def test_a_call_above_per_batch_needs_approval_though_each_trial_is_small(tmp_path):
    lab = make_submission(
        tmp_path, approach={"trial_steps": 4000}
    )  # 4 seeds: 396 milli each, 1584 total, then 8 seeds: 3168
    append_decision(
        lab.decisions,
        kind="budget_allocation",
        by="postdoc",
        target="student1-g1",
        value={"problem": "P-001", "node_hours_milli": 9000, "trials": 50},
    )
    assert {t["waiting_for"] == [] for t in submit(lab, seeds=range(4))["trials"]} == {
        True
    }
    again = submit(lab, seeds=range(4, 12))["trials"]
    assert {tuple(t["waiting_for"]) for t in again} == {
        ("approval",)
    }  # 12 - 4 = 8 trials, 3168 milli > 2000


@pytest.mark.parametrize(("per_batch", "together"), [(0.5, False), (1.0, True)])
def test_small_calls_packed_into_one_job_may_not_pass_per_batch_unasked(
    tmp_path, per_batch, together
):
    """D-214: ``per_batch`` bounds the whole job (owner, Q-BUDGET-1 (a)). In the shared QOS a job costs its share of the node, so two
    one-trial calls (396 milli each, a quarter of a node) packed into one job make 792 milli; with a 0.5 node-hour limit the second
    call gets a job of its own (396, under the limit, so no approval) instead of joining unasked, and with 1.0 it joins as before.
    The live test lab's postdoc proposed splitting calls so that no approval would be needed."""
    from test_submission_holds import SHARED

    changes = tight(approval__per_batch=per_batch)
    changes["packing"] = {
        **changes.get("packing", {}),
        "wait_minutes": 10,
    }  # calls a part-filled job waits for
    lab = make_submission(tmp_path, approach={"trial_steps": 4000}, site_changes=SHARED, lab_changes=changes)  # fmt: skip
    append_decision(lab.decisions, kind="budget_allocation", by="postdoc", target="student1-g1", value={"problem": "P-001", "node_hours_milli": 9000, "trials": 50})  # fmt: skip
    [first], [second] = submit(lab, seeds=[0])["trials"], submit(lab, seeds=[1])["trials"]  # fmt: skip
    assert first["waiting_for"] != ["approval"] and second["waiting_for"] != [
        "approval"
    ]
    assert (first["batch"] == second["batch"]) is together


def test_a_join_that_would_cost_more_than_a_job_of_its_own_is_not_made(tmp_path):
    """D-214 review: two one-trial calls share a quarter-node shared job each way (396 milli a trial); a third joining them would
    take the job past ``qos.shared.max_gpus`` to a full node (1584) and be charged 792, so it runs in a job of its own for 396."""
    from test_submission_holds import SHARED

    changes = tight(approval__per_batch=10.0)
    changes["packing"] = {**changes.get("packing", {}), "wait_minutes": 10}
    lab = make_submission(tmp_path, approach={"trial_steps": 4000}, site_changes=SHARED, lab_changes=changes)  # fmt: skip
    append_decision(lab.decisions, kind="budget_allocation", by="postdoc", target="student1-g1", value={"problem": "P-001", "node_hours_milli": 9000, "trials": 50})  # fmt: skip
    first, second = submit(lab, seeds=[0]), submit(lab, seeds=[1])
    third = submit(lab, seeds=[2])
    assert (
        first["trials"][0]["batch"]
        == second["trials"][0]["batch"]
        != third["trials"][0]["batch"]
    )
    assert third["reserved_node_hours"] == pytest.approx(0.396)


@pytest.mark.parametrize(("per_trial", "needs"), [(0.121, False), (0.120, True)])
def test_the_per_trial_limit_is_exclusive_at_its_boundary(tmp_path, per_trial, needs):
    lab = make_submission(tmp_path, lab_changes=tight(approval__per_trial=per_trial))
    assert (submit(lab)["trials"][0]["waiting_for"] == ["approval"]) is needs


def test_a_second_request_for_the_same_approach_is_refused_while_the_first_is_open(big):
    large(big)
    assert refusal(big, seeds=[1]).code == "duplicate_open"
    assert len(big.sub.runs) == 1  # nothing was created by the refused call


def test_an_approval_applies_when_the_rebuilt_subject_has_the_same_hash(big):
    [trial] = large(big)
    [(request, _)] = approvals(big)
    decide(big, request, "approve")
    big.sub.step()
    assert (
        big.sub.state(trial["id"]) == "approved"
        and big.sub.last[trial["id"]]["waiting_for"] == []
    )
    assert sorted(big.api.experiments) == ["e1"]
    assert big.sub.last[trial["id"]]["approval"] == "AR-0001"
    big.sub.step()
    assert len(big.api.experiments) == 1  # applied once


def test_an_approval_does_not_carry_over_to_a_changed_approach(big):
    [trial] = large(big)
    [(request, _)] = approvals(big)
    path = next(big.notebook.glob("problems/*/approaches/A-001.md"))
    path.write_text(path.read_text().replace("claim: c", "claim: a bigger claim"))
    decide(big, request, "approve")
    big.sub.step()
    assert (
        big.sub.state(trial["id"]) == "pending" and big.api.experiments == {}
    )  # nothing launched on the old approval
    assert [d.value for r, d in approvals(big) if d and r.id == "AR-0001"] == ["stale"]
    new = [r for r, d in approvals(big) if d is None]
    assert [r.id for r in new] == ["AR-0002"] and new[0].sha256 != request.sha256
    assert big.sub.last[trial["id"]]["approval"] == "AR-0002" and big.sub.last[
        trial["id"]
    ]["waiting_for"] == ["approval"]
    decide(big, new[0], "approve")
    big.sub.step()
    assert big.sub.state(trial["id"]) == "approved"


def test_a_decision_that_names_another_hash_does_not_apply(big):
    [trial] = large(big)
    [(request, _)] = approvals(big)
    decide(big, request, "approve", sha="0" * 64)
    big.sub.step()
    assert big.sub.state(trial["id"]) == "pending" and big.api.experiments == {}
    assert read_decisions(big.decisions.path)[-1].value == "stale"


def test_cancelling_a_sibling_changes_the_batch_so_the_old_approval_goes_stale(big):
    a, b = large(big, seeds=[0, 1])
    [(request, _)] = approvals(big)
    big.sub.cancel_trial(big.agent, CancelTrial(trial=b["id"]))
    decide(big, request, "approve")
    big.sub.step()
    assert big.sub.state(a["id"]) == "pending" and big.api.experiments == {}
    assert [r.id for r, d in approvals(big) if d is None] == ["AR-0002"]


@pytest.mark.parametrize("value", ["reject", "send_back"])
def test_a_rejected_or_sent_back_request_rejects_its_trials(big, value):
    a, b = large(big, seeds=[0, 1])
    [(request, _)] = approvals(big)
    decide(big, request, value, reason="too much")
    big.sub.step()
    assert {big.sub.state(t["id"]) for t in (a, b)} == {
        "rejected"
    } and big.api.experiments == {}
    assert (
        big.sub.spent(student="student1-g1")[0] == 0
    )  # nothing is charged for a rejected trial
    assert (
        submit
    )  # the student may file a revised request at once (the old one is closed)
    assert large(big, seeds=[2])[0]["waiting_for"] == ["approval"]


def test_cancelling_every_held_trial_closes_the_request_and_a_resubmission_has_the_same_hash(
    big,
):
    [first] = large(big)
    [(request, _)] = approvals(big)
    big.sub.cancel_trial(big.agent, CancelTrial(trial=first["id"]))
    big.sub.step()
    assert [d.value for r, d in approvals(big)] == ["stale"]
    [second] = large(big)
    new = next(r for r, d in approvals(big) if d is None)
    assert (
        new.id == "AR-0002"
        and new.subject == request.subject
        and new.sha256 == request.sha256
    )  # spec Sec. 3.4, test (2)
    assert second["id"] != first["id"]


def test_an_approved_trial_needs_a_new_request_for_a_new_identical_batch(big):
    [trial] = large(big)
    [(request, _)] = approvals(big)
    decide(big, request, "approve")
    big.sub.step()
    [again] = large(big, seeds=[0])
    assert again["waiting_for"] == ["approval"] and [
        r.id for r, d in approvals(big) if d is None
    ] == ["AR-0002"]
    assert big.sub.state(trial["id"]) == "approved"


def test_beyond_the_open_request_cap_trials_wait_for_a_slot_and_the_request_is_filed_when_one_closes(
    tmp_path,
):
    lab = make_submission(
        tmp_path,
        approach={"trial_steps": 20000},
        lab_changes=tight(
            problem__default={"node_hours": 100, "trials": 100, "days": 7},
            project={"test": 1000},
        )
        | {"communication": {"max_open_requests": 1}},
    )
    append_decision(
        lab.decisions,
        kind="budget_allocation",
        by="postdoc",
        target="student1-g1",
        value={"problem": "P-001", "node_hours_milli": 100000, "trials": 50},
    )
    approach = next(lab.notebook.glob("problems/*/approaches/A-001.md"))
    second = approach.read_text().replace("id: A-001", "id: A-002")
    (approach.parent / "A-002.md").write_text(second)
    first = submit(lab)["trials"][0]
    capped = submit(lab, approach="A-002")["trials"][0]
    assert capped["waiting_for"] == ["approval_cap"] and len(approvals(lab)) == 1
    [(request, _)] = approvals(lab)
    decide(lab, request, "reject", reason="no")
    lab.sub.step()
    assert lab.sub.state(first["id"]) == "rejected"
    assert [r.subject.target for r, d in approvals(lab) if d is None] == ["A-002"]
    assert lab.sub.last[capped["id"]]["waiting_for"] == ["approval"]


def test_an_open_request_on_a_handed_approach_goes_stale_at_once_and_is_filed_again_for_the_successor(
    big,
):
    """D-255 follow-up: the request moves to the successor's name (cap and ``approval.needed``); the hand-over does not change the subject's hash, so it is the same subject."""
    old, new = "student1-g1", make_agent("student1-g2")
    [trial] = large(big)
    [(request, _)] = approvals(big)
    assert request.requested_by == old
    big.flow.close_replaced(old, new.lab_id)
    big.sub.step()
    by_id = {r.id: (r, d) for r, d in approvals(big)}
    [stale] = [d for r, d in by_id.values() if r.id == request.id]
    assert (stale.value, stale.by) == ("stale", "lab_manager") and new.lab_id in stale.reason  # fmt: skip
    refiled, decision = by_id["AR-0002"]
    assert decision is None and refiled.requested_by == new.lab_id
    assert refiled.subject == request.subject and refiled.sha256 == request.sha256
    assert big.sub.last[trial["id"]]["approval"] == "AR-0002" and big.sub.last[trial["id"]]["waiting_for"] == ["approval"]  # fmt: skip
    assert [e["data"]["agent"] for e in events(big, "approval.needed")] == [old, new.lab_id]  # fmt: skip
    assert big.sub.runs[trial["id"]].student == old  # the run keeps its submitter
    decide(big, refiled, "approve")
    big.sub.step()
    assert big.sub.state(trial["id"]) == "approved"


def test_a_decision_on_a_handed_request_is_addressed_to_the_successor_even_before_the_next_step(
    big,
):
    """D-259, low finding: the console's ``approval.decided`` went to the replaced student that filed the request."""
    old, new = "student1-g1", make_agent("student1-g2")
    large(big)
    [(request, _)] = approvals(big)
    assert big.sub.addressee(request) == old
    big.flow.close_replaced(old, new.lab_id)
    assert big.sub.addressee(request) == new.lab_id  # no step has refiled it yet


def test_a_request_on_an_approach_that_was_not_handed_is_left_alone_by_a_replace(big):
    [trial] = large(big)
    big.flow.close_replaced(
        "student9-g1", "student9-g2"
    )  # another student, with no approach
    big.sub.step()
    assert [(r.id, d) for r, d in approvals(big)] == [("AR-0001", None)]
    assert big.sub.last[trial["id"]]["approval"] == "AR-0001"


def test_trials_the_cap_deferred_are_filed_for_the_successor_of_a_handed_approach(
    tmp_path,
):
    lab = make_phase1(
        tmp_path,
        approach={"trial_steps": 20000},
        lab_changes=tight(problem__default={"node_hours": 100, "trials": 100, "days": 7}, project={"test": 1000})
        | {"communication": {"max_open_requests": 1}},
    )  # fmt: skip
    old, new = "student1-g1", make_agent("student1-g2")
    append_decision(lab.decisions, kind="budget_allocation", by="postdoc", target=old, value={"problem": "P-001", "node_hours_milli": 100000, "trials": 50})  # fmt: skip
    path = next(lab.notebook.glob("problems/*/approaches/A-001.md"))
    (path.parent / "A-002.md").write_text(
        path.read_text().replace("id: A-001", "id: A-002")
    )
    first = submit(lab)["trials"][0]  # the old student's one open request
    capped = submit(lab, approach="A-002")["trials"][0]
    assert capped["waiting_for"] == ["approval_cap"]
    record, body = lab.sub.find(Approach, "A-001")
    write_record(
        lab.notebook, record.model_copy(update={"status": "abandoned"}), body
    )  # stays with the old student; only A-002 is handed
    lab.flow.close_replaced(old, new.lab_id)
    lab.sub.step()
    assert lab.sub.last[first["id"]]["waiting_for"] == ["approval"]
    filed = {r.subject.target: r.requested_by for r, d in approvals(lab) if d is None}
    assert filed == {"A-001": old, "A-002": new.lab_id}  # each under its own cap
    assert lab.sub.last[capped["id"]]["waiting_for"] == ["approval"]
    assert lab.sub.runs[capped["id"]].student == old


def test_a_handed_request_waits_for_the_successors_cap_and_refuses_a_second_large_batch_until_it_is_filed(
    tmp_path,
):
    """Review of D-259: at its cap the successor's handed trial waits under no request and is filed when the cap frees; an open request on an approach refuses a second large batch whoever filed it."""
    lab = make_phase1(
        tmp_path,
        approach={"trial_steps": 20000},
        lab_changes=tight(problem__default={"node_hours": 100, "trials": 100, "days": 7}, project={"test": 1000})
        | {"communication": {"max_open_requests": 1}},
    )  # fmt: skip
    old, new = "student1-g1", make_agent("student1-g2")
    for who in (old, new.lab_id):
        append_decision(lab.decisions, kind="budget_allocation", by="postdoc", target=who, value={"problem": "P-001", "node_hours_milli": 100000, "trials": 50})  # fmt: skip
    path = next(lab.notebook.glob("problems/*/approaches/A-001.md"))
    (path.parent / "A-002.md").write_text(
        path.read_text().replace("id: A-001", "id: A-002").replace(old, new.lab_id)
    )
    submit(lab, approach="A-002", agent=new)  # the successor's one open request
    handed = submit(lab)["trials"][0]["id"]
    lab.flow.close_replaced(old, new.lab_id)
    assert refusal(lab, agent=new, seeds=[1]).code == "duplicate_open"  # the old student's request is still open on A-001  # fmt: skip
    lab.sub.step()
    assert (lab.sub.last[handed]["approval"], lab.sub.last[handed]["waiting_for"]) == (None, ["approval_cap"])  # fmt: skip
    [own] = [r for r, d in approvals(lab) if d is None]
    assert own.subject.target == "A-002"
    decide(lab, own, "reject", reason="no")
    lab.sub.step()
    [filed] = [r for r, d in approvals(lab) if d is None]
    assert (filed.requested_by, filed.subject.target) == (new.lab_id, "A-001")
    assert (lab.sub.last[handed]["approval"], lab.sub.last[handed]["waiting_for"]) == (filed.id, ["approval"])  # fmt: skip


def test_a_request_whose_trials_are_all_gone_closes_as_stale_on_the_next_step(big):
    [trial] = large(big)
    big.sub.cancel_trial(big.agent, CancelTrial(trial=trial["id"]))
    big.sub.step()
    assert [d.value for _, d in approvals(big)] == ["stale"]
    assert read_decisions(big.decisions.path)[-1].by == "lab_manager"


# --- launch and follow ----------------------------------------------------------------------


def test_an_approved_batch_gets_one_experiment_pinned_at_its_commit_with_the_job_script_and_limits(
    tmp_path,
):
    lab = make_submission(tmp_path)
    ids = [t["id"] for t in submit(lab, seeds=[0, 1])["trials"]]
    lab.sub.step()
    [exp] = lab.api.experiments.values()
    assert lab.api.ideas == [
        {"description": "B-000001", "parent_ids": [], "commit": "e" * 40}
    ]
    assert exp["meta"] == {
        "lab_batch_id": "B-000001", "lab_attempt": 1, "EXPECTED_COMMIT": "e" * 40,
        "slurm_options": {"time": "00:07:15", "qos": "debug"}, "requirements": {"kind": "gpu", "units": 2},
    }  # fmt: skip
    assert all(t in exp["script"] for t in ids) and "lab_batch" in exp["script"]
    assert [e["subject"] for e in events(lab, "trial.submit_intent")] == ["B-000001"]
    assert [e["data"] for e in events(lab, "trial.experiment")] == [
        {"attempt": 1, "label": "e1", "qos": "debug", "share": "1"}
    ]
    assert (
        read_state_json(
            lab.private / "state" / "runs" / ids[0] / "result.json",
            __import__("autoresearch.records", fromlist=["RunResult"]).RunResult,
        ).experiment_label
        == "e1"
    )
    lab.sub.step()
    assert (
        len(lab.api.experiments) == 1 and lab.hidden_api.experiments == {}
    )  # not created twice


def test_a_lab_launched_kind_takes_the_same_path_to_the_hidden_server(tmp_path):
    lab = make_submission(tmp_path)
    [trial] = lab.sub.add_batch(
        "full_eval",
        template="poisson",
        overrides={"model._target_": "pkg.Net"},
        seeds=[0],
        steps=100,
        commit="e" * 40,
        branch="main",
    )
    assert trial == "H-000001" and lab.sub.runs[trial].student is None
    lab.sub.step()
    assert lab.api.experiments == {} and list(lab.hidden_api.experiments) == ["e1"]
    assert lab.sub.state(trial) == "approved"


def test_the_lifecycle_from_a_job_id_to_a_finished_trial_and_its_measured_charge(
    tmp_path,
):
    lab = make_submission(tmp_path)
    ids, label = running_job(lab)
    assert {lab.sub.state(t) for t in ids} == {"queued"}
    write_file(lab, ids[0], "started", host="nid1", gpu="0")
    write_file(lab, ids[1], "started", host="nid1", gpu="1")
    lab.sub.step()
    assert [lab.sub.state(t) for t in ids] == ["running", "running", "queued", "queued"]
    write_file(lab, ids[0], "exit", exit_code=0, elapsed_s=30)
    write_file(lab, ids[1], "exit", exit_code=3, elapsed_s=30)
    lab.sub.step()
    assert (lab.sub.state(ids[0]), lab.sub.state(ids[1])) == ("finished", "failed")
    assert lab.sub.last[ids[1]]["failure"] == "nonzero_exit"
    write_file(
        lab, ids[2], "exit", exit_code=0
    )  # an exit without a started file passes through running
    lab.sub.step()
    assert lab.sub.state(ids[2]) == "finished"
    assert [e["data"]["state"] for e in events(lab) if e["subject"] == ids[2]] == [
        "pending",
        "approved",
        "queued",
        "running",
        "finished",
    ]
    end_job(lab, label, elapsed_s=1800, nodes=1)
    lab.sub.step()
    assert (
        lab.sub.state(ids[3]) == "failed"
        and lab.sub.last[ids[3]]["failure"] == "no_exit"
    )  # the job ended without its exit file
    assert lab.sub.experiment["B-000001"]["ended"] is True
    # The job's 500 milli-node-hours are shared by the 4 trials that were in it: 125 each, replacing the reserved 31.
    results = [
        json.loads((lab.private / "state" / "runs" / t / "result.json").read_text())
        for t in ids
    ]
    assert [r["charge_node_hours"] for r in results] == [0.125] * 4 and {
        r["charge_source"] for r in results
    } == {"sacct"}
    assert (
        results[0]["started_at"] == "2026-12-14T10:00:00Z"
        and results[0]["exit_code"] == 0
        and results[0]["slurm_job_id"] == "42"
    )
    assert lab.sub.spent(problem="P-001") == (500, 4)


@pytest.mark.parametrize(
    ("slurm_state", "failure"),
    [
        ("TIMEOUT", "walltime"),
        ("NODE_FAIL", "node_fault"),
        ("FAILED", "job_lost"),
        ("CANCELLED by 0", "job_lost"),
        ("CANCELLED+", "job_lost"),
        ("PREEMPTED", "job_lost"),
        ("BOOT_FAIL", "job_lost"),
        ("DEADLINE", "job_lost"),
        ("COMPLETED", "no_exit"),
        ("OUT_OF_MEMORY", "no_exit"),
        ("SUSPENDED", "no_exit"),
        ("", "no_exit"),
    ],
)
def test_a_trial_without_an_exit_file_when_its_job_ended_fails_for_the_reason_slurm_gives(
    tmp_path, slurm_state, failure
):
    lab = make_submission(tmp_path)
    [trial], label = running_job(lab, seeds=[0])
    write_file(lab, trial, "started")
    lab.sub.step()
    lab.api.set(label, "failed", slurm_state=slurm_state)
    lab.sub.step()
    assert (lab.sub.state(trial), lab.sub.last[trial]["failure"]) == ("failed", failure)


def test_a_job_that_is_reported_before_its_trials_started_does_not_confuse_the_trial_states(
    tmp_path,
):
    lab = make_submission(tmp_path)
    [t] = submit(lab)["trials"]
    lab.sub.step()
    lab.api.set("e1", "running", slurm_submit="unknown")
    lab.sub.step()
    assert lab.sub.state(t["id"]) == "submit_unknown"
    lab.api.set("e1", "running", slurm_submit="adopted", slurm_job_id="42")
    lab.sub.step()
    assert lab.sub.state(t["id"]) == "queued"


def test_an_unsettled_submission_that_fails_makes_the_trial_fail_as_lost_and_costs_nothing(
    tmp_path,
):
    lab = make_submission(tmp_path)
    [t] = submit(lab)["trials"]
    lab.sub.step()
    lab.api.set("e1", "running", slurm_submit="unknown")
    lab.sub.step()
    lab.api.set(
        "e1",
        "failed",
        error="slurm submit failed: sbatch gave no answer and no job exists",
        slurm_submit="failed",
    )
    lab.sub.step()
    assert (lab.sub.state(t["id"]), lab.sub.last[t["id"]]["failure"]) == (
        "failed",
        "submit_lost",
    )
    [retry] = [i for i, r in lab.sub.runs.items() if r.retry_of == t["id"]]
    assert (
        lab.sub.state(retry) == "approved"
    )  # made, promoted and launched in the same pass
    assert lab.sub.spent(problem="P-001") == (
        121,
        1,
    )  # only the retry's reservation: the lost original costs nothing


def test_a_failed_submission_is_submit_error_unless_slurm_names_a_limit_and_then_the_batch_waits_and_tries_again_as_attempt_two(
    tmp_path,
):
    clock = Clock()
    lab = make_submission(tmp_path, clock=clock)  # the site's query_interval is 5 s
    [a] = submit(lab)["trials"]
    lab.sub.step()
    lab.api.set(
        "e1",
        "failed",
        error="slurm submit failed: sbatch: error: Batch job submission failed: QOSMaxSubmitJobPerUserLimit",
    )
    lab.sub.step()
    assert (lab.sub.state(a["id"]), lab.sub.last[a["id"]]["waiting_for"]) == (
        "pending",
        ["qos_limit"],
    )  # the back-off: 5 s after attempt 1
    clock.advance(seconds=3)
    lab.sub.step()
    assert len(lab.api.experiments) == 1 and lab.sub.state(a["id"]) == "pending"
    clock.advance(seconds=3)
    lab.sub.step()
    assert [e["meta"]["lab_attempt"] for e in lab.api.experiments.values()] == [1, 2]
    lab.api.set(
        "e2", "failed", error="slurm submit failed: sbatch: error: invalid account"
    )
    lab.sub.step()
    assert (lab.sub.state(a["id"]), lab.sub.last[a["id"]]["failure"]) == (
        "failed",
        "submit_error",
    )
    assert lab.sub.spent(problem="P-001") == (0, 0)


def test_a_trial_cancelled_in_an_earlier_attempt_is_in_no_job_of_a_later_one(tmp_path):
    """D-256, low finding: ``in_job`` counted it, so the later attempt's trials were charged the size of a job one trial larger."""
    clock = Clock()
    lab = make_submission(tmp_path, clock=clock)
    a, b, c = (t["id"] for t in submit(lab, seeds=[0, 1, 2])["trials"])
    lab.sub.step()
    lab.api.set("e1", "failed", error="slurm submit failed: sbatch: error: Batch job submission failed: QOSMaxSubmitJobPerUserLimit")  # fmt: skip
    lab.sub.step()
    cancel(lab, a)  # cancelled while the batch waits, with the label of attempt 1
    assert lab.sub.state(a) == "cancelled" and lab.sub.results[a].experiment_label
    assert lab.sub.in_job([a, b, c]) == [b, c]
    clock.advance(seconds=6)
    lab.sub.step()
    assert [e["meta"]["lab_attempt"] for e in lab.api.experiments.values()] == [1, 2]
    assert lab.sub.in_job([a, b, c]) == [b, c]
    assert lab.sub.charges([a, b, c])[a] == 0 and lab.sub.charges([a, b, c])[b] == lab.sub.job_milli(lab.sub.walltime([b, c]), 2) // 2  # fmt: skip


def test_the_server_refusing_the_experiment_fails_the_batch_and_an_outage_waits_and_tries_again(
    tmp_path,
):
    lab = make_submission(tmp_path)
    [a] = submit(lab, seeds=[0])["trials"]
    lab.api.fail_next = 0  # connection refused
    lab.sub.step()
    assert lab.sub.state(a["id"]) == "approved" and lab.api.experiments == {}
    lab.api.fail_next = 503
    lab.sub.step()
    assert lab.sub.state(a["id"]) == "approved"
    lab.sub.step()
    assert list(lab.api.experiments) == ["e1"]
    assert (
        len(events(lab, "trial.submit_intent")) == 1
    )  # the intent is one fact, however many tries
    [b] = submit(lab, seeds=[1])["trials"]
    lab.api.fail_next = 422
    lab.sub.step()
    assert (lab.sub.state(b["id"]), lab.sub.last[b["id"]]["failure"]) == (
        "failed",
        "submit_error",
    )


def test_an_experiment_that_exists_for_the_batch_is_adopted_not_created_twice(tmp_path):
    lab = make_submission(tmp_path)
    [a] = submit(lab)["trials"]
    lab.api.experiments["e1"] = {
        "label": "e1",
        "status": "running",
        "error": None,
        "script": "",
        "meta": {"lab_batch_id": "B-000001", "lab_attempt": 1, "slurm_job_id": "7"},
    }  # a crash after the create call
    lab.sub.step()
    assert list(lab.api.experiments) == ["e1"] and lab.api.ideas == []
    lab.sub.step()
    assert lab.sub.state(a["id"]) == "queued"


def test_the_server_state_survives_a_restart_and_counters_are_rebuilt_from_the_records(
    tmp_path,
):
    lab = make_submission(tmp_path)
    ids, label = running_job(lab, seeds=[0, 1])
    write_file(lab, ids[0], "started")
    lab.sub.step()
    spent = lab.sub.spent(problem="P-001")
    again = lab.reopen()
    assert {t: again.state(t) for t in ids} == {ids[0]: "running", ids[1]: "queued"}
    assert again.spent(problem="P-001") == spent == (122, 2)
    assert again.experiment == {
        "B-000001": {
            "attempt": 1,
            "label": "e1",
            "qos": "debug",
            "share": "1",
            "ended": False,
        }
    }
    end_job(lab, label)
    again.step()
    assert again.experiment["B-000001"]["ended"] and again.state(ids[0]) == "failed"
    assert lab.reopen().experiment["B-000001"][
        "ended"
    ]  # the end of a job is a fact in the journal


def test_a_run_whose_creation_was_cut_off_before_its_first_event_is_cancelled_at_start(
    tmp_path,
):
    from autoresearch.scoring import create_run

    from helpers import run_record

    lab = make_submission(tmp_path)
    create_run(lab.private / "state", lab.root / "trials", "agent", record=run_record(student="student1-g1", problem="P-001", approach="A-001"), template="poisson", image="i", entry=["/p"], seed_key="seed", seed=0, steps_key="s", steps=10, outputs={"files": []}, overrides={}, overridable=[])  # fmt: skip
    again = lab.reopen()
    assert again.state("T-000001") == "cancelled" and again.spent(problem="P-001") == (
        0,
        0,
    )


def test_the_servers_resources_and_the_lab_files_are_prepared_in_both_clones(tmp_path):
    lab = make_submission(tmp_path)
    write_lab_files(lab.root, "test-lab", "module load x")
    lab.sub.configure_servers()
    for folder, api in (("project", lab.api), ("project-hidden", lab.hidden_api)):
        assert (lab.root / folder / ".the_lab" / "instance.id").read_text() == (
            "test-lab--visible\n" if folder == "project" else "test-lab--hidden\n"
        )
        assert (
            lab.root / folder / ".the_lab" / "preamble.sh"
        ).read_text() == "module load x\n"
        resource = api.resources["test"]
        assert (
            resource["capacity"] == 1024
            and resource["executor_config"]["account"] == "acct"
        )
        assert resource["executor_config"]["remote_base"].endswith(
            "/servers/"
            + ("thelab" if folder == "project" else "thelab-hidden")
            + "/jobs"
        )


# --- cancel_trial ---------------------------------------------------------------------------


def test_cancelling_a_pending_trial_removes_it_from_its_batch_and_leaves_its_siblings(
    big,
):
    a, b = large(big, seeds=[0, 1])
    assert cancel(big, a["id"]) == {
        "trial": a["id"],
        "state": "cancelled",
        "applied": True,
    }
    assert (big.sub.state(a["id"]), big.sub.state(b["id"])) == ("cancelled", "pending")
    assert not (
        big.root / "trials" / a["id"] / "cancel"
    ).exists()  # no job exists yet: no file is needed


def test_cancelling_an_approved_trial_before_its_experiment_exists_removes_it_from_the_script(
    tmp_path,
):
    lab = make_submission(tmp_path)
    ids = [t["id"] for t in submit(lab, seeds=[0, 1, 2, 3])["trials"]]
    cancel(lab, ids[1])
    lab.sub.step()
    script = lab.api.experiments["e1"]["script"]
    assert ids[1] not in script and ids[0] in script
    assert lab.api.experiments["e1"]["meta"]["requirements"]["units"] == 3


def test_cancelling_a_queued_trial_writes_a_cancel_file_and_keeps_the_job_for_its_siblings(
    tmp_path,
):
    lab = make_submission(tmp_path)
    ids, _ = running_job(lab)
    assert cancel(lab, ids[1])["state"] == "cancelled"
    assert (lab.root / "trials" / ids[1] / "cancel").exists()
    lab.sub.step()
    assert [lab.sub.state(t) for t in ids] == [
        "queued",
        "cancelled",
        "queued",
        "queued",
    ] and lab.api.cancelled == []
    assert (
        lab.sub.spent(problem="P-001")
        == (
            126,
            3,
        )
    )  # the cancelled trial costs nothing; the other three share the job's reserved 124 (42 each, rounded up)


def test_cancelling_a_running_trial_is_charged_like_any_trial_that_started(tmp_path):
    lab = make_submission(tmp_path)
    ids, label = running_job(lab, seeds=[0, 1])
    write_file(lab, ids[0], "started")
    lab.sub.step()
    cancel(lab, ids[0])
    assert (
        lab.sub.state(ids[0]) == "cancelled"
        and (lab.root / "trials" / ids[0] / "cancel").exists()
    )
    end_job(lab, label, elapsed_s=1800)
    lab.sub.step()
    # The job's 500 milli are shared by the trial that started and the one that stayed queued until the job ended; the cancelled
    # trial did start, so it pays its half.
    assert lab.sub.spent(student="student1-g1", problem="P-001")[0] == 250 + 250
    assert lab.sub.state(ids[0]) == "cancelled"


def test_cancelling_every_trial_of_a_batch_cancels_its_experiment_through_the_api_only_before_slurm_has_a_job(
    tmp_path,
):
    lab = make_submission(tmp_path)
    a, b = (t["id"] for t in submit(lab, seeds=[0, 1])["trials"])
    lab.sub.step()  # launched: no job id yet
    cancel(lab, a)
    lab.sub.step()
    assert lab.api.cancelled == []
    cancel(lab, b)
    lab.sub.step()
    assert lab.api.cancelled == ["e1"]
    lab.sub.step()  # the server now reports it cancelled: the slot is free
    assert lab.sub.experiment["B-000001"]["ended"] and lab.sub.spent(
        problem="P-001"
    ) == (0, 0)


def test_once_slurm_has_a_job_cancelling_every_trial_leaves_the_job_to_end_and_be_charged(
    tmp_path,
):
    # Issue cancelled_experiment_has_no_slurm_evidence: the API's cancel would do one scancel
    # and drop the accounting; the job script skips cancelled steps, so the job ends by itself.
    lab = make_submission(tmp_path)
    ids, label = running_job(lab, seeds=[0, 1])
    for trial in ids:
        cancel(lab, trial)
    lab.sub.step()
    lab.sub.step()
    assert lab.api.cancelled == [] and not lab.sub.experiment["B-000001"]["ended"]
    # Issue charge_final_cancelled_job: the job may still run and be charged, so until it ends its reservation stays counted
    # (pool, allocation, site) and the charge is not final.
    reserved = 2 * -(-lab.sub.job_milli(lab.sub.walltime(ids), 2) // 2)
    assert not any(lab.sub.charge_is_final(t) for t in ids)
    assert lab.sub.charges(ids) == dict.fromkeys(ids, reserved // 2)
    for where in ({"problem": "P-001"}, {"student": "student1-g1", "problem": "P-001"}, {"site": lab.sub.site.site}):  # fmt: skip
        assert lab.sub.spent(**where) == (reserved, 2)
    assert lab.sub.spent(problem="P-001", agent_view=True) == (reserved, 2)
    end_job(lab, label, elapsed_s=30)
    lab.sub.step()
    assert lab.sub.experiment["B-000001"]["ended"]
    assert all(lab.sub.charge_is_final(t) for t in ids)
    assert lab.sub.charges(ids) == {t: round(lab.sub.results[t].charge_node_hours * 1000) for t in ids}  # fmt: skip
    assert (
        lab.sub.spent(problem="P-001")[0] == 10
    )  # 30 s of one node is 9 milli (rounded up), shared by the 2 cancelled trials
    assert {lab.sub.state(t) for t in ids} == {"cancelled"}


def test_a_trial_cancelled_before_its_start_in_a_job_with_a_sibling_that_runs_is_free_and_its_share_stays_in_the_job(
    tmp_path,
):
    lab = make_submission(tmp_path)
    ids, label = running_job(lab, seeds=[0, 1])
    cancel(lab, ids[0])
    reserved = lab.sub.job_milli(lab.sub.walltime(ids), 2)
    assert lab.sub.charges(ids) == {
        ids[0]: 0,
        ids[1]: reserved,
    }  # the whole reservation is still counted
    assert lab.sub.spent(problem="P-001") == (reserved, 1)
    assert not lab.sub.charge_is_final(
        ids[0]
    )  # the sibling may be cancelled too, and the job then charges both
    write_file(lab, ids[1], "started")
    lab.sub.step()
    end_job(lab, label, elapsed_s=1800)
    lab.sub.step()
    assert lab.sub.charge_is_final(ids[0]) and lab.sub.charges(ids)[ids[0]] == 0
    assert lab.sub.spent(problem="P-001") == (
        500,
        1,
    )  # the job's 500 milli go to the trial that started


def test_a_trial_that_never_had_a_job_or_whose_job_has_ended_is_final_as_before(
    tmp_path,
):
    lab = make_submission(tmp_path)
    before, kept, doomed = (t["id"] for t in submit(lab, seeds=[0, 1, 2])["trials"])
    cancel(
        lab, before
    )  # cancelled before its experiment was made: not in the job at all
    lab.sub.step()
    assert lab.sub.charge_is_final(before) and lab.sub.charges([before, kept, doomed])[before] == 0  # fmt: skip
    cancel(lab, kept)
    cancel(lab, doomed)
    lab.sub.step()  # Slurm has no job: the lab cancels the experiment through the API
    assert lab.api.cancelled == ["e1"]
    lab.sub.step()
    assert lab.sub.experiment["B-000001"]["ended"]
    assert all(lab.sub.charge_is_final(t) for t in (before, kept, doomed))
    assert lab.sub.spent(problem="P-001") == (0, 0)
    [failed] = (t["id"] for t in submit(lab, seeds=[3])["trials"])
    lab.api.fail_next = 422  # the server refuses the experiment: no job
    lab.sub.step()
    assert lab.sub.last[failed]["failure"] == "submit_error" and lab.sub.charge_is_final(failed)  # fmt: skip


def test_a_cancel_asked_while_the_submission_is_unsettled_waits_for_it(tmp_path):
    lab = make_submission(tmp_path)
    a, b = (t["id"] for t in submit(lab, seeds=[0, 1])["trials"])
    lab.sub.step()
    lab.api.set("e1", "running", slurm_submit="unknown")
    lab.sub.step()
    assert cancel(lab, a) == {"trial": a, "state": "submit_unknown", "applied": False}
    cancel(lab, a)  # asking again changes nothing
    assert len(events(lab, "trial.cancel_requested")) == 1
    lab.api.set(
        "e1", "running", slurm_submit="adopted", slurm_job_id="7"
    )  # P3 found the job: the cancel is applied to the queued trial
    lab.sub.step()
    assert (lab.sub.state(a), lab.sub.state(b)) == ("cancelled", "queued")
    assert (lab.root / "trials" / a / "cancel").exists()


def test_a_cancel_asked_while_unsettled_ends_as_cancelled_not_failed_when_the_job_is_lost(
    tmp_path,
):
    lab = make_submission(tmp_path)
    [a] = (t["id"] for t in submit(lab, seeds=[0])["trials"])
    lab.sub.step()
    lab.api.set("e1", "running", slurm_submit="unknown")
    lab.sub.step()
    cancel(lab, a)
    lab.api.set(
        "e1",
        "failed",
        error="slurm submit failed: sbatch gave no answer and no job exists",
    )
    lab.sub.step()
    assert lab.sub.state(a) == "cancelled"


def test_the_cancel_request_survives_a_restart(tmp_path):
    lab = make_submission(tmp_path)
    [a] = (t["id"] for t in submit(lab, seeds=[0])["trials"])
    lab.sub.step()
    lab.api.set("e1", "running", slurm_submit="unknown")
    lab.sub.step()
    cancel(lab, a)
    assert lab.reopen().cancel_asked == {a}


@pytest.mark.parametrize("who", ["student2-g1", "nobody"])
def test_a_trial_that_is_not_the_callers_or_does_not_exist_is_not_found_in_the_same_words(
    tmp_path, who
):
    lab = make_submission(tmp_path)
    [t] = submit(lab)["trials"]
    target = t["id"] if who != "nobody" else "T-000099"
    with pytest.raises(Refusal) as caught:
        cancel(lab, target, make_agent("student2-g1"))
    assert (
        caught.value.code == "not_found" and caught.value.reason == f"no trial {target}"
    )


def test_a_lab_launched_run_is_not_a_students_to_cancel(tmp_path):
    lab = make_submission(tmp_path)
    [t] = lab.sub.add_batch(
        "noise",
        template="poisson",
        overrides={},
        seeds=[0],
        steps=100,
        commit="e" * 40,
        branch="main",
    )
    with pytest.raises(Refusal) as caught:
        cancel(lab, t)
    assert caught.value.code == "not_found"


@pytest.mark.parametrize("state", ["finished", "failed", "cancelled", "rejected"])
def test_a_trial_that_is_over_cannot_be_cancelled(tmp_path, state):
    lab = make_submission(tmp_path)
    [t] = (x["id"] for x in submit(lab)["trials"])
    path = {
        "finished": ["queued", "running", "finished"],
        "failed": ["queued", "failed"],
        "cancelled": ["cancelled"],
    }.get(state)
    if path:
        lab.sub.move([t], path[0]) if state != "cancelled" else None
        for step in path[1:] if state != "cancelled" else path:
            lab.sub.move([t], step)
    else:
        lab.sub.move([t], "pending")
        lab.sub.move([t], "rejected")
    with pytest.raises(Refusal) as caught:
        cancel(lab, t)
    assert caught.value.code == "invalid" and state in caught.value.reason


def test_every_cancellable_state_cancels(tmp_path):
    """Spec Sec. 4, cancel rows: pending, approved, queued and running cancel at once; submit_unknown records the request."""
    seen = {}
    for state in CANCELLABLE:
        lab = make_submission(tmp_path / state)
        [t] = (x["id"] for x in submit(lab)["trials"])
        path = {
            "pending": [],
            "approved": [],
            "submit_unknown": ["submit_unknown"],
            "queued": ["queued"],
            "running": ["queued", "running"],
        }[state]
        if state == "pending":
            lab.sub.move([t], "pending", waiting_for=["student_jobs"]) if lab.sub.state(
                t
            ) == "pending" else None
            lab.sub.last[t] = {**lab.sub.last[t], "state": "pending"}
        for step in path:
            lab.sub.move([t], step)
        seen[state] = cancel(lab, t)["applied"]
    assert seen == {
        "pending": True,
        "approved": True,
        "submit_unknown": False,
        "queued": True,
        "running": True,
    }


def test_every_run_record_either_path_writes_reads_back_through_the_one_model(tmp_path):
    """One file, one writer, one shape (review R5-5): agent trials and every lab-launched kind write ``run.json`` through ``RunRecord``."""
    from autoresearch.records import RunRecord

    lab = make_submission(tmp_path)
    submit(lab, seeds=[0, 1])
    for kind in ("noise", "baseline", "full_eval", "locked_test", "planted"):
        lab.sub.add_batch(
            kind,
            template="poisson",
            overrides={"model._target_": "pkg.Net"},
            seeds=[0],
            steps=100,
            commit="e" * 40,
            branch="main",
        )
    files = sorted((lab.private / "state" / "runs").glob("*/run.json"))
    assert len(files) == 7
    read = {f.parent.name: read_state_json(f, RunRecord) for f in files}
    assert {r.kind for r in read.values()} == {
        "agent",
        "noise",
        "baseline",
        "full_eval",
        "locked_test",
        "planted",
    }
    assert {t[0] for t in read} == {"T", "H", "L"}
    assert all(
        r.student is None and r.problem is None
        for t, r in read.items()
        if r.kind != "agent"
    )
    assert json.loads(files[0].read_text())["trial"] == files[0].parent.name


# --- adversarial review of package 9b (docs/notes/research/2026-12-13_review_wp9b.md) ----------


@pytest.mark.parametrize("status", ["failed", "cancelled"])
def test_a_job_that_ran_while_the_lab_was_not_looking_is_followed_and_charged_not_a_submit_error(
    tmp_path, status
):
    # The lab saw the experiment created, then (a restart, a long step) next sees it ended with a
    # Slurm job id: the job ran, so its trials were queued and their files tell what happened.
    lab = make_submission(tmp_path)
    a, b = (t["id"] for t in submit(lab, seeds=[0, 1])["trials"])
    lab.sub.step()
    write_file(lab, a, "started")
    write_file(lab, a, "exit", exit_code=0)
    write_file(lab, b, "started")
    lab.api.set(
        "e1",
        status,
        slurm_job_id="42",
        slurm_state="COMPLETED",
        slurm_elapsed_s=1800,
        slurm_nodes=1,
    )
    lab.reopen().step()
    sub = lab.reopen()
    assert (sub.state(a), sub.state(b), sub.last[b]["failure"]) == (
        "finished",
        "failed",
        "no_exit",
    )
    assert sub.spent(student="student1-g1", problem="P-001") == (500, 2)


def test_a_trial_that_started_before_its_cancel_was_seen_is_charged(tmp_path):
    # The job script wrote `started`, but no step has read it yet when the student cancels.
    lab = make_submission(tmp_path)
    ids, label = running_job(lab, seeds=[0, 1])
    write_file(lab, ids[0], "started")
    cancel(lab, ids[0])
    assert lab.sub.results[ids[0]].started_at is not None
    end_job(lab, label, elapsed_s=1800)
    lab.sub.step()
    assert lab.sub.spent(student="student1-g1", problem="P-001")[0] == 500


def test_a_trial_that_exited_before_its_cancel_was_seen_cannot_be_cancelled(tmp_path):
    lab = make_submission(tmp_path)
    [t], _ = running_job(lab, seeds=[0])
    write_file(lab, t, "started")
    write_file(lab, t, "exit", exit_code=0)
    with pytest.raises(Refusal) as caught:
        cancel(lab, t)
    assert caught.value.code == "invalid" and lab.sub.state(t) == "finished"


def test_a_lab_yaml_without_jobs_keeps_the_builds_cap_of_four():
    from autoresearch.submission import Settings

    lab_yaml = {k: v for k, v in SUBMISSION_LAB.items() if k != "jobs"}
    assert Settings.model_validate(lab_yaml).jobs.total_max == 4
    assert (
        Settings.model_validate(
            {**lab_yaml, "jobs": {"total_max": None}}
        ).jobs.total_max
        is None
    )


def test_the_pool_closes_when_its_days_have_passed_not_a_day_later(tmp_path):
    lab = make_submission(
        tmp_path,
        lab_changes=tight(problem__default={"node_hours": 10, "trials": 10, "days": 7}),
    )
    path = lab.notebook / "problems" / "P-001" / "problem.md"
    created = datetime.now(UTC) - timedelta(days=7, hours=12)
    text = path.read_text()
    import re as _re

    path.write_text(
        _re.sub(
            r"created_at: '?[0-9T:\-]+Z'?",
            f"created_at: '{created.strftime('%Y-%m-%dT%H:%M:%SZ')}'",
            text,
            count=1,
        )
    )
    assert refusal(lab).code == "budget_problem"  # open 7.5 days, the pool allows 7


REACHED: Counter = Counter()  # what the random sequences did, summed over the seeds


@pytest.mark.parametrize("seed", range(12))
def test_no_sequence_of_calls_steps_job_events_and_restarts_exceeds_the_job_caps(
    tmp_path, seed
):
    """Random sequences of submits, cancels, lab-launched batches, candidate reservations, steps, clock ticks, job events (node failures that make retries included) and restarts.

    After every operation, the experiments the servers have not ended (the Slurm jobs that can
    exist) number at most ``jobs.total_max`` = 4, and a student's at most ``students.max_jobs`` = 2.
    Packing is on (3 minutes), so calls of one seed join waiting batches. No batch has more
    trials than a node has GPUs, no trial has two retries, no retry is retried, and a candidate
    has no more batches than it reserved jobs.
    """
    import random

    from autoresearch.records import Approach, write_record
    from autoresearch.trial import utc_now

    rng = random.Random(seed)  # noqa: S311  (a reproducible sequence, not a secret)
    clock = Clock()
    lab = make_submission(
        tmp_path,
        site_changes=ROOMY,
        clock=clock,
        lab_changes={
            **tight(approval={"per_trial": 100, "per_batch": 100, "per_student": 100}),
            "packing": {"wait_minutes": 3},
        },
    )
    second = make_agent("student2-g1")
    write_record(lab.notebook, Approach(**{
        "id": "A-002", "originator": "student2-g1", "created_at": utc_now(), "problem": "P-001", "claim": "c",
        "first_decisive_test": "t", "kill_criterion": "k", "budget_request": {"node_hours_milli": 500, "trials": 4},
        "method_family": "pinn", "component_changed": "loss", "data_used": "none", "builds_on": [],
        "template": "poisson", "trial_steps": 100, "status": "agreed", "student": "student2-g1", "branch": "idea/2",
    }))  # fmt: skip
    append_decision(lab.decisions, kind="budget_allocation", by="postdoc", target="student2-g1", value={"problem": "P-001", "node_hours_milli": 5000, "trials": 50})  # fmt: skip
    sub = lab.sub

    def check():
        live = {"student1-g1": 0, "student2-g1": 0, None: 0}
        for api in (lab.api, lab.hidden_api):
            for exp in api.experiments.values():
                if exp["status"] not in ("completed", "failed", "cancelled"):
                    batch = exp["meta"]["lab_batch_id"]
                    student = next(
                        r.student for r in sub.runs.values() if r.batch == batch
                    )
                    live[student] += 1
        assert sum(live.values()) <= 4, live
        assert live["student1-g1"] <= 2 and live["student2-g1"] <= 2, live
        per_batch = Counter(
            r.batch for t, r in sub.runs.items() if sub.state(t) != "cancelled"
        )  # a cancelled trial is left out of its job
        retried = Counter(r.retry_of for r in sub.runs.values() if r.retry_of)
        assert max(per_batch.values(), default=0) <= 4 and max(retried.values(), default=1) == 1, (per_batch, retried)  # fmt: skip
        assert not any(sub.runs[o].retry_of for o in retried), retried
        for owner, held in sub.reservations.items():
            assert (
                sum(o == owner for o in sub.reserved_batch.values()) <= held["jobs"]
            ), owner

    for _ in range(80):
        op = rng.choice(
            [
                "submit",
                "submit",
                "cancel",
                "lab",
                "step",
                "step",
                "event",
                "event",
                "restart",
                "tick",
                "reserve",
                "candidate",
            ]
        )
        if op == "submit":
            agent, approach = rng.choice([(lab.agent, "A-001"), (second, "A-002")])
            seeds = rng.sample(range(100), rng.choice([1, 1, 2, 3, 5, 8]))
            try:
                sub.submit_trial(
                    agent,
                    SubmitTrial(template="poisson", seeds=seeds, approach=approach),
                )
            except Refusal:
                pass
        elif op == "cancel":
            mine = [
                t
                for t, r in sub.runs.items()
                if r.kind == "agent" and sub.state(t) in CANCELLABLE
            ]
            if mine:
                t = rng.choice(mine)
                who = lab.agent if sub.runs[t].student == "student1-g1" else second
                sub.cancel_trial(who, CancelTrial(trial=t))
        elif op == "lab":
            sub.add_batch("noise", template="poisson", overrides={}, seeds=[rng.randint(0, 99)], steps=100, commit="e" * 40, branch="main")  # fmt: skip
        elif op == "step":
            sub.step()
        elif op == "event":
            open_ = [e for api in (lab.api, lab.hidden_api) for e in api.experiments.values() if e["status"] not in ("completed", "failed", "cancelled")]  # fmt: skip
            if open_:
                exp = rng.choice(open_)
                api = (
                    lab.api
                    if exp["label"] in lab.api.experiments
                    and lab.api.experiments[exp["label"]] is exp
                    else lab.hidden_api
                )
                kind = rng.choice(
                    ["running", "completed", "failed", "limit", "unknown", "nodefail"]
                )
                if kind == "running":
                    api.set(
                        exp["label"], "running", slurm_job_id="7", slurm_state="RUNNING"
                    )
                elif kind == "completed":
                    api.set(
                        exp["label"],
                        "completed",
                        slurm_job_id="7",
                        slurm_state="COMPLETED",
                        slurm_elapsed_s=60,
                        slurm_nodes=1,
                    )
                elif kind == "failed":
                    api.set(
                        exp["label"],
                        "failed",
                        error="slurm submit failed: invalid account",
                    )
                elif kind == "limit":
                    if not exp["meta"].get("slurm_job_id"):
                        api.set(
                            exp["label"], "failed", error="QOSMaxSubmitJobPerUserLimit"
                        )
                elif kind == "nodefail":
                    api.set(exp["label"], "failed", slurm_job_id="7", slurm_state="NODE_FAIL", slurm_elapsed_s=60, slurm_nodes=1)  # fmt: skip
                else:
                    api.set(exp["label"], "running", slurm_submit="unknown")
        elif op == "tick":
            clock.advance(minutes=rng.choice([0, 1, 2, 4]))
        elif op == "reserve":
            sub.reserve(f"C-P-001-{len(sub.reservations) + 1:02d}", rng.randint(1, 2), rng.choice([600, 1800, 3600]))  # fmt: skip
        elif op == "candidate" and sub.reservations:
            owner = rng.choice(sorted(sub.reservations))
            if rng.random() < 0.2:
                sub.release(owner)
            else:
                with contextlib.suppress(
                    ValueError
                ):  # no room: filled, released or all its jobs made
                    sub.add_batch("full_eval", template="poisson", overrides={}, seeds=rng.sample(range(100), rng.randint(1, 4)), steps=100, commit="e" * 40, branch="main", reservation=owner)  # fmt: skip
        elif op == "restart":
            sub = lab.reopen()
        check()
    REACHED["retries"] += sum(bool(r.retry_of) for r in sub.runs.values())
    REACHED["joined"] += sum(n > 1 for n in Counter(r.batch for r in sub.runs.values() if r.kind == "agent").values())  # fmt: skip
    REACHED["candidate_batches"] += len(sub.reserved_batch)
    REACHED["filled"] += sum(bool(h["filled_at"]) for h in sub.reservations.values())


def test_the_random_sequences_reached_retries_packing_and_candidate_slots():
    if not REACHED:
        pytest.skip("the random sequences did not run in this session")
    assert all(
        REACHED[k] > 0 for k in ("retries", "joined", "candidate_batches", "filled")
    ), REACHED


@pytest.mark.parametrize(("when", "left"), [("pending", 121), ("queued", 124)])
def test_cancelling_siblings_before_their_start_does_not_shrink_what_the_job_reserves(
    tmp_path, when, left
):
    # Review of package 9b: four seeds reserve one node for 435 s (4 x 31 milli). Cancelling three
    # before they start leaves the same node and walltime for the fourth, so the batch still
    # reserves its 124 milli, not 31; otherwise the student could resubmit with the freed 93 and
    # overspend until the accounting arrives. That holds once the job was asked for (``queued``); a trial
    # cancelled while still ``pending`` is removed from its batch (spec Sec. 4), so the job is asked for with
    # the one trial left and reserves a whole 435 s for it: 121 milli (adversarial review of 15 Dec).
    lab = make_submission(tmp_path)
    ids = [t["id"] for t in submit(lab, seeds=[0, 1, 2, 3])["trials"]]
    if when == "queued":
        lab.sub.step()
        lab.api.set("e1", "running", slurm_job_id="42", slurm_state="RUNNING")
        lab.sub.step()
    assert lab.sub.spent(student="student1-g1", problem="P-001") == (124, 4)
    for t in ids[1:]:
        cancel(lab, t)
    assert lab.sub.spent(student="student1-g1", problem="P-001") == (left, 1)


# --- package 14: pricing, the agent's view of the pool, filing a request ------------------------


def test_quote_prices_a_call_the_way_submit_trial_reserves_it(tmp_path):
    lab = make_submission(tmp_path)
    from autoresearch.records import Approach

    template, (approach, _) = (
        lab.sub.lab.templates["poisson"],
        lab.sub.find(Approach, "A-001"),
    )
    per_trial, total = lab.sub.quote(template, approach.trial_steps, [0, 1, 2, 3])
    assert len(per_trial) == 1 and total == 4 * per_trial[0]
    got = lab.sub.submit_trial(
        lab.agent, SubmitTrial(template="poisson", seeds=[0, 1, 2, 3], approach="A-001")
    )  # fmt: skip
    assert round(got["reserved_node_hours"] * 1000) == total


def test_quote_of_more_seeds_than_a_node_holds_prices_each_batch_by_its_own_size(
    tmp_path,
):
    lab = make_submission(tmp_path)
    template = lab.sub.lab.templates["poisson"]
    gpus = lab.sub.site.gpus_per_node
    per_trial, total = lab.sub.quote(
        template, template.max_steps, list(range(gpus + 1))
    )
    assert len(per_trial) == 2 and total == per_trial[0] * gpus + per_trial[1]


def test_the_agents_view_of_a_pool_charges_a_hidden_run_at_its_reserved_size(tmp_path):
    lab = make_submission(tmp_path)
    [hidden] = lab.sub.add_batch(
        "full_eval", template="poisson", overrides={}, seeds=[0], steps=100, commit="e" * 40,
        branch="main", problem="P-001", src=lab.private,
    )  # fmt: skip
    lab.sub.results[hidden] = RunResult(
        server="hidden", started_at="2026-12-14T10:00:00Z", charge_node_hours=0.001, charge_source="sacct"
    )  # fmt: skip
    reserved = round(lab.sub.runs[hidden].reserved_node_hours * 1000)
    assert lab.sub.spent(kinds={"full_eval"}, problem="P-001") == (1, 1)
    assert lab.sub.spent(kinds={"full_eval"}, problem="P-001", agent_view=True) == (
        reserved,
        1,
    )


def test_allocations_are_the_latest_per_student_on_the_asked_problem(tmp_path):
    lab = make_submission(tmp_path)
    for target, problem, amount in (("student1-g1", "P-001", 100), ("student1-g1", "P-001", 200), ("student2-g1", "P-001", 50), ("student1-g1", "P-002", 7)):  # fmt: skip
        append_decision(lab.decisions, kind="budget_allocation", by="postdoc", target=target, value={"problem": problem, "node_hours_milli": amount, "trials": 1})  # fmt: skip
    got = lab.sub.allocations("P-001")
    assert {s: v["node_hours_milli"] for s, v in got.items()} == {
        "student1-g1": 200,
        "student2-g1": 50,
    }


def test_filing_an_approval_writes_one_request_and_raises_one_event(tmp_path):
    from autoresearch.records import (
        ApprovalRequest,
        Problem,
        Subject,
        find_record,
        read_state_json,
        record_sha256,
    )

    lab = make_submission(tmp_path)
    base = record_sha256(*find_record(lab.notebook, Problem, "P-001"))
    subject = Subject(type="beyond_ceiling", target="P-001", base=base, change={"node_hours_milli": 9000, "trials": 5, "days": 3})  # fmt: skip
    number = lab.sub.file_approval("postdoc", subject, note="more please")
    again = lab.sub.file_approval("postdoc", subject)
    assert (number, again) == ("AR-0001", "AR-0002")
    request = read_state_json(
        lab.private / "state" / "approvals" / f"{number}.json", ApprovalRequest
    )
    assert (
        request.requested_by == "postdoc"
        and request.note == "more please"
        and request.subject == subject
    )
    [event] = [e for e in events(lab, "approval.needed") if e["subject"] == number]
    assert (
        event["data"] == {"agent": "postdoc"}
        and "beyond_ceiling request AR-0001 from postdoc" in event["summary"]
    )


def test_the_two_servers_get_distinct_ids_that_a_restart_keeps_and_never_silently_changes(
    tmp_path,
):
    # Spec Sec. 1.5 (R5-36): Slurm job names are thelab-<id>-<label> and labels restart at 1.1 in
    # each server, so one shared id would let the visible server adopt a hidden job of the same
    # label. A restart writes the same ids; an id changed under a running lab must stop the start.
    lab = make_submission(tmp_path)
    write_lab_files(lab.root, "test-lab", "")
    ids = {
        f: (lab.root / f / ".the_lab" / "instance.id").read_text()
        for f in ("project", "project-hidden")
    }
    assert ids["project"] != ids["project-hidden"]
    assert all(v.startswith("test-lab--") for v in ids.values())
    write_lab_files(lab.root, "test-lab", "")  # a restart keeps them
    (lab.root / "project-hidden" / ".the_lab" / "instance.id").write_text("test-lab\n")
    with pytest.raises(ValueError, match="names the server's job folders"):
        write_lab_files(lab.root, "test-lab", "")


def test_a_crash_between_the_experiment_event_and_result_json_still_gets_the_measured_charge(
    tmp_path, monkeypatch
):
    """``launch`` must not record ``trial.experiment`` before the trials' ``result.json`` hold the
    experiment's label: after a crash between the two, the restarted lab knows the experiment
    and would never replace the reserved size by the job's measured charge (found by the
    adversarial check of 15 Dec 2026)."""
    import autoresearch.submission as submission_module

    lab = make_submission(tmp_path)
    ids = [t["id"] for t in submit(lab, seeds=[0, 1])["trials"]]
    real = submission_module.write_durable

    def crash_at_result(path, *args, **kwargs):
        if path.name == "result.json":
            raise KeyboardInterrupt("serve was killed here")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(submission_module, "write_durable", crash_at_result)
    with pytest.raises(KeyboardInterrupt):
        lab.sub.step()
    monkeypatch.setattr(submission_module, "write_durable", real)
    again = lab.reopen()
    again.step()  # finishes the launch if it had not been recorded
    assert again.experiment["B-000001"]["label"] == "e1"
    assert list(lab.api.experiments) == ["e1"]
    lab.api.set("e1", "running", slurm_job_id="42", slurm_state="RUNNING")
    again.step()
    for trial in ids:
        write_file(lab, trial, "started", host="nid1", gpu="0")
        write_file(lab, trial, "exit", exit_code=0, elapsed_s=30)
    again.step()
    end_job(lab, "e1", elapsed_s=1800, nodes=1)
    again.step()
    assert again.experiment["B-000001"]["ended"] is True
    results = [json.loads((lab.private / "state" / "runs" / t / "result.json").read_text()) for t in ids]  # fmt: skip
    assert {r["charge_source"] for r in results} == {"sacct"}
    assert [r["charge_node_hours"] for r in results] == [0.25, 0.25]  # 500 thousandths over 2  # fmt: skip


def test_a_run_record_carries_the_hash_of_the_template_as_the_lab_read_it(tmp_path):
    """Q-UI-16 (D-073): the console groups on it, so it follows the template and the working evaluator's path, not the seed or the private commit."""
    lab = make_submission(tmp_path)
    first, second = (t["id"] for t in submit(lab, seeds=[0, 1])["trials"])
    hashes = {lab.sub.runs[t].template_sha256 for t in (first, second)}
    assert len(hashes) == 1 and re.fullmatch(r"[0-9a-f]{64}", hashes.pop())
    before, template = (
        lab.sub.runs[first].template_sha256,
        lab.sub.lab.templates["poisson"],
    )
    # Settings that decide only the walltime or what an agent may override do not change a score: no split.
    for seed, change, split in (
        (2, {"max_steps": template.max_steps + 1, "seconds_per_step": template.seconds_per_step * 2, "walltime_margin": 1.0, "overridable": []}, False),
        (3, {"image": template.image + "-v2"}, True),
        (4, {"outputs": {**template.outputs, "max_bytes": 7}}, True),
    ):  # fmt: skip
        lab.sub.lab.templates["poisson"] = template.model_copy(update=change)  # as after a reload  # fmt: skip
        [new] = (t["id"] for t in submit(lab, seeds=[seed])["trials"])
        assert (lab.sub.runs[new].template_sha256 != before) is split, change
    old = lab.sub.runs[first].model_dump()
    del old["template_sha256"]  # a record written before D-073
    assert RunRecord.model_validate(old).template_sha256 is None


def test_a_lab_whose_python_has_no_hydra_refuses_a_template_that_names_a_config(
    monkeypatch,
):
    """D-211 review, M3: the lab does not start rather than fail every report's config check."""
    monkeypatch.setattr("importlib.util.find_spec", lambda name: None)
    with pytest.raises(ValueError, match="uv sync"):
        Template.model_validate(
            {**SUBMISSION_LAB["templates"]["poisson"], "config": "conf/config.yaml"}
        )
    assert (
        Template.model_validate(SUBMISSION_LAB["templates"]["poisson"]).config is None
    )  # a template with no config needs no Hydra
