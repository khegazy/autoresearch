"""Tests of the scorer's own program (``autoresearch/scorer.py``): R-READ, the safe ``.npy`` parser,
the evaluation of one trial's outputs, and the check of the one result file.

No container is needed: the container side is plain functions on folders. Most tests are
attacks that a trial's code could try on the files it leaves in ``out/``; each must end in
a refusal that names the rule and never the file's content, and must never load a pickle,
follow a link, open a FIFO, or allocate memory the file does not hold. The real container
is exercised by ``tests/site/test_scorer_site.py``.
"""

import hashlib
import io
import json
import os
import pickle
import stat
import struct
import sys
import threading
import time
import zipfile
from pathlib import Path

import numpy as np
import pytest
from autoresearch import scorer
from scorer_helpers import EVALUATOR, forged_npy, npy_bytes, run_with_timeout

# --- R-READ: open_regular and read_file -----------------------------------------------------


def test_reads_a_regular_file_below_nested_folders(tmp_path):
    (tmp_path / "a" / "b").mkdir(parents=True)
    (tmp_path / "a" / "b" / "f.bin").write_bytes(b"hello")
    assert scorer.read_file(tmp_path, ["a", "b", "f.bin"], cap=5) == b"hello"
    with pytest.raises(ValueError, match="larger than 4"):
        scorer.read_file(
            tmp_path, ["a", "b", "f.bin"], cap=4
        )  # size is checked before reading


@pytest.mark.parametrize(
    "names",
    [
        [],
        [""],
        ["."],
        [".."],
        ["a", ".."],
        ["a/b"],
        ["/etc/passwd"],
        ["a\0b"],
        ["x", "", "y"],
    ],
)
def test_bad_names_are_refused_before_anything_opens(tmp_path, names):
    with pytest.raises(ValueError, match="not allowed"):
        scorer.read_file(tmp_path, names, cap=10)


def test_an_absolute_name_is_not_used_in_place_of_the_folder_descriptor(tmp_path):
    # os.open ignores dir_fd for an absolute name (spec Sec. 9, review M1), so it must be refused.
    secret = tmp_path / "secret"
    secret.write_text("owner only")
    (tmp_path / "root").mkdir()
    with pytest.raises(ValueError):
        scorer.read_file(tmp_path / "root", [str(secret)], cap=100)


def test_links_are_refused_not_followed(tmp_path):
    secret = tmp_path / "secret.npy"
    secret.write_bytes(b"owner only")
    out = tmp_path / "out"
    (out / "dir").mkdir(parents=True)
    (out / "dir" / "real").write_bytes(b"x")
    (out / "file_link").symlink_to(secret)
    (out / "dir_link").symlink_to(out / "dir")
    (out / "dangling").symlink_to(tmp_path / "nowhere")
    (out / "relative").symlink_to("../secret.npy")
    for names in (["file_link"], ["dir_link", "real"], ["dangling"], ["relative"]):
        with pytest.raises(ValueError, match="link or of the wrong file type"):
            scorer.read_file(out, names, cap=100)


def test_a_folder_in_place_of_a_file_is_refused(tmp_path):
    (tmp_path / "d").mkdir()
    with pytest.raises(ValueError, match="wrong file type"):
        scorer.read_file(tmp_path, ["d"], cap=100)


def test_a_fifo_is_refused_without_opening_it(tmp_path):
    os.mkfifo(
        tmp_path / "pipe"
    )  # opening a FIFO for reading blocks until a writer appears
    with pytest.raises(ValueError, match="wrong file type"):
        run_with_timeout(scorer.read_file, tmp_path, ["pipe"], 100)


def test_device_and_socket_files_are_refused():
    with pytest.raises(ValueError, match="wrong file type"):
        scorer.read_file("/dev", ["null"], cap=100)  # a character device


