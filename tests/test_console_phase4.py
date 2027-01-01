"""Phase 4's console pages (D-229): Findings, Library, Plan, the stage board and the digest search.

Each test runs the console in process (``test_console.Rig``) over a lab of the Phase 2 tests, for both consoles.
"""

from __future__ import annotations

import re

import pytest
from autoresearch.console import TEXT_FIELDS
from autoresearch.git_fetch import lab_git
from autoresearch.library import (
    AddEvidenceCard,
    Library,
    LibraryAdd,
    describe,
    fingerprint,
)
from autoresearch.records import (
    Digest,
    Direction,
    Finding,
    IdeaCard,
    IdeaNote,
    Memo,
    Subject,
    append_decision,
    find_record,
    write_record,
)
from autoresearch.sealed import read_sealed

from helpers import make_phase1
from test_console import EVIL, Rig, candidate
from test_findings import AUTHOR, NOW, READER, lab2, news, pushed, scored
from test_library import bibtex, library_lab

HIDDEN_ID = re.compile(r"(?<![A-Z])(?:[HL]|HB|HW)-[0-9]{6,}")
BOTH = pytest.mark.parametrize("who", ["professor", "stand_in"])
PAGES = (
    "/",
    "/findings",
    "/library",
    "/plan",
    "/digest",
    "/findings?q=zzz&problem=P-001",
    "/digest?q=zzz",
)


def rig_of(tmp_path, who, lab=None):
    rig = Rig(tmp_path / who, who, lab=lab)
    assert rig.login().status_code == 303
    return rig


class Who:
    """What the library's writers need of an agent."""

    lab_id = "student1-g1"


def with_library(lab, tmp_path):
    """Give a Phase 2 lab a library with a verified plain URL, an unverified arXiv entry and an evidence card whose claim is ``EVIL``."""
    root = tmp_path / "library"
    root.mkdir()
    lab_git(root, "init", "-q", "-b", "main")
    lab.sub.library = lib = Library(root, lab.sub.events)
    url = lib.add(Who(), LibraryAdd(identifier="https://example.org/p", bibtex=bibtex("blog2025", "A Blog Post", "Doe, Jane")), None)["key"]  # fmt: skip
    lib.add(Who(), LibraryAdd(identifier="1412.6980", bibtex=bibtex()), None)
    lib.verify_url(
        url, "professor", fingerprint(describe(url, lib.entries().entries[url]))
    )
    lib.evidence_card(Who(), AddEvidenceCard(key=url, place="Sec. 2", claim=EVIL))


@pytest.mark.parametrize("who", ["professor", "stand_in"])
def test_an_evidence_cards_place_is_filled(tmp_path, who):
    lab = lab2(tmp_path)
    with_library(lab, tmp_path)
    url = next(iter(lab.sub.library.entries().entries))
    lab.sub.library.evidence_card(Who(), AddEvidenceCard(key=url, place=f"see {{{{{scored(lab)}:rel_l2}}}}", claim="c"))  # fmt: skip
    page = rig_of(tmp_path, who, lab).get("/library").text
    assert "see 0.2 (evaluator" in page and "{{T-" not in page


