"""Tests of automatic retries (spec Sec. 4, rule 2): a trial that failed for the lab's fault gets one new run of the same inputs, ``retry_of`` naming it."""

from __future__ import annotations

import sys

import pytest
from autoresearch import rread
from autoresearch.records import append_decision
from autoresearch.submission import LAB_FAULTS

from helpers import (
    cancel,
    cap_config,
    end_job,
    events,
    make_submission,
    running_job,
    submit,
    write_file,
)


def fail_job(lab, label, slurm_state, job="42"):
    """End the job of ``label`` with a Slurm state and no exit files (``node_fault`` for NODE_FAIL)."""
    lab.api.set(
        label,
        "failed",
        slurm_job_id=job,
        slurm_state=slurm_state,
        slurm_elapsed_s=60,
        slurm_nodes=1,
    )


def retries_of(lab, trial):
    return [i for i, r in lab.sub.runs.items() if r.retry_of == trial]


def test_a_node_fault_gets_one_new_run_of_the_same_inputs_that_goes_through_the_holds_again(
    tmp_path,
):
    lab = make_submission(tmp_path)
    ids, label = running_job(lab, seeds=[7])
    fail_job(lab, label, "NODE_FAIL")
    lab.sub.step()  # follow sees the failure, then the retry is made, promoted and launched in the same pass
    assert lab.sub.last[ids[0]]["failure"] == "node_fault"
    [retry] = retries_of(lab, ids[0])
    old, new = lab.sub.runs[ids[0]], lab.sub.runs[retry]
    assert (new.template, new.overrides, new.seed, new.steps, new.commit, new.branch) == (old.template, old.overrides, old.seed, old.steps, old.commit, old.branch)  # fmt: skip
    assert (new.problem, new.approach, new.student, new.kind) == (
        old.problem,
        old.approach,
        old.student,
        "agent",
    )
    assert new.batch != old.batch and new.retry_of == ids[0]
    assert lab.sub.state(retry) == "approved" and list(lab.api.experiments) == [
        "e1",
        "e2",
    ]  # a new batch, a new job
    assert lab.api.experiments["e2"]["meta"]["lab_batch_id"] == new.batch


def test_a_retry_is_charged_to_the_student_once_and_both_to_the_pool(tmp_path):
    lab = make_submission(tmp_path)
    ids, label = running_job(lab, seeds=[0])
    fail_job(lab, label, "NODE_FAIL")
    lab.sub.step()
    lab.sub.step()
    [retry] = retries_of(lab, ids[0])
    # The failed original is the lab's: it is left out of the student's counter. The retry counts as the student's trial.
    assert lab.sub.spent(student="student1-g1", problem="P-001") == (121, 1)
    assert (
        lab.sub.spent(problem="P-001")[1] == 2
        and lab.sub.runs[retry].student == "student1-g1"
    )


def test_a_retry_that_fails_again_is_not_retried_and_the_student_resubmits(tmp_path):
    lab = make_submission(tmp_path)
    ids, label = running_job(lab, seeds=[0])
    fail_job(lab, label, "NODE_FAIL")
    lab.sub.step()
    lab.sub.step()
    [retry] = retries_of(lab, ids[0])
    lab.api.set("e2", "running", slurm_job_id="43", slurm_state="RUNNING")
    lab.sub.step()
    fail_job(lab, "e2", "NODE_FAIL", job="43")
    for _ in range(3):
        lab.sub.step()
    assert (
        lab.sub.last[retry]["failure"] == "node_fault"
        and retries_of(lab, retry) == []
        and len(lab.sub.runs) == 2
    )


@pytest.mark.parametrize(
    ("slurm_state", "failure"),
    [("TIMEOUT", "walltime"), ("COMPLETED", "no_exit"), ("OUT_OF_MEMORY", "no_exit")],
)
def test_a_failure_that_is_the_trials_own_is_not_retried(
    tmp_path, slurm_state, failure
):
    lab = make_submission(tmp_path)
    ids, label = running_job(lab, seeds=[0])
    fail_job(lab, label, slurm_state)
    for _ in range(3):
        lab.sub.step()
    assert (
        lab.sub.last[ids[0]]["failure"] == failure
        and failure not in LAB_FAULTS
        and len(lab.sub.runs) == 1
    )


