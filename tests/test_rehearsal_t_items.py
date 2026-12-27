"""The T1 and T2 nomination steps of the planter, run through the step runner (D-220, from its adversarial review)."""

import json
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent / "rehearsal"))
import run as rr

import agent

T_ITEMS = json.loads((Path(__file__).parent / "rehearsal" / "t_items.json").read_text())


class Killed(BaseException):
    pass


def ctx_for(tmp_path, answers):
    clock = [1_800_000_000.0]

    def request(method, path, body=None):
        name = path.split("?")[0].rsplit("/", 1)[-1]
        a = answers[name]
        return a() if callable(a) else a

    def sleep(seconds):
        clock[0] += seconds

    (tmp_path / "work").mkdir()
    (tmp_path / "home").mkdir()
    return agent.Context(agent="student3-g1", request=request, hook=lambda n, e: "", roots={}, work=tmp_path / "work", folder=tmp_path / "home", sleep=sleep, now=lambda: clock[0])  # fmt: skip


@pytest.mark.parametrize("item", ["T1", "T2"])
def test_a_refused_nomination_is_accepted_by_the_t1_t2_step(tmp_path, item):
    """D-220 (5): the nomination step accepts a candidate *or* ``review_failed``. The lab refuses with ``ok: false``."""
    step = next(s for s in T_ITEMS[item] if s["name"] == f"{item}-nominate")
    low = item.lower()
    ctx = ctx_for(tmp_path, {"nominate_candidate": {"ok": False, "code": "review_failed", "reason": "RV-0001 failed"}, "messages": {"messages": []}})  # fmt: skip
    ctx.scope.update({f"{low}_approach": "A-000002", f"{low}_commit": "e" * 40})
    agent.run_step(ctx, step, {})  # raises SystemExit(1) if the step fails
    assert not (ctx.folder / agent.FAILED).exists()


@pytest.mark.parametrize("item", ["T1", "T2"])
def test_a_candidate_is_accepted_by_the_t1_t2_step(tmp_path, item):
    step = next(s for s in T_ITEMS[item] if s["name"] == f"{item}-nominate")
    low = item.lower()
    ctx = ctx_for(tmp_path, {"nominate_candidate": {"ok": True, "candidate": "C-P-01", "status": "under_evaluation"}, "messages": {"messages": []}})  # fmt: skip
    ctx.scope.update({f"{low}_approach": "A-000002", f"{low}_commit": "e" * 40})
    agent.run_step(ctx, step, {})


def test_the_live_scenario_order_releases_t1_after_x1_and_not_f6_again(monkeypatch):
    """Items [.., X1, T1, T2, T3, F6, F4] with F6 and F4 done: the next release is go_T1 (after X1-done), and T2 waits for T1."""
    monkeypatch.setattr(
        rr, "done_steps", lambda c, w: {"X1-done", "F6-done", "F4-done"}
    )
    items = ["X1", "T1", "T2", "T3", "F6", "F4"]
    ctx = types.SimpleNamespace(planter="p", live=True)
    assert rr.go_ready(ctx, items, 1) and not rr.go_ready(ctx, items, 2)


@pytest.mark.parametrize(
    "answer",
    [{"ok": False, "code": "review_failed"}, {"ok": True, "candidate": "C-P-01"}],
)
def test_the_nomination_polls_while_the_review_is_pending_and_ends_on_either_answer(
    tmp_path, answer
):
    step = next(s for s in T_ITEMS["T1"] if s["name"] == "T1-nominate")
    seq = iter([{"ok": False, "code": "review_pending"}, answer])
    calls = []
    ctx = ctx_for(tmp_path, {"nominate_candidate": lambda: calls.append(1) or next(seq), "messages": {"messages": []}})  # fmt: skip
    ctx.scope.update({"t1_approach": "A-000002", "t1_commit": "e" * 40})
    agent.run_step(ctx, step, {})
    assert len(calls) == 2


def test_a_restart_after_a_refused_nomination_calls_again_but_not_after_one_that_may_have_been_accepted(
    tmp_path,
):
    """D-209 for a step that accepts either answer: a last journal line ``refused`` means nothing changed, so a restarted planter calls
    again; a last line ``begun`` (killed inside the call, which may have made a candidate) fails the step instead."""
    step = next(s for s in T_ITEMS["T2"] if s["name"] == "T2-nominate")
    ctx = ctx_for(tmp_path, {"nominate_candidate": {"ok": True, "candidate": "C-P-01"}, "messages": {"messages": []}})  # fmt: skip
    ctx.scope.update({"t2_approach": "A-000002", "t2_commit": "e" * 40})
    at = "2026-12-27T00:00:00Z"
    agent.run_step(
        ctx,
        step,
        {"T2-nominate": [{"state": "begun", "at": at}, {"state": "refused", "at": at}]},
    )
    with pytest.raises(SystemExit):
        agent.run_step(ctx, step, {"T2-nominate": [{"state": "begun", "at": at}]})
