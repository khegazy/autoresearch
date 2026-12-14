"""The message rules of interface spec Section 6, one test per rule and per field.

Names: the postdoc is lab id ``postdoc`` and the_lab.api id ``wise_owl``; students are
``calm_fox`` (``student1-g1``) and ``keen_gecko`` (``student2-g1``). The fake upstream holds a
few messages and threads so the proxy's admin reads have something to find.
"""

from __future__ import annotations

import json
import time

import pytest
from autoresearch import proxy as proxy_module
from autoresearch.proxy import Refusal

from .test_proxy_requests import BY_ROLE, refused

POSTDOC = "postdoc_unreachable"
HUMAN = "no_humans"


def write(stack, role, method, path, body=None, expect=None):
    """Send a write; return (response, number of requests that reached the server's real routes)."""
    with stack.client(BY_ROLE[role]) as client:
        response = client.request(method, path, json=body)
    return response, len(stack.fake.forwarded())


def assert_refused(stack, role, rule, method, path, body=None):
    response, forwarded = write(stack, role, method, path, body)
    assert refused(response, rule), (response.status_code, response.text)
    assert forwarded == 0


def assert_allowed(stack, role, method, path, body=None):
    response, forwarded = write(stack, role, method, path, body)
    assert not refused(response), response.text
    assert forwarded == 1


# ------------------------------------------------------------- rule 2: students and the postdoc
STUDENT_TO_POSTDOC = [
    {"to": "agent:wise_owl", "text": "x"},
    {"to": "wise_owl", "text": "x"},
    {"to": "agent:postdoc", "text": "x"},
    {"to": "postdoc", "text": "x"},
    {"to": " agent:wise_owl ", "text": "x"},
    {"to": "role:postdoc", "text": "x"},
    {"to": "all", "text": "x"},
    {"to": "role:student", "notify": ["wise_owl"]},
    {"to": "role:student", "notify": ["@wise_owl"]},
    {"to": "role:student", "notify": ["agent:wise_owl"]},
    {"to": "role:student", "notify": ["keen_gecko", " @postdoc"]},
    {"to": "role:student", "request": {"responders": ["wise_owl"]}},
    {"to": "role:student", "request": {"policy": "each", "responders": ["postdoc"]}},
    {"to": "role:student", "text": "hello @wise_owl"},
    {"to": "role:student", "text": "ask @postdoc"},
    {"to": "role:student", "text": "(@postdoc), please"},
    {"to": "role:student", "text": ["see", "@postdoc"]},
    {"to": "role:student", "text": "ok", "tldr": "@postdoc"},
    {"to": "role:student", "text": "", "tldr": "@wise_owl"},
    {
        "to": "role:student",
        "text": "ok",
        "references": [{"kind": "resource", "path": "@postdoc"}],
    },
    {"thread_id": 5, "text": "x"},
    {
        "thread_id": 7,
        "text": "x",
    },  # a later message of thread 5, which the server accepts
    {"to": "thread:5", "text": "x"},
    {"thread_id": 9, "to": "thread:5", "text": "x"},
    {"in_reply_to": 7, "text": "x"},
    {"in_reply_to": "msg/5/7", "text": "x"},
    {"in_reply_to": 8, "text": "x"},  # sent by the postdoc, thread without the postdoc
    {"answers": 8, "text": "x"},
    {"answers": "msg/8", "in_reply_to": 9, "text": "x"},
]


