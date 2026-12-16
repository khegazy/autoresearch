"""The scorer's own program: read a trial's outputs safely and score them (interface spec Sec. 4.1, 9).

Research-grade code on a security boundary. This one file, Python standard library and NumPy
only, plays two roles:

1. **Inside the scorer container** (mounted read-only as ``/opt/lab/scorer.py``, run as
   ``<python> -I -B /opt/lab/scorer.py`` with the request on standard input):
   :func:`score_outputs` lists ``/in`` and reads every file under the safe-read rule R-READ
   (steps 1 to 5 of Sec. 9, :func:`open_regular`, :func:`read_file`, :func:`list_tree`),
   parses ``.npy`` files without ``np.load`` (:func:`parse_npy`), calls the project's
   evaluator, and writes exactly one file, ``/result/result.json``.
2. **On the login node** (``autoresearch.scoring``): :func:`validate_result` checks that one
   file, and :func:`open_regular` is the one safe-open used by ``autoresearch.git_fetch``.

It never imports agent code: the only code it loads is the evaluator, copied from the
lab's own pinned commit into ``/eval``. The evaluator is a Python file with one function::

    evaluate(arrays: dict[str, numpy.ndarray], trial: dict, refs: pathlib.Path | None) -> dict

``arrays`` maps each output file's name (below ``/in``) to its array, ``trial`` is the trial's
``inputs.json`` (written by the lab, so the problem and seed come from the lab's record, never
from a file the trial wrote), ``refs`` is the folder of hidden references (hidden kinds only,
else ``None``). It returns ``{"cases": {case: {measure: float}}, "checks": {measure: float}}``
and raises :class:`ValueError` for an output that is wrong (shape, dtype, units); any other
exception is a scorer error, not an invalid trial.
"""

from __future__ import annotations

import errno
import fnmatch
import hashlib
import importlib.util
import io
import json
import math
import os
import re
import stat
import sys
from pathlib import Path

import numpy as np

# Where the scorer container sees its mounts (interface spec Sec. 1.3, "Scorer").
IN, EVAL, REFS, RESULT, SCORER = (
    "/in", "/eval", "/refs", "/result", "/opt/lab/scorer.py",
)  # fmt: skip
# Listing limits of R-READ step 5 (spec Sec. 9): at most this many entries and folder depth.
MAX_ENTRIES, MAX_DEPTH = 10_000, 8
RESULT_CAP = 1 << 20  # the result file is at most 1 MiB
DEFAULT_MAX_BYTES = 1 << 31  # spec Sec. 2.3: ``outputs.max_bytes`` defaults to 2 GiB
MAX_NDIM = 8
# What a trial can cause in its own out/ (a file or folder made unreadable, removed or replaced
# during the walk); any other errno (EIO, ...) stays a scorer error. ``trial.py`` keeps a copy
# (``TRIAL_FAULT_ERRNOS``, for the supervisor's check of ``out/``): this file is mounted alone
# and cannot import it, so ``tests/test_trial.py`` asserts the two are equal.
TRIAL_FAULT_ERRNOS = frozenset(
    {errno.EACCES, errno.EPERM, errno.ENOENT, errno.ELOOP, errno.ENOTDIR}
)
RESULT_KEYS = {
    "trial", "evaluator_version", "case_set", "status", "invalid_reason", "cases",
    "checks", "outputs",
}  # fmt: skip
_OUTPUT_NAME = re.compile(r"[A-Za-z0-9._+/-]{1,200}")  # an output file's name below /in
_LABEL = re.compile(r"[A-Za-z0-9._-]{1,64}")  # a case or measure name
_REASON = re.compile(r"[\x20-\x7e]{0,200}")  # printable ASCII: never raw file content


