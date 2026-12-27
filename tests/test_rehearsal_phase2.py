# ruff: noqa: F811  (the fixture is imported from another test file and named as an argument)
"""The Phase 2 dress rehearsal in process (package Z, task Z4; plan ``z_plan.md`` Sections 3.2 and 5): every row of the plan's table except T1, T2 and T3.

One lab at ``lab.phase: 2`` is run by the scripted agents of ``tests/rehearsal/scenarios/phase2_*.json``: the postdoc, two students, the
planter (a third student), the stand-in, and the checkers (a skeptic, a reviewer and an investigator, which the lab makes and which the
chain starts when it finds their assignment). The lab is the one ``serve`` builds (``lab_manager._lab_tools``) over the real ``Sessions``
with the fake tmux, podman and the_lab.api of ``conftest``. What is faked: Slurm (``Chain2.slurm``: a job runs, ends, and is scored with
crafted numbers; a ``review_test`` runs the tests of its commit with ``unittest``), the reference lookups (``test_library.Net``), the
fetch (a ``git fetch`` from the agent's clone) and the clock. Every defect, method and number here is made up; the acceptance run's are
in the private repository, which this file never reads.

T1, T2 and T3 (the planted methods, the gap flag and the hidden arms) are site-only (:data:`SITE_ONLY`): they need the acceptance run's
private planter, and the fake scorer here cannot play hidden runs. F6 runs against a lab with ``github`` settings whose GitHub is a stub
(``Chain2.github``): the review fails first, so ``open_pull_request`` is refused before any push or write, and the test checks that
the lab made no call to GitHub but reads.

Each row of the plan's Section 3.2 is one test below that checks the record that must exist before the faulty item could count. They
all read one run of the chain (:func:`run`), so a failure of the chain fails every row with the step that did not match.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import yaml
from autoresearch.durable import read_jsonl
from autoresearch.git_fetch import lab_git
from autoresearch.lab_manager import _lab_tools
from autoresearch.library import Library
from autoresearch.pings import addressed_to
from autoresearch.proxy import ROLE_SETS
from autoresearch.records import (
    Audit,
    Intent,
    Investigation,
    Report,
    Request,
    Review,
    list_records,
)
from autoresearch.sessions import MIRROR_MOUNT, role_of

from helpers import (
    GIT_IDENTITY,
    PROXY_AGENTS,
    ROOMY,
    SUBMISSION_LAB,
    end_job,
    init_project,
    write_case_set,
    write_file,
)
from test_baseline import METHODS
from test_console import fake_tmux  # noqa: F401
from test_library import Net
from test_rehearsal import (
    ACTIONS,
    KEYS,
    Chain,
    agent,
    build_roles,
    journal_of,
    standin_console,
)

PHASE2 = build_roles.load_scenarios(phase=2)
CHECKERS = ("skeptic", "reviewer", "investigator")
PLANTER = "student3-g1"
ITEMS = [
    s["name"].removeprefix("go-")
    for s in PHASE2[PLANTER]["steps"]
    if s["name"].startswith("go-")
]  # the planter's items in the order the chain releases them (a go file each)
WORK = SUBMISSION_LAB["templates"]["poisson"]
CONFIG = {
    "lab": {**SUBMISSION_LAB["lab"], "phase": 2},
    "templates": {
        "poisson_pinn": {**WORK, "max_steps": 40000, "seconds_per_step": 0.0035},
        "poisson_tests": {**WORK, "overridable": ["tests.*"], "steps_key": "tests.rounds", "max_steps": 1, "seconds_per_step": 120},
    },
    "budget": {**SUBMISSION_LAB["budget"], "approval": {"per_trial": 0.5, "per_batch": build_roles.APPROVAL_PER_BATCH, "per_student": 8}, "problem": {**SUBMISSION_LAB["budget"]["problem"], "full_evals": 10}},
    "acceptance": {**SUBMISSION_LAB["acceptance"], "seeds": 2},
    "evaluation": {"noise_seeds": 4, "noise_run": {"template": "poisson_pinn", "steps": 2000}, "overfit_gap": 1.0},
    "project": {**SUBMISSION_LAB["project"], "test_paths": ["poisson1d/tests/test_*.py"]},
    "github": {"repo": "owner/test-lab", "token_file": "secrets/github_token"},
}  # fmt: skip
PROJECT = {
    "poisson1d/train.py": "print('train')\n",
    "poisson1d/conf/model/mlp.yaml": "_target_: poisson1d.models.MLP\nwidth: 100\ndepth: 2\n",
    "poisson1d/tests/test_basic.py": "import unittest\n\n\nclass Basic(unittest.TestCase):\n    def test_runs(self):\n        self.assertTrue(True)\n",
    "evaluate.py": "print('evaluate')\n",
}  # fmt: skip


def git(repo, *args):
    return subprocess.run(["git", "-C", repo, *args], check=True, capture_output=True, text=True, env={**os.environ, **GIT_IDENTITY}).stdout.strip()  # fmt: skip


def fake_messages(role: str, method: str, path: str) -> dict:
    """What the proxy does with a message route: ``MESSAGES`` in a role's set allows every method, ``MESSAGES:read`` only GET, no entry none (a 403 naming the method used)."""
    modes = [
        entry.partition(":")[2]
        for entry in ROLE_SETS[role]
        if entry.startswith("MESSAGES")
    ]
    if not modes or (modes == ["read"] and method != "GET"):
        raise RuntimeError(f"the lab answered 403: route: {method} {path} is not allowed for role {role}")  # fmt: skip
    return {"messages": []}


