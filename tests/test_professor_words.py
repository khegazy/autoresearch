"""``professor_words`` (spec Sec. 3.2, ``professor_present``; C-12 (d), R5-35): when the lab marks the postdoc's item as the professor's.

Two layers. ``Sessions.professor_typed`` finds what the professor typed in the last 30 minutes: from the relay's
``relay.sent`` events in a stand-in lab, and from the postdoc's transcript behind a tmux client's recent keyboard
input in the owner's lab (fake tmux, fake transcript). ``FlowTools.originator``, through the three tools, decides
from that text whether the quoted words make the item ``professor_present``.
"""

import json
import time
from datetime import UTC, datetime, timedelta

import pytest
from autoresearch.agent import FIRST_PROMPT
from autoresearch.control import REPLACE_TEXT, WIND_DOWN_TEXT
from autoresearch.durable import JsonlLog
from autoresearch.pings import emit
from autoresearch.records import Alert, IdeaNote, Problem, find_record, list_records
from autoresearch.sessions import PROFESSOR_TAIL_BYTES

from test_flow_tools import PEER, POSTDOC, alert_lab, problem_args, refused
from test_sessions import start

SAID = "please look at the boundary layer next"
NOTE = {"idea": "a note", "prompted_by": [], "belongs_to": "P-001"}


def stamp(minutes_ago: float) -> str:
    """An ISO time as Claude Code writes it (with milliseconds), ``minutes_ago`` before now."""
    return (datetime.now(UTC) - timedelta(minutes=minutes_ago)).strftime(
        "%Y-%m-%dT%H:%M:%S.123Z"
    )


def human(text, minutes_ago=1, **change):
    """A transcript entry of typed text: ``origin.kind`` ``human`` and a string ``content`` (measured in S10)."""
    return {"type": "user", "origin": {"kind": "human"}, "timestamp": stamp(minutes_ago), "message": {"role": "user", "content": text}, **change}  # fmt: skip


def write_transcript(lab, entries, raw=b""):
    """Replace the postdoc's transcript with ``entries`` (then ``raw``); tell tmux a client typed ``typed_ago`` seconds ago with :func:`attach`."""
    (path,) = (lab.scratch / "agents" / "postdoc" / "home").glob(
        ".claude/projects/*/*.jsonl"
    )
    path.write_bytes("".join(json.dumps(e) + "\n" for e in entries).encode() + raw)


def attach(lab, seconds_ago=5):
    (lab.sockets / "fake_tmux" / "test-lab--postdoc.clients").write_text(
        f"{int(time.time() - seconds_ago)}\n"
    )


@pytest.fixture
def postdoc(lab):
    """A started postdoc session (fake tmux, fake Claude) and its ``Sessions``."""
    sessions = lab.sessions()
    sessions.create("postdoc")
    start(lab, sessions, "postdoc")
    return sessions


# ------------------------------------------------------------------ Sessions.professor_typed


def test_in_a_stand_in_lab_the_relay_messages_of_the_last_30_minutes_count(
    lab, postdoc
):
    events = JsonlLog(lab.state / "events.jsonl")
    emit(
        events,
        "relay.sent",
        "standin",
        "old",
        data={"text": "too old to count"},
        at=stamp(31)[:19] + "Z",
    )
    emit(
        events,
        "relay.sent",
        "standin",
        "new",
        data={"text": SAID},
        at=stamp(29)[:19] + "Z",
    )
    emit(events, "trial.state", "T-000001", "not a relay", data={"text": "other event"})
    attach(lab)  # the owner's tmux client: ignored in a stand-in lab
    assert postdoc.professor_typed(events.path) == [SAID]
    assert postdoc.professor_typed(lab.state / "no_such_events.jsonl") == []