def test_a_unix_socket_is_refused(tmp_path):
    import socket

    server = socket.socket(socket.AF_UNIX)
    server.bind(str(tmp_path / "s"))
    try:
        with pytest.raises(ValueError, match="wrong file type"):
            scorer.read_file(tmp_path, ["s"], cap=100)
    finally:
        server.close()


def test_a_hard_link_is_refused(tmp_path):
    (tmp_path / "a").write_bytes(b"x")
    os.link(tmp_path / "a", tmp_path / "b")
    for name in ("a", "b"):
        with pytest.raises(ValueError, match="2 hard links"):
            scorer.read_file(tmp_path, [name], cap=100)
    with pytest.raises(ValueError, match="hard link"):
        scorer.list_tree(tmp_path)


def test_a_file_that_grows_past_its_stated_size_is_caught():
    # /proc files say st_size 0 and then yield more: the size check alone would let this through.
    with pytest.raises(ValueError, match="larger than 10"):
        scorer.read_file("/proc/self", ["status"], cap=10)


def test_the_open_descriptor_keeps_the_file_that_was_checked(tmp_path):
    (tmp_path / "f").write_bytes(b"checked")
    fd = scorer.open_regular(tmp_path, ["f"], cap=100)
    (tmp_path / "f").unlink()
    (tmp_path / "f").symlink_to("/etc/hostname")  # swapped after the check
    try:
        assert os.read(fd, 100) == b"checked"
    finally:
        os.close(fd)


def test_a_reopen_that_yields_another_file_is_refused(tmp_path, monkeypatch):
    (tmp_path / "a").write_bytes(b"a")
    (tmp_path / "b").write_bytes(b"b")
    real = os.open

    def swap(
        path, flags, *args, **kwargs
    ):  # the reopen through /proc finds another file
        if str(path).startswith("/proc/self/fd/"):
            return real(tmp_path / "b", flags)
        return real(path, flags, *args, **kwargs)

    monkeypatch.setattr(scorer.os, "open", swap)
    with pytest.raises(ValueError, match="changed while it was opened"):
        scorer.read_file(tmp_path, ["a"], cap=10)


def test_a_file_swapped_for_a_link_while_it_is_read_is_never_followed(tmp_path):
    """A thread flips ``f`` between a plain file and a link to a secret while many reads run.

    Each read returns the plain content or is refused; it must never return the secret. (A
    reader that opens by path and follows links fails this test within a few iterations.)
    """
    secret = tmp_path / "secret"
    secret.write_bytes(b"SECRET" * 8)
    out = tmp_path / "out"
    out.mkdir()
    stop, flips = threading.Event(), [0]

    def swapper() -> None:
        # Atomic renames: the name always holds a whole plain file or a whole link.
        while not stop.is_set():
            (out / "tmp").symlink_to(secret)
            os.replace(out / "tmp", out / "f")
            (out / "tmp").write_bytes(b"PLAIN" * 8)
            os.replace(out / "tmp", out / "f")
            flips[0] += 2

    thread = threading.Thread(target=swapper, daemon=True)
    thread.start()
    plain = refused = 0
    # Read until the race has clearly happened, not a fixed count: on a slow runner the
    # swapper got only 80 flips in 3000 reads (CI, 16 Dec 2026). 60 s bounds a stuck run.
    deadline = time.monotonic() + 60
    try:
        while (
            not (flips[0] > 100 and plain > 0 and refused > 0)
            and time.monotonic() < deadline
        ):
            try:
                data = scorer.read_file(out, ["f"], cap=100)
            except (
                ValueError,
                OSError,
            ):  # a link, or the name was between the two states
                refused += 1
                continue
            assert data == b"PLAIN" * 8, "the secret behind the link was read"
            plain += 1
    finally:
        stop.set()
        thread.join()
    assert flips[0] > 100 and plain > 0 and refused > 0  # the race really happened


# --- R-READ: list_tree ----------------------------------------------------------------------


