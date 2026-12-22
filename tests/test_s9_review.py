"""Regression tests of the adversarial review of b3a196c (D-090, D-091, D-092), one for each finding it made.

Each test names its finding. Fixtures follow ``test_candidates.py``, ``test_sessions2.py`` and ``test_control.py``.
"""

import time

from autoresearch.pings import Event

from helpers import make_control
from test_candidates import (  # noqa: F401 - crafted_child is an autouse fixture there, imported to apply here too
    CHALLENGER,
    advance,
    crafted_child,
    make_lab,
    nominate,
    scores,
    verdict_of,
)
from test_sessions2 import (  # noqa: F401 - standin is a fixture there
    standin,
    wake_standin,
)

POSTDOC, S1 = "postdoc", "student1-g1"


# ------------------------------------------------------------------ D-090: what the summary tells the student


def test_not_judged_through_the_commits_own_crash_is_not_called_a_lab_failure(
    tmp_path,
):
    """Finding 1. ``judge`` rule 1: a challenger run that exits nonzero ends the test as ``not_judged``. That is the commit's
    own failure, so the ``verdict.released`` summary must not claim that the lab failed or that the commit is clear;
    one text serves every ``not_judged`` (it must not reveal the reason) and says so."""
    lab = make_lab(tmp_path)
    nominate(lab)
    advance(
        lab,
        scores(),
        code=lambda lab, trial: 1 if lab.sub.runs[trial].commit == CHALLENGER else 0,
    )
    assert verdict_of(lab) == "not_judged"
    [released] = [
        e
        for x in lab.events.path.read_text().splitlines()
        if (e := Event.model_validate_json(x)).event == "verdict.released"
    ]
    assert "says nothing about the commit" not in released.summary and "from the lab or the commit" in released.summary  # fmt: skip


def test_a_commit_that_crashes_on_hidden_cases_cannot_use_up_the_problems_full_evaluations(
    tmp_path,
):
    """Finding 2. Nothing bounds re-nominations of one commit but ``budget.problem.full_evals``, which every student of the
    problem shares: a commit that crashes deterministically, re-nominated as the summary invites, uses them all up."""
    lab = make_lab(tmp_path)
    crash = lambda lab, trial: 1 if lab.sub.runs[trial].commit == CHALLENGER else 0  # noqa: E731
    accepted = 0
    for _ in range(3):
        for (
            batch,
            e,
        ) in (
            lab.sub.experiment.items()
        ):  # Slurm ends the earlier jobs (as in test_candidates)
            if batch.startswith("HB-") and not e["ended"]:
                lab.hidden_api.set(e["label"], "completed", slurm_job_id="9", slurm_state="COMPLETED", slurm_elapsed_s=60, slurm_nodes=1)  # fmt: skip
        lab.sub.step()
        if nominate(lab).get("ok"):
            accepted += 1
            advance(lab, scores(), code=crash)
            lab.tools.step()
    assert accepted <= 2, (
        f"one crashing commit took {accepted} of the problem's full evaluations"
    )


# ------------------------------------------------------------------ D-091: the stand-in's wake


def test_a_ping_that_arrives_during_the_standins_turn_still_wakes_it(lab, standin):  # noqa: F811
    """Finding 3. The stand-in read its inbox at the start of a long turn; a ping came 500 s ago, the turn went on and
    ended 400 s ago (its Stop hook touched its stop file then). The ping is older than the transcript's last entry, but
    newer than the last nudge (none), so the stand-in is woken, once."""
    assert wake_standin(lab, standin, transcript=400.0, stopped=400.0, **{"0000000001-approval.needed": 500.0}) == 1  # fmt: skip
    assert wake_standin(lab, standin, transcript=400.0, stopped=400.0) == 0


def test_a_standin_in_a_long_tool_call_is_not_nudged(lab, standin):  # noqa: F811
    """Finding 5. A transcript quiet for over 300 s is not a stop: the last Stop was long ago and a turn began since."""
    assert wake_standin(lab, standin, transcript=400.0, stopped=3000.0, **{"0000000001-approval.needed": 500.0}) == 0  # fmt: skip


# ------------------------------------------------------------------ D-092: the usage alert


def test_short_idle_moments_do_not_hide_hours_of_work_without_a_reading(lab):
    """Finding 4. The docstring says idle time "does not count"; the code resets the clock instead. A student that works
    25 minutes at a time, with every agent idle for one 30 s cycle in between, never writes a reading for 5 hours and
    no alert is raised, although 5 hours of work went by without one."""
    two = make_control(lab, POSTDOC, S1)
    two.write_usage(S1, 10)
    two.control.usage_cycle()
    for _ in range(12):
        two.sessions.idle_since.pop(S1, None)  # the student works
        two.sessions.idle_since[POSTDOC] = time.time()
        for _ in range(
            5
        ):  # 25 minutes of work, no reading written (the status line is broken)
            two.clock.advance(5 * 60)
            two.control.usage_cycle()
        two.sessions.idle_since[S1] = (
            time.time()
        )  # the turn ends: every agent idle for one cycle
        two.clock.advance(30)
        two.control.usage_cycle()
    assert two.events("usage.reading_missing")
