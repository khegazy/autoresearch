"""Early review, per-commit vouching, exemptions and the minor flag (Q-REVIEW-1, D-134 addendum; interface spec Sec. 5.5.3). Research-grade.

The rig is that of ``test_review`` (real git repositories, the real ``Sessions`` over fakes, a reviewer played through its own tools). ``batch`` is a
student's ``submit_trial`` with the lab's early review and hold switched on (the other tests of package C leave them off).
"""

# ruff: noqa: F811
from __future__ import annotations

import pytest
from autoresearch.checkers import numstat
from autoresearch.lab_tools import Refusal
from autoresearch.records import Approach, Review, list_records
from autoresearch.submission import CheckersConfig, ReviewerLimits

from helpers import make_agent
from test_checkers import (  # noqa: F401  (``make_rig`` is a fixture)
    audited,
    cover,
    finish_test_run,
    git,
    make_rig,
    review_fields,
)
from test_review import REPORT, rv  # noqa: F401  (``rv`` is a fixture)


def approach(rv):
    return rv.sub.find(Approach, "A-001")[0]


def batch(rv, sha, **fields):
    """A student's batch at ``sha`` with the early review and the hold on."""
    rv.sub.fetch = lambda agent, approach, bundle: sha
    return rv.submit(early=True, **fields)


def refused(rv, sha, **fields):
    with pytest.raises(Refusal) as error:
        batch(rv, sha, **fields)
    return error.value


def configure(rv, **reviewer):
    """Change ``checkers.reviewer`` of the running lab."""
    rv.sub.lab = rv.sub.lab.model_copy(update={"checkers": CheckersConfig(reviewer=ReviewerLimits(max_tool_calls=200, max_minutes=90, **reviewer))})  # fmt: skip


def lines(n, tag="x"):
    return "".join(f"{tag} {i}\n" for i in range(n))


# ------------------------------------------------------------------------------- the early review and its hold


def test_the_first_batch_on_new_code_runs_and_starts_its_review_and_further_batches_wait_until_it_passes(
    rv,
):
    sha = rv.commit("a.py", "a = 1\n")
    first = batch(rv, sha)
    assert first["trials"][0]["id"] and rv.pending() == [
        "reviewer-RV-001"
    ]  # it ran, and the review started
    a = rv.assignment("reviewer-RV-001")
    assert (a.kind, a.detail["requested_by"], a.detail["approach"], a.detail["commits"]) == ("first_batch", "lab_manager", "A-001", [sha])  # fmt: skip
    again = refused(rv, sha, seeds=[1])
    assert (
        again.code == "review_pending"
        and "RV-001" in again.reason
        and "not been submitted" in again.reason
    ), again
    assert (
        rv.pending() == ["reviewer-RV-001"] and len(rv.sub.runs) == 2
    )  # nothing new started: the rig's own trial and the first batch
    rv.review("pass")
    assert batch(rv, sha, seeds=[1])["trials"]  # released
    assert rv.pending() == []


def test_a_failed_early_review_refuses_the_commit_with_review_failed(rv):
    sha = rv.commit("a.py", "a = 1\n")
    batch(rv, sha)
    rv.review("fail")
    error = refused(rv, sha, seeds=[1])
    assert error.code == "review_failed" and "RV-001" in error.reason


def test_a_student_may_abandon_failed_code_and_start_over_and_the_approach_ends_after_two_failed_reviews(
    rv,
):
    bad = rv.commit("a.py", "a = 1\n")
    batch(rv, bad)
    rv.review("fail")
    assert refused(rv, bad, seeds=[1]).code == "review_failed"
    git(
        rv.project, "reset", "-q", "--hard", rv.base
    )  # abandon: back to a covered commit (the baseline), new code
    fresh = rv.commit(
        "a.py", "a = 2\n"
    )  # neither the failed commit nor the tree of one
    assert batch(rv, fresh)["trials"] and rv.pending() == ["reviewer-RV-002"]
    a = rv.assignment("reviewer-RV-002")
    assert (a.kind, a.detail["recheck_of"], a.target.split("..")[0]) == (
        "first_batch",
        [],
        rv.base,
    )  # a normal early review, not a recheck
    rv.review("fail")
    git(rv.project, "reset", "-q", "--hard", rv.base)
    third = rv.commit("a.py", "a = 3\n")
    error = refused(rv, third)
    assert error.code == "review_failed" and "two failed reviews" in error.reason, (
        error
    )  # two failed reviews in total end the approach
    assert rv.pending() == []


def test_one_early_review_is_open_for_an_approach_and_a_batch_on_another_new_commit_waits_for_it(
    rv,
):
    first, second = rv.commit("a.py", "a = 1\n"), rv.commit("b.py", "b = 1\n")
    batch(rv, first)
    held = refused(rv, second)
    assert (
        held.code == "review_pending"
        and "RV-001" in held.reason
        and "early review" in held.reason
    ), held
    assert rv.pending() == ["reviewer-RV-001"]
    rv.review("pass")  # covers the first commit only
    assert batch(rv, second)["trials"] and rv.pending() == [
        "reviewer-RV-002"
    ]  # a second early review, of the change since the first
    assert rv.assignment("reviewer-RV-002").target == f"{first}..{second}"


