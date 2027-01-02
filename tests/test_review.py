"""Code review (package C, interface spec Sec. 5.5.3): the triggers, coverage, counting and the Stop rule.

The rig is package K's (``test_checkers.make_rig``): real git repositories (the lab's clone and the mirror), the real ``Sessions`` over
the fake tmux and podman-hpc, and the real tool handler. A reviewer is played through its own tools (``submit_checker_trial``,
``submit_review``); a ``review_test`` run is ended by hand as the lab would. No Claude and no Slurm job runs.
"""

from __future__ import annotations

import itertools
import json
from types import SimpleNamespace

import pytest
from autoresearch import checkers as checkers_module
from autoresearch.durable import read_jsonl
from autoresearch.lab_tools import Refusal
from autoresearch.records import (
    Approach,
    Candidate,
    Report,
    Review,
    RunResult,
    append_decision,
    approach_ends,
    list_records,
    read_decisions,
    write_record,
    write_state_json,
)
from autoresearch.submission import SETTLED, SETTLED_FROM_2, CancelTrial, SubmitTrial
from autoresearch.trial import utc_now

from helpers import make_agent, write_case_set
from test_checkers import (  # noqa: F401  (``make_rig`` is a fixture)
    audited,
    finish_test_run,
    git,
    make_rig,
    pending,
    play_review,
    review_fields,
)

REPORT = {"problem": "P-001", "approach": "A-001", "stage": "screen", "proposed_verdict": "good", "claim": "c", "summary": "s", "trial_ids": [], "body": "b"}  # fmt: skip


@pytest.fixture
def rv(make_rig, monkeypatch, request):  # noqa: F811
    """A phase 2 rig with helpers: ``commit`` (a commit on A-001's published branch), ``scored`` (a scored agent trial at a commit), ``pending``
    (the reviewers that have not submitted) and ``review`` (play the one pending reviewer to a verdict). Review times count up by 5 s."""
    rig = make_rig(
        phase=getattr(request, "param", 2)
    )  # ``indirect`` parametrization picks another phase
    ticks = itertools.count(1_800_000_000, 5)
    monkeypatch.setattr(checkers_module, "utc_now", lambda: utc_now(next(ticks)))
    rig.student, rig.mirror = rig.p.agent, rig.p.root / "mirror.git"
    rig.sub.posted["A-001"] = 10**9  # no summary is owed: these tests are about review
    append_decision(rig.sub.decisions, kind="mark", by="postdoc", target="RP-001", value="returned_by_postdoc", reason="redo", record_sha256="b" * 64)  # the rig's report no longer holds the student or a new report  # fmt: skip

    def commit(name, text=None):
        (rig.project / name).write_text(f"{name}\n" if text is None else text)
        git(rig.project, "add", "-A"), git(rig.project, "commit", "-qm", name)
        sha = git(rig.project, "rev-parse", "HEAD")
        git(rig.project, "push", "-qf", rig.mirror, f"{sha}:refs/heads/idea/1")
        return sha

    def submit(approach="A-001", seeds=(0,), early=False, **fields):
        """``submit_trial`` as the student; the lab's early review and hold (``Checkers.hold``) apply only with ``early``: most of these tests are about the other triggers."""
        checkers, rig.sub.checkers = (
            rig.sub.checkers,
            rig.sub.checkers if early else None,
        )
        try:
            return rig.sub.submit_trial(rig.student, SubmitTrial(template="poisson", seeds=list(seeds), approach=approach, **fields))  # fmt: skip
        finally:
            rig.sub.checkers = checkers

    def trial(sha, state="scored", early=False, **fields):
        rig.sub.fetch = lambda agent, approach, bundle: sha
        made = submit(early=early, **fields)["trials"][0]["id"]
        result = RunResult(server="visible", started_at="2026-12-22T10:00:00Z", finished_at="2026-12-22T10:00:00Z", exit_code=0)  # fmt: skip
        rig.sub.results[made] = result
        write_state_json(
            rig.sub.state_dir / "runs" / made / "result.json", result, overwrite=True
        )  # what a replay of the journal reads
        path = ["pending", "approved", "queued", "running", "finished", "scored"]
        for step in path[path.index(rig.sub.state(made)) + 1 : path.index(state) + 1]:
            rig.sub.move([made], step)
        return made

    rig.submit = submit
    rig.commit, rig.scored, rig.pending, rig.review = (
        commit,
        trial,
        lambda: pending(rig),
        lambda *args, **fields: play_review(rig, *args, **fields),
    )

    def nominate(
        sha,
    ):  # a nomination needs a trial of the approach at the commit: made if there is none
        if not any(
            r.commit == sha and r.kind == "agent" for r in rig.sub.runs.values()
        ):
            trial(sha)
        return rig.call(rig.student, "nominate_candidate", approach="A-001", commit=sha)

    rig.nominate = nominate
    rig.states = lambda: {
        t: rig.sub.state(t) for t in rig.sub.runs if rig.sub.runs[t].kind == "agent"
    }
    rig.assignment = lambda agent_id: rig.checkers.assignment(agent_id)
    yield rig
    rig.checkers.pool.shutdown(wait=True)


def reviews(rig):
    return {r.id: r for r in list_records(rig.p.notebook, Review)}


# ------------------------------------------------------------------------------------ triggers


def test_a_nomination_of_unreviewed_code_is_refused_and_starts_one_review_not_one_per_retry(
    rv,
):
    sha = rv.head
    rv.scored(sha)
    first = rv.nominate(sha)
    assert first["code"] == "review_pending" and "RV-001" in first["reason"], first
    assert rv.pending() == ["reviewer-RV-001"]
    a = rv.assignment("reviewer-RV-001")
    assert (a.target, a.kind, a.detail["requested_by"], a.detail["approach"], a.detail["author"]) == (f"{rv.base}..{rv.head}", "nomination", "lab_manager", "A-001", "student1-g1")  # fmt: skip
    again = rv.nominate(
        sha
    )  # a retry names the review that is under way and starts nothing
    assert (
        again["code"] == "review_pending"
        and "RV-001" in again["reason"]
        and "not been submitted" in again["reason"]
    )
    assert rv.pending() == ["reviewer-RV-001"]
    assert not list(rv.p.tools.candidate_dir.glob("*/*.json")) and not [t for t in rv.sub.runs if t.startswith("H-")]  # nothing reserved or launched  # fmt: skip
    assert not rv.sub.reservations


def test_a_passed_review_moves_the_trials_it_covers_to_reviewed_and_counted_and_leaves_the_others(
    rv,
):
    covered, outside, at_base = (
        rv.scored(rv.head),
        rv.scored(rv.commit("later")),
        rv.scored(rv.base),
    )
    rv.checkers.step()
    assert (
        rv.sub.state(covered) == "scored" and rv.sub.state(outside) == "scored"
    )  # exploratory until a review covers it
    assert (
        rv.sub.state(at_base) == "counted"
    )  # the problem's own baseline code needs no review
    rv.nominate(rv.head)
    assert rv.review("pass") == "RV-001"
    assert rv.sub.state(covered) == "counted" and rv.sub.state(outside) == "scored"
    moves = [e["data"] for e in rv.events("trial.state") if e["subject"] == covered]
    assert [(m["state"], m.get("review")) for m in moves][-2:] == [
        ("reviewed", "RV-001"),
        ("counted", "RV-001"),
    ]
    rv.checkers.step()
    assert rv.sub.state(outside) == "scored"


def test_a_nomination_of_a_covered_commit_launches_the_hidden_evaluation(rv):
    write_case_set(rv.p)
    sha = rv.head
    rv.scored(sha)
    assert rv.nominate(sha)["code"] == "review_pending"
    rv.review("pass")
    got = rv.nominate(sha)
    assert got["ok"] and got["status"] == "under_evaluation", got
    candidate = Candidate.model_validate_json(
        next(rv.p.tools.candidate_dir.glob("*/*.json")).read_bytes()
    )
    assert candidate.review == "passed" and candidate.commit == sha
    assert rv.pending() == []  # the covered commit started no second review


