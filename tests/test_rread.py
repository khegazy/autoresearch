"""Tests of ``autoresearch.rread``: the killable child (R-READ step 6, spec Sec. 9) and its ``files`` operation.

The ``score`` operation and ``stage_evaluator`` are tested with the scorer's fixtures in
``tests/scorer/test_rread_score.py``. ``conftest.py`` points ``rread.CHILD`` at a fake that
only changes ``score``; ``REAL`` is the lab's own child.
"""

from __future__ import annotations

import itertools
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