@pytest.mark.parametrize("slurm_state", ["PREEMPTED", "CANCELLED by 0", "BOOT_FAIL"])
def test_a_job_lost_to_slurm_is_a_lab_fault_retried_once_and_not_charged_to_the_student(
    tmp_path, slurm_state
):
    """Q-CHARGE-1 (D-073): no ``exit`` and a job Slurm ended in a state a trial cannot cause."""
    lab = make_submission(tmp_path)
    ids, label = running_job(lab, seeds=[7])
    fail_job(lab, label, slurm_state)
    lab.sub.step()
    assert lab.sub.last[ids[0]]["failure"] == "job_lost" in LAB_FAULTS
    [retry] = retries_of(lab, ids[0])
    assert lab.sub.state(retry) == "approved"
    assert lab.sub.spent(student="student1-g1", problem="P-001") == (
        121,
        1,
    )  # only the retry
    lab.api.set("e2", "running", slurm_job_id="43", slurm_state="RUNNING")
    lab.sub.step()
    fail_job(lab, "e2", slurm_state, job="43")
    for _ in range(3):
        lab.sub.step()
    assert lab.sub.last[retry]["failure"] == "job_lost" and retries_of(lab, retry) == []  # fmt: skip


def test_a_students_own_cancel_is_not_turned_into_a_lost_job_when_the_job_then_ends_cancelled(
    tmp_path,
):
    """Q-CHARGE-1 (D-073): ``cancel_trial`` settles the trial before the job's end, so a ``CANCELLED`` job gives no free retry."""
    lab = make_submission(tmp_path)
    ids, label = running_job(lab, seeds=[0, 1])
    write_file(lab, ids[0], "started")
    lab.sub.step()
    for trial in ids:
        cancel(lab, trial)
    fail_job(lab, label, "CANCELLED by 1000")
    for _ in range(3):
        lab.sub.step()
    assert [lab.sub.state(t) for t in ids] == ["cancelled", "cancelled"]
    assert all(lab.sub.last[t].get("failure") is None and retries_of(lab, t) == [] for t in ids)  # fmt: skip
    assert (
        lab.sub.spent(student="student1-g1", problem="P-001")[0] > 0
    )  # the started trial is charged


def test_a_nonzero_exit_and_a_refused_submission_are_not_retried(tmp_path):
    lab = make_submission(tmp_path)
    ids, _label = running_job(lab, seeds=[0])
    other = submit(
        lab, seeds=[1]
    )[
        "trials"
    ][
        0
    ][
        "id"
    ]  # before the first batch settles: a settled batch owes a summary (gate_checkpoint)
    write_file(lab, ids[0], "started")
    write_file(lab, ids[0], "exit", exit_code=3)
    lab.sub.step()
    lab.sub.step()
    lab.api.set(
        "e2", "failed", error="slurm submit failed: sbatch: error: invalid account"
    )
    for _ in range(3):
        lab.sub.step()
    assert (lab.sub.last[ids[0]]["failure"], lab.sub.last[other]["failure"]) == ("nonzero_exit", "submit_error") and len(lab.sub.runs) == 2  # fmt: skip


def test_the_trials_of_one_batch_that_failed_together_are_retried_together_with_their_own_seeds(
    tmp_path,
):
    lab = make_submission(tmp_path)
    ids, label = running_job(lab, seeds=[3, 5, 9])
    fail_job(lab, label, "NODE_FAIL")
    lab.sub.step()
    lab.sub.step()
    retried = {i: r for i, r in lab.sub.runs.items() if r.retry_of}
    assert sorted(r.seed for r in retried.values()) == [3, 5, 9]
    assert {r.batch for r in retried.values()} == {"B-000002"}  # one batch, so one job
    assert {r.retry_of: r.seed for r in retried.values()} == {
        ids[0]: 3,
        ids[1]: 5,
        ids[2]: 9,
    }  # each retry names its own original


def lab_fault_exit(lab, trial):
    """The job script's own record that ``trial`` could not start: a ``node_fault`` the next pass reads."""
    write_file(lab, trial, "started")
    write_file(lab, trial, "exit", exit_code=1, lab_fault="FileNotFoundError: srun")


