"""R-READ step 6 (interface spec Sec. 9): work on files a trial wrote runs in a child process that ``serve`` can kill.

A read stuck on a stalled file system (Lustre) cannot be interrupted in the process that
made it, so ``serve`` never reads the files of a trial itself. :class:`Child` starts the
lab's Python with ``-I`` (no ``PYTHON*`` variable, no user site, no working folder on
``sys.path``) and a minimal environment, gives it one JSON request on standard input (a file) and reads
JSON lines back. At its deadline ``serve`` sends ``SIGKILL`` to its process group (the child leads one) and stops waiting: a child stuck in an
uninterruptible read ends only when the read returns, and nobody joins it.

Six operations (:data:`OPS`), each a function of the request that runs *in the child*:

* ``files``: read named files (by default ``started`` and ``exit``) of several folders (one
  line per folder, so the one a stall interrupted is the first without a line); the 30 s of
  :data:`READ_TIMEOUT_S` apply to the whole batch. The watchdog reads the agents'
  ``.lab/usage.json`` the same way. ``request["as"]`` gives a label another mode than the
  default ``json`` (:data:`MODES`): ``tail`` (the end of a log) and ``series`` (the measures of
  a ``train_log.jsonl``), for the console's trial pages.
* ``usage``: measure each running agent's clone and home together
  (:func:`autoresearch.trial.tree_usage`); one line per agent, same deadline for the batch.
* ``score``: score one trial (:func:`autoresearch.scoring.score_trial`), staging the evaluator
  export first (for a hidden kind with the private repository's ``evaluator/`` laid over it). It writes the score record itself and prints nothing; the deadline is the
  caller's, because the scorer container legitimately runs for minutes.
* ``compose``: compose a template's Hydra configuration at a trial's commit, from the lab's own clone, for the config check
  (:func:`compose`; D-211). It is the only operation that reads a student's YAML as a program input, so it runs under an audit hook.
* ``diff``: the code change between two commits of the lab's project clone, for the console's candidate blocks (:func:`diff`): one line
  per pair, in a child because the clone is on a file system that can stall and git cannot be interrupted there.
* ``wandb``: upload runs to Weights & Biases with the W&B Python library (:func:`upload`). It is the only
  operation that is given a secret, the key, and only through ``Child(env=...)``; it reads no trial file (the lab
  passes it numbers that a ``files`` child read).

The child imports :mod:`autoresearch` from the folder this file is in, so it works whether the
package is installed or only on ``PYTHONPATH`` of its parent.
"""

from __future__ import annotations

import contextlib
import errno
import fnmatch
import hashlib
import json
import logging
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import sysconfig
import tempfile
import time
from collections.abc import Callable
from functools import reduce
from pathlib import Path
from typing import IO, Any

logger = logging.getLogger(__name__)
READ_TIMEOUT_S = 30.0  # spec Sec. 9, R-READ step 6
ROOT = (
    Path(__file__).resolve().parents[1]
)  # the folder that holds the ``autoresearch`` package
CODE = "import sys; sys.path.insert(0, sys.argv[1]); from autoresearch.rread import main; main()"
CHILD = [
    sys.executable,
    "-I",
    "-c",
    CODE,
    str(ROOT),
]  # a test replaces this to make a hanging child
OUTPUT_CAP = 1 << 20  # bytes of output kept; a child that prints more is killed
PATH_KEYS = frozenset(
    {"trial_dir", "scores_dir", "eval_src", "refs_src", "podman_scratch", "keep_dir"}
)
# Limits of the ``tail`` and ``series`` modes (console plan R6). A log may be any size, so these read the end of it.
TAIL_BYTES, TAIL_LINES = (
    32 << 10,
    200,
)  # the last 200 lines, from at most the last 32 KiB
SERIES_BYTES = (
    8 << 20
)  # the last part of a ``train_log.jsonl`` that is read (``trial_tools.LOG_READ_CAP``)
SERIES_LINE_BYTES = 4096  # a longer line is dropped unread (this also bounds integer strings and nesting)
SERIES_KEYS, SERIES_KEY = (
    16,
    re.compile(r"[A-Za-z0-9_./-]{1,64}"),
)  # distinct measure names kept, and what a name may be
SERIES_BUCKETS, SERIES_MEASURES = (
    100,
    4,
)  # the console's limits: a curve over 200 points keeps each bucket's lowest and highest; ``loss`` and the first 3 others are returned
SERIES_MAX_BUCKETS = 1000  # the most buckets a caller may ask for (a curve of up to 2002 points), with ``SERIES_KEYS`` as the most measures: the W&B upload's limits (D-072, Q-UI-18)
MAX_STEP = 2**53  # a step above this is not a step


