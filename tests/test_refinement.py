"""Package R: refinement of accepted candidates, ablation and the memo (phase 3; spec Sec. 5.3 gate 8a, Sec. 3.3 ``memo``; D-228).

The gate tests reuse the git lab of ``test_baseline`` (``make_git_lab``) at ``lab.phase: 3``; the tool tests use a phase 3 lab with
released candidates written as the lab writes them (a ``Candidate`` file and an ``acceptance`` decision).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from autoresearch.digest import write_digest
from autoresearch.lab_tools import Refusal
from autoresearch.records import (
    Approach,
    ApprovalRequest,
    Candidate,
    Digest,
    Memo,
    Problem,
    Request,
    Subject,
    append_decision,
    find_record,
    list_records,
    read_decisions,
    record_sha256,
    write_record,
    write_state_json,
)
from autoresearch.submission import SubmitTrial

from helpers import PROXY_AGENTS, SUBMISSION_LAB, make_agent, make_phase1, plant_run
from test_baseline import PHASE2, make_git_lab, refused, refused_code, trial_call
from test_board import APPROACH, OTHER, answers, intent

POSTDOC = PROXY_AGENTS["postdoc"]
PEER = make_agent("student2-g1")
NOW = "2026-12-14T10:00:00Z"
PHASE3 = {**PHASE2, "phase": 3}
CANDIDATE = "C-P-001-01"


def git_lab3(tmp_path, refinement=None, ablation=None, **target):
    """The git lab of ``test_baseline`` at phase 3, its approach ``A-001`` rewritten to refine ``CANDIDATE`` (or with ``target`` fields, e.g. ``ablates``)."""
    changes = {
        "lab": PHASE3,
        **({"refinement": refinement} if refinement else {}),
        **({"ablation": ablation} if ablation else {}),
    }
    lab = make_git_lab(tmp_path, lab_changes=changes)
    approach, body = lab.sub.find(Approach, "A-001")
    write_record(
        lab.notebook, approach.model_copy(update={"refines": CANDIDATE, **target}), body
    )
    return lab


# ---- gate 8a for a candidate's refinement and for an ablation -------------------------------------


def test_the_fourth_round_of_a_candidates_refinement_is_refused_at_three_rounds(
    tmp_path,
):
    lab = git_lab3(tmp_path)
    for number in (1, 2, 3):
        rounds = {
            lab.sub.runs[t["id"]].comparison.round
            for t in trial_call(lab, comparison=True)["trials"]
        }
        assert rounds == {number}
    before = set(lab.sub.runs)
    assert (
        refused_code(lab, comparison=True) == "budget_refinement"
        and refused_code(lab) == "budget_refinement"
    )
    assert set(lab.sub.runs) == before


def test_a_refinement_that_spent_its_share_of_the_pool_is_refused_and_the_reason_names_the_share(
    tmp_path,
):
    lab = git_lab3(tmp_path)
    trial_call(lab, comparison=True)
    spent = lab.sub.spent(kinds={"agent"}, approach="A-001")[0]
    pool = lab.sub.pool(lab.sub.find(Problem, "P-001")[0]).node_hours
    share = spent / pool / 2  # the first round used twice this share
    small = git_lab3(
        tmp_path / "small", refinement={"max_rounds": 3, "budget_share": share}
    )
    trial_call(small, comparison=True)
    with pytest.raises(Refusal) as caught:
        trial_call(small, comparison=True)
    assert (
        caught.value.code == "budget_refinement"
        and f"{share:g} share of the pool of P-001" in caught.value.reason
    )


def test_an_ablation_is_refused_past_its_rounds_and_the_pool_share_does_not_apply_to_it(
    tmp_path,
):
    lab = git_lab3(
        tmp_path,
        refinement={"max_rounds": 3, "budget_share": 1e-9},
        ablation={"max_rounds": 2},
        refines=None,
        ablates="A-002",
    )
    release(
        lab, CANDIDATE, "A-002", "accepted", commit=lab.commits.ok
    )  # the full approach the ablation compares against
    for number in (
        1,
        2,
    ):  # a refinement with this share would be refused at once; an ablation is bound by its rounds only
        assert {
            lab.sub.runs[t["id"]].comparison.round
            for t in trial_call(lab, comparison=True)["trials"]
        } == {number}
    with pytest.raises(Refusal, match="2 rounds") as caught:
        trial_call(lab, comparison=True)
    assert (
        caught.value.code == "budget_refinement" and "share" not in caught.value.reason
    )


def test_an_ablation_is_not_nominated_and_a_plain_approach_has_no_comparison(tmp_path):
    lab = git_lab3(tmp_path, refines=None, ablates="A-002")
    assert "ablation" in refused(
        lab,
        lab.agent,
        "nominate_candidate",
        "invalid",
        approach="A-001",
        commit=lab.commits.head,
    )
    plain = git_lab3(tmp_path / "plain", refines=None)
    assert refused_code(plain, comparison=True) == "invalid"


# ---- refines names an accepted candidate; the proposal and the postdoc's skip ----------------------


def lab3(tmp_path, phase=3, **kwargs):
    """A lab at ``phase`` (3 by default) with ``A-001`` (by ``student1-g1``) accepted as ``CANDIDATE``, and ``student2-g1`` allocated a share."""
    lab = make_phase1(
        tmp_path,
        lab_changes={"lab": {**SUBMISSION_LAB["lab"], "phase": phase}},
        **kwargs,
    )
    release(lab, CANDIDATE, "A-001", "accepted")
    append_decision(lab.decisions, kind="budget_allocation", by="postdoc", target="student2-g1", value={"problem": "P-001", "node_hours_milli": 5000, "trials": 50})  # fmt: skip
    return lab


def release(lab, candidate, approach, verdict, commit="e" * 40, score=0.1):
    """Write a candidate with ``verdict``, ``commit`` and rounded full score ``score``, and its ``acceptance`` entry, as a release does."""
    number = int(candidate.rsplit("-", 1)[1])
    record = Candidate(id=candidate, problem="P-001", number=number, nominated_at=NOW, level=0.01, commit=commit, approach=approach, trials=[], best_trials=[], review="placeholder", challenger_runs=[], best_runs=[], verdict=verdict)  # fmt: skip
    path = lab.tools.candidate_dir / "P-001" / f"{candidate}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(record.model_dump_json())
    append_decision(lab.decisions, kind="acceptance", by="lab_manager", target=candidate, value={"verdict": verdict, "rounded_full_score": score})  # fmt: skip


def note(lab, agent, code=None, **change):
    """Post an intent and write an approach note with ``change``; return the refusal reason if ``code`` is given, else the result."""
    posted = intent(
        lab,
        agent,
        **{
            **OTHER,
            "text": f"idea {len(list_records(lab.notebook, Approach))} {change}",
        },
    )
    assert lab.call(agent, "answer_preflight", **answers(posted))["ok"]
    arguments = {**APPROACH, "intent": posted["intent"], **change}
    if code:
        return refused(lab, agent, "write_approach_note", code, **arguments)
    return lab.call(agent, "write_approach_note", **arguments)


def test_refines_names_an_accepted_candidate_once_and_refuses_the_rest(tmp_path):
    lab = lab3(tmp_path)
    release(lab, "C-P-001-02", "A-001", "rejected")
    assert "not an accepted candidate" in note(
        lab, PEER, "invalid", refines="C-P-001-02"
    )  # rejected
    assert "not an accepted candidate" in note(
        lab, PEER, "invalid", refines="C-P-001-09"
    )  # unknown
    done = note(lab, PEER, refines=CANDIDATE)
    assert (
        done["ok"] and lab.sub.find(Approach, done["approach"])[0].refines == CANDIDATE
    )
    assert "has a refinement already" in note(
        lab, lab.agent, "invalid", refines=CANDIDATE
    )  # a peer's note; the caller's own proposed note would be replaced


def test_refines_a_candidate_is_refused_after_a_skip_and_before_phase_3(tmp_path):
    lab = lab3(tmp_path)
    assert lab.call(
        POSTDOC, "skip_refinement", candidate=CANDIDATE, reason="a one-part method"
    )["ok"]
    assert [(d.by, d.target, d.reason) for d in read_decisions(lab.decisions.path) if d.kind == "refinement_skip"] == [("postdoc", CANDIDATE, "a one-part method")]  # fmt: skip
    assert "needs no refinement" in note(lab, PEER, "invalid", refines=CANDIDATE)
    assert "needs no refinement" in refused(
        lab, POSTDOC, "skip_refinement", "invalid", candidate=CANDIDATE, reason="again"
    )
    two = lab3(tmp_path / "two", phase=2)
    assert "phase 3" in note(two, PEER, "invalid", refines=CANDIDATE)
    refused(
        two, POSTDOC, "skip_refinement", "not_offered", candidate=CANDIDATE, reason="r"
    )
    refused(two, PEER, "request_postdoc", "not_offered", reason="refinement", problem="P-001", links=[], text="t", fields={"candidate": CANDIDATE, "proposal": "skip", "why": "w"})  # fmt: skip


def test_a_student_proposes_to_refine_or_skip_and_the_postdoc_decides(tmp_path):
    lab = lab3(tmp_path)
    fields = {
        "candidate": CANDIDATE,
        "proposal": "skip",
        "why": "a single change, nothing to tune",
    }
    got = lab.call(
        PEER,
        "request_postdoc",
        reason="refinement",
        problem="P-001",
        links=[],
        text="skip it",
        fields=fields,
    )
    assert got["ok"]
    request = find_record(lab.notebook, Request, got["request"])[0]
    assert (request.reason, request.judged) == (
        "refinement",
        False,
    )  # not counted against the allowance
    refused(lab, PEER, "request_postdoc", "invalid", reason="refinement", problem="P-001", links=[], text="t", fields={**fields, "proposal": "maybe"})  # fmt: skip
    refused(lab, PEER, "request_postdoc", "invalid", reason="refinement", problem="P-001", links=[], text="t", fields={**fields, "candidate": "C-P-001-07"})  # fmt: skip
    refused(
        lab, PEER, "skip_refinement", "role", candidate=CANDIDATE, reason="r"
    )  # only the postdoc decides
    assert lab.call(
        POSTDOC,
        "skip_refinement",
        candidate=CANDIDATE,
        reason="agreed with the student",
    )["ok"]


# ---- ablation --------------------------------------------------------------------------------------


def test_an_ablation_is_run_by_another_student_than_the_developer_and_only_of_an_accepted_approach(
    tmp_path,
):
    lab = lab3(tmp_path)
    assert "you developed A-001" in note(lab, lab.agent, "invalid", ablates="A-001")
    other = note(lab, PEER, ablates="A-001")
    assert (
        other["ok"] and lab.sub.find(Approach, other["approach"])[0].ablates == "A-001"
    )
    write_record(
        lab.notebook,
        lab.sub.find(Approach, "A-001")[0].model_copy(
            update={"id": "A-005", "branch": "idea/5"}
        ),
    )
    assert "nothing to ablate" in note(
        lab, PEER, "invalid", ablates="A-005"
    )  # no accepted candidate
    assert "not both" in note(lab, PEER, "invalid", ablates="A-001", refines=CANDIDATE)


# ---- the memo --------------------------------------------------------------------------------------


def test_the_memos_spent_figures_equal_the_run_records_charges_and_the_digest_links_it(
    tmp_path,
):
    lab = git_lab3(tmp_path)
    trial_call(lab, comparison=True)
    trial_call(lab, seeds=[2])  # a working trial of the refinement
    problem, body = lab.sub.find(Problem, "P-001")
    request = ApprovalRequest.issue(
        id="AR-0001", requested_by="postdoc", created_at=NOW, note="n",
        subject=Subject(type="direction_change", target="P-001", base=record_sha256(problem, body), change={"success_test": "new"}),
    )  # fmt: skip
    write_state_json(lab.sub.state_dir / "approvals" / "AR-0001.json", request)
    charges = {
        t: c
        for ids in lab.sub.batches().values()
        for t, c in lab.sub.charges(ids).items()
    }
    by_run = sum(
        charges[t]
        for t, r in lab.sub.runs.items()
        if r.approach == "A-001" and r.kind == "agent"
    )
    assert (
        by_run > 0
        and len([r for r in lab.sub.runs.values() if r.approach == "A-001"]) == 5
    )  # a comparison (2 seeds, 2 arms) and one trial
    memo = {"refinements_underway": [{"approach": "A-001", "reason": "tuning the loss weight"}], "direction_changes_waiting": [{"item": "P-001", "recommendation": "approve it"}]}  # fmt: skip
    got = lab.call(POSTDOC, "write_memo", **memo)
    assert got == {"ok": True, "memo": "MEMO-0001"}
    [written] = list_records(lab.notebook, Memo)
    assert written.refinements_spent == {"A-001": by_run} and written.waiting_approvals == {"P-001": "AR-0001"}  # fmt: skip
    # refused: a listed approach that is no refinement, a waiting item with no open request, a typed number
    assert "not a refinement" in refused(lab, POSTDOC, "write_memo", "invalid", **{**memo, "refinements_underway": [{"approach": "A-009", "reason": "r"}]})  # fmt: skip
    assert "no open direction_change" in refused(lab, POSTDOC, "write_memo", "invalid", **{**memo, "direction_changes_waiting": [{"item": "P-002", "recommendation": "r"}]})  # fmt: skip
    refused(lab, POSTDOC, "write_memo", "invalid", **{**memo, "direction_changes_waiting": [{"item": "P-001", "recommendation": "gain of 0.93"}]})  # fmt: skip
    refused(lab, lab.agent, "write_memo", "role", **memo)
    # the digest of the period links the memo and states the lab's figures in node-hours
    until = datetime.now(UTC) + timedelta(hours=1)
    digest_id = write_digest(lab.sub, lambda: [], until)
    digest, text = lab.sub.find(Digest, digest_id)
    assert digest.memo == "MEMO-0001" and digest.facts["memo"] == {"refinements_spent": {"A-001": by_run / 1000}, "waiting_approvals": {"P-001": "AR-0001"}}  # fmt: skip
    assert "Refinement memo MEMO-0001" in text


def test_at_phase_two_the_memo_and_the_skip_do_not_exist_and_the_digest_has_no_memo_fact(
    tmp_path,
):
    lab = make_git_lab(tmp_path)
    assert not {"write_memo", "skip_refinement"} & {
        t["name"] for r in ("postdoc", "student") for t in lab.list(PROXY_AGENTS[r])
    }
    trial_call(lab, comparison=True)
    digest_id = write_digest(
        lab.sub, lambda: [], datetime.now(UTC) + timedelta(hours=1)
    )
    digest, _ = lab.sub.find(Digest, digest_id)
    assert digest.memo is None and "memo" not in digest.facts


def test_needs_you_shows_the_newest_memo_until_that_memo_is_marked_read(tmp_path):
    from test_console import Rig

    lab = lab3(tmp_path)
    record = Memo(
        id="MEMO-0001", originator="postdoc", created_at=NOW, period={"start": NOW, "end": NOW},
        refinements_underway=[{"approach": "A-001", "reason": "tuning the loss weight"}], refinements_spent={"A-001": 1500}, refinements_ended=[{"approach": "A-002", "reason": "Reversed by the professor."}],
        direction_changes_waiting=[{"item": "P-001", "recommendation": "approve it"}], waiting_approvals={"P-001": "AR-0001"},
    )  # fmt: skip
    write_record(lab.notebook, record)
    rig = Rig(tmp_path / "console", lab=lab)
    assert rig.login().status_code == 303
    page = rig.get("/needs").text
    assert "Refinement memo MEMO-0001" in page and "tuning the loss weight" in page and "A-001 1.5" in page and "A-002 (ended): Reversed by the professor." in page and "P-001 (AR-0001)" in page  # fmt: skip
    assert "1 memos" in rig.get("/").text
    append_decision(
        lab.decisions, kind="digest_read", by="professor", target="D-2026-12-14"
    )
    assert (
        "MEMO-0001" in rig.get("/needs").text
    )  # a digest was marked read: the memo's lists were not in it (D-285)
    append_decision(lab.decisions, kind="digest_read", by="professor", target="MEMO-0001")  # fmt: skip
    assert "MEMO-0001" not in rig.get("/needs").text


def test_a_memo_marked_read_on_needs_you_leaves_and_write_memo_counts_it_as_seen(
    tmp_path,
):
    """``/memo_read`` writes a ``digest_read`` decision that targets the memo; that memo and the older ones leave "Needs you" and ``write_memo`` (D-254, D-285) stops repeating the refinements they reported as ended; a newer memo stays."""
    from test_console import Rig

    lab = git_lab3(tmp_path)  # A-001 refines CANDIDATE
    trial_call(lab, comparison=True)
    lab.write_report("RP-001", stage="close")
    append_decision(lab.decisions, kind="mark", by="professor", target="RP-001", value="approved_by_professor", record_sha256="a" * 64)  # fmt: skip

    def memo() -> dict:
        return lab.call(POSTDOC, "write_memo", refinements_underway=[], direction_changes_waiting=[])  # fmt: skip

    assert memo()["ok"] and memo()["ok"]  # the second repeats the first's ended list: the professor has not had it  # fmt: skip
    first, second = list_records(lab.notebook, Memo)
    assert [x.approach for x in first.refinements_ended] == [x.approach for x in second.refinements_ended] == ["A-001"]  # fmt: skip
    rig = Rig(tmp_path / "console", lab=lab)
    assert rig.login().status_code == 303
    page = rig.get("/needs").text
    assert "Refinement memo MEMO-0002" in page and "MEMO-0001" not in page and 'action="/memo_read"' in page  # fmt: skip
    assert memo()[
        "ok"
    ]  # the postdoc writes MEMO-0003 after the page was drawn: it still lists A-001 as ended
    assert rig.act("/memo_read", memo="MEMO-0002").status_code == 200  # the button of the old page marks the memo that page showed  # fmt: skip
    assert [(d.by, d.target) for d in rig.decisions("digest_read")] == [("professor", "MEMO-0002")]  # fmt: skip
    assert "Refinement memo MEMO-0003" in rig.get("/needs").text  # MEMO-0003 was not seen: it stays  # fmt: skip
    assert rig.act("/memo_read", memo="MEMO-0404").status_code == 409 and len(rig.decisions("digest_read")) == 1  # fmt: skip
    assert memo()[
        "ok"
    ]  # MEMO-0004: only MEMO-0002's list counts as reported, and it listed A-001, so A-001 is not repeated
    assert list_records(lab.notebook, Memo)[3].refinements_ended == []
    assert "Refinement memo" not in rig.get("/needs").text  # the newest unread memo lists nothing under way, nothing ended and no change waiting  # fmt: skip


def test_an_empty_newest_memo_is_not_listed_on_needs_you(tmp_path):
    from test_console import Rig

    lab = lab3(tmp_path)
    period = {"start": NOW, "end": NOW}
    write_record(lab.notebook, Memo(id="MEMO-0001", originator="postdoc", created_at=NOW, period=period, refinements_ended=[{"approach": "A-002", "reason": "Reversed by the professor."}]))  # fmt: skip
    rig = Rig(tmp_path / "console", lab=lab)
    assert rig.login().status_code == 303
    assert "Refinement memo MEMO-0001" in rig.get("/needs").text
    write_record(lab.notebook, Memo(id="MEMO-0002", originator="postdoc", created_at="2026-12-14T11:00:00Z", period=period))  # fmt: skip
    page = rig.get("/needs").text
    assert "Refinement memo" not in page and "0 memos" in rig.get("/").text


def test_a_memo_written_in_the_second_of_an_earlier_memos_mark_is_still_shown_and_an_unknown_target_counts_for_none(
    tmp_path,
):
    """Times are whole seconds: what the professor has seen is a position in the list of memos, not a time (D-285); a ``digest_read`` whose target is no memo hides none."""
    from test_console import Rig

    lab = lab3(tmp_path)
    period = {"start": NOW, "end": NOW}
    under_way = [{"approach": "A-001", "reason": "tuning {n}"}]
    write_record(lab.notebook, Memo(id="MEMO-0001", originator="postdoc", created_at=NOW, period=period, refinements_underway=[under_way[0] | {"reason": "first"}]))  # fmt: skip
    write_record(lab.notebook, Memo(id="MEMO-0002", originator="postdoc", created_at=NOW, period=period, refinements_underway=[under_way[0] | {"reason": "second"}]))  # fmt: skip
    append_decision(lab.decisions, kind="digest_read", by="professor", target="MEMO-9999", at=NOW)  # fmt: skip
    rig = Rig(tmp_path / "console", lab=lab)
    assert rig.login().status_code == 303
    assert (
        "Refinement memo MEMO-0002" in rig.get("/needs").text
    )  # a target that is no memo hides none
    append_decision(lab.decisions, kind="digest_read", by="professor", target="MEMO-0001", at=NOW)  # fmt: skip
    page = rig.get("/needs").text
    assert "Refinement memo MEMO-0002" in page and "MEMO-0001" not in page  # the same second as the mark, and still shown  # fmt: skip


def test_needs_you_fills_the_placeholders_of_a_memo(tmp_path):
    from test_console import Rig

    lab = lab3(tmp_path)  # CANDIDATE is released with rounded full score 0.1
    write_record(lab.notebook, Memo(id="MEMO-0001", originator="postdoc", created_at=NOW, period={"start": NOW, "end": NOW}, refinements_underway=[{"approach": "A-001", "reason": "best so far {{C-P-001-01:full}}"}]))  # fmt: skip
    rig = Rig(tmp_path / "console", lab=lab)
    assert rig.login().status_code == 303
    page = rig.get("/needs").text
    assert "{{C-P-001-01:full}}" not in page and "best so far 0.1" in page


def test_the_ablation_cap_is_per_ablated_approach_even_when_an_ablation_is_refiled(
    tmp_path,
):
    lab = lab3(tmp_path)
    first, body = lab.sub.find(Approach, "A-001")
    write_record(lab.notebook, first.model_copy(update={"id": "A-007", "branch": "idea/7", "student": "student3-g1", "ablates": "A-001", "status": "agreed"}), body)  # fmt: skip
    assert "has an ablation already: A-007" in note(
        lab, PEER, "invalid", ablates="A-001"
    )
    write_record(
        lab.notebook,
        lab.sub.find(Approach, "A-007")[0].model_copy(update={"status": "abandoned"}),
        body,
    )  # an abandoned one may be refiled
    assert note(lab, PEER, ablates="A-001")["ok"]
    git = git_lab3(
        tmp_path / "git", ablation={"max_rounds": 2}, refines=None, ablates="A-002"
    )
    write_record(git.notebook, git.sub.find(Approach, "A-001")[0].model_copy(update={"id": "A-003", "branch": "idea/3", "ablates": "A-002", "status": "abandoned"}))  # fmt: skip
    release(git, CANDIDATE, "A-002", "accepted", commit=git.commits.ok)
    trial_call(git, comparison=True)
    trial_call(git, comparison=True)
    write_record(git.notebook, git.sub.find(Approach, "A-001")[0].model_copy(update={"ablates": "A-002", "id": "A-004", "branch": "idea/4", "status": "agreed"}))  # fmt: skip
    assert (
        refused_code(git, comparison=True, approach="A-004") == "budget_refinement"
    )  # A-001's two rounds count for A-004


def test_an_ablation_compares_against_the_ablated_approachs_newest_accepted_commit_not_the_current_best(
    tmp_path,
):
    lab = git_lab3(tmp_path, refines=None, ablates="A-002")
    c = lab.commits
    release(lab, "C-P-001-01", "A-002", "accepted", commit=c.ok, score=0.5)
    release(
        lab, "C-P-001-02", "A-003", "accepted", commit=c.side, score=0.1
    )  # now the best
    runs = [lab.sub.runs[t["id"]] for t in trial_call(lab, comparison=True)["trials"]]
    assert {(r.commit, r.branch) for r in runs if r.comparison.arm == "reference"} == {
        (c.ok, "lab/ablation/A-002")
    }
    assert {r.commit for r in runs if r.comparison.arm == "chosen"} == {c.head}


def test_the_memo_lists_every_live_refinement_whatever_the_postdoc_names(tmp_path):
    lab = git_lab3(tmp_path)  # A-001 refines CANDIDATE and is agreed
    trial_call(lab, comparison=True)
    got = lab.call(
        POSTDOC, "write_memo", refinements_underway=[], direction_changes_waiting=[]
    )
    [written] = list_records(lab.notebook, Memo)
    assert got["ok"] and [x.approach for x in written.refinements_underway] == ["A-001"]
    assert written.refinements_spent == {
        "A-001": lab.sub.spent(kinds={"agent"}, approach="A-001")[0]
    }


def test_the_memo_reports_each_ended_refinement_once_with_how_it_ended(tmp_path):
    lab = git_lab3(tmp_path)  # A-001 refines CANDIDATE and is agreed
    first, body = lab.sub.find(Approach, "A-001")
    for number in (
        2,
        3,
        4,
        5,
        6,
    ):  # A-002 will be reversed, A-003 abandoned without a trial, A-004 stays live, A-005 will be abandoned after a trial, A-006 stopped by the professor
        write_record(lab.notebook, first.model_copy(update={"id": f"A-00{number}", "branch": f"idea/{number}", "status": "abandoned" if number == 3 else "agreed"}), body)  # fmt: skip
    plant_run(lab, "agent", 8, approach="A-005", student="student1-g1", batch="B-000098")  # fmt: skip
    plant_run(lab, "agent", 10, approach="A-006", student="student1-g1", batch="B-000097")  # fmt: skip
    for approach in ("A-001", "A-004"):
        trial_call(lab, comparison=True, approach=approach)
    plant_run(lab, "agent", 9, approach="A-002", student="student1-g1", batch="B-000099")  # a finished trial: a reversal gives the reservation of a cancelled one back  # fmt: skip
    memo = lambda **changes: lab.call(POSTDOC, "write_memo", refinements_underway=[], direction_changes_waiting=[], **changes)  # noqa: E731  # fmt: skip
    assert memo()["ok"]
    assert [x.approach for x in list_records(lab.notebook, Memo)[0].refinements_underway] == ["A-001", "A-002", "A-004", "A-005", "A-006"]  # nothing has ended yet  # fmt: skip
    # A-001 is ended by a report, A-002 by the professor's reversal, A-005 by its status alone
    lab.flow.rewrite(
        lab.sub.find(Approach, "A-005")[0].model_copy(update={"status": "abandoned"})
    )
    lab.write_report("RP-001", stage="close")
    append_decision(lab.decisions, kind="mark", by="professor", target="RP-001", value="approved_by_professor", record_sha256="a" * 64)  # fmt: skip
    lab.flow.tag_work("professor", "refinement_reversal", "A-002", "a bad slip")
    lab.flow.tag_work("professor", "approach_stop", "A-006", "no longer promising")
    underway_refused = lambda: refused(lab, POSTDOC, "write_memo", "invalid", refinements_underway=[{"approach": "A-001", "reason": "r"}], direction_changes_waiting=[])  # noqa: E731  # fmt: skip
    assert "A-001 ended; do not list it as underway" in underway_refused()
    assert memo()["ok"]
    second = list_records(lab.notebook, Memo)[1]
    ended = [
        ("A-001", "Ended by report RP-001, marked approved_by_professor."),
        ("A-002", "Reversed by the professor."),
        ("A-005", "Abandoned with no report and no reversal."),
        ("A-006", "Stopped by the professor."),
    ]  # A-003 had no trial and is not listed
    assert [(x.approach, x.reason) for x in second.refinements_ended] == ended
    assert [x.approach for x in second.refinements_underway] == [
        "A-004"
    ]  # a live one is listed only as underway
    assert second.refinements_spent == {x: lab.sub.spent(kinds={"agent"}, approach=x)[0] for x in ("A-001", "A-002", "A-004", "A-005", "A-006")}  # fmt: skip
    assert second.refinements_spent["A-001"] > 0
    # the console shows the professor only the newest memo, so the next memo repeats the list until the professor has marked a memo that lists it read
    assert memo()["ok"]
    assert [(x.approach, x.reason) for x in list_records(lab.notebook, Memo)[2].refinements_ended] == ended  # fmt: skip
    append_decision(lab.decisions, kind="digest_read", by="professor", target="D-2026-01-01")  # fmt: skip
    assert memo()["ok"] and [x.approach for x in list_records(lab.notebook, Memo)[3].refinements_ended] == [x for x, _ in ended]  # a digest marked read reports nothing  # fmt: skip
    append_decision(lab.decisions, kind="digest_read", by="professor", target="MEMO-0003")  # fmt: skip
    assert memo()["ok"] and list_records(lab.notebook, Memo)[4].refinements_ended == []
    assert (
        "A-001 ended; do not list it as underway" in underway_refused()
    )  # still refused once it is no longer reported
    # a memo written before the field existed loads with nothing reported
    path = lab.notebook / "memos" / "MEMO-0001.md"
    path.write_text("".join(line for line in path.read_text().splitlines(keepends=True) if not line.startswith("refinements_ended")))  # fmt: skip
    assert list_records(lab.notebook, Memo)[0].refinements_ended == []


# ---- a replaced student's approaches go to its successor (D-251) ----------------------------------


def test_a_successor_runs_the_refinement_it_inherits_and_the_baseline_slot_stays_taken(
    tmp_path,
):
    lab = make_git_lab(
        tmp_path
    )  # A-001 (student1-g1) refines the baseline and is agreed
    old, new = lab.agent, make_agent("student1-g2")
    assert trial_call(lab, comparison=True)[
        "trials"
    ]  # a round of the old student: stays on the approach
    spent = lab.sub.spent(kinds={"agent"}, approach="A-001")
    text = lab.flow.close_replaced(old.lab_id, new.lab_id)
    approach, _ = lab.sub.find(Approach, "A-001")
    assert (
        approach.student == new.lab_id
        and approach.status == "agreed"
        and approach.branch == "idea/1"
    )
    assert (
        "A-001" in text
        and "took over" in text
        and "origin/idea/1" in approach.amendments[-1].text
    )
    assert (
        lab.sub.spent(kinds={"agent"}, approach="A-001") == spent
    )  # what the approach spent stays charged to it
    assert lab.sub.spent(student=old.lab_id, problem="P-001") == lab.sub.spent(kinds={"agent"}, approach="A-001")  # and to the old student's own share  # fmt: skip
    assert lab.sub.spent(student=new.lab_id, problem="P-001")[1] == 0
    # (1) the successor runs the next round, which is round 2: the rounds used stay counted. It spends only from a share of its own (the old share is not its).
    with pytest.raises(Refusal) as caught:
        lab.sub.submit_trial(new, SubmitTrial(template="poisson", overrides=[], seeds=[0, 1], approach="A-001", comparison=True))  # fmt: skip
    assert caught.value.code == "budget_student"
    append_decision(lab.decisions, kind="budget_allocation", by="postdoc", target=new.lab_id, value={"problem": "P-001", "node_hours_milli": 5000, "trials": 50})  # fmt: skip
    runs = [lab.sub.runs[t["id"]] for t in lab.sub.submit_trial(new, SubmitTrial(template="poisson", overrides=[], seeds=[0, 1], approach="A-001", comparison=True))["trials"]]  # fmt: skip
    assert {r.comparison.round for r in runs} == {2} and {r.student for r in runs} == {
        new.lab_id
    }
    # (2) the old student is refused as a peer is
    with pytest.raises(Refusal) as caught:
        lab.sub.submit_trial(old, SubmitTrial(template="poisson", overrides=[], seeds=[0, 1], approach="A-001", comparison=True))  # fmt: skip
    assert caught.value.code == "not_found"
    assert lab.call(
        new, "amend_approach", approach="A-001", text="a wider grid", reason="r"
    )["ok"]
    refused(
        lab, old, "amend_approach", "not_found", approach="A-001", text="t", reason="r"
    )
    # (3) the inherited refinement still holds the one slot of the baseline's refinement
    assert "refines its baseline already" in note(
        lab, new, "invalid", refines="baseline"
    )
    # an approach that is abandoned is not handed over
    abandoned, body = lab.sub.find(Approach, "A-001")
    write_record(
        lab.notebook,
        abandoned.model_copy(update={"status": "abandoned", "student": "student8-g1"}),
        body,
    )
    assert "took over" not in lab.flow.close_replaced("student8-g1", "student8-g2")
    assert lab.sub.find(Approach, "A-001")[0].student == "student8-g1"
    # one still in its objection window is abandoned, not handed over: its request is closed, so no one would review it
    write_record(lab.notebook, abandoned.model_copy(update={"status": "proposed", "student": "student8-g3"}), body)  # fmt: skip
    assert "took over" not in lab.flow.close_replaced("student8-g3", "student8-g4")
    proposed = lab.sub.find(Approach, "A-001")[0]
    assert proposed.status == "abandoned" and proposed.student == "student8-g3"


def news_of(lab, agent):
    """The lines of the journal that ``agent`` is told of, from the start."""
    return [line for _, _, line in lab.view.items(agent.lab_id, 0)[1]]


def test_a_successor_owns_the_trials_its_predecessor_left_in_flight_on_a_handed_approach(
    tmp_path,
):
    """D-251 follow-up: for an agent run on an approach, the student who cancels it and is woken for it is the approach's current student."""
    lab = make_git_lab(tmp_path)
    old, new = lab.agent, make_agent("student1-g2")
    cancel, settle = (t["id"] for t in trial_call(lab)["trials"])
    past = plant_run(lab, "agent", 7, state="running", approach="A-001", student=old.lab_id, batch="B-000097")  # fmt: skip
    lab.sub.move(
        [past], "failed"
    )  # ended before the replace: the old student was told, the successor is not
    hidden = plant_run(
        lab, "full_eval", 0, state="running", approach="A-001"
    )  # a hidden run of the approach: no student
    checker = plant_run(
        lab,
        "skeptic_rerun",
        0,
        state="running",
        approach="A-001",
        student="skeptic-F-0001",
    )  # a checker's own run
    before = lab.sub.spent(student=old.lab_id, problem="P-001")
    lab.flow.close_replaced(old.lab_id, new.lab_id)
    owners = lab.sub.owners()
    assert {lab.sub.runs[t].student for t in (cancel, settle)} == {
        old.lab_id
    }  # the submitter stays on the run
    assert owners[cancel] == owners[settle] == new.lab_id
    assert (
        owners[hidden] is None and owners[checker] == "skeptic-F-0001"
    )  # no kind other than ``agent`` changes hands
    # (1) the successor sees the trial in its state and its stop gate holds; the old student has none in flight
    assert [
        t["trial"]
        for t in lab.call(new, "lab_state")["approaches"][0]["trials_in_flight"]
    ] == [cancel, settle]
    assert lab.view.stop(new)["decision"] == "allow"
    # (2) the successor is woken, the old student is not, when the predecessor's trial settles
    for step in ("approved", "queued", "running", "failed"):
        lab.sub.move([settle], step)
    assert any(settle in line and "trial.state" in line for line in news_of(lab, new))
    assert not any(settle in line for line in news_of(lab, old))
    assert any(past in line for line in news_of(lab, old)) and not any(past in line for line in news_of(lab, new))  # fmt: skip
    # (3) the old student can no longer cancel it, nor can the successor cancel a checker's run on the approach; the successor cancels the trial
    refused(lab, old, "cancel_trial", "not_found", trial=cancel)
    refused(
        lab, new, "cancel_trial", "not_found", trial=checker
    )  # the schema takes no hidden id, so ``owners`` above is what tests those
    assert (
        lab.call(new, "cancel_trial", trial=cancel)["ok"]
        and lab.sub.state(cancel) == "cancelled"
    )
    # (4) the cancel gives the reservation back where it always went: the old student's share, and the approach
    after = lab.sub.spent(student=old.lab_id, problem="P-001")
    assert after[0] < before[0] and after == lab.sub.spent(
        kinds={"agent"}, approach="A-001"
    )
    assert lab.sub.spent(student=new.lab_id, problem="P-001") == (0, 0)


def test_a_trial_on_an_approach_that_was_not_handed_stays_its_submitters(tmp_path):
    lab = make_git_lab(tmp_path)
    old, new = lab.agent, make_agent("student1-g2")
    trial = trial_call(lab)["trials"][0]["id"]
    abandoned, body = lab.sub.find(Approach, "A-001")
    write_record(
        lab.notebook, abandoned.model_copy(update={"status": "abandoned"}), body
    )
    assert "took over" not in lab.flow.close_replaced(old.lab_id, new.lab_id)
    assert lab.sub.owners()[trial] == old.lab_id
    refused(lab, new, "cancel_trial", "not_found", trial=trial)
    assert lab.call(old, "cancel_trial", trial=trial)[
        "ok"
    ]  # a student that was replaced is stopped; its own trial is still its own
