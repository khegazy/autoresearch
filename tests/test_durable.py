"""JsonlLog follows the JSONL rule of interface spec Section 9."""

from __future__ import annotations

import json
import os
import stat
import threading

import pytest
from autoresearch.durable import JsonlLog, read_settled, tail_jsonl
from autoresearch.trial import write_durable


def test_records_are_one_fsynced_line_each_with_a_rising_seq(tmp_path, monkeypatch):
    synced = []
    real_fsync = os.fsync
    monkeypatch.setattr(os, "fsync", lambda fd: synced.append(fd) or real_fsync(fd))
    log = JsonlLog(tmp_path / "state" / "proxy" / "requests.jsonl")
    assert [log.append({"a": i}) for i in range(3)] == [1, 2, 3]
    log.close()
    lines = (tmp_path / "state" / "proxy" / "requests.jsonl").read_text().splitlines()
    assert [json.loads(line) for line in lines] == [
        {"seq": i + 1, "a": i} for i in range(3)
    ]
    assert len(synced) == 3


def test_file_and_folder_are_private(tmp_path):
    log = JsonlLog(tmp_path / "a" / "log.jsonl")
    log.close()
    assert stat.S_IMODE((tmp_path / "a").stat().st_mode) == 0o700
    assert stat.S_IMODE((tmp_path / "a" / "log.jsonl").stat().st_mode) == 0o600


def test_the_file_is_opened_for_append(tmp_path):
    log = JsonlLog(tmp_path / "log.jsonl")
    import fcntl

    assert fcntl.fcntl(log._fd, fcntl.F_GETFL) & os.O_APPEND
    log.close()


def test_seq_continues_after_a_restart(tmp_path):
    path = tmp_path / "log.jsonl"
    first = JsonlLog(path)
    first.append({"x": 1})
    first.append({"x": 2})
    first.close()
    second = JsonlLog(path)
    assert second.seq == 2 and second.append({"x": 3}) == 3
    second.close()


def test_an_incomplete_last_line_is_cut_off_and_logged(tmp_path, caplog):
    path = tmp_path / "log.jsonl"
    path.write_bytes(b'{"seq":1,"a":1}\n{"seq":2,"a":2}\n{"seq":3,"a":')
    with caplog.at_level("ERROR"):
        log = JsonlLog(path)
    assert "cut off 13 bytes" in caplog.text
    assert path.read_bytes() == b'{"seq":1,"a":1}\n{"seq":2,"a":2}\n'
    assert log.append({"a": 3}) == 3
    log.close()
    assert [json.loads(x)["seq"] for x in path.read_text().splitlines()] == [1, 2, 3]


def test_a_file_that_is_all_one_incomplete_line_is_emptied(tmp_path):
    path = tmp_path / "log.jsonl"
    path.write_bytes(b'{"seq":1')
    log = JsonlLog(path)
    assert log.seq == 0 and path.read_bytes() == b""
    log.close()


def test_a_corrupt_last_line_stops_the_start(tmp_path):
    path = tmp_path / "log.jsonl"
    path.write_bytes(b'{"seq":1}\nnot json\n')
    with pytest.raises(ValueError, match="no valid seq"):
        JsonlLog(path)
    path.write_bytes(b'{"seq":1}\n{"other":1}\n')
    with pytest.raises(ValueError, match="no valid seq"):
        JsonlLog(path)


def test_a_seq_key_is_refused(tmp_path):
    log = JsonlLog(tmp_path / "log.jsonl")
    with pytest.raises(ValueError, match="seq"):
        log.append({"seq": 9})
    log.close()


