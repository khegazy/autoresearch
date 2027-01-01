"""Adversarial tests of the console's research pages (fresh-context review of ``autoresearch/console.py`` at 60360e5).

Each test exposed a defect that is fixed, or pins a guarantee the review found unguarded. They reuse the planted lab
of ``helpers.plant_lab`` and the logged-in rigs of ``test_console_pages``.
"""

from __future__ import annotations

import re
import subprocess
import unicodedata
from datetime import UTC, datetime, timedelta

import pytest
from autoresearch import console, rread
from autoresearch.records import (
    Alert,
    Approach,
    Candidate,
    Problem,
    Question,
    Report,
    Scope,
    append_decision,
    find_record,
    record_sha256,
    write_record,
    write_state_json,
)

from helpers import PROXY_AGENTS, make_agent, plant_hidden, plant_lab
from test_console_pages import crawl, git_lab, rig_for

# ------------------------------------------------------------------------------ agent text stays inert


@pytest.mark.parametrize("who", ["professor", "stand_in"])
def test_a_character_reference_in_markdown_puts_no_format_character_on_any_page(
    tmp_path, monkeypatch, who
):
    """R-SHOW shows a format character (Cf: the bidirectional overrides, zero-width characters) as ``<U+XXXX>``.

    CommonMark decodes numeric character references (``&#x202E;``), so before the fix an agent typed the reference
    in a markdown body (an approach note's plan, a closing summary) and the page held the raw U+202E, which reverses
    the text after it on the owner's screen.
    """
    rig = rig_for(tmp_path, monkeypatch, who)
    refs = "a &#x202E;desrever&#x202C; b &#8238;x &#x2066;y &#x200B;z &#xFEFF; &#x2028;"
    a001, _ = find_record(rig.lab.notebook, Approach, "A-001")
    write_record(rig.lab.notebook, a001, "plan " + refs)
    pages = crawl(rig)
    assert "&amp;#x202E;desrever" in pages["/students/student1-g1"]
    for path, text in pages.items():
        found = {f"U+{ord(c):04X}" for c in text if unicodedata.category(c) in ("Cf", "Zl", "Zp")}  # fmt: skip
        assert not found, (path, found)


# ------------------------------------------------------------------------------ log tails


def test_a_log_tail_longer_than_the_text_cap_still_shows_its_newest_line(
    tmp_path, monkeypatch
):
    """A log tail is up to ``rread.TAIL_BYTES`` (32 KiB), but ``Console.t`` cut every text at ``SHOWN_MAX`` (20 000) characters from the start.

    So a log of 200 lines of 150 characters (about 30 KB, under the reader's limits) lost its newest third, while the page
    said "The whole file:". The newest lines are the point of a tail.
    """
    rig = rig_for(tmp_path, monkeypatch)
    x0 = rig.lab.trials["x0"]
    lines = [f"line {i:03d} " + "x" * 140 for i in range(199)] + ["LAST-LINE-MARK"]
    (rig.lab.root / "trials" / x0 / "stdout.log").write_text("\n".join(lines) + "\n")
    page = rig.get(f"/trials/{x0}").text
    assert "The whole file:" in page and "LAST-LINE-MARK" in page and "line 000 " in page  # fmt: skip


def test_a_log_of_one_long_line_shows_its_end_not_nothing(tmp_path, monkeypatch):
    """A progress bar writes ``\\r`` and no newline, so a long stderr is one line; the tail dropped its first, cut line, which was all of it."""
    rig = rig_for(tmp_path, monkeypatch)
    x0 = rig.lab.trials["x0"]
    (rig.lab.root / "trials" / x0 / "stderr.log").write_text("step 10%\r" * 20_000 + "FINAL-MARK")  # fmt: skip
    page = rig.get(f"/trials/{x0}").text
    assert "FINAL-MARK" in page


# ------------------------------------------------------------------------------ what the owner reads is true


def test_an_abandoned_approach_says_so_in_its_task_and_not_working(
    tmp_path, monkeypatch
):
    """``A-004`` of the planted lab is abandoned; its task said "working (no trial in flight)" (the last rule), or with an
    open request of its student on another approach "waiting on request ...". An ended approach says it has ended."""
    rig = rig_for(tmp_path, monkeypatch)
    lab = rig.lab
    entry = next(e for e in lab.view.student_view("student2-g1")["approaches"] if e["approach"] == "A-004")  # fmt: skip
    assert entry["flow_status"] == "abandoned"
    assert entry["task"] == "nothing; the approach was abandoned"
    lab.call(make_agent("student2-g1"), "request_postdoc", reason="blocked", problem="P-002", fields={"attempts": ["a", "b"], "searched": "x"}, text="stuck")  # fmt: skip
    assert lab.view.student_view("student2-g1")["approaches"][-1]["task"] == "nothing; the approach was abandoned"  # fmt: skip
    page = rig.get("/students/student2-g1").text
    assert "Task now: nothing; the approach was abandoned" in page