def test_list_tree_lists_files_with_sizes_in_sorted_order(tmp_path):
    (tmp_path / ".hydra").mkdir()
    (tmp_path / ".hydra" / "config.yaml").write_bytes(b"abc")
    (tmp_path / "b.npy").write_bytes(b"12")
    (tmp_path / "a.npy").write_bytes(b"")
    listing = scorer.list_tree(tmp_path)
    assert listing == {".hydra/config.yaml": 3, "a.npy": 0, "b.npy": 2}
    assert list(listing) == [
        ".hydra/config.yaml",
        "a.npy",
        "b.npy",
    ]  # sorted, folder by folder


@pytest.mark.parametrize(
    "kind", ["file_link", "dir_link", "dangling", "fifo", "nested_link"]
)
def test_list_tree_refuses_links_and_special_files(tmp_path, kind):
    (tmp_path / "ok").write_bytes(b"x")
    (tmp_path / "sub").mkdir()
    target = tmp_path / "ok"
    make = {
        "file_link": lambda: (tmp_path / "l").symlink_to(target),
        "dir_link": lambda: (tmp_path / "l").symlink_to(tmp_path / "sub"),
        "dangling": lambda: (tmp_path / "l").symlink_to("/refs/case.npy"),
        "fifo": lambda: os.mkfifo(tmp_path / "l"),
        "nested_link": lambda: (tmp_path / "sub" / "l").symlink_to(target),
    }[kind]
    make()
    with pytest.raises(ValueError, match="not a regular file"):
        run_with_timeout(scorer.list_tree, tmp_path)


def test_list_tree_limits_entries_and_depth(tmp_path):
    for i in range(12):
        (tmp_path / f"f{i}").write_bytes(b"")
    assert len(scorer.list_tree(tmp_path, max_entries=12)) == 12
    with pytest.raises(ValueError, match="more than 11 entries"):
        scorer.list_tree(tmp_path, max_entries=11)
    deep = tmp_path / "deep"
    path = deep
    for i in range(9):
        path = path / f"d{i}"
    path.mkdir(parents=True)
    (path / "f").write_bytes(b"")
    with pytest.raises(ValueError, match="deeper than 8"):
        scorer.list_tree(deep)


def test_list_tree_refuses_more_than_10000_entries_as_the_spec_says(tmp_path):
    for i in range(scorer.MAX_ENTRIES + 1):
        (tmp_path / f"{i}").write_bytes(b"")
    with pytest.raises(ValueError, match="more than 10000 entries"):
        scorer.list_tree(tmp_path)


# --- the safe .npy parser -------------------------------------------------------------------


@pytest.mark.parametrize(
    "array",
    [
        np.arange(5.0),
        np.arange(6, dtype=np.float32).reshape(2, 3),
        np.arange(6, dtype=">i4").reshape(3, 2),
        np.array([True, False]),
        np.arange(12.0)
        .reshape(3, 4)
        .T,  # not C-contiguous: np.save writes it Fortran-ordered
        np.array(2.5),  # a scalar
        np.zeros((0, 3)),
        np.arange(8, dtype=np.uint8),
    ],
)
def test_parse_npy_round_trips_plain_arrays_exactly(array):
    parsed = scorer.parse_npy(npy_bytes(array))
    assert parsed.dtype == array.dtype and parsed.shape == array.shape
    assert np.array_equal(parsed, array)
    assert not parsed.flags.writeable


def test_parse_npy_agrees_with_np_load(tmp_path):
    array = np.random.default_rng(0).normal(size=(7, 3))
    np.save(tmp_path / "a.npy", array)
    assert np.array_equal(
        scorer.parse_npy((tmp_path / "a.npy").read_bytes()),
        np.load(tmp_path / "a.npy", allow_pickle=False),
    )


