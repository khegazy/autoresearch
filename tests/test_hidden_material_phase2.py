"""Hidden material in Phase 2, one sweep over one lab (package Z5; spec Sec. 5.5.9 items 1, 3, 7 and 9, and the test paragraph of Sec. 3.4).

One phase 2 lab holds every new record and flow: noise and planted runs (package L and Z1), two hidden-backed candidates with
distinct per-case and per-seed scores, a review, an audit, an automatic key finding, an intent, a fault request with a dissent, a
study and its change request, a ``reference_change`` and the digest. ``readable`` then gathers everything an agent or the stand-in
can read, and the test searches it for any per-case, per-seed or unrounded hidden value and any ``H-``, ``L-``, ``HB-`` or ``HW-``
id, before and after the release time of the newer candidate's verdict.

What the packages prove one by one is not repeated here: ``what_if``'s ``owner_only`` before, during and after hidden runs, the
``HW-`` hold and the hidden patch request (``tests/test_investigator.py``); a planted run's invisibility in news, state, leaderboard
and digest (``tests/test_baseline.py``); the stand-in's pages with and without hidden runs (``tests/test_console_pages.py``); the
byte-for-byte same views with and without hidden runs (``tests/test_findings.py``). The new thing is the whole at once, and the
control: a value written where an agent reads is found, in every place the sweep looks. The lab includes a pull request (package F,
opened on the fake GitHub of ``tests/test_pulls.py``, with a student's description that names one hidden id of each kind); its title and body
are searched too. The container search from inside a checker is ``tests/site/test_walls_site.py``.

Every name and number is made up; no file of a real lab is read.
"""

from __future__ import annotations

import asyncio
import json
import math
import shutil
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import numpy as np
import pytest
import yaml
from autoresearch import console, pings
from autoresearch.digest import write_digest
from autoresearch.durable import JsonlLog
from autoresearch.lab_tools import Refusal
from autoresearch.pulls import OpenPullRequest, Pulls
from autoresearch.records import Candidate, append_decision, read_decisions
from autoresearch.scoring import VISIBLE_KINDS
from autoresearch.submission import GitHub

from helpers import PROXY_AGENTS, Clock, make_agent, plant_run, write_case_set
from test_baseline import (  # noqa: F401  (crafted_child is autouse there)
    CASES,
    LABELS,
    METHODS,
    RIGHT,
    by_kind,
    crafted_child,
    play,
)
from test_board import SAME
from test_checkers import (  # noqa: F401  (make_rig is a fixture)
    audit_fields,
    cover,
    git,
    make_rig,
    play_review,
)
from test_investigator import build, study, submit_study
from test_pulls import MERGE_TOKEN, SETTINGS, TOKEN, FakeGitHub

STUDENT, PEER, POSTDOC = (
    PROXY_AGENTS["student"],
    make_agent("student2-g1"),
    PROXY_AGENTS["postdoc"],
)
PLANTED_SCORE = {
    "wrong_pde": 0.912345,
    "no_training": 0.823456,
    "leaky": 0.0054321,
}  # inside the bounds of METHODS; distinct strings to search for
BASE = {
    "challenger": 0.3141,
    "best": 0.5172,
}  # the arms of a candidate; each run is these times a distinct factor (four figures that no visible number has)


def distinct(count: list[int]) -> float:
    """Return the next factor 1 + 1.7320508e-4 k, so that every hidden value of the lab is a string no other value contains."""
    count[0] += 1
    return 1 + 1.7320508e-4 * count[0]


