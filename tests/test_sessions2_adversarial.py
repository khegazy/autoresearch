"""Adversarial review of the second sessions track (nudges, the probe session, the handoff and its replacement).

Each test states a rule the code broke before its fix; the rule's source is in the docstring. Runs against the
fakes of ``tests/fakes``, like ``test_sessions2.py``.
"""

import json
import os
import sys
import time

import autoresearch.sessions as sessions_module
import pytest
from autoresearch.control import probe_session_reading
from autoresearch.records import Handoff, find_record, write_record

from test_flow_tools import NOTE, ended, lab_with
from test_sessions2 import (  # noqa: F401 - fixtures
    S1,
    idle,
    one,
    probe,
    quick,
    run_calls,
)

# ------------------------------------------------------------------------------------ the nudge


def test_a_nudge_never_ends_a_turn_that_began_after_the_stop(lab, one, monkeypatch):  # noqa: F811
    """A turn that began after the Stop hook allowed a stop (a background ``the-lab wait`` returned, or the owner typed)
    makes no lab call until its first tool call ends; a long tool call writes nothing to the transcript. Such an agent
    is working, and ``Sessions.nudge`` must not end it (its docstring: "Ending an idle session loses no work"; the
    user's concern: never kill an agent that is working). The transcript written after the stop is the sign."""
    monkeypatch.setattr(sessions_module, "IDLE_SECONDS", 300.0)
    idle(one, S1, seconds=2000.0)  # the Stop hook allowed a stop half an hour ago
    when = (
        time.time() - 600
    )  # a new turn wrote its tool call ten minutes ago; the tool still runs
    for path in (one.sessions.work_dir(S1) / "home").glob(".claude/projects/*/*.jsonl"):
        os.utime(path, (when, when))
    before = run_calls(lab)
    assert one.sessions.nudge(S1, "Wake up.") is False
    assert run_calls(lab) == before


# ------------------------------------------------------------------------------------ the probe session


def test_the_probe_runs_the_status_line_with_the_labs_own_python(lab, probe):  # noqa: F811
    """The probe session runs on the login node, outside every container, where ``/usr/bin/python3`` (the shebang of
    ``hooks/status_line``) may be far older than the script needs (3.6 on Perlmutter's login nodes: ``dict | None`` in a
    signature is a TypeError there), so the probe would never answer and a usage pause would never end by the lab's own
    reading (``control.probe_session_reading``). The status line of the probe must name the lab's own interpreter."""
    sessions, home = probe
    assert probe_session_reading(sessions) is not None
    args = json.loads((home / "probe_run.json").read_text())["args"]
    command = json.loads(args[args.index("--settings") + 1])["statusLine"]["command"]
    assert command.startswith(f"{sys.executable} -I ")


# ------------------------------------------------------------------------------------ the handoff


def test_an_id_that_names_no_record_is_not_cited_once_a_handoff_note_exists(tmp_path):
    """``glob_records`` with an id must find only that record (``find_record``: "the record of kind cls with this id").
    The handoff's path has no ``{id}``, so before the fix any id matched every handoff note: a made-up ``A-0093``
    "named" a record and its digits passed the typed-number rule (``FlowTools.typed_digits``: "an id that names
    nothing keeps its digits"), and ``find_record(Handoff, "HO-P-002")`` returned P-001's note."""
    lab = lab_with(tmp_path)
    ended(lab)
    assert lab.call(lab.agent, "write_handoff", approach="A-001", **NOTE)["ok"]
    assert lab.flow.names("A-0093") is False
    assert lab.flow.typed_digits("the error was A-0093") == ["0", "0", "9", "3"]
    assert find_record(lab.notebook, Handoff, "HO-P-001")[0].problem == "P-001"
    with pytest.raises(FileNotFoundError):
        find_record(lab.notebook, Handoff, "HO-P-002")


def test_the_handoff_cap_counts_the_characters_of_the_note(tmp_path):
    """Spec Sec. 2.3 ``communication.handoff_max_chars`` (12000; D-050: the note is "capped at" it) counts characters
    of the note. Counting its JSON encoding made a character outside ASCII (a Greek letter of a physics note) count 6
    and refused a note of 3000 characters."""
    lab = lab_with(tmp_path)
    ended(lab)
    greek = {**NOTE, "learned": ["\N{GREEK SMALL LETTER SIGMA}" * 3000]}
    assert lab.call(lab.agent, "write_handoff", approach="A-001", **greek)["ok"]


def test_a_student_whose_note_a_peer_rewrote_is_still_replaced(tmp_path):
    """D-049/D-050: every student is replaced at the end of its approach, once it has written the problem's handoff
    note. The note is one per problem and the next departing student (a peer on the same problem) rewrites it, so the
    note's ``student`` field alone forgot the first writer: if it was not replaced at once (paused alone for ``disk``
    or ``security``, or its replacement failed), it was never replaced, and its Stop gate lets it idle for ever."""
    lab = lab_with(tmp_path)
    ended(lab)
    assert lab.call(lab.agent, "write_handoff", approach="A-001", **NOTE)["ok"]
    note = find_record(lab.notebook, Handoff, "HO-P-001")[0]
    write_record(
        lab.notebook, note.model_copy(update={"student": "student2-g1"})
    )  # the peer's rewrite
    assert lab.view.finished_students()[lab.agent.lab_id] == "problems/P-001/handoff.md"
