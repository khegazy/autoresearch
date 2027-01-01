"""The console (Track B): login, CSRF, cross-origin refusals, the Phase 1 pages and actions, the stand-in's routes, the relay.

The console runs in process on its ASGI application (Starlette's ``TestClient``), over the lab of
``make_phase1``; ``Control`` is a recording fake (``test_control.py`` tests the real one), and
``tmux`` is a fake program that records its arguments. ``every`` checks, on every response of a test,
the cookie attributes and the Content-Security-Policy of spec Section 7.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import socket
import stat
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import yaml
from autoresearch import console
from autoresearch.console import (
    SESSION_S,
    Console,
    console_key,
    draw_standin_password,
    password_hash,
    password_ok,
    relay_app,
    serve_console,
)
from autoresearch.control import Reading
from autoresearch.durable import read_jsonl
from autoresearch.lab_manager import main, process_start
from autoresearch.records import (
    Alert,
    Approach,
    Audit,
    Candidate,
    Digest,
    Direction,
    Finding,
    IdeaNote,
    Question,
    Report,
    Subject,
    append_decision,
    find_record,
    read_decisions,
    record_sha256,
    write_record,
)
from autoresearch.sessions import CHECKER_ROLES, ResumeRecordError
from autoresearch.show import CONSOLE_CSP
from autoresearch.trial import write_durable

from helpers import (
    PROXY_AGENTS,
    SUBMISSION_LAB,
    init_project,
    make_phase1,
    serve_threads,
    submit,
)
from test_flow_tools import one_trial, score

POSTDOC = PROXY_AGENTS["postdoc"]
PASSWORD = "correct horse battery"  # noqa: S105
NOW = "2026-12-14T10:00:00Z"
EVIL = "<script>alert(1)</script> <img src=x onerror=alert(2)> [x](javascript:alert(3)) ![i](http://e.example/p.png) ‮\x1b[31m"  # fmt: skip


class TestClient:
    """A synchronous client over an ASGI app (Starlette's own ``TestClient`` raises a deprecation warning, which these tests treat as an error); it keeps its cookies."""

    __test__ = False

    def __init__(self, app, base_url="http://localhost", follow_redirects=False):
        self.app, self.base_url, self.cookies = app, base_url, httpx.Cookies()

    def request(self, method, url, **kw):
        async def send():
            transport = httpx.ASGITransport(app=self.app)
            async with httpx.AsyncClient(
                transport=transport, base_url=self.base_url
            ) as client:
                client.cookies = self.cookies
                response = await client.request(method, url, **kw)
                self.cookies = client.cookies
                return response

        return asyncio.run(send())

    def get(self, url, **kw):
        return self.request("GET", url, **kw)

    def post(self, url, **kw):
        return self.request("POST", url, **kw)


class FakeControl:
    """Records the commands the console sends; ``reload`` answers ``reload_answer``."""

    def __init__(self, lab):
        self.commands, self.reload_answer = [], {"ok": True, "reason": "reloaded"}
        self.uncommitted_at_reload = None  # what ``git status`` showed when the reload came: the real one refuses uncommitted files
        self.private = lab.private
        self.state = lab.private / "state"
        self.last_usage = None  # ``Control.last_usage``: the time and the readings of the lab's last usage cycle; a test sets it
        records = {
            "postdoc": SimpleNamespace(state="running", stop_reason=None),
            "student1-g1": SimpleNamespace(state="paused", stop_reason="owner_pause"),
        }
        self.errors = {}  # ``Sessions.load``'s second value: ``{agent: ResumeRecordError}`` for every folder whose record did not load; a test sets it
        self.slots = (
            {r: [] for r in CHECKER_ROLES},
            {r: [] for r in CHECKER_ROLES},
        )  # ``Sessions.checker_slots``: (held, waiting) per checker role; a test sets it
        self.sessions = SimpleNamespace(
            root=lab.private
            / "sessions",  # the agents' homes: ``root/agents/<agent>/home``
            checker_slots=lambda records: self.slots,
            load=lambda: (records, self.errors),
            api=lab.api.client,
            lab_manager_api_id=lambda: "api-lab-manager",
            read_record=lambda agent: SimpleNamespace(lab_api_agent_id="api-" + agent),
        )

    def command(self, name, args):
        self.commands.append((name, args))
        if name == "reload":
            self.uncommitted_at_reload = subprocess.run(["git", "-C", self.private, "status", "--porcelain", "--", "lab.yaml", "acceptance"], capture_output=True, text=True, check=True).stdout  # fmt: skip
        return (
            self.reload_answer
            if name == "reload"
            else {"ok": True, "reason": f"{name} done"}
        )


class Rig:
    """A lab, a console of one kind, a client and the helpers the tests share."""

    def __init__(self, tmp_path, who="professor", lab=None):
        self.lab = lab or make_phase1(tmp_path)
        self.now = 1_800_000_000.0
        self.control, self.lock = FakeControl(self.lab), asyncio.Lock()
        private = self.lab.private
        (private / "secrets").mkdir(mode=0o700, exist_ok=True)
        self.key = console_key(private / "secrets")
        for name in ("console_password.scrypt", "standin_console_password.scrypt"):
            (private / "secrets" / name).write_text(password_hash(PASSWORD))
            # The console refuses a hash file others can read.
            (private / "secrets" / name).chmod(0o600)
        self.console = Console(who, self.lab.flow, self.control, self.lock, private, self.key, lambda: self.now)  # fmt: skip
        self.client = TestClient(self.console.app(), base_url="http://localhost", follow_redirects=False)  # fmt: skip

    def every(self, response):
        """Check the headers every response must carry; return it."""
        assert response.headers["content-security-policy"] == CONSOLE_CSP
        for cookie in response.headers.get_list("set-cookie"):
            assert "HttpOnly" in cookie and "SameSite=strict" in cookie, cookie
        return response

    def get(self, path, **kw):
        return self.every(self.client.get(path, **kw))

    def post(self, path, data=None, **kw):
        return self.every(self.client.post(path, data=data, **kw))

    def login(self, password=PASSWORD, **kw):
        token = re.search(
            r'name="csrf" value="([0-9a-f]+)"', self.get("/login").text
        ).group(1)
        return self.post("/login", {"csrf": token, "password": password}, **kw)

    def csrf(self):
        return re.search(
            r'name="csrf" value="([0-9a-f]+)"', self.get("/needs").text
        ).group(1)

    def act(self, path, **fields):
        """POST a form with the session's CSRF token."""
        return self.post(path, {"csrf": self.csrf(), **fields})

    def events(self, name):
        return [e for e in read_jsonl(self.lab.sub.events.path) if e["event"] == name]

    def decisions(self, kind):
        return [d for d in read_decisions(self.lab.decisions.path) if d.kind == kind]


@pytest.fixture
def rig(tmp_path):
    rig = Rig(tmp_path)
    assert rig.login().status_code == 303
    return rig


def approval(lab, note="a note", change=None):
    """File a ``beyond_ceiling`` request through the postdoc's tool; return its id."""
    got = lab.call(POSTDOC, "extend_pool", problem="P-001", node_hours=30, trials=2000, days=7, reason=note)  # fmt: skip
    return got["approval"]


def form_hash(rig, ident):
    return re.search(rf"{ident}.*?request hash <code>([0-9a-f]{{64}})", rig.get("/needs").text, re.S).group(1)  # fmt: skip


# ------------------------------------------------------------------------------- login


def test_needs_you_shows_a_checker_role_that_a_checker_stopped_by_the_owner_blocks(rig):
    assert "Checkers waiting for you" in rig.get("/needs").text
    assert "cannot start while" not in rig.get("/needs").text
    records = rig.control.sessions.load()[0]
    records["skeptic-RP-001"] = SimpleNamespace(
        state="stopped", stop_reason="owner_stop"
    )
    records["skeptic-RP-002"] = SimpleNamespace(state="stopped", stop_reason="created")
    rig.control.slots = (
        {**rig.control.slots[0], "skeptic": ["skeptic-RP-001"]},
        {**rig.control.slots[1], "skeptic": ["skeptic-RP-002"]},
    )
    page = rig.get("/needs").text
    assert "skeptic-RP-002 cannot start while skeptic-RP-001 is stopped by you" in page
    rig.control.slots = (
        {**rig.control.slots[0], "skeptic": ["skeptic-RP-001"]},
        {r: [] for r in CHECKER_ROLES},
    )  # nothing waits: nothing to say
    assert "cannot start while" not in rig.get("/needs").text


def test_the_pages_need_a_session_and_a_login_gives_one(tmp_path):
    rig = Rig(tmp_path)
    assert (
        rig.get("/").status_code == 303 and rig.get("/").headers["location"] == "/login"
    )
    assert rig.login("wrong password").status_code == 401
    assert rig.get("/").status_code == 303
    assert rig.login().status_code == 303
    for page in (
        "/",
        "/needs",
        "/experiments",
        "/meetings",
        "/timeline",
        "/agents",
        "/leaderboard",
        "/digest",
        "/message",
    ):
        assert rig.get(page).status_code == 200, page
    assert rig.get("/settings").status_code == 404  # the stand-in's page only
    assert rig.get("/nowhere").status_code == 404
    assert (
        rig.client.request("PUT", "/", headers={"host": "localhost"}).status_code == 405
    )
    assert rig.act("/logout").status_code == 303 and rig.get("/").status_code == 303


def test_the_password_hash_uses_the_specified_scrypt_and_is_salted():
    one, two = password_hash("pw"), password_hash("pw")
    assert one != two and len(bytes.fromhex(one.partition("$")[2])) == 64 and len(bytes.fromhex(one.partition("$")[0])) == 16  # fmt: skip
    assert password_ok("pw", one) and not password_ok("px", one)


def test_five_wrong_passwords_lock_one_socket_for_ten_minutes_and_the_other_is_not_locked(
    tmp_path,
):
    rig = Rig(tmp_path)
    other = Rig(
        tmp_path / "other", "stand_in", lab=rig.lab
    )  # one lab, a second console
    for _ in range(5):
        assert rig.login("wrong password").status_code == 401
    assert (
        rig.login().status_code == 429
    )  # even the right password is refused while locked
    assert len(rig.events("security.console_login")) == 1
    assert other.login().status_code == 303  # the stand-in's socket counts alone
    rig.now += 601
    assert rig.login().status_code == 303


def test_failures_older_than_ten_minutes_do_not_count(tmp_path):
    rig = Rig(tmp_path)
    for _ in range(4):
        rig.login("wrong password")
    rig.now += 601
    assert rig.login("wrong password").status_code == 401 and rig.events("security.console_login") == []  # fmt: skip
    assert rig.login().status_code == 303


def test_the_login_form_needs_its_own_csrf_token_and_a_password_file(tmp_path):
    rig = Rig(tmp_path)
    assert rig.post("/login", {"password": PASSWORD}).status_code == 403
    assert rig.get("/login").status_code == 200
    assert (
        rig.post("/login", {"csrf": "0" * 32, "password": PASSWORD}).status_code == 403
    )
    (rig.lab.private / "secrets" / "console_password.scrypt").unlink()
    assert rig.login().status_code == 503


def test_the_login_page_names_the_session_limit_and_a_lost_form_is_shown_not_sent(rig):
    """D-284: a GET without a session is redirected, and so is a logout; any other POST is answered 401 with the escaped text, and nothing is written."""
    fresh = Rig(rig.lab.private.parent / "fresh", lab=rig.lab)
    assert f"A login lasts {SESSION_S // 3600} hours" in fresh.get("/login").text
    assert fresh.login().status_code == 303
    token, text = fresh.csrf(), "hello <b>bold</b> H-000001"
    fresh.now += SESSION_S + 1
    posts, decisions = list(rig.lab.posts), read_decisions(rig.lab.decisions.path)
    got = fresh.post("/message", {"csrf": token, "text": text, "csrf2": "x"})
    assert got.status_code == 401 and "was NOT sent" in got.text
    assert "hello &lt;b&gt;bold&lt;/b&gt;" in got.text and "<b>bold</b>" not in got.text
    assert f"A login lasts {SESSION_S // 3600} hours" in got.text and 'action="/login"' in got.text  # fmt: skip
    assert rig.lab.posts == posts and read_decisions(rig.lab.decisions.path) == decisions and rig.control.commands == []  # fmt: skip
    for path in ("/", "/needs", "/agents"):
        assert fresh.get(path).status_code == 303 and fresh.get(path).headers["location"] == "/login"  # fmt: skip
    assert (
        fresh.post("/logout", {"csrf": token}).status_code == 303
    )  # a logout has nothing to lose
    assert (
        "<pre>" not in fresh.post("/message", {"text": ""}).text
    )  # an empty box is not shown
    fresh.client.cookies.clear()
    assert (
        "H-000001" in fresh.post("/message", {"text": text}).text
    )  # the owner's console does not mask ids


def test_a_lost_form_on_the_standins_console_masks_hidden_run_ids(tmp_path):
    """The lost form's text goes through ``Console.t`` as on every page: a hidden run id is masked for the stand-in."""
    standin = Rig(tmp_path, "stand_in")
    got = standin.post("/message", {"text": "see H-000001 and L-000002"})
    assert got.status_code == 401 and "H-000001" not in got.text and "L-000002" not in got.text and "&lt;hidden&gt;" in got.text  # fmt: skip


def test_a_cross_origin_post_without_a_session_is_refused_before_any_text_is_echoed(
    tmp_path,
):
    rig = Rig(tmp_path)
    got = rig.post(
        "/message", {"text": "echo me"}, headers={"origin": "http://evil.example"}
    )
    assert got.status_code == 403 and "echo me" not in got.text


# ------------------------------------------------------------------------ the session


def test_the_cookie_is_refused_after_12_hours_when_forged_and_on_the_other_console(
    tmp_path,
):
    rig = Rig(tmp_path)
    assert rig.login().status_code == 303
    cookie = rig.client.cookies["session_professor"]
    rig.now += 12 * 3600 - 1
    assert rig.get("/").status_code == 200
    rig.now += 2
    assert rig.get("/").status_code == 303  # 12 hours are over
    rig.now -= 3600
    assert rig.get("/").status_code == 200
    for forged in (cookie[:-1] + ("0" if cookie[-1] != "0" else "1"), "x" + cookie, "professor:aa:99999999999.deadbeef", ""):  # fmt: skip
        rig.client.cookies.set("session_professor", forged)
        assert rig.get("/").status_code == 303, forged
    other = Console("stand_in", rig.lab.flow, rig.control, rig.lock, rig.lab.private, rig.key, lambda: rig.now)  # fmt: skip
    taken = TestClient(other.app(), base_url="http://localhost", follow_redirects=False)
    taken.cookies.set("session_stand_in", cookie)
    assert taken.get("/").status_code == 303


def test_a_cookie_signed_with_another_key_is_refused(tmp_path):
    rig = Rig(tmp_path)
    rig.login()
    cookie = rig.client.cookies["session_professor"]
    rig.console.key = b"another key of 32 bytes.........."
    assert rig.get("/").status_code == 303
    rig.client.cookies.set("session_professor", cookie)
    assert rig.get("/").status_code == 303


def test_every_post_needs_the_sessions_csrf_token(rig):
    ident = approval(rig.lab)
    sha = form_hash(rig, ident)
    fields = {"request": ident, "sha256": sha, "button": "approve"}
    assert rig.post("/approval", fields).status_code == 403
    assert rig.post("/approval", {**fields, "csrf": "0" * 64}).status_code == 403
    assert rig.decisions("approval") == []
    assert rig.act("/approval", **fields).status_code == 200 and len(rig.decisions("approval")) == 1  # fmt: skip


@pytest.mark.parametrize(
    "headers",
    [
        {"origin": "http://evil.example"},
        {"origin": "null"},
        {"origin": "http://localhost:9999"},
        {"sec-fetch-site": "cross-site"},
        {"sec-fetch-site": "same-site"},
    ],
)
def test_a_post_from_another_origin_is_refused_before_anything_else(rig, headers):
    ident = approval(rig.lab)
    fields = {"csrf": rig.csrf(), "request": ident, "sha256": form_hash(rig, ident), "button": "approve"}  # fmt: skip
    assert rig.post("/approval", fields, headers=headers).status_code == 403
    assert rig.decisions("approval") == []
    # Posted logins from another site neither check a password nor count: five of them lock nothing.
    fresh = Rig(rig.lab.private.parent / "fresh", lab=rig.lab)
    for _ in range(6):
        assert fresh.post("/login", {"csrf": "x", "password": "wrong password"}, headers=headers).status_code == 403  # fmt: skip
    assert (
        fresh.events("security.console_login") == []
        and fresh.login().status_code == 303
    )
    # The console's own origin is accepted.
    assert rig.post("/approval", fields, headers={"origin": "http://localhost", "sec-fetch-site": "same-origin"}).status_code == 200  # fmt: skip


def test_a_host_header_other_than_localhost_is_refused(rig):
    for host in (
        "evil.example",
        "localhost.evil.example",
        "127.0.0.1.evil.example",
        "[::1]",
    ):
        assert rig.get("/", headers={"host": host}).status_code == 403, host
    assert rig.get("/", headers={"host": "127.0.0.1:8765"}).status_code == 200
    assert rig.get("/", headers={"host": "localhost:8765"}).status_code == 200


def test_every_response_has_the_csp_and_no_cookie_lacks_httponly_and_samesite_strict(
    rig,
):
    for response in (rig.get("/"), rig.get("/login"), rig.get("/nowhere"), rig.get("/style.css"), rig.get("/", headers={"host": "x"}), rig.post("/login", {})):  # fmt: skip
        assert response.headers["x-content-type-options"] == "nosniff"
    assert rig.get("/style.css").headers["content-type"].startswith("text/css")
    assert (
        "script" not in rig.get("/").text.lower()
    )  # the pages carry no script (the CSP says none may run)


# --------------------------------------------------------------------------- approvals


def test_an_approval_with_a_stale_hash_is_refused_and_with_the_current_hash_is_applied(
    rig,
):
    lab = rig.lab
    ident = approval(lab)
    sha = form_hash(rig, ident)
    page = rig.get("/needs").text
    assert "beyond_ceiling" in page and "node_hours_milli" in page
    stale = rig.act("/approval", request=ident, sha256="f" * 64, button="approve")
    assert stale.status_code == 409 and rig.decisions("approval") == []
    assert rig.act("/approval", request=ident, sha256=sha, button="reject").status_code == 400  # a reason is needed  # fmt: skip
    assert rig.decisions("approval") == []
    assert (
        rig.act("/approval", request=ident, sha256=sha, button="approve").status_code
        == 200
    )
    [decision] = rig.decisions("approval")
    assert (decision.target, decision.value, decision.by, decision.request_sha256) == (ident, "approve", "professor", sha)  # fmt: skip
    assert (
        rig.act("/approval", request=ident, sha256=sha, button="approve").status_code
        == 409
    )  # closed
    lab.flow.step()
    [applied] = rig.decisions("pool_extension")
    assert applied.value["approval"] == ident and applied.by == "lab_manager"
    [event] = rig.events("approval.decided")
    assert event["data"]["agent"] == "postdoc" and event["subject"] == ident


def test_a_rejection_and_a_send_back_carry_their_reason_to_the_requester(rig):
    ident = approval(rig.lab)
    sha = form_hash(rig, ident)
    assert rig.act("/approval", request=ident, sha256=sha, button="send_back", reason="smaller pool").status_code == 200  # fmt: skip
    [decision] = rig.decisions("approval")
    assert (decision.value, decision.reason) == ("send_back", "smaller pool")
    text = rig.lab.route(POSTDOC, "GET", "/lab/v1/hooks/post_tool")[1]["text"]
    assert f"approval.decided {ident}" in text and "smaller pool" in text
    rig.lab.flow.step()
    assert rig.decisions("pool_extension") == []


# ------------------------------------------------------------------------------ marks


def reported(lab, **fields):
    lab.write_report("RP-001", **fields)
    report, body = find_record(lab.notebook, Report, "RP-001")
    append_decision(lab.decisions, kind="mark", by="postdoc", target="RP-001", value="accepted_by_postdoc", verdict="good", record_sha256=record_sha256(report, body))  # fmt: skip
    return report, body


def test_a_mark_is_checked_against_the_records_hash(rig):
    report, body = reported(rig.lab)
    page = rig.get("/needs").text
    assert "RP-001" in page and record_sha256(report, body) in page
    assert (
        rig.act("/mark", report="RP-001", sha256="0" * 64, button="approve").status_code
        == 409
    )
    assert rig.act("/mark", report="RP-001", sha256=record_sha256(report, body), button="reject").status_code == 400  # fmt: skip
    assert rig.act("/mark", report="RP-001", sha256=record_sha256(report, body), button="approve").status_code == 200  # fmt: skip
    [mark] = [d for d in rig.decisions("mark") if d.by == "professor"]
    assert (mark.value, mark.record_sha256) == (
        "approved_by_professor",
        record_sha256(report, body),
    )
    assert rig.act("/mark", report="RP-001", sha256=record_sha256(report, body), button="approve").status_code == 409  # fmt: skip
    text = rig.lab.route(rig.lab.agent, "GET", "/lab/v1/hooks/post_tool")[1]["text"]
    assert "report.marked RP-001" in text and "approved_by_professor" in text


def test_the_needs_page_fills_a_reports_placeholders_and_says_what_phase_1_does_not_check(
    rig,
):
    """The live run of 18 Dec 2026 (D-082): the professor marked reports on /needs, saw ``{{T-...:rel_l2}}`` where the score
    should be, asked the student to type the number, and waited for an audit that phase 1 never runs."""
    [trial] = [t["id"] for t in submit(rig.lab)["trials"]]
    score(rig.lab, trial, c1=0.25, c2=0.5)
    reported(rig.lab, summary=f"rel_l2 is {{{{{trial}:rel_l2}}}}")
    page = rig.get("/needs").text
    assert "rel_l2 is 0.375 (evaluator v1)" in page and "{{" not in page
    assert "Phase 1 runs no code review, skeptic audit" in page


def test_a_reports_heading_names_the_outcome_of_its_audits_and_the_labs_counts(rig):
    reported(rig.lab)
    heading = lambda: re.search(r"<h3>RP-001 .*?</h3>", rig.get("/needs").text)[0]  # noqa: E731
    assert "audit: none yet" in heading()
    cells = [
        {"cell": f"c{i}", "reported": "1", "recomputed": "2", "match": False}
        for i in (1, 2)
    ]
    unequal = {"result": ["T-000002"], "compared_with": ["T-000001"], "equal": False}
    for number, verdict in ((1, "concerns"), (2, "pass")):
        write_record(rig.lab.notebook, Audit(id=f"AU-00{number}", originator="skeptic-RP-001", created_at=NOW, rederived=cells if number == 1 else [], compute_compared=[unequal] if number == 1 else [], method_vs_code="m", config_check="c", verdict=verdict, target="RP-001", skeptic="skeptic-RP-001"), "body")  # fmt: skip
    page = heading()
    assert 'audit: <strong class="err">concerns</strong> (cells not matching: 2, comparisons with unequal compute: 1), <strong class="ok">pass</strong> (cells not matching: 0, comparisons with unequal compute: 0)' in page  # fmt: skip


@pytest.mark.parametrize("who", ["professor", "stand_in"])
def test_agent_texts_show_the_values_of_their_placeholders_and_an_unreleased_candidate_stays_as_typed_with_its_note(
    tmp_path, who
):
    """Approval notes, questions and digest commentary are filled as reports are (``Console.by``, D-082); R-VIEW holds on both consoles."""
    rig = Rig(tmp_path, who)
    assert rig.login().status_code == 303
    trial = one_trial(rig.lab)
    candidate(rig.lab, 1, "accepted")
    candidate(rig.lab, 2)
    text = f"rel {{{{{trial}:rel_l2}}}}, released {{{{C-P-001-01:full}}}}, waiting {{{{C-P-001-02:full}}}}"  # fmt: skip
    hidden = f"{text}, hidden {{{{H-000001:rel_l2}}}}"  # a request that names a hidden run is not shown to the stand-in at all, so only the question and the commentary carry it
    approval(rig.lab, text)
    question(rig.lab, hidden)
    digest = Digest(id="D-2026-12-14", originator="lab_manager", created_at=NOW, period={"start": NOW, "end": NOW}, facts={})  # fmt: skip
    write_record(rig.lab.notebook, digest, "Digest body line.\n")
    (rig.lab.notebook / "digests" / "D-2026-12-14.commentary.md").write_text(hidden)
    filled = "rel 0.25 (evaluator v1), released 0.1, waiting {{C-P-001-02:full}} (verdict not released yet)"
    needs, digests = rig.get("/needs").text, rig.get("/digest").text
    assert (
        needs.count(filled) == 2 and digests.count(filled) == 1
    )  # the approval and the question; the commentary
    shown = needs + digests
    if who == "professor":
        assert (
            shown.count("{{H-000001:rel_l2}}") == 2
        )  # a hidden run's placeholder stays as typed, with no note
    else:
        assert "H-000001" not in shown
    assert (
        "{{" + trial not in shown and "yet) (verdict" not in shown
    )  # filled once, so the note is not repeated


@pytest.mark.parametrize("who", ["professor", "stand_in"])
def test_thread_messages_approach_notes_ideas_and_finding_responses_show_the_values_of_their_placeholders(
    tmp_path, who
):
    """The texts (a direction's title included) of ``/meetings``, ``/experiments``, the dashboard, ``/plan`` and ``/findings`` that are not under ``Console.by`` are filled too."""
    rig = Rig(tmp_path, who)
    assert rig.login().status_code == 303
    lab, trial = rig.lab, one_trial(rig.lab)
    text = f"rel {{{{{trial}:rel_l2}}}}"
    question(lab)
    serve_question_thread(
        rig, text, 12345, None
    )  # messages of the question's thread, two of them not text (the server's JSON is not trusted)
    approach, body = find_record(lab.notebook, Approach, "A-001")
    write_record(lab.notebook, approach.model_copy(update={"claim": text}), body)
    write_record(lab.notebook, Direction(id="DIR-01", originator="postdoc", created_at=NOW, title=text, goal="a goal"), "")  # fmt: skip
    write_record(lab.notebook, IdeaNote(id="N-0009", originator="student1-g1", created_at=NOW, idea=text, belongs_to="P-001"), "")  # fmt: skip
    write_record(lab.notebook, Finding(id="F-0009", originator="student1-g1", created_at=NOW, problems=["P-001"], claim="plain claim", category="other", evidence_trial_ids=[trial], responses={"student2-g1": {"response": "use", "reason": text, "at": NOW}}), "")  # fmt: skip
    for page in ("/meetings/Q-0001", "/experiments/A-001", "/", "/findings", "/plan"):
        got = rig.get(page).text
        assert "rel 0.25 (evaluator v1)" in got and "{{" + trial not in got, page
    assert ">12345<" in rig.get("/meetings/Q-0001").text.replace("<pre>", ">").replace(
        "</pre>", "<"
    )  # a number is shown, not a crash


def test_a_report_changed_after_the_page_was_drawn_is_not_marked(rig):
    reported(rig.lab)
    sha = re.search(r"record hash <code>([0-9a-f]{64})", rig.get("/needs").text).group(
        1
    )
    path = next(rig.lab.notebook.rglob("RP-001.md"))
    path.write_text(path.read_text().replace("it works", "it works differently").replace("claim: c", "claim: changed"))  # fmt: skip
    assert (
        rig.act("/mark", report="RP-001", sha256=sha, button="approve").status_code
        == 409
    )
    assert [d for d in rig.decisions("mark") if d.by == "professor"] == []


# ---------------------------------------------------------------------------- questions


def question(lab, text="Which direction?"):
    return lab.call(POSTDOC, "ask_professor", text=text)["question"]


def serve_question_thread(rig, *follow_ups):
    """Serve thread 101 (the first question's) as the_lab.api would: the question, then each of ``follow_ups`` from the postdoc, with ids 2, 3, ..."""
    messages = [{"id": i, "from_agent": "api-postdoc", "text": text, "created_at": f"t{i}"} for i, text in enumerate(["Which direction?", *follow_ups], 1)]  # fmt: skip
    serve_threads(rig.lab, {101: {"title": "question", "members": ["api-postdoc"], "messages": messages}})  # fmt: skip
    rig.control.sessions.api = rig.lab.thread_client


def test_an_answer_posts_in_the_questions_thread_and_the_postdocs_hook_returns_it(rig):
    q = question(rig.lab)
    serve_question_thread(rig)
    assert q in rig.get("/needs").text
    assert rig.act("/answer", question=q, text="").status_code == 400
    assert (
        rig.act("/answer", question=q, text="Take the second one.").status_code == 200
    )
    path, agent, body = rig.lab.posts[-1]
    assert path == "/api/v1/messages" and agent == "api-lab-manager"
    assert body == {"thread_id": 101, "text": "[professor] Take the second one."}
    assert find_record(rig.lab.notebook, Question, q)[0].status == "answered"
    [event] = rig.events("question.answered")
    assert event["data"]["agent"] == "postdoc"
    assert (
        f"question.answered {q}"
        in rig.lab.route(POSTDOC, "GET", "/lab/v1/hooks/post_tool")[1]["text"]
    )
    assert "question.answered" not in rig.lab.route(rig.lab.agent, "GET", "/lab/v1/hooks/post_tool")[1]["text"]  # fmt: skip
    assert rig.act("/close", question=q).status_code == 200
    assert find_record(rig.lab.notebook, Question, q)[0].status == "closed" and q not in rig.get("/needs").text  # fmt: skip


def test_a_follow_up_shows_under_its_question_and_the_question_waits_again(rig):
    """The live run of 25 Dec 2026: the stand-in's page showed only the first text of Q-0032, not the postdoc's follow-up."""
    q = question(rig.lab)
    serve_question_thread(rig)
    assert (
        rig.act("/answer", question=q, text="Take the second one.").status_code == 200
    )
    assert find_record(rig.lab.notebook, Question, q)[0].status == "answered"
    assert q not in rig.get("/needs").text  # an answered question leaves "Needs you"
    rig.lab.call(
        POSTDOC, "ask_professor", text="But the second one failed.", question=q
    )
    thread = [
        {"id": 1, "from_agent": "api-postdoc", "text": "Which direction?", "created_at": "t1"},
        {"id": 2, "from_agent": "api-lab-manager", "text": "[professor] Take the second one.", "created_at": "t2"},
        {"id": 3, "from_agent": "api-postdoc", "text": "But the second one failed.", "created_at": "t3"},
    ]  # fmt: skip
    serve_threads(
        rig.lab,
        {101: {"title": "question", "members": ["api-postdoc"], "messages": thread}},
    )
    rig.control.sessions.api = rig.lab.thread_client
    page = rig.get("/needs").text
    assert f"{q} (open)" in page and page.count("Follow-up of") == 1
    assert "Follow-up of t3" in page and "But the second one failed." in page.split("Follow-up of")[1]  # fmt: skip
    assert (
        "Take the second one." not in page
    )  # the professor's own words are not repeated to him
    assert all(method == "GET" and query.get("peek") == "1" for method, _, query in rig.lab.thread_calls)  # fmt: skip
    window = [
        {"id": 60, "from_agent": "api-postdoc", "text": "An older follow-up.", "created_at": "t60"},
        {"id": 61, "from_agent": "api-postdoc", "text": "The newest follow-up.", "created_at": "t61"},
    ]  # fmt: skip  # past ``THREAD_MESSAGES`` the server's window no longer starts with the question: its first message is a follow-up too
    serve_threads(
        rig.lab,
        {101: {"title": "question", "members": ["api-postdoc"], "messages": window}},
    )
    rig.control.sessions.api = rig.lab.thread_client
    page = rig.get("/needs").text
    assert page.count("Follow-up of") == 2 and page.index("An older follow-up.") < page.index("The newest follow-up.")  # fmt: skip


def test_an_answer_never_hides_a_follow_up_the_page_did_not_show(rig):
    """The professor's answer is recorded either way; the question leaves "Needs you" only if no follow-up is newer than the one his page showed."""
    q = question(rig.lab)
    serve_question_thread(rig)
    assert (
        re.search(r'name="seen" value="([^"]*)"', rig.get("/needs").text)[1] == "0"
    )  # the page showed no follow-up
    serve_question_thread(
        rig, "Hold on, new data."
    )  # the postdoc follows up before the form is sent
    for fields in ({"seen": "0"}, {"seen": "x"}, {}):
        response = rig.act("/answer", question=q, text="Second.", **fields)
        assert response.status_code == 200 and "a follow-up came after your page was drawn, so it stays on Needs you" in response.text  # fmt: skip
        assert find_record(rig.lab.notebook, Question, q)[0].status == "open" and q in rig.get("/needs").text  # fmt: skip
    assert (
        rig.lab.posts[-1][2]["text"] == "[professor] Second."
    )  # the answer is never lost
    page = rig.get("/needs").text
    assert "Hold on, new data." in page and 'name="seen" value="2"' in page
    assert rig.act("/answer", question=q, text="Third.", seen="2").status_code == 200
    assert find_record(rig.lab.notebook, Question, q)[0].status == "answered" and q not in rig.get("/needs").text  # fmt: skip  # he has now seen it


class ThreadApi:
    """The rig's the_lab.api, except that the first read of a thread (the answer's own) does ``get`` (every read with ``always``); otherwise the page reads the real thread."""

    def __init__(self, real, get, always=False):
        self.real, self.first, self.always = real, get, always

    def post(self, *args, **kwargs):
        return self.real.post(*args, **kwargs)

    def get(self, *args, **kwargs):
        first, self.first = self.first, None if not self.always else self.first
        return first(*args, **kwargs) if first else self.real.get(*args, **kwargs)


def reply(status, **body):
    return lambda *a, **k: httpx.Response(status, request=httpx.Request("GET", "http://lab"), **({"json": body} if body or status == 200 else {}))  # fmt: skip


def broken(error):
    def get(*a, **k):
        raise error

    return get


@pytest.mark.parametrize(
    "get",
    [
        reply(500),
        broken(OSError("reset")),
        broken(httpx.ConnectError("down")),
        reply(200, messages=None),
        reply(200, messages="abc"),
        reply(200, messages={"id": 9}),
        reply(200, messages=[1]),
        lambda *a, **k: httpx.Response(
            200, json=[], request=httpx.Request("GET", "http://lab")
        ),
    ],
    ids=[
        "http500",
        "oserror",
        "connect_error",
        "messages_null",
        "messages_string",
        "messages_dict",
        "messages_list_of_numbers",
        "not_an_object",
    ],
)
def test_an_answer_whose_thread_cannot_be_read_is_sent_keeps_the_question_open_and_says_so(
    rig, get, caplog
):
    q = question(rig.lab)
    serve_question_thread(rig)
    csrf = rig.csrf()  # reads the page, so the broken read comes after it
    rig.control.sessions.api = ThreadApi(rig.lab.thread_client, get)
    before = len(rig.lab.posts)
    with caplog.at_level(logging.WARNING, logger="autoresearch.console"):
        response = rig.post(
            "/answer", {"csrf": csrf, "question": q, "text": "Yes.", "seen": "0"}
        )
    warned = [r.getMessage() for r in caplog.records if "could not be read after the answer" in r.getMessage()]  # fmt: skip
    assert len(warned) == 1 and q in warned[0]  # logged once
    assert (
        response.status_code == 200
    )  # as on the normal path: never an error page after the post
    assert "the thread could not be read, so it stays on Needs you; your answer was sent" in response.text and "a follow-up came" not in response.text  # fmt: skip
    assert (
        len(rig.lab.posts) == before + 1
        and rig.lab.posts[-1][2]["text"] == "[professor] Yes."
    )  # posted once
    assert find_record(rig.lab.notebook, Question, q)[0].status == "open"


def test_an_answer_cannot_tell_the_follow_ups_when_the_askers_record_cannot_be_read(
    rig,
):
    """The page showed follow-up 2; follow-up 3 came; the postdoc's resume record cannot be read at the answer: the answer is sent and the question stays open."""
    q = question(rig.lab)
    serve_question_thread(rig, "two")
    csrf = rig.csrf()
    assert 'name="seen" value="2"' in rig.get("/needs").text
    serve_question_thread(rig, "two", "three")

    def unreadable(agent):
        raise ResumeRecordError(f"{agent} has no readable record")

    rig.control.sessions.read_record = unreadable
    response = rig.post("/answer", {"csrf": csrf, "question": q, "text": "Yes.", "seen": "2"})  # fmt: skip
    assert response.status_code == 200 and "the thread could not be read, so it stays on Needs you" in response.text  # fmt: skip
    assert find_record(rig.lab.notebook, Question, q)[0].status == "open" and rig.lab.posts[-1][2]["text"] == "[professor] Yes."  # fmt: skip
    page = rig.get("/needs").text  # the page, too, says so, and its form has seen=0
    assert f"follow-ups of {q} could not be read" in page and 'name="seen" value="0"' in page and "three" not in page  # fmt: skip


@pytest.mark.parametrize("get", [reply(200, messages=None), lambda *a, **k: httpx.Response(200, json=[], request=httpx.Request("GET", "http://lab"))], ids=["messages_null", "not_an_object"])  # fmt: skip
def test_a_thread_reply_of_the_wrong_shape_gives_the_pages_a_note_and_no_error(
    rig, get
):
    q = question(rig.lab)
    serve_question_thread(rig, "two")
    rig.control.sessions.api = ThreadApi(rig.lab.thread_client, get, always=True)
    for page in ("/needs", f"/meetings/{q}"):
        got = rig.get(page)
        assert got.status_code == 200 and "Thread 101 could not be read from the lab server" in got.text, page  # fmt: skip


def test_a_forged_seen_of_thousands_of_digits_counts_as_none_seen_and_the_answer_goes_through(
    rig,
):
    q = question(rig.lab)
    serve_question_thread(rig, "Hold on.")
    before = len(rig.lab.posts)
    response = rig.act("/answer", question=q, text="Yes.", seen="9" * 5000)
    assert response.status_code == 200 and "a follow-up came after" in response.text
    assert len(rig.lab.posts) == before + 1 and find_record(rig.lab.notebook, Question, q)[0].status == "open"  # fmt: skip


def test_a_message_to_the_postdoc_opens_the_thread_once_and_keeps_its_id(rig):
    assert rig.act("/message", text="Please look at P-001.").status_code == 200
    assert rig.act("/message", text="And thanks.").status_code == 200
    (first, _, body1), (second, _, body2) = rig.lab.posts
    assert first == "/api/v1/threads" and body1["members"] == ["api-postdoc"] and body1["text"] == "[professor] Please look at P-001."  # fmt: skip
    assert second == "/api/v1/messages" and body2["thread_id"] == 101
    assert json.loads((rig.lab.private / "state" / "professor_thread.json").read_text()) == {"thread_id": 101}  # fmt: skip
    assert rig.act("/message", text="x" * 5000).status_code == 400


# ----------------------------------------------------------------------------- alerts


def test_alerts_are_raised_and_cleared_with_the_professor_as_the_actor(tmp_path):
    template = {**SUBMISSION_LAB["templates"]["poisson"], "data": ["/data/poisson"]}
    lab = make_phase1(tmp_path, lab_changes={"templates": {"poisson": template}})
    init_project(lab, {"src/loss.py": "y"})
    rig = Rig(tmp_path, lab=lab)
    rig.login()
    assert (
        rig.act("/raise", paths="src/*.py", data="", reason="bad loss").status_code
        == 200
    )
    alert, _ = find_record(lab.notebook, Alert, "AL-0001")
    assert alert.originator == "professor" and "AL-0001" in rig.get("/needs").text
    assert (
        rig.act("/raise", paths="nothing/*", reason="r").status_code == 409
    )  # matches no file
    assert rig.act("/raise", paths="src/*.py").status_code == 400  # a reason is needed
    assert rig.act("/clear", alert="AL-0001", reason="").status_code == 400
    assert rig.act("/clear", alert="AL-0001", reason="fixed").status_code == 200
    assert rig.act("/clear", alert="AL-0001", reason="again").status_code == 409
    [cleared] = rig.decisions("alert_cleared")
    assert (cleared.by, cleared.reason) == ("professor", "fixed") and rig.events(
        "alert.cleared"
    )
    assert "AL-0001" not in rig.get("/needs").text


# ---------------------------------------------------------------------------- the rest


def test_agent_buttons_go_through_control_and_only_students_can_be_replaced(rig):
    page = rig.get("/agents").text
    assert "student1-g1" in page and "owner_pause" in page
    assert page.count('value="replace"') == 1  # the student's row only
    assert rig.act("/agent", agent="student1-g1", button="resume").status_code == 200
    assert rig.act("/agent", agent="postdoc", button="pause").status_code == 200
    assert (
        rig.act("/agent", agent="postdoc", button="reload").status_code == 409
    )  # not a button
    assert rig.control.commands == [
        ("resume", {"agent": "student1-g1"}),
        ("pause", {"agent": "postdoc"}),
    ]


def test_a_resumed_agent_shows_no_stop_reason_on_the_agents_dashboard_and_student_pages(
    rig,
):
    """D-281: the record keeps the last stop (``catch_up_text`` tells it to the agent), but a running agent is not paused by anyone."""
    records, _ = rig.control.sessions.load()
    records[
        "student1-g1"
    ].state = "running"  # as after ``resume student1-g1``: ``stop_reason`` stays ``owner_pause``
    assert records["student1-g1"].stop_reason == "owner_pause"
    for path in ("/agents", "/", "/students/student1-g1"):
        assert "owner_pause" not in rig.get(path).text, path
    records["student1-g1"].state = "paused"
    assert "owner_pause" in rig.get("/agents").text


def test_the_agents_page_says_why_a_student_was_replaced_and_by_whom(rig):
    """D-281: the stored cause (``Control.replace``) and the successor, in one phrase; a record without a known cause says so, and a successor not yet made is marked."""
    records, _ = rig.control.sessions.load()
    records |= {
        "student1-g1": SimpleNamespace(state="replaced", stop_reason="approach_ended"),
        "student1-g2": SimpleNamespace(state="replaced", stop_reason="owner_replace"),
        "student1-g3": SimpleNamespace(state="replaced", stop_reason="replaced"),
        "student1-g4": SimpleNamespace(state="replaced", stop_reason=None),
        "skeptic-RP-001": SimpleNamespace(
            state="replaced", stop_reason="damaged"
        ),  # no path writes this: the page must still open
    }
    rows = {m[0]: m[1] for m in re.findall(r"<tr><td>(student1-g\d|skeptic-RP-001)</td><td>\w+</td><td>(.*?)</td>", rig.get("/agents").text)}  # fmt: skip
    assert rows == {
        "student1-g1": "replaced by student1-g2: its approach ended and it wrote its handoff note",
        "student1-g2": "replaced by student1-g3: the owner replaced it",
        "student1-g3": "replaced by student1-g4: the cause was not recorded",
        "student1-g4": "replaced by student1-g5 (not yet made): the cause was not recorded",
        "skeptic-RP-001": "replaced damaged",
    }
    for path in ("/", "/students/student1-g1"):  # one cell for the three tables
        assert "replaced by student1-g2: its approach ended and it wrote its handoff note" in rig.get(path).text, path  # fmt: skip


def test_an_unreadable_successor_record_is_not_reported_as_not_yet_made(rig):
    """D-281, F: ``Sessions.create`` writes ``resume.json`` last, so a folder without it is being made; a file that is not in the valid records cannot be read."""
    records, _ = rig.control.sessions.load()
    records["student1-g4"] = SimpleNamespace(
        state="replaced", stop_reason="approach_ended"
    )
    folder = rig.control.state / "agents" / "student1-g5"
    folder.mkdir(parents=True)
    agents = lambda: re.search(r"<td>student1-g4</td><td>\w+</td><td>(.*?)</td>", rig.get("/agents").text)[1]  # noqa: E731  # fmt: skip
    made, unreadable = "replaced by student1-g5 (not yet made):", "replaced by student1-g5 (its session record cannot be read; it will not be started):"  # fmt: skip
    assert agents().startswith(made)
    (folder / "resume.json").write_text("{not json")
    assert agents().startswith(unreadable)
    for path in ("/", "/students/student1-g4"):
        assert unreadable in rig.get(path).text, path
    records["student1-g5"] = SimpleNamespace(
        state="running", stop_reason=None
    )  # once it is valid, nothing is said
    assert agents().startswith("replaced by student1-g5:")


def test_an_agent_whose_record_cannot_be_read_has_a_row_with_no_form_and_an_agent_still_being_made_has_none(
    rig,
):
    """D-285: a folder with a corrupt ``resume.json`` is listed, its state says so on the three pages and no command is offered on it; a folder without the file is an agent still being made. The student-slot count is unchanged."""
    records, errors = rig.control.sessions.load()
    records.pop("student1-g1")  # it has an approach (A-001) but no readable record
    made, broken = rig.control.state / "agents" / "student1-g2", rig.control.state / "agents" / "student1-g1"  # fmt: skip
    for folder in (made, broken):
        folder.mkdir(parents=True)
        errors[folder.name] = ResumeRecordError(
            f"{folder / 'resume.json'}: cannot be read"
        )
    row = lambda: re.search(r"<tr><td>student1-g1</td>.*?</tr>", rig.get("/agents").text, re.S)  # noqa: E731  # fmt: skip
    assert (
        row() is None and "student1-g2" not in rig.get("/agents").text
    )  # no file yet: agents still being made
    for path in ("/", "/students/student1-g1"):
        assert "no session" in rig.get(path).text and console.UNREADABLE not in rig.get(path).text, path  # fmt: skip
    (broken / "resume.json").write_text("{not json")
    (made / "x").write_text("")  # a file other than ``resume.json`` does not count
    assert console.UNREADABLE in row()[0] and not re.search(
        r"<form|<button|resume\.json", row()[0]
    )
    assert "student1-g2" not in rig.get("/agents").text
    for path in ("/", "/students/student1-g1"):
        assert console.UNREADABLE in rig.get(path).text, path
    assert (
        "The lab has 0 student slots" in rig.get("/agents").text
    )  # the count is of the valid records only (the one student record was dropped)
    records["student1-g1"] = SimpleNamespace(state="paused", stop_reason="owner_pause")
    errors.clear()
    assert console.UNREADABLE not in rig.get("/agents").text and "<form" in row()[0]


def test_a_command_for_an_agent_is_sent_to_the_control_and_its_refusal_is_shown_unchanged(tmp_path):  # fmt: skip
    """D-285: the console adds no rule of its own to ``/agent``; what a record that cannot be read may say is decided once, in ``Control.command`` (``tests/test_control.py``)."""
    rig = Rig(tmp_path, "stand_in")
    assert rig.login().status_code == 303
    assert rig.act("/agent", agent="postdoc", button="pause").status_code == 200 and rig.control.commands == [("pause", {"agent": "postdoc"})]  # fmt: skip
    rig.control.command = lambda name, args: {
        "ok": False,
        "reason": "THE REASON OF THE CONTROL",
    }
    got = rig.act("/agent", agent="student1-g1", button="resume")
    assert got.status_code == 409 and "THE REASON OF THE CONTROL" in got.text


def test_the_agents_page_shows_the_last_activity_and_refusal_counts_only(rig):
    log = rig.lab.private / "state" / "proxy" / "requests.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("\n".join(json.dumps(e) for e in (
        {"at": "2026-12-14T09:00:00Z", "agent": "postdoc", "method": "GET", "path": "/x", "status": 200, "body_sha256": "a", "refused_rule": None},
        {"at": "2026-12-14T09:30:00Z", "agent": "postdoc", "method": "POST", "path": "/secret", "status": 403, "body_sha256": "a", "refused_rule": "message_size"},
    )) + "\n{not json\n")  # fmt: skip
    page = rig.get("/agents").text
    assert (
        "2026-12-14T09:30:00Z" in page
        and "message_size 1" in page
        and "/secret" not in page
    )