def test_the_failures_of_one_batch_that_arrive_in_successive_passes_are_retried_as_one_batch_once_the_last_sibling_settles(
    tmp_path,
):
    """D-176 (P-007, 25 Dec 2026): the scorer fails one trial at a time, so a retry per pass made one job per trial."""
    lab = make_submission(tmp_path)
    ids, _ = running_job(lab, seeds=[0, 1, 2])
    for trial in ids[:2]:
        lab_fault_exit(lab, trial)
        lab.sub.step()
        assert lab.sub.last[trial]["failure"] == "node_fault"
        assert (
            len(lab.sub.runs) == 3
        )  # the third trial still runs: nothing is retried yet
    lab_fault_exit(lab, ids[2])
    lab.sub.step()
    retried = {r.retry_of: r for r in lab.sub.runs.values() if r.retry_of}
    assert sorted(retried) == ids and len({r.batch for r in retried.values()}) == 1
    assert list(lab.api.experiments) == ["e1", "e2"]  # one retry job, not three


def test_a_failed_trial_waits_for_a_sibling_of_its_batch_that_is_in_flight_but_not_for_another_batch(
    tmp_path,
):
    lab = make_submission(tmp_path)
    ids, _ = running_job(lab, seeds=[0, 1])
    other = submit(lab, seeds=[5])["trials"][0]["id"]  # another batch, in flight
    lab_fault_exit(lab, ids[0])
    lab.sub.step()
    assert retries_of(lab, ids[0]) == []  # its sibling runs
    write_file(lab, ids[1], "started")
    write_file(lab, ids[1], "exit", exit_code=0)
    lab.sub.step()
    assert (
        lab.sub.state(ids[1]) == "finished" and retries_of(lab, ids[0]) == []
    )  # it waits for the scorer too
    lab.sub.move([ids[1]], "scored")
    lab.sub.step()
    assert lab.sub.state(other) in ("approved", "queued", "pending")
    assert (
        len(retries_of(lab, ids[0])) == 1 and retries_of(lab, other) == []
    )  # the other batch does not hold it


@pytest.mark.parametrize("sibling_end", ["cancelled", "invalid"])
def test_a_sibling_that_ends_cancelled_or_invalid_settles_the_batch(
    tmp_path, sibling_end
):
    lab = make_submission(tmp_path)
    ids, _ = running_job(lab, seeds=[0, 1])
    lab_fault_exit(lab, ids[0])
    lab.sub.step()
    assert retries_of(lab, ids[0]) == []
    if sibling_end == "cancelled":
        cancel(lab, ids[1])
    else:
        for state in ("running", "finished", "invalid"):
            lab.sub.move([ids[1]], state)
    lab.sub.step()
    assert len(retries_of(lab, ids[0])) == 1


def test_the_failed_noise_runs_of_each_batch_are_retried_as_one_batch_without_waiting_for_another_batch(
    tmp_path,
):
    """The 20 failed noise runs of P-007 were 5 batches of 4: the retries must be 5 jobs, not 20, and a settled batch is
    retried while another still runs (the review of D-176: a wait across batches only delays the problem's opening)."""
    lab = make_submission(tmp_path)
    noise = lab.sub.add_batch("noise", template="poisson", overrides={}, seeds=list(range(8)), steps=100, commit="e" * 40, branch="main", problem="P-001")  # fmt: skip
    lab.sub.step()
    assert len({lab.sub.runs[t].batch for t in noise}) == 2
    for label in ("e1", "e2"):
        lab.api.set(label, "running", slurm_job_id="42", slurm_state="RUNNING")
    lab.sub.step()
    first = [t for t in noise if lab.sub.runs[t].batch == lab.sub.runs[noise[0]].batch]
    second = [t for t in noise if t not in first]
    for trial in first[:-1]:
        lab_fault_exit(lab, trial)
        lab.sub.step()
        assert len(lab.sub.runs) == 8  # a sibling of its batch still runs
    lab_fault_exit(lab, first[-1])
    lab.sub.step()
    assert (
        sorted(r.retry_of for r in lab.sub.runs.values() if r.retry_of) == first
    )  # the other batch still runs
    for trial in second:
        lab_fault_exit(lab, trial)
    lab.sub.step()
    retried = [r for r in lab.sub.runs.values() if r.retry_of]
    assert sorted(r.retry_of for r in retried) == noise and len({r.batch for r in retried}) == 2  # fmt: skip


