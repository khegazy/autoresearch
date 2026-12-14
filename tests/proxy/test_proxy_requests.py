"""Unit tests of the proxy with a fake the_lab.api: credentials, routes, identity, malformed input.

Interface spec Section 6; build-plan proofs S1 (logins kept from agents), S6 (attacks) and S11
(no route around the proxy), in miniature. The fake upstream records everything it receives,
so "refused" always means "the fake saw nothing".
"""

from __future__ import annotations

import json
import re
import secrets
from pathlib import Path

import httpx
import pytest
import websockets.exceptions
from autoresearch import proxy as proxy_module
from autoresearch.proxy import API, ROLE_SETS, ROUTE_SETS, normalize
from websockets.sync.client import unix_connect

from .conftest import ADMIN, AGENT_TABLE, basic

ROLES = list(ROLE_SETS)
BY_ROLE = {
    role: lab_id for lab_id, role, _ in reversed(AGENT_TABLE)
}  # first agent of a role
HERE = Path(__file__).parent
UPSTREAM_ROUTES = [
    tuple(r) for r in json.loads((HERE / "upstream_routes.json").read_text())
]


def allowed_keys(role: str) -> set[tuple[str, str]]:
    """(METHOD, normalized template) pairs the spec's tables give a role (written out again here)."""
    keys = set()
    for entry in ROLE_SETS[role]:
        name, _, mode = entry.partition(":")
        for line in ROUTE_SETS[name]:
            method, template = line.split(" ", 1)
            if mode != "read" or method in ("GET", "WS"):
                keys.add((method, normalize(template)))
    return keys


def concrete(template: str, api_id: str) -> str:
    """A concrete path for an upstream path template."""

    def sample(match: re.Match[str]) -> str:
        name = match[1].split(":")[0]
        if name == "agent_id":
            return api_id
        if name in ("idea_id", "thread_id", "msg_id"):
            return "1"
        return "1.1" if name == "exp_ref" else "x"

    return re.sub(r"\{([^}]*)\}", sample, template)


def refused(response: httpx.Response, rule: str | None = None) -> bool:
    """True if the proxy (not the server) refused the request, optionally with this rule."""
    if response.status_code not in (401, 403):
        return False
    if response.request.method == "HEAD":  # no body to read; the proxy refused with 403
        return True
    detail = response.json().get("detail", "")
    return (
        detail.split(":")[0] == rule
        if rule
        else re.match(r"^\w+: ", detail) is not None
    )


# ---------------------------------------------------------------------------- credentials
class TestCredentials:
    def test_missing_credential_is_refused_and_challenged(self, stack, fake):
        with httpx.Client(
            transport=httpx.HTTPTransport(uds=str(stack.path("student1-g1")))
        ) as anonymous:
            response = anonymous.get("http://proxy/api/v1/ideas")
        assert response.status_code == 401
        assert response.headers["www-authenticate"].startswith("Basic")
        assert response.json()["detail"].startswith("auth: ")
        assert fake.calls == []

    @pytest.mark.parametrize(
        "header",
        ["Bearer abc", "Basic !!!notbase64", "Basic " + "Zm9v", "Basic", ""],
    )
    def test_malformed_credentials_are_refused(self, stack, fake, header):
        with stack.client("student1-g1") as client:
            response = client.get("/api/v1/ideas", headers={"Authorization": header})
        assert response.status_code in (401, 403)
        assert fake.calls == []

    def test_wrong_token_is_refused(self, stack, fake):
        with stack.client("student1-g1", token="0" * 64) as client:
            response = client.get("/api/v1/ideas")
        assert refused(response, "auth")
        assert fake.calls == []

    def test_wrong_user_with_right_token_is_refused(self, stack, fake):
        student = stack.agents["student1-g1"]
        with stack.client(student, user="student2-g1") as client:
            assert refused(client.get("/api/v1/ideas"), "auth")
        assert fake.calls == []

    def test_a_token_for_agent_a_on_agent_bs_socket_is_refused(self, stack, fake):
        """S1: the socket names the agent before any credential is read."""
        a, b = stack.agents["student1-g1"], stack.agents["student2-g1"]
        with stack.client(
            b, token=a.token, user=a.lab_id
        ) as client:  # A's login on B's socket
            assert refused(client.get("/api/v1/ideas"), "auth")
        with stack.client(b, token=a.token) as client:  # B's name, A's token
            assert refused(client.get("/api/v1/ideas"), "auth")
        with stack.client(b, user=a.lab_id) as client:  # A's name, B's token
            assert refused(client.get("/api/v1/ideas"), "auth")
        assert fake.calls == []
        with stack.client(b) as client:  # and B's own login still works
            assert client.get("/api/v1/ideas").status_code == 200

    def test_both_comparisons_always_run_in_constant_time(
        self, stack, fake, monkeypatch
    ):
        calls = []
        real = secrets.compare_digest
        monkeypatch.setattr(
            proxy_module.secrets,
            "compare_digest",
            lambda a, b: calls.append((a, b)) or real(a, b),
        )
        with stack.client("student1-g1", user="nobody") as client:
            client.get("/api/v1/ideas")
        assert len(calls) == 2  # user and token compared even though the user is wrong

    def test_the_agents_credential_never_reaches_the_server(self, stack, fake):
        student = stack.agents["student1-g1"]
        with stack.client(student) as client:
            client.get("/api/v1/ideas")
        sent = fake.calls[-1]["headers"]["authorization"]
        assert sent == basic(*ADMIN)
        assert student.token not in json.dumps(fake.calls, default=repr)


