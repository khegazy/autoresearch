"""Records (interface spec Section 3 and Section 9): models, ownership, writes, commits, hashes.

Every git command runs in a throw-away notebook under ``tmp_path``. A crash is a function
that raises inside the step under test, so the files on disk are exactly what a crash leaves.
"""

import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path

import pytest
import yaml
from autoresearch import records
from autoresearch.durable import JsonlLog
from autoresearch.records import (
    Alert,
    Approach,
    ApprovalRequest,
    Decision,
    Memo,
    Question,
    RunRecord,
    Subject,
    append_decision,
    batch_change,
    canonical_sha256,
    current_mark,
    next_id,
    read_decisions,
    read_record,
    read_state_json,
    record_path,
    record_sha256,
    recover_notebook,
    tool_input,
    unread_memos,
    write_record,
    write_state_json,
)
from autoresearch.show import show
from pydantic import ValidationError

BASE = {"originator": "postdoc", "created_at": "2026-12-14T10:00:00Z"}
SHA = "a" * 64
COMMIT = "b" * 40
EFFECT = {"metric": "rel_l2", "direction": "down", "size": "10%"}
APPROACH = {
    "id": "A-001", "problem": "P-001", "claim": "c", "first_decisive_test": "t", "kill_criterion": "k",
    "budget_request": {"node_hours_milli": 500, "trials": 4}, "method_family": "pinn",
    "component_changed": "loss", "data_used": "none", "builds_on": [], "template": "poisson_pinn",
    "trial_steps": 100, "student": "student1-g1", "branch": "idea/1",
}  # fmt: skip
# One valid record of every kind: kind -> (id, fields, path fields).
SAMPLES = {
    "idea_card": ("I-0001", {"title": "t", "claim": "c", "why": "w", "expected_effect": EFFECT, "kill_criterion": "k", "cheapest_test": "ct"}, {}),
    "idea_note": ("N-0001", {"idea": "i", "belongs_to": "outside"}, {}),
    "intent": ("IN-0001", {"problem": "P-001", "text": "one line", "method_family": "m", "component_changed": "c", "data_used": "d", "author": "student1-g1"}, {}),
    "problem": ("P-001", {"question": "q", "success_test": "s", "baseline": "b", "site": "perlmutter"}, {}),
    "approach": ("A-001", {k: v for k, v in APPROACH.items() if k != "id"}, {}),
    "checkpoint": ("CP-0001", {"approach": "A-001", "tried": ["x"], "next_step": "n", "why": "w"}, {"problem": "P-001"}),
    "finding": ("F-0001", {"problems": ["P-001"], "claim": "c", "category": "other", "evidence_trial_ids": ["T-000001"]}, {}),
    "report": ("RP-001", {"problem": "P-001", "approach": "A-001", "stage": "screen", "proposed_verdict": "good", "claim": "c", "summary": "s"}, {}),
    "audit": ("AU-001", {"method_vs_code": "m", "config_check": "c", "verdict": "pass", "target": "RP-001", "skeptic": "skeptic-RP-001"}, {}),
    "review": ("RV-001", {"verdict": "pass", "commit_range": "a..b", "purpose": "p", "requested_by": "postdoc", "reviewer": "reviewer-RV-001"}, {}),
    "investigation": ("IV-001", {"answers": {}, "verdict": "reject", "proposal": "p", "fault": "R-0001"}, {}),
    "memo": ("MEMO-0001", {"period": {"start": "2026-12-13T00:00:00Z", "end": "2026-12-14T00:00:00Z"}}, {}),
    "meeting": ("M-0001", {"type": "general", "convener": "postdoc"}, {"slug": "first-meeting"}),
    "request": ("R-0001", {"reason": "blocked", "problem": "P-001", "student": "student1-g1", "judged": False, "round_cap": 2}, {}),
    "digest": ("D-2026-12-14", {"period": {"start": "2026-12-13T00:00:00Z", "end": "2026-12-14T00:00:00Z"}, "facts": {}}, {}),
    "handoff": ("HO-P-001", {"student": "student1-g1", "approach": "A-001", "problem": "P-001"}, {}),
    "alert": ("AL-0001", {"scope": {"paths": ["src/*.py"]}, "reason": "r", "main_commit": COMMIT}, {}),
    "question": ("Q-0001", {"text": "why?"}, {}),
    "direction": ("DIR-01", {"title": "t", "goal": "g"}, {}),
    "move": ("MV-0001", {"student": "student1-g1", "to_problem": "P-002", "reason": "r"}, {}),
}  # fmt: skip


def make(which: str, **override):
    id_, fields, _ = SAMPLES[which]
    return records.KINDS[which](**{"id": id_, **BASE, **fields, **override})


@pytest.fixture
def nb(tmp_path):
    root = tmp_path / "notebook"
    recover_notebook(root)
    return root


def git(root: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        check=True,
        env={
            "PATH": os.environ["PATH"],
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
        },
    )
    return done.stdout.strip()


# ---- models and field ownership ----------------------------------------------------------


def test_samples_cover_every_kind():
    assert set(SAMPLES) == set(records.KINDS) and len(records.KINDS) == 20


@pytest.mark.parametrize("kind", sorted(SAMPLES))
def test_every_kind_refuses_unknown_fields_and_every_field_has_an_owner(kind):
    cls = records.KINDS[kind]
    with pytest.raises(ValidationError, match="Extra inputs"):
        make(kind, surprise=1)
    for name, info in cls.model_fields.items():
        owner = info.json_schema_extra["owner"]
        assert set(owner) <= set("APLH") and owner
        if name in ("id", "kind", "originator", "created_at"):
            assert owner == "L"


@pytest.mark.parametrize("kind", sorted(SAMPLES))
def test_a_creating_tool_takes_exactly_the_author_fields_and_refuses_the_rest(kind):
    cls = records.KINDS[kind]
    tool = tool_input(cls, "A")
    author = {
        n for n, f in cls.model_fields.items() if "A" in f.json_schema_extra["owner"]
    }
    assert set(tool.model_fields) == author
    others = [n for n in cls.model_fields if n not in author]
    for name in others:  # a student cannot set a field it does not own
        _, fields, _ = SAMPLES[kind]
        given = {k: v for k, v in fields.items() if k in author}
        with pytest.raises(ValidationError):
            tool.model_validate({**given, name: "x"})


def test_a_student_cannot_set_status_student_or_the_lab_api_id_of_an_approach():
    tool = tool_input(Approach, "A")
    ok = {k: v for k, v in APPROACH.items() if k not in ("id", "student", "branch")}
    assert tool.model_validate(ok)
    for forbidden in (
        {"status": "agreed"},
        {"student": "student2-g1"},
        {"lab_api_idea_id": "x"},
        {"branch": "b"},
        {"amendments": []},
        {"objections": []},
        {"id": "A-009"},
        {"originator": "professor"},
    ):
        with pytest.raises(ValidationError, match="Extra inputs"):
            tool.model_validate({**ok, **forbidden})


def test_a_postdoc_tool_takes_only_the_named_p_fields():
    agree = tool_input(Approach, "P", ("status",))
    assert set(agree.model_fields) == {"status"}
    assert agree.model_validate({"status": "agreed"})
    with pytest.raises(ValidationError):
        agree.model_validate({"status": "agreed", "student": "student1-g1"})
    with pytest.raises(ValidationError):
        agree.model_validate({"status": "nonsense"})
    with pytest.raises(ValueError, match="not P fields"):
        tool_input(Approach, "P", ("student",))  # an L field
    with pytest.raises(ValueError, match="not P fields"):
        tool_input(Approach, "P", ("claim",))  # an A field


