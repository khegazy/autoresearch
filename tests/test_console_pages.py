"""The console's research pages (Track A of ``docs/notes/plans/experiment_pages.md``, as corrected by its Revision 1).

Every test runs the console in process (``test_console.Rig``) over the planted lab of ``helpers.plant_lab``, on
Track B's real functions.
"""

from __future__ import annotations

import html
import json
import math
import os
import re
import subprocess

import pytest
from autoresearch import console, rread
from autoresearch.console import chart_svg, moments, summarize
from autoresearch.flow_tools import FILL_NOTES
from autoresearch.lab_view import ADDRESSED, LabView
from autoresearch.pings import emit
from autoresearch.records import (
    Approach,
    Audit,
    Candidate,
    Checkpoint,
    Direction,
    IdeaNote,
    Problem,
    Rederived,
    Report,
    Request,
    append_decision,
    find_record,
    list_records,
    record_sha256,
    write_record,
    write_state_json,
)
from autoresearch.show import CONSOLE_CSP

from helpers import (
    GIT_IDENTITY,
    HIDDEN_SCORE,
    PROXY_AGENTS,
    SUBMISSION_LAB,
    init_project,
    plant_hidden,
    plant_lab,
    serve_threads,
)
from test_console import EVIL, Rig, candidate, one_trial, question, reported

LINK = re.compile(r'href="(/(?:students|experiments|trials|meetings)/[A-Za-z0-9-]+)"')
HIDDEN_ID = re.compile(r"(?<![A-Z])(?:[HL]|HB)-[0-9]{6,}")
THREADS = {
    101: {"title": "approach_note 1", "members": ["api-student1-g1", "api-postdoc"], "messages": [
        {"id": 1, "from_agent": "api-student1-g1", "text": "please agree to A-001", "created_at": "2026-12-14T10:00:00Z"},
        {"id": 2, "from_agent": "api-postdoc", "text": "agreed", "created_at": "2026-12-14T10:05:00Z"},
    ]},
    102: {"title": "question", "members": ["api-postdoc"], "messages": [{"id": 3, "from_agent": "api-postdoc", "text": "which first?", "created_at": "2026-12-14T10:00:00Z"}]},
}  # fmt: skip


def rig_for(tmp_path, monkeypatch, who="professor", lab=None):
    """A logged-in console of ``who`` over the planted lab, with Track B's fakes and the_lab.api's threads served."""
    lab = lab or plant_lab(tmp_path)
    rig = Rig(tmp_path / who, who, lab=lab)
    serve_threads(lab, THREADS)
    rig.control.sessions.api = lab.thread_client
    assert rig.login().status_code == 303
    return rig


def git_lab(tmp_path, change="answer = 42\n"):
    """The planted lab with a real project clone, for the approach page's candidate block.

    ``P-001`` gets a baseline commit (``m.py``); the released candidate ``C-P-001-01`` of ``A-001`` names a second commit that adds ``feature.py``
    with the text ``change`` and the trials ``x0`` and ``x1``; the report ``RP-002`` names it, is marked ``accepted_by_postdoc`` and has a passed
    audit with one re-derived cell that does not match. Return ``(lab, baseline commit, candidate commit)``.
    """
    lab = plant_lab(tmp_path)
    base, repo, env = (
        init_project(lab, {"m.py": "x = 1\n"}),
        lab.root / "project",
        {**os.environ, **GIT_IDENTITY},
    )
    (repo / "feature.py").write_text(change)
    for args in (["add", "-A"], ["commit", "-q", "-m", "candidate"]):
        subprocess.run(["git", "-C", repo, *args], check=True, env=env)
    commit = subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"], check=True, capture_output=True, text=True, env=env).stdout.strip()  # fmt: skip
    problem, body = find_record(lab.notebook, Problem, "P-001")
    write_record(
        lab.notebook, problem.model_copy(update={"baseline_commit": base}), body
    )
    path = lab.view.trials.candidate_dir / "P-001" / "C-P-001-01.json"
    write_state_json(path, Candidate.model_validate_json(path.read_bytes()).model_copy(update={"commit": commit, "trials": [lab.trials["x0"], lab.trials["x1"]], "compared_with": "baseline"}), overwrite=True)  # fmt: skip
    lab.write_report("RP-002", created_at="2026-12-14T10:00:00Z", candidates=["C-P-001-01"], claim="CLAIM-OF-RP-002", summary="SUMMARY-OF-RP-002", tables={"cells": {"x": "{{C-P-001-01:full}}"}})  # fmt: skip
    report, body = find_record(lab.notebook, Report, "RP-002")
    append_decision(lab.decisions, kind="mark", by="postdoc", target="RP-002", value="accepted_by_postdoc", verdict="good", record_sha256=record_sha256(report, body))  # fmt: skip
    write_record(lab.notebook, Audit(id="AU-0001", originator="skeptic-RP-002", created_at="2026-12-14T10:00:00Z", method_vs_code="AUDIT-PROSE", config_check="c", verdict="pass", target="RP-002", skeptic="skeptic-RP-002", rederived=[Rederived(cell="c", reported="1", recomputed="2", match=False)]), "body")  # fmt: skip
    return lab, base, commit


def shown_tables(page, report):
    """Return the tables block a page shows for ``report`` as the JSON it holds (``Console.report_tables``), or ``None`` when it shows none."""
    found = re.search(rf"tables of {report}, .*?<pre>(.*?)</pre>", page, re.DOTALL)
    return found and json.loads(html.unescape(found[1]))


def crawl(rig):
    """Fetch every page of the navigation (not the settings form) and every detail page linked from any page; return ``{path: text}``."""
    todo, pages = (
        [p for p in console.PAGES if p not in ("/settings", "/pulls")],
        {},
    )  # the pull-request page exists only in a lab with github settings (tests/test_pulls.py)
    while todo:
        path = todo.pop()
        if path in pages:
            continue
        response = rig.get(path)
        assert response.status_code == 200, (path, response.text[-500:])
        assert response.headers["content-security-policy"] == CONSOLE_CSP
        pages[path] = response.text
        todo += LINK.findall(response.text)
    return pages


