"""Tests of ``autoresearch.rread``: the killable child (R-READ step 6, spec Sec. 9) and its ``files`` operation.

The ``score`` operation and ``stage_evaluator`` are tested with the scorer's fixtures in
``tests/scorer/test_rread_score.py``. ``conftest.py`` points ``rread.CHILD`` at a fake that
only changes ``score``; ``REAL`` is the lab's own child.
"""

from __future__ import annotations

import itertools
import json
import os
import signal
import subprocess
import sys
import time
from functools import reduce

import pytest
import yaml
from autoresearch import rread

from helpers import GIT_IDENTITY, wait_for
from helpers import REAL_CHILD as REAL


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
    assert child.timed_out
    assert (
        time.monotonic() - began < 30
    )  # the child sleeps 60 s and the bug waits for it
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
    assert child.poll() is False
    assert (
        time.monotonic() - began < 20
    )  # the child sleeps 60 s and a blocking poll waits for it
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


# ------------------------------------------------------------------ the tail and series modes


def read_modes(
    tmp_path,
    monkeypatch,
    content,
    mode,
    name="log",
    names=None,
    timeout=60,
    limits=None,
    expect_fail=False,
):
    """Read one file (``content`` bytes or ``None`` for none) in ``mode`` through the real child; return the one line it printed (or, with ``expect_fail``, the child, which must have ended with an error)."""
    monkeypatch.setattr(rread, "CHILD", REAL)
    folder = tmp_path / "T1"
    folder.mkdir(exist_ok=True)
    (folder / "out").mkdir(exist_ok=True)
    if content is not None:
        (folder / "out" / "log").write_bytes(content)
    request = {"op": "files", "cap": 4096, "as": {name: mode}, "names": names or {name: ["out", "log"]}, "items": [{"trial": "T1", "folder": str(folder)}], **({"limits": limits} if limits else {})}  # fmt: skip
    child = rread.Child(request, timeout)
    child.wait()
    if expect_fail:
        return child
    assert child.returncode == 0 and not child.timed_out, child.stderr
    return child.lines[0]


def jsonl(*rows) -> bytes:
    return "".join(json.dumps(r) + "\n" for r in rows).encode()


def test_tail_gives_a_short_file_whole_and_a_long_one_by_its_last_lines(
    tmp_path, monkeypatch
):
    short = read_modes(tmp_path, monkeypatch, b"one\ntwo\n", "tail")
    assert short["found"]["log"] == {"text": "one\ntwo\n", "truncated": False}
    many = "".join(f"line {i}\n" for i in range(1000)).encode()
    got = read_modes(tmp_path, monkeypatch, many, "tail")["found"]["log"]
    lines = got["text"].split("\n")
    assert (
        got["truncated"] and lines[-2] == "line 999" and lines[-1] == "" and len(lines) - 1 == rread.TAIL_LINES
    )  # exactly the last 200 lines; the final newline ends line 999 and is no line of its own  # fmt: skip
    big = b"".join(
        b"x" * 99 + b"\n" for _ in range(2000)
    )  # 200 KB: more bytes than the cap
    got = read_modes(tmp_path, monkeypatch, big, "tail")["found"]["log"]
    assert (
        got["truncated"]
        and len(got["text"]) <= rread.TAIL_BYTES
        and all(len(x) in (0, 99) for x in got["text"].split("\n"))
    )  # no cut first line


def test_tail_decodes_bad_bytes_with_replacement_and_refuses_links_fifos_and_leaves_a_missing_file_out(
    tmp_path, monkeypatch
):
    assert (
        "�"
        in read_modes(tmp_path, monkeypatch, b"ok \xff\xfe\n", "tail")["found"]["log"][
            "text"
        ]
    )
    (tmp_path / "T1" / "out" / "log").unlink()
    assert read_modes(tmp_path, monkeypatch, None, "tail")["found"] == {}  # no file
    folder = tmp_path / "T1"
    (folder / "out" / "log").symlink_to("/etc/hostname")
    os.mkfifo(folder / "out" / "fifo")
    for name in ("log", "fifo"):
        line = read_modes(
            tmp_path, monkeypatch, None, "tail", names={"log": ["out", name]}
        )
        assert line["found"] == {} and len(line["bad"]) == 1 and line["io"] is None


def test_series_reads_the_measures_sorted_by_step_the_last_value_of_a_step_and_six_significant_figures(
    tmp_path, monkeypatch
):
    rows = [{"step": 2, "loss": 0.5, "lr": 1e-3}, {"step": 0, "loss": 1.23456789, "lr": 1e-3}, {"step": 2, "loss": 0.25}, {"step": 1, "loss": 123456789}]  # fmt: skip
    found = read_modes(tmp_path, monkeypatch, jsonl(*rows), "series")["found"]["log"]
    assert found["loss"] == {
        "points": [[0, 1.23457], [1, 123457000.0], [2, 0.25]],
        "dropped": 0,
        "partial": False,
    }
    assert found["lr"]["points"] == [[0, 0.001], [2, 0.001]]


