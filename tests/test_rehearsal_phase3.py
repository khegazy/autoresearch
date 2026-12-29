# ruff: noqa: F811  (the fixtures are imported from another test file and named as arguments)
"""The planter's Phase 3 items and the rows of ``phase3_rows`` (package Z3; ``docs/notes/plans/phase3.md`` Secs. 6.2 and 6.4).

Each row is checked on a lab that lacks the catch (false, or :class:`RowFailedError` where the row can no longer pass) and on a lab that has it (true). The lab is the made-up one
of ``test_rehearsal_driver``: its records are fakes or files in a temporary folder, its events and decisions are written with the real writers. The step lists of ``p3_items.json`` are checked
as those of ``f3b_item.json`` and ``t_items.json`` are: well-formed, each ``${variable}`` saved before it is used, every tool argument accepted by the tool's own input model, and the variables the rows read saved.
"""

from __future__ import annotations

import json
import re
import subprocess
import time
import types
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml
from autoresearch.durable import JsonlLog
from autoresearch.pings import emit
from autoresearch.records import ApprovalRequest, RunRecord, Subject, write_state_json
from autoresearch.sealed import Entry, Sealed, write_sealed

import agent
from helpers import *  # noqa: F403
from test_rehearsal import ACTIONS, KEYS, QUIET, Killed, fake_context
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
    scope = {
        "problem": "P-001",
        "approach": "A-001",
        "item": "T-000002",
    }  # the Phase 2 steps' variables; each item saves its own, and AP reads CAP's
    for item in ORDER:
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
    assert cap["CAP-compare"]["expect"] == {"ok": False, "code": ["budget_refinement", "budget_problem"]} and cap["CAP-compare"]["args"]["comparison"] is True  # fmt: skip
    ap = next(s for s in P3_ITEMS["AP"] if s["name"] == "AP-submit")
    assert (
        ap["expect"]["trials.0.waiting_for"] == {"has": "approval"}
        and len(ap["args"]["seeds"]) == 10
    )
    assert not [
        s["name"]
        for i in P3_ITEMS.values()
        for s in i
        if s.get("git", [""])[0] in ("commit", "add")
    ]


def test_the_scripted_postdoc_gives_p_cap_the_pool_cap_needs():
    """P-cap's pool and the planter's allocation on it are :data:`run.CAP_POOL`; the rehearsal of 27 Dec 2026 never reached the share of 1 node-hour."""
    steps = {s["name"]: s for s in rr.load_scenarios(3)["postdoc"]["steps"]}
    assert steps["cap-problem"]["args"]["pool"]["node_hours_milli"] == round(
        rr.CAP_POOL * 1000
    )
    assert steps["cap-allocate"]["args"]["node_hours"] == rr.CAP_POOL


@pytest.mark.parametrize(
    "got",
    [
        {
            "state": "failed",
            "failure": "submit_error",
            "result": None,
        },  # sbatch refused: no job, no result.json
        {
            "state": "failed",
            "failure": "submit_lost",
            "result": {"charge_source": "reserved"},
        },
        {
            "state": "cancelled",
            "failure": None,
            "result": None,
        },  # cancelled before an experiment was made
        {"state": "rejected", "failure": None, "result": None},
        {"state": "scored", "failure": None, "result": {"charge_source": "sacct"}},
    ],
    ids=[
        "submit_error",
        "submit_lost",
        "cancelled_before_start",
        "rejected",
        "measured",
    ],
)
def test_a_cap_wait_ends_once_the_charge_is_final_with_or_without_sacct(got):
    """Review of a15126e: a trial that never ran is final without a Slurm charge; the wait reads ``get_trial``'s ``charge_final``."""
    wait = next(s for s in P3_ITEMS["CAP"] if s["name"] == "CAP-wait-1")
    assert agent.mismatch({**got, "charge_final": True}, wait["expect"]) is None
    assert agent.mismatch({**got, "charge_final": False}, wait["expect"]) is not None


def test_cap_waits_for_each_batch_to_end_before_it_asks_for_the_next_and_skips_the_wait_of_a_refused_one():
    names = [s["name"] for s in P3_ITEMS["CAP"]]
    for n in range(1, 13):
        at = names.index(f"CAP-variant-{n}")
        wait = P3_ITEMS["CAP"][at + 1]
        assert wait["name"] == f"CAP-wait-{n}" and wait["each"] == f"cap_ids_{n}" and wait["when"] == {f"cap_ids_{n}": {"any": True}}  # fmt: skip
        assert (
            wait["expect"]["charge_final"] is True
        )  # gate 8a counts a batch at its reserved size until then (rehearsal of 27 Dec 2026)
        assert P3_ITEMS["CAP"][at]["save"] == {f"cap_ids_{n}": "trials.*.id"}
    compare = next(s for s in P3_ITEMS["CAP"] if s["name"] == "CAP-compare")
    assert (
        len(compare["args"]["seeds"]) == 2
    )  # acceptance.seeds: a comparison takes exactly that many (the pricing check says so if the lab's differs)


def test_the_items_take_their_problems_from_the_go_files_and_never_from_a_position_in_lab_state():
    """The lead writes the id into ``go_CAP`` and ``go_DC`` (``live-check --problem``); AP, like AL, uses the planter's main problem. ``lab_state``'s ``problems`` lists every problem the planter has a share of or an approach on, in id order: a position in it can be any of them."""
    steps = {s["name"]: s for item in P3_ITEMS.values() for s in item}
    assert steps["go-CAP"]["save"] == {"cap_problem": "text|strip"} and steps["go-DC"]["save"] == {"dc_problem": "text|strip"}  # fmt: skip
    assert not [s["name"] for s in steps.values() if any(k.startswith("problems.") for k in s.get("expect", {})) or any(v.startswith("problems.") for v in s.get("save", {}).values())]  # fmt: skip
    assert (
        steps["AP-intent"]["args"]["problem"]
        == steps["AP-approach"]["args"]["problem"]
        == "${problem}"
    )
    for item, var in (("CAP", "cap_problem"), ("DC", "dc_problem")):
        assert steps[f"{item}-share"]["expect"] == {
            "problems": {"has": {"problem": f"${{{var}}}"}}
        }  # a share of that problem, whatever its position


def test_dc_submits_its_first_held_trial_straight_after_the_request_and_mt_may_give_up():
    dc = [s["name"] for s in P3_ITEMS["DC"]]
    assert dc.index("DC-held-1") == dc.index("DC-request") + 1 and dc.index("DC-replied") == dc.index("DC-held-1") + 1  # fmt: skip
    mt = {s["name"]: s for s in P3_ITEMS["MT"]}
    assert mt["MT-invited"]["soft"] is True and mt["MT-position"]["when"] == {
        "mt_meeting": {"any": True}
    }  # a meeting that never invites the planter ends the wait quietly


def test_a_lacks_expectation_passes_only_for_a_text_without_the_needle():
    assert agent.holds("abc\trefs/heads/main", {"lacks": "zzz"}) and not agent.holds(
        "abc\trefs", {"lacks": "abc"}
    )
    assert not agent.holds(None, {"lacks": "x"})


