"""Skeptic triggers and the lab's checks of a report (package D, interface spec Sec. 5.5.2): audits, the config check, the gap flag and ``record_verdict``.

The sessions are the real ``Sessions`` over the fake tmux, podman-hpc and the_lab.api of ``conftest`` (the rig of ``test_checkers``); no
container, Claude or Slurm job runs. Reports and trials go through the real tools.
"""

from __future__ import annotations

import hashlib
import json
import math
import sys
from concurrent.futures import ThreadPoolExecutor
from functools import reduce

import pytest
import yaml
from autoresearch import rread
from autoresearch.flow_tools import unaudited
from autoresearch.lab_tools import Refusal
from autoresearch.records import (
    Audit,
    Candidate,
    Finding,
    Problem,
    Report,
    RunResult,
    append_decision,
    find_record,
    glob_records,
    list_records,
    read_decisions,
    record_sha256,
    write_record,
)
from autoresearch.submission import SubmitTrial
from autoresearch.trial import parse_override, write_durable

from helpers import (
    PROXY_AGENTS,
    SUBMISSION_LAB,
    make_phase1,
    make_submission,
    running_job,
    write_file,
)
from test_checkers import (  # noqa: F401  (the fixture)
    CHEAP,
    audit_fields,
    cover,
    git,
    make_rig,
)
from test_console import Rig
from test_pings import env, mk  # noqa: F401  (the fixture)

POSTDOC = PROXY_AGENTS["postdoc"]
NOW = "2026-12-22T10:00:00Z"


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def trial(
    rig,
    overrides=(),
    seed=0,
    outputs="same",
    cases=None,
    config=True,
    reported="read",
    shown=None,
):
    """Submit one trial of A-001 with ``overrides`` and give it what the lab keeps of a finished trial: a score record, the hash of one declared output file in ``result.json`` (``outputs``; None: no output) and, with ``config``, a ``config_reported.yaml`` that shows what the lab recorded and, besides, the dotted keys of ``shown`` (what the program wrote from its committed defaults)."""
    if (
        rig.sub.lab.lab.phase >= 2
    ):  # the lab's early review holds a batch on code no review covers (Q-REVIEW-1)
        cover(rig, rig.head)
    made = rig.sub.submit_trial(rig.p.agent, SubmitTrial(template="poisson", seeds=[seed], approach="A-001", overrides=list(overrides)))  # fmt: skip
    ident = made["trials"][0]["id"]
    folder = rig.sub.state_dir / "runs" / ident / "scores"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "v1.json").write_text(json.dumps({
        "trial": ident, "evaluator_version": "v1", "case_set": "sel-v1", "status": "ok", "invalid_reason": None,
        "failure": None, "detail": None, "cases": {c: {"rel_l2": v} for c, v in (cases or {"c1": 0.25}).items()}, "checks": {},
        "outputs": {"u.npy": digest(outputs)} if outputs else {}, "scored_at": NOW,
    }))  # fmt: skip
    kept = [{"path": "u.npy", "sha256": digest(outputs), "bytes": 8}] if outputs else []
    write_durable(rig.sub.state_dir / "runs" / ident / "result.json", rig.sub.dump_result(ident, exit_code=0, outputs=kept, reported=reported))  # fmt: skip
    if config:
        run, template = rig.sub.runs[ident], rig.sub.lab.templates["poisson"]
        written: dict = {}
        for key, value in [
            *(parse_override(o) for o in run.overrides),
            *(shown or {}).items(),
            (template.seed_key, run.seed),
            (template.steps_key, run.steps),
        ]:
            *path, leaf = key.removeprefix("+").split(".")
            reduce(lambda node, part: node.setdefault(part, {}), path, written)[
                leaf
            ] = value
        reported_config(rig, ident, yaml.safe_dump(written))
    return ident


def report(rig, trials, stage="screen", **change):
    """Call ``submit_report`` as the student; return the body."""
    fields = {"problem": "P-001", "approach": "A-001", "stage": stage, "proposed_verdict": "good", "claim": "it works", "trial_ids": trials, "tables": {}, "summary": "short", **change}  # fmt: skip
    return rig.p.call(rig.p.agent, "submit_report", **fields)


@pytest.fixture
def rig(make_rig):  # noqa: F811
    """A phase 2 lab with checkers, a branch for the approach, no report yet, and ``evaluation.overfit_gap`` 0.7."""
    rig = make_rig(evaluation={**SUBMISSION_LAB["evaluation"], "overfit_gap": 0.7})
    [path] = glob_records(rig.p.notebook, Report)
    path.unlink()  # the rig's own RP-001: these tests make their own reports
    rig.sub.fetch = lambda agent, approach, bundle: (
        rig.head
    )  # a commit the mirror holds: a finding's audit is cloned at its trials' commit
    return rig


def skeptics(rig):
    """The skeptic agents the lab has assigned, by id."""
    return sorted(
        p.parent.name
        for p in (rig.sub.state_dir / "agents").glob("skeptic-*/assignment.json")
    )


def stored(rig, ident="RP-001"):
    return find_record(rig.p.notebook, Report, ident)[0]


def write_audit_as(rig, target, **changes):
    """Start the skeptic of ``target`` (made by the lab's step) and let it write its audit; return the audit's id."""
    agent_id = f"skeptic-{target}"
    rig.sessions.start(agent_id)
    got = rig.call(rig.agent(agent_id), "write_audit", **audit_fields(**changes))
    assert got["ok"], got
    rig.checkers.pool.shutdown(wait=True)  # the session's end, in its worker thread
    rig.checkers.pool = ThreadPoolExecutor(
        max_workers=2
    )  # for the next audit of the test
    return got["audit"]


def reported_config(rig, ident, text):
    path = rig.sub.state_dir / "runs" / ident / "config_reported.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def owed(rig):
    """The ids whose audit is owed and not written (reports, and released gap-flagged candidates)."""
    return [t.id for t in unaudited(rig.p.notebook, list_records(rig.p.notebook, Report), rig.p.tools.released_candidates())]  # fmt: skip


def kinds(rig, **kw):
    return sorted(f.check for f in stored(rig, **kw).check_findings)


# ------------------------------------------------------------------------------------------ the triggers


def test_a_report_owes_one_audit_and_the_next_step_starts_exactly_one(rig):
    a, b = trial(rig, ["optim.lr=0.01"]), trial(rig, ["optim.lr=0.1"], outputs="other")
    assert report(rig, [a, b], swept=["optim.lr"])["ok"]
    assert stored(rig).audit is None and owed(rig) == ["RP-001"] and skeptics(rig) == []
    rig.checkers.step(), rig.checkers.step()
    assert skeptics(rig) == ["skeptic-RP-001"]
    assignment = rig.checkers.assignment("skeptic-RP-001")
    assert (assignment.target, assignment.kind, assignment.inputs, assignment.problem) == ("RP-001", "report", ["RP-001", a, b], "P-001")  # fmt: skip
    assert assignment.detail == {
        "author": "student1-g1",
        "commit": rig.head,
    }  # the approach branch's head
    assert write_audit_as(rig, "RP-001") == "AU-001"
    assert (
        owed(rig) == []
    )  # the audit is owed until its record exists, and nothing else is stored
    rig.checkers.step()
    assert skeptics(rig) == ["skeptic-RP-001"]
    c = trial(rig, ["optim.lr=0.5"], outputs="third")
    assert report(rig, [a, c], stage="full", swept=["optim.lr"])["ok"]
    rig.checkers.step()
    assert skeptics(rig) == ["skeptic-RP-001", "skeptic-RP-002"]  # one per report


def test_a_failed_start_loses_no_audit_and_the_next_step_repeats_it(rig, monkeypatch):
    a, b = trial(rig, ["optim.lr=0.01"]), trial(rig, ["optim.lr=0.1"], outputs="other")
    report(rig, [a, b], swept=["optim.lr"])
    real = rig.sessions.create
    monkeypatch.setattr(
        rig.sessions,
        "create",
        lambda *x, **y: (_ for _ in ()).throw(OSError("clone failed")),
    )
    rig.checkers.step()
    assert skeptics(rig) == [] and owed(rig) == ["RP-001"]
    monkeypatch.setattr(rig.sessions, "create", real)
    rig.checkers.step()
    assert skeptics(rig) == ["skeptic-RP-001"]


def test_an_audit_the_server_cannot_register_tells_the_owner_once_and_is_cloned_at_the_head_of_the_retry(
    rig, lab
):
    """D-192: the registry was full, no skeptic could start, and nothing said so; the retry's clone must not keep the first try's commit."""
    a, b = trial(rig, ["optim.lr=0.01"]), trial(rig, ["optim.lr=0.1"], outputs="other")
    report(rig, [a, b], swept=["optim.lr"])
    lab.max_agents = len(lab.registry)  # the server's cap is reached
    rig.checkers.step(), rig.checkers.step(), rig.checkers.step()
    assert skeptics(rig) == [] and owed(rig) == ["RP-001"]
    [event] = rig.events("audit.start_failed")
    assert event["subject"] == "RP-001" and event["data"] == {} and "429" in event["summary"]  # fmt: skip
    assert rig.events("audit.refused") == []
    git(rig.project, "commit", "-q", "--allow-empty", "-m", "later"), git(rig.project, "push", "-q", rig.p.root / "mirror.git", "HEAD:refs/heads/idea/1")  # fmt: skip  # the branch moves on while the audit waits
    newer = git(rig.project, "rev-parse", "HEAD")
    lab.max_agents = 64
    rig.checkers.step(), rig.checkers.step()
    assert skeptics(rig) == ["skeptic-RP-001"] and len(rig.events("audit.start_failed")) == 1  # fmt: skip
    assert rig.checkers.assignment("skeptic-RP-001").detail["commit"] == newer == git(rig.p.root / "agents" / "skeptic-RP-001" / "clone", "rev-parse", "HEAD")  # fmt: skip