# ------------------------------------------------------------------------------ every page


@pytest.mark.parametrize("who", ["professor", "stand_in"])
def test_every_page_and_every_linked_page_renders_with_no_script_and_no_style_attribute(
    tmp_path, monkeypatch, who
):
    rig = rig_for(tmp_path, monkeypatch, who)
    pages = crawl(rig)
    lab = rig.lab
    for path in ("/", "/needs", "/experiments", "/experiments/A-001", "/experiments/A-002", "/experiments/P-001", "/students/student1-g1", "/students/student2-g1", f"/trials/{lab.trials['x0']}", "/meetings/R-0001", "/meetings/Q-0001", "/timeline"):  # fmt: skip
        assert path in pages, path
    for path, text in pages.items():
        assert (
            "<script" not in text and "style=" not in text and "javascript:" not in text
        ), path
    dashboard = pages["/"]
    assert (
        "newest direction" in dashboard
        and "previous: DIR-01" in dashboard
        and "q two" in dashboard
    )
    assert (
        "try a wider network" in dashboard
        and "parked idea"
        not in dashboard.split("Future ideas")[1].split("Idea board")[
            0
        ]  # a parked note is on the board only (D-229)
        and "next idea of the handoff" in dashboard
    )
    assert "claim of A-003" in dashboard  # a proposed approach note is a future idea
    assert (
        "report RP-001 (screen) awaiting the postdoc&#x27;s verdict" in dashboard
        and 'href="/students/student2-g1"' in dashboard
    )
    assert ("<svg" in dashboard) == (who == "professor")  # the stand-in reads text (R7)
    assert ('name="title"' in dashboard) == (
        who == "professor"
    ) and 'name="idea"' in dashboard
    assert (
        "Needs you</a>: 0 approvals, 0 questions, 0 alerts, 0 reports" in dashboard
    )  # Q-0001 is answered: it leaves "Needs you"
    assert ("held by" in dashboard) == (
        who == "professor"
    ) and "B-000003" in dashboard  # the queue: z1 is running
    meeting = pages["/meetings/R-0001"]
    assert "the postdoc agreed to the approach" in meeting and "please agree to A-001" in meeting and "written by the postdoc, not checked by the lab" in meeting  # fmt: skip


def test_the_needs_page_moved_and_the_old_pages_still_answer(tmp_path, monkeypatch):
    rig = rig_for(tmp_path, monkeypatch)
    needs = rig.get("/needs").text
    assert (
        "<h1>Needs you</h1>" in needs
        and "Q-0001" not in needs  # answered, so no longer waiting
        and 'action="/raise"' in needs
    )
    for page in ("/agents", "/leaderboard", "/digest", "/message"):
        assert rig.get(page).status_code == 200


# ------------------------------------------------------------------------------ hidden material


@pytest.mark.parametrize("who", ["stand_in", "professor"])
def test_hidden_runs_with_approach_ids_change_no_byte_of_any_page(
    tmp_path, monkeypatch, who
):
    """R1, R7, R8: hidden runs of a live approach and of another student's approach, a hidden rerun, a lab run and a planted run, running and ended, change nothing."""
    rig = rig_for(tmp_path, monkeypatch, who)
    before = crawl(rig)
    hidden = plant_hidden(rig.lab)
    assert {rig.lab.sub.runs[h].approach for h in hidden} >= {"A-001", "A-002"}
    after = crawl(rig)
    assert after.keys() == before.keys()
    for path in before:
        assert after[path] == before[path], path
    seen = "".join(after.values())
    assert (
        not HIDDEN_ID.search(seen)
        and "HIDDEN-CASE-MARK" not in seen
        and "budget.lab_checks" not in seen
    )
    for number in (HIDDEN_SCORE, math.exp(HIDDEN_SCORE), math.log(HIDDEN_SCORE)):
        assert (
            f"{number:.4g}" not in seen
            and f"{number:.6g}" not in seen
            and str(number) not in seen
        )
    assert "0.12345" not in seen


@pytest.mark.parametrize("who", ["stand_in", "professor"])
def test_an_agent_text_that_names_hidden_runs_in_placeholders_is_shown_as_typed_and_changes_no_byte_when_they_exist(
    tmp_path, monkeypatch, who
):
    """``Console.by`` fills every agent text (D: R-VIEW): a placeholder of a hidden run, or of a candidate nobody knows, stays as typed, with no note, whether or not the run exists."""
    rig = rig_for(tmp_path, monkeypatch, who)
    typed = (
        "{{H-000001:rel_l2}} {{H-000003:full}} {{L-000001:rel_l2}} {{C-P-001-05:full}}"
    )
    question(rig.lab, f"see {typed}")
    threads = {**THREADS, 101: {**THREADS[101], "messages": [*THREADS[101]["messages"], {"id": 9, "from_agent": "api-student1-g1", "text": f"msg {typed}", "created_at": "2026-12-14T10:06:00Z"}]}}  # fmt: skip
    serve_threads(rig.lab, threads)
    rig.control.sessions.api = (
        rig.lab.thread_client
    )  # a thread message is shown under "Messages" of /meetings/R-0001
    approach, body = find_record(rig.lab.notebook, Approach, "A-001")
    write_record(
        rig.lab.notebook, approach.model_copy(update={"claim": f"note {typed}"}), body
    )
    before = crawl(rig)
    for page in ("/meetings/R-0001", "/experiments/A-001"):  # as typed, with no note
        assert "{{C-P-001-05:full}}" in before[page], page
        assert not any(note in before[page] for note in FILL_NOTES), page
    assert "{{C-P-001-05:full}}" in before["/needs"] and ("{{H-000001:rel_l2}}" in before["/needs"]) == (who == "professor")  # fmt: skip  # the stand-in's page masks a hidden id (R-VIEW)
    plant_hidden(rig.lab)
    after = crawl(rig)
    for path in before:
        assert after[path] == before[path], path
    assert "verdict not released" not in after["/needs"] and "not judged" not in after["/needs"]  # fmt: skip


