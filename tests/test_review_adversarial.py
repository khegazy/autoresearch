"""Adversarial tests of package C (code review; interface spec Sec. 5.5.3, D-134, D-135), written to fail where the package is wrong.

Each test states the rule it holds the code to. The rig is ``test_review.rv`` (package K's rig at phase 2, real git repositories,
the real tool handler); no Claude session and no Slurm job runs.
"""

from __future__ import annotations

import re

from autoresearch import checkers as checkers_module
from autoresearch.records import Approach, write_record
from autoresearch.trial import utc_now

from test_checkers import git, make_rig  # noqa: F401  (``make_rig`` is a fixture)
from test_review import REPORT, rv  # noqa: F401  (``rv`` is a fixture)


def started(rig) -> list[str]:
    """Every reviewer the lab ever assigned, submitted or not."""
    return sorted(p.parent.name for p in (rig.sub.state_dir / "agents").glob("reviewer-*/assignment.json"))  # fmt: skip


def rewrite(rig, tag: str) -> str:
    """Force-push A-001's branch to a new history: the baseline plus the head's change and a one-line edit, so no commit or tree is reused."""
    git(rig.project, "checkout", "-q", "--detach", rig.base)
    (rig.project / "feature.py").write_text("".join(f"line {i}\n" for i in range(450)) + f"# {tag}\n")  # fmt: skip
    git(rig.project, "add", "-A"), git(rig.project, "commit", "-qm", f"rewritten {tag}")
    sha = git(rig.project, "rev-parse", "HEAD")
    git(
        rig.project, "push", "-q", rig.mirror, f"+{sha}:refs/heads/idea/1"
    )  # gate 3 publishes with ``+``: a force-push is allowed
    return sha


# ----------------------------------------------------------------------------- the one recheck (Plan L948)


def test_a_failed_recheck_cannot_itself_be_rechecked(rv):  # noqa: F811
    """Plan L948: "the author ... fixes them, and the reviewer rechecks once". A failed recheck is not a new failed review with its own recheck."""
    rv.nominate(rv.head)
    rv.review("fail")  # RV-001
    fix1 = rv.commit("fix1")
    rv.nominate(fix1)
    assert rv.assignment("reviewer-RV-002").detail["recheck_of"] == ["RV-001"]
    rv.review("fail")  # RV-002, the one recheck, failed
    fix2 = rv.commit("fix2")
    got = rv.call(rv.student, "request_review", commit_range=f"{fix1}..{fix2}", purpose="p", recheck_of="RV-002")  # fmt: skip
    assert got.get("code") == "review_failed", (
        got
    )  # D-135 (a): a failed recheck ends the chain, and the code is review_failed
    assert rv.pending() == []


def test_rewriting_the_branch_after_a_failure_does_not_buy_fresh_reviews(rv):  # noqa: F811
    """Sec. 5.5.3, item 5: "The limit holds whatever the author commits". After RV-001 fails, a force-pushed history that no longer holds
    the failed head (with a one-line edit, so the tree differs) may start one fresh review (the student abandoned the failed code, D-134 second
    addendum, item 9) and no more: two failed reviews end the approach, not an unlimited series of fresh, non-recheck reviews."""
    rv.nominate(rv.head)
    rv.review("fail")  # RV-001
    for n in range(3):
        sha = rewrite(rv, f"try {n}")
        rv.nominate(sha)
        if rv.pending():
            rv.review("fail")
    fresh = [a for a in started(rv) if not rv.assignment(a).detail.get("recheck_of")]
    assert len(started(rv)) == 2 and fresh == started(rv), [(a, rv.assignment(a).target, rv.assignment(a).detail.get("recheck_of")) for a in started(rv)]  # fmt: skip


def test_a_recheck_the_lab_wrote_at_a_limit_does_not_use_up_the_one_recheck(rv):  # noqa: F811
    """Sec. 5.5.3, item 2 and D-134: a review the lab wrote at a checker's limit has no failed range, "so the next trigger starts another
    review". The same must hold for a recheck: the reviewer ran out of calls, the author's fix was never judged."""
    rv.nominate(rv.head)
    rv.review("fail")  # RV-001
    fix = rv.commit("fix")
    assert rv.nominate(fix)["code"] == "review_pending"  # RV-002, the recheck
    rv.checkers.write_limit_record("reviewer-RV-002", rv.assignment("reviewer-RV-002"))
    got = rv.nominate(fix)
    assert got["code"] == "review_pending" and "RV-003" in got["reason"], (
        got
    )  # built: ``invalid``, "RV-001 has had its one recheck"
    assert rv.assignment("reviewer-RV-003").detail["recheck_of"] == ["RV-001"]


