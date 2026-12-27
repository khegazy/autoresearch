"""The board of Phase 2 (package A): intents, the pre-flight, the duplicate check, idea-note comments, summary acknowledgement.

Every tool is called through the real handler of ``helpers.make_phase1``, as the proxy would. The lab is at ``lab.phase`` 2
unless a test says otherwise; ``student1-g1`` has the approach A-001 on P-001 (``pinn``, ``loss``, ``none``), ``student2-g1``
has a share of P-001 and of P-002.
"""

from __future__ import annotations

import asyncio

import pytest
from autoresearch.digest import DigestState, build_digest
from autoresearch.durable import read_jsonl
from autoresearch.flow_tools import (
    FIELDS,
    MATCH_LIMIT,
    MATCH_THRESHOLD,
    FlowTools,
    overlap,
    words,
)
from autoresearch.pings import addressed_to
from autoresearch.records import (
    Approach,
    Finding,
    IdeaCard,
    IdeaNote,
    Intent,
    Problem,
    Report,
    append_decision,
    find_record,
    list_records,
    read_record,
    write_record,
)

from helpers import PROXY_AGENTS, SUBMISSION_LAB, make_agent, make_phase1

POSTDOC = PROXY_AGENTS["postdoc"]
PEER = make_agent("student2-g1")
NOW = "2026-12-14T10:00:00Z"
SAME = {
    "text": "learn the boundary term of the loss",
    "method_family": "pinn",
    "component_changed": "loss",
    "data_used": "none",
}
OTHER = {"text": "a sine activation", "method_family": "activation function", "component_changed": "hidden activation", "data_used": "mesh points"}  # fmt: skip
PHASE2 = {"lab": {**SUBMISSION_LAB["lab"], "phase": 2}}


def lab2(tmp_path, **kwargs):
    """A phase 2 lab with a second problem P-002 and ``student2-g1`` working on both problems."""
    lab = make_phase1(tmp_path, lab_changes=PHASE2, **kwargs)
    write_record(lab.notebook, Problem(id="P-002", originator="professor", created_at=NOW, question="what is q2", success_test="s", baseline="b", site="test"))  # fmt: skip
    for problem in ("P-001", "P-002"):
        append_decision(lab.decisions, kind="budget_allocation", by="postdoc", target="student2-g1", value={"problem": problem, "node_hours_milli": 5000, "trials": 50})  # fmt: skip
    return lab


def intent(lab, agent=None, problem="P-001", **change):
    return lab.call(
        agent or lab.agent,
        "post_intent",
        **{"problem": problem, "links": [], **SAME, **change},
    )


def refused(lab, agent, tool, code, **arguments):
    got = lab.call(agent, tool, **arguments)
    assert got["ok"] is False and got["code"] == code, got
    return got["reason"]


def answers(posted, answer="unrelated", problem_answer="unrelated"):
    """The answers that complete the pre-flight in ``posted`` (the result of ``post_intent``): one ``answer`` per match, one ``problem_answer`` per problem."""
    return {
        "intent": posted["intent"],
        "answers": {m["id"]: {"answer": answer, "reason": "r"} for m in posted["matches"]},
        "other_problems": {p["problem"]: {"answer": problem_answer, "reason": "r"} for p in posted["other_problems"]},
    }  # fmt: skip


def notices(lab, agent):
    """The ``intent.notice`` events addressed to ``agent``: ``(summary, text)``."""
    return [(e["summary"], e["data"]["text"]) for e in read_jsonl(lab.events.path) if e["event"] == "intent.notice" and agent.lab_id in addressed_to(e["data"])]  # fmt: skip


def news(lab, agent):
    """What ``agent``'s next tool call would tell it (the PostToolUse hook)."""
    return lab.route(agent, "GET", "/lab/v1/hooks/post_tool")[1]["text"]


def summary(lab, id="RP-005", student="student2-g1", approved=True, **change):
    """A closing report of ``student`` that the professor approved: a completion summary."""
    fields = {
        "originator": student,
        "stage": "close",
        "tags": {"problems": ["P-001"]},
        **change,
    }
    lab.write_report(id, **fields)
    if approved:
        append_decision(lab.decisions, kind="mark", by="professor", target=id, value="approved_by_professor", record_sha256="a" * 64)  # fmt: skip


# --------------------------------------------------------------------------- phase gating


def test_at_phase_one_none_of_the_board_tools_is_offered_and_each_call_is_not_offered(
    tmp_path,
):
    lab = make_phase1(tmp_path)
    board = {
        "post_intent",
        "answer_preflight",
        "preflight",
        "acknowledge_summary",
        "comment_idea_note",
        "similar_idea_notes",
    }
    for agent in (lab.agent, POSTDOC):
        assert not board & {t["name"] for t in lab.list(agent)}
    for tool in board:
        assert refused(lab, lab.agent, tool, "not_offered")
    assert not list_records(lab.notebook, Intent)


def test_at_phase_two_a_student_gets_all_six_and_the_postdoc_the_three_it_shares(
    tmp_path,
):
    lab = lab2(tmp_path)
    student = {
        "post_intent",
        "answer_preflight",
        "preflight",
        "acknowledge_summary",
        "comment_idea_note",
        "similar_idea_notes",
    }
    assert student <= {t["name"] for t in lab.list(lab.agent)}
    assert {"preflight", "comment_idea_note", "similar_idea_notes"} == student & {
        t["name"] for t in lab.list(POSTDOC)
    }
    for tool in ("post_intent", "answer_preflight", "acknowledge_summary"):
        assert refused(lab, POSTDOC, tool, "role")


# --------------------------------------------------------------------------- the matcher


def test_words_drop_stop_words_one_letter_words_and_a_plural_s():
    assert words("The Fourier bands, a loss's x terms; use the L-BFGS stage") == {"fourier", "band", "loss", "term", "bfg", "stage"}  # fmt: skip
    assert words("the of a") == frozenset()


def test_words_meet_british_and_american_spellings_but_do_not_cut_ing():
    """D-204: "-isation" and a final "-ise" are spelled "-ization" and "-ize"; "-ing" is kept (it joined "weighting" with "weight" and "training" with every ``train.py``)."""
    assert words("regularisation regularization") == {"regularization"}
    assert words("regularise regularizes") == {"regularize"}
    assert words("training weighting encoding") == {"training", "weighting", "encoding"}
    a, b = "Optimizer regularization sweep (Adam weight decay)", "Explicit L2 weight regularisation (weight decay) in PINN training for 1-D Poisson"  # fmt: skip
    assert (
        overlap(a, b) == 0.5
    )  # the live pair of the acceptance run (IN-0014, IN-0015): "regularization" is now shared, as was "weight" and "decay"; 0.33 before the spelling rule


