"""Away mode (package AW, Phase 3; spec Section 10, item 4): the owner's ``away on|off``, the cycle that keeps the students to ``away.max_students``, and the console's switch.

Runs against the fakes of ``tests/fakes`` with a clock the test advances, as ``tests/test_control.py`` does.
"""

import datetime as dt
import re
from zoneinfo import ZoneInfo

import pytest
from autoresearch.control import AwayConfig, Control, UsageConfig, read_away
from autoresearch.digest import write_digest
from autoresearch.durable import JsonlLog, read_jsonl
from autoresearch.lab_view import LabView
from autoresearch.records import (
    Digest,
    Meeting,
    Question,
    append_decision,
    list_records,
    write_record,
)
from autoresearch.trial import write_durable

from helpers import make_agent, make_control, make_phase1
from test_control import POSTDOC, states

S1, S2, S3 = "student1-g1", "student2-g1", "student3-g1"
STAGGER = 300.0  # ``UsageConfig.resume_stagger_minutes`` 5 minutes, in seconds


@pytest.fixture
def three(lab):
    """A running postdoc and three running students, in a lab at phase 3 (``Control.away`` is given)."""
    rig = make_control(lab, POSTDOC, S1, S2, S3)
    rig.control.away, rig.waiting = AwayConfig(), set()
    rig.control.awaiting = lambda: rig.waiting
    return rig


def test_away_is_refused_before_phase_3_and_for_a_bad_state(lab, three):
    early = make_control(lab, start=False)
    answer = early.control.command("away", {"state": "on"})
    assert answer["ok"] is False and "Phase 3" in answer["reason"]
    assert (
        "state on or off" in three.control.command("away", {"state": "maybe"})["reason"]
    )
    assert "already off" in three.control.command("away", {"state": "off"})["reason"]
    assert read_away(three.sessions.state) is None and three.control.away_cycle() == []


def test_away_with_three_students_pauses_the_two_newest(three):
    answer = three.control.command("away", {"state": "on"})
    assert answer["ok"] and answer["reason"].startswith(
        "away mode is on; paused: student3-g1, student2-g1"
    )
    assert states(three) == {POSTDOC: ("running", None), S1: ("running", None), S2: ("paused", "away"), S3: ("paused", "away")}  # fmt: skip
    assert read_away(three.sessions.state).until is None
    assert [e["subject"] for e in three.events("away.on")] == ["lab"]
    assert "already on" in three.control.command("away", {"state": "on"})["reason"]


def test_a_student_who_finishes_a_problem_while_away_stays_paused(three):
    three.control.command("away", {"state": "on"})
    three.waiting = {S1}  # its problem-finishing report waits for the professor
    assert three.control.away_cycle() == [S1]
    assert states(three)[S1] == ("paused", "away") and three.control.queue == []
    answer = three.control.command(
        "resume", {"agent": S1}
    )  # not "started nobody": the reason is given
    assert answer["ok"] is False and f"{S1} is held while you are away; run `away off`" in answer["reason"]  # fmt: skip
    three.control.resume()  # the limit is free now: one student starts, oldest first; the one that waits and the newest do not
    assert {a for a in (S1, S2, S3) if states(three)[a][0] == "running"} == {S2}
    assert [a for _, a in three.control.queue] == [S1, S3]


def test_a_lab_wide_pause_and_resume_while_away_keeps_the_limit_and_off_resumes_the_held_back(
    three,
):
    three.control.command("away", {"state": "on"})
    three.waiting = {S1}
    three.control.away_cycle()
    three.control.pause()  # rewrites the away pauses as owner_pause
    three.control.resume()
    assert {a for a in (S1, S2, S3) if states(three)[a][0] == "running"} == {S2}
    three.waiting = set()
    now = three.clock()
    answer = three.control.command("away", {"state": "off"})
    assert answer["ok"] and "resuming: student1-g1, student3-g1" in answer["reason"]
    assert three.control.queue == [
        (now, S1),
        (now + STAGGER, S3),
    ]  # the held-back ones, staggered, in admission order
    three.control.drain()
    three.clock.advance(STAGGER)
    three.control.drain()
    assert {states(three)[a][0] for a in (S1, S2, S3)} == {"running"}


