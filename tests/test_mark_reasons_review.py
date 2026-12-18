"""Adversarial review of D-082 (``mark_reasons`` in a student's ``lab_state``, commit b241315).

A mark's ``reason`` now reaches the student that wrote the report. These tests look for a way it could carry hidden
evaluation material (hidden run ids ``H-``/``L-``, hidden batch ids ``HB-``, hidden numbers) to that agent.
"""

from __future__ import annotations

import json

import pytest
from autoresearch import console
from autoresearch.records import Report, append_decision, find_record, record_sha256

from test_console import Rig, reported
from test_console_hidden import built, rig_for
from test_flow_tools import POSTDOC


@pytest.fixture
def owner(tmp_path):
    rig = Rig(tmp_path / "owner")
    assert rig.login().status_code == 303
    return rig


def mark(rig, reason, button="send_back"):
    """Mark RP-001 (written by ``student1-g1``, accepted by the postdoc) from ``rig``'s console with ``reason``."""
    report, body = find_record(rig.lab.notebook, Report, "RP-001")
    return rig.act("/mark", report="RP-001", sha256=record_sha256(report, body), button=button, reason=reason)  # fmt: skip


def student_state(lab):
    return lab.call(lab.agent, "lab_state")  # student1-g1


# ------------------------------------------------------------------------- what reaches the student (passing: keep)


def test_an_owner_send_back_reason_reaches_only_the_reports_own_student(owner):
    reported(owner.lab)
    assert mark(owner, "add a second seed").status_code == 200
    assert student_state(owner.lab)["mark_reasons"] == {"RP-001": "add a second seed"}


def test_the_owner_console_refuses_a_hidden_run_id_in_a_mark_reason_and_writes_no_mark(
    owner,
):
    reported(owner.lab)
    assert mark(owner, "compare with H-000001 first").status_code == 400
    assert student_state(owner.lab)["report_marks"]["RP-001"] == "accepted_by_postdoc"
    assert (
        "mark_reasons" in student_state(owner.lab)
        and student_state(owner.lab)["mark_reasons"] == {}
    )


def test_a_mark_on_a_non_report_target_is_never_a_students_mark_reason(owner):
    """A ``mark`` decision can only name a report (console ``sub.find(Report, ...)``, ``RecordVerdict.report: ident("RP")``),
    and ``current_mark`` filters on ``kind == "mark"``, so a stale approval's or an acceptance's reason does not collide."""
    lab = owner.lab
    reported(lab)
    append_decision(lab.decisions, kind="acceptance", by="lab_manager", target="RP-001", value={"verdict": "accepted", "rounded_full_score": 0.1})  # fmt: skip
    assert student_state(lab)["mark_reasons"] == {}


# ------------------------------------------------------------------------- gaps (expected to fail now)


@pytest.mark.parametrize(
    "typed",
    [
        "rerun the batch HB-000001 first",  # a hidden batch id: _HIDDEN_ID (pings.py) catches it, the console's regex does not
        "see run_H-000001",  # an id after "_": no word boundary, so \b[HL]- misses it
        "seeH-000001",
    ],
)
def test_the_owner_console_refuses_every_hidden_id_form_the_lab_masks(tmp_path, typed):
    """console.refuse_hidden_numbers uses its own ``\\b[HL]-[0-9]{6,}`` while console.py already imports the fail-closed
    ``pings._HIDDEN_ID`` (``(?<![A-Z])(?:[HL]|HB)-[0-9]{6,}``). Before D-082 a mark reason reached no agent; now it does."""
    rig = Rig(tmp_path)
    with pytest.raises(console.Refused):
        rig.console.refuse_hidden_numbers({"reason": typed})


def test_a_hidden_id_in_a_mark_reason_never_reaches_the_student_whoever_wrote_it(owner):
    """Fail closed at the agent boundary, as the stand-in's pages do (``Console.t`` subs ``_HIDDEN_ID``): the stand-in's
    console checks nothing (``refuse_hidden_numbers`` returns for ``self.standin``), and a decision written by any other
    path (the postdoc's ``record_verdict``) is not checked either."""
    lab = owner.lab
    reported(lab)
    report, body = find_record(lab.notebook, Report, "RP-001")
    append_decision(lab.decisions, kind="mark", by="stand_in", target="RP-001", value="sent_back_by_professor", reason="HB-000001 and H-000002 disagree", record_sha256=record_sha256(report, body))  # fmt: skip
    dumped = json.dumps(student_state(lab))
    assert "HB-000001" not in dumped and "H-000002" not in dumped


def test_a_postdoc_return_reason_is_bounded_in_the_students_lab_state(owner):
    """``RecordVerdict.reason`` is ``str | None`` with no length cap and ``show(..., "text")`` does not cut, so one
    return can put megabytes into every ``lab_state`` call of the student (``one_line`` is cut to 200 characters)."""
    lab = owner.lab
    lab.write_report("RP-001")
    lab.call(
        POSTDOC, "record_verdict", report="RP-001", accept=False, reason="x" * 1_000_000
    )
    assert len(student_state(lab)["mark_reasons"]["RP-001"]) <= 10_000


# ------------------------------------------------------------------------- the real released-candidate lab


def test_with_a_released_candidate_a_typed_hidden_batch_id_is_refused(tmp_path):
    lab = built(tmp_path / "lab", None)
    owner = rig_for(tmp_path, lab)
    batches = sorted(
        {r.batch for r in lab.sub.runs.values() if r.batch.startswith("HB-")}
    )
    assert batches, "the released lab has hidden batches"
    with pytest.raises(console.Refused):
        owner.console.refuse_hidden_numbers({"reason": f"look at {batches[0]}"})
