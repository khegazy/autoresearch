"""Tests of ``autoresearch.rread``: the killable child (R-READ step 6, spec Sec. 9) and its ``files`` operation.

The ``score`` operation and ``stage_evaluator`` are tested with the scorer's fixtures in
``tests/scorer/test_rread_score.py``. ``conftest.py`` points ``rread.CHILD`` at a fake that
only changes ``score``; ``REAL`` is the lab's own child.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time

import pytest
from autoresearch import rread

from helpers import REAL_CHILD as REAL
from helpers import wait_for


def python(code: str) -> list[str]:
    return [sys.executable, "-c", code]


def files_request(tmp_path, **folders):
    """A ``files`` request for trial folders named ``folders`` (``{trial: {file name: text}}``), each made under ``tmp_path``."""
    items = []
    for trial, content in folders.items():
        folder = tmp_path / trial
        folder.mkdir()
        for name, text in content.items():
            (folder / name).write_text(text)
        items.append({"trial": trial, "folder": str(folder)})
    return {"op": "files", "cap": 4096, "items": items}


def test_a_child_prints_json_lines_and_a_partial_last_line_is_not_shown(monkeypatch):
    monkeypatch.setattr(
        rread,
        "CHILD",
        python(
            'import sys; sys.stdout.write(\'{"a": 1}\\n{"b": 2}\\n{"c"\'); sys.stdout.flush()'
        ),
    )
    child = rread.Child({"op": "x"}, 30)
    child.wait()
    assert (child.lines, child.returncode, child.timed_out) == (
        [{"a": 1}, {"b": 2}],
        0,
        False,
    )


def test_a_line_that_is_not_json_is_skipped_and_the_exit_code_and_standard_error_are_kept(
    monkeypatch,
):
    monkeypatch.setattr(
        rread,
        "CHILD",
        python(
            "import sys; print('not json'); print('{\"ok\": true}'); print('bad thing', file=sys.stderr); sys.exit(3)"
        ),
    )
    child = rread.Child({"op": "x"}, 30)
    child.wait()
    assert (child.lines, child.returncode, child.stderr) == (
        [{"ok": True}],
        3,
        "bad thing\n",
    )


def test_everything_a_child_wrote_before_it_exited_is_read(monkeypatch):
    # The exit is read before the pipe, so a child that prints and exits at once loses no line.
    monkeypatch.setattr(rread, "CHILD", python("print('{\"n\": 1}', flush=True)"))
    for _ in range(25):
        child = rread.Child({"op": "x"}, 30)
        child.wait()
        assert child.lines == [{"n": 1}]


def test_a_child_that_never_reads_its_request_cannot_block_the_parent_and_its_exit_code_is_kept(
    monkeypatch,
):
    monkeypatch.setattr(rread, "CHILD", python("import sys; sys.exit(7)"))
    child = rread.Child(
        {"op": "x", "pad": "y" * 1_000_000}, 30
    )  # more than a pipe holds
    child.wait()
    assert child.returncode == 7 and not child.timed_out


def test_a_child_that_outlives_its_deadline_is_killed_and_the_parent_does_not_wait(
    monkeypatch,
):
    monkeypatch.setattr(
        rread,
        "CHILD",
        python("import time; print('{\"a\": 1}', flush=True); time.sleep(60)"),
    )
    child = rread.Child({"op": "x"}, 0.3)
    began = time.monotonic()
    child.wait()
    assert child.timed_out and time.monotonic() - began < 10
    assert child.lines in (
        [{"a": 1}],
        [],
    )  # what it printed before the kill, if the parent had read it
    child.close()
    assert child.returncode == -9  # killed (SIGKILL)


def test_poll_does_not_block_while_the_child_runs(monkeypatch):
    monkeypatch.setattr(rread, "CHILD", python("import time; time.sleep(60)"))
    child = rread.Child({"op": "x"}, 60)
    began = time.monotonic()
    assert child.poll() is False and time.monotonic() - began < 1
    child.close()
    assert child.poll() is True


def test_a_child_that_prints_more_than_the_cap_is_killed(monkeypatch):
    monkeypatch.setattr(rread, "OUTPUT_CAP", 1000)
    monkeypatch.setattr(
        rread,
        "CHILD",
        python(
            "import sys, time\nwhile True:\n    sys.stdout.write('x' * 500)\n    sys.stdout.flush()\n    time.sleep(0.01)"
        ),
    )
    child = rread.Child({"op": "x"}, 30)
    child.wait()
    assert child.timed_out
    child.close()


def test_the_child_runs_isolated_with_a_minimal_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("SECRET_FOR_TEST", "leak")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    (tmp_path / "json.py").write_text(
        "raise SystemExit('planted json module was imported')\n"
    )
    monkeypatch.setattr(
        rread,
        "CHILD",
        [*REAL[:3], "import os, json; print(json.dumps(sorted(os.environ)))"],
    )
    child = rread.Child({"op": "x"}, 30)
    child.wait()
    assert child.returncode == 0 and child.lines == [["LANG", "PATH"]]


def test_the_files_operation_reads_started_and_exit_per_folder_in_order(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(rread, "CHILD", REAL)
    request = files_request(
        tmp_path,
        T1={"started": '{"at": "t"}', "exit": '{"code": 0}'},
        T2={"started": '{"at": "t"}'},
        T3={},
    )
    child = rread.Child(request, 30)
    child.wait()
    assert child.returncode == 0
    assert [
        (line["trial"], sorted(line["found"]), line["bad"], line["io"])
        for line in child.lines
    ] == [
        ("T1", ["exit", "started"], [], None),
        ("T2", ["started"], [], None),
        ("T3", [], [], None),
    ]
    assert child.lines[0]["found"]["exit"] == {"code": 0}


def test_a_file_r_read_refuses_or_that_is_not_an_object_is_bad_and_the_folder_goes_on(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(rread, "CHILD", REAL)
    request = files_request(
        tmp_path,
        T1={"started": "[1, 2]", "exit": "{not json"},
        T2={"started": "{" * 100_000},  # deeper than the JSON parser allows
        T3={"started": '{"ok": 1}'},
    )
    (tmp_path / "T4").mkdir()
    (tmp_path / "T4" / "started").symlink_to("/etc/hostname")  # a link is refused
    request["items"].append({"trial": "T4", "folder": str(tmp_path / "T4")})
    child = rread.Child(request, 30)
    child.wait()
    by_trial = {line["trial"]: line for line in child.lines}
    assert child.returncode == 0 and set(by_trial) == {"T1", "T2", "T3", "T4"}
    assert [b.split(":")[0] for b in by_trial["T1"]["bad"]] == [
        "started",
        "exit",
    ] and by_trial["T1"]["found"] == {}
    assert len(by_trial["T2"]["bad"]) == 1 and by_trial["T3"]["found"] == {
        "started": {"ok": 1}
    }
    assert len(by_trial["T4"]["bad"]) == 1 and by_trial["T4"]["io"] is None


def test_a_file_system_error_is_io_and_ends_that_folders_reads_only(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(rread, "CHILD", REAL)
    request = files_request(
        tmp_path, T1={"started": '{"a": 1}'}, T2={"exit": '{"code": 0}'}
    )
    os.chmod(tmp_path / "T1" / "started", 0)
    if os.access(tmp_path / "T1" / "started", os.R_OK):
        pytest.skip("this user can read a mode-0 file")
    child = rread.Child(request, 30)
    child.wait()
    first, second = child.lines
    assert (
        first["io"]
        and first["found"] == {}
        and second["io"] is None
        and second["found"] == {"exit": {"code": 0}}
    )


def test_a_stuck_read_is_left_behind_and_the_lines_before_it_are_kept(
    tmp_path, monkeypatch
):
    # A FIFO with no writer blocks an open() for ever, like a stalled file system; R-READ opens with O_NONBLOCK
    # and refuses a non-regular file, so the real child must not hang. A fake that does hang is killed at the deadline.
    monkeypatch.setattr(rread, "CHILD", REAL)
    request = files_request(tmp_path, T1={"started": '{"a": 1}'})
    folder = tmp_path / "T2"
    folder.mkdir()
    os.mkfifo(folder / "started")
    request["items"].append({"trial": "T2", "folder": str(folder)})
    child = rread.Child(request, 30)
    child.wait()
    assert (
        child.returncode == 0
        and [line["trial"] for line in child.lines] == ["T1", "T2"]
        and child.lines[1]["bad"]
    )


def test_close_kills_and_reaps_a_running_child_and_is_safe_twice(monkeypatch):
    monkeypatch.setattr(rread, "CHILD", python("import time; time.sleep(60)"))
    child = rread.Child({"op": "x"}, 60)
    wait_for(lambda: child.proc.poll() is None, "the child started")
    child.close()
    child.close()
    assert child.proc.returncode == -9 and child.finished


def test_the_child_module_runs_the_requests_operation(monkeypatch, tmp_path):
    request = json.dumps(files_request(tmp_path, T1={"started": '{"a": 1}'}))
    done = subprocess.run(
        [*REAL], input=request, capture_output=True, text=True, timeout=60, check=False
    )
    assert done.returncode == 0 and json.loads(done.stdout)["found"] == {
        "started": {"a": 1}
    }
