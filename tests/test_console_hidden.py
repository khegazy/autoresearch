"""The owner's page of hidden numbers and the refusal of retyped ones (Q-UI-3 (b), decision D-076).

The labs are built by the real flow of ``tests/test_candidates.py`` (a nomination, its hidden runs, the acceptance test, the
release of the verdict), so the numbers on the page come from the lab's own functions. The expected numbers are worked out here
from the formula that makes the runs' scores, not read back through the code under test. Two labs are shared by the tests of
this module and only read from, apart from the messages some tests send: ``released`` (the verdict is released) and ``waiting``
(the verdict is reached, the release time has not come).
"""

from __future__ import annotations

import html
import re
import sys
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from autoresearch import console, rread
from autoresearch.console import (
    MAX_SIGNIFICANT,
    MIN_SIGNIFICANT,
    TEXT_FIELDS,
    fmt,
    shown_forms,
    typed_hidden_number,
)
from autoresearch.records import Question, list_records, read_decisions

from helpers import Clock
from test_candidates import (
    CASE_FACTOR,
    CASES,
    SEED_FACTOR,
    K,
    advance,
    make_lab,
    nominate,
    record,
    scores,
    verdict_of,
)
from test_console import Rig, question

CANDIDATE = "C-P-001-01"
BASE, RATIO = (
    0.0731,
    0.5,
)  # the best arm's score of case c1 and seed 0, and the challenger's ratio to it
FAKES = Path(__file__).parent / "fakes"


def built(tmp_path, release, ragged=False):
    """A lab with one nominated candidate whose hidden runs are all scored and whose verdict is reached (``not_judged`` if ``ragged``); ``release`` is ``evaluation.verdict_release_minutes``."""
    clock = Clock(datetime(2026, 12, 15, 10, 30, tzinfo=UTC))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(
            rread,
            "CHILD",
            [sys.executable, "-I", str(FAKES / "crafted_child.py"), str(rread.ROOT)],
        )
        lab = make_lab(
            tmp_path,
            clock=clock,
            evaluation={"verdict_release_minutes": release} if release else None,
        )
        nominate(lab)
        advance(lab, scores(challenger=RATIO, base=BASE))
        if (
            ragged
        ):  # five of six challenger runs: the acceptance test refuses a ragged grid
            path = next(lab.tools.candidate_dir.glob("*/*.json"))
            c = record(lab)
            c.challenger_runs = c.challenger_runs[:-1]
            path.write_text(c.model_dump_json())
        assert verdict_of(lab) == ("not_judged" if ragged else "accepted")
    lab.clock = clock
    return lab


@pytest.fixture(scope="module")
def released(tmp_path_factory):
    return built(tmp_path_factory.mktemp("released"), None)


@pytest.fixture(scope="module")
def waiting(tmp_path_factory):
    lab = built(tmp_path_factory.mktemp("waiting"), 60)
    assert not [d for d in read_decisions(lab.decisions.path) if d.kind == "acceptance"]
    return lab


def rig_for(tmp_path, lab, who="professor"):
    rig = Rig(tmp_path / who, who, lab=lab)
    assert rig.login().status_code == 303
    return rig


def expected(lab):
    """``{(arm, case, seed): score}``, from the formula that made the scores, and the shown statistic."""
    runs = {}
    for arm, factor in (("challenger", RATIO), ("best", 1.0)):
        for case, case_factor in CASE_FACTOR.items():
            for seed in range(K):
                runs[arm, f"problem.case={case}", seed] = (
                    BASE * case_factor * SEED_FACTOR[seed] * factor
                )
    return runs


def hidden_numbers(lab):
    """Every number the page shows as a float: the run scores, each arm's moments, the statistic and the bound."""
    runs, c = expected(lab), record(lab)
    values = [*runs.values(), c.statistic, c.bound]
    for arm in ("challenger", "best"):
        grid = np.array(
            [[runs[arm, f"problem.case={case}", s] for s in range(K)] for case in CASES]
        )
        for v in (grid.ravel(), np.log(grid).mean(axis=0)):
            values += [v.mean(), v.std(ddof=1)]
    return values


# ------------------------------------------------------------------------------ who sees the page, and when