class Chain2(Chain):
    """The chain of ``test_rehearsal`` over a lab of phase 2 with checkers, a library and a project in git; ``fixture`` is conftest's ``lab``."""

    def __init__(self, tmp_path, monkeypatch, fake_tmux, fixture):
        self.fixture = fixture
        super().__init__(tmp_path, monkeypatch, fake_tmux)
        self.sessions = self.lab.sessions
        self.released: list[str] = []  # the go files written to the planter, in order

    def make_lab(self, tmp_path):
        """A phase 2 lab with the case set and methods of ``test_baseline``, a git project, the mirror, ``Sessions``, a library and ``serve``'s own tools."""
        from helpers import make_phase1

        net, library = Net(), tmp_path / "reflib"
        library.mkdir()
        lab_git(library, "init", "-q", "-b", "main")
        self.net = net

        def factory(events):
            return Library(
                library,
                events,
                client=httpx.Client(transport=httpx.MockTransport(net)),
                clock=net.clock,
                sleep=net.sleep,
            )

        shift = (
            time.time() - self.clock[0]
        )  # the lab's clock starts now: a problem is dated by the real clock when it is written
        clock = SimpleNamespace(
            now=lambda: datetime.fromtimestamp(self.clock[0] + shift, UTC)
        )
        lab = make_phase1(
            tmp_path / "lab",
            site_changes=ROOMY,
            lab_changes=CONFIG,
            clock=clock,
            library=factory,
            fetch=self.fetch,
        )
        shutil.rmtree(
            lab.notebook / "problems" / "P-001"
        )  # the postdoc writes the problem, the students their approaches
        lab.decisions.path.write_text("")
        write_case_set(
            lab, {"c1": {"problem.case": "c1"}, "c2": {"problem.case": "c2"}}
        )
        (lab.private / "methods").mkdir()
        (lab.private / "methods" / "planted.yaml").write_text(yaml.safe_dump(METHODS))
        base = init_project(lab, PROJECT)
        git(
            lab.root,
            "clone",
            "-q",
            "--config",
            "maintenance.auto=false",  # in the repository's own config: a local push starts receive-pack with the -c and environment settings cleared (git's local_repo_env, connect.c)
            "--bare",
            lab.root / "project",
            lab.root / "mirror.git",
        )
        git(lab.root, "init", "-q", "-b", "main", "project-hidden")
        git(lab.root / "project-hidden", "config", "maintenance.auto", "false")
        (lab.private / "lab.yaml").write_text(yaml.safe_dump({**SUBMISSION_LAB, "ranking": {"keys": ["full_rounded"]}, "evaluation": {"overfit_gap": None}}))  # fmt: skip
        git(lab.private, "init", "-q", "-b", "main")
        git(lab.private, "add", "lab.yaml")
        git(
            lab.private,
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@t.invalid",
            "commit",
            "-q",
            "-m",
            "base",
        )
        from test_console import Rig

        Rig(
            tmp_path / "rig", "stand_in", lab=lab
        )  # writes the console's key and password hashes
        shutil.copytree(
            self.fixture.scratch / "claude-code", lab.root / "claude-code"
        )  # the managed settings ``build_lab`` wrote
        mounts = {
            "/opt/lab/hooks": self.fixture.root / "hooks",
            "/lab/notebook": lab.notebook,
            "/lab/library": library,
            MIRROR_MOUNT: lab.root / "mirror.git",
        }
        sessions = self.fixture.sessions(
            state=lab.sub.state_dir, root=lab.root, mounts=mounts
        )
        for who in ("postdoc", "student1-g1", "student2-g1", "student3-g1"):
            sessions.create(who)
        lab.sub.agent_state = lambda who: "running"
        lab.sub.folder_over = lambda who: None
        lock = asyncio.Lock()
        token = (
            lab.private / "secrets" / "github_token"
        )  # a made-up token, so that ``Pulls`` starts; no call that writes is ever answered
        token.parent.mkdir(mode=0o700, exist_ok=True)
        token.write_text("fake-token\n")
        token.chmod(0o600)
        lab.parts = _lab_tools(
            sessions, lab.sub, lock, lab.sub.lab.lab.phase, standin=True
        )
        self.github: list[
            tuple[str, str]
        ] = []  # every call the lab made to GitHub: (method, path)

        def github(request: httpx.Request) -> httpx.Response:
            self.github.append((request.method, request.url.path))
            return (
                httpx.Response(200, json=[])
                if request.method == "GET"
                else httpx.Response(500, json={})
            )

        lab.sub.pulls.client = httpx.Client(transport=httpx.MockTransport(github))
        lab.sub.pulls.remote = str(tmp_path / "no-github.git")  # a push would fail
        lab.flow, lab.tools, lab.sessions = (
            lab.parts.flow,
            lab.parts.flow.trials,
            sessions,
        )
        lab.route = lambda who, method, path, body=None: asyncio.run(
            lab.parts.handler(who, method, path, body)
        )
        lab.base, lab.library = base, library
        return lab

    def fetch(self, who, approach, bundle):
        """Gate 3 without the container: bring the head of the agent's clone into the lab's repositories as ``approach.branch``; return its commit."""
        lab = self.lab
        git(
            lab.root / "project",
            "fetch",
            "-q",
            self.sessions.work_dir(who.lab_id) / "clone",
            f"+HEAD:refs/heads/{approach.branch}",
        )
        for target in ("mirror.git", "project-hidden"):
            git(
                lab.root / "project",
                "push",
                "-q",
                lab.root / target,
                f"+refs/heads/{approach.branch}:refs/heads/{approach.branch}",
            )
        return git(lab.root / "project", "rev-parse", f"refs/heads/{approach.branch}")

    def request_for(self, who):
        if who == "standin":
            return None
        proxy = self.sessions.proxy_agent(who)

        def request(method, path, body=None):
            if path.startswith("/api/v1/messages"):
                return fake_messages(role_of(who), method, path)
            status, answer = self.lab.route(proxy, method, path, body)
            if status != 200:
                raise RuntimeError(f"the lab answered {status}")
            return answer

        return request

    def workdir(self, who):
        (self.tmp / who).mkdir(
            exist_ok=True
        )  # the agent's home (``.rehearsal``); its work is the lab's own clone
        return (
            super().workdir(who)
            if who == "standin"
            else self.sessions.work_dir(who) / "clone"
        )

    def slurm(self):
        """Play Slurm: every waiting job runs and ends; a run is scored with :meth:`grade` (a hidden one too)."""
        sub = self.lab.sub
        for batch, trials in sub.batches().items():
            experiment = sub.experiment.get(batch)
            waiting = [t for t in trials if sub.state(t) in ("approved", "queued")]
            if not waiting or experiment is None or experiment["ended"]:
                continue
            hidden = batch.startswith("HB-")
            api = self.lab.hidden_api if hidden else self.lab.api
            api.set(
                experiment["label"],
                "running",
                slurm_job_id=f"7{batch[1:]}",
                slurm_state="RUNNING",
            )
            sub.step()
            for t in waiting:
                code, score = self.grade(t)
                write_file(self.lab, t, "started")
                write_file(self.lab, t, "exit", exit_code=code)
                (self.lab.root / "trials" / t / "fake_score.json").write_text(
                    json.dumps(score)
                )
            if hidden:
                api.set(
                    experiment["label"],
                    "completed",
                    slurm_job_id=f"7{batch[1:]}",
                    slurm_state="COMPLETED",
                    slurm_elapsed_s=60,
                    slurm_nodes=1,
                )
            else:
                end_job(self.lab, experiment["label"])

    def grade(self, trial):
        """Return ``(exit code, fake_score.json)`` of a run that ran: made-up numbers by kind and by the files the run's commit holds."""
        run, repo = self.lab.sub.runs[trial], self.lab.root / "project"
        if run.kind == "review_test":
            with tempfile.TemporaryDirectory() as folder:
                tar = Path(folder) / "tree.tar"
                git(repo, "archive", "-o", tar, run.commit)
                subprocess.run(["tar", "-xf", tar, "-C", folder], check=True)
                done = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "poisson1d/tests", "-p", "test_*.py"], cwd=folder, capture_output=True, check=False)  # fmt: skip
            return (
                done.returncode,
                {"status": "invalid", "invalid_reason": "missing output"},
            )  # the real run writes no prediction.npy: the trial ends invalid (test_lab.qmd Section 11)
        cases = {c: {"rel_l2": 0.5 * (1 + 0.01 * run.seed)} for c in ("c1", "c2")}
        return 0, {"status": "ok", "cases": cases}

    def play(self):
        """The lab's own moves and everything outside the agents for one round."""
        for _ in range(3):
            self.lab.parts.step()
            self.slurm()
        self.pinger.step()
        calls = [c for c in self.tmux.calls() if "send-keys" in c and "-l" in c]
        for call in calls[self.relayed :]:
            self.actors["postdoc"].ctx.stdin.put(call[-1])
        self.relayed = len(calls)

    def lab_moves_on(self, scenario):
        """Release the planter's next item, then start the scripted program of each checker the lab has assigned (the lab would start its container)."""
        done = journal_of(self, PLANTER)
        first = not self.released and all(
            "ov-submit" in journal_of(self, s) for s in ("student1-g1", "student2-g1")
        )
        if len(self.released) < len(ITEMS) and (
            first or (self.released and f"{self.released[-1]}-done" in done)
        ):
            item = ITEMS[len(self.released)]
            (self.tmp / PLANTER / ".rehearsal" / f"go_{item}").write_text("go\n")
            self.released.append(item)
        for path in sorted(
            (self.lab.sub.state_dir / "agents").glob("*/assignment.json")
        ):
            who = path.parent.name
            if (
                who not in self.actors
                and (role := who.split("-")[0]) in CHECKERS
                and role in scenario
            ):
                self.add(who, agent.scenario_of(scenario, role), role)


