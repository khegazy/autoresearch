"""The console: the professor's pages, the stand-in's routes and the relay (Phase 1 completion, Track B).

Research-grade code. Server-rendered HTML on Unix sockets only (no TCP port anywhere, no
JavaScript, no external asset), reached from the laptop with ``ssh -L``. One class,
:class:`Console`, is one console socket; :func:`serve_console` starts the professor's
(``<sockets>/console.sock``) and, in a stand-in lab, the stand-in's
(``<sockets>/standin/console.sock``) and the relay (``<sockets>/standin/postdoc.sock``).
The rules come from interface specification Section 7 (revision 5):

1. **Login.** ``hashlib.scrypt`` (n = 2^15, r = 8, p = 1, 64-byte key, ``maxmem`` 64 MiB;
   Percival and Josefsson 2016, RFC 7914) against ``secrets/console_password.scrypt``. A
   signed session cookie (HMAC-SHA256 with ``secrets/console_key``; ``HttpOnly``,
   ``SameSite=Strict``, 12 hours). Five wrong passwords in 10 minutes lock that socket for 10
   minutes and raise ``security.console_login``; each socket counts alone.
2. **Cross-site requests.** A POST whose ``Origin`` is present and not the console's own, or
   whose ``Sec-Fetch-Site`` is not ``same-origin`` or ``none``, is refused before anything
   else (Section 7, "Session"; review R3-16). The spec refuses only ``cross-site``; refusing
   ``same-site`` as well (another port of ``localhost``) is this module's hardening. A
   ``Host`` other than ``localhost`` or ``127.0.0.1`` is refused (DNS rebinding). Every POST
   but the login carries the session's CSRF token; the login form carries a pre-session one.
3. **R-SHOW.** Every dynamic string on a page goes through :func:`autoresearch.show.show`
   (:meth:`Console.t`), and every response carries the strict Content-Security-Policy.
4. **Writers.** The console runs inside ``serve``, so each page and action runs under the
   lab's lock, like the lab tools (Section 9), except the agent buttons, which call
   :meth:`autoresearch.control.Control.command` as ``control.sock`` does.

The stand-in is an agent, so its pages are filtered by R-VIEW (Section 3.4): every hidden run
id is replaced, the proposals of approval requests that change the evaluation, the criteria or
the ranking are not shown, and the ranking keys and the rule text of the settings form are
written but never displayed. The design, the departures and what is not built are in
``docs/design/console.qmd``.
"""

from __future__ import annotations

import asyncio
import getpass
import hashlib
import hmac
import json
import logging
import math
import os
import re
import secrets
import time
from collections import Counter
from collections.abc import Callable
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx
import yaml
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Route

from autoresearch.agent import check_private, lab_name
from autoresearch.control import Control
from autoresearch.durable import JsonlLog
from autoresearch.flow_tools import BODY_MAX_CHARS, ClearAlert, FlowTools, RaiseAlert
from autoresearch.lab_tools import Refusal, run_locked
from autoresearch.pings import _HIDDEN_ID, emit
from autoresearch.proxy import serve_unix
from autoresearch.records import (
    KINDS,
    Alert,
    Digest,
    Problem,
    Question,
    Report,
    Scope,
    append_decision,
    current_mark,
    list_records,
    notebook_commit,
    read_decisions,
    record_sha256,
    write_record,
)
from autoresearch.sessions import role_of, run_tmux
from autoresearch.show import CONSOLE_CSP, show
from autoresearch.submission import Settings
from autoresearch.trial import write_durable

logger = logging.getLogger(__name__)

SESSION_S = 12 * 3600  # spec Section 7, "Session"
LOCK_FAILURES, LOCK_WINDOW_S, LOCK_S = (
    5,
    600,
    600,
)  # five failures in 10 minutes lock for 10 minutes
SCRYPT = {
    "n": 2**15,
    "r": 8,
    "p": 1,
    "dklen": 64,
    "maxmem": 64 << 20,
}  # spec Section 7, "Password"
MIN_PASSWORD_CHARS = 12  # this module's rule; the spec sets none
BODY_MAX_BYTES = 65536
RELAY_MAX_CHARS = 2000  # spec Section 7, "Relay"
HOST = re.compile(r"(?:localhost|127\.0\.0\.1)(?::[0-9]{1,5})?")
# The test settings of ``lab.yaml`` that the stand-in's form sets (spec Section 7, "Stand-in (2)") and a reload applies while
# the lab runs (``lab_manager.reload_config`` imports this tuple). The form's sixth item, the acceptance rule's text in
# ``acceptance/rule.md``, is a file of the private repository, not a ``lab.yaml`` key.
TEST_KEYS = ("acceptance.delta", "acceptance.alpha", "acceptance.seeds", "evaluation.overfit_gap", "ranking.keys")  # fmt: skip
SETTING_KEYS = (*TEST_KEYS, "rule_text")
STANDIN_HIDDEN_PROPOSALS = (
    "evaluation_change",
    "criteria_change",
    "ranking_change",
)  # subject types whose proposal may name the ranking or the evaluation
PAGES = ("/", "/agents", "/leaderboard", "/digest", "/message", "/settings")
ACTION_PAGE = {  # POST path -> the page shown after it
    "/approval": "/", "/mark": "/", "/answer": "/", "/close": "/", "/clear": "/", "/raise": "/",
    "/agent": "/agents", "/digest_read": "/digest", "/disown": "/digest", "/message": "/message",
    "/settings": "/settings",
}  # fmt: skip
NAMES = {"/": "Needs you", "/agents": "Agents", "/leaderboard": "Leaderboard", "/digest": "Digest", "/message": "Message to the postdoc", "/settings": "Test settings"}  # fmt: skip
MARKS = {"approve": "approved_by_professor", "reject": "rejected_by_professor", "send_back": "sent_back_by_professor"}  # fmt: skip
HEADERS = {  # on every response, with the Content-Security-Policy of Section 7
    "Content-Security-Policy": CONSOLE_CSP, "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store", "Referrer-Policy": "same-origin",
}  # fmt: skip  # not no-referrer: a form POST then sends ``Origin: null`` (Fetch Standard Sec. 3.2), which the cross-origin check refuses
CSS = "body{font-family:sans-serif;max-width:60em;margin:1em auto}nav a{margin-right:1em}article{border:1px solid #888;padding:.5em;margin:.5em 0}pre{white-space:pre-wrap}.err{color:#a00}.ok{color:#060}"


