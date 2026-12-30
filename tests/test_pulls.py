"""Pull requests and the pending branch (package F, interface spec Sec. 5.5.6; D-143, D-144).

GitHub is a fake on ``httpx.MockTransport`` (``FakeGitHub``): it checks the token in the ``Authorization`` header of every call, keeps the pull requests
it was told of and lets a test merge or close one as the owner would. The "remote" that pushes and fetches name is a local bare repository, so the
lab's own git commands run for real (the https settings and the credential helper are added to them as in a real lab). The rig is package C's:
real git repositories, the real checkers, and a reviewer played through its own tools.
"""

from __future__ import annotations

import json
import os
import subprocess
from datetime import UTC, datetime

import httpx
import pytest
from autoresearch.checkers import FIXED, merge_commit
from autoresearch.console import Console, Refused
from autoresearch.durable import read_jsonl
from autoresearch.lab_tools import CODES, Refusal
from autoresearch.pulls import (
    FAILURES_BEFORE_PING,
    GitHubError,
    OpenPullRequest,
    Pulls,
    fenced,
)
from autoresearch.records import (
    Approach,
    Finding,
    Problem,
    PullIntent,
    PullRequest,
    read_decisions,
    read_state_json,
    write_record,
)
from autoresearch.submission import GitHub, Settings

from helpers import SUBMISSION_LAB
from test_checkers import git, make_rig  # noqa: F401  (``make_rig`` is a fixture)
from test_review import (  # noqa: F401  (``rv`` is a fixture)
    rv,
    second_approach,
    side_branch,
)

TOKEN, MERGE_TOKEN = (
    "fake-token-AAA111",
    "fake-merge-token-BBB222",
)  # made up for these tests; no real token is ever read
SETTINGS = {"repo": "owner/test-lab", "token_file": "secrets/github_token", "merge_token_file": "secrets/github_merge_token", "poll_minutes": 5}  # fmt: skip
NOW = "2026-12-22T10:00:00Z"
PREFIX = "/repos/owner/test-lab"
EPOCH = datetime.min.replace(tzinfo=UTC)  # a poll is due


class FakeGitHub:
    """The four endpoints of spec Sec. 5.5.6 (create, update or close, read or list, merge), with the token checked on each call.

    ``bare`` is the local repository standing in for GitHub's git side: ``merge`` and ``close_on_github`` change the pull request here and, for a merge,
    move ``main`` of ``bare`` to the head, as GitHub's merge of a fast-forwardable pull request would.
    """

    def __init__(self, bare):
        self.bare, self.pulls, self.requests, self.next, self.down = (
            bare,
            {},
            [],
            7,
            False,
        )

    def __call__(self, request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("authorization")
        body = json.loads(request.content) if request.content else None
        self.requests.append({"method": request.method, "path": request.url.path, "query": request.url.query.decode(), "auth": auth, "body": body, "headers": dict(request.headers)})  # fmt: skip
        if self.down:
            return httpx.Response(502, json={"message": "Bad Gateway"})
        path, method = request.url.path.removeprefix(PREFIX), request.method
        merging = method == "PUT" and path.endswith("/merge")
        if auth != f"Bearer {MERGE_TOKEN if merging else TOKEN}":
            return httpx.Response(
                401 if auth is None else 403, json={"message": "Bad credentials"}
            )
        if method == "GET" and path == "/pulls":
            params = (
                request.url.params
            )  # ``state`` (open, or all) and, optionally, ``head`` as ``user:ref``
            head = params["head"].split(":", 1)[1] if "head" in params else None
            return httpx.Response(
                200,
                json=[
                    p
                    for p in self.pulls.values()
                    if params.get("state") in (p["state"], "all")
                    and head in (None, p["head"]["ref"])
                ],
            )
        if method == "POST" and path == "/pulls":
            sha = git(self.bare, "rev-parse", f"refs/heads/{body['head']}")
            n, self.next = self.next, self.next + 1
            self.pulls[n] = {"number": n, "state": "open", "merged": False, "title": body["title"], "body": body["body"], "head": {"ref": body["head"], "sha": sha, "repo": {"full_name": "owner/test-lab"}}, "base": body["base"]}  # fmt: skip
            return httpx.Response(201, json=self.pulls[n])
        pull = self.pulls[int(path.split("/")[2])]
        if method == "GET":
            return httpx.Response(200, json=pull)
        if method == "PATCH":
            pull.update(
                {k: v for k, v in body.items() if k in ("title", "body", "state")}
            )
            pull["head"]["sha"] = git(
                self.bare, "rev-parse", f"refs/heads/{pull['head']['ref']}"
            )
            return httpx.Response(200, json=pull)
        if merging:
            if body["sha"] != pull["head"]["sha"]:
                return httpx.Response(409, json={"message": "Head branch was modified"})
            self.merge(pull["number"])
            return httpx.Response(200, json={"merged": True})
        return httpx.Response(404, json={"message": "Not Found"})

    def merge(self, number: int) -> None:
        """The owner merges on GitHub with a merge commit (the button never fast-forwards; the lab refuses a ``main`` that does, D-179): ``main`` of the bare repository becomes a merge of the pull request's head."""
        pull = self.pulls[number]
        merged = merge_commit(self.bare, git(self.bare, "rev-parse", "refs/heads/main"), pull["head"]["sha"], f"Merge pull request {number}")  # fmt: skip
        git(self.bare, "update-ref", "refs/heads/main", merged)
        pull.update(state="closed", merged=True)

    def close_on_github(self, number: int) -> None:
        self.pulls[number]["state"] = "closed"


@pytest.fixture
def gh(rv, tmp_path, monkeypatch):  # noqa: F811
    """The rig of package C with ``github`` settings, a fake GitHub, a bare repository as its git side and ``Pulls`` built over them.

    The project's ``main`` stays at the rig's head: the work happens on the branch ``work``, so a pull request has a change to carry.
    """
    secrets = rv.p.private / "secrets"
    secrets.mkdir(mode=0o700, exist_ok=True)
    for name, token in (("github_token", TOKEN), ("github_merge_token", MERGE_TOKEN)):
        (secrets / name).write_text(token + "\n")
        (secrets / name).chmod(0o600)
    bare = tmp_path / "github.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", bare)
    git(
        bare, "config", "maintenance.auto", "false"
    )  # maintenance.auto=false in the repository's own config: a local push starts receive-pack with the -c and environment settings cleared (git's local_repo_env, connect.c)
    git(rv.project, "push", "-q", bare, "main:refs/heads/main")
    git(rv.project, "checkout", "-qb", "work")
    rv.sub.lab = rv.sub.lab.model_copy(update={"github": GitHub(**SETTINGS)})
    rv.fake = FakeGitHub(bare)
    rv.bare = bare
    checkers, submit_trial = rv.sub.checkers, rv.sub.submit_trial
    monkeypatch.setattr(
        checkers, "hold", lambda *args, **kwargs: None
    )  # no early review in these tests (the rig turns the checkers off for that)

    def submit_with_checkers(*args, **kwargs):
        """The rig's helpers turn ``sub.checkers`` off while a trial is submitted; ``Pulls`` reads it at each use (``add_batch`` asks it for ``pending_capabilities``), so it is put back."""
        rv.sub.checkers = checkers
        return submit_trial(*args, **kwargs)

    monkeypatch.setattr(rv.sub, "submit_trial", submit_with_checkers)
    rv.pulls = Pulls(rv.sub, rv.p.tools, standin=True, client=httpx.Client(transport=httpx.MockTransport(rv.fake)), remote=str(bare))  # fmt: skip
    rv.open = lambda **fields: rv.pulls.open_pull_request(
        rv.student, OpenPullRequest(**{"description": "adds a file", **fields})
    )
    rv.main = lambda: git(rv.project, "rev-parse", "refs/heads/main")

    def opened(name="change.py", **fields):
        """Commit ``name``, get the commit reviewed and open the pull request; return ``(head, result)``."""
        sha = rv.commit(name)
        with pytest.raises(Refusal) as refused:
            rv.open(**fields)
        assert refused.value.code == "review_pending"
        rv.review()
        return sha, rv.open(**fields)

    rv.opened = opened
    return rv


