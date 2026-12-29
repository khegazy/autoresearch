"""Construction, serving, the lab-tools hook and the refusal events of the proxy."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import socket
import stat
import threading
import time

import httpx
import pytest
from autoresearch.proxy import Agent, Proxy, Refusal, serve_proxy, serve_unix

from .conftest import (
    ADMIN,
    Harness,
    make_agents,
    socket_folder,
)
from .test_proxy_requests import refused

TOKEN = "ab" * 32


# --------------------------------------------------------------------------- agents
class TestAgentAndProxyConstruction:
    @pytest.mark.parametrize(
        ("lab_id", "role", "token", "api_id"),
        [
            ("a", "professor", TOKEN, "x"),  # no such role
            (
                "a",
                "standin",
                TOKEN,
                "x",
            ),  # the stand-in has no proxy route (spec Section 7)
            ("a", "student", "short", "x"),
            ("a", "student", "G" * 64, "x"),
            ("a", "student", TOKEN.upper(), "x"),
            ("a/b", "student", TOKEN, "x"),
            ("a b", "student", TOKEN, "x"),
            ("", "student", TOKEN, "x"),
            ("a", "student", TOKEN, "../x"),
            ("a", "student", TOKEN, "x" * 65),
        ],
    )
    def test_an_agent_must_be_well_formed(self, lab_id, role, token, api_id):
        with pytest.raises(ValueError):
            Agent(lab_id, role, token, api_id)

    def test_the_token_is_not_in_the_repr(self):
        assert TOKEN not in repr(Agent("a", "student", TOKEN, "x"))

    def _proxy(self, tmp_path, agents, **options):
        return Proxy(
            agents,
            upstream_socket=tmp_path / "up.sock",
            admin_login=ADMIN,
            request_log=tmp_path / "log.jsonl",
            message_max_chars=options.pop("message_max_chars", 100),
            **options,
        )

    def test_ids_belong_to_one_agent_only(self, tmp_path):
        a = Agent("a", "student", TOKEN, "x")
        for other in (
            Agent("a", "student", TOKEN, "y"),  # same lab id
            Agent("b", "student", TOKEN, "x"),  # same the_lab.api id
            Agent(
                "x", "student", TOKEN, "z"
            ),  # a lab id that is the other's the_lab.api id
        ):
            with pytest.raises(ValueError, match="belongs to two agents"):
                self._proxy(tmp_path, [a, other])

    def test_needs_an_agent_and_a_positive_limit(self, tmp_path):
        with pytest.raises(ValueError, match="at least one agent"):
            self._proxy(tmp_path, [])
        with pytest.raises(ValueError, match="positive"):
            self._proxy(
                tmp_path, [Agent("a", "student", TOKEN, "x")], message_max_chars=0
            )

    def test_the_admin_login_is_not_in_the_repr_or_the_log(self, tmp_path):
        proxy = self._proxy(tmp_path, [Agent("a", "student", TOKEN, "x")])
        assert ADMIN[1] not in repr(proxy)
        proxy._log.close()
        assert ADMIN[1] not in (tmp_path / "log.jsonl").read_text()

    def test_an_app_is_only_made_for_an_agent_of_the_proxy(self, tmp_path):
        proxy = self._proxy(tmp_path, [Agent("a", "student", TOKEN, "x")])
        with pytest.raises(ValueError, match="not an agent"):
            proxy.app(
                Agent("a", "student", TOKEN, "x")
            )  # equal, but not the one registered


# --------------------------------------------------------------------------- serving
class TestServing:
    def test_sockets_and_folders_are_private_and_removed_at_the_end(self, stack):
        agents_folder = stack.folder / "agents"
        assert stat.S_IMODE(agents_folder.stat().st_mode) == 0o700
        for agent in stack.agents.values():
            sock = stack.path(agent)
            assert stat.S_ISSOCK(sock.stat().st_mode)
            assert stat.S_IMODE(sock.stat().st_mode) == 0o600
            assert stat.S_IMODE(sock.parent.stat().st_mode) == 0o700
        folder = socket_folder()
        try:
            harness = Harness(stack.fake.path, folder, make_agents())
            socks = [harness.path(a) for a in harness.agents.values()]
            assert all(s.exists() for s in socks)
            harness.close()
            assert not any(s.exists() for s in socks)
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def test_each_socket_serves_only_its_own_agent(self, stack, fake):
        for lab_id, agent in stack.agents.items():
            with stack.client(agent) as client:
                client.get("/api/v1/experiments")
            assert fake.forwarded()[-1]["headers"]["x-agent-id"] == agent.api_id
            assert stack.log()[-1]["agent"] == lab_id

    def _serve_once(self, stack, folder, agents=None):
        proxy = Proxy(
            (agents or make_agents()).values(),
            upstream_socket=stack.fake.path,
            admin_login=ADMIN,
            request_log=folder / "log.jsonl",
            message_max_chars=10,
        )

        async def run():
            task = asyncio.create_task(serve_proxy(proxy, folder))
            try:
                await asyncio.wait_for(task, timeout=30)
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                await proxy.close()

        return asyncio.run(run())

    def test_an_agent_folder_with_the_wrong_mode_or_a_link_stops_the_start(
        self, stack, tmp_path
    ):
        folder = socket_folder()
        try:
            (folder / "agents").mkdir(mode=0o700)
            (folder / "agents" / "postdoc").mkdir(mode=0o755)
            (folder / "agents" / "postdoc").chmod(0o755)
            with pytest.raises(PermissionError, match="0700"):
                self._serve_once(stack, folder)
            (folder / "agents" / "postdoc").rmdir()
            (folder / "elsewhere").mkdir(mode=0o700)
            (folder / "agents" / "postdoc").symlink_to(folder / "elsewhere")
            with pytest.raises(PermissionError):
                self._serve_once(stack, folder)
            assert not list(
                (folder / "elsewhere").iterdir()
            )  # nothing was bound through the link
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def test_a_socket_path_that_is_too_long_stops_the_start(self, stack):
        folder = socket_folder()
        long = folder / ("d" * 60)
        long.mkdir(mode=0o700)
        try:
            with pytest.raises(ValueError, match="longer than 107"):
                self._serve_once(stack, long, make_agents())
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def test_a_stale_socket_is_replaced_but_a_file_is_not_touched(self, stack):
        folder = socket_folder()
        try:
            stale = folder / "agents" / "postdoc" / "proxy.sock"
            stale.parent.mkdir(parents=True, mode=0o700)
            (folder / "agents").chmod(0o700)
            with socket.socket(socket.AF_UNIX) as s:
                s.bind(str(stale))  # left behind by a killed proxy
            harness = Harness(stack.fake.path, folder, make_agents())
            with harness.client("postdoc") as client:
                assert client.get("/api/v1/ideas").status_code == 200
            harness.close()
            stale.write_text("not a socket")
            with pytest.raises(OSError):
                self._serve_once(stack, folder)
            assert stale.read_text() == "not a socket"
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def test_a_server_that_is_not_up_stops_the_start_not_the_first_request(
        self, tmp_path
    ):
        folder = socket_folder()
        try:
            proxy = Proxy(
                make_agents().values(),
                upstream_socket=folder / "nothing.sock",
                admin_login=ADMIN,
                request_log=folder / "log.jsonl",
                message_max_chars=10,
            )

            async def run():
                try:
                    await serve_proxy(proxy, folder)
                finally:
                    await proxy.close()

            with pytest.raises(httpx.ConnectError):
                asyncio.run(run())
            assert not (folder / "agents").exists()
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def test_uvicorn_leaves_the_process_signal_handlers_alone(self, stack):
        import signal

        before = {s: signal.getsignal(s) for s in (signal.SIGINT, signal.SIGTERM)}
        folder = socket_folder()
        try:
            harness = Harness(stack.fake.path, folder, make_agents())
            harness.close()
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        assert {s: signal.getsignal(s) for s in before} == before

    def test_a_restart_continues_the_log_sequence(self, stack):
        folder = socket_folder()
        try:
            first = Harness(stack.fake.path, folder, make_agents())
            with first.client("postdoc") as client:
                client.get("/api/v1/ideas")
            first.close()
            seq = first.log()[-1]["seq"]
            second = Harness(stack.fake.path, folder, make_agents())
            with second.client("postdoc") as client:
                client.get("/api/v1/ideas")
            second.close()
            assert [r["seq"] for r in second.log()][-1] == seq + 1
        finally:
            shutil.rmtree(folder, ignore_errors=True)


# --------------------------------------------------------------------------- /lab/v1
class TestLabToolsHook:
    @pytest.fixture
    def lab(self, stack):
        folder = socket_folder()
        seen = []

        async def tools(agent, method, path, body):
            seen.append((agent.lab_id, method, path, body))
            if path.endswith(
                "/refuse_me"
            ):  # a lab tool's refusal: an ordinary 200 result
                return 200, {"ok": False, "code": "budget_student", "reason": "SECRET reason text", "retry_after": None}  # fmt: skip
            return 200, {"ok": True, "tools": []}

        harness = Harness(stack.fake.path, folder, make_agents(), lab_tools=tools)
        harness.seen = seen
        yield harness
        harness.close()
        shutil.rmtree(folder, ignore_errors=True)

    def test_tool_calls_reach_the_handler_with_the_agent_and_the_parsed_body(
        self, lab, stack, fake
    ):
        with lab.client("student1-g1") as client:
            response = client.post(
                "/lab/v1/tools/submit_trial", json={"template": "t", "seeds": [1]}
            )
            tools = client.get("/lab/v1/tools")
        assert response.json() == {"ok": True, "tools": []} and tools.status_code == 200
        assert lab.seen == [
            (
                "student1-g1",
                "POST",
                "/lab/v1/tools/submit_trial",
                {"template": "t", "seeds": [1]},
            ),
            ("student1-g1", "GET", "/lab/v1/tools", None),
        ]
        assert fake.forwarded() == []  # served by the proxy, never forwarded
        assert [r["path"] for r in lab.log()] == [
            "/lab/v1/tools/submit_trial",
            "/lab/v1/tools",
        ]

    def test_a_refused_tool_call_logs_its_code_and_an_accepted_one_logs_none(self, lab):
        with lab.client("student1-g1") as client:
            refused_call = client.post("/lab/v1/tools/refuse_me", json={})
            accepted = client.post("/lab/v1/tools/submit_trial", json={})
            listing = client.get("/lab/v1/tools")
        assert refused_call.status_code == 200 and refused_call.json()["reason"] == "SECRET reason text"  # the answer is unchanged  # fmt: skip
        assert [(r["status"], r["refused_rule"]) for r in lab.log()] == [(200, "budget_student"), (200, None), (200, None)]  # fmt: skip
        assert accepted.status_code == 200 and listing.status_code == 200
        assert (
            "SECRET" not in lab.log_path.read_text()
        )  # the code only, never the reason
        with lab.client("investigator-IV-001") as client:
            assert client.post("/lab/v1/tools/refuse_me", json={}).json()["code"] == "budget_student"  # fmt: skip
        assert lab.log()[-1]["refused_rule"] is None  # an investigator's code could tell of a hidden request (D-260)  # fmt: skip

    def test_the_lab_paths_need_the_credential_and_a_clean_path_and_body(
        self, lab, fake
    ):
        with lab.client("student1-g1", token="0" * 64) as client:
            assert refused(client.post("/lab/v1/tools/x", json={}), "auth")
        with lab.client("student1-g1") as client:
            assert refused(
                client.post(
                    "/lab/v1/tools/x",
                    content=b"[1]",
                    headers={"Content-Type": "application/json"},
                ),
                "bad_json",
            )
        for target in ("/lab/v1/../api/v1/queue", "/lab/v1//tools", "/lab/v1/%2e%2e/x"):
            reply = lab.raw(
                "student1-g1",
                f"GET {target} HTTP/1.1\r\nHost: x\r\nAuthorization: {lab.client('student1-g1').headers['Authorization']}\r\n\r\n".encode(),
            )
            assert b" 403 " in reply.split(b"\r\n")[0] or reply == b""
        assert lab.seen == []

    def test_without_a_handler_the_lab_paths_answer_404(self, stack, fake):
        with stack.client("student1-g1") as client:
            response = client.get("/lab/v1/tools")
        assert response.status_code == 404 and response.json()["detail"].startswith(
            "lab_tools"
        )
        assert fake.forwarded() == []


# --------------------------------------------------------------------------- refusal events
class TestRefusalEvents:
    def _proxy(self, tmp_path, on_refusal):
        return Proxy(
            make_agents().values(),
            upstream_socket=tmp_path / "up.sock",
            admin_login=ADMIN,
            request_log=tmp_path / "log.jsonl",
            message_max_chars=10,
            on_refusal=on_refusal,
        )

    def test_every_refusal_is_reported_at_once_with_its_own_rule(self, tmp_path):
        events: list = []
        proxy = self._proxy(tmp_path, lambda *event: events.append(event))

        async def run():
            # an attack, then an ordinary mistake: the attack must not be hidden behind it
            await proxy._ping("student1-g1", Refusal("auth", "forged token"))
            assert events == [("student1-g1", "auth", "forged token")]
            await proxy._ping("student1-g1", Refusal("message_size", "too long"))
            for i in range(3):
                await proxy._ping("student2-g1", Refusal("route", f"r{i}"))
            await proxy.close()

        asyncio.run(run())
        assert events[:2] == [
            ("student1-g1", "auth", "forged token"),
            ("student1-g1", "message_size", "too long"),
        ]
        assert [e[2] for e in events[2:]] == [
            "r0",
            "r1",
            "r2",
        ]  # none held back or merged

    def test_a_failing_handler_does_not_break_the_request(self, tmp_path):
        proxy = self._proxy(tmp_path, lambda *e: 1 / 0)

        async def run():
            await proxy._ping("postdoc", Refusal("route", "x"))
            await proxy.close()

        asyncio.run(run())

    def test_close_waits_for_a_callback_whose_request_was_cancelled(self, tmp_path):
        """A cancelled request cannot stop its callback's thread; the journal must outlive it."""
        started, release = threading.Event(), threading.Event()
        proxy = self._proxy(tmp_path, lambda *e: (started.set(), release.wait(30)))

        async def run():
            request = asyncio.create_task(proxy._ping("postdoc", Refusal("auth", "x")))
            while not started.is_set():
                await asyncio.sleep(0.01)
            request.cancel()
            closing = asyncio.create_task(proxy.close())
            await asyncio.sleep(0.3)
            assert not closing.done()  # the thread still runs
            release.set()
            await asyncio.wait_for(closing, 30)

        asyncio.run(run())

    def test_a_slow_handler_does_not_stall_the_event_loop(self, tmp_path):
        # Review WP10: the callback writes the journal with fsync and may pause an agent.
        # Run in the loop, a slow one would stall every agent's requests.
        proxy = self._proxy(tmp_path, lambda *e: time.sleep(0.5))

        async def run():
            ticks = 0

            async def tick():
                nonlocal ticks
                while True:
                    await asyncio.sleep(0.01)
                    ticks += 1

            ticker = asyncio.create_task(tick())
            await proxy._ping("student1-g1", Refusal("auth", "x"))
            ticker.cancel()
            await proxy.close()
            return ticks

        assert asyncio.run(run()) >= 10

    @pytest.mark.parametrize(
        ("request_kind", "rule"),
        [
            ("route", "route"),
            ("auth", "auth"),
            ("path", "bad_path"),
            ("json", "bad_json"),
            ("message", "no_humans"),
            ("framing", "framing"),
        ],
    )
    def test_every_kind_of_refusal_raises_the_event(
        self, stack, fake, request_kind, rule
    ):
        from autoresearch.proxy import _Counters

        stack.proxy._counters = {lab_id: _Counters() for lab_id in stack.agents}
        with stack.client(
            "student1-g1", token="0" * 64 if request_kind == "auth" else None
        ) as client:
            if request_kind in ("route", "auth"):
                client.post("/api/v1/queue/pause")
            elif request_kind == "json":
                client.post(
                    "/api/v1/messages",
                    content=b"x",
                    headers={"Content-Type": "application/json"},
                )
            elif request_kind == "message":
                client.post("/api/v1/messages", json={"to": "user"})
        if request_kind == "path":
            stack.raw(
                "student1-g1",
                f"GET /api/v1/%2e%2e/queue HTTP/1.1\r\nHost: x\r\nAuthorization: {stack.client('student1-g1').headers['Authorization']}\r\n\r\n".encode(),
            )
        if request_kind == "framing":
            stack.raw(
                "student1-g1",
                f"GET /api/v1/ideas HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\nAuthorization: {stack.client('student1-g1').headers['Authorization']}\r\n\r\n0\r\n\r\n".encode(),
            )
        assert [e[1] for e in stack.refusals] == [rule]
        assert (
            json.loads(stack.log_path.read_text().splitlines()[-1])["refused_rule"]
            == rule
        )


