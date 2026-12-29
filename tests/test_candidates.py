"""Candidates and the hidden evaluation (Track A, gaps G1 to G10, G41 and G43 of ``docs/notes/plans/phase1_completion.md``).

A made-up lab: two hidden cases, ``k`` seeds, a fake the_lab.api for each server and a fake rread child
whose ``score`` writes the score records a test crafts (``tests/fakes/crafted_child.py``). Nothing of the
private test lab is used. ``advance`` plays the part of Slurm and the job script: it makes every hidden job
run and end, with the exit codes and the scores a test gives.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import signal
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from autoresearch import pings, rread, scoring
from autoresearch.lab_tools import Refusal
from autoresearch.pings import Event
from autoresearch.records import (
    Approach,
    Candidate,
    Intent,
    Problem,
    append_decision,
    read_decisions,
    write_record,
)
from autoresearch.submission import CancelTrial
from autoresearch.trial import utc_now
from autoresearch.trial_tools import Reference, round_to

from helpers import (
    BIG_BUDGET,
    ROOMY,
    SUBMISSION_LAB,
    Clock,
    make_phase1,
    orphans_go_to_init,
    submit,
    wait_for,
    write_case_set,
    write_file,
)

FAKES = Path(__file__).parent / "fakes"
CASES = {
    "c1": {"problem.case": "c1"},
    "c2": {"problem.case": "c2"},
}  # case name -> Hydra overrides
CASE_FACTOR = {"c1": 1.0, "c2": 1.3}
SEED_FACTOR = (1.0, 1.1, 0.9, 1.05)  # seed to seed spread, so the rule sees variation
CHALLENGER, BEST = "e" * 40, "f" * 40
K = 3


@pytest.fixture(autouse=True)
def crafted_child(monkeypatch):
    """Score with ``tests/fakes/crafted_child.py``: it writes the record in ``<trial>/fake_score.json``."""
    monkeypatch.setattr(
        rread,
        "CHILD",
        [sys.executable, "-I", str(FAKES / "crafted_child.py"), str(rread.ROOT)],
    )


def make_lab(
    tmp_path,
    k=K,
    cases=None,
    delta=0.05,
    evaluation=None,
    jobs=None,
    lab_changes=None,
    **kwargs,
):
    """A lab with its case set written and one visible trial that ran commit ``e`` x 40 (what a nomination needs)."""
    changes = {
        "budget": BIG_BUDGET,
        "acceptance": {"primary_score": {"name": "rel_l2"}, "delta": delta, "alpha": 0.05, "seeds": k},
        **({"evaluation": evaluation} if evaluation else {}),
        **({"jobs": jobs} if jobs else {}),
        **(lab_changes or {}),
    }  # fmt: skip
    lab = make_phase1(tmp_path, problem={"baseline_commit": BEST}, site_changes=ROOMY, lab_changes=changes, **kwargs)  # fmt: skip
    write_case_set(lab, CASES if cases is None else cases)
    submit(lab)
    return lab


def nominate(lab, **arguments):
    return lab.call(
        lab.agent,
        "nominate_candidate",
        approach="A-001",
        commit=CHALLENGER,
        **arguments,
    )


def record(lab) -> Candidate:
    return Candidate.model_validate_json(
        next(lab.tools.candidate_dir.glob("*/*.json")).read_bytes()
    )


def hidden_runs(lab) -> list[str]:
    return [t for t in lab.sub.runs if t.startswith("H-")]


def case_of(lab, trial) -> str:
    return dict(o.split("=") for o in lab.sub.runs[trial].overrides)["problem.case"]


def scores(challenger=0.5, best=1.0, base=0.1):
    """A ``grade`` function: the score of a run is ``base`` x its case x its seed x the factor of its arm."""

    def grade(lab, trial):
        run, case = lab.sub.runs[trial], case_of(lab, trial)
        value = (
            base
            * CASE_FACTOR[case]
            * SEED_FACTOR[run.seed]
            * (challenger if run.commit == CHALLENGER else best)
        )
        return {"status": "ok", "cases": {case: {"rel_l2": value}}}

    return grade


def advance(lab, grade, code=lambda lab, trial: 0, settle=True):
    """Play Slurm for every hidden run that waits for its job: run it, end it, and (with ``settle``) let the scorer finish.

    ``grade(lab, trial)`` is the crafted ``fake_score.json`` of a run and ``code(lab, trial)`` its exit code.
    """
    lab.sub.step()
    waiting = {}
    for batch, trials in lab.sub.batches().items():
        todo = [
            t
            for t in trials
            if t.startswith("H-") and lab.sub.state(t) in ("approved", "queued")
        ]
        if (
            todo
            and batch in lab.sub.experiment
            and not lab.sub.experiment[batch]["ended"]
        ):
            waiting[lab.sub.experiment[batch]["label"]] = todo
    for label in waiting:
        lab.hidden_api.set(
            label, "running", slurm_job_id=f"7{label[1:]}", slurm_state="RUNNING"
        )
    lab.sub.step()
    for trials in waiting.values():
        for t in trials:
            write_file(lab, t, "started")
            write_file(lab, t, "exit", exit_code=code(lab, t))
            (lab.root / "trials" / t / "fake_score.json").write_text(
                json.dumps(grade(lab, t))
            )
    lab.sub.step()
    for _ in range(400 if settle else 0):
        if all(
            lab.sub.state(t) in ("scored", "failed", "invalid", "cancelled")
            for t in hidden_runs(lab)
        ):
            break
        lab.sub.step()
        time.sleep(0.05)


def verdict_of(lab) -> str | None:
    lab.tools.step()
    return record(lab).verdict


def acceptance_decisions(lab):
    return [d for d in read_decisions(lab.decisions.path) if d.kind == "acceptance"]


# ------------------------------------------------------------------------ G4: the verdict


@pytest.mark.parametrize(
    ("challenger", "expected"), [(0.5, "accepted"), (1.0, "rejected")]
)
def test_a_nomination_reaches_accepted_or_rejected_and_writes_one_acceptance_decision(
    tmp_path, challenger, expected
):
    lab = make_lab(tmp_path)
    nominate(lab)
    assert len(hidden_runs(lab)) == 2 * len(CASES) * K
    advance(lab, scores(challenger=challenger))
    assert verdict_of(lab) == expected
    lab.tools.step()
    lab.tools.step()  # idempotent
    [decision] = acceptance_decisions(lab)
    got = record(lab)
    assert decision.by == "lab_manager" and decision.target == got.id
    assert decision.value["verdict"] == expected
    assert decision.value["rounded_full_score"] == got.rounded_full_score
    assert (
        got.test == "welch" and got.rule_commit == "c" * 40
    )  # the head of the private repository (lab.yaml), not its evaluator's version (D-185) and got.evaluated_at
    assert lab.sub.reservations[got.id]["released"]  # the slots are free again
    assert not lab.sub.holding(got.id)
    # the leaderboard shows the released verdict
    row = lab.call(lab.agent, "leaderboard", problem="P-001")["candidates"][0]
    assert row["status"] == expected and row["full_rounded"] == got.rounded_full_score
    # D-221: the released verdict comes with a reason built from values agents may see (no reference in Phase 1)
    [released] = [e for x in lab.events.path.read_text().splitlines() if (e := Event.model_validate_json(x)).event == "verdict.released"]  # fmt: skip
    shown = "shown" if expected == "accepted" else "not shown"
    assert released.summary == f"the verdict of {got.id} is released: {expected} ({shown}: a gain above delta 0.05 over a rerun of the reference at level {got.level:.3g}; mean log score rounded to delta: {got.rounded_full_score})"  # fmt: skip
    assert not [
        v for v in (got.statistic, got.bound) if v and f"{v:.3g}" in released.summary
    ]  # nothing but the shown values (a rejected test may have 0.0)
    assert "H-" not in released.summary and len(released.summary) < 200


def test_a_released_verdict_names_its_reference_and_stays_within_the_summary_limit_for_the_longest_ids(
    tmp_path,
):
    """D-221: ``compared_with`` is named; a reference id of 6 digits and a delta of 6 significant digits leave the summary whole, with room for the candidate's own id at 6 digits too."""
    lab = make_lab(tmp_path, delta=0.0123457)
    nominate(lab)
    path = next(lab.tools.candidate_dir.glob("*/*.json"))
    c = record(lab)
    c.compared_with = "C-P-999999-999999"
    path.write_text(c.model_dump_json())
    advance(
        lab, scores(challenger=1.02)
    )  # worse than the best: a rejected test with a statistic and a bound that are not 0
    assert verdict_of(lab) == "rejected"
    got = record(lab)
    [released] = [e for x in lab.events.path.read_text().splitlines() if (e := Event.model_validate_json(x)).event == "verdict.released"]  # fmt: skip
    assert got.statistic and got.bound and not [v for v in (got.statistic, got.bound) if f"{v:.3g}" in released.summary]  # fmt: skip
    assert (
        "a gain above delta 0.0123457 over a rerun of C-P-999999-999999 at level"
        in released.summary
    )
    assert (
        not released.summary.endswith("...")
        and len(released.summary) + len("C-P-999999-999999") - len(got.id) <= 200
    )  # ``emit`` cuts a longer one, with ``...``


