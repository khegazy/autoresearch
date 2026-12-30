"""Checker sessions (package K, interface spec Sec. 5.5.1): assignments, the queue, limits, tools, views and the Stop rule.

The sessions are the real ``Sessions`` over the fake tmux, podman-hpc and the_lab.api of ``conftest``; the submission, trial
tools and notebook are those of ``make_phase1``. No container, Claude or Slurm job runs.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
from concurrent.futures import Future
from types import SimpleNamespace

import pytest
from autoresearch.checkers import ANSWER_KEYS, Checkers, SubmitReview, not_covered
from autoresearch.control import Control, PauseRecord, UsageConfig
from autoresearch.durable import read_jsonl
from autoresearch.flow_tools import HELD, ExtendPool
from autoresearch.lab_tools import Refusal, make_handler
from autoresearch.lab_view import STOP_LIMIT, LabView
from autoresearch.pings import HIDDEN_ID, emit
from autoresearch.records import (
    AGENT_RE,
    Approach,
    ApprovalRequest,
    Audit,
    Candidate,
    Investigation,
    Problem,
    Report,
    Request,
    Review,
    RunResult,
    append_decision,
    list_records,
    read_state_json,
    write_record,
)
from autoresearch.sessions import CHECKERS_PER_ROLE, MIRROR_MOUNT
from autoresearch.submission import REVIEW_KINDS, SubmitTrial

from helpers import (
    GIT_IDENTITY,
    SUBMISSION_LAB,
    init_project,
    make_agent,
    make_phase1,
    wait_for,
)

NOW = "2026-12-22T10:00:00Z"
CHEAP = {
    "poisson": {**SUBMISSION_LAB["templates"]["poisson"], "max_steps": 100}
}  # a reviewer's test runs the template's most steps: keep it small


def git(repo, *args):
    return subprocess.run(["git", "-C", repo, *args], check=True, capture_output=True, text=True, env={**os.environ, **GIT_IDENTITY}).stdout.strip()  # fmt: skip


@pytest.fixture
def make_rig(lab):
    """Build a lab with checkers: ``make_rig(phase=2, **settings_changes)``; the project has two commits, ``main`` (base) and a second."""
    count = []

    def build(phase=2, **changes):
        p = make_phase1(
            lab.root / f"rig{len(count)}",
            lab_changes={
                "lab": {**SUBMISSION_LAB["lab"], "phase": phase},
                "templates": CHEAP,
                **changes,
            },
        )
        count.append(p)
        base = init_project(
            p,
            {"evaluate.py": "x = 1\n", "tests/test_a.py": "def test_a():\n    pass\n"},
        )
        project = p.root / "project"
        git(
            project, "checkout", "-q", "-b", "idea/1"
        )  # ``main`` stays at the base: the owner's code (D-179); the students' commits are on their own branch
        (project / "feature.py").write_text("".join(f"line {i}\n" for i in range(450)))
        (project / "blob.bin").write_bytes(b"\0\1\2\3")
        git(project, "add", "-A"), git(project, "commit", "-qm", "feature")
        head = git(project, "rev-parse", "HEAD")
        mirror = p.root / "mirror.git"
        git(p.root, "clone", "-q", "--config", "maintenance.auto=false", "--bare", project, mirror)  # fmt: skip  # maintenance.auto=false in the repository's own config: a local push starts receive-pack with the -c and environment settings cleared (git's local_repo_env, connect.c)
        git(
            project, "push", "-q", mirror, f"{head}:refs/heads/idea/1"
        )  # the branch of A-001, as a trial publishes it
        problem, body = p.sub.find(Problem, "P-001")
        write_record(
            p.notebook, problem.model_copy(update={"baseline_commit": base}), body
        )  # the start of the problem, for the review ranges
        git(
            p.root, "init", "-q", "-b", "main", "project-hidden"
        )  # where ``TrialTools.reference`` publishes the problem's reference at a nomination
        shutil.copytree(
            lab.scratch / "claude-code", p.root / "claude-code"
        )  # the managed settings ``build_lab`` wrote
        mounts = {
            "/opt/lab/hooks": lab.root / "hooks",
            "/lab/notebook": p.notebook,
            "/lab/library": lab.root / "library",
            MIRROR_MOUNT: mirror,
        }
        sessions = lab.sessions(state=p.sub.state_dir, root=p.root, mounts=mounts)
        records = lambda: sessions.load()[0]  # noqa: E731
        p.sub.agent_state = lambda agent: (
            records()[agent].state if agent in records() else "running"
        )  # the student has no session here
        now = [1000.0]
        p.write_report("RP-001")
        trial = p.sub.submit_trial(
            p.agent, SubmitTrial(template="poisson", seeds=[0], approach="A-001")
        )[
            "trials"
        ][
            0
        ][
            "id"
        ]  # before the checkers exist: no early review is started for the rig's own trial
        checkers = Checkers(p.sub, p.tools, sessions, clock=lambda: now[0])
        view = LabView(p.sub, p.tools, sessions, checkers)
        tools = [
            *p.sub.tools(),
            *p.tools.tools(),
            *p.flow.tools(),
            *view.tools(),
            *checkers.tools(),
        ]
        lock = asyncio.Lock()
        hooks, posts = view.routes(lock)
        handler = make_handler(tools, phase=phase, lock=lock, hooks=hooks, posts=posts)

        def call(agent, tool, **arguments):
            status, body = asyncio.run(
                handler(agent, "POST", f"/lab/v1/tools/{tool}", arguments)
            )
            assert status == 200, body
            return body

        def hook(agent, name="post_tool"):
            status, body = asyncio.run(
                handler(agent, "GET", f"/lab/v1/hooks/{name}", None)
            )
            assert status == 200, body
            return body

        return SimpleNamespace(
            p=p,
            sub=p.sub,
            sessions=sessions,
            checkers=checkers,
            view=view,
            call=call,
            hook=hook,
            now=now,
            base=base,
            head=head,
            project=project,
            trial=trial,
            agent=lambda agent_id: sessions.proxy_agent(agent_id),
            list=lambda agent: [
                t["name"]
                for t in asyncio.run(handler(agent, "GET", "/lab/v1/tools", None))[1][
                    "tools"
                ]
            ],
            events=lambda name=None: [
                e
                for e in read_jsonl(p.events.path)
                if name is None or e["event"] == name
            ],
            control=lambda: Control(
                sessions,
                p.events,
                UsageConfig(),
                lambda a: None,
                lambda by: "",
                lambda: {},
                lab.sockets,
                over_limit=checkers.over_limit,
            ),
            skeptic=lambda **detail: checkers.assign(
                "skeptic",
                target="RP-001",
                kind="report",
                inputs=["RP-001", trial],
                problem="P-001",
                detail={"author": "student1-g1", "commit": head, **detail},
            ),
            reviewer=lambda **detail: checkers.assign(
                "reviewer",
                target=f"{base}..{head}",
                kind="nomination",
                inputs=[],
                problem="P-001",
                detail={
                    "author": "student1-g1",
                    "purpose": "add feature",
                    "requested_by": "lab_manager",
                    **detail,
                },
            ),
            investigator=lambda: checkers.assign(
                "investigator",
                target="R-0001",
                kind="fault",
                inputs=["R-0001"],
                problem="P-001",
                detail={"proposal": "loosen delta", "parameters": {"delta": 0.1}},
            ),
        )

    return build


@pytest.fixture
def rig(make_rig):
    return make_rig()


def finish_test_run(
    rig, agent_id, exit_code, at="2026-12-22T10:00:00Z", trial=None, failure=None
):
    """End a ``review_test`` run of the checker (default: its newest) with ``exit_code``, as the lab would: its result and its state.

    The run leaves flight as ``invalid`` for exit code 0 (the test template writes no ``prediction.npy``, so the scorer ends every such run
    so), or as ``failed`` (``failure`` ``nonzero_exit`` unless another is given) for a nonzero exit. With ``exit_code=None`` no result is
    written, as for a run that a timeout or an out-of-memory kill ended.
    """
    trial = trial or max(
        t
        for t, r in rig.sub.runs.items()
        if r.student == agent_id and r.kind == "review_test"
    )  # the newest: ids count up
    if exit_code is not None:
        rig.sub.results[trial] = RunResult(
            server="visible", started_at=at, finished_at=at, exit_code=exit_code
        )
    failed = exit_code != 0 or failure
    path = ["pending", "approved", "queued", "running", *(["failed"] if failed else ["finished", "invalid"])]  # fmt: skip
    for state in path[path.index(rig.sub.state(trial)) + 1 :]:
        rig.sub.move([trial], state, **({"failure": failure or "nonzero_exit"} if state == "failed" else {}))  # fmt: skip
    return trial


def pending(rig):
    """The reviewers of the lab that have not submitted, by agent id."""
    agents = rig.sub.state_dir / "agents"
    return sorted(p.parent.name for p in agents.glob("reviewer-*/assignment.json") if rig.checkers.written(p.parent.name) is None)  # fmt: skip


def play_review(rig, verdict="pass", agent_id=None, vouched=(), **fields):
    """Play the one pending reviewer (or ``agent_id``) through its own tools to ``verdict``: a ``review_test`` run at each commit it vouches for (the head
    aside) and one at the head, each ended as the lab would end it, then ``submit_review`` (``fields`` replace the defaults). Return the review id."""
    (agent_id,) = [agent_id] if agent_id else pending(rig)
    reviewer, head = rig.agent(agent_id), rig.checkers.assignment(agent_id).target.split("..")[1]  # fmt: skip
    for commit in [*(c for c in vouched if c != head), None]:
        rig.call(reviewer, "submit_checker_trial", template="poisson", seeds=[0], **({"commit": commit} if commit else {}))  # fmt: skip
        finish_test_run(rig, agent_id, 0 if verdict == "pass" else 1)
    fields = review_fields(verdict=verdict, vouched=list(vouched), **({"findings": [], "tests_added": []} if verdict == "pass" else {}), **fields)  # fmt: skip
    assert rig.call(reviewer, "submit_review", **fields)["ok"]
    return agent_id.removeprefix("reviewer-")


def cover(rig, *commits, approach="A-001"):
    """Have every one of ``commits`` covered by a passed review of ``approach``, as a lab would at a nomination: the lab starts a review of what is uncovered and the reviewer passes it."""
    for commit in commits:
        rig.checkers.review_of(rig.sub.find(Approach, approach)[0], [commit], {"kind": "request", "requested_by": "lab_manager", "purpose": "test"})  # fmt: skip
        while pending(rig):
            play_review(rig)


def audited(rig, report, verdict="pass"):
    """Write a skeptic's audit of ``report`` (an id) straight into the notebook, so that its acceptance is not held for the audit."""
    write_record(rig.p.notebook, Audit(id=f"AU-{len(list_records(rig.p.notebook, Audit)) + 1:03d}", originator="lab_manager", created_at=NOW, method_vs_code="m", config_check="c", verdict=verdict, target=report, skeptic=f"skeptic-{report}"), "b")  # fmt: skip


