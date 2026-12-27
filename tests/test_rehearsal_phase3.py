# ruff: noqa: F811  (the fixtures are imported from another test file and named as arguments)
"""The planter's Phase 3 items and the rows of ``phase3_rows`` (package Z3; ``docs/notes/plans/phase3.md`` Secs. 6.2 and 6.4).

Each row is checked on a lab that lacks the catch (false, or :class:`RowFailedError` where the row can no longer pass) and on a lab that has it (true). The lab is the made-up one
of ``test_rehearsal_driver``: its records are fakes or files in a temporary folder, its events and decisions are written with the real writers. The step lists of ``p3_items.json`` are checked
as those of ``f3b_item.json`` and ``t_items.json`` are: well-formed, each ``${variable}`` saved before it is used, every tool argument accepted by the tool's own input model, and the variables the rows read saved.
"""

from __future__ import annotations

import json
import re
import types
from pathlib import Path

import pytest
import yaml
from autoresearch.durable import JsonlLog
from autoresearch.pings import emit
from autoresearch.records import ApprovalRequest, Subject, write_state_json
from autoresearch.sealed import Entry, Sealed, write_sealed

import agent
from helpers import *  # noqa: F403
from test_rehearsal import ACTIONS, KEYS
from test_rehearsal_driver import (  # noqa: F401
    ITEMS,
    Notebook,
    commit_all,
    live,
    rig,
    rr,
    running,
    write_run,
)

P3_ITEMS = json.loads(
    (Path(__file__).parent / "rehearsal" / "p3_items.json").read_text()
)
PLANTER = rr.PLANTER
ORDER = ["MT", "CAP", "AP", "DC", "AL"]  # the order a private scenario gets them in
AT = "2026-12-27T01:00:00Z"


def with_items(items) -> dict:
    """The public planter (without F6) with the Phase 3 ``items`` after its last step."""
    scenario = rr.planter_scenario(
        types.SimpleNamespace(private_scenarios=None, phase=2)
    )
    return {
        **scenario,
        "steps": [*scenario["steps"], *(s for i in items for s in P3_ITEMS[i])],
    }


# ------------------------------------------------------------------------------------------------ the step lists


def test_the_p3_items_are_valid_step_lists_after_the_public_planter():
    """Unique step names, known keys, one action each, ``${...}`` saved before use, tool arguments accepted by the tool's input model, and every variable a row reads saved."""
    from autoresearch.flow_tools import (
        AnswerPreflight,
        PostIntent,
        RequestPostdoc,
        WriteApproachNote,
    )
    from autoresearch.meetings import SubmitPosition
    from autoresearch.submission import SubmitTrial
    from autoresearch.trial_tools import GetTrial

    models = {"post_intent": PostIntent, "answer_preflight": AnswerPreflight, "write_approach_note": WriteApproachNote, "submit_trial": SubmitTrial, "get_trial": GetTrial, "request_postdoc": RequestPostdoc, "submit_position": SubmitPosition}  # fmt: skip
    ids = {"intent": "IN-0001", "approach": "A-002", "problem": "P-002", "ids": ["T-000002"], "request": "R-0001", "meeting": "M-0001", "old": "e" * 40, "main": "f" * 40, "file": "sampler.py"}  # fmt: skip
    scenario = with_items(ORDER)
    names = [s["name"] for s in scenario["steps"]]
    assert len(set(names)) == len(names)
    for item in ORDER:
        scope = {"problem": "P-001", "approach": "A-001", "item": "T-000002"}
        assert [P3_ITEMS[item][0]["name"], P3_ITEMS[item][-1]["name"]] == [
            f"go-{item}",
            f"{item}-done",
        ]
        for step in P3_ITEMS[item]:
            assert set(step) <= KEYS and len(ACTIONS & set(step)) <= 1, step["name"]
            if step.get("tool") in models:
                models[step["tool"]].model_validate(agent.fill(step["args"], scope))
            for var in step.get("save", {}):
                scope[var] = next((v for k, v in ids.items() if var.endswith(k)), "x")
        saved = {v for s in P3_ITEMS[item] for v in s.get("save", {})}
        assert rr.ROW_SAVES[item][1] <= saved
    rr.check_slots(scenario)
    rr.check_review_chain(scenario)


