"""The daily digest (interface spec Section 8): a pure function of lab state, with no hidden event."""

import copy
import json
from dataclasses import replace

import pytest
from autoresearch import records
from autoresearch.digest import DigestState, build_digest
from autoresearch.pings import Event
from autoresearch.records import (
    ApprovalRequest,
    Decision,
    RunRecord,
    Subject,
    read_record,
    recover_notebook,
    write_record,
)

SINCE, UNTIL = "2026-12-13T07:00:00Z", "2026-12-14T07:00:00Z"
COMMIT, SHA = "b" * 40, "a" * 64
IN, BEFORE = "2026-12-13T12:00:00Z", "2026-12-12T12:00:00Z"
RUN = {
    "kind": "agent",
    "batch": "B-000001",
    "lab": "test-lab",
    "site": "perlmutter",
    "problem": "P-001",
    "approach": "A-001",
    "template": "t",
    "overrides": [],
    "seed": 1,
    "steps": 10,
    "commit": COMMIT,
    "branch": "b",
    "pending_capabilities": [],
    "evaluator": {"working_commit": COMMIT, "private_commit": None, "case_set": "s"},
    "config_commits": {"lab_yaml": COMMIT, "site_file": COMMIT},
    "data_sha256": {},
    "reserved_node_hours": 0.5,
    "review_required": True,
    "submitted_at": IN,
    "retry_of": None,
}


def run(trial, student):
    return RunRecord(**{**RUN, "trial": trial, "student": student})


def trial_event(seq, trial, state, at=IN, **data):
    return Event(
        seq=seq,
        at=at,
        event="trial.state",
        severity="info",
        subject=trial,
        summary="",
        data={"state": state, **data},
    )


def event(seq, name, subject, at=IN, summary="s", **data):
    return Event(
        seq=seq,
        at=at,
        event=name,
        severity="info",
        subject=subject,
        summary=summary,
        data=data,
    )


def decision(**kw):
    return Decision(**{"at": IN, **kw})


def rec(kind, id_, created_at=IN, originator="postdoc", **fields):
    base = {
        "approach": dict(
            problem="P-001",
            claim="c",
            first_decisive_test="t",
            kill_criterion="k",
            budget_request={"node_hours_milli": 1, "trials": 1},
            method_family="m",
            component_changed="c",
            data_used="d",
            builds_on=[],
            template="t",
            trial_steps=1,
            student="student1-g1",
            branch="b",
        ),
        "question": dict(text="why? <script>alert(1)</script>"),
        "alert": dict(scope={}, reason="r", main_commit=COMMIT),
        "report": dict(
            problem="P-001",
            approach="A-001",
            stage="screen",
            proposed_verdict="good",
            claim="c",
            summary="s",
        ),
        "idea_note": dict(idea="i", belongs_to="outside"),
        "review": dict(
            verdict="fail",
            commit_range=COMMIT,
            purpose="p",
            requested_by="lab_manager",
            reviewer="reviewer-RV-001",
        ),
        "audit": dict(
            method_vs_code="m",
            config_check="c",
            verdict="fail",
            target="RP-001",
            skeptic="skeptic-RP-001",
        ),
    }
    return records.KINDS[kind](
        id=id_, originator=originator, created_at=created_at, **{**base[kind], **fields}
    )


def request(id_, target="P-001"):
    subject = Subject(
        type="direction_change", target=target, base=SHA, change={"x": "y"}
    )
    return ApprovalRequest.issue(
        id=id_, requested_by="postdoc", created_at=IN, subject=subject, note="n"
    )


