"""Adversarial review of package Z6 (the role pass): what the role files now promise, checked against the code that keeps the promise.

Each ``xfail(strict=True)`` test shows a real bug: the code does not do what ``roles/*.md`` (and the design notes they rest on) say.
"""

# ruff: noqa: F811 (rig and make_rig are fixtures imported from test_checkers)
from __future__ import annotations

import pytest
import yaml
from autoresearch.records import Audit, Rederived, RunResult, list_records, write_record

from test_checkers import (  # noqa: F401 (make_rig and rig are fixtures)
    NOW,
    audit_fields,
    make_rig,
    review_fields,
    rig,
)


def postdoc_news(rig) -> list[str]:
    """The lines the postdoc may be told of, from the start of the journal (``LabView.items``)."""
    return [line for _, _, line in rig.view.items("postdoc", 0)[1]]


@pytest.mark.xfail(
    strict=True,
    reason="Checkers.own_test_runs counts state invalid as failed, so a review_test that exited 0 and was scored invalid (no prediction.npy) fails",
)
def test_a_review_test_that_exits_0_and_that_the_scorer_ends_invalid_is_a_passing_run(
    rig,
):
    """roles/reviewer.md: a test run's exit code "alone decides the run". The test template writes no ``prediction.npy``, so the scorer ends
    every such run ``invalid`` (docs/design/test_lab.qmd, Sec. 11, "The trial ends invalid"; ``run_tests.py`` docstring). A run that exited 0
    and was then scored ``invalid`` must count as passed, and the review may pass on it."""
    agent_id = rig.reviewer(requested_by="lab_manager", recheck_of=None)
    reviewer = rig.agent(agent_id)
    trial = rig.call(reviewer, "submit_checker_trial", template="poisson", seeds=[0])["trials"][0]["id"]  # fmt: skip
    rig.sub.results[trial] = RunResult(server="visible", started_at=NOW, finished_at=NOW, exit_code=0)  # fmt: skip
    for state in ("approved", "queued", "running", "finished", "invalid"):
        rig.sub.move([trial], state)
    tests, why = rig.checkers.own_test_runs(agent_id)
    assert (tests, why) == ({"passed": 1, "failed": 0}, None), (tests, why)


@pytest.mark.xfail(
    strict=True,
    reason="Checkers.store addresses audit.submitted to the author only; the postdoc is told to wait for it",
)
def test_the_postdoc_is_told_when_the_audit_it_waits_for_is_submitted(rig):
    """roles/postdoc.md and the ``audit_pending`` refusal (``FlowTools.audit_block``) tell the postdoc to "wait for audit.submitted". ``Checkers.store``
    addresses ``audit.submitted`` only to the author (the student) and ``LabView.items`` delivers an addressed event only to its addressee, so
    the postdoc is never told and its wait has no end."""
    agent_id = rig.skeptic()
    rig.sessions.start(agent_id)
    assert rig.call(rig.agent(agent_id), "write_audit", **audit_fields())["ok"]
    rig.checkers.pool.shutdown(wait=True)
    assert any("audit.submitted" in line for line in postdoc_news(rig)), postdoc_news(
        rig
    )


@pytest.mark.xfail(
    strict=True,
    reason="Checkers.store addresses review.submitted to the author and requester; a report's review is requested by lab_manager",
)
def test_the_postdoc_is_told_when_the_review_it_waits_for_is_submitted(rig):
    """roles/postdoc.md: ``record_verdict`` is refused with ``unreviewed`` "until a passed review covers every commit ...; try again after
    review.submitted". The review of a report is requested by ``lab_manager`` (``Checkers.report_review``), so ``review.submitted`` goes to the
    author alone and the postdoc is never told."""
    from test_checkers import play_review

    rig.reviewer(requested_by="lab_manager", recheck_of=None)
    play_review(rig)
    rig.checkers.pool.shutdown(wait=True)
    assert any("review.submitted" in line for line in postdoc_news(rig)), postdoc_news(
        rig
    )


@pytest.mark.xfail(
    strict=True,
    reason="Rederived.reported/recomputed are now str with a before-validator: an old audit holding an integer no longer reads",
)
def test_an_audit_written_before_z6_with_an_integer_value_can_still_be_read(rig):
    """Before Z6 ``Rederived.reported`` and ``recomputed`` were ``Any``: a float was refused by the hashing rule, but an integer (or a bool, or
    ``None``) was stored. ``reported: str`` now refuses such a record at read time, and ``list_records(..., Audit)`` raises, which stops every
    reader of audits (``unaudited``, ``record_verdict``, ``start_audits``) for the whole lab."""
    cell = Rederived(cell="seeds", reported="4", recomputed="4", match=True)
    write_record(rig.p.notebook, Audit(id="AU-001", originator="lab_manager", created_at=NOW, method_vs_code="m", config_check="c", verdict="pass", target="RP-001", skeptic="skeptic-RP-001", rederived=[cell]), "b")  # fmt: skip
    (path,) = rig.p.notebook.rglob("AU-001*.md")
    head, _, body = path.read_text().removeprefix("---\n").partition("\n---\n")
    fields = yaml.safe_load(head)
    fields["rederived"][0]["reported"] = fields["rederived"][0]["recomputed"] = (
        4  # as the old schema stored an integer
    )
    path.write_text(f"---\n{yaml.safe_dump(fields, sort_keys=False)}---\n{body}")
    assert list_records(rig.p.notebook, Audit)[0].rederived[0].reported in ("4", 4)


@pytest.mark.xfail(
    strict=True,
    reason="trial.minor has no data.agent and is in neither ADDRESSED nor BROADCAST: the postdoc never sees it",
)
def test_the_postdoc_can_see_a_batch_flagged_minor(rig):
    """roles/student.md: "the reviewer and postdoc can see that you flagged a `minor` batch". ``trial.minor`` carries no ``data.agent`` and is not
    in ``ADDRESSED`` or ``BROADCAST``, and the postdoc's ``lab_state`` does not list it, so only a reviewer's ``lab_state`` shows it."""
    from autoresearch.pings import emit

    emit(rig.sub.events, "trial.minor", "A-001", "a batch of A-001 ran without an early review (flagged minor)", data={"commit": rig.head, "from": rig.base, "lines": 3, "config_only": False, "student": "student1-g1"})  # fmt: skip
    assert any("trial.minor" in line for line in postdoc_news(rig)), postdoc_news(rig)