def test_a_report_starts_the_whole_change_review_and_is_not_refused(rv):
    rv.commit("second")
    made = rv.call(rv.student, "submit_report", **REPORT)
    assert made["ok"], made
    (report,) = [
        r for r in list_records(rv.p.notebook, Report) if r.id == made["report"]
    ]
    assert report.review == "RV-001"
    a = rv.assignment("reviewer-RV-001")
    assert a.target == f"{rv.base}..{git(rv.mirror, 'rev-parse', 'refs/heads/idea/1')}" and a.kind == "report" and a.detail["requested_by"] == "lab_manager"  # fmt: skip
    rv.review("pass")
    later = rv.call(rv.student, "submit_report", **{**REPORT, "stage": "full"})
    assert (
        later["ok"] and rv.pending() == []
    )  # the head is covered: the report names the covering review, none is started
    assert (
        next(
            r for r in list_records(rv.p.notebook, Report) if r.id == later["report"]
        ).review
        == "RV-001"
    )


def test_a_second_report_while_the_review_is_pending_starts_nothing(rv):
    rv.call(rv.student, "submit_report", **REPORT)
    rv.call(rv.student, "submit_report", **{**REPORT, "stage": "full"})
    assert rv.pending() == ["reviewer-RV-001"]


def test_a_report_on_failed_code_is_written_and_its_review_is_the_failed_one(rv):
    rv.call(rv.student, "submit_report", **REPORT)
    rv.review("fail")
    later = rv.call(rv.student, "submit_report", **{**REPORT, "stage": "full"})
    assert later["ok"] and rv.pending() == []
    assert (
        next(
            r for r in list_records(rv.p.notebook, Report) if r.id == later["report"]
        ).review
        == "RV-001"
    )


def test_record_verdict_needs_every_trial_commit_covered_and_returning_is_never_refused(
    rv,
):
    postdoc = make_agent("postdoc", "postdoc")
    t_in, t_out = rv.scored(rv.head), rv.scored(rv.commit("later"))
    made = rv.call(
        rv.student, "submit_report", **{**REPORT, "trial_ids": [t_in, t_out]}
    )
    audited(rv, made["report"])  # the audit is not owed: these tests are about review
    accept = {"report": made["report"], "accept": True, "verdict": "good"}
    refused = rv.call(postdoc, "record_verdict", **accept)
    assert refused["code"] == "review_pending", refused
    rv.review(
        "pass"
    )  # the report's review passes the tip; the earlier commit was never seen as a whole, so it is not covered
    assert rv.call(postdoc, "record_verdict", **accept)["code"] == "unreviewed"
    assert rv.call(rv.student, "request_review", commit_range=f"{rv.base}..{rv.head}", purpose="p")["status"] == "started"  # fmt: skip
    rv.review("pass")
    assert rv.call(postdoc, "record_verdict", **accept)["ok"]
    other = rv.call(
        rv.student,
        "submit_report",
        **{**REPORT, "stage": "full", "trial_ids": [rv.scored(rv.commit("again"))]},
    )
    assert other["ok"]
    assert rv.call(
        postdoc, "record_verdict", report=other["report"], accept=False, reason="no"
    )["ok"]


def test_record_verdict_refuses_with_review_failed_while_a_trial_commit_is_in_a_failed_range(
    rv,
):
    postdoc = make_agent("postdoc", "postdoc")
    trial = rv.scored(rv.head)
    made = rv.call(rv.student, "submit_report", **{**REPORT, "trial_ids": [trial]})
    rv.review("fail")
    audited(rv, made["report"])
    refused = rv.call(
        postdoc, "record_verdict", report=made["report"], accept=True, verdict="good"
    )
    assert refused["code"] == "review_failed" and "RV-001" in refused["reason"], refused


def test_record_verdict_fails_closed_without_trials_or_checkers(rv):
    postdoc = make_agent("postdoc", "postdoc")
    made = rv.call(rv.student, "submit_report", **REPORT)  # names no trial
    audited(rv, made["report"])
    accept = {"report": made["report"], "accept": True, "verdict": "good"}
    refused = rv.call(postdoc, "record_verdict", **accept)
    assert refused["code"] == "unreviewed" and "no trial" in refused["reason"], refused
    rv.sub.checkers = None  # a lab without code review
    refused = rv.call(postdoc, "record_verdict", **accept)
    assert refused["code"] == "not_offered", refused
    other = rv.call(postdoc, "record_verdict", report=made["report"], accept=False, reason="no")  # fmt: skip
    assert other["ok"]  # returning is never refused


def close_report(rv, trials=(), stage="close"):
    """Cancel the rig's own trial (a closing report waits for every trial to end), submit a report of A-001 of ``stage`` naming ``trials`` (none by default) as the student, write its audit, and return the ``record_verdict`` arguments that accept it."""
    if rv.sub.state(rv.trial) != "cancelled":
        rv.sub.cancel_trial(rv.student, CancelTrial(trial=rv.trial))
    made = rv.call(rv.student, "submit_report", **{**REPORT, "stage": stage, "trial_ids": list(trials)})  # fmt: skip
    audited(rv, made["report"])
    return {"report": made["report"], "accept": True, "verdict": "bad"}


def test_a_closing_report_that_names_no_trial_and_no_candidate_is_accepted_and_the_professors_approval_ends_the_approach(rv):  # fmt: skip
    """D-286: the approach was given up before a trial ran, so the report claims no result and no code needs a review. Then the end of D-283: the Stop gate asks for the handoff note, and the student is replaced."""
    postdoc = make_agent("postdoc", "postdoc")
    accept = close_report(rv)
    assert rv.call(postdoc, "record_verdict", **accept)["ok"]
    assert "A-001" not in {a for a, _ in approach_ends(list_records(rv.p.notebook, Report), read_decisions(rv.sub.decisions.path))}  # fmt: skip  # the postdoc's mark ends nothing
    append_decision(rv.sub.decisions, kind="mark", by="professor", target=accept["report"], value="approved_by_professor", record_sha256="a" * 64)  # fmt: skip
    gate = rv.hook(rv.student, "stop")["reason"]  # the gate asks for the note
    assert "A-001" in gate
    note = {"approach": "A-001", "learned": ["l"], "next_ideas": ["n"], "traps_in_code": ["t"], "open_items": ["o"]}  # fmt: skip
    assert rv.call(rv.student, "write_handoff", **note)["ok"]
    assert rv.student.lab_id in rv.view.finished_students() and rv.hook(rv.student, "stop")["decision"] == "allow"  # fmt: skip
    assert "replaced" in rv.p.flow.close_replaced(rv.student.lab_id, "student1-g2")


def test_a_report_that_is_not_a_closing_report_and_names_no_trial_is_still_refused(rv):  # fmt: skip
    postdoc = make_agent("postdoc", "postdoc")
    for stage in ("screen", "full", "ablation"):
        refused = rv.call(postdoc, "record_verdict", **close_report(rv, stage=stage))
        assert refused["code"] == "unreviewed" and "no trial" in refused["reason"], (stage, refused)  # fmt: skip


def test_a_closing_report_that_names_nothing_after_a_trial_ran_is_refused(rv):  # fmt: skip
    """D-286: the exemption rests on the lab's records of the approach, not on the lists the student wrote in the report."""
    postdoc = make_agent("postdoc", "postdoc")
    trial = rv.scored(rv.head)
    accept = close_report(rv)  # a trial ran, and the report names none
    refused = rv.call(postdoc, "record_verdict", **accept)
    assert refused["code"] == "unreviewed" and f"A-001 has {trial}" in refused["reason"] and "must name a trial or candidate of the approach" in refused["reason"] and "has not ended" not in refused["reason"], refused  # fmt: skip


def test_a_closing_report_that_names_nothing_is_refused_while_the_approach_has_a_candidate(rv):  # fmt: skip
    postdoc = make_agent("postdoc", "postdoc")
    accept = close_report(
        rv
    )  # the rig's one trial was cancelled before it started: no trial ran
    write_state_json(rv.p.tools.candidate_dir / "P-001" / "C-P-001-01.json", Candidate(id="C-P-001-01", problem="P-001", number=1, nominated_at=utc_now(), level=0.05, commit="e" * 40, approach="A-001", trials=[], best_trials=[], review="passed", challenger_runs=[], best_runs=[]))  # fmt: skip
    refused = rv.call(postdoc, "record_verdict", **accept)
    assert refused["code"] == "unreviewed" and "C-P-001-01" in refused["reason"], refused  # fmt: skip