def hidden_candidate(
    rig, number: int, rounded: float, evaluated_at: datetime, count: list[int]
) -> tuple[Candidate, dict[str, np.ndarray]]:
    """Write candidate ``C-P-001-<number>`` whose arms are scored ``full_eval`` runs with a distinct value for every case and seed; return it and each arm's scores as an array (cases, seeds).

    The record carries the unrounded values a real one has (``statistic``, ``bound``), so the sweep can look for them.
    ``rounded`` is its released ``rounded_full_score``; its verdict is not released until ``Submission.clock`` passes the release time
    after ``evaluated_at``.
    """
    runs, grids = {}, {}
    for arm, base in BASE.items():
        runs[arm], columns = [], []
        for seed in range(2):
            values = {case: base * distinct(count) for case in CASES}
            run = plant_run(rig.p, "full_eval", seed, state="running", approach="A-001", batch=f"HB-{count[0]:06d}", cases={c: {"rel_l2": v} for c, v in values.items()})  # fmt: skip
            rig.sub.move([run], "finished"), rig.sub.move([run], "scored")
            runs[arm].append(run)
            columns.append(list(values.values()))
        grids[arm] = np.array(columns).T
    record = Candidate(
        id=f"C-P-001-{number:02d}", problem="P-001", number=number, nominated_at=evaluated_at.isoformat().replace("+00:00", "Z"), level=0.05,
        commit=rig.head, approach="A-001", trials=[rig.trial], best_trials=[], review="passed", challenger_runs=runs["challenger"], best_runs=runs["best"],
        verdict="accepted", statistic=-0.41731690 * distinct(count), bound=-0.29615370 * distinct(count), rounded_full_score=rounded,
        evaluated_at=evaluated_at.isoformat().replace("+00:00", "Z"),
    )  # fmt: skip
    path = rig.p.tools.candidate_dir / "P-001" / f"{record.id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(record.model_dump_json())
    return record, grids


def hidden_numbers(candidate: Candidate, grids: dict[str, np.ndarray]) -> list[float]:
    """Return every number about a candidate that no agent may read: what the owner's ``/hidden/<id>`` page shows, and the logs a note could carry.

    For each arm, on the scores of every case and seed and on each run's own score (the mean over its cases, which is what the lab's
    acceptance rule reads): the scores, their logs, the mean and sample standard deviation of the scores, the per-seed mean log scores with
    their mean and sample standard deviation (``Console.hidden``), and the exponential of that mean. Also the difference of the arms' mean
    log scores, and the record's ``statistic`` and ``bound``. The lab's own matcher (``console.shown_forms``) then recognises each in
    every rounding, truncation and percentage form.
    """
    numbers = [candidate.statistic, candidate.bound]
    for grid in grids.values():
        for scores in (grid, grid.mean(axis=0, keepdims=True)):
            logs = np.log(scores)
            per_seed = logs.mean(axis=0)  # one value per seed: the mean over the cases
            numbers += [*scores.ravel(), *logs.ravel(), *per_seed, scores.mean(), scores.std(ddof=1), per_seed.mean(), per_seed.std(ddof=1), math.exp(per_seed.mean())]  # fmt: skip
    mean_logs = [np.log(grid.mean(axis=0)).mean() for grid in grids.values()]
    return [float(x) for x in (*numbers, mean_logs[0] - mean_logs[1])]


def open_pull_request(rig, tmp_path) -> FakeGitHub:
    """Open a pull request of ``A-001`` on a fake GitHub as ``tests/test_pulls.py`` does (its fake, its settings, a bare repository as the remote); return the fake.

    A new commit is refused until a reviewer passes it (the refusal starts the review), then opened. The description is the student's text and holds one
    id of each hidden kind, which the lab must replace; the title and the rest of the body are the lab's.
    """
    secrets = rig.p.private / "secrets"
    secrets.mkdir(mode=0o700, exist_ok=True)
    for name, token in (("github_token", TOKEN), ("github_merge_token", MERGE_TOKEN)):
        (secrets / name).write_text(token + "\n")
        (secrets / name).chmod(0o600)
    bare = tmp_path / "github.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", bare)
    git(
        bare, "config", "maintenance.auto", "false"
    )  # maintenance.auto=false in the repository's own config: a local push starts receive-pack with the -c and environment settings cleared (git's local_repo_env, connect.c)
    git(rig.project, "push", "-q", bare, "main:refs/heads/main")
    git(rig.project, "checkout", "-qb", "work")
    rig.sub.lab = rig.sub.lab.model_copy(update={"github": GitHub(**SETTINGS)})
    fake = FakeGitHub(bare)
    pulls = Pulls(rig.sub, rig.p.tools, standin=True, client=httpx.Client(transport=httpx.MockTransport(fake)), remote=str(bare))  # fmt: skip
    (rig.project / "change.py").write_text("x = 1\n")
    git(rig.project, "add", "-A"), git(rig.project, "commit", "-qm", "change")
    git(rig.project, "push", "-qf", rig.p.root / "mirror.git", f"{git(rig.project, 'rev-parse', 'HEAD')}:refs/heads/idea/1")  # fmt: skip
    description = OpenPullRequest(description="Adds a file. Runs H-000123, L-000456, HB-000009 and HW-000011 look fine.")  # fmt: skip
    with pytest.raises(Refusal, match="review"):
        pulls.open_pull_request(rig.p.agent, description)
    play_review(rig)
    assert pulls.open_pull_request(rig.p.agent, description) == {"pull_request": "PR-7"}
    return fake


