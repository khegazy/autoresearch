"""Adversarial review of package 14 (lab tools): each test here was written to fail on the reviewed code (HEAD 6e6d658).

Each test names the finding it pins down. The harness is ``helpers.make_phase1``: the real handler, the
real ``Submission``, ``TrialTools``, ``LabView`` and ``FlowTools`` over a recording the_lab.api.
"""

from __future__ import annotations

import httpx
import pytest
from autoresearch.pings import emit
from autoresearch.records import (
    ApprovalRequest,
    Digest,
    RunResult,
    append_decision,
    read_decisions,
    read_state_json,
    write_record,
)
from autoresearch.submission import SubmitTrial

from helpers import PROXY_AGENTS, init_project, make_phase1, write_case_set

POSTDOC = PROXY_AGENTS["postdoc"]
NOW = "2026-12-14T10:00:00Z"


def submit(lab, seeds=(0,)):
    return [t["id"] for t in lab.sub.submit_trial(lab.agent, SubmitTrial(template="poisson", seeds=list(seeds), approach="A-001"))["trials"]]  # fmt: skip


def hidden(lab):
    return [t for t in lab.sub.runs if t.startswith("H-")]


def nominate_directly(lab):
    write_case_set(lab)
    return lab.tools.nominate_candidate(
        lab.agent, lab.parse("nominate_candidate", approach="A-001", commit="e" * 40)
    )


def fail_on_create(monkeypatch, nth: int) -> None:
    """Make the ``nth`` call of ``create_run`` (one per hidden seed) raise, as a full disk would."""
    import autoresearch.submission as submission

    real, calls = submission.create_run, []

    def flaky(*args, **kwargs):
        calls.append(1)
        if len(calls) == nth:
            raise OSError("disk full")
        return real(*args, **kwargs)

    monkeypatch.setattr(submission, "create_run", flaky)


# -------------------------------------------------- finding 1: a part-made arm is left behind


def test_a_nomination_that_fails_inside_an_arm_cancels_every_hidden_run_it_made(
    tmp_path, monkeypatch
):
    """k = 4 seeds per arm, one batch per arm: the 6th create is the second seed of the second arm.

    ``nominate_candidate`` cancels only the arms ``add_batch`` returned, so the first seed of the
    second arm stays ``pending``, tagged to the released candidate, and the next promote approves it:
    a hidden run with no candidate is sent to Slurm and charged to the pool.
    """
    lab = make_phase1(tmp_path, problem={"baseline_commit": "f" * 40})
    submit(lab)
    fail_on_create(monkeypatch, 6)
    with pytest.raises(OSError):
        nominate_directly(lab)
    monkeypatch.undo()
    assert len(hidden(lab)) == 5
    assert {lab.sub.state(t) for t in hidden(lab)} == {"cancelled"}, {
        t: lab.sub.state(t) for t in hidden(lab)
    }
    lab.sub.promote()
    assert not [t for t in hidden(lab) if lab.sub.state(t) == "approved"]


def test_a_nomination_that_fails_inside_an_arm_does_not_wedge_the_next_one(
    tmp_path, monkeypatch
):
    """The orphaned pending run counts as "in a job" for :meth:`Submission.reserve`, so the retried
    nomination (same candidate id, since no record was written) raises ``ValueError`` for ever."""
    lab = make_phase1(tmp_path, problem={"baseline_commit": "f" * 40})
    submit(lab)
    fail_on_create(monkeypatch, 6)
    with pytest.raises(OSError):
        nominate_directly(lab)
    monkeypatch.undo()
    got = nominate_directly(lab)
    assert got["candidate"] == "C-P-001-01" and got["status"] == "under_evaluation"


# ---------------------------------- finding 2: a crash after the arms exist wedges the problem


