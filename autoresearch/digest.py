"""The daily digest, Phase 1 minimum (interface spec Section 8, "Digest").

:func:`build_digest` is a pure function from lab state to a ``Digest`` record and its body
text; it reads no file and has no clock. :func:`run_digests` is ``serve``'s timer: at
``digest.time`` it calls :func:`write_digest`, which loads the state from the lab's records,
builds the digest, writes it with ``records.write_record`` (one notebook commit) and raises
``digest.ready``.

The digest is in the agent-readable notebook, so (review R3-18) it never includes a ``hidden``
event or a fact drawn from one (:func:`autoresearch.pings.event_class`), lists security events
as counts, and holds only ids, counts and numbers: no agent-written text, so it needs no
rendering. The five fact groups are those of Section 8:

1. per student: trials finished, failed and pending, node-hours charged, approach and status;
2. per problem: pool used and left, candidates nominated, verdicts released with rounded scores;
3. the postdoc's decisions;
4. what waits for the professor, and the items made while he was present (Section 3.2);
5. policy-refusal and security-event counts per agent and rule.

From ``lab.phase`` 3 the digest links the period's newest refinement memo (``Digest.memo``) and, under ``facts["memo"]``, repeats its figures that the lab
filled in: the node-hours each refinement spent and the approval each waiting direction change waits on (spec Section 8; D-228).

From ``lab.phase`` 2 a sixth group, ``board``, lists the period's new idea notes and intents by id and author (spec Section 8, phase2 Sec. 2.11),
and a seventh, ``findings``, counts key findings (new, held back, with open questions, retracted) by id, never a claim (package E, D-138),
and an eighth, ``checks``, lists the period's catches by id: reviews that failed or did not finish and are not voided (with their number of findings), audits that
did not pass (with the target, the verdict, the cells that did not match and the comparisons with unequal compute), reports that failed the lab's
config check (with the codes of the failures), and the ``citation.flagged`` events per author (D-222). Each is a fact of the lab's own records or of a
non-hidden event; no finding's text, key or detail is read.
From phase 3 a ninth, ``problems_waiting`` (the problems that wait on others, with the ids and the days so far; R5-23), and a tenth, ``requests``, counts the requests to the postdoc: unwarranted marks per student and problem, requests made over the allowance, allowances restored in
the period, and requests that used every round and extension in the period (ids only; spec Sec. 5.2, ``reply_request``).
"""

import asyncio
import contextlib
import datetime as dt
import logging
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any
from zoneinfo import ZoneInfo

from autoresearch.durable import read_jsonl
from autoresearch.git_fetch import lab_git
from autoresearch.lab_tools import run_locked
from autoresearch.pings import WAIT_RULES, Event, emit, event_class
from autoresearch.records import (
    KINDS,
    Alert,
    Approach,
    ApprovalRequest,
    Audit,
    Candidate,
    Decision,
    Digest,
    Finding,
    IdeaNote,
    Intent,
    Memo,
    Move,
    Problem,
    Question,
    Record,
    Report,
    Request,
    Review,
    RunRecord,
    current_mark,
    disowned_items,
    list_records,
    read_decisions,
    waiting_spans,
    waits_now,
    write_record,
)
from autoresearch.submission import FINISHED, POOLED, DigestConfig, Submission
from autoresearch.trial import utc_now

logger = logging.getLogger(__name__)
RETRY_S = 600  # after a failed digest
POLL_S = 3600  # the loop looks at the clock at least this often (clock changes, daylight saving)

# Trial states (spec Sec. 4) grouped for the digest; rejected and cancelled are not counted.
_FAILED = {"failed", "invalid"}
_PENDING = {"pending", "approved", "queued", "running", "submit_unknown"}
_SECURITY_EVENTS = {
    "security.refused",
    "security.console_login",
    "agent.paused",
    "agent.policy_refusals",
}