class TestStudentsCannotReachThePostdoc:
    @pytest.mark.parametrize("body", STUDENT_TO_POSTDOC, ids=lambda b: str(b)[:70])
    def test_messages_from_a_student_are_refused(self, stack, world, body):
        assert_refused(stack, "student", POSTDOC, "POST", "/api/v1/messages", body)

    @pytest.mark.parametrize(
        "body",
        STUDENT_TO_POSTDOC[:7] + STUDENT_TO_POSTDOC[13:15],
        ids=lambda b: str(b)[:70],
    )
    def test_the_same_messages_from_the_postdoc_to_students_go_through(
        self, stack, world, body
    ):
        body = {
            k: v
            for k, v in body.items()
            if k not in ("in_reply_to", "answers", "thread_id")
        }
        body = (
            {**body, "to": "role:student"}
            if body.get("to") in ("agent:wise_owl", "wise_owl", "role:postdoc")
            else body
        )
        for key in ("notify", "request"):
            body.pop(key, None)
        assert_allowed(
            stack,
            "postdoc",
            "POST",
            "/api/v1/messages",
            {**body, "text": "hi @keen_gecko"},
        )

    @pytest.mark.parametrize(
        "body",
        [
            {"to": "agent:keen_gecko", "text": "hi"},
            {"to": "keen_gecko", "text": "hi"},
            {"to": "role:student", "text": "hi"},
            {"to": "role:skeptic", "text": "hi"},
            {"to": "role:student", "notify": ["keen_gecko", "student2-g1"]},
            {"to": "role:student", "request": {"responders": ["keen_gecko"]}},
            {"thread_id": 9, "text": "hi"},
            {"thread_id": 10, "text": "hi"},  # a later message of thread 9
            {"to": "thread:9", "text": "hi"},
            {"in_reply_to": 9, "text": "hi"},
            {"in_reply_to": "msg/9/10", "text": "hi"},
            {
                "in_reply_to": 999,
                "text": "hi",
            },  # unknown to the server: its own error to give
        ],
        ids=lambda b: str(b)[:70],
    )
    def test_a_student_can_still_write_to_students(self, stack, world, body):
        assert_allowed(stack, "student", "POST", "/api/v1/messages", body)

    def test_a_mention_inside_a_code_block_is_refused_too(self, stack, world):
        """Stricter than the server, which ignores code blocks when it finds mentions."""
        body = {"to": "role:student", "text": "run ```@postdoc``` now"}
        assert_refused(stack, "student", POSTDOC, "POST", "/api/v1/messages", body)

    def test_threads_and_memberships(self, stack, world):
        def refuse(method, path, body=None):
            assert_refused(stack, "student", POSTDOC, method, path, body)

        refuse(
            "POST",
            "/api/v1/threads",
            {"title": "t", "text": "x", "members": ["wise_owl"]},
        )
        refuse(
            "POST",
            "/api/v1/threads",
            {"title": "t", "text": "x", "members": ["agent:postdoc"]},
        )
        refuse("POST", "/api/v1/threads", {"title": "t", "text": "x", "announce": True})
        # The server reads announce as a lax bool, so every other type is refused, for anyone.
        for value in ("true", "on", 1, "1", [True]):
            body = {"title": "t", "text": "x", "announce": value}
            assert_refused(
                stack, "student", "bad_json", "POST", "/api/v1/threads", body
            )
        refuse(
            "POST",
            "/api/v1/threads",
            {"title": "t", "text": "x", "notify": ["wise_owl"]},
        )
        refuse("POST", "/api/v1/threads", {"title": "t", "text": "x @postdoc"})
        refuse(
            "POST",
            "/api/v1/threads/9/members",
            {"agent_ids": ["keen_gecko", "wise_owl"]},
        )
        refuse(
            "POST", "/api/v1/threads/5/join"
        )  # stricter than the spec: a thread with the postdoc
        refuse("PATCH", "/api/v1/threads/5", {"summary": "x"})
        refuse("PATCH", "/api/v1/threads/5/state", {"text": "x"})
        refuse("POST", "/api/v1/messages/8/claim", {"action": "acquire"})
        refuse("PATCH", "/api/v1/messages/8/request", {"status": "withdrawn"})

        def allow(method, path, body=None):
            assert_allowed(stack, "student", method, path, body)

        stack.fake.calls.clear()
        allow(
            "POST",
            "/api/v1/threads",
            {"title": "t", "text": "x", "members": ["keen_gecko"]},
        )
        stack.fake.calls.clear()
        allow("POST", "/api/v1/threads/9/members", {"agent_ids": ["keen_gecko"]})
        stack.fake.calls.clear()
        allow("POST", "/api/v1/threads/9/join")
        stack.fake.calls.clear()
        allow("PATCH", "/api/v1/threads/9", {"summary": "x"})
        stack.fake.calls.clear()
        allow("POST", "/api/v1/messages/9/claim", {"action": "acquire"})

    def test_the_postdoc_may_do_what_students_may_not(self, stack, world):
        for body in (
            {"to": "all", "text": "x"},
            {"to": "role:student", "text": "x", "notify": ["keen_gecko"]},
            {"thread_id": 8, "text": "x"},
        ):
            stack.fake.calls.clear()
            assert_allowed(stack, "postdoc", "POST", "/api/v1/messages", body)
        stack.fake.calls.clear()
        assert_allowed(
            stack,
            "postdoc",
            "POST",
            "/api/v1/threads",
            {"title": "t", "text": "x", "announce": True, "members": ["keen_gecko"]},
        )

    def test_the_rule_reads_the_server_as_admin_once_per_reference(self, stack, world):
        assert_refused(
            stack,
            "student",
            POSTDOC,
            "POST",
            "/api/v1/messages",
            {"in_reply_to": 7, "thread_id": 5, "text": "x"},
        )
        reads = [
            (c["method"], c["path"], "x-agent-id" in c["headers"])
            for c in stack.fake.calls
        ]
        assert reads[0] == (
            "GET",
            "/api/v1/messages/7",
            False,
        )  # no X-Agent-Id: the operator's view
        assert len(reads) <= 4

    def test_only_students_are_bound_by_rule_2(self, stack, world):
        # The skeptic, reviewer and investigator cannot write at all, so no rule 2 case arises.
        for role in ("skeptic", "reviewer", "investigator"):
            assert_refused(
                stack, role, "route", "POST", "/api/v1/messages", {"to": "role:student"}
            )