def test_series_counts_and_drops_what_is_not_a_finite_number_or_a_valid_line_and_never_raises(
    tmp_path, monkeypatch
):
    hostile = b"".join(
        [
            jsonl({"step": 0, "loss": 1.0}),
            b'{"step": 1, "loss": NaN}\n',
            b'{"step": 2, "loss": Infinity}\n',
            b'{"step": 3, "loss": -Infinity}\n',
            jsonl({"step": 4, "loss": True}),
            jsonl({"step": 5, "loss": "0.5"}),
            jsonl({"step": 6, "loss": [1]}),
            jsonl({"step": 7, "loss": None}),
            jsonl({"step": 8, "loss": 10**400}),  # too large for a float
            jsonl({"step": True, "loss": 1}),
            jsonl({"step": -1, "loss": 1}),
            jsonl({"step": 1.5, "loss": 1}),
            jsonl({"step": "1", "loss": 1}),
            jsonl({"step": 2**60, "loss": 1}),
            jsonl({"loss": 1}),
            jsonl([1, 2]),
            jsonl("text"),
            jsonl(5),
            b"null\n",
            b"not json\n",
            b"\n",
            b"[" * 100_000 + b"\n",  # nesting
            b'{"step": 9, "loss": ' + b"1" * 5000 + b"}\n",  # an oversized line
            jsonl({"step": 10, "loss": 2.0}),
        ]
    )
    found = read_modes(tmp_path, monkeypatch, hostile, "series")["found"]["log"]
    assert found["loss"]["points"] == [[0, 1.0], [10, 2.0]]
    assert found["loss"]["dropped"] > 10  # every refused line and value is counted


def test_series_keeps_16_names_of_safe_characters_and_returns_loss_and_three_others(
    tmp_path, monkeypatch
):
    row = {
        "step": 0,
        "loss": 1.0,
        **{f"m{i:02d}": float(i) for i in range(30)},
        "bad name": 1,
        "a" * 65: 1,
        "ok.name/x-y_z": 2,
    }
    found = read_modes(tmp_path, monkeypatch, jsonl(row), "series")["found"]["log"]
    assert list(found) == ["loss", "m00", "m01", "m02"]
    assert "bad name" not in found and "a" * 65 not in found
    late = jsonl(
        {"step": 0, "zz": 1, "loss": 3.0}
    )  # loss may come after the other keys
    assert (
        next(iter(read_modes(tmp_path, monkeypatch, late, "series")["found"]["log"]))
        == "loss"
    )


def test_series_thins_a_long_curve_to_the_extremes_of_100_buckets_and_keeps_the_first_and_last_point(
    tmp_path, monkeypatch
):
    values = [1.0 + (i % 7) * 0.01 for i in range(5000)]
    values[1234], values[4321] = 99.0, -5.0  # a spike up and one down must survive
    rows = [{"step": i, "loss": v} for i, v in enumerate(values)]
    points = read_modes(tmp_path, monkeypatch, jsonl(*rows), "series")["found"]["log"][
        "loss"
    ]["points"]
    steps = [p[0] for p in points]
    assert len(points) <= 2 * rread.SERIES_BUCKETS + 2 and steps == sorted(set(steps))
    assert steps[0] == 0 and steps[-1] == 4999 and 1234 in steps and 4321 in steps
    short = jsonl(*rows[:200])
    assert (
        len(
            read_modes(tmp_path, monkeypatch, short, "series")["found"]["log"]["loss"][
                "points"
            ]
        )
        == 200
    )  # not thinned


def test_series_of_a_file_over_the_cap_is_its_last_part_without_the_cut_line_and_says_so(
    tmp_path, monkeypatch
):
    whole = read_modes(
        tmp_path,
        monkeypatch,
        b"".join(jsonl({"step": i, "loss": 1.0}) for i in range(20_000)),
        "series",
    )["found"]["log"]["loss"]  # 20000 short lines are under the 8 MiB
    assert whole["partial"] is False and whole["points"][-1][0] == 19_999
    huge = (b"#" * 1023 + b"\n") * 9000 + jsonl(
        {"step": 1, "loss": 2.0}, {"step": 2, "loss": 3.0}
    )  # 9 MB: the first lines are not read
    got = read_modes(tmp_path, monkeypatch, huge, "series")["found"]["log"]["loss"]
    assert got["partial"] is True and got["points"] == [[1, 2.0], [2, 3.0]]
    assert (
        got["dropped"] > 0
    )  # the junk lines inside the part that was read are counted


def test_series_drops_the_line_the_writer_has_not_finished_and_a_hostile_file_costs_bounded_time(
    tmp_path, monkeypatch
):
    unfinished = jsonl({"step": 0, "loss": 1.0}) + b'{"step": 1, "loss": 2.'
    assert read_modes(tmp_path, monkeypatch, unfinished, "series")["found"]["log"][
        "loss"
    ]["points"] == [[0, 1.0]]
    started = time.monotonic()
    junk = (
        b'{"step":' * 400 + b"\n"
    ) * 2500  # 8 MiB of lines that nest and never close
    read_modes(tmp_path, monkeypatch, junk, "series", timeout=30)
    tiny = b'{"step":1,"a":1}\n' * 400_000
    read_modes(tmp_path, monkeypatch, tiny, "series", timeout=30)
    assert (
        time.monotonic() - started < 40
    )  # takes 2 s; a quadratic parse takes minutes; below the 60 s that two reads killed at 30 s each would take


UPLOAD = {
    "series": {"measures": rread.SERIES_KEYS, "buckets": rread.SERIES_MAX_BUCKETS}
}  # the W&B upload's limits (submission.Submission.upload)


