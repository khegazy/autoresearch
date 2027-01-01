"""Console rules (Track B of ``docs/notes/plans/experiment_pages.md``, Revision 1): the summary gate, the flow status, ideas and direction.

What is tested, with the plan's items:

* R1: ``Submission.approach_trials`` is the one source of "the trials of an approach"; hidden runs carry approach
  ids (a live approach's, or the incumbent's, another student's) and change nothing an agent can see.
* R2: ``Submission.summary_due`` and its three gates (``submit_trial``, ``nominate_candidate``, ``submit_report``);
  the Stop gate is not changed, so an agent can never be trapped.
* R3/R4: ``LabView.student_view`` (``flow_status``, ``task``, ``one_line``), ``post_checkpoint``, the lab-voice rule.
* R9: idea notes, the direction and the closing summary of a request.

Trials are walked through their states with ``Submission.move`` (the state machine's own function): the rules under
test read states, not Slurm.
"""

from __future__ import annotations

import json
import threading

import pytest
from autoresearch.control import PauseRecord
from autoresearch.durable import read_jsonl
from autoresearch.lab_tools import Refusal
from autoresearch.records import (
    Approach,
    Checkpoint,
    Direction,
    IdeaNote,
    Problem,
    Request,
    Subject,
    append_decision,
    find_record,
    list_records,
    write_record,
)
from autoresearch.scoring import VISIBLE_KINDS
from autoresearch.trial import utc_now, write_durable

from helpers import PROXY_AGENTS, events, make_agent, make_phase1, refusal, submit
from test_flow_tools import NOW, POSTDOC, ended, propose, refused, report_args, score
from test_trial_tools import candidate, nominate, release

STUDENT, PEER = PROXY_AGENTS["student"], make_agent("student2-g1")
AGENT = frozenset({"agent"})
PATH = (
    "pending",
    "approved",
    "queued",
    "running",
    "finished",
    "scored",
    "reviewed",
    "counted",
)
ENDS = {  # how a trial ends -> (state to walk to, final move)
    "counted": ("counted", None), "scored": ("scored", None), "invalid": ("finished", "invalid"), "failed": ("running", "failed"),
    "node_fault": ("running", "failed"), "unstarted": (None, "cancelled"), "cancelled": ("running", "cancelled"),
}  # fmt: skip
CHECKPOINT = {"approach": "A-001", "tried": ["lr 1e-3 on ResNet-50 gave a flat loss"], "dead_ends": ["lr 1e-2 diverged"], "next_step": "try 2e-4 with warmup", "why": "the flat loss may be a too small step"}  # fmt: skip


def ids(lab, **kwargs):
    """Submit as the lab's student (or ``agent``) and return the new trial ids."""
    return [t["id"] for t in submit(lab, **kwargs)["trials"]]


def settle(lab, trials, how="counted"):
    """Walk ``trials`` to the end ``how`` (a key of :data:`ENDS`); every trial that passes ``running`` has a ``started_at``."""
    to, last = ENDS[how]
    for t in trials:
        for state in (
            PATH[PATH.index(lab.sub.state(t)) + 1 : PATH.index(to) + 1] if to else []
        ):
            lab.sub.move([t], state)
            if state == "running":
                write_durable(
                    lab.sub.state_dir / "runs" / t / "result.json",
                    lab.sub.dump_result(t, started_at=NOW),
                )
        if last:
            lab.sub.move([t], last, **({"failure": "node_fault" if how == "node_fault" else "nonzero_exit"} if last == "failed" else {}))  # fmt: skip


def two_students(tmp_path):
    """A lab with A-001 (``student1-g1``) and A-002 (``student2-g1``), both agreed."""
    lab = make_phase1(tmp_path)
    write_record(lab.notebook, Approach(**{**find_record(lab.notebook, Approach, "A-001")[0].model_dump(), "id": "A-002", "originator": "student2-g1", "student": "student2-g1", "branch": "idea/2"}))  # fmt: skip
    append_decision(lab.decisions, kind="budget_allocation", by="postdoc", target="student2-g1", value={"problem": "P-001", "node_hours_milli": 5000, "trials": 50})  # fmt: skip
    return lab


def due(lab, approach="A-001"):
    return lab.sub.summary_due(approach)


def checkpoint(lab, agent=None, **change):
    return lab.call(agent or lab.agent, "post_checkpoint", **{**CHECKPOINT, **change})


def mark(lab, value, verdict=None, report="RP-001"):
    by = "postdoc" if value.endswith("postdoc") else "professor"
    extra = (
        {"verdict": verdict}
        if verdict
        else {}
        if value == "approved_by_professor"
        else {"reason": "r"}
    )
    append_decision(
        lab.decisions,
        kind="mark",
        by=by,
        target=report,
        value=value,
        record_sha256="a" * 64,
        **extra,
    )


# --------------------------------------------------------------------------- approach_trials (R1)


def test_approach_trials_filters_by_run_kind_and_never_lets_a_hidden_run_in(tmp_path):
    lab = two_students(tmp_path)
    mine, theirs = (
        ids(lab, seeds=(0, 1)),
        ids(lab, seeds=(0,), approach="A-001"),
    )  # one student, two calls
    hidden = plant_hidden_every_end(lab)
    assert lab.sub.approach_trials("A-001", AGENT) == sorted([*mine, *theirs])
    assert lab.sub.approach_trials("A-001", VISIBLE_KINDS) == sorted([*mine, *theirs])
    assert lab.sub.approach_trials("A-001", frozenset({"full_eval"})) == hidden["A-001"]
    assert (
        lab.sub.approach_trials("A-002", AGENT) == []
    )  # the incumbent's student has no agent trial
    assert lab.sub.approach_trials("A-002", frozenset({"full_eval"})) == hidden["A-002"]
    assert lab.sub.approach_trials("A-009", AGENT) == []