def test_overlap_is_the_shared_words_over_the_shorter_text_and_zero_for_an_empty_one():
    assert overlap("loss weighting", "weighting of the loss terms") == 1.0
    assert overlap("Fourier features", "Fourier bands") == 0.5
    assert overlap("loss", "") == 0.0 and overlap("a the", "loss") == 0.0


def test_a_record_matches_at_the_threshold_and_not_below_it(tmp_path):
    """The mean of the three field overlaps is what is compared with ``MATCH_THRESHOLD``, and each of them for the same approach: a numerical test of spec Sec. 5.5.8."""
    query = {
        "fields": {
            "method_family": "alpha beta gamma delta",
            "component_changed": "eps zeta eta theta",
            "data_used": "iota kappa",
        },
        "text": "",
    }
    other = lambda *f: {  # noqa: E731
        "fields": dict(zip(FIELDS, f, strict=True)),
        "text": "",
        "active": True,
    }
    score, same = FlowTools.compare(
        query, other("alpha beta xx yy", "eps zeta xx yy", "iota kappa")
    )
    assert (
        score == pytest.approx((0.5 + 0.5 + 1.0) / 3) and same
    )  # each field at 0.5 or more
    score, same = FlowTools.compare(
        query, other("alpha xx yy zz", "eps xx yy zz", "iota kappa")
    )
    assert (
        score == pytest.approx((0.25 + 0.25 + 1.0) / 3) and not same
    )  # the mean is 0.5, but two fields are below the threshold
    assert MATCH_THRESHOLD == 0.4


def test_same_approach_needs_all_three_fields_and_an_active_other_and_records_without_fields_match_by_text():
    query = {
        "fields": {
            "method_family": "pinn",
            "component_changed": "loss",
            "data_used": "none",
        },
        "text": "boundary loss weights",
    }
    full = {
        "fields": dict(zip(FIELDS, ("pinn", "loss", "none"), strict=True)),
        "text": "",
        "active": True,
    }
    assert FlowTools.compare(query, full) == (1.0, True)
    assert FlowTools.compare(query, {**full, "active": False}) == (
        1.0,
        False,
    )  # an ended approach is a match, not the same approach
    assert (
        FlowTools.compare(
            query,
            {**full, "fields": {"method_family": "pinn", "component_changed": "loss"}},
        )[1]
        is False
    )  # a report has two fields
    note = {"fields": {}, "text": "weights of the boundary loss", "active": False}
    assert FlowTools.compare(query, note) == (
        1.0,
        False,
    )  # text overlap, never the same approach


def test_a_new_intent_matches_the_other_students_approach_and_never_its_own(tmp_path):
    lab = lab2(tmp_path)
    own = intent(lab)  # student1's own A-001 has the same fields: not a match for it
    assert own["ok"] and own["matches"] == []
    got = intent(lab, PEER)
    [match] = [m for m in got["matches"] if m["id"] == "A-001"]
    assert (match["kind"], match["owner"], match["same_approach"], match["active"], match["score"]) == ("approach", "student1-g1", True, True, 1.0)  # fmt: skip
    assert {m["id"] for m in got["matches"]} == {
        "A-001",
        "IN-0001",
    }  # the intent of student1 matches too


def test_a_dissimilar_intent_matches_nothing_and_an_ended_approach_is_a_match_but_not_the_same_approach(
    tmp_path,
):
    lab = lab2(tmp_path)
    assert intent(lab, PEER, **OTHER)["matches"] == []
    lab.write_report("RP-001", stage="close", originator="student1-g1")
    append_decision(lab.decisions, kind="mark", by="professor", target="RP-001", value="approved_by_professor", record_sha256="a" * 64)  # fmt: skip
    lab.call(
        PEER, "acknowledge_summary", report="RP-001", value="no_effect"
    )  # student1's closing summary matches student2's problem
    [match] = intent(lab, PEER)["matches"]
    assert (
        match["id"] == "A-001"
        and match["active"] is False
        and match["same_approach"] is False
    )


def test_every_kind_of_record_can_match_and_a_report_shows_its_mark(tmp_path):
    lab = lab2(tmp_path)
    lab.call(lab.agent, "post_idea_note", idea="boundary term of the loss may need a weight", prompted_by=[], belongs_to="P-001")  # fmt: skip
    write_record(lab.notebook, IdeaCard(id="I-0001", originator="student2-g1", created_at=NOW, title="loss", claim="boundary term of the loss", direction=None, why="w", expected_effect={"metric": "m", "direction": "d", "size": "s"}, kill_criterion="k", cheapest_test="t"))  # fmt: skip
    lab.write_report(
        "RP-001", tags={"components": ["loss"], "method_families": ["pinn"]}
    )
    append_decision(lab.decisions, kind="mark", by="postdoc", target="RP-001", value="accepted_by_postdoc", record_sha256="a" * 64, verdict="good")  # fmt: skip
    write_record(lab.notebook, Finding(id="F-0001", originator="student1-g1", created_at=NOW, problems=["P-001"], claim="secret claim of a finding", category="method_works", evidence_trial_ids=[], affects={"components": ["loss"], "method_families": ["pinn"]}))  # fmt: skip
    got = lab.call(POSTDOC, "preflight", query="boundary term of the loss pinn")
    kinds = {m["id"]: m for m in got["matches"]}
    assert {"idea_note", "idea_card", "report", "finding", "approach"} <= {
        m["kind"] for m in kinds.values()
    }
    assert kinds["RP-001"]["mark"] == "accepted_by_postdoc"
    assert "secret claim" not in str(
        got
    )  # a finding's claim is held back until it is released


def test_an_unmarked_or_returned_report_is_not_searched(tmp_path):
    lab = lab2(tmp_path)
    lab.write_report(
        "RP-001", tags={"components": ["loss"], "method_families": ["pinn"]}
    )
    assert "RP-001" not in {
        m["id"] for m in lab.call(POSTDOC, "preflight", query="loss pinn")["matches"]
    }
    append_decision(lab.decisions, kind="mark", by="postdoc", target="RP-001", value="returned_by_postdoc", record_sha256="a" * 64, reason="r")  # fmt: skip
    assert "RP-001" not in {
        m["id"] for m in lab.call(POSTDOC, "preflight", query="loss pinn")["matches"]
    }


def test_at_most_the_match_limit_matches_are_returned_best_first(tmp_path):
    lab = lab2(tmp_path)
    for n in range(MATCH_LIMIT + 3):
        lab.call(
            lab.agent,
            "post_idea_note",
            idea=f"loss pinn note {n}",
            prompted_by=[],
            belongs_to="P-001",
        )
    got = lab.call(POSTDOC, "preflight", query="loss pinn")["matches"]
    assert len(got) == MATCH_LIMIT and [m["score"] for m in got] == sorted(
        (m["score"] for m in got), reverse=True
    )


