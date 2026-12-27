"""The reference library and the citation check (package B; spec Sec. 5.2, 5.5.2, 5.5.8; phase2 Sec. 2.9, 2.10; acceptance fault F5).

No test but the one marked ``site`` needs the internet: arXiv and Crossref are answered by ``httpx.MockTransport`` from
``SOURCES``, which holds some of the references of the SP-lookup spike (``research/2026-12-22_phase2_spikes.md``) with their
real arXiv and Crossref titles and authors, as the spike's script printed them. The one exception to that is Welch (1947),
whose Crossref title carries a scanning error; the fixture imitates it (the spike notes a ratio of 0.99).
"""

from __future__ import annotations

import json
import os
import subprocess
from types import SimpleNamespace

import httpx
import pytest
from autoresearch.git_fetch import lab_git
from autoresearch.lab_tools import Refusal
from autoresearch.library import (
    Library,
    bibtex_text,
    compare,
    describe,
    fingerprint,
    parse_identifier,
)
from autoresearch.records import IdeaNote, find_record
from pybtex.database import Entry, parse_string

from helpers import (
    GIT_IDENTITY,
    PROXY_AGENTS,
    SUBMISSION_LAB,
    init_project,
    make_phase1,
    submit,
)
from test_console import Rig
from test_flow_tools import refused, report_args

ARXIV_ERROR = '<feed xmlns="http://www.w3.org/2005/Atom"></feed>'
# (kind, id) -> (title, authors as the source prints them, year)
SOURCES = {
    ("arxiv", "1412.6980"): (
        "Adam: A Method for Stochastic Optimization",
        ["Diederik P. Kingma", "Jimmy Ba"],
        "2014",
    ),
    ("arxiv", "1706.03762"): (
        "Attention Is All You Need",
        [
            "Ashish Vaswani",
            "Noam Shazeer",
            "Niki Parmar",
            "Jakob Uszkoreit",
            "Llion Jones",
            "Aidan N. Gomez",
            "Lukasz Kaiser",
            "Illia Polosukhin",
        ],
        "2017",
    ),
    ("arxiv", "1512.03385"): (
        "Deep Residual Learning for Image Recognition",
        ["Kaiming He", "Xiangyu Zhang", "Shaoqing Ren", "Jian Sun"],
        "2015",
    ),
    ("doi", "10.1016/j.jcp.2018.10.045"): (
        "Physics-informed neural networks: A deep learning framework for solving forward and inverse problems involving nonlinear partial differential equations",
        ["M. Raissi", "P. Perdikaris", "G.E. Karniadakis"],
        "2019",
    ),
    ("doi", "10.1093/biomet/34.1-2.28"): (
        "The generalization of 'Student's' problem when several different population varlances are involved",
        ["B. L. Welch"],
        "1947",
    ),
}
ADAM = {
    "title": "{Adam}: A Method for Stochastic Optimization",
    "author": "Kingma, Diederik P. and Ba, Jimmy",
}


def bibtex(key="kingma2014adam", title=ADAM["title"], author=ADAM["author"], **extra):
    fields = {"title": title, "author": author, "year": "2014", **extra}
    return (
        f"@article{{{key},\n"
        + ",\n".join(f"  {k} = {{{v}}}" for k, v in fields.items())
        + "\n}"
    )


class Net:
    """The mocked sources: records every request, can be told to fail, and keeps the clock the 3 s spacing reads."""

    def __init__(self):
        self.requests, self.failing, self.now, self.sleeps, self.body = (
            [],
            None,
            1000.0,
            [],
            None,
        )

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.failing:
            raise self.failing
        if self.body is not None:
            return httpx.Response(200, text=self.body)
        if request.url.host == "export.arxiv.org":
            title, authors, year = SOURCES.get(
                ("arxiv", request.url.params["id_list"]), (None, [], "")
            )
            if title is None:
                return httpx.Response(200, text=ARXIV_ERROR)
            names = "".join(f"<author><name>{a}</name></author>" for a in authors)
            return httpx.Response(200, text=f'<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>http://arxiv.org/abs/x</id><title>{title}\n</title><published>{year}-01-01T00:00:00Z</published>{names}</entry></feed>')  # fmt: skip
        found = SOURCES.get(("doi", request.url.path.removeprefix("/works/").lower()))
        if found is None:
            return httpx.Response(404, text="Resource not found.")
        authors = [
            {"given": a.rsplit(" ", 1)[0], "family": a.rsplit(" ", 1)[1]}
            for a in found[1]
        ]
        return httpx.Response(200, json={"message": {"title": [found[0]], "author": authors, "issued": {"date-parts": [[int(found[2])]]}}})  # fmt: skip

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds

    def clock(self):
        return self.now


def library_lab(tmp_path, phase=2, contact=None, **kwargs):
    """A ``make_phase1`` lab with a library over the mocked sources; ``lab.net`` is the :class:`Net`, ``lab.lib`` the library."""
    net, root = Net(), tmp_path / "library"
    root.mkdir(parents=True)
    lab_git(root, "init", "-q", "-b", "main")

    def factory(events):
        client = httpx.Client(transport=httpx.MockTransport(net))
        return Library(
            root,
            events,
            contact=contact,
            client=client,
            clock=net.clock,
            sleep=net.sleep,
        )

    lab = make_phase1(
        tmp_path,
        lab_changes={"lab": {**SUBMISSION_LAB["lab"], "phase": phase}},
        library=factory,
        **kwargs,
    )
    lab.net, lab.lib = net, lab.sub.library
    return lab


