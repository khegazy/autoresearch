"""The trial and candidate tools (package 14): caller rules, refusal codes, R-VIEW and hidden runs.

Every tool is called as the handler calls it (``handler.call``), so the role check, the phase check
and the result shape are the real ones; the unit under test is ``autoresearch.trial_tools``.
"""

from __future__ import annotations

import json
import math
import re

import pytest
from autoresearch.records import (
    Candidate,
    RunRecord,
    RunResult,
    append_decision,
    read_state_json,
)
from autoresearch.submission import SubmitTrial
from autoresearch.trial_tools import STDERR_BYTES, TrialTools, round_to

from helpers import (
    BIG_BUDGET,
    PROXY_AGENTS,
    ROOMY,
    make_agent,
    make_phase1,
    write_case_set,
)

PEER = make_agent("student2-g1")
POSTDOC = make_agent("postdoc", "postdoc")
UNKNOWN = "no trial {}"


def submit(lab, seeds=(0,)):
    return [t["id"] for t in lab.sub.submit_trial(lab.agent, SubmitTrial(template="poisson", seeds=list(seeds), approach="A-001"))["trials"]]  # fmt: skip


def candidate(lab, number=1, **fields):
    """Write a candidate record the way ``nominate_candidate`` would, for the tests that need one in a given state."""
    record = Candidate(**{
        "id": f"C-P-001-{number:02d}", "problem": "P-001", "number": number, "nominated_at": f"2026-12-14T10:0{number}:00Z",
        "level": 0.01, "commit": "e" * 40, "approach": "A-001", "trials": [], "best_trials": [], "review": "placeholder",
        "challenger_runs": [], "best_runs": [], **fields,
    })  # fmt: skip
    path = lab.tools.candidate_dir / "P-001" / f"{record.id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(record.model_dump_json())
    return record


def release(lab, cid, verdict, score):
    append_decision(lab.decisions, kind="acceptance", by="lab_manager", target=cid, value={"verdict": verdict, "rounded_full_score": score})  # fmt: skip


def write_score(lab, trial, **cases):
    folder = lab.private / "state" / "runs" / trial / "scores"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "v1.json").write_text(json.dumps({
        "trial": trial, "evaluator_version": "v1", "case_set": "sel-v1", "status": "ok", "invalid_reason": None,
        "failure": None, "detail": None, "cases": {c: {"rel_l2": v} for c, v in cases.items()}, "checks": {},
        "outputs": {}, "scored_at": "2026-12-14T10:00:00Z",
    }))  # fmt: skip


# ------------------------------------------------------------------------------ transport


def test_every_role_is_offered_the_read_tools_and_only_students_nominate(tmp_path):
    lab = make_phase1(tmp_path)
    for role in ("student", "postdoc", "skeptic", "reviewer", "investigator"):
        names = {t["name"] for t in lab.list(PROXY_AGENTS[role])}
        assert {"get_trial", "leaderboard", "read_rules"} <= names
        assert ("nominate_candidate" in names) == (role == "student")
    body = lab.call(POSTDOC, "nominate_candidate", approach="A-001", commit="e" * 40)
    assert body["code"] == "role" and not [
        t for t in lab.sub.runs if t.startswith("H-")
    ]


# ---------------------------------------------------------------------------------- get_trial


def test_a_wrong_argument_name_is_refused_with_every_error_and_the_tools_argument_names(
    tmp_path,
):
    """The live test lab's skeptics called ``get_trial`` with ``id`` 101 times in 702 calls and saw only "trial: Field required" (D-195)."""
    lab = make_phase1(tmp_path)
    got = lab.call(lab.agent, "get_trial", id="T-000001")
    assert got["code"] == "invalid"
    assert (
        got["reason"]
        == "trial: Field required; id: Extra inputs are not permitted (get_trial takes trial)"
    )


def test_an_argument_holding_tool_call_markup_is_refused_by_name(tmp_path):
    """The live test lab's skeptic ran three ``write_audit`` arguments into ``config_check`` (``</config_check>``, then
    ``<parameter name="rederived">``), and the audit was stored with no re-derived cells and no body (D-212)."""
    lab = make_phase1(tmp_path)
    got = lab.call(
        lab.agent,
        "get_trial",
        trial='T-000001\n<parameter name="x">1</parameter>',
    )
    assert got["code"] == "invalid" and got["reason"].startswith(
        "trial holds '<parameter name=': tool-call markup"
    )
    assert (
        lab.call(lab.agent, "get_trial", trial="T-000001")["code"] != "invalid"
    )  # a clean call reaches the tool


