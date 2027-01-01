"""Adversarial tests of the console (written by a reviewer with a fresh context, meant to fail).

Each test states the rule it checks and where the rule comes from. The rig, the fake ``tmux`` and
the helpers are those of ``test_console.py``.
"""

# ruff: noqa: F811  (the fixtures rig and fake_tmux are imported from test_console and named as arguments)

from __future__ import annotations

import asyncio
import re
import shutil
import subprocess
import time

import httpx
import pytest
from autoresearch import console
from autoresearch.durable import read_jsonl

from helpers import make_phase1
from test_console import (  # noqa: F401  (fake_tmux is a fixture)
    PASSWORD,
    Rig,
    TestClient,
    approval,
    fake_tmux,
    form_hash,
    question,
    relay,
    reported,
    rig,
    settings_rig,
)

# ------------------------------------------------------------------------------- login


def test_concurrent_wrong_logins_check_at_most_five_passwords(tmp_path, monkeypatch):
    """Spec Section 7, "Session": five failed logins in 10 minutes lock the socket.

    Logins sent at once must not all pass the lock check before the first hash is done: that
    would let a client try any number of passwords per window (and run that many 32 MiB scrypt
    hashes at once).
    """
    rig = Rig(tmp_path)
    slow = console.password_ok

    def password_ok(password, stored):
        time.sleep(0.05)  # keeps the logins in flight together
        return slow(password, stored)

    monkeypatch.setattr(console, "password_ok", password_ok)
    token = re.search(r'name="csrf" value="([0-9a-f]+)"', rig.get("/login").text).group(1)  # fmt: skip

    async def many():
        transport = httpx.ASGITransport(app=rig.console.app())
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:  # fmt: skip
            client.cookies = rig.client.cookies
            return await asyncio.gather(*(client.post("/login", data={"csrf": token, "password": f"wrong {i}"}) for i in range(12)))  # fmt: skip

    codes = sorted(r.status_code for r in asyncio.run(many()))
    assert codes.count(401) == 5 and codes.count(429) == 7, codes
    assert len(rig.events("security.console_login")) == 1


def test_a_password_file_that_others_can_read_is_refused(tmp_path):
    """Spec Section 7, "Password": the hash file is mode 600; ``agent.check_private`` is the check for every secret file the lab reads (CLAUDE.md, "Robust")."""
    rig = Rig(tmp_path)
    (rig.lab.private / "secrets" / "console_password.scrypt").chmod(0o644)
    got = rig.login()
    assert got.status_code != 303 and "session_professor" not in rig.client.cookies


def test_wrong_login_forms_do_not_count_toward_the_lockout(tmp_path):
    """Spec Section 7, "Session": only failed logins (a wrong password) count; a form without its token or with a broken body checks no password."""
    rig = Rig(tmp_path)
    for _ in range(6):
        assert (
            rig.post("/login", {"csrf": "0" * 32, "password": "x"}).status_code == 403
        )
        assert rig.post("/login", content=b"\xff\xfe=\xff").status_code in (400, 403)
    assert rig.events("security.console_login") == [] and rig.login().status_code == 303


@pytest.mark.parametrize("where", ["csrf", "cookie", "login"])
def test_a_non_ascii_token_or_cookie_is_refused_not_an_internal_error(rig, where):
    """``hmac.compare_digest`` raises ``TypeError`` for a non-ASCII ``str``; a token or cookie from the client must be refused (403 or a redirect to the login), not answered 500 with a traceback logged."""
    if where == "csrf":
        got = rig.post("/message", {"csrf": "é" * 64, "text": "hi"})
        assert got.status_code == 403
    elif where == "cookie":
        rig.client.cookies.clear()
        got = rig.get("/", headers={"cookie": b"session_professor=caf\xe9.ab"})
        assert got.status_code == 303
    else:
        fresh = Rig(rig.lab.private.parent / "fresh", lab=rig.lab)
        fresh.get("/login")
        got = fresh.post("/login", {"csrf": "é", "password": PASSWORD})
        assert got.status_code == 403
    assert rig.lab.posts == []


# ---------------------------------------------------------------- cross-site requests


