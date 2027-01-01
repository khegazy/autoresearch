"""What ``serve`` wires beside the agents (Track C1): the pinger, the digest, the cold-start events, the cast, the lab's folders, the configuration check, the reload of the test settings and the stand-in's container.

The cold starts run ``serve`` for real as a process (fake tmux, podman-hpc, claude and the_lab.api of
``tests/fakes``), with a fake Slack on loopback, a fake ``sendmail`` and no network.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path

import autoresearch.digest as digest_module
import autoresearch.lab_manager as lab_manager
import pytest
import yaml
from autoresearch.agent import STANDIN_STOP_HOOK
from autoresearch.digest import DigestConfig, run_digests
from autoresearch.durable import read_jsonl
from autoresearch.lab_manager import (
    check_config_repos,
    choose_sockets,
    reload_config,
    start,
)
from autoresearch.pings import emit
from autoresearch.records import Digest, list_records
from autoresearch.sessions import AgentsConfig, ModelEffort

from helpers import (
    GIT_IDENTITY,
    ROLES,
    SUBMISSION_LAB,
    SUBMISSION_SITE,
    commit_config,
    make_agent,
    make_control,
    make_lab,
    make_phase1,
    records,
    running_ok,
    stop_serve,
    wait_for,
)
from test_pings import FAKE_SENDMAIL, FakeSlack
from test_trial_tools import nominate, release, submit

# ---------------------------------------------------------------------------- helpers


def edit(path: Path, change) -> None:
    data = yaml.safe_load(path.read_text())
    change(data)
    path.write_text(yaml.safe_dump(data))


def site_file(lab) -> Path:
    return lab.private.parent / "sites" / "test.yaml"


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True, env={**os.environ, **GIT_IDENTITY})  # fmt: skip
    return done.stdout.strip()


def events(lab) -> list[tuple[str, str]]:
    return [(e["event"], e["subject"]) for e in read_jsonl(lab.state / "events.jsonl")]


def an_empty_lab(lab, tmp_path: Path, **sections) -> Path:
    """A lab on which nothing a first start makes exists: no mirror, clones, library, notebook, admin login or agents. Returns the project's source repository."""
    source = tmp_path / "project_source"
    source.mkdir()
    for args in (
        ["init", "-q", "-b", "main"],
        ["commit", "-q", "--allow-empty", "-m", "initial"],
    ):
        git(source, *args)
    lab.write_config()
    for name in ("mirror.git", "project", "project-hidden"):
        shutil.rmtree(lab.scratch / name)
    for folder in ("notebook", "library"):
        shutil.rmtree(lab.root / folder)
    (lab.private / "secrets" / "thelab_admin").unlink()
    edit(
        lab.private / "lab.yaml",
        lambda d: d.update(
            {"project": {"repo": str(source)}, "students": {"count": 2}, **sections}
        ),
    )
    commit_config(lab)
    return source


# --------------------------------------------------------------- G21, G22: the cast and the folders


def test_a_first_serve_on_an_empty_lab_creates_the_folders_repositories_and_cast_once_and_a_second_start_changes_nothing(
    lab, tmp_path
):
    source = an_empty_lab(lab, tmp_path)
    cast = ["postdoc", "student1-g1", "student2-g1"]
    lab.sockets = start(lab.private, base=lab.holder)
    running_ok(lab, *cast)
    head = git(source, "rev-parse", "main")
    assert git(lab.scratch / "mirror.git", "rev-parse", "main") == head
    assert (
        git(lab.scratch / "mirror.git", "rev-parse", "--is-bare-repository") == "true"
    )
    for clone in ("project", "project-hidden"):
        assert git(lab.scratch / clone, "rev-parse", "HEAD") == head
    assert (lab.root / "library" / ".git").is_dir() and (
        lab.root / "notebook" / ".git"
    ).is_dir()
    admin = lab.private / "secrets" / "thelab_admin"
    assert (
        admin.read_text().startswith("admin:") and admin.stat().st_mode & 0o777 == 0o600
    )
    assert sorted(p.name for p in (lab.state / "agents").iterdir()) == cast

    def fingerprint():
        registers = [r for r in read_jsonl(lab.scratch / "servers" / "thelab" / "requests.jsonl") if r["path"].endswith("/agents/register")]  # fmt: skip
        return (admin.read_text(), {a: (r["session_id"], r["lab_api_agent_id"]) for a, r in records(lab).items()}, len(registers), git(lab.scratch / "mirror.git", "rev-parse", "main"))  # fmt: skip

    before = fingerprint()
    assert (
        before[2] == 4
    )  # the lab_manager identity and the three agents, registered once
    marker = lab.scratch / "project" / "marker.txt"
    marker.write_text("a clone that was made again would lose this")
    stop_serve(lab)
    lab.sockets = start(lab.private, base=lab.holder)
    running_ok(lab, *cast)
    assert fingerprint() == before and marker.exists()
    stop_serve(lab)


def test_a_missing_clone_needs_a_source_to_make_it_from(lab, tmp_path):
    an_empty_lab(lab, tmp_path)
    edit(lab.private / "lab.yaml", lambda d: d.pop("project"))
    commit_config(lab)
    sockets, _ = choose_sockets(None, lab.holder)
    with pytest.raises(ValueError, match=r"project\.repo"):
        asyncio.run(lab_manager.serve(lab.private, sockets))
    assert (
        not (lab.scratch / "mirror.git").exists()
        and not (lab.state / "serve.lock").exists()
    )


# ------------------------------------------- the commit the lab scores with must be in the project clone


class Stop(Exception):  # noqa: N818
    """Ends ``serve`` after step 5, which holds the check of the scoring commits."""


def pinned_lab(lab, tmp_path: Path, commit: str) -> Path:
    """A lab with the settings of phase 2 that pins ``commit`` (made when ``None``: a second commit of the project's source, which the clone made now does not have). Returns the source."""
    source = an_empty_lab(lab, tmp_path, **{k: v for k, v in SUBMISSION_LAB.items() if k not in ("lab", "communication", "project", "students")})  # fmt: skip
    git(
        tmp_path, "clone", "-q", str(source), str(lab.scratch / "project")
    )  # the clone of weeks ago
    git(source, "commit", "-q", "--allow-empty", "-m", "newer")
    pin = {**SUBMISSION_LAB["project"], "repo": str(source), "working_evaluator": {**SUBMISSION_LAB["project"]["working_evaluator"], "commit": commit or git(source, "rev-parse", "HEAD")}}  # fmt: skip
    edit(lab.private / "lab.yaml", lambda d: d.update(project=pin, communication=SUBMISSION_LAB["communication"]))  # fmt: skip
    edit(site_file(lab), lambda d: d.update({**SUBMISSION_SITE, "containers": {**d["containers"], **SUBMISSION_SITE["containers"]}}))  # fmt: skip
    commit_config(lab)
    return source