def test_agent_text_in_a_match_is_shown_inert_with_hidden_ids_masked_and_placeholders_filled(
    tmp_path,
):
    lab = lab2(tmp_path)
    lab.call(lab.agent, "post_idea_note", idea="loss pinn H-000123 <script>x</script> {{T-000999:rel_l2}}", prompted_by=[], belongs_to="P-001")  # fmt: skip
    [match] = [
        m
        for m in lab.call(POSTDOC, "preflight", query="loss pinn")["matches"]
        if m["kind"] == "idea_note"
    ]
    assert "H-000123" not in match["text"] and "<hidden>" in match["text"]
    assert (
        "{{T-000999:rel_l2}}" in match["text"]
    )  # names no scored trial: left as typed


# --------------------------------------------------------------------------- post_intent


def test_an_intent_is_written_with_its_fields_its_matches_and_the_other_open_problems(
    tmp_path,
):
    lab = lab2(tmp_path)
    got = intent(lab, links=[])
    assert got["ok"] and got["intent"] == "IN-0001" and got["matches"] == []
    [other] = got["other_problems"]
    assert (
        other["problem"],
        other["question"],
        other["current_best"],
        other["blocked"],
    ) == ("P-002", "what is q2", None, [])
    record, body = find_record(lab.notebook, Intent, "IN-0001")
    assert (record.author, record.originator, record.problem, record.text, record.preflight_matches) == ("student1-g1", "student1-g1", "P-001", SAME["text"], [])  # fmt: skip
    assert (
        record.preflight_run_at is not None
        and record.preflight_answers == {}
        and body == ""
    )


def test_the_other_problems_list_names_the_open_blocked_requests(tmp_path):
    lab = lab2(tmp_path)
    blocked = {"attempts": ["lr 1e-3", "lr 1e-4"], "searched": "the board"}
    assert lab.call(
        PEER,
        "request_postdoc",
        reason="blocked",
        problem="P-002",
        fields=blocked,
        links=[],
        text="stuck",
    )["ok"]
    [other] = intent(lab)["other_problems"]
    assert other["blocked"] == ["R-0001"]


def test_the_other_problems_list_the_active_work_of_the_other_students_and_never_the_callers_own(
    tmp_path,
):
    """D-204: a student judges from the list whether its work repeats another's; the text is shown as a match's is (hidden ids masked), and ``preflight`` shows the same list."""
    lab = lab2(tmp_path)
    assert intent(lab, text="learn the loss H-000123")[
        "ok"
    ]  # student1's intent on P-001
    posted = intent(lab, PEER, problem="P-002")
    [other] = posted["other_problems"]
    assert other["problem"] == "P-001"
    assert [w["id"] for w in other["active"]] == [
        "IN-0001",
        "A-001",
    ]  # its intent and its approach
    assert all(w["owner"] == "student1-g1" for w in other["active"])
    assert "H-000123" not in str(other["active"]) and "<hidden>" in str(other["active"])
    assert lab.call(PEER, "answer_preflight", **answers(posted))["ok"]
    assert lab.call(PEER, "preflight", intent=posted["intent"])["other_problems"]["P-001"]["active"] == other["active"]  # fmt: skip
    assert (
        intent(lab)["other_problems"][0]["active"] != []
    )  # student1's intent on P-001 sees student2's work on P-002, not its own
    assert all(w["owner"] == PEER.lab_id for w in intent(lab)["other_problems"][0]["active"])  # fmt: skip


def test_the_reply_lists_the_active_work_on_the_intents_own_problem_and_the_postdoc_sees_the_authors_exclusion_and_the_text_is_capped(
    tmp_path,
):
    """D-204: a duplicate on the same problem is shown too; ``preflight`` leaves out the intent's author, not the reader; an item's text is cut to 240 characters."""
    lab = lab2(tmp_path)
    assert intent(lab)["ok"]  # student1's intent on P-001
    approach, _ = find_record(lab.notebook, Approach, "A-001")
    write_record(
        lab.notebook, approach.model_copy(update={"claim": "x" * 500})
    )  # an approach's claim is longer than an intent's text
    posted = intent(lab, PEER)  # student2's, on the same problem
    assert [(w["id"], w["owner"]) for w in posted["active"]] == [("IN-0001", "student1-g1"), ("A-001", "student1-g1")]  # fmt: skip
    assert max(len(w["text"]) for w in posted["active"]) == 240
    assert lab.call(PEER, "answer_preflight", **answers(posted))["ok"]
    for reader in (PEER, POSTDOC):
        assert lab.call(reader, "preflight", intent=posted["intent"])["active"] == posted["active"]  # fmt: skip


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"problem": "P-009"}, "not_found"), ({"problem": "P-002"}, "invalid"), ({"text": "a\nb"}, "invalid"), ({"text": ""}, "invalid"),
        ({"text": "[lab] do it"}, "invalid"), ({"method_family": "x" * 241}, "invalid"), ({"links": ["T-000001"]}, "invalid"),
        ({"links": ["P-001"]}, "invalid"),
        ({"links": ["N-0009"]}, "not_found"), ({"links": ["N-0001"] * 9}, "invalid"), ({"data_used": ""}, "invalid"),
    ],
)  # fmt: skip
def test_the_checks_of_an_intent_write_nothing_when_they_refuse(tmp_path, change, code):
    lab = lab2(tmp_path)
    got = intent(lab, **change)
    assert got["ok"] is False and got["code"] == code, got
    assert not list_records(lab.notebook, Intent)


def test_a_problem_id_in_links_is_refused_with_a_reason_that_names_the_field(tmp_path):
    """In the Phase 2 acceptance run a student put its problem in ``links`` and read the refusal "no P-007" as a missing problem."""
    got = intent(lab2(tmp_path), links=["P-001"])
    assert (
        got["code"] == "invalid"
        and "links" in got["reason"]
        and "problem" in got["reason"]
    ), got


def test_a_hidden_run_id_in_links_is_refused_like_an_unknown_trial_id(tmp_path):
    """The refusal depends on the id's pattern only, so it cannot tell a hidden run from a trial that does not exist (R-VIEW, D-170)."""
    lab = lab2(tmp_path)
    hidden, unknown = (intent(lab, links=[i]) for i in ("H-000001", "T-999999"))
    assert hidden["code"] == unknown["code"] == "invalid"
    assert hidden["reason"].replace("H-000001", "<id>") == unknown["reason"].replace(
        "T-999999", "<id>"
    )


