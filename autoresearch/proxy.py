"""The agent-facing proxy: the lab's main security boundary (interface spec Section 6).

An agent's container reaches the_lab.api only through one Unix socket per agent. This module
serves those sockets. For every request it

1. checks the framing, the path and the HTTP Basic credential against the socket's agent
   (the socket names the agent before any credential is read);
2. looks the route up in the allowlist of the agent's role and refuses everything else;
3. applies the message rules (no humans, students cannot reach the postdoc, lab-managed
   threads, size) to the writes that carry them, and the rate limit;
4. forwards the request to the visible the_lab.api server with the admin login and the
   agent's the_lab.api id set by the proxy, and with only a short list of the client's
   headers, so no identity header, cookie or smuggling header can pass;
5. writes one line to the request log before the answer goes back.

Reasons and the references to the specification, the build plan's proofs S1, S6 and S11 and
the the_lab.api source (commit ``3641d23``) are in ``docs/design/proxy.qmd``.

Embedding: ``autoresearch serve`` builds one :class:`Proxy`, calls :func:`serve_proxy` in its
event loop, and supplies the optional hooks (lab-managed threads, lab tools, refusal events).
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import collections
import contextlib
import hashlib
import json
import logging
import math
import os
import re
import secrets
import socket
import stat
import threading
import time
from collections.abc import Awaitable, Callable, Collection, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx
import uvicorn
import websockets.exceptions
from starlette.background import BackgroundTask
from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.types import Receive, Scope, Send
from starlette.websockets import WebSocket, WebSocketDisconnect
from uvicorn.protocols.http.h11_impl import H11Protocol
from websockets.asyncio.client import unix_connect

from autoresearch.durable import JsonlLog

logger = logging.getLogger(__name__)

# A client that left before the proxy closed its WebSocket is not an error.
_CLIENT_GONE = (RuntimeError, OSError, WebSocketDisconnect)

type Json = dict[str, Json] | list[Json] | str | int | float | bool | None

API = "/api/v1"

# ---------------------------------------------------------------------------------------
# The allowlist (spec Section 6, "Allowlist"). Paths are relative to /api/v1. Template
# tokens: {n} digits, {msg} a message reference (5, msg/5, msg/3/5), {self} the caller's
# own id (lab id or the_lab.api id), {} any one path segment. Route sets are from the
# decorators at 3641d23 (audit section 4); "WS" is a WebSocket route.
# ---------------------------------------------------------------------------------------
ROUTE_SETS: dict[str, tuple[str, ...]] = {
    "READ_IDEAS": (
        "GET /ideas",
        "GET /ideas/search",
        "GET /ideas/{n}",
        "GET /ideas/{n}/full",
        "GET /ideas/{n}/parent",
        "GET /ideas/{n}/tree",
        "GET /ideas/{n}/diff",
        "GET /ideas/{n}/notes",
    ),
    "READ_RUNS": (
        "GET /experiments",
        "GET /experiments/list",
        "GET /experiments/log",
        "GET /experiments/tags",
        "GET /experiments/compare",
        "GET /experiments/compare-curves",
        "GET /experiments/{}",
        "GET /experiments/{}/meta",
        "GET /experiments/{}/log",
        "GET /experiments/{}/script",
        "GET /experiments/{}/output",
        "GET /experiments/{}/progress",
        "GET /experiments/{}/progress/list",
        "GET /experiments/{}/timeseries",
        "GET /experiments/{}/list",
        "GET /ideas/{n}/experiments",
        "GET /ideas/{n}/experiments/{}",
        "GET /ideas/{n}/experiments/{}/log",
        "GET /ideas/{n}/experiments/{}/progress",
        "GET /queue",
        "GET /orient",
        "GET /orient/list",
        "GET /backlog",
        "GET /graph",
        "GET /chart-data",
        "GET /reference-index",
        "GET /filters",
        "GET /filters/check",
        "GET /filters/match",
        "GET /filters/vocabulary",
        "GET /filters/{}",
    ),
    "MESSAGES": (
        "POST /messages",
        "GET /messages",
        "GET /messages/search",
        "GET /messages/requests",
        "GET /messages/{msg}",
        "PATCH /messages/{msg}/request",
        "POST /messages/{msg}/claim",
        "POST /messages/{msg}/read",
        "POST /messages/{msg}/delivered",
        "POST /messages/read",
        "POST /messages/read_all",
        "POST /messages/ack",
        "GET /ideas/{n}/mentions",
        "WS /messages/ws",
    ),
    "THREADS": (
        "GET /threads",
        "POST /threads",
        "GET /threads/{n}",
        "PATCH /threads/{n}",
        "GET /threads/{n}/state",
        "PATCH /threads/{n}/state",
        "POST /threads/{n}/join",
        "POST /threads/{n}/leave",
        "POST /threads/{n}/members",
    ),
    "WAIT": (
        "GET /wait",
        "GET /agents",
        "GET /agents/{self}",
        "GET /agents/{self}/output",
        "GET /agents/{self}/history",
    ),
}
# "NAME:read" keeps only the GET and WS routes of a set.
_FULL_ACCESS = ("READ_IDEAS", "READ_RUNS", "MESSAGES", "THREADS", "WAIT")
ROLE_SETS: dict[str, tuple[str, ...]] = {
    "student": _FULL_ACCESS,
    "postdoc": _FULL_ACCESS,
    "skeptic": ("READ_IDEAS", "READ_RUNS", "WAIT", "MESSAGES:read", "THREADS:read"),
    "reviewer": ("READ_IDEAS", "READ_RUNS", "WAIT"),
    "investigator": ("READ_RUNS", "WAIT"),
}
# Inbox bookkeeping: allowed writes of MESSAGES that name no recipient and are not counted
# against the write limit.
INBOX_ACKS = frozenset(
    {
        "POST /messages/{msg}/read",
        "POST /messages/{msg}/delivered",
        "POST /messages/read",
        "POST /messages/read_all",
        "POST /messages/ack",
    }
)
_TOKENS = {
    "{n}": "(?P<n>[0-9]+)",
    "{msg}": "(?P<msg>(?:msg/(?:[0-9]+/)?)?[0-9]+)",
    "{self}": "(?P<self>[^/]+)",
    "{}": "[^/]+",
}


def _compile(template: str) -> re.Pattern[str]:
    return re.compile(
        "/".join(_TOKENS.get(part) or re.escape(part) for part in template.split("/"))
    )


def normalize(template: str) -> str:
    """Template with every parameter replaced by ``{}`` (to compare with an OpenAPI path)."""
    return re.sub(r"\{[^}]*\}", "{}", template)


def _role_routes(role: str) -> list[tuple[str, re.Pattern[str], str, str]]:
    routes = []
    for entry in ROLE_SETS[role]:
        name, _, mode = entry.partition(":")
        for line in ROUTE_SETS[name]:
            method, template = line.split(" ", 1)
            if mode != "read" or method in ("GET", "WS"):
                routes.append((method, _compile(template), line, name))
    return routes


# role -> [(method, compiled path, "METHOD template", set name)]
ROLE_ROUTES = {role: _role_routes(role) for role in ROLE_SETS}

# ---------------------------------------------------------------------------------------
# Limits and fixed rules
# ---------------------------------------------------------------------------------------
MESSAGE_WRITES_PER_HOUR = 30  # spec Section 6, "Rate and size"
MAX_BODY_BYTES = 256 * 1024  # Proposed: a message is at most a few thousand characters
MAX_JSON_DEPTH = 16  # Proposed: a message body is at most 3 levels deep
MAX_INFLIGHT = 8  # Proposed: requests and sockets held open at once, per agent
MAX_CONNECTIONS = (
    4 * MAX_INFLIGHT
)  # Proposed: open connections per agent socket (idle ones too)
WS_FRAME_BYTES = 64 * 1024  # largest frame an agent may send on the messages socket
_WAIT_GRACE_S = 30  # spec: `wait` is held open up to its timeout + 30 s
_DEFAULT_WAIT_S = 3600  # the server's own default (routes/overview.py:677)
_REQUEST_TIMEOUT_S = 120
_SUN_PATH_BYTES = 107  # sockaddr_un.sun_path holds 108 bytes including the terminator
_FORWARDED_HEADERS = ("accept", "accept-encoding", "if-none-match")
# Hop-by-hop headers (RFC 9110 section 7.6.1), Set-Cookie (the server's browser session) and
# the server's own Server and Date.
_DROPPED_RESPONSE_HEADERS = frozenset(
    "connection keep-alive proxy-authenticate proxy-authorization te trailer "
    "transfer-encoding upgrade set-cookie server date".split()
)
_HIDDEN_FIELDS = frozenset({"as_user", "agent_id"})  # dropped from queries and OpenAPI
# The query parameters the pinned server reads on each write route the tables allow (read from
# the live app's FastAPI dependants, 13 Dec 2026); every other is refused, so a parameter a
# later the_lab.api adds cannot reach a write unchecked. Identity parameters are stripped first.
_WRITE_QUERY: dict[str, frozenset[str]] = {
    "POST /messages": frozenset({"view"}),
    "POST /threads": frozenset({"view"}),
    "PATCH /threads/{n}": frozenset({"view"}),
    "POST /messages/read_all": frozenset({"before_id", "older_than"}),
    "POST /threads/{n}/join": frozenset({"muted"}),
}
_PATH = re.compile(r"/(?:[A-Za-z0-9._~:+-]+(?:/[A-Za-z0-9._~:+-]+)*)?")
# message_refs.py:6-22, without its re.I and Unicode digits (the proxy refuses those forms)
_MESSAGE_REF = re.compile(r"(?:msg/(?:([0-9]+)/)?)?([0-9]+)")
_MENTION = re.compile(r"(?<![\w@])@([a-zA-Z0-9_-]+)\b")  # routes/messages.py:130
# Code the server removes before it looks for mentions (message_refs.py:25-27, ``prose``).
# Removing it can join "@" to a name ("@`x`name"), so the proxy scans the text both ways.
_CODE = re.compile(r"```[\s\S]*?(?:```|$)|~~~[\s\S]*?(?:~~~|$)|`[^`\n]*`")
_TEXT_FIELDS = ("text", "tldr", "title", "summary", "conclusion")
_IDENT = re.compile(r"[A-Za-z0-9_-]{1,64}")


class Refusal(Exception):  # noqa: N818
    # (a refusal is a normal result of the proxy, not an error)
    """A request the proxy will not forward; the answer is ``{"detail": "<rule>: <detail>"}``."""

    def __init__(self, rule: str, detail: str, status: int = 403) -> None:
        super().__init__(f"{rule}: {detail}")
        self.rule, self.detail, self.status = rule, detail, status


@dataclass(frozen=True)
class Agent:
    """One agent as the proxy knows it (spec Section 6, "Sockets" and "Credential").

    Parameters
    ----------
    lab_id : str
        The lab's agent id (Section 0), the HTTP Basic user name and the socket's folder name.
    role : str
        One of ``ROLE_SETS``.
    token : str
        ``state/agents/<lab_id>/proxy_token``: 32 random bytes in hex.
    api_id : str
        The id the visible the_lab.api server gave the agent at registration; the proxy sets it
        as ``X-Agent-Id``.
    """

    lab_id: str
    role: str
    token: str = field(repr=False)
    api_id: str

    def __post_init__(self) -> None:
        if self.role not in ROLE_SETS:
            raise ValueError(f"agent {self.lab_id!r}: unknown role {self.role!r}")
        if not (_IDENT.fullmatch(self.lab_id) and _IDENT.fullmatch(self.api_id)):
            raise ValueError(
                f"agent ids must match {_IDENT.pattern}: {self.lab_id!r}, {self.api_id!r}"
            )
        if not re.fullmatch(r"[0-9a-f]{64}", self.token):
            raise ValueError(f"agent {self.lab_id!r}: the token must be 64 hex digits")


LabTools = Callable[[Agent, str, str, Json], Awaitable[tuple[int, Json]]]


@dataclass
class _Counters:
    """Per-agent mutable state: write times and requests in flight."""

    writes: collections.deque[float] = field(default_factory=collections.deque)
    inflight: int = 0


def _leaves(node: Json) -> Iterator[str]:
    """Every string in a JSON value, keys excluded (no recursion: bodies may be nested deeply)."""
    stack = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            yield item
        elif isinstance(item, dict):
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)


def _names(value: Json, what: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise Refusal("bad_json", f"{what} must be a list of strings")
    return value


def check_humans(mentions: set[str], listing: Json) -> None:
    """Refuse a mention of a human the server knows by name (``messages.py:100-102``).

    Parameters
    ----------
    mentions : set[str]
        Case-folded names a message mentions (from :meth:`Proxy.text_rules`).
    listing : dict or None
        The answer of the server's admin ``GET /api/v1/humans``.
    """
    names = {
        str(h.get("name") or "").casefold() for h in (listing or {}).get("humans", [])
    }
    if mentions & names:
        raise Refusal(
            "no_humans",
            "questions for the professor go through request_professor_meeting",
        )


def _joined(value: Json, name: str) -> Json:
    """Join a ``text`` or ``tldr`` given as a list of words as the server joins it.

    Copy of ``schemas.py:233-255`` (``join_body_words``, ``join_summary_words``): the proxy
    forwards the joined string, so the text it checks is the text the server stores.
    """
    if not isinstance(value, list):
        return value
    if not all(isinstance(word, str) for word in value):
        raise Refusal("bad_json", f"{name} words must be strings")
    if name == "tldr":
        return " ".join(word.strip() for word in value if word.strip())
    parts, previous = [], ""
    for word in filter(None, value):
        if (
            previous
            and not previous.endswith(("\n", "\r"))
            and not word.startswith(("\n", "\r"))
        ):
            parts.append(" ")
        parts.append(word)
        previous = word
    return "".join(parts)


def _without_identity(items: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Drop the identity parameters from a query (spec "Stripped": ``agent_id``, ``as_user``)."""
    return [(key, value) for key, value in items if key.lower() not in _HIDDEN_FIELDS]