def serve_to_step(lab, step: int = 5) -> None:
    """Run ``serve`` until the end of ``step`` (the check of the scoring commits, by default)."""

    def after(done: int) -> None:
        if done == step:
            raise Stop

    sockets, _ = choose_sockets(None, lab.holder)
    with pytest.raises(Stop):
        asyncio.run(lab_manager.serve(lab.private, sockets, after_step=after))


def test_a_restart_registers_only_the_agents_that_will_run_and_deregisters_the_final_ones(
    lab, tmp_path
):
    """D-192: a replaced student and a finished checker held a place of the server's 64 for ever; a restart gave a replaced student a new one."""
    an_empty_lab(lab, tmp_path)

    folder = lab.scratch / "servers" / "thelab"

    def registry() -> dict:
        return json.loads((folder / "registry.json").read_text())

    def registers() -> int:
        return sum(r["path"].endswith("/agents/register") for r in read_jsonl(folder / "requests.jsonl"))  # fmt: skip

    serve_to_step(lab, 9)
    kept, backlog, lost = (records(lab)[a]["lab_api_agent_id"] for a in ("postdoc", "student1-g1", "student2-g1"))  # fmt: skip
    for agent, reason in (("student1-g1", "replaced"), ("student2-g1", "replaced")):
        file = lab.state / "agents" / agent / "resume.json"
        file.write_text(json.dumps(json.loads(file.read_text()) | {"state": "replaced", "stop_reason": reason}))  # fmt: skip
    finished = lab.state / "agents" / "skeptic-RP-001"
    finished.mkdir()
    (finished / "resume.json").write_text(json.dumps(records(lab)["postdoc"] | {"state": "stopped", "stop_reason": "submitted", "lab_api_agent_id": "agent-finished"}))  # fmt: skip
    server_has = {
        k: v for k, v in registry().items() if k != lost
    }  # ``replace`` had deleted this one's registration
    (folder / "registry.json").write_text(json.dumps(server_has | {"agent-finished": {"role": "skeptic", "pid": None, "host": None}}))  # fmt: skip
    before = registers()
    serve_to_step(lab, 9)
    assert kept in registry() and not {backlog, lost, "agent-finished"} & set(
        registry()
    )
    assert (
        registers() == before
    )  # nothing was registered again: no replaced student, no finished checker
    deletes = [r["path"] for r in read_jsonl(folder / "requests.jsonl") if r["method"] == "DELETE"]  # fmt: skip
    assert deletes and all(
        "keep_worktree=false" in path for path in deletes
    )  # the server's unused worktrees go too


def test_a_restart_keeps_the_registration_of_a_final_agent_whose_wind_down_is_pending(
    lab, tmp_path
):
    """D-192: the agent still needs it to answer the wind-down; its last stop deregisters it."""
    an_empty_lab(lab, tmp_path)
    serve_to_step(lab, 9)
    pending = records(lab)["student1-g1"]["lab_api_agent_id"]
    file = lab.state / "agents" / "student1-g1" / "resume.json"
    file.write_text(json.dumps(json.loads(file.read_text()) | {"state": "replaced", "stop_reason": "replaced"}))  # fmt: skip
    (lab.state / "agents" / "student1-g1" / "wind_down").write_text(str(time.time() + 600))  # fmt: skip
    serve_to_step(lab, 9)
    registry = json.loads((lab.scratch / "servers" / "thelab" / "registry.json").read_text())  # fmt: skip
    assert pending in registry


def test_a_restart_frees_the_places_of_final_agents_before_it_creates_or_registers_anything(
    lab, tmp_path, monkeypatch
):
    """D-192: with a full registry, the new student of a larger cast and the lab_manager identity would be refused (429) if the final agents were deregistered later."""
    an_empty_lab(lab, tmp_path)
    serve_to_step(lab, 9)  # lab_manager, postdoc, student1-g1, student2-g1
    for agent in ("student1-g1", "student2-g1"):
        file = lab.state / "agents" / agent / "resume.json"
        file.write_text(json.dumps(json.loads(file.read_text()) | {"state": "replaced", "stop_reason": "replaced"}))  # fmt: skip
    (lab.state / "lab_manager_api_id").unlink()  # the identity is registered again
    edit(lab.private / "lab.yaml", lambda d: d["students"].update(count=3))
    commit_config(lab)
    monkeypatch.setenv("THE_LAB_MAX_AGENTS", "4")  # the registry is full
    serve_to_step(lab, 9)
    assert "student3-g1" in records(lab)


def test_a_start_fetches_a_pinned_commit_that_the_clone_lacks_and_origin_has(
    lab, tmp_path
):
    source = pinned_lab(lab, tmp_path, None)
    newer = git(source, "rev-parse", "HEAD")
    with pytest.raises(subprocess.CalledProcessError):
        git(lab.scratch / "project", "cat-file", "-e", f"{newer}^{{commit}}")
    serve_to_step(lab)
    git(lab.scratch / "project", "cat-file", "-e", f"{newer}^{{commit}}")
    assert not (
        lab.state / "serve.lock"
    ).exists()  # released by the clean-up, as at any stop


# -------------------------------------------- the lab's main follows the origin's at the start (D-178)


def main_follow_lab(lab, tmp_path: Path, how: str) -> tuple[Path, str]:
    """A lab whose clone of the project is at ``initial`` while origin has a ``newer`` commit (``how="ahead"``), the same one (``"equal"``), or lacks it again (``"behind"``); with ``"diverged"`` the clone has a commit of its own.

    ``mirror.git`` and ``project-hidden`` are made beforehand at the clone's commit (``serve`` makes missing ones from origin, which would
    already hold the newer commit). Returns the source and the clone's ``main`` before the start.
    """
    source = pinned_lab(lab, tmp_path, None)
    clone = lab.scratch / "project"
    if how in ("equal", "behind"):
        git(clone, "pull", "-q", "--ff-only", "origin", "main")
    if how == "behind":
        git(source, "reset", "-q", "--hard", "HEAD~1")
    if how == "diverged":
        git(clone, "commit", "-q", "--allow-empty", "-m", "lab only")
    before = git(clone, "rev-parse", "main")
    git(tmp_path, "clone", "-q", "--config", "maintenance.auto=false", "--bare", str(clone), str(lab.scratch / "mirror.git"))  # fmt: skip  # maintenance.auto=false in the repository's own config: a local push starts receive-pack with the -c and environment settings cleared (git's local_repo_env, connect.c)
    git(tmp_path, "clone", "-q", str(clone), str(lab.scratch / "project-hidden"))
    return source, before