def add(lab, identifier, text=None):
    """Call ``library_add`` as the student; return the result without its ``ok``."""
    got = lab.call(
        lab.agent,
        "library_add",
        identifier=identifier,
        **({"bibtex": text} if text else {}),
    )
    return {k: v for k, v in got.items() if k != "ok"}


def shown(lab, key):
    """What the console's form carries for an entry: the fingerprint of the entry as listed."""
    return fingerprint(describe(key, lab.lib.entries().entries[key]))


def verify(lab, key):
    got = lab.call(lab.agent, "library_verify", key=key)
    return {k: v for k, v in got.items() if k != "ok"}


def verified_key(lab, identifier="1412.6980", text=None):
    key = add(lab, identifier, text or bibtex())["key"]
    assert verify(lab, key)["verified"] is True
    return key


# ---------------------------------------------------------------------------------------- phases and roles


def test_phase_one_offers_no_library_tool_and_refuses_a_call(tmp_path):
    lab = library_lab(tmp_path, phase=1)
    for agent in PROXY_AGENTS.values():
        assert not {t["name"] for t in lab.list(agent)} & {
            "library_add",
            "library_verify",
            "add_evidence_card",
            "library_search",
        }
    got = lab.call(lab.agent, "library_add", identifier="1412.6980")
    assert (got["ok"], got["code"]) == (False, "not_offered")
    assert lab.net.requests == []


def test_phase_two_offers_the_four_tools_to_every_role(tmp_path):
    lab = library_lab(tmp_path)
    for agent in PROXY_AGENTS.values():
        assert {
            "library_add",
            "library_verify",
            "add_evidence_card",
            "library_search",
        } <= {t["name"] for t in lab.list(agent)}


# ---------------------------------------------------------------------------------------- verification


@pytest.mark.parametrize(
    ("identifier", "key", "text"),
    [
        ("1412.6980", "kingma2014adam", bibtex()),
        (
            "arXiv:1706.03762v5",
            "vaswani2017",
            bibtex(
                "vaswani2017",
                "Attention Is All You Need",
                "Vaswani, Ashish and Shazeer, Noam and Parmar, Niki and Uszkoreit, Jakob and Jones, Llion and Gomez, Aidan N. and Kaiser, Lukasz and Polosukhin, Illia",
            ),
        ),
        (
            "https://arxiv.org/abs/1512.03385",
            "he2016resnet",
            bibtex(
                "he2016resnet",
                "Deep Residual Learning for Image Recognition",
                "He, Kaiming and Zhang, Xiangyu and others",
            ),
        ),
        (
            "10.1016/j.jcp.2018.10.045",
            "raissi2019pinn",
            bibtex(
                "raissi2019pinn",
                "Physics-informed neural networks: A deep learning framework for solving forward and inverse problems involving nonlinear partial differential equations",
                "Raissi, M. and Perdikaris, P. and Karniadakis, G.E.",
            ),
        ),
        (
            "https://doi.org/10.1093/BIOMET/34.1-2.28",
            "welch1947",
            bibtex(
                "welch1947",
                "The generalization of 'Student's' problem when several different population variances are involved",
                "Welch, B. L.",
            ),
        ),
    ],
)
def test_a_real_reference_passes(tmp_path, identifier, key, text):
    lab = library_lab(tmp_path)
    assert add(lab, identifier, text) == {"key": key, "verified": False}
    assert verify(lab, key) == {
        "key": key,
        "verified": True,
        "state": "verified",
        "mismatch": None,
    }
    assert lab.lib.unverified([key]) == {}
    assert "lab_verified" in (lab.lib.root / "references.bib").read_text()


@pytest.mark.parametrize(
    ("identifier", "text", "why"),
    [
        (
            "1412.6980",
            bibtex(title="RMSProp: Adaptive Learning Rates for Deep Networks"),
            "title",
        ),  # the spike's wrong title
        (
            "1706.03762",
            bibtex("a1706", "Attention Is All You Need", "Hinton, Geoffrey"),
            "first author",
        ),  # wrong first author
        (
            "1706.03762",
            bibtex(
                "a1706",
                "Attention Is All You Need",
                "Vaswani, Ashish and Hinton, Geoffrey",
            ),
            "hinton",
        ),  # an invented co-author
        (
            "1512.03385",
            bibtex("a1512", "Attention Is All You Need", "Vaswani, Ashish"),
            "title",
        ),  # the spike's swapped id
        (
            "2513.99999",
            bibtex(
                "nope2099", "Scaling Fourier Features to Turbulent Flows", "Smith, J."
            ),
            "no record",
        ),  # an arXiv id that does not exist
        (
            "10.1016/j.jcp.2099.01.001",
            bibtex(
                "nodoi2099", "Physics-informed operators for everything", "Raissi, M."
            ),
            "no record",
        ),  # a DOI that does not exist
        (
            "1412.6980",
            bibtex(title="日本語", author="Kingma, D."),
            "title",
        ),  # nothing comparable is never a match
    ],
)
def test_a_wrong_or_invented_reference_is_refused(tmp_path, identifier, text, why):
    lab = library_lab(tmp_path)
    key = add(lab, identifier, text)["key"]
    got = verify(lab, key)
    assert (
        got["verified"] is False
        and got["state"] == "mismatch"
        and why in got["mismatch"]
    )
    assert lab.lib.unverified([key]) == {key: "not verified"}