def finding(rig, originator="student1-g1", status="tentative"):
    write_record(rig.p.notebook, Finding(id="F-0001", originator=originator, created_at=NOW, problems=["P-001"], claim="c", category="shared_code_trap", evidence_trial_ids=[], status=status))  # fmt: skip


# ------------------------------------------------------------------------------------ settings


def test_github_settings_are_a_phase_2_key_and_a_real_lab_has_no_merge_token(
    gh, tmp_path
):
    base = {**SUBMISSION_LAB, "github": SETTINGS}
    assert (
        Settings.model_validate(
            {**base, "lab": {**SUBMISSION_LAB["lab"], "phase": 2}}
        ).github.poll_minutes
        == 5
    )
    with pytest.raises(ValueError, match="phase 2"):
        Settings.model_validate(base)  # the lab of SUBMISSION_LAB is at phase 1
    with pytest.raises(ValueError):
        GitHub(**{**SETTINGS, "repo": "not a repo"})
    with pytest.raises(ValueError):
        GitHub(**{**SETTINGS, "token_file": "../outside"})
    with pytest.raises(ValueError, match="test lab only"):
        Pulls(gh.sub, gh.p.tools, standin=False)
    (gh.p.private / "secrets" / "github_token").chmod(0o640)
    with pytest.raises(ValueError, match="mode 600"):
        Pulls(
            gh.sub, gh.p.tools, standin=True
        )  # refused at the start, not at the first call


def test_the_tool_is_offered_to_students_at_phase_2_and_the_code_is_known(gh):
    (tool,) = gh.pulls.tools()
    assert (tool.name, tool.roles, tool.phase) == (
        "open_pull_request",
        frozenset({"student"}),
        2,
    )
    assert "github_unavailable" in CODES


# ------------------------------------------------------------------------------------ R-SHOW's GitHub rule


def test_a_fence_is_one_backtick_longer_than_the_longest_run_and_the_text_is_shown_as_text():
    text = "a ```` b\nU+202E:\u202e done\n[x](http://evil) @someone <b>H-000123</b>\n# heading\x1b[31m"
    block = fenced(text)
    fence = block.split("\n", 1)[0].removesuffix("text")
    assert fence == "`" * 5 and block.endswith("\n" + fence)
    assert (
        "\u202e" not in block and "<U+202E>" in block and "\x1b" not in block
    )  # format characters shown, escapes gone
    assert (
        "H-000123" not in block and "[id]" in block
    )  # no hidden run id reaches GitHub
    assert fenced("plain").startswith("```text\n")  # at least three backticks


def test_the_title_and_body_are_the_labs_and_agent_text_is_only_in_fenced_blocks(gh):
    sha, result = gh.opened(
        description="Fix it ``` ![img](http://x) @owner\n# Not a heading H-000123"
    )
    assert result == {"pull_request": "PR-7"}
    (post,) = [r for r in gh.fake.requests if r["method"] == "POST"]
    assert post["body"]["title"] == "A-001: change from the lab" and post["body"]["head"] == "lab/A-001" and post["body"]["base"] == "main"  # no agent text in the title or the branch  # fmt: skip
    body = post["body"]["body"]
    assert (
        "Review: RV-001 (pass)" in body
        and "1 passed, 0 failed" in body
        and f"Head commit: {sha}" in body
    )
    outside = body.split("Changed files:")[0] + "".join(part for i, part in enumerate(body.split("````")) if i % 2 == 0)  # the text between blocks  # fmt: skip
    assert (
        "http://x" not in outside
        and "@owner" not in outside
        and "Not a heading" not in outside
    )
    assert "change.py" in body and "[id]" in body and "H-000123" not in body


# ------------------------------------------------------------------------------------ the tool


def test_a_pull_request_needs_a_passed_review_and_the_refusal_starts_the_review(gh):
    gh.commit("change.py")
    with pytest.raises(Refusal) as refused:
        gh.open()
    assert refused.value.code == "review_pending" and "RV-001" in refused.value.reason
    assert (
        gh.pending() == ["reviewer-RV-001"] and not gh.fake.pulls
    )  # a review is under way, nothing went to GitHub
    assert gh.assignment("reviewer-RV-001").kind == "pull_request"
    gh.review(
        "fail",
        findings=[
            {
                "severity": "blocker",
                "location": "change.py",
                "description": "wrong",
                "test": "t",
            }
        ],
        tests_added=[],
    )
    with pytest.raises(Refusal) as refused:
        gh.open()
    assert refused.value.code == "review_failed" and not gh.fake.pulls


def test_opening_pushes_the_branch_records_the_pull_request_and_tells_the_professor(gh):
    sha, _ = gh.opened()
    assert (
        git(gh.bare, "rev-parse", "refs/heads/lab/A-001") == sha
    )  # pushed through the credential helper path
    pr = read_state_json(gh.p.private / "state" / "pulls" / "PR-7.json", PullRequest)
    assert (pr.head, pr.review, pr.state, pr.author, pr.bug_fix, pr.conflict) == (
        sha,
        "RV-001",
        "open",
        "student1-g1",
        False,
        False,
    )
    assert (
        git(gh.project, "rev-parse", f"refs/lab/pulls/PR-7-{sha}") == sha
    )  # the head stays reachable in the lab's clone
    (event,) = gh.events("pr.opened")
    assert event["subject"] == "PR-7" and "A-001" in event["summary"]
    assert {r["auth"] for r in gh.fake.requests} == {
        f"Bearer {TOKEN}"
    }  # the ordinary token, never the merge token
    assert all(
        r["headers"]["x-github-api-version"] == "2022-11-28" for r in gh.fake.requests
    )


def test_calling_again_updates_the_pull_request_at_the_new_head_and_needs_its_review(
    gh,
):
    first, _ = gh.opened()
    assert gh.open() == {"pull_request": "PR-7", "status": "unchanged"}
    second = gh.commit("more.py")
    with pytest.raises(Refusal) as refused:
        gh.open()
    assert refused.value.code == "review_pending"
    gh.review()
    assert gh.open(description="now with more") == {"pull_request": "PR-7"}
    assert [
        r["method"] for r in gh.fake.requests if r["method"] in ("POST", "PATCH")
    ] == ["POST", "PATCH"]  # one pull request, updated
    assert git(gh.bare, "rev-parse", "refs/heads/lab/A-001") == second != first
    assert (
        read_state_json(
            gh.p.private / "state" / "pulls" / "PR-7.json", PullRequest
        ).head
        == second
    )


def test_a_pull_request_a_crash_left_on_github_is_taken_up_not_duplicated(gh):
    sha, _ = gh.opened()
    (
        gh.p.private / "state" / "pulls" / "PR-7.json"
    ).unlink()  # the record was never written
    assert gh.open() == {"pull_request": "PR-7"}
    assert (
        len(gh.fake.pulls) == 1
        and read_state_json(
            gh.p.private / "state" / "pulls" / "PR-7.json", PullRequest
        ).head
        == sha
    )