def test_a_key_finding_starts_its_audit_through_the_one_call_package_e_uses(rig):
    a, b = trial(rig, ["optim.lr=0.01"]), trial(rig, ["optim.lr=0.1"], outputs="other")
    finding = Finding(id="F-0001", originator="student1-g1", created_at=NOW, problems=["P-001"], claim="c", category="method_works", key=True, evidence_trial_ids=[a, b])  # fmt: skip
    assert rig.checkers.audit(finding) == "skeptic-F-0001"
    assignment = rig.checkers.assignment("skeptic-F-0001")
    assert (assignment.kind, assignment.inputs, assignment.detail["commit"]) == ("finding", ["F-0001", a, b], rig.sub.runs[b].commit)  # fmt: skip
    with pytest.raises(ValueError, match="has a checker already"):
        rig.checkers.audit(finding)  # one audit per target
    assert skeptics(rig) == ["skeptic-F-0001"]


def make_candidate(rig, number=1, released=True, **fields):
    """Write a judged candidate with trials ``trials`` and, with ``released``, its ``acceptance`` entry; return the record."""
    record = Candidate(**{
        "id": f"C-P-001-{number:02d}", "problem": "P-001", "number": number, "nominated_at": NOW, "level": 0.01, "commit": rig.head,
        "approach": "A-001", "trials": [], "best_trials": [], "review": "placeholder", "challenger_runs": ["H-000001"], "best_runs": ["H-000002"],
        "verdict": "accepted", "rounded_full_score": -1.0, "evaluated_at": NOW, **fields,
    })  # fmt: skip
    path = rig.p.tools.candidate_dir / "P-001" / f"{record.id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(record.model_dump_json())
    if released:
        append_decision(rig.p.decisions, kind="acceptance", by="lab_manager", target=record.id, value={"verdict": record.verdict, "rounded_full_score": record.rounded_full_score})  # fmt: skip
    return record


def test_a_gap_flagged_candidate_starts_one_audit_and_an_unflagged_one_none(rig):
    a, b = trial(rig, cases={"c1": 0.2, "c2": 0.4}), trial(rig, cases={"c1": 0.1})
    make_candidate(rig, 1, trials=[a, b], released=False)
    make_candidate(
        rig, 2, trials=[a, b], released=False, rounded_full_score=-2.0
    )  # -2.0 - (-1.7533) < 0: no gap
    rig.checkers.step()
    assert skeptics(rig) == []  # unreleased: no audit, whatever the record says
    rig.p.tools.step()  # the release: the one place the flag is set
    rig.checkers.step(), rig.checkers.step()
    assert skeptics(rig) == ["skeptic-C-P-001-01"]
    assignment = rig.checkers.assignment("skeptic-C-P-001-01")
    assert (assignment.target, assignment.kind, assignment.inputs, assignment.detail) == ("C-P-001-01", "candidate", ["C-P-001-01", a, b], {"author": "student1-g1", "commit": rig.head})  # fmt: skip
    assert write_audit_as(rig, "C-P-001-01") == "AU-001"
    assert list_records(rig.p.notebook, Audit)[0].target == "C-P-001-01"


def test_an_audit_never_starts_before_the_verdict_is_released(rig):
    a = trial(rig, cases={"c1": 0.1})
    make_candidate(
        rig, 1, trials=[a], released=False, gap_flag=True
    )  # a flag in the record, no ``acceptance`` entry yet
    rig.checkers.step()
    assert skeptics(rig) == []
    append_decision(rig.p.decisions, kind="acceptance", by="lab_manager", target="C-P-001-01", value={"verdict": "accepted", "rounded_full_score": -1.0})  # fmt: skip
    rig.checkers.step()
    assert skeptics(rig) == ["skeptic-C-P-001-01"]


def test_an_audit_the_lab_wrote_at_a_limit_also_ends_the_owed_audit(rig):
    a, b = trial(rig, ["optim.lr=0.01"]), trial(rig, ["optim.lr=0.1"], outputs="other")
    report(rig, [a, b], swept=["optim.lr"])
    rig.checkers.step()
    rig.checkers.write_limit_record(
        "skeptic-RP-001", rig.checkers.assignment("skeptic-RP-001")
    )
    audit = list_records(rig.p.notebook, Audit)[0]
    assert (audit.originator, audit.verdict, audit.target, owed(rig)) == (
        "lab_manager",
        "concerns",
        "RP-001",
        [],
    )


# ------------------------------------------------------------------------------------------ the config check


def test_a_swept_key_no_trial_varied_fails_the_config_check_and_a_varied_one_passes(
    rig,
):
    a, b = trial(rig, ["optim.lr=0.01"]), trial(rig, ["optim.lr=0.1"], outputs="other")
    got = report(
        rig, [a, b], swept=["optim.lr", "model.width"]
    )  # no trial sets model.width
    assert got["checks"] == "failed"
    assert [(f["check"], f["key"]) for f in got["check_findings"]] == [
        ("not_varied", "model.width")
    ]
    record = stored(rig)
    assert (record.checks, record.swept) == ("failed", ["optim.lr", "model.width"])
    assert record.check_findings[0].detail.startswith(
        "no two of the report's trials differ in model.width"
    )
    ok = report(rig, [a, b], stage="full", swept=["optim.lr"])
    assert (ok["checks"], ok["check_findings"]) == ("passed", [])


def test_a_report_that_sweeps_nothing_passes_and_one_trial_cannot_sweep(rig):
    a = trial(rig, ["optim.lr=0.01"])
    assert report(rig, [a])["checks"] == "passed"
    assert report(rig, [a], stage="full", swept=["optim.lr"])["checks"] == "failed"


def test_the_seed_and_a_key_one_trial_leaves_unset_count_as_values_the_lab_recorded(
    rig,
):
    a, b = trial(rig, seed=0, outputs="x"), trial(rig, seed=1, outputs="y")
    assert report(rig, [a, b], swept=["seed"])["checks"] == "passed"
    c, d = (
        trial(rig, ["optim.lr=0.01"], outputs="p"),
        trial(rig, outputs="q"),
    )  # the default against a set value
    assert report(rig, [c, d], stage="full", swept=["optim.lr"])["checks"] == "passed"


def test_differing_outputs_never_clear_a_key_the_lab_records_as_not_varied(rig):
    a, b = (
        trial(rig, ["optim.lr=0.01"], outputs="one"),
        trial(rig, ["optim.lr=0.01"], outputs="two"),
    )  # the same value, outputs that differ
    assert kinds_of(report(rig, [a, b], swept=["optim.lr"])) == ["not_varied"]


def kinds_of(got):
    return sorted(f["check"] for f in got["check_findings"])


def test_identical_declared_outputs_across_the_swept_values_flag_no_effect(rig):
    a, b, c = (
        trial(rig, ["optim.lr=0.01"]),
        trial(rig, ["optim.lr=0.1"]),
        trial(rig, ["optim.lr=1.0"], outputs="other"),
    )  # a and b: the same hash
    got = report(rig, [a, b, c], swept=["optim.lr"])
    assert (got["checks"], kinds_of(got)) == ("failed", ["no_effect"])
    assert "identical output files" in got["check_findings"][0]["detail"]
    assert (
        report(rig, [a, c], stage="full", swept=["optim.lr"])["checks"] == "passed"
    )  # the pair that differs says nothing against the key


def test_only_the_outputs_of_result_json_are_read_for_no_effect(rig):
    a, b = (
        trial(rig, ["optim.lr=0.01"]),
        trial(rig, ["optim.lr=0.1"]),
    )  # one output hash
    for i, t in enumerate((a, b)):  # the timings differ, as result.json's do
        write_durable(rig.sub.state_dir / "runs" / t / "result.json", rig.sub.dump_result(t, started_at=f"2026-12-22T10:0{i}:00Z"))  # fmt: skip
    assert kinds_of(report(rig, [a, b], swept=["optim.lr"])) == ["no_effect"]
    c = trial(rig, ["optim.lr=0.5"], outputs="other")
    write_durable(rig.sub.state_dir / "runs" / c / "result.json", rig.sub.dump_result(c, started_at="2026-12-22T10:00:00Z"))  # the same timings as a's, other output  # fmt: skip
    assert kinds_of(report(rig, [a, c], stage="full", swept=["optim.lr"])) == []


@pytest.mark.parametrize(
    "second",
    [
        {"overrides": ["optim.lr=0.1", "model.width=16"]},
        {"overrides": ["optim.lr=0.1"], "seed": 1},
    ],
)
def test_no_effect_needs_trials_that_differ_only_in_the_key_and_have_outputs(
    rig, second
):
    a = trial(
        rig,
        ["optim.lr=0.01", "model.width=8"]
        if "model.width=16" in second["overrides"]
        else ["optim.lr=0.01"],
    )
    b = trial(rig, **second)
    assert kinds_of(report(rig, [a, b], swept=["optim.lr"])) == []


def test_trials_of_two_commits_are_not_compared_for_no_effect(rig):
    a = trial(rig, ["optim.lr=0.01"])
    rig.sub.fetch = lambda agent, approach, bundle: rig.base
    b = trial(rig, ["optim.lr=0.1"])
    assert rig.sub.runs[a].commit != rig.sub.runs[b].commit
    assert kinds_of(report(rig, [a, b], swept=["optim.lr"])) == []


def test_a_reported_configuration_that_disagrees_with_the_overrides_is_config_mismatch_and_never_makes_a_key_varied(
    rig,
):
    a, b = (
        trial(rig, ["optim.lr=0.01"], outputs="x"),
        trial(rig, ["optim.lr=0.01"], outputs="y"),
    )
    reported_config(rig, a, "optim:\n  lr: 0.01\n")
    reported_config(
        rig, b, "optim:\n  lr: 0.1\n"
    )  # the trial says it ran with another value: the lab recorded 0.01 for both
    got = report(rig, [a, b], swept=["optim.lr"])
    assert (got["checks"], kinds_of(got)) == (
        "failed",
        ["config_mismatch", "not_varied"],
    )
    assert [f["detail"] for f in got["check_findings"] if f["check"] == "config_mismatch"] == [f"the reported configuration of {b} is absent or does not show the value the lab recorded for optim.lr"]  # fmt: skip


