"""The role pack (``roles/``): each prompt exists, names only tools its role has, and holds no private name.

The tool names come from the code, not from this test: the tools of every tool class are listed and each
tool carries the roles that may call it (``lab_tools.Tool.roles``). The stand-in is not a lab agent, so it has
no tools and its prompt must name none.
"""

import re
from pathlib import Path

import pytest
from autoresearch.agent import LAB_ACT_TOOLS, LAB_READ_RECORD_TOOLS
from autoresearch.checkers import ANSWER_KEYS, Checkers
from autoresearch.flow_tools import PROFESSORS
from autoresearch.investigator import Investigator
from autoresearch.lab_tools import CODES
from autoresearch.lab_view import CANDIDATE_STATUS
from autoresearch.library import Library
from autoresearch.meetings import Meetings
from autoresearch.pulls import Pulls
from autoresearch.records import _MARKS, RunRecord

from helpers import PROXY_AGENTS, SUBMISSION_LAB, make_phase1

ROLES = Path(__file__).parents[1] / "roles"
# One word, lower case, joined by underscores, in backticks: how a prompt names a tool, an argument or a value.
SNAKE = re.compile(r"`([a-z][a-z0-9]*(?:_[a-z0-9]+)+)`")
# The patterns of the private names that must never reach this public repository.
PRIVATE = re.compile(
    r"m4[0-9]{3}|login[0-9]|nid[0-9]|@|(?:[0-9]{1,3}\.){3}[0-9]{1,3}",
    re.I,
)


def schema_words(model: type) -> set[str]:
    """Return every property name and every enum value in a tool's input schema (arguments and the values they take)."""
    words: set[str] = set()

    def walk(node: object) -> None:
        if isinstance(node, dict):
            words.update(node.get("properties", {}))
            words.update(v for v in node.get("enum", []) if isinstance(v, str))
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(model.model_json_schema())
    return words


@pytest.fixture(scope="module")
def lab(tmp_path_factory):
    return make_phase1(tmp_path_factory.mktemp("roles"))


@pytest.fixture(scope="module")
def tools(lab, tmp_path_factory):
    """All lab tools of the code, as built by ``serve`` (``lab_manager._lab_tools``); the submission's and the checkers' are those of phase 2, which offers them to the checker roles."""
    two = make_phase1(
        tmp_path_factory.mktemp("roles2"),
        lab_changes={
            "lab": {**SUBMISSION_LAB["lab"], "phase": 2},
            "github": {"repo": "owner/test-lab", "token_file": "secrets/github_token"},
        },
    )
    (two.private / "secrets").mkdir(mode=0o700, exist_ok=True)
    (two.private / "secrets" / "github_token").write_text("fake\n")
    (two.private / "secrets" / "github_token").chmod(0o600)
    checkers = Checkers(two.sub, two.tools, None)
    return [
        *two.sub.tools(),
        *lab.tools.tools(),
        *lab.view.tools(),
        *lab.flow.tools(),
        *checkers.tools(),
        *Investigator(lab.flow, checkers).tools(),
        *Meetings(lab.flow, checkers).tools(),
        *Pulls(two.sub, two.tools).tools(),
        *Library(
            tmp_path_factory.mktemp("library"), None
        ).tools(),  # the four library tools, as ``Submission.library`` builds them
    ]


@pytest.mark.parametrize(
    "role", ["postdoc", "student", "standin", "skeptic", "reviewer", "investigator"]
)
def test_role_file(role, tools, lab):
    text = (ROLES / f"{role}.md").read_text()
    assert text.strip(), f"roles/{role}.md is empty"
    assert not PRIVATE.search(text), (
        f"private name in roles/{role}.md: {PRIVATE.search(text)[0]!r}"
    )
    own = {t.name for t in tools if role in t.roles}
    every_tool = {t.name for t in tools}
    words = (
        set().union(*(schema_words(t.model) for t in tools))
        | set(CANDIDATE_STATUS)
        | set(ANSWER_KEYS)
        | CODES
        | set(RunRecord.model_fields)
        | set(_MARKS)
        | PROFESSORS  # the originators that lock an item (`stand_in`)
        | {
            "against_noise_runs",
            "boundary_rate",
            "proposed_rate_at_current_delta",
            "untestable_pairs",
            "not_computed",
            "main_commit",
            "diff_base",
            "fetch_diff_base",  # the keys of a reviewer's assignment that merges main (D-179; ``Checkers.assignment_view``)
            "direction_change",
            "problem_finished",  # an approval type (D-279): `finish_problem` files it
            "waiting_for",
            "over_allowance",
            "owes_position",
            "postdoc_in_session",  # phase 3: the key that a student's answers and ``lab_state`` carry while the professor has the postdoc's terminal (``LabView.in_session``)
            "professor_priorities",  # phase 3: a key of the postdoc's ``lab_state``, which this phase 1 lab does not show (``LabView.priorities``)
            "allowance_left",  # phase 3: an approval type, a held trial's reason, a request status, a key of ``lab_state``'s ``meetings`` and the answer key of ``request_postdoc`` (D-224, D-225, D-226, D-237)
        }
    )  # the keys of ``what_if``'s answer, the statuses a candidate shows, such as `not_judged`, the investigator's seven answer keys, the refusal codes (spec Sec. 5.1), the fields of a run record, such as `pending_capabilities`, and the marks of the decision log, such as `rejected_by_professor`
    # and the keys of the role's own ``lab_state``, such as the postdoc's `waiting_for_share` (D-110)
    agent = {"postdoc": PROXY_AGENTS["postdoc"], "student": lab.agent}.get(role)
    words |= set(lab.call(agent, "lab_state")) if agent else set()
    named = set(SNAKE.findall(text))
    assert not (named & every_tool) - own, (
        f"roles/{role}.md names tools its role lacks: {sorted((named & every_tool) - own)}"
    )
    assert not named - every_tool - words, (
        f"roles/{role}.md names something that is neither a tool nor an argument: {sorted(named - every_tool - words)}"
    )


