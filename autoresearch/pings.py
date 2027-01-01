"""Events and pings (interface spec Section 8): the journal's events, who is told, and how.

Every event is one line of ``state/events.jsonl`` (:func:`emit`). The :class:`Pinger` reads
that journal and delivers the events that ping, so the journal is the queue: nothing is
kept in a second place that a crash could lose. Delivery follows Section 8:

1. **Route.** Each event has a default audience (``professor`` or ``owner``), an urgency and
   a class (:data:`EVENTS`); ``pings.routes`` overrides audience or urgency. Class
   ``hidden`` is decided by one rule (:func:`event_class`) and always goes to the owner.
   In a stand-in lab the professor audience is the stand-in's inbox, and the owner receives
   only the classes ``usage``, ``allocation``, ``security`` and ``hidden``.
2. **Group** (owner events only), keyed (event, agent, rule) and the audience it goes to: the first goes at once, later
   ones are held and sent as one event with a count, at most one per 10 minutes (one per
   hour for ``lab.paused``, which Section 8 limits to once an hour per cause).
3. **Batch** per audience and channel: at most one Slack message and one email per
   ``pings.batch_minutes``; the first goes at once, later ones together at the window's end.
   A Slack message or email lists at most :data:`MAX_BATCH` items and ends with ``and N more``;
   the rest wait for the next window.
4. **Deliver** with retry after 1, 2, 4, ... minutes up to 60; after 3 failures in a row
   ``pings.channel_failed`` goes to the audience's other channels. Events wait meanwhile.
5. **Resume.** ``state/pings_sent.json`` holds, per audience and channel, a cursor: every
   event up to it is delivered. It stops below the oldest event still waiting, so a crash
   can repeat a delivery but never lose one (at least once, Section 8 "Delivery" 1). At a
   cold start, undelivered events older than 24 hours are sent as one summary per channel.

The text of a ping is the event's ``summary`` and lab-built links, and every agent string
passes ``autoresearch.show.show`` (Section 7). Whether a summary holds a hidden case or a
per-case number is the emitter's concern (R-VIEW, Section 3.4); this module only keeps
class ``hidden`` events away from every agent-facing channel.

Nothing here starts a thread or an event loop: ``serve`` calls :meth:`Pinger.step` every few
seconds, from a thread when it must not block (sending can wait for ``sendmail`` or HTTP).
"""

import json
import logging
import re
import subprocess
import threading
import time
from collections import Counter, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal, NamedTuple

import httpx
from pydantic import Field, StringConstraints, model_validator

from autoresearch.durable import JsonlLog
from autoresearch.records import Strict, Time
from autoresearch.show import email_message, show, slack_payload
from autoresearch.trial import utc_now, write_durable

logger = logging.getLogger(__name__)
# httpx logs "HTTP Request: GET <url>" at INFO for every request, and the Slack webhook and the heartbeat address (``Control.heartbeat``,
# which imports this module) are secrets: a lab manager that logs at INFO would write them to its log (found by the D-160 test).
logging.getLogger("httpx").setLevel(logging.WARNING)