def test_a_challenger_score_that_is_not_a_number_makes_it_not_judged_without_a_rerun(
    tmp_path,
):
    lab = make_lab(tmp_path)
    nominate(lab)

    advance(lab, nan_challenger)
    assert verdict_of(lab) == "not_judged"
    assert (
        "finite" in record(lab).not_judged_reason
        or "positive" in record(lab).not_judged_reason
    )
    assert len(hidden_runs(lab)) == 2 * len(CASES) * K and record(lab).seed_reruns == []
    [decision] = acceptance_decisions(lab)
    assert decision.value == {"verdict": "not_judged", "rounded_full_score": None}


def test_a_challenger_run_that_fails_through_its_own_code_ends_the_test_at_once(
    tmp_path,
):
    lab = make_lab(tmp_path)
    nominate(lab)
    lab.sub.step()
    own = record(lab).challenger_runs[1]
    lab.sub.last[own] = {
        **lab.sub.last[own],
        "state": "invalid",
    }  # the scorer called it invalid: nothing else has run yet
    assert verdict_of(lab) == "not_judged"
    got = record(lab)
    assert "challenger" in got.not_judged_reason and got.seed_reruns == []
    assert len(hidden_runs(lab)) == 2 * len(CASES) * K  # nothing was rerun
    others = [t for t in hidden_runs(lab) if t != own]
    assert {lab.sub.state(t) for t in others} <= {"cancelled", "pending"} and any(lab.sub.state(t) == "cancelled" for t in others)  # fmt: skip
    assert [d.value["verdict"] for d in acceptance_decisions(lab)] == ["not_judged"]


def test_a_challenger_run_that_fails_by_its_exit_code_ends_the_test_at_once_after_the_jobs(
    tmp_path,
):
    lab = make_lab(tmp_path)
    nominate(lab)
    bad = {}

    def code(lab, trial):
        bad.setdefault("t", record(lab).challenger_runs[0])
        return 1 if trial == bad["t"] else 0

    advance(lab, scores(), code=code)
    assert lab.sub.last[bad["t"]]["failure"] == "nonzero_exit"
    assert verdict_of(lab) == "not_judged" and record(lab).seed_reruns == []
    assert len(hidden_runs(lab)) == 2 * len(CASES) * K


def test_a_current_best_failure_is_rerun_once_and_both_arms_have_equal_seeds_at_the_verdict(
    tmp_path,
):
    lab = make_lab(tmp_path)
    nominate(lab)
    failed = record(lab).best_runs[2]
    advance(lab, scores(), code=lambda lab, t: 1 if t == failed else 0)
    assert lab.sub.state(failed) == "failed"
    lab.tools.step()
    lab.tools.step()
    got = record(lab)
    assert got.verdict is None and [s.failed for s in got.seed_reruns] == [
        failed
    ]  # one rerun, no verdict yet
    retry = lab.sub.runs[got.seed_reruns[0].retry]
    assert (
        retry.retry_of == failed
        and retry.commit == BEST
        and retry.seed == lab.sub.runs[failed].seed
    )
    assert case_of(lab, retry.trial) == case_of(lab, failed)  # the same case
    assert len(hidden_runs(lab)) == 2 * len(CASES) * K + 1
    advance(lab, scores())
    assert verdict_of(lab) == "accepted"
    assert len(acceptance_decisions(lab)) == 1
    assert len(hidden_runs(lab)) == 2 * len(CASES) * K + 1  # never a second rerun


def test_a_rerun_that_fails_again_makes_it_not_judged(tmp_path):
    lab = make_lab(tmp_path)
    nominate(lab)
    failed = record(lab).best_runs[0]
    advance(lab, scores(), code=lambda lab, t: 1 if t == failed else 0)
    lab.tools.step()
    retry = record(lab).seed_reruns[0].retry
    advance(lab, scores(), code=lambda lab, t: 1)  # the rerun fails too
    assert verdict_of(lab) == "not_judged" and "rerun" in record(lab).not_judged_reason
    assert len(hidden_runs(lab)) == 2 * len(CASES) * K + 1 and lab.sub.state(retry) == "failed"  # fmt: skip


def test_a_verdict_is_never_given_with_unequal_seed_counts(tmp_path):
    """The challenger has one seed fewer (a run missing from its list): the rule refuses, the candidate is not judged."""
    lab = make_lab(tmp_path)
    nominate(lab)
    advance(lab, scores())
    path = next(lab.tools.candidate_dir.glob("*/*.json"))
    c = record(lab)
    c.challenger_runs = c.challenger_runs[:-1]  # 5 of 6 runs: a ragged grid
    path.write_text(c.model_dump_json())
    assert verdict_of(lab) == "not_judged"
    assert acceptance_decisions(lab)[0].value["verdict"] == "not_judged"


# --------------------------------------------------------- G4: when the verdict is released


def test_a_verdict_is_released_at_the_release_time_and_not_before(tmp_path):
    clock = Clock(
        datetime(2026, 12, 15, 10, 30, tzinfo=UTC)
    )  # 02:30 in Los Angeles; releases are at 02:00, 03:00, ...
    lab = make_lab(tmp_path, clock=clock, evaluation={"verdict_release_minutes": 60})
    nominate(lab)
    advance(lab, scores())
    assert verdict_of(lab) == "accepted"
    lab.tools.step()
    assert (
        acceptance_decisions(lab) == []
        and not lab.sub.reservations[record(lab).id]["released"]
    )
    row = lab.call(lab.agent, "leaderboard", problem="P-001")["candidates"][0]
    assert row["status"] == "under_evaluation" and row["full_rounded"] is None
    clock.advance(minutes=31)  # 03:01: the 03:00 release time has passed
    lab.tools.step()
    lab.tools.step()
    [decision] = acceptance_decisions(lab)
    assert (
        decision.value["verdict"] == "accepted"
        and lab.sub.reservations[record(lab).id]["released"]
    )


def test_a_student_may_stop_while_its_candidate_is_evaluated_and_the_release_wakes_it(
    tmp_path,
):
    """D-085: the live lab's student1 nominated C-P-001-01 and was blocked at Stop 8 times while it waited."""
    clock = Clock(datetime(2026, 12, 15, 10, 30, tzinfo=UTC))
    lab = make_lab(tmp_path, clock=clock, evaluation={"verdict_release_minutes": 60})
    nominate(lab)
    advance(lab, scores())
    lab.tools.step()  # judged, not yet released
    assert lab.view.evaluating(lab.agent.lab_id) and not lab.view.evaluating(
        "student2-g1"
    )  # also keeps agent.idle quiet (D-113)
    assert lab.view.stop(lab.agent)["decision"] == "allow"

    def events_of(lab):
        return [Event.model_validate_json(x) for x in lab.events.path.read_text().splitlines()]  # fmt: skip

    assert not [e for e in events_of(lab) if e.event == "verdict.released"]
    clock.advance(minutes=31)
    lab.tools.step()
    [released] = [e for e in events_of(lab) if e.event == "verdict.released"]
    assert released.subject == record(lab).id and released.data == {
        "agent": lab.agent.lab_id
    }
    assert "accepted" in released.summary
    assert not lab.view.evaluating(lab.agent.lab_id)


def nan_challenger(lab, trial):
    """A ``grade`` whose challenger scores are not numbers, so the lab cannot judge the candidate (``not_judged``)."""
    out = scores()(lab, trial)
    if lab.sub.runs[trial].commit == CHALLENGER:
        out["cases"][case_of(lab, trial)]["rel_l2"] = float("nan")
    return out