def test_a_pickle_saved_as_npy_is_refused_and_never_run(tmp_path):
    marker = tmp_path / "ran"

    class Bomb:
        def __reduce__(self):
            return (Path(marker).write_text, ("pwned",))

    buffer = io.BytesIO()
    np.save(
        buffer, np.array([Bomb()], dtype=object), allow_pickle=True
    )  # a valid npy of dtype object
    with pytest.raises(ValueError, match="not a plain boolean, integer or float"):
        scorer.parse_npy(buffer.getvalue())
    for raw in (
        pickle.dumps(Bomb()),
        pickle.dumps([1, 2]),
    ):  # a raw pickle under the name
        with pytest.raises(ValueError):
            scorer.parse_npy(raw)
    assert not marker.exists()


def test_an_archive_saved_under_the_npy_name_is_refused():
    buffer = io.BytesIO()
    np.savez(buffer, a=np.arange(3.0))
    with pytest.raises(ValueError):
        scorer.parse_npy(buffer.getvalue())
    bomb = io.BytesIO()
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("a.npy", npy_bytes(np.zeros(10_000)))
    with pytest.raises(ValueError):
        scorer.parse_npy(bomb.getvalue())


def test_a_huge_declared_shape_in_a_tiny_file_is_refused_before_allocating():
    for shape in ((10**12,), (2**40, 2**40), (10**9, 10**9, 10**9)):
        raw = forged_npy(shape, data=b"\0" * 8)
        assert len(raw) < 200
        with pytest.raises(ValueError, match="does not match its declared shape"):
            scorer.parse_npy(raw)


@pytest.mark.parametrize(
    ("shape", "data", "message"),
    [
        ((3,), b"\0" * 16, "does not match"),  # too short
        ((3,), b"\0" * 32, "does not match"),  # trailing bytes
        ((-1,), b"", "shape"),
        ((1,) * 9, b"\0" * 8, "shape"),
    ],
)
def test_the_declared_size_must_equal_the_files_size(shape, data, message):
    with pytest.raises(ValueError, match=message):
        scorer.parse_npy(forged_npy(shape, data))


@pytest.mark.parametrize("value", [np.nan, np.inf, -np.inf])
def test_nan_and_inf_are_refused(value):
    with pytest.raises(ValueError, match="NaN or Inf"):
        scorer.parse_npy(npy_bytes(np.array([1.0, value, 3.0])))
    with pytest.raises(ValueError, match="NaN or Inf"):
        scorer.parse_npy(npy_bytes(np.array([1.0, value], dtype=np.float32)))


@pytest.mark.parametrize(
    "array",
    [
        np.array([1 + 2j]),
        np.array(["ab", "cd"]),
        np.array([b"ab"]),
        np.array(["2020-01-01"], dtype="datetime64[D]"),
        np.zeros(2, dtype=[("a", "<f8"), ("b", "<i4")]),
    ],
)
def test_types_other_than_boolean_integer_and_float_are_refused(array):
    with pytest.raises(ValueError):
        scorer.parse_npy(npy_bytes(array))


def test_unsupported_versions_and_bad_headers_are_refused_not_evaluated(tmp_path):
    marker = tmp_path / "ran"
    evil = (
        "{'descr': '<f8', 'fortran_order': False, 'shape': "
        f"(__import__('pathlib').Path({str(marker)!r}).write_text('x') or 1,), }}"
    )
    body = evil.encode().ljust(118) + b"\n"
    raw = b"\x93NUMPY\x01\x00" + struct.pack("<H", len(body)) + body + b"\0" * 8
    with pytest.raises(ValueError):
        scorer.parse_npy(raw)
    assert not marker.exists()  # the header is read as a literal, never as code
    with pytest.raises(ValueError, match="version"):
        scorer.parse_npy(b"\x93NUMPY\x03\x00" + b"\0" * 20)
    nested = b"(" * 5000
    header = b"{'descr': '<f8', 'fortran_order': False, 'shape': " + nested + b"}"
    header = header.ljust(5120) + b"\n"
    with pytest.raises(
        ValueError, match="bad magic string or header"
    ):  # parser overflow
        scorer.parse_npy(b"\x93NUMPY\x01\x00" + struct.pack("<H", len(header)) + header)
    with pytest.raises(ValueError):
        scorer.parse_npy(
            b"\x93NUMPY\x01\x00\xff\xff" + b"x" * 100
        )  # claims a 65 KB header
    with pytest.raises(ValueError):
        scorer.parse_npy(b"")