def test_the_owner_sees_the_numbers_after_release_on_a_page_with_no_form_and_no_link_but_the_owners(
    tmp_path, released
):
    owner, c = rig_for(tmp_path, released), record(released)
    page = owner.get(f"/hidden/{CANDIDATE}")
    assert page.status_code == 200 and c.verdict == "accepted"
    assert (
        "<form" not in page.text
        and "<textarea" not in page.text
        and "<input" not in page.text
    )
    assert (
        not re.search(r'href="(?!/)', page.text)
        and "<script" not in page.text
        and "style=" not in page.text
    )
    for href in re.findall(
        r'<a href="([^"]*)"', page.text
    ):  # nothing but the owner's pages
        assert href == "/" or href.split("/")[1] in {
            p.strip("/") for p in console.PAGES
        } | {"experiments"}, href
    assert "owner only" in page.text and "never quote" in page.text.lower()
    for (arm, case, seed), score in expected(
        released
    ).items():  # one row per hidden run: one case, one seed
        assert re.search(rf"<td>{arm}</td><td>{re.escape(case)}</td><td>{seed}</td><td>H-[0-9]+</td><td>{fmt(score)}</td>", page.text), (arm, case, seed)  # fmt: skip
    for value in hidden_numbers(
        released
    ):  # per-arm mean and spread, the statistic and its bound, to 4 significant figures
        assert f"<td>{fmt(value)}</td>" in page.text, value
    assert (
        fmt(-np.log(2)) in page.text
        and fmt(c.bound) in page.text
        and c.statistic == pytest.approx(-np.log(2))
    )
    assert f'href="/hidden/{CANDIDATE}"' in owner.get("/leaderboard").text
    assert f'href="/hidden/{CANDIDATE}"' in owner.get("/experiments/A-001").text


def test_a_candidate_that_was_not_judged_shows_its_reason_and_no_number(
    tmp_path, tmp_path_factory
):
    lab = built(tmp_path_factory.mktemp("ragged"), None, ragged=True)
    page = rig_for(tmp_path, lab).get(f"/hidden/{CANDIDATE}")
    assert (
        page.status_code == 200
        and "not_judged" in page.text
        and record(lab).not_judged_reason in page.text
    )
    assert "the acceptance test did not run" in page.text and "<td>H-" not in page.text


def test_before_release_the_page_does_not_exist_and_an_unknown_id_looks_the_same(
    tmp_path, waiting
):
    owner, standin = rig_for(tmp_path, waiting), rig_for(tmp_path, waiting, "stand_in")
    assert record(waiting).verdict == "accepted"  # reached, not released
    answers = {path: owner.get(path) for path in (f"/hidden/{CANDIDATE}", "/hidden/C-P-001-02", "/hidden/C-P-009-01", "/hidden/nothing", "/hidden/H-000001", "/hidden")}  # fmt: skip
    answers |= {"standin": standin.get(f"/hidden/{CANDIDATE}")}
    assert {r.status_code for r in answers.values()} == {404}
    assert len({r.text for r in answers.values()}) == 1, {
        p: r.text for p, r in answers.items()
    }
    assert (
        len(
            {
                tuple(sorted((k, v) for k, v in r.headers.items() if k != "date"))
                for r in answers.values()
            }
        )
        == 1
    )
    assert "hidden" not in answers[f"/hidden/{CANDIDATE}"].text.lower() and CANDIDATE not in answers[f"/hidden/{CANDIDATE}"].text  # fmt: skip
    for page in ("/leaderboard", "/experiments/A-001"):  # no link either
        assert "/hidden" not in owner.get(page).text


def test_the_release_time_opens_the_page(tmp_path, tmp_path_factory):
    lab = built(tmp_path_factory.mktemp("opens"), 60)
    owner = rig_for(tmp_path, lab)
    assert owner.get(f"/hidden/{CANDIDATE}").status_code == 404
    lab.clock.advance(
        minutes=31
    )  # 03:01 in Los Angeles: the 03:00 release time has passed
    lab.tools.step()
    assert owner.get(f"/hidden/{CANDIDATE}").status_code == 200