def test_a_closing_report_of_an_approach_that_ran_no_trial_is_accepted_only_with_the_verdict_bad(rv):  # fmt: skip
    postdoc = make_agent("postdoc", "postdoc")
    accept = close_report(rv)
    assert rv.sub.state(rv.trial) == "cancelled" and not rv.sub.results.get(rv.trial)  # the only trial never started  # fmt: skip
    refused = rv.call(postdoc, "record_verdict", **{**accept, "verdict": "good"})
    assert refused["code"] == "invalid" and "verdict bad" in refused["reason"], refused
    assert rv.call(postdoc, "record_verdict", **accept)["ok"]


@pytest.mark.parametrize(
    ("how", "ran"),
    [("cancelled_after_start", True), ("failed", True), ("rejected", False)],
)
def test_a_trial_counts_as_run_unless_it_was_rejected_or_cancelled_before_it_started(rv, how, ran):  # fmt: skip
    """D-286: the lab's records decide; a started trial counts whatever its result, a rejected one does not (the cancelled-unstarted case is the rig's own trial, in the test above)."""
    postdoc = make_agent("postdoc", "postdoc")
    if how == "rejected":
        trial = rv.scored(rv.head, state="pending")
        if rv.sub.state(trial) != "pending":
            rv.sub.move([trial], "pending")
        rv.sub.move([trial], "rejected")
    else:
        trial = rv.scored(rv.head, state="running")
        if how == "failed":
            rv.sub.move([trial], "failed", failure="nonzero_exit")
        else:
            rv.sub.cancel_trial(rv.student, CancelTrial(trial=trial))
    assert rv.sub.state(trial) == {"rejected": "rejected", "failed": "failed", "cancelled_after_start": "cancelled"}[how]  # fmt: skip
    refused = rv.call(postdoc, "record_verdict", **close_report(rv))
    if ran:
        assert refused["code"] == "unreviewed" and f"A-001 has {trial}" in refused["reason"], refused  # fmt: skip
    else:
        assert refused["ok"], refused


@pytest.mark.parametrize("ended_first", [False, True])
def test_a_trial_submitted_after_a_closing_report_is_named_in_the_refusal_with_what_the_student_must_do_first(rv, ended_first):  # fmt: skip
    """The closing report was sent with no trial in flight; a trial in flight now, even after an ended one, has not ended: if it runs the report must name it, and the report can be sent again only after it ended or was cancelled."""
    postdoc = make_agent("postdoc", "postdoc")
    ended = rv.scored(rv.head) if ended_first else None
    accept = close_report(rv)
    running = rv.scored(rv.head, state="running")
    reason = rv.call(postdoc, "record_verdict", **accept)["reason"]
    assert f"{running} has not ended: if it runs, the report must name a trial that ran" in reason and "after it ended or was cancelled" in reason, reason  # fmt: skip
    assert (f"A-001 has {ended}, so the report must name a trial or candidate of the approach" in reason) == ended_first, reason  # fmt: skip


def test_a_trial_with_no_state_yet_counts_as_run_and_the_postdoc_is_refused_not_given_an_error(rv):  # fmt: skip
    """A crash between ``create_run`` and the first ``move`` leaves a run record with no ``trial.state`` event: fail closed."""
    postdoc = make_agent("postdoc", "postdoc")
    accept = close_report(rv)
    trial = rv.scored(rv.head)
    del rv.sub.last[trial]
    refused = rv.call(postdoc, "record_verdict", **accept)
    assert refused["code"] == "unreviewed" and f"A-001 has {trial}" in refused["reason"] and "has not ended" not in refused["reason"], refused  # fmt: skip


@pytest.mark.parametrize("rv", [3], indirect=True)
def test_the_exempted_acceptance_takes_no_affects_others_and_no_verdict_but_bad_and_writes_nothing_before(rv):  # fmt: skip
    """D-286: a closing report of an approach that ran no trial claims no result to call good or to bring to a professor's meeting."""
    postdoc = make_agent("postdoc", "postdoc")
    rv.p.flow.meetings = SimpleNamespace(request_for_result=lambda *a: pytest.fail("a meeting was requested"))  # fmt: skip
    accept = close_report(rv)
    before = len(read_decisions(rv.sub.decisions.path))
    for fields in ({"affects_others": ["it changes what the others do"]}, {"verdict": "good"}, {"verdict": "refine"}):  # fmt: skip
        refused = rv.call(postdoc, "record_verdict", **{**accept, **fields})
        assert refused["code"] == "invalid" and "verdict bad and without affects_others" in refused["reason"], (fields, refused)  # fmt: skip
    assert len(read_decisions(rv.sub.decisions.path)) == before and not rv.events("report.accepted_by_postdoc")  # fmt: skip
    assert rv.call(postdoc, "record_verdict", **accept)["ok"]


def test_a_closing_report_that_names_a_trial_still_needs_the_review_of_its_commit(rv):  # fmt: skip
    postdoc = make_agent("postdoc", "postdoc")
    accept = close_report(rv, [rv.scored(rv.head)])
    assert rv.call(postdoc, "record_verdict", **accept)["code"] == "review_pending"
    rv.review("fail")
    assert rv.call(postdoc, "record_verdict", **accept)["code"] == "review_failed"


# ----------------------------------------------------------------------------- failed ranges


def test_a_nomination_in_a_failed_range_is_refused_and_starts_nothing(rv):
    sha = rv.head
    rv.scored(sha)
    rv.nominate(sha)
    rv.review("fail")
    refused = rv.nominate(sha)
    assert (
        refused["code"] == "review_failed"
        and "RV-001" in refused["reason"]
        and "request_review" in refused["reason"]
    )
    assert rv.pending() == []
    again = rv.scored(rv.head)
    rv.checkers.step()
    assert rv.sub.state(again) == "scored"  # a trial at a failed commit never counts


def test_a_passed_recheck_covers_only_the_commits_after_the_failed_head(rv):
    old = rv.scored(rv.head)
    rv.nominate(rv.head)
    rv.review("fail")  # RV-001 failed base..head
    fixed = rv.commit("fix")
    got = rv.call(
        rv.student,
        "request_review",
        commit_range=f"{rv.head}..{fixed}",
        purpose="the fix",
        recheck_of="RV-001",
    )
    assert got["ok"] and got["review"] == "RV-002" and got["status"] == "started", got
    new = rv.scored(fixed)
    assert rv.review("pass") == "RV-002"
    assert (rv.sub.state(new), rv.sub.state(old)) == (
        "counted",
        "scored",
    )  # the failed commits never count, even after a pass over what follows them
    assert rv.nominate(rv.head)["code"] == "review_failed"
    assert rv.assignment("reviewer-RV-002").detail["recheck_of"] == ["RV-001"]


def test_earlier_passed_coverage_is_never_taken_away_by_a_failed_review(rv):
    first = rv.scored(rv.head)
    rv.nominate(rv.head)
    rv.review("pass")  # RV-001 covers base..head
    second = rv.commit("second")
    late = rv.scored(second)
    rv.nominate(second)
    assert (
        rv.assignment("reviewer-RV-002").target == f"{rv.head}..{second}"
    )  # a nomination starts at the newest passed head
    rv.review("fail")
    assert rv.sub.state(first) == "counted" and rv.sub.state(late) == "scored"
    cov = rv.checkers.coverage(rv.sub.find(Approach, "A-001")[0])
    assert (
        rv.head in cov.covered and second in cov.failed and rv.head not in cov.failed
    )  # the failed range is only what RV-001 had not covered