class Refused(Exception):  # noqa: N818
    """A request the console answers with a page and this HTTP status."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status, self.message = status, message


async def read_body(request: Request) -> bytes:
    """Return a request's body, read in chunks so that one larger than :data:`BODY_MAX_BYTES` is refused (413) before it is held whole (the console's forms and the relay)."""
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > BODY_MAX_BYTES:
            raise Refused(413, f"the body is larger than {BODY_MAX_BYTES} bytes")
    return body


# ------------------------------------------------------------------------------ secrets


def password_hash(password: str, salt: bytes | None = None) -> str:
    """Return ``<salt hex>$<key hex>``: scrypt with the parameters of spec Section 7, "Password" and a 16-byte salt."""
    salt = salt or os.urandom(16)
    return (
        f"{salt.hex()}${hashlib.scrypt(password.encode(), salt=salt, **SCRYPT).hex()}"
    )


def password_ok(password: str, stored: str) -> bool:
    """Return whether ``password`` matches a :func:`password_hash` line (constant-time comparison)."""
    salt, _, _ = stored.strip().partition("$")
    return hmac.compare_digest(
        password_hash(password, bytes.fromhex(salt)), stored.strip()
    )


def console_key(secrets_dir: Path) -> bytes:
    """Return ``secrets/console_key`` (32 random bytes as hex, mode 600), making it when absent (spec Section 7, "Session"; G15).

    Two processes that find it absent at the same moment could each make one; the later
    rename wins and sessions made with the first are refused, so the owner logs in again.
    """
    path = secrets_dir / "console_key"
    if not path.exists():
        secrets_dir.mkdir(mode=0o700, exist_ok=True)
        write_durable(path, secrets.token_hex(32) + "\n", 0o600)
    return bytes.fromhex(check_private(path).read_text().strip())


def set_password(private: Path) -> None:
    """``autoresearch console-password``: ask twice for the owner's console password and write its scrypt hash (mode 600); make ``console_key`` if absent.

    Raises
    ------
    ValueError
        If the two entries differ or the password has fewer than :data:`MIN_PASSWORD_CHARS` characters.
    """
    password = getpass.getpass("console password: ")
    if password != getpass.getpass("again: "):
        raise ValueError("the two passwords differ; nothing was written")
    if len(password) < MIN_PASSWORD_CHARS:
        raise ValueError(
            f"use at least {MIN_PASSWORD_CHARS} characters; nothing was written"
        )
    console_key(private / "secrets")
    write_durable(
        private / "secrets" / "console_password.scrypt",
        password_hash(password) + "\n",
        0o600,
    )


def draw_standin_password(secrets_dir: Path) -> Path:
    """Draw the stand-in console's password and write it twice, each mode 600: its hash as ``standin_console_password.scrypt`` (the console's check) and the plain text as ``standin_console_password``.

    ``serve`` calls this at every start, before any container is made (spec Section 7, "Stand-in"
    (1)); :class:`~autoresearch.sessions.Sessions` reads the plain file into the stand-in's env
    file, and nothing else reads it. The plain text is written first. A kill between the two
    writes leaves a pair that does not match, which no console and no container uses: the next
    start draws a new pair before the stand-in can start.

    Returns
    -------
    pathlib.Path
        The plain-text file (what ``Sessions(standin_password=...)`` takes).
    """
    password = secrets.token_urlsafe(24)
    secrets_dir.mkdir(mode=0o700, exist_ok=True)
    write_durable(
        plain := secrets_dir / "standin_console_password", password + "\n", 0o600
    )
    write_durable(secrets_dir / "standin_console_password.scrypt", password_hash(password) + "\n", 0o600)  # fmt: skip
    return plain


# ------------------------------------------------------------------------------ console


class Console:
    """One console socket: login, the Phase 1 pages and their actions (module docstring).

    Parameters
    ----------
    who : str
        ``professor`` or ``stand_in``: the ``by`` of every decision made here, the name of the
        cookies, and whether the R-VIEW filter and the settings form are on.
    flow : FlowTools
        The lab's flow tools (its submission, trial tools and ``raise_alert``).
    control : Control
        The agent buttons and the reload after a settings change.
    lock : asyncio.Lock
        The lab's lock (``run_locked``).
    private : pathlib.Path
        The lab's private repository (``secrets/``, ``lab.yaml``, ``acceptance/``, ``state/``).
    key : bytes
        ``console_key`` (:func:`console_key`).
    clock : Callable[[], float]
        Seconds since the epoch; a fake in tests.
    """

    def __init__(self, who: str, flow: FlowTools, control: Control, lock: asyncio.Lock, private: Path, key: bytes, clock: Callable[[], float] = time.time) -> None:  # fmt: skip
        if who not in ("professor", "stand_in"):
            raise ValueError(f"who is professor or stand_in, not {who!r}")
        self.who, self.standin = who, who == "stand_in"
        self.flow, self.sub, self.control, self.lock = flow, flow.sub, control, lock
        self.private, self.key, self.clock = private, key, clock
        self.password_file = private / "secrets" / ("standin_console_password.scrypt" if self.standin else "console_password.scrypt")  # fmt: skip
        self.failures: list[float] = []  # times of the recent wrong passwords
        self.locked_until = 0.0
        self.login_lock = asyncio.Lock()
        self.settings_lock = asyncio.Lock()  # one settings change at a time

    def app(self) -> Starlette:
        """Return the ASGI application: one route, so every path, method and error answers through :meth:`handle` with the same headers."""
        return Starlette(routes=[Route("/{path:path}", self.handle, methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"])])  # fmt: skip

    def t(self, value: object, markdown: bool = False) -> str:
        """Return ``value`` as HTML-safe text: R-SHOW (``show``), and for the stand-in R-VIEW (a hidden run id is replaced)."""
        text = str(value)
        if self.standin:
            text = _HIDDEN_ID.sub("<hidden>", text)
        return show(text, "html_markdown" if markdown else "html_text")

    def sign(self, value: str) -> str:
        """Return ``value.<HMAC-SHA256 hex>``."""
        return f"{value}.{hmac.new(self.key, value.encode(), 'sha256').hexdigest()}"

    def unsign(self, signed: str) -> str | None:
        """Return the value of a :meth:`sign` result, or ``None`` if its signature is wrong."""
        value = signed.rpartition(".")[0]
        return (
            value
            if hmac.compare_digest(self.sign(value).encode(), signed.encode())
            else None
        )

    def csrf(self, sid: str) -> str:
        """Return the session's CSRF token (derived from the key, so it needs no store)."""
        return hmac.new(self.key, f"csrf:{sid}".encode(), "sha256").hexdigest()

    def cookie(
        self, response: Response, name: str, value: str, max_age: int
    ) -> Response:
        """Set a cookie, always ``HttpOnly`` and ``SameSite=Strict`` (``max_age`` 0 removes it)."""
        response.set_cookie(
            f"{name}_{self.who}",
            value,
            max_age=max_age,
            path="/",
            httponly=True,
            samesite="strict",
        )
        return response

    def session(self, request: Request) -> str | None:
        """Return the session id of a valid cookie of this console, or ``None`` (absent, wrong signature, another console's, older than 12 hours)."""
        value = self.unsign(request.cookies.get(f"session_{self.who}", ""))
        if value is None:
            return None
        try:  # a value this console did not make has another shape: not a session
            who, sid, expires = value.split(":")
            return sid if who == self.who and float(expires) > self.clock() else None
        except ValueError:
            return None

    # ------------------------------------------------------------------------ requests

    async def handle(self, request: Request) -> Response:
        """Answer one request: :meth:`answer`, with its refusals shown as pages and the security headers on whatever comes back."""
        try:
            response = await self.answer(request)
        except Refused as refused:
            response = self.error(refused.status, refused.message)
        except Refusal as refusal:  # a lab rule said no
            response = self.error(409, refusal.reason)
        except (
            ValueError,
            KeyError,
        ) as error:  # bad input, including pydantic's validation errors
            response = self.error(
                400, str(error.args[0]) if error.args else "bad request"
            )
        except httpx.HTTPError as error:
            response = self.error(502, f"the lab server did not accept it: {error}")
        except Exception:
            logger.exception(
                "console request failed: %s %s", request.method, request.url.path
            )
            response = self.error(500, "internal error; see the lab manager's log")
        response.headers.update(HEADERS)
        return response

    def error(self, status: int, message: str) -> Response:
        """Return a page that says what was refused."""
        return HTMLResponse(f'<!doctype html><meta charset="utf-8"><link rel="stylesheet" href="/style.css"><p class="err">Refused ({status}): {self.t(message)}</p><p><a href="/">Back</a></p>', status)  # fmt: skip

    async def answer(self, request: Request) -> Response:
        """Check a request in the order of spec Section 7, then run it: method, cross-origin POST, Host, login, session, CSRF, page."""
        method, path, host = (
            request.method,
            request.url.path,
            request.headers.get("host", ""),
        )
        if method not in ("GET", "POST"):
            raise Refused(405, "GET and POST only")
        origin, site = (
            request.headers.get("origin"),
            request.headers.get("sec-fetch-site", "same-origin"),
        )
        if method == "POST" and ((origin is not None and origin != f"http://{host}") or site not in ("same-origin", "none")):  # fmt: skip
            raise Refused(403, "a request from another origin was refused")
        if not HOST.fullmatch(host):
            raise Refused(403, "the Host header must be localhost or 127.0.0.1")
        if path == "/style.css":
            return Response(CSS, media_type="text/css")
        form: dict[str, str] = {}
        if method == "POST":
            form = {
                k: v[-1]
                for k, v in parse_qs(
                    (await read_body(request)).decode(), keep_blank_values=True
                ).items()
            }
        if path == "/login":
            return await self.login(request, form)
        sid = self.session(request)
        if sid is None:
            return RedirectResponse("/login", 303)
        csrf = self.csrf(sid)
        if method == "POST" and not hmac.compare_digest(
            form.get("csrf", "").encode(), csrf.encode()
        ):
            raise Refused(403, "the CSRF token is missing or wrong; reload the page")
        if method == "POST" and path == "/logout":
            return self.cookie(RedirectResponse("/login", 303), "session", "", 0)
        page = path if method == "GET" else ACTION_PAGE.get(path)
        if page not in PAGES or (page == "/settings" and not self.standin):
            raise Refused(404, "no such page")
        banner = ""
        if method == "POST":
            # Not under the lab's lock: a stop may take minutes, and the settings' reload takes that lock itself.
            run = asyncio.to_thread if path == "/agent" else partial(run_locked, self.settings_lock if path == "/settings" else self.lock)  # fmt: skip
            banner = await run(self.act, path, form)
        body = await run_locked(self.lock, self.render, page, csrf)
        nav = "".join(
            f'<a href="{p}">{NAMES[p]}</a>'
            for p in PAGES
            if p != "/settings" or self.standin
        )
        logout = f'<form method="post" action="/logout"><input type="hidden" name="csrf" value="{csrf}"><button>Log out</button></form>'  # fmt: skip
        notice = f'<p class="ok">{self.t(banner)}</p>' if banner else ""
        return HTMLResponse(f'<!doctype html><meta charset="utf-8"><title>{NAMES[page]}</title><link rel="stylesheet" href="/style.css"><nav>{nav}</nav>{logout}<h1>{NAMES[page]}</h1>{notice}{body}')  # fmt: skip

    async def login(self, request: Request, form: dict[str, str]) -> Response:
        """Show the login form (with a pre-session CSRF token in a cookie and in the form), or check a login and start the session."""
        if request.method == "GET":
            token = secrets.token_hex(16)
            page = f'<!doctype html><meta charset="utf-8"><link rel="stylesheet" href="/style.css"><h1>Console ({self.who})</h1><form method="post" action="/login"><input type="hidden" name="csrf" value="{token}"><input type="password" name="password" autofocus><button>Log in</button></form>'  # fmt: skip
            return self.cookie(HTMLResponse(page), "login", self.sign(token), 600)
        token = self.unsign(request.cookies.get(f"login_{self.who}", ""))
        if token is None or not hmac.compare_digest(
            token.encode(), form.get("csrf", "").encode()
        ):
            raise Refused(403, "the login form is out of date; reload it")
        if not self.password_file.exists():
            raise Refused(503, "no password is set; run autoresearch console-password")
        # One password check at a time, so logins sent together all meet the lockout.
        async with self.login_lock:
            now = self.clock()
            if now < self.locked_until:
                raise Refused(429, f"too many wrong passwords; this socket is locked for {math.ceil(self.locked_until - now)} more seconds")  # fmt: skip
            if not await asyncio.to_thread(password_ok, form.get("password", ""), check_private(self.password_file).read_text()):  # fmt: skip
                self.failures = [t for t in self.failures if now - t < LOCK_WINDOW_S] + [now]  # fmt: skip
                if len(self.failures) >= LOCK_FAILURES:
                    self.failures, self.locked_until = [], now + LOCK_S
                    emit(self.sub.events, "security.console_login", self.who, f"the {self.who} console was locked after {LOCK_FAILURES} wrong passwords", data={"socket": self.who})  # fmt: skip
                raise Refused(401, "wrong password")
        self.failures = []
        value = self.sign(f"{self.who}:{secrets.token_hex(16)}:{now + SESSION_S}")
        return self.cookie(
            self.cookie(RedirectResponse("/", 303), "session", value, SESSION_S),
            "login",
            "",
            0,
        )

    # --------------------------------------------------------------------------- pages

    def render(self, page: str, csrf: str) -> str:
        """Return the body of one page (call under the lab's lock). Every dynamic string passes :meth:`t`."""
        sub, t = self.sub, self.t
        decisions = read_decisions(sub.decisions.path)

        def form(action: str, hidden: dict[str, str] | None = None, inputs: str = "", buttons: tuple[str, ...] = ("OK",)) -> str:  # fmt: skip
            fields = "".join(f'<input type="hidden" name="{k}" value="{t(v)}">' for k, v in {"csrf": csrf, **(hidden or {})}.items())  # fmt: skip
            return f'<form method="post" action="{action}">{fields}{inputs}' + "".join(f'<button name="button" value="{b}">{b}</button>' for b in buttons) + "</form>"  # fmt: skip

        reason = '<p><textarea name="reason" rows="2" cols="60" placeholder="reason (required to reject or send back)"></textarea></p>'  # fmt: skip
        out: list[str] = []
        if page == "/":
            out.append("<h2>Approvals</h2>")
            for request, decided in sub.approvals():
                if decided is None:
                    s = request.subject
                    change = "(not shown to the stand-in)" if self.standin and s.type in STANDIN_HIDDEN_PROPOSALS else json.dumps(s.change, indent=1, sort_keys=True)  # fmt: skip
                    out.append(f"<article><h3>{t(request.id)}: {t(s.type)} {t(s.target)}, asked by {t(request.requested_by)}</h3><pre>{t(change)}</pre>{t(request.note, True)}<p>request hash <code>{t(request.sha256)}</code></p>{form('/approval', {'request': request.id, 'sha256': request.sha256}, reason, ('approve', 'reject', 'send_back'))}</article>")  # fmt: skip
            out.append("<h2>Questions</h2>")
            for q in (
                q for q in list_records(sub.notebook, Question) if q.status != "closed"
            ):
                answer = '<p><textarea name="text" rows="3" cols="60"></textarea></p>'
                out.append(f"<article><h3>{t(q.id)} ({t(q.status)})</h3>{t(q.text, True)}{form('/answer', {'question': q.id}, answer, ('answer',))}{form('/close', {'question': q.id}, '', ('close',))}</article>")  # fmt: skip
            out.append("<h2>Alerts</h2>")
            cleared = {d.target for d in decisions if d.kind == "alert_cleared"}
            for a in (
                a for a in list_records(sub.notebook, Alert) if a.id not in cleared
            ):
                out.append(f"<article><h3>{t(a.id)}</h3>{t(a.reason, True)}<pre>{t(a.scope.model_dump_json(indent=1))}</pre>{form('/clear', {'alert': a.id}, reason, ('clear',))}</article>")  # fmt: skip
            raising = '<p><textarea name="paths" rows="2" cols="60" placeholder="file patterns, one per line"></textarea></p><p><textarea name="data" rows="2" cols="60" placeholder="data paths, one per line"></textarea></p><p><textarea name="reason" rows="2" cols="60" placeholder="reason"></textarea></p>'  # fmt: skip
            out += ["<h3>Raise an alert</h3>", form("/raise", None, raising, ("raise",)), "<h2>Reports awaiting your mark</h2>"]  # fmt: skip
            for r in (r for r in list_records(sub.notebook, Report) if getattr(current_mark(decisions, r.id), "value", None) == "accepted_by_postdoc"):  # fmt: skip
                _, body = sub.find(Report, r.id)
                out.append(f"<article><h3>{t(r.id)} ({t(r.stage)}, proposed verdict {t(r.proposed_verdict)}) on {t(r.problem)}</h3>{t(r.claim, True)}{t(r.summary, True)}<p>record hash <code>{t(record_sha256(r, body))}</code></p>{form('/mark', {'report': r.id, 'sha256': record_sha256(r, body)}, reason, ('approve', 'reject', 'send_back'))}</article>")  # fmt: skip
        elif page == "/agents":
            records, _ = self.control.sessions.load()
            last: dict[str, str] = {}
            refusals: dict[str, Counter[str]] = {}
            log = self.control.state / "proxy" / "requests.jsonl"
            for line in log.read_text().splitlines() if log.exists() else ():
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                last[entry["agent"]] = entry["at"]
                if entry.get("refused_rule"):
                    refusals.setdefault(entry["agent"], Counter())[
                        entry["refused_rule"]
                    ] += 1
            out.append("<table><tr><th>agent</th><th>role</th><th>state</th><th>last activity</th><th>refusals (counts only)</th><th></th></tr>")  # fmt: skip
            for agent, r in records.items():
                counts = (
                    ", ".join(
                        f"{k} {n}" for k, n in sorted(refusals.get(agent, {}).items())
                    )
                    or "none"
                )
                buttons = ("pause", "stop", "resume") + (
                    ("replace",) if role_of(agent) == "student" else ()
                )
                out.append(f"<tr><td>{t(agent)}</td><td>{t(role_of(agent))}</td><td>{t(r.state)} {t(r.stop_reason or '')}</td><td>{t(last.get(agent, 'none'))}</td><td>{t(counts)}</td><td>{form('/agent', {'agent': agent}, '', buttons)}</td></tr>")  # fmt: skip
            out.append("</table>")
        elif page == "/leaderboard":
            for p in list_records(sub.notebook, Problem):
                out.append(f"<h2>{t(p.id)}</h2><table><tr><th>rank</th><th>candidate</th><th>approach</th><th>status</th><th>full score (rounded to delta)</th><th>working mean</th></tr>")  # fmt: skip
                out += [f"<tr><td>{t(r['rank'])}</td><td>{t(r['candidate'])}</td><td>{t(r['approach'])}</td><td>{t(r['status'])}</td><td>{t(r['full_rounded'])}</td><td>{t(r['working_mean'])}</td></tr>" for r in self.flow.trials.ranked(p.id)]  # fmt: skip
                out.append("</table>")
        elif page == "/digest":
            digests = list_records(sub.notebook, Digest)
            if digests:
                latest = digests[-1]  # the records' own order (``list_records``)
                commentary = sub.notebook / "digests" / f"{latest.id}.commentary.md"
                out.append(f"<h2>{t(latest.id)}</h2>{t(sub.find(Digest, latest.id)[1], True)}{t(commentary.read_text(), True) if commentary.exists() else ''}{form('/digest_read', {'digest': latest.id}, '', ('mark read',))}")  # fmt: skip
            else:
                out.append("<p>No digest has been written yet.</p>")
            disowned = {d.target for d in decisions if d.kind == "originator_disowned"}
            out.append("<h2>Items the postdoc made from your words</h2>")
            for r in (r for cls in KINDS.values() for r in list_records(sub.notebook, cls) if r.originator == "professor_present" and r.id not in disowned):  # fmt: skip
                out.append(f"<article>{t(r.kind)} {t(r.id)}{form('/disown', {'item': r.id}, '', ('not mine',))}</article>")  # fmt: skip
        elif page == "/message":
            box = '<p><textarea name="text" rows="4" cols="60"></textarea></p>'
            out.append(f"<p>Sent as the lab manager in the thread with the postdoc. The postdoc answers by asking a question that links it.</p>{form('/message', None, box, ('send',))}")  # fmt: skip
        else:  # /settings, the stand-in's only
            raw = yaml.safe_load((self.private / "lab.yaml").read_text())
            shown = {
                k: raw.get(k.partition(".")[0], {}).get(k.partition(".")[2])
                for k in SETTING_KEYS[:4]
            }
            fields = "".join(f'<p><label>{k} (now {t(shown[k])}) <input name="{k}"></label></p>' for k in SETTING_KEYS[:4])  # fmt: skip
            fields += '<p><label>ranking.keys, comma-separated (written, never shown) <input name="ranking.keys"></label></p><p><textarea name="rule_text" rows="8" cols="60" placeholder="acceptance rule text (written, never shown)"></textarea></p>'  # fmt: skip
            out.append(f"<p>A blank field is left as it is. The form is refused while a candidate has no verdict.</p>{form('/settings', None, fields, ('set',))}")  # fmt: skip
        return "".join(out)

    # -------------------------------------------------------------------------- actions

    def post(self, text: str, thread: int | None = None) -> int:
        """Post ``text`` as ``lab_manager`` (spec Section 6, "Messages the lab writes"), prefixed ``[professor]`` or ``[stand-in]``; return the thread id.

        With no ``thread`` a private thread with the postdoc is made.
        """
        sessions = self.control.sessions
        text = f"[{'stand-in' if self.standin else 'professor'}] {text}"
        if len(text) > self.sub.lab.communication.message_max_chars:
            raise Refused(
                400,
                f"a message is at most {self.sub.lab.communication.message_max_chars} characters",
            )
        headers = {"X-Agent-Id": sessions.lab_manager_api_id()}
        if thread is None:
            body = {"title": "professor and postdoc", "text": text, "visibility": "private", "members": [sessions.read_record("postdoc").lab_api_agent_id]}  # fmt: skip
            reply = sessions.api.post("/api/v1/threads", json=body, headers=headers)
        else:
            reply = sessions.api.post(
                "/api/v1/messages",
                json={"thread_id": thread, "text": text},
                headers=headers,
            )
        reply.raise_for_status()
        return reply.json()["thread"]["id"] if thread is None else thread

    def act(self, path: str, form: dict[str, str]) -> str:
        """Run one POST action and return the notice to show (call under the lab's lock, except ``/agent``).

        Raises
        ------
        Refused
            For a stale hash, a request that is already closed, a missing field or an action the
            lab's rules do not allow.
        """
        sub, who, button = self.sub, self.who, form.get("button", "")

        def need(name: str) -> str:
            if not form.get(name, "").strip():
                raise Refused(400, f"{name} is needed")
            return form[name].strip()

        reason = form.get("reason", "").strip() or None
        if path == "/approval":
            found = {r.id: (r, d) for r, d in sub.approvals()}
            request, decided = found.get(need("request"), (None, None))
            if request is None or decided is not None:
                raise Refused(409, "no such open request; it may be decided already")
            if self.standin and request.subject.type in STANDIN_HIDDEN_PROPOSALS:
                raise Refused(403, f"the stand-in may not decide a {request.subject.type} request: its proposal is not shown to the stand-in; the owner decides it")  # fmt: skip
            if (
                need("sha256") != request.sha256
            ):  # spec Section 7, "Issuing an approval"
                raise Refused(
                    409,
                    f"{request.id} changed after this page was drawn; reload it and look again",
                )
            if button not in ("approve", "reject", "send_back"):
                raise Refused(400, "approve, reject or send_back")
            append_decision(sub.decisions, kind="approval", by=who, target=request.id, value=button, reason=reason, request_sha256=request.sha256)  # fmt: skip
            emit(sub.events, "approval.decided", request.id, f"{request.id} was decided: {button}" + (f" ({reason})" if reason else ""), data={"agent": request.requested_by, "value": button})  # fmt: skip
            return f"{request.id}: {button}"
        if path == "/mark":
            report, body = sub.find(Report, need("report"))
            if (
                getattr(
                    current_mark(read_decisions(sub.decisions.path), report.id),
                    "value",
                    None,
                )
                != "accepted_by_postdoc"
            ):
                raise Refused(409, f"{report.id} is not waiting for a mark")
            if need("sha256") != record_sha256(
                report, body
            ):  # spec Section 3.2, "Approval marks"
                raise Refused(
                    409,
                    f"{report.id} changed after this page was drawn; reload it and look again",
                )
            if button not in MARKS:
                raise Refused(400, "approve, reject or send_back")
            append_decision(sub.decisions, kind="mark", by=who, target=report.id, value=MARKS[button], reason=reason, record_sha256=record_sha256(report, body))  # fmt: skip
            emit(sub.events, "report.marked", report.id, f"{report.id} was marked {MARKS[button]}", data={"agent": report.originator})  # fmt: skip
            return f"{report.id}: {MARKS[button]}"
        if path in ("/answer", "/close"):
            question, body = sub.find(Question, need("question"))
            if path == "/answer":
                if question.thread_id is None:
                    raise Refused(409, f"{question.id} has no thread to answer in")
                self.post(need("text"), int(question.thread_id))
                emit(sub.events, "question.answered", question.id, f"the professor answered {question.id}", data={"agent": question.originator})  # fmt: skip
            write_record(sub.notebook, question.model_copy(update={"status": "answered" if path == "/answer" else "closed"}), body)  # fmt: skip
            return f"{question.id}: {'answered' if path == '/answer' else 'closed'}"
        if (
            path == "/clear"
        ):  # clear_alert needs only ``lab_id`` of its caller, which is the decision's ``by`` (``professor`` or ``stand_in``)
            made = self.flow.clear_alert(SimpleNamespace(lab_id=who), ClearAlert(alert=sub.find(Alert, need("alert"))[0].id, reason=need("reason")))  # fmt: skip
            return f"{made['alert']} cleared"
        if path == "/raise":

            def lines(name: str) -> list[str]:
                return [x.strip() for x in form.get(name, "").splitlines() if x.strip()]

            # raise_alert needs only ``lab_id`` of its caller, which becomes the originator (``professor`` or ``stand_in``).
            made = self.flow.raise_alert(SimpleNamespace(lab_id=who), RaiseAlert(scope=Scope(paths=lines("paths"), data=lines("data")), reason=need("reason")))  # fmt: skip
            return f"{made['alert']} raised"
        if path == "/agent":
            if button not in ("pause", "stop", "resume", "replace"):
                raise Refusal(
                    "invalid", "the buttons are pause, stop, resume and replace"
                )
            answer = self.control.command(button, {"agent": need("agent")})
            if not answer["ok"]:
                raise Refused(409, answer["reason"])
            return answer["reason"]
        if path == "/digest_read":
            digest, _ = sub.find(Digest, need("digest"))
            append_decision(sub.decisions, kind="digest_read", by=who, target=digest.id)
            return f"{digest.id} marked read"
        if path == "/disown":
            item = need("item")
            if not any(r.id == item and r.originator == "professor_present" for cls in KINDS.values() for r in list_records(sub.notebook, cls)):  # fmt: skip
                raise Refused(404, f"{item} is not an item made from your words")
            append_decision(
                sub.decisions, kind="originator_disowned", by=who, target=item
            )
            return f"{item} is now counted as the postdoc's"
        if (
            path == "/message"
        ):  # the thread id is kept in state/professor_thread.json (spec Section 1.2; the format is this module's)
            file = self.private / "state" / "professor_thread.json"
            thread = (
                json.loads(file.read_text())["thread_id"] if file.exists() else None
            )
            made = self.post(need("text"), thread)
            if thread is None:
                write_durable(file, json.dumps({"thread_id": made}) + "\n", 0o600)
            return "sent"
        return self.settings(form)  # /settings

    def settings(self, form: dict[str, str]) -> str:
        """Set the stand-in's test settings: validate, write ``lab.yaml``, commit, reload (spec Section 7, "Stand-in" (2)).

        Refused for a key outside :data:`SETTING_KEYS` and while any candidate has no verdict
        (Q-TEST-3 (a): a candidate must be judged under the rule it was nominated under). The
        reload refuses files that are not committed, so the commit comes first; if the reload
        refuses, the files are put back by a second commit. A kill between the steps leaves the
        next start with a repository that has uncommitted files (it refuses to start, naming them,
        ``check_config_repos``) or with the new settings committed (it starts with them). The
        decision log's ``config_reload`` entry is written by the reload (``by`` ``stand_in``), with
        key names and commits only, because the notebook is readable by every agent and
        ``ranking.keys`` must not be.
        """
        if extra := set(form) - {"csrf", "button", *SETTING_KEYS}:
            raise Refused(
                400,
                f"the form sets only {', '.join(SETTING_KEYS)}; not {sorted(extra)[0]!r}",
            )
        released = {
            d.target
            for d in read_decisions(self.sub.decisions.path)
            if d.kind == "acceptance"
        }
        if waiting := [
            c.id for c in self.flow.trials.candidates() if c.id not in released
        ]:
            raise Refused(
                409,
                f"{waiting[0]} has no verdict yet; the settings change when every candidate is judged",
            )
        changes = {k: form[k].strip() for k in SETTING_KEYS if form.get(k, "").strip()}
        if not changes:
            raise Refused(400, "no field was filled in")
        file = self.private / "lab.yaml"
        raw = yaml.safe_load(file.read_text())
        for key, text in changes.items():
            section, _, name = key.partition(".")
            if key == "rule_text":
                continue
            if key == "ranking.keys":
                value = [k.strip() for k in text.split(",")]
            else:
                value = int(text) if key == "acceptance.seeds" else float(text)
                if not math.isfinite(value) or (
                    key == "evaluation.overfit_gap" and value < 0
                ):
                    raise Refused(400, f"{key} must be a finite number{', not negative' if key == 'evaluation.overfit_gap' else ''}")  # fmt: skip
            raw.setdefault(section, {})[name] = value
        Settings.model_validate(
            raw
        )  # delta > 0, alpha in (0, 1), seeds >= 2, ranking keys known
        if "ranking.keys" in changes and not raw["ranking"]["keys"]:
            raise Refused(400, "ranking.keys names at least one key")
        if len(changes.get("rule_text", "")) > BODY_MAX_CHARS:
            raise Refused(400, f"the rule text is at most {BODY_MAX_CHARS} characters")
        paths = [file] + (
            [self.private / "acceptance" / "rule.md"] if "rule_text" in changes else []
        )
        before = {p: p.read_text() if p.exists() else None for p in paths}
        write_durable(file, yaml.safe_dump(raw, sort_keys=False), 0o600)
        if "rule_text" in changes:
            paths[1].parent.mkdir(exist_ok=True)
            write_durable(paths[1], changes["rule_text"] + "\n", 0o600)
        notebook_commit(
            self.private, paths, f"test settings set by stand_in: {', '.join(changes)}"
        )  # the reload refuses files that are not committed
        answer = self.control.command(
            "reload", {"by": self.who}
        )  # writes the lab's one ``config_reload`` entry
        if not answer[
            "ok"
        ]:  # put the files back by a second commit, so the repository is clean again
            for path, text in before.items():
                path.unlink(missing_ok=True) if text is None else write_durable(
                    path, text, 0o600
                )
            notebook_commit(
                self.private, paths, "test settings of stand_in not applied: restored"
            )
            raise Refused(409, f"not applied: {answer['reason']}")
        return f"set {', '.join(k for k in changes if k not in ('ranking.keys', 'rule_text'))}" + (" and the hidden settings" if {"ranking.keys", "rule_text"} & set(changes) else "")  # fmt: skip