def open_regular(root: Path | str, names: list[str], cap: int) -> int:
    """Open a regular file below ``root`` for reading without following any link (R-READ 1 to 4).

    Ref: interface specification Sec. 9 (R-READ), steps 1 to 4. Every name is opened with
    ``O_PATH | O_NOFOLLOW`` below its parent's descriptor and checked with ``fstat``, so a
    link opens as itself and is refused, and a FIFO or device is refused before anything
    opens it for reading (no driver's ``open`` runs). The file is then reopened through
    ``/proc/self/fd`` and must be the same device and inode, still regular, of at most
    ``cap`` bytes. A file with more than one hard link is refused too (the spec lists only
    symbolic links; a hard link is the one kind ``O_NOFOLLOW`` cannot see, and no trial
    makes one).

    Parameters
    ----------
    root : pathlib.Path or str
        Trusted folder; the only name not checked for being a link.
    names : list of str
        Path below ``root``, one name per element; none empty, ``.``, ``..``, or holding
        ``/`` or NUL (so an absolute name, which ``os.open`` would use instead of the
        folder descriptor, is refused).
    cap : int
        Largest size in bytes accepted.

    Returns
    -------
    int
        A read-only, non-blocking descriptor; the caller closes it.

    Raises
    ------
    ValueError
        If a name is not allowed, a link or non-regular file is met, the file has several
        hard links, changed identity while it was opened, or is larger than ``cap``.
    OSError
        If a name does not exist or cannot be opened.
    """
    if not names or any(n in ("", ".", "..") or "/" in n or "\0" in n for n in names):
        raise ValueError(f"path names not allowed: {[ascii(n) for n in names]}")
    fds: list[int] = []
    try:
        fds.append(os.open(root, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC))
        for i, name in enumerate(names):
            fds.append(
                os.open(name, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fds[-1])
            )
            info = os.fstat(fds[-1])
            if not (stat.S_ISDIR if i < len(names) - 1 else stat.S_ISREG)(info.st_mode):
                raise ValueError(f"{name!a} is a link or of the wrong file type")
        if info.st_nlink != 1:
            raise ValueError(f"{names[-1]!a} has {info.st_nlink} hard links")
        fd = os.open(
            f"/proc/self/fd/{fds[-1]}", os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC
        )
    finally:
        for f in fds:
            os.close(f)
    try:
        again = os.fstat(fd)
        if (again.st_dev, again.st_ino) != (
            info.st_dev,
            info.st_ino,
        ) or not stat.S_ISREG(again.st_mode):
            raise ValueError(f"{names[-1]!a} changed while it was opened")
        if again.st_size > cap:
            raise ValueError(f"{names[-1]!a} is larger than {cap} bytes")
    except BaseException:
        os.close(fd)
        raise
    return fd


def read_file(root: Path | str, names: list[str], cap: int) -> bytes:
    """Return the content of a file opened by :func:`open_regular`, reading at most ``cap`` bytes.

    Raises
    ------
    ValueError
        As :func:`open_regular`, and if the file grew or shrank while it was read.
    """
    fd = open_regular(root, names, cap)
    try:
        size, data = os.fstat(fd).st_size, bytearray()
        while chunk := os.read(fd, 1 << 20):
            data += chunk
            if len(data) > cap:  # grew after the size check
                raise ValueError(f"{names[-1]!a} is larger than {cap} bytes")
        if len(data) != size:
            raise ValueError(f"{names[-1]!a} changed while it was read")
    finally:
        os.close(fd)
    return bytes(data)


def list_tree(
    root: Path | str, max_entries: int = MAX_ENTRIES, max_depth: int = MAX_DEPTH
) -> dict[str, int]:
    """List every regular file below ``root`` as ``{relative path: size in bytes}`` (R-READ 5).

    Ref: interface specification Sec. 9, step 5. Folders are opened with ``O_NOFOLLOW``
    and listed through their descriptor (``os.scandir(fd)``), so no link is followed; names
    are visited in sorted order, so the result and any error are deterministic.

    Parameters
    ----------
    root : pathlib.Path or str
        Trusted folder to list.
    max_entries, max_depth : int
        At most this many entries (files and folders) and this folder depth.

    Returns
    -------
    dict of str to int
        Path below ``root`` (``/`` separated) to size.

    Raises
    ------
    ValueError
        If a link, FIFO, socket or device is found, a file has several hard links, or a
        limit is exceeded.
    """
    found: dict[str, int] = {}
    seen = 0

    def walk(fd: int, prefix: str, depth: int) -> None:
        nonlocal seen
        with os.scandir(fd) as scan:
            entries = []
            for entry in scan:
                seen += 1
                if seen > max_entries:
                    raise ValueError(f"more than {max_entries} entries")
                entries.append(entry)
        for entry in sorted(entries, key=lambda e: e.name):
            info, rel = entry.stat(follow_symlinks=False), prefix + entry.name
            if stat.S_ISDIR(info.st_mode):
                if depth + 1 > max_depth:
                    raise ValueError(f"folders nested deeper than {max_depth}")
                sub = os.open(
                    entry.name,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                    dir_fd=fd,
                )
                try:
                    walk(sub, rel + "/", depth + 1)
                finally:
                    os.close(sub)
            elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                found[rel] = info.st_size
            else:
                raise ValueError(
                    f"{rel!a} is a link, a hard link or not a regular file"
                )

    top = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        walk(top, "", 0)
    finally:
        os.close(top)
    return found


