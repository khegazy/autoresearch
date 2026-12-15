"""Adversarial review of the candidates and the hidden evaluation (commits ``be3574b`` to ``de40be5``).

Each test states one rule and cites it. The lab of ``tests/test_candidates.py`` is reused: two hidden
cases, ``k`` seeds, a fake the_lab.api per server and a crafted scorer child. A test marked ``xfail``
(strict) shows a defect whose fix lies outside the files this review may change; it starts to fail,
and so must be unmarked, the day the defect is fixed.
"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime

import pytest
from autoresearch.submission import DigestConfig
from pydantic import ValidationError

from helpers import Clock, make_phase1
from test_candidates import (  # noqa: F401  (crafted_child is an autouse fixture)
    BEST,
    CASES,
    K,
    acceptance_decisions,
    advance,
    case_of,
    crafted_child,
    hidden_runs,
    make_lab,
    nominate,
    record,
    scores,
    verdict_of,
)
from test_trial import (
    lab as trial_lab,  # noqa: F401  (the fixture of the fake srun and podman-hpc)
)
from test_trial import make_trial, script_for

# ----------------------------------------------------------------------- the verdict writer


def test_a_crash_between_the_acceptance_decision_and_the_release_still_frees_the_slots(
    tmp_path, monkeypatch
):
    """``TrialTools.step`` appends the one ``acceptance`` decision, then releases the reservation (spec Sec. 4,
    rule 6: the slots are freed once the jobs end). A crash between the two must not hold two job slots for
    ever: the next step, which sees the decision, must still release them, and write no second decision."""
    lab = make_lab(tmp_path)
    nominate(lab)
    advance(lab, scores())
    real = lab.sub.release

    def killed(owner):
        raise KeyboardInterrupt("serve killed between the decision and the release")

    monkeypatch.setattr(lab.sub, "release", killed)
    with pytest.raises(KeyboardInterrupt):
        lab.tools.step()
    monkeypatch.setattr(lab.sub, "release", real)
    lab.tools.step()
    assert len(acceptance_decisions(lab)) == 1
    assert lab.sub.reservations[record(lab).id]["released"]


def test_a_rerun_of_a_case_whose_override_reads_as_a_number_runs_the_same_case(
    tmp_path,
):
    """A rerun is "a new hidden run" of the failed seed (spec Sec. 4, "Failed seeds in a candidate", item 1), so it
    must carry the failed run's case exactly. ``cases.yaml`` gives ``problem.nu: 1e-3``, which YAML reads as a
    string; re-parsing the run record's ``problem.nu=1e-3`` made the float ``0.001`` and the rerun's override
    ``problem.nu=0.001``: another case to the grid, so a ragged grid and ``not_judged`` instead of a verdict."""
    cases = {name: {**o, "problem.nu": "1e-3"} for name, o in CASES.items()}
    lab = make_lab(tmp_path, cases=cases)
    nominate(lab)
    failed = record(lab).best_runs[1]
    advance(lab, scores(), code=lambda lab, t: 1 if t == failed else 0)
    lab.tools.step()
    retry = record(lab).seed_reruns[0].retry
    assert lab.sub.runs[retry].overrides == lab.sub.runs[failed].overrides
    advance(lab, scores())
    assert verdict_of(lab) == "accepted", record(lab).not_judged_reason


def test_two_cases_with_the_same_overrides_are_refused_at_nomination(tmp_path):
    """A run's case is its ``overrides`` (``TrialTools.grid``), and the rule needs both arms on the same cases
    (``acceptance_test``: shape ``(cases, seeds)``). Two cases with equal overrides are the same run twice:
    their cells overwrite each other and the candidate is judged on fewer cases than the case set holds,
    silently. The nomination must refuse such a case set (``invalid``), as it refuses an incomplete one."""
    lab = make_lab(tmp_path, cases={"c1": CASES["c1"], "c2": CASES["c1"]})
    got = nominate(lab)
    assert got.get("code") == "invalid", got
    assert hidden_runs(lab) == []


def test_a_challenger_run_its_job_never_reached_is_rerun_not_counted_against_the_code(
    tmp_path,
):
    """Lanes: a run in a late turn of its job may never start before the job's walltime. Spec Sec. 4, "Failed
    seeds", item 1: only a failure "because of its own code" ends the test; a run that never started did not
    fail through its code, so it is rerun once."""
    lab = make_lab(tmp_path)
    nominate(lab)
    lab.sub.step()
    late = record(lab).challenger_runs[-1]
    lab.sub.last[late] = {
        **lab.sub.last[late],
        "state": "failed",
        "failure": "walltime",
    }
    lab.tools.step()
    got = record(lab)
    assert got.verdict is None and [s.failed for s in got.seed_reruns] == [late]


def test_a_verdict_is_released_only_at_a_release_time_also_across_midnight(tmp_path):
    """Spec Sec. 2.3, ``evaluation.verdict_release_minutes``: "verdicts are released only at fixed times, every
    this many minutes from ``digest.time``". With 600 minutes from 07:00 the times are 07:00, 17:00 and 03:00.
    A verdict reached at 18:00 must wait for 03:00; the grid of each day must not restart at local midnight
    (it did: the verdict was released at 00:00, a time that is no release time)."""
    clock = Clock(
        datetime(2026, 12, 16, 2, 0, tzinfo=UTC)
    )  # 18:00 on 15 Dec in Los Angeles
    lab = make_phase1(
        tmp_path,
        clock=clock,
        lab_changes={"evaluation": {"verdict_release_minutes": 600}},
    )
    evaluated = "2026-12-16T02:00:00Z"
    assert not lab.tools.released(evaluated)
    clock.advance(hours=6, minutes=1)  # 00:01 on 16 Dec in Los Angeles
    assert not lab.tools.released(evaluated)
    clock.advance(hours=3)  # 03:01: the 03:00 release time has passed
    assert lab.tools.released(evaluated)


def test_an_unknown_digest_timezone_is_refused_when_the_settings_are_read():
    """CLAUDE.md, "Validate inputs at boundaries"; ``backup.timezone`` is checked the same way. An unknown
    ``digest.timezone`` was accepted and raised ``ZoneInfoNotFoundError`` inside ``TrialTools.step`` at the first
    verdict, under the lab's lock."""
    with pytest.raises(ValidationError):
        DigestConfig(timezone="Mars/Olympus_Mons")


