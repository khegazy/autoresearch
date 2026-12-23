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
* **Polling.** Every ``github.poll_minutes`` the lab reads each of its open pull requests by number (one ``GET`` each, which
  returns ``state`` and ``merged``; the list endpoint pages 30 at a time and would need paging, D-143).

Tested by tests/test_pulls.py with a fake GitHub on ``httpx.MockTransport``, and by tests/site/test_pulls_site.py against the
test lab's private repository.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from pydantic import Field

from autoresearch.agent import check_private
from autoresearch.git_fetch import lab_git
from autoresearch.lab_tools import Refusal, Tool
from autoresearch.library import MAX_ANSWER_BYTES
from autoresearch.pings import _HIDDEN_ID, emit
from autoresearch.proxy import Agent
from autoresearch.records import (
    IDENTITY,
    Approach,
    Finding,
    Problem,
    PullRequest,
    Review,
    Strict,
    append_decision,
    ident,
    list_records,
    read_decisions,
    read_state_json,
    write_state_json,
)
from autoresearch.show import show
from autoresearch.submission import Submission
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
# The dates of the lab's own commits: fixed, so a merge of the same two commits is the same commit (a rerun after a crash finds it).
FIXED = {"GIT_AUTHOR_DATE": "@0 +0000", "GIT_COMMITTER_DATE": "@0 +0000", "GIT_AUTHOR_NAME": "autoresearch lab", "GIT_AUTHOR_EMAIL": "lab@localhost", "GIT_COMMITTER_NAME": "autoresearch lab", "GIT_COMMITTER_EMAIL": "lab@localhost"}  # fmt: skip
PENDING_BRANCH = "pending"
WORKFLOW_DIR = ".github"  # GitHub runs the workflows under it, with the repository's secrets: no commit pushed there may touch it
HTTPS = (
    "-c",
    "protocol.https.allow=always",
    "-c",
    "credential.helper=",
)  # the one place ``protocol.allow=never`` is lifted, for https only