def test_get_trial_returns_state_run_result_score_and_the_two_log_tails(tmp_path):
    lab = make_phase1(tmp_path)
    [trial] = submit(lab)
    folder = lab.root / "trials" / trial
    (folder / "out").mkdir(exist_ok=True)
    (folder / "out" / "train_log.jsonl").write_text(
        '{"step": 1}\n{"step": 2, "loss": 0.5}\n'
    )
    (folder / "stderr.log").write_text(
        "".join(f"line {i}\n" for i in range(80)) + "bad \x1b[31mred\x1b[0m\n"
    )
    write_score(lab, trial, c1=0.25, c2=0.5)
    got = lab.call(lab.agent, "get_trial", trial=trial)
    assert got["ok"] and got["state"] == "approved" and got["trial"] == trial
    assert got["run"]["approach"] == "A-001" and got["run"]["seed"] == 0
    assert (
        got["charge_final"] is False
    )  # approved, not run: its batch's reserved size may still change
    assert got["score"]["cases"] == {"c1": {"rel_l2": 0.25}, "c2": {"rel_l2": 0.5}}
    assert got["train_log_last_line"] == '{"step": 2, "loss": 0.5}'
    assert (
        got["stderr_tail"].splitlines()[0] == "line 31"
        and len(got["stderr_tail"].splitlines()) == 50
    )
    assert "\x1b" not in got["stderr_tail"] and got["stderr_tail"].endswith(
        "bad [31mred[0m"
    )


def test_the_line_that_says_why_a_trial_was_stopped_is_the_end_of_its_stderr_tail(
    tmp_path,
):
    """The supervisor (``trial.run_step``) ends ``stderr.log`` with this line; agents must see it."""
    lab = make_phase1(tmp_path)
    [trial] = submit(lab)
    reason = "[lab] the trial was stopped: out/ holds more than 10000 entries (outputs.max_entries)"
    (lab.root / "trials" / trial / "stderr.log").write_text("".join(f"line {i}\n" for i in range(5000)) + f"\n{reason}\n")  # fmt: skip
    got = lab.call(lab.agent, "get_trial", trial=trial)
    assert got["stderr_tail"].splitlines()[-1] == reason
    assert len(got["stderr_tail"]) <= STDERR_BYTES


def test_a_peer_and_the_postdoc_see_the_same_visible_trial(tmp_path):
    lab = make_phase1(tmp_path)
    [trial] = submit(lab)
    assert lab.call(PEER, "get_trial", trial=trial) == lab.call(
        POSTDOC, "get_trial", trial=trial
    )


def test_missing_logs_and_an_unreadable_one_are_null(tmp_path):
    lab = make_phase1(tmp_path)
    [trial] = submit(lab)
    (lab.root / "trials" / trial / "stderr.log").symlink_to(
        "/etc/passwd"
    )  # R-READ refuses a link
    got = lab.call(lab.agent, "get_trial", trial=trial)
    assert (
        got["ok"] and got["train_log_last_line"] is None and got["stderr_tail"] is None
    )


def test_a_failed_score_record_does_not_replace_an_ok_one(tmp_path):
    lab = make_phase1(tmp_path)
    [trial] = submit(lab)
    write_score(lab, trial, c1=0.25)
    failed = lab.private / "state" / "runs" / trial / "scores" / "v2.json"
    failed.write_text(json.dumps({"trial": trial, "evaluator_version": "v2", "case_set": "x", "status": "failed", "invalid_reason": None, "failure": "scorer_error", "detail": "boom", "cases": {}, "checks": {}, "outputs": {}, "scored_at": "2026-12-15T00:00:00Z"}))  # fmt: skip
    assert lab.call(lab.agent, "get_trial", trial=trial)["score"]["status"] == "ok"


def test_a_scores_folder_made_just_after_its_stat_reads_as_not_scored_but_a_file_gone_mid_read_raises(
    tmp_path, monkeypatch
):
    lab = make_phase1(tmp_path)
    [trial] = submit(lab)
    folder = lab.private / "state" / "runs" / trial / "scores"

    def race(
        cache, key, path, read
    ):  # the scorer makes the folder between the stat and the answer
        path.mkdir(parents=True, exist_ok=True)
        raise FileNotFoundError(2, "No such file or directory", str(path))

    monkeypatch.setattr("autoresearch.submission.read_settled", race)
    assert lab.sub.score_record(trial) is None and folder.is_dir()

    def gone(
        cache, key, path, read
    ):  # a score file that went between the listing and its read
        raise FileNotFoundError(2, "No such file or directory", str(path / "v1.json"))

    monkeypatch.setattr("autoresearch.submission.read_settled", gone)
    with pytest.raises(FileNotFoundError):
        lab.sub.score_record(trial)


def test_outputs_kept_skips_nothing_but_a_folder_that_went(tmp_path):
    lab = make_phase1(tmp_path)
    locked = lab.sub.state_dir / "outputs" / "H-000001"
    locked.mkdir(parents=True)
    (locked / "out").write_bytes(b"x" * 10)
    assert lab.sub.outputs_kept() == 10
    locked.chmod(
        0
    )  # a folder that cannot be listed is a fault, not an empty folder: the cap would be undercounted
    try:
        with pytest.raises(PermissionError):
            lab.sub.outputs_kept()
    finally:
        locked.chmod(0o700)


