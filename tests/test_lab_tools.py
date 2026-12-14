"""Tests of the tool transport (``autoresearch.lab_tools``): list, call, roles, phases, refusals and serialization (spec Sec. 5.1)."""

from __future__ import annotations

import asyncio

import pytest
from autoresearch.lab_tools import CODES, Refusal, Tool, make_handler
from autoresearch.records import Strict

from helpers import make_agent


class Echo(Strict):
    text: str


def say(agent, arguments):
    """Say it back."""
    return {"said": arguments.text, "by": agent.lab_id}


def make(tools=None, phase=1, **kwargs):
    lock = asyncio.Lock()
    tools = tools or [
        Tool("say", frozenset({"student"}), 1, Echo, say),
        Tool("later", frozenset({"student", "postdoc"}), 2, Echo, say),
    ]
    return make_handler(tools, phase=phase, lock=lock, **kwargs)


def call(handler, agent, method, path, body=None):
    return asyncio.run(handler(agent, method, path, body))


STUDENT = make_agent("student1-g1")


def test_the_list_holds_the_callers_roles_tools_of_the_labs_phase_with_their_schemas():
    status, body = call(make(), STUDENT, "GET", "/lab/v1/tools")
    assert status == 200 and [t["name"] for t in body["tools"]] == ["say"]
    assert (
        body["tools"][0]["input_schema"]["required"] == ["text"]
        and body["tools"][0]["description"] == "Say it back."
    )
    assert [
        t["name"]
        for t in call(make(phase=2), STUDENT, "GET", "/lab/v1/tools")[1]["tools"]
    ] == ["say", "later"]
    assert (
        call(make(), make_agent("postdoc", "postdoc"), "GET", "/lab/v1/tools")[1][
            "tools"
        ]
        == []
    )


def test_a_call_returns_ok_and_the_tools_fields():
    assert call(make(), STUDENT, "POST", "/lab/v1/tools/say", {"text": "hi"}) == (
        200,
        {"ok": True, "said": "hi", "by": "student1-g1"},
    )


@pytest.mark.parametrize(
    ("agent", "name", "body", "code"),
    [
        (make_agent("postdoc", "postdoc"), "say", {"text": "x"}, "role"),
        (STUDENT, "later", {"text": "x"}, "not_offered"),
        (STUDENT, "say", {"text": "x", "extra": 1}, "invalid"),
        (STUDENT, "say", {}, "invalid"),
        (STUDENT, "say", None, "invalid"),
    ],
)
def test_a_refusal_is_an_ordinary_result_with_a_code_from_the_spec(
    agent, name, body, code
):
    status, result = call(make(), agent, "POST", f"/lab/v1/tools/{name}", body)
    assert (
        status == 200
        and result["ok"] is False
        and result["code"] == code
        and result["code"] in CODES
    )
    assert isinstance(result["reason"], str) and result["retry_after"] is None


def test_the_role_is_checked_before_the_phase_and_the_phase_before_the_arguments():
    handler = make()
    assert (
        call(
            handler,
            make_agent("skeptic-RP-001", "skeptic"),
            "POST",
            "/lab/v1/tools/later",
            {},
        )[1]["code"]
        == "role"
    )
    assert (
        call(handler, STUDENT, "POST", "/lab/v1/tools/later", {})[1]["code"]
        == "not_offered"
    )


def test_a_tools_refusal_reaches_the_policy_counter_and_an_attack_is_named_as_one():
    seen = []

    def run(agent, arguments):
        raise Refusal(
            "fetch_refused",
            "a .the_lab entry",
            retry_after="2026-12-14T10:00:00Z",
            attack=arguments.text == "attack",
        )

    handler = make(
        [Tool("t", frozenset({"student"}), 1, Echo, run)],
        on_refusal=lambda *args: seen.append(args),
    )
    result = call(handler, STUDENT, "POST", "/lab/v1/tools/t", {"text": "attack"})[1]
    call(handler, STUDENT, "POST", "/lab/v1/tools/t", {"text": "plain"})
    call(
        handler,
        make_agent("postdoc", "postdoc"),
        "POST",
        "/lab/v1/tools/t",
        {"text": "x"},
    )
    assert result["retry_after"] == "2026-12-14T10:00:00Z"
    assert [(a, r) for a, r, _ in seen] == [
        ("student1-g1", "fetch_attack"),
        ("student1-g1", "fetch_refused"),
        ("postdoc", "role"),
    ]


def test_a_refusal_with_a_code_outside_the_spec_is_a_programming_error():
    with pytest.raises(ValueError, match=r"Section 5\.1"):
        Refusal("because", "x")


def test_an_unexpected_error_is_a_500_that_tells_the_agent_nothing_of_it():
    def run(agent, arguments):
        raise RuntimeError("secret /path/detail")

    status, body = call(
        make([Tool("t", frozenset({"student"}), 1, Echo, run)]),
        STUDENT,
        "POST",
        "/lab/v1/tools/t",
        {"text": "x"},
    )
    assert status == 500 and "secret" not in str(body)


