"""The graduation harness (phase3 Sec. 4.2, package G0): the boundary test's runs, rate and power, and the report.

The lab-side tests use the made-up lab of ``tests/test_baseline.py`` (a fake the_lab.api and a crafted scorer); nothing here
touches Slurm, a real lab or a site.
"""

from __future__ import annotations

import json
import math
import os
from types import SimpleNamespace

import numpy as np
import pytest
from autoresearch import rread
from autoresearch.acceptance import boundary_rate, candidate_level
from autoresearch.control import Control
from autoresearch.graduation import (
    boundary_runs,
    boundary_summary,
    boundary_text,
    graduation_report,
)
from autoresearch.pings import HIDDEN_ID, emit
from autoresearch.records import (
    Approach,
    Finding,
    IdeaNote,
    Intent,
    Response,
    Subject,
    append_decision,
    cited_by,
    write_record,
)
from autoresearch.sealed import Entry, Sealed, write_sealed
from autoresearch.submission import POOLED
from scipy import stats

from helpers import BIG_BUDGET, approve
from test_baseline import (  # noqa: F401  (the fixture scores with the crafted child)
    CASES,
    crafted_child,
    make_p2,
    play,
)

REAL_CHILD = list(rread.CHILD)  # before the fixture swaps in the crafted scorer


def grade(lab, t):
    """Scores that vary with the seed: log score -3 + 0.1 * (seed % 5) on both cases."""
    return {
        "status": "ok",
        "cases": {
            c: {"rel_l2": math.exp(-3 + 0.1 * (lab.sub.runs[t].seed % 5))}
            for c in CASES
        },
    }


def welch_accepts(a: np.ndarray, b: np.ndarray, delta: float, level: float) -> bool:
    """The rule written out from the Welch-Satterthwaite formulas (NIST/SEMATECH e-Handbook, Sec. 1.3.5.3), for one case.

    ``b`` is shifted by ``delta`` (the boundary): accepted iff mean(b) - delta - mean(a) + t_(1-level, f) * se < -delta,
    that is, iff mean(b) - mean(a) + t * se < 0.
    """
    va, vb = a.var(ddof=1) / len(a), b.var(ddof=1) / len(b)
    f = (va + vb) ** 2 / (va**2 / (len(a) - 1) + vb**2 / (len(b) - 1))
    return b.mean() - a.mean() + stats.t.ppf(1 - level, f) * math.sqrt(va + vb) < 0


def test_the_boundary_rate_of_a_four_run_grid_is_the_share_of_its_six_pairs_the_welch_rule_accepts():
    """One case, 4 runs, 2 seeds per arm: every ordered pair of disjoint groups is used, C(4,2) x C(2,2) = 6 of them.

    The log scores are 0, 0.001, 0.2, 0.201 (scores exp of them): two close pairs far apart. Pair (A, B): B is shifted by exactly delta, so the rule accepts
    iff mean(B) - mean(A) + t_(1-level, f) * se < 0 (:func:`welch_accepts`); the expected rate is the count of such pairs over 6.
    The level is that of candidate 1, alpha * 6 / pi^2. The answer is computed here from the formulas, not by ``acceptance_test``. By hand: only A = runs {2, 3}, B = {0, 1} accepts, because
    mean(B) - mean(A) = -0.2 while t * se is tiny (each arm's spread is 0.0007); in every other pair the arms mix a close pair with the far one,
    so se is about 0.14 and t (f = 1 to 2, level 0.03) is above 4, which beats any difference. Expected 1/6.
    """
    log, delta, alpha = np.array([0.0, 0.001, 0.2, 0.201]), 0.05, 0.05
    level = candidate_level(alpha, 1)
    pairs = [
        (a, [r for r in range(4) if r not in a])
        for a in [(0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3)]
    ]
    expected = (
        sum(welch_accepts(log[list(a)], log[b], delta, level) for a, b in pairs) / 6
    )
    assert boundary_rate(np.exp(log)[None, :], delta, alpha, 2) == (expected, 6, 0)
    assert expected == pytest.approx(1 / 6)


