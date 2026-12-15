"""Submission against the real, patched the_lab.api servers and a fake Slurm (WP9b; marker ``the_lab_api``).

The unit tests (``tests/test_submission.py``) use an in-memory the_lab.api. This module runs the
same path (resource, idea, experiment, dispatch, job state, accounting, cancel) against the pinned
server started as ``start_server`` starts it, twice (visible and hidden), with the fake ``sbatch``,
``squeue`` and ``sacct`` of ``tests/fakes/fake_slurm.py``. The waits poll a condition with a
generous deadline: the server dispatches an experiment some seconds after it is created.
"""

import time

import pytest
from autoresearch.records import RunResult, read_state_json
from autoresearch.submission import CancelTrial, SubmitTrial

from helpers import THE_LAB_PYTHON, Clock, real_servers

pytestmark = [
    pytest.mark.the_lab_api,
    pytest.mark.skipif(
        not THE_LAB_PYTHON.exists(),
        reason="needs the patched the_lab.api (scripts/install_the_lab_api.sh)",
    ),
]
DEADLINE_S = 120


def poll(condition, what, step=None):
    """Poll until ``condition()`` is truthy, calling ``step()`` between looks; fail after :data:`DEADLINE_S`."""
    deadline = time.monotonic() + DEADLINE_S
    while not (found := condition()):
        if time.monotonic() > deadline:
            pytest.fail(f"timed out waiting for {what}")
        if step:
            step()
        time.sleep(1)
    return found


@pytest.fixture
def real(tmp_path):
    """:func:`running` with the defaults."""
    with real_servers(tmp_path) as lab:
        yield lab


def submit(lab, seeds):
    return [
        t["id"]
        for t in lab.sub.submit_trial(
            lab.agent, SubmitTrial(template="poisson", seeds=seeds, approach="A-001")
        )["trials"]
    ]


def experiment(lab, label, server="visible"):
    return lab.api_clients[server].get(f"/api/v1/experiments/{label}").json()


def test_a_batch_runs_from_submission_to_a_measured_charge_on_the_real_server(real):
    lab = real
    ids = submit(lab, [0, 1])
    lab.sub.step()
    label = lab.sub.experiment["B-000001"]["label"]
    exp = experiment(lab, label)
    assert (
        exp["meta"]["lab_batch_id"] == "B-000001"
        and exp["meta"]["EXPECTED_COMMIT"] == lab.commit
    )
    assert exp["meta"]["slurm_options"] == {"time": "00:07:15", "qos": "debug"}
    # The server dispatches after some seconds: sbatch (fake) answers 4242, and the trials are queued.
    poll(
        lambda: [lab.sub.state(t) for t in ids] == ["queued", "queued"],
        "the job to be submitted",
        step=lab.sub.step,
    )
    assert experiment(lab, label)["meta"]["slurm_job_id"] == "4242"
    for trial in ids:  # the job script's files
        (lab.root / "trials" / trial / "started").write_text(
            '{"at": "2026-12-14T10:00:00Z"}'
        )
    lab.sub.step()
    assert [lab.sub.state(t) for t in ids] == ["running", "running"]
    (lab.root / "trials" / ids[0] / "exit").write_text(
        '{"at": "2026-12-14T10:05:00Z", "exit_code": 0}'
    )
    (lab.root / "trials" / ids[1] / "exit").write_text(
        '{"at": "2026-12-14T10:05:00Z", "exit_code": 0}'
    )
    lab.scheduler.set(**{"squeue.out": "4242|RUNNING|2026-01-01T00:00:00\n"})
    lab.sub.step()
    assert [lab.sub.state(t) for t in ids] == ["finished", "finished"]
    lab.scheduler.set(
        **{
            "squeue.out": "",
            "sacct.out": "4242|COMPLETED|0:0|0|2026-01-01T00:00:00|2026-01-01T00:05:03|303|1\n",
        }
    )
    poll(
        lambda: lab.sub.experiment["B-000001"]["ended"],
        "the job's accounting",
        step=lab.sub.step,
    )
    # 303 s on one node is 84.17 milli-node-hours, rounded up to 85 and shared by two trials: 43 each, replacing the reserved 61.
    results = [
        read_state_json(lab.private / "state" / "runs" / t / "result.json", RunResult)
        for t in ids
    ]
    assert [r.charge_node_hours for r in results] == [0.043, 0.043] and {
        r.charge_source for r in results
    } == {"sacct"}
    assert [r.slurm_job_id for r in results] == ["4242", "4242"]
    assert lab.sub.spent(problem="P-001") == (86, 2)
    # The scorer (a fake child here) scores the finished trials and phase 1 counts them; a restart finds the same state.
    poll(
        lambda: [lab.sub.state(t) for t in ids] == ["counted", "counted"],
        "the scoring",
        step=lab.sub.step,
    )
    again = lab.reopen()
    assert [again.state(t) for t in ids] == ["counted", "counted"] and again.spent(
        problem="P-001"
    ) == (86, 2)