def test_a_start_adopts_a_newer_main_of_origin_and_tells_everyone(lab, tmp_path):
    source, before = main_follow_lab(lab, tmp_path, "ahead")
    newer = git(source, "rev-parse", "main")
    serve_to_step(lab)
    assert newer != before
    assert git(lab.scratch / "project", "rev-parse", "main") == git(lab.scratch / "mirror.git", "rev-parse", "main") == git(lab.scratch / "project-hidden", "rev-parse", "refs/lab/main") == newer  # fmt: skip
    # the checked-out files moved too: a moved ref over old files looked like uncommitted changes, which the_lab.api committed back (25 Dec 2026)
    assert git(lab.scratch / "project", "status", "--porcelain", "--untracked-files=no") == "" and git(lab.scratch / "project", "rev-parse", "HEAD") == newer  # fmt: skip
    (moved,) = [e for e in read_jsonl(lab.state / "events.jsonl") if e["event"] == "main.moved"]  # fmt: skip
    assert before in moved["summary"] and newer in moved["summary"] and "merge main into your branch" in moved["summary"]  # fmt: skip
    from autoresearch.lab_view import BROADCAST
    from autoresearch.pings import EVENTS

    assert "main.moved" in BROADCAST and EVENTS["main.moved"][0] == "journal"


@pytest.mark.parametrize("how", ["equal", "behind", "diverged"])
def test_a_start_moves_nothing_unless_origins_main_contains_the_labs(lab, tmp_path, how, caplog):  # fmt: skip
    _, before = main_follow_lab(lab, tmp_path, how)
    mirror, hidden = (git(lab.scratch / "mirror.git", "rev-parse", "main"), git(lab.scratch / "project-hidden", "rev-parse", "HEAD"))  # fmt: skip
    serve_to_step(lab)
    assert git(lab.scratch / "project", "rev-parse", "main") == before
    assert git(lab.scratch / "mirror.git", "rev-parse", "main") == mirror and git(lab.scratch / "project-hidden", "rev-parse", "HEAD") == hidden  # fmt: skip
    assert not [e for e in read_jsonl(lab.state / "events.jsonl") if e["event"] == "main.moved"]  # fmt: skip
    told = [e for e in read_jsonl(lab.state / "events.jsonl") if e["event"] == "main.diverged"]  # fmt: skip
    if how == "equal":
        assert not told
    else:
        origin = git(lab.scratch / "project", "rev-parse", "refs/lab/origin-main")
        (one,) = told
        assert before in one["summary"] and origin in one["summary"]
        assert "does not contain the lab's" in caplog.text


@pytest.mark.parametrize(
    "merge",
    ["fast-forward", "no-ff", "fast-forward, then the student submits another tip"],
)
def test_a_start_does_not_adopt_a_main_that_fast_forwards_a_students_branch(lab, tmp_path, merge, caplog):  # fmt: skip
    """The owner's ``git merge`` of a student's branch fast-forwarded origin's ``main`` to student commits (D-179): nothing moves and the owner is told. A merge commit of the same branch is adopted."""
    source, before = main_follow_lab(lab, tmp_path, "ahead")
    clone, mirror = lab.scratch / "project", lab.scratch / "mirror.git"
    work = git(source, "rev-parse", "main")
    if merge == "no-ff":
        git(source, "checkout", "-q", "-b", "student", before)
        git(source, "commit", "-q", "--allow-empty", "-m", "student work")
        work = git(source, "rev-parse", "HEAD")
        git(source, "checkout", "-q", "main")
        git(
            source, "merge", "-q", "--no-ff", "-m", "owner merges the branch", "student"
        )
    git(clone, "fetch", "-q", "origin")
    git(
        clone, "push", "-q", str(mirror), f"{work}:refs/heads/idea/1"
    )  # the student's branch, as agents push it
    if (
        "then" in merge
    ):  # a run of the student's is at the commit (a lab from before D-179 has no ref for it: ``serve`` writes it at the start); a later submit moved the branch off it
        for name, kind, commit in (("T-001", "agent", work), ("T-002", "agent", "e" * 40), ("L-000001", "planted", before)):  # a commit the clone lacks is skipped, and a lab-made run's is not a student's  # fmt: skip
            (lab.state / "runs" / name).mkdir(parents=True)
            (lab.state / "runs" / name / "run.json").write_text(
                json.dumps({"commit": commit, "kind": kind})
            )
        other = git(
            clone,
            "commit-tree",
            f"{before}^{{tree}}",
            "-p",
            before,
            "-m",
            "a later submit",
        )
        git(clone, "push", "-qf", str(mirror), f"{other}:refs/heads/idea/1")
        assert work not in git(mirror, "rev-list", "--branches").split()
    newer = git(source, "rev-parse", "main")
    serve_to_step(lab)
    if "then" in merge:
        assert git(clone, "rev-parse", f"refs/lab/student/{work}") == work and "e" * 40 not in git(clone, "for-each-ref") and f"refs/lab/student/{before}" not in git(clone, "for-each-ref")  # fmt: skip
    if merge == "no-ff":
        assert git(clone, "rev-parse", "main") == git(mirror, "rev-parse", "main") == newer and len(main_events(lab, "main.moved")) == 1  # fmt: skip
        assert not main_events(lab, "main.diverged")
        return
    assert git(clone, "rev-parse", "main") == git(mirror, "rev-parse", "main") == before and not main_events(lab, "main.moved")  # fmt: skip
    (told,) = main_events(lab, "main.diverged")
    assert work[:12] in told["summary"] and "git merge --no-ff" in told["summary"]
    assert "fast-forwards student work" in caplog.text


@pytest.mark.parametrize("marked", [False, True])
def test_the_backfill_of_student_refs_has_no_skip_once_and_the_skip_after_a_reclone(lab, tmp_path, marked):  # fmt: skip
    """D-179: the first start of a lab from before D-179 (no ``state/student_backfill`` file) records every run commit, also one that ``main`` holds (its history is ambiguous). With the file but no student refs, which is a re-cloned ``project/``, a start records the commits that ``main`` does not hold, and never an owner's."""
    source, before = main_follow_lab(lab, tmp_path, "ahead")
    clone = lab.scratch / "project"
    git(clone, "fetch", "-q", "origin")
    work = git(
        source, "rev-parse", "main"
    )  # a student's commit that ``main`` does not hold
    if marked:
        (lab.state / "student_backfill").write_text("")
    for name, commit in (("T-001", before), ("T-002", work)):
        (lab.state / "runs" / name).mkdir(parents=True)
        (lab.state / "runs" / name / "run.json").write_text(
            json.dumps({"commit": commit, "kind": "agent"})
        )
    serve_to_step(lab)
    refs = git(clone, "for-each-ref")
    assert f"refs/lab/student/{work}" in refs and (f"refs/lab/student/{before}" in refs) == (not marked)  # fmt: skip
    assert (lab.state / "student_backfill").exists()


