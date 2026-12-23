"""The reference library and the citation check (spec Sec. 5.2 library tools, Sec. 5.5.2 items 4 and 6, Sec. 5.5.8; phase2 Sec. 2.9 and 2.10).

The library is a git repository like the notebook, written only by ``serve``: ``references.bib`` (one BibTeX entry per
paper), ``lookups.json`` (what arXiv and Crossref answered, so a reference is looked up once) and ``evidence/<key>/<n>.md``
(evidence cards). Agents mount it read-only. One class, :class:`Library`, holds:

* **The four tools** ``library_add``, ``library_verify``, ``add_evidence_card`` and ``library_search``, offered from
  ``lab.phase`` 2 on, to every role.
* **The lookup.** A reference is *verified* only when the record that arXiv (by arXiv id) or Crossref (by DOI) returns for the
  identifier matches what the entry says: the normalised titles' ``difflib`` ratio is at least :data:`TITLE_RATIO`, the first
  author's surname matches, and every other author named is among the source's (SP-lookup, 22 Dec 2026: 20 real references
  passed and 5 altered ones were refused). Lookups run in ``serve``'s process, never in an agent's container, and send only the
  identifier the agent gave. A plain URL is never opened: only the professor, in the console, verifies it
  (:meth:`Library.verify_url`).
* **The citation check.** :meth:`Library.unverified` says which keys are missing or not verified;
  :meth:`Library.require` turns that into the refusal ``unverified_reference`` (``submit_report``, ``post_idea_note``);
  :meth:`Library.flag_citations` raises ``citation.flagged`` for a fetched range that cites such a key in a ``# Ref:`` comment.

Hidden material: the tools return library entries only, never a run, score or reference solution; agent text written to the
library may not name a hidden run id (R-VIEW). Sources: arXiv API user manual (https://info.arxiv.org/help/api/user-manual.html,
one request every 3 s); Crossref REST API (https://api.crossref.org/swagger-ui/index.html; a contact address in the
User-Agent selects the "polite" pool); pybtex 0.26 (https://docs.pybtex.org); defusedxml 0.7 (arXiv's Atom reply is untrusted XML).
"""

from __future__ import annotations

import contextlib
import difflib
import hashlib
import json
import logging
import re
import string
import threading
import time
import unicodedata
import urllib.parse
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import yaml
from defusedxml import ElementTree as SafeET
from defusedxml.common import DefusedXmlException
from pybtex.database import BibliographyData, Entry, Person, parse_file, parse_string
from pybtex.exceptions import PybtexError
from pybtex.richtext import Text
from pydantic import Field

from autoresearch.durable import JsonlLog
from autoresearch.git_fetch import lab_git
from autoresearch.lab_tools import Refusal, Tool
from autoresearch.pings import _HIDDEN_ID, emit
from autoresearch.proxy import Agent
from autoresearch.records import Strict, notebook_commit
from autoresearch.show import show
from autoresearch.trial import utc_now, write_durable
from autoresearch.trial_tools import ALL_ROLES

logger = logging.getLogger(__name__)

TITLE_RATIO = (
    0.9  # SP-lookup: real titles scored 0.99 to 1.0, altered ones at most 0.24
)
ARXIV_SPACING_S = 3.0  # arXiv asks for at most one request every 3 s
CLIENT_NAME = "lab-reference-check/1.0"  # generic: no owner, e-mail or project name (spec Sec. 5.5.9 item 6)
MAX_ANSWER_BYTES = 1_000_000
SEARCH_MAX = 20
AUTHORS_KEPT = 20  # authors written into an entry the lab builds from a lookup
KEY = re.compile(
    r"^[A-Za-z][A-Za-z0-9_]{2,63}$"
)  # no hyphen, so a key is never a lab id (``T-000123``, ``C-P-001-01``)
REF_COMMENT = re.compile(
    r"#\s*Ref:\s*([^\s,]+)"
)  # ``# Ref: <key>, <place>`` (phase2 Sec. 2.10)
ARXIV_ID = re.compile(
    r"^(?:arxiv:)?([0-9]{4}\.[0-9]{4,5}|[a-z-]+(?:\.[A-Z]{2})?/[0-9]{7})(?:v[0-9]+)?$",
    re.I,
)
DOI = re.compile(
    r'^10\.[0-9]{4,9}/[^\s{}\\"]{1,200}$'
)  # no brace, backslash, quote or space: BibTeX's own characters
URL = re.compile(r"^https?://[^\s<>\"'{}\\]{4,500}$")
ATOM = "{http://www.w3.org/2005/Atom}"
KEPT_FIELDS = (
    "title",
    "year",
    "journal",
    "booktitle",
    "volume",
    "number",
    "pages",
    "publisher",
)  # of an agent's BibTeX; the rest is dropped
SUFFIXES = frozenset(
    {"jr", "sr", "ii", "iii", "iv"}
)  # a generational suffix is not a surname
DEADLINE_S = 60.0  # the whole of one lookup, whatever the source does
SOURCE = {"arxiv": "arxiv", "doi": "crossref"}  # who verifies an identifier kind