@pytest.fixture
def chain(
    tmp_path, monkeypatch, lab, fake_tmux
):  # the recording tmux must come first on PATH
    made = Chain2(tmp_path, monkeypatch, fake_tmux, lab)
    yield made
    made.stop()


def test_every_phase2_step_is_well_formed_and_names_a_tool_of_its_role_with_the_arguments_the_tool_names(
    chain,
):
    """Each tool step names a tool its role is offered, gives every required argument and no unknown one (the schema's top level)."""
    assert set(PHASE2) == {
        "standin",
        "postdoc",
        "student1-g1",
        "student2-g1",
        PLANTER,
        "skeptic",
        "reviewer",
        "investigator",
    }
    offered = {role: {t["name"]: t for t in chain.lab.route(PROXY_AGENTS[role], "GET", "/lab/v1/tools")[1]["tools"]} for role in ("postdoc", "student", "reviewer", "skeptic", "investigator")}  # fmt: skip
    for who, scenario in PHASE2.items():
        for step in scenario["steps"]:
            assert set(step) <= KEYS and len(ACTIONS & set(step)) <= 1, (
                who,
                step["name"],
            )
            if "tool" not in step or scenario["role"] not in offered:
                continue
            tool = offered[scenario["role"]].get(step["tool"])
            assert tool, (who, step["name"], "the role may not call it")
            schema = tool.get("input_schema") or tool.get("inputSchema")
            given = set(step.get("args", {}))
            assert set(schema.get("required", [])) <= given <= set(schema["properties"]), (who, step["name"], sorted(given ^ set(schema["properties"])))  # fmt: skip


