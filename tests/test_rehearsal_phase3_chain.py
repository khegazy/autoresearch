# ruff: noqa: F811  (the fixtures are imported from other test files and named as arguments)
"""The Phase 3 dress rehearsal in process (package Z3b; ``docs/notes/plans/phase3.md`` Secs. 4.2 and 6): every row of ``phase3_rows`` that needs only the lab's records.

One lab at ``lab.phase: 3`` is run by the scripted agents of ``tests/rehearsal/scenarios/phase3_*.json``: the postdoc, two students, the planter (a third student), the stand-in and the
skeptic that the lab starts for the planning meeting. The lab is the one ``serve`` builds, over the real ``Sessions`` with the fake tmux, podman and the_lab.api of ``conftest``, as in
``test_rehearsal_phase2``; the fake Slurm plays every job. What the driver does in the real rehearsal is done here by the driver's own functions, over a ``Ctx`` that points at this lab's
folders: the release of the planter's items (``go_ready``) and the lead's part of AL (``land_on_main``, whose restart of ``serve`` is the lab's
``follow_main`` here). The rows are the driver's own (``phase3_rows``), so the real rehearsal and this test read the lab the same way.

Not here: P3-AW (the stand-in's away steps need the real ``Control``; ``test_away`` and the row's own test cover them), P4-PG and P4-PI (they need the console and the pinger as served), and
the real Slurm, the containers and ``serve``'s restart, which only the site run has.
"""

from __future__ import annotations

import json
import subprocess
import types
from pathlib import Path

import pytest
import yaml
from autoresearch.lab_manager import follow_main
from autoresearch.records import Alert, Meeting, Memo, Problem, list_records

import agent
from test_console import fake_tmux  # noqa: F401
from test_rehearsal import journal_of, standin_console
from test_rehearsal_driver import rr
from test_rehearsal_phase2 import CONFIG, PLANTER, Chain2, git

PHASE3 = rr.load_scenarios(3)
CHECKERS = ("skeptic",)
AWAY = ("away-on", "away-hold", "away-off")
APPROVAL_PER_BATCH = rr.APPROVAL_PER_BATCH


class ChainCtx(rr.Ctx):
    """The driver's ``Ctx`` over the chain's own folders: its state, notebook, agents' homes and the stand-in's inbox. ``lab.yaml`` is the effective settings of the chain's lab."""

    chain: object = None

    @property
    def private(self) -> Path:
        return self.source

    @property
    def state(self) -> Path:
        return self.chain.lab.sub.state_dir

    @property
    def notebook(self) -> Path:
        return self.chain.lab.notebook

    @property
    def lab(self) -> Path:
        return self.root / "scratch"


