"""Adversarial review of package L (spec Sec. 5.5.4, 5.5.5, 5.5.9): tests written to fail, kept because each exposes a defect.

Each test names the finding of the review it belongs to. They use the made-up phase 2 lab of ``tests/test_baseline.py``.
"""

from __future__ import annotations

from autoresearch.durable import JsonlLog
from autoresearch.records import Approach, canonical_sha256, find_record, record_sha256
from autoresearch.submission import Settings, Submission

from helpers import BIG_BUDGET, PROVENANCE, ROOMY, SUBMISSION_LAB, Clock, make_phase1
from test_baseline import (  # noqa: F401  (crafted_child is an autouse fixture there; imported so it applies here too)
    BEST,
    NOISE,
    PHASE2,
    by_kind,
    crafted_child,
    flat,
    journal,
    make_p2,
    play,
)


class Hanging:
    """A scorer child that never ends: the one scorer slot stays held (``Submission.scorer``)."""

    returncode, timed_out, stderr = None, False, ""

    def poll(self) -> bool:
        return False


def test_the_noise_runs_end_does_not_wait_for_a_planted_run_that_holds_the_scorer(
    tmp_path,
):
    """Finding 1. ``problem.ready`` is due at the last noise end plus a walltime, and a noise run "ends" only when it is scored.

    The planted job is submitted with the noise jobs and asks the same walltime, so it ends at about the same time and its
    scoring (hidden, up to two scorer timeouts) holds the one scorer slot while the last noise run waits to be scored. The
    noise run's end, and so the ready time the postdoc sees, then moves with the planted run. Here a planted run holds the
    scorer while every noise run's job has exited: the noise runs must already count as ended.
    """
    lab = make_p2(tmp_path)
    lab.sub.step()
    planted = by_kind(lab, "planted")
    lab.sub.scorer = (planted[0], Hanging())  # the planted run's scoring is under way
    play(
        lab,
        flat(),
        only=lambda run: run.kind == "noise",
        until=("finished", "scored", "failed", "invalid", "cancelled"),
    )
    noise = by_kind(lab, "noise")
    assert {lab.sub.state(t) for t in noise} == {
        "finished"
    }  # their jobs ended; the scorer is busy with a hidden run
    assert all(t in lab.sub.ended_at for t in noise), (
        "the noise runs' end time waits for the planted run's scoring"
    )


def test_a_malformed_planted_file_does_not_stop_the_step(tmp_path):
    """Finding 2. ``open_problems`` reads ``planted.yaml`` at every pass from phase 2; a malformed file raises out of ``Submission.step``.

    ``serve`` runs ``submission.step``, ``trials.step`` and ``flow.step`` in one loop (``lab_manager._lab_tools``), so an
    exception here also stops every verdict release and every flow step of the lab, at every pass, until the owner fixes
    the file. The noise runs, which do not need the file, are not made either.
    """
    lab = make_p2(tmp_path)
    (lab.private / "methods" / "planted.yaml").write_text(
        "wrong_pde: {expected: {min: 0.5}}\n"
    )  # no overrides
    lab.sub.step()
    assert len(by_kind(lab, "noise")) == 4


def test_an_opening_that_no_budget_allows_is_told_to_someone(tmp_path):
    """Finding 4. At the phase upgrade a problem whose pool has run out of days cannot get its noise runs.

    ``allocate_budget`` is then refused for good with "the problem's opening runs are not finished; you will be told", and the
    only trace is one ``logger.error`` line. Nobody is told (no event), so the problem is stuck with no one aware of it.
    """
    clock = Clock()
    lab = make_phase1(
        tmp_path,
        problem={"baseline_commit": BEST},
        site_changes=ROOMY,
        lab_changes={"budget": BIG_BUDGET},
        clock=clock,
    )
    clock.advance(days=30)  # past the pool's 7 days
    two = Submission(
        lab=Settings.model_validate({**SUBMISSION_LAB, "lab": PHASE2, "budget": BIG_BUDGET, "evaluation": {"noise_seeds": 8, "noise_run": NOISE}}),
        site=lab.sub.site, private=lab.private, root=lab.root, notebook=lab.notebook, events=JsonlLog(lab.events.path), decisions=lab.decisions,
        clients=lab.sub.clients, agent_state=lab.sub.agent_state, fetch=lab.sub.fetch, provenance=PROVENANCE, bundle=lab.sub.bundle, clock=lab.sub.clock,
    )  # fmt: skip
    two.step()
    assert not any(r.kind == "noise" for r in two.runs.values())
    told = [
        e
        for e in journal(lab)
        if e["subject"] == "P-001" and e["event"] not in ("trial.state",)
    ]
    assert told, (
        "the refused noise runs reach no event: the problem never becomes ready and nobody is told"
    )


def test_the_lab_checks_event_is_not_repeated_at_every_restart(tmp_path):
    """Finding 7. ``warned`` is not rebuilt from the journal, so each restart of ``serve`` sends the owner ``budget.lab_checks`` again (an urgent event)."""
    lab = make_p2(tmp_path, lab_changes={"budget": {**BIG_BUDGET, "lab_checks": 0.001}})
    lab.sub.step()
    lab.reopen().step()
    lab.reopen().step()
    assert [e["event"] for e in journal(lab)].count("budget.lab_checks") == 1


def test_an_approach_without_refines_keeps_the_hash_it_had_before_package_l(tmp_path):
    """Finding 3 (Phase 1 regression). ``Approach.refines`` is an author field, so ``record_sha256`` dumps ``refines: None`` for every approach.

    At the code update, at phase 1 too and not only at the phase upgrade, every open ``large_compute`` approval of a phase 1
    lab is closed as ``stale`` when it is applied (``Submission.apply_approvals`` rebuilds the subject with the new hash) and
    the professor must approve again. The hash before package L is the same dump without ``refines``.
    """
    lab = make_phase1(tmp_path, problem={"baseline_commit": BEST}, site_changes=ROOMY)
    approach, body = find_record(lab.notebook, Approach, "A-001")
    author = {
        n
        for n, f in Approach.model_fields.items()
        if "A" in f.json_schema_extra["owner"]
        and n
        not in (
            "refines",
            "ablates",
        )  # both late fields, left out of the hash while unset (D-232)
    }
    before = canonical_sha256(
        {"author": approach.model_dump(mode="json", include=author), "body": body}
    )
    assert record_sha256(approach, body) == before