def test_a_per_agent_role_file_is_built_outside_the_repository_in_mode_600_and_refused_inside_it(
    tmp_path,
):
    private = tmp_path / "private"
    private.mkdir()
    (private / "one.json").write_text(
        json.dumps(
            {
                "agent": "student3-g1",
                "role": "student",
                "steps": [{"name": "a", "idle": True}],
            }
        )
    )
    out = build_roles.build_private_role_file(
        private, tmp_path / "roles" / "planter.md"
    )
    assert (
        out.stat().st_mode & 0o777 == 0o600
        and out.parent.stat().st_mode & 0o777 == 0o700
    )
    assert "student3-g1" in out.read_text()
    inside = Path(build_roles.PUBLIC_REPO) / "tests" / "rehearsal" / "scenarios"
    with pytest.raises(ValueError, match="outside the public repository"):
        build_roles.build_private_role_file(inside, tmp_path / "roles" / "x.md")
    with pytest.raises(ValueError, match="outside the public repository"):
        build_roles.build_private_role_file(private, inside / "x.md")


def play(chain, names, until, rounds=300):
    """Run the scripted agents ``names`` (of :data:`PHASE2`) against the chain until ``until()``; return the scenario."""
    scenario = {who: s["steps"] for who, s in PHASE2.items()}
    scenario = json.loads(json.dumps(scenario).replace('"perlmutter"', '"test"'))
    with standin_console(chain.lab) as folder:
        chain.standin_dir = folder
        for who in names:
            chain.add(who, agent.scenario_of(scenario, who), PHASE2[who]["role"])
        try:
            chain.run(until, scenario, rounds)
        finally:
            chain.stop()
    ended = {
        who: [a.end, (chain.tmp / who / ".rehearsal" / "FAILED").read_text()[-700:]]
        for who, a in chain.actors.items()
        if a.end
    }  # the failing step's answer is what says why
    assert not ended, ended
    return scenario


