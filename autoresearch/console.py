"""The console: the professor's pages, the stand-in's routes and the relay (Phase 1 completion, Track B; the research pages, Track A).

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

**The research pages** (``docs/notes/plans/experiment_pages.md`` and its Revision 1; D-068): the
dashboard ``/``, ``/needs`` (the old first page), ``/students/<agent>``, ``/experiments`` and
``/experiments/<A-id | P-id>``, ``/trials/<id>``, ``/meetings`` and ``/meetings/<id>``, ``/timeline``.
All go through :meth:`Console.render`, in three steps (:meth:`Console.answer`): :meth:`Console.wanted` (under
the lab's lock: what has to be read outside it), :meth:`Console.read` (outside the lock: the trials' files by
:mod:`autoresearch.rread`, and the_lab.api's threads with ``peek=1``, so that looking never marks a message
read) and :meth:`Console.render` (under the lock, from records and what was read). Curves are inline SVG
drawn here, styled only by classes of :data:`CSS` (the CSP forbids ``style=``); the stand-in gets tables
instead. Only runs of :data:`~autoresearch.scoring.VISIBLE_KINDS` reach any page, for both consoles (R1, R8), with one
exception: **the owner's hidden-detail page** ``/hidden/<C-id>`` (Q-UI-3 (b), D-076), which exists on the professor's console
only, only after the candidate's verdict is released, and has no form. To keep what it shows from reaching an agent, every
owner text box refuses a typed number that matches a number on it (:meth:`Console.refuse_hidden_numbers`).
"""

from __future__ import annotations

import asyncio
import getpass
import hashlib
import hmac
import io
import json
import logging
import math
import os
import re
import secrets
import statistics
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Iterable
from datetime import UTC, datetime
from decimal import ROUND_DOWN, Context, Decimal
from functools import cache, partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs

import httpx
import numpy as np
import ruamel.yaml
import yaml
from pydantic import ValidationError
from ruamel.yaml.representer import RoundTripRepresenter
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Route

from autoresearch import rread
from autoresearch.agent import check_private, lab_name
from autoresearch.checkers import HEX40
from autoresearch.control import POLL_S, AwayRecord, Control, read_away
from autoresearch.durable import JsonlLog, read_jsonl
from autoresearch.flow_tools import (
    AUDIT_RANK,
    BODY_MAX_CHARS,
    ITEMS,
    ClearAlert,
    FlowTools,
    RaiseAlert,
    SetFindingStatus,
    SetWaiting,
    audit_counts,
    audits_of,
)
from autoresearch.investigator import (
    HIDDEN_KINDS,
    MAX_PATCH_BYTES,
    owner_section,
    section_numbers,
)
from autoresearch.lab_tools import Refusal, run_locked
from autoresearch.library import (
    KEY,
    Library,
    LibraryAdd,
    Looked,
    describe,
    fingerprint,
)
from autoresearch.pings import HIDDEN_ID, OWNER_CLASSES, Event, emit, event_class
from autoresearch.proxy import serve_unix
from autoresearch.records import (
    EVALUATION_CHANGES,
    KINDS,
    OPEN_IDEA,
    WIDTH,
    Alert,
    Approach,
    ApprovalRequest,
    Assignment,
    Audit,
    Candidate,
    Checkpoint,
    Digest,
    Direction,
    Finding,
    Handoff,
    IdeaCard,
    IdeaNote,
    Investigation,
    Meeting,
    Memo,
    Problem,
    Question,
    Report,
    Scope,
    append_decision,
    approach_ends,
    current_mark,
    disowned_items,
    list_records,
    notebook_commit,
    read_decisions,
    read_once,
    read_state_json,
    record_sha256,
    reports_awaiting_professor,
    unread_memos,
    validation_text,
    write_record,
)
from autoresearch.records import Request as ThreadRequest
from autoresearch.scoring import VISIBLE_KINDS
from autoresearch.sessions import (
    CHECKER_ROLES,
    REPLACE_CAUSES,
    ResumeRecord,
    ResumeRecordError,
    Sessions,
    role_of,
    run_tmux,
    stop_reason_of,
)
from autoresearch.show import CONSOLE_CSP, show
from autoresearch.submission import CANCELLABLE, IN_FLIGHT, Settings, Wandb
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
# What the stand-in's settings form says of a refusal by the lab manager or a file it cannot parse: the text holds the private
# repository's path, the names of its uncommitted files or a quoted line of ``lab.yaml``, none of which the stand-in may see (R-VIEW).
SETTINGS_REFUSED = (
    "not applied: the lab manager refused the new settings; its log has why"
)


class LabYamlRepresenter(RoundTripRepresenter):
    """Write the settings form's values so that PyYAML, which reads ``lab.yaml``, reads them back.

    ``null`` (not an empty value) and a float in PyYAML's own form (``5.0e-05``; ruamel's ``5e-05`` is a string to
    PyYAML's YAML 1.1). A subclass, so that ruamel's own representers stay as they are (review of D-081).
    """


LabYamlRepresenter.add_representer(type(None), lambda r, _: r.represent_scalar("tag:yaml.org,2002:null", "null"))  # fmt: skip
LabYamlRepresenter.add_representer(float, lambda r, value: r.represent_scalar("tag:yaml.org,2002:float", yaml.safe_dump(value).splitlines()[0]))  # fmt: skip
STANDIN_HIDDEN_PROPOSALS = (
    *EVALUATION_CHANGES,
    "hidden_patch_run",
)  # subject types whose proposal may name the ranking or the evaluation, and the patch that reads hidden cases
APPROVAL_EFFECTS = {"problem_finished": "Approving finishes this problem: no new approach is taken on it, the approaches under way go on to their end, and the decision cannot be taken back."}  # D-280: what a decision does, written by the lab, shown with the request on "Needs you"; the lab's own text, so none of it is agent prose  # fmt: skip
PAGES = ("/", "/needs", "/experiments", "/meetings", "/findings", "/library", "/plan", "/timeline", "/agents", "/leaderboard", "/digest", "/message", "/settings", "/pulls")  # fmt: skip
# The pages with an id in the path, and what the id must look like (``records.WIDTH``). The id is checked here, before any
# record or file is looked for, so no path is ever built from an unchecked string.
DETAIL = {
    "/students": r"student[1-8]-g[0-9]+",  # the student part of ``records.SESSION_AGENT_RE``
    "/experiments": rf"(?:A-[0-9]{{{WIDTH['A']},}}|P-[0-9]{{{WIDTH['P']},}})",
    "/trials": rf"T-[0-9]{{{WIDTH['T']},}}",  # visible runs only: an H- or L- id is an unknown page, as on get_trial
    "/meetings": rf"(?:R-[0-9]{{{WIDTH['R']},}}|Q-[0-9]{{{WIDTH['Q']},}}|M-[0-9]{{{WIDTH['M']},}})",
    "/hidden": rf"C-P-[0-9]{{{WIDTH['P']},}}-(?:[0-9]{{2,}}|R[1-9][0-9]*)",  # a candidate id (``records.Candidate``); the owner's page, after the verdict is released
}  # fmt: skip
FILTERS = {"problem": rf"P-[0-9]{{{WIDTH['P']},}}", "student": DETAIL["/students"], "kind": r"[a-z_.]{1,40}", "q": r"[ -~]{0,100}"}  # the query parameters a page takes, and what each may be  # fmt: skip
ACTION_PAGE = {  # POST path -> the page shown after it
    "/approval": "/needs", "/mark": "/needs", "/answer": "/needs", "/close": "/needs", "/clear": "/needs", "/raise": "/needs", "/hold": "/needs", "/reverse": "/experiments", "/stop_approach": "/",
    "/agent": "/agents", "/away": "/agents", "/digest_read": "/digest", "/memo_read": "/needs", "/disown": "/digest", "/message": "/message", "/meeting": "/meetings",
    "/settings": "/settings", "/pr_merge": "/pulls", "/pr_close": "/pulls", "/direction": "/", "/waiting": "/", "/idea": "/", "/priority": "/", "/verify_url": "/library", "/library_add": "/library", "/retract": "/findings",
}  # fmt: skip
NAMES = {"/": "Dashboard", "/needs": "Needs you", "/experiments": "Experiments", "/meetings": "Meetings and discussions", "/findings": "Findings", "/library": "Library", "/plan": "Plan", "/timeline": "Timeline", "/agents": "Agents", "/leaderboard": "Leaderboard", "/digest": "Digest", "/message": "Message to the postdoc", "/settings": "Test settings", "/pulls": "Pull requests", "/students": "Student", "/trials": "Trial", "/hidden": "Hidden detail"}  # fmt: skip
# The events the stand-in's timeline lists (console plan R7): a list of what may be shown, so that an event added later
# stays off the stand-in's page until someone decides. ``trial.state`` is shown only where the state changed.
STANDIN_EVENTS = frozenset({
    "trial.state", "report.marked", "report.accepted_by_postdoc", "question.answered", "alert.raised", "alert.cleared",
    "digest.ready", "checkpoint.posted", "key_finding.posted", "key_finding.finalized",
})  # fmt: skip
# The decision kinds the stand-in's Plan page lists (D-229, *mine*): a list of what may be shown, as for the timeline, so a kind added later
# stays off the page until someone decides. Left out: ``acceptance`` (a verdict and a score), ``alert_hold`` and ``review_voided`` (they name
# runs), ``config_reload``, ``capability_rejected``, ``takeover``, ``reference_change``, ``digest_read`` and ``originator_disowned``.
STANDIN_DECISIONS = frozenset({
    "approval", "mark", "direction_decision", "method_disagreement", "refinement_reversal", "approach_stop", "budget_allocation", "pool_extension",
    "allowance_restore", "alert_cleared", "waiting",
})  # fmt: skip
STAGES = {
    "open": OPEN_IDEA,
    "promoted": ("promoted", "chosen"),
    "parked": ("parked",),
    "dropped": ("dropped",),
}  # the Dashboard's idea board: the columns, and the ``idea_note.status`` or ``idea_card.status`` values each holds
DECISIONS_SHOWN = 200  # decisions on the Plan page
SHOWN_MAX = 20_000  # characters of any one agent text on a page
UNREADABLE = "its session record cannot be read; it will not be started"  # the state of an agent whose ``resume.json`` exists and fails to load (:meth:`Console.session_state`)
# The owner's boxes whose text reaches an agent (a reply, a reason on an approval or a mark, an alert's reason and patterns, the
# direction, an idea, the message to the postdoc); :meth:`Console.refuse_hidden_numbers` reads exactly these fields. The other
# fields of a form are ids and hashes (``belongs_to`` is checked as an id by ``FlowTools.post_idea_note``); a test lists the
# fields of every owner form against this tuple, so a box added later cannot stay unguarded.
TEXT_FIELDS = (
    "reason",
    "text",
    "paths",
    "data",
    "title",
    "goal",
    "idea",
    "identifier",
    "bibtex",
    "waits_on",
)
MIN_SIGNIFICANT, MAX_SIGNIFICANT = (
    3,
    17,
)  # the fewest and most significant figures at which a typed number counts as a rounding of a hidden number (17 tells any two floats apart)
NUMBER = re.compile(
    r"(\d+\.?\d*|\.\d+)(?:[eE]([+-]?\d{1,3}))?"
)  # a typed number: mantissa, optional exponent (a sign and a trailing ``%`` are not part of it)
ID_SHAPED = re.compile(
    r"\b[A-Z]{1,4}-[0-9][0-9-]*"
)  # ``T-000123``, ``C-P-001-01``: an id names a record, its digits are not a number. Only for the hidden-number scan (``typed_hidden_number``): it leaves out anything shaped like an id, however made up, so an owner's text is not refused by mistake. ``flow_tools.LAB_ID`` is the strict pattern (known prefixes and widths, and the record must exist) for what agents write.
MAX_CONFIGS, MAX_TRIALS = (
    8,
    32,
)  # configurations, and trials in all, whose curves one experiment page reads (plan Sec. 3.3)
THREAD_TIMEOUT_S, THREAD_MESSAGES, TIMELINE_EVENTS = (
    5.0,
    50,
    200,
)  # a thread read (plan Sec. 3.7); messages and events shown
LOGS = (
    "stdout.log",
    "stderr.log",
    "supervisor.log",
)  # the tails a trial page shows (docs/design/trials.qmd Sec. 2)
TRAIN_LOG = ["out", "train_log.jsonl"]  # the curves (spec Sec. 4.1, ``out/`` contents)
SVG_W, SVG_H, SVG_PAD = (
    640,
    240,
    44,
)  # viewBox of a chart, and its margin for the tick labels
MARKS = {"approve": "approved_by_professor", "reject": "rejected_by_professor", "send_back": "sent_back_by_professor"}  # fmt: skip
HEADERS = {  # on every response, with the Content-Security-Policy of Section 7
    "Content-Security-Policy": CONSOLE_CSP, "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store", "Referrer-Policy": "same-origin",
}  # fmt: skip  # not no-referrer: a form POST then sends ``Origin: null`` (Fetch Standard Sec. 3.2), which the cross-origin check refuses
# The stylesheet, served as /style.css (``style-src 'self'``). The chart classes are here because the CSP refuses
# ``style=`` attributes; ``s0`` to ``s7`` differ in dash pattern as well as colour, so lines are told apart without colour.
CSS = (
    "body{font-family:sans-serif;max-width:60em;margin:1em auto}nav a{margin-right:1em}article{border:1px solid #888;padding:.5em;margin:.5em 0}pre{white-space:pre-wrap}.err{color:#a00}.ok{color:#060}"
    "td,th{padding:.1em .5em;text-align:left;vertical-align:top}.by{color:#555;font-size:smaller}.agent{border-left:3px solid #aaa;padding-left:.5em}"
    "svg.chart{width:100%;max-width:40em;border:1px solid #ccc}svg .axis{stroke:#888;stroke-width:1}svg text{font-size:10px;fill:#333}svg polyline{fill:none;stroke-width:1.5}"
    ".s0{stroke:#1f77b4}.s1{stroke:#d62728;stroke-dasharray:6 3}.s2{stroke:#2ca02c;stroke-dasharray:2 2}.s3{stroke:#9467bd;stroke-dasharray:8 2 2 2}"
    ".s4{stroke:#8c564b;stroke-dasharray:4 4}.s5{stroke:#e377c2;stroke-dasharray:1 3}.s6{stroke:#7f7f7f;stroke-dasharray:10 3}.s7{stroke:#bcbd22;stroke-dasharray:3 1 1 1}"
)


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


# ------------------------------------------------------------------------------ statistics and charts


def fmt(value: float | None) -> str:
    """Return a lab-computed number with 4 significant figures (plan Sec. 3.5), or ``not defined`` for ``None``."""
    return "not defined" if value is None else f"{value:.4g}"


def shown_forms(values: Iterable[float | None]) -> set[tuple[int, Decimal]]:
    """Return every way a hidden number is recognised when typed again, as ``(figures, value)`` pairs (D-076).

    For each finite nonzero value ``v`` and each ``d`` from :data:`MIN_SIGNIFICANT` to :data:`MAX_SIGNIFICANT`: ``v`` rounded to ``d``
    significant figures, ``v`` truncated to ``d`` figures, and, when ``|v| <= 1``, the same for ``100 v`` (a percentage; a
    value above 1 is not written as one, and counting it would refuse every integer from 100 to 999 once a tenth of the
    values exceed 1). The values are :class:`~decimal.Decimal`, so a match is exact. The rounding is the one ``format(v, ".<d-1>e")`` gives, which for ``d = 4`` is
    what :func:`fmt` shows on the page (also at an exact tie, which a rounding of ``repr(v)`` would settle the other way); the
    truncation is of ``repr(v)``, the shortest text that reads back as ``v``. Scaling by 100 commutes with both.

    Parameters
    ----------
    values : iterable of float or None
        The numbers a hidden-detail page shows, signs ignored; ``None``, zero and non-finite values are skipped.
    """
    forms: set[tuple[int, Decimal]] = set()
    for value in values:
        if value is None or not math.isfinite(value) or value == 0:
            continue
        exact = Decimal(repr(abs(float(value))))
        for d in range(MIN_SIGNIFICANT, MAX_SIGNIFICANT + 1):
            for form in (
                Decimal(f"{abs(value):.{d - 1}e}"),
                Context(prec=d, rounding=ROUND_DOWN).plus(exact),
            ):
                forms |= (
                    {(d, form), (d, form.scaleb(2))} if abs(value) <= 1 else {(d, form)}
                )
    return forms


def typed_hidden_number(text: str, forms: set[tuple[int, Decimal]]) -> str | None:
    """Return the first number in ``text``, as written, that is one of ``forms`` (:func:`shown_forms`), or ``None``.

    A number is a mantissa (digits with an optional point, ``.5`` and ``5.`` included) and an optional exponent of at most 3
    digits, so ``1.235e-1``, ``12.35%`` and ``0.1235`` are read as 0.1235, 12.35 and 0.1235. Its figures ``d`` are the digits
    of the mantissa after the leading zeros, trailing zeros included (``0.100`` has 3, ``1000`` has 4), and it counts only
    if ``d`` is at least :data:`MIN_SIGNIFICANT`. It matches when its value, with ``d`` figures (at most
    :data:`MAX_SIGNIFICANT`, the rest of a longer number rounded off), is in ``forms``. So the size must agree: ``123`` does
    not match 0.1234, ``1.234`` does not, ``12.34`` does (the percentage). Lab ids (``T-000123``) are left out first.
    ``text`` must hold ASCII digits only (the caller converts other scripts).
    """
    for m in NUMBER.finditer(ID_SHAPED.sub(" ", text)):
        d = len(re.sub(r"\D", "", m[1]).lstrip("0"))
        if (
            d >= MIN_SIGNIFICANT
            and (
                min(d, MAX_SIGNIFICANT),
                Context(prec=MAX_SIGNIFICANT).plus(Decimal(f"{m[1]}e{m[2] or 0}")),
            )
            in forms
        ):
            return m[0]
    return None


