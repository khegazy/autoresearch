"""Run ``serve`` in this process and kill it after a chosen cold-start step (proof S16).

``python serve_driver.py <private repo> <sockets folder> <kill after step or 0> [command...]``.
Each finished step number is written to ``<sockets>/step``; after the chosen step the process
kills itself with SIGKILL, so no cleanup runs, as when a login node loses the process.
"""

import asyncio
import os
import signal
import sys
from pathlib import Path

from autoresearch.lab_manager import serve

private, sockets, kill_after = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])


def after_step(step: int) -> None:
    (sockets / "step").write_text(str(step))
    if step == kill_after:
        os.kill(os.getpid(), signal.SIGKILL)


asyncio.run(
    serve(private, sockets, after_step=after_step, agent_command=sys.argv[4:] or None)
)