# ------------------------------------------------------------------------------ relay


def relay_app(private: Path, sockets: Path, events: JsonlLog) -> Starlette:
    """Return the relay of spec Section 7, "Stand-in" (3): ``POST /send {"text": ...}`` types into the postdoc's tmux session, ``GET /screen`` reads its pane.

    ``/send`` takes printable characters only, at most :data:`RELAY_MAX_CHARS`, and not text whose
    first character after leading spaces is ``!`` or ``/`` (conjecture of the spec: they run a
    shell command or a slash command in Claude Code) or ``#`` (conjecture of this module: Claude Code's memory shortcut). Each send is a ``relay.sent`` event.
    Screen text has its control characters removed (``show``, medium ``text``).
    """
    target = f"={lab_name(private.name, 'postdoc')}:"  # the colon: a pane is meant (sessions.run_tmux)

    async def send(request: Request) -> Response:
        try:
            text = json.loads(await read_body(request))["text"]
        except Refused as refused:
            return JSONResponse(
                {"ok": False, "reason": refused.message}, refused.status
            )
        except (ValueError, KeyError, TypeError):
            return JSONResponse({"ok": False, "reason": 'send {"text": "..."}'}, 400)
        if not isinstance(text, str) or not text.strip():
            problem = "text must be a non-empty string"
        elif len(text) > RELAY_MAX_CHARS:
            problem = f"at most {RELAY_MAX_CHARS} characters"
        elif not text.isprintable():
            problem = (
                "printable characters only: no control characters, line breaks or tabs"
            )
        elif (
            text.lstrip(" ")[:1] in ("!", "/", "#")
        ):  # ``#`` is Claude Code's memory shortcut: this module's hardening (conjecture), not in the spec
            problem = "text may not start with !, / or #"
        else:
            problem = None
        if problem:
            return JSONResponse({"ok": False, "reason": problem}, 400)
        # tmux ends a command at an argument that ends in ';' and eats the backslash of ``\;``; ``\;`` keeps a final semicolon (measured with tmux 3.3a).
        keys = text[:-1] + "\\;" if text.endswith(";") else text
        done = await asyncio.to_thread(
            run_tmux, sockets, "send-keys", "-l", "-t", target, "--", keys, check=False
        )
        if done.returncode == 0:
            done = await asyncio.to_thread(
                run_tmux, sockets, "send-keys", "-t", target, "Enter", check=False
            )
        if done.returncode != 0:
            return JSONResponse(
                {"ok": False, "reason": show(done.stderr.strip(), "text")}, 502
            )
        emit(events, "relay.sent", "standin", f"the stand-in sent {len(text)} characters to the postdoc", data={"text": text})  # fmt: skip
        return JSONResponse({"ok": True, "reason": f"sent {len(text)} characters"})

    async def screen(request: Request) -> Response:
        done = await asyncio.to_thread(
            run_tmux, sockets, "capture-pane", "-p", "-t", target, check=False
        )
        if done.returncode != 0:
            return JSONResponse(
                {"ok": False, "reason": show(done.stderr.strip(), "text")}, 502
            )
        return JSONResponse({"ok": True, "screen": show(done.stdout, "text")})

    return Starlette(
        routes=[
            Route("/send", send, methods=["POST"]),
            Route("/screen", screen, methods=["GET"]),
        ]
    )


