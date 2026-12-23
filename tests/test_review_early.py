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
        again.code == "unreviewed"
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
        held.code == "unreviewed"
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


def test_a_configuration_only_commit_is_covered_without_a_review(rv):
    configure(rv, config_paths=["conf/*.yaml", "*.yml"])
    reviewed(rv, "m.py", "x = 1\n")
    (rv.project / "conf").mkdir()
    (rv.project / "conf" / "run.yaml").write_text("lr: 0.1\n")
    reviewed(
        rv, "run.yml", "a: b\n"
    )  # a configuration file next to the new folder's one
    cfg = rv.commit("run.yml", "a: c\n")
    assert covered(rv, cfg) and rv.pending() == []
    code = rv.commit("n.py", "y = 2\n")  # a code file is not configuration
    assert not covered(rv, code)
    assert not covered(
        rv, rv.commit("run.yml", "a: d\n")
    )  # its parent is not covered, so neither is this


def test_nothing_is_a_configuration_file_unless_the_lab_lists_it(rv):
    reviewed(rv, "m.py", "x = 1\n")
    assert not covered(rv, rv.commit("conf.yaml", "lr: 0.1\n"))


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
    configure(rv, config_paths=["*.yaml"])
    reviewed(rv, "m.py", "x = 1\n")
    (rv.project / "c.yaml").write_text("a: 1\n")
    mixed = rv.commit(
        "m.py", "x = 2\n"
    )  # a config file changed in the same commit as one real change
    assert not covered(rv, mixed)
    git(rv.project, "reset", "-q", "--hard", git(rv.project, "rev-parse", "HEAD~1"))
    side = rv.commit("c.yaml", "a: 2\n")
    git(rv.project, "checkout", "-q", "--detach", rv.head)
    rv.commit("d.yaml", "b: 1\n")
    git(rv.project, "merge", "-q", "--no-ff", "-m", "merge", side)
    assert not covered(
        rv, git(rv.project, "rev-parse", "HEAD")
    )  # a merge has two parents


def test_an_exempt_commit_above_a_failed_commit_is_not_covered(rv):
    configure(rv, config_paths=["*.yaml"])
    bad = rv.commit("m.py", "x = 1\n")
    rv.scored(bad)
    rv.checkers.review_of(
        approach(rv),
        [bad],
        {"kind": "request", "requested_by": "lab_manager", "purpose": "p"},
    )
    rv.review("fail")
    cfg = rv.commit("c.yaml", "a: 1\n")  # config only, but on a failed commit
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
        rv, raw_commit(rv, "c.yaml", b"a: 2\n")
    )  # the control: a plain edit of configuration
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


