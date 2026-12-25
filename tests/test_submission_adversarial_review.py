"""Adversarial review of branch ``build/09b2-submission``: each test fails on the code as reviewed.

Each test names the defect it pins down in its docstring; the product code is left unfixed.
"""

from __future__ import annotations

import contextlib
import os
import signal
import sys
import threading
import time

import httpx
from autoresearch import rread, submission
from autoresearch.records import Alert, write_record
from autoresearch.trial import utc_now

from helpers import (
    Clock,
    cancel,
    cap_config,
    gone,
    make_submission,
    submit,
    wait_for,
    write_file,
)
from test_submission_holds import SHARED, with_project

# --- follow(): a refused cancel of an all-cancelled experiment ---------------------------------


def test_a_refused_cancel_of_an_all_cancelled_experiment_does_not_stop_the_rest_of_the_step(
    tmp_path,
):
    """``follow`` calls ``.raise_for_status()`` on ``POST .../cancel`` with no ``try``.

    A 4xx (the experiment moved on between the read and the cancel) or a connection error
    escapes ``step()``, so retries, approvals, promotion, launch and scoring are skipped on
    every pass for as long as the experiment stays ``queued``. Every other ``the_lab.api`` call
    of the step is guarded; this one is not.
    """
    lab = make_submission(tmp_path)
    [a] = (t["id"] for t in submit(lab, seeds=[0])["trials"])
    lab.sub.step()  # e1 is created, queued, no Slurm job yet
    cancel(lab, a)
    route = lab.api.client._transport.handler

    def refuse_cancel(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith("/cancel"):
            return httpx.Response(409, json={"detail": "not cancellable now"})
        return route(request)

    lab.api.client._transport.handler = refuse_cancel
    [b] = (t["id"] for t in submit(lab, seeds=[1])["trials"])  # a new batch, approved
    with contextlib.suppress(httpx.HTTPError):
        lab.sub.step()
    assert "e2" in lab.api.experiments, (
        "the launch of the other batch was skipped by the cancel error"
    )
    assert lab.sub.state(b) == "approved"


# --- charges(): a cancelled member of a packed batch in the shared QOS -------------------------


def test_a_batch_joined_after_a_cancel_is_charged_as_the_shared_job_it_runs_as(
    tmp_path,
):
    """``charges`` sizes a batch by *all* its trials, cancelled ones included, but ``launch`` asks for the live ones.

    Spec Sec. 4 (``pending -> cancelled``): "The trial is removed from its batch". Here two
    seeds wait for company (shared QOS, ``max_gpus`` 2, 4 GPUs per node), one is cancelled and a
    third seed joins. The job is launched with 2 GPUs in the shared QOS (share 1/2), but
    ``charges`` uses ``node_share(3) == 1`` and charges a whole node: twice the job's reserved
    size, which gate 7 then counts against the pool, the student and the site.
    """
    clock = Clock()
    lab = make_submission(
        tmp_path,
        lab_changes=cap_config(packing__wait_minutes=5),
        site_changes=SHARED,
        clock=clock,
    )
    first, second = (t["id"] for t in submit(lab, seeds=[0, 1])["trials"])
    cancel(lab, first)
    [third] = (t["id"] for t in submit(lab, seeds=[2])["trials"])
    batch = lab.sub.runs[second].batch
    assert lab.sub.runs[third].batch == batch  # joined the waiting batch
    clock.advance(minutes=6)
    lab.sub.step()
    meta = lab.api.experiments["e1"]["meta"]
    assert (
        meta["slurm_options"]["qos"] == "shared" and meta["requirements"]["units"] == 2
    )
    seconds = lab.sub.walltime([second])
    trials = lab.sub.batches()[batch]
    assert sum(lab.sub.charges(trials).values()) <= lab.sub.job_milli(seconds, 2), (
        "a 2-GPU shared job is charged as a whole node"
    )


# --- alert_holds(): the tree "cache" -------------------------------------------------------------


def test_one_promote_lists_each_commit_once_for_the_alert_check(tmp_path, monkeypatch):
    """``trees.setdefault(commit, tree_entries(repo, commit))`` evaluates ``tree_entries`` every time.

    The docstring says ``trees`` caches ``git ls-tree`` per pass; ``setdefault`` computes its
    default eagerly, so every batch runs ``git ls-tree`` twice per open alert (on Lustre, under
    the lab's lock, each step). Two batches of one commit should list two commits, not four.
    """
    lab = with_project(tmp_path)
    lab.commit(**{"other.py": "y = 2\n"})
    write_record(lab.notebook, Alert(id="AL-0001", originator="postdoc", created_at=utc_now(), scope={"paths": ["model.py"]}, reason="a bug", main_commit=lab.main))  # fmt: skip
    submit(lab, seeds=[0, 1, 2, 3])  # a full batch
    submit(lab, seeds=[4])  # a second batch of the same commit
    calls = []
    real = submission.tree_entries
    monkeypatch.setattr(
        submission,
        "tree_entries",
        lambda repo, rev: calls.append(rev) or real(repo, rev),
    )
    lab.sub.promote()
    assert len(lab.sub.batches()) == 2
    assert len(calls) == len(set(calls)) == 2, calls


# --- read_files(): a stall on a trial that is not yet queued -------------------------------------

HANGING_READER = (
    "import json, os, sys, time\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from autoresearch import rread\n"
    "request = json.load(sys.stdin)\n"
    "for item in request['items']:\n"
    "    if os.path.exists(os.path.join(item['folder'], 'hang')):\n"
    "        time.sleep(3600)  # a read stuck on a stalled file system\n"
    "    rread.read_files({**request, 'items': [item]})\n"
)


def test_a_stall_in_the_folder_of_an_approved_trial_does_not_starve_the_reads_of_running_trials(
    tmp_path, monkeypatch
):
    """``follow`` reads the folders of ``approved`` and ``submit_unknown`` trials too, but ``apply_files`` counts a stall only for ``queued``/``running`` ones.

    So a trial whose folder stalls while its batch waits for Slurm never gets ``io_stalls``,
    keeps sorting first, and the child is killed on it every pass: no trial after it is ever
    read (each pass also holds the lab lock for the whole read timeout).
    """
    monkeypatch.setattr(
        rread, "READ_TIMEOUT_S", 3.0
    )  # the running trial's reader must print its line within it, even on a slow runner
    monkeypatch.setattr(rread, "CHILD", [sys.executable, "-I", "-c", HANGING_READER, str(rread.ROOT)])  # fmt: skip
    lab = make_submission(tmp_path)
    [a] = (t["id"] for t in submit(lab, seeds=[0])["trials"])
    lab.sub.step()  # e1: approved, no Slurm job yet
    [b] = (t["id"] for t in submit(lab, seeds=[1])["trials"])
    lab.sub.step()  # e2
    lab.api.set("e2", "running", slurm_job_id="43", slurm_state="RUNNING")
    lab.sub.step()
    assert (lab.sub.state(a), lab.sub.state(b)) == ("approved", "queued")
    (lab.root / "trials" / a / "hang").write_text("")
    write_file(lab, b, "started")
    for _ in range(3):
        lab.sub.step()
    assert lab.sub.state(b) == "running", (
        "the running trial's files were never read past the stalled approved one"
    )


# --- rread.Child: the output cap and the deadline -----------------------------------------------


def test_a_child_that_prints_without_end_is_killed_at_the_cap_and_poll_returns(
    monkeypatch,
):
    """``poll`` reads ``while chunk := os.read(...)`` and checks the cap and the deadline only after the loop.

    A child that writes faster than one ``os.read`` drains keeps the loop from ever seeing
    ``EAGAIN``: ``poll`` never returns, the buffer grows without bound (measured: 36 MB in 8 s,
    with quadratic ``bytes +=`` copying), and the 1 MiB cap and the deadline are never applied.
    ``serve`` would hang under the lab's lock.
    """
    monkeypatch.setattr(rread, "CHILD", [sys.executable, "-c", "import os\nb = b'x' * (1 << 20)\nwhile True: os.write(1, b)"])  # fmt: skip
    child = rread.Child({"op": "x"}, 2)
    waiter = threading.Thread(target=child.wait, daemon=True)
    waiter.start()
    waiter.join(30)
    hung, size = waiter.is_alive(), len(child.buffer)
    with contextlib.suppress(ProcessLookupError):
        os.killpg(
            child.proc.pid, signal.SIGKILL
        )  # ends the writer, so the reader thread ends too
    waiter.join(30)
    assert not hung, f"poll did not return within 10 s (buffer {size} bytes)"
    assert child.timed_out and size <= rread.OUTPUT_CAP + (1 << 16)


def test_close_kills_what_the_child_started_even_after_the_child_itself_ended(
    monkeypatch,
):
    """``kill`` skips ``killpg`` once the leader has exited, so a ``podman-hpc run`` left by a scorer child that died survives.

    The child leads its own session to make that kill possible (``kill``'s docstring). The guard
    "a reaped pid may belong to another process" does not hold while the group has members:
    Linux keeps a pid that is still some process's group id. A surviving scorer container also
    breaks "one scorer at a time", since ``score`` then starts the next trial's child.
    """
    monkeypatch.setattr(rread, "CHILD", [sys.executable, "-c", "import subprocess; p = subprocess.Popen(['sleep', '300']); print(p.pid, flush=True)"])  # fmt: skip
    child = rread.Child({"op": "x"}, 30)
    child.wait()
    orphan = int(child.buffer.split()[0])
    try:
        child.close()
        time.sleep(0.5)
        assert gone(orphan), "the child's own process group outlived close()"
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.kill(orphan, signal.SIGKILL)
        wait_for(lambda: gone(orphan), "the orphan to end", timeout=10)