@dataclass(frozen=True)
class DigestState:
    """Everything the digest reads, already loaded.

    Parameters
    ----------
    since, until : str
        The period, ``[since, until)``, as UTC times (Sec. 0).
    day : str
        ``YYYY-MM-DD``, the local date (in ``digest.timezone``) of the slot at ``until``; it names the digest.
        The UTC date would let two local days share one name (a day's slot moves across the UTC date
        when the clocks change). The summary of an away period has ``YYYY-MM-DD-away-HHMMSS``, the UTC start of the period (:func:`write_digest`).
    events : list of Event
        The journal up to ``until``, oldest first (trial states before the period matter).
    decisions : list of Decision
        The whole decision log.
    records : list of Record
        Every notebook record (approach notes, questions, alerts, reports, items).
    approval_requests : list of ApprovalRequest
        Every approval request; one is open until an ``approval`` decision names it.
    runs : list of RunRecord
        Run records of agent trials (hidden kinds are ignored here).
    charges : dict
        Node-hours charged per trial id, as the budget counters hold them.
    pools : dict
        Per problem id, ``{"used": node-hours, "left": node-hours}`` from the budget counters
        (agent-visible: hidden runs at their reserved size, Sec. 3.4).
    candidates : list of dict
        Every candidate, as ``{"id", "problem", "nominated_at"}``.
    refusals : dict
        Refusals in the period from the proxy's request log, ``(agent, rule) -> count``.
    phase : int
        ``lab.phase``: from 2 the digest also lists the period's new idea notes and intents, key findings and checks (ids and counts only; spec Sec. 8).
    """

    since: str
    until: str
    day: str
    events: list[Event]
    decisions: list[Decision]
    records: list[Record]
    approval_requests: list[ApprovalRequest]
    runs: list[RunRecord]
    charges: dict[str, float]
    pools: dict[str, dict[str, float]]
    candidates: list[dict[str, str]]
    refusals: dict[tuple[str, str], int]
    phase: int = 1