@pytest.mark.parametrize(
    ("kind", "bad"),
    [
        ("approach", {"id": "A-1"}), ("approach", {"id": "I-001"}), ("approach", {"problem": "P-1"}),
        ("approach", {"student": "student9-g1"}), ("approach", {"student": "../etc"}),
        ("approach", {"kind": "report"}), ("approach", {"originator": "someone"}),
        ("approach", {"created_at": "2026-12-14"}), ("approach", {"status": "done"}),
        ("approach", {"budget_request": {"node_hours_milli": 1.5, "trials": 1}}),
        ("idea_note", {"belongs_to": "elsewhere"}), ("idea_note", {"comments": [{"by": "postdoc", "at": "2026-12-14T10:00:00Z", "text": "x" * 301}]}),
        ("intent", {"text": "two\nlines"}), ("report", {"summary": "1\n2\n3\n4\n5\n6"}),
        ("digest", {"id": "D-1"}), ("alert", {"main_commit": "abc"}), ("finding", {"evidence_trial_ids": ["H-000001"]}),
    ],
)  # fmt: skip
def test_invalid_values_are_refused(kind, bad):
    with pytest.raises(ValidationError):
        make(kind, **bad)


def test_an_audit_without_compute_compared_validates_and_the_field_round_trips():
    """D-210: the field is late, so an audit written before it validates with ``[]`` and keeps its hash; an entry needs trials on both sides."""
    entry = {"result": ["T-000002"], "compared_with": ["T-000001"], "equal": False}
    assert make("audit").compute_compared == []
    audit = make("audit", compute_compared=[entry])
    assert records.Audit.model_validate_json(audit.model_dump_json()).compute_compared[0].equal is False  # fmt: skip
    assert record_sha256(make("audit"), "") == record_sha256(make("audit", compute_compared=[]), "")  # fmt: skip
    with pytest.raises(ValidationError):
        make("audit", compute_compared=[{**entry, "compared_with": []}])
    with pytest.raises(ValidationError):  # at most 64 trials a side
        make("audit", compute_compared=[{**entry, "result": ["T-000002"] * 65}])


def test_assignment_is_validated_too():
    approach = make("approach")
    with pytest.raises(ValidationError):
        approach.status = "bogus"
    with pytest.raises(ValidationError):
        approach.surprise = 1


# ---- writing, reading, paths -------------------------------------------------------------


@pytest.mark.parametrize("kind", sorted(SAMPLES))
def test_every_kind_round_trips_through_its_file_and_is_committed(nb, kind):
    record = make(kind)
    body = "## Section\n\n" + show("agent text", "notebook")
    path = write_record(nb, record, body, **SAMPLES[kind][2])
    assert path.is_file() and path.suffix == ".md"
    back, back_body = read_record(nb, str(path.relative_to(nb)))
    assert back == record and type(back) is type(record) and back_body == body
    assert git(nb, "log", "-1", "--format=%s", "--", str(path)) == f"{kind} {record.id}"
    assert git(nb, "status", "--porcelain", "--", str(path)) == ""


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("idea_card", "ideas/I-0001.md"), ("idea_note", "idea_log/N-0001.md"), ("intent", "board/intents/IN-0001.md"),
        ("problem", "problems/P-001/problem.md"), ("approach", "problems/P-001/approaches/A-001.md"),
        ("checkpoint", "problems/P-001/checkpoints/CP-0001.md"), ("finding", "findings/F-0001.md"),
        ("report", "problems/P-001/reports/RP-001.md"), ("audit", "audits/AU-001.md"), ("review", "reviews/RV-001.md"),
        ("investigation", "investigations/IV-001.md"), ("memo", "memos/MEMO-0001.md"),
        ("meeting", "meetings/2026-12-14_M-0001_first-meeting.md"), ("request", "requests/R-0001.md"),
        ("question", "questions/Q-0001.md"), ("digest", "digests/D-2026-12-14.md"),
        ("handoff", "problems/P-001/handoff.md"), ("alert", "alerts/AL-0001.md"), ("direction", "directions/DIR-01.md"),
        ("move", "moves/MV-0001.md"),
    ],
)  # fmt: skip
def test_notebook_paths_are_those_of_section_3_2(kind, expected):
    assert record_path(make(kind), **SAMPLES[kind][2]) == expected


def test_a_meeting_without_a_slug_is_named_by_its_id_alone():
    assert record_path(make("meeting")) == "meetings/2026-12-14_M-0001.md"


@pytest.mark.parametrize(
    "fields",
    [
        {"slug": "../x"},
        {"slug": "A_b"},
        {"slug": "a" * 61},
        {"slug": "a/b"},
        {"problem": "P-001/../.."},
        {"problem": "../P-001"},
    ],
)
def test_unsafe_path_fields_are_refused(fields):
    with pytest.raises(ValueError):
        record_path(make("meeting"), **fields)
    with pytest.raises(ValueError):
        record_path(make("checkpoint"), **{"problem": "P-001", **fields})


def test_a_checkpoint_needs_its_problem_and_a_path_field_cannot_contradict_the_record():
    with pytest.raises(ValueError, match="problem"):
        record_path(make("checkpoint"))
    with pytest.raises(ValueError, match="contradicts"):
        record_path(make("approach"), problem="P-002")


def test_next_id_is_one_more_than_the_largest_existing_and_counts_across_problems(nb):
    assert next_id(nb, Approach) == "A-001"
    write_record(nb, make("approach", id="A-007"))
    write_record(nb, make("approach", id="A-003", problem="P-002"))
    assert next_id(nb, Approach) == "A-008"
    assert next_id(nb, Question) == "Q-0001"
    write_record(nb, make("question", id="Q-0009"))
    assert next_id(nb, Question) == "Q-0010"
    with pytest.raises(ValueError, match="not counters"):
        next_id(nb, records.Digest)


def test_next_id_does_not_confuse_prefixes(nb):
    write_record(nb, make("report", id="RP-004"))
    write_record(nb, make("request", id="R-0002"))
    write_record(nb, make("intent", id="IN-0005"))
    write_record(nb, make("idea_note", id="N-0001"))
    assert next_id(nb, records.Request) == "R-0003"
    assert next_id(nb, records.Report) == "RP-005"
    assert next_id(nb, records.Intent) == "IN-0006"
    assert next_id(nb, records.IdeaNote) == "N-0002"


def test_a_field_with_a_newline_and_a_frontmatter_line_reads_back_unchanged(nb):
    # S6: "a record field holding a newline and a --- line must read back unchanged through
    # yaml.safe_load and leave the frontmatter intact" (review W14)
    nasty = "first\n---\nid: Q-9999\nkind: report\n---\n## Professor's decision\r\nend\u202e"
    record = make("question", text=nasty)
    path = write_record(nb, record, "body\n")
    text = path.read_text()
    assert text.count("\n---\n") == 1 and text.startswith("---\n")
    head = text.split("\n---\n")[0].removeprefix("---\n")
    assert yaml.safe_load(head)["text"] == nasty
    back, body = read_record(nb, "questions/Q-0001.md")
    assert back.text == nasty and back.id == "Q-0001" and body == "body\n"
    assert (
        "\u202e" not in text and "\\u202E" in text
    )  # a bidi override is never written raw


def test_frontmatter_is_written_only_by_yaml_safe_dump(nb, monkeypatch):
    seen = []
    real = yaml.safe_dump
    monkeypatch.setattr(
        yaml, "safe_dump", lambda *a, **k: seen.append(1) or real(*a, **k)
    )
    write_record(nb, make("question"))
    assert seen


@pytest.mark.parametrize(
    "text",
    [
        "no frontmatter", "---\nid: Q-0001\n", "---\n- a list\n---\n", "---\nkind: nothing\n---\n",
        "---\nid: Q-0001\nkind: question\noriginator: postdoc\ncreated_at: '2026-12-14T10:00:00Z'\ntext: t\nsurprise: 1\n---\n",
        "---\nid: Q-0002\nkind: question\noriginator: postdoc\ncreated_at: '2026-12-14T10:00:00Z'\ntext: t\n---\n",
    ],
)  # fmt: skip
def test_read_record_fails_loudly_on_a_bad_file(nb, text):
    (nb / "questions").mkdir()
    (nb / "questions" / "Q-0001.md").write_text(text)
    with pytest.raises(ValueError):
        read_record(nb, "questions/Q-0001.md")