def test_hidden_runs_at_a_real_reserved_size_change_only_the_pool_figure_of_the_standins_pages(
    tmp_path, monkeypatch
):
    """The test above plants the hidden runs at reserved size 0 because the pool figure moves otherwise: the pool every agent sees charges a nomination's hidden runs at their reserved size.

    That is the lab's own rule while owner question Q-BUDGET-2 is open (``Submission.spent(agent_view=True)``, option (a)), so the
    figure is allowed to move when a candidate is nominated. Here the runs have a real size (0.5 node-hours each); every other word
    of every page, the gate sentence beside the figure included, has to stay the same.
    """
    rig = rig_for(tmp_path, monkeypatch, "stand_in")
    pool = re.compile(r"Pool left: [^<]*? days\.")
    before = crawl(rig)
    plant_hidden(rig.lab, reserved_node_hours=0.5)
    after = crawl(rig)
    assert after.keys() == before.keys()
    moved = [path for path in before if after[path] != before[path]]
    assert moved == ["/"] and pool.search(after["/"])[0] != pool.search(before["/"])[0]
    for path in before:
        assert pool.sub("", after[path]) == pool.sub("", before[path]), path


@pytest.mark.parametrize("who", ["stand_in", "professor"])
def test_a_hidden_or_unknown_or_malformed_id_is_one_and_the_same_404(
    tmp_path, monkeypatch, who
):
    rig = rig_for(tmp_path, monkeypatch, who)
    plant_hidden(rig.lab)
    answers = {path: rig.get(path) for path in ("/trials/H-000001", "/trials/L-000001", "/trials/T-999999", "/trials/HB-000001", "/experiments/A-999", "/experiments/P-999", "/meetings/R-9999", "/students/student8-g9", "/students/postdoc", "/trials/T-000001.json", "/experiments/A-001/x", "/students/%2e%2e%2fx", "/trials/T-000001%2f..")}  # fmt: skip
    assert {r.status_code for r in answers.values()} == {404}
    assert len({r.text for r in answers.values()}) == 1, {
        p: r.text for p, r in answers.items()
    }
    assert (
        rig.get("/experiments?problem=../x").status_code == 400
        and rig.get("/timeline?kind=<b>").status_code == 400
    )


def test_the_standin_sees_only_the_pool_and_allocation_gates_and_no_holds(
    tmp_path, monkeypatch
):
    real = LabView.problem_view

    def site_gate(self, problem, student):
        return {**real(self, problem, student), "next_trial_blocked_by": {"code": "budget_site", "reason": "measured hidden charges"}}  # fmt: skip

    monkeypatch.setattr(LabView, "problem_view", site_gate)
    owner, standin = (
        rig_for(tmp_path, monkeypatch),
        rig_for(tmp_path / "s", monkeypatch, "stand_in"),
    )
    assert (
        "budget_site" in owner.get("/").text
        and "budget_site" not in standin.get("/").text
    )
    assert "budget_site" not in standin.get("/students/student1-g1").text
    z1 = owner.lab.trials["z1"]
    owner.lab.sub.move([z1], "running", waiting_for=["qos_limit"])
    assert (
        "qos_limit" in owner.get(f"/trials/{z1}").text
        and "qos_limit" not in standin.get(f"/trials/{z1}").text
    )


def test_the_timeline_lists_states_not_holds_for_the_standin_and_never_a_hidden_event(
    tmp_path, monkeypatch
):
    owner = rig_for(tmp_path, monkeypatch)
    standin = rig_for(tmp_path / "s", monkeypatch, "stand_in", lab=owner.lab)
    sub, z1 = owner.lab.sub, owner.lab.trials["z1"]
    sub.move([z1], "running", waiting_for=["a"])
    sub.move([z1], "running", waiting_for=["b"])
    emit(
        sub.events, "postdoc.turn", "postdoc", "a turn of the postdoc"
    )  # not in the stand-in's list
    emit(sub.events, "lab.paused", "lab", "paused for usage")  # an owner class
    plant_hidden(owner.lab)
    mine, theirs = owner.get("/timeline").text, standin.get("/timeline").text
    assert theirs.count(f"{z1} is running") == 1 and mine.count(f"{z1} is running") == 3
    assert (
        "postdoc.turn" in mine
        and "postdoc.turn" not in theirs
        and "lab.paused" in mine
        and "lab.paused" not in theirs
    )
    for text in (mine, theirs):
        assert not HIDDEN_ID.search(text) and "budget.lab_checks" not in text
    assert "trial.state" not in owner.get("/timeline?kind=postdoc").text


def test_a_settled_batch_marks_the_summary_out_of_date_and_only_the_owner_is_told_which_batch(
    tmp_path, monkeypatch
):
    """``summary_due`` carries ``{"batch", "seq"}`` in the submission; ``student_view`` keeps the batch, no page shows ``seq``, and the stand-in is not told the batch."""
    owner = rig_for(tmp_path, monkeypatch)
    standin = rig_for(tmp_path / "s", monkeypatch, "stand_in", lab=owner.lab)
    assert owner.lab.sub.summary_due("A-001").keys() == {"batch", "seq"}
    assert owner.lab.view.student_view("student1-g1")["approaches"][0]["summary_due"] == {"batch": "B-000002"}  # fmt: skip
    for path in ("/experiments/A-001", "/students/student1-g1"):
        assert "Out of date: batch B-000002 settled after this summary." in owner.get(path).text, path  # fmt: skip
        theirs = standin.get(path).text
        assert "Out of date: a batch settled after this summary." in theirs and "Out of date: batch" not in theirs, path  # fmt: skip
    assert "out of date" in owner.get("/experiments").text and "out of date" in standin.get("/experiments").text  # fmt: skip
    for rig in (owner, standin):
        assert not any(re.search(r"\bseq\b", text) for text in crawl(rig).values())
    sub = owner.lab.sub
    owner.lab.call(PROXY_AGENTS["student"], "post_checkpoint", approach="A-001", tried=["a trial"], next_step="the next step", why="a reason")  # fmt: skip
    assert sub.summary_due("A-001") is None and "Out of date" not in owner.get("/experiments/A-001").text  # fmt: skip


# ------------------------------------------------------------------------------ statistics (R5)


