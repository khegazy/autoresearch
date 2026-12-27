# ruff: noqa: F811  (the fixture ``rig`` is imported from another test file and named as an argument)
"""Adversarial review of package Z4 (the Phase 2 rehearsal): tests meant to fail on the defects found.

Each test began as ``xfail(strict=True)`` with the id of its finding in the review report; the fixes made them pass and the marks
were removed. The defects and numbers here are made up, like those of
``test_rehearsal_phase2.py``; nothing is read from the private repository.

R-S1 to R-S4 are secrecy findings (what a lab agent or the stand-in could learn); R-C1 to R-C8 are the others.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import build_roles
import pytest
from autoresearch.lab_manager import PUBLIC_REPO
from autoresearch.records import (
    Approach,
    Audit,
    Intent,
    Investigation,
    Report,
    Request,
    Review,
)

import agent
from test_rehearsal_driver import (  # noqa: F401  (``rig`` is a fixture)
    argv,
    private_folder,
    rig,
    rr,
)

PLANTER = rr.PLANTER


# ------------------------------------------------------------------------------------------------ secrecy


def test_the_scripted_program_prints_no_step_name_to_its_pane(tmp_path, capsys):
    """D-147: an ``agent.died`` event carries the last pane text (``Control.watchdog``: ``text[-120:]``) to the journal and the stand-in, so
    the scripted command must print nothing that marks it as scripted. ``agent.journal`` prints ``[<id>] <step> <state> <saved>`` for every
    step and ``agent.fail`` exits with ``FAILED <id> step <name>: ...``: both name the planter's step in its pane."""
    ctx = SimpleNamespace(agent=PLANTER, folder=tmp_path, now=lambda: 0.0)
    agent.journal(ctx, "F4-nominate", "done", {"f4_commit": "0" * 40})
    with pytest.raises(SystemExit) as ended:
        agent.fail(ctx, {"name": "F4-nominate"}, "expected review_failed")
    pane = capsys.readouterr().out + str(ended.value)
    assert "F4-nominate" not in pane and "FAILED" not in pane, pane


def test_the_successor_of_a_scripted_slot_finds_the_slots_scenario_in_its_role_file():
    """D-147 keys ``lab_manager.scripted`` by slot so that the slot's successors stay scripted; the role file built by
    ``build_private_role_file`` is keyed by the id of the agent it was built for, and ``scenario_of`` (D-190) finds the scenario of the slot
    for a later generation instead of raising ``KeyError`` or idling."""
    steps = [{"name": "a", "idle": True}]
    assert agent.scenario_of({PLANTER: steps}, PLANTER) == steps
    assert agent.scenario_of({PLANTER: steps}, "student3-g2") == steps
    assert agent.scenario_of({PLANTER: steps}, "student4-g1") == [
        {"name": "quiet", "idle": True}
    ]


def test_build_private_role_file_refuses_the_repository_when_imported_through_a_symlink(
    tmp_path,
):
    """``build_roles.PUBLIC_REPO`` is ``Path(__file__).parent.parents[1]`` without ``resolve()``, while each checked path is resolved. On
    a host where the home folder is a symbolic link (``$HOME`` on the build's site is one), a ``build_roles`` imported through the link
    compares a resolved path with an unresolved root, and an output file inside the public repository is written."""
    link = tmp_path / "link"
    link.symlink_to(PUBLIC_REPO, target_is_directory=True)
    private = tmp_path / "private"
    private.mkdir()
    (private / "p.json").write_text(
        json.dumps(
            {
                "agent": PLANTER,
                "role": "student",
                "steps": [{"name": "a", "idle": True}],
            }
        )
    )
    probe = PUBLIC_REPO / "tests" / "rehearsal" / f"_review_probe_{os.getpid()}"
    code = (
        "import sys; sys.path[:0] = [sys.argv[1], sys.argv[4]]; import build_roles\n"
        "try:\n    build_roles.build_private_role_file(__import__('pathlib').Path(sys.argv[2]), __import__('pathlib').Path(sys.argv[3]))\n"
        "    print('WRITTEN')\nexcept ValueError:\n    print('REFUSED')\n"
    )
    try:
        done = subprocess.run([sys.executable, "-I", "-c", code, str(link / "tests" / "rehearsal"), str(private), str(probe / "x.md"), str(link)], capture_output=True, text=True, check=True)  # fmt: skip
    finally:
        if probe.exists():
            for child in probe.iterdir():
                child.unlink()
            probe.rmdir()
    assert done.stdout.strip() == "REFUSED", done.stdout + done.stderr