@pytest.mark.parametrize("how", ["not a record", "an error of the file system"])
def test_away_off_while_the_pause_file_cannot_be_read_queues_nobody_and_says_nothing_of_the_file(
    three, how
):
    """D-286: an unreadable ``state/pause.json`` counts as a pause (``Control.held_by_pause``), as in ``resume <agent>``: the held-back students stay paused until the lab-wide ``resume``, and the answer holds no path."""
    three.control.command("away", {"state": "on"})
    three.waiting = {S1}
    three.control.away_cycle()
    assert states(three)[S1] == ("paused", "away")
    pause_file = three.sessions.state / "pause.json"
    pause_file.write_text('{"SECRET-CONTENT": not json') if how == "not a record" else pause_file.mkdir()  # fmt: skip
    three.waiting = set()
    answer = three.control.command("away", {"state": "off"})
    assert answer["ok"] is True and answer["reason"].startswith("away mode is off; resuming: nobody")  # fmt: skip
    assert "SECRET-CONTENT" not in str(answer) and str(three.sessions.state) not in str(answer)  # fmt: skip
    assert states(three)[S1] == ("paused", "away") and three.control.queue == []


def test_away_on_while_a_record_cannot_be_loaded_answers_with_its_field_and_not_its_values(
    three, tmp_path
):
    """D-286: ``away_cycle`` reads the notebook (``awaiting_professor``); the error of ``read_record`` must not quote the file's values to the command, whose answer a stand-in professor may see."""
    (tmp_path / "questions").mkdir()
    (tmp_path / "questions" / "Q-0001.md").write_text("---\nid: Q-0001\nkind: question\noriginator: postdoc\ncreated_at: '2026-12-14T10:00:00Z'\ntext: t\nsurprise: MARKER-SECRET\n---\n")  # fmt: skip
    three.control.awaiting = lambda: {
        q.originator for q in list_records(tmp_path, Question)
    }
    answer = three.control.command("away", {"state": "on"})
    assert answer["ok"] is False and "surprise" in answer["reason"] and "MARKER-SECRET" not in str(answer)  # fmt: skip


def test_a_successor_of_a_replaced_student_does_not_start_while_away(three):
    three.control.command("away", {"state": "on"})
    three.control.replace(
        S3
    )  # the limit is reached by student1: the successor waits in the queue
    assert states(three)["student3-g2"] == ("stopped", "created")
    assert [a for _, a in three.control.queue] == ["student3-g2"]
    three.control.command("away", {"state": "off"})
    assert three.control.drain() == ([S2], [])  # admission order, one every stagger
    three.clock.advance(STAGGER)
    assert three.control.drain() == (["student3-g2"], [])


def test_a_failed_start_after_away_off_is_reported_once(three, monkeypatch):
    three.control.command("away", {"state": "on"})
    real = three.sessions.start

    def start(agent_id, prompt=None):
        if agent_id == S2:
            raise RuntimeError("image missing")
        return real(agent_id, prompt)

    monkeypatch.setattr(three.sessions, "start", start)
    three.control.command("away", {"state": "off"})
    for _ in range(3):  # the cycle does not queue the held student again
        three.control.drain()
        three.control.away_cycle()
    assert len([e for e in three.events("agent.died") if e["subject"] == S2]) == 1
    monkeypatch.setattr(three.sessions, "start", real)
    three.control.resume(S2)  # the owner asks again
    assert states(three)[S2][0] == "running"


def test_a_corrupt_away_file_counts_as_away_and_off_rewrites_it(three):
    three.control.command("away", {"state": "on"})
    write_durable(three.sessions.state / "away.json", "{not json\n")
    assert three.control.is_away() and "already on" in three.control.command("away", {"state": "on"})["reason"]  # fmt: skip
    answer = three.control.command("away", {"state": "off"})
    assert answer["ok"] and read_away(three.sessions.state).until is not None
    assert states(three)[POSTDOC] == ("running", None) and not three.control.is_away()


def test_away_off_resumes_the_students_oldest_first_with_the_stagger(three):
    three.control.command(
        "pause", {"agent": S1}
    )  # paused by the owner for another reason: away leaves it alone
    three.control.command("away", {"state": "on"})
    three.waiting = {S2}
    three.control.away_cycle()
    now = three.clock()
    answer = three.control.command("away", {"state": "off"})
    assert answer["ok"] and "resuming: student2-g1, student3-g1" in answer["reason"]
    assert three.control.queue == [(now, S2), (now + STAGGER, S3)]
    assert read_away(three.sessions.state).until is not None and three.events(
        "away.off"
    )
    assert three.control.drain() == ([S2], []) and states(three)[S3] == (
        "paused",
        "away",
    )
    three.clock.advance(STAGGER)
    assert three.control.drain() == ([S3], [])
    assert states(three)[S1] == ("paused", "owner_pause")