def test_a_large_normal_pool_accepts_at_most_about_its_level_at_the_boundary_and_the_power_rises_with_the_improvement():
    """200 runs of log scores ~ N(-3, 0.1^2) on 3 cases, 4 seeds per arm, delta 0.05, alpha 0.05.

    At the boundary the one-sided Welch bound lies above the true difference with probability 1 - level, so the rule accepts about
    ``level`` of the time, a little less (the explainer's simulations give 0.83 to 0.84 times the level, Sec. 4.6); at a true
    improvement of m times delta it accepts more and more, and nearly always at 4 deltas, where the 4-seed spread of the difference
    (0.1 * sqrt(2 / 4) = 0.07) is far below 0.2. The grid is fixed (seed 1), so the numbers do not move.
    """
    grid = np.exp(np.random.default_rng(1).normal(-3, 0.1, (3, 200)))
    level = candidate_level(0.05, 1)
    rate, made, skipped = boundary_rate(grid, 0.05, 0.05, 4)
    assert (made, skipped) == (400, 0) and 0.5 * level < rate < 1.5 * level
    power = [boundary_rate(grid, 0.05, 0.05, 4, shift=m * 0.05)[0] for m in (2, 3, 4)]
    assert power == sorted(power) and power[0] > 3 * rate and power[-1] > 0.9


def write_pool(tmp_path, runs=40, seeds=4):
    """A grid file as ``boundary_runs`` writes it."""
    grid = np.exp(np.random.default_rng(2).normal(-3, 0.1, (2, runs)))
    path = tmp_path / "state" / "graduation" / "noise_P-001.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"problem": "P-001", "target": runs, "recorded": runs, "scored": runs, "cases": ["c1", "c2"], "grid": grid.tolist(), "acceptance": {"delta": 0.05, "alpha": 0.05, "seeds": seeds}, "at": "2026-12-28T00:00:00Z"}))  # fmt: skip
    return path, grid


def test_the_summary_holds_the_rate_the_spread_and_the_power_is_deterministic_and_is_written_beside_the_grid(
    tmp_path, monkeypatch
):
    path, grid = write_pool(tmp_path)
    calls = []
    monkeypatch.setattr("autoresearch.graduation.boundary_rate", lambda *a, **k: calls.append(k) or boundary_rate(*a, **k))  # fmt: skip
    assert boundary_summary(path, resamples=2, pairs=40)["comparisons"] == 40
    assert (
        len(calls) == 1 + 2 + 3 and all(k["max_pairs"] == 40 for k in calls)
    )  # the rate, each resample and each power use the summary's own number, not the rate's default
    result = boundary_summary(path, resamples=5, pairs=400)
    assert result["rate"] == boundary_rate(grid, 0.05, 0.05, 4)[0] and result[
        "level"
    ] == candidate_level(0.05, 1)
    assert result["within_one_point"] == (abs(result["rate"] - result["level"]) <= 0.01)
    assert (
        result["pool_spread"]["p10"]
        <= result["pool_spread"]["p50"]
        <= result["pool_spread"]["p90"]
    )
    assert list(result["power"]) == [2.0, 3.0, 4.0] and result["runs"] == 40
    assert result == boundary_summary(path, resamples=5, pairs=400)
    assert (
        json.loads((path.parent / "boundary_P-001.json").read_text())["rate"]
        == result["rate"]
    )
    assert "Share accepted at the boundary" in boundary_text(result)


def test_the_command_checks_its_arguments_and_passes_them_to_the_lab():
    asked = []
    lab = SimpleNamespace(boundary_test=lambda *a: asked.append(a) or "asked")
    assert Control.command(
        lab, "boundary-test", {"problem": "P-001", "target": 200}
    ) == {"ok": True, "reason": "asked"}
    assert asked == [("P-001", 200, None)]
    for bad in (
        {"problem": "P-001", "target": "200"},
        {"target": 200},
        {"problem": "P-001", "target": 200, "x": 1},
    ):
        assert Control.command(lab, "boundary-test", bad)["ok"] is False
    assert Control.command(SimpleNamespace(boundary_test=None), "boundary-test", {"problem": "P-001", "target": 8})["ok"] is False  # fmt: skip


