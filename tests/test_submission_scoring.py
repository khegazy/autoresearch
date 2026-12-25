"""Tests of scoring and of reading trial files in ``Submission``: the scorer child (spec Sec. 4, ``finished`` to ``scored``), R-READ step 6 (Sec. 9) for ``started`` and ``exit``, and ``lab_io`` (issue ``scoring_can_block_serve``).

The children are ``tests/fakes/rread_child.py`` (``conftest.py``): the ``files`` operation is the real one; the
``score`` operation follows the word in the trial's ``fake_score`` file. A test that needs a different child
replaces ``rread.CHILD``.
"""

from __future__ import annotations

import json
import logging
import sys
import time

import pytest
from autoresearch import rread, submission

from helpers import (
    end_job,
    events,
    make_submission,
    running_job,
    wait_for,
    write_file,
)


def finish(lab, seeds=(0,), mode=None):
    """Submit, run and finish a batch (exit code 0); return the trial ids and leave them ``finished``. ``mode`` is written to each ``fake_score``."""
    ids, label = running_job(lab, seeds=seeds)
    for trial in ids:
        write_file(lab, trial, "started")
        write_file(lab, trial, "exit", exit_code=0)
        if mode:
            (lab.root / "trials" / trial / "fake_score").write_text(mode)
    lab.api.set(label, "running")
    lab.sub.step()
    return ids


def settle_scoring(lab, until="counted", trials=None, timeout=20):
    """Step until every trial is in state ``until`` (a child runs between steps): poll with a deadline, never a fixed sleep."""
    trials = trials or list(lab.sub.runs)

    def done():
        lab.sub.step()
        return all(lab.sub.state(t) == until for t in trials)

    wait_for(done, f"every trial {until}", timeout=timeout)


def stalled_child(code):
    """A fake ``rread.CHILD`` for the ``files`` operation: ``code`` runs with the request as ``request``."""
    return [
        sys.executable,
        "-c",
        f"import json, sys, time\nrequest = json.load(sys.stdin)\n{code}",
    ]


# --- scoring (item 1) ----------------------------------------------------------------------


def test_a_finished_trial_is_scored_by_the_child_and_phase_one_counts_it_at_once(
    tmp_path,
):
    lab = make_submission(tmp_path)
    [t] = finish(lab)
    assert lab.sub.state(t) == "finished"
    settle_scoring(lab)
    assert [e["data"]["state"] for e in events(lab) if e["subject"] == t][-4:] == [
        "finished",
        "scored",
        "reviewed",
        "counted",
    ]
    assert lab.sub.last[t]["review"] == "placeholder"
    record = json.loads(
        (lab.private / "state" / "runs" / t / "scores" / f"{'a' * 40}.json").read_text()
    )
    assert record["status"] == "ok" and record["evaluator_version"] == "a" * 40


def test_the_scorer_is_asked_for_the_working_evaluator_with_the_sites_flags_and_the_labs_timeout(
    tmp_path,
):
    lab = make_submission(
        tmp_path, lab_changes={"evaluation": {"scorer_timeout_minutes": 7}}
    )
    [t] = finish(lab)
    settle_scoring(lab)
    request = json.loads(
        (lab.root / "trials" / t / "fake_score_request.json").read_text()
    )
    kwargs = request["kwargs"]
    assert (
        request["op"] == "score"
        and request["commit"] == "a" * 40
        and request["repo"] == str(lab.root / "project")
    )
    assert kwargs["trial_dir"] == str(lab.root / "trials" / t) and kwargs["scores_dir"] == str(lab.private / "state" / "runs" / t / "scores")  # fmt: skip
    assert kwargs["eval_src"] == str(lab.root / "evaluator" / ("a" * 40)) and kwargs["evaluator"] == "evaluate.py" and kwargs["version"] == "a" * 40  # fmt: skip
    assert (kwargs["case_set"], kwargs["lab"], kwargs["refs_src"]) == (
        "sel-v1",
        "test-lab",
        None,
    )
    assert (kwargs["timeout_s"], kwargs["attempts"], kwargs["flags"]) == (
        420,
        2,
        ["--network=none"],
    )
    assert kwargs["podman_scratch"] == "/tmp/podman"


