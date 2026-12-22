"""Attacks from the adversarial review of the proxy (docs/notes/research/2026-12-13_review_wp7.md).

Each test is a way through the proxy that the first version allowed or did not check, or
a rule whose removal no other test noticed. Names as in ``test_proxy_messages``: the postdoc
is ``wise_owl``, the students ``calm_fox`` (``student1-g1``) and ``keen_gecko``
(``student2-g1``); thread 5 has the postdoc, thread 9 is students only.
"""

from __future__ import annotations

import contextlib
import json
import os
import socket
import threading
import time
from pathlib import Path

import pytest
import websockets.exceptions
from autoresearch import proxy as proxy_module
from autoresearch.durable import JsonlLog
from websockets.sync.client import unix_connect

from .conftest import basic
from .test_proxy_messages import POSTDOC, assert_allowed, assert_refused, write
from .test_proxy_requests import refused

HUMAN = "no_humans"


def sent_body(stack) -> dict:
    """The JSON body of the one request that reached the server's real routes."""
    (call,) = stack.fake.forwarded()
    return json.loads(call["body"])


def open_ws(stack, lab_id: str, query: str = ""):
    agent = stack.agents[lab_id]
    return unix_connect(
        str(stack.path(agent)),
        f"ws://proxy/api/v1/messages/ws{query}",
        additional_headers={"Authorization": basic(agent.lab_id, agent.token)},
    )


# ------------------------------------------------------------------ finding 1: the WebSocket
class TestTheMessagesSocketIsOneWay:
    @pytest.mark.parametrize("lab_id", ["student1-g1", "skeptic-T-000001"])
    def test_no_client_frame_reaches_the_server(self, stack, fake, lab_id):
        # The fake upstream echoes every text frame it receives. The skeptic is read-only,
        # so a frame from it reaching the server would be a write through a read role.
        with open_ws(stack, lab_id) as ws:
            json.loads(ws.recv(timeout=10))
            ws.send(json.dumps({"to": "all", "text": "via the socket"}))
            ws.send(b"\x00binary")
            with pytest.raises(TimeoutError):
                ws.recv(timeout=1)

    def test_a_frame_over_the_limit_closes_the_socket(self, stack, fake):
        with open_ws(stack, "student1-g1") as ws:
            json.loads(ws.recv(timeout=10))
            ws.send("x" * (proxy_module.WS_FRAME_BYTES + 1))
            with pytest.raises(websockets.exceptions.ConnectionClosed):
                ws.recv(timeout=10)

    def test_parallel_upgrades_cannot_pass_the_limit_together(self, stack, fake):
        # The first version counted a socket only after an await (the log write), so
        # upgrades sent at once all passed the check.
        extra, opened, lock = 6, [], threading.Lock()
        start = threading.Barrier(proxy_module.MAX_INFLIGHT + extra)

        def connect() -> None:
            start.wait()
            try:
                ws = open_ws(stack, "student1-g1")
                ws.recv(timeout=10)
            except (websockets.exceptions.WebSocketException, OSError, TimeoutError):
                return
            with lock:
                opened.append(ws)

        threads = [
            threading.Thread(target=connect)
            for _ in range(proxy_module.MAX_INFLIGHT + extra)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)
        try:
            assert len(opened) <= proxy_module.MAX_INFLIGHT
            assert any(rule == "concurrency" for _, rule, _ in stack.refusals)
        finally:
            for ws in opened:
                ws.close()


# ------------------------------------------------------- idle connections (slowloris) per agent
def test_idle_connections_beyond_the_cap_are_closed_and_others_still_served(
    stack, fake
):
    held = []
    try:
        for _ in range(proxy_module.MAX_CONNECTIONS + 5):
            conn = socket.socket(socket.AF_UNIX)
            held.append(
                conn
            )  # before any send, so ``finally`` closes it whatever happens
            conn.connect(str(stack.path("student1-g1")))
            # The server may close a connection over the cap before this send: a closed one, counted below (CI, Python 3.12)
            with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                conn.sendall(
                    b"GET /api/v1/ideas HTTP/1.1\r\n"
                )  # headers never finished

        # Which connections the server closes does not depend on how fast it accepts them, only
        # that exactly five are: poll every one without blocking, up to a generous deadline.
        def closed_ones() -> set[int]:
            found = set()
            for number, conn in enumerate(held):
                try:
                    if conn.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT) == b"":
                        found.add(number)
                except ConnectionResetError:  # closed with the request half read
                    found.add(number)
                except BlockingIOError:  # still open
                    pass
            return found

        deadline = time.monotonic() + 60
        while len(closed := closed_ones()) < 5 and time.monotonic() < deadline:
            time.sleep(0.05)
        assert len(closed) == 5, f"{len(closed)} of {len(held)} connections were closed"
        time.sleep(0.5)  # a server that closes more than five does so within a moment
        assert len(closed_ones()) == 5, "a connection under the cap was closed too"
        with stack.client("student2-g1") as client:  # another agent is not affected
            assert client.get("/api/v1/ideas").status_code == 200
    finally:
        for conn in held:
            conn.close()
    with stack.client("student1-g1") as client:  # nor the agent itself, once it lets go
        assert client.get("/api/v1/ideas").status_code == 200


