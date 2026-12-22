"""Adversarial review of package A (the board): each test states a rule of the spec that the package should keep.

The fixtures are those of ``test_board`` (a phase 2 lab, ``student1-g1`` with A-001 on P-001, ``student2-g1`` with a share
of P-001 and P-002).
"""

from __future__ import annotations

import pytest
from autoresearch.records import Approach, list_records

from test_board import (
    APPROACH,
    OTHER,
    PEER,
    POSTDOC,
    answers,
    intent,
    lab2,
    notices,
    refused,
    summary,
)


def test_one_answered_intent_does_not_open_a_second_approach_and_skip_the_summary_gate(
    tmp_path,
):
    """Plan L436-443 and spec Sec. 5.5.8: an intent and its pre-flight come before *each* new approach, and the
    acknowledgement of matching summaries is checked when a new intent is posted. Reusing an answered intent skips both."""
    lab = lab2(tmp_path)
    posted = intent(lab, **OTHER)
    assert lab.call(lab.agent, "answer_preflight", **answers(posted))["ok"]
    assert lab.call(
        lab.agent, "write_approach_note", **APPROACH, intent=posted["intent"]
    )["ok"]
    assert lab.call(POSTDOC, "agree_approach", approach="A-002", decision="agreed")["ok"]  # an approach that has gone on  # fmt: skip
    summary(lab)  # a completion summary that student1 now owes an answer to
    assert intent(lab)["code"] == "gate_summary_ack"  # a new intent is refused ...
    got = lab.call(
        lab.agent,
        "write_approach_note",
        **{**APPROACH, "claim": "a second, different idea"},
        intent=posted["intent"],
    )
    assert got["ok"] is False, (
        "... but the old intent opens another approach"
    )  # fails today: A-003 is written
    assert [a.id for a in list_records(lab.notebook, Approach)] == ["A-001", "A-002"]


def test_preflight_shows_every_match_that_answer_preflight_demands(tmp_path):
    """``preflight`` is how a student sees what to answer (role text, step 2); a stored match that left the board
    (an idea note no longer open) is still demanded by ``answer_preflight`` but no longer shown."""
    lab = lab2(tmp_path)
    lab.call(lab.agent, "post_idea_note", idea="learn the boundary term of the loss pinn none", prompted_by=[], belongs_to="P-001")  # fmt: skip
    posted = intent(lab, PEER)
    assert "N-0001" in {m["id"] for m in posted["matches"]}
    assert lab.call(POSTDOC, "set_idea_note_status", note="N-0001", status="parked", reason="later")["ok"]  # fmt: skip
    shown = {m["id"] for m in lab.call(PEER, "preflight", intent=posted["intent"])["matches"]}  # fmt: skip
    demanded = {m["id"] for m in posted["matches"]}
    assert shown == demanded  # fails today: N-0001 is demanded but not shown


@pytest.mark.parametrize("reason", ["fine\x1b[2J", "fine‮enif"])
def test_the_reasons_preflight_shows_are_shown_inert(tmp_path, reason):
    """R-SHOW (spec Sec. 7): agent text another agent reads passes ``show``; ``preflight`` returns the answers' reasons raw."""
    lab = lab2(tmp_path)
    posted = intent(lab, PEER)
    wanted = answers(posted)
    wanted["answers"]["A-001"]["reason"] = reason
    wanted["other_problems"]["P-002"]["reason"] = reason
    assert lab.call(PEER, "answer_preflight", **wanted)["ok"]
    got = lab.call(lab.agent, "preflight", intent=posted["intent"])
    [match] = [m for m in got["matches"] if m["id"] == "A-001"]
    assert match["answer"]["reason"] != reason  # fails today: returned as typed
    assert got["other_problems"]["P-002"]["reason"] != reason


