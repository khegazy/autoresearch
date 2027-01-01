"""The lab manager's control: the owner's commands, the usage pause and the watchdog (WP9c).

Research-grade code, one object. A :class:`Control` is built by ``serve`` (cold-start step 11)
and does four things, all through :class:`autoresearch.sessions.Sessions`, so ``serve`` stays
the only writer of the agents' records (interface specification Sections 1.1, 2.3, 7 and 9):

1. **Commands** (:meth:`Control.command`): ``pause``, ``stop``, ``resume``, ``replace``,
   ``reload``, ``away on|off`` and ``status``. Each answers ``{"ok": bool, "reason": str}``; the
   owner reaches them as ``POST /control/<command>`` on ``<sockets>/control.sock``
   (:func:`serve_control`), and the console's buttons will call the same methods.
2. **The usage rule** (:meth:`Control.usage_cycle`, spec Section 2.3, "Usage rule"). Agents
   write ``~/.lab/usage.json`` and can lie, so a reading from them may *pause* the lab but never
   unpause it; only the lab's own reading (``usage.lab_reading``) or the owner's ``resume``
   unpauses, and the agents then come back one at a time (``usage.resume_stagger_minutes``).
3. **Away mode** (:meth:`Control.set_away`, :meth:`Control.away_cycle`; Phase 3, spec Section 10, item 4). While the owner is away
   only ``away.max_students`` students run (the oldest slots), and a student whose problem-finishing report or live-meeting
   result waits for the professor stays paused until ``away off``. The state is ``state/away.json``, so a restart of ``serve`` keeps it.
4. **The watchdog** (:meth:`Control.watchdog_cycle`), every ``lab_manager.watchdog_minutes``
   inside ``serve``, because Perlmutter allows no scheduled check from outside: agents whose
   container died are started again, students without progress are reported, and low free
   memory is reported; an agent whose clone and home hold too much is told to delete files, and may not submit trials until it has.

The lab as a whole is paused or stopped when ``state/pause.json`` exists (:class:`PauseRecord`);
the submission package reads :func:`queue_held` to keep pending trials back. Everything else
is in the agents' resume records: a paused or stopped agent is ``paused`` or ``stopped`` with
a ``stop_reason`` that says who did it (``owner_pause``, ``owner_stop``, ``usage``,
``usage_dispute``, ``security``, ``crash_loop``, ``disk``, ``stalled``), so a restart of ``serve`` loses only the
queue of staggered resumes, which the next cycle rebuilds. The design, the departures from the
specification and what is unverified are in ``docs/design/control.qmd``.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import shlex
import shutil
import socket
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from autoresearch import rread
from autoresearch.agent import (
    FIRST_PROMPT,
    STANDIN_PROMPT,
    check_private,
    lab_name,
    read_claude_token,
    write_first_run_state,
)
from autoresearch.durable import JsonlLog, read_jsonl
from autoresearch.pings import SECRET_URL, emit
from autoresearch.proxy import Agent, serve_unix
from autoresearch.records import (
    PAUSE_CAUSES,
    PauseRecord,
    RunRecord,
    Time,
    pause_holds,
    read_pause,
    read_record,
)
from autoresearch.sessions import (
    CHECKER_ROLES,
    CHECKER_WAITING,
    FUTURE_SKEW_S,
    STALL_PAUSE_HOURS,
    AdmissionDelayed,
    ResumeRecord,
    Sessions,
    admission_order,
    free_memory_gib,
    is_over,
    pane_dead,
    role_of,
    run_tmux,
    stop_reason_of,
)
from autoresearch.trial import utc_now, write_durable

logger = logging.getLogger(__name__)

POLL_S = 30.0  # how often the usage files are read and the resume queue is looked at
OWN_READING_S = 900.0  # while paused, the lab takes its own reading this often (spec Section 2.3, rule 2)
DISPUTE_POINTS = 10.0  # spec Section 2.3, rule 4: the lab's reading this far below the pausing one is a dispute
WIND_DOWN_POLL_S = 2.0  # how often a wind-down waiting for an answer checks whether the lab manager is shutting down
SDK_TIMEOUT_S = 120.0  # the lab's own usage reading (one short `claude -p`)
PROBE_TIMEOUT_S = 120.0  # the probe session: to draw something at its start, and to answer a request (PROVISIONAL, S13)
PROBE_POLL_S = 2.0  # how often the probe session is looked at
NUDGES_WITHOUT_PROGRESS = 3  # PROVISIONAL (my reasoning): this many nudges of one agent in a row with no progress in between, then no more; each one reads the whole context again
WINDOWS = (
    "five_hour",
    "seven_day",
)  # the two limits of a reading (usage_reading.md Section 1)
HEARTBEAT_S = 60.0  # ``Control.heartbeat``: at most one request this often
HEARTBEAT_TIMEOUT_S = 5.0
PROBE_MESSAGE = "ok"  # the one word typed into it
USAGE_FILE_BYTES = 4096  # a usage file is a few hundred bytes
CRASH_LOOP = (
    3,
    6 * 3600,
)  # this many deaths within this many seconds stop restarting an agent
# Pauses and stops only the owner's ``resume <agent>`` ends (spec Section 7, C-29; Sections 2.3
# rule 4 and 6; Q-CTRL-4): a lab-wide pause, stop or resume leaves them as they are. A later
# owner ``pause <agent>`` or ``stop <agent>`` replaces a held reason (and a ``disk`` one: that pause
# is not held); no other pause does, so the backstop never turns a ``security`` pause into a
# ``disk`` one. After the owner's pause a lab-wide resume ends it (the owner has taken the agent
# over). ``disk`` is not held: a restarted agent is told to clean up again (Q-CTRL-8).
HELD = ("security", "usage_dispute", "crash_loop")
COMMANDS = {  # command -> the argument names it accepts
    "pause": {"agent", "hold_queue"}, "stop": {"agent", "hold_queue"}, "resume": {"agent"},
    "replace": {"agent"}, "reload": {"by"}, "away": {"state"}, "status": set(),
    "void-review": {"review", "reason"}, "boundary-test": {"problem", "target", "per_call"},
}  # fmt: skip
_stuck_reader: rread.Child | None = None  # a killed usage reader that has not ended yet
WIND_DOWN_TEXT = (
    "[lab] The owner is stopping the lab. Please finish your current step now and write a short note "
    "of where you are. When you are done, call the lab tool wound_down. "
    "You have {minutes:g} minutes; after that your session is ended and resumed later."
)
LIMIT_TEXTS = {
    "limit_reached": (
        "[lab] You have reached a limit of your assignment (tool calls or minutes). Please finish your current step now: if you can "
        "submit your record, do. When you are done, call the lab tool wound_down. You have {minutes:g} minutes; after that your session "
        "is ended and the lab writes the record."
    ),
    "budget_review": (
        "[lab] The review budget has no room for the run you asked for, and you have reached a limit. Please finish your current step now. "
        "If your record is complete, submit it now; otherwise stop. The lab resumes you after the extra review budget is approved. "
        "When you are done, call the lab tool wound_down. You have {minutes:g} minutes; after that your session is ended."
    ),
}  # a checker at its limit (spec Sec. 5.5.1, item 3); keyed by the ``stop_reason``
REPLACE_TEXT = (
    "[lab] Your approach has ended and a fresh student takes over your slot. Please finish your current step now. "
    "When you are done, call the lab tool wound_down. "
    "You have {minutes:g} minutes; after that your session is ended."
)


class UsageConfig(BaseModel):
    """The ``usage`` keys of ``lab.yaml`` (spec Section 2.3), with the spec's defaults.

    ``lab_reading`` is how the lab takes its own reading: ``sdk_usage`` (:func:`sdk_usage_reading`),
    ``probe_session`` (:func:`probe_session_reading`; ``docs/notes/plans/usage_reading.md`` Section 3) or ``none``.
    Proof S13 (16 Dec 2026, D-077) showed that ``claude -p /usage`` returns no limits with a ``setup-token`` token
    (it does with the owner's interactive login), while the probe session reads both windows; so the default is
    ``probe_session``. ``sdk_usage`` is kept for a login that does return them.

    ``probe_command`` (REHEARSAL ONLY; private repository only) replaces ``claude`` in the probe session, so that a
    rehearsal runs ``tests/fakes/claude.py`` as the probe. :func:`~autoresearch.agent.read_claude_token` accepts it
    only with the placeholder token, as for ``lab_manager.agent_command``.
    """

    model_config = ConfigDict(extra="forbid")
    pause_at: float = Field(95, gt=0, le=100)
    max_reading_age_minutes: float = Field(30, gt=0)
    resume_stagger_minutes: float = Field(5, ge=0)
    lab_reading: Literal["sdk_usage", "probe_session", "none"] = "probe_session"
    probe_command: list[str] | None = Field(None, min_length=1)


class AwayConfig(BaseModel):
    """``lab.yaml``'s ``away`` (spec Section 2.3, from Phase 3): how many students keep running while the owner is away, and which are paused first.

    ``newest_first`` pauses the students of the highest slot number first (``student3-g1`` before ``student1-g1``; a successor ``-g2`` is
    newer than its predecessor). The settings are not reloadable: a change needs a restart of ``serve``.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)
    max_students: int = Field(1, ge=0)
    pause_order: Literal["newest_first"] = "newest_first"


class AwayRecord(BaseModel):
    """``state/away.json``: when the owner left and, once back, when; the file stays after ``away off``, so the console can list the period's digests."""

    model_config = ConfigDict(extra="forbid", strict=True)
    since: Time
    until: Time | None = None


class Window(BaseModel):
    """One rate-limit window of a reading: the share of the limit used, in percent, and when it resets (Unix seconds)."""

    model_config = ConfigDict(extra="ignore", strict=True, frozen=True)
    used_percentage: float = Field(ge=0, le=100, allow_inf_nan=False)
    resets_at: float | None = Field(None, gt=0, allow_inf_nan=False)


class Reading(BaseModel):
    """A usage reading: ``~/.lab/usage.json`` of an agent (untrusted) or the lab's own (spec Section 3.4).

    Any other field is ignored. ``resets_at`` is ignored too, except in a reading the lab took itself, which the
    restart without the owner may schedule by (``usage_reading.md`` Section 4; Q-SEC-1 step 5): an agent's
    ``resets_at`` never schedules anything.
    """

    model_config = ConfigDict(extra="ignore", strict=True, frozen=True)
    at: Time
    five_hour: Window
    seven_day: Window

    @property
    def epoch(self) -> float:
        """The reading's time, seconds since the epoch."""
        return (
            datetime.strptime(self.at, "%Y-%m-%dT%H:%M:%SZ")
            .replace(tzinfo=UTC)
            .timestamp()
        )

    @property
    def peak(self) -> tuple[float, Literal["five_hour", "seven_day"]]:
        """The higher window's percentage and its name."""
        return max(
            (self.five_hour.used_percentage, "five_hour"),
            (self.seven_day.used_percentage, "seven_day"),
        )  # type: ignore[return-value]


def read_away(state: Path) -> AwayRecord | None:
    """Return ``state/away.json`` (the owner's latest away period; it is away while ``until`` is ``None``), or ``None`` if there never was one.

    Raises
    ------
    ValueError
        If the file exists but is not a valid record.
    """
    try:
        return AwayRecord.model_validate_json(
            (state / "away.json").read_bytes()[:65536]
        )
    except FileNotFoundError:
        return None


def queue_held(state: Path) -> bool:
    """Whether pending trials must stay back: the lab is paused with ``--hold-queue``, or for usage (spec Section 4, "pending" holds).

    An unreadable record holds the queue: pausing too much is the safe error.
    """
    try:
        pause = read_pause(state)
    except ValueError:
        return True
    return pause is not None and (pause.hold_queue or pause.cause == "usage")


def console_command(sockets: Path) -> str:
    """Return the owner's SSH command that forwards the console to ``localhost:8765`` (spec Section 7, "Where").

    Used by ``autoresearch status`` and by the ``login_node.txt`` that ``start`` writes (C-55).
    """
    return f"ssh -L 8765:{sockets}/console.sock {socket.gethostname()}"


def read_usage_files(homes: Mapping[str, Path]) -> dict[str, Reading | None]:
    """Read the agents' ``.lab/usage.json`` in a child process and return each valid :class:`Reading` (``None`` if absent or bad).

    Spec Section 9, R-READ: the files are agent-written, so ``serve`` does not open them. The
    ``files`` operation of :mod:`autoresearch.rread` opens each below the agent's home without
    following links and with a size cap. After :data:`rread.READ_TIMEOUT_S` the child is killed
    and nothing is read this time; a read stuck in the kernel cannot be interrupted, so the next
    call looks at the stuck child first and reads nothing while it lives (the source is "stalled").

    Raises
    ------
    TimeoutError
        If the child did not answer in time, or an earlier one is still stuck.
    RuntimeError
        If the child failed.
    """
    global _stuck_reader
    if _stuck_reader is not None and _stuck_reader.alive():
        raise TimeoutError("an earlier reader of the usage files is still stuck")
    child = rread.Child({"op": "files", "cap": USAGE_FILE_BYTES, "names": {"usage": [".lab", "usage.json"]}, "items": [{"trial": a, "folder": str(h)} for a, h in homes.items()]}, rread.READ_TIMEOUT_S)  # fmt: skip
    child.wait()
    if child.timed_out:
        _stuck_reader = (
            child  # not waited for: a read in the kernel ends only when it returns
        )
        raise TimeoutError("reading the usage files took too long")
    if child.returncode != 0:
        raise RuntimeError(f"the usage files reader failed: {child.stderr}")
    found = {line["trial"]: line["found"].get("usage") for line in child.lines}
    readings: dict[str, Reading | None] = {}
    for agent in homes:
        try:
            readings[agent] = Reading.model_validate(found[agent]) if found.get(agent) else None  # fmt: skip
        except (
            ValueError
        ) as error:  # agent text: say that it was refused, not what it said
            logger.warning("%s: usage.json is not a valid reading (%s)", agent, type(error).__name__)  # fmt: skip
            readings[agent] = None
    return readings