def test_a_not_judged_commit_may_be_nominated_again_and_its_evaluation_runs_on_its_own(
    tmp_path,
):
    """D-090: the live run of 18 Dec 2026 held student1 for 13 hours after C-P-001-01 came back ``not_judged``."""
    lab = make_lab(tmp_path)
    first = nominate(lab)["candidate"]
    advance(lab, nan_challenger)
    assert verdict_of(lab) == "not_judged"
    [released] = [e for x in lab.events.path.read_text().splitlines() if (e := Event.model_validate_json(x)).event == "verdict.released"]  # fmt: skip
    assert released.summary == f"the verdict of {first} is released: not_judged. It ended without a judgment, from the lab or the commit; no agent is given the reason. The same commit may be nominated once more."  # fmt: skip
    old_runs = set(hidden_runs(lab))
    for (
        batch,
        e,
    ) in lab.sub.experiment.items():  # Slurm ends the first candidate's jobs, so their slots are free (the harness's ``advance`` leaves them running)
        if batch.startswith("HB-"):
            lab.hidden_api.set(e["label"], "completed", slurm_job_id="9", slurm_state="COMPLETED", slurm_elapsed_s=60, slurm_nodes=1)  # fmt: skip
    lab.sub.step()
    again = nominate(lab)
    assert again["ok"] is True and again["candidate"] != first and again["number"] == 2 and again["candidate"] == "C-P-001-02"  # fmt: skip
    new_runs = set(hidden_runs(lab)) - old_runs
    assert len(new_runs) == 2 * len(CASES) * K
    advance(lab, scores())
    lab.tools.step()
    by_id = {c.id: c for c in lab.tools.candidates("P-001")}
    assert [by_id[i].verdict for i in sorted(by_id)] == ["not_judged", "accepted"]
    assert (
        set(by_id["C-P-001-02"].challenger_runs + by_id["C-P-001-02"].best_runs)
        == new_runs
    )
    assert not set(by_id[first].challenger_runs) & new_runs and by_id["C-P-001-02"].level < by_id[first].level  # fmt: skip
    rows = lab.call(lab.agent, "leaderboard", problem="P-001")["candidates"]
    assert {r["candidate"]: r["status"] for r in rows} == {first: "not_judged", "C-P-001-02": "accepted"}  # fmt: skip
    assert rows[0]["candidate"] == "C-P-001-02" and rows[1]["full_rounded"] is None
    assert (
        nominate(lab)["code"] == "invalid"
    )  # now an accepted candidate holds the commit


def test_a_commit_may_be_nominated_once_more_and_no_further_after_two_not_judged(
    tmp_path,
):
    """D-090: one commit that fails by its own code must not use up the problem's full evaluations, which every student shares."""
    lab = make_lab(tmp_path)
    crash = lambda lab, trial: 1 if lab.sub.runs[trial].commit == CHALLENGER else 0  # noqa: E731
    for number in (1, 2):
        for (
            batch,
            e,
        ) in lab.sub.experiment.items():  # Slurm ends the earlier jobs (the harness's ``advance`` leaves them running)
            if batch.startswith("HB-") and not e["ended"]:
                lab.hidden_api.set(e["label"], "completed", slurm_job_id="9", slurm_state="COMPLETED", slurm_elapsed_s=60, slurm_nodes=1)  # fmt: skip
        lab.sub.step()
        assert nominate(lab)["number"] == number
        advance(lab, scores(), code=crash)
        assert verdict_of(lab) == "not_judged"
    summaries = [e.summary for x in lab.events.path.read_text().splitlines() if (e := Event.model_validate_json(x)).event == "verdict.released"]  # fmt: skip
    assert (
        "once more" in summaries[0] and "once more" not in summaries[1]
    )  # the second verdict does not invite a third try
    third = nominate(lab)
    assert third["code"] == "invalid" and "nominated twice" in third["reason"]
    assert len(lab.tools.candidates("P-001")) == 2


@pytest.mark.parametrize("challenger", [0.5, 1.0])
def test_a_commit_with_an_accepted_or_rejected_candidate_cannot_be_nominated_again(
    tmp_path, challenger
):
    lab = make_lab(tmp_path)
    nominate(lab)
    advance(lab, scores(challenger=challenger))
    assert verdict_of(lab) in ("accepted", "rejected")
    again = nominate(lab)
    assert again["code"] == "invalid" and "already a candidate" in again["reason"]


def test_a_not_judged_verdict_that_is_not_released_yet_does_not_free_the_commit(
    tmp_path,
):
    """A different answer before the release would show the verdict, and when the hidden runs ended, early (D-090)."""
    clock = Clock(datetime(2026, 12, 15, 10, 30, tzinfo=UTC))
    lab = make_lab(tmp_path, clock=clock, evaluation={"verdict_release_minutes": 60})
    nominate(lab)
    advance(lab, nan_challenger)
    assert verdict_of(lab) == "not_judged" and not acceptance_decisions(lab)
    assert nominate(lab)["code"] == "invalid"
    clock.advance(minutes=31)
    lab.tools.step()
    assert nominate(lab)["ok"] is True


# ----------------------------------------------------------------------------- G9: rounding


@pytest.mark.parametrize(("score", "bin"), [(0.01, -4.6), (0.02, -3.9)])
def test_the_mean_log_score_is_rounded_so_1e_2_and_2e_2_fall_in_different_bins_at_delta_0_1(
    tmp_path, score, bin
):
    lab = make_lab(tmp_path, delta=0.1)
    nominate(lab)
    advance(
        lab, scores(challenger=score * 10, best=1.0, base=0.1)
    )  # case factors 1.0 and 1.3 are removed below
    verdict_of(lab)
    got = record(lab).rounded_full_score
    mean_log = sum(math.log(score * 10 * 0.1 * CASE_FACTOR[c] * s) for c in CASES for s in SEED_FACTOR[:K]) / (len(CASES) * K)  # fmt: skip
    assert got == pytest.approx(round_to(mean_log, 0.1)) and got == pytest.approx(
        0.1 * round(mean_log / 0.1)
    )
    assert (
        abs(got - bin) < 0.11
    )  # 1e-2 and 2e-2 are in the bins around -4.6 and -3.9, not one bin


def test_a_score_of_1e_2_and_one_of_2e_2_do_not_share_a_bin_at_delta_0_1():
    assert round_to(math.log(0.01), 0.1) != round_to(math.log(0.02), 0.1)


# ------------------------------------------------------------- G2, G3: references and the scorer


def test_no_refs_file_reaches_a_trial_folder(tmp_path):
    lab = make_lab(tmp_path)
    nominate(lab)
    advance(lab, scores())
    verdict_of(lab)
    found = [
        p
        for t in hidden_runs(lab)
        for p in (lab.root / "trials" / t).rglob("*")
        if p.is_file()
    ]
    assert found and not [p for p in found if "SECRET-REF" in p.read_text(errors="ignore") or p.name == "ref.txt" or "refs" in p.parts]  # fmt: skip
    assert all((lab.root / "trials" / t / "cases" / case_of(lab, t) / "input.txt").exists() for t in hidden_runs(lab))  # fmt: skip
    assert not (
        lab.root / "trials" / hidden_runs(lab)[0] / "cases" / "cases.yaml"
    ).exists()  # the table of cases stays the lab's