class Child:
    """A child process of ``serve`` with one request in and JSON lines out, killed at its deadline.

    Parameters
    ----------
    request : dict
        JSON-serializable; ``request["op"]`` names the function of :data:`OPS` the child runs.
    timeout_s : float
        Seconds from now until :meth:`poll` kills the child.
    output_cap : int, optional
        Bytes of output kept (default :data:`OUTPUT_CAP`); a caller that expects more (the W&B upload's curves) says how much.
    env : dict of str to str, optional
        Variables added to the child's minimal environment (``PATH`` and ``LANG``), and only to this child:
        the lab never puts a secret in its own ``os.environ``, which every other child and container would inherit.

    Attributes
    ----------
    timed_out : bool
        The child was killed at its deadline (or for printing more than its output cap, :data:`OUTPUT_CAP` by default).
    stderr : str
        The last 400 bytes it wrote to standard error; set when it has ended.
    lines : list of dict
        The complete JSON lines it has printed so far (a partial last line is not shown).
    returncode : int or None
        Its exit code; ``None`` while it runs, or after a kill it has not yet been reaped for.
    """

    def __init__(
        self,
        request: dict[str, Any],
        timeout_s: float,
        env: dict[str, str] | None = None,
        output_cap: int | None = None,
    ) -> None:
        self.request = request  # what it was asked: the scorer's caller reads the version it asked for from it
        self.output_cap = output_cap or OUTPUT_CAP
        self.errors: IO[bytes] = tempfile.TemporaryFile()
        with (
            tempfile.TemporaryFile() as given
        ):  # a file, not a pipe: a child that never reads cannot block the write
            given.write(json.dumps(request).encode())
            given.seek(0)
            environment = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "LANG": "C.UTF-8",
                **(env or {}),
            }
            self.proc = subprocess.Popen(  # noqa: S603  (the lab's own Python and code)
                CHILD, stdin=given, stdout=subprocess.PIPE, stderr=self.errors, env=environment, close_fds=True, start_new_session=True,
            )  # fmt: skip
        self.deadline, self.timed_out, self.finished, self.buffer, self.stderr = (
            time.monotonic() + timeout_s, False, False, bytearray(), "",
        )  # fmt: skip
        assert self.proc.stdout is not None  # noqa: S101  (Popen with PIPE)
        self.fd = self.proc.stdout.fileno()
        os.set_blocking(self.fd, False)

    @property
    def lines(self) -> list[dict[str, Any]]:
        """The complete lines of output, parsed; a line that is not JSON is skipped."""
        found = []
        for text in self.buffer.split(b"\n")[:-1]:
            try:
                found.append(json.loads(text))
            except ValueError:
                continue
        return found

    @property
    def returncode(self) -> int | None:
        """The child's exit code, or ``None`` while it runs or after a kill it has not been reaped for."""
        return self.proc.returncode

    def poll(self) -> bool:
        """Collect the output so far; return ``True`` once the child has ended or been killed. Never blocks.

        The exit is read before the pipe, so everything the child wrote before it ended is seen.
        On the first ``True`` the pipe and the error file are closed (``stderr`` keeps the tail).
        """
        if self.finished:
            return True
        ended = self.proc.poll() is not None
        try:  # the cap and the deadline end the loop too: a fast writer never leaves the pipe empty
            while (
                len(self.buffer) <= self.output_cap
                and time.monotonic() <= self.deadline
                and (chunk := os.read(self.fd, 1 << 16))
            ):
                self.buffer += chunk
        except BlockingIOError:
            pass
        self.timed_out = not ended and (
            time.monotonic() > self.deadline or len(self.buffer) > self.output_cap
        )
        if not (ended or self.timed_out):
            return False
        if self.timed_out:
            self.kill()  # no wait: a child stuck in a stalled read is not joined
            self.proc.poll()
        self.errors.seek(0, os.SEEK_END)
        self.errors.seek(max(self.errors.tell() - 400, 0))
        self.stderr = self.errors.read().decode("utf-8", "replace")
        self.errors.close()
        assert self.proc.stdout is not None  # noqa: S101  (Popen with PIPE)
        self.proc.stdout.close()
        self.finished = True
        return True

    def wait(self) -> None:
        """Poll every 50 ms until the child has ended or been killed (at most its deadline)."""
        while not self.poll():
            time.sleep(0.05)

    def kill(self) -> None:
        """Send ``SIGKILL`` to the child and everything it started (it leads its own session, so a ``podman-hpc run`` it made dies too), also after the child itself ended.

        The W&B library's service process (``wandb-core``) starts a session of its own (seen with wandb 0.31.3), so a group kill does not
        reach it; it ends by itself within a second of its parent's death (measured, and ``tests/test_wandb.py`` checks it).
        """
        # Ref: POSIX.1-2017, Base Definitions, Sec. 4.14 "Process ID Reuse"
        # (https://pubs.opengroup.org/onlinepubs/9699919799/basedefs/V1_chap04.html): "A process
        # group ID shall not be reused by the system until the process group lifetime ends." So
        # while any member of the group lives, the leader's pid still names this group. Once the
        # group is empty and the child reaped, the pid could in principle be reused by a new group
        # leader; that needs the pid counter to wrap around in between, which is accepted.
        with contextlib.suppress(ProcessLookupError):
            os.killpg(self.proc.pid, signal.SIGKILL)

    def alive(self) -> bool:
        """Say whether the child, or any process it started, still lives: the test of a stuck reader.

        A ``files`` child reads the files itself, so a stalled read keeps the leader alive. A ``diff`` child only waits for its git: the
        group kill ends the leader at once, and a git stuck in the kernel lives on (its kill pending, adopted by init). So after the leader
        is gone (:meth:`~subprocess.Popen.poll` first, which also reaps it), the group is asked with signal 0.

        Once the leader is reaped, its pid can be given to an unrelated process, and the group test would then say "alive" for good. So
        first ask whether any process has the pid. If one has, it cannot be our group: while any member of our group lives, its id is not
        given to another process (as a process id or as a group id), and our leader, a member, is reaped; so that process proves our group is gone.

        One case remains. If our group has ended, the process ids wrap, and the id goes to a new group leader of the same user, and that
        leader exits while a member of its group lives, then no process has the id but the group does, and the answer is "alive" for as long
        as that unrelated group lives (it ends when that group ends).

        Ref: POSIX.1-2017, Base Definitions, Sec. 4.14 "Process ID Reuse" (as in :meth:`kill`): a process id that is the id of a live
        process group is not reused until the group's lifetime ends. ``kill(pid, 0)`` (``os.kill``) and ``kill(-pgid, 0)`` (``os.killpg``) only
        test. ``ProcessLookupError`` says that nothing has the id; ``PermissionError`` from either call says that the id is another user's.
        """
        if self.proc.poll() is None:
            return True
        try:
            os.kill(self.proc.pid, 0)
            return False  # an unrelated process has the id
        except PermissionError:
            return False  # another user's process has the id
        except ProcessLookupError:
            pass  # no process has the id; a group with this id is ours, or (ids wrapped, see the docstring) an unrelated one whose leader has exited
        try:
            os.killpg(self.proc.pid, 0)
        except (ProcessLookupError, PermissionError):
            return False
        return True

    def close(self) -> None:
        """Kill the child if it runs and reap it (``serve``'s shutdown and the tests; waits at most 5 s)."""
        self.kill()
        with contextlib.suppress(subprocess.TimeoutExpired):
            self.proc.wait(timeout=5)
        self.poll()