def test_a_covered_commit_needs_no_early_review(rv):
    cover(rv, rv.head)
    assert batch(rv, rv.head)["trials"] and rv.pending() == []
    assert (
        batch(rv, rv.base)["trials"] and rv.pending() == []
    )  # the problem's baseline commit is covered


# ------------------------------------------------------------------------------------------- per-commit verdicts


def three_commit_report(rv):
    """Three commits on the approach's branch, a scored trial at each, and a report of all three: one review starts."""
    c1, c2, c3 = (
        rv.commit("a.py", "a = 1\n"),
        rv.commit("b.py", "b = 1\n"),
        rv.commit("c.py", "c = 1\n"),
    )
    trials = [rv.scored(c) for c in (c1, c2, c3)]
    made = rv.call(rv.student, "submit_report", **{**REPORT, "trial_ids": trials})
    assert made["ok"], made
    return (c1, c2, c3), trials, made["report"]


def test_one_session_vouches_for_the_three_commits_of_a_report(rv):
    (c1, c2, c3), trials, report = three_commit_report(rv)
    assert rv.pending() == ["reviewer-RV-001"] and rv.assignment("reviewer-RV-001").detail["commits"] == [c3, c1, c2]  # fmt: skip
    review = rv.review("pass", vouched=[c1, c2, c3])
    assert (
        len(list_records(rv.p.notebook, Review)) == 1 and rv.pending() == []
    )  # one session in all
    assert {c1, c2, c3} <= set(rv.checkers.coverage(approach(rv)).covered)
    assert all(rv.sub.state(t) == "counted" for t in trials)
    audited(rv, report)
    assert rv.call(make_agent("postdoc", "postdoc"), "record_verdict", report=report, accept=True, verdict="good")["ok"]  # fmt: skip
    assert review == "RV-001"


def test_a_commit_the_pass_does_not_vouch_for_stays_uncovered(rv):
    (c1, c2, c3), trials, _ = three_commit_report(rv)
    rv.review("pass", vouched=[c1, c3])  # c2 is left out: say, a fix came later
    covered = rv.checkers.coverage(approach(rv)).covered
    assert c1 in covered and c3 in covered and c2 not in covered
    assert [rv.sub.state(t) for t in trials] == ["counted", "scored", "counted"]


def test_vouching_is_checked_at_submit_review(rv):
    (c1, c2, _), _, _ = three_commit_report(rv)
    reviewer = rv.agent("reviewer-RV-001")
    outside = "0" * 40
    got = rv.call(
        reviewer, "submit_checker_trial", template="poisson", seeds=[0], commit=outside
    )
    assert (
        got["code"] == "invalid" and "vouch" in got["reason"]
    )  # a run at a commit the lab did not ask about is refused
    rv.call(reviewer, "submit_checker_trial", template="poisson", seeds=[0], commit=c1)
    assert rv.call(reviewer, "submit_checker_trial", template="poisson", seeds=[0], commit=c1, branch_tip=True)["code"] == "invalid"  # fmt: skip
    finish_test_run(rv, "reviewer-RV-001", 0)
    base = {"findings": [], "tests_added": []}
    assert "range" in rv.call(reviewer, "submit_review", **review_fields(verdict="pass", vouched=[outside], **base))["reason"]  # fmt: skip
    untested = rv.call(
        reviewer, "submit_review", **review_fields(verdict="pass", vouched=[c2], **base)
    )
    assert (
        untested["code"] == "invalid" and "review_test" in untested["reason"]
    )  # c2 has no run of its own
    assert rv.call(reviewer, "submit_review", **review_fields(verdict="fail", vouched=[c1]))["code"] == "invalid"  # only a pass vouches  # fmt: skip
    rv.call(
        reviewer, "submit_checker_trial", template="poisson", seeds=[0]
    )  # a run at the head, the newest batch
    finish_test_run(rv, "reviewer-RV-001", 0)
    assert rv.call(reviewer, "submit_review", **review_fields(verdict="pass", vouched=[c1], **base))["ok"]  # fmt: skip


def test_a_pass_rests_on_the_runs_at_the_head_not_on_a_newer_run_at_another_commit(rv):
    """Security scan: a failed run at the head followed by a passing run at another commit to vouch for let a pass through."""
    (c1, _, _), _, _ = three_commit_report(rv)
    reviewer, base = rv.agent("reviewer-RV-001"), {"findings": [], "tests_added": []}
    rv.call(
        reviewer, "submit_checker_trial", template="poisson", seeds=[0]
    )  # at the head
    finish_test_run(rv, "reviewer-RV-001", 1)
    rv.call(
        reviewer, "submit_checker_trial", template="poisson", seeds=[0], commit=c1
    )  # newer, at c1
    finish_test_run(rv, "reviewer-RV-001", 0)
    refused = rv.call(
        reviewer, "submit_review", **review_fields(verdict="pass", vouched=[c1], **base)
    )
    assert refused["code"] == "invalid" and "has not passed" in refused["reason"]
    rv.call(reviewer, "submit_checker_trial", template="poisson", seeds=[0])
    finish_test_run(rv, "reviewer-RV-001", 0)
    assert rv.call(reviewer, "submit_review", **review_fields(verdict="pass", vouched=[c1], **base))["ok"]  # fmt: skip


