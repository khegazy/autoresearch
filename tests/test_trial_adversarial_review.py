"""Adversarial review of Track A (``node_memory_gib``, ``tree_usage``, the bounded logs and the ``out/`` watch of ``run_step``).

Each test failed on the code as reviewed (commits 2fefa14, 2b96815, 716cc92) and names in its
docstring the defect it pins down; all but the unlinked-file test pass since the fixes.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import errno
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from autoresearch import trial

from helpers import make_submission, running_job, write_file
from test_trial import (  # noqa: F401  (``lab`` is a fixture)
    MEMORY_MIB,
    OUTPUTS,
    kill_containers,
    lab,
    make_trial,
    supervise,
)

REPO = Path(trial.__file__).resolve().parents[1]


def wait_until(condition, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.02)


# --- SIGTERM after the step has ended -------------------------------------------------------

DRIVER = """\
import os, signal, sys
from pathlib import Path
sys.path.insert(0, {repo!r})
from autoresearch import trial
real, sent = trial.write_durable, []
def write_durable(path, text, mode=0o666):
    # SIGTERM lands just as the normal end writes ``exit``: after the handler was put back.
    if path.name == "exit" and not sent:
        sent.append(1)
        os.kill(os.getpid(), signal.SIGTERM)
    return real(path, text, mode)