def test_the_noise_command_adds_runs_a_few_at_a_time_counts_what_is_recorded_and_pays_from_lab_checks(
    tmp_path,
):
    lab = make_p2(tmp_path, methods={}, noise_seeds=4)
    lab.sub.step()  # the 4 opening noise runs
    pool_before = lab.sub.spent(kinds=POOLED, problem="P-001", agent_view=True)
    assert "have not ended" in boundary_runs(lab.tools, "P-001", 12, 4) and not [r for r in lab.sub.runs.values() if r.kind == "boundary_test"]  # fmt: skip
    play(lab, grade)  # the 4 noise runs end
    first = boundary_runs(lab.tools, "P-001", 12, 4)
    new = sorted(t for t, r in lab.sub.runs.items() if r.kind == "boundary_test")
    assert "asked for 4 more" in first and [lab.sub.runs[t].seed for t in new] == [
        4,
        5,
        6,
        7,
    ]
    assert "have not ended" in boundary_runs(lab.tools, "P-001", 12, 4) and len([r for r in lab.sub.runs.values() if r.kind == "boundary_test"]) == 4  # asking again adds nothing  # fmt: skip
    assert lab.sub.spent(kinds={"boundary_test"}, problem="P-001")[0] > 0 and lab.sub.spent(kinds=POOLED, problem="P-001", agent_view=True) == pool_before  # fmt: skip
    play(lab, grade)
    assert "asked for 4 more" in boundary_runs(
        lab.tools, "P-001", 12, 4
    )  # a new call resumes from the 8 recorded
    play(lab, grade)
    assert not (lab.private / "state" / "graduation" / "noise_P-001.json").exists()
    assert "are scored" in boundary_runs(lab.tools, "P-001", 12, 4)
    data = json.loads(
        (lab.private / "state" / "graduation" / "noise_P-001.json").read_text()
    )
    assert (data["recorded"], data["scored"], np.array(data["grid"]).shape) == (
        12,
        12,
        (2, 12),
    )
    assert (
        len(
            {
                r.seed
                for r in lab.sub.runs.values()
                if r.kind in ("noise", "boundary_test")
            }
        )
        == 12
    )
    assert "have not ended" not in boundary_runs(lab.tools, "P-001", 12, 4) and len([r for r in lab.sub.runs.values() if r.kind == "boundary_test"]) == 8  # nothing added at the target  # fmt: skip
    boundary_runs(
        lab.tools, "P-001", 14, 4
    )  # a higher target asks for 2 more and removes the grid that is no longer current
    assert len([r for r in lab.sub.runs.values() if r.kind == "boundary_test"]) == 10 and not (lab.private / "state" / "graduation" / "noise_P-001.json").exists()  # fmt: skip


@pytest.mark.parametrize(("lab_changes", "target", "match"), [
    ({}, 3, "target of at least 4"),
    ({"budget": {**BIG_BUDGET, "lab_checks": 0.001}}, 8, "lab-check budget"),
])  # fmt: skip
def test_a_target_below_twice_the_seeds_or_a_budget_that_is_used_up_is_refused_and_asks_for_nothing(
    tmp_path, lab_changes, target, match
):
    from autoresearch.lab_tools import Refusal

    lab = make_p2(tmp_path, methods={}, noise_seeds=4, lab_changes=lab_changes)
    play(lab, grade)
    with pytest.raises((ValueError, Refusal), match=match):
        boundary_runs(lab.tools, "P-001", target, 4)
    assert not [r for r in lab.sub.runs.values() if r.kind == "boundary_test"]