def parse_npy(raw: bytes) -> np.ndarray:
    """Parse a plain ``.npy`` file's bytes into a read-only array, never running code.

    ``np.load`` is not used: it can unpickle (``allow_pickle``), open an ``.npz`` archive
    saved under the name, or memory-map. Here only the header is parsed (by NumPy's own
    reader, which evaluates it as a literal, never as code), and the data are taken as raw
    bytes of the declared type. The declared size must equal the file's size exactly, so a
    huge shape in a tiny file is refused before anything is allocated.

    Parameters
    ----------
    raw : bytes
        The whole file.

    Returns
    -------
    numpy.ndarray
        Read-only array of a boolean, integer or floating-point type of at most 8 bytes (no
        object, string, complex, structured or long-double type), at most :data:`MAX_NDIM` dimensions, all values finite.

    Raises
    ------
    ValueError
        If the bytes are not a version 1.0 or 2.0 ``.npy`` file (an ``.npz`` archive and a
        raw pickle fail here), the type or number of dimensions is not allowed, the size
        does not match the shape, or a floating-point value is NaN or Inf.
    """
    stream = io.BytesIO(raw)
    readers = {
        (1, 0): np.lib.format.read_array_header_1_0,
        (2, 0): np.lib.format.read_array_header_2_0,
    }
    try:
        version = np.lib.format.read_magic(stream)
        shape, fortran_order, dtype = readers[version](stream)
    except KeyError:
        raise ValueError(f".npy version {version} is not supported") from None
    except Exception:
        # Any failure of NumPy's header reader (ValueError, SyntaxError, tokenize.TokenError for
        # nested brackets, RecursionError, MemoryError) is the trial's bad file, not a scorer
        # crash, and its messages quote the bytes it met, which the reason must not (spec
        # Sec. 9, step 7).
        raise ValueError("not a plain .npy file: bad magic string or header") from None
    # At most 8 bytes per value: long double (``f16``, ``f12``) is platform-dependent and
    # ``torch.tensor`` raises TypeError on it (measured), which would be a scorer error.
    if (
        dtype.kind not in "biuf" or dtype.hasobject or dtype.fields or dtype.subdtype
        or dtype.itemsize > 8
    ):  # fmt: skip
        raise ValueError(
            f"array type {dtype} is not a plain boolean, integer or float of at most 8 bytes"
        )
    if len(shape) > MAX_NDIM or any(n < 0 for n in shape):
        raise ValueError(f"array shape {shape} is not allowed")
    count = math.prod(shape)  # Python integers: no overflow
    if stream.tell() + count * dtype.itemsize != len(raw):
        raise ValueError(f"the file's size does not match its declared shape {shape}")
    array = np.frombuffer(raw, dtype, count, stream.tell())
    array = array.reshape(shape, order="F" if fortran_order else "C")
    if dtype.kind == "f" and not np.isfinite(array).all():
        raise ValueError("array contains NaN or Inf")
    return array


# The formats the scorer reads (Phase 1). ``safetensors`` and ``hdf5`` of the specification
# (Sec. 2.3) are refused: Phase 1 needs neither, and each is a second parser to review.
PARSERS = {"npy": parse_npy}


