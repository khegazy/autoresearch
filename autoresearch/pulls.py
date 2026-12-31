"""Pull requests and the pending branch (interface spec Section 5.5.6; D-125, D-143, D-144).

A student's reviewed approach branch becomes a pull request on the project's GitHub repository, and the lab keeps
track of it until the owner merges or closes it. Everything here is lab code run by ``serve`` under the lab's lock:

* **Calls.** GitHub's REST API through ``httpx`` (GitHub REST API documentation, "Pull requests", API version
  2022-11-28; https://docs.github.com/en/rest/pulls/pulls), with the token in the ``Authorization`` header and a timeout and
  an answer cap on every call. No ``gh`` program is used. Pushes go over HTTPS through :func:`~autoresearch.git_fetch.lab_git`:
  only the push (and the fetch of ``main`` after a merge) adds ``-c protocol.https.allow=always`` (``protocol.allow=never``
  stays for every other call), names its remote by URL, and gets the token through a one-line credential helper that prints
  it from the environment variable ``LAB_GITHUB_TOKEN``, set in that call's ``env`` alone. A token is read from its file at the
  moment of use. It is never in an argument, a URL, a file of the repository, an event, a log line or an exception text
  (:meth:`Pulls.call` and :meth:`Pulls.git` replace it by ``***`` in anything they raise).
* **Merges** (the pending branch, a shared bug fix's reference) are made without a working tree: ``git merge-tree
  --write-tree`` computes the merged tree and ``git commit-tree`` makes the commit, so no file of an agent's commit is ever
  written to the host. The identity and the dates are fixed, so the same two parents always give the same commit.
* **Polling.** Every ``github.poll_minutes`` the lab makes one list call (``GET /pulls?state=all``, newest update first, the first page of 100) to take up a
  pull request of one of its branches that it has no record of (a crash lost it), then reads each of its open pull requests by number (one ``GET`` each: it
  returns ``state``, ``merged`` and the head GitHub has; D-143). A pull request that fails to poll, for any reason, does not stop the others.

Tested by tests/test_pulls.py with a fake GitHub on ``httpx.MockTransport``, and by tests/site/test_pulls_site.py against the
test lab's private repository.
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from pydantic import Field

from autoresearch.agent import check_private
from autoresearch.checkers import merge_commit, rev_range
from autoresearch.durable import JsonlLog
from autoresearch.git_fetch import GITHUB_MAIN_REF, STUDENT_REF, lab_git
from autoresearch.lab_tools import Refusal, Tool
from autoresearch.library import Unreachable, read_capped
from autoresearch.pings import HIDDEN_ID, emit
from autoresearch.proxy import Agent
from autoresearch.records import (
    Approach,
    Finding,
    Problem,
    PullIntent,
    PullRequest,
    Review,
    Strict,
    append_decision,
    ident,
    list_records,
    numeric_order,
    read_decisions,
    read_state_json,
    write_state_json,
)
from autoresearch.show import show
from autoresearch.submission import ProjectKeys, Submission
from autoresearch.trial import utc_now
from autoresearch.trial_tools import TrialTools

logger = logging.getLogger(__name__)

API = "https://api.github.com"
API_VERSION = "2022-11-28"
CLIENT_NAME = "lab-github/1.0"  # generic: no owner, e-mail or project name
CALL_TIMEOUT_S = (
    20.0  # every REST call; the lab's lock is held meanwhile, so it is short
)
FAILURES_BEFORE_PING = (
    4  # polls in a row that failed before the owner is told (``github.failed``)
)
MAX_FILES_LISTED = 200  # changed files named in a pull request's body
BODY_MAX_CHARS = 60_000  # GitHub's limit is 65,536 characters
DESCRIPTION_MAX_CHARS = 2000
PENDING_BRANCH = "pending"
MEMO_MAX = 20_000  # answers of git remembered (``Pulls.memo``) before it is cleared
LAB_BRANCH = re.compile(r"^lab/(A-[0-9]+)$")  # the branches the lab pushes
WORKFLOW_DIR = ".github"  # GitHub runs the workflows under it, with the repository's secrets: no commit pushed there may touch it
HTTPS = (
    "-c",
    "protocol.https.allow=always",
    "-c",
    "credential.helper=",
    "-c",
    "http.lowSpeedLimit=1",
    "-c",
    "http.lowSpeedTime=60",
)  # the one place ``protocol.allow=never`` is lifted, for https only; a transfer stalled for a minute ends (the poll's fetch runs under the lab's lock, D-250)


class GitHubError(RuntimeError):
    """GitHub could not be reached, refused a call, or answered something the lab cannot read; the text never holds a token.

    ``status`` is GitHub's HTTP status when it answered with one of 300 or more (``None`` for a transport or decoding failure, where nothing is known).
    """

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class StudentWorkError(RuntimeError):
    """The ``main`` to adopt holds a fast-forward of a student's branch (:func:`adopt_main`); nothing moved."""


ODD = (
    GitHubError,
    KeyError,
    TypeError,
    AttributeError,
    ValueError,
)  # an answer of GitHub that is not what it should be, as ``library.py`` reads its answers


def numbered(item: Any) -> int:  # noqa: ANN401  (one of GitHub's answers)
    """Return the number of a pull request in one of GitHub's answers; ``GitHubError`` unless it is an object with a positive integer ``number``."""
    number = item.get("number") if isinstance(item, dict) else None
    if type(number) is not int or number < 1:
        raise GitHubError("GitHub's answer has no valid pull-request number")
    return number


class OpenPullRequest(Strict):
    """Arguments of ``open_pull_request`` (spec Sec. 5.2): the lab builds the title and the body; the branch is the caller's approach branch."""

    description: str = Field(min_length=1, max_length=DESCRIPTION_MAX_CHARS, description="What the change does and why, for the owner who reads the pull request. Shown as plain text.")  # fmt: skip
    bug_fix: bool = Field(False, description="True if the change fixes a bug in the project's shared code, which every problem's reference should then have; needs `finding`.")  # fmt: skip
    finding: ident("F") | None = Field(None, description="With bug_fix: your own finding that announces the fix.")  # fmt: skip