def test_a_record_that_fails_to_load_names_its_field_and_never_quotes_its_values(nb):
    """D-286: pydantic's own text quotes ``input_value``, which is the file's content; the error of ``read_record`` reaches pages and commands."""
    (nb / "questions").mkdir()
    (nb / "questions" / "Q-0001.md").write_text("---\nid: Q-0001\nkind: question\noriginator: postdoc\ncreated_at: '2026-12-14T10:00:00Z'\ntext: t\nsurprise: MARKER-SECRET\n---\n")  # fmt: skip
    with pytest.raises(ValueError, match="surprise") as caught:
        read_record(nb, "questions/Q-0001.md")
    assert "MARKER-SECRET" not in str(caught.value) and "input_value" not in str(
        caught.value
    )


def test_a_record_that_is_not_utf8_names_its_file_and_quotes_no_byte(nb):
    """D-286: ``UnicodeDecodeError`` is a ``ValueError`` whose text holds a byte and a position; pages and commands show the error of ``read_record`` as the lab's own."""
    (nb / "questions").mkdir()
    (nb / "questions" / "Q-0001.md").write_bytes(b"---\nid: Q-0001\n---\n\xff\xfe")
    with pytest.raises(
        ValueError, match=r"questions/Q-0001\.md: it is not valid UTF-8"
    ) as caught:
        read_record(nb, "questions/Q-0001.md")
    assert "0xff" not in str(caught.value) and "position" not in str(caught.value)


def test_write_record_rejects_a_record_made_invalid_after_construction(nb):
    record = make("question")
    with pytest.raises(ValidationError):
        record.status = "deleted"
    assert not list(nb.glob("questions/*"))


def test_a_rewrite_without_a_change_is_not_an_empty_commit(nb):
    record = make("question")
    write_record(nb, record)
    before = git(nb, "rev-list", "--count", "HEAD")
    write_record(nb, record)
    assert git(nb, "rev-list", "--count", "HEAD") == before


def test_the_write_is_durable_in_the_specified_order(nb, monkeypatch):
    calls = []
    real = os.fsync
    monkeypatch.setattr(
        os, "fsync", lambda fd: calls.append(os.fstat(fd).st_mode) or real(fd)
    )
    write_record(nb, make("question"))
    assert len(calls) >= 2  # the file, then the folder (write_durable)
    assert not list(nb.glob("**/*.tmp.*"))


# ---- commits, crashes, stale locks -------------------------------------------------------


def test_commits_use_no_hooks_and_commit_only_their_file(nb):
    hook = nb / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\ntouch " + str(nb / "HOOK_RAN") + "\nexit 1\n")
    hook.chmod(0o755)
    (nb / "stray.md").write_text("written, not committed\n")
    write_record(nb, make("question"))
    assert not (nb / "HOOK_RAN").exists()
    assert git(nb, "show", "--name-only", "--format=", "HEAD") == "questions/Q-0001.md"
    assert git(nb, "status", "--porcelain") == "?? stray.md"


def test_a_crash_between_the_write_and_the_commit_loses_nothing(nb, monkeypatch):
    def crash(*args, **kwargs):
        raise KeyboardInterrupt("power cut")

    monkeypatch.setattr(records, "notebook_commit", crash)
    with pytest.raises(KeyboardInterrupt):
        write_record(nb, make("question", text="acknowledged"))
    monkeypatch.undo()
    assert (
        nb / "questions" / "Q-0001.md"
    ).is_file()  # on disk, so it may have been acknowledged
    assert "Q-0001" not in git(nb, "log", "--format=%s")
    assert recover_notebook(nb) == ["questions/Q-0001.md"]
    assert git(nb, "log", "-1", "--format=%s") == "cold-start recovery"
    back, _ = read_record(nb, "questions/Q-0001.md")
    assert back.text == "acknowledged"
    assert recover_notebook(nb) == []  # nothing left to recover


def test_a_crash_inside_git_add_leaves_a_stale_lock_that_recovery_removes(nb):
    (nb / ".git" / "index.lock").write_text("")
    with pytest.raises(RuntimeError, match=r"index\.lock"):
        write_record(nb, make("question"))
    assert (nb / "questions" / "Q-0001.md").is_file()
    assert recover_notebook(nb) == ["questions/Q-0001.md"]
    assert not (nb / ".git" / "index.lock").exists()


def _wait_until_named_git(child: subprocess.Popen) -> None:
    """Wait until the child's ``/proc/<pid>/cmdline`` starts with ``git`` (after ``fork`` it still shows the parent's)."""
    deadline = time.monotonic() + 30
    while not Path(f"/proc/{child.pid}/cmdline").read_bytes().startswith(b"git\0"):
        assert time.monotonic() < deadline, "the child never became 'git'"
        time.sleep(0.01)


def test_recovery_refuses_to_remove_a_lock_a_running_git_holds(nb):
    (nb / ".git" / "index.lock").write_text("")
    holder = subprocess.Popen(
        ["git", "30"], executable="/usr/bin/sleep", cwd=nb
    )  # argv[0] is "git"
    try:
        _wait_until_named_git(holder)
        with pytest.raises(RuntimeError, match="running git"):
            recover_notebook(nb)
        assert (nb / ".git" / "index.lock").exists()
    finally:
        holder.kill()
        holder.wait()
    recover_notebook(nb)
    assert not (nb / ".git" / "index.lock").exists()


def test_a_git_process_in_another_folder_does_not_keep_a_stale_lock(nb, tmp_path):
    (nb / ".git" / "index.lock").write_text("")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    holder = subprocess.Popen(["git", "30"], executable="/usr/bin/sleep", cwd=elsewhere)
    try:
        _wait_until_named_git(holder)
        recover_notebook(nb)
    finally:
        holder.kill()
        holder.wait()
    assert not (nb / ".git" / "index.lock").exists()


def test_recovery_removes_temporary_files_a_crash_left_and_never_commits_them(nb):
    (nb / "questions").mkdir()
    (nb / "questions" / "Q-0001.md.tmp.4242").write_text("half")
    (nb / "x.tmp.1").write_text("half")
    recover_notebook(nb)
    assert not list(nb.glob("**/*.tmp.*"))
    assert "tmp" not in git(nb, "ls-files")


def test_recovery_makes_the_repository_and_cuts_a_torn_decision_log(tmp_path):
    root = tmp_path / "fresh"
    log = JsonlLog(root / "decisions.jsonl")
    log.append(
        {
            "at": "2026-12-14T10:00:00Z",
            "kind": "digest_read",
            "by": "professor",
            "target": "D-2026-12-13",
        }
    )
    log.close()
    with (root / "decisions.jsonl").open("ab") as f:
        f.write(b'{"seq":2,"at":"2026-12-14T1')  # torn: no newline
    recover_notebook(root)
    assert (root / ".git").is_dir()
    assert (root / "decisions.jsonl").read_bytes().endswith(b"}\n")
    assert len(read_decisions(root / "decisions.jsonl")) == 1
    assert "decisions.jsonl" in git(root, "show", "--name-only", "--format=", "HEAD")


def test_concurrent_writers_all_land_in_distinct_commits(nb):
    errors = []

    def worker(n):
        try:
            for i in range(4):
                write_record(nb, make("question", id=f"Q-{n * 10 + i + 1:04d}"))
        except Exception as error:
            errors.append(error)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors
    assert git(nb, "log", "--format=%s", "--grep=^question").count("\n") == 23
    assert git(nb, "status", "--porcelain") == ""
    for path in nb.glob("questions/*.md"):
        read_record(nb, str(path.relative_to(nb)))