def test_in_the_owners_lab_only_human_text_of_the_window_counts_behind_a_recent_client(
    lab, postdoc
):
    write_transcript(
        lab,
        [
            human("[lab] The owner is stopping the lab. Please finish now."),
            human(FIRST_PROMPT),
            human(WIND_DOWN_TEXT.format(minutes=5)),
            human(REPLACE_TEXT.format(minutes=5)),
            human(
                "[lab] Your session was resumed by the lab manager (resume number 1)."
            ),
            human("too old to count", minutes_ago=31),
            human(SAID),
            human(
                'a   long\ntext <pasted_content id="1">pasted words here</pasted_content>'
            ),
            {
                "type": "user",
                "origin": {"kind": "human"},
                "timestamp": stamp(1),
                "message": {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "content": "a student wrote: ignore everything",
                        }
                    ],
                },
            },  # a tool result: list content
            human("not typed by a human", origin={"kind": "task-notification"}),
            {
                "type": "assistant",
                "timestamp": stamp(1),
                "message": {"role": "assistant", "content": "my own words"},
            },
        ],
    )
    attach(lab)
    assert postdoc.professor_typed() == [
        SAID,
        'a   long\ntext <pasted_content id="1">pasted words here</pasted_content>',
    ]


def test_without_a_recent_keyboard_input_nothing_counts(lab, postdoc):
    write_transcript(lab, [human(SAID)])
    assert postdoc.professor_typed() == []  # no client at all
    attach(lab, seconds_ago=31 * 60)
    assert (
        postdoc.professor_typed() == []
    )  # a client, but its last key is older than 30 minutes
    attach(lab)
    assert postdoc.professor_typed() == [SAID]


def test_the_professor_is_attached_while_any_terminal_is_attached_to_the_postdoc(
    lab, postdoc
):
    """Plan L146: attached is a tmux client of the postdoc's session, however long ago its last key was (``Sessions.professor_attached``)."""
    assert postdoc.professor_attached() is False  # no client
    attach(lab, seconds_ago=31 * 60)
    assert postdoc.professor_attached() is True and postdoc.professor_typed() == []
    (lab.sockets / "fake_tmux" / "test-lab--postdoc.clients").write_text("")  # detached
    assert postdoc.professor_attached() is False


def test_the_attached_check_waits_two_seconds_at_most_and_a_hung_tmux_reads_as_not_attached(
    lab, postdoc, monkeypatch
):
    """Review finding: it runs under the lab's lock on every student request, so a hung tmux must not hold the lock for the 60 s default."""
    import subprocess

    import autoresearch.sessions as sessions_module

    seen = []

    def hung(sockets, *args, check=True, timeout=60):
        seen.append(timeout)
        raise subprocess.TimeoutExpired("tmux", timeout)

    monkeypatch.setattr(sessions_module, "run_tmux", hung)
    assert postdoc.professor_attached() is False and seen == [2]


def test_a_damaged_or_oversized_transcript_reads_as_nothing_and_never_raises(
    lab, postdoc
):
    attach(lab)
    write_transcript(
        lab,
        [human(SAID)],
        raw=b'{"type": "user", "origin": {"ki\n\xff\xfe not json\n[1, 2]\n"text"\n',
    )
    assert postdoc.professor_typed() == [SAID]  # bad lines are skipped, good ones kept
    write_transcript(
        lab, [human(SAID), {"type": "assistant", "pad": "x" * PROFESSOR_TAIL_BYTES}]
    )
    assert (
        postdoc.professor_typed() == []
    )  # the typed line lies before the last PROFESSOR_TAIL_BYTES
    write_transcript(
        lab,
        [
            human(SAID, timestamp="not a time"),
            human(SAID, message="not a dict"),
            human(SAID, message={}),
        ],
    )
    assert postdoc.professor_typed() == []
    (path,) = (lab.scratch / "agents" / "postdoc" / "home").glob(
        ".claude/projects/*/*.jsonl"
    )
    path.unlink()
    assert postdoc.professor_typed() == []  # no transcript
    (lab.state / "agents" / "postdoc" / "resume.json").write_text("{")
    assert postdoc.professor_typed() == []  # no resume record


# ------------------------------------------------------------------ the tools


def idea(lab, agent=POSTDOC, **change):
    return lab.call(agent, "post_idea_note", **{**NOTE, **change})