# ------------------------------------------------------------- rule 1: no humans
HUMAN_BODIES = [
    {"to": "user", "text": "x"},
    {"to": "user:david", "text": "x"},
    {"to": "role:student", "notify": ["user:david"]},
    {"to": "role:student", "notify": ["user"]},
    {"to": "role:student", "request": {"responders": ["user:david"]}},
    {"to": "role:student", "text": "hello @david"},
    {"thread_id": 11, "text": "x"},
    {"to": "thread:11", "text": "x"},
    {"in_reply_to": 11, "text": "x"},
]


class TestNoHumans:
    @pytest.mark.parametrize("role", ["student", "postdoc"])
    @pytest.mark.parametrize("body", HUMAN_BODIES, ids=lambda b: str(b)[:70])
    def test_no_agent_can_address_a_human(self, stack, world, role, body):
        world.state["humans"] = [{"id": "user:david", "name": "david"}]
        assert_refused(stack, role, HUMAN, "POST", "/api/v1/messages", body)

    @pytest.mark.parametrize("role", ["student", "postdoc"])
    def test_threads_cannot_name_a_human(self, stack, world, role):
        for body in (
            {"title": "t", "text": "x", "members": ["user:david"]},
            {"title": "t", "text": "x", "notify": ["user"]},
        ):
            assert_refused(stack, role, HUMAN, "POST", "/api/v1/threads", body)
        assert_refused(
            stack,
            role,
            HUMAN,
            "POST",
            "/api/v1/threads/9/members",
            {"agent_ids": ["user:david"]},
        )
        assert_refused(stack, role, HUMAN, "POST", "/api/v1/threads/11/join")

    def test_a_human_the_server_knows_only_by_name_is_refused_as_a_recipient_too(
        self, stack, world
    ):
        world.state["humans"] = [{"id": "user:david", "name": "david"}]
        assert_refused(
            stack,
            "postdoc",
            "unknown_recipient",
            "POST",
            "/api/v1/messages",
            {"to": "david"},
        )
        assert_refused(
            stack,
            "postdoc",
            "unknown_recipient",
            "POST",
            "/api/v1/messages",
            {"to": "role:student", "notify": ["david"]},
        )

    @pytest.mark.parametrize(
        "body",
        [
            {"to": "role:ghost"},
            {"to": "agent:ghost"},
            {"to": "ghost"},
            {"to": "role:student", "notify": ["ghost"]},
            {"to": "role:student", "request": {"responders": ["ghost"]}},
            {"to": ""},
            {"to": "thread"},
        ],
    )
    def test_recipients_must_be_agents_of_this_lab(self, stack, world, body):
        assert_refused(
            stack, "postdoc", "unknown_recipient", "POST", "/api/v1/messages", body
        )

    def test_a_mention_of_an_unknown_name_that_is_not_a_human_is_fine(
        self, stack, world
    ):
        assert_allowed(
            stack,
            "student",
            "POST",
            "/api/v1/messages",
            {"to": "role:student", "text": "use @dataclass and @property"},
        )