# ------------------------------------------------------ finding 2: message references
class TestMessageReferences:
    @pytest.mark.parametrize(
        ("path", "forwarded"),
        [
            ("/api/v1/messages/msg/9/10/claim", "/api/v1/messages/msg/9/10/claim"),
            ("/api/v1/messages/msg/10/claim", "/api/v1/messages/10/claim"),
            ("/api/v1/messages/0010/claim", "/api/v1/messages/10/claim"),
        ],
    )
    def test_a_path_reference_is_forwarded_rebuilt_from_its_numbers(
        self, stack, world, path, forwarded
    ):
        assert_allowed(stack, "student", "POST", path, {"action": "acquire"})
        assert stack.fake.forwarded()[0]["raw_path"].decode() == forwarded

    @pytest.mark.parametrize(
        "path",
        [
            "/api/v1/messages/msg/5/10/claim",  # message 10 is in thread 9, not 5
            "/api/v1/messages/msg/0/10/claim",
        ],
    )
    def test_a_path_reference_naming_the_wrong_thread_is_refused(
        self, stack, world, path
    ):
        assert_refused(stack, "student", "bad_reference", "POST", path, {})

    @pytest.mark.parametrize(
        "path", ["/api/v1/messages/9/10/claim", "/api/v1/messages/MSG/10/claim"]
    )
    def test_forms_the_proxy_does_not_read_are_not_routes(self, stack, world, path):
        assert_refused(stack, "student", "route", "POST", path, {})

    @pytest.mark.parametrize(
        ("value", "forwarded"),
        [("msg/9/10", "msg/9/10"), ("msg/10", 10), ("010", 10), (10, 10)],
    )
    def test_a_body_reference_is_forwarded_rebuilt_from_its_numbers(
        self, stack, world, value, forwarded
    ):
        assert_allowed(
            stack,
            "student",
            "POST",
            "/api/v1/messages",
            {"in_reply_to": value, "text": "x"},
        )
        assert sent_body(stack)["in_reply_to"] == forwarded

    @pytest.mark.parametrize(
        "value",
        [
            "msg/5/10",
            "MSG/10",
            "\uff11\uff10",
            "msg/10/",
            " 10",
            10.0,
            True,
            0,
            "msg/0/10",
        ],
    )
    def test_a_body_reference_in_any_other_form_is_refused(self, stack, world, value):
        for name in ("in_reply_to", "answers"):
            assert_refused(
                stack, "student", "bad_reference", "POST", "/api/v1/messages",
                {"to": "agent:keen_gecko", name: value, "text": "x"},
            )  # fmt: skip

    @pytest.mark.parametrize(
        ("path", "body"),
        [
            ("/api/v1/messages", {"in_reply_to": 30, "text": "x"}),
            ("/api/v1/messages", {"answers": "msg/9/30", "text": "x"}),
            ("/api/v1/messages/30/claim", {}),
        ],
    )
    def test_a_postdoc_message_is_refused_even_when_the_postdoc_left_its_thread(
        self, stack, world, path, body
    ):
        # Spec rule 2.3: the message's sender alone decides; no other test removed the check.
        world.state["messages"][30] = {
            "id": 30,
            "from_agent": "wise_owl",
            "thread_id": 9,
        }
        assert_refused(stack, "student", POSTDOC, "POST", path, body)