class Chain3(Chain2):
    """The chain of ``test_rehearsal_phase2`` over a lab of phase 3, with the driver's ``Ctx`` and the lead's part of AL."""

    def __init__(self, tmp_path, monkeypatch, fake_tmux, fixture):
        super().__init__(tmp_path, monkeypatch, fake_tmux, fixture)
        lab = self.lab
        root, scratch = tmp_path / "driver", tmp_path / "driver" / "scratch"
        for who in (*PHASE3_WHO, "standin"):
            (scratch / ("standin" if who == "standin" else f"agents/{who}")).mkdir(
                parents=True
            )
            (
                scratch / ("standin" if who == "standin" else f"agents/{who}") / "home"
            ).symlink_to(self.tmp / who)
        (scratch / "standin" / "inbox").symlink_to(self.inbox)
        (tmp_path / "settings").mkdir()
        (tmp_path / "settings" / "site.yaml").write_text(
            yaml.safe_dump(lab.sub.site.model_dump(mode="json"))
        )
        (tmp_path / "settings" / "lab.yaml").write_text(
            yaml.safe_dump(
                (
                    lambda raw: {
                        **raw,
                        "digest": {**raw["digest"], "time": raw["digest"]["time"][:5]},
                        "paths": {
                            "site_file": str(tmp_path / "settings" / "site.yaml")
                        },
                    }
                )(
                    lab.sub.lab.model_dump(mode="json")
                )  # the settings file holds "07:00", the dump "07:00:00"; the dump has no paths
            )
        )
        self.ctx = ChainCtx(
            root, tmp_path / "settings", phase=3, problems=rr.REHEARSAL_PROBLEMS
        )
        self.ctx.chain = self
        self.ctx.baseline = None
        subprocess.run(
            [
                "git",
                "clone",
                "-q",
                "--no-hardlinks",
                "--",
                lab.root / "project",
                root / rr.ORIGIN,
            ],
            check=True,
        )  # the rehearsal's own origin (prepare)
        git(lab.root / "project", "remote", "add", "origin", root / rr.ORIGIN)
        self.items = rr.scenario_items(PHASE3[PLANTER])
        self.landed = 0

    def lab_moves_on(self, scenario):
        """The driver's stage: release the next item (``go_ready``), the lead's bug and fix; then start the skeptic the lab has assigned."""
        ctx, done = self.ctx, set(journal_of(self, PLANTER))
        n = len(self.released)
        if n < len(self.items) and rr.go_ready(ctx, self.items, n):
            (self.tmp / PLANTER / ".rehearsal" / f"go_{self.items[n]}").write_text(
                rr.go_text(ctx, self.items[n])
            )
            self.released.append(self.items[n])
        alert = any(
            e["event"] == "alert.raised" for e in rr.read_jsonl(self.lab.events.path)
        )
        for fix, ready in (
            (False, "AL-agreed" in done),
            (True, alert and "AL-held" in done),
        ):
            if ready and self.landed == fix:
                rr.land_on_main(ctx, fix)
                self.landed += 1
        for path in sorted(
            (self.lab.sub.state_dir / "agents").glob("*/assignment.json")
        ):
            if (who := path.parent.name) not in self.actors and (
                role := who.split("-")[0]
            ) in CHECKERS:
                self.add(who, agent.scenario_of(scenario, role), role)


PHASE3_WHO = ("postdoc", "student1-g1", "student2-g1", PLANTER)


@pytest.fixture
def chain3(
    tmp_path, monkeypatch, lab, fake_tmux
):  # the recording tmux must come first on PATH
    monkeypatch.setitem(CONFIG, "lab", {**CONFIG["lab"], "phase": 3})
    monkeypatch.setitem(CONFIG, "communication", {"position_deadline_hours": 1})
    monkeypatch.setitem(
        CONFIG["templates"],
        "poisson_pinn",
        {**CONFIG["templates"]["poisson_pinn"], "seconds_per_step": 0.04},
    )  # a batch of two, one trial and the refiner's comparison stay under per_batch (a batch of 16 does not)
    monkeypatch.setitem(
        CONFIG,
        "budget",
        {
            **CONFIG["budget"],
            "approval": {
                **CONFIG["budget"]["approval"],
                "per_batch": rr.AP_PER_BATCH,
            },
        },
    )  # the window of AP for the whole run: the stage's lowering and restoring of per_batch (``set_per_batch``) are restarts of ``serve``, which only the site run has
    monkeypatch.setitem(
        CONFIG, "refinement", {"budget_share": 0.1}
    )  # the fake Slurm charges 60 s a job, 0.017 node-hours: the planter's ten variants reach this share of the pool of one node-hour, not the site's 0.2
    made = Chain3(tmp_path, monkeypatch, fake_tmux, lab)
    # ``restart_serve`` stops and starts the real ``serve``; here its start is the lab's own ``follow_main``, which adopts the origin's newer ``main`` (a lab with no github settings).
    monkeypatch.setattr(
        rr,
        "restart_serve",
        lambda ctx, name: follow_main(
            made.lab.root,
            types.SimpleNamespace(github=None, project=made.lab.sub.lab.project),
            made.lab.events,
        ),
    )
    yield made
    made.stop()


def test_every_phase3_scenario_step_is_well_formed_and_names_a_tool_of_its_role_with_the_arguments_the_tool_names(
    chain3,
):
    """Each tool step names a tool its role is offered at phase 3, gives every required argument and no unknown one (the schema's top level); ``prepare`` has the roles it needs."""
    assert set(PHASE3) == {
        "standin",
        "postdoc",
        "student1-g1",
        "student2-g1",
        PLANTER,
        "skeptic",
    }
    from helpers import PROXY_AGENTS
    from test_rehearsal import ACTIONS, KEYS

    offered = {role: {t["name"]: t for t in chain3.lab.route(PROXY_AGENTS[role], "GET", "/lab/v1/tools")[1]["tools"]} for role in ("postdoc", "student", "skeptic")}  # fmt: skip
    for who, scenario in PHASE3.items():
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


