"""Fixtures for the proxy tests: a fake the_lab.api, the proxy on real sockets, and clients.

Everything runs over Unix sockets in a mode-0700 folder (below ``$AUTORESEARCH_SCRATCH/run``
when that is set, else the system temporary folder). One background thread runs an event
loop that serves the fake upstream and the proxy, so the tests themselves are plain
synchronous code. ``Harness`` is also used by the integration tests against the real server.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import os
import re
import shutil
import socket
import tempfile
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from autoresearch.proxy import Agent, Proxy, _Counters, serve_proxy
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.websockets import WebSocket

ADMIN = ("admin", "admin-password-for-tests")
MAX_CHARS = 200
SECRET_TOKEN = "f" * 64
# (lab id, role, the_lab.api id)
AGENT_TABLE = [
    ("postdoc", "postdoc", "wise_owl"),
    ("student1-g1", "student", "calm_fox"),
    ("student2-g1", "student", "keen_gecko"),
    ("skeptic-T-000001", "skeptic", "dry_heron"),
    ("reviewer-RV-001", "reviewer", "sly_otter"),
    ("investigator-IV-001", "investigator", "odd_newt"),
]


def make_agents() -> dict[str, Agent]:
    """The test agents, each with its own random token, keyed by lab id."""
    return {
        lab_id: Agent(lab_id, role, os.urandom(32).hex(), api_id)
        for lab_id, role, api_id in AGENT_TABLE
    }


def socket_folder() -> Path:
    """A new mode-0700 folder with a short path (a Unix socket path is at most 107 bytes)."""
    base = os.environ.get("AUTORESEARCH_SCRATCH")
    if base:
        run = Path(base) / "run"
        run.mkdir(mode=0o700, parents=True, exist_ok=True)
        return Path(tempfile.mkdtemp(prefix="p-", dir=run))
    return Path(tempfile.mkdtemp(prefix="p-"))


def basic(user: str, token: str) -> str:
    """An HTTP Basic ``Authorization`` header value."""
    return "Basic " + base64.b64encode(f"{user}:{token}".encode()).decode()


def wait_for_socket(path: Path, task: Future) -> None:
    """Block until a Unix socket accepts connections (raise if its server task has ended)."""
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if task.done():
            task.result()
        try:
            with socket.socket(socket.AF_UNIX) as probe:
                probe.connect(str(path))
            return
        except OSError:
            time.sleep(0.05)
    raise TimeoutError(f"{path} never accepted a connection")


class _QuietServer(uvicorn.Server):
    """uvicorn without signal handlers (it runs in a thread)."""

    def capture_signals(self):
        return contextlib.nullcontext()


class Harness:
    """The proxy served on one socket per agent, with clients for each agent.

    Parameters
    ----------
    upstream : pathlib.Path
        The socket of the (fake or real) the_lab.api server.
    folder : pathlib.Path
        The sockets folder.
    agents : dict[str, Agent]
        The agents to serve.
    **proxy_options
        Extra :class:`autoresearch.proxy.Proxy` arguments.
    """

    def __init__(
        self,
        upstream: Path,
        folder: Path,
        agents: dict[str, Agent],
        **proxy_options: Any,
    ) -> None:
        self.folder, self.agents = folder, agents
        self.refusals: list[tuple[str, str, str]] = []
        self.lab_threads: set[int] = set()
        self.log_path = folder / "state" / "requests.jsonl"
        self.proxy = Proxy(
            agents.values(),
            upstream_socket=upstream,
            admin_login=ADMIN,
            request_log=self.log_path,
            message_max_chars=MAX_CHARS,
            on_refusal=lambda *event: self.refusals.append(event),
            lab_threads=lambda: self.lab_threads,
            **proxy_options,
        )
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.task = asyncio.run_coroutine_threadsafe(
            serve_proxy(self.proxy, folder), self.loop
        )
        for agent in agents.values():
            wait_for_socket(self.path(agent), self.task)

    def path(self, agent: Agent | str) -> Path:
        """The proxy socket of an agent."""
        lab_id = agent if isinstance(agent, str) else agent.lab_id
        return self.folder / "agents" / lab_id / "proxy.sock"

    def client(
        self, agent: Agent | str, *, token: str | None = None, user: str | None = None
    ) -> httpx.Client:
        """An HTTP client on the agent's socket, with correct credentials unless overridden."""
        who = self.agents[agent] if isinstance(agent, str) else agent
        return httpx.Client(
            transport=httpx.HTTPTransport(uds=str(self.path(who))),
            base_url="http://proxy",
            headers={"Authorization": basic(user or who.lab_id, token or who.token)},
            timeout=60,
        )

    def raw(self, agent: Agent | str, data: bytes, idle: float = 0.7) -> bytes:
        """Send raw bytes on the agent's socket; return everything read until it goes quiet."""
        with socket.socket(socket.AF_UNIX) as conn:
            conn.settimeout(idle)
            conn.connect(str(self.path(agent)))
            conn.sendall(data)
            chunks = []
            try:
                while chunk := conn.recv(65536):
                    chunks.append(chunk)
            except (TimeoutError, OSError):
                pass
            return b"".join(chunks)

    def refresh_openapi(self) -> None:
        """Make the proxy fetch the server's ``/openapi.json`` again."""
        asyncio.run_coroutine_threadsafe(
            self.proxy.refresh_openapi(), self.loop
        ).result(30)

    def log(self) -> list[dict[str, Any]]:
        """The request log as a list of records."""
        text = self.log_path.read_text() if self.log_path.exists() else ""
        return [json.loads(line) for line in text.splitlines()]

    def close(self) -> None:
        """Stop serving and close the proxy."""
        self.task.cancel()
        try:
            self.task.result(timeout=30)
        except BaseException:  # noqa: S110  (cancelled, as intended)
            pass
        asyncio.run_coroutine_threadsafe(self.proxy.close(), self.loop).result(30)
        # Let the loop finish closing the connections the cancel left half closed (the probes
        # of wait_for_socket among them). Stopped before that, such a transport is freed later
        # and its ResourceWarning fails whichever test runs then (CI, Python 3.12, 15 Dec 2026).
        asyncio.run_coroutine_threadsafe(asyncio.sleep(0.1), self.loop).result(30)
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(10)
        self.loop.close()