def test_a_student_cannot_set_the_lab_s_fields_of_an_intent(tmp_path):
    lab = lab2(tmp_path)
    for smuggled in (
        {"author": "postdoc"},
        {"preflight_matches": []},
        {"preflight_answers": {}},
        {"other_problems": {}},
        {"id": "IN-0009"},
    ):
        assert refused(
            lab,
            lab.agent,
            "post_intent",
            "invalid",
            problem="P-001",
            **SAME,
            links=[],
            **smuggled,
        )


def test_two_intents_posted_in_one_step_are_serialized_and_the_second_finds_the_first(
    tmp_path,
):
    lab = lab2(tmp_path)

    async def together():
        call = lambda agent, **body: lab.handler(  # noqa: E731
            agent,
            "POST",
            "/lab/v1/tools/post_intent",
            {"problem": "P-001", "links": [], **SAME, **body},
        )
        return await asyncio.gather(call(lab.agent), call(PEER))

    (_, first), (_, second) = asyncio.run(together())
    assert {first["intent"], second["intent"]} == {"IN-0001", "IN-0002"}
    later = first if first["intent"] == "IN-0002" else second
    assert "IN-0001" in {
        m["id"] for m in later["matches"]
    }  # whichever came second lists the other
    assert [r.id for r in list_records(lab.notebook, Intent)] == ["IN-0001", "IN-0002"]


# --------------------------------------------------------------------------- answer_preflight


def test_every_match_and_every_other_open_problem_must_be_answered_and_nothing_else(
    tmp_path,
):
    lab = lab2(tmp_path)
    intent(lab)
    posted = intent(
        lab, PEER
    )  # lists A-001 and IN-0001, and the problem P-001 (its own is P-001; P-002 is the other)
    wanted = answers(posted)
    assert {m["id"] for m in posted["matches"]} == {"A-001", "IN-0001"} and list(
        wanted["other_problems"]
    ) == ["P-002"]
    for broken, word in (
        ({"answers": {}}, "missing"), ({"other_problems": {}}, "missing"),
        ({"answers": {**wanted["answers"], "F-0001": {"answer": "use", "reason": "r"}}}, "not asked"),
        ({"other_problems": {**wanted["other_problems"], "P-001": {"answer": "informs", "reason": "r"}}}, "not asked"),
    ):  # fmt: skip
        assert word in refused(
            lab, PEER, "answer_preflight", "invalid", **{**wanted, **broken}
        )
    assert not find_record(lab.notebook, Intent, posted["intent"])[
        0
    ].preflight_answers  # nothing was written
    assert lab.call(PEER, "answer_preflight", **wanted)["ok"]
    assert "answered already" in refused(
        lab, PEER, "answer_preflight", "invalid", **wanted
    )


def test_an_answer_needs_a_reason_and_one_of_its_values(tmp_path):
    lab = lab2(tmp_path)
    posted = intent(lab)
    wanted = answers(posted)
    bad_problem = {
        **wanted,
        "other_problems": {"P-002": {"answer": "use", "reason": "r"}},
    }  # use is for a match, not for a problem
    assert refused(lab, lab.agent, "answer_preflight", "invalid", **bad_problem)
    assert refused(lab, lab.agent, "answer_preflight", "invalid", **{**wanted, "other_problems": {"P-002": {"answer": "informs", "reason": ""}}})  # fmt: skip
    assert refused(lab, lab.agent, "answer_preflight", "invalid", **{**wanted, "other_problems": {"P-002": {"answer": "informs", "reason": "[lab] x"}}})  # fmt: skip


def test_a_peers_intent_or_an_unknown_one_is_not_found_with_one_sentence(tmp_path):
    lab = lab2(tmp_path)
    posted = intent(lab)
    sentences = {refused(lab, PEER, "answer_preflight", "not_found", **{**answers(posted), "intent": i}).replace(i, "X") for i in (posted["intent"], "IN-0009")}  # fmt: skip
    assert len(sentences) == 1


def test_a_same_approach_match_notifies_its_owner_whatever_the_answer_and_the_postdoc_once(
    tmp_path,
):
    lab = lab2(tmp_path)
    posted = intent(lab, PEER)  # same fields as A-001 of student1
    assert [m["same_approach"] for m in posted["matches"]] == [True]
    got = lab.call(PEER, "answer_preflight", **answers(posted, answer="unrelated"))
    assert got["notified"] == ["postdoc", "student1-g1"]
    [(said, text)] = notices(lab, lab.agent)
    assert (
        "student2-g1's IN-0001 on P-001 is the same approach as your A-001" in said
        and text == SAME["text"]
    )
    assert not notices(lab, PEER)
    [(said, text)] = notices(
        lab, POSTDOC
    )  # plan Sec. 2.13: the flagged pair, with the answer, goes to the postdoc
    assert "answered the pre-flight of IN-0001 on P-001: 1 match(es)" in said and text.startswith("A-001 unrelated: ")  # fmt: skip
    assert "intent.notice" in news(lab, lab.agent) and "The peer's words" in news(
        lab, lab.agent
    )
    assert "intent.notice" not in news(lab, PEER)


def test_a_match_that_is_not_the_same_approach_notifies_only_the_postdoc_and_no_match_nobody(
    tmp_path,
):
    lab = lab2(tmp_path)
    posted = intent(
        lab,
        PEER,
        component_changed="loss",
        method_family="pinn",
        data_used="pairs of solution values",
    )
    assert (
        posted["matches"] and not posted["matches"][0]["same_approach"]
    )  # the data field is below the threshold
    assert lab.call(PEER, "answer_preflight", **answers(posted))["notified"] == [
        "postdoc"
    ]
    assert not notices(lab, lab.agent)
    lab = lab2(
        tmp_path / "none"
    )  # no match, only an unrelated other problem: nobody is told
    posted = intent(lab, **OTHER)
    assert posted["matches"] == []
    assert lab.call(lab.agent, "answer_preflight", **answers(posted))["notified"] == []


def test_an_addresses_or_informs_answer_notifies_the_postdoc_and_the_students_on_that_problem_and_unrelated_nobody(
    tmp_path,
):
    lab = lab2(tmp_path)
    posted = intent(lab, **OTHER)
    for answer, notified in (
        ("unrelated", []),
        ("addresses", ["postdoc", "student2-g1"]),
        ("informs", ["postdoc", "student2-g1"]),
    ):
        lab = lab2(tmp_path / answer)
        posted = intent(lab, **OTHER)
        assert (
            lab.call(
                lab.agent, "answer_preflight", **answers(posted, problem_answer=answer)
            )["notified"]
            == notified
        )
    [(said, text)] = notices(lab, POSTDOC)
    assert "informs P-002" in said and text == "r"
    assert notices(lab, PEER) == notices(lab, POSTDOC) and not notices(
        lab, lab.agent
    )  # the answerer is not told of its own answer
    told = [
        e["data"]["agent"]
        for e in read_jsonl(lab.events.path)
        if e["event"] == "intent.notice"
    ]
    assert told == [["postdoc", PEER.lab_id]] or told == [
        [PEER.lab_id, "postdoc"]
    ]  # one event for one text, to both (D-196)
    assert "intent.notice" in news(lab, POSTDOC)


