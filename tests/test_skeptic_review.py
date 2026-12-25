"""Adversarial review of package D (skeptic triggers and the lab's checks, interface spec Sec. 5.5.2): tests meant to fail.

Each test states the defect it shows. The rig is the one of ``test_skeptic_triggers`` (real tools and ``Sessions`` over the fake tmux,
podman-hpc and the_lab.api; no container, Claude or Slurm job).
"""

from __future__ import annotations

import autoresearch.checkers as checkers_module
import pytest
from autoresearch.records import Audit, Problem, find_record, list_records, write_record

from test_checkers import audit_fields, git, make_rig  # noqa: F401  (the fixture)
from test_skeptic_triggers import (  # noqa: F401  (the fixture)
    accept,
    report,
    rig,
    skeptics,
    stored,
    trial,
)


def test_an_assignment_left_by_a_crash_during_the_clone_still_gets_its_session(
    rig,  # noqa: F811
    monkeypatch,
):
    """``Checkers.assign`` writes ``assignment.json`` before ``Sessions.create`` clones the mirror (seconds). If ``serve`` is killed during the clone,
    the assignment stays and no session record exists. ``start_audits`` takes the assignment file as "already started", and the queue reads
    session records only, so the audit never starts and the report is ``audit: pending`` for ever: ``record_verdict`` can never accept it."""
    a, b = trial(rig, ["optim.lr=0.01"]), trial(rig, ["optim.lr=0.1"], outputs="other")
    report(rig, [a, b], swept=["optim.lr"])
    real = rig.sessions.create
    monkeypatch.setattr(
        rig.sessions, "create", lambda *x, **y: None
    )  # the process died inside the clone: the assignment is written, the session record is not
    rig.checkers.step()
    assert skeptics(rig) == ["skeptic-RP-001"]
    assert "skeptic-RP-001" not in rig.sessions.load()[0]
    monkeypatch.setattr(rig.sessions, "create", real)  # serve restarts
    rig.checkers.step(), rig.checkers.step()
    assert "skeptic-RP-001" in rig.sessions.load()[0], (
        "the owed audit was never started: the report stays pending for ever"
    )


def test_a_crash_between_the_reports_rewrite_and_the_audits_write_never_lets_the_postdoc_accept_without_an_audit(
    rig,  # noqa: F811
    monkeypatch,
):
    """``Checkers.store`` sets ``report.audit`` to the new audit's id before it writes the audit. A failure (or a kill) in between leaves the
    report naming an audit that does not exist, so ``audit_pending`` no longer blocks and the postdoc accepts a report no skeptic has audited
    (spec Sec. 5.5.2, item 5: refused "until the audit is written"). The dangling id is also the next audit's id, which may be another target's."""
    a, b = trial(rig, ["optim.lr=0.01"]), trial(rig, ["optim.lr=0.1"], outputs="other")
    report(rig, [a, b], swept=["optim.lr"])
    rig.checkers.step()
    real = checkers_module.write_record

    def disk_full_at_the_audit(notebook, record, body):
        if isinstance(record, Audit):
            raise OSError("no space left on device")
        return real(notebook, record, body)

    monkeypatch.setattr(checkers_module, "write_record", disk_full_at_the_audit)
    rig.sessions.start("skeptic-RP-001")
    with pytest.raises(
        AssertionError, match="write_audit failed"
    ):  # the rig's call asserts HTTP 200; the tool fails with 500, as at a crash
        rig.call(rig.agent("skeptic-RP-001"), "write_audit", **audit_fields())
    assert list_records(rig.p.notebook, Audit) == []
    got = accept(rig)
    assert got.get("code") == "audit_pending", (
        f"{got}: accepted with no audit written; the report names {stored(rig).audit}"
    )


def test_a_report_on_an_approach_without_a_branch_still_gets_its_audit(rig):  # noqa: F811
    """A report may name no trials (a ``bad`` verdict from reading alone), and an approach that never fetched has no branch in the lab's
    repository. ``Checkers.audit`` then fails at ``git rev-parse refs/heads/<branch>`` at every step (logged every few seconds), the audit
    never starts, and the report can never be accepted."""
    git(rig.project, "checkout", "-q", "main"), git(rig.project, "branch", "-D", "idea/1")  # make_rig leaves idea/1 checked out (D-179)  # fmt: skip
    problem, text = find_record(
        rig.p.notebook, Problem, "P-001"
    )  # the fallback needs a baseline commit (second review, ruling R6)
    write_record(
        rig.p.notebook, problem.model_copy(update={"baseline_commit": rig.base}), text
    )
    got = report(rig, [], proposed_verdict="bad")
    assert got["ok"], got
    rig.checkers.step(), rig.checkers.step()
    assert skeptics(rig) == ["skeptic-RP-001"]


@pytest.mark.parametrize(
    "first, second",
    [
        ("optim.lr=1", "optim.lr=1.0"),  # int 1 and float 1.0: one number
        ("model.flag=false", "model.flag=0"),  # False == 0 in Python
    ],
)
def test_two_spellings_of_one_value_are_neither_varied_nor_escape_no_effect(
    rig,  # noqa: F811
    first,
    second,
):
    """``not_varied`` compares ``json.dumps`` of the values (``1`` and ``1.0`` differ), while ``no_effect`` compares them with ``!=``
    (``1 == 1.0``, ``False == 0``), so such a pair is "varied" for the first and "not differing" for the second. Two trials that ran one value
    with one seed and wrote identical outputs then pass the config check of a key the report claims to sweep."""
    a, b = trial(rig, [first]), trial(rig, [second])  # same seed, same output hash
    got = report(rig, [a, b], swept=[first.split("=")[0]])
    assert got["ok"], got
    assert got["checks"] == "failed", got