def test_hidden_runs_are_scored_with_the_private_evaluator_and_the_case_sets_refs(
    tmp_path,
):
    lab = make_lab(tmp_path)
    nominate(lab)
    advance(lab, scores())
    trial = hidden_runs(lab)[0]
    request = json.loads(
        (lab.root / "trials" / trial / "fake_score_request.json").read_text()
    )
    kwargs = request["kwargs"]
    version = "a" * 40 + "-" + "b" * 40 + "-" + hashlib.sha256(b"evaluator/full_eval.py").hexdigest()[:8]  # the commits, then the setting that picks the evaluator file (D-185)  # fmt: skip
    assert kwargs["version"] == version
    assert kwargs["evaluator"] == "evaluator/full_eval.py"
    refs = "hidden/sel-v1/refs"
    assert kwargs["refs_src"] == str(Path(kwargs["eval_src"]) / refs)  # staged from the private commit with the evaluator, not read from the live folder (D-185)  # fmt: skip
    assert kwargs["eval_src"].endswith(version)
    assert request["private"] == [str(lab.private), "b" * 40, refs]
    visible = (
        lab.sub.runs
    )  # a visible trial is scored with the working evaluator and no refs
    [v] = [t for t in visible if t.startswith("T-")]
    lab.sub.last[v] = {**lab.sub.last[v], "state": "finished"}
    write_file(lab, v, "started")
    for _ in range(100):
        lab.sub.step()
        if (lab.root / "trials" / v / "fake_score_request.json").exists():
            break
        time.sleep(0.1)  # the fake child answers when a loaded machine lets it
    plain = json.loads(
        (lab.root / "trials" / v / "fake_score_request.json").read_text()
    )
    assert plain["kwargs"]["refs_src"] is None and plain["private"] is None and plain["kwargs"]["version"] == "a" * 40  # fmt: skip


def test_a_case_set_that_lacks_a_part_is_refused_and_nothing_is_made(tmp_path):
    lab = make_lab(tmp_path)
    for part in ("refs", "inputs", "cases.yaml"):
        target = lab.cases / part
        hidden = target.with_name(part + ".away")
        target.rename(hidden)
        assert nominate(lab)["code"] == "invalid"
        hidden.rename(target)
    assert hidden_runs(lab) == [] and not list(lab.tools.candidate_dir.glob("*/*.json"))
    assert nominate(lab)["ok"]


# ---------------------------------------------------------------------- G5: a pair with a refused job


def pair_in_slurm(lab):
    lab.sub.step()  # the pair is filled and both jobs go to the hidden server
    return lab.hidden_api


def test_a_job_that_slurm_sends_back_makes_the_lab_cancel_the_other_job_of_the_pair(
    tmp_path,
):
    lab = make_lab(tmp_path)
    nominate(lab)
    api = pair_in_slurm(lab)
    assert sorted(api.experiments) == ["e1", "e2"]
    api.set("e2", "failed", error="slurm submit failed: sbatch: error: Batch job submission failed: QOSMaxSubmitJobPerUserLimit")  # fmt: skip
    lab.sub.step()
    assert api.cancelled == ["e1"]
    first = [t for t in hidden_runs(lab) if lab.sub.batches()[lab.sub.runs[t].batch] and lab.sub.state(t) == "pending"]  # fmt: skip
    assert len(first) == 2 * len(CASES) * K and all(lab.sub.last[t]["waiting_for"] for t in first)  # fmt: skip
    assert not lab.sub.reservations[record(lab).id][
        "released"
    ]  # both jobs wait under the reservation again
    batch_events = [e for e in map(json.loads, lab.events.path.read_text().splitlines()) if e["event"] == "trial.batch_ended"]  # fmt: skip
    assert batch_events and all(e["data"].get("hidden") for e in batch_events)


def test_a_job_the_server_refuses_outright_is_rerun_as_one_job_and_the_accepted_job_is_cancelled_once_so_both_go_together(
    tmp_path,
):
    """Spec Sec. 4, rule 6: "If one job of the pair is accepted and the other's submission fails or goes back to
    ``pending``, ``serve`` cancels the accepted one ... and both wait again under the same reservation." The refused
    runs are ``failed`` (they cannot go again), so their rerun (one job, however many runs) is the second member."""
    lab = make_lab(tmp_path)
    nominate(lab)
    real, made = lab.hidden_api.client.post, []

    def refuse_second(url, **kwargs):
        made.append(url)
        if url.endswith("/experiments") and len(made) == 2:
            lab.hidden_api.fail_next = 400
        return real(url, **kwargs)

    lab.hidden_api.client.post = refuse_second
    lab.sub.step()
    lab.sub.step()
    assert (
        lab.hidden_api.cancelled == []
    )  # nothing is pending yet: the refused runs are failed
    failed = [t for t in hidden_runs(lab) if lab.sub.state(t) == "failed"]
    assert len(failed) == len(CASES) * K and {
        lab.sub.last[t]["failure"] for t in failed
    } == {"submit_error"}
    lab.tools.step()
    reruns = record(lab).seed_reruns
    assert sorted(r.failed for r in reruns) == sorted(
        failed
    )  # each failed run is rerun once
    assert (
        len({lab.sub.runs[r.retry].batch for r in reruns}) == 1
    )  # six runs, at most four to a job: one job, in turns
    lab.sub.step()
    assert lab.hidden_api.cancelled == ["e1"]  # the accepted job, once
    lab.sub.step()
    lab.sub.step()
    assert lab.hidden_api.cancelled == ["e1"] and sorted(lab.hidden_api.experiments) == ["e1", "e2", "e3"]  # both relaunched, nothing cancelled again  # fmt: skip
    assert all(lab.sub.state(t) == "approved" for t in hidden_runs(lab) if lab.sub.state(t) != "failed")  # fmt: skip


def test_a_cancel_the_server_does_not_confirm_is_tried_again_at_the_next_step(tmp_path):
    lab = make_lab(tmp_path)
    nominate(lab)
    api = pair_in_slurm(lab)
    api.set("e2", "failed", error="slurm submit failed: sbatch: error: Batch job submission failed: QOSMaxSubmitJobPerUserLimit")  # fmt: skip
    real, answers = api.client.post, [502]

    def post(url, **kwargs):
        if url.endswith("/cancel") and answers:
            return httpx.Response(answers.pop(), json={"detail": "scancel failed"}, request=httpx.Request("POST", url))  # fmt: skip
        return real(url, **kwargs)

    api.client.post = post
    lab.sub.step()
    assert (
        api.cancelled == []
    )  # the answer was 502: the job may still run, nothing is claimed
    lab.sub.step()
    assert api.cancelled == ["e1"]


LIMIT = "slurm submit failed: sbatch: error: Batch job submission failed: QOSMaxSubmitJobPerUserLimit"


def test_a_job_that_runs_in_slurm_but_has_written_no_started_file_yet_is_not_cancelled_for_its_pair(
    tmp_path,
):
    """``cancel_unpaired`` decided "not started" from the lab's state (``queued``), so a job that Slurm had just started
    was cancelled and its trials relaunched in the same folders. It now reads the experiment from the_lab.api first
    and leaves a job whose status is ``running`` alone."""
    lab = make_lab(tmp_path)
    nominate(lab)
    api = pair_in_slurm(lab)
    api.set(
        "e1", "running", slurm_job_id="71", slurm_state="RUNNING"
    )  # running in Slurm; the lab has seen no file yet
    api.set("e2", "failed", error=LIMIT)
    lab.sub.step()
    lab.sub.step()
    assert api.cancelled == [] and {lab.sub.state(t) for t in hidden_runs(lab) if lab.sub.runs[t].batch == lab.sub.runs[record(lab).challenger_runs[0]].batch} == {"queued"}  # fmt: skip


def test_a_cancelled_job_leaves_no_stale_file_for_its_relaunch_in_the_same_folders(
    tmp_path, monkeypatch
):
    """A job cancelled for its pair goes again in the same trial folders: an ``exit`` or ``started`` file left by a job that
    ran in the moment before the cancel would settle the relaunch at once, so they are removed."""
    lab = make_lab(tmp_path)
    nominate(lab)
    api = pair_in_slurm(lab)
    first = [t for t in hidden_runs(lab) if lab.sub.runs[t].batch == lab.sub.runs[record(lab).challenger_runs[0]].batch]  # fmt: skip
    for name in ("started", "exit", "cancel"):
        write_file(lab, first[0], name)
    api.set("e2", "failed", error=LIMIT)
    monkeypatch.setattr(
        lab.sub, "read_files", lambda trials: {}
    )  # the lab has not read the files yet: they appeared after its look
    lab.sub.step()
    assert api.cancelled == ["e1"]
    assert not any(
        (lab.root / "trials" / first[0] / name).exists()
        for name in ("started", "exit", "cancel")
    )
    assert {lab.sub.state(t) for t in first} <= {"pending", "approved"} and "pending" in {lab.sub.state(t) for t in first}  # fmt: skip