# ------------------------------------------------------------------------------------------ records


def test_candidate_targets_are_agent_ids_and_audit_targets():
    for target in ("RP-001", "F-0001", "C-P-001-01", "C-P-001-R1"):
        assert re.fullmatch(AGENT_RE, f"skeptic-{target}")
        Audit(id="AU-001", originator="lab_manager", created_at=NOW, method_vs_code="m", config_check="c", verdict="pass", target=target, skeptic=f"skeptic-{target}")  # fmt: skip
    with pytest.raises(ValueError, match="target"):
        Audit(id="AU-001", originator="lab_manager", created_at=NOW, method_vs_code="m", config_check="c", verdict="pass", target="C-P-001", skeptic="skeptic-RP-001")  # fmt: skip
    assert "gap_flag" not in Audit.model_fields


def test_a_review_may_be_requested_by_the_lab_manager():
    fields = {"id": "RV-001", "originator": "lab_manager", "created_at": NOW, "verdict": "fail", "commit_range": "a..b", "purpose": "p", "reviewer": "reviewer-RV-001"}  # fmt: skip
    assert Review(**fields, requested_by="lab_manager").requested_by == "lab_manager"
    with pytest.raises(ValueError, match="requested_by"):
        Review(**fields, requested_by="nobody")


# ---------------------------------------------------------------------------------------- phase 1


def test_phase_1_offers_none_of_it(make_rig):
    rig = make_rig(phase=1)
    for agent_id in ("skeptic-RP-001", "reviewer-RV-001", "investigator-IV-001"):
        rig.sessions.create(
            agent_id
        )  # made by hand: the lab makes no checker at phase 1
        agent = rig.agent(agent_id)
        names = rig.list(agent)
        assert not {
            "write_audit",
            "submit_review",
            "submit_investigation",
            "submit_checker_trial",
        } & set(names), names
        assert (
            rig.view.lab_state(agent, SimpleNamespace())["assignment"] is None
        )  # as before
    with pytest.raises(ValueError, match="phase 2"):
        rig.skeptic()
    assert rig.checkers.count_call(rig.agent("skeptic-RP-001")) == ""
    rig.checkers.step()  # does nothing at phase 1


def test_phase_2_offers_each_checker_its_tools(rig):
    skeptic, reviewer, investigator = rig.skeptic(), rig.reviewer(), rig.investigator()
    assert {"write_audit", "submit_checker_trial", "lab_state", "get_trial"} <= set(
        rig.list(rig.agent(skeptic))
    )
    assert {"submit_review", "submit_checker_trial"} <= set(
        rig.list(rig.agent(reviewer))
    )
    names = rig.list(rig.agent(investigator))
    assert "submit_investigation" in names and "submit_checker_trial" not in names
    assert "write_audit" not in rig.list(rig.agent(reviewer))
    student = rig.list(rig.p.agent)  # phase 1's tool is the student's alone
    assert "write_audit" not in student and "submit_checker_trial" not in student
    assert "submit_trial" in student
    for agent_id in (skeptic, reviewer, investigator):
        assert "submit_trial" not in rig.list(rig.agent(agent_id))


# --------------------------------------------------------------------------------- assignments


def test_assigning_writes_the_assignment_and_a_created_session_with_its_clone_at_the_commit(
    rig,
):
    agent_id = rig.skeptic()
    assert agent_id == "skeptic-RP-001"
    assignment = json.loads(
        (rig.sub.state_dir / "agents" / agent_id / "assignment.json").read_text()
    )
    assert {k: assignment[k] for k in ("target", "kind", "inputs", "problem")} == {"target": "RP-001", "kind": "report", "inputs": ["RP-001", rig.trial], "problem": "P-001"}  # fmt: skip
    record = rig.sessions.read_record(agent_id)
    assert (record.state, record.stop_reason) == ("stopped", "created")
    assert (
        git(rig.p.root / "agents" / agent_id / "clone", "rev-parse", "HEAD") == rig.head
    )
    with pytest.raises(ValueError, match="has a checker already"):
        rig.skeptic()
    with pytest.raises(ValueError, match="40 lower-case hex"):
        rig.checkers.assign(
            "skeptic",
            target="RP-002",
            kind="report",
            inputs=[],
            problem="P-001",
            detail={"commit": "--upload-pack=x"},
        )


def test_a_reviewer_gets_its_branch_and_a_limit_scaled_by_its_diff(make_rig):
    rig = make_rig(checkers={"reviewer": {"max_tool_calls": 100, "max_minutes": 90}})
    first = rig.reviewer()
    clone = rig.p.root / "agents" / first / "clone"
    assert first == "reviewer-RV-001" and git(clone, "branch", "--show-current") == "review/RV-001" and git(clone, "rev-parse", "HEAD") == rig.head  # fmt: skip
    detail = json.loads(
        (rig.sub.state_dir / "agents" / first / "assignment.json").read_text()
    )["detail"]
    assert (
        detail["diff_lines"] == 450 + 100
    )  # 450 added lines, and a binary file counts 100
    assert rig.checkers.limits(first) == (110, 90)  # 100 * 550 / 500
    assert rig.reviewer() == "reviewer-RV-002"
    # The other ends of the formula, from the assignment (provisional: min(4, max(1, L / 500))).
    for lines, calls in ((0, 100), (500, 100), (1000, 200), (2000, 400), (9999, 400)):
        path = rig.sub.state_dir / "agents" / first / "assignment.json"
        data = json.loads(path.read_text())
        data["detail"]["diff_lines"] = lines
        path.write_text(json.dumps(data))
        assert rig.checkers.limits(first)[0] == calls


def test_an_investigator_id_counts_records_and_folders(rig):
    assert rig.investigator() == "investigator-IV-001"
    assert rig.checkers.assign("investigator", target="R-0002", kind="fault", inputs=[], problem="P-001", detail={"proposal": "p"}) == "investigator-IV-002"  # fmt: skip


# ------------------------------------------------------------------------------------- queue


def test_one_session_per_role_runs_and_the_oldest_waiting_one_starts_next(rig):
    assert CHECKERS_PER_ROLE == 1
    newer = rig.checkers.assign(
        "skeptic", target="RP-009", kind="report", inputs=[], problem="P-001", detail={}
    )
    older = rig.checkers.assign(
        "skeptic", target="RP-002", kind="report", inputs=[], problem="P-001", detail={}
    )
    for agent_id, stamp in (
        (newer, "2026-12-22T10:00:05Z"),
        (older, "2026-12-22T10:00:01Z"),
    ):  # the older one has the higher id
        path = rig.sub.state_dir / "agents" / agent_id / "assignment.json"
        path.write_text(
            json.dumps({**json.loads(path.read_text()), "created_at": stamp})
        )
    investigator = rig.investigator()
    assert rig.sessions.checker_queue(rig.sessions.load()[0]) == [older, investigator]
    rig.sessions.start(older)  # a running checker holds its role's slot
    assert rig.sessions.checker_queue(rig.sessions.load()[0]) == [investigator]
    rig.sessions.stop(older, reason="submitted")  # a finished one frees it
    assert rig.sessions.checker_queue(rig.sessions.load()[0]) == [newer, investigator]


