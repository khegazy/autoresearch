"""Adversarial re-review of package C's coverage (interface spec Sec. 5.5.3, D-135), written to fail where the package is wrong.

Each test is a sequence of student actions on the rig of ``test_review.rv`` (real git repositories, the real tool handlers).
"""

from __future__ import annotations

from autoresearch.records import Approach, write_record
from autoresearch.submission import SubmitTrial

from test_checkers import git, make_rig  # noqa: F401  (``make_rig`` is a fixture)
from test_review import rv  # noqa: F401  (``rv`` is a fixture)


def second_approach(rig, parent: str, name: str) -> str:
    """Make A-002 (branch ``idea/2``, same student) whose branch is one new commit on ``parent``; return that commit."""
    git(rig.project, "checkout", "-q", "--detach", parent)
    (rig.project / name).write_text(f"{name}\n")
    git(rig.project, "add", "-A"), git(rig.project, "commit", "-qm", name)
    sha = git(rig.project, "rev-parse", "HEAD")
    first = rig.sub.find(Approach, "A-001")[0]
    write_record(rig.p.notebook, first.model_copy(update={"id": "A-002", "branch": "idea/2"}))  # fmt: skip
    git(rig.project, "push", "-q", rig.mirror, f"+{sha}:refs/heads/idea/2")
    return sha


def nominate_second(rig, sha: str) -> dict:
    """Nominate ``sha`` under A-002 after a trial there (the nomination starts A-002's review)."""
    rig.sub.fetch = lambda agent, approach, bundle: sha
    rig.sub.submit_trial(rig.student, SubmitTrial(template="poisson", seeds=[1], approach="A-002"))  # fmt: skip
    return rig.call(rig.student, "nominate_candidate", approach="A-002", commit=sha)


def covered(rig, approach: str = "A-001") -> dict:
    return rig.checkers.coverage(rig.sub.find(Approach, approach)[0]).covered


def test_a_merge_of_a_head_that_fails_later_in_another_approach_is_not_covered(rv):  # noqa: F811
    """Rule: a failed review blocks every commit that descends from its head, in every approach, unless a sound recheck covers it.
    A-001 merges A-002's unreviewed commit FB (merge M), and A-001's review of base..M passes; then A-002's review of FB fails.
    M holds FB's faulted code, yet stays covered in A-001, and the postdoc gets no overlap news (``store`` looks only at A-002's heads)."""
    fb = second_approach(rv, rv.base, "b.py")
    git(rv.project, "checkout", "-q", "--detach", rv.head)
    git(rv.project, "merge", "-q", "--no-edit", fb)
    m = git(rv.project, "rev-parse", "HEAD")
    git(rv.project, "push", "-q", rv.mirror, f"+{m}:refs/heads/idea/1")
    rv.nominate(m)
    rv.review("pass")  # RV-001 of A-001: base..M
    assert m in covered(rv)
    nominate_second(rv, fb)
    rv.review("fail")  # RV-002 of A-002: base..FB
    news = [e for e in rv.events("review.submitted") if e["subject"] == "RV-002" and e["data"].get("earlier_reviews")]  # fmt: skip
    assert m not in covered(rv) or news, (
        "M holds FB's failed change, counts in A-001, and nobody is told"
    )


def test_a_failure_in_another_approach_does_not_take_away_this_approachs_passed_head(
    rv,  # noqa: F811
):
    """Spec Sec. 5.5.3, item 2: "A failed review never takes away coverage that an earlier passed review gave". A-002 branches from
    A-001's passed head H and its review (base..FB, which holds H) fails: H is in A-002's failed range (D-135 (3) takes no pass of
    A-001 off it), so H, A-001's trials at it and every pass of A-001 built on H lose coverage for good. A correct A-001 is blocked by a
    sibling. (Raised for a ruling: D-135 (3) and item 2 conflict here.)"""
    rv.nominate(rv.head)
    rv.review("pass")  # RV-001 of A-001 covers H
    fb = second_approach(rv, rv.head, "b.py")
    nominate_second(rv, fb)
    rv.review("fail")  # RV-002 of A-002: base..FB, holds H
    assert rv.head in covered(rv), (
        "A-001's passed head H was taken away by A-002's failure"
    )


def test_a_revert_to_a_passed_tree_in_a_failed_range_does_not_take_away_the_pass_or_poison_the_recheck(
    rv,  # noqa: F811
):
    """Spec Sec. 5.5.3, item 2 (a failed review never takes away an earlier pass of the same approach). RV-001 passes base..H. The
    student commits X, reverts it (R has H's tree) and nominates R: RV-002 (H..R) fails. H's tree is now a failed tree, so H loses its
    coverage; and the recheck of RV-002 (R..G) is sound only if H is covered, so a correct fix whose recheck passes still covers nothing."""
    rv.nominate(rv.head)
    rv.review("pass")  # RV-001 covers H
    rv.commit("bad.py")
    git(rv.project, "rm", "-q", "bad.py"), git(rv.project, "commit", "-qm", "revert")
    r = git(rv.project, "rev-parse", "HEAD")
    git(rv.project, "push", "-q", rv.mirror, f"{r}:refs/heads/idea/1")
    assert git(rv.project, "rev-parse", f"{r}^{{tree}}") == git(rv.project, "rev-parse", f"{rv.head}^{{tree}}")  # fmt: skip
    rv.nominate(r)
    rv.review("fail")  # RV-002: H..R
    g = rv.commit("fix.py")
    rv.nominate(g)
    assert rv.assignment("reviewer-RV-003").detail["recheck_of"] == ["RV-002"]
    rv.review("pass")  # RV-003, the recheck: R..G
    cov = covered(rv)
    assert rv.head in cov and g in cov, (rv.head in cov, g in cov)