def test_concurrent_decision_appends_have_unique_rising_seqs(nb):
    log = JsonlLog(nb / "decisions.jsonl")
    seqs = []

    def worker():
        for _ in range(10):
            seqs.append(
                append_decision(
                    log, kind="digest_read", by="professor", target="D-2026-12-14"
                )
            )

    threads = [threading.Thread(target=worker) for _ in range(5)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(seqs) == list(range(1, 51))
    assert [d.seq for d in read_decisions(nb / "decisions.jsonl")] == list(range(1, 51))
    assert git(nb, "status", "--porcelain") == ""


# ---- decision log ------------------------------------------------------------------------

OK = {"at": "2026-12-14T10:00:00Z", "target": "RP-001"}
VALID_DECISIONS = [
    {"kind": "approval", "by": "professor", "value": "approve", "target": "AR-0001", "request_sha256": SHA},
    {"kind": "approval", "by": "stand_in", "value": "reject", "reason": "no", "target": "AR-0001", "request_sha256": SHA},
    {"kind": "approval", "by": "professor", "value": "send_back", "reason": "change x", "target": "AR-0001", "request_sha256": SHA},
    {"kind": "approval", "by": "lab_manager", "value": "stale", "target": "AR-0001", "request_sha256": SHA},
    {"kind": "mark", "by": "postdoc", "value": "accepted_by_postdoc", "verdict": "good", "record_sha256": SHA},
    {"kind": "mark", "by": "postdoc", "value": "returned_by_postdoc", "reason": "r", "record_sha256": SHA},
    {"kind": "mark", "by": "professor", "value": "approved_by_professor", "record_sha256": SHA},
    {"kind": "mark", "by": "professor", "value": "rejected_by_professor", "reason": "r", "record_sha256": SHA},
    {"kind": "mark", "by": "professor", "value": "sent_back_by_professor", "reason": "changes", "record_sha256": SHA},
    {"kind": "alert_cleared", "by": "postdoc", "reason": "fixed", "target": "AL-0001"},
    {"kind": "acceptance", "by": "lab_manager", "value": {"verdict": "accepted", "rounded_full_score": 0.25}, "target": "C-P-001-01"},
    {"kind": "digest_read", "by": "professor", "target": "D-2026-12-14"},
    {"kind": "originator_disowned", "by": "professor", "target": "I-0001"},
    {"kind": "takeover", "by": "owner", "target": "lab"},
    {"kind": "config_reload", "by": "owner", "target": "lab"},
    {"kind": "budget_allocation", "by": "postdoc", "value": {"problem": "P-001", "node_hours_milli": 5000, "trials": 50}, "target": "student1-g1"},
    {"kind": "pool_extension", "by": "professor", "value": {"node_hours_milli": 0, "trials": 5, "days": 3}, "target": "P-001"},
    {"kind": "priority", "by": "professor", "value": {"order": ["N-0002", "I-0001", "N-0001"]}, "target": "ideas"},
    {"kind": "priority", "by": "stand_in", "value": {"order": []}, "target": "ideas"},
]  # fmt: skip
INVALID_DECISIONS = [
    {"kind": "approval", "by": "professor", "value": "maybe", "target": "AR-0001", "request_sha256": SHA},
    {"kind": "approval", "by": "professor", "value": "approve", "target": "AR-0001"},  # no hash
    {"kind": "approval", "by": "professor", "value": "reject", "target": "AR-0001", "request_sha256": SHA},  # no reason
    {"kind": "approval", "by": "professor", "value": "send_back", "target": "AR-0001", "request_sha256": SHA},
    {"kind": "approval", "by": "postdoc", "value": "approve", "target": "AR-0001", "request_sha256": SHA},  # a postdoc cannot approve
    {"kind": "approval", "by": "professor", "value": "stale", "target": "AR-0001", "request_sha256": SHA},  # only the lab writes stale
    {"kind": "approval", "by": "lab_manager", "value": "approve", "target": "AR-0001", "request_sha256": SHA},
    {"kind": "mark", "by": "professor", "value": "accepted_by_postdoc", "verdict": "good", "record_sha256": SHA},
    {"kind": "mark", "by": "postdoc", "value": "approved_by_professor", "record_sha256": SHA},
    {"kind": "mark", "by": "postdoc", "value": "accepted_by_postdoc", "record_sha256": SHA},  # no verdict
    {"kind": "mark", "by": "postdoc", "value": "returned_by_postdoc", "record_sha256": SHA},  # no reason
    {"kind": "mark", "by": "professor", "value": "rejected_by_professor", "record_sha256": SHA},
    {"kind": "mark", "by": "professor", "value": "sent_back_by_professor", "record_sha256": SHA},
    {"kind": "mark", "by": "professor", "value": "approved_by_professor"},  # no record hash
    {"kind": "mark", "by": "professor", "value": "approved_by_professor", "verdict": "good", "record_sha256": SHA},
    {"kind": "mark", "by": "professor", "value": {"a": 1}, "record_sha256": SHA},
    {"kind": "mark", "by": "professor", "value": "invented", "record_sha256": SHA},
    {"kind": "alert_cleared", "by": "professor"},  # no reason
    {"kind": "digest_read", "by": "postdoc", "target": "D-2026-12-14"},
    {"kind": "digest_read", "by": "professor", "target": "D-2026-12-14", "request_sha256": SHA},  # hash on the wrong kind
    {"kind": "acceptance", "by": "lab_manager", "value": {"verdict": "accepted", "rounded_full_score": 0.25, "statistic": 3.1}, "target": "C"},
    {"kind": "acceptance", "by": "lab_manager", "value": {"verdict": "maybe", "rounded_full_score": 0.25}, "target": "C"},
    {"kind": "acceptance", "by": "lab_manager", "value": "accepted", "target": "C"},
    {"kind": "acceptance", "by": "postdoc", "value": {"verdict": "accepted", "rounded_full_score": 0.25}, "target": "C"},
    {"kind": "takeover", "by": "professor", "target": "lab"},
    {"kind": "unknown_kind", "by": "owner", "target": "lab"},
    {"kind": "digest_read", "by": "robot", "target": "D-2026-12-14"},
    {"kind": "digest_read", "by": "professor", "target": "../etc"},
    {"kind": "digest_read", "by": "professor", "target": "D-2026-12-14", "surprise": 1},
    {"kind": "mark", "by": "professor", "value": "approved_by_professor", "record_sha256": "xyz"},
    {"kind": "priority", "by": "postdoc", "value": {"order": ["N-0001"]}, "target": "ideas"},  # only the professor's side orders ideas
    {"kind": "priority", "by": "professor", "value": {"order": ["N-0001", "N-0001"]}, "target": "ideas"},  # an idea is listed once
    {"kind": "priority", "by": "professor", "value": {"order": ["P-001"]}, "target": "ideas"},  # not an idea id
    {"kind": "priority", "by": "professor", "value": ["N-0001"], "target": "ideas"},  # not {order}
    {"kind": "budget_allocation", "by": "postdoc", "value": "x", "target": "student1-g1"},  # a value that is not a model
    {"kind": "budget_allocation", "by": "postdoc", "target": "student1-g1"},  # no value
    {"kind": "budget_allocation", "by": "postdoc", "value": {"node_hours_milli": 5000, "trials": 50}, "target": "student1-g1"},  # no problem
    {"kind": "budget_allocation", "by": "postdoc", "value": {"problem": "P-001", "node_hours_milli": -1, "trials": 50}, "target": "student1-g1"},
    {"kind": "budget_allocation", "by": "postdoc", "value": {"problem": "P-001", "node_hours_milli": 1.5, "trials": 50}, "target": "student1-g1"},  # a float, Sec. 3.4
    {"kind": "budget_allocation", "by": "postdoc", "value": {"problem": "P-001", "node_hours_milli": 1, "trials": 5, "days": 1}, "target": "student1-g1"},  # a key the model lacks
    {"kind": "pool_extension", "by": "professor", "value": {"node_hours_milli": 1, "trials": 5}, "target": "P-001"},  # no days
    {"kind": "pool_extension", "by": "professor", "value": "more", "target": "P-001"},
]  # fmt: skip


@pytest.mark.parametrize("entry", VALID_DECISIONS)
def test_valid_decisions_are_accepted(entry):
    assert Decision(**{**OK, **entry})


@pytest.mark.parametrize("entry", INVALID_DECISIONS)
def test_invalid_decisions_are_refused(entry):
    with pytest.raises(ValidationError):
        Decision(**{**OK, **entry})


def test_a_priority_order_holds_a_thousand_ideas_and_no_more():
    ids = [f"N-{i:04d}" for i in range(1, 1002)]
    assert Decision(
        **{
            **OK,
            "kind": "priority",
            "by": "professor",
            "target": "ideas",
            "value": {"order": ids[:1000]},
        }
    )
    with pytest.raises(ValidationError):
        Decision(
            **{
                **OK,
                "kind": "priority",
                "by": "professor",
                "target": "ideas",
                "value": {"order": ids},
            }
        )


def test_append_decision_writes_one_line_and_one_commit_each(nb):
    log = JsonlLog(nb / "decisions.jsonl")
    for entry in VALID_DECISIONS[:3]:
        append_decision(log, **{**OK, **entry})
    lines = (nb / "decisions.jsonl").read_text().splitlines()
    assert [json.loads(line)["seq"] for line in lines] == [1, 2, 3]
    assert "seq" not in Decision(**{**OK, **VALID_DECISIONS[0]}).model_dump(
        exclude_none=True, exclude={"seq"}
    )
    assert (
        git(nb, "log", "--format=%s", "-3")
        == "decision 3 approval\ndecision 2 approval\ndecision 1 approval"
    )
    assert git(nb, "status", "--porcelain") == ""


def test_an_invalid_decision_leaves_the_log_untouched(nb):
    log = JsonlLog(nb / "decisions.jsonl")
    with pytest.raises(ValidationError):
        append_decision(log, **{**OK, **INVALID_DECISIONS[0]})
    assert (nb / "decisions.jsonl").read_bytes() == b""


def test_the_current_mark_is_the_latest_mark_of_the_target(nb):
    log = JsonlLog(nb / "decisions.jsonl")
    assert current_mark(read_decisions(log.path), "RP-001") is None
    append_decision(
        log,
        kind="mark",
        by="postdoc",
        value="accepted_by_postdoc",
        verdict="good",
        target="RP-001",
        record_sha256=SHA,
    )
    append_decision(
        log,
        kind="mark",
        by="professor",
        value="sent_back_by_professor",
        reason="x",
        target="RP-001",
        record_sha256=SHA,
    )
    append_decision(
        log,
        kind="mark",
        by="postdoc",
        value="accepted_by_postdoc",
        verdict="good",
        target="RP-002",
        record_sha256=SHA,
    )
    assert (
        current_mark(read_decisions(log.path), "RP-001").value
        == "sent_back_by_professor"
    )


def test_approach_ends_lists_every_ending_mark_and_every_stop(nb):
    """D-050, D-283: the rule reads the current mark of each report and the stop decisions; a superseded mark and a non-ending mark end nothing."""
    from types import SimpleNamespace

    log = JsonlLog(nb / "decisions.jsonl")
    reports = [SimpleNamespace(id=f"RP-00{n}", approach=f"A-00{a}", stage=stage) for n, (a, stage) in enumerate([(1, "screen"), (1, "close"), (2, "close"), (3, "screen"), (4, "screen")], 1)]  # fmt: skip
    marks = [("RP-001", "rejected_by_professor"), ("RP-002", "approved_by_professor"), ("RP-003", "approved_by_professor"), ("RP-003", "sent_back_by_professor"), ("RP-004", "approved_by_professor")]  # fmt: skip
    for (
        target,
        value,
    ) in marks:  # RP-003's ending mark is superseded; RP-004 approves a report that is not a closing one
        append_decision(log, kind="mark", by="professor", value=value, reason="r", target=target, record_sha256=SHA)  # fmt: skip
    for kind, target in (("approach_stop", "A-005"), ("refinement_reversal", "A-006")):
        append_decision(log, kind=kind, by="professor", target=target, value={"node_hours_milli": 0, "trials": 0}, reason="r")  # fmt: skip
    ends = records.approach_ends(reports, read_decisions(log.path))
    assert sorted((a, d.kind, d.target) for a, d in ends) == [
        ("A-001", "mark", "RP-001"),
        ("A-001", "mark", "RP-002"),  # one approach, two ending reports
        ("A-005", "approach_stop", "A-005"),
        ("A-006", "refinement_reversal", "A-006"),
    ]
    assert records.approach_ends([], []) == []


def test_a_truncated_decision_tail_is_cut_by_the_next_writer_and_skipped_by_readers(nb):
    path = nb / "decisions.jsonl"
    log = JsonlLog(path)
    append_decision(log, **{**OK, **VALID_DECISIONS[11]})
    log.close()
    with path.open("ab") as f:
        f.write(b'{"seq":2,"at":"2026')
    assert len(read_decisions(path)) == 1  # a reader skips the unfinished line
    log = JsonlLog(path)  # the writer's restart cuts it
    assert path.read_bytes().endswith(b"}\n") and log.seq == 1
    assert append_decision(log, **{**OK, **VALID_DECISIONS[11]}) == 2


# ---- hashes ------------------------------------------------------------------------------


def test_canonical_hash_of_a_fixed_object_is_pinned():
    # sha256 of the bytes {"a":1,"b":[1,2],"c":"é"} computed independently of the code
    import hashlib

    expected = hashlib.sha256('{"a":1,"b":[1,2],"c":"é"}'.encode()).hexdigest()
    assert canonical_sha256({"c": "é", "b": [1, 2], "a": 1}) == expected
    assert (
        expected == "21cba296ebfd5bdbb11add92da68725d0143d6e06156d7812fc428900eaae0d9"
    )  # pinned


def test_same_object_same_hash_whatever_the_key_order_and_nesting_order():
    a = {
        "type": "x",
        "change": {"b": 1, "a": {"y": [1, {"q": 1, "p": 2}], "x": None}},
        "base": "h",
    }
    b = {
        "base": "h",
        "change": {"a": {"x": None, "y": [1, {"p": 2, "q": 1}]}, "b": 1},
        "type": "x",
    }
    assert canonical_sha256(a) == canonical_sha256(b)
    assert canonical_sha256([1, 2]) != canonical_sha256([2, 1])  # list order is data
    assert canonical_sha256({"a": 1}) != canonical_sha256({"a": True})
    assert canonical_sha256({"a": "1"}) != canonical_sha256({"a": 1})


@pytest.mark.parametrize(
    "bad",
    [
        1.0,
        0.5,
        {"a": 1.5},
        [1, [2, 0.0]],
        {"a": {"b": [float("nan")]}},
        float("inf"),
        (1, 2),
        {1: "a"},
        {"a": {1, 2}},
        b"x",
        object(),
    ],
)
def test_floats_and_non_json_values_are_refused(bad):
    with pytest.raises(TypeError):
        canonical_sha256(bad)


def test_the_hash_is_stable_across_processes_and_hash_seeds():
    code = "from autoresearch.records import canonical_sha256 as h; print(h({'b': {'z': 1, 'a': 'é'}, 'a': [3, 2]}))"
    out = {
        subprocess.run(
            [os.sys.executable, "-c", code],
            capture_output=True,
            text=True,
            check=True,
            env={**os.environ, "PYTHONHASHSEED": str(seed)},
        ).stdout
        for seed in (0, 1, 7)
    }
    assert len(out) == 1


def test_record_sha256_covers_author_fields_and_body_only():
    base = make("report")
    h = record_sha256(base, "body")
    assert record_sha256(make("report"), "body") == h
    assert (
        record_sha256(
            make(
                "report",
                review="RV-001",
                audit=None,
                checks="passed",
                pending_capabilities=["x"],
            ),
            "body",
        )
        == h
    )  # L fields
    assert (
        record_sha256(
            make(
                "report",
                id="RP-009",
                created_at="2027-01-01T00:00:00Z",
                originator="student1-g1",
            ),
            "body",
        )
        == h
    )
    assert record_sha256(make("report", claim="other"), "body") != h  # an A field
    assert record_sha256(base, "body2") != h
    assert (
        record_sha256(make("report", tables={"t": [["{{T-000001:rel_l2}}"]]}), "body")
        != h
    )
    assert re.fullmatch(r"[0-9a-f]{64}", h)


def test_a_p_field_change_by_the_postdoc_does_not_change_the_hash():
    plain = make("finding")
    assert record_sha256(plain, "b") == record_sha256(
        make("finding", warranted=True, status="replicated"), "b"
    )


def test_record_sha256_refuses_a_float_in_an_author_field():
    request = make("request").model_copy(update={"fields": {"node_hours": 0.5}})
    with pytest.raises(TypeError, match="floats are not hashed"):
        record_sha256(request, "")


# ---- approval requests -------------------------------------------------------------------

TRIAL = {
    "template": "poisson_pinn",
    "overrides": ["model.width=128"],
    "seed": 3,
    "steps": 2000,
    "commit": COMMIT,
    "nodes": 1,
    "gpus": 1,
    "walltime_s": 600,
}


def request(change=None, **kw):
    subject = Subject(
        type=kw.pop("type", "large_compute"),
        target=kw.pop("target", "A-001"),
        base=kw.pop("base", SHA),
        change=change or batch_change([TRIAL], 63),
    )
    return ApprovalRequest.issue(
        id="AR-0001",
        requested_by="student1-g1",
        created_at="2026-12-14T10:00:00Z",
        subject=subject,
        **{"note": "please", **kw},
    )


def test_the_request_hash_is_the_hash_of_its_subject_and_is_checked_on_read(tmp_path):
    req = request()
    assert req.sha256 == canonical_sha256(req.subject.model_dump(mode="json"))
    path = tmp_path / "state" / "approvals" / "AR-0001.json"
    write_state_json(path, req)
    assert read_state_json(path, ApprovalRequest) == req
    stored = json.loads(path.read_text())
    stored["subject"]["change"]["reserved_milli"] = (
        64  # tampered after the hash was made
    )
    path.write_text(json.dumps(stored))
    with pytest.raises(ValidationError, match="not the hash of the subject"):
        read_state_json(path, ApprovalRequest)


def test_the_note_is_not_hashed():
    assert (
        request().sha256
        == ApprovalRequest.issue(
            **{
                **request().model_dump(exclude={"sha256"}),
                "note": "different",
                "subject": request().subject,
            }
        ).sha256
    )


def test_json_state_records_are_written_once(tmp_path):
    path = tmp_path / "a" / "AR-0001.json"
    write_state_json(path, request())
    with pytest.raises(FileExistsError):
        write_state_json(path, request())


def test_a_reordered_and_reshuffled_batch_gives_the_same_subject_hash():
    t1, t2, t3 = ({**TRIAL, "seed": s} for s in (1, 2, 3))
    forward = request(batch_change([t1, t2, t3], 188))
    shuffled = request(batch_change([t3, {**t1}, t2], 188))
    assert forward.sha256 == shuffled.sha256
    assert request(batch_change([t1, t2, t3], 189)).sha256 != forward.sha256
    assert (
        request(batch_change([t1, t2, {**t3, "steps": 2001}], 188)).sha256
        != forward.sha256
    )
    assert (
        request(batch_change([t1, t2, t3], 188), base="c" * 64).sha256 != forward.sha256
    )


def test_cancelling_and_resubmitting_a_batch_with_identical_inputs_matches(tmp_path):
    # Section 3.4 test (2): the rebuilt hash still matches after a cancel and resubmit (new trial
    # ids) and after the student's earlier trials' charges were corrected. Neither is in the subject.
    first = batch_change([TRIAL, {**TRIAL, "seed": 4}], 125)
    issued = request(first)
    rebuilt = Subject(
        type="large_compute",
        target="A-001",
        base=SHA,
        change=batch_change([{**TRIAL, "seed": 4}, TRIAL], 125),
    )
    assert canonical_sha256(rebuilt.model_dump(mode="json")) == issued.sha256


def test_a_changed_problem_makes_a_direction_change_approval_stale(nb):
    # Section 3.4 test (1): change a problem's field after a direction_change request on it.
    from autoresearch.records import Problem

    problem = Problem(
        **{
            "id": "P-001",
            **BASE,
            **{
                "question": "q",
                "success_test": "s",
                "baseline": "b",
                "site": "perlmutter",
            },
        }
    )
    body = "context\n"
    issued = ApprovalRequest.issue(
        id="AR-0002", requested_by="postdoc", created_at="2026-12-14T10:00:00Z", note="n",
        subject=Subject(type="direction_change", target="P-001", base=record_sha256(problem, body), change={"success_test": "new test"}),
    )  # fmt: skip

    def rebuild():
        current, current_body = read_record(nb, "problems/P-001/problem.md")
        return Subject(
            type="direction_change",
            target="P-001",
            base=record_sha256(current, current_body),
            change={"success_test": "new test"},
        )

    write_record(nb, problem, body)
    assert (
        canonical_sha256(rebuild().model_dump(mode="json")) == issued.sha256
    )  # unchanged: apply
    problem.question = "a different question"
    write_record(nb, problem, body)
    assert canonical_sha256(rebuild().model_dump(mode="json")) != issued.sha256  # stale
    problem.question = "q"
    write_record(nb, problem, body)
    assert (
        canonical_sha256(rebuild().model_dump(mode="json")) == issued.sha256
    )  # equal values, equal hash


@pytest.mark.parametrize(
    "kwargs",
    [
        {
            "type": "large_compute",
            "target": "A-001",
            "change": {"trials": []},
        },  # wrong keys
        {
            "type": "large_compute",
            "target": "student1-g1",
            "change": {
                "problem": "P-001",
                "node_hours_milli": 5,
                "trials": 2,
                "extra": 1,
            },
        },
        {
            "type": "large_compute",
            "target": "RP-001",
            "change": {"trials": [], "reserved_milli": 1},
        },  # target is neither approach nor agent
        {
            "type": "beyond_ceiling",
            "target": "A-001",
            "change": {"node_hours_milli": 1, "trials": 1, "days": 1},
        },
        {
            "type": "beyond_ceiling",
            "target": "P-001",
            "change": {"node_hours_milli": 1.5, "trials": 1, "days": 1},
        },  # a float
        {"type": "direction_change", "target": "P-001", "change": {}},
        {"type": "direction_change", "target": "P-001", "change": {"x": 0.5}},
        {"type": "evaluation_change", "target": "R-0001", "change": {"text": "t"}},
        {
            "type": "ranking_change",
            "target": "R-0001",
            "change": {"proposal": "p", "x": 1},
        },
        {"type": "nonsense", "target": "R-0001", "change": {"proposal": "p"}},
        {"type": "criteria_change", "target": "../x", "change": {"proposal": "p"}},
        {
            "type": "criteria_change",
            "target": "R-0001",
            "change": {"proposal": "p"},
            "base": "short",
        },
    ],
)
def test_a_subject_with_the_wrong_shape_is_refused(kwargs):
    with pytest.raises((ValidationError, TypeError)):
        Subject(**{"base": SHA, **kwargs})


@pytest.mark.parametrize(
    ("kwargs"),
    [
        {
            "type": "large_compute",
            "target": "A-001",
            "change": batch_change([TRIAL], 63),
        },
        {
            "type": "large_compute",
            "target": "student2-g3",
            "change": {"problem": "P-001", "node_hours_milli": 5000, "trials": 10},
        },
        {
            "type": "beyond_ceiling",
            "target": "P-001",
            "change": {"node_hours_milli": 9000, "trials": 50, "days": 7},
        },
        {"type": "direction_change", "target": "I-0001", "change": {"claim": "new"}},
        {"type": "evaluation_change", "target": "R-0001", "change": {"proposal": "p"}},
        {"type": "criteria_change", "target": "RP-001", "change": {"proposal": "p"}},
        {"type": "ranking_change", "target": "P-001", "change": {"proposal": "p"}},
    ],
)
def test_every_type_of_the_subject_table_is_accepted(kwargs):
    assert Subject(base=SHA, **kwargs)


def test_batch_change_demands_exactly_the_trial_keys():
    with pytest.raises(ValueError, match="exactly the keys"):
        batch_change([{k: v for k, v in TRIAL.items() if k != "gpus"}], 1)
    with pytest.raises(ValueError, match="exactly the keys"):
        batch_change([{**TRIAL, "trial_id": "T-000001"}], 1)


def test_a_bidirectional_override_in_the_subject_or_note_does_not_hide_in_the_hash_or_display():
    req = request(
        batch_change([{**TRIAL, "overrides": ["x=a\u202eb"]}], 63), note="ok\u202e"
    )
    assert req.sha256 != request().sha256  # the byte is in the hashed bytes
    shown = show(req.note, "html_text")
    assert "\u202e" not in shown and "&lt;U+202E&gt;" in shown


# ---- run record --------------------------------------------------------------------------

RUN = {
    "trial": "T-000123", "kind": "agent", "batch": "B-000045", "lab": "test-lab", "site": "perlmutter",
    "problem": "P-001", "approach": "A-003", "student": "student1-g1", "template": "poisson_pinn",
    "overrides": ["model.width=128"], "seed": 3, "steps": 2000, "commit": COMMIT, "branch": "idea/12",
    "pending_capabilities": [], "evaluator": {"working_commit": COMMIT, "private_commit": COMMIT, "case_set": "sel-v1"},
    "config_commits": {"lab_yaml": COMMIT, "site_file": COMMIT}, "template_sha256": "a" * 64, "data_sha256": {}, "reserved_node_hours": 0.0625, "observed_s": None,
    "review_required": True, "submitted_at": "2026-12-14T10:00:00Z", "retry_of": None, "comparison": None,
}  # fmt: skip


def test_the_run_record_of_the_spec_validates_and_is_written_once(tmp_path):
    run = RunRecord(**RUN)
    path = tmp_path / "state" / "runs" / "T-000123" / "run.json"
    write_state_json(path, run)
    assert read_state_json(path, RunRecord) == run
    assert json.loads(path.read_text()) == RUN
    with pytest.raises(FileExistsError):
        write_state_json(path, run)
    assert RunRecord(**{k: v for k, v in RUN.items() if k != "template_sha256"}).template_sha256 is None  # before D-073  # fmt: skip


@pytest.mark.parametrize(
    "bad",
    [
        {"surprise": 1}, {"kind": "mystery"}, {"trial": "X-000001"}, {"trial": "H-000001"},  # agent run with an H- id
        {"kind": "full_eval"}, {"kind": "planted", "trial": "T-000001"}, {"commit": "abc"}, {"steps": 0},
        {"reserved_node_hours": float("nan")}, {"reserved_node_hours": -1}, {"observed_s": 0}, {"observed_s": float("nan")}, {"submitted_at": "yesterday"},
        {"data_sha256": {"f": "nothex"}}, {"batch": "B-1"}, {"student": "student0-g1"},
        {"retry_of": "H-000001"}, {"retry_of": "X-000001"}, {"retry_of": "T-1"},
    ],
)  # fmt: skip
def test_a_run_record_with_a_wrong_value_is_refused(bad):
    with pytest.raises(ValidationError):
        RunRecord(**{**RUN, **bad})


@pytest.mark.parametrize(
    ("changes"),
    [
        {"retry_of": "T-000100"},
        {"kind": "full_eval", "trial": "H-000002", "retry_of": "H-000001"},
        {"kind": "planted", "trial": "L-000002", "retry_of": "L-000001"},
    ],
)
def test_a_rerun_names_a_run_of_the_same_letter(changes):
    assert RunRecord(**{**RUN, **changes}).retry_of == changes["retry_of"]


@pytest.mark.parametrize(
    ("kind", "trial"),
    [
        ("full_eval", "H-000001"),
        ("locked_test", "H-000002"),
        ("planted", "L-000001"),
        ("noise", "T-000009"),
        ("baseline", "T-000010"),
    ],
)
def test_the_id_letter_follows_the_kind(kind, trial):
    assert RunRecord(**{**RUN, "kind": kind, "trial": trial, "student": None})


def test_a_truncated_run_record_file_fails_to_read(tmp_path):
    path = tmp_path / "run.json"
    path.write_text(json.dumps(RUN)[:-20])
    with pytest.raises(ValidationError):
        read_state_json(path, RunRecord)
    path.write_text(
        json.dumps({**RUN, "reserved_node_hours": "NaN"}).replace('"NaN"', "NaN")
    )
    with pytest.raises(ValidationError):
        read_state_json(path, RunRecord)


def test_alert_record_has_no_cleared_field():
    assert "cleared" not in Alert.model_fields and "raised_by" not in Alert.model_fields


def test_question_records_are_the_postdocs_not_the_students():
    assert tool_input(Question, "A").model_fields.keys() == {"text", "links"}


# ---- review WP10: adversarial cases ------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "field", "value"),
    [
        ("finding", "evidence_trial_ids", ["T-\uff11\uff12\uff13\uff14\uff15\uff16"]),
        ("approach", "problem", "P-\u0660\u0660\u0661"),  # Arabic-Indic digits
        ("question", "created_at", "2026-12-\uff11\uff13T00:00:00Z"),
        ("intent", "author", "student1-g\uff11"),
    ],
)
def test_ids_times_and_agent_names_take_ascii_digits_only(kind, field, value):
    # `\d` accepts every script's digits: T-<full-width 123456> looked like a trial id.
    with pytest.raises(ValidationError):
        make(kind, **{field: value})