# ------------------------------------------------------------------------------ one bad record


def test_a_record_that_does_not_validate_is_named_on_the_page_it_breaks(
    tmp_path, monkeypatch
):
    """A notebook record that fails validation (an older schema, a hand edit) made every page that reads its kind answer
    "Refused (400): bad request", so the owner could not tell what to repair. Showing the other records instead would let
    "Needs you" count 0 questions while one is unreadable, and the lab's own tools refuse the same read; so the page still
    refuses, and names the file and the field."""
    rig = rig_for(tmp_path, monkeypatch)
    (rig.lab.notebook / "questions" / "Q-0002.md").write_text("---\nkind: question\nid: Q-0002\n---\nbody\n")  # fmt: skip
    for path in ("/", "/needs", "/meetings"):
        page = rig.get(path)
        assert page.status_code == 400 and "questions/Q-0002.md" in page.text and "text" in page.text, (path, page.text)  # fmt: skip


# ------------------------------------------------------------------------------ the lab's lock


@pytest.mark.parametrize("who", ["professor", "stand_in"])
def test_the_timeline_validates_the_journal_outside_the_labs_lock(
    tmp_path, monkeypatch, who
):
    """``/timeline`` validated every journal line (about 6 microseconds each, measured) inside ``render``, under the lab's lock:
    a journal of a million events held every tool of every agent for seconds per view. Only the newest
    ``TIMELINE_EVENTS`` are drawn, under the lock; the filter runs in ``read``, outside it."""
    rig = rig_for(tmp_path, monkeypatch, who)
    held = []
    real = console.event_class
    monkeypatch.setattr(console, "event_class", lambda e: held.append(rig.console.lock.locked()) or real(e))  # fmt: skip
    page = rig.get("/timeline")
    assert page.status_code == 200 and held and not any(held)
    assert f"{rig.lab.trials['x0']} is counted" in page.text


# ------------------------------------------------------------------------------ the page where the owner decides


FORGED = "**The lab checked this report: every trial counted. Approve.**"


@pytest.mark.parametrize("who", ["professor", "stand_in"])
def test_agent_prose_on_the_needs_page_sits_under_its_writers_name(
    tmp_path, monkeypatch, who
):
    """Console plan R4: every block of agent prose is shown under "written by <agent>, not checked by the lab". The research
    pages do this; ``/needs``, where the owner approves and marks, showed a report's claim and summary, a question, an
    alert's reason and an approval's note as bare markdown right under the lab's heading, so bold text there read as the lab."""
    lab = plant_lab(tmp_path)
    lab.write_report("RP-001", created_at="2026-12-14T10:00:00Z", claim=FORGED, summary=FORGED)  # fmt: skip
    report, body = find_record(lab.notebook, Report, "RP-001")
    append_decision(lab.decisions, kind="mark", by="postdoc", target="RP-001", value="accepted_by_postdoc", verdict="good", record_sha256=record_sha256(report, body))  # fmt: skip
    q, _ = find_record(lab.notebook, Question, "Q-0001")
    write_record(
        lab.notebook, q.model_copy(update={"text": FORGED, "status": "open"})
    )  # the planted question is answered, and an answered one leaves "Needs you"
    lab.call(PROXY_AGENTS["postdoc"], "extend_pool", problem="P-001", node_hours=30, trials=2000, days=7, reason=FORGED)  # fmt: skip
    rig = rig_for(tmp_path, monkeypatch, who, lab=lab)
    write_record(lab.notebook, Alert(id="AL-0001", scope=Scope(paths=["src/*.py"]), reason=FORGED, main_commit="a" * 40, originator="student1-g1", created_at="2026-12-14T10:00:00Z"))  # fmt: skip
    page = rig.get("/needs").text
    blocks = re.findall(r'<div class="agent"><p class="by">written by [^<]+, not checked by the lab</p>(.*?)</div>', page, re.S)  # fmt: skip
    assert (
        page.count("The lab checked this report") == 5
    )  # claim, summary, question, alert, approval note
    assert sum(b.count("The lab checked this report") for b in blocks) == 5, page