def score_outputs(
    request: dict,
    *,
    in_dir: Path | str = IN,
    eval_dir: Path | str = EVAL,
    refs_dir: Path | str | None = None,
    result_dir: Path | str = RESULT,
) -> dict:
    """Read the outputs below ``in_dir``, evaluate them, and write ``result_dir/result.json``.

    The one function of the container side (spec Sec. 4.1, "Scorer"); the lab calls it
    through ``python /opt/lab/scorer.py`` with the default folders.

    Parameters
    ----------
    request : dict
        ``trial_id`` (str), ``trial`` (the trial's ``inputs.json``, which holds ``outputs``:
        ``format``, ``files`` globs and ``max_bytes``), ``evaluator`` (path of the evaluator
        file below ``eval_dir``), ``version`` (the evaluator version the lab keys the score
        by) and ``case_set`` (str or None).
    in_dir, eval_dir, refs_dir, result_dir : pathlib.Path or str
        The four mounts; ``refs_dir`` is ``None`` unless the run is of a hidden kind.

    Returns
    -------
    dict
        The result written: ``trial``, ``evaluator_version``, ``case_set``, ``status``
        (``ok`` or ``invalid``), ``invalid_reason``, ``cases``, ``checks`` and ``outputs``
        (SHA-256 of every file read, by name).

    Raises
    ------
    FileExistsError
        If ``result_dir`` already holds a result (the scorer writes one file once).

    Notes
    -----
    A :class:`ValueError` while reading the outputs or in the evaluator makes the trial
    ``invalid``; any other exception ends the process with a traceback, which the lab counts
    as a scorer error. The reason is printable ASCII, 200 characters at most, so the content
    of a file never travels in it (spec Sec. 9, step 7: an error names the path and the
    rule, never the content).
    """
    trial, outputs = request["trial"], request["trial"]["outputs"]
    parse, max_bytes = (
        PARSERS[outputs["format"]],
        outputs.get("max_bytes", DEFAULT_MAX_BYTES),
    )
    arrays: dict[str, np.ndarray] = {}
    hashes: dict[str, str] = {}
    result = {
        "trial": request["trial_id"], "evaluator_version": request["version"],
        "case_set": request["case_set"], "status": "ok", "invalid_reason": None,
        "cases": {}, "checks": {}, "outputs": hashes,
    }  # fmt: skip
    try:
        listing = list_tree(in_dir)
        if sum(listing.values()) > max_bytes:
            raise ValueError(f"the outputs hold more than {max_bytes} bytes")
        for pattern in outputs["files"]:
            names = [n for n in listing if fnmatch.fnmatchcase(n, pattern)]
            if not names:
                raise ValueError(f"no output file matches {pattern!r}")
            for name in names:
                if not _OUTPUT_NAME.fullmatch(name):
                    raise ValueError(f"output file name {name!a} is not allowed")
                raw = read_file(in_dir, name.split("/"), max_bytes)
                hashes[name], arrays[name] = hashlib.sha256(raw).hexdigest(), parse(raw)
    except ValueError as error:
        result.update(status="invalid", invalid_reason=printable(error))
    except OSError as error:
        # What the trial can cause in its own out/ (see TRIAL_FAULT_ERRNOS).
        if error.errno not in TRIAL_FAULT_ERRNOS:
            raise
        result.update(
            status="invalid",
            invalid_reason=f"an output file or folder cannot be read ({errno.errorcode[error.errno]})",
        )
    else:
        sys.path.insert(0, str(eval_dir))
        spec = importlib.util.spec_from_file_location(
            "evaluator", Path(eval_dir) / request["evaluator"]
        )
        evaluator = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(evaluator)
        try:
            score = evaluator.evaluate(
                arrays, trial, None if refs_dir is None else Path(refs_dir)
            )
            # Finite outputs can still give an infinite score (an error norm of entries near
            # 1e308 overflows): the trial's fault, and JSON could not hold it anyway.
            scores = [v for m in score["cases"].values() for v in m.values()]
            if not all(
                math.isfinite(v) for v in scores + list(score["checks"].values())
            ):
                raise ValueError("the outputs give a score that is NaN or Inf")
            result.update(cases=score["cases"], checks=score["checks"])
        except ValueError as error:
            result.update(status="invalid", invalid_reason=printable(error))
    fd = os.open(
        Path(result_dir) / "result.json",
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
        0o600,
    )
    with os.fdopen(fd, "w") as handle:
        handle.write(json.dumps(result, sort_keys=True, allow_nan=False))
        handle.flush()
        os.fsync(handle.fileno())
    return result


def printable(value: object, limit: int = 200) -> str:
    """Return ``str(value)`` as printable ASCII (anything else becomes ``?``), at most ``limit`` long."""
    return re.sub(r"[^\x20-\x7e]", "?", str(value))[:limit]