class FakeUpstream:
    """A stand-in for the_lab.api that records every request and answers from ``state``.

    ``state["messages"]`` and ``state["threads"]`` map numbers to the JSON of
    ``GET /api/v1/messages/<n>`` and ``GET /api/v1/threads/<n>``; ``state["humans"]`` is the
    list of ``GET /api/v1/humans``; ``state["wait"]`` is how long ``GET /api/v1/wait`` holds.
    """

    def __init__(self, folder: Path) -> None:
        self.calls: list[dict[str, Any]] = []
        self.sockets: list[dict[str, Any]] = []
        self.state: dict[str, Any] = {
            "messages": {},
            "threads": {},
            "humans": [],
            "wait": 0.0,
            "openapi": {"openapi": "3.1.0", "paths": {}, "components": {"schemas": {}}},
        }
        self.path = folder / "up.sock"
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.server = _QuietServer(
            uvicorn.Config(
                self.app,
                uds=str(self.path),
                lifespan="off",
                log_level="warning",
                interface="asgi3",
            )
        )
        self.task = asyncio.run_coroutine_threadsafe(self.server.serve(), self.loop)
        wait_for_socket(self.path, self.task)

    async def app(self, scope: dict, receive: Callable, send: Callable) -> None:
        """ASGI app: record, then answer."""
        if scope["type"] == "websocket":
            ws = WebSocket(scope, receive, send)
            record = {
                "headers": dict(ws.headers),
                "query": ws.query_params.multi_items(),
                "path": ws.url.path,
            }
            self.sockets.append(record)
            await ws.accept()
            await ws.send_json(record)
            async for text in ws.iter_text():
                await ws.send_text("echo:" + text)
            return
        if scope["type"] != "http":
            return
        request = Request(scope, receive)
        body = await request.body()
        call = {
            "method": request.method,
            "path": request.url.path,
            "raw_path": scope["raw_path"],
            "query": request.query_params.multi_items(),
            "headers": dict(request.headers),
            "body": body,
        }
        self.calls.append(call)
        path = request.url.path
        if path == "/openapi.json":
            response = JSONResponse(self.state["openapi"])
        elif path == "/api/v1/humans":
            response = JSONResponse({"humans": self.state["humans"]})
        elif request.method == "GET" and re.fullmatch(
            r"/api/v1/(messages|threads)/[0-9]+", path
        ):
            kind, _, number = path.removeprefix("/api/v1/").partition("/")
            found = self.state[kind].get(int(number)) if number.isdigit() else None
            if found == "error":
                response = JSONResponse({"detail": "boom"}, 500)
            elif found is None:
                response = JSONResponse({"detail": "not found"}, 404)
            else:
                response = JSONResponse(found)
        elif path == "/api/v1/wait":
            await asyncio.sleep(self.state["wait"])
            response = JSONResponse({"status": "timeout"})
        else:
            response = JSONResponse(
                {"ok": True},
                headers={"Set-Cookie": "session=secret", "X-Upstream": "yes"},
            )
        await response(scope, receive, send)

    def forwarded(self) -> list[dict[str, Any]]:
        """Calls that are not the proxy's own admin reads (openapi, humans, message, thread)."""
        own = ("/openapi.json", "/api/v1/humans")
        return [
            c
            for c in self.calls
            if not (
                c["path"] in own
                or (
                    c["method"] == "GET"
                    and c["path"].startswith(("/api/v1/messages/", "/api/v1/threads/"))
                    and "x-agent-id" not in c["headers"]
                )
            )
        ]

    def close(self) -> None:
        """Stop the server."""
        self.server.should_exit = True
        try:
            self.task.result(timeout=30)
        finally:
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join(10)
        self.loop.close()


