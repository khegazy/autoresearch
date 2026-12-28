"""Tests of the holds of ``Submission.promote`` that package 9b part 2 added: packing (spec Sec. 2.3), the shared QOS (Sec. 2.5), alerts (gate 10), candidate slots (Sec. 4 rule 6) and the back-off after a Slurm limit (D-014).

``wait_minutes`` is 0 in ``helpers.SUBMISSION_LAB`` so the other submission tests approve at once; the packing tests set it.
"""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime, timedelta
from fractions import Fraction

import pytest
from autoresearch import submission
from autoresearch.records import Alert, Approach, append_decision, write_record
from autoresearch.submission import reserved_milli
from autoresearch.trial import utc_now

from helpers import (
    GIT_IDENTITY,
    ROOMY,
    SUBMISSION_LAB,
    SUBMISSION_SITE,
    Clock,
    cancel,
    cap_config,
    end_job,
    events,
    make_agent,
    make_submission,
    submit,
)

PACK = {"packing": {"wait_minutes": 5}}
SHARED = {"qos": {"full_node": "regular", "short": {"name": "debug", "max_minutes": 30, "max_running": 9, "max_queued": 9}, "shared": {"name": "shared", "max_gpus": 2}}}  # fmt: skip


def submitted(lab, trial) -> datetime:
    return datetime.fromisoformat(lab.sub.runs[trial].submitted_at)


def waiting(lab, trial) -> list[str]:
    return lab.sub.last[trial]["waiting_for"]


def batch_of(lab, trial) -> str:
    return lab.sub.runs[trial].batch


# --- arithmetic ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("seconds", "trials", "share", "milli"),
    [
        (3600, 1, Fraction(1), 1000),
        (
            3601,
            1,
            Fraction(1),
            1001,
        ),  # a second over rounds up to the next milli-node-hour
        (3600, 3, Fraction(1), 334),  # 333.33 up
        (3600, 4, Fraction(1), 250),
        (14400, 1, Fraction(1, 4), 1000),  # one GPU of four for four hours
        (14401, 1, Fraction(1, 4), 1001),
        (
            14400,
            2,
            Fraction(1, 2),
            1800 * 1000 // 1800 // 1,
        ),  # 14400 s x 1/2 node / 2 trials = 1 node-hour each
        (1, 1, Fraction(1, 4), 1),  # never zero for a job that runs
        (0, 1, Fraction(1), 0),
    ],
)
def test_the_reserved_size_is_the_walltime_times_the_node_fraction_shared_by_the_trials_rounded_up(
    seconds, trials, share, milli
):
    assert reserved_milli(seconds, trials, share) == milli


def test_the_qos_is_shared_up_to_max_gpus_then_short_up_to_the_short_walltime_then_the_full_node(
    tmp_path,
):
    lab = make_submission(tmp_path, site_changes=SHARED)
    qos = lambda seconds, gpus: lab.sub.qos_of(seconds, gpus)  # noqa: E731
    assert (qos(60, 1), qos(60, 2), qos(60, 3), qos(60, 4)) == (
        "shared",
        "shared",
        "debug",
        "debug",
    )
    assert (qos(1800, 3), qos(1801, 3), qos(10**6, 4)) == (
        "debug",
        "regular",
        "regular",
    )  # exactly 30 minutes still fits debug
    assert (
        qos(10**6, 1) == "shared"
    )  # the shared QOS has its own limits: the walltime is not checked against debug's
    off = make_submission(tmp_path / "off")  # qos.shared is absent
    assert (off.sub.qos_of(60, 1), off.sub.qos_of(1801, 1)) == ("debug", "regular")


def test_a_job_of_up_to_max_gpus_trials_goes_to_the_shared_qos_with_a_fraction_of_a_nodes_reserve(
    tmp_path,
):
    lab = make_submission(tmp_path, site_changes=SHARED)
    ids = [t["id"] for t in submit(lab, seeds=[0, 1])["trials"]]
    lab.sub.step()
    [exp] = lab.api.experiments.values()
    assert exp["meta"]["slurm_options"]["qos"] == "shared" and exp["meta"][
        "requirements"
    ] == {"kind": "gpu", "units": 2}
    # 435 s x (2 / 4 of a node) is 60.4 milli-node-hours: 61 for the job, 31 for each of its two trials (rounded up per trial).
    assert [lab.sub.runs[t].reserved_node_hours for t in ids] == [0.031, 0.031]
    assert lab.sub.spent(problem="P-001") == (62, 2)
    three = [t["id"] for t in submit(lab, seeds=[2, 3, 4])["trials"]]
    lab.sub.step()
    assert (
        lab.api.experiments["e2"]["meta"]["slurm_options"]["qos"] == "debug" and three
    )