def test_a_pass_with_runs_only_at_other_commits_is_refused(rv):
    (c1, _, _), _, _ = three_commit_report(rv)
    reviewer = rv.agent("reviewer-RV-001")
    rv.call(reviewer, "submit_checker_trial", template="poisson", seeds=[0], commit=c1)
    finish_test_run(rv, "reviewer-RV-001", 0)
    refused = rv.call(
        reviewer,
        "submit_review",
        **review_fields(verdict="pass", vouched=[c1], findings=[], tests_added=[]),
    )
    assert refused["code"] == "invalid" and "head of your range" in refused["reason"]


# ------------------------------------------------------------------------------------------------ severity


def test_a_fail_needs_a_blocker_or_major_finding_and_a_pass_may_carry_minor_ones(rv):
    sha = rv.commit("a.py", "a = 1\n")
    rv.scored(sha)
    rv.checkers.review_of(
        approach(rv),
        [sha],
        {"kind": "request", "requested_by": "lab_manager", "purpose": "p"},
    )
    reviewer = rv.agent("reviewer-RV-001")
    rv.call(reviewer, "submit_checker_trial", template="poisson", seeds=[0])
    finish_test_run(rv, "reviewer-RV-001", 0)
    minor = {
        "severity": "minor",
        "location": "a.py",
        "description": "a nit",
        "test": "",
    }
    major = {**minor, "severity": "major"}
    only_minor = rv.call(
        reviewer, "submit_review", **review_fields(verdict="fail", findings=[minor])
    )
    assert (
        only_minor["code"] == "invalid" and "blocker or major" in only_minor["reason"]
    )
    assert rv.call(reviewer, "submit_review", **review_fields(verdict="fail", findings=[]))["code"] == "invalid"  # fmt: skip
    pass_major = rv.call(
        reviewer, "submit_review", **review_fields(verdict="pass", findings=[major])
    )
    assert pass_major["code"] == "invalid" and "major" in pass_major["reason"]
    assert rv.call(reviewer, "submit_review", **review_fields(verdict="pass", findings=[minor, {**minor, "description": "another"}]))["ok"]  # fmt: skip
    news = [e for e in rv.events("review.submitted") if e["subject"] == "RV-001"]
    assert news and all("2 minor findings" in e["summary"] and "pass" in e["summary"] for e in news)  # the author is told; the text itself is in the notebook  # fmt: skip
    assert sha in rv.checkers.coverage(approach(rv)).covered


def test_a_finding_has_one_of_three_severities(rv):
    sha = rv.commit("a.py", "a = 1\n")
    rv.scored(sha)
    rv.checkers.review_of(
        approach(rv),
        [sha],
        {"kind": "request", "requested_by": "lab_manager", "purpose": "p"},
    )
    bad = {"severity": "high", "location": "a.py", "description": "d", "test": ""}
    got = rv.call(
        rv.agent("reviewer-RV-001"),
        "submit_review",
        **review_fields(verdict="fail", findings=[bad]),
    )
    assert got["ok"] is False


# ------------------------------------------------------------------------------------------------ exemptions


def reviewed(rv, name, text):
    """A commit that passed review (the base of the exempt changes below)."""
    sha = rv.commit(name, text)
    cover(rv, sha)
    return sha


def covered(rv, sha):
    return rv.checkers.review_of(approach(rv), [sha])[2] == "covered"


def test_a_docstring_only_or_layout_only_change_of_code_is_covered_and_a_one_character_change_is_not(
    rv,
):
    reviewed(rv, "m.py", 'def f(x):\n    """Old."""\n    return x + 1\n')
    doc = rv.commit("m.py", 'def f(x):\n    """Better words."""\n    return x + 1\n')
    assert covered(rv, doc)
    layout = rv.commit(
        "m.py",
        'def f(x):\n    """Better words."""\n    # a comment\n    return  (x + 1)\n',
    )  # comment, spaces, brackets: the same tree
    assert covered(rv, layout)
    assert not covered(
        rv, rv.commit("m.py", 'def f(x):\n    """Better words."""\n    return x + 2\n')
    )  # one character of code


def test_a_string_that_is_not_a_docstring_and_code_that_does_not_parse_are_not_cosmetic(
    rv,
):
    good = reviewed(rv, "m.py", 'def f():\n    """Doc."""\n    return "a"\n')
    assert not covered(
        rv, rv.commit("m.py", 'def f():\n    """Doc."""\n    return "b"\n')
    )
    git(rv.project, "reset", "-q", "--hard", good)  # back to the reviewed commit
    broken = rv.commit("m.py", "def f(:\n")
    assert not covered(rv, broken)
    assert not covered(
        rv, rv.commit("m.py", "def f(:\n  # comment\n")
    )  # neither is a change of code that does not parse


