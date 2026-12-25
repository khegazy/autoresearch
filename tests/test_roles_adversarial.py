"""Adversarial review of package Z6 (the role pass): what the role files promise, checked against the code that keeps the promise.

Each test was written as ``xfail(strict=True)`` to show a real bug (the code did not do what ``roles/*.md`` and the design notes say) and
lost the marker when the bug was fixed.
"""

# ruff: noqa: F811 (rig and make_rig are fixtures imported from test_checkers)
from __future__ import annotations

from autoresearch.records import RunResult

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


def test_a_review_test_that_exits_0_and_that_the_scorer_ends_invalid_is_a_passing_run(
    rig,
):
    """roles/reviewer.md: a test run's exit code "alone decides the run". The test template writes no ``prediction.npy``, so the scorer ends
    every such run ``invalid`` (docs/design/test_lab.qmd, "The trial ends invalid"; ``run_tests.py`` docstring). A run that exited 0
    and was then scored ``invalid`` must count as passed, and the review may pass on it."""
    agent_id = rig.reviewer(requested_by="lab_manager", recheck_of=None)
    reviewer = rig.agent(agent_id)
    trial = rig.call(reviewer, "submit_checker_trial", template="poisson", seeds=[0])["trials"][0]["id"]  # fmt: skip
    rig.sub.results[trial] = RunResult(server="visible", started_at=NOW, finished_at=NOW, exit_code=0)  # fmt: skip
    for state in ("approved", "queued", "running", "finished", "invalid"):
        rig.sub.move([trial], state)
    tests, why = rig.checkers.own_test_runs(agent_id)
    assert (tests, why) == ({"passed": 1, "failed": 0}, None), (tests, why)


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


def test_a_submission_is_one_event_that_each_addressee_reads_once_and_no_one_else(rig):
    """D-186: ``Checkers.store`` writes one ``audit.submitted`` for the author and the postdoc, not one for each (the console showed two lines)."""
    agent_id = rig.skeptic()
    rig.sessions.start(agent_id)
    assert rig.call(rig.agent(agent_id), "write_audit", **audit_fields())["ok"]
    rig.checkers.pool.shutdown(wait=True)
    assert len(rig.events("audit.submitted")) == 1
    for who, lines in (("student1-g1", 1), ("postdoc", 1), ("student2-g1", 0)):
        assert sum("audit.submitted" in line for _, _, line in rig.view.items(who, 0)[1]) == lines, who  # fmt: skip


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