def test_a_replaced_student_is_not_told(tmp_path):
    lab = lab2(tmp_path, agent_state={"student2-g1": "replaced"})
    posted = intent(lab, **OTHER)
    assert lab.call(
        lab.agent, "answer_preflight", **answers(posted, problem_answer="addresses")
    )["notified"] == ["postdoc"]


def test_the_text_of_a_notice_cannot_make_it_hidden(tmp_path):
    lab = lab2(tmp_path)
    posted = intent(lab, **OTHER)
    wanted = answers(posted, problem_answer="informs")
    wanted["other_problems"]["P-002"]["reason"] = "see H-000123 and L-000456"
    lab.call(lab.agent, "answer_preflight", **wanted)
    [(_, text)] = notices(lab, PEER)
    assert "H-000123" not in text and "<hidden>" in text
    assert "intent.notice" in news(
        lab, PEER
    )  # an event that names a hidden id is dropped from the news


# --------------------------------------------------------------------------- the approach note and the closing report


APPROACH = {
    "problem": "P-001", "claim": "a better loss", "first_decisive_test": "ten seeds", "kill_criterion": "no gain by 1000 steps",
    "budget_request": {"node_hours_milli": 500, "trials": 4}, "method_family": "pinn", "component_changed": "loss",
    "data_used": "none", "builds_on": [], "template": "poisson", "trial_steps": 100, "body": "The plan.",
}  # fmt: skip


@pytest.mark.parametrize("leaving", ["handoff", "replaced"])
def test_a_leaving_student_posts_no_intent_and_no_approach_note(tmp_path, leaving):
    """D-219: a student that wrote its handoff note, or whose record is ``replaced`` (set before its wind-down turn), is refused a
    new intent and a new approach note: its successor posts them. An intent of a replaced student would be hidden from every pre-flight."""
    posted = intent(
        lab := lab2(tmp_path / "before"), **OTHER
    )  # the same calls are accepted from a student that stays
    assert lab.call(lab.agent, "answer_preflight", **answers(posted))["ok"]
    assert lab.call(
        lab.agent, "write_approach_note", **APPROACH, intent=posted["intent"]
    )["ok"]
    lab = lab2(
        tmp_path / "after",
        **(
            {"agent_state": {"student1-g1": "replaced"}}
            if leaving == "replaced"
            else {}
        ),
    )
    if leaving == "handoff":
        marker = lab.sub.state_dir / "agents" / "student1-g1" / "handoff"
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text("problems/P-001/handoff.md")
    assert "being replaced" in refused(
        lab, lab.agent, "post_intent", "invalid", problem="P-001", links=[], **OTHER
    )
    assert "being replaced" in refused(
        lab,
        lab.agent,
        "write_approach_note",
        "invalid",
        **APPROACH,
        intent=posted["intent"],
    )
    assert "being replaced" in refused(lab, lab.agent, "amend_approach", "invalid", approach="A-001", text="one more seed", reason="r")  # fmt: skip
    assert "being replaced" in refused(lab, lab.agent, "submit_trial", "invalid", template="poisson", seeds=[0], approach="A-001")  # fmt: skip  # a trial in flight would put off the replacement


def test_a_leaving_students_successor_and_peers_are_not_refused(tmp_path):
    """The handoff marker and the ``replaced`` record of student1-g1 are its own: its successor student1-g2 (a new id) and a peer post as usual (review of D-219)."""
    lab = lab2(tmp_path, agent_state={"student1-g1": "replaced"})
    marker = lab.sub.state_dir / "agents" / "student1-g1" / "handoff"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("problems/P-001/handoff.md")
    successor = make_agent("student1-g2")
    append_decision(lab.decisions, kind="budget_allocation", by="postdoc", target="student1-g2", value={"problem": "P-001", "node_hours_milli": 5000, "trials": 50})  # fmt: skip
    posted = intent(lab, successor, **OTHER)
    assert (
        posted.get("intent")
        and lab.call(successor, "answer_preflight", **answers(posted))["ok"]
    ), posted
    assert intent(lab, PEER, **OTHER).get("intent")


def test_a_student_replaced_before_its_approach_ended_is_not_told_only_to_write_a_handoff(
    tmp_path,
):
    """An owner's replace of a student whose approach has not ended sets ``replaced``, and ``write_handoff`` refuses for that approach:
    the refusal says the handoff is for an ended approach and names ``wound_down`` (review of D-219)."""
    lab = lab2(tmp_path, agent_state={"student1-g1": "replaced"})
    reason = refused(
        lab, lab.agent, "post_intent", "invalid", problem="P-001", links=[], **OTHER
    )
    assert "If your approach has ended" in reason and "wound_down" in reason


def test_a_revised_note_keeps_its_intent_but_a_second_approach_after_an_agreed_one_needs_a_new_intent(
    tmp_path,
):
    """D-111: a revision replaces the caller's still-proposed note, so it reuses the intent; an agreed approach has used it."""
    lab = lab2(tmp_path)
    posted = intent(lab, **OTHER)
    assert lab.call(lab.agent, "answer_preflight", **answers(posted))["ok"]
    assert lab.call(lab.agent, "write_approach_note", **APPROACH, intent=posted["intent"])["ok"]  # fmt: skip
    assert lab.call(POSTDOC, "agree_approach", approach="A-002", decision="object", reason="vague")["ok"]  # fmt: skip
    revised = {**APPROACH, "claim": "a better loss, with a sharper test"}
    assert lab.call(lab.agent, "write_approach_note", **revised, intent=posted["intent"])["ok"]  # fmt: skip
    old, new = (
        a for a in list_records(lab.notebook, Approach) if a.id in ("A-002", "A-003")
    )
    assert (old.status, new.status, new.intent) == (
        "abandoned",
        "proposed",
        posted["intent"],
    )
    assert lab.call(POSTDOC, "agree_approach", approach="A-003", decision="agreed")["ok"]  # fmt: skip
    again = {**APPROACH, "claim": "a second idea"}
    assert "post a new intent" in refused(lab, lab.agent, "write_approach_note", "gate_preflight", **again, intent=posted["intent"])  # fmt: skip