def test_a_job_whose_trials_started_is_not_cancelled_for_its_pair(tmp_path):
    lab = make_lab(tmp_path)
    nominate(lab)
    api = pair_in_slurm(lab)
    api.set("e1", "running", slurm_job_id="71", slurm_state="RUNNING")
    first = [t for t in hidden_runs(lab) if lab.sub.runs[t].batch == lab.sub.runs[record(lab).challenger_runs[0]].batch]  # fmt: skip
    lab.sub.step()
    for t in first:
        write_file(lab, t, "started")
    lab.sub.step()
    api.set("e2", "failed", error="slurm submit failed: sbatch: error: Batch job submission failed: QOSMaxSubmitJobPerUserLimit")  # fmt: skip
    lab.sub.step()
    assert api.cancelled == []


# ------------------------------------------------------------------ G8: the cap and the size of a job


def test_a_reservation_above_total_max_is_refused(tmp_path):
    lab = make_lab(tmp_path)
    with pytest.raises(Refusal) as refused:
        lab.sub.reserve("C-P-001-09", jobs=5, walltime_s_=600)
    assert refused.value.code == "invalid" and "total_max" in refused.value.reason
    assert "C-P-001-09" not in lab.sub.reservations
    lab.sub.reserve("C-P-001-09", jobs=4, walltime_s_=600)  # exactly the cap is fine


def test_a_nomination_that_needs_more_jobs_than_the_cap_is_refused_and_leaves_nothing(
    tmp_path,
):
    lab = make_lab(tmp_path, jobs={"total_max": 1})
    got = nominate(lab)
    assert got["code"] == "invalid" and "total_max" in got["reason"]
    assert hidden_runs(lab) == [] and lab.sub.reservations == {} and not list(lab.tools.candidate_dir.glob("*/*.json"))  # fmt: skip


def test_a_jobs_walltime_grows_with_the_trials_it_runs_in_turn(tmp_path):
    small, large = make_lab(tmp_path / "s", cases={"c1": CASES["c1"]}), make_lab(tmp_path / "l", cases={f"c{i}": {"problem.case": f"c{i}"} for i in range(1, 5)})  # fmt: skip
    nominate(small), nominate(large)
    wall = lambda lab: lab.sub.reservations[record(lab).id]["walltime_s"]  # noqa: E731
    # poisson: 100 steps x 0.9 s x 1.5 = 135 s a turn and 300 s once; 3 trials make 1 turn, 12 make 3
    assert (wall(small), wall(large)) == (135 + 300, 3 * 135 + 300)

    def reserved(lab):
        return sum(lab.sub.runs[t].reserved_node_hours for t in hidden_runs(lab))

    assert (
        reserved(large)
        == pytest.approx(reserved(small) * (3 * 135 + 300) / (135 + 300), rel=0.05)
    )  # the node-hours follow the walltime (each run's share is rounded to a milli-node-hour)
    sixteen = small.sub.job_walltime(small.sub.lab.templates["poisson"], 100, 16)
    assert (
        sixteen == 4 * 135 + 300 and small.sub.qos_of(sixteen, 16) == "debug"
    )  # a hidden job of 16 trials fits 30 min


def finish(lab, trial, seconds, commit=None, code=0):
    """Give a visible trial a clean run of ``seconds`` (from the start of its job) on ``commit``."""
    if commit:
        lab.sub.runs[trial] = lab.sub.runs[trial].model_copy(update={"commit": commit})
    end = datetime(2026, 12, 14, 10, 0, 0, tzinfo=UTC) + timedelta(seconds=seconds)
    lab.sub.dump_result(trial, started_at="2026-12-14T10:00:00Z", finished_at=end.strftime("%Y-%m-%dT%H:%M:%SZ"), exit_code=code)  # fmt: skip


def forty_runs(tmp_path):
    """A lab whose nomination makes 40 hidden runs per arm (10 cases x 4 seeds): 10 turns on 4 GPUs."""
    return make_lab(tmp_path, k=4, cases={f"c{i}": {"problem.case": f"c{i}"} for i in range(1, 11)})  # fmt: skip


def test_a_candidate_with_no_history_is_sized_by_the_templates_estimate(tmp_path):
    lab = forty_runs(tmp_path)
    nominate(lab)
    # poisson: 100 steps x 0.9 s x 1.5 = 135 s a turn, 10 turns and 300 s
    assert lab.sub.reservations[record(lab).id]["walltime_s"] == 10 * 135 + 300
    assert {lab.sub.runs[t].observed_s for t in hidden_runs(lab)} == {None}


def test_a_slow_challenger_gets_the_walltime_its_own_run_time_needs(tmp_path):
    lab = forty_runs(tmp_path)
    (visible,) = [t for t in lab.sub.runs if t.startswith("T-")]
    finish(
        lab, visible, 245
    )  # the live case: 245 s a run against an estimate of 90 s here
    nominate(lab)
    candidate = record(lab)
    # 10 turns x 245 s x 1.5 + 300 s, for both arms: the baseline arm is sized by the slower commit
    assert lab.sub.reservations[candidate.id]["walltime_s"] == 3975
    for runs in (candidate.challenger_runs, candidate.best_runs):
        assert lab.sub.walltime(runs) == 3975 and {lab.sub.runs[t].observed_s for t in runs} == {245.0}  # fmt: skip
        assert {lab.sub.runs[t].reserved_node_hours for t in runs} == {0.028}  # ceil(3975 x 1000 / (3600 x 40)) milli-node-hours  # fmt: skip
    lab.sub.step()
    assert {e["qos"] for b, e in lab.sub.experiment.items() if b.startswith("HB-")} == {
        "regular"
    }  # 3975 s does not fit the 30 minutes of debug


def test_a_second_turn_duration_does_not_raise_the_walltime(tmp_path):
    lab = forty_runs(tmp_path)
    first = next(t for t in lab.sub.runs if t.startswith("T-"))
    second = submit(lab, seeds=[1])["trials"][0]["id"]
    (
        finish(lab, first, 245),
        finish(lab, second, 490),
    )  # started with the job, so it covers two turns
    nominate(lab)
    assert lab.sub.reservations[record(lab).id]["walltime_s"] == 3975


def test_the_nomination_reserves_with_the_slower_arm_and_every_number_agrees(tmp_path):
    lab = forty_runs(tmp_path)
    first = next(t for t in lab.sub.runs if t.startswith("T-"))
    other = submit(lab, seeds=[1])["trials"][0]["id"]
    (
        finish(lab, first, 245),
        finish(lab, other, 300, commit=BEST),
    )  # the baseline commit is the slower one
    nominate(lab)
    candidate = record(lab)
    wall = 10 * 300 * 1.5 + 300  # 4800 s
    assert lab.sub.reservations[candidate.id]["walltime_s"] == wall
    charged = {lab.sub.runs[t].reserved_node_hours for t in candidate.challenger_runs + candidate.best_runs}  # fmt: skip
    assert charged == {0.034}  # ceil(4800 x 1000 / (3600 x 40)) milli-node-hours, the same for all 80 runs  # fmt: skip
    assert (
        lab.sub.walltime(candidate.challenger_runs)
        == lab.sub.walltime(candidate.best_runs)
        == wall
    )
    assert lab.sub.qos_of(wall, 4) == "regular" and lab.sub.holding(candidate.id)
    lab.sub.step()  # the jobs go to Slurm with the QOS of that walltime
    assert {e["qos"] for b, e in lab.sub.experiment.items() if b.startswith("HB-")} == {
        "regular"
    }


def test_a_batch_of_more_trials_than_gpus_is_one_job_and_one_experiment_per_arm(
    tmp_path,
):
    lab = make_lab(tmp_path)
    nominate(lab)
    lab.sub.step()
    assert len(lab.hidden_api.experiments) == 2
    script = next(iter(lab.hidden_api.experiments.values()))["script"]
    assert script.count(" &\n") == 4 and script.count("supervisor.log") == len(CASES) * K  # fmt: skip


# -------------------------------------------------------------- G10, G43: what an agent can see


def test_the_pool_an_agent_sees_ignores_reruns_and_failed_hidden_runs(tmp_path):
    lab = make_lab(tmp_path)
    nominate(lab)

    def seen():
        return lab.sub.spent(
            kinds={"agent", "full_eval"}, problem="P-001", agent_view=True
        )

    before = seen()
    failed = record(lab).best_runs[0]
    advance(lab, scores(), code=lambda lab, t: 1 if t == failed else 0)
    lab.tools.step()
    assert len(record(lab).seed_reruns) == 1
    assert (
        seen()[0] == before[0]
    )  # the rerun and the failed run add nothing; the reserved sizes stay
    assert seen()[1] == before[1]  # nor does the count of trials grow