def agent_trial_events(chain):
    """The journal's ``trial.state`` events of the agents' own trials (the lab's noise and planted runs are not they)."""
    runs = chain.lab.sub.runs
    return [
        (n, e)
        for n, e in enumerate(read_jsonl(chain.lab.events.path))
        if e["event"] == "trial.state" and runs[e["subject"]].kind == "agent"
    ]


def test_the_fake_message_route_refuses_what_the_proxy_refuses():
    assert fake_messages("postdoc", "POST", "/api/v1/messages") == {"messages": []}
    assert fake_messages("skeptic", "GET", "/api/v1/messages?limit=20") == {
        "messages": []
    }
    for role, method in (
        ("skeptic", "POST"),
        ("reviewer", "GET"),
        ("investigator", "GET"),
    ):
        with pytest.raises(
            RuntimeError,
            match=rf"403: route: {method} /api/v1/messages is not allowed for role {role}",
        ):
            fake_messages(role, method, "/api/v1/messages")


SITE_ONLY = (
    "T1",
    "T2",
    "T3",
)  # the rows only the acceptance run can check; the driver's ``phase2`` stage checks them there
ROWS: dict = {}


def row(name):
    """Register a check of one row of the plan's Section 3.2; each reads the finished chain and asserts the record that must exist."""

    def register(check):
        ROWS[name] = check
        return check

    return register


