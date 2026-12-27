"""Adversarial probes of D-214 (whole-job per_batch)."""

import pytest
from autoresearch.records import append_decision

from helpers import make_submission, submit
from test_submission import tight
from test_submission_holds import SHARED


def lab_with(tmp_path, site, per_batch):
    changes = tight(approval__per_batch=per_batch, approval__per_trial=50.0)
    changes["packing"] = {**changes.get("packing", {}), "wait_minutes": 10}
    lab = make_submission(tmp_path, approach={"trial_steps": 4000}, site_changes=site, lab_changes=changes)  # fmt: skip
    append_decision(lab.decisions, kind="budget_allocation", by="postdoc", target="student1-g1", value={"problem": "P-001", "node_hours_milli": 90000, "trials": 50})  # fmt: skip
    return lab


@pytest.mark.parametrize("site", [SHARED, None], ids=["shared", "full"])
def test_whole_equals_job_milli_of_the_joined_job_for_1_to_5_trials(tmp_path, site):
    lab = lab_with(tmp_path, site or {}, 100.0)
    sub = lab.sub
    tpl = sub.lab.templates["poisson"]
    for seed in range(5):
        commit = None
        key_commit = sub.runs[next(iter(sub.runs))].commit if sub.runs else None
        if key_commit:
            commit = key_commit
        if commit:
            _, whole = sub.quote(tpl, 4000, [seed], ("agent", "student1-g1", commit, "poisson", 4000), True, observed_s=sub.observed_s(commit, "poisson", 4000), whole=True)  # fmt: skip
        out = submit(lab, seeds=[seed])
        [t] = out["trials"]
        batch = [x for x, r in sub.runs.items() if r.batch == t["batch"]]
        real = sub.job_milli(sub.walltime(batch), len(sub.in_job(batch)))
        prior = (
            sub.job_milli(sub.walltime(batch[:-1]), len(batch) - 1)
            if len(batch) > 1
            else 0
        )
        assert (
            round(out["reserved_node_hours"] * 1000) == real - prior
        )  # gate 7 still charges the growth
        if commit:  # the joined job's whole price, or a job of its own when joining would cost more (a shared job grown to a full node)
            assert whole == real or (len(batch) == 1 and real < whole), (
                seed,
                whole,
                real,
            )


@pytest.mark.parametrize("site", [SHARED, None], ids=["shared", "full"])
def test_no_job_ends_above_per_batch_without_approval(tmp_path, site):
    """Repeated one- and two-seed calls: every job without an approval is at most per_batch."""
    limit = 2.0 if site is None else 1.0
    lab = lab_with(tmp_path, site or {}, limit)
    sub = lab.sub
    for seeds in [[0], [1, 2], [3], [4, 5], [6], [7]]:
        submit(lab, seeds=seeds)
    for batch, trials in sub.batches().items():
        live = sub.in_job(trials)
        milli = sub.job_milli(sub.walltime(trials), len(live))
        held = any("approval" in sub.last[t]["waiting_for"] for t in live)
        print(batch, len(live), milli, held)
        assert held or milli <= limit * 1000, (batch, milli)