def test_the_owners_agents_page_shows_each_agents_last_usage_reading_and_the_stand_ins_does_not(
    tmp_path,
):
    reading = {
        "at": "2026-12-14T09:30:00Z",
        "five_hour": {"used_percentage": 12.5},
        "seven_day": {"used_percentage": 40},
    }
    rigs = {who: Rig(tmp_path / who, who) for who in ("professor", "stand_in")}
    for rig in rigs.values():
        assert rig.login().status_code == 303
        rig.control.last_usage = (
            "2026-12-14T09:31:00Z",
            {"postdoc": Reading.model_validate(reading), "student1-g1": None},
        )  # student1-g1's file was no valid reading
    page = rigs["professor"].get("/agents").text
    assert (
        "12.5% / 40%, read 2026-12-14T09:30:00Z" in page
        and "written by the agent" in page
        and "as of 2026-12-14T09:31:00Z" in page
    )
    row = re.search(r"<tr><td>student1-g1</td>.*?</tr>", page).group()
    assert row.split("</td>")[-3].endswith(
        "<td>none"
    )  # the usage cell of a file that is not a valid reading
    assert (
        "12.5%" not in rigs["stand_in"].get("/agents").text
        and "usage, 5-hour" not in rigs["stand_in"].get("/agents").text
    )


