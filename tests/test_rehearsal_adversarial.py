"""Adversarial tests of the dress rehearsal's driver (``tests/rehearsal/run.py``), written to fail before the fixes.

Each test states the rule it checks. They use the rig of ``tests/test_rehearsal_driver.py``: a made-up test lab, the
fake podman-hpc, tmux and Slurm, and a recorder in place of the lab's own commands. Nothing here starts a lab, a
container or a job.
"""

# ruff: noqa: F811  (the fixtures rig and prepared are imported from test_rehearsal_driver and named as arguments)
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from test_rehearsal_driver import (  # noqa: F401 - rig and prepared are fixtures
    argv,
    lab_after_case_1,
    prepared,
    rig,
    rr,
)

# ------------------------------------------------------------------------------------------- the root


def test_remove_root_refuses_a_root_that_no_preflight_of_the_rehearsal_made(rig):
    """``cleanup --remove-root`` deletes a folder only if the rehearsal's own preflight checked it (a mistyped ``--root``
    such as the home folder or the scratch root must never be deleted: cleanup needs no earlier stage)."""
    precious = rig.tmp / "precious"
    precious.mkdir()
    (precious / "thesis.tex").write_text("years of work")
    with pytest.raises(SystemExit, match="preflight"):
        rr.main(["cleanup", "--root", str(precious), "--source", str(rig.source), "--remove-root"])  # fmt: skip
    assert (precious / "thesis.tex").read_text() == "years of work"


def test_preflight_refuses_a_root_that_already_holds_files(rig):
    """The rehearsal needs a folder of its own: ``--root`` must be new or empty, since ``--remove-root`` later deletes it whole."""
    rig.ctx.root.mkdir(parents=True)
    (rig.ctx.root / "notes.txt").write_text("not the rehearsal's")
    with pytest.raises(rr.StageError, match="holds files"):
        rr.preflight(rig.ctx)


@pytest.mark.parametrize("inside", ["worktree", "podman"])
def test_preflight_refuses_a_root_inside_the_code_or_the_podman_store(rig, inside):
    """``--root`` receives a copy of the hidden case set: never inside the public repository's worktree (one ``git add -A`` away
    from a push) nor inside the podman store that every lab of the owner shares."""
    rig.ctx.root = (rig.worktree if inside == "worktree" else rig.podman) / "rehearsal"
    with pytest.raises(rr.StageError, match="overlaps"):
        rr.preflight(rig.ctx)


# ---------------------------------------------------------------------------------------------- cleanup


def test_cleanup_refuses_to_run_on_a_node_where_serve_does_not_run(prepared):
    """The containers, the tmux server and the sockets folder exist only on serve's login node: a cleanup elsewhere must
    stop and say so, not cancel the jobs under a live lab and print "cleanup done"."""
    rig = prepared
    rig.ctx.state.mkdir(parents=True, exist_ok=True)
    (rig.ctx.state / "serve.lock").write_text(json.dumps({"host": "another-node", "pid": 4242, "process_start": 1, "sockets": "/tmp/ar-0123456789abcdef", "started_at": "2026-12-15T00:00:00Z"}))  # fmt: skip
    rig.slurm.set(**{"squeue.out": "101 thelab-rehearsal--visible-1.1 RUNNING\n"})
    with pytest.raises(SystemExit, match="another login node"):
        rr.main(argv(rig, "cleanup"))
    assert rig.slurm.calls("scancel") == []


def test_cleanup_cancels_the_jobs_even_when_the_labs_stop_command_hangs(
    prepared, monkeypatch
):
    """A lab whose control socket does not answer is the case cleanup exists for: the jobs and containers must still go."""
    rig, sockets = prepared, prepared.tmp / "ar-eeeeeeeeeeeeeeee"
    sockets.mkdir()
    pid = rig.serve(sockets)
    rig.container("rehearsal--postdoc")
    rig.slurm.set(**{"squeue.out": "101 thelab-rehearsal--visible-1.1 RUNNING\n"})

    def hung(ctx, command, *args, **kwargs):
        raise rr.StageError(f"`{command}` did not end within 300 s")

    monkeypatch.setattr(rr, "lab_cli", hung)
    rr.cleanup(rig.ctx)
    assert (
        rig.slurm.calls("scancel") == ["scancel 101"]
        and "rehearsal--postdoc" not in rig.containers()
    )
    assert rig.run_count("kill", "-TERM", str(pid)) == 1


