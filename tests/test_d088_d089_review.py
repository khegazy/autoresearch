# ruff: noqa: F811 - the fixtures imported from test_sessions2 are parameters of the tests
"""Adversarial review of D-088 (a job's walltime follows the commit's observed run time) and D-089 (an idle agent is
judged by its transcript's newest timestamped entry). Tests that fail expose a defect; the others pin an invariant.
"""

from __future__ import annotations

import json
import os
import time
from datetime import UTC, datetime

import autoresearch.sessions as sessions_module
import pytest
from autoresearch.records import RunRecord

from helpers import ROOMY, Clock, make_submission, submit
from test_candidates import (
    BEST,
    advance,
    agent_counters,
    make_lab,
    nominate,
    record,
    scores,
)
from test_records import RUN
from test_sessions2 import S1, idle, one, run_calls  # noqa: F401 - fixtures

CLEAN = {"started_at": "2026-12-14T10:00:00Z", "exit_code": 0}


# ------------------------------------------------------------------------------------ D-088: leaks


def test_a_hidden_runs_time_never_moves_the_pool_an_agent_sees_after_a_nomination(
    tmp_path,
):
    """Spec Sec. 3.4 (R-VIEW) and ``Submission.spent(agent_view=True)``: "no number an agent sees depends on how long
    a hidden run took". The pool charges each hidden run at its ``reserved_node_hours``, and a nomination sizes those
    from ``observed_s`` over every kind, hidden ones included. So two labs that differ only in how long an earlier
    hidden run of the baseline commit took show a student different pools, and different slot-release times."""
    grown, reserved = [], []
    for slow in (False, True):
        lab = make_lab(tmp_path / str(slow))
        visible = next(t for t in lab.sub.runs if t.startswith("T-"))
        run = lab.sub.runs[visible]
        # an earlier hidden run of the baseline commit, of no problem, so it is not in P-001's pool itself
        [hidden] = lab.sub.add_batch("full_eval", template=run.template, overrides={}, seeds=[0], steps=run.steps, commit=BEST, branch="main")  # fmt: skip
        lab.sub.dump_result(hidden, **CLEAN, finished_at="2026-12-14T11:00:00Z" if slow else "2026-12-14T10:00:30Z")  # fmt: skip
        before = agent_counters(lab)
        nominate(lab)
        grown.append(agent_counters(lab)[0] - before[0])
        reserved.append(lab.sub.reservations[record(lab).id]["walltime_s"])
    assert grown[0] == grown[1], f"the student's pool grew by {grown} milli-node-hours"
    assert (
        reserved[0] == reserved[1]
    )  # holding() releases the slots this long after the fill: agent-visible


def test_a_students_quote_and_walltime_ignore_hidden_runs_of_its_commit(tmp_path):
    lab = make_submission(tmp_path)
    sub = lab.sub
    first = submit(lab)["trials"][0]["id"]
    commit = sub.runs[first].commit
    [hidden] = sub.add_batch("full_eval", template="poisson", overrides={}, seeds=[0], steps=100, commit=commit, branch="main")  # fmt: skip
    sub.dump_result(hidden, **CLEAN, finished_at="2026-12-14T11:00:00Z")
    tpl = sub.lab.templates["poisson"]
    observed = sub.observed_s(commit, "poisson", 100)
    assert observed is None
    second = submit(lab, seeds=[7])["trials"][0]["id"]
    assert sub.runs[second].observed_s is None and sub.walltime([second]) == sub.job_walltime(tpl, 100, 1)  # fmt: skip


# ------------------------------------------------------------------------------------ D-088: one number


def test_a_trial_that_joins_a_waiting_batch_is_quoted_what_the_join_costs(tmp_path):
    """Gate 7 charges a packed call "the growth of that job's reserved size". A batch made before the commit had a
    clean run is sized by the estimate; a visible run of 245 s then finishes; a second trial joins the batch and the
    job's walltime becomes ``walltime`` = the max of its runs' ``observed_s``. The quote takes the new observed time
    for the job both before and after the join, so it misses the growth of the first trial's share."""
    lab = make_submission(
        tmp_path,
        site_changes=ROOMY,
        clock=Clock(),
        lab_changes={"packing": {"wait_minutes": 3}},
    )
    sub = lab.sub
    first = submit(lab)["trials"][0]["id"]
    commit, batch = sub.runs[first].commit, sub.runs[first].batch
    [other] = sub.add_batch("baseline", template="poisson", overrides={}, seeds=[5], steps=100, commit=commit, branch="main")  # fmt: skip
    sub.dump_result(
        other, **CLEAN, finished_at="2026-12-14T10:04:05Z"
    )  # a visible clean run of 245 s
    observed = sub.observed_s(commit, "poisson", 100)
    _, quoted = sub.quote(sub.lab.templates["poisson"], 100, [1], ("agent", lab.agent.lab_id, commit, "poisson", 100), True, observed_s=observed)  # fmt: skip
    before = sub.job_milli(
        sub.walltime([first]), 1
    )  # the job's reserved size while it waits for company
    second = submit(lab, seeds=[1])["trials"][0]["id"]
    assert sub.runs[second].batch == batch  # it joined
    assert sub.walltime([first, second]) == 668  # the job now asks 245 s x 1.5 + 300 s
    assert sub.job_milli(sub.walltime([first, second]), 2) - before == quoted


