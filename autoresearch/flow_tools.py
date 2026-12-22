"""The approach, request, report and budget tools of Phase 1 (work package 14).

Interface specification Section 5.2, "Board, findings and ideas" and "Postdoc, professor, ...", the rows
whose "From" is 1. One class, :class:`FlowTools`, holds them, so the rules they share are written once:

* **One way to ask the postdoc.** A student reaches the postdoc only through a lab tool (proxy rule 2), and
  every such tool (``write_approach_note``, ``request_postdoc``, ``submit_report``) calls
  :meth:`FlowTools.open_request`: a ``request`` record and a private thread between the two, with the
  message posted as the student. Replies go through ``reply_request``, because the proxy refuses an agent
  a lab-managed thread (``lab_threads``). Every message passes the proxy's text rules (``Proxy.text_rules``: ``message_max_chars`` gives ``too_long``;
  a mentioned human, or the postdoc mentioned by a student, gives ``invalid``) and is counted on the proxy's one
  per-agent counter (``rate_limited``); all are checked before anything is written.
* **R-VIEW.** A peer's approach, request or report looks exactly like one that does not exist
  (``not_found``, one sentence). A placeholder that names a hidden run or anything the caller may not cite
  gets the same ``unresolved_placeholder`` sentence as one that names nothing.
* **Results are never typed.** A report's table cells, and the postdoc's digest commentary, may hold a
  result only as a placeholder (``{{T-000123:rel_l2}}``, ``{{C-P-001-01:full}}``), which the lab fills in
  when it writes the record. Any digit outside a placeholder that resolves or the id of an existing record is refused (:meth:`FlowTools.typed_digits`).
* **Budgets.** ``allocate_budget`` and ``extend_pool`` write the decision directly while the amount is within
  ``budget.approval.per_student`` or ``budget.problem.ceiling``, else file an approval request that
  :meth:`FlowTools.step` applies, once, after the professor approves it.

:meth:`FlowTools.step` also ends the objection window of an approach (``communication.objection_turns``
postdoc turns, counted by :class:`~autoresearch.lab_view.LabView`).
"""

from __future__ import annotations

import fnmatch
import json
import re
from collections.abc import Callable, Collection, Sequence
from typing import Any, Literal

import httpx
from pydantic import Field, ValidationError

from autoresearch.durable import read_jsonl
from autoresearch.git_fetch import lab_git, tree_entries
from autoresearch.lab_tools import Refusal, Tool
from autoresearch.lab_view import LabView, has_work
from autoresearch.pings import _HIDDEN_ID, emit
from autoresearch.proxy import Agent, check_humans
from autoresearch.proxy import Refusal as ProxyRefusal
from autoresearch.records import (
    KINDS,
    WIDTH,
    Alert,
    Amendment,
    Approach,
    Audit,
    Checkpoint,
    Digest,
    Direction,
    Handoff,
    IdeaNote,
    Investigation,
    Objection,
    Problem,
    Question,
    Report,
    Request,
    Review,
    Scope,
    Strict,
    Subject,
    Verdict,
    append_decision,
    approach_ended,
    current_mark,
    glob_records,
    ident,
    list_records,
    next_id,
    notebook_commit,
    read_decisions,
    record_path,
    record_sha256,
    tool_input,
    write_record,
)
from autoresearch.scoring import VISIBLE_KINDS
from autoresearch.show import show
from autoresearch.submission import IN_FLIGHT, Submission, milli
from autoresearch.trial import utc_now, write_durable
from autoresearch.trial_tools import TrialTools

BODY_MAX_CHARS = 20_000  # the body of a record an agent writes; not a message
# Spec Sec. 3.3 and Plan L410-420: what a student supplies for each reason it may give (judged ones count against the allowance from phase 3).
REQUEST_FIELDS = {
    "blocked": ("attempts", "searched"), "problem_change": ("change", "evidence"), "more_budget": ("used", "would_buy"),
    "early_kill": ("trials",), "early_success": ("trials",), "overlap": ("own_position", "other_position"),
    "alert": ("wrong", "affects"),
}  # fmt: skip
JUDGED = frozenset(REQUEST_FIELDS) - {"alert"}
CLOSED_BY_REPLACE = "agent replaced"  # the reason a replaced student's open requests are closed with (Q-FLOW-2)
PLACEHOLDER = re.compile(r"\{\{([A-Za-z0-9-]+):([A-Za-z0-9_]+)\}\}")
# A lab id (``T-000123``, ``C-P-001-01``, ``D-2026-12-14``): the only digits allowed outside a placeholder.
LAB_ID = re.compile(
    rf"(?<![\w-])(?:{'|'.join(f'{prefix}-[0-9]{{{width},}}' for prefix, width in WIDTH.items())}"
    r"|C-P-[0-9]{3}-[0-9]{2}|D-[0-9]{4}-[0-9]{2}-[0-9]{2})(?![\w-])"
)
UNRESOLVED = "the placeholder {{{{{id}:{metric}}}}} does not name a scored trial of this report or a released candidate of its approach"


class WriteApproachNote(tool_input(Approach, "A")):  # type: ignore[misc]
    """The A fields of an approach and its plan."""

    body: str = Field(max_length=BODY_MAX_CHARS)


class WriteHandoff(tool_input(Handoff, "A")):  # type: ignore[misc]
    """The A fields of the handoff note, and the approach whose end it is written for."""

    approach: ident("A")


class RequestPostdoc(tool_input(Request, "A")):  # type: ignore[misc]
    """The A fields of a request and the message to the postdoc."""

    text: str


class ReplyRequest(Strict):
    """A reply in a request's thread; ``mark``, ``close``, ``hold``, ``extend_reason`` and ``summary`` are the postdoc's.

    ``summary`` (one paragraph, at most 600 characters) is what the discussion settled: required to close a request and
    to answer a ``blocked`` or ``more_budget`` one, so that the console's meetings page has more than a header. ``hold``
    true sets the request ``held``: the student waits on the postdoc, the lab lets it stop and the summary says what it
    waits for (also required). A held request stays held through every reply until the postdoc gives ``hold`` false (D-109).
    """

    request: ident("R")
    text: str
    mark: Literal["warranted", "unwarranted"] | None = None
    close: bool = False
    hold: bool | None = Field(None, description="Postdoc only: true makes the student wait on you (give in summary what it waits for); it stays held through your replies until one gives false.")  # fmt: skip
    extend_reason: str | None = None
    summary: str | None = None


class PostCheckpoint(tool_input(Checkpoint, "A")):  # type: ignore[misc]
    """The A fields of a checkpoint: what the student tried, its best trials, its dead ends, what it does next and why."""


QUOTE_MIN_WORDS = 3  # a shorter quote, such as "yes", is in almost any typed text (D-086, the lead's choice)
WORDS = Field(
    None,
    description=f"Postdoc only: when the item comes from the professor's own words, the sentence he typed to you (at least {QUOTE_MIN_WORDS} words, copied exactly).",
)  # the one ``professor_words`` field of the postdoc's item-creating tools (spec Sec. 3.2, C-12 (d)); :meth:`FlowTools.originator` checks it


class PostIdeaNote(tool_input(IdeaNote, "A")):  # type: ignore[misc]
    """The A fields of an idea note."""

    professor_words: str | None = WORDS


class SetIdeaNoteStatus(Strict):
    """The postdoc's decision on an idea note; a status other than ``open`` needs its reason."""

    note: ident("N")
    status: Literal["open", "promoted", "parked", "dropped"]
    reason: str | None = None


class AgreeApproach(Strict):
    """The postdoc's answer to an approach note."""

    approach: ident("A")
    decision: Literal["agreed", "object"]
    reason: str | None = None


class AmendApproach(Strict):
    """An amendment; ``touches`` names what it would change that needs the postdoc."""

    approach: ident("A")
    text: str
    reason: str
    touches: list[Literal["success_test", "evaluation", "pool"]] = Field(
        default_factory=list
    )


class SubmitReport(tool_input(Report, "A")):  # type: ignore[misc]
    """The A fields of a report and its body."""

    body: str = Field("", max_length=BODY_MAX_CHARS)


class RecordVerdict(Strict):
    """The postdoc's judgement of a report."""

    report: ident("RP")
    accept: bool
    verdict: Verdict | None = None
    reason: str | None = None


class AskProfessor(Strict):
    """A question for the professor, or a follow-up on one (``question``)."""

    text: str
    links: list[str] = Field(default_factory=list)
    question: ident("Q") | None = None
    close: bool = False


class RaiseAlert(Strict):
    """A lab-wide alert: what it holds and why."""

    scope: Scope
    reason: str
    professor_words: str | None = WORDS


class ClearAlert(Strict):
    """Close an open alert."""

    alert: ident("AL")
    reason: str


class AllocateBudget(Strict):
    """Give a student a share of a problem's pool."""

    problem: ident("P")
    student: str = Field(pattern=r"^student[1-8]-g[0-9]+$")
    node_hours: float = Field(ge=0)
    trials: int = Field(ge=0)