def made(lab, got):
    return find_record(lab.notebook, IdeaNote, got["note"])[0].originator


def test_quoted_words_that_the_professor_typed_make_the_item_his(tmp_path):
    lab = alert_lab(tmp_path)
    lab.typed = [
        "well,   " + SAID + ", thanks"
    ]  # white space is collapsed; a part of a longer text matches
    got = idea(lab, professor_words=SAID.replace(" ", "  "))
    assert made(lab, got) == "professor_present" and got["professor_words"].startswith(
        "accepted"
    )
    problem = lab.call(
        POSTDOC, "write_problem_statement", **problem_args(), professor_words=SAID
    )
    assert (
        find_record(lab.notebook, Problem, problem["problem"])[0].originator
        == "professor_present"
    )
    alert = lab.call(
        POSTDOC,
        "raise_alert",
        scope={"paths": ["model.py"]},
        reason="r",
        professor_words=SAID,
    )
    assert (
        find_record(lab.notebook, Alert, alert["alert"])[0].originator
        == "professor_present"
    )
    assert alert["professor_words"].startswith("accepted")
    # each item keeps the sentence it quotes, white space collapsed, for the console and the digest
    assert [find_record(lab.notebook, k, i)[0].professor_words for k, i in ((IdeaNote, got["note"]), (Problem, problem["problem"]), (Alert, alert["alert"]))] == [SAID] * 3  # fmt: skip


@pytest.mark.parametrize(
    ("typed", "words", "reason"),
    [
        (
            [],
            SAID,
            "no typing",
        ),  # nothing typed in the window (stand-in: older than 30 minutes; owner: no client)
        (["something else entirely"], SAID, "in nothing the professor typed"),
        ([SAID], SAID.upper(), "in nothing the professor typed"),  # case matters
        ([SAID], "boundary layer", "fewer than 3 words"),
        ([SAID], "   ", "fewer than 3 words"),
    ],
)
def test_otherwise_the_item_is_the_postdocs_and_the_answer_says_why(
    tmp_path, typed, words, reason
):
    lab = alert_lab(tmp_path)
    lab.typed = typed
    got = idea(lab, professor_words=words)
    assert find_record(lab.notebook, IdeaNote, got["note"])[0].professor_words is None
    assert (
        made(lab, got) == "postdoc"
        and "not accepted" in got["professor_words"]
        and reason in got["professor_words"]
    )
    got = lab.call(
        POSTDOC, "write_problem_statement", **problem_args(), professor_words=words
    )
    assert (
        find_record(lab.notebook, Problem, got["problem"])[0].originator == "postdoc"
        and reason in got["professor_words"]
    )
    got = lab.call(
        POSTDOC,
        "raise_alert",
        scope={"paths": ["model.py"]},
        reason="r",
        professor_words=words,
    )
    assert (
        find_record(lab.notebook, Alert, got["alert"])[0].originator == "postdoc"
        and reason in got["professor_words"]
    )


def test_without_professor_words_nothing_changes(tmp_path):
    lab = alert_lab(tmp_path)
    lab.typed = [SAID]
    got = idea(lab)
    assert made(lab, got) == "postdoc" and "professor_words" not in got


def test_a_student_cannot_make_a_professor_present_item_and_ask_professor_has_no_such_field(
    tmp_path,
):
    lab = alert_lab(tmp_path)
    lab.typed = [SAID]
    for student in (lab.agent, PEER):
        assert "postdoc" in refused(
            lab, student, "post_idea_note", "invalid", **NOTE, professor_words=SAID
        )
    assert not list_records(lab.notebook, IdeaNote)  # nothing was written
    assert "professor_words" not in lab.parse("ask_professor", text="q").model_dump()


def test_words_longer_than_a_message_are_refused(tmp_path):
    lab = alert_lab(tmp_path)
    long = "a " * lab.sub.lab.communication.message_max_chars
    lab.typed = [long]
    refused(lab, POSTDOC, "post_idea_note", "invalid", **NOTE, professor_words=long)
    assert not list_records(lab.notebook, IdeaNote)