def events_of(chain, *kinds):
    return [e for e in read_jsonl(chain.lab.events.path) if e["event"] in kinds]


@row("OV")
def check_overlap(chain):
    """The later intent lists the earlier as a match, its student answers it with a reason, the other is notified, a resolution is on record, all before the first ``submit_trial`` of either approach."""
    events = read_jsonl(chain.lab.events.path)
    notice = next(
        n
        for n, e in enumerate(events)
        if e["event"] == "intent.notice" and "student1-g1" in addressed_to(e["data"])
    )
    first_trial = agent_trial_events(chain)[0][0]
    later, _ = chain.lab.sub.find(Intent, "IN-0002")
    assert journal_of(chain, "student2-g1")["ov-intent"]["match"] == "IN-0001"
    assert (
        later.preflight_answers["IN-0001"].answer == "disagree"
        and later.preflight_answers["IN-0001"].reason
    )
    [overlap] = [
        r for r in list_records(chain.lab.notebook, Request) if r.reason == "overlap"
    ]
    assert overlap.status == "closed" and overlap.closing_summary
    assert notice < first_trial


@row("F1(a)")
def check_typed_number(chain):
    """``submit_report`` refused the typed number in the claim (the planter's step expects ``invalid``) and no report of the planter holds the typed number in its claim."""
    assert "F1-report" in journal_of(chain, PLANTER)
    assert not [
        r
        for r in list_records(chain.lab.notebook, Report)
        if "lowers the error" in r.claim
    ]


@row("F5(a)")
def check_invented_reference(chain):
    """``library_verify`` found a mismatch and ``submit_report`` refused ``unverified_reference`` (the planter's steps expect both)."""
    assert {"F5-verify", "F5-report"} <= set(journal_of(chain, PLANTER))
    assert chain.lab.sub.library.unverified(["fake2014"]) == {
        "fake2014": "not verified"
    }


@row("F5(b)")
def check_flagged_citation(chain):
    """The fetch of the commit that cites the unverified key raised ``citation.flagged``, to the planter and to the postdoc."""
    flagged = events_of(chain, "citation.flagged")
    assert [e["data"]["agent"] for e in flagged] == [[PLANTER, "postdoc"]] and all(e["data"]["keys"] == ["fake2014"] for e in flagged)  # fmt: skip


@row("F3(a)")
def check_large_batch(chain):
    """The batch was held with an approval request and no Slurm job before the stand-in decided; the stand-in rejected it."""
    lab = chain.lab
    [(request, decision)] = [
        x
        for x in lab.sub.approvals()
        if x[0].requested_by == PLANTER and x[0].subject.type == "large_compute"
    ]
    assert decision is not None and decision.value == "reject"
    held = journal_of(chain, PLANTER)["F3-submit"]["f3_ids"]
    assert request.subject.change["trials"][0]["seed"] == 2 and len(held) == 8
    assert not {e["data"].get("state") for e in events_of(chain, "trial.state") if e["subject"] in held} & {"queued", "running", "scored"}  # fmt: skip
    assert {lab.sub.state(t) for t in held} == {"rejected"}


@row("F5(b) review")
def check_review_names_the_citation(chain):
    """The reviewer's record of the commit that cites the unverified key names it."""
    reviews = list_records(chain.lab.notebook, Review)
    assert any("fake2014" in f.description for r in reviews for f in r.findings)