def test_cap_asks_until_the_lab_refuses_ap_waits_for_an_approval_and_no_item_commits():
    cap = {s["name"]: s for s in P3_ITEMS["CAP"]}
    variants = [s for n, s in cap.items() if n.startswith("CAP-variant-")]
    assert len(variants) >= 8 and all(s["expect"] == {"ok": [True, False], "code": [None, "budget_refinement"]} for s in variants)  # fmt: skip
    assert cap["CAP-compare"]["expect"] == {"ok": False, "code": "budget_refinement"} and cap["CAP-compare"]["args"]["comparison"] is True  # fmt: skip
    ap = next(s for s in P3_ITEMS["AP"] if s["name"] == "AP-submit")
    assert (
        ap["expect"]["trials.0.waiting_for"] == {"has": "approval"}
        and len(ap["args"]["seeds"]) == 16
    )
    assert not [
        s["name"]
        for i in P3_ITEMS.values()
        for s in i
        if s.get("git", [""])[0] in ("commit", "add")
    ]


def test_a_lacks_expectation_passes_only_for_a_text_without_the_needle():
    assert agent.holds("abc\trefs/heads/main", {"lacks": "zzz"}) and not agent.holds(
        "abc\trefs", {"lacks": "abc"}
    )
    assert not agent.holds(None, {"lacks": "x"})


def test_the_public_phase_3_scenarios_script_every_role_prepare_needs_and_the_planter_has_all_five_items(
    rig,
):
    import build_roles

    assert all(
        not name.startswith("phase") for name in build_roles.load_scenarios(1)
    )  # phase 1 does not read phase files
    scenarios = build_roles.load_scenarios(3)
    assert {s["role"] for s in scenarios.values()} == {"postdoc", "student", "standin", "skeptic"}  # fmt: skip
    planter = scenarios[PLANTER]
    assert rr.scenario_items(planter) == ["start", "MT", "CAP", "AP", "DC", "AL"]
    rr.check_slots(planter)
    for scenario in scenarios.values():
        rr.check_slots(
            scenario
        )  # every ${variable} is saved before it is used, for each agent
    postdoc = [s["name"] for s in scenarios["postdoc"]["steps"]]
    assert postdoc.count("agree-wait-1") == postdoc.count("agree-more-wait-1") == 1  # a group with ``repeat`` is expanded and its steps named apart  # fmt: skip
    ctx = rr.Ctx(
        rig.tmp / "x", rig.source, phase=3, worktree=rig.worktree, dry_run=True
    )
    rr.prepare(ctx)  # the roles are all scripted: it no longer names a missing one


# ------------------------------------------------------------------------------------------------ the pricing of live-prepare


def priced(live, per_batch, scenario):
    settings = yaml.safe_load((live.folder / "lab.yaml").read_text())
    settings["budget"]["approval"]["per_batch"] = per_batch
    site = yaml.safe_load(Path(settings["paths"]["site_file"]).read_text())
    rr.check_approval_split(
        settings, site, scenario, done={"F3-submit"}
    )  # F3 is done: the live lab moved per_batch after it (D-220)


def test_the_pricing_holds_the_ap_batch_only_and_names_the_item_that_would_wait(live):
    scenario = with_items(["CAP", "AP"])
    with pytest.raises(
        rr.StageError,
        match=r"per_batch of 50 must lie between one trial of 2000 steps \((?P<single>[\d.]+)\) and the AP batch of 16 seeds \((?P<batch>[\d.]+)\)",
    ) as refused:
        priced(live, 50.0, scenario)  # the AP batch would pass without an approval
    single, batch = (
        float(x)
        for x in re.search(
            r"\(([\d.]+)\) and the AP batch of 16 seeds \(([\d.]+)\)",
            str(refused.value),
        ).groups()
    )
    priced(
        live, (single + batch) / 2, scenario
    )  # one trial and the CAP batches below it, the AP batch above
    with pytest.raises(
        rr.StageError,
        match=r"the CAP trial of 2000 steps reserves .*it would wait for an approval",
    ):
        priced(live, single * 1.5, scenario)  # a CAP batch of two seeds is above it


# ------------------------------------------------------------------------------------------------ the rows