def fenced(text: str) -> str:
    """Return agent ``text`` as a fenced code block that GitHub shows as text (spec Sec. 7, R-SHOW's GitHub rule).

    The text first passes :func:`~autoresearch.show.show` (format characters shown as ``<U+XXXX>``, control characters removed) and a hidden run id
    is replaced; the fence is one backtick longer than the longest run of backticks in it (at least three), so nothing in the text can close it
    (CommonMark 0.31.2, Sec. 4.5: a closing fence is at least as long as the opening one). Inside the block there is no link, image, mention, HTML or heading.
    """
    text = HIDDEN_ID.sub("[id]", show(text, "text"))
    fence = "`" * max(
        3, max((len(run) for run in re.findall(r"`+", text)), default=0) + 1
    )
    return f"{fence}text\n{text}\n{fence}"


def adopt_main(root: Path, project: ProjectKeys, new: str, events: JsonlLog) -> bool:
    """Move the lab's ``main_branch`` to commit ``new``, publish it and tell every agent (``main.moved``), unless the lab's own is not an ancestor of ``new`` (the lab never goes back).

    Both ways to bring the owner's ``main`` in call this: :meth:`Pulls.fetch_main` (each poll of GitHub, D-250) and
    :func:`~autoresearch.lab_manager.follow_main` (``serve``'s start, a lab with no ``github`` settings). The lab's ``main`` is the
    ``refs/heads/<main_branch>`` of ``<root>/project``; it is pushed to ``<root>/mirror.git`` (where agents clone from) as ``main`` and to
    ``<root>/project-hidden`` as ``refs/lab/main`` (that clone has ``main`` checked out). The pushes come first and the lab's own ``main``
    moves last, so a push that fails (a stale lock, a full disk) leaves the lab's ``main`` where it was and the next call does it all again.
    Where ``main`` is checked out (the clone is made that way) it moves with ``merge --ff-only``, which moves its files too: a moved ref over
    old files looks like uncommitted changes, and the_lab.api's "pre-slurm submit" commit then put the old tree back on ``main`` (25 Dec 2026).

    A ``new`` whose first-parent history holds a commit of a student is refused before anything moves (:class:`StudentWorkError`, D-179): the owner
    fast-forwarded ``main`` to student work, and the lab takes the first-parent history of ``main`` for the owner's own code. An owner's commit is on no student branch before
    the lab adopts it (students see only the lab's ``main``), so a normal ``main`` has no such commit. A student's commits are those the lab took (``refs/lab/student/<commit>`` of
    the clone, written by :func:`~autoresearch.git_fetch.record_student_commits` and never deleted, so a later submit that moves the student's branch does not hide them), those of the
    pull requests (``refs/lab/pulls``) and those on a branch of the mirror now; only what the lab's ``main`` and the mirror's ``main`` lack is read (the mirror's is the owner's: only this function writes it, after the check). A GitHub "Rebase and merge" (new commit ids) is not caught: the owner
    merges with a merge commit or a squash.

    Parameters
    ----------
    root : pathlib.Path
        The lab's scratch folder.
    project : autoresearch.submission.ProjectKeys
        The ``project`` settings (``main_branch``, ``main_ref``).
    new : str
        A commit of ``<root>/project``.
    events : autoresearch.durable.JsonlLog
        ``state/events.jsonl``; ``main.moved`` is written to it if the lab's ``main`` changed.

    Returns
    -------
    bool
        ``True`` if the lab's ``main`` is ``new`` now; ``False`` (nothing changed) if it was not an ancestor of ``new``.

    Raises
    ------
    StudentWorkError
        ``new`` is a fast-forward of a student's branch; nothing changed.
    """
    repo, ref, main_branch = root / "project", project.main_ref, project.main_branch
    try:
        lab_git(repo, "merge-base", "--is-ancestor", ref, new)
    except RuntimeError as error:
        if (
            getattr(error, "returncode", None) == 1
        ):  # a missing object (any other code) raises
            return False
        raise
    old = lab_git(repo, "rev-parse", "--verify", ref)
    mine = set(lab_git(repo, "rev-list", "--first-parent", f"{ref}..{new}").split())
    published = lab_git(
        root / "mirror.git", "for-each-ref", "--format=%(objectname)", ref
    ).split()  # what the mirror's ``main`` holds: an earlier call that failed at its last step left it ahead of the clone's, and a student who merged it has it on a branch
    students = set(lab_git(repo, "rev-list", f"--glob={STUDENT_REF.format('*')}", "--glob=refs/lab/pulls/*", "--not", ref, *published).split()) | set(lab_git(root / "mirror.git", "rev-list", f"--exclude={main_branch}", "--branches", "--not", ref).split())  # fmt: skip
    if mine & students:
        raise StudentWorkError(f"{main_branch} {new[:12]} fast-forwards student work, so it was not adopted: reset the origin's {main_branch} to {old[:12]}, then merge the branch with `git merge --no-ff` or squash it")  # fmt: skip  # one line of at most 200 characters with the news prefix: it is the owner's ping
    lab_git(repo, "push", "--quiet", str(root / "mirror.git"), f"+{new}:{ref}")
    lab_git(repo, "push", "--quiet", str(root / "project-hidden"), f"+{new}:refs/lab/main")  # fmt: skip
    if (
        lab_git(repo, "rev-parse", "--symbolic-full-name", "HEAD") == ref
    ):  # checked out: its files move too
        lab_git(repo, "merge", "--ff-only", "--quiet", new)
    else:
        lab_git(repo, "update-ref", ref, new)
    if old != new:
        emit(events, "main.moved", main_branch, f"{main_branch} moved from {old} to {new}: merge {main_branch} into your branch before your next trial")  # fmt: skip
    return True