def test_a_second_request_for_a_busy_role_queues_and_control_starts_it_when_the_slot_frees(
    rig,
):
    busy, waiting = (
        rig.skeptic(),
        rig.checkers.assign(
            "skeptic",
            target="RP-002",
            kind="report",
            inputs=[],
            problem="P-001",
            detail={},
        ),
    )
    control = rig.control()
    control.start_checkers(), control.drain()
    assert [rig.sessions.read_record(a).state for a in (busy, waiting)] == [
        "running",
        "stopped",
    ]
    control.start_checkers(), control.drain()  # still busy: nothing more starts
    assert rig.sessions.read_record(waiting).state == "stopped"
    rig.sessions.stop(busy, reason="submitted")
    control.start_checkers(), control.drain()
    assert rig.sessions.read_record(waiting).state == "running"
    assert rig.sessions.read_record(busy).stop_reason == "submitted"
    control.resume()  # the owner's resume-all never starts a finished checker again
    assert rig.sessions.read_record(busy).state == "stopped"


def test_a_start_that_failed_waits_for_the_cold_start_not_the_queue(rig):
    agent_id = rig.skeptic()
    failed = rig.sessions.load()[0][agent_id].model_copy(
        update={"state": "stopped", "stop_reason": "start_failed"}
    )
    assert rig.sessions.checker_queue({agent_id: failed}) == []
    assert rig.sessions.checker_queue({agent_id: failed}, retry_failed=True) == [
        agent_id
    ]


def test_the_cold_start_starts_each_assignment_once_through_the_queue(rig):
    first, second = (
        rig.skeptic(),
        rig.checkers.assign(
            "skeptic",
            target="RP-002",
            kind="report",
            inputs=[],
            problem="P-001",
            detail={},
        ),
    )
    assert rig.sessions.resume_all(rig.sessions.load()[0]) == {}
    assert sorted(
        a for a, r in rig.sessions.load()[0].items() if r.state == "running"
    ) == [first]
    assert (
        rig.sessions.resume_all(rig.sessions.load()[0]) == {}
        and rig.sessions.read_record(second).state == "stopped"
    )


def test_the_cold_start_starts_no_waiting_checker_while_the_lab_is_paused(rig, lab):
    agent_id = rig.skeptic()
    (rig.sessions.state / "pause.json").write_text(
        PauseRecord(
            cause="command", since="2026-12-29T00:00:00Z", hold_queue=False
        ).model_dump_json()
    )
    assert (
        rig.sessions.resume_all(rig.sessions.load()[0]) == {} and not lab.containers()
    )
    (rig.sessions.state / "pause.json").unlink()
    assert rig.sessions.resume_all(rig.sessions.load()[0]) == {}
    assert rig.sessions.read_record(agent_id).state == "running"


def test_a_checker_container_mounts_only_what_every_agent_gets(rig, lab):
    agent_id = rig.skeptic()
    rig.sessions.start(agent_id)
    run = next(c["argv"] for c in lab.podman_calls() if c["argv"][0] == "run")
    volumes = [run[i + 1] for i, a in enumerate(run) if a == "-v"]
    hosts = {v.split(":")[0] for v in volumes}
    assert not hosts & {
        str(rig.p.private),
        str(rig.sub.state_dir),
        str(rig.p.root / "project-hidden"),
        str(rig.p.root / "project"),
    }
    assert all(v.endswith(":ro") for v in volumes if v.split(":")[1] in ("/lab/notebook", "/lab/library", MIRROR_MOUNT)), volumes  # fmt: skip
    assert not any(
        "hidden" in v.split(":")[1] or "private" in v.split(":")[1] for v in volumes
    )
    assert (
        str(rig.p.root / "agents" / agent_id / "clone") in hosts
    )  # its own clone, read-write, is the one thing it may change


# ------------------------------------------------------------------------------------- limits


def test_the_hook_counts_calls_and_says_what_is_left_at_80_percent(make_rig):
    rig = make_rig(checkers={"skeptic": {"max_tool_calls": 10, "max_minutes": 600}})
    agent_id = rig.skeptic()
    rig.sessions.start(agent_id)
    notes = [rig.hook(rig.agent(agent_id))["text"] for _ in range(10)]
    assert notes[:7] == [""] * 7
    assert "2 tool calls" in notes[7] and notes[8] == ""
    assert "reached a limit" in notes[9]
    assert rig.checkers.over_limit(agent_id) == "limit_reached"
    assert (
        json.loads(
            (rig.sub.state_dir / "agents" / agent_id / "usage.json").read_text()
        )["calls"]
        == 10
    )


def test_a_checker_over_its_minutes_is_over_its_limit(make_rig):
    rig = make_rig(checkers={"skeptic": {"max_tool_calls": 100, "max_minutes": 1}})
    agent_id = rig.skeptic()
    rig.sessions.start(agent_id)
    rig.checkers.step()
    for _ in range(3):
        rig.now[0] += 25
        rig.checkers.step()
    assert rig.checkers.over_limit(agent_id) == "limit_reached"


def test_the_minutes_clock_does_not_run_while_the_checkers_own_trial_is_in_flight(rig):
    agent_id = rig.skeptic()
    rig.sessions.start(agent_id)
    seconds = lambda: rig.checkers.usage(agent_id)["seconds"]  # noqa: E731
    rig.checkers.step()
    rig.now[0] += 30
    rig.checkers.step()
    assert seconds() == 30
    made = rig.call(rig.agent(agent_id), "submit_checker_trial", rerun=rig.trial)
    assert made["ok"], made
    rerun = made["trials"][0]["id"]
    assert rig.sub.state(rerun) in ("pending", "approved", "queued", "running")
    rig.now[0] += 30
    rig.checkers.step()
    rig.now[0] += 30
    rig.checkers.step()
    assert seconds() == 30  # the trial is in flight: no time is charged
    rig.sub.move([rerun], "cancelled")
    rig.now[0] += 30
    rig.checkers.step()
    assert seconds() == 60
    rig.sessions.stop(
        agent_id, reason="security", state="paused"
    )  # nor does it run while the checker is paused
    rig.now[0] += 30
    rig.checkers.step()
    assert seconds() == 60


def test_a_long_gap_between_clock_ticks_charges_at_most_a_minute(rig):
    agent_id = rig.skeptic()
    rig.sessions.start(agent_id)
    rig.checkers.step()
    rig.now[0] += 3600  # the lab manager was down
    rig.checkers.step()
    assert rig.checkers.usage(agent_id)["seconds"] == 60


def test_at_a_limit_the_lab_stops_the_session_and_writes_the_record_itself(make_rig):
    rig = make_rig(checkers={"skeptic": {"max_tool_calls": 2, "max_minutes": 60}, "reviewer": {"max_tool_calls": 1, "max_minutes": 60}, "investigator": {"max_tool_calls": 2, "max_minutes": 60}})  # fmt: skip
    ids = {
        "skeptic": rig.skeptic(),
        "reviewer": rig.reviewer(),
        "investigator": rig.investigator(),
    }
    write_record(rig.p.notebook, Request(id="R-0001", originator="student1-g1", created_at=NOW, reason="fault", problem="P-001", student="student1-g1", judged=False, round_cap=4, fields={"suspected": "s"}))  # fmt: skip
    for agent_id in ids.values():
        rig.sessions.start(agent_id)
    for agent_id in ids.values():
        rig.hook(rig.agent(agent_id)), rig.hook(rig.agent(agent_id))
    control = rig.control()
    control.end_checkers()
    wait_for(lambda: not control._ending, "the stops")
    for agent_id in ids.values():
        record = rig.sessions.read_record(agent_id)
        assert (record.state, record.stop_reason) == ("stopped", "limit_reached")
    assert len(rig.events("checker.limit_reached")) == 3 and all(e["data"]["reason"] == "limit_reached" and "agent" not in e["data"] for e in rig.events("checker.limit_reached"))  # fmt: skip
    rig.checkers.step()
    rig.checkers.step()  # once only
    (audit,) = list_records(rig.p.notebook, Audit)
    assert (audit.originator, audit.verdict, audit.target, audit.skeptic) == (
        "lab_manager",
        "concerns",
        "RP-001",
        ids["skeptic"],
    )
    assert audit.method_vs_code.startswith("not finished: tool-call limit of 2 reached")
    (review,) = list_records(rig.p.notebook, Review)
    assert (review.originator, review.verdict, review.requested_by, review.id) == (
        "lab_manager",
        "not_finished",
        "lab_manager",
        "RV-001",
    )
    assert len(review.findings) == 1 and review.findings[0].description.startswith(
        "not finished"
    )
    (study,) = list_records(rig.p.notebook, Investigation)
    assert (study.verdict, study.not_checked, study.fault, study.proposal) == (
        "not_finished",
        "the study did not finish",
        "R-0001",
        "loosen delta",
    )
    (told,) = rig.events(
        "audit.submitted"
    )  # one event, addressed to the author and the postdoc (D-186)
    assert told["data"]["agent"] == ["student1-g1", "postdoc"]
    (told,) = rig.events(
        "review.submitted"
    )  # the lab's review says plainly that it is not a failed one (D-186)
    assert told["summary"].startswith(f"review {told['subject']} did not finish and is not a failed review (not finished: ") and "fail" not in told["summary"].replace("failed review", "")  # fmt: skip
    assert (
        len(told["summary"]) < 200
    )  # the reason is not cut: the range is in ``data.target``, not the summary
    assert [e["data"]["agent"] for e in rig.events("investigation.submitted")] == [
        ["postdoc"]
    ]