def moments(values: list[float]) -> dict[str, Any]:
    """Return ``{n, mean, sd}`` of ``values``: the arithmetic mean and the sample standard deviation, ``None`` where not defined.

    Ref: Python documentation, ``statistics.stdev`` ("sample standard deviation", divisor n - 1),
    https://docs.python.org/3/library/statistics.html#statistics.stdev. ``sd`` is ``None`` for n < 2; a result
    that is not a finite number (an overflow, a value that is not a number) is ``None`` too.
    """
    n = len(values)
    try:
        mean = statistics.fmean(values) if n else None
        sd = statistics.stdev(values) if n > 1 else None
    except (
        OverflowError,
        ValueError,
        TypeError,
    ):  # a sum or square beyond float, or a value that is no number
        mean = sd = None
    finite = lambda v: v if v is not None and math.isfinite(v) else None  # noqa: E731
    return {"n": n, "mean": finite(mean), "sd": finite(sd)}


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Return the per-seed table of one configuration: each row's note, and the mean and standard deviation of each measure (console plan R5).

    Parameters
    ----------
    rows : list of dict
        One per trial of the configuration: ``trial``, ``seed``, ``retry_of``, and from its score record (the one
        ``TrialTools.score`` chooses) ``version``, ``scored_at``, ``values`` (``{measure: the trial's mean over
        cases}``, from ``TrialTools.working_mean``; ``None`` if the record is not ``ok``) and ``primary_cases`` (the
        primary score of each case, for the log row).

    Returns
    -------
    dict
        ``rows`` in seed order, each given ``note`` (``""`` if it counts); ``stats`` ({measure: :func:`moments` of
        the counted values that are finite numbers}); ``log`` (:func:`moments` of the per-seed log values, or
        ``None``); ``newest`` (the evaluator version of the means); ``listed`` (m in "n of m").

    Notes
    -----
    1. A trial without an ``ok`` score is listed and not counted ("not scored", or "retried as T-..." when the lab
       retried it, so that only the retry counts).
    2. Evaluator versions are never mixed: the newest version is that of the latest ``scored_at``, and a trial scored
       by another version is listed and not counted.
    3. A repeated seed counts once: the latest scored trial of the seed; the others are "repeat, not counted".
    4. The log row is the acceptance rule's own per-seed variable, the mean over cases of the natural log of each
       case's primary score (``autoresearch.acceptance.acceptance_test``, "Per-seed log scores averaged over cases";
       Eq. (1) of Build Plan Sec. 6), then :func:`moments` across seeds. It is left out (``None``) if any counted
       case score is 0 or below or not finite, which that rule refuses too.
    """
    retried = {r["retry_of"]: r["trial"] for r in rows if r.get("retry_of")}
    scored = [r for r in rows if r["values"] is not None]
    newest = max(scored, key=lambda r: (r["scored_at"], r["trial"]))["version"] if scored else None  # fmt: skip
    notes = {r["trial"]: f"retried as {retried[r['trial']]}" if r["trial"] in retried else "not scored" for r in rows if r["values"] is None}  # fmt: skip
    latest: dict[int, dict[str, Any]] = {}
    for r in sorted(scored, key=lambda r: (r["scored_at"], r["trial"])):
        if r["version"] != newest:
            notes[r["trial"]] = (
                f"evaluator version {r['version']}, not the newest: not counted"
            )
            continue
        if r["seed"] in latest:
            notes[latest[r["seed"]]["trial"]] = "repeat of the seed, not counted"
        latest[r["seed"]] = r
    counted = list(latest.values())
    for r in rows:
        r["note"] = notes.get(r["trial"], "")
    names = sorted({m for r in counted for m in r["values"]})
    stats = {m: moments([v for r in counted if (v := r["values"].get(m)) is not None and math.isfinite(v)]) for m in names}  # fmt: skip
    cases = [r["primary_cases"] for r in counted]
    ok = bool(counted) and all(c and all(isinstance(v, int | float) and math.isfinite(v) and v > 0 for v in c) for c in cases)  # fmt: skip
    log = (
        moments([statistics.fmean(math.log(v) for v in c) for c in cases])
        if ok
        else None
    )
    return {"rows": sorted(rows, key=lambda r: (r["seed"], r["trial"])), "stats": stats, "log": log, "newest": newest, "listed": len(rows)}  # fmt: skip


def chart_svg(
    lines: list[list[list[float]]],
    title_html: str,
    time_x: bool = False,
    standalone: bool = False,
) -> str:
    """Return an inline SVG chart of ``lines`` (each a list of ``[x, y]``), one ``<polyline>`` per line, or ``""`` if no point is finite.

    Everything in it is made by the lab: coordinates and tick labels are numbers it formats, a line's class is
    ``s<index mod 8>`` (styled by :data:`CSS`), and ``title_html`` must already be escaped (:meth:`Console.t`); no
    agent string reaches an attribute. The y axis is base-10 logarithmic when every value is above 0, else linear;
    x is linear (a time in seconds since the epoch when ``time_x``). Each axis has 5 tick labels. A line keeps its
    last 400 finite points (the ``series`` read already thins a curve to the extremes of 100 buckets). With ``standalone`` the chart
    is a file of its own (a meeting's figure, :meth:`~autoresearch.meetings.Meetings.draw_figures`): it names the SVG namespace and carries :data:`CSS`.
    """
    lines = [
        [p for p in line if math.isfinite(p[0]) and math.isfinite(p[1])][-400:]
        for line in lines
    ]
    points = [p for line in lines for p in line]
    if not points:
        return ""
    log = all(y > 0 for _, y in points)
    to_y = (lambda y: math.log10(y)) if log else (lambda y: y)
    xs, ys = [x for x, _ in points], [to_y(y) for _, y in points]
    (x0, x1), (y0, y1) = (min(xs), max(xs)), (min(ys), max(ys))
    x1, y1 = (x1 if x1 > x0 else x0 + 1), (y1 if y1 > y0 else y0 + 1)
    sx = lambda x: SVG_PAD + (x - x0) / (x1 - x0) * (SVG_W - 2 * SVG_PAD)  # noqa: E731
    sy = lambda y: SVG_H - SVG_PAD - (to_y(y) - y0) / (y1 - y0) * (SVG_H - 2 * SVG_PAD)  # noqa: E731
    own = ' xmlns="http://www.w3.org/2000/svg"' if standalone else ""
    out = [f'<svg class="chart"{own} viewBox="0 0 {SVG_W} {SVG_H}" role="img">{f"<style>{CSS}</style>" if standalone else ""}<title>{title_html}</title>', f'<text x="{SVG_PAD}" y="14">{title_html}{" (log scale)" if log else ""}</text>']  # fmt: skip
    out.append(f'<line class="axis" x1="{SVG_PAD}" y1="{SVG_H - SVG_PAD}" x2="{SVG_W - SVG_PAD}" y2="{SVG_H - SVG_PAD}"/><line class="axis" x1="{SVG_PAD}" y1="{SVG_PAD}" x2="{SVG_PAD}" y2="{SVG_H - SVG_PAD}"/>')  # fmt: skip
    for k in range(5):
        y, x = y0 + k * (y1 - y0) / 4, x0 + k * (x1 - x0) / 4
        label = (
            datetime.fromtimestamp(x, UTC).strftime("%m-%d %H:%M")
            if time_x
            else f"{x:.4g}"
        )
        out.append(f'<text x="2" y="{SVG_H - SVG_PAD - k * (SVG_H - 2 * SVG_PAD) / 4:.1f}">{(10**y if log else y):.3g}</text><text x="{sx(x) - 14:.1f}" y="{SVG_H - SVG_PAD + 14}">{label}</text>')  # fmt: skip
    for i, line in enumerate(lines):
        coordinates = " ".join(f"{sx(x):.1f},{sy(y):.1f}" for x, y in line)
        out.append(f'<polyline class="s{i % 8}" fill="none" points="{coordinates}"/>')
    return "".join(out) + "</svg>"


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
    return bytes.fromhex(
        check_private(path, root=secrets_dir.parent).read_text().strip()
    )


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
        self.stuck: rread.Child | None = (
            None  # a reader of trial files that was killed at its deadline and has not ended (``control.read_usage_files`` does the same)
        )

    def app(self) -> Starlette:
        """Return the ASGI application: one route, so every path, method and error answers through :meth:`handle` with the same headers."""
        return Starlette(routes=[Route("/{path:path}", self.handle, methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"])])  # fmt: skip

    def masked(self, text: str) -> str:
        """Return ``text`` with every hidden run id replaced by ``<hidden>`` on the stand-in's console (R-VIEW), and unchanged on the owner's."""
        return HIDDEN_ID.sub("<hidden>", text) if self.standin else text

    def t(self, value: object, markdown: bool = False, limit: int = SHOWN_MAX) -> str:
        """Return ``value`` as HTML-safe text: R-SHOW (``show``), and for the stand-in R-VIEW (a hidden run id is replaced).

        At most ``limit`` characters of what is shown are kept (the rest is replaced by an ellipsis), so no agent text can make a page
        large. A hidden id is replaced before the cut, so that a cut inside an id shows no part of it.
        """
        text = self.masked(str(value))
        text = text[:limit] + "…" if len(text) > limit else text
        return show(text, "html_markdown" if markdown else "html_text")

    def link(self, ident_: object) -> str:
        """Return ``ident_`` as a link to its page if it is the id of a student, an approach, a problem, a visible trial, a request or a question, else as text (:meth:`t`).

        Only a string that matches a pattern of :data:`DETAIL` whole becomes part of a path, so no agent string
        can, and a hidden run id is never linked. A candidate id is linked to its hidden-detail page for the owner
        only, and only where the caller knows the verdict is released (the page is a 404 before that).
        """
        for page, pattern in DETAIL.items():
            if re.fullmatch(pattern, str(ident_)) and not (
                self.standin and page == "/hidden"
            ):
                return f'<a href="{page}/{ident_}">{ident_}</a>'
        return self.t(ident_)

    def by(self, writer: str, text: str) -> str:
        """Return agent prose under its writer's name (console plan R4), so that it cannot read as the lab, with its placeholders filled (:meth:`~autoresearch.flow_tools.FlowTools.fill`, R-VIEW)."""
        return f'<div class="agent"><p class="by">written by {self.t(writer)}, not checked by the lab</p>{self.t(self.flow.fill(str(text)), True)}</div>'

    def report_tables(self, report: Report) -> str:
        """Return the tables of ``report`` as an indented JSON block with its placeholders filled (:meth:`~autoresearch.flow_tools.FlowTools.fill`), or ``""`` for a report without tables.

        The one place that shows them, on ``/needs`` and in a candidate's block of an approach page. The stored record holds the
        cells as typed and the hash of a mark is computed from it, so what is shown here never enters the hash. ``json.dumps``
        cannot raise: a loaded record passed :func:`~autoresearch.records.canonical_sha256`, which refuses a non-JSON value, a
        float and a non-string key. The text is cut at :data:`SHOWN_MAX` by :meth:`t`, like every agent text.
        """
        if not report.tables:
            return ""
        return f'<div class="agent"><p class="by">tables of {self.t(report.id)}, written by {self.t(report.originator)}, not checked by the lab; the lab filled the placeholders it could, and the record holds them as typed</p><pre>{self.t(self.flow.fill(json.dumps(report.tables, indent=1, ensure_ascii=False)))}</pre></div>'

    def audit_outcome(self, audits: Iterable[Audit]) -> str:
        """Return the skeptic audits of a report as HTML: each verdict with the lab's own counts (:func:`~autoresearch.flow_tools.audit_counts`), or ``none yet``. The one heading of ``/needs`` and of a candidate's block on an approach page; only verdicts and counts, none of an audit's prose."""
        return ", ".join(f'<strong class="{"ok" if a.verdict == "pass" else "err"}">{self.t(a.verdict)}</strong> (cells not matching: {n["cells_not_matching"]}, comparisons with unequal compute: {n["comparisons_unequal"]})' for a in audits if (n := audit_counts(a))) or "none yet"  # fmt: skip

    def matches(self, query: str | None, *texts: str) -> bool:
        """Say whether ``query`` (``?q=``) is in any of ``texts``, in upper or lower case; the stand-in's texts are searched as it sees them, so a hidden id cannot be found."""
        return not query or query.lower() in self.masked(" ".join(texts)).lower()

    @property
    def library(self) -> Library | None:
        """The reference library, or ``None`` in a lab without one and before phase 2, when the library tools are off (spec Sec. 5.2); its page and forms ask this."""
        return self.sub.library if self.sub.lab.lab.phase >= 2 else None

    @property
    def wandb(self) -> Wandb | None:
        """The ``wandb`` block of ``lab.yaml`` for the owner's pages; ``None`` for the stand-in's console and with the upload off (D-072, Q-UI-14)."""
        return None if self.standin else self.sub.lab.wandb

    def wandb_link(self, trial: str) -> str:
        """Return the owner's link to a trial's Weights & Biases run (trusted HTML), or ``""`` for the stand-in, with the upload off, or before the trial was uploaded.

        The address is computed here from ``lab.yaml``, the lab's instance name and the trial id
        (:meth:`autoresearch.submission.Wandb.url`, :meth:`autoresearch.submission.Settings.wandb_run`) and is
        stored nowhere an agent reads; the stand-in's console never shows it, nor the entity or project in it (D-072, Q-UI-14).
        """
        if self.wandb is None or trial not in self.sub.uploaded:
            return ""
        return f'<a href="{self.wandb.url(self.sub.lab.wandb_run(trial))}">Weights &amp; Biases</a>'

    def form(self, csrf: str, action: str, hidden: dict[str, str] | None = None, inputs: str = "", buttons: tuple[str, ...] = ("OK",)) -> str:  # fmt: skip
        """Return a POST form to ``action`` with the session's CSRF token, the ``hidden`` fields, the ``inputs`` (trusted HTML) and one button per name in ``buttons``."""
        fields = "".join(f'<input type="hidden" name="{k}" value="{self.t(v)}">' for k, v in {"csrf": csrf, **(hidden or {})}.items())  # fmt: skip
        return f'<form method="post" action="{action}">{fields}{inputs}' + "".join(f'<button name="button" value="{b}">{b}</button>' for b in buttons) + "</form>"  # fmt: skip

    def away_period(self) -> tuple[AwayRecord | None, bool]:
        """Return the owner's latest away period (``state/away.json``) and whether that file is unreadable (then the pages say so and do not fail)."""
        try:
            return read_away(self.control.state), False
        except ValueError:
            return None, True

    def offers(self, page: str) -> bool:
        """Say whether this console has ``page``: the settings form and the pull-request buttons are the stand-in's alone, and the latter only in a lab with ``github`` settings."""
        return (
            self.standin and (page != "/pulls" or self.sub.pulls is not None)
            if page in ("/settings", "/pulls")
            else True
        )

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
        # pydantic's error has empty args: name the fields (``validation_text``)
        except ValidationError as error:
            response = self.error(400, validation_text(error))
        except (ValueError, KeyError) as error:  # other bad input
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
        # A form posted without a session is shown on the login page, not sent; a logout has nothing to lose. The cross-origin check above
        # comes first, so no foreign site can make the console echo text.
        if sid is None:
            return await self.login(request, form) if method == "POST" and path != "/logout" else RedirectResponse("/login", 303)  # fmt: skip
        csrf = self.csrf(sid)
        if method == "POST" and not hmac.compare_digest(
            form.get("csrf", "").encode(), csrf.encode()
        ):
            raise Refused(403, "the CSRF token is missing or wrong; reload the page")
        if method == "POST" and path == "/logout":
            return self.cookie(RedirectResponse("/login", 303), "session", "", 0)
        route = (
            re.fullmatch(r"(/[a-z]+)/([A-Za-z0-9-]+)", path)
            if method == "GET"
            else None
        )
        page, ident = (route[1], route[2]) if route and route[1] in DETAIL else (path if method == "GET" else ACTION_PAGE.get(path), None)  # fmt: skip
        if not ((page in PAGES and ident is None) or (page in DETAIL and ident and re.fullmatch(DETAIL[page], ident))) or not self.offers(page):  # fmt: skip
            raise Refused(404, "no such page")
        query = {k: v for k, v in request.query_params.items() if k in FILTERS}
        if bad := [k for k, v in query.items() if not re.fullmatch(FILTERS[k], v)]:
            raise Refused(400, f"the {bad[0]} filter is not valid")
        banner = ""
        if method == "POST":
            # Not under the lab's lock: a stop may take minutes, and the settings' reload takes that lock itself.
            run = asyncio.to_thread if path in ("/agent", "/away") else partial(run_locked, self.settings_lock if path == "/settings" else self.lock)  # fmt: skip
            prepared = None
            if (
                path == "/library_add" and self.library
            ):  # the lookup is slow, so it is made before the lab's lock, as the tools' ``prepare`` step is (``Library.prepare``)
                await run_locked(
                    self.lock, self.refuse_hidden_numbers, form
                )  # before any identifier leaves the node
                add = LibraryAdd(
                    identifier=form.get("identifier", "").strip(),
                    bibtex=form.get("bibtex", "").strip() or None,
                )
                prepared = (
                    add,
                    await asyncio.to_thread(
                        self.library.prepare, SimpleNamespace(lab_id=self.who), add
                    ),
                )
            banner = await run(self.act, path, form, prepared)
        # The research pages in three steps (plan Sec. 3.7): what to read, found under the lab's lock (which also
        # refuses an unknown id); the trials' files, the thread and the journal, read outside it; the page, composed under it.
        wanted = await run_locked(self.lock, self.wanted, page, ident) if (ident is None and page in ("/", "/experiments", "/agents")) or (method == "GET" and (ident or page in ("/timeline", "/needs"))) else {}  # fmt: skip  # the dashboard and the experiments list also come after a form (ACTION_PAGE)
        reads = await asyncio.to_thread(self.read, wanted) if wanted else {}

        def build() -> str:
            with read_once(
                reads.get("scores")
            ):  # the page is one moment of the notebook and of the score records
                return self.render(page, ident, csrf, query, reads)

        body = await run_locked(self.lock, build)
        nav = "".join(f'<a href="{p}">{NAMES[p]}</a>' for p in PAGES if self.offers(p))
        logout = "" if page == "/hidden" else f'<form method="post" action="/logout"><input type="hidden" name="csrf" value="{csrf}"><button>Log out</button></form>'  # fmt: skip  # the hidden-detail page holds no form
        notice = f'<p class="ok">{self.t(banner)}</p>' if banner else ""
        title = self.t(f"{NAMES[page]} {ident}" if ident else NAMES[page])
        return HTMLResponse(f'<!doctype html><meta charset="utf-8"><title>{title}</title><link rel="stylesheet" href="/style.css"><nav>{nav}</nav>{logout}<h1>{title}</h1>{notice}{body}')  # fmt: skip

    async def login(self, request: Request, form: dict[str, str]) -> Response:
        """Show the login form (with a pre-session CSRF token in a cookie and in the form), or check a login and start the session.

        A POST to any other path without a session also comes here (from :meth:`answer`): the form is answered with status 401, says that
        the lost form was not sent and shows its text boxes (:data:`TEXT_FIELDS`) through :meth:`t`. Nothing is written to the lab.
        """
        if request.method == "GET" or request.url.path != "/login":
            token = secrets.token_hex(16)
            lost = {k: form[k] for k in TEXT_FIELDS if form.get(k)}
            notice = "<p class=\"err\">Your session has ended, so the form you sent was NOT sent and nothing was changed. Log in and send it again.</p>" + "".join(f"<p>{k}:</p><pre>{self.t(v)}</pre>" for k, v in lost.items()) if request.method == "POST" else ""  # fmt: skip
            page = f'<!doctype html><meta charset="utf-8"><link rel="stylesheet" href="/style.css"><h1>Console ({self.who})</h1>{notice}<p>A login lasts {SESSION_S // 3600} hours; a session that has ended needs a new login.</p><form method="post" action="/login"><input type="hidden" name="csrf" value="{token}"><input type="password" name="password" autofocus><button>Log in</button></form>'  # fmt: skip
            return self.cookie(HTMLResponse(page, 401 if notice else 200), "login", self.sign(token), 600)  # fmt: skip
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
            if not await asyncio.to_thread(password_ok, form.get("password", ""), check_private(self.password_file, root=self.private).read_text()):  # fmt: skip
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

    def render(
        self,
        page: str,
        ident: str | None,
        csrf: str,
        query: dict[str, str],
        reads: dict[str, Any],
    ) -> str:
        """Return the body of one page (call under the lab's lock): the one page builder of every page. Every dynamic string passes :meth:`t`.

        The notebook's records (``rec``, one read per kind) and the decision log are read once here and passed to the
        page; ``reads`` is what :meth:`read` fetched outside the lock for this page. A research page shows the runs of
        :data:`~autoresearch.scoring.VISIBLE_KINDS` only, on both consoles (console plan R1, R8).
        """
        sub, t = self.sub, self.t
        decisions = read_decisions(sub.decisions.path)
        form = partial(self.form, csrf)
        rec = cache(partial(list_records, sub.notebook))
        reason = '<p><textarea name="reason" rows="2" cols="60" placeholder="reason (required to reject or send back)"></textarea></p>'  # fmt: skip
        out: list[str] = [
            f'<p class="err">{t(note)}</p>' for note in reads.get("notes", [])
        ]
        if page == "/":
            out.append(self.dashboard(form, rec, decisions, reads))
        elif page == "/experiments":
            out.append(self.experiment(ident, rec, decisions, reads) if ident else self.experiments(query, rec))  # fmt: skip
            if ident and ident.startswith("A-") and sub.lab.lab.phase >= 3 and (a := sub.find(Approach, ident)[0]).refines and a.status in ("agreed", "student_choice_stands"):  # fmt: skip
                out.append("<h2>Reverse this refinement</h2><p>The refinement stops, its trials not yet finished are cancelled, the node-hours it spent are written off, and its trials and findings stop counting. The reason is kept in the decision log.</p>" + form("/reverse", {"approach": ident}, reason, ("reverse",)))  # fmt: skip
        elif page == "/students":
            out.append(self.student_page(ident, rec, form, reason))
        elif page == "/trials":
            out.append(self.trial_page(ident, reads))
        elif page == "/meetings":
            out.append(self.meetings(ident, rec, reads, form=form))
        elif page == "/findings":
            out.append(self.findings(form, query, rec))
        elif page == "/library":
            out.append(self.library_page(form))
        elif page == "/plan":
            out.append(self.plan(rec, decisions))
        elif page == "/timeline":
            out.append(self.timeline(query, reads))
        elif page == "/hidden":
            out.append(self.hidden_page(ident))
        elif page == "/needs":
            needs = self.needs(rec, decisions)

            out.append("<h2>Approvals</h2>")
            for request in needs["approvals"]:
                s = request.subject
                change = "(not shown to the stand-in)" if self.standin and s.type in STANDIN_HIDDEN_PROPOSALS else json.dumps(s.change, indent=1, sort_keys=True)  # fmt: skip
                view = f"<pre>{t(change)}</pre>"
                if (
                    s.type == "direction_change" and "node_hours_milli" not in s.change
                ):  # the proposed fields beside the current ones (D-223)
                    now = sub.find(ITEMS[s.target.partition("-")[0]], s.target)[
                        0
                    ].model_dump(mode="json")
                    text = lambda v: v if isinstance(v, str) else json.dumps(v, sort_keys=True)  # noqa: E731  # fmt: skip
                    rows = "".join(f"<tr><th>{t(k)}</th><td>{t(text(now[k]))}</td><td>{t(text(v))}</td></tr>" for k, v in sorted(s.change.items()))  # fmt: skip
                    view = f"<table><tr><th>field</th><th>now</th><th>proposed, written by {t(request.requested_by)}</th></tr>{rows}</table>"
                out.append(f"<article><h3>{t(request.id)}: {t(s.type)} {t(s.target)}, asked by {t(request.requested_by)}</h3>{view}{f'<p>{APPROVAL_EFFECTS[s.type]}</p>' if s.type in APPROVAL_EFFECTS else ''}{self.by(request.requested_by, request.note)}{self.study_html(request, self.by)}<p>request hash <code>{t(request.sha256)}</code></p>{form('/approval', {'request': request.id, 'sha256': request.sha256}, reason, ('approve', 'reject', 'send_back'))}</article>")  # fmt: skip
            for memo in needs["memos"]:
                out.append(f"<h2>Refinement memo {t(memo.id)}</h2><article>{self.by(memo.originator, chr(10).join([*(f'{x.approach}: {x.reason}' for x in memo.refinements_underway), *(f'{x.approach} (ended): {x.reason}' for x in memo.refinements_ended), *(f'{x.item}: {x.recommendation}' for x in memo.direction_changes_waiting)]))}<p>Node-hours spent by each refinement: {t(', '.join(f'{a} {n / 1000:g}' for a, n in memo.refinements_spent.items()) or 'none')}. Waiting approvals: {t(', '.join(f'{i} ({ar})' for i, ar in memo.waiting_approvals.items()) or 'none')}.</p>{form('/memo_read', {'memo': memo.id}, '', ('mark read',))}</article>")  # fmt: skip
            out.append("<h2>Questions</h2>")
            for q in needs["questions"]:
                answer = '<p><textarea name="text" rows="3" cols="60"></textarea></p>'
                try:
                    shown, unread = self.follow_ups(q, reads.get("threads", {}).get(int(q.thread_id or 0), [])), ""  # fmt: skip
                except (
                    ResumeRecordError,
                    ValueError,
                ):  # the asker's record cannot be read (or its id is no agent's), so no message can be told to be a follow-up; ``/answer`` catches the same
                    shown, unread = [], f"<p class=\"err\">The postdoc's follow-ups of {t(q.id)} could not be read.</p>"  # fmt: skip
                follow = "".join(f"<p>Follow-up of {t(m.get('created_at', ''))}:</p>{self.by(q.originator, m.get('text', ''))}" for m in shown)  # fmt: skip
                out.append(f"<article><h3>{t(q.id)} ({t(q.status)})</h3>{self.by(q.originator, q.text)}{follow}{unread}{form('/answer', {'question': q.id, 'seen': str(max((m['id'] for m in shown if isinstance(m.get('id'), int)), default=0))}, answer, ('answer',))}{form('/close', {'question': q.id}, '', ('close',))}</article>")  # fmt: skip
            out.append("<h2>Alerts</h2>")
            for a in needs["alerts"]:
                out.append(f"<article><h3>{t(a.id)}</h3>{self.by(a.originator, a.reason)}<pre>{t(a.scope.model_dump_json(indent=1))}</pre>{form('/clear', {'alert': a.id}, reason, ('clear',))}{form('/hold', {'alert': a.id}, reason, ('tag finished trials',)) if sub.lab.lab.phase >= 3 else ''}</article>")  # fmt: skip
            raising = '<p><textarea name="paths" rows="2" cols="60" placeholder="file patterns, one per line"></textarea></p><p><textarea name="data" rows="2" cols="60" placeholder="data paths, one per line"></textarea></p><p><textarea name="reason" rows="2" cols="60" placeholder="reason"></textarea></p>'  # fmt: skip
            out += ["<h3>Raise an alert</h3>", form("/raise", None, raising, ("raise",)), "<h2>Reports awaiting your mark</h2>"]  # fmt: skip
            # The live run of 18 Dec 2026: a professor told nothing waited for an audit phase 1 never runs (D-082).
            phase1_checks = "<p>Phase 1 runs no code review, skeptic audit or citation and number checks, so a report's review, audit and checks fields read placeholder: judge it on its trials.</p>" if sub.lab.lab.phase == 1 else ""  # fmt: skip
            for r in needs["reports"]:
                _, body = sub.find(Report, r.id)
                audits = audits_of(r, rec(Audit))
                outcome = self.audit_outcome(audits)
                beside = "".join(f"<p>Audit {t(a.id)} of {t(a.target)}: <strong>{t(a.verdict)}</strong></p>{self.by(a.skeptic, a.method_vs_code)}" for a in audits)  # fmt: skip
                if (
                    blocked := self.flow.audit_block(r)
                ):  # the approve button waits for the audit; reject and send back do not
                    beside += f"<p>{t(blocked)}</p>"
                if r.checks != "placeholder":
                    beside += f"<p>The lab's checks: <strong>{t(r.checks)}</strong></p><ul>{''.join(f'<li>{t(f.check)} of {t(f.key)}: {t(f.detail)}</li>' for f in r.check_findings)}</ul>"  # fmt: skip
                out.append(f"<article><h3>{t(r.id)} ({t(r.stage)}, proposed verdict {t(r.proposed_verdict)}; audit: {outcome}) on {t(r.problem)}</h3>{self.by(r.originator, r.claim + "\n\n" + r.summary)}{self.report_tables(r)}{beside}{phase1_checks}<p>record hash <code>{t(record_sha256(r, body))}</code></p>{form('/mark', {'report': r.id, 'sha256': record_sha256(r, body)}, reason, ('reject', 'send_back') if blocked else ('approve', 'reject', 'send_back'))}</article>")  # fmt: skip
            out.append("<h2>Checkers waiting for you</h2>")
            for role, stopped, queued in needs["checkers"]:
                out.append(f"<article><p>The {t(role)} queue waits: {t(', '.join(queued))} cannot start while {t(', '.join(stopped))} is stopped by you. Resume or end it under Agents.</p></article>")  # fmt: skip
        elif page == "/agents":
            records, errors = self.control.sessions.load()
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
            kept = (
                None if self.standin else self.control.last_usage
            )  # the owner's console only: the lab's own usage cycle's last readings, so this page opens no agent file
            usage = None if self.standin else (kept[1] if kept else {})
            if usage is not None:
                out.append(f"<p>Usage is the account's, as each agent's status line last wrote it (the agents share one account, so the rows differ only by when they were written): the share of the 5-hour and the 7-day limit used. It is written by the agent and not checked by the lab; the lab itself pauses all agents at <code>usage.pause_at</code>. Read by the lab as of {t(kept[0]) if kept else 'no time yet (nothing has been read since the lab manager started)'}; it reads every {POLL_S:g} s while agents run and the lab is not paused.</p>")  # fmt: skip
            out.append(f"<table><tr><th>agent</th><th>role</th><th>state</th><th>last activity</th><th>refusals (counts only)</th>{'<th>usage, 5-hour / 7-day (written by the agent)</th>' if usage is not None else ''}<th></th></tr>")  # fmt: skip
            for agent in sorted(
                {*records, *errors}
            ):  # an agent whose record fails to load is listed too, unless its folder has no ``resume.json`` yet
                r = records.get(agent)
                state = self.session_state(agent, r, records)
                if r is None and state != UNREADABLE:
                    continue
                counts = (
                    ", ".join(
                        f"{k} {n}" for k, n in sorted(refusals.get(agent, {}).items())
                    )
                    or "none"
                )
                buttons = ("pause", "stop", "resume") + (
                    ("replace",) if role_of(agent) == "student" else ()
                )
                out.append(f"<tr><td>{t(agent)}</td><td>{t(role_of(agent))}</td><td>{t(state)}</td><td>{t(last.get(agent, 'none'))}</td><td>{t(counts)}</td>{('<td>' + (t(f'{u.five_hour.used_percentage:g}% / {u.seven_day.used_percentage:g}%, read {u.at}') if (u := usage.get(agent)) else 'none') + '</td>') if usage is not None else ''}<td>{form('/agent', {'agent': agent}, '', buttons) if r else ''}</td></tr>")  # fmt: skip  # a command on an unreadable record would answer an error that names the file's path
            out.append("</table>")
            slots = len(
                {a.split("-")[0] for a in records if role_of(a) == "student"}
            )  # ``student<n>-g<k>``: a replaced student's successor keeps its slot
            out.append(f"<h2>Number of students</h2><p>The lab has {slots} student slots (<code>students.count</code> in <code>lab.yaml</code>, 1 to 8). The console does not change it, and <code>reload</code> refuses it: edit <code>lab.yaml</code>, commit it in the private repository, stop <code>serve</code> and run <code>autoresearch start &lt;private repo&gt;</code>. A start creates the sessions of added slots; a slot taken out of the file is not removed, so pause or stop its student above.</p>")  # fmt: skip
            if sub.lab.lab.phase >= 3:
                away, unreadable = self.away_period()
                here = unreadable or (away is not None and away.until is None)
                status = "Unknown: state/away.json cannot be read, so the lab treats you as away. Turning away mode off rewrites it." if unreadable else f"On since {t(away.since)}: only the oldest students run, and a student that waits for you stays paused." if here else "Off."  # fmt: skip
                out.append(f"<h2>Away mode</h2><p>{status} Urgent pings go on as before.</p>{form('/away', None, '', ('off',) if here else ('on',))}")  # fmt: skip
        elif page == "/leaderboard":
            for p in list_records(sub.notebook, Problem):
                out.append(f"<h2>{t(p.id)}</h2><table><tr><th>rank</th><th>candidate</th><th>approach</th><th>status</th><th>full score (rounded to delta)</th><th>working mean</th></tr>")  # fmt: skip
                out += [f"<tr><td>{t(r['rank'])}</td><td>{t(r['candidate']) if r['status'] == 'under_evaluation' else self.link(r['candidate'])}</td><td>{self.link(r['approach'])}</td><td>{t(r['status'])}</td><td>{t(r['full_rounded'])}</td><td>{t(r['working_mean'])}</td></tr>" for r in self.flow.trials.ranked(p.id)]  # fmt: skip
                out.append("</table>")
        elif page == "/digest":
            q = query.get("q", "")
            out.append(f'<form method="get" action="/digest"><input name="q" maxlength="100" value="{t(q)}"><button>search</button></form>')  # fmt: skip
            digests = sorted(
                list_records(sub.notebook, Digest)[::-1], key=lambda d: not d.away
            )  # every digest, newest first, the summaries of away periods before them
            marked = {
                x.target: x for x in decisions if x.kind == "digest_read"
            }  # the log is oldest first, so the newest decision of a digest is kept
            for d in digests:
                commentary = sub.notebook / "digests" / f"{d.id}.commentary.md"
                body = sub.find(Digest, d.id)[1] + (
                    "\n\n" + self.flow.fill(commentary.read_text())
                    if commentary.exists()
                    else ""
                )
                if self.matches(q, d.id, body):
                    out.append(f"<h2>{t(d.id)}{' (the summary of your away period)' if d.away else ''}</h2>{t(body, True)}{f'<p>(marked read by {t(x.by)} at {t(x.at)})</p>' if (x := marked.get(d.id)) else ''}{form('/digest_read', {'digest': d.id}, '', ('mark read',))}")  # fmt: skip
            if not digests:
                out.append("<p>No digest has been written yet.</p>")
            if sub.lab.lab.phase >= 3 and (away := self.away_period()[0]):
                period = [
                    d.id
                    for d in digests
                    if not d.away
                    and away.since <= d.created_at
                    and (away.until is None or d.created_at <= away.until)
                ]
                out.append(f"<h2>Digests of your away period ({t(away.since)} to {t(away.until or 'now')})</h2><p>{', '.join(t(i) for i in period) or 'none'}</p>")  # fmt: skip
            disowned = disowned_items(decisions)
            out.append("<h2>Items the postdoc made from your words</h2>")
            for r in (r for cls in KINDS.values() for r in list_records(sub.notebook, cls) if r.originator == "professor_present" and r.id not in disowned):  # fmt: skip
                out.append(f"<article>{t(r.kind)} {t(r.id)}{f", from your words: <q>{t(r.professor_words)}</q>" if getattr(r, "professor_words", None) else ""}{form('/disown', {'item': r.id}, '', ('not mine',))}</article>")  # fmt: skip
        elif page == "/message":
            box = '<p><textarea name="text" rows="4" cols="60"></textarea></p>'
            out.append(f"<p>Sent as the lab manager in the thread with the postdoc. The postdoc answers by asking a question that links it.</p>{form('/message', None, box, ('send',))}")  # fmt: skip
        elif (
            page == "/pulls"
        ):  # the stand-in's only (spec Sec. 7, "Phase 2 additions" (2))
            merge = self.sub.lab.github.merge_token_file is not None
            rows = "".join(
                f"<tr><td>{t(pr.id)}</td><td>{self.link(pr.approach)}</td><td>{t(pr.author)}</td><td>{t(pr.review or 'none needed')}</td><td>{'bug fix' if pr.bug_fix else ''}</td><td>{'conflicts with the pending branch' if pr.conflict else ''}{'' if self.sub.pulls.usable(pr) else 'NOT covered by a passed review now, or holds rejected code: merge is refused'}</td>"
                f"<td>{form('/pr_merge', {'number': pr.id[3:]}, '', ('merge',)) if merge else ''}{form('/pr_close', {'number': pr.id[3:]}, '', ('close',))}</td></tr>"
                for pr in self.sub.pulls.records()
                if pr.state == "open"
            )
            out.append(f"<p>Each click is one call to GitHub by the lab; the result shows after the next poll. A close is recorded at once as a rejection.</p><table><tr><th>pull request</th><th>approach</th><th>author</th><th>review</th><th></th><th></th><th></th></tr>{rows}</table>")  # fmt: skip
        else:  # /settings, the stand-in's only
            raw = yaml.safe_load((self.private / "lab.yaml").read_text())
            shown = {
                k: raw.get(k.partition(".")[0], {}).get(k.partition(".")[2])
                for k in SETTING_KEYS[:4]
            }
            fields = "".join(f'<p><label>{k} (now {t(shown[k])}) <input name="{k}"></label></p>' for k in SETTING_KEYS[:4])  # fmt: skip
            fields += '<p><label>ranking.keys, comma-separated (written, never shown) <input name="ranking.keys"></label></p><p><label>acceptance rule text (written, never shown)<br><textarea name="rule_text" rows="8" cols="60"></textarea></label></p>'  # fmt: skip
            out.append(f"<p>A blank field is left as it is. The form is refused while a candidate has no verdict.</p>{form('/settings', None, fields, ('set',))}")  # fmt: skip
        return "".join(out)

    # ------------------------------------------------------------------------ the research pages

    def wanted(self, page: str, ident: str | None) -> dict[str, Any]:
        """Return what a research page reads outside the lab's lock (call under it); refuse an id the lab does not know with 404.

        Every unknown id, a hidden run's included, gets the same ``no such page`` as a malformed one, so the two
        cannot be told apart (as ``get_trial`` answers). The result has ``files`` (a list of ``{"trials", "names"}``,
        one :class:`autoresearch.rread.Child` each: one per configuration, so a child's output stays under
        ``rread.OUTPUT_CAP``; console plan R6), ``threads`` (the_lab.api thread ids: the meeting's own, or those of the questions waiting for the professor, whose follow-ups ``/needs`` shows), ``events`` (read the journal), ``scores`` (the visible runs whose score records the dashboard and the experiments list read), ``outputs`` (the dashboard's storage line) and ``diffs`` (``(baseline commit, candidate commit)`` pairs whose code change an approach's page shows).
        """
        sub, rec = self.sub, cache(partial(list_records, self.sub.notebook))
        if page in ("/", "/experiments") and ident is None:
            return {"scores": [x for x, r in sub.runs.items() if r.kind in VISIBLE_KINDS], "outputs": page == "/" and not self.standin}  # fmt: skip
        if page == "/timeline":
            return {"events": True}
        if (
            page == "/agents"
        ):  # the usage shown is ``Control.last_usage``: no file is read for it
            return {}
        if page == "/needs":
            return {
                "threads": [
                    int(q.thread_id)
                    for q in rec(Question)
                    if q.status == "open" and q.thread_id
                ]
            }  # an answered question waits for nothing
        if page == "/students" and ident in self.students(rec):
            return {}
        if (
            page == "/trials"
            and (run := sub.runs.get(ident)) is not None
            and run.kind in VISIBLE_KINDS
        ):
            return {"files": [{"trials": [ident], "names": {**{n: [n] for n in LOGS}, "log": TRAIN_LOG}}]}  # fmt: skip
        if (
            page == "/hidden"
            and not self.standin
            and ident in {c.id for c in self.flow.trials.released_candidates()}
        ):  # the owner's, after release
            return {}
        if page == "/meetings" and (found := [r for cls in (ThreadRequest, Question, Meeting) for r in rec(cls) if r.id == ident]):  # fmt: skip
            return {"threads": [int(found[0].thread_id)] if found[0].thread_id else []}
        if page == "/experiments" and (subject := self.subject(ident, rec)) is not None:
            pairs = self.approach_candidates(subject[0], rec)
            return {"files": [{"trials": c["shown"], "names": {"log": TRAIN_LOG}} for c in self.configurations(subject[1]) if c["shown"]], "diffs": [(base, c.commit) for c, base in pairs if base]}  # fmt: skip
        raise Refused(404, "no such page")

    def thread(self, number: int | str) -> list[dict]:
        """Return the newest :data:`THREAD_MESSAGES` messages of the_lab.api thread ``number``, read with ``peek=1`` so that looking marks nothing delivered.

        The one reader of a thread, for the pages (:meth:`read`) and for the answer (:meth:`act`), so that a thread is readable for both or for neither.

        Raises
        ------
        httpx.HTTPError, OSError, ValueError
            If the server cannot be reached, answers with an error status, or does not answer with an object whose ``messages`` is a list of objects.
        """
        reply = self.control.sessions.api.get(f"/api/v1/threads/{number}", params={"peek": 1, "limit": THREAD_MESSAGES}, timeout=THREAD_TIMEOUT_S)  # fmt: skip
        reply.raise_for_status()
        data = reply.json()
        messages = data.get("messages") if isinstance(data, dict) else None
        if not isinstance(messages, list) or not all(isinstance(m, dict) for m in messages):  # fmt: skip
            raise ValueError("the reply is not an object with a list of messages")
        return messages

    def read(self, wanted: dict[str, Any]) -> dict[str, Any]:
        """Read what :meth:`wanted` named, outside the lab's lock; never raise for what was read, say it in ``notes``.

        The code changes of the page's candidates are one more child of :mod:`autoresearch.rread` (operation ``diff``), started with those of the trial files, under the same deadline and the same stuck-child rule. Trial files go through :func:`autoresearch.rread.read_files` (``tail`` for logs, ``series`` for the train
        log), in children started together, each killed at ``rread.READ_TIMEOUT_S``: that is the page's time budget,
        after which it renders what it has. A child stuck in the kernel is remembered and nothing is read while it
        lives (as ``control.read_usage_files`` does). The threads are read with ``peek=1``, so that looking at it never
        marks a message delivered to anyone, and at most :data:`THREAD_MESSAGES` messages. The journal is read whole and
        filtered here for :meth:`timeline` (validating every line under the lab's lock took seconds for a long journal).

        Returns
        -------
        dict
            ``trials`` ({trial: the child's line ``{found, bad, io}``}), ``threads`` ({thread id: the_lab.api's answer}, the ones that could be read), ``events`` (the :class:`~autoresearch.pings.Event` this console may show, oldest first), ``scores`` (``read_once``'s seed: ``{("score", trial): record}``), ``outputs_kept`` (bytes, when asked), ``diffs`` ({(baseline, candidate commit): the code change between them}, at most ``SHOWN_MAX + 1`` characters each, read from the lab's project clone by a ``diff`` child of :mod:`~autoresearch.rread` together with the trials' files; only commits that are full hexadecimal ids are asked for) and ``notes`` (what could not be read, for the page to say).
        """
        out: dict[str, Any] = {
            "trials": {},
            "threads": {},
            "events": [],
            "notes": [],
            "diffs": {},
        }
        asked = [{
            "op": "files", "cap": 4096, "names": f["names"], "as": {n: "series" if n == "log" else "tail" for n in f["names"]},
            "items": [{"trial": x, "folder": str(self.sub.root / "trials" / x)} for x in f["trials"]],
        } for f in wanted.get("files", [])]  # fmt: skip
        pairs = []
        for base, commit in wanted.get(
            "diffs", []
        ):  # nothing but a full commit id goes to git
            if HEX40.fullmatch(base) and HEX40.fullmatch(commit):
                pairs.append([base, commit])
            else:
                out["notes"].append(f"The code change of commit {commit[:12]} could not be read (not a commit id).")  # fmt: skip
        if pairs:
            asked.append({"op": "diff", "repo": str(self.sub.root / "project"), "cap": SHOWN_MAX, "items": pairs})  # fmt: skip
        noun = {"files": "trials' files", "diff": "code changes"}
        if asked and self.stuck is not None and self.stuck.alive():
            out["notes"].append(f"The {' and '.join(dict.fromkeys(noun[r['op']] for r in asked))} were not read: an earlier reader is still stuck on the file system.")  # fmt: skip
        else:
            # A ``diff`` line is JSON, which writes every non-ASCII character as ``\uXXXX`` (6 bytes; 12 for one beyond the BMP, a surrogate pair): at most 12 bytes for each of the ``SHOWN_MAX + 1`` characters of a pair's text, and 300 for its keys and two ids.
            children = [rread.Child(r, rread.READ_TIMEOUT_S, **({"output_cap": len(pairs) * (12 * (SHOWN_MAX + 1) + 300)} if r["op"] == "diff" else {})) for r in asked]  # fmt: skip
            for child in children:
                child.wait()
                what = noun[child.request["op"]]
                if child.timed_out:
                    self.stuck = child  # not waited for: a read in the kernel ends only when it returns
                    out["notes"].append(f"Reading the {what} took longer than {rread.READ_TIMEOUT_S:g} s; what was read is shown.")  # fmt: skip
                elif child.returncode != 0:
                    logger.warning("console: the reader of the %s failed: %s", what, child.stderr)  # fmt: skip
                    out["notes"].append(f"The reader of the {what} failed; see the lab manager's log.")  # fmt: skip
                for line in child.lines:
                    if child.request["op"] == "files":
                        out["trials"][line["trial"]] = line
                    elif "text" in line:
                        out["diffs"][line["base"], line["commit"]] = line["text"]
                    else:  # the child names the type of the failure only: git's own message holds a path
                        out["notes"].append(f"The code change of commit {line['commit'][:12]} could not be read ({line['error']}).")  # fmt: skip
        try:  # :meth:`render` finds the score records in ``scores`` (``read_once``'s seed), not on the file system
            out["scores"] = {
                ("score", x): self.sub.score_record(x) for x in wanted.get("scores", [])
            }
        except OSError as error:
            out["notes"].append(f"The score records could not be read ({type(error).__name__}).")  # fmt: skip
        try:
            if wanted.get("outputs"):
                out["outputs_kept"] = self.sub.outputs_kept()
        except OSError as error:
            out["notes"].append(f"The size of the kept outputs could not be read ({type(error).__name__}).")  # fmt: skip
        for number in wanted.get("threads", []):
            try:
                out["threads"][number] = self.thread(number)
            except (
                httpx.HTTPError,
                OSError,
                ValueError,
            ) as error:  # all that :meth:`thread` raises, as ``/answer`` catches
                out["notes"].append(f"Thread {number} could not be read from the lab server ({type(error).__name__}).")  # fmt: skip
        if wanted.get(
            "events"
        ):  # filtered here, not under the lab's lock: the journal grows without end
            try:
                lines = read_jsonl(self.sub.events.path)
            except (OSError, ValueError) as error:
                lines = []
                out["notes"].append(
                    f"The journal could not be read ({type(error).__name__})."
                )
            states: dict[str, Any] = {}
            hidden = (
                self.sub.hidden_requests()
            )  # the stand-in is shown nothing of a hidden request
            for line in lines:
                try:
                    e = Event.model_validate(line)
                except ValueError:
                    continue
                cls = event_class(e)
                if cls == "hidden" or (
                    self.standin
                    and (
                        e.event not in STANDIN_EVENTS
                        or cls in OWNER_CLASSES
                        or e.subject in hidden
                    )
                ):
                    continue
                if self.standin and e.event == "trial.state":
                    if states.get(e.subject) == e.data.get("state"):
                        continue
                    states[e.subject] = e.data.get("state")
                out["events"].append(e)
        return out

    def session_state(self, agent: str, record: ResumeRecord | None, made: Collection[str]) -> str:  # fmt: skip
        """Return the text of an agent's session cell on the Agents page, the dashboard and a student's page (D-281); the caller escapes it.

        A running agent shows no reason (:func:`~autoresearch.sessions.stop_reason_of`). A replaced student shows its successor and the
        cause its record keeps, in the lab's own words (:data:`~autoresearch.sessions.REPLACE_CAUSES`); ``made`` holds the agents that have a
        session record, so a successor the lab has not created yet (the old student is still winding down) is marked. A successor whose
        ``resume.json`` exists but is not in ``made`` is corrupt and will not be started: ``Sessions.create`` writes that file last, so a
        folder without it is a successor still being made, and :meth:`~autoresearch.sessions.Sessions.load` reports both as errors. ``record`` is
        ``None`` for an agent that has none in ``made``: its state is :data:`UNREADABLE` if its ``resume.json`` exists (the file cannot be read), else ``no session``.
        """
        written = lambda a: (self.control.state / "agents" / a / "resume.json").exists()  # noqa: E731  # the one place that spells the path
        if record is None:
            return UNREADABLE if written(agent) else "no session"
        if record.state == "replaced" and role_of(agent) == "student":
            new = Sessions.successor(agent)
            where = (
                ""
                if new in made
                else f" ({UNREADABLE})"
                if written(new)
                else " (not yet made)"
            )
            return f"replaced by {new}{where}: {REPLACE_CAUSES.get(record.stop_reason, 'the cause was not recorded')}"  # fmt: skip
        return f"{record.state} {stop_reason_of(record) or ''}"

    def students(self, rec: Callable[[type], list]) -> dict[str, Any]:
        """Return ``{student: its session record or None}``: the students with a session, an approach or an allocation."""
        sessions, _ = self.control.sessions.load()
        found = {a for a in sessions if role_of(a) == "student"} | {a.student for a in rec(Approach)} | {s for p in rec(Problem) for s in self.sub.allocations(p.id)}  # fmt: skip
        return {s: sessions.get(s) for s in sorted(found)}

    def approach_candidates(self, record: Approach | Problem, rec: Callable[[type], list]) -> list[tuple[Candidate, str | None]]:  # fmt: skip
        """Return ``(candidate, baseline commit of the candidate's own problem)`` for every candidate nominated from an approach, of any problem (from phase 3 an approach may be nominated on another), in problem and number order; ``[]`` for a problem's own page.

        The one source for :meth:`wanted` (which diffs to read) and :meth:`experiment` (which blocks to write).
        """
        if not isinstance(record, Approach):
            return []
        base = {p.id: p.baseline_commit for p in rec(Problem)}
        return [(c, base.get(c.problem)) for c in self.flow.trials.candidates() if c.approach == record.id]  # fmt: skip

    def subject(
        self, ident: str, rec: Callable[[type], list]
    ) -> tuple[Approach | Problem, list[str]] | None:
        """Return the record of an experiment page (an approach, or a problem for its lab runs) and its visible trials, or ``None``.

        An approach's trials come from :meth:`~autoresearch.submission.Submission.approach_trials` with
        :data:`VISIBLE_KINDS`, the one source of an approach's trials (R1: hidden runs carry approach ids). A
        problem's are its visible runs with no approach (baseline, noise; ``locked_test`` and ``planted`` runs are
        hidden kinds and never listed).
        """
        record = next(
            (
                r
                for r in rec(Approach if ident.startswith("A-") else Problem)
                if r.id == ident
            ),
            None,
        )
        if record is None:
            return None
        if isinstance(record, Approach):
            return record, self.sub.approach_trials(ident, VISIBLE_KINDS)
        return record, sorted(x for x, r in self.sub.runs.items() if r.problem == ident and r.approach is None and r.kind in VISIBLE_KINDS)  # fmt: skip

    def configurations(self, trials: list[str]) -> list[dict[str, Any]]:
        """Group trials by configuration, newest first: ``[{"trials", "shown"}]``, ``shown`` being the trials whose curves the page reads.

        A configuration is the trials that share kind, template, overrides (compared by key), commit, steps,
        the working evaluator's commit and case set, the template's hash (``config_commits.lab_yaml`` for a record
        that has none), the site file's commit and data hashes, so that only the seed differs (console plan R5). The
        private repository's commit is not in the key: it would show that something private changed (Q-UI-16, D-073). It is named
        by its first trial. The first :data:`MAX_CONFIGS` configurations are shown, up to :data:`MAX_TRIALS` trials in all.
        """
        groups: dict[tuple, list[str]] = defaultdict(list)
        for x in sorted(trials):
            r = self.sub.runs[x]
            overrides = tuple(
                sorted(dict(o.partition("=")[::2] for o in r.overrides).items())
            )
            groups[(r.kind, r.template, overrides, r.commit, r.steps, r.evaluator.working_commit, r.evaluator.case_set, r.template_sha256 or r.config_commits.lab_yaml, r.config_commits.site_file, json.dumps(r.data_sha256, sort_keys=True))].append(x)  # fmt: skip
        out, budget = [], MAX_TRIALS
        for i, xs in enumerate(
            sorted(groups.values(), key=lambda xs: xs[-1], reverse=True)
        ):
            shown = xs[:budget] if i < MAX_CONFIGS else []
            budget -= len(shown)
            out.append({"trials": xs, "shown": shown})
        return out

    def seed_table(self, trials: list[str]) -> dict[str, Any]:
        """Return :func:`summarize` of one configuration, from each trial's score record as ``TrialTools.score`` chooses it and ``TrialTools.working_mean``."""
        tools, primary, rows = (
            self.flow.trials,
            self.sub.lab.acceptance.primary_score.name,
            [],
        )
        for x in trials:
            score = tools.score(x)
            ok = score is not None and score["status"] == "ok"
            names = (
                sorted({m for c in (score or {}).get("cases", {}).values() for m in c})
                if ok
                else []
            )
            rows.append({
                "trial": x, "seed": self.sub.runs[x].seed, "retry_of": self.sub.runs[x].retry_of,
                "version": score and score["evaluator_version"], "scored_at": score and score["scored_at"],
                "values": {m: tools.working_mean([x], m) for m in names} if ok else None,
                "primary_cases": [c[primary] for c in score["cases"].values() if primary in c] if ok else [],
            })  # fmt: skip
        return summarize(rows)

    def chart(
        self, lines: list[dict[str, Any]], title: str, time_x: bool = False
    ) -> str:
        """Return a chart (owner only: :func:`chart_svg`) and its legend table (both consoles); each line is ``{"label" (trusted HTML), "points", "note"}``.

        The stand-in reads pages as text, so it gets the legend table only (console plan R7).
        """
        svg = "" if self.standin else chart_svg([line["points"] for line in lines], self.t(title), time_x)  # fmt: skip
        rows = "".join(f'<tr><td>{"" if self.standin else f"s{i % 8}"}</td><td>{line["label"]}</td><td>{len(line["points"])}</td><td>{fmt(line["points"][-1][1]) if line["points"] else "none"}</td><td>{self.t(line["note"])}</td></tr>' for i, line in enumerate(lines))  # fmt: skip
        return f'{svg}<table><tr><th>{"" if self.standin else "line"}</th><th>{self.t(title)}</th><th>points</th><th>last value</th><th></th></tr>{rows}</table>'  # fmt: skip

    def curves(self, trials: list[str], reads: dict[str, Any]) -> str:
        """Return the training curves of ``trials`` (one chart per measure, one line per trial) from the ``series`` reads."""
        series = {
            x: (reads.get("trials", {}).get(x) or {}).get("found", {}).get("log") or {}
            for x in trials
        }
        measures = list(dict.fromkeys(m for x in trials for m in series[x]))
        measures = sorted(measures, key=lambda m: m != "loss")[: rread.SERIES_MEASURES]
        missing = [x for x in trials if not series[x]]
        out = [f"<p>No training curve was read for {', '.join(self.link(x) for x in missing)}.</p>"] if missing else []  # fmt: skip
        for m in measures:
            lines = [{
                "label": f"seed {self.sub.runs[x].seed}, {self.link(x)}", "points": series[x][m]["points"],
                "note": ", ".join(([f"{series[x][m]['dropped']} lines or values dropped"] if series[x][m]["dropped"] else []) + (["last part of the file only"] if series[x][m].get("partial") else [])),
            } for x in trials if m in series[x]]  # fmt: skip
            out.append(self.chart(lines, m))
        return "".join(out)

    def summary(
        self,
        approach: Approach,
        due: dict[str, Any] | None,
        rec: Callable[[type], list],
    ) -> str:
        """Return the student's part of an approach's summary: its newest checkpoint, filled (``FlowTools.fill``) and marked as not checked (console plan R4), and whether it is out of date."""
        t = self.t
        stale = "" if not due else f'<p class="err">Out of date: {"a batch" if self.standin else "batch " + t(due["batch"])} settled after this summary.</p>'  # fmt: skip
        checkpoint = max((c for c in rec(Checkpoint) if c.approach == approach.id), key=lambda c: (c.created_at, c.id), default=None)  # fmt: skip
        if checkpoint is None:
            return f"{stale}<p>No summary has been posted yet.</p>"

        def items(xs: list[str]) -> str:
            return (
                "<ul>"
                + "".join(f"<li>{t(self.flow.fill(x))}</li>" for x in xs)
                + "</ul>"
            )

        return f'{stale}<div class="agent"><p class="by">{t(checkpoint.id)} of {t(checkpoint.created_at)}, written by {t(checkpoint.originator)}, not checked by the lab</p><p>Tried:</p>{items(checkpoint.tried)}<p>Dead ends:</p>{items(checkpoint.dead_ends)}<p>Next step: {t(self.flow.fill(checkpoint.next_step))}</p><p>Why: {t(self.flow.fill(checkpoint.why))}</p></div>'  # fmt: skip

    def current(self, entries: list[dict[str, Any]]) -> dict[str, Any] | None:
        """Return a student's current approach among its ``student_view`` entries (oldest first), the one the dashboard and its page show.

        The newest that is agreed and has not ended, else the newest not abandoned, else the newest; ``None`` if there is none.
        """
        live = (e for e in reversed(entries) if e["status"] in ("agreed", "student_choice_stands") and not e["flow_status"].startswith("ended"))  # fmt: skip
        return next(live, None) or next((e for e in reversed(entries) if e["status"] != "abandoned"), entries[-1] if entries else None)  # fmt: skip

    def summary_state(
        self, entry: dict[str, Any] | None, rec: Callable[[type], list]
    ) -> str:
        """Return the summary column of a ``student_view`` approach entry: ``out of date``, ``current``, ``none yet`` (no checkpoint, no batch settled), or ``""`` with no entry.

        ``summary_due`` is ``None`` both for a fresh summary and for one never written, so the checkpoints tell them apart.
        """
        if entry is None:
            return ""
        if entry["summary_due"]:
            return "out of date"
        return (
            "current"
            if any(c.approach == entry["approach"] for c in rec(Checkpoint))
            else "none yet"
        )

    def study_html(
        self, request: ApprovalRequest, by: Callable[[str, str], str]
    ) -> str:
        """Return what an evaluation-class or ``hidden_patch_run`` approval page adds to the request (spec Sec. 7, "Phase 2 additions", item 1; Sec. 5.5.7).

        The investigation's body unedited (R-SHOW, under its writer's name), the postdoc's case (the request's note, shown with the rest), the
        dissents, and whether the proposal was withdrawn: on both consoles. On the owner's console only: for a ``hidden_patch_run`` the timing
        channel, the hold time, the patch and the files the private evaluator replaces, and for either kind the owner-only section
        (:func:`~autoresearch.investigator.owner_section`), computed now and stored nowhere. The stand-in's console never has any of it.
        """
        sub, t, s = self.sub, self.t, request.subject
        if not s.studied:
            return ""
        study = s.target if s.type == "hidden_patch_run" else s.change["study"]
        folder = sub.state_dir / "agents" / f"investigator-{study}"
        fault_id = (
            s.target
            if s.type != "hidden_patch_run"
            else read_state_json(folder / "assignment.json", Assignment).target
        )
        fault, _ = sub.find(ThreadRequest, fault_id)
        try:
            report, body = sub.find(Investigation, study)
            html = (
                f"<h4>Investigation {t(study)}: verdict {t(report.verdict)}</h4>"
                + by(report.originator, body)
            )
        except Refusal:
            html = f"<h4>Investigation {t(study)}</h4><p>The investigator has not submitted its report yet.</p>"
        if s.change.get("withdrawn"):
            html += "<p><b>The postdoc withdrew this proposal</b>; the report is shown so that you see it.</p>"
        html += "".join(
            f"<h4>Dissent of {t(d.by)} ({t(d.at)})</h4>" + by(d.by, d.text)
            for d in fault.dissents
        )
        if self.standin:
            return html
        section = owner_section(self.flow.trials, request)
        if s.type == "hidden_patch_run":
            runs = sum(
                1
                for r in sub.runs.values()
                if r.kind in HIDDEN_KINDS and r.problem == s.change["problem"]
            )
            minutes = sub.lab.evaluation.scorer_timeout_minutes
            patch = (
                sub.state_dir / "patches" / f"{s.change['patch_sha256']}.diff"
            ).read_text()
            html += (
                f"<h4>Timing channel</h4><p>Approving lets agent-written code read hidden cases. The time it takes could carry information out, so read the patch for timing behaviour "
                f"(loops, sleeps, or work whose amount depends on case values). Each hidden run is scored alone, when no other scoring is queued or running; each holds the scorer for exactly {minutes:g} minutes "
                f"and is killed then if it still runs (listed as timed out). {runs} hidden runs of {t(s.change['problem'])} exist now, so the scorer is held up to {runs * minutes:g} minutes; "
                f"a visible scoring that arrives meanwhile waits at most {minutes:g} minutes.</p><h4>Patch</h4><pre>{t(patch, limit=MAX_PATCH_BYTES)}</pre>"
                f"<p>Files of the patch that your private evaluator replaces on hidden cases (those parts will not take effect there): {t(', '.join(section['overlaid']) or 'none')}</p>"
            )
        return html + f"<h4>Owner-only section</h4><pre>{t(json.dumps(section, indent=1, sort_keys=True, default=str), limit=20000)}</pre>"  # fmt: skip

    def follow_ups(self, q: Question, messages: list) -> list[dict]:
        """Return the postdoc's follow-ups of question ``q`` in its thread's ``messages``, newest last (``ask_professor`` follows up there).

        The question itself is left out by its text, not its place: the server returns the newest ``THREAD_MESSAGES``, so past that the first is not the
        question. ``/needs`` shows these and :meth:`act` compares their newest ``id`` with the one the page showed (the form's ``seen``).

        Raises
        ------
        ResumeRecordError
            If the asker's resume record cannot be read: then no message can be told to be a follow-up, which is the same as an unreadable thread.
        """
        later = [m for m in messages if m.get("text") != q.text]
        asker = self.control.sessions.read_record(q.originator).lab_api_agent_id if later else None  # fmt: skip
        return [m for m in later if m.get("from_agent") == asker]

    def needs(self, rec: Callable[[type], list], decisions: list) -> dict[str, list]:
        """Return what waits for the professor: open approval requests, the newest refinement memo the professor has not marked read, questions still open, alerts not cleared, reports awaiting the mark (failed audit first, then ``concerns``), and checker roles whose queue a checker stopped by the owner blocks (it holds the role's slot, spec Sec. 5.5.1, item 2)."""
        sub = self.sub
        cleared, human, holding = sub.cleared_alerts(), sub.cleared_alerts(human=True), {d.target for d in decisions if d.kind == "alert_hold"}  # fmt: skip
        records = self.control.sessions.load()[0]
        held, waiting = self.control.sessions.checker_slots(records)
        hidden = self.sub.hidden_requests() if self.standin else set()
        return {
            "approvals": [r for r, d in self.sub.approvals() if d is None and r.id not in hidden],
            "memos": [m for m in unread_memos(rec(Memo), decisions)[-1:] if m.refinements_underway or m.refinements_ended or m.direction_changes_waiting],  # the newest refinement memo, until the professor marks that memo or a newer one read (spec Sec. 3.3 ``memo``; D-285: a digest marked read does not count); an empty one says nothing, and it cannot hide an ended refinement, because a memo repeats every ended one the professor has not had (D-254, ``write_memo``)
            "questions": [q for q in rec(Question) if q.status == "open"],  # an answered one leaves; the postdoc's follow-up opens it again
            "alerts": [a for a in rec(Alert) if a.id not in human and (a.id not in cleared or a.id in holding)],  # one the postdoc cleared stays while the professor's hold on finished trials is in force
            "reports": sorted(
                reports_awaiting_professor(rec(Report), decisions),
                key=lambda r: min((AUDIT_RANK[a.verdict] for a in audits_of(r, rec(Audit))), default=AUDIT_RANK["pass"]),
            ),  # a failed audit first, then ``concerns``, then the rest, each group in notebook order (spec Sec. 5.5.2, item 5)
            "checkers": [(role, stopped, waiting[role]) for role in CHECKER_ROLES if waiting[role] and (stopped := [a for a in held[role] if (records[a].state, records[a].stop_reason) == ("stopped", "owner_stop")])],
        }  # fmt: skip

    def dashboard(
        self,
        form: Callable[..., str],
        rec: Callable[[type], list],
        decisions: list,
        reads: dict[str, Any],
    ) -> str:
        """Return ``/``: the counts of "Needs you", key figures, the direction, the problems (with their score over time), the students, the queue, future ideas and recent discussions (plan Sec. 3.1, R7, R9, R10)."""
        sub, t, view, tools = self.sub, self.t, self.flow.view, self.flow.trials
        students = self.students(rec)
        views = {
            s: view.student_view(s) for s in students
        }  # once per student per page: it reads the notebook
        entries = {e["approach"]: e for v in views.values() for e in v["approaches"]}
        approaches, visible = (
            rec(Approach),
            {x: r for x, r in sub.runs.items() if r.kind in VISIBLE_KINDS},
        )
        needs = {k: len(v) for k, v in self.needs(rec, decisions).items()}
        out = [f'<p class="{"err" if any(needs.values()) else "ok"}"><a href="/needs">Needs you</a>: {needs["approvals"]} approvals, {needs["questions"]} questions, {needs["alerts"]} alerts, {needs["reports"]} reports{f", {needs['memos']} memos" if sub.lab.lab.phase >= 3 else ""}.</p>']  # fmt: skip
        # Key figures (R10): experiments are approaches; "since the current best" counts those begun after the latest accepted verdict was released.
        # an abandoned approach is a note replaced before it ran (D-111): no experiment, neither finished nor begun; one that ended (a professor's stop, D-283, or a mark) is an experiment
        ended = {a.id for a in approaches if entries.get(a.id, {}).get("flow_status", "").startswith("ended")}  # fmt: skip
        approaches = [a for a in approaches if a.status != "abandoned" or a.id in ended]
        best_at = max((d.at for d in decisions if d.kind == "acceptance" and d.value["verdict"] == "accepted"), default=None)  # fmt: skip
        states = Counter(sub.state(x) for x in visible)
        figures = {
            "experiments finished": len(ended), "experiments running": sum(a.status in ("agreed", "student_choice_stands") and a.id not in ended for a in approaches),
            "experiments begun since the current best": sum(best_at is None or a.created_at > best_at for a in approaches),
            "trials counted": states["counted"], "trials in flight": sum(states[s] for s in IN_FLIGHT), "open ideas": len(view.ideas()),
        }  # fmt: skip
        if "outputs_kept" in reads:  # read outside the lock (the owner's console only)
            figures["hidden outputs kept (MiB)"] = f"{reads['outputs_kept'] / 2**20:.1f} of {sub.lab.evaluation.keep_hidden_outputs_gib * 1024:g}"  # fmt: skip
        out.append("<h2>Key figures</h2><table>" + "".join(f"<tr><th>{k}</th><td>{v}</td></tr>" for k, v in figures.items()) + "</table>")  # fmt: skip
        out.append("<h2>Direction</h2>")
        directions = sorted(rec(Direction), key=lambda d: (d.created_at, d.id))
        if directions:
            d = directions[-1]
            out.append(f"<article><h3>{t(self.flow.fill(d.title))}</h3>{t(self.flow.fill(d.goal), True)}<p class=\"by\">{t(d.id)}, set by {t(d.originator)} at {t(d.created_at)}" + "".join(f"; previous: {t(p.id)} ({t(p.created_at[:10])})" for p in reversed(directions[:-1])) + "</p></article>")  # fmt: skip
        else:
            out.append(
                "<p>No direction is set. The lab's work is the problems below.</p>"
            )
        if not self.standin:  # plan Sec. 4: the stand-in has no direction form
            fields = '<p><input name="title" size="60" maxlength="120" placeholder="title (one line)"></p><p><textarea name="goal" rows="3" cols="60" maxlength="1000" placeholder="goal"></textarea></p>'  # fmt: skip
            out.append(f"<p>Changes take effect at once and are not approved.</p>{form('/direction', None, fields, ('set direction',))}")  # fmt: skip
        out.append("<h2>Problems</h2>")
        finished = sub.closed_problems()  # once per page (D-280)
        for p in rec(Problem):
            pv = view.problem_view(p, None)
            gate = pv["next_trial_blocked_by"]
            if (
                gate
                and self.standin
                and gate["code"] not in ("budget_problem", "budget_student")
            ):  # R7: the site budget counts measured hidden charges (Q-BUDGET-3)
                gate = None
            on = sorted(
                {a.student for a in approaches if a.problem == p.id}
                | set(sub.allocations(p.id))
            )
            best = pv["current_best"]
            pool = pv["pool_left"]
            waits = ""
            if (
                sub.lab.lab.phase >= 3
            ):  # R5-23: what the problem waits on, and the form that sets or clears it (the one writer is FlowTools.set_waiting)
                lines = "\n".join(
                    f"{w['problem']}: {w['issue']}" for w in pv["waits_on"]
                )
                box = f'<p><textarea name="waits_on" rows="2" cols="60" placeholder="one line for each problem it waits on, as P-002: the issue; empty clears it">{t(lines)}</textarea></p>'
                waits = f"<p>Waits on: {t(', '.join(w['problem'] for w in pv['waits_on']) or 'no problem')}. While it waits its day clock is stopped.</p>{form('/waiting', {'problem': p.id}, box, ('set what it waits on',))}"  # fmt: skip
            opening = f"<p>The lab first trains the baseline {sub.lab.evaluation.noise_seeds} times to measure its spread from seed to seed. The postdoc can share the budget once these opening runs have ended and a short settling time has passed.</p>" if sub.lab.lab.phase >= 2 and p.id not in sub.ready | finished else ""  # fmt: skip
            out.append(f"<article><h3>{self.link(p.id)}{' (finished)' if p.id in finished else ''}: {t(self.flow.fill(pv['question']))}</h3><p>Success test: {t(self.flow.fill(pv['success_test']))}</p><p>Baseline: {t(self.flow.fill(p.baseline))}</p>{opening}{waits}"
                       f"<p>Pool left: {pool['node_hours']:g} node-hours, {pool['trials']} trials, {pool['days']} days. Next trial blocked by: {t(gate['code']) if gate else 'nothing'}.</p>"
                       f"<p>Current best: {t(best['candidate']) + ' (full score ' + fmt(best['full_rounded']) + ', rounded)' if best else 'the baseline'}. Students: {', '.join(self.link(s) for s in on) or 'none'}.</p>"
                       f'<p><a href="/experiments?problem={p.id}">experiments</a>, <a href="/leaderboard">leaderboard</a>, lab runs: {self.link(p.id)}</p>')  # fmt: skip
            lines: dict[str, list[list[float]]] = defaultdict(
                list
            )  # R10: each visible trial's working mean when it was scored
            for x, r in sorted(visible.items()):
                if (
                    r.problem == p.id
                    and (score := tools.score(x))
                    and (value := tools.working_mean([x])) is not None
                ):
                    lines[r.approach or p.id].append(
                        [datetime.fromisoformat(score["scored_at"]).timestamp(), value]
                    )
            chart = [{"label": self.link(k), "points": sorted(v), "note": f"lowest {fmt(min(y for _, y in v))}"} for k, v in sorted(lines.items())]  # fmt: skip
            out.append((self.chart(chart, f"{p.id} working score over time", time_x=True) if chart else "<p>No trial is scored yet.</p>") + "</article>")  # fmt: skip
        out.append("<h2>Students</h2><table><tr><th>student</th><th>problem</th><th>task now</th><th>trying</th><th>flow status</th><th>summary</th><th>session</th></tr>")  # fmt: skip
        for s, session in students.items():
            e = self.current(views[s]["approaches"])
            problem = (
                e["problem"]
                if e
                else (
                    views[s]["problems"][0]["problem"] if views[s]["problems"] else ""
                )
            )
            summary = self.summary_state(e, rec)
            state = self.session_state(s, session, [a for a, r in students.items() if r])  # fmt: skip
            out.append(f"<tr><td>{self.link(s)}</td><td>{self.link(problem)}</td><td>{t(self.flow.fill(e['task'])) if e else 'no approach yet'}</td><td>{t(self.flow.fill(e['one_line'])) if e else ''}</td><td>{self.link(e['approach']) + ' ' + t(e['flow_status']) if e else ''}</td><td>{summary}</td><td>{t(state)}</td></tr>")  # fmt: skip
        out.append("</table><h2>Queue</h2><table><tr><th>batch</th><th>problem</th><th>experiment</th><th>trials</th>" + ("" if self.standin else "<th>held by</th>") + "</tr>")  # fmt: skip
        flying: dict[str, list[str]] = defaultdict(list)
        for x, r in sorted(visible.items()):
            if sub.state(x) in CANCELLABLE:
                flying[r.batch].append(x)
        for batch, xs in sorted(flying.items()):
            r, count = sub.runs[xs[0]], Counter(sub.state(x) for x in xs)
            holds = "" if self.standin else f"<td>{t(', '.join(sorted({str(w) for x in xs for w in sub.last[x]['waiting_for']})) or 'nothing')}</td>"  # R7: the stand-in sees states only  # fmt: skip
            out.append(f"<tr><td>{t(batch)}</td><td>{self.link(r.problem or '')}</td><td>{self.link(r.approach or r.problem or '')}</td><td>{t(', '.join(f'{n} {k}' for k, n in sorted(count.items())))}</td>{holds}</tr>")  # fmt: skip
        out.append("</table><h2>Future ideas</h2><ul>")
        for n in view.ideas():
            taken = (
                f" (taken by {', '.join(self.link(a) for a in n['taken_by'])})"
                if n["taken_by"]
                else ""
            )
            out.append(f'<li>{self.link(n["belongs_to"])}: <span class="agent">{t(self.flow.fill(n["idea"]))}</span> <span class="by">{t(n["note"])}, written by {t(n["originator"])}, not checked by the lab</span>{taken}</li>')  # fmt: skip
        for h in rec(Handoff):
            out += [f'<li>{self.link(h.problem)}: <span class="agent">{t(self.flow.fill(i))}</span> <span class="by">from the handoff note, written by {t(h.student)}, not checked by the lab</span></li>' for i in h.next_ideas]  # fmt: skip
        bad = {
            r.approach
            for r in rec(Report)
            for d in decisions
            if d.kind == "mark" and d.target == r.id and d.verdict == "bad"
        }  # the revisit list: approaches the postdoc judged bad
        out += [f'<li>{self.link(a.problem)}: revisit {self.link(a.id)}, judged bad: <span class="agent">{t(self.flow.fill(a.claim))}</span></li>' for a in approaches if a.id in bad]  # fmt: skip
        out += [f'<li>{self.link(a.problem)}: {self.link(a.id)} proposed by {self.link(a.student)}: <span class="agent">{t(self.flow.fill(a.claim))}</span></li>' for a in approaches if a.status == "proposed"]  # fmt: skip
        fields = '<p><textarea name="idea" rows="2" cols="60" placeholder="the idea, at most 3 lines"></textarea></p><p><input name="belongs_to" placeholder="P-001, DIR-01 or outside"></p>'  # fmt: skip
        out.append(
            f"</ul><h3>Add an idea</h3>{form('/idea', None, fields, ('post idea',))}"
        )
        cards = [
            *rec(IdeaNote),
            *rec(IdeaCard),
        ]  # the board: one column per stage, notes and cards alike (D-229)
        order, phase = (
            view.priorities(),
            sub.lab.lab.phase,
        )  # the professor's order (phase 3): each column lists the ideas in it first, the others after, in the board's own order
        columns = {
            stage: sorted((c for c in cards if c.status in statuses), key=lambda c: order.index(c.id) if c.id in order else len(order))
            for stage, statuses in STAGES.items()
        }  # fmt: skip
        ids = [c.id for c in columns["open"]]

        def moves(c: IdeaNote | IdeaCard) -> str:
            """Return the "move up" and "move down" forms of an open idea (phase 3), each posting the new full order of the open column (``/priority``)."""
            i = ids.index(c.id) if c.id in ids else None
            if phase < 3 or i is None:
                return ""
            forms = []
            for name, j in (("move up", i - 1), ("move down", i + 1)):
                if 0 <= j < len(ids):
                    new = ids.copy()
                    new[i], new[j] = new[j], new[i]
                    forms.append(
                        form("/priority", {"order": ",".join(new)}, "", (name,))
                    )
            return "".join(forms)

        out.append("<h2>Idea board</h2><table><tr>" + "".join(f"<th>{stage} ({len(held)})</th>" for stage, held in columns.items()) + "</tr><tr>" + "".join("<td><ul>" + "".join(f'<li>{self.link(c.id)}: <span class="agent">{t(self.flow.fill(c.idea if isinstance(c, IdeaNote) else c.title))}</span> <span class="by">written by {t(c.originator)}, not checked by the lab</span>{moves(c)}</li>' for c in held) + "</ul></td>" for held in columns.values()) + "</tr></table>")  # fmt: skip
        out.append(
            f"<h2>Recent meetings and discussions</h2>{self.meetings(None, rec, {}, limit=10)}"
        )
        return "".join(out)

    def student_page(
        self,
        student: str,
        rec: Callable[[type], list],
        form: Callable[..., str],
        reason: str,
    ) -> str:
        """Return ``/students/<agent>``: session, budgets, approach notes (the current first, past ones folded), each with its summary, then requests and marks (plan Sec. 3.2).

        From phase 3 each approach that is agreed and has not ended has a "stop this approach" form (``/stop_approach``, a reason is required): the one writer is
        :meth:`autoresearch.flow_tools.FlowTools.tag_work` (kind ``approach_stop``), as for the reversal of a refinement.
        """
        t, v = self.t, self.flow.view.student_view(student)
        students = self.students(rec)
        state = self.session_state(student, students[student], [a for a, r in students.items() if r])  # fmt: skip
        out = [f"<p>Session: {t(state)}. <a href=\"/experiments?student={student}\">Its experiments</a>.</p><h2>Problems and budgets</h2>"]  # fmt: skip
        for pv in v["problems"]:
            gate, left = pv["next_trial_blocked_by"], pv["allocation_left"]
            if (
                gate
                and self.standin
                and gate["code"] not in ("budget_problem", "budget_student")
            ):
                gate = None
            budget = (
                f"{left['node_hours']:g} node-hours and {left['trials']} trials"
                if left
                else "none"
            )
            out.append(f"<p>{self.link(pv['problem'])}{' (finished)' if pv['finished'] else ''}: allocation left {t(budget)}; next trial blocked by {t(gate['code']) if gate else 'nothing'}.</p>")  # fmt: skip
        records = {a.id: a for a in rec(Approach)}
        current = self.current(v["approaches"])
        entries = sorted(
            v["approaches"], key=lambda e: e is not current
        )  # the dashboard's current approach first
        out.append("<h2>Approaches</h2>")
        for i, e in enumerate(entries):
            a = records[e["approach"]]
            _, body = self.sub.find(Approach, a.id)
            note = "".join(f"<li>{t(x.at)}: {t(self.flow.fill(x.text))} ({t(self.flow.fill(x.reason))})</li>" for x in a.amendments) + "".join(f"<li>{t(x.at)}: objection: {t(self.flow.fill(x.reason))}</li>" for x in a.objections)  # fmt: skip
            block = (f"<h3>{self.link(a.id)} on {self.link(a.problem)}: {t(e['flow_status'])}</h3><p>Task now: {t(self.flow.fill(e['task']))}</p>"
                     f'<div class="agent"><p class="by">approach note, written by {t(a.student)}, not checked by the lab</p><p>Claim: {t(self.flow.fill(a.claim))}</p><p>First decisive test: {t(self.flow.fill(a.first_decisive_test))}</p><p>Kill criterion: {t(self.flow.fill(a.kill_criterion))}</p>{t(self.flow.fill(body), True)}<ul>{note}</ul></div>'
                     f"<h4>Summary</h4>{self.summary(a, e['summary_due'], rec)}")  # fmt: skip
            if self.sub.lab.lab.phase >= 3 and a.status in ("agreed", "student_choice_stands") and not e["flow_status"].startswith("ended"):  # fmt: skip
                block += "<h4>Stop this approach</h4><p>The approach stops and its trials not yet finished are cancelled; its trials and findings still count. The approach has ended: its student writes its handoff note and is replaced. The student and the postdoc are told your reason, which is kept in the decision log.</p>" + form("/stop_approach", {"approach": a.id}, reason, ("stop this approach",))  # fmt: skip
            out.append(f"<article>{block}</article>" if i == 0 else f"<details><summary>{t(a.id)}: {t(e['flow_status'])}</summary>{block}</details>")  # fmt: skip
        out.append("<h2>Waiting</h2><ul>" + "".join(f"<li>request {self.link(r['request'])} ({t(r['reason'])}, {t(r['status'])})</li>" for r in v["requests"]))  # fmt: skip
        out.append("".join(f"<li>approval {t(r)}</li>" for r in v["approvals_waiting"]) + "</ul><h2>Reports</h2><ul>" + "".join(f"<li>{t(r)}: {t(m or 'no mark yet')}</li>" for r, m in v["report_marks"].items()) + "</ul>")  # fmt: skip
        return "".join(out)

    def experiments(self, query: dict[str, str], rec: Callable[[type], list]) -> str:
        """Return ``/experiments``: one row per approach, and one per problem for its lab runs, filtered by ``?problem=`` and ``?student=`` (plan Sec. 3.3)."""
        sub, t, primary = self.sub, self.t, self.sub.lab.acceptance.primary_score.name
        problem, student = query.get("problem"), query.get("student")
        approaches = [
            a
            for a in rec(Approach)
            if problem in (None, a.problem) and student in (None, a.student)
        ]
        views = {
            s: self.flow.view.student_view(s)
            for s in sorted({a.student for a in approaches})
        }  # once per student per page
        entries = {e["approach"]: e for v in views.values() for e in v["approaches"]}
        finished = sub.closed_problems()  # once per page (D-280)
        out = [f"<table><tr><th>problem</th><th>experiment</th><th>student</th><th>trying</th><th>flow status</th><th>trials</th><th>best configuration, {t(primary)} mean ± SD (n)</th><th>node-hours</th><th>summary</th><th>last trial</th></tr>"]  # fmt: skip
        subjects = [(a, entries.get(a.id)) for a in approaches] + [(p, None) for p in rec(Problem) if problem in (None, p.id) and student is None]  # fmt: skip
        for record, e in subjects:
            _, trials = self.subject(record.id, rec)
            states = Counter(sub.state(x) for x in trials)
            tables = [self.seed_table(c["trials"]) for c in self.configurations(trials)]
            stats = [s["stats"][primary] for s in tables if primary in s["stats"] and s["stats"][primary]["mean"] is not None]  # fmt: skip
            best = min(
                stats, key=lambda s: s["mean"], default=None
            )  # scores are errors: lower is better (acceptance.py)
            charge = sub.spent(kinds=VISIBLE_KINDS, **({"approach": record.id} if isinstance(record, Approach) else {"problem": record.id, "approach": None}))[0]  # fmt: skip
            last = max((sub.runs[x].submitted_at for x in trials), default="")
            is_approach = isinstance(record, Approach)
            out.append(
                f"<tr><td>{self.link(record.problem if is_approach else record.id)}</td><td>{self.link(record.id)}{'' if is_approach else ' (lab runs)'}</td><td>{self.link(record.student) if is_approach else ''}</td>"
                f"<td>{t(self.flow.fill(e['one_line'])) if e else ''}</td><td>{t(e['flow_status']) if e else 'problem finished' if record.id in finished else ''}</td>"
                f"<td>{t(', '.join(f'{n} {k}' for k, n in sorted(states.items())) or 'none')}</td>"
                f"<td>{fmt(best['mean']) + ' ± ' + fmt(best['sd']) + ' (' + str(best['n']) + ')' if best else 'none'}</td><td>{charge / 1000:g}</td>"
                f"<td>{self.summary_state(e, rec)}</td><td>{t(last)}</td></tr>"
            )  # fmt: skip
        return "".join(out) + "</table>"

    def experiment(
        self,
        ident: str,
        rec: Callable[[type], list],
        decisions: list,
        reads: dict[str, Any],
    ) -> str:
        """Return ``/experiments/<A-id | P-id>``: header, summary (the lab's facts, then the student's prose), candidates, then each configuration with its per-seed table and curves (plan Sec. 3.3, R5)."""
        sub, t, primary = self.sub, self.t, self.sub.lab.acceptance.primary_score.name
        record, trials = self.subject(ident, rec)
        configurations = self.configurations(trials)
        tables = [self.seed_table(c["trials"]) for c in configurations]
        states = Counter(sub.state(x) for x in trials)
        out = []
        if isinstance(record, Approach):
            e = next(
                e
                for e in self.flow.view.student_view(record.student)["approaches"]
                if e["approach"] == ident
            )
            charge = sub.spent(kinds=VISIBLE_KINDS, approach=ident)[0]
            out.append(f'<p>{self.link(record.problem)}{" (finished)" if record.problem in sub.closed_problems() else ""}, student {self.link(record.student)}, branch {t(record.branch)}. Flow status: {t(e["flow_status"])}. Task now: {t(self.flow.fill(e["task"]))}.</p>'
                       f'<div class="agent"><p class="by">approach note, written by {t(record.student)}, not checked by the lab</p><p>Claim: {t(self.flow.fill(record.claim))}</p><p>First decisive test: {t(self.flow.fill(record.first_decisive_test))}</p><p>Kill criterion: {t(self.flow.fill(record.kill_criterion))}</p></div>')  # fmt: skip
        else:
            charge = sub.spent(kinds=VISIBLE_KINDS, problem=ident, approach=None)[0]
            out.append(
                f"<p>The lab's own runs on {self.link(ident)}{' (finished)' if ident in sub.closed_problems() else ''} (baseline, noise and the like): {t(self.flow.fill(record.question))}</p>"
            )
        running = sum(
            any(sub.state(x) in CANCELLABLE for x in c["trials"])
            for c in configurations
        )
        best = min(((c, s) for c, s in zip(configurations, tables, strict=True) if (s["stats"].get(primary) or {}).get("mean") is not None), key=lambda cs: cs[1]["stats"][primary]["mean"], default=None)  # fmt: skip
        facts = {
            "trials": ", ".join(f"{n} {k}" for k, n in sorted(states.items())) or "none",
            "configurations": f"{len(configurations) - running} finished, {running} with trials in flight",
            f"best configuration ({primary} mean)": f"{best[0]['trials'][0]}: {fmt(best[1]['stats'][primary]['mean'])}" if best else "none",
            "node-hours charged": f"{charge / 1000:g}",
        }  # fmt: skip
        if written := next((d.value for d in decisions if d.kind == "refinement_reversal" and d.target == ident), None):  # the snapshot at the reversal, beside the current charge above  # fmt: skip
            facts["written off at the reversal (node-hours)"] = (
                f"{written['node_hours_milli'] / 1000:g}"
            )
        if tagged := {
            tag: sorted(set(trials) & ts)
            for tag, ts in sub.tags().items()
            if set(trials) & ts
        }:  # the professor's tags (phase 3): these trials do not count
            facts["tagged, not counted"] = "; ".join(
                f"{tag}: {', '.join(xs)}" for tag, xs in tagged.items()
            )
            if "refinement_reversed" in tagged:
                facts["findings kept, tagged"] = ", ".join(f.id for f in rec(Finding) if set(f.evidence_trial_ids) & set(tagged["refinement_reversed"])) or "none"  # fmt: skip
        out.append("<h2>Summary</h2><p class=\"by\">composed by the lab from its records</p><table>" + "".join(f"<tr><th>{t(k)}</th><td>{t(v)}</td></tr>" for k, v in facts.items()) + "</table>")  # fmt: skip
        if isinstance(record, Approach):
            reports = {r.id: r for r in rec(Report)}
            for end, d in approach_ends(reports.values(), decisions):
                if end != ident:
                    continue
                if (
                    d.kind != "mark"
                ):  # stopped by the professor (D-283): no report ended it
                    out.append(
                        f'<p class="by">{"reversed" if d.kind == "refinement_reversal" else "stopped"} by the professor: {t(d.reason)}</p>'
                    )
                    continue
                report = reports[
                    d.target
                ]  # an ended approach: the report that ended it comes first
                out.append(f'<div class="agent"><p class="by">report {t(report.id)} ({t(report.stage)}) that ended the approach, marked {t(d.value)}; written by {t(report.originator)}, not checked by the lab</p><p>{t(self.flow.fill(report.claim))}</p>{t(self.flow.fill(report.summary), True)}</div>')  # fmt: skip
            out.append(self.summary(record, e["summary_due"], rec))
            candidates = self.approach_candidates(record, rec)
            rows = {x["candidate"]: x for p in {c.problem for c, _ in candidates} for x in self.flow.trials.ranked(p)}  # fmt: skip
            audits = rec(Audit)
            out.append("<h2>Candidates</h2>" + ("" if candidates else "<p>No candidate has been nominated from this approach.</p>"))  # fmt: skip
            for (
                c,
                base,
            ) in candidates:  # only ``commit`` and ``trials`` of the record, never its hidden fields; status and score come from ``ranked`` (R-VIEW: released only)
                row, diff = rows[c.id], reads.get("diffs", {}).get((base, c.commit))
                cut = (
                    diff is not None and len(diff) > SHOWN_MAX
                )  # git gave more than is shown (the child keeps SHOWN_MAX + 1 characters)
                if cut:  # the child's cut can end inside a hidden id ("H-123"), which the mask does not match (six digits), and the mask can shorten the text so that ``t`` would still show that end; the longest such piece is ``HB-00000``, 8 characters (:data:`~autoresearch.pings.HIDDEN_ID`), so mask the text first and drop its last 8
                    diff = self.masked(diff)[:-8]
                marks = "".join(f"<h4>Report {t(r.id)} ({t(r.stage)}): mark {t(m.value if (m := current_mark(decisions, r.id)) else 'none yet')}; audit: {self.audit_outcome(a for a in audits if a.target == r.id)}</h4>{self.by(r.originator, r.claim + chr(10) * 2 + r.summary)}{self.report_tables(r)}" for r in reports.values() if c.id in r.candidates)  # fmt: skip
                out.append(
                    f"<article><h3>{t(c.id) if row['status'] == 'under_evaluation' else self.link(c.id)}{'' if c.problem == record.problem else ', on ' + self.link(c.problem)}</h3>"
                    f"<table><tr><th>status (released only)</th><th>full score (rounded)</th><th>working mean</th></tr><tr><td>{t(row['status'])}</td><td>{fmt(row['full_rounded'])}</td><td>{fmt(row['working_mean'])}</td></tr></table>"
                    f"<p>Commit <code>{t(c.commit[:12])}</code>. Tested against: {t(row.get('compared_with', 'not recorded'))}. Nominated trials: {', '.join(self.link(x) for x in c.trials)}.</p>"
                    f"<p>Audits of this candidate: {self.audit_outcome(a for a in audits if a.target == c.id)}</p>"
                    f"{marks or '<p>No report names this candidate yet.</p>'}"
                    f"<details><summary>Code change from the problem's baseline commit to this commit</summary><p>The change is between the problem's baseline commit and this commit of the student's branch. The lab has not checked it, and it can include code merged from main after the baseline.</p>"
                    f"{'<p>The code change could not be read (see the note at the top of the page), or the problem has no baseline commit.</p>' if diff is None else '<pre>' + t(diff if diff or cut else 'no difference') + ('…' if cut else '') + '</pre>' + (f'<p>The change is longer than shown; the whole of it is <code>git diff {base[:12]} {c.commit[:12]}</code> in the lab&#x27;s project clone.</p>' if cut else '')}</details></article>"
                )  # fmt: skip
        out.append("<h2>Configurations, newest first</h2>")
        for c, table in zip(configurations, tables, strict=True):
            r = sub.runs[c["trials"][0]]
            out.append(f"<article><h3>Configuration {self.link(c['trials'][0])}</h3><p>{t(r.kind)}, template {t(r.template)}, overrides {t(' '.join(r.overrides) or 'none')}, commit {t(r.commit[:12])}, {r.steps} steps, evaluator {t(r.evaluator.working_commit[:12])} on {t(r.evaluator.case_set)}, batches {t(', '.join(sorted({sub.runs[x].batch for x in c['trials']})))}.</p>")  # fmt: skip
            names = sorted(table["stats"], key=lambda m: m != primary)
            wb = (
                "<td></td>" if self.wandb else ""
            )  # the owner's column of links (D-072)
            out.append("<table><tr><th>seed</th><th>trial</th><th>state</th><th>evaluator version</th>" + "".join(f"<th>{t(m)}</th>" for m in names) + "<th></th>" + (wb and "<th>W&amp;B</th>") + "</tr>")  # fmt: skip
            for row in table["rows"]:
                x = row["trial"]
                failure = sub.last[x].get("failure")
                out.append(f"<tr><td>{row['seed']}</td><td>{self.link(x)}</td><td>{t(sub.state(x))}{' (' + t(failure) + ')' if failure else ''}</td><td>{t(row['version'] or '')}</td>" + "".join(f"<td>{fmt((row['values'] or {}).get(m)) if row['values'] is not None else ''}</td>" for m in names) + f"<td>{t(row['note'])}</td>" + (wb and f"<td>{self.wandb_link(x)}</td>") + "</tr>")  # fmt: skip
            stats = table["stats"]
            out.append(f"<tr><th colspan=\"4\">mean (evaluator {t(table['newest'] or 'none')})</th>" + "".join(f"<td>{fmt(stats[m]['mean'])}</td>" for m in names) + "<td></td>" + wb + "</tr>")  # fmt: skip
            out.append("<tr><th colspan=\"4\">sample standard deviation (divisor n - 1)</th>" + "".join(f"<td>{fmt(stats[m]['sd']) if stats[m]['n'] > 1 else 'not defined (n = ' + str(stats[m]['n']) + ')'}</td>" for m in names) + "<td></td>" + wb + "</tr>")  # fmt: skip
            out.append("<tr><th colspan=\"4\">n of m (values used, trials listed)</th>" + "".join(f"<td>{stats[m]['n']} of {table['listed']}</td>" for m in names) + "<td></td>" + wb + "</tr></table>")  # fmt: skip
            if table["log"] is not None:
                log = table["log"]
                out.append(f"<p>Per-seed mean over cases of ln({t(primary)}), the acceptance rule's variable: mean {fmt(log['mean'])}, sample standard deviation {fmt(log['sd']) if log['n'] > 1 else 'not defined (n = 1)'}, n = {log['n']}.</p>")  # fmt: skip
            if c["shown"]:
                out.append(self.curves(c["shown"], reads))
            out.append("</article>")
        return "".join(out)

    def trial_page(self, trial: str, reads: dict[str, Any]) -> str:
        """Return ``/trials/<T-id>``: settings, state, result facts, the per-case scores, the curves, the log tails and, for the owner, the link to its W&B run once uploaded (plan Sec. 3.4, D-072)."""
        sub, t = self.sub, self.t
        r, result, last = sub.runs[trial], sub.results.get(trial), sub.last[trial]
        out = [f"<table><tr><th>kind</th><td>{t(r.kind)}</td></tr><tr><th>experiment</th><td>{self.link(r.approach or r.problem or '')}</td></tr><tr><th>student</th><td>{self.link(r.student or '')}</td></tr>"
               f"<tr><th>template</th><td>{t(r.template)}</td></tr><tr><th>overrides</th><td>{t(' '.join(r.overrides) or 'none')}</td></tr><tr><th>seed</th><td>{r.seed}</td></tr><tr><th>steps</th><td>{r.steps}</td></tr>"
               f"<tr><th>commit</th><td>{t(r.commit)}</td></tr><tr><th>batch</th><td>{t(r.batch)}</td></tr><tr><th>retry of</th><td>{self.link(r.retry_of or 'none')}</td></tr><tr><th>submitted</th><td>{t(r.submitted_at)}</td></tr>"
               f"<tr><th>state</th><td>{t(last['state'])}{' (' + t(last['failure']) + ')' if last.get('failure') else ''}</td></tr>"]  # fmt: skip
        if tags := [tag for tag, ts in sub.tags().items() if trial in ts]:
            out.append(
                f"<tr><th>tagged, not counted</th><td>{t(', '.join(tags))}</td></tr>"
            )
        if not self.standin:  # R7: holds only for the owner
            out.append(
                f"<tr><th>held by</th><td>{t(', '.join(map(str, last['waiting_for'])) or 'nothing')}</td></tr>"
            )
        if result is not None:
            out.append(f"<tr><th>Slurm job</th><td>{t(result.slurm_job_id or 'none')}</td></tr><tr><th>started</th><td>{t(result.started_at or 'not yet')}</td></tr><tr><th>finished</th><td>{t(result.finished_at or 'not yet')}</td></tr><tr><th>exit code</th><td>{t(result.exit_code)}</td></tr><tr><th>charge</th><td>{t(result.charge_node_hours)} node-hours ({t(result.charge_source)})</td></tr>")  # fmt: skip
        out.append("</table><h2>Scores</h2>")
        score = self.flow.trials.score(trial)
        if score is None:
            out.append("<p>Not scored.</p>")
        else:
            names = sorted({m for c in score["cases"].values() for m in c})
            out.append(f"<p>Status {t(score['status'])}{', ' + t(score['invalid_reason']) if score.get('invalid_reason') else ''}; evaluator version {t(score['evaluator_version'])}, case set {t(score['case_set'])}, scored at {t(score['scored_at'])}.</p><table><tr><th>case</th>" + "".join(f"<th>{t(m)}</th>" for m in names) + "</tr>")  # fmt: skip
            out += [f"<tr><td>{t(case)}</td>" + "".join(f"<td>{fmt(v) if isinstance((v := values.get(m)), int | float) else t(v if v is not None else '')}</td>" for m in names) + "</tr>" for case, values in sorted(score["cases"].items())]  # fmt: skip
            out.append("<tr><th>mean over cases</th>" + "".join(f"<td>{fmt(self.flow.trials.working_mean([trial], m))}</td>" for m in names) + "</tr></table>")  # fmt: skip
        out.append(f"<h2>Curves</h2>{self.curves([trial], reads)}<h2>Logs</h2>")
        found = (reads.get("trials", {}).get(trial) or {}).get("found", {})
        for name in LOGS:
            tail = found.get(name)
            out.append(f"<h3>{name}</h3>" + (f"<p>{'The last ' + str(rread.TAIL_LINES) + ' lines or ' + str(rread.TAIL_BYTES // 1024) + ' KiB:' if tail['truncated'] else 'The whole file:'}</p><pre>{t(tail['text'], limit=rread.TAIL_BYTES)}</pre>" if tail else "<p>Not read (absent, refused or not reached).</p>"))  # fmt: skip
        if (
            self.wandb
        ):  # the stand-in's page, and a lab with the upload off, say nothing of W&B
            out.append(
                f"<h2>Weights &amp; Biases</h2><p>{self.wandb_link(trial) or 'Not uploaded.'}</p>"
            )
        return "".join(out)

    def meetings(
        self,
        ident: str | None,
        rec: Callable[[type], list],
        reads: dict[str, Any],
        limit: int | None = None,
        form: Callable[..., str] | None = None,
    ) -> str:
        """Return ``/meetings`` (the lab-managed threads and meetings, newest first, at most ``limit``) or ``/meetings/<R-id | Q-id | M-id>`` (plan Sec. 3.8; spec Sec. 7, "Phase 4 pages", item 6).

        The list is made from records only. A detail page shows the lab's facts, the postdoc's closing summary or, for a meeting, the sections of its
        file in the order they were written (the packet, the positions once unsealed, the critique, the synthesis or minutes, the professor's decision) and its
        board of decisions and action items, then the thread's newest :data:`THREAD_MESSAGES` messages as read with ``peek=1`` (:meth:`read`), all as inert
        text. A meeting's page ends with ``form`` (the comment form of ``/meeting``): its text is posted into the thread as the professor, and the
        ``decide`` button of a meeting with the professor also appends it to the file (:meth:`~autoresearch.meetings.Meetings.record_decision`).
        A position is in the file only after the unsealing (:class:`~autoresearch.meetings.Meetings`), so no page can show one before.
        """
        t = self.t
        items = sorted(
            [*rec(ThreadRequest), *rec(Question), *rec(Meeting)],
            key=lambda r: (r.created_at, r.id),
            reverse=True,
        )
        if ident is None:
            rows = "".join(
                f"<tr><td>{t(r.created_at)}</td><td>{self.link(r.id)}</td><td>{t(r.reason if isinstance(r, ThreadRequest) else f'{r.type} meeting' if isinstance(r, Meeting) else 'question')}</td>"
                f"<td>{self.link(r.student) + ' and the postdoc' if isinstance(r, ThreadRequest) else ', '.join(self.link(i) for i in r.invitees) if isinstance(r, Meeting) else 'the postdoc and the professor'}</td><td>{self.link(getattr(r, 'problem', None) or '')}</td>"
                f"<td>{t(r.status)}{' (the professor is asked)' if getattr(r, 'professor', None) == 'requested' else ''}</td><td>{t(r.outcome) if isinstance(r, Meeting) else 'summary written' if getattr(r, 'closing_summary', None) else ''}</td></tr>"
                for r in items[:limit]
            )  # fmt: skip
            return f"<table><tr><th>opened</th><th>thread</th><th>kind</th><th>between</th><th>problem</th><th>state</th><th>outcome</th></tr>{rows}</table>" + ('<p><a href="/meetings">All meetings and discussions</a></p>' if limit else "")  # fmt: skip
        r = next(r for r in items if r.id == ident)
        if isinstance(r, ThreadRequest):
            out = [f"<p>Request of {self.link(r.student)} to the postdoc ({t(r.reason)}) on {self.link(r.problem)}, opened {t(r.created_at)}, {t(r.status)}.</p>"]  # fmt: skip
            out.append(f'<div class="agent"><p class="by">closing summary, written by the postdoc, not checked by the lab</p>{t(self.flow.fill(r.closing_summary), True)}</div>' if r.closing_summary else "<p>No closing summary.</p>")  # fmt: skip
        elif isinstance(r, Meeting):
            out = [f"<p>{t(r.type)} meeting on {self.link(r.problem or '')}, called by {self.link(r.convener)} with {', '.join(self.link(i) for i in r.invitees)}, opened {t(r.created_at)}; {t(r.status)}" + (f", round {r.round}" if r.round else "") + (f"; the professor is {t(r.professor)}" if r.professor != "none" else "") + ".</p>"]  # fmt: skip
            # The file's sections: a heading the lab wrote stands at the start of a line, and every line of agent text is quoted (``show``, medium ``notebook``), so a heading in agent text is no section.
            _, *sections = re.split(
                r"^## (.+)$", self.sub.find(Meeting, r.id)[1], flags=re.MULTILINE
            )
            out += [f'<h2>{t(h)}</h2><div class="agent"><p class="by">quoted text; its author is named in the heading or in the text, and the lab has not checked it</p>{t(self.flow.fill(text), True)}</div>' for h, text in zip(sections[::2], sections[1::2], strict=True)]  # fmt: skip
            if r.board:
                out.append("<h2>Decisions and action items</h2><table><tr><th>kind</th><th>text</th><th>owner</th><th>status</th></tr>" + "".join(f"<tr>{''.join(f'<td>{t(self.flow.fill(str(e.get(k, ""))))}</td>' for k in ('category', 'text', 'owner', 'status'))}</tr>" for e in r.board) + "</table>")  # fmt: skip
        else:
            out = [f'<p>Question of the postdoc to the professor, opened {t(r.created_at)}, {t(r.status)}.</p>{self.by(r.originator, r.text)}']  # fmt: skip
        messages = reads["threads"].get(int(r.thread_id), []) if r.thread_id else []
        out.append(
            f"<h2>Messages ({len(messages)} shown, the newest)</h2>"
            if r.thread_id
            else "<p>No thread.</p>"
        )
        for m in messages:
            m = m if isinstance(m, dict) else {}
            out.append(f'<div class="agent"><p class="by">{t(m.get("created_at", ""))}, written by {t(m.get("from_agent", ""))}, not checked by the lab</p><pre>{t(self.flow.fill(str(m.get("text", ""))))}</pre></div>')  # fmt: skip
        if isinstance(r, Meeting) and form is not None:
            box = '<p><textarea name="text" rows="4" cols="60"></textarea></p>'
            out.append(f"<h2>Write in the thread</h2><p>Posted in the thread as you. A decision is also written into the meeting's file, but a decision written here sets no mark and decides no request: decide marks and requests on \"Needs you\".</p>{form('/meeting', {'meeting': r.id}, box, ('comment', 'decide') if r.professor == 'requested' and r.status != 'closed' else ('comment',))}")  # fmt: skip
        return "".join(out)

    def timeline(self, query: dict[str, str], reads: dict[str, Any]) -> str:
        """Return ``/timeline``: the newest :data:`TIMELINE_EVENTS` events of the journal, ``?kind=`` a prefix of the event name (plan Sec. 3.9).

        ``reads["events"]`` is already filtered by :meth:`read`, outside the lab's lock: neither console gets an event of
        the class ``hidden`` (:func:`autoresearch.pings.event_class`; R8: no hidden detail in this build), and the
        stand-in gets only :data:`STANDIN_EVENTS`, none of an owner class, and of ``trial.state`` only the events where
        the state changed, with no hold (R7).
        """
        shown = [
            e
            for e in reads.get("events", [])
            if e.event.startswith(query.get("kind", ""))
        ]
        rows = "".join(f"<tr><td>{self.t(e.at)}</td><td>{self.t(e.event)}</td><td>{self.link(e.subject)}</td><td>{self.t(e.summary)}</td></tr>" for e in reversed(shown[-TIMELINE_EVENTS:]))  # fmt: skip
        return f"<table><tr><th>time</th><th>event</th><th>subject</th><th>summary</th></tr>{rows}</table>"

    def findings(
        self,
        form: Callable[..., str],
        query: dict[str, str],
        rec: Callable[[type], list],
    ) -> str:
        """Return ``/findings`` (D-229): the ledger newest first, ``?problem=`` and ``?q=`` (a text filter) narrowing it, and "mark as wrong" on each finding not retracted yet.

        A finding's claim is the notebook's own text, so a held claim shows the lab's sentence that it is held. The button calls
        :meth:`autoresearch.flow_tools.FlowTools.set_finding_status` (:meth:`act`), which tells the agents that cited the finding.
        """
        t, q, problem = self.t, query.get("q", ""), query.get("problem")
        shown = [
            f for f in sorted(rec(Finding), key=lambda f: (f.created_at, f.id), reverse=True)
            if (problem is None or problem in f.problems) and self.matches(q, f.id, f.claim, f.category, f.status, f.originator, f.not_yet_done, *f.references, *(r.reason for r in f.responses.values()))
        ]  # fmt: skip
        out = [f'<form method="get" action="/findings"><input name="q" maxlength="100" value="{t(q)}"><button>search</button></form><p>{len(shown)} findings shown.</p>']  # fmt: skip
        reason = '<p><textarea name="reason" rows="2" cols="60" maxlength="400" placeholder="reason (required)"></textarea></p>'
        for f in shown:
            judged = {
                None: "not judged yet",
                True: "warranted",
                False: "not warranted",
            }[f.warranted]
            held = (
                ""
                if f.claim_released
                else "<p>The claim is held by the lab and has not been shown to the agents.</p>"
            )
            answers = "".join(f"<li>{t(who)}: {t(r.response)}: {t(self.flow.fill(r.reason))} <span class=\"by\">written by {t(who)}, not checked by the lab</span></li>" for who, r in sorted(f.responses.items()))  # fmt: skip
            out.append(
                f"<article><h3>{t(f.id)}: {t(f.status)}{', key finding' if f.key else ''}</h3><p>Problems: {', '.join(self.link(p) for p in f.problems)}. Category: {t(f.category)}. The postdoc's check: {judged}. Route: {t(f.route)}.</p>"
                f"{self.by(f.originator, f.claim)}{held}<p>Evidence: {', '.join(self.link(x) for x in f.evidence_trial_ids) or 'none'}.</p>"
                + (f"<p>Not yet done: <span class=\"agent\">{t(self.flow.fill(f.not_yet_done))}</span></p>" if f.not_yet_done else "")
                + (f"<p>References: {t(', '.join(f.references))}</p>" if f.references else "")
                + (f"<p>Responses of the students:</p><ul>{answers}</ul>" if answers else "")
                + (form("/retract", {"finding": f.id}, reason, ("mark as wrong",)) if f.status != "retracted" else "")
                + "</article>"
            )  # fmt: skip
        return "".join(out)

    def library_page(self, form: Callable[..., str]) -> str:
        """Return ``/library`` (D-229): every reference with its verified state and evidence cards, the verify button of a plain URL, and the form that adds a paper for the postdoc (:meth:`act`).

        The lab verifies an arXiv id or a DOI itself; only a plain URL waits for the owner (spec Sec. 5.2, ``library_verify``).
        """
        t, lib = self.t, self.library
        if lib is None:
            return "<p>This lab has no reference library before phase 2.</p>"
        rows = []
        for key, entry in lib.entries().entries.items():
            d = describe(key, entry)
            cards = ""
            for path in (
                sorted((lib.root / "evidence" / key).glob("*.md"))
                if KEY.match(key)
                else ()
            ):
                try:  # a card is ``---``, its front matter, ``---`` and the claim, written by ``Library.evidence_card``
                    _, head, claim = path.read_text().split("---\n", 2)
                    card = yaml.safe_load(head)
                    cards += f"<article>Evidence card: {t(self.flow.fill(str(card['place'])))}, by {t(card['by'])}, {t(card['at'])}<pre>{t(self.flow.fill(claim))}</pre></article>"
                except (ValueError, KeyError, TypeError, yaml.YAMLError):
                    cards += f"<article>Evidence card {t(path.name)} could not be read.</article>"
            verify = (
                form(
                    "/verify_url",
                    {"key": key, "shown": fingerprint(d)},
                    "",
                    ("verify",),
                )
                if d["identifier"].startswith("url:") and not d["verified"]
                else ""
            )
            rows.append(f'<tr><td>{t(key)}</td><td class="agent">{t(d["title"])}</td><td>{t("; ".join(d["authors"]))}</td><td>{t(d["year"])}</td><td>{t(d["identifier"])}</td><td>{"verified" if d["verified"] else "not verified"} {verify}</td></tr><tr><td colspan="6">{cards}</td></tr>')  # fmt: skip
        adding = '<p><input name="identifier" size="60" placeholder="arXiv id, DOI or plain URL"></p><p><textarea name="bibtex" rows="4" cols="60" placeholder="BibTeX entry (needed for a plain URL)"></textarea></p>'
        return (
            "<p>Titles and authors are written by agents, not checked by the lab. For a plain URL, open the link yourself and verify only if the title and authors are what the page says.</p>"
            f"<table><tr><th>key</th><th>title</th><th>authors</th><th>year</th><th>identifier</th><th>state</th></tr>{''.join(rows)}</table><h2>Add a paper for the postdoc</h2>{form('/library_add', None, adding, ('add',))}"
        )

    def plan(self, rec: Callable[[type], list], decisions: list) -> str:
        """Return ``/plan`` (D-229): the directions, the problem statements, the memos and the decision log, each newest first.

        The stand-in's log lists only the kinds of :data:`STANDIN_DECISIONS`, and no approval of a hidden request or of a proposal it may not see
        (:data:`STANDIN_HIDDEN_PROPOSALS`: its decision's reason could name the proposal).
        """
        t = self.t
        hidden = self.sub.hidden_requests() | {r.id for r, _ in self.sub.approvals() if r.subject.type in STANDIN_HIDDEN_PROPOSALS} if self.standin else set()  # fmt: skip
        out = ["<h2>Directions</h2>"]
        out += [f"<article><h3>{t(d.id)}: {t(self.flow.fill(d.title))}</h3>{self.by(d.originator, d.goal)}<p class=\"by\">set at {t(d.created_at)}</p></article>" for d in sorted(rec(Direction), key=lambda d: (d.created_at, d.id), reverse=True)]  # fmt: skip
        out.append("<h2>Problems</h2>")
        finished = self.sub.closed_problems()  # once per page (D-280)
        out += [f"<article><h3>{self.link(p.id)}{' (finished)' if p.id in finished else ''}</h3>{self.by(p.originator, f'Question: {p.question}\n\nSuccess test: {p.success_test}\n\nBaseline: {p.baseline}')}</article>" for p in sorted(rec(Problem), key=lambda p: (p.created_at, p.id), reverse=True)]  # fmt: skip
        out.append("<h2>Memos</h2>")
        for m in sorted(rec(Memo), key=lambda m: (m.created_at, m.id), reverse=True):
            refinements = "".join(
                f"<p>{label}:</p><ul>{''.join(f'<li>{self.link(r.approach)}: {t(self.flow.fill(r.reason))}</li>' for r in rows)}</ul>"
                for label, rows in (
                    ("Refinements underway", m.refinements_underway),
                    ("Refinements ended", m.refinements_ended),
                )
            )
            waiting = "".join(
                f"<li>{t(w.item)}: {t(self.flow.fill(w.recommendation))}</li>"
                for w in m.direction_changes_waiting
            )
            out.append(f"<article><h3>{t(m.id)}: {t(m.period.start)} to {t(m.period.end)}</h3>{self.by(m.originator, self.sub.find(Memo, m.id)[1])}{refinements}<p>Direction changes waiting:</p><ul>{waiting}</ul></article>")  # fmt: skip
        log = [
            d
            for d in reversed(decisions)
            if not self.standin
            or (d.kind in STANDIN_DECISIONS and d.target not in hidden)
        ]
        rows = "".join(f"<tr><td>{t(d.at)}</td><td>{t(d.kind)}</td><td>{t(d.by)}</td><td>{self.link(d.target)}</td><td>{t(d.value if d.value is not None else '')}</td><td>{t(self.flow.fill(d.reason or ''))}</td></tr>" for d in log[:DECISIONS_SHOWN])  # fmt: skip
        return "".join(out) + f'<h2>Decision log (newest {DECISIONS_SHOWN})</h2><table><tr><th>time</th><th>kind</th><th>by</th><th>target</th><th>value</th><th>reason</th></tr>{rows}</table><p><a href="/message">Comment to the postdoc</a></p>'  # fmt: skip

    def hidden(self, c: Candidate) -> dict[str, list]:
        """Return the hidden numbers of a candidate whose verdict is released (call under the lab's lock): the one reader of them, for :meth:`hidden_page` and :meth:`refuse_hidden_numbers`.

        The scores are read by :meth:`~autoresearch.trial_tools.TrialTools.grid`, the reader of the acceptance test itself, from the
        runs that test used (:meth:`~autoresearch.records.Candidate.effective_runs`: a failed run is replaced by its rerun). A hidden
        run is one case and one seed, so its score is the score of that case under that seed.

        Returns
        -------
        dict
            ``runs``: ``(arm, case, seed, run id, score)`` for every hidden run, ``arm`` being ``challenger`` or ``best``, ``case``
            the run's overrides; ``stats``: ``(group, quantity, value)`` for each arm's mean and sample standard deviation
            (:func:`moments`) of its run scores and of its per-seed mean log scores (the acceptance rule's own variable), and for the
            test (``statistic``, ``bound``, from the candidate record). Both are empty for a candidate that was not judged.
        """
        sub, runs, stats = self.sub, [], []
        if c.statistic is None:
            return {"runs": runs, "stats": stats}
        for arm, ids in c.effective_runs().items():
            grid = self.flow.trials.grid(
                ids
            )  # (cases, seeds); rows by sorted overrides, columns by sorted seed (its docstring)
            cases, seeds = sorted({tuple(sub.runs[t].overrides) for t in ids}), sorted({sub.runs[t].seed for t in ids})  # fmt: skip
            runs += [(arm, " ".join(sub.runs[t].overrides), sub.runs[t].seed, t, float(grid[cases.index(tuple(sub.runs[t].overrides)), seeds.index(sub.runs[t].seed)])) for t in ids]  # fmt: skip
            for name, values in (
                ("run scores", grid.ravel()),
                ("per-seed mean log scores", np.log(grid).mean(axis=0)),
            ):
                m = moments(values.tolist())
                stats += [(arm, f"mean of the {name}", m["mean"]), (arm, f"sample standard deviation of the {name}", m["sd"])]  # fmt: skip
        stats += [("test", "statistic Delta (mean log ratio, challenger minus best)", c.statistic), ("test", "upper confidence bound on Delta", c.bound)]  # fmt: skip
        return {"runs": runs, "stats": stats}

    def hidden_page(self, ident: str) -> str:
        """Return ``/hidden/<C-id>``: a released candidate's hidden numbers, for the owner only, with no form (Q-UI-3 (b); decision D-076).

        It exists only after the verdict is released (:meth:`wanted` refuses every other id, and the stand-in's console every id, with
        the 404 of an unknown page). Its links go to owner pages only. Every value is shown with 4 significant figures (:func:`fmt`),
        and :meth:`refuse_hidden_numbers` refuses a typed number that matches one of them.
        """
        t = self.t
        c = next(c for c in self.flow.trials.released_candidates() if c.id == ident)
        d, delta = self.hidden(c), self.sub.lab.acceptance.delta
        out = [f'<p class="err">Hidden: owner only. Never quote these numbers, or say them in other words, in a message to the lab. The console\'s message boxes refuse the numbers on this page, but cannot catch a paraphrase such as "about a third".</p>'
               f"<p>Candidate {t(c.id)} of {self.link(c.approach)} on {self.link(c.problem)}: verdict {t(c.verdict)}{' (' + t(c.not_judged_reason) + ')' if c.not_judged_reason else ''}; "
               f'level spent {fmt(c.level)}, delta {fmt(delta)} (log units). <a href="/leaderboard">The leaderboard</a>.</p>']  # fmt: skip
        if not d["runs"]:
            return (
                "".join(out)
                + "<p>No hidden score is shown: the acceptance test did not run.</p>"
            )
        out.append(f"<h2>Hidden runs</h2><p>Each is one case and one seed; the score is {t(self.sub.lab.acceptance.primary_score.name)}.</p><table><tr><th>arm</th><th>case (overrides)</th><th>seed</th><th>run</th><th>score</th></tr>")  # fmt: skip
        out += [f"<tr><td>{t(arm)}</td><td>{t(case)}</td><td>{seed}</td><td>{t(run)}</td><td>{fmt(score)}</td></tr>" for arm, case, seed, run, score in sorted(d["runs"], key=lambda r: r[:3])]  # fmt: skip
        out.append(
            "</table><h2>Mean and spread</h2><table><tr><th>arm</th><th>quantity</th><th>value</th></tr>"
        )
        out += [
            f"<tr><td>{t(group)}</td><td>{t(name)}</td><td>{fmt(value)}</td></tr>"
            for group, name, value in d["stats"]
        ]
        return (
            "".join(out)
            + f"</table><p>The challenger is accepted when the upper bound is below minus delta, {fmt(-delta)}.</p>"
        )

    # -------------------------------------------------------------------------- actions

    def refuse_hidden_numbers(self, form: dict[str, str]) -> None:
        """Refuse (400) an owner's text, in any box of :data:`TEXT_FIELDS`, that contains a number shown on a hidden-detail page (Q-UI-3 (b); D-076). Call under the lab's lock.

        The rule compares digits and size, not number formats. The numbers shown are those of every released candidate
        (:meth:`hidden`). A typed number is refused when it has at least :data:`MIN_SIGNIFICANT` figures as written and its value
        is a shown value rounded to that many figures, or truncated to them, or the same for 100 times a value of size 1 or less (a
        percentage, written with or without ``%``); the comparison is of exact decimals (:func:`shown_forms`, :func:`typed_hidden_number`).
        So ``0.1235``, ``.1235``, ``12.35%``, ``1.235e-1`` and ``0.123457`` are all refused for the shown value 0.1234567: a
        value typed with a few figures more than the page shows, or fewer (down to 3), is caught, and ``123``, ``1.235`` and
        ``1235`` are not.

        What it cannot catch (the owner was told, Q-UI-3, of the first two): a paraphrase ("about a third", "twice the
        baseline's"); a number in words; a number split by something other than a point ("0.12 35"); a value worked out from the
        ones shown (a ratio, a difference, an exponential); a rounding to 2 figures or fewer (so an exact 0.5 is caught only as
        ``0.500`` or longer); a number written without its decimal point or scaled by anything but 1 or 100 (``1235`` for
        0.1235), and the percentage of a value above 1. The guard is against a mistaken paste, not a determined owner. Because the size must agree, an unrelated
        number is refused only if it is also a rounding of a shown value, so false refusals stay rare however many values are
        released (a lab id such as ``T-000123`` is never compared, because an id names a record and cannot be written otherwise).

        The page's other numbers are refused as text: a hidden or planted run id (any ``H-`` or ``L-`` id, whose number counts
        the hidden runs, released or not) and an override of a shown hidden case (``problem.case=c1``) (a substring test) or a planted method's case name. A case name counts only as a whole word, in any letter case, where ``_`` and a written
        escape (a backslash and n, t or r, read as a space) separate words: a case named ``ab`` does not refuse "about", but ``ab_seed0`` and a name after
        such an escape are refused. The name is tried in the text as typed and in the text with the escapes read as spaces, so a name that follows a backslash and starts with n, t or r (a LaTeX command or a path) is refused too. Zero-width characters and full-width letters are not caught. Nothing is refused for
        the stand-in's console, so no refusal shows it that hidden numbers exist.

        Raises
        ------
        Refused
            400, naming the box and the number or id as typed, never the hidden value it matched.
        """
        texts = {k: form[k] for k in TEXT_FIELDS if form.get(k)}
        if self.standin or not texts:
            return
        values: list[float | None] = []
        cases: set[str] = (
            set()
        )  # each ``key=value`` override of a hidden case a page shows
        for c in self.flow.trials.released_candidates():
            d = self.hidden(c)
            cases |= {o for r in d["runs"] for o in self.sub.runs[r[3]].overrides}
            values += [r[-1] for r in d["runs"]] + [s[-1] for s in d["stats"]]
        for (
            request,
            decision,
        ) in self.sub.approvals():  # the numbers of an open request's owner-only section, from the function that builds it
            if decision is None and request.subject.studied:
                values += section_numbers(owner_section(self.flow.trials, request))
                cases |= {
                    m.case
                    for m in (self.sub.planted_methods(report=False) or {}).values()
                }  # a case name the section's text shows
        forms = shown_forms(values)
        for field, text in texts.items():
            text = re.sub(
                r"\d", lambda m: str(int(m[0])), text
            )  # any script's digits become 0 to 9 first
            spaced = re.sub(
                r"\\[ntr]", " ", text
            )  # a written \n, \t or \r as a separator; a name is also tried in ``text``, where ``\tanh`` is a backslash and a name
            if found := [m[0] for m in HIDDEN_ID.finditer(text)] + sorted(o for o in cases if (o in text if "=" in o else any(re.search(rf"(?<![^\W_]){re.escape(o)}(?![^\W_])", t, re.IGNORECASE) for t in (text, spaced)))):  # the lab's one hidden-id pattern (HB- too; review of D-082)  # fmt: skip
                raise Refused(400, f"the {field} text contains {found[0]}, a hidden run id or hidden case, which a hidden-detail page shows; write it without that")  # fmt: skip
            if number := typed_hidden_number(text, forms):
                raise Refused(400, f"the {field} text contains the number {number}, which a hidden-detail page shows; write it without that number")  # fmt: skip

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

    def act(
        self,
        path: str,
        form: dict[str, str],
        prepared: tuple[LibraryAdd, Looked | None] | None = None,
    ) -> str:
        """Run one POST action and return the notice to show (call under the lab's lock, except ``/agent``).

        ``prepared`` is what :meth:`answer` made before the lock for the action: the :class:`~autoresearch.library.LibraryAdd` and its lookup, for ``/library_add``.

        Raises
        ------
        Refused
            For a stale hash, a request that is already closed, a missing field, an action the
            lab's rules do not allow, or (the owner's text boxes only) a number shown on a hidden-detail page
            (:meth:`refuse_hidden_numbers`).
        """
        sub, who, button = self.sub, self.who, form.get("button", "")
        self.refuse_hidden_numbers(form)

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
            emit(sub.events, "approval.decided", request.id, f"{request.id} was decided: {button}" + (f" ({reason})" if reason else ""), data={"agent": sub.addressee(request), "value": button})  # fmt: skip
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
            if button == "approve" and (
                why := self.flow.audit_block(report)
            ):  # the gate of ``record_verdict``, for the professor's button too
                raise Refused(409, why)
            if (
                button == "approve"
                and report.stage == "close"
                and (
                    held := sorted(
                        set(report.trial_ids) & self.flow.trials.under_review()
                    )
                )
            ):  # spec Sec. 5.5.7, item 3
                raise Refused(409, f"{report.id} names {held[0]}, which an open change request puts under review; decide that request first")  # fmt: skip
            append_decision(sub.decisions, kind="mark", by=who, target=report.id, value=MARKS[button], reason=reason, record_sha256=record_sha256(report, body))  # fmt: skip
            emit(sub.events, "report.marked", report.id, f"{report.id} was marked {MARKS[button]}", data={"agent": report.originator})  # fmt: skip
            if (
                button == "reject" and sub.lab.lab.phase >= 3
            ):  # the work built on a rejected result is tagged (Plan L531)
                self.flow.tag_work(who, "rejection", report.approach)
            return f"{report.id}: {MARKS[button]}"
        if path in ("/answer", "/close"):
            question, body = sub.find(Question, need("question"))
            unreadable = False
            if path == "/answer":
                if question.thread_id is None:
                    raise Refused(409, f"{question.id} has no thread to answer in")
                # The answer is never refused because of a follow-up. A follow-up newer than the page showed keeps the question open (else it would leave "Needs you" unseen), and a failure
                # to read the thread after the post keeps it open too, instead of ending in an error page. A missing or malformed ``seen`` (not 1 to 18 ASCII digits)
                # counts as none seen, parsed before the post.
                seen = (
                    int(form["seen"])
                    if re.fullmatch("[0-9]{1,18}", form.get("seen", ""))
                    else 0
                )
                self.post(need("text"), int(question.thread_id))
                emit(sub.events, "question.answered", question.id, f"the professor answered {question.id}", data={"agent": question.originator})  # fmt: skip
                try:  # only what a read can raise is caught (``ResumeRecordError``: the asker's record, ``follow_ups``); a bug stays loud
                    unseen = any(not isinstance(m.get("id"), int) or m["id"] > seen for m in self.follow_ups(question, self.thread(question.thread_id)))  # fmt: skip
                except (
                    httpx.HTTPError,
                    OSError,
                    ValueError,
                    ResumeRecordError,
                ) as error:  # a thread that cannot be read counts as an unseen follow-up
                    logger.warning("the thread of %s could not be read after the answer (%s: %s); the question stays open", question.id, type(error).__name__, error)  # fmt: skip
                    unseen = unreadable = True
                status = "open" if unseen else "answered"
            else:
                status = "closed"
            write_record(
                sub.notebook, question.model_copy(update={"status": status}), body
            )
            stays = "the thread could not be read, so it stays on Needs you; your answer was sent" if unreadable else "a follow-up came after your page was drawn, so it stays on Needs you"  # fmt: skip
            return f"{question.id}: {status}" + (
                f" ({stays})" if status == "open" else ""
            )
        if (
            path == "/clear"
        ):  # clear_alert needs only ``lab_id`` of its caller, which is the decision's ``by`` (``professor`` or ``stand_in``)
            made = self.flow.clear_alert(SimpleNamespace(lab_id=who), ClearAlert(alert=sub.find(Alert, need("alert"))[0].id, reason=need("reason")))  # fmt: skip
            return f"{made['alert']} cleared"
        if path in (
            "/reverse",
            "/hold",
            "/stop_approach",
        ):  # the one writer is FlowTools.tag_work; the buttons exist from phase 3 only
            kind, target = {"/reverse": ("refinement_reversal", "approach"), "/hold": ("alert_hold", "alert"), "/stop_approach": ("approach_stop", "approach")}[path]  # fmt: skip
            made = self.flow.tag_work(who, kind, need(target), need("reason"))
            return (
                f"{need(target)}: {len(made['tagged'])} trials tagged"
                if kind == "alert_hold"
                else f"{need(target)} {'reversed' if kind == 'refinement_reversal' else 'stopped'}"
            )
        if path == "/raise":

            def lines(name: str) -> list[str]:
                return [x.strip() for x in form.get(name, "").splitlines() if x.strip()]

            # raise_alert needs only ``lab_id`` of its caller, which becomes the originator (``professor`` or ``stand_in``).
            made = self.flow.raise_alert(SimpleNamespace(lab_id=who), RaiseAlert(scope=Scope(paths=lines("paths"), data=lines("data")), reason=need("reason")))  # fmt: skip
            return f"{made['alert']} raised"
        if (
            path == "/direction"
        ):  # the one writer is FlowTools.write_direction (console plan R3)
            if self.standin:
                raise Refused(403, "the stand-in has no direction form; the owner sets the direction (plan Sec. 4)")  # fmt: skip
            title, goal = need("title"), need("goal")
            if "\n" in title or len(title) > 120 or len(goal) > 1000:
                raise Refused(400, "the title is one line of at most 120 characters, the goal at most 1000 characters")  # fmt: skip
            return f"{self.flow.write_direction(who, title, goal)} is the direction now"
        if (
            path == "/waiting"
        ):  # the one writer is FlowTools.set_waiting, as the professor (R5-23); from phase 3
            if sub.lab.lab.phase < 3:
                raise Refused(404, "no such page")
            rows = [
                x.partition(":")
                for x in form.get("waits_on", "").splitlines()
                if x.strip()
            ]
            made = self.flow.set_waiting(SimpleNamespace(lab_id=who), SetWaiting(problem=need("problem"), waits_on=[{"problem": p.strip(), "issue": i.strip()} for p, _, i in rows]))  # fmt: skip
            return f"{made['problem']} waits on {', '.join(made['waits_on']) or 'no problem'}"
        if (
            path == "/priority"
        ):  # phase 3: one decision, whose newest is the order (``LabView.priorities``); advice for the postdoc, never a gate
            if sub.lab.lab.phase < 3:
                raise Refused(404, "no such page")
            order, ideas = need("order").split(","), {r.id for cls in (IdeaNote, IdeaCard) for r in list_records(sub.notebook, cls)}  # fmt: skip
            if unknown := [i for i in order if i not in ideas]:
                raise Refused(400, f"{unknown[0]} is not an idea")
            append_decision(sub.decisions, kind="priority", by=who, target="ideas", value={"order": order})  # fmt: skip
            emit(sub.events, "priorities.changed", "ideas", f"{who} put the open ideas in a new order: see professor_priorities in lab_state", data={"agent": "postdoc"})  # fmt: skip
            return "the order of the ideas is saved"
        if (
            path == "/idea"
        ):  # the one writer is FlowTools.post_idea_note, which checks the caps and the ids
            return f"{self.flow.post_idea_note(who, need('idea'), [], need('belongs_to'))} posted"
        if path in (
            "/verify_url",
            "/library_add",
        ):  # the writers are Library.verify_url and Library.add, as the professor
            if self.library is None:
                raise Refused(404, "no such page")
            if (
                path == "/library_add"
            ):  # ``prepared`` is the lookup that :meth:`answer` made before the lab's lock
                made = self.library.add(SimpleNamespace(lab_id=who), *prepared)
                return f"{made['key']} added, {'verified' if made['verified'] else 'not verified yet'}"
            return f"{self.library.verify_url(need('key'), who, need('shown'))} verified by you"
        if (
            path == "/retract"
        ):  # the one writer is FlowTools.set_finding_status; its retraction path tells the agents that cited the finding
            made = self.flow.set_finding_status(SimpleNamespace(lab_id=who), SetFindingStatus(finding=need("finding"), status="retracted", reason=need("reason")))  # fmt: skip
            return f"{made['finding']} marked as wrong"
        if path in (
            "/pr_merge",
            "/pr_close",
        ):  # the one writer is Pulls (merge token, or the ordinary one for a close)
            if not self.offers("/pulls"):
                raise Refused(404, "no such page")
            number = need("number")
            if not number.isdigit():
                raise Refused(400, "number is a pull request number")
            try:
                self.sub.pulls.merge(
                    int(number)
                ) if path == "/pr_merge" else self.sub.pulls.close(int(number), who)
            except Refusal as refusal:
                raise Refused(409, refusal.reason) from None
            return f"PR-{number}: {'merge' if path == '/pr_merge' else 'close'} sent to GitHub"
        if (
            path == "/meeting"
        ):  # the comment goes into the thread as ``[professor]``; a decision is also the lab's own section of the file
            meeting, _ = sub.find(Meeting, need("meeting"))
            if button not in ("comment", "decide") or meeting.thread_id is None:
                raise Refused(400, "comment or decide, on a meeting that has a thread")
            if button == "decide":  # first, so that a refused decision posts nothing
                try:
                    self.flow.meetings.record_decision(who, meeting.id, need("text"))  # type: ignore[union-attr]
                except Refusal as refusal:
                    raise Refused(409, refusal.reason) from None
            self.post(need("text"), int(meeting.thread_id))
            emit(sub.events, "meeting.professor_replied", meeting.id, f"{who} {'decided at' if button == 'decide' else 'wrote in'} meeting {meeting.id}: read its thread", data={"agent": meeting.invitees})  # fmt: skip
            return f"{meeting.id}: {'decision recorded' if button == 'decide' else 'comment posted'}"
        if path == "/agent":
            if button not in ("pause", "stop", "resume", "replace"):
                raise Refusal(
                    "invalid", "the buttons are pause, stop, resume and replace"
                )
            answer = self.control.command(button, {"agent": need("agent")})
            if not answer["ok"]:
                raise Refused(409, answer["reason"])
            return answer["reason"]
        if (
            path == "/away"
        ):  # Phase 3; ``Control.set_away`` refuses it at an earlier phase
            answer = self.control.command("away", {"state": button})
            if not answer["ok"]:
                raise Refused(409, answer["reason"])
            return answer["reason"]
        if (
            path
            in (
                "/digest_read",
                "/memo_read",
            )
        ):  # both write ``digest_read``; only one that targets a memo counts for one (``unread_memos``, D-285), so a digest's never hides a memo
            field, kind = (
                ("digest", Digest) if path == "/digest_read" else ("memo", Memo)
            )
            item, _ = sub.find(kind, need(field))
            append_decision(sub.decisions, kind="digest_read", by=who, target=item.id)
            return f"{item.id} marked read"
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
        refuses, the files are put back by a second commit, and the page says only :data:`SETTINGS_REFUSED` (the same for a
        ``lab.yaml`` that cannot be parsed); the text of the refusal is logged. A value the stand-in typed that is out of
        range is refused before anything is written, by a sentence about that value (:meth:`handle`). A kill between the steps leaves the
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
        released = {c.id for c in self.flow.trials.released_candidates()}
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
        # Round trip, so that the owner's comments, order and flow style stay (the first live run, 17 Dec 2026,
        # lost every comment of lab.yaml to safe_dump); only the extra spaces that align values are not kept.
        rt = ruamel.yaml.YAML()
        rt.Representer, rt.preserve_quotes, rt.width = LabYamlRepresenter, True, 4096
        try:
            raw = rt.load(file.read_text())
        except ruamel.yaml.YAMLError as error:  # a key twice, which PyYAML takes and ruamel refuses: the owner fixes it by hand; the error quotes a line of the file
            logger.warning(
                "settings of the stand-in: lab.yaml cannot be parsed: %s", error
            )
            raise Refused(409, SETTINGS_REFUSED) from None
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
            if raw.get(section) is None:  # missing, or written as an empty section
                raw[section] = {}
            raw[section][name] = value
        buffer = io.StringIO()
        rt.dump(raw, buffer)
        Settings.model_validate(
            yaml.safe_load(buffer.getvalue())
        )  # what is written: delta > 0, alpha in (0, 1), seeds >= 2, ranking keys known
        if "ranking.keys" in changes and not raw["ranking"]["keys"]:
            raise Refused(400, "ranking.keys names at least one key")
        if len(changes.get("rule_text", "")) > BODY_MAX_CHARS:
            raise Refused(400, f"the rule text is at most {BODY_MAX_CHARS} characters")
        paths = [file] + (
            [self.private / "acceptance" / "rule.md"] if "rule_text" in changes else []
        )
        before = {p: p.read_text() if p.exists() else None for p in paths}
        write_durable(file, buffer.getvalue(), 0o600)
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
            if (
                "detail" not in answer
            ):  # an error with a ``detail`` was logged by ``Control.command``; the reason of a ``ValueError`` is its text, logged here
                logger.warning("settings of the stand-in were not applied: %s", answer["reason"])  # fmt: skip
            raise Refused(409, SETTINGS_REFUSED)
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