def test_a_version_2_header_is_read():
    assert np.array_equal(
        scorer.parse_npy(forged_npy((2,), np.arange(2.0).tobytes(), version=2)),
        [0.0, 1.0],
    )


# --- score_outputs --------------------------------------------------------------------------


@pytest.fixture
def box(tmp_path):
    """Folders of one scorer run: ``in_``, ``eval_`` (holding ``ev.py``) and ``result``."""
    folders = {n: tmp_path / n for n in ("in_", "eval_", "result", "refs")}
    for folder in folders.values():
        folder.mkdir()
    (folders["eval_"] / "ev.py").write_text(EVALUATOR)
    return folders


def request(files=("pred.npy",), max_bytes=1000, seed=3, fmt="npy"):
    return {
        "trial_id": "T-000001", "version": "v1", "case_set": None, "evaluator": "ev.py",
        "trial": {"seed": seed, "outputs": {"format": fmt, "files": list(files), "max_bytes": max_bytes}},
    }  # fmt: skip


def score(box, req=None, refs=False):
    return scorer.score_outputs(
        req or request(), in_dir=box["in_"], eval_dir=box["eval_"],
        refs_dir=box["refs"] if refs else None, result_dir=box["result"],
    )  # fmt: skip


def test_scores_an_output_and_writes_exactly_one_result_file(box):
    prediction = np.array([0.0, 1.0, 2.0, 4.0])
    (box["in_"] / "pred.npy").write_bytes(npy_bytes(prediction))
    result = score(box)
    # Hand computation: errors are (0, 0, 0, 1), so the mean squared error is 1/4.
    assert result["cases"] == {"c": {"mse": 0.25}} and result["status"] == "ok"
    assert result["outputs"] == {
        "pred.npy": hashlib.sha256((box["in_"] / "pred.npy").read_bytes()).hexdigest()
    }
    assert [p.name for p in box["result"].iterdir()] == ["result.json"]
    written = box["result"] / "result.json"
    assert stat.S_IMODE(written.stat().st_mode) == 0o600
    assert json.loads(written.read_text()) == result
    assert scorer.validate_result(box["result"], "T-000001", "v1", None) == result
    with pytest.raises(FileExistsError):  # one file, written once
        score(box)


def test_the_evaluator_gets_the_trial_record_and_refs_only_when_given(box):
    (box["in_"] / "pred.npy").write_bytes(npy_bytes(np.arange(4.0)))
    assert score(box, refs=True)["checks"] == {"refs": 1.0}
    (box["result"] / "result.json").unlink()
    assert score(box)["checks"] == {"refs": 0.0}


def test_several_files_matching_one_pattern_are_all_read_and_hashed(box):
    ok = npy_bytes(np.arange(4.0))
    (box["in_"] / "p_1.npy").write_bytes(ok)
    (box["in_"] / "p_2.npy").write_bytes(ok)
    (box["in_"] / "train_log.jsonl").write_text(
        "{}\n"
    )  # not named by the template: ignored
    result = score(box, request(files=["p_*.npy"]))
    # Both files were read (two hashes); the test evaluator takes exactly one array.
    assert sorted(result["outputs"]) == ["p_1.npy", "p_2.npy"]
    assert result["status"] == "invalid" and "expected 1" in result["invalid_reason"]


def good(box):
    (box["in_"] / "pred.npy").write_bytes(npy_bytes(np.arange(4.0)))


def attack_pickle(box):
    buffer = io.BytesIO()
    np.save(buffer, np.array([{"a": 1}], dtype=object), allow_pickle=True)
    (box["in_"] / "pred.npy").write_bytes(buffer.getvalue())