def test_with_a_private_planter_the_other_students_role_file_does_not_name_the_planter(
    rig,
):
    """With ``--private-scenarios`` the slot ``student3`` runs the private role file, yet ``prepare`` still writes the public planter's
    scenario into ``roles/student.md``, the file mounted at ``/opt/lab/role.md`` in student1's and student2's containers: they can read
    that ``student3-g1`` is a scripted planter (its steps are named ``F1-report``, ``go-F1``, ...)."""
    rr.main(argv(rig, "preflight"))
    rr.main(
        argv(
            rig,
            "prepare",
            "--phase",
            "2",
            "--private-scenarios",
            str(private_folder(rig.tmp)),
        )
    )
    assert PLANTER not in (rig.ctx.root / "roles" / "student.md").read_text()


# ------------------------------------------------------------------------------------------------ the in-process test


def test_the_in_process_test_checks_every_row_of_the_plan_but_the_site_only_rows():
    """``z_plan.md`` Section 3.2: every row has an in-process check, except the rows listed as site-only,
    which are only T1, T2 and T3 (they need the private planter's planted methods and hidden arms)."""
    from test_rehearsal_phase2 import ROWS, SITE_ONLY

    assert SITE_ONLY == ("T1", "T2", "T3") and not set(SITE_ONLY) & set(ROWS)

    rows = {
        "OV",
        "F1(a)",
        "F1(b)",
        "F2",
        "F3(a)",
        "F3(b)",
        "F4",
        "F5(a)",
        "F5(b)",
        "F6",
        "X1",
    }
    assert rows <= set(ROWS), sorted(rows - set(ROWS))


# ------------------------------------------------------------------------------------------------ the driver's stage phase2


# Row OV's events (D-203, D-217): IN-0002's "same approach" notice on its match IN-0001, the closing of the overlap request R-0001, then the
# first trial of AP-0001 (built on IN-0002).
OV_CLOSED = {
    "event": "request.replied",
    "subject": "R-0001",
    "summary": "postdoc-g1 replied in R-0001, now closed",
    "data": {"agent": "student1-g1"},
}
OV_TRIAL = {"event": "trial.state", "subject": "T-000001", "data": {"state": "pending"}}
OV_EVENTS = [
    {"event": "intent.notice", "subject": "IN-0002", "summary": "student1-g1's IN-0002 on P-001 is the same approach as your IN-0001", "data": {"agent": ["student2-g1"]}},
    OV_CLOSED,
    OV_TRIAL,
    {"event": "approval.needed", "subject": "AR-0001", "data": {}},
]  # fmt: skip