async def serve_console(flow: FlowTools, control: Control, lock: asyncio.Lock, private: Path, sockets: Path, *, standin: bool, clock: Callable[[], float] = time.time) -> None:  # fmt: skip
    """Serve the professor's console on ``<sockets>/console.sock`` and, if ``standin``, the stand-in's console and the relay in ``<sockets>/standin/``, until cancelled.

    ``serve`` calls this at cold-start step 11 as a task, with ``standin`` true when
    ``lab.yaml`` says ``lab.professor: stand_in`` (D-035), and waits for the sockets to appear
    as it does for ``control.sock``. A server that fails ends the others and raises.
    """
    key = console_key(private / "secrets")
    servers = [serve_unix(Console("professor", flow, control, lock, private, key, clock).app(), sockets / "console.sock")]  # fmt: skip
    if standin:
        (sockets / "standin").mkdir(mode=0o700, exist_ok=True)
        servers += [
            serve_unix(
                Console("stand_in", flow, control, lock, private, key, clock).app(),
                sockets / "standin" / "console.sock",
            ),
            serve_unix(
                relay_app(private, sockets, flow.sub.events),
                sockets / "standin" / "postdoc.sock",
            ),
        ]
    async with asyncio.TaskGroup() as group:
        for server in servers:
            group.create_task(server)