@pytest.mark.parametrize("state", ["released", "waiting"])
def test_the_standin_never_gets_the_page_by_any_route_and_its_pages_show_no_trace(
    tmp_path, request, state
):
    lab = request.getfixturevalue(state)
    standin, unknown = (
        rig_for(tmp_path, lab, "stand_in"),
        rig_for(tmp_path / "u", lab, "stand_in"),
    )
    reference = unknown.get("/hidden/C-P-077-01")
    routes = [f"/hidden/{CANDIDATE}", f"/hidden/{CANDIDATE}/", f"/hidden/{CANDIDATE}.json", f"/hidden/{CANDIDATE}.csv", f"/hidden/{CANDIDATE}?format=csv", "/hidden", "/hidden/", f"/hidden/{CANDIDATE}%2f..", f"/export/{CANDIDATE}", f"/candidates/{CANDIDATE}"]  # fmt: skip
    for path in routes:
        got = standin.get(path)
        assert got.status_code == 404 and got.text == reference.text, path
    assert standin.act(f"/hidden/{CANDIDATE}").status_code == 404  # a POST
    assert (
        standin.post(f"/hidden/{CANDIDATE}", {"csrf": standin.csrf()}).text
        == reference.text
    )
    seen = ""
    for page in [p for p in console.PAGES if p not in ("/settings", "/pulls")] + ["/experiments/A-001", "/experiments/P-001", "/students/student1-g1"]:  # fmt: skip
        response = standin.get(page)
        if response.status_code == 200:
            seen += response.text
    assert "/hidden" not in seen and "Hidden detail" not in seen
    for value in hidden_numbers(lab):
        assert fmt(value) not in seen, value
    assert 'href="/hidden' not in standin.get("/leaderboard").text and 'href="/hidden' not in standin.get("/experiments/A-001").text  # fmt: skip


@pytest.mark.parametrize("who", ["professor", "stand_in"])
@pytest.mark.parametrize("state", ["released", "waiting"])
def test_the_approach_page_shows_a_candidates_commit_and_trials_always_and_its_verdict_only_after_release(
    tmp_path, request, state, who
):
    """D-285: from the record of a candidate only ``commit`` and ``trials``; the verdict and the rounded score as the leaderboard gives them; the owner's ``/hidden`` link only after release."""
    lab, c = request.getfixturevalue(state), record(request.getfixturevalue(state))
    rig, is_released = rig_for(tmp_path, lab, who), state == "released"
    page, board = rig.get("/experiments/A-001").text, rig.get("/leaderboard").text
    assert f"<code>{c.commit[:12]}</code>" in page and all(f'href="/trials/{x}"' in page for x in c.trials)  # fmt: skip
    assert ("<td>accepted</td>" in page) == is_released and ("<td>under_evaluation</td>" in page) == (not is_released)  # fmt: skip
    assert (f'href="/hidden/{CANDIDATE}"' in page) == (f'href="/hidden/{CANDIDATE}"' in board) == (is_released and who == "professor")  # fmt: skip
    assert 'href="/experiments/A-001"' in board
    assert (
        "accepted" in board
    ) == is_released  # the leaderboard says nothing of a verdict before release
    for shown in (page, board):
        assert not console.HIDDEN_ID.search(shown) and not any(fmt(v) in shown for v in hidden_numbers(lab))  # fmt: skip


def test_the_standins_approach_page_and_leaderboard_do_not_change_when_the_hidden_runs_start_and_end(
    tmp_path, monkeypatch
):
    """D-285, R-VIEW: before release the bytes of the stand-in's pages, with a report that names the candidate in them, are the same with hidden runs only made, with every one run and not yet scored, and with every one scored and the verdict reached. (A snapshot with the runs started and not ended would need the fixture's ``advance`` split in two; it is not taken.)"""
    monkeypatch.setattr(rread, "CHILD", [sys.executable, "-I", str(FAKES / "crafted_child.py"), str(rread.ROOT)])  # fmt: skip
    lab = make_lab(tmp_path / "lab", clock=Clock(datetime(2026, 12, 15, 10, 30, tzinfo=UTC)), evaluation={"verdict_release_minutes": 60})  # fmt: skip
    nominate(lab)
    lab.write_report("RP-002", candidates=[CANDIDATE], claim="CLAIM-OF-RP-002 {{C-P-001-01:full}}", summary="SUMMARY-OF-RP-002", tables={"cells": {"x": "{{C-P-001-01:full}}"}})  # fmt: skip
    standin = rig_for(tmp_path, lab, "stand_in")

    def pages():
        return [standin.get(p).text for p in ("/experiments/A-001", "/leaderboard")]

    made = pages()
    assert "<td>under_evaluation</td>" in made[0] and f"<code>{record(lab).commit[:12]}</code>" in made[0]  # fmt: skip
    assert (
        "CLAIM-OF-RP-002 {{C-P-001-01:full}}" in made[0]
    )  # a placeholder of an unreleased candidate stays as typed
    assert '"x": "{{C-P-001-01:full}} (verdict not released yet)"' in html.unescape(
        made[0]
    )  # so does one in the report's tables, with its note
    advance(lab, scores(challenger=RATIO, base=BASE), settle=False)
    assert pages() == made  # the runs ended, none scored
    advance(lab, scores(challenger=RATIO, base=BASE))
    assert verdict_of(lab) == "accepted" and not [d for d in read_decisions(lab.decisions.path) if d.kind == "acceptance"]  # fmt: skip
    assert pages() == made