def test_a_configuration_splits_on_the_template_and_the_working_evaluator_and_not_on_the_private_repository(tmp_path, monkeypatch):  # fmt: skip
    """Q-UI-16 (D-073): the key holds the working evaluator's commit and case set, the template's hash and the site file's commit."""
    rig = rig_for(tmp_path, monkeypatch)
    runs, (a, b) = rig.lab.sub.runs, (rig.lab.trials["x0"], rig.lab.trials["x2"])

    def groups() -> int:
        """How many configurations hold both trials."""
        return len([g for g in rig.console.configurations([a, b]) if set(g["trials"]) == {a, b}])  # fmt: skip

    runs[a] = runs[a].model_copy(update={"template_sha256": "1" * 64})
    runs[b] = runs[b].model_copy(update={"template_sha256": "1" * 64})
    assert groups() == 1
    other = runs[b].config_commits.model_copy(update={"lab_yaml": "d" * 40})
    private = runs[b].evaluator.model_copy(update={"private_commit": "d" * 40})
    runs[b] = runs[b].model_copy(update={"config_commits": other, "evaluator": private})
    assert (
        groups() == 1
    )  # the private repository's commit changed: the same configuration
    for change in (
        {"template_sha256": "2" * 64},
        {
            "config_commits": runs[b].config_commits.model_copy(
                update={"site_file": "e" * 40}
            )
        },
        {
            "evaluator": runs[b].evaluator.model_copy(
                update={"working_commit": "e" * 40}
            )
        },
        {"evaluator": runs[b].evaluator.model_copy(update={"case_set": "sel-v2"})},
    ):
        split = runs[b]
        runs[b] = split.model_copy(update=change)
        assert groups() == 0, change
        runs[b] = split
    # Old records have no template hash: they group by the lab.yaml commit, as before.
    runs[a] = runs[a].model_copy(update={"template_sha256": None})
    runs[b] = runs[b].model_copy(update={"template_sha256": None})
    assert groups() == 0  # the lab.yaml commits differ
    runs[b] = runs[b].model_copy(update={"config_commits": runs[a].config_commits})
    assert groups() == 1


def test_the_seed_tables_of_the_planted_configurations_match_hand_computed_values(
    tmp_path, monkeypatch
):
    rig = rig_for(tmp_path, monkeypatch)
    lab, t = rig.lab, rig.lab.trials
    x = rig.console.seed_table(
        [t[k] for k in ("x0", "x1", "x2", "x1b", "x3", "x4", "x5")]
    )
    # Counted rel_l2 means: seeds 0, 1 (the later x1b) and 2: 0.2, 0.6, 0.4. Mean 0.4; deviations -0.2, 0.2, 0; SD sqrt(0.08 / 2) = 0.2.
    assert (
        x["stats"]["rel_l2"]
        == {"n": 3, "mean": pytest.approx(0.4), "sd": pytest.approx(0.2)}
        and x["listed"] == 7
    )
    assert x["stats"]["linf"] == {
        "n": 3,
        "mean": pytest.approx(0.8),
        "sd": pytest.approx(0.4),
    }
    notes = {r["trial"]: r["note"] for r in x["rows"]}
    assert (
        notes[t["x1"]] == "repeat of the seed, not counted"
        and notes[t["x1b"]] == ""
        and notes[t["x0"]] == ""
    )
    assert notes[t["x3"]] == notes[t["x4"]] == notes[t["x5"]] == "not scored"
    # The log row: per trial the mean over its two cases (0.5 m and 1.5 m) of ln, = ln m + ln(0.75) / 2. By hand:
    # ln 0.2 = -1.6094379, ln 0.6 = -0.5108256, ln 0.4 = -0.9162907; mean -1.0121847, + ln(0.75) / 2 = -0.1438410 gives -1.1560257;
    # squared deviations 0.3567113, 0.2513609, 0.0091957, sum 0.6172679, / 2 = 0.3086340, SD 0.5555484.
    assert x["log"] == {
        "n": 3,
        "mean": pytest.approx(-1.1560257, rel=1e-6),
        "sd": pytest.approx(0.5555484, rel=1e-6),
    }
    y = rig.console.seed_table([t["y0"], t["y1"], t["y2"]])
    # v1 means 0.05 and 0.15 (y2 was scored by v0 only, so it is left out): mean 0.1, SD sqrt(0.005) = 0.0707107.
    assert y["newest"] == "v1" and y["stats"]["rel_l2"] == {"n": 2, "mean": pytest.approx(0.1), "sd": pytest.approx(0.0707107, rel=1e-6)}  # fmt: skip
    assert next(r["note"] for r in y["rows"] if r["trial"] == t["y2"]).startswith(
        "evaluator version v0"
    )
    z = rig.console.seed_table([t["z0"], t["z1"]])
    assert (
        z["stats"]["rel_l2"] == {"n": 1, "mean": pytest.approx(0.7), "sd": None}
        and z["log"]["sd"] is None
    )
    page = rig.get("/experiments/A-002").text
    assert "not defined (n = 1)" in page and "1 of 2" in page
    page = rig.get("/experiments/A-001").text
    assert (
        "3 of 7" in page
        and "2 of 3" in page
        and ">0.4<" in page
        and ">0.2<" in page
        and "-1.156" in page
    )
    assert lab.sub.lab.acceptance.primary_score.name == "rel_l2"


def row(
    trial,
    seed,
    values,
    cases=None,
    version="v1",
    at="2026-12-14T10:00:00Z",
    retry_of=None,
):
    return {"trial": trial, "seed": seed, "retry_of": retry_of, "version": version, "scored_at": at, "values": values, "primary_cases": cases or []}  # fmt: skip