@pytest.mark.parametrize(
    "text, found",
    [
        ("optim:\n  lr: 0.01\n", []),  # agrees
        ("optim:\n  lr: 0.5\n", ["config_mismatch"]),
        ("model:\n  width: 8\n", ["config_mismatch"]),  # the key is not there
        ("a: &x [1]\nb: *x\n", ["config_mismatch"]),  # an alias is never expanded
        ("optim: [unclosed", ["config_mismatch"]),
        ("- optim\n", ["config_mismatch"]),
        (
            "optim:\n  lr: 0.01\n" + "#" * (1 << 20),
            ["config_mismatch"],
        ),  # over the 1 MiB cap
        (
            None,
            ["config_mismatch"],
        ),  # no file: the trial's out/.hydra/config.yaml was absent when it ended
    ],
)
def test_the_reported_configuration_is_read_safely_and_an_absent_file_is_a_mismatch(
    rig, text, found
):
    a, b = (
        trial(rig, ["optim.lr=0.01"], outputs="x"),
        trial(rig, ["optim.lr=0.1"], outputs="y"),
    )
    if text is None:
        (rig.sub.state_dir / "runs" / a / "config_reported.yaml").unlink()
    else:
        reported_config(rig, a, text)
    assert kinds_of(report(rig, [a, b], swept=["optim.lr"])) == found


# ------------------------------------------------------------------------------------------ the config check reads a committed default (D-211)

CONF = "defaults: [_self_]\nseed: 0\ntrainer: {{steps: 1}}\noptim: {{lr: 0.001, weight_decay: {wd}}}\n"


@pytest.fixture
def conf_rig(make_rig):  # noqa: F811
    """The ``rig`` with a template that names its Hydra file, ``conf/config.yaml``."""
    rig = make_rig(evaluation={**SUBMISSION_LAB["evaluation"], "overfit_gap": 0.7}, templates={"poisson": {**CHEAP["poisson"], "config": "conf/config.yaml"}})  # fmt: skip
    [path] = glob_records(rig.p.notebook, Report)
    path.unlink()
    return rig


def conf_commit(rig, wd=None, files=None):
    """Commit ``conf/`` (the file ``CONF`` with ``weight_decay`` ``wd``, or ``files``) on ``idea/1``, cover it by a review and make it the commit the next fetch brings; return its sha."""
    project = rig.p.root / "project"
    for name, text in (files or {"conf/config.yaml": CONF.format(wd=wd)}).items():
        (project / name).parent.mkdir(parents=True, exist_ok=True)
        (project / name).write_text(text)
    (
        git(project, "add", "-A"),
        git(project, "commit", "-qm", f"conf {wd}", "--allow-empty"),
    )
    sha = git(project, "rev-parse", "HEAD")
    git(
        project,
        "push",
        "-q",
        "-f",
        rig.p.root / "mirror.git",
        f"{sha}:refs/heads/idea/1",
    )  # the mirror a review clones from
    cover(rig, sha)
    rig.sub.fetch = lambda *a: sha
    return sha


def conf_trial(rig, wd=None, files=None, overrides=(), **kw):
    """Commit ``conf/`` (:func:`conf_commit`) and submit a trial of that commit whose program wrote ``wd`` (``kw``: see :func:`trial`)."""
    conf_commit(rig, wd, files)
    return trial(
        rig,
        overrides,
        shown={
            **({"optim.weight_decay": wd} if wd is not None else {}),
            **kw.pop("shown", {}),
        },
        **kw,
    )


def test_a_key_set_by_committed_defaults_alone_is_varied_when_the_composed_values_differ(
    conf_rig,
):
    a, b = conf_trial(conf_rig, 0.0), conf_trial(conf_rig, 1e-4)
    got = report(conf_rig, [a, b], swept=["optim.weight_decay"])
    assert (got["checks"], got["check_findings"]) == ("passed", [])


def test_a_key_with_one_committed_default_in_every_trial_is_not_varied(conf_rig):
    a, b = conf_trial(conf_rig, 0.0), conf_trial(conf_rig, 0.0)
    assert kinds_of(report(conf_rig, [a, b], swept=["optim.weight_decay"])) == [
        "not_varied"
    ]


def test_without_a_config_in_the_template_a_committed_default_is_not_read(rig):
    project = rig.p.root / "project"
    shas = []
    for wd in (0.0, 1e-4):
        (project / "conf").mkdir(exist_ok=True)
        (project / "conf/config.yaml").write_text(CONF.format(wd=wd))
        git(project, "add", "-A"), git(project, "commit", "-qm", "conf")
        shas.append(git(project, "rev-parse", "HEAD"))
        git(
            project,
            "push",
            "-q",
            "-f",
            rig.p.root / "mirror.git",
            f"{shas[-1]}:refs/heads/idea/1",
        )
    cover(rig, *shas)
    ids = []
    for sha, wd in zip(shas, (0.0, 1e-4), strict=True):
        rig.sub.fetch = lambda *a, sha=sha: sha
        ids.append(trial(rig, shown={"optim.weight_decay": wd}))
    got = report(rig, ids, swept=["optim.weight_decay"])
    assert kinds_of(got) == [
        "not_varied"
    ]  # the lab records no value for the key: today's behavior


def test_a_reported_configuration_that_disagrees_with_the_composed_default_is_config_mismatch(
    conf_rig,
):
    a, b = conf_trial(conf_rig, 0.0), conf_trial(conf_rig, 1e-4)
    reported_config(
        conf_rig, b, "seed: 0\ntrainer:\n  steps: 1\noptim:\n  weight_decay: 0.0\n"
    )  # the program says 0.0, the commit says 1e-4
    got = report(conf_rig, [a, b], swept=["optim.weight_decay"])
    assert (
        kinds_of(got) == ["config_mismatch"] and b in got["check_findings"][0]["detail"]
    )


@pytest.mark.parametrize(
    "files",
    [
        {"conf/config.yaml": "optim: &x {lr: 1}\nother: *x\n"},  # an alias
        {"conf/config.yaml": "defaults: [missing]\n"},  # a group that is not there
        {"unrelated.txt": "the folder holds no YAML at this commit"},
    ],
    ids=["alias", "missing-default", "no-folder"],
)
def test_a_configuration_the_lab_cannot_compose_is_config_unread_with_the_labs_own_reason_and_never_a_crash(
    conf_rig, files
):
    a = conf_trial(conf_rig, 0.0)
    project = conf_rig.p.root / "project"
    if "unrelated.txt" in files:
        git(project, "rm", "-rq", "conf")
    b = conf_trial(conf_rig, files=files)
    got = report(conf_rig, [a, b], swept=["optim.weight_decay"])
    unread = [f for f in got["check_findings"] if f["check"] == "config_unread"]
    assert got["checks"] == "failed" and [f["key"] for f in unread] == [
        "optim.weight_decay"
    ]
    assert (
        f"the value of optim.weight_decay is not known for {b}: the configuration the lab composes from conf/config.yaml at its commit gives no usable value ("
        in unread[0]["detail"]
    )
    assert "Traceback" not in unread[0]["detail"]


def test_an_override_still_decides_the_value_where_it_sets_the_key(conf_rig):
    a, b = (
        conf_trial(conf_rig, 0.0, overrides=["optim.lr=0.01"]),
        conf_trial(conf_rig, 1e-4, shown={"optim.lr": 0.001}),
    )
    assert (
        kinds_of(report(conf_rig, [a, b], swept=["optim.lr"])) == []
    )  # 0.01 by override, 0.001 by the committed default
    c, d = (
        conf_trial(conf_rig, 0.0, overrides=["optim.lr=0.01"]),
        conf_trial(conf_rig, 1e-4, overrides=["optim.lr=0.01"]),
    )
    assert kinds_of(report(conf_rig, [c, d], stage="full", swept=["optim.lr"])) == [
        "not_varied"
    ]


def test_a_composed_interpolation_is_unknown_and_never_compared_as_text(conf_rig):
    """D-211 review, M4: ``weight_decay: ${zero}`` is not 0.0 as text, so a trial that holds it must not count as varied or as the same."""
    a = conf_trial(conf_rig, 0.0)
    b = conf_trial(conf_rig, files={"conf/config.yaml": "seed: 0\ntrainer: {steps: 1}\nzero: 0.0\noptim: {lr: 0.001, weight_decay: '${zero}'}\n"})  # fmt: skip
    got = report(conf_rig, [a, b], swept=["optim.weight_decay"])
    assert (
        kinds_of(got) == ["config_unread"]
        and "an interpolation, which the lab does not resolve"
        in got["check_findings"][0]["detail"]
    )


def test_a_trial_with_an_unknown_value_leaves_not_varied_alone_whether_all_or_some_trials_are_unknown(
    conf_rig,
):
    """D-211 review, L1: ``config_unread`` already fails the report, and ``not_varied`` over the known trials alone would be a claim about the others."""
    alias = {"conf/config.yaml": "optim: &x {lr: 1}\nother: *x\n"}
    a, b = conf_trial(conf_rig, 0.0), conf_trial(conf_rig, 0.0)
    c = conf_trial(conf_rig, files=alias)
    assert kinds_of(report(conf_rig, [a, b, c], swept=["optim.weight_decay"])) == [
        "config_unread"
    ]  # some unknown: the two known are the same, yet not_varied waits
    d, e = conf_trial(conf_rig, files=alias), conf_trial(conf_rig, files={"conf/config.yaml": "optim: &y {lr: 1}\nother: *y\n"})  # fmt: skip
    assert kinds_of(
        report(conf_rig, [d, e], stage="full", swept=["optim.weight_decay"])
    ) == ["config_unread", "config_unread"]  # all unknown