def test_a_failed_whole_change_review_names_the_earlier_review_to_the_postdoc_and_uncounts_nothing(
    rv,
):
    first = rv.scored(rv.head)
    rv.nominate(rv.head)
    rv.review("pass")
    assert rv.sub.state(first) == "counted"
    second = rv.commit("second")
    rv.call(
        rv.student, "submit_report", **REPORT
    )  # the whole change: base..second, which holds what RV-001 passed
    assert rv.assignment("reviewer-RV-002").target == f"{rv.base}..{second}"
    rv.review("fail")
    (news,) = [
        e for e in rv.events("review.submitted") if e["data"].get("earlier_reviews")
    ]
    assert news["data"]["agent"] == "postdoc" and news["data"]["earlier_reviews"] == [
        "RV-001"
    ]
    assert (
        rv.sub.state(first) == "counted"
    )  # the postdoc, not the lab, decides whether to hold it
    approach = rv.sub.find(checkers_module.Approach, "A-001")[0]
    cov = rv.checkers.coverage(approach)
    assert second in cov.failed and rv.head not in cov.failed and rv.head in cov.covered


def test_a_review_the_lab_wrote_at_a_limit_has_no_failed_range(rv):
    sha = rv.head
    rv.scored(sha)
    rv.nominate(sha)
    agent_id = rv.pending()[0]
    rv.checkers.write_limit_record(agent_id, rv.assignment(agent_id))
    (review,) = reviews(rv).values()
    assert review.verdict == "not_finished" and review.originator == "lab_manager"
    got = rv.nominate(sha)  # not a failed range: a new review starts
    assert got["code"] == "review_pending" and "RV-002" in got["reason"], got
    assert rv.pending() == ["reviewer-RV-002"]


# ------------------------------------------------------------------------------ request_review


def test_request_review_starts_one_names_a_pending_one_and_names_a_covering_one(rv):
    args = {"commit_range": f"{rv.base}..{rv.head}", "purpose": "please"}
    got = rv.call(rv.student, "request_review", **args)
    assert got["ok"] and (got["review"], got["status"]) == ("RV-001", "started")
    a = rv.assignment("reviewer-RV-001")
    assert (a.kind, a.detail["requested_by"], a.detail["purpose"]) == (
        "request",
        "student1-g1",
        "please",
    )
    again = rv.call(rv.student, "request_review", **args)
    assert (again["review"], again["status"]) == (
        "RV-001",
        "pending",
    ) and rv.pending() == ["reviewer-RV-001"]
    rv.review("pass")
    done = rv.call(rv.student, "request_review", **args)
    assert (done["review"], done["status"]) == (
        "RV-001",
        "covered",
    ) and rv.pending() == []


def test_request_review_checks_the_range_the_base_and_the_author(rv):
    second = rv.commit("second")
    postdoc = make_agent("postdoc", "postdoc")
    peer = make_agent("student2-g1")
    refused = lambda who, **kw: rv.call(who, "request_review", purpose="p", **kw)  # noqa: E731
    assert (
        refused(rv.student, commit_range=f"{rv.head}..{second}")["code"] == "invalid"
    )  # not the baseline or a passed head
    assert (
        refused(rv.student, commit_range=f"{second}..{rv.head}")["code"] == "invalid"
    )  # base is not an ancestor
    assert (
        refused(rv.student, commit_range=f"{rv.base}..{'1' * 40}")["code"] == "invalid"
    )  # no such commit
    assert (
        refused(peer, commit_range=f"{rv.base}..{second}")["code"] == "not_found"
    )  # not the caller's approach
    assert refused(postdoc, commit_range=f"{rv.base}..{second}")[
        "ok"
    ]  # the postdoc may ask for anyone's
    assert rv.assignment("reviewer-RV-001").detail["author"] == "student1-g1"
    assert (
        refused(rv.student, commit_range=f"{rv.base}..{rv.head}", recheck_of="RV-009")[
            "code"
        ]
        == "not_found"
    )


def test_a_failed_review_has_one_recheck_and_only_a_failed_review_can_be_rechecked(rv):
    rv.nominate(rv.head)
    rv.review("fail")
    first, second = rv.commit("fix1"), None

    def recheck(base, head, of="RV-001"):
        return rv.call(
            rv.student,
            "request_review",
            commit_range=f"{base}..{head}",
            purpose="p",
            recheck_of=of,
        )

    assert (
        recheck(rv.base, first)["code"] == "invalid"
    )  # a recheck starts at the failed head
    assert recheck(rv.head, first)["ok"]
    second = rv.commit("fix2")
    again = recheck(rv.head, second)
    assert again["code"] == "review_pending" and "one recheck" in again["reason"], again
    rv.review("pass")
    assert (
        recheck(rv.head, second, "RV-002")["code"] == "invalid"
    )  # RV-002 passed: nothing to recheck


def test_a_commit_in_a_failed_range_cannot_be_reviewed_again_without_a_recheck(rv):
    rv.nominate(rv.head)
    rv.review("fail")
    got = rv.call(
        rv.student,
        "request_review",
        commit_range=f"{rv.base}..{rv.head}",
        purpose="again",
    )
    assert got["code"] == "review_failed" and rv.pending() == []


def test_only_the_head_of_a_passed_review_or_a_commit_with_its_tree_is_covered(rv):
    write_case_set(rv.p)
    first = rv.commit("same", "one\n")
    middle = rv.commit("same", "two\n")
    last = rv.commit("same", "one\n")  # the tree of ``first`` again
    rv.scored(last)
    assert rv.nominate(last)["code"] == "review_pending"
    rv.review("pass")
    cov = rv.checkers.coverage(rv.sub.find(Approach, "A-001")[0])
    assert last in cov.covered and first in cov.covered and middle not in cov.covered
    got = rv.nominate(last)
    assert got["ok"], got
    nominated = rv.nominate(middle)  # an intermediate state no reviewer saw as a whole
    assert nominated["code"] == "review_pending" and rv.assignment("reviewer-RV-002").target == f"{first}..{middle}"  # fmt: skip  # the base is the covered commit that leaves the smallest range
    assert rv.sub.state(rv.scored(middle)) == "scored"  # it does not count either


def test_a_commit_on_top_of_a_failed_head_is_that_reviews_one_recheck(rv):
    rv.nominate(rv.head)
    rv.review("fail")  # RV-001
    fix = rv.commit("fix")
    assert rv.nominate(fix)["code"] == "review_pending"
    assert rv.assignment("reviewer-RV-002").detail["recheck_of"] == ["RV-001"]
    assert (
        rv.assignment("reviewer-RV-002").target == f"{rv.head}..{fix}"
    )  # the range starts at the failed head
    rv.review("fail")
    again = rv.nominate(rv.commit("fix again"))
    assert again["code"] == "review_failed" and "RV-002" in again["reason"], (
        again
    )  # a failed recheck ends the chain
    assert rv.pending() == []  # no third reviewer


def test_a_range_holding_a_failed_head_whose_recheck_is_pending_is_refused_and_a_recheck_is_never_redirected(
    rv,
):
    rv.nominate(rv.head)
    rv.review("fail")  # RV-001
    first = rv.commit("fix")
    assert (
        rv.nominate(first)["code"] == "review_pending"
    )  # RV-002 started as the recheck, pending
    second = rv.commit("more")
    got = rv.nominate(second)
    assert (
        got["code"] == "review_pending"
        and "one recheck" in got["reason"]
        and "review.submitted" in got["reason"]
    ), got  # D-208: a wait
    assert rv.pending() == ["reviewer-RV-002"]
    rv.review("fail")  # RV-002 fails
    third = rv.commit("again")
    explicit = rv.call(
        rv.student,
        "request_review",
        commit_range=f"{rv.head}..{third}",
        purpose="p",
        recheck_of="RV-001",
    )  # the range also holds RV-002's failed head: the caller's recheck_of is neither kept alone nor replaced
    assert explicit["code"] == "review_failed" and "RV-002" in explicit["reason"], (
        explicit
    )
    assert rv.pending() == []