def test_series_with_the_uploads_limits_keeps_16_measures_and_up_to_2002_points_and_the_default_stays_the_consoles(
    tmp_path, monkeypatch
):
    values = [1.0 + (i % 7) * 0.01 for i in range(9000)]
    values[1234], values[8321] = (
        99.0,
        -5.0,
    )  # a spike up and one down must survive the thinning
    rows = [
        {"step": i, "loss": v, **{f"m{k:02d}": float(k + i % 5) for k in range(20)}}
        for i, v in enumerate(values)
    ]
    data = jsonl(*rows)
    big = read_modes(tmp_path, monkeypatch, data, "series", limits=UPLOAD)["found"][
        "log"
    ]
    assert list(big) == [
        "loss",
        *(f"m{k:02d}" for k in range(15)),
    ]  # loss and the first 15 others
    steps = [p[0] for p in big["loss"]["points"]]
    assert (
        1000 < len(steps) <= 2002
        and steps[0] == 0
        and steps[-1] == 8999
        and 1234 in steps
        and 8321 in steps
    )
    assert all(len(c["points"]) <= 2002 for c in big.values())
    small = read_modes(tmp_path, monkeypatch, data, "series")["found"][
        "log"
    ]  # no limits: the console's
    assert list(small) == ["loss", "m00", "m01", "m02"]
    assert all(len(c["points"]) <= 2 * rread.SERIES_BUCKETS + 2 for c in small.values())
    two = read_modes(
        tmp_path, monkeypatch, data, "series", limits={"series": {"measures": 2}}
    )["found"]["log"]
    assert (
        list(two) == ["loss", "m00"]
        and len(two["loss"]["points"]) <= 2 * rread.SERIES_BUCKETS + 2
    )  # each limit has its own default


@pytest.mark.parametrize(
    "limits",
    [
        {"series": {"measures": rread.SERIES_KEYS + 1}},
        {"series": {"buckets": rread.SERIES_MAX_BUCKETS + 1}},
        {"series": {"measures": 0}},
        {"series": {"buckets": 0}},
        {"series": {"points": 10}},
        {"tail": {"lines": 3}},
    ],
)
def test_limits_beyond_what_a_caller_may_ask_are_the_callers_fault_and_end_the_child_with_an_error(
    tmp_path, monkeypatch, limits
):
    child = read_modes(
        tmp_path,
        monkeypatch,
        jsonl({"step": 0, "loss": 1.0}),
        "series",
        limits=limits,
        expect_fail=True,
    )
    assert (
        child.returncode != 0
        and "series limits out of range" in child.stderr
        and not child.lines
    )


def test_the_larger_limits_cost_the_same_time_and_a_bounded_answer_for_a_hostile_or_dense_file(
    tmp_path, monkeypatch
):
    started = time.monotonic()
    junk = (
        b'{"step":' * 400 + b"\n"
    ) * 2500  # 8 MiB of lines that nest and never close
    read_modes(tmp_path, monkeypatch, junk, "series", timeout=30, limits=UPLOAD)
    dense = "".join(
        json.dumps(
            {
                "step": i,
                "loss": 1 / (i + 1),
                **{f"m{k:02d}": i * 0.5 + k for k in range(20)},
            }
        )
        + "\n"
        for i in range(40_000)
    ).encode()  # about 6 MiB, 21 measures, every point distinct
    line = read_modes(tmp_path, monkeypatch, dense, "series", timeout=30, limits=UPLOAD)
    found = line["found"]["log"]
    assert len(found) == rread.SERIES_KEYS and all(
        len(c["points"]) <= 2 * rread.SERIES_MAX_BUCKETS + 2 for c in found.values()
    )
    assert (
        len(json.dumps(line)) < 1_200_000
    )  # the most one trial can print: 16 measures x 2002 points x about 35 bytes
    assert (
        time.monotonic() - started < 40
    )  # takes 2 s; a quadratic parse takes minutes; below the 60 s that two reads killed at 30 s each would take


def test_a_child_may_be_given_a_larger_output_cap_than_the_default(monkeypatch):
    monkeypatch.setattr(rread, "OUTPUT_CAP", 1000)
    code = "import sys, time\nsys.stdout.write(('x' * 99 + '\\n') * 30)\nsys.stdout.flush()\ntime.sleep(1)"  # 3000 bytes, then a second of work
    monkeypatch.setattr(rread, "CHILD", python(code))
    default, larger = (
        rread.Child({"op": "x"}, 30),
        rread.Child({"op": "x"}, 30, output_cap=10_000),
    )
    for child in (default, larger):
        child.wait()
    assert default.timed_out  # past the cap of 1000
    assert (
        not larger.timed_out and larger.returncode == 0 and len(larger.buffer) == 3000
    )
    default.close(), larger.close()


@pytest.mark.parametrize("buckets", [1, 2, 7, rread.SERIES_MAX_BUCKETS])
def test_the_thinning_keeps_exactly_the_first_last_lowest_and_highest_point_of_equal_buckets(
    tmp_path, buckets
):
    """Compare the kept points with a NumPy reference: bucket k holds indices ``k*n//B`` to ``(k+1)*n//B`` (review of Q-UI-18)."""
    np = pytest.importorskip("numpy")
    rng = np.random.default_rng(buckets)
    (tmp_path / "out").mkdir()
    for n in sorted(
        {
            2 * buckets,
            2 * buckets + 1,
            2 * buckets + 2,
            3 * buckets + 1,
            10 * buckets + 3,
            4567,
        }
    ):
        values = rng.integers(0, 50, n).astype(
            float
        )  # many ties: the first lowest and highest of a bucket are kept
        (tmp_path / "out" / "log").write_bytes(
            jsonl(*({"step": 3 * i, "loss": v} for i, v in enumerate(values.tolist())))
        )
        found = rread.read_series(str(tmp_path), ["out", "log"], 1, buckets)["loss"][
            "points"
        ]
        if n <= 2 * buckets:
            assert len(found) == n
            continue
        bounds = np.arange(buckets + 1) * n // buckets
        kept = {0, n - 1} | {
            int(lo + f(values[lo:hi]))
            for lo, hi in itertools.pairwise(bounds.tolist())
            for f in (np.argmin, np.argmax)
        }
        assert found == [[3 * i, values[i]] for i in sorted(kept)], (buckets, n)
        assert len(found) <= 2 * buckets + 2


