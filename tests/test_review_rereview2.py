"""Second re-review of package C after the fix rounds of D-134's second and third addenda (spec Sec. 5.5.3, item 6). Research-grade.

Each test is meant to fail on the code as reviewed (head 5b00723) and to pass once the defect it names is fixed. The rig is that of
``test_review_early`` (real git repositories, the real ``Sessions`` over fakes).
"""

# ruff: noqa: F811
from __future__ import annotations

import json
import math

from test_checkers import git, make_rig  # noqa: F401  (``make_rig`` is a fixture)
from test_review import rv  # noqa: F401  (``rv`` is a fixture)
from test_review_early import batch, config_rig, minor_rig, raw_commit, reviewed


def test_a_one_line_minor_change_in_a_file_with_a_long_path_is_within_the_cap(rv):
    """The cap counts changed lines of the file, not the diff's ``--- a/<path>`` and ``+++ b/<path>`` headers.

    ``Checkers.long_line`` keeps every diff line that starts with ``+`` or ``-``, and the two file headers do, so a path of more than
    about 196 bytes (or a shorter one that git quotes with octal escapes, such as a non-ASCII name) fails the cap with a one-line change.
    """
    minor_rig(rv)
    folder = rv.project / ("d" * 120)
    folder.mkdir()
    name = f"{folder.name}/{'f' * 90}.py"  # 214 bytes: a deep package path, legal on every filesystem
    reviewed(rv, name, "a = 1\n")
    sha = rv.commit(
        name, "a = 2\n"
    )  # one short line changed: 2 lines, within the cap of 20
    assert batch(rv, sha, minor=True)["trials"]


def test_a_configuration_only_batch_with_a_binary_yaml_file_journals_a_finite_line_count(
    rv,
):
    """``trial.minor``'s ``lines`` is ``math.inf`` when the configuration-only path's numstat has a binary entry.

    ``json.dumps`` then writes the token ``Infinity``, which is not JSON (RFC 8259, Sec. 6): any strict reader of the journal, or of the
    reviewer's ``lab_state.minor_batches``, fails on the line. The summary reads "inf lines".
    """
    config_rig(rv)
    sha = raw_commit(
        rv, "conf/run.yaml", b"lr: 0.2\n\0\n"
    )  # a NUL byte: git counts the file as binary
    assert (
        batch(rv, sha)["trials"] and rv.pending() == []
    )  # configuration only: it runs without a review
    [event] = rv.events("trial.minor")
    lines_ = event["data"]["lines"]
    assert lines_ is None or (isinstance(lines_, int) and not math.isinf(lines_)), (
        lines_
    )
    json.dumps(event, allow_nan=False)  # strict JSON


def test_a_transient_git_failure_does_not_make_a_configuration_only_commit_an_early_review_for_good(
    rv, monkeypatch
):
    """``config_only`` (and ``exempt``) catch every exception and return ``False``, and ``lru_cache`` keeps that ``False`` for the life of the process.

    A git call that fails once (a full disk, a lock, a lost file descriptor) therefore turns an honest configuration-only commit, or a
    cosmetic one, into code that needs a review until the lab restarts. Fail closed for the one call, not for good.
    """
    from autoresearch import checkers

    base = config_rig(rv)
    sha = rv.commit("conf/run.yaml", "lr: 0.2\n")
    real = checkers.raw_changes
    calls = {"n": 0}

    def flaky(*args):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("git: cannot lock ref (a transient failure)")
        return real(*args)

    monkeypatch.setattr(checkers, "raw_changes", flaky)
    repo, config = (
        rv.sub.root / "project",
        tuple(rv.sub.lab.checkers.reviewer.config_paths),
    )
    assert not checkers.config_only(
        repo, base, sha, config
    )  # the failing call fails closed
    assert checkers.config_only(
        repo, base, sha, config
    )  # git is back: the same question has its true answer
