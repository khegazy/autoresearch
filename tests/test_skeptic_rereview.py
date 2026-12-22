"""Second adversarial review of package D (commit 35c9174, the answer to the first review): tests meant to fail.

Each test states the defect it shows. The rigs are those of ``test_skeptic_triggers`` (real tools and ``Sessions`` over the fake
tmux, podman-hpc and the_lab.api; no container, Claude or Slurm job).
"""

from __future__ import annotations

import autoresearch.checkers as checkers_module
from autoresearch.records import (
    Report,
    RunResult,
    append_decision,
    find_record,
    record_sha256,
)

from helpers import make_submission, running_job, write_file
from test_checkers import git, make_rig  # noqa: F401  (the fixture)
from test_skeptic_triggers import (  # noqa: F401  (the fixture)
    accept,
    flagged_pair,
    make_candidate,
    report,
    reported_config,
    rig,
    trial,
    write_audit_as,
)


def test_a_huge_integer_in_the_reported_configuration_is_a_mismatch_and_not_a_crash(
    rig,  # noqa: F811
):
    """``canonical`` calls ``float()`` on any int. The trial's own code writes ``config.yaml``, so it can show a 400-digit integer for the
    swept key; ``float()`` raises ``OverflowError``, which ``config_findings`` does not catch (only ``KeyError`` and ``TypeError``), so the
    student's ``submit_report`` crashes instead of getting a ``config_mismatch``."""
    a, b = trial(rig, ["optim.lr=0.01"]), trial(rig, ["optim.lr=0.1"], outputs="other")
    reported_config(rig, a, "optim:\n  lr: " + "9" * 400 + "\n")
    got = report(rig, [a, b], swept=["optim.lr"])
    assert got["ok"] and [f["check"] for f in got["check_findings"]] == [
        "config_mismatch"
    ]


def test_two_integers_a_float_cannot_tell_apart_are_still_two_values(rig):  # noqa: F811
    """Ruling 4 turns every int into a float, so integers above 2**53 that differ collapse into one value: a trial that recorded
    9007199254740993 and reports 9007199254740992 passes the config check, and two trials that differ by one are ``not_varied``."""
    big = 2**53
    a = trial(rig, [f"optim.lr={big + 1}"])
    b = trial(rig, [f"optim.lr={big}"], outputs="other")
    reported_config(rig, a, f"optim:\n  lr: {big}\n")  # not what the lab recorded
    got = report(rig, [a, b], swept=["optim.lr"])
    assert [f["check"] for f in got["check_findings"]] == ["config_mismatch"]


def test_a_configuration_under_the_one_mebibyte_cap_is_kept_with_the_outputs(
    tmp_path,
):
    """``CONFIG_BYTES`` (1 MiB) equals the reader child's ``OUTPUT_CAP`` (1 MiB), but the text travels JSON-escaped in one line together
    with the digests (``json.dumps`` escapes each non-ASCII character as six bytes). A legitimate 600 KB configuration kills the child at its output cap; ``read_reported``
    then returns ``{}``: no configuration (a certain ``config_mismatch`` for a lab limit, never read again) and no output hashes, and the
    stall is counted in ``io_stalls`` for a trial that has already finished."""
    lab = make_submission(tmp_path)
    [t, *_], _ = running_job(lab, seeds=(0,))
    out = lab.root / "trials" / t / "out"
    (out / ".hydra").mkdir(parents=True, exist_ok=True)
    config = (
        "optim:\n  lr: 0.01\n# " + "\u00e9" * 300_000 + "\n"
    )  # a comment in a non-ASCII language
    assert len(config.encode()) < 1 << 20
    (out / ".hydra" / "config.yaml").write_text(config)
    (out / "u.npy").write_bytes(b"abc")
    write_file(lab, t, "exit", exit_code=0)
    lab.sub.step()
    result = RunResult.model_validate_json(
        (lab.sub.state_dir / "runs" / t / "result.json").read_text()
    )
    assert result.config_reported_sha256 is not None and [o.path for o in result.outputs] == ["u.npy"]  # fmt: skip


def test_a_failed_candidate_audit_after_the_professor_approved_the_report_still_reaches_the_professor(
    rig,  # noqa: F811
):
    """Ruling 5: a failed audit of a candidate that lands after acceptance pings the professor again. ``Checkers.store`` pings only while
    the report's current mark is ``accepted_by_postdoc``. A candidate released after the professor approved (nothing blocks approval: it
    was not flagged then) gets a failed audit, and no one but the student hears of it."""
    a, b = flagged_pair(rig)
    candidate = make_candidate(rig, 1, trials=[a, b], released=False)
    report(rig, [a, b], candidates=[candidate.id], swept=["optim.lr"])
    rig.checkers.step()
    write_audit_as(rig, "RP-001")
    assert accept(rig)["ok"]
    marked, body = find_record(rig.p.notebook, Report, "RP-001")
    append_decision(rig.p.decisions, kind="mark", by="professor", target="RP-001", value="approved_by_professor", record_sha256=record_sha256(marked, body))  # fmt: skip
    rig.p.tools.step()  # released and flagged after the approval
    rig.checkers.step(), rig.checkers.step()
    write_audit_as(rig, candidate.id, verdict="fail")
    assert any(
        e["data"].get("audit_failed") for e in rig.events("report.accepted_by_postdoc")
    )


def test_a_passing_git_failure_does_not_send_the_skeptic_to_the_baseline(
    rig,  # noqa: F811
    monkeypatch,
):
    """Ruling 3 is for an approach that has no branch. ``Checkers.audit`` catches every ``RuntimeError`` of ``git rev-parse`` (a lock, an
    I/O error, a git that is briefly missing) as "no branch", so the audit of a report whose branch exists starts, once and for good,
    from the problem's baseline: the skeptic reads code the trials never ran."""
    a, b = trial(rig, ["optim.lr=0.01"]), trial(rig, ["optim.lr=0.1"], outputs="other")
    report(rig, [a, b], swept=["optim.lr"])
    real, calls = checkers_module.lab_git, []

    def flaky(*args, **kw):
        calls.append(args)
        if len(calls) == 1:
            raise RuntimeError("fatal: Unable to create index.lock: File exists")
        return real(*args, **kw)

    monkeypatch.setattr(checkers_module, "lab_git", flaky)
    rig.checkers.step(), rig.checkers.step()
    detail = rig.checkers.assignment("skeptic-RP-001").detail
    assert detail["commit"] == rig.head and "clone_from" not in detail