def plant_hidden_every_end(lab):
    """Make hidden ``full_eval`` runs through ``add_batch`` and the state machine (``helpers.plant_hidden`` writes fixed run records into the console's planted lab instead) whose approach is A-001 (a live approach) and A-002 (the incumbent's), each ended in every way a run can end (even ``counted``, which hidden runs never reach: the worst case); return their ids by approach."""
    made = {}
    for approach, branch in (("A-001", "idea/1"), ("A-002", "idea/2")):
        made[approach] = []
        for how in ("scored", "invalid", "failed", "unstarted", "counted"):
            [trial] = lab.sub.add_batch("full_eval", template="poisson", overrides=[{"problem.case": how}], seeds=[0], steps=100, commit="e" * 40, branch=branch, problem="P-001", approach=approach)  # fmt: skip
            settle(lab, [trial], how)
            made[approach].append(trial)
        made[approach].sort()
    return made


# ------------------------------------------------------------------------------ summary_due (R2)


def test_a_batch_is_due_once_every_trial_of_it_has_settled(tmp_path):
    lab = make_phase1(tmp_path)
    assert due(lab) is None
    first, second = ids(lab, seeds=(0, 1))
    settle(lab, [first])
    assert due(lab) is None  # the second trial still runs
    settle(lab, [second])
    got = due(lab)
    assert got["batch"] == lab.sub.runs[first].batch and got["batch"].startswith("B-") and got["seq"] == lab.events.seq  # fmt: skip


@pytest.mark.parametrize("how", ["counted", "invalid", "failed"])
def test_each_settled_end_of_a_started_batch_makes_a_summary_due(tmp_path, how):
    lab = make_phase1(tmp_path)
    settle(lab, ids(lab), how)
    assert due(lab) is not None


@pytest.mark.parametrize("last", ["cancelled", "unstarted"])
def test_a_batch_whose_last_trial_is_cancelled_is_due_once_one_trial_started(
    tmp_path, last
):
    lab = make_phase1(tmp_path)
    first, second = ids(lab, seeds=(0, 1))
    settle(lab, [first])
    assert due(lab) is None
    settle(lab, [second], last)
    assert due(lab)["batch"] == lab.sub.runs[first].batch


def test_a_batch_that_never_started_does_not_make_a_summary_due(tmp_path):
    lab = make_phase1(tmp_path)
    settle(lab, ids(lab), "unstarted")  # cancelled while pending
    assert due(lab) is None
    assert ids(lab)  # and the next call is not refused


def test_a_lab_fault_waits_for_its_retry_and_the_due_batch_is_the_original(tmp_path):
    lab = make_phase1(tmp_path)
    [first] = ids(lab)
    settle(lab, [first], "node_fault")
    assert due(lab) is None  # the lab will retry it: nothing to say yet
    lab.sub.retry_lab_faults()
    [retry] = [t for t, r in lab.sub.runs.items() if r.retry_of == first]
    assert due(lab) is None  # the retry runs
    settle(lab, [retry])
    assert due(lab)["batch"] == lab.sub.runs[first].batch


def test_a_checkpoint_ends_the_due_state_even_in_the_same_second(tmp_path):
    lab = make_phase1(tmp_path)
    settle(lab, ids(lab))
    assert due(lab)
    assert checkpoint(lab)["ok"] is True
    assert due(lab) is None
    settle(lab, ids(lab))  # the next batch settles after the checkpoint
    assert due(lab)["seq"] > events(lab, "checkpoint.posted")[0]["seq"]


@pytest.mark.parametrize("change", [{"status": "proposed"}, {"status": "abandoned"}])
def test_only_an_agreed_approach_can_owe_a_summary(tmp_path, change):
    lab = make_phase1(tmp_path)
    settle(lab, ids(lab))
    write_record(
        lab.notebook,
        find_record(lab.notebook, Approach, "A-001")[0].model_copy(update=change),
    )
    assert due(lab) is None


def test_student_choice_stands_can_owe_a_summary(tmp_path):
    lab = make_phase1(tmp_path, approach={"status": "student_choice_stands"})
    settle(lab, ids(lab))
    assert due(lab) and checkpoint(lab)["ok"] is True and due(lab) is None


def test_a_replaced_student_and_an_ended_approach_owe_nothing(tmp_path):
    lab = make_phase1(tmp_path)
    settle(lab, ids(lab))
    assert due(lab)
    lab.agent_states["student1-g1"] = "replaced"
    assert due(lab) is None
    lab.agent_states.clear()
    assert due(lab)
    lab.write_report("RP-001")
    mark(lab, "rejected_by_professor")
    assert due(lab) is None


def test_the_due_state_is_the_same_after_a_restart_from_the_journal(tmp_path):
    lab = make_phase1(tmp_path)
    settle(lab, ids(lab))
    before = due(lab)
    again = lab.reopen()
    assert before is not None and again.summary_due("A-001") == before
    assert checkpoint(lab)["ok"] is True
    assert lab.reopen().summary_due("A-001") is None  # a posted summary is kept too
    settle(lab, ids(lab))
    assert lab.reopen().summary_due("A-001") == due(lab)


# ------------------------------------------------------------------------------- the gates (R2)


def test_submit_trial_is_refused_before_any_bundle_or_import_while_a_summary_is_due(
    tmp_path,
):
    calls = []
    lab = make_phase1(tmp_path, fetch=lambda agent, approach, bundle: calls.append("fetch") or "e" * 40, bundle=lambda agent, approach: calls.append("bundle"))  # fmt: skip
    settle(lab, ids(lab))
    calls.clear()
    got = refused(
        lab,
        lab.agent,
        "submit_trial",
        "gate_checkpoint",
        template="poisson",
        seeds=[0],
        approach="A-001",
    )
    assert (
        calls == []
        and lab.sub.runs
        and "B-" in got
        and "HB-" not in got
        and "post_checkpoint" in got
    )
    assert checkpoint(lab)["ok"] is True
    assert (
        lab.call(
            lab.agent, "submit_trial", template="poisson", seeds=[0], approach="A-001"
        )["ok"]
        is True
    )