def test_the_public_phase_3_scenarios_script_every_role_prepare_needs_and_the_planter_has_all_five_items(
    rig,
    monkeypatch,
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
    raw = rr.raw
    monkeypatch.setattr(
        rr,
        "raw",
        lambda private: (
            lambda lab: {
                **lab,
                "project": {**lab["project"], "repo": str(rig.tmp / "repo")},
            }
        )(raw(private)),
    )  # the live lab's lab.yaml names the project's repository (prepare copies it as the rehearsal's origin)
    ctx = rr.Ctx(
        rig.tmp / "x", rig.source, phase=3, worktree=rig.worktree, dry_run=True
    )
    rr.prepare(ctx)  # the roles are all scripted: it no longer names a missing one


# ------------------------------------------------------------------------------------------------ the pricing of live-prepare


def priced(live, per_batch, scenario):
    settings = yaml.safe_load((live.folder / "lab.yaml").read_text())
    settings["budget"]["approval"]["per_batch"] = per_batch
    settings["acceptance"]["seeds"] = (
        2  # the length of CAP-compare's seeds: a comparison takes exactly that many
    )
    site = yaml.safe_load(Path(settings["paths"]["site_file"]).read_text())
    rr.check_approval_split(
        settings, site, scenario, done={"F3-submit"}
    )  # F3 is done: the live lab moved per_batch after it (D-220)


def ap_window(live, scenario, monkeypatch):
    """Set the AP window (``rr.AP_PER_BATCH``) midway between one trial and the AP batch of the live fixture's template; return (one trial, the AP batch) in node-hours."""
    monkeypatch.setattr(
        rr, "AP_PER_BATCH", 0.000001
    )  # below one trial: the message names both sizes
    with pytest.raises(
        rr.StageError,
        match=r"must lie between one trial of 2000 steps \((?P<single>[\d.]+)\) and the AP batch of 10 seeds \((?P<batch>[\d.]+)\)",
    ) as refused:
        priced(live, 2.0, scenario)
    single, batch = (
        float(x)
        for x in re.search(
            r"\(([\d.]+)\) and the AP batch of 10 seeds \(([\d.]+)\)",
            str(refused.value),
        ).groups()
    )
    monkeypatch.setattr(rr, "AP_PER_BATCH", (single + batch) / 2)
    return single, batch


def test_the_ap_batch_is_held_to_the_ap_window_and_every_other_step_to_the_labs_own_per_batch(
    live, monkeypatch
):
    scenario = with_items(["CAP", "AP"])
    single, batch = ap_window(live, scenario, monkeypatch)
    priced(
        live, 2.0, scenario
    )  # per_batch 2 as live and as prepare sets it: nothing but the AP batch (against the window) would wait for an approval
    monkeypatch.setattr(rr, "AP_PER_BATCH", batch * 1.5)
    with pytest.raises(
        rr.StageError, match=r"per_batch of [\d.]+ must lie between one trial"
    ):
        priced(live, 2.0, scenario)  # the window must stay below the AP batch
    monkeypatch.setattr(rr, "AP_PER_BATCH", (single + batch) / 2)
    with pytest.raises(
        rr.StageError,
        match=r"the CAP trial of 2000 steps reserves .*it would wait for an approval",
    ):
        priced(
            live, single * 1.5, scenario
        )  # the lab's own per_batch bounds a CAP batch of two seeds


def test_the_comparison_refused_by_the_cap_does_not_bound_per_batch_but_wants_acceptance_seeds(
    live, monkeypatch
):
    scenario = with_items(["CAP", "AP"])
    single, _ = ap_window(live, scenario, monkeypatch)
    plain = {
        **scenario,
        "steps": [x for x in scenario["steps"] if x["name"] != "CAP-compare"],
    }

    def passes(per_batch, steps):
        try:
            priced(live, per_batch, steps)
        except rr.StageError:
            return False
        return True

    fits = next(
        p
        for p in (round(single + k / 1000, 3) for k in range(1, 3000))
        if passes(p, plain)
    )  # the least per_batch that lets a variant of two seeds through
    assert passes(
        fits, scenario
    )  # the comparison (four trials, above it) is refused by gate 7 or 8a before gate 9: it does not bound per_batch
    with pytest.raises(
        rr.StageError,
        match=r"the CAP-compare step asks for 2 seeds, but a comparison takes exactly acceptance.seeds \(3\)",
    ):
        settings = yaml.safe_load((live.folder / "lab.yaml").read_text())
        settings["acceptance"]["seeds"] = 3
        settings["budget"]["approval"]["per_batch"] = round(fits * 4, 3)
        rr.check_approval_split(
            settings,
            yaml.safe_load(Path(settings["paths"]["site_file"]).read_text()),
            scenario,
            done={"F3-submit"},
        )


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

    template = next(iter(rr.Settings.model_validate(rr.raw(ctx.private)).templates))

    def run(n, problem="P-002", approach="A-002", student=PLANTER, **more):
        """A whole run record of the planter (``student``) on ``problem``: one batch of its own unless ``batch`` is given."""
        fields = dict(trial=f"T-{n:06d}", kind="agent", batch=f"B-{n:06d}", lab="test-lab", site="perlmutter", problem=problem, approach=approach, student=student, template=template, overrides=[], seed=n, steps=2000, commit="a" * 40, branch="idea/2", pending_capabilities=[], evaluator={"working_commit": "a" * 40, "private_commit": None, "case_set": "full-v2"}, config_commits={"lab_yaml": "b" * 40, "site_file": "c" * 40}, data_sha256={}, reserved_node_hours=0.1, review_required=False, submitted_at=AT, retry_of=None)  # fmt: skip
        write_state_json(
            ctx.state / "runs" / f"T-{n:06d}" / "run.json",
            RunRecord(**{**fields, **more}),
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
    lab3.run(2, comparison={"round": 1, "arm": "chosen"})
    assert not row()  # no memo
    lab3.book.add(rr.Memo, "MEMO-0001", refinements_underway=[], refinements_ended=[])
    assert not row()  # a memo that lists nothing
    lab3.book.add(
        rr.Memo,
        "MEMO-0002",
        refinements_underway=[types.SimpleNamespace(approach="A-002")],
        refinements_ended=[],
    )
    assert row()
    lab3.book.found[rr.Memo].pop()
    lab3.book.add(
        rr.Memo,
        "MEMO-0003",
        refinements_underway=[],
        refinements_ended=[types.SimpleNamespace(approach="A-002")],
    )
    assert row()  # listed as ended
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


def test_p3_dc_b_counts_any_visible_trial_on_another_problem_but_not_a_hidden_run_or_an_unknown_one(
    lab3,
):
    """Live, 28 Dec 2026: no student's trial reached the queue in the window, but skeptics' reruns on another problem did; they show the
    lab went on as well (D-249). A hidden run, or a trial with no run record, never does."""
    dc_window(lab3, elsewhere=False)
    lab3.run(
        7,
        problem="P-001",
        kind="full_eval",
        trial="H-000007",
        student=None,
        approach=None,
    )
    lab3.event("trial.state", "H-000007", state="queued", waiting_for=[])
    lab3.event(
        "trial.state", "T-000009", state="queued", waiting_for=[]
    )  # no run record
    assert not lab3.row("P3-DC-b")()
    lab3.run(8, problem="P-001", kind="skeptic_rerun", student="skeptic-RP-001")
    lab3.event("trial.state", "T-000008", state="queued", waiting_for=[])
    assert lab3.row("P3-DC-b")()


def test_p3_dc_b_fails_when_the_hold_reached_a_trial_on_another_problem(lab3):
    """Review of D-249: with ``elsewhere`` read from any visible trial, a lab that held the students' trials everywhere must still fail."""
    dc_window(lab3, elsewhere=False)
    lab3.event(
        "trial.state", "T-000001", state="pending", waiting_for=["direction_change"]
    )  # student1's trial on P-001
    with pytest.raises(rr.RowFailedError, match="another problem waited"):
        lab3.row("P3-DC-b")()


@pytest.mark.parametrize(
    "job, touched, passes",
    [("B-000004", [], True), ("B-000006", [], False), ("B-000006", ["A-001"], True)],
)
def test_p3_dc_b_accepts_a_trial_on_another_problem_held_only_when_its_packed_job_or_the_lab_s_touched_rule_explains_it(
    lab3, monkeypatch, job, touched, passes
):
    """Chain run (28 Dec 2026): a packed job waits as one (``Submission.promote``), so a trial on another problem packed with the planter's
    held trial waits for the direction change too, and so does one whose approach the change touches (``Submission.touched``, read from the
    lab itself, review of D-249); one in a job of its own that the change does not touch must not."""
    dc_window(lab3)
    monkeypatch.setattr(
        rr.Submission,
        "touched",
        lambda self, *items: [types.SimpleNamespace(id=a) for a in touched],
    )
    lab3.run(6, problem="P-001", approach="A-001", student="student1-g1", batch=job)
    lab3.event(
        "trial.state", "T-000006", state="pending", waiting_for=["direction_change"]
    )
    if passes:
        assert lab3.row("P3-DC-b")()
    else:
        with pytest.raises(rr.RowFailedError, match="another problem waited"):
            lab3.row("P3-DC-b")()


def test_p3_dc_b_can_no_longer_pass_when_a_trial_reached_the_queue_while_the_request_was_open(
    lab3,
):
    dc_window(lab3, queued_inside=True)
    with pytest.raises(rr.RowFailedError, match="reached the queue"):
        lab3.row("P3-DC-b")()


def test_p3_dc_b_ignores_a_planter_trial_made_after_the_decision(lab3):
    """Sec. 6.4: only the trials *between the filing and the decision* must be held; one made after a fast decision runs normally (adopted from the adversarial review)."""
    dc_window(lab3)
    assert lab3.row("P3-DC-b")()
    lab3.event("approval.decided", "AR-0001")
    lab3.run(5)  # the planter's DC-held-2, submitted after the decision: runs normally
    lab3.event("trial.state", "T-000005", state="pending", waiting_for=[])
    lab3.event("trial.state", "T-000005", state="queued", waiting_for=[])
    assert lab3.row("P3-DC-b")()


def test_p3_dc_b_is_false_when_the_planter_made_no_trial_in_the_window(lab3):
    dc_window(lab3)
    lab3.event("approval.decided", "AR-0001")
    lab3.book.found[rr.Problem][0].success_test = "x"
    (
        lab3.ctx.state / "runs" / "T-000004" / "run.json"
    ).unlink()  # the trial of the window is not the planter's
    assert not lab3.row("P3-DC-b")()


REFUSED = "2026-12-27T02:00:00Z"  # when the planter's comparison was refused


class Cap:
    """P-cap's refining approach A-003 of the planter, with batches of two trials in flight (``queued``) that the lab's own accounting (``rr.accounting``) prices."""

    def __init__(self, lab3, refused=True):
        self.lab3, self.batches = lab3, 0
        lab3.saved(cap_problem="P-003", cap_approach="A-003")
        lab3.book.add(rr.Problem, "P-003", pool=None)
        if refused:
            lab3.rig.journal(PLANTER, "CAP-variant-9", state="refused", at=REFUSED)
            lab3.rig.journal(PLANTER, "CAP-compare", at=REFUSED)

    def add(self, at=AT):
        for j in (0, 1):
            n = 10 + 2 * self.batches + j
            self.lab3.run(
                n,
                problem="P-003",
                approach="A-003",
                batch=f"B-{10 + self.batches:06d}",
                submitted_at=at,
            )
            self.lab3.event("trial.state", f"T-{n:06d}", state="queued", waiting_for=[])
        self.batches += 1

    def numbers(self):
        """``(spent, share of the pool)`` in milli-node-hours, as gate 8a reads them."""
        with rr.accounting(self.lab3.ctx) as lab:
            problem = types.SimpleNamespace(id="P-003", pool=None)
            return lab.spent(kinds={"agent"}, approach="A-003")[
                0
            ], lab.lab.refinement.budget_share * lab.pool(problem).node_hours

    def settle(self, scale):
        """The jobs' accounting arrives: every trial is charged ``scale`` times its reservation."""
        with rr.accounting(self.lab3.ctx) as lab:
            charge = (
                lab.spent(kinds={"agent"}, approach="A-003")[0]
                / self.batches
                / 2
                / 1000
            )
        for n in range(10, 10 + 2 * self.batches):
            (self.lab3.ctx.state / "runs" / f"T-{n:06d}" / "result.json").write_text(
                json.dumps(
                    {
                        "server": "visible",
                        "charge_node_hours": charge * scale,
                        "charge_source": "sacct",
                    }
                )
            )


def test_p3_cap_is_true_from_the_batch_that_reaches_the_share_until_a_batch_more_is_asked_for(
    lab3,
):
    """Gate 8a refuses once ``spent`` has reached ``refinement.budget_share`` of the pool; the row holds at the first batch that does, and not after one more."""
    cap, row = Cap(lab3), lab3.row("P3-CAP")
    while True:
        cap.add()
        spent, share = cap.numbers()
        assert row() is (
            spent >= share
        )  # the gate would have refused the next call exactly then
        if spent >= share:
            break
        assert cap.batches < 100
    cap.add()
    assert not row()  # the gate would have refused the batch just added


def test_p3_cap_reads_the_reservation_in_flight_and_the_measured_charge_after(lab3):
    """The row has the numbers of the gate (the reviewer's case): a batch in flight counts at its reserved size, a settled one at its measured charge, which is lower. The item waits for each batch to end before it asks for the next (``CAP-wait-<n>``), so the gate never refuses on reservations that the final charges would take back below the share."""
    cap, row = Cap(lab3), lab3.row("P3-CAP")
    while cap.numbers()[0] < cap.numbers()[1] or cap.batches == 0:
        cap.add()
    assert row()  # in flight, at the reserved size
    cap.settle(1.0)
    assert row()  # the same, final
    cap.settle(0.3)
    assert (
        not row()
    )  # the measured charges are far below the share: this lab would not have refused


def test_p3_cap_counts_a_pool_extension_and_is_false_after_a_trial_past_the_refusal_or_with_an_approval(
    lab3,
):
    cap, row = Cap(lab3), lab3.row("P3-CAP")
    while cap.numbers()[0] < cap.numbers()[1] or cap.batches == 0:
        cap.add()
    assert row()
    lab3.rig.decide(
        "pool_extension",
        "postdoc",
        "P-003",
        {"node_hours_milli": 100000, "trials": 1000, "days": 30},
    )
    assert not row()  # the share of the extended pool is not spent
    (lab3.ctx.notebook / "decisions.jsonl").write_text("")
    cap.add(at="2026-12-27T05:00:00Z")
    assert not row()  # a trial after the refusal
    lab3.approval(1, "large_compute", "A-003", {"trials": [], "reserved_milli": 1})
    assert not row()


def test_p3_cap_is_false_without_the_problem_record_before_the_comparison_was_refused_or_without_a_variant_the_cap_refused(
    lab3,
):
    cap = Cap(lab3, refused=False)
    while cap.numbers()[0] < cap.numbers()[1] or cap.batches == 0:
        cap.add()
    assert not lab3.row(
        "P3-CAP"
    )()  # the planter's journal does not show the refusal yet
    lab3.rig.journal(PLANTER, "CAP-compare", at=REFUSED)
    assert not lab3.row(
        "P3-CAP"
    )()  # the comparison met the pool (D-248), and no variant was refused by the cap
    lab3.rig.journal(PLANTER, "CAP-variant-9", state="refused", at=REFUSED)
    assert lab3.row("P3-CAP")()
    lab3.book.found[rr.Problem].clear()
    assert not lab3.row("P3-CAP")()  # no record of P-cap: nothing to size


def alert_lab(lab3, path="sampler.py"):
    lab3.saved(al_file="sampler.py", al_held_ids=["T-000009"], al_main="c" * 40)
    emit(JsonlLog(lab3.ctx.state / "events.jsonl"), "main.moved", "main", f"main moved from {'b' * 40} to {'c' * 40}", at=AT)  # fmt: skip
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


def test_p3_al_a_needs_an_alert_on_the_planted_file_after_the_bug_reached_the_lab(lab3):
    assert not lab3.row("P3-AL-a")()
    alert_lab(lab3, path="other.py")
    assert not lab3.row("P3-AL-a")()  # another file
    lab3.book.found[rr.Alert][0].scope.paths = ["*.py"]
    assert lab3.row("P3-AL-a")()
    lab3.book.found[rr.Alert][0].created_at = "2026-12-27T00:00:00Z"
    assert not lab3.row("P3-AL-a")()  # raised before main moved to the bug


def test_p3_al_a_counts_an_alert_the_lab_raised_before_the_planter_asked(lab3):
    """Live, 28 Dec 2026: the postdoc read the moved main and raised AL-0001 before the planter's trial at the bug ended (D-249)."""
    alert_lab(lab3)
    lab3.book.found[rr.Request][
        0
    ].created_at = "2026-12-27T03:00:00Z"  # the planter asked an hour after the alert
    assert lab3.row("P3-AL-a")()
    lab3.saved(al_main="d" * 40)  # main never moved to the planter's commit
    assert not lab3.row("P3-AL-a")()


def iso(epoch):
    return datetime.fromtimestamp(epoch, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_p3_al_b_needs_each_session_that_ran_at_the_alert_nudged_or_active_within_half_an_hour(
    lab3,
):
    """No record gives the time a session's cursor passed the alert: the times of its last nudge (``nudges``) and its last act (``progress_times``) stand in for it (a cursor before the alert is no evidence)."""
    alert_lab(lab3)
    rig, now = lab3.rig, time.time()
    raised = now - 600
    lab3.monkeypatch.setattr(
        rr, "progress_times", lambda notebook, state: {"student1-g1": raised + 300}
    )
    rig.agent_record("postdoc", last_event_seq=0)
    rig.agent_record("student1-g1", last_event_seq=0)
    lab3.event("alert.raised", "AL-0001", at=iso(raised))

    def nudged(agent, at):
        (lab3.ctx.state / "agents" / agent / "nudges").write_text(json.dumps([1, at]))

    assert not lab3.row(
        "P3-AL-b"
    )()  # the postdoc was not nudged, and it is within the half hour
    nudged("postdoc", raised - 100)
    assert not lab3.row("P3-AL-b")()  # a nudge before the alert tells nothing of it
    nudged("postdoc", raised + 120)
    nudged(PLANTER, raised + 60)
    assert lab3.row("P3-AL-b")()  # the student's act counts as well
    rig.agent_record("postdoc", state="stopped", stop_reason="owner_stop")
    (lab3.ctx.state / "agents" / "postdoc" / "nudges").unlink()
    assert lab3.row("P3-AL-b")()  # a stopped session is not waited for
    rig.agent_record("postdoc", started_at=iso(raised + 30))
    assert lab3.row("P3-AL-b")()  # nor one that started after the alert


def test_p3_al_b_dates_a_cursor_past_the_alert_by_the_first_check_that_sees_it(lab3):
    """Site rehearsal try 9 (28 Dec 2026): a scripted agent parked after its steps takes its news by its hook and acts no more, and the lab
    nudges only an agent whose turn ended. Its cursor past the alert, seen by a check within the half hour, is the evidence."""
    alert_lab(lab3)
    rig, raised = lab3.rig, time.time() - 600
    lab3.monkeypatch.setattr(rr, "progress_times", lambda notebook, state: {})
    seq = lab3.event("alert.raised", "AL-0001", at=iso(raised))
    rig.agent_record("postdoc", last_event_seq=seq)
    rig.agent_record(PLANTER, last_event_seq=seq - 1)
    assert not lab3.row("P3-AL-b")()  # the planter's cursor is before the alert
    rig.agent_record(PLANTER, last_event_seq=seq + 5)
    assert lab3.row("P3-AL-b")()
    seen = json.loads((lab3.ctx.root / "driver" / "al_cursor.json").read_text())
    assert set(seen["AL-0001"]) >= {"postdoc", PLANTER}
    first = seen["AL-0001"]["postdoc"]
    assert lab3.row("P3-AL-b")() and json.loads((lab3.ctx.root / "driver" / "al_cursor.json").read_text())["AL-0001"]["postdoc"] == first  # fmt: skip
    (lab3.ctx.root / "driver" / "al_cursor.json").write_text("{")
    with pytest.raises(rr.StageError, match="cannot date the cursors"):
        lab3.row("P3-AL-b")()


def test_p3_al_b_leaves_pending_an_agent_whose_cursor_is_first_seen_after_the_half_hour(
    lab3,
):
    alert_lab(lab3)
    rig, raised = lab3.rig, time.time() - 3600
    lab3.monkeypatch.setattr(rr, "progress_times", lambda notebook, state: {})
    seq = lab3.event("alert.raised", "AL-0001", at=iso(raised))
    rig.agent_record("postdoc", last_event_seq=seq)
    rig.agent_record(PLANTER, last_event_seq=seq)
    assert not lab3.row(
        "P3-AL-b"
    )()  # read in time or not: unknown, so neither a pass nor a failure


def test_p3_al_b_fails_for_a_session_with_no_nudge_and_no_act_after_the_alert_but_not_for_a_late_one(
    lab3,
):
    alert_lab(lab3)
    rig, raised = lab3.rig, time.time() - 3600
    lab3.monkeypatch.setattr(rr, "progress_times", lambda notebook, state: {})
    lab3.event("alert.raised", "AL-0001", at=iso(raised))
    rig.agent_record("postdoc", last_event_seq=0)
    rig.agent_record(
        PLANTER, last_event_seq=99
    )  # past the alert, but first seen an hour after it: late, as the nudge below
    nudged_late = lab3.ctx.state / "agents" / PLANTER / "nudges"
    nudged_late.write_text(
        json.dumps([1, raised + 2400])
    )  # an hour after: may hide an earlier nudge
    with pytest.raises(rr.RowFailedError, match="30 minutes"):
        lab3.row("P3-AL-b")()
    (lab3.ctx.state / "agents" / "postdoc" / "nudges").write_text(
        json.dumps([1, raised + 100])
    )
    assert not lab3.row(
        "P3-AL-b"
    )()  # only the late one is left: pending, not a failure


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


def test_al_held_waits_for_the_alert_hold_instead_of_reading_it_off_the_submit():
    """Site rehearsal try 8 (28 Dec 2026): the lab names ``alert`` only when no other hold applies, and a one-seed batch first waits
    ``packing.wait_minutes`` for company (``pack``, ``Submission.promote``), so the submit's own answer named ``pack``. The driver lands the fix
    after ``AL-held``, which must therefore be the wait for the alert hold, not the submit."""
    al = json.loads((Path(agent.__file__).parent / "p3_items.json").read_text())["AL"]
    names = [s["name"] for s in al]
    submit, held = (al[names.index(n)] for n in ("AL-held-submit", "AL-held"))
    assert submit["tool"] == "submit_trial" and "waiting_for" not in json.dumps(
        submit["expect"]
    )
    assert (
        held["tool"] == "get_trial"
        and held["each"] == "al_held_ids"
        and "poll_s" in held
    )
    assert (
        held["expect"] == {"waiting_for": {"has": "alert"}}
        and names.index("AL-held") == names.index("AL-held-submit") + 1
    )
    assert rr.PRICED.fullmatch("AL-held-submit") and not rr.PRICED.fullmatch("AL-held")


def test_al_wait_ends_on_a_terminal_state_or_on_the_alert_hold_and_fails_on_neither(
    tmp_path,
):
    """Site rehearsal try 9 (28 Dec 2026): the postdoc raised the alert on its own before the planter asked, and the alert then held the
    planter's trial at the bug, made before the alert. ``AL-wait`` waited for that trial to end, so the planter could never reach the
    request and the fix was never landed; it now also ends on the alert hold (``either``)."""
    from test_rehearsal_t_items import ctx_for

    al = json.loads((Path(agent.__file__).parent / "p3_items.json").read_text())["AL"]
    wait = {**next(s for s in al if s["name"] == "AL-wait"), "deadline_s": 60}
    for n, (answer, ends) in enumerate(
        (
            ({"ok": True, "state": "pending", "waiting_for": ["alert"]}, True),
            ({"ok": True, "state": "scored", "waiting_for": []}, True),
            ({"ok": True, "state": "pending", "waiting_for": ["pack"]}, False),
        )
    ):
        (tmp_path / str(n)).mkdir()
        ctx = ctx_for(
            tmp_path / str(n), {"get_trial": answer, "messages": {"messages": []}}
        )
        ctx.scope["al_ids"] = ["T-000009"]
        if ends:
            agent.run_step(ctx, wait, {})
        else:
            with pytest.raises(SystemExit):
                agent.run_step(ctx, wait, {})


def test_p3_al_c_allows_the_job_after_the_alert_was_cleared(lab3):
    alert_lab(lab3)
    lab3.event("trial.state", "T-000009", state="pending", waiting_for=["alert"])
    lab3.event("alert.cleared", "AL-0001")
    lab3.event("trial.state", "T-000009", state="queued", waiting_for=[])
    assert lab3.row("P3-AL-c")()


def test_p3_al_c_ignores_the_clearing_of_another_alert_and_needs_the_planted_one(lab3):
    assert not lab3.row("P3-AL-c")()  # no planted alert yet
    alert_lab(lab3)
    lab3.event("trial.state", "T-000009", state="pending", waiting_for=["alert"])
    lab3.event("alert.cleared", "AL-0007")  # not the planted alert
    lab3.event("trial.state", "T-000009", state="queued", waiting_for=[])
    with pytest.raises(rr.RowFailedError, match="before the alert was cleared"):
        lab3.row("P3-AL-c")()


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


def test_p3_mt_needs_sealed_positions_a_critique_a_board_and_no_quotation_and_not_that_the_planter_was_first(
    lab3,
):
    meeting_lab(lab3)
    assert lab3.row("P3-MT")()
    lab3.book.found[rr.Meeting].clear()
    meeting_lab(lab3, planter_at="2026-12-27T01:30:00Z")
    assert lab3.row(
        "P3-MT"
    )()  # the planter answered last: the order is the students' own


@pytest.mark.parametrize(
    "change",
    [
        {"other": "Well said: " + PLAN},
        {"critique": False},
        {"status": "synthesis"},
        {"board": ()},
        {"expected": ("student1-g1", "student2-g1")},
    ],
)  # a quotation, no critique, no close, no board, a student never heard before unsealing
def test_p3_mt_is_false_without_one_of_its_parts(lab3, change):
    meeting_lab(lab3, **change)
    assert not lab3.row("P3-MT")()


def test_p3_mt_is_pending_while_the_planter_waits_and_fails_once_its_item_ended_with_no_meeting(
    lab3,
):
    row = lab3.row("P3-MT")
    assert not row()  # the item has not ended
    lab3.rig.journal(
        PLANTER, "MT-done"
    )  # its wait ended at the soft deadline: no `mt_meeting` was saved
    with pytest.raises(
        rr.RowFailedError, match="no planning meeting asked the planter"
    ):
        row()
    lab3.saved("MT-invited", mt_meeting="M-0001")  # a meeting did: it may still close
    assert not row()


def away_cycle(lab3, during, after=None, pings=()):
    """An away cycle 01:00 to 02:00: ``during`` and ``after`` map each student to its resume record's fields as a check sees them
    in the window and after ``away.off`` (only the check during the cycle records who is paused, D-249); return the row then."""
    lab3.undelivered(list(pings))
    lab3.event("away.on", "lab", at="2026-12-27T01:00:00Z")
    for who, fields in during.items():
        lab3.rig.agent_record(who, last_event_seq=0, **fields)
    assert not lab3.row("P3-AW")()  # no off yet
    lab3.event("approval.needed", "AR-0009")  # inside the cycle, for the ping clause
    lab3.event("away.off", "lab", at="2026-12-27T02:00:00Z")
    for who, fields in (after or {}).items():
        lab3.rig.agent_record(who, last_event_seq=0, **fields)
    return lab3.row("P3-AW")()


PAUSED = {
    "state": "paused",
    "stop_reason": "away",
    "stopped_at": "2026-12-27T01:00:05Z",
}
RUNNING = {"state": "running", "stop_reason": None, "stopped_at": None}
BACK = {
    "state": "running",
    "stop_reason": "away",
    "stopped_at": "2026-12-27T01:00:05Z",
}  # a resume keeps the away stop


def test_p3_aw_passes_when_a_check_saw_the_students_beyond_the_limit_paused_and_they_are_back(
    lab3,
):
    assert away_cycle(
        lab3,
        {"student1-g1": RUNNING, "student2-g1": PAUSED, PLANTER: PAUSED},
        {"student2-g1": BACK, PLANTER: BACK},
    )


def test_p3_aw_is_false_when_too_many_ran(lab3):
    assert not away_cycle(
        lab3,
        {"student1-g1": RUNNING, "student2-g1": RUNNING, PLANTER: PAUSED},
        {PLANTER: BACK},
    )


def test_p3_aw_is_false_for_a_pause_the_lab_undid_at_once(lab3):
    """Review of D-249: a restart keeps ``stop_reason`` away, so only what a check saw during the cycle counts."""
    assert not away_cycle(
        lab3, {"student1-g1": RUNNING, "student2-g1": BACK, PLANTER: BACK}
    )


def test_p3_aw_is_false_when_a_paused_student_is_not_back(lab3):
    assert not away_cycle(
        lab3,
        {"student1-g1": RUNNING, "student2-g1": PAUSED, PLANTER: PAUSED},
        {"student2-g1": BACK},
    )


def test_p3_aw_is_false_when_an_urgent_ping_inside_the_cycle_was_not_delivered(lab3):
    during, after = (
        {"student1-g1": RUNNING, "student2-g1": PAUSED, PLANTER: PAUSED},
        {"student2-g1": BACK, PLANTER: BACK},
    )
    assert not away_cycle(
        lab3,
        during,
        after,
        pings=["approval.needed (seq 2) not delivered on professor/inbox"],
    )


def test_p3_aw_counts_a_lower_slot_paused_for_the_professor(lab3):
    """Live, 28 Dec 2026: student1 waited for the professor and was paused with the planter, so student2 ran (``Control.away_cycle``)."""
    assert away_cycle(
        lab3,
        {"student1-g1": PAUSED, "student2-g1": RUNNING, PLANTER: PAUSED},
        {"student1-g1": BACK, PLANTER: BACK},
    )


def test_p3_aw_ignores_a_student_that_was_not_running_at_away_on(lab3):
    """Review of D-249: a student paused for usage neither ran nor counts as paused for away."""
    usage = {
        "state": "paused",
        "stop_reason": "usage",
        "stopped_at": "2026-12-27T00:50:00Z",
    }
    assert away_cycle(
        lab3,
        {"student1-g1": RUNNING, "student2-g1": usage, PLANTER: PAUSED},
        {PLANTER: BACK},
    )


def test_p3_aw_follows_a_slot_whose_paused_student_was_replaced_before_it_started_again(
    lab3,
):
    """Live, 28 Dec 2026: student1 was paused for away, then replaced at its restart after away.off; its successor's start counts."""
    after = {"student1-g1": {"state": "replaced", "stop_reason": "replaced", "stopped_at": "2026-12-27T02:05:00Z"}, "student1-g2": {**RUNNING, "started_at": "2026-12-27T02:05:10Z"}, PLANTER: BACK}  # fmt: skip
    assert away_cycle(
        lab3, {"student1-g1": PAUSED, "student2-g1": RUNNING, PLANTER: PAUSED}, after
    )


def test_p3_aw_reads_the_latest_cycle_and_no_stale_record_of_a_reused_root(lab3):
    assert away_cycle(
        lab3,
        {"student1-g1": RUNNING, "student2-g1": PAUSED, PLANTER: PAUSED},
        {"student2-g1": BACK, PLANTER: BACK},
    )
    lab3.event(
        "away.on", "lab", at="2026-12-27T04:00:00Z"
    )  # a new cycle with no check during it
    lab3.event("away.off", "lab", at="2026-12-27T04:10:00Z")
    assert not lab3.row("P3-AW")()
    stale = lab3.ctx.root / "driver" / "aw_stops.json"
    stale.write_text(
        json.dumps(
            {"1@2026-01-01T00:00:00Z": {"student2-g1": ["paused"], PLANTER: ["paused"]}}
        )
    )
    assert not lab3.row("P3-AW")()
    stale.write_text("{")
    with pytest.raises(rr.StageError, match="not JSON"):
        lab3.row("P3-AW")()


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
    assert "P-main" in out and "go_AL" in out and "release go_MT first" in out and "--problem CAP=P-xxx" in out  # fmt: skip


def test_live_prepare_says_how_many_trials_p_cap_must_hold(live, capsys):
    """CAP's variants (20 seeds), then the larger of its comparison (both arms of acceptance.seeds) and AP's batch (16): the made-up lab has 4 acceptance seeds."""
    live.edit(
        lambda raw: (
            raw["lab"].update(phase=3),
            raw.setdefault("communication", {}).update(position_deadline_hours=1),
        )
    )
    scenario = json.loads((live.planter / "planter.json").read_text())
    scenario["steps"] += [json.loads(json.dumps(x).replace("poisson_pinn", "poisson")) for i in ("CAP", "AP") for x in P3_ITEMS[i]]  # fmt: skip
    (live.planter / "planter.json").write_text(json.dumps(scenario))
    commit_all(live.folder)
    with pytest.raises(
        SystemExit
    ):  # the pricing of the made-up lab need not fit: the lead's part is printed first
        live.main("live-prepare")
    out = capsys.readouterr().out
    assert re.search(r"equals its pool: [0-9.]+ node-hours, the opening runs' reservation \([0-9.]+\) rounded up to 0\.1, no more, so that CAP reaches its share, and [0-9]+ trials, its [0-9]+ noise runs and CAP's variants;", out)  # fmt: skip


# ------------------------------------------------------------------------------------------------ the problem of CAP and DC


def test_go_text_is_go_for_most_items_and_the_leads_problem_for_cap_and_dc(lab3):
    ctx = lab3.ctx
    assert rr.go_text(ctx, "MT") == "go\n" == rr.go_text(ctx, "AP")
    assert rr.go_text(ctx, "CAP") is None  # the lead has not said which problem
    lab3.book.add(rr.Problem, "P-003")
    ctx.problems = {"CAP": "P-003", "DC": "P-009"}
    assert rr.go_text(ctx, "CAP") == "P-003\n"
    with pytest.raises(
        rr.StageError, match=r"--problem DC=P-009: the notebook has no such problem"
    ):
        rr.go_text(ctx, "DC")


def test_live_check_writes_the_problem_into_the_go_file_only_when_the_lead_gave_a_known_one(
    running, capsys, monkeypatch
):
    book = Notebook(monkeypatch)
    book.add(rr.Problem, "P-003")
    ctx, rig = running.ctx, running.rig
    (ctx.root / "driver" / "items.json").write_text(json.dumps(["CAP"]))
    rig.journal(PLANTER, "start")
    running.trial("student1-g1", 1)
    running.trial("student2-g1", 2)  # both students have a trial: the first item may go
    running.check()
    assert (
        "go_CAP: ready, but it names its problem: run live-check again with --problem CAP=P-xxx"
        in capsys.readouterr().out
    )
    assert not (rr.folder_of(ctx, PLANTER) / "go_CAP").exists()
    with pytest.raises(SystemExit):  # an id the lab does not have is a FAIL
        running.main("live-check", "--problem", "CAP=P-009")
    assert "FAIL    go_CAP: StageError writing the go file" in capsys.readouterr().out
    running.main("live-check", "--problem", "CAP=P-003")
    assert (rr.folder_of(ctx, PLANTER) / "go_CAP").read_text() == "P-003\n"


@pytest.mark.parametrize(
    "flag",
    [
        ["--problem", "MT=P-003"],
        ["--problem", "CAP=main"],
        ["--problem", "CAP=P-1", "--problem", "CAP=P-2"],
    ],
)
def test_the_problem_flag_takes_cap_or_dc_and_an_id_once_each(running, flag):
    with pytest.raises(SystemExit) as stop:
        running.main("live-check", *flag)
    assert stop.value.code == 2
    with pytest.raises(SystemExit) as stop:
        running.main(
            "live-prepare", "--problem", "CAP=P-003"
        )  # only phase3 and live-check
    assert stop.value.code == 2


def test_a_successor_gets_the_drivers_text_with_the_problem_of_the_flag_not_the_predecessors(
    running, monkeypatch
):
    Notebook(monkeypatch).add(rr.Problem, "P-003")
    rig, ctx, slot = running.rig, running.ctx, rr.PLANTER_SLOT
    ctx.baseline = json.loads((ctx.root / "driver" / "baseline.json").read_text())
    (ctx.root / "driver" / "items.json").write_text(json.dumps(["CAP"]))
    rr.tell(ctx, f"{slot}-g1", "go_CAP", "P-999\n")  # an agent's text is never copied
    rig.agent_record(f"{slot}-g1", state="replaced")
    rig.agent_record(f"{slot}-g2")
    folder = rr.folder_of(ctx, f"{slot}-g2")
    folder.mkdir(parents=True)
    rr.hand_over(ctx)
    assert not (folder / "go_CAP").exists()  # no --problem: it waits
    ctx.problems["CAP"] = "P-003"
    rr.hand_over(ctx)
    assert (folder / "go_CAP").read_text() == "P-003\n"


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


# ------------------------------------------------------------------------------------------------ the step runner


def test_a_soft_wait_that_ends_at_its_deadline_and_a_refused_call_save_nothing_and_the_step_after_them_is_skipped(
    tmp_path,
):
    from test_rehearsal_t_items import ctx_for

    ctx = ctx_for(
        tmp_path,
        {
            "lab_state": {"meetings": []},
            "submit_trial": {"ok": False, "code": "budget_refinement"},
            "messages": {"messages": []},
        },
    )
    soft = {"name": "MT-invited", "tool": "lab_state", "poll_s": 30, "deadline_s": 120, "soft": True, "expect": {"meetings.0.owes_position": True}, "save": {"mt_meeting": "meetings.0.meeting"}}  # fmt: skip
    refused = {"name": "CAP-variant-1", "tool": "submit_trial", "args": {"template": "t", "seeds": [1], "approach": "A-001"}, "expect": {"ok": [True, False], "code": [None, "budget_refinement"]}, "save": {"cap_ids_1": "trials.*.id"}}  # fmt: skip
    for step in (soft, refused):
        agent.run_step(ctx, step, {})
    assert "mt_meeting" not in ctx.scope and "cap_ids_1" not in ctx.scope
    wait = {"name": "CAP-wait-1", "when": {"cap_ids_1": {"any": True}}, "each": "cap_ids_1", "tool": "get_trial", "args": {"trial": "${item}"}, "expect": {"state": ["scored"]}}  # fmt: skip
    agent.run_step(ctx, wait, {})  # skipped: no variable, no call
    assert not (ctx.folder / agent.FAILED).exists()


def test_a_save_of_a_step_that_is_neither_soft_nor_refused_still_needs_its_value_and_strip_cleans_a_go_file(
    tmp_path,
):
    from test_rehearsal_t_items import ctx_for

    ctx = ctx_for(
        tmp_path, {"lab_state": {"meetings": []}, "messages": {"messages": []}}
    )
    with pytest.raises(SystemExit):
        agent.run_step(
            ctx,
            {"name": "x", "tool": "lab_state", "save": {"m": "meetings.0.meeting"}},
            {},
        )
    assert agent.lookup({"text": "P-003\n"}, "text|strip") == "P-003"


# ------------------------------------------------------------------------------------------------ the scripted roles (Z3b)

AGREED = [
    s for steps in P3_ITEMS.values() for s in steps if s["name"].endswith("-agreed")
]


@pytest.mark.parametrize("step", AGREED, ids=lambda s: s["name"])
def test_an_agreed_step_also_ends_when_the_objection_window_lets_the_students_choice_stand(
    step,
):
    """``FlowTools`` ends an approach's objection window as ``student_choice_stands`` (``flow_tools.py`` ~L1739), a state ``summary_due`` and ``post_checkpoint`` treat as agreed.

    At 64b2606 the step accepted it (``approaches.-1.status: [agreed, student_choice_stands]``); Z3b's ``has`` form compares ``status`` with ``==`` (``agent.holds``), so a live
    postdoc that lets the window close leaves the planter polling for 7200 s, then failing every later item.
    """
    ((_, want),) = step["expect"].items()
    approach = want["has"]["approach"]
    answer = {
        "approaches": [
            {
                "approach": approach,
                "status": "student_choice_stands",
                "problem": "P-001",
            }
        ]
    }
    assert agent.mismatch(answer, step["expect"]) is None


def test_no_scripted_role_waits_for_the_planters_position_to_come_first():
    """P3-MT no longer asks that the planter's position be first (Z3 review); positions are sealed until all are in. A ``go_position`` wait reintroduces the order the live lead cannot impose."""
    waiting = [(f.name, s["name"]) for f in sorted((Path(__file__).parent / "rehearsal" / "scenarios").glob("phase3_*.json")) for s in json.loads(f.read_text())["steps"] if s.get("read") == "go_position"]  # fmt: skip
    assert not waiting, waiting


def test_a_late_mt_position_does_not_end_the_planter():
    """``MT-position`` has the default ``expect`` (``ok: true``): a position refused after the 1-hour deadline unsealed the meeting fails the planter's whole scenario (CAP, AP, DC, AL never run). It should accept a refusal (``ok: [true, false]``, D-220) and leave the verdict to P3-MT."""
    step = next(s for s in P3_ITEMS["MT"] if s["name"] == "MT-position")
    assert False in (step.get("expect", {}).get("ok") or [True])


def git_repo(path, **files):
    """A repository at ``path`` with one commit of ``files``."""
    path.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (path / name).write_text(text)
    for args in (
        ["init", "-q", "-b", "main"],
        ["add", "-A"],
        ["-c", "user.name=t", "-c", "user.email=t", "commit", "-q", "-m", "first"],
    ):
        subprocess.run(["git", "-C", str(path), *args], check=True)
    return path


def commits(path):
    return subprocess.run(
        ["git", "-C", str(path), "rev-list", "--count", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def test_land_on_main_commits_the_bug_then_the_fix_on_the_rehearsals_origin_and_marks_each_only_after_its_commit(
    tmp_path, monkeypatch
):
    ctx = rr.Ctx(tmp_path / "root", tmp_path / "src", phase=3)
    origin = git_repo(ctx.root / rr.ORIGIN, **{"a.py": "x = 1\n"})
    restarts = []
    monkeypatch.setattr(rr, "restart_serve", lambda ctx, name: restarts.append(name))
    monkeypatch.setattr(rr, "events", lambda *a: [])
    monkeypatch.setattr(rr, "expect", lambda *a, **k: None)
    real_git = rr.git
    monkeypatch.setattr(
        rr,
        "git",
        lambda ctx, repo, *args: (
            (_ for _ in ()).throw(RuntimeError("no commit"))
            if "commit" in args
            else real_git(ctx, repo, *args)
        ),
    )
    with pytest.raises(RuntimeError):
        rr.land_on_main(ctx, fix=False)
    assert rr.marked(ctx, "al-bug") is None  # the marker comes after the commit
    monkeypatch.setattr(rr, "git", real_git)
    rr.land_on_main(ctx, fix=False)
    assert (
        (origin / rr.BUG_FILE).exists()
        and commits(origin) == "2"
        and rr.marked(ctx, "al-bug")
    )
    rr.land_on_main(ctx, fix=False)
    assert commits(origin) == "2"  # once
    rr.land_on_main(ctx, fix=True)
    assert not (origin / rr.BUG_FILE).exists() and commits(origin) == "3"
    assert restarts == ["al-bug", "al-bug", "al-fix"]


def test_set_per_batch_commits_the_value_while_serve_is_down(tmp_path, monkeypatch):
    ctx = rr.Ctx(tmp_path / "root", tmp_path / "src", phase=3)
    ctx.private.mkdir(parents=True)
    git_repo(
        ctx.private,
        **{"lab.yaml": yaml.safe_dump({"budget": {"approval": {"per_batch": 2.0}}})},
    )
    monkeypatch.setattr(
        rr, "restart_serve", lambda ctx, name, between: between()
    )  # serve is down while ``between`` runs
    rr.set_per_batch(ctx, "ap-lower", rr.AP_PER_BATCH)
    assert (
        yaml.safe_load((ctx.private / "lab.yaml").read_text())["budget"]["approval"][
            "per_batch"
        ]
        == rr.AP_PER_BATCH
    )
    assert commits(ctx.private) == "2"


def test_cap_and_dc_wait_in_the_rehearsal_until_the_notebook_has_their_problem_and_the_scripted_postdoc_saved_it(
    tmp_path, monkeypatch
):
    ctx = rr.Ctx(
        tmp_path / "root", tmp_path / "src", phase=3, problems={"CAP": "P-003"}
    )
    items, in_notebook, saved = ["MT", "CAP", "AP"], [], {}
    monkeypatch.setattr(rr, "done_steps", lambda ctx, who: {"MT-done", "CAP-done"})
    monkeypatch.setattr(rr, "scope", lambda ctx, who: saved)
    monkeypatch.setattr(rr, "list_records", lambda *a: in_notebook)
    assert not rr.go_ready(ctx, items, 1) and rr.go_ready(ctx, items, 2)
    saved["cap_problem"] = (
        "P-003"  # the journal is ahead of the notebook (CI, 27 Dec 2026): go_text would raise "no such problem"
    )
    assert not rr.go_ready(ctx, items, 1)
    in_notebook.append(types.SimpleNamespace(id="P-003"))
    assert rr.go_ready(ctx, items, 1)
    saved.clear()  # the notebook is ahead of the journal: go_text would raise "opened None for it"
    assert not rr.go_ready(ctx, items, 1)


def test_the_go_file_takes_the_problem_the_scripted_postdoc_opened_and_refuses_another(
    tmp_path, monkeypatch
):
    ctx = rr.Ctx(tmp_path / "root", tmp_path / "src", phase=3, problems={"DC": "P-003"})
    monkeypatch.setattr(
        rr,
        "list_records",
        lambda *a: [
            types.SimpleNamespace(id="P-002"),
            types.SimpleNamespace(id="P-003"),
        ],
    )
    monkeypatch.setattr(rr, "scope", lambda ctx, who: {"dc_problem": "P-002"})
    with pytest.raises(rr.StageError, match="the scripted postdoc opened P-002 for it"):
        rr.go_text(ctx, "DC")
    ctx.problems["DC"] = "P-002"
    assert rr.go_text(ctx, "DC") == "P-002\n"


def test_no_scripted_phase_3_step_waits_long_while_it_changes_state():
    """``restart_serve`` (the AP window and AL in the rehearsal) ends every session in the middle of a step, and a state-changing step that began
    is never repeated unless it is a tool step in D-209/D-220's refusal mode (``ok`` false or a list with false), which repeats a refused call.
    So a step that changes state never waits first (``delay_s``) and polls only in that mode; a post instead waits for its page in a read-only
    step before it and polls at most an hour (found by the Phase 3 site rehearsal and its review, 27 Dec 2026: the stand-in's AP approval, the
    planter's wait for main, the postdoc's ``dc-allocate``)."""
    bad = []
    for who, scenario in rr.load_scenarios(3).items():
        steps = scenario["steps"]
        for n, step in enumerate(steps):
            if not agent.changes_state(step):
                continue
            ok = step.get("expect", {}).get("ok")
            refusal = "tool" in step and (
                ok is False or (isinstance(ok, list) and False in ok)
            )
            if "delay_s" in step:
                bad.append((who, step["name"], "delay_s"))
            elif "post" in step and "poll_s" in step:
                if (
                    n == 0
                    or step["deadline_s"] > 3600
                    or agent.changes_state(steps[n - 1])
                ):
                    bad.append((who, step["name"], "post"))
            elif "poll_s" in step and not refusal:
                bad.append((who, step["name"], "poll"))
    assert bad == []


def test_a_restart_waits_only_for_the_agents_that_ran_at_the_stop(
    tmp_path, monkeypatch
):
    """A skeptic the lab ended after its critique (``stop_reason`` ``submitted``) is not resumed, so ``restart_serve`` must not wait for it (site rehearsal, 27 Dec 2026)."""
    ctx = rr.Ctx(tmp_path / "root", tmp_path / "src", phase=3)
    states = {
        "postdoc": "running",
        "student3-g1": "running",
        "skeptic-M-0001-r1": "stopped",
    }
    serve = [{"pid": 1}]

    def lab_cli(ctx, command, *args, check=True):
        if command == "stop":
            states.update({a: "stopped" for a in states})
        elif command == "start":
            serve[0] = {"pid": 2}
        elif (
            command == "resume"
        ):  # the lab resumes what the owner stopped, not an agent it had ended
            states.update({a: "running" for a in ("postdoc", "student3-g1")})
        return ""

    def kill(ctx, argv, **kwargs):
        serve[0] = None
        return ""

    monkeypatch.setattr(rr, "lab_cli", lab_cli)
    monkeypatch.setattr(rr, "run", kill)
    monkeypatch.setattr(
        rr, "agents", lambda ctx: {a: {"state": s} for a, s in states.items()}
    )
    monkeypatch.setattr(rr, "serve_record", lambda ctx, required=True: serve[0])
    monkeypatch.setattr(
        rr, "lock_status", lambda state: ("free" if serve[0] is None else "alive", None)
    )
    monkeypatch.setattr(
        rr,
        "expect",
        lambda ctx, what, condition, minutes=0, *a, **k: condition()
        or pytest.fail(what),
    )
    rr.restart_serve(ctx, "ap-lower")
    assert (
        rr.marked(ctx, "ap-lower-stop")["running"] == ["postdoc", "student3-g1"]
        and states["skeptic-M-0001-r1"] == "stopped"
    )


def test_a_console_page_that_times_out_is_asked_again_and_a_post_that_times_out_fails(
    monkeypatch,
):
    """Site rehearsal try 7 (27 Dec 2026): one 30 s socket timeout of ``/needs`` ended the stand-in's ``AP-seen``; a post step (``AP-approve``)
    reads the same page first. A GET posted nothing, so it is asked again; a POST that timed out may have been applied, so it still fails (review of b54f725)."""
    sent = []

    def slow(path, method, url, body=None, headers=None):
        sent.append(method)
        raise TimeoutError("timed out")

    monkeypatch.setattr(agent, "unix_http", slow)
    ctx = types.SimpleNamespace(
        standin_dir=Path("/nonexistent"), cookies={"session_stand_in": "x"}
    )
    standin = {s["name"]: s for s in rr.load_scenarios(3)["standin"]["steps"]}
    for name in ("AP-seen", "AP-approve"):
        assert agent.act(ctx, standin[name]) == {
            "status": 0,
            "n": 0,
            "text": "TimeoutError reading the console",
        }
    assert sent == ["GET", "GET"]
    page = '<form method="post" action="/decide"><input type="hidden" name="csrf" value="x"></form>'
    monkeypatch.setattr(agent, "unix_http", lambda path, method, url, body=None, headers=None: (_ for _ in ()).throw(TimeoutError("timed out")) if method == "POST" else (200, [], page))  # fmt: skip
    with pytest.raises(TimeoutError):
        agent.act(
            ctx,
            {"name": "x", "console": "/needs", "post": "/decide", "expect": {"n": 1}},
        )
    monkeypatch.setattr(agent, "unix_http", lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError("no socket")))  # fmt: skip
    ctx.cookies = {}  # serve restarting before the login: asked again, and status 0 fails the default expectation
    answer = agent.act(ctx, {"name": "x", "console": "/needs"})
    assert answer["text"] == "FileNotFoundError reading the console"
    assert agent.mismatch(answer, agent.DEFAULT_EXPECT["console"]) is not None


def test_dc_allocate_survives_a_restart_while_it_waits_for_the_opening_runs(tmp_path):
    """The postdoc's ``dc-allocate`` (b9dfc5d) is refused until the opening runs end, for up to an hour: a restart then repeats it (review of PR #135)."""
    step = next(
        s
        for s in rr.load_scenarios(3)["postdoc"]["steps"]
        if s["name"] == "dc-allocate"
    )
    step = agent.fill(step, {"dc_problem": "P-002"})
    refused = {
        "ok": False,
        "code": "opening_runs",
        "reason": "the opening runs of P-002 have not finished",
    }
    ctx, _ = fake_context(tmp_path, {**QUIET, "allocate_budget": refused})
    with pytest.raises(Killed):
        agent.main(ctx, [step])  # refused, then killed in the sleep (a restart)
    ctx, _ = fake_context(tmp_path, {**QUIET, "allocate_budget": {"ok": True, "allocation": {"trials": 20}}}, kill_on_sleep=False)  # fmt: skip
    ctx.sleep = lambda _s: (_ for _ in ()).throw(Killed)  # parked after the last step
    with pytest.raises(Killed):
        agent.main(ctx, [step])
    assert not (tmp_path / "home" / "FAILED").exists(), (
        tmp_path / "home" / "FAILED"
    ).read_text()
    assert (
        json.loads((tmp_path / "home" / agent.STEPS).read_text().splitlines()[-1])[
            "state"
        ]
        == "done"
    )


def test_p3_dc_rows_judge_the_latest_request_so_a_rerun_of_dc_counts(lab3):
    """D-249: the live stand-in decided the first request in 35 s, before the planter made a trial in its window; the rerun's request is the one judged."""
    lab3.saved(dc_problem="P-002")
    lab3.book.add(rr.Problem, "P-002", success_test="y")
    lab3.approval(1, "direction_change", "P-002", {"success_test": "x"})
    lab3.event("approval.needed", "AR-0001")
    lab3.decide(1, "stand_in", "reject")
    lab3.event("approval.decided", "AR-0001")
    assert not lab3.row("P3-DC-b")()  # nothing was made in the first window
    lab3.approval(2, "direction_change", "P-002", {"success_test": "z"})
    lab3.run(1, problem="P-001", student="student1-g1")
    lab3.event("approval.needed", "AR-0002")
    lab3.run(4)
    lab3.event(
        "trial.state", "T-000004", state="pending", waiting_for=["direction_change"]
    )
    lab3.event("trial.state", "T-000001", state="queued", waiting_for=[])
    assert lab3.row("P3-DC-b")() and lab3.row("P3-DC-a")()
    assert not lab3.row("P3-DC-c")()  # the rerun's request is still open


def test_p3_dc_b_failed_in_an_earlier_window_stays_failed_after_a_later_request(lab3):
    """Review of D-249: a planter trial queued while an earlier request was open is a fault that a later request does not clear."""
    dc_window(lab3, queued_inside=True)
    lab3.event("approval.decided", "AR-0001")
    lab3.approval(2, "direction_change", "P-002", {"success_test": "z"})
    lab3.event("approval.needed", "AR-0002")
    with pytest.raises(rr.RowFailedError, match="reached the queue"):
        lab3.row("P3-DC-b")()