def sdk_usage_reading(claude_token: Path, home: Path) -> Reading | None:
    """Take the lab's own usage reading: ``claude -p /usage`` outside any container, as the lab manager (``usage.lab_reading: sdk_usage``).

    Proof S13 (16 Dec 2026, D-077) read ``rate_limits.limits[]`` (``kind``, ``percent``,
    ``resets_at``) from ``--output-format stream-json`` with the owner's interactive login, and
    nothing with a ``claude setup-token`` token: with such a token this reader always gives
    ``None``, which is why ``probe_session`` is the default. The command runs with a made-up home, the token
    only in its environment (never on a command line) and nothing of the lab mounted. Any
    failure gives ``None``; the lab then keeps the agents paused and raises
    ``usage.reading_missing``.

    Returns
    -------
    Reading or None
        The two windows' percentages, stamped now; ``None`` if Claude is missing, fails, or
        reports no five-hour or no seven-day window.
    """
    claude = shutil.which("claude")
    if claude is None:
        logger.error("claude is not on PATH: no lab-side usage reading")
        return None
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "CLAUDE_CODE_OAUTH_TOKEN": read_claude_token(claude_token), "DISABLE_AUTOUPDATER": "1"}  # fmt: skip  # a bad token file, or the rehearsal placeholder, is a ValueError: the configuration is wrong
    try:
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
        # ``-p`` never asks to trust its folder; the file settles the onboarding. It trusts the probe session's folder
        # (:func:`probe_session_reading`, same home): the file is never rewritten, so either reader's must serve both.
        write_first_run_state(home, home / "work")
        done = subprocess.run(  # noqa: S603
            [claude, "-p", "/usage", "--output-format", "stream-json", "--verbose"],
            env=env, cwd=home, capture_output=True, text=True, timeout=SDK_TIMEOUT_S, check=True,
        )  # fmt: skip
    except (subprocess.SubprocessError, OSError) as error:
        logger.error("the lab's own usage reading failed: %s", type(error).__name__)
        return None
    percent: dict[str, float] = {}

    def walk(
        node: object,
    ) -> None:  # any object with rate_limits.limits: [{kind, percent}]
        if isinstance(node, dict):
            limits = (
                node.get("rate_limits", {}).get("limits")
                if isinstance(node.get("rate_limits"), dict)
                else None
            )
            for limit in limits if isinstance(limits, list) else ():
                # the kinds S13 read (16 Dec 2026, D-077): ``session`` is the five-hour window, ``weekly_all``
                # the weekly one; ``weekly_scoped`` (one model) is not the plan's limit and is ignored
                window = {"session": "five_hour", "five_hour": "five_hour", "weekly_all": "seven_day", "seven_day": "seven_day"}.get(str(limit.get("kind"))) if isinstance(limit, dict) else None  # fmt: skip
                if (
                    window
                    and isinstance(limit.get("percent"), int | float)
                    and not isinstance(
                        limit["percent"], bool
                    )  # JSON true is no percentage
                    and 0 <= limit["percent"] <= 100
                ):
                    percent.setdefault(window, float(limit["percent"]))
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    for line in done.stdout.splitlines():
        try:
            walk(json.loads(line))
        except ValueError:
            continue
    if {"five_hour", "seven_day"} - percent.keys():
        logger.error(
            "the lab's own usage reading has no five-hour or no seven-day window"
        )
        return None
    return Reading(at=utc_now(), five_hour=Window(used_percentage=percent["five_hour"]), seven_day=Window(used_percentage=percent["seven_day"]))  # fmt: skip


def end_probe(sessions: Sessions) -> None:
    """End the lab's own probe session, ``<lab>--usage-probe``, by its exact name; nothing happens if there is none.

    The probe is needed during a usage pause only, so it is ended whenever such a pause ends (the lab's own reading,
    the owner's ``resume``, ``pause`` or ``stop``), at ``serve``'s shutdown, and at a cold start (one a crash left).
    """
    run_tmux(
        sessions.sockets,
        "kill-session",
        "-t",
        f"={lab_name(sessions.lab, 'usage-probe')}",
        check=False,
    )


def probe_session_reading(
    sessions: Sessions, probe_command: list[str] | None = None
) -> Reading | None:
    """Take the lab's own usage reading through a small Claude session of the lab's own (``usage.lab_reading: probe_session``).

    The method ``docs/notes/plans/usage_reading.md`` Section 3 proposes, because the owner's measurement
    (Section 1) found ``rate_limits`` only in the status line of a running interactive session, and only
    after that session's own reply. ``serve`` keeps one such session in tmux, outside every container, named
    ``<lab>--usage-probe``: every tool off, the status line of the agents (``hooks/status_line``, so one writer of the file), a made-up
    home, and the *agents'* token (Q-SEC-1: the account whose usage the agents spend), read by the shell from the
    token file, never on a command line. It is started when absent or dead and left running between readings
    (:meth:`Control.usage_cycle` ends it when the pause ends). A reading is: type one word and Enter into it with
    ``tmux send-keys``, then wait until the status line writes a file whose time (the transcript's, hence the
    reply's) is not older than the request. The reading is trusted, being the lab's own process's, and carries
    ``resets_at``, which the fallback restart uses.

    With ``probe_command`` (``usage.probe_command``, rehearsal only) that command and its arguments run instead of
    ``claude``, and the token file must hold the placeholder: everything else is as for a real probe.

    Proof S13 (16 Dec 2026, D-077) took a full reading this way with a ``setup-token`` token in 4 s, with the
    first-run state of :func:`~autoresearch.agent.write_first_run_state` in its home.

    Returns
    -------
    Reading or None
        The reading, or ``None`` (logged) if the session could not start or did not answer within
        :data:`PROBE_TIMEOUT_S`; the lab then keeps the agents paused, as for a failed ``sdk_usage`` reading.
    """
    name, home = lab_name(sessions.lab, "usage-probe"), sessions.root / "usage-reader"
    claude, status_line = (
        probe_command or [shutil.which("claude")],
        sessions.mounts["/opt/lab/hooks"] / "status_line",
    )
    if claude[0] is None:
        logger.error("claude is not on PATH: no lab-side usage reading")
        return None
    folder = (
        home / "work"
    )  # the session's folder, not the home itself: Claude Code keeps no trust of a home folder
    usage = home / ".lab" / "usage.json"
    try:
        folder.mkdir(
            mode=0o700, parents=True, exist_ok=True
        )  # a failure here is a failed reading, which the owner is told of
        write_first_run_state(home, folder)
        if (
            pane_dead(sessions.sockets, name) is not False
        ):  # no session, or its command has ended
            end_probe(sessions)  # a dead pane is kept by remain-on-exit
            # Run by the lab's own Python: the script's shebang names the image's, and the login node's may be too old (3.6 on Perlmutter).
            settings = json.dumps({"skipAutoPermissionPrompt": True, "statusLine": {"type": "command", "command": shlex.join([sys.executable, "-I", str(status_line)])}})  # fmt: skip
            read_claude_token(
                sessions.claude_token, real_claude=probe_command is None
            )  # refuses the placeholder without a probe_command and a real token with one; the shell below reads the file itself
            run_tmux(
                sessions.sockets, "new-session", "-d", "-s", name, "-c", str(folder), "--", "/usr/bin/env", "-i", f"HOME={home}", "PATH=/usr/bin:/bin",
                "DISABLE_AUTOUPDATER=1", "sh", "-c", 'CLAUDE_CODE_OAUTH_TOKEN="$(cat "$1")"; export CLAUDE_CODE_OAUTH_TOKEN; shift; exec "$@"',
                "sh", str(sessions.claude_token), *claude, "--tools", "", "--settings", settings,
            )  # fmt: skip
            deadline = time.monotonic() + PROBE_TIMEOUT_S
            while not run_tmux(
                sessions.sockets, "capture-pane", "-p", "-t", f"={name}:", check=False
            ).stdout.strip():  # drawn nothing yet
                if time.monotonic() > deadline:
                    raise TimeoutError("the probe session drew nothing")
                time.sleep(PROBE_POLL_S)
        sent = time.time()
        for keys in (["-l", PROBE_MESSAGE], ["Enter"]):
            run_tmux(sessions.sockets, "send-keys", "-t", f"={name}:", *keys)
        deadline = time.monotonic() + PROBE_TIMEOUT_S
        while time.monotonic() < deadline:
            try:
                reading = Reading.model_validate_json(
                    usage.read_bytes()[:USAGE_FILE_BYTES]
                )
                if reading.epoch >= sent - 1:  # "at" is whole seconds
                    return reading
            except (OSError, ValueError):  # no file yet, or half of one
                pass
            time.sleep(PROBE_POLL_S)
        raise TimeoutError("the probe session did not answer")
    except (subprocess.SubprocessError, OSError, TimeoutError) as error:
        logger.error(
            "the lab's own usage reading (probe session) failed: %s: %s",
            type(error).__name__,
            error,
        )
        return None


# One line of an agent's news, as ``LabView.items`` writes it: ``[<at>] <event> <subject>: <summary>`` (the owner of the format).
NEWS_LINE = re.compile(r"\[(\S+)\] (\S+) ")
# The one news an idle postdoc may wait for (:meth:`Control.wake`, spec Sec. 2.3 ``communication.postdoc_batch_minutes``, Plan L428): a student's request of a
# reason that blocks no one. A student waits on the others, so they wake the postdoc at once: ``approach_note`` (no trial before it is agreed),
# ``report_verdict`` (the report waits for its mark), ``more_budget`` (a budget stop), ``alert`` and ``fault`` (shared code or data is suspect),
# ``blocked`` and ``early_kill`` (in the first graduation run two students waited on one of each and the whole lab sat idle for 30 minutes, D-273);
# so does any other event (a reply, an approval, a meeting step, a check's result, the professor's message). It is matched at the start of a line, as ``LabView.items`` writes it: text an agent wrote after the summary cannot pass for it. ``tests/test_sessions2.py`` pins the split.
BATCHED_NEWS = re.compile(r"\[\S+\] request\.opened \S+: (?:problem_change|early_success|overlap|refinement) request from ")  # fmt: skip