def test_the_referrer_policy_lets_the_browser_send_the_consoles_own_origin(rig):
    """Fetch Standard Sec. 3.2, "append a request `Origin` header": for a POST that is not CORS, a request whose referrer policy is ``no-referrer`` sends ``Origin: null``.

    A form inherits the page's ``Referrer-Policy``, so with ``no-referrer`` every login and
    every action from a real browser would carry ``Origin: null`` and be refused by the
    cross-origin check. ``same-origin`` sends the real origin for the console's own forms and
    ``null`` (refused) for any other origin, and still sends no referrer off the console.
    """
    assert rig.get("/").headers["referrer-policy"] == "same-origin"
    assert rig.get("/login").headers["referrer-policy"] == "same-origin"


def test_the_standins_cookie_cannot_post_to_the_professors_console(tmp_path):
    """Spec Section 7, "Stand-in" (1) and design Section 3: the cookie carries its console, so the stand-in's session and CSRF token do not decide on the professor's socket."""
    professor = Rig(tmp_path)
    standin = Rig(tmp_path / "s", "stand_in", lab=professor.lab)
    assert standin.login().status_code == 303
    ident = approval(professor.lab)
    sha = form_hash(standin, ident)
    professor.client.cookies.set("session_professor", standin.client.cookies["session_stand_in"])  # fmt: skip
    got = professor.post("/approval", {"csrf": standin.csrf(), "request": ident, "sha256": sha, "button": "approve"})  # fmt: skip
    assert (
        got.status_code == 401 and professor.decisions("approval") == []
    )  # no session: the form is shown as not sent


def test_no_get_changes_state(rig):
    """A GET must not change state (spec Section 7, "Session": every POST carries the CSRF token; a GET carries none)."""
    ident = approval(rig.lab)
    q = question(rig.lab)
    posts = list(rig.lab.posts)
    for path in ("/approval", "/logout", "/answer", "/close", "/message", "/agent", "/settings", "/raise"):  # fmt: skip
        rig.get(f"{path}?request={ident}&question={q}&text=x&agent=postdoc&button=stop")
    assert rig.decisions("approval") == [] and rig.lab.posts == posts and rig.control.commands == []  # fmt: skip
    assert rig.get("/").status_code == 200  # still logged in


# ----------------------------------------------------------------- ids and stale hashes


@pytest.mark.parametrize(
    "path, fields",
    [
        ("/mark", {"report": "../../state/decisions", "sha256": "0" * 64, "button": "approve"}),
        ("/mark", {"report": "RP-*", "sha256": "0" * 64, "button": "approve"}),
        ("/close", {"question": "Q-0001/../../x"}),
        ("/digest_read", {"digest": "../decisions"}),
        ("/memo_read", {"memo": "../decisions"}),
        ("/memo_read", {"memo": "D-2026-12-14"}),
        ("/memo_read", {"memo": "MEMO-9999"}),
        ("/clear", {"alert": "AL-*", "reason": "r"}),
        ("/approval", {"request": "../AR-0001", "sha256": "0" * 64, "button": "approve"}),
        ("/mark", {"report": "Q-0001", "sha256": "0" * 64, "button": "approve"}),
    ],
)  # fmt: skip
def test_an_id_with_a_path_a_glob_or_the_wrong_kind_finds_nothing(rig, path, fields):
    """Record ids from the form are looked up only as plain ids of the right kind (``records.find_record``); nothing is written for any other text."""
    question(rig.lab)
    reported(rig.lab)
    before = len(rig.decisions("mark")) + len(rig.decisions("digest_read"))
    got = rig.act(path, **fields)
    assert got.status_code in (404, 409), got.text
    assert len(rig.decisions("mark")) + len(rig.decisions("digest_read")) == before
    assert rig.decisions("approval") == [] and rig.decisions("alert_cleared") == []


def test_a_double_submitted_approval_is_written_once(rig):
    """Spec Section 7, "Issuing an approval": a decision on a request that is already closed is refused."""
    ident = approval(rig.lab)
    fields = {"csrf": rig.csrf(), "request": ident, "sha256": form_hash(rig, ident), "button": "approve"}  # fmt: skip

    async def twice():
        transport = httpx.ASGITransport(app=rig.console.app())
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:  # fmt: skip
            client.cookies = rig.client.cookies
            return await asyncio.gather(*(client.post("/approval", data=fields) for _ in range(4)))  # fmt: skip

    codes = sorted(r.status_code for r in asyncio.run(twice()))
    assert codes == [200, 409, 409, 409] and len(rig.decisions("approval")) == 1