def _message_ref(value: Json) -> tuple[int, int | None]:
    """``(message, thread or None)`` of a reference ``5``, ``"5"``, ``"msg/5"`` or ``"msg/3/5"``.

    The server reads the same forms (``message_refs.py:10-22``); the proxy forwards
    ``str(message)`` or ``msg/<thread>/<message>`` rebuilt from the numbers it checked.
    """
    match = _MESSAGE_REF.fullmatch(value) if isinstance(value, str) else None
    message = int(match[2]) if match else value
    thread = int(match[1]) if match and match[1] else None
    if (
        isinstance(message, bool)
        or not isinstance(message, int)
        or message < 1
        or thread == 0
    ):
        raise Refusal(
            "bad_reference", "a message reference must be 5, msg/5 or msg/3/5"
        )
    return message, thread


def _reject_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    keys = [key for key, _ in pairs]
    if len(set(keys)) != len(keys):
        raise ValueError("duplicate key")
    return dict(pairs)


def _reject_constant(name: str) -> None:
    raise ValueError(name)


def _filtered_openapi(spec: dict[str, Any], role: str) -> tuple[bytes, str]:
    """Build the role's trimmed ``/openapi.json`` and its ETag (spec Section 6, "Filtered").

    Keeps the operations in the role's allowlist, drops the ``as_user`` and ``agent_id``
    fields and parameters everywhere, keeps everything else. The bridge makes one tool per
    kept operation that is in its fixed ``INCLUDE`` table (``lab_api_mcp.py:113-177``).
    """
    allowed = {
        (line.split()[0], normalize(line.split()[1]))
        for _, _, line, _ in ROLE_ROUTES[role]
    }
    doc = json.loads(json.dumps(spec))
    paths = {}
    for path, item in doc["paths"].items():
        kept = {
            m: op
            for m, op in item.items()
            if (m.upper(), normalize(path.removeprefix(API))) in allowed
        }
        if path.startswith(API) and kept:
            paths[path] = kept
    doc["paths"] = paths
    stack: list[Any] = [doc]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            if isinstance(node.get("properties"), dict):
                for name in _HIDDEN_FIELDS:
                    node["properties"].pop(name, None)
            if isinstance(node.get("parameters"), list):
                node["parameters"] = [
                    p
                    for p in node["parameters"]
                    if not (isinstance(p, dict) and p.get("name") in _HIDDEN_FIELDS)
                ]
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    body = json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()
    return body, f'"{hashlib.sha256(body).hexdigest()}"'