def state(**over):
    events = [
        trial_event(1, "T-000001", "pending", at=BEFORE),
        trial_event(2, "T-000001", "finished"),  # finished in the period
        trial_event(3, "T-000002", "running"),  # pending at the end
        trial_event(
            4, "T-000003", "failed", failure="nonzero_exit"
        ),  # failed in the period
        trial_event(
            5, "T-000004", "scored", at=BEFORE
        ),  # finished before the period: not counted
        trial_event(6, "T-000005", "pending"),
        trial_event(7, "T-000005", "cancelled"),  # neither finished, failed nor pending
        trial_event(8, "T-000006", "counted"),  # student2
        event(
            9,
            "security.refused",
            "student1-g1",
            agent="student1-g1",
            rule="auth",
            summary="SECRET DETAIL of the refusal",
        ),
        event(
            10,
            "security.refused",
            "student1-g1",
            agent="student1-g1",
            rule="auth",
            summary="SECRET DETAIL again",
        ),
        event(11, "agent.paused", "student1-g1", agent="student1-g1", cause="security"),
        event(
            12,
            "security.refused",
            "student2-g1",
            at=BEFORE,
            agent="student2-g1",
            rule="framing",
        ),  # before the period
    ]
    base = dict(
        since=SINCE,
        until=UNTIL,
        day="2026-12-14",
        events=events,
        decisions=[
            decision(
                kind="mark",
                by="postdoc",
                value="accepted_by_postdoc",
                verdict="good",
                target="RP-001",
                record_sha256=SHA,
            ),
            decision(
                kind="mark",
                by="postdoc",
                value="accepted_by_postdoc",
                verdict="good",
                target="RP-002",
                record_sha256=SHA,
            ),
            decision(
                kind="mark",
                by="professor",
                value="sent_back_by_professor",
                reason="x",
                target="RP-002",
                record_sha256=SHA,
            ),
            decision(
                kind="mark",
                by="postdoc",
                value="returned_by_postdoc",
                reason="r",
                target="RP-003",
                record_sha256=SHA,
            ),
            decision(
                kind="budget_allocation",
                by="postdoc",
                target="student1-g1",
                value={"problem": "P-001", "node_hours_milli": 1, "trials": 1},
            ),
            decision(
                kind="pool_extension",
                by="postdoc",
                target="P-001",
                value={"node_hours_milli": 1, "trials": 1, "days": 1},
            ),
            decision(
                kind="approval",
                by="professor",
                value="approve",
                target="AR-0002",
                request_sha256=SHA,
            ),
            decision(
                kind="alert_cleared", by="postdoc", reason="fixed", target="AL-0002"
            ),
            decision(kind="originator_disowned", by="professor", target="N-0002"),
            decision(
                kind="acceptance",
                by="lab_manager",
                value={"verdict": "accepted", "rounded_full_score": 0.25},
                target="C-1",
            ),
            decision(
                kind="mark",
                by="postdoc",
                value="accepted_by_postdoc",
                verdict="good",
                target="RP-000",
                record_sha256=SHA,
                at=BEFORE,
            ),
        ],
        records=[
            rec("approach", "A-001", status="agreed"),
            rec(
                "approach",
                "A-002",
                status="proposed",
                student="student2-g1",
                objections=[{"at": IN, "reason": "o"}],
            ),
            rec(
                "approach",
                "A-003",
                created_at=BEFORE,
                status="agreed",
                objections=[{"at": BEFORE, "reason": "o"}],
            ),
            rec("question", "Q-0001"),
            rec("question", "Q-0002", status="answered"),
            rec("alert", "AL-0001"),
            rec("alert", "AL-0002"),
            rec("report", "RP-001"),
            rec("report", "RP-002"),
            rec("report", "RP-003"),
            rec("idea_note", "N-0001", originator="professor_present"),
            rec("idea_note", "N-0002", originator="professor_present"),  # disowned
            rec(
                "idea_note", "N-0003", originator="professor_present", created_at=BEFORE
            ),
            rec("idea_note", "N-0004", originator="student1-g1"),
        ],
        approval_requests=[request("AR-0001"), request("AR-0002")],
        runs=[
            run(f"T-00000{i}", s)
            for i, s in [
                (1, "student1-g1"),
                (2, "student1-g1"),
                (3, "student1-g1"),
                (4, "student1-g1"),
                (5, "student1-g1"),
                (6, "student2-g1"),
            ]
        ],
        charges={
            "T-000001": 0.5,
            "T-000002": 0.25,
            "T-000003": 0.125,
            "T-000004": 1.0,
            "T-000006": 2.0,
        },
        pools={"P-001": {"used": 3.875, "left": 6.125}},
        candidates=[
            {"id": "C-1", "problem": "P-001", "nominated_at": IN},
            {"id": "C-2", "problem": "P-001", "nominated_at": BEFORE},
        ],
        refusals={
            ("student1-g1", "route"): 3,
            ("student1-g1", "auth"): 2,
            ("student2-g1", "message_size"): 1,
        },
    )
    return DigestState(**{**base, **over})