@pytest.mark.parametrize(
    ("before", "after", "exempt"),
    [
        # allowed: only leaf values of plain types differ, away from the keys Hydra reads
        ("lr: 0.1\n_target_: model.Net\n", "lr: 0.5\n_target_: model.Net\n", True),
        ("lr: 0.1\n", "# only a note\nlr: 0.1\n", True),
        ("a:\n  _target_: m.A\n  w: 1\n", "a:\n  _target_: m.A\n  w: 2\n", True),
        (
            "# @package foo\nlr: 1\n",
            "# @package foo\nlr: 2\n",
            True,
        ),  # an unchanged header
        (
            "a: 1\nb: x\nc: null\nd: true\n",
            "a: 2.5\nb: y\nc: 3\nd: false\n",
            True,
        ),  # int, float, str, null and bool, and a change of type among them
        (
            "defaults:\n  - a\nlr: 1\n",
            "defaults:\n  - a\nlr: 2\n",
            True,
        ),  # defaults untouched
        # (1) the file: anchors, parsing, encoding
        ("lr: 0.1\n", "base: &x {lr: 1}\nuse: *x\n", False),
        ("base: &x {lr: 1}\n", "lr: 0.1\n", False),
        ("lr: 0.1\n", "lr: [unclosed\n", False),
        ("lr: 0.1\n", "lr: !!python/object/apply:os.getcwd []\n", False),
        ("lr: 0.1\n", "a: 1\n---\nb: 2\n", False),
        ("lr: 0.1\n", b"lr: \xff\n", False),
        # (2) the @package header, which Hydra reads
        ("# @package foo\nlr: 1\n", "# @package _global_\nlr: 1\n", False),
        ("lr: 1\n", "# @package _global_\nlr: 1\n", False),
        ("# @package foo\nlr: 1\n", "lr: 1\n", False),
        # (3) the structure: keys and list lengths
        ("a: 1\n", "a: 1\nb: 2\n", False),
        ("a: 1\nb: 2\n", "a: 1\n", False),
        ("a: 1\n", "b: 1\n", False),  # a key renamed
        ("a: 1\nb: 2\n", "b: 2\na: 1\n", False),  # keys reordered
        ("a: [1, 2]\n", "a: [1, 2, 3]\n", False),
        ("a: 1\n", "a: {x: 1}\n", False),  # a leaf became a mapping
        ("a: {x: 1}\n", "a: 1\n", False),
        ("a: [1]\n", "a: 1\n", False),
        # (4) the differing leaves: a plain type, and no interpolation or resolver
        (
            "d: 2020-01-01\n",
            "d: 2021-01-01\n",
            False,
        ),  # a timestamp is not a plain type
        ("d: !!binary AAEC\n", "d: !!binary AAED\n", False),
        ("a: 1\n", "a: ${b}\nb: 2\n", False),
        ("a: 1\nb: 2\n", "a: ${b}\nb: 2\n", False),
        ("a: 1\n", "a: ${oc.create:{x: 1}}\n", False),
        (
            "a: ${b}\nb: 1\n",
            "a: plain\nb: 1\n",
            False,
        ),  # an interpolation in the version before
        # (5) the paths: defaults, hydra, reserved keys
        ("defaults:\n  - a\n", "defaults:\n  - b\n", False),
        ("defaults:\n  - x: a\n", "defaults:\n  - x: b\n", False),
        ("hydra:\n  run:\n    dir: out\n", "hydra:\n  run:\n    dir: other\n", False),
        ("hydra:\n  searchpath: [a]\n", "hydra:\n  searchpath: [b]\n", False),
        ("_target_: model.Net\n", "_target_: other.Net\n", False),
        ("_partial_: true\n", "_partial_: false\n", False),
        ("_args_: [1]\n", "_args_: [2]\n", False),
        (
            "a:\n  _target_:\n    n: 1\n",
            "a:\n  _target_:\n    n: 2\n",
            False,
        ),  # a leaf below a reserved key
        ("a:\n  - x: 1\n", "a:\n  - x: 1\n    _args_: [os.system]\n", False),
    ],
)
def test_a_configuration_change_is_exempt_only_if_it_passes_the_allowlist(
    rv, before, after, exempt
):
    configure(rv, config_paths=["conf/*.yaml"])
    (rv.project / "conf").mkdir()
    cover(rv, yaml_commit(rv, "conf/m.yaml", before))
    assert covered(rv, yaml_commit(rv, "conf/m.yaml", after)) is exempt


def test_an_added_or_deleted_configuration_file_is_not_exempt_and_a_large_one_is_not(
    rv, monkeypatch
):
    from autoresearch import checkers

    configure(rv, config_paths=["conf/*.yaml"])
    (rv.project / "conf").mkdir()
    reviewed(rv, "m.py", "x = 1\n")
    assert not covered(
        rv, yaml_commit(rv, "conf/a.yaml", "lr: 0.1\n")
    )  # added, with nothing reserved in it
    cover(rv, rv.head)
    (
        git(rv.project, "rm", "-q", "conf/a.yaml"),
        git(rv.project, "commit", "-qm", "delete"),
    )
    deleted = git(rv.project, "rev-parse", "HEAD")
    git(rv.project, "push", "-qf", rv.mirror, f"{deleted}:refs/heads/idea/1")
    assert not covered(rv, deleted)  # deleted
    cover(rv, deleted)
    (rv.project / "conf").mkdir(exist_ok=True)  # git removed the empty folder
    cover(rv, yaml_commit(rv, "conf/b.yaml", "lr: 0.1\n"))
    monkeypatch.setattr(checkers, "MAX_EXEMPT_BYTES", 40)
    assert not covered(
        rv,
        yaml_commit(rv, "conf/b.yaml", "lr: 0.5\n" + "# padding of a large file\n" * 5),
    )


def test_only_a_yaml_file_that_matches_a_listed_glob_is_configuration(rv):
    configure(rv, config_paths=["conf/*", "*.yml"])
    reviewed(rv, "m.py", "x = 1\n")
    reviewed(rv, "run.yml", "lr: 0.1\n")
    (rv.project / "conf").mkdir()
    assert covered(
        rv, yaml_commit(rv, "run.yml", "lr: 0.2\n")
    )  # .yml counts as well as .yaml
    assert not covered(
        rv, yaml_commit(rv, "conf/notes.txt", "a\n")
    )  # matched by the glob, but not YAML
    assert not covered(rv, yaml_commit(rv, "conf/run.yaml.py", "x = 1\n"))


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
    cfg = rv.commit("c.yaml", "a: " + "x" * 500 + "\n")
    assert (
        refused(rv, cfg, minor=True, seeds=[2]).code == "unreviewed"
    )  # a long line of configuration counts like any other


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


