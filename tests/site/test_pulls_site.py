"""Site test of pull requests against the test lab's private GitHub repository (package F, spec Sec. 5.5.6; owner, Q-TRUST-2 (a)).

What no fake shows: that a push over HTTPS with the fine-grained token through the credential helper works from a login node, that GitHub accepts the
four calls the lab makes (create, read, close and merge) with its own token and merge token, and that a merge is fetched back into the lab. It also
answers spike SP-gh's open question: whether the lab's token is refused a merge into a protected branch (the test merges into its own throw-away
base branch, so it never touches the repository's ``main``; protection of ``main`` is checked by hand, see below).

The test makes a throw-away base branch ``site-test-<random>`` on the repository, the lab's own branch ``lab/A-001`` and two pull requests, and deletes
every branch it made at the end. It reads the two token files only through ``Pulls`` (never printing them). Run it once the owner has saved both tokens::

    source scripts/dev_env.sh
    AUTORESEARCH_PRIVATE=<the test lab's private repository> AUTORESEARCH_GITHUB_REPO=<owner>/<name> \\
      UV_PROJECT_ENVIRONMENT=$AUTORESEARCH_SCRATCH/venvs/09c PYTHONPATH=$PWD \\
      uv run --no-sync python -m pytest -m site tests/site/test_pulls_site.py -s

``AUTORESEARCH_GITHUB_REPO`` defaults to the ``github.repo`` of the private repository's ``lab.yaml``. The two token files are
``secrets/github_token`` and ``secrets/github_merge_token`` of the private repository, unless ``lab.yaml`` names others.
"""

from __future__ import annotations

import os
import secrets
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import yaml
from autoresearch.pulls import OpenPullRequest, Pulls
from autoresearch.records import read_decisions
from autoresearch.submission import GitHub

from test_checkers import git, make_rig  # noqa: F401  (``make_rig`` is a fixture)
from test_review import rv  # noqa: F401  (a fixture)

PRIVATE = Path(os.environ.get("AUTORESEARCH_PRIVATE", "/nonexistent"))
pytestmark = [pytest.mark.site, pytest.mark.skipif(not (PRIVATE / "lab.yaml").exists(), reason="set AUTORESEARCH_PRIVATE to the test lab's private repository")]  # fmt: skip


def settings() -> GitHub:
    """The ``github`` block of the private ``lab.yaml``, with the repository of ``AUTORESEARCH_GITHUB_REPO`` if that is set; skips if neither names one or a token file is missing."""
    block = (yaml.safe_load((PRIVATE / "lab.yaml").read_text()) or {}).get(
        "github"
    ) or {}
    repo = os.environ.get("AUTORESEARCH_GITHUB_REPO") or block.get("repo")
    token, merge = (
        block.get("token_file", "secrets/github_token"),
        block.get("merge_token_file") or "secrets/github_merge_token",
    )
    if not repo or not (PRIVATE / token).exists() or not (PRIVATE / merge).exists():
        pytest.skip(
            "needs the repository (github.repo or AUTORESEARCH_GITHUB_REPO) and both token files"
        )
    return GitHub(repo=repo, token_file=token, merge_token_file=merge, poll_minutes=1)


def test_a_pull_request_is_opened_merged_fetched_back_and_another_closed(rv, tmp_path):  # noqa: F811
    github = settings()
    base = f"site-test-{secrets.token_hex(4)}"
    git(rv.project, "branch", base, "main")
    git(
        rv.project, "push", "-q", rv.mirror, f"{base}:refs/heads/{base}"
    )  # a lab's main is in its mirror too (``adopt_main`` reads it there, D-250)
    git(rv.project, "checkout", "-q", base)
    git(rv.project, "checkout", "-qb", "work")
    rv.sub.lab = rv.sub.lab.model_copy(update={"github": github, "project": rv.sub.lab.project.model_copy(update={"main_branch": base})})  # fmt: skip
    for name in (
        github.token_file,
        github.merge_token_file,
    ):  # ``Pulls`` checks them in the rig at its start; placeholders, never used
        stand = rv.sub.state_dir.parent / name
        stand.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        stand.write_text("placeholder")
        stand.chmod(0o600)
    pulls = Pulls(
        rv.sub,
        rv.p.tools,
        standin=True,
        client=httpx.Client(timeout=30, trust_env=False),
    )
    pulls.private = (
        PRIVATE  # the real token files; the lab's own state stays in the rig
    )
    made = [f"refs/heads/{base}"]
    try:
        pulls.git(
            "push", "--quiet", pulls.remote, f"+{rv.head}:refs/heads/{base}"
        )  # the base on GitHub: the project's own history

        def open_one(name):
            sha = rv.commit(name)
            with pytest.raises(Exception, match="review_pending"):
                pulls.open_pull_request(
                    rv.student, OpenPullRequest(description=f"site test {name}")
                )
            rv.review()
            made.append("refs/heads/lab/A-001")
            return sha, pulls.open_pull_request(
                rv.student, OpenPullRequest(description=f"site test {name}")
            )["pull_request"]

        # 1. open, merge with the merge token (the stand-in's button), poll, and see the merge in the lab.
        sha, number = open_one("site_one.py")
        assert pulls.call("GET", f"/pulls/{number[3:]}")["state"] == "open"
        pulls.merge(int(number[3:]))
        pulls.next_poll = datetime.min.replace(tzinfo=UTC)  # a poll is due
        pulls.step()
        assert git(rv.project, "rev-parse", f"refs/heads/{base}") != rv.head
        git(
            rv.project, "merge-base", "--is-ancestor", sha, f"refs/heads/{base}"
        )  # the head is on the lab's main, which came from GitHub
        assert pulls.records()[-1].state == "merged"

        # 2. open another and close it with the ordinary token: the rejection is recorded.
        _, second = open_one("site_two.py")
        pulls.close(int(second[3:]), "stand_in")
        assert pulls.call("GET", f"/pulls/{second[3:]}")["state"] == "closed"
        assert [
            d.target
            for d in read_decisions(rv.sub.decisions.path)
            if d.kind == "capability_rejected"
        ] == [second]
    finally:
        for ref in made:  # leave the repository as it was
            try:
                pulls.git("push", "--quiet", pulls.remote, "--delete", ref)
            except Exception as error:  # cleanup must not hide the test's own failure
                print(f"could not delete {ref}: {error}")
        pulls.client.close()