def facts(**over):
    digest, _ = build_digest(state(**over))
    return digest.facts


def test_per_student_trials_charges_and_approaches():
    s = facts()["students"]
    assert s["student1-g1"] == {
        "trials_finished": 1,
        "trials_failed": 1,
        "trials_pending": 1,
        "node_hours": 1.875,
        "approaches": {"A-001": "agreed", "A-003": "agreed"},
    }
    assert s["student2-g1"] == {
        "trials_finished": 1,
        "trials_failed": 0,
        "trials_pending": 0,
        "node_hours": 2.0,
        "approaches": {"A-002": "proposed"},
    }


def test_per_problem_pool_candidates_and_verdicts():
    assert facts()["problems"] == {
        "P-001": {
            "pool_used": 3.875,
            "pool_left": 6.125,
            "candidates_nominated": 1,
            "verdicts": [
                {"candidate": "C-1", "verdict": "accepted", "rounded_full_score": 0.25}
            ],
        }
    }


def test_an_acceptance_for_an_unknown_candidate_is_refused():
    with pytest.raises(ValueError, match="unknown candidate"):
        build_digest(state(candidates=[]))


def test_the_postdocs_decisions_in_the_period():
    assert facts()["postdoc"] == {
        "approaches_agreed": ["A-001"],
        "approach_objections": 1,
        "reports_accepted": ["RP-001", "RP-002"],
        "reports_returned": ["RP-003"],
        "budget_allocations": 1,
        "pool_extensions": 1,
    }


def test_what_waits_for_the_professor():
    assert facts()["waiting"] == {
        "approval_requests": ["AR-0001"],  # AR-0002 has an approval decision
        "questions": ["Q-0001"],
        "alerts": ["AL-0001"],
        "reports_awaiting_mark": [
            "RP-001"
        ],  # RP-002 was sent back; RP-003 was returned by the postdoc
        "professor_present_items": {
            "N-0001": None
        },  # N-0002 disowned, N-0003 before the period; no quote kept in the fixture
    }


def test_refusal_and_security_event_counts_never_carry_details():
    f = facts()
    assert f["refusals"] == {
        "student1-g1": {"auth": 2, "route": 3},
        "student2-g1": {"message_size": 1},
    }
    assert f["security_events"] == {
        "student1-g1": {"agent.paused": 1, "security.refused": 2}
    }
    digest, text = build_digest(state())
    assert (
        "SECRET DETAIL" not in text and "SECRET DETAIL" not in digest.model_dump_json()
    )


HIDDEN = [
    event(
        20,
        "scorer.failed",
        "H-000001",
        summary="hidden run H-000001 crashed",
        run="H-000001",
    ),
    event(21, "planted.failed", "L-000001", summary="planted run answered wrong"),
    event(22, "budget.lab_checks", "P-001", summary="lab checks used up"),
    event(23, "evaluation.cases_exhausted", "P-001"),
    event(
        24,
        "security.refused",
        "student1-g1",
        agent="student1-g1",
        rule="auth",
        hidden=True,
    ),  # a candidate's hidden evaluation
    event(
        25,
        "agent.paused",
        "student1-g1",
        agent="student1-g1",
        cause="x",
        run="L-000009",
    ),
    trial_event(26, "H-000002", "failed"),
    trial_event(27, "L-000003", "finished"),
    trial_event(
        28, "T-000001", "failed", hidden_note="see H-000004"
    ),  # a visible trial's event that names a hidden run
    # Review WP10: an id after a line break or an underscore escaped the old \b rule.
    event(
        29,
        "security.refused",
        "student1-g1",
        summary="log:\nH-000005",
        agent="student1-g1",
        rule="auth",
    ),
    event(
        30,
        "agent.paused",
        "student1-g1",
        summary="for run_L-000006",
        agent="student1-g1",
        cause="x",
    ),
]