def test_the_report_has_every_section_and_holds_no_hidden_id_even_when_hidden_events_and_a_standin_text_name_one(
    tmp_path, monkeypatch
):
    lab = make_p2(tmp_path, methods={}, noise_seeds=4)
    play(lab, grade)
    emit(
        lab.events,
        "planted.passed",
        "L-000001",
        "a planted check passed",
        data={"hidden": True},
    )
    emit(
        lab.events,
        "planted.failed",
        "L-000002",
        "a planted check failed",
        data={"hidden": True, "reason": "wrong_answer"},
    )
    emit(lab.events, "pr.merged", "PR-7", "merged")
    append_decision(
        lab.decisions, kind="config_reload", by="owner", target="lab", value=None
    )
    state = lab.private / "state"
    write_pool(
        tmp_path
    )  # a grid under tmp_path/state, copied to the lab's state folder
    (state / "graduation").mkdir(exist_ok=True)
    (state / "graduation" / "noise_P-001.json").write_text(
        (tmp_path / "state" / "graduation" / "noise_P-001.json").read_text()
    )
    boundary_summary(state / "graduation" / "noise_P-001.json", resamples=3, pairs=400)
    reports = tmp_path / "experience_reports"
    reports.mkdir()
    (reports / "2026-12-28_phase3.md").write_text(
        "The page showed H-000123 and L-000009.\n## A heading\n<b>bold</b> [link](http://x)\n"
    )
    monkeypatch.setattr(rread, "CHILD", REAL_CHILD)
    path = graduation_report(lab.notebook, state, reports, "test-lab")
    text = path.read_text()
    assert path == state / "graduation" / "report.md" and not HIDDEN_ID.search(text)
    for heading in ("## 1. Results against the thresholds", "## 2. Measurements", "## 3. Lab measures", "## 4. Experience reports", "## 5. Changes made"):  # fmt: skip
        assert heading in text
    assert "1 passed, 1 failed" in text and "Boundary test on P-001" in text and "pr.merged PR-7" in text and "config_reload by owner" in text  # fmt: skip
    assert " over 400 comparisons against level 0.0304" in text and "Owner to judge: the share has a chance error" in text  # the G3 row (D-273)  # fmt: skip
    assert "<hidden>" in text and "> \\<b>bold" in text and "\n## A heading" not in text  # the stand-in's text is quoted, its heading cannot pass for a section  # fmt: skip
    assert "noise:" in text and "L-000001" not in text


def test_the_g5_row_lists_per_finding_who_answered_and_who_else_used_it_and_counts_the_idea_notes_taken_by_another_student(
    tmp_path,
):
    lab = make_p2(tmp_path, methods={}, noise_seeds=4)
    s1, s2, s3 = "student1-g1", "student2-g1", "student3-g1"
    base = {"created_at": "2026-12-14T10:00:00Z"}
    answer = Response(response="use", reason="r", at=base["created_at"])
    for fid, poster, asked, answered, unsealed in (("F-0001", s1, [s2, s3], [s2, s3], True), ("F-0002", s2, [s1, s3], [s1], False)):  # fmt: skip
        write_record(lab.notebook, Finding(id=fid, originator=poster, problems=["P-001"], claim="c", category="method_works", key=True, evidence_trial_ids=["T-000001"], route="author", claim_released=True, responses={a: answer for a in answered if unsealed}, **base), "claim")  # fmt: skip
        write_sealed(lab.private / "state", Sealed(target=fid, round=1, expected=asked, deadline=base["created_at"], entries={a: Entry(text="r", at=base["created_at"], value="use") for a in answered}, unsealed_at=base["created_at"] if unsealed else None))  # fmt: skip
    plan = {"problem": "P-001", "claim": "c", "first_decisive_test": "t", "kill_criterion": "k", "budget_request": {"node_hours_milli": 500, "trials": 4}, "method_family": "pinn", "component_changed": "loss", "data_used": "none", "template": "poisson", "trial_steps": 100, "status": "agreed"}  # fmt: skip
    for ident, student, builds_on in (
        ("A-002", s2, ["F-0001", "N-0004"]),
        ("A-003", s1, ["F-0001", "N-0004"]),
        ("A-004", s2, ["N-0003"]),
    ):  # another student's approach uses F-0001 and takes N-0004; the posters' own approaches (A-003 on F-0001 and N-0004, A-004 on N-0003) do not count
        write_record(lab.notebook, Approach(id=ident, originator=student, student=student, branch=f"idea/{ident}", builds_on=builds_on, **plan, **base))  # fmt: skip
    for number, poster in (("1", s1), ("2", s1), ("3", s2), ("4", s1)):
        write_record(lab.notebook, IdeaNote(id=f"N-000{number}", originator=poster, idea="i", belongs_to="P-001", **base))  # fmt: skip
    for number, (author, link) in enumerate(
        ((s2, "N-0001"), (s1, "N-0002")), start=1
    ):  # N-0001 is taken by another student's intent, N-0002 by its own poster's, N-0003 by its poster's approach, N-0004 by another student's approach
        write_record(lab.notebook, Intent(id=f"IN-000{number}", originator=author, author=author, problem="P-001", text="t", method_family="m", component_changed="c", data_used="none", links=[link], **base))  # fmt: skip
    text = graduation_report(
        lab.notebook, lab.private / "state", None, "test-lab"
    ).read_text()
    assert "- F-0001 from student1-g1 (tentative): 2 of 2 students asked answered; used by 1 agents other than the poster (student2-g1)." in text  # fmt: skip
    assert "- F-0002 from student2-g1 (tentative): 1 of 2 students asked answered; used by 0 agents other than the poster." in text  # fmt: skip
    assert "4 idea notes, 2 taken up by a student other than the poster" in text and "Owner to judge from the facts below" in text  # fmt: skip