def test_trials_that_share_a_commit_and_overrides_are_composed_once_under_a_deadline_that_grows_with_the_items(
    conf_rig, monkeypatch
):
    """D-211 re-review, M-a: one item for each distinct (commit, config, overrides), and ``min(30, 10 + 0.5 * items)`` seconds."""
    a = conf_trial(conf_rig, 0.0)
    b = trial(
        conf_rig, seed=1, shown={"optim.weight_decay": 0.0}
    )  # the same commit; the seed differs: another item
    c = trial(conf_rig, shown={"optim.weight_decay": 0.0})  # the same as a: no new item
    d = conf_trial(conf_rig, 1e-4)
    asked, real = [], rread.Child
    monkeypatch.setattr(
        rread,
        "Child",
        lambda request, timeout, **kw: (
            asked.append((request, timeout)) or real(request, timeout, **kw)
        ),
    )
    got = report(conf_rig, [a, b, c, d], swept=["optim.weight_decay"])
    [(request, timeout)] = asked
    assert [i["trial"] for i in request["items"]] == [
        a,
        b,
        d,
    ] and timeout == 10 + 0.5 * 3
    assert kinds_of(got) == [] and got["checks"] == "passed"


def test_a_compose_child_that_fails_is_logged_and_every_unset_key_is_unread(
    conf_rig, monkeypatch, caplog
):
    """D-211 review, M3: a child that exits with an error and no line costs ``config_unread``, and its standard error reaches the log."""
    a, b = conf_trial(conf_rig, 0.0), conf_trial(conf_rig, 1e-4)
    monkeypatch.setattr(
        rread,
        "CHILD",
        [sys.executable, "-I", "-c", "import sys; sys.exit('no hydra here')"],
    )
    got = report(conf_rig, [a, b], swept=["optim.weight_decay"])
    assert (
        kinds_of(got) == ["config_unread", "config_unread"]
        and "no hydra here" in caplog.text
    )


# ------------------------------------------------------------------------------------------ overrides that do not compose (D-213)


def submit(rig, *overrides, comparison=False):
    """Call ``submit_trial`` as the student, in process; return its answer (a refusal raises)."""
    return rig.sub.submit_trial(rig.p.agent, SubmitTrial(template="poisson", seeds=[0], approach="A-001", overrides=list(overrides), comparison=comparison))  # fmt: skip


def test_an_override_of_a_key_the_commit_lacks_is_refused_before_any_trial_exists(
    conf_rig,
):
    """D-213: ``model.width`` is overridable but not in the committed configuration, so Hydra would fail every trial."""
    sha, log = conf_commit(conf_rig, 0.0), conf_rig.p.events.path
    before = (
        log.read_text() if log.exists() else "",
        list(conf_rig.sub.runs),
        dict(conf_rig.sub.reservations),
    )  # the rig holds a run of its own
    with pytest.raises(Refusal) as refused:
        submit(conf_rig, "model.width=8")
    assert refused.value.code == "invalid" and "model.width" in refused.value.reason
    assert (
        sha[:12] in refused.value.reason and "conf/config.yaml" in refused.value.reason
    )
    assert (
        "+" not in refused.value.reason
    )  # Hydra's second line suggests ``+key``, which a student may not use
    assert (
        log.read_text() if log.exists() else "",
        list(conf_rig.sub.runs),
        dict(conf_rig.sub.reservations),
    ) == before


def test_the_same_override_at_a_commit_that_defines_the_key_is_accepted(conf_rig):
    conf_commit(
        conf_rig,
        files={"conf/config.yaml": CONF.format(wd=0.0) + "model: {width: 4}\n"},
    )
    assert len(submit(conf_rig, "model.width=8", "optim.lr=0.5")["trials"]) == 1


def test_no_compose_child_starts_without_a_config_or_without_overrides(
    conf_rig, rig, monkeypatch
):
    def refuse(*args, **kw):
        raise AssertionError("a compose child started")

    monkeypatch.setattr(rread, "Child", refuse)
    trial(rig, ["optim.lr=0.5"])  # the template names no ``config``
    conf_commit(conf_rig, 0.0)
    assert (
        len(submit(conf_rig)["trials"]) == 1
    )  # no override: nothing the call's own overrides could break (a comparison batch takes none)


@pytest.mark.parametrize(
    "child",
    [
        "import sys; sys.exit('no hydra here')",
        "import time; time.sleep(30)",
        f"import json; print(json.dumps({{'trial': 'with', 'error': {rread.COMPOSE_NO_HYDRA!r}}}))",
        f"import json; print(json.dumps({{'trial': 'with', 'error': {rread.COMPOSE_HYDRA!r}, 'detail': 'x', 'option_missing': True}})); print(json.dumps({{'trial': 'without', 'values': {{}}}}))",
    ],
    ids=[
        "child crashes",
        "child times out",
        "no Hydra",
        "a group option the child cannot find (ConfigStore, search path)",
    ],
)
def test_a_check_that_cannot_run_does_not_block_the_call(conf_rig, monkeypatch, child):
    conf_commit(conf_rig, 0.0)
    monkeypatch.setattr(rread, "CHILD", [sys.executable, "-I", "-c", child])
    monkeypatch.setattr(
        rread, "COMPOSE_BASE_S", 0.5
    )  # a deadline far below the sleeping child's 30 s
    assert len(submit(conf_rig, "model.width=8")["trials"]) == 1


def test_a_base_configuration_that_fails_on_its_own_does_not_block_the_call(conf_rig):
    conf_commit(
        conf_rig,
        files={
            "conf/config.yaml": "defaults:\n  - missing_group: none\n  - _self_\nseed: 0\n"
        },
    )
    assert (
        len(submit(conf_rig, "model.width=8")["trials"]) == 1
    )  # Hydra fails with and without the override: not the override's fault


# ------------------------------------------------------------------------------------------ the number check


@pytest.mark.parametrize("field", ["claim", "summary"])
@pytest.mark.parametrize(
    "text",
    ["the error falls by 0.93", "tenfold at 1e-3", "2nd order", "x0.93", "L2 \u0663"],
)
def test_a_typed_digit_in_the_claim_or_the_summary_is_refused_from_phase_two(
    rig, field, text
):
    a = trial(rig)
    got = report(rig, [a], **{field: text})
    assert (
        got["ok"] is False
        and got["code"] == "invalid"
        and "claim and the summary" in got["reason"]
        and "digit outside" in got["reason"]
    )
    assert list_records(rig.p.notebook, Report) == []


@pytest.mark.parametrize(
    "text",
    [
        "L2 error of poisson1d in float32 on an A100",
        "see {{T-000001:rel_l2}} and A-001",
        "it works",
    ],
)
def test_names_ids_and_placeholders_are_not_typed_digits(rig, text):
    a = trial(rig)
    assert report(rig, [a], claim=text.replace("T-000001", a).replace("{{" + "T-000001", "{{" + a))["ok"]  # fmt: skip


def test_at_phase_one_a_report_is_as_it_was(make_rig):  # noqa: F811
    rig = make_rig(phase=1)
    [path] = glob_records(rig.p.notebook, Report)
    path.unlink()
    a = trial(rig)
    got = report(rig, [a], claim="the error falls by 0.93", swept=["optim.lr"])
    assert got == {"ok": True, "report": "RP-001", "request": "R-0001"}
    record = stored(rig)
    assert (record.checks, record.audit, record.check_findings) == (
        "placeholder",
        "placeholder",
        [],
    )
    rig.checkers.step()
    assert skeptics(rig) == []
    marked = rig.p.call(
        POSTDOC, "record_verdict", report="RP-001", accept=True, verdict="good"
    )
    assert marked["ok"] and marked["mark"] == "accepted_by_postdoc"
    assert rig.events("report.accepted_by_postdoc")[0]["data"] == {
        "stage": "screen",
        "problem": "P-001",
    }
    assert rig.events("report.accepted_by_postdoc")[0]["summary"].endswith("(good; audit none yet)")  # fmt: skip


# ------------------------------------------------------------------------------------------ record_verdict


def accept(rig, ident="RP-001"):
    """Ask the postdoc to accept the report, whose trial and candidate commits a passed review covers first: these tests are about audits."""
    r = stored(rig, ident)
    cover(rig, *{rig.sub.runs[t].commit for t in r.trial_ids}, *{c.commit for c in rig.p.tools.candidates(r.problem) if c.id in r.candidates})  # fmt: skip
    return rig.p.call(
        POSTDOC, "record_verdict", report=ident, accept=True, verdict="good"
    )


def test_a_failed_check_blocks_acceptance_but_never_a_return(rig):
    a = trial(rig, ["optim.lr=0.01"])
    report(rig, [a], swept=["optim.lr"])
    rig.checkers.step()
    write_audit_as(rig, "RP-001")  # the audit exists: only the checks block
    refusal = accept(rig)
    assert (
        refusal["ok"] is False
        and refusal["code"] == "checks_failed"
        and "not_varied of optim.lr" in refusal["reason"]
    )
    assert [d for d in read_decisions(rig.p.decisions.path) if d.kind == "mark"] == []
    returned = rig.p.call(
        POSTDOC,
        "record_verdict",
        report="RP-001",
        accept=False,
        reason="the key never varied",
    )
    assert returned["ok"] and returned["mark"] == "returned_by_postdoc"


def test_acceptance_waits_for_the_audit_and_a_failed_audit_does_not_block_it(rig):
    a, b = trial(rig, ["optim.lr=0.01"]), trial(rig, ["optim.lr=0.1"], outputs="other")
    report(rig, [a, b], swept=["optim.lr"])
    refusal = accept(rig)
    assert refusal["code"] == "audit_pending" and "not written yet" in refusal["reason"]
    assert refusal["reason"].startswith(
        "RP-001 cannot be accepted"
    )  # D-208: the report is in the repeat key
    rig.checkers.step()
    assert accept(rig)["code"] == "audit_pending"  # started is not written
    write_audit_as(rig, "RP-001", verdict="fail")
    got = accept(rig)
    assert got["ok"] and got["mark"] == "accepted_by_postdoc"
    [event] = rig.events("report.accepted_by_postdoc")
    assert event["data"] == {
        "stage": "screen",
        "problem": "P-001",
        "audit_failed": True,
    }
    assert event["summary"] == "RP-001 was accepted by the postdoc (good; audit fail)"