def test_the_page_is_for_a_logged_in_owner_only(tmp_path, released):
    owner = Rig(tmp_path, "professor", lab=released)
    assert (
        owner.get(f"/hidden/{CANDIDATE}").headers["location"] == "/login"
    )  # no session: the login page, not the page


# ------------------------------------------------------------------------------ the refusal of retyped numbers


def variants(value):
    """The ways a hidden number might be typed again: as shown, longer, shorter (3 figures), with no leading zero, in scientific notation, as a percentage (of a value of size 1 or less), in wide digits, inside a sentence."""
    shown, wide = (
        fmt(abs(value)),
        str.maketrans("0123456789", "".join(chr(0xFF10 + d) for d in range(10))),
    )
    out = {f"{abs(value):.12g}", shown, f"{abs(value):#.3g}", f"{abs(value):.7g}", f"{abs(value):.3e}", f"{abs(value):.6E}", *([f"{100 * abs(value):.4g}%"] if abs(value) <= 1 else []), shown.translate(wide), f"the score was {shown}, which is poor", f"-{shown}"}  # fmt: skip
    return out | {x.replace("0.", ".", 1) for x in out if x.startswith("0.")}


def boxes(lab):
    """``(path, fields)`` for each owner text box, with ``{}`` where the typed text goes; the ids are real or absent, so only the refusal can answer 400 with its own words."""
    q = question(lab)
    return [
        ("/message", {"text": "{}"}), ("/answer", {"question": q, "text": "{}"}), ("/direction", {"title": "t", "goal": "{}"}),
        ("/direction", {"title": "{}", "goal": "g"}), ("/idea", {"idea": "{}", "belongs_to": "outside"}),
        ("/approval", {"request": "AP-0001", "sha256": "0" * 64, "button": "reject", "reason": "{}"}),
        ("/mark", {"report": "RP-001", "sha256": "0" * 64, "button": "reject", "reason": "{}"}),
        ("/clear", {"alert": "AL-0001", "reason": "{}"}), ("/raise", {"paths": "{}", "reason": "r"}),
        ("/raise", {"paths": "src/*.py", "data": "{}", "reason": "r"}), ("/raise", {"paths": "src/*.py", "reason": "{}"}),
    ]  # fmt: skip


def test_the_rule_refuses_every_way_of_typing_every_hidden_number(tmp_path, released):
    owner = rig_for(tmp_path, released)
    for value in hidden_numbers(released):
        for typed in variants(value):
            with pytest.raises(console.Refused) as error:
                owner.console.refuse_hidden_numbers({"text": typed})
            assert (
                error.value.status == 400
                and "a hidden-detail page shows" in error.value.message
            ), (value, typed)


def test_every_owner_text_box_refuses_a_hidden_number_and_nothing_is_sent(
    tmp_path, released
):
    owner, sent = rig_for(tmp_path, released), None
    todo = boxes(released)
    sent = len(released.posts)
    first = next(iter(expected(released).values()))
    for typed in (fmt(first), f"{first:.3e}", f"{-np.log(2):.4g}"):
        for path, fields in todo:
            got = owner.act(
                path,
                **{
                    k: f"see {typed} here" if v == "{}" else v
                    for k, v in fields.items()
                },
            )
            assert (
                got.status_code == 400 and "a hidden-detail page shows" in got.text
            ), (path, fields, typed)
    assert (
        owner.decisions("approval") == []
        and owner.decisions("mark") == []
        and len(released.posts) == sent
    )