def test_hidden_and_unknown_ids_are_not_found_with_one_sentence(tmp_path):
    lab = make_phase1(tmp_path)
    [trial] = submit(lab)
    hidden = lab.sub.add_batch("full_eval", template="poisson", overrides={}, seeds=[0], steps=100, commit="e" * 40, branch="main", problem="P-001", src=lab.cases)[0]  # fmt: skip
    planted = lab.sub.add_batch("planted", template="poisson", overrides={}, seeds=[0], steps=100, commit="e" * 40, branch="main", problem="P-001", src=lab.cases)[0]  # fmt: skip
    assert hidden.startswith("H-") and planted.startswith("L-")
    write_score(lab, hidden, c1=0.1)  # even a score file of a hidden run stays unseen
    asked = [
        hidden,
        planted,
        "T-000999",
        "H-000999",
        "L-000999",
        "T-9",
        "nonsense",
        "../etc",
        "T-*",
        "",
    ]
    for text in asked:
        got = lab.call(lab.agent, "get_trial", trial=text)
        assert got == {
            "ok": False,
            "code": "not_found",
            "reason": UNKNOWN.format(text),
            "retry_after": None,
        }, text
    assert lab.refusals[-1][1] == "not_found" and "attack" not in lab.refusals[-1][1]
    assert lab.tools.score(hidden) is None and lab.tools.score(trial) is None


def test_get_trial_refuses_unknown_fields(tmp_path):
    lab = make_phase1(tmp_path)
    assert (
        lab.call(lab.agent, "get_trial", trial="T-000001", extra=1)["code"] == "invalid"
    )


# ------------------------------------------------------------------------------- leaderboard


def test_an_unknown_problem_is_not_found_and_an_empty_one_is_empty(tmp_path):
    lab = make_phase1(tmp_path)
    assert lab.call(lab.agent, "leaderboard", problem="P-009")["code"] == "not_found"
    assert lab.call(lab.agent, "leaderboard", problem="x/..")["code"] == "not_found"
    got = lab.call(lab.agent, "leaderboard", problem="P-001")
    assert got["ok"] and got["candidates"] == [] and got["delta"] == 0.05


def test_scores_are_rounded_ties_share_a_rank_and_no_ranking_key_is_returned(tmp_path):
    lab = make_phase1(tmp_path)
    for n in (1, 2, 3, 4):
        candidate(lab, n)
    release(lab, "C-P-001-01", "accepted", 0.1)  # stored already rounded (G9)
    release(lab, "C-P-001-02", "accepted", 0.15)
    release(lab, "C-P-001-03", "accepted", 0.1)  # the same bin as the first: a tie
    got = lab.call(PEER, "leaderboard", problem="P-001")["candidates"]
    rows = {r["candidate"]: r for r in got}
    assert [r["candidate"] for r in got] == [
        "C-P-001-01",
        "C-P-001-03",
        "C-P-001-02",
        "C-P-001-04",
    ]
    assert [rows[c]["full_rounded"] for c in rows] == [0.1, 0.1, 0.15, None]
    assert rows["C-P-001-02"]["full_score"] == pytest.approx(math.exp(0.15))
    assert (
        "holds no more precision" in TrialTools.leaderboard.__doc__.split("\n")[0]
    )  # the description agents see (a skeptic read ``full_score`` as unrounded)
    assert [r["rank"] for r in got] == [1, 1, 3, 4]
    assert rows["C-P-001-04"]["status"] == "under_evaluation"
    assert "ranking" not in json.dumps(got) and "nominated_at" not in json.dumps(got)
    assert set(got[0]) == {
        "candidate",
        "approach",
        "status",
        "full_rounded",
        "full_score",
        "working_mean",
        "marks",
        "rank",
    }


def test_working_mean_breaks_a_tie_and_nominated_at_is_a_key_only_if_the_ranking_says_so(
    tmp_path,
):
    lab = make_phase1(tmp_path)
    [t1, t2] = submit(lab, seeds=(0, 1))
    write_score(lab, t1, c=0.4)
    write_score(lab, t2, c=0.2)
    for sub_state in (t1, t2):
        lab.sub.last[sub_state] = {**lab.sub.last[sub_state], "state": "scored"}
    candidate(lab, 1, trials=[t1])
    candidate(lab, 2, trials=[t2])
    for n in (1, 2):
        release(lab, f"C-P-001-0{n}", "rejected", 0.5)
    got = lab.call(lab.agent, "leaderboard", problem="P-001")["candidates"]
    assert [r["candidate"] for r in got] == ["C-P-001-02", "C-P-001-01"]
    assert [r["working_mean"] for r in got] == [0.2, 0.4] and [
        r["rank"] for r in got
    ] == [1, 2]
    lab.sub.lab.ranking.__dict__["keys"] = [
        "nominated_at"
    ]  # frozen model: the test replaces the key list
    got = lab.call(lab.agent, "leaderboard", problem="P-001")["candidates"]
    assert [r["candidate"] for r in got] == ["C-P-001-01", "C-P-001-02"]


def test_a_verdict_in_the_candidate_record_is_not_shown_until_it_is_released(tmp_path):
    lab = make_phase1(tmp_path)
    candidate(
        lab,
        1,
        verdict="accepted",
        rounded_full_score=0.1,
        statistic=-0.3,
        bound=-0.2,
        test="welch",
    )
    candidate(lab, 2, verdict="not_judged", not_judged_reason="a seed failed twice")
    release(lab, "C-P-001-02", "not_judged", None)
    got = lab.call(lab.agent, "leaderboard", problem="P-001")["candidates"]
    by_id = {r["candidate"]: r for r in got}
    assert by_id["C-P-001-01"] == {
        **by_id["C-P-001-01"],
        "status": "under_evaluation",
        "full_rounded": None,
    }
    assert (
        by_id["C-P-001-02"]["status"] == "not_judged"
        and by_id["C-P-001-02"]["full_rounded"] is None
    )
    text = json.dumps(got)
    for secret in ("statistic", "bound", "welch", "seed failed", "H-0"):
        assert secret not in text