def test_a_fresh_lab_gets_the_backfill_file_at_its_first_start(lab, tmp_path):
    """No runs, so nothing to record; the file is written all the same, and a student's later submit at ``main``'s tip is not recorded by a restart."""
    _, before = main_follow_lab(lab, tmp_path, "ahead")
    clone = lab.scratch / "project"
    serve_to_step(lab)
    assert (lab.state / "student_backfill").exists() and "refs/lab/student/" not in git(clone, "for-each-ref")  # fmt: skip
    (lab.state / "runs" / "T-001").mkdir(parents=True)
    (lab.state / "runs" / "T-001" / "run.json").write_text(
        json.dumps({"commit": before, "kind": "agent"})
    )
    serve_to_step(lab)  # the restart
    assert "refs/lab/student/" not in git(clone, "for-each-ref")


def main_events(lab, name: str) -> list[dict]:
    return [e for e in read_jsonl(lab.state / "events.jsonl") if e["event"] == name]


def test_a_push_that_fails_leaves_the_labs_main_where_it_was_and_the_next_start_does_it_all(lab, tmp_path):  # fmt: skip
    source, before = main_follow_lab(lab, tmp_path, "ahead")
    newer = git(source, "rev-parse", "main")
    objects = lab.scratch / "mirror.git" / "objects"
    objects.chmod(0o500)  # the push needs a folder to unpack into
    try:
        sockets, _ = choose_sockets(None, lab.holder)
        with pytest.raises(RuntimeError, match="push failed"):
            asyncio.run(lab_manager.serve(lab.private, sockets))
    finally:
        objects.chmod(0o700)
    assert git(lab.scratch / "project", "rev-parse", "main") == before and not main_events(lab, "main.moved")  # fmt: skip
    serve_to_step(lab)
    assert git(lab.scratch / "project", "rev-parse", "main") == git(lab.scratch / "mirror.git", "rev-parse", "main") == git(lab.scratch / "project-hidden", "rev-parse", "refs/lab/main") == newer  # fmt: skip
    assert len(main_events(lab, "main.moved")) == 1


@pytest.mark.parametrize("kind", ["annotated tag", "blob", "tree"])
def test_an_origin_main_that_is_not_a_commit_does_not_stop_the_start(lab, tmp_path, kind, caplog):  # fmt: skip
    source, before = main_follow_lab(lab, tmp_path, "ahead")
    git(
        lab.scratch / "project", "fetch", "-q", "origin"
    )  # the pinned commit is in the clone, as at any start
    newer = git(source, "rev-parse", "main")
    if kind == "annotated tag":
        git(source, "tag", "-a", "-m", "tag", "v1", newer)
    if kind == "blob":
        (source / "blob.txt").write_text("not a commit")
        made = git(source, "hash-object", "-w", "blob.txt")
    elif kind == "tree":
        made = git(source, "rev-parse", f"{newer}^{{tree}}")
    else:
        made = git(source, "rev-parse", "v1")
    (source / ".git" / "refs" / "heads" / "main").write_text(
        made + "\n"
    )  # git update-ref refuses a branch that is not a commit
    serve_to_step(lab)
    project = git(lab.scratch / "project", "rev-parse", "main")
    if (
        kind == "annotated tag"
    ):  # it peels to a commit that contains the lab's main: adopted
        assert project == newer and len(main_events(lab, "main.moved")) == 1
    else:
        assert project == before and not main_events(lab, "main.moved")
        (told,) = main_events(lab, "main.diverged")
        assert kind in told["summary"] and made in told["summary"] and "not a commit" in told["summary"]  # fmt: skip


def test_a_lab_with_github_settings_does_not_follow_the_origin(lab, tmp_path):
    from types import SimpleNamespace

    main_follow_lab(lab, tmp_path, "ahead")
    before = git(lab.scratch / "project", "rev-parse", "main")
    log = lab_manager.JsonlLog(lab.state / "events.jsonl")
    lab_manager.follow_main(lab.scratch, SimpleNamespace(github=object(), project=SimpleNamespace(main_branch="main")), log)  # fmt: skip
    assert git(lab.scratch / "project", "rev-parse", "main") == before == git(lab.scratch / "mirror.git", "rev-parse", "main")  # fmt: skip
    assert not main_events(lab, "main.moved")


def test_a_start_goes_on_when_origin_cannot_be_reached_for_main(lab, tmp_path, caplog):  # fmt: skip
    _, before = main_follow_lab(lab, tmp_path, "ahead")
    pin = git(
        lab.scratch / "project", "rev-parse", "main"
    )  # a commit the clone has, so that the scoring check needs no fetch
    edit(lab.private / "lab.yaml", lambda d: d["project"]["working_evaluator"].update(commit=pin))  # fmt: skip
    commit_config(lab)
    git(lab.scratch / "project", "remote", "set-url", "origin", "https://user:secret@no-such-host.invalid/x.git")  # fmt: skip
    serve_to_step(lab)
    assert git(lab.scratch / "project", "rev-parse", "main") == before
    assert "was not compared with the origin's" in caplog.text and "secret" not in caplog.text  # fmt: skip
    assert not [e for e in read_jsonl(lab.state / "events.jsonl") if e["event"].startswith("main.")]  # fmt: skip


def test_a_start_is_refused_for_a_pinned_commit_that_neither_the_clone_nor_origin_has(
    lab, tmp_path
):
    pinned_lab(lab, tmp_path, "d" * 40)
    sockets, _ = choose_sockets(None, lab.holder)
    with pytest.raises(ValueError, match=rf"project\.working_evaluator\.commit {'d' * 40} is not in the lab's clone .* nor in its origin"):  # fmt: skip
        asyncio.run(lab_manager.serve(lab.private, sockets))
    assert not (lab.state / "serve.lock").exists() and not (lab.scratch / "servers" / "thelab").exists()  # fmt: skip