def test_the_tree_of_a_failed_head_is_not_a_fix(rv):
    rv.nominate(rv.head)
    rv.review("fail")
    git(rv.project, "commit", "-q", "--allow-empty", "-m", "nothing changed")
    same = git(rv.project, "rev-parse", "HEAD")
    git(rv.project, "push", "-q", rv.mirror, f"{same}:refs/heads/idea/1")
    got = rv.nominate(same)
    assert got["code"] == "review_failed" and "RV-001" in got["reason"], (
        got
    )  # the same tree as a failed commit fails
    assert rv.pending() == []


def test_a_report_above_a_failed_head_with_its_recheck_used_names_the_failed_review(rv):
    rv.nominate(rv.head)
    rv.review("fail")
    rv.nominate(rv.commit("fix"))
    rv.review("fail")  # RV-002, the recheck, failed too
    rv.commit("more")
    made = rv.call(rv.student, "submit_report", **REPORT)
    assert made["ok"] and rv.pending() == []
    report = next(
        r for r in list_records(rv.p.notebook, Report) if r.id == made["report"]
    )
    assert report.review in (
        "RV-001",
        "RV-002",
    )  # the report is written and names a failed review, and no third review starts


def test_a_range_whose_base_is_not_a_proper_ancestor_of_its_head_starts_no_review(rv):
    ahead = rv.commit("ahead")
    approach = rv.sub.find(Approach, "A-001")[0]
    start = {"kind": "request", "requested_by": "x", "purpose": "p", "base": ahead}
    with pytest.raises(Refusal, match="nothing to review"):
        rv.checkers.review_of(approach, [rv.head], start)
    assert rv.pending() == []
    rv.checkers.assign(  # a review of an empty range, as a damaged record could hold
        "reviewer", target=f"{rv.base}..{rv.base}", kind="request", inputs=[], problem="P-001",
        detail={"author": rv.student.lab_id, "approach": "A-001", "purpose": "p", "requested_by": "x", "recheck_of": None},
    )  # fmt: skip
    cov = rv.checkers.coverage(approach)
    assert cov.pending[rv.base] == rv.pending()[0].removeprefix(
        "reviewer-"
    )  # named by its head, though its range is empty


def test_a_failed_recheck_tells_the_postdoc_and_a_fault_under_a_passed_head_does_too(
    rv,
):
    def news():
        return [
            e
            for e in read_jsonl(rv.sub.events.path)
            if e["event"] == "review.submitted"
            and e["data"].get("agent") == "postdoc"
            and {"earlier_reviews", "recheck_of"}
            & e["data"].keys()  # not the plain news that a review was submitted
        ]

    first, second = rv.commit("one"), rv.commit("two")
    rv.nominate(second)  # RV-001: base..second
    rv.nominate(first)  # RV-002: base..first (pending reviews cover only what they can)
    assert [
        rv.assignment(f"reviewer-RV-00{n}").target.split("..")[1] for n in (1, 2)
    ] == [second, first]
    rv.review("pass", "reviewer-RV-001")
    assert news() == []
    rv.review(
        "fail", "reviewer-RV-002"
    )  # the fault is in a commit under the passed head
    (found,) = news()
    assert found["data"]["earlier_reviews"] == ["RV-001"]
    fix = rv.commit("fix")
    rv.nominate(fix)
    rv.review("fail")  # RV-003, the recheck, failed
    assert any(e["data"].get("recheck_of") == ["RV-002"] for e in news()[1:]), news()  # the postdoc is told to return or abandon the approach  # fmt: skip


def test_a_trial_that_was_counted_once_is_not_counted_again_after_a_replay_of_the_journal(
    rv,
):
    trial = rv.scored(rv.head)
    rv.nominate(rv.head)
    rv.review("pass")
    assert trial in rv.sub.counted
    rv.sub.move([trial], "reviewed")
    replay = rv.p.reopen()
    replay.load()
    assert trial in replay.counted and replay.state(trial) == "reviewed"


def test_record_verdict_with_no_trials_is_decided_by_the_commits_of_the_cited_candidates(
    rv,
):
    write_case_set(rv.p)
    postdoc = make_agent("postdoc", "postdoc")
    rv.scored(rv.head)
    rv.nominate(rv.head)
    rv.review("pass")
    assert rv.nominate(rv.head)["ok"]
    path = next(rv.p.tools.candidate_dir.glob("*/*.json"))
    candidate = Candidate.model_validate_json(path.read_bytes())
    made = rv.call(rv.student, "submit_report", **{**REPORT, "candidates": [candidate.id]})  # fmt: skip
    assert made["ok"], made
    audited(rv, made["report"])
    accept = {"report": made["report"], "accept": True, "verdict": "good"}
    elsewhere = candidate.model_copy(
        update={"commit": rv.commit("unreviewed")}
    )  # the stored review field is not what counts
    path.write_text(elsewhere.model_dump_json())
    assert rv.call(postdoc, "record_verdict", **accept)["code"] == "unreviewed"
    path.unlink()  # a candidate the lab does not know
    assert rv.call(postdoc, "record_verdict", **accept)["code"] == "invalid"
    path.parent.mkdir(exist_ok=True)
    path.write_text(
        candidate.model_copy(update={"review": "placeholder"}).model_dump_json()
    )  # a phase 1 stamp on a covered commit
    assert rv.call(postdoc, "record_verdict", **accept)["ok"]


def second_approach(rv, commit):
    """Add approach A-002 of the same student and problem, whose branch ``idea/2`` holds ``commit``, with one trial at it."""
    first = rv.sub.find(Approach, "A-001")[0]
    write_record(rv.p.notebook, first.model_copy(update={"id": "A-002", "branch": "idea/2"}))  # fmt: skip
    git(rv.project, "push", "-q", rv.mirror, f"+{commit}:refs/heads/idea/2")
    rv.sub.fetch = lambda agent, approach, bundle: commit
    rv.submit("A-002", seeds=[1])
    return lambda: rv.call(rv.student, "nominate_candidate", approach="A-002", commit=commit)  # fmt: skip


def test_a_passed_head_that_failed_since_is_no_base_for_a_later_review(rv):
    c1 = rv.head
    rv.nominate(c1)  # RV-001 over base..c1, not written yet
    first = rv.sub.find(Approach, "A-001")[0]
    side = side_branch(rv, c1)  # a side branch of A-002 from c1
    second_approach(
        rv, side
    )()  # RV-002, A-002: base..side, requested while c1 is uncovered, so it holds c1
    rv.review("pass", "reviewer-RV-001")
    rv.review(
        "fail"
    )  # written last: the failure wins, c1 and side fail under every approach (D-135 (6))
    assert c1 not in rv.checkers.coverage(first).heads
    git(rv.project, "checkout", "-q", "--detach", c1)
    c3 = rv.commit("three")  # above c1, not above the failed head
    assert (
        rv.nominate(c3)["code"] == "review_failed"
    )  # a pass of base..c3 would hold the failed c1
    assert rv.pending() == []


def side_branch(rv, commit):
    """Commit ``side.py`` on top of ``commit`` (detached), leave the work tree there, and return the new commit; the caller goes back with ``checkout --detach``."""
    git(rv.project, "checkout", "-q", "--detach", commit)
    (rv.project / "side.py").write_text("side\n")
    git(rv.project, "add", "-A"), git(rv.project, "commit", "-qm", "side")
    return git(rv.project, "rev-parse", "HEAD")


def test_a_pass_whose_base_failed_before_it_was_submitted_covers_nothing(rv):
    c1 = rv.head
    rv.nominate(c1)  # RV-001: base..c1
    side = side_branch(rv, c1)
    assert (
        second_approach(rv, side)()["code"] == "review_pending"
    )  # RV-002, A-002: base..side, requested while c1 is uncovered, so it holds c1
    rv.review("pass", "reviewer-RV-001")
    git(rv.project, "checkout", "-q", "--detach", c1)
    c3 = rv.commit("three")
    rv.nominate(c3)  # RV-003: c1..c3, assigned while c1 is covered
    rv.review("fail", "reviewer-RV-002")  # c1 fails under every approach
    rv.review("pass", "reviewer-RV-003")  # its base c1 is no longer sound
    first = rv.sub.find(Approach, "A-001")[0]
    cov = rv.checkers.coverage(first)
    assert c1 not in cov.covered and c3 not in cov.covered and c3 not in cov.heads, cov.covered  # fmt: skip