def test_marks_of_reports_that_name_a_candidate_are_listed(tmp_path):
    lab = make_phase1(tmp_path)
    candidate(lab, 1)
    lab.write_report("RP-001", candidates=["C-P-001-01"])
    lab.write_report("RP-002", candidates=[])
    append_decision(lab.decisions, kind="mark", by="postdoc", target="RP-001", value="accepted_by_postdoc", verdict="good", record_sha256="a" * 64)  # fmt: skip
    got = lab.call(lab.agent, "leaderboard", problem="P-001")["candidates"][0]
    assert got["marks"] == {"RP-001": "accepted_by_postdoc"}


def test_without_a_measured_delta_no_full_score_is_shown(tmp_path):
    """No delta: nothing can be nominated, so no verdict carries a score; the board shows none."""
    lab = make_phase1(
        tmp_path, lab_changes={"acceptance": {"primary_score": {"name": "rel_l2"}}}
    )
    candidate(lab, 1)
    release(lab, "C-P-001-01", "accepted", None)
    got = lab.call(lab.agent, "leaderboard", problem="P-001")
    assert got["delta"] is None and got["candidates"][0]["full_rounded"] is None
    assert got["candidates"][0]["full_score"] is None


@pytest.mark.parametrize(
    ("value", "step", "expected"),
    [
        (0.123, 0.05, 0.1),
        (0.126, 0.05, 0.15),
        (0.025, 0.05, 0.0),
        (1.0, 0.3, 0.9),
        (0.3, 0.1, 0.3),
    ],
)
def test_round_to_a_multiple_of_delta(value, step, expected):
    assert round_to(value, step) == expected and math.isfinite(round_to(value, step))


# --------------------------------------------------------------------------------- read_rules


def test_read_rules_shows_the_rule_the_settings_and_the_callers_budgets_never_the_ranking(
    tmp_path,
):
    lab = make_phase1(tmp_path)
    (lab.private / "acceptance").mkdir()
    (lab.private / "acceptance" / "rule.md").write_text(
        "Accept if the bound is below minus delta.\n"
    )
    mine = lab.call(lab.agent, "read_rules")
    assert (
        mine["acceptance_rule"].startswith("Accept if")
        and mine["acceptance"]["delta"] == 0.05
    )
    assert mine["budgets"]["allocations"] == {
        "student1-g1": {"P-001": {"node_hours": 5.0, "trials": 50}}
    }
    assert mine["budgets"]["approval"] == {
        "per_trial": 0.5,
        "per_batch": 2.0,
        "per_student": 8.0,
    }
    assert mine["budgets"]["problem"]["ceiling"] == {
        "node_hours": 20.0,
        "trials": 4000,
        "days": 14,
    }
    template = lab.sub.lab.templates["poisson"]
    assert mine["templates"] == {
        "poisson": {
            "overridable": template.overridable,
            "max_steps": template.max_steps,
            "seconds_per_step": template.seconds_per_step,
            "data": [str(d) for d in template.data],
            "config": template.config,
        }
    }  # the names a student writes in an approach note (live run, 17 Dec 2026)
    assert lab.call(PEER, "read_rules")["budgets"]["allocations"] == {}
    assert (
        lab.call(POSTDOC, "read_rules")["budgets"]["allocations"]
        == mine["budgets"]["allocations"]
    )
    text = json.dumps([mine, lab.call(POSTDOC, "read_rules")])
    assert (
        "ranking" not in text
        and "lab_checks" not in text
        and "full_rounded" not in text
    )


# ------------------------------------------------------------------------ nominate_candidate


def nominate(lab, agent=None, **arguments):
    if not (lab.cases / "cases.yaml").exists():
        write_case_set(lab)
    return lab.call(
        agent or lab.agent,
        "nominate_candidate",
        **{"approach": "A-001", "commit": "e" * 40, **arguments},
    )


def test_a_nomination_launches_two_arms_of_k_hidden_seeds_and_writes_the_candidate(
    tmp_path,
):
    lab = make_phase1(tmp_path, problem={"baseline_commit": "f" * 40})
    submit(lab)
    got = nominate(lab)
    assert got == {"ok": True, "candidate": "C-P-001-01", "number": 1, "level": pytest.approx(0.05 * 6 / math.pi**2), "required_effect": 0.05, "status": "under_evaluation"}  # fmt: skip
    runs = {t: lab.sub.runs[t] for t in lab.sub.runs if t.startswith("H-")}
    assert len(runs) == 8  # k = 4 seeds per arm
    challenger = [r for r in runs.values() if r.commit == "e" * 40]
    baseline = [r for r in runs.values() if r.commit == "f" * 40]
    assert [len(challenger), len(baseline)] == [4, 4]
    assert sorted(r.seed for r in challenger) == [0, 1, 2, 3] and sorted(
        r.seed for r in baseline
    ) == [0, 1, 2, 3]
    assert {r.kind for r in runs.values()} == {"full_eval"} and {
        r.student for r in runs.values()
    } == {None}
    assert {r.problem for r in runs.values()} == {"P-001"} and {
        r.approach for r in challenger
    } == {"A-001"}
    assert {r.approach for r in baseline} == {None} and {
        r.branch for r in baseline
    } == {"main"}
    assert all(
        (lab.root / "trials" / t / "cases" / "c1" / "input.txt").exists() for t in runs
    )
    record = Candidate.model_validate_json(
        (lab.tools.candidate_dir / "P-001" / "C-P-001-01.json").read_bytes()
    )
    assert (
        record.review == "placeholder"
        and record.verdict is None
        and len(record.challenger_runs) == 4
    )
    assert "H-0" not in json.dumps(got)