# ------------------------------------------------------------------- the stand-in's form


@pytest.mark.parametrize(
    "fields",
    [
        {"acceptance.delta": "0.2\nlab: {phase: 9}"},
        {"acceptance.seeds": "3\nranking: {keys: [x]}"},
        {"ranking.keys": "full_rounded\nlab:\n  phase: 9"},
        {"ranking.keys": "full_rounded, !!python/object:os.system"},
        {"acceptance.delta.extra": "0.2"},
        {"acceptance": "{delta: 0.2}"},
    ],
)
def test_the_settings_form_cannot_write_yaml_or_keys_outside_its_six(tmp_path, fields):
    """Spec Section 7, "Stand-in" (2): no other key can be set; a value is a number or a list of known ranking keys, never YAML."""
    rig = settings_rig(tmp_path)
    before = (rig.lab.private / "lab.yaml").read_text()
    assert rig.act("/settings", **fields).status_code == 400
    assert (rig.lab.private / "lab.yaml").read_text() == before and rig.control.commands == []  # fmt: skip


# ----------------------------------------------------------------------------- relay


@pytest.mark.parametrize("text", ["a\u2028b", "a\u2029b", "a\u0085b", "\ufeffhi", "a\u200db", "\u2066x\u2069", "a\rb", " \t/clear"])  # fmt: skip
def test_the_relay_refuses_line_separators_and_format_characters(tmp_path, fake_tmux, text):  # fmt: skip
    """Spec Section 7, "Stand-in" (3): printable characters only; R-SHOW lists Zl, Zp and Cf as characters that make text display differently from its bytes."""
    _, client, _ = relay(tmp_path)
    assert client.post("/send", json={"text": text}).status_code == 400
    assert fake_tmux.calls() == []


def test_the_relay_refuses_a_body_larger_than_the_consoles_limit(tmp_path, fake_tmux):
    """The relay is reached by an agent (the stand-in); it must not read an unbounded body into the lab manager's memory (the console refuses bodies over ``BODY_MAX_BYTES`` with 413)."""
    _, client, _ = relay(tmp_path)
    body = b'{"text": "' + b"x" * (console.BODY_MAX_BYTES + 1) + b'"}'
    assert client.post("/send", content=body).status_code == 413
    assert fake_tmux.calls() == []


@pytest.mark.skipif(shutil.which("tmux") is None, reason="needs a real tmux")
def test_the_relay_types_backslashes_and_semicolons_unchanged_in_a_real_pane(tmp_path):
    """Spec Section 7, "Stand-in" (3): the text is typed as written; tmux's command separator ``;`` and its ``\\;`` escape must not change or split it."""
    lab = make_phase1(tmp_path)
    sockets = tmp_path / "s"
    sockets.mkdir()
    out = tmp_path / "out.txt"
    subprocess.run(["tmux", "-S", f"{sockets}/tmux.sock", "new-session", "-d", "-s", f"{lab.private.name}--postdoc", f"cat > {out}"], check=True)  # fmt: skip
    try:
        client = TestClient(console.relay_app(lab.private, sockets, lab.sub.events))
        texts = [";;", "a\\\\;", "x \\", "kill-server ;", "-- ;", "a ; b;", "Enter"]
        for text in texts:
            assert client.post("/send", json={"text": text}).status_code == 200, text
        deadline = time.time() + 30
        while time.time() < deadline and len(out.read_text().splitlines()) < len(texts):
            time.sleep(0.05)
        assert out.read_text().splitlines() == texts
    finally:
        subprocess.run(["tmux", "-S", f"{sockets}/tmux.sock", "kill-server"], check=False)  # fmt: skip
    assert len([e for e in read_jsonl(lab.sub.events.path) if e["event"] == "relay.sent"]) == len(texts)  # fmt: skip


def test_a_secrets_folder_that_is_a_link_refuses_the_password_file(tmp_path):
    """``check_private`` with the private root refuses a ``secrets`` folder that is a link, although the hash file in it is mode 600 and a regular file."""
    rig = Rig(tmp_path)
    secrets, real = rig.lab.private / "secrets", tmp_path / "real_secrets"
    secrets.rename(real)
    secrets.symlink_to(real)
    got = rig.login()
    assert got.status_code != 303 and "session_professor" not in rig.client.cookies