def test_markdown_and_rst_changes_are_covered_when_modified_and_not_when_added_or_deleted(
    rv,
):
    reviewed(rv, "README.md", "one\n")
    reviewed(rv, "notes.rst", "one\n")
    assert covered(rv, rv.commit("README.md", "two\n")) and covered(
        rv, rv.commit("notes.rst", "two\n")
    )
    assert not covered(rv, rv.commit("NEW.md", "added\n"))  # added
    git(rv.project, "rm", "-q", "notes.rst"), git(rv.project, "commit", "-qm", "delete")
    assert not covered(rv, git(rv.project, "rev-parse", "HEAD"))  # deleted


def test_an_exempt_change_needs_every_changed_file_to_be_exempt_and_one_parent(rv):
    reviewed(rv, "m.py", "x = 1\n")
    reviewed(rv, "NOTES.md", "one\n")
    (rv.project / "NOTES.md").write_text("two\n")
    mixed = rv.commit(
        "m.py", "x = 2\n"
    )  # a cosmetic change in the same commit as one real change
    assert not covered(rv, mixed)
    git(rv.project, "reset", "-q", "--hard", git(rv.project, "rev-parse", "HEAD~1"))
    side = rv.commit("NOTES.md", "three\n")
    git(rv.project, "checkout", "-q", "--detach", rv.head)
    rv.commit("D.md", "b: 1\n")
    git(rv.project, "merge", "-q", "--no-ff", "-m", "merge", side)
    assert not covered(
        rv, git(rv.project, "rev-parse", "HEAD")
    )  # a merge has two parents


def test_an_exempt_commit_above_a_failed_commit_is_not_covered(rv):
    bad = rv.commit("m.py", "x = 1\n")
    rv.scored(bad)
    rv.checkers.review_of(
        approach(rv),
        [bad],
        {"kind": "request", "requested_by": "lab_manager", "purpose": "p"},
    )
    rv.review("fail")
    cfg = rv.commit("m.py", "x = 1  # a note\n")  # cosmetic, but on a failed commit
    assert not covered(rv, cfg)


def raw_commit(rv, name, data=None, mode=None, link=None):
    """Commit ``name`` with exactly ``data`` bytes (or as a symlink to ``link``, or with ``mode`` set) on the approach's branch."""
    path = rv.project / name
    if link is not None:
        path.unlink(missing_ok=True)
        path.symlink_to(link)
    else:
        if data is not None:
            path.write_bytes(data)
        if mode is not None:
            path.chmod(mode)
    git(rv.project, "add", "-A"), git(rv.project, "commit", "-qm", name)
    sha = git(rv.project, "rev-parse", "HEAD")
    git(rv.project, "push", "-qf", rv.mirror, f"{sha}:refs/heads/idea/1")
    return sha


@pytest.mark.parametrize(
    ("before", "after", "exempt"),
    [
        (b"x = 1\n", b"x = 1  # note\n", True),
        (b"x = 1\n", b"\xef\xbb\xbfx = 1  # a utf-8 byte order mark is utf-8\n", True),
        (b"# coding: utf-8\nx = 1\n", b"# coding: utf-8\nx = 1  # note\n", True),
        (
            b"x = 1\n",
            b"# -*- coding: utf-7 -*-\nx = 1\n",
            False,
        ),  # the interpreter would read other text than the lab compared
        (
            b"# -*- coding: latin-1 -*-\nx = 1\n",
            b"# -*- coding: latin-1 -*-\nx = 1  # note\n",
            False,
        ),
        (b"x = 1\n", b"# -*- coding: no-such-codec -*-\nx = 1\n", False),
        (
            b"x = '\xff'\n",
            b"x = '\xff'  # note\n",
            False,
        ),  # not UTF-8, no cookie: a syntax error
        (b"x = 1\n", b"x = 1\x00\n", False),
    ],
)
def test_a_python_file_is_compared_as_bytes_and_only_when_both_versions_are_utf8(
    rv, before, after, exempt
):
    reviewed(rv, "m.py", "z = 0\n")
    cover(
        rv, raw_commit(rv, "m.py", before)
    )  # the version before the change, itself reviewed
    assert covered(rv, raw_commit(rv, "m.py", after)) is exempt