def test_a_chain_of_incremental_passes_falls_together_when_the_first_base_fails(rv):
    c1 = rv.head
    c2, c3 = rv.commit("two"), rv.commit("three")
    rv.nominate(c1)  # RV-001
    side = side_branch(rv, c1)
    second_approach(
        rv, side
    )()  # RV-002: A-002 over base..side, requested while c1 is uncovered, so it holds c1
    rv.review("pass", "reviewer-RV-001")
    for n, commit in ((3, c2), (4, c3)):
        rv.nominate(
            commit
        )  # each review starts at the newest covered head, once the one before has passed
        rv.review("pass", f"reviewer-RV-00{n}")
    assert [rv.assignment(f"reviewer-RV-00{n}").target for n in (1, 3, 4)] == [f"{rv.base}..{c1}", f"{c1}..{c2}", f"{c2}..{c3}"]  # fmt: skip
    first = rv.sub.find(Approach, "A-001")[0]
    assert {c1, c2, c3} <= set(rv.checkers.coverage(first).covered)
    rv.review("fail", "reviewer-RV-002")
    cov = rv.checkers.coverage(first)
    assert not {c1, c2, c3} & set(cov.covered) and cov.heads == {}, cov.covered


def test_a_passed_recheck_is_only_as_sound_as_the_review_it_rechecks(rv):
    c1 = rv.head
    c2 = rv.commit("two")
    rv.nominate(c1)  # RV-001
    side = side_branch(rv, c1)
    second_approach(
        rv, side
    )()  # RV-002: A-002 over base..side, requested while c1 is uncovered, so it holds c1
    rv.review("pass", "reviewer-RV-001")
    rv.nominate(c2)
    rv.review("fail", "reviewer-RV-003")  # c1..c2
    git(rv.project, "checkout", "-q", "--detach", c2)
    c3 = rv.commit("three")
    rv.nominate(c3)
    assert rv.assignment("reviewer-RV-004").detail["recheck_of"] == ["RV-003"]
    rv.review("pass", "reviewer-RV-004")  # the recheck, c2..c3
    first = rv.sub.find(Approach, "A-001")[0]
    assert c3 in rv.checkers.coverage(first).covered
    rv.review("fail", "reviewer-RV-002")  # c1 fails under a sibling approach
    cov = rv.checkers.coverage(first)
    assert not {c1, c2, c3} & set(cov.covered) and cov.heads == {}, (
        cov.covered
    )  # RV-003's base is gone, so its recheck's is


def test_a_failure_of_one_approach_blocks_the_commits_above_its_head_in_every_approach(
    rv,
):
    c1 = rv.head
    c2 = rv.commit("two")
    nominate_two = second_approach(rv, c2)
    rv.nominate(c1)  # RV-001, A-001: base..c1
    assert (
        nominate_two()["code"] == "review_pending"
    )  # RV-002, A-002: base..c2, started before RV-001 fails
    rv.review("fail", "reviewer-RV-001")
    rv.review(
        "pass", "reviewer-RV-002"
    )  # a pass over code above the failed head of another approach covers nothing
    second = rv.sub.find(Approach, "A-002")[0]
    assert c2 not in rv.checkers.coverage(second).covered
    assert (
        nominate_two()["code"] == "review_pending"
    )  # A-002 gets one recheck of RV-001 (D-135 (6))
    assert rv.assignment("reviewer-RV-003").detail["recheck_of"] == ["RV-001"]
    assert rv.assignment("reviewer-RV-003").target == f"{c1}..{c2}"
    rv.review(
        "fail"
    )  # the recheck fails: no second one, and nothing above c1 can be covered
    got = nominate_two()
    assert got["code"] == "review_failed" and "RV-003" in got["reason"], (
        got
    )  # the failed recheck holds c2
    assert rv.pending() == []  # no review starts for a commit that nothing can cover


def test_a_sibling_approachs_recheck_of_a_failure_counts_in_its_own_approach_and_covers_what_it_judged(
    rv,
):
    c1 = rv.head
    c2 = rv.commit("two")
    nominate_two = second_approach(rv, c2)
    rv.nominate(c1)
    nominate_two()  # RV-002 over base..c2, requested before RV-001 fails
    rv.review("fail", "reviewer-RV-001")
    rv.review("pass", "reviewer-RV-002")
    assert (
        nominate_two()["code"] == "review_pending"
    )  # RV-003: A-002's recheck of RV-001, c1..c2
    rv.review("pass")
    first, second = (rv.sub.find(Approach, x)[0] for x in ("A-001", "A-002"))
    assert c2 in rv.checkers.coverage(second).covered and c1 not in rv.checkers.coverage(second).covered  # fmt: skip
    assert (
        rv.checkers.coverage(first).rechecks == {}
    )  # A-001 has had no recheck of RV-001
    assert rv.checkers.coverage(second).rechecks == {"RV-001": ("RV-003", "pass")}
    assert rv.nominate(c1)["code"] == "review_failed"  # c1 itself stays failed


def two_overlapping_failures(rv):
    """RV-001 over base..c0 and RV-002 over base..c1 (c1 above c0) are pending together; both fail. Return ``(c0, c1)``."""
    c0 = rv.head
    c1 = rv.commit("one")
    rv.nominate(c0)
    rv.nominate(c1)
    rv.review("fail", "reviewer-RV-001")
    rv.review("fail", "reviewer-RV-002")
    return c0, c1


def test_a_new_review_rechecks_every_unresolved_failure_below_its_commit(rv):  # S1
    c0, c1 = two_overlapping_failures(rv)
    c2 = rv.commit("two")
    assert rv.nominate(c2)["code"] == "review_pending"
    detail = rv.assignment("reviewer-RV-003")
    assert detail.detail["recheck_of"] == ["RV-001", "RV-002"] and detail.target == f"{c1}..{c2}"  # fmt: skip
    state = rv.call(rv.agent("reviewer-RV-003"), "lab_state")["assignment"]["review"]["recheck_of"]  # fmt: skip
    assert [e["review"] for e in state] == [
        "RV-001",
        "RV-002",
    ]  # the reviewer reads the findings of both
    assert rv.nominate(c2)["code"] == "review_pending" and rv.pending() == ["reviewer-RV-003"]  # fmt: skip
    rv.review("pass")
    cov = rv.checkers.coverage(rv.sub.find(Approach, "A-001")[0])
    assert c2 in cov.covered and not {c0, c1} & set(cov.covered) and cov.unresolved == {}, cov  # fmt: skip


def test_a_pass_that_rechecks_only_one_of_two_failures_below_it_covers_nothing(
    rv,
):  # S1, S2
    _, c1 = two_overlapping_failures(rv)
    c2 = rv.commit("two")
    rv.checkers.assign(  # a recheck of the second failure only, as a damaged or forged assignment could name
        "reviewer", target=f"{c1}..{c2}", kind="request", inputs=[], problem="P-001",
        detail={"author": rv.student.lab_id, "approach": "A-001", "purpose": "p", "requested_by": "lab_manager", "recheck_of": ["RV-002"]},
    )  # fmt: skip
    rv.review("pass")
    cov = rv.checkers.coverage(rv.sub.find(Approach, "A-001")[0])
    assert c2 not in cov.covered and rv.assignment("reviewer-RV-003").detail["recheck_of"] == ["RV-002"]  # fmt: skip


def same_tree_commit(rv, commit, parent):
    """A commit on ``parent`` with the tree of ``commit`` (not the same commit)."""
    return git(rv.project, "commit-tree", f"{commit}^{{tree}}", "-p", parent, "-m", "same tree, other commit")  # fmt: skip


