"""Skeptic triggers and the lab's checks of a report (package D, interface spec Sec. 5.5.2): audits, the config check, the gap flag and ``record_verdict``.

The sessions are the real ``Sessions`` over the fake tmux, podman-hpc and the_lab.api of ``conftest`` (the rig of ``test_checkers``); no
container, Claude or Slurm job runs. Reports and trials go through the real tools.
"""

from __future__ import annotations

import hashlib
import json
import math
from concurrent.futures import ThreadPoolExecutor

import pytest
from autoresearch.records import (
    Audit,
    Candidate,
    Finding,
    Report,
    append_decision,
    find_record,
    glob_records,
    list_records,
    read_decisions,
    record_sha256,
    write_record,
)
from autoresearch.submission import SubmitTrial

from helpers import PROXY_AGENTS, SUBMISSION_LAB, make_phase1
from test_checkers import audit_fields, git, make_rig  # noqa: F401  (the fixture)
from test_console import Rig
from test_pings import env, mk  # noqa: F401  (the fixture)

POSTDOC = PROXY_AGENTS["postdoc"]
NOW = "2026-12-22T10:00:00Z"


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def trial(rig, overrides=(), seed=0, outputs="same", cases=None):
    """Submit one trial of A-001 with ``overrides`` and give it a score record whose declared output file hashes to ``outputs`` (None: no outputs)."""
    made = rig.sub.submit_trial(rig.p.agent, SubmitTrial(template="poisson", seeds=[seed], approach="A-001", overrides=list(overrides)))  # fmt: skip
    ident = made["trials"][0]["id"]
    folder = rig.sub.state_dir / "runs" / ident / "scores"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "v1.json").write_text(json.dumps({
        "trial": ident, "evaluator_version": "v1", "case_set": "sel-v1", "status": "ok", "invalid_reason": None,
        "failure": None, "detail": None, "cases": {c: {"rel_l2": v} for c, v in (cases or {"c1": 0.25}).items()}, "checks": {},
        "outputs": {"u.npy": digest(outputs)} if outputs else {}, "scored_at": NOW,
    }))  # fmt: skip
    return ident


def report(rig, trials, stage="screen", **change):
    """Call ``submit_report`` as the student; return the body."""
    fields = {"problem": "P-001", "approach": "A-001", "stage": stage, "proposed_verdict": "good", "claim": "it works", "trial_ids": trials, "tables": {}, "summary": "short", **change}  # fmt: skip
    return rig.p.call(rig.p.agent, "submit_report", **fields)


@pytest.fixture
def rig(make_rig):  # noqa: F811
    """A phase 2 lab with checkers, a branch for the approach, no report yet, and ``evaluation.overfit_gap`` 0.7."""
    rig = make_rig(evaluation={"overfit_gap": 0.7})
    [path] = glob_records(rig.p.notebook, Report)
    path.unlink()  # the rig's own RP-001: these tests make their own reports
    git(rig.project, "branch", "idea/1")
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


def kinds(rig, **kw):
    return sorted(f.check for f in stored(rig, **kw).check_findings)


# ------------------------------------------------------------------------------------------ the triggers


def test_a_report_owes_one_audit_and_the_next_step_starts_exactly_one(rig):
    a, b = trial(rig, ["optim.lr=0.01"]), trial(rig, ["optim.lr=0.1"], outputs="other")
    assert report(rig, [a, b], swept=["optim.lr"])["ok"]
    assert stored(rig).audit == "pending" and skeptics(rig) == []
    rig.checkers.step(), rig.checkers.step()
    assert skeptics(rig) == ["skeptic-RP-001"]
    assignment = rig.checkers.assignment("skeptic-RP-001")
    assert (assignment.target, assignment.kind, assignment.inputs, assignment.problem) == ("RP-001", "report", ["RP-001", a, b], "P-001")  # fmt: skip
    assert assignment.detail == {
        "author": "student1-g1",
        "commit": rig.head,
    }  # the approach branch's head
    assert write_audit_as(rig, "RP-001") == "AU-001"
    assert stored(rig).audit == "AU-001"  # ``pending`` ends with the audit's record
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
    assert skeptics(rig) == [] and stored(rig).audit == "pending"
    monkeypatch.setattr(rig.sessions, "create", real)
    rig.checkers.step()
    assert skeptics(rig) == ["skeptic-RP-001"]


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


def test_an_audit_the_lab_wrote_at_a_limit_also_ends_the_pending_mark(rig):
    a, b = trial(rig, ["optim.lr=0.01"]), trial(rig, ["optim.lr=0.1"], outputs="other")
    report(rig, [a, b], swept=["optim.lr"])
    rig.checkers.step()
    rig.checkers.write_limit_record(
        "skeptic-RP-001", rig.checkers.assignment("skeptic-RP-001")
    )
    audit = list_records(rig.p.notebook, Audit)[0]
    assert (audit.originator, audit.verdict, stored(rig).audit) == (
        "lab_manager",
        "concerns",
        audit.id,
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


def test_result_json_is_never_read_for_no_effect(rig):
    from autoresearch.records import Output, RunResult, write_state_json

    a, b = trial(rig, ["optim.lr=0.01"]), trial(rig, ["optim.lr=0.1"])
    for i, t in enumerate(
        (a, b)
    ):  # the timings and a hash that differ, as result.json's do
        write_state_json(rig.sub.state_dir / "runs" / t / "result.json", RunResult(server="visible", started_at=f"2026-12-22T10:0{i}:00Z", outputs=[Output(path="x", sha256=digest(t), bytes=1)]), overwrite=True)  # fmt: skip
    assert kinds_of(report(rig, [a, b], swept=["optim.lr"])) == ["no_effect"]


@pytest.mark.parametrize(
    "second",
    [
        {"overrides": ["optim.lr=0.1", "model.width=16"]},
        {"overrides": ["optim.lr=0.1"], "seed": 1},
        {"overrides": ["optim.lr=0.1"], "outputs": None},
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
    assert [f["detail"] for f in got["check_findings"] if f["check"] == "config_mismatch"] == [f"the reported configuration of {b} does not show the value the lab recorded for optim.lr"]  # fmt: skip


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
        (None, []),  # no file: nothing to compare
    ],
)
def test_the_reported_configuration_is_read_safely_and_a_missing_file_gives_no_finding(
    rig, text, found
):
    a, b = (
        trial(rig, ["optim.lr=0.01"], outputs="x"),
        trial(rig, ["optim.lr=0.1"], outputs="y"),
    )
    reported_config(rig, b, "optim:\n  lr: 0.1\n")  # b agrees
    if text is not None:
        reported_config(rig, a, text)
    assert kinds_of(report(rig, [a, b], swept=["optim.lr"])) == found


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


# ------------------------------------------------------------------------------------------ record_verdict


def accept(rig, ident="RP-001"):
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


# ------------------------------------------------------------------------------------------ the gap flag


@pytest.fixture
def gap_lab(tmp_path):
    return make_phase1(
        tmp_path,
        lab_changes={
            "lab": {**SUBMISSION_LAB["lab"], "phase": 2},
            "evaluation": {"overfit_gap": 0.7},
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
            "evaluation": {"overfit_gap": gap},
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
    one = make_phase1(tmp_path / "b", lab_changes={"evaluation": {"overfit_gap": 0.0}})
    gap_candidate(one, cases), one.tools.step()
    unjudged = make_phase1(
        tmp_path / "c",
        lab_changes={
            "lab": {**SUBMISSION_LAB["lab"], "phase": 2},
            "evaluation": {"overfit_gap": 0.0},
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
