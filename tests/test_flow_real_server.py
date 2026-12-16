"""The tools that post messages, against the pinned, patched the_lab.api (package 14; marker ``the_lab_api``).

``test_flow_tools.py`` checks what the tools post against a recording stand-in. Here the same
posts go to the real server, to check what only it can say: the thread is private to the two agents,
a post carries the sender's identity, and a reply lands in the same thread.
"""

from __future__ import annotations

import pytest
from autoresearch.proxy import Agent

from helpers import BIG_BUDGET, THE_LAB_PYTHON, make_phase1

pytestmark = [
    pytest.mark.the_lab_api,
    pytest.mark.skipif(
        not THE_LAB_PYTHON.exists(),
        reason="needs the patched the_lab.api (scripts/install_the_lab_api.sh)",
    ),
]
BLOCKED = {"attempts": ["lr 1e-3", "lr 1e-4"], "searched": "board and student2"}


@pytest.fixture
def real(lab, api, tmp_path):
    """A phase 1 lab whose tools post to the real server; ``ids`` maps lab ids to the server's, ``agents`` are the callers with those ids."""
    ids = {name: api.post("/api/v1/agents/register", json={"role": role}).json()["agent_id"] for name, role in (("student1-g1", "student"), ("student2-g1", "student"), ("postdoc", "postdoc"), ("lab_manager", "postdoc"))}  # fmt: skip
    built = make_phase1(tmp_path / "lab", lab_changes={"budget": BIG_BUDGET})
    built.flow.messenger.client, built.flow.messenger.api_id = api, ids.__getitem__
    built.api_client, built.ids = api, ids
    built.agents = {
        name: Agent(
            name, "postdoc" if name == "postdoc" else "student", "a" * 64, ids[name]
        )
        for name in ids
        if name != "lab_manager"
    }
    return built


def thread(real, number, as_agent):
    """The thread as the server shows it to an agent: ``(status, body)``."""
    reply = real.api_client.get(
        f"/api/v1/threads/{number}", headers={"X-Agent-Id": real.ids[as_agent]}
    )
    return reply.status_code, reply.json()


def test_a_request_opens_a_private_thread_between_the_student_and_the_postdoc(real):
    student = real.agents["student1-g1"]
    got = real.call(
        student,
        "request_postdoc",
        reason="blocked",
        problem="P-001",
        fields=BLOCKED,
        text="please help with the loss",
    )
    assert got["ok"], got
    [number] = real.flow.lab_threads()
    status, body = thread(real, number, "student1-g1")
    assert (
        status == 200
        and body["visibility"] == "private"
        and body["created_by"] == real.ids["student1-g1"]
    )
    assert {m["agent_id"] for m in body["members"]} == {
        real.ids["student1-g1"],
        real.ids["postdoc"],
    }
    assert thread(real, number, "postdoc")[0] == 200
    assert thread(real, number, "student2-g1")[0] in (403, 404)  # a peer cannot read it
    [message] = body["messages"]
    assert (message["from_agent"], message["text"]) == (
        real.ids["student1-g1"],
        "please help with the loss",
    )
    assert real.flow.lab_threads() == {number}


def test_a_reply_lands_in_the_same_thread_under_the_senders_identity(real):
    student, postdoc = real.agents["student1-g1"], real.agents["postdoc"]
    real.call(
        student,
        "request_postdoc",
        reason="blocked",
        problem="P-001",
        fields=BLOCKED,
        text="first question",
    )
    assert real.call(
        postdoc,
        "reply_request",
        request="R-0001",
        text="second answer",
        mark="warranted",
        summary="Answered in the thread.",  # required to answer a blocked request (console plan R9)
    )["ok"]
    assert real.call(student, "reply_request", request="R-0001", text="third thanks")[
        "ok"
    ]
    [number] = real.flow.lab_threads()
    _, body = thread(real, number, "postdoc")
    assert [(m["from_agent"], m["text"]) for m in body["messages"]] == [
        (real.ids["student1-g1"], "first question"), (real.ids["postdoc"], "second answer"), (real.ids["student1-g1"], "third thanks"),
    ]  # fmt: skip


def test_a_question_for_the_professor_is_a_thread_of_the_postdoc_and_the_lab_manager(
    real,
):
    postdoc = real.agents["postdoc"]
    got = real.call(postdoc, "ask_professor", text="Which direction first?")
    assert got["ok"], got
    status, body = thread(real, got["thread_id"], "postdoc")
    assert status == 200 and thread(real, got["thread_id"], "student1-g1")[0] in (
        403,
        404,
    )
    assert [m["text"] for m in body["messages"]] == ["Which direction first?"]
    # The lab manager is no agent: the console posts the professor's answer as it.
    assert {m["agent_id"] for m in body["members"]} == {real.ids["postdoc"], real.ids["lab_manager"]}  # fmt: skip


def test_the_lab_manager_can_answer_in_a_question_thread(real):
    """The console posts the professor's answer as the lab manager (found by the dress rehearsal: it was refused, 400)."""
    got = real.call(real.agents["postdoc"], "ask_professor", text="go on?")
    reply = real.api_client.post(
        "/api/v1/messages",
        json={"thread_id": got["thread_id"], "text": "[professor] yes"},
        headers={"X-Agent-Id": real.ids["lab_manager"]},
    )
    assert reply.status_code == 201, reply.text
    assert thread(real, got["thread_id"], "student1-g1")[0] in (403, 404)
