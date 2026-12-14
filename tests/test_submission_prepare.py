"""Tests of gate 3 outside the lab's lock (item 14, issue ``fetch_holds_the_lab_lock``): ``prepare_submit`` checks gates 1 and 2 and bundles the branch; ``submit_trial`` checks again and imports under the lock."""

from __future__ import annotations

import asyncio

import pytest
from autoresearch.git_fetch import FetchRefused
from autoresearch.lab_tools import Refusal, make_handler

from helpers import make_agent, make_submission, submit

BODY = {"template": "poisson", "seeds": [0], "approach": "A-001"}


def lab_with_bundle(tmp_path, **kwargs):
    """A lab whose bundle step writes a file and records its call, and whose import records the bundle it was given."""
    calls = {"bundle": [], "fetch": [], "lock": []}
    lock = asyncio.Lock()

    def bundle(agent, approach):
        calls["bundle"].append((agent.lab_id, approach.id))
        calls["lock"].append(("bundle", lock.locked()))
        path = tmp_path / f"{len(calls['bundle'])}.bundle"
        path.write_text("bundle")
        return path

    def fetch(agent, approach, made):
        calls["fetch"].append((approach.id, made))
        calls["lock"].append(("fetch", lock.locked()))
        return "e" * 40

    lab = make_submission(tmp_path / "lab", fetch=fetch, bundle=bundle, **kwargs)
    return lab, calls, lock


def post(lab, lock, agent, body=BODY, **kwargs):
    handler = make_handler(lab.sub.tools(), phase=1, lock=lock, **kwargs)
    return asyncio.run(handler(agent, "POST", "/lab/v1/tools/submit_trial", body))


def test_the_bundle_is_made_outside_the_lock_the_import_runs_inside_it_and_the_bundle_is_gone_after(
    tmp_path,
):
    lab, calls, lock = lab_with_bundle(tmp_path)
    status, answer = post(lab, lock, lab.agent)
    assert status == 200 and answer["ok"] and len(answer["trials"]) == 1
    assert calls["lock"] == [("bundle", False), ("fetch", True)]
    [(approach, made)] = calls["fetch"]
    assert approach == "A-001" and made == tmp_path / "1.bundle" and not made.exists()


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({**BODY, "approach": "A-009"}, "not_found"),  # gate 1
        ({**BODY, "template": "nope"}, "invalid"),  # gate 2
        ({**BODY, "seeds": [0, 0]}, "invalid"),
    ],
)
def test_a_call_that_fails_gate_1_or_2_never_starts_the_bundle_container(
    tmp_path, body, code
):
    lab, calls, lock = lab_with_bundle(tmp_path)
    _status, answer = post(lab, lock, lab.agent, body)
    assert (
        (answer["ok"], answer["code"]) == (False, code)
        and calls["bundle"] == []
        and calls["fetch"] == []
    )


def test_a_student_cannot_bundle_a_peers_approach(tmp_path):
    lab, calls, lock = lab_with_bundle(tmp_path)
    answer = post(lab, lock, make_agent("student2-g1"))[1]
    assert answer["code"] == "not_found" and calls["bundle"] == []


def test_a_refused_bundle_is_a_fetch_refused_with_its_attack_flag_and_makes_nothing(
    tmp_path,
):
    lab, _calls, lock = lab_with_bundle(tmp_path)

    def refuse(agent, approach):
        raise FetchRefused("a .the_lab entry", attack=True)

    lab.sub.bundle = refuse
    seen = []
    _status, answer = post(
        lab, lock, lab.agent, on_refusal=lambda *args: seen.append(args)
    )
    assert (answer["ok"], answer["code"]) == (
        False,
        "fetch_refused",
    ) and lab.sub.runs == {}
    assert seen == [
        ("student1-g1", "fetch_attack", "a .the_lab entry")
    ]  # logged as an attack, not as a plain refusal


def test_the_bundle_is_removed_when_the_call_is_refused_after_it_was_made(tmp_path):
    lab, calls, lock = lab_with_bundle(tmp_path)
    lab.agent_states["student1-g1"] = (
        "paused"  # gate 4, after the bundle step and the import
    )
    answer = post(lab, lock, lab.agent)[1]
    assert (
        answer["code"] == "paused"
        and not (tmp_path / "1.bundle").exists()
        and len(calls["fetch"]) == 1
    )


def test_the_bundle_is_removed_when_the_import_itself_refuses(tmp_path):
    lab, _calls, lock = lab_with_bundle(tmp_path)

    def refuse_import(agent, approach, made):
        raise FetchRefused("protected file changed")

    lab.sub.fetch = refuse_import
    answer = post(lab, lock, lab.agent)[1]
    assert answer["code"] == "fetch_refused" and not (tmp_path / "1.bundle").exists()


def test_what_changed_while_the_bundle_was_made_is_caught_under_the_lock(tmp_path):
    # Between prepare_submit and submit_trial the approach can change; gates 1 and 2 run again in the lock.
    lab, calls, _lock = lab_with_bundle(tmp_path)
    from autoresearch.submission import SubmitTrial

    arguments = SubmitTrial(**BODY)
    made = lab.sub.prepare_submit(lab.agent, arguments)
    assert made is not None and made.exists()
    with pytest.raises(Refusal) as caught:
        lab.sub.submit_trial(
            lab.agent, SubmitTrial(**{**BODY, "approach": "A-009"}), made
        )
    assert (
        caught.value.code == "not_found" and not made.exists() and calls["fetch"] == []
    )


def test_two_calls_of_one_agent_bundle_separately(tmp_path):
    lab, calls, lock = lab_with_bundle(tmp_path)
    post(lab, lock, lab.agent)
    post(lab, lock, lab.agent, {**BODY, "seeds": [1]})
    assert len({m for _, m in calls["fetch"]}) == 2 and len(calls["bundle"]) == 2


def test_with_no_bundle_function_the_import_gets_none(tmp_path):
    calls = []
    lab = make_submission(
        tmp_path, fetch=lambda agent, approach, made: calls.append(made) or "e" * 40
    )
    submit(lab)
    assert calls == [None]  # the unit tests of the gates call submit_trial directly


def test_a_bundle_whose_caller_went_away_is_removed_when_its_container_step_ends(
    tmp_path,
):
    import threading

    started, release = threading.Event(), threading.Event()
    lab, calls, lock = lab_with_bundle(tmp_path)
    original = lab.sub.bundle

    def slow(agent, approach):
        made = original(agent, approach)
        started.set()
        assert release.wait(20)
        return made

    lab.sub.bundle = slow
    handler = make_handler(lab.sub.tools(), phase=1, lock=lock)

    async def scenario():
        task = asyncio.create_task(
            handler(lab.agent, "POST", "/lab/v1/tools/submit_trial", BODY)
        )
        await asyncio.to_thread(started.wait, 20)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        release.set()
        for _ in range(200):
            if not (tmp_path / "1.bundle").exists():
                return
            await asyncio.sleep(0.05)

    asyncio.run(scenario())
    assert not (tmp_path / "1.bundle").exists() and calls["fetch"] == []