def build_digest(state: DigestState) -> tuple[Digest, str]:
    """Build the digest record and its body (module docstring).

    Parameters
    ----------
    state : DigestState
        The loaded lab state.

    Returns
    -------
    tuple of (Digest, str)
        The record (``id`` ``D-<state.day>``, originator ``lab_manager``) whose ``facts``
        are the five groups, and a markdown body that states the same facts as lines. The
        postdoc's optional commentary is added under a lab-written heading by the caller.

    Raises
    ------
    ValueError
        If an ``acceptance`` decision names a candidate missing from ``state.candidates``.
    """
    s = state

    def in_period(at: str) -> bool:
        return s.since <= at < s.until

    events = [e for e in s.events if event_class(e) != "hidden" and e.at < s.until]
    decisions = [d for d in s.decisions if d.at < s.until]
    period_decisions = [d for d in decisions if in_period(d.at)]
    records = [r for r in s.records if r.created_at < s.until]

    # 1. Students. A trial's state is its last trial.state event; finished and failed trials
    # count in the period their state changed, pending ones as of the end of it.
    student = {
        r.trial: r.student
        for r in s.runs
        if r.kind == "agent" and r.trial.startswith("T-")
    }
    last = {e.subject: e for e in events if e.event == "trial.state"}
    students: dict[str, dict[str, Any]] = {}
    for trial, who in student.items():
        row = students.setdefault(
            who,
            {
                "trials_finished": 0,
                "trials_failed": 0,
                "trials_pending": 0,
                "node_hours": 0.0,
                "approaches": {},
            },
        )
        row["node_hours"] = round(row["node_hours"] + s.charges.get(trial, 0.0), 3)
        if trial in last:
            state, changed = last[trial].data.get("state"), in_period(last[trial].at)
            for key, group in (
                ("trials_finished", FINISHED),
                ("trials_failed", _FAILED),
            ):
                row[key] += state in group and changed
            row["trials_pending"] += state in _PENDING
    for r in records:
        if isinstance(r, Approach) and r.student in students:
            students[r.student]["approaches"][r.id] = r.status

    # 2. Problems.
    problem_of = {c["id"]: c["problem"] for c in s.candidates}
    problems: dict[str, dict[str, Any]] = {
        p: {
            "pool_used": round(v["used"], 3),
            "pool_left": round(v["left"], 3),
            "candidates_nominated": 0,
            "verdicts": [],
        }
        for p, v in sorted(s.pools.items())
    }
    for c in s.candidates:
        problems.setdefault(c["problem"], {"candidates_nominated": 0, "verdicts": []})
        problems[c["problem"]]["candidates_nominated"] += in_period(c["nominated_at"])
    for d in period_decisions:
        if d.kind == "acceptance":
            if d.target not in problem_of:
                raise ValueError(
                    f"acceptance decision for unknown candidate {d.target}"
                )
            problems[problem_of[d.target]]["verdicts"].append(
                {"candidate": d.target, **d.value}
            )

    # 3. The postdoc's decisions. An approach has no time of agreement, so the digest lists
    # approaches created in the period with their status, and objections made in it.
    new_approaches = [
        r for r in records if isinstance(r, Approach) and in_period(r.created_at)
    ]
    postdoc = {
        "approaches_agreed": [
            r.id
            for r in new_approaches
            if r.status in ("agreed", "student_choice_stands")
        ],
        "approach_objections": sum(
            in_period(o.at)
            for r in records
            if isinstance(r, Approach)
            for o in r.objections
        ),
        "reports_accepted": [
            d.target for d in period_decisions if d.value == "accepted_by_postdoc"
        ],
        "reports_returned": [
            d.target for d in period_decisions if d.value == "returned_by_postdoc"
        ],
        "budget_allocations": sum(
            d.kind == "budget_allocation" for d in period_decisions
        ),
        "pool_extensions": sum(d.kind == "pool_extension" for d in period_decisions),
    }

    # 4. What waits for the professor.
    closed = {d.target for d in decisions if d.kind == "approval"}
    cleared = {d.target for d in decisions if d.kind == "alert_cleared"}
    disowned = disowned_items(decisions)
    waiting = {
        "approval_requests": [a.id for a in s.approval_requests if a.id not in closed],
        "questions": [
            r.id for r in records if isinstance(r, Question) and r.status == "open"
        ],
        "alerts": [
            r.id for r in records if isinstance(r, Alert) and r.id not in cleared
        ],
        "reports_awaiting_mark": [
            r.id
            for r in records
            if isinstance(r, Report)
            and getattr(current_mark(decisions, r.id), "value", None)
            == "accepted_by_postdoc"
        ],
        "professor_present_items": {  # each item beside the sentence it quotes (spec Sec. 3.2)
            r.id: getattr(r, "professor_words", None)
            for r in records
            if r.originator == "professor_present"
            and in_period(r.created_at)
            and r.id not in disowned
        },
    }

    # 5. Counts only, never details.
    refusals: dict[str, dict[str, int]] = {}
    for (agent, rule), n in sorted(s.refusals.items()):
        refusals.setdefault(agent, {})[rule] = n
    security = Counter(
        (e.data.get("agent", e.subject), e.event)
        for e in events
        if e.event in _SECURITY_EVENTS and in_period(e.at)
    )
    security_events: dict[str, dict[str, int]] = {}
    for (agent, name), n in sorted(security.items()):
        security_events.setdefault(agent, {})[name] = n

    facts = {
        "students": students, "problems": problems, "postdoc": postdoc, "waiting": waiting,
        "refusals": refusals, "security_events": security_events,
    }  # fmt: skip
    if (
        s.phase >= 2
    ):  # the board: ids and who wrote them, never the text (the digest holds no agent-written text)
        facts["board"] = {
            "new_idea_notes": {r.id: r.originator for r in records if isinstance(r, IdeaNote) and in_period(r.created_at)},
            "new_intents": {r.id: f"{r.author} on {r.problem}" for r in records if isinstance(r, Intent) and in_period(r.created_at)},
        }  # fmt: skip
        # key findings: ids, who wrote them and the category; never a claim (a held claim stays held)
        facts["findings"] = {
            "new_key_findings": {r.id: f"{r.originator} on {', '.join(r.problems)}, {r.category}" for r in records if isinstance(r, Finding) and r.key and in_period(r.created_at)},
            "claims_held": [r.id for r in records if isinstance(r, Finding) and r.key and not r.claim_released and r.status != "retracted"],
            "open_questions": {r.id: sum(q.answer is None for q in r.questions) for r in records if isinstance(r, Finding) and any(q.answer is None for q in r.questions)},
            "retracted": sorted({e.subject for e in events if e.event == "finding.retracted" and in_period(e.at)}),
        }  # fmt: skip
        # the catches (D-222), by id: a review's findings and an audit's cells are counted, their text is never read; a failed config check gives its codes, not its keys or details
        facts["checks"] = {
            "reviews": {r.id: {"verdict": r.verdict, "findings": len(r.findings)} for r in records if isinstance(r, Review) and in_period(r.created_at) and r.verdict != "pass" and r.voided is None},
            "audits": {r.id: {"target": r.target, "verdict": r.verdict, "cells_not_matching": sum(not c.match for c in r.rederived), "comparisons_unequal": sum(not c.equal for c in r.compute_compared)} for r in records if isinstance(r, Audit) and in_period(r.created_at) and r.verdict != "pass"},
            "reports": {r.id: sorted({f.check for f in r.check_findings}) for r in records if isinstance(r, Report) and in_period(r.created_at) and r.checks == "failed"},
            "citations_flagged": dict(sorted(Counter(who if isinstance(who := e.data.get("agent") or "unknown", str) else who[0] for e in events if e.event == "citation.flagged" and in_period(e.at)).items())),  # by author: ``data.agent`` lists the author first, then the postdoc
        }  # fmt: skip
    if (
        s.phase >= 3
    ):  # the problems that wait on others (R5-23): the ids they wait on and the days of the present wait, never the issue's text
        facts["problems_waiting"] = {p: {"on": [w["problem"] for w in waits], "days": (dt.datetime.fromisoformat(s.until) - waiting_spans(decisions, p)[-1][0]).days} for p, waits in sorted(waits_now(decisions).items()) if waits}  # fmt: skip
    memo = None
    if (
        s.phase >= 3
    ):  # the period's newest refinement memo: its id links it, its figures are the lab's own (spec Sec. 3.3 ``memo``, D-228)
        memo = max((r for r in records if isinstance(r, Memo) and in_period(r.created_at)), key=lambda r: r.created_at, default=None)  # fmt: skip
        facts["memo"] = {"refinements_spent": {a: milli / 1000 for a, milli in memo.refinements_spent.items()}, "waiting_approvals": memo.waiting_approvals} if memo else {}  # fmt: skip
    if (
        s.phase >= 3
    ):  # the quota and the round cap (Plan L429, L402): counts and ids, never a request's text
        requests = [r for r in records if isinstance(r, Request)]
        facts["requests"] = {
            "unwarranted_marks": dict(sorted(Counter(f"{r.student} on {r.problem}" for r in requests if r.mark == "unwarranted").items())),
            "over_allowance": [r.id for r in requests if r.status == "over_allowance"],
            "allowances_restored": [d.target for d in period_decisions if d.kind == "allowance_restore"],
            "round_limit_reached": sorted(r.id for r in requests if r.unresolved and any(e.subject == r.id and e.event == "request.replied" and in_period(e.at) for e in events)),  # the postdoc's last answer stood: one line for the professor
        }  # fmt: skip
    if (
        s.phase >= 3
    ):  # moves of a student to another problem answered in the period: ids, the student, the problem and the answer; never the reasons (R5-29: a decline stands and is listed here)
        moves = {r.id: r for r in records if isinstance(r, Move)}
        facts["moves"] = {d.target: f"{moves[d.target].student} to {moves[d.target].to_problem}: {moves[d.target].status}" for d in period_decisions if d.kind == "problem_move" and d.target in moves}  # fmt: skip
    digest = Digest(
        id=f"D-{s.day}", originator="lab_manager", created_at=s.until,
        period={"start": s.since, "end": s.until}, facts=facts, memo=memo and memo.id,
    )  # fmt: skip
    return digest, _text(digest)


