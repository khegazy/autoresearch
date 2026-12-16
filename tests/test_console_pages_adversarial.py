"""Adversarial tests of the console's research pages (fresh-context review of ``autoresearch/console.py`` at 60360e5).

Each test exposed a defect that is fixed, or pins a guarantee the review found unguarded. They reuse the planted lab
of ``helpers.plant_lab`` and the logged-in rigs of ``test_console_pages``.
"""

from __future__ import annotations

import unicodedata

import pytest
from autoresearch.records import Approach, find_record, write_record

from helpers import make_agent
from test_console_pages import crawl, rig_for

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