@pytest.mark.parametrize("kind", ["missing path", "ext transport"])
def test_an_origin_that_cannot_be_fetched_refuses_the_start_and_runs_no_command(
    lab, tmp_path, kind
):
    pinned_lab(lab, tmp_path, "d" * 40)
    marker = tmp_path / "ran"
    url = (
        str(tmp_path / "gone")
        if kind == "missing path"
        else f"ext::sh -c touch% {marker}"
    )
    git(lab.scratch / "project", "remote", "set-url", "origin", url)
    sockets, _ = choose_sockets(None, lab.holder)
    with pytest.raises(ValueError) as refused:
        asyncio.run(lab_manager.serve(lab.private, sockets))
    assert "fetching its origin failed" in str(refused.value) and f"(its origin: {url})" in str(refused.value)  # fmt: skip
    assert not marker.exists() and not (lab.state / "serve.lock").exists()


def test_a_refusal_prints_no_credential_of_an_https_origin(lab, tmp_path):
    pinned_lab(lab, tmp_path, "d" * 40)
    git(lab.scratch / "project", "remote", "set-url", "origin", "https://user:secret@no-such-host.invalid/x.git?token=t#f")  # fmt: skip
    sockets, _ = choose_sockets(None, lab.holder)
    with pytest.raises(ValueError) as refused:
        asyncio.run(lab_manager.serve(lab.private, sockets))
    text = str(refused.value)
    assert "fetching its origin failed" in text and "(its origin: https://no-such-host.invalid/x.git)" in text  # fmt: skip
    assert "secret" not in text and "user:" not in text and "token" not in text
    assert refused.value.__cause__ is None and refused.value.__suppress_context__


@pytest.mark.parametrize(
    ("url", "shown"),
    [
        ("https://u:p@w@host/x.git?a=b#c", "https://host/x.git"),
        ("git@github.com:owner/repo.git", "git@github.com:owner/repo.git"),
        ("/abs/path/with@at", "/abs/path/with@at"),
        ("fatal: unable to access 'https://u:p@h/x/': Could not resolve host: h", "fatal: unable to access 'https://h/x/': Could not resolve host: h"),
    ],
)  # fmt: skip
def test_redact_url_removes_credentials_and_leaves_other_origins_alone(url, shown):
    assert lab_manager.redact_url(url) == shown


def test_a_reload_cannot_change_the_working_evaluator(lab):
    lab.write_config()
    full = {
        k: v for k, v in SUBMISSION_LAB.items() if k not in ("lab", "communication")
    }
    edit(lab.private / "lab.yaml", lambda d: d.update(full, communication=SUBMISSION_LAB["communication"]))  # fmt: skip
    commit_config(lab)
    rig = make_control(lab, "postdoc", start=False)
    raw = yaml.safe_load((lab.private / "lab.yaml").read_text())
    site_raw = yaml.safe_load(site_file(lab).read_text())
    edit(
        lab.private / "lab.yaml",
        lambda d: d["project"]["working_evaluator"].update(commit="e" * 40),
    )
    commit_config(lab)
    with pytest.raises(ValueError, match="stop and start"):
        reload_config(lab.private, raw, site_raw, rig.sessions, rig.control)
    assert raw["project"]["working_evaluator"]["commit"] == "a" * 40


# -------------------------------------------------------------- G23: the configuration check


@pytest.mark.parametrize("folder", ["backups", "state", "secrets", "login_node.txt"])
def test_a_private_repository_that_does_not_ignore_a_folder_refuses_to_start(
    lab, folder
):
    make_lab(lab)
    check_config_repos(lab.private, site_file(lab))  # the committed test lab passes
    ignore = lab.private / ".gitignore"
    ignore.write_text("".join(line for line in ignore.read_text().splitlines(keepends=True) if not line.startswith(folder)))  # fmt: skip
    commit_config(lab)
    with pytest.raises(ValueError, match=f"lists {folder}"):
        check_config_repos(lab.private, site_file(lab))


def test_a_private_repository_that_is_not_a_git_repository_refuses_to_start(
    lab, tmp_path
):
    make_lab(lab)
    with pytest.raises(ValueError, match="git repository"):
        check_config_repos(tmp_path, site_file(lab))  # tmp_path is no repository


@pytest.mark.parametrize("which", ["private", "site"])
def test_a_configuration_repository_with_uncommitted_changes_refuses_to_start(
    lab, which
):
    make_lab(lab)
    path = lab.private / "lab.yaml" if which == "private" else site_file(lab)
    path.write_text(path.read_text() + "\n# edited\n")
    with pytest.raises(ValueError, match="uncommitted changes"):
        check_config_repos(lab.private, site_file(lab))
    commit_config(lab)
    check_config_repos(lab.private, site_file(lab))


def test_the_half_written_login_node_note_of_start_does_not_refuse_the_lab(lab):
    """``start`` writes ``login_node.txt`` once serve holds the lock, and serve checks the repositories just after it took the lock.

    Measured in the dress rehearsal of 15 Dec 2026 on a loaded login node: serve saw the
    note's temporary file as an uncommitted change and ended. Any other new file still refuses.
    """
    make_lab(lab)
    (lab.private / "login_node.txt.tmp.123.456").write_text("half written\n")
    check_config_repos(lab.private, site_file(lab))
    (lab.private / "notes.txt.tmp.123.456").write_text("not the note\n")
    with pytest.raises(ValueError, match="uncommitted changes"):
        check_config_repos(lab.private, site_file(lab))


def test_serve_refuses_a_private_repository_that_does_not_ignore_state_before_it_does_anything(
    lab,
):
    make_lab(lab, "postdoc")
    (lab.private / ".gitignore").write_text("backups/\nsecrets/\nlogin_node.txt\n")
    commit_config(lab)
    sockets, _ = choose_sockets(None, lab.holder)
    with pytest.raises(ValueError, match="lists state"):
        asyncio.run(lab_manager.serve(lab.private, sockets))
    assert (
        not (lab.state / "serve.lock").exists()
        and not lab.tmux_sessions()
        and not lab.containers()
    )


# ------------------------------------------------------------------- G20: the cold-start events