def plant(lab):
    """Records of every kind the new pages show: a direction, a memo, an idea note and card, a digest and two findings (one with a hidden id in its text)."""
    write_record(lab.notebook, Direction(id="DIR-01", originator="professor", created_at=NOW, title="the direction", goal="find a faster solver"), "")  # fmt: skip
    write_record(lab.notebook, Memo(id="MEMO-0001", originator="postdoc", created_at=NOW, period={"start": NOW, "end": NOW}, refinements_underway=[{"approach": "A-001", "reason": "tune the rate"}], refinements_ended=[{"approach": "A-002", "reason": "ended by the rate test"}], direction_changes_waiting=[{"item": "DIR-01", "recommendation": "widen it"}]), "Memo body of the week.\n")  # fmt: skip
    write_record(lab.notebook, IdeaNote(id="N-0001", originator="student1-g1", created_at=NOW, idea="note open idea", belongs_to="P-001"), "")  # fmt: skip
    write_record(lab.notebook, IdeaNote(id="N-0002", originator="student1-g1", created_at=NOW, idea="note parked idea", belongs_to="P-001", status="parked"), "")  # fmt: skip
    card = {"title": "card title", "claim": "c", "why": "w", "expected_effect": {"metric": "m", "direction": "d", "size": "s"}, "kill_criterion": "k", "cheapest_test": "t"}  # fmt: skip
    write_record(lab.notebook, IdeaCard(id="I-0001", originator="postdoc", created_at=NOW, status="chosen", **card), "")  # fmt: skip
    write_record(lab.notebook, Digest(id="D-2026-12-14", originator="lab_manager", created_at=NOW, period={"start": NOW, "end": NOW}, facts={}), "Alpha digest text.\n")  # fmt: skip
    write_record(lab.notebook, Digest(id="D-2026-12-15", originator="lab_manager", created_at=NOW, period={"start": NOW, "end": NOW}, facts={}), "Beta digest text.\n")  # fmt: skip
    write_record(lab.notebook, Finding(id="F-0009", originator="student1-g1", created_at="2026-12-15T10:00:00Z", problems=["P-001"], claim="see H-000123 and L-000456 and HB-000007 and HW-000008", category="other", evidence_trial_ids=[scored(lab)], responses={"student2-g1": {"response": "disagree", "reason": "H-000777 says no", "at": NOW}}), "")  # fmt: skip
    append_decision(lab.decisions, kind="acceptance", by="lab_manager", target="C-P-001-01", value={"verdict": "accepted", "rounded_full_score": 0.1})  # fmt: skip


def fixture_lab(tmp_path):
    lab = lab2(tmp_path)
    with_library(lab, tmp_path)
    pushed(lab, claim="needle claim about the boundary loss")
    plant(lab)
    return lab


# ---------------------------------------------------------------------------------------- render


@BOTH
def test_every_new_page_renders_when_no_record_exists(tmp_path, who):
    rig = rig_of(tmp_path, who, make_phase1(tmp_path))
    for page in PAGES:
        response = rig.get(page)
        assert (
            response.status_code == 200
            and "<script" not in response.text
            and "style=" not in response.text
        ), page
    assert (
        "no reference library" in rig.get("/library").text
        and "No digest" in rig.get("/digest").text
    )


@BOTH
def test_every_new_page_renders_with_records_and_a_script_in_a_claim_is_inert(
    tmp_path, who
):
    lab = lab2(tmp_path)
    with_library(lab, tmp_path)
    pushed(
        lab,
        claim="<script>alert(document.cookie)</script> <img src=x onerror=alert(document.domain)>",
    )
    plant(lab)
    rig = rig_of(tmp_path, who, lab)
    seen = ""
    for page in PAGES:
        text = rig.get(page).text
        assert "<script" not in text and "<img" not in text and 'href="javascript' not in text and "‮" not in text and "\x1b" not in text, page  # fmt: skip
        seen += text
    assert (
        "&lt;script&gt;" in rig.get("/findings").text
        and "&lt;script&gt;" in rig.get("/library").text
    )
    assert all(w in seen for w in ("the direction", "Memo body of the week", "ended by the rate test", "note open idea", "card title", "Alpha digest text", "F-0009", "blog2025", "Sec. 2"))  # fmt: skip
    board = rig.get("/").text
    assert (
        all(
            f"{stage} (" in board for stage in ("open", "promoted", "parked", "dropped")
        )
        and "Idea board" in board
    )
    assert re.search(
        r"<th>open \(1\)</th><th>promoted \(1\)</th><th>parked \(1\)</th><th>dropped \(0\)</th>",
        board,
    )


def test_the_standins_pages_show_no_hidden_id_and_its_plan_log_only_the_allowlisted_kinds(
    tmp_path,
):
    lab = fixture_lab(tmp_path)
    standin, owner = (
        rig_of(tmp_path, "stand_in", lab),
        rig_of(tmp_path, "professor", lab),
    )
    seen = "".join(standin.get(p).text for p in PAGES)
    assert (
        not HIDDEN_ID.search(seen) and "&lt;hidden&gt;" in standin.get("/findings").text
    )
    assert (
        "budget_allocation" in standin.get("/plan").text
        and "acceptance" not in standin.get("/plan").text
    )
    assert (
        "acceptance" in owner.get("/plan").text
        and "H-000123" in owner.get("/findings").text
    )
    assert (
        standin.get("/findings?q=H-000123").text.count("<article>") == 0
    )  # a hidden id cannot be searched for


