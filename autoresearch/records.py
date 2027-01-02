"""Records: typed models, durable writes, notebook commits, the decision log, hashes.

Interface spec Section 3 (formats, ids, originator, marks, markdown frontmatter, JSON records)
and Section 9 (write rules). One module, three parts:

1. **Markdown records** (Sec. 3.2, 3.3). Every kind is a pydantic model that refuses unknown
   fields. Each field carries the label of who sets it (``A`` author, ``P`` postdoc, ``L``
   lab, ``H`` professor) once, in the model; :func:`tool_input` derives from it the input
   model of the tool a caller may use, so a student cannot set a field it does not own.
   :func:`write_record` writes the file durably and commits it; :func:`read_record` reads it
   back and validates it; :func:`next_id` allocates ids; :func:`recover_notebook` is the cold
   start repair.
2. **The decision log** (Sec. 3.4, ``Decision``, :func:`append_decision`).
3. **JSON state records and hashes** (Sec. 3.4): ``RunRecord``, ``ApprovalRequest``,
   :func:`canonical_sha256` (the one hash encoding of the document), :func:`record_sha256`.

Agent text never reaches a file unescaped: bodies are built with ``autoresearch.show.show``
(medium ``notebook``) and frontmatter only with ``yaml.safe_dump`` (Sec. 7, "Notebook files").
"""

import contextlib
import contextvars
import copy
import hashlib
import json
import re
import threading
import unicodedata
from collections.abc import Callable, Iterable, Iterator
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, ClassVar, Literal

import yaml
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    create_model,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticUndefined

from autoresearch.durable import JsonlLog, read_jsonl, read_settled
from autoresearch.git_fetch import lab_git
from autoresearch.trial import utc_now, write_durable

# ---------------------------------------------------------------------------------------
# Types shared by the models
# ---------------------------------------------------------------------------------------