def test_a_passed_audit_makes_the_event_ordinary_and_a_failed_audit_makes_it_urgent(
    rig,
    env,  # noqa: F811
):
    a, b = trial(rig, ["optim.lr=0.01"]), trial(rig, ["optim.lr=0.1"], outputs="other")
    for stage, verdict in (("screen", "pass"), ("full", "fail")):
        report(rig, [a, b], stage=stage, swept=["optim.lr"])
        rig.checkers.step()
        write_audit_as(rig, f"RP-00{1 if stage == 'screen' else 2}", verdict=verdict)
        assert accept(rig, f"RP-00{1 if stage == 'screen' else 2}")["ok"]
    ordinary, urgent = rig.events("report.accepted_by_postdoc")
    assert ordinary["summary"].endswith("(good; audit pass)") and urgent["summary"].endswith("(good; audit fail)")  # fmt: skip
    p = env.pinger()
    assert p.route(
        mk("report.accepted_by_postdoc", "RP-001", data=ordinary["data"])
    ).channels == ["slack"]
    assert p.route(
        mk("report.accepted_by_postdoc", "RP-002", data=urgent["data"])
    ).channels == ["slack", "email"]


def test_both_blocks_are_checked_and_the_failed_check_is_named_first(rig):
    a = trial(rig, ["optim.lr=0.01"])
    report(rig, [a], swept=["optim.lr"])
    assert accept(rig)["code"] == "checks_failed"  # the audit is pending as well


# ------------------------------------------------------------------------------------------ /needs


def test_needs_lists_a_failed_audit_first_then_concerns_with_each_audit_and_the_checks_beside_it(
    tmp_path,
):
    lab = make_phase1(
        tmp_path, lab_changes={"lab": {**SUBMISSION_LAB["lab"], "phase": 2}}
    )
    plan = {
        "RP-001": ("pass", []),
        "RP-002": ("fail", []),
        "RP-003": ("concerns", []),
        "RP-004": (None, []),
        "RP-005": (None, ["C-P-001-01"]),
    }
    for ident, (verdict, candidates) in plan.items():
        lab.write_report(ident, candidates=candidates, claim=f"claim of {ident}", **({"checks": "failed", "check_findings": [{"check": "no_effect", "key": "optim.lr", "detail": "identical output files"}]} if ident == "RP-004" else {}))  # fmt: skip
        report_, body = find_record(lab.notebook, Report, ident)
        append_decision(lab.decisions, kind="mark", by="postdoc", target=ident, value="accepted_by_postdoc", verdict="good", record_sha256=record_sha256(report_, body))  # fmt: skip
        if verdict:
            write_record(lab.notebook, Audit(id=f"AU-00{ident[-1]}", originator=f"skeptic-{ident}", created_at=NOW, method_vs_code=f"text of {ident}", config_check="c", verdict=verdict, target=ident, skeptic=f"skeptic-{ident}"), "body")  # fmt: skip
    write_record(lab.notebook, Audit(id="AU-006", originator="skeptic-C-P-001-01", created_at=NOW, method_vs_code="text of the candidate", config_check="c", verdict="fail", target="C-P-001-01", skeptic="skeptic-C-P-001-01"), "body")  # fmt: skip
    rig = Rig(tmp_path, lab=lab)
    assert rig.login().status_code == 303
    page = rig.get("/needs").text
    order = [
        page.index(f"<h3>{ident} ")
        for ident in ("RP-002", "RP-005", "RP-003", "RP-001", "RP-004")
    ]
    assert (
        order == sorted(order)
    )  # a failed audit (RP-002; RP-005's is the candidate's, shown beside it), concerns, then the rest in notebook order
    assert (
        "Audit AU-006 of C-P-001-01: <strong>fail</strong>" in page
        and "Audit AU-002 of RP-002: <strong>fail</strong>" in page
    )
    assert (
        "text of RP-002" in page
        and "written by skeptic-RP-002, not checked by the lab" in page
    )
    assert (
        "<strong>failed</strong></p><ul><li>no_effect of optim.lr: identical output files</li>"
        in page
    )


# ------------------------------------------------------------------------------------------ the adversarial review's rulings


def test_a_crash_inside_the_clone_leaves_an_assignment_and_the_next_step_starts_the_session_once(
    rig, monkeypatch
):
    a, b = trial(rig, ["optim.lr=0.01"]), trial(rig, ["optim.lr=0.1"], outputs="other")
    report(rig, [a, b], swept=["optim.lr"])
    real = rig.sessions.create
    monkeypatch.setattr(
        rig.sessions, "create", lambda *x, **y: None
    )  # killed in the clone: no session record
    rig.checkers.step()
    monkeypatch.setattr(rig.sessions, "create", real)
    rig.checkers.step(), rig.checkers.step()
    assert "skeptic-RP-001" in rig.sessions.load()[0] and skeptics(rig) == [
        "skeptic-RP-001"
    ]  # started, and not again


def test_a_report_of_an_approach_without_a_branch_is_audited_from_the_baseline_and_the_assignment_says_so(
    rig,
):
    git(rig.project, "checkout", "-q", "main"), git(rig.project, "branch", "-D", "idea/1")  # make_rig leaves idea/1 checked out (D-179)  # fmt: skip
    git(
        rig.p.root / "mirror.git", "branch", "-D", "idea/1"
    )  # the copy the audit reads (D-212)
    problem, text = find_record(rig.p.notebook, Problem, "P-001")
    write_record(
        rig.p.notebook, problem.model_copy(update={"baseline_commit": rig.base}), text
    )
    assert report(rig, [], proposed_verdict="bad")["ok"]
    rig.checkers.step(), rig.checkers.step()
    assignment = rig.checkers.assignment("skeptic-RP-001")
    baseline = rig.base
    assert (
        baseline
        and assignment.detail["commit"] == baseline
        and "baseline" in assignment.detail["clone_from"]
    )
    assert (
        rig.checkers.assignment_view(rig.agent("skeptic-RP-001"))["clone_from"]
        == assignment.detail["clone_from"]
    )


def test_the_audit_of_a_report_is_owed_until_an_audit_record_exists_and_a_failed_write_leaves_it_owed(
    rig, monkeypatch
):
    """Nothing about the audit is stored in the report: a failed ``write_audit`` changes no record, so the postdoc still cannot accept."""
    import autoresearch.checkers as module

    a, b = trial(rig, ["optim.lr=0.01"]), trial(rig, ["optim.lr=0.1"], outputs="other")
    report(rig, [a, b], swept=["optim.lr"])
    rig.checkers.step()
    before = stored(rig)
    cover(
        rig, rig.head
    )  # the reviewer writes its record before the failing write is patched in
    monkeypatch.setattr(
        module, "write_record", lambda *x: (_ for _ in ()).throw(OSError("disk full"))
    )
    rig.sessions.start("skeptic-RP-001")
    with pytest.raises(AssertionError, match="write_audit failed"):
        rig.call(rig.agent("skeptic-RP-001"), "write_audit", **audit_fields())
    assert stored(rig) == before and accept(rig)["code"] == "audit_pending"


@pytest.mark.parametrize(
    "recorded, reported, found",
    [
        ("optim.lr=1", "1.0", []),
        ("optim.lr=1.0", "1", []),
        ("model.flag=false", "0", ["config_mismatch"]),
        ("model.flag=false", "false", []),
    ],
)
def test_a_reported_value_matches_the_recorded_one_in_the_one_canonical_form(
    rig, recorded, reported, found
):
    key = recorded.split("=")[0]
    a, b = trial(rig, [recorded]), trial(rig, [f"{key}=7"], outputs="other")
    reported_config(
        rig, a, f"{key.split('.')[0]}:\n  {key.split('.')[1]}: {reported}\n"
    )
    assert kinds_of(report(rig, [a, b], swept=[key])) == found


def test_a_swept_key_listed_twice_is_one_key_and_more_than_twenty_keys_are_refused(rig):
    a, b = trial(rig, ["optim.lr=0.01"]), trial(rig, ["optim.lr=0.1"], outputs="other")
    assert report(rig, [a, b], swept=["optim.lr", "optim.lr"])["ok"] and stored(
        rig
    ).swept == ["optim.lr"]
    got = report(rig, [a, b], stage="full", swept=[f"k{i}" for i in range(21)])
    assert (
        got["code"] == "invalid"
        and "21 keys" in got["reason"]
        and "at most 20" in got["reason"]
    )
    assert len(list_records(rig.p.notebook, Report)) == 1


def test_a_trial_whose_template_has_left_the_lab_gets_a_refusal_and_not_a_key_error(
    rig, monkeypatch
):
    a, b = trial(rig, ["optim.lr=0.01"]), trial(rig, ["optim.lr=0.1"], outputs="other")
    monkeypatch.delitem(rig.sub.lab.templates, "poisson")
    got = report(rig, [a, b], swept=["optim.lr"])
    assert (
        got["code"] == "invalid"
        and "not in lab.yaml any more" in got["reason"]
        and a in got["reason"]
    )


def flagged_pair(rig):
    """Two trials with different ``optim.lr`` whose working scores are the hand computation of the gap flag (w = -1.7533, so g = 0.7533 > 0.7 for a rounded full score of -1.0)."""
    return trial(rig, ["optim.lr=0.01"], cases={"c1": 0.2, "c2": 0.4}), trial(rig, ["optim.lr=0.1"], outputs="other", cases={"c1": 0.1})  # fmt: skip


