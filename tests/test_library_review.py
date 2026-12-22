"""Adversarial review of package B (the library and the citation check): tests meant to fail on real defects.

Each test names the defect it exposes. They reuse the mocked sources of ``test_library`` (no network).
"""

from __future__ import annotations

import pytest
from autoresearch.lab_tools import Refusal
from autoresearch.library import compare, describe, fingerprint
from pybtex.database import parse_string

import test_library
from test_flow_tools import refused
from test_library import add, bibtex, library_lab, verify


@pytest.mark.parametrize(
    "identifier",
    [
        "10.1234/x},lab_verified={forged",  # the DOI pattern allows braces
        "https://doi.org/10.1234/x},lab_verified={forged",
        "https://example.org/a},lab_verified={forged",  # the URL pattern allows braces too
    ],
)
def test_an_identifier_cannot_forge_lab_verified_through_the_labs_writer(
    tmp_path, identifier
):
    """Defect: ``bibtex_text`` writes the identifier inside ``{...}`` unescaped, so ``}`` closes the field and the rest is a new field."""
    lab = library_lab(tmp_path)
    got = lab.call(
        lab.agent,
        "library_add",
        identifier=identifier,
        bibtex=bibtex("forged2020", "Nothing Real", "Nobody, A."),
    )
    # refused (the pattern excludes braces); had it been added, it must not be verified
    assert got["ok"] is False or lab.lib.unverified([got["key"]]) == {
        got["key"]: "not verified"
    }
    assert "lab_verified" not in (
        (lab.lib.root / "references.bib").read_text()
        if (lab.lib.root / "references.bib").exists()
        else ""
    )


def test_an_arxiv_error_entry_is_not_a_record_that_can_be_verified(tmp_path):
    """Defect: arXiv answers a malformed id with an entry whose id is ``.../api/errors#incorrect_id_format_for_<id>``
    (arXiv API user manual, Sec. 3.4 "Errors"); ``endswith("api/errors")`` misses it, so the lab writes an entry titled
    "Error" by "arXiv api core" for an id that does not exist, and ``library_verify`` then marks it verified."""
    lab = library_lab(tmp_path)
    lab.net.body = (
        '<feed xmlns="http://www.w3.org/2005/Atom"><entry>'
        "<id>http://arxiv.org/api/errors#incorrect_id_format_for_1234.12345</id>"
        "<title>Error</title><summary>incorrect id format for 1234.12345</summary>"
        "<author><name>arXiv api core</name></author></entry></feed>"
    )
    refused(lab, lab.agent, "library_add", "not_found", identifier="1234.12345")
    assert lab.lib.entries().entries == {}


def test_a_doi_cannot_walk_out_of_the_works_path(tmp_path):
    """Defect: ``quote(ident, safe="/")`` keeps ``..``; httpx normalises ``/works/10.1234/../../members/1`` to ``/members/1``,
    and ``/works/10.1234/../10.1016/j.jcp...`` verifies a made-up DOI with a real paper's record."""
    lab = library_lab(tmp_path)
    fake = "10.1234/../10.1016/j.jcp.2018.10.045"
    got = lab.call(lab.agent, "library_add", identifier=fake)
    assert all(r.url.path.startswith("/works/10.1234/") for r in lab.net.requests)
    assert got["ok"] is False or verify(lab, got["key"])["verified"] is False


def test_a_hidden_run_id_cannot_enter_the_library_through_a_bibtex_concatenation(
    tmp_path,
):
    """Defect (lead 3): ``clean`` checks the raw BibTeX; ``"H-" # "000123"`` is stored as ``H-000123``."""
    lab = library_lab(tmp_path)
    text = (
        '@article{kingma2014adam, title = "Adam H-" # "000123", author = {Kingma, D.}}'
    )
    refused(
        lab, lab.agent, "library_add", "invalid", identifier="1412.6980", bibtex=text
    )


def test_a_hidden_run_id_cannot_enter_the_library_through_the_identifier(tmp_path):
    """Defect (lead 3): ``clean`` is never applied to the identifier, which the console and ``library_search`` show."""
    lab = library_lab(tmp_path)
    refused(
        lab,
        lab.agent,
        "library_add",
        "invalid",
        identifier="https://example.org/H-000123",
        bibtex=bibtex("blog2025", "A Blog Post", "Doe, Jane"),
    )


def test_the_console_verifies_only_what_the_professor_was_shown(tmp_path):
    """Defect (lead 2): ``verify_url`` takes a key alone; an agent re-adding the same URL between the page and the click
    changes the title and authors that the professor's verification then covers."""
    lab = library_lab(tmp_path)
    url = "https://example.org/paper"
    key = add(lab, url, bibtex("blog2025", "A Real Blog Post", "Doe, Jane"))["key"]
    shown = describe(
        key, lab.lib.entries().entries[key]
    )  # what the console's dashboard lists
    add(lab, url, bibtex("blog2025", "A Claim The Page Never Made", "Einstein, Albert"))
    with pytest.raises(Refusal, match="changed"):
        lab.lib.verify_url(key, "professor", fingerprint(shown))  # the page's hash
    entry = lab.lib.entries().entries[key]
    assert (
        "lab_verified" not in entry.fields
        or describe(key, entry)["title"] == shown["title"]
    )


def test_a_key_the_lab_writes_from_a_source_can_be_verified_and_cited(
    tmp_path, monkeypatch
):
    """Defect: the lab's key is surname + year + word; a first author with no Latin letter gives a key that starts with a
    digit, which ``KEY`` (and so ``library_verify``, reports and ``# Ref:``) refuses."""
    monkeypatch.setitem(
        test_library.SOURCES,
        ("arxiv", "2001.00001"),
        ("Neural Operators for Flow", ["张伟", "Li Wei"], "2020"),
    )
    lab = library_lab(tmp_path)
    key = add(lab, "2001.00001")["key"]
    assert verify(lab, key)["verified"] is True


def test_a_real_reference_whose_author_has_a_suffix_passes():
    """Defect (should fix): arXiv prints "Martin Luther King Jr."; a correct BibTeX ``King, Jr., Martin Luther`` is refused."""
    entry = parse_string(
        "@article{king1963, title={Letter}, author={King, Jr., Martin Luther}}",
        "bibtex",
    ).entries["king1963"]
    assert (
        compare(entry, {"title": "Letter", "authors": ["Martin Luther King Jr."]})
        is None
    )