# Digits of each id prefix (spec Sec. 3.2); an id may grow past its width (T-1000000).
# Every pattern here writes digits as [0-9]: `\d` also accepts other scripts' digits
# (full-width digits U+FF10 to U+FF19, for example), which look like an id and name nothing.
WIDTH = {
    "I": 4, "N": 4, "IN": 4, "P": 3, "A": 3, "CP": 4, "F": 4, "RP": 3, "AU": 3, "RV": 3,
    "IV": 3, "MEMO": 4, "M": 4, "R": 4, "Q": 4, "HO": 3, "AL": 4, "DIR": 2, "T": 6,
    "H": 6, "L": 6, "B": 6, "HB": 6, "AR": 4, "WI": 4, "HW": 6, "MV": 4,
}  # fmt: skip
# Agent ids (spec Sec. 0): the one pattern every field that names an agent uses. A skeptic's
# id names its audit target (``AUDIT_TARGET_RE``, the audit's ``target``, Sec. 3.4): a report, a finding or,
# from Phase 2, a gap-flagged candidate (``C-P-001-01``, or ``C-P-001-R1`` for a refinement's candidate); from Phase 3
# a meeting's critique, ``skeptic-<M id>-r<round>`` (``skeptic-M-0001-r1``; D-226).
# ``SESSION_AGENT_RE`` is the agents the lab manager starts in containers; the stand-in
# professor is not one of them (no proxy socket, other mounts; Sec. 1.3).
AUDIT_TARGET_RE = r"RP-[0-9]{3,}|F-[0-9]{4,}|C-P-[0-9]{3,}-(?:[0-9]{2,}|R[0-9]+)"
SESSION_AGENT_RE = (
    rf"postdoc|student[1-8]-g[0-9]+|skeptic-(?:{AUDIT_TARGET_RE}|M-[0-9]{{4,}}-r[0-9]+)"
    r"|reviewer-RV-[0-9]{3,}|investigator-IV-[0-9]{3,}"
)
AGENT_RE = f"{SESSION_AGENT_RE}|standin"
TIME_RE = r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z"  # spec Sec. 0: UTC, seconds, Z
# A date that cannot exist (month 13) matches the pattern but fails later: an agent's usage reading with one stopped the
# whole usage rule (adversarial review, 20 Dec 2026), so the date itself is checked here.
Time = Annotated[str, StringConstraints(pattern=f"^{TIME_RE}$"), AfterValidator(lambda s: datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ") and s)]  # fmt: skip
Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Commit = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]
Agent = Annotated[str, StringConstraints(pattern=f"^(?:{AGENT_RE})$")]
Originator = Annotated[
    str,
    StringConstraints(
        pattern=f"^(?:professor|professor_present|stand_in|lab_manager|{AGENT_RE})$"
    ),
]
Verdict = Literal["good", "bad", "engineer", "refine"]


BREAKS = r"\n\r\x0b\x0c\x1c-\x1e\x85\u2028\u2029"  # every line break of ``str.splitlines``, for a regex class
ONE_LINE = rf"^[^{BREAKS}]*$"
LAB_VOICE = re.compile(r"\s*\[(?:lab|professor|stand-in)\]", re.I)


def prose(text: str) -> str:
    """Refuse agent text that is blank, or that has a line starting as a message of the lab, the professor or the stand-in would (console plan, Revision 1, R4).

    The one check of every new agent text field (a checkpoint's prose, an idea note, a closing summary, a direction):
    a reader could take ``[lab] ...`` for the lab manager. The text is checked as a reader sees it: in NFKC form
    (full-width brackets are brackets) and without format characters (zero-width spaces, a byte-order mark), so
    neither hides a tag, and text of only spaces or format characters is blank. Letters of other scripts that look
    Latin (``[lab]`` with a Cyrillic small a, U+0430) are not caught: a limit of the rule.
    """
    seen = "".join(c for c in unicodedata.normalize("NFKC", text) if unicodedata.category(c) != "Cf")  # fmt: skip
    if not seen.strip():
        raise ValueError("text may not be blank")
    if any(
        LAB_VOICE.match(line) for line in seen.splitlines()
    ):  # every break a view may split on, not only "\n" (as ``re.M`` would)
        raise ValueError("no line may start with [lab], [professor] or [stand-in]")
    return text


Prose = Annotated[str, AfterValidator(prose)]
Line = Annotated[
    Prose, StringConstraints(min_length=1, max_length=240, pattern=ONE_LINE)
]  # one line of a checkpoint's list


def ident(prefix: str) -> type[str]:
    """Return the type of an id with this prefix (``ident("T")`` accepts ``T-000123``)."""
    return Annotated[
        str, StringConstraints(pattern=rf"^{prefix}-[0-9]{{{WIDTH[prefix]},}}$")
    ]


class Strict(BaseModel):
    """A model that refuses unknown fields and checks every assignment."""

    model_config = ConfigDict(extra="forbid", validate_assignment=True)


def own(
    owner: str,
    default: object = PydanticUndefined,
    *,
    late: bool = False,
    **kwargs: object,
) -> object:
    """Declare a field and who sets it: letters from ``A``, ``P``, ``L``, ``H`` (Sec. 3.3).

    ``late`` marks an author field added after Phase 1: :func:`record_sha256` hashes it only when it is set, so a record
    written before the field existed keeps its hash (an open approval of Phase 1 does not go stale at the upgrade).
    """
    return Field(default, json_schema_extra={"owner": owner, "late": late}, **kwargs)


class Tags(Strict):
    """``{problems, components, method_families}``: a report's tags, a finding's ``affects``."""

    problems: list[ident("P")] = []
    components: list[str] = []
    method_families: list[str] = []


class Budget(Strict):
    """A request for compute; node-hours are integer milli-node-hours (Sec. 3.4, no floats)."""

    node_hours_milli: int = Field(ge=0)
    trials: int = Field(ge=0)


class Pool(Budget):
    """A problem's pool: a budget and a number of days."""

    days: int = Field(ge=0)


class PoolExtension(Pool):
    """The ``value`` of a ``pool_extension`` decision; ``approval`` is the ``AR`` id of the professor's decision that it applies."""

    approval: ident("AR") | None = None
    review_node_hours_milli: int = Field(
        0, ge=0
    )  # node-hours added to the problem's ``budget.review`` (Phase 2, ``extend_pool``)


class Refund(Budget):
    """The ``refund`` of a ``budget_allocation`` decision: what the lab credited back for ``candidate``, accepted on a problem other than its approach's own (R5-24)."""

    candidate: Annotated[str, StringConstraints(pattern=r"^C-P-[0-9]{3,}-[0-9]{2,}$")]


class PriorityOrder(Strict):
    """The ``value`` of a ``priority`` decision (target ``ideas``): the professor's order of the open ideas, most important first; the newest decision is the order (``LabView.priorities``)."""

    order: list[Annotated[str, StringConstraints(pattern=r"^[IN]-[0-9]{4,}$")]] = Field(max_length=1000)  # fmt: skip

    @field_validator("order")
    @classmethod
    def _distinct(cls, order: list[str]) -> list[str]:
        if len(set(order)) != len(order):
            raise ValueError("an idea is listed once")
        return order


class BudgetAllocation(Budget):
    """The ``value`` of a ``budget_allocation`` decision (target: the student): its share of one problem's pool; ``approval`` as in :class:`PoolExtension`.

    ``refund`` (phase 3, ``FlowTools.credit_refunds``) is set only on the lab's own decision for a cross-problem refund: the share and the problem's pool
    both grow by it (:meth:`~autoresearch.submission.Submission.pool`), the share only if the student can use it.
    """

    problem: ident("P")
    approval: ident("AR") | None = None
    refund: Refund | None = None


# ---------------------------------------------------------------------------------------
# Markdown records (spec Sec. 3.3). One class per kind; PATH is Sec. 3.2's notebook path.
# ---------------------------------------------------------------------------------------


class Record(Strict):
    """Fields every markdown record has (all set by the lab) and what each kind adds."""

    KIND: ClassVar[str]
    PREFIX: ClassVar[str]
    PATH: ClassVar[str]
    ID_RE: ClassVar[str | None] = (
        None  # only where the id is not a counter (the digest)
    )

    id: str = own("L")
    kind: str = own("L")
    originator: Originator = own("L")
    created_at: Time = own("L")

    @model_validator(mode="before")
    @classmethod
    def _fill_kind(cls, data: object) -> object:
        if isinstance(data, dict):
            data = {"kind": cls.KIND, **data}
        return data

    @model_validator(mode="after")
    def _check_id_kind_and_hash(self) -> "Record":
        id_re = self.ID_RE or rf"{self.PREFIX}-[0-9]{{{WIDTH[self.PREFIX]},}}"
        if self.kind != self.KIND or not re.fullmatch(id_re, self.id):
            raise ValueError(
                f"{self.KIND} record needs kind {self.KIND!r} and id {id_re!r}"
            )
        try:  # a float in a free-form author field (tables, fields) would fail only at the mark
            record_sha256(self, "")
        except TypeError as error:
            raise ValueError(str(error)) from error
        return self


# The sentence a ``professor_present`` item quotes, kept by the lab (spec Sec. 3.2, C-12 (d)); the console and the digest show
# it. One definition, used by the kinds the postdoc may make from the professor's words (problem, idea note, alert, direction, idea card).
QUOTE = own("L", None)


class ExpectedEffect(Strict):
    """An idea card's expected effect."""

    metric: Line
    direction: Line
    size: Line


class IdeaCard(Record):
    """Idea card (Plan L213-214). ``direction`` may be null until directions exist (Phase 3). Text fields are checked as a direction's are: ``Prose`` (no lab voice, at most 1000 characters), and a title or claim is one line."""

    KIND, PREFIX, PATH = "idea_card", "I", "ideas/{id}.md"
    title: Line = own("A")
    direction: ident("DIR") | None = own("A", None)
    claim: Prose = own("A", min_length=1, max_length=1000, pattern=ONE_LINE)
    why: Prose = own("A", min_length=1, max_length=1000)
    expected_effect: ExpectedEffect = own("A")
    kill_criterion: Prose = own("A", min_length=1, max_length=1000)
    cheapest_test: Prose = own("A", min_length=1, max_length=1000)
    nearest_prior_work: list[Line] = own("A", [], max_length=20)
    status: Literal["proposed", "chosen", "parked", "dropped"] = own("P", "proposed")
    problem: ident("P") | None = own("P", None)
    lab_api_idea_id: str | None = own("L", None)
    professor_words: str | None = QUOTE


OPEN_IDEA = (
    "open",
    "proposed",
)  # the ``idea_note.status`` and ``idea_card.status`` of an open idea: the idea board's first column, and what the professor's priorities order (``LabView.priorities``)


class Comment(Strict):
    """A comment on an idea note (spec Sec. 3.3, ``comments``; at most 300 characters, no lab voice)."""

    by: Agent
    at: Time
    text: Prose = Field(min_length=1, max_length=300)
    link: str | None = None


class IdeaNote(Record):
    """Idea note (Plan L451-455, L544); no body."""

    KIND, PREFIX, PATH = "idea_note", "N", "idea_log/{id}.md"
    idea: Prose = own(
        "A",
        min_length=1,
        max_length=600,
        pattern=rf"^[^{BREAKS}]*(?:\n[^{BREAKS}]*){{0,2}}$",
    )  # at most 3 lines; digits allowed (console plan R4)
    prompted_by: list[str] = own("A", [], max_length=8)
    belongs_to: Annotated[
        str, StringConstraints(pattern=r"^(?:P-[0-9]{3,}|DIR-[0-9]{2,}|outside)$")
    ] = own("A")
    status: Literal["open", "promoted", "parked", "dropped"] = own("P", "open")
    professor_words: str | None = QUOTE
    status_reason: Prose | None = own("P", None, max_length=300)
    comments: list[Comment] = own("L", [])


class PreflightAnswer(Strict):
    """An intent's answer about one match found by the pre-flight check."""

    answer: Literal["use", "extend", "disagree", "unrelated"]
    reason: Line


class ProblemAnswer(Strict):
    """An intent's answer about one other open problem of the project (R5-23)."""

    answer: Literal["addresses", "informs", "unrelated"]
    reason: Line


class Intent(Record):
    """Intent (Plan L438-441); no body. Spec's ``preflight.*`` is stored flat (A and L mixed)."""

    KIND, PREFIX, PATH = "intent", "IN", "board/intents/{id}.md"
    problem: ident("P") = own("A")
    text: Line = own("A")  # one line
    method_family: Line = own("A")
    component_changed: Line = own("A")
    data_used: Line = own("A")
    links: list[str] = own("A", [], max_length=8, description="the idea notes (N-) and idea cards (I-) this intent builds on; never the problem")  # fmt: skip
    preflight_answers: dict[str, PreflightAnswer] = own("A", {})
    other_problems: dict[ident("P"), ProblemAnswer] = own("A", {})
    author: Agent = own("L")
    preflight_run_at: Time | None = own("L", None)
    preflight_answered_at: Time | None = own(
        "L", None
    )  # set once by ``answer_preflight``; ``write_approach_note`` needs it
    preflight_matches: list[dict[str, Any]] = own("L", [])


class WaitsOn(Strict):
    """One problem that another waits on and the issue it waits for (R5-23)."""

    problem: ident("P")
    issue: Line


class Problem(Record):
    """Problem statement (Plan L281). Whether it is finished is derived, not stored: an approved ``problem_finished`` request names it (D-279)."""

    KIND, PREFIX, PATH = "problem", "P", "problems/{id}/problem.md"
    direction: ident("DIR") | None = own("A", None)
    question: str = own("A")
    success_test: str = own("A")
    baseline: str = own("A")
    site: str = own("A")
    pool: Pool | None = own("A", None)
    references: list[str] = own("A", [])
    waits_on: list[WaitsOn] = own(
        "P", [], max_length=10
    )  # set only by ``set_waiting`` (R5-23)
    baseline_commit: Commit | None = own("L", None)
    lab_api_idea_id: str | None = own("L", None)
    professor_words: str | None = QUOTE


class Amendment(Strict):
    """An approach amendment."""

    at: Time
    text: str
    reason: str


class Objection(Strict):
    """A postdoc objection to an approach."""

    at: Time
    reason: str


class Approach(Record):
    """Approach note (Plan L194). ``status`` is the postdoc's (agreed, abandoned) or the lab's."""

    KIND, PREFIX, PATH = "approach", "A", "problems/{problem}/approaches/{id}.md"
    problem: ident("P") = own("A")
    intent: ident("IN") | None = own("A", None)
    claim: str = own("A")
    first_decisive_test: str = own("A")
    kill_criterion: str = own("A")
    budget_request: Budget = own("A")
    method_family: str = own("A")
    component_changed: str = own("A")
    data_used: str = own("A")
    builds_on: list[str] = own("A")
    refines: Literal["baseline"] | Annotated[str, StringConstraints(pattern=r"^C-P-[0-9]{3,}-[0-9]{2,}$")] | None = own(
        "A", None, late=True
    )  # from Phase 2: the baseline's start refinement (spec Sec. 5.5.4); from Phase 3 also an accepted candidate's id (D-228)  # fmt: skip
    ablates: ident("A") | None = own(
        "A", None, late=True
    )  # from Phase 3: the accepted approach this approach ablates (spec Sec. 3.3, 5.3 gate 8a)
    template: str = own("A")
    trial_steps: int = own("A", ge=1)
    status: Literal["proposed", "agreed", "abandoned", "student_choice_stands"] = own(
        "PL", "proposed"
    )
    student: Agent = own("L")
    branch: str = own("L")
    lab_api_idea_id: str | None = own("L", None)
    amendments: list[Amendment] = own("L", [])
    objections: list[Objection] = own("L", [])


class Checkpoint(Record):
    """Checkpoint (Plan L321, L371). Its path needs the approach's ``problem``."""

    KIND, PREFIX, PATH = "checkpoint", "CP", "problems/{problem}/checkpoints/{id}.md"
    approach: ident("A") = own("A")
    tried: list[Line] = own(
        "A", min_length=1, max_length=8
    )  # prose of a student: digits allowed, shown as "not checked by the lab" (console plan R4)
    best_trial_ids: list[ident("T")] = own("A", [])
    dead_ends: list[Line] = own("A", [], max_length=8)
    next_step: Prose = own("A", min_length=1, max_length=400)
    why: Prose = own(
        "A", min_length=1, max_length=400
    )  # why the student does the next step (console plan R3)
    scores: dict[str, Any] = own("L", {})
    budget_used: dict[str, Any] = own("L", {})
    current_best: Any = own("L", None)
    open_questions_on_own_findings: list[str] = own("L", [])

    @model_validator(mode="after")
    def _prose_is_short(self) -> "Checkpoint":
        if (
            sum(
                len(t) for t in [*self.tried, *self.dead_ends, self.next_step, self.why]
            )
            > 2000
        ):
            raise ValueError("the prose is at most 2000 characters together")
        return self


class Response(Strict):
    """A peer's response to a key finding."""

    response: Literal["use", "test", "stop", "no_effect", "disagree"]
    reason: str
    at: Time


class FindingQuestion(Strict):
    """A question about a finding, and its answer once there is one. ``msg_id`` is the lab's own number of it (``Q1``, ``Q2``, ...); the text is kept so that ``ask_finding_author`` can show it to the next asker (spec Sec. 5.5.8)."""

    by: Agent
    msg_id: str
    answered: bool
    question: str = ""
    answer: str | None = None


class Finding(Record):
    """Finding (Plan L339-365, L543). Spec's ``evidence.trial_ids`` (A) is ``evidence_trial_ids``."""

    KIND, PREFIX, PATH = "finding", "F", "findings/{id}.md"
    problems: list[ident("P")] = own("A")
    claim: Line = own(
        "A"
    )  # one line, never in the lab's voice; ``claim_max_chars`` may only lower its 240
    category: Literal[
        "method_works", "method_fails", "shared_code_trap", "setting_matters",
        "data_issue", "evaluator_issue", "other",
    ] = own("A")  # fmt: skip
    key: bool = own("A", False)
    evidence_trial_ids: list[ident("T")] = own("A")
    affects: Tags = own("A", Tags())
    not_yet_done: str = own("A", "")
    references: list[str] = own("A", [])
    warranted: bool | None = own("P", None)
    status: Literal["tentative", "replicated", "retracted"] = own("PL", "tentative")
    route: Literal["none", "author", "automatic", "postdoc"] = own("L", "none")
    evidence: dict[str, Any] = own(
        "L", {}
    )  # n_seeds, n_cases, working_scores, full_rounded
    evaluator_version: str | None = own("L", None)
    thread_id: str | None = own("L", None)
    claim_released: bool = own("L", False)
    skeptic_check: ident("AU") | None = own("L", None)
    questions: list[FindingQuestion] = own("L", [])
    responses: dict[Agent, Response] = own("L", {})


SweptKey = Annotated[
    str,
    StringConstraints(
        pattern=r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*$", max_length=100
    ),
]  # a Hydra key a report says it varies (``Report.swept``), as a plain dotted name


class CheckFinding(Strict):
    """Why a report's ``checks`` is ``failed`` (spec Sec. 5.5.2, item 4.3): one finding of the config check.

    ``check`` is ``not_varied`` (no two trials differ in ``key`` among the values the lab recorded: overrides, else the configuration composed at the commit), ``no_effect`` (two trials that
    differ only in ``key`` wrote identical declared output files) or ``config_mismatch`` (a trial's ``config_reported.yaml`` does not
    show the value the lab recorded for ``key``, or is absent). ``config_unread`` and ``outputs_unread`` say the lab could not read the
    trial's configuration, or has no hashes of its declared outputs, so the check could not run for it (they fail the checks, like a mismatch,
    and tell the skeptic and the student that the fault may be the lab's). ``detail`` is a sentence written by the lab.
    """

    check: Literal[
        "not_varied",
        "no_effect",
        "config_mismatch",
        "config_unread",
        "outputs_unread",
    ]
    key: SweptKey
    detail: str


class Report(Record):
    """Report (Plan L516, L551, L966). Marks live in the decision log, not here."""

    KIND, PREFIX, PATH = "report", "RP", "problems/{problem}/reports/{id}.md"
    problem: ident("P") = own("A")
    approach: ident("A") = own("A")
    revises: ident("RP") | None = own("A", None)
    stage: Literal["screen", "full", "ablation", "close"] = own("A")
    proposed_verdict: Verdict = own("A")
    claim: str = own("A")
    trial_ids: list[ident("T")] = own("A", [])
    candidates: list[str] = own("A", [])
    tables: dict[str, Any] = own(
        "A", {}
    )  # cells are {{T-000123:<metric>}} placeholders
    references: list[str] = own("A", [])
    summary: str = own("A", max_length=2000)
    tags: Tags = own("A", Tags())
    swept: list[SweptKey] = own(
        "A", []
    )  # the Hydra keys the report claims to vary (Phase 2; spec Sec. 5.5.2, item 4.3)
    pending_capabilities: list[str] = own("L", [])
    review: ident("RV") | Literal["placeholder"] = own("L", "placeholder")
    audit: Literal["placeholder"] | None = own(
        "L", "placeholder"
    )  # ``placeholder``: written at Phase 1, no audit owed. ``None`` (Phase 2): an audit is owed, and whether it is written is read from the ``Audit`` whose ``target`` is this report (``flow_tools.unaudited``), so the fact is stored once
    checks: Literal["placeholder", "passed", "failed"] = own("L", "placeholder")
    check_findings: list[CheckFinding] = own(
        "L", []
    )  # why ``checks`` is ``failed`` (Phase 2)
    acks: dict[Agent, Literal["affects_me", "no_effect"]] = own("L", {})
    affects_others: list[str] = own("L", [])

    @model_validator(mode="after")
    def _summary_is_short(self) -> "Report":
        if len(self.summary.splitlines()) > 5:
            raise ValueError("summary is at most 5 lines")
        return self


class Rederived(Strict):
    """One re-derived cell of a report: ``reported`` and ``recomputed`` are text, exactly as the report and the recomputation show the value (a float would not be hashed, spec Sec. 3.4)."""

    cell: str
    reported: str
    recomputed: str
    match: bool

    @field_validator("reported", "recomputed", mode="before")
    @classmethod
    def _text(cls, value: object) -> object:
        if not isinstance(value, str):
            raise ValueError(
                f"give the value as text, as the report shows it (got {type(value).__name__})"
            )
        return value


class ComputeCompared(Strict):
    """One comparison the target makes and whether both sides had the same training compute (spec Sec. 5.5.2, item 3; D-210)."""

    result: list[ident("T")] = Field(
        min_length=1, max_length=64
    )  # the trials of the number said to be better
    compared_with: list[ident("T")] = Field(
        min_length=1, max_length=64
    )  # the trials of what it is said to beat
    equal: bool  # the skeptic's judgement: steps, template, seeds behind each number, overrides or code that change a step's work


class Audit(Record):
    """Audit (Plan L1013, L307)."""

    KIND, PREFIX, PATH = "audit", "AU", "audits/{id}.md"
    rederived: list[Rederived] = own("A", [])
    method_vs_code: str = own("A")
    references_checked: list[str] = own("A", [])
    config_check: str = own("A")
    break_attempts: list[str] = own("A", [])
    rerun_trial: ident("T") | None = own("A", None)
    compute_compared: list[ComputeCompared] = own("A", [], late=True)  # from D-210
    verdict: Literal["pass", "concerns", "fail"] = own("A")
    target: Annotated[str, StringConstraints(pattern=rf"^(?:{AUDIT_TARGET_RE})$")] = (
        own("L")
    )
    skeptic: Agent = own("L")


class ReviewFinding(Strict):
    """One finding of a code review: a ``blocker`` or ``major`` one is a reason to fail the review, a ``minor`` one goes to the author as news (Q-REVIEW-1)."""

    severity: Literal["blocker", "major", "minor"]
    location: str
    description: str
    test: str


class Voided(Strict):
    """The owner's mark on a review that failed through a fault of the lab, not of the code (D-180): ``by`` is ``owner``, ``at`` the time."""

    by: Literal["owner"]
    reason: Prose = Field(max_length=1000)
    at: Time


class Review(Record):
    """Review record (Plan L944-949)."""

    KIND, PREFIX, PATH = "review", "RV", "reviews/{id}.md"
    verdict: Literal["pass", "fail", "not_finished"] = own(
        "A"
    )  # ``not_finished``: only the lab writes it, at a limit or a stale head (Sec. 5.5.1); it fails nothing and :class:`~autoresearch.checkers.SubmitReview` refuses it
    findings: list[ReviewFinding] = own("A", [])
    tests_added: list[str] = own("A", [])
    vouched: list[Commit] = own(
        "A", []
    )  # a pass: the commits of the assignment's ``commits`` (those the trigger needs) that lie in the range and that the reviewer vouches for, besides its head (Q-REVIEW-1)
    tests_run: dict[Literal["passed", "failed"], int] = own(
        "L", {}
    )  # counted by the lab from the reviewer's own ``review_test`` runs (Sec. 5.5.3, item 4)
    commit_range: str = own("L")
    purpose: str = own("L")
    requested_by: Agent | Literal["lab_manager"] = own(
        "L"
    )  # ``lab_manager``: a review the lab started at a trigger (Sec. 5.5.3)
    reviewer: Agent = own("L")
    recheck_of: list[ident("RV")] = own(
        "L", []
    )  # the failed reviews this one rechecks (S1: every unresolved failure below its head)
    voided: Voided | None = own(
        "L", None
    )  # set by the owner's ``void-review`` (D-180): the review stays as written but counts for nothing (:meth:`Checkers.coverage`)

    @model_validator(mode="before")
    @classmethod
    def _legacy_not_finished(cls, data: object) -> object:
        """Read a review the lab wrote before D-186 (verdict ``fail``, one finding "not finished") as ``not_finished``."""
        if isinstance(data, dict) and data.get("verdict") == "fail" and data.get("originator") == "lab_manager" and isinstance(found := data.get("findings"), list) and found and isinstance(found[0], dict) and str(found[0].get("description")).startswith(NOT_FINISHED):  # fmt: skip
            data = {**data, "verdict": "not_finished"}
        return data


class Investigation(Record):
    """Investigation report (Plan L993-999), written lab-side and shown unedited."""

    KIND, PREFIX, PATH = "investigation", "IV", "investigations/{id}.md"
    answers: dict[str, str] = own("A")  # keyed by the seven questions of Plan L993-999
    what_if_runs: list[str] = own("A", [])
    verdict: Literal["adopt", "adopt_narrower", "reject", "not_finished"] = own(
        "A"
    )  # ``not_finished``: only the lab writes it, at a limit (Sec. 5.5.1)
    not_checked: str = own("A", "")
    proposal: str = own("L")
    fault: ident("R") = own("L")
    requested_by: Literal["postdoc"] = own("L", "postdoc")
    owner_only_candidates: int = own(
        "L", 0, ge=0
    )  # distinct candidate ids the study's ``what_if`` calls named (Sec. 5.5.7, item 4)


class Refinement(Strict):
    """A refinement underway."""

    approach: ident("A")
    reason: str


class WaitingChange(Strict):
    """A direction change waiting for the professor."""

    item: str
    recommendation: str


class Period(Strict):
    """A time span."""

    start: Time
    end: Time


class Memo(Record):
    """Memo (Plan L273).

    Each refinement's ``spent`` and each waiting change's ``approval`` (L in the spec) are
    the dicts ``refinements_spent`` and ``waiting_approvals``. ``refinements_ended`` is the lab's list of the
    refinements that ended and that no memo the professor has had yet reports (D-254).
    """

    KIND, PREFIX, PATH = "memo", "MEMO", "memos/{id}.md"
    refinements_underway: list[Refinement] = own("A", [])
    direction_changes_waiting: list[WaitingChange] = own("A", [])
    period: Period = own("L")
    results_table: list[Any] = own("L", [])
    refinements_ended: list[Refinement] = own("L", [])
    refinements_spent: dict[str, int] = own("L", {})
    waiting_approvals: dict[str, ident("AR")] = own("L", {})


class Figure(Strict):
    """A meeting figure request."""

    trials: list[ident("T")]
    measure: str


class Meeting(Record):
    """Meeting record (Plan L522-529). Path: ``meetings/<date>_<id>[_<slug>].md``."""

    KIND, PREFIX, PATH = "meeting", "M", "meetings/{date}_{id}{_slug}.md"
    type: Literal[
        "planning", "result_review", "alert", "refinement", "fault", "key_finding", "general"
    ] = own("A")  # fmt: skip
    problem: ident("P") | None = own("A", None)
    invitees: list[Agent] = own("A", [])
    figures: list[Figure] = own("A", [])
    convener: Agent = own("L")
    professor: Literal["none", "requested", "attending"] = own("L", "none")
    thread_id: str | None = own("L", None)
    position_deadline: Time | None = own("L", None)
    round: int = own("L", 0, ge=0)
    status: Literal["packet", "positions", "critique", "synthesis", "closed"] = own(
        "L", "packet"
    )
    outcome: str | None = own("L", None)
    board: list[dict[str, Any]] = own("L", [])
    about: ident("RP") | None = own(
        "L", None
    )  # the report whose acceptance asked the professor to this meeting (``record_verdict``, ``affects_others``): a retry reuses the request


class Dissent(Strict):
    """A dissent on a ``fault`` request (Plan L984, L1001; spec Sec. 5.5.7, item 1): who wrote it, when, and one to 600 characters."""

    by: Agent
    at: Time
    text: Prose = Field(min_length=1, max_length=600)


class Request(Record):
    """Postdoc request (Plan L410-420)."""

    KIND, PREFIX, PATH = "request", "R", "requests/{id}.md"
    reason: Literal[
        "approach_note", "report_verdict", "blocked", "problem_change", "more_budget",
        "early_kill", "early_success", "overlap", "alert", "fault", "refinement",
    ] = own("A")  # fmt: skip
    problem: ident("P") = own("A")
    fields: dict[str, Any] = own("A", {})  # per reason (Plan L410-420)
    links: list[ident("R")] = own("A", [])
    mark: Literal["warranted", "unwarranted"] | None = own("P", None)
    closing_summary: Prose | None = own(
        "P", None, min_length=1, max_length=600, pattern=ONE_LINE
    )  # what the discussion settled; the postdoc writes it (``FlowTools.reply_request``)
    student: Agent = own("L")
    judged: bool = own("L")
    status: Literal["open", "held", "over_allowance", "answered", "closed"] = own(
        "L", "open"
    )  # ``over_allowance`` (phase 3, D-225): a judged request filed at zero allowance; ``held`` is only the postdoc's hold of a student (D-109)
    round_cap: int = own("L", ge=0)
    extensions: list[Amendment] = own("L", [])
    unresolved: bool = own("L", False)
    thread_id: str | None = own("L", None)
    dissents: list[Dissent] = own(
        "L", []
    )  # ``fault`` requests only (Phase 2, ``FlowTools.reply_request``)


class Digest(Record):
    """Daily digest (Plan L1093-1095). Id and path carry the date.

    The summary of an away period (``Control.set_away``; spec Sec. 10, item 4) is a digest too, with the id ``D-<date>-away-<HHMMSS>`` of the period's start (UTC, to the second), so a repeat rewrites the same record.
    """

    KIND, PREFIX, PATH = "digest", "D", "digests/{id}.md"
    ID_RE = r"D-[0-9]{4}-[0-9]{2}-[0-9]{2}(?:-away-[0-9]{6})?"
    period: Period = own("L")
    facts: dict[str, Any] = own("L")
    memo: ident("MEMO") | None = own("L", None)

    @property
    def away(self) -> bool:
        """Whether this is the summary of an away period, not a day's digest."""
        return "-away-" in self.id


class Handoff(Record):
    """The running handoff note of a problem (spec Sec. 3.3, R5-31; D-050): one per problem, rewritten by each departing student.

    The id is ``HO-<problem id>`` (``HO-P-001``) and the path ``problems/P-001/handoff.md``; the
    notebook's git history keeps every version. ``student`` and ``approach`` are those of the latest update.
    """

    KIND, PREFIX, PATH = "handoff", "HO", "problems/{problem}/handoff.md"
    ID_RE = r"HO-P-[0-9]{3,}"
    learned: list[str] = own("A", [])
    next_ideas: list[str] = own("A", [])
    traps_in_code: list[str] = own("A", [])
    open_items: list[str] = own("A", [])
    student: Agent = own("L")
    approach: ident("A") = own("L")
    problem: ident("P") = own("L")


class Scope(Strict):
    """What an alert holds: project file globs and data paths."""

    paths: list[str] = []
    data: list[str] = []


class Alert(Record):
    """Alert (Plan L1274, L1079). Who raised it is the ``originator``; clearing is a decision."""

    KIND, PREFIX, PATH = "alert", "AL", "alerts/{id}.md"
    scope: Scope = own("A")
    reason: str = own("A")
    main_commit: Commit = own("L")
    professor_words: str | None = QUOTE


class Question(Record):
    """Question to the professor (review R3-2)."""

    KIND, PREFIX, PATH = "question", "Q", "questions/{id}.md"
    text: str = own("A")
    links: list[str] = own("A", [])
    thread_id: str | None = own("L", None)
    status: Literal["open", "answered", "closed"] = own("L", "open")


class Direction(Record):
    """Direction (Phase 3)."""

    KIND, PREFIX, PATH = "direction", "DIR", "directions/{id}.md"
    title: Prose = own("A", min_length=1, max_length=120, pattern=ONE_LINE)
    goal: Prose = own("A", min_length=1, max_length=1000)
    lab_api_idea_id: str | None = own("L", None)
    professor_words: str | None = QUOTE


class Move(Record):
    """The postdoc's proposal that a student move to another problem (phase 3, spec Sec. 5.2 ``propose_move``; R5-29, D-048).

    ``status`` follows the student's answer (``FlowTools.answer_move``). An accept sets the rest: ``left``, the problems the student leaves;
    ``keeps_session``, whether one of them waited on ``to_problem`` at that moment (the owner's one exception to a fresh agent at every
    approach end, Q-PLAN-10 (c)); and ``notes_due``, its approaches on the problems left for which a handoff note is still owed, one note
    for each problem (``FlowTools.write_handoff`` moves them to ``noted``, the approaches a note was written for after this move; an approach
    noted once is never owed again, so a student that moves back and away writes no second note for old work).
    """

    KIND, PREFIX, PATH = "move", "MV", "moves/{id}.md"
    student: Agent = own("A")
    to_problem: ident("P") = own("A")
    reason: Prose = own("A", min_length=1, max_length=600)
    status: Literal["open", "accepted", "declined"] = own("L", "open")
    left: list[ident("P")] = own("L", [])
    keeps_session: bool = own("L", False)
    notes_due: list[ident("A")] = own("L", [])
    noted: list[ident("A")] = own("L", [])


KINDS: dict[str, type[Record]] = {c.KIND: c for c in Record.__subclasses__()}


def tool_input(
    cls: type[Record], owner: str = "A", names: tuple[str, ...] | None = None
) -> type[Strict]:
    """Derive the input model of a tool from the field labels of ``cls`` (spec Sec. 3.3).

    The creating tool takes the ``A`` fields; a postdoc tool takes named ``P`` fields. The
    model refuses every other field, so no tool accepts an ``L`` or ``H`` field.

    Parameters
    ----------
    cls : type of Record
        The stored model.
    owner : str
        The label whose fields the tool may set: ``A`` or ``P``.
    names : tuple of str, optional
        Only these fields (a postdoc tool sets named fields, not every ``P`` field).

    Returns
    -------
    type
        A pydantic model with ``extra="forbid"``.

    Raises
    ------
    ValueError
        If ``owner`` is not ``A`` or ``P``, or a name is not a field of ``cls`` carrying it.
    """
    if owner not in ("A", "P"):  # "" or "L" would hand a tool the lab's own fields
        raise ValueError(f"a tool sets A or P fields, not {owner!r}")
    fields = {
        n: (f.annotation, f)
        for n, f in cls.model_fields.items()
        if owner in f.json_schema_extra["owner"]
    }
    if names is not None and not set(names) <= fields.keys():
        raise ValueError(
            f"{set(names) - fields.keys()} are not {owner} fields of {cls.KIND}"
        )
    chosen = {n: fields[n] for n in (names or fields)}
    return create_model(
        f"{cls.__name__}{owner}Input", __config__=ConfigDict(extra="forbid"), **chosen
    )


# ---------------------------------------------------------------------------------------
# Canonical encoding and hashes (spec Sec. 3.4)
# ---------------------------------------------------------------------------------------


def _check_json_types(obj: object, where: str) -> None:
    """Refuse floats and anything JSON would change on the way (tuples, non-string keys)."""
    if isinstance(obj, dict):
        for key, value in obj.items():
            if not isinstance(key, str):
                raise TypeError(f"{where}: key {key!r} is not a string")
            _check_json_types(value, f"{where}.{key}")
    elif isinstance(obj, list):
        for index, value in enumerate(obj):
            _check_json_types(value, f"{where}[{index}]")
    elif isinstance(obj, float):
        raise TypeError(
            f"{where}: floats are not hashed; use integers (milli-node-hours, seconds)"
        )
    elif obj is not None and not isinstance(obj, str | int):  # bool is an int
        raise TypeError(f"{where}: {type(obj).__name__} is not JSON")


def canonical_sha256(obj: object) -> str:
    """Hash ``obj`` with the one encoding of the interface spec (Sec. 3.4, "Canonical encoding").

    ``sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)``
    ``.encode("utf-8"))``. Used for every hash: an approval request's ``sha256`` and a
    record's ``record_sha256``.

    Parameters
    ----------
    obj : dict, list, str, int, bool or None
        Nested JSON values with string keys.

    Returns
    -------
    str
        64 lower-case hex digits.

    Raises
    ------
    TypeError
        For a float, a tuple, a non-string key or any other non-JSON value.
    """
    _check_json_types(obj, "$")
    encoded = json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def record_sha256(record: Record, body: str) -> str:
    """Hash a record's author fields and body (spec Sec. 3.2, "Approval marks").

    Fields the lab or the postdoc fill later (labels ``L``, ``P``, ``PL``) are not in the
    hash, so they never change it. An author field added after Phase 1 (``late``, :func:`own`) is in it only when set. ``tables`` hold placeholders, so filled numbers are not
    in it either.

    Parameters
    ----------
    record : Record
        The record.
    body : str
        Its body as stored.

    Returns
    -------
    str
        64 hex digits.
    """
    fields = type(record).model_fields
    author = {n for n, f in fields.items() if "A" in f.json_schema_extra["owner"]}
    dumped = record.model_dump(mode="json", include=author)
    for name in [
        n
        for n in dumped
        if fields[n].json_schema_extra.get("late") and dumped[n] is None
    ]:
        del dumped[name]  # a late field that is not set is not in the hash
    return canonical_sha256({"author": dumped, "body": body})


# ---------------------------------------------------------------------------------------
# Markdown files and notebook commits (spec Sec. 3.3, Sec. 9 "Write rules")
# ---------------------------------------------------------------------------------------

_SAFE_PATH = re.compile(r"(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_.-]+\.md")
_COMMIT_LOCK = threading.Lock()  # one commit at a time: git's index admits one writer
# A lab identity for commits; no global git configuration is read (lab_git).
IDENTITY = ("-c", "user.name=autoresearch lab", "-c", "user.email=lab@localhost")


def record_path(record: Record, **path_fields: str) -> str:
    """Return a record's notebook path, relative to the notebook (spec Sec. 3.2).

    Parameters
    ----------
    record : Record
        The record; its ``id``, ``problem`` (if it has one) and ``created_at`` date fill
        the path template.
    **path_fields : str
        ``problem`` for a checkpoint, whose path needs the approach's problem; ``slug`` for
        a meeting (already passed through ``autoresearch.show.slug``).

    Raises
    ------
    ValueError
        If a template field is missing, a slug or problem is malformed, or the path would
        not be plain ``name/name.md`` characters (no ``..``, no absolute path).
    """
    values = {"date": record.created_at[:10], **path_fields}
    for name, value in record.model_dump().items():
        if isinstance(value, str) and values.setdefault(name, value) != value:
            raise ValueError(
                f"path field {name}={values[name]!r} contradicts the record's {value!r}"
            )
    slug = values.get("slug", "")
    if not re.fullmatch(r"[a-z0-9-]{0,60}", slug) or not re.fullmatch(
        r"(?:P-[0-9]{3,})?", values.get("problem", "")
    ):
        raise ValueError(
            f"malformed slug {slug!r} or problem {values.get('problem')!r}"
        )
    try:
        path = record.PATH.format_map({**values, "_slug": f"_{slug}" if slug else ""})
    except KeyError as error:
        raise ValueError(f"{record.KIND} needs the path field {error}") from error
    if "//" in path or not _SAFE_PATH.fullmatch(path) or ".." in path:
        raise ValueError(f"unsafe notebook path {path!r}")
    return path


def next_id(root: Path, cls: type[Record]) -> str:
    """Allocate the next id of a kind: 1 + the largest existing one (spec Sec. 0).

    Parameters
    ----------
    root : pathlib.Path
        The notebook.
    cls : type of Record
        A kind whose ids are counters (not the digest).

    Returns
    -------
    str
        For example ``A-004``, zero-padded to the kind's width.
    """
    if cls.ID_RE is not None:
        raise ValueError(f"{cls.KIND} ids are not counters")
    return next_state_id(
        cls.PREFIX,
        (path.relative_to(root).as_posix() for path in glob_records(root, cls)),
    )


def path_name(cls: type[Record], ident_: str) -> str:
    """Return the part of an id that a record's path carries: the id itself, or, for a kind whose path has no ``{id}``, what follows its prefix.

    A handoff note is named by its problem (``HO-P-001`` is ``problems/P-001/handoff.md``): the one place of this rule,
    for :func:`glob_records` and :func:`read_record`.
    """
    return ident_ if "{id}" in cls.PATH else ident_.removeprefix(f"{cls.PREFIX}-")


def numeric_order(path: Path) -> list[str | int]:
    """Return a sort key that orders the numbers in a path by value, so ``AR-10000`` comes after ``AR-9999`` (a text sort puts it before; ids are zero-padded only to :data:`WIDTH`).

    The one key for every sort of files named by id: :func:`glob_records`, ``Submission.approvals``, ``Submission.open_alerts`` and the graduation report.
    """
    return [
        int(part) if part.isascii() and part.isdigit() else part
        for part in re.split(r"([0-9]+)", path.as_posix())
    ]


def glob_records(
    root: Path, cls: type[Record], ident_: str | None = None
) -> list[Path]:
    """Return the files of a kind in the notebook (all of them, or the one whose id is ``ident_``), sorted.

    The one place that turns a kind's ``PATH`` template into a glob, for :func:`next_id`,
    :func:`find_record` and :func:`list_records`.
    """
    path = cls.PATH.replace("{problem}", path_name(cls, ident_)) if ident_ and "{id}" not in cls.PATH else cls.PATH  # fmt: skip
    pattern = re.sub(r"\{(?:date|problem|_slug)\}", "*", path).replace(
        "{id}", ident_ or f"{cls.PREFIX}-*"
    )
    # A meeting's `M-*{_slug}` would be `**`, which pathlib refuses; a digest's commentary (`D-<date>.commentary.md`) is no record.
    # A meeting's `<date>_M-1000*` also matches M-10000: an id is never followed by a digit.
    return sorted(
        (
            p
            for p in root.glob(re.sub(r"\*+", "*", pattern))
            if not p.name.endswith(".commentary.md")
            and not (ident_ and re.search(rf"{re.escape(ident_)}[0-9]", p.name))
        ),
        key=numeric_order,
    )


def find_record[R: Record](root: Path, cls: type[R], ident_: str) -> tuple[R, str]:
    """Read the record of kind ``cls`` with this id from the notebook, as :func:`read_record` does.

    Raises
    ------
    FileNotFoundError
        If there is none. ``ident_`` is matched as a glob after a check that it is a plain id,
        so ``*`` or ``/`` in an agent's argument finds nothing (nor does ``None``).
    """
    if not isinstance(ident_, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*", ident_):  # a run with no problem (a lab batch) has no id to look up  # fmt: skip
        raise FileNotFoundError(ident_)
    for path in glob_records(root, cls, ident_):
        return read_record(root, path.relative_to(root).as_posix())  # type: ignore[return-value]
    raise FileNotFoundError(f"no {cls.KIND} {ident_}")


_READ_ONCE: contextvars.ContextVar[dict[Any, Any] | None] = contextvars.ContextVar(
    "read_once", default=None
)


@contextlib.contextmanager
def read_once(seed: dict[Any, Any] | None = None) -> Iterator[None]:
    """Within the block, :func:`list_records`, :func:`read_decisions` and ``Submission.score_record`` read each thing once.

    For a page's render under the lab's lock, which writes nothing and which every writer of the lab waits for: the page is one
    moment of the notebook, however many views and tools it asks. Each caller gets a copy. ``seed`` holds what was read before, outside
    the lock (the console's score records, ``(``"score"``, trial)`` keys), so that none is read again under it.
    """
    token = _READ_ONCE.set(dict(seed or {}))
    try:
        yield
    finally:
        _READ_ONCE.reset(token)


def once[K, T](key: K, read: Callable[[], T]) -> T:
    """Return ``read()``, or inside :func:`read_once` what it returned for ``key`` before (a copy)."""
    memo = _READ_ONCE.get()
    if memo is None:
        return read()
    if key not in memo:
        memo[key] = read()
    return copy.deepcopy(memo[key])


def list_records[R: Record](root: Path, cls: type[R]) -> list[R]:
    """Read every record of a kind, in path order (a read of the whole notebook folder; the lab holds hundreds, not millions)."""
    return once(
        (root, cls),
        lambda: [
            read_record(root, p.relative_to(root).as_posix())[0]
            for p in glob_records(root, cls)
        ],
    )  # type: ignore[return-value]


def cited_by(notebook: Path) -> dict[str, list[tuple[str, str]]]:
    """Return, for each id an approach's ``builds_on`` or an intent's ``links`` names, the ``(agent, record id)`` of every citing record.

    The one place that says who cites an idea note, idea card or finding (``LabView.ideas``' ``taken_by``, the graduation report's G5 facts): approaches
    first (``student``), then intents (``author``), each in path order. Every status counts; a caller filters by status and by agent.
    """
    out: dict[str, list[tuple[str, str]]] = {}
    for who, rid, ids in [(a.student, a.id, a.builds_on) for a in list_records(notebook, Approach)] + [(i.author, i.id, i.links) for i in list_records(notebook, Intent)]:  # fmt: skip
        for cited in dict.fromkeys(
            ids
        ):  # a record that names an id twice cites it once
            out.setdefault(cited, []).append((who, rid))
    return out


def next_state_id(prefix: str, names: Iterable[str]) -> str:
    """Return ``<prefix>-<n>`` with ``n`` one more than the largest ``<prefix>-<digits>`` in ``names``.

    The one place that numbers an id (spec Sec. 0: 1 + the largest existing, zero-padded to
    the prefix's width in :data:`WIDTH`, never reused). ``names`` are file or folder names,
    or notebook paths; a prefix inside a longer word (``AR-0001`` for ``R``) is not counted.

    Parameters
    ----------
    prefix : str
        An id prefix of :data:`WIDTH`, such as ``T`` or ``AR``.
    names : iterable of str
        What exists.
    """
    found = [
        int(n)
        for name in names
        for n in re.findall(rf"(?<![A-Za-z]){prefix}-([0-9]+)", name)
    ]
    return f"{prefix}-{max(found, default=0) + 1:0{WIDTH[prefix]}d}"


def notebook_commit(
    root: Path, paths: list[Path], message: str, date: str | None = None
) -> None:
    """Commit exactly these files of the notebook (spec Sec. 9, "Notebook commits").

    ``git -c core.hooksPath=/dev/null add`` then ``commit --only``: other files that are
    written but not yet committed stay out of this commit. A commit with nothing changed is
    skipped. ``lab_git`` also sets ``core.hooksPath=/dev/null`` and ignores the login node's
    git configuration.

    Parameters
    ----------
    root : pathlib.Path
        The notebook, a git repository.
    paths : list of pathlib.Path
        Files inside ``root``.
    message : str
        Commit message (lab-written, never agent text).
    date : str, optional
        The author and committer date of the commit (``2026-12-13T05:00:00Z``); default the wall clock. A decision that
        carries its own time (an ``acceptance`` entry, dated at its release time) is committed with it.

    Raises
    ------
    RuntimeError
        If git fails, for example on a stale ``.git/index.lock`` (:func:`recover_notebook`
        removes one at a cold start).
    """
    rels = [str(p.relative_to(root)) for p in paths]
    with _COMMIT_LOCK:
        lab_git(root, "add", "--", *rels)
        if lab_git(root, "status", "--porcelain", "--", *rels):
            lab_git(
                root, *IDENTITY, "commit", "-q", "--only", "-m", message, "--", *rels,
                env={"GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date} if date else None,
            )  # fmt: skip


def write_record(
    root: Path, record: Record, body: str = "", **path_fields: str
) -> Path:
    """Write a markdown record durably and commit it (spec Sec. 3.3 and Sec. 9).

    The file is ``---``, ``yaml.safe_dump`` of the frontmatter, ``---``, and the body. The
    dump escapes every non-ASCII character (a bidirectional override is written as
    ``\u202e``, never raw), and a multi-line value stays inside its YAML scalar, so no field
    can end the frontmatter. The file is written with ``write_durable`` before the commit;
    a crash between them leaves a record that :func:`recover_notebook` commits.

    Parameters
    ----------
    root : pathlib.Path
        The notebook, a git repository.
    record : Record
        A validated record.
    body : str
        Markdown body whose agent text was built with ``autoresearch.show.show``
        (medium ``notebook``).
    **path_fields : str
        See :func:`record_path`.

    Returns
    -------
    pathlib.Path
        The file's absolute path.
    """
    path = root / record_path(record, **path_fields)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    frontmatter = yaml.safe_dump(record.model_dump(mode="json"), sort_keys=False)
    write_durable(path, f"---\n{frontmatter}---\n{body}")
    notebook_commit(root, [path], f"{record.kind} {record.id}")
    return path


_RECORDS: dict[
    Path, Any
] = {}  # path -> (record, body) of a record file that has not changed (:func:`read_record`)


def validation_text(error: ValidationError) -> str:
    """Return ``loc: msg`` for each error of a pydantic ``ValidationError``, joined by ``"; "``: the text a page or a command may show, without the values pydantic quotes (the lab's own validators can name an id, a verdict or a kind).

    ``str(error)`` quotes each field's ``input_value``, which can be the content of a file the reader may not see (R-VIEW), and pydantic's error has no args.
    """
    return "; ".join(f"{'.'.join(str(p) for p in e['loc']) or 'record'}: {e['msg']}" for e in error.errors())  # fmt: skip


def read_record(root: Path, relative: str) -> tuple[Record, str]:
    """Read and validate a markdown record (spec Sec. 3.3).

    Parameters
    ----------
    root : pathlib.Path
        The notebook.
    relative : str
        The record's path relative to ``root``.

    Returns
    -------
    tuple of (Record, str)
        The validated record and its body (a copy of what is kept while the file is unchanged, :func:`~autoresearch.durable.read_settled`). No code reads state from the body.

    Raises
    ------
    ValueError
        If the file is not valid UTF-8, has no frontmatter, names an unknown ``kind``, has an unknown or
        invalid field, or its ``id`` is not in its path.
    """

    def parse() -> tuple[Record, str]:
        try:  # ``UnicodeDecodeError`` is a ``ValueError`` whose text quotes a byte and a position, which a page would show as if the lab had written it
            text = (root / relative).read_text(encoding="utf-8")
        except UnicodeDecodeError as error:
            raise ValueError(f"{relative}: it is not valid UTF-8") from error
        head, found, body = text.removeprefix("---\n").partition("\n---\n")
        if not text.startswith("---\n") or not found:
            raise ValueError(f"{relative}: no frontmatter between --- lines")
        try:  # a YAML error is no ValueError: the callers that skip a bad record would be stopped by it
            fields = yaml.safe_load(head)
        except yaml.YAMLError as error:
            raise ValueError(f"{relative}: its frontmatter is not YAML ({type(error).__name__})") from error  # fmt: skip
        if not isinstance(fields, dict) or fields.get("kind") not in KINDS:
            raise ValueError(f"{relative}: unknown record kind")
        try:  # pydantic's error has no args and no path: name the file, so a page that refuses says what to repair (and not ``str(error)``, which quotes the file's values)
            record = KINDS[fields["kind"]].model_validate(fields)
        except ValidationError as error:
            raise ValueError(f"{relative}: {validation_text(error)}") from error
        # The id is a whole path part: A-001 is not in .../A-0012.md.
        name = path_name(type(record), record.id)
        if not re.search(rf"(?:^|[/_]){re.escape(name)}[/_.]", relative):
            raise ValueError(f"{relative}: its id is {record.id}")
        return record, body

    return read_settled(_RECORDS, root / relative, root / relative, parse)


def _git_running(root: Path) -> bool:
    """Whether a process of this user runs ``git`` with ``root`` as its folder or argument.

    ``root`` is compared resolved and as given: ``/proc/<pid>/cwd`` is always resolved, and a
    notebook reached through a symbolic link would otherwise never match.
    """
    names = {str(root), str(root.resolve())}
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            argv = (proc / "cmdline").read_bytes().decode(errors="replace").split("\0")
            if Path(argv[0]).name == "git" and (
                names & set(argv)
                or (proc / "cwd").resolve().is_relative_to(root.resolve())
            ):
                return True
        except OSError:  # gone, or another user's process
            continue
    return False


def recover_notebook(root: Path) -> list[str]:
    """Repair the notebook at a cold start (spec Sec. 9, write rules and cold-start step 4).

    1. Make the repository if there is none.
    2. Remove a ``.git/index.lock`` if no ``git`` process runs in the notebook.
    3. Remove temporary files a crash left (``<name>.tmp.<pid>.<thread id>``).
    4. Cut a torn last line off ``decisions.jsonl`` (opening it does that).
    5. Commit every record written but not committed, as "cold-start recovery". This departs
       from Plan L800 ("a half-made commit is discarded"): a record on disk may already have
       been acknowledged.

    Parameters
    ----------
    root : pathlib.Path
        The notebook.

    Returns
    -------
    list of str
        The files committed by step 5.

    Raises
    ------
    RuntimeError
        If the lock is held by a running git process.
    """
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not (root / ".git").exists():
        lab_git(root, "init", "-q", "-b", "main")
    lock = root / ".git" / "index.lock"
    if lock.exists():
        if _git_running(root):
            raise RuntimeError(f"{lock} is held by a running git process")
        lock.unlink()
    for leftover in root.glob("**/*.tmp.[0-9]*"):
        if ".git" not in leftover.parts:
            leftover.unlink()
    JsonlLog(root / "decisions.jsonl").close()
    pending = [
        line[3:]
        for line in lab_git(root, "status", "--porcelain", "-uall").splitlines()
    ]
    if pending:
        lab_git(root, "add", "-A")
        lab_git(root, *IDENTITY, "commit", "-q", "-m", "cold-start recovery")
    return pending


# ---------------------------------------------------------------------------------------
# The decision log (spec Sec. 3.4, "Decision-log entry")
# ---------------------------------------------------------------------------------------

_MARKS = {  # mark -> who may set it, and the field it requires (spec Sec. 3.2)
    "accepted_by_postdoc": ({"postdoc"}, "verdict"),
    "returned_by_postdoc": ({"postdoc"}, "reason"),
    "approved_by_professor": ({"professor", "stand_in"}, None),
    "rejected_by_professor": ({"professor", "stand_in"}, "reason"),
    "sent_back_by_professor": ({"professor", "stand_in"}, "reason"),
}


class Waiting(Strict):
    """The ``value`` of a ``waiting`` decision (target: the problem): what it waits on from now on; empty when it waits on nothing."""

    waits_on: list[WaitsOn] = Field(max_length=10)


_VALUE_MODELS = {
    "budget_allocation": BudgetAllocation,
    "pool_extension": PoolExtension,
    "waiting": Waiting,
    "priority": PriorityOrder,
}
HUMAN = {"professor", "stand_in"}
_BY = {  # decision kinds whose writer the spec names; others are not restricted here
    "digest_read": HUMAN,
    "priority": HUMAN,
    "originator_disowned": HUMAN,
    "alert_cleared": HUMAN | {"postdoc"},
    "acceptance": {"lab_manager"},
    "takeover": {"owner"},
    "review_voided": {"owner"},
    "config_reload": {"owner", "stand_in"},
    "reference_change": {"lab_manager"},
    "refinement_skip": {"postdoc"},
    "problem_move": {
        "lab_manager"
    },  # the lab writes the student's answer (``FlowTools.answer_move``); a student is no ``by``
    "waiting": HUMAN | {"postdoc", "lab_manager"},
    "refinement_reversal": HUMAN,
    "approach_stop": HUMAN,
    "alert_hold": HUMAN,
}
_TAG_VALUES = {  # the keys of the value of the professor's stop and tag decisions: the node-hours (milli) and the number of trials an approach had spent when it stopped (a reversal writes that off; a plain stop only records it), or the trials tagged
    "refinement_reversal": {"node_hours_milli", "trials"},
    "approach_stop": {"node_hours_milli", "trials"},
    "alert_hold": {"trials"},
}


class Decision(Strict):
    """One line of ``notebook/decisions.jsonl``, with the rules of spec Sec. 3.4 and 3.2.

    ``value`` is the approval outcome or the mark name, and for ``acceptance`` exactly
    ``{verdict, rounded_full_score}``. ``verdict`` is the extra field of an
    ``accepted_by_postdoc`` mark; ``reason`` carries a ``sent_back_by_professor`` mark's
    changes.
    """

    seq: int | None = None
    at: Time = Field(default_factory=utc_now)
    kind: Literal[
        "approval", "mark", "direction_decision", "method_disagreement",
        "refinement_reversal", "digest_read", "originator_disowned", "budget_allocation",
        "pool_extension", "allowance_restore", "acceptance", "alert_cleared", "alert_hold",
        "config_reload", "capability_rejected", "takeover", "reference_change", "review_voided",
        "refinement_skip", "approach_stop", "problem_move", "waiting", "priority",
    ]  # fmt: skip
    by: Literal["professor", "stand_in", "postdoc", "lab_manager", "owner"]
    target: Annotated[
        str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")
    ]
    value: str | dict[str, Any] | None = None
    reason: str | None = None
    verdict: Verdict | None = None
    request_sha256: Sha256 | None = None
    record_sha256: Sha256 | None = None

    @model_validator(mode="after")
    def _rules(self) -> "Decision":
        problems = []
        if self.kind == "approval":
            if self.value not in ("approve", "reject", "send_back", "stale"):
                problems.append("approval value is approve, reject, send_back or stale")
            if (self.by == "lab_manager") != (self.value == "stale") or (
                self.by not in HUMAN | {"lab_manager"}
            ):
                problems.append(
                    "only lab_manager writes stale; humans write the others"
                )
            if self.value in ("reject", "send_back") and not self.reason:
                problems.append("reject and send_back need a reason")
        elif self.kind == "mark":
            by, required = _MARKS.get(
                self.value if isinstance(self.value, str) else "", (set(), None)
            )
            if self.by not in by:
                problems.append(f"{self.value!r} is not a mark {self.by} may set")
            if required and not getattr(self, required):
                problems.append(f"{self.value} needs {required}")
        elif self.kind == "acceptance":
            ok = isinstance(self.value, dict) and set(self.value) == {
                "verdict",
                "rounded_full_score",
            }
            if not ok or self.value["verdict"] not in (
                "accepted",
                "rejected",
                "not_judged",
                "adopted",  # a refinement's verdicts (spec Sec. 5.5.4)
                "not_adopted",
            ):
                problems.append(
                    "acceptance value is {verdict, rounded_full_score} only"
                )
        elif (
            self.kind == "reference_change"
        ):  # spec Sec. 3.4: {commit, source: C-id|PR-<n>}, target the problem
            ok = isinstance(self.value, dict) and set(self.value) == {
                "commit",
                "source",
            }
            if not ok or not re.fullmatch(r"[0-9a-f]{40}", str(self.value["commit"])) or not re.fullmatch(r"C-P-[0-9]{3,}-(?:[0-9]{2,}|R[1-9][0-9]*)|PR-[0-9]+", str(self.value["source"])):  # fmt: skip
                problems.append(
                    "reference_change value is {commit, source: C-id or PR-<n>} only"
                )
        elif self.kind == "problem_move" and (
            self.value not in ("accept", "decline") or not self.reason
        ):
            problems.append(
                "problem_move value is accept or decline, and it needs a reason"
            )
        elif self.kind in ("alert_cleared", "refinement_skip") and not self.reason:
            problems.append(f"{self.kind} needs a reason")
        elif (
            self.kind in _TAG_VALUES
        ):  # the professor's tags (phase 3, spec Sec. 3.4, Sec. 4)
            if not isinstance(self.value, dict) or set(self.value) != _TAG_VALUES[self.kind]:  # fmt: skip
                problems.append(f"{self.kind} value is {{{', '.join(sorted(_TAG_VALUES[self.kind]))}}} only")  # fmt: skip
            if not self.reason:
                problems.append(f"{self.kind} needs a reason")
        elif self.kind in _VALUE_MODELS:
            try:  # gate 7 reads these values; a malformed one must never reach the log (WP9b review, open point 4)
                _VALUE_MODELS[self.kind].model_validate(self.value)
            except ValidationError as error:
                problems.append(f"{self.kind} value: {error.errors()[0]['msg']} at {error.errors()[0]['loc']}")  # fmt: skip
        if self.kind in _BY and self.by not in _BY[self.kind]:
            problems.append(f"{self.kind} is not written by {self.by}")
        for name, kind in (("request_sha256", "approval"), ("record_sha256", "mark")):
            if (getattr(self, name) is not None) != (self.kind == kind):
                problems.append(f"{name} belongs on {kind} entries, and they need it")
        if self.verdict and self.value != "accepted_by_postdoc":
            problems.append("verdict belongs on accepted_by_postdoc marks")
        if problems:
            raise ValueError("; ".join(problems))
        return self


def append_decision(log: JsonlLog, **entry: object) -> int:
    """Validate a decision, append it durably, and commit ``decisions.jsonl``.

    Parameters
    ----------
    log : JsonlLog
        ``<notebook>/decisions.jsonl``; the notebook is its folder.
    **entry : Any
        The fields of :class:`Decision` except ``seq``. ``at`` (default now) also dates the commit.

    Returns
    -------
    int
        The entry's ``seq``.
    """
    decision = Decision(**entry)
    seq = log.append(decision.model_dump(exclude_none=True, exclude={"seq"}))
    notebook_commit(
        log.path.parent, [log.path], f"decision {seq} {decision.kind}", entry.get("at")
    )  # a given ``at`` dates the commit too
    return seq


def read_decisions(path: Path) -> list[Decision]:
    """Read and validate every complete line of a decision log (see ``read_jsonl``)."""
    return once(
        path, lambda: [Decision.model_validate(entry) for entry in read_jsonl(path)]
    )


def waits_now(decisions: list[Decision]) -> dict[str, list[dict[str, str]]]:
    """Return what each problem with a ``waiting`` decision waits on now, ``{problem: [{problem, issue}]}``: the value of its newest decision (R5-23).

    The decision log is what the day clock reads, so it is also what a problem record's ``waits_on`` is repaired to (:meth:`~autoresearch.flow_tools.FlowTools.step`).
    """
    return {d.target: d.value["waits_on"] for d in decisions if d.kind == "waiting"}


def waiting_spans(
    decisions: list[Decision], problem: str
) -> list[tuple[datetime, datetime | None]]:
    """Return when ``problem`` waited on others, from its ``waiting`` decisions (R5-23): ``(start, end)`` spans, the last ``end`` None while it waits.

    A decision with a non-empty list starts a span unless one is open; an empty list ends the open one. The one reader of the day clock's
    stopped time (gate 7, :meth:`~autoresearch.submission.Submission.problem_age`) and of the digest's days of waiting.
    """
    spans: list[tuple[datetime, datetime | None]] = []
    for d in decisions:
        if d.kind != "waiting" or d.target != problem:
            continue
        at, waits = datetime.fromisoformat(d.at), bool(d.value["waits_on"])
        if waits and not (spans and spans[-1][1] is None):
            spans.append((at, None))
        elif not waits and spans and spans[-1][1] is None:
            spans[-1] = (spans[-1][0], at)
    return spans


def current_mark(decisions: list[Decision], target: str) -> Decision | None:
    """Return the latest ``mark`` entry of ``target`` (spec Sec. 3.2), or None."""
    marks = [d for d in decisions if d.kind == "mark" and d.target == target]
    return marks[-1] if marks else None


def disowned_items(decisions: list[Decision]) -> set[str]:
    """Return the ids of the items the professor disowned (``originator_disowned`` entries, spec Sec. 3.2): they count as the postdoc's."""
    return {d.target for d in decisions if d.kind == "originator_disowned"}


def reports_awaiting_professor(
    reports: Iterable[Report], decisions: list[Decision]
) -> list[Report]:
    """Return the reports whose latest mark is the postdoc's acceptance: they wait for the professor ("Needs you", the postdoc's ``lab_state``, away mode)."""
    return [
        r
        for r in reports
        if getattr(current_mark(decisions, r.id), "value", None)
        == "accepted_by_postdoc"
    ]


def unread_memos(memos: Iterable[Memo], decisions: list[Decision]) -> list[Memo]:
    """Return the memos after the last one the professor marked read, all of them when none is marked (D-254, D-285).

    ``memos`` must be in the order :func:`list_records` returns (path order, so oldest first, memo ids being zero-padded). A memo is marked
    read only by a ``digest_read`` decision whose target is that memo's id: one that targets a digest, or any id that is no memo's, counts
    for no memo. What the professor has seen is a position in the list, not a time, so a memo written in the same second as the decision,
    or after it, is never hidden by it.
    """
    memos = list(memos)
    read = {d.target for d in decisions if d.kind == "digest_read"}
    return memos[
        1 + max((i for i, m in enumerate(memos) if m.id in read), default=-1) :
    ]


def approach_ends(
    reports: Iterable[Report], decisions: list[Decision]
) -> list[tuple[str, Decision]]:
    """Return every end of an approach as ``(approach id, the deciding decision)``: the one rule of "ended" (D-050, D-283).

    An approach ends in two ways. (1) The professor's current mark on one of its reports is ``rejected_by_professor``, or is
    ``approved_by_professor`` on a report of stage ``close`` (a superseded mark does not count, :func:`current_mark`); the decision is that
    mark. (2) The professor stopped it: a ``approach_stop`` decision, or a ``refinement_reversal`` decision, whose target is the approach;
    it needs no report. The result is a list of pairs because one approach can have two ending reports. The callers are the Stop gate
    (``LabView.stop``), ``flow_status``, the board, ``FlowTools.write_handoff``, ``close_replaced``, ``tag_work``, ``approach_in_progress``,
    ``finish_problem``, the refinement memo, the approach page and ``Submission.summary_due``.
    """
    ends = [(d.target, d) for d in decisions if d.kind in ("approach_stop", "refinement_reversal")]  # fmt: skip
    for r in reports:
        m = current_mark(decisions, r.id)
        if m and (m.value == "rejected_by_professor" or (m.value == "approved_by_professor" and r.stage == "close")):  # fmt: skip
            ends.append((r.approach, m))
    return ends


def finished_problems(
    pairs: Iterable[tuple["ApprovalRequest", Decision | None]],
    decision: str | None = "approve",
) -> set[str]:
    """Return the targets of the ``problem_finished`` requests of ``pairs`` (request, decision or ``None``) whose decision is ``decision`` (D-280).

    The default, ``approve``, is the one rule of "finished": ``Submission.closed_problems`` explains it, and the graduation report counts with it.
    ``None`` selects the requests still open, which ``FlowTools.expire_windows`` reads to hold the window of a note whose problem may be finished.
    """
    return {r.subject.target for r, d in pairs if r.subject.type == "problem_finished" and (d.value if d else None) == decision}  # fmt: skip


# ---------------------------------------------------------------------------------------
# JSON state records (spec Sec. 3.4): the run record and the approval request
# ---------------------------------------------------------------------------------------


class Evaluator(Strict):
    """The evaluator versions of a run."""

    working_commit: Commit
    private_commit: Commit | None
    case_set: str


class ConfigCommits(Strict):
    """The commits of the two configuration repositories a run was made under."""

    lab_yaml: Commit
    site_file: Commit


class Comparison(Strict):
    """``comparison`` of a run record: which round of a refinement's comparison, and which arm."""

    round: int = Field(ge=1)
    arm: Literal["chosen", "reference"]


class RunRecord(Strict):
    """``state/runs/<id>/run.json``: the inputs of one run, written once (spec Sec. 3.4).

    ``template_sha256`` is the SHA-256 of the trial template's settings that can change a score
    (:data:`autoresearch.submission.SCORED_TEMPLATE_KEYS`) as the lab read them, with the working evaluator's path (:meth:`autoresearch.submission.Submission.add_batch`); the console groups on it, not on the private
    repository's commit (Q-UI-16, D-073).

    ``full_eval`` and ``locked_test`` runs take ``H-`` ids, ``planted`` runs ``L-`` ids and
    every other kind ``T-`` ids. The batches of those hidden kinds take ``HB-`` ids, their own
    sequence, so the ``B-`` ids an agent reads (``get_trial``) show nothing of when hidden
    batches were made. Lab-launched kinds have no student, and may have no problem
    or approach (departure: the spec's example is an agent trial).

    ``observed_s`` is the shortest clean run time in seconds that the lab had seen of this commit,
    template and step count when the run was made (:meth:`autoresearch.submission.Submission.observed_s`),
    or ``None`` if it had seen none (and in records written before D-088). The job's requested walltime
    is derived from it, so every later read of that walltime (approval hash, QOS, charge, launch) gives
    the number the run was made with, however the lab's history grows.
    """

    trial: Annotated[str, StringConstraints(pattern=r"^[THL]-[0-9]{6,}$")]
    kind: Literal[
        "agent", "full_eval", "locked_test", "noise", "baseline", "planted", "review_test",
        "skeptic_rerun", "boundary_test",
    ]  # fmt: skip
    batch: ident("B") | ident("HB")
    lab: str
    site: str
    problem: ident("P") | None
    approach: ident("A") | None
    student: Agent | None
    template: str
    overrides: list[str]
    seed: int
    steps: int = Field(ge=1)
    commit: Commit
    branch: str
    pending_capabilities: list[str]
    evaluator: Evaluator
    config_commits: ConfigCommits
    template_sha256: Sha256 | None = (
        None  # None in records written before D-073; the console then keys on ``config_commits.lab_yaml``
    )
    data_sha256: dict[str, Sha256]
    reserved_node_hours: float = Field(ge=0, allow_inf_nan=False)
    observed_s: float | None = Field(None, gt=0, allow_inf_nan=False)
    review_required: bool
    submitted_at: Time
    retry_of: Annotated[str, StringConstraints(pattern=r"^[THL]-[0-9]{6,}$")] | None
    comparison: Comparison | None = (
        None  # from Phase 2: set only on the two batches of a refinement's comparison (spec Sec. 5.5.4)
    )

    @model_validator(mode="after")
    def _id_letter_follows_kind(self) -> "RunRecord":
        letter = {"full_eval": "H", "locked_test": "H", "planted": "L"}.get(
            self.kind, "T"
        )
        if not self.trial.startswith(letter + "-"):
            raise ValueError(f"a {self.kind} run has a {letter}- id, not {self.trial}")
        # A rerun of a failed run has the same letter (spec Sec. 4: a failed hidden candidate
        # seed is rerun as a new hidden run).
        if self.retry_of is not None and not self.retry_of.startswith(letter + "-"):
            raise ValueError(
                f"{self.trial} retries {self.retry_of}: not the same kind of id"
            )
        return self


class Output(Strict):
    """One output file of a trial, read under R-READ."""

    path: str
    sha256: Sha256
    bytes: int = Field(ge=0)


REPORTED_ATTEMPTS = 3  # reads of a finished trial's configuration and outputs before the lab gives up (``RunResult.reported``)


class RunResult(Strict):
    """``state/runs/<id>/result.json``: facts only, no state, rewritten as facts arrive (spec Sec. 3.4).

    ``charge_node_hours`` is the trial's reserved size until the job's accounting arrives
    (``charge_source`` ``reserved``), then its share of the job's charge (``sacct``); both are
    whole milli-node-hours written as node-hours. ``config_reported_sha256`` and ``outputs``
    are read by ``serve`` after the trial's end (``Submission.read_reported``): ``reported`` is ``pending`` until a read has come back
    (``read``: the file may still be absent) and ``unread`` after ``reported_attempts`` reached
    :data:`REPORTED_ATTEMPTS` failed reads (a stall or a file system error), when the lab could not read them.
    """

    server: Literal["visible", "hidden"]
    experiment_label: str | None = None
    slurm_job_id: str | None = None
    started_at: Time | None = None
    finished_at: Time | None = None
    exit_code: int | None = None
    charge_node_hours: float | None = Field(None, ge=0, allow_inf_nan=False)
    charge_source: Literal["reserved", "sacct"] = "reserved"
    config_reported_sha256: Sha256 | None = None
    outputs: list[Output] = []
    reported: Literal["pending", "read", "unread"] = "pending"
    reported_attempts: int = Field(0, ge=0)


class SeedRerun(Strict):
    """A failed hidden seed and the run that repeats it (Sec. 4, "Failed seeds in a candidate")."""

    failed: Annotated[str, StringConstraints(pattern=r"^H-[0-9]{6,}$")]
    retry: Annotated[str, StringConstraints(pattern=r"^H-[0-9]{6,}$")]


class Candidate(Strict):
    """``state/candidates/<P>/C-<P>-<i>.json``: a nominated candidate (spec Sec. 3.4). Lab-only; agents see it through R-VIEW only.

    ``challenger_runs`` and ``best_runs`` (the ``H-`` ids of the two arms) are this package's
    addition: the specification lists ``seed_reruns`` but no field that names the runs. The
    outcome fields stay ``None`` until the acceptance test has run.

    From Phase 2 a candidate is ``kind`` ``candidate`` (id ``C-<P>-<nn>``, with ``number`` and
    ``level``) or ``refinement`` (the baseline's final hidden evaluation: id ``C-<P>-R<k>``, ``number``
    and ``level`` ``None``, no acceptance test, verdict ``adopted`` or ``not_adopted``; spec Sec. 5.5.4).
    """

    id: Annotated[
        str, StringConstraints(pattern=r"^C-P-[0-9]{3,}-(?:[0-9]{2,}|R[1-9][0-9]*)$")
    ]
    kind: Literal["candidate", "refinement"] = "candidate"
    problem: ident("P")
    number: int | None = Field(None, ge=1)
    nominated_at: Time
    level: float | None = Field(None, gt=0, lt=1)
    compared_with: str | None = (
        None  # source of the reference the current-best arm ran: a C-id, ``PR-<n>`` or ``baseline`` (Phase 2)
    )
    gap_flag: bool | None = (
        None  # set at the verdict's release, the one place it is stored (Phase 2; package K writes it)
    )
    commit: Commit
    approach: ident("A")
    trials: list[ident("T")]
    best_trials: list[ident("T")]
    review: Literal["passed", "placeholder"]
    challenger_runs: list[Annotated[str, StringConstraints(pattern=r"^H-[0-9]{6,}$")]]
    best_runs: list[Annotated[str, StringConstraints(pattern=r"^H-[0-9]{6,}$")]]
    seed_reruns: list[SeedRerun] = []
    verdict: (
        Literal["accepted", "rejected", "not_judged", "adopted", "not_adopted"] | None
    ) = None
    not_judged_reason: str | None = None
    statistic: float | None = None
    bound: float | None = None
    test: str | None = None
    rule_commit: Commit | None = None
    rounded_full_score: float | None = (
        None  # the mean log score of the challenger arm, rounded to a multiple of ``acceptance.delta`` (log units, C-11)
    )
    evaluated_at: Time | None = (
        None  # when the lab reached the verdict; the decision is released at the first release time after it
    )
    gap_flag: bool | None = (
        None  # Phase 2, set at the verdict's release: its rounded full score is above ``evaluation.overfit_gap`` log units worse than its working scores (spec Sec. 5.5.2, item 2); the one place the flag is stored
    )
    key_finding: bool | None = (
        None  # Phase 2, set at the verdict's release of an accepted candidate: its rounded full score beats the previous accepted candidate's by more than the key-finding margin (spec Sec. 5.5.8); ``FlowTools.step`` writes the finding
    )

    @model_validator(mode="after")
    def _id_number_and_level_follow_kind(self) -> "Candidate":
        refinement = self.kind == "refinement"
        if refinement != bool(re.fullmatch(r"C-P-[0-9]{3,}-R[1-9][0-9]*", self.id)) or (self.number is None) != refinement or (self.level is None) != refinement:  # fmt: skip
            raise ValueError(f"{self.id}: a candidate has a numeric id, number and level; a refinement has an R id and neither")  # fmt: skip
        if self.verdict is not None and (self.verdict in ("adopted", "not_adopted")) != refinement and self.verdict != "not_judged":  # fmt: skip
            raise ValueError(
                f"{self.id}: verdict {self.verdict} does not fit kind {self.kind}"
            )
        return self

    def effective_runs(self) -> dict[str, list[str]]:
        """Return each arm's runs with every failed run replaced by its rerun: ``{"challenger": [...], "best": [...]}``, the runs whose scores are tested (Sec. 4, "Failed seeds in a candidate")."""
        rerun = {s.failed: s.retry for s in self.seed_reruns}
        return {"challenger": [rerun.get(r, r) for r in self.challenger_runs], "best": [rerun.get(r, r) for r in self.best_runs]}  # fmt: skip


class Assignment(Strict):
    """``state/agents/<checker id>/assignment.json``: what the lab gave one checker to do, the one place it is kept (spec Sec. 5.5.1, item 1).

    The lab writes it once, when it creates the checker; no agent chooses any of it. ``target`` is the audit target
    (a report, a finding or a candidate), the review's ``base..head`` range, or the fault request a study is about;
    ``kind`` says what started it (``report``, ``finding``, ``candidate``, ``nomination``, ``pull_request``,
    ``request``, ``fault``); ``inputs`` are the ids the checker reads (trials, reports, requests).

    ``problem`` and ``detail`` are this class's addition to the specification, which names four keys and has no other
    home for them: the problem whose ``budget.review`` pays for the checker's trials, and what each role needs besides
    (a skeptic's ``commit``; a reviewer's ``purpose``, ``requested_by``, ``recheck_of``, ``diff_lines``, and ``main_commit`` and ``diff_base`` when it merges ``main``; an
    investigator's ``proposal``).
    """

    target: str = Field(min_length=1, max_length=200)
    kind: str = Field(pattern=r"^[a-z_]+$")
    inputs: list[str] = []
    created_at: Time
    problem: ident("P")
    detail: dict[str, Any] = {}


class PullRequest(Strict):
    """``state/pulls/PR-<n>.json``: a pull request the lab opened on GitHub (spec Sec. 5.5.6), never read by an agent; ``<n>`` is GitHub's own number.

    ``head`` is the approach branch's commit that GitHub has for the pull request now (set from GitHub's answer at each poll; the pending branch and the
    references use this one) and ``review`` the passed review that covers it. ``heads`` are every commit it has had or was about to get, oldest first, ``head``
    among them: one is appended before the push, which may fail, and when a poll finds one the record lacks. A rejection covers every one of them
    (:meth:`~autoresearch.pulls.Pulls.blocked`). ``state`` follows GitHub (``open``, then ``merged`` or ``closed``; the lab learns of it by polling or by the
    stand-in's buttons). ``conflict`` is true while ``head`` did not merge cleanly into the pending branch: the pull request stays out of it until the author
    updates it (a new ``head`` clears the flag). ``lifted``: closed, yet ``main`` now holds a head of it (the owner merged it after all), so its rejection no
    longer blocks, and the owner was told. ``closed_by`` is who asked GitHub to close it (the stand-in's button, written before the call): the poll that finds it
    closed names this actor in the decision.
    """

    id: Annotated[str, StringConstraints(pattern=r"^PR-[1-9][0-9]*$")]
    created_at: Time
    approach: ident("A")
    problem: ident("P")
    author: Agent
    head: Commit
    heads: list[Commit] = Field(min_length=1)
    review: (
        ident("RV") | None
    )  # ``None``: the head is covered without a review (an exempt change of a covered commit)
    bug_fix: bool
    finding: ident("F") | None
    state: Literal["open", "merged", "closed"] = "open"
    conflict: bool = False
    lifted: bool = False
    closed_by: Literal["stand_in", "owner", "lab_manager"] | None = None


class PullIntent(Strict):
    """``state/pulls/intent-<A-id>.json``: what the lab means to push for an approach's pull request, written *before* the push (spec Sec. 5.5.6; D-143).

    A crash after the push and before the record leaves a pull request on GitHub that the lab did not write down: the poll takes it up from this file
    (when ``head`` is the pull request's head), so its ``finding`` (a bug fix has one) comes from the lab and never from the text on GitHub.
    """

    head: Commit
    finding: ident("F") | None


class WhatIfJob(Strict):
    """``state/what_if/<id>/job.json``: a patched or re-scored scoring job of spec Sec. 5.5.7, one of the lab's, never read by an agent.

    ``WI-<n>`` is an investigator's ``what_if(patch: true)``: the saved outputs of visible trials (``trials``, ``T-`` ids) scored
    with the fault report's patch (``patch_sha256``) and no hidden mount, for the investigator ``study``. ``HW-<n>`` is one hidden run
    (``trials`` holds its one ``H-`` id) scored with the private evaluator of ``private_commit`` over the public evaluator, patched
    (``patch_sha256``, approved by the ``hidden_patch_run`` request ``approval``) or, with no patch, re-scored under the owner's newer
    evaluator after an approved change (``approval`` is that change). ``working_commit`` is the public evaluator's commit the job stages from: the
    one the owner approved (an ``HW-`` patch) or the lab's at the time the job was made, never the lab's current one. Each unit's score record is
    ``<id>/<trial id>/<version>.json``.
    """

    id: Annotated[str, StringConstraints(pattern=r"^(?:WI-[0-9]{4,}|HW-[0-9]{6,})$")]
    created_at: Time
    problem: ident("P")
    trials: list[Annotated[str, StringConstraints(pattern=r"^[TH]-[0-9]{6,}$")]] = (
        Field(min_length=1)
    )
    patch_sha256: Sha256 | None
    working_commit: Commit
    study: Agent | None = None
    approval: ident("AR") | None = None
    private_commit: Commit | None = None

    @model_validator(mode="after")
    def _fields_follow_the_kind(self) -> "WhatIfJob":
        hidden = self.id.startswith("HW-")
        if hidden == (self.private_commit is None) or hidden != (self.approval is not None) or (not hidden and (self.patch_sha256 is None or self.study is None)) or (hidden and len(self.trials) != 1):  # fmt: skip
            raise ValueError(f"{self.id}: a WI job has a patch and a study; an HW job has one hidden run, an approval and a private commit")  # fmt: skip
        if hidden != all(t.startswith("H-") for t in self.trials):
            raise ValueError(
                f"{self.id}: a WI job names T- runs and an HW job an H- run"
            )
        return self


# In ``state/agents/<checker id>/``: a ``submit_trial`` of the checker was refused with ``budget_review`` (``{problem, need_milli}``); the lab
# resumes the checker once ``budget.review`` has room (``Checkers.step``, spec Sec. 5.5.1, item 3).
BUDGET_NEEDED = "budget_needed"
# The words of a record the lab wrote when a checker reached its limit (spec Sec. 5.5.1, item 3): an audit's ``method_vs_code`` and a review's
# one finding start with them (a review's verdict is ``not_finished``; one the lab wrote before D-186 is read as such, ``Review._legacy_not_finished``).
NOT_FINISHED = "not finished"

# Section 3.4, "Approval request subjects": the keys of `change` for each type, by the kind of
# target. A gate-9 batch is built by `batch_change`, the one place that sorts it.
_TRIAL_KEYS = {
    "template",
    "overrides",
    "seed",
    "steps",
    "commit",
    "nodes",
    "gpus",
    "walltime_s",
}
_CHANGE_KEYS = {
    ("large_compute", "approach"): {"trials", "reserved_milli"},
    ("large_compute", "agent"): {"problem", "node_hours_milli", "trials"},
    ("beyond_ceiling", "problem"): {"node_hours_milli", "trials", "days"},
    ("round_extension", "any"): {"added_rounds"},
    ("problem_finished", "problem"): {
        "reports"
    },  # D-279: the reports that ended an approach of the problem
    ("evaluation_change", "any"): {"proposal"},
    ("criteria_change", "any"): {"proposal"},
    ("ranking_change", "any"): {"proposal"},
    ("hidden_patch_run", "any"): {
        "problem",
        "patch_sha256",
        "working_commit",
        "evaluator_tree",
    },
}
# From Phase 2 a change request filed by ``propose_change`` (spec Sec. 5.5.7, item 1) also names its study and whether it was withdrawn;
# ``parameters`` is the JSON text of the proposal's parameters, because the canonical encoding admits no float (``canonical_sha256``).
STUDY_KEYS = {"proposal", "parameters", "study", "withdrawn"}
EVALUATION_CHANGES = ("evaluation_change", "criteria_change", "ranking_change")


class Subject(Strict):
    """What an approval request asks for: ``{type, target, base, change}`` (spec Sec. 3.4).

    ``base`` pins the state the request was made against (a record's ``record_sha256``);
    ``change`` is what would be done. Neither holds a running total or a float.
    """

    type: Literal[
        "large_compute", "beyond_ceiling", "direction_change", "evaluation_change",
        "criteria_change", "ranking_change", "hidden_patch_run", "round_extension", "problem_finished",
    ]  # fmt: skip
    target: Annotated[
        str, StringConstraints(pattern=rf"^(?:[A-Z]+-[0-9]+|{AGENT_RE})$")
    ]
    base: Sha256
    change: dict[str, Any]

    @property
    def hidden(self) -> bool:
        """Whether the request concerns hidden cases: its ``approval.needed`` is class ``hidden`` and no agent but its own investigator, and not the stand-in, may see it (spec Sec. 8)."""
        return self.type == "hidden_patch_run"

    @property
    def studied(self) -> bool:
        """Whether an investigation goes with the request (a proposal of ``propose_change``, or a ``hidden_patch_run``): the owner's page then has an owner-only section."""
        return self.hidden or "study" in self.change

    @model_validator(mode="after")
    def _change_has_the_keys_of_its_type(self) -> "Subject":
        kind = next(
            (k for k, r in (("approach", r"A-[0-9]+"), ("problem", r"P-[0-9]+"), ("agent", AGENT_RE))
             if re.fullmatch(r, self.target)),
            "any",
        )  # fmt: skip
        wanted = _CHANGE_KEYS.get((self.type, kind)) or _CHANGE_KEYS.get(
            (self.type, "any")
        )
        if self.type == "direction_change":
            wanted = set(self.change)  # the proposed fields: any, but not none
            if not wanted:
                raise ValueError("a direction_change proposes at least one field")
        if self.type == "beyond_ceiling" and "review_node_hours_milli" in self.change:
            wanted = (wanted or set()) | {
                "review_node_hours_milli"
            }  # Phase 2: more ``budget.review`` (``extend_pool``, spec Sec. 5.5.1)
        if self.type in EVALUATION_CHANGES and "study" in self.change:
            wanted = STUDY_KEYS
        if wanted is None or set(self.change) != wanted:
            raise ValueError(
                f"{self.type} on a {kind} target needs change keys {wanted}"
            )
        canonical_sha256(self.change)  # no floats, no non-JSON values
        return self


def batch_change(trials: list[dict[str, Any]], reserved_milli: int) -> dict[str, Any]:
    """Build the ``change`` of a gate-9 ``large_compute`` request (spec Sec. 3.4 table).

    The batch's stable inputs, with the trials sorted by their canonical encoding, so a
    cancelled and resubmitted batch with the same inputs gives the same hash whatever its
    trial ids.

    Parameters
    ----------
    trials : list of dict
        Per trial ``{template, overrides, seed, steps, commit, nodes, gpus, walltime_s}``.
    reserved_milli : int
        The batch's reserved size in milli-node-hours.

    Raises
    ------
    ValueError
        If a trial lacks or adds a key.
    """
    for trial in trials:
        if set(trial) != _TRIAL_KEYS:
            raise ValueError(f"a trial needs exactly the keys {sorted(_TRIAL_KEYS)}")
    ordered = sorted(trials, key=lambda t: json.dumps(t, sort_keys=True))
    return {"trials": ordered, "reserved_milli": reserved_milli}


class ApprovalRequest(Strict):
    """``state/approvals/AR-<n>.json``, written once by ``serve`` (spec Sec. 3.4).

    The spec lists ``type`` and ``target`` beside ``subject``, which holds both; they are not
    stored twice (read ``subject.type`` and ``subject.target``). ``note`` is agent text,
    never hashed, and shown only through ``autoresearch.show``.
    """

    id: ident("AR")
    requested_by: Agent | Literal["lab_manager"]
    created_at: Time
    subject: Subject
    sha256: Sha256
    note: str

    @classmethod
    def issue(cls, **fields: object) -> "ApprovalRequest":
        """Build a request, computing ``sha256`` from its ``subject`` (a ``Subject``)."""
        return cls(
            sha256=canonical_sha256(fields["subject"].model_dump(mode="json")), **fields
        )

    @model_validator(mode="after")
    def _sha256_matches_subject(self) -> "ApprovalRequest":
        if self.sha256 != canonical_sha256(self.subject.model_dump(mode="json")):
            raise ValueError("sha256 is not the hash of the subject")
        return self


def write_state_json(path: Path, model: Strict, *, overwrite: bool = False) -> None:
    """Write a JSON state record durably (spec Sec. 9, write rules): once, unless ``overwrite`` (a candidate record is rewritten as its runs end).

    Raises
    ------
    FileExistsError
        If the file exists and ``overwrite`` is false.
    """
    if path.exists() and not overwrite:
        raise FileExistsError(f"{path} is written once")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_durable(path, model.model_dump_json(indent=2) + "\n")


def read_state_json[M: Strict](path: Path, model: type[M]) -> M:
    """Read a JSON state record and validate it (unknown fields, truncation and NaN fail)."""
    return model.model_validate_json(path.read_bytes())


PAUSE_CAUSES = (
    "usage",
    "command",
    "stalled",
)  # ``PauseRecord.cause``; a ``reason`` that is none of them (``owner_pause``, ``security``) is a ``command``


class PauseRecord(BaseModel):
    """``state/pause.json``: the whole lab is paused or stopped (absent otherwise).

    ``trigger`` is the reading that caused a usage pause: ``{"agent", "window", "percent"}``. ``reason`` is the ``stop_reason`` the
    lab-wide command gave every agent (``None``: the ``cause``, or ``owner_pause`` for a ``command``); with the cause it says how an agent
    that runs through the pause is ended again (:attr:`ends_as`), so a restart of ``serve`` does not forget it. ``resumed`` are the agents
    the owner's ``resume <agent>`` brought back during this pause; they may run through it.
    """

    model_config = ConfigDict(extra="forbid", strict=True)
    cause: Literal[*PAUSE_CAUSES]
    since: Time
    hold_queue: bool
    trigger: dict[str, Any] | None = None
    reason: str | None = None
    resumed: list[str] = []

    @property
    def ends_as(self) -> tuple[str, str]:
        """``(state, stop_reason)`` the lab-wide command gave every agent: ``stopped`` for the owner's ``stop`` (``owner_stop``), ``paused`` for any other.

        A record written before ``reason`` existed (``cause`` ``command``, no ``reason``) cannot say whether it was a ``stop`` or a ``pause``: the earlier
        code wrote the same fields for both. It reads as ``paused``/``owner_pause``, which a lab-wide ``resume`` starts as well as a ``stopped`` agent.
        """
        reason = self.reason or (
            "owner_pause" if self.cause == "command" else self.cause
        )
        return ("stopped" if reason == "owner_stop" else "paused", reason)


def pause_holds(state: Path, agent: str) -> bool:
    """Whether a lab-wide pause or stop is in force and the owner has not resumed ``agent`` by name since it began (``PauseRecord.resumed``).

    The one rule of "may this agent start now?" against a pause: ``Control.held_by_pause`` (every start of the control) and
    :meth:`Sessions.start_in_order` (the cold start) both ask it, so an agent the owner resumed comes back from a restart too.

    Raises
    ------
    ValueError
        If ``state/pause.json`` cannot be read (see :func:`read_pause`).
    """
    pause = read_pause(state)
    return pause is not None and agent not in pause.resumed


def read_pause(state: Path) -> PauseRecord | None:
    """Return ``state/pause.json``, or ``None`` if the lab is not paused as a whole.

    The one reader of "is the lab paused?"; :func:`pause_holds` is the one rule about one agent.

    Raises
    ------
    ValueError
        If the file exists but is not a valid record, or cannot be read at all (any other ``OSError``): the callers hold one rule for both.
    """
    try:
        return PauseRecord.model_validate_json(
            (state / "pause.json").read_bytes()[:65536]
        )
    except FileNotFoundError:
        return None
    except OSError as error:
        raise ValueError(f"{state / 'pause.json'} cannot be read: {error}") from error