def test_acceptance_waits_for_the_audit_of_a_flagged_candidate_the_report_names(rig):
    a, b = flagged_pair(rig)
    make_candidate(rig, 1, trials=[a, b], released=False)
    rig.p.tools.step()  # the release sets the flag
    report(rig, [a, b], candidates=["C-P-001-01"], swept=["optim.lr"])
    rig.checkers.step(), rig.checkers.step()
    write_audit_as(rig, "RP-001")  # the report's own audit is written
    refusal = accept(rig)
    assert (
        refusal["code"] == "audit_pending"
        and "C-P-001-01" in refusal["reason"]
        and "audit of RP-001" not in refusal["reason"]
    )
    write_audit_as(rig, "C-P-001-01")
    assert accept(rig)["ok"]
    unflagged = make_candidate(
        rig, 2, trials=[a], rounded_full_score=-2.0
    )  # released, no gap
    assert report(
        rig, [a, b], stage="full", candidates=[unflagged.id], swept=["optim.lr"]
    )["ok"]
    rig.checkers.step()
    write_audit_as(rig, "RP-002")
    assert accept(rig, "RP-002")["ok"]  # an unflagged candidate owes no audit


def test_a_failed_audit_of_a_candidate_that_lands_after_the_postdoc_accepted_the_report_pings_the_professor(
    rig,
    env,  # noqa: F811
):
    a, b = flagged_pair(rig)
    candidate = make_candidate(
        rig, 1, trials=[a, b], released=False
    )  # nominated, not released: no flag, no audit owed
    report(rig, [a, b], candidates=[candidate.id], swept=["optim.lr"])
    rig.checkers.step()
    write_audit_as(rig, "RP-001")
    assert accept(rig)["ok"]
    [first] = rig.events("report.accepted_by_postdoc")
    assert "audit_failed" not in first["data"]
    rig.p.tools.step()  # released and flagged after the acceptance
    rig.checkers.step(), rig.checkers.step()
    write_audit_as(rig, candidate.id, verdict="fail")
    first, second = rig.events("report.accepted_by_postdoc")
    assert (
        second["data"] == {"stage": "screen", "problem": "P-001", "audit_failed": True}
        and "C-P-001-01" in second["summary"]
    )
    assert env.pinger().route(mk("report.accepted_by_postdoc", "RP-001", data=second["data"])).channels == ["slack", "email"]  # fmt: skip


def test_the_needs_page_shows_the_audit_still_owed_beside_the_report(tmp_path):
    lab = make_phase1(tmp_path, lab_changes={"lab": {**SUBMISSION_LAB["lab"], "phase": 2}, "evaluation": {**SUBMISSION_LAB["evaluation"], "overfit_gap": 0.7}})  # fmt: skip
    lab.write_report(
        "RP-001", candidates=["C-P-001-01"], audit=None, checks="passed", claim="claim"
    )
    gap_candidate(lab, [{"c1": 0.1}], gap_flag=True)
    append_decision(lab.decisions, kind="acceptance", by="lab_manager", target="C-P-001-01", value={"verdict": "accepted", "rounded_full_score": -1.0})  # fmt: skip
    marked, body = find_record(lab.notebook, Report, "RP-001")
    append_decision(lab.decisions, kind="mark", by="postdoc", target="RP-001", value="accepted_by_postdoc", verdict="good", record_sha256=record_sha256(marked, body))  # fmt: skip
    rig = Rig(tmp_path, lab=lab)
    assert rig.login().status_code == 303
    page = rig.get("/needs").text
    assert "audit of RP-001, C-P-001-01 is not written yet" in page
    assert (
        'value="reject"' in page and 'value="approve"' not in page
    )  # the approve button waits for the audit
    refused = rig.act(
        "/mark", report="RP-001", sha256=record_sha256(marked, body), button="approve"
    )
    assert refused.status_code == 409 and "is not written yet" in refused.text


# ------------------------------------------------------------------------------------------ the writer of config_reported.yaml


def test_the_lab_keeps_the_reported_configuration_and_hashes_the_declared_outputs_when_a_trial_ends(
    tmp_path,
):
    """End to end on the fake site: a job script writes ``exit``, and the next ``follow`` reads ``out/.hydra/config.yaml`` and the declared ``u.npy`` under R-READ."""

    lab = make_submission(tmp_path)
    ids, _ = running_job(lab, seeds=(0, 1))
    out = lab.root / "trials" / ids[0] / "out"
    (out / ".hydra").mkdir(parents=True, exist_ok=True)
    config = "optim:\n  lr: 0.01\n"
    (out / ".hydra" / "config.yaml").write_text(config)
    (out / "u.npy").write_bytes(b"abc")
    (out / "notes.txt").write_bytes(b"not declared")
    write_file(lab, ids[0], "exit", exit_code=0)
    write_file(
        lab, ids[1], "exit", exit_code=0
    )  # this one wrote no configuration and no output
    lab.sub.step()
    kept = lab.sub.state_dir / "runs" / ids[0]
    result = RunResult.model_validate_json((kept / "result.json").read_text())
    assert (kept / "config_reported.yaml").read_text() == config and result.config_reported_sha256 == digest(config)  # fmt: skip
    assert [(o.path, o.sha256, o.bytes) for o in result.outputs] == [
        ("u.npy", hashlib.sha256(b"abc").hexdigest(), 3)
    ]
    bare = RunResult.model_validate_json(
        (lab.sub.state_dir / "runs" / ids[1] / "result.json").read_text()
    )
    assert (bare.config_reported_sha256, bare.outputs) == (None, []) and not (lab.sub.state_dir / "runs" / ids[1] / "config_reported.yaml").exists()  # fmt: skip


@pytest.mark.parametrize("what", ["a link", "oversize", "not text"])
def test_an_unsafe_reported_configuration_is_not_kept_and_the_trial_still_finishes(
    tmp_path, what
):
    lab = make_submission(tmp_path)
    [t, *_], _ = running_job(lab, seeds=(0,))
    hydra = lab.root / "trials" / t / "out" / ".hydra"
    hydra.mkdir(parents=True, exist_ok=True)
    target = hydra / "config.yaml"
    if what == "a link":
        (lab.root / "secret").write_text("optim: {lr: 1}")
        target.symlink_to(lab.root / "secret")
    else:
        target.write_bytes(
            b"#" * ((1 << 20) + 1) if what == "oversize" else b"\xff\xfe"
        )
    write_file(lab, t, "exit", exit_code=0)
    lab.sub.step()
    assert lab.sub.state(t) == "finished"
    assert lab.sub.results[t].config_reported_sha256 is None and not (lab.sub.state_dir / "runs" / t / "config_reported.yaml").exists()  # fmt: skip


def test_the_written_files_feed_the_config_check_of_a_report(rig):
    """A trial that ended with the writer's files passes; one whose configuration was absent when it ended is a ``config_mismatch``."""
    a, b = trial(rig, ["optim.lr=0.01"], config=False, outputs=None, reported="pending"), trial(rig, ["optim.lr=0.1"], config=False, outputs=None, reported="pending")  # fmt: skip
    for t, lr, wrote in ((a, 0.01, True), (b, 0.1, False)):
        out = rig.sub.root / "trials" / t / "out"
        (out / ".hydra").mkdir(parents=True, exist_ok=True)
        (out / "u.npy").write_bytes(t.encode())
        if wrote:
            (out / ".hydra" / "config.yaml").write_text(f"optim:\n  lr: {lr}\nseed: 0\ntrainer:\n  steps: {rig.sub.runs[t].steps}\n")  # fmt: skip
    rig.sub.read_reported()
    assert [rig.sub.results[t].reported for t in (a, b)] == ["read", "read"]
    got = report(rig, [a, b], swept=["optim.lr"])
    assert [(f["check"], f["detail"].split(" is absent")[0]) for f in got["check_findings"]] == [("config_mismatch", f"the reported configuration of {b}")]  # fmt: skip


def test_a_trial_without_output_hashes_is_outputs_unread_and_never_silently_dropped_from_no_effect(
    rig,
):
    a, b = trial(rig, ["optim.lr=0.01"]), trial(rig, ["optim.lr=0.1"], outputs=None)
    got = report(rig, [a, b], swept=["optim.lr"])
    assert (got["checks"], kinds_of(got)) == ("failed", ["outputs_unread"])
    assert (
        b in got["check_findings"][0]["detail"]
        and a not in got["check_findings"][0]["detail"]
    )


def test_a_configuration_the_lab_could_not_read_is_config_unread_and_not_config_mismatch(
    rig,
):
    a, b = (
        trial(rig, ["optim.lr=0.01"]),
        trial(rig, ["optim.lr=0.1"], outputs="other", reported="unread"),
    )
    got = report(rig, [a, b], swept=["optim.lr"])
    assert (got["checks"], kinds_of(got)) == ("failed", ["config_unread"])
    assert (
        "could not, or not yet" in got["check_findings"][0]["detail"]
        and b in got["check_findings"][0]["detail"]
    )


def test_each_reported_configuration_is_parsed_once_whatever_the_number_of_keys(
    rig, monkeypatch
):
    import autoresearch.flow_tools as module

    a, b = trial(rig, ["optim.lr=0.01", "model.width=8"]), trial(rig, ["optim.lr=0.1", "model.width=16"], outputs="other")  # fmt: skip
    real, calls = module.read_reported_config, []
    monkeypatch.setattr(
        module, "read_reported_config", lambda path: calls.append(path) or real(path)
    )
    assert report(rig, [a, b], swept=["optim.lr", "model.width"])["checks"] == "passed"
    assert len(calls) == 2


@pytest.mark.parametrize(
    "shown", ["9" * 400, "9" * 5000, ".inf", ".nan", "[1, 2]", "{a: 1}"]
)
def test_no_value_a_trial_reports_can_crash_the_config_check(rig, shown):
    a, b = trial(rig, ["optim.lr=0.01"]), trial(rig, ["optim.lr=0.1"], outputs="other")
    reported_config(rig, a, f"optim:\n  lr: {shown}\n")
    got = report(rig, [a, b], swept=["optim.lr"])
    assert got["ok"] and kinds_of(got) == ["config_mismatch"]