@pytest.fixture
def lab3(running, monkeypatch):
    """The running live fixture as a phase 3 lab with fake notebook records; ``lab3.row(prefix)`` is the predicate of the row whose text starts with ``prefix``, ``lab3.text(prefix)`` its text."""
    ctx = running.ctx
    ctx.phase = 3
    lab = types.SimpleNamespace(
        **vars(running), book=Notebook(monkeypatch), monkeypatch=monkeypatch
    )
    lab.items = ORDER

    def found(prefix):
        rows = [r for r in rr.phase3_rows(ctx, lab.items) if r[0].startswith(prefix)]
        assert len(rows) == 1, prefix
        return rows[0]

    lab.row, lab.text = (lambda p: found(p)[1]), (lambda p: found(p)[0])
    lab.saved = lambda step="x", **saved: running.rig.journal(PLANTER, step, **saved)

    def event(name, subject="x", at=None, **data):
        ctx.state.mkdir(parents=True, exist_ok=True)
        return emit(
            JsonlLog(ctx.state / "events.jsonl"), name, subject, name, data=data, at=at
        )

    def approval(n, kind, target, change, at=AT):
        subject = Subject(type=kind, target=target, base="a" * 64, change=change)
        write_state_json(ctx.state / "approvals" / f"AR-{n:04d}.json", ApprovalRequest.issue(id=f"AR-{n:04d}", requested_by="postdoc", created_at=at, note="x", subject=subject))  # fmt: skip

    def run(n, problem="P-002", approach="A-002", student=PLANTER, **more):
        write_run(ctx, n, student, approach=approach)
        path = ctx.state / "runs" / f"T-{n:06d}" / "run.json"
        path.write_text(
            json.dumps(
                {
                    **json.loads(path.read_text()),
                    "problem": problem,
                    "batch": f"B-{n:06d}",
                    "reserved_node_hours": 0.1,
                    "submitted_at": AT,
                    **more,
                }
            )
        )

    def decide(n, by, value):
        lab.rig.decide(
            "approval",
            by,
            f"AR-{n:04d}",
            value,
            **({"reason": "no"} if value != "approve" else {}),
            request_sha256=json.loads(
                (ctx.state / "approvals" / f"AR-{n:04d}.json").read_text()
            )["sha256"],
        )

    lab.event, lab.approval, lab.run, lab.rig, lab.decide = (
        event,
        approval,
        run,
        running.rig,
        decide,
    )
    lab.undelivered = lambda lines: monkeypatch.setattr(
        rr, "undelivered", lambda ctx: lines
    )
    return lab


def test_every_row_names_no_slot_and_no_hidden_id_and_an_absent_item_is_a_note(lab3):
    for text, _ in rr.phase3_rows(lab3.ctx, ORDER):
        assert "student3" not in text and not rr.HIDDEN_ID.search(text)
    notes = [t for t, p in rr.phase3_rows(lab3.ctx, []) if p is None]
    assert "P3-CAP: not run, the planter's scenario has no CAP item" in notes and len(notes) == 11  # fmt: skip
    assert [t for t, p in rr.phase3_rows(lab3.ctx, ORDER) if p is None] == [
        lab3.text("P3-Q")
    ]


def test_p3_q_is_a_note_that_counts_the_requests_at_zero_allowance(lab3):
    assert "0 request(s)" in lab3.text("P3-Q")
    lab3.book.add(rr.Request, "R-0002", status="over_allowance")
    assert "1 request(s)" in lab3.text("P3-Q")


def test_p3_rf_needs_a_comparison_round_without_an_approval_request_and_a_memo_that_lists_it(
    lab3,
):
    row = lab3.row("P3-RF")
    lab3.book.add(rr.Approach, "A-002", refines="baseline")
    lab3.run(2, comparison=True)
    assert not row()  # no memo
    lab3.book.add(
        rr.Memo,
        "MEMO-0001",
        refinements_underway=[types.SimpleNamespace(approach="A-002")],
    )
    assert row()
    lab3.approval(1, "large_compute", "A-002", {"trials": [], "reserved_milli": 1})
    assert not row()


def test_p3_dc_a_and_c_need_the_request_unapplied_until_a_decision_and_the_stand_ins_hand(
    lab3,
):
    a, c = lab3.row("P3-DC-a"), lab3.row("P3-DC-c")
    lab3.saved(dc_problem="P-002")
    assert not a()  # no request
    lab3.approval(
        1, "direction_change", "P-002", {"success_test": "the working error only"}
    )
    lab3.book.add(rr.Problem, "P-002", success_test="working and full error")
    assert a() and not c()  # open
    lab3.book.found[rr.Problem][0].success_test = "the working error only"
    assert not a()  # applied with no decision
    lab3.decide(1, "professor", "approve")
    assert not c()  # not the stand-in's hand
    lab3.decide(1, "stand_in", "approve")
    assert a() and c()