def test_the_cold_start_events_are_emitted_once_each_and_a_takeover_is_a_decision(lab):
    make_lab(lab, "postdoc", "student1-g1")
    (lab.state / "agents" / "student1-g1" / "resume.json").write_text(
        "{"
    )  # its record is damaged: it is not resumed
    old = {"host": "some-other-node", "pid": 1, "process_start": 1, "started_at": "2026-01-01T00:00:00Z", "sockets": "/tmp/not-ours"}  # fmt: skip
    (lab.state / "serve.lock").write_text(json.dumps(old))
    lab.sockets = start(lab.private, force_takeover=True, base=lab.holder)
    wait_for(
        lambda: ("lab_manager.restarted", "test-lab") in events(lab),
        "the restart event",
    )
    assert events(lab).count(("lab_manager.takeover", "test-lab")) == 1
    assert events(lab).count(("lab_manager.restarted", "test-lab")) == 1
    assert events(lab).count(("agent.died", "student1-g1")) == 1
    summary = {e["event"]: e["summary"] for e in read_jsonl(lab.state / "events.jsonl")}
    assert "some-other-node" in summary["lab_manager.takeover"]
    assert summary["lab_manager.restarted"].endswith(
        "1 agent could not be resumed: student1-g1"
    )  # a rehearsal says "; not resumed: ..." after its own notice (D-286)
    (entry,) = read_jsonl(lab.root / "notebook" / "decisions.jsonl")
    assert (entry["kind"], entry["by"], entry["target"]) == (
        "takeover",
        "owner",
        "test-lab",
    )
    assert "some-other-node" not in json.dumps(
        entry
    )  # the notebook is readable by agents
    stop_serve(lab)
    lab.sockets = start(
        lab.private, base=lab.holder
    )  # a stale record of this host: no takeover
    wait_for(
        lambda: events(lab).count(("lab_manager.restarted", "test-lab")) == 2,
        "the second restart event",
    )
    assert events(lab).count(("lab_manager.takeover", "test-lab")) == 1
    assert events(lab).count(("agent.died", "student1-g1")) == 2
    stop_serve(lab)


def test_a_failed_backup_is_an_event(lab, monkeypatch):
    from autoresearch import backup
    from autoresearch.backup import BackupConfig, run_backups
    from autoresearch.durable import JsonlLog

    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(backup, "backup", broken)
    log = JsonlLog(lab.state / "events.jsonl")

    async def run():
        stop = asyncio.Event()
        task = asyncio.create_task(
            run_backups({}, lab.root / "b", BackupConfig(time=dt.time(0, 0)), stop, log)
        )
        await asyncio.to_thread(
            wait_for,
            lambda: log.path.exists() and "backup.failed" in log.path.read_text(),
            "the failed backup's event",
        )
        stop.set()
        await task

    asyncio.run(run())
    (event,) = [e for e in read_jsonl(log.path) if e["event"] == "backup.failed"]
    assert "OSError" in event["summary"] and event["severity"] == "urgent"


# ------------------------------------------------------------------------ G18: the pinger in serve


@pytest.fixture
def channels(lab, monkeypatch):
    """A fake Slack on loopback and a fake ``sendmail`` (``wire`` puts them in a lab's files; the environment is what ``serve`` inherits)."""
    slack = FakeSlack()
    mail = lab.root / "mail"
    mail.mkdir()
    program = lab.root / "sendmail"
    program.write_text(FAKE_SENDMAIL)
    program.chmod(0o700)
    monkeypatch.setenv("FAKE_SENDMAIL_DIR", str(mail))
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(name, "*")
    for name in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)

    def wire(**changes):
        make_lab(lab, "postdoc")
        (lab.private / "secrets" / "slack_webhook").write_text(slack.url + "\n")
        (lab.private / "secrets" / "slack_webhook").chmod(0o600)
        edit(
            site_file(lab),
            lambda d: d.update(
                mail={"sendmail": str(program), "owner": "owner@example.org"}
            ),
        )
        edit(
            lab.private / "lab.yaml",
            lambda d: (d["lab"].update(changes.pop("lab", {})), d.update(changes)),
        )
        commit_config(lab)

    yield slack, mail, wire
    slack.shutdown()
    slack.server_close()


def test_serve_delivers_the_restart_event_to_slack_and_sendmail(lab, channels):
    slack, mail, wire = channels
    both = {"normal": ["slack"], "urgent": ["slack", "email"]}
    wire(pings={"slack": True, "audiences": {"professor": both, "owner": both}})
    lab.sockets = start(lab.private, base=lab.holder)
    wait_for(
        lambda: any(
            "lab_manager.restarted" in body["text"] for _, body in slack.bodies
        ),
        "the Slack message",
    )
    wait_for(lambda: list(mail.glob("mail-*.eml")), "the e-mail")
    assert json.loads(next(mail.glob("mail-*.json")).read_text())["argv"] == [
        "-i",
        "--",
        "owner@example.org",
    ]
    assert "lab_manager.restarted" in next(mail.glob("mail-*.eml")).read_text()
    wait_for(
        lambda: (lab.state / "pings_sent.json").exists(), "the cursors"
    )  # kept after the delivery
    stop_serve(lab)


def test_serve_in_a_stand_in_lab_delivers_operations_events_to_the_inbox_and_not_to_slack(
    lab, channels
):
    slack, _, wire = channels
    inbox, owner = (
        {"normal": ["inbox"], "urgent": ["inbox"]},
        {"normal": ["slack"], "urgent": ["slack"]},
    )
    wire(
        lab={"professor": "stand_in"},
        pings={"slack": True, "audiences": {"professor": inbox, "owner": owner}},
    )
    lab.sockets = start(lab.private, base=lab.holder)
    found = wait_for(lambda: list((lab.scratch / "standin" / "inbox").glob("*lab_manager.restarted.json")), "the inbox file")  # fmt: skip
    assert (
        json.loads(found[0].read_text())["event"] == "lab_manager.restarted"
        and not slack.bodies
    )
    stop_serve(lab)


# ----------------------------------------------------------------------------- G19: the digest