def test_bug_fix_and_finding_go_together_and_the_finding_is_the_callers(gh):
    gh.commit("fix.py")
    for fields in ({"bug_fix": True}, {"finding": "F-0001"}):
        with pytest.raises(Refusal) as refused:
            gh.open(**fields)
        assert refused.value.code == "invalid"
    finding(gh, originator="student2-g1")
    with pytest.raises(Refusal, match="not an unretracted finding of yours"):
        gh.open(bug_fix=True, finding="F-0001")
    finding(gh, status="retracted")
    with pytest.raises(Refusal, match="not an unretracted finding of yours"):
        gh.open(bug_fix=True, finding="F-0001")
    assert not gh.fake.pulls


def test_a_github_failure_refuses_with_a_code_and_records_nothing(gh):
    gh.commit("change.py")
    with pytest.raises(Refusal):
        gh.open()  # unreviewed: starts the review
    gh.review()
    gh.fake.down = True
    with pytest.raises(Refusal) as refused:
        gh.open()
    assert refused.value.code == "github_unavailable" and "502" in refused.value.reason
    assert not list((gh.p.private / "state").glob("pulls/*.json")) and not gh.events(
        "pr.opened"
    )
    gh.fake.down = False
    assert gh.open() == {
        "pull_request": "PR-7"
    }  # the same call works once GitHub is back


# ------------------------------------------------------------------------------------ secrets


def test_the_token_is_only_in_a_header_and_in_one_calls_environment_never_in_an_argument_or_a_file(
    gh, monkeypatch
):
    seen = []
    import autoresearch.pulls as pulls_module

    real = pulls_module.lab_git

    def spy(repo, *args, **kwargs):
        seen.append((args, kwargs.get("env")))
        return real(repo, *args, **kwargs)

    monkeypatch.setattr(pulls_module, "lab_git", spy)
    gh.opened()
    pushes = [
        (a, e) for a, e in seen if "push" in a and "protocol.https.allow=always" in a
    ]
    assert len(pushes) == 1
    args, env = pushes[0]
    assert env == {"LAB_GITHUB_TOKEN": TOKEN} and not any(TOKEN in a for a in args)
    assert "credential.helper=" in args  # every other helper is cleared first
    assert not any(TOKEN in a or MERGE_TOKEN in a for a, _ in seen) and [
        e for _, e in seen if e
    ] == [{"LAB_GITHUB_TOKEN": TOKEN}]
    assert not any(
        "protocol.https.allow" in a
        for a, _ in seen
        if "push" not in a and "fetch" not in a
    )  # the hardened setting stays for every other call
    for folder in (
        gh.p.private / "state",
        gh.p.notebook,
        gh.p.root / "project" / ".git" / "config",
    ):
        for path in [folder] if folder.is_file() else folder.rglob("*"):
            if path.is_file() and ".git/objects" not in str(path):
                assert TOKEN.encode() not in path.read_bytes(), path