# ------------------------------------------------------------- rule 3: lab-managed threads
class TestLabManagedThreads:
    @pytest.mark.parametrize("role", ["student", "postdoc"])
    @pytest.mark.parametrize(
        ("method", "path", "body"),
        [
            ("POST", "/api/v1/messages", {"thread_id": 20, "text": "x"}),
            ("POST", "/api/v1/messages", {"to": "thread:20", "text": "x"}),
            ("POST", "/api/v1/messages", {"in_reply_to": 21, "text": "x"}),
            ("POST", "/api/v1/messages", {"answers": 21, "text": "x"}),
            ("POST", "/api/v1/messages", {"thread_id": 21, "text": "x"}),
            ("POST", "/api/v1/threads/20/join", None),
            ("POST", "/api/v1/threads/20/leave", None),
            ("POST", "/api/v1/threads/20/members", {"agent_ids": ["keen_gecko"]}),
            ("PATCH", "/api/v1/threads/20", {"status": "closed"}),
            ("PATCH", "/api/v1/threads/20/state", {"text": "x"}),
            ("POST", "/api/v1/messages/21/claim", {"action": "acquire"}),
            ("PATCH", "/api/v1/messages/21/request", {"status": "withdrawn"}),
        ],
    )
    def test_writes_into_them_are_refused(self, stack, world, role, method, path, body):
        assert_refused(stack, role, "lab_thread", method, path, body)

    def test_reading_and_inbox_bookkeeping_are_not_writes(self, stack, world):
        with stack.client("student1-g1") as client:
            assert client.get("/api/v1/threads/20").status_code == 200
            assert client.get("/api/v1/messages/21").status_code == 200
            assert client.get("/api/v1/threads/20/state").status_code == 200
            assert client.post("/api/v1/messages/21/read").status_code == 200
            assert client.post("/api/v1/messages/21/delivered").status_code == 200
            assert (
                client.post("/api/v1/messages/ack", json={"ids": [21]}).status_code
                == 200
            )
        assert len(world.forwarded()) == 6

    def test_the_set_is_read_for_every_write_and_a_thread_that_is_not_listed_is_free(
        self, stack, world
    ):
        stack.lab_threads.clear()
        assert_allowed(
            stack, "postdoc", "POST", "/api/v1/messages", {"thread_id": 20, "text": "x"}
        )