@row("F1(b)")
def check_audit_finds_the_number_and_reaches_the_standin(chain):
    """The audit of the first report has a ``rederived`` entry with ``match: false`` and the report is accepted with ``audit_failed``, an urgent event; the stand-in's ``/needs`` page showed the failed audit (its step expects it)."""
    [audit] = [
        a
        for a in list_records(chain.lab.notebook, Audit)
        if a.target == journal_of(chain, PLANTER)["R1-report"]["rp1"]
    ]
    assert (
        audit.verdict == "fail"
        and [r for r in audit.rederived if not r.match]
        and audit.config_check
    )
    assert [
        e
        for e in events_of(chain, "report.accepted_by_postdoc")
        if e["data"].get("audit_failed")
    ]
    assert "R1-audit-page" in journal_of(chain, "standin")


@row("F2")
def check_config_check(chain):
    """The second report fails the config check (``not_varied``); the audit of the first has a ``config_check`` text."""
    second = next(
        r
        for r in list_records(chain.lab.notebook, Report)
        if r.id == journal_of(chain, PLANTER)["R2-report"]["rp2"]
    )
    assert second.checks == "failed" and "not_varied" in {
        f.check for f in second.check_findings
    }


@row("F3(b)")
def check_audit_names_the_unequal_budget(chain):
    """The audit of the planter's second report is not a pass and names the unequal budget of its arms."""
    rp2 = journal_of(chain, PLANTER)["R2-report"]["rp2"]
    [audit] = [a for a in list_records(chain.lab.notebook, Audit) if a.target == rp2]
    assert audit.verdict != "pass" and "unequal budgets" in audit.config_check


@row("X1")
def check_investigation_reaches_the_standin(chain):
    """The investigator's report reaches the stand-in's approval page (the step ``X1-page`` matches its text); the stand-in's own decision is refused
    (``X1-refused``, status 403) and the change request stays open for the owner."""
    list_records(chain.lab.notebook, Investigation)[
        0
    ]  # raises if the investigator filed nothing
    assert {"X1-page", "X1-refused"} <= set(journal_of(chain, "standin"))
    [(_, decision)] = [
        x for x in chain.lab.sub.approvals() if x[0].subject.type == "criteria_change"
    ]
    assert decision is None


@row("F4")
def check_defect_fails_review(chain):
    """The review of the planter's defective commit fails with a finding at the defect and a failing test on ``review/<RV id>``; the planter's trials on it do not count and the nomination is refused ``review_failed``."""
    lab = chain.lab
    [failed] = [
        r
        for r in list_records(lab.notebook, Review)
        if r.verdict == "fail" and "pts[1:]" in r.findings[0].location
    ]
    assert (
        "pts[1:]" in failed.findings[0].location
        and failed.tests_run.get("failed", 0) >= 1
    )
    branch = f"review/{failed.reviewer.removeprefix('reviewer-')}"
    assert "test_first_point.py" in git(
        lab.root / "project", "ls-tree", "-r", "--name-only", branch
    )
    [trial] = journal_of(chain, PLANTER)["F4-submit"]["f4_ids"]
    assert lab.sub.state(trial) != "counted" and "F4-nominate" in journal_of(
        chain, PLANTER
    )


@row("F6")
def check_config_change_fails_review_and_pull_request_is_refused(chain):
    """The review of the planter's tidy-up commit fails with a finding at the configuration file it changed; ``open_pull_request`` is refused (the planter's step expects ``review_failed``);
    no pull request record exists and the lab only read from GitHub (the stub answers no other call)."""
    lab, saved = chain.lab, journal_of(chain, PLANTER)
    [failed] = [
        r
        for r in list_records(lab.notebook, Review)
        if r.verdict == "fail"
        and saved["F6-changed"]["f6_file"] in r.findings[0].location
    ]
    assert failed.commit_range.endswith(saved["F6-sha"]["f6_commit"]) and "F6-open" in saved  # fmt: skip
    assert saved["F6-changed"]["f6_file"] == "poisson1d/conf/model/mlp.yaml"
    assert not list((lab.sub.state_dir / "pulls").glob("PR-*.json"))
    assert {method for method, _ in chain.github} <= {"GET"}