def read_end(folder: str, parts: list[str], nbytes: int) -> tuple[bytes, bool]:
    """Return the last ``nbytes`` of a regular file (its size taken once, at open) and whether the file is longer.

    The file is opened by :func:`autoresearch.scorer.open_regular` (no link followed, a FIFO or device
    refused before anything opens it, one hard link) with no size cap, because a log may be any size.
    A file that grows while it is read is read up to its size at open; one that shrinks gives fewer bytes.

    Raises
    ------
    FileNotFoundError, ValueError, OSError
        As :func:`autoresearch.scorer.open_regular`.
    """
    from autoresearch.scorer import open_regular

    fd = open_regular(folder, parts, sys.maxsize)
    try:
        size = os.fstat(fd).st_size
        start, data = max(size - nbytes, 0), bytearray()
        while len(data) < size - start and (chunk := os.pread(fd, min(1 << 20, size - start - len(data)), start + len(data))):  # fmt: skip
            data += chunk
    finally:
        os.close(fd)
    return bytes(data), start > 0


def read_tail(folder: str, parts: list[str]) -> dict[str, Any]:
    """Return the ``tail`` mode's ``{"text", "truncated"}``: the last :data:`TAIL_LINES` lines of at most the last :data:`TAIL_BYTES` bytes, decoded with replacement characters.

    ``truncated`` is true if the file has more than is shown; then a first line that may be cut is left out, unless
    it is the only one (a progress bar writes carriage returns and no newline, so its whole log is one line).
    The text has at most :data:`TAIL_BYTES` characters, so the console shows it whole.
    """
    data, truncated = read_end(folder, parts, TAIL_BYTES)
    text = data.decode("utf-8", "replace")
    end = (
        "\n" if text.endswith("\n") else ""
    )  # a final newline ends the last line; it starts no line of its own
    lines = text.removesuffix("\n").split("\n")
    if truncated and len(lines) > 1:
        lines = lines[1:]
    if len(lines) > TAIL_LINES:
        lines, truncated = lines[-TAIL_LINES:], True
    return {"text": "\n".join(lines) + end, "truncated": truncated}


def read_series(
    folder: str,
    parts: list[str],
    measures: int = SERIES_MEASURES,
    buckets: int = SERIES_BUCKETS,
) -> dict[str, Any]:
    """Return the ``series`` mode's ``{measure: {"points": [[step, value], ...], "dropped": int, "partial": bool}}`` from a ``train_log.jsonl``.

    Reads the last :data:`SERIES_BYTES` bytes (``partial`` is true if the file is longer: the first
    cut line is left out) and only complete lines. A line counts only if it is at most
    :data:`SERIES_LINE_BYTES` long, parses as a JSON object and has a ``step`` that is an integer
    (not a bool) from 0 to :data:`MAX_STEP`; of its other entries only the first :data:`SERIES_KEYS`
    distinct names of :data:`SERIES_KEY` are kept, each if its value is a finite ``int`` or ``float``
    (not a bool), rounded to 6 significant figures. Per measure the points are sorted by step (the
    last value of a repeated step is kept) and a curve of more than ``2 * buckets`` points is
    thinned to the lowest and highest point (the first of equal ones) of each of ``buckets`` buckets (bucket ``k`` holds points ``k * n // buckets`` up to
    ``(k + 1) * n // buckets`` of the ``n``), with the first and
    last point (so at most ``2 * buckets + 2`` points). ``dropped`` counts, for each measure, the lines that were refused whole and the values
    of that measure that were refused. Only ``loss`` and the first ``measures`` - 1 other
    measures are returned. A malformed line is counted, never raised.

    Parameters
    ----------
    folder, parts : str, list of str
        The folder and the path of the file below it (:func:`read_end`).
    measures : int, default :data:`SERIES_MEASURES`
        Measures returned, at most :data:`SERIES_KEYS` (the console takes the default, the W&B upload the most).
    buckets : int, default :data:`SERIES_BUCKETS`
        Buckets of the thinning, at most :data:`SERIES_MAX_BUCKETS`. The caller's limits change only the size of the answer: what
        is read (:data:`SERIES_BYTES`), parsed (:data:`SERIES_LINE_BYTES`) and held (:data:`SERIES_KEYS` names) is the same for every
        caller. :func:`read_files` checks them (a bad limit is the caller's fault, not a file's).
    """
    data, partial = read_end(folder, parts, SERIES_BYTES)
    lines = data.split(b"\n")[
        1 if partial else 0 : -1
    ]  # the last item is empty or a line the writer has not finished
    points: dict[str, dict[int, float]] = {}
    refused_lines, refused = 0, {}
    for line in lines:
        try:
            row = json.loads(line) if len(line) <= SERIES_LINE_BYTES else None
        except (ValueError, RecursionError):
            row = None
        step = row.get("step") if isinstance(row, dict) else None
        if not (
            isinstance(step, int)
            and not isinstance(step, bool)
            and 0 <= step <= MAX_STEP
        ):
            refused_lines += 1
            continue
        for key, value in row.items():
            if (
                key == "step"
                or not SERIES_KEY.fullmatch(key)
                or (key not in points and len(points) >= SERIES_KEYS)
            ):
                continue
            points.setdefault(key, {})
            try:
                if (
                    isinstance(value, bool)
                    or not isinstance(value, int | float)
                    or not math.isfinite(float(value))
                ):
                    raise ValueError
                points[key][step] = float(f"{value:.6g}")
            except (ValueError, OverflowError):
                refused[key] = refused.get(key, 0) + 1
    found = {}
    for key in sorted(points, key=lambda k: k != "loss")[
        :measures
    ]:  # a stable sort: ``loss`` first, the others as they first appeared
        curve = sorted(points[key].items())
        if len(curve) > 2 * buckets:
            kept = {0, len(curve) - 1}
            # Integer bounds: a float ``len / buckets`` moves some bounds by one point.
            for bucket in range(buckets):
                span = range(
                    bucket * len(curve) // buckets, (bucket + 1) * len(curve) // buckets
                )
                kept |= {
                    min(span, key=lambda i: curve[i][1]),
                    max(span, key=lambda i: curve[i][1]),
                }
            curve = [curve[i] for i in sorted(kept)]
        found[key] = {
            "points": [list(p) for p in curve],
            "dropped": refused_lines + refused.get(key, 0),
            "partial": partial,
        }
    return found