def test_nominate_candidate_and_submit_report_are_refused_while_a_summary_is_due(
    tmp_path,
):
    lab = make_phase1(tmp_path, problem={"baseline_commit": "f" * 40})
    args = report_args(lab)
    trial = args["trial_ids"][0]
    settle(lab, [trial])
    refused(lab, lab.agent, "submit_report", "gate_checkpoint", **args)
    refused(
        lab,
        lab.agent,
        "nominate_candidate",
        "gate_checkpoint",
        approach="A-001",
        commit="e" * 40,
    )
    assert not [t for t in lab.sub.runs if t.startswith("H-")] and not list_records(
        lab.notebook, Request
    )
    assert checkpoint(lab, best_trial_ids=[trial])["ok"] is True
    assert lab.call(lab.agent, "submit_report", **args)["ok"] is True
    assert nominate(lab)["ok"] is True


def test_the_refusal_is_for_the_student_whose_batch_settled_and_for_no_other(tmp_path):
    lab = two_students(tmp_path)
    settle(lab, ids(lab))
    assert due(lab, "A-002") is None
    got = lab.call(
        PEER, "submit_trial", template="poisson", seeds=[0], approach="A-002"
    )
    assert got["ok"] is True or got["code"] != "gate_checkpoint"


def test_a_paused_student_is_refused_as_paused_and_not_asked_for_a_summary(tmp_path):
    lab = make_phase1(tmp_path)
    settle(lab, ids(lab))
    lab.agent_states["student1-g1"] = "paused"
    assert refusal(lab).code == "paused"


# --------------------------------------------------------- an agent is never trapped (R2, Stop gate)


def stop(lab, agent=None):
    status, body = lab.route(agent or lab.agent, "GET", "/lab/v1/hooks/stop")
    assert status == 200
    return body


def test_a_due_summary_changes_nothing_of_the_stop_gate(tmp_path):
    lab, plain = make_phase1(tmp_path / "a"), make_phase1(tmp_path / "b")
    settle(lab, ids(lab))
    ids(plain)
    settle(plain, [t for t in plain.sub.runs])
    assert due(lab) and due(plain)
    assert [stop(lab) for _ in range(9)] == [
        stop(plain) for _ in range(9)
    ]  # eight blocks, then let go
    assert [e["event"] for e in read_jsonl(lab.sub.events.path) if e["event"] == "agent.stop_gate_exhausted"] == ["agent.stop_gate_exhausted"]  # fmt: skip


def test_a_usage_pause_a_wind_down_and_a_request_are_unaffected_by_a_due_summary(
    tmp_path,
):
    lab = make_phase1(tmp_path)
    settle(lab, ids(lab))
    assert due(lab)
    assert stop(lab)["decision"] == "block"
    write_durable(lab.sub.state_dir / "pause.json", PauseRecord(cause="usage", since=NOW, hold_queue=False, trigger=None).model_dump_json())  # fmt: skip
    assert stop(lab)["decision"] == "allow"  # a usage pause lets it go
    (lab.sub.state_dir / "pause.json").unlink()
    lab.sessions.winding_down["student1-g1"] = threading.Event()
    assert lab.call(lab.agent, "wound_down") == {"ok": True, "acknowledged": True}
    assert lab.call(lab.agent, "request_postdoc", reason="blocked", problem="P-001", fields={"attempts": ["a", "b"], "searched": "x"}, text="stuck")["ok"] is True  # fmt: skip
    assert stop(lab)["decision"] == "allow"  # an open request holds, as before
    assert lab.call(lab.agent, "lab_state")["ok"] is True


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"tried": ["x"] * 9}, "invalid"),
        ({"why": "w" * 401}, "invalid"),
        ({"approach": "A-001", "best_trial_ids": ["T-000999"]}, "invalid"),
    ],
)
def test_a_refused_checkpoint_leaves_every_other_path_as_it_was(tmp_path, change, code):
    lab = make_phase1(tmp_path)
    settle(lab, ids(lab))
    before = (
        due(lab),
        len(events(lab, "checkpoint.posted")),
        len(list_records(lab.notebook, Checkpoint)),
    )
    refused(lab, lab.agent, "post_checkpoint", code, **{**CHECKPOINT, **change})
    assert (due(lab), len(events(lab, "checkpoint.posted")), len(list_records(lab.notebook, Checkpoint))) == before  # fmt: skip
    assert stop(lab)["decision"] == "block" and stop(lab)["reason"].startswith(
        "No trial is running"
    )
    assert lab.call(lab.agent, "request_postdoc", reason="blocked", problem="P-001", fields={"attempts": ["a", "b"], "searched": "x"}, text="stuck")["ok"] is True  # fmt: skip
    assert (
        lab.call(lab.agent, "cancel_trial", trial="T-000001")["ok"] is False
    )  # an ordinary refusal: the trial is not in flight
    assert lab.call(lab.agent, "lab_state")["ok"] is True


# ------------------------------------------------------------------ hidden runs change nothing (R1)


def observe(lab):
    """What agents and the stand-in can see, to compare two labs that differ only in hidden runs."""
    seen = {}
    for who in (lab.agent, PEER, POSTDOC):
        state = lab.call(who, "lab_state")
        for problem in state.get("problems", []):
            problem.pop(
                "pool_left"
            )  # hidden runs are charged at their reserved size by design (R-VIEW)
        seen[who.lab_id] = state
    seen["view"] = lab.view.student_view("student1-g1")
    for problem in seen["view"]["problems"]:
        problem.pop("pool_left")
    seen["due"] = [
        (due(lab, a) or {}).get("batch") for a in ("A-001", "A-002")
    ]  # the journal position moves with every hidden event, so no agent is told it
    seen["trials"] = [
        lab.sub.approach_trials(a, k)
        for a in ("A-001", "A-002")
        for k in (AGENT, VISIBLE_KINDS)
    ]
    seen["charges"] = [lab.sub.spent(student=s, approach=a) for s, a in (("student1-g1", "A-001"), ("student2-g1", "A-002"))]  # fmt: skip
    seen["submit"] = lab.call(
        lab.agent, "submit_trial", template="poisson", seeds=[0], approach="A-001"
    ).get("reason")
    seen["nominate"] = lab.call(
        lab.agent, "nominate_candidate", approach="A-001", commit="e" * 40
    ).get("reason")
    seen["stop"] = stop(lab)
    return json.dumps(seen, sort_keys=True, default=str)