def test_the_agents_page_shows_the_student_count_and_how_to_change_it_but_has_no_form_for_it(
    tmp_path,
):
    for who in ("professor", "stand_in"):
        rig = Rig(tmp_path / who, who)
        assert rig.login().status_code == 303
        records = rig.control.sessions.load()[0]
        records |= {
            n: SimpleNamespace(state="running", stop_reason=None)
            for n in ("student1-g2", "student2-g1")
        }  # a successor keeps its slot
        page = rig.get("/agents").text
        assert "2 student slots" in page and "students.count" in page and "autoresearch start" in page and "reload</code> refuses it" in page  # fmt: skip
        assert (
            'action="/students_count"' not in page
            and rig.act("/students_count", count="3").status_code == 404
        )
        assert rig.control.commands == []  # nothing reached the lab manager


def test_the_agents_page_reads_no_agent_file_and_says_when_the_lab_last_read_the_usage(
    rig, monkeypatch
):
    def never(*args, **kwargs):
        raise AssertionError(
            "the Agents page opened an agent file through a reader child"
        )

    monkeypatch.setattr(
        console.rread, "Child", never
    )  # a stuck console read once made the lab's own cycle raise lab.io_stalled
    page = rig.get("/agents")
    assert page.status_code == 200 and "nothing has been read since the lab manager started" in page.text and "student1-g1" in page.text  # fmt: skip
    rig.control.last_usage = ("2026-12-14T09:31:00Z", {})
    assert "as of 2026-12-14T09:31:00Z" in rig.get("/agents").text