def test_the_g5_list_leaves_out_ordinary_findings_and_says_what_it_cannot_count(
    tmp_path,
):
    lab = make_p2(tmp_path, methods={}, noise_seeds=4)
    state, at = lab.private / "state", "2026-12-14T10:00:00Z"
    answer = Response(response="no_effect", reason="r", at=at)
    key = {"problems": ["P-001"], "claim": "c", "category": "method_works", "evidence_trial_ids": ["T-000001"], "created_at": at, "claim_released": True}  # fmt: skip
    for fid, poster, route, status, responses in (
        ("F-0001", "student1-g1", "none", "tentative", {}),  # ordinary: no sealed file and never asked
        ("F-0002", "student1-g1", "author", "retracted", {"student3-g1": answer, "student4-g1": answer}),  # opened again for the one whose answer relied on it
        ("F-0003", "student1-g1", "author", "tentative", {}),  # sealed file unreadable
        ("F-0004", "student1-g1", "author", "tentative", {}),  # no sealed file
        ("F-0005", "lab_manager", "automatic", "tentative", {}),
    ):  # fmt: skip
        write_record(lab.notebook, Finding(id=fid, originator=poster, key=route != "none", route=route, status=status, responses=responses, **key), "claim")  # fmt: skip
    write_sealed(
        state, Sealed(target="F-0002", round=2, expected=["student2-g1"], deadline=at)
    )
    write_sealed(
        state, Sealed(target="F-0005", round=1, expected=["student1-g1"], deadline=at)
    )
    (state / "sealed" / "F-0003.json").write_text('{"target": "F-0003"}')
    text = graduation_report(lab.notebook, state, None, "test-lab").read_text()
    assert "F-0001" not in text
    assert "- F-0002 from student1-g1 (retracted): 0 of 1 students asked answered (round 2, opened again by a retraction" in text  # fmt: skip
    assert "- F-0003 from student1-g1 (tentative): sealed file unreadable;" in text and "- F-0004 from student1-g1 (tentative): no sealed file;" in text  # fmt: skip
    assert "- F-0005 from lab_manager (tentative): 0 of 1 students asked answered; not read for the lab's own finding." in text  # fmt: skip
    # Second review: a record that names a note twice cites it once, and a damaged record costs this row only, not the report.
    write_record(lab.notebook, IdeaNote(id="N-0001", originator="student1-g1", idea="i", belongs_to="P-001", created_at=at))  # fmt: skip
    write_record(lab.notebook, Intent(id="IN-0001", originator="student2-g1", author="student2-g1", problem="P-001", text="t", method_family="m", component_changed="c", data_used="none", links=["N-0001", "N-0001"], created_at=at))  # fmt: skip
    assert cited_by(lab.notebook)["N-0001"] == [("student2-g1", "IN-0001")]
    (lab.notebook / "board" / "intents" / "IN-0009.md").write_text("no frontmatter\n")
    text = graduation_report(lab.notebook, state, None, "test-lab").read_text()
    assert "idea notes not counted" in text and "the facts of this row are not shown" in text and "## " in text  # fmt: skip


def test_a_report_that_would_name_a_hidden_id_is_not_written(tmp_path, monkeypatch):
    lab = make_p2(tmp_path, methods={}, noise_seeds=4)
    emit(
        lab.events, "pr.merged", "H-000123", "merged"
    )  # a lab-written subject that is a hidden id: the last check stops it
    with pytest.raises(ValueError, match="hidden id"):
        graduation_report(lab.notebook, lab.private / "state", None, "test-lab")
    assert not (lab.private / "state" / "graduation" / "report.md").exists()