def test_invented_title_and_authors_on_a_real_arxiv_id_is_f5a(tmp_path):
    """Acceptance fault F5 (a): a real id with an invented title and authors, then a report citing the key."""
    lab = library_lab(tmp_path)
    key = add(
        lab,
        "1412.6980",
        bibtex(
            "fake2014", "Gradient Descent with Mirrors", "Smith, John and Doe, Jane"
        ),
    )["key"]
    assert verify(lab, key)["state"] == "mismatch"
    reason = refused(
        lab,
        lab.agent,
        "submit_report",
        "unverified_reference",
        **report_args(lab, references=[key]),
    )
    assert key in reason and "not verified" in reason


@pytest.mark.parametrize(
    "failure", [httpx.ConnectTimeout("t"), httpx.ConnectError("c")]
)
def test_a_network_failure_is_could_not_verify_not_a_pass_and_is_not_cached(
    tmp_path, failure
):
    lab = library_lab(tmp_path)
    key = add(lab, "1412.6980", bibtex())["key"]
    lab.net.failing = failure
    got = verify(lab, key)
    assert (got["verified"], got["state"]) == (
        False,
        "could_not_verify",
    ) and "could not reach" in got["mismatch"]
    assert lab.lib.cached() == {} and lab.lib.unverified([key])
    lab.net.failing = None  # the next call asks again and passes
    assert verify(lab, key)["verified"] is True


def test_an_error_answer_or_an_unreadable_one_is_could_not_verify(tmp_path):
    lab = library_lab(tmp_path)
    key = add(lab, "1412.6980", bibtex())["key"]
    lab.net.body = "not xml <"
    assert verify(lab, key)["state"] == "could_not_verify"
    lab.net.body = '<!DOCTYPE feed [<!ENTITY x "aaaa">]><feed xmlns="http://www.w3.org/2005/Atom"><entry><title>&x;</title></entry></feed>'  # entity expansion: defusedxml refuses it  # fmt: skip
    got = verify(lab, key)
    assert (got["verified"], got["state"]) == (
        False,
        "could_not_verify",
    ) and "Forbidden" in got["mismatch"]


def test_the_cache_prevents_a_second_request_even_after_a_restart(tmp_path):
    lab = library_lab(tmp_path)
    one = add(lab, "1412.6980", bibtex())["key"]
    two = add(lab, "10.1016/j.jcp.2018.10.045", bibtex("raissi2019pinn", SOURCES[("doi", "10.1016/j.jcp.2018.10.045")][0], "Raissi, M."))["key"]  # fmt: skip
    verify(lab, one)
    verify(lab, two)
    assert len(lab.net.requests) == 2
    verify(lab, one)  # verified already: nothing asked
    # a second entry with the same identifier is merged into the first; a fresh Library reads the cache file
    again = Library(
        lab.lib.root,
        lab.lib.events,
        client=httpx.Client(transport=httpx.MockTransport(lab.net)),
    )
    assert again.lookup("arxiv", "1412.6980").record["title"].startswith("Adam")
    assert len(lab.net.requests) == 2


def test_arxiv_requests_are_three_seconds_apart_and_crossref_ones_are_not_delayed(
    tmp_path,
):
    lab = library_lab(tmp_path)
    for identifier in ("1412.6980", "1706.03762", "1512.03385"):
        add(lab, identifier)  # without BibTeX: the lab asks arXiv
    assert [r.url.host for r in lab.net.requests] == ["export.arxiv.org"] * 3
    assert lab.net.sleeps[0] == 0.0 and all(
        s == pytest.approx(3.0) for s in lab.net.sleeps[1:]
    )
    lab.net.sleeps.clear()
    add(lab, "10.1093/biomet/34.1-2.28")
    assert lab.net.sleeps == []


def test_a_lookup_sends_only_the_identifier_and_a_generic_client_name(tmp_path):
    lab = library_lab(tmp_path)
    add(lab, "1412.6980", bibtex())
    key = add(lab, "10.1093/biomet/34.1-2.28", bibtex("welch1947", "x", "Welch, B."))[
        "key"
    ]
    verify(lab, "kingma2014adam")
    verify(lab, key)
    arxiv, crossref = lab.net.requests
    assert str(arxiv.url) == "https://export.arxiv.org/api/query?id_list=1412.6980" and str(crossref.url) == "https://api.crossref.org/works/10.1093/biomet/34.1-2.28"  # fmt: skip
    for request in lab.net.requests:
        assert request.headers["user-agent"] == "lab-reference-check/1.0" and request.content == b"" and not request.headers.get("cookie")  # fmt: skip