def test_every_owner_text_box_accepts_unrelated_numbers(tmp_path, released):
    owner = rig_for(tmp_path, released)
    text = "Run 7 jobs, wait 12 minutes (2026-12-16), use 4096 steps and about 0.5 of P-001's budget; try lr 3e-4, 1/3, 25%."
    assert (
        typed_hidden_number(text, shown_forms(hidden_numbers(released))) is None
    )  # the sentence is unrelated
    for path, fields in boxes(released):
        got = owner.act(
            path, **{k: text if v == "{}" else v for k, v in fields.items()}
        )
        assert "a hidden-detail page shows" not in got.text, (path, fields)
    assert owner.act("/message", text=text).status_code == 200 and released.posts[-1][
        2
    ]["text"].endswith(text)
    assert owner.act("/direction", title="Faster", goal=text).status_code == 200
    assert owner.act("/idea", idea=text, belongs_to="outside").status_code == 200
    assert (
        owner.act("/answer", question=question(released), text=text).status_code == 200
    )
    for q in list_records(
        released.notebook, Question
    ):  # the thread cannot be read here, so an answered question stays open: close them, for the tests that share this lab
        if q.status == "open":
            assert owner.act("/close", question=q.id).status_code == 200


def test_the_waits_on_box_refuses_a_hidden_id_and_writes_nothing(
    tmp_path, released, monkeypatch
):
    """The professor's ``/waiting`` text reaches the students, so a hidden run id in it is refused as in every box of ``TEXT_FIELDS`` (R5-23)."""
    sub = released.sub
    monkeypatch.setattr(sub, "lab", sub.lab.model_copy(update={"lab": sub.lab.lab.model_copy(update={"phase": 3})}))  # fmt: skip
    owner = rig_for(tmp_path, released)
    got = owner.act(
        "/waiting",
        problem="P-001",
        waits_on="P-002: it needs H-000001 to be understood",
    )
    assert got.status_code == 400 and "H-000001" in got.text
    assert not [
        d for d in read_decisions(released.decisions.path) if d.kind == "waiting"
    ]


@pytest.mark.parametrize("phase", [None, 3])
def test_every_text_box_of_an_owner_page_is_listed_and_ids_and_hashes_are_not_checked(
    tmp_path, released, phase, monkeypatch
):
    """A field that carries text to an agent must be in ``TEXT_FIELDS``; the others hold ids and hashes, whose digits must not be refused.

    At phase 3 (the lab's own settings changed for this test) the problem's ``waits_on`` box exists, and is listed too (R5-23).
    """
    if phase:
        sub = released.sub
        monkeypatch.setattr(sub, "lab", sub.lab.model_copy(update={"lab": sub.lab.lab.model_copy(update={"phase": phase})}))  # fmt: skip
    owner = rig_for(tmp_path, released)
    if not list_records(
        released.notebook, Question
    ):  # the module's lab keeps its question for the next test, which asks too
        question(released)
    seen = set()
    for page in (
        "/",
        "/needs",
        "/message",
        "/digest",
        "/agents",
        "/leaderboard",
        "/experiments",
        "/meetings",
        "/timeline",
        "/findings",
        "/library",
        "/plan",
    ):
        seen |= set(
            re.findall(
                r'<(?:textarea|input(?![^>]*type="hidden"))[^>]*name="([^"]+)"',
                owner.get(page).text,
            )
        )
    # belongs_to is an id, checked by FlowTools.post_idea_note; q is the text filter of a GET form, which reaches no agent; this lab has no
    # library, so the library's two boxes (identifier, bibtex) are listed by tests/test_console_phase4.py instead
    unseen = {"identifier", "bibtex"} | ({"waits_on"} if not phase else set())
    assert seen == (set(TEXT_FIELDS) - unseen) | {"belongs_to", "q"}
    digits = re.sub(
        r"\D", "", repr(next(iter(expected(released).values())))
    )  # the digits of a hidden number, as a hash
    got = owner.act(
        "/approval", request=f"X-{digits}", sha256=(digits * 64)[:64], button="approve"
    )
    assert "a hidden-detail page shows" not in got.text


def test_the_refusal_applies_to_released_candidates_only_and_to_the_owner_only(
    tmp_path, released, waiting
):
    typed = fmt(next(iter(expected(waiting).values())))
    before = rig_for(
        tmp_path / "a", waiting
    )  # nothing is released here: no number is shown anywhere, so none is refused
    assert before.act("/message", text=f"the score {typed}").status_code == 200
    standin = rig_for(
        tmp_path / "b", released, "stand_in"
    )  # an agent: a refusal for it could show that hidden numbers exist
    assert standin.act("/message", text=f"the score {typed}").status_code == 200
    assert (
        rig_for(tmp_path / "c", released)
        .act("/message", text=f"the score {typed}")
        .status_code
        == 400
    )