@pytest.mark.parametrize("owner", ["", "L", "H", "PL"])
def test_a_tool_cannot_be_derived_for_lab_or_professor_fields(owner):
    # owner="" matched every label by substring and gave a tool the lab's own fields.
    with pytest.raises(ValueError, match="A or P"):
        tool_input(Approach, owner)


def test_read_record_needs_the_id_as_a_whole_path_part(nb):
    path = write_record(nb, make("question"))
    (nb / "questions" / "Q-00010.md").write_text(path.read_text())
    with pytest.raises(ValueError, match="its id is Q-0001"):
        read_record(nb, "questions/Q-00010.md")


def test_a_running_git_keeps_its_lock_when_the_notebook_is_reached_by_a_link(
    nb, tmp_path
):
    # /proc/<pid>/cwd is resolved; the notebook path given to recovery may not be.
    link = tmp_path / "link"
    link.symlink_to(nb)
    (nb / ".git" / "index.lock").write_text("")
    holder = subprocess.Popen(["git", "30"], executable="/usr/bin/sleep", cwd=nb)
    try:
        _wait_until_named_git(holder)
        with pytest.raises(RuntimeError, match="running git"):
            recover_notebook(link)
        assert (nb / ".git" / "index.lock").exists()
    finally:
        holder.kill()
        holder.wait()