@pytest.mark.parametrize(
    "limits",
    [{"measures": True}, {"buckets": 2.5}, {"measures": "16"}, {"buckets": None}],
)
def test_a_limit_that_is_not_a_whole_number_is_the_callers_fault(
    tmp_path, monkeypatch, limits
):
    child = read_modes(
        tmp_path,
        monkeypatch,
        jsonl(*({"step": i, "loss": 1.0} for i in range(10))),
        "series",
        limits={"series": limits},
        expect_fail=True,
    )
    assert (
        child.returncode != 0
        and "series limits out of range" in child.stderr
        and not child.lines
    )


def test_a_larger_output_cap_still_bounds_what_an_endless_writer_leaves_in_memory(
    monkeypatch,
):
    monkeypatch.setattr(
        rread,
        "CHILD",
        python("import sys\nwhile True: sys.stdout.write('x' * 1000 + '\\n')"),
    )
    child = rread.Child({"op": "x"}, 30, output_cap=300_000)
    child.wait()
    assert child.timed_out and 300_000 < len(child.buffer) <= 300_000 + (
        1 << 16
    )  # one read past the cap, no more
    child.close()


def test_a_mode_that_does_not_exist_is_the_callers_fault_and_ends_the_child_with_an_error(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(rread, "CHILD", REAL)
    request = {
        "op": "files",
        "cap": 4096,
        "as": {"log": "nope"},
        "names": {"log": ["out", "log"]},
        "items": [],
    }
    child = rread.Child(request, 30)
    child.wait()
    assert child.returncode != 0 and "no such read mode" in child.stderr


# ------------------------------------------------------------------------------------------ compose (D-211)

CONFIG = "conf/config.yaml"
KEYS = ["optim.weight_decay", "optim.lr", "seed", "trainer.steps", "note"]


def commit_files(repo, files, message="c"):
    """Commit ``files`` (``{path: text or bytes}``; a path may be a link ``(target,)``) on top of the repository's last commit; return the sha."""
    for path, content in files.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).unlink(missing_ok=True)
        if isinstance(content, tuple):
            (repo / path).symlink_to(content[0])
        else:
            (repo / path).write_bytes(
                content if isinstance(content, bytes) else content.encode()
            )
    for args in (["add", "-A"], ["commit", "-qm", message]):
        subprocess.run(["git", "-C", repo, *args], check=True, capture_output=True, env={**os.environ, **GIT_IDENTITY})  # fmt: skip
    return subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()  # fmt: skip


def conf_repo(tmp_path, decay=("0.0", "1.0e-4")):
    """A repository whose ``conf/config.yaml`` takes its optimizer from a group; one commit per value of ``weight_decay`` in ``decay``. Return ``(repo, [sha, ...])``."""
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True, env={**os.environ, **GIT_IDENTITY})  # fmt: skip
    shas = []
    for value in decay:
        shas.append(commit_files(repo, {
            CONFIG: "defaults:\n  - optim: adamw\n  - _self_\nseed: 0\ntrainer:\n  steps: 1\nnote: ${oc.env:MARK}\n",
            "conf/optim/adamw.yaml": f"lr: 0.001\nweight_decay: {value}\n",
            "conf/optim/sgd.yaml": "lr: 0.1\nweight_decay: 0.5\n",
            "app.py": 'import hydra\n\n\n@hydra.main(config_path="conf", config_name="config", version_base="1.3")\ndef main(cfg):\n    pass\n\n\nmain()\n',
        }))  # fmt: skip
    return repo, shas


def run_compose(
    monkeypatch,
    repo,
    items,
    env=None,
    child_command=None,
    timeout=rread.READ_TIMEOUT_S,
):
    """Run the ``compose`` child (the real one, or ``child_command``) on ``items`` (``(trial, commit, overrides)``) and return it after it ended.

    The default deadline is the product's own upper cap, not its formula for the number of items. A test of two items (a fresh Python child, the
    Hydra import and two compositions) took up to 5.4 s here with four workers on two cores, and once under heavier load it passed the 11 s that the
    formula gives for two items (D-286); a cap of 30 s sits far above both and far below a hung child's unbounded wait. A test about the deadline
    itself passes the formula.
    """
    monkeypatch.setattr(rread, "CHILD", child_command or REAL)
    (repo.parent / "work").mkdir(
        exist_ok=True
    )  # the caller's folder: the child writes the YAML there
    child = rread.Child(
        {"op": "compose", "repo": str(repo), "work": str(repo.parent / "work"), "keys": KEYS, "items": [{"trial": t, "commit": c, "config": CONFIG, "overrides": o} for t, c, o in items]},
        timeout, env=env,
    )  # fmt: skip
    child.wait()
    assert child.returncode == 0, (
        f"timed out: {child.timed_out}; standard error: {child.stderr}"
    )
    return child