def test_a_restart_of_serve_while_away_keeps_away(lab, three):
    three.control.command("away", {"state": "on"})
    again = Control(three.sessions, JsonlLog(lab.state / "events.jsonl"), UsageConfig(), lambda a: None, lambda by: "", dict, lab.sockets, three.clock, away=AwayConfig())  # fmt: skip
    assert "already on" in again.command("away", {"state": "on"})["reason"]
    again.resume()  # nothing starts an away pause while away
    assert states(three)[S2] == ("paused", "away")
    three.sessions.start(
        S3, None
    )  # a student that got going anyway (a successor) is paused again, newest first
    assert again.away_cycle() == [S3]
    three.control.command("away", {"state": "off"})
    third = Control(three.sessions, JsonlLog(lab.state / "events.jsonl"), UsageConfig(), lambda a: None, lambda by: "", dict, lab.sockets, three.clock, away=AwayConfig())  # fmt: skip
    assert third.away_cycle() == [S2, S3] and [a for _, a in third.queue] == [
        S2,
        S3,
    ]  # the resume a crash interrupted is finished


def test_max_students_and_the_lab_pause(lab):
    rig = make_control(lab, POSTDOC, S1, S2, S3)
    rig.control.away = AwayConfig(max_students=2)
    assert rig.control.command("away", {"state": "on"})["reason"].startswith(
        "away mode is on; paused: student3-g1"
    )
    rig.control.pause()
    rig.control.command("away", {"state": "off"})
    assert rig.control.queue == [] and read_pause_exists(
        rig
    )  # a lab paused as a whole queues nothing


def read_pause_exists(rig):
    return (rig.sessions.state / "pause.json").exists()


def test_who_waits_for_the_professor(tmp_path):
    lab = make_phase1(tmp_path)
    view = LabView(lab.sub, lab.tools, lab.sessions)
    lab.write_report("RP-001")
    lab.write_report("RP-002", stage="close", originator="student2-g1")
    lab.write_report("RP-003", stage="close")
    for report in ("RP-002", "RP-003"):
        append_decision(lab.decisions, kind="mark", by="postdoc", target=report, value="accepted_by_postdoc", verdict="good", record_sha256="a" * 64)  # fmt: skip
    append_decision(lab.decisions, kind="mark", by="professor", target="RP-003", value="approved_by_professor", record_sha256="a" * 64)  # fmt: skip
    meeting = {"originator": "postdoc", "created_at": "2026-12-14T10:00:00Z", "type": "result_review", "convener": "student1-g1", "invitees": []}  # fmt: skip
    write_record(
        lab.notebook,
        Meeting(id="M-1001", professor="requested", status="synthesis", **meeting),
    )
    write_record(
        lab.notebook,
        Meeting(id="M-1002", professor="requested", status="closed", **meeting),
    )
    write_record(lab.notebook, Meeting(id="M-1003", professor="none", **meeting))
    assert view.awaiting_professor() == {"student2-g1", "student1-g1"}


def test_the_console_switch_and_the_digests_of_the_period(tmp_path):
    """The Agents page offers the switch from phase 3 only, through the console's form and CSRF token; the Digest page lists the period's digests."""
    from test_console import Rig

    before = Rig(tmp_path / "early")
    before.login()
    assert "Away mode" not in before.get("/agents").text
    rig = Rig(tmp_path / "late", lab=make_phase1(tmp_path / "late", lab_changes={"lab": {"instance": "test-lab", "site": "test", "phase": 3}}))  # fmt: skip
    rig.login()
    page = rig.get("/agents").text
    assert "Away mode" in page and 'action="/away"' in page and 'value="on"' in page
    assert rig.act("/away", button="on").status_code == 200 and rig.control.commands == [("away", {"state": "on"})]  # fmt: skip
    assert rig.post("/away", {"button": "on"}).status_code == 403  # no CSRF token
    write_record(rig.lab.notebook, Digest(id="D-2026-12-14", originator="lab_manager", created_at="2026-12-14T07:00:00Z", period={"start": "2026-12-13T07:00:00Z", "end": "2026-12-14T07:00:00Z"}, facts={}))  # fmt: skip
    write_durable(
        rig.control.state / "away.json",
        '{"since": "2026-12-14T06:00:00Z", "until": null}',
    )
    assert "Digests of your away period" in rig.get("/digest").text and "D-2026-12-14" in rig.get("/digest").text.split("away period")[1]  # fmt: skip
    write_durable(
        rig.control.state / "away.json", "{not json\n"
    )  # an unreadable file: the pages say so and do not fail
    assert (
        "Unknown" in rig.get("/agents").text and rig.get("/digest").status_code == 200
    )


# ------------------------------------------------------------ the one summary of the away period (spec Sec. 10, item 4)

