"""Adversarial review of build/p2-batch: the lowered shares of replaced students, the whole-word hidden case names and the audit's placeholder rule.

Each test marked ``xfail(strict=True)`` shows a finding of the review (its id is the reason); the others pin behaviour the review found sound.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from autoresearch import console, flow_tools
from autoresearch.durable import read_jsonl
from autoresearch.records import (
    Audit,
    Report,
    append_decision,
    list_records,
    write_record,
)

from helpers import make_phase1
from test_checkers import (  # noqa: F401  (make_rig and rig are fixtures)
    audit_fields,
    make_rig,
    rig,
)
from test_console_hidden import released, rig_for  # noqa: F401  (released is a fixture)

STUDENT, PROBLEM = "student1-g1", "P-001"


# ------------------------------------------------------------------------------ lower_replaced_shares


def postdoc_news(lab):
    return [e for e in read_jsonl(lab.sub.events.path) if e["event"] == "budget.allocated" and e["data"].get("agent") == "postdoc"]  # fmt: skip


@pytest.mark.xfail(
    strict=True, reason="BR-3: a share with one dimension at zero is never lowered"
)
def test_a_replaced_share_with_hours_but_no_trials_is_freed(tmp_path):
    """A share of 5 node-hours and 0 trials (the postdoc took the trials back) holds 5 node-hours that nobody can use; ``has_work`` makes the step skip it."""
    lab = make_phase1(tmp_path)
    append_decision(lab.sub.decisions, kind="budget_allocation", by="postdoc", target=STUDENT, value={"problem": PROBLEM, "node_hours_milli": 5000, "trials": 0})  # fmt: skip
    lab.agent_states[STUDENT] = "replaced"
    lab.flow.step()
    assert lab.sub.allocations(PROBLEM)[STUDENT]["node_hours_milli"] == 0


@pytest.mark.xfail(
    strict=True,
    reason="BR-4: a crash between the decision and the event loses the postdoc's news",
)
def test_a_crash_after_the_lowering_decision_still_tells_the_postdoc(
    tmp_path, monkeypatch
):
    """``append_decision`` then ``emit``: a crash between them leaves the share lowered, and the next step sees nothing to lower, so no news is ever sent."""
    lab = make_phase1(tmp_path)
    lab.agent_states[STUDENT] = "replaced"
    real = flow_tools.emit

    def crash_once(log, event, *args, **kwargs):
        if event == "budget.allocated" and kwargs.get("data", {}).get("agent") == "postdoc" and not crash_once.done:  # fmt: skip
            crash_once.done = True
            raise OSError("the lab manager died here")
        return real(log, event, *args, **kwargs)

    crash_once.done = False
    monkeypatch.setattr(flow_tools, "emit", crash_once)
    with pytest.raises(OSError):
        lab.flow.step()
    assert (
        lab.sub.allocations(PROBLEM)[STUDENT]["trials"] == 0
    )  # the decision was written
    lab.flow.step()  # the restart's first pass
    assert postdoc_news(lab)


@pytest.mark.xfail(
    strict=True, reason="BR-5: the news rounds node-hours to 6 significant figures"
)
def test_the_news_gives_the_freed_node_hours_exactly(tmp_path):
    """1234.567 node-hours freed are told as ``1234.57`` (``:g``): a postdoc that gives the successor what it was told is refused by the pool."""
    lab = make_phase1(tmp_path)
    append_decision(lab.sub.decisions, kind="budget_allocation", by="postdoc", target=STUDENT, value={"problem": PROBLEM, "node_hours_milli": 1_234_567, "trials": 50})  # fmt: skip
    lab.agent_states[STUDENT] = "replaced"
    lab.flow.step()
    [news] = postdoc_news(lab)
    assert "1234.567 node-hours" in news["summary"], news["summary"]


def test_a_replaced_student_with_nothing_spent_is_lowered_to_zero_once(tmp_path):
    lab = make_phase1(tmp_path)
    lab.agent_states[STUDENT] = "replaced"
    lab.flow.step()
    lab.flow.step()
    assert lab.sub.allocations(PROBLEM)[STUDENT] == {"problem": PROBLEM, "node_hours_milli": 0, "trials": 0}  # fmt: skip
    assert len(postdoc_news(lab)) == 1


# ------------------------------------------------------------------------------ refuse_hidden_numbers


def planted_case(owner, monkeypatch, name):
    """Make ``name`` the case of a planted method an open studied request shows (as ``test_a_hidden_case_name_is_refused_only_as_a_whole_word``)."""
    sub = owner.console.sub
    monkeypatch.setattr(sub, "approvals", lambda: [(SimpleNamespace(subject=SimpleNamespace(studied=True)), None)])  # fmt: skip
    monkeypatch.setattr(sub, "planted_methods", lambda report=True: {"m": SimpleNamespace(case=name)})  # fmt: skip
    monkeypatch.setattr(console, "owner_section", lambda trials, request: {})


@pytest.mark.xfail(
    strict=True,
    reason="BR-1: a backslash before a name starting with n, t or r eats its first letter",
)
def test_a_case_name_after_a_backslash_is_refused(tmp_path, released, monkeypatch):  # noqa: F811
    r"""``\\[ntr]`` is replaced by a space before the whole-word test, so ``runs\tanh_mix`` becomes ``runs anh_mix`` and the case ``tanh_mix`` passes.

    A Windows path or a LaTeX command (``\tanh``, ``\rho``, ``\nabla``) is ordinary owner text; the substring test before this batch refused it.
    """
    owner = rig_for(tmp_path, released)
    planted_case(owner, monkeypatch, "tanh_mix")
    with pytest.raises(console.Refused, match="hidden run id or hidden case"):
        owner.console.refuse_hidden_numbers({"text": r"compare with runs\tanh_mix"})


@pytest.mark.xfail(strict=True, reason="BR-2: the case-name test is case-sensitive")
def test_a_capitalised_case_name_is_refused(tmp_path, released, monkeypatch):  # noqa: F811
    """A name at the start of a sentence is capitalised; it reveals the same case."""
    owner = rig_for(tmp_path, released)
    planted_case(owner, monkeypatch, "vortex")
    with pytest.raises(console.Refused, match="hidden run id or hidden case"):
        owner.console.refuse_hidden_numbers({"text": "Vortex was the hard one."})


def test_a_case_name_with_regex_characters_and_a_prefix_name_are_handled(
    tmp_path,
    released,  # noqa: F811
    monkeypatch,
):
    """``re.escape`` keeps ``a.b+`` literal; ``ab`` is not refused inside ``abc`` but ``abc`` itself is a word."""
    owner = rig_for(tmp_path, released)
    planted_case(owner, monkeypatch, "a.b+")
    owner.console.refuse_hidden_numbers({"text": "axbb is fine"})
    with pytest.raises(console.Refused):
        owner.console.refuse_hidden_numbers({"text": "see a.b+ here"})
    planted_case(owner, monkeypatch, "ab")
    owner.console.refuse_hidden_numbers({"text": "abc and cab"})


# ------------------------------------------------------------------------------ write_audit


def report_with(rig, tables):  # noqa: F811
    report, body = rig.sub.find(Report, "RP-001")
    write_record(rig.p.notebook, report.model_copy(update={"tables": tables}), body)
    agent_id = rig.skeptic()
    rig.sessions.start(agent_id)
    return rig.agent(agent_id)


ENTRY = {"cell": "x", "reported": "as shown", "recomputed": "the same", "match": True}


@pytest.mark.xfail(
    strict=True, reason="BR-6: rederived is counted, never compared with the cells"
)
def test_write_audit_refuses_repeated_junk_entries(rig):  # noqa: F811
    """Two copies of one entry that names no cell of the table pass the rule for a table of two placeholder cells."""
    cell = f"{{{{{rig.trial}:rel_l2}}}}"
    skeptic = report_with(rig, {"error": {"coarse": cell, "fine": cell}})
    got = rig.call(skeptic, "write_audit", **audit_fields(rederived=[ENTRY, ENTRY]))
    assert got.get("code") == "invalid", got
    assert not list_records(rig.p.notebook, Audit)


def test_write_audit_counts_nested_and_candidate_cells(rig):  # noqa: F811
    """A nested table's cells and a candidate's ``{{C-...:full}}`` cell each count once; a cell without a placeholder does not."""
    cell = f"{{{{{rig.trial}:rel_l2}}}}"
    tables = {"error": {"grid": {"coarse": cell, "fine": cell}, "rows": [{"c": "{{C-P-001-01:full}}"}], "note": "text only"}}  # fmt: skip
    skeptic = report_with(rig, tables)
    got = rig.call(skeptic, "write_audit", **audit_fields(rederived=[ENTRY, ENTRY]))
    assert got["code"] == "invalid" and "3 placeholder cells" in got["reason"], got
    assert rig.call(skeptic, "write_audit", **audit_fields(rederived=[ENTRY] * 3))["ok"]