@pytest.fixture
def world(make_rig, tmp_path):  # noqa: F811
    """A phase 2 lab in which every Phase 2 record and flow has happened once; its ``secrets`` are every value an agent must never read.

    The second candidate's verdict is evaluated but not released: ``clock`` is half an hour past a release time and the grid is
    hourly, so ``release()`` moves the clock on and the lab steps.
    """
    # The lab's clock starts at a half hour (the release times are on the hour) 6.5 to 7.5 hours ago, so that the release times it reaches are
    # recent: an acceptance entry is dated at one (spec Sec. 3.4), and the digest's period is the wall clock's.
    clock, count = (
        Clock(
            (datetime.now(UTC) - timedelta(hours=7)).replace(
                minute=30, second=0, microsecond=0
            )
        ),
        [0],
    )
    rig = build(make_rig, evaluation={"noise_run": {"template": "poisson", "steps": 100}, "noise_seeds": 4, "verdict_release_minutes": 60, "overfit_gap": 0.01},
                acceptance={"primary_score": {"name": "rel_l2"}, "delta": 0.05, "alpha": 0.05, "seeds": 2})  # fmt: skip
    rig.sub.clock = clock.now
    rig.clock = clock
    rig.sessions.catch_up_events = (
        rig.view.catch_up
    )  # as the lab manager wires it (``lab_manager._lab_tools``)
    for name in (
        "postdoc",
        "student1-g1",
        "student2-g1",
    ):  # the resume records the hooks read
        rig.sessions.create(name)
    # 1. Noise and planted runs, made by the lab at the problem's opening and scored (planted methods: private, made up).
    (rig.p.private / "methods").mkdir()
    (rig.p.private / "methods" / "planted.yaml").write_text(yaml.safe_dump(METHODS))
    (rig.p.private / "methods" / "wrong_pde.py").write_text("SECRET_METHOD = 1\n")
    write_case_set(rig.p, CASES)

    def grade(lab, t):
        run = lab.sub.runs[t]
        method = next(
            (o.split("=")[1] for o in run.overrides if o.startswith("method=")), None
        )
        value = (
            PLANTED_SCORE[method]
            if run.kind == "planted"
            else 0.1 * (1 + 0.05 * run.seed)
        )  # noise runs differ a little by seed
        return {"status": "ok", "cases": {c: {"rel_l2": value} for c in CASES}}

    play(rig.p, grade)
    clock.advance(hours=5)  # past the noise job's walltime: problem.ready
    rig.sub.step()
    # 2. A review (the early review of a commit and its pass) and an audit of the report.
    cover(rig, rig.head)
    skeptic = rig.skeptic()
    rig.sessions.start(skeptic)
    assert rig.call(
        rig.agent(skeptic),
        "write_audit",
        **audit_fields(body="AUDIT-BODY the method matches the code"),
    )["ok"]
    # 3. Two hidden-backed candidates; the first is released at once, the second is held until the next release time.
    first, first_grids = hidden_candidate(
        rig, 1, -1.0, clock.now() - timedelta(hours=3), count
    )
    rig.p.tools.step()
    second, second_grids = hidden_candidate(rig, 2, -2.0, clock.now(), count)
    rig.p.tools.step()
    rig.candidates = [first, second]
    # 4. A key finding of the student, held until its quick check (the postdoc reads its claim with ``read_held_finding``), an intent, a fault request with a dissent, a study with its report and the change request, a reference change.
    assert rig.call(STUDENT, "post_finding", problems=["P-001"], claim="HELD-CLAIM the rule works", category="method_works", key=True, evidence_trial_ids=[rig.trial])["ok"]  # fmt: skip
    assert rig.call(STUDENT, "post_intent", problem="P-001", links=[], **SAME)["ok"]
    _, _, investigator = study(rig)
    rig.call(
        STUDENT,
        "reply_request",
        request="R-0001",
        text="DISSENT-TEXT the rule is fine",
        dissent=True,
    )
    submit_study(rig, investigator)
    rig.call(
        POSTDOC,
        "propose_change",
        study="IV-001",
        type="criteria_change",
        case="CASE-TEXT my own case",
    )
    append_decision(rig.p.decisions, kind="reference_change", by="lab_manager", target="P-001", value={"commit": rig.head, "source": first.id})  # fmt: skip
    # 5. A pull request (package F): the commit is reviewed, then opened on a fake GitHub; the description names every kind of hidden id.
    rig.pull = open_pull_request(rig, tmp_path)
    # What no agent may read: the numbers of every hidden run and candidate, and the planted scores and their logs, matched in every form the lab's own matcher knows;
    # and these words and ids, matched as written.
    rig.numbers = [*hidden_numbers(first, first_grids), *hidden_numbers(second, second_grids), *PLANTED_SCORE.values(), *map(math.log, PLANTED_SCORE.values())]  # fmt: skip
    rig.forms = console.shown_forms(rig.numbers)
    rig.secrets = ["SECRET-REF", "SECRET_METHOD", *LABELS, *by_kind(rig.p, "planted"), *by_kind(rig.p, "full_eval"), *(f"HB-{n:06d}" for n in range(1, count[0] + 1))]  # fmt: skip
    yield rig
    rig.checkers.pool.shutdown(wait=True)