# ---------------------------------------------------------------------------- the allowlist
class TestRoutes:
    @pytest.mark.parametrize("role", ROLES)
    def test_every_upstream_route_is_forwarded_only_if_the_table_allows_it(
        self, stack, fake, role
    ):
        """Cases come from the pinned server's route list: a route not in the table is denied."""
        agent = stack.agents[BY_ROLE[role]]
        allowed = allowed_keys(role)
        with stack.client(agent) as client:
            for method, template in UPSTREAM_ROUTES:
                if method not in ("GET", "POST", "PATCH", "PUT", "DELETE", "HEAD"):
                    continue  # WebSockets are in test_websocket_*
                if template in ("/openapi.json",) or template.startswith(
                    "/api/v1/messages/ws"
                ):
                    continue
                fake.calls.clear()
                path = concrete(template, agent.api_id)
                response = client.request(method, path)
                key = (method, normalize(template.removeprefix(API)))
                if template.startswith(API) and key in allowed:
                    assert not refused(response), (role, method, template)
                    assert [c["path"] for c in fake.forwarded()] == [path], (
                        role,
                        template,
                    )
                else:
                    assert refused(response, "route"), (
                        role,
                        method,
                        template,
                        response.text,
                    )
                    assert fake.forwarded() == [], (role, method, template)

    def test_the_table_and_the_pinned_routes_are_consistent(self):
        """Every allowed template is a real route of the pinned server (no typo allows nothing)."""
        upstream = {
            (m, normalize(t.removeprefix(API)))
            for m, t in UPSTREAM_ROUTES
            if t.startswith(API)
        }
        for role in ROLES:
            for method, template in allowed_keys(role):
                if method != "WS":
                    assert (method, template) in upstream, (role, method, template)

    @pytest.mark.parametrize(
        ("method", "path"),
        [
            # Section 6, "Refused for every agent"
            ("POST", "/api/v1/ideas/1/experiments"),
            ("POST", "/api/v1/ideas/1/experiments/batch"),
            ("POST", "/api/v1/experiments/clone"),
            *[
                ("POST", f"/api/v1/experiments/1.1/{x}")
                for x in (
                    "start rerun cancel requeue priority progress pull slurm_done reload "
                    "recover-budget-completion"
                ).split()
            ],
            ("DELETE", "/api/v1/experiments/1.1"),
            ("PATCH", "/api/v1/experiments/1.1/tags"),
            ("POST", "/api/v1/experiments/tags/rename"),
            ("POST", "/api/v1/experiments/analyze"),
            ("POST", "/api/v1/ideas/new"),
            ("POST", "/api/v1/ideas/1/checkout"),
            ("POST", "/api/v1/ideas/1/adopt"),
            ("POST", "/api/v1/ideas/1/reparent"),
            ("POST", "/api/v1/ideas/suggest"),
            ("POST", "/api/v1/ideas/1/note"),
            ("POST", "/api/v1/ideas/1/conclude"),
            ("POST", "/api/v1/ideas/1/abandon"),
            ("POST", "/api/v1/ideas/1/reopen"),
            ("POST", "/api/v1/agents/register"),
            ("DELETE", "/api/v1/agents/1"),
            ("POST", "/api/v1/queue/pause"),
            ("POST", "/api/v1/queue/resume"),
            ("PUT", "/api/v1/queue/config"),
            ("GET", "/api/v1/resources"),
            ("GET", "/api/v1/resources/x"),
            ("PUT", "/api/v1/prompts/x"),
            ("PUT", "/api/v1/sandbox"),
            ("GET", "/api/v1/stats"),
            ("GET", "/api/v1/leaderboard"),
            ("GET", "/api/v1/leaderboard/search"),
            ("GET", "/api/v1/digest"),
            ("GET", "/api/v1/instructions"),
            ("GET", "/api/v1/config"),
            ("DELETE", "/api/v1/messages/1"),
            ("GET", "/api/v1/artifacts"),
            ("GET", "/api/v1/dashboard/research-data"),
            ("GET", "/api/v1/events"),
            ("POST", "/api/v1/chat"),
            ("GET", "/api/v1/files/x"),
            ("GET", "/git/repository.git/info/refs"),
            ("POST", "/api/v1/reload"),
            # not in the specification's sets: denied by default
            ("GET", "/api/v1/humans"),
            ("GET", "/api/v1/notifications"),
            ("GET", "/api/v1/agents/costs"),
            ("GET", "/api/v1/experiments/1.1/files"),
            ("GET", "/api/v1/queue/config"),
            ("GET", "/api/v1/health"),
            ("GET", "/docs"),
            ("GET", "/redoc"),
            ("GET", "/"),
            ("GET", "/queue/pause"),
            ("POST", "/openapi.json"),
        ],
    )
    @pytest.mark.parametrize("role", ROLES)
    def test_routes_the_spec_refuses_for_every_agent(
        self, stack, fake, role, method, path
    ):
        with stack.client(BY_ROLE[role]) as client:
            response = client.request(method, path)
        assert refused(response, "route"), response.text
        assert fake.forwarded() == []

    @pytest.mark.parametrize(
        ("role", "method", "path", "allowed"),
        [
            ("student", "POST", "/api/v1/messages", True),
            ("student", "POST", "/api/v1/threads", True),
            ("postdoc", "POST", "/api/v1/messages", True),
            ("skeptic", "GET", "/api/v1/messages", True),
            ("skeptic", "GET", "/api/v1/threads/1", True),
            ("skeptic", "POST", "/api/v1/messages", False),
            ("skeptic", "POST", "/api/v1/messages/read", False),
            ("skeptic", "POST", "/api/v1/threads", False),
            ("skeptic", "PATCH", "/api/v1/threads/1/state", False),
            ("reviewer", "GET", "/api/v1/messages", False),
            ("reviewer", "GET", "/api/v1/threads", False),
            ("reviewer", "GET", "/api/v1/ideas", True),
            ("reviewer", "GET", "/api/v1/wait", True),
            ("investigator", "GET", "/api/v1/ideas", False),
            ("investigator", "GET", "/api/v1/messages", False),
            ("investigator", "GET", "/api/v1/experiments", True),
            ("investigator", "GET", "/api/v1/wait", True),
            ("investigator", "GET", "/api/v1/agents", True),
        ],
    )
    def test_role_sets_as_the_spec_table(
        self, stack, fake, role, method, path, allowed
    ):
        with stack.client(BY_ROLE[role]) as client:
            response = client.request(method, path)
        assert refused(response, "route") is not allowed

    @pytest.mark.parametrize(
        "method", ["HEAD", "OPTIONS", "PUT", "DELETE", "TRACE", "CONNECT"]
    )
    def test_other_methods_on_an_allowed_path_are_refused(self, stack, fake, method):
        with stack.client("student1-g1") as client:
            response = client.request(method, "/api/v1/ideas")
        assert response.status_code in (401, 403, 400, 405, 501)
        assert fake.forwarded() == []

    def test_agents_record_is_the_callers_own_only(self, stack, fake):
        student = stack.agents["student1-g1"]
        with stack.client(student) as client:
            assert (
                client.get(f"/api/v1/agents/{student.api_id}/output").status_code == 200
            )
            # the agent knows its lab id, not the_lab.api's: the proxy substitutes it
            assert (
                client.get(f"/api/v1/agents/{student.lab_id}/history").status_code
                == 200
            )
            assert refused(client.get("/api/v1/agents/keen_gecko"), "route")
            assert refused(client.get("/api/v1/agents/wise_owl/output"), "route")
        assert [c["path"] for c in fake.forwarded()] == [
            f"/api/v1/agents/{student.api_id}/output",
            f"/api/v1/agents/{student.api_id}/history",
        ]