def test_every_lab_tool_is_classified_for_the_safety_check(tools):
    """D-193: each tool of the code is in exactly one of ``LAB_READ_RECORD_TOOLS`` (skips the classifier) and ``LAB_ACT_TOOLS``; each name there is a real tool."""
    names = {t.name for t in tools}
    assert not LAB_READ_RECORD_TOOLS & LAB_ACT_TOOLS, (
        f"in both lists: {sorted(LAB_READ_RECORD_TOOLS & LAB_ACT_TOOLS)}"
    )
    assert not names - LAB_READ_RECORD_TOOLS - LAB_ACT_TOOLS, f"tools in neither list of agent.py (classify them): {sorted(names - LAB_READ_RECORD_TOOLS - LAB_ACT_TOOLS)}"  # fmt: skip
    assert not (LAB_READ_RECORD_TOOLS | LAB_ACT_TOOLS) - names, f"names that are no tool: {sorted((LAB_READ_RECORD_TOOLS | LAB_ACT_TOOLS) - names)}"  # fmt: skip


def test_the_roles_say_how_each_agent_waits():
    """D-078: a student waits for a trial with the experiment's label; the postdoc has none and is woken by the lab."""
    student, postdoc = ((ROLES / f"{r}.md").read_text() for r in ("student", "postdoc"))
    assert "the-lab wait <label>" in student and "result.experiment_label" in student
    assert "`[lab]` message" in postdoc and "Do not run `the-lab wait`" in postdoc


def test_the_rules_each_role_must_carry():
    """The rules of ``docs/notes/plans/role_pack.md`` and the spec's role-prompt duties, as phrases in the files."""
    must = {
        "postdoc": ["lab_state", "the-lab wait", "git show", "placeholder", "wind down", "Stop"],
        "student": ["lab_state", "the-lab wait", "git show", "placeholder", "wind down", "Stop", "nominate_candidate",
                    "request_postdoc", "handoff note", "tricks", "traps",
                    "the reviewer does not see your approach note"],  # the last: D-206
        "standin": ["/run/lab/standin/console.sock", "/run/lab/standin/postdoc.sock", "/lab/inbox", "experience_reports",
                    "hidden"],
    }  # fmt: skip
    for role, phrases in must.items():
        text = (ROLES / f"{role}.md").read_text()
        assert not [p for p in phrases if p not in text], (
            f"roles/{role}.md lacks {[p for p in phrases if p not in text]}"
        )


def test_the_roles_carry_the_duplicate_duty_of_d204():
    """D-204: a student reads the ``active`` lists and opens an overlap request before its first trial; the postdoc settles a duplicate that an ``addresses`` notice shows (line breaks ignored)."""
    student, postdoc = (
        " ".join((ROLES / f"{r}.md").read_text().split())
        for r in ("student", "postdoc")
    )
    assert (
        "`active` lists" in student
        and "`request_postdoc` with reason `overlap` before your first trial" in student
    )
    assert "An `addresses` answer alone is not an overlap" in student
    assert (
        "When an `addresses` notice shows that a student's intent repeats work that another student has active, settle who continues"
        in postdoc
    )


