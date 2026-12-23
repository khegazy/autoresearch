"""Adversarial review of package E (key findings): failing tests for the holes found (spec Sec. 5.5.8, Plan L339-405, D-127).

Each test states the rule it attacks. They reuse the helpers of ``tests/test_findings.py``.
"""

from __future__ import annotations

import json

from autoresearch.flow_tools import unaudited
from autoresearch.records import Audit, Finding, find_record, write_record

from test_findings import (
    AUTHOR,
    CLAIM,
    NOW,
    POSTDOC,
    READER,
    everything_an_agent_can_read,
    lab2,
    news,
    post,
    scored,
)


def test_r1_a_skeptic_audit_that_quotes_a_held_claim_does_not_reach_any_agent(tmp_path):
    """Rule 1 (Plan L341; spec Sec. 5.5.8, item 1): the audit of a held finding is written to the notebook, which every agent mounts.

    A skeptic checking a claim quotes it. With verdict ``concerns`` the claim stays held, yet its words are on the board.
    """
    lab = lab2(tmp_path)
    fid = post(lab)["finding"]
    write_record(lab.notebook, Audit(id="AU-0001", originator=f"skeptic-{fid}", created_at=NOW, method_vs_code=f"The author claims: {CLAIM}", config_check="c", break_attempts=[f"re-ran '{CLAIM}' on seed 3"], verdict="concerns", target=fid, skeptic=f"skeptic-{fid}"), f"I checked the claim '{CLAIM}'.")  # fmt: skip
    lab.flow.step()
    assert not find_record(lab.notebook, Finding, fid)[0].claim_released
    assert "ZETA-NINE" not in everything_an_agent_can_read(lab)


def test_r4_a_promoted_ordinary_finding_waits_for_the_skeptic_before_it_is_pushed(
    tmp_path,
):
    """Rule 4 (spec Sec. 5.5.8, item 2: route ``postdoc`` is "held until the quick check passes"; Plan L380 "The lab manager starts the skeptic on every key finding").

    The postdoc promotes a student's ordinary finding; ``release_finding`` pushes its claim into every student's context at once, with no audit.
    """
    lab = lab2(tmp_path)
    fid = post(lab, key=False)["finding"]
    got = lab.call(POSTDOC, "promote_finding", finding=fid, warranted=True)
    assert got["ok"] and got["route"] == "postdoc"
    f, _ = find_record(lab.notebook, Finding, fid)
    assert [t.id for t in unaudited(lab.notebook, [], [], [f])] == [fid], (
        "no quick check is owed"
    )
    assert "ZETA-NINE" not in json.dumps(news(lab, READER)), "pushed without a verdict"


def test_d127_a_key_finding_claim_may_not_carry_a_typed_number(tmp_path):
    """D-127 and Plan L386 ("the numbers come from the scorer"): a report's claim is number-checked from phase 2 (``submit_report``); a key finding's claim, pushed to every agent, is not."""
    lab = lab2(tmp_path)
    got = lab.call(
        AUTHOR,
        "post_finding",
        problems=["P-001"],
        claim="weighting the boundary loss drops rel_l2 to 0.012 from 0.031",
        category="method_works",
        key=True,
        evidence_trial_ids=[scored(lab)],
    )
    assert got["ok"] is False and got["code"] == "invalid", got