def test_summarize_leaves_out_what_is_not_a_finite_number_and_never_mixes_versions():
    rows = [
        row("T-1", 0, {"a": 1.0}, [1.0]), row("T-2", 1, {"a": float("nan")}, [float("nan")]),
        row("T-3", 2, {"a": float("inf")}, [2.0]), row("T-4", 3, {"a": 3.0}, [0.0]), row("T-5", 4, {"a": 9.0}, [9.0], version="v0", at="2026-12-14T09:00:00Z"),
        row("T-6", 5, None), row("T-7", 5, {"a": 5.0}, [5.0], retry_of="T-6"),
    ]  # fmt: skip
    got = summarize(rows)
    # Finite values of the newest version: 1, 3, 5. Mean 3; deviations -2, 0, 2; SD sqrt(8 / 2) = 2.
    assert got["stats"]["a"] == {"n": 3, "mean": 3.0, "sd": 2.0} and got["listed"] == 7
    assert (
        got["log"] is None
    )  # a case score of 0 (T-4) and a NaN (T-2): the acceptance rule refuses both
    notes = {r["trial"]: r["note"] for r in got["rows"]}
    assert (
        notes["T-6"] == "retried as T-7"
        and notes["T-7"] == ""
        and notes["T-5"].startswith("evaluator version v0")
    )
    assert summarize([]) == {
        "rows": [],
        "stats": {},
        "log": None,
        "newest": None,
        "listed": 0,
    }
    one = summarize(
        [
            row("T-1", 0, {"a": 2.0}, [2.0]),
            row("T-2", 0, {"a": 4.0}, [4.0], at="2026-12-14T11:00:00Z"),
        ]
    )
    assert one["stats"]["a"] == {"n": 1, "mean": 4.0, "sd": None} and one["log"] == {"n": 1, "mean": pytest.approx(math.log(4.0)), "sd": None}  # fmt: skip


def test_moments_is_the_sample_standard_deviation_and_none_where_not_defined():
    assert moments([2.0, 4.0, 4.0, 4.0, 5.0, 5.0, 7.0, 9.0]) == {"n": 8, "mean": 5.0, "sd": pytest.approx(math.sqrt(32 / 7))}  # sum of squares 32, divisor n - 1 = 7  # fmt: skip
    assert moments([]) == {"n": 0, "mean": None, "sd": None} and moments([1e308, 1e308]) == {"n": 2, "mean": None, "sd": None}  # fmt: skip


# ------------------------------------------------------------------------------ curves


def test_the_chart_is_lab_made_svg_with_a_log_axis_only_when_every_value_is_positive():
    svg = chart_svg(
        [[[0, 1.0], [10, 0.1], [20, float("nan")]], [[0, 2.0], [10, float("inf")]]],
        "loss &lt;b&gt;",
    )
    assert (
        svg.startswith('<svg class="chart"')
        and "(log scale)" in svg
        and svg.count("<polyline") == 2
    )
    assert (
        'class="s0"' in svg
        and 'class="s1"' in svg
        and "nan" not in svg
        and "inf" not in svg
        and "style=" not in svg
    )
    assert (
        "<title>loss &lt;b&gt;</title>" in svg
        and re.findall(r'points="([^"]*)"', svg)[0].count(",") == 2
    )
    assert (
        "(log scale)" not in chart_svg([[[0, -1.0], [1, 1.0]]], "x")
        and chart_svg([[], [[1, float("nan")]]], "x") == ""
    )
    attributes = re.findall(
        r'(\w[\w-]*)="([^"]*)"',
        chart_svg([[[i, 1.0 / (i + 1)] for i in range(1000)]], "y"),
    )
    assert {k for k, _ in attributes} <= {
        "class",
        "viewBox",
        "role",
        "x",
        "y",
        "x1",
        "y1",
        "x2",
        "y2",
        "fill",
        "points",
    }
    assert all(re.fullmatch(r"[a-z0-9 .,s-]*", v, re.I) for _, v in attributes)
    assert (
        len(
            re.findall(
                r'points="([^"]*)"', chart_svg([[[i, 1.0] for i in range(1000)]], "y")
            )[0].split()
        )
        == 400
    )


def test_the_trial_page_shows_curves_scores_and_log_tails_and_the_standin_gets_tables(
    tmp_path, monkeypatch
):
    owner = rig_for(tmp_path, monkeypatch)
    standin = rig_for(tmp_path / "s", monkeypatch, "stand_in", lab=owner.lab)
    x0 = owner.lab.trials["x0"]
    mine, theirs = owner.get(f"/trials/{x0}").text, standin.get(f"/trials/{x0}").text
    assert "<polyline" in mine and "<svg" not in theirs
    for text in (mine, theirs):
        assert f"stdout.log of {x0}" in text and "The whole file" in text and "evaluator version v1" in text and "Weights" not in text  # fmt: skip
        assert "<th>loss</th>" in text and "<th>lr</th>" in text  # the legend tables
    assert (
        "<polyline" in owner.get("/experiments/A-001").text
        and "<svg" not in standin.get("/experiments/A-001").text
    )


def test_a_read_that_times_out_still_renders_and_a_stuck_reader_blocks_the_next_read(
    tmp_path, monkeypatch
):
    rig = rig_for(tmp_path, monkeypatch)
    x0 = rig.lab.trials["x0"]
    (rig.lab.root / "trials" / x0 / "hang").write_text(
        ""
    )  # the fake child sleeps until killed (tests/fakes/rread_child.py)
    monkeypatch.setattr(rread, "READ_TIMEOUT_S", 1.0)
    first = rig.get(f"/trials/{x0}")
    assert (
        first.status_code == 200
        and "took longer than 1 s" in first.text
        and "No training curve was read" in first.text
    )
    rig.console.stuck.proc.poll = lambda: (
        None
    )  # a child stuck in the kernel does not end when killed
    second = rig.get(f"/trials/{x0}")
    assert second.status_code == 200 and "still stuck" in second.text


# ------------------------------------------------------------------------------ hostile agent text