# ---------------------------------------------------------------------------- identity
class TestIdentity:
    def test_the_proxy_sets_the_identity_and_strips_every_client_identity_header(
        self, stack, fake
    ):
        student = stack.agents["student1-g1"]
        spoof = {
            "X-Agent-Id": "wise_owl",
            "X-The-Lab-Source": "dashboard",
            "X-The-Lab-Client": "dashboard",
            "X-Forwarded-For": "127.0.0.1",
            "X-Forwarded-Host": "localhost",
            "Forwarded": "for=127.0.0.1",
            "X-Real-IP": "127.0.0.1",
            "Cookie": "the_lab_session=abc",
            "Origin": "http://localhost",
            "X-HTTP-Method-Override": "DELETE",
            "X-Method-Override": "DELETE",
        }
        with stack.client(student) as client:
            assert client.get("/api/v1/ideas", headers=spoof).status_code == 200
        seen = fake.forwarded()[-1]["headers"]
        assert seen["x-agent-id"] == student.api_id
        assert {k for k in seen} & {h.lower().strip() for h in spoof} == {"x-agent-id"}

    def test_duplicate_and_mixed_case_agent_id_headers_are_all_replaced(
        self, stack, fake
    ):
        student = stack.agents["student1-g1"]
        raw = (
            b"GET /api/v1/ideas HTTP/1.1\r\nHost: x\r\n"
            + b"Authorization: "
            + basic(student.lab_id, student.token).encode()
            + b"\r\n"
            + b"X-Agent-Id: wise_owl\r\nx-agent-id: wise_owl\r\nX-AGENT-ID: wise_owl\r\n\r\n"
        )
        assert b"200" in stack.raw(student, raw).split(b"\r\n")[0]
        assert fake.forwarded()[-1]["headers"]["x-agent-id"] == student.api_id

    def test_identity_query_parameters_are_stripped(self, stack, fake):
        with stack.client("student1-g1") as client:
            client.get(
                "/api/v1/messages?agent_id=wise_owl&as_user=david&AGENT_ID=x&limit=5&agent_id=y"
            )
        assert fake.forwarded()[-1]["query"] == [("limit", "5")]

    def test_writes_take_only_the_query_parameters_the_server_reads(self, stack, fake):
        """A write route gets only its known parameters; any other refuses the request."""
        with stack.client("student1-g1") as client:
            ok = client.post(
                "/api/v1/messages/read_all?before_id=9&older_than=1h&as_user=david"
            )
            bad = [
                client.post(
                    "/api/v1/messages?view=ack&notify=wise_owl",
                    json={"text": "hi", "to": "role:student"},
                ),
                client.post("/api/v1/threads/4/leave?muted=true"),
                client.patch(
                    "/api/v1/messages/3/request?status=closed", json={"status": "open"}
                ),
            ]
        assert ok.status_code == 200
        assert fake.forwarded()[-1]["query"] == [
            ("before_id", "9"),
            ("older_than", "1h"),
        ]
        assert all(refused(r, "bad_query") for r in bad)
        assert len(fake.forwarded()) == 1

    def test_as_user_is_stripped_from_message_and_thread_bodies(self, stack, fake):
        with stack.client("student1-g1") as client:
            client.post(
                "/api/v1/messages",
                json={"text": "hi", "to": "role:student", "as_user": "david"},
            )
            client.post(
                "/api/v1/threads", json={"title": "t", "text": "x", "as_user": "david"}
            )
            client.patch(
                "/api/v1/messages/3/request",
                json={"status": "open", "as_user": "david"},
            )
            client.patch(
                "/api/v1/threads/4/state", json={"text": "x", "as_user": "david"}
            )
        bodies = [json.loads(c["body"]) for c in fake.forwarded()]
        assert len(bodies) == 4
        assert all("as_user" not in b for b in bodies)
        assert bodies[0] == {"text": "hi", "to": "role:student"}

    def test_the_servers_admin_login_replaces_authorization(self, stack, fake):
        with stack.client("student1-g1") as client:
            client.get("/api/v1/ideas")
        assert fake.forwarded()[0]["headers"]["authorization"].startswith("Basic ")
        assert fake.forwarded()[0]["headers"]["authorization"] != basic(
            "student1-g1", stack.agents["student1-g1"].token
        )

    def test_only_a_short_list_of_headers_goes_upstream(self, stack, fake):
        with stack.client("student1-g1") as client:
            client.get(
                "/api/v1/ideas",
                headers={
                    "Accept": "application/json",
                    "If-None-Match": '"x"',
                    "X-Other": "1",
                    "Range": "bytes=0-1",
                },
            )
        seen = set(fake.forwarded()[0]["headers"])
        assert {"accept", "if-none-match", "x-agent-id", "authorization"} <= seen
        assert not {"x-other", "range", "cookie"} & seen

    def test_the_servers_cookies_do_not_reach_the_agent(self, stack, fake):
        with stack.client("student1-g1") as client:
            response = client.get("/api/v1/ideas")
        assert "set-cookie" not in response.headers
        assert response.headers["x-upstream"] == "yes"  # other headers pass

    def test_websocket_identity_is_the_proxys_and_the_agent_id_parameter_is_removed(
        self, stack, fake
    ):
        student = stack.agents["student1-g1"]
        with unix_connect(
            str(stack.path(student)),
            "ws://proxy/api/v1/messages/ws?agent_id=wise_owl&ack=1&since=3",
            additional_headers={
                "Authorization": basic(student.lab_id, student.token),
                "X-Agent-Id": "wise_owl",
                "X-The-Lab-Source": "dashboard",
                "Origin": "http://localhost",
            },
        ) as ws:
            seen = json.loads(ws.recv())
            ws.send(
                "hello"
            )  # the fake echoes what reaches it; nothing may (one-way socket)
            with pytest.raises(TimeoutError):
                ws.recv(timeout=1)
        assert seen["headers"]["x-agent-id"] == student.api_id
        assert seen["query"] == [["ack", "1"], ["since", "3"]]
        assert "x-the-lab-source" not in seen["headers"]
        assert "origin" not in seen["headers"]
        assert seen["headers"]["authorization"] != basic(student.lab_id, student.token)