def test_unknown_routes_wrong_methods_and_duplicate_tool_names_are_refused():
    handler = make()
    assert call(handler, STUDENT, "POST", "/lab/v1/tools/nope", {})[0] == 404
    assert call(handler, STUDENT, "GET", "/lab/v1/tools/say")[0] == 405
    assert call(handler, STUDENT, "POST", "/lab/v1/other")[0] == 404
    with pytest.raises(ValueError, match="same name"):
        make(
            [Tool("a", frozenset(), 1, Echo, say), Tool("a", frozenset(), 1, Echo, say)]
        )


def test_hooks_are_get_routes_and_calls_run_one_at_a_time():
    order = []

    def slow(agent, arguments):
        order.append("start " + arguments.text)
        import time

        time.sleep(0.05)
        order.append("end " + arguments.text)
        return {}

    async def hook(agent):
        return {"text": "hello"}

    handler = make(
        [Tool("t", frozenset({"student"}), 1, Echo, slow)],
        hooks={"/lab/v1/hooks/session_start": hook},
    )
    assert call(handler, STUDENT, "GET", "/lab/v1/hooks/session_start") == (
        200,
        {"text": "hello"},
    )
    assert call(handler, STUDENT, "POST", "/lab/v1/hooks/session_start")[0] == 405

    async def both():
        await asyncio.gather(
            *(handler(STUDENT, "POST", "/lab/v1/tools/t", {"text": x}) for x in "ab")
        )

    asyncio.run(both())
    assert order in (
        ["start a", "end a", "start b", "end b"],
        ["start b", "end b", "start a", "end a"],
    )


def test_a_cancelled_call_holds_the_lock_until_its_worker_thread_has_returned():
    # Review of package 9b: a caller that goes away (a proxy shutdown cancels its request) must
    # not let a second writer in while the first tool still runs in its thread.
    import threading

    first_in, release, overlap = threading.Event(), threading.Event(), []

    def slow(agent, arguments):
        first_in.set()
        release.wait(timeout=30)
        return {}

    def quick(agent, arguments):
        overlap.append(
            not release.is_set()
        )  # True: it ran while `slow` was still running
        return {}

    handler = make(
        [
            Tool("slow", frozenset({"student"}), 1, Echo, slow),
            Tool("quick", frozenset({"student"}), 1, Echo, quick),
        ]
    )

    async def scenario():
        first = asyncio.create_task(
            handler(STUDENT, "POST", "/lab/v1/tools/slow", {"text": "a"})
        )
        await asyncio.to_thread(first_in.wait, 30)
        first.cancel()
        second = asyncio.create_task(
            handler(STUDENT, "POST", "/lab/v1/tools/quick", {"text": "b"})
        )
        await asyncio.wait([second], timeout=0.5)  # time for a wrong overlap to show
        release.set()
        await second
        with pytest.raises(asyncio.CancelledError):
            await first

    asyncio.run(scenario())
    assert overlap == [False]


def test_a_post_hook_takes_the_body_and_only_the_post_method():
    seen = []

    async def ack(agent, body):
        seen.append((agent.lab_id, body))
        return {"ok": True}

    handler = make(posts={"/lab/v1/hooks/post_tool/ack": ack})
    assert call(
        handler, STUDENT, "POST", "/lab/v1/hooks/post_tool/ack", {"delivery_id": 3}
    ) == (200, {"ok": True})
    assert seen == [("student1-g1", {"delivery_id": 3})]
    assert call(handler, STUDENT, "GET", "/lab/v1/hooks/post_tool/ack")[0] == 405


def test_the_refusal_callback_runs_in_a_worker_thread_not_in_the_event_loop():
    # The refusal monitor writes the journal and may pause an agent (a podman call): the loop must not wait for it.
    import threading

    seen = []
    handler = make(
        on_refusal=lambda *report: seen.append(
            (threading.current_thread() is threading.main_thread(), report)
        )
    )
    assert (
        call(
            handler,
            make_agent("postdoc", "postdoc"),
            "POST",
            "/lab/v1/tools/say",
            {"text": "x"},
        )[1]["code"]
        == "role"
    )
    assert seen == [
        (False, ("postdoc", "role", "say is not a tool of the role postdoc"))
    ]


def test_a_tool_that_takes_no_arguments_refuses_any():
    from autoresearch.lab_tools import NoArguments

    handler = make(
        [
            Tool(
                "none",
                frozenset({"student"}),
                1,
                NoArguments,
                lambda agent, arguments: {"n": 1},
            )
        ]
    )
    assert call(handler, STUDENT, "POST", "/lab/v1/tools/none", {}) == (
        200,
        {"ok": True, "n": 1},
    )
    assert (
        call(handler, STUDENT, "POST", "/lab/v1/tools/none", {"x": 1})[1]["code"]
        == "invalid"
    )