def attack_archive(box):
    np.savez(box["in_"] / "pred.npy.npz", a=np.arange(4.0))
    (box["in_"] / "pred.npy.npz").rename(box["in_"] / "pred.npy")


def attack_huge_shape(box):
    (box["in_"] / "pred.npy").write_bytes(forged_npy((10**12,), b"\0" * 8))


def attack_nan(box):
    (box["in_"] / "pred.npy").write_bytes(npy_bytes(np.array([0.0, np.nan, 2.0, 3.0])))


def attack_wrong_shape(box):
    (box["in_"] / "pred.npy").write_bytes(npy_bytes(np.arange(5.0)))


def attack_wrong_dtype(box):
    (box["in_"] / "pred.npy").write_bytes(npy_bytes(np.array(["a", "b", "c", "d"])))


def attack_link_to_refs(box):
    (box["refs"] / "case.npy").write_bytes(
        npy_bytes(np.arange(4.0))
    )  # the hidden reference
    (box["in_"] / "pred.npy").symlink_to(box["refs"] / "case.npy")


def attack_link_elsewhere_in_out(box):
    good(box)
    (box["in_"] / "wandb").mkdir()
    (box["in_"] / "wandb" / "latest-run").symlink_to("/refs")


def attack_fifo(box):
    good(box)
    os.mkfifo(box["in_"] / "pipe")


def attack_hard_link(box):
    good(box)
    os.link(box["in_"] / "pred.npy", box["in_"] / "second.bin")


def attack_too_many_files(box):
    good(box)
    for i in range(scorer.MAX_ENTRIES):
        (box["in_"] / f"junk{i}").write_bytes(b"")


def attack_over_max_bytes(box):
    (box["in_"] / "pred.npy").write_bytes(
        npy_bytes(np.zeros(200))
    )  # 1.7 kB, limit is 1000


def attack_split_over_max_bytes(box):
    good(
        box
    )  # the prediction is small, but a second file pushes the folder over the limit
    (box["in_"] / "ballast.bin").write_bytes(b"x" * 1000)


def attack_missing(box):
    (box["in_"] / "other.npy").write_bytes(npy_bytes(np.arange(4.0)))


def attack_odd_name(box):
    (box["in_"] / "pred.npy").write_bytes(npy_bytes(np.arange(4.0)))
    (box["in_"] / "p$(id).npy").write_bytes(npy_bytes(np.arange(4.0)))


ATTACKS = [
    (attack_pickle, "plain boolean"), (attack_archive, "bad magic string"), (attack_huge_shape, "declared shape"),
    (attack_nan, "NaN or Inf"), (attack_wrong_shape, "is not (4,)"), (attack_wrong_dtype, "plain boolean"),
    (attack_link_to_refs, "not a regular file"), (attack_link_elsewhere_in_out, "not a regular file"),
    (attack_fifo, "not a regular file"), (attack_hard_link, "hard link"),
    (attack_too_many_files, "more than 10000 entries"), (attack_over_max_bytes, "more than 1000 bytes"),
    (attack_split_over_max_bytes, "more than 1000 bytes"), (attack_missing, "no output file matches"),
    (attack_odd_name, "not allowed"),
]  # fmt: skip


@pytest.mark.parametrize(
    ("attack", "reason"), ATTACKS, ids=[a.__name__ for a, _ in ATTACKS]
)
def test_a_malicious_output_makes_the_trial_invalid_with_a_reason_and_no_scores(
    box, attack, reason
):
    attack(box)
    req = request(files=["pred.npy"] if attack is not attack_odd_name else ["p*.npy"])
    result = run_with_timeout(score, box, req)
    assert result["status"] == "invalid" and reason in result["invalid_reason"]
    assert result["cases"] == {} and result["checks"] == {}
    assert (
        len(result["invalid_reason"]) <= 200 and result["invalid_reason"].isprintable()
    )
    assert scorer.validate_result(box["result"], "T-000001", "v1", None) == result