# ------------------------------------------------------------------------------ the rule's pieces


def spellings(value):
    """Every way of writing a rounding or a truncation of ``value`` to 3 to 17 figures, from the text of its digits: ``(figures, text)``; the percentage form carries ``%`` and exponent forms are scientific."""
    digits = (
        Decimal(repr(abs(float(value)))).as_tuple()
    )  # the shortest text that reads back as the value, as the rule truncates it
    exponent = (
        len(digits.digits) + digits.exponent - 1
    )  # the power of ten of the first digit
    for d in range(MIN_SIGNIFICANT, MAX_SIGNIFICANT + 1):
        cut = "".join(map(str, digits.digits[:d])).ljust(d, "0")
        for typed in (
            f"{abs(value):.{d - 1}e}",
            f"{cut[0]}.{cut[1:]}e{exponent}",
        ):  # rounded, truncated
            plain = format(Decimal(typed), "f")
            yield d, typed
            yield d, plain
            yield d, plain.replace("0.", ".", 1) if plain.startswith("0.") else plain
            yield (
                d,
                f"{Decimal(typed).scaleb(2):f}%" if abs(value) <= 1 else plain,
            )  # a percentage, with its sign


def test_every_rounding_truncation_percentage_exponent_and_wide_digit_form_of_every_shown_value_is_refused(
    tmp_path, released
):
    forms, wide = (
        shown_forms(hidden_numbers(released)),
        str.maketrans("0123456789", "".join(chr(0xFF10 + d) for d in range(10))),
    )
    owner = rig_for(tmp_path, released)
    for value in hidden_numbers(released):
        for d, typed in spellings(value):
            assert typed_hidden_number(f"is {typed}.", forms), (value, d, typed)
        for typed in (
            f"{abs(value):.{MIN_SIGNIFICANT - 1}e}",
            f"{abs(value):.5g}",
        ):  # through the console, with wide digits and a sign
            with pytest.raises(console.Refused, match="a hidden-detail page shows"):
                owner.console.refuse_hidden_numbers(
                    {"text": f"-{typed.translate(wide)}"}
                )


def test_the_digits_of_every_shown_value_at_another_size_are_accepted(released):
    """A shown value's 4 figures times 10 to the power -3, -1, 1 or 3 (not 0 or 2, the value and its percentage)."""
    values = hidden_numbers(released)
    forms = shown_forms(values)
    for value in values:
        for shift in (-3, -1, 1, 3):
            typed = f"{Decimal(f'{abs(value):.3e}').scaleb(shift):E}"
            assert typed_hidden_number(typed, forms) is None, (value, typed)


@pytest.mark.parametrize(
    ("typed", "refused"),
    [("0.1234", True), (".1234", True), ("0.123", True), ("0.12340", True), ("1.234e-1", True), ("12.34%", True), ("12.34", True), ("12.3", True),
     ("123", False), ("1.234", False), ("1234", False), ("0.01234", False), ("12.3e3", False), ("0.12", False), ("0.1235", False), ("0.123401", False)],
)  # fmt: skip
def test_a_typed_number_is_refused_only_when_its_size_and_its_digits_both_match(
    typed, refused
):
    assert (typed_hidden_number(typed, shown_forms([0.1234])) is not None) == refused


def test_a_value_is_matched_as_a_percentage_only_when_it_is_at_most_one():
    forms = shown_forms([0.256, 2.56])
    assert [
        typed_hidden_number(t, forms)
        for t in ("256", "25.6", "2.56", "0.256", "2.56e2")
    ] == [None, "25.6", "2.56", "0.256", None]


def test_a_value_of_exactly_one_half_does_not_refuse_5_or_50_but_refuses_its_longer_forms():
    forms = shown_forms([0.5])
    for typed in ("5", "50", "0.5", ".5", "0.50", "500", "5000"):
        assert typed_hidden_number(f"use {typed} steps", forms) is None, typed
    for typed in ("0.500", "50.0", "5.00e-1", "0.5000000", "50.00%"):
        assert typed_hidden_number(f"use {typed} steps", forms) == typed.rstrip("%"), (
            typed
        )


def test_a_number_beyond_17_figures_is_compared_by_its_first_17():
    forms = shown_forms([0.0731])
    assert (
        typed_hidden_number("0.07310000000000000000001", forms)
        and typed_hidden_number("0.0731000000000001", forms) is None
    )