def test_the_digest_never_includes_a_hidden_event_or_a_fact_drawn_from_one():
    clean, clean_text = build_digest(state())
    dirty, dirty_text = build_digest(state(events=[*state().events, *HIDDEN]))
    assert dirty == clean and dirty_text == clean_text  # hidden events change nothing
    blob = dirty.model_dump_json() + dirty_text
    for needle in (
        "H-0000",
        "L-0000",
        "lab_checks",
        "planted",
        "cases_exhausted",
        "scorer.failed",
        "H-000004",
    ):
        assert needle not in blob


def test_hidden_events_do_not_change_a_visible_trials_state():
    # T-000001's last event is hidden-by-content (it names H-000004), so it is ignored and its
    # earlier state, finished, stands; the digest does not count a failure it must not show.
    f = build_digest(state(events=[*state().events, HIDDEN[-1]]))[0].facts
    assert (
        f["students"]["student1-g1"]["trials_finished"] == 1
        and f["students"]["student1-g1"]["trials_failed"] == 1
    )


def test_hidden_runs_in_the_run_list_are_not_counted_as_a_students_trials():
    hidden = RunRecord(
        **{**RUN, "kind": "full_eval", "trial": "H-000001", "student": None}
    )
    planted = RunRecord(
        **{**RUN, "kind": "planted", "trial": "L-000001", "student": None}
    )
    base = build_digest(state())[0]
    assert (
        build_digest(
            state(
                runs=[*state().runs, hidden, planted],
                charges={**state().charges, "H-000001": 9.0},
            )
        )[0]
        == base
    )


def test_the_period_is_half_open():
    edge = [
        trial_event(40, "T-000007", "finished", at=SINCE),
        trial_event(41, "T-000008", "finished", at=UNTIL),
    ]
    runs = [
        *state().runs,
        run("T-000007", "student1-g1"),
        run("T-000008", "student1-g1"),
    ]
    f = facts(events=[*state().events, *edge], runs=runs)
    assert (
        f["students"]["student1-g1"]["trials_finished"] == 2
    )  # T-000001 and the one at `since`, not the one at `until`


def test_it_is_a_pure_function():
    s = state()
    before = copy.deepcopy(s)
    first = build_digest(s)
    assert (
        build_digest(s) == first and s == before
    )  # same state, same digest, nothing mutated
    assert (
        build_digest(replace(s, events=list(reversed(s.events))))[0].facts["students"]
        != {}
    )


def test_the_record_is_a_digest_of_the_date_and_the_body_states_the_facts():
    digest, text = build_digest(state())
    assert (
        digest.id == "D-2026-12-14"
        and digest.kind == "digest"
        and digest.originator == "lab_manager"
    )
    assert (
        digest.period.start == SINCE
        and digest.period.end == UNTIL
        and digest.memo is None
    )
    for line in (
        "student1-g1: 1 finished, 1 failed, 1 pending; 1.875 node-hours charged; A-001 (agreed), A-003 (agreed).",
        "P-001: pool used 3.875, left 6.125 node-hours; 1 candidate nominated; verdicts released: C-1 accepted (score 0.25).",
        "Approval requests: AR-0001.",
        "Questions: Q-0001.",
        "Reports awaiting mark: RP-001.",
        "Refusals, student1-g1: auth 2, route 3.",
    ):
        assert line in text
    assert text.endswith("\n") and text.startswith("# Digest D-2026-12-14")
    explained = text.split("## Refusals and security events (counts only)")[1]
    assert "`invalid` is a wrong call, or one made too early or too late" in explained
    assert (
        "`review_pending` and `audit_pending` count at most once an hour" in explained
    )


def test_the_body_holds_no_agent_written_text():
    _, text = build_digest(state())
    assert "<script>" not in text and "why?" not in text


def test_an_empty_state_gives_a_valid_empty_digest():
    digest, text = build_digest(
        state(
            events=[],
            decisions=[],
            records=[],
            approval_requests=[],
            runs=[],
            charges={},
            pools={},
            candidates=[],
            refusals={},
        )
    )
    assert digest.facts["students"] == {} and "none" in text