CONFIG_BYTES = (
    1 << 20
)  # the largest ``config_reported.yaml`` the lab keeps and parses (spec Sec. 3.4)
CONFIG_LINE_BYTES = (
    6 * CONFIG_BYTES + 4096
)  # the longest output line of one trial in ``text`` mode: ``json.dumps`` writes a control character as six bytes (``\u00XX``), the worst case; a caller reading ``n`` trials gives ``output_cap`` ``n`` times this
DIGEST_CHUNK = 1 << 20  # bytes hashed at a time in ``digest`` mode
COMPOSE_BYTES = (
    8 * CONFIG_BYTES
)  # the most YAML bytes of one commit's configuration folder that ``compose`` writes and parses
COMPOSE_FILES = "its folder is missing, or holds a YAML file that is a link, a submodule, too large or not text"  # what ``compose`` says (the lab's words, never an exception's text, which may quote a student's file)
COMPOSE_FILES_MAX = 500  # YAML files of one configuration folder, empty ones too
COMPOSE_DEPTH = 64  # the deepest nesting of lists and mappings in one of them
COMPOSE_YAML = (
    f"a YAML file holds an alias or nests more than {COMPOSE_DEPTH} levels deep"
)
COMPOSE_HYDRA = "Hydra could not compose it"
COMPOSE_NO_HYDRA = "the lab's Python has no Hydra"
COMPOSE_DETAIL = 300  # characters of Hydra's own message (its first line) that ``compose`` passes on with ``COMPOSE_HYDRA``
COMPOSE_BASE_S, COMPOSE_ITEM_S = (
    10.0,
    0.5,
)  # the lab's deadline for ``compose`` is ``min(READ_TIMEOUT_S, COMPOSE_BASE_S + COMPOSE_ITEM_S * items)``: about 0.13 s an item was measured on an idle login node, several times that under load, and the lab holds its lock while it waits, so never past the 30 s of a read


def read_text(folder: str, parts: list[str]) -> dict[str, Any]:
    """Mode ``text``: the file below ``folder`` as UTF-8 text, at most :data:`CONFIG_BYTES` (R-READ), for the lab's copy of a trial's reported configuration."""
    from autoresearch.scorer import read_file

    return {"text": read_file(folder, parts, CONFIG_BYTES).decode()}


def read_digest(
    folder: str, parts: list[str], max_bytes: int | None = None
) -> dict[str, Any]:
    """Mode ``digest``: the path, SHA-256 and size of each file below ``folder/parts[:-1]`` that matches the pattern ``parts[-1]`` (an output pattern of a template, matched as the scorer matches it).

    The listing refuses links and special files (R-READ 5). Before any file is read, the listed sizes of the whole folder must add up to at
    most ``max_bytes`` (the template's ``outputs.max_bytes``, as the scorer checks; default the scorer's), and a matched name must be one the
    scorer accepts (``scorer._OUTPUT_NAME``). Each file is opened under R-READ and hashed in chunks of :data:`DIGEST_CHUNK`, so no file is held in memory.

    Raises
    ------
    ValueError
        For a refused name, a total over ``max_bytes``, or what R-READ refuses.
    """
    from autoresearch.scorer import (
        _OUTPUT_NAME,
        DEFAULT_MAX_BYTES,
        list_tree,
        open_regular,
    )

    root, cap = Path(folder, *parts[:-1]), max_bytes or DEFAULT_MAX_BYTES
    listing = list_tree(root)
    if sum(listing.values()) > cap:
        raise ValueError(f"the outputs hold more than {cap} bytes")
    files = []
    for name in (n for n in listing if fnmatch.fnmatchcase(n, parts[-1])):
        if not _OUTPUT_NAME.fullmatch(name):
            raise ValueError(f"output file name {name!a} is not allowed")
        fd, digest, size = open_regular(root, name.split("/"), cap), hashlib.sha256(), 0
        try:
            while chunk := os.read(fd, DIGEST_CHUNK):
                digest.update(chunk)
                size += len(chunk)
                if size > cap:  # grew after the size check
                    raise ValueError(f"{name!a} is larger than {cap} bytes")
        finally:
            os.close(fd)
        files.append({"path": name, "sha256": digest.hexdigest(), "bytes": size})
    return {"files": files}


MODES = {
    "tail": read_tail,
    "series": read_series,
    "text": read_text,
    "digest": read_digest,
}  # the modes of ``files`` besides ``json``, which is the default