def test_hidden_runs_are_charged_to_the_pool_at_their_reserved_size(tmp_path):
    lab = make_phase1(tmp_path, problem={"baseline_commit": "f" * 40})
    submit(lab)
    before, _ = lab.sub.spent(
        kinds={"agent", "full_eval"}, problem="P-001", agent_view=True
    )
    nominate(lab)
    after, count = lab.sub.spent(
        kinds={"agent", "full_eval"}, problem="P-001", agent_view=True
    )
    hidden = [t for t in lab.sub.runs if t.startswith("H-")]
    reserved = sum(round(lab.sub.runs[t].reserved_node_hours * 1000) for t in hidden)
    assert after - before == reserved and count == 9
    # the job's accounting arrives: the lab's own counter follows the measured charge, the agents' does not
    for t in hidden:
        lab.sub.results[t] = RunResult(server="hidden", started_at="2026-12-14T10:00:00Z", charge_node_hours=0.001, charge_source="sacct")  # fmt: skip
        lab.sub.last[t] = {**lab.sub.last[t], "state": "finished"}
    assert lab.sub.spent(kinds={"full_eval"}, problem="P-001")[0] == 8
    assert (
        lab.sub.spent(kinds={"full_eval"}, problem="P-001", agent_view=True)[0]
        == reserved
    )


def test_the_second_arm_is_the_best_accepted_candidate_when_there_is_one(tmp_path):
    lab = make_phase1(tmp_path, problem={"baseline_commit": "f" * 40})
    submit(lab)
    candidate(lab, 1, commit="d" * 40, approach="A-001", verdict="accepted")
    candidate(lab, 2, commit="c" * 40, approach="A-001", verdict="rejected")
    got = nominate(lab)
    assert got["number"] == 3
    commits = {lab.sub.runs[t].commit for t in lab.sub.runs if t.startswith("H-")}
    assert commits == {"e" * 40, "d" * 40}


def test_the_level_of_candidate_i_is_alpha_6_over_pi_squared_i_squared(tmp_path):
    commit = {"now": "e" * 40}
    lab = make_phase1(tmp_path, problem={"baseline_commit": "f" * 40}, lab_changes={"budget": BIG_BUDGET}, fetch=lambda agent, approach, bundle: commit["now"])  # fmt: skip
    for number in (1, 2, 3):
        commit["now"] = str(number) * 40
        submit(lab)
        got = nominate(lab, commit=commit["now"])
        assert got["number"] == number and got["level"] == pytest.approx(
            0.05 * 6 / (math.pi * number) ** 2
        )
    assert sum(0.05 * 6 / (math.pi * n) ** 2 for n in range(1, 10_000)) < 0.05


def test_refusals_create_nothing_and_each_has_its_code(tmp_path):
    lab = make_phase1(tmp_path, problem={"baseline_commit": "f" * 40})
    submit(lab)
    hidden = lambda: [t for t in lab.sub.runs if t.startswith("H-")]  # noqa: E731
    cases = [
        ("not_found", dict(agent=PEER)),
        ("not_found", dict(approach="A-009")),
        ("invalid", dict(commit="a" * 40)),  # no trial ran it
        ("invalid", dict(commit="xyz")),
    ]
    for code, arguments in cases:
        assert nominate(lab, **arguments)["code"] == code, arguments
    lab.agent_states["student1-g1"] = "paused"
    assert nominate(lab)["code"] == "paused"
    lab.agent_states.clear()
    assert hidden() == [] and list((lab.tools.candidate_dir).glob("*/*")) == []
    assert nominate(lab)["ok"] is True
    again = nominate(lab)
    assert again["code"] == "invalid" and "already a candidate" in again["reason"]
    assert len(hidden()) == 8


def test_an_unagreed_approach_an_unset_delta_and_phase_two_are_refused(tmp_path):
    lab = make_phase1(
        tmp_path, problem={"baseline_commit": "f" * 40}, approach={"status": "proposed"}
    )
    assert nominate(lab)["code"] == "approach_not_agreed"
    lab = make_phase1(tmp_path / "b", problem={"baseline_commit": "f" * 40}, lab_changes={"acceptance": {"primary_score": {"name": "rel_l2"}}})  # fmt: skip
    submit(lab)
    refused = nominate(lab)
    assert refused["code"] == "invalid" and "delta" in refused["reason"]
    lab = make_phase1(tmp_path / "c", problem={"baseline_commit": "f" * 40}, lab_changes={"lab": {"instance": "test-lab", "site": "test", "phase": 2}, "evaluation": {"noise_run": {"template": "poisson", "steps": 100}}})  # fmt: skip
    submit(lab)
    assert nominate(lab)["code"] == "not_offered" and not [
        t for t in lab.sub.runs if t.startswith("H-")
    ]