def test_compose_reads_each_commits_default_and_the_overrides_seed_and_steps_win(
    tmp_path, monkeypatch
):
    repo, (a, b) = conf_repo(tmp_path)
    child = run_compose(monkeypatch, repo, [("T-1", a, []), ("T-2", b, []), ("T-3", b, ["optim=sgd", "trainer.steps=7", "seed=3"])])  # fmt: skip
    first, second, third = (line["values"] for line in child.lines)
    assert [x["optim.weight_decay"] for x in (first, second, third)] == [0.0, 1e-4, 0.5]
    assert (first["seed"], first["trainer.steps"], first["optim.lr"]) == (0, 1, 0.001)
    assert (third["seed"], third["trainer.steps"], third["optim.lr"]) == (3, 7, 0.1)
    assert [line["trial"] for line in child.lines] == ["T-1", "T-2", "T-3"]


def test_compose_leaves_an_interpolation_as_text_and_runs_no_resolver(
    tmp_path, monkeypatch
):
    repo, (a, _) = conf_repo(tmp_path)
    child = run_compose(
        monkeypatch, repo, [("T-1", a, [])], env={"MARK": "SECRET-VALUE"}
    )
    assert (
        child.lines[0]["values"]["note"] == "${oc.env:MARK}"
        and b"SECRET-VALUE" not in child.buffer
    )


def test_compose_leaves_out_a_key_the_configuration_does_not_hold(
    tmp_path, monkeypatch
):
    repo, (a, _) = conf_repo(tmp_path)
    child = run_compose(monkeypatch, repo, [("T-1", a, ["+extra=1"])])
    assert child.lines == [{"trial": "T-1", "values": {"optim.weight_decay": 0.0, "optim.lr": 0.001, "seed": 0, "trainer.steps": 1, "note": "${oc.env:MARK}"}}]  # fmt: skip


LEAK = "LEAKED-FROM-OUTSIDE"


@pytest.mark.parametrize(
    "how",
    ["group-override", "defaults-relative", "defaults-double-slash", "searchpath"],
)
def test_compose_never_reads_a_file_outside_its_folder_that_hydra_would_follow(
    tmp_path, monkeypatch, how
):
    """Hydra keeps no path inside its config folder (measured, hydra-core 1.3.8): ``..`` in a group override or in a defaults entry, a defaults entry
    ``//abs/path`` and ``hydra.searchpath`` each read a YAML file elsewhere. The audit hook refuses them: the marker file is never read."""
    repo, (a, _) = conf_repo(tmp_path)
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "outside.yaml").write_text(f"weight_decay: {LEAK}\nlr: {LEAK}\n")
    up = (
        "../" * 40 + str(outside).lstrip("/") + "/outside"
    )  # beyond any depth of the child's temporary folder
    overrides = [f"optim={up}"] if how == "group-override" else []
    defaults = {
        "defaults-relative": f"defaults:\n  - {up}@optim\n  - _self_\n",
        "defaults-double-slash": f"defaults:\n  - /{outside}/outside@optim\n  - _self_\n",
        "searchpath": f"hydra:\n  searchpath: [file://{outside}]\ndefaults:\n  - outside@optim\n  - _self_\n",
    }.get(how)  # fmt: skip
    sha = commit_files(repo, {CONFIG: defaults + "seed: 0\n"}) if defaults else a
    # The same case without the hook reads the marker (checked by hand for this commit: see the report of D-211); here the child must not.
    child = run_compose(monkeypatch, repo, [("T-1", sha, overrides), ("T-2", a, [])])
    assert child.lines[0]["error"] == rread.COMPOSE_HYDRA
    assert (
        LEAK.encode() not in child.buffer and "values" in child.lines[1]
    )  # the next trial is still composed


@pytest.mark.parametrize("what", ["link", "large", "alias", "folder", "not-text"])
def test_compose_refuses_a_folder_it_cannot_trust_and_goes_on_with_the_next_commit(
    tmp_path, monkeypatch, what
):
    repo, (a, _) = conf_repo(tmp_path)
    (tmp_path / "target.yaml").write_text("lr: 1\n")
    files = {
        "link": {"conf/optim/adamw.yaml": (str(tmp_path / "target.yaml"),)},
        "large": {"conf/big.yaml": b"#" * ((1 << 20) + 1)},
        "alias": {"conf/optim/adamw.yaml": "lr: &x 1\nweight_decay: *x\n"},
        "not-text": {"conf/optim/adamw.yaml": b"\xff\xfe\x00"},
    }.get(what)  # fmt: skip
    if not files:  # the folder is gone at this commit
        subprocess.run(["git", "-C", repo, "rm", "-rq", "conf"], check=True)
    bad = commit_files(repo, files or {"other.txt": "x"})
    child = run_compose(monkeypatch, repo, [("T-1", bad, []), ("T-2", a, [])])
    expected = {"alias": rread.COMPOSE_YAML}.get(what, rread.COMPOSE_FILES)
    assert child.lines[0] == {"trial": "T-1", "error": expected}
    assert child.lines[1]["values"]["optim.weight_decay"] == 0.0


def test_compose_says_hydra_could_not_for_a_plugin_override_and_a_commit_that_is_not_there(
    tmp_path, monkeypatch
):
    repo, (a, _) = conf_repo(tmp_path)
    child = run_compose(monkeypatch, repo, [("T-1", a, ["hydra/launcher=submitit_local"]), ("T-2", "0" * 40, []), ("T-3", a, [])])  # fmt: skip
    assert [line.get("error") for line in child.lines] == [
        rread.COMPOSE_HYDRA,
        rread.COMPOSE_FILES,
        None,
    ]


