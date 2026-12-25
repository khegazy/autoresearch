"""A fake ``podman-hpc`` for the session tests: ``run``, ``container exists``, ``images``, ``ps`` and ``rm``.

State lives in ``$SCRATCH/fake_podman/`` (``SCRATCH`` is the cleaned environment's, so the
fake finds its folder the way the real one finds its image store). ``calls.jsonl`` gets one
line per call with the argument list and the names of the environment variables, so tests can
check the cleaned environment. ``run`` plays the part of the real command as far as the lab
manager sees it: it refuses a name in use, reads the ``--env-file`` (which must exist and be
readable when the container starts), writes ``containers/<name>.json``, starts the command that
follows ``agent`` (the fake ``claude``, found on ``PATH`` next to this script) with the home and
clone mounts as ``HOME`` and working folder, and removes the record when the command ends or
the process is signalled. Control files: ``fail_next`` (a count of starts that fail with
podman's transient network-helper error) and ``fail_always`` (text of a permanent failure), ``delay`` (seconds before a start) and
``rm_delay`` (seconds before ``rm`` signals the container).
Like the real one (measured on Perlmutter), a start that fails in the network helper first
creates the container, which exists in state ``created`` for a moment before ``--rm`` removes it.
"""

import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

from process_alive import (
    alive,
    orphaned,
)  # written next to this program by ``conftest.write_fake``

HERE = Path(__file__).resolve().parent
ROOT = Path(os.environ["SCRATCH"]) / "fake_podman"
CREATED_S = 0.3  # how long a container whose start fails exists in state "created"
# The form podman prints in a tmux pane (measured 2026-12-15): the netlink line alone.
TRANSIENT = "netlink: Unexpected sequence number (0 != 35)"


def save(name, info):
    """Write a container record whole (rename), so a concurrent reader never sees half of it."""
    path = ROOT / "containers" / f"{name}.json"
    temporary = path.with_name(f".{name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(info))
    os.replace(temporary, path)


def record(name):
    try:
        info = json.loads((ROOT / "containers" / f"{name}.json").read_text())
    except FileNotFoundError:
        return None
    return info if alive(info["pid"]) else None


def run(args):
    parent = os.getppid()  # the pane's wrapper, in the lab; the test, in a helper
    name = args[args.index("--name") + 1]
    (ROOT / "containers").mkdir(exist_ok=True)
    if record(name) is not None:
        print(
            f'Error: creating container storage: the container name "{name}" is already in use',
            file=sys.stderr,
        )
        return 125
    for control, text in (("fail_next", TRANSIENT), ("fail_always", None)):
        path = ROOT / control
        if path.exists():
            if control == "fail_next":
                left = int(path.read_text())
                path.write_text(str(left - 1)) if left > 1 else path.unlink()
            created = {"pid": os.getpid(), "status": "created"}
            save(name, created)
            time.sleep(CREATED_S)
            (ROOT / "containers" / f"{name}.json").unlink(missing_ok=True)
            print(text or path.read_text(), file=sys.stderr)
            return 126
    if (ROOT / "delay").exists():
        time.sleep(float((ROOT / "delay").read_text()))
    env_file = args[args.index("--env-file") + 1]
    secret = dict(
        line.split("=", 1) for line in Path(env_file).read_text().splitlines()
    )
    volumes = {
        v.split(":")[1]: v.split(":")[0]
        for v in (args[i + 1] for i, a in enumerate(args) if a == "-v")
    }
    variables = dict(args[i + 1].split("=", 1) for i, a in enumerate(args) if a == "-e")
    # The agents' containers run a ``bash -c`` wrapper; the stand-in's (spec Section 1.3) runs the image's command directly.
    image = next(i for i, a in enumerate(args) if a.startswith("localhost/"))
    command = (
        args[args.index("agent", args.index("-c")) + 1 :]
        if "-c" in args
        else args[image + 1 :]
    )
    env = {
        "PATH": f"{HERE}:/usr/bin:/bin",
        **variables,
        **secret,
        "HOME": volumes["/home/agent"],
    }
    info = {
        "pid": os.getpid(),
        "status": "running",
        "args": args,
        "env": env,
        "volumes": volumes,
        "command": command,
        "env_file_mode": oct(os.stat(env_file).st_mode & 0o777),
    }
    child, signalled = None, []

    def stop(
        *_,
    ):  # a signal that comes before the command runs (``podman rm`` right after ``ps`` says "running") must not leave it behind
        signalled.append(True)
        if child is not None:
            child.terminate()

    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, stop)
    save(name, info)
    child = subprocess.Popen(
        command, env=env, cwd=volumes.get("/work", volumes["/home/agent"])
    )
    if signalled:
        child.terminate()
    while True:
        try:
            status = child.wait(0.05)
            break
        except subprocess.TimeoutExpired:
            if orphaned(
                parent
            ):  # the pane that ran this client ended: nobody is left to signal it, so the container ends too
                child.kill()
    (ROOT / "containers" / f"{name}.json").unlink(missing_ok=True)  # --rm
    return status


def main(argv):
    with (ROOT / "calls.jsonl").open("a") as log:
        log.write(json.dumps({"argv": argv, "env": sorted(os.environ)}) + "\n")
    if argv[0] == "run":
        return run(argv[1:])
    if argv[:2] == ["container", "exists"]:
        return 0 if record(argv[2]) is not None else 1
    if (
        argv[0] == "images"
    ):  # images --digests --format ...: the lines of the file ``images`` (a test writes them), one per image
        print(
            (ROOT / "images").read_text() if (ROOT / "images").exists() else "", end=""
        )
        return 0
    if (
        argv[0] == "ps"
    ):  # ps --all --format {{.Names}}|{{.State}} [--filter name=<regex>]: the names, or states, of the containers that match
        pattern = (
            argv[argv.index("--filter") + 1].removeprefix("name=")
            if "--filter" in argv
            else ""
        )
        folder = ROOT / "containers"
        for file in sorted(folder.glob("*.json")) if folder.exists() else []:
            if (info := record(file.stem)) is not None and re.search(
                pattern, file.stem
            ):
                print(info["status"] if "{{.State}}" in argv else file.stem)
        return 0
    if argv[0] == "rm":
        name, wait = argv[-1], int(argv[argv.index("--time") + 1])
        if (
            ROOT / "rm_delay"
        ).exists():  # a slow ``rm``: the container goes on for a while after ``rm`` is called
            time.sleep(float((ROOT / "rm_delay").read_text()))
        info = record(name)
        if info is not None:
            os.kill(info["pid"], signal.SIGTERM)
            deadline = time.monotonic() + wait
            while alive(info["pid"]) and time.monotonic() < deadline:
                time.sleep(0.05)
            if alive(info["pid"]):
                os.kill(info["pid"], signal.SIGKILL)
            (ROOT / "containers" / f"{name}.json").unlink(missing_ok=True)
            print(name)
        return 0
    print(f"fake podman-hpc: unsupported command {argv}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    ROOT.mkdir(
        parents=True, exist_ok=True
    )  # a lab that no test built a podman folder for
    sys.exit(main(sys.argv[1:]))