def test_a_stalled_read_after_the_exit_keeps_the_trials_end_is_tried_three_times_and_then_recorded(
    tmp_path, monkeypatch
):
    lab = make_submission(tmp_path)
    [t], _ = running_job(lab, seeds=(0,))
    real = lab.sub.read_files
    monkeypatch.setattr(lab.sub, "read_files", lambda trials, request=None, output_cap=None: {x: None for x in trials} if request and "config" in request["names"] else real(trials, request, output_cap))  # fmt: skip
    write_file(lab, t, "exit", exit_code=0)
    lab.sub.step()
    result = lab.sub.results[t]
    assert lab.sub.state(t) == "finished" and result.exit_code == 0 and (result.reported, result.reported_attempts) == ("pending", 1)  # fmt: skip
    lab.sub.step(), lab.sub.step(), lab.sub.step()
    saved = RunResult.model_validate_json(
        (lab.sub.state_dir / "runs" / t / "result.json").read_text()
    )
    assert (saved.reported, saved.reported_attempts, saved.exit_code) == ("unread", 3, 0)  # the count is kept in result.json, and the fourth step reads nothing  # fmt: skip
    assert (
        t not in lab.sub.io_stalls
    )  # a finished trial's stall is not a stall of a trial in a job


def test_a_read_that_fails_once_is_tried_again_and_then_succeeds(tmp_path, monkeypatch):
    lab = make_submission(tmp_path)
    [t], _ = running_job(lab, seeds=(0,))
    out = lab.root / "trials" / t / "out"
    (out / ".hydra").mkdir(parents=True, exist_ok=True)
    (out / ".hydra" / "config.yaml").write_text("a: 1\n")
    (out / "u.npy").write_bytes(b"abc")
    real, calls = lab.sub.read_files, []

    def flaky(trials, request=None, output_cap=None):
        calls.append(request)
        return {x: {"trial": x, "found": {}, "bad": [], "io": "EIO"} for x in trials} if request and "config" in request["names"] and len(calls) < 4 else real(trials, request, output_cap)  # fmt: skip

    monkeypatch.setattr(lab.sub, "read_files", flaky)
    write_file(lab, t, "exit", exit_code=0)
    lab.sub.step(), lab.sub.step()
    result = lab.sub.results[t]
    assert (result.reported, result.reported_attempts) == ("read", 1) and result.config_reported_sha256 == digest("a: 1\n") and [o.path for o in result.outputs] == ["u.npy"]  # fmt: skip


def test_a_template_without_max_bytes_still_gets_its_digests_and_an_exception_never_stops_the_step(
    tmp_path, monkeypatch
):
    """``outputs.max_bytes`` is optional (the scorer's default applies): a trial of such a template finishes, ``follow`` completes and the digests are recorded."""
    template = {
        **SUBMISSION_LAB["templates"]["poisson"],
        "outputs": {"format": "npy", "files": ["u.npy"]},
    }
    lab = make_submission(
        tmp_path,
        lab_changes={
            "lab": {**SUBMISSION_LAB["lab"], "phase": 2},
            "templates": {"poisson": template},
        },
    )
    [t, other], _ = running_job(lab, seeds=(0, 1))
    for name in (t, other):
        out = lab.root / "trials" / name / "out"
        out.mkdir(parents=True, exist_ok=True)
        (out / "u.npy").write_bytes(b"abc")
    write_file(lab, t, "exit", exit_code=0)
    lab.sub.step()
    assert lab.sub.state(t) == "finished"
    result = lab.sub.results[t]
    assert (result.reported, result.reported_attempts) == ("read", 0) and [(o.path, o.sha256) for o in result.outputs] == [("u.npy", digest("abc"))]  # fmt: skip
    real = lab.sub.read_files

    def breaks(trials, request=None, output_cap=None):
        if request and "config" in request["names"]:
            raise KeyError("max_bytes")  # whatever the extra read hits
        return real(trials, request, output_cap)

    monkeypatch.setattr(lab.sub, "read_files", breaks)
    write_file(lab, other, "exit", exit_code=0)
    lab.sub.step()  # follow completes: the exit is recorded and the failed read counts an attempt
    assert lab.sub.state(other) == "finished" and (lab.sub.results[other].exit_code, lab.sub.results[other].reported_attempts) == (0, 1)  # fmt: skip


def test_the_trials_that_end_in_one_step_are_read_in_one_child_for_the_configurations_and_one_for_the_digests(
    tmp_path, monkeypatch
):
    lab = make_submission(tmp_path)
    ids, _ = running_job(lab, seeds=(0, 1))
    real, requests = lab.sub.read_files, []

    def spy(trials, request=None, output_cap=None):
        requests.append(
            (sorted(trials), sorted((request or {}).get("names", {})), output_cap)
        )
        return real(trials, request, output_cap)

    monkeypatch.setattr(lab.sub, "read_files", spy)
    for t in ids[:2]:
        write_file(lab, t, "exit", exit_code=0)
    lab.sub.step()
    from autoresearch import rread

    assert [r for r in requests if "config" in r[1]] == [
        (sorted(ids[:2]), ["config"], 2 * rread.CONFIG_LINE_BYTES)
    ]
    assert [r[:2] for r in requests if "out:u.npy" in r[1]] == [
        (sorted(ids[:2]), ["out:u.npy"])
    ]


def test_the_cap_of_the_configuration_child_covers_the_worst_case_json_expansion():
    from autoresearch import rread

    worst = json.dumps(
        {"text": "\x01" * rread.CONFIG_BYTES}
    )  # a control character is six bytes in JSON, the worst case
    assert len(worst) < rread.CONFIG_LINE_BYTES and rread.CONFIG_LINE_BYTES == 6 * rread.CONFIG_BYTES + 4096  # fmt: skip


def test_the_digest_mode_refuses_before_reading_hashes_in_chunks_and_refuses_names_the_scorer_refuses(
    tmp_path, monkeypatch
):
    from autoresearch import rread

    out = tmp_path / "out"
    out.mkdir()
    (out / "a.npy").write_bytes(b"abcde")
    (out / "z.bin").write_bytes(b"123")
    with pytest.raises(ValueError, match="more than 7 bytes"):
        rread.read_digest(
            str(tmp_path), ["out", "a*"], max_bytes=7
        )  # the listed sizes of the whole folder add up to 8
    monkeypatch.setattr(rread, "DIGEST_CHUNK", 2)
    assert rread.read_digest(str(tmp_path), ["out", "a*"], max_bytes=8) == {"files": [{"path": "a.npy", "sha256": digest("abcde"), "bytes": 5}]}  # fmt: skip
    (out / "bad name.npy").write_bytes(b"x")
    with pytest.raises(ValueError, match="not allowed"):
        rread.read_digest(str(tmp_path), ["out", "*"], max_bytes=100)
    with pytest.raises(ValueError, match="series limits"):
        rread.read_files(
            {"items": [], "cap": 1, "limits": {"digest": {"max_bytes": 0}}}
        )


def test_a_report_with_trials_on_an_approach_with_no_branch_is_refused_its_audit_and_the_postdoc_is_told_once(
    rig,
):
    a, b = trial(rig, ["optim.lr=0.01"]), trial(rig, ["optim.lr=0.1"], outputs="other")
    git(rig.project, "checkout", "-q", "main"), git(rig.project, "branch", "-D", "idea/1")  # make_rig leaves idea/1 checked out (D-179)  # fmt: skip
    git(
        rig.p.root / "mirror.git", "branch", "-D", "idea/1"
    )  # the copy the audit reads (D-212)
    assert report(rig, [a, b], swept=["optim.lr"])["ok"]
    rig.checkers.step(), rig.checkers.step(), rig.checkers.step()
    assert skeptics(rig) == [] and owed(rig) == [
        "RP-001"
    ]  # still owed: only a return ends it
    [event] = rig.events("audit.refused")
    assert event["subject"] == "RP-001" and event["data"] == {"agent": "postdoc"} and "names trials" in event["summary"] and "Return the report" in event["summary"]  # fmt: skip
    assert accept(rig)["code"] == "audit_pending"


def test_the_skeptic_reads_the_branch_a_trial_published_not_a_stale_branch_of_the_lab_clone(
    rig,
):
    """D-212: the live lab's ``project/`` clone kept ``idea/62`` from an older run (other code), and ``Checkers.audit`` read it there,
    so the skeptic of RP-095 read a train.py its trials never ran and failed an honest report. The branch a trial
    published is the mirror's."""
    a, b = trial(rig, ["optim.lr=0.01"]), trial(rig, ["optim.lr=0.1"], outputs="other")
    git(
        rig.project, "update-ref", "refs/heads/idea/1", rig.base
    )  # the stale branch of the lab's clone
    assert report(rig, [a, b], swept=["optim.lr"])["ok"]
    rig.checkers.step(), rig.checkers.step()
    assert (
        rig.checkers.assignment("skeptic-RP-001").detail["commit"]
        == rig.head
        != rig.base
    )
    assert (
        git(rig.p.root / "agents" / "skeptic-RP-001" / "clone", "rev-parse", "HEAD")
        == rig.head
    )


def test_a_report_of_no_trials_on_an_approach_with_no_branch_and_no_baseline_commit_is_refused_not_cloned_from_the_default_checkout(
    rig,
):
    git(rig.project, "checkout", "-q", "main"), git(rig.project, "branch", "-D", "idea/1")  # make_rig leaves idea/1 checked out (D-179)  # fmt: skip
    git(
        rig.p.root / "mirror.git", "branch", "-D", "idea/1"
    )  # the mirror's copy too: no trial published a branch, so no review is owed
    problem, text = rig.sub.find(Problem, "P-001")
    write_record(rig.p.notebook, problem.model_copy(update={"baseline_commit": None}), text)  # fmt: skip
    made = report(rig, [], proposed_verdict="bad")
    assert made["ok"], made  # this problem has no baseline commit
    rig.checkers.step()
    assert (
        skeptics(rig) == []
        and "no baseline commit" in rig.events("audit.refused")[0]["summary"]
    )