# ---------------------------------------------------------------------------- malformed input
def request_bytes(stack, agent, head: str, body: bytes = b"") -> bytes:
    """A raw HTTP request with the agent's credential, from a request line and extra headers."""
    who = stack.agents[agent]
    auth = f"Authorization: {basic(who.lab_id, who.token)}\r\n"
    return head.replace("\r\n", "\r\n" + auth, 1).encode() + body


def status_of(reply: bytes) -> int | None:
    """Status code of the first response in raw bytes, or ``None`` if nothing came back."""
    return int(reply.split(b" ", 2)[1]) if reply.startswith(b"HTTP/") else None


class TestMalformed:
    @pytest.mark.parametrize(
        "target",
        [
            "//api/v1/ideas",
            "/api/v1//ideas",
            "/api/v1/ideas/",
            "/api/v1/../api/v1/ideas",
            "/api/v1/ideas/../queue/pause",
            "/api/v1/ideas/./1",
            "/api/v1/%2e%2e/queue/pause",
            "/api/v1/%2E%2E/queue/pause",
            "/api/v1/ideas/1%2Fexperiments",
            "/api/v1/ideas/1%2fexperiments",
            "/api/v1/ideas%2F1",
            "/api/v1/%69deas",
            "/api/v1/ideas/%00",
            "/api/v1/ideas/1;x=y",
            "/api/v1/ideas\\1",
            "/api/v1/ideas/\u00e9",
            "http://evil.example/api/v1/ideas",
            "*",
            "/api/v1/ideas#frag",
            "/api/v1/ideas/1/experiments%3Fx",
            "/%2e/api/v1/ideas",
            "/API/V1/ideas",
            "/api/v1",
            "",
        ],
    )
    def test_path_tricks_are_refused_not_forwarded(self, stack, fake, target):
        reply = stack.raw(
            "student1-g1",
            request_bytes(
                stack,
                "student1-g1",
                f"GET {target} HTTP/1.1\r\nHost: x\r\n\r\n".replace(
                    " HTTP", " HTTP", 1
                ),
            ).replace(b"\r\n\r\n\r\n", b"\r\n\r\n"),
        )
        assert status_of(reply) in (None, 400, 403, 404), reply[:200]
        assert fake.forwarded() == []

    def test_method_overrides_are_not_honoured(self, stack, fake):
        with stack.client("student1-g1") as client:
            r1 = client.post(
                "/api/v1/messages/1", headers={"X-HTTP-Method-Override": "DELETE"}
            )
            r2 = client.post(
                "/api/v1/ideas/1/experiments", headers={"X-HTTP-Method-Override": "GET"}
            )
            r3 = client.post("/api/v1/queue/pause?_method=GET")
            r4 = client.get(
                "/api/v1/queue?_method=DELETE",
                headers={"X-HTTP-Method-Override": "DELETE"},
            )
        assert all(refused(r, "route") for r in (r1, r2, r3))
        assert r4.status_code == 200
        assert [c["method"] for c in fake.forwarded()] == [
            "GET"
        ]  # r4, as the GET it was

    @pytest.mark.parametrize(
        "extra",
        [
            "Content-Length: 5\r\nTransfer-Encoding: chunked\r\n",
            "Transfer-Encoding: chunked\r\n",
            "Transfer-Encoding: chunked\r\nContent-Length: 5\r\n",
            "Transfer-Encoding: identity\r\nContent-Length: 5\r\n",
            "Transfer-Encoding : chunked\r\nContent-Length: 5\r\n",
            "Content-Length: 5\r\nContent-Length: 6\r\n",
            "Content-Length: 5\r\nContent-Length: 5\r\n",
            "Content-Length: +5\r\n",
            "Content-Length: 5, 6\r\n",
            "Content-Length: abc\r\n",
            "Content-Length: -1\r\n",
            "Content-Length: 0x5\r\n",
            "Content-Length:\r\n",
        ],
    )
    def test_request_smuggling_headers_are_refused_not_forwarded(
        self, stack, fake, extra
    ):
        body = b"0\r\n\r\n" + b"GET /api/v1/queue/pause HTTP/1.1\r\nHost: x\r\n\r\n"
        data = request_bytes(
            stack,
            "student1-g1",
            f"POST /api/v1/messages HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n{extra}\r\n",
            body,
        )
        reply = stack.raw("student1-g1", data)
        assert status_of(reply) in (None, 400, 403), reply[:300]
        assert fake.forwarded() == []

    def test_obsolete_line_folding_and_bad_header_names_are_refused(self, stack, fake):
        for head in (
            "GET /api/v1/ideas HTTP/1.1\r\nHost: x\r\nX-Fold: a\r\n b\r\n\r\n",
            "GET /api/v1/ideas HTTP/1.1\r\nHost: x\r\nBad Header: a\r\n\r\n",
            "GET /api/v1/ideas HTTP/1.1\r\nHost: x\nX-Agent-Id: wise_owl\n\n",
            "GET /api/v1/ideas HTTP/1.1\r\nHost: x\r\nX-Agent-Id\r\n : wise_owl\r\n\r\n",
        ):
            reply = stack.raw("student1-g1", request_bytes(stack, "student1-g1", head))
            for (
                call
            ) in fake.forwarded():  # if anything went through, it was not spoofed
                assert call["headers"].get("x-agent-id") == "calm_fox"
            assert status_of(reply) in (None, 200, 400, 403)
            fake.calls.clear()

    def test_a_request_hidden_in_a_body_is_data_and_pipelined_requests_are_checked_alone(
        self, stack, fake
    ):
        hidden = b"GET /api/v1/queue/pause HTTP/1.1\r\nHost: x\r\n\r\n"
        data = request_bytes(
            stack,
            "student1-g1",
            f"POST /api/v1/messages HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nContent-Length: {len(hidden)}\r\n\r\n",
            hidden,
        )
        reply = stack.raw("student1-g1", data)
        assert status_of(reply) == 403 and b"bad_json" in reply
        assert fake.forwarded() == []
        two = request_bytes(
            stack, "student1-g1", "GET /api/v1/ideas HTTP/1.1\r\nHost: x\r\n\r\n"
        ) + request_bytes(
            stack,
            "student1-g1",
            "POST /api/v1/queue/pause HTTP/1.1\r\nHost: x\r\nContent-Length: 0\r\n\r\n",
        )
        reply = stack.raw("student1-g1", two)
        assert reply.count(b"HTTP/1.1 200") == 1 and reply.count(b"HTTP/1.1 403") == 1
        assert [c["path"] for c in fake.forwarded()] == ["/api/v1/ideas"]

    def test_a_body_over_the_limit_is_refused_by_its_declared_size_and_by_its_actual_size(
        self, stack, fake
    ):
        too_big = proxy_module.MAX_BODY_BYTES + 1
        with stack.client("student1-g1") as client:
            declared = client.post(
                "/api/v1/messages",
                content=b"{" + b" " * too_big + b"}",
                headers={"Content-Type": "application/json"},
            )
        assert refused(declared, "body_too_large")
        # Declared 3 bytes, 12 sent: the server layer cuts the request at 3 bytes (what is left
        # is a second, invalid request), so only the 3 declared bytes are read.
        data = request_bytes(
            stack,
            "student1-g1",
            "POST /api/v1/messages HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nContent-Length: 3\r\n\r\n",
            b"{}" + b" " * 10,
        )
        stack.raw("student1-g1", data)
        assert [c["body"] for c in fake.forwarded()] == [
            b"{}"
        ]  # re-serialized from the parsed 3 bytes

    @pytest.mark.parametrize(
        "content",
        [
            b"not json",
            b"[1, 2]",
            b'"text"',
            b"null",
            b'{"text": NaN}',
            b'{"text": Infinity}',
            b'{"to": "all", "to": "role:student"}',
            b"[" * 100_000,
            b'{"a":' * 5000 + b"1" + b"}" * 5000,
            b'{"a":' * 17 + b"1" + b"}" * 17,
            b"\xff\xfe{}",
            b'{"text": 1' + b"0" * 5000 + b"}",
        ],
    )
    def test_bad_json_is_refused(self, stack, fake, content):
        with stack.client("student1-g1") as client:
            response = client.post(
                "/api/v1/messages",
                content=content,
                headers={"Content-Type": "application/json"},
            )
        assert refused(response, "bad_json")
        assert fake.forwarded() == []

    def test_a_body_without_a_json_content_type_or_on_a_get_is_refused(
        self, stack, fake
    ):
        with stack.client("student1-g1") as client:
            plain = client.post(
                "/api/v1/messages",
                content=b'{"to": "all"}',
                headers={"Content-Type": "text/plain"},
            )
            on_get = client.request(
                "GET",
                "/api/v1/ideas",
                content=b"{}",
                headers={"Content-Type": "application/json"},
            )
        assert refused(plain, "bad_json") and refused(on_get, "bad_json")
        assert fake.forwarded() == []

    def test_wait_timeout_must_be_a_number(self, stack, fake):
        with stack.client("student1-g1") as client:
            for bad in ("abc", "-1", "nan", "inf", ""):
                assert refused(
                    client.get(f"/api/v1/wait?timeout={bad}"), "bad_query"
                ), bad
            assert client.get("/api/v1/wait?timeout=0.1").status_code == 200
        assert len(fake.forwarded()) == 1