@pytest.mark.parametrize("overrides", [[], ["optim=sgd", "seed=3", "trainer.steps=9"]])
def test_compose_shows_the_values_hydra_writes_for_the_same_commit_and_overrides(
    tmp_path, monkeypatch, overrides
):
    """Parity with a real ``@hydra.main`` run at the commit: its ``.hydra/config.yaml`` holds the same values, unresolved."""
    repo, (_, b) = conf_repo(tmp_path)
    app = tmp_path / "app"
    app.mkdir()
    archive = subprocess.run(
        ["git", "-C", repo, "archive", b], check=True, capture_output=True
    ).stdout
    subprocess.run(["tar", "-xf", "-", "-C", app], input=archive, check=True)
    run = subprocess.run([sys.executable, "app.py", *overrides, f"hydra.run.dir={tmp_path / 'run'}"], cwd=app, capture_output=True, text=True, env={**os.environ, "MARK": "x"})  # fmt: skip
    assert run.returncode == 0, run.stderr
    written = yaml.safe_load((tmp_path / "run" / ".hydra" / "config.yaml").read_text())
    child = run_compose(monkeypatch, repo, [("T-1", b, overrides)])
    for key, value in child.lines[0]["values"].items():
        assert value == reduce(
            lambda node, part: node[part], key.split("."), written
        ), key


def test_compose_is_no_oracle_for_the_existence_of_a_file_outside_its_folder(
    tmp_path, monkeypatch
):
    """Hydra only stats an ``optional`` entry: with the hook alone, an existing outside file gave an error and a missing one a skip, so a
    student could learn which files exist on the host. The sources refuse the path by its text, so the answer is one error either way
    (D-211 review, M1). The four forms reach the ``file`` source by an absolute path, by ``..`` and by a group, and the ``pkg`` source of
    Hydra's own folder by ``..``."""
    repo, _ = conf_repo(tmp_path)
    outside = tmp_path / "elsewhere"
    (outside / "grp").mkdir(parents=True)
    for name in ("exists.yaml", "grp/exists.yaml"):
        (outside / name).write_text(f"weight_decay: {LEAK}\n")
    up = "../" * 40 + str(outside).lstrip("/")
    forms = [
        f"optional /{outside}/{{n}}@probe",
        f"optional {up}/{{n}}@probe",
        f"optional {up}/grp@probe: {{n}}",
        f"optional /{outside}/grp@probe: {{n}}",
    ]
    for form in forms:
        shas = [commit_files(repo, {CONFIG: f"defaults:\n  - {form.format(n=name)}\n  - _self_\nseed: 0\n"}, name) for name in ("exists", "absent")]  # fmt: skip
        child = run_compose(
            monkeypatch, repo, [("T-1", shas[0], []), ("T-2", shas[1], [])]
        )
        assert [x.get("error") for x in child.lines[:2]] == [rread.COMPOSE_HYDRA] * 2, (
            form,
            child.lines,
        )
        assert LEAK.encode() not in child.buffer


def test_compose_stages_at_most_500_files_and_empty_ones_count(tmp_path, monkeypatch):
    repo, (a, _) = conf_repo(tmp_path)
    many = commit_files(
        repo, {f"conf/junk/f{i}.yaml": "" for i in range(rread.COMPOSE_FILES_MAX)}
    )  # with the 3 of conf_repo: 503
    child = run_compose(monkeypatch, repo, [("T-1", many, []), ("T-2", a, [])])
    assert (
        child.lines[0] == {"trial": "T-1", "error": rread.COMPOSE_FILES}
        and "values" in child.lines[1]
    )


def test_compose_refuses_a_file_nested_deeper_than_the_cap_without_recursing(
    tmp_path, monkeypatch
):
    repo, _ = conf_repo(tmp_path)
    sha = commit_files(
        repo, {"conf/optim/adamw.yaml": "lr: " + "[" * 50000 + "]" * 50000 + "\n"}
    )
    assert run_compose(monkeypatch, repo, [("T-1", sha, [])]).lines == [
        {"trial": "T-1", "error": rread.COMPOSE_YAML}
    ]


def test_compose_without_hydra_says_so_for_every_trial_and_never_a_traceback(
    tmp_path, monkeypatch
):
    """The live venv lacks Hydra until ``uv sync`` (D-211 review, M3): the child's import of it fails."""
    repo, (a, b) = conf_repo(tmp_path)
    code = "import sys; sys.modules['hydra'] = None; sys.path.insert(0, sys.argv[1]); from autoresearch.rread import main; main()"
    child = run_compose(
        monkeypatch,
        repo,
        [("T-1", a, []), ("T-2", b, [])],
        child_command=[sys.executable, "-I", "-c", code, REAL[-1]],
    )
    assert child.lines == [
        {"trial": t, "error": rread.COMPOSE_NO_HYDRA} for t in ("T-1", "T-2")
    ]


def test_compose_composes_but_never_runs_what_a_hydra_callback_names(
    tmp_path, monkeypatch
):
    """``hydra.callbacks`` are instantiated only when an app runs (D-211 review, L5): the lab's ``compose`` never calls ``os.system``."""
    repo, _ = conf_repo(tmp_path)
    marker = tmp_path / "ran"
    sha = commit_files(repo, {CONFIG: f'defaults:\n  - optim: adamw\n  - _self_\nseed: 0\nhydra:\n  callbacks:\n    x:\n      _target_: os.system\n      command: touch {marker}\n'})  # fmt: skip
    child = run_compose(monkeypatch, repo, [("T-1", sha, [])])
    assert not marker.exists() and (
        child.lines[0].get("values") or child.lines[0].get("error")
    )