# Event table of Section 8: name -> (default audience, urgent, class).
# Class "hidden" events always go to the owner. ``pings.channel_failed`` has no entry of its
# own audience: it goes to the audience in its data, on that audience's other channels.
EVENTS: dict[str, tuple[str, bool, str]] = {
    "approval.needed": ("professor", True, "research"),
    "question.for_professor": ("professor", True, "research"),
    "meeting.professor_requested": ("professor", True, "research"),
    "report.accepted_by_postdoc": ("professor", False, "research"),  # urgent if data.audit_failed (from phase 2: the report's audit failed, owner Q-TRUST-1 (c)); a closing report ends one approach, and a finished problem is the urgent approval.needed of its request (D-279)
    "alert.raised": ("professor", True, "research"),
    "problem.opened": ("journal", False, "research"),  # the postdoc wrote a problem statement (``FlowTools.write_problem_statement``); no agent's news: a student sees a problem once it has a share
    "verdict.released": ("professor", False, "research"),  # a candidate's verdict, at its release time (``TrialTools.step``); news for the approach's student (``data.agent``), which wakes it
    "problem.opening_waits": ("owner", True, "allocation"),  # a problem's opening runs (or a retry of one) are refused or cannot be made (``Submission.warn_opening``); once for each cause; also news for the postdoc (``data.agent``), which cannot allocate until the problem is ready
    "problem.ready": ("journal", False, "research"),  # a problem's noise runs have ended and the release time came (``Submission.open_problems``); news for the postdoc (``data.agent``; ``lab_view.ADDRESSED``), which may now allocate budgets
    "budget.allocated": ("journal", False, "research"),  # a student got a share of a problem: news for that student (``data.agent``; ``lab_view.ADDRESSED``), which wakes it; or the lab lowered a replaced student's share to what it spent (``FlowTools.lower_replaced_shares``): news for the postdoc; or the lab credited a cross-problem refund (``FlowTools.credit_refunds``, phase 3): news for the student and the postdoc, or for the postdoc alone when the student cannot use it
    "alert.cleared": ("professor", False, "research"),
    "direction.waiting": ("journal", False, "research"),  # a direction_change request on an item was filed (``FlowTools.ask_approval``): news for the students of the approaches it touches (``data.agent``; ``lab_view.ADDRESSED``), whose trials gate 10 holds until it is decided (D-224)
    "direction.decided": ("journal", False, "research"),  # that request was closed, applied or not (``FlowTools.apply_approved``): news for the same students, whose held trials go on (D-224)
    "move.proposed": ("journal", False, "research"),  # the postdoc proposes that a student move to another problem (``FlowTools.propose_move``, phase 3): news for that student (``data.agent``; ``lab_view.ADDRESSED``), which wakes it; the postdoc's reason rides in ``data.text``
    "move.answered": ("journal", False, "research"),  # the student answered (``FlowTools.answer_move``): news for the postdoc (``data.agent``), which allocates on the new problem after an accept; the student's reason rides in ``data.text``
    "lab.paused": ("owner", True, "usage"),
    "agent.paused": ("owner", True, "security"),
    "agent.policy_refusals": ("owner", False, "security"),
    "security.refused": ("owner", True, "security"),
    "security.console_login": ("owner", True, "security"),
    "lab_manager.takeover": ("owner", True, "security"),
    "lab_manager.restarted": ("owner", True, "operations"),
    "scorer.failed": ("owner", True, "operations"),
    "lab.io_stalled": ("owner", True, "operations"),
    "lab.io": ("owner", False, "hidden"),  # ``Submission.score_record`` skipped a score record it cannot read (D-185): the file name, once for each file
    "backup.failed": ("owner", True, "operations"),  # the nightly backup failed (backup.run_backups); retried after an hour
    "wandb.failed": ("owner", False, "operations"),  # Submission.upload: the upload to Weights & Biases failed four times in a row (retried at the next fixed time; nothing else is affected)
    "agent.folder_limit": ("owner", False, "operations"),  # watchdog: an agent's folders passed the limit, or are under it again (the agent is told too)
    "agent.died": ("owner", True, "operations"),  # watchdog (WP9c): a container died or could not start
    "lab.memory_pressure": ("owner", True, "operations"),  # watchdog (WP9c): free memory below the admission limit
    "claude_token.expiring": ("owner", True, "usage"),
    "usage.reading_missing": ("owner", True, "usage"),
    "usage.reading_disputed": ("owner", True, "usage"),
    "budget.site_ceiling": ("owner", True, "allocation"),
    "budget.lab_checks": ("owner", True, "hidden"),
    "evaluation.cases_exhausted": ("owner", True, "hidden"),
    "planted.failed": ("owner", True, "hidden"),
    "planted.passed": ("journal", False, "hidden"),  # a planted check passed (``Submission.check_planted``): kept so a restart does not check the run again; a later one supersedes an earlier ``planted.failed`` that found no score (D-185)
    "pings.channel_failed": ("owner", True, "operations"),
    "key_finding.posted": ("professor", False, "research"),
    "key_finding.finalized": ("professor", False, "research"),  # the responses to a key finding were unsealed (all in, or the deadline passed): the tally only (``FlowTools.settle_finding``; phase 2)
    "key_finding.released": ("journal", False, "research"),  # a key finding's claim was released to every student and the postdoc: the claim rides in ``data.text``, never in the summary, which pings carry (``FlowTools.release_finding``)
    "key_finding.held": ("journal", False, "research"),  # the skeptic's quick check of a key finding did not pass: news for the postdoc (``data.agent``), which cross-checks it (``promote_finding``)
    "finding.retracted": ("journal", False, "research"),  # a finding was retracted (by the postdoc, the professor or the lab, whatever its route): news for everyone, and the responses that relied on it are open again (``set_finding_status``)
    "finding.asked": ("journal", False, "research"),  # a question on a finding reached its author (``data.agent``; ``ask_finding_author``); wakes an idle author
    "finding.answered": ("journal", False, "research"),  # the author's answer reached the asker (``data.agent``; ``answer_finding_question``)
    "method.disagreement": ("professor", False, "research"),
    "budget.80_percent": ("professor", False, "research"),
    "agent.no_progress": ("professor", False, "research"),
    "agent.tool_refused": ("professor", False, "research"),  # Claude Code's auto-mode check refused an agent's lab tool call; a student also asks the postdoc, any other agent waits for the owner (``Control.watchdog_cycle``; Q-PERM-1, D-108)
    "agent.idle": ("professor", True, "research"),  # a running student had no turn for ``student_idle_hours``: news for the postdoc, which checks on it (``Control.idle``; Q-FLOW-3)
    "lab.idle": ("professor", True, "research"),  # nothing in flight and no student's turn for ``lab_idle_minutes`` (``Control.idle``; Q-FLOW-3); repeated every ``idle_repeat_minutes`` (D-160)
    "lab.stalled": ("professor", True, "research"),  # nothing in flight and no running student's progress for half of ``stall_pause_hours``; the lab pauses itself at the whole time (``Control.idle``; D-160)
    "digest.ready": ("professor", False, "research"),
    "agent.permission_prompt_restart": ("professor", False, "research"),
    "agent.stop_gate_exhausted": ("journal", False, "research"),  # news for the agent let go, which wakes it; the professor hears of a stuck agent from ``agent.no_progress`` (D-095)
    "pr.opened": ("professor", False, "research"),
    "pr.conflict": ("professor", False, "research"),  # a pull request does not merge into the pending branch (news for its author, ``data.agent``) or a bug fix into a problem's reference (news for the postdoc; ``Pulls``)
    "github.failed": ("owner", False, "operations"),  # four polls of GitHub in a row failed (``Pulls.step``); the lab goes on and polls again
    "main.moved": ("journal", False, "research"),  # the owner's newer ``main`` came in (``follow_main`` at ``serve``'s start, D-178, or a poll of GitHub, D-250): news for every agent (``lab_view.BROADCAST``), which must merge ``main`` into its branch before its next trial
    "main.diverged": ("owner", False, "operations"),  # the origin's (GitHub's) ``main`` does not contain the lab's, so the lab kept its own (``follow_main``, D-178; ``Pulls.fetch_main``, D-250); the owner reconciles them
    "pr.merged": ("journal", False, "research"),  # the owner merged a pull request; the lab fetched ``main`` (``Pulls.step``)
    "pr.rejection_lifted": ("owner", False, "research"),  # a rejected pull request is on ``main`` after all (the owner merged it): its rejection no longer blocks (``Pulls.step``)
    "pr.closed": ("journal", False, "research"),  # a pull request was closed without a merge; ``capability.rejected`` follows for each student
    "capability.rejected": ("journal", False, "research"),  # news for a student whose trials ran on a rejected pull request (``data.agent``; ``lab_view.ADDRESSED``)
    # Journal only, never a ping (audience "journal"; Pinger.route returns None). The console writes them
    # (spec Section 7): the first two reach the agent in ``data.agent`` through its PostToolUse hook
    # (lab_view.ADDRESSED); ``relay.sent`` marks the stand-in present (spec Section 3.2).
    "question.answered": ("journal", False, "research"),
    "approval.decided": ("journal", False, "research"),
    "what_if.done": ("journal", False, "research"),  # the results of an investigator's patched what-if scoring are released (``Investigator.step``): news for that investigator (``lab_view.ADDRESSED``)
    "agent.replaced": ("journal", False, "research"),  # the postdoc is told that a student was replaced, that its open requests were closed, and that the successor needs a share (D-081) (``FlowTools.close_replaced``; ``lab_view.ADDRESSED``)
    "request.replied": ("journal", False, "research"),  # a reply in a request's thread: the postdoc's wakes the idle student that asked, a student's wakes the idle postdoc; also the postdoc's agreement or objection (``FlowTools.reply_request``, ``agree_approach``; D-078)
    "request.opened": ("journal", False, "research"),  # a student's request, report or approach note reached the postdoc: wakes an idle postdoc (``FlowTools.open_request``; ``lab_view.ADDRESSED``; D-078)
    "citation.flagged": ("journal", False, "research"),  # a fetched commit cites a key the library lacks or has not verified in a ``# Ref:`` comment: news for its author and the postdoc, one event with ``data.agent`` a list (``Library.flag_citations``; ``lab_view.ADDRESSED``; D-196)
    "relay.sent": ("journal", False, "research"),
    "checker.limit_reached": ("owner", False, "operations"),  # a checker reached ``max_tool_calls`` or ``max_minutes`` and the lab wrote its record; with ``data.reason: budget_review`` it wrote none and keeps the assignment open, and ``data.agent: postdoc`` makes it news for the postdoc (``Control.end_checkers``; spec Sec. 5.5.1)
    "audit.refused": ("journal", False, "research"),  # the skeptic's audit of a report cannot start (``Checkers.start_audits``): news for the postdoc in ``data.agent``, once; ``lab_view.ADDRESSED``
    "audit.start_failed": ("owner", True, "operations"),  # a skeptic could not be made for a target for a reason that is not a refusal (the server's registration cap, a failed clone; ``Checkers.start_audits``): once for each target; the audit waits and is tried again at every step (D-192)
    "audit.submitted": ("journal", False, "research"),  # a checker's record (or the lab's, at a limit) reached its addressee ``data.agent`` (``Checkers.store``; ``lab_view.ADDRESSED``)
    "review.submitted": ("journal", False, "research"),
    "review.voided": ("journal", False, "research"),  # the owner voided a failed review that the lab failed, not the code: news for its author and the postdoc, one event with ``data.agent`` a list (``Checkers.void_review``; ``lab_view.ADDRESSED``; D-180, D-196)
    "trial.minor": ("journal", False, "research"),  # a batch was flagged ``minor`` or changed only configuration files, so it ran without an early review (``Checkers.hold``): news for the postdoc and, in ``lab_state``, for the reviewer of a range that holds the commit
    "investigation.submitted": ("journal", False, "research"),
    "intent.notice": ("journal", False, "research"),  # the pre-flight answer of a peer's intent names the receiver's approach (same approach) or problem (addresses, informs): news for the receivers, one event with ``data.agent`` a list for each notice text (``FlowTools.answer_preflight``; ``lab_view.ADDRESSED``; phase 2, D-196)
    "meeting.opened": ("journal", False, "research"),  # a meeting round takes positions: news for every expected agent (``data.agent``; ``lab_view.ADDRESSED``), which wakes an idle one (``Meetings.call_meeting``, ``write_synthesis``; phase 3, D-226)
    "meeting.unsealed": ("journal", False, "research"),  # a round's positions were unsealed (all in, or the deadline passed): they are in the meeting's thread, the skeptic's critique follows (``Meetings.step``; ``lab_view.ADDRESSED``)
    "meeting.professor_replied": ("journal", False, "research"),  # the professor (or the stand-in) wrote in a meeting's thread or decided at a meeting with the professor: news for the invitees, the postdoc included (``data.agent``; ``Console.act``; ``lab_view.ADDRESSED``)
    "meeting.critiqued": ("journal", False, "research"),  # the critique of a round is in (the skeptic's, or the lab's "not finished"): news for the postdoc and the convener, who write the synthesis (``Meetings.write_critique``)
    "meeting.closed": ("journal", False, "research"),  # the postdoc's synthesis (or the minutes of a meeting with the professor) closed a meeting: news for the other invitees, who may hold action items (``Meetings.write_synthesis``; D-262)
    "problem.waiting": ("journal", False, "research"),  # a problem's ``waits_on`` was set, changed or cleared (``FlowTools.set_waiting``, or the lab's own clearing when a listed problem closes, R5-23): news for the students on it, and for the postdoc when it did not make the change (``data.agent``; ``lab_view.ADDRESSED``)
    "waiting.review": ("journal", False, "research"),  # a problem a problem waits on posted a key finding or put code on the pending branch, or a student of the waiting one answered ``use`` or ``test`` to its finding (``Submission.ask_waiting_review``): news for the postdoc, who decides whether the entry still blocks (``data.agent``; ``lab_view.ADDRESSED``)
    "checkpoint.posted": ("journal", False, "research"),  # a student's summary (``FlowTools.post_checkpoint``): its journal position ends ``Submission.summary_due``
    "priorities.changed": ("journal", False, "research"),  # the professor (or the stand-in) put the open ideas in a new order on the console's Home page: news for the postdoc (``data.agent``; ``lab_view.ADDRESSED``), which reads it as ``professor_priorities`` in ``lab_state`` (phase 3)
    "away.on": ("journal", False, "research"),  # the owner turned away mode on (``Control.set_away``, Phase 3): journal only; urgent pings go on as routed
    "away.off": ("journal", False, "research"),  # the owner turned away mode off; the students resume (``Control.away_cycle``)
}  # fmt: skip
# Sent to the owner as well in a stand-in lab, where the professor audience is the stand-in: the owner wants to know of an idle
# lab or student (Q-FLOW-3, 19 Dec 2026), of a stalled lab, and of a student with no progress for 6 hours, which the stand-in cannot
# fix (D-160). In a lab without a stand-in the owner is the professor.
ALSO_TO_OWNER = frozenset(
    {"agent.idle", "lab.idle", "lab.stalled", "agent.no_progress"}
)
# Owner events that stay with the owner in a stand-in lab although their class is not in OWNER_CLASSES: the stand-in cannot fix them
# (D-160). An ``agent.died`` that stopped the agent after repeated deaths says ``data.cause: crash_loop``. ``pings.channel_failed`` needs no entry:
# ``route`` sends it to the audience whose channel failed.
OWNER_ONLY = frozenset({"lab.io_stalled", "scorer.failed", "audit.start_failed"})
OWNER_CLASSES = {
    "usage",
    "allocation",
    "security",
    "hidden",
}  # what the owner gets in a stand-in lab
# Section 6: refusals a confused agent cannot cause. `fetch_attack` is this module's name for
# the gate-3 refusals of a `.the_lab` tree entry or of the bundle under R-READ; the other
# `fetch_refused` refusals are policy (spec gap: both have one rule name in Section 6).
ATTACK_RULES = frozenset({"auth", "framing", "fetch_attack"})
SECRET_URL = re.compile(
    r"https://|http://(?:127\.0\.0\.1|localhost)[:/]"
)  # a URL that is a secret (the Slack webhook, the heartbeat address): https, or loopback http for a test's local server
GROUP_SECONDS = 600  # one grouped event per key per 10 minutes (Section 8, Limits 2)
GROUP_SECONDS_BY_EVENT = {"lab.paused": 3600}  # "at most once an hour per cause"
# Lab-tool rules whose repeats are not counted again: seconds within which a refusal with the same agent, rule and detail as a counted one is dropped
# (D-198, D-208). Each rule's detail must name what the call is about, so one repeated key is one mistake or one wait and distinct attempts differ:
# ``invalid`` (a wrong argument; the detail names the arguments' errors, 60 s: a parallel batch of one mistake); ``review_pending`` (the review of
# the commit named in the detail is still running and the agent was told to try again after ``review.submitted``; one count an hour for a wait that
# can last longer); ``audit_pending`` (the detail names the report and the audits owed; the same hour). Not in it: the boundary rules
# (``bad_path``, ``route``, ``role``, ...), whose fixed text distinct probes share, the attack rules, and ``unreviewed`` (no review exists or
# the call is not a minor change: an attempt at unreviewed code counts every time).
WAIT_RULES = (
    "review_pending",
    "audit_pending",
)  # "not yet": the same call again is one wait, not a new mistake (the digest counts them once per hour too)
POLICY_REPEAT_SECONDS = {"invalid": 60, **dict.fromkeys(WAIT_RULES, 3600)}
BACKLOG_SECONDS = 24 * 3600  # Section 8, Delivery 3
CHECK_TEXT = "[ping-check] synthetic event, please ignore"  # the text of every event :meth:`Pinger.send_check` sends
CHECK_SEQ = (
    10**9
)  # the check's events are numbered from here, so an inbox file of the check (named by seq) never overwrites a real one
MAX_BATCH = 50  # items one Slack message or email lists (Section 8, Limits 3); the rest go in the next window
# A hidden run's id or a hidden batch's (``HB-``) id (Section 0), searched in JSON text. No
# word boundaries, which an id after "_", a letter or an escaped newline ("\\nH-000123") would defeat; only a capital before it
# is excluded, so an alert id such as AL-000123 is not taken for an L- run.
HIDDEN_ID = re.compile(r"(?<![A-Z])(?:[HL]|HB|HW)-[0-9]{6,}")