# ---------------------------------------------------------------------------- /openapi.json
def spec_with_all_routes() -> dict:
    """An OpenAPI document with every pinned route, an ``as_user`` field and parameter."""
    paths: dict = {}
    for method, template in UPSTREAM_ROUTES:
        if template.startswith("/api/v1") and method in (
            "GET",
            "POST",
            "PUT",
            "PATCH",
            "DELETE",
        ):
            operation = {
                "operationId": f"{method}{template}",
                "parameters": [
                    {"name": "as_user", "in": "query"},
                    {"name": "agent_id", "in": "query"},
                    {"name": "limit", "in": "query"},
                ],
            }
            paths.setdefault(template, {})[method.lower()] = operation
    schema = {"properties": {"as_user": {"type": "string"}, "text": {"type": "string"}}}
    return {
        "openapi": "3.1.0",
        "info": {"title": "t"},
        "paths": paths,
        "components": {"schemas": {"MessageRequest": schema}},
    }


class TestOpenApi:
    @pytest.fixture(autouse=True)
    def _spec(self, stack, fake):
        fake.state["openapi"] = spec_with_all_routes()
        stack.refresh_openapi()
        fake.calls.clear()
        yield
        fake.state["openapi"] = {
            "openapi": "3.1.0",
            "paths": {},
            "components": {"schemas": {}},
        }
        stack.refresh_openapi()

    @pytest.mark.parametrize("role", ROLES)
    def test_each_role_gets_exactly_its_allowed_operations(self, stack, fake, role):
        with stack.client(BY_ROLE[role]) as client:
            response = client.get(
                "/openapi.json", headers={"X-The-Lab-Source": "mcp-internal"}
            )
        assert response.status_code == 200
        served = {
            (m.upper(), normalize(p.removeprefix(API)))
            for p, item in response.json()["paths"].items()
            for m in item
        }
        assert served == {k for k in allowed_keys(role) if k[0] != "WS"}
        assert fake.calls == []  # answered by the proxy, nothing forwarded

    def test_as_user_and_agent_id_are_removed_everywhere(self, stack, fake):
        with stack.client("student1-g1") as client:
            document = client.get("/openapi.json").json()
        text = json.dumps(document)
        assert "as_user" not in text and '"agent_id"' not in text
        assert document["components"]["schemas"]["MessageRequest"]["properties"] == {
            "text": {"type": "string"}
        }
        parameters = document["paths"]["/api/v1/messages"]["get"]["parameters"]
        assert [p["name"] for p in parameters] == ["limit"]

    def test_etag_is_the_sha256_of_the_bytes_and_a_match_answers_304(self, stack, fake):
        import hashlib

        with stack.client("student1-g1") as client:
            first = client.get("/openapi.json")
            etag = first.headers["etag"]
            assert etag == '"' + hashlib.sha256(first.content).hexdigest() + '"'
            assert (
                client.get("/openapi.json", headers={"If-None-Match": etag}).status_code
                == 304
            )
            assert (
                client.get(
                    "/openapi.json", headers={"If-None-Match": "W/" + etag}
                ).status_code
                == 304
            )
            assert (
                client.get(
                    "/openapi.json", headers={"If-None-Match": '"other"'}
                ).status_code
                == 200
            )
        with stack.client(
            "reviewer-RV-001"
        ) as client:  # a different role has a different document
            assert client.get("/openapi.json").headers["etag"] != etag

    def test_no_secret_is_in_any_document(self, stack, fake):
        secrets_seen = [ADMIN[1], *(a.token for a in stack.agents.values())]
        for role in ROLES:
            with stack.client(BY_ROLE[role]) as client:
                body = client.get("/openapi.json").text
            assert not any(s in body for s in secrets_seen)

    def test_a_new_upstream_route_is_absent_until_the_table_allows_it(
        self, stack, fake
    ):
        spec = spec_with_all_routes()
        spec["paths"]["/api/v1/ideas/{idea_id}/delete_everything"] = {"post": {}}
        spec["paths"]["/api/v1/ideas"]["delete"] = {}
        fake.state["openapi"] = spec
        stack.refresh_openapi()
        with stack.client("postdoc") as client:
            paths = client.get("/openapi.json").json()["paths"]
        assert "/api/v1/ideas/{idea_id}/delete_everything" not in paths
        assert "delete" not in paths["/api/v1/ideas"]