def test_a_failure_between_the_arms_and_the_candidate_record_does_not_wedge_the_problem(
    tmp_path, monkeypatch
):
    """The candidate id is ``len(candidate records) + 1``; if the record is not written after both arms
    were made (a crash, a full disk), the reservation stays open and every later nomination on the
    problem asks to reserve the same id again and raises ``ValueError``."""
    import autoresearch.trial_tools as trial_tools

    lab = make_phase1(tmp_path, problem={"baseline_commit": "f" * 40})
    submit(lab)
    real = trial_tools.write_state_json

    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(trial_tools, "write_state_json", broken)
    with pytest.raises(OSError):
        nominate_directly(lab)
    monkeypatch.setattr(trial_tools, "write_state_json", real)
    got = nominate_directly(lab)
    assert got["status"] == "under_evaluation"


# ---------------------------------- finding 3: an approved allocation overfills the pool


def approve(lab, ar):
    found = read_state_json(
        lab.private / "state" / "approvals" / f"{ar}.json", ApprovalRequest
    )
    append_decision(lab.decisions, kind="approval", by="professor", target=ar, value="approve", request_sha256=found.sha256)  # fmt: skip


def test_an_approved_allocation_is_not_applied_when_the_shares_no_longer_fit_the_pool(
    tmp_path,
):
    """``allocate_budget`` checks the pool when it files the request; ``apply_approved`` checks only the
    problem record's hash, which allocations do not change. Shares made in between overfill the pool."""
    lab = make_phase1(
        tmp_path,
        problem={"pool": {"node_hours_milli": 30000, "trials": 2000, "days": 7}},
    )
    assert lab.call(POSTDOC, "allocate_budget", problem="P-001", student="student2-g1", node_hours=9, trials=4)["approval"] == "AR-0001"  # fmt: skip
    for student in ("student3-g1", "student4-g1", "student5-g1"):
        assert lab.call(POSTDOC, "allocate_budget", problem="P-001", student=student, node_hours=8, trials=4)["ok"]  # fmt: skip
    approve(lab, "AR-0001")
    lab.flow.step()
    shares = lab.sub.allocations("P-001")
    total = sum(v["node_hours_milli"] for v in shares.values())
    assert total <= 30000, shares


# ---------------------------------- finding 4: digest commentary placeholders carry any digits


def digest(lab, ident="D-2026-12-14"):
    write_record(
        lab.notebook,
        Digest(
            id=ident,
            originator="lab_manager",
            created_at=NOW,
            period={"start": NOW, "end": NOW},
            facts={},
        ),
        "x",
    )


@pytest.mark.parametrize(
    "text", ["the error fell to {{x:0_93}}", "{{T-000001:93}} better", "{{93:12}}"]
)
def test_commentary_placeholders_cannot_carry_a_typed_number(tmp_path, text):
    """``typed_digits`` cuts every ``{{id:metric}}`` out before it looks for digits, and nothing resolves
    the placeholders of a commentary, so any number survives inside braces."""
    lab = make_phase1(tmp_path)
    digest(lab)
    got = lab.call(POSTDOC, "write_digest_commentary", digest="D-2026-12-14", text=text)
    assert got["ok"] is False, got


# ------------------------------- finding 5: the tool's mention check fails open on a server error