class GitHubError(RuntimeError):
    """GitHub could not be reached, refused a call, or answered something the lab cannot read; the text never holds a token."""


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
    text = _HIDDEN_ID.sub("[id]", show(text, "text"))
    fence = "`" * max(
        3, max((len(run) for run in re.findall(r"`+", text)), default=0) + 1
    )
    return f"{fence}text\n{text}\n{fence}"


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
        if sub.lab.github is None or sub.checkers is None:
            raise ValueError(
                "pull requests need the github settings and the checkers (phase 2)"
            )
        self.sub, self.trials, self.gh, self.checkers = (
            sub,
            trials,
            sub.lab.github,
            sub.checkers,
        )
        self.private, self.dir, self.project = (
            sub.state_dir.parent,
            sub.state_dir / "pulls",
            sub.root / "project",
        )
        if self.gh.merge_token_file and not standin:
            raise ValueError("github.merge_token_file is for a test lab only (lab.professor: stand_in); a real lab's pull requests are merged on GitHub by the owner")  # fmt: skip
        for name in (
            self.gh.token_file,
            self.gh.merge_token_file,
        ):  # refused at the start, not at the first call; read again, and only then, at each use
            if name:
                check_private(self.private / name)
        self.owner = self.gh.repo.split("/")[0]
        self.remote = remote or f"https://github.com/{self.gh.repo}.git"
        self.client = client or httpx.Client(
            timeout=CALL_TIMEOUT_S, follow_redirects=False, trust_env=False
        )
        self.base = (
            sub.lab.project.main_branch
        )  # the pull requests' base branch, and the lab's ``main``
        self.main = f"refs/heads/{self.base}"
        self.dirty = True  # the pending branch is rebuilt at the first step, and whenever a pull request opens, changes, merges or closes
        self.next_poll, self.failures = datetime.min.replace(tzinfo=UTC), 0
        self.included: set[str] = (
            set()
        )  # the open pull requests in the pending branch as built (memory; rebuilt at the start)
        self.told: set[tuple[str, str, str]] = (
            set()
        )  # (PR, problem, reference commit) whose conflict the postdoc was told of
        self.memo: dict[
            tuple[str, str, tuple[str, ...], bool], bool
        ] = {}  # (commit, main, rejected heads, run names a rejected PR) -> blocked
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
            token = check_private(self.private / name).read_text().strip()
        except (OSError, ValueError) as error:
            raise GitHubError(
                f"the token file {name} cannot be used: {error}"
            ) from None
        if not token:
            raise GitHubError(f"the token file {name} is empty")
        return token

    def call(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        token_file: str | None = None,
    ) -> Any:  # noqa: ANN401  (GitHub's answer: an object or a list)
        """Make one REST call on the project's repository (``path`` after ``/repos/<owner>/<name>``) and return the decoded JSON answer.

        The token (``github.token_file``, or ``token_file`` for the merge button) goes in the ``Authorization`` header only. The call
        has a timeout, never follows a redirect, reads at most :data:`~autoresearch.library.MAX_ANSWER_BYTES` and raises
        :class:`GitHubError` for any status of 300 or more, with GitHub's own ``message`` (cut to 200 characters).
        """
        token = self.secret(token_file or self.gh.token_file)
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": API_VERSION, "User-Agent": CLIENT_NAME}  # fmt: skip
        try:
            with self.client.stream(
                method, f"{API}/repos/{self.gh.repo}{path}", json=body, headers=headers
            ) as answer:
                data = b""
                for chunk in answer.iter_bytes():
                    data += chunk
                    if len(data) > MAX_ANSWER_BYTES:
                        raise GitHubError("the answer is too large")
            decoded = json.loads(data or b"null")
        except (httpx.HTTPError, ValueError) as error:
            raise GitHubError(
                f"{method} {path}: {type(error).__name__}"
            ).with_traceback(None) from None
        if answer.status_code >= 300:
            message = decoded.get("message", "") if isinstance(decoded, dict) else ""
            raise GitHubError(
                f"{method} {path}: GitHub answered {answer.status_code}: {str(message).replace(token, '***')[:200]}"
            )
        return decoded

    def git(self, *args: str, token_file: str | None = None) -> str:
        """Run a ``git`` command that talks to GitHub (a push or a fetch) in the lab's clone, with the token in the environment of this call only.

        The credential helper prints ``username=<owner>`` and ``password=$LAB_GITHUB_TOKEN``; the setting ``credential.helper=`` before it clears every other
        helper, and git never prompts (``GIT_TERMINAL_PROMPT=0`` in :func:`~autoresearch.git_fetch.lab_git`).
        """
        token = self.secret(token_file or self.gh.token_file)
        helper = f'!f() {{ echo username={self.owner}; echo "password=$LAB_GITHUB_TOKEN"; }}; f'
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

    def merge_commit(self, ours: str, theirs: str, message: str) -> str | None:
        """Return a commit that merges ``theirs`` into ``ours`` (both parents), or ``None`` if they conflict; no working tree is used (module docstring)."""
        try:
            tree = lab_git(
                self.project,
                "merge-tree",
                "--write-tree",
                "--no-messages",
                ours,
                theirs,
            )
        except RuntimeError as error:
            if (
                getattr(error, "returncode", None) == 1
            ):  # exit status 1: conflicts (git-merge-tree documentation); both commits exist, so no other cause gives it
                return None
            raise
        return lab_git(
            self.project,
            *IDENTITY,
            "commit-tree",
            tree.splitlines()[0],
            "-p",
            ours,
            "-p",
            theirs,
            "-m",
            message,
            env=FIXED,
        )  # type: ignore[return-value]

    # ------------------------------------------------------------------------------ records

    def records(self) -> list[PullRequest]:
        """Return the lab's pull requests by GitHub number."""
        return sorted((read_state_json(p, PullRequest) for p in self.dir.glob("PR-*.json")), key=lambda r: int(r.id[3:]))  # fmt: skip

    def save(self, pr: PullRequest) -> None:
        """Write a pull request's record durably and have the pending branch rebuilt."""
        write_state_json(self.dir / f"{pr.id}.json", pr, overwrite=True)
        self.dirty = True

    def holds(self, head: str, commit: str) -> bool:
        """Say whether ``commit`` is, or descends from, ``head``; ``False`` for a commit the lab's clone does not hold."""
        return self.checkers.has(commit) and self.checkers.ancestor(head, commit)

    def pending(self, commit: str) -> list[str]:
        """Return the open pull requests whose head is an ancestor of ``commit`` (a run's ``pending_capabilities``; spec Sec. 5.5.6, item 5)."""
        return [
            pr.id
            for pr in self.records()
            if pr.state == "open" and self.holds(pr.head, commit)
        ]

    def rejections(self) -> set[str]:
        """Return the pull requests that have a ``capability_rejected`` decision."""
        return {d.target for d in read_decisions(self.sub.decisions.path) if d.kind == "capability_rejected"}  # fmt: skip

    def blocked(self, commits: Iterable[str]) -> set[str]:
        """Return the ``commits`` that hold any head a rejected pull request ever had, or that a run names in ``pending_capabilities`` as a rejected pull request, and are not on ``main`` (spec Sec. 5.5.6, item 4).

        A trial at such a commit carries the blocking tag: it cannot count (:meth:`~autoresearch.checkers.Checkers.count`), and a counted one moves
        back to ``reviewed`` (:meth:`step`). A pull request that is closed and then reopened under a new number is no way round it: its head holds the old one.
        """
        rejected = self.rejections()
        if not rejected:
            return set()
        heads = tuple(h for pr in self.records() if pr.id in rejected for h in pr.heads)
        named = {r.commit for r in self.sub.runs.values() if rejected & set(r.pending_capabilities)}  # fmt: skip
        main, found = lab_git(self.project, "rev-parse", "--verify", self.main), set()
        for commit in commits:
            key = (commit, main, heads, commit in named)
            if key not in self.memo:
                self.memo[key] = (key[3] or any(self.holds(h, commit) for h in heads)) and not (self.checkers.has(commit) and self.checkers.ancestor(commit, main))  # fmt: skip
            if self.memo[key]:
                found.add(commit)
        return found

    def usable(self, pr: PullRequest) -> bool:
        """Say whether ``pr``'s head may enter the pending branch or a reference now: it holds no rejected head and a passed review covers it at this moment."""
        return (
            not self.blocked([pr.head])
            and self.checkers.review_of(self.sub.find(Approach, pr.approach)[0], [pr.head])[2] == "covered"
        )  # fmt: skip

    def covered_open(self) -> set[str]:
        """Return the open, non-conflicting pull requests that are :meth:`usable`; the pending branch holds exactly these."""
        return {p.id for p in self.records() if p.state == "open" and not p.conflict and self.usable(p)}  # fmt: skip

    # ------------------------------------------------------------------------------ the tool

    def open_pull_request(self, agent: Agent, a: OpenPullRequest) -> dict[str, Any]:
        """Push the caller's approach branch to GitHub as ``lab/<A-id>`` and open (or update) its pull request into ``main`` (spec Sec. 5.2, 5.5.6 items 3 and 6).

        The approach is the caller's newest agreed one; its head is the branch as published on the mirror. The head must be covered by a passed review
        (:meth:`~autoresearch.checkers.Checkers.require`: else ``unreviewed``, naming the review the lab starts, or ``review_failed``). The title and the
        body are the lab's: the review's id and verdict, its ``tests_run`` counts, ``bug_fix``, and, each in a fenced block (:func:`fenced`), the changed
        files and the description. A pull request already open for ``lab/<A-id>`` on GitHub is updated to the new head (a call with the same head changes
        nothing); one a crash left on GitHub without a record is taken up, not duplicated.

        Raises
        ------
        Refusal
            ``approach_not_agreed``; ``invalid`` (``bug_fix`` and ``finding`` do not go together, or the finding is not the caller's); ``not_found``
            (no published branch); ``unreviewed``, ``review_failed``; ``github_unavailable`` (a push or a call failed; nothing is recorded, so the call may be repeated).
        """
        sub, checkers = self.sub, self.checkers
        if a.bug_fix != (a.finding is not None):
            raise Refusal("invalid", "bug_fix and finding go together: a shared bug fix names your finding that announces it, and a finding is named only with bug_fix")  # fmt: skip
        if a.finding is not None:
            finding, _ = sub.find(Finding, a.finding)
            if finding.originator != agent.lab_id or finding.status == "retracted":
                raise Refusal(
                    "invalid", f"{a.finding} is not an unretracted finding of yours"
                )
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
        if lab_git(
            self.project,
            "rev-list",
            "--full-history",
            "-n1",
            f"{self.main}..{head}",
            "--",
            WORKFLOW_DIR,
        ):  # every commit that would be pushed, merges and side branches included
            raise Refusal("invalid", f"a commit of {approach.branch} adds or changes a path under {WORKFLOW_DIR}/, which GitHub runs (Actions): a pull request may not touch it; remove that change first")  # fmt: skip
        checkers.require(approach, [head], {"kind": "pull_request", "requested_by": "lab_manager", "purpose": f"The head of {approach.id}, proposed as a pull request."})  # fmt: skip
        review_id = checkers.review_of(approach, [head])[1]
        review = sub.find(Review, review_id)[0] if review_id else None
        branch = f"lab/{approach.id}"
        files = lab_git(self.project, "diff", "--no-renames", "--name-only", "-z", f"{self.main}...{head}").split("\0")  # fmt: skip
        files = [f for f in files if f]
        listed = "\n".join(files[:MAX_FILES_LISTED]) + (f"\n... and {len(files) - MAX_FILES_LISTED} more" if len(files) > MAX_FILES_LISTED else "")  # fmt: skip
        title = (
            f"{approach.id}: shared bug fix"
            if a.bug_fix
            else f"{approach.id}: change from the lab"
        )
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
        try:
            found = self.call(
                "GET", f"/pulls?state=open&head={self.owner}:{branch}&per_page=1"
            )
            record = read_state_json(self.dir / f"PR-{found[0]['number']}.json", PullRequest) if found and (self.dir / f"PR-{found[0]['number']}.json").exists() else None  # fmt: skip
            if record is not None and record.head == head:
                return {"pull_request": record.id, "status": "unchanged"}
            self.git("push", "--quiet", self.remote, f"+{head}:refs/heads/{branch}")
            made = found[0] if found else self.call("POST", "/pulls", {"title": title, "head": branch, "base": self.base, "body": body, "maintainer_can_modify": False})  # fmt: skip
            if found:
                self.call(
                    "PATCH", f"/pulls/{made['number']}", {"title": title, "body": body}
                )
        except GitHubError as error:
            logger.error("open_pull_request of %s failed: %s", agent.lab_id, error)
            raise Refusal("github_unavailable", f"GitHub could not be reached or refused the call ({str(error)[:120]}); nothing was changed, try again later") from None  # fmt: skip
        pr = PullRequest(id=f"PR-{made['number']}", created_at=record.created_at if record else utc_now(), approach=approach.id, problem=approach.problem, author=agent.lab_id, heads=[*record.heads, head] if record else [head], review=review_id, bug_fix=a.bug_fix, finding=a.finding)  # fmt: skip
        lab_git(
            self.project, "update-ref", f"refs/lab/pulls/{pr.id}", head
        )  # keeps the head reachable whatever the author's branch does next
        self.save(pr)
        if record is None:
            emit(sub.events, "pr.opened", pr.id, f"{agent.lab_id} opened {pr.id} for {approach.id}" + (" (a shared bug fix)" if a.bug_fix else ""), data={"agent": agent.lab_id})  # fmt: skip
        return {"pull_request": pr.id}

    # ------------------------------------------------------------------------------ the step

    def step(self) -> None:
        """One pass under the lab's lock (spec Sec. 5.5.6, items 4 to 6): poll, tag, rebuild the pending branch, start the bug-fix reruns.

        1. **Poll** each open pull request when ``github.poll_minutes`` have passed. Merged: fetch ``main`` into the lab's clones (a failure leaves the
           record open, so the next poll tries again). Closed without a merge: :meth:`reject` with ``by: owner``. Four failed polls in a row send
           the owner ``github.failed`` once.
        2. **Tag**: a ``counted`` trial at a commit that :meth:`blocked` returns moves back to ``reviewed``.
        3. **Pending branch** (when something changed, or the set of covered pull requests did): ``main`` plus each open pull request that is
           :meth:`usable` (its head is covered by a passed review now and holds no rejected head) and not marked as conflicting, merged in the order of the pull-request numbers; one that does not merge cleanly is marked
           ``conflict``, its author is told (``pr.conflict``) and it stays out until updated. The result is published to the mirror as ``pending``.
        4. **Bug fixes**: :meth:`reference_runs`.
        """
        sub = self.sub
        now = sub.clock()
        if now >= self.next_poll:
            self.next_poll = now + timedelta(minutes=self.gh.poll_minutes)
            try:
                for pr in (p for p in self.records() if p.state == "open"):
                    seen = self.call("GET", f"/pulls/{pr.id[3:]}")
                    if seen.get("merged"):
                        self.fetch_main()
                        self.save(pr.model_copy(update={"state": "merged"}))
                        emit(
                            sub.events,
                            "pr.merged",
                            pr.id,
                            f"{pr.id} was merged into main",
                        )
                    elif seen.get("state") == "closed":
                        self.reject(pr, "owner")
                self.failures = 0
            except GitHubError as error:
                self.failures += 1
                logger.error(
                    "polling GitHub failed (%d in a row): %s", self.failures, error
                )
                if self.failures == FAILURES_BEFORE_PING:
                    emit(sub.events, "github.failed", "github", f"the lab could not read its pull requests from GitHub for {self.failures} polls in a row: {str(error)[:100]}")  # fmt: skip
        agent_trials = {t: r.commit for t, r in sub.runs.items() if r.kind == "agent" and r.approach and sub.state(t) == "counted"}  # fmt: skip
        for pr in (
            p
            for p in self.records()
            if p.state == "closed" and p.id not in self.rejections()
        ):  # a closed record always has its decision
            self.reject(pr, "lab_manager")
        blocked = self.blocked(set(agent_trials.values()))
        for trial in sorted(t for t, c in agent_trials.items() if c in blocked):
            sub.move(
                [trial], "reviewed", review=sub.last[trial].get("review", "placeholder")
            )
        if self.dirty or self.covered_open() != self.included:
            self.rebuild()  # also when a review that covered a head has failed since, or one has passed
        self.reference_runs()

    def reject(self, pr: PullRequest, by: str) -> None:
        """Record that ``pr`` was closed without a merge: the decision ``capability_rejected`` by ``by``, then the news for each student whose trials ran on it (spec Sec. 5.5.6, item 4).

        The tag itself is derived (:meth:`blocked`); this writes the decision (first, and only if there is none), saves the record and tells each student.
        """
        sub = self.sub
        if (
            pr.id not in self.rejections()
        ):  # the decision first: a crash before the record is saved is repaired by the next poll
            append_decision(sub.decisions, kind="capability_rejected", by=by, target=pr.id, reason="closed without a merge")  # fmt: skip
        self.save(pr.model_copy(update={"state": "closed"}))
        emit(sub.events, "pr.closed", pr.id, f"{pr.id} was closed without a merge")
        runs = {t: r for t, r in sub.runs.items() if r.kind == "agent" and r.student}
        hit = self.blocked({r.commit for r in runs.values()})
        for student in sorted({r.student for r in runs.values() if r.commit in hit}):
            emit(sub.events, "capability.rejected", pr.id, f"{pr.id}, a pull request your trials ran on, was rejected: those trials no longer count", data={"agent": student})  # fmt: skip

    def fetch_main(self) -> None:
        """Bring GitHub's ``main`` into the lab (spec Sec. 5.5.6, item 4): fetch it, move the lab's ``main`` to it, and publish it to the mirror and the hidden clone.

        Refused (``GitHubError``) unless the lab's ``main`` is an ancestor of GitHub's: the lab never goes back.
        """
        name = self.base
        self.git("fetch", "--quiet", "--no-tags", "--no-recurse-submodules", "--no-write-fetch-head", self.remote, f"+{self.main}:refs/lab/github-main")  # fmt: skip
        new = lab_git(self.project, "rev-parse", "--verify", "refs/lab/github-main")
        if not self.checkers.ancestor(
            lab_git(self.project, "rev-parse", "--verify", self.main), new
        ):
            raise GitHubError(
                f"GitHub's {name} does not contain the lab's {name}; it was not adopted"
            )
        lab_git(self.project, "update-ref", self.main, new)
        lab_git(
            self.project,
            "push",
            "--quiet",
            str(self.sub.root / "mirror.git"),
            f"+{new}:{self.main}",
        )
        lab_git(
            self.project,
            "push",
            "--quiet",
            str(self.sub.root / "project-hidden"),
            f"+{new}:refs/lab/main",
        )  # the hidden clone has ``main`` checked out

    def rebuild(self) -> None:
        """Make the pending branch (:meth:`step`, item 3), publish it to the mirror, and mark conflicts."""
        sub, tip = self.sub, lab_git(self.project, "rev-parse", "--verify", self.main)
        self.included, covered = set(), self.covered_open()
        for pr in (p for p in self.records() if p.id in covered):
            merged = self.merge_commit(tip, pr.head, f"pending: {pr.id}")
            if merged is None:
                self.save(pr.model_copy(update={"conflict": True}))
                emit(sub.events, "pr.conflict", pr.id, f"{pr.id} does not merge cleanly with main and the pull requests before it: update it", data={"agent": pr.author})  # fmt: skip
            else:
                tip = merged
                self.included.add(pr.id)
        lab_git(self.project, "update-ref", "refs/lab/pending", tip)
        lab_git(
            self.project,
            "push",
            "--quiet",
            str(sub.root / "mirror.git"),
            f"+{tip}:refs/heads/{PENDING_BRANCH}",
        )
        self.dirty = False

    def reference_runs(self) -> None:
        """Bring a shared bug fix into each open problem's reference and rerun it (spec Sec. 5.5.6, item 6; D-144).

        1. **Merge.** For each bug-fix pull request that is on the pending branch or merged into ``main`` and is still :meth:`usable` (a passed review covers its head now, and it holds no rejected head), and each problem that has a
           baseline commit and is not closed, whose reference (:meth:`~autoresearch.trial_tools.TrialTools.reference`) lacks its head: merge the head into
           the reference (:meth:`merge_commit`). A conflict skips that problem and tells the postdoc once (``pr.conflict``). If the problem's pool
           cannot pay for the runs of item 2, nothing is written and the next step tries again. Otherwise write ``reference_change``
           ``{commit: <the merge>, source: PR-<n>}`` and publish the reference.
        2. **Rerun.** Every ``reference_change`` of a pull request that is still :meth:`usable`, whose commit holds no rejected head, and that has no ``baseline`` run yet at its commit gets
           ``acceptance.seeds`` ``baseline`` runs of that commit with the template and steps of ``evaluation.noise_run``, charged to the problem pool. It is a
           separate pass so that a crash between the decision and the runs loses nothing.
        """
        sub, trials, checkers = self.sub, self.trials, self.checkers
        run, seeds = sub.lab.evaluation.noise_run, list(range(sub.lab.acceptance.seeds))
        fixes = [
            p
            for p in self.records()
            if p.bug_fix and (p.state == "merged" or p.id in self.included)
        ]
        problems = [x for x in list_records(sub.notebook, Problem) if x.baseline_commit and x.id not in sub.closed_problems()] if fixes else []  # fmt: skip
        for problem in problems:
            for pr in fixes:
                ref = trials.reference(problem)
                if ref.commit is None or checkers.ancestor(pr.head, ref.commit) or self.blocked([ref.commit]) or not self.usable(pr):  # fmt: skip
                    continue  # nothing to add, or the head is no longer covered (checked at each use)
                merged = self.merge_commit(
                    ref.commit, pr.head, f"reference of {problem.id} with {pr.id}"
                )
                if merged is None:
                    if (key := (pr.id, problem.id, ref.commit)) not in self.told:
                        self.told.add(key)
                        emit(sub.events, "pr.conflict", pr.id, f"the bug fix {pr.id} does not merge into the reference of {problem.id}: resolve it with the author", data={"agent": "postdoc"})  # fmt: skip
                    continue
                try:
                    sub.check_budgets("baseline", problem, None, sub.quote(sub.lab.templates[run.template], run.steps, seeds)[1], len(seeds))  # fmt: skip
                except Refusal as refusal:
                    logger.warning(
                        "the reruns of %s with %s wait: %s",
                        problem.id,
                        pr.id,
                        refusal.reason,
                    )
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
                try:
                    sub.check_budgets("baseline", problem := sub.find(Problem, d.target)[0], None, sub.quote(sub.lab.templates[run.template], run.steps, seeds)[1], len(seeds))  # fmt: skip
                except Refusal as refusal:
                    logger.warning(
                        "the reruns of %s with %s wait: %s",
                        d.target,
                        d.value["source"],
                        refusal.reason,
                    )
                    continue
                sub.add_batch("baseline", template=run.template, overrides=[{}] * len(seeds), seeds=seeds, steps=run.steps, commit=d.value["commit"], branch=f"lab/reference/{problem.id}", problem=problem.id)  # fmt: skip

    # ------------------------------------------------------------------------------ the stand-in's buttons

    def merge(self, number: int) -> None:
        """Merge an open pull request on GitHub with the merge token (the stand-in's test-only button; spec Sec. 5.5.6, item 1). The next poll sees the result.

        Raises
        ------
        Refusal
            ``not_offered`` (no ``github.merge_token_file``, which only a test lab has), ``not_found`` (no open pull request of that number),
            ``github_unavailable`` (GitHub refused: for example the head changed, or the pull request does not merge).
        """
        pr = self.open_record(number)
        if self.gh.merge_token_file is None:
            raise Refusal(
                "not_offered",
                "this lab has no merge token: a pull request is merged on GitHub by the owner",
            )
        try:
            self.call(
                "PUT",
                f"/pulls/{number}/merge",
                {"sha": pr.head, "merge_method": "merge"},
                token_file=self.gh.merge_token_file,
            )
        except GitHubError as error:
            raise Refusal(
                "github_unavailable", f"GitHub refused the merge: {str(error)[:150]}"
            ) from None
        self.next_poll = datetime.min.replace(tzinfo=UTC)  # the next step polls

    def close(self, number: int, by: str) -> None:
        """Close an open pull request on GitHub with the ordinary token and record the rejection by ``by`` (the stand-in's button; spec Sec. 5.5.6, item 4)."""
        pr = self.open_record(number)
        try:
            self.call("PATCH", f"/pulls/{number}", {"state": "closed"})
        except GitHubError as error:
            raise Refusal(
                "github_unavailable", f"GitHub refused the close: {str(error)[:150]}"
            ) from None
        self.reject(pr, by)

    def open_record(self, number: int) -> PullRequest:
        """Return the open pull request ``PR-<number>`` of the lab, or refuse with ``not_found``."""
        path = self.dir / f"PR-{number}.json"
        if (
            not path.exists()
            or (pr := read_state_json(path, PullRequest)).state != "open"
        ):
            raise Refusal(
                "not_found", f"PR-{number} is not an open pull request of this lab"
            )
        return pr
