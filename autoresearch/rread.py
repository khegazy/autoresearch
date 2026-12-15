"""R-READ step 6 (interface spec Sec. 9): work on files a trial wrote runs in a child process that ``serve`` can kill.

A read stuck on a stalled file system (Lustre) cannot be interrupted in the process that
made it, so ``serve`` never reads the files of a trial itself. :class:`Child` starts the
lab's Python with ``-I`` (no ``PYTHON*`` variable, no user site, no working folder on
``sys.path``) and a minimal environment, gives it one JSON request on standard input (a file) and reads
JSON lines back. At its deadline ``serve`` sends ``SIGKILL`` to its process group (the child leads one) and stops waiting: a child stuck in an
uninterruptible read ends only when the read returns, and nobody joins it.

Three operations (:data:`OPS`), each a function of the request that runs *in the child*:

* ``files``: read named files (by default ``started`` and ``exit``) of several folders (one
  line per folder, so the one a stall interrupted is the first without a line); the 30 s of
  :data:`READ_TIMEOUT_S` apply to the whole batch. The watchdog reads the agents'
  ``.lab/usage.json`` the same way.
* ``usage``: measure each running agent's clone and home together
  (:func:`autoresearch.trial.tree_usage`); one line per agent, same deadline for the batch.
* ``score``: score one trial (:func:`autoresearch.scoring.score_trial`), staging the evaluator
  export first (for a hidden kind with the private repository's ``evaluator/`` laid over it). It writes the score record itself and prints nothing; the deadline is the
  caller's, because the scorer container legitimately runs for minutes.

The child imports :mod:`autoresearch` from the folder this file is in, so it works whether the
package is installed or only on ``PYTHONPATH`` of its parent.
"""

from __future__ import annotations

import contextlib
import errno
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import IO, Any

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
    {"trial_dir", "scores_dir", "eval_src", "refs_src", "podman_scratch"}
)


class Child:
    """A child process of ``serve`` with one request in and JSON lines out, killed at its deadline.

    Parameters
    ----------
    request : dict
        JSON-serializable; ``request["op"]`` names the function of :data:`OPS` the child runs.
    timeout_s : float
        Seconds from now until :meth:`poll` kills the child.

    Attributes
    ----------
    timed_out : bool
        The child was killed at its deadline (or for printing more than :data:`OUTPUT_CAP` bytes).
    stderr : str
        The last 400 bytes it wrote to standard error; set when it has ended.
    lines : list of dict
        The complete JSON lines it has printed so far (a partial last line is not shown).
    returncode : int or None
        Its exit code; ``None`` while it runs, or after a kill it has not yet been reaped for.
    """

    def __init__(self, request: dict[str, Any], timeout_s: float) -> None:
        self.errors: IO[bytes] = tempfile.TemporaryFile()
        with (
            tempfile.TemporaryFile() as given
        ):  # a file, not a pipe: a child that never reads cannot block the write
            given.write(json.dumps(request).encode())
            given.seek(0)
            env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8"}
            self.proc = subprocess.Popen(  # noqa: S603  (the lab's own Python and code)
                CHILD, stdin=given, stdout=subprocess.PIPE, stderr=self.errors, env=env, close_fds=True, start_new_session=True,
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
                len(self.buffer) <= OUTPUT_CAP
                and time.monotonic() <= self.deadline
                and (chunk := os.read(self.fd, 1 << 16))
            ):
                self.buffer += chunk
        except BlockingIOError:
            pass
        self.timed_out = not ended and (
            time.monotonic() > self.deadline or len(self.buffer) > OUTPUT_CAP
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
        """Send ``SIGKILL`` to the child and everything it started (it leads its own session, so a ``podman-hpc run`` it made dies too), also after the child itself ended."""
        # Ref: POSIX.1-2017, Base Definitions, Sec. 4.14 "Process ID Reuse"
        # (https://pubs.opengroup.org/onlinepubs/9699919799/basedefs/V1_chap04.html): "A process
        # group ID shall not be reused by the system until the process group lifetime ends." So
        # while any member of the group lives, the leader's pid still names this group. Once the
        # group is empty and the child reaped, the pid could in principle be reused by a new group
        # leader; that needs the pid counter to wrap around in between, which is accepted.
        with contextlib.suppress(ProcessLookupError):
            os.killpg(self.proc.pid, signal.SIGKILL)

    def close(self) -> None:
        """Kill the child if it runs and reap it (``serve``'s shutdown and the tests; waits at most 5 s)."""
        self.kill()
        with contextlib.suppress(subprocess.TimeoutExpired):
            self.proc.wait(timeout=5)
        self.poll()


def read_files(request: dict[str, Any]) -> None:
    """Child side of ``files``: print one line ``{trial, found, bad, io}`` per folder.

    ``request["names"]`` maps a label to the path of a file below the folder (default:
    ``started`` and ``exit``); ``trial`` is the caller's label for the folder (a trial or an
    agent id). ``found`` maps each label to its parsed JSON object; ``bad`` lists files
    that R-READ refused or that are not a JSON object (a fact about the file, logged by the
    caller); ``io`` is set to the message of an ``OSError`` other than "not found" (``EIO``, a
    stale handle: a fault of the file system, not of the trial) and ends that trial's reads.
    """
    from autoresearch.scorer import (
        read_file,  # the light child imports only what an op needs
    )

    for item in request["items"]:
        line: dict[str, Any] = {
            "trial": item["trial"],
            "found": {},
            "bad": [],
            "io": None,
        }
        for name, parts in request.get("names", {"started": ["started"], "exit": ["exit"]}).items():  # fmt: skip
            try:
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
    """Child side of ``score``: stage the evaluator export if it is missing, then call ``score_trial``."""
    from autoresearch import scoring

    scoring.HOST_PATH = request[
        "host_path"
    ]  # the parent's, so a test's fake podman-hpc is found
    private = request.get("private")  # a hidden kind: [private repository, its commit]
    scoring.stage_evaluator(
        Path(request["repo"]),
        request["commit"],
        Path(request["kwargs"]["eval_src"]),
        private and (Path(private[0]), private[1]),
    )
    scoring.score_trial(**{k: Path(v) if k in PATH_KEYS and v is not None else v for k, v in request["kwargs"].items()})  # fmt: skip


OPS = {"files": read_files, "usage": usage, "score": score}


def main() -> None:
    """Entry point of the child: read the request from standard input and run its operation."""
    request = json.load(sys.stdin)
    OPS[request["op"]](request)