# ---------------------------------------------------------------------------- long requests
class TestLongRequests:
    def test_wait_is_held_open_and_carries_the_identity(self, stack, fake):
        fake.state["wait"] = 1.0
        with stack.client("student1-g1") as client:
            response = client.get("/api/v1/wait?timeout=5&experiment_id=3")
        assert response.status_code == 200
        call = fake.forwarded()[0]
        assert call["headers"]["x-agent-id"] == "calm_fox"
        assert call["query"] == [("timeout", "5"), ("experiment_id", "3")]

    def test_an_agent_that_hangs_up_releases_the_request(self, stack, fake):
        fake.state["wait"] = 4.0
        import time

        client = stack.client("student1-g1")
        with pytest.raises(httpx.ReadTimeout):
            client.get("/api/v1/wait?timeout=5", timeout=0.5)
        client.close()
        deadline = time.monotonic() + 5
        while (
            stack.proxy._counters["student1-g1"].inflight
            and time.monotonic() < deadline
        ):
            time.sleep(0.05)
        assert stack.proxy._counters["student1-g1"].inflight == 0
        assert any(r["status"] == 499 for r in stack.log()[-3:])

    def test_no_more_than_the_limit_of_requests_is_held_at_once(self, stack, fake):
        import threading

        fake.state["wait"] = 2.0
        results = []

        def held() -> None:
            with stack.client("student2-g1") as client:
                results.append(client.get("/api/v1/wait?timeout=5").status_code)

        threads = [
            threading.Thread(target=held) for _ in range(proxy_module.MAX_INFLIGHT + 3)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert results.count(200) == proxy_module.MAX_INFLIGHT
        assert results.count(403) == 3
        assert any(rule == "concurrency" for _, rule, _, _ in stack.refusals)

    def test_websocket_works_end_to_end_for_the_roles_that_have_it(self, stack, fake):
        for lab_id in ("student1-g1", "postdoc", "skeptic-T-000001"):
            agent = stack.agents[lab_id]
            with unix_connect(
                str(stack.path(agent)),
                "ws://proxy/api/v1/messages/ws",
                additional_headers={"Authorization": basic(agent.lab_id, agent.token)},
            ) as ws:
                assert json.loads(ws.recv())["headers"]["x-agent-id"] == agent.api_id

    @pytest.mark.parametrize(
        ("lab_id", "token", "path"),
        [
            ("student1-g1", "wrong", "/api/v1/messages/ws"),
            ("reviewer-RV-001", None, "/api/v1/messages/ws"),
            ("investigator-IV-001", None, "/api/v1/messages/ws"),
            ("student1-g1", None, "/api/v1/ws"),
            ("student1-g1", None, "/api/v1/artifacts/collab"),
            ("student1-g1", None, "/lab/v1/ws"),
            ("student1-g1", None, "/api/v1/messages/ws/"),
            ("student1-g1", None, "/api/v1/%6dessages/ws"),
        ],
    )
    def test_websocket_upgrades_that_are_not_allowed_are_refused(
        self, stack, fake, lab_id, token, path
    ):
        agent = stack.agents[lab_id]
        with pytest.raises(
            (
                websockets.exceptions.InvalidStatus,
                websockets.exceptions.ConnectionClosed,
                OSError,
            )
        ):
            with unix_connect(
                str(stack.path(agent)),
                f"ws://proxy{path}",
                additional_headers={
                    "Authorization": basic(agent.lab_id, token or agent.token)
                },
            ) as ws:
                ws.recv(timeout=3)
        assert fake.sockets == []
        assert stack.log()[-1]["refused_rule"] is not None


# ---------------------------------------------------------------------------- the request log
class TestRequestLog:
    def test_every_request_is_logged_with_its_outcome(self, stack, fake):
        start = len(stack.log())
        student = stack.agents["student1-g1"]
        with stack.client(student) as client:
            client.get("/api/v1/ideas")
            client.post("/api/v1/messages", json={"to": "role:student", "text": "hi"})
            client.post("/api/v1/queue/pause")
            client.get("/api/v1/%2e%2e/queue")
        with stack.client(student, token="0" * 64) as client:
            client.get("/api/v1/ideas")
        records = stack.log()[start:]
        assert [
            (r["method"], r["path"], r["status"], r["refused_rule"]) for r in records
        ] == [
            ("GET", "/api/v1/ideas", 200, None),
            ("POST", "/api/v1/messages", 200, None),
            ("POST", "/api/v1/queue/pause", 403, "route"),
            ("GET", "/api/v1/%2e%2e/queue", 403, "bad_path"),
            ("GET", "/api/v1/ideas", 403, "auth"),
        ]
        assert {r["agent"] for r in records} == {"student1-g1"}
        assert all(
            re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", r["at"]) for r in records
        )
        seqs = [r["seq"] for r in records]
        assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)

    def test_the_log_holds_the_body_hash_and_never_the_body(self, stack, fake):
        import hashlib

        content = json.dumps({"to": "role:student", "text": "the secret plan"}).encode()
        with stack.client("student1-g1") as client:
            client.post(
                "/api/v1/messages",
                content=content,
                headers={"Content-Type": "application/json"},
            )
        record = stack.log()[-1]
        assert record["body_sha256"] == hashlib.sha256(content).hexdigest()
        assert "secret plan" not in stack.log_path.read_text()

    def test_a_request_is_attributed_to_the_socket_it_came_through(self, stack, fake):
        a, b = stack.agents["student1-g1"], stack.agents["student2-g1"]
        with stack.client(b, user=a.lab_id, token=a.token) as client:
            client.get("/api/v1/ideas")
        assert stack.log()[-1]["agent"] == b.lab_id

    def test_a_request_is_not_answered_if_its_record_cannot_be_written(
        self, stack, fake, monkeypatch
    ):
        def broken(record):
            raise OSError("disk full")

        monkeypatch.setattr(stack.proxy._log, "append", broken)
        with stack.client("student1-g1") as client:
            response = client.get("/api/v1/ideas")
        assert response.status_code == 503 and "log:" in response.json()["detail"]

    def test_websocket_upgrades_are_logged(self, stack, fake):
        agent = stack.agents["student1-g1"]
        with unix_connect(
            str(stack.path(agent)),
            "ws://proxy/api/v1/messages/ws",
            additional_headers={"Authorization": basic(agent.lab_id, agent.token)},
        ) as ws:
            ws.recv()
        assert [(r["method"], r["status"]) for r in stack.log()[-1:]] == [("WS", 101)]

    def test_every_refusal_raises_the_security_event(self, stack, fake):
        with stack.client("student1-g1") as client:
            client.post("/api/v1/queue/pause")
        assert [(a, rule) for a, rule, _, _ in stack.refusals] == [
            ("student1-g1", "route")
        ]
        with stack.client("student1-g1") as client:
            client.get("/api/v1/ideas")  # allowed: no event
        assert len(stack.refusals) == 1


def test_an_upstream_that_fails_gives_502_and_nothing_else(stack, fake, monkeypatch):
    async def down(*args, **kwargs):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(stack.proxy._client, "send", down)
    with stack.client("student1-g1") as client:
        response = client.get("/api/v1/ideas")
    assert response.status_code == 502
    assert response.json()["detail"].startswith("upstream: ")
    assert stack.log()[-1]["status"] == 502