def test_a_change_of_file_mode_or_type_is_not_exempt_whatever_the_file(rv):
    configure(rv, config_paths=["*.yaml"])
    reviewed(rv, "m.py", "x = 1\n")
    reviewed(rv, "NOTES.md", "one\n")
    reviewed(rv, "c.yaml", "a: 1\n")
    assert covered(
        rv, raw_commit(rv, "NOTES.md", b"two\n")
    )  # the control: a plain edit of a note
    for name, kwargs in (
        ("m.py", {"mode": 0o755}),  # an executable bit flipped
        ("c.yaml", {"mode": 0o755}),  # also for a configuration file
        ("NOTES.md", {"link": "m.py"}),  # a file turned into a symlink
        ("c.yaml", {"link": "/etc/passwd"}),
    ):
        sha = raw_commit(rv, name, **kwargs)
        assert not covered(rv, sha), (name, kwargs)
        git(rv.project, "reset", "-q", "--hard", git(rv.project, "rev-parse", "HEAD~1"))
        rv.sub.fetch = lambda agent, approach, bundle: git(
            rv.project, "rev-parse", "HEAD"
        )
    assert not covered(
        rv, raw_commit(rv, "new.yaml", link="m.py")
    )  # a symlink is never an added configuration file either


def test_a_large_python_file_is_never_parsed_and_any_failure_to_parse_means_not_exempt(
    rv, monkeypatch
):
    from autoresearch import checkers

    reviewed(rv, "big.py", "x = 1\n" + "# padding\n" * 20)
    monkeypatch.setattr(checkers, "MAX_EXEMPT_BYTES", 100)
    reviewed(rv, "small.py", "y = 1\n")
    assert covered(rv, rv.commit("small.py", "y = 1  # note\n"))  # under the cap
    parsed = []
    real = checkers.ast.parse
    monkeypatch.setattr(
        checkers.ast,
        "parse",
        lambda *args, **kwargs: parsed.append(1) or real(*args, **kwargs),
    )
    assert not covered(
        rv, rv.commit("big.py", "x = 1\n" + "# padding\n" * 20 + "# note\n")
    )  # over the cap
    assert not parsed  # and nothing was parsed
    monkeypatch.setattr(
        checkers.ast,
        "parse",
        lambda *args, **kwargs: (_ for _ in ()).throw(MemoryError()),
    )
    assert not covered(
        rv, rv.commit("small.py", "y = 1  # another note\n")
    )  # out of memory: not exempt, no crash


def yaml_commit(rv, name, text):
    return raw_commit(rv, name, text.encode() if isinstance(text, str) else text)


def test_the_default_base_of_a_review_is_the_covered_commit_that_leaves_the_smallest_range(
    rv,
):
    (c1, c2, _), _, _ = three_commit_report(rv)
    rv.review(
        "pass", vouched=[c1, c2]
    )  # c1 and c2 are covered by vouching; neither is a head
    git(rv.project, "checkout", "-q", "--detach", c2)
    side = raw_commit(rv, "side.py", b"s = 1\n")
    rv.sub.fetch = lambda agent, approach, bundle: side
    rv.checkers.review_of(
        approach(rv),
        [side],
        {"kind": "request", "requested_by": "lab_manager", "purpose": "p"},
    )
    assert (
        rv.assignment("reviewer-RV-002").target == f"{c2}..{side}"
    )  # not the head c3, which is not an ancestor, nor the baseline
    rv.review("pass")
    # and a commit covered by exemption is a base too: a comment on the reviewed side commit, then new code
    note = yaml_commit(rv, "side.py", b"s = 1  # note\n")
    new = raw_commit(rv, "new.py", b"n = 1\n")
    assert covered(rv, note)
    rv.checkers.review_of(
        approach(rv),
        [new],
        {"kind": "request", "requested_by": "lab_manager", "purpose": "p"},
    )
    assert rv.assignment("reviewer-RV-003").target == f"{note}..{new}"


def test_a_minor_batch_above_a_failure_that_a_passed_recheck_settled_runs(rv):
    configure(rv, minor_max_lines=20)
    bad = rv.commit("m.py", lines(3))
    batch(rv, bad)
    rv.review("fail")
    fix = rv.commit(
        "m.py", lines(3) + lines(2, "z")
    )  # descends from the failed head: its review is the recheck
    batch(rv, fix)
    assert rv.assignment("reviewer-RV-002").detail["recheck_of"] == ["RV-001"]
    rv.review("pass")
    above = rv.commit("m.py", lines(3) + lines(2, "z") + "# note\n")
    assert batch(rv, above, minor=True, seeds=[3])[
        "trials"
    ]  # the failure is settled in the chain of the covered fix


def test_a_changed_line_of_200_bytes_is_within_the_minor_cap_and_one_of_201_is_not_and_configuration_counts_too(
    rv,
):
    configure(rv, config_paths=["*.yaml"])
    reviewed(rv, "m.py", lines(3))
    reviewed(rv, "c.yaml", "a: 1\n")
    ok = rv.commit("m.py", lines(3) + "#" * 200 + "\n")
    assert batch(rv, ok, minor=True)["trials"]
    long = rv.commit("m.py", lines(3) + "#" * 201 + "\n")
    assert refused(rv, long, minor=True).code == "unreviewed"
    git(rv.project, "reset", "-q", "--hard", ok)
    (rv.project / "c.yaml").write_text("a: " + "x" * 500 + "\n")
    mixed = rv.commit("m.py", lines(3) + "#" * 200 + "\n" + "y = 1\n")
    assert (
        refused(rv, mixed, minor=True, seeds=[2]).code == "unreviewed"
    )  # a long line of configuration counts like any other when code changes too