def test_every_row_of_phase_3_that_needs_only_the_records_holds_in_one_run_of_the_chain(
    chain3, monkeypatch
):
    """One run of the scripted agents against the lab, with the driver's own release of the items; then each row of ``phase3_rows``. A failing row names itself."""
    lab, ctx = chain3.lab, chain3.ctx
    scenario = {who: s["steps"] for who, s in PHASE3.items()}
    scenario["standin"] = [s for s in scenario["standin"] if s["name"] not in AWAY]
    text = (
        json.dumps(scenario)
        .replace('"perlmutter"', '"test"')
        .replace(
            f'"node_hours_milli": {round(rr.CAP_POOL * 1000)}',
            '"node_hours_milli": 1000',
        )  # P-cap: the test site's prices are not the site's
        .replace(f'"node_hours": {rr.CAP_POOL:g}', '"node_hours": 1')
        .replace("/lab/mirror.git", str(lab.root / "mirror.git"))
    )
    scenario = json.loads(text)
    monkeypatch.setattr(
        rr, "raw", lambda private: yaml.safe_load((private / "lab.yaml").read_text())
    )
    monkeypatch.setattr(
        rr, "undelivered", lambda ctx: []
    )  # the pinger's own check has its tests; the inbox is read here
    with standin_console(lab) as folder:
        chain3.standin_dir = folder
        for who in (*PHASE3_WHO, "standin"):
            chain3.add(who, agent.scenario_of(scenario, who), PHASE3[who]["role"])
        try:
            chain3.run(lambda: "AL-done" in journal_of(chain3, PLANTER) and "al-clear" in journal_of(chain3, "postdoc") and "AL-cleared" in journal_of(chain3, "standin"), scenario, 1500)  # fmt: skip
        finally:
            chain3.stop()
    chain3.play()  # the lab's pass after the last decision: it applies the stand-in's approval of the change
    ended = {
        w: [a.end, (chain3.tmp / w / ".rehearsal" / "FAILED").read_text()[:600]]
        for w, a in chain3.actors.items()
        if a.end
    }
    if ended:  # pytest.fail, not assert: an assertion's message is cut short. Where each agent was and what the notebook held (CI only, 27-28 Dec 2026)
        pytest.fail(json.dumps({"ended": ended, "journals": {w: list(journal_of(chain3, w))[-6:] for w in chain3.actors}, "same notebook": ctx.notebook == lab.notebook, "released": chain3.released, "planter": ctx.planter, "go_ready": rr.go_ready(ctx, chain3.items, len(chain3.released)), "cap_problem": rr.scope(ctx, "postdoc").get("cap_problem"), "planter done": sorted(rr.done_steps(ctx, ctx.planter)), "problems": ctx.problems, "items": chain3.items, "listed problems": sorted(p.id for p in rr.list_records(ctx.notebook, rr.Problem)), "problem files": sorted(str(f.relative_to(ctx.notebook)) for f in ctx.notebook.glob("problems/*/problem.md")), "go files": sorted(f.name for f in (chain3.tmp / PLANTER / ".rehearsal").glob("go_*")), "files": sorted(str(f.relative_to(ctx.notebook)) for f in ctx.notebook.rglob("*.md"))[:40]}, indent=1))  # fmt: skip
    assert {m.type for m in list_records(lab.notebook, Meeting)} == {"planning"} and list_records(lab.notebook, Alert) and list_records(lab.notebook, Memo)  # fmt: skip
    failed = {}
    for text, check in rr.phase3_rows(ctx, chain3.items):
        if check and not text.startswith(("P3-AW", "P4-PG", "P4-PI")):
            try:
                if not check():
                    failed[text[:8]] = "false"
            except Exception as error:
                failed[text[:8]] = repr(error)
    assert not failed, failed
    assert {p.id for p in list_records(lab.notebook, Problem)} == {
        "P-001",
        "P-002",
        "P-003",
    }