def test_no_baseline_commit_is_refused_before_anything_is_created(tmp_path):
    lab = make_phase1(tmp_path)
    submit(lab)
    got = nominate(lab)
    assert got["code"] == "invalid" and "baseline" in got["reason"]
    assert not [t for t in lab.sub.runs if t.startswith("H-")]


def test_the_pool_and_the_site_budget_must_cover_two_k_hidden_trials(tmp_path):
    tight = make_phase1(tmp_path, problem={"baseline_commit": "f" * 40, "pool": {"node_hours_milli": 300, "trials": 50, "days": 7}})  # fmt: skip
    submit(tight)
    refused = nominate(tight)
    assert refused["code"] == "budget_problem" and not [
        t for t in tight.sub.runs if t.startswith("H-")
    ]
    few = make_phase1(tmp_path / "f", problem={"baseline_commit": "f" * 40, "pool": {"node_hours_milli": 9000, "trials": 8, "days": 7}})  # fmt: skip
    submit(few)  # one trial used: 7 left, 8 needed
    assert nominate(few)["code"] == "budget_problem"
    site = make_phase1(tmp_path / "s", problem={"baseline_commit": "f" * 40}, lab_changes={"budget": {**BIG_BUDGET, "project": {"test": 0.3}}})  # fmt: skip
    submit(site)
    assert nominate(site)["code"] == "budget_site"


def test_full_evals_exhausted(tmp_path):
    budget = {**BIG_BUDGET, "problem": {**BIG_BUDGET["problem"], "full_evals": 2}}
    lab = make_phase1(
        tmp_path, problem={"baseline_commit": "f" * 40}, lab_changes={"budget": budget}
    )
    submit(lab)
    candidate(lab, 1, commit="1" * 40)
    candidate(lab, 2, commit="2" * 40)
    got = nominate(lab)
    assert got["code"] == "full_evals_exhausted" and not [
        t for t in lab.sub.runs if t.startswith("H-")
    ]