@pytest.mark.parametrize(
    "separator",
    [
        b"\r",
        b"\x0b",
        b"\x0c",
        b"\x1c",
        b"\x1d",
        b"\x1e",
        "\x85".encode(),
        "\u2028".encode(),
        "\u2029".encode(),
    ],
)
def test_a_long_line_holding_a_separator_that_splitlines_knows_is_still_one_long_line(
    rv, separator
):
    minor_rig(rv)
    sha = raw_commit(
        rv, "m.py", lines(3).encode() + b"#" * 150 + separator + b"#" * 150 + b"\n"
    )
    assert refused(rv, sha, minor=True).code == "unreviewed"


def test_a_path_that_is_pathspec_magic_or_glob_is_read_as_a_name(rv):
    minor_rig(rv)
    sha = raw_commit(
        rv, ":(exclude)x.py", b"#" * 300 + b"\n"
    )  # as a pathspec this would match nothing: an empty diff
    assert refused(rv, sha, minor=True).code == "unreviewed"
    from autoresearch.checkers import Checkers

    assert Checkers.long_line(
        rv.sub.root / "project", rv.base, sha, ":(exclude)x.py"
    )  # read literally, it is the long line
    assert Checkers.long_line(
        rv.sub.root / "project", rv.base, sha, "no-such-file"
    )  # no change shown for a listed path: fails the cap


def test_a_minor_batch_on_a_commit_whose_review_is_pending_is_still_refused_above_failed_content(
    rv,
):
    minor_rig(rv)
    bad = rv.commit("m.py", lines(3) + lines(5, "y"))
    batch(rv, bad)
    rv.review("fail")
    above = rv.commit("m.py", lines(3) + lines(5, "y") + "# a comment\n")
    batch(rv, above)  # starts RV-002, the recheck: ``above`` is now pending
    assert len(rv.pending()) == 1  # the recheck of the failed early review
    assert refused(rv, above, minor=True, seeds=[3]).code == "review_failed"


@pytest.mark.parametrize("name", [b"bad\xff.py", b"caf\xe9.py"])
def test_a_path_that_is_not_utf8_fails_the_minor_cap_and_is_not_exempt(rv, name):
    minor_rig(rv)
    with open(rv.project.as_posix().encode() + b"/" + name, "wb") as f:
        f.write(b"x = 1\n")
    git(rv.project, "add", "-A"), git(rv.project, "commit", "-qm", "odd name")
    sha = git(rv.project, "rev-parse", "HEAD")
    git(rv.project, "push", "-qf", rv.mirror, f"{sha}:refs/heads/idea/1")
    error = refused(rv, sha, minor=True)
    assert (
        error.code == "unreviewed" and "binary" in error.reason
    )  # the path counts like a binary file
    assert not covered(rv, sha)  # and the change is not exempt


def test_two_paths_that_differ_only_in_undecodable_bytes_are_both_counted(rv):
    minor_rig(rv)
    for odd in (
        b"a\xfe.txt",
        b"a\xff.txt",
    ):  # replacement decoding would make both "a�.txt" and count one of them
        with open(rv.project.as_posix().encode() + b"/" + odd, "wb") as f:
            f.write(b"one\ntwo\n")
    git(rv.project, "add", "-A"), git(rv.project, "commit", "-qm", "two odd names")
    stats = numstat(rv.project, rv.base, git(rv.project, "rev-parse", "HEAD"))
    odd = {
        path: n
        for path, n in stats.items()
        if path.startswith("a") and path.endswith(".txt")
    }
    assert len(odd) == 2 and set(odd.values()) == {
        None
    }  # both listed, both failing the cap


# --------------------------------------------------------------------------------------------- the minor flag


def minor_rig(rv, **reviewer):
    """A reviewed commit with 3 lines of code, on which the flagged commits below are built."""
    configure(rv, **reviewer)
    return reviewed(rv, "m.py", lines(3))


def test_a_minor_batch_within_the_cap_runs_without_a_review_or_a_hold_and_the_flag_is_journaled(
    rv,
):
    minor_rig(rv)
    sha = rv.commit("m.py", lines(3) + lines(5, "y"))  # 5 lines added
    assert batch(rv, sha, minor=True)["trials"] and rv.pending() == []
    assert batch(rv, sha, minor=True, seeds=[1])["trials"]  # no hold either
    [event, _] = rv.events("trial.minor")
    assert (
        event["data"]["lines"] == 5
        and event["data"]["commit"] == sha
        and "minor" in event["summary"]
    )
    assert not covered(rv, sha)  # it stays uncovered
    assert batch(rv, sha)["trials"] and rv.pending() == [
        "reviewer-RV-002"
    ]  # a batch without the flag starts the review