def test_the_credential_helper_prints_the_token_of_its_environment(gh, monkeypatch):
    captured = []
    import autoresearch.pulls as pulls_module

    monkeypatch.setattr(
        pulls_module,
        "lab_git",
        lambda repo, *args, **kwargs: captured.append(args) or "",
    )
    gh.pulls.git("push", "x")
    helper = next(a for a in captured[0] if a.startswith("credential.helper=!"))
    answer = subprocess.run(["git", "-c", "credential.helper=", "-c", helper, "credential", "fill"], input="protocol=https\nhost=github.com\n\n", capture_output=True, text=True, env={"PATH": os.environ["PATH"], "LAB_GITHUB_TOKEN": TOKEN, "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}, check=True).stdout  # fmt: skip
    assert "username=owner" in answer and f"password={TOKEN}" in answer


def test_an_error_never_holds_the_token(gh, monkeypatch):
    import autoresearch.pulls as pulls_module

    def leaky(repo, *args, **kwargs):
        raise RuntimeError(
            f"git push failed (rc=128): fatal: unable to access with {kwargs['env']['LAB_GITHUB_TOKEN']}"
        )

    monkeypatch.setattr(pulls_module, "lab_git", leaky)
    with pytest.raises(GitHubError) as raised:
        gh.pulls.git("push", "x")
    assert TOKEN not in str(raised.value) and "***" in str(raised.value)
    (gh.p.private / "secrets" / "github_token").write_text("")
    (gh.p.private / "secrets" / "github_token").chmod(0o600)
    with pytest.raises(GitHubError, match="empty"):
        gh.pulls.call("GET", "/pulls/1")


# ------------------------------------------------------------------------------------ polling


def test_a_merge_is_fetched_back_and_published(gh):
    sha, _ = gh.opened()
    before = gh.main()
    gh.fake.merge(7)
    gh.pulls.step()
    merged = git(
        gh.bare, "rev-parse", "refs/heads/main"
    )  # GitHub's merge commit of the pull request
    assert gh.main() == merged != before  # the lab's main moved to GitHub's
    (moved,) = gh.events(
        "main.moved"
    )  # every agent is told, as after the start's follow of the origin (D-178)
    assert before in moved["summary"] and merged in moved["summary"]
    assert git(gh.p.root / "mirror.git", "rev-parse", "refs/heads/main") == merged
    assert git(gh.p.root / "project-hidden", "rev-parse", "refs/lab/main") == merged
    assert (
        read_state_json(
            gh.p.private / "state" / "pulls" / "PR-7.json", PullRequest
        ).state
        == "merged"
    )
    assert [e["subject"] for e in gh.events("pr.merged")] == ["PR-7"] and not gh.events(
        "capability.rejected"
    )
    assert gh.pulls.pending(sha) == []  # on main, so no longer pending


def test_a_poll_waits_for_poll_minutes(gh):
    gh.opened()
    gh.pulls.step()
    polls = len(
        [
            r
            for r in gh.fake.requests
            if r["method"] == "GET" and r["path"].endswith("/pulls/7")
        ]
    )
    gh.pulls.step()
    assert (
        len([r for r in gh.fake.requests if r["path"].endswith("/pulls/7")])
        == polls
        == 1
    )


def test_a_close_without_a_merge_rejects_the_capability_and_tags_the_trials(gh):
    sha, _ = gh.opened()
    on_it = gh.scored(sha, state="scored")
    gh.sub.move([on_it], "reviewed", review="RV-001")
    gh.sub.move([on_it], "counted", review="RV-001")
    elsewhere = gh.scored(
        gh.base, state="scored"
    )  # a trial at a commit that does not hold the head
    gh.fake.close_on_github(7)
    gh.pulls.step()
    (decision,) = [
        d
        for d in read_decisions(gh.sub.decisions.path)
        if d.kind == "capability_rejected"
    ]
    assert (decision.by, decision.target) == ("owner", "PR-7")
    assert gh.sub.state(on_it) == "reviewed" and gh.sub.state(elsewhere) in (
        "scored",
        "reviewed",
        "counted",
    )  # a counted one moved back
    gh.checkers.count()
    assert gh.sub.state(on_it) == "reviewed"  # and cannot count again
    (news,) = gh.events("capability.rejected")
    assert news["data"]["agent"] == "student1-g1" and news["subject"] == "PR-7"
    assert [e["subject"] for e in gh.events("pr.closed")] == ["PR-7"]
    assert gh.pulls.blocked([sha, gh.base]) == {sha}


def test_a_trial_scored_after_the_close_cannot_count_either(gh):
    sha, _ = gh.opened()
    gh.fake.close_on_github(7)
    gh.pulls.step()
    late = gh.scored(sha)
    gh.checkers.count()
    assert gh.sub.state(late) == "scored"  # covered by a passed review, yet tagged


def test_four_failed_polls_in_a_row_tell_the_owner_once_and_the_lab_goes_on(gh):
    gh.opened()
    gh.fake.down = True
    for _ in range(6):
        gh.pulls.next_poll = EPOCH
        gh.pulls.step()
    assert len(gh.events("github.failed")) == 1
    gh.fake.down = False
    gh.pulls.next_poll = EPOCH
    gh.pulls.step()
    assert gh.pulls.failures == 0


# ------------------------------------------------------------------------------------ pending branch


def test_the_pending_branch_is_main_plus_each_open_covered_pull_request(gh):
    sha, _ = gh.opened()
    gh.pulls.step()
    mirror = gh.p.root / "mirror.git"
    pending = git(mirror, "rev-parse", "refs/heads/pending")
    assert (
        git(mirror, "rev-parse", f"{pending}^2") == sha
        and git(mirror, "rev-parse", f"{pending}^1") == gh.main()
    )  # main and the head
    assert gh.pulls.included == {"PR-7"}
    run = gh.scored(sha, state="pending")
    assert gh.sub.runs[run].pending_capabilities == [
        "PR-7"
    ]  # a run at a commit that holds the head names it
    other = gh.scored(gh.base, state="pending")
    assert gh.sub.runs[other].pending_capabilities == []


def test_a_pull_request_that_enters_the_pending_branch_asks_the_postdoc_about_a_problem_waiting_on_its_problem_once(
    gh,
):
    from autoresearch.durable import read_jsonl
    from autoresearch.records import Problem, WaitsOn, write_record

    write_record(gh.p.notebook, Problem(id="P-002", originator="postdoc", created_at=NOW, question="q", success_test="s", baseline="b", site="test", waits_on=[WaitsOn(problem="P-001", issue="x")]))  # fmt: skip

    def reviews():
        return [
            e for e in read_jsonl(gh.p.events.path) if e["event"] == "waiting.review"
        ]

    gh.opened()
    gh.pulls.step()
    [asked] = reviews()
    assert (asked["subject"], asked["data"]["agent"], asked["data"]["on"]) == ("P-002", "postdoc", "P-001") and "PR-7" in asked["summary"]  # fmt: skip
    gh.pulls.dirty = True
    gh.pulls.step()
    assert len(reviews()) == 1  # the pull request was on the branch already
    gh.pulls.included = (
        set()
    )  # a restart: the memory starts empty, the journal remembers
    gh.pulls.dirty = True
    gh.pulls.step()
    assert gh.pulls.included == {"PR-7"} and len(reviews()) == 1


def test_a_conflict_goes_back_to_the_author_and_stays_out_until_updated(gh):
    sha, _ = gh.opened(name="shared.py")
    git(gh.project, "checkout", "-q", "main")
    (gh.project / "shared.py").write_text("main wrote this\n")
    git(gh.project, "add", "-A"), git(gh.project, "commit", "-qm", "main moves")
    git(gh.project, "checkout", "-q", "work")
    gh.pulls.dirty = True
    gh.pulls.step()
    (event,) = gh.events("pr.conflict")
    assert event["subject"] == "PR-7" and event["data"]["agent"] == "student1-g1"
    assert read_state_json(
        gh.p.private / "state" / "pulls" / "PR-7.json", PullRequest
    ).conflict
    assert gh.pulls.included == set()
    gh.pulls.dirty = True
    gh.pulls.step()
    assert len(gh.events("pr.conflict")) == 1  # told once; it stays out
    assert gh.pulls.pending(sha) == [
        "PR-7"
    ]  # still an open pull request: a run at the head still names it


def test_the_merges_are_reproducible_and_make_no_working_tree(gh):
    gh.opened()
    one = merge_commit(
        gh.project,
        gh.main(),
        gh.sub.checkers.tip(gh.sub.find(Approach, "A-001")[0]),
        "m",
    )
    two = merge_commit(
        gh.project,
        gh.main(),
        gh.sub.checkers.tip(gh.sub.find(Approach, "A-001")[0]),
        "m",
    )
    assert one == two and FIXED["GIT_AUTHOR_DATE"] == "@0 +0000"
    assert git(gh.project, "branch", "--show-current") == "work"  # no checkout happened


# ------------------------------------------------------------------------------------ a shared bug fix


def settled(gh):
    """Let the opening runs be as the rig leaves them: ``P-001`` has its baseline commit; return the problem."""
    return gh.sub.find(Problem, "P-001")[0]


def test_a_bug_fix_reaches_the_reference_and_is_rerun_at_the_problem_pool(gh):
    finding(gh)
    gh.commit("fix.py", "fixed\n")
    with pytest.raises(Refusal):
        gh.open(bug_fix=True, finding="F-0001")
    gh.review()
    assert gh.open(bug_fix=True, finding="F-0001") == {"pull_request": "PR-7"}
    head = gh.sub.checkers.tip(gh.sub.find(Approach, "A-001")[0])
    assert (
        gh.fake.pulls[7]["title"] == "A-001: shared bug fix"
        and "F-0001" in gh.fake.pulls[7]["body"]
    )
    problem = settled(gh)
    before = gh.p.tools.reference(problem).commit
    assert before == gh.base
    gh.pulls.step()
    (change,) = [
        d for d in read_decisions(gh.sub.decisions.path) if d.kind == "reference_change"
    ]
    merge = change.value["commit"]
    assert (
        change.target == "P-001"
        and change.value["source"] == "PR-7"
        and change.by == "lab_manager"
    )
    assert (
        git(gh.project, "rev-parse", f"{merge}^1") == before
        and git(gh.project, "rev-parse", f"{merge}^2") == head
    )
    assert (
        gh.p.tools.reference(problem).commit == merge
    )  # the reference now has the fix
    runs = [r for r in gh.sub.runs.values() if r.kind == "baseline"]
    assert (
        len(runs) == gh.sub.lab.acceptance.seeds
        and {r.commit for r in runs} == {merge}
        and {r.problem for r in runs} == {"P-001"}
    )
    assert all(
        r.student is None and r.approach is None for r in runs
    )  # charged to the pool, no student's allocation
    gh.pulls.step()
    assert len([r for r in gh.sub.runs.values() if r.kind == "baseline"]) == len(
        runs
    )  # once
    assert (
        git(gh.p.root / "mirror.git", "rev-parse", "refs/heads/lab/reference/P-001")
        == merge
    )


def test_a_rejected_bug_fix_drops_out_and_the_old_reference_returns(gh):
    finding(gh)
    gh.commit("fix.py", "fixed\n")
    with pytest.raises(Refusal):
        gh.open(bug_fix=True, finding="F-0001")
    gh.review()
    gh.open(bug_fix=True, finding="F-0001")
    gh.pulls.step()
    problem = settled(gh)
    assert gh.p.tools.reference(problem).commit != gh.base
    gh.fake.close_on_github(7)
    gh.pulls.next_poll = EPOCH
    gh.pulls.step()
    assert gh.p.tools.reference(problem).commit == gh.base


def test_a_bug_fix_that_conflicts_with_a_reference_tells_the_postdoc_and_skips_the_problem(
    gh,
):
    finding(gh)
    gh.commit(
        "feature.py", "my version\n"
    )  # the reference (the rig's baseline) has no such file, but the baseline commit does not conflict:
    problem = settled(gh)
    git(gh.project, "checkout", "-q", "main")
    (gh.project / "feature.py").write_text("the reference's version\n")
    (
        git(gh.project, "add", "-A"),
        git(gh.project, "commit", "-qm", "reference edits feature"),
    )
    reference = git(gh.project, "rev-parse", "HEAD")
    git(gh.project, "checkout", "-q", "work")
    write_record(
        gh.p.notebook, problem.model_copy(update={"baseline_commit": reference}), ""
    )
    with pytest.raises(Refusal):
        gh.open(bug_fix=True, finding="F-0001")
    gh.review()
    gh.open(bug_fix=True, finding="F-0001")
    gh.pulls.included = {"PR-7"}
    gh.pulls.reference_runs()
    gh.pulls.reference_runs()
    told = [e for e in gh.events("pr.conflict") if e["data"]["agent"] == "postdoc"]
    assert len(told) == 1 and "P-001" in told[0]["summary"]
    assert not [
        d for d in read_decisions(gh.sub.decisions.path) if d.kind == "reference_change"
    ]


# ------------------------------------------------------------------------------------ a rejection cannot be walked round; coverage is checked at each use


def rejected_pull_request(gh, name="change.py"):
    """Open ``PR-7`` and have the owner close it; return its head."""
    sha, _ = gh.opened(name)
    gh.fake.close_on_github(7)
    gh.pulls.step()
    return sha


def test_a_head_that_holds_a_rejected_head_is_refused_before_anything_is_pushed(gh):
    sha = rejected_pull_request(gh)
    gh.commit("more.py")  # the same branch, one commit on: it holds the rejected head
    sent = len(gh.fake.requests)
    with pytest.raises(Refusal) as refused:
        gh.open()
    assert refused.value.code == "invalid" and "rejected" in refused.value.reason
    assert len(gh.fake.requests) == sent  # not even a call to GitHub
    assert git(gh.bare, "rev-parse", "refs/heads/lab/A-001") == sha  # and no push


def test_a_pull_request_that_holds_a_rejected_head_stays_out_of_the_pending_branch_and_the_references(
    gh, monkeypatch
):
    finding(gh)
    sha = rejected_pull_request(gh)
    descendant = gh.commit("more.py")
    monkeypatch.setattr(
        gh.checkers, "review_of", lambda *a, **k: (descendant, "RV-001", "covered")
    )  # a passed review covers it: only the rejected head can keep it out
    pr = PullRequest(id="PR-9", created_at=NOW, approach="A-001", problem="P-001", author="student1-g1", head=descendant, heads=[descendant], review="RV-001", bug_fix=True, finding="F-0001")  # fmt: skip
    gh.pulls.save(pr)
    gh.pulls.step()
    assert not gh.pulls.usable(pr) and gh.pulls.blocked([descendant]) == {descendant}
    assert gh.pulls.included == set()
    pending = git(gh.p.root / "mirror.git", "rev-parse", "refs/heads/pending")
    assert (
        pending == gh.main() and sha != descendant
    )  # the pending branch is main alone
    gh.pulls.included = {
        "PR-9"
    }  # even if it were on it, the references take no bug fix of it
    gh.pulls.reference_runs()
    assert not [d for d in read_decisions(gh.sub.decisions.path) if d.kind == "reference_change"]  # fmt: skip


def test_a_rejection_covers_every_head_the_pull_request_has_had_and_the_runs_that_name_it(
    gh,
):
    first, _ = gh.opened()
    second = gh.commit("more.py")
    with pytest.raises(Refusal):
        gh.open()
    gh.review()
    gh.open()
    record = read_state_json(gh.p.private / "state" / "pulls" / "PR-7.json", PullRequest)  # fmt: skip
    assert record.heads == [first, second] and record.head == second
    gh.fake.close_on_github(7)
    gh.pulls.step()
    other = side_branch(
        gh, gh.base
    )  # a commit that holds neither head and is not on main
    git(gh.project, "checkout", "-q", "work")
    assert gh.pulls.blocked([first, second, other, gh.base]) == {first, second}
    named = gh.scored(other, state="pending")
    gh.sub.runs[named] = gh.sub.runs[named].model_copy(update={"pending_capabilities": ["PR-7"]})  # fmt: skip
    assert gh.pulls.blocked([other, gh.base]) == {
        other
    }  # the run names the rejected pull request


def stale(gh, **fields):
    """Open ``PR-7`` at a covered head, and queue a failing review that was requested before that head passed; return the head.

    ``RV-001`` covers the head ``s1`` and is written first. ``RV-002`` (of ``s1`` and the commit above it) was requested while ``s1`` was uncovered and is
    written last, so its failure wins (D-135): ``s1`` is covered when the pull request opens and not any more once ``RV-002`` is written.
    """
    s1 = gh.commit("change.py")
    with pytest.raises(Refusal):
        gh.open(**fields)  # RV-001 starts
    above = gh.commit("above.py")
    gh.nominate(above)  # RV-002 starts, over s1 and above
    git(gh.project, "push", "-qf", gh.p.root / "mirror.git", f"{s1}:refs/heads/idea/1")
    gh.review("pass", "reviewer-RV-001")
    gh.open(**fields)
    return s1


def test_a_head_whose_review_fails_later_drops_out_of_the_pending_branch(gh):
    s1 = stale(gh)
    gh.pulls.step()
    assert gh.pulls.included == {"PR-7"}
    assert git(gh.p.root / "mirror.git", "rev-parse", "refs/heads/pending^2") == s1
    gh.review("fail")  # written last: s1 fails under every approach
    assert (
        gh.pulls.dirty is False
    )  # nothing is marked: the step finds that the covered set changed
    gh.pulls.step()
    assert gh.pulls.included == set()
    assert git(gh.p.root / "mirror.git", "rev-parse", "refs/heads/pending") == gh.main()  # fmt: skip


def test_a_bug_fix_whose_review_failed_before_the_step_does_not_enter_the_reference(gh):
    finding(gh)
    stale(gh, bug_fix=True, finding="F-0001")
    gh.review("fail")
    gh.pulls.included = {"PR-7"}  # as if the pending branch still held it
    gh.pulls.reference_runs()
    assert not [d for d in read_decisions(gh.sub.decisions.path) if d.kind == "reference_change"]  # fmt: skip
    assert gh.p.tools.reference(settled(gh)).commit == gh.base


def test_a_commit_that_touches_the_workflow_folder_is_never_pushed_even_if_a_later_one_removes_it(
    gh,
):
    (gh.project / ".github" / "workflows").mkdir(parents=True)
    workflow = gh.project / ".github" / "workflows" / "ci.yml"
    gh.commit(
        ".github/workflows/ci.yml", "on: push\n"
    )  # GitHub would run this, with the repository's secrets
    workflow.unlink()
    gh.commit("fine.py")  # the head's tree is clean: only the commit before it shows it
    assert not git(gh.project, "diff", "--name-only", f"{gh.main()}...HEAD").count(".github")  # fmt: skip
    with pytest.raises(Refusal) as refused:
        gh.open()
    assert refused.value.code == "invalid" and ".github" in refused.value.reason
    assert gh.fake.requests == [] and gh.fake.pulls == {}  # no call and no push
    assert not list((gh.p.private / "state").glob("pulls/PR-*.json"))


def test_a_second_fix_stacked_on_a_rejected_one_is_dropped_and_made_again_on_the_clean_reference(
    gh,
):
    finding(gh)
    gh.commit("fix.py", "fixed\n")
    with pytest.raises(Refusal):
        gh.open(bug_fix=True, finding="F-0001")
    gh.review()
    gh.open(bug_fix=True, finding="F-0001")  # PR-7, the first fix
    gh.pulls.step()
    problem = settled(gh)
    first = gh.p.tools.reference(problem).commit
    other = side_branch(
        gh, gh.base
    )  # the second fix, from the baseline commit, with a file of its own
    git(gh.project, "checkout", "-q", "work")
    second_approach(gh, other)()
    gh.review()
    gh.open(bug_fix=True, finding="F-0001")  # PR-8, the newest agreed approach's
    gh.pulls.step()
    stacked = gh.p.tools.reference(problem).commit
    assert (
        git(gh.project, "rev-parse", f"{stacked}^1") == first
    )  # the second fix is merged onto the first
    gh.fake.close_on_github(7)
    gh.pulls.next_poll = EPOCH
    gh.pulls.step()
    clean = gh.p.tools.reference(problem).commit
    assert gh.pulls.blocked([first, stacked, clean]) == {first, stacked}
    assert (
        git(gh.project, "rev-parse", f"{clean}^1") == gh.base
    )  # the fix of PR-8 on the clean reference
    assert git(gh.project, "rev-parse", f"{clean}^2") == other


def test_the_decision_comes_first_and_a_crash_before_the_record_is_saved_is_repaired(gh, monkeypatch):  # fmt: skip
    sha, _ = gh.opened()
    gh.fake.close_on_github(7)
    save = gh.pulls.save

    def crash(pr, **fields):
        if fields.get("state") == "closed":
            raise OSError("disk")
        return save(pr, **fields)

    monkeypatch.setattr(gh.pulls, "save", crash)
    gh.pulls.step()  # the failure of this one pull request is counted, not raised (D-143 (33))
    assert gh.pulls.failures == 1

    def decisions():
        return [d for d in read_decisions(gh.sub.decisions.path) if d.kind == "capability_rejected"]  # fmt: skip

    assert len(decisions()) == 1 and gh.pulls.blocked([sha]) == {
        sha
    }  # the tag holds already
    monkeypatch.setattr(gh.pulls, "save", save)
    gh.pulls.next_poll = EPOCH
    gh.pulls.step()  # the poll sees the close again: the record is saved, the decision is not written twice
    assert len(decisions()) == 1 and [p.state for p in gh.pulls.records()] == ["closed"]  # fmt: skip
    assert len(gh.events("pr.closed")) == 1


def test_a_closed_record_without_a_decision_gets_one_at_the_next_step(gh):
    sha, _ = gh.opened()
    pr = gh.pulls.records()[0]
    gh.pulls.save(
        pr.model_copy(update={"state": "closed"})
    )  # closed, and nothing else was written
    assert gh.pulls.blocked([sha]) == set()
    gh.pulls.step()
    (decision,) = [d for d in read_decisions(gh.sub.decisions.path) if d.kind == "capability_rejected"]  # fmt: skip
    assert decision.target == "PR-7" and gh.pulls.blocked([sha]) == {sha}
    gh.pulls.step()
    assert len([d for d in read_decisions(gh.sub.decisions.path) if d.kind == "capability_rejected"]) == 1  # fmt: skip


def test_an_update_keeps_the_state_of_the_record_it_updates(gh):
    gh.opened()
    (pr,) = gh.pulls.records()
    gh.pulls.save(
        pr.model_copy(update={"state": "closed"})
    )  # closed here, still open on GitHub
    gh.commit("more.py")
    with pytest.raises(Refusal):
        gh.open()
    gh.review()
    gh.open()
    (pr,) = gh.pulls.records()
    assert pr.state == "closed" and len(pr.heads) == 2  # never reopened by an update


def test_the_poll_takes_up_a_pull_request_of_a_lab_branch_with_its_bug_fix_and_leaves_other_ones(
    gh,
):
    finding(gh)
    gh.commit("fix.py", "fixed\n")
    with pytest.raises(Refusal):
        gh.open(bug_fix=True, finding="F-0001")
    gh.review()
    gh.open(bug_fix=True, finding="F-0001")
    (record,) = gh.pulls.records()
    (gh.p.private / "state" / "pulls" / "PR-7.json").unlink()  # a crash lost it
    fork = {**gh.fake.pulls[7], "number": 8, "head": {"ref": "lab/A-001", "sha": record.head, "repo": {"full_name": "someone/else"}}}  # fmt: skip
    other = {**gh.fake.pulls[7], "number": 9, "head": {"ref": "feature", "sha": record.head, "repo": {"full_name": "owner/test-lab"}}}  # fmt: skip
    gh.fake.pulls[8], gh.fake.pulls[9] = fork, other
    gh.pulls.next_poll = EPOCH
    gh.pulls.step()
    (adopted,) = (
        gh.pulls.records()
    )  # not PR-8 (a fork's branch of the same name) and not PR-9 (not a lab branch)
    assert (adopted.id, adopted.heads, adopted.bug_fix, adopted.finding, adopted.author, adopted.review) == ("PR-7", record.heads, True, "F-0001", "student1-g1", record.review)  # fmt: skip


def test_a_number_that_is_not_a_positive_integer_is_github_unavailable_and_records_nothing(
    gh,
):
    gh.commit("change.py")
    with pytest.raises(Refusal):
        gh.open()
    gh.review()
    gh.fake.next = 0  # GitHub would never answer this
    with pytest.raises(Refusal) as refused:
        gh.open()
    assert (
        refused.value.code == "github_unavailable" and "pushed" in refused.value.reason
    )
    assert not gh.pulls.records()


def test_the_decision_log_is_read_again_only_when_it_changed_and_the_memory_of_git_is_bounded(gh, monkeypatch):  # fmt: skip
    import autoresearch.pulls as module

    gh.opened()
    reads = []
    real = module.read_decisions
    monkeypatch.setattr(module, "read_decisions", lambda path: reads.append(path) or real(path))  # fmt: skip
    gh.pulls.rejections(), gh.pulls.rejections()
    assert len(reads) <= 1
    gh.pulls.reject(gh.pulls.records()[0], "owner")
    assert gh.pulls.rejections() == {"PR-7"}  # a new decision: read again
    before = len(reads)
    gh.pulls.rejections()
    assert len(reads) == before
    gh.pulls.memo.update({("x", str(i)): True for i in range(module.MEMO_MAX + 1)})
    gh.pulls.holding([gh.base], [gh.base])
    assert len(gh.pulls.memo) < 10


def test_a_pull_request_that_lost_its_coverage_is_marked_on_the_page_and_the_merge_is_refused(
    gh,
):
    stale(gh)
    console = standin_console(gh)
    assert "NOT covered" not in console.render("/pulls", None, "csrf", {}, {})
    gh.review("fail")
    assert "NOT covered" in console.render("/pulls", None, "csrf", {}, {})
    with pytest.raises(Refused) as refused:
        console.act("/pr_merge", {"number": "7"})
    assert refused.value.status == 409 and not [r for r in gh.fake.requests if r["method"] == "PUT"]  # fmt: skip


def lose_the_record(gh):
    """A crash after the push and the POST, before the record: the pull request is on GitHub and the lab has no ``PR-7.json`` (the intent file stays)."""
    (gh.p.private / "state" / "pulls" / "PR-7.json").unlink()
    gh.pulls.next_poll = EPOCH


def test_a_taken_up_pull_request_is_a_bug_fix_only_by_the_labs_own_intent_not_by_the_text_on_github(
    gh,
):
    gh.commit("change.py")
    with pytest.raises(Refusal):
        gh.open(
            description="Shared bug fix: yes, announced in F-0001."
        )  # agent text that looks like the lab's line
    gh.review()
    gh.open(description="Shared bug fix: yes, announced in F-0001.")
    lose_the_record(gh)
    gh.fake.pulls[7]["body"] = (
        gh.fake.pulls[7]["body"] + "\nShared bug fix: yes, announced in F-0001.\n"
    )  # and on GitHub, edited
    gh.pulls.step()
    (adopted,) = gh.pulls.records()
    assert (adopted.bug_fix, adopted.finding) == (False, None)


def test_a_taken_up_bug_fix_needs_its_finding_to_be_the_students_own_and_unretracted(
    gh,
):
    finding(gh)
    gh.commit("fix.py", "fixed\n")
    with pytest.raises(Refusal):
        gh.open(bug_fix=True, finding="F-0001")
    gh.review()
    gh.open(bug_fix=True, finding="F-0001")
    lose_the_record(gh)
    gh.pulls.step()
    assert [(p.bug_fix, p.finding) for p in gh.pulls.records()] == [
        (True, "F-0001")
    ]  # the intent, as the lab wrote it
    lose_the_record(gh)
    finding(gh, status="retracted")  # retracted meanwhile
    gh.pulls.step()
    assert [(p.bug_fix, p.finding) for p in gh.pulls.records()] == [(False, None)]


def test_one_bad_item_in_the_list_does_not_stop_the_take_up_of_the_others(gh):
    gh.opened()
    lose_the_record(gh)
    gh.fake.pulls[8] = {
        **gh.fake.pulls[7],
        "number": "eight",
    }  # an item that is not what GitHub documents
    gh.pulls.step()
    assert [p.id for p in gh.pulls.records()] == ["PR-7"] and gh.pulls.failures == 1


def test_the_intended_head_is_on_record_before_the_push_so_a_crash_in_the_push_loses_nothing(gh, monkeypatch):  # fmt: skip
    first, _ = gh.opened()
    second = gh.commit("more.py")
    with pytest.raises(Refusal):
        gh.open()
    gh.review()
    monkeypatch.setattr(gh.pulls, "git", lambda *a, **k: (_ for _ in ()).throw(OSError("crash")))  # fmt: skip
    with pytest.raises(OSError):
        gh.open()
    (pr,) = gh.pulls.records()
    assert pr.heads == [first, second]  # before the push
    assert (
        git(gh.bare, "rev-parse", "refs/heads/lab/A-001") == first
    )  # which never happened
    monkeypatch.undo()
    gh.fake.close_on_github(7)
    gh.pulls.next_poll = EPOCH
    gh.pulls.step()
    assert gh.pulls.blocked([second]) == {second}


def test_a_new_pull_request_has_its_intent_on_disk_before_the_push(gh, monkeypatch):
    gh.commit("change.py")
    with pytest.raises(Refusal):
        gh.open()
    gh.review()
    monkeypatch.setattr(gh.pulls, "git", lambda *a, **k: (_ for _ in ()).throw(OSError("crash")))  # fmt: skip
    with pytest.raises(OSError):
        gh.open()
    intent = read_state_json(gh.p.private / "state" / "pulls" / "intent-A-001.json", PullIntent)  # fmt: skip
    assert intent.head == gh.sub.checkers.tip(gh.sub.find(Approach, "A-001")[0]) and intent.finding is None  # fmt: skip


def test_a_head_the_record_lacks_is_added_by_the_poll_before_a_rejection(gh):
    first, _ = gh.opened()
    other = git(gh.project, "commit-tree", f"{first}^{{tree}}", "-p", first, "-m", "pushed, never written down")  # fmt: skip
    git(gh.bare, "fetch", "-q", gh.project, other)  # GitHub holds it too
    git(gh.project, "update-ref", "refs/lab/keep", other)
    git(gh.bare, "update-ref", "refs/heads/lab/A-001", other)
    gh.fake.pulls[7]["head"]["sha"] = other  # what GitHub shows
    gh.fake.close_on_github(7)
    gh.pulls.next_poll = EPOCH
    gh.pulls.step()
    (pr,) = gh.pulls.records()
    assert pr.heads == [first, other] and gh.pulls.blocked([other]) == {other}


def test_a_rejected_tree_buried_under_later_commits_is_still_blocked_but_a_tree_main_has_is_not(
    gh,
):
    rejected = rejected_pull_request(gh)
    again = git(gh.project, "commit-tree", f"{rejected}^{{tree}}", "-p", f"{rejected}^", "-m", "again")  # fmt: skip
    git(gh.project, "update-ref", "refs/lab/again", again)
    git(gh.project, "checkout", "-q", "--detach", again)
    buried = gh.commit("on_top.py")  # the rejected tree is below, not at the tip
    assert gh.pulls.blocked([again, buried]) == {again, buried}
    git(
        gh.project, "update-ref", "refs/heads/main", again
    )  # main now has that tree (the owner took the same content)
    empty = git(
        gh.project, "commit-tree", f"{again}^{{tree}}", "-p", again, "-m", "empty"
    )
    assert gh.pulls.blocked([empty]) == set()


def test_a_close_that_failed_without_an_answer_keeps_its_actor_and_one_that_was_refused_clears_it(gh, monkeypatch):  # fmt: skip
    gh.opened()
    real = FakeGitHub.__call__
    status = {"code": 502}
    monkeypatch.setattr(FakeGitHub, "__call__", lambda self, r: httpx.Response(status["code"], json={"message": "no"}) if r.method == "PATCH" else real(self, r))  # fmt: skip
    with pytest.raises(Refusal):
        gh.pulls.close(7, "stand_in")
    assert (
        gh.pulls.records()[0].closed_by == "stand_in"
    )  # GitHub may have closed it: the poll will say, with this actor
    status["code"] = 422
    with pytest.raises(Refusal):
        gh.pulls.close(7, "stand_in")
    assert gh.pulls.records()[0].closed_by is None  # refused for certain


# ------------------------------------------------------------------------------------ the stand-in's buttons


def test_the_merge_button_uses_the_merge_token_and_the_next_poll_sees_the_result(gh):
    sha, _ = gh.opened()
    gh.pulls.merge(7)
    (put,) = [r for r in gh.fake.requests if r["method"] == "PUT"]
    assert put["auth"] == f"Bearer {MERGE_TOKEN}" and put["body"] == {
        "sha": sha,
        "merge_method": "merge",
    }
    gh.pulls.step()
    assert gh.main() == git(gh.bare, "rev-parse", "refs/heads/main") and [
        e["subject"] for e in gh.events("pr.merged")
    ] == ["PR-7"]
    with pytest.raises(Refusal, match="not an open pull request"):
        gh.pulls.merge(7)


def test_a_lab_without_a_merge_token_has_no_merge(gh):
    gh.opened()
    gh.sub.lab = gh.sub.lab.model_copy(update={"github": GitHub(**{**SETTINGS, "merge_token_file": None})})  # fmt: skip
    with pytest.raises(Refusal) as refused:
        gh.pulls.merge(7)
    assert refused.value.code == "not_offered" and not [
        r for r in gh.fake.requests if r["method"] == "PUT"
    ]


def test_the_close_button_closes_with_the_ordinary_token_and_writes_the_decision_by_the_stand_in(
    gh,
):
    sha, _ = gh.opened()
    gh.pulls.close(7, "stand_in")
    (patch,) = [r for r in gh.fake.requests if r["method"] == "PATCH"]
    assert patch["auth"] == f"Bearer {TOKEN}" and patch["body"] == {"state": "closed"}
    (decision,) = [
        d
        for d in read_decisions(gh.sub.decisions.path)
        if d.kind == "capability_rejected"
    ]
    assert (decision.by, decision.target) == ("stand_in", "PR-7")
    gh.pulls.next_poll = EPOCH
    gh.pulls.step()
    assert (
        len(
            [
                d
                for d in read_decisions(gh.sub.decisions.path)
                if d.kind == "capability_rejected"
            ]
        )
        == 1
    )  # the poll does not write it again
    assert gh.pulls.blocked([sha]) == {sha}


def test_a_refused_merge_is_a_refusal_with_githubs_reason(gh):
    gh.opened()
    gh.fake.pulls[7]["head"]["sha"] = (
        "0" * 40
    )  # the branch moved on GitHub's side: the fake refuses a merge at a stale sha
    with pytest.raises(Refusal) as refused:
        gh.pulls.merge(7)
    assert refused.value.code == "github_unavailable" and "409" in refused.value.reason


# ------------------------------------------------------------------------------------ the console


def standin_console(gh):
    """The stand-in's ``Console`` over this lab; only what the pull-request page and buttons read is real."""
    return Console(
        "stand_in",
        type("F", (), {"sub": gh.sub, "trials": gh.p.tools})(),
        None,
        None,
        gh.p.private,
        b"k" * 32,
    )


def test_the_standins_console_has_the_pull_request_buttons_and_the_professors_has_none(
    gh,
):
    gh.opened()
    console = standin_console(gh)
    page = console.render("/pulls", None, "csrf", {}, {})
    assert (
        "PR-7" in page
        and 'action="/pr_merge"' in page
        and 'action="/pr_close"' in page
        and "RV-001" in page
    )
    assert (
        console.act("/pr_merge", {"number": "7", "button": "merge"})
        == "PR-7: merge sent to GitHub"
    )
    assert gh.fake.pulls[7]["merged"]
    professor = Console(
        "professor",
        type("F", (), {"sub": gh.sub, "trials": gh.p.tools})(),
        None,
        None,
        gh.p.private,
        b"k" * 32,
    )
    assert not professor.offers("/pulls") and console.offers("/pulls")
    with pytest.raises(Refused) as refused:
        professor.act("/pr_merge", {"number": "7"})
    assert refused.value.status == 404
    with pytest.raises(Refused) as refused:
        console.act("/pr_close", {"number": "7x"})
    assert refused.value.status == 400
    gh.pulls.step()
    assert (
        "PR-7" not in console.render("/pulls", None, "csrf", {}, {}).split("<table>")[1]
    )  # merged: no longer open


def test_a_console_close_is_recorded_as_the_standins_rejection(gh):
    gh.opened()
    console = standin_console(gh)
    console.act("/pr_close", {"number": "7", "button": "close"})
    assert [
        d.by
        for d in read_decisions(gh.sub.decisions.path)
        if d.kind == "capability_rejected"
    ] == ["stand_in"]
    assert all(
        e["event"] != "capability.rejected" or e["data"]["agent"]
        for e in read_jsonl(gh.p.events.path)
    )


# ------------------------------------------------------------------------------------ reports


def test_a_report_names_the_pull_requests_its_trials_ran_on(gh):
    sha, _ = gh.opened()
    trial = gh.scored(sha)
    assert gh.sub.runs[trial].pending_capabilities == ["PR-7"]
    from autoresearch.flow_tools import SubmitReport

    result = gh.p.flow.submit_report(gh.student, SubmitReport(problem="P-001", approach="A-001", stage="screen", proposed_verdict="good", claim="c", summary="s", trial_ids=[trial], body="b"))  # fmt: skip
    report = gh.p.flow.sub.find(
        __import__("autoresearch.records", fromlist=["Report"]).Report, result["report"]
    )[0]
    assert report.pending_capabilities == ["PR-7"]


def owner_commit(gh, tmp_path, name="hotfix.py", parent="main"):
    """The owner's own commit on GitHub's ``main``, made in a clone of GitHub's repository and pushed (no pull request); return it."""
    clone = tmp_path / "owner"
    if not clone.exists():
        git(tmp_path, "clone", "-q", gh.bare, clone)
    git(clone, "fetch", "-q", "origin", "main"), git(clone, "checkout", "-q", "-B", "main", "FETCH_HEAD" if parent == "main" else parent)  # fmt: skip
    (clone / name).write_text(f"{name}\n")
    git(clone, "add", "-A"), git(clone, "commit", "-qm", f"owner: {name}")
    git(clone, "push", "-qf", "origin", "HEAD:refs/heads/main")
    return git(clone, "rev-parse", "HEAD")


def test_the_owners_own_commit_on_githubs_main_reaches_the_lab_at_the_next_poll_once(gh, tmp_path):  # fmt: skip
    """The owner lands a commit on GitHub's ``main`` with no pull request of the lab (phase3.md, AL): the next poll adopts and publishes it, tells every agent once
    (``main.moved``) and rebuilds the pending branch on it; a later poll changes nothing (D-250)."""
    gh.opened()
    gh.pulls.step()
    before, pending = (
        gh.main(),
        git(gh.p.root / "mirror.git", "rev-parse", "refs/heads/pending"),
    )
    new = owner_commit(gh, tmp_path)
    for _ in range(2):
        gh.pulls.next_poll = EPOCH
        gh.pulls.step()
    assert gh.main() == new != before
    assert git(gh.p.root / "mirror.git", "rev-parse", "refs/heads/main") == new
    assert git(gh.p.root / "project-hidden", "rev-parse", "refs/lab/main") == new
    (moved,) = gh.events("main.moved")
    assert before in moved["summary"] and new in moved["summary"]
    rebuilt = git(gh.p.root / "mirror.git", "rev-parse", "refs/heads/pending")
    assert rebuilt != pending and git(gh.p.root / "mirror.git", "merge-base", "--is-ancestor", new, rebuilt) == ""  # fmt: skip
    assert gh.pulls.records()[0].state == "open" and not gh.events("github.failed")


def test_a_github_main_that_drops_the_labs_main_is_not_adopted_and_is_told_once_as_no_github_failure(gh, tmp_path):  # fmt: skip
    """GitHub's ``main`` rewritten so that it no longer holds the lab's (a force push): the lab keeps its ``main`` and tells the owner once
    (``main.diverged``, as ``follow_main`` does), and many such polls are no failure of GitHub (D-250)."""
    first = owner_commit(gh, tmp_path)
    gh.pulls.step()
    assert gh.main() == first
    other = owner_commit(
        gh, tmp_path, "other.py", parent="HEAD~1"
    )  # a sibling of ``first``: GitHub's main lacks it now
    for _ in range(FAILURES_BEFORE_PING + 2):
        gh.pulls.next_poll = EPOCH
        gh.pulls.step()
    assert gh.main() == first and len(gh.events("main.moved")) == 1
    (told,) = gh.events("main.diverged")
    assert (
        other[:12] in told["summary"]
        and "does not contain the lab's main" in told["summary"]
    )
    assert not gh.events("github.failed") and gh.pulls.failures == 0


def test_a_main_that_fast_forwards_student_work_is_told_once_and_is_no_github_failure(
    gh,
):
    """The owner's merge fast-forwarded GitHub's ``main`` to the pull request's head (D-179): the lab keeps its ``main``, tells the owner once, and a later poll neither repeats it nor calls it a GitHub failure."""
    sha, _ = gh.opened()
    git(
        gh.project, "update-ref", f"refs/lab/student/{sha}", sha
    )  # what ``fetch_commit`` recorded when it took the commit
    before = gh.main()
    git(gh.bare, "update-ref", "refs/heads/main", sha)
    gh.fake.pulls[7].update(state="closed", merged=True)
    for _ in range(FAILURES_BEFORE_PING + 2):
        gh.pulls.next_poll = EPOCH
        gh.pulls.step()
    assert gh.main() == before and gh.pulls.records()[0].state == "open"
    (told,) = gh.events("main.diverged")
    assert sha[:12] in told["summary"] and "fast-forwards student work" in told["summary"] and "reset" in told["summary"]  # fmt: skip
    assert not gh.events("github.failed")


def test_a_rejected_pull_request_that_main_later_holds_is_lifted_once_and_the_owner_is_told(gh):  # fmt: skip
    """The owner reopens a rejected pull request on GitHub and merges it: its rejection no longer blocks, and the owner hears of it once (D-143 (31))."""
    rejected = rejected_pull_request(gh)
    assert gh.pulls.blocked([rejected]) == {rejected}
    gh.fake.pulls[7]["state"] = "open"
    gh.fake.merge(7)
    gh.pulls.fetch_main()
    for _ in range(2):
        gh.pulls.next_poll = EPOCH
        gh.pulls.step()
    (news,) = gh.events("pr.rejection_lifted")
    assert news["subject"] == "PR-7" and gh.pulls.records()[0].lifted
    assert gh.pulls.blocked([rejected, gh.commit("later.py")]) == set()