def test_only_the_failed_trial_of_a_batch_is_retried(tmp_path):
    lab = make_submission(tmp_path)
    ids, label = running_job(lab, seeds=[0, 1])
    write_file(lab, ids[0], "started")
    write_file(lab, ids[0], "exit", exit_code=0)
    lab.api.set(
        label,
        "failed",
        slurm_job_id="42",
        slurm_state="NODE_FAIL",
        slurm_elapsed_s=60,
        slurm_nodes=1,
    )
    for _ in range(2):
        lab.sub.step()
    assert (
        lab.sub.state(ids[0]) == "finished" and retries_of(lab, ids[1]) == []
    )  # D-176: it waits for the scorer
    lab.sub.move([ids[0]], "scored")
    lab.sub.step()
    assert len(retries_of(lab, ids[1])) == 1 and retries_of(lab, ids[0]) == []


def test_a_hidden_kind_is_left_to_the_candidates_own_rule(tmp_path):
    lab = make_submission(tmp_path)
    [h] = lab.sub.add_batch("full_eval", template="poisson", overrides={}, seeds=[0], steps=100, commit="e" * 40, branch="main")  # fmt: skip
    lab.sub.step()
    lab.hidden_api.set("e1", "running", slurm_job_id="9", slurm_state="RUNNING")
    lab.sub.step()
    lab.hidden_api.set(
        "e1",
        "failed",
        slurm_job_id="9",
        slurm_state="NODE_FAIL",
        slurm_elapsed_s=60,
        slurm_nodes=1,
    )
    for _ in range(3):
        lab.sub.step()
    assert lab.sub.last[h]["failure"] == "node_fault" and len(lab.sub.runs) == 1


def test_a_retry_cut_off_by_a_crash_before_its_first_event_is_announced_and_not_made_twice(
    tmp_path, monkeypatch
):
    lab = make_submission(tmp_path)
    ids, label = running_job(lab, seeds=[0])
    fail_job(lab, label, "NODE_FAIL")
    original = type(lab.sub).move

    def crash_on_pending(self, trials, state, **data):
        if state == "pending":
            raise RuntimeError(
                "serve was killed here"
            )  # after create_run wrote run.json, before the first event
        original(self, trials, state, **data)

    monkeypatch.setattr(type(lab.sub), "move", crash_on_pending)
    with pytest.raises(RuntimeError, match="killed here"):
        lab.sub.step()
    monkeypatch.undo()
    again = lab.reopen()
    [orphan] = [i for i, r in again.runs.items() if r.retry_of == ids[0]]
    assert again.state(orphan) == "pending"  # announced, not cancelled: it is a retry
    again.step()
    again.step()
    assert [i for i, r in again.runs.items() if r.retry_of == ids[0]] == [orphan] and again.state(orphan) == "approved"  # fmt: skip


def test_a_restart_after_the_retry_was_made_does_not_make_another(tmp_path):
    lab = make_submission(tmp_path)
    _ids, label = running_job(lab, seeds=[0])
    fail_job(lab, label, "NODE_FAIL")
    lab.sub.step()
    lab.sub.step()
    again = lab.reopen()
    for _ in range(3):
        again.step()
    assert len([r for r in again.runs.values() if r.retry_of]) == 1


def test_a_retry_obeys_the_job_caps_like_any_batch(tmp_path):
    lab = make_submission(
        tmp_path, lab_changes=cap_config(students__max_jobs=1, jobs__total_max=None)
    )
    ids, label = running_job(lab, seeds=[0])
    other = submit(lab, seeds=[1])["trials"][0][
        "id"
    ]  # waits: the student's one job is running
    assert lab.sub.last[other]["waiting_for"] == ["student_jobs"]
    fail_job(lab, label, "NODE_FAIL")
    lab.sub.step()
    lab.sub.step()
    [retry] = retries_of(lab, ids[0])
    # Two pending batches now compete for one slot: the older one (the student's own new call) goes first, oldest first.
    assert {lab.sub.state(other), lab.sub.state(retry)} == {
        "approved",
        "pending",
    } and lab.sub.state(other) == "approved"