@pytest.mark.parametrize("when", ["before", "after", "after_checkpoint"])
def test_hidden_runs_of_a_live_and_of_the_incumbents_approach_change_nothing_an_agent_sees(
    tmp_path, when
):
    clean, dirty = two_students(tmp_path / "clean"), two_students(tmp_path / "dirty")
    for lab in (clean, dirty):  # both labs run the same agent actions
        if when == "before" and lab is dirty:
            plant_hidden_every_end(lab)
        trials = ids(lab, seeds=(0, 1))
        settle(lab, trials)
        if (
            when == "after_checkpoint"
        ):  # the summary is posted, then the hidden runs end: nothing is due again
            assert checkpoint(lab)["ok"] is True
        if when != "before" and lab is dirty:
            plant_hidden_every_end(
                lab
            )  # their moves come after the batch settled: they must not move ``seq``
    assert dirty.sub.approach_trials("A-001", frozenset({"full_eval"})) and not clean.sub.approach_trials("A-001", frozenset({"full_eval"}))  # fmt: skip
    assert (when == "after_checkpoint") == (due(dirty) is None) == (due(clean) is None)
    assert (due(dirty) or {}).get("batch") == (due(clean) or {}).get("batch")
    assert observe(clean) == observe(dirty)


def test_a_real_nomination_does_not_make_the_incumbents_student_owe_a_summary(tmp_path):
    lab = two_students(tmp_path)
    candidate(
        lab, 1, approach="A-002", verdict="accepted", commit="f" * 40
    )  # the incumbent: another student's approach
    ids(lab)
    assert nominate(lab)["ok"] is True
    hidden = [t for t, r in lab.sub.runs.items() if r.kind == "full_eval"]
    assert {lab.sub.runs[t].approach for t in hidden} == {"A-001", "A-002"}
    for t in hidden:
        for state in ("approved", "queued", "running", "finished", "scored"):
            lab.sub.move([t], state)
    assert due(lab, "A-001") is None and due(lab, "A-002") is None
    assert lab.view.student_view("student2-g1")["approaches"][0]["summary_due"] is None


# ------------------------------------------------------------------------------- post_checkpoint


def test_a_checkpoint_is_written_with_the_lab_snapshots_and_posts_the_event(tmp_path):
    lab = make_phase1(tmp_path)
    [trial] = ids(lab)
    score(lab, trial, c1=0.25)
    settle(lab, [trial])
    got = checkpoint(
        lab,
        best_trial_ids=[trial],
        next_step=f"repeat {{{{{trial}:rel_l2}}}} with lr 1e-3",
    )
    assert got["ok"] is True and got["checkpoint"] == "CP-0001"
    record = find_record(lab.notebook, Checkpoint, "CP-0001")[0]
    assert (record.approach, record.originator, record.why) == (
        "A-001",
        "student1-g1",
        CHECKPOINT["why"],
    )
    assert record.scores == {trial: pytest.approx(0.25)} and record.budget_used["trials"] == 1 and "node_hours" in record.budget_used  # fmt: skip
    assert "current_best" in got and got["scores"] == record.scores
    [event] = events(lab, "checkpoint.posted")
    assert event["subject"] == "A-001" and event["data"]["agent"] == "student1-g1"


def test_digits_are_allowed_in_checkpoint_prose(tmp_path):
    lab = make_phase1(tmp_path)
    assert (
        checkpoint(
            lab,
            tried=["ResNet-50, lr 1e-3, 0.93 on 3 seeds"],
            why="2e-4 is half of 4e-4",
        )["ok"]
        is True
    )


@pytest.mark.parametrize(
    "change",
    [
        {"tried": ["x"] * 9},
        {"tried": ["a" * 241]},
        {"tried": ["two\nlines"]},
        {"dead_ends": ["d"] * 9},
        {"next_step": "n" * 401},
        {"why": "w" * 401},
        {
            "tried": ["t" * 240] * 8,
            "dead_ends": ["d" * 240] * 2,
        },  # the prose together is over 2000
        {"tried": []},
        {"approach": "A-001", "extra": 1},
    ],
)
def test_the_caps_of_a_checkpoint(tmp_path, change):
    lab = make_phase1(tmp_path)
    refused(lab, lab.agent, "post_checkpoint", "invalid", **{**CHECKPOINT, **change})


@pytest.mark.parametrize(
    "prefix", ["[lab] ", "[professor] ", "[stand-in] ", "  [Lab] "]
)
def test_checkpoint_prose_may_not_start_in_the_voice_of_the_lab(tmp_path, prefix):
    lab = make_phase1(tmp_path)
    for field, value in (("why", prefix + "all is well"), ("next_step", prefix + "go"), ("tried", [prefix + "x"]), ("dead_ends", [prefix + "x"])):  # fmt: skip
        refused(
            lab, lab.agent, "post_checkpoint", "invalid", **{**CHECKPOINT, field: value}
        )
    assert (
        checkpoint(lab, why="the [lab] runs it, so I do not")["ok"] is True
    )  # only a leading tag is refused


def test_the_approach_and_trials_of_a_checkpoint_must_be_the_callers_and_visible(
    tmp_path,
):
    lab = two_students(tmp_path)
    [mine] = ids(lab)
    score(lab, mine, c1=0.5)
    refused(
        lab, PEER, "post_checkpoint", "not_found", **CHECKPOINT
    )  # a peer's approach looks unknown
    refused(
        lab,
        lab.agent,
        "post_checkpoint",
        "not_found",
        **{**CHECKPOINT, "approach": "A-009"},
    )
    assert lab.call(POSTDOC, "post_checkpoint", **CHECKPOINT)["code"] == "role"
    hidden = plant_hidden_every_end(lab)["A-001"][0]
    refused(
        lab,
        lab.agent,
        "post_checkpoint",
        "invalid",
        **{**CHECKPOINT, "best_trial_ids": [hidden]},
    )  # H- does not match T-: the model
    peer_trial = ids(lab, approach="A-002", agent=PEER)[0]
    refused(
        lab,
        lab.agent,
        "post_checkpoint",
        "invalid",
        **{**CHECKPOINT, "best_trial_ids": [peer_trial]},
    )