class Pulls:
    """The pull-request tool, the polling, the pending branch and the bug-fix reruns of one lab (spec Sec. 5.5.6).

    Parameters
    ----------
    sub : Submission
        Settings (``github``), journal, decisions and runs; the object sets ``sub.pulls`` so that run records name their pull requests.
        ``sub.checkers`` must exist (review coverage).
    trials : TrialTools
        The problem's reference (:meth:`~autoresearch.trial_tools.TrialTools.reference`).
    client : httpx.Client, optional
        The HTTP client of the REST calls (a test passes one on ``httpx.MockTransport``). Redirects are never followed.
    standin : bool
        The lab's professor is the stand-in (a test lab): the only lab that may name ``github.merge_token_file`` (owner, Q-TRUST-2 (a)).
    remote : str, optional
        What a push and a fetch name as the remote; default ``https://github.com/<repo>.git``. A test names a local repository.
    """

    def __init__(self, sub: Submission, trials: TrialTools, *, standin: bool = False, client: httpx.Client | None = None, remote: str | None = None) -> None:  # fmt: skip
        gh = (
            sub.lab.github
        )  # settings and checkers are read from ``sub`` at each use, never copied
        if gh is None or sub.checkers is None:
            raise ValueError(
                "pull requests need the github settings and the checkers (phase 2)"
            )
        self.sub, self.trials = sub, trials
        self.private, self.dir, self.project = (
            sub.state_dir.parent,
            sub.state_dir / "pulls",
            sub.root / "project",
        )
        if gh.merge_token_file and not standin:
            raise ValueError("github.merge_token_file is for a test lab only (lab.professor: stand_in); a real lab's pull requests are merged on GitHub by the owner")  # fmt: skip
        for name in (
            gh.token_file,
            gh.merge_token_file,
        ):  # refused at the start, not at the first call; read again, and only then, at each use
            if name:
                check_private(self.private / name, root=self.private)
        self.remote = remote or f"https://github.com/{gh.repo}.git"
        self.client = client or httpx.Client(
            timeout=CALL_TIMEOUT_S, follow_redirects=False, trust_env=False
        )
        self.dirty = True  # the pending branch is rebuilt at the first step, and whenever a pull request opens, changes, merges or closes
        self.next_poll, self.failures = datetime.min.replace(tzinfo=UTC), 0
        self.refused: str | None = (
            None  # the last ``main`` that ``adopt_main`` refused as student work, told to the owner once (memory)
        )
        self.included: set[str] = (
            set()
        )  # the open pull requests in the pending branch as built (memory; rebuilt at the start)
        self.told: set[tuple[str, str, str]] = (
            set()
        )  # (PR, problem, reference commit) whose conflict the postdoc was told of
        self.memo: dict[
            tuple, Any
        ] = {}  # answers of git: ("has", commit), (head, commit, main)
        self.rejected: tuple[tuple[int, int] | None, set[str]] = (
            None,
            set(),
        )  # the decision log's (mtime, size) and the rejected pull requests read at it
        sub.pulls = self

    def tools(self) -> list[Tool]:
        """Return ``open_pull_request`` (phase 2, students) for :func:`autoresearch.lab_tools.make_handler`."""
        return [
            Tool(
                "open_pull_request",
                frozenset({"student"}),
                2,
                OpenPullRequest,
                self.open_pull_request,
            )
        ]

    # ------------------------------------------------------------------------------ GitHub

    def secret(self, name: str) -> str:
        """Read the token in the private file ``name`` (relative to the private repository) at this moment; the caller keeps it no longer than one call."""
        try:
            token = (
                check_private(self.private / name, root=self.private)
                .read_text()
                .strip()
            )
        except (OSError, ValueError) as error:
            raise GitHubError(
                f"the token file {name} cannot be used: {error}"
            ) from None
        if not token:
            raise GitHubError(f"the token file {name} is empty")
        return token

    def call(self, method: str, path: str, body: dict[str, Any] | None = None, *, token_file: str | None = None, expect: type = dict) -> Any:  # noqa: ANN401  # fmt: skip
        """Make one REST call on the project's repository (``path`` after ``/repos/<owner>/<name>``) and return the decoded JSON answer.

        The token (``github.token_file``, or ``token_file`` for the merge button) goes in the ``Authorization`` header only. The call
        has a timeout, never follows a redirect, reads at most :data:`~autoresearch.library.MAX_ANSWER_BYTES`
        (:func:`~autoresearch.library.read_capped`) and raises :class:`GitHubError` for any status of 300 or more, with GitHub's own ``message``
        (cut to 200 characters), and for an answer that is not an ``expect`` (``dict`` or ``list``).
        """
        gh = self.sub.lab.github
        token = self.secret(token_file or gh.token_file)
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": API_VERSION, "User-Agent": CLIENT_NAME}  # fmt: skip
        try:
            with self.client.stream(method, f"{API}/repos/{gh.repo}{path}", json=body, headers=headers) as answer:  # fmt: skip
                data = read_capped(answer, time.monotonic() + CALL_TIMEOUT_S)
            decoded = json.loads(data or b"null")
        except (httpx.HTTPError, ValueError, Unreachable) as error:
            raise GitHubError(f"{method} {path}: {type(error).__name__}").with_traceback(None) from None  # fmt: skip
        if answer.status_code >= 300:
            message = decoded.get("message", "") if isinstance(decoded, dict) else ""
            raise GitHubError(f"{method} {path}: GitHub answered {answer.status_code}: {str(message).replace(token, '***')[:200]}", answer.status_code)  # fmt: skip
        if not isinstance(decoded, expect):
            raise GitHubError(f"{method} {path}: GitHub answered a {type(decoded).__name__}, not a {expect.__name__}")  # fmt: skip
        return decoded

    def git(self, *args: str, token_file: str | None = None) -> str:
        """Run a ``git`` command that talks to GitHub (a push or a fetch) in the lab's clone, with the token in the environment of this call only.

        The credential helper prints ``username=<owner>`` and ``password=$LAB_GITHUB_TOKEN``; the setting ``credential.helper=`` before it clears every other
        helper, and git never prompts (``GIT_TERMINAL_PROMPT=0`` in :func:`~autoresearch.git_fetch.lab_git`).
        """
        token = self.secret(token_file or self.sub.lab.github.token_file)
        helper = f'!f() {{ echo username={self.sub.lab.github.repo.split("/")[0]}; echo "password=$LAB_GITHUB_TOKEN"; }}; f'
        try:
            return lab_git(
                self.project,
                *HTTPS,
                "-c",
                f"credential.helper={helper}",
                *args,
                env={"LAB_GITHUB_TOKEN": token},
            )  # type: ignore[return-value]
        except RuntimeError as error:
            raise GitHubError(
                f"git {args[0]} with GitHub failed: {str(error).replace(token, '***')[:300]}"
            ) from None

    # ------------------------------------------------------------------------------ records

    def records(self) -> list[PullRequest]:
        """Return the lab's pull requests by GitHub number."""
        return [read_state_json(p, PullRequest) for p in sorted(self.dir.glob("PR-*.json"), key=numeric_order)]  # fmt: skip

    def save(self, pr: PullRequest | None, **fields: Any) -> PullRequest:  # noqa: ANN401
        """Write a pull request's record durably and return it: ``pr`` with ``fields`` changed, or, for ``None``, a new record made from ``fields``.

        The one place a record is built. It is validated before anything is written, so nothing GitHub says can put a bad value into a record. The commits
        ``head`` and the newest of ``heads`` are kept reachable (one ref per commit, so none is ever pruned), and the pending branch is rebuilt.
        """
        pr = PullRequest.model_validate({**(pr.model_dump() if pr else {"created_at": utc_now()}), **fields})  # fmt: skip
        write_state_json(self.dir / f"{pr.id}.json", pr, overwrite=True)
        for commit in {pr.head, pr.heads[-1]}:
            lab_git(self.project, "update-ref", f"refs/lab/pulls/{pr.id}-{commit}", commit)  # fmt: skip
        self.dirty = True
        return pr

    def pending(self, commit: str) -> list[str]:
        """Return the open pull requests whose head is an ancestor of ``commit`` (a run's ``pending_capabilities``; spec Sec. 5.5.6, item 5)."""
        return [pr.id for pr in self.records() if pr.state == "open" and self.holding([pr.head], [commit])]  # fmt: skip

    def rejections(self) -> set[str]:
        """Return the pull requests that have a ``capability_rejected`` decision; the log is read again only when its file has changed."""
        path = self.sub.decisions.path
        try:
            seen = path.stat()
            stamp = (seen.st_mtime_ns, seen.st_size)
        except FileNotFoundError:
            stamp = None
        if stamp != self.rejected[0]:
            self.rejected = (stamp, {d.target for d in read_decisions(path) if d.kind == "capability_rejected"} if stamp else set())  # fmt: skip
        return self.rejected[1]

    def holding(
        self, heads: Iterable[str], commits: Iterable[str], main: str | None = None
    ) -> set[str]:
        """Return the ``commits`` that hold any of ``heads``: that are one or descend from one (``git merge-base --is-ancestor``).

        With ``main`` (a commit id) a commit also holds a head whose tree is the tree of any commit that it adds to ``main`` (``main..commit``), unless that
        tree is already on ``main``: the same files recommitted, or buried under later commits, are the same change (the rule of
        :meth:`~autoresearch.checkers.Checkers.coverage` for a failed tree, which reads the trees with :func:`~autoresearch.checkers.rev_range`).

        A head or a commit that the lab's clone does not hold is skipped (git keeps every ancestor of a commit it holds, so a missing head is in no
        commit of the clone), and that is not remembered, because a commit may arrive later. Other answers are remembered in ``memo`` (ancestry and
        trees never change; the trees a commit adds to ``main`` are read once per commit and ``main``), which is cleared when it passes :data:`MEMO_MAX`.
        """
        checkers, memo, found = self.sub.checkers, self.memo, set()
        heads, commits = list(heads), list(commits)
        if len(memo) > MEMO_MAX:
            memo.clear()
        for c in {*heads, *commits}:
            if not memo.get(("has", c)) and checkers.has(c):
                memo[("has", c)] = True
        for c in (c for c in commits if memo.get(("has", c))):
            if main and ("added", c, main) not in memo:
                memo[("added", c, main)] = set(rev_range(self.project, f"{main}..{c}").values())  # fmt: skip
            for h in (h for h in heads if memo.get(("has", h))):
                if (h, c, main) not in memo:
                    hit = checkers.ancestor(h, c)
                    if not hit and main:
                        if ("tree", h) not in memo:
                            memo[("tree", h)] = lab_git(self.project, "rev-parse", "--verify", f"{h}^{{tree}}")  # fmt: skip
                        # main is asked only when a tree matches: a tree that main has is main's change, not the rejected one
                        hit = memo[("tree", h)] in memo[("added", c, main)] and memo[("tree", h)] not in set(rev_range(self.project, main).values())  # fmt: skip
                    memo[(h, c, main)] = hit
                if memo[(h, c, main)]:
                    found.add(c)
                    break
        return found

    def blocked(self, commits: Iterable[str]) -> set[str]:
        """Return the ``commits`` that hold any head a rejected pull request ever had, add a commit with the tree of one to ``main`` (:meth:`holding`), or are named in a run's ``pending_capabilities`` as a rejected pull request, and are not on ``main`` (spec Sec. 5.5.6, item 4).

        A trial at such a commit carries the blocking tag: it cannot count (:meth:`~autoresearch.checkers.Checkers.count`), and a counted one moves
        back to ``reviewed`` (:meth:`step`). Closing a pull request and opening it again under a new number is no way round it: its head holds the old
        one. A recommit with exactly the same files, even with commits on top of it, is caught by its tree; a cherry-pick onto another base is not (it is a new commit with its own
        review, which sees the change; D-143 (19)). A head that ``main`` holds blocks nothing: the owner merged it after all (D-143 (31)).
        """
        rejected = self.rejections()
        if not rejected:
            return set()
        commits, main = set(commits), lab_git(self.project, "rev-parse", "--verify", self.sub.lab.project.main_ref)  # fmt: skip
        heads = [h for pr in self.records() if pr.id in rejected for h in pr.heads if not self.holding([h], [main])]  # fmt: skip
        named = {r.commit for r in self.sub.runs.values() if rejected & set(r.pending_capabilities)} & commits  # fmt: skip
        return {c for c in self.holding(heads, commits, main) | named if not self.holding([c], [main])}  # fmt: skip

    def finding_of(self, student: str, ident_: str) -> Finding | None:
        """Return finding ``ident_`` if it exists, is ``student``'s own and is not retracted: the rule for the finding of a bug fix, at opening and at take-up."""
        try:
            found = self.sub.find(Finding, ident_)[0]
        except Refusal:
            return None
        return (
            found
            if found.originator == student and found.status != "retracted"
            else None
        )

    def usable(self, pr: PullRequest) -> bool:
        """Say whether ``pr``'s head may enter the pending branch, a reference or a merge now: it holds no rejected head and a passed review covers it at this moment."""
        sub = self.sub
        return not self.blocked([pr.head]) and sub.checkers.review_of(sub.find(Approach, pr.approach)[0], [pr.head])[2] == "covered"  # fmt: skip

    # ------------------------------------------------------------------------------ the tool

    def open_pull_request(self, agent: Agent, a: OpenPullRequest) -> dict[str, Any]:
        """Push the caller's approach branch to GitHub as ``lab/<A-id>`` and open (or update) its pull request into ``main`` (spec Sec. 5.2, 5.5.6 items 3 and 6).

        The approach is the caller's newest agreed one; its head is the branch as published on the mirror. Refused before anything is pushed: a head
        that holds a rejected head (:meth:`blocked`), or a commit that touches ``.github/`` in any commit that would be pushed; then the head must be
        covered by a passed review (:meth:`~autoresearch.checkers.Checkers.require`: else ``review_pending``, naming the review the lab starts, or
        ``review_failed``). The title and the body are the lab's: the review's id and verdict, its ``tests_run`` counts, ``bug_fix``, and, each in a fenced
        block (:func:`fenced`), the changed files and the description. A pull request already open for ``lab/<A-id>`` on GitHub is updated: the new head is
        pushed and written into the record's ``heads`` *before* the title and body are changed, so a failure after the push cannot leave a head that a
        later rejection does not cover. A call that finds GitHub's branch, title and body as they should be changes nothing; one that finds a pull request
        without a record (a crash lost it) takes it up, not duplicates it.

        Raises
        ------
        Refusal
            ``approach_not_agreed``; ``invalid`` (``bug_fix`` and ``finding`` do not go together, the finding is not the caller's, a rejected or workflow
            change, or the head is new and fails the lab's tree check against ``main`` so no review can start, D-184); ``not_found`` (no published branch); ``review_pending``, ``review_failed``; ``github_unavailable`` (a push or a call failed or got
            an answer that is not GitHub's; the text says whether the branch was pushed, and the call may be repeated).
        """
        sub, checkers = self.sub, self.sub.checkers
        gh = sub.lab.github
        if a.bug_fix != (a.finding is not None):
            raise Refusal("invalid", "bug_fix and finding go together: a shared bug fix names your finding that announces it, and a finding is named only with bug_fix")  # fmt: skip
        if a.finding is not None and self.finding_of(agent.lab_id, a.finding) is None:
            raise Refusal("invalid", f"{a.finding} is not an unretracted finding of yours")  # fmt: skip
        mine = sorted((x for x in list_records(sub.notebook, Approach) if x.student == agent.lab_id and x.status in ("agreed", "student_choice_stands")), key=lambda x: (x.created_at, x.id))  # fmt: skip
        if not mine:
            raise Refusal(
                "approach_not_agreed",
                "you have no agreed approach, so there is no branch to propose",
            )
        approach = mine[-1]
        if (head := checkers.tip(approach)) is None or not checkers.has(head):
            raise Refusal(
                "not_found",
                f"{approach.branch} is not published yet: submit a trial on it first",
            )
        if self.blocked([head]):
            raise Refusal("invalid", f"{approach.branch} holds the code of a pull request the owner rejected: it cannot be proposed again; remove that change first")  # fmt: skip
        if lab_git(self.project, "rev-list", "--full-history", "-n1", f"{self.sub.lab.project.main_ref}..{head}", "--", WORKFLOW_DIR):  # every commit that would be pushed, merges and side branches included  # fmt: skip
            raise Refusal("invalid", f"a commit of {approach.branch} adds or changes a path under {WORKFLOW_DIR}/, which GitHub runs (Actions): a pull request may not touch it; remove that change first")  # fmt: skip
        checkers.require(approach, [head], {"kind": "pull_request", "requested_by": "lab_manager", "purpose": f"The head of {approach.id}, proposed as a pull request."})  # fmt: skip
        review_id = checkers.review_of(approach, [head])[1]
        review = sub.find(Review, review_id)[0] if review_id else None
        branch = f"lab/{approach.id}"
        files = [f for f in lab_git(self.project, "diff", "--no-renames", "--name-only", "-z", f"{self.sub.lab.project.main_ref}...{head}").split("\0") if f]  # fmt: skip
        listed = "\n".join(files[:MAX_FILES_LISTED]) + (f"\n... and {len(files) - MAX_FILES_LISTED} more" if len(files) > MAX_FILES_LISTED else "")  # fmt: skip
        title = f"{approach.id}: shared bug fix" if a.bug_fix else f"{approach.id}: change from the lab"  # fmt: skip
        body = (
            f"Opened by the lab for approach {approach.id} of {approach.problem}.\n\n"
            + (
                f"Review: {review.id} ({review.verdict}); the reviewer's tests: {review.tests_run.get('passed', 0)} passed, {review.tests_run.get('failed', 0)} failed.\n"
                if review
                else "Review: none was needed (a cosmetic change of an already reviewed commit).\n"
            )
            + f"Shared bug fix: {'yes, announced in ' + a.finding if a.bug_fix else 'no'}.\nHead commit: {head}\n\n"
            + f"Changed files:\n\n{fenced(listed)}\n\nDescription from the student:\n\n{fenced(a.description)}\n"
        )[:BODY_MAX_CHARS]
        pushed = False
        try:
            found = self.call("GET", f"/pulls?state=open&head={gh.repo.split('/')[0]}:{branch}&per_page=1", expect=list)  # fmt: skip
            there = found[0] if found else None
            record = next((p for p in self.records() if there and p.id == f"PR-{numbered(there)}"), None)  # fmt: skip
            if there and record and record.head == head and (there["head"]["sha"], there["title"], there["body"]) == (head, title, body):  # fmt: skip
                return {"pull_request": record.id, "status": "unchanged"}
            # What is meant is written down before anything is pushed: the intent for a pull request the lab has no record of yet, and the attempted head in the record of one it has
            write_state_json(self.dir / f"intent-{approach.id}.json", PullIntent(head=head, finding=a.finding), overwrite=True)  # fmt: skip
            if record:
                record = self.save(record, heads=record.heads if head in record.heads else [*record.heads, head])  # fmt: skip
            if not there or there["head"]["sha"] != head:
                self.git("push", "--quiet", self.remote, f"+{head}:refs/heads/{branch}")  # fmt: skip
                pushed = True
            if not there:
                there = {**self.call("POST", "/pulls", {"title": title, "head": branch, "base": sub.lab.project.main_branch, "body": body, "maintainer_can_modify": False}), "title": title, "body": body}  # fmt: skip
            if (
                record is None
            ):  # GitHub has the head now: the record's ``head`` follows it
                pr = self.save(None, id=f"PR-{numbered(there)}", approach=approach.id, problem=approach.problem, author=agent.lab_id, head=head, heads=[head], review=review_id, bug_fix=a.bug_fix, finding=a.finding)  # fmt: skip
            else:
                pr = self.save(record, head=head, review=review_id, bug_fix=a.bug_fix, finding=a.finding, conflict=record.conflict and record.head == head)  # fmt: skip
            if (there["title"], there["body"]) != (title, body):
                self.call("PATCH", f"/pulls/{numbered(there)}", {"title": title, "body": body})  # fmt: skip
        except ODD as error:
            logger.error("open_pull_request of %s failed: %s", agent.lab_id, error)
            raise Refusal("github_unavailable", f"GitHub could not be reached or refused the call ({str(error)[:120]}); " + ("the branch was pushed and is on record, so call again to finish" if pushed else "nothing reached GitHub (a push that failed leaves it as it was); call again later")) from None  # fmt: skip
        if record is None:
            emit(sub.events, "pr.opened", pr.id, f"{agent.lab_id} opened {pr.id} for {approach.id}" + (" (a shared bug fix)" if a.bug_fix else ""), data={"agent": agent.lab_id})  # fmt: skip
        return {"pull_request": pr.id}

    # ------------------------------------------------------------------------------ the step

    def step(self) -> None:
        """One pass under the lab's lock (spec Sec. 5.5.6, items 4 to 6): poll, repair, tag, rebuild the pending branch, start the bug-fix reruns.

        1. **Poll**, when ``github.poll_minutes`` have passed: one list call takes up any pull request of a lab branch that has no record (a crash lost it;
           its ``finding`` is the lab's own intent, never GitHub's text), and GitHub's ``main`` is fetched (:meth:`fetch_main`), so the owner's own commits
           reach the lab too (D-250); then each open one is read by number. The head GitHub shows becomes the record's
           ``head`` (and joins ``heads`` if it is new) *before* anything else is done with the answer, so a rejection covers what GitHub shows. Merged
           (``merged`` is the boolean true): fetch ``main`` into the lab's clones (a failure leaves the record open for the next poll). Closed without a
           merge: :meth:`reject` with the actor on the record (``closed_by``, set by the button) or ``owner``. A pull request whose poll fails *for any
           reason* (GitHub's answer, git, the disk) does not stop the others or the steps below; four polls in a row with a failure send the owner
           ``github.failed`` once.
        2. **Repair**: a closed record with no ``capability_rejected`` decision gets one. A closed record whose head ``main`` now holds is marked
           ``lifted`` and the owner is told once (``pr.rejection_lifted``): the rejection no longer blocks (:meth:`blocked`).
        3. **Tag**: a ``counted`` trial at a commit that :meth:`blocked` returns moves back to ``reviewed``.
        4. **Pending branch** (when something changed, or the set of usable pull requests did): :meth:`rebuild`.
        5. **Bug fixes**: :meth:`reference_runs`.
        """
        sub, checkers, gh = self.sub, self.sub.checkers, self.sub.lab.github
        now = sub.clock()
        if now >= self.next_poll:
            self.next_poll, failed = now + timedelta(minutes=gh.poll_minutes), None
            try:
                listed = self.call("GET", "/pulls?state=all&sort=updated&direction=desc&per_page=100", expect=list)  # fmt: skip
            except ODD as error:
                listed, failed = [], error
            for item in listed:  # a pull request of a lab branch with no record: taken up from the lab's own intent, never from GitHub's text
                try:
                    number, head = numbered(item), item["head"]
                    if (m := LAB_BRANCH.match(head["ref"])) and (head.get("repo") or {}).get("full_name") == gh.repo and not (self.dir / f"PR-{number}.json").exists() and checkers.has(head["sha"]):  # fmt: skip
                        approach = sub.find(Approach, m[1])[0]
                        path = self.dir / f"intent-{approach.id}.json"
                        intent = (
                            read_state_json(path, PullIntent) if path.exists() else None
                        )
                        fix = intent.finding if intent and intent.head == head["sha"] and intent.finding and self.finding_of(approach.student, intent.finding) else None  # fmt: skip
                        self.save(None, id=f"PR-{number}", approach=approach.id, problem=approach.problem, author=approach.student, head=head["sha"], heads=[head["sha"]], review=checkers.review_of(approach, [head["sha"]])[1], bug_fix=fix is not None, finding=fix)  # fmt: skip
                except Refusal:
                    continue  # a branch of some other lab's approach
                except Exception as error:  # whatever fails for one pull request is that one's failure (not KeyboardInterrupt or SystemExit)
                    failed = error
            try:  # GitHub's ``main`` at each poll, so the owner's own commits reach the lab too, not only a merged pull request (D-250)
                self.fetch_main()
            except Exception as error:  # as below
                failed = error
            for pr in (p for p in self.records() if p.state == "open"):
                try:
                    seen = self.call("GET", f"/pulls/{pr.id[3:]}")
                    sha = seen["head"]["sha"]
                    if (
                        checkers.has(sha) and (sha != pr.head or sha not in pr.heads)
                    ):  # what GitHub has now is the head; one the record lacks joins ``heads``. ``save`` validates it
                        pr = self.save(pr, head=sha, heads=pr.heads if sha in pr.heads else [*pr.heads, sha])  # fmt: skip
                    if seen.get("merged") is True:
                        if not self.fetch_main():  # refused (student work): the pull request is looked at again at the next poll
                            continue
                        self.save(pr, state="merged")
                        emit(sub.events, "pr.merged", pr.id, f"{pr.id} was merged into main")  # fmt: skip
                    elif seen.get("state") == "closed":
                        self.reject(pr, pr.closed_by or "owner")
                except Exception as error:  # as above
                    failed = error
            self.failures = self.failures + 1 if failed else 0
            if failed:
                logger.error("polling GitHub failed (%d in a row): %s", self.failures, failed)  # fmt: skip
                if self.failures == FAILURES_BEFORE_PING:
                    emit(sub.events, "github.failed", "github", f"the lab could not read its pull requests from GitHub for {self.failures} polls in a row: {str(failed)[:100]}")  # fmt: skip
        main = lab_git(
            self.project, "rev-parse", "--verify", self.sub.lab.project.main_ref
        )
        for pr in (p for p in self.records() if p.state == "closed"):
            if pr.id not in self.rejections():
                self.reject(pr, pr.closed_by or "lab_manager")
            elif not pr.lifted and self.holding(pr.heads, [main]):
                self.save(pr, lifted=True)
                emit(sub.events, "pr.rejection_lifted", pr.id, f"{pr.id}, rejected earlier, is now on main; its rejection no longer blocks")  # fmt: skip
        agent_trials = {t: r.commit for t, r in sub.runs.items() if r.kind == "agent" and r.approach and sub.state(t) == "counted"}  # fmt: skip
        blocked = self.blocked(set(agent_trials.values()))
        for trial in sorted(t for t, c in agent_trials.items() if c in blocked):
            sub.move([trial], "reviewed", review=sub.last[trial].get("review", "placeholder"))  # fmt: skip
        ready = [p for p in self.records() if p.state == "open" and not p.conflict and self.usable(p)]  # fmt: skip
        if self.dirty or {p.id for p in ready} != self.included:
            self.rebuild(
                ready
            )  # also when a review that covered a head has failed since, or one has passed
        self.reference_runs()

    def reject(self, pr: PullRequest, by: str) -> None:
        """Record that ``pr`` was closed without a merge: the decision ``capability_rejected`` by ``by`` (first, and only if there is none), the record as closed, then the news for each student whose trials ran on it (spec Sec. 5.5.6, item 4).

        The tag itself is derived (:meth:`blocked`). The decision comes before the record, so a crash between them leaves a record that the next poll closes.
        """
        sub = self.sub
        if pr.id not in self.rejections():
            append_decision(sub.decisions, kind="capability_rejected", by=by, target=pr.id, reason="closed without a merge")  # fmt: skip
        self.save(pr, state="closed")
        emit(sub.events, "pr.closed", pr.id, f"{pr.id} was closed without a merge")
        runs = {t: r for t, r in sub.runs.items() if r.kind == "agent" and r.student}
        hit = self.blocked({r.commit for r in runs.values()})
        owners = sub.owners()
        for student in sorted({owners[t] for t, r in runs.items() if r.commit in hit}):
            emit(sub.events, "capability.rejected", pr.id, f"{pr.id}, a pull request your trials ran on, was rejected: those trials no longer count", data={"agent": student})  # fmt: skip

    def fetch_main(self) -> bool:
        """Bring GitHub's ``main`` into the lab (spec Sec. 5.5.6, item 4): fetch it, move the lab's ``main`` to it, and publish it to the mirror and the hidden clone.

        Called at each poll (D-250) and for each merged pull request. A ``main`` the lab already has changes nothing.

        Returns
        -------
        bool
            ``True`` if the lab's ``main`` is GitHub's now; ``False`` if GitHub's does not hold the lab's (the lab never goes back) or
            fast-forwards student work (:func:`adopt_main`): nothing moved, and the owner is told once per refused ``main`` (``main.diverged``),
            which is no failure of GitHub.

        Raises
        ------
        GitHubError
            The fetch failed.
        """
        name = self.sub.lab.project.main_branch
        self.git("fetch", "--quiet", "--no-tags", "--no-recurse-submodules", "--no-write-fetch-head", self.remote, f"+{self.sub.lab.project.main_ref}:{GITHUB_MAIN_REF}")  # fmt: skip
        new = lab_git(self.project, "rev-parse", "--verify", GITHUB_MAIN_REF)
        if new == lab_git(self.project, "rev-parse", "--verify", self.sub.lab.project.main_ref):  # fmt: skip
            return True  # adopt_main moves the lab's main last, after its pushes: a main the lab has was published
        try:
            if adopt_main(self.sub.root, self.sub.lab.project, new, self.sub.events):
                self.dirty = True  # the pending branch is main plus the open pull requests: rebuilt on the new main
                return True
            refusal = f"{name} {new[:12]} does not contain the lab's {name}, so it was not adopted"  # fmt: skip
        except StudentWorkError as error:
            refusal = str(error)
        if self.refused != refusal:
            self.refused = refusal
            emit(self.sub.events, "main.diverged", name, f"GitHub's {refusal}")
        return False

    def rebuild(self, ready: list[PullRequest]) -> None:
        """Make the pending branch from the :meth:`usable`, non-conflicting open pull requests ``ready`` (:meth:`step`, item 4), publish it to the mirror, and mark conflicts."""
        sub, tip = (
            self.sub,
            lab_git(
                self.project, "rev-parse", "--verify", self.sub.lab.project.main_ref
            ),
        )
        self.included = set()
        for pr in ready:
            merged = merge_commit(self.project, tip, pr.head, f"pending: {pr.id}")
            if merged is None:
                self.save(pr, conflict=True)
                emit(sub.events, "pr.conflict", pr.id, f"{pr.id} does not merge cleanly with main and the pull requests before it: update it", data={"agent": pr.author})  # fmt: skip
            else:
                tip = merged
                self.included.add(pr.id)
        lab_git(self.project, "update-ref", "refs/lab/pending", tip)
        lab_git(self.project, "push", "--quiet", str(sub.root / "mirror.git"), f"+{tip}:refs/heads/{PENDING_BRANCH}")  # fmt: skip
        self.dirty = False
        for pr in ready:
            if (
                pr.id in self.included
            ):  # a problem that waits on this one is asked once, by the journal, to review its entry (R5-23)
                sub.ask_waiting_review(
                    pr.problem, f"put code of {pr.id} on the pending branch"
                )

    def reference_runs(self) -> None:
        """Bring a shared bug fix into each open problem's reference and rerun it (spec Sec. 5.5.6, item 6; D-144).

        1. **Merge.** For each bug-fix pull request that is on the pending branch or merged into ``main`` and is still :meth:`usable` (a passed review covers its head now, and it holds no rejected head), and each problem that has a
           baseline commit and is not closed, whose reference (:meth:`~autoresearch.trial_tools.TrialTools.reference`) lacks its head: merge the head into
           the reference (:func:`~autoresearch.checkers.merge_commit`). A conflict skips that problem and tells the postdoc once (``pr.conflict``). If the problem's pool
           cannot pay for the runs of item 2, nothing is written and the next step tries again. Otherwise write ``reference_change``
           ``{commit: <the merge>, source: PR-<n>}`` and publish the reference.
        2. **Rerun.** Every ``reference_change`` of a pull request that is still :meth:`usable`, whose commit holds no rejected head, and that has no ``baseline`` run yet at its commit gets
           ``acceptance.seeds`` ``baseline`` runs of that commit with the template and steps of ``evaluation.noise_run``, charged to the problem pool. It is a
           separate pass so that a crash between the decision and the runs loses nothing.
        """
        sub, trials, checkers = self.sub, self.trials, self.sub.checkers
        run, seeds = sub.lab.evaluation.noise_run, list(range(sub.lab.acceptance.seeds))
        fixes = [
            p
            for p in self.records()
            if p.bug_fix and (p.state == "merged" or p.id in self.included)
        ]
        closed = sub.closed_problems()
        problems = [x for x in list_records(sub.notebook, Problem) if x.baseline_commit and x.id not in closed] if fixes else []  # fmt: skip
        for problem in problems:
            for pr in fixes:
                ref = trials.reference(problem)
                if ref.commit is None or checkers.ancestor(pr.head, ref.commit) or self.blocked([ref.commit]) or not self.usable(pr):  # fmt: skip
                    continue  # nothing to add, or the head is no longer covered (checked at each use)
                merged = merge_commit(
                    self.project,
                    ref.commit,
                    pr.head,
                    f"reference of {problem.id} with {pr.id}",
                )
                if merged is None:
                    if (key := (pr.id, problem.id, ref.commit)) not in self.told:
                        self.told.add(key)
                        emit(sub.events, "pr.conflict", pr.id, f"the bug fix {pr.id} does not merge into the reference of {problem.id}: resolve it with the author", data={"agent": "postdoc"})  # fmt: skip
                    continue
                if not self.can_pay(problem, pr.id):
                    continue
                lab_git(
                    self.project,
                    "update-ref",
                    f"refs/lab/merges/{pr.id}-{problem.id}",
                    merged,
                )
                append_decision(sub.decisions, kind="reference_change", by="lab_manager", target=problem.id, value={"commit": merged, "source": pr.id})  # fmt: skip
                trials.reference(problem, publish=True)
        by_id = {p.id: p for p in self.records()}
        for d in read_decisions(sub.decisions.path):
            if d.kind == "reference_change" and d.value["source"].startswith("PR-") and not any(r.kind == "baseline" and r.problem == d.target and r.commit == d.value["commit"] for r in sub.runs.values()) and self.usable(by_id[d.value["source"]]) and not self.blocked([d.value["commit"]]):  # fmt: skip
                if not self.can_pay(
                    problem := sub.find(Problem, d.target)[0], d.value["source"]
                ):
                    continue
                sub.add_batch("baseline", template=run.template, overrides=[{}] * len(seeds), seeds=seeds, steps=run.steps, commit=d.value["commit"], branch=f"lab/reference/{problem.id}", problem=problem.id)  # fmt: skip

    def can_pay(self, problem: Problem, source: str) -> bool:
        """Say whether ``problem``'s pool can pay for the reruns of a bug fix (``acceptance.seeds`` ``baseline`` runs of ``evaluation.noise_run``); if not, log why and say no, so the next step tries again."""
        sub, run, seeds = (
            self.sub,
            self.sub.lab.evaluation.noise_run,
            list(range(self.sub.lab.acceptance.seeds)),
        )
        try:
            sub.check_budgets("baseline", problem, None, sub.quote(sub.lab.templates[run.template], run.steps, seeds)[1], len(seeds))  # fmt: skip
        except Refusal as refusal:
            logger.warning(
                "the reruns of %s with %s wait: %s", problem.id, source, refusal.reason
            )
            return False
        return True

    # ------------------------------------------------------------------------------ the stand-in's buttons

    def merge(self, number: int) -> None:
        """Merge an open pull request on GitHub with the merge token (the stand-in's test-only button; spec Sec. 5.5.6, item 1). The next poll sees the result.

        Raises
        ------
        Refusal
            ``not_found`` (no open pull request of that number), ``not_offered`` (no ``github.merge_token_file``, which only a test lab has),
            ``invalid`` (the head is not :meth:`usable` now: a review that covered it has failed, or it holds a rejected head), ``github_unavailable``
            (GitHub refused: for example the head changed, or the pull request does not merge).
        """
        pr = next((p for p in self.records() if p.id == f"PR-{number}" and p.state == "open"), None)  # fmt: skip
        if pr is None:
            raise Refusal("not_found", f"PR-{number} is not an open pull request of this lab")  # fmt: skip
        if self.sub.lab.github.merge_token_file is None:
            raise Refusal("not_offered", "this lab has no merge token: a pull request is merged on GitHub by the owner")  # fmt: skip
        if not self.usable(pr):
            raise Refusal("invalid", f"{pr.id} is not covered by a passed review now, or holds code that was rejected: it is not merged")  # fmt: skip
        try:
            self.call("PUT", f"/pulls/{number}/merge", {"sha": pr.head, "merge_method": "merge"}, token_file=self.sub.lab.github.merge_token_file)  # fmt: skip
        except GitHubError as error:
            raise Refusal("github_unavailable", f"GitHub refused the merge: {str(error)[:150]}") from None  # fmt: skip
        self.next_poll = datetime.min.replace(tzinfo=UTC)  # the next step polls

    def close(self, number: int, by: str) -> None:
        """Close an open pull request on GitHub with the ordinary token and record the rejection by ``by`` (the stand-in's button; spec Sec. 5.5.6, item 4).

        The record names ``by`` (``closed_by``) before GitHub is asked, so a crash after the close is repaired by the poll with the right actor.
        """
        pr = next((p for p in self.records() if p.id == f"PR-{number}" and p.state == "open"), None)  # fmt: skip
        if pr is None:
            raise Refusal("not_found", f"PR-{number} is not an open pull request of this lab")  # fmt: skip
        named = self.save(pr, closed_by=by)
        try:
            self.call("PATCH", f"/pulls/{number}", {"state": "closed"})
        except GitHubError as error:
            if error.status and 400 <= error.status < 500:
                self.save(
                    pr, closed_by=None
                )  # GitHub refused: nobody closed it. After any other failure it may have, and the poll will see; the actor stays on the record
            raise Refusal("github_unavailable", f"GitHub refused the close: {str(error)[:150]}") from None  # fmt: skip
        self.reject(named, by)