class _Relay(StreamingResponse):
    """The server's answer, streamed to the agent byte for byte (no decoding, no re-chunking).

    ``upstream`` is closed when the response ends and, through :meth:`Proxy._http`, on every
    other way out. Set-Cookie and other hop-by-hop or server-identifying headers are dropped.
    """

    def __init__(self, upstream: httpx.Response) -> None:
        super().__init__(
            upstream.aiter_raw(),
            status_code=upstream.status_code,
            background=BackgroundTask(upstream.aclose),
        )
        self.upstream = upstream
        self.raw_headers = [
            (key.lower().encode("latin-1"), value.encode("latin-1"))
            for key, value in upstream.headers.multi_items()
            if key.lower() not in _DROPPED_RESPONSE_HEADERS
        ]


class Proxy:
    """The proxy for every agent socket of one lab.

    Parameters
    ----------
    agents : collections.abc.Iterable[Agent]
        Every agent that gets a socket. No id (lab or the_lab.api) may belong to two agents.
        The recipients a message may name are exactly these agents' ids; a lab id is
        forwarded as the agent's the_lab.api id, the only id the server knows.
    upstream_socket : str or pathlib.Path
        The visible the_lab.api server's Unix socket (``<sockets>/thelab.sock``). The proxy
        never connects anywhere else.
    admin_login : tuple[str, str]
        The server's admin user and password (``secrets/thelab_admin``); held only here.
    request_log : pathlib.Path
        ``state/proxy/requests.jsonl``.
    message_max_chars : int
        ``communication.message_max_chars`` of ``lab.yaml``: the longest ``text`` of a write.
    lab_threads : Callable[[], Collection[int]], optional
        The thread ids of lab-managed threads (meetings, key findings, postdoc requests), which
        only lab tools may write (spec Section 6, message rule 3). Default: none.
    lab_tools : LabTools, optional
        ``async (agent, method, path, json_body) -> (status, json_result)``, the handler of
        ``/lab/v1/*`` (Section 5). Default: those paths answer 404.
    on_refusal : Callable[[str, str, str], None], optional
        Called as ``(agent lab id, rule, detail)`` once for every refusal, with that refusal's
        own rule, so the caller can tell an attack from a mistake. It does no grouping: ``serve``
        groups owner events once, keyed (event, agent, rule). It runs in a worker thread, so
        it must be thread-safe (``pings.RefusalMonitor`` is).
    """

    def __init__(
        self,
        agents: Iterable[Agent],
        *,
        upstream_socket: str | Path,
        admin_login: tuple[str, str],
        request_log: Path,
        message_max_chars: int,
        lab_threads: Callable[[], Collection[int]] = lambda: (),
        lab_tools: LabTools | None = None,
        on_refusal: Callable[[str, str, str], None] | None = None,
    ) -> None:
        agents = list(agents)
        if not agents:
            raise ValueError("the proxy needs at least one agent")
        if message_max_chars < 1:
            raise ValueError("message_max_chars must be positive")
        self.agents: dict[str, Agent] = {}
        self._api_ids: dict[
            str, str
        ] = {}  # every id an agent answers to -> its the_lab.api id
        self._roles: set[str] = set()
        self._postdoc: set[str] = set()
        self._counters: dict[str, _Counters] = {}
        self._bound: dict[
            str, asyncio.Future[None]
        ] = {}  # added agent -> its socket's future
        for agent in agents:
            self._register(agent)
        self._pending: asyncio.Queue[tuple[Agent, asyncio.Future[None]]] | None = (
            None  # set by serve_proxy
        )
        self._max_chars = message_max_chars
        self._socket = str(upstream_socket)
        self._basic = (
            "Basic " + base64.b64encode(":".join(admin_login).encode()).decode()
        )
        self._client = httpx.AsyncClient(
            transport=httpx.AsyncHTTPTransport(
                uds=self._socket, limits=httpx.Limits(max_connections=256)
            ),
            base_url="http://localhost",
            headers={"Authorization": self._basic},
            trust_env=False,
            follow_redirects=False,
            # The server sets a browser-session cookie on every admin answer (browser_security.py:136);
            # one shared cookie jar would carry it from one agent's request to the next.
            event_hooks={"request": [_drop_cookies]},
        )
        self._log = JsonlLog(request_log)
        self._lab_threads, self._lab_tools = lab_threads, lab_tools
        self._on_refusal = on_refusal
        self._refusals: set[asyncio.Future[None]] = (
            set()
        )  # callbacks running in worker threads
        self._write_lock = threading.Lock()
        self._openapi: dict[str, tuple[bytes, str]] = {}

    def __repr__(self) -> str:
        return f"Proxy(agents={sorted(self.agents)}, upstream={self._socket!r})"

    def _register(self, agent: Agent | None, drop: str | None = None) -> None:
        """Make the proxy know ``agent`` (no id, lab or the_lab.api, may belong to two agents), or forget the agent ``drop``.

        Every map is built anew from the agents and assigned whole, never changed in place:
        the lab tools' threads iterate them (``text_rules``), and a change in place could
        raise "dictionary changed size during iteration" there.
        """
        agents = {k: v for k, v in self.agents.items() if k != drop}
        if agent is not None:
            if clash := {agent.lab_id, agent.api_id} & self._api_ids.keys():
                raise ValueError(f"the id {sorted(clash)[0]!r} belongs to two agents")
            agents[agent.lab_id] = agent
        idents = {a.lab_id: (a.lab_id, a.api_id) for a in agents.values()}
        self._counters = {n: self._counters.get(n) or _Counters() for n in agents}
        self._api_ids = {i: agents[n].api_id for n, ids in idents.items() for i in ids}
        self._roles = {a.role for a in agents.values()}
        self._postdoc = {i for n, ids in idents.items() if agents[n].role == "postdoc" for i in ids}  # fmt: skip
        self.agents = agents

    async def add_agent(self, agent: Agent) -> None:
        """Give a new agent its socket while the proxy runs (a student made by ``replace``); return when it is bound.

        The agent's ids must be new (the same rule as at construction). The recipients a
        message may name include the new agent from then on. A call whose socket cannot be
        made leaves the proxy as it was and raises, so the owner may try again. The call is
        repeatable: for an agent that is registered already it returns at once if its socket
        is bound, and otherwise waits for the socket the first call asked for (a call that
        gave up waiting does not cancel that, so a late bind is not lost).

        Raises
        ------
        RuntimeError
            If :func:`serve_proxy` is not running.
        ValueError
            If an id of ``agent`` belongs to another agent.
        OSError
            If the socket's folder or the socket cannot be made.
        """
        if self._pending is None:
            raise RuntimeError("the proxy is not serving: no socket can be added")
        if self.agents.get(agent.lab_id) != agent:
            self._register(agent)
            self._bound[agent.lab_id] = asyncio.get_running_loop().create_future()
            self._pending.put_nowait((agent, self._bound[agent.lab_id]))
        if (
            agent.lab_id in self._bound
        ):  # an agent of the cold start has no future: it is bound
            try:
                await asyncio.shield(self._bound[agent.lab_id])
            except Exception:
                self._bound.pop(agent.lab_id, None)
                self._register(None, drop=agent.lab_id)
                raise

    def app(self, agent: Agent) -> Callable[[Scope, Receive, Send], Awaitable[None]]:
        """Return the ASGI application of one agent's socket."""
        if self.agents.get(agent.lab_id) is not agent:
            raise ValueError(f"{agent.lab_id!r} is not an agent of this proxy")

        async def asgi(scope: Scope, receive: Receive, send: Send) -> None:
            if scope["type"] == "http":
                await self._http(agent, scope, receive, send)
            elif scope["type"] == "websocket":
                await self._websocket(agent, scope, receive, send)

        return asgi

    async def refresh_openapi(self) -> None:
        """Fetch the server's ``/openapi.json`` with the admin login and rebuild every role's copy.

        Called at start and whenever ``serve`` restarts the visible server (spec Section 6).
        """
        response = await self._client.get("/openapi.json")
        response.raise_for_status()
        spec = response.json()
        self._openapi = {role: _filtered_openapi(spec, role) for role in ROLE_ROUTES}

    def charge_write(self, agent: Agent) -> None:
        """Count one the_lab.api message write of ``agent`` against its limit of :data:`MESSAGE_WRITES_PER_HOUR` an hour.

        The one counter of spec Sec. 6 ("Rate and size"): the proxy calls it for a message the
        agent sends, and ``serve`` lends it to the lab tools, which call it for a message they
        post for the agent (``request_postdoc`` and so on). Thread-safe, because the lab tools
        run in worker threads.

        Raises
        ------
        Refusal
            ``rate_limit``, if the agent has made that many writes in the last hour (nothing counted).
        """
        with self._write_lock:
            window, now = self._counters[agent.lab_id].writes, time.monotonic()
            while window and now - window[0] > 3600:
                window.popleft()
            if len(window) >= MESSAGE_WRITES_PER_HOUR:
                raise Refusal(
                    "rate_limit",
                    f"at most {MESSAGE_WRITES_PER_HOUR} message writes per hour",
                )
            window.append(now)

    async def close(self) -> None:
        """Wait for the ``on_refusal`` callbacks still running in worker threads, then close the upstream client and the log.

        A request cancelled at shutdown cannot stop its callback's thread, which writes the
        event journal; the journal must not be closed under it.
        """
        await asyncio.gather(*self._refusals, return_exceptions=True)
        await self._client.aclose()
        self._log.close()

    # ----------------------------------------------------------------------------------
    # Checks shared by HTTP requests and WebSocket upgrades
    # ----------------------------------------------------------------------------------
    def _admit(
        self, agent: Agent, scope: Scope, method: str, headers: Headers
    ) -> tuple[str, tuple[str, re.Pattern[str], str, str] | None, re.Match[str] | None]:
        """Framing, path, credential and route checks. Returns ``(path, route, match)``.

        ``route`` and ``match`` are ``None`` for the paths the proxy answers itself
        (``GET /openapi.json`` and ``/lab/v1/*``).

        Raises
        ------
        Refusal
            For the first check that fails, in the order framing, path, credential, route.
        """
        # Request smuggling (RFC 9112 section 6.3): exactly one length and no transfer coding.
        # The proxy rebuilds every upstream request, so no client framing is ever forwarded.
        lengths = headers.getlist("content-length")
        if (
            headers.getlist("transfer-encoding")
            or len(lengths) > 1
            or not all(v.isascii() and v.isdigit() for v in lengths)
        ):
            raise Refusal(
                "framing",
                "send at most one numeric Content-Length and no Transfer-Encoding",
            )
        try:
            path = scope["raw_path"].decode("ascii")
        except (KeyError, AttributeError, UnicodeDecodeError):
            path = ""
        if not _PATH.fullmatch(path) or {".", ".."} & set(path.split("/")):
            raise Refusal(
                "bad_path", "the path has an encoded, empty, dot or unusual segment"
            )
        # The credential: both comparisons always run, in constant time (spec Section 6).
        try:
            authorization = headers.get("authorization", "")
            if not authorization.startswith("Basic "):
                raise ValueError("not Basic")
            user, _, token = (
                base64.b64decode(authorization[6:], validate=True)
                .decode()
                .partition(":")
            )
        except (ValueError, binascii.Error):
            raise Refusal("auth", "HTTP Basic credentials are required", 401) from None
        right_user = secrets.compare_digest(user.encode(), agent.lab_id.encode())
        right_token = secrets.compare_digest(token.encode(), agent.token.encode())
        if not (right_user and right_token):
            raise Refusal(
                "auth", "the credential does not belong to this socket's agent"
            )
        if (path == "/openapi.json" and method == "GET") or path.startswith("/lab/v1/"):
            return path, None, None
        for route in ROLE_ROUTES[agent.role]:
            if (
                route[0] == method
                and path.startswith(API)
                and (match := route[1].fullmatch(path[len(API) :]))
            ):
                own = match.groupdict().get("self")
                if own is None or own in (agent.lab_id, agent.api_id):
                    return path, route, match
        raise Refusal(
            "route", f"{method} {path[:100]} is not allowed for role {agent.role}"
        )

    async def _record(
        self,
        agent: Agent,
        scope: Scope,
        method: str,
        status: int,
        rule: str | None,
        sha: str | None,
    ) -> bool:
        """Append one line to the request log (spec Section 6); ``False`` if it cannot be written.

        ``rule`` is the proxy's own refusal rule or, for a refused lab tool call, the ``code`` of
        its result (never the reason: the log is not filtered by viewer).
        """
        line = {
            "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "agent": agent.lab_id,
            "method": method[:16],
            "path": (scope.get("raw_path") or b"").decode("ascii", "backslashreplace")[
                :512
            ],
            "status": status,
            "body_sha256": sha,
            "refused_rule": rule,
        }
        try:
            await asyncio.to_thread(self._log.append, line)
        except OSError:
            logger.exception("request log write failed")
            return False
        return True

    # ----------------------------------------------------------------------------------
    # HTTP
    # ----------------------------------------------------------------------------------
    async def _http(
        self, agent: Agent, scope: Scope, receive: Receive, send: Send
    ) -> None:
        """One HTTP request: admit, read, answer or forward, log, then send the answer."""
        request, method = Request(scope, receive), scope["method"]
        state, sha, rule, held = self._counters[agent.lab_id], None, None, False
        try:
            try:
                path, route, match = self._admit(agent, scope, method, request.headers)
                if state.inflight >= MAX_INFLIGHT:
                    raise Refusal(
                        "concurrency", f"at most {MAX_INFLIGHT} requests at once"
                    )
                state.inflight, held = state.inflight + 1, True
                body = await self._read_body(request)
                sha = hashlib.sha256(body).hexdigest()
                parsed = self._parse_json(body, request.headers, method)
                if route is None:
                    response, rule = await self._answer_locally(
                        agent, path, method, request, parsed
                    )
                else:
                    response = await self._forward(
                        agent, route, match, request, receive, parsed
                    )
            except Exception as error:
                if not isinstance(error, Refusal):
                    logger.exception("proxy error")
                    error = Refusal("internal", "the proxy failed on this request", 500)
                refusal, rule = error, error.rule
                challenge = (
                    {"WWW-Authenticate": 'Basic realm="lab"'}
                    if refusal.status == 401
                    else None
                )
                response = JSONResponse(
                    {"detail": f"{refusal.rule}: {refusal.detail}"},
                    refusal.status,
                    challenge,
                )
                if refusal.status < 500:
                    await self._ping(agent.lab_id, refusal)
            # No record on disk, no answer (spec Section 9, "Order").
            if not await self._record(
                agent, scope, method, response.status_code, rule, sha
            ):
                response = JSONResponse(
                    {"detail": "log: the request log cannot be written"}, 503
                )
            await response(scope, receive, send)
        finally:
            state.inflight -= held
            if isinstance(locals().get("response"), _Relay):
                await response.upstream.aclose()

    async def _read_body(self, request: Request) -> bytes:
        declared = request.headers.get("content-length")
        if declared is not None and int(declared) > MAX_BODY_BYTES:
            raise Refusal(
                "body_too_large", f"a body may be at most {MAX_BODY_BYTES} bytes"
            )
        chunks, total = [], 0
        async for chunk in request.stream():
            total += len(chunk)
            if total > MAX_BODY_BYTES:
                raise Refusal(
                    "body_too_large", f"a body may be at most {MAX_BODY_BYTES} bytes"
                )
            chunks.append(chunk)
        return b"".join(chunks)

    def _parse_json(
        self, body: bytes, headers: Headers, method: str
    ) -> dict[str, Any] | None:
        """Parse the body as one JSON object (``None`` if empty); duplicate keys and NaN are refused."""
        if not body:
            return None
        if method == "GET" or not headers.get("content-type", "").lower().startswith(
            "application/json"
        ):
            raise Refusal("bad_json", "only a JSON body on a write is accepted")
        try:
            value = json.loads(
                body.decode(),
                object_pairs_hook=_reject_duplicates,
                parse_constant=_reject_constant,
            )
        except (ValueError, RecursionError):
            raise Refusal("bad_json", "the body is not valid JSON") from None
        if not isinstance(value, dict):
            raise Refusal("bad_json", "the body must be a JSON object")
        pending = [(value, 1)]
        while pending:
            node, depth = pending.pop()
            if depth > MAX_JSON_DEPTH:
                raise Refusal(
                    "bad_json", f"nesting is limited to {MAX_JSON_DEPTH} levels"
                )
            if isinstance(node, dict | list):
                pending.extend(
                    (child, depth + 1)
                    for child in (node.values() if isinstance(node, dict) else node)
                )
        return value

    async def _answer_locally(
        self,
        agent: Agent,
        path: str,
        method: str,
        request: Request,
        body: dict[str, Any] | None,
    ) -> tuple[Response, str | None]:
        """``GET /openapi.json`` (filtered, never forwarded) and ``/lab/v1/*`` (Section 5).

        Returns the answer and the rule for the request log: the ``code`` of a lab tool's refusal
        (an ordinary 200 result whose ``ok`` is false), else ``None``. Only the code, never the reason.
        An investigator's refusal is logged as ``None``: its code can tell of a hidden request
        (``duplicate_open`` of a ``hidden_patch_run``), and the log is read for the digest and the
        agents page, which agents and the stand-in see (D-260).
        """
        if path == "/openapi.json":
            if not self._openapi:
                await self.refresh_openapi()
            document, etag = self._openapi[agent.role]
            wanted = {
                tag.strip().removeprefix("W/")
                for tag in request.headers.get("if-none-match", "").split(",")
            }
            if etag in wanted:
                return Response(status_code=304, headers={"ETag": etag}), None
            return (
                Response(
                    document, media_type="application/json", headers={"ETag": etag}
                ),
                None,
            )
        if self._lab_tools is None:
            return JSONResponse({"detail": "lab_tools: not available"}, 404), None
        status, result = await self._lab_tools(agent, method, path, body)
        refused = result.get("code") if result.get("ok") is False and agent.role != "investigator" else None  # fmt: skip
        return JSONResponse(result, status), refused

    async def _forward(
        self,
        agent: Agent,
        route: tuple[str, re.Pattern[str], str, str],
        match: re.Match[str],
        request: Request,
        receive: Receive,
        body: dict[str, Any] | None,
    ) -> Response:
        """Apply the message rules and the write limit, set the identity, send, stream back."""
        method, _, line, set_name = route
        query = _without_identity(request.query_params.multi_items())
        extra = {key for key, _ in query} - _WRITE_QUERY.get(line, frozenset())
        if method not in ("GET", "HEAD") and extra:
            raise Refusal(
                "bad_query", f"{line} takes no query parameter {min(extra)[:50]!r}"
            )
        timeout = _REQUEST_TIMEOUT_S
        if line == "GET /wait":  # spec: held open up to its timeout + 30 s
            try:
                wait = float(dict(query).get("timeout", _DEFAULT_WAIT_S))
            except ValueError:
                wait = math.nan
            if not math.isfinite(wait) or wait < 0:
                raise Refusal(
                    "bad_query", "timeout must be a non-negative number of seconds"
                )
            timeout = wait + _WAIT_GRACE_S
        if body is not None:
            body.pop(
                "as_user", None
            )  # spec "Stripped"; also inert, X-Agent-Id is always set
        if (
            set_name in ("MESSAGES", "THREADS")
            and method != "GET"
            and line not in INBOX_ACKS
        ):
            await self._message_rules(agent, line, match, body or {})
            self.charge_write(agent)
        # The path is rebuilt from what was checked: the caller's own record by its the_lab.api
        # id, a message reference in its canonical form (5 or msg/3/5).
        path, groups = request.scope["raw_path"].decode("ascii"), match.groupdict()
        if groups.get("msg") is not None:
            number, thread = _message_ref(groups["msg"])
            groups["msg"] = f"msg/{thread}/{number}" if thread else str(number)
        if groups.get("self") is not None:
            groups["self"] = agent.api_id
        for group, value in groups.items():  # a route has at most one such group
            if value is not None and group in ("self", "msg"):
                start, end = len(API) + match.start(group), len(API) + match.end(group)
                path = path[:start] + value + path[end:]
        # Only these client headers go on; the identity is the proxy's (spec "Overwritten").
        headers = {
            name: request.headers[name]
            for name in _FORWARDED_HEADERS
            if name in request.headers
        }
        headers["X-Agent-Id"] = agent.api_id
        if body is not None:
            headers["Content-Type"] = "application/json"
        upstream_request = self._client.build_request(
            method,
            path,
            params=query,
            headers=headers,
            content=None if body is None else json.dumps(body).encode(),
            timeout=httpx.Timeout(timeout, connect=10),
        )
        sending = asyncio.ensure_future(
            self._client.send(upstream_request, stream=True)
        )
        gone = asyncio.ensure_future(_client_gone(receive))
        await asyncio.wait({sending, gone}, return_when=asyncio.FIRST_COMPLETED)
        gone.cancel()
        if (
            not sending.done()
        ):  # the agent hung up while the server still held the request
            sending.cancel()
            return Response(status_code=499)
        try:
            return _Relay(sending.result())
        except httpx.HTTPError as error:
            logger.warning("upstream request failed: %r", error)
            return JSONResponse(
                {"detail": "upstream: the lab server did not answer"}, 502
            )

    # ----------------------------------------------------------------------------------
    # Message rules (spec Section 6, "Message rules")
    # ----------------------------------------------------------------------------------
    async def _admin_get(self, path: str) -> Json:
        """One admin read of the visible server (no ``X-Agent-Id``, so it sees every message)."""
        try:
            response = await self._client.get(f"{API}{path}", timeout=10)
            if response.status_code == 404:
                return None
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError):
            raise Refusal(
                "rule_check_failed", "the lab server could not answer a rule check", 502
            ) from None

    def text_rules(self, agent: Agent, body: dict[str, Any]) -> set[str]:
        """Refuse a message body whose text is too long or breaks a mention rule; return the names it mentions that are not agents of this lab.

        The size and mention part of spec Section 6, "Message rules" (1, 2 and 4), shared by
        :meth:`_message_rules` (agent requests) and the lab tools (``Messenger``), so a message
        a tool posts for an agent obeys what a message the agent sends obeys. The caller then
        passes the returned names to :func:`check_humans` with the server's list of humans,
        which it reads itself (the proxy asynchronously, a tool with its own client).

        Raises
        ------
        Refusal
            ``bad_json`` (a text field that is not a string), ``message_size``, or
            ``postdoc_unreachable`` (a student mentions the postdoc).
        """
        student = agent.role == "student"
        for name in _TEXT_FIELDS:
            # After the join above every text field must be a string (or absent), so no
            # field escapes the size and mention checks; the server's schemas take only
            # strings for title, summary and conclusion (schemas.py:188, 381, 417-425).
            if body.get(name) is not None and not isinstance(body[name], str):
                raise Refusal("bad_json", f"{name} must be a string")
            if isinstance(body.get(name), str) and len(body[name]) > self._max_chars:
                raise Refusal(
                    "message_size",
                    f"{name} may be at most {self._max_chars} characters",
                )
        # Mentions, as the server finds them (routes/messages.py:130, :253-257, :972) and in
        # every string as sent; compared case-blind, which is never narrower than the server.
        texts = [*_leaves(body)]
        if all(isinstance(body.get(name, ""), str) for name in ("text", "tldr")):
            text, tldr = body.get("text") or "", body.get("tldr") or ""
            texts += [f"{text.strip() or tldr.strip()}\n{tldr}", f"{text}\n{tldr}"]
        mentions = {
            name.casefold()
            for item in texts
            for variant in (item, _CODE.sub("", item))
            for name in _MENTION.findall(variant)
        }
        if student and mentions & {i.casefold() for i in self._postdoc | {"postdoc"}}:
            raise Refusal("postdoc_unreachable", "students cannot mention the postdoc")
        return mentions - {i.casefold() for i in self._api_ids}

    async def _message_rules(
        self, agent: Agent, line: str, match: re.Match[str], body: dict[str, Any]
    ) -> None:
        """Refuse a message or thread write that breaks a message rule; return if it is fine.

        The spec's numbering: 1 no humans (every role); 2 students cannot reach the postdoc;
        3 lab-managed threads (every role); 4 size (the rate limit is in ``_forward``).
        Beyond the spec (**Proposed**, the safer reading): a recipient must be an agent of this
        lab, a student may not ``announce``, a write into a thread with a human member is
        refused, and every message reference must be in the strict forms of ``_message_ref``.

        ``body`` is rewritten in place to what was checked: recipients as the_lab.api ids,
        ``to`` as ``agent:<id>`` or ``thread:<n>``, message references rebuilt from their
        numbers, and ``text`` and ``tldr`` joined as the server joins them.
        """
        student = agent.role == "student"

        def recipient(raw: str) -> str:
            """Check one named recipient; return its the_lab.api id (forwarded in its place)."""
            name = (
                raw.strip().removeprefix("@").removeprefix("agent:")
            )  # messages.py:122
            if name == "user" or name.startswith("user:"):
                raise Refusal(
                    "no_humans",
                    "questions for the professor go through request_professor_meeting",
                )
            if name not in self._api_ids:
                raise Refusal(
                    "unknown_recipient", f"{name[:50]!r} is not an agent of this lab"
                )
            if student and name in self._postdoc:
                raise Refusal(
                    "postdoc_unreachable", "students cannot reach the postdoc"
                )
            return self._api_ids[name]

        request_field = body.get("request")
        if request_field is not None and not isinstance(request_field, dict):
            raise Refusal("bad_json", "request must be an object")
        for holder, name in (
            (body, "notify"),
            (request_field or {}, "responders"),
            (body, "members"),
            (body, "agent_ids"),
        ):
            if holder.get(name) is not None:
                holder[name] = [recipient(raw) for raw in _names(holder[name], name)]
        threads: list[int] = []  # each a thread id, which is its root message's id
        messages: list[tuple[int, int | None]] = []  # (message, thread named with it)
        to = body.get("to")
        if to is not None:
            if not isinstance(to, str):
                raise Refusal("bad_json", "to must be a string")
            kind, sep, rest = to.partition(":")
            if to == "all":
                if student:
                    raise Refusal(
                        "postdoc_unreachable",
                        "students cannot address 'all', which includes the postdoc",
                    )
            elif sep and kind == "role":
                if rest not in self._roles:
                    raise Refusal(
                        "unknown_recipient", "to names a role that no agent has"
                    )
                if student and rest == "postdoc":
                    raise Refusal(
                        "postdoc_unreachable",
                        "students cannot address the postdoc's role",
                    )
            elif sep and kind == "thread":
                if not (rest.isascii() and rest.isdigit() and int(rest) > 0):
                    raise Refusal(
                        "bad_reference", "thread:<id> needs a positive number"
                    )
                threads.append(int(rest))
                body["to"] = f"thread:{int(rest)}"
            else:  # routes/messages.py:110-115 reads "agent:<id>" and a bare id alike
                body["to"] = "agent:" + recipient(
                    rest if sep and kind == "agent" else to
                )
        # The server's schema reads announce as a lax bool ("true", 1 and "on" mean True,
        # schemas.py:398), so only a JSON boolean is let through, and checked as sent.
        if body.get("announce") is not None and not isinstance(body["announce"], bool):
            raise Refusal("bad_json", "announce must be true or false")
        if student and body.get("announce") is True:
            raise Refusal(
                "postdoc_unreachable",
                "announce sends the thread to all agents, the postdoc included",
            )
        for name in ("text", "tldr"):
            if name in body:
                body[name] = _joined(body[name], name)
        if unknown := self.text_rules(agent, body):
            check_humans(unknown, await self._admin_get("/humans"))
        for name in ("in_reply_to", "answers"):
            if body.get(name) is not None:
                number, thread = _message_ref(body[name])
                messages.append((number, thread))
                body[name] = f"msg/{thread}/{number}" if thread else number
        thread_id = body.get("thread_id")
        if thread_id is not None:
            if (
                isinstance(thread_id, bool)
                or not isinstance(thread_id, int)
                or thread_id < 1
            ):
                raise Refusal("bad_reference", "thread_id must be a positive integer")
            threads.append(thread_id)
        if (reference := match.groupdict().get("msg")) is not None:  # claim, request
            messages.append(_message_ref(reference))
        if (number := match.groupdict().get("n")) is not None:  # /threads/{n}/...
            threads.append(int(number))
        # A thread id is checked as itself (a non-root message id is a thread of its own to the
        # server, messages.py:1043-1054) and as the thread its message is in, the safer reading.
        keys = set(threads)
        for number, thread in messages + [(t, None) for t in threads]:
            message = (await self._admin_get(f"/messages/{number}")) or {}
            key = message.get("thread_id") or number  # messages.py:933, thread_key
            if thread is not None and thread != key:
                raise Refusal(
                    "bad_reference", f"message {number} is not in thread {thread}"
                )
            named = (number, thread) in messages
            if named and student and message.get("from_agent") in self._postdoc:
                raise Refusal(
                    "postdoc_unreachable",
                    "students cannot answer or claim the postdoc's messages",
                )
            keys.add(key)
        lab = set(self._lab_threads())
        for key in keys:
            if key in lab:
                raise Refusal(
                    "lab_thread", "lab-managed threads are written only by lab tools"
                )
            members = {
                m.get("agent_id", "")
                for m in ((await self._admin_get(f"/threads/{key}")) or {}).get(
                    "members", []
                )
            }
            if any(
                member == "user" or member.startswith("user:") for member in members
            ):
                raise Refusal("no_humans", "this thread has a human member")
            if student and members & self._postdoc:
                raise Refusal(
                    "postdoc_unreachable", "this thread has the postdoc as a member"
                )

    # ----------------------------------------------------------------------------------
    # WebSocket: /api/v1/messages/ws
    # ----------------------------------------------------------------------------------
    async def _websocket(
        self, agent: Agent, scope: Scope, receive: Receive, send: Send
    ) -> None:
        """Admit the upgrade, then pass the server's frames to the agent and nothing back.

        The socket is one-way: the server reads client frames only to refresh its
        "listening" mark and discards them (``private_app.py:1462-1468``), and its own ping
        loop refreshes that mark every 30 s (``:1470-1485``), so no client frame is ever
        forwarded. Client frames (at most ``WS_FRAME_BYTES``, uvicorn's ``ws_max_size``) are
        read and dropped, only to notice when the agent leaves.
        """
        ws, state = WebSocket(scope, receive, send), self._counters[agent.lab_id]
        try:
            _, route, _ = self._admit(agent, scope, "WS", ws.headers)
            if route is None:
                raise Refusal("route", "no WebSocket at this path")
            if state.inflight >= MAX_INFLIGHT:
                raise Refusal("concurrency", f"at most {MAX_INFLIGHT} requests at once")
        except Refusal as refusal:
            await self._ping(agent.lab_id, refusal)
            await self._record(agent, scope, "WS", 403, refusal.rule, None)
            with contextlib.suppress(*_CLIENT_GONE):
                await ws.close(code=1008)
            return
        state.inflight += (
            1  # before any await, so parallel upgrades cannot pass the cap
        )
        try:
            if not await self._record(agent, scope, "WS", 101, None, None):
                with contextlib.suppress(*_CLIENT_GONE):
                    await ws.close(code=1011)
                return
            query = _without_identity(ws.query_params.multi_items())
            async with unix_connect(
                self._socket,
                f"ws://localhost{API}/messages/ws"
                + (f"?{urlencode(query)}" if query else ""),
                # The proxy's identity replaces the client's header and ?agent_id= (spec "Overwritten").
                additional_headers={
                    "Authorization": self._basic,
                    "X-Agent-Id": agent.api_id,
                },
                max_size=None,
                open_timeout=10,
            ) as upstream:
                await ws.accept()

                async def to_client() -> None:
                    async for frame in upstream:
                        await (
                            ws.send_text(frame)
                            if isinstance(frame, str)
                            else ws.send_bytes(frame)
                        )

                async def until_client_leaves() -> None:
                    while (await ws.receive())["type"] == "websocket.receive":
                        pass

                tasks = [
                    asyncio.ensure_future(to_client()),
                    asyncio.ensure_future(until_client_leaves()),
                ]
                await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
        except (
            OSError,
            TimeoutError,
            websockets.exceptions.WebSocketException,
        ) as error:
            logger.warning("upstream websocket failed: %r", error)
        finally:
            state.inflight -= 1
            with contextlib.suppress(*_CLIENT_GONE):
                await ws.close()

    # ----------------------------------------------------------------------------------
    # Refusal events (spec Section 6, "Request log and refused attempts")
    # ----------------------------------------------------------------------------------
    async def _ping(self, lab_id: str, refusal: Refusal) -> None:
        """Report one refusal, with its own rule, to ``on_refusal``; a failing callback is logged.

        The callback runs in a worker thread (it writes the event journal with ``fsync`` and
        may pause an agent), so a slow one delays only this agent's refused request, never
        the event loop that serves every other agent. The thread is kept in ``_refusals``
        until it ends, so :meth:`close` can wait for it even if this request is cancelled.
        """
        if self._on_refusal is None:
            return
        work = asyncio.ensure_future(
            asyncio.to_thread(self._on_refusal, lab_id, refusal.rule, refusal.detail)
        )
        self._refusals.add(work)
        work.add_done_callback(self._refusals.discard)
        try:
            await asyncio.shield(work)
        except Exception:
            logger.exception("on_refusal failed")