def test_a_replaced_students_approach_is_not_active_and_its_owner_is_not_told(
    tmp_path,
):
    """A replaced student cannot act on an overlap (``students_on`` already leaves it out); its unfinished approach is not
    "still active" work that the new intent repeats, so it is no same-approach match and nobody dead is notified."""
    lab = lab2(tmp_path, agent_state={"student1-g1": "replaced"})
    posted = intent(lab, PEER)
    [match] = [m for m in posted["matches"] if m["id"] == "A-001"]
    assert (match["active"], match["same_approach"]) == (
        False,
        False,
    )  # fails today: True, True
    assert lab.call(PEER, "answer_preflight", **answers(posted))["ok"]
    assert notices(lab, lab.agent) == []


def test_answer_preflight_is_once_even_when_there_is_nothing_to_answer(tmp_path):
    """Spec tools table and role text: ``answer_preflight`` is called once; with no match and no other problem the
    stored answers stay empty, so the "answered already" check never fires."""
    from helpers import make_phase1
    from test_board import PHASE2

    lab = make_phase1(
        tmp_path, lab_changes=PHASE2
    )  # one problem: no other problem to answer
    posted = intent(lab, **OTHER)
    assert posted["matches"] == [] and posted["other_problems"] == []
    assert lab.call(lab.agent, "answer_preflight", **answers(posted))["ok"]
    refused(
        lab, lab.agent, "answer_preflight", "invalid", **answers(posted)
    )  # fails today: ok again


@pytest.mark.parametrize(
    "text",
    [
        "x"
        + chr(0x200B)
        + "0.93",  # a zero-width space between the letter and the number
        "L" + chr(0xFF12),  # a full-width digit after an ASCII letter
        "x\U0001d7d7",  # a mathematical bold digit
        chr(0xE9) + "0.93",  # a non-ASCII letter before the number
        chr(0x2113) + "2",  # script small l, then 2
        "x"
        + chr(0x301)
        + "0.93",  # a combining accent between the letter and the number
        "{{x:0_93}}",  # an unresolved placeholder whose digits start a word
        "H-000123",  # a hidden-looking id that names nothing
    ],
)
def test_digits_after_a_non_ascii_or_invisible_character_are_still_typed(
    tmp_path, text
):
    """D-127 allows only ASCII digits inside a word that starts with an ASCII letter; these must stay refused (they pass today)."""
    from helpers import make_phase1

    assert make_phase1(tmp_path).flow.typed_digits(text)


@pytest.mark.parametrize("text", ["x0_93", "v0p93", "e9e3", "rel_l2_0_0123", "x_1"])
def test_a_number_spelled_as_one_ascii_word_is_refused(tmp_path, text):
    """The hole D-127 first accepted, closed by the lead's ruling: a word with a second run of digits, or a digit after ``_``, is typed."""
    from helpers import make_phase1

    assert make_phase1(tmp_path).flow.typed_digits(text)


@pytest.mark.parametrize(
    "text", ["L2", "poisson1d", "float32", "bf16", "A100", "rel_l2"]
)
def test_a_name_with_one_run_of_digits_after_a_letter_passes(tmp_path, text):
    from helpers import make_phase1

    assert make_phase1(tmp_path).flow.typed_digits(text) == []


def test_a_shared_generic_data_field_cannot_carry_a_match(tmp_path):
    """Ruling 7: a pair matches only if ``method_family`` or ``component_changed`` overlaps, besides the mean reaching the threshold."""
    from autoresearch.flow_tools import MATCH_THRESHOLD, FlowTools

    query = {"fields": {"method_family": "fourier neural operator", "component_changed": "spectral layer width", "data_used": "none"}, "text": ""}  # fmt: skip
    other = {"fields": {"method_family": "pinn", "component_changed": "loss layer weights", "data_used": "none"}, "text": "", "active": True}  # fmt: skip
    score, same = FlowTools.compare(query, other)
    assert (
        score >= MATCH_THRESHOLD and not same
    )  # "layer" is shared, so this pair still matches
    other["fields"]["component_changed"] = "loss weights"
    assert FlowTools.compare(query, other) == (0.0, False)  # only data_used is shared
