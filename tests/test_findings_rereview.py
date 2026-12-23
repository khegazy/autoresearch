"""Failing tests from the adversarial review of commit 6b82191 (package E, round 2): holes left in the hold of a key finding's audit text."""

from __future__ import annotations

import autoresearch.flow_tools as flow_tools
import pytest
from autoresearch.flow_tools import HELD, hold_audit
from autoresearch.records import Audit, find_record, write_record

from test_findings import CLAIM, NOW, POSTDOC, everything_an_agent_can_read, lab2, post


def test_an_audit_whose_method_vs_code_is_the_held_placeholder_still_has_its_other_text_held(
    tmp_path,
):
    """``hold_audit`` takes ``method_vs_code == HELD`` to mean "held already", but the skeptic types that field: a skeptic that writes the placeholder
    there (for instance because the held claim it reads tells it to) keeps its body and its other text fields, which quote the claim, in the notebook."""
    lab = lab2(tmp_path)
    fid = post(lab)["finding"]
    audit = Audit(id="AU-0001", originator=f"skeptic-{fid}", created_at=NOW, method_vs_code=HELD, config_check=f"C {CLAIM}", break_attempts=[CLAIM], verdict="concerns", target=fid, skeptic=f"skeptic-{fid}")  # fmt: skip
    held, body = hold_audit(lab.sub, audit, f"BODY {CLAIM}")
    assert "ZETA-NINE" not in held.model_dump_json() + body
    write_record(
        lab.notebook, audit, f"BODY {CLAIM}"
    )  # the same audit by any other writer: the step must hold it
    lab.flow.step()
    assert "ZETA-NINE" not in everything_an_agent_can_read(lab)


def test_a_crash_after_the_release_writes_the_finding_still_writes_the_audit_text_back(
    tmp_path, monkeypatch
):
    """``release_finding`` writes the released finding, then the audit text, then deletes the held audit file. A crash between the first two leaves
    ``claim_released`` true, so no later step writes the text back (``hold_audit`` and the release skip a released finding) and ``read_held_finding``
    refuses it: the audit text is lost to everyone, the postdoc included."""
    lab = lab2(tmp_path)
    fid = post(lab)["finding"]
    write_record(lab.notebook, Audit(id="AU-0001", originator=f"skeptic-{fid}", created_at=NOW, method_vs_code="AUDIT-TEXT", config_check="c", verdict="pass", target=fid, skeptic=f"skeptic-{fid}"), "AUDIT-BODY")  # fmt: skip
    real = flow_tools.write_record

    def crash(notebook, record, body):
        if isinstance(record, Audit) and record.method_vs_code != HELD:
            raise RuntimeError("crash")
        return real(notebook, record, body)

    monkeypatch.setattr(flow_tools, "write_record", crash)
    with pytest.raises(RuntimeError):
        lab.flow.step()
    monkeypatch.setattr(flow_tools, "write_record", real)
    lab.flow.step()
    audit, body = find_record(lab.notebook, Audit, "AU-0001")
    assert (audit.method_vs_code, body.strip()) == (
        "AUDIT-TEXT",
        "AUDIT-BODY",
    ) or lab.call(POSTDOC, "read_held_finding", finding=fid)["ok"]