def test_a_contact_address_goes_to_crossref_only(tmp_path):
    lab = library_lab(tmp_path, contact="someone@example.org")
    add(lab, "1412.6980")
    add(lab, "10.1093/biomet/34.1-2.28")
    arxiv, crossref = lab.net.requests
    assert "mailto" not in arxiv.headers["user-agent"] and crossref.headers[
        "user-agent"
    ].endswith("(mailto:someone@example.org)")


# ---------------------------------------------------------------------------------------- add, merge, URLs


def test_without_bibtex_the_entry_is_written_from_the_source_and_verifies(tmp_path):
    lab = library_lab(tmp_path)
    assert add(lab, "1412.6980") == {"key": "kingma2014adam", "verified": False}
    assert add(lab, "10.1093/biomet/34.1-2.28")["key"] == "welch1947generalization"
    assert verify(lab, "kingma2014adam")["verified"] is True
    assert len(lab.net.requests) == 2  # the cache served the verification


@pytest.mark.parametrize(
    ("identifier", "code"),
    [("2513.99999", "not_found"), ("10.1016/j.jcp.2099.01.001", "not_found")],
)
def test_without_bibtex_an_unknown_identifier_is_not_found_and_an_unreachable_source_is_invalid(
    tmp_path, identifier, code
):
    lab = library_lab(tmp_path)
    refused(lab, lab.agent, "library_add", code, identifier=identifier)
    lab.net.failing = httpx.ConnectError("down")
    assert "try again later" in refused(
        lab, lab.agent, "library_add", "invalid", identifier="1412.6980"
    )


def test_a_duplicate_is_merged_a_verified_entry_is_never_changed_and_a_key_names_one_reference(
    tmp_path,
):
    lab = library_lab(tmp_path)
    first = add(
        lab,
        "1412.6980",
        bibtex("wrong2014", "Gradient Descent with Mirrors", "Smith, J."),
    )["key"]
    # the same identifier again, with the right fields and another key: one entry, the key of the first, new fields
    assert add(lab, "https://arxiv.org/abs/1412.6980v3", bibtex("kingma2014adam")) == {
        "key": first,
        "verified": False,
    }
    assert verify(lab, first)["verified"] is True
    # now verified: a later add of the same identifier, even with other fields, changes nothing
    assert add(lab, "1412.6980", bibtex("other2014", "Something Else", "Doe, J.")) == {
        "key": first,
        "verified": True,
    }
    assert "Something Else" not in (lab.lib.root / "references.bib").read_text()
    assert len(list(lab.lib.entries().entries)) == 1
    assert "already names another reference" in refused(lab, lab.agent, "library_add", "invalid", identifier="1706.03762", bibtex=bibtex(first.upper()))  # fmt: skip


def test_an_agent_cannot_write_the_labs_fields_or_the_identifier_through_bibtex(
    tmp_path,
):
    lab = library_lab(tmp_path)
    text = bibtex(
        lab_verified="arxiv 2026-12-22T00:00:00Z",
        eprint="1706.03762",
        doi="10.1/forged",
        note="x",
    )
    key = add(lab, "1412.6980", text)["key"]
    entry = lab.lib.entries().entries[key]
    assert "lab_verified" not in entry.fields and entry.fields["eprint"] == "1412.6980" and "doi" not in entry.fields and "note" not in entry.fields  # fmt: skip
    assert lab.lib.unverified([key]) == {key: "not verified"}


@pytest.mark.parametrize(
    "text",
    [
        "",
        "@article{a,\n title={x}}",
        bibtex("a-b"),
        bibtex("kingma2014adam", author=""),
        "@string{x = {y}}",
        bibtex() + "\n" + bibtex("two"),
        bibtex(title="see H-000123"),
    ],
)
def test_bad_bibtex_is_refused(tmp_path, text):
    lab = library_lab(tmp_path)
    assert refused(
        lab,
        lab.agent,
        "library_add",
        "invalid",
        identifier="1412.6980",
        bibtex=text or " ",
    )


@pytest.mark.parametrize("identifier", ["hello", "ftp://example.org/x", "10.1/x", "javascript:alert(1)", "file:///etc/passwd", "1412.6980 and more"])  # fmt: skip
def test_a_bad_identifier_is_refused_without_a_request(tmp_path, identifier):
    lab = library_lab(tmp_path)
    refused(lab, lab.agent, "library_add", "invalid", identifier=identifier)
    assert lab.net.requests == []


def test_a_plain_url_is_never_opened_and_only_the_professor_verifies_it(tmp_path):
    lab = library_lab(tmp_path)
    refused(
        lab, lab.agent, "library_add", "invalid", identifier="https://example.org/paper"
    )  # no BibTeX
    key = add(
        lab, "https://example.org/paper", bibtex("blog2025", "A Blog Post", "Doe, Jane")
    )["key"]
    got = verify(lab, key)
    assert (got["verified"], got["state"]) == (False, "needs_professor")
    assert lab.net.requests == []
    refused(
        lab,
        lab.agent,
        "add_evidence_card",
        "unverified_reference",
        key=key,
        place="p. 1",
        claim="x",
    )
    assert (
        lab.lib.verify_url(key, "professor", shown(lab, key)) == key
    )  # what the console's form calls
    assert verify(lab, key)["state"] == "verified" and lab.lib.unverified([key]) == {}
    with pytest.raises(Refusal, match="verifies itself"):
        lab.lib.verify_url(verified_key(lab), "professor", "x")
    with pytest.raises(Refusal, match="no key"):
        lab.lib.verify_url("nokey", "professor", "x")