def test_the_digest_page_marks_read_and_disowns_items(rig):
    assert "No digest" in rig.get("/digest").text

    digest = Digest(id="D-2026-12-14", originator="lab_manager", created_at=NOW, period={"start": NOW, "end": NOW}, facts={})  # fmt: skip
    write_record(rig.lab.notebook, digest, "Digest body line.\n")
    approach = Approach.model_validate({**find_record(rig.lab.notebook, Approach, "A-001")[0].model_dump(), "id": "A-002", "originator": "professor_present"})  # fmt: skip
    write_record(rig.lab.notebook, approach, "body")
    from autoresearch.records import IdeaNote

    write_record(rig.lab.notebook, IdeaNote(id="N-0009", originator="professor_present", created_at=NOW, idea="i", belongs_to="outside", professor_words="look at the boundary"), "")  # fmt: skip
    page = rig.get("/digest").text
    assert "Digest body line." in page and "A-002" in page
    assert (
        "N-0009, from your words: <q>look at the boundary</q>" in page
    )  # the sentence it quotes
    assert rig.act("/digest_read", digest="D-2026-12-14").status_code == 200
    assert rig.decisions("digest_read")[0].target == "D-2026-12-14"
    assert (
        "(marked read by professor at " in rig.get("/digest").text
    )  # D-286: the page says it after a reload
    assert (
        rig.act("/disown", item="A-001").status_code == 404
    )  # not made from his words
    assert rig.act("/disown", item="A-002").status_code == 200
    assert rig.decisions("originator_disowned")[0].target == "A-002" and "A-002" not in rig.get("/digest").text  # fmt: skip