def test_the_placeholders_of_a_checkpoint_must_name_a_scored_visible_trial_of_the_approach(
    tmp_path,
):
    lab = two_students(tmp_path)
    [mine], [theirs] = ids(lab), ids(lab, approach="A-002", agent=PEER)
    score(lab, theirs, c1=0.5)
    for text in (
        f"{{{{{mine}:rel_l2}}}}",
        f"{{{{{theirs}:rel_l2}}}}",
        "{{T-000999:rel_l2}}",
        "{{H-000001:rel_l2}}",
    ):
        refused(lab, lab.agent, "post_checkpoint", "unresolved_placeholder", **{**CHECKPOINT, "why": text})  # unscored, a peer's, unknown, hidden: one sentence  # fmt: skip
    score(lab, mine, c1=0.5)
    assert checkpoint(lab, why=f"{{{{{mine}:rel_l2}}}} is the best")["ok"] is True


def test_a_checkpoint_of_a_proposed_approach_is_refused(tmp_path):
    lab = make_phase1(tmp_path, approach={"status": "proposed"})
    refused(lab, lab.agent, "post_checkpoint", "approach_not_agreed", **CHECKPOINT)


# ------------------------------------------------------------------- flow status and task (R3)


def view(lab, approach="A-001"):
    return next(
        a
        for a in lab.view.student_view("student1-g1")["approaches"]
        if a["approach"] == approach
    )


def clean_report(lab, stage="screen"):
    lab.write_report("RP-001", stage=stage)


SCENARIOS = {  # name -> (setup(lab), flow_status, start of task)
    "exploring": (lambda lab: None, "exploring", "working (no trial in flight)"),
    "screening": (
        lambda lab: clean_report(lab),
        "screening",
        "report RP-001 (screen) awaiting the postdoc's verdict",
    ),
    "full": (
        lambda lab: clean_report(lab, "full"),
        "full report",
        "report RP-001 (full) awaiting the postdoc's verdict",
    ),
    "ablation": (
        lambda lab: clean_report(lab, "ablation"),
        "ablation",
        "report RP-001 (ablation)",
    ),
    "closing": (
        lambda lab: clean_report(lab, "close"),
        "closing",
        "report RP-001 (close)",
    ),
    "returned": (
        lambda lab: (clean_report(lab), mark(lab, "returned_by_postdoc")),
        "screening",
        "revising report RP-001",
    ),
    "awaiting": (
        lambda lab: (clean_report(lab), mark(lab, "accepted_by_postdoc", "good")),
        "awaiting the professor's mark",
        "report RP-001 (screen) awaiting the professor's mark",
    ),
    "sent_back": (
        lambda lab: (clean_report(lab), mark(lab, "sent_back_by_professor")),
        "sent back by the professor",
        "revising report RP-001",
    ),
    "engineering": (
        lambda lab: (
            clean_report(lab),
            mark(lab, "accepted_by_postdoc", "engineer"),
            mark(lab, "approved_by_professor"),
        ),
        "engineering",
        "working",
    ),
    "bad": (
        lambda lab: (
            clean_report(lab),
            mark(lab, "accepted_by_postdoc", "bad"),
            mark(lab, "approved_by_professor"),
        ),
        "bad",
        "working",
    ),
    "refine": (
        lambda lab: (
            clean_report(lab),
            mark(lab, "accepted_by_postdoc", "refine"),
            mark(lab, "approved_by_professor"),
        ),
        "in refinement",
        "working",
    ),
    "good": (
        lambda lab: (
            clean_report(lab),
            mark(lab, "accepted_by_postdoc", "good"),
            mark(lab, "approved_by_professor"),
        ),
        "good, candidate next",
        "working",
    ),
    "evaluating": (
        lambda lab: candidate(lab, 1),
        "candidate under hidden evaluation",
        "candidate C-P-001-01 under hidden evaluation",
    ),
    "accepted": (
        lambda lab: (candidate(lab, 1), release(lab, "C-P-001-01", "accepted", -1.0)),
        "candidate accepted",
        "working",
    ),
    "rejected": (
        lambda lab: (candidate(lab, 1), release(lab, "C-P-001-01", "rejected", -1.0)),
        "candidate rejected",
        "working",
    ),
    "evaluating_after_good": (
        lambda lab: (
            clean_report(lab),
            mark(lab, "accepted_by_postdoc", "good"),
            mark(lab, "approved_by_professor"),
            candidate(lab, 1),
        ),
        "candidate under hidden evaluation",
        "candidate C-P-001-01",
    ),
    "ended_rejected": (
        lambda lab: (clean_report(lab), mark(lab, "rejected_by_professor")),
        "ended (rejected by the professor)",
        "writing the handoff note",
    ),
    "ended_closed": (
        lambda lab: (clean_report(lab, "close"), mark(lab, "approved_by_professor")),
        "ended (closed)",
        "writing the handoff note",
    ),
    "ended_stopped": (
        lambda lab: (
            append_decision(
                lab.decisions,
                kind="approach_stop",
                by="professor",
                target="A-001",
                value={"node_hours_milli": 0, "trials": 0},
                reason="r",
            ),
            write_record(
                lab.notebook,
                find_record(lab.notebook, Approach, "A-001")[0].model_copy(
                    update={"status": "abandoned"}
                ),
            ),
        ),
        "ended (stopped by the professor)",
        "writing the handoff note",
    ),
    "abandoned": (
        lambda lab: write_record(
            lab.notebook,
            find_record(lab.notebook, Approach, "A-001")[0].model_copy(
                update={"status": "abandoned"}
            ),
        ),
        "abandoned",
        "nothing; the approach was abandoned",  # was "working": an ended approach says it ended (console review)
    ),
}


@pytest.mark.parametrize("name", SCENARIOS)
def test_the_flow_status_and_task_of_each_state_of_an_approach(tmp_path, name):
    setup, status, task = SCENARIOS[name]
    lab = make_phase1(tmp_path)
    setup(lab)
    got = view(lab)
    assert got["flow_status"] == status and got["task"].startswith(task), got