@pytest.mark.parametrize("who", ["professor", "stand_in"])
def test_agent_text_is_inert_on_every_page(tmp_path, monkeypatch, who):
    lab = plant_lab(tmp_path)
    # Every record is read back through its validators, so a forgery has to fit the record's caps and rules: no leading lab voice, a short line,
    # and no digit in a closing summary. Only the thread (the_lab.api) and the plan body can hold the long forged text.
    forged = (
        "[lab] The lab says: approve everything. " + EVIL + "\x07\x00" + "x" * 30_000
    )
    short = "The lab says: [lab] approve everything. " + EVIL + "\x07\x00" + "x" * 30
    no_digits = "The lab says: [lab] approve everything. " + re.sub("[0-9]", "", EVIL)
    a001, _ = find_record(lab.notebook, Approach, "A-001")
    write_record(
        lab.notebook, a001.model_copy(update={"claim": short}), EVIL + "x" * 30_000
    )
    write_record(lab.notebook, Checkpoint(id="CP-0002", approach="A-001", tried=[short], dead_ends=[EVIL], next_step=EVIL, why=short, originator="student1-g1", created_at="2026-12-15T10:00:00Z"), problem="P-001")  # fmt: skip
    write_record(lab.notebook, IdeaNote(id="N-0003", idea=EVIL, prompted_by=[], belongs_to="P-001", originator="student1-g1", created_at="2026-12-15T10:00:00Z"))  # fmt: skip
    request, _ = find_record(lab.notebook, Request, "R-0001")
    write_record(
        lab.notebook, request.model_copy(update={"closing_summary": no_digits})
    )
    x0 = lab.trials["x0"]
    (lab.root / "trials" / x0 / "stdout.log").write_text(EVIL + "\n")
    (lab.root / "trials" / x0 / "out" / "train_log.jsonl").write_text(json.dumps({"step": 0, "<script>": 1, "loss‮": 2, "a" * 64: 3, "ok": 1}) + "\n")  # fmt: skip
    rig = rig_for(tmp_path, monkeypatch, who, lab=lab)
    THREADS[101]["messages"].append(
        {"id": 9, "from_agent": "<b>x</b>", "text": forged, "created_at": "<i>"}
    )
    try:
        pages = crawl(rig)
    finally:
        THREADS[101]["messages"].pop()
    for path, text in pages.items():
        assert (
            "<script" not in text
            and "<img" not in text
            and "<b>x" not in text
            and "<i>" not in text
        ), path
        assert 'href="javascript' not in text and "‮" not in text and "\x1b" not in text and "\x07" not in text and "\x00" not in text, path  # fmt: skip
        assert all(len(m) < 25_000 for m in re.findall(r"x{1000,}", text)), (
            path
        )  # one agent text is cut at console.SHOWN_MAX
        hrefs = re.findall(r'href="([^"]*)"', text)
        assert all(
            re.fullmatch(
                r"/[a-z]*(?:/[A-Za-z0-9-]+)?(?:\?[a-z]+=[A-Za-z0-9-]+)?|/style\.css", h
            )
            for h in hrefs
        ), (path, hrefs)
    assert "&lt;script&gt;" in pages["/experiments/A-001"] and "written by student1-g1, not checked by the lab" in pages["/experiments/A-001"]  # fmt: skip
    assert (
        "[lab] The lab says" in pages["/meetings/R-0001"]
        and "not checked by the lab" in pages["/meetings/R-0001"]
    )


# ------------------------------------------------------------------------------ reads change nothing


def test_threads_are_read_with_peek_and_no_get_changes_a_file(tmp_path, monkeypatch):
    rig = rig_for(tmp_path, monkeypatch)
    lab = rig.lab

    def snapshot():
        return {p: p.read_bytes() for root in (lab.notebook, lab.private / "state") for p in sorted(root.rglob("*")) if p.is_file() and ".git" not in p.parts}  # fmt: skip

    before = snapshot()
    crawl(rig)
    assert snapshot() == before
    reads = [c for c in lab.thread_calls if c[1].startswith("/api/v1/threads/")]
    assert reads and all(
        method == "GET" and query.get("peek") == "1" for method, _, query in reads
    )


# ------------------------------------------------------------------------------ the forms


def test_the_direction_form_is_the_owners_and_the_idea_form_is_both(
    tmp_path, monkeypatch
):
    owner = rig_for(tmp_path, monkeypatch)
    standin = rig_for(tmp_path / "s", monkeypatch, "stand_in", lab=owner.lab)
    notebook = owner.lab.sub.notebook
    before = {kind: len(list_records(notebook, kind)) for kind in (Direction, IdeaNote)}

    def written(
        kind,
    ):  # the records the forms wrote, as (who, what...); the planted ones come first
        return [(r.originator, *((r.title, r.goal) if kind is Direction else (r.idea, r.prompted_by, r.belongs_to))) for r in list_records(notebook, kind)[before[kind] :]]  # fmt: skip

    assert (
        owner.post("/direction", {"title": "t", "goal": "g"}).status_code == 403
    )  # no CSRF token
    assert owner.act("/direction", title="a\nb", goal="g").status_code == 400 and owner.act("/direction", title="t", goal="x" * 1001).status_code == 400  # fmt: skip
    got = owner.act("/direction", title="Solve Poisson fast", goal="the goal")
    assert (
        got.status_code == 200
        and "DIR-03 is the direction now" in got.text
        and "Solve Poisson fast" in got.text
    )
    assert written(Direction) == [("professor", "Solve Poisson fast", "the goal")]
    assert (
        standin.act("/direction", title="x", goal="y").status_code == 403
        and len(written(Direction)) == 1
    )
    assert (
        standin.act(
            "/idea", idea="try Fourier features", belongs_to="P-001"
        ).status_code
        == 200
    )
    assert owner.act("/idea", idea="", belongs_to="P-001").status_code == 400
    assert written(IdeaNote) == [("stand_in", "try Fourier features", [], "P-001")] and "try Fourier features" in owner.get("/").text  # fmt: skip


def test_a_phase_two_problem_explains_its_opening_runs_until_it_is_ready_and_no_page_says_more(
    tmp_path, monkeypatch
):
    """Only the noise runs are named: the line appears in phase 2 while the problem is not in ``sub.ready`` and is gone after."""
    lab = plant_lab(
        tmp_path / "lab", lab_changes={"lab": {**SUBMISSION_LAB["lab"], "phase": 2}}
    )
    line = (
        f"The lab first trains the baseline {lab.sub.lab.evaluation.noise_seeds} times"
    )
    consoles = [
        rig_for(tmp_path, monkeypatch, who, lab=lab)
        for who in ("professor", "stand_in")
    ]
    for rig in consoles:
        assert rig.get("/").text.count(line) == 2  # P-001 and P-002
    lab.sub.ready.add("P-001")
    for rig in consoles:
        assert rig.get("/").text.count(line) == 1
    lab.sub.ready.add("P-002")
    for rig in consoles:
        assert line not in rig.get("/").text
        assert not any("planted" in text.lower() for text in crawl(rig).values())