def readable(rig, tmp_path) -> dict[str, str]:
    """Everything an agent or the stand-in can read, as ``{place: text}``, without acknowledging any news.

    The notebook (every file and its whole git history); the messages posted through the_lab.api; the events a stand-in lab's news
    can carry (every journal entry that is not of the hidden class); the stand-in's inbox, as the pinger fills it from a copy of
    the journal; for each agent (student, peer student, postdoc, and the skeptic, reviewer and investigator of this lab) every tool
    it is offered (the read tools with real ids and the others with none, which the lab refuses), the hooks (``post_tool``, ``stop``
    and the two catch-up texts, ``session_start`` and its compaction form); the pull requests; and the pages of the stand-in's console.
    ``Sessions.catch_up_text`` is what the route ``/lab/v1/hooks/session_start`` serves (``lab_manager._lab_tools``); the rig's handler has no such route.
    """
    from test_console import Rig

    texts = {
        str(p): p.read_text(errors="replace")
        for p in rig.p.notebook.rglob("*")
        if p.is_file() and ".git" not in p.parts
    }
    # Git's ``index <hash>..<hash> <mode>`` lines are left out. Their ``..`` and hex digits can read as a number with a leading
    # point, e.g. ``..4180e0f`` is ``.4180e0`` (mantissa .4180, exponent 0) = 0.4180, and the matcher accepts every rounding (3 to 17
    # figures, and as a percentage) of each of the ~10^2 hidden values, so a random hash chanced on one (seen once). The lines hold
    # object names, never a number a note could carry; the lines that carry a note's text (``+``, ``-``, context) stay. What
    # remains cannot match by chance: a hash (``%H``) or time (``%ct``) has no point, so a number in it is an integer, a
    # number of 3 or more figures is then 100 or more, and every form of a hidden value of this lab is below 100.
    texts["notebook history"] = "\n".join(
        line
        for line in git(
            rig.p.notebook, "log", "-p", "--all", "--format=%H %ct %s"
        ).splitlines()
        if not line.startswith("index ")
    )
    texts["messages"] = json.dumps(rig.p.api.posts)
    texts |= {
        f"pull request {n} title and body": f"{p['title']}\n{p['body']}"
        for n, p in rig.pull.pulls.items()
    }  # what GitHub shows
    texts["visible events"] = "\n".join(line for line in rig.p.events.path.read_text().splitlines() if pings.event_class(pings.Event.model_validate_json(line)) != "hidden")  # fmt: skip
    journal = JsonlLog(
        tmp_path / "standin" / "events.jsonl"
    )  # a copy of the lab's journal: the pinger keeps its place beside it
    shutil.copy(rig.p.events.path, journal.path)
    owner, now = pings.Channels(normal=[], urgent=[]), [time.time()]
    pinger = pings.Pinger(pings.PingConfig(slack=False, audiences={"professor": pings.Channels(normal=["inbox"], urgent=["inbox"]), "owner": owner}), "sweep", journal, standin=True, inbox=tmp_path / "standin" / "inbox", clock=lambda: now[0], agent_command=["x"])  # fmt: skip
    for _ in range(2):  # the second, an hour on, sends what the first held for batching
        pinger.step()
        now[0] += 3600
    texts["stand-in inbox"] = "\n".join(f.read_text() for f in sorted((tmp_path / "standin" / "inbox").glob("*.json")))  # fmt: skip
    visible = [t for t, r in rig.sub.runs.items() if r.kind in VISIBLE_KINDS]
    findings = [f.stem for f in sorted((rig.p.notebook / "findings").glob("*.md"))]
    agents = {a.lab_id: a for a in (STUDENT, PEER, POSTDOC)} | {i: rig.agent(i) for i in sorted(p.parent.name for p in (rig.sub.state_dir / "agents").glob("*/assignment.json"))}  # fmt: skip
    arguments = {
        "leaderboard": [{"problem": "P-001"}],
        "get_trial": [{"trial": t} for t in visible],
        "what_if": [{"trials": visible[:3], "candidates": [c.id for c in rig.candidates], "parameters": {"delta": d}} for d in (0.01, 0.05, 0.2)],
        "preflight": [{"intent": "IN-0001"}],
        "similar_idea_notes": [{"text": "a rule for the delta of the acceptance test"}],
        "read_held_finding": [{"finding": f} for f in findings],
    }  # fmt: skip
    for who, agent in agents.items():
        for tool in asyncio.run(rig.handler(agent, "GET", "/lab/v1/tools", None))[1][
            "tools"
        ]:
            for args in arguments.get(tool["name"], [{}]):
                texts[f"{who} {tool['name']} {json.dumps(args)[:60]}"] = json.dumps(
                    rig.call(agent, tool["name"], **args)
                )
        for hook in ("post_tool", "stop", "session_start_compact"):
            texts[f"{who} hook {hook}"] = json.dumps(
                asyncio.run(rig.handler(agent, "GET", f"/lab/v1/hooks/{hook}", None))[1]
            )
        texts[f"{who} hook session_start"] = rig.sessions.catch_up_text(who)
    console = Rig(tmp_path / "console", "stand_in", lab=rig.p)
    assert console.login().status_code == 303
    pages = ["/", "/needs", "/experiments", "/experiments/A-001", "/experiments/P-001", "/meetings", "/meetings/R-0001", "/timeline", "/agents", "/leaderboard", "/digest", "/message", "/pulls", "/students/student1-g1", *(f"/trials/{t}" for t in visible), *(f"/hidden/{c.id}" for c in rig.candidates)]  # fmt: skip
    texts |= {f"console {page}": console.get(page).text for page in pages}
    return texts