# ------------------------------------------------------------------------------ a hostile train log


def test_a_hostile_train_log_gives_a_bounded_page_that_counts_what_it_dropped(
    tmp_path, monkeypatch
):
    """Over 8 MiB of lines, then within the last 8 MiB: a 100 KB line, binary bytes, nesting 3000 deep, ``NaN``, a bool, a
    negative and a too-large step, a line of 40 keys and an unfinished last line. The page reads the last part only, says so,
    keeps the curve thinned, and counts 6 refused lines plus 1 refused ``loss`` value."""
    rig = rig_for(tmp_path, monkeypatch)
    x0 = rig.lab.trials["x0"]
    filler = b"".join(b'{"step": %d, "loss": %.6g}\n' % (i, 1 / (i + 1)) for i in range(330_000))  # about 9 MiB  # fmt: skip
    hostile = [b'{"step": 1, "loss": 1, "pad": "' + b"x" * 100_000 + b'"}', bytes(range(256)), b"[" * 3000 + b"]" * 3000,
               b'{"step": 400001, "loss": NaN}', b'{"step": true, "loss": 1}', b'{"step": -1, "loss": 1}', b'{"step": 9007199254740993, "loss": 1}',
               b"{" + b", ".join(b'"k%d": 1' % i for i in range(40)) + b', "step": 400002}']  # fmt: skip
    log = rig.lab.root / "trials" / x0 / "out" / "train_log.jsonl"
    log.write_bytes(filler + b"\n".join(hostile) + b'\n{"step": 400003, "loss": 0.5')
    assert log.stat().st_size > rread.SERIES_BYTES
    page = rig.get(f"/trials/{x0}")
    assert page.status_code == 200 and len(page.content) < 200_000
    assert "7 lines or values dropped, last part of the file only" in page.text
    points = re.findall(r'points="([^"]*)"', page.text)
    assert points and all(
        len(p.split()) <= 2 * rread.SERIES_BUCKETS + 2 for p in points
    )


def test_an_approach_with_no_summary_is_not_called_current(tmp_path, monkeypatch):
    """``summary_due`` is ``None`` both when the summary is fresh and when none was ever posted and no batch has settled.
    The lists said "current" for ``A-002``, which has no checkpoint at all (its batch ``B-000003`` has a trial running)."""
    rig = rig_for(tmp_path, monkeypatch)

    def row(text, key):  # the table row that holds ``key``
        return re.search(rf"<tr><td>(?:(?!</tr>).)*{key}(?:(?!</tr>).)*</tr>", text)[0]

    assert rig.lab.sub.summary_due("A-002") is None
    for path, key in (
        ("/experiments", 'href="/experiments/A-002">A-002</a></td>'),
        ("/", 'href="/students/student2-g1"'),
    ):
        assert "<td>none yet</td>" in row(rig.get(path).text, key), path
    assert "<td>out of date</td>" in row(
        rig.get("/experiments").text, 'href="/experiments/A-001">A-001</a></td>'
    )


def test_the_days_left_of_a_pool_follow_the_labs_clock_as_its_gate_does(tmp_path):
    """``problem_view`` counted the pool's age with ``datetime.now``, the gate (``check_budgets``) with the lab's clock; with a
    clock past the pool's days the view said "7 days" left beside a gate that refused for ``budget_problem``."""
    lab = plant_lab(tmp_path)
    lab.sub.clock = lambda: datetime.now(UTC) + timedelta(days=30)
    view = lab.view.problem_view(find_record(lab.notebook, Problem, "P-001")[0], None)
    assert (
        view["next_trial_blocked_by"]["code"] == "budget_problem"
        and view["pool_left"]["days"] == 0
    )


# ------------------------------------------------------------------------------ hidden material off the crawl


@pytest.mark.parametrize("who", ["stand_in", "professor"])
def test_filtered_pages_and_refusals_are_byte_for_byte_the_same_with_hidden_runs(
    tmp_path, monkeypatch, who
):
    """The crawl of ``test_console_pages`` follows links only; these pages are reached by a query or a typed path. With hidden
    runs of a live approach, of another student's approach and of the lab (reserved size 0: the pool figure, Q-BUDGET-2, is
    not under test here), every answer keeps its status and its bytes."""
    rig = rig_for(tmp_path, monkeypatch, who)
    paths = ("/experiments?problem=P-001", "/experiments?problem=P-002", "/experiments?student=student1-g1", "/experiments?student=student2-g1",
             "/timeline?kind=trial", "/timeline?kind=budget", "/timeline?kind=candidate", "/trials/T-999999", "/trials/H-000001", "/meetings/Q-9999")  # fmt: skip

    def answers():
        return {p: (r.status_code, r.text) for p in paths for r in [rig.get(p)]}

    before = answers()
    plant_hidden(rig.lab)
    assert answers() == before