def test_lines_from_many_threads_do_not_interleave(tmp_path):
    path = tmp_path / "log.jsonl"
    log = JsonlLog(path)
    threads = [
        threading.Thread(
            target=lambda n=n: [
                log.append({"n": n, "pad": "x" * 500}) for _ in range(20)
            ]
        )
        for n in range(8)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    log.close()
    records = [json.loads(line) for line in path.read_text().splitlines()]
    assert sorted(r["seq"] for r in records) == list(range(1, 161))


def test_read_jsonl_reads_what_the_log_wrote_and_skips_an_unfinished_last_line(
    tmp_path, caplog
):
    from autoresearch.durable import read_jsonl

    path = tmp_path / "log.jsonl"
    assert read_jsonl(path) == []  # a missing log is an empty one
    log = JsonlLog(path)
    log.append({"a": 1})
    log.append({"a": 2})
    log.close()
    assert read_jsonl(path) == [{"seq": 1, "a": 1}, {"seq": 2, "a": 2}]
    with path.open("ab") as f:
        f.write(b'{"seq":3,"a":')
    with caplog.at_level("ERROR"):
        assert [r["a"] for r in read_jsonl(path)] == [1, 2]
    assert "incomplete last line" in caplog.text


@pytest.mark.parametrize("bad", [b"not json\n", b"[1, 2]\n", b'"text"\n', b"\n"])
def test_read_jsonl_fails_loudly_on_a_complete_bad_line(tmp_path, bad):
    from autoresearch.durable import read_jsonl

    path = tmp_path / "log.jsonl"
    path.write_bytes(b'{"seq":1}\n' + bad)
    with pytest.raises(ValueError, match="line 2"):
        read_jsonl(path)


def test_an_append_after_close_is_refused_and_never_reaches_another_file(tmp_path):
    """``serve`` closes its journals while command and tool threads may still run (issue
    ``control_races_at_cold_start_and_shutdown``, item 3). The descriptor's number is reused by
    the next ``open``, so a late append must be refused, not written there (found by the
    adversarial check of 15 Dec 2026)."""
    log = JsonlLog(tmp_path / "events.jsonl")
    log.append({"type": "a"})
    log.close()
    other = os.open(tmp_path / "other.txt", os.O_RDWR | os.O_CREAT, 0o600)  # takes the freed number  # fmt: skip
    try:
        with pytest.raises(OSError, match="closed"):
            log.append({"type": "late"})
        assert os.fstat(other).st_size == 0
    finally:
        os.close(other)
    assert (tmp_path / "events.jsonl").read_text().count("\n") == 1
    log.close()  # a second close is harmless


def test_tail_jsonl_reads_only_the_end_and_skips_what_is_not_an_object(tmp_path):
    path = tmp_path / "t.jsonl"
    path.write_bytes(b'{"a": 1}\n{"b": 2}\n\xff\xfe\n[3]\n{"c": 3}\n{"d"')
    assert tail_jsonl(path, 10_000) == [{"a": 1}, {"b": 2}, {"c": 3}]
    assert tail_jsonl(path, 15) == [{"c": 3}]  # the line the cut falls in is dropped
    with pytest.raises(OSError):
        tail_jsonl(tmp_path / "missing", 10)


@pytest.mark.parametrize("kind", ["fifo", "link"])
def test_tail_jsonl_refuses_a_fifo_or_a_link_and_never_blocks(tmp_path, kind):
    """A postdoc can replace its transcript: a FIFO would block the lab's lock holder, a link would read elsewhere."""
    path = tmp_path / "t.jsonl"
    if kind == "fifo":
        os.mkfifo(path)
    else:
        (tmp_path / "real.jsonl").write_text('{"a": 1}\n')
        path.symlink_to(tmp_path / "real.jsonl")
    with pytest.raises(OSError):
        tail_jsonl(path, 1024)


def test_read_settled_keeps_a_file_that_has_settled_and_never_serves_a_stale_one(
    tmp_path,
):
    path, cache, reads = tmp_path / "f.json", {}, []

    def read():
        reads.append(1)
        return json.loads(path.read_text())

    def age():  # the file's time stamps are well past SETTLE_S
        os.utime(path, ns=(10**18, 10**18))

    write_durable(path, '{"v": 1}')
    assert (
        read_settled(cache, "k", path, read) == {"v": 1} and not cache
    )  # changed just now: not kept
    age()
    assert (
        read_settled(cache, "k", path, read) == {"v": 1} and len(reads) == 2 and cache
    )  # kept now
    got = read_settled(cache, "k", path, read)
    got["v"] = 99  # a caller may change what it got
    assert (
        read_settled(cache, "k", path, read) == {"v": 1} and len(reads) == 2
    )  # no read: one stat
    write_durable(path, '{"v": 2}')  # a rename: another inode, a new time
    assert read_settled(cache, "k", path, read) == {"v": 2} and len(reads) == 3
    age()
    write_durable(
        path, '{"v": 3}'
    )  # the same size as the kept one, a new time: still seen
    assert read_settled(cache, "k", path, read) == {"v": 3}
    with pytest.raises(FileNotFoundError):
        read_settled(cache, "gone", tmp_path / "gone", read)


def test_read_settled_sees_a_file_made_in_a_settled_folder(tmp_path):
    cache = {}
    names = lambda: sorted(p.name for p in tmp_path.iterdir())  # noqa: E731
    os.utime(tmp_path, ns=(10**18, 10**18))
    assert read_settled(cache, "d", tmp_path, names) == [] and cache
    write_durable(tmp_path / "a.json", "{}")  # the folder's time moves with the rename
    assert read_settled(cache, "d", tmp_path, names) == ["a.json"]


def test_read_settled_sees_a_new_modified_time_alone(tmp_path):
    """The same inode and the same size: only the modified time tells (an edit in place that touches the file)."""
    path, cache = tmp_path / "f.txt", {}
    path.write_text("aaaa")
    os.utime(path, ns=(10**18, 10**18))
    assert read_settled(cache, "k", path, path.read_text) == "aaaa" and cache
    inode = path.stat().st_ino
    path.write_text("bbbb")  # in place: the same inode and size
    os.utime(path, ns=(10**18 + 10**9, 10**18 + 10**9))
    assert (
        path.stat().st_ino == inode
        and read_settled(cache, "k", path, path.read_text) == "bbbb"
    )