def test_no_record_after_a_budget_review_refusal_and_the_same_session_resumes_when_more_is_approved(
    make_rig,
):
    rig = make_rig(
        budget={**SUBMISSION_LAB["budget"], "review": 0.001},
        checkers={"skeptic": {"max_tool_calls": 3, "max_minutes": 60}},
    )
    agent_id = rig.skeptic()
    rig.sessions.start(agent_id)
    session = rig.sessions.read_record(agent_id).session_id
    agent = rig.agent(agent_id)
    refused = rig.call(agent, "submit_checker_trial", rerun=rig.trial)
    assert refused["ok"] is False and refused["code"] == "budget_review"
    need = json.loads(
        (rig.sub.state_dir / "agents" / agent_id / "budget_needed").read_text()
    )["need_milli"]
    assert not any(
        r.kind == "skeptic_rerun" for r in rig.sub.runs.values()
    )  # and the one rerun is not used up
    for _ in range(3):
        rig.hook(agent)
    assert rig.checkers.over_limit(agent_id) == "budget_review"
    control = rig.control()
    control.end_checkers()
    wait_for(lambda: not control._ending, "the stop")
    record = rig.sessions.read_record(agent_id)
    assert (record.state, record.stop_reason) == ("stopped", "budget_review")
    (event,) = rig.events("checker.limit_reached")
    assert event["data"] == {
        "checker": agent_id,
        "reason": "budget_review",
        "agent": "postdoc",
    }
    rig.checkers.step()
    assert list_records(rig.p.notebook, Audit) == []  # the target is not at fault
    assert (
        rig.sessions.checker_queue(rig.sessions.load()[0]) == []
    )  # and it waits for the budget
    news = [line for _, _, line in rig.view.items("postdoc", 0)[1]]
    assert any("checker.limit_reached" in line for line in news)
    assert not [
        1
        for _, _, line in rig.view.items("student1-g1", 0)[1]
        if "checker.limit_reached" in line
    ]
    # The postdoc's request is approved: the lab resumes the same session with its counts afresh.
    append_decision(rig.p.decisions, kind="pool_extension", by="postdoc", target="P-001", value={"node_hours_milli": 10000, "trials": 2000, "days": 7, "review_node_hours_milli": need})  # fmt: skip
    rig.checkers.step()
    assert not (rig.sub.state_dir / "agents" / agent_id / "budget_needed").exists()
    assert rig.checkers.usage(agent_id)["calls"] == 0
    control.start_checkers(), control.drain()
    resumed = rig.sessions.read_record(agent_id)
    assert resumed.state == "running" and resumed.session_id == session
    assert rig.call(agent, "submit_checker_trial", rerun=rig.trial)["ok"]


def test_a_budget_wait_does_not_end_while_the_approved_room_is_too_small(make_rig):
    rig = make_rig(budget={**SUBMISSION_LAB["budget"], "review": 0.001})
    agent_id = rig.skeptic()
    rig.sessions.start(agent_id)
    assert (
        rig.call(rig.agent(agent_id), "submit_checker_trial", rerun=rig.trial)["code"]
        == "budget_review"
    )
    rig.sessions.stop(agent_id, reason="budget_review")
    append_decision(rig.p.decisions, kind="pool_extension", by="postdoc", target="P-001", value={"node_hours_milli": 10000, "trials": 2000, "days": 7, "review_node_hours_milli": 1})  # fmt: skip
    rig.checkers.step()
    assert (rig.sub.state_dir / "agents" / agent_id / "budget_needed").exists()


def test_extend_pool_review_node_hours_always_files_a_request_and_is_phase_2(make_rig):
    rig = make_rig()
    postdoc = make_agent("postdoc", "postdoc")
    # The tool is the one the postdoc already has; the flow tools of ``make_phase1`` hold it.
    result = rig.p.flow.extend_pool(postdoc, ExtendPool(problem="P-001", node_hours=10, trials=2000, days=7, reason="more reviews", review_node_hours=3))  # fmt: skip
    request = next(r for r, d in rig.sub.approvals() if r.id == result["approval"])
    assert (
        request.subject.type == "beyond_ceiling"
        and request.subject.change["review_node_hours_milli"] == 3000
    )
    assert (
        rig.sub.review_budget(rig.sub.find(Problem, "P-001")[0]) == 2000
    )  # not yet approved
    one = make_rig(phase=1)
    with pytest.raises(Refusal, match="phase 2"):
        one.p.flow.extend_pool(postdoc, ExtendPool(problem="P-001", node_hours=10, trials=2000, days=7, reason="r", review_node_hours=3))  # fmt: skip


# --------------------------------------------------------------------------------- gate 1


def test_gate_1_gives_each_role_its_own_arguments(rig):
    skeptic, reviewer = rig.agent(rig.skeptic()), rig.agent(rig.reviewer())
    for agent, arguments in (
        (skeptic, {"template": "poisson", "seeds": [0], "approach": "A-001"}),
        (skeptic, {}),
        (skeptic, {"rerun": "T-999999"}),
        (reviewer, {"rerun": rig.trial}),
        (reviewer, {"seeds": [0]}),
    ):
        refused = rig.call(agent, "submit_checker_trial", **arguments)
        assert refused["ok"] is False and refused["code"] == "invalid", (
            arguments,
            refused,
        )
    assert rig.call(rig.p.agent, "submit_checker_trial", rerun=rig.trial)["code"] == "role"  # fmt: skip
    assert rig.call(skeptic, "submit_trial", template="poisson", seeds=[0], approach="A-001")["code"] == "role"  # fmt: skip
    assert (
        {n: f.is_required() for n, f in SubmitTrial.model_fields.items()}
        == {
            "template": True,
            "overrides": False,
            "seeds": True,
            "approach": True,
            "commit": False,
            "comparison": False,
            "minor": False,
        }
    )  # the student's schema (package L's optional phase-2 commit and comparison, and the minor flag); no checker argument in it
    made = rig.call(skeptic, "submit_checker_trial", rerun=rig.trial)
    run = rig.sub.runs[made["trials"][0]["id"]]
    source = rig.sub.runs[rig.trial]
    assert (run.kind, run.student, run.template, run.commit, run.seed, run.approach) == ("skeptic_rerun", skeptic.lab_id, source.template, source.commit, source.seed, source.approach)  # fmt: skip
    again = rig.call(skeptic, "submit_checker_trial", rerun=rig.trial)
    assert again["code"] == "invalid" and "one rerun" in again["reason"]


def test_a_review_test_runs_at_the_head_on_the_review_branch_and_is_charged_to_the_review_budget(
    rig,
):
    agent_id = rig.reviewer()
    reviewer = rig.agent(agent_id)
    pool_before = rig.sub.spent(problem="P-001")
    made = rig.call(
        reviewer,
        "submit_checker_trial",
        template="poisson",
        seeds=[0, 1],
        overrides=["optim.lr=0.1"],
    )
    assert made["ok"], made
    runs = [rig.sub.runs[t["id"]] for t in made["trials"]]
    assert {(r.kind, r.commit, r.branch, r.student, r.approach) for r in runs} == {("review_test", rig.head, "review/RV-001", agent_id, None)}  # fmt: skip
    used, _ = rig.sub.spent(kinds=REVIEW_KINDS, problem="P-001")
    assert used > 0 and rig.sub.spent(problem="P-001")[0] - pool_before[0] == used
    assert (
        rig.call(
            reviewer,
            "submit_checker_trial",
            template="poisson",
            seeds=[0],
            overrides=["bad"],
        )["code"]
        == "invalid"
    )
    assert (
        rig.call(reviewer, "submit_checker_trial", template="nope", seeds=[0])["code"]
        == "invalid"
    )


def test_a_paused_checker_cannot_submit_a_trial(rig):
    agent_id = rig.skeptic()
    rig.sessions.start(agent_id)
    rig.sessions.stop(agent_id, reason="security", state="paused")
    assert (
        rig.call(rig.agent(agent_id), "submit_checker_trial", rerun=rig.trial)["code"]
        == "paused"
    )


# ------------------------------------------------------------------------------------ tools