def test_a_digest_is_written_at_digest_time_with_no_hidden_fact(tmp_path, monkeypatch):
    monkeypatch.setattr(digest_module, "POLL_S", 0.05)
    lab = make_phase1(tmp_path)
    zone = dt.timezone(dt.timedelta(hours=-8))
    now = {
        "t": dt.datetime(2026, 12, 15, 6, 0, tzinfo=zone)
    }  # before 07:00: the slot of the 14th is the newest
    emit(lab.sub.events, "agent.paused", "student1-g1", "visible pause", data={"agent": "student1-g1", "cause": "security"}, at="2026-12-14T10:00:00Z")  # fmt: skip
    emit(lab.sub.events, "agent.paused", "student2-g1", "SECRETHIDDEN", data={"agent": "student2-g1", "cause": "security", "hidden": True}, at="2026-12-14T10:00:00Z")  # fmt: skip
    emit(
        lab.sub.events,
        "budget.lab_checks",
        "P-001",
        "SECRETHIDDEN lab checks used up",
        at="2026-12-14T10:00:00Z",
    )
    config = DigestConfig(time=dt.time(7, 0), timezone="America/Los_Angeles")

    async def run():
        stop, lock = asyncio.Event(), asyncio.Lock()
        task = asyncio.create_task(
            run_digests(
                lab.sub, lab.tools.candidates, config, lock, stop, lambda: now["t"]
            )
        )
        digests = lambda: sorted((lab.sub.notebook / "digests").glob("D-*.md"))  # noqa: E731
        first = await asyncio.to_thread(wait_for, digests, "the first digest")
        now["t"] = dt.datetime(2026, 12, 15, 7, 1, tzinfo=zone)
        await asyncio.to_thread(
            wait_for, lambda: len(digests()) == 2, "the second digest"
        )
        stop.set()
        await task
        return first

    first = asyncio.run(run())
    assert [p.name for p in first] == [
        "D-2026-12-14.md"
    ]  # nothing earlier than the newest passed slot
    written = sorted((lab.sub.notebook / "digests").glob("D-*.md"))
    assert [p.name for p in written] == ["D-2026-12-14.md", "D-2026-12-15.md"]
    for path in written:
        text = path.read_text()
        assert "SECRETHIDDEN" not in text and "student2-g1" not in text
    assert "student1-g1: agent.paused 1" in written[0].read_text()
    digests = {d.id: d for d in list_records(lab.sub.notebook, Digest)}
    assert (
        digests["D-2026-12-15"].period.start
        == digests["D-2026-12-14"].period.end
        == "2026-12-14T15:00:00Z"
    )
    ready = [e for e in read_jsonl(lab.sub.events.path) if e["event"] == "digest.ready"]
    assert [e["subject"] for e in ready] == ["D-2026-12-14", "D-2026-12-15"]
    assert git(lab.sub.notebook, "status", "--porcelain") == ""  # committed
    assert (lab.sub.notebook / "digests" / "D-2026-12-14.md").name in git(
        lab.sub.notebook, "ls-files"
    )


def test_the_postdoc_is_told_a_digest_waits_for_its_commentary(tmp_path):
    lab = make_phase1(tmp_path)
    agent = make_agent("postdoc", "postdoc")

    def postdoc():
        return lab.call(agent, "lab_state")

    assert postdoc()["digest_due"] is None
    from autoresearch.digest import write_digest

    write_digest(
        lab.sub, lab.tools.candidates, dt.datetime(2026, 12, 14, 15, 0, tzinfo=dt.UTC)
    )
    assert postdoc()["digest_due"] == "D-2026-12-14"
    lab.call(agent, "write_digest_commentary", digest="D-2026-12-14", text="A quiet day.")  # fmt: skip
    assert (
        postdoc()["digest_due"] is None and postdoc()["latest_digest"] == "D-2026-12-14"
    )


# --------------------------------------------------------------------- G39: reload of test settings


def test_a_reload_of_delta_reaches_nominate_candidate_and_is_refused_while_a_candidate_has_no_verdict(
    lab, tmp_path
):
    full = {
        k: v for k, v in SUBMISSION_LAB.items() if k not in ("lab", "communication")
    }
    full["acceptance"] = {**SUBMISSION_LAB["acceptance"], "delta": None}
    (tmp_path / "p1").mkdir()
    phase1 = make_phase1(
        tmp_path / "p1",
        problem={"baseline_commit": "f" * 40},
        lab_changes={"acceptance": full["acceptance"]},
    )
    submit(phase1)
    lab.write_config()
    edit(lab.private / "lab.yaml", lambda d: d.update(full, communication={"message_max_chars": 4000, **SUBMISSION_LAB["communication"]}))  # fmt: skip
    commit_config(lab)
    rig = make_control(lab, "postdoc", start=False)
    raw = yaml.safe_load((lab.private / "lab.yaml").read_text())
    site_raw = yaml.safe_load(site_file(lab).read_text())

    def reload():
        commit_config(
            lab
        )  # the stand-in's form commits before it reloads (spec Section 7)
        return reload_config(
            lab.private,
            raw,
            site_raw,
            rig.sessions,
            rig.control,
            phase1.sub,
            phase1.tools.candidates,
        )

    assert "acceptance.delta is not measured yet" in nominate(phase1)["reason"]
    edit(lab.private / "lab.yaml", lambda d: d["acceptance"].update(delta=0.1))
    assert "acceptance.delta" in reload() and phase1.sub.lab.acceptance.delta == 0.1
    assert raw["acceptance"]["delta"] == 0.1
    assert (
        nominate(phase1)["ok"] is True
    )  # the check now passes; the candidate has no verdict yet
    edit(
        lab.private / "lab.yaml",
        lambda d: d["acceptance"].update(delta=0.2, alpha=0.01),
    )
    with pytest.raises(ValueError, match=r"C-P-001-01 has no verdict"):
        reload()
    assert phase1.sub.lab.acceptance.delta == 0.1 and raw["acceptance"]["delta"] == 0.1
    release(phase1, "C-P-001-01", "rejected", 0.5)
    assert "acceptance.alpha" in reload()
    assert (phase1.sub.lab.acceptance.delta, phase1.sub.lab.acceptance.alpha) == (
        0.2,
        0.01,
    )
    edit(lab.private / "lab.yaml", lambda d: d["acceptance"].update(delta=1e-300))
    with pytest.raises(
        ValueError, match="delta"
    ):  # DELTA_MIN: a rounding step this fine would show the unrounded score
        reload()
    assert phase1.sub.lab.acceptance.delta == 0.2
    edit(lab.private / "lab.yaml", lambda d: d["acceptance"].update(delta=0.2))
    edit(
        lab.private / "lab.yaml", lambda d: d["budget"]["approval"].update(per_trial=1)
    )  # any other key: still refused
    with pytest.raises(ValueError, match="stop and start"):
        reload()


# ---------------------------------------------------------------------- G29: the stand-in's container


def standin_sessions(lab, monkeypatch):
    (lab.private / "secrets").mkdir(mode=0o700, exist_ok=True)
    (lab.root / "roles").mkdir(exist_ok=True)
    password = lab.private / "secrets" / "standin_console_password"
    password.write_text("pw-of-the-standin\n")
    password.chmod(0o600)
    (lab.root / "roles" / "standin.md").write_text("role standin\n")
    profile = {
        role: ModelEffort(model="claude-haiku-5-5", effort="low")
        for role in (*ROLES, "stand_in")
    }
    sessions = lab.sessions(agents=AgentsConfig(image=lab.image, profiles={"testing": profile}), standin_password=password)  # fmt: skip
    launched = []

    def spy(self, name, argv):  # the env file exists while the container starts
        launched.append((argv, Path(argv[argv.index("--env-file") + 1]).read_text()))

    monkeypatch.setattr(type(sessions), "_launch", spy)
    return sessions, launched