def test_a_digest_marked_read_says_so_and_only_a_decision_that_names_it_marks_it(rig):
    """D-286: the POST answers ``<id> marked read``; a later ``/digest`` shows, beside that digest only, the writer and time of the newest decision naming it; one that names a memo marks no digest."""
    for ident in ("D-2026-12-14", "D-2026-12-15"):
        write_record(rig.lab.notebook, Digest(id=ident, originator="lab_manager", created_at=NOW, period={"start": NOW, "end": NOW}, facts={}), f"Body of {ident}.\n")  # fmt: skip
    append_decision(
        rig.lab.decisions, kind="digest_read", by="stand_in", target="N-0001"
    )  # as ``/memo_read`` writes it for a memo
    assert "marked read by" not in rig.get("/digest").text
    append_decision(
        rig.lab.decisions, kind="digest_read", by="stand_in", target="D-2026-12-14"
    )  # older than the professor's below
    answer = rig.act("/digest_read", digest="D-2026-12-14")
    assert answer.status_code == 200 and "D-2026-12-14 marked read" in answer.text
    sections = dict(re.findall(r"<h2>(D-[0-9-]+)</h2>(.*?)(?=<h2>|$)", rig.get("/digest").text, re.DOTALL))  # fmt: skip
    assert re.search(r"\(marked read by professor at [0-9T:Z-]+\)", sections["D-2026-12-14"]) and "stand_in" not in sections["D-2026-12-14"]  # fmt: skip
    assert (
        "marked read by" not in sections["D-2026-12-15"]
        and 'value="mark read"' in sections["D-2026-12-14"]
    )  # the other digest is unmarked; the button stays