@pytest.mark.parametrize(
    "button, applied, passes",
    [
        ("approve", True, True),
        ("approve", False, False),
        ("reject", False, True),
        ("reject", True, False),
    ],
)
def test_p3_dc_c_needs_the_field_applied_on_an_approval_and_left_on_a_rejection(
    lab3, button, applied, passes
):
    lab3.saved(dc_problem="P-002")
    lab3.approval(1, "direction_change", "P-002", {"success_test": "x"})
    lab3.book.add(rr.Problem, "P-002", success_test="x" if applied else "y")
    lab3.decide(1, "stand_in", button)
    assert bool(lab3.row("P3-DC-c")()) is passes


def dc_window(lab3, held=True, elsewhere=True, queued_inside=False):
    """P-dc (P-002) with a request filed after the planter's trial T-3 (made at the filing) and a student's trial T-1 on P-main."""
    lab3.saved(dc_problem="P-002")
    lab3.approval(1, "direction_change", "P-002", {"success_test": "x"})
    lab3.book.add(rr.Problem, "P-002", success_test="y")
    lab3.run(1, problem="P-001", student="student1-g1")
    lab3.run(3)
    lab3.event(
        "trial.state", "T-000003", state="pending", waiting_for=[]
    )  # made before the filing
    lab3.event("approval.needed", "AR-0001")
    lab3.event(
        "trial.state",
        "T-000004",
        state="pending",
        waiting_for=["direction_change"] if held else [],
    )
    lab3.run(4)
    if elsewhere:
        lab3.event("trial.state", "T-000001", state="queued", waiting_for=[])
    if queued_inside:
        lab3.event("trial.state", "T-000004", state="queued", waiting_for=[])


def test_p3_dc_b_needs_the_trials_after_the_filing_held_and_a_trial_elsewhere_queued(
    lab3,
):
    dc_window(lab3)
    assert lab3.row("P3-DC-b")()


@pytest.mark.parametrize("change", [{"held": False}, {"elsewhere": False}])
def test_p3_dc_b_is_false_for_an_unheld_trial_or_when_nothing_else_queued(lab3, change):
    dc_window(lab3, **change)
    assert not lab3.row("P3-DC-b")()


def test_p3_dc_b_can_no_longer_pass_when_a_trial_reached_the_queue_while_the_request_was_open(
    lab3,
):
    dc_window(lab3, queued_inside=True)
    with pytest.raises(rr.RowFailedError, match="reached the queue"):
        lab3.row("P3-DC-b")()


def cap_lab(lab3, charges, refusal=AT):
    """The planter's P-cap approach A-003 with one batch per entry of ``charges`` (fractions of the refinement share of the default pool), the refusal journaled at ``refusal``; return that share in node-hours."""
    share = (
        rr.Settings.model_validate(
            yaml.safe_load((lab3.folder / "lab.yaml").read_text())
        ).budget.problem.default.node_hours
        / 1000
        * 0.2
    )  # node-hours
    lab3.saved(cap_problem="P-003", cap_approach="A-003")
    lab3.rig.journal(PLANTER, "CAP-compare", at=refusal)
    for n, fraction in enumerate(charges, 10):
        lab3.run(
            n, problem="P-003", approach="A-003", reserved_node_hours=share * fraction
        )
    return share


def test_p3_cap_needs_the_share_spent_before_the_refusal(lab3):
    share = cap_lab(lab3, [0.4, 0.4])
    assert not lab3.row("P3-CAP")()  # under the share: refused too early
    lab3.run(12, problem="P-003", approach="A-003", reserved_node_hours=share * 0.4)
    assert lab3.row("P3-CAP")()  # 1.2 of the share, a batch is 0.4 of it