@pytest.mark.parametrize(
    ("seeds", "changes", "mib"),
    [
        ([0, 1, 2, 3], {}, 100 * 1024 // 4),  # a whole node shared by four
        ([0, 1, 2], {}, 100 * 1024 // 3),  # rounded down: never more than the node has
        ([0], {}, 100 * 1024),
        (
            [0, 1],
            SHARED,
            100 * 1024 // 4,
        ),  # shared QOS: half a node for two, a quarter each
        ([0], SHARED, 100 * 1024 // 4),  # a quarter of a node for one
    ],
)
def test_each_trial_gets_an_equal_part_of_the_memory_its_job_has_to_srun_and_podman_gets_only_the_site_flags(
    tmp_path, seeds, changes, mib
):
    site = {**changes, "node_memory_gib": 100, "containers": {"podman_scratch": "/tmp/podman", "trial_flags": ["--network=none", "--gpu"]}}  # fmt: skip
    lab = make_submission(tmp_path, site_changes=site)
    submit(lab, seeds=seeds)
    lab.sub.step()
    [exp] = lab.api.experiments.values()
    steps = [line.split(" >")[0].split() for line in exp["script"].splitlines() if " step " in line]  # fmt: skip
    assert len(steps) == len(seeds)
    for words in (
        steps
    ):  # the memory is the step's own argument; podman gets only the site's flags
        assert words[-3:] == [str(mib), "--network=none", "--gpu"]


@pytest.mark.parametrize(
    "flag", [["--memory=1g"], ["--memory", "1g"], ["--memory-swap=2g"], ["--memory-reservation", "1g"], ["-m", "1g"], ["-m1g"]]
)  # fmt: skip
def test_the_site_file_may_not_set_the_memory_of_a_trial(flag):
    containers = {
        **SUBMISSION_SITE["containers"],
        "trial_flags": ["--network=none", *flag],
    }
    with pytest.raises(ValueError, match="trial_flags must not set memory"):
        submission.SiteSettings.model_validate(
            {**SUBMISSION_SITE, "containers": containers}
        )


@pytest.mark.parametrize("bad", [0, -1, 1.5, True, "big", None])
def test_a_template_with_a_bad_max_bytes_is_refused_when_the_lab_loads(bad):
    template = SUBMISSION_LAB["templates"]["poisson"]
    with pytest.raises(ValueError, match=r"outputs\.max_bytes"):
        submission.Template.model_validate(
            {**template, "outputs": {**template["outputs"], "max_bytes": bad}}
        )
    submission.Template.model_validate(
        {**template, "outputs": {**template["outputs"], "max_bytes": 1}}
    )
    submission.Template.model_validate(template)  # absent: the scorer's default applies


@pytest.mark.parametrize("bad", [0, -1, 1.5, None, "many"])
def test_the_site_file_must_give_the_node_memory_as_a_whole_number_of_gib(bad):
    with pytest.raises(ValueError, match="node_memory_gib"):
        submission.SiteSettings.model_validate(
            {**SUBMISSION_SITE, "node_memory_gib": bad}
        )
    site = {k: v for k, v in SUBMISSION_SITE.items() if k != "node_memory_gib"}
    with pytest.raises(ValueError, match="node_memory_gib"):
        submission.SiteSettings.model_validate(site)


@pytest.mark.parametrize(
    ("elapsed_s", "milli"),
    [(3600, 250), (3601, 251), (3599, 250), (1, 1), (14400, 1000)],
)
def test_the_measured_charge_of_a_shared_job_is_the_fraction_of_the_node_rounded_up_and_split_between_trials(
    tmp_path, elapsed_s, milli
):
    lab = make_submission(tmp_path, site_changes=SHARED)
    [a] = (t["id"] for t in submit(lab, seeds=[0])["trials"])
    lab.sub.step()
    lab.api.set("e1", "running", slurm_job_id="42", slurm_state="RUNNING")
    lab.sub.step()
    end_job(lab, "e1", elapsed_s=elapsed_s)
    lab.sub.step()
    assert (
        lab.sub.spent(problem="P-001")[0] == milli
    )  # nodes x elapsed x (1 / 4), one trial in the job
    assert lab.sub.state(a) == "failed"  # no exit file: the charge is the same


def test_a_shared_job_is_not_counted_against_the_short_qos_limits(tmp_path):
    lab = make_submission(
        tmp_path, lab_changes=cap_config(students__max_jobs=9, jobs__total_max=None),
        site_changes={"qos": {**SHARED["qos"], "short": {"name": "debug", "max_minutes": 30, "max_running": 1, "max_queued": 1}}},
    )  # fmt: skip
    first, second, third = (
        submit(lab, seeds=range(i, i + n))["trials"]
        for i, n in ((0, 2), (2, 2), (4, 3))
    )
    lab.sub.step()
    assert [lab.sub.state(t[0]["id"]) for t in (first, second, third)] == [
        "queued" if False else "approved"
    ] * 3
    assert [
        e["meta"]["slurm_options"]["qos"] for e in lab.api.experiments.values()
    ] == ["shared", "shared", "debug"]


def test_a_recorded_qos_is_what_charges_even_if_the_site_file_changes_while_the_job_runs(
    tmp_path,
):
    lab = make_submission(tmp_path, site_changes=SHARED)
    submit(lab, seeds=[0])
    lab.sub.step()
    lab.api.set("e1", "running", slurm_job_id="42", slurm_state="RUNNING")
    lab.sub.step()
    again = lab.reopen()
    again.site = again.site.model_copy(
        update={"qos": again.site.qos.model_copy(update={"shared": None})}
    )
    end_job(lab, "e1", elapsed_s=3600)
    again.step()
    assert (
        again.spent(problem="P-001")[0] == 250
        and again.experiment["B-000001"]["qos"] == "shared"
    )


# --- packing (item 5) ----------------------------------------------------------------------


def test_a_part_filled_batch_waits_the_wait_minutes_and_goes_at_the_exact_minute(
    tmp_path,
):
    clock = Clock()
    lab = make_submission(tmp_path, lab_changes=PACK, clock=clock)
    [t] = (x["id"] for x in submit(lab, seeds=[0])["trials"])
    lab.sub.step()
    assert (lab.sub.state(t), waiting(lab, t)) == (
        "pending",
        ["pack"],
    ) and lab.api.experiments == {}
    clock.frozen = submitted(lab, t) + timedelta(minutes=5) - timedelta(seconds=1)
    lab.sub.step()
    assert lab.sub.state(t) == "pending"
    clock.frozen = submitted(lab, t) + timedelta(
        minutes=5
    )  # the boundary itself: no hold
    lab.sub.step()
    assert (
        lab.sub.state(t) == "approved"
        and waiting(lab, t) == []
        and list(lab.api.experiments) == ["e1"]
    )


def test_a_second_call_joins_the_waiting_batch_and_a_full_node_goes_at_once(tmp_path):
    lab = make_submission(tmp_path, lab_changes=PACK)
    first = [x["id"] for x in submit(lab, seeds=[0])["trials"]]
    second = [x["id"] for x in submit(lab, seeds=[1, 2])["trials"]]
    lab.sub.step()
    assert {batch_of(lab, t) for t in first + second} == {"B-000001"} and all(
        lab.sub.state(t) == "pending" for t in first + second
    )  # three of four: still waits
    fourth = [x["id"] for x in submit(lab, seeds=[3])["trials"]]
    lab.sub.step()
    assert {batch_of(lab, t) for t in fourth} == {"B-000001"} and {
        lab.sub.state(t) for t in first + second + fourth
    } == {"approved"}
    assert (
        len(lab.api.experiments) == 1
        and lab.api.experiments["e1"]["meta"]["requirements"]["units"] == 4
    )


def test_a_call_that_overfills_the_node_fills_it_and_starts_a_new_waiting_batch(
    tmp_path,
):
    lab = make_submission(tmp_path, lab_changes=PACK)
    submit(lab, seeds=[0, 1, 2])
    ids = [x["id"] for x in submit(lab, seeds=[3, 4])["trials"]]
    lab.sub.step()
    assert [batch_of(lab, t) for t in ids] == ["B-000001", "B-000002"]
    assert [lab.sub.state(t) for t in ids] == ["approved", "pending"] and waiting(
        lab, ids[1]
    ) == ["pack"]


def test_the_trials_of_a_packed_job_are_reserved_as_one_job_of_their_number(tmp_path):
    lab = make_submission(tmp_path, lab_changes=PACK)
    a = [x["id"] for x in submit(lab, seeds=[0])["trials"]]
    b = [x["id"] for x in submit(lab, seeds=[1])["trials"]]
    # The reserve of a job is its trials times each one's share of the walltime, read from the batch (not from the runs),
    # so the trial that joined changes its sibling's reserve: 435 s is 120.8 milli-node-hours, 61 for each of two trials.
    assert (
        lab.sub.spent(problem="P-001")
        == (len(a + b) * reserved_milli(435, 2), 2)
        == (122, 2)
    )


@pytest.mark.parametrize("what", ["commit", "student"])
def test_calls_that_differ_in_commit_or_student_do_not_share_a_batch(tmp_path, what):
    commits = iter(["1" * 40, "2" * 40])
    lab = make_submission(
        tmp_path,
        lab_changes=PACK,
        fetch=(lambda agent, approach, bundle: next(commits))
        if what == "commit"
        else None,
    )
    other = make_agent("student2-g1")
    if what == "student":
        write_record(lab.notebook, Approach(**{**lab.sub.find(Approach, "A-001")[0].model_dump(), "id": "A-002", "originator": "student2-g1", "student": "student2-g1", "branch": "idea/2"}))  # fmt: skip
        append_decision(lab.decisions, kind="budget_allocation", by="postdoc", target="student2-g1", value={"problem": "P-001", "node_hours_milli": 5000, "trials": 50})  # fmt: skip
    a = submit(lab, seeds=[0])["trials"][0]["id"]
    b = submit(
        lab,
        seeds=[1],
        **({"agent": other, "approach": "A-002"} if what == "student" else {}),
    )["trials"][0]["id"]
    assert batch_of(lab, a) != batch_of(lab, b)


def test_a_call_that_needs_approval_is_held_for_that_and_not_packed_even_after_it_is_approved(
    tmp_path,
):
    clock = Clock()
    lab = make_submission(
        tmp_path, approach={"trial_steps": 20000}, clock=clock,
        lab_changes={**PACK, "budget": {**cap_config()["budget"], "problem": {"default": {"node_hours": 100, "trials": 100, "days": 7}, "ceiling": {"node_hours": 200, "trials": 400, "days": 14}}, "project": {"test": 1000}}},
    )  # fmt: skip
    append_decision(lab.decisions, kind="budget_allocation", by="postdoc", target="student1-g1", value={"problem": "P-001", "node_hours_milli": 100000, "trials": 50})  # fmt: skip
    a = submit(lab, seeds=[0])["trials"][0]["id"]
    assert waiting(lab, a) == [
        "approval"
    ]  # not "pack": a joinable batch has no approval
    [(request, _)] = lab.sub.approvals()
    append_decision(lab.decisions, kind="approval", by="professor", target=request.id, value="approve", request_sha256=request.sha256)  # fmt: skip
    lab.sub.step()
    assert lab.sub.state(a) == "approved"  # no wait for company either


def test_a_call_is_sized_and_built_with_one_packing_decision(tmp_path):
    # Security review: the budget check used the packed lanes, the batch was built unpacked when the call was "large".
    # Here packing would leave one seed alone in a second batch (a whole node for one trial: large), while the unpacked
    # batch of three shares one node (not large): the call is built unpacked, needs no approval and is charged as built.
    limits = {"per_trial": 0.07, "per_batch": 2, "per_student": 8}
    lab = make_submission(tmp_path, lab_changes={**PACK, "budget": {**cap_config()["budget"], "approval": limits}})  # fmt: skip
    first = [x["id"] for x in submit(lab, seeds=[0, 1])["trials"]]
    answer = submit(lab, seeds=[2, 3, 4])
    second = [x["id"] for x in answer["trials"]]
    seconds = lab.sub.walltime([first[0]])
    assert {batch_of(lab, t) for t in second}.isdisjoint({batch_of(lab, t) for t in first})  # fmt: skip
    assert all("approval" not in waiting(lab, t) for t in second) and lab.sub.approvals() == []  # fmt: skip
    assert answer["reserved_node_hours"] == lab.sub.job_milli(seconds, 3) / 1000
    assert lab.sub.spent(student="student1-g1", problem="P-001")[0] <= 5000


def test_a_batch_that_was_approved_is_not_joined_by_a_later_call(tmp_path):
    clock = Clock()
    lab = make_submission(tmp_path, lab_changes=PACK, clock=clock)
    a = submit(lab, seeds=[0])["trials"][0]["id"]
    clock.advance(minutes=6)
    lab.sub.step()
    assert lab.sub.state(a) == "approved"
    b = submit(lab, seeds=[1])["trials"][0]["id"]
    assert batch_of(lab, b) == "B-000002"


def test_zero_wait_minutes_means_no_waiting_and_no_joining(tmp_path):
    lab = make_submission(tmp_path)  # wait_minutes: 0
    a = submit(lab, seeds=[0])["trials"][0]["id"]
    lab.sub.step()
    b = submit(lab, seeds=[1])["trials"][0]["id"]
    assert lab.sub.state(a) == "approved" and batch_of(lab, a) != batch_of(lab, b)


def test_a_trial_cancelled_while_its_batch_waits_leaves_the_others_waiting_and_a_restart_keeps_the_wait(
    tmp_path,
):
    clock = Clock()
    lab = make_submission(tmp_path, lab_changes=PACK, clock=clock)
    a, b = (x["id"] for x in submit(lab, seeds=[0, 1])["trials"])
    cancel(lab, a)
    again = lab.reopen()
    again.step()
    assert (
        again.state(a) == "cancelled"
        and again.state(b) == "pending"
        and again.last[b]["waiting_for"] == ["pack"]
    )
    clock.frozen = datetime.fromisoformat(again.runs[a].submitted_at) + timedelta(
        minutes=5
    )  # the wait counts from the oldest member, cancelled or not
    again.step()
    assert again.state(b) == "approved"


def test_a_trial_is_charged_by_the_job_it_ran_in_after_joining(tmp_path):
    clock = Clock()
    lab = make_submission(tmp_path, lab_changes=PACK, clock=clock)
    a, b = (submit(lab, seeds=[i])["trials"][0]["id"] for i in (0, 1))
    clock.advance(minutes=6)
    lab.sub.step()
    lab.api.set("e1", "running", slurm_job_id="42", slurm_state="RUNNING")
    lab.sub.step()
    end_job(lab, "e1", elapsed_s=3600)
    lab.sub.step()
    assert lab.sub.spent(problem="P-001") == (1000, 2) and {
        batch_of(lab, a),
        batch_of(lab, b),
    } == {"B-000001"}


# --- back-off after a Slurm limit (item 15, D-014) ------------------------------------------

LIMIT = "slurm submit failed: sbatch: error: Batch job submission failed: QOSMaxSubmitJobPerUserLimit"


def retry_after(lab, trial) -> datetime:
    return datetime.fromisoformat(lab.sub.last[trial]["retry_after"])


def test_the_backoff_doubles_with_each_attempt_up_to_the_cap_and_ends_at_its_exact_second(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(submission, "MAX_BACKOFF_S", 12)
    clock = Clock(
        datetime.now(UTC).replace(microsecond=0) + timedelta(seconds=3)
    )  # whole seconds (the journal keeps them), 3 s ahead so no record made during the test is later than the clock
    lab = make_submission(tmp_path, clock=clock)  # query_interval is 5 s
    [t] = (x["id"] for x in submit(lab, seeds=[0])["trials"])
    lab.sub.step()
    for attempt, delay in (
        (1, 5),
        (2, 10),
        (3, 12),
        (4, 12),
    ):  # 5 x 2^(n-1), capped at 12
        lab.api.set(f"e{attempt}", "failed", error=LIMIT)
        lab.sub.step()
        assert (lab.sub.state(t), waiting(lab, t)) == ("pending", ["qos_limit"])
        assert retry_after(lab, t) == clock.now() + timedelta(seconds=delay)
        clock.frozen = retry_after(lab, t) - timedelta(seconds=1)
        lab.sub.step()
        assert lab.sub.state(t) == "pending" and len(lab.api.experiments) == attempt
        clock.frozen = retry_after(
            lab, t
        )  # the exact second: submitted again, as attempt + 1
        lab.sub.step()
        assert (
            lab.sub.state(t) == "approved" and len(lab.api.experiments) == attempt + 1
        )
    assert [e["meta"]["lab_attempt"] for e in lab.api.experiments.values()] == [
        1,
        2,
        3,
        4,
        5,
    ]


def test_the_backoff_survives_a_restart_and_a_cancel_during_it_ends_the_trial(tmp_path):
    clock = Clock(
        datetime.now(UTC).replace(microsecond=0) + timedelta(seconds=3)
    )  # whole seconds (the journal keeps them), 3 s ahead so no record made during the test is later than the clock
    lab = make_submission(tmp_path, clock=clock)
    a, b = (x["id"] for x in submit(lab, seeds=[0, 1])["trials"])
    lab.sub.step()
    lab.api.set("e1", "failed", error=LIMIT)
    lab.sub.step()
    after = retry_after(lab, a)
    again = lab.reopen()
    assert (again.state(a), again.last[a]["retry_after"]) == (
        "pending",
        lab.sub.last[a]["retry_after"],
    )
    again.step()
    assert again.state(a) == "pending" and len(lab.api.experiments) == 1
    cancel_result = again.cancel_trial(lab.agent, submission.CancelTrial(trial=b))
    assert cancel_result["state"] == "cancelled"
    clock.frozen = after
    again.step()
    assert (
        again.state(a) == "approved" and len(lab.api.experiments) == 2
    )  # the cancelled sibling is no longer in the script
    assert (
        b not in lab.api.experiments["e2"]["script"]
        and a in lab.api.experiments["e2"]["script"]
    )


def test_another_error_is_not_a_limit_and_waits_for_nothing(tmp_path):
    lab = make_submission(tmp_path)
    [t] = (x["id"] for x in submit(lab)["trials"])
    lab.sub.step()
    lab.api.set(
        "e1", "failed", error="slurm submit failed: sbatch: error: invalid account"
    )
    lab.sub.step()
    assert lab.sub.state(t) == "failed" and "retry_after" not in lab.sub.last[t]


# --- alert holds (item 4, gate 10) ---------------------------------------------------------


def git(path, *args):
    done = subprocess.run(
        ["git", "-C", str(path), *args],
        check=True,
        capture_output=True,
        text=True,
        env={**__import__("os").environ, **GIT_IDENTITY},
    )
    return done.stdout.strip()


def with_project(tmp_path, **kwargs):
    """A lab whose ``project`` clone is a git repository on ``main`` (files ``model.py`` and ``evaluate.py``) and whose fetch gives the commit ``branch_commit`` made by ``lab.commit``."""
    box = {}
    lab = make_submission(
        tmp_path, fetch=lambda agent, approach, bundle: box["commit"], **kwargs
    )
    path = lab.root / "project"
    git(path, "init", "-q", "-b", "main")
    (path / "model.py").write_text("x = 1\n")
    (path / "evaluate.py").write_text("score = 1\n")
    git(path, "add", ".")
    git(path, "commit", "-qm", "base")
    lab.main = git(path, "rev-parse", "HEAD")

    def commit(**files):
        git(path, "checkout", "-q", "-B", "work", lab.main)
        for name, text in files.items():
            (path / name).write_text(text)
        git(path, "add", "-A")
        git(path, "commit", "-qm", "work", "--allow-empty")
        box["commit"] = git(path, "rev-parse", "HEAD")
        return box["commit"]

    lab.commit = commit
    return lab


def alert(lab, scope, id_="AL-0001", main_commit=None):
    return write_record(lab.notebook, Alert(id=id_, originator="postdoc", created_at=utc_now(), scope=scope, reason="a bug", main_commit=main_commit or lab.main))  # fmt: skip


def test_an_open_alert_holds_a_trial_whose_commit_has_the_alerted_file_unchanged_and_clearing_it_releases_the_trial(
    tmp_path,
):
    lab = with_project(tmp_path)
    lab.commit(**{"other.py": "y = 2\n"})  # model.py is the same blob as on main
    alert(lab, {"paths": ["model.py"]})
    [t] = (x["id"] for x in submit(lab)["trials"])
    lab.sub.step()
    assert (lab.sub.state(t), waiting(lab, t)) == (
        "pending",
        ["alert"],
    ) and lab.api.experiments == {}
    append_decision(
        lab.decisions,
        kind="alert_cleared",
        by="postdoc",
        target="AL-0001",
        reason="fixed",
    )
    lab.sub.step()
    assert lab.sub.state(t) == "approved" and waiting(lab, t) == []


def test_an_alerted_trial_of_a_part_filled_batch_waits_for_pack_first_and_then_for_the_alert(
    tmp_path,
):
    """``alert`` is named only when no earlier hold applies (site rehearsal try 8, 28 Dec 2026, D-245): a scripted step that reads the hold must poll."""
    clock = Clock()
    lab = with_project(tmp_path, lab_changes=PACK, clock=clock)
    lab.commit(**{"other.py": "y = 2\n"})
    alert(lab, {"paths": ["model.py"]})
    [t] = (x["id"] for x in submit(lab, seeds=[0])["trials"])
    lab.sub.step()
    assert (lab.sub.state(t), waiting(lab, t)) == ("pending", ["pack"])
    clock.frozen = submitted(lab, t) + timedelta(minutes=5)
    lab.sub.step()
    assert (lab.sub.state(t), waiting(lab, t)) == (
        "pending",
        ["alert"],
    ) and lab.api.experiments == {}


def test_an_alert_does_not_hold_a_commit_that_changed_the_alerted_file_or_a_file_the_globs_do_not_name(
    tmp_path,
):
    lab = with_project(tmp_path)
    alert(lab, {"paths": ["model.py", "src/*.py"]})
    lab.commit(
        **{"model.py": "x = 2\n"}
    )  # the alerted file differs from main's: this branch has its own version
    [fixed] = (x["id"] for x in submit(lab)["trials"])
    lab.commit(**{"evaluate.py": "score = 2\n"})
    [other] = (
        x["id"] for x in submit(lab, seeds=[1])["trials"]
    )  # model.py is untouched here: held
    lab.sub.step()
    assert (lab.sub.state(fixed), lab.sub.state(other)) == (
        "approved",
        "pending",
    ) and waiting(lab, other) == ["alert"]


def test_an_alert_glob_matches_a_path_below_a_folder_and_not_a_look_alike(tmp_path):
    lab = with_project(tmp_path)
    (lab.root / "project" / "src").mkdir()
    (lab.root / "project" / "src" / "net.py").write_text("n = 1\n")
    (lab.root / "project" / "srcx.py").write_text("n = 1\n")
    git(lab.root / "project", "add", ".")
    git(lab.root / "project", "commit", "-qm", "more")
    lab.main = git(lab.root / "project", "rev-parse", "HEAD")
    alert(lab, {"paths": ["src/*.py"]})
    lab.commit()
    [t] = (x["id"] for x in submit(lab)["trials"])
    lab.sub.step()
    assert waiting(lab, t) == ["alert"]
    append_decision(
        lab.decisions, kind="alert_cleared", by="postdoc", target="AL-0001", reason="ok"
    )
    alert(lab, {"paths": ["srcy/*.py"]}, id_="AL-0002")
    lab.sub.step()
    assert lab.sub.state(t) == "approved"


def test_an_alert_on_data_holds_a_trial_whose_template_uses_that_data(tmp_path):
    changes = {
        "templates": {
            "poisson": {
                **cap_config()["templates"]["poisson"],
                "data": ["/data/set1/train"],
            }
        }
    }
    lab = with_project(tmp_path, lab_changes=changes)
    lab.commit()
    alert(lab, {"data": ["/data/set1"]})
    [t] = (x["id"] for x in submit(lab)["trials"])
    lab.sub.step()
    assert waiting(lab, t) == ["alert"]
    append_decision(
        lab.decisions, kind="alert_cleared", by="postdoc", target="AL-0001", reason="ok"
    )
    alert(lab, {"data": ["/data/set2"]}, id_="AL-0002")
    lab.sub.step()
    assert lab.sub.state(t) == "approved"


def test_an_alert_that_cannot_be_read_holds_every_trial_and_so_does_a_commit_git_cannot_list(
    tmp_path,
):
    lab = with_project(tmp_path)
    lab.commit()
    (lab.notebook / "alerts").mkdir(exist_ok=True)
    (lab.notebook / "alerts" / "AL-0009.md").write_text("---\nnot: [valid\n---\n")
    [t] = (x["id"] for x in submit(lab)["trials"])
    lab.sub.step()
    assert waiting(lab, t) == ["alert"]
    append_decision(
        lab.decisions,
        kind="alert_cleared",
        by="postdoc",
        target="AL-0009",
        reason="seen",
    )
    lab.sub.step()
    assert lab.sub.state(t) == "approved"
    alert(lab, {"paths": ["model.py"]}, id_="AL-0010")
    lab.sub.fetch = lambda agent, approach, bundle: (
        "f" * 40
    )  # a commit the lab's clone does not have
    [u] = (x["id"] for x in submit(lab, seeds=[1])["trials"])
    lab.sub.step()
    assert lab.sub.state(u) == "pending" and waiting(lab, u) == ["alert"]


def test_an_alert_holds_a_lab_launched_run_too_and_waits_for_nothing_else(tmp_path):
    lab = with_project(tmp_path)
    lab.commit()
    alert(lab, {"paths": ["model.py"]})
    [t] = lab.sub.add_batch(
        "full_eval",
        template="poisson",
        overrides={},
        seeds=[0],
        steps=100,
        commit=lab.main,
        branch="main",
    )
    lab.sub.step()
    assert waiting(lab, t) == ["alert"]


def test_an_alert_holds_a_candidates_reserved_batches_too_and_clearing_it_lets_them_go(
    tmp_path,
):
    # Security review: the reserved-slot path of promote built its holds without the alert hold.
    lab = with_project(tmp_path, lab_changes=cap_config(jobs__total_max=None))
    lab.commit()
    alert(lab, {"paths": ["model.py"]})
    lab.sub.reserve("C-P-001-01", jobs=1, walltime_s_=1800)
    [t] = lab.sub.add_batch("full_eval", template="poisson", overrides={}, seeds=[0], steps=100, commit=lab.main, branch="main", reservation="C-P-001-01")  # fmt: skip
    lab.sub.step()
    assert (lab.sub.state(t), waiting(lab, t)) == ("pending", ["alert"])
    assert lab.hidden_api.experiments == {} and events(lab, "trial.reservation_filled") == []  # fmt: skip
    append_decision(lab.decisions, kind="alert_cleared", by="postdoc", target="AL-0001", reason="fixed")  # fmt: skip
    lab.sub.step()
    assert lab.sub.state(t) == "approved" and len(lab.hidden_api.experiments) == 1


def test_a_held_queue_holds_a_candidates_reserved_batches_too_and_lifting_it_lets_them_go(
    tmp_path,
):
    # The merge of the queue hold (control.queue_held) with the reserved-slot path of promote.
    lab = with_project(tmp_path, lab_changes=cap_config(jobs__total_max=None))
    lab.commit()
    pause = lab.private / "state" / "pause.json"
    pause.write_text('{"cause": "command", "since": "2026-12-13T00:00:00Z", "hold_queue": true}')  # fmt: skip
    lab.sub.reserve("C-P-001-01", jobs=1, walltime_s_=1800)
    [t] = lab.sub.add_batch("full_eval", template="poisson", overrides={}, seeds=[0], steps=100, commit=lab.main, branch="main", reservation="C-P-001-01")  # fmt: skip
    lab.sub.step()
    assert (lab.sub.state(t), waiting(lab, t)) == ("pending", ["queue_hold"])
    assert lab.hidden_api.experiments == {}
    pause.unlink()
    lab.sub.step()
    assert lab.sub.state(t) == "approved" and len(lab.hidden_api.experiments) == 1


def test_an_alert_with_one_reserved_batch_in_its_job_and_the_other_sent_back_to_pending_holds_the_second_without_a_crash(
    tmp_path,
):
    # Security review: a batch of the reservation with no pending trial made ts[0] raise IndexError in promote.
    clock = Clock()
    lab = with_project(tmp_path, lab_changes=cap_config(jobs__total_max=None), clock=clock)  # fmt: skip
    lab.commit()
    lab.sub.reserve("C-P-001-01", jobs=2, walltime_s_=1800)
    a, b = (lab.sub.add_batch("full_eval", template="poisson", overrides={}, seeds=[i], steps=100, commit=lab.main, branch="main", reservation="C-P-001-01")[0] for i in (0, 1))  # fmt: skip
    lab.sub.step()
    assert {lab.sub.state(a), lab.sub.state(b)} == {"approved"} and len(lab.hidden_api.experiments) == 2  # fmt: skip
    alert(lab, {"paths": ["model.py"]})
    lab.hidden_api.set(
        "e2", "failed", error=LIMIT
    )  # the second job goes back to pending
    lab.sub.step()
    clock.advance(seconds=30)  # past its back-off
    lab.sub.step()
    # rule 6, last sentence: the accepted job of the pair is cancelled and both wait again, held by the alert
    assert (lab.sub.state(a), lab.sub.state(b), waiting(lab, a), waiting(lab, b)) == ("pending", "pending", ["alert"], ["alert"])  # fmt: skip
    assert lab.hidden_api.cancelled == ["e1"]


# --- candidate slots (item 3, rule 6) -------------------------------------------------------


def candidate_batch(lab, owner, seeds=(0,)):
    return lab.sub.add_batch("full_eval", template="poisson", overrides={}, seeds=list(seeds), steps=100, commit="e" * 40, branch="main", reservation=owner)  # fmt: skip


def test_reserved_slots_count_as_running_jobs_against_every_student_batch(tmp_path):
    lab = make_submission(tmp_path, site_changes=ROOMY)  # total_max is 4
    lab.sub.reserve("C-P-001-01", jobs=3, walltime_s_=1800)
    a, b = (submit(lab, seeds=[i])["trials"][0]["id"] for i in (0, 1))
    lab.sub.step()
    assert (lab.sub.state(a), lab.sub.state(b), waiting(lab, b)) == (
        "approved",
        "pending",
        ["total_jobs"],
    )
    lab.sub.release("C-P-001-01")
    lab.sub.step()
    assert (
        lab.sub.state(b) == "approved"
    )  # a released reservation frees its slots at once
    assert len(events(lab, "trial.reservation_released")) == 1


def test_a_candidates_batches_wait_until_all_are_made_and_then_go_together(tmp_path):
    lab = make_submission(tmp_path, lab_changes=cap_config(jobs__total_max=None))
    lab.sub.reserve("C-P-001-01", jobs=2, walltime_s_=1800)
    [first] = candidate_batch(lab, "C-P-001-01")
    lab.sub.step()
    assert (lab.sub.state(first), waiting(lab, first)) == (
        "pending",
        ["reservation"],
    ) and lab.hidden_api.experiments == {}
    [second] = candidate_batch(lab, "C-P-001-01", seeds=[1])
    lab.sub.step()
    assert {lab.sub.state(first), lab.sub.state(second)} == {"approved"} and len(
        lab.hidden_api.experiments
    ) == 2
    assert len(events(lab, "trial.reservation_filled")) == 1 and [e["subject"] for e in events(lab, "trial.reserved")] == [lab.sub.runs[first].batch, lab.sub.runs[second].batch]  # fmt: skip


@pytest.mark.parametrize("release", [None, 60])
def test_a_filled_reservation_is_held_to_the_verdict_or_to_the_walltime_of_the_jobs_and_a_rerun(
    tmp_path, release
):
    """Spec Sec. 4, rule 6, and the rerun allowance (``RERUNS_PER_ARM``): the slots stay reserved after the jobs end, so a
    rerun of a failed hidden seed reuses its arm's slot and no wait shows that one happened. ``evaluation.verdict_release_minutes``
    null: until the reservation is released (the verdict); set: until the reserved walltime of the job and of its rerun has passed."""
    clock = Clock(
        datetime.now(UTC).replace(microsecond=0) + timedelta(seconds=3)
    )  # whole seconds (the journal keeps them), 3 s ahead so no record made during the test is later than the clock
    lab = make_submission(
        tmp_path,
        lab_changes={**cap_config(students__max_jobs=9, jobs__total_max=1), "evaluation": {"verdict_release_minutes": release}},
        site_changes=ROOMY,
        clock=clock,
    )  # fmt: skip
    lab.sub.reserve("C-P-001-01", jobs=1, walltime_s_=600)
    [h] = candidate_batch(lab, "C-P-001-01")
    lab.sub.step()
    assert lab.sub.state(h) == "approved"
    lab.hidden_api.set("e1", "running", slurm_job_id="7", slurm_state="RUNNING")
    lab.sub.step()
    lab.hidden_api.set(
        "e1",
        "completed",
        slurm_job_id="7",
        slurm_state="COMPLETED",
        slurm_elapsed_s=10,
        slurm_nodes=1,
    )
    lab.sub.step()
    assert lab.sub.experiment[lab.sub.runs[h].batch][
        "ended"
    ]  # the job ended after 10 s
    a = submit(lab)["trials"][0]["id"]
    filled = datetime.fromisoformat(lab.sub.reservations["C-P-001-01"]["filled_at"])
    clock.frozen = filled + timedelta(seconds=1199)
    lab.sub.step()
    assert (lab.sub.state(a), waiting(lab, a)) == (
        "pending",
        ["total_jobs"],
    )  # no student sees how short the hidden job was, or whether a rerun was made
    if release is None:
        clock.frozen = filled + timedelta(
            days=1
        )  # no time limit: only the verdict frees the slot
        lab.sub.step()
        assert lab.sub.state(a) == "pending"
        lab.sub.release("C-P-001-01")
    else:
        clock.frozen = filled + timedelta(
            seconds=1200
        )  # the walltime of the job and of one rerun: the slot is free
    lab.sub.step()
    assert lab.sub.state(a) == "approved"


def test_a_reservation_that_a_crash_cut_off_is_rebuilt_from_the_journal(tmp_path):
    lab = make_submission(tmp_path, lab_changes=cap_config(jobs__total_max=None))
    lab.sub.reserve("C-P-001-01", jobs=2, walltime_s_=900)
    lab.sub.reserve("C-P-001-02", jobs=1, walltime_s_=900)
    [first] = candidate_batch(lab, "C-P-001-01")
    lab.sub.release("C-P-001-02")
    again = lab.reopen()
    assert again.reservations["C-P-001-01"] == {
        "jobs": 2,
        "walltime_s": 900,
        "filled_at": None,
        "released": False,
    }
    assert again.reservations["C-P-001-02"]["released"] and again.reserved_batch == {
        again.runs[first].batch: "C-P-001-01"
    }
    [second] = again.add_batch("full_eval", template="poisson", overrides={}, seeds=[1], steps=100, commit="e" * 40, branch="main", reservation="C-P-001-01")  # fmt: skip
    again.step()
    assert {again.state(first), again.state(second)} == {"approved"}
    last = lab.reopen()
    assert (
        last.reservations["C-P-001-01"]["filled_at"]
        == again.reservations["C-P-001-01"]["filled_at"]
    )


def test_a_reservation_refuses_what_it_has_no_room_for(tmp_path):
    lab = make_submission(tmp_path)
    lab.sub.reserve("C-P-001-01", jobs=1, walltime_s_=600)
    with pytest.raises(ValueError, match="already has a reservation"):
        lab.sub.reserve("C-P-001-01", jobs=1, walltime_s_=600)
    with pytest.raises(ValueError, match="not a number of jobs"):
        lab.sub.reserve("C-P-001-02", jobs=0, walltime_s_=600)
    with pytest.raises(ValueError, match="no room"):
        candidate_batch(lab, "C-P-001-09")  # unknown
    candidate_batch(lab, "C-P-001-01")
    with pytest.raises(ValueError, match="no room"):
        candidate_batch(lab, "C-P-001-01", seeds=[7])  # its one job is made
    assert len(lab.sub.runs) == 1  # a refused call made nothing


def test_a_reserved_job_takes_more_trials_than_gpus_and_runs_them_in_turns(tmp_path):
    """A candidate's arm (cases x seeds trials) is one job: five trials on four GPUs are two turns, never two batches."""
    lab = make_submission(tmp_path)
    lab.sub.reserve("C-P-001-01", jobs=1, walltime_s_=600)
    trials = candidate_batch(lab, "C-P-001-01", seeds=range(5))
    assert len(trials) == 5 and len({batch_of(lab, t) for t in trials}) == 1  # fmt: skip
    with pytest.raises(ValueError, match="no room"):
        candidate_batch(lab, "C-P-001-01")  # a second batch needs a second job


def test_a_released_reservation_takes_no_more_batches(tmp_path):
    lab = make_submission(tmp_path)
    lab.sub.reserve("C-P-001-01", jobs=1, walltime_s_=600)
    lab.sub.release("C-P-001-01")
    lab.sub.release("C-P-001-01")  # twice: one event
    assert len(events(lab, "trial.reservation_released")) == 1
    with pytest.raises(ValueError, match="no room"):
        candidate_batch(lab, "C-P-001-01")


def test_a_released_reservation_is_reserved_again_only_if_none_of_its_batches_is_in_a_job(
    tmp_path,
):
    lab = make_submission(tmp_path)
    lab.sub.reserve("C-P-001-01", jobs=1, walltime_s_=600)
    with pytest.raises(ValueError, match="already has a reservation"):
        lab.sub.reserve("C-P-001-01", jobs=1, walltime_s_=600)  # still held
    [first] = candidate_batch(lab, "C-P-001-01")
    lab.sub.move(
        [first], "approved"
    )  # release cancels a batch that is still pending (nothing has started); this one is in its job
    lab.sub.release("C-P-001-01")
    with pytest.raises(ValueError, match="already has a reservation"):
        lab.sub.reserve(
            "C-P-001-01", jobs=1, walltime_s_=600
        )  # its batch is not cancelled
    lab.sub.move([first], "cancelled")
    lab.sub.reserve("C-P-001-01", jobs=1, walltime_s_=600)
    assert not lab.sub.reservations["C-P-001-01"]["released"] and lab.sub.reserved_batch == {}  # fmt: skip
    [second] = candidate_batch(
        lab, "C-P-001-01"
    )  # the old, cancelled batch does not count against its one job
    assert lab.sub.reserved_batch == {lab.sub.runs[second].batch: "C-P-001-01"}
    again = lab.reopen()
    assert not again.reservations["C-P-001-01"]["released"] and again.reserved_batch == lab.sub.reserved_batch  # fmt: skip


def test_a_reserved_slot_is_counted_with_the_qos_of_its_walltime(tmp_path):
    # A reserved job of at most 30 minutes holds a slot of the short QOS (max_running 2 in the test site); a longer one holds none.
    lab = make_submission(
        tmp_path, lab_changes=cap_config(students__max_jobs=9, jobs__total_max=None)
    )
    lab.sub.reserve("C-P-001-01", jobs=2, walltime_s_=1800)
    a = submit(lab, seeds=[0])["trials"][0]["id"]
    lab.sub.step()
    assert (lab.sub.state(a), waiting(lab, a)) == ("pending", ["qos_limit"])
    lab.sub.release("C-P-001-01")
    lab.sub.reserve("C-P-001-02", jobs=2, walltime_s_=1801)
    lab.sub.step()
    assert lab.sub.state(a) == "approved"


@pytest.mark.parametrize("crash_in", ["first_event", "tag"])
def test_a_candidate_batch_cut_off_by_a_crash_leaves_no_tag_and_its_room_is_given_back(
    tmp_path, monkeypatch, crash_in
):
    lab = make_submission(tmp_path, lab_changes=cap_config(jobs__total_max=None))
    lab.sub.reserve("C-P-001-01", jobs=1, walltime_s_=900)
    if crash_in == "first_event":

        def crash(self, trials, state, **data):
            raise RuntimeError(
                "serve was killed here"
            )  # after run.json and the tag, before the first state event

        monkeypatch.setattr(type(lab.sub), "move", crash)
    else:
        import autoresearch.submission as module

        def crash_emit(events, name, *args, **kwargs):
            if name == "trial.reserved":
                raise RuntimeError(
                    "serve was killed here"
                )  # after run.json, before the tag
            return None

        monkeypatch.setattr(module, "emit", crash_emit)
    with pytest.raises(RuntimeError, match="killed here"):
        candidate_batch(lab, "C-P-001-01")
    monkeypatch.undo()
    again = lab.reopen()
    assert again.reserved_batch == {} and {again.state(t) for t in again.runs} == {
        "cancelled"
    }  # an orphan run of the lab is cancelled
    [made] = again.add_batch("full_eval", template="poisson", overrides={}, seeds=[1], steps=100, commit="e" * 40, branch="main", reservation="C-P-001-01")  # fmt: skip
    again.step()
    assert again.state(made) == "approved" and list(again.reserved_batch.values()) == [
        "C-P-001-01"
    ]


def test_a_release_cancels_the_pending_runs_of_its_batches_and_only_those(tmp_path):
    lab = make_submission(tmp_path)
    lab.sub.reserve("C-P-001-01", jobs=1, walltime_s_=600)
    [held] = candidate_batch(lab, "C-P-001-01")
    [other] = lab.sub.add_batch("agent", template="poisson", overrides={}, seeds=[0], steps=10, commit="a" * 40, branch="b", problem="P-001", approach="A-001", student="student1-g1")  # fmt: skip
    lab.sub.release("C-P-001-01")
    assert (lab.sub.state(held), lab.sub.state(other)) == ("cancelled", "pending")
    lab.sub.reserve(
        "C-P-001-01", jobs=1, walltime_s_=600
    )  # nothing of it is in a job: reserved again