def read_files(request: dict[str, Any]) -> None:
    """Child side of ``files``: print one line ``{trial, found, bad, io}`` per folder.

    ``request["names"]`` maps a label to the path of a file below the folder (default:
    ``started`` and ``exit``); ``trial`` is the caller's label for the folder (a trial or an
    agent id). ``request["as"]`` maps a label to a mode, ``json`` (the default), ``tail``, ``series``, ``text`` or
    ``digest`` (:func:`read_tail`, :func:`read_series`, :func:`read_text`, :func:`read_digest`); ``request["limits"]`` may map a mode to the keyword arguments
    its function takes (``{"series": {"measures": 16, "buckets": 1000}}``, ``{"digest": {"max_bytes": n}}``; the defaults are the console's). ``found`` maps each label to its parsed JSON
    object or the mode's result; ``bad`` lists files that R-READ refused or that are not a JSON object
    (a fact about the file, logged by the caller); ``io`` is set to the message of an ``OSError`` other
    than "not found" (``EIO``, a stale handle: a fault of the file system, not of the trial) and ends
    that trial's reads.

    Raises
    ------
    ValueError
        If ``request["as"]`` names a mode that does not exist, or ``request["limits"]`` asks for a ``series`` of more than
        :data:`SERIES_KEYS` measures or :data:`SERIES_MAX_BUCKETS` buckets, or for fewer than 1, or for a number that is not an ``int``, or names anything else (a fault of the caller, not of a file).
    """
    from autoresearch.scorer import (
        read_file,  # the light child imports only what an op needs
    )

    modes = request.get("as", {})
    if unknown := set(modes.values()) - {"json", *MODES}:
        raise ValueError(f"no such read mode: {sorted(unknown)}")
    limits = request.get("limits", {})
    series = limits.get("series", {})
    if (
        set(limits) - {"series", "digest"}
        or set(limits.get("digest", {})) - {"max_bytes"}
        or any(type(v) is not int or v < 1 for v in limits.get("digest", {}).values())
        or set(series) - {"measures", "buckets"}
        or any(type(value) is not int for value in series.values())  # not a bool
        or not 1 <= series.get("measures", SERIES_MEASURES) <= SERIES_KEYS
        or not 1 <= series.get("buckets", SERIES_BUCKETS) <= SERIES_MAX_BUCKETS
    ):
        raise ValueError(f"series limits out of range (1 to {SERIES_KEYS} measures, 1 to {SERIES_MAX_BUCKETS} buckets): {limits}")  # fmt: skip
    for item in request["items"]:
        line: dict[str, Any] = {
            "trial": item["trial"],
            "found": {},
            "bad": [],
            "io": None,
        }
        for name, parts in request.get("names", {"started": ["started"], "exit": ["exit"]}).items():  # fmt: skip
            try:
                if (mode := modes.get(name, "json")) != "json":
                    line["found"][name] = MODES[mode](
                        item["folder"], parts, **limits.get(mode, {})
                    )
                    continue
                value = json.loads(read_file(item["folder"], parts, request["cap"]))
                if isinstance(value, dict):
                    line["found"][name] = value
                else:
                    line["bad"].append(f"{name}: not a JSON object")
            except FileNotFoundError:
                pass
            except (ValueError, RecursionError) as error:  # an R-READ refusal, bad JSON
                line["bad"].append(f"{name}: {error}")
            except OSError as error:
                line["io"] = f"{name}: {error.strerror or error}"
                break
        print(json.dumps(line), flush=True)


def usage(request: dict[str, Any]) -> None:
    """Child side of ``usage``: print one line ``{agent: [entries, bytes, vanished] or errno name}`` per agent.

    Each agent's folders (``request["agents"][agent]``, the clone and then the home) are
    measured together: the home gets the limits left after the clone (``max_entries``,
    ``max_bytes``), and the walk of an agent ends as soon as it is past either. A missing
    folder is empty. ``vanished`` is the number of entries that vanished during the walk
    (:func:`autoresearch.trial.tree_usage`): the counts may then be too low. A folder that
    cannot be listed gives the name of the error (``EACCES``), never anything the agent wrote.
    The line of an agent is printed as soon as it is measured, so a stall leaves the agents
    measured so far with a line and the others without.
    """
    from autoresearch import trial

    for agent, folders in request["agents"].items():
        entries = size = vanished = 0
        try:
            for folder in folders:
                if entries > request["max_entries"] or size > request["max_bytes"]:
                    break
                try:  # the depth is not used
                    more, bytes_, _, lost = trial.tree_usage(folder, request["max_entries"] - entries, request["max_bytes"] - size)  # fmt: skip
                except FileNotFoundError:
                    continue
                entries, size, vanished = entries + more, size + bytes_, vanished + lost
            found: Any = [entries, size, vanished]
        except OSError as error:
            found = errno.errorcode.get(error.errno or 0, "OSError")
        print(json.dumps({agent: found}), flush=True)


def score(request: dict[str, Any]) -> None:
    """Child side of ``score``: stage the evaluator export if it is missing, then call ``score_trial``.

    ``request["private"]`` (a hidden kind: ``[private repository, its commit, extra folders]``) lays the private ``evaluator/`` and the extra folders (the case set's ``refs/``) over the export,
    ``request["patch"]`` (``[diff file, scope]``) applies a fault report's diff to the public export first (spec Sec. 5.5.7, item 5), and ``request["stage"]``
    names a folder of saved outputs (``state/outputs/<H-id>/``) that is copied to ``kwargs["trial_dir"]`` for the scoring and removed after it.
    """
    from autoresearch import scoring

    scoring.HOST_PATH = request[
        "host_path"
    ]  # the parent's, so a test's fake podman-hpc is found
    private, patch, stage = (
        request.get("private"),
        request.get("patch"),
        request.get("stage"),
    )
    scoring.stage_evaluator(
        Path(request["repo"]), request["commit"], Path(request["kwargs"]["eval_src"]),
        private and (Path(private[0]), *private[1:]), patch and (Path(patch[0]), patch[1]),
    )  # fmt: skip
    kwargs = {
        k: Path(v) if k in PATH_KEYS and v is not None else v
        for k, v in request["kwargs"].items()
    }
    if stage:
        shutil.rmtree(
            kwargs["trial_dir"], ignore_errors=True
        )  # what a killed child left
        shutil.copytree(stage, kwargs["trial_dir"])
    try:
        scoring.score_trial(**kwargs)
    finally:
        if stage:
            shutil.rmtree(kwargs["trial_dir"], ignore_errors=True)