# ---------------------------------------------------------------------------------------- filters


@BOTH
def test_the_text_filters_of_findings_and_digest_narrow_the_lists_and_refuse_a_bad_filter(
    tmp_path, who
):
    rig = rig_of(tmp_path, who, fixture_lab(tmp_path))
    both, one = rig.get("/findings").text, rig.get("/findings?q=NEEDLE claim").text
    assert (
        both.count("<article>") == 2
        and one.count("<article>") == 1
        and "needle claim" in one
    )
    assert rig.get("/findings?problem=P-009").text.count("<article>") == 0
    digest = rig.get("/digest?q=beta").text
    assert "Beta digest text" in digest and "Alpha digest text" not in digest
    assert (
        "D-2026-12-15" in rig.get("/digest").text.split("D-2026-12-14")[0]
    )  # newest first
    for bad in ("/findings?q=" + "x" * 101, "/digest?q=%00", "/findings?q=%E2%80%AE"):
        assert rig.get(bad).status_code == 400, bad


# ---------------------------------------------------------------------------------------- mark as wrong


@BOTH
def test_mark_as_wrong_retracts_the_finding_and_tells_the_agents_that_cited_it(
    tmp_path, who
):
    lab = lab2(tmp_path)
    fid = pushed(lab)
    lab.call(READER, "respond_key_finding", finding=fid, response="use", reason="r")
    lab.flow.step()
    rig = rig_of(tmp_path, who, lab)
    fields = {
        "finding": fid,
        "reason": "WRONG-MARK: the seeds leaked",
        "button": "mark as wrong",
    }
    assert 'action="/retract"' in rig.get("/findings").text
    assert rig.post("/retract", fields).status_code == 403 and find_record(lab.notebook, Finding, fid)[0].status != "retracted"  # no CSRF token  # fmt: skip
    assert rig.act("/retract", **{**fields, "reason": " "}).status_code == 400
    assert rig.act("/retract", **fields).status_code == 200
    assert find_record(lab.notebook, Finding, fid)[0].status == "retracted"
    name = who.replace("_", "-")
    for agent in (READER, AUTHOR):
        assert (
            "WRONG-MARK" in news(lab, agent)["text"]
            and f"retracted by the {name}" in news(lab, agent)["text"]
        )
    assert (
        read_sealed(lab.sub.state_dir, fid).round == 2
    )  # the response that relied on it is open again
    assert 'action="/retract"' not in rig.get("/findings").text
    assert rig.act("/retract", **fields).status_code == 409  # a retraction is final
    assert rig.act("/retract", finding="F-9999", reason="x").status_code == 409


# ---------------------------------------------------------------------------------------- library


@BOTH
def test_the_library_page_adds_a_paper_as_the_professor_and_verifies_a_plain_url(
    tmp_path, who
):
    lab = library_lab(tmp_path)
    rig = rig_of(tmp_path, who, lab)
    fields = {
        "identifier": "https://example.org/paper",
        "bibtex": bibtex("blog2025", "A Blog Post", "Doe, Jane"),
    }
    assert rig.post("/library_add", fields).status_code == 403  # no CSRF token
    assert rig.act("/library_add", **fields).status_code == 200
    page = rig.get("/library").text
    assert (
        "blog2025" in page and "not verified" in page and 'action="/verify_url"' in page
    )
    assert (
        rig.act("/library_add", identifier="1412.6980").status_code == 200
    )  # looked up by the lab, as the tools do
    assert (
        "not verified" in rig.get("/library").text
        and len(lab.lib.entries().entries) == 2
    )
    assert rig.act("/library_add", identifier=" ").status_code == 400
    inputs = set(
        re.findall(
            r'<(?:textarea|input(?![^>]*type="hidden"))[^>]*name="([^"]+)"', page
        )
    )
    assert inputs == {"identifier", "bibtex"} <= set(TEXT_FIELDS)