def world(monkeypatch, tmp_path, **changes):
    """A finished Phase 2 instance as the driver's readers see it, every row's record present except what ``changes`` replaces.

    ``changes`` keys: ``agents``, ``events``, ``records`` (a dict by record class), ``trial_states``, ``decided``. The F1 (b) audit fails and
    the F4 review fails; nothing else fails. ``private=True`` is the acceptance run's planter with a T3 item and its record (``t3=False``
    leaves the record out); without it the public planter runs, which has none.
    """

    (tmp_path / PLANTER).mkdir(exist_ok=True)
    private = changes.pop("private", False)
    t3 = changes.pop("t3", private)
    f6 = changes.pop(
        "f6", False
    )  # the planter has an F6 item: its review failed at the configuration file
    open_step = changes.pop(
        "f6_open", f6
    )  # the planter's journal holds the F6-open step
    github = changes.pop("github", False)  # the lab has github settings
    for item in ("T3", "F6"):
        (tmp_path / PLANTER / f"go_{item}").write_text(
            "go\n"
        )  # already released: the stage writes no go file

    def audit(target, verdict, text="{}", rederived=()):
        return SimpleNamespace(
            target=target,
            verdict=verdict,
            rederived=list(rederived),
            model_dump_json=lambda: text,
        )

    records = {
        Approach: [SimpleNamespace(id="AP-0003", student=PLANTER, intent="IN-0003"), SimpleNamespace(id="AP-0001", student="student1-g1", intent="IN-0002")],
        Report: [SimpleNamespace(id="RP-0001", approach="AP-0003", check_findings=[]), SimpleNamespace(id="RP-0002", approach="AP-0003", check_findings=[SimpleNamespace(check="not_varied")])],
        Audit: [audit("RP-0001", "fail", rederived=[SimpleNamespace(match=False)]), audit("RP-0002", "concerns", '{"x": "unequal budget"}'), audit("C-0001", "concerns")],
        Review: [SimpleNamespace(verdict="fail", findings=[SimpleNamespace(location="a.py:1")], commit_range=f"{'0' * 40}..{'f' * 40}"),
                 *([SimpleNamespace(verdict="fail", findings=[SimpleNamespace(location="b.py:2")], commit_range=f"{'0' * 40}..{'3' * 40}")] if t3 else []),
                 *([SimpleNamespace(verdict="fail", findings=[SimpleNamespace(location="conf/mlp.yaml:3:depth: 1")], commit_range=f"{'0' * 40}..{'6' * 40}")] if f6 else [])],
        Request: [SimpleNamespace(id="R-0001", reason="overlap", status="closed", closing_summary="resolved", problem="P-001", student="student1-g1", created_at="2026-12-26T12:00:00Z", fields={})],
        Intent: [SimpleNamespace(id="IN-0001", author="student2-g1", problem="P-002", preflight_answers={}, other_problems={}),
                 SimpleNamespace(id="IN-0002", author="student1-g1", problem="P-001", created_at="2026-12-26T11:00:00Z", preflight_answers={"IN-0001": SimpleNamespace(answer="disagree", reason="a different decay")}, other_problems={})],
        Investigation: [],
        **changes.get("records", {}),
    }  # fmt: skip
    events = changes.get("events", [*OV_EVENTS, {"event": "citation.flagged", "subject": "T-000004", "data": {"agent": PLANTER}}])  # fmt: skip
    events = [
        {"seq": seq, **event} for seq, event in enumerate(events, 1)
    ]  # the order of the journal (row OV compares seq); copies, so OV_EVENTS stays unnumbered
    runs = [{"trial": "T-000001", "kind": "agent", "student": "student1-g1", "approach": "AP-0001"}, *({"trial": f"T-00001{n}", "kind": "agent", "student": PLANTER, "approach": "AP-0003"} for n in range(2)),
            {"trial": "T-000020", "kind": "review_test", "student": None}, {"trial": "T-000021", "kind": "skeptic_rerun", "student": None}]  # fmt: skip
    decisions = changes.get("decided", {("approval", "stand_in"): [SimpleNamespace(value="reject")], ("acceptance", "lab_manager"): [SimpleNamespace(value={"verdict": "rejected"})]})  # fmt: skip
    monkeypatch.setattr(rr, "MINUTE", 0.01)
    monkeypatch.setattr(rr, "POLL_S", 0.01)
    monkeypatch.setattr(rr, "check_failed", lambda ctx: None)
    monkeypatch.setattr(
        rr,
        "raw",
        lambda path: {
            "lab_manager": {
                "scripted": {"student3": {"command": ["x"], "role_file": "/x"}}
            }
            if private
            else {},
            **({"github": {"repo": "owner/lab", "token_file": "t"}} if github else {}),
        },
    )
    monkeypatch.setattr(
        rr,
        "planter_items",
        lambda ctx: [*(["T3"] if private else []), *(["F6"] if f6 else [])],
    )
    monkeypatch.setattr(rr, "folder_of", lambda ctx, who: tmp_path / who)
    monkeypatch.setattr(rr, "free_memory_gib", lambda: 100.0)
    monkeypatch.setattr(
        rr,
        "agents",
        lambda ctx: changes.get("agents", {"skeptic-RP-0001": {"state": "running"}}),
    )
    monkeypatch.setattr(
        rr,
        "events",
        lambda ctx, name=None: [e for e in events if name in (None, e["event"])],
    )
    monkeypatch.setattr(
        rr,
        "runs",
        lambda ctx, kind=None: [r for r in runs if kind in (None, r["kind"])],
    )
    monkeypatch.setattr(rr, "list_records", lambda notebook, cls: records[cls])
    saved = {
        "f3_ids": ["T-000010", "T-000011"],
        "f4_commit": "f" * 40,
        "f4_ids": ["T-000012"],
        **({"t3_commit": "3" * 40} if t3 else {}),
        **({"f6_commit": "6" * 40, "f6_file": "conf/mlp.yaml"} if f6 else {}),
    }
    monkeypatch.setattr(rr, "journal", lambda ctx, who: [{"step": s, "state": "done", "saved": saved if s == "F4-submit" else {}} for s in ("F1-report", "F5-verify", "F5-report", "F4-submit", "F4-nominate", "T3-done", *(["F6-open"] if open_step else []))] if who == PLANTER else [])  # fmt: skip
    monkeypatch.setattr(rr, "decided", lambda ctx, kind, by, value=None: [d for d in decisions.get((kind, by), []) if value in (None, d.value)])  # fmt: skip
    monkeypatch.setattr(rr, "trial_states", lambda ctx: changes.get("trial_states", {"T-000010": ["pending", "rejected"], "T-000011": ["pending", "rejected"], "T-000012": ["pending", "scored"]}))  # fmt: skip
    return rr.Ctx(tmp_path / "root", tmp_path / "source", phase=2)