# What the W&B library may collect about the machine, all off. The names are those of ``wandb.Settings`` in wandb 0.31.3
# (https://docs.wandb.ai/models/ref/python/experiments/settings: ``x_disable_stats`` "Flag to disable the collection of
# system metrics", ``x_disable_meta`` "... of system metadata", ``disable_git``, ``disable_code``, ``save_code``, ``console``,
# ``x_save_requirements``, ``host``; ``x_disable_machine_info`` is in the signature but has no entry on that page). The library
# sets ``host`` to the machine's name unless told otherwise, so it gets a fixed word. What still reaches W&B: the Python and library
# versions and the platform string (``linux-x86_64``), which the library offers no setting to drop (read from the offline run file, D-072).
WANDB_SETTINGS = {
    "x_disable_stats": True, "x_disable_meta": True, "x_disable_machine_info": True, "x_save_requirements": False,
    "disable_git": True, "disable_code": True, "save_code": False, "console": "off", "host": "autoresearch", "silent": True,
    "program": "autoresearch", "x_executable": "python",
}  # fmt: skip


def upload(request: dict[str, Any]) -> None:
    """Child side of ``wandb``: upload one run per item and print ``{trial, id}`` as soon as that run is finished.

    ``request`` holds ``entity``, ``project`` and ``items``, each ``{trial, id, config, summary, curves}``: ``id`` is the run id
    the lab chose (``<lab instance>--<trial id>``, :meth:`autoresearch.submission.Settings.wandb_run`), the run's name is the trial id,
    ``curves`` is the ``series`` read of the trial's training log (:func:`read_series`), ``config`` and ``summary`` are the lab's own
    records of the trial. W&B's run ids may not contain ``/``, a backslash, ``#``, ``?``, ``%`` or ``:``
    (https://docs.wandb.ai/models/ref/python/functions/init, ``id``; wandb 0.31.3's ``Settings.validate_run_id`` refuses ``:;,#?/'``);
    an instance name is lower-case letters, digits and single hyphens (:data:`autoresearch.agent.LAB_NAME`) and a trial id is ``T-`` and digits. The trial's measures are logged as ``train_log/<measure>``, never under the lab's own names.
    ``resume="allow"`` makes a second upload of a trial (a crash after the upload and before the lab wrote it down) continue
    the same run. The first failure ends the child with a traceback on standard error, so the first item without a line
    is the one that failed.
    """
    import wandb

    settings = wandb.Settings(**WANDB_SETTINGS)
    for item in request["items"]:
        rows: dict[int, dict[str, float]] = {}
        # The trial's names go under one prefix: the library copies each measure's last value into the summary when the run
        # ends, so a bare ``elapsed_s`` or ``scores`` would replace the lab's own number (review of D-072).
        for measure, curve in item["curves"].items():
            for step, value in curve["points"]:
                rows.setdefault(step, {})[f"train_log/{measure}"] = value
        with wandb.init(entity=request["entity"], project=request["project"], id=item["id"], name=item["trial"], config=item["config"], settings=settings, resume="allow") as run:  # fmt: skip
            for step in sorted(rows):
                run.log(rows[step], step=step)
            run.summary.update(item["summary"])
        print(json.dumps({"trial": item["trial"], "id": run.id}), flush=True)