def test_the_false_refusals_of_plain_integers_stay_few_however_many_values_are_shown():
    """The review's simulation (16 Dec 2026): log-normal hidden values, how many of the integers 100 to 999 are refused. Digits alone refused 15 %, 50 % and 91 % after 100, 500 and 2000 values."""
    rng, refused = np.random.default_rng(0), {}
    for n in (100, 500, 2000):
        forms = shown_forms(rng.lognormal(-2, 1.5, n))
        refused[n] = (
            sum(
                typed_hidden_number(str(i), forms) is not None for i in range(100, 1000)
            )
            / 900
        )
    print(refused)
    assert refused[2000] < 0.05 and refused[100] < 0.05 and refused[500] < 0.05, refused


def test_the_limits_are_those_the_docstring_gives(tmp_path, released):
    """What the rule cannot catch, so that a change which starts to catch it is noticed and the docs follow."""
    owner = rig_for(tmp_path, released)
    value = next(iter(expected(released).values()))
    shown = fmt(value)  # 0.0731
    for evasion in (
        "about a third of the best arm",
        "zero point zero seven three one",
        f"{shown[:4]} {shown[4:]}",
        shown[:5],
        "731",
        "7310",
    ):  # words, a split number, 2 figures, no decimal point or a scaling by 10 or 1000
        assert (
            "a hidden-detail page shows" not in owner.act("/message", text=evasion).text
        ), evasion


# ------------------------------------------------------------------------------ the review's tests (adversarial review of D-076)


def test_a_lab_id_whose_digits_match_a_hidden_number_is_not_refused(tmp_path, released):
    """An id such as ``T-000731`` has the digits of the hidden 0.0731 but names a record; the owner cannot write it another way."""
    owner = rig_for(tmp_path, released)
    key = "731"  # the digits of BASE, the best arm's score of case c1 and seed 0
    for text in (f"look at T-000{key} and A-{key}", f"see C-P-001-01 and P-{key}"):
        assert owner.act("/message", text=text).status_code == 200, text
    assert (
        owner.act("/message", text=f"T-000{key} scored {fmt(BASE)}").status_code == 400
    )  # the number itself still is


def test_a_hidden_run_id_or_hidden_case_is_refused_as_the_numbers_are(
    tmp_path, released
):
    """The page also shows run ids (an ``H-`` id counts the hidden runs) and the hidden cases' overrides; the owner's answer was "any number shown on that page"."""
    owner, c = rig_for(tmp_path, released), record(released)
    run = c.challenger_runs[0]
    case = released.sub.runs[run].overrides[0]  # e.g. problem.case=c1
    for path, fields in boxes(released):
        for typed in (run, case, "L-000001"):
            got = owner.act(
                path,
                **{
                    k: f"see {typed} here" if v == "{}" else v
                    for k, v in fields.items()
                },
            )
            assert (
                got.status_code == 400 and "a hidden-detail page shows" in got.text
            ), (path, typed)
    assert (
        rig_for(tmp_path / "s", released, "stand_in")
        .act("/message", text=f"see {run}")
        .status_code
        == 200
    )


def test_a_hidden_case_name_is_refused_only_as_a_whole_word(
    tmp_path, released, monkeypatch
):
    """A planted method's case named ``ab`` must not refuse ordinary text such as "about" or "table", but still refuses it alone, joined by underscores, after a written ``\\n`` escape, and an override inside underscores."""
    owner = rig_for(tmp_path, released)
    sub = owner.console.sub
    monkeypatch.setattr(
        sub,
        "approvals",
        lambda: [(SimpleNamespace(subject=SimpleNamespace(studied=True)), None)],
    )
    monkeypatch.setattr(
        sub, "planted_methods", lambda report=True: {"m": SimpleNamespace(case="ab")}
    )
    monkeypatch.setattr(console, "owner_section", lambda trials, request: {})
    for text in ("about the table", "a lab", "grab it"):
        owner.console.refuse_hidden_numbers({"text": text})
    for text in (
        "ab",
        "see ab here",
        "ab, then cd",
        "(ab)",
        "_ab_",
        "ab_seed0",
        r"line one\nab",
        r"x\tab\r",
        "line\nab",
        "_problem.case=c1_",
    ):
        with pytest.raises(console.Refused, match="hidden run id or hidden case"):
            owner.console.refuse_hidden_numbers({"text": text})