def _count(n: int, noun: str) -> str:
    """Return ``n`` and ``noun`` in the singular for one (``1 finding``, ``2 findings``)."""
    return f"{n} {noun}{'s' * (n != 1)}"


def _text(digest: Digest) -> str:
    """Write the facts as the digest's markdown body (the layout of Phase 1)."""
    f = digest.facts
    lines = [
        f"# Digest {digest.id}",
        "",
        f"Period: {digest.period.start} to {digest.period.end}."
        + (
            " This is the one summary of your away period; the days in it have their own digests."
            if digest.away
            else ""
        ),
        "",
        "## Students",
        "",
    ]
    for who, v in f["students"].items():
        approaches = (
            ", ".join(f"{a} ({st})" for a, st in v["approaches"].items())
            or "no approach"
        )
        lines.append(
            f"- {who}: {v['trials_finished']} finished, {v['trials_failed']} failed, {v['trials_pending']} pending; {v['node_hours']} node-hours charged; {approaches}."
        )
    lines += ["", "## Problems", ""]
    for p, v in f["problems"].items():
        pool = (
            f"pool used {v['pool_used']}, left {v['pool_left']} node-hours; "
            if "pool_used" in v
            else ""
        )
        verdicts = (
            ", ".join(
                f"{x['candidate']} {x['verdict']} (score {x['rounded_full_score']})"
                for x in v["verdicts"]
            )
            or "none"
        )
        lines.append(
            f"- {p}: {pool}{_count(v['candidates_nominated'], 'candidate')} nominated; verdicts released: {verdicts}."
        )
    if "problems_waiting" in f:
        lines += ["", "## Problems that wait on others", "", *(f"- {p} waits on {', '.join(v['on'])}, for {v['days']} days so far." for p, v in f["problems_waiting"].items()), *([] if f["problems_waiting"] else ["- none."])]  # fmt: skip
    pd = f["postdoc"]
    lines += ["", "## The postdoc's decisions", "",
              f"- New approaches agreed: {', '.join(pd['approaches_agreed']) or 'none'}; objections made: {pd['approach_objections']}.",
              f"- Reports accepted: {', '.join(pd['reports_accepted']) or 'none'}; returned: {', '.join(pd['reports_returned']) or 'none'}.",
              f"- Budget allocations: {pd['budget_allocations']}; pool extensions: {pd['pool_extensions']}.",
              "", "## Waiting for the professor", ""]  # fmt: skip
    # a professor_present item beside the sentence it quotes
    for name, ids in f["waiting"].items():
        shown = [f'{i} ("{ids[i]}")' if isinstance(ids, dict) and ids[i] else i for i in ids]  # fmt: skip
        lines.append(
            f"- {name.replace('_', ' ').capitalize()}: {', '.join(shown) or 'none'}."
        )
    if "board" in f:
        lines += ["", "## The board", ""]
        lines += [f"- New {name.removeprefix('new_').replace('_', ' ')}: {', '.join(f'{i} ({who})' for i, who in ids.items()) or 'none'}." for name, ids in f["board"].items()]  # fmt: skip
    if "findings" in f:
        k = f["findings"]
        lines += ["", "## Key findings", "",
                  f"- New: {', '.join(f'{i} ({what})' for i, what in k['new_key_findings'].items()) or 'none'}.",
                  f"- Claims still held back: {', '.join(k['claims_held']) or 'none'}.",
                  f"- Unanswered questions: {', '.join(f'{i} ({n})' for i, n in k['open_questions'].items()) or 'none'}.",
                  f"- Retracted in the period: {', '.join(k['retracted']) or 'none'}."]  # fmt: skip
    if "checks" in f:
        c = f["checks"]
        lines += ["", "## Checks that caught something", "",
                  f"- Reviews failed or not finished: {', '.join(f'{i} ({v['verdict']}, {_count(v['findings'], 'finding')})' for i, v in c['reviews'].items()) or 'none'}.",
                  f"- Audits not passed: {', '.join(f'{i} of {v['target']} ({v['verdict']}; {_count(v['cells_not_matching'], 'cell')} not matching, {_count(v['comparisons_unequal'], 'comparison')} with unequal compute)' for i, v in c['audits'].items()) or 'none'}.",
                  f"- Reports that failed the config check: {', '.join(f'{i} ({', '.join(codes)})' for i, codes in c['reports'].items()) or 'none'}.",
                  f"- Citations flagged, by author: {', '.join(f'{who} {n}' for who, n in c['citations_flagged'].items()) or 'none'}."]  # fmt: skip
    if "requests" in f:
        q = f["requests"]
        lines += ["", "## Requests to the postdoc", "",
                  f"- Marked unwarranted (a student's allowance is spent by these): {', '.join(f'{who} {n}' for who, n in q['unwarranted_marks'].items()) or 'none'}.",
                  f"- Made over the allowance, not yet answered: {', '.join(q['over_allowance']) or 'none'}.",
                  f"- Allowances restored in the period: {', '.join(q['allowances_restored']) or 'none'}.",
                  f"- Ended at the round limit with the postdoc's last answer standing: {', '.join(q['round_limit_reached']) or 'none'}."]  # fmt: skip
    if "moves" in f:
        lines += ["", "## Moves between problems", "", f"- Answered in the period (a declined move stands, the student's choice): {', '.join(f'{i} ({what})' for i, what in f['moves'].items()) or 'none'}."]  # fmt: skip
    if f.get("memo"):
        lines += ["", f"## Refinement memo {digest.memo}", "",
                  f"- Node-hours spent by each refinement: {', '.join(f'{a} {n}' for a, n in f['memo']['refinements_spent'].items()) or 'none'}.",
                  f"- Direction changes waiting for approval: {', '.join(f'{i} ({ar})' for i, ar in f['memo']['waiting_approvals'].items()) or 'none'}."]  # fmt: skip
    lines += ["", "## Refusals and security events (counts only)", "", f"Each count is a lab tool call that the lab refused, under the rule named. `invalid` is a wrong call, or one made too early or too late (the agent was told why), and every such call counts. {' and '.join(f'`{r}`' for r in WAIT_RULES)} count at most once an hour for each agent, because an agent that waits keeps asking.", ""]  # fmt: skip
    for title, counts in (
        ("Refusals", f["refusals"]),
        ("Security events", f["security_events"]),
    ):
        for agent, by_name in counts.items():
            lines.append(
                f"- {title}, {agent}: "
                + ", ".join(f"{k} {n}" for k, n in by_name.items())
                + "."
            )
    return "\n".join(lines) + "\n"