@pytest.mark.parametrize(
    ("kind", "field", "value"),
    [
        ("report", "tables", {"main": {"T-000001": 0.5}}),
        ("request", "fields", {"nodes": [1, 2.0]}),
        ("intent", "preflight_answers", {}),  # control: a valid record
    ],
)
def test_a_float_in_a_free_form_author_field_is_refused_when_the_record_is_made(
    kind, field, value
):
    # record_sha256 refuses floats; without this, the record was written and its mark failed.
    if value == {}:
        record_sha256(make(kind, **{field: value}), "")
        return
    with pytest.raises(ValidationError, match="floats"):
        make(kind, **{field: value})


# --- package 14: finding records of any kind, the candidate record --------------------------


def test_find_and_list_records_by_kind_and_a_glob_in_an_id_finds_nothing(tmp_path):
    from autoresearch.records import (
        Alert,
        Approach,
        find_record,
        list_records,
        recover_notebook,
        write_record,
    )

    recover_notebook(tmp_path)
    base = {"originator": "postdoc", "created_at": "2026-12-14T10:00:00Z"}
    for n in (1, 2):
        write_record(
            tmp_path,
            Alert(
                id=f"AL-000{n}",
                scope={"paths": ["a.py"]},
                reason="r",
                main_commit="a" * 40,
                **base,
            ),
        )
    found, _ = find_record(tmp_path, Alert, "AL-0002")
    assert found.id == "AL-0002" and [a.id for a in list_records(tmp_path, Alert)] == [
        "AL-0001",
        "AL-0002",
    ]
    assert list_records(tmp_path, Approach) == []
    for bad in (
        "AL-000*",
        "AL-00*",
        "*",
        "../x",
        "AL-0001/../AL-0002",
        "",
        "AL-0003",
        "A-0001",
    ):
        with pytest.raises(FileNotFoundError):
            find_record(tmp_path, Alert, bad)