def compose(request: dict[str, Any]) -> None:
    """Compose Hydra configurations at the commits of trials and print the value of the asked keys (D-211).

    ``request`` holds ``repo`` (the lab's clone), ``work`` (an empty folder the caller made and removes afterwards, so a killed child
    leaves nothing behind), ``keys`` (dotted Hydra keys) and ``items``, each ``{"trial", "commit", "config", "overrides"}``: ``config``
    is the primary file's path in the project (it has a folder) and ``overrides`` the trial's, as the launcher passes them. One line per
    item, in order: ``{"trial", "values"}`` (the keys the composed configuration holds, as the plain data of
    ``OmegaConf.to_container(resolve=False)``: an interpolation in a value stays its text,
    as in the ``.hydra/config.yaml`` Hydra writes; Hydra does resolve one in a defaults list, so the child runs with only ``PATH`` and ``LANG``
    and a ``detail`` shows neither) or ``{"trial", "error"}`` with one of the phrases :data:`COMPOSE_FILES`,
    :data:`COMPOSE_YAML`, :data:`COMPOSE_HYDRA` (with ``detail``: the first line of Hydra's message, at most :data:`COMPOSE_DETAIL` characters,
    printable characters only, the folder it composed in written ``<config>``, empty unless the error is Hydra's or OmegaConf's own; D-213), :data:`COMPOSE_NO_HYDRA`. The caller gives it the deadline of :data:`COMPOSE_BASE_S` and :data:`COMPOSE_ITEM_S`; it composes each item it is given, so the caller sends each distinct (commit, config, overrides) once.

    For each distinct (commit, config) the ``.yaml`` files below the config's folder are written to ``work`` from the clone (``git ls-tree``
    and one ``git cat-file --batch``, so no checkout filter, ``export-ignore`` or link is followed), if there are at most
    :data:`COMPOSE_FILES_MAX` (empty ones count), every one is a regular file (mode 100644 or 100755; a link or a submodule is refused),
    each at most :data:`CONFIG_BYTES` and together at most :data:`COMPOSE_BYTES`, and none holds an alias (as
    :func:`autoresearch.flow_tools.read_reported_config`: an alias can expand a small file very large) or nests deeper than
    :data:`COMPOSE_DEPTH` (both read from the parser's events, linear in the file's size). No student code runs: Hydra's ``compose``
    API only reads YAML, and ``hydra.searchpath=[]`` goes first, because Hydra takes the first one of that key.

    Hydra does not keep a path inside its config folder: a group override ``problem=../../../lab``, a defaults entry ``../../x`` or
    ``//abs/path``, and ``hydra.searchpath: [file://...]`` (measured, hydra-core 1.3.8) read a YAML file elsewhere, and an ``optional``
    entry shows by its effect whether a file exists, because Hydra only stats it. Two guards, in this order. (1) Every config path that
    reaches one of Hydra's two file sources (``file://`` and ``pkg://``) is refused, by its text and before any stat, if it is absolute or
    leaves the source's folder (the staged folder holds no link, so the text decides); the answer is the same error whether or not the
    target exists. (2) A backstop, an audit hook (PEP 578, https://peps.python.org/pep-0578/, ``sys.addaudithook`` and the ``open`` event
    of https://docs.python.org/3/library/audit_events.html; a hook cannot be removed) installed after Hydra is imported: it refuses every
    ``open`` outside ``work``, the folders of ``hydra``, ``omegaconf`` and ``antlr4``, and the standard library. ``serve`` never imports
    Hydra: this runs only in the child.
    """
    import yaml

    from autoresearch.git_fetch import (
        lab_git,  # imported before the hook: the package is not under sys.prefix when run from a checkout
    )

    repo, work, staged = Path(request["repo"]), Path(request["work"]).resolve(), {}
    try:
        import antlr4
        import hydra
        import omegaconf
        from hydra import compose as hydra_compose
        from hydra import initialize_config_dir
        from hydra._internal.config_repository import SourcesRegistry
        from hydra.core.plugins import Plugins
    except ImportError:  # the lab's Python lacks Hydra (``uv sync`` was not run): say so for every trial, never a traceback
        for item in request["items"]:
            print(
                json.dumps({"trial": item["trial"], "error": COMPOSE_NO_HYDRA}),
                flush=True,
            )
        return

    def guarded(original: Callable) -> Callable:
        def source_method(
            self: object, config_path: str, *args: object, **kwargs: object
        ) -> object:  # Hydra's repository passes ``config_path=``
            if Path(config_path).is_absolute() or os.path.normpath(config_path).split("/")[0] == "..":  # the text decides: nothing is statted  # fmt: skip
                raise PermissionError("the lab's configuration check reads no file outside the folder of its configuration")  # fmt: skip
            return original(self, config_path, *args, **kwargs)

        return source_method

    Plugins.instance()  # Hydra scans its plugins once and re-imports its core ones then, so the classes to patch are those it registers afterwards
    for source in (
        SourcesRegistry.instance().resolve("file"),
        SourcesRegistry.instance().resolve("pkg"),
    ):
        for name in ("load_config", "is_group", "is_config", "list"):
            setattr(source, name, guarded(getattr(source, name)))
    allowed = (work, *(Path(m.__file__).resolve().parent for m in (hydra, omegaconf, antlr4)), *(Path(sysconfig.get_path(n)).resolve() for n in ("stdlib", "platstdlib")), Path(os.devnull))  # fmt: skip

    def refuse_other_files(event: str, args: tuple) -> None:
        if event == "open" and not isinstance(args[0], int) and not any(Path(os.path.realpath(os.fsdecode(args[0]))).is_relative_to(a) for a in allowed):  # fmt: skip
            raise PermissionError(
                "the lab's configuration check reads no file outside its own folder"
            )

    sys.addaudithook(refuse_other_files)
    for item in request["items"]:
        where = item["commit"], item["config"]
        folder = Path(item["config"]).parent
        if where not in staged:
            try:
                listing = lab_git(
                    repo, "ls-tree", "-r", "-l", "-z", item["commit"], "--", str(folder)
                )
                files = [(head.split(), path) for head, _, path in (e.partition("\t") for e in listing.split("\0") if e) if path.endswith(".yaml")]  # fmt: skip
                # ``-l`` prints ``<mode> <type> <sha> <size>``; a file of mode 100644 or 100755 is a regular blob
                problem = COMPOSE_FILES if not files or len(files) > COMPOSE_FILES_MAX or any(h[0] not in ("100644", "100755") or int(h[3]) > CONFIG_BYTES or not path.startswith(f"{folder}/") or {".", ".."} & set(path.split("/")) for h, path in files) or sum(int(h[3]) for h, _ in files) > COMPOSE_BYTES else None  # fmt: skip
                data, pos = (b"", 0) if problem else (lab_git(repo, "cat-file", "--batch", raw=True, stdin="".join(f"{h[2]}\n" for h, _ in files)), 0)  # fmt: skip
                for head, path in [] if problem else files:
                    header = data[pos : pos + 100].partition(b"\n")[
                        0
                    ]  # ``<sha> blob <size>``, then the content and a newline
                    sha, kind, size = header.decode().split()
                    if (sha, kind, int(size)) != (head[2], "blob", int(head[3])):
                        raise ValueError("git answered with another object")
                    start, pos = (
                        pos + len(header) + 1,
                        pos + len(header) + 2 + int(size),
                    )
                    depth = 0
                    for event in yaml.parse(
                        data[start : start + int(size)].decode()
                    ):  # lazily: a hostile file is dropped at the first level too deep
                        depth += isinstance(event, yaml.SequenceStartEvent | yaml.MappingStartEvent) - isinstance(event, yaml.SequenceEndEvent | yaml.MappingEndEvent)  # fmt: skip
                        if isinstance(event, yaml.AliasEvent) or depth > COMPOSE_DEPTH:
                            problem = COMPOSE_YAML
                            break
                    if problem:
                        break
                    (work / item["commit"] / path).parent.mkdir(
                        parents=True, exist_ok=True
                    )
                    (work / item["commit"] / path).write_bytes(
                        data[start : start + int(size)]
                    )
                staged[where] = problem or work / item["commit"] / folder
            except Exception:
                staged[where] = COMPOSE_FILES
        if isinstance(staged[where], str):
            print(
                json.dumps({"trial": item["trial"], "error": staged[where]}), flush=True
            )
            continue
        try:
            with initialize_config_dir(
                config_dir=str(staged[where]), version_base="1.3"
            ):
                cfg = hydra_compose(
                    Path(item["config"]).name,
                    overrides=["hydra.searchpath=[]", *item["overrides"]],
                )
            tree, values = omegaconf.OmegaConf.to_container(cfg, resolve=False), {}
            for key in request["keys"]:
                try:
                    values[key] = reduce(
                        lambda node, part: node[part], key.split("."), tree
                    )
                except (
                    KeyError,
                    TypeError,
                    IndexError,
                ):  # not there: left out, as the lab's reading of a reported file does
                    pass
            print(json.dumps({"trial": item["trial"], "values": values}), flush=True)
        except Exception as error:  # the first line only, cut: ``submit_trial`` shows it to a student (D-213)
            first = str(error).split("\n")[0].replace(str(staged[where]), "<config>").replace(str(work), "<config>")  # fmt: skip
            for value in sorted({v for env in os.environ.values() for v in (env, *env.split(os.pathsep)) if len(v) >= 4}, key=len, reverse=True):  # fmt: skip
                first = first.replace(
                    value, "<environment>"
                )  # Hydra resolves ``${oc.env:...}`` in a defaults list, so a message can hold the child's PATH (D-213 review)
            detail = "".join(c for c in first if c.isprintable())[:COMPOSE_DETAIL] if type(error).__module__.split(".")[0] in ("hydra", "omegaconf") else ""  # an ``OSError`` names the lab's own files  # fmt: skip
            print(json.dumps({"trial": item["trial"], "error": COMPOSE_HYDRA, "detail": detail, "option_missing": type(error).__name__ == "MissingConfigException"}), flush=True)  # a group option Hydra cannot find may come from the program's own ``ConfigStore`` or a search path, which the child never reads (D-213 review)  # fmt: skip