def test_the_review_before_a_report_covers_a_flagged_commit_in_the_same_session(rv):
    minor_rig(rv)
    sha = rv.commit("m.py", lines(3) + lines(5, "y"))
    batch(rv, sha, minor=True)
    t = rv.scored(sha)
    made = rv.call(rv.student, "submit_report", **{**REPORT, "trial_ids": [t]})
    assert made["ok"] and rv.pending() == ["reviewer-RV-002"]
    assert [e["data"]["commit"] for e in rv.events("trial.minor")] == [sha]
    assert rv.assignment("reviewer-RV-002").detail["commits"] == [sha]
    rv.review("pass")
    assert covered(rv, sha) and rv.sub.state(t) == "counted"


def test_a_failed_review_of_a_flagged_commit_loses_the_trials_on_it(rv):
    minor_rig(rv)
    sha = rv.commit("m.py", lines(3) + lines(5, "y"))
    batch(rv, sha, minor=True)
    t = rv.scored(sha)
    rv.call(rv.student, "submit_report", **{**REPORT, "trial_ids": [t]})
    rv.review("fail")
    assert (
        rv.sub.state(t) == "scored"
        and refused(rv, sha, minor=True, seeds=[1]).code == "review_failed"
    )  # the student's risk


def test_a_minor_batch_over_the_cap_is_refused_with_the_reason(rv):
    minor_rig(rv)
    big = rv.commit("m.py", lines(3) + lines(21, "y"))
    error = refused(rv, big, minor=True)
    assert (
        error.code == "unreviewed"
        and "21" in error.reason
        and "minor_max_lines" in error.reason
    ), error
    assert rv.pending() == [] and not rv.events("trial.minor")
    assert batch(rv, big)["trials"] and rv.pending() == [
        "reviewer-RV-002"
    ]  # without the flag it is a first batch


def test_flagged_commits_cannot_stack_past_the_cap(rv):
    minor_rig(rv)
    one = rv.commit("m.py", lines(3) + lines(12, "y"))
    assert batch(rv, one, minor=True)["trials"]
    two = rv.commit(
        "m.py", lines(3) + lines(12, "y") + lines(12, "z")
    )  # 12 more: 24 from the covered commit
    error = refused(rv, two, minor=True)
    assert "24" in error.reason and "minor_max_lines" in error.reason
    assert rv.pending() == []


def test_a_binary_file_fails_the_cap_and_configuration_files_count_like_code(rv):
    minor_rig(rv, config_paths=["*.yaml"])
    (rv.project / "w.yaml").write_text(lines(200, "w"))
    error = refused(rv, rv.commit("m.py", lines(3) + "y = 1\n"), minor=True)
    assert (
        error.code == "unreviewed" and "lines" in error.reason
    )  # 200 configuration lines count
    git(rv.project, "reset", "-q", "--hard", "HEAD~1")
    ok = rv.commit("m.py", lines(3) + "y = 1\n")
    assert batch(rv, ok, minor=True, seeds=[2])["trials"]
    (rv.project / "tiny.bin").write_bytes(b"\0\1")
    git(rv.project, "add", "-A"), git(rv.project, "commit", "-qm", "bin")
    error = refused(rv, git(rv.project, "rev-parse", "HEAD"), minor=True)
    assert error.code == "unreviewed" and "binary" in error.reason


def test_a_minor_cap_of_zero_allows_no_changed_line(rv):
    minor_rig(rv, minor_max_lines=0)
    assert (
        refused(rv, rv.commit("m.py", lines(3) + "y = 1\n"), minor=True).code
        == "unreviewed"
    )


# ------------------------------------------------------------------------------ configuration-only commits


def config_rig(rv, **reviewer):
    """A reviewed commit of code and one of configuration (``conf/*`` and ``*.yml`` are configuration), on which the commits below are built."""
    configure(rv, config_paths=["conf/*", "*.yml"], **reviewer)
    reviewed(rv, "m.py", lines(3))
    (rv.project / "conf").mkdir(exist_ok=True)
    return reviewed(rv, "conf/run.yaml", "lr: 0.1\n")


def test_a_configuration_only_batch_runs_without_a_review_a_hold_or_a_cap_and_is_journaled(
    rv,
):
    base = config_rig(rv, minor_max_lines=5)
    sha = rv.commit("conf/run.yaml", "".join(f"k{i}: {i}\n" for i in range(30)))
    assert batch(rv, sha)["trials"] and rv.pending() == []  # 30 lines, a cap of 5
    assert batch(rv, sha, seeds=[1])["trials"]  # no hold either
    [event, _] = rv.events("trial.minor")
    assert event["data"]["commit"] == sha and event["data"]["from"] == base
    assert event["data"]["config_only"] is True and "configuration" in event["summary"]
    assert not covered(rv, sha)  # it stays uncovered