def audit_fields(**changes):
    return {
        "method_vs_code": "the code does what the text says",
        "config_check": "the keys differ",
        "verdict": "pass",
        "body": "<script>alert(1)</script>",
        **changes,
    }


def test_write_audit_refuses_the_labs_placeholder_for_held_text(rig):
    agent_id = rig.skeptic()
    rig.sessions.start(agent_id)
    got = rig.call(
        rig.agent(agent_id), "write_audit", **audit_fields(config_check=HELD)
    )
    assert got["code"] == "invalid" and "placeholder" in got["reason"]
    assert not list_records(rig.p.notebook, Audit)


def test_write_audit_takes_a_rederived_value_as_text_and_refuses_a_number_with_a_clear_message(
    rig,
):
    """Z6: ``reported`` and ``recomputed`` are text; a float (or an integer) is refused by its own rule, never by the hashing rule for floats."""
    agent_id = rig.skeptic()
    rig.sessions.start(agent_id)
    skeptic = rig.agent(agent_id)
    cell = {
        "cell": "fine grid",
        "reported": "0.0042",
        "recomputed": "0.0011",
        "match": False,
    }
    for field, value in (("reported", 0.0042), ("recomputed", 3)):
        got = rig.call(
            skeptic, "write_audit", **audit_fields(rederived=[{**cell, field: value}])
        )
        assert (
            got["code"] == "invalid"
            and "as text, as the report shows it" in got["reason"]
        ), got
        assert "hashed" not in got["reason"] and field in got["reason"], got
    assert not list_records(rig.p.notebook, Audit)
    assert rig.call(skeptic, "write_audit", **audit_fields(rederived=[cell]))["ok"]
    assert list_records(rig.p.notebook, Audit)[0].rederived[0].recomputed == "0.0011"


def test_write_audit_of_a_report_rederives_every_placeholder_cell(rig):
    """An audit of a report holds at least one ``rederived`` entry per placeholder cell of its tables (Plan L551), so an empty audit is refused
    with the cells named (a real skeptic at low effort wrote one in the Claude site test, 23 Dec 2026)."""
    report, body = rig.sub.find(Report, "RP-001")
    cells = {
        "coarse grid": f"{{{{{rig.trial}:rel_l2}}}}",
        "fine grid": f"{{{{{rig.trial}:rel_l2}}}}",
    }
    write_record(
        rig.p.notebook, report.model_copy(update={"tables": {"error": cells}}), body
    )
    agent_id = rig.skeptic()
    rig.sessions.start(agent_id)
    skeptic = rig.agent(agent_id)
    entry = {
        "cell": "error / coarse grid",
        "reported": "as shown",
        "recomputed": "the same",
        "match": True,
    }
    for rederived in ([], [entry]):
        got = rig.call(skeptic, "write_audit", **audit_fields(rederived=rederived))
        assert (
            got["code"] == "invalid"
            and "2 placeholder cells" in got["reason"]
            and rig.trial in got["reason"]
        ), got
    assert not list_records(rig.p.notebook, Audit)
    both = [entry, {**entry, "cell": "error / fine grid"}]
    assert rig.call(skeptic, "write_audit", **audit_fields(rederived=both))["ok"]


def test_write_audit_compute_compared_refuses_what_the_records_contradict(rig):
    """D-210: ``equal: true`` over trials of different steps is refused with each trial's steps; an unknown id is ``no trial``; ``equal: false`` is stored."""
    long = "T-000099"
    rig.sub.runs[long] = rig.sub.runs[rig.trial].model_copy(update={"trial": long, "steps": 8000})  # fmt: skip
    agent_id = rig.skeptic()
    rig.sessions.start(agent_id)
    skeptic = rig.agent(agent_id)
    entry = {"result": [long], "compared_with": [rig.trial], "equal": True}
    got = rig.call(skeptic, "write_audit", **audit_fields(compute_compared=[entry]))
    assert got["code"] == "invalid" and f"{long} 8000 steps" in got["reason"] and f"{rig.trial} {rig.sub.runs[rig.trial].steps} steps" in got["reason"], got  # fmt: skip
    missing = {**entry, "compared_with": ["T-000777"]}
    got = rig.call(skeptic, "write_audit", **audit_fields(compute_compared=[missing]))
    assert got["code"] == "not_found" and got["reason"] == "no trial T-000777", got
    assert not list_records(rig.p.notebook, Audit)
    unequal = {**entry, "equal": False}
    assert rig.call(skeptic, "write_audit", **audit_fields(compute_compared=[unequal]))["ok"]  # fmt: skip
    assert list_records(rig.p.notebook, Audit)[0].compute_compared[0].equal is False


def test_write_audit_of_a_report_that_names_an_uncited_trial_lists_it_in_compute_compared(
    rig,
):
    """D-210: the claim or summary of a report names a visible trial the report does not cite: refused until an entry names it. A report that names only its own trials is not."""
    other = "T-000099"
    rig.sub.runs[other] = rig.sub.runs[rig.trial].model_copy(update={"trial": other, "steps": 8000})  # fmt: skip
    report, body = rig.sub.find(Report, "RP-001")
    write_record(rig.p.notebook, report.model_copy(update={"claim": f"Better than {other}.", "trial_ids": [rig.trial]}), body)  # fmt: skip
    agent_id = rig.skeptic()
    rig.sessions.start(agent_id)
    skeptic = rig.agent(agent_id)
    got = rig.call(skeptic, "write_audit", **audit_fields())
    assert got["code"] == "invalid" and other in got["reason"] and "compute_compared" in got["reason"], got  # fmt: skip
    entry = {"result": [rig.trial], "compared_with": [other], "equal": False}
    assert rig.call(skeptic, "write_audit", **audit_fields(compute_compared=[entry]))["ok"]  # fmt: skip


def test_an_entry_that_only_names_the_uncited_trial_does_not_list_it(rig):
    """D-210 review: T-x against T-x is no comparison with the report's trials; the entry needs a trial of the report on its other side."""
    other = "T-000099"
    rig.sub.runs[other] = rig.sub.runs[rig.trial].model_copy(update={"trial": other, "steps": 8000})  # fmt: skip
    report, body = rig.sub.find(Report, "RP-001")
    write_record(rig.p.notebook, report.model_copy(update={"claim": f"Better than {other}.", "trial_ids": [rig.trial]}), body)  # fmt: skip
    agent_id = rig.skeptic()
    rig.sessions.start(agent_id)
    skeptic = rig.agent(agent_id)
    entry = {"result": [other], "compared_with": [other], "equal": True}
    got = rig.call(skeptic, "write_audit", **audit_fields(compute_compared=[entry]))
    assert got["code"] == "invalid" and "a trial of the report on the other" in got["reason"], got  # fmt: skip


def test_write_audit_compute_compared_answers_a_hidden_run_as_an_unknown_id(rig):
    """D-210 (review): a hidden run with a ``T-`` id (``planted``, ``full_eval``) is ``no trial``, word for word as an unknown id; one named in a claim is not asked for."""
    hidden = "T-000098"
    rig.sub.runs[hidden] = rig.sub.runs[rig.trial].model_copy(update={"trial": hidden, "kind": "planted", "steps": 8000})  # fmt: skip
    report, body = rig.sub.find(Report, "RP-001")
    write_record(rig.p.notebook, report.model_copy(update={"claim": f"Better than {hidden}.", "trial_ids": [rig.trial]}), body)  # fmt: skip
    agent_id = rig.skeptic()
    rig.sessions.start(agent_id)
    skeptic = rig.agent(agent_id)
    for t in (hidden, "T-000777"):
        entry = {"result": [rig.trial], "compared_with": [t], "equal": True}
        got = rig.call(skeptic, "write_audit", **audit_fields(compute_compared=[entry]))
        assert got["code"] == "not_found" and got["reason"] == f"no trial {t}", got
    assert rig.call(skeptic, "write_audit", **audit_fields())["ok"]


def test_write_audit_of_a_report_naming_only_its_own_trial_needs_no_compute_compared(
    rig,
):
    """D-210: the rule is for an id the report does not cite; citing its own trial in the claim is fine (and a cell placeholder is not an id in the text)."""
    report, body = rig.sub.find(Report, "RP-001")
    write_record(rig.p.notebook, report.model_copy(update={"claim": f"{rig.trial} converges.", "trial_ids": [rig.trial]}), body)  # fmt: skip
    agent_id = rig.skeptic()
    rig.sessions.start(agent_id)
    assert rig.call(rig.agent(agent_id), "write_audit", **audit_fields())["ok"]