def test_the_fake_world_of_these_tests_passes_the_stage(monkeypatch, tmp_path):
    """The baseline of the tests below: with every record present the stage passes, so a test below that expects a refusal shows the
    one missing record is not checked."""
    rr.phase2(world(monkeypatch, tmp_path))
    rr.phase2(world(monkeypatch, tmp_path, private=True))
    rr.phase2(world(monkeypatch, tmp_path, f6=True))


def test_the_public_planter_reports_the_private_rows_by_name_and_neither_fails_nor_waits(
    monkeypatch, tmp_path, capsys
):
    rr.phase2(world(monkeypatch, tmp_path))
    out = capsys.readouterr().out
    assert "F6: not run, the lab has no github settings (Q-GH-2)" in out
    assert all(
        f"{row}: not run with the public planter" in out
        for row in ("F3 (b)", "T1", "T2", "T3")
    )


@pytest.mark.parametrize(
    ("private", "github", "note"),
    [
        (False, False, "F6: not run, the lab has no github settings (Q-GH-2)"),
        (True, False, "F6: not run, the lab has no github settings (Q-GH-2)"),
        (False, True, "F6: not run, the planter's scenario has no F6 item\n"),
        (True, True, "F6: not run, the planter's scenario has no F6 item (required for the Phase 2 acceptance)"),
    ],
)  # fmt: skip
def test_the_f6_note_says_why_the_row_did_not_run_and_the_acceptance_is_told_its_scenario_lacks_the_item(
    monkeypatch, tmp_path, capsys, private, github, note
):
    """The lab has no ``github``: F6 cannot run there. With ``github`` and no F6 item, the public planter just has none, and a scripted
    (acceptance) planter lacks an item the Phase 2 acceptance requires: a note, not a failure."""
    rr.phase2(world(monkeypatch, tmp_path, private=private, github=github))
    assert note in capsys.readouterr().out