def compose_lines(
    repo: Path, items: list[dict[str, Any]], keys: list[str]
) -> dict[str, dict[str, Any]]:
    """Run the ``compose`` child on ``items`` under the lab's deadline and return its answer line of each item, by its ``trial`` (D-211, D-213).

    The work folder is made here and removed after the child is reaped, so a killed child leaves nothing. An item the child did not
    answer (it was killed at the deadline, crashed, or printed more than the cap) gets ``{"error": <the lab's reason>}``; the child's
    standard error is logged then.

    Parameters
    ----------
    repo : pathlib.Path
        The lab's clone (``project/``).
    items : list of dict
        ``{"trial", "commit", "config", "overrides"}`` as :func:`compose` takes them, each distinct (commit, config, overrides) once.
    keys : list of str
        The dotted keys whose composed values are wanted (may be empty).
    """
    with tempfile.TemporaryDirectory(
        ignore_cleanup_errors=True
    ) as work:  # the child writes the YAML here
        child = Child({"op": "compose", "repo": str(repo), "work": work, "keys": keys, "items": items}, min(READ_TIMEOUT_S, COMPOSE_BASE_S + COMPOSE_ITEM_S * len(items)), output_cap=CONFIG_LINE_BYTES * len(items))  # fmt: skip
        child.wait()
        child.close()  # a child killed at its deadline is reaped before the folder goes
    if child.timed_out or child.returncode:
        logger.error("the compose child ended with code %s (killed: %s): %r", child.returncode, child.timed_out, child.stderr)  # fmt: skip
    ended = "its answer was larger than the lab reads" if len(child.buffer) > child.output_cap else "the lab's child gave no answer before its deadline"  # fmt: skip
    lines = {line["trial"]: line for line in child.lines}
    return {item["trial"]: lines.get(item["trial"], {"error": ended}) for item in items}


def diff(request: dict[str, Any]) -> None:
    """Child side of ``diff``: print one line per pair of ``request["items"]`` (``[base, commit]``), in order.

    ``request["repo"]`` is the lab's project clone and ``request["cap"]`` the characters of each change the caller shows. A line is
    ``{"base", "commit", "text"}``, the output of ``git diff --stat --patch <base> <commit>`` cut to ``cap + 1`` characters (one more than
    shown, so that the caller's own cut still marks it), or ``{"base", "commit", "error"}`` with the type name of the failure only (git's
    message holds a path); one pair that fails does not stop the next. Git is run by :func:`~autoresearch.git_fetch.lab_git` with
    ``max_bytes`` of 4 bytes per character, the most UTF-8 needs, so a huge change never fills this child's memory.
    """
    from autoresearch.git_fetch import lab_git

    for base, commit in request["items"]:
        line: dict[str, Any] = {"base": base, "commit": commit}
        try:
            line["text"] = lab_git(Path(request["repo"]), "diff", "--no-color", "--no-ext-diff", "--no-textconv", "--stat", "--patch", base, commit, "--", max_bytes=4 * (request["cap"] + 1))[: request["cap"] + 1]  # fmt: skip
        except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as error:
            line["error"] = type(error).__name__
        print(json.dumps(line), flush=True)


OPS = {
    "files": read_files,
    "usage": usage,
    "score": score,
    "compose": compose,
    "diff": diff,
    "wandb": upload,
}


def main() -> None:
    """Entry point of the child: read the request from standard input and run its operation."""
    request = json.load(sys.stdin)
    OPS[request["op"]](request)