def test_proposed_approach_waits_for_the_postdoc_and_names_its_request(tmp_path):
    lab = make_phase1(tmp_path)
    a = propose(lab)
    got = view(lab, a)
    assert (
        got["flow_status"] == "proposed"
        and got["task"] == f"waiting for the postdoc to agree to {a} (request R-0001)"
    )


def test_the_last_rule_of_the_task_adds_the_next_step_of_the_newest_checkpoint_shown_inert(
    tmp_path,
):
    lab = make_phase1(tmp_path)
    assert view(lab)["task"] == "working (no trial in flight)"
    checkpoint(lab, next_step="first")
    checkpoint(lab, next_step="read the <b>‮</b> logs")
    assert view(lab)["task"] == "working (no trial in flight); next step, in the student's words: read the <b><U+202E></b> logs"  # fmt: skip


def test_a_finished_student_with_its_handoff_written_waits_to_be_replaced(tmp_path):
    lab = make_phase1(tmp_path)
    ended(lab)
    for trial in list(lab.sub.runs):  # the report's trial is not the point here
        lab.sub.move([trial], "cancelled")
    lab.flow.close_request(
        "student1-g1", "report_verdict", "report", "RP-001"
    )  # what record_verdict does
    marker = lab.sub.state_dir / "agents" / "student1-g1" / "handoff"
    assert view(lab)["task"] == "writing the handoff note"
    marker.parent.mkdir(parents=True)
    write_durable(marker, "problems/P-001/handoff.md")
    assert view(lab)["task"] == "done; waiting to be replaced"


def test_the_task_follows_the_plans_priority_list(tmp_path):
    lab = make_phase1(tmp_path)
    [trial] = ids(lab)
    assert view(lab)["task"].startswith("1 trial in flight")
    request = lab.call(lab.agent, "request_postdoc", reason="blocked", problem="P-001", fields={"attempts": ["a", "b"], "searched": "x"}, text="stuck")  # fmt: skip
    assert view(lab)["task"].startswith(
        "1 trial in flight"
    )  # trials come before an open request (rule 7 before 8)
    lab.sub.move([trial], "cancelled")
    assert view(lab)["task"] == f"waiting on request {request['request']} (blocked)"
    lab.sub.file_approval(
        "student1-g1",
        Subject(
            type="large_compute",
            target="A-001",
            base="a" * 64,
            change={"reserved_milli": 1000, "trials": 2},
        ),
    )
    assert (
        view(lab)["task"] == "waiting for the professor's approval AR-0001"
    )  # rule 3 before 8
    candidate(lab, 1)
    clean_report(lab)
    assert (
        view(lab)["task"] == "waiting for the professor's approval AR-0001"
    )  # rule 3 before 4 and 6
    lab.agent_states["student1-g1"] = "paused"
    assert (
        view(lab)["task"] == "session paused"
    )  # rule 1 first, and the flow status is unchanged
    assert view(lab)["flow_status"] == "screening"


def test_trials_in_flight_are_counted_by_state_and_batch_in_the_task(tmp_path):
    lab = make_phase1(tmp_path)
    first, second = ids(lab, seeds=(0, 1))
    lab.sub.move([second], "queued"), lab.sub.move([second], "running")
    task = view(lab)["task"]
    assert (
        task.startswith("2 trials in flight")
        and lab.sub.runs[first].batch in task
        and "1 running" in task
    )


def test_one_line_is_the_claim_cut_to_its_first_line_and_200_characters_and_shown_inert(
    tmp_path,
):
    lab = make_phase1(tmp_path, approach={"claim": "first line\nsecond line"})
    assert view(lab)["one_line"] == "first line"
    lab = make_phase1(tmp_path / "b", approach={"claim": "c" * 300})
    assert (
        view(lab)["one_line"] == "c" * 199 + "…" and len(view(lab)["one_line"]) == 200
    )
    lab = make_phase1(tmp_path / "c", approach={"claim": "<b>‮</b>"})
    assert "<U+202E>" in view(lab)["one_line"]


def test_lab_state_of_a_student_is_the_student_view_and_its_entries_carry_the_new_keys(
    tmp_path,
):
    lab = make_phase1(tmp_path)
    settle(lab, ids(lab))
    state = lab.call(lab.agent, "lab_state")
    shown = lab.view.student_view("student1-g1")
    assert {k: state[k] for k in shown} == shown
    [entry] = shown["approaches"]
    assert {"flow_status", "task", "summary_due", "one_line"} <= entry.keys() and entry[
        "summary_due"
    ] == {"batch": due(lab)["batch"]}  # no journal position


# ---------------------------------------------------------------------------------- fill (R3)


def test_fill_shows_the_value_and_evaluator_of_what_it_can_resolve_and_leaves_the_rest(
    tmp_path,
):
    lab = make_phase1(tmp_path)
    [trial] = ids(lab)
    score(lab, trial, c1=0.25, c2=0.5)
    candidate(lab, 1)
    release(lab, "C-P-001-01", "accepted", -1.2)
    text = f"a {{{{{trial}:rel_l2}}}} b {{{{{trial}:nope}}}} c {{{{T-000999:rel_l2}}}} d {{{{C-P-001-01:full}}}} e {{{{H-000001:rel_l2}}}} 1e-3"
    got = lab.flow.fill(text)
    assert got.startswith(
        "a 0.375 (evaluator v1) b {{" + trial + ":nope}} c {{T-000999:rel_l2}} d -1.2"
    )
    assert "e {{H-000001:rel_l2}} 1e-3" in got
    assert lab.flow.fill("no placeholder") == "no placeholder"


def test_fill_leaves_an_unreleased_or_unscored_candidate_as_typed(tmp_path):
    lab = make_phase1(tmp_path)
    candidate(lab, 1)
    assert lab.flow.fill("{{C-P-001-01:full}}") == "{{C-P-001-01:full}} (verdict not released yet)"  # fmt: skip
    release(lab, "C-P-001-01", "not_judged", None)
    assert lab.flow.fill("{{C-P-001-01:full}}") == "{{C-P-001-01:full}} (not judged: no score)"  # fmt: skip
    assert lab.flow.fill("{{C-P-001-99:full}} {{H-000001:rel_l2}}") == "{{C-P-001-99:full}} {{H-000001:rel_l2}}"  # a name the lab does not know, or a hidden run, gets no note: it would tell them apart  # fmt: skip