def test_write_audit_stores_the_record_ends_the_session_and_refuses_a_second_call(rig):
    agent_id = rig.skeptic()
    rig.sessions.start(agent_id)
    skeptic = rig.agent(agent_id)
    foreign = rig.call(skeptic, "write_audit", **audit_fields(rerun_trial=rig.trial))
    assert foreign["code"] == "invalid" and "not a rerun of yours" in foreign["reason"]
    assert rig.call(rig.p.agent, "write_audit", **audit_fields())["code"] == "role"
    result = rig.call(skeptic, "write_audit", **audit_fields())
    assert result["ok"] and result["audit"] == "AU-001"
    (audit,) = list_records(rig.p.notebook, Audit)
    assert (audit.originator, audit.skeptic, audit.target, audit.verdict) == (
        agent_id,
        agent_id,
        "RP-001",
        "pass",
    )
    text = next(rig.p.notebook.glob("audits/AU-001.md")).read_text()
    body = text.split("Audit\n", 1)[1]
    assert "> \\<script>" in body and not re.search(
        r"(?<!\\)<", body
    )  # R-SHOW: the body is a quoted block with no raw HTML
    again = rig.call(skeptic, "write_audit", **audit_fields())
    assert again["code"] == "invalid" and "already" in again["reason"]
    rig.checkers.pool.shutdown(wait=True)
    record = rig.sessions.read_record(agent_id)
    assert (record.state, record.stop_reason) == ("stopped", "submitted")
    events = rig.events(
        "audit.submitted"
    )  # the author, and the postdoc that waits for it
    assert [e["data"]["agent"] for e in events] == [["student1-g1", "postdoc"]] and {e["subject"] for e in events} == {"AU-001"}  # fmt: skip
    assert rig.sessions.checker_queue(rig.sessions.load()[0]) == []  # final


def test_an_audit_may_name_its_own_rerun(rig):
    agent_id = rig.skeptic()
    rig.sessions.start(agent_id)
    skeptic = rig.agent(agent_id)
    rerun = rig.call(skeptic, "submit_checker_trial", rerun=rig.trial)["trials"][0][
        "id"
    ]
    assert rig.call(skeptic, "write_audit", **audit_fields(rerun_trial=rerun))["ok"]
    assert list_records(rig.p.notebook, Audit)[0].rerun_trial == rerun
    rig.checkers.pool.shutdown(wait=True)


def test_a_skeptic_of_a_candidate_gets_an_audit_with_a_candidate_target(rig):
    agent_id = rig.checkers.assign(
        "skeptic",
        target="C-P-001-R1",
        kind="candidate",
        inputs=[],
        problem="P-001",
        detail={"author": "student1-g1"},
    )
    rig.sessions.start(agent_id)
    assert rig.call(rig.agent(agent_id), "write_audit", **audit_fields())["ok"]
    assert list_records(rig.p.notebook, Audit)[0].target == "C-P-001-R1"
    rig.checkers.pool.shutdown(wait=True)


def review_fields(**changes):
    return {"verdict": "fail", "findings": [{"severity": "major", "location": "feature.py", "description": "d", "test": "tests/test_b.py"}], "tests_added": ["tests/test_b.py"], "body": "b", **changes}  # fmt: skip


def test_the_lab_counts_a_reviews_tests_and_a_pass_needs_the_newest_to_pass(rig):
    assert "tests_run" not in SubmitReview.model_fields  # a lab field: no tool takes it
    agent_id = rig.reviewer(requested_by="student2-g1", recheck_of=None)
    reviewer = rig.agent(agent_id)
    refused = rig.call(reviewer, "submit_review", **review_fields())
    assert refused["code"] == "invalid" and "finished review_test" in refused["reason"]
    rig.call(reviewer, "submit_checker_trial", template="poisson", seeds=[0])
    assert (
        rig.call(reviewer, "submit_review", **review_fields())["code"] == "invalid"
    )  # started, not finished
    finish_test_run(rig, agent_id, exit_code=1)
    assert (
        rig.call(reviewer, "submit_review", **review_fields(verdict="pass"))["code"]
        == "invalid"
    )
    result = rig.call(reviewer, "submit_review", **review_fields())
    assert result["ok"] and result["review"] == "RV-001"
    (review,) = list_records(rig.p.notebook, Review)
    assert (
        review.tests_run == {"passed": 0, "failed": 1}
        and review.commit_range == f"{rig.base}..{rig.head}"
    )
    assert (review.requested_by, review.reviewer, review.originator, review.purpose) == ("student2-g1", agent_id, agent_id, "add feature")  # fmt: skip
    assert rig.call(reviewer, "submit_review", **review_fields())["code"] == "invalid"
    rig.checkers.pool.shutdown(wait=True)
    (told,) = rig.events(
        "review.submitted"
    )  # one event for the author, the requester and the postdoc (D-186)
    assert told["data"]["agent"] == ["student1-g1", "student2-g1", "postdoc"]


def test_a_reviewer_cannot_write_the_lab_only_verdict_not_finished(rig):
    """D-186: ``not_finished`` is the lab's own verdict, so the tool takes ``pass`` or ``fail`` only."""
    agent_id = rig.reviewer()
    refused = rig.call(rig.agent(agent_id), "submit_review", **review_fields(verdict="not_finished"))  # fmt: skip
    assert not refused["ok"] and refused["reason"].startswith("verdict: Input should be 'pass' or 'fail' (")  # fmt: skip
    assert list_records(rig.p.notebook, Review) == []


def test_a_passing_review_with_a_passing_newest_test(rig):
    agent_id = rig.reviewer()
    reviewer = rig.agent(agent_id)
    rig.call(reviewer, "submit_checker_trial", template="poisson", seeds=[0])
    finish_test_run(rig, agent_id, exit_code=0)
    assert rig.call(reviewer, "submit_review", verdict="pass", body="ok")["ok"]
    assert list_records(rig.p.notebook, Review)[0].tests_run == {
        "passed": 1,
        "failed": 0,
    }
    rig.checkers.pool.shutdown(wait=True)


def test_a_pass_judges_the_newest_batch_and_a_lab_fault_is_not_a_failed_test(rig):
    """Spec Sec. 5.5.3, item 4: every seed of the newest batch must pass; a run that a lab fault ended is neither passed nor failed, and its retry stands for it."""
    agent_id = rig.reviewer()
    reviewer = rig.agent(agent_id)
    first = rig.call(reviewer, "submit_checker_trial", template="poisson", seeds=[0, 1])
    a, b = (t["id"] for t in first["trials"])
    finish_test_run(rig, agent_id, 1, trial=a)
    finish_test_run(
        rig, agent_id, 0, trial=b
    )  # the newest id passed, its batch-mate did not
    refused = rig.call(reviewer, "submit_review", verdict="pass", body="ok")
    assert refused["code"] == "invalid" and a in refused["reason"]
    second = rig.call(reviewer, "submit_checker_trial", template="poisson", seeds=[2])["trials"][0]["id"]  # fmt: skip
    finish_test_run(rig, agent_id, 0, trial=second)
    third = rig.call(reviewer, "submit_checker_trial", template="poisson", seeds=[3])["trials"][0]["id"]  # fmt: skip
    finish_test_run(
        rig, agent_id, -1, trial=third, failure="node_fault"
    )  # a lab fault: not counted
    tests, why = rig.checkers.own_test_runs(agent_id)
    assert (
        tests == {"passed": 2, "failed": 1} and third in why
    )  # no retry yet: not passed
    rig.sub.retry_lab_faults()
    (retry,) = (t for t, r in rig.sub.runs.items() if r.retry_of == third)
    finish_test_run(rig, agent_id, 0, trial=retry)
    assert rig.checkers.own_test_runs(agent_id) == ({"passed": 3, "failed": 1}, None)
    assert rig.call(reviewer, "submit_review", verdict="pass", body="ok")["ok"]
    rig.checkers.pool.shutdown(wait=True)


def test_a_run_that_failed_without_an_exit_code_is_a_failed_test(rig):
    """A timeout or an out-of-memory kill leaves a ``failed`` run with no exit code and no ``finished_at``: it is judged by its state."""
    agent_id = rig.reviewer()
    reviewer = rig.agent(agent_id)
    rig.call(reviewer, "submit_checker_trial", template="poisson", seeds=[0])
    finish_test_run(rig, agent_id, None, failure="timeout")
    assert rig.checkers.own_test_runs(agent_id)[0] == {"passed": 0, "failed": 1}
    refused = rig.call(reviewer, "submit_review", verdict="pass", body="ok")
    assert refused["code"] == "invalid", refused
    assert rig.call(reviewer, "submit_review", **review_fields())[
        "ok"
    ]  # a failing review may be submitted
    rig.checkers.pool.shutdown(wait=True)


def test_a_retry_does_not_hide_a_real_failure_of_its_batch(rig):
    """Seeds 0 and 1 run as one batch: 0 fails for real, 1 is lost to a lab fault and its retry passes. The batch has not passed."""
    agent_id = rig.reviewer()
    reviewer = rig.agent(agent_id)
    first = rig.call(reviewer, "submit_checker_trial", template="poisson", seeds=[0, 1])
    real, lost = (t["id"] for t in first["trials"])
    finish_test_run(rig, agent_id, 1, trial=real)
    finish_test_run(rig, agent_id, None, trial=lost, failure="node_fault")
    rig.sub.retry_lab_faults()
    (retry,) = (t for t, r in rig.sub.runs.items() if r.retry_of == lost)
    finish_test_run(rig, agent_id, 0, trial=retry)
    assert rig.checkers.own_test_runs(agent_id) == ({"passed": 1, "failed": 1}, rig.checkers.own_test_runs(agent_id)[1])  # fmt: skip
    refused = rig.call(reviewer, "submit_review", verdict="pass", body="ok")
    assert refused["code"] == "invalid" and real in refused["reason"], refused