trial.write_durable = write_durable
trial.run_step(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), int(sys.argv[4]), sys.argv[5:], poll_s=1.0)
"""


def test_a_sigterm_after_the_step_ended_still_leaves_an_exit_file(lab):  # noqa: F811
    """``run_step`` puts the old ``SIGTERM`` handler back *before* the final ``record(code, reason)``.

    A ``SIGTERM`` that lands in that window (Slurm's walltime signal, while the final logs and
    ``exit`` are fsynced) takes the default action: the supervisor dies with no ``exit`` file, and a
    trial that ended (here with code 0) is failed as ``walltime``/``no_exit`` at the job's end.
    """
    folder = make_trial(lab, overrides={"say": "hello"})
    done = subprocess.run(
        [sys.executable, "-c", DRIVER.format(repo=str(REPO)), str(lab["code"]), str(folder), str(lab["scratch"]), str(MEMORY_MIB), "--network=none", "--gpu"],
        capture_output=True, timeout=60,
    )  # fmt: skip
    assert (folder / "exit").exists(), (
        f"the supervisor died with {done.returncode} and wrote no exit file"
    )


def test_a_sigterm_while_waiting_for_a_leftover_pipe_records_the_steps_own_exit_code(
    lab,  # noqa: F811
):
    """The ``SIGTERM`` handler is still installed during the bounded reader join (up to ``poll_s``,
    30 s in a job), after ``step.wait`` already returned the step's code.

    A ``SIGTERM`` then writes ``exit_code: -15`` for a trial whose step ended with 0, so a trial that
    finished is recorded ``failed: nonzero_exit`` and charged as a failure.
    """
    (
        lab["log"] / "detach"
    ).touch()  # the fake podman exits at once; its container holds the pipes
    folder = make_trial(lab, overrides={"say": "hello", "sleep": 60})
    supervisor = subprocess.Popen(
        [sys.executable, "-I", trial.__file__, "step", str(lab["code"]), str(folder), str(lab["scratch"]), str(MEMORY_MIB), "--network=none", "--gpu"],
    )  # fmt: skip
    try:
        wait_until(lambda: (folder / "out" / "sleeping").exists())
        time.sleep(1.0)  # srun has returned 0; the supervisor waits for the readers
        supervisor.terminate()
        supervisor.wait(timeout=30)
    finally:
        supervisor.kill()
        kill_containers(lab)
    assert json.loads((folder / "exit").read_text())["exit_code"] == 0


# --- how a SIGTERM'd trial is classified ----------------------------------------------------


def test_a_trial_stopped_by_the_walltime_fails_as_walltime(tmp_path):
    """Spec Sec. 4 (state table, ``queued, running -> failed``): a trial at the walltime fails as
    ``walltime`` when Slurm reports a time limit (``design/submission.qmd`` line 261).

    The reviewed ``SIGTERM`` handler wrote ``exit`` with ``exit_code: -15``, and ``apply_files``
    turned any ``exit`` into ``nonzero_exit`` before ``settle_experiment`` looked at
    ``slurm_state``, so an agent was told its code failed when it ran out of time. The handler now
    writes no ``exit`` while the step runs (``test_trial.py``), so the file is absent here.
    (Adjusted from the reviewed version, which wrote the ``-15`` file and asserted the opposite
    end of the fix: submission cannot tell a SIGTERM exit from a failure by itself.)
    """
    sub_lab = make_submission(tmp_path)
    [trial_id], label = running_job(sub_lab, seeds=[0])
    write_file(sub_lab, trial_id, "started")
    sub_lab.sub.step()
    sub_lab.api.set(label, "failed", slurm_job_id="42", slurm_state="TIMEOUT", slurm_elapsed_s=60, slurm_nodes=1)  # fmt: skip
    sub_lab.sub.step()
    assert (sub_lab.sub.state(trial_id), sub_lab.sub.last[trial_id]["failure"]) == (
        "failed",
        "walltime",
    )


# --- the out/ watch -------------------------------------------------------------------------


def test_an_io_error_of_the_file_system_while_measuring_out_does_not_kill_and_charge_the_trial(
    lab,  # noqa: F811
    monkeypatch,
):
    """``run_step`` fails closed on *every* ``OSError`` of ``tree_usage``.

    The scorer, on the same tree, makes only the errors a trial can cause (``EACCES``, ``EPERM``,
    ``ENOENT``, ``ELOOP``, ``ENOTDIR``) its fault and keeps ``EIO`` and the rest a lab fault
    (``scorer.py`` around line 365; spec Sec. 4: ``lab_io`` is retried and not charged). A transient
    Lustre ``EIO``/``ESTALE`` at one check kills a healthy trial, which is then charged as
    ``nonzero_exit``.
    """
    calls = iter(
        [OSError(errno.EIO, "Input/output error")]
    )  # one transient error, then fine

    def measure(*args, **kwargs):
        error = next(calls, None)
        if error:
            raise error
        return (1, 0, 1, 0)

    monkeypatch.setattr(trial, "tree_usage", measure)
    folder = make_trial(lab, overrides={"sleep": 1})
    try:
        assert supervise(lab, [folder], monkeypatch) == {"T-000001": 0}
    finally:
        kill_containers(lab)


def test_a_failed_log_write_at_a_check_does_not_stop_the_watch(lab, monkeypatch):  # noqa: F811
    """The periodic ``record()`` in ``run_step``'s loop is not guarded: an ``OSError`` from
    ``write_durable`` (``EDQUOT``/``ENOSPC`` when the scratch quota is full, which is what the
    ``out/`` limit exists to prevent, or a Lustre ``EIO``) escapes ``run_step``.

    The supervisor then dies: no more ``out/`` checks, no kill, no cancel, no ``exit`` file; the
    container runs on to the walltime. Before Track A the logs were written by the shell and a full
    disk never stopped the supervisor.
    """
    real, calls = trial.write_durable, {"n": 0}

    def write_durable(path, text, mode=0o666):
        if (
            path.name in ("stdout.log", "stderr.log") and text
        ):  # not the two empty logs at start
            calls["n"] += 1
            if calls["n"] == 1:
                raise OSError(errno.EDQUOT, "Disk quota exceeded")
        return real(path, text, mode)

    monkeypatch.setattr(trial, "write_durable", write_durable)
    folder = make_trial(
        lab,
        outputs={**OUTPUTS, "max_entries": 50},
        overrides={"say": "hello", "files": 200, "sleep": 20},
    )
    monkeypatch.setattr(
        trial, "HOST_PATH", f"{lab['code'].parent / 'bin'}:/usr/bin:/bin"
    )
    steps, popen = [], subprocess.Popen

    def record_popen(*a, **k):
        steps.append(popen(*a, **k))
        return steps[-1]

    monkeypatch.setattr(subprocess, "Popen", record_popen)
    try:  # in this thread, so the escaping error fails the test itself
        code = trial.run_step(lab["code"], folder, lab["scratch"], MEMORY_MIB, ["--network=none", "--gpu"], poll_s=1.0)  # fmt: skip
    finally:
        kill_containers(lab)
        for step in steps:  # the step the escaping error left behind
            step.wait(timeout=30)
    assert code == -9
    assert json.loads((folder / "exit").read_text())["exit_code"] == -9


HOLE = """\
import os, sys, time
args = dict(a.split("=", 1) for a in sys.argv[1:])
out = args["hydra.run.dir"]
f = open(out + "/big.bin", "wb")
f.write(b"x" * 5000)
f.flush()
os.unlink(out + "/big.bin")  # the blocks stay used while the file is open
open(out + "/sleeping", "w").close()
time.sleep(2)
"""


@pytest.mark.xfail(
    strict=True,
    reason="known and not fixed: a name walk cannot see a file the trial unlinked but keeps open "
    "(docs/notes/issues/trial_disk_use_outside_names.md)",
)
def test_space_held_by_an_unlinked_open_file_in_out_counts_against_max_bytes(
    lab,  # noqa: F811
    monkeypatch,
):
    """``tree_usage`` adds up the ``st_size`` of the names it can see; a file that the trial
    keeps open after unlinking it has no name, so its blocks are never counted.

    A trial can thus fill the scratch quota (any amount, for its whole walltime) while ``out/``
    looks empty, which is exactly what Q-ENV-5 (a) was meant to stop
    (``issues/trial_output_is_unbounded_on_scratch.md``, now deleted as solved).
    """
    (lab["code"] / "hole.py").write_text(HOLE)
    folder = make_trial(
        lab,
        entry=[sys.executable, "hole.py"],
        outputs={**OUTPUTS, "max_bytes": 1000},
    )
    try:
        assert supervise(lab, [folder], monkeypatch) == {"T-000001": -9}
    finally:
        kill_containers(lab)


def test_tree_usage_counts_blocks_preallocated_past_the_end_of_a_file(tmp_path):
    """``fallocate(FALLOC_FL_KEEP_SIZE)`` reserves blocks on disk without changing ``st_size``.

    ``tree_usage`` sums ``st_size`` only, so a file of size 0 can hold any number of blocks of the
    quota. (Whether Lustre on the site honours ``KEEP_SIZE`` is not checked here: the local file
    system of the test does.)
    """
    libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
    root = tmp_path / "out"
    root.mkdir()
    fd = os.open(root / "held.bin", os.O_WRONLY | os.O_CREAT)
    try:
        held = 1 << 20
        if (
            libc.fallocate(fd, 1, ctypes.c_long(0), ctypes.c_long(held)) != 0
        ):  # 1: KEEP_SIZE
            pytest.skip(
                f"fallocate KEEP_SIZE unsupported here ({os.strerror(ctypes.get_errno())})"
            )
        info = os.fstat(fd)
        assert info.st_size == 0 and info.st_blocks * 512 >= held
    finally:
        os.close(fd)
    _, size, *_ = trial.tree_usage(root, 100, 1000, 8)
    assert size > 1000, "1 MiB of blocks held, 0 bytes counted"