def test_failed_content_in_a_range_is_found_by_its_tree_too(rv):  # S3
    c0 = rv.head
    y1 = same_tree_commit(rv, c0, rv.base)  # content that RV-001 is about to fail
    git(rv.project, "checkout", "-q", "--detach", y1)
    (rv.project / "y.py").write_text("y\n")
    git(rv.project, "add", "-A"), git(rv.project, "commit", "-qm", "y2")
    y2 = git(rv.project, "rev-parse", "HEAD")
    rv.nominate(c0)  # RV-001: base..c0
    assert (
        second_approach(rv, y2)()["code"] == "review_pending"
    )  # RV-002, A-002: base..y2, which holds y1, started before RV-001 fails
    rv.review("fail", "reviewer-RV-001")
    rv.review("pass", "reviewer-RV-002")
    second = rv.sub.find(Approach, "A-002")[0]
    assert (
        y2 not in rv.checkers.coverage(second).covered
    )  # its range holds the tree of a failed commit
    git(rv.project, "checkout", "-q", "--detach", y1)
    (rv.project / "z.py").write_text("z\n")
    git(rv.project, "add", "-A"), git(rv.project, "commit", "-qm", "y3")
    y3 = git(rv.project, "rev-parse", "HEAD")
    assert (
        second_approach(rv, y3)()["code"] == "review_failed"
    )  # no review starts for a range that holds failed content
    assert rv.pending() == []


def test_a_chain_of_passes_whose_first_base_fails_later_is_computed_without_an_error(
    rv,
):  # S4
    c1 = rv.head
    c2, c3 = rv.commit("two"), rv.commit("three")
    rv.nominate(c1)  # RV-001, A-001: base..c1
    assert (
        second_approach(rv, c1)()["code"] == "review_pending"
    )  # RV-002, A-002: the same c1
    rv.review("pass", "reviewer-RV-001")
    for n, commit in ((3, c2), (4, c3)):
        rv.nominate(commit)
        rv.review("pass", f"reviewer-RV-00{n}")  # c1..c2, then c2..c3
    rv.review(
        "fail", "reviewer-RV-002"
    )  # the second review of c1 fails: the first pass loses c1
    cov = rv.checkers.coverage(rv.sub.find(Approach, "A-001")[0])
    assert not {c1, c2, c3} & set(cov.covered), cov.covered


def test_failed_content_below_a_commit_but_outside_its_range_is_found_too(rv):  # S5
    x = rv.head
    c1 = rv.commit("one")
    y = side_branch(rv, x)
    second_approach(rv, y)()  # RV-001, A-002: base..y, which holds x
    rv.nominate(c1)  # RV-002, A-001: base..c1, which holds x
    rv.review("fail", "reviewer-RV-001")
    rv.review("fail", "reviewer-RV-002")
    git(rv.project, "checkout", "-q", "--detach", c1)
    c2 = rv.commit("two")
    assert (
        rv.nominate(c2)["code"] == "review_failed"
    )  # RV-001's failed x lies below c2, its failed head y does not
    assert rv.pending() == []
    rv.checkers.assign(  # a recheck of RV-002 alone, as a damaged or forged assignment could name
        "reviewer", target=f"{c1}..{c2}", kind="request", inputs=[], problem="P-001",
        detail={"author": rv.student.lab_id, "approach": "A-001", "purpose": "p", "requested_by": "lab_manager", "recheck_of": ["RV-002"]},
    )  # fmt: skip
    rv.review("pass")
    assert c2 not in rv.checkers.coverage(rv.sub.find(Approach, "A-001")[0]).covered


def test_a_stale_unsound_pass_does_not_count_as_having_judged_a_head_before_a_later_request(
    rv,
):  # S6
    c2 = rv.commit("two")
    stray = side_branch(rv, rv.base)  # not an ancestor of c2, not covered
    rv.checkers.assign(  # a pass whose base is not covered: unsound from the start, over the whole of base..c2
        "reviewer", target=f"{stray}..{c2}", kind="request", inputs=[], problem="P-001",
        detail={"author": rv.student.lab_id, "approach": "A-001", "purpose": "p", "requested_by": "lab_manager", "recheck_of": []},
    )  # fmt: skip
    rv.review("pass")  # RV-001, stale
    rv.scored(c2)  # a trial of A-001 at c2, for its nomination
    assert (
        second_approach(rv, c2)()["code"] == "review_pending"
    )  # RV-002, A-002: base..c2, requested after RV-001 was written
    assert (
        rv.nominate(c2)["code"] == "review_pending"
    )  # RV-003, A-001: base..c2, a sound pass written after the request
    rv.review("pass", "reviewer-RV-003")
    rv.review("fail", "reviewer-RV-002")  # the concurrent failure of the same head
    for x in ("A-001", "A-002"):
        assert c2 not in rv.checkers.coverage(rv.sub.find(Approach, x)[0]).covered, x


def test_ancestry_fails_closed_on_a_git_error_and_a_missing_commit_is_checked_explicitly(
    rv,
):
    assert rv.checkers.ancestor(rv.base, rv.head) and not rv.checkers.ancestor(
        rv.head, rv.base
    )
    missing = "0" * 40
    assert rv.checkers.has(rv.head) and not rv.checkers.has(missing)
    with pytest.raises(RuntimeError):
        rv.checkers.ancestor(
            missing, rv.head
        )  # git exits 128, not 1: no answer is not "no"
    rv.sub.root.joinpath("project", ".git", "HEAD").write_text(
        "garbage\n"
    )  # a broken repository
    with pytest.raises(RuntimeError):
        rv.checkers.ancestor(rv.base, rv.head)


def test_a_review_started_before_a_failure_covers_nothing_above_the_failed_head_unless_it_is_the_recheck(
    rv,
):
    first = rv.commit("one")
    second = rv.commit("two")
    rv.nominate(first)  # RV-001: base..first
    rv.nominate(second)  # RV-002: base..second, started before RV-001 failed
    rv.review("fail", "reviewer-RV-001")
    rv.review(
        "pass", "reviewer-RV-002"
    )  # passes after the failure, over code that descends from the failed head
    cov = rv.checkers.coverage(rv.sub.find(Approach, "A-001")[0])
    assert second not in cov.covered and first not in cov.covered
    assert (
        rv.nominate(second)["code"] == "review_pending"
    )  # the recheck starts at the failed head
    assert rv.assignment("reviewer-RV-003").detail["recheck_of"] == ["RV-001"]
    rv.review("pass")
    cov = rv.checkers.coverage(rv.sub.find(Approach, "A-001")[0])
    assert second in cov.covered and first not in cov.covered


def test_a_pass_with_no_journal_position_covers_nothing(rv):
    rv.nominate(rv.head)
    rv.review("pass")
    approach = rv.sub.find(Approach, "A-001")[0]
    assert rv.head in rv.checkers.coverage(approach).covered
    del rv.checkers.order["RV-001"]  # a crash between the record and its event
    cov = rv.checkers.coverage(approach)
    assert rv.head not in cov.covered and rv.head not in cov.heads


def test_a_failure_with_no_journal_position_counts_as_the_earliest(rv):
    rv.nominate(rv.head)  # RV-001: base..head
    rv.review("pass")
    rv.commit("second")
    rv.call(
        rv.student, "submit_report", **REPORT
    )  # RV-002: base..second, which holds head, requested after RV-001 passed
    rv.review("fail")
    approach = rv.sub.find(Approach, "A-001")[0]
    assert (
        rv.head in rv.checkers.coverage(approach).covered
    )  # judged before the request
    del rv.checkers.order[
        "RV-002"
    ]  # its event is missing: the failure is taken first, so nothing was covered at its request
    assert rv.head not in rv.checkers.coverage(approach).covered


# ------------------------------------------------------------------------- review_test commits


def reviewer_branch(rv):
    """Nominate the head, and give the pending reviewer a clone with the branch ``review/<RV id>`` at the head; the lab's fetch takes the clone's current tip. Returns ``(reviewer, clone)``."""
    rv.nominate(rv.head)
    agent_id = rv.pending()[0]
    branch = f"review/{agent_id.removeprefix('reviewer-')}"
    clone = rv.project.parent / "reviewer-clone"
    git(rv.project.parent, "clone", "-q", rv.project, clone)
    git(clone, "checkout", "-q", "-b", branch, rv.head)

    def fetch(agent, approach, bundle):  # the lab's fetch of the branch
        git(rv.project, "fetch", "-q", str(clone), f"refs/heads/{branch}")
        return git(clone, "rev-parse", "HEAD")

    rv.sub.fetch = fetch
    rv.sub.lab.project.test_paths[:] = ["tests/*.py"]
    return rv.agent(agent_id), clone