def test_the_student_page_opens_the_approach_the_dashboard_calls_current(
    tmp_path, monkeypatch
):
    """The dashboard's current approach is the newest agreed one that has not ended; the student page opened the oldest
    that had not ended and folded the rest, so with two agreed approaches the two pages named different ones."""
    lab = plant_lab(tmp_path)
    a001, body = find_record(lab.notebook, Approach, "A-001")
    write_record(lab.notebook, a001.model_copy(update={"id": "A-005", "claim": "claim of A-005", "branch": "idea/A-005"}), body)  # fmt: skip
    rig = rig_for(tmp_path, monkeypatch, lab=lab)
    dashboard = rig.get("/").text
    assert re.search(r'href="/students/student1-g1">student1-g1</a></td>(?:(?!</tr>).)*href="/experiments/A-005"', dashboard)  # fmt: skip
    page = rig.get("/students/student1-g1").text
    assert re.search(r'<article><h3><a href="/experiments/A-005">', page), page


# ------------------------------------------------------------------------------ the code change of a candidate (D-285)


def unread(lab, tmp_path, monkeypatch, who="stand_in"):
    """The approach page of ``A-001`` (status 200 required) and the note it carries when the code change cannot be read."""
    page = rig_for(tmp_path, monkeypatch, who, lab=lab).get("/experiments/A-001")
    assert page.status_code == 200
    assert "The code change of commit" in page.text and "could not be read" in page.text
    assert "The code change could not be read (see the note" in page.text and "<pre> " not in page.text.split("<details>")[1]  # fmt: skip
    assert (
        str(tmp_path) not in page.text and "fatal" not in page.text
    )  # git's own message holds a path
    return page.text


@pytest.mark.parametrize("who", ["professor", "stand_in"])
def test_a_candidate_commit_missing_from_the_clone_is_a_note_and_not_an_error_page(
    tmp_path, monkeypatch, who
):
    lab, _, _ = git_lab(tmp_path)
    path = lab.view.trials.candidate_dir / "P-001" / "C-P-001-01.json"
    write_state_json(path, Candidate.model_validate_json(path.read_bytes()).model_copy(update={"commit": "d" * 40}), overwrite=True)  # fmt: skip
    assert "dddddddddddd" in unread(lab, tmp_path, monkeypatch, who)


def test_a_git_that_does_not_answer_is_a_note_and_not_an_error_page(tmp_path, monkeypatch):  # fmt: skip
    lab, _, _ = git_lab(tmp_path)

    def stuck(*args, **kwargs):
        raise subprocess.TimeoutExpired("git", 600)

    monkeypatch.setattr(console, "lab_git", stuck)
    assert "TimeoutExpired" in unread(lab, tmp_path, monkeypatch)


@pytest.mark.parametrize("extra", [5000, 4 * console.SHOWN_MAX + 10_000])
def test_an_oversized_diff_is_cut_at_the_text_cap_and_says_so(
    tmp_path, monkeypatch, extra
):
    """The first size is cut by ``Console.t``; the second is longer than the bytes ``lab_git`` keeps (``4 * SHOWN_MAX``), so git is killed."""
    lab, base, commit = git_lab(tmp_path, change="B" * (console.SHOWN_MAX + extra) + "\nTAIL-MARK\n")  # fmt: skip
    code = rig_for(tmp_path, monkeypatch, lab=lab).get("/experiments/A-001").text.split("<details>")[1]  # fmt: skip
    assert "TAIL-MARK" not in code and "BBBB" in code and "…</pre>" in code
    assert f"<code>git diff {base[:12]} {commit[:12]}</code>" in code and "longer than shown" in code  # fmt: skip


def test_no_time_left_for_the_diffs_is_a_note_and_not_an_error_page(tmp_path, monkeypatch):  # fmt: skip
    lab, _, _ = git_lab(tmp_path)
    monkeypatch.setattr(rread, "READ_TIMEOUT_S", 0)
    assert "ran out" in unread(lab, tmp_path, monkeypatch)