def test_cancelling_every_trial_cancels_the_experiment_through_the_real_cancel_route(
    real,
):
    lab = real
    ids = submit(lab, [0, 1])
    lab.sub.step()
    label = lab.sub.experiment["B-000001"]["label"]
    for trial in ids:
        lab.sub.cancel_trial(lab.agent, CancelTrial(trial=trial))
    assert all((lab.root / "trials" / t / "cancel").exists() for t in ids)
    poll(
        lambda: lab.sub.experiment["B-000001"]["ended"],
        "the experiment to end",
        step=lab.sub.step,
    )
    assert experiment(lab, label)["status"] == "cancelled"
    assert lab.sub.spent(problem="P-001") == (0, 0)


def test_a_hidden_kind_goes_to_the_hidden_server_and_never_the_visible_one(real):
    lab = real
    [trial] = lab.sub.add_batch(
        "full_eval",
        template="poisson",
        overrides={},
        seeds=[0],
        steps=100,
        commit=lab.commit,
        branch="main",
    )
    lab.sub.step()
    label = lab.sub.experiment["HB-000001"]["label"]
    assert experiment(lab, label, "hidden")["meta"]["lab_batch_id"] == "HB-000001"
    assert (
        lab.api_clients["visible"].get("/api/v1/experiments").json()["experiments"]
        == []
    )
    poll(
        lambda: lab.sub.state(trial) == "queued",
        "the hidden job to be submitted",
        step=lab.sub.step,
    )


def test_the_lab_batch_id_finds_an_experiment_made_before_a_crash_and_none_is_made_twice(
    real,
):
    lab = real
    [trial] = submit(lab, [0])
    lab.sub.step()
    # A lab manager that died after the create call and before it wrote the experiment event comes back with no memory of the label.
    again = lab.reopen()
    again.experiment.clear()
    again.step()
    listing = (
        lab.api_clients["visible"].get("/api/v1/experiments").json()["experiments"]
    )
    assert (
        len(listing) == 1
        and again.experiment["B-000001"]["label"] == listing[0]["label"]
    )
    assert again.state(trial) in ("approved", "queued")


def test_calls_pack_into_one_job_on_the_real_server_after_the_wait(tmp_path):
    clock = Clock()
    with real_servers(
        tmp_path, lab_changes={"packing": {"wait_minutes": 5}}, clock=clock
    ) as lab:
        first, second = submit(lab, [0]), submit(lab, [1])
        lab.sub.step()
        assert (
            lab.api_clients["visible"].get("/api/v1/experiments").json()["experiments"]
            == []
        )  # still waiting for company
        clock.advance(minutes=6)
        lab.sub.step()
        label = lab.sub.experiment["B-000001"]["label"]
        exp = experiment(lab, label)
        assert (
            exp["meta"]["requirements"] == {"kind": "gpu", "units": 2}
            and exp["meta"]["lab_batch_id"] == "B-000001"
        )
        assert lab.sub.runs[first[0]].batch == lab.sub.runs[second[0]].batch