Channel = Literal["slack", "email", "inbox"]


REPLY_CHARS = 1500  # the most of an event's agent text one news line carries (D-105)
AGENT_TEXT = {
    "request.replied": "The reply",
    "agent.no_progress": "Its last message",
    "agent.idle": "Its last message",
    "intent.notice": "The peer's words",
    "key_finding.released": "The claim",
    "finding.retracted": "The reason",
    "work.tagged": "The professor's reason",
    "finding.asked": "The question",
    "finding.answered": "The answer",
    "move.proposed": "The postdoc's reason",
    "move.answered": "The student's reason",
}  # the events whose ``data.text`` (agent-written) a news line says, and its label (D-105, D-107)


class Event(Strict):
    """One line of ``state/events.jsonl`` (spec Sec. 3.4, "Event")."""

    seq: int | None = None
    at: Time
    event: Annotated[
        str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*(?:\.[a-z0-9_]+)+$")
    ]
    severity: Literal["info", "warn", "urgent"]
    subject: Annotated[str, StringConstraints(max_length=80)]
    summary: Annotated[str, StringConstraints(max_length=200)]
    links: list[
        Annotated[
            str, StringConstraints(pattern=r"^[A-Za-z0-9_-]+(?:/[A-Za-z0-9_.-]+)*$")
        ]
    ] = Field(default_factory=list)
    data: dict[str, Any] = Field(default_factory=dict)