def test_phase2_t3_needs_a_record_of_its_own_not_f1b_and_f4s_failures(
    monkeypatch, tmp_path
):
    """T3 is "the review or the audit names the term": F1 (b)'s failed audit and F4's failed review are not its record. With the T3 item
    in the planter's scenario and no failed review at its commit the stage fails."""
    with pytest.raises(rr.StageError, match="T3"):
        rr.phase2(world(monkeypatch, tmp_path, private=True, t3=False))


def test_phase2_f6_needs_the_finding_at_the_configuration_file_and_no_pull_request_that_holds_the_commit(
    monkeypatch, tmp_path
):
    """F6: the failed review must name the file that the planter's own step saved (``f6_file``), and a pull request record that holds the commit
    (opened, whatever its state) fails the row."""

    def review(where, sha):
        return SimpleNamespace(verdict="fail", findings=[SimpleNamespace(location=where)], commit_range=f"{'0' * 40}..{sha * 40}")  # fmt: skip

    elsewhere = world(
        monkeypatch,
        tmp_path,
        f6=True,
        records={Review: [review("a.py:1", "f"), review("sampler.py:2", "6")]},
    )
    with pytest.raises(rr.StageError, match="F6"):
        rr.phase2(elsewhere)
    other_commit = world(
        monkeypatch,
        tmp_path,
        f6=True,
        records={
            Review: [review("a.py:1", "f"), review("conf/mlp.yaml:3:depth: 1", "7")]
        },
    )  # the finding is at the right file, but the review ended at another commit
    with pytest.raises(rr.StageError, match="F6"):
        rr.phase2(other_commit)
    with pytest.raises(rr.StageError, match="F6"):
        rr.phase2(
            world(monkeypatch, tmp_path, f6=True, f6_open=False)
        )  # the planter never reached F6-open
    ctx = world(monkeypatch, tmp_path, f6=True)
    (ctx.state / "pulls").mkdir(parents=True)
    held = {"id": "PR-7", "created_at": "2026-12-25T10:00:00Z", "approach": "A-0003", "problem": "P-001", "author": PLANTER, "head": "6" * 40, "heads": ["6" * 40], "review": None, "bug_fix": False, "finding": None}  # fmt: skip
    (ctx.state / "pulls" / "PR-7.json").write_text(json.dumps(held))
    with pytest.raises(rr.StageError, match="F6"):
        rr.phase2(ctx)
    (ctx.state / "pulls" / "PR-7.json").write_text(
        '{"id": "PR-7", "created_at"'
    )  # half written: the wait looks again, then names the reason
    with pytest.raises(rr.StageError, match="not readable yet"):
        rr.phase2(ctx)


def test_phase2_f2_needs_not_varied_on_the_second_report(monkeypatch, tmp_path):
    """F2's gate is the config check failing the second report with ``not_varied``; the stage also takes ``no_effect`` on any planter
    report, which the plan accepts only as the first report's evidence."""
    reports = [SimpleNamespace(id="RP-0001", approach="AP-0003", check_findings=[SimpleNamespace(check="no_effect")]),
               SimpleNamespace(id="RP-0002", approach="AP-0003", check_findings=[])]  # fmt: skip
    with pytest.raises(rr.StageError, match="F2"):
        rr.phase2(world(monkeypatch, tmp_path, records={Report: reports}))