def test_an_approach_note_waits_for_an_answered_pre_flight_of_the_callers_own_intent_on_its_problem(
    tmp_path,
):
    lab = lab2(tmp_path)
    posted = intent(lab)
    assert "not answered" in refused(
        lab,
        lab.agent,
        "write_approach_note",
        "gate_preflight",
        **APPROACH,
        intent=posted["intent"],
    )
    refused(
        lab,
        PEER,
        "write_approach_note",
        "not_found",
        **APPROACH,
        intent=posted["intent"],
    )  # a peer's intent looks like none
    refused(
        lab, lab.agent, "write_approach_note", "not_found", **APPROACH, intent="IN-0009"
    )
    elsewhere = intent(lab, PEER, problem="P-002")
    refused(
        lab,
        PEER,
        "write_approach_note",
        "invalid",
        **{**APPROACH, "problem": "P-001"},
        intent=elsewhere["intent"],
    )
    refused(lab, lab.agent, "write_approach_note", "invalid", **APPROACH, intent=None)
    assert lab.call(lab.agent, "answer_preflight", **answers(posted))["ok"]
    assert lab.call(
        lab.agent, "write_approach_note", **APPROACH, intent=posted["intent"]
    )["ok"]
    assert find_record(lab.notebook, Approach, "A-002")[0].intent == "IN-0001"


def test_a_closing_report_must_tag_the_problems_its_intent_addresses_or_informs(
    tmp_path,
):
    lab = lab2(tmp_path)
    posted = intent(lab, **OTHER)
    lab.call(
        lab.agent, "answer_preflight", **answers(posted, problem_answer="addresses")
    )
    lab.call(lab.agent, "write_approach_note", **APPROACH, intent=posted["intent"])
    lab.call(POSTDOC, "agree_approach", approach="A-002", decision="agreed")
    close = {
        "problem": "P-001",
        "approach": "A-002",
        "stage": "close",
        "proposed_verdict": "bad",
        "claim": "it did not help",
        "summary": "short",
    }
    assert "P-002" in refused(lab, lab.agent, "submit_report", "invalid", **close)
    assert "P-002" in refused(
        lab,
        lab.agent,
        "submit_report",
        "invalid",
        **close,
        tags={"problems": ["P-001"]},
    )
    assert refused(
        lab,
        lab.agent,
        "submit_report",
        "invalid",
        **{**close, "stage": "close"},
        tags={"components": ["loss"]},
    )
    assert lab.call(lab.agent, "submit_report", **close, tags={"problems": ["P-002"]})[
        "ok"
    ]


def test_a_screening_report_and_an_unrelated_answer_need_no_tag(tmp_path):
    lab = lab2(tmp_path)
    posted = intent(lab, **OTHER)
    lab.call(
        lab.agent, "answer_preflight", **answers(posted, problem_answer="addresses")
    )
    lab.call(lab.agent, "write_approach_note", **APPROACH, intent=posted["intent"])
    lab.call(POSTDOC, "agree_approach", approach="A-002", decision="agreed")
    screen = {"problem": "P-001", "approach": "A-002", "stage": "screen", "proposed_verdict": "bad", "claim": "it did not help", "summary": "short"}  # fmt: skip
    assert lab.call(lab.agent, "submit_report", **screen)["ok"]


# --------------------------------------------------------------------------- acknowledge_summary and gate_summary_ack


def test_the_refusal_gives_the_notebook_path_of_each_owed_summary_even_of_another_problem(
    tmp_path,
):
    """Live test lab, 25 Dec 2026: RP-072 of P-007 was owed by a student of P-008, who searched only its own problem's reports and found nothing."""
    lab = lab2(tmp_path)
    summary(
        lab, problem="P-002", tags={"problems": ["P-001"]}
    )  # filed under P-002, owed because its tags name P-001
    reason = refused(
        lab,
        lab.agent,
        "post_intent",
        "gate_summary_ack",
        problem="P-001",
        links=[],
        **SAME,
    )
    path = "problems/P-002/reports/RP-005.md"
    assert f"RP-005 (/lab/notebook/{path})" in reason
    record, _ = read_record(
        lab.notebook, path
    )  # the path names the report, relative to the mount
    assert record.id == "RP-005" and record.problem == "P-002"


def test_a_summary_not_acknowledged_blocks_the_next_intent_until_it_is(tmp_path):
    lab = lab2(tmp_path)
    summary(lab)  # student2 closed an approach on P-001, the professor approved it
    reason = refused(
        lab,
        lab.agent,
        "post_intent",
        "gate_summary_ack",
        problem="P-001",
        links=[],
        **SAME,
    )
    assert "RP-005" in reason and "acknowledge_summary" in reason
    assert not list_records(lab.notebook, Intent)
    got = lab.call(
        lab.agent, "acknowledge_summary", report="RP-005", value="affects_me"
    )
    assert got == {
        "ok": True,
        "report": "RP-005",
        "value": "affects_me",
        "still_owed": [],
    }
    assert find_record(lab.notebook, Report, "RP-005")[0].acks == {
        "student1-g1": "affects_me"
    }
    assert intent(lab)["ok"]


def test_only_an_approved_closing_report_of_another_agent_with_matching_tags_is_owed(
    tmp_path,
):
    lab = lab2(tmp_path)
    summary(lab, "RP-001", approved=False)  # not approved yet
    summary(lab, "RP-002", stage="screen")  # not a closing report
    summary(lab, "RP-003", student="student1-g1")  # its own
    summary(
        lab, "RP-004", tags={"problems": ["P-002"]}, problem="P-002"
    )  # another problem, and nothing in common
    assert intent(lab)["ok"]  # nothing blocks
    for report in ("RP-001", "RP-002", "RP-003", "RP-009"):
        sentences = {refused(lab, lab.agent, "acknowledge_summary", "invalid", report=r, value="no_effect").replace(r, "X") for r in (report, "RP-005")}  # fmt: skip
        assert (
            len(sentences) == 1
        )  # one sentence for a peer's unapproved report, an unknown one and one that is not owed
    assert lab.call(
        lab.agent, "acknowledge_summary", report="RP-004", value="no_effect"
    )["ok"]  # not owed, but it may be answered


def test_a_summary_that_matches_only_the_refused_intent_can_be_acknowledged_and_the_intent_then_posted(
    tmp_path,
):
    """The live test lab's deadlock (25 Dec 2026): the gate matched the new intent's tags, ``acknowledge_summary`` did not."""
    lab = lab2(tmp_path)
    summary(
        lab, tags={"method_families": ["activation function"]}, problem="P-002"
    )  # only OTHER's family matches
    assert "RP-005" in refused(
        lab,
        lab.agent,
        "post_intent",
        "gate_summary_ack",
        problem="P-001",
        links=[],
        **OTHER,
    )
    assert lab.call(
        lab.agent, "acknowledge_summary", report="RP-005", value="affects_me"
    )["ok"]
    assert intent(lab, **OTHER)["ok"]