def test_a_late_retry_of_an_older_batch_does_not_make_it_the_newest(rig):
    """Batch 1 is lost to a lab fault; batch 2 fails; the retry of batch 1 (a higher trial id than batch 2's run) passes. Batch 2 is still the newest."""
    agent_id = rig.reviewer()
    reviewer = rig.agent(agent_id)
    one = rig.call(reviewer, "submit_checker_trial", template="poisson", seeds=[0])["trials"][0]["id"]  # fmt: skip
    finish_test_run(rig, agent_id, None, trial=one, failure="node_fault")
    two = rig.call(reviewer, "submit_checker_trial", template="poisson", seeds=[1])["trials"][0]["id"]  # fmt: skip
    finish_test_run(rig, agent_id, 1, trial=two)
    rig.sub.retry_lab_faults()
    (retry,) = (t for t, r in rig.sub.runs.items() if r.retry_of == one)
    assert retry > two
    finish_test_run(rig, agent_id, 0, trial=retry)
    refused = rig.call(reviewer, "submit_review", verdict="pass", body="ok")
    assert refused["code"] == "invalid" and two in refused["reason"], refused
    third = rig.call(reviewer, "submit_checker_trial", template="poisson", seeds=[2])["trials"][0]["id"]  # fmt: skip
    finish_test_run(rig, agent_id, 0, trial=third)  # a new batch that passes
    assert rig.call(reviewer, "submit_review", verdict="pass", body="ok")["ok"]
    rig.checkers.pool.shutdown(wait=True)


def test_a_checker_with_its_record_written_and_its_session_still_running_is_ended_by_the_step(
    rig,
):
    agent_id = rig.skeptic()
    rig.sessions.start(agent_id)
    agent = rig.agent(agent_id)
    ended = rig.checkers.finish
    rig.checkers.finish = lambda agent: None  # the stop of ``finish`` never ran
    assert rig.call(agent, "write_audit", **audit_fields())["ok"]
    del rig.checkers.finish
    assert rig.sessions.read_record(agent_id).state == "running"
    pending = rig.checkers.ending[agent_id] = (
        Future()
    )  # a stop under way: the step leaves it alone
    rig.checkers.step()
    assert rig.sessions.read_record(agent_id).state == "running"
    pending.set_result(None)
    rig.checkers.step()
    rig.checkers.pool.shutdown(wait=True)
    record = rig.sessions.read_record(agent_id)
    assert (record.state, record.stop_reason) == ("stopped", "submitted")
    assert ended.__func__ is type(rig.checkers).finish


def test_a_retried_lab_fault_of_a_skeptic_does_not_use_up_its_one_rerun(rig):
    agent_id = rig.skeptic()
    skeptic = rig.agent(agent_id)
    lost = rig.call(skeptic, "submit_checker_trial", rerun=rig.trial)["trials"][0]["id"]
    for state, data in (("approved", {}), ("queued", {}), ("failed", {"failure": "node_fault"})):  # fmt: skip
        if rig.sub.state(lost) != state:
            rig.sub.move([lost], state, **data)
    assert "one rerun" in rig.call(skeptic, "submit_checker_trial", rerun=rig.trial)["reason"]  # the retry is not made yet  # fmt: skip
    rig.sub.retry_lab_faults()
    (retry,) = (t for t, r in rig.sub.runs.items() if r.retry_of == lost)
    assert (
        rig.sub.runs[retry].student == agent_id
    )  # the checker's, so the lab's budget is the review budget
    assert "one rerun" in rig.call(skeptic, "submit_checker_trial", rerun=rig.trial)["reason"]  # the retry holds the one  # fmt: skip


def test_a_checker_whose_assignment_is_over_is_not_resumed(rig):
    agent_id = rig.skeptic()
    rig.sessions.start(agent_id)
    rig.sessions.stop(agent_id, reason="submitted")
    with pytest.raises(ValueError, match="assignment is over"):
        rig.control().resume(agent_id)
    assert rig.sessions.read_record(agent_id).state == "stopped"


def test_a_record_written_in_a_budget_wind_down_is_made_final_by_the_step_too(make_rig):
    """``finish`` does it when it meets the stopped session; if its stop never ran (a crash), ``Checkers.step`` does."""
    rig = make_rig(
        budget={**SUBMISSION_LAB["budget"], "review": 0.001},
        checkers={"skeptic": {"max_tool_calls": 3, "max_minutes": 60}},
    )
    agent_id = rig.skeptic()
    rig.sessions.start(agent_id)
    agent = rig.agent(agent_id)
    assert (
        rig.call(agent, "submit_checker_trial", rerun=rig.trial)["code"]
        == "budget_review"
    )
    rig.sessions.stop(agent_id, reason="budget_review")
    rig.checkers.finish = lambda agent: None
    assert rig.call(agent, "write_audit", **audit_fields())["ok"]
    rig.checkers.step()
    assert rig.sessions.read_record(agent_id).stop_reason == "submitted"
    assert not (rig.sub.state_dir / "agents" / agent_id / "budget_needed").exists()
    assert agent_id not in rig.sessions.checker_queue(rig.sessions.load()[0])


def test_finish_makes_a_session_stopped_for_a_budget_wait_final(make_rig):
    rig = make_rig(
        budget={**SUBMISSION_LAB["budget"], "review": 0.001},
        checkers={"skeptic": {"max_tool_calls": 3, "max_minutes": 60}},
    )
    agent_id = rig.skeptic()
    rig.sessions.start(agent_id)
    agent = rig.agent(agent_id)
    assert (
        rig.call(agent, "submit_checker_trial", rerun=rig.trial)["code"]
        == "budget_review"
    )
    rig.sessions.stop(agent_id, reason="budget_review")
    assert rig.call(agent, "write_audit", **audit_fields())["ok"]
    rig.checkers.pool.shutdown(wait=True)
    assert rig.sessions.read_record(agent_id).stop_reason == "submitted"
    assert not (rig.sub.state_dir / "agents" / agent_id / "budget_needed").exists()


def test_an_approved_extension_never_lowers_the_pool(make_rig):
    """A request for 20 node-hours is open when another extension raises the pool to 40: its approval writes the larger values (the pool only grows)."""
    rig = make_rig()
    postdoc = make_agent("postdoc", "postdoc")
    ident = rig.p.flow.extend_pool(postdoc, ExtendPool(problem="P-001", node_hours=20, trials=2000, days=7, reason="r", review_node_hours=3))["approval"]  # fmt: skip
    append_decision(rig.p.decisions, kind="pool_extension", by="postdoc", target="P-001", value={"node_hours_milli": 40000, "trials": 3000, "days": 9})  # fmt: skip
    found = read_state_json(rig.sub.state_dir / "approvals" / f"{ident}.json", ApprovalRequest)  # fmt: skip
    append_decision(rig.p.decisions, kind="approval", by="professor", target=ident, value="approve", request_sha256=found.sha256)  # fmt: skip
    rig.p.flow.step()
    problem = rig.sub.find(Problem, "P-001")[0]
    pool = rig.sub.pool(problem)
    assert (pool.node_hours, pool.trials, pool.days) == (40000, 3000, 9)
    assert (
        rig.sub.review_budget(problem) == 2000 + 3000
    )  # the lab's setting and the approved review hours


def investigation_fields(**changes):
    return {
        "verdict": "reject",
        "answers": {k: "a" for k in ANSWER_KEYS},
        "not_checked": "nothing",
        "body": "b",
        **changes,
    }


def test_submit_investigation_needs_the_seven_answers_and_not_the_labs_own_verdict(rig):
    agent_id = rig.investigator()
    investigator = rig.agent(agent_id)
    assert (
        rig.call(
            investigator,
            "submit_investigation",
            **investigation_fields(answers={"fault_real": "yes"}),
        )["code"]
        == "invalid"
    )
    assert (
        rig.call(
            investigator,
            "submit_investigation",
            **investigation_fields(verdict="not_finished"),
        )["code"]
        == "invalid"
    )
    write_record(rig.p.notebook, Request(id="R-0001", originator="student1-g1", created_at=NOW, reason="fault", problem="P-001", student="student1-g1", judged=False, round_cap=4))  # fmt: skip
    result = rig.call(investigator, "submit_investigation", **investigation_fields())
    assert result == {"ok": True, "investigation": "IV-001"}
    (study,) = list_records(rig.p.notebook, Investigation)
    assert (
        study.fault,
        study.proposal,
        study.owner_only_candidates,
        study.requested_by,
    ) == ("R-0001", "loosen delta", 0, "postdoc")
    assert (
        rig.call(investigator, "submit_investigation", **investigation_fields())["code"]
        == "invalid"
    )
    rig.checkers.pool.shutdown(wait=True)
    assert [e["data"]["agent"] for e in rig.events("investigation.submitted")] == [
        ["postdoc"]
    ]