def test_the_library_forms_do_not_exist_in_a_lab_before_phase_two(tmp_path):
    rig = rig_of(tmp_path, "professor", library_lab(tmp_path, phase=1))
    assert "no reference library" in rig.get("/library").text
    assert rig.act("/library_add", identifier="1412.6980").status_code == 404


# ---------------------------------------------------------------------------------------- CSRF


def test_post_without_a_csrf_token_is_refused_on_every_new_action(tmp_path):
    rig = rig_of(tmp_path, "professor", fixture_lab(tmp_path))
    for path in ("/retract", "/library_add", "/verify_url"):
        assert (
            rig.post(path, {"finding": "F-0001", "reason": "x"}).status_code == 403
        ), path


# ---------------------------------------------------------------------------------------- review probes (C4 review)


def test_standin_plan_hides_the_owners_reason_on_a_ranking_change_it_may_not_see(
    tmp_path,
):
    """The stand-in's Needs page hides a ranking_change proposal (STANDIN_HIDDEN_PROPOSALS); its Plan page must not show the owner's decision text on it."""
    lab = fixture_lab(tmp_path)
    ident = lab.sub.file_approval("postdoc", Subject(type="ranking_change", target="P-001", base="0" * 64, change={"proposal": "keys: [secret_ranking_key]"}), "n")  # fmt: skip
    append_decision(lab.decisions, kind="approval", by="professor", target=ident, value="approve", reason="SECRET-WEIGHT: rank by the case c7 error first", request_sha256=next(r for r, _ in lab.sub.approvals() if r.id == ident).sha256)  # fmt: skip
    plan = rig_of(tmp_path, "stand_in", lab).get("/plan").text
    assert "SECRET-WEIGHT" not in plan


def test_retracting_a_plain_finding_from_the_console_tells_its_author_and_the_postdoc(
    tmp_path,
):
    """A finding with route 'none' retracted by the professor: set_finding_status emits nothing and drops the reason."""
    lab = lab2(tmp_path)
    write_record(lab.notebook, Finding(id="F-0009", originator="student1-g1", created_at=NOW, problems=["P-001"], claim="plain claim", category="other", evidence_trial_ids=[scored(lab)]), "")  # fmt: skip
    rig = rig_of(tmp_path, "professor", lab)
    assert rig.act("/retract", finding="F-0009", reason="WRONG-PLAIN: seeds leaked", button="mark as wrong").status_code == 200  # fmt: skip
    assert rig.events("finding.retracted"), (
        "no event: neither the author nor the postdoc learns the professor retracted it"
    )
    assert any("WRONG-PLAIN" in str(e) for e in rig.events("finding.retracted"))


def test_library_add_checks_the_owners_text_before_any_lookup_leaves_the_node(tmp_path):
    """refuse_hidden_numbers runs in act, after Library.prepare has already sent the identifier to Crossref."""
    lab = library_lab(tmp_path)
    rig = rig_of(tmp_path, "professor", lab)
    got = rig.act("/library_add", identifier="10.1000/H-000123")
    assert got.status_code == 400 and lab.net.requests == []


def test_standin_new_pages_hold_no_ranking_key_no_unrounded_score_and_no_hidden_id(
    tmp_path,
):
    """Should pass: the existing stand-in leak scenario of test_console, over the new pages."""
    lab = fixture_lab(tmp_path)
    candidate(lab, 1, "accepted")
    lab.sub.file_approval("postdoc", Subject(type="ranking_change", target="P-001", base="0" * 64, change={"proposal": "keys: [secret_ranking_key]"}), "see H-000999")  # fmt: skip
    rig = rig_of(tmp_path, "stand_in", lab)
    seen = "".join(
        rig.get(p).text
        for p in (*PAGES, "/findings?q=hidden", "/digest?q=%22%3E%3Cscript%3E")
    )
    assert not re.search(r"(?<![A-Z])(?:[HL]|HB|HW)-[0-9]{6,}", seen)
    assert (
        "secret_ranking_key" not in seen
        and "0.123456789" not in seen
        and "<script" not in seen
    )