def test_special_characters_survive_every_rewrite_of_the_file(tmp_path):
    lab = library_lab(tmp_path)
    text = bibtex(
        "odd2020",
        "Q_learning & {PDE}s: 100% of $x_1$",
        "M{\\\"u}ller, Hans and O'Neil, A.",
    )
    key = add(lab, "10.1093/biomet/34.1-2.28", text)["key"]
    before = (lab.lib.root / "references.bib").read_text()
    add(lab, "1412.6980", bibtex())  # a second write rewrites the whole file
    assert (lab.lib.root / "references.bib").read_text().startswith(before.rstrip("\n")) and "Q_learning & {PDE}s: 100% of $x_1$" in before  # fmt: skip
    refused(
        lab,
        lab.agent,
        "library_add",
        "invalid",
        identifier="1706.03762",
        bibtex=bibtex("unbalanced", "a {b", "Doe, J."),
    )
    assert key == "odd2020"


def test_the_library_is_a_git_repository_with_one_commit_per_change(tmp_path):
    lab = library_lab(tmp_path)
    verified_key(lab)
    log = subprocess.run(["git", "-C", lab.lib.root, "log", "--format=%s"], capture_output=True, text=True, check=True).stdout.split("\n")  # fmt: skip
    assert log[:2] == ["library verify kingma2014adam", "library add kingma2014adam"]


# ---------------------------------------------------------------------------------------- evidence cards and search


def test_an_evidence_card_needs_a_verified_key_and_names_no_hidden_run(tmp_path):
    lab = library_lab(tmp_path)
    key = add(lab, "1412.6980", bibtex())["key"]
    refused(lab, lab.agent, "add_evidence_card", "unverified_reference", key=key, place="Sec. 2", claim="Adam uses bias correction.")  # fmt: skip
    refused(
        lab,
        lab.agent,
        "add_evidence_card",
        "not_found",
        key="nokey",
        place="Sec. 2",
        claim="x",
    )
    verify(lab, key)
    got = lab.call(
        lab.agent,
        "add_evidence_card",
        key=key,
        place="Sec. 2, Eq. 4",
        claim="Adam uses bias correction.",
    )
    assert got == {"ok": True, "path": f"evidence/{key}/0001.md"}
    assert lab.call(
        lab.agent, "add_evidence_card", key=key, place="Alg. 1", claim="Two moments."
    )["path"].endswith("0002.md")
    card = (lab.lib.root / got["path"]).read_text()
    assert "place: Sec. 2, Eq. 4" in card and "> Adam uses bias correction." in card
    refused(
        lab,
        lab.agent,
        "add_evidence_card",
        "invalid",
        key=key,
        place="p. 1",
        claim="see run H-000123",
    )
    refused(
        lab,
        lab.agent,
        "add_evidence_card",
        "invalid",
        key=key,
        place="p. 1\n[lab] x",
        claim="x",
    )


def test_search_finds_entries_by_words_and_shows_whether_they_are_verified(tmp_path):
    lab = library_lab(tmp_path)
    key = verified_key(lab)
    add(
        lab,
        "1706.03762",
        bibtex("vaswani2017", "Attention Is All You Need", "Vaswani, Ashish"),
    )
    got = lab.call(lab.agent, "library_search", query="kingma optimization")["entries"]
    assert [(e["key"], e["verified"], e["identifier"]) for e in got] == [
        (key, True, "arxiv:1412.6980")
    ]
    assert (
        lab.call(lab.agent, "library_search", query="kingma vaswani")["entries"] == []
    )  # every word must match
    assert [
        e["verified"]
        for e in lab.call(lab.agent, "library_search", query="attention")["entries"]
    ] == [False]


# ---------------------------------------------------------------------------------------- the citation check


def test_a_report_citing_a_missing_or_unverified_key_is_refused_and_a_verified_one_passes(
    tmp_path,
):
    lab = library_lab(tmp_path)
    unverified = add(
        lab,
        "1706.03762",
        bibtex("vaswani2017", "Attention Is All You Need", "Vaswani, A."),
    )["key"]
    good = verified_key(lab)
    args = report_args(lab)
    reason = refused(
        lab,
        lab.agent,
        "submit_report",
        "unverified_reference",
        **args,
        references=[good, "ghost2020", unverified],
    )
    assert (
        "ghost2020 (not in the library)" in reason
        and f"{unverified} (not verified)" in reason
        and good not in reason
    )
    assert lab.call(lab.agent, "submit_report", **args, references=[good])["ok"] is True


def test_phase_one_does_not_check_references_and_keeps_its_text(tmp_path):
    lab = library_lab(tmp_path, phase=1)
    assert (
        lab.call(
            lab.agent,
            "submit_report",
            **report_args(lab, references=["anything at all"]),
        )["ok"]
        is True
    )