def test_a_node_failure_is_retried_as_a_new_job_on_the_real_server(real):
    lab = real
    [trial] = submit(lab, [3])
    lab.sub.step()
    poll(
        lambda: lab.sub.state(trial) == "queued",
        "the job to be submitted",
        step=lab.sub.step,
    )
    lab.scheduler.set(
        **{
            "squeue.out": "",
            "sacct.out": "4242|NODE_FAIL|0:0|0|2026-01-01T00:00:00|2026-01-01T00:05:03|303|1\n",
        }
    )
    poll(lambda: lab.sub.state(trial) == "failed", "the failure", step=lab.sub.step)
    assert lab.sub.last[trial]["failure"] == "node_fault"
    lab.sub.step()
    [retry] = [i for i, r in lab.sub.runs.items() if r.retry_of == trial]
    label = lab.sub.experiment[lab.sub.runs[retry].batch]["label"]
    exp = experiment(lab, label)
    assert exp["meta"]["lab_batch_id"] == "B-000002" and exp["meta"][
        "requirements"
    ] == {"kind": "gpu", "units": 1}
    assert (
        lab.sub.runs[retry].seed == 3 and lab.sub.runs[retry].batch == "B-000002"
    )  # the same seed, a new batch


def test_once_slurm_has_a_job_cancelling_every_trial_does_not_call_the_cancel_route_and_the_job_is_charged(
    real,
):
    # Issue cancelled_experiment_has_no_slurm_evidence: the API's cancel makes one scancel whose failure is only printed.
    lab = real
    ids = submit(lab, [0, 1])
    lab.sub.step()
    label = lab.sub.experiment["B-000001"]["label"]
    poll(
        lambda: [lab.sub.state(t) for t in ids] == ["queued", "queued"],
        "the job",
        step=lab.sub.step,
    )
    for trial in ids:
        lab.sub.cancel_trial(lab.agent, CancelTrial(trial=trial))
    for _ in range(3):
        lab.sub.step()
    assert (
        experiment(lab, label)["status"] != "cancelled"
        and lab.scheduler.calls("scancel") == []
    )
    lab.scheduler.set(
        **{
            "squeue.out": "",
            "sacct.out": "4242|CANCELLED by 0|0:0|0|2026-01-01T00:00:00|2026-01-01T00:00:36|36|1\n",
        }
    )
    poll(
        lambda: lab.sub.experiment["B-000001"]["ended"],
        "the job's accounting",
        step=lab.sub.step,
    )
    assert (
        lab.sub.spent(problem="P-001")[0] == 10
    )  # 36 s of a node is 10 milli-node-hours, shared by two cancelled trials


def test_a_slurm_limit_refusal_waits_and_then_submits_again_as_attempt_two_on_the_real_server(
    tmp_path,
):
    clock = Clock()
    with real_servers(tmp_path, clock=clock) as lab:
        lab.scheduler.set(**{"sbatch.mode": "limit"})
        [trial] = submit(lab, [0])
        lab.sub.step()
        poll(
            lambda: lab.sub.state(trial) == "pending", "the refusal", step=lab.sub.step
        )
        assert (
            lab.sub.last[trial]["waiting_for"] == ["qos_limit"]
            and "retry_after" in lab.sub.last[trial]
        )
        lab.scheduler.set(**{"sbatch.mode": "ok"})
        before = len(
            lab.api_clients["visible"].get("/api/v1/experiments").json()["experiments"]
        )
        lab.sub.step()
        assert lab.sub.state(trial) == "pending"  # the wait has not passed
        clock.advance(seconds=30)
        poll(
            lambda: lab.sub.state(trial) == "queued",
            "the second attempt",
            step=lab.sub.step,
        )
        listing = (
            lab.api_clients["visible"].get("/api/v1/experiments").json()["experiments"]
        )
        assert (
            len(listing) == before + 1
            and lab.sub.experiment["B-000001"]["attempt"] == 2
        )
        assert (
            experiment(lab, lab.sub.experiment["B-000001"]["label"])["meta"][
                "lab_attempt"
            ]
            == 2
        )
