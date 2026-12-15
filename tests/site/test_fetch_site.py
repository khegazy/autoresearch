"""Gate 3 with the real fetch container on a Perlmutter login node (marker ``site``; no Slurm job).

Runs ``git_fetch.fetch_commit`` with podman-hpc and the agent image of the sessions site test
(``localhost/autoresearch-agent:site-test``, built by ``tests/site/test_agent_image.py``): the
bundle is made in the walled container and the rest runs on the host.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from autoresearch.agent import AGENT_UID, CONTAINER_LIMITS, podman_env
from autoresearch.git_fetch import FetchRefused, bundle_branch, fetch_commit

from test_fetch_commit import Fixture, refs

IMAGE = "localhost/autoresearch-agent:site-test"
PODMAN = Path(os.environ.get("AUTORESEARCH_SCRATCH", "/nonexistent")) / "podman"
pytestmark = [
    pytest.mark.site,
    pytest.mark.selfcheck,
    pytest.mark.skipif(shutil.which("podman-hpc") is None, reason="needs podman-hpc"),
]


@pytest.fixture
def fx(tmp_path):
    exists = subprocess.run(
        ["podman-hpc", "image", "exists", IMAGE], env=podman_env(PODMAN), check=False
    )
    if exists.returncode != 0:
        pytest.skip(
            f"needs the image {IMAGE} (run tests/site/test_agent_image.py first)"
        )
    return Fixture(tmp_path)


def fetch(fx):
    made = bundle_branch(
        fetch_root=fx.fetch_root, clone=fx.clone, agent_id="student1-g1", branch="idea/1", podman="podman-hpc",
        podman_env=podman_env(PODMAN), image=IMAGE, flags=["--network=none"],
        container_args=(*CONTAINER_LIMITS, f"--userns=keep-id:uid={AGENT_UID},gid={AGENT_UID}"), name="site-fetch-student1-g1",
    )  # fmt: skip
    return fetch_commit(
        lab_repo=fx.lab, mirror=fx.mirror, hidden=fx.hidden, fetch_root=fx.fetch_root, agent_id="student1-g1",
        branch="idea/1", protected=["evaluate.py"], main_branch="main", bundle=made,
    )  # fmt: skip


def test_the_walled_container_makes_the_bundle_and_the_host_publishes_exact_refs(fx):
    commit = fx.commit(model="x = 2\n")
    assert fetch(fx) == commit
    assert f"refs/heads/idea/1 {commit}" in refs(
        fx.mirror
    ) and "refs/lab/incoming" not in refs(fx.mirror)
    assert f"refs/lab/incoming/student1-g1 {commit}" in refs(fx.hidden)


def test_a_missing_branch_and_a_the_lab_entry_are_refused_by_the_real_path_too(fx):
    fx.commit(**{".the_lab__x": "x\n"})
    with pytest.raises(FetchRefused) as caught:
        fetch(fx)
    assert caught.value.attack is True and "refs/heads/idea/1" not in refs(fx.mirror)
    subprocess.run(["git", "-C", fx.clone, "branch", "-m", "idea/other"], check=True)
    with pytest.raises(FetchRefused, match="could not bundle"):
        fetch(fx)