def test_the_reference_behind_a_link_is_never_read(box, monkeypatch):
    attack_link_to_refs(box)
    reads = []
    real = scorer.read_file
    monkeypatch.setattr(
        scorer, "read_file", lambda *a, **k: (reads.append(a), real(*a, **k))[1]
    )
    assert score(box)["status"] == "invalid"
    assert reads == []  # the listing refused the link before any file was read


def test_an_evaluator_bug_is_a_crash_not_an_invalid_trial(box):
    good(box)
    with pytest.raises(RuntimeError, match="an evaluator bug"):
        score(box, request(seed=99))
    assert (
        list(box["result"].iterdir()) == []
    )  # no result: the lab counts a scorer error


def test_only_npy_is_read_in_phase_1():
    assert set(scorer.PARSERS) == {
        "npy"
    }  # safetensors and hdf5 are refused by score_trial


def test_the_file_content_never_travels_in_the_reason(box):
    (box["in_"] / "pred.npy").write_bytes(b"SECRET-CONTENT" * 10)
    reason = score(box)["invalid_reason"]
    assert "SECRET" not in reason


# --- validate_result ------------------------------------------------------------------------


def valid_result(**changes):
    result = {
        "trial": "T-000001", "evaluator_version": "v1", "case_set": None, "status": "ok",
        "invalid_reason": None, "cases": {"c": {"m": 1.5, "n": 2}}, "checks": {"k": 0.5},
        "outputs": {"pred.npy": "a" * 64},
    }  # fmt: skip
    return {**result, **changes}


def write_result(folder, result=None, text=None):
    (folder / "result.json").write_text(
        text if text is not None else json.dumps(result)
    )
    return folder


def validated(folder):
    return scorer.validate_result(folder, "T-000001", "v1", None)


def test_a_valid_result_is_returned_with_floats(tmp_path):
    result = validated(write_result(tmp_path, valid_result()))
    assert (
        result["cases"] == {"c": {"m": 1.5, "n": 2.0}}
        and type(result["cases"]["c"]["n"]) is float
    )


def test_an_invalid_result_is_valid_if_it_has_a_reason_and_no_scores(tmp_path):
    folder = write_result(
        tmp_path,
        valid_result(status="invalid", invalid_reason="bad shape", cases={}, checks={}),
    )
    assert validated(folder)["status"] == "invalid"


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"trial": "T-000002"}, "another trial"),
        (
            {"evaluator_version": "v0"},
            "another evaluator_version",
        ),  # the lie about the version
        ({"case_set": "other"}, "another case_set"),
        ({"status": "failed"}, "bad status"),
        ({"status": "ok", "invalid_reason": "x"}, "bad status"),
        (
            {"status": "invalid", "invalid_reason": None, "cases": {}, "checks": {}},
            "bad status",
        ),
        (
            {"status": "invalid", "invalid_reason": "café", "cases": {}, "checks": {}},
            "bad status",
        ),
        (
            {
                "status": "invalid",
                "invalid_reason": "x" * 201,
                "cases": {},
                "checks": {},
            },
            "bad status",
        ),
        ({"status": "invalid", "invalid_reason": "x"}, "an ok result needs cases"),
        ({"cases": {}}, "an ok result needs cases"),
        ({"cases": []}, "must be objects"),
        ({"cases": {"c d": {"m": 1.0}}}, "plain name"),
        ({"cases": {"c": {}}}, "plain name"),
        ({"cases": {"c": {"m": "1.0"}}}, "finite number"),
        ({"cases": {"c": {"m": True}}}, "finite number"),
        ({"cases": {"c": {"m": float("inf")}}}, "Infinity"),
        ({"cases": {"c": {"m x": 1.0}}}, "plain name"),
        ({"checks": {"k": None}}, "finite number"),
        ({"outputs": {"p.npy": "short"}}, "SHA-256"),
        ({"outputs": {"p q.npy": "a" * 64}}, "SHA-256"),
        ({"extra": 1}, "keys"),
    ],
)
def test_a_result_that_lies_or_is_malformed_is_refused(tmp_path, changes, message):
    with pytest.raises(ValueError, match=message):
        validated(write_result(tmp_path, valid_result(**changes)))


