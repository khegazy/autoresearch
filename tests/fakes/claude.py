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
"""

import json
import os
import signal
import sys
import time
from pathlib import Path

home = Path(os.environ["HOME"])
args = sys.argv[1:]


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
(projects / "-work").mkdir(parents=True, exist_ok=True)
with (projects / "-work" / f"{new or old}.jsonl").open("a") as session:
    session.write(json.dumps({"type": "start", "resumed": bool(old)}) + "\n")
write_atomically(
    home / "claude_run.json",
    json.dumps({"args": args, "env": dict(os.environ), "cwd": os.getcwd()}),
)
signal.signal(signal.SIGTERM, lambda *a: sys.exit(143))
while True:
    time.sleep(0.1)