def test_a_failed_second_arm_cancels_the_first_and_leaves_no_candidate(
    tmp_path, monkeypatch
):
    lab = make_phase1(tmp_path, problem={"baseline_commit": "f" * 40})
    submit(lab)
    real, calls = lab.sub.add_batch, []

    def flaky(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise OSError("disk full")
        return real(*args, **kwargs)

    monkeypatch.setattr(lab.sub, "add_batch", flaky)
    write_case_set(lab)
    with pytest.raises(OSError):
        lab.tools.nominate_candidate(
            lab.agent,
            lab.parse("nominate_candidate", approach="A-001", commit="e" * 40),
        )
    made = [t for t in lab.sub.runs if t.startswith("H-")]
    assert len(made) == 4 and {lab.sub.state(t) for t in made} == {"cancelled"}
    assert list(lab.tools.candidate_dir.glob("*/*")) == []
    assert lab.sub.reservations["C-P-001-01"]["released"] is True  # no slot stays held


def test_a_candidate_can_be_nominated_again_after_a_failed_nomination(
    tmp_path, monkeypatch
):
    lab = make_phase1(tmp_path, problem={"baseline_commit": "f" * 40})
    submit(lab)
    real, calls = lab.sub.add_batch, []

    def flaky(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise OSError("disk full")
        return real(*args, **kwargs)

    monkeypatch.setattr(lab.sub, "add_batch", flaky)
    write_case_set(lab)
    with pytest.raises(OSError):
        lab.tools.nominate_candidate(
            lab.agent,
            lab.parse("nominate_candidate", approach="A-001", commit="e" * 40),
        )
    got = nominate(lab)  # the same candidate id: the released reservation is made again
    held = lab.sub.reservations["C-P-001-01"]
    assert got["candidate"] == "C-P-001-01" and got["status"] == "under_evaluation"
    assert not held["released"] and lab.sub.holding("C-P-001-01")
    assert len(lab.sub.reserved_batch) == 2 and set(lab.sub.reserved_batch.values()) == {"C-P-001-01"}  # fmt: skip
    assert len(list(lab.tools.candidate_dir.glob("*/*.json"))) == 1


def test_nominating_reserves_one_job_slot_per_arm_and_tags_both_batches(tmp_path):
    lab = make_phase1(tmp_path, problem={"baseline_commit": "f" * 40})
    submit(lab)
    nominate(lab)
    held = lab.sub.reservations["C-P-001-01"]
    assert held["jobs"] == 2 and not held["released"] and lab.sub.holding("C-P-001-01")
    assert set(lab.sub.reserved_batch.values()) == {"C-P-001-01"}
    assert len(lab.sub.reserved_batch) == 2


def test_hidden_runs_go_to_the_hidden_server_and_cost_no_student_job(tmp_path):
    lab = make_phase1(tmp_path, problem={"baseline_commit": "f" * 40}, site_changes=ROOMY)  # the student's job and the candidate's two must fit the QOS limit  # fmt: skip
    submit(lab)
    nominate(lab)
    for _ in range(3):
        lab.sub.step()
    assert len(lab.hidden_api.experiments) >= 1 and all(r.student is None for t, r in lab.sub.runs.items() if t.startswith("H-"))  # fmt: skip


# ------------------------------------------------------------------------------- reruns


def end_run(lab, run, state="failed"):
    lab.sub.last[run] = {**lab.sub.last[run], "state": state}


def test_a_failed_hidden_seed_is_rerun_once_and_two_failures_make_it_not_judged(
    tmp_path,
):
    lab = make_phase1(tmp_path, problem={"baseline_commit": "f" * 40})
    submit(lab)
    nominate(lab)

    def record() -> Candidate:
        return Candidate.model_validate_json(
            next(lab.tools.candidate_dir.glob("*/*.json")).read_bytes()
        )

    failed = record().challenger_runs[2]
    lab.tools.step()
    assert record().seed_reruns == [] and record().verdict is None  # nothing failed yet
    end_run(lab, failed)
    lab.tools.step()
    assert record().seed_reruns == []  # the rerun waits until the arm's job has ended
    for t in record().challenger_runs:
        if t != failed:
            end_run(lab, t, "scored")
    lab.tools.step()
    lab.tools.step()  # idempotent
    rerun = record().seed_reruns
    assert len(rerun) == 1 and rerun[0].failed == failed
    retry = lab.sub.runs[rerun[0].retry]
    assert (
        retry.retry_of == failed
        and retry.kind == "full_eval"
        and retry.seed == 2
        and retry.commit == "e" * 40
    )
    assert (
        retry.approach == "A-001"
        and retry.problem == "P-001"
        and (lab.root / "trials" / retry.trial / "cases").exists()
    )
    assert record().verdict is None
    end_run(lab, retry.trial, "invalid")
    lab.tools.step()
    got = record()
    assert got.verdict == "not_judged" and "ended invalid" in got.not_judged_reason
    lab.tools.step()
    assert len(record().seed_reruns) == 1  # a settled candidate is left alone


def test_a_retry_made_elsewhere_is_recorded_not_repeated(tmp_path):
    lab = make_phase1(tmp_path, problem={"baseline_commit": "f" * 40})
    submit(lab)
    nominate(lab)
    c = Candidate.model_validate_json(
        next(lab.tools.candidate_dir.glob("*/*.json")).read_bytes()
    )
    failed = c.best_runs[0]
    end_run(lab, failed)
    other = lab.sub.add_batch("full_eval", template="poisson", overrides={}, seeds=[0], steps=100, commit="f" * 40, branch="main", problem="P-001", src=lab.cases, retry_of=[failed])[0]  # fmt: skip
    before = len(lab.sub.runs)
    lab.tools.step()
    after = Candidate.model_validate_json(
        next(lab.tools.candidate_dir.glob("*/*.json")).read_bytes()
    )
    assert [(s.failed, s.retry) for s in after.seed_reruns] == [
        (failed, other)
    ] and len(lab.sub.runs) == before


def test_run_records_of_hidden_arms_read_back_through_the_model(tmp_path):
    lab = make_phase1(tmp_path, problem={"baseline_commit": "f" * 40})
    submit(lab)
    nominate(lab)
    for t in [t for t in lab.sub.runs if t.startswith("H-")]:
        assert (
            read_state_json(
                lab.private / "state" / "runs" / t / "run.json", RunRecord
            ).kind
            == "full_eval"
        )


# ----------------------------------------------------------------- the walls of hidden batches (check of 15 Dec 2026)

HIDDEN_BATCH = dict(template="poisson", overrides={}, seeds=[0], steps=100, commit="e" * 40, branch="main", problem="P-001")  # fmt: skip


def test_batch_ids_of_visible_trials_do_not_count_hidden_batches(tmp_path):
    lab = make_phase1(tmp_path)
    [first] = submit(lab, seeds=(0,))
    lab.sub.move([first], "approved")  # so the next call cannot join its batch
    lab.sub.add_batch("full_eval", src=lab.cases, **HIDDEN_BATCH)
    [second] = submit(lab, seeds=(1,))
    seen = [
        lab.call(lab.agent, "get_trial", trial=t)["run"]["batch"]
        for t in (first, second)
    ]
    numbers = [int(b.split("-")[1]) for b in seen]
    assert numbers[1] - numbers[0] == 1, seen
    assert [lab.sub.runs[t].batch for t in lab.sub.runs if t.startswith("H-")] == [
        "HB-000001"
    ]


def test_batch_and_reservation_events_of_a_hidden_evaluation_are_class_hidden(tmp_path):
    from autoresearch.durable import read_jsonl
    from autoresearch.pings import Event, event_class

    lab = make_phase1(tmp_path)
    lab.sub.reserve("C-P-001-01", 1, 600)
    lab.sub.add_batch(
        "full_eval", src=lab.cases, reservation="C-P-001-01", **HIDDEN_BATCH
    )
    lab.sub.release("C-P-001-01")
    events = [Event.model_validate(e) for e in read_jsonl(lab.sub.events.path)]
    about = [e for e in events if e.event.startswith("trial.reserv")]
    assert {e.event for e in about} == {
        "trial.reservation",
        "trial.reserved",
        "trial.reservation_released",
    }
    assert all(event_class(e) == "hidden" for e in about)
    assert all(
        e.data.get("hidden") is True for e in about
    )  # marked by the emitter, not only found by the id search


def test_every_event_of_a_hidden_batch_is_marked_and_the_journal_replays_with_the_mark(
    tmp_path,
):
    from autoresearch.durable import read_jsonl
    from autoresearch.pings import Event, event_class

    lab = make_phase1(tmp_path)
    lab.sub.reserve("C-P-001-01", 1, 600)
    lab.sub.add_batch(
        "full_eval", src=lab.cases, reservation="C-P-001-01", **HIDDEN_BATCH
    )
    lab.sub.step()
    lab.hidden_api.set("e1", "running", slurm_job_id="42", slurm_state="RUNNING")
    lab.sub.step()
    lab.hidden_api.set(
        "e1",
        "completed",
        slurm_job_id="42",
        slurm_state="COMPLETED",
        slurm_elapsed_s=60,
        slurm_nodes=1,
    )
    lab.sub.step()
    events = [Event.model_validate(e) for e in read_jsonl(lab.sub.events.path)]
    by_name = {e.event: e for e in events if e.subject.startswith(("HB-", "C-"))}
    assert {"trial.reservation", "trial.reserved", "trial.submit_intent", "trial.experiment", "trial.batch_ended"} <= set(by_name)  # fmt: skip
    assert all(
        e.data.get("hidden") is True and event_class(e) == "hidden"
        for e in by_name.values()
    )
    again = (
        lab.reopen()
    )  # replay accepts the extra key and does not copy it into the state
    assert (
        again.experiment == lab.sub.experiment
        and again.reservations == lab.sub.reservations
    )
    assert again.reserved_batch == lab.sub.reserved_batch == {"HB-000001": "C-P-001-01"}
    assert (
        "hidden" not in again.experiment["HB-000001"]
        and again.experiment["HB-000001"]["ended"]
    )


def test_a_journal_with_old_b_ids_for_hidden_batches_still_loads(tmp_path):
    from autoresearch.durable import read_jsonl

    lab = make_phase1(tmp_path)
    lab.sub.reserve("C-P-001-01", 1, 600)
    lab.sub.add_batch(
        "full_eval", src=lab.cases, reservation="C-P-001-01", **HIDDEN_BATCH
    )
    lab.sub.step()
    for path in (lab.private / "state" / "runs").glob(
        "H-*/run.json"
    ):  # a lab made before HB- ids
        path.write_text(path.read_text().replace("HB-000001", "B-000001"))
    old = [{**e, "subject": e["subject"].replace("HB-", "B-"), "data": {k: v for k, v in e.get("data", {}).items() if k != "hidden"}} for e in read_jsonl(lab.sub.events.path)]  # fmt: skip
    lab.sub.events.path.write_text("".join(json.dumps(e) + "\n" for e in old))
    again = lab.reopen()
    assert {r.batch for t, r in again.runs.items() if t.startswith("H-")} == {
        "B-000001"
    }
    assert (
        again.reserved_batch == {"B-000001": "C-P-001-01"}
        and "B-000001" in again.experiment
    )
    lab.sub = again
    [visible] = submit(lab, seeds=(0,))
    assert (
        again.runs[visible].batch == "B-000002"
    )  # the old hidden batch keeps its place in the one old sequence
    [later] = again.add_batch("full_eval", src=lab.cases, **HIDDEN_BATCH)
    assert again.runs[later].batch == "HB-000001"


def test_a_visible_trial_never_shows_an_hb_id(tmp_path):
    lab = make_phase1(tmp_path)
    lab.sub.add_batch("full_eval", src=lab.cases, **HIDDEN_BATCH)
    ids = submit(lab, seeds=(0, 1))
    shown = json.dumps([lab.call(lab.agent, "get_trial", trial=t) for t in ids])
    assert "HB-" not in shown and "B-000001" in shown


def test_review_tool_call_markup_check_lets_a_dolfin_parameters_file_through():
    """Adversarial review of D-212: legacy FEniCS/DOLFIN parameter files are XML of ``<parameter key=... value=.../>``
    lines, so a PDE report or note quoting one is legitimate text, not merged tool-call arguments."""
    from autoresearch.lab_tools import TOOL_CALL_TEXT

    assert not re.search(
        TOOL_CALL_TEXT,
        json.dumps('<parameter key="linear_solver" type="string" value="gmres"/>'),
    )


def test_review_tool_call_markup_check_catches_a_close_tag_named_after_the_argument(
    tmp_path,
):
    """Adversarial review of D-212: AU-034's merge began with ``</config_check>`` (the argument's own name); a merge that
    then opens the next argument by its name carries no ``<parameter`` and must still be refused."""
    lab = make_phase1(tmp_path)
    got = lab.call(lab.agent, "get_trial", trial="T-000001</trial>\n<other>1</other>")
    assert got["code"] == "invalid" and "'</trial>'" in got["reason"]
