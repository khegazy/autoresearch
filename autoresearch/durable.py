"""Durable appends to a JSONL log, and reading one back (interface spec Section 9, "Write rules").

Only the JSONL rules live here. The rule for whole files (temporary file, ``fsync``, rename,
``fsync`` of the folder) is :func:`autoresearch.trial.write_durable`: ``trial.py`` runs on
compute nodes as a single standard-library file and needs it there, so it cannot import it
from this package, and a second copy here would be two sources of truth. The notebook
commits are in :mod:`autoresearch.records`.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import stat
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

SETTLE_S = 5  # a file or folder changed less than this long ago is not cached by :func:`read_settled`

# Longest line the tail repair looks for; a request-log line is under 2 KiB.
_TAIL_BYTES = 64 * 1024


class JsonlLog:
    """An append-only JSONL file written with ``O_APPEND``, one fsynced line per record.

    Section 9: "Opened with ``O_APPEND``; one complete line (with ``seq``) per ``write``,
    then ``fsync``. On start, a last line without a newline is cut off and logged."

    Parameters
    ----------
    path : pathlib.Path
        The log file. Its folder is made with mode 0700 and the file with mode 0600 if absent.

    Attributes
    ----------
    seq : int
        Sequence number of the last record written (0 for an empty log), continued across
        restarts from the last complete line of the file.
    """

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = path
        self.seq = 0
        self._broken: OSError | None = (
            None  # the first failed append; set, it refuses every later one
        )
        self._lock = threading.Lock()
        self._fd = os.open(
            path, os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_CLOEXEC, 0o600
        )
        try:
            self._repair_tail()
        except BaseException:
            os.close(self._fd)
            raise

    def _repair_tail(self) -> None:
        """Cut off a last line that has no newline (a write the crash interrupted); read ``seq``."""
        size = os.fstat(self._fd).st_size
        start = max(0, size - _TAIL_BYTES)
        tail = os.pread(self._fd, size - start, start)
        if tail and not tail.endswith(b"\n"):
            keep = tail.rfind(b"\n") + 1
            if keep == 0 and start > 0:
                raise ValueError(
                    f"{self.path}: no line end in the last {_TAIL_BYTES} bytes"
                )
            logger.error(
                "%s: cut off %d bytes of an incomplete last line",
                self.path,
                len(tail) - keep,
            )
            os.ftruncate(self._fd, start + keep)
            os.fsync(self._fd)
            tail = tail[:keep]
        lines = tail.splitlines()
        if lines:
            try:
                self.seq = int(json.loads(lines[-1])["seq"])
            except (ValueError, KeyError, TypeError) as error:
                raise ValueError(f"{self.path}: last line has no valid seq") from error

    def append(self, record: dict[str, Any]) -> int:
        """Write ``{"seq": n, **record}`` as one line, fsync it, and return ``n``.

        Parameters
        ----------
        record : dict
            JSON-serializable fields; a ``seq`` key is refused.

        Returns
        -------
        int
            The record's sequence number.

        Raises
        ------
        ValueError
            If ``record`` has a ``seq`` key.
        OSError
            If the write or the fsync fails or is partial, and for every append after that:
            a partial line or a line whose fsync failed may be on disk, so a later line would
            follow a torn one or repeat its ``seq``. A restart repairs the tail.
        """
        if "seq" in record:
            raise ValueError("the log assigns seq itself")
        with self._lock:
            if self._broken is not None:
                raise OSError(f"{self.path}: an earlier append failed: {self._broken}")
            line = json.dumps(
                {"seq": self.seq + 1, **record}, separators=(",", ":")
            ).encode()
            line += b"\n"
            try:
                if os.write(self._fd, line) != len(line):
                    raise OSError(f"{self.path}: partial write")
                os.fsync(self._fd)
            except OSError as error:
                self._broken = error
                raise
            self.seq += 1
            return self.seq

    def close(self) -> None:
        """Close the file; later appends are refused (the descriptor's number may be another file's by then). A second call does nothing."""
        with self._lock:
            if self._fd >= 0:
                os.close(self._fd)
                self._fd, self._broken = -1, OSError("the log is closed")


def tail_jsonl(path: Path, max_bytes: int) -> list[dict[str, Any]]:
    """Read the JSON objects on the last ``max_bytes`` of a JSONL file that something else writes, and never raise on its content.

    For a file the lab does not own or that may be damaged or huge (an agent's Claude Code transcript): a line that is
    cut off (the first, when the file is longer than ``max_bytes``, or a half-written last one), is not valid
    JSON, or is not an object is skipped. Unlike :func:`read_jsonl`, which reads a log the lab wrote whole.

    Parameters
    ----------
    path : pathlib.Path
        The file; ``OSError`` if it cannot be opened, or is a link or not a regular file (a FIFO would block).
    max_bytes : int
        How much of the end of the file is read.

    Returns
    -------
    list of dict
        One object per good line, in file order.
    """
    # Not a link, a FIFO or a device the writer put there: opening a FIFO would block the caller, which may hold the lab's lock
    with os.fdopen(
        os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
    ) as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise OSError(f"{path} is not a regular file")
        size = handle.seek(0, os.SEEK_END)
        start = max(0, size - max_bytes)
        # one byte before the cut: a line that starts exactly there is kept whole
        handle.seek(max(0, start - 1))
        lines = handle.read().split(b"\n")
    objects = []
    for line in lines[1 if start else 0 :]:
        try:
            entry = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(entry, dict):
            objects.append(entry)
    return objects


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    """Read every complete line of a JSONL log written by :class:`JsonlLog`.

    A last line without a newline is a write the writer has not finished (or a crash cut
    off): it is skipped and logged, never parsed. Any other bad line is an error.

    Parameters
    ----------
    path : pathlib.Path
        The log file; a missing file reads as an empty log.

    Returns
    -------
    list of dict
        One object per line, in file order.

    Raises
    ------
    ValueError
        If a complete line is not a JSON object.
    """
    if not path.exists():
        return []
    lines = path.read_bytes().split(b"\n")
    if (
        lines.pop()
    ):  # text after the last newline: the log has no newline-terminated tail
        logger.error("%s: skipped an incomplete last line", path)
    records = []
    for number, line in enumerate(lines, 1):
        try:
            record = json.loads(line)
        except ValueError as error:
            raise ValueError(f"{path}: line {number} is not JSON") from error
        if not isinstance(record, dict):
            raise ValueError(f"{path}: line {number} is not a JSON object")
        records.append(record)
    return records


def read_settled[K, T](
    cache: dict[K, tuple[tuple[int, int, int], T]],
    key: K,
    path: Path,
    read: Callable[[], T],
) -> T:
    """Return ``read()``, kept in ``cache[key]`` for as long as ``path`` (a file or a folder) is unchanged; a copy, so no caller can change what is kept.

    The check is one ``stat`` of ``path``: its inode, modified time (ns) and size, which a rename onto the path
    (:func:`autoresearch.trial.write_durable`, the write rule of every file the lab keeps) or a file made or removed in a folder changes, also when
    another process does it. A path changed less than :data:`SETTLE_S` ago is never kept, so a second change within one tick of a
    file system's clock (or under a clock that differs from this node's) cannot be missed. A change made in place, without a rename, is
    not seen once the path has settled; no writer of the lab changes a file that way.

    Raises
    ------
    FileNotFoundError
        If ``path`` does not exist; ``read``'s own errors pass through, and nothing is kept for them.
    """
    info = path.stat()
    stamp = (info.st_ino, info.st_mtime_ns, info.st_size)
    if (hit := cache.get(key)) is not None and hit[0] == stamp:
        return copy.deepcopy(hit[1])
    value = read()
    if time.time_ns() - info.st_mtime_ns > SETTLE_S * 10**9:
        cache[key] = (stamp, copy.deepcopy(value))
    return value