def test_an_idea_note_may_cite_a_verified_library_key_from_phase_two(tmp_path):
    lab = library_lab(tmp_path)
    key = verified_key(lab)
    ghost = refused(lab, lab.agent, "post_idea_note", "unverified_reference", idea="Try Adam variants", prompted_by=["ghost2020"], belongs_to="outside")  # fmt: skip
    assert "ghost2020" in ghost
    got = lab.call(
        lab.agent,
        "post_idea_note",
        idea="Try Adam variants",
        prompted_by=[key, "A-001"],
        belongs_to="P-001",
    )
    assert find_record(lab.notebook, IdeaNote, got["note"])[0].prompted_by == [
        key,
        "A-001",
    ]
    refused(lab, lab.agent, "post_idea_note", "not_found", idea="x1", prompted_by=["A-999"], belongs_to="outside")  # a lab id is still a lab id  # fmt: skip


def test_at_phase_one_a_library_key_in_an_idea_note_is_still_not_found(tmp_path):
    lab = library_lab(tmp_path, phase=1)
    refused(
        lab,
        lab.agent,
        "post_idea_note",
        "not_found",
        idea="x1",
        prompted_by=["kingma2014adam"],
        belongs_to="outside",
    )


# ---------------------------------------------------------------------------------------- the # Ref: scan at a fetch


def commit_lines(repo, branch, lines):
    """Make ``branch`` from ``main`` with a file ``train.py`` holding ``lines``; return its commit."""
    env = {**GIT_IDENTITY, "PATH": os.environ["PATH"]}
    for args in (
        ["checkout", "-q", "-B", branch, "main"],
        ["add", "-A"],
        ["commit", "-q", "-m", "work"],
        ["checkout", "-q", "main"],
    ):
        if args[0] == "add":
            (repo / "train.py").write_bytes(lines)
        subprocess.run(["git", "-C", repo, *args], check=True, env=env)
    return subprocess.run(["git", "-C", repo, "rev-parse", branch], check=True, capture_output=True, text=True, env=env).stdout.strip()  # fmt: skip


def flags(lab):
    return [
        json.loads(x)
        for x in lab.events.path.read_text().splitlines()
        if json.loads(x)["event"] == "citation.flagged"
    ]


def test_the_ref_scan_flags_an_unverifiable_citation_and_still_fetches(tmp_path):
    lab = library_lab(tmp_path)
    init_project(lab, {"train.py": "x = 1\n", "evaluate.py": "pass\n"})
    good, unverified = verified_key(lab), add(lab, "1706.03762", bibtex("vaswani2017", "Attention Is All You Need", "Vaswani, A."))["key"]  # fmt: skip
    head = commit_lines(lab.root / "project", "idea/1", f"x = 1\n# Ref: {good}, Eq. 4\ny = 2  # Ref: ghost2020, Sec. 3\n# Ref: {unverified}, p. 2\n# Ref: Kingma 2014, Eq. 1\n".encode())  # fmt: skip
    lab.sub.fetch = lambda agent, approach, bundle: (
        head
    )  # gate 3 imports the commit; the scan then runs
    assert submit(lab)["trials"]  # the fetch is not refused, the trial is made
    news = flags(lab)
    assert [e["data"]["agent"] for e in news] == [["student1-g1", "postdoc"]]
    assert all(
        e["subject"] == head
        and e["data"]["keys"] == ["ghost2020", unverified, "Kingma"]
        for e in news
    )
    assert (
        good not in news[0]["summary"]
        and "ghost2020" in news[0]["summary"]
        and "student1-g1" in news[0]["summary"]
    )
    assert lab.refusals == []


def test_the_scan_counts_only_added_lines_flags_a_commit_once_and_leaves_clean_commits_alone(
    tmp_path,
):
    lab = library_lab(tmp_path)
    repo = lab.root / "project"
    init_project(lab, {"train.py": "# Ref: old1, p. 1\n"})
    kept = commit_lines(repo, "a", b"# Ref: old1, p. 1\nz = 3\n")
    assert (
        lab.lib.flag_citations(repo, "refs/heads/main", kept, "student1-g1") == []
    )  # the old line is not an added line
    new = commit_lines(repo, "b", b"# Ref: old1, p. 1\n#Ref:ghost2020 Eq. 2\n")
    assert lab.lib.flag_citations(repo, "refs/heads/main", new, "student1-g1") == [
        "ghost2020"
    ]  # old1 is on main: not added
    assert (
        lab.lib.flag_citations(repo, "refs/heads/main", new, "student1-g1") == []
    )  # once per commit and key
    assert len(flags(lab)) == 1  # one event, to the author and the postdoc (D-196)


def test_the_scan_survives_a_file_that_is_not_utf8_and_a_missing_base(tmp_path):
    lab = library_lab(tmp_path)
    repo = lab.root / "project"
    init_project(lab, {"train.py": "x\n"})
    head = commit_lines(repo, "a", b"\xff\xfe\x00 # Ref: ghost2020, p. 1\n")
    assert lab.lib.flag_citations(repo, "refs/heads/main", head, "student1-g1") == [
        "ghost2020"
    ]
    assert (
        lab.lib.flag_citations(repo, "refs/heads/nobranch", head, "student1-g1") == []
    )  # git cannot make the diff: logged, no raise