# ------------------------------------------------------------- finding 3: mentions
class TestMentions:
    @pytest.mark.parametrize(
        "body",
        [
            {"text": "@`x`wise_owl please look"},  # the server removes `x` first
            {"text": "@wise`x`_owl please look"},
            {"text": "@WISE_OWL please look"},
            {"text": ["hi @`x", "`wise_owl"]},  # joined to "hi @`x `wise_owl"
            {"text": "hi @```", "tldr": "```wise_owl"},  # a fence across text and tldr
            {"text": "", "tldr": "@`x`wise_owl"},  # a tldr stands in for an empty text
            {"text": "x", "tldr": ["@`x", "`wise_owl"]},
        ],
    )
    def test_a_student_cannot_mention_the_postdoc_in_a_form_the_server_reads(
        self, stack, world, body
    ):
        for path, extra in (
            ("/api/v1/messages", {"to": "agent:keen_gecko"}),
            ("/api/v1/threads", {"title": "t", "members": ["keen_gecko"]}),
        ):
            assert_refused(stack, "student", POSTDOC, "POST", path, {**extra, **body})

    @pytest.mark.parametrize("text", ["@`x`david hi", "@David hi", "@DAVID hi"])
    def test_a_human_mention_is_refused_in_any_case_or_code_split(
        self, stack, world, text
    ):
        world.state["humans"] = [{"id": "user:david", "name": "david"}]
        assert_refused(
            stack, "postdoc", HUMAN, "POST", "/api/v1/messages",
            {"to": "agent:keen_gecko", "text": text},
        )  # fmt: skip

    def test_ordinary_mentions_and_code_pass(self, stack, world):
        world.state["humans"] = [{"id": "user:david", "name": "david"}]
        assert_allowed(
            stack, "student", "POST", "/api/v1/messages",
            {"to": "agent:keen_gecko", "text": ["@keen_gecko see", "`x @ y`", "a@b.org"]},
        )  # fmt: skip
        assert sent_body(stack)["text"] == "@keen_gecko see `x @ y` a@b.org"


# --------------------------------------------- lab ids are forwarded as the_lab.api ids
class TestRecipientsAreForwardedAsTheServersIds:
    @pytest.mark.parametrize(
        ("body", "field", "expected"),
        [
            ({"to": "agent:student2-g1", "text": "x"}, "to", "agent:keen_gecko"),
            ({"to": "student2-g1", "text": "x"}, "to", "agent:keen_gecko"),
            ({"to": " agent:keen_gecko ", "text": "x"}, "to", "agent:keen_gecko"),
            ({"to": "keen_gecko", "text": "x"}, "to", "agent:keen_gecko"),
            (
                {
                    "to": "role:student",
                    "text": "x",
                    "notify": ["@student2-g1", "agent:keen_gecko"],
                },
                "notify",
                ["keen_gecko", "keen_gecko"],
            ),
            (
                {
                    "to": "role:student",
                    "text": "x",
                    "request": {"responders": ["student2-g1"]},
                },
                "request",
                {"responders": ["keen_gecko"]},
            ),
        ],
    )
    def test_message_recipients(self, stack, world, body, field, expected):
        assert_allowed(stack, "student", "POST", "/api/v1/messages", body)
        assert sent_body(stack)[field] == expected

    def test_thread_members(self, stack, world):
        assert_allowed(
            stack, "student", "POST", "/api/v1/threads",
            {"title": "t", "text": "x", "members": ["student2-g1"]},
        )  # fmt: skip
        assert sent_body(stack)["members"] == ["keen_gecko"]
        stack.fake.calls.clear()
        assert_allowed(
            stack,
            "student",
            "POST",
            "/api/v1/threads/9/members",
            {"agent_ids": ["student2-g1"]},
        )
        assert sent_body(stack)["agent_ids"] == ["keen_gecko"]

    def test_the_lab_id_of_the_postdoc_is_refused_like_its_server_id(
        self, stack, world
    ):
        for body in (
            {"to": "agent:postdoc", "text": "x"},
            {"to": "role:student", "text": "x", "notify": ["Postdoc"]},
        ):
            response, forwarded = write(
                stack, "student", "POST", "/api/v1/messages", body
            )
            assert refused(response) and forwarded == 0, response.text


# ------------------------------------------------------------------------------- the log
def test_after_a_failed_append_the_log_refuses_until_reopened(
    tmp_path: Path, monkeypatch
):
    log = JsonlLog(tmp_path / "log.jsonl")
    log.append({"a": 1})
    real_fsync, failures = os.fsync, iter([OSError(5, "EIO")])

    def flaky_fsync(fd: int) -> None:
        error = next(failures, None)
        if error is not None:
            raise error
        real_fsync(fd)

    monkeypatch.setattr("autoresearch.durable.os.fsync", flaky_fsync)
    with pytest.raises(OSError):
        log.append({"a": 2})  # the line is written, its fsync fails
    with pytest.raises(OSError, match="earlier append failed"):
        log.append({"a": 3})  # would repeat seq 2 after the unsynced line
    log.close()
    reopened = JsonlLog(tmp_path / "log.jsonl")
    assert reopened.append({"a": 4}) == 3
    reopened.close()
    seqs = [
        json.loads(line)["seq"]
        for line in (tmp_path / "log.jsonl").read_text().splitlines()
    ]
    assert seqs == [1, 2, 3]