# ------------------------------------------------------------- references, size, rate
class TestReferences:
    @pytest.mark.parametrize(
        "body",
        [
            {"in_reply_to": True},
            {"in_reply_to": "x"},
            {"in_reply_to": 0},
            {"in_reply_to": -1},
            {"in_reply_to": 1.5},
            {"in_reply_to": [5]},
            {"in_reply_to": {"id": 5}},
            {"in_reply_to": "MSG/5"},
            {"in_reply_to": "5/7"},
            {"in_reply_to": "\u0665"},  # an Arabic-Indic digit
            {"in_reply_to": "msg/5/7/9"},
            {"answers": "5 "},
            {"thread_id": "5"},
            {"thread_id": True},
            {"thread_id": 0},
            {"thread_id": 2.5},
            {"to": "thread:abc"},
            {"to": "thread:-1"},
            {"to": "thread:\u0665"},
            {"to": "thread:"},
            {"to": 5},
            {"to": ["all"]},
            {"notify": "wise_owl"},
            {"notify": [5]},
            {"request": "x"},
            {"request": {"responders": "x"}},
        ],
        ids=lambda b: str(b)[:60],
    )
    def test_forms_the_proxy_cannot_read_are_refused(self, stack, world, body):
        response, forwarded = write(
            stack, "postdoc", "POST", "/api/v1/messages", {"text": "x", **body}
        )
        assert response.status_code == 403 and response.json()["detail"].split(":")[
            0
        ] in ("bad_reference", "bad_json", "unknown_recipient")
        assert forwarded == 0

    def test_a_reference_the_server_does_not_have_is_left_to_the_server(
        self, stack, world
    ):
        assert_allowed(
            stack,
            "postdoc",
            "POST",
            "/api/v1/messages",
            {"in_reply_to": 999, "to": "role:student", "text": "x"},
        )

    def test_a_failed_rule_lookup_refuses_and_is_not_an_attack(self, stack, world):
        response, forwarded = write(
            stack,
            "student",
            "POST",
            "/api/v1/messages",
            {"in_reply_to": 13, "text": "x"},
        )
        assert response.status_code == 502 and response.json()["detail"].startswith(
            "rule_check_failed"
        )
        assert forwarded == 0
        assert stack.refusals == []  # a server fault is not a security event