def test_cleanup_keeps_the_text_of_each_pane_before_it_ends_the_sessions(prepared):
    """serve logs only to its tmux pane: cleanup must save each pane of the rehearsal before killing its session, or the
    diagnosis of a failed run is gone."""
    rig, sockets = prepared, prepared.tmp / "ar-ffffffffffffffff"
    sockets.mkdir()
    (sockets / "tmux.sock").write_text("")
    rr.marker(rig.ctx, "start", sockets=str(sockets))
    subprocess.run(["tmux", "-S", f"{sockets}/tmux.sock", "new-session", "-d", "-s", "rehearsal--serve", "--", "sh", "-c", "echo agent student1-g1 was not resumed; sleep 60"], check=True)  # fmt: skip
    out = sockets / "fake_tmux" / "rehearsal--serve.out"
    rr.expect(
        rig.ctx,
        "the pane printed",
        lambda: out.exists() and "not resumed" in out.read_text(),
        20,
    )
    rr.cleanup(rig.ctx)
    saved = list((rig.ctx.root / "driver" / "panes").glob("rehearsal--serve*"))
    assert saved and "not resumed" in saved[0].read_text()


# ------------------------------------------------------------------------------------------------ reruns


def test_a_rerun_of_flow_after_case_1_does_not_wait_again_for_the_step_9_jobs(
    prepared, monkeypatch
):
    """A stage that timed out is run again (the runbook): after case 1 the student jobs have ended and the killed serve is
    gone, so a rerun must not wait for them again; it goes on from where the lab is."""
    rig = prepared
    lab_after_case_1(rig, monkeypatch, nudged=False)
    with pytest.raises(rr.StageError, match="step 13b"):
        rr.flow(rig.ctx)
    rig.slurm.set(**{"squeue.out": ""})  # the jobs of step 9 have ended
    rig.agent_record("postdoc", stop_reason="nudge", stopped_mid_turn=False)
    rig.journal("postdoc", "13b-nudged")
    rr.flow(rig.ctx)
    assert rig.run_count("kill", "-KILL") == 1


def test_a_rerun_of_recover_after_the_pause_ended_does_not_wait_for_the_pause_again(
    prepared, monkeypatch
):
    """Case 3 asserts the pause once: a rerun after the owner's ``resume`` (the pause is over) must not wait for it again."""
    rig, ctx = prepared, prepared.ctx
    rr.marker(ctx, "kill-container", died=0, at="2026-12-15T00:00:00Z")
    rig.event("agent.died", "student2-g1", "student2-g1 died and was started again")
    rig.container("rehearsal--student2-g1")
    rig.journal("student2-g1", "resume", at="2999-01-01T00:00:00Z")
    for agent in rr.CAST:
        rig.agent_record(agent)
    real_expect = rr.expect

    def expect(ctx_, what, *rest, **kwargs):
        found = real_expect(ctx_, what, *rest, **kwargs)
        if what.startswith(
            "case 2: its record runs"
        ):  # student1's status line reached the lab: every agent is paused, the stand-in too
            for agent in rr.CAST:
                rig.agent_record(agent, state="paused", stop_reason="usage")
            (ctx.state / "pause.json").write_text(json.dumps({"cause": "usage"}))
        return found

    monkeypatch.setattr(rr, "expect", expect)
    with pytest.raises(rr.StageError, match="pause is gone"):
        rr.recover(ctx)  # the owner's `resume` is slow: the stage times out
    assert rig.lab_commands == [("resume",)]
    (ctx.state / "pause.json").unlink(
        missing_ok=True
    )  # the resume has happened by the time the lead runs the stage again (the rig's own resume removes it)
    for agent in rr.CAST:
        rig.agent_record(agent)
    monkeypatch.setattr(rr, "expect", real_expect)
    rr.recover(ctx)
    assert rig.lab_commands == [("resume",)]


def test_a_rerun_of_restore_after_the_agents_run_again_does_not_wait_for_them_to_be_stopped(
    prepared, monkeypatch
):
    """Case 4 is asserted once: a rerun after the restart (step 21 timed out) must go on to step 21, not wait for stopped agents."""
    rig, ctx = prepared, prepared.ctx
    sockets = rig.tmp / "ar-9999999999999999"
    sockets.mkdir()
    backups = Path(rr.raw(ctx.private)["paths"]["backup_dir"])
    whole = b'{"messages": [1, 2, 3, 4, 5, 6, 7, 8]}'
    (backups / "2026-12-15" / "visible").mkdir(parents=True)
    (backups / "2026-12-15" / "MANIFEST.json").write_text("{}")
    (backups / "2026-12-15" / "visible" / "messages.json").write_bytes(whole)
    live = ctx.lab / "project" / ".the_lab" / "messages.json"
    live.parent.mkdir(parents=True)
    live.write_bytes(whole)
    for agent in rr.CAST:
        rig.agent_record(
            agent,
            state="stopped",
            stop_reason="owner_stop",
            stopped_mid_turn=agent == "standin",
        )

    def lab_command(ctx_, command, *args, **kwargs):
        rig.lab_commands.append((command, *args))
        if command == "restore":
            live.write_bytes(whole)
            (backups / "lost" / "t").mkdir(parents=True)
            (backups / "lost" / "t" / "record.json").write_text('{"completed": true}')
        if command == "start":
            rig.serve(sockets)
        if command == "resume":
            for agent in rr.CAST:
                rig.agent_record(agent)

    monkeypatch.setattr(rr, "lab_cli", lab_command)
    with pytest.raises(rr.StageError, match="step 21"):
        rr.restore(ctx)
    with pytest.raises(rr.StageError, match="step 21"):
        rr.restore(ctx)
    assert rig.run_count("kill") == 0  # the restarted serve is not killed again