async def _drop_cookies(request: httpx.Request) -> None:
    request.headers.pop("cookie", None)


async def _client_gone(receive: Receive) -> None:
    """Return when the agent's connection closes (the request body has been read already)."""
    while (await receive())["type"] != "http.disconnect":
        pass


class _Connection(H11Protocol):
    """uvicorn's HTTP/1.1 connection, closed at once beyond ``MAX_CONNECTIONS`` on its socket.

    Each agent socket has its own server and so its own set of connections: an agent that
    opens many idle connections (uvicorn sets no timeout before the first request) uses up
    its own share only, not the file descriptors of ``serve``.
    """

    def connection_made(self, transport: asyncio.Transport) -> None:  # type: ignore[override]
        super().connection_made(transport)
        if len(self.connections) > MAX_CONNECTIONS:
            transport.close()


class _Server(uvicorn.Server):
    """A uvicorn server that leaves signal handling to the process that embeds it."""

    def capture_signals(self) -> contextlib.AbstractContextManager[None]:
        return contextlib.nullcontext()


async def serve_unix(
    app: Callable[[Scope, Receive, Send], Awaitable[None]],
    path: Path,
    bound: asyncio.Future[None] | None = None,
) -> None:
    """Serve an ASGI application on the Unix socket ``path`` (mode 0600) until cancelled, then remove the socket.

    A cancel makes the server shut down gracefully: it stops accepting, and returns once the
    requests in flight have ended or the graceful-shutdown timeout set below has passed, when it
    cancels them.

    Used for every agent's proxy socket and for the control socket. ``bound`` is resolved
    once the socket is bound. The socket is bound under a name of the same length that
    ends in ``~``, set to mode 0600 and made to listen, and only then linked to ``path``
    (D-187): ``bind`` makes the file before ``listen``, and a client that connects in
    between (``serve`` and the tests wait for ``path.is_socket()``) is refused.

    Raises
    ------
    ValueError
        If ``path`` is longer than a Unix socket path may be, or its name ends in ``~``.
    """
    if len(os.fsencode(path)) > _SUN_PATH_BYTES:
        raise ValueError(f"{path} is longer than {_SUN_PATH_BYTES} bytes")
    if path.is_socket():
        path.unlink()
    building = path.with_name(path.name[:-1] + "~")  # same length (the limit above)
    if building == path:
        raise ValueError(f"{path} ends in '~', the mark of a socket being set up")
    if building.is_socket():
        building.unlink()  # left by a crash; anything else there is not ours
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server = _Server(uvicorn.Config(
        app, http=_Connection, ws_max_size=WS_FRAME_BYTES, lifespan="off", access_log=False,
        log_level="warning", server_header=False, timeout_graceful_shutdown=5,
    ))  # fmt: skip
    made = False  # a path that is not ours (bind failed) is never removed
    try:
        sock.bind(str(building))
        try:
            building.chmod(0o600)
            sock.listen()  # uvicorn's own ``listen`` sets the backlog
            os.link(
                building, path
            )  # fails if ``path`` exists, as ``bind`` would; ``rename`` would replace it
            made = True
        finally:
            building.unlink(missing_ok=True)
        if bound is not None and not bound.done():
            bound.set_result(None)
        serving = asyncio.ensure_future(server.serve(sockets=[sock]))
        try:
            await asyncio.shield(serving)
        except asyncio.CancelledError:
            # uvicorn's own shutdown ends the connections and waits for the requests in
            # flight (at most ``timeout_graceful_shutdown`` seconds); a plain cancel would
            # leave them running beside the code that follows.
            server.should_exit = True
            await serving
            raise
    except BaseException as error:
        if bound is not None and not bound.done():
            bound.set_exception(error)
        raise
    finally:
        server.should_exit = True
        sock.close()
        if made:
            path.unlink(missing_ok=True)