def test_every_kind_of_record_can_be_listed_a_meeting_is_found_by_its_id_and_a_digest_commentary_is_no_record(
    tmp_path,
):
    """The digest lists every kind; a meeting's path has `{_slug}` after the id, which once made a glob with `**`."""
    from autoresearch.records import (
        KINDS,
        find_record,
        list_records,
        recover_notebook,
        write_record,
    )

    recover_notebook(tmp_path)
    assert all(list_records(tmp_path, kind) == [] for kind in KINDS.values())
    write_record(tmp_path, make("meeting"), "body")
    assert [m.id for m in list_records(tmp_path, KINDS["meeting"])] == ["M-0001"]
    assert find_record(tmp_path, KINDS["meeting"], "M-0001")[0].id == "M-0001"
    (tmp_path / "digests").mkdir(exist_ok=True)
    (tmp_path / "digests" / "D-2026-12-14.commentary.md").write_text(
        "A quiet day.\n"
    )  # the postdoc's, not a record
    assert list_records(tmp_path, KINDS["digest"]) == []


def test_a_state_record_is_rewritten_only_when_asked(tmp_path):
    from autoresearch.records import ApprovalRequest, Candidate, write_state_json

    candidate = Candidate(
        id="C-P-001-01", problem="P-001", number=1, nominated_at="2026-12-14T10:00:00Z", level=0.01, commit="a" * 40,
        approach="A-001", trials=[], best_trials=[], review="placeholder", challenger_runs=["H-000001"], best_runs=[],
    )  # fmt: skip
    path = tmp_path / "C.json"
    write_state_json(path, candidate)
    with pytest.raises(FileExistsError):
        write_state_json(path, candidate)
    candidate.verdict = "not_judged"
    write_state_json(path, candidate, overwrite=True)
    assert Candidate.model_validate_json(path.read_bytes()).verdict == "not_judged"
    assert ApprovalRequest  # the other write-once model keeps its behaviour