def addressed_to(data: dict[str, Any]) -> list[str]:
    """Return the agents an event is for: ``data["agent"]`` is one id (older journals, and every event for one agent) or a list of ids (D-186, D-196); none if absent."""
    to = data.get("agent")
    return [to] if isinstance(to, str) else list(to or ())


class Channels(Strict):
    """The channels of one audience for normal and urgent events."""

    normal: list[Channel]
    urgent: list[Channel]


class RouteOverride(Strict):
    """An entry of ``pings.routes``: a new audience, urgency, or both."""

    audience: Literal["professor", "owner"] | None = None
    urgent: bool | None = None


class PingConfig(Strict):
    """The ``pings`` section of ``lab.yaml`` (spec Sec. 2.3).

    ``slack_code_spans`` is proposed here: it sends Slack text in code spans, the fallback
    of Section 7 if the webhook turns out to parse text anyway.
    """

    slack: bool
    audiences: dict[Literal["professor", "owner"], Channels]
    routes: dict[str, RouteOverride] = Field(default_factory=dict)
    batch_minutes: int = Field(15, ge=1)
    policy_refusals_per_hour: int = Field(20, ge=1)
    attack_refusals_pause: int = Field(5, ge=1)
    slack_code_spans: bool = False

    @model_validator(mode="after")
    def _routes_name_known_events(self) -> "PingConfig":
        if unknown := set(self.routes) - EVENTS.keys():
            raise ValueError(f"pings.routes names unknown events {sorted(unknown)}")
        if set(self.audiences) != {"professor", "owner"}:
            raise ValueError("pings.audiences needs both professor and owner")
        return self


class Routing(NamedTuple):
    """Where one event goes: ``owner_event`` is whether it is grouped.

    An owner event is grouped even when a stand-in lab sends it to the inbox;
    ``pings.channel_failed`` is never grouped.
    """

    audience: str
    urgent: bool
    channels: list[str]
    owner_event: bool


@dataclass
class Item:
    """One thing to tell: one event, or the events of one group folded into a count."""

    name: str
    subject: str
    summary: str
    links: list[str]
    at: str
    count: int = 1
    seqs: list[int] = field(default_factory=list)


def emit(
    log: JsonlLog,
    event: str,
    subject: str,
    summary: str,
    *,
    severity: str | None = None,
    links: tuple[str, ...] = (),
    data: dict[str, Any] | None = None,
    at: str | None = None,
) -> int:
    """Validate an event and append it to the journal; return its ``seq``.

    Parameters
    ----------
    log : JsonlLog
        ``state/events.jsonl``.
    event : str
        The event name, for example ``scorer.failed``.
    subject : str
        The id the event is about.
    summary : str
        One line; cut to 200 characters (with ``...``).
    severity : str, optional
        ``info``, ``warn`` or ``urgent``; default ``urgent`` for an urgent event of the
        table, else ``info``.
    links : tuple of str
        Notebook paths.
    data : dict, optional
        Event data: ``agent`` and ``rule`` (or ``cause``) key the grouping, ``audience`` and
        ``channel`` belong to ``pings.channel_failed``, ``stage`` to a report, and
        ``hidden: true`` marks an event about a candidate's hidden evaluation.
    at : str, optional
        Time; default now.
    """
    # One line (spec Sec. 3.4, "Event"): a line break in free text (an alert's reason) would reach
    # every sink as a line of its own that looks lab-written.
    summary = " ".join(summary.split())
    summary = summary if len(summary) <= 200 else summary[:197] + "..."
    default = "urgent" if EVENTS.get(event, ("", False, ""))[1] else "info"
    entry = Event(
        at=at or utc_now(),
        event=event,
        severity=severity or default,
        subject=subject,
        summary=summary,
        links=list(links),
        data=data or {},
    )
    return log.append(entry.model_dump(exclude={"seq"}))