async def serve_proxy(proxy: Proxy, sockets: Path) -> None:
    """Serve every agent of ``proxy`` on ``<sockets>/agents/<lab id>/proxy.sock`` until cancelled.

    Each agent's folder is made with mode 0700 (spec Section 1.2) and must belong to this user;
    each socket gets mode 0600. The OpenAPI copies are fetched first, so a server that is not
    up fails here and not at the first agent request. An agent added later with
    :meth:`Proxy.add_agent` gets its socket while this runs; if that socket cannot be made,
    the error goes to the waiting call, is logged here, and the proxy goes on. A failure of an
    agent of the cold start, or of any agent once its socket is bound, ends this function.

    Parameters
    ----------
    proxy : Proxy
        The proxy to serve.
    sockets : pathlib.Path
        The sockets folder (``/tmp/ar-<16 hex>``), which must exist.

    Raises
    ------
    PermissionError
        If an agent folder is not a real folder of this user with mode 0700.
    ValueError
        If a socket path is longer than a Unix socket path may be.
    """
    await proxy.refresh_openapi()
    (sockets / "agents").mkdir(mode=0o700, exist_ok=True)

    async def one(agent: Agent, bound: asyncio.Future[None] | None = None) -> None:
        folder = sockets / "agents" / agent.lab_id
        try:
            folder.mkdir(mode=0o700, exist_ok=True)
            info = folder.lstat()
            if (
                not stat.S_ISDIR(info.st_mode)
                or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o700
            ):
                raise PermissionError(
                    f"{folder} must be a real folder of this user with mode 0700"
                )
            await serve_unix(proxy.app(agent), folder / "proxy.sock", bound)
        except BaseException as error:
            if bound is not None and not bound.done():
                bound.set_exception(
                    error
                )  # the folder failed; serve_unix settles its own failures
            if isinstance(error, Exception) and bound is not None and not bound.cancelled() and bound.exception() is not None:  # fmt: skip
                logger.error("%s: no proxy socket: %s", agent.lab_id, error)
                return  # never bound: only the add_agent waiting for it fails
            raise

    proxy._pending = asyncio.Queue()
    tasks = {asyncio.create_task(one(agent)) for agent in proxy.agents.values()}
    new = asyncio.create_task(proxy._pending.get())
    try:
        while True:
            done, _ = await asyncio.wait(
                {new, *tasks}, return_when=asyncio.FIRST_COMPLETED
            )
            for task in done:
                if task is new:
                    tasks.add(asyncio.create_task(one(*task.result())))
                    new = asyncio.create_task(proxy._pending.get())
                else:
                    task.result()  # an agent's server ended: raises its error
                    tasks.discard(task)
    finally:
        queue, proxy._pending = proxy._pending, None
        waiting = (
            [] if not new.done() or new.cancelled() else [new.result()]
        )  # taken from the queue, not yet served
        waiting += [queue.get_nowait() for _ in range(queue.qsize())]
        for _, bound in waiting:  # an add_agent still waiting must not wait for ever
            if not bound.done():
                bound.set_exception(RuntimeError("the proxy stopped"))
        for task in (new, *tasks):
            task.cancel()
        await asyncio.gather(new, *tasks, return_exceptions=True)