def test_the_digest_is_written_and_read_back_as_a_notebook_record(tmp_path):
    root = tmp_path / "nb"
    recover_notebook(root)
    digest, text = build_digest(state())
    path = write_record(root, digest, text)
    back, body = read_record(root, str(path.relative_to(root)))
    assert (
        back == digest
        and body == text
        and json.loads(back.model_dump_json())["facts"] == digest.facts
    )


# D-222: the "checks" group lists the period's catches by id, from phase 2.
LEAK = "PLANTED-LEAK-7c1e"  # agent-written text that must never reach the digest
FINDING = {"severity": "blocker", "location": LEAK, "description": LEAK, "test": LEAK}
CELL = {"cell": LEAK, "reported": "1", "recomputed": "2", "match": False}
COMPARE = {"result": ["T-000001"], "compared_with": ["T-000002"], "equal": False}


def checks(**over):
    """The ``checks`` group of a phase 2 digest that holds the planted catches."""
    planted = [
        rec("review", "RV-001", findings=[FINDING, FINDING]),  # listed: 2 findings
        rec("review", "RV-002", verdict="not_finished", originator="lab_manager"),  # listed
        rec("review", "RV-003", verdict="pass"),  # not listed: it passed
        rec("review", "RV-004", created_at=BEFORE, findings=[FINDING]),  # before the period
        rec("review", "RV-005", created_at=UNTIL, findings=[FINDING]),  # at the end: out
        rec("review", "RV-006", findings=[FINDING]),  # listed: 1 finding, said in the singular
        rec("audit", "AU-001", rederived=[CELL, {**CELL, "match": True}, CELL], compute_compared=[COMPARE, {**COMPARE, "equal": True}], method_vs_code=LEAK),
        rec("audit", "AU-002", verdict="concerns", target="C-P-001-01"),  # listed, nothing counted
        rec("audit", "AU-003", verdict="pass", rederived=[CELL]),  # not listed: it passed
        rec("audit", "AU-004", created_at=BEFORE),  # before the period
        rec("report", "RP-010", checks="failed", check_findings=[{"check": "not_varied", "key": "lr", "detail": LEAK}, {"check": "no_effect", "key": LEAK.replace("-", "_"), "detail": LEAK}, {"check": "not_varied", "key": "wd", "detail": LEAK}]),
        rec("report", "RP-011", checks="passed"),  # not listed
        rec("report", "RP-012", checks="placeholder"),  # no check ran: not listed
        rec("report", "RP-013", created_at=BEFORE, checks="failed"),  # before the period
    ]  # fmt: skip
    cites = [
        event(50, "citation.flagged", COMMIT, agent=["student1-g1", "postdoc"], keys=[LEAK]),
        event(51, "citation.flagged", COMMIT, agent=["student1-g1", "postdoc"]),
        event(52, "citation.flagged", COMMIT, agent=["postdoc"]),
        event(53, "citation.flagged", COMMIT, at=BEFORE, agent=["student2-g1", "postdoc"]),
        event(54, "citation.flagged", COMMIT, at=UNTIL, agent=["student2-g1", "postdoc"]),
        event(55, "citation.flagged", COMMIT, agent=["student2-g1", "postdoc"], hidden=True),  # a hidden event
        event(56, "citation.flagged", COMMIT, summary="cites H-000001", agent=["student2-g1", "postdoc"]),  # names a hidden run
    ]  # fmt: skip
    base = state()
    return state(
        phase=2,
        records=[*base.records, *planted],
        events=[*base.events, *cites],
        **over,
    )


def test_the_checks_group_lists_each_catch_in_the_period_by_id():
    f = build_digest(checks())[0].facts["checks"]
    assert f["reviews"] == {
        "RV-001": {"verdict": "fail", "findings": 2},
        "RV-002": {"verdict": "not_finished", "findings": 0},
        "RV-006": {"verdict": "fail", "findings": 1},
    }
    assert f["audits"] == {
        "AU-001": {"target": "RP-001", "verdict": "fail", "cells_not_matching": 2, "comparisons_unequal": 1},
        "AU-002": {"target": "C-P-001-01", "verdict": "concerns", "cells_not_matching": 0, "comparisons_unequal": 0},
    }  # fmt: skip
    assert f["reports"] == {"RP-010": ["no_effect", "not_varied"]}
    assert f["citations_flagged"] == {"postdoc": 1, "student1-g1": 2}


