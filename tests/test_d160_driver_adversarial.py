"""Adversarial tests of the rehearsal driver's D-160 abort and lease (``tests/rehearsal/run.py``).

Each test states a behaviour the driver should have and fails while it lacks it.
"""

from __future__ import annotations

import json
import time

import pytest

from test_rehearsal_driver import argv, prepared, rig, rr  # noqa: F401  (fixtures)

# Each test shows a defect found in review (D-160); strict, so a fix turns it into a failure to remove the mark.
pytestmark = pytest.mark.xfail(
    strict=True, reason="D-160 review: a defect not yet fixed"
)


@pytest.fixture
def started(prepared):  # noqa: F811
    rr.marker(prepared.ctx, "start")
    return prepared


def test_a_rerun_after_a_failure_with_serve_gone_can_go_on(started, monkeypatch):
    """``flow`` kills ``serve`` on purpose (case 1) and starts it again on a rerun. If the stage fails while ``serve`` is down,
    ``abort``'s pause fails (``paused: false``); the rerun then calls ``resume`` unconditionally, which fails the same way,
    so the stage can never be rerun until someone deletes ``flow.failed.json`` by hand."""
    serve_up = [False]

    def lab_cli(ctx, command, *args, **kw):
        if not serve_up[0]:
            raise rr.StageError(
                f"`autoresearch {command}` failed (1): no lab manager runs on this host"
            )
        return ""

    monkeypatch.setattr(rr, "lab_cli", lab_cli)
    monkeypatch.setitem(
        rr.STAGES,
        "flow",
        lambda ctx: (_ for _ in ()).throw(rr.StageError("case 1: timed out")),
    )
    with pytest.raises(SystemExit, match="case 1"):
        rr.main(argv(started, "flow"))
    assert rr.marked(started.ctx, "flow.failed")["paused"] is False
    ran = []
    monkeypatch.setitem(
        rr.STAGES, "flow", lambda ctx: ran.append(1)
    )  # the real stage would start serve again here
    try:
        rr.main(argv(started, "flow"))
    except SystemExit as error:
        pytest.fail(f"the rerun was refused: {error}")
    assert ran == [1]


def test_the_lease_does_not_end_the_lab_under_a_stage_that_is_still_making_progress(
    started, monkeypatch
):
    """The deadline moves only when a stage begins. A stage whose waits each succeed but together last longer than
    ``LEASE_HOURS`` (phase 2 has about 17 waits of up to 20 minutes, 60 after commit 5dc6f34) has its lab cleaned up
    by the lease while the driver is still waiting on it."""
    monkeypatch.setattr(rr, "LEASE_HOURS", 0.3 / 3600)  # 0.3 s

    def long_stage(ctx):
        for n in range(3):  # three waits that each succeed after 0.2 s
            at = time.monotonic()
            rr.expect(
                ctx,
                f"wait {n}",
                lambda at=at: time.monotonic() - at > 0.2,
                20,
                poll=0.01,
            )  # 20 minutes = 0.4 s in the rig
        deadline = json.loads((ctx.root / "driver" / "deadline.json").read_text())[
            "deadline"
        ]
        assert deadline > time.time(), (
            "the lease's deadline passed while the stage was still progressing"
        )

    monkeypatch.setitem(rr.STAGES, "flow", long_stage)
    rr.main(argv(started, "flow"))


def test_the_lease_survives_a_deadline_file_read_while_it_is_being_written(
    started, monkeypatch
):
    """``main`` writes ``deadline.json`` with ``write_text`` (truncate, then write); a lease that reads it in between gets
    an empty file, raises, and dies, leaving the rehearsal with no dead-man's switch."""
    ctx = started.ctx
    ctx.state.mkdir(parents=True, exist_ok=True)
    (ctx.root / "driver" / "lease.pid").write_text(
        "1\n"
    )  # not this process: the lease stops at its first look
    (ctx.root / "driver" / "deadline.json").write_text("")
    monkeypatch.setattr(rr, "LEASE_POLL_S", 0.01)
    rr.lease(ctx)  # must not raise