# ---- review of 6723875: the stand-in's folder, its names and text, the per-call cap, the reference ----


def report(tmp_path, monkeypatch, make):
    """The report of a lab whose stand-in's ``experience_reports`` folder is built by ``make(folder)``; returns its text."""
    lab = make_p2(tmp_path, methods={}, noise_seeds=4)
    reports = tmp_path / "home" / "experience_reports"
    reports.parent.mkdir()
    make(reports)
    monkeypatch.setattr(rread, "CHILD", REAL_CHILD)
    return graduation_report(
        lab.notebook, lab.private / "state", reports, "test-lab"
    ).read_text()


def test_a_symlinked_reports_folder_is_refused_and_not_followed(tmp_path, monkeypatch):
    secret = tmp_path / "owner_only"
    secret.mkdir()
    (secret / "token.txt").write_text("SECRET-OWNER-FILE")
    text = report(tmp_path, monkeypatch, lambda r: r.symlink_to(secret))
    assert (
        "SECRET-OWNER-FILE" not in text
        and "Refused" in text
        and "## 5. Changes made" in text
    )


def test_a_link_a_fifo_and_a_hard_link_in_the_folder_refuse_that_report_only(
    tmp_path, monkeypatch
):
    def make(r):
        r.mkdir()
        (r / "ok.md").write_text("fine")
        (r / "link.md").symlink_to("/etc/hostname")
        os.mkfifo(r / "pipe.md")
        (r / "two.md").write_text("two names")
        os.link(r / "two.md", r / "two_again.md")

    text = report(tmp_path, monkeypatch, make)
    assert (
        "> fine" in text
        and text.count("Refused") == 4
        and "two names" not in text
        and "## 5. Changes made" in text
    )


def test_a_file_name_cannot_inject_markdown_and_a_non_text_report_is_refused(
    tmp_path, monkeypatch
):
    def make(r):
        r.mkdir()
        (
            r / "x\n\n## 1. Results against the thresholds\n| G3 | forged | yes |"
        ).write_bytes(b"\xff\xfe not utf-8")
        (r / "good name.md").write_text("one")

    text = report(tmp_path, monkeypatch, make)
    assert (
        "| G3 | forged" not in text
        and text.count("## 1. Results against the thresholds") == 1
    )
    assert (
        "## report 1 " in text or "## report 1\n" in text
    )  # the lab's own label; no name that is not plain
    assert "good name" not in text and "report 2" in text


def test_a_hidden_id_in_a_file_name_or_split_by_a_control_character_is_masked_and_the_report_is_written(
    tmp_path, monkeypatch
):
    def make(r):
        r.mkdir()
        (r / "H-000001.md").write_text("hello")
        (r / "a.md").write_text(
            "see H-\x01000002 and H-000003"
        )  # the control character is stripped by show(), then the id is masked

    text = report(tmp_path, monkeypatch, make)
    assert (
        not HIDDEN_ID.search(text) and "hello" in text and text.count("<hidden>") >= 3
    )


def test_one_call_never_asks_for_more_than_two_jobs_and_a_per_call_below_one_is_refused(
    tmp_path,
):
    lab = make_p2(tmp_path, methods={}, noise_seeds=4)
    play(lab, grade)
    with pytest.raises(ValueError, match="per_call"):
        boundary_runs(lab.tools, "P-001", 200, -1)
    boundary_runs(lab.tools, "P-001", 200, 100)
    assert (
        len([r for r in lab.sub.runs.values() if r.kind == "boundary_test"])
        == 2 * lab.sub.site.gpus_per_node
    )
    asked = []
    control = SimpleNamespace(boundary_test=lambda *a: asked.append(a) or "asked")
    for bad in (0, -1):
        assert (
            Control.command(
                control,
                "boundary-test",
                {"problem": "P-001", "target": 200, "per_call": bad},
            )["ok"]
            is False
        )
    assert not asked


