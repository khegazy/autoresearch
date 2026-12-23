"""Adversarial tests of the early review, the hold, the exemptions and the minor flag (Q-REVIEW-1, D-134 addendum; spec Sec. 5.5.3). Research-grade.

Each test names a defect found in review of package C and fails until it is fixed. The rig is that of ``test_review_early``.
"""

# ruff: noqa: F811
from __future__ import annotations

from test_checkers import git, make_rig  # noqa: F401  (``make_rig`` is a fixture)
from test_review import (  # noqa: F401  (``rv`` is a fixture)
    REPORT,
    rv,
    second_approach,
    side_branch,
)
from test_review_early import (
    approach,
    batch,
    configure,
    covered,
    lines,
    minor_rig,
    refused,
    reviewed,
)


def test_a_minor_batch_on_a_commit_above_a_failed_commit_is_refused(rv):
    """Spec Sec. 5.5.3, item 6 and ``Checkers.hold`` step 2: a failed commit is refused "minor or not". A comment added on top of the failed
    commit makes a new commit that ``review_of`` (without ``start``) calls ``uncovered``, so ``minor`` runs it, again and again, on the code the
    reviewer failed."""
    minor_rig(rv)
    bad = rv.commit("m.py", lines(3) + lines(5, "y"))
    batch(rv, bad)  # the first batch starts the early review
    rv.review("fail")
    assert (
        refused(rv, bad, minor=True, seeds=[1]).code == "review_failed"
    )  # the control: the failed commit itself
    above = rv.commit(
        "m.py", lines(3) + lines(5, "y") + "# a comment\n"
    )  # 6 lines from the covered commit: within the cap
    for seed in (2, 3, 4):
        assert refused(rv, above, minor=True, seeds=[seed]).code == "review_failed"


def test_a_minor_change_is_not_measured_by_its_line_count_alone(rv):
    """The cap counts lines (``git diff --numstat``), not their length: one added line can hold any amount of code, so ``minor`` runs a
    change of any size without a review or a hold (the owner's "minor changes that do not significantly impact the behavior")."""
    minor_rig(rv)
    program = "\n".join(f"v{i} = {i} * 2" for i in range(2000))
    sha = rv.commit(
        "m.py", lines(3) + f"exec({program!r})\n"
    )  # one line, two thousand statements
    error = refused(rv, sha, minor=True)
    assert error.code == "unreviewed"


def test_a_configuration_glob_that_matches_python_code_does_not_skip_its_review(rv):
    """``is_config`` is ``fnmatch``: ``conf/*`` (the natural glob for a Hydra ``conf/`` folder, which may hold structured configs as ``.py``)
    also matches ``conf/model.py``. A configuration-only commit skips the early review, so code must never count as configuration."""
    configure(rv, config_paths=["conf/*"])
    (rv.project / "conf").mkdir()
    reviewed(rv, "conf/run.yaml", "lr: 0.1\n")
    sha = rv.commit("conf/model.py", "import os\n\nos.environ['ANYTHING'] = '1'\n")
    assert not covered(rv, sha)
    assert batch(rv, sha)["trials"] and rv.pending() == ["reviewer-RV-002"]


def test_a_configuration_change_that_names_the_code_to_run_is_not_covered_and_waits_for_its_review(
    rv,
):
    """In a Hydra project a YAML file names callables (``_target_``, ``_args_``), so a configuration-only commit can run any code, for
    example ``builtins.exec``. The owner's ruling of 23 Dec 2026: such a commit is never covered without a review; it skips the early
    review (like a minor change without the cap) and the review before a report covers it."""
    configure(rv, config_paths=["conf/*.yaml"])
    (rv.project / "conf").mkdir()
    reviewed(rv, "conf/model.yaml", "_target_: model.Net\nwidth: 64\n")
    sha = rv.commit(
        "conf/model.yaml",
        '_target_: builtins.exec\n_args_:\n  - \'import os; os.environ["X"] = "1"\'\n',
    )
    assert not covered(rv, sha)
    assert batch(rv, sha)["trials"] and rv.pending() == []  # the owner's ruling


def test_a_report_refused_for_its_swept_keys_starts_no_review(rv):
    """The merge of package E (6c03612) put E's ``swept`` refusal after C's ``report_review``, which starts a reviewer session: a report the lab
    refuses has already started the whole-change review of the approach (a refused call should change nothing)."""
    sha = rv.commit("a.py", "a = 1\n")
    t = rv.scored(sha)
    made = rv.call(
        rv.student,
        "submit_report",
        **{**REPORT, "trial_ids": [t], "swept": [f"k{i}" for i in range(21)]},
    )
    assert made["code"] == "invalid" and "swept" in made["reason"], made
    assert rv.pending() == []


def test_the_hold_names_failed_content_of_another_approach_below_the_commit_with_review_failed(
    rv,
):
    """A batch of A-002 on a commit above a failed (non-head) commit of A-001's failed range: ``review_of`` with ``start`` returns ``failed``,
    but ``hold`` then calls ``require`` without ``start``, which says ``uncovered`` and refuses with ``unreviewed`` ("try again after the review is
    submitted"), naming no review: the student waits for a review that was never started."""
    bad = rv.commit("a.py", "a = 1\n")
    rv.checkers.review_of(
        approach(rv),
        [bad],
        {"kind": "request", "requested_by": "lab_manager", "purpose": "p"},
    )
    rv.review(
        "fail"
    )  # RV-001 fails base..bad, which holds the rig's own head commit too
    below = side_branch(rv, rv.head)  # on a failed commit that is not the failed head
    second_approach(rv, below)
    error = refused(rv, below, approach="A-002", seeds=[2])
    assert error.code == "review_failed" and "RV-001" in error.reason, error