def test_the_failed_original_stays_failed_and_a_retry_event_is_in_the_journal(tmp_path):
    lab = make_submission(tmp_path)
    ids, label = running_job(lab, seeds=[0])
    fail_job(lab, label, "NODE_FAIL")
    lab.sub.step()
    lab.sub.step()
    assert lab.sub.state(ids[0]) == "failed"
    [retry] = retries_of(lab, ids[0])
    assert (
        next(e["data"]["state"] for e in events(lab) if e["subject"] == retry)
        == "pending"
    )
    assert lab.sub.runs[retry].retry_of == ids[0]


def test_a_paused_student_gets_no_retry_until_resumed(tmp_path):
    # Security review: a retry went through add_batch without gate 4.
    lab = make_submission(tmp_path)
    ids, label = running_job(lab, seeds=[0])
    fail_job(lab, label, "NODE_FAIL")
    lab.agent_states["student1-g1"] = "paused"
    for _ in range(3):
        lab.sub.step()
    assert retries_of(lab, ids[0]) == []
    lab.agent_states["student1-g1"] = "running"
    lab.sub.step()
    assert len(retries_of(lab, ids[0])) == 1


def test_a_replaced_student_never_gets_its_waiting_retry(tmp_path):
    # Review of D-073: a retry the budgets refused waited, and was made after its student was replaced.
    lab = make_submission(tmp_path)
    ids, label = running_job(lab, seeds=[0])
    fail_job(lab, label, "NODE_FAIL")
    lab.agent_states["student1-g1"] = "replaced"
    for _ in range(3):
        lab.sub.step()
    assert retries_of(lab, ids[0]) == []


def test_a_retry_the_problem_pool_cannot_fund_waits_and_is_made_when_the_pool_grows(
    tmp_path, caplog
):
    # Security review: a retry skipped gate 7. The failed original still counts for the pool, so a pool
    # of one trial has no room for its retry.
    lab = make_submission(tmp_path, lab_changes=cap_config(budget__problem={"default": {"node_hours": 10, "trials": 1, "days": 7}, "ceiling": {"node_hours": 20, "trials": 5, "days": 14}}))  # fmt: skip
    ids, label = running_job(lab, seeds=[0])
    fail_job(lab, label, "NODE_FAIL")
    with caplog.at_level("WARNING"):
        for _ in range(4):
            lab.sub.step()
    assert retries_of(lab, ids[0]) == [] and len(lab.sub.runs) == 1
    assert [r.getMessage() for r in caplog.records].count(f"no retry of {ids[0]} yet: budget_problem: the pool of P-001 has 9.983 node-hours and 0 trials left, and is open for 7 days; this call needs 0.121 node-hours and 1 trials") == 1  # fmt: skip
    append_decision(lab.decisions, kind="pool_extension", by="postdoc", target="P-001", value={"node_hours_milli": 10000, "trials": 2, "days": 7})  # fmt: skip
    lab.sub.step()
    assert len(retries_of(lab, ids[0])) == 1


def test_a_lab_io_failure_is_retried_only_after_its_job_has_ended_so_no_run_is_computed_twice(
    tmp_path, monkeypatch
):
    """The files of a running trial could not be read (``lab_io``), but its process may still run: the retry waits for the job."""
    lab = make_submission(tmp_path)
    ids, label = running_job(lab, seeds=[7])
    reply = "{'trial': request['items'][0]['trial'], 'found': {}, 'bad': [], 'io': 'started: Input/output error'}"
    monkeypatch.setattr(rread, "CHILD", [sys.executable, "-c", f"import json, sys\nrequest = json.load(sys.stdin)\nprint(json.dumps({reply}), flush=True)"])  # fmt: skip
    lab.sub.step()
    assert (lab.sub.state(ids[0]), lab.sub.last[ids[0]]["failure"]) == ("failed", "lab_io")  # fmt: skip
    lab.sub.step()
    assert retries_of(lab, ids[0]) == [] and list(lab.api.experiments) == [
        label
    ]  # the job still runs
    end_job(lab, label)
    lab.sub.step()
    assert len(retries_of(lab, ids[0])) == 1