def leaks(rig, texts: dict[str, str]) -> list[tuple[str, str]]:
    """Return ``(place, what)`` for every secret word, hidden-run id and hidden number that ``texts`` holds.

    A number is found by the lab's own matcher (``console.typed_hidden_number`` against ``rig.forms``, ``console.shown_forms`` of ``rig.numbers``):
    in any rounding or truncation from 3 to 17 figures, and as a percentage. The first number of a text that matches is reported, as written.

    ``planted_faults`` is one of the investigator's seven fixed questions (``checkers.ANSWER_KEYS``), about a fault a proposal would let through, not about a
    planted run; it is taken out before the label ``planted`` is searched for.
    """
    return [(place, found) for place, text in texts.items() for found in (*(s for s in rig.secrets if s in text.replace("planted_faults", "")), *pings.HIDDEN_ID.findall(text), *filter(None, [console.typed_hidden_number(text, rig.forms)]))]  # fmt: skip


def acceptances(rig) -> set[str]:
    """The candidates the decision log has an ``acceptance`` entry for."""
    return {
        d.target for d in read_decisions(rig.p.decisions.path) if d.kind == "acceptance"
    }


def release(rig) -> None:
    """Move the clock past the next release time and let the lab step as it does: judge, release, key finding, the candidate's audit."""
    rig.clock.advance(minutes=31)
    for _ in range(2):
        rig.p.tools.step()
        rig.checkers.step()
        rig.p.flow.step()