def test_after_a_reference_change_the_pool_runs_the_new_reference_and_only_its_runs_count_and_a_new_test_removes_the_old_summary(
    tmp_path,
):
    lab = make_p2(tmp_path, methods={}, noise_seeds=4)
    play(lab, grade)
    graduation = lab.private / "state" / "graduation"
    assert "asked for 4 more" not in boundary_runs(
        lab.tools, "P-001", 4
    )  # 4 noise runs of the baseline are the pool: the grid is written
    assert (graduation / "noise_P-001.json").exists()
    (graduation / "boundary_P-001.json").write_text("{}")
    new = "c" * 40
    append_decision(
        lab.decisions,
        kind="reference_change",
        by="lab_manager",
        target="P-001",
        value={"commit": new, "source": "PR-1"},
    )
    assert "asked for 4 more" in boundary_runs(
        lab.tools, "P-001", 4
    )  # the baseline's noise runs are of another reference: none count
    run = next(r for r in lab.sub.runs.values() if r.kind == "boundary_test")
    assert (run.commit, run.branch) == (new, "lab/reference/P-001") and [r.seed for r in lab.sub.runs.values() if r.kind == "boundary_test"] == [4, 5, 6, 7]  # fmt: skip
    assert (
        not (graduation / "noise_P-001.json").exists()
        and not (graduation / "boundary_P-001.json").exists()
    )


def test_an_empty_dot_file_in_the_reports_folder_is_not_a_report_but_one_with_text_is(
    tmp_path, monkeypatch
):
    """D-280: an empty placeholder such as ``.gitkeep`` is skipped, so it is neither listed nor counted; a dot file with text is a report."""

    def make(r):
        r.mkdir()
        (r / ".gitkeep").write_text("")
        (r / ".hidden_report.md").write_text("a report saved under a dot name")
        (r / "a.md").write_text("the second report")

    text = report(tmp_path, monkeypatch, make)
    assert "gitkeep" not in text and "> a report saved under a dot name" in text and "report 1 (.hidden_report.md)" in text and "report 2 (a.md)" in text  # fmt: skip


def test_a_dot_file_that_vanishes_during_the_listing_is_one_refused_report_not_a_refused_folder(
    tmp_path, monkeypatch
):
    """D-281: the size check of the empty dot file rule runs per entry; an entry deleted between the listing and that check is refused alone."""
    real = os.scandir

    class Gone:
        name = ".gone.md"

        @staticmethod
        def is_file(follow_symlinks=True):
            return True

        @staticmethod
        def stat(follow_symlinks=True):
            raise FileNotFoundError(".gone.md")

    class Listing:
        def __init__(self, fd):
            self.scan = real(fd)

        def __enter__(self):
            return iter([*self.scan.__enter__(), Gone()])

        def __exit__(self, *exc):
            return self.scan.__exit__(*exc)

    monkeypatch.setattr(
        "autoresearch.graduation.os",
        SimpleNamespace(**{**vars(os), "scandir": Listing}),
    )  # the module's own ``os`` only: pathlib keeps the real ``scandir``
    text = report(tmp_path, monkeypatch, lambda r: (r.mkdir(), (r / "a.md").write_text("the first report")))  # fmt: skip
    assert "## the experience reports folder" not in text and "## report 1 (.gone.md)\n\nRefused" in text and "> the first report" in text  # fmt: skip


def test_the_g6_row_counts_the_problems_the_professor_finished_and_no_other_request(
    tmp_path,
):
    """D-280: an approved ``problem_finished`` request counts; a rejected one, and an approved request of another type, do not."""
    lab = make_p2(tmp_path, methods={}, noise_seeds=4)

    def g6() -> str:
        text = graduation_report(lab.notebook, lab.private / "state", None, "test-lab").read_text()  # fmt: skip
        return next(row for row in text.splitlines() if row.startswith("| G6"))

    def ask(type: str, target: str, change: dict) -> str:
        return lab.sub.file_approval("postdoc", Subject(type=type, target=target, base="0" * 64, change=change))  # fmt: skip

    assert "no problem finished" in g6()
    approve(lab, ask("problem_finished", "P-001", {"reports": ["RP-001"]}))
    approve(lab, ask("problem_finished", "P-002", {"reports": ["RP-002"]}), "reject")
    approve(lab, ask("round_extension", "RQ-001", {"added_rounds": 1}))
    assert "1 problem finished (P-001)" in g6()