def agent_counters(lab):
    """What an agent's pool shows of the hidden runs: milli-node-hours and trials, as the pool and ``lab_state`` count them."""
    return lab.sub.spent(kinds={"agent", "full_eval"}, problem="P-001", agent_view=True)


def test_the_agents_counters_are_the_same_whatever_became_of_a_candidate(tmp_path):
    """Q-BUDGET-2 (a): accepted, rejected, not_judged (with its other runs cancelled), a rerun and a pair cancelled cost the same."""
    seen = {}
    for name in (
        "accepted",
        "rejected",
        "rerun",
        "not_judged_at_once",
        "pair_cancelled",
    ):
        lab = make_lab(tmp_path / name)
        nominate(lab)
        start = agent_counters(lab)
        failed = record(lab).best_runs[0]
        if name == "not_judged_at_once":
            lab.sub.step()
            own = record(lab).challenger_runs[0]
            lab.sub.last[own] = {**lab.sub.last[own], "state": "invalid"}
            verdict_of(lab)
            assert {lab.sub.state(t) for t in hidden_runs(lab)} >= {
                "cancelled",
                "invalid",
            }
        elif name == "pair_cancelled":
            api = pair_in_slurm(lab)
            api.set("e2", "failed", error="slurm submit failed: sbatch: error: Batch job submission failed: QOSMaxSubmitJobPerUserLimit")  # fmt: skip
            lab.sub.step()
            assert api.cancelled == ["e1"]
        else:
            advance(lab, scores(challenger=0.5 if name != "rejected" else 1.0), code=lambda lab, t, bad=failed if name == "rerun" else None: int(t == bad))  # fmt: skip
            lab.tools.step()
            if name == "rerun":
                advance(lab, scores())
            assert verdict_of(lab) in ("accepted", "rejected")
            assert lab.sub.reservations[record(lab).id]["released"]
        seen[name] = agent_counters(lab)
        assert seen[name] == start, (
            name
        )  # a rerun, a failure or a cancel changes nothing an agent sees
    assert len(set(seen.values())) == 1


def test_only_a_nomination_given_up_before_its_jobs_were_accepted_costs_nothing(
    tmp_path,
):
    lab = make_lab(tmp_path)
    before = agent_counters(lab)
    nominate(lab)
    assert agent_counters(lab) != before
    lab.sub.release(
        record(lab).id
    )  # the jobs were never accepted: every run is cancelled unrun
    assert {lab.sub.state(t) for t in hidden_runs(lab)} == {"cancelled"}
    assert agent_counters(lab) == before


def test_a_hidden_run_waits_for_the_scorer_behind_every_visible_run(tmp_path):
    """A backlog of hidden scoring must not delay an agent's own score, or an agent could time the hidden evaluation."""
    lab = make_lab(tmp_path)
    nominate(lab)
    [visible] = [t for t in lab.sub.runs if t.startswith("T-")]
    lab.sub.step()
    for t in (*hidden_runs(lab), visible):
        lab.sub.last[t] = {**lab.sub.last[t], "state": "finished"}
    lab.sub.step()
    assert (
        lab.sub.scorer[0] == visible
    )  # "H-" sorts before "T-": the order of ids would have picked a hidden run


def test_a_noise_run_waits_for_the_scorer_behind_an_agents_or_a_reviews_run(tmp_path):
    """D-205: opening four problems at once queued 80 noise runs, and a review's test run waited behind them for over an hour."""
    lab = make_lab(tmp_path)
    nominate(lab)
    [visible] = [t for t in lab.sub.runs if t.startswith("T-")]
    lab.sub.step()
    noise = (
        "T-000000"  # sorts before every other trial id: the order of ids would pick it
    )
    lab.sub.runs[noise] = lab.sub.runs[visible].model_copy(
        update={"trial": noise, "kind": "noise"}
    )
    lab.sub.last[noise] = {**lab.sub.last[visible], "state": "finished"}
    lab.sub.last[visible] = {**lab.sub.last[visible], "state": "finished"}
    lab.sub.step()
    assert lab.sub.scorer[0] == visible


def test_nothing_an_agent_can_read_shows_a_hidden_id_a_score_before_release_or_a_rerun(
    tmp_path,
):
    clock = Clock(datetime(2026, 12, 15, 10, 30, tzinfo=UTC))
    lab = make_lab(tmp_path, clock=clock, evaluation={"verdict_release_minutes": 60})
    nominate(lab)
    failed = record(lab).best_runs[0]
    advance(lab, scores(), code=lambda lab, t: 1 if t == failed else 0)
    lab.tools.step()
    advance(lab, scores())
    assert (
        verdict_of(lab) == "accepted"
    )  # the verdict exists; its release time has not come
    c = record(lab)
    secrets = ["HB-", "H-0", c.id + "-run", str(c.rounded_full_score), "seed_reruns", "rerun", "not_judged_reason", "statistic", "welch"]  # fmt: skip
    mean = (
        [str(round(math.exp(c.rounded_full_score), 6))]
        if c.rounded_full_score is not None
        else []
    )
    views = {
        "leaderboard": lab.call(lab.agent, "leaderboard", problem="P-001"),
        "read_rules": lab.call(lab.agent, "read_rules"),
        "lab_state": lab.call(lab.agent, "lab_state"),
        "submit": submit(lab, seeds=(1,)),
        "trial": lab.call(
            lab.agent,
            "get_trial",
            trial=next(t for t in lab.sub.runs if t.startswith("T-")),
        ),
    }
    for name, view in views.items():
        text = json.dumps(view)
        for secret in [s for s in secrets if s not in ("rerun", "statistic", "welch", "not_judged_reason", "seed_reruns")] + mean:  # fmt: skip
            assert secret not in text, (name, secret)
        assert "seed_reruns" not in text and "rerun" not in text.replace(
            "rerun_of", ""
        ), name
    row = views["leaderboard"]["candidates"][0]
    assert row["status"] == "under_evaluation" and row["full_rounded"] is None and row["full_score"] is None  # fmt: skip
    assert "H-0" not in json.dumps(
        lab.route(lab.agent, "GET", "/lab/v1/hooks/post_tool")
    )
    clock.advance(minutes=31)
    lab.tools.step()
    released = lab.call(lab.agent, "leaderboard", problem="P-001")["candidates"][0]
    assert (
        released["status"] == "accepted"
        and released["full_rounded"] == c.rounded_full_score
    )
    assert not any(s in json.dumps(released) for s in ("HB-", "H-0", "rerun"))
    events = [
        Event.model_validate_json(line)
        for line in lab.events.path.read_text().splitlines()
    ]
    named = [e for e in events if any(m in json.dumps([e.subject, e.summary, e.links, e.data]) for m in ("HB-", "H-0", c.id))]  # fmt: skip
    assert {"candidate.evaluated", "trial.reservation", "trial.reserved", "trial.reservation_filled", "trial.reservation_released"} <= {e.event for e in named}  # fmt: skip
    # the one exception: the verdict's own news at its release time, which says no more than the released decision (D-085)
    assert all(
        pings.event_class(e) == "hidden" for e in named if e.event != "verdict.released"
    )
    assert all(
        e.data.get("hidden")
        for e in events
        if e.event.startswith(("candidate.", "trial.reserv"))
    )


# ------------------------------------------------------------------------- G6, G41: after a crash