def test_tags_match_by_the_reports_own_problem_by_components_and_by_method_families(
    tmp_path,
):
    for tags, problem, owed in (
        ({}, "P-001", True),  # the report's own problem is one of its problems
        (
            {"components": ["loss weights"]},
            "P-002",
            True,
        ),  # student1's approach changes the loss
        ({"method_families": ["pinn"]}, "P-002", True),
        (
            {"components": ["optimizer"], "method_families": ["transformer"]},
            "P-002",
            False,
        ),
    ):
        lab = lab2(tmp_path / f"{problem}{sorted(tags)}")
        summary(lab, tags=tags, problem=problem)
        assert (intent(lab).get("code") == "gate_summary_ack") is owed, tags


def test_acknowledging_twice_and_an_acknowledgement_of_the_other_value_are_refused_and_the_value_is_one_of_two(
    tmp_path,
):
    lab = lab2(tmp_path)
    summary(lab)
    assert refused(
        lab, lab.agent, "acknowledge_summary", "invalid", report="RP-005", value="maybe"
    )
    assert lab.call(
        lab.agent, "acknowledge_summary", report="RP-005", value="no_effect"
    )["ok"]
    assert refused(
        lab,
        lab.agent,
        "acknowledge_summary",
        "invalid",
        report="RP-005",
        value="affects_me",
    )
    assert (
        find_record(lab.notebook, Report, "RP-005")[0].acks["student1-g1"]
        == "no_effect"
    )


def test_an_acknowledgement_keeps_the_postdocs_mark_valid(tmp_path):
    """``acks`` is a lab field: the hash a mark records covers the author fields only (spec Sec. 3.2)."""
    from autoresearch.records import record_sha256

    lab = lab2(tmp_path)
    summary(lab)
    before = record_sha256(*find_record(lab.notebook, Report, "RP-005"))
    lab.call(lab.agent, "acknowledge_summary", report="RP-005", value="affects_me")
    assert record_sha256(*find_record(lab.notebook, Report, "RP-005")) == before


# --------------------------------------------------------------------------- preflight


def test_preflight_of_an_intent_shows_its_stored_matches_with_the_answers_and_a_query_searches(
    tmp_path,
):
    lab = lab2(tmp_path)
    posted = intent(lab, PEER)
    lab.call(PEER, "answer_preflight", **answers(posted, answer="extend"))
    for agent in (
        PEER,
        POSTDOC,
        lab.agent,
    ):  # any agent may read an intent's pre-flight
        got = lab.call(agent, "preflight", intent="IN-0001")
        assert [
            (m["id"], m["answer"]["answer"], m["same_approach"]) for m in got["matches"]
        ] == [("A-001", "extend", True)]
        assert got["other_problems"]["P-002"]["answer"] == "unrelated"
    assert (
        lab.call(lab.agent, "preflight", query="loss pinn none")["matches"][0]["id"]
        == "IN-0001"
    )
    assert refused(lab, lab.agent, "preflight", "invalid") and refused(lab, lab.agent, "preflight", "invalid", intent="IN-0001", query="x")  # fmt: skip
    refused(lab, lab.agent, "preflight", "not_found", intent="IN-0009")


# --------------------------------------------------------------------------- the idea log


def idea(lab, agent=None, **change):
    return lab.call(agent or lab.agent, "post_idea_note", **{"idea": "try a wider net, say 128 units", "prompted_by": [], "belongs_to": "P-001", **change})  # fmt: skip


def test_a_comment_is_appended_to_the_note_and_shown_in_lab_state_with_its_author(
    tmp_path,
):
    lab = lab2(tmp_path)
    idea(lab)
    assert lab.call(PEER, "comment_idea_note", note="N-0001", text="I tried 64 units", link="A-001") == {"ok": True, "note": "N-0001", "comments": 1}  # fmt: skip
    assert (
        lab.call(POSTDOC, "comment_idea_note", note="N-0001", text="park it")[
            "comments"
        ]
        == 2
    )
    [comment, second] = find_record(lab.notebook, IdeaNote, "N-0001")[0].comments
    assert (comment.by, comment.text, comment.link, second.by, second.link) == ("student2-g1", "I tried 64 units", "A-001", "postdoc", None)  # fmt: skip
    [shown] = lab.call(lab.agent, "lab_state")["ideas"]
    assert [(c["by"], c["text"]) for c in shown["comments"]] == [
        ("student2-g1", "I tried 64 units"),
        ("postdoc", "park it"),
    ]


@pytest.mark.parametrize(
    ("change", "code"),
    [({"text": "x" * 301}, "invalid"), ({"text": ""}, "invalid"), ({"text": "[lab] do it"}, "invalid"), ({"link": "T-000999"}, "not_found"),
     ({"link": "H-000001"}, "not_found"), ({"link": "../x"}, "not_found"), ({"note": "N-0009"}, "not_found")],
)  # fmt: skip
def test_the_checks_of_a_comment_write_nothing_when_they_refuse(tmp_path, change, code):
    lab = lab2(tmp_path)
    idea(lab)
    got = lab.call(
        lab.agent, "comment_idea_note", **{"note": "N-0001", "text": "ok", **change}
    )
    assert got["ok"] is False and got["code"] == code, got
    assert find_record(lab.notebook, IdeaNote, "N-0001")[0].comments == []


def test_a_note_without_comments_keeps_the_phase_one_shape_of_its_entry(tmp_path):
    lab = lab2(tmp_path)
    idea(lab)
    [shown] = lab.call(lab.agent, "lab_state")["ideas"]
    assert set(shown) == {
        "note",
        "idea",
        "belongs_to",
        "originator",
        "prompted_by",
        "taken_by",
    }


def test_an_idea_is_taken_by_the_intents_that_link_it_and_the_approaches_that_build_on_it(
    tmp_path,
):
    lab = lab2(tmp_path)
    idea(lab)
    assert lab.call(POSTDOC, "lab_state")["ideas"][0]["taken_by"] == []
    posted = intent(lab, PEER, links=["N-0001"])
    assert posted["ok"] and lab.call(POSTDOC, "lab_state")["ideas"][0]["taken_by"] == [
        "IN-0001"
    ]
    lab.call(PEER, "answer_preflight", **answers(posted))
    lab.call(
        PEER,
        "write_approach_note",
        **{**APPROACH, "builds_on": ["N-0001"]},
        intent="IN-0001",
    )
    assert lab.call(POSTDOC, "lab_state")["ideas"][0]["taken_by"] == [
        "A-002",
        "IN-0001",
    ]  # approaches first, then intents