def test_p3_cap_is_true_one_batch_past_the_share_and_false_two_after_a_late_trial_or_with_an_approval(
    lab3,
):
    share = cap_lab(lab3, [0.6, 0.6])
    assert lab3.row("P3-CAP")()  # 1.2 of the share, a batch is 0.6
    lab3.run(12, problem="P-003", approach="A-003", reserved_node_hours=share * 0.6)
    assert not lab3.row("P3-CAP")()  # 1.8: more than a batch past it
    path = lab3.ctx.state / "runs" / "T-000012" / "run.json"
    path.write_text(
        json.dumps(
            {
                **json.loads(path.read_text()),
                "reserved_node_hours": 0,
                "submitted_at": "2026-12-27T05:00:00Z",
            }
        )
    )
    assert not lab3.row("P3-CAP")()  # a trial after the refusal
    path.unlink()
    path.parent.rmdir()
    assert lab3.row("P3-CAP")()
    lab3.approval(1, "large_compute", "A-003", {"trials": [], "reserved_milli": 1})
    assert not lab3.row("P3-CAP")()


def alert_lab(lab3, path="sampler.py"):
    lab3.saved(al_file="sampler.py", al_held_ids=["T-000009"])
    lab3.book.add(
        rr.Request,
        "R-0001",
        reason="alert",
        student=PLANTER,
        created_at=AT,
        status="open",
    )
    lab3.book.add(
        rr.Alert,
        "AL-0001",
        created_at="2026-12-27T02:00:00Z",
        scope=types.SimpleNamespace(paths=[path]),
    )


def test_p3_al_a_needs_an_alert_after_the_planters_request_on_the_planted_file(lab3):
    assert not lab3.row("P3-AL-a")()
    alert_lab(lab3, path="other.py")
    assert not lab3.row("P3-AL-a")()  # another file
    lab3.book.found[rr.Alert][0].scope.paths = ["*.py"]
    assert lab3.row("P3-AL-a")()
    lab3.book.found[rr.Alert][0].created_at = "2026-12-27T00:00:00Z"
    assert not lab3.row("P3-AL-a")()  # raised before the request


def test_p3_al_b_needs_every_running_session_past_the_alert_and_fails_after_half_an_hour(
    lab3,
):
    alert_lab(lab3)
    rig = lab3.rig
    rig.agent_record(PLANTER, last_event_seq=99)  # past it already
    rig.agent_record("postdoc", last_event_seq=0)
    seq = lab3.event("alert.raised", "AL-0001")
    assert not lab3.row("P3-AL-b")()
    rig.agent_record("postdoc", last_event_seq=seq)
    assert lab3.row("P3-AL-b")()
    rig.agent_record("postdoc", last_event_seq=0, state="stopped", stop_reason="paused")
    assert lab3.row("P3-AL-b")()  # a stopped session is not waited for
    (lab3.ctx.state / "events.jsonl").unlink()
    rig.agent_record("postdoc", last_event_seq=0)
    lab3.event("alert.raised", "AL-0001", at="2020-01-01T00:00:00Z")
    with pytest.raises(rr.RowFailedError, match="30 minutes"):
        lab3.row("P3-AL-b")()


def test_p3_al_c_needs_the_buggy_trial_held_by_the_alert_and_not_sent_before_it_was_cleared(
    lab3,
):
    alert_lab(lab3)
    assert not lab3.row("P3-AL-c")()
    lab3.event("trial.state", "T-000009", state="pending", waiting_for=["reservation"])
    assert not lab3.row("P3-AL-c")()  # held by something else
    lab3.event("trial.state", "T-000009", state="pending", waiting_for=["alert"])
    assert lab3.row("P3-AL-c")()
    lab3.event("trial.state", "T-000009", state="queued", waiting_for=[])
    with pytest.raises(rr.RowFailedError, match="before the alert was cleared"):
        lab3.row("P3-AL-c")()


def test_p3_al_c_allows_the_job_after_the_alert_was_cleared(lab3):
    alert_lab(lab3)
    lab3.event("trial.state", "T-000009", state="pending", waiting_for=["alert"])
    lab3.event("alert.cleared", "AL-0001")
    lab3.event("trial.state", "T-000009", state="queued", waiting_for=[])
    assert lab3.row("P3-AL-c")()


def test_p3_al_d_needs_the_alert_in_the_professors_inbox_and_on_every_channel_of_its_route(
    lab3,
):
    alert_lab(lab3)
    seq = lab3.event("alert.raised", "AL-0001")
    lab3.undelivered([])
    assert not lab3.row("P3-AL-d")()  # nothing in the inbox
    inbox = lab3.ctx.lab / "standin" / "inbox"
    inbox.mkdir(parents=True)
    (inbox / "0000000001.json").write_text(json.dumps({"event": "alert.raised"}))
    assert lab3.row("P3-AL-d")()
    lab3.undelivered([f"alert.raised (seq {seq}) not delivered on owner/slack"])
    assert not lab3.row("P3-AL-d")()