def lab_digest(rig, until: datetime, *needed: str) -> Path:
    """Write the digest that ends at ``until`` with the lab's candidates; return its path, and fail if its text lacks any of ``needed``.

    The journal and the decision log carry the wall clock, and the digest's period is ``until`` and the end of the one before, so ``until``
    is a wall-clock time, and the next digest starts where this one ends. The check is the sweep's control: a digest that holds nothing of the lab (an empty period) proves nothing.
    """
    path = (
        rig.p.notebook
        / "digests"
        / f"{write_digest(rig.sub, lambda: rig.candidates, until)}.md"
    )
    assert not (missing := [n for n in needed if n not in path.read_text()]), f"the digest does not name {missing}: its period holds nothing of the lab"  # fmt: skip
    return path


def dated_at_release_times(rig) -> None:
    """Spec Sec. 3.4: every ``acceptance`` entry's ``at`` and its commit's author and committer dates are a release time, never the wall clock of the step.

    A release time is ``digest.time`` of ``digest.timezone`` plus a whole number of ``evaluation.verdict_release_minutes``. The commits are
    those of ``decisions.jsonl`` whose message names an ``acceptance``; each must carry the same time as the entry it holds.
    """
    digest, minutes = rig.sub.lab.digest, rig.sub.lab.evaluation.verdict_release_minutes
    zone, notebook = ZoneInfo(digest.timezone), rig.p.notebook
    commits = git(
        notebook, "log", "--format=%H %at %ct %s", "--", "decisions.jsonl"
    ).splitlines()
    entries = {
        d.seq: d for d in read_decisions(rig.p.decisions.path) if d.kind == "acceptance"
    }
    found = {}
    for line in commits:
        _, author, committer, message = line.split(maxsplit=3)
        if message.endswith(" acceptance"):  # "decision <seq> acceptance"
            found[int(message.split()[1])] = (author, committer)
    assert found.keys() == entries.keys() and len(found) >= 2
    for seq, (author, committer) in found.items():
        at = datetime.fromisoformat(entries[seq].at)
        start = datetime.combine(at.astimezone(zone).date(), digest.time, zone)
        assert author == committer == str(int(at.timestamp())) and (at - start) % timedelta(minutes=minutes) == timedelta(0), (seq, at)  # fmt: skip


def test_nothing_an_agent_or_the_stand_in_reads_holds_a_hidden_value_or_id_before_or_after_the_release_time(
    world, tmp_path
):
    """Spec Sec. 5.5.9 items 1, 3, 7 and 9: no record, tool result, hook text, event or page of a phase 2 lab shows a per-case, per-seed or unrounded hidden value, a planted run, or an ``H-``, ``L-``, ``HB-`` or ``HW-`` id.

    The verdict of the second candidate is held until the release time, so before it the notebook and its history have no
    ``acceptance`` entry for it, and after it the one entry, which shows the rounded score only. The automatic key finding, the
    gap flag and the candidate's audit are made at the release time, from released values. Each digest must name the lab's own
    intent and verdict (``lab_digest``), so that the digests searched are not empty. Spec Sec. 3.4 also asks that every ``acceptance``
    entry's commit time is a release time: the entry's own time and its commit's dates are each a release time (``dated_at_release_times``),
    and the entry is absent while no release time has passed since the evaluation and present once one has.
    """
    assert acceptances(world) == {"C-P-001-01"}
    second = world.candidates[1]
    assert not world.p.tools.released(
        second.evaluated_at
    )  # no release time has passed since it was evaluated: no entry yet
    lab_digest(
        world, datetime.now(UTC) + timedelta(seconds=1), "IN-0001", "C-P-001-01"
    )  # the stamps are whole seconds: the one second reaches the intent
    before = readable(world, tmp_path / "before")
    assert {"skeptic", "reviewer", "investigator", "what_if", "hook", "console", "history", "inbox", "session_start"} <= {w for place in before for w in place.replace("-", " ").split()}  # the sweep reached every role and every kind of place  # fmt: skip
    assert not leaks(world, before)
    body = before["pull request 7 title and body"]
    assert (
        "[id]" in body and "H-000123" not in body and "Review: RV-" in body
    )  # the lab's body, with the student's hidden ids replaced
    assert "PR-7" in before["console /pulls"]
    release(world)
    assert acceptances(world) == {"C-P-001-01", "C-P-001-02"}
    assert world.p.tools.released(
        second.evaluated_at
    )  # the entry was made once a release time had passed
    dated_at_release_times(world)
    assert (world.p.notebook / "findings").is_dir() and list(
        (world.p.notebook / "findings").glob("*.md")
    )  # the key finding of the release
    key = sorted(f.stem for f in (world.p.notebook / "findings").glob("*.md"))[-1]
    lab_digest(
        world, datetime.now(UTC) + timedelta(hours=1), key
    )  # the digest of what came after the first: the lab's own key finding (the verdict's entry is dated at its release time, before that digest's period)
    after = readable(world, tmp_path / "after")
    assert any(
        " read_held_finding " in place for place in after
    )  # a finding exists now, and the postdoc reads it
    assert not leaks(world, after)
    assert '"rounded_full_score":-2.0' in "".join(
        t for p, t in after.items() if p.endswith("decisions.jsonl")
    )  # the released entry is there, rounded