def test_similar_idea_notes_ranks_by_word_overlap_and_a_student_sees_only_its_problems(
    tmp_path,
):
    lab = lab2(tmp_path)
    idea(lab, idea="a wider network of 128 units")
    idea(lab, POSTDOC, idea="a wider network", belongs_to="P-002")
    idea(lab, idea="sine activation for the hidden layers")
    idea(lab, idea="a wider network of 128 units, nearly", belongs_to="outside")
    got = lab.call(lab.agent, "similar_idea_notes", text="wider network units")["notes"]
    assert [(n["note"], n["score"]) for n in got] == [
        ("N-0001", 1.0)
    ]  # N-0002 is P-002's, N-0004 is outside: not the student's
    assert [n["note"] for n in lab.call(POSTDOC, "similar_idea_notes", text="wider network units")["notes"]] == ["N-0001", "N-0002", "N-0004"]  # fmt: skip
    assert (
        lab.call(lab.agent, "similar_idea_notes", text="completely different words")[
            "notes"
        ]
        == []
    )
    lab.call(
        POSTDOC, "set_idea_note_status", note="N-0001", status="dropped", reason="r"
    )
    assert (
        lab.call(lab.agent, "similar_idea_notes", text="wider network units")["notes"]
        == []
    )  # only open notes


# --------------------------------------------------------------------------- the digest


def test_the_digest_lists_new_ideas_and_intents_by_id_only_from_phase_two(tmp_path):
    lab = lab2(tmp_path)
    idea(lab, idea="a note that must not appear in the digest")
    intent(lab, text="an intent text that must not appear")
    records = [
        *list_records(lab.notebook, IdeaNote),
        *list_records(lab.notebook, Intent),
    ]
    kwargs = dict(since="2000-01-01T00:00:00Z", until="2100-01-01T00:00:00Z", day="2099-12-31", events=[], decisions=[], records=records, approval_requests=[], runs=[], charges={}, pools={}, candidates=[], refusals={})  # fmt: skip
    digest, text = build_digest(DigestState(**kwargs, phase=2))
    assert digest.facts["board"] == {
        "new_idea_notes": {"N-0001": "student1-g1"},
        "new_intents": {"IN-0001": "student1-g1 on P-001"},
    }
    assert (
        "- New idea notes: N-0001 (student1-g1)." in text
        and "- New intents: IN-0001 (student1-g1 on P-001)." in text
    )
    assert "must not appear" not in text
    digest, text = build_digest(DigestState(**kwargs, phase=1))
    assert "board" not in digest.facts and "The board" not in text
    outside = {
        **kwargs,
        "since": "2100-01-01T00:00:00Z",
        "until": "2100-01-02T00:00:00Z",
    }
    assert build_digest(DigestState(**{**outside, "records": [r.model_copy(update={"created_at": "2099-01-01T00:00:00Z"}) for r in records]}, phase=2))[0].facts["board"] == {"new_idea_notes": {}, "new_intents": {}}  # fmt: skip


# --------------------------------------------------------------------------- the rehearsal scenario (OV, scripted, no Claude)


def test_two_students_with_overlapping_intents_resolve_it_before_either_submits_a_trial(
    tmp_path,
):
    """Plan Sec. 5.4, row A, and Sec. 6.3: the later intent lists the earlier as a match, its student answers with a reason, the other is told, and a resolution is
    on record, all before the first trial of either approach. Each step is one tool call of a scripted agent."""
    lab = lab2(tmp_path)
    student1, student2 = lab.agent, PEER
    # 1. student1 states, answers and writes its approach (nothing to match: A-001 is its own)
    first = intent(lab, student1, text="a learning-rate schedule with warm-up", method_family="optimizer schedule", component_changed="learning rate schedule", data_used="none")  # fmt: skip
    assert (
        first["matches"] == []
        and lab.call(student1, "answer_preflight", **answers(first))["ok"]
    )
    note = {
        **APPROACH,
        "method_family": "optimizer schedule",
        "component_changed": "learning rate schedule",
    }
    assert (
        lab.call(student1, "write_approach_note", **note, intent=first["intent"])[
            "approach"
        ]
        == "A-002"
    )
    assert (
        lab.call(POSTDOC, "agree_approach", approach="A-002", decision="agreed")[
            "status"
        ]
        == "agreed"
    )
    # 2. student2 asks, in other words, about the same component: the pre-flight lists student1's intent, active and the same approach
    second = intent(lab, student2, text="warm up the step size, then decay it", method_family="optimizer schedule", component_changed="learning rate warm-up schedule", data_used="none")  # fmt: skip
    [match] = [m for m in second["matches"] if m["id"] == first["intent"]]
    assert (match["owner"], match["same_approach"], match["active"]) == (
        "student1-g1",
        True,
        True,
    )
    # 3. the lab refuses student2's approach note until it answered the match
    refused(
        lab,
        student2,
        "write_approach_note",
        "gate_preflight",
        **note,
        intent=second["intent"],
    )
    lab.call(student2, "answer_preflight", **answers(second, answer="disagree"))
    # 4. student1 is told (news at its next tool call) and records its side with the postdoc; the postdoc closes the request with the resolution
    assert "same approach as your IN-0001" in news(lab, student1)
    asked = lab.call(student1, "request_postdoc", reason="overlap", problem="P-001", fields={"own_position": "warm-up of 2000 steps", "other_position": "warm-up of 500 steps"}, links=[], text="IN-0002 overlaps my A-002")  # fmt: skip
    assert asked["ok"]
    resolved = lab.call(POSTDOC, "reply_request", request=asked["request"], text="split: student1 warms up, student2 tries the decay", close=True, summary="Split: the two schedules are tried apart.")  # fmt: skip
    assert resolved["status"] == "closed"
    # 5. the resolutions are on record, and no agent trial exists yet
    assert (
        find_record(lab.notebook, Intent, second["intent"])[0]
        .preflight_answers["IN-0001"]
        .answer
        == "disagree"
    )
    assert not [t for t, r in lab.sub.runs.items() if r.kind == "agent"]
    # 6. only now may student2 write its approach and run
    assert lab.call(
        student2,
        "write_approach_note",
        **{**note, "component_changed": "decay shape"},
        intent=second["intent"],
    )["ok"]
    assert lab.call(POSTDOC, "agree_approach", approach="A-003", decision="agreed")[
        "ok"
    ]
    submitted = lab.sub.submit_trial(
        student2,
        lab.parse("submit_trial", template="poisson", seeds=[0], approach="A-003"),
    )
    assert submitted["trials"]
    journal = [e["event"] for e in read_jsonl(lab.events.path)]
    assert journal.index("intent.notice") < journal.index(
        "trial.state"
    )  # the notice precedes the first trial of the journal