def test_an_invalid_output_is_recorded_as_invalid_and_a_failed_scorer_as_a_lab_fault_with_a_retry(
    tmp_path,
):
    lab = make_submission(tmp_path)
    ids = finish(lab, seeds=[0, 1])
    (lab.root / "trials" / ids[0] / "fake_score").write_text("invalid")
    (lab.root / "trials" / ids[1] / "fake_score").write_text("failed")
    wait_for(lambda: (lab.sub.step(), lab.sub.state(ids[0]) == "invalid" and lab.sub.state(ids[1]) == "failed")[1], "both scored")  # fmt: skip
    assert lab.sub.last[ids[1]]["failure"] == "scorer_error" and [e["subject"] for e in events(lab, "scorer.failed")] == [ids[1]]  # fmt: skip
    assert "review" not in lab.sub.last[ids[0]]  # an invalid trial is not reviewed
    lab.sub.step()  # the retry is made at the step after the failure
    [retry] = [
        i for i, r in lab.sub.runs.items() if r.retry_of == ids[1]
    ]  # rule 2: the scorer's failure is the lab's
    assert lab.sub.state(retry) in ("pending", "approved")


def test_a_trial_whose_scoring_fails_is_retried_once_and_its_retry_failing_the_same_way_is_not_retried(
    tmp_path,
):
    # Security review: a failure of the scorer buys at most one new run per trial, never a loop.
    lab = make_submission(tmp_path)
    [first] = finish(lab, mode="failed")
    wait_for(lambda: (lab.sub.step(), lab.sub.state(first) == "failed")[1], "the failure")  # fmt: skip
    lab.sub.step()
    [retry] = [i for i, r in lab.sub.runs.items() if r.retry_of == first]
    lab.api.set("e2", "running", slurm_job_id="43", slurm_state="RUNNING")
    lab.sub.step()
    write_file(lab, retry, "started")
    write_file(lab, retry, "exit", exit_code=0)
    (lab.root / "trials" / retry / "fake_score").write_text("failed")
    lab.api.set("e2", "running")
    wait_for(lambda: (lab.sub.step(), lab.sub.state(retry) == "failed")[1], "the second failure")  # fmt: skip
    for _ in range(4):
        lab.sub.step()
    assert set(lab.sub.runs) == {first, retry} and lab.sub.last[retry]["failure"] == "scorer_error"  # fmt: skip


def test_one_trial_is_scored_at_a_time_and_a_step_does_not_wait_for_the_scorer(
    tmp_path,
):
    lab = make_submission(tmp_path)
    ids = finish(lab, seeds=[0, 1], mode="hang")
    began = time.monotonic()
    for _ in range(3):
        lab.sub.step()
    assert time.monotonic() - began < 5 and [lab.sub.state(t) for t in ids] == [
        "finished",
        "finished",
    ]
    assert lab.sub.scorer[0] == ids[0] and not (lab.root / "trials" / ids[1] / "fake_score_request.json").exists()  # the second waits its turn  # fmt: skip
    lab.sub.close()
    assert lab.sub.scorer is None


def test_a_scorer_that_wrote_no_record_is_tried_once_more_and_then_the_trial_is_lab_io(
    tmp_path,
):
    lab = make_submission(tmp_path)
    [t] = finish(lab, mode="nothing")
    wait_for(
        lambda: (lab.sub.step(), lab.sub.score_stalls.get(t, 0) == 1)[1],
        "the first failure",
    )
    assert lab.sub.state(t) == "finished" and not events(lab, "lab.io_stalled")
    wait_for(
        lambda: (lab.sub.step(), lab.sub.state(t) == "failed")[1], "the second failure"
    )
    assert lab.sub.last[t]["failure"] == "lab_io" and [
        e["subject"] for e in events(lab, "lab.io_stalled")
    ] == [t]
    lab.sub.step()
    assert any(r.retry_of == t for r in lab.sub.runs.values())