@pytest.fixture(scope="module")
def stack():
    """The fake upstream and the proxy in front of it; shared by the tests of one module."""
    folder = socket_folder()
    fake = FakeUpstream(folder)
    harness = Harness(fake.path, folder, make_agents())
    harness.fake = fake  # type: ignore[attr-defined]
    try:
        yield harness
    finally:
        harness.close()
        fake.close()
        shutil.rmtree(folder, ignore_errors=True)


@pytest.fixture
def fake(stack):
    """The fake upstream with its record cleared before each test."""
    stack.fake.calls.clear()
    stack.fake.sockets.clear()
    stack.fake.state.update(messages={}, threads={}, humans=[], wait=0.0)
    stack.refusals.clear()
    stack.proxy._counters = {lab_id: _Counters() for lab_id in stack.agents}
    return stack.fake


def member(*ids: str) -> dict:
    return {"members": [{"agent_id": i} for i in ids]}


@pytest.fixture
def world(stack, fake):
    """Threads: 5 has the postdoc, 9 is students only, 11 has a human, 20 is lab-managed."""
    fake.state["messages"] = {
        5: {"id": 5, "from_agent": "wise_owl", "thread_id": 5},
        7: {"id": 7, "from_agent": "keen_gecko", "thread_id": 5},
        8: {"id": 8, "from_agent": "wise_owl", "thread_id": 8},
        9: {"id": 9, "from_agent": "keen_gecko", "thread_id": 9},
        10: {"id": 10, "from_agent": "calm_fox", "thread_id": 9},
        11: {"id": 11, "from_agent": "keen_gecko", "thread_id": 11},
        13: "error",
        20: {"id": 20, "from_agent": "wise_owl", "thread_id": 20},
        21: {"id": 21, "from_agent": "keen_gecko", "thread_id": 20},
    }
    fake.state["threads"] = {
        5: member("wise_owl", "keen_gecko"),
        8: member("wise_owl"),
        9: member("keen_gecko", "calm_fox"),
        11: member("keen_gecko", "user:david"),
        20: member("keen_gecko", "wise_owl"),
    }
    stack.lab_threads.clear()
    stack.lab_threads.add(20)
    yield fake
    stack.lab_threads.clear()
