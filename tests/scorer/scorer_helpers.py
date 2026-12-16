"""Helpers shared by the scorer tests: ``.npy`` files, a blocking-call guard, a tiny evaluator."""

import io
import json
import struct
import sys
import textwrap
import threading
from pathlib import Path

import numpy as np
from autoresearch import scorer, scoring, trial


def npy_bytes(array: np.ndarray) -> bytes:
    """Return what ``np.save`` writes for ``array`` (no pickle allowed)."""
    buffer = io.BytesIO()
    np.save(buffer, array, allow_pickle=False)
    return buffer.getvalue()


def forged_npy(
    shape: object,
    data: bytes = b"",
    descr: str = "<f8",
    fortran: bool = False,
    version: int = 1,
) -> bytes:
    """Return a ``.npy`` file with the declared ``shape`` and ``descr`` and the given raw data."""
    header = f"{{'descr': '{descr}', 'fortran_order': {fortran}, 'shape': {shape!r}, }}"
    size = 2 if version == 1 else 4
    pad = -(10 + (size - 2) + len(header) + 1) % 64
    header = (header + " " * pad + "\n").encode("latin1")
    return (
        b"\x93NUMPY"
        + bytes([version, 0])
        + struct.pack("<H" if size == 2 else "<I", len(header))
        + header
        + data
    )


def run_with_timeout(function, *args, seconds: float = 5.0):
    """Run ``function`` in a thread; fail the test if it blocks (a FIFO would block a reader)."""
    box: dict = {}

    def target() -> None:
        try:
            box["value"] = function(*args)
        except BaseException as error:
            box["error"] = error

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    thread.join(seconds)
    assert not thread.is_alive(), (
        "the call blocked: it opened a FIFO or followed a link"
    )
    if "error" in box:
        raise box["error"]
    return box["value"]


EVALUATOR = textwrap.dedent(
    """
    import numpy as np

    def evaluate(arrays, trial, refs):
        (array,) = arrays.values()
        if array.shape != (4,):
            raise ValueError(f"shape {array.shape} is not (4,)")
        if trial["seed"] == 99:
            raise RuntimeError("an evaluator bug")
        return {"cases": {"c": {"mse": float(((array - np.arange(4.0)) ** 2).mean())}},
                "checks": {"refs": 1.0 if refs is not None else 0.0}}
    """
)


REPO = Path(scorer.__file__).resolve().parents[1]
OUTPUTS = {
    "format": "npy",
    "files": ["pred.npy"],
    "max_bytes": 100_000,
    "max_entries": scorer.MAX_ENTRIES,
    "max_depth": scorer.MAX_DEPTH,
}
FLAGS = ["--network=none"]

FAKE_PODMAN = f"""#!{sys.executable}
import json, os, subprocess, sys, time
sys.path.insert(0, {str(REPO)!r})
from autoresearch import scorer
log, argv = "@LOG@", sys.argv[1:]
with open(f"{{log}}/call_{{time.time_ns()}}.json", "w") as f:
    json.dump({{"argv": argv, "env": dict(os.environ)}}, f)
if argv[0] == "rm":  # the lab removes the container by name after a timeout
    with open(f"{{log}}/pid") as f:
        os.kill(int(f.read()), 9)
    sys.exit(0)
runs = len([n for n in os.listdir(log) if n.startswith("run_")])
open(f"{{log}}/run_{{runs}}", "w").close()
modes = open(f"{{log}}/modes").read().split()
mode = modes[min(runs, len(modes) - 1)]
mounts, it = {{}}, iter(argv)
for a in it:
    if a == "-v":
        src, dst = next(it).split(":")[:2]
        mounts[dst] = src
request = json.load(sys.stdin)
if mode == "hang":  # a "container" that outlives its client, as podman's does
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
    open(f"{{log}}/pid", "w").write(str(child.pid))
    time.sleep(60)
if mode == "crash":
    print("Traceback: boom", file=sys.stderr)
    sys.exit(3)
if mode == "silent":
    sys.exit(0)
if mode == "slow":
    open(f"{{log}}/t0_{{request['trial_id']}}", "w").write(str(time.time()))
    time.sleep(0.4)
    open(f"{{log}}/t1_{{request['trial_id']}}", "w").write(str(time.time()))
scorer.score_outputs(
    request, in_dir=mounts["/in"], eval_dir=mounts["/eval"], refs_dir=mounts.get("/refs"),
    result_dir=mounts["/result"],
)
if mode == "two_files":
    open(mounts["/result"] + "/extra.txt", "w").write("x")
if mode == "huge":
    open(mounts["/result"] + "/result.json", "w").write(" " * (2 << 20))
if mode == "lie_version":
    path = mounts["/result"] + "/result.json"
    result = json.load(open(path))
    result["evaluator_version"] = "some-other-version"
    open(path, "w").write(json.dumps(result))
if mode == "link_result":
    os.remove(mounts["/result"] + "/result.json")
    os.symlink("/etc/hostname", mounts["/result"] + "/result.json")
"""


def make_trial(box, trial_id="T-000001", prediction=(0.0, 1.0, 2.0, 4.0), **kw):
    kw = {
        "template": "stub", "image": "localhost/img:tag", "entry": [sys.executable, "stub.py"],
        "seed_key": "seed", "seed": 3, "steps_key": "steps", "steps": 10, "outputs": OUTPUTS,
        "overrides": {}, **kw,
    }  # fmt: skip
    folder = trial.write_inputs(box.trials, trial_id, **kw)
    if prediction is not None:
        (folder / "out" / "pred.npy").write_bytes(npy_bytes(np.array(prediction)))
    return folder


def score(box, trial_id="T-000001", **kw):
    kw = {
        "eval_src": box.root / "eval", "evaluator": "ev.py", "version": "v1", "lab": "testlab",
        "podman_scratch": box.root / "podman", "flags": FLAGS, "timeout_s": 30, **kw,
    }  # fmt: skip
    return scoring.score_trial(
        box.trials / trial_id, box.state / "runs" / trial_id / "scores", **kw
    )


def stored(box, trial_id="T-000001", version="v1"):
    return json.loads(
        (box.state / "runs" / trial_id / "scores" / f"{version}.json").read_text()
    )