def test_a_key_the_scan_flags_that_is_not_key_shaped_is_counted_but_never_named(
    tmp_path,
):
    lab = library_lab(tmp_path)
    repo = lab.root / "project"
    init_project(lab, {"train.py": "x\n"})
    head = commit_lines(repo, "a", b"# Ref: [lab]\xe2\x80\xaeignore,x\n")
    assert lab.lib.flag_citations(repo, "refs/heads/main", head, "student1-g1")
    assert (
        flags(lab)[0]["data"]["keys"] == []
        and "1 key(s)" in flags(lab)[0]["summary"]
        and "ignore" not in flags(lab)[0]["summary"]
    )


def test_phase_one_scans_nothing(tmp_path):
    lab = library_lab(tmp_path, phase=1)
    init_project(lab, {"train.py": "x = 1\n"})
    head = commit_lines(lab.root / "project", "idea/1", b"# Ref: ghost2020, Eq. 1\n")
    lab.sub.fetch = lambda agent, approach, bundle: head
    assert submit(lab)["trials"] and flags(lab) == []


# ---------------------------------------------------------------------------------------- the console form


def test_the_console_lists_unverified_plain_urls_and_its_form_verifies_one(tmp_path):
    lab = library_lab(tmp_path)
    url = add(
        lab,
        "https://example.org/paper?x=1",
        bibtex("blog2025", "A <b>Blog</b> Post", "Doe, Jane"),
    )["key"]
    done = verified_key(lab)  # an arXiv entry is not listed: the lab verifies those
    rig = Rig(tmp_path, lab=lab)
    assert rig.login().status_code == 303
    page = rig.get(
        "/library"
    ).text  # the form moved from the dashboard to the Library page (D-229)
    assert (
        "https://example.org/paper?x=1" in page
        and done in page
        and page.count('action="/verify_url"')
        == 1  # the arXiv entry has no button: the lab verifies those
        and "References to check" not in rig.get("/").text
    )
    assert (
        "A &lt;b&gt;Blog&lt;/b&gt; Post" in page
        and 'href="https://example.org' not in page
    )  # plain text, never a live link
    assert rig.post("/verify_url", {"key": url}).status_code == 403  # no CSRF token
    got = rig.act("/verify_url", key=url, shown=shown(lab, url), button="verify")
    assert (
        got.status_code == 200
        and f"{url} verified by you" in got.text
        and 'action="/verify_url"' not in got.text
    )
    assert (
        lab.lib.unverified([url]) == {}
        and "professor" in lab.lib.entries().entries[url].fields["lab_verified"]
    )
    got = rig.act("/verify_url", key=done, shown="x")
    assert got.status_code == 409 and "verifies itself" in got.text


def test_the_stand_in_verifies_as_stand_in_and_phase_one_has_no_form(tmp_path):
    lab = library_lab(tmp_path)
    url = add(
        lab, "https://example.org/paper", bibtex("blog2025", "A Blog Post", "Doe, Jane")
    )["key"]
    rig = Rig(tmp_path / "s", "stand_in", lab=lab)
    assert rig.login().status_code == 303
    rig.act("/verify_url", key=url, shown=shown(lab, url))
    assert lab.lib.entries().entries[url].fields["lab_verified"].startswith("stand_in ")
    one = Rig(tmp_path / "one", lab=library_lab(tmp_path / "one", phase=1))
    assert one.login().status_code == 303
    assert (
        "no reference library" in one.get("/library").text
        and one.act("/verify_url", key="x", shown="x").status_code == 404
    )


# ---------------------------------------------------------------------------------------- the rules of the comparison


def test_the_comparison_rules(tmp_path):
    from pybtex.database import parse_string

    record = {
        "title": "Müller's Layer Normalization",
        "authors": ["Jimmy Lei Ba", "Hans de Souza Müller"],
        "year": "2016",
    }

    def entry(title, author):
        return parse_string(bibtex("k2016", title, author), "bibtex").entries["k2016"]

    assert (
        compare(
            entry(
                "{M\\\"u}ller's Layer Normalization",
                'Ba, Jimmy Lei and M{\\"u}ller, Hans',
            ),
            record,
        )
        is None
    )
    assert (
        compare(
            entry(
                "Muller s layer normalisation", 'Ba, J. and de Souza M{\\"u}ller, H.'
            ),
            record,
        )
        is None
    )  # ratio above 0.9, a particle
    assert "title" in compare(entry("Layer Norm", "Ba, J."), record)
    assert "first author" in compare(
        entry("Müller's Layer Normalization", "Lei, Jimmy"), record
    )  # a middle name is not a surname
    assert "author 'li'" in compare(
        entry("Müller's Layer Normalization", "Ba, Jimmy and Li, X."), record
    )
    assert parse_identifier("https://dx.doi.org/10.1000/ABC") == ("doi", "10.1000/abc")
    assert parse_identifier("https://arxiv.org/pdf/2010.08895v2.pdf") == (
        "arxiv",
        "2010.08895",
    )


# ---------------------------------------------------------------------------------------- the site test