def test_the_checker_roles_carry_their_rules():
    """The spec's role-file duties (Sec. 5.5.1, item 6) and the coordinator's rule for the skeptic, as phrases (line breaks ignored)."""
    must = {
        "skeptic": ["lab_state", "write_audit", "letter-prefixed digit runs such as `x093`", "possible numbers", "wound_down", "compute_compared", "A win that rests on more compute is not a win"],  # D-210
        "reviewer": ["submit_review", "name a class or function", "default leaves it off", "undocumented trick", "tests that run, not opinions", "changes what every run does"],  # the last: D-206
        "investigator": [
            "postdoc and the students may be trying to reward hack, or to game the lab's structure so that false or inaccurate results are accepted, "
            "and you must consider whether the proposed change would allow that",
            "submit_investigation", *ANSWER_KEYS,
        ],
    }  # fmt: skip
    for role, phrases in must.items():
        text = " ".join((ROLES / f"{role}.md").read_text().split())
        assert not [p for p in phrases if p not in text], (
            f"roles/{role}.md lacks {[p for p in phrases if p not in text]}"
        )


def test_the_roles_name_every_phase_3_tool_of_their_role(tools):
    """Plan Sec. 4.2, ROLE: each tool that ``lab.phase`` 3 adds for a role is named in that role's file (names only).

    That a named tool exists, belongs to the role and has the arguments the text names is ``test_role_file``; the calls themselves are rehearsed by
    the scripted Phase 3 rehearsal (package Z3) and the tests of each tool.
    """
    for role in ("postdoc", "student", "skeptic"):
        text = (ROLES / f"{role}.md").read_text()
        missing = sorted(
            t.name
            for t in tools
            if t.phase >= 3 and role in t.roles and f"`{t.name}`" not in text
        )
        assert not missing, f"roles/{role}.md does not name the phase 3 tools {missing}"


def test_the_roles_carry_the_phase_3_duties():
    """Plan Sec. 6.2 and 6.4 (P3-RF, P3-DC, P3-CAP, P3-AL, P3-MT, P3-AW): what each agent must do for a row, as phrases (line breaks ignored)."""
    must = {
        "postdoc": [
            "`amend_item`", "A student's `problem_change` request is a listed reason, so file it",  # P3-DC
            "pass the sentence he typed to you as `professor_words`",  # P3-DC: only the professor's items are locked
            "ask nobody before one starts or while it runs",  # P3-RF, P3-CAP: no approval for a refinement
            "`write_memo`", "`latest_digest`",  # P3-RF: the next digest lists the refinement
            "`call_meeting` with `type` `planning`", "`request_professor_meeting`", "`write_synthesis`",  # P3-MT
            "`raise_alert`", "`clear_alert`", "Act at once and check first",  # P3-AL
            "`restore_allowance`", "`extend_reason`", "`over_allowance`",  # Q: the allowance and the round cap
            "`skip_refinement`", "`refines`", "`ablates`",
            "Whatever other rows also match", "its record's originator is not `professor` or `stand_in`",  # P3-DC: row 1 and 2 go through `amend_item`; an unlocked professor's item is row 6
            "every student whose work bears on the question", "with the `type`",  # the postdoc may invite any student; ``request_professor_meeting`` needs a type
        ],
        "student": [
            "`waiting_for` of `direction_change`", "do not cancel it, resubmit it or work around it",  # P3-DC-b
            "`request_postdoc` with reason `alert`", "`wrong` names the file",  # P3-AL
            "`submit_position`", "`owes_position`",  # P3-MT
            "`budget_refinement`", "`comparison` true", "`refines`", "`ablates`",  # P3-CAP
        ],
        "standin": ["not listed there but reaches you by ping and on `/meetings`", "Alerts section of \"Needs you\"", "`direction_change`", "`/meetings/<id>`", '"decide" form', '"Away mode" form', '"reverse" form', '"mark as wrong" form', "`POST /send`"],  # P3-DC-c, P3-MT, P3-AW; D-278
        "skeptic": ["`submit_critique`", "`assignment.kind` `meeting`"],  # P3-MT
    }  # fmt: skip
    for role, phrases in must.items():
        text = " ".join((ROLES / f"{role}.md").read_text().split())
        assert not [p for p in phrases if p not in text], (
            f"roles/{role}.md lacks {[p for p in phrases if p not in text]}"
        )


def test_tools_that_start_a_skeptic_or_bind_other_agents_stay_reviewed():
    """D-193: ``call_meeting`` makes every invitee owe a position and starts a skeptic, and ``write_synthesis`` with ``close`` false opens another round and assigns action items: both stay under the classifier."""
    assert {"call_meeting", "write_synthesis"} <= LAB_ACT_TOOLS


def test_the_postdoc_is_not_told_to_restrict_its_invitees_or_that_needs_you_lists_meetings():
    """``Meetings.call_meeting`` lets the postdoc invite any student; ``Console.needs`` holds no meeting request (they come by ping and on ``/meetings``)."""
    postdoc, standin = (
        " ".join((ROLES / f"{r}.md").read_text().split())
        for r in ("postdoc", "standin")
    )
    assert "invitees must be on the problem" not in postdoc
    assert "the requests for a live meeting (step 7)" not in standin
