"""The daily digest, Phase 1 minimum (interface spec Section 8, "Digest").

:func:`build_digest` is a pure function from lab state to a ``Digest`` record and its body
text; it reads no file and has no clock. ``serve`` loads the state at ``digest.time`` and
writes the result with ``records.write_record``, then raises ``digest.ready``.

The digest is in the agent-readable notebook, so (review R3-18) it never includes a ``hidden``
event or a fact drawn from one (:func:`autoresearch.pings.event_class`), lists security events
as counts, and holds only ids, counts and numbers: no agent-written text, so it needs no
rendering. The five fact groups are those of Section 8:

1. per student: trials finished, failed and pending, node-hours charged, approach and status;
2. per problem: pool used and left, candidates nominated, verdicts released with rounded scores;
3. the postdoc's decisions;
4. what waits for the professor, and the items made while he was present (Section 3.2);
5. policy-refusal and security-event counts per agent and rule.
"""

from collections import Counter
from dataclasses import dataclass
from typing import Any

from autoresearch.pings import Event, event_class
from autoresearch.records import (
    Alert,
    Approach,
    ApprovalRequest,
    Decision,
    Digest,
    Question,
    Record,
    Report,
    RunRecord,
    current_mark,
)

# Trial states (spec Sec. 4) grouped for the digest; rejected and cancelled are not counted.
_FINISHED = {"finished", "scored", "reviewed", "counted"}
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
        The period, ``[since, until)``, as UTC times (Sec. 0); ``until``'s date names the digest.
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
    """

    since: str
    until: str
    events: list[Event]
    decisions: list[Decision]
    records: list[Record]
    approval_requests: list[ApprovalRequest]
    runs: list[RunRecord]
    charges: dict[str, float]
    pools: dict[str, dict[str, float]]
    candidates: list[dict[str, str]]
    refusals: dict[tuple[str, str], int]


def build_digest(state: DigestState) -> tuple[Digest, str]:
    """Build the digest record and its body (module docstring).

    Parameters
    ----------
    state : DigestState
        The loaded lab state.

    Returns
    -------
    tuple of (Digest, str)
        The record (``id`` ``D-<date of until>``, originator ``lab_manager``) whose ``facts``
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
                ("trials_finished", _FINISHED),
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
    disowned = {d.target for d in decisions if d.kind == "originator_disowned"}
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
        "professor_present_items": [
            r.id
            for r in records
            if r.originator == "professor_present"
            and in_period(r.created_at)
            and r.id not in disowned
        ],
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
    digest = Digest(
        id=f"D-{s.until[:10]}", originator="lab_manager", created_at=s.until,
        period={"start": s.since, "end": s.until}, facts=facts,
    )  # fmt: skip
    return digest, _text(digest)


def _text(digest: Digest) -> str:
    """Write the facts as the digest's markdown body (the layout of Phase 1)."""
    f = digest.facts
    lines = [
        f"# Digest {digest.id}",
        "",
        f"Period: {digest.period.start} to {digest.period.end}.",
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
            f"- {p}: {pool}{v['candidates_nominated']} candidates nominated; verdicts released: {verdicts}."
        )
    pd = f["postdoc"]
    lines += ["", "## The postdoc's decisions", "",
              f"- New approaches agreed: {', '.join(pd['approaches_agreed']) or 'none'}; objections made: {pd['approach_objections']}.",
              f"- Reports accepted: {', '.join(pd['reports_accepted']) or 'none'}; returned: {', '.join(pd['reports_returned']) or 'none'}.",
              f"- Budget allocations: {pd['budget_allocations']}; pool extensions: {pd['pool_extensions']}.",
              "", "## Waiting for the professor", ""]  # fmt: skip
    for name, ids in f["waiting"].items():
        lines.append(
            f"- {name.replace('_', ' ').capitalize()}: {', '.join(ids) or 'none'}."
        )
    lines += ["", "## Refusals and security events (counts only)", ""]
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