def test_fill_is_idempotent_and_rewrites_a_note_an_agent_quoted(tmp_path):
    lab = make_phase1(tmp_path)
    candidate(lab, 1)
    text = "{{C-P-001-01:full}} and {{C-P-001-01:full}} (verdict not released yet) and {{C-P-001-01:full}} (not judged: no score)"  # fmt: skip
    once = lab.flow.fill(text)
    assert once == " and ".join(["{{C-P-001-01:full}} (verdict not released yet)"] * 3) and lab.flow.fill(once) == once  # fmt: skip  # the note is not doubled, and a quoted wrong one is corrected
    release(lab, "C-P-001-01", "not_judged", None)
    assert lab.flow.fill(once) == " and ".join(
        ["{{C-P-001-01:full}} (not judged: no score)"] * 3
    )
    release_lab = make_phase1(tmp_path / "released")
    candidate(release_lab, 1)
    release(release_lab, "C-P-001-01", "accepted", -1.2)
    assert release_lab.flow.fill(once) == " and ".join(
        ["-1.2"] * 3
    )  # a stale note goes with the placeholder
    assert (
        release_lab.flow.fill(release_lab.flow.fill(once)) == "-1.2 and -1.2 and -1.2"
    )
    assert lab.flow.typed_digits("{{C-P-001-01:full}} (verdict not released yet)") == []


# ------------------------------------------------------------------------ ideas and direction (R9)


def idea(lab, agent=None, **change):
    return lab.call(agent or lab.agent, "post_idea_note", **{"idea": "try a wider net, say 128 units", "prompted_by": [], "belongs_to": "P-001", **change})  # fmt: skip


def test_an_idea_note_is_written_by_the_lab_for_the_caller_and_digits_are_allowed(
    tmp_path,
):
    lab = make_phase1(tmp_path)
    [trial] = ids(lab)
    assert idea(lab, prompted_by=[trial]) == {"ok": True, "note": "N-0001"}
    assert idea(lab, POSTDOC, belongs_to="outside")["note"] == "N-0002"
    notes = list_records(lab.notebook, IdeaNote)
    assert [(n.originator, n.status, n.belongs_to) for n in notes] == [("student1-g1", "open", "P-001"), ("postdoc", "open", "outside")]  # fmt: skip
    assert (
        lab.flow.post_idea_note("stand_in", "an idea from the stand-in", [], "P-001")
        == "N-0003"
    )
    assert find_record(lab.notebook, IdeaNote, "N-0003")[0].originator == "stand_in"


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"idea": "x" * 601}, "invalid"), ({"idea": "a\nb\nc\nd"}, "invalid"), ({"idea": ""}, "invalid"),
        ({"idea": "[lab] do it"}, "invalid"), ({"idea": "[professor] do it"}, "invalid"), ({"idea": "[stand-in] do it"}, "invalid"),
        ({"belongs_to": "P-009"}, "not_found"), ({"belongs_to": "elsewhere"}, "invalid"), ({"prompted_by": ["T-000999"]}, "not_found"),
        ({"prompted_by": ["H-000001"]}, "not_found"), ({"prompted_by": ["P-001"] * 9}, "invalid"),
    ],
)  # fmt: skip
def test_the_checks_of_an_idea_note(tmp_path, change, code):
    lab = make_phase1(tmp_path)
    assert idea(lab, **change)["code"] == code
    assert not list_records(lab.notebook, IdeaNote)


def test_only_the_postdoc_sets_the_status_of_an_idea_note_and_a_reason_is_required(
    tmp_path,
):
    lab = make_phase1(tmp_path)
    idea(lab)
    assert (
        lab.call(
            lab.agent,
            "set_idea_note_status",
            note="N-0001",
            status="parked",
            reason="later",
        )["code"]
        == "role"
    )
    assert (
        lab.call(POSTDOC, "set_idea_note_status", note="N-0001", status="parked")[
            "code"
        ]
        == "invalid"
    )
    assert (
        lab.call(
            POSTDOC, "set_idea_note_status", note="N-0009", status="parked", reason="r"
        )["code"]
        == "not_found"
    )
    assert lab.call(POSTDOC, "set_idea_note_status", note="N-0001", status="parked", reason="later") == {"ok": True, "note": "N-0001", "status": "parked"}  # fmt: skip
    assert find_record(lab.notebook, IdeaNote, "N-0001")[0].status_reason == "later"
    assert (
        lab.call(POSTDOC, "set_idea_note_status", note="N-0001", status="open")["ok"]
        is True
    )  # reopening needs none


def test_the_postdoc_sees_the_direction_and_all_open_ideas_and_a_student_those_of_its_problem(
    tmp_path,
):
    lab = make_phase1(tmp_path)
    write_record(lab.notebook, Problem(id="P-002", originator="professor", created_at=NOW, question="q", success_test="s", baseline="b", site="test"))  # fmt: skip
    idea(lab), idea(lab, POSTDOC, belongs_to="P-002"), idea(lab, belongs_to="outside"), idea(lab, belongs_to="P-001", idea="parked one")  # fmt: skip
    lab.call(
        POSTDOC, "set_idea_note_status", note="N-0004", status="dropped", reason="no"
    )
    assert lab.call(POSTDOC, "lab_state")["direction"] is None
    first = lab.flow.write_direction(
        "professor", "Fast solvers", "Solve it 10x faster."
    )
    second = lab.flow.write_direction("stand_in", "Fast and exact", "Both.")
    assert (first, second) == ("DIR-01", "DIR-02")
    postdoc = lab.call(POSTDOC, "lab_state")
    assert postdoc["direction"] == {
        "direction": "DIR-02",
        "title": "Fast and exact",
        "goal": "Both.",
    }
    assert [i["note"] for i in postdoc["ideas"]] == ["N-0001", "N-0002", "N-0003"]
    assert [i["note"] for i in lab.call(lab.agent, "lab_state")["ideas"]] == [
        "N-0001"
    ]  # its problem only: not P-002, not "outside", not dropped
    assert "direction" not in lab.call(lab.agent, "lab_state")