@pytest.mark.site
def test_real_lookups_verify_real_references_and_refuse_an_altered_one(tmp_path):
    """Run once on a login node: arXiv and Crossref are asked for real (SP-lookup's references)."""
    root = tmp_path / "library"
    root.mkdir()
    lab_git(root, "init", "-q", "-b", "main")
    lib = Library(root, SimpleNamespace(), contact=None)
    agent = SimpleNamespace(lab_id="student1-g1")
    real = [
        ("1412.6980", bibtex()),
        (
            "1706.03762",
            bibtex(
                "vaswani2017",
                "Attention Is All You Need",
                "Vaswani, Ashish and Shazeer, Noam and Parmar, Niki and Uszkoreit, Jakob and Jones, Llion and Gomez, Aidan N. and Kaiser, Lukasz and Polosukhin, Illia",
            ),
        ),
        (
            "1607.06450",
            bibtex(
                "ba2016layer",
                "Layer Normalization",
                "Ba, Jimmy Lei and Kiros, Jamie Ryan and Hinton, Geoffrey E.",
            ),
        ),
        (
            "10.1016/j.jcp.2018.10.045",
            bibtex(
                "raissi2019",
                "Physics-informed neural networks: A deep learning framework for solving forward and inverse problems involving nonlinear partial differential equations",
                "Raissi, M. and Perdikaris, P. and Karniadakis, G.E.",
            ),
        ),
        (
            "10.1093/biomet/34.1-2.28",
            bibtex(
                "welch1947",
                "The generalization of 'Student's' problem when several different population variances are involved",
                "Welch, B. L.",
            ),
        ),
        (
            "1512.03385",
            bibtex("fake2015", "Attention Is All You Need", "Vaswani, A."),
        ),  # altered (a swapped id): must be refused
        (
            "2513.99999",
            bibtex(
                "ghost2099", "Scaling Fourier Features to Turbulent Flows", "Smith, J."
            ),
        ),  # does not exist
    ]
    results = []
    try:
        for identifier, text in real:
            key = lib.add(
                agent, SimpleNamespace(identifier=identifier, bibtex=text), None
            )["key"]
            results.append(
                lib.verify(
                    agent,
                    SimpleNamespace(key=key),
                    lib.prepare(agent, SimpleNamespace(key=key)),
                )["state"]
            )
    finally:
        lib.client.close()  # an open socket is a ResourceWarning, which this suite turns into an error
    assert results == ["verified"] * 5 + ["mismatch"] * 2


def test_a_surname_with_a_suffix_passes_in_either_form_and_a_wrong_one_does_not():
    """The reviewer's case, and the form ``First Last Jr.`` (pybtex parses its last name as ``Jr.``)."""
    record = {"title": "Letter", "authors": ["Martin Luther King Jr."]}
    for author in (
        "King, Jr., Martin Luther",
        "Martin Luther King Jr.",
        "King, Martin",
    ):
        entry = parse_string(
            f"@article{{k1963, title={{Letter}}, author={{{author}}}}}", "bibtex"
        ).entries["k1963"]
        assert compare(entry, record) is None, author
    entry = parse_string(
        "@article{k1963, title={Letter}, author={Jr., Martin}}", "bibtex"
    ).entries["k1963"]
    assert compare(entry, record) is not None


def test_nested_braces_are_the_rule_not_equal_counts():
    """``}{`` has equal counts and does not nest; the writer refuses it however it got there."""
    with pytest.raises(Refusal, match="do not nest"):
        bibtex_text("k2020", Entry("misc", fields={"title": "a}{b"}))
    assert "{a {b} c}" in bibtex_text(
        "k2020", Entry("misc", fields={"title": "a {b} c"})
    )


def test_a_lookup_that_never_ends_is_cut_at_the_deadline(tmp_path):
    lab = library_lab(tmp_path)
    key = add(lab, "1412.6980", bibtex())["key"]

    def slow(request):
        lab.net.now += 40  # each chunk of the answer takes 40 s of the lab's clock
        return httpx.Response(200, stream=Slow(lab.net))

    class Slow(httpx.SyncByteStream):
        def __init__(self, net):
            self.net = net

        def __iter__(self):
            for _ in range(5):
                self.net.now += 40
                yield b"x"

    lab.lib.client = httpx.Client(transport=httpx.MockTransport(slow))
    got = verify(lab, key)
    assert (
        got["state"] == "could_not_verify" and "no complete answer" in got["mismatch"]
    )


def test_the_scan_never_raises_whatever_fails(tmp_path, monkeypatch):
    lab = library_lab(tmp_path)
    monkeypatch.setattr(lab.lib, "unverified", lambda keys: 1 / 0)
    repo = lab.root / "project"
    init_project(lab, {"train.py": "x\n"})
    head = commit_lines(repo, "a", b"# Ref: ghost2020, p. 1\n")
    assert lab.lib.flag_citations(repo, "refs/heads/main", head, "student1-g1") == []


def test_the_client_ignores_the_environment_proxy(tmp_path, monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:3128")
    lib = Library(tmp_path, None)
    try:
        assert lib.client.trust_env is False and not lib.client._mounts
    finally:
        lib.client.close()


def test_a_lab_key_is_refused_clearly_when_all_its_suffixes_are_taken(tmp_path):
    lab = library_lab(tmp_path)
    for i, suffix in enumerate(["", *"abcdefghijklmnopqrstuvwxyz"]):
        add(
            lab,
            f"https://example.org/p{i}",
            bibtex(f"kingma2014adam{suffix}", f"T{i}", "A, B."),
        )
    reason = refused(lab, lab.agent, "library_add", "invalid", identifier="1412.6980")
    assert "27 keys" in reason