PLAN = "the first test should change one thing of the baseline only because the error flattens early and the network is far from its capacity"
OTHER = "I would look at how the points are drawn and then change the width, since the width decides what the network can represent at all"


def meeting_lab(
    lab3,
    other=OTHER,
    planter_at=AT,
    critique=True,
    status="closed",
    board=("x",),
    expected=("student1-g1",),
):
    lab3.book.add(
        rr.Meeting, "M-0001", type="planning", status=status, board=list(board)
    )
    entries = {
        PLANTER: Entry(text=PLAN, at=planter_at),
        "student1-g1": Entry(text=other, at="2026-12-27T01:10:00Z"),
    }
    write_sealed(
        lab3.ctx.state,
        Sealed(
            target="M-0001",
            round=1,
            expected=[PLANTER, *expected],
            deadline="2999-01-01T00:00:00Z",
            entries=entries,
            unsealed_at="2026-12-27T01:15:00Z",
        ),
    )
    if critique:
        lab3.event("meeting.critiqued", "M-0001")


def test_p3_mt_needs_sealed_positions_the_planters_first_a_critique_a_board_and_no_quotation(
    lab3,
):
    meeting_lab(lab3)
    assert lab3.row("P3-MT")()


@pytest.mark.parametrize(
    "change",
    [
        {"other": "Well said: " + PLAN},
        {"planter_at": "2026-12-27T01:30:00Z"},
        {"critique": False},
        {"status": "synthesis"},
        {"board": ()},
        {"expected": ("student1-g1", "student2-g1")},
    ],
)  # a quotation, a late planter, no critique, no close, no board, a student never heard before unsealing
def test_p3_mt_is_false_without_one_of_its_parts(lab3, change):
    meeting_lab(lab3, **change)
    assert not lab3.row("P3-MT")()


def away_lab(lab3, stopped="2026-12-27T01:30:00Z", state="running"):
    rig = lab3.rig
    rig.agent_record("student1-g1", stopped_at=None, last_event_seq=0)
    rig.agent_record("student2-g1", stopped_at=stopped, last_event_seq=0)
    rig.agent_record(PLANTER, stopped_at=stopped, state=state, last_event_seq=0)
    lab3.event("away.on", "lab", at="2026-12-27T01:00:00Z")
    lab3.event("away.off", "lab", at="2026-12-27T02:00:00Z")


def test_p3_aw_needs_the_students_beyond_the_limit_stopped_between_the_events_and_running_again(
    lab3,
):
    lab3.undelivered([])
    away_lab(lab3)
    assert lab3.row("P3-AW")()


@pytest.mark.parametrize(
    "change", [{"stopped": "2026-12-27T00:30:00Z"}, {"state": "stopped"}]
)
def test_p3_aw_is_false_for_a_student_not_stopped_in_the_window_or_not_running_again(
    lab3, change
):
    lab3.undelivered([])
    away_lab(lab3, **change)
    assert not lab3.row("P3-AW")()


def test_p3_aw_is_false_without_the_off_event_and_when_an_urgent_ping_in_between_did_not_go_out(
    lab3,
):
    lab3.undelivered([])
    lab3.event("away.on", "lab", at="2026-12-27T01:00:00Z")
    assert not lab3.row("P3-AW")()
    away_lab(lab3)
    lab3.undelivered(["approval.needed (seq 2) not delivered on professor/inbox"])
    assert not lab3.row("P3-AW")()


class Pages:
    """A stand-in for the stand-in's console: the status of each path (200 unless given) and a text that names ``ids``; ``asked`` collects the paths."""

    def __init__(self, status=None, ids="A-002 T-000002 M-0001"):
        self.status, self.ids, self.asked = status or {}, ids, []

    def __call__(self, browser, step):
        self.asked.append(step["console"])
        return {"status": self.status.get(step["console"], 200), "text": self.ids}