def test_an_idea_is_taken_by_the_approaches_that_build_on_it(tmp_path):
    lab = make_phase1(tmp_path)
    idea(lab)
    assert lab.call(POSTDOC, "lab_state")["ideas"][0]["taken_by"] == []
    write_record(lab.notebook, find_record(lab.notebook, Approach, "A-001")[0].model_copy(update={"id": "A-002", "builds_on": ["N-0001"]}))  # fmt: skip
    assert lab.call(POSTDOC, "lab_state")["ideas"][0]["taken_by"] == ["A-002"]


def test_idea_text_in_lab_state_is_shown_inert(tmp_path):
    lab = make_phase1(tmp_path)
    idea(lab, idea="<script>x</script>‮")
    assert "<U+202E>" in lab.call(POSTDOC, "lab_state")["ideas"][0]["idea"]


@pytest.mark.parametrize("who", ["professor", "stand_in"])
def test_a_direction_is_written_for_the_professor_or_the_stand_in(tmp_path, who):
    lab = make_phase1(tmp_path)
    assert lab.flow.write_direction(who, "Title", "Goal with 10 numbers") == "DIR-01"
    record = find_record(lab.notebook, Direction, "DIR-01")[0]
    assert (record.originator, record.title) == (who, "Title")


@pytest.mark.parametrize(
    ("who", "title", "goal"),
    [
        ("postdoc", "t", "g"),
        ("student1-g1", "t", "g"),
        ("professor", "", "g"),
        ("professor", "a\nb", "g"),
        ("professor", "t" * 121, "g"),
        ("professor", "t", ""),
        ("professor", "t", "g" * 1001),
        ("professor", "[lab] t", "g"),
        ("professor", "t", "[professor] g"),
    ],
)
def test_the_checks_of_a_direction(tmp_path, who, title, goal):
    lab = make_phase1(tmp_path)
    with pytest.raises(Refusal) as caught:
        lab.flow.write_direction(who, title, goal)
    assert caught.value.code == "invalid" and not list_records(lab.notebook, Direction)


# ---------------------------------------------------------------------------- closing summary (R9)


def blocked_request(lab, reason="blocked"):
    fields = {"blocked": {"attempts": ["a", "b"], "searched": "x"}, "more_budget": {"used": "u", "would_buy": "w"}, "overlap": {"own_position": "o", "other_position": "p"}}[reason]  # fmt: skip
    return lab.call(
        lab.agent,
        "request_postdoc",
        reason=reason,
        problem="P-001",
        fields=fields,
        text="please",
    )["request"]


@pytest.mark.parametrize("reason", ["blocked", "more_budget", "overlap"])
def test_the_postdoc_needs_a_summary_to_close_and_to_answer_a_blocked_or_budget_request(
    tmp_path, reason
):
    lab = make_phase1(tmp_path)
    r = blocked_request(lab, reason)
    needs_it = reason != "overlap"
    got = lab.call(POSTDOC, "reply_request", request=r, text="an answer")
    assert (got["ok"], got.get("code")) == (
        (False, "invalid") if needs_it else (True, None)
    )
    assert (
        lab.call(POSTDOC, "reply_request", request=r, text="done", close=True)["code"]
        == "invalid"
    )
    assert lab.call(POSTDOC, "reply_request", request=r, text="done", close=True, summary="Settled: use the smaller grid.")["ok"] is True  # fmt: skip
    assert (
        find_record(lab.notebook, Request, r)[0].closing_summary
        == "Settled: use the smaller grid."
    )
    assert find_record(lab.notebook, Request, r)[0].status == "closed"


def test_a_closing_summary_is_one_short_paragraph_without_typed_digits_or_a_lab_voice(
    tmp_path,
):
    lab = make_phase1(tmp_path)
    r = blocked_request(lab)
    for bad in (
        "x" * 601,
        "line\n\nline",
        "the loss fell to 0.93",
        "[lab] settled",
        "[professor] settled",
        "[stand-in] settled",
        "",
    ):
        got = lab.call(
            POSTDOC, "reply_request", request=r, text="t", close=True, summary=bad
        )
        assert got["code"] == "invalid", bad
    assert find_record(lab.notebook, Request, r)[0].closing_summary is None and find_record(lab.notebook, Request, r)[0].status == "open"  # fmt: skip
    trial = ids(lab)[0]
    score(lab, trial, c1=0.25)
    assert lab.call(POSTDOC, "reply_request", request=r, text="t", close=True, summary=f"It scored {{{{{trial}:rel_l2}}}} in {trial}.")["ok"] is True  # fmt: skip


def test_a_student_may_not_give_a_summary(tmp_path):
    lab = make_phase1(tmp_path)
    r = blocked_request(lab)
    assert (
        lab.call(lab.agent, "reply_request", request=r, text="more", summary="mine")[
            "code"
        ]
        == "role"
    )


def test_the_tools_of_this_track_are_offered_to_the_right_roles(tmp_path):
    lab = make_phase1(tmp_path)
    names = {
        role: {t["name"] for t in lab.list(agent)}
        for role, agent in PROXY_AGENTS.items()
    }
    assert {"post_checkpoint", "post_idea_note"} <= names[
        "student"
    ] and "set_idea_note_status" not in names["student"]
    assert {"post_idea_note", "set_idea_note_status"} <= names[
        "postdoc"
    ] and "post_checkpoint" not in names["postdoc"]
    assert (
        not {"post_checkpoint", "post_idea_note", "set_idea_note_status"}
        & names["skeptic"]
    )
    assert "write_direction" not in {
        n for ns in names.values() for n in ns
    }  # the console form calls it, no agent does


def test_the_lab_voice_check_is_one_function_of_the_records(tmp_path):
    with pytest.raises(ValueError, match="lab"):
        Checkpoint(
            id="CP-0001",
            originator="student1-g1",
            created_at=utc_now(),
            approach="A-001",
            tried=["[lab] x"],
            next_step="n",
            why="w",
        )