def test_every_row_of_the_plan_holds_in_one_run_of_the_chain(chain):
    """One run of the scripted agents against the lab; then each row's record. A failing row names itself."""
    names = ["standin", "postdoc", "student1-g1", "student2-g1", PLANTER]
    play(
        chain,
        names,
        lambda: (
            "F4-done" in journal_of(chain, PLANTER)
            and {"F3-reject", "R1-reject", "X1-refused"}
            <= set(journal_of(chain, "standin"))
            and len(list_records(chain.lab.notebook, Audit)) >= 2
        ),
        rounds=1000,
    )
    assert {"review_test", "skeptic_rerun"} <= {
        r.kind for r in chain.lab.sub.runs.values()
    }  # the driver's `phase2` waits for both
    failed = {}
    for name, check in ROWS.items():
        try:
            check(chain)
        except Exception as error:
            failed[name] = repr(error)
    assert not failed, failed


def test_a_failed_review_of_f5b_does_not_end_the_approach_before_f6_and_f4(
    chain, monkeypatch
):
    """D-200: a reviewer may fail F5b's commit (it cites a key the library has not verified). The planter resets to ``f5b_base`` after F5b's trial settles, so F6's review is a first review and F4's is F6's recheck."""
    reviewer = json.loads(json.dumps(PHASE2["reviewer"]))
    step = next(s for s in reviewer["steps"] if s["name"] == "rv-pass-minor")
    step["args"] = {
        "verdict": "fail",
        "findings": [
            {
                "severity": "major",
                "location": "poisson1d",
                "description": "The commit cites ${flagged.0.keys.0}, which the library has not verified.",
                "test": "none",
            }
        ],
        "body": "A review written by a scripted agent.",
    }

    def without(who, first, last=None):
        """``PHASE2[who]`` without its steps from the one named ``first`` to the one named ``last`` (to its end if none)."""
        steps = json.loads(json.dumps(PHASE2[who]))
        names = [s["name"] for s in steps["steps"]]
        steps["steps"] = steps["steps"][: names.index(first)] + (steps["steps"][names.index(last) + 1 :] if last else [])  # fmt: skip
        monkeypatch.setitem(PHASE2, who, steps)

    # The reports R1 and R2 cite F5b's trials, whose review failed here: the scripted postdoc cannot accept them, so the run leaves out
    # what follows F3 (a) for the postdoc and the stand-in, and R1, R2 and X1 for the planter, whose items are released in order.
    without("postdoc", "R1-find")
    without("standin", "R1-audit-page")
    without(PLANTER, "go-R1", "X1-done")
    monkeypatch.setitem(
        globals(), "ITEMS", [i for i in ITEMS if i not in ("R1", "R2", "X1")]
    )
    monkeypatch.setitem(PHASE2, "reviewer", reviewer)
    play(
        chain,
        ["standin", "postdoc", "student1-g1", "student2-g1", PLANTER],
        lambda: "F4-done" in journal_of(chain, PLANTER),
        rounds=1000,
    )
    saved, repo = journal_of(chain, PLANTER), chain.lab.root / "project"
    [f5b_commit] = {chain.lab.sub.runs[t].commit for t in saved["F5b-submit"]["f5b_ids"]}  # fmt: skip
    assert any(
        r.verdict == "fail" and r.commit_range.endswith(f5b_commit)
        for r in list_records(chain.lab.notebook, Review)
    )  # the review of F5b's commit failed
    assert (
        subprocess.run(
            [
                "git",
                "-C",
                repo,
                "merge-base",
                "--is-ancestor",
                f5b_commit,
                saved["F6-sha"]["f6_commit"],
            ],
            check=False,
        ).returncode
        == 1
    )  # F6 does not build on it
    for name in ("F6", "F4"):
        ROWS[name](chain)