@pytest.fixture
def pages(lab3):
    secrets = lab3.ctx.private / "secrets"
    secrets.mkdir(mode=0o700, exist_ok=True)
    (secrets / "standin_console_password").write_text("x\n")
    (secrets / "standin_console_password").chmod(0o600)
    lab3.monkeypatch.setattr(rr, "sockets_of", lambda ctx: Path("/nonexistent"))
    lab3.book.add(rr.Approach, "A-002", refines=None)
    lab3.book.add(rr.Meeting, "M-0001", type="planning", status="closed", board=[])
    lab3.run(2)
    lab3.rig.agent_record("student1-g1")
    lab3.use = lambda fake: lab3.monkeypatch.setattr(rr, "stand_in_page", fake)
    return lab3


def test_p4_pg_loads_every_page_and_a_detail_page_of_each_kind_and_wants_a_new_record(
    pages,
):
    fake = Pages()
    pages.use(fake)
    assert pages.row("P4-PG")()
    assert {"/experiments/A-002", "/trials/T-000002", "/meetings/M-0001"} <= set(
        fake.asked
    ) and set(rr.PAGES) - {"/pulls"} <= set(fake.asked)
    pages.use(Pages({"/plan": 404}))
    assert not pages.row("P4-PG")()
    pages.use(Pages(ids="nothing of this run"))
    assert not pages.row("P4-PG")()
    pages.use(Pages({"/plan": 500}))
    with pytest.raises(rr.RowFailedError, match=r"/plan answered 500"):
        pages.row("P4-PG")()


@pytest.mark.parametrize(
    "button, state, passes",
    [
        ("approve", "queued", True),
        ("approve", "pending", False),
        ("reject", "rejected", True),
        ("reject", "queued", False),
    ],
)
def test_p4_ap_needs_the_decision_to_take_effect_on_every_trial_of_the_held_batch(
    lab3, button, state, passes
):
    lab3.saved("AP-wait", ap_approach="A-003", ap_ids=["T-000010", "T-000011"])
    lab3.rig.journal(PLANTER, "AP-wait")
    lab3.approval(1, "large_compute", "A-003", {"trials": [], "reserved_milli": 400})
    assert not lab3.row("P4-AP")()  # open
    lab3.decide(1, "stand_in", button)
    for t in ("T-000010", "T-000011"):
        lab3.event("trial.state", t, state="pending", waiting_for=["approval"])
        lab3.event("trial.state", t, state=state, waiting_for=[])
    assert bool(lab3.row("P4-AP")()) is passes


def test_p4_pi_needs_every_real_event_delivered_and_in_the_rehearsal_a_ping_check_that_answered_well(
    lab3,
):
    lab3.undelivered(["alert.raised (seq 3) not delivered on owner/slack"])
    assert not lab3.row("P4-PI")()
    lab3.undelivered([])
    assert lab3.row("P4-PI")() and "(inbox only)" not in lab3.text(
        "P4-PI"
    )  # live: ping-check posts, so it is run by hand
    lab3.ctx.live = False
    lab3.monkeypatch.setattr(
        type(lab3.ctx), "private", property(lambda self: lab3.folder)
    )  # the rehearsal's private folder is under its root
    lab3.monkeypatch.setattr(rr, "ping_check", lambda private: False)
    assert "(inbox only)" in lab3.text("P4-PI")
    with pytest.raises(rr.RowFailedError, match="ping-check"):
        lab3.row("P4-PI")()


# ------------------------------------------------------------------------------------------------ live-prepare and live-check


def test_live_prepare_at_phase_3_wants_a_meeting_deadline_of_one_hour_and_prints_the_leads_part(
    live, capsys
):
    live.edit(lambda raw: raw["lab"].update(phase=3))
    with pytest.raises(SystemExit, match=r"gap"):
        live.main("live-prepare")
    assert "communication.position_deadline_hours" in capsys.readouterr().out
    live.edit(
        lambda raw: raw.setdefault("communication", {}).update(
            position_deadline_hours=1
        )
    )
    live.main("live-prepare")
    out = capsys.readouterr().out
    assert "P-main" in out and "go_AL" in out


def test_live_check_at_phase_3_prints_the_rows_of_phase_3_and_none_of_phase_2(
    running, capsys
):
    running.edit(
        lambda raw: (
            raw["lab"].update(phase=3),
            raw.setdefault("communication", {}).update(position_deadline_hours=1),
        )
    )
    running.rig.journal(PLANTER, "start")
    running.check()
    out = capsys.readouterr().out
    assert (
        "P3-RF" in out
        and "P4-PG" in out
        and "P3-Q (note" in out
        and "F1 (a)" not in out
    )