# -------------------------------------------------------------------------------- jobs, charge, failures


def test_prepare_caps_the_jobs_the_charge_and_the_nominations_at_what_the_plan_needs(
    prepared,
):
    """The lab's own gates are the hard stop that holds while no stage runs: at most 2 jobs at once, a site budget of the
    plan's bound (about 1 node-hour, plan Section 6.3) and one nomination."""
    settings = rr.raw(prepared.ctx.private)
    assert settings["jobs"]["total_max"] == 2
    assert (
        settings["budget"]["project"] == {settings["lab"]["site"]: rr.MAX_NODE_HOURS[1]}
        and rr.MAX_NODE_HOURS[1] <= 1.0
    )
    assert settings["budget"]["problem"]["full_evals"] == 1
    rr.validate_instance(prepared.ctx)  # the lab's models accept them


def test_a_wait_stops_once_the_lab_has_made_more_jobs_than_the_plan_allows(prepared):
    """The driver counts the lab's jobs (one ``trial.experiment`` per batch and attempt; a restart may write one again) and
    stops every wait past the plan's 9 (Section 6.3), telling the lead to run cleanup."""
    rig = prepared
    for number in range(1, rr.MAX_JOBS[1] + 1):
        rig.event("trial.experiment", f"B-{number:03d}", attempt=1)
    rig.event(
        "trial.experiment", "B-001", attempt=1
    )  # serve restarted and found the same experiment again
    assert rr.expect(rig.ctx, "anything", lambda: True, 1)
    rig.event("trial.experiment", "B-001", attempt=2)
    with pytest.raises(rr.StageError, match="cleanup"):
        rr.expect(rig.ctx, "anything", lambda: True, 1)
    rig.ctx.phase = 2  # phase 2's checkers and noise and planted runs make more jobs: its bound is higher
    assert rr.MAX_JOBS[2] > 10 and rr.expect(rig.ctx, "anything", lambda: True, 1)


def test_a_program_the_lab_stopped_for_crashing_stops_the_wait_with_its_last_words(
    prepared,
):
    """A program that dies before it can write FAILED (a bad interpreter, an import that fails) is revived, then stopped as
    ``crash_loop``: the wait must stop at once and show the lab's ``agent.died`` text, not time out without a reason."""
    rig = prepared
    rig.agent_record("postdoc", state="stopped", stop_reason="crash_loop")
    rig.event(
        "agent.died",
        "postdoc",
        "postdoc died and was stopped after repeated deaths: ModuleNotFoundError: lab_hook",
    )
    with pytest.raises(rr.StageError, match="ModuleNotFoundError: lab_hook"):
        rr.expect(rig.ctx, "anything", lambda: True, 1)


def test_start_waits_until_every_scripted_program_has_begun(prepared, monkeypatch):
    """Four containers that exist say nothing about the programs inside: ``start`` must see each program's own mark (its
    ``~/.rehearsal`` folder) before the long waits of ``flow`` begin."""
    rig = prepared
    rig.serve(rig.tmp / "ar-1111111111111111")
    for agent in rr.CAST:
        rig.container(rr.lab_name(rr.INSTANCE, agent))
    rig.event(
        "lab_manager.restarted",
        "rehearsal",
        "the lab manager restarted; 0 of 4 agents were not resumed",
    )
    (rig.ctx.lab / "standin" / "home" / "materials").mkdir(parents=True)
    monkeypatch.setattr(rr, "lab_cli", lambda *a, **k: "")
    with pytest.raises(rr.StageError, match="program"):
        rr.start(rig.ctx)
    for agent in rr.CAST:
        rr.folder_of(rig.ctx, agent).mkdir(parents=True)
    assert rr.start(rig.ctx)["sockets"]


def test_a_scripted_read_of_a_journal_skips_the_line_the_lab_is_still_appending(
    tmp_path,
):
    """The stand-in polls the notebook's ``decisions.jsonl`` while the lab appends to it: a last line without its newline is an
    unfinished write (``durable.read_jsonl``'s rule), not a reason for the program to stop itself with ``FAILED``."""
    import agent as scripted

    (tmp_path / "decisions.jsonl").write_text(
        '{"kind": "config_reload", "by": "stand_in"}\n{"kind": "appro'
    )
    ctx = scripted.Context(
        agent="standin",
        roots={"notebook": tmp_path},
        folder=tmp_path / ".rehearsal",
        work=tmp_path,
    )
    answer = scripted.act(
        ctx, {"name": "x", "read": "decisions.jsonl", "under": "notebook"}
    )
    assert answer["records"] == [{"kind": "config_reload", "by": "stand_in"}]