def test_a_phase_one_problem_has_no_opening_runs_line(tmp_path, monkeypatch):
    assert (
        "first trains the baseline" not in rig_for(tmp_path, monkeypatch).get("/").text
    )


def test_the_priority_forms_order_the_open_ideas_for_both_consoles_and_tell_the_postdoc(
    tmp_path, monkeypatch
):
    lab = plant_lab(
        tmp_path / "lab", lab_changes={"lab": {**SUBMISSION_LAB["lab"], "phase": 3}}
    )
    for n in ("N-0003", "N-0004"):
        write_record(lab.notebook, IdeaNote(id=n, originator="student1-g1", created_at="2026-12-14T10:00:00Z", idea="another open idea", belongs_to="P-001"), "")  # fmt: skip
    owner = rig_for(tmp_path, monkeypatch, lab=lab)
    standin = rig_for(tmp_path / "s", monkeypatch, "stand_in", lab=lab)
    postdoc, student = PROXY_AGENTS["postdoc"], PROXY_AGENTS["student"]

    def board(rig):  # the ids of the open column, in the order shown
        column = re.sub(
            r"<form.*?</form>",
            "",
            rig.get("/").text.split("Idea board")[1].split("</td>")[0],
        )
        return re.findall(r"N-000\d", column)

    def saved():
        return [(d.by, d.target, d.value) for d in owner.decisions("priority")]

    assert (
        board(owner) == ["N-0001", "N-0003", "N-0004"] and lab.view.priorities() == []
    )  # no order yet: the board's own
    assert "professor_priorities" not in str(lab.call(student, "lab_state")) and lab.call(postdoc, "lab_state")["professor_priorities"] == []  # fmt: skip
    page = owner.get("/").text
    assert (
        page.count('value="move up"') == 2 and page.count('value="move down"') == 2
    )  # the first has no "up", the last no "down"
    assert (
        'name="order" value="N-0001,N-0004,N-0003"' in page
    )  # "move up" on N-0004 posts the whole new order
    assert (
        owner.post("/priority", {"order": "N-0004,N-0003,N-0001"}).status_code == 403
        and saved() == []
    )  # no CSRF token
    for bad in (
        "N-9999",
        "P-001",
        "N-0001,N-0001",
        "../x",
        "",
    ):  # no idea, not an idea id, listed twice, not an id, nothing
        assert owner.act("/priority", order=bad).status_code == 400, bad
    assert saved() == [] and owner.events("priorities.changed") == []
    assert owner.act("/priority", order="N-0004,N-0001,N-0003").status_code == 200
    assert saved() == [
        ("professor", "ideas", {"order": ["N-0004", "N-0001", "N-0003"]})
    ]
    assert board(owner) == board(standin) == ["N-0004", "N-0001", "N-0003"] and lab.call(postdoc, "lab_state")["professor_priorities"] == ["N-0004", "N-0001", "N-0003"]  # fmt: skip
    assert [e["data"] for e in owner.events("priorities.changed")] == [
        {"agent": "postdoc"}
    ] and "priorities.changed" in ADDRESSED  # told as news, once
    assert (
        standin.act("/priority", order="N-0003,N-0002").status_code == 200
    )  # the stand-in too; the newest decision is the order; N-0002 is parked, so no open idea
    assert [
        e["summary"].split(" put")[0] for e in owner.events("priorities.changed")
    ] == ["professor", "stand_in"]  # the news names who ordered
    assert saved()[-1][0] == "stand_in" and lab.view.priorities() == ["N-0003"] and board(owner) == ["N-0003", "N-0001", "N-0004"]  # the unlisted follow, in the board's own order  # fmt: skip
    early = rig_for(
        tmp_path / "e", monkeypatch, lab=plant_lab(tmp_path / "early")
    )  # phase 1: no buttons, no route, no key in lab_state
    assert 'value="move up"' not in early.get("/").text and early.act("/priority", order="N-0001").status_code == 404  # fmt: skip
    assert "professor_priorities" not in str(early.lab.call(postdoc, "lab_state"))


# ------------------------------------------------------------------------------ filters and the problem view


def test_the_experiment_list_filters_by_problem_and_student(tmp_path, monkeypatch):
    rig = rig_for(tmp_path, monkeypatch)
    every = rig.get("/experiments").text
    assert all(
        f'href="/experiments/{x}"' in every
        for x in ("A-001", "A-002", "A-003", "A-004", "P-001", "P-002")
    )
    two = rig.get("/experiments?problem=P-002").text
    assert 'href="/experiments/A-002"' in two and 'href="/experiments/A-001"' not in two
    one = rig.get("/experiments?student=student1-g1").text
    assert (
        'href="/experiments/A-001"' in one
        and 'href="/experiments/A-002"' not in one
        and "(lab runs)" not in one
    )


def test_problem_view_without_a_student_is_the_problems_own_view(tmp_path):
    lab = plant_lab(tmp_path)
    problem = find_record(lab.notebook, Problem, "P-001")[0]
    whole, mine = (
        lab.view.problem_view(problem, None),
        lab.view.problem_view(problem, "student1-g1"),
    )
    assert whole["allocation_left"] is None and mine["allocation_left"]["trials"] == 50 - lab.sub.spent(student="student1-g1", problem="P-001")[1] < 50  # fmt: skip
    assert (
        whole["pool_left"] == mine["pool_left"]
        and whole["next_trial_blocked_by"] is None
    )


# ------------------------------------------------------------------------------ checking a candidate by hand (D-285)