def test_the_checks_text_names_the_catches():
    _, text = build_digest(checks())
    for line in (
        "## Checks that caught something",
        "Reviews failed or not finished: RV-001 (fail, 2 findings), RV-002 (not_finished, 0 findings), RV-006 (fail, 1 finding).",
        "AU-001 of RP-001 (fail; 2 cells not matching, 1 comparison with unequal compute)",
        "Reports that failed the config check: RP-010 (no_effect, not_varied).",
        "Citations flagged, by author: postdoc 1, student1-g1 2.",
    ):
        assert line in text


def test_a_quiet_phase_2_period_says_none_and_phase_1_has_no_group():
    quiet, text = build_digest(state(phase=2))
    assert quiet.facts["checks"] == {
        "reviews": {},
        "audits": {},
        "reports": {},
        "citations_flagged": {},
    }
    assert text.count("none.") >= 4 and "Citations flagged, by author: none." in text
    one, one_text = build_digest(replace(checks(), phase=1))
    assert "checks" not in one.facts and "Checks that caught" not in one_text


def test_the_checks_group_holds_no_agent_written_text_and_no_hidden_event():
    digest, text = build_digest(checks())
    blob = digest.model_dump_json() + text
    assert (
        LEAK not in blob
        and LEAK.replace("-", "_") not in blob
        and "H-000001" not in blob
    )
    plain = replace(
        checks(), events=[e for e in checks().events if e.seq < 55]
    )  # the two hidden events removed
    assert build_digest(plain)[0] == digest  # they changed nothing


def test_a_pre_d196_citation_event_with_a_string_agent_counts_its_author_not_a_letter():
    # Before D-196 (commit 197c451, 25 Dec) Library.flag_citations emitted one event per reader with ``data.agent`` a string;
    # journals of labs run at Phase 2 between 22 and 25 Dec hold such events.
    s = state(phase=2)
    s = replace(
        s,
        events=[*s.events, event(60, "citation.flagged", COMMIT, agent="student1-g1")],
    )
    assert build_digest(s)[0].facts["checks"]["citations_flagged"] == {"student1-g1": 1}


def test_a_voided_review_is_not_listed_as_a_catch():
    # ``void-review`` (D-180): the owner's word that the review failed through a fault of the lab; it counts for nothing.
    s = state(phase=2)
    voided = rec(
        "review",
        "RV-001",
        voided={"by": "owner", "reason": "lab fault", "at": "2026-12-13T13:00:00Z"},
    )
    s = replace(s, records=[*s.records, voided])
    assert "RV-001" not in build_digest(s)[0].facts["checks"]["reviews"]


def test_a_poll_of_a_pending_review_counts_once_an_hour_and_every_other_refusal_counts_each_time():
    """D-260, low finding: a student that polls a review that has not come showed a count that looked like an attack."""
    from autoresearch.digest import refusal_counts

    def line(at, rule, agent="student1-g1"):
        return {"at": at, "agent": agent, "refused_rule": rule}

    log = [
        line(f"2026-12-29T10:{m:02d}:00Z", "review_pending") for m in range(0, 50, 5)
    ]  # ten polls in one hour
    log += [
        line("2026-12-29T11:05:00Z", "review_pending"),
        line("2026-12-29T11:06:00Z", "review_pending"),
    ]  # the next hour
    log += [
        line("2026-12-29T10:01:00Z", "review_pending", "student2-g1"),
        line("2026-12-29T10:02:00Z", "audit_pending"),
    ]  # another agent, another rule
    log += [line("2026-12-29T10:01:00Z", "invalid")] * 3 + [
        line("2026-12-29T10:01:00Z", None),
        line("2026-12-30T00:00:00Z", "invalid"),
    ]  # raw; no rule; outside
    assert refusal_counts(log, "2026-12-29T00:00:00Z", "2026-12-30T00:00:00Z") == {
        ("student1-g1", "review_pending"): 2, ("student2-g1", "review_pending"): 1,
        ("student1-g1", "audit_pending"): 1, ("student1-g1", "invalid"): 3,
    }  # fmt: skip