def candidate(lab, number=1, released=None):
    record = Candidate(id=f"C-P-001-{number:02d}", problem="P-001", number=number, nominated_at=NOW, level=0.01, commit="e" * 40, approach="A-001", trials=[], best_trials=[], review="placeholder", challenger_runs=["H-000123"], best_runs=["H-000124"], rounded_full_score=0.123456789)  # fmt: skip
    path = lab.tools.candidate_dir / "P-001" / f"{record.id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(record.model_dump_json())
    if released:
        append_decision(lab.decisions, kind="acceptance", by="lab_manager", target=record.id, value={"verdict": released, "rounded_full_score": 0.1})  # fmt: skip  # released already rounded to delta (trial_tools.step); the record's own 0.123456789 is not shown
    return record.id


def test_the_leaderboard_shows_rounded_scores_and_rank_only(rig):
    candidate(rig.lab, 1, "accepted")
    candidate(rig.lab, 2)
    page = rig.get("/leaderboard").text
    assert "C-P-001-01" in page and "accepted" in page and "under_evaluation" in page
    assert "0.1<" in page and "0.123456789" not in page and "H-0001" not in page


def test_the_dashboard_reads_each_score_record_once_and_always_shows_the_newest(
    rig, monkeypatch
):
    """The score records are read once for each run (outside the lab's lock, :meth:`Console.read`), kept while their folder is unchanged, and a new record shows on the next page."""
    trials = [one_trial(rig.lab, scored=False) for _ in range(3)]
    for trial, value in zip(trials, (0.25, 0.3, 0.4), strict=True):
        score(rig.lab, trial, c1=value)
        folder = rig.lab.sub.state_dir / "runs" / trial / "scores"
        for path in (folder, *folder.iterdir()):
            os.utime(
                path, ns=(10**18, 10**18)
            )  # long ago, as the live lab's records are
    reads, real = [], Path.read_text
    monkeypatch.setattr(
        Path,
        "read_text",
        lambda self, *a, **k: reads.append(self) or real(self, *a, **k),
    )
    scores_read = lambda: [p for p in reads if "scores" in p.parts]  # noqa: E731
    assert "lowest 0.25" in rig.get("/").text
    assert sorted(scores_read()) == sorted(rig.lab.sub.state_dir / "runs" / t / "scores" / "v1.json" for t in trials)  # once each, though the page asks twice for each run  # fmt: skip
    reads.clear()
    assert (
        "lowest 0.25" in rig.get("/").text
        and rig.get("/experiments").status_code == 200
    )
    assert not scores_read()  # kept: one stat for each run
    folder = (
        rig.lab.sub.state_dir / "runs" / trials[0] / "scores"
    )  # the scorer's write: a rename of a new file into the folder
    record = json.loads(real(folder / "v1.json"))
    reads.clear()
    write_durable(folder / "v2.json", json.dumps({**record, "evaluator_version": "v2", "cases": {"c1": {"rel_l2": 0.5}}, "scored_at": "2026-12-14T11:00:00Z"}))  # fmt: skip
    page = rig.get("/").text
    assert "lowest 0.3" in page and "lowest 0.25" not in page
    assert scores_read() and all(p.parent == folder for p in scores_read())  # only the changed run's folder is read again (and again while it is too new to keep)  # fmt: skip


def test_the_dashboard_after_a_form_keeps_the_outputs_figure_and_reads_each_kind_of_record_once(
    rig, monkeypatch
):
    """``/`` is also the page after ``POST /direction``: it is read the same way (review of a8c26ac, M1); one page reads each kind of notebook record once."""
    one_trial(rig.lab)
    assert "hidden outputs kept (MiB)" in rig.get("/").text
    globbed = []
    real = console.list_records.__globals__["glob_records"]
    monkeypatch.setitem(console.list_records.__globals__, "glob_records", lambda root, cls, ident_=None: globbed.append(cls) or real(root, cls, ident_))  # fmt: skip
    got = rig.act("/direction", title="Solve Poisson fast", goal="the goal")
    assert got.status_code == 200 and "hidden outputs kept (MiB)" in got.text
    globbed.clear()
    assert (
        rig.get("/").status_code == 200
        and globbed
        and max(globbed.count(cls) for cls in set(globbed)) == 1
    )


# ------------------------------------------------------------------------------ R-SHOW


def plant_evil(lab):
    """Put agent text holding every R-SHOW attack (``EVIL``) into a question, an approval, an alert, a report and an approach."""
    question(lab, EVIL)
    approval(lab, EVIL)
    write_record(lab.notebook, Alert(id="AL-0001", originator="postdoc", created_at=NOW, scope={"paths": [], "data": []}, reason=EVIL, main_commit="e" * 40), "")  # fmt: skip
    reported(lab, claim=EVIL, summary=EVIL)
    write_record(lab.notebook, Approach.model_validate({**find_record(lab.notebook, Approach, "A-001")[0].model_dump(), "id": "A-002", "originator": "professor_present", "claim": EVIL}), "b")  # fmt: skip


def assert_inert(rig):
    """Every page of ``rig``'s console shows the text of :func:`plant_evil` as inert text (R-SHOW, spec Section 7)."""
    for page in (
        "/",
        "/needs",
        "/experiments",
        "/meetings",
        "/timeline",
        "/agents",
        "/leaderboard",
        "/digest",
        "/message",
    ):
        text = rig.get(page).text
        assert "<script" not in text and "<img" not in text and "onerror=" not in text.replace("&lt;img src=x onerror", "")  # fmt: skip
        assert "‮" not in text and "\x1b" not in text, page
        assert 'href="javascript' not in text and "<a " not in text.replace("<a href=", "").split("<h1>")[1]  # fmt: skip
    text = rig.get("/needs").text
    assert "&lt;script&gt;" in text and "&lt;U+202E&gt;" in text.replace(
        "<U+202E>", "&lt;U+202E&gt;"
    )
    assert "<U+202E>" not in text  # shown as text, escaped
    assert (
        "http://e.example/p.png" in text
    )  # an image is shown as the text typed, never loaded


def test_agent_text_is_inert_on_every_page(rig):
    plant_evil(rig.lab)
    assert_inert(rig)


# ------------------------------------------------------------------ the stand-in's pages


def standin_rig(tmp_path):
    rig = Rig(tmp_path, "stand_in")
    assert rig.login().status_code == 303
    return rig


def test_the_standins_pages_hold_no_hidden_id_no_unrounded_score_and_no_ranking_key(
    tmp_path,
):
    rig = settings_rig(tmp_path)
    lab = rig.lab
    candidate(lab, 1, "accepted")
    candidate(lab, 2)
    question(lab, "Run H-000123 and L-000456 and HB-000007 again?")
    lab.sub.file_approval("postdoc", Subject(type="ranking_change", target="P-001", base="0" * 64, change={"proposal": "keys: [secret_ranking_key]"}), "see H-000999")  # fmt: skip
    approval(lab, "the H-000555 run")
    seen = ""
    for page in (
        "/",
        "/needs",
        "/experiments",
        "/experiments/A-001",
        "/experiments/P-001",
        "/meetings",
        "/timeline",
        "/agents",
        "/leaderboard",
        "/digest",
        "/message",
        "/settings",
    ):
        response = rig.get(page)
        assert response.status_code == 200, page
        seen += response.text
    assert not re.search(r"(?<![A-Z])(?:[HL]|HB)-[0-9]{6,}", seen)
    assert "0.123456789" not in seen and "0.12345" not in seen
    assert "secret_ranking_key" not in seen and "full_rounded, working_mean" not in seen
    assert "&lt;hidden&gt;" in seen and "(not shown to the stand-in)" in seen


def test_a_standin_decision_is_by_stand_in(tmp_path):
    rig = standin_rig(tmp_path)
    ident = approval(rig.lab)
    rig.act("/approval", request=ident, sha256=form_hash(rig, ident), button="approve")
    assert rig.decisions("approval")[0].by == "stand_in"
    rig.act("/message", text="hello")
    assert rig.lab.posts[-1][2]["text"] == "[stand-in] hello"


# ---------------------------------------------------------------------- test settings


GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}  # fmt: skip


def owner_commit(rig, message: str) -> None:
    """Commit the private repository's changes as the owner would by hand (CI has no git identity of its own)."""
    subprocess.run(["git", "-C", rig.lab.private, "commit", "-qam", message], check=True, env={**os.environ, **GIT_ENV})  # fmt: skip


def settings_rig(tmp_path):
    rig = standin_rig(tmp_path)
    private = rig.lab.private
    (private / "lab.yaml").write_text(yaml.safe_dump({**SUBMISSION_LAB, "ranking": {"keys": ["full_rounded"]}, "evaluation": {"overfit_gap": None}}))  # fmt: skip
    for args in (
        ["init", "-q", "-b", "main"],
        ["add", "lab.yaml"],
        ["commit", "-q", "-m", "base"],
    ):
        subprocess.run(
            ["git", "-C", private, *args], check=True, env={**os.environ, **GIT_ENV}
        )
    return rig


def lab_yaml(rig):
    return yaml.safe_load((rig.lab.private / "lab.yaml").read_text())


def test_the_settings_form_sets_its_six_keys_writes_lab_yaml_reloads_and_commits(
    tmp_path,
):
    rig = settings_rig(tmp_path)
    got = rig.act("/settings", **{"acceptance.delta": "0.2", "acceptance.alpha": "0.1", "acceptance.seeds": "6", "evaluation.overfit_gap": "0.5", "ranking.keys": "working_mean, full_rounded", "rule_text": "Accept when better."})  # fmt: skip
    assert got.status_code == 200, got.text
    raw = lab_yaml(rig)
    assert (raw["acceptance"]["delta"], raw["acceptance"]["alpha"], raw["acceptance"]["seeds"], raw["evaluation"]["overfit_gap"], raw["ranking"]["keys"]) == (0.2, 0.1, 6, 0.5, ["working_mean", "full_rounded"])  # fmt: skip
    assert rig.control.commands == [("reload", {"by": "stand_in"})]
    assert (
        rig.control.uncommitted_at_reload == ""
    )  # committed first: the reload refuses uncommitted files
    assert (
        rig.lab.private / "acceptance" / "rule.md"
    ).read_text() == "Accept when better.\n"
    log = subprocess.run(["git", "-C", rig.lab.private, "log", "--format=%s"], capture_output=True, text=True, check=True).stdout  # fmt: skip
    assert "test settings set by stand_in" in log
    status = subprocess.run(["git", "-C", rig.lab.private, "status", "--porcelain", "--", "lab.yaml", "acceptance"], capture_output=True, text=True, check=True).stdout  # fmt: skip
    assert status == ""
    assert (
        rig.decisions("config_reload") == []
    )  # the one entry is the reload's (``reload_config``, ``by`` ``stand_in``)
    assert "0.2" in rig.get("/settings").text
    assert "working_mean" not in rig.get("/settings").text and "Accept when better" not in rig.get("/settings").text  # fmt: skip