def test_the_clean_up_after_a_crash_removes_what_the_dead_serve_left(
    tmp_path, fakebin, monkeypatch
):
    lab = make_lab(tmp_path)
    monkeypatch.setattr(scoring, "HOST_PATH", f"{fakebin}:/usr/bin:/bin")
    nominate(lab)
    advance(lab, scores())
    done = hidden_runs(lab)[0]
    finished = hidden_runs(lab)[1]
    lab.sub.last[finished] = {
        **lab.sub.last[finished],
        "state": "finished",
    }  # the scorer was working on it
    folder = lab.root / "trials" / finished
    (folder / "score").mkdir()
    (folder / "score" / "refs-copy.txt").write_text("SECRET-REF")
    (lab.root / "fetch" / "student1-g1").mkdir(parents=True)
    (lab.root / "fetch" / "student1-g1" / "bundle").write_text("x")
    # a pending run keeps its cases (it has not started); a finished one loses them
    pending = lab.sub.add_batch("full_eval", template="poisson", overrides={}, seeds=[0], steps=100, commit=CHALLENGER, branch="main", problem="P-001", src=lab.cases / "inputs")[0]  # fmt: skip
    lock = lab.root / "servers" / "thelab-hidden" / "bare.git.the-lab-lifecycle-lock"
    lock.mkdir(parents=True)
    # containers of the dead serve: two of this lab, one of another lab, one that is not a scorer
    podman = lab.sub.site.containers.podman_scratch
    names = {"test-lab--scorer-1": True, "test-lab--fetch-1-abc": True, "other-lab--scorer-1": False, "test-lab--agent-1": False}  # fmt: skip
    sleepers = {n: subprocess.Popen(["sleep", "300"]) for n in names}
    (Path(podman) / "fake_podman" / "containers").mkdir(parents=True, exist_ok=True)
    for n, proc in sleepers.items():
        (Path(podman) / "fake_podman" / "containers" / f"{n}.json").write_text(json.dumps({"pid": proc.pid, "status": "running"}))  # fmt: skip
    # an orphaned reader child (its parent is gone) and one that has a live parent
    with orphans_go_to_init():  # the worker would adopt it, and ``clean_after_crash`` looks for the orphans of process 1
        orphan = subprocess.Popen(["bash", "-c", "setsid " + " ".join(f"'{a}'" for a in rread.CHILD) + " >/dev/null 2>&1 </dev/null & disown"])  # fmt: skip
        orphan.wait()
    try:
        lab.sub.clean_after_crash()
        for n, removed in names.items():
            assert (sleepers[n].poll() is not None) == removed, n
        assert (
            not (folder / "score").exists()
            and not (lab.root / "fetch" / "student1-g1").exists()
        )
        assert (
            not (folder / "cases").exists()
            and not (lab.root / "trials" / done / "cases").exists()
        )
        assert (
            lab.root / "trials" / pending / "cases"
        ).exists()  # not started: keeps its inputs
    finally:
        for proc in sleepers.values():
            proc.kill()
            proc.wait()
    # the finished run is scored again by the next steps (its score folder is gone, its state is not)
    assert lab.sub.state(finished) == "finished"
    for _ in range(200):
        lab.sub.step()
        if lab.sub.state(finished) == "scored":
            break
    assert lab.sub.state(finished) == "scored"


def test_the_clean_up_keeps_the_methods_of_a_finished_planted_run_and_a_failing_container_listing_is_a_clear_error(
    tmp_path, fakebin, monkeypatch
):
    """A ``finished`` planted run waits for its own check (not built), which needs its ``methods/``; scored, failed
    and the other settled states lose them. If ``podman-hpc ps`` fails the error names the command."""
    lab = make_lab(tmp_path)
    monkeypatch.setattr(scoring, "HOST_PATH", f"{fakebin}:/usr/bin:/bin")
    methods = tmp_path / "methods"
    methods.mkdir()
    (methods / "known.py").write_text("x = 1\n")
    planted = [lab.sub.add_batch("planted", template="poisson", overrides={}, seeds=[i], steps=100, commit=BEST, branch="main", problem="P-001", src=methods)[0] for i in range(3)]  # fmt: skip
    for t, state in zip(planted, ("finished", "failed", "cancelled"), strict=True):
        lab.sub.last[t] = {**lab.sub.last[t], "state": state}
    lab.sub.clean_after_crash()
    assert [(lab.root / "trials" / t / "methods").exists() for t in planted] == [
        True,
        False,
        False,
    ]
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "podman-hpc").write_text(
        "#!/bin/sh\necho 'no storage driver' >&2\nexit 3\n"
    )
    (broken / "podman-hpc").chmod(0o755)
    monkeypatch.setattr(scoring, "HOST_PATH", f"{broken}:/usr/bin:/bin")
    with pytest.raises(RuntimeError, match=r"podman-hpc.* ps .*no storage driver"):
        lab.sub.clean_after_crash()
    # A host without the container tool (the GitHub runners) has no container to clean up:
    # serve must still start there. Before this, every real serve in CI ended at this step.
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setattr(scoring, "HOST_PATH", str(empty))
    lab.sub.clean_after_crash()


def test_a_killed_serve_leaves_no_lifecycle_lock_after_the_lab_files_are_written(
    tmp_path,
):
    from autoresearch.submission import write_lab_files

    root = tmp_path / "scratch"
    for folder, server in (("project", "thelab"), ("project-hidden", "thelab-hidden")):
        (root / folder).mkdir(parents=True)
        (root / "servers" / server / "bare.git.the-lab-lifecycle-lock").mkdir(
            parents=True
        )
    write_lab_files(root, "test-lab", "true")
    assert not list(root.glob("servers/*/bare.git.the-lab-lifecycle-lock"))
    assert (
        root / "project-hidden" / ".the_lab" / "instance.id"
    ).read_text() == "test-lab--hidden\n"


def test_the_orphaned_child_is_killed_and_a_live_one_is_left(tmp_path):
    from helpers import gone

    lab = make_lab(tmp_path)
    argv = [sys.executable, "-I", "-c", "import time; time.sleep(300)"]
    monkeypatched = rread.CHILD
    rread.CHILD = argv
    live = subprocess.Popen(argv, start_new_session=True)
    try:
        with orphans_go_to_init():  # the worker would adopt it, and ``clean_after_crash`` looks for the orphans of process 1
            orphan = subprocess.Popen(["bash", "-c", "setsid " + " ".join(f"'{a}'" for a in argv) + " >/dev/null 2>&1 </dev/null & echo $!"], stdout=subprocess.PIPE, text=True)  # fmt: skip
            pid = int(orphan.communicate()[0])
            stat = Path(f"/proc/{pid}/stat")
            deadline = time.monotonic() + 10
            while (
                (  # the shell has exited: the first child's parent becomes init (or a subreaper), a moment later
                    parent := int(stat.read_text().rpartition(")")[2].split()[1])
                )
                != 1
                and time.monotonic() < deadline
            ):
                time.sleep(0.05)
        if parent != 1:
            os.kill(pid, signal.SIGKILL)
            pytest.skip(
                "this machine reparents orphans to a subreaper, not to process 1"
            )
        lab.sub.clean_after_crash()
        wait_for(lambda: gone(pid), "the orphaned child to end", 10)
        assert live.poll() is None
    finally:
        rread.CHILD = monkeypatched
        live.kill()
        live.wait()


# ------------------------------------------------------------------------------ the case layout


def test_stage_evaluator_lays_the_private_evaluator_over_the_working_one(tmp_path):
    repo, private = tmp_path / "work", tmp_path / "private"
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
    }
    commits = []
    for path, files in ((repo, {"evaluate.py": "work\n", "pkg/__init__.py": ""}), (private, {"evaluator/full_eval.py": "private\n"})):  # fmt: skip
        path.mkdir()
        for name, text in files.items():
            (path / name).parent.mkdir(parents=True, exist_ok=True)
            (path / name).write_text(text)
        git = [
            "git",
            "-C",
            str(path),
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@localhost",
        ]
        subprocess.run([*git[:3], "init", "-q", "-b", "main"], check=True, env=env)
        subprocess.run([*git, "add", "."], check=True, env=env)
        subprocess.run([*git, "commit", "-qm", "c"], check=True, env=env)
        commits.append(subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True, check=True, env=env).stdout.strip())  # fmt: skip
    dest = tmp_path / "staged"
    scoring.stage_evaluator(repo, commits[0], dest, private=(private, commits[1]))
    assert (dest / "evaluate.py").read_text() == "work\n" and (
        dest / "pkg" / "__init__.py"
    ).exists()
    assert (dest / "evaluator" / "full_eval.py").read_text() == "private\n"
    plain = tmp_path / "plain"
    scoring.stage_evaluator(repo, commits[0], plain)
    assert not (plain / "evaluator").exists()


# ------------------------------------------------------------------------ a candidate judged on another problem (R5-24)