# --------------------------------------------------------------------------- the agents' view


@pytest.mark.xfail(
    strict=True,
    reason="needs the lead: lab_view.post_tool returns the journal's last seq as delivery_id, so hidden events move it",
)
def test_the_post_tool_cursor_does_not_move_when_only_hidden_events_are_written(
    tmp_path,
):
    """R-VIEW (spec Sec. 3.4): an agent must not learn whether a hidden seed was rerun. ``post_tool`` answers
    ``delivery_id`` = the last journal entry scanned, so a rerun's hidden events (its ``trial.state`` moves,
    ``trial.reserved``...) show as a jump of the number an agent reads on every tool call."""
    lab = make_lab(tmp_path)
    nominate(lab)
    failed = record(lab).best_runs[0]
    advance(lab, scores(), code=lambda lab, t: 1 if t == failed else 0)

    def cursor():
        got = lab.route(lab.agent, "GET", "/lab/v1/hooks/post_tool")
        lab.route(lab.agent, "POST", "/lab/v1/hooks/post_tool/ack", {"delivery_id": got["delivery_id"]})  # fmt: skip
        return got["delivery_id"]

    while cursor() != cursor():
        pass
    before = cursor()
    lab.tools.step()  # only hidden work: the rerun of one current-best run
    assert len(record(lab).seed_reruns) == 1
    assert cursor() == before


# ------------------------------------------------------------------------------- the lanes


def test_a_trial_killed_in_a_lane_leaves_the_later_trials_of_its_lane_to_run(trial_lab):  # noqa: F811
    """``build_script``: "one failed trial never fails the batch"; with lanes, trial ``i`` runs after trial
    ``i - gpus_per_node`` of its lane. The first trial is killed by ``SIGKILL`` (as the out-of-memory killer
    does): the fifth, in the same lane, and every other trial must still run, one ``srun --gpus=1`` step each."""
    (trial_lab["code"] / "killed.py").write_text(
        "import os, signal\nos.kill(os.getpid(), signal.SIGKILL)\n"
    )
    ids = [f"T-{i:06d}" for i in range(1, 7)]
    folders = [
        make_trial(
            trial_lab, t, entry=[sys.executable, "killed.py" if i == 0 else "stub.py"]
        )
        for i, t in enumerate(ids)
    ]
    script = trial_lab["code"].parent / "job.sh"
    script.write_text(script_for(trial_lab, ids))
    subprocess.run(
        ["bash", str(script)], cwd=trial_lab["code"], check=True, capture_output=True
    )
    codes = [json.loads((f / "exit").read_text())["exit_code"] for f in folders]
    assert codes[0] != 0 and codes[1:] == [0] * 5
    steps = (trial_lab["log"] / "srun.log").read_text().splitlines()
    assert len(steps) == 6 and all("--gpus=1" in s for s in steps)


def test_each_step_of_a_long_hidden_job_gets_the_memory_of_one_gpu_at_once(tmp_path):
    """``launch``: the node's memory is split among the trials that run at once, ``min(trials, gpus_per_node)``,
    not among all the trials of the job (they take turns). With 6 trials on 4 GPUs each ``srun --mem`` is a
    quarter of the node; a sixth would waste a third of the memory and OOM-kill a trial that fits."""
    lab = make_lab(tmp_path)
    nominate(lab)
    lab.sub.step()
    site = lab.sub.site
    quarter = site.node_memory_gib * 1024 * lab.sub.node_share(len(CASES) * K) // site.gpus_per_node  # fmt: skip
    for experiment in lab.hidden_api.experiments.values():
        steps = [
            line
            for line in experiment["script"].splitlines()
            if "supervisor.log" in line
        ]
        assert steps and all(f" {quarter} " in s for s in steps), steps[:1]


def test_the_rerun_of_a_case_is_scored_on_the_same_case_as_the_original(tmp_path):
    """Spec Sec. 4, "Failed seeds", item 1: the rerun replaces the failed run in the grid, so it must hold the
    failed run's case and seed (not only its seed): the grid keeps one cell per (case, seed)."""
    lab = make_lab(tmp_path)
    nominate(lab)
    failed = record(lab).best_runs[-1]
    advance(lab, scores(), code=lambda lab, t: 1 if t == failed else 0)
    lab.tools.step()
    retry = record(lab).seed_reruns[0].retry
    assert (
        case_of(lab, retry),
        lab.sub.runs[retry].seed,
        lab.sub.runs[retry].commit,
    ) == (
        case_of(lab, failed),
        lab.sub.runs[failed].seed,
        BEST,
    )