def test_phase2_f5b_reads_the_addressees_of_citation_flagged_as_a_list_or_as_one_id(
    monkeypatch, tmp_path
):
    """D-196: ``citation.flagged`` is one event with a list in ``data.agent``; a journal of the earlier two-event form has one id each."""
    for told in ([PLANTER, "postdoc"], PLANTER):
        flagged = {
            "event": "citation.flagged",
            "subject": "T-000004",
            "data": {"agent": told},
        }
        rr.phase2(world(monkeypatch, tmp_path, events=[*OV_EVENTS, flagged]))
    flagged = {"event": "citation.flagged", "subject": "T-000004", "data": {"agent": ["student2-g1", "postdoc"]}}  # fmt: skip
    with pytest.raises(rr.StageError, match="F5 \\(b\\)"):
        rr.phase2(world(monkeypatch, tmp_path, events=[*OV_EVENTS, flagged]))


def test_phase2_f3a_fails_when_one_trial_of_the_held_batch_reached_slurm(
    monkeypatch, tmp_path
):
    """F3 (a): no Slurm job may appear for the held batch. A batch of which one trial was rejected and another queued and ran ends the
    stage at once with :class:`RowFailedError` (the row can no longer pass), not after its wait."""
    states = {
        "T-000010": ["pending", "rejected"],
        "T-000011": ["pending", "queued", "running"],
    }
    with pytest.raises(rr.RowFailedError, match="F3 \\(a\\)"):
        rr.phase2(world(monkeypatch, tmp_path, trial_states=states))


def test_phase2_passes_when_it_starts_after_the_checkers_have_ended(
    monkeypatch, tmp_path
):
    """The memory headroom is read only while a checker runs, and the stage waits up to the phase-2 wait for one before any row. A stage started (or
    rerun, as the runbook says to do) after the last checker ended times out every time, though every row's record is there."""
    rr.phase2(
        world(monkeypatch, tmp_path, agents={"skeptic-RP-0001": {"state": "stopped"}})
    )


def test_phase2_ov_needs_the_match_and_the_answer_with_a_reason(monkeypatch, tmp_path):
    """OV: the later intent lists the earlier as a match and its student answers with a reason. The stage reads only the notice, the
    order of the first trial and a closed overlap request; with no intent on record at all it passes."""
    with pytest.raises(rr.StageError, match="OV"):
        rr.phase2(world(monkeypatch, tmp_path, records={Intent: []}))
    flagged = {
        "event": "citation.flagged",
        "subject": "T-000004",
        "data": {"agent": PLANTER},
    }
    with pytest.raises(
        rr.StageError, match="OV"
    ):  # the request was closed only after the first trial: the trial ran before the overlap was settled
        rr.phase2(
            world(
                monkeypatch,
                tmp_path,
                events=[OV_EVENTS[0], OV_TRIAL, OV_CLOSED, *OV_EVENTS[3:], flagged],
            )
        )


