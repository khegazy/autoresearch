"""A fake ``tmux`` for the session tests: just the commands the lab manager uses.

State lives next to the socket path given with ``-S``: ``<socket folder>/fake_tmux/<session>.json``
(pid of the pane's wrapper, ``dead``, ``status``, ``remain``), ``<session>.out`` (the pane's
text), ``<session>.clients`` (one line per attached client; tests write it) and ``<session>.in`` (a FIFO that
is the pane command's standard input; ``send-keys`` writes to it). Like the real
tmux server, the panes outlive the process that created them: each pane is a detached wrapper
that runs the command, writes its output and exit status, and (without ``remain-on-exit``)
removes the session. ``new-session`` of an existing name fails as the real one does.

A pane outlives the ``tmux`` client that made it but not the test run: ``conftest.no_process_outlives_the_tests`` puts the
worker's pid in ``AUTORESEARCH_TEST_WORKER``, and when that process has ended with no teardown (the run was interrupted, and
execnet killed the worker), the wrapper kills its whole process group, the command and the children that share it (``serve``'s
trial steps, a container's ``claude``). Each pane is a session of its own, so nothing else would ever end it (25-26 Dec 2026:
panes and ``podman-hpc`` left with parent 1 for hours on a login node). Without the variable nothing is killed.
"""

import contextlib
import fcntl
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from process_alive import (
    alive,
)  # written next to this program by ``conftest.write_fake``


@contextlib.contextmanager
def locked(folder):
    """Hold the fake server's one lock: ``new-session``, the panes and ``kill-session`` all
    read, change and write the same files, and on a busy machine they interleave."""
    with (folder / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def save(path, info):
    """Write a session's state whole (rename), so a concurrent reader never sees half of it."""
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(info))
    os.replace(temporary, path)


def pane(folder, name, command):
    """The detached wrapper: run ``command``, record how it ended."""
    state = folder / f"{name}.json"
    out = (folder / f"{name}.out").open("ab")
    keys = (folder / f"{name}.in").open(
        "r+b", buffering=0
    )  # typed keys (send-keys); read-write, so it never ends
    child = subprocess.Popen(command, stdout=out, stderr=out, stdin=keys)
    with locked(folder):
        info = json.loads(state.read_text())
        info["child"] = child.pid
        save(state, info)
    signal.signal(signal.SIGHUP, lambda *a: child.terminate())
    worker = int(
        os.environ.get("AUTORESEARCH_TEST_WORKER", 0)
    )  # 0: not under the test fixture
    while True:
        try:
            status = child.wait(0.1)
            break
        except subprocess.TimeoutExpired:
            if worker and not alive(
                worker
            ):  # the worker is gone, so no teardown will come
                os.killpg(
                    os.getpgrp(), signal.SIGKILL
                )  # the wrapper is its session's leader: this ends it too
    with locked(folder):
        try:
            info = json.loads(state.read_text())
        except FileNotFoundError:  # kill-session removed the session
            return
        if info["remain"]:
            info.update(dead=True, status=status)
            save(state, info)
        else:
            state.unlink(missing_ok=True)


def main(argv):
    if argv[0] == "--pane":
        pane(Path(argv[1]), argv[2], argv[3:])
        return 0
    assert argv[0] == "-S", argv
    folder = Path(argv[1]).parent / "fake_tmux"
    folder.mkdir(exist_ok=True)
    command, args = argv[2], argv[3:]

    def session_of(target):
        assert target.startswith("=") and target.endswith(
            (":", "")
        )  # exact match, as the lab uses
        return target[1:].rstrip(":")

    def load(name):
        try:
            return json.loads((folder / f"{name}.json").read_text())
        except FileNotFoundError:
            return None

    if command == "new-session":
        name = args[args.index("-s") + 1]
        before, rest = args[: args.index("--")], args[args.index("--") + 1 :]
        end = rest.index(";") if ";" in rest else len(rest)
        remain = "remain-on-exit" in rest[end:]
        with locked(folder):  # the pane cannot touch the state until it holds the pid
            if load(name) is not None:
                print(f"duplicate session: {name}", file=sys.stderr)
                return 1
            if not (folder / f"{name}.in").exists():
                os.mkfifo(folder / f"{name}.in")
            wrapper = subprocess.Popen(
                [sys.executable, __file__, "--pane", str(folder), name, *rest[:end]],
                start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, cwd=before[before.index("-c") + 1] if "-c" in before else None,
            )  # fmt: skip  # ``-c``: the start directory
            save(folder / f"{name}.json", {"dead": False, "status": None, "remain": remain, "child": None, "pid": wrapper.pid})  # fmt: skip
        return 0
    if command == "list-sessions":  # -F '#{session_name}': one name per line
        for state in sorted(folder.glob("*.json")):
            print(state.stem)
        return 0
    if command in {
        "list-panes",
        "capture-pane",
        "kill-session",
        "list-clients",
        "send-keys",
    }:
        name = session_of(args[args.index("-t") + 1])
        info = load(name)
        if info is None:
            print(f"can't find session: {name}", file=sys.stderr)
            return 1
        if command == "list-panes":
            dead = info["dead"] or not alive(info["pid"])
            fmt = args[args.index("-F") + 1]
            status = "" if info["status"] is None else str(info["status"])
            print(
                fmt.replace("#{pane_dead_status}", status)
                .replace("#{pane_dead}", "1" if dead else "0")
                .replace(
                    "#{pane_pid}", str(info["child"] or "")
                )  # the pane's command, as tmux gives it
            )
        elif command == "capture-pane":
            print((folder / f"{name}.out").read_text(errors="replace"))
        elif (
            command == "send-keys"
        ):  # ``-l`` literal text, or key names (only ``Enter`` is known)
            literal, keys = (
                "-l" in args,
                [a for a in args[args.index("-t") + 2 :] if a != "-l"],
            )
            with (folder / f"{name}.in").open("wb", buffering=0) as fifo:
                fifo.write(
                    "".join(
                        "\n" if k == "Enter" and not literal else k for k in keys
                    ).encode()
                )
        elif command == "list-clients":
            clients = folder / f"{name}.clients"
            print(clients.read_text() if clients.exists() else "", end="")
        else:
            try:
                os.killpg(info["pid"], signal.SIGHUP)
            except ProcessLookupError:
                pass
            time.sleep(0.2)
            with locked(folder):
                for suffix in ("json", "out", "clients", "in"):
                    (folder / f"{name}.{suffix}").unlink(missing_ok=True)
        return 0
    print(f"fake tmux: unsupported command {command}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