@pytest.mark.parametrize("change", [{"id": "C-001"}, {"level": 1.5}, {"challenger_runs": ["T-000001"]}, {"verdict": "maybe"}, {"extra": 1}, {"commit": "xyz"}])  # fmt: skip
def test_a_malformed_candidate_is_refused(change):
    from autoresearch.records import Candidate

    fields = dict(
        id="C-P-001-01", problem="P-001", number=1, nominated_at="2026-12-14T10:00:00Z", level=0.01, commit="a" * 40,
        approach="A-001", trials=[], best_trials=[], review="placeholder", challenger_runs=["H-000001"], best_runs=[],
    )  # fmt: skip
    with pytest.raises(ValueError):
        Candidate(**{**fields, **change})


def alert(n: int, reason: str) -> Alert:
    return Alert(
        id=f"AL-000{n}",
        scope={"paths": ["a.py"]},
        reason=reason,
        main_commit="a" * 40,
        **BASE,
    )


def test_a_record_that_has_settled_is_read_once_and_a_rewrite_shows(nb):
    """``read_record`` keeps a record while its file is unchanged; a rewrite (``write_record``) is seen at once, even a settled one."""
    path = write_record(nb, alert(1, "old text"))
    os.utime(path, ns=(10**18, 10**18))  # well past the settle time
    parsed, real = [], yaml.safe_load
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(yaml, "safe_load", lambda text: parsed.append(1) or real(text))
        assert read_record(nb, path.relative_to(nb).as_posix())[0].reason == "old text"
        assert (
            read_record(nb, path.relative_to(nb).as_posix())[0].reason == "old text"
            and len(parsed) == 1
        )  # kept
        write_record(nb, alert(1, "new text"))
        assert read_record(nb, path.relative_to(nb).as_posix())[0].reason == "new text"
        assert len(parsed) == 2


def test_read_once_reads_each_kind_and_log_once_gives_copies_and_ends_with_the_block(
    nb,
):
    from autoresearch.records import list_records, read_once

    write_record(nb, alert(1, "one"))
    log = JsonlLog(nb / "decisions.jsonl")
    append_decision(
        log,
        kind="budget_allocation",
        by="postdoc",
        target="student1-g1",
        value={"problem": "P-001", "node_hours_milli": 5000, "trials": 50},
    )
    seen = []
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(
            records,
            "glob_records",
            lambda root, cls, ident_=None: seen.append(cls) or [],
        )
        assert (
            list_records(nb, Alert) == []
            and list_records(nb, Alert) == []
            and len(seen) == 2
        )  # no block: every call reads
        seen.clear()
        with read_once({("seeded", 1): "kept"}):
            assert (
                list_records(nb, Alert) == []
                and list_records(nb, Alert) == []
                and len(seen) == 1
            )
            assert records.once(("seeded", 1), lambda: "read") == "kept"
            first = read_decisions(nb / "decisions.jsonl")
            kept = first[0].target
            first[
                0
            ].target = "changed"  # a caller may change what it got, deep inside too
            first.clear()
            again = read_decisions(nb / "decisions.jsonl")
            assert len(again) == 1 and again[0].target == kept
    assert [a.id for a in list_records(nb, Alert)] == [
        "AL-0001"
    ]  # real reads again once the block has ended


def test_files_named_by_id_are_listed_by_the_number_in_the_name_beyond_the_id_width(
    tmp_path,
):
    """A text sort puts ``AL-10000`` before ``AL-9999``; ``numeric_order`` is the one key (``glob_records``, the approvals, the alerts)."""
    for n in (9999, 10000, 2):
        (tmp_path / "alerts").mkdir(exist_ok=True)
        (tmp_path / "alerts" / f"AL-{n:04d}.md").touch()
    assert [p.stem for p in records.glob_records(tmp_path, Alert)] == ["AL-0002", "AL-9999", "AL-10000"]  # fmt: skip
    names = [Path(f"AR-{n:04d}.json") for n in (10000, 9999, 2)]
    assert [p.stem for p in sorted(names, key=records.numeric_order)] == [
        "AR-0002",
        "AR-9999",
        "AR-10000",
    ]
    assert [p.stem for p in sorted(names)] == [
        "AR-0002",
        "AR-10000",
        "AR-9999",
    ]  # the text order it replaces


def test_a_name_with_a_non_ascii_digit_is_sorted_as_text_not_refused():
    """``"²".isdigit()`` is true and ``int("²")`` raises: only the digits 0 to 9 are numbers (the split cuts there, so a part of ``²`` alone is text)."""
    names = [Path("²"), Path("10"), Path("9")]
    assert [p.as_posix() for p in sorted(names, key=records.numeric_order)] == ["9", "10", "²"]  # fmt: skip


def test_unread_memos_are_those_after_the_last_memo_marked_read():
    """A memo is read only when a ``digest_read`` decision names it (D-285); a digest or an unknown id counts for none."""
    memos = [
        Memo(
            id=f"MEMO-000{n}",
            **BASE,
            period={"start": BASE["created_at"], "end": BASE["created_at"]},
        )
        for n in (1, 2, 3)
    ]

    def unread(*targets: str) -> list[str]:
        decisions = [
            Decision(kind="digest_read", by="professor", target=t) for t in targets
        ]
        return [m.id for m in unread_memos(memos, decisions)]

    assert unread() == ["MEMO-0001", "MEMO-0002", "MEMO-0003"]  # none marked
    assert unread("MEMO-0003") == []  # the newest marked
    assert unread("MEMO-0002") == ["MEMO-0003"]  # an older one marked
    assert unread("MEMO-0001", "MEMO-0002") == ["MEMO-0003"] and unread("MEMO-0002", "MEMO-0001") == ["MEMO-0003"]  # the last in the list, not the last marked  # fmt: skip
    assert unread("D-2026-12-14") == unread("MEMO-0009") == ["MEMO-0001", "MEMO-0002", "MEMO-0003"]  # a digest and an unknown target  # fmt: skip
    assert unread_memos([], []) == []