def test_the_approval_subject_does_not_move_when_the_history_grows(tmp_path):
    lab = make_submission(tmp_path)
    sub = lab.sub
    first = submit(lab)["trials"][0]["id"]
    sub.dump_result(first, **CLEAN, finished_at="2026-12-14T10:04:05Z")
    second = submit(lab, seeds=[1])["trials"][0]["id"]
    subject = sub.subject("A-001", [second])
    sub.dump_result(
        first, **CLEAN, finished_at="2026-12-14T10:01:00Z"
    )  # the history now says 60 s
    [other] = sub.add_batch("baseline", template="poisson", overrides={}, seeds=[5], steps=100, commit=sub.runs[first].commit, branch="main")  # fmt: skip
    sub.dump_result(other, **CLEAN, finished_at="2026-12-14T13:00:00Z")
    assert sub.subject("A-001", [second]) == subject


def test_no_hidden_job_or_rerun_asks_more_than_its_reservation_however_the_history_grows(
    tmp_path,
):
    lab = make_lab(tmp_path)
    visible = next(t for t in lab.sub.runs if t.startswith("T-"))
    lab.sub.dump_result(visible, **CLEAN, finished_at="2026-12-14T10:04:05Z")
    nominate(lab)
    candidate = record(lab)
    held = lab.sub.reservations[candidate.id]["walltime_s"]
    for runs in (candidate.challenger_runs, candidate.best_runs):
        assert lab.sub.walltime(runs) <= held
    # a much slower clean run of the baseline commit appears before a rerun is made
    run = lab.sub.runs[visible]
    [late] = lab.sub.add_batch("baseline", template=run.template, overrides={}, seeds=[9], steps=run.steps, commit=BEST, branch="main")  # fmt: skip
    lab.sub.dump_result(late, **CLEAN, finished_at="2026-12-14T15:00:00Z")
    failed = candidate.best_runs[0]
    advance(lab, scores(), code=lambda lab, t: int(t == failed))
    lab.tools.step()
    reruns = [t for t, r in lab.sub.runs.items() if r.retry_of]
    assert reruns and lab.sub.walltime(reruns) <= held


def test_a_run_record_written_before_d088_still_reads_and_is_sized_by_the_estimate():
    old = {k: v for k, v in RUN.items() if k != "observed_s"}
    assert RunRecord.model_validate(old).observed_s is None


@pytest.mark.parametrize(
    "finished", [None, "2026-12-14T10:00:00Z", "2026-12-14T09:59:00Z"]
)
def test_an_unfinished_zero_or_negative_run_gives_no_observed_time(tmp_path, finished):
    lab = make_submission(tmp_path)
    sub = lab.sub
    first = submit(lab)["trials"][0]["id"]
    sub.dump_result(first, **CLEAN, finished_at=finished)
    assert sub.observed_s(sub.runs[first].commit, "poisson", 100) is None


# ------------------------------------------------------------------------------------ D-089


def _stamp(seconds_ago: float) -> str:
    return datetime.fromtimestamp(time.time() - seconds_ago, UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")  # fmt: skip


def _transcript(rig):
    (path,) = (rig.sessions.work_dir(S1) / "home").glob(".claude/projects/*/*.jsonl")
    return path


def test_a_huge_last_entry_written_after_the_stop_is_a_turn(lab, one, monkeypatch):
    """A last entry larger than the tail leaves no whole line to read: the file time must stand in (D-089)."""
    monkeypatch.setattr(sessions_module, "IDLE_SECONDS", 300.0)
    idle(one, S1, seconds=2000.0)
    path = _transcript(one)
    with path.open("a") as f:
        f.write(json.dumps({"type": "assistant", "timestamp": _stamp(2100)}) + "\n")
        f.write(json.dumps({"type": "user", "timestamp": _stamp(600), "pad": "x" * (2 * 1024 * 1024)}) + "\n")  # fmt: skip
    when = time.time() - 600
    os.utime(path, (when, when))
    before = run_calls(lab)
    assert one.sessions.nudge(S1, "Wake up.") is False
    assert run_calls(lab) == before


def test_a_malformed_newest_timestamp_falls_back_to_the_file_time(
    lab, one, monkeypatch
):
    monkeypatch.setattr(sessions_module, "IDLE_SECONDS", 300.0)
    idle(one, S1, seconds=2000.0)
    path = _transcript(one)
    with path.open("a") as f:
        f.write(json.dumps({"type": "assistant", "timestamp": "zzz"}) + "\n")
    when = time.time() - 600
    os.utime(path, (when, when))
    assert one.sessions.nudge(S1, "Wake up.") is False


def test_a_transcript_that_is_a_symlink_is_judged_by_the_links_own_time(
    lab, one, monkeypatch
):
    monkeypatch.setattr(sessions_module, "IDLE_SECONDS", 300.0)
    idle(one, S1, seconds=2000.0)
    path = _transcript(one)
    target = path.with_suffix(".real")
    target.write_text(json.dumps({"type": "assistant", "timestamp": _stamp(60)}) + "\n")
    path.unlink()
    path.symlink_to(target)
    when = time.time() - 600
    os.utime(path, (when, when), follow_symlinks=False)
    assert (
        one.sessions.nudge(S1, "Wake up.") is False
    )  # the link was written after the stop
