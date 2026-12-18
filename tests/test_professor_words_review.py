"""Adversarial review of ``professor_words`` (D-086; spec Sec. 3.2, ``professor_present``): tests meant to fail on real defects.

Each test names the defect it shows. Fixtures and helpers come from ``test_professor_words`` and ``test_flow_tools``.
"""

import json

from autoresearch.durable import JsonlLog, tail_jsonl
from autoresearch.pings import emit
from autoresearch.records import Alert, IdeaNote, Problem, find_record

from test_flow_tools import POSTDOC, alert_lab
from test_professor_words import (  # noqa: F401  (postdoc is a fixture)
    NOTE,
    attach,
    human,
    postdoc,
    stamp,
    write_transcript,
)


def test_a_quote_must_be_whole_words_not_a_piece_of_a_longer_word(tmp_path):
    """Defect: ``quote in text`` matches characters, so a quote may begin or end inside a word.

    The professor typed "please unfreeze the encoder"; "freeze the encoder" (the opposite instruction) is not words he
    typed, yet it is accepted and the item is marked his.
    """
    lab = alert_lab(tmp_path)
    lab.typed = ["please unfreeze the encoder"]
    got = lab.call(
        POSTDOC, "post_idea_note", **NOTE, professor_words="freeze the encoder"
    )
    assert (
        find_record(lab.notebook, IdeaNote, got["note"])[0].originator == "postdoc"
    ), got


def test_a_time_in_the_future_is_not_within_the_last_30_minutes(lab, postdoc):  # noqa: F811
    """Defect (low): ``now - t <= window`` holds for every future ``t``, so a future-dated line stays "recent" for ever."""
    events = JsonlLog(lab.state / "events.jsonl")
    emit(events, "relay.sent", "standin", "future", data={"text": "dated next year words"}, at="2027-12-17T00:00:00Z")  # fmt: skip
    assert postdoc.professor_typed(events.path) == []
    write_transcript(lab, [human("dated next year words", minutes_ago=-60 * 24 * 365)])
    attach(lab)
    assert postdoc.professor_typed() == []


def test_one_damaged_human_line_does_not_hide_every_other_typed_text(lab, postdoc):  # noqa: F811
    """Defect (low): the per-entry ``e["message"]["content"]`` sits inside the one ``try``, so a single recent human entry
    without ``message`` makes the whole read ``[]`` (``tail_jsonl`` itself skips bad lines one by one)."""
    write_transcript(lab, [human("please look at the boundary layer"), {"type": "user", "origin": {"kind": "human"}, "timestamp": stamp(1)}])  # fmt: skip
    attach(lab)
    assert postdoc.professor_typed() == ["please look at the boundary layer"]


def test_tail_jsonl_keeps_a_whole_line_that_starts_exactly_at_the_cut(tmp_path):
    """Defect (low): with a file longer than ``max_bytes`` the first line read is always dropped, even when the cut falls
    on a line boundary and that line is whole."""
    path = tmp_path / "log.jsonl"
    second = json.dumps({"b": 2}) + "\n"
    path.write_text(json.dumps({"a": 1}) + "\n" + second)
    assert tail_jsonl(path, len(second)) == [{"b": 2}]


def test_records_keep_their_common_fields_first_in_the_frontmatter():
    """Defect (low): ``class IdeaNote(Record, Quoted)`` puts the mixin's field first in pydantic's order, so every problem,
    idea note and alert file now begins with ``professor_words: null`` before ``id`` and ``kind``."""
    for cls in (IdeaNote, Problem, Alert):
        assert list(cls.model_fields)[:4] == [
            "id",
            "kind",
            "originator",
            "created_at",
        ], cls