def tip_call(rv, reviewer, template="poisson", seeds=(0,)):
    return rv.call(reviewer, "submit_checker_trial", template=template, seeds=list(seeds), branch_tip=True)  # fmt: skip


def test_a_review_test_at_the_branch_tip_needs_a_test_only_descendant_of_the_head(rv):
    reviewer, clone = reviewer_branch(rv)
    (clone / "tests").mkdir(exist_ok=True)
    (clone / "tests" / "test_new.py").write_text("def test_new():\n    assert True\n")
    git(clone, "add", "-A"), git(clone, "commit", "-qm", "tests")
    got = tip_call(rv, reviewer)
    assert got["ok"], got
    run = rv.sub.runs[got["trials"][0]["id"]]
    assert (run.commit, run.kind) == (git(clone, "rev-parse", "HEAD"), "review_test")
    assert run.branch.startswith("review/")
    (clone / "feature.py").write_text(
        "changed\n"
    )  # now the tip also changes code under review
    git(clone, "add", "-A"), git(clone, "commit", "-qm", "code")
    bad = tip_call(rv, reviewer, seeds=(1,))
    assert bad["code"] == "invalid" and "feature.py" in bad["reason"], bad
    skeptic = rv.skeptic()
    assert (
        rv.call(rv.agent(skeptic), "submit_checker_trial", rerun=rv.trial, branch_tip=True)["code"]
        == "invalid"
    )  # fmt: skip


def test_a_source_file_renamed_into_the_test_folder_is_refused(rv):
    reviewer, clone = reviewer_branch(rv)
    (clone / "tests").mkdir(exist_ok=True)
    git(
        clone, "mv", "feature.py", "tests/feature.py"
    )  # git sees a rename: the old path must still be listed
    git(clone, "commit", "-qm", "move the code under review into the tests")
    bad = tip_call(rv, reviewer)
    assert bad["code"] == "invalid" and "feature.py" in bad["reason"], bad


def test_a_branch_tip_call_is_refused_before_any_clone_is_bundled(rv, monkeypatch):
    reviewer, _ = reviewer_branch(rv)
    bundled = []
    rv.sub.bundle = lambda *args: bundled.append(args)
    assert tip_call(rv, reviewer, template="no_such_template")["code"] == "invalid"
    assert tip_call(rv, reviewer, seeds=(0, 0))["code"] == "invalid"  # a seed twice
    with monkeypatch.context() as patch:
        patch.setattr(rv.sub, "agent_state", lambda agent_id: "paused")
        assert tip_call(rv, reviewer)["code"] == "paused"
    with monkeypatch.context() as patch:
        patch.setattr(rv.sub, "folder_over", lambda agent_id: "your folder is too big")
        assert tip_call(rv, reviewer)["code"] == "folder_over"
    assert bundled == []


def test_tests_run_is_counted_from_the_review_test_runs(rv):
    rv.nominate(rv.head)
    agent_id = rv.pending()[0]
    reviewer = rv.agent(agent_id)
    rv.call(reviewer, "submit_checker_trial", template="poisson", seeds=[0])
    finish_test_run(rv, agent_id, 1)
    rv.call(reviewer, "submit_checker_trial", template="poisson", seeds=[0])
    finish_test_run(rv, agent_id, 0)
    assert rv.call(
        reviewer,
        "submit_review",
        **review_fields(verdict="pass", findings=[], tests_added=[]),
    )["ok"]
    assert reviews(rv)["RV-001"].tests_run == {"passed": 1, "failed": 1}


# ------------------------------------------------------------------------------- Stop rule


def stop(rig, agent=None):
    return rig.hook(agent or rig.student, "stop")


def test_a_student_waiting_for_a_review_of_its_work_may_stop_and_is_woken_by_the_news(
    rv,
):
    # the rig's own first trial is in flight: end it, so that only the review can hold the student
    for t in [
        t for t in rv.sub.runs if rv.sub.state(t) in ("pending", "approved", "queued")
    ]:
        rv.sub.cancel_trial(rv.student, CancelTrial(trial=t))
    assert stop(rv)["decision"] == "block"
    rv.scored(rv.head)
    rv.nominate(rv.head)  # the lab starts a review of its commit
    assert rv.checkers.awaited_by("student1-g1") and stop(rv)["decision"] == "allow"
    assert not rv.checkers.awaited_by("student2-g1")
    rv.review("pass")
    assert not rv.checkers.awaited_by("student1-g1") and stop(rv)["decision"] == "block"
    news = [
        e for e in rv.events("review.submitted") if "student1-g1" in e["data"]["agent"]
    ]
    assert len(news) == 1  # review.submitted is addressed to the author, which wakes it
    assert len(rv.events("review.submitted")) == 1 and news[0]["data"]["agent"][-1] == "postdoc"  # one event for all its addressees (D-186)  # fmt: skip


# --------------------------------------------------------------------------- first settle


def test_a_batch_settles_once_at_phase_2_when_its_trials_go_scored_reviewed_counted(rv):
    approach = "A-001"
    rv.sub.posted[approach] = 0
    t = rv.scored(rv.head)
    owed = rv.sub.summary_due(approach)
    assert owed is not None  # the batch settled at ``scored``, with no review yet
    seq = rv.sub.settled[approach]
    rv.sub.posted[approach] = 10**9  # the summary is written
    rv.nominate(rv.head)
    rv.review("pass")
    assert (
        rv.sub.state(t) == "counted" and rv.sub.settled[approach] == seq
    )  # reviewed and counted settle nothing again
    rv.sub.move([t], "reviewed")  # a tag takes it back
    rv.sub.move([t], "counted")
    assert rv.sub.settled[approach] == seq
    replay = rv.p.reopen()
    replay.load()
    assert (
        replay.settled[approach] == seq
    )  # also after a cold start's replay of the journal


def test_at_phase_1_the_settled_states_and_the_placeholder_pass_are_as_built(make_rig):  # noqa: F811
    rig = make_rig(phase=1)
    assert SETTLED_FROM_2 > SETTLED and {"scored", "reviewed"} & SETTLED == set()
    rig.sub.posted["A-001"] = 0
    t = rig.trial
    for step in ("approved", "queued", "running", "finished", "scored"):
        if rig.sub.state(t) != step and step in (
            "queued",
            "running",
            "finished",
            "scored",
        ):
            rig.sub.move([t], step)
    rig.sub.results[t] = RunResult(server="visible", started_at="2026-12-22T10:00:00Z", finished_at="2026-12-22T10:00:00Z", exit_code=0)  # fmt: skip
    assert rig.sub.summary_due("A-001") is None  # scored settles nothing at phase 1
    rig.sub.score()
    assert rig.sub.state(t) == "counted" and rig.sub.last[t]["review"] == "placeholder"
    assert (
        rig.sub.summary_due("A-001") is not None
    )  # the placeholder pass settles it at ``counted``, once
    rig.checkers.step()  # the checkers' counting does nothing below phase 2
    assert rig.sub.state(t) == "counted"


def test_at_phase_2_the_placeholder_pass_is_off(rv):
    rv.scored(rv.head)
    rv.sub.score()
    assert set(rv.states().values()) <= {"scored", "pending", "approved"}
    assert json.dumps(rv.events("trial.state")).count("placeholder") == 0


def test_an_audit_of_the_students_report_also_lets_it_stop(rv):
    assert not rv.checkers.awaited_by("student1-g1")
    rv.skeptic()  # the skeptic's assignment names the author of the report (package D's trigger does the same)
    assert rv.checkers.awaited_by("student1-g1")


# ---------------------------------------------------------------------------------- phase 1


def test_at_phase_1_review_is_not_offered(make_rig):  # noqa: F811
    rig = make_rig(phase=1)
    assert "request_review" not in rig.list(rig.p.agent)
    assert "request_review" not in rig.list(make_agent("postdoc", "postdoc"))