def test_compose_with_an_exponential_defaults_tree_ends_at_the_labs_deadline(
    tmp_path, monkeypatch
):
    """Each level names the next twice, with no alias: 2**16 configurations. The child is killed at its deadline (D-211 review, M2)."""
    repo, _ = conf_repo(tmp_path)
    files = {
        CONFIG: "defaults:\n  - l0@a\n  - _self_\nseed: 0\n",
        "conf/l16.yaml": "leaf: 1\n",
    }
    files |= {
        f"conf/l{i}.yaml": f"defaults:\n  - l{i + 1}@x\n  - l{i + 1}@y\n  - _self_\npad: {'z' * 200}\n"
        for i in range(16)
    }
    sha = commit_files(repo, files)
    monkeypatch.setattr(rread, "CHILD", REAL)
    (tmp_path / "work").mkdir()
    started = time.monotonic()
    child = rread.Child({"op": "compose", "repo": str(repo), "work": str(tmp_path / "work"), "keys": ["seed"], "items": [{"trial": "T-1", "commit": sha, "config": CONFIG, "overrides": []}]}, rread.COMPOSE_BASE_S)  # fmt: skip
    child.wait()
    assert (
        time.monotonic() - started < rread.COMPOSE_BASE_S + 5
    )  # the bound on the lab's lock for one item
    assert child.timed_out or child.lines


@pytest.mark.parametrize("where", ["primary", "override"])
def test_compose_never_imports_a_module_a_structured_or_pkg_search_path_names(
    tmp_path, monkeypatch, where
):
    """``structured://<module>`` and ``pkg://<module>`` import the module when Hydra makes the source; the lab's ``hydra.searchpath=[]``
    goes first, so neither the primary file's nor a later override's search path is used. ``this`` prints to standard output on import."""
    repo, (a, _) = conf_repo(tmp_path)
    paths = "[structured://this,pkg://this]"
    sha = (
        commit_files(
            repo,
            {
                CONFIG: f"hydra:\n  searchpath: {paths}\ndefaults:\n  - optim: adamw\n  - _self_\nseed: 0\n"
            },
        )
        if where == "primary"
        else a
    )
    overrides = [f"hydra.searchpath={paths}"] if where == "override" else []
    child = run_compose(monkeypatch, repo, [("T-1", sha, overrides)])
    assert b"Beautiful is better" not in child.buffer
    assert "values" in child.lines[0]  # composed, from the staged folder alone


def test_compose_answers_for_every_trial_of_a_large_report_before_its_deadline(
    tmp_path, monkeypatch
):
    """A report may hold many trials, each at its own commit; about 0.13 s each was measured on two cores (D-211 re-review). The
    deadline must grow with the number of items, or the last trials of an honest report always get ``config_unread``."""
    repo, _ = conf_repo(tmp_path)
    shas = [commit_files(repo, {"conf/optim/adamw.yaml": f"lr: 0.001\nweight_decay: {i}.0\n"}) for i in range(100)]  # fmt: skip
    formula = min(
        rread.READ_TIMEOUT_S, rread.COMPOSE_BASE_S + rread.COMPOSE_ITEM_S * len(shas)
    )  # the lab's deadline, as ``config_findings`` computes it
    child = run_compose(monkeypatch, repo, [(f"T-{i}", s, []) for i, s in enumerate(shas)], timeout=formula)  # fmt: skip
    assert [line["values"]["optim.weight_decay"] for line in child.lines] == [
        float(i) for i in range(100)
    ]


def test_compose_passes_on_the_first_line_of_hydras_message_cut_clean_and_without_the_work_folder(
    tmp_path, monkeypatch
):
    """D-213: ``detail`` is one line of at most ``COMPOSE_DETAIL`` printable characters, never names the folder the lab composed in, and is empty for an error that is not Hydra's own."""
    repo, [a] = conf_repo(tmp_path, decay=("0.0",))
    group = "/".join(
        ["g" * 150] * 3
    )  # a defaults entry that Hydra cannot find, so its message is long
    cut = commit_files(repo, {CONFIG: f"defaults:\n  - {group}\n  - _self_\n"})
    asked = [
        ("T-1", a, ["optim.nope=1"]),
        ("T-2", cut, []),
        ("T-3", a, ["optim=\x07missing"]),
        ("T-4", a, [f"optim.{'x' * 300}=1"]),
    ]
    detail = {
        line["trial"]: line["detail"]
        for line in run_compose(monkeypatch, repo, asked).lines
    }
    assert (
        detail["T-1"] == "Could not override 'optim.nope'."
    )  # the second line, "To append ... use +", is left out
    assert len(detail["T-2"]) == rread.COMPOSE_DETAIL and "g" * 100 in detail["T-2"]
    assert all(d.isprintable() and "\n" not in d for d in detail.values())
    assert (
        detail["T-4"] == ""
    )  # a file name too long is an ``OSError`` that names a file of the lab's Python
    assert str(repo.parent / "work") not in " ".join(detail.values())


def test_compose_detail_never_shows_the_value_of_an_environment_variable(
    tmp_path, monkeypatch
):
    """Review of D-213: Hydra resolves a defaults-list interpolation, so ``${oc.env:PATH}`` in a committed group option puts the
    lab's ``PATH`` (host folders of the owner) into Hydra's first line, which ``submit_trial`` shows to the student when only the
    call's group override selects that option."""
    repo, _ = conf_repo(tmp_path, decay=("0.0",))
    sha = commit_files(
        repo, {"conf/optim/sgd.yaml": "defaults:\n  - sub: ${oc.env:PATH}\nlr: 0.1\n"}
    )
    with_, without = run_compose(
        monkeypatch, repo, [("T-1", sha, ["optim=sgd"]), ("T-2", sha, [])]
    ).lines
    assert (
        with_["error"] == rread.COMPOSE_HYDRA and "values" in without
    )  # gate 3.7 would refuse with this detail
    first = os.environ["PATH"].split(":")[0]
    assert first not in with_["detail"]