def validate_result(
    result_dir: Path | str, trial_id: str, version: str, case_set: str | None
) -> dict:
    """Read and check the one file the scorer wrote (``serve``'s side; spec Sec. 4.1 and 9).

    Read under R-READ (:func:`list_tree`, :func:`read_file`, 1 MiB cap). The file must be
    the only one in the folder, valid JSON without NaN, Inf or repeated keys, with exactly
    the keys of :data:`RESULT_KEYS`; it must name this trial, this evaluator version and
    this case set (a leftover or forged file for another version is refused); ``status``
    is ``ok`` or ``invalid``; names are short plain words; scores are finite numbers.

    Parameters
    ----------
    result_dir : pathlib.Path or str
        The host folder mounted as ``/result``.
    trial_id, version : str
        What the lab asked for; the file must echo both.
    case_set : str or None
        Case-set label of the request; echoed too.

    Returns
    -------
    dict
        The validated result, with every score as a Python ``float``.

    Raises
    ------
    ValueError
        If any check fails. The message names the rule, never the content.
    """
    if list(list_tree(result_dir)) != ["result.json"]:
        raise ValueError("the scorer must write exactly one file, result.json")

    def pairs(items: list[tuple[str, object]]) -> dict:
        if len({k for k, _ in items}) != len(items):
            raise ValueError("result has a repeated key")
        return dict(items)

    def refuse(constant: str) -> None:
        raise ValueError(f"result holds {constant}")

    try:
        result = json.loads(
            read_file(result_dir, ["result.json"], RESULT_CAP),
            object_pairs_hook=pairs, parse_constant=refuse,
        )  # fmt: skip
    except UnicodeDecodeError as error:
        raise ValueError("result is not UTF-8") from error
    except json.JSONDecodeError as error:
        raise ValueError("result is not valid JSON") from error
    if not isinstance(result, dict) or set(result) != RESULT_KEYS:
        raise ValueError(
            f"result must be an object with the keys {sorted(RESULT_KEYS)}"
        )
    for key, expected in (
        ("trial", trial_id),
        ("evaluator_version", version),
        ("case_set", case_set),
    ):
        if result[key] != expected:
            raise ValueError(f"result names another {key}")
    ok = result["status"] == "ok"
    if result["status"] not in ("ok", "invalid") or (
        ok and result["invalid_reason"] is not None
    ) or (not ok and not (
        isinstance(result["invalid_reason"], str) and _REASON.fullmatch(result["invalid_reason"])
    )):  # fmt: skip
        raise ValueError("result has a bad status or invalid_reason")
    cases, checks, outputs = result["cases"], result["checks"], result["outputs"]
    if not (
        isinstance(cases, dict)
        and isinstance(checks, dict)
        and isinstance(outputs, dict)
    ):
        raise ValueError("cases, checks and outputs must be objects")
    if bool(cases) != ok or (checks and not ok):
        raise ValueError("an ok result needs cases; an invalid one has no scores")

    def number(value: object) -> float:
        # A comparison, not math.isfinite: an int beyond the float range would raise OverflowError.
        if (
            type(value) not in (int, float)
            or not -sys.float_info.max <= value <= sys.float_info.max
        ):
            raise ValueError("a score is not a finite number")
        return float(value)

    for case, measures in cases.items():
        if not (_LABEL.fullmatch(case) and isinstance(measures, dict) and measures):
            raise ValueError("a case needs a plain name and at least one measure")
        for measure, value in measures.items():
            if not _LABEL.fullmatch(measure):
                raise ValueError("a measure needs a plain name")
            measures[measure] = number(value)
    for measure, value in checks.items():
        if not _LABEL.fullmatch(measure):
            raise ValueError("a check needs a plain name")
        checks[measure] = number(value)
    for name, digest in outputs.items():
        if not (
            _OUTPUT_NAME.fullmatch(name)
            and isinstance(digest, str)
            and re.fullmatch(r"[0-9a-f]{64}", digest)
        ):
            raise ValueError("outputs must map file names to SHA-256 digests")
    return result


if __name__ == "__main__":
    # The container's command: the request is a JSON object on standard input.
    score_outputs(json.load(sys.stdin), refs_dir=REFS if Path(REFS).is_dir() else None)