class ExtendPool(Strict):
    """Set a problem's pool to larger values."""

    problem: ident("P")
    node_hours: float = Field(ge=0)
    trials: int = Field(ge=0)
    days: int = Field(ge=0)
    reason: str
    review_node_hours: float | None = Field(None, ge=0, description="Phase 2: node-hours to add to the problem's review budget (checkers' trials). Always asks the professor; the pool values above stay as they are if you give the current ones.")  # fmt: skip


class WriteProblemStatement(tool_input(Problem, "A")):  # type: ignore[misc]
    """The A fields of a problem and its body."""

    body: str = Field("", max_length=BODY_MAX_CHARS)
    professor_words: str | None = WORDS


class WriteDigestCommentary(Strict):
    """The postdoc's commentary on a digest."""

    digest: str = Field(pattern=r"^D-[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    text: str = Field(max_length=BODY_MAX_CHARS)


class Messenger:
    """Posts to the_lab.api as an agent, for the lab tools (spec Sec. 6, "Messages the lab writes").

    Parameters
    ----------
    client : httpx.Client
        The visible server with the admin login; a post carries ``X-Agent-Id`` of the sender, as the proxy would send it.
    api_id : callable
        ``api_id(lab id) -> the_lab.api id`` (``Sessions.read_record(...).lab_api_agent_id``).
    rules : callable
        ``Proxy.text_rules``: the proxy's size and mention rules, so a message a tool posts for an
        agent obeys what a message the agent sends obeys (spec Sec. 6, "Message rules").
    charge : callable
        ``Proxy.charge_write``: the one per-agent counter of 30 message writes an hour.
    """

    def __init__(
        self,
        client: httpx.Client,
        api_id: Callable[[str], str],
        rules: Callable[[Agent, dict[str, Any]], set[str]],
        charge: Callable[[Agent], None],
    ) -> None:
        self.client, self.api_id, self.rules, self.charge = (
            client,
            api_id,
            rules,
            charge,
        )

    def check(self, sender: Agent, body: dict[str, Any]) -> None:
        """Run the proxy's text rules on a message body that a tool will post as ``sender``.

        Raises
        ------
        Refusal
            ``too_long`` (over ``message_max_chars``), or ``invalid`` for any other rule the
            proxy would refuse (a human mentioned, the postdoc mentioned by a student); the
            reason names the proxy's rule. Also ``invalid`` when the list of humans cannot be read
            (the check fails closed).
        """
        try:
            if unknown := self.rules(sender, body):
                humans = self.client.get("/api/v1/humans")
                humans.raise_for_status()
                check_humans(unknown, humans.json())
        except ProxyRefusal as refusal:
            raise Refusal("too_long" if refusal.rule == "message_size" else "invalid", str(refusal)) from None  # fmt: skip
        except (
            httpx.HTTPError,
            ValueError,
        ):  # fail closed, as the proxy's own check does (rule_check_failed)
            raise Refusal("invalid", "the lab server could not answer the check for a mentioned human; try again later") from None  # fmt: skip

    def send(
        self,
        sender: Agent,
        text: str,
        *,
        thread: int | None = None,
        members: Sequence[str] = (),
        title: str = "",
    ) -> int:
        """Post ``text`` as ``sender``, in ``thread`` or in a new private thread with ``members``; return the thread id.

        Raises
        ------
        Refusal
            What :meth:`check` raises, or ``rate_limited`` when the sender has written 30 messages in an hour.
        """
        self.check(sender, {"text": text, "title": title[:200]})
        try:
            self.charge(sender)
        except ProxyRefusal as refusal:
            raise Refusal("rate_limited", refusal.detail) from None
        headers = {"X-Agent-Id": sender.api_id}
        if thread is None:
            body = {
                "title": title[:200],
                "text": text,
                "visibility": "private",
                "members": [self.api_id(m) for m in members],
            }
            reply = self.client.post("/api/v1/threads", json=body, headers=headers)
        else:
            reply = self.client.post(
                "/api/v1/messages",
                json={"thread_id": thread, "text": text},
                headers=headers,
            )
        reply.raise_for_status()
        return reply.json()["thread"]["id"] if thread is None else thread


def leaves(value: object) -> list[object]:
    """Return the leaf values of nested lists and dicts."""
    if isinstance(value, dict):
        return [x for v in value.values() for x in leaves(v)]
    return [x for v in value for x in leaves(v)] if isinstance(value, list) else [value]


class FlowTools:
    """The Phase 1 tools that write records and move requests, reports and budgets.

    Parameters
    ----------
    sub : Submission
        Settings, notebook, journal, decision log, budgets.
    trials : TrialTools
        For the scores and candidates a report may cite.
    view : LabView
        For the postdoc turns that end an objection window.
    messenger : Messenger
        Posts the messages of the tools.
    professor_typed : callable
        ``() -> list[str]``: what the professor typed to the postdoc in the last 30 minutes
        (:meth:`~autoresearch.sessions.Sessions.professor_typed`); default: nothing, so no item is ``professor_present``.
    """

    def __init__(
        self, sub: Submission, trials: TrialTools, view: LabView, messenger: Messenger,
        professor_typed: Callable[[], list[str]] = lambda: [],
    ) -> None:  # fmt: skip
        self.sub, self.trials, self.view, self.messenger = sub, trials, view, messenger
        self.professor_typed = professor_typed
        self._threads: set[int] | None = None  # the lab-managed threads, for the proxy

    def tools(self) -> list[Tool]:
        """Return the tools of this class for :func:`autoresearch.lab_tools.make_handler`."""
        s, p = frozenset({"student"}), frozenset({"postdoc"})
        return [
            Tool("write_approach_note", s, 1, WriteApproachNote, self.write_approach_note),
            Tool("agree_approach", p, 1, AgreeApproach, self.agree_approach),
            Tool("amend_approach", s, 1, AmendApproach, self.amend_approach),
            Tool("write_handoff", s, 1, WriteHandoff, self.write_handoff),
            Tool("request_postdoc", s, 1, RequestPostdoc, self.request_postdoc),
            Tool("reply_request", s | p, 1, ReplyRequest, self.reply_request),
            Tool("submit_report", s, 1, SubmitReport, self.submit_report),
            Tool("post_checkpoint", s, 1, PostCheckpoint, self.post_checkpoint),
            Tool("post_idea_note", s | p, 1, PostIdeaNote, self.post_idea_note_tool),
            Tool("set_idea_note_status", p, 1, SetIdeaNoteStatus, self.set_idea_note_status),
            Tool("record_verdict", p, 1, RecordVerdict, self.record_verdict),
            Tool("ask_professor", p, 1, AskProfessor, self.ask_professor),
            Tool("raise_alert", p, 1, RaiseAlert, self.raise_alert),
            Tool("clear_alert", p, 1, ClearAlert, self.clear_alert),
            Tool("allocate_budget", p, 1, AllocateBudget, self.allocate_budget),
            Tool("extend_pool", p, 1, ExtendPool, self.extend_pool),
            Tool("write_problem_statement", p, 1, WriteProblemStatement, self.write_problem_statement),
            Tool("write_digest_commentary", p, 1, WriteDigestCommentary, self.write_digest_commentary),
        ]  # fmt: skip

    def lab_threads(self) -> set[int]:
        """Return the ids of the lab-managed threads (those of requests and questions), which the proxy keeps agents out of (``Proxy(lab_threads=...)``)."""
        if self._threads is None:
            records = [
                *list_records(self.sub.notebook, Request),
                *list_records(self.sub.notebook, Question),
            ]
            self._threads = {int(r.thread_id) for r in records if r.thread_id}
        return set(self._threads)

    # ------------------------------------------------------------------------- shared

    def names(self, ident_: str, metric: str | None = None) -> bool:
        """Whether ``ident_`` names something an author may cite, and with ``metric``, a value the lab can fill in.

        A trial of the visible server (with ``metric``: one scored ``ok`` that has the metric), a
        candidate (with ``metric``: only ``full``), or a notebook record (no metric). A hidden or
        unknown id names nothing, so R-VIEW holds: both give the same answer.
        """
        if ident_.startswith("T-"):
            run, score = self.sub.runs.get(ident_), self.trials.score(ident_)
            return run is not None and run.kind in VISIBLE_KINDS and (metric is None or (score is not None and score["status"] == "ok" and any(metric in c for c in score["cases"].values())))  # fmt: skip
        if ident_.startswith("C-P-"):
            return metric in (None, "full") and any(c.id == ident_ for c in self.trials.candidates())  # fmt: skip
        return metric is None and any(glob_records(self.sub.notebook, cls, ident_) for cls in KINDS.values())  # fmt: skip

    def typed_digits(self, text: str) -> list[str]:
        """Return every digit of ``text`` that stands outside a placeholder that resolves or the id of an existing record.

        A result may be written only as a placeholder (``{{T-000123:rel_l2}}``), which the lab fills in. Any
        other digit is refused, so no spelling of a number gets through (``x0.93``, ``1e-3``, ``0,93``,
        ``.93``): ``str.isnumeric`` also catches the digits of other scripts, fractions such as ``½`` and
        Roman numerals. A placeholder or an id that names nothing keeps its digits in the result (a made-up
        ``T-000093`` or ``{{x:0_93}}`` would carry a number). Words ("zero point nine") are not caught; that is
        a limit of the rule, not of its code.
        """
        rest = PLACEHOLDER.sub(lambda m: " " if self.names(*m.groups()) else m[0], text)
        rest = LAB_ID.sub(lambda m: " " if self.names(m[0]) else m[0], rest)  # a space, so that the cut-out pieces do not join  # fmt: skip
        return [char for char in rest if char.isnumeric()]

    # ------------------------------------------------------------ summaries, ideas, direction

    def fill(self, text: str) -> str:
        """Return ``text`` with each placeholder the lab can resolve replaced by its value, for display (console plan R3).

        ``{{T-...:m}}`` becomes the mean over cases of measure ``m`` of the trial's ``agent_view`` score with the
        evaluator version that scored it, ``{{C-...:full}}`` the released rounded score of the candidate. A
        placeholder that names a hidden run, an unscored trial, an unreleased candidate or a measure nobody
        scored stays as typed, and so does everything else.
        """

        def value(match: re.Match[str]) -> str:
            what, metric = match.groups()
            if not self.names(what, metric):
                return match[0]
            if what.startswith("T-"):
                mean, version = self.trials.working_mean([what], metric), self.trials.score(what)["evaluator_version"]  # fmt: skip
                return f"{mean:.6g} (evaluator {version[:12]})"
            problem = what[2:].rsplit("-", 1)[0]  # C-P-001-01 -> P-001
            row = next((r for r in self.trials.ranked(problem) if r["candidate"] == what and r["full_rounded"] is not None), None)  # fmt: skip
            return match[0] if row is None else f"{row['full_rounded']:g}"

        return PLACEHOLDER.sub(value, text)

    def post_checkpoint(self, agent: Agent, a: PostCheckpoint) -> dict[str, Any]:
        """Write the student's summary of an approach: what it tried, its best trials, its dead ends, what it does next and why.

        The approach must be the caller's and ``agreed`` or ``student_choice_stands``; the best trials must be its own
        ``agent`` trials; every placeholder must resolve (:meth:`resolve`). Digits are allowed (console plan R4): the
        console shows the prose as written by the student and not checked by the lab. The lab fills the snapshots
        (``scores`` of the best trials, ``budget_used`` of the student on the approach, ``current_best`` of the
        problem), writes the record and the journal-only event ``checkpoint.posted``, whose journal position ends
        :meth:`~autoresearch.submission.Submission.summary_due`. Nothing is written if a check refuses.
        """
        sub = self.sub
        approach = self.mine(agent, Approach, a.approach)
        if approach.status not in ("agreed", "student_choice_stands"):
            raise Refusal("approach_not_agreed", f"{approach.id} is {approach.status}; the postdoc has to agree to it first")  # fmt: skip
        ours = sub.approach_trials(approach.id, frozenset({"agent"}))
        if missing := [t for t in a.best_trial_ids if t not in ours]:
            raise Refusal("invalid", f"{missing[0]} is not a trial of {approach.id}")
        self.resolve(" ".join([*a.tried, *a.dead_ends, a.next_step, a.why]), approach)
        problem, _ = sub.find(Problem, approach.problem)
        used, count = sub.spent(student=agent.lab_id, approach=approach.id)
        record = self.make(
            Checkpoint, id=next_id(sub.notebook, Checkpoint), originator=agent.lab_id, created_at=utc_now(),
            scores={t: self.trials.working_mean([t]) for t in a.best_trial_ids}, budget_used={"node_hours": used / 1000, "trials": count},
            current_best=self.view.problem_view(problem, agent.lab_id)["current_best"],
            **{n: getattr(a, n) for n in PostCheckpoint.model_fields},
        )  # fmt: skip
        write_record(sub.notebook, record, problem=approach.problem)
        sub.posted[approach.id] = emit(sub.events, "checkpoint.posted", approach.id, f"{agent.lab_id} posted {record.id} on {approach.id}", data={"agent": agent.lab_id, "checkpoint": record.id})  # fmt: skip
        return {"checkpoint": record.id, "scores": record.scores, "budget_used": record.budget_used, "current_best": record.current_best}  # fmt: skip

    def originator(
        self, agent: Agent, words: str | None
    ) -> tuple[str, str | None, dict[str, str]]:
        """Return the originator of an item the postdoc creates, the quote the item keeps (``professor_words``, or ``None``), and what the tool adds to its answer (spec Sec. 3.2, ``professor_present``; C-12 (d), R5-35).

        With no ``words`` the item is the caller's. With ``words`` (the sentence the professor typed, as the postdoc quotes it) the
        item is ``professor_present`` only if the words, as whole words in the same order with case and punctuation kept,
        have at least 3 words and lie inside one text of :attr:`professor_typed` (what the professor typed in the last 30 minutes,
        checked by the lab outside the agent's container). Otherwise the item is the caller's and the answer says why.

        Raises
        ------
        Refusal
            ``invalid`` for ``words`` from anyone but the postdoc, or over ``communication.message_max_chars``.
        """
        if words is None:
            return agent.lab_id, None, {}
        if (
            agent.role != "postdoc"
            or len(words) > self.sub.lab.communication.message_max_chars
        ):
            raise Refusal("invalid", f"professor_words is for the postdoc, at most {self.sub.lab.communication.message_max_chars} characters")  # fmt: skip
        quote = " ".join(words.split())
        # Whole words in order, punctuation kept as its own token: "freeze the encoder" is not in "unfreeze the encoder".
        tokens = lambda text: "\0" + "\0".join(re.findall(r"\w+|[^\w\s]", text)) + "\0"  # noqa: E731
        if len(re.findall(r"\w+", quote)) < QUOTE_MIN_WORDS:
            why = f"it has fewer than {QUOTE_MIN_WORDS} words"
        elif not (typed := self.professor_typed()):
            why = "the lab saw no typing by the professor to you in the last 30 minutes"
        elif not any(tokens(quote) in tokens(t) for t in typed):
            why = "those words are in nothing the professor typed to you in the last 30 minutes"
        else:
            return (
                "professor_present",
                quote,
                {
                    "professor_words": "accepted: the item is marked as the professor's own words"
                },
            )
        return (
            agent.lab_id,
            None,
            {"professor_words": f"not accepted ({why}); the item is yours"},
        )

    def post_idea_note_tool(self, agent: Agent, a: PostIdeaNote) -> dict[str, Any]:
        """Write the note of the tool ``post_idea_note`` for the caller, or as ``professor_present`` for the postdoc's accepted ``professor_words`` (:meth:`originator`)."""
        who, quote, said = self.originator(agent, a.professor_words)
        return {
            "note": self.post_idea_note(
                who, a.idea, a.prompted_by, a.belongs_to, quote
            ),
            **said,
        }

    def post_idea_note(
        self, originator: str, idea: str, prompted_by: list[str], belongs_to: str, professor_words: str | None = None
    ) -> str:  # fmt: skip
        """Write an ``idea_note`` for ``originator`` (an agent, ``professor`` or ``stand_in``) and return its ``N-`` id.

        The one writer of the record: the agent tool and the console's form both call it. ``prompted_by`` and
        ``belongs_to`` (unless ``outside``) must name records or visible trials that exist. The spec's similarity
        check (``confirm_new``) is Phase 2.

        Raises
        ------
        Refusal
            ``not_found`` for an id that names nothing an author may cite (a hidden run included), ``invalid`` for a
            text over the caps (``records.IdeaNote``), a leading lab voice, more than 8 ``prompted_by`` entries, or an
            originator the record's ``Originator`` type refuses. Library keys in ``prompted_by`` (spec Sec. 3.3) are
            refused until the library tools exist: only lab ids are checked.
        """
        for cited in [*prompted_by, *([] if belongs_to == "outside" else [belongs_to])]:
            if not LAB_ID.fullmatch(cited) or not self.names(cited):  # an id, never a path or a glob pattern: ``names`` globs the notebook with it  # fmt: skip
                raise Refusal("not_found", f"no {cited}")
        record = self.make(IdeaNote, id=next_id(self.sub.notebook, IdeaNote), originator=originator, created_at=utc_now(), idea=idea, prompted_by=prompted_by, belongs_to=belongs_to, professor_words=professor_words)  # fmt: skip
        write_record(self.sub.notebook, record)
        return record.id

    def set_idea_note_status(
        self, agent: Agent, a: SetIdeaNoteStatus
    ) -> dict[str, Any]:
        """Set the status of an idea note (the postdoc's field); every status but ``open`` needs its reason."""
        note, _ = self.sub.find(IdeaNote, a.note)
        if a.status != "open" and not a.reason:
            raise Refusal("invalid", f"the status {a.status} needs its reason")
        self.rewrite(
            self.make(
                IdeaNote,
                **{**note.model_dump(), "status": a.status, "status_reason": a.reason},
            )
        )
        return {"note": note.id, "status": a.status}

    def write_direction(self, originator: str, title: str, goal: str) -> str:
        """Write a new ``direction`` for ``originator`` (``professor`` or ``stand_in``) and return its ``DIR-`` id; the console's form calls it.

        Each change is a new record; the newest is the current direction. It takes effect at once and is not
        approved (the Phase 3 ``direction_change`` approval is not built).
        """
        if originator not in ("professor", "stand_in"):
            raise Refusal(
                "invalid",
                f"a direction is written by the professor or the stand-in, not {originator!r}",
            )
        record = self.make(Direction, id=next_id(self.sub.notebook, Direction), originator=originator, created_at=utc_now(), title=title, goal=goal)  # fmt: skip
        write_record(self.sub.notebook, record)
        return record.id

    def mine[R: Approach | Request | Report](
        self, agent: Agent, kind: type[R], ident_: str
    ) -> R:
        """Return a record the caller wrote; one of a peer's, or none, is the same ``not_found`` (R-VIEW)."""
        record, _ = self.sub.find(kind, ident_)
        owner = record.student if kind is not Report else record.originator
        if agent.role == "student" and owner != agent.lab_id:
            raise Refusal("not_found", f"no {kind.KIND} {ident_}")
        return record

    def open_request(
        self,
        agent: Agent,
        reason: str,
        problem: str,
        fields: dict[str, Any],
        links: list[str],
        text: str,
        body: str = "",
    ) -> Request:
        """Write a ``request`` to the postdoc and its thread, with ``text`` posted as the caller; return the record.

        Also emits the journal event ``request.opened`` addressed to the postdoc, whose summary names only the reason and the
        requester (it is what wakes an idle postdoc, D-078). Every approach note, report and ``request_postdoc`` comes through here.

        Raises
        ------
        Refusal
            ``not_found`` for a link that is not the caller's own request, ``too_long``, ``rate_limited``.
        """
        own = {
            r.id
            for r in list_records(self.sub.notebook, Request)
            if r.student == agent.lab_id
        }
        for link in links:
            if link not in own:
                raise Refusal("not_found", f"no request {link}")
        number = next_id(self.sub.notebook, Request)
        thread = self.messenger.send(
            agent, text, members=["postdoc"], title=f"{reason} {number}"
        )
        record = self.make(
            Request, id=number, originator=agent.lab_id, created_at=utc_now(), reason=reason, problem=problem, fields=fields,
            links=links, student=agent.lab_id, judged=reason in JUDGED, round_cap=0, thread_id=str(thread),
        )  # fmt: skip
        write_record(
            self.sub.notebook,
            record,
            show(body or text, "notebook", heading=f"Request from {agent.lab_id}"),
        )
        self._threads = None if self._threads is None else self._threads | {thread}
        # The postdoc's wake-up: a message in a thread is no journal event, so an idle postdoc would never hear of it (D-078).
        emit(self.sub.events, "request.opened", record.id, f"{reason} request from {agent.lab_id}", data={"agent": "postdoc", "reason": reason})  # fmt: skip
        return record

    def rewrite(
        self, record: Approach | Request | Question | Report | IdeaNote
    ) -> None:
        """Write a record again with its changed fields, keeping its body (the lab's own fields are the lab's to change)."""
        _, body = self.sub.find(type(record), record.id)
        write_record(self.sub.notebook, record, body)

    @staticmethod
    def make[
        R: Approach
        | Request
        | Question
        | Report
        | Alert
        | Problem
        | Checkpoint
        | IdeaNote
        | Direction
        | Audit
        | Review
        | Investigation
    ](cls: type[R], **fields: object) -> R:
        """Build a record, or refuse with ``invalid`` and the first thing wrong (the checks of the record's own model, such as the five lines of a summary)."""
        try:
            return cls(**fields)
        except ValidationError as error:
            first = error.errors()[0]
            raise Refusal(
                "invalid",
                f"{cls.KIND} {'.'.join(str(p) for p in first['loc']) or 'record'}: {first['msg']}",
            ) from None

    def close_request(
        self, student: str, reason: str | None = None, key: str | None = None, value: str | None = None,
        status: str = "closed", summary: str | None = None,
    ) -> list[str]:  # fmt: skip
        """Set the status (and, if given, the ``closing_summary`` of one that has none: the postdoc's own stays) of each unclosed request of ``student``; return their ids.

        With ``reason``, only requests of that reason; with ``key`` and ``value`` too, only the one whose ``fields[key]`` is ``value``
        (the approach note or report it was filed for). Without them, every unclosed request of the student (:meth:`close_replaced`).
        """
        closed = []
        for request in list_records(self.sub.notebook, Request):
            if (
                request.student == student
                and reason in (None, request.reason)
                and (key is None or request.fields.get(key) == value)
                and request.status != "closed"
            ):
                # a held request's summary says what the student waited for, not what was settled (D-109)
                self.rewrite(request.model_copy(update={"status": status, "closing_summary": (request.status != "held" and request.closing_summary) or summary}))  # fmt: skip
                closed.append(request.id)
        return closed

    def close_replaced(self, old: str, new: str) -> str:
        """Close the open requests of a replaced student and tell the postdoc once (Q-FLOW-2 (a), D-073); return the notice, or ``""`` if it was given already.

        Every unclosed request of ``old`` is closed with the closing summary "agent replaced", unless the postdoc already wrote one
        when it answered (:meth:`close_request`). A
        student owns no ``Question`` record (:meth:`ask_professor` is the postdoc's tool), so there are no questions to close;
        what a student asks the postdoc is a request. Its trials are not touched: they run on and stay charged to the approach.
        The postdoc is told by the journal event ``agent.replaced`` addressed to it, which its next tool call delivers
        (:data:`~autoresearch.lab_view.ADDRESSED`), the way the lab tells an agent of a mark or an answer. It is told even when
        nothing was open, because the successor sees no problem until the postdoc gives it a share, and may stop until then
        (D-081). A second call for the same student finds the notice in the journal and says nothing, so a replace that is
        repeated after a crash tells once.
        """
        if any(e["event"] == "agent.replaced" and e["subject"] == old for e in read_jsonl(self.sub.events.path)):  # fmt: skip
            return ""
        ids = self.close_request(old, summary=CLOSED_BY_REPLACE)
        closed = f"; its open requests were closed with the reason \"{CLOSED_BY_REPLACE}\": {', '.join(ids)}" if ids else ""  # fmt: skip
        text = f"{old} was replaced by {new}{closed}. Its trials run on. {new} sees no problem until you give it a share (allocate_budget)."  # fmt: skip
        emit(self.sub.events, "agent.replaced", old, text, data={"agent": "postdoc"})
        return text

    def main_commit(self) -> str:
        """Return the commit of ``main`` in the lab's project repository."""
        return lab_git(
            self.sub.root / "project",
            "rev-parse",
            "--verify",
            self.sub.lab.project.main_branch,
        )

    # ------------------------------------------------------------------------ approaches

    def write_approach_note(self, agent: Agent, a: WriteApproachNote) -> dict[str, Any]:
        """Write an approach note and ask the postdoc to agree to it (an ``approach_note`` request, not judged); the ``claim`` is one line of at most 200 characters.

        The note replaces every approach of the caller's on the same problem that is still ``proposed``: each becomes
        ``abandoned`` and its request is closed, so its objection window never ends as a ``method_disagreement`` the
        student did not choose (live runs of 21 Dec 2026, D-111). Their objections carry over to the new note, and its
        request names them: an objection stands until the postdoc agrees, and is not erased by a reworded note.
        """
        sub = self.sub
        # the marker of write_handoff: the successor proposes the next approach (D-084)
        if (sub.state_dir / "agents" / agent.lab_id / "handoff").exists():
            raise Refusal("invalid", "you wrote your handoff note: the lab replaces you with a fresh student, who proposes the next approach; stop now")  # fmt: skip
        problem, _ = sub.find(Problem, a.problem)
        template = sub.lab.templates.get(a.template)
        if template is None or a.trial_steps > template.max_steps:
            raise Refusal("invalid", f"template {a.template!r} is not one of the lab's, or {a.trial_steps} steps are more than its maximum")  # fmt: skip
        if len(a.claim) > 200 or a.claim.splitlines() != [a.claim]:
            raise Refusal("invalid", "the claim is one line of at most 200 characters (the console shows it as the approach's one-line summary)")  # fmt: skip
        if sub.lab.lab.phase >= 2 and a.intent is None:
            raise Refusal(
                "invalid", "from phase 2 an approach names the intent it follows"
            )
        number = next_id(sub.notebook, Approach)
        fields = {
            n: getattr(a, n) for n in WriteApproachNote.model_fields if n != "body"
        }
        replaced = [old for old in list_records(sub.notebook, Approach) if old.student == agent.lab_id and old.problem == problem.id and old.status == "proposed"]  # fmt: skip
        ids = [old.id for old in replaced]
        record = self.make(
            Approach, id=number, originator=agent.lab_id, created_at=utc_now(), student=agent.lab_id,
            branch=f"idea/{int(number.split('-')[1])}", objections=[o for old in replaced for o in old.objections], **fields,
        )  # fmt: skip
        objected = [old.id for old in replaced if old.objections]
        request = self.open_request(
            agent,
            "approach_note",
            problem.id,
            {"approach": number},
            [],
            f"New approach on {problem.id}"
            + (f" (replaces {', '.join(ids)}" + (f"; you objected to {', '.join(objected)}" if objected else "") + ")" if ids else "")
            + f": {a.claim}",
        )  # fmt: skip
        write_record(sub.notebook, record, show(a.body, "notebook", heading="Plan"))
        emit(
            sub.events,
            "approach.proposed",
            number,
            f"{agent.lab_id} proposed {number}"
            + (f", replacing {', '.join(ids)}" if ids else ""),
            data={"agent": agent.lab_id},
        )  # before the replaced notes are closed: the new note's objection window starts from this event
        for old in replaced:
            self.rewrite(old.model_copy(update={"status": "abandoned"}))
            self.close_request(
                agent.lab_id,
                "approach_note",
                "approach",
                old.id,
                summary=f"Replaced by {number}.",
            )
        return {
            "approach": number,
            "request": request.id,
            "status": record.status,
            "replaces": ids,
        }

    def write_handoff(self, agent: Agent, a: WriteHandoff) -> dict[str, Any]:
        """Rewrite the problem's one running handoff note at the end of the caller's approach (G30, spec Sec. 3.3 ``handoff``; R5-31, D-050).

        The note is refused unless the approach is the caller's and has ended: a report of it was marked
        ``rejected_by_professor``, or ``approved_by_professor`` with stage ``close`` (the same end as the
        Stop gate's). All fields together are at most ``communication.handoff_max_chars``. Writing the note is what lets
        the lab replace the student (:meth:`~autoresearch.lab_view.LabView.finished_students`); the student is told so in its role file.
        """
        sub = self.sub
        approach = self.mine(agent, Approach, a.approach)
        decisions = read_decisions(sub.decisions.path)
        ended = any(r.approach == approach.id and (m := current_mark(decisions, r.id)) is not None and approach_ended(r, m) for r in list_records(sub.notebook, Report) if r.originator == agent.lab_id)  # fmt: skip
        if not ended:
            raise Refusal("invalid", f"{approach.id} has not ended: write the handoff after a report of it was rejected by the professor, or a closing report was approved")  # fmt: skip
        fields = {
            n: getattr(a, n) for n in WriteHandoff.model_fields if n != "approach"
        }
        limit = sub.lab.communication.handoff_max_chars
        if (
            size := sum(len(item) for items in fields.values() for item in items)
        ) > limit:  # characters of the note, not of its encoding
            raise Refusal("too_long", f"the note is {size} characters; the most is {limit}: keep what the next student needs and drop the rest")  # fmt: skip
        record = self.make(Handoff, id=f"HO-{approach.problem}", originator=agent.lab_id, created_at=utc_now(), student=agent.lab_id, approach=approach.id, problem=approach.problem, **fields)  # fmt: skip
        write_record(sub.notebook, record)
        # Kept in the lab's state, not read back from the note: a peer on the same problem rewrites the note's ``student``.
        marker = sub.state_dir / "agents" / agent.lab_id / "handoff"
        marker.parent.mkdir(parents=True, exist_ok=True)
        write_durable(marker, record_path(record))
        return {"handoff": record.id, "path": record_path(record)}

    def agree_approach(self, agent: Agent, a: AgreeApproach) -> dict[str, Any]:
        """Agree to an approach or object to it (the reason is required); the window of ``objection_turns`` turns is closed by :meth:`step`."""
        approach, _ = self.sub.find(Approach, a.approach)
        if a.decision == "object" and not a.reason:
            raise Refusal("invalid", "an objection needs its reason")
        if approach.status not in ("proposed", "student_choice_stands") or (
            a.decision == "object" and approach.status != "proposed"
        ):
            raise Refusal("invalid", f"{approach.id} is {approach.status}")
        if a.decision == "agreed":
            self.rewrite(approach.model_copy(update={"status": "agreed"}))
            self.close_request(
                approach.student, "approach_note", "approach", approach.id
            )
        else:
            self.rewrite(
                approach.model_copy(
                    update={
                        "objections": [
                            *approach.objections,
                            Objection(at=utc_now(), reason=a.reason or ""),
                        ]
                    }
                )
            )
            self.close_request(
                approach.student, "approach_note", "approach", approach.id, "answered"
            )
        # The student's wake-up, and the postdoc's progress (``control.progress_times``), as for a reply (D-078).
        emit(self.sub.events, "request.replied", approach.id, f"the postdoc {'agreed to' if a.decision == 'agreed' else 'objected to'} {approach.id}", data={"agent": approach.student, "by": agent.lab_id})  # fmt: skip
        return {
            "approach": approach.id,
            "status": "agreed" if a.decision == "agreed" else "proposed",
        }

    def amend_approach(self, agent: Agent, a: AmendApproach) -> dict[str, Any]:
        """Append an amendment to an own approach; one that touches the success test, the evaluation or the pool is refused: it needs the postdoc."""
        approach = self.mine(agent, Approach, a.approach)
        if a.touches:
            raise Refusal("invalid", f"a change of {', '.join(a.touches)} needs the postdoc: call request_postdoc with reason problem_change")  # fmt: skip
        if approach.status == "abandoned":
            raise Refusal("invalid", f"{approach.id} is abandoned")
        self.messenger.check(agent, {"text": a.text})
        self.rewrite(
            approach.model_copy(
                update={
                    "amendments": [
                        *approach.amendments,
                        Amendment(at=utc_now(), text=a.text, reason=a.reason),
                    ]
                }
            )
        )
        return {"approach": approach.id, "amendments": len(approach.amendments) + 1}

    def expire_windows(self) -> None:
        """End the objection window of every approach that is still ``proposed`` after ``objection_turns`` postdoc turns: ``student_choice_stands``, and with objections a ``method_disagreement`` decision and event (spec Sec. 5.2)."""
        proposed = [
            a
            for a in list_records(self.sub.notebook, Approach)
            if a.status == "proposed"
        ]
        if not proposed:
            return
        since = {
            e["subject"]: e["seq"]
            for e in read_jsonl(self.sub.events.path)
            if e["event"] == "approach.proposed"
        }
        for approach in proposed:
            if (
                approach.id in since
                and self.view.postdoc_turns(since[approach.id])
                >= self.sub.lab.communication.objection_turns
            ):
                self.rewrite(
                    approach.model_copy(update={"status": "student_choice_stands"})
                )
                self.close_request(
                    approach.student, "approach_note", "approach", approach.id
                )
                if approach.objections:
                    append_decision(self.sub.decisions, kind="method_disagreement", by="lab_manager", target=approach.id, value={"objections": len(approach.objections)})  # fmt: skip
                    emit(self.sub.events, "method.disagreement", approach.id, f"{approach.student} proceeds with {approach.id} against the postdoc's objection")  # fmt: skip

    # --------------------------------------------------------------------------- requests

    def request_postdoc(self, agent: Agent, a: RequestPostdoc) -> dict[str, Any]:
        """Ask the postdoc for one of the reasons a student may give; the fields each needs are checked (Plan L410-420)."""
        if a.reason not in REQUEST_FIELDS:
            raise Refusal("invalid", f"the reason {a.reason!r} is not one a student gives here (write_approach_note and submit_report ask for the approach and the verdict)")  # fmt: skip
        wanted = REQUEST_FIELDS[a.reason]
        if set(a.fields) != set(wanted):
            raise Refusal(
                "invalid",
                f"reason {a.reason} needs the fields {', '.join(wanted)} and no others",
            )
        sub = self.sub
        sub.find(Problem, a.problem)
        values = [a.fields[k] for k in wanted]
        if a.reason == "blocked":
            attempts, searched = values
            searched = [searched] if isinstance(searched, str) else searched
            if not (isinstance(attempts, list) and len(attempts) >= 2 and isinstance(searched, list) and searched and all(isinstance(x, str) and x.strip() for x in attempts + searched)):  # fmt: skip
                raise Refusal("invalid", "blocked needs attempts: a list of at least two sentences, each a thing you tried; and searched: where you looked, one sentence or a list of them")  # fmt: skip
        elif a.reason in ("early_kill", "early_success"):
            mine = {
                t
                for t, r in sub.runs.items()
                if r.student == agent.lab_id and r.kind == "agent"
            }
            if not (
                isinstance(values[0], list)
                and values[0]
                and all(t in mine for t in values[0])
            ):
                raise Refusal("invalid", "trials is a list of your own trial ids")
        elif not all(isinstance(v, str) and v.strip() for v in values):
            raise Refusal(
                "invalid",
                f"every field of {a.reason} ({', '.join(wanted)}) is a non-empty sentence",
            )
        record = self.open_request(
            agent, a.reason, a.problem, a.fields, a.links, a.text
        )
        return {"request": record.id, "status": record.status, "allowance_left": None}

    def reply_request(self, agent: Agent, a: ReplyRequest) -> dict[str, Any]:
        """Post in a request's thread: a student in its own while it is not closed, the postdoc in any, closed ones too; the postdoc may mark it, close it, hold or release it and give its ``summary``.

        The postdoc's ``summary`` is required to close a request, to reopen a closed one (it replaces the closing summary the student and the console read) and to answer a ``blocked`` or ``more_budget`` one; a request closed because its student was replaced is not reopened; it is
        stored as ``Request.closing_summary`` (console plan R9). Results in it are placeholders only (:meth:`typed_digits`).
        """
        request = self.mine(agent, Request, a.request)
        # The postdoc may post in a closed request too, which reopens it as ``answered``: it is the one way the postdoc reaches a
        # student that the lab wakes for and the student reads. On the live run of 19 Dec 2026 the postdoc closed a request, then
        # learnt something that changed its answer and sent it as a the_lab message, which the idle student never saw (D-093).
        if request.status == "closed" and agent.role != "postdoc":
            raise Refusal("invalid", f"{request.id} is closed")
        # A request closed because its student was replaced stays closed: a reply there wakes nobody (``close_replaced`` closes it once).
        if (
            request.status == "closed"
            and self.sub.agent_state(request.student) == "replaced"
        ):
            raise Refusal("invalid", f"{request.id} is closed and its student {request.student} was replaced; its successor opens its own requests, answer it there")  # fmt: skip
        if agent.role != "postdoc" and (
            a.mark or a.close or a.hold is not None or a.extend_reason or a.summary
        ):
            raise Refusal(
                "role",
                "only the postdoc marks, extends, closes, holds or summarizes a request",
            )
        if a.hold and a.close:
            raise Refusal("invalid", "a request is either held or closed: a held one waits on you, a closed one is settled")  # fmt: skip
        if a.extend_reason:
            raise Refusal(
                "not_offered",
                "extending the rounds of a request is a phase 3 tool; phase 1 has no round cap",
            )
        if a.mark and not request.judged:
            raise Refusal(
                "invalid", f"{request.id} is not a judged request, so it takes no mark"
            )
        if (
            agent.role == "postdoc"
            and a.summary is None
            and (
                a.close
                or a.hold
                or request.status == "closed"
                or request.reason in ("blocked", "more_budget")
            )
        ):
            raise Refusal("invalid", "closing a request, holding it, reopening a closed one, or answering a blocked or more_budget one, needs a summary: one paragraph on what was settled, or for a hold on what the student waits for")  # fmt: skip
        if a.summary and (digits := self.typed_digits(a.summary)):
            raise Refusal("invalid", f"write results in the summary as placeholders such as {{{{T-000123:rel_l2}}}}; {digits[0]!r} is a digit outside one")  # fmt: skip
        # A student's reply in a held request leaves it held: only the postdoc releases it (D-109).
        if a.close:
            status = "closed"
        elif a.hold or (a.hold is None and request.status == "held"):
            status = "held"  # only the postdoc's ``hold`` false releases it: a reply that only answers the student keeps it (D-109)
        else:
            status = "answered" if agent.role == "postdoc" else "open"
        update = {"status": status, "mark": a.mark or request.mark, "closing_summary": request.closing_summary if a.summary is None else a.summary}  # fmt: skip
        updated = self.make(
            Request, **{**request.model_dump(), **update}
        )  # before the post: a refused summary posts nothing
        self.messenger.send(agent, a.text, thread=int(request.thread_id or 0))
        self.rewrite(updated)
        # The wake-up of the other side (D-078): the postdoc's reply, of the student that asked; a student's reply, of the postdoc.
        to = request.student if agent.role == "postdoc" else "postdoc"
        # The reply's text rides in the event, so the news line carries it (``LabView.items``): on the live run of 20 Dec 2026 a
        # student never opened the thread and waited 20 minutes at its terminal for a go-ahead the postdoc had given (D-105).
        # Masked as ``mark_reasons`` is: typed text that looks like a hidden id would make the whole event hidden, and drop the news.
        emit(self.sub.events, "request.replied", request.id, f"{agent.lab_id} replied in {request.id}, now {status}", data={"agent": to, "by": agent.lab_id, "text": _HIDDEN_ID.sub("<hidden>", a.text)})  # fmt: skip
        return {"request": request.id, "status": status, "rounds_left": None}

    # ----------------------------------------------------------------------------- reports

    def resolve(
        self, text: str, approach: Approach, cited: Collection[str] | None = None
    ) -> None:
        """Refuse (``unresolved_placeholder``) any placeholder of ``text`` that is not a scored visible trial or a released candidate of ``approach``.

        ``cited`` are the ids the text may name (a report's ``trial_ids`` and ``candidates``); ``None`` allows every
        ``agent`` trial and candidate of the approach (a checkpoint). A trial of a peer, a hidden run and an unscored
        trial get the same sentence.
        """
        released = {
            d.target
            for d in read_decisions(self.sub.decisions.path)
            if d.kind == "acceptance"
        }
        theirs = {
            c.id
            for c in self.trials.candidates(approach.problem)
            if c.approach == approach.id
        }
        allowed = (
            {*self.sub.approach_trials(approach.id, frozenset({"agent"})), *theirs}
            if cited is None
            else set(cited)
        )
        for what, metric in PLACEHOLDER.findall(text):
            ok = self.names(what, metric) and what in allowed and (what.startswith("T-") or (what in theirs and what in released))  # fmt: skip
            if not ok:
                raise Refusal(
                    "unresolved_placeholder", UNRESOLVED.format(id=what, metric=metric)
                )

    def submit_report(self, agent: Agent, a: SubmitReport) -> dict[str, Any]:
        """Write a report and ask the postdoc for its verdict (a ``report_verdict`` request, not judged).

        Checks, in order: the approach is the caller's and agreed; the trials are its own approach's; a closing report
        waits until no trial of the approach is in flight (:data:`~autoresearch.submission.IN_FLIGHT`); the
        candidates are the approach's; every placeholder resolves; no table cell is a typed number (:meth:`typed_digits`);
        ``revises`` names a report of the caller's on this approach that was returned or sent back.
        """
        sub = self.sub
        approach = self.mine(agent, Approach, a.approach)
        if approach.status not in ("agreed", "student_choice_stands"):
            raise Refusal(
                "approach_not_agreed",
                f"{approach.id} is {approach.status}; the postdoc has to agree to it first",
            )
        sub.require_summary(agent, approach.id)
        if a.problem != approach.problem:
            raise Refusal(
                "invalid",
                f"{approach.id} belongs to {approach.problem}, not {a.problem}",
            )
        ours = sub.approach_trials(approach.id, frozenset({"agent"}))
        if missing := [t for t in a.trial_ids if t not in ours]:
            raise Refusal("invalid", f"{missing[0]} is not a trial of {approach.id}")
        # A closing report ends the approach and the student is replaced after it (D-050): every trial must be done first (Q-FLOW-2, D-073).
        if a.stage == "close" and (
            unsettled := [t for t in ours if sub.state(t) in IN_FLIGHT]
        ):
            raise Refusal("invalid", f"{unsettled[0]} of {approach.id} is still {sub.state(unsettled[0])} ({len(unsettled)} trials are not done): wait for it to end or cancel it, then send the closing report")  # fmt: skip
        theirs = {
            c.id
            for c in self.trials.candidates(approach.problem)
            if c.approach == approach.id
        }
        if missing := [c for c in a.candidates if c not in theirs]:
            raise Refusal(
                "invalid", f"{missing[0]} is not a candidate of {approach.id}"
            )
        self.resolve(
            json.dumps(a.tables) + a.claim + a.summary + a.body,
            approach,
            [*a.trial_ids, *a.candidates],
        )
        if any(
            isinstance(x, (int, float)) or (isinstance(x, str) and self.typed_digits(x))
            for x in leaves(a.tables)
        ):
            raise Refusal(
                "invalid",
                "a table cell is a placeholder such as {{T-000123:rel_l2}} or the id of an existing record, with no other digit",
            )
        decisions = read_decisions(sub.decisions.path)
        returned = ("returned_by_postdoc", "sent_back_by_professor")
        own = [
            r
            for r in list_records(sub.notebook, Report)
            if r.originator == agent.lab_id and r.approach == approach.id
        ]
        if a.revises:
            mark = current_mark(decisions, a.revises)
            if (
                not any(r.id == a.revises for r in own)
                or mark is None
                or mark.value not in returned
            ):
                raise Refusal(
                    "invalid",
                    f"revises must name a report of {approach.id} that was returned or sent back",
                )
            # A revision keeps the stage of the report it revises: a changed stage would stand beside the report that holds it (D-097).
            if (revised := next(r for r in own if r.id == a.revises)).stage != a.stage:
                raise Refusal("invalid", f"a revision keeps the stage of {revised.id}: {revised.stage}")  # fmt: skip
        # The refusal names the report and the rule: on the live run of 19 Dec 2026 a student whose full report was approved
        # (verdict refine) sent a second full report after its refined candidate was accepted, and could not tell why it was refused (D-097).
        if held := [
            r.id
            for r in own
            if (r.revises == a.revises if a.revises else r.stage == a.stage)
            and (
                (m := current_mark(decisions, r.id)) is None or m.value not in returned
            )
        ]:
            # What the held report's mark says is what the student can do next; ``None`` and ``accepted_by_postdoc`` still wait for a ruling.
            mark = current_mark(decisions, held[0])
            outcome = {
                "approved_by_professor": "was approved; an approach has one report per stage (screen, full, ablation, close), so send a later stage",
                "rejected_by_professor": f"was rejected, so {approach.id} has ended",
            }.get(mark.value if mark else None, "is waiting for its verdict; wait for it before you send another report of that stage")  # fmt: skip
            raise Refusal(
                "duplicate_open",
                f"{held[0]}, a {a.stage} report of {approach.id}, {outcome}"
                if not a.revises
                else f"{a.revises} already has a revision that is waiting or was accepted ({held[0]})",
            )
        number = next_id(sub.notebook, Report)
        fields = {n: getattr(a, n) for n in SubmitReport.model_fields if n != "body"}
        record = self.make(
            Report, id=number, originator=agent.lab_id, created_at=utc_now(), **fields
        )
        request = self.open_request(agent, "report_verdict", approach.problem, {"report": number}, [], f"Report ({a.stage}) on {approach.id}: {a.summary}")  # fmt: skip
        write_record(sub.notebook, record, show(a.body, "notebook", heading="Report"))
        return {"report": number, "request": request.id}

    def record_verdict(self, agent: Agent, a: RecordVerdict) -> dict[str, Any]:
        """Mark a report ``accepted_by_postdoc`` with a verdict, or ``returned_by_postdoc`` with a reason (spec Sec. 3.2); the student is told, and an accepted report goes to the professor."""
        sub = self.sub
        report, body = sub.find(Report, a.report)
        if a.accept and a.verdict is None:
            raise Refusal(
                "invalid",
                "accepting a report needs a verdict (good, bad, engineer or refine)",
            )
        if not a.accept and not a.reason:
            raise Refusal("invalid", "returning a report needs the reason")
        if current := current_mark(read_decisions(sub.decisions.path), report.id):
            raise Refusal(
                "invalid", f"{report.id} already has the mark {current.value}"
            )
        extra = {"verdict": a.verdict} if a.accept else {"reason": a.reason}
        mark = "accepted_by_postdoc" if a.accept else "returned_by_postdoc"
        append_decision(sub.decisions, kind="mark", by="postdoc", target=report.id, value=mark, record_sha256=record_sha256(report, body), **extra)  # fmt: skip
        if a.accept:
            emit(sub.events, "report.accepted_by_postdoc", report.id, f"{report.id} was accepted by the postdoc ({a.verdict})", data={"stage": report.stage, "problem": report.problem})  # fmt: skip
        emit(
            sub.events,
            "report.marked",
            report.id,
            f"{report.id} was marked {mark}",
            data={"agent": report.originator},
        )
        self.close_request(report.originator, "report_verdict", "report", report.id)
        return {"report": report.id, "mark": mark}

    # ---------------------------------------------------------------------------- questions

    def ask_professor(self, agent: Agent, a: AskProfessor) -> dict[str, Any]:
        """Ask the professor a question in a new thread, or follow one up; at most ``max_open_requests`` of the postdoc's questions and approval requests are open (``too_many_open``)."""
        sub = self.sub
        if a.question:
            question, _ = sub.find(Question, a.question)
            thread = self.messenger.send(
                agent, a.text, thread=int(question.thread_id or 0)
            )
            self.rewrite(
                question.model_copy(update={"status": "closed" if a.close else "open"})
            )
            return {"question": question.id, "thread_id": thread}
        if a.close:
            raise Refusal("invalid", "close names the question to close")
        open_now = sum(q.status == "open" for q in list_records(sub.notebook, Question)) + sum(r.requested_by == agent.lab_id and d is None for r, d in sub.approvals())  # fmt: skip
        if open_now >= sub.lab.communication.max_open_requests:
            raise Refusal(
                "too_many_open",
                f"{open_now} of your questions and approval requests are still open",
            )
        number = next_id(sub.notebook, Question)
        # The lab manager is a member: the console posts the professor's answer in this thread as it.
        thread = self.messenger.send(agent, a.text, members=["lab_manager"], title=f"question {number}")  # fmt: skip
        write_record(sub.notebook, self.make(Question, id=number, originator=agent.lab_id, created_at=utc_now(), text=a.text, links=a.links, thread_id=str(thread)), show(a.text, "notebook", heading="Question"))  # fmt: skip
        self._threads = None if self._threads is None else self._threads | {thread}
        emit(
            sub.events,
            "question.for_professor",
            number,
            f"the postdoc asks the professor {number}",
        )
        return {"question": number, "thread_id": thread}

    # ------------------------------------------------------------------------------ alerts

    def raise_alert(self, agent: Agent, a: RaiseAlert) -> dict[str, Any]:
        """Raise an alert; each glob must match a file of ``main`` and each data path must be one a template reads (spec Sec. 3.2). ``professor_words`` as in :meth:`originator`."""
        sub = self.sub
        who, quote, said = self.originator(agent, a.professor_words)
        main = self.main_commit()
        files = [
            p
            for p, (mode, _) in tree_entries(sub.root / "project", main).items()
            if mode != "040000"
        ]
        for glob in a.scope.paths:
            if not any(fnmatch.fnmatchcase(p, glob) for p in files):
                raise Refusal(
                    "invalid",
                    f"the pattern {glob!r} matches no file of {sub.lab.project.main_branch}",
                )
        known = {str(d) for t in sub.lab.templates.values() for d in t.data}
        if unknown := [d for d in a.scope.data if d not in known]:
            raise Refusal("invalid", f"{unknown[0]!r} is not data of any template")
        if not a.scope.paths and not a.scope.data:
            raise Refusal("invalid", "an alert holds something: give paths or data")
        number = next_id(sub.notebook, Alert)
        write_record(sub.notebook, self.make(Alert, id=number, originator=who, created_at=utc_now(), scope=a.scope, reason=a.reason, main_commit=main, professor_words=quote), show(a.reason, "notebook", heading="Reason"))  # fmt: skip
        emit(sub.events, "alert.raised", number, f"alert {number} raised: {a.reason}")
        return {"alert": number, **said}

    def clear_alert(self, agent: Agent, a: ClearAlert) -> dict[str, Any]:
        """Clear an open alert (an ``alert_cleared`` decision written by the caller, as :meth:`raise_alert`'s originator is: the postdoc, or the console's ``professor`` or ``stand_in``)."""
        sub = self.sub
        alert, _ = sub.find(Alert, a.alert)
        if any(
            d.kind == "alert_cleared" and d.target == alert.id
            for d in read_decisions(sub.decisions.path)
        ):
            raise Refusal("invalid", f"{alert.id} is already cleared")
        append_decision(
            sub.decisions,
            kind="alert_cleared",
            by=agent.lab_id,
            target=alert.id,
            reason=a.reason,
        )
        emit(
            sub.events,
            "alert.cleared",
            alert.id,
            f"alert {alert.id} cleared: {a.reason}",
        )
        return {"alert": alert.id}

    # ------------------------------------------------------------------------------ budgets

    def check_shares(
        self, problem: Problem, student: str, change: dict[str, Any]
    ) -> None:
        """Refuse a share beyond the pool (``budget_problem``) or raising a replaced student's share (``invalid``).

        Run when an allocation is filed and again when an approved one is applied.
        """
        pool, shares = self.sub.pool(problem), self.sub.allocations(problem.id)
        others = {s: v for s, v in shares.items() if s != student}
        try:  # every student of the lab has a resume record from the lab's start (``lab_manager.start``)
            state = self.sub.agent_state(student)
        except RuntimeError:  # sessions.ResumeRecordError
            raise Refusal(
                "invalid", f"{student} is not a student of this lab"
            ) from None
        # A replaced student keeps its share only for the trials that run on (``replace``): it may be lowered, never raised. On the live
        # run of 19 Dec 2026 the postdoc gave a share to a student replaced twelve minutes before, which nobody could use (D-099).
        old = shares.get(student, {"node_hours_milli": 0, "trials": 0})
        if state == "replaced" and (change["node_hours_milli"] > old["node_hours_milli"] or change["trials"] > old["trials"]):  # fmt: skip
            raise Refusal("invalid", f"{student} was replaced; its share may only be lowered, so give the share to its successor")  # fmt: skip
        if change["node_hours_milli"] + sum(v["node_hours_milli"] for v in others.values()) > pool.node_hours or change["trials"] + sum(v["trials"] for v in others.values()) > pool.trials:  # fmt: skip
            raise Refusal("budget_problem", f"the shares of {problem.id} would be more than its pool of {pool.node_hours / 1000:g} node-hours and {pool.trials} trials")  # fmt: skip

    def allocate_budget(self, agent: Agent, a: AllocateBudget) -> dict[str, Any]:
        """Give a student a share of a problem's pool: a decision if the shares still fit the pool and are within ``per_student``, else an approval request (``AR`` id)."""
        sub = self.sub
        problem, body = sub.find(Problem, a.problem)
        try:
            node_milli = milli(a.node_hours)
        except ValueError as error:
            raise Refusal("invalid", str(error)) from None
        change = {
            "problem": problem.id,
            "node_hours_milli": node_milli,
            "trials": a.trials,
        }
        self.check_shares(problem, a.student, change)
        if node_milli <= sub.lab.budget.approval.per_student:
            append_decision(
                sub.decisions,
                kind="budget_allocation",
                by="postdoc",
                target=a.student,
                value=change,
            )
            if has_work(change):
                emit(sub.events, "budget.allocated", problem.id, f"the postdoc set {a.student}'s share of {problem.id} to {a.node_hours} node-hours and {a.trials} trials", data={"agent": a.student})  # fmt: skip
            return {"allocation": {**change, "node_hours": a.node_hours}}
        return self.ask_approval(
            agent,
            Subject(
                type="large_compute",
                target=a.student,
                base=record_sha256(problem, body),
                change=change,
            ),
        )

    def extend_pool(self, agent: Agent, a: ExtendPool) -> dict[str, Any]:
        """Set a problem's pool to larger values: a decision within ``budget.problem.ceiling``, else a ``beyond_ceiling`` approval request.

        ``review_node_hours`` (phase 2) adds to the problem's ``budget.review``, which pays for checkers' trials; it always files the
        request (spec Sec. 5.5.1, item 3), and a checker held for review budget resumes once it is approved (``Checkers.step``).
        """
        sub = self.sub
        problem, body = sub.find(Problem, a.problem)
        if a.review_node_hours is not None and sub.lab.lab.phase < 2:
            raise Refusal("not_offered", "review_node_hours is offered from phase 2")
        try:
            change = {
                "node_hours_milli": milli(a.node_hours),
                "trials": a.trials,
                "days": a.days,
                **(
                    {}
                    if a.review_node_hours is None
                    else {"review_node_hours_milli": milli(a.review_node_hours)}
                ),
            }
        except ValueError as error:
            raise Refusal("invalid", str(error)) from None
        now, ceiling = sub.pool(problem), sub.lab.budget.problem.ceiling
        if (
            change["node_hours_milli"] < now.node_hours
            or a.trials < now.trials
            or a.days < now.days
        ):
            raise Refusal("invalid", f"an extension does not lower the pool ({now.node_hours / 1000:g} node-hours, {now.trials} trials, {now.days} days)")  # fmt: skip
        if (
            change["node_hours_milli"] <= ceiling.node_hours
            and a.trials <= ceiling.trials
            and a.days <= ceiling.days
            and a.review_node_hours is None
        ):
            append_decision(
                sub.decisions,
                kind="pool_extension",
                by="postdoc",
                target=problem.id,
                value=change,
                reason=a.reason,
            )
            return {"pool": change}
        return self.ask_approval(
            agent,
            Subject(
                type="beyond_ceiling",
                target=problem.id,
                base=record_sha256(problem, body),
                change=change,
            ),
            a.reason,
        )

    def ask_approval(
        self, agent: Agent, subject: Subject, note: str = ""
    ) -> dict[str, Any]:
        """File an approval request for the postdoc: one open per (requester, type, target, problem of an allocation) (``duplicate_open``), at most ``max_open_requests`` open (``too_many_open``)."""
        sub = self.sub
        mine = [
            r
            for r, d in sub.approvals()
            if r.requested_by == agent.lab_id and d is None
        ]
        if any(
            (r.subject.type, r.subject.target, r.subject.change.get("problem"))
            == (subject.type, subject.target, subject.change.get("problem"))
            for r in mine
        ):
            raise Refusal(
                "duplicate_open",
                f"you already have an open {subject.type} request for {subject.target}",
            )
        if (
            len(mine)
            + sum(q.status == "open" for q in list_records(sub.notebook, Question))
            >= sub.lab.communication.max_open_requests
        ):
            raise Refusal(
                "too_many_open",
                "too many of your questions and approval requests are open; wait for an answer",
            )
        return {"approval": sub.file_approval(agent.lab_id, subject, note)}

    def write_problem_statement(
        self, agent: Agent, a: WriteProblemStatement
    ) -> dict[str, Any]:
        """Write a new problem statement; a pool above ``budget.problem.ceiling`` is ``invalid`` (``extend_pool`` goes beyond it, with approval). ``professor_words`` as in :meth:`originator`."""
        sub = self.sub
        who, quote, said = self.originator(agent, a.professor_words)
        ceiling = sub.lab.budget.problem.ceiling
        if a.direction is not None:
            raise Refusal(
                "invalid", "directions are a phase 3 record; leave direction empty"
            )
        if a.site != sub.site.site:
            raise Refusal(
                "invalid", f"this lab runs at {sub.site.site}, not {a.site!r}"
            )
        if a.pool and (
            a.pool.node_hours_milli > ceiling.node_hours
            or a.pool.trials > ceiling.trials
            or a.pool.days > ceiling.days
        ):
            raise Refusal(
                "invalid", "the pool is above the ceiling; use extend_pool for more"
            )
        number = next_id(sub.notebook, Problem)
        fields = {
            n: getattr(a, n)
            for n in WriteProblemStatement.model_fields
            if n not in ("body", "professor_words")
        }
        write_record(sub.notebook, self.make(Problem, id=number, originator=who, created_at=utc_now(), baseline_commit=self.main_commit(), professor_words=quote, **fields), show(a.body, "notebook", heading="Statement"))  # fmt: skip
        emit(
            sub.events,
            "problem.opened",
            number,
            f"the postdoc opened {number}",
        )  # journal only: a student sees a problem once it has a share of it, and ``budget.allocated`` wakes it
        return {"problem": number, **said}

    def write_digest_commentary(
        self, agent: Agent, a: WriteDigestCommentary
    ) -> dict[str, Any]:
        """Add the postdoc's commentary to a digest; results are placeholders only (a typed number is ``invalid``)."""
        digest, _ = self.sub.find(Digest, a.digest)
        if digits := self.typed_digits(a.text):
            raise Refusal(
                "invalid",
                f"write results as placeholders such as {{{{T-000123:rel_l2}}}}; the text may hold no digit outside a placeholder or an id, and {digits[0]!r} is one",
            )
        path = self.sub.notebook / "digests" / f"{digest.id}.commentary.md"
        write_durable(
            path, show(a.text, "notebook", heading="Commentary from the postdoc")
        )
        notebook_commit(self.sub.notebook, [path], f"commentary on {digest.id}")
        return {"digest": digest.id}

    # ---------------------------------------------------------------------------------- step

    def apply_approved(self) -> None:
        """Apply each approved allocation and pool extension once (a decision with ``approval: AR-id``).

        An extension writes the larger of the requested and the current pool values, so an approval that arrives after another extension
        cannot lower the pool.

        The request is applied only if the professor's decision names the request as it is, the problem is as
        it was, and an allocation still fits the pool (:meth:`check_shares`: another share may have been made
        since it was filed). Otherwise the lab writes a ``stale`` approval entry with the reason, so the
        request shows as closed and stale and the postdoc can file it again.
        """
        sub = self.sub
        decisions = read_decisions(sub.decisions.path)
        done = {d.value["approval"] for d in decisions if d.kind in ("budget_allocation", "pool_extension") and isinstance(d.value, dict) and "approval" in d.value}  # fmt: skip
        for request, decision in sub.approvals():
            subject = request.subject
            if decision is None or decision.value != "approve" or request.id in done or subject.type not in ("beyond_ceiling", "large_compute") or subject.target.startswith("A-"):  # fmt: skip
                continue
            kind, problem_id = ("pool_extension", subject.target) if subject.type == "beyond_ceiling" else ("budget_allocation", subject.change["problem"])  # fmt: skip
            problem, body = sub.find(Problem, problem_id)
            reason = None
            if decision.request_sha256 != request.sha256:
                reason = "the request changed after the professor decided"
            elif record_sha256(problem, body) != subject.base:
                reason = "the problem changed before the approval was applied"
            elif kind == "budget_allocation":
                try:
                    self.check_shares(problem, subject.target, subject.change)
                except Refusal as refusal:
                    reason = refusal.reason
            if reason:
                append_decision(sub.decisions, kind="approval", by="lab_manager", target=request.id, value="stale", reason=reason, request_sha256=request.sha256)  # fmt: skip
                continue
            change = subject.change
            if (
                kind == "pool_extension"
            ):  # the pool only grows: a later extension may have raised it past what this one asked
                now = sub.pool(problem)
                change = {**change, "node_hours_milli": max(change["node_hours_milli"], now.node_hours), "trials": max(change["trials"], now.trials), "days": max(change["days"], now.days)}  # fmt: skip
            append_decision(sub.decisions, kind=kind, by="lab_manager", target=subject.target, value={**change, "approval": request.id})  # fmt: skip
            if kind == "budget_allocation" and has_work(subject.change):
                emit(sub.events, "budget.allocated", problem.id, f"the approved share of {problem.id} for {subject.target} is applied", data={"agent": subject.target})  # fmt: skip

    def step(self) -> None:
        """One pass of what moves by itself: objection windows, then approved budgets (call under the lab's lock)."""
        self.expire_windows()
        self.apply_approved()