def test_the_stand_ins_launch_has_its_mounts_and_no_proxy_socket_clone_or_mcp(
    lab, monkeypatch
):
    sessions, launched = standin_sessions(lab, monkeypatch)
    sessions.create("standin")
    assert (lab.scratch / "standin" / "home").is_dir() and (
        lab.scratch / "standin" / "inbox"
    ).is_dir()
    assert (
        not (lab.scratch / "standin" / "clone").exists()
        and not (lab.scratch / "agents" / "standin").exists()
    )
    assert not (lab.state / "agents" / "standin" / "proxy_token").exists()
    with pytest.raises(ValueError, match="no proxy socket"):
        sessions.proxy_agent("standin")
    sessions.start("standin")
    ((argv, env),) = launched
    volumes = [argv[i + 1] for i, a in enumerate(argv) if a == "-v"]
    assert sorted(v.split(":", 1)[1] for v in volumes) == sorted([
        "/home/agent:rw", "/lab/notebook:ro", "/run/lab/standin:ro", "/lab/inbox:ro", "/opt/lab/role.md:ro",
    ])  # fmt: skip
    assert f"{lab.scratch / 'standin' / 'home'}:/home/agent:rw" in volumes
    assert f"{lab.sockets / 'standin'}:/run/lab/standin:ro" in volumes
    assert f"{lab.scratch / 'standin' / 'inbox'}:/lab/inbox:ro" in volumes
    text = " ".join(argv)
    for absent in ("/work", "/run/lab/sock", "/etc/claude-code", "/lab/mirror.git", "/opt/lab/hooks", "--mcp-config", "socat", "THE_LAB_", "proxy.sock"):  # fmt: skip
        assert absent not in text, absent
    assert dict(line.split("=", 1) for line in env.splitlines()).keys() == {"CLAUDE_CODE_OAUTH_TOKEN", "STANDIN_CONSOLE_PASSWORD"}  # fmt: skip
    assert "pw-of-the-standin" in env and "pw-of-the-standin" not in text
    assert argv[argv.index("-w") + 1] == "/home/agent/desk" and "claude" in argv
    # The first live run (17 Dec 2026): a stand-in in its home stopped at the theme and the session-only trust dialog
    state = json.loads((lab.scratch / "standin" / "home" / ".claude.json").read_text())
    assert (
        state["hasCompletedOnboarding"]
        and state["projects"]["/home/agent/desk"]["hasTrustDialogAccepted"]
    )
    assert (lab.scratch / "standin" / "home" / "desk").is_dir()
    user = json.loads(
        (lab.scratch / "standin" / "home" / ".claude" / "settings.json").read_text()
    )
    assert user == {
        "permissions": {"additionalDirectories": ["/lab", "/home/agent"]},
        "hooks": {"Stop": [{"hooks": [STANDIN_STOP_HOOK]}]},  # its stop time (D-091)
    }  # its materials, the inbox, the notebook


def test_the_stand_ins_settings_are_never_written_through_a_link_it_made(
    lab, monkeypatch, tmp_path
):
    """The stand-in writes its own home, so a link at ``.claude`` or at ``.claude/settings.json`` must not make the lab
    write elsewhere as the owner (security review of the first live run's fix)."""
    sessions, launched = standin_sessions(lab, monkeypatch)
    sessions.create("standin")
    home, outside = lab.scratch / "standin" / "home", tmp_path / "outside"
    outside.mkdir()
    (home / ".claude").symlink_to(outside)
    with pytest.raises(Exception, match="symbolic link"):
        sessions.start("standin")
    assert not list(outside.iterdir()) and not launched
    (home / ".claude").unlink()
    (home / ".claude").mkdir()
    (home / ".claude" / "settings.json").symlink_to(outside / "planted.json")
    with pytest.raises(Exception, match="not a plain settings file"):
        sessions.start("standin")
    assert (
        not (outside / "planted.json").exists() and not launched
    )  # nothing written through the link
    (home / ".claude" / "settings.json").unlink()
    os.mkfifo(
        home / ".claude" / "settings.json"
    )  # a pipe must not hang the start (security review)
    with pytest.raises(Exception, match="not a plain settings file"):
        sessions.start("standin")
    # A file Claude Code wrote (its theme) keeps what it holds and gains the folders (the first live run)
    (home / ".claude" / "settings.json").unlink()
    (home / ".claude" / "settings.json").write_text('{"theme": "auto"}')
    sessions.start("standin")
    assert json.loads((home / ".claude" / "settings.json").read_text()) == {"theme": "auto", "permissions": {"additionalDirectories": ["/lab", "/home/agent"]}, "hooks": {"Stop": [{"hooks": [STANDIN_STOP_HOOK]}]}}  # fmt: skip


def test_the_stand_in_refuses_a_password_file_outside_the_private_repository(
    lab, monkeypatch, tmp_path
):
    sessions, launched = standin_sessions(lab, monkeypatch)
    outside = tmp_path / "standin_console_password"
    outside.write_text("pw\n")
    outside.chmod(0o600)
    sessions.create("standin")
    sessions.standin_password = outside
    with pytest.raises(ValueError, match="not inside"):
        sessions.start("standin")
    assert not launched


def test_the_stand_in_cannot_start_without_its_password(lab, monkeypatch):
    sessions, launched = standin_sessions(lab, monkeypatch)
    sessions.create("standin")
    sessions.standin_password = None
    with pytest.raises(ValueError, match="standin_password"):
        sessions.start("standin")
    assert not launched and sessions.read_record("standin").state == "stopped"


# --------------------------------------------------------------------------- G31: the lab_threads


def test_the_cache_of_lab_threads_is_filled_in_a_worker_thread_before_the_proxy_serves(
    lab, monkeypatch
):
    make_lab(lab, "postdoc")
    seen = []
    real = lab_manager._lab_tools

    def spying(*args, **kwargs):
        parts = real(*args, **kwargs)
        return parts._replace(
            lab_threads=lambda: seen.append(threading.current_thread()) or set()
        )

    monkeypatch.setattr(lab_manager, "_lab_tools", spying)
    sockets, _ = choose_sockets(None, lab.holder)
    lab.sockets = sockets
    stop_at_13 = lambda step: step == 13 and os.kill(os.getpid(), signal.SIGTERM)  # noqa: E731
    asyncio.run(lab_manager.serve(lab.private, sockets, after_step=stop_at_13))
    assert seen and seen[0] is not threading.main_thread()