def test_a_step_that_could_not_start_is_a_lab_fault_that_is_retried_and_not_charged_to_the_student(
    tmp_path,
):
    """The supervisor wrote ``exit`` with a ``lab_fault``: not ``nonzero_exit`` (adversarial check of 15 Dec 2026, Sec. 3 item 4)."""
    lab = make_submission(tmp_path)
    ids, _ = running_job(lab, seeds=[7])
    write_file(lab, ids[0], "exit", exit_code=1, lab_fault="FileNotFoundError: srun")
    lab.sub.step()
    assert (lab.sub.state(ids[0]), lab.sub.last[ids[0]]["failure"]) == ("failed", "node_fault")  # fmt: skip
    assert lab.sub.last[ids[0]]["failure"] in LAB_FAULTS
    [retry] = retries_of(lab, ids[0])
    assert lab.sub.state(retry) == "approved"


@pytest.mark.parametrize(
    ("slurm_state", "exit_at", "failure"),
    [
        ("TIMEOUT", "2026-12-14T10:30:05Z", "walltime"),
        ("NODE_FAIL", "2026-12-14T10:29:50Z", "node_fault"),
        (
            "TIMEOUT",
            "2026-12-14T10:10:00Z",
            "nonzero_exit",
        ),  # the trial's own failure, long before the end
        # Q-CHARGE-1 (D-073): Slurm's SIGTERM at a preemption or a cancel races the supervisor as at the walltime.
        ("PREEMPTED", "2026-12-14T10:30:00Z", "job_lost"),
        ("CANCELLED by 0", "2026-12-14T10:29:55Z", "job_lost"),
        ("FAILED", "2026-12-14T10:30:00Z", "job_lost"),
        ("PREEMPTED", "2026-12-14T10:10:00Z", "nonzero_exit"),
        (
            "COMPLETED",
            "2026-12-14T10:30:00Z",
            "nonzero_exit",
        ),  # not a lab end: the trial's own failure
    ],
)
@pytest.mark.parametrize("seen_while_running", [True, False])
def test_a_nonzero_exit_written_at_the_end_of_a_job_that_slurm_ended_for_walltime_or_a_node_is_relabelled(
    tmp_path, slurm_state, exit_at, failure, seen_while_running
):
    lab = make_submission(tmp_path)
    [trial], label = running_job(lab, seeds=[0])
    write_file(lab, trial, "started")  # at 10:00:00, the job ran 1800 s
    write_file(lab, trial, "exit", exit_code=143, at=exit_at)
    if seen_while_running:
        lab.sub.step()
        assert lab.sub.last[trial]["failure"] == "nonzero_exit"
    lab.api.set(label, "failed", slurm_job_id="42", slurm_state=slurm_state, slurm_elapsed_s=1800, slurm_nodes=1)  # fmt: skip
    lab.sub.step()
    assert (lab.sub.state(trial), lab.sub.last[trial]["failure"]) == ("failed", failure)


@pytest.mark.parametrize(
    "meta, started, charged",
    [
        ({"slurm_state": "CANCELLED", "slurm_first_started_at": None}, False, False),  # cancelled while it waited
        ({"slurm_state": "CANCELLED", "slurm_first_started_at": "2026-12-15T10:00:00+00:00"}, False, True),  # Slurm says it started
        ({"slurm_state": "CANCELLED", "slurm_first_started_at": None}, True, True),  # a trial says it started
        ({"slurm_state": "FAILED", "slurm_first_started_at": None}, False, True),  # not a cancel
    ],
)  # fmt: skip
def test_a_job_cancelled_before_it_started_costs_nothing_and_any_doubt_keeps_the_reserved_charge(
    tmp_path, meta, started, charged
):
    """The executor's meta of a job cancelled while pending has no elapsed time or node count (measured at the dress rehearsal, 15 Dec 2026)."""
    lab = make_submission(tmp_path)
    [trial], label = running_job(lab, seeds=[0])
    if started:
        write_file(lab, trial, "started")
        lab.sub.step()
    lab.api.set(label, "failed", slurm_job_id="42", **meta)
    lab.sub.step()
    result = lab.sub.results[trial]
    assert lab.sub.state(trial) == "failed"
    assert (result.charge_source, result.charge_node_hours > 0) == (
        ("reserved", True) if charged else ("sacct", False)
    )
    assert charged or (
        result.slurm_job_id == "42" and lab.sub.charges([trial]) == {trial: 0}
    )
