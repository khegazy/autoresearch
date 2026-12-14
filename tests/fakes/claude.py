"""A fake ``claude`` for the session tests: the session rules of Claude Code, and nothing else.

It follows the two rules the lab manager's choice of ``--session-id`` or ``--resume`` rests on
(Claude Code 2.1.336 documents both flags; that a clash is an error is the lab's assumption,
``docs/design/sessions.qmd``): ``--session-id`` of a session that exists is an error, and so
is ``--resume`` of one that does not. A session is the file
``$HOME/.claude/projects/-work/<uuid>.jsonl``. It writes ``$HOME/claude_run.json`` (its
argument list and the variables of its environment) and then waits to be signalled.
"""

import json
import os
import signal
import sys
import time
from pathlib import Path

home = Path(os.environ["HOME"])
args = sys.argv[1:]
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
(home / "claude_run.json").write_text(
    json.dumps({"args": args, "env": dict(os.environ), "cwd": os.getcwd()})
)
signal.signal(signal.SIGTERM, lambda *a: sys.exit(143))
while True:
    time.sleep(0.1)