def test_a_tree_that_steers_makes_no_configuration_change_exempt_whatever_the_file_that_steers(
    rv,
):
    configure(rv, config_paths=["conf/*.yaml"])
    (rv.project / "conf").mkdir()
    (rv.project / "other").mkdir()
    reviewed(rv, "conf/model.yaml", "cls: m.A\nlr: 1\n")
    steering = reviewed(
        rv, "other/run.yaml", "_target_: ${cls}\n"
    )  # not in config_paths: Hydra can load any YAML file of the tree
    assert not covered(
        rv, yaml_commit(rv, "conf/model.yaml", "cls: builtins.exec\nlr: 1\n")
    )  # the commit's tree steers
    git(rv.project, "reset", "-q", "--hard", steering)
    (
        git(rv.project, "rm", "-q", "other/run.yaml"),
        git(rv.project, "commit", "-qm", "drop"),
    )
    gone = git(rv.project, "rev-parse", "HEAD")
    git(rv.project, "push", "-qf", rv.mirror, f"{gone}:refs/heads/idea/1")
    cover(rv, gone)  # the steering file is gone from this tree
    assert covered(
        rv, yaml_commit(rv, "conf/model.yaml", "cls: m.B\nlr: 2\n")
    )  # nothing steers in either tree: an ordinary parameter change


def test_a_parent_tree_that_steers_is_enough(rv):
    configure(rv, config_paths=["conf/*.yaml"])
    (rv.project / "conf").mkdir()
    reviewed(rv, "conf/model.yaml", "lr: 1\n")
    reviewed(rv, "conf/run.yaml", "_target_: ${cls}\ncls: m.A\n")
    git(rv.project, "rm", "-q", "conf/run.yaml")
    (rv.project / "conf" / "model.yaml").write_text(
        "lr: 2\n"
    )  # the steering file is deleted in the same commit as a parameter change
    git(rv.project, "add", "-A"), git(rv.project, "commit", "-qm", "both")
    sha = git(rv.project, "rev-parse", "HEAD")
    git(rv.project, "push", "-qf", rv.mirror, f"{sha}:refs/heads/idea/1")
    assert not covered(
        rv, sha
    )  # the parent's tree steers (and a deleted configuration file is not exempt anyway)


def test_a_tree_with_a_yaml_symlink_or_a_yaml_that_does_not_parse_makes_no_configuration_change_exempt(
    rv,
):
    configure(rv, config_paths=["conf/*.yaml"])
    (rv.project / "conf").mkdir()
    reviewed(rv, "conf/model.yaml", "lr: 1\n")
    assert covered(rv, yaml_commit(rv, "conf/model.yaml", "lr: 2\n"))  # the control
    cover(
        rv, raw_commit(rv, "link.yml", link="conf/model.yaml")
    )  # a symlink named like YAML anywhere in the tree
    assert not covered(rv, yaml_commit(rv, "conf/model.yaml", "lr: 3\n"))
    git(rv.project, "rm", "-q", "link.yml"), git(rv.project, "commit", "-qm", "unlink")
    unlinked = git(rv.project, "rev-parse", "HEAD")
    git(rv.project, "push", "-qf", rv.mirror, f"{unlinked}:refs/heads/idea/1")
    cover(rv, unlinked)
    assert covered(rv, yaml_commit(rv, "conf/model.yaml", "lr: 4\n"))
    cover(
        rv, raw_commit(rv, "ci.yaml", b"a: &x 1\nb: *x\n")
    )  # a YAML file elsewhere that uses an anchor cannot be scanned
    assert not covered(rv, yaml_commit(rv, "conf/model.yaml", "lr: 5\n"))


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


def test_minor_belongs_to_phase_2(make_rig):
    rig = make_rig(phase=1)
    with pytest.raises(Refusal) as error:
        rig.sub.submit_trial(rig.p.agent, __import__("autoresearch.submission", fromlist=["SubmitTrial"]).SubmitTrial(template="poisson", seeds=[1], approach="A-001", minor=True))  # fmt: skip
    assert error.value.code == "not_offered"