LATE = {
    "lab": {"instance": "test-lab", "site": "test", "phase": 3}
}  # ``make_phase1``'s settings at phase 3


def local(hours: float = 0) -> dt.datetime:
    """The lab clock in the digest's zone, ``hours`` from now."""
    return dt.datetime.now(ZoneInfo("America/Los_Angeles")) + dt.timedelta(hours=hours)


def test_away_off_writes_one_summary_of_the_period_and_no_day_takes_it_for_its_predecessor(
    three, tmp_path
):
    book = make_phase1(tmp_path / "book", lab_changes=LATE)
    three.control.away_summary = lambda since: write_digest(
        book.sub, lambda: [], local(), since
    )  # as ``serve`` wires it
    three.control.command("away", {"state": "on"})
    answer = three.control.command(
        "away", {"state": "off"}
    )  # an away period of seconds: shorter than any digest interval
    [summary] = list_records(book.notebook, Digest)
    assert summary.away and re.fullmatch(r"D-\d{4}-\d\d-\d\d-away-\d{6}", summary.id)  # fmt: skip
    assert summary.period.start == read_away(three.sessions.state).since and summary.period.end <= read_away(three.sessions.state).until  # fmt: skip
    assert f"the summary of your away period is digest {summary.id}" in answer["reason"]
    assert [e["data"] for e in three.events("away.off")] == [{"summary": summary.id}]
    assert (
        "This is the one summary of your away period"
        in book.sub.find(Digest, summary.id)[1]
    )
    daily = book.sub.find(Digest, write_digest(book.sub, lambda: [], local(2)))[0]
    assert (
        not daily.away and daily.period.start < summary.period.start
    )  # a day's digest runs from the last day's, not from the return
    assert len(list_records(book.notebook, Digest)) == 2


def test_the_summary_is_written_while_the_lab_is_still_away_and_a_repeat_rewrites_the_same_record(
    three, tmp_path
):
    book = make_phase1(tmp_path / "book", lab_changes=LATE)
    seen = []

    def summarize(since):
        seen.append(
            three.control.is_away()
        )  # a crash here leaves the lab away, so the repeated ``away off`` finishes the job
        return write_digest(book.sub, lambda: [], local(), since)

    three.control.away_summary = summarize
    three.control.command("away", {"state": "on"})
    three.control.command("away", {"state": "off"})
    assert seen == [True]
    [summary] = list_records(book.notebook, Digest)
    again = write_digest(
        book.sub, lambda: [], local(), summary.period.start
    )  # the same period
    assert again == summary.id and len(list_records(book.notebook, Digest)) == 1
    assert [e["subject"] for e in read_jsonl(book.sub.events.path) if e["event"] == "digest.ready"] == [summary.id]  # announced once  # fmt: skip
    other = write_digest(
        book.sub, lambda: [], local(), "2026-12-14T10:00:01Z"
    )  # another period ending in the same minute
    assert (
        other == "D-2026-12-14-away-100001"
        and len(list_records(book.notebook, Digest)) == 2
    )


def test_a_summary_that_fails_does_not_keep_the_owner_away(three, caplog):
    def broken(since):
        raise OSError("disk full")

    three.control.away_summary = broken
    three.control.command("away", {"state": "on"})
    answer = three.control.command("away", {"state": "off"})
    assert (
        answer["ok"]
        and "summary" not in answer["reason"]
        and not three.control.is_away()
    )
    assert [e.get("data") for e in three.events("away.off")] == [{}] and "could not be written" in caplog.text  # fmt: skip


def test_the_summary_is_listed_first_and_marked_and_the_postdoc_comments_on_the_day_not_on_it(
    tmp_path,
):
    from test_console import Rig

    rig = Rig(tmp_path / "late", lab=make_phase1(tmp_path / "late", lab_changes=LATE))
    rig.login()
    daily = write_digest(rig.lab.sub, lambda: [], local())
    summary = write_digest(rig.lab.sub, lambda: [], local(1), (local(-5)).astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"))  # fmt: skip
    write_digest(rig.lab.sub, lambda: [], local(25))  # a later day
    page = rig.get("/digest").text
    assert page.index("the summary of your away period") < page.index(f"<h2>D-{local(25):%Y-%m-%d}") < page.index(f"<h2>{daily}</h2>")  # fmt: skip
    assert rig.act("/digest_read", digest=summary).status_code == 200 and rig.decisions("digest_read")[0].target == summary  # fmt: skip
    postdoc = rig.lab.call(make_agent("postdoc", "postdoc"), "lab_state")
    assert (
        postdoc["latest_digest"] == f"D-{local(25):%Y-%m-%d}"
    )  # never the summary, which holds no day