def test_a_scorer_past_its_deadline_is_killed_and_counts_as_a_failure(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(submission, "SCORER_ATTEMPTS", 0)
    monkeypatch.setattr(
        submission, "SCORER_SLACK_S", 1
    )  # the deadline is attempts x timeout + slack
    lab = make_submission(tmp_path)
    [t] = finish(lab, mode="hang")
    lab.sub.step()
    child = lab.sub.scorer[1]
    wait_for(lambda: (lab.sub.step(), child.timed_out)[1], "the kill")
    assert lab.sub.state(t) == "finished" and lab.sub.score_stalls[t] == 1
    lab.sub.close()


def test_a_restart_while_the_scorer_runs_scores_the_trial_again_without_changing_the_record(
    tmp_path,
):
    lab = make_submission(tmp_path)
    [t] = finish(lab, mode="count")
    lab.sub.step()
    wait_for(
        lambda: (lab.root / "trials" / t / "fake_score_runs").exists(), "the child ran"
    )
    lab.sub.close()  # serve was killed: the child with it
    again = lab.reopen()
    assert again.state(t) == "finished"
    settle_scoring(type("L", (), {"sub": again, "runs": again.runs})(), trials=[t])
    assert (lab.root / "trials" / t / "fake_score_runs").read_text().count(
        "x"
    ) >= 2 and again.state(t) == "counted"


def test_a_crash_between_scored_and_reviewed_is_finished_on_restart(
    tmp_path, monkeypatch
):
    lab = make_submission(tmp_path)
    [t] = finish(lab)
    original = type(lab.sub).move

    def crash_after_scored(self, trials, state, **data):
        original(self, trials, state, **data)
        if state == "scored":
            raise RuntimeError("serve was killed here")

    monkeypatch.setattr(type(lab.sub), "move", crash_after_scored)
    with pytest.raises(RuntimeError, match="killed here"):
        wait_for(lambda: (lab.sub.step(), False)[1], "never", timeout=20)
    monkeypatch.undo()
    lab.sub.close()
    again = lab.reopen()
    assert again.state(t) == "scored"
    again.step()
    assert again.state(t) == "counted"


def test_hidden_kinds_are_scored_but_never_reviewed_and_a_phase_two_lab_waits_for_the_real_review(
    tmp_path,
):
    lab = make_submission(tmp_path)
    [h] = lab.sub.add_batch("full_eval", template="poisson", overrides={}, seeds=[0], steps=100, commit="e" * 40, branch="main")  # fmt: skip
    lab.sub.step()
    lab.hidden_api.set("e1", "running", slurm_job_id="9", slurm_state="RUNNING")
    lab.sub.step()
    write_file(lab, h, "started")
    write_file(lab, h, "exit", exit_code=0)
    lab.sub.step()
    assert lab.sub.state(h) == "finished"
    settle_scoring(lab, until="scored", trials=[h])
    for _ in range(3):
        lab.sub.step()
    assert (
        lab.sub.state(h) == "scored"
    )  # scored with the private evaluator, never reviewed or counted
    two = make_submission(
        tmp_path / "two",
        lab_changes={
            "lab": {"instance": "test-lab", "site": "test", "phase": 2},
            "evaluation": {"noise_run": {"template": "poisson", "steps": 100}},
        },
    )
    [t] = finish(two)
    settle_scoring(two, until="scored", trials=[t])
    two.sub.step()
    assert two.sub.state(t) == "scored"  # EXTENSION: review


# --- reading the trials' files (item 7, item 18) --------------------------------------------


def test_started_and_exit_are_read_through_the_child_and_a_file_that_is_not_an_object_is_logged_and_ignored(
    tmp_path, caplog
):
    lab = make_submission(tmp_path)
    ids, _ = running_job(lab, seeds=[0, 1])
    (lab.root / "trials" / ids[0] / "started").write_text("[1]")
    write_file(lab, ids[1], "started")
    with caplog.at_level(logging.WARNING):
        lab.sub.step()
    assert [lab.sub.state(t) for t in ids] == [
        "queued",
        "running",
    ] and "unreadable" in caplog.text


def test_a_stalled_read_is_tried_again_once_and_the_second_stall_fails_the_trial_as_lab_io(
    tmp_path, monkeypatch
):
    lab = make_submission(tmp_path)
    ids, label = running_job(lab, seeds=[0, 1])
    write_file(lab, ids[0], "started")  # read before the stall
    monkeypatch.setattr(
        rread, "READ_TIMEOUT_S", 5.0
    )  # the line before the stall must arrive, even on a slow runner
    monkeypatch.setattr(rread, "CHILD", stalled_child("print(json.dumps({'trial': request['items'][0]['trial'], 'found': {'started': {}}, 'bad': [], 'io': None}), flush=True)\ntime.sleep(60)"))  # fmt: skip
    began = time.monotonic()
    lab.sub.step()
    assert (
        time.monotonic() - began < 30
    )  # the step waits for the child at most READ_TIMEOUT_S, never for the stalled read (60 s)
    assert (lab.sub.state(ids[0]), lab.sub.state(ids[1]), lab.sub.io_stalls) == (
        "running",
        "queued",
        {ids[1]: 1},
    )
    lab.sub.step()  # the second stall of the same trial
    assert (
        lab.sub.state(ids[1]) == "failed"
        and lab.sub.last[ids[1]]["failure"] == "lab_io"
    )
    assert [e["subject"] for e in events(lab, "lab.io_stalled")] == [ids[1]]
    assert lab.sub.state(ids[0]) == "running" and label


def test_a_trial_that_stalled_before_is_read_last_so_it_cannot_starve_the_others(
    tmp_path, monkeypatch
):
    lab = make_submission(tmp_path)
    ids, _ = running_job(lab, seeds=[0, 1, 2])
    monkeypatch.setattr(rread, "READ_TIMEOUT_S", 0.3)
    monkeypatch.setattr(
        rread, "CHILD", stalled_child("time.sleep(60)")
    )  # stalls on the first trial every time
    lab.sub.io_stalls[ids[0]] = 1
    seen = []
    original = rread.Child

    class Spy(original):
        def __init__(self, request, timeout_s, **kwargs):
            seen.append([i["trial"] for i in request["items"]])
            super().__init__(request, timeout_s, **kwargs)

    monkeypatch.setattr(rread, "Child", Spy)
    lab.sub.read_files(ids)
    assert seen == [[ids[1], ids[2], ids[0]]]


def test_an_io_error_from_the_file_system_fails_the_trial_at_once_without_a_charge_to_the_student(
    tmp_path, monkeypatch
):
    lab = make_submission(tmp_path)
    ids, label = running_job(lab, seeds=[0])
    monkeypatch.setattr(rread, "CHILD", stalled_child("print(json.dumps({'trial': request['items'][0]['trial'], 'found': {}, 'bad': [], 'io': 'started: Input/output error'}), flush=True)"))  # fmt: skip
    lab.sub.step()
    assert (
        lab.sub.state(ids[0]) == "failed"
        and lab.sub.last[ids[0]]["failure"] == "lab_io"
    )
    assert not [
        i for i, r in lab.sub.runs.items() if r.retry_of == ids[0]
    ]  # the job may still run: no retry yet
    end_job(lab, label)
    lab.sub.step()
    [retry] = [i for i, r in lab.sub.runs.items() if r.retry_of == ids[0]]
    assert (
        lab.sub.spent(student="student1-g1", problem="P-001") == (121, 1) and retry
    )  # the retry only: the lab's fault is not the student's


def test_a_file_reader_that_crashes_leaves_the_trials_as_they_were_and_is_logged(
    tmp_path, monkeypatch, caplog
):
    lab = make_submission(tmp_path)
    ids, _ = running_job(lab, seeds=[0])
    write_file(lab, ids[0], "started")
    monkeypatch.setattr(rread, "CHILD", stalled_child("sys.exit(5)"))
    with caplog.at_level(logging.ERROR):
        lab.sub.step()
    assert lab.sub.state(ids[0]) == "queued" and "exit code 5" in caplog.text


def test_a_batch_whose_job_ended_while_a_read_stalled_is_settled_at_a_later_step_not_failed_as_no_exit(
    tmp_path, monkeypatch
):
    lab = make_submission(tmp_path)
    ids, label = running_job(lab, seeds=[0])
    write_file(lab, ids[0], "started")
    write_file(lab, ids[0], "exit", exit_code=0)
    lab.api.set(
        label,
        "completed",
        slurm_job_id="42",
        slurm_state="COMPLETED",
        slurm_elapsed_s=60,
        slurm_nodes=1,
    )
    (lab.root / "trials" / ids[0] / "hang").write_text(
        ""
    )  # the fake child sleeps until killed (tests/fakes/rread_child.py)
    monkeypatch.setattr(
        rread, "READ_TIMEOUT_S", 1.0
    )  # a hang outlasts any deadline, so this only bounds the wait
    lab.sub.step()
    assert (
        lab.sub.state(ids[0]) == "queued"
        and not lab.sub.experiment["B-000001"]["ended"]
    )  # nothing was settled on a stalled read
    (lab.root / "trials" / ids[0] / "hang").unlink()
    monkeypatch.setattr(
        rread, "READ_TIMEOUT_S", 30.0
    )  # the read that works gets the real deadline
    lab.sub.step()
    assert (
        lab.sub.state(ids[0]) == "finished" and lab.sub.experiment["B-000001"]["ended"]
    )


def test_the_files_of_many_trials_are_read_in_one_child_per_step(tmp_path, monkeypatch):
    lab = make_submission(tmp_path)
    ids, _ = running_job(lab, seeds=[0, 1, 2, 3])
    made = []
    original = rread.Child
    monkeypatch.setattr(
        rread,
        "Child",
        lambda request, timeout, **kwargs: (
            made.append(request["op"]) or original(request, timeout, **kwargs)
        ),
    )
    lab.sub.step()
    assert made == ["files"] and len(ids) == 4


def test_two_stalls_hours_apart_do_not_fail_a_healthy_trial_only_stalls_in_a_row_do(
    tmp_path, monkeypatch
):
    """A read that comes back sets the count of stalls to zero (adversarial check of 15 Dec 2026, Sec. 3 item 4)."""
    lab = make_submission(tmp_path)
    ids, _ = running_job(lab, seeds=[0])
    write_file(lab, ids[0], "started")
    monkeypatch.setattr(rread, "READ_TIMEOUT_S", 0.5)
    healthy = rread.CHILD
    monkeypatch.setattr(rread, "CHILD", stalled_child("time.sleep(60)"))
    lab.sub.step()
    assert lab.sub.io_stalls == {ids[0]: 1}
    monkeypatch.setattr(rread, "CHILD", healthy)
    monkeypatch.setattr(
        rread, "READ_TIMEOUT_S", 30.0
    )  # a healthy child may start slowly on a loaded machine
    lab.sub.step()  # the read comes back
    assert lab.sub.io_stalls == {} and lab.sub.state(ids[0]) == "running"
    monkeypatch.setattr(rread, "READ_TIMEOUT_S", 0.5)
    monkeypatch.setattr(rread, "CHILD", stalled_child("time.sleep(60)"))
    lab.sub.step()  # hours later: one stall again, not the second
    assert lab.sub.state(ids[0]) == "running" and lab.sub.io_stalls == {ids[0]: 1}