# ------------------------------------------------------------------------------------ coverage


def test_reviews_submitted_in_the_same_second_keep_their_submission_order(
    rv,  # noqa: F811
    monkeypatch,
):
    """Sec. 5.5.3, item 2: a later pass does not cure a failed range. ``created_at`` has one-second resolution and ties fall back to the
    id, so a fail (RV-002) submitted before a pass (RV-001) in the same second is taken as the other order, and the commit RV-002 found
    faulty counts."""
    monkeypatch.setattr(checkers_module, "utc_now", lambda: utc_now(1_900_000_000))
    trial = rv.scored(rv.head)
    rv.nominate(rv.head)  # RV-001: base..head
    rv.commit("second")
    rv.call(
        rv.student, "submit_report", **REPORT
    )  # RV-002: base..second, which holds head
    rv.review("fail", "reviewer-RV-002")  # submitted first: head is in its failed range
    rv.review("pass", "reviewer-RV-001")  # submitted second, same second
    cov = rv.checkers.coverage(rv.sub.find(Approach, "A-001")[0])
    assert rv.head not in cov.covered and rv.sub.state(trial) == "scored", (cov.failed, rv.sub.state(trial))  # fmt: skip


def test_a_commit_that_failed_review_in_one_approach_does_not_count_in_another(rv):  # noqa: F811
    """Sec. 5.5.3, item 1: "A nomination ... whose commit lies in the range of a failed review that no later passed review covers is
    refused with review_failed". Failed ranges are kept per approach (``detail["approach"]``), so the same student's second approach,
    whose branch holds the failed commit, gets a fresh review of it with no recheck limit."""
    rv.nominate(rv.head)
    rv.review("fail")  # RV-001 of A-001 over base..head
    first = rv.sub.find(Approach, "A-001")[0]
    write_record(
        rv.p.notebook, first.model_copy(update={"id": "A-002", "branch": "idea/2"})
    )
    git(rv.project, "push", "-q", rv.mirror, f"{rv.head}:refs/heads/idea/2")
    rv.sub.fetch = lambda agent, approach, bundle: rv.head
    rv.submit("A-002", seeds=[1])
    got = rv.call(rv.student, "nominate_candidate", approach="A-002", commit=rv.head)
    assert got.get("code") == "review_failed" and "RV-001" in got.get("reason", ""), got
    assert rv.pending() == []


def test_a_pending_review_is_named_only_for_a_commit_it_can_cover(rv):  # noqa: F811
    """D-135 (1): a passed review covers only its head and commits with its tree. A nomination of an intermediate commit while the
    whole-change review is pending is told to wait for that review ("Try again after the review is submitted"), which can never cover it."""
    middle = rv.head
    rv.scored(middle)
    rv.commit("second")
    rv.call(rv.student, "submit_report", **REPORT)  # RV-001: base..second, pending
    got = rv.nominate(middle)
    named = re.search(r"RV-\d+", got["reason"]).group()
    head = rv.assignment(f"reviewer-{named}").target.split("..")[1]
    assert git(rv.project, "rev-parse", f"{head}^{{tree}}") == git(rv.project, "rev-parse", f"{middle}^{{tree}}"), (named, got)  # fmt: skip


# ------------------------------------------------------------------------------------ counting


def test_counting_does_not_undo_a_move_from_counted_back_to_reviewed(rv):  # noqa: F811
    """Spec Sec. 4 and phase2 Sec. 2.4: ``counted`` goes back to ``reviewed`` on a blocking tag. ``Checkers.count`` takes every ``reviewed``
    trial with a covered commit to ``counted`` at the next step, so such a move lasts one step (latent until packages F and G add tags)."""
    trial = rv.scored(rv.head)
    rv.nominate(rv.head)
    rv.review("pass")
    assert rv.sub.state(trial) == "counted"
    rv.sub.move([trial], "reviewed")  # what a blocking tag does
    rv.checkers.step()
    assert rv.sub.state(trial) == "reviewed"