def test_an_agent_without_an_assignment_is_refused(rig):
    agent = make_agent("skeptic-RP-777", "skeptic")
    assert rig.call(agent, "write_audit", **audit_fields())["code"] == "not_found"


# ----------------------------------------------------------------------------------- views


def candidate(rig, **fields):
    record = Candidate(**{
        "id": "C-P-001-01", "problem": "P-001", "number": 1, "nominated_at": NOW, "level": 0.01, "commit": "e" * 40, "approach": "A-001",
        "trials": [], "best_trials": [], "review": "placeholder", "challenger_runs": ["H-000123"], "best_runs": ["H-000124"],
        "rounded_full_score": 0.123456789, **fields,
    })  # fmt: skip
    path = rig.p.tools.candidate_dir / "P-001" / f"{record.id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(record.model_dump_json())


def test_write_audit_of_a_candidate_is_not_held_to_the_claim_rule(rig):
    """D-210: rule 3 reads a report's claim and summary; an audit of a candidate with an entry of its own writes."""
    candidate(rig)
    agent_id = rig.checkers.assign("skeptic", target="C-P-001-01", kind="candidate", inputs=["C-P-001-01"], problem="P-001", detail={"author": "student1-g1"})  # fmt: skip
    rig.sessions.start(agent_id)
    entry = {"result": [rig.trial], "compared_with": [rig.trial], "equal": True}
    assert rig.call(rig.agent(agent_id), "write_audit", **audit_fields(compute_compared=[entry]))["ok"]  # fmt: skip


def test_a_skeptic_sees_a_candidate_only_as_its_released_verdict_and_rounded_score(rig):
    candidate(rig)
    agent_id = rig.checkers.assign("skeptic", target="C-P-001-01", kind="candidate", inputs=["C-P-001-01"], problem="P-001", detail={"author": "student1-g1"})  # fmt: skip
    rig.sessions.start(agent_id)
    state = rig.call(rig.agent(agent_id), "lab_state")
    shown = json.dumps(state)
    assert state["assignment"]["candidate"] == {
        "status": "under_evaluation",
        "full_rounded": None,
    }
    assert (
        not HIDDEN_ID.search(shown) and "0.1234" not in shown and "H-0001" not in shown
    )
    append_decision(rig.p.decisions, kind="acceptance", by="lab_manager", target="C-P-001-01", value={"verdict": "accepted", "rounded_full_score": -1.5})  # fmt: skip
    released = rig.call(rig.agent(agent_id), "lab_state")["assignment"]["candidate"]
    assert released == {"status": "accepted", "full_rounded": -1.5}
    for tool, arguments in (
        ("leaderboard", {"problem": "P-001"}),
        ("get_trial", {"trial": rig.trial}),
        ("read_rules", {}),
    ):
        assert not HIDDEN_ID.search(json.dumps(rig.call(rig.agent(agent_id), tool, **arguments))) and "0.1234" not in json.dumps(rig.call(rig.agent(agent_id), tool, **arguments))  # fmt: skip


def test_a_skeptics_lab_state_lists_its_inputs_and_what_is_left(rig):
    agent_id = rig.skeptic()
    rig.sessions.start(agent_id)
    view = rig.call(rig.agent(agent_id), "lab_state")["assignment"]
    assert (
        view["target"] == "RP-001"
        and view["inputs"][0]
        == {"id": "RP-001", "path": "problems/P-001/reports/RP-001.md"}
        and view["inputs"][1]["path"] is None
    )
    assert (
        view["may_still_run"]["rerun_left"] is True
        and view["may_still_run"]["review_node_hours_left"] == 2
    )
    assert (view["tool_calls_left"], view["minutes_left"]) == (150, 60.0)
    rig.call(rig.agent(agent_id), "submit_checker_trial", rerun=rig.trial)
    again = rig.call(rig.agent(agent_id), "lab_state")["assignment"]
    assert (
        again["may_still_run"]["rerun_left"] is False
        and again["may_still_run"]["review_node_hours_left"] < 2
    )


def test_a_reviewers_lab_state_has_the_range_tests_citations_and_the_earlier_review(
    make_rig,
):
    project = {**SUBMISSION_LAB["project"], "test_paths": ["tests/*.py"]}
    rig = make_rig(project=project)
    earlier = Review(id="RV-007", originator="reviewer-RV-007", created_at=NOW, verdict="fail", commit_range="a..b", purpose="p", requested_by="lab_manager", reviewer="reviewer-RV-007", findings=[{"severity": "major", "location": "x.py", "description": "bad ‮ text", "test": "t"}])  # fmt: skip
    write_record(rig.p.notebook, earlier)
    emit(rig.sub.events, "citation.flagged", rig.head, "a citation was flagged", data={"agent": "student1-g1", "keys": ["smith2020"], "commit": rig.head})  # fmt: skip
    emit(rig.sub.events, "citation.flagged", "f" * 40, "another commit", data={"agent": "student1-g1", "keys": ["other"], "commit": "f" * 40})  # fmt: skip
    agent_id = rig.reviewer(purpose="add ‮ feature", recheck_of=["RV-007"])
    state = rig.view.lab_state(rig.agent(agent_id), SimpleNamespace())["assignment"][
        "review"
    ]
    assert (
        state["range"] == f"{rig.base}..{rig.head}"
        and state["purpose"] == "add <U+202E> feature"
    )
    assert state["existing_tests"] == ["tests/test_a.py"] and state["test_paths"] == [
        "tests/*.py"
    ]
    assert state["citations_flagged"] == [{"commit": rig.head, "keys": ["smith2020"]}]
    assert (
        state["recheck_of"][0]["review"] == "RV-007"
        and "<U+202E>" in state["recheck_of"][0]["findings"][0]["description"]
    )


def test_an_investigators_lab_state_shows_the_fault_the_proposal_and_the_thread(rig):
    write_record(rig.p.notebook, Request(id="R-0001", originator="student1-g1", created_at=NOW, reason="fault", problem="P-001", student="student1-g1", judged=False, round_cap=4, thread_id="42", fields={"suspected": "a ‮ fault"}))  # fmt: skip
    agent_id = rig.investigator()
    study = rig.view.lab_state(rig.agent(agent_id), SimpleNamespace())["assignment"][
        "study"
    ]
    assert (
        study["thread_id"] == "42"
        and study["proposal"] == "loosen delta"
        and json.loads(study["parameters"]) == {"delta": 0.1}
    )
    assert (
        "<U+202E>" in study["fault_request"]["fields"]
        and study["fault_request"]["path"] == "requests/R-0001.md"
    )


# --------------------------------------------------------------------------------- stop rule


def test_the_stop_rule_blocks_a_checker_until_it_submits_or_has_a_trial_in_flight(rig):
    agent_id = rig.skeptic()
    rig.sessions.start(agent_id)
    skeptic = rig.agent(agent_id)
    blocked = rig.hook(skeptic, "stop")
    assert blocked == {
        "decision": "block",
        "reason": f"Your assignment {agent_id} is not submitted yet.",
    }
    rig.call(
        skeptic, "submit_checker_trial", rerun=rig.trial
    )  # its own trial is in flight
    assert rig.hook(skeptic, "stop")["decision"] == "allow"
    for t, r in rig.sub.runs.items():
        if r.student == agent_id:
            rig.sub.move([t], "cancelled")
    assert rig.hook(skeptic, "stop")["decision"] == "block"
    for _ in range(STOP_LIMIT - 1):
        assert rig.hook(skeptic, "stop")["decision"] == "block"
    assert (
        rig.hook(skeptic, "stop")["decision"] == "allow"
    )  # the 8-in-a-row bound of Section 5.4
    assert rig.events("agent.stop_gate_exhausted")
    rig.call(skeptic, "write_audit", **audit_fields())
    assert rig.hook(skeptic, "stop")["decision"] == "allow"
    rig.checkers.pool.shutdown(wait=True)


def test_a_checker_may_stop_at_phase_1(make_rig):
    rig = make_rig(phase=1)
    rig.sessions.create("skeptic-RP-001")
    assert rig.hook(rig.agent("skeptic-RP-001"), "stop") == {
        "decision": "allow",
        "reason": "",
    }


def test_a_review_pending_refusal_says_to_wait_and_an_unreviewed_one_to_call_request_review():  # D-208
    waits = [
        not_covered("a" * 40, "RV-001", status) for status in ("started", "pending")
    ]
    assert all(r.code == "review_pending" and "RV-001" in r.reason and "review.submitted" in r.reason for r in waits)  # fmt: skip
    none = not_covered("a" * 40, None, "uncovered")
    assert none.code == "unreviewed" and "request_review" in none.reason and "review.submitted" not in none.reason  # fmt: skip