class NotFound(Exception):  # noqa: N818
    """The source answered and has no such record."""


class Unreachable(Exception):  # noqa: N818
    """The source could not be asked or its answer could not be read: nothing is known."""


def read_capped(
    answer: httpx.Response,
    deadline: float | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> bytes:
    """Read a streamed answer, at most :data:`MAX_ANSWER_BYTES` and, with ``deadline`` (a time of ``clock``), only until then.

    Raises
    ------
    Unreachable
        The answer is larger than the cap or not complete by the deadline. The one place an answer is read: a lookup here and GitHub's calls
        (:meth:`autoresearch.pulls.Pulls.call`) both use it.
    """
    body = b""
    for chunk in answer.iter_bytes():
        body += chunk
        if len(body) > MAX_ANSWER_BYTES:
            raise Unreachable("the answer is too large")
        if deadline is not None and clock() > deadline:
            raise Unreachable("no complete answer in time")
    return body


@dataclass(frozen=True)
class Looked:
    """What a lookup found: ``record`` (``{title, authors, year}``) or the ``error``; ``missing`` means the source has no such record."""

    kind: str
    ident: str
    record: dict[str, Any] | None
    error: str | None
    missing: bool


class LibraryAdd(Strict):
    """A reference to add: an arXiv id, a DOI or a plain URL, and optionally its BibTeX entry."""

    identifier: str = Field(min_length=1, max_length=500, description="An arXiv id (1412.6980), a DOI (10.1016/j.jcp.2018.10.045) or a plain URL.")  # fmt: skip
    bibtex: str | None = Field(None, max_length=4000, description="One BibTeX entry for it. Required for a plain URL. Without it the lab writes the entry from arXiv's or Crossref's own record.")  # fmt: skip


class LibraryVerify(Strict):
    """The key of an entry to verify."""

    key: str = Field(pattern=KEY.pattern)


class AddEvidenceCard(Strict):
    """An evidence card: what a verified reference says, and where it says it."""

    key: str = Field(pattern=KEY.pattern)
    place: str = Field(min_length=1, max_length=120, pattern=r"^[^\n\r]*$", description="Section, equation, table or page.")  # fmt: skip
    claim: str = Field(min_length=1, max_length=600)


class LibrarySearch(Strict):
    """Words to look for in the keys, titles, authors and years of the entries."""

    query: str = Field(min_length=1, max_length=200)


def norm(text: str) -> str:
    """Return ``text`` case-folded, without markup, accents or punctuation, words separated by single spaces (SP-lookup's rule; letters of any script are kept)."""
    text = unicodedata.normalize("NFKD", re.sub(r"<[^>]+>", " ", text))
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[\W_]+", " ", text.casefold()).strip()


def parse_identifier(text: str) -> tuple[str, str]:
    """Return ``(kind, id)`` for an identifier an agent gave: ``arxiv`` (no version), ``doi`` (lower case) or ``url``.

    Raises
    ------
    Refusal
        ``invalid`` if it is none of the three.
    """
    text = text.strip()
    for prefix, kind in (
        ("arxiv.org/abs/", "arxiv"),
        ("arxiv.org/pdf/", "arxiv"),
        ("doi.org/", "doi"),
        ("doi:", "doi"),
    ):
        stripped = re.sub(
            rf"^(?:https?://(?:dx\.|www\.)?)?{re.escape(prefix)}", "", text, flags=re.I
        )
        if stripped != text:
            text, kind = (
                stripped.removesuffix(".pdf") if kind == "arxiv" else stripped,
                kind,
            )
            break
    else:
        kind = None
    if kind in (None, "arxiv") and (m := ARXIV_ID.match(text)):
        return "arxiv", m[1].lower()
    if kind in (None, "doi") and DOI.match(text):
        if {".", ".."} & set(text.split("/")):  # httpx would resolve it out of /works/
            raise Refusal("invalid", "a DOI has no '.' or '..' path segment")
        return "doi", text.lower()
    if kind is None and URL.match(text):
        return "url", text
    raise Refusal(
        "invalid",
        "the identifier is an arXiv id (1412.6980), a DOI (10.1016/j.jcp.2018.10.045) or a plain http(s) URL",
    )


def identity(entry: Entry) -> tuple[str, str]:
    """Return the ``(kind, id)`` the lab wrote into an entry (``eprint``, ``doi`` or ``url``)."""
    f = entry.fields
    return (
        ("arxiv", f["eprint"])
        if "eprint" in f
        else ("doi", f["doi"])
        if "doi" in f
        else ("url", f["url"])
    )


def trim(name: str) -> str:
    """Return a normalised name without trailing generational suffixes (``jr``, ``iii``), keeping at least one word."""
    words = name.split()
    while len(words) > 1 and words[-1] in SUFFIXES:
        words.pop()
    return " ".join(words)


def surnames(entry: Entry) -> list[str]:
    """Return the normalised last names of an entry's authors, without ``others`` and without suffixes.

    ``Martin Luther King Jr.`` parses with the last name ``Jr.``; the word before it is then the surname.
    """
    out = []
    for p in entry.persons.get("author", []):
        if p.last_names == ["others"]:
            continue
        last = norm(Text.from_latex(" ".join(p.last_names)).render_as("text"))
        parts = [*p.first_names, *p.middle_names]
        if last in SUFFIXES and parts:
            last = norm(Text.from_latex(parts[-1]).render_as("text"))
        out.append(trim(last))
    return out


def compare(entry: Entry, record: dict[str, Any]) -> str | None:
    """Return why an entry does not match a source's record, or ``None`` if it matches.

    The title must be at least :data:`TITLE_RATIO` similar after :func:`norm`, the first author's surname must end the source's
    first author's name, and every other author named must end the name of some author of the source. A title or surname with
    nothing comparable after :func:`norm` (no letter or digit of any script) never matches. A generational suffix (``Jr.``, ``III``) is ignored on both sides.
    """
    title = norm(Text.from_latex(entry.fields["title"]).render_as("text"))
    ratio = difflib.SequenceMatcher(None, title, norm(record["title"])).ratio()
    if not title or ratio < TITLE_RATIO:
        return f"the title does not match the source's ({record['title']!r}; similarity {ratio:.2f}, at least {TITLE_RATIO} needed)"
    names = [trim(norm(a)) for a in record["authors"]]
    for place, surname in enumerate(surnames(entry)):
        if not surname or not any(
            f" {name}".endswith(f" {surname}")
            for name in (names[:1] if place == 0 else names)
        ):
            return f"the {'first author' if place == 0 else 'author'} {surname or '(unreadable)'!r} does not match the source's authors ({', '.join(record['authors'][:5])})"  # fmt: skip
    return None if surnames(entry) else "the entry names no author"


def ascii_word(text: str) -> str:
    """Return the lower-case ASCII letters and digits of ``text`` (accents folded, other scripts dropped), for a key."""
    return re.sub(
        r"[^a-z0-9]",
        "",
        unicodedata.normalize("NFKD", text.casefold())
        .encode("ascii", "ignore")
        .decode(),
    )


def check_braces(values: Iterable[str]) -> None:
    """Refuse a value whose braces do not nest (``}`` before its ``{``, or a ``{`` left open): the one brace rule of the library.

    The library writes every value as ``{value}``, so an unmatched ``}`` would end the field and the rest of the value
    would be a field of its own (``lab_verified``, for one). :func:`bibtex_text` applies it to every value it writes, and
    :meth:`Library.add` to an agent's BibTeX first, for a clearer answer.

    Raises
    ------
    Refusal
        ``invalid`` for the first value that does not nest.
    """
    for value in values:
        depth = 0
        for char in value:
            depth += (char == "{") - (char == "}")
            if depth < 0:
                break
        if depth != 0:
            raise Refusal("invalid", f"the braces of {value[:40]!r} do not nest")


def bibtex_text(key: str, entry: Entry) -> str:
    """Return an entry as BibTeX source, its values written as they were read (the library's own writer, see :meth:`Library.save`).

    Raises
    ------
    Refusal
        ``invalid`` if a value's braces do not nest (:func:`check_braces`).
    """
    check_braces([*entry.fields.values(), *map(str, entry.persons.get("author", []))])
    authors = (
        [("author", " and ".join(map(str, entry.persons["author"])))]
        if "author" in entry.persons
        else []
    )
    return (
        f"@{entry.type}{{{key},\n"
        + ",\n".join(f"  {f} = {{{v}}}" for f, v in [*entry.fields.items(), *authors])
        + "\n}\n\n"
    )


def fingerprint(described: dict[str, Any]) -> str:
    """Return a hash of what :func:`describe` shows of an entry, so the console can tell if the entry changed after its page was drawn."""
    return hashlib.sha256(json.dumps(described, sort_keys=True).encode()).hexdigest()


def describe(key: str, entry: Entry) -> dict[str, Any]:
    """Return what the tools and the console show of an entry: ``key``, ``title``, ``authors``, ``year``, ``identifier``, ``verified``."""
    kind, ident = identity(entry)
    people = [str(p) for p in entry.persons.get("author", [])]
    return {
        "key": key, "title": entry.fields.get("title", ""), "authors": people, "year": entry.fields.get("year", ""),
        "identifier": f"{kind}:{ident}", "verified": "lab_verified" in entry.fields,
    }  # fmt: skip


class Library:
    """The reference library: the four library tools, the lookups with their cache, and the citation check.

    Parameters
    ----------
    root : pathlib.Path
        The library, a git repository (``lab.paths.library``).
    events : JsonlLog
        ``state/events.jsonl``, for ``citation.flagged``.
    contact : str, optional
        A contact address of the owner, sent to Crossref only (its polite pool). Default: none, the client name alone.
    client : httpx.Client, optional
        The HTTP client of the lookups (a test passes one on ``httpx.MockTransport``). Redirects are never followed.
    clock, sleep : callable
        ``time.monotonic`` and ``time.sleep``; a test replaces them to see the spacing of arXiv requests.
    """

    def __init__(
        self, root: Path, events: JsonlLog, *, contact: str | None = None, client: httpx.Client | None = None,
        clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
    ) -> None:  # fmt: skip
        self.root, self.events, self.contact = root, events, contact
        self.bib, self.lookups = root / "references.bib", root / "lookups.json"
        self.client = client or httpx.Client(
            timeout=30, follow_redirects=False, trust_env=False
        )
        self.clock, self.sleep = clock, sleep
        self.spacing, self.last_arxiv = (
            threading.Lock(),
            float("-inf"),
        )  # one arXiv request at a time, 3 s apart
        self.flagged: set[tuple[str, str]] = (
            set()
        )  # (commit, key) already flagged; not kept over a restart

    def tools(self) -> list[Tool]:
        """Return the four tools (phase 2, every role) for :func:`autoresearch.lab_tools.make_handler`."""
        return [
            Tool("library_add", ALL_ROLES, 2, LibraryAdd, self.add, self.prepare),
            Tool(
                "library_verify", ALL_ROLES, 2, LibraryVerify, self.verify, self.prepare
            ),
            Tool(
                "add_evidence_card", ALL_ROLES, 2, AddEvidenceCard, self.evidence_card
            ),
            Tool("library_search", ALL_ROLES, 2, LibrarySearch, self.search),
        ]

    # ----------------------------------------------------------------------------- storage

    def entries(self) -> BibliographyData:
        """Return the library's entries (empty before the first ``library_add``)."""
        return (
            parse_file(self.bib, "bibtex", encoding="utf-8")
            if self.bib.exists()
            else BibliographyData()
        )

    def find(self, data: BibliographyData, key: str) -> tuple[str, Entry]:
        """Return ``(the key as stored, entry)``; keys are matched without regard to case, as BibTeX does.

        Raises
        ------
        Refusal
            ``not_found`` if the library has no such key.
        """
        stored = next((k for k in data.entries if k.lower() == key.lower()), None)
        if stored is None:
            raise Refusal(
                "not_found", f"the library has no key {key}; add it with library_add"
            )
        return stored, data.entries[stored]

    def save(
        self, data: BibliographyData, lookups: dict[str, Any], message: str
    ) -> None:
        """Write the entries and the lookup cache durably and commit both in the library repository."""
        # Not ``data.to_string``: pybtex's writer LaTeX-encodes every value (``_`` becomes ``\\_``), so each rewrite of the file would double the escapes.
        text = "".join(bibtex_text(k, e) for k, e in data.entries.items())
        write_durable(self.bib, text)
        write_durable(
            self.lookups, json.dumps(lookups, indent=1, sort_keys=True) + "\n"
        )
        notebook_commit(self.root, [self.bib, self.lookups], message)

    def cached(self) -> dict[str, Any]:
        """Return the lookup cache, ``{"<kind>:<id>": {title, authors, year, at}}``."""
        return json.loads(self.lookups.read_text()) if self.lookups.exists() else {}

    # ----------------------------------------------------------------------------- lookup

    def lookup(self, kind: str, ident: str) -> Looked:
        """Return what the cache or, failing that, arXiv (``kind`` ``arxiv``) or Crossref (``doi``) says of an identifier.

        Sends only the identifier, as a path or query value, with the generic client name (and the contact address, to
        Crossref only). arXiv requests are spaced :data:`ARXIV_SPACING_S` apart across all callers. Does not write: the
        caller stores a found record with :meth:`save` (it holds the lab's lock, this does not). A failure is returned,
        never raised, and never cached, so the next call asks again.
        """
        if (record := self.cached().get(f"{kind}:{ident}")) is not None:
            return Looked(kind, ident, record, None, False)
        arxiv, deadline = kind == "arxiv", self.clock() + DEADLINE_S
        url = "https://export.arxiv.org/api/query?id_list=" + urllib.parse.quote(ident) if arxiv else "https://api.crossref.org/works/" + urllib.parse.quote(ident, safe="/")  # fmt: skip
        agent = (
            f"{CLIENT_NAME} (mailto:{self.contact})"
            if self.contact and not arxiv
            else CLIENT_NAME
        )
        try:
            with self.spacing if arxiv else contextlib.nullcontext():
                if arxiv:
                    self.sleep(
                        max(0.0, ARXIV_SPACING_S - (self.clock() - self.last_arxiv))
                    )
                try:
                    with self.client.stream(
                        "GET", url, headers={"User-Agent": agent}
                    ) as answer:
                        if answer.status_code == 404:
                            raise NotFound(
                                f"{'arXiv' if arxiv else 'Crossref'} has no record {ident}"
                            )
                        if answer.status_code != 200:
                            raise Unreachable(f"HTTP {answer.status_code}")
                        if urllib.parse.unquote(answer.url.path) != ("/api/query" if arxiv else f"/works/{ident}"):  # a DOI of ``..`` segments would be resolved out of /works/  # fmt: skip
                            raise Unreachable("the request was not the one asked for")
                        body = read_capped(answer, deadline, self.clock)
                finally:
                    if arxiv:
                        self.last_arxiv = self.clock()
            if arxiv:
                entry = SafeET.fromstring(body, forbid_dtd=True).find(f"{ATOM}entry")
                title = (
                    " ".join((entry.findtext(f"{ATOM}title") or "").split())
                    if entry is not None
                    else ""
                )
                if not title or not re.match(r"https?://arxiv\.org/abs/", entry.findtext(f"{ATOM}id", "")):  # an error is an entry with an ``/api/errors#...`` id  # fmt: skip
                    raise NotFound(f"arXiv has no record {ident}")
                record = {"title": title, "authors": [a.findtext(f"{ATOM}name", "") for a in entry.findall(f"{ATOM}author")], "year": entry.findtext(f"{ATOM}published", "")[:4]}  # fmt: skip
            else:
                message = json.loads(body)["message"]
                record = {
                    "title": (message.get("title") or [""])[0],
                    "authors": [a.get("name") or f"{a.get('given', '')} {a.get('family', '')}".strip() for a in message.get("author", [])],
                    "year": str(((message.get("issued") or {}).get("date-parts") or [[""]])[0][0] or ""),
                }  # fmt: skip
        except NotFound as error:
            return Looked(kind, ident, None, str(error), True)
        except (
            httpx.HTTPError,
            Unreachable,
            DefusedXmlException,
            SafeET.ParseError,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
        ) as error:
            return Looked(kind, ident, None, f"could not reach or read the source ({type(error).__name__}: {str(error)[:80]})", False)  # fmt: skip
        return Looked(kind, ident, {**record, "at": utc_now()}, None, False)

    def prepare(self, agent: Agent, a: LibraryAdd | LibraryVerify) -> Looked | None:
        """Look the reference up before the lab's lock is taken (a slow request stalls only its caller).

        ``None`` when no lookup is needed: an entry the agent gave in BibTeX, a plain URL, or an entry already verified.
        """
        if isinstance(a, LibraryAdd):
            kind, ident = parse_identifier(a.identifier)
            return (
                None
                if a.bibtex is not None
                else self.lookup(kind, ident)
                if kind != "url"
                else None
            )
        _, entry = self.find(self.entries(), a.key)
        kind, ident = identity(entry)
        return (
            None
            if kind == "url" or "lab_verified" in entry.fields
            else self.lookup(kind, ident)
        )

    # ----------------------------------------------------------------------------- tools

    @staticmethod
    def clean(*texts: str | None) -> None:
        """Refuse agent text that names a hidden run: the library is shared by every agent and project (R-VIEW)."""
        if any(t and _HIDDEN_ID.search(t) for t in texts):
            raise Refusal(
                "invalid", "library text may not name a run id of the hidden evaluation"
            )

    def add(self, agent: Agent, a: LibraryAdd, looked: Looked | None) -> dict[str, Any]:
        """Add a reference to the library, unverified; the same identifier twice is one entry.

        With ``bibtex`` the entry is the agent's (title, authors, year and venue only; the identifier fields are the lab's
        own). Without it the lab writes the entry from arXiv's or Crossref's record. An entry with the same identifier is merged:
        a verified one is never changed, an unverified one takes the new fields.

        Raises
        ------
        Refusal
            ``invalid`` for a bad identifier or BibTeX, a plain URL without BibTeX, a key that names another reference, or
            a source that could not be asked; ``not_found`` if the source has no such record.
        """
        kind, ident = parse_identifier(a.identifier)
        self.clean(a.identifier, a.bibtex)
        data, lookups = self.entries(), self.cached()
        if a.bibtex is not None:
            try:
                parsed = parse_string(a.bibtex, "bibtex")
            except PybtexError as error:
                raise Refusal("invalid", f"bibtex: {str(error)[:200]}") from error
            if len(parsed.entries) != 1:
                raise Refusal("invalid", "bibtex must hold exactly one entry")
            ((key, given),) = parsed.entries.items()
            if not KEY.match(key) or not re.fullmatch(r"[a-z]{3,20}", given.type) or not given.fields.get("title") or not given.persons.get("author"):  # fmt: skip
                raise Refusal("invalid", f"the entry needs a key of 3 to 64 letters, digits and underscores starting with a letter (not {key[:30]!r}), a title and an author")  # fmt: skip
            fields, people, kind_of = (
                {f: v[:500] for f, v in given.fields.items() if f in KEPT_FIELDS},
                given.persons["author"],
                given.type,
            )
            check_braces([*fields.values(), *map(str, people)])
            self.clean(
                *fields.values(), *map(str, people)
            )  # what is stored, not the raw text: ``"H-" # "000123"``
        elif looked is None:
            raise Refusal(
                "invalid",
                "a plain URL is never opened by the lab: give its BibTeX entry, and the professor verifies it",
            )
        elif looked.record is None:
            raise Refusal("not_found" if looked.missing else "invalid", f"{looked.error}; {'check the identifier' if looked.missing else 'try again later'}")  # fmt: skip
        else:
            record = {k: re.sub(r"[{}\\]", "", v) if isinstance(v, str) else [re.sub(r"[{}\\]", "", n) for n in v] for k, v in looked.record.items()}  # braces and backslashes are BibTeX's own; the source's text has none in the file  # fmt: skip
            lookups[f"{kind}:{ident}"] = looked.record
            people = [Person(n) for n in record["authors"][:AUTHORS_KEPT]] + ([Person("others")] if len(record["authors"]) > AUTHORS_KEPT else [])  # fmt: skip
            first = ascii_word(norm(record["authors"][0]).split()[-1]) if record["authors"] and norm(record["authors"][0]) else ""  # fmt: skip
            word = next(
                (
                    ascii_word(w)
                    for w in norm(record["title"]).split()
                    if len(ascii_word(w)) >= 4
                ),
                "ref",
            )
            base = f"{first}{ascii_word(record['year'])}{word}"[:60]
            base = (
                base if base[:1].isalpha() else f"ref{base}"
            )  # KEY starts with a letter
            taken = {k.lower(): e for k, e in data.entries.items()}
            key = next((k for s in ("", *string.ascii_lowercase) if (k := f"{base}{s}").lower() not in taken or identity(taken[k.lower()]) == (kind, ident)), None)  # fmt: skip
            if key is None:
                raise Refusal("invalid", f"the library already holds 27 keys like {base}; give the entry's BibTeX with a key of your own")  # fmt: skip
            fields, kind_of = {"title": record["title"], "year": record["year"]}, "misc"
        identifying = (
            {"eprint": ident, "archiveprefix": "arXiv"}
            if kind == "arxiv"
            else {kind: ident}
        )
        entry = Entry(
            kind_of, fields={**fields, **identifying}, persons={"author": people}
        )
        same = next(
            (k for k, e in data.entries.items() if identity(e) == (kind, ident)), None
        )
        if same is not None and "lab_verified" in data.entries[same].fields:
            return {"key": same, "verified": True}
        if same is None and any(k.lower() == key.lower() for k in data.entries):
            raise Refusal(
                "invalid",
                f"the key {key} already names another reference; choose another key",
            )
        key = same or key
        data.entries[key] = entry
        self.save(data, lookups, f"library add {key}")
        return {"key": key, "verified": False}

    def verify(
        self, agent: Agent, a: LibraryVerify, looked: Looked | None
    ) -> dict[str, Any]:
        """Check an entry against arXiv's or Crossref's record and, if it matches, mark it verified; a plain URL is the professor's to verify in the console.

        Returns ``{key, verified, state, mismatch}``. ``state`` is ``verified``, ``mismatch`` (the source answered and the entry
        differs from it, or the source has no such record), ``could_not_verify`` (the source could not be asked or read: nothing
        is known, nothing is cached, ask again later) or ``needs_professor`` (a plain URL).
        """
        data = self.entries()
        key, entry = self.find(data, a.key)
        kind, ident = identity(entry)
        if "lab_verified" in entry.fields:
            return {"key": key, "verified": True, "state": "verified", "mismatch": None}
        if kind == "url":
            return {"key": key, "verified": False, "state": "needs_professor", "mismatch": "the lab never opens a plain URL; the professor verifies it in the console"}  # fmt: skip
        if looked is None or (looked.record is None and not looked.missing):
            return {"key": key, "verified": False, "state": "could_not_verify", "mismatch": getattr(looked, "error", None) or "the source was not asked; ask again"}  # fmt: skip
        lookups = self.cached()
        if looked.record is not None:
            lookups[f"{kind}:{ident}"] = looked.record
        mismatch = (
            looked.error if looked.record is None else compare(entry, looked.record)
        )
        if mismatch is None:
            entry.fields["lab_verified"] = f"{SOURCE[kind]} {utc_now()}"
        self.save(data, lookups, f"library verify {key}")
        return {"key": key, "verified": mismatch is None, "state": "verified" if mismatch is None else "mismatch", "mismatch": mismatch}  # fmt: skip

    def verify_url(self, key: str, by: str, shown: str) -> str:
        """Mark a plain-URL entry verified by ``by`` (``professor`` or ``stand_in``), who opened the link and read its title and authors; the console's form calls it.

        Parameters
        ----------
        shown : str
            :func:`fingerprint` of :func:`describe` of the entry as the page showed it. The verification covers only that.

        Raises
        ------
        Refusal
            ``not_found`` for an unknown key; ``invalid`` for an entry that has an arXiv id or a DOI (the lab verifies those),
            or one that changed after the page was drawn.
        """
        data = self.entries()
        key, entry = self.find(data, key)
        if identity(entry)[0] != "url":
            raise Refusal(
                "invalid",
                f"{key} has an arXiv id or a DOI, which the lab verifies itself (library_verify)",
            )
        if fingerprint(describe(key, entry)) != shown:
            raise Refusal(
                "invalid",
                f"{key} changed after the page was drawn; reload the page and look again",
            )
        entry.fields["lab_verified"] = f"{by} {utc_now()}"
        self.save(data, self.cached(), f"library verify {key} by {by}")
        return key

    def evidence_card(self, agent: Agent, a: AddEvidenceCard) -> dict[str, Any]:
        """Write an evidence card (a claim and the place in a verified reference that says it); return its path in the library.

        Raises
        ------
        Refusal
            ``not_found`` for an unknown key, ``unverified_reference`` for an entry not verified yet (Plan L542), ``invalid``
            for text naming a hidden run.
        """
        self.clean(a.place, a.claim)
        key, _ = self.find(self.entries(), a.key)
        self.require([key], "an evidence card")
        folder = self.root / "evidence" / key
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = folder / f"{len(list(folder.glob('*.md'))) + 1:04d}.md"
        head = yaml.safe_dump(
            {"key": key, "place": a.place, "by": agent.lab_id, "at": utc_now()},
            sort_keys=False,
        )
        write_durable(
            path,
            f"---\n{head}---\n{show(a.claim, 'notebook', heading=f'Claim, written by {agent.lab_id}')}",
        )
        notebook_commit(self.root, [path], f"evidence card {key}")
        return {"path": str(path.relative_to(self.root))}

    def search(self, agent: Agent, a: LibrarySearch) -> dict[str, Any]:
        """Return the entries whose key, title, authors or year contain every word of the query (at most 20), with their ``verified`` flag."""
        words = norm(a.query).split()
        found = [s for s in (describe(k, e) for k, e in self.entries().entries.items()) if all(w in norm(f"{s['key']} {s['title']} {' '.join(s['authors'])} {s['year']}") for w in words)]  # fmt: skip
        return {"entries": found[:SEARCH_MAX], "more": max(0, len(found) - SEARCH_MAX)}

    # ----------------------------------------------------------------------------- citation check

    def unverified(self, keys: Iterable[str]) -> dict[str, str]:
        """Return ``{key: why}`` for each key that is not in the library (``not in the library``) or not verified (``not verified``)."""
        stored = {k.lower(): e for k, e in self.entries().entries.items()}
        return {k: "not in the library" if k.lower() not in stored else "not verified" for k in dict.fromkeys(keys) if k.lower() not in stored or "lab_verified" not in stored[k.lower()].fields}  # fmt: skip

    def require(self, keys: Sequence[str], where: str) -> None:
        """Refuse with ``unverified_reference`` naming each key of ``keys`` that is missing or not verified (the citation check, Plan L550).

        ``where`` says what cites them (``a report``). Raises nothing for no keys.
        """
        if bad := self.unverified(keys):
            raise Refusal("unverified_reference", f"{where} cites {', '.join(f'{k[:64]} ({why})' for k, why in bad.items())}; add each with library_add and verify it with library_verify first")  # fmt: skip

    def flag_citations(
        self, repo: Path, base: str, commit: str, author: str
    ) -> list[str]:
        """Raise ``citation.flagged`` for the keys that the lines added from ``base`` to ``commit`` cite as ``# Ref: <key>, <place>`` and the library lacks or has not verified.

        Never refuses and never raises (any failure is logged): a fetched commit is still fetched.
        The event goes to the commit's author and, as a second event, to the postdoc (journal only, never a ping). Its summary
        names only keys of the form :data:`KEY`, so no agent text but a key reaches a news line. A key is flagged once per
        commit.

        Parameters
        ----------
        repo : pathlib.Path
            The lab's clone of the project (``project/``), which holds both commits.
        base, commit : str
            The commit the added lines are counted from (the approach's previous commit, else the main branch) and the fetched one.
        author : str
            The agent whose commit it is.

        Returns
        -------
        list of str
            The tokens cited and flagged (any text), for the caller's tests and logs.
        """
        try:  # nothing here may refuse or break a fetch: whatever fails is logged and the fetch stands
            # -G keeps git from printing files that have no such line; no external diff program, no text conversion
            diff = lab_git(repo, "diff", "-U0", "--no-color", "--no-ext-diff", "--no-textconv", "--text", "-G#[[:space:]]*Ref:", base, commit, "--")  # fmt: skip
            cited = dict.fromkeys(m[1] for line in diff.splitlines() if line.startswith("+") and not line.startswith("+++") and (m := REF_COMMENT.search(line)))  # fmt: skip
            bad = [k for k in self.unverified(cited) if (commit, k) not in self.flagged]
            self.flagged |= {(commit, k) for k in bad}
            if bad:
                named = [k for k in bad if KEY.match(k)]
                what = f"{len(bad)} key(s) that the library lacks or has not verified" + (f": {', '.join(named)}" if named else "")  # fmt: skip
                for who, text in ((author, f"commit {commit[:12]} cites {what}"), ("postdoc", f"commit {commit[:12]} of {author} cites {what}")):  # fmt: skip
                    emit(self.events, "citation.flagged", commit, text, data={"agent": who, "keys": named, "commit": commit})  # fmt: skip
        except Exception:
            logger.exception("the # Ref: scan of %s failed; the fetch stands", commit)
            return []
        return bad