def test_the_sweep_finds_a_hidden_value_label_or_id_written_on_each_kind_of_place(
    world, tmp_path
):
    """Control: a hidden value (a planted run's score, in the 4 figures the lab prints) written on each place an agent or the stand-in reads is found there; so a clean sweep means something.

    The places: a note of the notebook, its history alone (a note written and removed), the messages, the events (and with them the
    news hook, the catch-up text, the timeline page and the stand-in's inbox), a tool result (the held claim of a finding, which ``read_held_finding``
    returns), the digest, and a pull request. A planted method's name and an ``HW-`` id written in a message are found too.
    """
    release(world)  # the key finding exists, for read_held_finding
    assert not leaks(world, readable(world, tmp_path / "clean"))
    value = f"{PLANTED_SCORE['no_training']:.4g}"
    notebook = world.p.notebook
    (notebook / "problems" / "P-001" / "leak.md").write_text(
        f"a note with {value} in it\n"
    )
    (notebook / "gone.md").write_text(f"a note with {value} in it\n")
    git(notebook, "add", "-A"), git(notebook, "commit", "-qm", "leak")
    git(notebook, "rm", "-q", "gone.md"), git(notebook, "commit", "-qm", "removed")
    world.p.api.posts.append(("/api/v1/messages", "calm-fox", {"text": f"see wrong_pde and HW-000007 and {value}"}))  # fmt: skip
    pings.emit(world.p.events, "alert.raised", "AL-0099", f"an alert about {value}", data={"scope": "lab"})  # fmt: skip
    held = (
        world.sub.state_dir / "held_findings" / "F-0001.json"
    )  # the student's claim, which only the postdoc reads
    held.write_text(held.read_text().replace("HELD-CLAIM", f"HELD-CLAIM {value}"))
    digest = lab_digest(world, datetime.now(UTC) + timedelta(hours=1), "IN-0001")
    digest.write_text(digest.read_text() + f"\n{value}\n")
    world.pull.pulls[7]["body"] += (
        f"\n{value}"  # the lab's own body would never do this
    )
    found = leaks(world, readable(world, tmp_path / "leaky"))
    holding = {place for place, what in found if what == value}
    surfaces = {
        "a note": lambda p: p.endswith("leak.md"),
        "the notebook's history": lambda p: p == "notebook history",
        "the messages": lambda p: p == "messages",
        "the events": lambda p: p == "visible events",
        "the news hook": lambda p: p.endswith("hook post_tool"),
        "the catch-up text": lambda p: p.endswith("hook session_start"),
        "a console page": lambda p: p == "console /timeline",
        "the stand-in's inbox": lambda p: p == "stand-in inbox",
        "a tool result": lambda p: p.startswith("postdoc read_held_finding"),
        "the digest": lambda p: p == str(digest),
        "a pull request": lambda p: p == "pull request 7 title and body",
    }
    assert {name for name, here in surfaces.items() if not any(map(here, holding))} == set(), holding  # fmt: skip
    assert not any(
        p.endswith("gone.md") for p in holding
    )  # the history alone held that note
    assert {("messages", "wrong_pde"), ("messages", "HW-000007")} <= set(found)