def epoch(at: str) -> float:
    """Return seconds since the epoch of a journal time such as ``2026-12-13T05:00:00Z`` (:func:`~autoresearch.trial.utc_now`)."""
    return datetime.strptime(at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp()


def progress_times(notebook: Path, state: Path) -> dict[str, float]:
    """Return each agent's newest trial, checkpoint, finding, report or request, in seconds since the epoch (Plan L1088).

    Trials are ``state/runs/*/run.json`` (the file's age is the submission; its ``student`` is
    the agent); checkpoints, findings, reports and requests are the notebook records whose
    ``originator`` is the agent, dated by ``created_at``. A request (an approach note, a report or a question to the
    postdoc opens one) is not in the plan's list; without it a student that waited on the postdoc through three nudges
    was never woken again, not even by the postdoc's answer (the live run of 18 Dec 2026, D-081). The postdoc writes none of these: its progress is its
    newest act, a decision (a mark, a budget; ``decisions.jsonl``, ``by: postdoc``) or a reply or agreement to a student
    (``state/events.jsonl``, ``request.replied`` with ``data.by: postdoc``); a request the lab closes on its own is none
    (D-078). A record that fails validation is skipped and logged.
    """
    found: dict[str, float] = {}

    def note(agent: str | None, when: float) -> None:
        if agent:
            found[agent] = max(found.get(agent, 0.0), when)

    for path in state.glob("runs/*/run.json"):
        try:
            note(
                RunRecord.model_validate_json(path.read_bytes()).student,
                path.stat().st_mtime,
            )
        except (OSError, ValueError) as error:
            logger.warning(
                "%s: skipped for the progress check (%s)", path, type(error).__name__
            )
    for pattern in (
        "problems/*/checkpoints/*.md",
        "findings/*.md",
        "problems/*/reports/*.md",
        "requests/*.md",
    ):
        for path in notebook.glob(pattern):
            try:
                record, _ = read_record(notebook, str(path.relative_to(notebook)))
                note(record.originator, datetime.strptime(record.created_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp())  # fmt: skip
            except (OSError, ValueError) as error:
                logger.warning(
                    "%s: skipped for the progress check (%s)",
                    path,
                    type(error).__name__,
                )
    for log, mine in (
        (notebook / "decisions.jsonl", lambda d: d.get("by") == "postdoc"),
        (state / "events.jsonl", lambda e: e.get("event") == "request.replied" and (e.get("data") or {}).get("by") == "postdoc"),
    ):  # fmt: skip
        try:
            for entry in read_jsonl(log):
                if mine(entry):
                    note("postdoc", datetime.strptime(entry["at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp())  # fmt: skip
        except (OSError, ValueError, KeyError, TypeError) as error:
            logger.warning("%s: skipped for the postdoc's progress check (%s)", log, type(error).__name__)  # fmt: skip
    return found


class Control:
    """The owner's commands, the usage rule and the watchdog of one lab (see the module docstring).

    Parameters
    ----------
    sessions : Sessions
        The lab's agents; its ``config`` and ``agents`` are replaced by ``reload``.
    events : JsonlLog
        ``state/events.jsonl`` (:func:`autoresearch.pings.emit`).
    usage : UsageConfig
        ``lab.yaml``'s ``usage``.
    add_agent : Callable[[Agent], None]
        Gives a new agent its proxy socket and returns when it is bound (``replace``).
    reload : Callable[[str], str]
        Called with who asked (``owner``, or ``stand_in`` from the console's settings form); re-reads
        ``lab.yaml``, applies what can change while running and returns a summary (raises
        ``ValueError`` for a change that needs a restart); ``serve`` builds it.
    progress : Callable[[], Mapping[str, float]]
        Each agent's newest progress time (:func:`progress_times`).
    clock : Callable[[], float]
        Seconds since the epoch; a fake in tests. ``serve`` passes ``time.time``.
    sockets : pathlib.Path
        The sockets folder, for ``status``.
    finished : Callable[[], Mapping[str, str]]
        ``{student: handoff note path}`` of the students to replace at an approach end
        (:meth:`~autoresearch.lab_view.LabView.finished_students`), :meth:`retire`.
    abandon : Callable[[str, str], str]
        Called with the old and the new student id when a student is replaced: closes the requests the old one left open and tells the
        postdoc (:meth:`~autoresearch.flow_tools.FlowTools.close_replaced`, under the lab's lock). Returns the notice, or ``""``.
    in_flight : Callable[[], bool]
        Whether a trial the agents can see or a candidate is in flight (:meth:`~autoresearch.lab_view.LabView.in_flight`), :meth:`idle`.
    held : Callable[[str], str]
        The id of a request in which the postdoc holds a student, or ``""`` (:meth:`~autoresearch.lab_view.LabView.held`), :meth:`idle`.
    over_limit : Callable[[str], str | None]
        Why a checker must stop, ``limit_reached`` or ``budget_review``, or ``None`` (:meth:`~autoresearch.checkers.Checkers.over_limit`), :meth:`end_checkers`.
    checking : Callable[[str], bool]
        Whether a checker has an open assignment (one made and no record written yet): only such a checker is at work for the stall clock (:meth:`idle`).
    void_review : Callable[[str, str], str], optional
        Called with a review id and the owner's reason, under the lab's lock: voids the review (:meth:`~autoresearch.checkers.Checkers.void_review`, D-180).
        Raises ``ValueError`` for a refusal. ``None``: a lab without code review refuses the command.
    away : AwayConfig, optional
        ``lab.yaml``'s ``away``, given by ``serve`` from ``lab.phase`` 3; ``None`` at an earlier phase, where ``away`` is refused.
    awaiting : Callable[[], set[str]]
        The agents that wait for the professor: a problem-finishing report he has not marked, a live meeting he was asked to
        (:meth:`~autoresearch.lab_view.LabView.awaiting_professor`); :meth:`away_cycle`.
    away_summary : Callable[[str], str], optional
        Called by ``away off`` with the start of the away period, under the lab's lock: writes the one summary digest of the period and returns its id
        (:func:`autoresearch.digest.write_digest`). ``None``: a lab without trial tools writes none.

    Attributes
    ----------
    queue : list[tuple[float, str]]
        Agents waiting to be started, ``(not before, agent id)``; filled by ``resume`` and by an
        unpause, emptied by :meth:`drain`.
    """

    def __init__(
        self,
        sessions: Sessions,
        events: JsonlLog,
        usage: UsageConfig,
        add_agent: Callable[[Agent], None],
        reload: Callable[[str], str],
        progress: Callable[[], Mapping[str, float]],
        sockets: Path,
        clock: Callable[[], float] = time.time,
        finished: Callable[[], Mapping[str, str]] = dict,
        abandon: Callable[[str, str], str] = lambda old, new: "",
        in_flight: Callable[[], bool] = bool,
        held: Callable[[str], str] = lambda student: "",
        evaluating: Callable[[str], object] = lambda student: False,
        over_limit: Callable[[str], str | None] = lambda agent: None,
        checking: Callable[[str], bool] = lambda agent: True,
        void_review: Callable[[str, str], str] | None = None,
        away: AwayConfig | None = None,
        awaiting: Callable[[], set[str]] = set,
        boundary_test: Callable[[str, int, int | None], str] | None = None,
        batch_seconds: Callable[[], float] = float,
        away_summary: Callable[[str], str] | None = None,
    ) -> None:
        self.batch_seconds = batch_seconds
        self.over_limit, self.checking, self.void_review, self.boundary_test = (
            over_limit,
            checking,
            void_review,
            boundary_test,
        )
        self.away_summary = away_summary
        self.away, self.awaiting = away, awaiting
        self._start_failed: set[str] = (
            set()
        )  # agents whose start failed: not queued again by the cycle, until the owner's ``resume``
        self._ending: set[str] = set()  # checkers :meth:`end_checkers` is stopping now
        self.sessions, self.events, self.usage, self.finished, self.abandon = (
            sessions,
            events,
            usage,
            finished,
            abandon,
        )
        self.add_agent, self.reload, self.progress, self.sockets, self.clock = (
            add_agent,
            reload,
            progress,
            sockets,
            clock,
        )
        self.state, self.in_flight, self.held, self.evaluating = (
            sessions.state,
            in_flight,
            held,
            evaluating,
        )
        self.queue: list[tuple[float, str]] = []
        # The idle checks (:meth:`idle`): when something was last in flight, and the start of the last idle spell reported, of the
        # lab and of each student. Kept in memory: a restart of ``serve`` resumes every agent with a turn, which starts a new spell.
        self._busy_at, self._lab_idle_reported = self.clock(), -1.0
        self._idle_reported: dict[str, float] = {}
        self._idle_sent: dict[
            str, float
        ] = {}  # when each idle ping (a student's, or ``lab``'s) last went out, to repeat it (L1)
        self._heartbeat_at = self._heartbeat_logged = (
            0.0  # the last request, and the last failure logged (``heartbeat``)
        )
        self._stall = (
            -1.0,
            0.0,
            0.0,
        )  # the start of the last stall spell that raised ``lab.stalled``, when its first one went out and when its last one did (L2)
        self._guard_logged: dict[
            str, float
        ] = {}  # when a failed check of ``idle`` (``in_flight``, a checker's limit) was last logged: once an hour each
        self._guard_failed = False  # a check of this cycle of ``idle`` failed: ``_stall_check`` warns but does not pause
        self._pause_at: float | None = (
            None  # when the lab pauses itself if nothing changes (``_stall_check``), for the idle pings' text
        )
        self._running_since: dict[
            str, float
        ] = {}  # when ``idle`` first saw each student running: one started or resumed just now has had no time to make progress
        self._progress: dict[
            str, float
        ] = {}  # ``progress`` as last read, and when: the notebook is read at most every ``lab_idle_minutes``
        self._progress_read = 0.0
        self._lock = threading.RLock()  # pause.json and the queue
        self._replace_lock = threading.RLock()  # one ``replace`` at a time
        self._retire_pool = ThreadPoolExecutor(
            max_workers=4
        )  # a replace waits for the agent's wind-down: not in the cycle's thread
        self._retiring: dict[
            str, Future[Exception | None]
        ] = {}  # students whose replace under :meth:`retire` is under way
        self._ignore_before = 0.0  # readings dated before the last unpause are old news
        # When a fresh reading was last seen (None: none since the start or the last unpause).
        self._last_fresh: float | None = None
        self._last_cycle: float | None = (
            None  # the time of the previous ``usage_cycle``, to measure the time all agents were idle
        )
        self._missing = (
            False  # usage.reading_missing was raised and no reading has come since
        )
        self._next_own = 0.0
        self._next_watchdog = 0.0
        self._deaths: dict[str, deque[float]] = {}
        # The watchdog's and the nudge bound's ``agent.no_progress`` are remembered across a restart of ``serve``: an agent with one
        # newer than its last progress is still stuck, and raising it again would wake the postdoc again (D-096).
        stuck, last = read_jsonl(self.events.path), self.progress()
        self._no_progress: set[str] = {e["subject"] for e in stuck if e["event"] == "agent.no_progress" and epoch(e["at"]) > last.get(e["subject"], 0.0)}  # fmt: skip
        self._memory_low = False
        self._stalled = False  # lab.io_stalled was raised and the usage files have not been read since
        self.last_usage: tuple[str, dict[str, Reading | None]] | None = (
            None  # the time and the readings of the last successful ``usage_cycle`` read
        )
        self._folders: rread.Child | None = (
            None  # the folder measurement of the last watchdog cycle; a stuck one is not started again
        )
        self._folders_stalled = False  # lab.io_stalled (source folders) was raised and a measurement has not completed since
        self._unsure: set[str] = (
            set()
        )  # agents whose last folder measurement was inconclusive
        self._paused_for_disk: set[str] = (
            set()
        )  # agents the backstop paused; still marked, told again once restarted
        self._starting: set[str] = set()  # agents :meth:`drain` is starting now
        self._pause_unreadable = False  # ``lab.io_stalled`` (source ``pause``) was raised and ``state/pause.json`` has not been read since
        # Agent -> ``stopped_at`` of the HELD pause the owner's ``resume <agent>`` ended; a later pause is not ended by it. (What lets
        # an agent run through a lab-wide pause is in the pause record, ``PauseRecord.resumed``: a restart of ``serve`` keeps it.)
        self._owner_resumed: dict[str, str | None] = {}

    # ------------------------------------------------------------------------- commands

    def command(self, name: str, args: Mapping[str, Any]) -> dict[str, Any]:
        """Run the owner's command ``name`` with ``args``; return ``{"ok": bool, "reason": str}`` (spec Section 7), and ``"detail"`` too for an error that is not a sentence.

        A refusal the lab wrote as a sentence for a person (a ``ValueError`` or ``KeyError``: an unknown name or argument, a
        wrong type, an agent that does not exist, a move the agent's state does not allow) is ``ok: False`` with that
        sentence as ``reason``. Every other error (a ``RuntimeError``, which includes ``SessionStartError`` and
        :class:`~autoresearch.sessions.ResumeRecordError`, an ``OSError``, a pydantic ``ValidationError``, a bug) may hold
        a path, a line of a file or the output of podman or git, and the professor may be a stand-in agent that must not
        see such text (R-VIEW). It is answered with one fixed ``reason`` that names only the error type, and the full text
        is logged once (a warning, or the traceback for an unexpected exception). Nothing is raised.

        Who reads which key: ``reason`` is for every reader, and the console shows it and nothing else. ``detail`` is the
        text that was logged; only the owner's command line (``control.sock``) prints it, and the console never shows it.
        """
        try:
            if name not in COMMANDS:
                raise ValueError(
                    f"no command {name!r}; the commands are {', '.join(sorted(COMMANDS))}"
                )
            if unknown := set(args) - COMMANDS[name]:
                raise ValueError(f"{name} takes no argument {sorted(unknown)[0]!r}")
            agent = args.get("agent")
            if (
                not (agent is None or isinstance(agent, str))
                or not isinstance(args.get("by", ""), str)
                or not isinstance(args.get("hold_queue", False), bool)
            ):
                raise ValueError(
                    "agent must be a string, by a string and hold_queue true or false"
                )
            if name == "replace" and agent is None:
                raise ValueError("replace needs an agent")
            if name == "void-review":
                if self.void_review is None:
                    raise ValueError("this lab has no code review")
                if not all(isinstance(args.get(k), str) and args[k].strip() for k in ("review", "reason")):  # fmt: skip
                    raise ValueError(
                        "void-review needs a review id and a reason, both text"
                    )
                return {
                    "ok": True,
                    "reason": self.void_review(args["review"], args["reason"]),
                }
            if name == "boundary-test":
                if self.boundary_test is None:
                    raise ValueError("this lab has no trial tools")
                if not (
                    isinstance(args.get("problem"), str)
                    and type(args.get("target")) is int
                    and type(args.get("per_call", 1)) is int
                    and args.get("per_call", 1) >= 1
                ):
                    raise ValueError(
                        "boundary-test needs a problem id (text), a target (whole number) and, if given, a per_call of at least 1"
                    )
                return {
                    "ok": True,
                    "reason": self.boundary_test(
                        args["problem"], args["target"], args.get("per_call")
                    ),
                }
            if name == "away":
                return {"ok": True, "reason": self.set_away(args.get("state"))}
            if name == "reload":
                return {"ok": True, "reason": self.reload(args.get("by", "owner"))}
            if name == "status":
                return {"ok": True, "reason": self.status()}
            if name == "replace":
                return {"ok": True, "reason": self.replace(agent)}
            if name == "resume":
                return {"ok": True, "reason": self.resume(agent)}
            method = self.pause if name == "pause" else self.stop
            return {
                "ok": True,
                "reason": method(agent, hold_queue=args.get("hold_queue", False)),
            }
        except Exception as error:
            # The lab wrote the text of a ``ValueError`` or ``KeyError`` for a person. Every other error may hold a path, a
            # line of a file or the output of podman or git; pydantic's error is a ``ValueError`` that quotes its input.
            if isinstance(error, ValueError | KeyError) and not isinstance(error, ValidationError):  # fmt: skip
                return {"ok": False, "reason": str(error.args[0] if isinstance(error, KeyError) else error)}  # fmt: skip
            # the error and what it was raised from (``replace`` wraps the start's error in one)
            causes, cause = [], error
            while cause is not None:
                causes.append(f"{type(cause).__name__}: {cause}")
                cause = cause.__cause__
            detail = "; caused by ".join(causes)
            if isinstance(
                error, RuntimeError | OSError | ValidationError
            ):  # the expected ones: no traceback
                logger.warning("command %s failed: %s", name, detail)
            else:
                logger.exception("command %s failed: %s", name, detail)
            return {"ok": False, "reason": f"the command failed ({type(error).__name__}); the lab manager's log has the error", "detail": detail}  # fmt: skip

    def is_away(self) -> bool:
        """Whether away mode is on (Phase 3). An unreadable ``state/away.json`` counts as on, so that nothing starts by mistake; ``away off`` rewrites it."""
        try:
            record = read_away(self.state)
        except ValueError:
            return self.away is not None
        return self.away is not None and record is not None and record.until is None

    def away_blocks(self, agent: str) -> bool:
        """Whether away mode keeps ``agent`` from starting now (Phase 3): a student that waits for the professor (:attr:`awaiting`), or one that would make more than ``away.max_students`` students run.

        Asked by :meth:`start_blocked` (:meth:`drain`, so the owner's lab-wide ``resume``, the usage rule's resume
        and ``away off`` all pass it, and :meth:`replace`, and so :meth:`retire`) and by the owner's ``resume <student>``.
        """
        if not (self.is_away() and role_of(agent) == "student"):
            return False
        running = [a for a, r in self.sessions.load()[0].items() if r.state == "running" and role_of(a) == "student"]  # fmt: skip
        return agent in self.awaiting() or len(running) >= self.away.max_students

    def start_blocked(self, agent: str) -> bool:
        """Whether ``agent`` may not start now: a lab-wide pause or stop is in force (``state/pause.json``), or away mode keeps it back (:meth:`away_blocks`).

        The one test of every start that is not the owner's ``resume <agent>``: :meth:`drain` (the queue) and :meth:`replace` (and so
        :meth:`retire`). The owner's ``resume <agent>`` may bring one agent back during a lab-wide pause; it is in ``PauseRecord.resumed``
        (it stays there, so the watchdog leaves it running) until the next pause of that agent or lab-wide pause or stop (:meth:`_stop_agents`).
        A file that cannot be read counts as a pause (:meth:`held_by_pause`), so nothing starts by mistake.
        """
        return self.held_by_pause(agent) or self.away_blocks(agent)

    def held_by_pause(self, agent: str) -> bool:
        """Whether a lab-wide pause or stop is in force and the owner has not resumed ``agent`` by name since it began (:func:`~autoresearch.records.pause_holds`).

        A ``state/pause.json`` that cannot be read holds every start, and the owner is told once, not once for each agent and cycle: ``lab.io_stalled`` (source
        ``pause``) names the file and the cure (the lab-wide ``resume`` removes it), and is raised again only after a read has worked. Agents that run keep
        running (:meth:`stop_if_paused` cannot tell how to end them) and are still watched (refused calls, no progress), but one whose session died is not started again (:meth:`watchdog_cycle`), the rules
        that read the record (usage, the checkers' start, the replacement at an approach end, the idle report) wait (:meth:`cycle`), and the cold start
        (:meth:`Sessions.start_in_order`) logs one line and starts nothing. The usage rule therefore pauses nobody until the owner's ``resume`` or ``stop``.
        """
        try:
            held = pause_holds(self.state, agent)
        except ValueError as error:
            if not self._pause_unreadable:
                self._pause_unreadable = True
                emit(self.events, "lab.io_stalled", "pause", f"state/pause.json cannot be read: no agent starts, and the usage and stall rules are off, until you run `resume` (it removes the file): {error}", data={"source": "pause"})  # fmt: skip
            return True
        self._pause_unreadable = False
        return held

    def _set_resumed(self, agent: str, resumed: bool) -> None:
        """Add ``agent`` to ``PauseRecord.resumed`` (the owner's ``resume <agent>``) or take it out (a later pause or stop of it); nothing if the lab is not paused as a whole."""
        with (
            self._lock
        ):  # the lab-wide stop and resume write and remove the file under it
            if (pause := read_pause(self.state)) is not None:
                names = [a for a in pause.resumed if a != agent] + ([agent] if resumed else [])  # fmt: skip
                write_durable(self.state / "pause.json", pause.model_copy(update={"resumed": names}).model_dump_json(indent=2) + "\n")  # fmt: skip

    def stop_if_paused(self, agent: str) -> bool:
        """If ``agent`` runs although a lab-wide pause or stop is in force and the owner did not resume it by name, end it; return whether it did (the caller queues it).

        Called right after a start that :meth:`start_blocked` allowed (:meth:`replace`, :meth:`drain`) and by :meth:`watchdog_cycle` for every running
        agent, which catches the starts of the cold start (:meth:`Sessions.resume_all` skips its agents while the file exists, but one that began before it is
        running) and the agents of a crash in the middle of a stop.

        The check of :meth:`start_blocked` and the start are not one step, so a ``stop`` that writes ``state/pause.json`` between them leaves the
        agent running. The ``stop`` reads the records after it writes the file (:meth:`_stop_agents`), so it ends an agent whose start finished
        before that, and this ends the one whose start finishes after it: between them no start escapes. The agent is recorded as the lab-wide
        command recorded it (``PauseRecord.ends_as``, read from the file, so a restart of ``serve`` changes nothing): the lab-wide ``resume`` or the
        usage rule's end of the pause then starts it.
        """
        with self.sessions._lock(
            agent
        ):  # the record is read under the lock the stop takes: a pause of this one agent that landed since the caller read it (``security``) is not overwritten
            if self.sessions.read_record(agent).state != "running":
                return False
            with self._lock:  # the lab-wide ``resume`` removes the file under it
                if not self.held_by_pause(agent):
                    return False
                try:
                    state, reason = read_pause(self.state).ends_as
                except ValueError:  # unreadable, and reported by ``held_by_pause``: how to end the agent is unknown, so it runs on; nothing starts
                    return False
            self.sessions.stop(agent, reason=reason, state=state)
        logger.warning("%s started as the lab was paused; ended again", agent)
        return True

    def set_away(self, state: object) -> str:
        """Turn away mode ``on`` or ``off`` (the owner's ``away``, Phase 3; spec Section 10, item 4); return what changed.

        ``state/away.json`` is written first, so a crash leaves the lab away; the event ``away.on`` or ``away.off`` follows and
        :meth:`away_cycle` pauses or resumes the students. ``off`` also takes the students that :meth:`drain` held back while
        away out of the queue and queues them again with the rest, so that they start one every ``usage.resume_stagger_minutes``.
        A file that cannot be read counts as away (:meth:`is_away`) and either command overwrites it.

        Raises
        ------
        ValueError
            If the lab runs an earlier phase, ``state`` is not ``on`` or ``off``, or the lab is in that state already.
        """
        if self.away is None:
            raise ValueError(
                "away mode is Phase 3 and this lab runs an earlier phase (lab.phase)"
            )
        if state not in ("on", "off"):
            raise ValueError("away needs state on or off")
        if (state == "on") == self.is_away():
            raise ValueError(f"away mode is already {state}")
        record = None
        with contextlib.suppress(ValueError):  # an unreadable file keeps no start time
            record = read_away(self.state)
        summary = None
        if state == "off" and record and self.away_summary:
            try:  # before the away record is cleared, so a crash leaves the lab away and the repeated ``away off`` finishes it; a failure is logged and does not keep the owner away
                summary = self.away_summary(record.since)
            except Exception:
                logger.exception("away off: the summary of the away period could not be written")  # fmt: skip
        now = utc_now()
        write_durable(self.state / "away.json", AwayRecord(since=record.since if state == "off" and record else now, until=None if state == "on" else now).model_dump_json() + "\n")  # fmt: skip
        emit(
            self.events,
            f"away.{state}",
            "lab",
            f"the owner is {'away' if state == 'on' else 'back'}",
            data={"summary": summary} if summary else None,
        )
        held: list[str] = []
        if state == "off":
            with self._lock:
                held = [a for _, a in self.queue if role_of(a) == "student"]
                self.queue = [(t, a) for t, a in self.queue if a not in held]
        changed = self.away_cycle(held)
        return (
            f"away mode is {state}; {'paused' if state == 'on' else 'resuming'}: {', '.join(changed) or 'nobody'}"
            + (
                f"; the summary of your away period is digest {summary}"
                if summary
                else ""
            )
        )

    def away_cycle(self, held: Iterable[str] = ()) -> list[str]:
        """Make the students match away mode (Phase 3); return the students paused (away) or queued to resume (back).

        **Away.** A running student is paused (``stop_reason`` ``away``) when it waits for the professor (:attr:`awaiting`:
        its problem-finishing report is unmarked, or its live meeting is open), and the running students beyond the first
        ``away.max_students`` by slot number are paused too, the newest first. A student starts again only through
        :meth:`drain`, which asks :meth:`away_blocks`; the postdoc, the checkers and the stand-in are never paused. Urgent
        pings go on as routed (``pings.routes``).

        **Back.** Students paused ``away`` that nothing has queued, and ``held`` (the students :meth:`set_away` took out of
        the queue), are queued one every ``usage.resume_stagger_minutes`` (:meth:`_requeue_orphans`). Checked every cycle, so a
        restart of ``serve`` after ``away off`` finishes the resume.
        """
        if self.away is None:
            return []
        records, _ = self.sessions.load()
        if not self.is_away():
            return self._requeue_orphans(records, "away", held)
        waiting = self.awaiting()
        running = sorted((a for a, r in records.items() if r.state == "running" and role_of(a) == "student"), key=lambda a: [int(n) for n in re.findall(r"\d+", a)])  # fmt: skip
        free = [a for a in running if a not in waiting]
        to_pause = [a for a in running if a in waiting] + free[
            self.away.max_students :
        ][::-1]
        return [a for a in to_pause if self._try(self.pause, a, reason="away") is None]

    def _requeue_orphans(
        self, records: Mapping[str, Any], reason: str, extra: Iterable[str] = ()
    ) -> list[str]:
        """Queue, one every ``resume_stagger_minutes``, the agents paused for ``reason`` (``usage`` or ``away``) that nothing has queued, and ``extra``; return them in admission order.

        The one piece that ends a usage pause or away mode whose queue a restart of ``serve`` lost. Not while the lab is paused as
        a whole, and not an agent whose start failed (:meth:`drain` reported it once): it stays paused until the owner's ``resume``.
        """
        with self._lock:
            busy = {a for _, a in self.queue} | self._starting | self._start_failed
        back = {a for a, r in records.items() if (r.state, r.stop_reason) == ("paused", reason) and a not in busy} | set(extra)  # fmt: skip
        try:
            paused = read_pause(self.state) is not None
        except ValueError:  # a file that cannot be read counts as a pause (:meth:`held_by_pause`): nothing is queued, and the error does not reach ``away off``
            paused = True
        if paused or not back:
            return []
        self._queue_staggered(list(back), self.clock())
        return admission_order(back)

    def known(self, agent: str | None) -> dict[str, ResumeRecord]:
        """Return the agents whose records can be read; with ``agent`` given, first refuse one that is not among them.

        The one check behind the "no agent" answer of ``pause``, ``stop``, ``resume`` and ``replace``. An agent without a folder,
        without its ``resume.json`` yet, or whose own record cannot be read is not among the records. The agent is refused before the command's own lookups and before its lock; ``Sessions.load``
        opens every record, the unreadable one included, and no error is raised or logged for a record that cannot be read.

        Raises
        ------
        ValueError
            If ``agent`` is not an agent id, or has no readable record.
        """
        records, _ = self.sessions.load()
        if agent is not None:
            role_of(agent)
            if agent not in records:
                raise ValueError(f"no agent {agent!r}")
        return records

    def _stop_agents(
        self,
        agent: str | None,
        hold_queue: bool,
        *,
        state: str,
        reason: str,
        wind_down: bool,
        trigger: dict[str, Any] | None = None,
    ) -> str:
        """End the sessions of one agent or the whole lab, in parallel, and record the lab-wide pause."""
        if agent is not None and hold_queue:
            raise ValueError("--hold-queue holds the whole lab's queue; give no agent")
        cause = (
            reason if reason in PAUSE_CAUSES else "command"
        )  # the pause record's and ``lab.paused``'s cause
        if (
            agent is None
        ):  # first, so that a crash in the middle still leaves the lab paused, and before the records are read: an agent whose start began earlier is then in them, or ends itself (:meth:`stop_if_paused`)
            with self._lock:
                if (
                    cause != "command" and read_pause(self.state) is not None
                ):  # the lab's own pause (usage, stall): the check of its caller was made before the usage files were read, and the owner's ``pause`` or ``stop`` that came meanwhile stands
                    return f"the lab is paused already; {reason} changed nothing"
                if reason != "usage":
                    end_probe(
                        self.sessions
                    )  # the pause it replaces, if a usage pause, ends here
                write_durable(self.state / "pause.json", PauseRecord(cause=cause, since=utc_now(), hold_queue=hold_queue, trigger=trigger, reason=reason).model_dump_json(indent=2) + "\n")  # fmt: skip
        records = self.known(agent)
        wanted = [agent] if agent else list(records)
        # Running agents, and paused ones whose pause this one replaces (an owner's pause over a usage
        # pause changes the reason; a stop ends the pause). A usage pause never replaces another
        # pause, and a HELD pause is replaced only by the owner's pause or stop of that one agent
        # (not by a lab-wide command, the backstop or the security monitor).
        todo = [
            a for a in wanted
            if records[a].state == "running" or (
                records[a].state == "paused" and reason != "usage"
                and (records[a].stop_reason not in HELD or (agent is not None and reason in ("owner_pause", "owner_stop")))
                and not (state == "paused" and records[a].stop_reason == reason))
        ]  # fmt: skip
        if agent is not None and not todo:
            raise ValueError(f"{agent} is {records[agent].state}; nothing to do")
        with self._lock:  # a start that drain has not begun yet is called off too
            self.queue = [(t, a) for t, a in self.queue if a not in wanted]
            self._starting -= set(wanted)
            for a in wanted:  # a later pause or stop of one agent is a new one: the owner's earlier ``resume <agent>`` does not exempt it from it
                self._owner_resumed.pop(a, None)
            if (
                agent is not None
            ):  # (a lab-wide one wrote a record with no exemptions); not for a pause file that cannot be read: a security pause must not fail for it
                with contextlib.suppress(ValueError):
                    self._set_resumed(agent, False)
        with ThreadPoolExecutor(max_workers=max(1, len(todo))) as pool:
            done = list(pool.map(lambda a: self._try(self._stop_one, a, records[a].state, reason=reason, state=state, wind_down=self.wind_down if wind_down else None), todo))  # fmt: skip
        failed = [f"{a}: {e}" for a, e in zip(todo, done, strict=True) if e]
        if agent is None:
            emit(self.events, "lab.paused", "lab", f"the lab was {'paused' if state == 'paused' else 'stopped'}: {reason}", data={"cause": cause, **(trigger or {})})  # fmt: skip
        text = f"{len(todo) - len(failed)} of {len(todo)} agents {state}" + (
            "; the queue is held" if hold_queue else ""
        )
        if failed:
            raise RuntimeError(f"{text}; failed: {'; '.join(failed)}")
        return text

    def _stop_one(
        self,
        agent: str,
        was: str,
        *,
        reason: str,
        state: str,
        wind_down: Callable[[str, float], bool] | None,
    ) -> None:
        """``Sessions.stop`` of ``agent``, unless the stop is done: the record already says ``state`` and ``reason`` and its session is gone (:meth:`stop_if_paused` ended an agent that ``drain`` started from the state it was read in, as this same command would have), or it was ``running`` when the records were read and has been ended since."""
        with self.sessions._lock(agent):
            now = self.sessions.read_record(agent)
            if ((now.state, now.stop_reason) == (state, reason) and not self.sessions.is_running(agent)) or (was == "running" and now.state != "running"):  # fmt: skip
                return  # (a record that says so while its session still runs is not done: ``Sessions.stop`` refuses it, and the stop is reported as failed)
            self.sessions.stop(agent, reason=reason, state=state, wind_down=wind_down)

    @staticmethod
    def _try(
        function: Callable[..., object], *args: object, **kwargs: object
    ) -> Exception | None:
        try:
            function(*args, **kwargs)
        except (
            Exception
        ) as error:  # one agent's failure must not keep the others running
            logger.error(
                "%s failed: %s", getattr(function, "__name__", function), error
            )
            return error
        return None

    def pause(
        self,
        agent: str | None = None,
        *,
        hold_queue: bool = False,
        reason: str = "owner_pause",
        trigger: dict[str, Any] | None = None,
    ) -> str:
        """Suspend ``agent`` or every agent: end each session at once and record ``paused`` with ``reason`` (the owner's ``pause``, the usage rule, the proxy's security pause).

        The session is ended without a wind-down (a pause must be quick, and Claude saves its
        conversation as it goes); the container is ended after SIGTERM and 10 s. Jobs go on
        unless ``hold_queue``. For the whole lab ``state/pause.json`` is written first. Called by
        ``pings.RefusalMonitor`` as ``pause(agent, reason="security")``.

        Raises
        ------
        ValueError
            If the agent is unknown or is not running or paused, or ``hold_queue`` is given with an agent.
        RuntimeError
            If an agent could not be paused; the others were.
        """
        return self._stop_agents(
            agent,
            hold_queue,
            state="paused",
            reason=reason,
            wind_down=False,
            trigger=trigger,
        )

    def stop(self, agent: str | None = None, *, hold_queue: bool = False) -> str:
        """Wind down and end ``agent`` or every agent, recorded ``stopped`` (resumable; the owner's ``stop``).

        Each agent is asked (through the_lab.api, from the ``lab_manager`` identity) to finish its
        step and write a note, and gets ``lab_manager.stop_grace_minutes`` to answer
        (:meth:`wind_down`); the agents are wound down in parallel. Raises as :meth:`pause`.
        """
        return self._stop_agents(
            agent, hold_queue, state="stopped", reason="owner_stop", wind_down=True
        )

    def wind_down(self, agent_id: str, seconds: float) -> bool:
        """Ask a running agent to finish its step and wait up to ``seconds`` for its answer (``Sessions.stop``'s callback).

        PROPOSED protocol, untested with a real agent (the spec only says the agent is asked
        to finish and write a note, Plan L751): a message from the ``lab_manager`` identity asks the
        agent to call the lab tool ``wound_down`` (:meth:`autoresearch.lab_view.LabView.wound_down`) when it
        is done; Q-CTRL-1 (c), which replaced the nonce file of option (a). A call is logged like any tool
        call. The lab registers the question (``Sessions.winding_down``) *before* it posts the message, and
        only a call made while it is registered answers it, so a call made earlier, or for another stop, has
        no effect. The agent sees the message when it next calls the_lab.api or while it waits there; an agent
        that is *idle* (its turn ended, :meth:`Sessions.nudge`) calls nothing, so it is nudged once with the
        text as its prompt (``nudge(..., wind_down=True)``; the nudge's own definition of idle, no minimum
        interval, not counted by :meth:`wake`; the ``wind_down`` file keeps it from being repeated after a restart
        of ``serve``). A working agent is not nudged. The stand-in has no lab tools and is not asked. Returns whether the agent answered in time. The registration
        is in memory, the wind-down itself is not: :meth:`Sessions.stop` keeps its deadline in a file, and
        :meth:`finish_wind_downs` asks again after a crash of the lab manager.
        """
        if role_of(agent_id) == "standin":
            return False
        answered = self.sessions.winding_down.setdefault(agent_id, threading.Event())
        answered.clear()
        try:
            record = self.sessions.read_record(
                agent_id
            )  # written before the call: ``replaced`` says what follows
            text = (REPLACE_TEXT if record.state == "replaced" else LIMIT_TEXTS.get(record.stop_reason, WIND_DOWN_TEXT)).format(minutes=seconds / 60)  # fmt: skip
            reply = self.sessions.api.post(
                "/api/v1/messages", json={"to": f"agent:{record.lab_api_agent_id}", "text": text},
                headers={"X-Agent-Id": self.sessions.lab_manager_api_id()},
            )  # fmt: skip
            if reply.status_code >= 300:
                logger.error(
                    "%s: the wind-down message was refused (%s)",
                    agent_id,
                    reply.status_code,
                )
                return False
            try:  # an idle agent looks at no message: resume it with the text, once per wind-down
                self.sessions.nudge(agent_id, text, wind_down=True)
            except Exception:
                logger.exception("%s: the wind-down nudge failed", agent_id)
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline and not self.sessions.stopping.is_set():
                if answered.wait(
                    min(WIND_DOWN_POLL_S, max(deadline - time.monotonic(), 0))
                ):
                    return True
            return False
        finally:
            self.sessions.winding_down.pop(agent_id, None)

    def resume(self, agent: str | None = None) -> str:
        """Start the paused and stopped agents again (the owner's ``resume``), in admission order, at once.

        With no agent: every ``paused`` or ``stopped`` agent except a :data:`HELD` pause or a
        successor that ``replace`` left unstarted (a ``created`` agent that a ``replaced`` record names as its predecessor; a student of the cold start that never started is resumed), and
        the lab-wide pause ends (``state/pause.json`` is removed, the queue is no longer held). Each unstarted successor is then made by ``replace`` again, which is repeatable
        and gives it its proxy socket again: a replace during a pause queues it, and a later stop, a restart of ``serve`` or ``away off`` can lose that entry. With an agent: that
        agent only, which also clears a usage dispute or a security pause of it (its record no
        longer says paused, so its usage file counts again). The owner's resume is the
        one thing that ends a usage pause besides the lab's own reading. An agent that cannot
        start for lack of memory waits in the queue; each cycle tries again.

        Raises
        ------
        ValueError
            If the agent is unknown, ``replaced``, running, a checker whose assignment is over (``submitted`` or ``limit_reached``), or a replace successor never started (run ``replace`` again).
        """
        records = self.known(agent)
        # Replace successors that never started (the socket was refused): successor -> the agent it replaces.
        unstarted = {new: a for a, r in records.items() if r.state == "replaced" and (new := self.sessions.successor(a)) in records and records[new].stop_reason == "created"}  # fmt: skip
        if agent is not None:
            if records[agent].state == "replaced":
                raise ValueError(f"{agent} was replaced and cannot be resumed")
            if records[agent].state == "running":
                raise ValueError(f"{agent} is running")
            if role_of(agent) in CHECKER_ROLES and is_over(records[agent]):
                raise ValueError(
                    f"{agent} is a checker whose assignment is over ({records[agent].stop_reason}); it cannot be resumed"
                )
            if self.away_blocks(agent):
                raise ValueError(f"{agent} is held while you are away; run `away off`")
            if agent in unstarted:
                raise ValueError(f"{agent} is the successor of {unstarted[agent]} and was never started (its proxy socket was refused); run replace {unstarted[agent]} again")  # fmt: skip
        # A checker waiting for a slot, or done, starts only through ``start_checkers`` (one session per role, spec Sec. 5.5.1).
        queued = {
            a
            for a, r in records.items()
            if role_of(a) in CHECKER_ROLES
            and (
                is_over(r)
                or (r.state == "stopped" and r.stop_reason in CHECKER_WAITING)
            )
        }
        wanted = (
            [agent]
            if agent
            else [
                a
                for a, r in records.items()
                if r.state in ("paused", "stopped")
                and a not in unstarted
                and a not in queued
            ]
        )  # drain decides which of them may start (a HELD pause only for the owner's resume <agent>)
        with self._lock:
            now = self.clock()
            self._start_failed -= set(wanted)  # the owner asks again
            if agent is not None:
                self._owner_resumed[agent] = records[agent].stopped_at
                with contextlib.suppress(
                    ValueError
                ):  # a pause file that cannot be read holds every start (:meth:`held_by_pause`, which tells the owner): the agent stays queued and held until the lab-wide ``resume``; the error holds the file's path and is not the answer
                    self._set_resumed(
                        agent, True
                    )  # the pause file keeps it, so a restart of ``serve`` does not undo it
            self.queue += [
                (now, a)
                for a in admission_order(wanted)
                if a not in {q for _, q in self.queue}
            ]
            if agent is None:
                (self.state / "pause.json").unlink(missing_ok=True)
                self._ignore_before, self._last_fresh = now, None
                end_probe(self.sessions)
        if (
            agent is None
        ):  # a successor made and never started (a replace during the pause whose queue entry a later stop or a restart of ``serve`` lost, or a refused socket): ``replace`` again; first, so that ``drain`` finds it running
            for old in unstarted.values():
                self._try(self.replace, old)
        started, waiting = self.drain()
        return f"started {', '.join(started) or 'nobody'}" + (
            f"; waiting for memory: {', '.join(waiting)}" if waiting else ""
        )

    def replace(self, agent: str, cause: str = "owner_replace") -> str:
        """Replace a student for good (the owner's ``replace``; students only, pending Q-SESS-1): wind it down, deregister it, make its successor, give the successor its proxy socket, start it.

        ``cause`` (a key of :data:`~autoresearch.sessions.REPLACE_CAUSES`) is kept in the old student's record for the console (D-281): the owner's command is
        ``owner_replace``, :meth:`retire` gives ``approach_ended``; a replace a crash interrupted keeps the cause its record already holds.

        The student is asked to wind down first, and has ``stop_grace_minutes`` to answer (:meth:`wind_down`,
        :data:`REPLACE_TEXT`), whoever asks: the owner's command, or :meth:`retire` at an approach end (G30). Nothing
        else is done for the old student: its trials run on and stay charged to it and its approach (the successor owns those of a handed approach, :meth:`~autoresearch.submission.Submission.owners`); its open
        requests are closed with the reason "agent replaced" and the postdoc is told, once
        (``abandon``, :meth:`~autoresearch.flow_tools.FlowTools.close_replaced`; Q-FLOW-2, D-073); the successor starts with none
        of them. The successor's first prompt points at the handoff note its predecessor wrote, if it wrote one (:meth:`Sessions.start`, from
        ``state/agents/<old>/handoff``; the owner's command has no note of its own to give).

        If the successor's socket cannot be made, only this command fails: the owner is told
        (``agent.died`` about the successor), the successor stays ``stopped`` as ``created`` and
        ``replace <agent>`` again tries the socket again (:meth:`Sessions.replace`).

        One command runs at a time (``_replace_lock``; a replace is rare and the owner's): a
        second one, such as the owner's retry while the first waits for the socket, waits, and
        then finds the successor started and is refused ("already replaced"). A successor that
        has started meanwhile is not started again.

        Raises
        ------
        ValueError
            If ``agent`` has no readable record (:meth:`known`), is not a student, or its successor has started already.
        ResumeRecordError
            If the successor's record exists and cannot be read.
        RuntimeError
            If the successor's proxy socket could not be made, or the successor could not be started (a ``ValueError`` or
            ``OSError`` of the start, its cause; its text may name a path, which :meth:`command` does not show).
        """
        self.known(agent)
        with self._replace_lock:
            new = self.sessions.replace(agent, cause=cause, wind_down=self.wind_down)
            self.abandon(agent, new)
            try:
                self.add_agent(self.sessions.proxy_agent(new))
            except Exception as error:
                text = f"{new} could not get its proxy socket ({type(error).__name__}: {error}); the replace was refused and {new} stays stopped; run replace {agent} again"  # fmt: skip
                emit(self.events, "agent.died", new, text, data={"agent": new})
                raise RuntimeError(text) from error
            try:
                with self.sessions._lock(
                    new
                ):  # the check and the start are one step: a ``drain`` that starts the queued successor meanwhile (the lab-wide ``resume`` then ``replace``) is not followed by a second start
                    blocked = self.start_blocked(
                        new
                    )  # a lab-wide pause or stop, or away mode (the kept students may continue): ``resume`` or ``away off`` starts it
                    if (
                        not blocked
                        and self.sessions.read_record(new).stop_reason == "created"
                    ):  # not started by a nested retry
                        self.sessions.start(
                            new
                        )  # its first message points at the predecessor's handoff note, if one wrote it (:meth:`Sessions.start`)
                        blocked = self.stop_if_paused(
                            new
                        )  # a lab-wide stop that came while it started
                if blocked:
                    with self._lock:
                        self.queue.append(
                            (self.clock(), new)
                        )  # ``retire`` skips a successor that is queued
                    return f"{agent} was replaced by {new}; {new} waits until the lab is resumed or you are back"
            except AdmissionDelayed as delay:
                with self._lock:
                    self.queue.append((self.clock(), new))
                return (
                    f"{agent} was replaced by {new}; {new} waits for memory ({delay})"
                )
            except (
                ValueError,
                OSError,
            ) as error:  # such as the check of the private token file, which names the file's path: ``command`` shows a ``ValueError`` as it is, so it is made an error it does not show
                raise RuntimeError(f"{new} could not be started") from error
            return f"{agent} was replaced by {new}, which is running"

    def status(self) -> str:
        """Return a plain-text summary: the lab's pause, each agent, the queue, free memory, the control and console sockets."""
        records, errors = self.sessions.load()
        try:
            pause = read_pause(self.state)
        except ValueError as error:
            pause = None
            logger.error("pause.json: %s", error)
        lines = [
            f"lab {self.sessions.lab}: " + (f"paused for {pause.cause} since {pause.since}" + ("; queue held" if pause.hold_queue else "") if pause else "not paused as a whole"),
        ]  # fmt: skip
        lines += [
            f"  {a}: {r.state}"
            + (f" ({reason})" if (reason := stop_reason_of(r)) else "")
            for a, r in records.items()
        ]
        lines += [f"  {a}: record unreadable" for a in errors]
        lines.append(
            f"waiting to start: {', '.join(a for _, a in self.queue) or 'nobody'}"
        )
        try:
            lines.append(
                f"free memory {free_memory_gib():.1f} GiB (admission needs {self.sessions.config.admission_min_free_gib:g})"
            )
        except RuntimeError as error:
            lines.append(f"free memory unknown ({error})")
        if (self.sockets / "console.sock").exists():
            lines.append(f"console: {console_command(self.sockets)}")
        return "\n".join(lines)

    # -------------------------------------------------------------------------- cycles

    def drain(self) -> tuple[list[str], list[str]]:
        """Start the queued agents that are due; return ``(started, still waiting for memory)``.

        An entry is taken off the queue before its agent starts, so two callers never start
        one agent twice. The check and the start hold the agent's lock: an agent that a pause
        or stop has called off since (it left ``_starting``), that is no longer ``paused`` or
        ``stopped`` (the owner or the watchdog got there first; ``Sessions.start`` of a running
        agent would restart it), or whose pause is :data:`HELD` and not the one the owner's
        ``resume <agent>`` ended, is dropped. This is the one place that decides whether an
        agent may start again, whoever paused it and whenever. A start that fails for another reason is logged, reported to the
        owner as ``agent.died``, and not tried again (until the owner's ``resume``: ``_start_failed``).
        """
        started: list[str] = []
        waiting: list[str] = []
        with self._lock:
            now = self.clock()
            due = sorted(
                (e for e in self.queue if e[0] <= now), key=lambda entry: entry[0]
            )  # stable: admission order within a time
            self.queue = [(t, a) for t, a in self.queue if t > now]
            self._starting |= {a for _, a in due}
        for when, agent in due:
            try:
                # One step against a pause, as in Sessions.revive.
                with self.sessions._lock(agent):
                    record = self.sessions.read_record(agent)
                    with self._lock:
                        called_off = agent not in self._starting or (
                            record.stop_reason in HELD
                            and self._owner_resumed.get(agent, "") != record.stopped_at
                        )
                    if called_off or record.state not in ("paused", "stopped"):
                        continue
                    if self.start_blocked(
                        agent
                    ):  # kept back until the lab-wide ``resume`` or ``away off`` (``set_away`` queues it again then)
                        with self._lock:
                            self.queue.append((when, agent))
                        continue
                    self.sessions.start(agent)
                    if self.stop_if_paused(
                        agent
                    ):  # a lab-wide stop came while it started: back in the queue
                        with self._lock:
                            self.queue.append((when, agent))
                        continue
                started.append(agent)
            except AdmissionDelayed:
                with self._lock:
                    # Not if a pause called it off meanwhile.
                    if agent in self._starting:
                        waiting.append(agent)
                        self.queue.append((when, agent))
            except Exception as error:
                logger.error("%s did not start: %s", agent, error)
                with self._lock:
                    self._start_failed.add(
                        agent
                    )  # held: the cycle does not queue it again (:meth:`_requeue_orphans`)
                emit(
                    self.events,
                    "agent.died",
                    agent,
                    f"{agent} could not be started: {error}",
                    data={"agent": agent},
                )
            finally:
                with self._lock:
                    self._starting.discard(agent)
        return started, waiting

    def usage_cycle(self) -> None:
        """Apply the usage rule once (spec Section 2.3, "Usage rule", rules 1 to 5).

        1. **Pause.** Read the running agents' usage files; a fresh reading with either
           window at or above ``pause_at`` pauses every agent (not while the lab is already
           paused as a whole: the owner's or an earlier pause stands).
        2. **Missing.** After the first reading since the start, no fresh reading for
           ``max_reading_age_minutes`` raises ``usage.reading_missing`` once. Time between two cycles in which every
           running agent (the stand-in apart) was idle is taken off that age: none of them can write a reading (D-092).
        3. **Unpause.** While paused for usage, the lab takes its own reading every
           15 minutes. Both windows below ``pause_at`` end the pause and queue the paused agents
           one every ``resume_stagger_minutes``. A failed reading raises ``usage.reading_missing``
           once and leaves the agents paused.
        4. **Dispute.** If the lab's reading is more than 10 points below the reading that
           caused the pause, that agent alone stays paused as ``usage_dispute`` (its file is
           ignored until the owner resumes it) and ``usage.reading_disputed`` is raised.

        Agents paused for usage that nothing will resume (a restart of ``serve`` between the
        end of the pause and the last start) are queued again.
        """
        now, config = self.clock(), self.usage
        previous, self._last_cycle = self._last_cycle, now
        records, _ = self.sessions.load()
        pause = read_pause(self.state)
        paused_for_usage = [
            a
            for a, r in records.items()
            if r.state == "paused" and r.stop_reason == "usage"
        ]
        self._requeue_orphans(records, "usage")
        running = [
            a
            for a, r in records.items()
            if r.state == "running" and role_of(a) != "standin"
        ]  # the stand-in has no usage file here
        if running and pause is None:
            try:
                files = read_usage_files(
                    {a: self.sessions.root / "agents" / a / "home" for a in running}
                )
            except TimeoutError as error:
                if not self._stalled:  # once, until a read succeeds
                    self._stalled = True
                    emit(
                        self.events,
                        "lab.io_stalled",
                        "usage",
                        f"the usage files cannot be read: {error}",
                        data={"source": "usage"},
                    )
                return
            self._stalled = False
            with self._lock:
                self.last_usage = (
                    utc_now(now),
                    files,
                )  # for the console's Agents page, which reads no agent file itself
            fresh = {
                a: r for a, r in files.items()
                if r is not None and self._ignore_before < r.epoch <= now + FUTURE_SKEW_S and now - r.epoch <= config.max_reading_age_minutes * 60
            }  # fmt: skip
            if fresh:
                self._last_fresh, self._missing = now, False
            elif self._last_fresh is not None and all(a in self.sessions.idle_since for a in running):  # fmt: skip
                # Every agent is idle, so none can write a reading: the night of 17-18 Dec 2026 raised this alert twice for that
                # alone (D-092). Only the idle time is taken off the gap (not a reset), so working time before an idle moment still counts.
                # ``idle_since`` is in memory: after a restart of ``serve`` the old rule applies until each agent's next Stop hook.
                self._last_fresh += now - (previous or now)
            elif (
                self._last_fresh is not None
                and not self._missing
                and now - self._last_fresh > config.max_reading_age_minutes * 60
            ):
                self._missing = True
                emit(
                    self.events,
                    "usage.reading_missing",
                    "usage",
                    "no agent has written a fresh usage reading",
                )
            if fresh:
                (percent, window), agent = max(((r.peak, a) for a, r in fresh.items()))
                if percent >= config.pause_at:
                    self.pause(
                        reason="usage",
                        trigger={"agent": agent, "window": window, "percent": percent},
                    )
        elif (
            pause is not None
            and pause.cause == "usage"
            and config.lab_reading != "none"
            and now >= self._next_own
        ):
            self._next_own = now + OWN_READING_S
            own = (probe_session_reading(self.sessions, config.probe_command) if config.lab_reading == "probe_session" else sdk_usage_reading(self.sessions.claude_token, self.sessions.root / "usage-reader"))  # fmt: skip
            fallback = False
            if own is None:
                if not self._missing:
                    self._missing = True
                    emit(
                        self.events,
                        "usage.reading_missing",
                        "usage",
                        "the lab's own usage reading failed; the agents stay paused",
                    )
                # Fallback (usage_reading.md Section 4; Q-SEC-1 step 5): restart after the reset time of the window that
                # caused the pause, as the lab itself last read it, if that reset lay after the pause began (an older
                # reading names a window that has ended). Trusts no agent's file; an agent's file only pauses.
                try:
                    last = Reading.model_validate_json((self.state / "lab_reading.json").read_bytes()[:USAGE_FILE_BYTES])  # fmt: skip
                except (OSError, ValueError):  # none yet, or damaged: no fallback
                    last = None
                window = (pause.trigger or {}).get("window")
                windows = [window] if window in WINDOWS else WINDOWS
                began = (
                    datetime.strptime(pause.since, "%Y-%m-%dT%H:%M:%SZ")
                    .replace(tzinfo=UTC)
                    .timestamp()
                )
                resets = [
                    r
                    for w in windows
                    if last and (r := getattr(last, w).resets_at) and r > began
                ]
                fallback = (
                    bool(resets) and now >= max(resets) + FUTURE_SKEW_S
                )  # the same tolerance of clocks
            else:
                write_durable(
                    self.state / "lab_reading.json", own.model_dump_json() + "\n"
                )
            if fallback or (own is not None and own.peak[0] < config.pause_at):
                if own is not None:
                    self._missing = False
                # The reading took seconds, in which the owner may have paused, stopped or resumed:
                # only a usage pause that still stands is ended, and only for agents still paused for it.
                records, _ = self.sessions.load()
                pause = read_pause(self.state)
                if pause is None or pause.cause != "usage":
                    return
                paused_for_usage = [a for a in paused_for_usage if a in records and (records[a].state, records[a].stop_reason) == ("paused", "usage")]  # fmt: skip
                trigger = pause.trigger or {}
                if own is not None and trigger.get("agent") in records and trigger.get("percent", 0) - getattr(own, trigger.get("window", "five_hour")).used_percentage > DISPUTE_POINTS:  # fmt: skip
                    agent = trigger["agent"]
                    # Not if the owner stopped or replaced it since.
                    if records[agent].state == "paused":
                        self.sessions.stop(
                            agent, reason="usage_dispute", state="paused"
                        )
                        emit(self.events, "agent.paused", agent, f"{agent} is paused alone: its usage file is disputed", data={"agent": agent, "cause": "usage_dispute"})  # fmt: skip
                    emit(self.events, "usage.reading_disputed", agent, f"{agent}'s usage file said {trigger['percent']:g}%, the lab's reading is lower", data={"agent": agent})  # fmt: skip
                    paused_for_usage = [a for a in paused_for_usage if a != agent]
                with self._lock:
                    if (now_pause := read_pause(self.state)) is None or now_pause.cause != "usage":  # fmt: skip
                        return  # pause.json is written under this lock: the owner's pause came first
                    # No agent has replied since.
                    self._ignore_before, self._last_fresh = now, None
                    (self.state / "pause.json").unlink(missing_ok=True)
                    self._queue_staggered(paused_for_usage, now)
                end_probe(self.sessions)

    def wake(self) -> None:
        """Nudge each idle agent that has news (G24, Q-WAKE-1 (a)): wake an agent whose turn ended when something addressed to it happened, or whose lab tools did not start (D-112).

        "Something addressed to it" is what the agent's ``PostToolUse`` hook would say at its next tool call
        (``Sessions.catch_up_events``, the one filter of ``LabView.items``: the end of its own trial, a mark, an
        answer, an approval, an alert, its own ``agent.stop_gate_exhausted``, and for the postdoc ``request.opened``: a
        student's request, report or approach note, and ``request.replied``, a reply in a request's thread, for the other side; D-078; and for a student ``budget.allocated``, its share of a problem, before which it may stop; D-081); an idle agent makes no tool call,
        so the lab resumes it instead. :meth:`Sessions.nudge` decides whether the agent is idle and keeps the
        minimum interval, so N events in a burst give one nudge. Messages through the_lab.api are not
        journal events and are not seen here (a student's ``the-lab wait <experiment label>`` returns on one; S2).

        **A bound.** An agent that is nudged and goes idle again with no progress (:func:`progress_times`, the
        watchdog's own definition) would be nudged for ever, each time reading its whole context again, and
        "Stop gate exhausted, nudge" would repeat every ``nudge_min_minutes``. After
        :data:`NUDGES_WITHOUT_PROGRESS` nudges in a row with no progress in between the agent is nudged no more
        and ``agent.no_progress`` is raised (unless the watchdog has raised it already); progress, or news that came after its last nudge
        (other than its own ``agent.stop_gate_exhausted``: the postdoc's answer to a stuck student, D-096), starts the
        count again. The count and the time of the last nudge are
        ``state/agents/<id>/nudges``, so a restart of ``serve`` keeps them.

        **The stand-in** has no lab socket, so it has neither ``idle_since`` nor journal events. Its news is a ping file in
        its inbox newer than the time of its last nudge (in ``nudges``, so a restart of ``serve`` keeps it, and a ping the stand-in
        missed before the restart wakes it once); this cheap test comes before :meth:`Sessions.nudge`, which takes the lock, and
        which decides whether it is idle by the file its own Stop hook touches (D-091). The nudge text is ``STANDIN_PROMPT``. The
        bound above does not apply to it: each of its nudges needs a new ping, so there are no repeated nudges without news, and
        a bound would silence it for good; its count stays 0.

        **Batching** (Plan L428, ``communication.postdoc_batch_minutes``, read live through ``batch_seconds``; 0 is no batching): the postdoc is
        nudged no more often than once per batch for news that is only :data:`BATCHED_NEWS`, so each ordinary request does not start a turn;
        any other news wakes it as above, and a nudge carries all the news waiting, so the batch is read together.
        """
        now = self.clock()
        for agent, record in self.sessions.load()[0].items():
            standin = role_of(agent) == "standin"
            file = self.state / "agents" / agent / "nudges"
            try:
                count, at = json.loads(file.read_text())
            except (OSError, ValueError):  # none yet, or a damaged one: start again
                count, at = 0, 0.0
            if standin:
                news = any(p.stat().st_mtime > at for p in (self.sessions.work_dir(agent) / "inbox").glob("*.json"))  # fmt: skip
            else:
                # an idle agent whose lab tool server never listed its tools since its start (Claude Code gave up on it) has no lab
                # tools for the rest of its session; its news may have come by its hook. A nudge starts the session again (D-112).
                news = agent in self.sessions.idle_since and (self.sessions.catch_up_events(agent, record.last_event_seq) or ([] if agent in self.sessions.tools_listed else ["its lab tools did not start"]))  # fmt: skip
            if not news:
                continue
            if role_of(agent) == "postdoc" and now - at < self.batch_seconds() and all(BATCHED_NEWS.match(line) for line in news):  # fmt: skip
                continue  # only ordinary requests, and the postdoc read news less than a batch ago: they wait for the next batch (Plan L428)
            # The bound starts again on the agent's own progress, or on news newer than the last nudge that is not its own Stop gate
            # release: the postdoc's answer in its request is the postdoc's progress, so only the news can free a student held at the
            # bound (D-096). Time, not the delivery, decides: an agent that ends its turn without a tool call never acknowledges its news.
            if count and not standin and (self.progress().get(agent, 0.0) > at or any((m := NEWS_LINE.match(line)) and m[2] != "agent.stop_gate_exhausted" and epoch(m[1]) > at for line in news)):  # fmt: skip
                count = 0
            if count >= NUDGES_WITHOUT_PROGRESS:
                if (
                    count == NUDGES_WITHOUT_PROGRESS
                ):  # the owner is told once, until the agent makes progress
                    said = self.sessions.last_words(
                        agent, record.session_id
                    )  # before the count moves on, so the event is not lost
                    write_durable(file, json.dumps([count + 1, at]))
                    if agent not in self._no_progress:
                        self._no_progress.add(agent)
                        emit(self.events, "agent.no_progress", agent, f"{agent} was nudged {count} times with no progress in between and is nudged no more", data={"agent": agent, "text": said})  # fmt: skip
                continue
            try:
                if self.sessions.nudge(agent, STANDIN_PROMPT if standin else FIRST_PROMPT):  # fmt: skip
                    write_durable(file, json.dumps([0 if standin else count + 1, now]))
            except Exception:
                logger.exception("%s: the nudge failed", agent)

    def retire(self) -> list[Future[Exception | None]]:
        """Replace each student whose approach has ended and whose handoff note is written by a fresh one (G30, D-049, D-050, Q-FLOW-1 (a)).

        ``finished`` names the students that wrote a handoff note at an approach end
        (:meth:`~autoresearch.lab_view.LabView.finished_students`). One is replaced when it still runs, or when a
        crash left its replacement unfinished (the record says ``replaced`` and the successor is missing or
        ``stopped`` as ``created``); a student already replaced and its successor started is left alone, so the
        replacement happens once. Not while the lab is paused: a successor would start through the pause. The
        replacement is :meth:`replace`, the owner's command: it asks the student to wind down and
        waits up to ``stop_grace_minutes``, and then waits for sockets and memory, so it runs in a worker thread, never
        in the cycle's (a usage pause must not wait for it); a student whose replacement is under way is not started
        again. Returns the futures of the replacements begun by this call (each ends with its error, or ``None``).
        """
        if read_pause(self.state) is not None:
            return []
        records, _ = self.sessions.load()
        begun = []
        for student in self.finished():
            record = records.get(student)
            if record is None or record.state not in ("running", "replaced"):
                continue
            successor = records.get(self.sessions.successor(student))
            if record.state == "replaced" and successor and (successor.state, successor.stop_reason) != ("stopped", "created"):  # fmt: skip
                continue
            with self._lock:
                if self.sessions.successor(student) in {
                    q for _, q in self.queue
                }:  # made, and waiting to start (away mode, or memory)
                    continue
            with self._lock:
                if student in self._retiring:
                    continue
                self._retiring[student] = future = self._retire_pool.submit(self._try, self.replace, student, "approach_ended")  # fmt: skip
            future.add_done_callback(lambda _, s=student: self._retiring.pop(s, None))
            begun.append(future)
        return begun

    def start_checkers(self) -> None:
        """Start the checkers the queue admits (spec Sec. 5.5.1, item 2): per role the oldest waiting one when the role's slot is free.

        Not while the lab is paused. Each gets its proxy socket and goes through :meth:`drain`, which asks for memory and reports a start that
        fails. A checker that failed to start is not tried again until the next cold start (``Sessions.checker_queue``).
        """
        if read_pause(self.state) is not None:
            return
        with self._lock:
            queued = {q for _, q in self.queue} | self._starting
        for agent_id in self.sessions.checker_queue(self.sessions.load()[0]):
            if agent_id not in queued:
                self.add_agent(self.sessions.proxy_agent(agent_id))
                with self._lock:
                    self.queue.append((self.clock(), agent_id))

    def end_checkers(self) -> None:
        """Stop each running checker that is over its limit, in a worker thread (a wind-down waits for the agent: not in the cycle's), and tell the owner (spec Sec. 5.5.1, item 3).

        The session is stopped with the reason ``over_limit`` gave (``limit_reached``, or ``budget_review``, which writes no record and keeps the assignment
        open). Then ``checker.limit_reached`` goes to the owner, and, for ``budget_review``, as news to the postdoc (``data.agent``). ``Checkers.step``
        writes the lab's record once the wind-down has ended.
        """
        for agent_id, record in self.sessions.load()[0].items():
            if (
                record.state != "running"
                or role_of(agent_id) not in CHECKER_ROLES
                or agent_id in self._ending
                or not (reason := self.over_limit(agent_id))
            ):
                continue
            self._ending.add(agent_id)

            def end(agent_id: str = agent_id, reason: str = reason) -> None:
                try:
                    self.sessions.stop(
                        agent_id, reason=reason, wind_down=self.wind_down
                    )
                    emit(self.events, "checker.limit_reached", agent_id, f"{agent_id} reached a limit of its assignment ({reason})", data={"checker": agent_id, "reason": reason, **({"agent": "postdoc"} if reason == "budget_review" else {})})  # fmt: skip
                finally:
                    self._ending.discard(agent_id)

            self._retire_pool.submit(self._try, end)

    def finish_wind_downs(self) -> list[str]:
        """Cold start, after ``resume_all``: finish the wind-downs that a crash of the lab manager interrupted; return the agents.

        Each agent in :meth:`Sessions.pending_wind_downs` had its record written (``stopped`` or ``replaced``) and its
        wind-down kept in ``state/agents/<id>/wind_down`` (the deadline); the cold start did not end it
        (:meth:`Sessions.resume_all` leaves such agents alone). An agent that is still there is asked again, for
        the time that is left, and its ``wound_down`` call is accepted (the question is registered again); then its
        session is ended and a ``replaced`` student is replaced for good (:meth:`replace`), which finishes whatever the crash left. Each step is repeatable, so a crash in
        here is finished by the next cold start. The agents are handled in parallel.
        """
        pending = self.sessions.pending_wind_downs()

        def finish(agent: str) -> None:
            record = self.sessions.read_record(agent)
            if record.state == "replaced":
                self.replace(agent)
            else:
                self.sessions.stop(agent, reason=record.stop_reason or "owner_stop", state=record.state, wind_down=self.wind_down)  # fmt: skip

        with ThreadPoolExecutor(max_workers=max(1, len(pending))) as pool:
            for agent, error in zip(
                pending, pool.map(lambda a: self._try(finish, a), pending), strict=True
            ):
                if error:
                    emit(self.events, "agent.died", agent, f"{agent}: the wind-down a restart interrupted could not be finished: {error}", data={"agent": agent})  # fmt: skip
        return pending

    def _queue_staggered(self, agents: list[str], now: float) -> None:
        """Queue ``agents`` in admission order, one every ``resume_stagger_minutes`` from now (spec Section 2.3, rule 2)."""
        with self._lock:
            self.queue += [
                (now + i * self.usage.resume_stagger_minutes * 60, a)
                for i, a in enumerate(admission_order(agents))
            ]

    def idle(self) -> None:
        """Report an idle student and an idle lab, each once per idle spell (the owner's rule, Q-FLOW-3, 19 Dec 2026; D-101).

        A running student's activity is its newest turn (:meth:`Sessions.last_turn`), its last start or its last nudge
        (``Sessions.nudged``), whichever is later: a nudged student's first turn is written some seconds after the nudge, and a
        verdict's release that woke a student resting for 2 hours raised a false ``agent.idle`` in between (D-115). A student
        nudged again and again with no turn is ``agent.no_progress`` (:meth:`wake`).

        1. **A student** with no activity for ``student_idle_hours`` raises ``agent.idle`` (urgent), unless its slot is scripted
           (``lab_manager.scripted``, a test lab): that program writes no transcript, so a turn says nothing of its health, which the
           watchdog (``agent.died``, ``agent.no_progress``) and the acceptance driver watch (D-175). It is news for the
           postdoc, which the lab wakes to check on the student (``LabView.items``), and not for the student. A student the
           postdoc holds (``reply_request`` with ``hold``) is named with its request: the postdoc has not released it in that
           time, so the professor is asked to settle it (the owner's rule, 20 Dec 2026; D-109). A student that rests (its
           Stop hook let it stop) while its candidate is under hidden evaluation (``evaluating``) is not reported: the verdict's
           release wakes it (D-113).
        2. **The lab**, with nothing in flight (``in_flight``: a trial the agents can see queued, running or waiting for the scorer, the lab's own
           baseline and noise runs included until their job ends, or a candidate under evaluation, as the agents see them; hidden kinds do not count, so the ping tells nothing of them) and no
           running student active (a turn, a start or a nudge, as above) for ``lab_idle_minutes``, raises ``lab.idle`` (urgent).

        Both go to the professor, and in a stand-in lab to the owner as well (``pings.ALSO_TO_OWNER``). Nothing is checked
        while the lab is paused, which is already reported (``lab.paused``). A student waiting on a long trial is kept active
        by its role: it checks the trial every 20 minutes.

        **A repeat (L1, D-160).** While a spell lasts, each ping is sent again every ``idle_repeat_minutes``, with the total idle
        time and what happens next. A ping that goes out once can be missed: a lab sat idle for 9 hours on 24 Dec 2026 after one.

        3. **A stall** is the time since the newest of: work in flight (a trial or an evaluation, or a reviewer, skeptic or
           investigator inside its assignment and under its own limits, which end a hung one), a running student's progress
           (:func:`progress_times`: a trial, checkpoint, finding, report or request; a turn is not progress), and the time this
           loop first saw that student running (a start, a resume or a replacement). At half of ``stall_pause_hours`` (2 hours
           where it is ``null``) the lab raises ``lab.stalled`` (urgent, to the professor and the owner), and again every
           ``idle_repeat_minutes`` while the stall lasts. At the whole time it calls :meth:`pause` (cause ``stalled``), which spends
           nothing until the owner's ``resume``, but never before a ``lab.stalled`` of the same stall went out at least half the
           time earlier, never on a stale reading of the notebook and never on a cycle in which a check failed (the failed check counts as no
           work, as below, so the warnings go out, and ``lab.stalled`` says that the lab does not pause until the check works); ``null`` never pauses. A lab-wide pause starts every clock
           again when it ends, so a resumed lab has the whole time to do something.
        """
        now, config = self.clock(), self.sessions.config
        if read_pause(self.state) is not None:
            self._busy_at = (
                now  # the stall clock starts again when the pause ends, whoever ends it
            )
            self._running_since.clear()
            return
        records = self.sessions.load()[0]
        active = {
            agent: max(
                self.sessions.last_turn(agent, record.session_id, now) or 0.0,
                epoch(record.started_at) if record.started_at else 0.0,
                self.sessions.nudged.get(agent, 0.0),
            )
            for agent, record in records.items()
            if role_of(agent) == "student" and record.state == "running"
        }
        repeat = config.idle_repeat_minutes * 60
        for agent, at in active.items():
            if config.script_of(
                agent
            ):  # a program writes no transcript, so a turn says nothing of it (D-175)
                continue
            new = at > self._idle_reported.get(
                agent, -1.0
            )  # a new spell, or the one reported before
            if now - at < config.student_idle_hours * 3600 or (
                not new and now - self._idle_sent.get(agent, 0.0) < repeat
            ):
                continue
            # A student resting (its Stop hook let it stop) while its candidate is under evaluation waits for the verdict's
            # release, which wakes it (D-113); one whose turn hangs is still reported. A failed check reports it.
            try:
                if agent in self.sessions.idle_since and self.evaluating(agent):
                    continue
            except Exception:
                logger.exception(
                    "%s: the check for a candidate under evaluation failed", agent
                )
            # The student's last message, as with ``agent.no_progress``: the postdoc took a student idle on a refused
            # tool call for one whose work had ended (live run, 20 Dec 2026; D-107).
            said = self.sessions.last_words(agent, records[agent].session_id)
            self._idle_reported[agent], self._idle_sent[agent] = at, now
            held = self.held(agent)
            ask = f"the postdoc has not released its hold in {held}; the professor is asked to settle it" if held else "the postdoc is asked to check on it"  # fmt: skip
            idle_for = f"{config.student_idle_hours:g} hours" if new else f"{(now - at) / 3600:.1f} hours (still idle; reminded every {config.idle_repeat_minutes:g} minutes)"  # fmt: skip
            emit(self.events, "agent.idle", agent, f"{agent} has had no turn for {idle_for}; {ask}", data={"agent": agent, "text": said})  # fmt: skip
        # A checker that works inside its assignment is work too (three 90-minute reviews in a row on 24 Dec 2026 ran while the lab was
        # called idle); ``over_limit`` ends it at its own ``max_minutes``, so a hung checker cannot hold the clock off for ever (D-160).
        # After the students: a failure here must not silence ``agent.idle``.
        # A check that fails counts as no work, so that the pings still go out, but the lab does not pause itself on that cycle
        # (``_guard_failed``); the failure is logged (once an hour for each).
        self._guard_failed = False
        if self._guarded(now, "in_flight", self.in_flight) or any(r.state == "running" and role_of(a) in CHECKER_ROLES and self._guarded(now, a, lambda a=a: self.checking(a) and not self.over_limit(a)) for a, r in records.items()):  # fmt: skip
            self._busy_at = now
        self._running_since = {a: self._running_since.get(a, now) for a in active}
        self._guarded(
            now, "stall", lambda: self._stall_check(now, list(active))
        )  # first: its pause time is this cycle's, for the text below; a failure here must not silence the pings
        # A spell is new only when it starts later than the last one reported: a student that stops running must not start one
        since = max([self._busy_at, *active.values()])
        ends = self._pause_note(now)
        new = since > self._lab_idle_reported
        if (
            active
            and now - since >= config.lab_idle_minutes * 60
            and (new or now - self._idle_sent.get("lab", 0.0) >= repeat)
        ):
            self._lab_idle_reported, self._idle_sent["lab"] = since, now
            idle_for = f"{config.lab_idle_minutes:g} minutes: no trial or evaluation is in flight and no student has had a turn" if new else f"{(now - since) / 3600:.1f} hours (reminded every {config.idle_repeat_minutes:g} minutes); {ends}"  # fmt: skip
            emit(self.events, "lab.idle", "lab", f"the lab has been idle for {idle_for}", data={})  # fmt: skip

    def _guarded(self, now: float, key: str, check: Callable[[], object]) -> object:
        """Return ``check()``, or ``None`` if it raises: the failure is logged with the class of the error (never its text), once an hour for each ``key``, and sets ``_guard_failed`` for this cycle."""
        try:
            return check()
        except Exception as error:
            self._guard_failed = True
            if now - self._guard_logged.get(key, -3600.0) >= 3600:
                self._guard_logged[key] = now
                logger.error(
                    "idle: the check of %s failed (%s); counted as no work, and the lab does not pause itself this cycle",
                    key,
                    type(error).__name__,
                )
            return None

    def _stall_since(
        self, now: float, running: list[str], *, fresh: bool = False
    ) -> float:
        """Return the stall clock's start: the latest of the last time something was in flight (or a checker worked) and, for each running student, its newest progress or the time it was first seen running.

        The progress times are cached and read again after ``lab_idle_minutes`` (``progress_times`` reads every record of the notebook), or at
        once with ``fresh``, which the pause asks for.
        """
        if (
            fresh
            or now - self._progress_read >= self.sessions.config.lab_idle_minutes * 60
        ):
            self._progress, self._progress_read = dict(self.progress()), now
        return max(
            [
                self._busy_at,
                *(
                    max(self._progress.get(a, 0.0), self._running_since[a])
                    for a in running
                ),
            ]
        )

    def _pause_note(self, now: float) -> str:
        """Return the end of a ``lab.idle`` or ``lab.stalled`` text: when the stall rule pauses the lab, or why it does not (D-160)."""
        pause_hours = self.sessions.config.stall_pause_hours
        if self._guard_failed:
            return "a check of the lab's work failed (see the log), so the lab does not pause until the check works"
        if not pause_hours:
            return (
                "the lab does not pause itself (lab_manager.stall_pause_hours is null)"
            )
        return f"the lab pauses in {max((self._pause_at or now + pause_hours * 3600) - now, 0) / 3600:.1f} hours unless work starts"

    def _stall_check(self, now: float, running: list[str]) -> None:
        """Apply the stall rule of :meth:`idle`, item 3: ``lab.stalled`` at half of ``stall_pause_hours``, repeated while it lasts, and the pause at the whole time.

        The pause comes only once ``lab.stalled`` of the same spell went out at least half the time before, and only on a fresh reading of the
        progress: a lab already past the time (a student resumed after a long pause) is warned first, and never paused on stale news.
        It never pauses on a cycle in which a check of :meth:`idle` failed (``_guard_failed``): that check counts as no work, which may be false.
        """
        config, pause_hours = (
            self.sessions.config,
            self.sessions.config.stall_pause_hours,
        )
        if not running or now - self._busy_at < config.lab_idle_minutes * 60:
            self._pause_at = None  # nothing runs, or something was in flight lately: the notebook is not read
            return
        since = self._stall_since(now, running)
        repeat, half = (
            config.idle_repeat_minutes * 60,
            (pause_hours or STALL_PAUSE_HOURS) * 1800,
        )
        due = lambda start: (  # noqa: E731
            now - start >= half
            and (start != self._stall[0] or now - self._stall[2] >= repeat)
        )
        if due(
            since
        ):  # a warning goes out only on a reading of the notebook made now: the cached one may predate a checkpoint
            since = self._stall_since(now, running, fresh=True)
        first = (
            self._stall[1] if self._stall[0] == since else now
        )  # when this spell's first ``lab.stalled`` went out
        self._pause_at = (
            max(since + pause_hours * 3600, first + half) if pause_hours else None
        )
        if due(since):
            self._stall = (since, first, now)
            emit(self.events, "lab.stalled", "lab", f"nothing in flight and no student progress for {(now - since) / 3600:.1f} hours; {self._pause_note(now)}", data={})  # fmt: skip
        if self._pause_at and not self._guard_failed and now >= self._pause_at and self._stall[0] == since and self._stall_since(now, running, fresh=True) == since:  # fmt: skip
            self._busy_at = (
                now  # the clock starts again even if a session could not be ended
            )
            self.pause(reason="stalled")

    def watchdog_cycle(self) -> None:
        """Run the watchdog once (spec Sections 1.1 and 2.3, ``lab_manager.watchdog_minutes``).

        0. **A lab-wide pause or stop in force.** A running agent the owner did not resume by name is ended (:meth:`stop_if_paused`), not restarted.
        1. **Dead panes.** An agent whose record says ``running`` but whose tmux pane is dead
           or missing (found with ``list-panes -F '#{pane_dead} #{pane_dead_status}'``) is started
           again with ``--resume`` and ``agent.died`` is raised with the end of its output. The
           third death within six hours stops the agent as ``crash_loop`` instead; the owner
           resumes it.
        2. **No progress.** A running student with no trial, checkpoint, finding or report for
           ``no_progress_hours`` (since its last start) raises ``agent.no_progress`` once until it makes some.
           A nudge (``stop_reason`` ``nudge``) is no start: its ``stopped_at`` is not read, so an agent nudged
           again and again is still reported (:meth:`wake` stops nudging it as well).
        3. **Folders.** Each running agent's clone and home are measured together in a child
           process (:mod:`autoresearch.rread`, operation ``usage``). An agent past
           ``agent_folder_max_gib`` or ``agent_folder_max_files``, or whose folders cannot be
           listed (fail closed: an unmeasurable folder could hide data), keeps running but is
           *marked* (``Sessions.folder_over``): ``agent.folder_limit`` tells it (and, as news,
           the owner) the sizes and the limits, ``lab_state`` shows them, and ``submit_trial`` is
           refused until it has deleted files (Q-CTRL-8: the agent makes the space itself). The
           marked agents alone are measured again every 30 s (:meth:`_watchdog_when_due`); the
           mark ends, with the same event, at the first complete measurement under both limits.
           A marked agent found at twice either limit, or whose folders cannot be listed twice in
           a row, is paused as ``disk`` (the backstop; ``agent.paused``, urgent). Its mark is
           kept: a lab-wide ``resume`` restarts it, still refused, and its next measurement tells
           it again. A measurement that stalls raises ``lab.io_stalled`` (source ``folders``)
           once; the agents measured before the stall are handled, the others change nothing
           (details in :meth:`_check_folders`). This runs before the memory step, which can end
           the cycle.
        4. **Memory.** Free memory below ``admission_min_free_gib`` raises ``lab.memory_pressure``
           once until it recovers. Nothing is stopped: that is the owner's call (Q-CTRL-2).
        5. **Refused calls.** A lab tool call of a running agent that Claude Code's auto-mode check refused
           (``Sessions.refusals``) raises ``agent.tool_refused`` for the professor once (Q-PERM-1, D-108); it runs in step 1's loop.
        """
        now, config = self.clock(), self.sessions.config
        records, _ = self.sessions.load()
        times = self.progress()
        for agent, record in records.items():
            if record.state != "running":
                continue
            try:  # a lab-wide pause or stop that this agent runs through (a cold start that began before it, a crash in the middle of it) ends it here, not restarts it; one it could not end (an unreadable pause.json) is not restarted either, but is still watched below
                if self.stop_if_paused(agent):
                    continue
                held = self.held_by_pause(agent)
            except Exception:
                logger.exception("%s: ending it for the lab-wide pause failed", agent)
                continue
            try:
                text = None if held else self.sessions.revive(agent)
            except AdmissionDelayed:
                logger.warning("%s is dead and waits for memory", agent)
                continue
            except Exception as error:
                logger.error("%s: the watchdog could not restart it: %s", agent, error)
                emit(
                    self.events,
                    "agent.died",
                    agent,
                    f"{agent} is dead and could not be restarted: {error}",
                    data={"agent": agent},
                )
                continue
            if text is not None:
                deaths = self._deaths.setdefault(agent, deque())
                deaths.append(now)
                while deaths[0] < now - CRASH_LOOP[1]:
                    deaths.popleft()
                loop = len(deaths) >= CRASH_LOOP[0]
                if loop:  # the count starts again once the owner resumes it
                    del self._deaths[agent]
                    self.sessions.stop(agent, reason="crash_loop", state="stopped")
                emit(self.events, "agent.died", agent, f"{agent} died and was " + ("stopped after repeated deaths" if loop else "started again") + f": {text[-120:]}", data={"agent": agent, **({"cause": "crash_loop"} if loop else {})})  # fmt: skip
            # A lab tool call refused by Claude Code's own check never reaches the lab: the professor is told, once per refusal
            # (Q-PERM-1, owner, 20 Dec 2026). The newest time told is kept beside the nudge count, so a restart tells nothing twice.
            told = self.state / "agents" / agent / "refused"
            try:
                last = float(told.read_text()) if told.exists() else 0.0
                if new := [
                    r
                    for r in self.sessions.refusals(agent, record.session_id, now)
                    if r[0] > last
                ]:
                    tools = ", ".join(sorted({tool for _, tool in new}))
                    then = "the student is to ask the postdoc, quoting the refusal" if role_of(agent) == "student" else "only the owner can allow it, at the agent's terminal"  # fmt: skip
                    emit(self.events, "agent.tool_refused", agent, f"Claude Code's safety check refused {len(new)} lab tool call{'s' * (len(new) > 1)} of {agent} ({tools}); {then}.", data={"agent": agent})  # fmt: skip
                    write_durable(told, repr(new[-1][0]))
            except (
                OSError,
                ValueError,
            ):  # the rest of the cycle still runs; the next one tries again
                logger.exception(
                    "%s: the check for refused lab tool calls failed", agent
                )
            if role_of(agent) != "student":
                continue
            since = max(times.get(agent, 0.0), *(datetime.strptime(t, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp() for t in (record.started_at, None if record.stop_reason == "nudge" else record.stopped_at) if t))  # fmt: skip
            if now - since > config.no_progress_hours * 3600:
                if agent not in self._no_progress:
                    said = self.sessions.last_words(agent, record.session_id)
                    self._no_progress.add(agent)
                    emit(self.events, "agent.no_progress", agent, f"{agent} has made no progress for {config.no_progress_hours} hours", data={"agent": agent, "text": said})  # fmt: skip
            else:
                self._no_progress.discard(agent)
        self._check_folders()
        try:
            low = free_memory_gib() < config.admission_min_free_gib
        except RuntimeError as error:
            logger.error("the watchdog cannot read free memory: %s", error)
            return
        if low and not self._memory_low:
            emit(
                self.events,
                "lab.memory_pressure",
                "lab",
                f"free memory is below {config.admission_min_free_gib:g} GiB",
            )
        self._memory_low = low

    def _check_folders(self, marked_only: bool = False) -> None:
        """Step 3 of :meth:`watchdog_cycle`: mark, clear or pause (the backstop) agents by the size of their clone and home; ``marked_only`` measures only the marked agents.

        The child measures each agent up to twice the limits (just past them), so that the
        backstop can see an agent at twice a limit; it prints one line per agent, and an agent
        without a line (the measurement stalled before it) keeps its mark or its lack of one.
        Per agent:

        1. **Under both limits, walk complete:** a mark ends (``agent.folder_limit``, ``over`` false).
        2. **Over a limit, or a folder that cannot be listed** (``errno`` name): marked and told, once.
        3. **Under the limits but entries vanished during the walk:** the counts may be too low,
           so nothing changes, unless this is the second such walk in a row; then the agent is
           marked as unmeasurable (as :func:`autoresearch.trial.supervise` does for ``out/``).
        4. **Backstop:** a marked agent past twice a limit, or one whose folders cannot be listed
           in two measurements in a row, is paused as ``disk``. Its mark is kept, so after a
           ``resume`` it is still refused; its first measurement after that tells it again and
           does not pause it, whatever it finds.
        """
        config, over = self.sessions.config, self.sessions.folder_over
        running = [a for a, r in self.sessions.load()[0].items() if r.state == "running" and role_of(a) != "standin" and (a in over or not marked_only)]  # fmt: skip  # the stand-in has no clone
        if not running or (
            self._folders is not None and self._folders.proc.poll() is None
        ):
            return  # nobody to measure, or an older measurement is stuck on the file system
        work, max_files, limit_bytes = (
            self.sessions.root / "agents",
            config.agent_folder_max_files,
            int(config.agent_folder_max_gib * 2**30),
        )
        self._folders = child = rread.Child({"op": "usage", "max_entries": 2 * max_files, "max_bytes": 2 * limit_bytes, "agents": {a: [str(work / a / "clone"), str(work / a / "home")] for a in running}}, rread.READ_TIMEOUT_S)  # fmt: skip
        child.wait()
        if (
            child.timed_out and not self._folders_stalled
        ):  # once, until a measurement completes
            self._folders_stalled = True
            emit(self.events, "lab.io_stalled", "folders", "the agents' folders cannot be measured: the read took too long", data={"source": "folders"})  # fmt: skip
        elif not child.timed_out:
            self._folders_stalled = False
            if child.returncode != 0:
                logger.error("the folder measurement failed (exit code %s): %s", child.returncode, child.stderr)  # fmt: skip
        for agent, found in {
            k: v for line in child.lines for k, v in line.items()
        }.items():
            listed = isinstance(found, list)
            retold = (
                agent in self._paused_for_disk
            )  # resumed after the backstop: told again, not paused at once
            self._paused_for_disk.discard(agent)
            past = listed and (found[0] > max_files or found[1] > limit_bytes)
            unsure = not listed or (
                found[2] > 0 and not past
            )  # unlistable, or a walk that may have missed files
            twice = unsure and agent in self._unsure
            self._unsure.discard(agent)
            if unsure:
                self._unsure.add(agent)
                if listed and not twice:
                    continue  # one raced walk is no evidence either way
            elif not past:
                if over.pop(agent, None):
                    emit(self.events, "agent.folder_limit", agent, f"{agent}: your clone and home are under the limits again ({found[0]} entries, {found[1] / 2**30:.2f} GiB); submit_trial works again", data={"agent": agent, "over": False})  # fmt: skip
                continue
            size = (
                f"cannot be listed ({found})" if not listed
                else f"hold at least {found[0]} entries and {found[1] / 2**30:.2f} GiB" if past
                else "could not be measured (entries vanished during two walks in a row)"
            )  # fmt: skip
            text = f"your clone and home {size}; the limits are {max_files} entries and {config.agent_folder_max_gib:g} GiB. Delete files until you are under both; submit_trial is refused until then."  # fmt: skip
            if (
                agent in over
                and not retold
                and (
                    (twice and not listed)
                    or (
                        past
                        and (found[0] > 2 * max_files or found[1] > 2 * limit_bytes)
                    )
                )
            ):  # the backstop
                if error := self._try(self.pause, agent, reason="disk"):
                    logger.error(
                        "%s could not be paused for its folders: %s", agent, error
                    )
                else:
                    self._paused_for_disk.add(agent)
                    self._unsure.discard(agent)
                    emit(self.events, "agent.paused", agent, f"{agent} is paused: its clone and home {size}, and it did not clean up", data={"agent": agent, "cause": "disk"})  # fmt: skip
                continue
            if agent not in over or retold:
                emit(self.events, "agent.folder_limit", agent, f"{agent}: {text}", data={"agent": agent, "over": True})  # fmt: skip
            over[agent] = text

    def cycle(self) -> None:
        """One pass: the usage rule, the watchdog when due, the resume queue, the nudges. A failure of one part is logged and does not stop the others.

        The first pass after ``serve`` starts runs the watchdog (which measures the agents'
        folders) before the usage rule, so that the folder marks, kept only in memory
        (``Sessions.folder_over``), are back as soon as possible. Until then, up to the
        duration of that measurement (at most ``rread.READ_TIMEOUT_S``), an agent that was
        marked before the restart can still submit a trial.
        """
        parts = (
            self.usage_cycle,
            self._watchdog_when_due,
            self.away_cycle,
            self.start_checkers,
            self.drain,
            self.wake,
            self.retire,
            self.end_checkers,
            self.idle,
            self.heartbeat,  # last: a pass that hangs earlier sends none, which is what the outside check is for
        )
        # An unreadable pause.json (told once by ``held_by_pause``): the rules that read the record wait for the owner's ``resume`` or ``stop``,
        # which replace it, and do not fail at every pass. The watchdog, the queue (which holds every start) and the heartbeat go on.
        try:
            waits = {"usage_cycle", "start_checkers", "retire", "idle"} if self.held_by_pause("") and self._pause_unreadable else set()  # fmt: skip
        except Exception:  # the report itself failed (the journal): the parts below still run, each with its own guard
            logger.exception("control: reading the pause record failed")
            waits = set()
        for part in parts if self._next_watchdog else (parts[1], parts[0], *parts[2:]):
            if part.__name__ in waits:
                continue
            try:
                part()
            except Exception:
                logger.exception("control: %s failed", part.__name__)

    def heartbeat(self) -> None:
        """Send one HTTPS GET to the URL in ``secrets/heartbeat_url``, at most once a minute; send nothing if the file is absent (L5, D-160).

        A dead-man's switch: an outside service that alerts when the expected "I am alive" request stops coming
        (Healthchecks.io, Documentation, https://healthchecks.io/docs/: "It raises an alert as soon as a ping does not arrive on time").
        It catches what no check inside ``serve`` can: ``serve`` dead, hung or its login node down. The request is made from the
        loop that does the work (:meth:`cycle`), so a hung loop stops it as well. The file is private (mode 600, ``check_private``)
        and the URL is a secret token: it is never logged, and a failure logs only the kind of error, at most once an hour. A failure is
        never fatal.
        """
        now = self.clock()
        if now - self._heartbeat_at < HEARTBEAT_S:
            return
        self._heartbeat_at = now
        private = self.state.parent
        try:
            url = (
                check_private(private / "secrets" / "heartbeat_url", root=private)
                .read_text()
                .strip()
            )
            if not SECRET_URL.match(url):
                raise ValueError("not an https URL")
            httpx.get(
                url,
                headers={"User-Agent": "generic-client"},
                timeout=HEARTBEAT_TIMEOUT_S,
            ).raise_for_status()
        except FileNotFoundError:
            pass
        except (OSError, ValueError, httpx.HTTPError, httpx.InvalidURL) as error:
            if now - self._heartbeat_logged >= 3600:
                self._heartbeat_logged = now
                logger.error("the heartbeat request failed (%s); check secrets/heartbeat_url: mode 600, one https URL", type(error).__name__)  # fmt: skip

    def _watchdog_when_due(self) -> None:
        """Run the watchdog when due; in between, measure the marked agents again so that a mark ends soon after the cleanup."""
        if self.clock() >= self._next_watchdog:
            self._next_watchdog = (
                self.clock() + self.sessions.config.watchdog_minutes * 60
            )
            self.watchdog_cycle()
        else:
            self._check_folders(marked_only=True)

    async def run(self, stop: asyncio.Event) -> None:
        """Run :meth:`cycle` every :data:`POLL_S` seconds, in a thread, until ``stop`` is set."""
        while not stop.is_set():
            await asyncio.to_thread(self.cycle)
            try:
                await asyncio.wait_for(stop.wait(), POLL_S)
            except TimeoutError:
                pass


async def serve_control(control: Control, sockets: Path) -> None:
    """Serve ``POST /control/<command>`` on ``<sockets>/control.sock`` (mode 0600, in the 0700 folder) until cancelled.

    The body is a JSON object of arguments (at most 64 KiB, may be empty); the answer is
    ``{"ok": bool, "reason": str}`` (and ``"detail"`` for an error that is not a sentence, :meth:`Control.command`) with status 200 for a command that ran or was refused, and
    400, 404, 405 or 413 for a request that is not a command. Commands run in worker threads, so a
    long ``stop`` does not hold up a ``pause``.
    """

    async def endpoint(request: Request) -> JSONResponse:
        if request.method != "POST":
            return JSONResponse({"ok": False, "reason": "POST only"}, 405)
        body = await request.body()
        if len(body) > 65536:
            return JSONResponse({"ok": False, "reason": "body too large"}, 413)
        try:
            args = json.loads(body or b"{}")
            if not isinstance(args, dict):
                raise ValueError
        except ValueError:
            return JSONResponse(
                {"ok": False, "reason": "the body must be a JSON object"}, 400
            )
        return JSONResponse(
            await asyncio.to_thread(
                control.command, request.path_params["command"], args
            )
        )

    async def not_found(request: Request, error: Exception) -> JSONResponse:
        return JSONResponse(
            {"ok": False, "reason": "only POST /control/<command> exists"}, 404
        )

    app = Starlette(routes=[Route("/control/{command}", endpoint, methods=["GET", "POST", "PUT", "DELETE"])], exception_handlers={404: not_found})  # fmt: skip
    await serve_unix(app, sockets / "control.sock")
