"""The pieces ``serve`` wires together: the tool handler over a real ``Submission``, the step loop, and the provenance of run records."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import subprocess
import time

import autoresearch.lab_manager as lab_manager
import httpx
import pytest
import yaml
from autoresearch.lab_manager import _lab_tools, run_steps, start
from autoresearch.submission import Settings, SubmitTrial, hash_data, provenance

from helpers import (
    GIT_IDENTITY,
    SUBMISSION_LAB,
    SUBMISSION_SITE,
    make_agent,
    make_lab,
    make_submission,
    pin_project,
    run_serve,
    serving,
    stop_serve,
    wait_for,
)

STUDENT = make_agent("student1-g1")


class Sessions:
    def __init__(self):
        self.tools_listed = set()  # filled by the tools list (D-112)

    def catch_up_text(self, agent_id):
        return f"hello {agent_id}"


def handler(lab, phase=1):
    return _lab_tools(Sessions(), lab.sub, asyncio.Lock(), phase).handler


def test_the_handler_offers_a_student_the_submission_tools_a_postdoc_not_and_keeps_the_resume_hook(
    tmp_path,
):
    lab = make_submission(tmp_path)
    call = handler(lab)
    _, body = asyncio.run(call(STUDENT, "GET", "/lab/v1/tools", None))
    assert {"submit_trial", "cancel_trial"} <= {t["name"] for t in body["tools"]}
    postdoc = asyncio.run(
        call(make_agent("postdoc", "postdoc"), "GET", "/lab/v1/tools", None)
    )[1]["tools"]
    assert not {"submit_trial", "cancel_trial"} & {t["name"] for t in postdoc}
    assert asyncio.run(call(STUDENT, "GET", "/lab/v1/hooks/session_start", None)) == (
        200,
        {"text": "hello student1-g1"},
    )


def test_a_student_submits_and_cancels_through_the_handler_and_a_refusal_is_a_result(
    tmp_path,
):
    lab = make_submission(tmp_path)
    call = handler(lab)
    _, ok = asyncio.run(
        call(
            STUDENT,
            "POST",
            "/lab/v1/tools/submit_trial",
            {"template": "poisson", "seeds": [0], "approach": "A-001"},
        )
    )
    assert (
        ok["ok"] is True
        and ok["trials"][0]["state"] == "approved"
        and ok["reserved_node_hours"] == 0.121
    )
    _, refused = asyncio.run(
        call(
            STUDENT,
            "POST",
            "/lab/v1/tools/submit_trial",
            {
                "template": "poisson",
                "seeds": [0],
                "approach": "A-001",
                "overrides": ["seed=1"],
            },
        )
    )
    assert refused["ok"] is False and refused["code"] == "invalid"
    _, cancelled = asyncio.run(
        call(
            STUDENT,
            "POST",
            "/lab/v1/tools/cancel_trial",
            {"trial": ok["trials"][0]["id"]},
        )
    )
    assert cancelled == {
        "ok": True,
        "trial": ok["trials"][0]["id"],
        "state": "cancelled",
        "applied": True,
    }
    other = asyncio.run(
        call(
            make_agent("student2-g1"),
            "POST",
            "/lab/v1/tools/cancel_trial",
            {"trial": ok["trials"][0]["id"]},
        )
    )[1]
    assert other["code"] == "not_found"


def test_a_lab_without_templates_offers_no_submission_tools():
    call = _lab_tools(Sessions(), None, asyncio.Lock(), 1).handler
    assert asyncio.run(call(STUDENT, "GET", "/lab/v1/tools", None))[1]["tools"] == []


def test_the_step_loop_runs_until_told_to_stop_and_survives_a_failing_step(
    tmp_path, monkeypatch, caplog
):
    monkeypatch.setattr(lab_manager, "STEP_PERIOD_S", 0.05)
    lab = make_submission(tmp_path)
    real_step, calls = lab.sub.step, []

    def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("a bad pass")
        real_step()

    monkeypatch.setattr(lab.sub, "step", flaky)
    lab.sub.submit_trial(
        lab.agent, SubmitTrial(template="poisson", seeds=[0], approach="A-001")
    )

    async def run():
        stop, lock = asyncio.Event(), asyncio.Lock()
        task = asyncio.create_task(run_steps(lab.sub.step, lock, stop))
        deadline = time.monotonic() + 30
        while not lab.api.experiments and time.monotonic() < deadline:
            await asyncio.sleep(0.05)
        stop.set()
        await asyncio.wait_for(task, 30)

    with caplog.at_level(logging.ERROR):
        asyncio.run(run())
    assert len(calls) >= 2 and list(lab.api.experiments) == ["e1"]
    assert "a submission step failed" in caplog.text


def git(repo, *args):
    done = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, **GIT_IDENTITY},
    )
    return done.stdout.strip()


def test_provenance_names_the_heads_of_both_repositories_the_evaluator_and_the_hashes_of_public_data(
    tmp_path,
):
    """``private_commit`` is the last commit that touched ``evaluator/`` or ``hidden/<case_set>/``, not the head: a commit elsewhere keeps it, one in either moves it (D-185)."""
    private, sites, data = tmp_path / "private", tmp_path / "sites", tmp_path / "data"
    for repo in (private, sites):
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        (repo / "f").write_text(repo.name)
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "x")
    (private / "evaluator").mkdir()
    (private / "evaluator" / "full_eval.py").write_text("v1\n")
    git(private, "add", ".")
    git(private, "commit", "-qm", "evaluator")
    evaluator_commit = git(private, "rev-parse", "HEAD")
    (private / "methods").mkdir()
    (private / "methods" / "planted.yaml").write_text("{}\n")
    git(private, "add", ".")
    git(private, "commit", "-qm", "a planter file")

    def version():
        return provenance(Settings.model_validate(SUBMISSION_LAB), private, sites / "test.yaml")["evaluator"]["private_commit"]  # fmt: skip

    assert version() == evaluator_commit  # a planter file does not move it
    (private / "hidden" / "sel-v1" / "refs").mkdir(parents=True)
    (private / "hidden" / "sel-v1" / "refs" / "r.npy").write_bytes(b"r")
    git(private, "add", ".")
    git(private, "commit", "-qm", "references")
    evaluator_commit = git(private, "rev-parse", "HEAD")
    assert version() == evaluator_commit  # the case set's references do
    (private / "planter").mkdir()
    (private / "planter" / "p.txt").write_text("p")
    git(private, "add", ".")
    git(private, "commit", "-qm", "another planter file")
    assert version() == evaluator_commit
    (data / "sub").mkdir(parents=True)
    (data / "a.npy").write_bytes(b"aaa")
    (data / "sub" / "b.npy").write_bytes(b"bbb")
    changes = {
        "templates": {
            "poisson": {**SUBMISSION_LAB["templates"]["poisson"], "data": [str(data)]}
        }
    }
    lab = Settings.model_validate({**SUBMISSION_LAB, **changes})
    found = provenance(lab, private, sites / "test.yaml")
    assert found["config_commits"] == {
        "lab_yaml": git(private, "rev-parse", "HEAD"),
        "site_file": git(sites, "rev-parse", "HEAD"),
    }
    assert found["evaluator"] == {
        "working_commit": "a" * 40,
        "private_commit": evaluator_commit,
        "case_set": "sel-v1",
    }
    assert evaluator_commit != git(private, "rev-parse", "HEAD")
    (private / "evaluator" / "full_eval.py").write_text("v2\n")
    git(private, "commit", "-qam", "evaluator again")
    moved = provenance(lab, private, sites / "test.yaml")["evaluator"]["private_commit"]
    assert moved == git(private, "rev-parse", "HEAD") != evaluator_commit
    assert found["data_sha256"] == {
        str(data / "a.npy"): hashlib.sha256(b"aaa").hexdigest(),
        str(data / "sub" / "b.npy"): hashlib.sha256(b"bbb").hexdigest(),
    }
    assert hash_data([data / "a.npy"]) == {
        str(data / "a.npy"): hashlib.sha256(b"aaa").hexdigest()
    }


def test_provenance_refuses_a_private_repository_without_an_evaluator_commit_from_phase_2(
    tmp_path,
):
    """The hidden kinds are scored with the private ``evaluator/``: from phase 2 no commit of it is an error, at phase 1 it is ``None`` (D-185)."""
    private, sites = tmp_path / "private", tmp_path / "sites"
    for repo in (private, sites):
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        (repo / "f").write_text(repo.name)
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "x")
    phase1 = Settings.model_validate(SUBMISSION_LAB)
    phase2 = Settings.model_validate({**SUBMISSION_LAB, "lab": {**SUBMISSION_LAB["lab"], "phase": 2}})  # fmt: skip
    assert provenance(phase1, private, sites / "test.yaml")["evaluator"]["private_commit"] is None  # fmt: skip
    with pytest.raises(ValueError, match=r"private repository .*evaluator/ folder"):
        provenance(phase2, private, sites / "test.yaml")
    (private / "evaluator").mkdir()
    (private / "evaluator" / "full_eval.py").write_text("v1\n")
    git(private, "add", ".")
    git(private, "commit", "-qm", "evaluator")
    assert provenance(phase2, private, sites / "test.yaml")["evaluator"][
        "private_commit"
    ]
    elsewhere = {
        "project": {
            **SUBMISSION_LAB["project"],
            "private_evaluator": "methods/full_eval.py",
        }
    }
    with pytest.raises(
        ValueError, match="not below evaluator/"
    ):  # only that folder is laid into a scoring
        provenance(
            Settings.model_validate({**phase2.model_dump(), **elsewhere}),
            private,
            sites / "test.yaml",
        )


def test_serve_with_templates_offers_the_tools_and_writes_the_lab_files(lab):
    """The whole cold start with a lab.yaml that has ``templates``: configuration, git heads, servers, ``Submission.load``, proxy route."""
    make_lab(lab, "student1-g1")
    config = yaml.safe_load((lab.private / "lab.yaml").read_text())
    site_file = lab.private.parent / "sites" / "test.yaml"
    site = yaml.safe_load(site_file.read_text())
    config.update(
        {k: v for k, v in SUBMISSION_LAB.items() if k not in ("lab", "communication")}
    )
    # A partial ``communication`` replaces the default entirely (lab_manager.LabConfig), so the proxy's key is given too.
    config["communication"] = {
        "message_max_chars": 4000,
        **SUBMISSION_LAB["communication"],
    }
    config["lab"]["phase"] = 1
    (lab.private / "lab.yaml").write_text(yaml.safe_dump(config))
    pin_project(lab)
    site_file.write_text(
        yaml.safe_dump(
            {
                **SUBMISSION_SITE,
                "containers": {**SUBMISSION_SITE["containers"], **site["containers"]},
            }
        )
    )
    for folder in (lab.private, site_file.parent):
        subprocess.run(["git", "init", "-q", "-b", "main", str(folder)], check=True)
        git(folder, "add", ".")
        git(folder, "commit", "-qm", "x")
    lab.sockets = start(lab.private, base=lab.holder)
    wait_for(
        lambda: serving(lab.sockets / "agents" / "student1-g1" / "proxy.sock"),
        "the proxy",
    )
    token = (lab.state / "agents" / "student1-g1" / "proxy_token").read_text().strip()
    with httpx.Client(
        transport=httpx.HTTPTransport(
            uds=str(lab.sockets / "agents" / "student1-g1" / "proxy.sock")
        ),
        base_url="http://proxy",
        auth=("student1-g1", token),
    ) as client:
        reply = client.get("/lab/v1/tools")
        assert reply.status_code == 200
        assert {"submit_trial", "cancel_trial", "lab_state", "write_approach_note"} <= {
            t["name"] for t in reply.json()["tools"]
        }
    for folder, server in (("project", "visible"), ("project-hidden", "hidden")):
        assert (
            lab.scratch / folder / ".the_lab" / "instance.id"
        ).read_text() == f"test-lab--{server}\n"
        assert (lab.scratch / folder / ".the_lab" / "preamble.sh").is_file()
    for server in (
        "thelab",
        "thelab-hidden",
    ):  # the site's resource was defined on both (fake server's request log)
        log = (lab.scratch / "servers" / server / "requests.jsonl").read_text()
        assert '"PUT", "path": "/api/v1/resources/test"' in log
    stop_serve(lab)


def test_serve_logs_an_error_when_lab_yaml_has_no_templates_and_still_starts_without_trial_tools(
    lab,
):
    """Item 19: a lab.yaml without ``templates`` runs no trials; ``serve`` says so in its log, not only by offering no tools."""
    make_lab(lab, "student1-g1")
    process = run_serve(lab)
    try:
        wait_for(
            lambda: serving(lab.sockets / "agents" / "student1-g1" / "proxy.sock"),
            "the proxy",
        )
        assert "has no `templates`" in (lab.root / "driver.err").read_text()
    finally:
        stop_serve(lab)
        process.wait(30)