def refusal_counts(
    lines: Iterable[dict[str, Any]], since: str, until: str
) -> Counter[tuple[str, str]]:
    """Count the refused lab tool calls of the request log in ``[since, until)`` by ``(agent, rule)``.

    A "not yet" rule (:data:`~autoresearch.pings.WAIT_RULES`) counts once per agent and clock hour: an agent that polls a review that has not
    come is waiting, and its hundreds of identical calls must not look like an attack (D-198, D-260; the alert counts them once per window).
    Every other refusal counts each time. The log holds no detail text, so a wrong argument (``invalid``) cannot be told from its repeat.
    """
    logged = [
        line for line in lines if line["refused_rule"] and since <= line["at"] < until
    ]
    return Counter((agent, rule) for agent, rule, _ in {(line["agent"], line["refused_rule"], line["at"][:13] if line["refused_rule"] in WAIT_RULES else i) for i, line in enumerate(logged)})  # fmt: skip


def write_digest(
    sub: Submission,
    candidates: Callable[[], list[Candidate]],
    until: dt.datetime,
    since: str | None = None,
) -> str:
    """Load the lab's state, write the digest that ends at ``until``, and raise ``digest.ready``; return its id.

    ``until`` is the slot in ``digest.timezone``: its date names the digest (:class:`DigestState`). The period starts where the newest day's digest ended (a day before ``until`` for the first).
    With ``since`` (a time of spec Sec. 0: the start of an away period, ``until`` its end) the record is instead the one summary of that period,
    named ``D-<UTC date of since>-away-<HHMMSS of since>`` (:attr:`~autoresearch.records.Digest.away`), so a repeat for the same period rewrites the same record and announces nothing twice;
    it is built by the same code over that period, and no day's digest takes it for its predecessor.
    The state is read from the lab's own records, as :class:`DigestState` documents; hidden
    events and facts are left out by :func:`build_digest`, and the pools are the agent view
    (hidden runs at their reserved size, spec Sec. 3.4). Call under the lab's lock.
    """
    stamp = utc_now(until.timestamp())
    away = since is not None
    since = since or max((d.period.end for d in list_records(sub.notebook, Digest) if not d.away), default=utc_now((until - dt.timedelta(days=1)).timestamp()))  # fmt: skip
    pools = {}
    for problem in list_records(sub.notebook, Problem):
        used = sub.spent(kinds=POOLED, problem=problem.id, agent_view=True)[0]
        pools[problem.id] = {"used": used / 1000, "left": max(sub.pool(problem).node_hours - used, 0) / 1000}  # fmt: skip
    refusals = refusal_counts(
        read_jsonl(sub.state_dir / "proxy" / "requests.jsonl"), since, stamp
    )
    hidden = sub.hidden_requests()  # the digest is read by agents: nothing of a hidden request (its events, decisions, listing)
    digest, body = build_digest(DigestState(
        since=since, until=stamp, day=f"{since[:10]}-away-{since[11:13]}{since[14:16]}{since[17:19]}" if away else until.strftime("%Y-%m-%d"),
        events=[e for line in read_jsonl(sub.events.path) if (e := Event.model_validate(line)).subject not in hidden],
        decisions=[d for d in read_decisions(sub.decisions.path) if d.target not in hidden],
        records=[r for kind in KINDS.values() for r in list_records(sub.notebook, kind)],
        approval_requests=[request for request, _ in sub.approvals() if request.id not in hidden],
        runs=list(sub.runs.values()),
        charges={t: c / 1000 for trial_ids in sub.batches().values() for t, c in sub.charges(trial_ids).items()},
        pools=pools,
        candidates=[{"id": c.id, "problem": c.problem, "nominated_at": c.nominated_at} for c in candidates()],
        refusals=dict(refusals), phase=sub.lab.lab.phase,
    ))  # fmt: skip
    write_record(sub.notebook, digest, body)
    announce(sub, digest.id)
    return digest.id