def test_compose_flags_a_group_option_it_cannot_find_and_not_a_key_the_config_lacks(
    tmp_path, monkeypatch
):
    """Review of D-213 (L1): a group option may come from the program's own ``ConfigStore`` or a search path the child never reads, so
    ``submit_trial`` must not refuse it; a key the configuration lacks is the error gate 3.7 is for."""
    repo, [a] = conf_repo(tmp_path, decay=("0.0",))
    missing, lacking = run_compose(
        monkeypatch,
        repo,
        [("T-1", a, ["optim=nowhere"]), ("T-2", a, ["optim.momentum=0.9"])],
    ).lines
    assert missing["error"] == rread.COMPOSE_HYDRA and missing["option_missing"] is True
    assert (
        lacking["error"] == rread.COMPOSE_HYDRA and lacking["option_missing"] is False
    )


# ------------------------------------------------------------------------------------------ diff (D-285)


def run_diff(monkeypatch, repo, items, cap):
    """Run the real ``diff`` child on ``items`` (``[base, commit]`` pairs); return its lines."""
    monkeypatch.setattr(rread, "CHILD", REAL)
    child = rread.Child(
        {"op": "diff", "repo": str(repo), "cap": cap, "items": items}, 60
    )
    child.wait()
    assert child.returncode == 0 and not child.timed_out, child.stderr
    return child.lines


def test_diff_answers_each_pair_in_order_and_a_pair_git_cannot_read_does_not_stop_the_next(tmp_path, monkeypatch):  # fmt: skip
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True, env={**os.environ, **GIT_IDENTITY})  # fmt: skip
    a = commit_files(repo, {"m.py": "x = 1\n"})
    b = commit_files(repo, {"m.py": "x = 2\n"})
    lines = run_diff(monkeypatch, repo, [[a, "d" * 40], [a, b], ["e" * 40, b]], 20_000)
    assert [(x["base"], x["commit"]) for x in lines] == [(a, "d" * 40), (a, b), ("e" * 40, b)]  # fmt: skip
    assert lines[0] == {"base": a, "commit": "d" * 40, "error": "RuntimeError"} and lines[2]["error"] == "RuntimeError"  # fmt: skip # the type only: git's message holds a path
    assert "+x = 2" in lines[1]["text"] and "-x = 1" in lines[1]["text"] and "error" not in lines[1]  # fmt: skip


def test_diff_keeps_one_character_more_than_the_cap_and_its_line_fits_the_outputs_worst_case(tmp_path, monkeypatch):  # fmt: skip
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True, env={**os.environ, **GIT_IDENTITY})  # fmt: skip
    a = commit_files(repo, {"m.py": "x = 1\n"})
    cap = 1000
    for text in (
        "B" * 50_000,
        "\U0001d538" * 50_000,
    ):  # ASCII, and a character beyond the BMP (12 bytes in a JSON line)
        b = commit_files(repo, {"m.py": text + "\n"})
        [line] = run_diff(monkeypatch, repo, [[a, b]], cap)
        assert len(line["text"]) == cap + 1
        assert (
            len(json.dumps(line)) <= 12 * (cap + 1) + 300
        )  # the bound the console gives the child's output


def test_a_child_whose_leader_ended_is_alive_while_a_member_of_its_group_runs(tmp_path, monkeypatch):  # fmt: skip
    """A ``diff`` child waits for its git, so a stuck git outlives the group kill that ends the leader (``Child.alive``, D-285)."""
    pidfile = tmp_path / "sleeper"
    monkeypatch.setattr(rread, "CHILD", ["sh", "-c", f"sleep 60 >/dev/null 2>&1 & echo $! > {pidfile}"])  # fmt: skip
    child = rread.Child({"op": "none"}, 30)
    wait_for(lambda: pidfile.exists() and pidfile.read_text().strip(), "the sleeper's pid")  # fmt: skip
    child.proc.wait(timeout=30)  # the leader has ended
    sleeper = int(pidfile.read_text())
    try:
        assert child.proc.poll() == 0 and child.alive()
    finally:
        os.kill(sleeper, signal.SIGKILL)
        try:
            os.waitpid(
                sleeper, 0
            )  # ours if this process adopted it (the suite's subreaper); init's otherwise
        except ChildProcessError:
            pass
    wait_for(lambda: not child.alive(), "the group to be empty")
    child.close()


def test_a_child_whose_pid_went_to_an_unrelated_process_is_not_alive(monkeypatch):
    """After the leader is reaped its pid may be given to another process; the group test would then say "alive" for good (``Child.alive``, D-285).

    The child's group is empty; its ``pid`` is set to that of a sleeper that leads a session of its own, which is what reuse would give.
    """
    monkeypatch.setattr(rread, "CHILD", ["sh", "-c", "exit 0"])
    child = rread.Child({"op": "none"}, 30)
    sleeper = None
    try:
        child.proc.wait(timeout=30)
        assert not child.alive()  # the group is empty
        sleeper = subprocess.Popen(["sleep", "60"], start_new_session=True)
        assert os.killpg(sleeper.pid, 0) is None  # the group test alone says alive
        child.proc.pid = sleeper.pid
        assert not child.alive()
    finally:
        if sleeper is not None:
            sleeper.kill()
            sleeper.wait(timeout=30)
        child.close()