def cross_lab(
    tmp_path, answer="addresses", phase=3, refund=0.25, ready=("P-001", "P-002")
):
    """A phase 3 lab (``phase``) whose A-001 (P-001) has an intent that answered ``answer`` about P-002, a problem with its own baseline commit.

    Phase 3 asks for a passed review and the lab's git branch: the review (``Checkers.require``) and the push of the reference are stood in for.
    """
    changes = {"lab": {**SUBMISSION_LAB["lab"], "phase": phase}, "budget": {**BIG_BUDGET, "cross_problem_refund_share": refund}}  # fmt: skip
    lab = make_lab(tmp_path, lab_changes=changes)
    lab.sub.checkers = SimpleNamespace(require=lambda *args, **kwargs: None)
    lab.tools.reference = lambda problem, publish=False, ablating=None: Reference(problem.baseline_commit, f"lab/reference/{problem.id}", "baseline", None)  # fmt: skip
    write_record(lab.notebook, Problem(id="P-002", question="q", success_test="s", baseline="b", site="test", originator="postdoc", created_at=utc_now(), baseline_commit=BEST))  # fmt: skip
    write_record(lab.notebook, Intent(id="IN-0001", originator="student1-g1", created_at=utc_now(), problem="P-001", text="t", method_family="m", component_changed="c", data_used="none", author="student1-g1", other_problems={"P-002": {"answer": answer, "reason": "r"}}))  # fmt: skip
    approach, body = lab.sub.find(Approach, "A-001")
    write_record(lab.notebook, approach.model_copy(update={"intent": "IN-0001"}), body)
    lab.sub.ready |= set(ready)
    return lab


def test_a_candidate_is_judged_on_another_problem_by_its_numbering_pool_and_reference_and_by_the_one_path(tmp_path):  # fmt: skip
    lab = cross_lab(tmp_path)
    lab.sub.cancel_trial(
        lab.agent, CancelTrial(trial="T-000001")
    )  # the student's visible trial is given up before it starts: its charge is final (nothing)
    got = nominate(lab, problem="P-002")
    assert (got["candidate"], got["number"]) == ("C-P-002-01", 1)
    [c] = lab.tools.candidates()
    assert (c.problem, c.approach) == ("P-002", "A-001") and (lab.tools.candidate_dir / "P-002" / "C-P-002-01.json").exists()  # fmt: skip
    assert {lab.sub.runs[t].problem for t in hidden_runs(lab)} == {
        "P-002"
    }  # the hidden runs are paid by P-002's pool
    assert lab.sub.spent(kinds={"full_eval"}, problem="P-001") == (0, 0) and lab.sub.spent(kinds={"full_eval"}, problem="P-002")[1] > 0  # fmt: skip
    advance(lab, scores(challenger=0.5))
    assert verdict_of(lab) == "accepted"
    lab.tools.step()
    lab.flow.step()
    [refund] = [d for d in read_decisions(lab.decisions.path) if d.kind == "budget_allocation" and d.value.get("refund")]  # fmt: skip
    assert refund.value["refund"]["candidate"] == "C-P-002-01" and refund.value["problem"] == "P-001"  # fmt: skip
    assert (
        lab.call(lab.agent, "leaderboard", problem="P-002")["candidates"][0]["status"]
        == "accepted"
    )


@pytest.mark.parametrize(
    ("answer", "phase", "code"),
    [
        ("informs", 3, "invalid"),
        ("unrelated", 3, "invalid"),
        ("addresses", 1, "not_offered"),
        ("addresses", 2, "not_offered"),
    ],
)
def test_a_problem_other_than_the_approachs_is_refused_unless_the_intent_addresses_it_and_the_lab_is_at_phase_3(tmp_path, answer, phase, code):  # fmt: skip
    lab = cross_lab(tmp_path, answer=answer, phase=phase)
    refused = nominate(lab, problem="P-002")
    assert refused["ok"] is False and refused["code"] == code
    assert lab.tools.candidates() == [] and hidden_runs(lab) == [] and not lab.sub.reservations  # nothing is made or reserved  # fmt: skip
    assert nominate(cross_lab(tmp_path / "control"), problem="P-002")["candidate"] == "C-P-002-01"  # the same call where it is allowed  # fmt: skip


def test_a_problem_that_does_not_exist_or_an_approach_without_an_intent_is_refused(
    tmp_path,
):
    lab = cross_lab(tmp_path)
    assert nominate(lab, problem="P-009")["code"] == "not_found"
    approach, body = lab.sub.find(Approach, "A-001")
    write_record(lab.notebook, approach.model_copy(update={"intent": None}), body)
    assert nominate(lab, problem="P-002")["code"] == "invalid"
    assert (
        nominate(lab, problem="P-001")["candidate"] == "C-P-001-01"
    )  # the approach's own problem, named, is the default path


def test_a_problem_whose_opening_runs_are_not_finished_or_that_is_closed_is_refused_and_nothing_is_reserved(tmp_path):  # fmt: skip
    lab = cross_lab(tmp_path, ready=("P-001",))
    refused = nominate(lab, problem="P-002")
    assert refused["code"] == "invalid" and "not open" in refused["reason"] and not lab.sub.reservations  # fmt: skip
    lab.sub.ready.add("P-002")
    lab.write_report("RP-001", stage="close", problem="P-002")
    append_decision(lab.decisions, kind="mark", by="professor", target="RP-001", value="approved_by_professor", record_sha256="a" * 64)  # fmt: skip
    closed = nominate(lab, problem="P-002")
    assert closed["code"] == "invalid" and "not open" in closed["reason"] and lab.tools.candidates() == []  # fmt: skip


def foreign(lab, number, verdict, released=True, commit="d" * 40):
    """Write a candidate of A-001 on P-002, as the lab does, with the ``acceptance`` entry if ``released``."""
    ident = f"C-P-002-{number:02d}"
    record = Candidate(id=ident, problem="P-002", number=number, nominated_at=utc_now(), level=0.01, commit=commit, approach="A-001", trials=[], best_trials=[], review="passed", challenger_runs=[], best_runs=[], verdict=verdict)  # fmt: skip
    path = lab.tools.candidate_dir / "P-002" / f"{ident}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(record.model_dump_json())
    if released:
        append_decision(lab.decisions, kind="acceptance", by="lab_manager", target=ident, value={"verdict": verdict, "rounded_full_score": 0.1})  # fmt: skip


@pytest.mark.parametrize(
    ("verdict", "released"),
    [
        ("accepted", True),
        ("rejected", True),
        ("accepted", False),
        ("not_judged", False),
    ],
)
def test_an_approach_gets_one_nomination_on_a_problem_that_is_not_its_own_whatever_the_first_ones_state(tmp_path, verdict, released):  # fmt: skip
    lab = cross_lab(tmp_path)
    foreign(
        lab, 1, verdict, released
    )  # a not_judged verdict that is not released yet is not shown, so it counts
    refused = nominate(lab, problem="P-002")
    assert refused["code"] == "invalid" and "one nomination on a problem that is not its own" in refused["reason"]  # fmt: skip
    assert len(lab.tools.candidates("P-002")) == 1 and hidden_runs(lab) == []
    assert (
        nominate(lab)["candidate"] == "C-P-001-01"
    )  # the approach's own problem has no such limit


def test_a_foreign_nomination_after_a_released_not_judged_is_allowed_and_two_of_them_end_it(tmp_path):  # fmt: skip
    lab = cross_lab(tmp_path)
    foreign(lab, 1, "not_judged", commit="c" * 40)
    assert (
        nominate(lab, problem="P-002")["candidate"] == "C-P-002-02"
    )  # the not_judged one does not count
    lab2 = cross_lab(tmp_path / "two")
    foreign(lab2, 1, "not_judged", commit="c" * 40)
    foreign(lab2, 2, "not_judged", commit="b" * 40)
    assert (
        nominate(lab2, problem="P-002")["code"] == "invalid"
    )  # two released not_judged end it


def test_a_refining_approach_is_refused_on_a_problem_that_is_not_its_own(tmp_path):
    lab = cross_lab(tmp_path)
    approach, body = lab.sub.find(Approach, "A-001")
    write_record(
        lab.notebook, approach.model_copy(update={"refines": "baseline"}), body
    )
    refused = nominate(lab, problem="P-002")
    assert refused["code"] == "invalid" and lab.tools.candidates("P-002") == [] and not lab.sub.reservations  # fmt: skip