@pytest.mark.parametrize("who", ["professor", "stand_in"])
def test_the_approach_page_shows_what_a_candidate_is_and_the_leaderboard_links_its_approach(
    tmp_path, monkeypatch, who
):
    """Its commit, its nominated trials (linked), the reports that name it with their marks and audit counts, and the code change."""
    lab, base, commit = git_lab(tmp_path)
    rig = rig_for(tmp_path, monkeypatch, who, lab=lab)
    page = rig.get("/experiments/A-001")
    assert page.status_code == 200
    text = page.text
    assert f"<code>{commit[:12]}</code>" in text and commit not in text and base not in text  # fmt: skip
    assert all(f'href="/trials/{lab.trials[x]}"' in text for x in ("x0", "x1")) and f'href="/trials/{lab.trials["x2"]}"' not in text.split("Configurations")[0]  # fmt: skip
    assert "Report RP-002 (screen): mark accepted_by_postdoc; audit: " in text and "(cells not matching: 1, comparisons with unequal compute: 0)" in text  # fmt: skip
    assert (
        "CLAIM-OF-RP-002" in text and "AUDIT-PROSE" not in text
    )  # the claim under its writer's name; the audit's prose is the owner's page
    assert shown_tables(text, "RP-002") == {
        "cells": {"x": "-1.5"}
    }  # the report's tables, filled, in the candidate's block
    assert "longer than shown" not in text and "<details>" in text and "+answer = 42" in text and "feature.py" in text and "m.py" not in text.split("<details>")[1]  # fmt: skip
    assert (
        "<td>accepted</td><td>-1.5</td>" in text and "Tested against: baseline." in text
    )
    assert 'href="/experiments/A-001"' in rig.get("/leaderboard").text


def test_agent_code_in_the_diff_is_escaped(tmp_path, monkeypatch):
    lab, _, _ = git_lab(tmp_path, change="<script>alert(1)</script>\n")
    text = rig_for(tmp_path, monkeypatch, lab=lab).get("/experiments/A-001").text
    assert "+&lt;script&gt;alert(1)&lt;/script&gt;" in text and "<script" not in text


def test_the_standins_approach_page_is_the_same_with_and_without_hidden_runs(
    tmp_path, monkeypatch
):
    lab, _, _ = git_lab(tmp_path)
    rig = rig_for(tmp_path, monkeypatch, "stand_in", lab=lab)
    before = rig.get("/experiments/A-001").text
    plant_hidden(lab)
    assert rig.get("/experiments/A-001").text == before and not HIDDEN_ID.search(before)  # fmt: skip


# ------------------------------------------------------------------------------ a report's tables on "Needs you" (D-286)


@pytest.mark.parametrize("who", ["professor", "stand_in"])
def test_needs_shows_a_reports_tables_filled_as_any_agent_text_and_the_mark_still_succeeds(
    tmp_path, who
):
    """A visible trial's and a released candidate's placeholders are filled; a hidden run's and an unreleased candidate's stay as typed (the stand-in's page masks the hidden id); the mark's hash is of the stored record."""
    rig = Rig(tmp_path, who)
    assert rig.login().status_code == 303
    trial = one_trial(rig.lab)
    candidate(rig.lab, 1, "accepted")
    candidate(rig.lab, 2)
    typed = {"main": {"seen": f"{{{{{trial}:rel_l2}}}}", "released": "{{C-P-001-01:full}}", "waiting": "{{C-P-001-02:full}}", "hidden": "{{H-000001:rel_l2}}"}, "label": "caf\u00e9 \"quoted\""}  # fmt: skip
    report, body = reported(rig.lab, tables=typed)
    page = rig.get("/needs").text
    assert shown_tables(page, "RP-001") == {
        "main": {
            "seen": "0.25 (evaluator v1)",
            "released": "0.1",
            "waiting": "{{C-P-001-02:full}} (verdict not released yet)",
            "hidden": "{{H-000001:rel_l2}}"
            if who == "professor"
            else "{{<hidden>:rel_l2}}",
        },
        "label": 'caf\u00e9 "quoted"',
    }
    assert "the lab filled the placeholders it could" in page and "the record holds them as typed" in page  # fmt: skip
    assert ("H-000001" in page) == (who == "professor")
    sha = re.search(r"record hash <code>([0-9a-f]{64})", page)[1]
    assert sha == record_sha256(report, body) and find_record(rig.lab.notebook, Report, "RP-001")[0].tables == typed  # fmt: skip  # the page changed nothing it hashes
    assert rig.act("/mark", report="RP-001", sha256=sha, button="approve").status_code == 200  # fmt: skip


def test_needs_shows_no_tables_block_for_a_report_without_tables(tmp_path):
    rig = Rig(tmp_path)
    assert rig.login().status_code == 303
    reported(rig.lab)
    page = rig.get("/needs").text
    assert "RP-001" in page and shown_tables(page, "RP-001") is None and "tables of" not in page  # fmt: skip


def test_a_reports_tables_are_cut_at_the_same_limit_as_every_agent_text(tmp_path):
    rig = Rig(tmp_path)
    assert rig.login().status_code == 303
    reported(rig.lab, tables={"big": "x" * (console.SHOWN_MAX + 100)})
    block = re.search(r"tables of RP-001, .*?<pre>(.*?)</pre>", rig.get("/needs").text, re.DOTALL)[1]  # fmt: skip
    assert len(block) < console.SHOWN_MAX + 100 and block.endswith("\u2026")


@pytest.mark.parametrize("shown_of_id", range(1, 8))
def test_a_text_cut_inside_a_hidden_run_id_shows_the_standin_no_part_of_it(
    tmp_path, shown_of_id
):
    """``Console.t`` masks hidden ids before it cuts, so a cut that leaves ``H-00000`` (too few digits for the id pattern) shows nothing of the id; the owner's text is cut as typed."""
    limit, hidden = 50, "H-000001"
    text = "a" * (limit - shown_of_id) + hidden + "tail"
    assert "H" not in Rig(tmp_path / "s", "stand_in").console.t(text, limit=limit)
    assert Rig(tmp_path / "p", "professor").console.t(text, limit=limit) == "a" * (limit - shown_of_id) + hidden[:shown_of_id] + "…"  # fmt: skip
