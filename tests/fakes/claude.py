"""A fake ``claude`` for the session tests: the session rules of Claude Code, and nothing else.

It follows the two rules the lab manager's choice of ``--session-id`` or ``--resume`` rests on
(Claude Code 2.1.336 documents both flags; that a clash is an error is the lab's assumption,
``docs/design/sessions.qmd``): ``--session-id`` of a session that exists is an error, and so
is ``--resume`` of one that does not. A session is the file
``$HOME/.claude/projects/-work/<uuid>.jsonl``. It writes ``$HOME/claude_run.json`` (its
argument list and the variables of its environment) and then waits to be signalled.

``claude -p /usage ...`` (the lab's own usage reading, WP9c; format UNVERIFIED, no real token was
available) prints ``$HOME/usage_output.txt`` and exits 0, or exits 1 if the file is missing; it
writes ``$HOME/usage_run.json`` (argument list, environment, working folder) first, atomically.

Started with ``--settings`` and neither ``--session-id`` nor ``--resume`` it is the lab's usage probe (see below).
"""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from process_alive import (
    orphaned,
)  # written next to this program by ``conftest.write_fake``

home = Path(os.environ["HOME"])
args = sys.argv[1:]
parent = os.getppid()


def write_atomically(path, text):
    """Write a state file whole (a temporary file, then rename), so a reader never sees half of it."""
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(text)
    os.replace(temporary, path)


if args[:1] == ["-p"]:
    write_atomically(
        home / "usage_run.json",
        json.dumps({"args": args, "env": dict(os.environ), "cwd": os.getcwd()}),
    )
    output = home / "usage_output.txt"
    if not output.exists():
        print("error: not logged in", file=sys.stderr)
        sys.exit(1)
    sys.stdout.write(output.read_text())
    sys.exit(0)
new = next((a.split("=", 1)[1] for a in args if a.startswith("--session-id=")), None)
old = next((a.split("=", 1)[1] for a in args if a.startswith("--resume=")), None)
projects = home / ".claude" / "projects"
exists = lambda uuid: any(projects.glob(f"*/{uuid}.jsonl"))  # noqa: E731
if new and exists(new):
    print(f"Error: Session ID {new} is already in use.", file=sys.stderr)
    sys.exit(1)
if old and not exists(old):
    print(f"No conversation found with session ID: {old}", file=sys.stderr)
    sys.exit(1)
if not (new or old) and "--settings" in args:
    # The lab's usage probe (``control.probe_session_reading``): an interactive session with no session flag. It
    # answers every line typed into it by appending to a transcript and running the status line of ``--settings``
    # with the ``rate_limits`` of ``$HOME/probe_limits.json`` (a test writes it; without it the session stays silent).
    # ``$HOME/probe_run.json`` holds its arguments and environment.
    write_atomically(
        home / "probe_run.json",
        json.dumps({"args": args, "env": dict(os.environ), "cwd": os.getcwd()}),
    )
    status_line = json.loads(args[args.index("--settings") + 1])["statusLine"][
        "command"
    ]
    transcript = home / ".claude" / "projects" / "-probe" / "probe.jsonl"
    transcript.parent.mkdir(parents=True, exist_ok=True)
    print("fake claude ready", flush=True)
    for line in sys.stdin:
        with transcript.open("a") as session:
            session.write(json.dumps({"type": "reply", "to": line.strip()}) + "\n")
        if (home / "probe_limits.json").exists():
            event = {
                "transcript_path": str(transcript),
                "rate_limits": json.loads((home / "probe_limits.json").read_text()),
            }
            subprocess.run(  # noqa: S602 - as Claude Code runs a status line: the command through a shell
                status_line,
                shell=True,
                input=json.dumps(event),
                text=True,
                check=False,
            )
    sys.exit(0)
if (
    home / "transcript_delay"
).exists():  # a test: the transcript is written late, as on a loaded machine
    time.sleep(float((home / "transcript_delay").read_text()))
(projects / "-work").mkdir(parents=True, exist_ok=True)
with (projects / "-work" / f"{new or old}.jsonl").open("a") as session:
    session.write(json.dumps({"type": "start", "resumed": bool(old)}) + "\n")
write_atomically(
    home / "claude_run.json",
    json.dumps({"args": args, "env": dict(os.environ), "cwd": os.getcwd()}),
)
signal.signal(signal.SIGTERM, lambda *a: sys.exit(143))
while not orphaned(
    parent
):  # the container ended without signalling it (its ``podman run`` was killed): nothing else would end it
    time.sleep(0.1)