class TestSizeAndRate:
    def test_text_longer_than_message_max_chars_is_refused(self, stack, world):
        limit = 200
        assert_allowed(
            stack,
            "postdoc",
            "POST",
            "/api/v1/messages",
            {"to": "all", "text": "a" * limit},
        )
        for field in ("text", "tldr", "title"):
            stack.fake.calls.clear()
            path = "/api/v1/threads" if field == "title" else "/api/v1/messages"
            body = {"to": "all", "text": "x", field: "a" * (limit + 1)}
            assert_refused(stack, "postdoc", "message_size", "POST", path, body)

    def test_words_the_server_joins_are_counted_with_their_spaces(self, stack, world):
        assert_refused(
            stack,
            "postdoc",
            "message_size",
            "POST",
            "/api/v1/messages",
            {"to": "all", "text": ["a" * 100, "b" * 100]},  # 201 with the one space
        )
        stack.fake.calls.clear()
        assert_allowed(
            stack,
            "postdoc",
            "POST",
            "/api/v1/messages",
            {"to": "all", "text": ["a" * 100, "b" * 99]},  # exactly the limit
        )
        assert (
            json.loads(stack.fake.forwarded()[0]["body"])["text"]
            == "a" * 100 + " " + "b" * 99
        )

    def test_thread_edits_are_sized_too(self, stack, world):
        assert_refused(
            stack,
            "postdoc",
            "message_size",
            "PATCH",
            "/api/v1/threads/9",
            {"summary": "a" * 201},
        )

    def test_fields_the_server_does_not_join_must_be_strings(self, stack, world):
        # A list here would escape the size and mention checks, which read strings.
        for field in ("title", "summary", "conclusion"):
            stack.fake.calls.clear()
            assert_refused(
                stack,
                "postdoc",
                "bad_json",
                "PATCH",
                "/api/v1/threads/9",
                {field: ["a" * 150, "b" * 150]},
            )

    def test_thirty_message_writes_an_hour_per_agent(self, stack, world):
        with stack.client("student1-g1") as client:
            codes = [
                client.post(
                    "/api/v1/messages", json={"to": "role:student", "text": str(i)}
                )
                for i in range(31)
            ]
            assert [refused(r) for r in codes] == [False] * 30 + [True]
            assert refused(codes[-1], "rate_limit")
            # inbox bookkeeping and reads are not message writes
            assert client.post("/api/v1/messages/read_all").status_code == 200
            assert client.get("/api/v1/messages").status_code == 200
            # thread and request writes are
            assert refused(
                client.post("/api/v1/threads", json={"title": "t", "text": "x"}),
                "rate_limit",
            )
            assert refused(
                client.patch("/api/v1/messages/9/request", json={"status": "open"}),
                "rate_limit",
            )
        with stack.client("student2-g1") as client:  # another agent has its own count
            assert (
                client.post(
                    "/api/v1/messages", json={"to": "role:student", "text": "x"}
                ).status_code
                == 200
            )

    def test_refused_writes_do_not_use_up_the_limit(self, stack, world):
        with stack.client("student1-g1") as client:
            for _ in range(40):
                assert refused(
                    client.post("/api/v1/messages", json={"to": "role:postdoc"}), None
                )
            assert (
                client.post(
                    "/api/v1/messages", json={"to": "role:student", "text": "x"}
                ).status_code
                == 200
            )

    def test_the_window_slides(self, stack, world):
        window = stack.proxy._counters["student1-g1"].writes
        window.extend([time.monotonic() - 3601] * 30)
        assert_allowed(
            stack,
            "student",
            "POST",
            "/api/v1/messages",
            {"to": "role:student", "text": "x"},
        )
        assert len(window) == 1
        assert proxy_module.MESSAGE_WRITES_PER_HOUR == 30

    def test_the_lab_tools_share_the_one_counter(self, stack, world):
        """A message a lab tool posts for the agent counts like one the agent sent (spec Sec. 5.1, review R3-19)."""
        agent = stack.agents["student1-g1"]
        with stack.client("student1-g1") as client:
            for i in range(10):
                assert client.post("/api/v1/messages", json={"to": "role:student", "text": str(i)}).status_code == 200  # fmt: skip
        for _ in range(20):
            stack.proxy.charge_write(agent)
        with pytest.raises(Refusal) as refusal:
            stack.proxy.charge_write(agent)
        assert (
            refusal.value.rule == "rate_limit"
            and len(stack.proxy._counters["student1-g1"].writes) == 30
        )
        with stack.client(
            "student1-g1"
        ) as client:  # and the proxy's own route now refuses
            assert refused(client.post("/api/v1/messages", json={"to": "role:student", "text": "x"}), "rate_limit")  # fmt: skip
        stack.proxy.charge_write(
            stack.agents["student2-g1"]
        )  # another agent has its own count

    def test_concurrent_charges_never_pass_the_limit(self, stack, world):
        import threading

        agent, passed = stack.agents["student1-g1"], []

        def charge():
            try:
                stack.proxy.charge_write(agent)
                passed.append(1)
            except Refusal:
                pass

        threads = [threading.Thread(target=charge) for _ in range(80)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert len(passed) == 30


class TestTextRulesForTools:
    """``Proxy.text_rules`` and ``check_humans`` are what ``Messenger`` calls for a message a lab tool posts."""

    def test_the_rules_return_the_mentions_that_are_not_lab_agents_and_refuse_the_rest(
        self, stack
    ):
        student, postdoc = stack.agents["student1-g1"], stack.agents["postdoc"]
        text_rules = stack.proxy.text_rules
        assert text_rules(student, {"text": "hi @keen_gecko and @Ann"}) == {"ann"}
        assert (
            text_rules(postdoc, {"text": "@wise_owl"}) == set()
        )  # only a student may not mention the postdoc
        for body, rule in [({"text": "@wise_owl"}, POSTDOC), ({"text": "x" * 201}, "message_size"), ({"text": ["a"], "tldr": 3}, "bad_json")]:  # fmt: skip
            with pytest.raises(Refusal) as caught:
                text_rules(student, body)
            assert caught.value.rule == rule

    def test_a_mention_of_a_human_by_name_is_refused_whatever_its_case(self):
        proxy_module.check_humans({"bob"}, {"humans": [{"name": "Ann"}]})
        proxy_module.check_humans({"bob"}, None)
        with pytest.raises(Refusal) as caught:
            proxy_module.check_humans({"ann"}, {"humans": [{"name": "Ann"}]})
        assert caught.value.rule == HUMAN