def test_the_settings_form_keeps_the_owners_comments_and_changes_only_its_lines(
    tmp_path,
):
    """The first live run (17 Dec 2026): the form rewrote lab.yaml with ``yaml.safe_dump`` and lost every comment of it."""
    rig = settings_rig(tmp_path)
    file = rig.lab.private / "lab.yaml"
    text = "# The owner's notes on this lab.\n" + file.read_text()
    lines = text.splitlines(keepends=True)
    at = next(i for i, line in enumerate(lines) if line.startswith("  delta:"))
    lines[at] = lines[at].rstrip("\n") + "   # set from the baseline's spread\n"
    file.write_text("".join(lines))
    owner_commit(rig, "comments")
    assert rig.act("/settings", **{"acceptance.delta": "0.25"}).status_code == 200
    after = file.read_text().splitlines(keepends=True)
    changed = [(x, y) for x, y in zip(lines, after, strict=True) if x != y]
    assert after[0] == "# The owner's notes on this lab.\n" and len(changed) == 1
    assert changed[0][1].startswith("  delta: 0.25") and changed[0][1].endswith(
        "# set from the baseline's spread\n"
    )
    assert lab_yaml(rig)["acceptance"]["delta"] == 0.25


@pytest.mark.parametrize("key", ["lab.phase", "acceptance.primary_score", "budget.lab_checks", "evaluation.scorer_timeout_minutes", "paths.scratch", "ranking", "csrf2"])  # fmt: skip
def test_the_settings_form_refuses_every_key_outside_its_six(tmp_path, key):
    rig = settings_rig(tmp_path)
    before = (rig.lab.private / "lab.yaml").read_text()
    assert (
        rig.act("/settings", **{"acceptance.delta": "0.2", key: "5"}).status_code == 400
    )
    assert (
        rig.lab.private / "lab.yaml"
    ).read_text() == before and rig.control.commands == []


@pytest.mark.parametrize(
    "fields",
    [
        {"acceptance.delta": "0"},
        {"acceptance.delta": "nan"},
        {"acceptance.delta": "inf"},
        {"acceptance.alpha": "1.5"},
        {"acceptance.seeds": "1"},
        {"acceptance.seeds": "2.5"},
        {"evaluation.overfit_gap": "-1"},
        {"ranking.keys": "secret"},
        {"ranking.keys": ","},
        {},
    ],
)
def test_the_settings_form_refuses_invalid_values(tmp_path, fields):
    rig = settings_rig(tmp_path)
    before = (rig.lab.private / "lab.yaml").read_text()
    got = rig.act("/settings", **fields)
    assert got.status_code == 400 and "bad request" not in got.text  # says why
    assert (rig.lab.private / "lab.yaml").read_text() == before and rig.decisions(
        "config_reload"
    ) == []


def test_a_settings_refusal_names_the_field_and_what_it_takes(tmp_path):
    """The stand-in's first run (18 Dec 2026) saw only "bad request" for an unknown ranking key."""
    rig = settings_rig(tmp_path)
    got = rig.act("/settings", **{"ranking.keys": "rel_l2"})
    assert got.status_code == 400 and "ranking.keys.0" in got.text
    assert all(k in got.text for k in ("full_rounded", "working_mean", "nominated_at"))
    assert (
        "acceptance.alpha" in rig.act("/settings", **{"acceptance.alpha": "1.5"}).text
    )


def test_the_settings_form_is_refused_while_a_candidate_has_no_verdict(tmp_path):
    rig = settings_rig(tmp_path)
    candidate(rig.lab, 1)
    before = (rig.lab.private / "lab.yaml").read_text()
    got = rig.act("/settings", **{"acceptance.delta": "0.2"})
    assert got.status_code == 409 and "C-P-001-01" in got.text
    assert (
        rig.lab.private / "lab.yaml"
    ).read_text() == before and rig.control.commands == []
    append_decision(rig.lab.decisions, kind="acceptance", by="lab_manager", target="C-P-001-01", value={"verdict": "rejected", "rounded_full_score": 0.1})  # fmt: skip
    assert rig.act("/settings", **{"acceptance.delta": "0.2"}).status_code == 200


def test_a_reload_that_refuses_puts_lab_yaml_back(tmp_path):
    rig = settings_rig(tmp_path)
    before = (rig.lab.private / "lab.yaml").read_text()
    rig.control.reload_answer = {
        "ok": False,
        "reason": "only agents, lab_manager and usage can change",
    }
    got = rig.act("/settings", **{"acceptance.delta": "0.2", "rule_text": "x"})
    assert got.status_code == 409 and "not applied" in got.text
    assert (rig.lab.private / "lab.yaml").read_text() == before
    assert (
        not (rig.lab.private / "acceptance" / "rule.md").exists()
        and rig.decisions("config_reload") == []
    )

    def git(*a):
        return subprocess.run(
            ["git", "-C", rig.lab.private, *a],
            capture_output=True,
            text=True,
            check=True,
        ).stdout

    assert (
        git("status", "--porcelain", "--", "lab.yaml", "acceptance") == ""
    )  # clean again, by a second commit
    assert (
        git("log", "--format=%s").splitlines()[0]
        == "test settings of stand_in not applied: restored"
    )
    assert "rule.md" not in git("ls-files")


def git_out(rig, *args):
    return subprocess.run(["git", "-C", rig.lab.private, *args], capture_output=True, text=True, check=True).stdout  # fmt: skip


@pytest.mark.parametrize(
    "kind", ["a sentence (ValueError)", "detail (any other error)"]
)
def test_a_refused_reload_shows_the_standin_neither_the_private_repositorys_path_nor_the_names_of_its_files(tmp_path, caplog, kind):  # fmt: skip
    """D-286: ``check_config_repos`` names the private repository and the first lines of ``git status``; a file of planted methods would give itself away."""
    rig = settings_rig(tmp_path)
    (rig.lab.private / "methods").mkdir()
    (rig.lab.private / "methods" / "planted.yaml").write_text("x: 1\n")
    text = f"{rig.lab.private} has uncommitted changes; commit them before the lab starts:\n{git_out(rig, 'status', '--porcelain', '--untracked-files=all', '--', 'methods')}"  # fmt: skip
    rig.control.reload_answer = {"ok": False, "reason": text} if kind.startswith("a sentence") else {"ok": False, "reason": "the command failed (RuntimeError); the lab manager's log has the error", "detail": f"RuntimeError: {text}"}  # fmt: skip
    got = rig.act("/settings", **{"acceptance.delta": "0.2"})
    assert got.status_code == 409 and "not applied: the lab manager refused the new settings; its log has why" in got.text  # fmt: skip
    assert "planted.yaml" not in got.text and str(rig.lab.private) not in got.text and "methods" not in got.text  # fmt: skip
    if kind.startswith(
        "a sentence"
    ):  # the console logs the text of a ``ValueError``; ``Control.command`` logged any other error (the fake control does not)
        assert "planted.yaml" in caplog.text and str(rig.lab.private) in caplog.text
    assert (
        git_out(rig, "status", "--porcelain", "--", "lab.yaml") == ""
    )  # the files are put back, as before


def test_a_lab_yaml_that_does_not_parse_shows_the_standin_no_quoted_line(
    tmp_path, caplog
):
    """D-286: ruamel's error quotes the line of the file, and here the file holds a key twice."""
    rig = settings_rig(tmp_path)
    file = rig.lab.private / "lab.yaml"
    file.write_text(file.read_text() + "SECRET-LINE: 1\nSECRET-LINE: 2\n")
    owner_commit(rig, "a key twice")
    got = rig.act("/settings", **{"acceptance.delta": "0.2"})
    assert got.status_code == 409 and "not applied: the lab manager refused the new settings; its log has why" in got.text  # fmt: skip
    assert "SECRET-LINE" not in got.text and "SECRET-LINE" in caplog.text
    assert rig.control.commands == []


def test_a_page_that_lists_a_record_that_fails_to_load_shows_its_field_and_not_its_values(
    tmp_path,
):
    """D-286: ``read_record``'s error reaches ``Console.handle`` as a ``ValueError``; it must not quote the file."""
    rig = standin_rig(tmp_path)
    folder = rig.lab.sub.notebook / "questions"
    folder.mkdir(exist_ok=True)
    (folder / "Q-0099.md").write_text("---\nid: Q-0099\nkind: question\noriginator: postdoc\ncreated_at: '2026-12-14T10:00:00Z'\ntext: t\nsurprise: MARKER-SECRET\n---\n")  # fmt: skip
    got = rig.get("/needs")
    assert got.status_code == 400 and "surprise" in got.text and "MARKER-SECRET" not in got.text  # fmt: skip


@pytest.mark.parametrize("who", ["professor", "stand_in"])
def test_no_page_shows_the_detail_of_a_refused_command(tmp_path, who):
    """D-286: ``detail`` is for the owner's command line; the buttons of both consoles show ``reason`` only."""
    rig = Rig(tmp_path, who)
    assert rig.login().status_code == 303
    rig.control.command = lambda name, args: {"ok": False, "reason": "the command failed (OSError); the lab manager's log has the error", "detail": "OSError: /secret/private/secrets/token: denied"}  # fmt: skip
    for path, fields in (
        ("/agent", {"agent": "student1-g1", "button": "resume"}),
        ("/away", {"button": "off"}),
    ):
        got = rig.act(path, **fields)
        assert got.status_code == 409 and "the command failed (OSError)" in got.text and "/secret/" not in got.text and "denied" not in got.text  # fmt: skip


# ----------------------------------------------------------------------------- relay


@pytest.fixture
def fake_tmux(tmp_path, monkeypatch):
    """A ``tmux`` that records its arguments (one JSON line per call) and prints ``screen.txt`` for ``capture-pane``."""
    folder = tmp_path / "fakebin"
    folder.mkdir()
    program = folder / "tmux"
    program.write_text(f"""#!{shutil.which("python3") or "/usr/bin/python3"}
import json, sys
open({str(tmp_path / "tmux.log")!r}, 'a').write(json.dumps(sys.argv[1:]) + '\\n')
if 'capture-pane' in sys.argv:
    sys.stdout.write(open({str(tmp_path / "screen.txt")!r}).read())
sys.exit(int(open({str(tmp_path / "rc")!r}).read()) if 'send-keys' in sys.argv else 0)
""")
    program.chmod(0o755)
    (tmp_path / "rc").write_text("0")
    monkeypatch.setenv("PATH", f"{folder}:{os.environ['PATH']}")
    return SimpleNamespace(calls=lambda: [json.loads(x) for x in (tmp_path / "tmux.log").read_text().splitlines()] if (tmp_path / "tmux.log").exists() else [], screen=tmp_path / "screen.txt", rc=tmp_path / "rc")  # fmt: skip