# --------------------------------------------------------------------------- agents added while serving
class TestAddAgent:
    """``Proxy.add_agent``: the socket of a student made by ``replace`` (package 9c)."""

    @pytest.fixture
    def served(self, stack):
        folder = socket_folder()
        harness = Harness(stack.fake.path, folder, make_agents())
        yield harness
        harness.close()
        shutil.rmtree(folder, ignore_errors=True)

    def add(self, harness, agent):
        """Run ``add_agent`` on the proxy's loop and wait for the answer."""
        return asyncio.run_coroutine_threadsafe(
            harness.proxy.add_agent(agent), harness.loop
        ).result(30)

    def test_the_new_agent_gets_a_private_socket_and_is_reachable(self, served, stack):
        new = Agent("student3-g1", "student", os.urandom(32).hex(), "bold_lynx")
        self.add(served, new)
        sock = served.path(new)
        assert (
            stat.S_ISSOCK(sock.stat().st_mode)
            and stat.S_IMODE(sock.stat().st_mode) == 0o600
        )
        assert stat.S_IMODE(sock.parent.stat().st_mode) == 0o700
        served.agents[new.lab_id] = new  # the client helper looks agents up here
        with served.client(new) as client:
            assert client.get("/api/v1/ideas").status_code == 200
        assert stack.fake.forwarded()[-1]["headers"]["x-agent-id"] == "bold_lynx"

    def test_the_agents_that_were_there_still_work(self, served):
        self.add(
            served, Agent("student3-g1", "student", os.urandom(32).hex(), "bold_lynx")
        )
        with served.client("student1-g1") as client:
            assert client.get("/api/v1/ideas").status_code == 200

    @pytest.mark.parametrize(
        "ids",
        [
            ("student1-g1", "fresh_api_id"),  # a lab id that is taken
            ("student9-g1", "calm_fox"),  # a the_lab.api id that is taken
            (
                "student9-g1",
                "student1-g1",
            ),  # a the_lab.api id equal to another's lab id
        ],
    )
    def test_an_id_that_belongs_to_another_agent_is_refused_and_nothing_is_bound(
        self, served, ids
    ):
        before = sorted(p.name for p in (served.folder / "agents").iterdir())
        with pytest.raises(ValueError, match="belongs to two agents"):
            self.add(served, Agent(ids[0], "student", os.urandom(32).hex(), ids[1]))
        assert sorted(p.name for p in (served.folder / "agents").iterdir()) == before

    @staticmethod
    def break_socket(harness, how):
        """Make the socket of ``student3-g1`` impossible: a folder of the wrong mode, or a folder where the socket file goes."""
        folder = harness.folder / "agents" / "student3-g1"
        folder.mkdir(mode=0o700)
        if how == "folder_mode":
            folder.chmod(0o755)
        else:
            (folder / "proxy.sock").mkdir()
        return folder

    @pytest.mark.parametrize(
        ("how", "error"),
        [("folder_mode", PermissionError), ("sock_is_folder", OSError)],
    )
    def test_a_socket_that_cannot_be_made_fails_only_the_waiting_call(self, served, how, error):  # fmt: skip
        self.break_socket(served, how)
        with pytest.raises(error):
            self.add(served, Agent("student3-g1", "student", os.urandom(32).hex(), "bold_lynx"))  # fmt: skip
        with served.client(
            "student1-g1"
        ) as client:  # the agents that were there are still served
            assert client.get("/api/v1/ideas").status_code == 200
        assert not served.task.done()
        for name in ("student3-g1", "bold_lynx"):
            assert name not in served.proxy.agents and name not in served.proxy._api_ids  # fmt: skip

    @pytest.mark.parametrize("how", ["folder_mode", "sock_is_folder"])
    def test_an_added_agent_can_be_added_again_after_its_socket_failed(self, served, how):  # fmt: skip
        folder = self.break_socket(served, how)
        new = Agent("student3-g1", "student", os.urandom(32).hex(), "bold_lynx")
        with pytest.raises(OSError):
            self.add(served, new)
        if how == "folder_mode":
            folder.chmod(0o700)
        else:
            (folder / "proxy.sock").rmdir()
        self.add(served, new)
        assert stat.S_ISSOCK(served.path(new).stat().st_mode)
        served.agents[new.lab_id] = new
        with served.client(new) as client:
            assert client.get("/api/v1/ideas").status_code == 200

    def test_add_agent_is_repeatable_also_after_a_call_gave_up_before_the_late_bind(self, served, monkeypatch):  # fmt: skip
        import autoresearch.proxy as proxy_module

        gate, real = threading.Event(), proxy_module.serve_unix

        async def slow(*args, **kwargs):
            while not gate.is_set():
                await asyncio.sleep(0.01)
            await real(*args, **kwargs)

        monkeypatch.setattr(proxy_module, "serve_unix", slow)
        new = Agent("student3-g1", "student", os.urandom(32).hex(), "bold_lynx")
        impatient = asyncio.run_coroutine_threadsafe(
            asyncio.wait_for(served.proxy.add_agent(new), 0.2), served.loop
        )
        with pytest.raises(
            TimeoutError
        ):  # what ``lab_manager``'s 60 s wait does to the call
            impatient.result(30)
        assert (
            served.proxy.agents["student3-g1"] is new
        )  # still registered: the bind may come
        gate.set()
        self.add(served, new)  # waits for the socket the first call asked for
        assert stat.S_ISSOCK(served.path(new).stat().st_mode)
        self.add(served, new)  # bound: returns at once, no second socket, no clash
        assert len(served.proxy._bound) == 1 and not served.task.done()

    def test_a_proxy_that_is_not_serving_cannot_add_an_agent(self, tmp_path):
        proxy = Proxy(
            [Agent("a", "student", TOKEN, "x")],
            upstream_socket=tmp_path / "up.sock",
            admin_login=ADMIN,
            request_log=tmp_path / "log.jsonl",
            message_max_chars=10,
        )
        with pytest.raises(RuntimeError, match="not serving"):
            asyncio.run(proxy.add_agent(Agent("b", "student", TOKEN[::-1], "y")))
        proxy._log.close()

    def test_a_call_still_waiting_when_the_proxy_stops_is_failed_not_left_hanging(
        self, stack
    ):
        folder = socket_folder()
        try:
            proxy = Proxy(
                make_agents().values(),
                upstream_socket=stack.fake.path,
                admin_login=ADMIN,
                request_log=folder / "log.jsonl",
                message_max_chars=10,
            )

            async def run():
                task = asyncio.create_task(serve_proxy(proxy, folder))
                while proxy._pending is None:  # serving has begun
                    await asyncio.sleep(0.01)
                proxy._pending.put_nowait(
                    (
                        Agent("student9-g1", "student", TOKEN, "late_owl"),
                        future := asyncio.get_running_loop().create_future(),
                    )
                )
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                await proxy.close()
                return future

            future = asyncio.run(run())
            with pytest.raises((RuntimeError, asyncio.CancelledError)):
                future.result()
        finally:
            shutil.rmtree(folder, ignore_errors=True)