def test_the_review_before_a_report_covers_a_configuration_only_commit_in_the_same_session(
    rv,
):
    config_rig(rv)
    sha = rv.commit("conf/run.yaml", "lr: 0.2\n")
    batch(rv, sha)
    t = rv.scored(sha)
    made = rv.call(rv.student, "submit_report", **{**REPORT, "trial_ids": [t]})
    assert made["ok"] and len(rv.pending()) == 1
    batches = rv.call(rv.agent(rv.pending()[0]), "lab_state")["assignment"]["review"]["minor_batches"]  # fmt: skip
    assert [(b["commit"], b["config_only"]) for b in batches] == [(sha, True)]
    rv.review("pass")
    assert covered(rv, sha) and rv.sub.state(t) == "counted"


@pytest.mark.parametrize(
    "change",
    ["code too", "not yaml", "not listed", "added", "deleted", "mode"],
)
def test_a_batch_that_is_not_only_a_change_of_a_listed_yaml_file_starts_its_review(
    rv, change
):
    config_rig(rv)
    reviewed(rv, "conf/notes.txt", "a\n")
    reviewed(rv, "other.yaml", "a: 1\n")
    sha = {
        "code too": lambda: [
            (rv.project / "conf" / "run.yaml").write_text("lr: 0.2\n"),
            rv.commit("m.py", lines(3) + "y = 1\n"),
        ][1],
        "not yaml": lambda: rv.commit("conf/notes.txt", "b\n"),
        "not listed": lambda: rv.commit("other.yaml", "a: 2\n"),
        "added": lambda: rv.commit("conf/new.yaml", "a: 1\n"),
        "deleted": lambda: (
            (rv.project / "conf" / "run.yaml").unlink()
            or raw_commit(rv, "conf/run.yaml")
        ),
        "mode": lambda: raw_commit(rv, "conf/run.yaml", mode=0o755),
    }[change]()
    assert batch(rv, sha)["trials"] and len(rv.pending()) == 1, change
    assert not rv.events("trial.minor")


def test_a_batch_that_turns_a_listed_yaml_file_into_a_symlink_is_not_a_configuration_change_and_starts_no_review(
    rv,
):
    """It was a batch that starts its review; since D-184 the lab's tree check refuses the link at the start of any review (the lab would not have fetched the commit at all)."""
    config_rig(rv)
    sha = raw_commit(rv, "conf/run.yaml", link="m.py")
    assert "symbolic link" in str(refused(rv, sha)) and not rv.pending()
    assert not rv.events("trial.minor")


def test_a_configuration_only_batch_is_counted_from_any_covered_ancestor_not_only_the_nearest(
    rv,
):
    base = config_rig(rv)
    reviewed(rv, "m.py", lines(3) + "y = 1\n")  # covered, nearer to the batch
    (rv.project / "conf" / "run.yaml").write_text("lr: 0.9\n")
    sha = rv.commit(
        "m.py", lines(3)
    )  # the code change undone: only configuration differs from ``base``
    assert batch(rv, sha)["trials"] and rv.pending() == []
    assert rv.events("trial.minor")[0]["data"]["from"] == base


def test_a_configuration_change_on_failed_code_is_not_configuration_only_and_is_its_recheck(
    rv,
):
    config_rig(rv)
    bad = rv.commit("m.py", lines(3) + lines(5, "y"))
    batch(rv, bad)
    rv.review("fail")
    above = rv.commit("conf/run.yaml", "lr: 0.2\n")  # the code change is in its range
    assert batch(rv, above, seeds=[1])["trials"] and len(rv.pending()) == 1
    assert not rv.events("trial.minor")


def test_a_failed_review_of_a_configuration_only_commit_refuses_batches_above_it(rv):
    config_rig(rv)
    cfg = rv.commit("conf/run.yaml", "lr: 0.2\n")
    batch(rv, cfg)
    t = rv.scored(cfg)
    rv.call(rv.student, "submit_report", **{**REPORT, "trial_ids": [t]})
    rv.review("fail")
    assert refused(rv, cfg, seeds=[1]).code == "review_failed"
    above = rv.commit("conf/run.yaml", "lr: 0.3\n")
    assert refused(rv, above, seeds=[2]).code == "review_failed"


def test_a_change_that_cannot_be_read_is_neither_configuration_only_nor_cosmetic(
    rv, monkeypatch
):
    from autoresearch import checkers

    config_rig(rv)
    cfg = rv.commit("conf/run.yaml", "lr: 0.2\n")
    note = rv.commit("m.py", lines(3) + "# a note\n")

    def broken(*args):
        raise RuntimeError("git went away")

    monkeypatch.setattr(checkers, "raw_changes", broken)
    assert not covered(rv, note)
    assert batch(rv, cfg)["trials"] and len(rv.pending()) == 1
    assert not rv.events("trial.minor")


def test_minor_belongs_to_phase_2(make_rig):
    rig = make_rig(phase=1)
    with pytest.raises(Refusal) as error:
        rig.sub.submit_trial(rig.p.agent, __import__("autoresearch.submission", fromlist=["SubmitTrial"]).SubmitTrial(template="poisson", seeds=[1], approach="A-001", minor=True))  # fmt: skip
    assert error.value.code == "not_offered"