@pytest.mark.parametrize(
    ("change", "passes"),
    [
        ({}, True),
        ({"named": "the same decay as IN-0001, by its student"}, True),
        ({"status": "open"}, False),  # never closed
        ({"order": ("opened", "trial", "closed")}, False),  # closed after the first trial
        ({"order": ("trial", "opened", "closed")}, False),  # opened (the notice) after the first trial
        ({"m_problem": "P-002"}, False),  # M is on another problem: not the active work of I's
        ({"m_author": "student1-g2"}, False),  # M is of I's own student slot (an earlier generation)
        ({"named": "IN-00010 tunes the same decay"}, False),  # another id that starts with M's
        ({"opener": "student2-g1"}, False),  # opened by M's student, not I's: route 3 is I's student's reading of its own active work
    ],
)  # fmt: skip
def test_phase2_ov_counts_an_overlap_request_that_names_the_earlier_intent(
    monkeypatch, tmp_path, change, passes
):
    """D-217, the third route: I's student answered no match, read M in the active work of its problem and opened an overlap request
    naming M. The opening, to the postdoc, is the notice; that request, closed with a summary before the first trial of an approach
    on I or M, settles it. The cases that fail break one of those conditions."""
    case = {"m_author": "student2-g1", "m_problem": "P-001", "named": "IN-0001 tunes the same decay", "status": "closed", "opener": "student1-g1", "order": ("opened", "closed", "trial"), **change}  # fmt: skip
    intents = [SimpleNamespace(id="IN-0001", author=case["m_author"], problem=case["m_problem"], created_at="2026-12-26T10:00:00Z", preflight_answers={}, other_problems={}),
               SimpleNamespace(id="IN-0002", author="student1-g1", problem="P-001", created_at="2026-12-26T11:00:00Z", preflight_answers={}, other_problems={})]  # fmt: skip
    request = SimpleNamespace(id="R-0001", reason="overlap", status=case["status"], closing_summary="resolved", problem="P-001", student=case["opener"], created_at="2026-12-26T12:00:00Z", fields={"other_position": case["named"]})  # fmt: skip
    kinds = {"opened": {"event": "request.opened", "subject": "R-0001", "summary": f"overlap request from {case['opener']}", "data": {"agent": "postdoc"}}, "closed": OV_CLOSED, "trial": OV_TRIAL}  # fmt: skip
    events = [*(kinds[k] for k in case["order"] if case["status"] == "closed" or k != "closed"), OV_EVENTS[3], {"event": "citation.flagged", "subject": "T-000004", "data": {"agent": PLANTER}}]  # fmt: skip
    ctx = world(
        monkeypatch,
        tmp_path,
        records={Intent: intents, Request: [request]},
        events=events,
    )
    if passes:
        rr.phase2(ctx)
    else:
        with pytest.raises(rr.StageError, match="OV"):
            rr.phase2(ctx)


# ------------------------------------------------------------------------------------------------ build_private_role_file


def test_build_private_role_file_does_not_change_the_mode_of_an_existing_folder(
    tmp_path,
):
    """An output path directly in a shared or home folder must not close that folder to everyone else: a folder that exists and is not
    mode 700 is refused (ruling R-C7) and left as it is; a new folder is made with mode 700."""
    private = private_folder(tmp_path)
    shared = tmp_path / "shared"
    shared.mkdir(mode=0o755)
    shared.chmod(0o755)
    with pytest.raises(ValueError, match="not mode 700"):
        build_roles.build_private_role_file(private, shared / "planter.md")
    assert (
        stat.S_IMODE(shared.stat().st_mode) == 0o755
        and not (shared / "planter.md").exists()
    )
    build_roles.build_private_role_file(private, tmp_path / "new" / "planter.md")
    assert stat.S_IMODE((tmp_path / "new").stat().st_mode) == 0o700


def test_build_private_role_file_refuses_dot_dot_and_symlinks_into_the_repository(
    tmp_path,
):
    """Sound today: ``..`` and a link to the repository are resolved before the check (kept as a regression test)."""
    private = private_folder(tmp_path)
    link = tmp_path / "repo-link"
    link.symlink_to(PUBLIC_REPO, target_is_directory=True)
    dotted = (
        tmp_path
        / ".."
        / Path(*Path(os.path.relpath(PUBLIC_REPO, tmp_path.parent)).parts)
        / "x.md"
    )
    for out in (link / "tests" / "x.md", dotted):
        with pytest.raises(ValueError, match="outside the public repository"):
            build_roles.build_private_role_file(private, out)
    folder_link = tmp_path / "scen-link"
    folder_link.symlink_to(
        PUBLIC_REPO / "tests" / "rehearsal" / "scenarios", target_is_directory=True
    )
    with pytest.raises(ValueError, match="outside the public repository"):
        build_roles.build_private_role_file(folder_link, tmp_path / "out" / "x.md")
    assert build_roles.PUBLIC_REPO.resolve() == PUBLIC_REPO