def announce(sub: Submission, digest_id: str) -> None:
    """Raise ``digest.ready`` once for a digest that is written (a kill between the two leaves it unannounced: :func:`run_digests` announces it at the next start; a digest written again announces nothing)."""
    if any(
        e["event"] == "digest.ready" and e["subject"] == digest_id
        for e in read_jsonl(sub.events.path)
    ):
        return
    emit(sub.events, "digest.ready", digest_id, f"Digest {digest_id} is ready", links=(f"digests/{digest_id}.md",))  # fmt: skip


async def run_digests(
    sub: Submission, candidates: Callable[[], list[Candidate]], config: DigestConfig, lock: asyncio.Lock, stop: asyncio.Event,
    clock: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC),
) -> None:  # fmt: skip
    """Write the day's digest at ``digest.time`` until ``stop`` is set (``serve`` runs this as a task).

    The day's digest ends at the newest ``digest.time`` that has passed (in ``digest.timezone``)
    and is named for that slot's local date. One that is missing is written, so a lab manager that was
    down at that time writes it as soon as it runs again; but never one for a slot before the lab's first
    start (the earlier of its first journal event and the notebook's first commit), so a new lab waits for
    its first slot. A digest that is written but was never announced (a kill between the commit and
    ``digest.ready``) is announced once, at the start. A failure is logged and tried again after
    :data:`RETRY_S`; it never stops ``serve``.
    """
    zone, check = (
        ZoneInfo(config.timezone),
        True,
    )  # check: announce the unannounced, at the start and after a failure
    while not stop.is_set():
        try:
            if check:
                announced = {
                    e["subject"]
                    for e in read_jsonl(sub.events.path)
                    if e["event"] == "digest.ready"
                }
                for digest in list_records(sub.notebook, Digest):
                    if digest.id not in announced:
                        await run_locked(lock, announce, sub, digest.id)
                check = False
            now = clock().astimezone(zone)
            slot = dt.datetime.combine(now.date(), config.time, zone)
            slot = slot if now >= slot else slot - dt.timedelta(days=1)
            if not (sub.notebook / "digests" / f"D-{slot.date()}.md").exists():
                journal = read_jsonl(sub.events.path)
                first = [e["at"] for e in journal[:1]] + lab_git(sub.notebook, "log", "--max-parents=0", "--format=%cI").splitlines()  # fmt: skip
                if slot >= min(dt.datetime.fromisoformat(t) for t in first):
                    await run_locked(lock, write_digest, sub, candidates, slot)
            wait = (slot + dt.timedelta(days=1) - now).total_seconds()
        except Exception:
            logger.exception("the digest failed; next try in %d s", RETRY_S)
            wait, check = RETRY_S, True
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=min(wait, POLL_S))