def test_the_read_modes_refuse_what_r_read_refuses(tmp_path):
    from autoresearch import rread

    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "a.npy").write_bytes(b"x")
    (tmp_path / "out" / "b.npy").write_bytes(b"yy")
    assert rread.read_digest(str(tmp_path), ["out", "*.npy"]) == {"files": [{"path": "a.npy", "sha256": digest("x"), "bytes": 1}, {"path": "b.npy", "sha256": digest("yy"), "bytes": 2}]}  # fmt: skip
    assert rread.read_digest(str(tmp_path), ["out", "c*"]) == {"files": []}
    (tmp_path / "out" / "link.npy").symlink_to(tmp_path / "out" / "a.npy")
    with pytest.raises(ValueError):
        rread.read_digest(
            str(tmp_path), ["out", "*.npy"]
        )  # a link anywhere in out/ refuses the listing, as the scorer's
    (tmp_path / "t.yaml").write_text("a: 1")
    assert rread.read_text(str(tmp_path), ["t.yaml"]) == {"text": "a: 1"}


# ------------------------------------------------------------------------------------------ the gap flag


@pytest.fixture
def gap_lab(tmp_path):
    return make_phase1(
        tmp_path,
        lab_changes={
            "lab": {**SUBMISSION_LAB["lab"], "phase": 2},
            "evaluation": {**SUBMISSION_LAB["evaluation"], "overfit_gap": 0.7},
        },
    )


def gap_candidate(lab, cases, full=-1.0, **fields):
    """A judged candidate whose trials have the working scores ``cases`` (one dict of case to ``rel_l2`` per trial)."""
    trials = []
    for scores in cases:
        [t] = [x["id"] for x in lab.sub.submit_trial(lab.agent, SubmitTrial(template="poisson", seeds=[0], approach="A-001"))["trials"]]  # fmt: skip
        folder = lab.sub.state_dir / "runs" / t / "scores"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "v1.json").write_text(json.dumps({"trial": t, "evaluator_version": "v1", "case_set": "sel-v1", "status": "ok", "invalid_reason": None, "failure": None, "detail": None, "cases": {c: {"rel_l2": v} for c, v in scores.items()}, "checks": {}, "outputs": {}, "scored_at": NOW}))  # fmt: skip
        trials.append(t)
    record = Candidate(**{"id": "C-P-001-01", "problem": "P-001", "number": 1, "nominated_at": NOW, "level": 0.01, "commit": "e" * 40, "approach": "A-001", "trials": trials, "best_trials": [], "review": "placeholder", "challenger_runs": [], "best_runs": [], "verdict": "accepted", "rounded_full_score": full, "evaluated_at": NOW, **fields})  # fmt: skip
    path = lab.tools.candidate_dir / "P-001" / f"{record.id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(record.model_dump_json())
    return record


def flag(lab):
    return next(iter(lab.tools.candidates())).gap_flag


def test_the_working_score_is_the_mean_over_trials_of_the_log_of_each_trials_mean_over_cases(
    gap_lab,
):
    """Hand computation (spec Sec. 5.5.2, item 2): trial means 0.3 = (0.2 + 0.4)/2 and 0.1, so w = (ln 0.3 + ln 0.1)/2 = -1.7532789."""
    c = gap_candidate(gap_lab, [{"c1": 0.2, "c2": 0.4}, {"c1": 0.1}])
    w = gap_lab.tools.working_mean(c.trials, log=True)
    assert w == pytest.approx(-1.7532789, abs=1e-7) and w == pytest.approx(
        (math.log(0.3) + math.log(0.1)) / 2
    )
    assert gap_lab.tools.working_mean(c.trials) == pytest.approx(
        0.2
    )  # the raw mean is a different number, not the one the flag uses
    assert gap_lab.tools.working_mean(c.trials, log=True) != pytest.approx(
        math.log(0.2)
    )


@pytest.mark.parametrize(
    "gap, expected", [(0.75, True), (0.7, True), (0.76, False), (0.0, True)]
)
def test_the_flag_fires_above_overfit_gap_and_not_below(tmp_path, gap, expected):
    """g = -1.0 - (-1.7532789) = 0.7532789; a mean over cases of log (-1.609) or the log of the mean (-1.609) would give 0.609 and fire at neither 0.7 nor 0.75."""
    lab = make_phase1(
        tmp_path,
        lab_changes={
            "lab": {**SUBMISSION_LAB["lab"], "phase": 2},
            "evaluation": {**SUBMISSION_LAB["evaluation"], "overfit_gap": gap},
        },
    )
    gap_candidate(lab, [{"c1": 0.2, "c2": 0.4}, {"c1": 0.1}])
    assert flag(lab) is None  # before the release the record carries no flag
    lab.tools.step()
    assert flag(lab) is expected
    assert [
        d.target for d in read_decisions(lab.decisions.path) if d.kind == "acceptance"
    ] == ["C-P-001-01"]


def test_no_flag_while_the_setting_is_null_at_phase_one_or_without_a_rounded_score(
    tmp_path,
):
    cases = [{"c1": 0.2, "c2": 0.4}, {"c1": 0.1}]
    null = make_phase1(
        tmp_path / "a", lab_changes={"lab": {**SUBMISSION_LAB["lab"], "phase": 2}}
    )
    gap_candidate(null, cases), null.tools.step()
    one = make_phase1(
        tmp_path / "b",
        lab_changes={
            "evaluation": {**SUBMISSION_LAB["evaluation"], "overfit_gap": 0.0}
        },
    )
    gap_candidate(one, cases), one.tools.step()
    unjudged = make_phase1(
        tmp_path / "c",
        lab_changes={
            "lab": {**SUBMISSION_LAB["lab"], "phase": 2},
            "evaluation": {**SUBMISSION_LAB["evaluation"], "overfit_gap": 0.0},
        },
    )
    (
        gap_candidate(unjudged, cases, verdict="not_judged", rounded_full_score=None),
        unjudged.tools.step(),
    )
    assert [flag(null), flag(one), flag(unjudged)] == [None, None, None]


def test_a_working_score_of_zero_counts_as_the_largest_gap(gap_lab):
    gap_candidate(gap_lab, [{"c1": 0.0}])
    gap_lab.tools.step()
    assert flag(gap_lab) is True  # log 0 is -inf: the limit, so g is +inf


def test_the_flag_reads_only_visible_trials_and_the_released_score(
    gap_lab, monkeypatch
):
    c = gap_candidate(
        gap_lab,
        [{"c1": 0.2, "c2": 0.4}, {"c1": 0.1}],
        challenger_runs=["H-000001"],
        best_runs=["H-000002"],
    )
    asked = []
    real = gap_lab.tools.score
    monkeypatch.setattr(
        gap_lab.tools,
        "score",
        lambda trial, raw=False: asked.append((trial, raw)) or real(trial, raw),
    )
    monkeypatch.setattr(
        gap_lab.tools,
        "grid",
        lambda runs: pytest.fail("a hidden run's scores were read"),
    )
    gap_lab.tools.step()
    assert flag(gap_lab) is True
    assert asked and all(
        t in c.trials and raw is False for t, raw in asked
    )  # the working trials, through R-VIEW


# ------------------------------------------------------------------------------------------ hidden material


def test_nothing_a_trigger_writes_or_says_names_a_hidden_run_or_its_timing(rig):
    a, b = trial(rig, cases={"c1": 0.2, "c2": 0.4}), trial(rig, cases={"c1": 0.1})
    make_candidate(
        rig,
        1,
        trials=[a, b],
        released=False,
        challenger_runs=["H-000001", "H-000003"],
        best_runs=["H-000002"],
    )
    rig.p.tools.step()
    rig.checkers.step()
    got = report(
        rig,
        [a, b],
        swept=["optim.lr"],
        tables={"t": {"x": "{{C-P-001-01:full}}"}},
        candidates=["C-P-001-01"],
    )
    refused = accept(rig)
    rig.checkers.step()
    seen = [json.dumps(got), json.dumps(refused)]
    seen += [
        (rig.sub.state_dir / "agents" / agent / "assignment.json").read_text()
        for agent in skeptics(rig)
    ]
    seen += [p.read_text() for p in rig.p.notebook.glob("problems/*/reports/*.md")]
    seen += [
        json.dumps(e)
        for e in rig.events()
        if e["event"] in {"verdict.released", "report.accepted_by_postdoc"}
    ]
    text = "\n".join(seen)
    assert (
        text
        and "H-0" not in text
        and "L-0" not in text
        and "hidden" not in text.lower()
    )
    assert skeptics(rig) == [
        "skeptic-C-P-001-01",
        "skeptic-RP-001",
    ]  # the candidate's audit started at its release, the report's at its submission


def test_a_paused_agent_holds_the_lock_for_no_compose_child(conf_rig, monkeypatch):
    """Review of D-213: a committed 1 MiB ``conf/config.yaml`` keeps the child busy to its 11 s deadline (measured on a login node),
    all under the lab's lock; a call that a later cheap gate (pause, budget) refuses must not pay that hold each time."""
    conf_commit(conf_rig, 0.0)

    def refuse(*args, **kw):
        raise AssertionError(
            "a compose child started for a call the pause gate refuses"
        )

    monkeypatch.setattr(rread, "Child", refuse)
    monkeypatch.setattr(conf_rig.sub, "agent_state", lambda agent: "paused")
    with pytest.raises(Refusal) as refused:
        submit(conf_rig, "optim.lr=0.5")
    assert refused.value.code == "paused"