def test_cancelling_serve_unix_waits_for_the_requests_in_flight():
    """The shutdown order of ``serve`` relies on this: nothing of the proxy runs after it returns."""
    folder = socket_folder()
    finished, entered = [], asyncio.Event()

    async def app(scope, receive, send):
        entered.set()
        await asyncio.sleep(0.5)
        finished.append(True)
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"done"})

    async def run():
        task = asyncio.create_task(serve_unix(app, folder / "s.sock"))
        while not (folder / "s.sock").exists():
            await asyncio.sleep(0.01)
        transport = httpx.AsyncHTTPTransport(uds=str(folder / "s.sock"))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://x"
        ) as client:
            request = asyncio.create_task(client.get("/"))
            await entered.wait()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            assert finished == [True]  # the request ended before serve_unix returned
            assert (await request).text == "done"

    try:
        asyncio.run(run())
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def test_serve_unix_shows_its_socket_only_once_it_listens_with_mode_0600(monkeypatch):
    """D-187: ``bind`` makes the file before ``listen``, so a client that saw the socket and connected at once was refused
    (CI, Python 3.13: a rehearsal step got ``ConnectionRefusedError``; 59 of 200 connects without the fix, 0 with it)."""
    folder = socket_folder()
    path, seen = folder / "s.sock", []
    real_listen = socket.socket.listen

    def spy(sock, *args):
        seen.append(
            path.exists()
        )  # the first call is serve_unix's own, before uvicorn's
        return real_listen(sock, *args)

    monkeypatch.setattr(socket.socket, "listen", spy)

    async def app(scope, receive, send):
        pass

    async def run():
        task = asyncio.create_task(serve_unix(app, path))
        deadline = time.monotonic() + 30  # a bound: a regression must fail, not hang
        while not path.is_socket():
            if task.done():
                task.result()  # raises the server's error
            assert time.monotonic() < deadline, "serve_unix never showed its socket"
            await asyncio.sleep(0)
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        with socket.socket(socket.AF_UNIX) as client:
            client.connect(str(path))  # not refused
        assert sorted(p.name for p in folder.iterdir()) == [
            "s.sock"
        ]  # the building name is gone
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        assert not path.exists()

    try:
        asyncio.run(run())
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    assert seen[0] is False


def test_serve_unix_refuses_a_name_ending_in_its_mark_and_keeps_a_file_at_its_building_name():
    """D-187: the socket is set up at ``<name minus its last character>~``; a name that is its own building name could never be linked,
    and a file at the building name that is not a socket is not ours to remove (only a socket left by a crash is)."""
    folder = socket_folder()

    async def app(scope, receive, send):
        pass

    try:
        with pytest.raises(ValueError, match="ends in"):
            asyncio.run(serve_unix(app, folder / "s.soc~"))
        (folder / "s.soc~").write_text("not ours")
        with pytest.raises(OSError):  # bind finds the name taken
            asyncio.run(serve_unix(app, folder / "s.sock"))
        assert (folder / "s.soc~").read_text() == "not ours" and not (
            folder / "s.sock"
        ).exists()
    finally:
        shutil.rmtree(folder, ignore_errors=True)