def relay(tmp_path):
    lab = make_phase1(tmp_path)
    sockets = tmp_path / "sockets"
    sockets.mkdir()
    return lab, TestClient(relay_app(lab.private, sockets, lab.sub.events)), sockets


def test_the_relay_types_printable_text_into_the_postdocs_session_and_logs_it(
    tmp_path, fake_tmux
):
    lab, client, sockets = relay(tmp_path)
    got = client.post(
        "/send", json={"text": "  Please start the baseline run -- now. Ünïcode ok"}
    )
    assert got.status_code == 200 and got.json()["ok"] is True
    target = f"={lab.private.name}--postdoc:"
    assert fake_tmux.calls() == [
        ["-S", f"{sockets}/tmux.sock", "send-keys", "-l", "-t", target, "--", "  Please start the baseline run -- now. Ünïcode ok"],
        ["-S", f"{sockets}/tmux.sock", "send-keys", "-t", target, "Enter"],
    ]  # fmt: skip
    [event] = [e for e in read_jsonl(lab.sub.events.path) if e["event"] == "relay.sent"]
    assert (
        event["data"]["text"].startswith("  Please")
        and "Please" not in event["summary"]
    )


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "line\nbreak",
        "tab\there",
        "esc\x1b[31m",
        "bell\x07",
        "nul\x00",
        "bidi‮",
        "zero​width",
        "!ls",
        "  !ls",
        "/clear",
        "   /compact",
        "# remember this",
        "  #x",
        "x" * 2001,
        5,
        None,
        ["a"],
    ],
)
def test_the_relay_refuses_control_characters_a_leading_bang_slash_or_hash_and_long_text(
    tmp_path, fake_tmux, text
):
    lab, client, _ = relay(tmp_path)
    assert client.post("/send", json={"text": text}).status_code == 400
    assert fake_tmux.calls() == [] and not [e for e in read_jsonl(lab.sub.events.path) if e["event"] == "relay.sent"]  # fmt: skip


def test_the_relay_accepts_2000_characters_and_text_that_only_contains_a_bang_or_slash(
    tmp_path, fake_tmux
):
    _, client, _ = relay(tmp_path)
    for text in ("x" * 2000, "go! then /clear later", "a/b", "issue #5"):
        assert client.post("/send", json={"text": text}).status_code == 200, text
    assert client.post("/send", content=b"not json").status_code == 400
    assert client.post("/send", json={"other": 1}).status_code == 400
    assert (
        client.get("/send").status_code == 405
        and client.post("/screen").status_code == 405
    )


def test_the_relay_keeps_a_final_semicolon_from_ending_the_tmux_command(
    tmp_path, fake_tmux
):
    _, client, _ = relay(tmp_path)
    for text in ("done;", ";", "a\\;"):
        assert client.post("/send", json={"text": text}).status_code == 200
    sent = [c[c.index("--") + 1] for c in fake_tmux.calls() if "-l" in c]
    assert sent == [
        "done\\;",
        "\\;",
        "a\\\\;",
    ]  # tmux 3.3a turns ``\;`` at the end of an argument into ``;``


@pytest.mark.skipif(shutil.which("tmux") is None, reason="needs a real tmux")
def test_the_relay_reaches_a_real_tmux_pane_with_the_text_unchanged(tmp_path):
    lab = make_phase1(tmp_path)
    sockets = tmp_path / "s"
    sockets.mkdir()
    out = tmp_path / "out.txt"
    subprocess.run(["tmux", "-S", f"{sockets}/tmux.sock", "new-session", "-d", "-s", f"{lab.private.name}--postdoc", f"cat > {out}"], check=True)  # fmt: skip
    try:
        client = TestClient(relay_app(lab.private, sockets, lab.sub.events))
        texts = ["plain words", "ends with semicolon;", "back\\;", "-x -y", "a;b"]
        for text in texts:
            assert client.post("/send", json={"text": text}).status_code == 200
        deadline = time.time() + 30
        while time.time() < deadline and len(
            out.read_text().splitlines() if out.exists() else []
        ) < len(texts):  # the pane's shell makes the file
            time.sleep(0.05)
        assert out.read_text().splitlines() == texts
    finally:
        subprocess.run(
            ["tmux", "-S", f"{sockets}/tmux.sock", "kill-server"], check=False
        )


def test_the_relay_reports_a_missing_session_and_reads_the_screen_without_controls(
    tmp_path, fake_tmux
):
    lab, client, _ = relay(tmp_path)
    fake_tmux.screen.write_text("hello \x1b[31mred\x1b[0m‮\nsecond\x07 line\n")
    got = client.get("/screen")
    assert (
        got.status_code == 200
        and got.json()["screen"] == "hello [31mred[0m<U+202E>\nsecond line\n"
    )
    fake_tmux.rc.write_text("1")
    assert client.post("/send", json={"text": "hi"}).status_code == 502
    assert not [
        e for e in read_jsonl(lab.sub.events.path) if e["event"] == "relay.sent"
    ]


# ----------------------------------------------------------------------- the commands


def test_console_password_writes_a_mode_600_hash_and_the_key_and_a_login_works(
    tmp_path, monkeypatch
):
    private = tmp_path / "private" / "lab"
    private.mkdir(parents=True)
    answers = iter([PASSWORD, PASSWORD])
    monkeypatch.setattr(console.getpass, "getpass", lambda prompt: next(answers))
    main(["console-password", str(private)])
    for name in ("console_password.scrypt", "console_key"):
        assert stat.S_IMODE((private / "secrets" / name).stat().st_mode) == 0o600
    assert password_ok(
        PASSWORD, (private / "secrets" / "console_password.scrypt").read_text()
    )
    key = (private / "secrets" / "console_key").read_text()
    assert len(bytes.fromhex(key.strip())) == 32 and console_key(private / "secrets") == bytes.fromhex(key.strip())  # fmt: skip


@pytest.mark.parametrize(
    "answers", [["a long enough pw", "another long pw!!"], ["short", "short"]]
)
def test_console_password_refuses_two_different_or_a_short_password(
    tmp_path, monkeypatch, answers
):
    private = tmp_path / "lab"
    private.mkdir()
    it = iter(answers)
    monkeypatch.setattr(console.getpass, "getpass", lambda prompt: next(it))
    with pytest.raises(SystemExit):
        main(["console-password", str(private)])
    assert not (private / "secrets" / "console_password.scrypt").exists()


def test_the_key_is_not_made_twice_and_a_loose_key_file_is_refused(tmp_path):
    first = console_key(tmp_path / "secrets")
    assert console_key(tmp_path / "secrets") == first
    (tmp_path / "secrets" / "console_key").chmod(0o644)
    with pytest.raises(ValueError, match="mode 600"):
        console_key(tmp_path / "secrets")


def test_the_standins_password_is_drawn_hashed_and_different_each_time(tmp_path):
    secrets_dir = tmp_path / "secrets"
    plain = draw_standin_password(secrets_dir)
    one = plain.read_text().strip()
    assert (
        draw_standin_password(secrets_dir)
        == plain
        == secrets_dir / "standin_console_password"
    )  # the file Sessions reads
    two = plain.read_text().strip()
    stored = (secrets_dir / "standin_console_password.scrypt").read_text()
    assert one != two and password_ok(two, stored) and not password_ok(one, stored) and one not in stored  # fmt: skip
    for path in (plain, secrets_dir / "standin_console_password.scrypt"):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_attach_postdoc_runs_tmux_attach_on_the_labs_socket(tmp_path, fake_tmux):
    private = tmp_path / "lab"
    (private / "state").mkdir(parents=True)
    record = {"host": socket.gethostname(), "pid": os.getpid(), "process_start": process_start(os.getpid()), "sockets": "/tmp/ar-test"}  # fmt: skip
    (private / "state" / "serve.lock").write_text(json.dumps(record))
    with pytest.raises(SystemExit) as done:
        main(["attach", str(private), "postdoc"])
    assert done.value.code == 0
    assert fake_tmux.calls() == [
        ["-S", "/tmp/ar-test/tmux.sock", "attach", "-t", "=lab--postdoc"]
    ]
    with pytest.raises(SystemExit):  # only the postdoc can be attached
        main(["attach", str(private), "student1-g1"])
    (private / "state" / "serve.lock").unlink()
    with pytest.raises(SystemExit, match="no lab of this host"):
        main(["attach", str(private), "postdoc"])


def test_every_attach_command_quoted_in_the_user_docs_names_an_agent_the_command_accepts(
    tmp_path,
):
    """Run the real check (``choices`` of ``lab_manager.main``) on each quoted command; exit code 2 is argparse's usage error."""
    quoted = [m for doc in sorted((Path(__file__).parent.parent / "docs" / "user").glob("*")) for m in re.findall(r"autoresearch attach +(\S*/\S*) +([\w-]+)", doc.read_text())]  # fmt: skip
    assert quoted
    for _, agent in quoted:
        with pytest.raises(
            SystemExit
        ) as done:  # no lab runs here, so the command ends with "no lab of this host"
            main(["attach", str(tmp_path / "lab"), agent])
        assert done.value.code != 2, agent


# -------------------------------------------------------------------------- the sockets


def test_serve_console_serves_the_professors_socket_and_in_a_standin_lab_the_two_more(
    tmp_path,
):
    lab = make_phase1(tmp_path)
    sockets = tmp_path / "s"
    sockets.mkdir(mode=0o700)
    (lab.private / "secrets").mkdir(mode=0o700)
    for name in ("console_password.scrypt", "standin_console_password.scrypt"):
        (lab.private / "secrets" / name).write_text(password_hash(PASSWORD))

    async def run(standin):
        task = asyncio.create_task(serve_console(lab.flow, FakeControl(lab), asyncio.Lock(), lab.private, sockets, standin=standin))  # fmt: skip
        wanted = [sockets / "console.sock"] + ([sockets / "standin" / "console.sock", sockets / "standin" / "postdoc.sock"] if standin else [])  # fmt: skip
        while not all(p.is_socket() for p in wanted):
            assert not task.done() or task.result()
            await asyncio.sleep(0.05)
        modes = [stat.S_IMODE(p.stat().st_mode) for p in wanted]
        async with httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=str(wanted[-1 if not standin else 1])), base_url="http://localhost") as client:  # fmt: skip
            reply = await client.get("/login")
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return modes, reply.status_code, reply.headers["content-security-policy"], [p.exists() for p in wanted]  # fmt: skip

    assert asyncio.run(run(False)) == ([0o600], 200, CONSOLE_CSP, [False])
    assert asyncio.run(run(True)) == ([0o600] * 3, 200, CONSOLE_CSP, [False] * 3)
    assert not (sockets / "standin" / "postdoc.sock").exists()