def event_class(event: Event) -> str | None:
    """Return an event's class; ``hidden`` by the one rule of Section 8 (review R3-18).

    An event is ``hidden`` whatever its name and the table's class if the table says so, or
    if an ``H-``, ``L-`` or ``HW-`` run id or an ``HB-`` batch id appears anywhere in it (its subject,
    summary, links or data: failing closed, so a hidden run named only in the data is still caught), or if its
    data says ``hidden: true`` (the emitter's mark for a candidate's hidden evaluation, for
    ``budget.lab_checks`` and for hidden cases). The digest never includes a hidden event.

    Returns
    -------
    str or None
        The class, or None for an event that is not in the table (a journal-only event).
    """
    searched = json.dumps([event.subject, event.summary, event.links, event.data])
    if (
        EVENTS.get(event.event, ("", False, None))[2] == "hidden"
        or bool(event.data.get("hidden"))
        or HIDDEN_ID.search(searched)
    ):
        return "hidden"
    return EVENTS.get(event.event, ("", False, None))[2]


class RefusalMonitor:
    """Turn the proxy's refusal reports into events (spec Sec. 6, "Which refusals are security events").

    An instance is the proxy's ``on_refusal(agent, rule, detail)`` callback, called once per refusal with that refusal's own rule. Each
    attack-class refusal is a ``security.refused`` event; ``pings.attack_refusals_pause`` of
    them from one agent within an hour pause that agent (``agent.paused``, cause
    ``security``). Policy refusals are counted per agent; past
    ``pings.policy_refusals_per_hour`` in an hour, ``agent.policy_refusals`` is raised, with the
    window's refusals counted by rule, most frequent first (rule codes only, never detail text). A
    lab tool's refusal of a rule in ``POLICY_REPEAT_SECONDS`` (a wrong argument, or "not yet": a review or audit still to come) with the same agent, rule and detail as one
    already counted within that rule's number of seconds is not counted again (a batch of
    identical calls is one mistake, a poll of a pending review is one wait, D-198, D-208). Every other refusal counts: the boundary rules
    (``bad_path``, ``route``, ``role``, ...) carry fixed text, so a repeat rule would hide
    distinct probes behind one key. A
    window is emptied when it fires, so an agent the owner resumes needs a fresh set of
    refusals to be paused again.

    Parameters
    ----------
    config : PingConfig
        Thresholds.
    events : JsonlLog
        The journal.
    pause : callable
        Called with the agent id to pause it (``serve``'s pause).
    clock : callable
        Seconds since the epoch; a fake in tests.
    """

    def __init__(
        self,
        config: PingConfig,
        events: JsonlLog,
        pause: Callable[[str], None],
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._config, self._events, self._pause, self._clock = (
            config,
            events,
            pause,
            clock,
        )
        self._windows: dict[
            tuple[str, bool], deque[tuple[float, str]]
        ] = {}  # per (agent, attack): (time, rule) of each refusal in the last hour
        self._counted: dict[
            tuple[str, str], dict[str, float]
        ] = {}  # per (agent, rule): the details counted within that rule's POLICY_REPEAT_SECONDS, oldest first (one window per table, so insertion order is expiry order)
        self._lock = threading.Lock()  # the proxy calls from worker threads

    def __call__(self, agent: str, rule: str, detail: str) -> None:
        """Count one refusal of ``rule`` by ``agent`` in its own window; raise events as needed.

        The pause comes first and the window is emptied only after it succeeded, so neither a
        failing ``pause`` nor a failing journal write lets an attack go uncounted.
        """
        with self._lock:
            now, attack = self._clock(), rule in ATTACK_RULES
            if rule in POLICY_REPEAT_SECONDS:
                counted = self._counted.setdefault((agent, rule), {})
                while (
                    counted
                    and next(iter(counted.values()))
                    <= now - POLICY_REPEAT_SECONDS[rule]
                ):
                    del counted[
                        next(iter(counted))
                    ]  # insertion order is time order: trim from the oldest
                if detail in counted:
                    return
                counted[detail] = now
            window = self._windows.setdefault((agent, attack), deque())
            window.append((now, rule))
            while window and window[0][0] <= now - 3600:
                window.popleft()
            limit = (
                self._config.attack_refusals_pause
                if attack
                else self._config.policy_refusals_per_hour + 1
            )
            fired = len(window) >= limit
            if fired and attack:
                self._pause(agent)
            stamp, data = utc_now(now), {"agent": agent, "rule": rule}
            if fired and not attack:
                by_rule = Counter(
                    r for _, r in window
                ).most_common()  # before the window is emptied
                data["rules"] = dict(by_rule)
            if fired:
                window.clear()
            if attack:
                emit(
                    self._events,
                    "security.refused",
                    agent,
                    f"{agent} refused ({rule}): {detail}",
                    data=data,
                    at=stamp,
                )
            if fired and attack:
                emit(
                    self._events,
                    "agent.paused",
                    agent,
                    f"{agent} paused after {limit} attack refusals in an hour",
                    data={"agent": agent, "cause": "security"},
                    at=stamp,
                )
            elif fired:
                emit(
                    self._events,
                    "agent.policy_refusals",
                    agent,
                    f"{agent} had more than {limit - 1} policy refusals in an hour ({', '.join(f'{r} {n}' for r, n in by_rule)})",
                    data=data,
                    at=stamp,
                )


class Pinger:
    """Deliver the journal's events to the professor and the owner (module docstring).

    Parameters
    ----------
    config : PingConfig
        The ``pings`` section.
    lab : str
        The lab's name, used in subjects (``[<lab>] <event>``): ``[A-Za-z0-9 ._-]``, 1 to 60.
    events : JsonlLog
        ``state/events.jsonl``; ``state/pings_sent.json`` is kept beside it. The pinger also
        appends ``pings.channel_failed`` to it.
    standin : bool
        A stand-in lab: the professor audience must be ``[inbox]`` for both urgencies.
    slack_webhook : str, optional
        The webhook URL (``secrets/slack_webhook``); needed if any audience lists ``slack``.
    sendmail, mail_owner : str, optional
        The site file's ``mail.sendmail`` (absolute path) and ``mail.owner``; needed for
        ``email``. Mail is sent from and to ``mail_owner`` only.
    inbox : pathlib.Path, optional
        ``<paths.scratch>/standin/inbox``; needed for ``inbox``.
    console_url : str
        The link in backlog summaries and emails (Section 7: the ``ssh -L`` forward).
    clock : callable
        Seconds since the epoch; a fake in tests.
    agent_command : list of str, optional
        ``lab_manager.agent_command``, set in a rehearsal, where the driver takes the owner's part and no owner channel exists.

    Raises
    ------
    ValueError
        If a listed channel is not set up, the lab name is malformed, a stand-in lab's
        professor audience is not ``[inbox]``, or the owner has no urgent channel and ``agent_command`` is not set (D-160).
    """

    def __init__(
        self,
        config: PingConfig,
        lab: str,
        events: JsonlLog,
        *,
        standin: bool = False,
        slack_webhook: str | None = None,
        sendmail: str | None = None,
        mail_owner: str | None = None,
        inbox: Path | None = None,
        console_url: str = "http://localhost:8765/",
        clock: Callable[[], float] = time.time,
        agent_command: list[str] | None = None,
    ) -> None:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,59}", lab):
            raise ValueError(f"malformed lab name {lab!r}")
        used = {c for a in config.audiences.values() for c in a.normal + a.urgent}
        for channel, ready in (
            ("slack", config.slack and slack_webhook),
            ("email", sendmail and mail_owner),
            ("inbox", inbox),
        ):
            if channel in used and not ready:
                raise ValueError(
                    f"channel {channel} is listed in pings.audiences but not set up"
                )
        if sendmail and not Path(sendmail).is_absolute():
            raise ValueError("mail.sendmail must be an absolute path")
        if mail_owner:
            email_message(
                mail_owner, mail_owner, "check", ""
            )  # refuses a malformed address now
        if slack_webhook and not SECRET_URL.match(slack_webhook):
            raise ValueError(
                "the Slack webhook must be an https URL (or loopback http in tests)"
            )
        professor = config.audiences["professor"]
        owner = config.audiences["owner"]
        if "inbox" in owner.normal + owner.urgent:
            raise ValueError(
                "the owner audience never uses the stand-in's inbox: hidden events go there"
            )
        if not owner.urgent and not agent_command:
            raise ValueError(
                "pings.audiences.owner.urgent is empty: nobody would hear of an urgent event (a rehearsal, whose lab_manager.agent_command is set, is the exception)"
            )
        if standin and (professor.normal != ["inbox"] or professor.urgent != ["inbox"]):
            raise ValueError(
                "in a stand-in lab the professor audience must be [inbox] for both"
            )
        self._config, self._lab, self._events, self._standin = (
            config,
            lab,
            events,
            standin,
        )
        self._webhook, self._sendmail, self._owner, self._inbox = (
            slack_webhook,
            sendmail,
            mail_owner,
            inbox,
        )
        self._url, self._clock = console_url, clock
        self._sent_path = events.path.with_name("pings_sent.json")
        self._cursor: dict[str, int] = (
            json.loads(self._sent_path.read_text()) if self._sent_path.exists() else {}
        )
        self._offset = 0  # bytes of the journal already read
        self._last_seq = 0
        self._cold = True  # the first read is the cold start
        self._outstanding: dict[
            str, set[int]
        ] = {}  # audience/channel -> seqs not yet delivered
        self._held: dict[
            tuple[str, tuple[str, ...], str, str], tuple[Item, Routing]
        ] = {}  # grouped, waiting
        self._group_sent: dict[tuple[str, tuple[str, ...], str, str], float] = {}
        self._queues: dict[str, list[Item]] = {}
        self._last_sent: dict[str, float] = {}
        self._failures: dict[str, int] = {}
        self.answers: dict[
            str, str
        ] = {}  # audience/channel -> the channel's answer to its last send: "HTTP 200", "sendmail exit 0", the inbox file names, or the failure
        self._retry_at: dict[str, float] = {}
        self._backlog: dict[
            str, tuple[Counter[str], list[int]]
        ] = {}  # per key: counts, seqs

    @property
    def failing(self) -> list[str]:
        """The audience/channel pairs whose last send failed (for the console's status line)."""
        return sorted(k for k, n in self._failures.items() if n)

    def route(self, event: Event) -> Routing | None:
        """Decide where an event goes (module docstring, step 1); None if it does not ping."""
        entry = EVENTS.get(event.event)
        if entry is None or entry[0] == "journal":
            return None
        audience, urgent, _ = entry
        override = self._config.routes.get(event.event)
        audience = (override and override.audience) or audience
        urgent = (
            urgent if override is None or override.urgent is None else override.urgent
        )
        urgent = urgent or bool(
            event.event == "report.accepted_by_postdoc"
            and event.data.get("audit_failed")
        )
        klass = event_class(event)
        if klass == "hidden":
            audience = "owner"
        owner_event = audience == "owner"
        if (
            self._standin
            and owner_event
            and klass not in OWNER_CLASSES
            and event.event not in OWNER_ONLY
            and event.data.get("cause") != "crash_loop"
        ):
            audience = (
                "professor"  # the stand-in's inbox gets the owner's operations events
            )
        channels = getattr(
            self._config.audiences[audience], "urgent" if urgent else "normal"
        )
        if event.event == "pings.channel_failed":
            audience = event.data["audience"]
            every = self._config.audiences[audience]
            channels = [
                c
                for c in dict.fromkeys(every.normal + every.urgent)
                if c != event.data["channel"]
            ]
            # Sent once per failing channel, never grouped: a group would hold the second
            # channel's failure for 10 minutes and send it on the first one's channels.
            owner_event = False
        return Routing(audience, urgent, list(channels), owner_event)

    def keys(self, event: Event, routing: Routing) -> list[str]:
        """Return the ``audience/channel`` pairs an event is delivered on: its route, and in a stand-in lab the owner's urgent channels for an ``ALSO_TO_OWNER`` event."""
        # not for a grouped event (a ``pings.routes`` override to the owner): a group sends on one audience's channels
        also = [f"owner/{c}" for c in self._config.audiences["owner"].urgent] if self._standin and event.event in ALSO_TO_OWNER and not routing.owner_event else []  # fmt: skip
        return list(dict.fromkeys([*(f"{routing.audience}/{c}" for c in routing.channels), *also]))  # fmt: skip

    def route_table(self) -> list[tuple[Event, Routing, list[str]]]:
        """Return, for every event of :data:`EVENTS` that pings, the event, its route and the ``audience/channel`` pairs it would use under the current ``pings`` section.

        Besides the table's own events, one row for each case where ``data`` changes the route: a report whose audit failed
        (``audit_failed``, urgent), an ``agent.died`` that is a ``crash_loop`` (stays with the owner in a stand-in lab)
        and a ``pings.channel_failed`` for each channel of each audience (it goes to that audience's other channels).
        """
        cases = [(name, {}) for name in EVENTS if name != "pings.channel_failed"]
        cases += [("report.accepted_by_postdoc", {"audit_failed": True}), ("agent.died", {"cause": "crash_loop"})]  # fmt: skip
        cases += [("pings.channel_failed", {"audience": a, "channel": c}) for a, every in self._config.audiences.items() for c in dict.fromkeys(every.normal + every.urgent)]  # fmt: skip
        rows = []
        for name, data in cases:
            event = Event(at=utc_now(), event=name, severity="info", subject="ping-check", summary=CHECK_TEXT, data=data)  # fmt: skip
            if (routing := self.route(event)) is not None:
                rows.append((event, routing, self.keys(event, routing)))
        return rows

    def send_check(self) -> tuple[list[str], bool]:
        """Send one synthetic event for each audience and urgency through the real channels; return one report line each and whether every send was answered well.

        The event is the first of :meth:`route_table` that routes to that audience and urgency and has no
        ``data``; its text says ``[ping-check]``. Each goes in its own batch window (the clock passed to
        :meth:`step` moves one window on), so each shows its own channels' answers: Slack's HTTP status,
        ``sendmail``'s exit status, the inbox file's name (:attr:`answers`). Call it on a pinger whose journal
        is a scratch file, not the lab's: the events are numbered from :data:`CHECK_SEQ` and are never in the lab's journal or
        ``pings_sent.json``. An inbox file of the check is deleted once its answer is recorded, so none stays among the stand-in's pings. A
        configured audience/channel that no send used is reported as "not exercised" and makes the result False (for example when
        ``pings.routes`` sends no event to an audience's urgent channels). A failed send stays queued and goes again with the next round's event.
        """
        self._events.seq = max(self._events.seq, CHECK_SEQ)
        rows, now, window = (
            self.route_table(),
            self._clock(),
            self._config.batch_minutes * 60 + 1,
        )
        lines, ok = [], True
        for i, (audience, urgent) in enumerate(
            (a, u) for a in ("professor", "owner") for u in (False, True)
        ):
            label = f"{audience} {'urgent' if urgent else 'normal'}"
            found = [(e, k) for e, r, k in rows if not e.data and (r.audience, r.urgent) == (audience, urgent)]  # fmt: skip
            if not found:
                lines.append(f"{label}: no event of the route table goes there")
                continue
            event, keys = found[0]
            self.answers = {k: v for k, v in self.answers.items() if k not in keys}
            emit(self._events, event.event, "ping-check", CHECK_TEXT)
            self.step(now + i * window)
            if (
                self._inbox
                and f"{audience}/inbox" in keys
                and f"{audience}/inbox" not in self.failing
            ):
                for name in (
                    self.answers[f"{audience}/inbox"].removeprefix("wrote ").split(", ")
                ):
                    if name >= f"{CHECK_SEQ:010d}":
                        (self._inbox / name).unlink(
                            missing_ok=True
                        )  # the answer is kept; the file would sort as the newest ping and wake the stand-in
            sends = [f"{k} {self.answers.get(k, 'not sent')}{' FAILED' if k in self.failing else ''}" for k in keys]  # fmt: skip
            ok = ok and not any(
                k in self.failing or k not in self.answers for k in keys
            )
            lines.append(f"{label} ({event.event}): " + "; ".join(sends))
        for k in sorted({f"{a}/{c}" for a, every in self._config.audiences.items() for c in every.normal + every.urgent} - self.answers.keys()):  # fmt: skip
            lines.append(f"{k}: not exercised")
            ok = False
        return lines, ok

    def undelivered(self, journal: Path, sent: Path) -> list[str]:
        """Return one line for each event of ``journal`` that did not reach a channel its route gives, judged by the cursors in ``sent`` (``state/pings_sent.json``).

        A read-only check for the driver: it opens neither file for writing, so it can run beside the lab. Build the pinger it is
        called on with a scratch journal, as ``lab_manager.ping_check`` does, never with the lab's ``events.jsonl``: opening a
        :class:`~autoresearch.durable.JsonlLog` cuts off a last line that has no newline, which may be one ``serve`` is writing. An
        event still in its group or batch window counts as not delivered, so run it when the lab is quiet.
        """
        cursor = json.loads(sent.read_text()) if sent.exists() else {}
        late = []
        for line in journal.read_bytes().splitlines():
            try:
                event = Event.model_validate_json(line)
            except ValueError:
                continue  # a line that is not an event (the pinger skips it too), or an unfinished last line
            if (routing := self.route(event)) is not None:
                late += [f"{event.event} (seq {event.seq}) not delivered on {k}" for k in self.keys(event, routing) if cursor.get(k, 0) < (event.seq or 0)]  # fmt: skip
        return late

    def step(self, now: float | None = None) -> int:
        """Read new events, release grouped ones, and deliver what is due; return sends made.

        Call it every few seconds. Never raises for a failed delivery: that is retried.
        ``now`` (seconds since the epoch) replaces the clock; :meth:`send_check` uses it to pass the batch window.
        """
        now = self._clock() if now is None else now
        with self._events.path.open("rb") as journal:
            journal.seek(self._offset)
            data = journal.read()
        complete = data[
            : data.rfind(b"\n") + 1
        ]  # a last line without a newline is unfinished
        for line in complete.splitlines(keepends=True):
            # Past this line before it is handled: an event that raises is skipped once,
            # and the lines after it are read at the next step, not lost until a restart.
            self._offset += len(line)
            try:
                event = Event.model_validate_json(line)
            except ValueError:
                logger.exception(
                    "%s: skipped a line that is not an event", self._events.path
                )
                continue
            self._last_seq = max(self._last_seq, event.seq or 0)
            routing = self.route(event)
            if routing is None:
                continue
            item = Item(
                event.event,
                event.subject,
                event.summary,
                event.links,
                event.at,
                1,
                [event.seq],
            )
            keys = [k for k in self.keys(event, routing) if (event.seq or 0) > self._cursor.get(k, 0)]  # fmt: skip
            if not keys:
                continue  # already delivered before the last stop
            for key in keys:
                self._outstanding.setdefault(key, set()).add(event.seq)
            old = now - datetime.fromisoformat(event.at).timestamp() > BACKLOG_SECONDS
            if self._cold and old:
                for key in keys:
                    counts, seqs = self._backlog.setdefault(key, (Counter(), []))
                    counts[event.event] += 1
                    seqs.append(event.seq)
            elif routing.owner_event:
                group = (
                    event.event,
                    tuple(addressed_to(event.data)),  # a list is not hashable
                    event.data.get("rule") or event.data.get("cause") or "",
                    routing.audience,  # a hidden event never shares a group with an agent-visible one
                )
                held, kept = self._held.get(
                    group, (item, routing._replace(channels=[]))
                )
                if held is not item:  # the count grows; the text is the latest event's
                    held.subject, held.summary = item.subject, item.summary
                    held.links, held.at = item.links, item.at
                    held.count += 1
                    held.seqs.append(event.seq)
                # The channels this event still needs, added to the group's: after a restart
                # an older event may be due on fewer channels than a newer one.
                channels = dict.fromkeys(
                    [*kept.channels, *(k.split("/")[1] for k in keys)]
                )
                self._held[group] = (held, kept._replace(channels=list(channels)))
                self._release(group, now)  # the first of a key goes at once
            else:
                for key in keys:
                    self._queues.setdefault(key, []).append(item)
        if self._cold:
            for key, (counts, seqs) in self._backlog.items():
                text = ", ".join(f"{n} x {name}" for name, n in sorted(counts.items()))
                summary = f"{sum(counts.values())} undelivered events older than 24 hours ({text}); see {self._url}"
                self._queues.setdefault(key, []).append(
                    Item("pings.backlog", "", summary, [], utc_now(now), 1, seqs)
                )
            self._cold = False
        for group in list(self._held):
            self._release(group, now)
        sent = sum(self._flush(key, now) for key in list(self._queues))
        cursors = {
            key: (min(seqs) - 1 if seqs else self._last_seq)
            for key, seqs in self._outstanding.items()
        }
        cursors = {**{k: self._last_seq for k in self._cursor}, **cursors}
        if cursors != self._cursor:
            self._cursor = cursors
            write_durable(self._sent_path, json.dumps(cursors, sort_keys=True) + "\n")
        return sent

    def _release(
        self, group: tuple[str, tuple[str, ...], str, str], now: float
    ) -> None:
        """Queue a held group as one item if its interval since the last one has passed."""
        wait = GROUP_SECONDS_BY_EVENT.get(group[0], GROUP_SECONDS)
        if now - self._group_sent.get(group, -wait) >= wait:
            item, routing = self._held.pop(group)
            self._group_sent[group] = now
            for channel in routing.channels:
                self._queues.setdefault(f"{routing.audience}/{channel}", []).append(
                    item
                )

    def _flush(self, key: str, now: float) -> int:
        """Send a queue if its batch window and any retry wait are over; return 1 if it sent.

        A Slack message or email lists at most :data:`MAX_BATCH` items and ends "and N more; see
        <console>"; the others stay queued and go in the next window (Section 8, Limits 3).
        """
        queue = self._queues[key]
        audience, channel = key.split("/")
        window = 0 if channel == "inbox" else self._config.batch_minutes * 60
        if (
            not queue
            or now < self._retry_at.get(key, 0)
            or now - self._last_sent.get(key, -window) < window
        ):
            return 0
        queue, rest = (
            (queue, [])
            if channel == "inbox"
            else (queue[:MAX_BATCH], queue[MAX_BATCH:])
        )
        count = sum(item.count for item in queue)
        medium = "slack_code" if self._config.slack_code_spans else "slack"
        try:
            if channel == "inbox":
                self._inbox.mkdir(mode=0o700, parents=True, exist_ok=True)
                names = []
                for item in queue:
                    record = {
                        "seq": item.seqs[0],
                        "at": item.at,
                        "event": item.name,
                        "count": item.count,
                        "links": item.links,
                        "subject": show(item.subject, "text"),
                        "summary": show(item.summary, "text"),
                    }
                    names.append(f"{item.seqs[0]:010d}-{item.name}.json")
                    write_durable(self._inbox / names[-1], json.dumps(record) + "\n")
                answer = "wrote " + ", ".join(names)
            else:
                lines = [
                    self._line(item, "text" if channel == "email" else medium)
                    for item in queue
                ]
                if rest:
                    lines.append(
                        f"and {sum(item.count for item in rest)} more; see {self._url}"
                    )
                header = (
                    f"[{self._lab}] {queue[0].name}"
                    if len(queue) == 1
                    else f"[{self._lab}] {count} events"
                )
                if channel == "slack":
                    text = (
                        f"[{self._lab}] {lines[0]}"
                        if len(queue) == 1
                        else "\n".join([header, *lines])
                    )
                    reply = httpx.post(
                        self._webhook, json=slack_payload(text), timeout=10
                    )
                    answer = f"HTTP {reply.status_code}"
                    # Slack, "Sending messages using incoming webhooks": success is HTTP 200 with the text "ok".
                    if reply.status_code != 200 or reply.text.strip() != "ok":
                        raise RuntimeError(f"Slack answered {reply.status_code}")
                else:
                    message = email_message(
                        self._owner,
                        self._owner,
                        header,
                        "\n".join([*lines, f"Console: {self._url}"]),
                    )
                    # Section 7: `sendmail -i -- <addr>`, the message on stdin, never `-t`.
                    done = subprocess.run(  # noqa: S603
                        [self._sendmail, "-i", "--", self._owner],
                        input=message.as_bytes(),
                        check=True,
                        capture_output=True,
                        timeout=30,
                    )
                    answer = f"sendmail exit {done.returncode}"
        except (
            OSError,
            RuntimeError,
            httpx.HTTPError,
            subprocess.SubprocessError,
        ) as error:
            # The answer, not the error text: a failed ``sendmail``'s error holds its command line, which names the owner's address, and the log and ``ping-check`` must not. An ``OSError`` gives its ``strerror`` and ``errno`` (a missing ``sendmail``, a full disk); its file name is left out, which could name an address.
            self.answers[key] = (
                f"sendmail exit {error.returncode}"
                if isinstance(error, subprocess.CalledProcessError)
                else str(error)
                if isinstance(error, RuntimeError)
                else f"{type(error).__name__}: {error.strerror} (errno {error.errno})"
                if isinstance(error, OSError)
                else type(error).__name__
            )
            fails = self._failures[key] = self._failures.get(key, 0) + 1
            self._retry_at[key] = (
                now + min(2 ** (fails - 1), 60) * 60
            )  # 1, 2, 4, ... 60 minutes
            logger.error(
                "ping delivery on %s failed (%d in a row): %s",
                key,
                fails,
                self.answers[key],
            )
            if fails == 3:
                emit(
                    self._events,
                    "pings.channel_failed",
                    key,
                    f"{channel} delivery failed 3 times in a row",
                    data={"audience": audience, "channel": channel},
                )
            return 0
        self.answers[key] = answer
        logger.info("ping sent on %s: %s", key, answer)
        self._failures[key] = 0
        self._last_sent[key] = now
        self._queues[key] = rest
        for item in queue:
            self._outstanding[key] -= set(item.seqs)
        return 1

    @staticmethod
    def _line(item: Item, medium: str) -> str:
        """One line of a message: name, count, the summary and subject (agent text, shown), links.

        Line breaks in agent text become spaces, so a summary cannot start a line that looks
        like the lab's own.
        """
        text = f"{item.name}{f' (x{item.count})' if item.count > 1 else ''}: {show(item.summary, medium)}"
        if item.subject:
            text += f" [{show(item.subject, medium)}]"
        return " ".join((text + "".join(f" {link}" for link in item.links)).split())