def test_a_tool_message_is_refused_when_the_humans_list_cannot_be_read(tmp_path):
    """The proxy's own check fails closed (``rule_check_failed``) when ``/humans`` errors;
    ``Messenger.check`` reads ``.json()`` of a 500 and finds no humans, so the mention goes out."""
    lab = make_phase1(tmp_path)
    lab.api.humans.append({"name": "Prof-Name"})

    def route(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/humans":
            return httpx.Response(500, json={"detail": "down"})
        return lab.api._route(request)

    lab.flow.messenger.client = httpx.Client(
        transport=httpx.MockTransport(route), base_url="http://thelab"
    )
    got = lab.call(
        lab.agent,
        "request_postdoc",
        reason="blocked",
        problem="P-001",
        fields={"attempts": ["lr 1e-3", "lr 1e-4"], "searched": "board"},
        text="ask @prof-name",
    )
    assert got["ok"] is False and lab.posts == [], (got, lab.posts)


# ----------------------------------- finding 6: one returned report may be revised many times


def report_args(lab, **change):
    [trial] = submit(lab)
    return {
        "problem": "P-001", "approach": "A-001", "stage": "screen", "proposed_verdict": "good", "claim": "it works",
        "trial_ids": [trial], "tables": {}, "summary": "short", **change,
    }  # fmt: skip


def test_a_returned_report_is_revised_once_while_the_revision_waits(tmp_path):
    """With ``revises`` set, ``submit_report`` skips the ``duplicate_open`` check, so a student may file
    any number of revisions of one returned report, each a new report and a new request to the postdoc."""
    lab = make_phase1(tmp_path)
    assert lab.call(lab.agent, "submit_report", **report_args(lab))["ok"]
    lab.call(POSTDOC, "record_verdict", report="RP-001", accept=False, reason="redo")
    assert lab.call(lab.agent, "submit_report", **report_args(lab, revises="RP-001"))[
        "ok"
    ]
    second = lab.call(lab.agent, "submit_report", **report_args(lab, revises="RP-001"))
    assert second["ok"] is False and second["code"] == "duplicate_open", second


# --------------------- finding 7: a report the professor settled lets the student stop for ever


@pytest.mark.parametrize(
    ("mark", "stage", "decision"),
    [
        ("approved_by_professor", "screen", "block"),
        ("sent_back_by_professor", "screen", "block"),
        ("rejected_by_professor", "screen", "note"),
        ("approved_by_professor", "close", "note"),
    ],
)
def test_a_report_the_professor_has_settled_does_not_let_the_student_stop(
    tmp_path, mark, stage, decision
):
    """Spec Sec. 5.4: a student may stop while "its report is submitted". Once the professor has settled a
    report, the student has work again (sent back, or approved and the approach goes on) and is blocked.
    A rejected report or an approved closing report ends the approach: the student is blocked until it
    writes the handoff note (D-050, D-283), and may stop once it has (the lab then replaces it)."""
    lab = make_phase1(tmp_path)
    lab.write_report("RP-001", stage=stage)
    append_decision(lab.decisions, kind="mark", by="postdoc", target="RP-001", value="accepted_by_postdoc", verdict="good", record_sha256="b" * 64)  # fmt: skip
    append_decision(lab.decisions, kind="mark", by="professor", target="RP-001", value=mark, record_sha256="b" * 64, **({} if mark == "approved_by_professor" else {"reason": "no"}))  # fmt: skip
    status, body = lab.route(lab.agent, "GET", "/lab/v1/hooks/stop")
    assert status == 200 and body["decision"] == "block", body
    if decision == "note":
        assert body["reason"] == "Write the handoff note for A-001: call write_handoff."
        marker = (
            lab.sub.state_dir / "agents" / lab.agent.lab_id / "handoff"
        )  # what write_handoff leaves
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text("problems/P-001/handoff.md")
        assert (
            lab.route(lab.agent, "GET", "/lab/v1/hooks/stop")[1]["decision"] == "allow"
        )


# ---------------- finding 8: a hidden run with a near-zero measured charge changes the pool count


def test_a_hidden_run_that_cost_nothing_still_counts_at_its_reserved_size(tmp_path):
    """R-VIEW: agent-visible counters charge each hidden run at its reserved size. ``spent(agent_view=True)``
    swaps in the reserved size only when the measured charge is above zero, so a hidden seed that died
    at once (sacct charge 0) drops out of the student's pool counters: a per-run signal."""
    lab = make_phase1(tmp_path, problem={"baseline_commit": "f" * 40})
    submit(lab)
    write_case_set(lab)
    lab.call(lab.agent, "nominate_candidate", approach="A-001", commit="e" * 40)
    before = lab.sub.spent(kinds={"agent", "full_eval"}, problem="P-001", agent_view=True)  # fmt: skip
    t = hidden(lab)[0]
    lab.sub.results[t] = RunResult(server="hidden", started_at=NOW, charge_node_hours=0.0, charge_source="sacct")  # fmt: skip
    lab.sub.last[t] = {**lab.sub.last[t], "state": "failed"}
    after = lab.sub.spent(kinds={"agent", "full_eval"}, problem="P-001", agent_view=True)  # fmt: skip
    assert after == before


# -------------------------- finding 9: a made-up lab id carries a number through a table cell


def test_a_table_cell_may_not_hide_a_number_in_an_id_that_names_nothing(tmp_path):
    """``typed_digits`` lets any string shaped like a lab id through, whether or not it names a record,
    so ``T-000093`` (no such trial) carries the number 93 into a report table."""
    lab = make_phase1(tmp_path)
    got = lab.call(
        lab.agent,
        "submit_report",
        **report_args(lab, tables={"main": {"rel_l2": "T-000093"}}),
    )
    assert got["ok"] is False, got


# --------------------------------- finding 10: post_tool text can pass 8 KiB with non-ASCII text


def test_the_post_tool_text_stays_within_8_kib_for_non_ascii_summaries(tmp_path):
    """``LabView.post_tool`` compares ``len(line)`` (characters) with a byte budget, so 2-byte
    (CJK) characters push the text past the 8 KiB cap of spec Sec. 5.4."""
    lab = make_phase1(tmp_path)
    for n in range(1, 41):
        emit(lab.sub.events, "alert.raised", f"AL-{n:04d}", "中" * 200)
    status, body = lab.route(lab.agent, "GET", "/lab/v1/hooks/post_tool")
    assert status == 200 and len(body["text"].encode()) <= 8192, len(
        body["text"].encode()
    )


# ----------------------------- design concerns: replay, stale requests, per-problem allocations


def test_the_step_cancels_the_arms_of_a_nomination_that_never_got_its_record(tmp_path):
    """A crash (not an exception) between the arms and the candidate record leaves an open reservation and
    pending hidden runs with no record; the next step releases the reservation and cancels them."""
    lab = make_phase1(tmp_path, problem={"baseline_commit": "f" * 40})
    submit(lab)
    nominate_directly(lab)
    (lab.sub.state_dir / "candidates" / "P-001" / "C-P-001-01.json").unlink()
    lab.tools.step()
    assert {lab.sub.state(t) for t in hidden(lab)} == {"cancelled"}
    assert nominate_directly(lab)["candidate"] == "C-P-001-01"


def test_an_approval_whose_request_changed_after_the_decision_is_marked_stale(tmp_path):
    """The request file no longer matches the hash the professor approved: the lab says so in the log."""
    lab = make_phase1(
        tmp_path,
        problem={"pool": {"node_hours_milli": 30000, "trials": 2000, "days": 7}},
    )
    assert lab.call(POSTDOC, "allocate_budget", problem="P-001", student="student2-g1", node_hours=9, trials=4)["approval"] == "AR-0001"  # fmt: skip
    path = lab.private / "state" / "approvals" / "AR-0001.json"
    request = read_state_json(path, ApprovalRequest)
    append_decision(lab.decisions, kind="approval", by="professor", target="AR-0001", value="approve", request_sha256="c" * 64)  # fmt: skip
    lab.flow.step()
    [entry] = [d for d in read_decisions(lab.decisions.path) if d.value == "stale"]
    assert entry.target == "AR-0001" and entry.request_sha256 == request.sha256
    assert "student2-g1" not in lab.sub.allocations("P-001")


def test_a_student_may_have_large_allocations_open_on_two_problems(tmp_path):
    """The duplicate key of ``ask_approval`` includes the problem of an allocation."""
    lab = make_phase1(
        tmp_path,
        problem={"pool": {"node_hours_milli": 30000, "trials": 2000, "days": 7}},
    )
    init_project(lab, {"a.txt": "x"})
    made = lab.call(POSTDOC, "write_problem_statement", question="q", success_test="s", baseline="b", site=lab.sub.site.site, body="b")  # fmt: skip
    assert made["ok"], made
    first = lab.call(POSTDOC, "allocate_budget", problem="P-001", student="student2-g1", node_hours=9, trials=4)  # fmt: skip
    again = lab.call(POSTDOC, "allocate_budget", problem="P-001", student="student2-g1", node_hours=9, trials=4)  # fmt: skip
    other = lab.call(POSTDOC, "allocate_budget", problem="P-002", student="student2-g1", node_hours=9, trials=4)  # fmt: skip
    assert first["ok"] and again["code"] == "duplicate_open", (first, again)
    assert other["ok"], other
