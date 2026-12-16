"""Site test of the W&B upload (D-072): one tiny run goes to a real, throwaway W&B project, and the public API reads it back.

It needs a W&B account, a project made for this test and a key that can write to it, which the owner supplies; the test is skipped unless
``AUTORESEARCH_WANDB_KEY_FILE`` names that key file (mode 600). Nothing here is run by the agents that build the lab. Run, from the
repository root::

    source scripts/dev_env.sh
    AUTORESEARCH_WANDB_KEY_FILE=<key file> AUTORESEARCH_WANDB_ENTITY=<entity> AUTORESEARCH_WANDB_PROJECT=<throwaway project> \\
        uv run pytest -m site tests/site/test_wandb_site.py -s

The run is made by the lab's own :meth:`autoresearch.submission.Submission.upload` with the real child (no fake, no offline mode). It
settles what the unit tests cannot: that the key works, that the run id (the lab's instance name and the trial id) is accepted, what the library reports as the run's address, and
what W&B holds afterwards. The run is left in the project (a deleted run's id cannot be used again); a second run of the test resumes it.
"""

from __future__ import annotations

import os
import shutil
from datetime import UTC, datetime

import pytest

from helpers import Clock, make_phase1, plant_run, wait_for

KEY_FILE = os.environ.get("AUTORESEARCH_WANDB_KEY_FILE")
pytestmark = [
    pytest.mark.site,
    pytest.mark.skipif(
        not KEY_FILE, reason="AUTORESEARCH_WANDB_KEY_FILE names no key file"
    ),
]


def test_one_tiny_run_is_uploaded_and_w_and_b_holds_its_curve_scores_and_settings_and_no_machine_name(
    tmp_path,
):
    import wandb  # here, not at the top: the library's import warnings must not stop the collection of the other tests

    entity, project = (
        os.environ["AUTORESEARCH_WANDB_ENTITY"],
        os.environ["AUTORESEARCH_WANDB_PROJECT"],
    )
    secrets = tmp_path / "private" / "secrets"
    secrets.mkdir(parents=True)
    shutil.copyfile(KEY_FILE, secrets / "wandb_key")
    (secrets / "wandb_key").chmod(0o600)
    key = (secrets / "wandb_key").read_text().strip()
    clock = Clock(datetime(2026, 12, 16, 10, 30, tzinfo=UTC))
    lab = make_phase1(tmp_path, clock=clock, lab_changes={"wandb": {"entity": entity, "project": project, "key_file": "secrets/wandb_key"}})  # fmt: skip
    trial = plant_run(
        lab,
        "agent",
        0,
        approach="A-001",
        student="student1-g1",
        cases={"c1": {"rel_l2": 0.1}, "c2": {"rel_l2": 0.3}},
    )
    lab.sub.upload()
    clock.advance(minutes=30)  # the next fixed time
    lab.sub.upload()
    wait_for(
        lambda: (lab.sub.upload(), lab.sub.uploader is None)[1],
        "the upload to end",
        timeout=300,
    )
    assert lab.sub.uploaded == {trial}, "the upload failed: see the log of this test"

    run_id = lab.sub.lab.wandb_run(trial)  # ``<lab instance>--<trial id>`` (Q-UI-19)
    run = wandb.Api(api_key=key).run(
        f"{entity}/{project}/{run_id}"
    )  # the public API, with the id the lab chose
    assert run.id == run_id and run.name == trial
    assert (
        run.config["template"] == "poisson"
        and run.config["approach"] == "A-001"
        and run.config["seed"] == 0
    )
    assert run.summary["scores"]["cases"]["c1"]["rel_l2"] == pytest.approx(
        0.1
    ) and run.summary["charge_node_hours"] == pytest.approx(0.05)
    rows = run.history(samples=100, pandas=False)
    assert {r["_step"] for r in rows} == {i * 10 for i in range(20)} and rows[-1][
        "train_log/loss"
    ] == pytest.approx(1 / 20, rel=1e-5)
    print(
        f"the library reports the run at {run.url}; the lab's console links {lab.sub.lab.wandb.url(run_id)}"
    )  # the two hosts may differ, the path must not
    assert run.url.endswith(f"/{entity}/{project}/runs/{run_id}")
    assert not run.metadata  # no system metadata was sent (x_disable_meta)