@pytest.mark.parametrize(
    "text",
    [
        "",
        "{",
        "[]",
        "null",
        '{"trial": NaN}',
        '{"a": Infinity}',
        '{"a": 1, "a": 2}',
        "\xff",
        "1e999",
    ],
)
def test_a_result_that_is_not_plain_json_is_refused(tmp_path, text):
    with pytest.raises(ValueError):
        validated(write_result(tmp_path, text=text))


def test_nan_in_a_score_is_refused_even_when_the_rest_is_valid(tmp_path):
    text = json.dumps(valid_result()).replace("1.5", "NaN")
    with pytest.raises(ValueError, match="NaN"):
        validated(write_result(tmp_path, text=text))


def test_a_number_that_overflows_to_infinity_is_refused(tmp_path):
    text = json.dumps(valid_result()).replace("1.5", "1e999")
    with pytest.raises(ValueError, match="finite number"):
        validated(write_result(tmp_path, text=text))


def test_a_missing_key_is_refused(tmp_path):
    result = valid_result()
    del result["checks"]
    with pytest.raises(ValueError, match="keys"):
        validated(write_result(tmp_path, result))


def test_the_result_folder_must_hold_exactly_one_file(tmp_path):
    with pytest.raises(ValueError, match="exactly one file"):
        validated(tmp_path)  # none
    write_result(tmp_path, valid_result())
    (tmp_path / "second").write_text("x")
    with pytest.raises(ValueError, match="exactly one file"):
        validated(tmp_path)


def test_the_result_file_may_not_be_a_link_a_fifo_or_huge(tmp_path):
    other = tmp_path / "other.json"
    other.write_text(json.dumps(valid_result()))
    folder = tmp_path / "r"
    folder.mkdir()
    (folder / "result.json").symlink_to(other)
    with pytest.raises(ValueError, match="not a regular file"):
        validated(folder)
    (folder / "result.json").unlink()
    os.mkfifo(folder / "result.json")
    with pytest.raises(ValueError, match="not a regular file"):
        run_with_timeout(validated, folder)
    (folder / "result.json").unlink()
    (folder / "result.json").write_text(" " * (scorer.RESULT_CAP + 1))
    with pytest.raises(ValueError, match="larger than"):
        validated(folder)


# --- the program as the container runs it ---------------------------------------------------


def test_the_request_can_arrive_on_standard_input_in_a_fresh_process(tmp_path):
    """A fresh Python process reads the request from standard input and writes the result."""
    import subprocess

    (tmp_path / "eval").mkdir()
    (tmp_path / "eval" / "ev.py").write_text(EVALUATOR)
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "pred.npy").write_bytes(npy_bytes(np.arange(4.0)))
    (tmp_path / "result").mkdir()
    driver = (
        "import json, sys; from autoresearch import scorer;"
        f"scorer.score_outputs(json.load(sys.stdin), in_dir={str(tmp_path / 'in')!r},"
        f"eval_dir={str(tmp_path / 'eval')!r}, result_dir={str(tmp_path / 'result')!r})"
    )
    done = subprocess.run(
        [sys.executable, "-c", driver], input=json.dumps(request()), text=True, capture_output=True,
        env={"PYTHONPATH": str(Path(scorer.__file__).parents[1])},
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
    assert validated(tmp_path / "result")["cases"] == {"c": {"mse": 0.0}}


def test_the_program_file_imports_only_the_standard_library_and_numpy():
    import ast

    tree = ast.parse(Path(scorer.__file__).read_text())
    modules = {
        (node.module if isinstance(node, ast.ImportFrom) else a.name).split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom)
        for a in (node.names if isinstance(node, ast.Import) else [node])
    }
    assert modules <= set(sys.stdlib_module_names) | {"numpy"}, modules
