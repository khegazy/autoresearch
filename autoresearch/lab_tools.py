"""The lab tools' transport: ``GET /lab/v1/tools`` and ``POST /lab/v1/tools/<name>`` (spec Section 5.1).

The proxy hands every ``/lab/v1/*`` request to one :data:`~autoresearch.proxy.LabTools`
handler, which :func:`make_handler` builds from a list of :class:`Tool` objects. A tool is
a name, the roles that may call it, the phase it belongs to, a pydantic input model (which
refuses unknown fields) and a function. The handler does what Section 5.1 says every tool
shares, so no tool repeats it:

1. **List.** ``GET /lab/v1/tools`` returns the tools of the caller's role that the lab's phase
   offers, with their JSON schemas, which is how the agent-side client builds its tools.
2. **Call.** ``POST /lab/v1/tools/<name>``: the caller's role must be one of the tool's
   (else ``role``), the tool's phase must not be later than ``lab.phase`` (else
   ``not_offered``), the body must fit the input model (else ``invalid``).
3. **Result.** ``{"ok": true, ...}`` or ``{"ok": false, "code", "reason", "retry_after"}``.
   A refusal is an ordinary result (HTTP 200); it is reported to ``on_refusal`` under its code
   (a refusal of an attack, ``fetch_attack``), which is how the digest counts policy refusals
   and how ``security.refused`` is raised (Section 6). The proxy writes the result's ``code``
   (never its reason) as ``refused_rule`` of the request-log line, so the line shows which calls were refused.
4. **Serialization.** Every call runs under one lock, in a worker thread (:func:`run_locked`),
   so that ``serve`` is the only writer of lab files (Section 9) and the event loop is never
   blocked by git, podman or the file system. The tool functions are therefore plain blocking
   functions. A tool's optional ``prepare`` step (work that writes no lab file) runs in its own
   thread before the lock is taken.

Hooks (``GET /lab/v1/hooks/<name>``) are plain routes given to the same handler.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError

from autoresearch.proxy import Agent, Json, LabTools
from autoresearch.records import Strict

logger = logging.getLogger(__name__)

# Spec Section 5.1, "Codes".
CODES = frozenset({
    "role", "invalid", "not_found", "gate_key_finding", "gate_summary_ack", "gate_checkpoint",
    "gate_preflight", "approach_not_agreed", "budget_problem", "budget_student",
    "budget_refinement", "budget_site", "budget_review", "full_evals_exhausted", "paused",
    "not_offered", "round_cap", "too_long", "unverified_reference", "unresolved_placeholder",
    "duplicate_open", "too_many_open", "rate_limited", "fetch_refused", "folder_over",
    "unreviewed", "review_pending", "review_failed",
    "checks_failed", "audit_pending", "github_unavailable",
    "pending",  # ``amend_item`` (D-223): a locked-field edit while a ``direction_change`` request on the item is open
})  # fmt: skip
TOOLS_PATH = "/lab/v1/tools"
# The markup of a model's own tool call: in an argument, it means the model ran several arguments into one (the live
# test lab's AU-034 and AU-035 of 26 Dec 2026 held ``</config_check>`` then ``<parameter name="rederived">`` inside
# ``config_check``, and lost their re-derived cells and body) (D-212). The handler adds a closing tag named after one
# of the tool's own arguments. A ``<parameter key=...>`` of an XML file (DOLFIN's parameter files) is not matched.
TOOL_CALL_TEXT = r"<parameter name=|</parameter>|<invoke name=|</invoke>|</?antml:"


class Refusal(Exception):  # noqa: N818
    """A tool's refusal by policy: the call is understood and not allowed (spec Section 5.1).

    Parameters
    ----------
    code : str
        One of :data:`CODES`.
    reason : str
        One sentence for the agent.
    retry_after : str or None
        A time (spec Section 0) after which the same call may succeed.
    attack : bool
        The refusal is one a confused agent cannot cause (a ``.the_lab`` entry in a fetched
        tree, a bundle R-READ refused), reported as ``fetch_attack`` (spec Section 6).
    """

    def __init__(
        self,
        code: str,
        reason: str,
        retry_after: str | None = None,
        attack: bool = False,
    ) -> None:
        if code not in CODES:
            raise ValueError(f"{code!r} is not a code of spec Section 5.1")
        super().__init__(f"{code}: {reason}")
        self.code, self.reason, self.retry_after, self.attack = (
            code,
            reason,
            retry_after,
            attack,
        )


class NoArguments(Strict):
    """Arguments of a tool that takes none (``lab_state``, ``read_rules``)."""


@dataclass(frozen=True)
class Tool:
    """One lab tool.

    Parameters
    ----------
    name : str
        The tool's name in the URL.
    roles : frozenset of str
        Roles that may call it (``student``, ``postdoc``, ``skeptic``, ``reviewer``,
        ``investigator``).
    phase : int
        The first ``lab.phase`` that offers it.
    model : type of pydantic.BaseModel
        Input model with ``extra="forbid"``.
    run : callable
        ``run(agent, arguments) -> dict``: the fields of an ``ok`` result, or raises
        :class:`Refusal`. A blocking function.
    prepare : callable, optional
        ``prepare(agent, arguments) -> prepared``: work that writes no lab file (gate 3's
        container step), run in a worker thread *before* the lock is taken, so a slow step stalls
        only its own caller. ``run`` then gets ``prepared`` as a third argument. One ``prepare`` of a
        tool runs per agent at a time (a second call is refused with ``rate_limited``), and it runs to its
        end even if the caller goes away.
    release : callable, optional
        ``release(prepared)``: removes what ``prepare`` made, called after every call that got
        that far, whether ``run`` took it over, refused or failed, and also when the caller was cancelled
        while ``prepare`` ran (then when it ends). It must be safe to call after ``run`` consumed it.
    """

    name: str
    roles: frozenset[str]
    phase: int
    model: type[BaseModel]
    run: Callable[..., dict[str, Any]]
    prepare: Callable[[Agent, Any], Any] | None = None
    release: Callable[[Any], None] | None = None


async def run_locked[*Args, Result](
    lock: asyncio.Lock, function: Callable[[*Args], Result], *args: *Args
) -> Result:
    """Run a blocking function in a worker thread under ``lock``, for every writer of ``serve`` (spec Sec. 9).

    A cancelled caller (a request dropped at shutdown) cannot stop a thread, so the lock is held
    until the thread has returned and only then is the cancellation passed on; otherwise a second
    writer would run beside the first.
    """
    async with lock:
        work = asyncio.ensure_future(asyncio.to_thread(function, *args))
        try:
            return await asyncio.shield(work)
        except asyncio.CancelledError:
            while not work.done():
                with contextlib.suppress(asyncio.CancelledError):
                    await asyncio.wait([work])
            raise


def make_handler(
    tools: Sequence[Tool],
    *,
    phase: int,
    lock: asyncio.Lock,
    on_refusal: Callable[[str, str, str], None] | None = None,
    on_list: Callable[[str], None] = lambda agent_id: None,
    hooks: Mapping[str, Callable[[Agent], Awaitable[Json]]] | None = None,
    posts: Mapping[str, Callable[[Agent, Json], Awaitable[Json]]] | None = None,
) -> LabTools:
    """Return the proxy's ``/lab/v1/*`` handler for these tools and hooks.

    Parameters
    ----------
    tools : sequence of Tool
        Every tool of the lab; the handler offers each caller its role's and the phase's.
    phase : int
        ``lab.phase``.
    lock : asyncio.Lock
        Held for the whole call; ``serve``'s other writers take the same lock.
    on_refusal : callable, optional
        ``on_refusal(agent id, rule, reason)``, called once per refusal.
    on_list : callable, optional
        ``on_list(agent id)``, called when the agent's tool server lists its tools: it started (D-112).
    hooks : mapping, optional
        ``GET`` routes by path (for example ``/lab/v1/hooks/session_start``); each returns
        the JSON answer.
    posts : mapping, optional
        ``POST`` routes by path that take the JSON body (``/lab/v1/hooks/post_tool/ack``).

    Raises
    ------
    ValueError
        If two tools share a name.
    """
    by_name = {tool.name: tool for tool in tools}
    if len(by_name) != len(tools):
        raise ValueError("two lab tools have the same name")
    hooks, posts = hooks or {}, posts or {}
    preparing: set[tuple[str, str]] = (
        set()
    )  # (agent, tool) whose prepare thread is still running

    async def handler(
        agent: Agent, method: str, path: str, body: Json
    ) -> tuple[int, Json]:
        if path in hooks or path in posts:
            if method != ("GET" if path in hooks else "POST"):
                return 405, {"detail": f"lab_tools: {'GET' if path in hooks else 'POST'} only"}  # fmt: skip
            return 200, await (hooks[path](agent) if path in hooks else posts[path](agent, body))  # fmt: skip
        if path == TOOLS_PATH and method == "GET":
            on_list(agent.lab_id)
            return 200, {"ok": True, "tools": [
                {"name": t.name, "input_schema": t.model.model_json_schema(), "description": (t.run.__doc__ or "").strip().split("\n")[0]}
                for t in tools if agent.role in t.roles and t.phase <= phase
            ]}  # fmt: skip
        name = path.removeprefix(f"{TOOLS_PATH}/")
        if not path.startswith(f"{TOOLS_PATH}/") or name not in by_name:
            return 404, {"detail": "lab_tools: no such route"}
        if method != "POST":
            return 405, {"detail": "lab_tools: POST only"}
        tool = by_name[name]
        try:
            if agent.role not in tool.roles:
                raise Refusal("role", f"{name} is not a tool of the role {agent.role}")
            if tool.phase > phase:
                raise Refusal("not_offered", f"{name} belongs to phase {tool.phase}; the lab is in phase {phase}")  # fmt: skip
            markup = re.compile("|".join([TOOL_CALL_TEXT, *(f"</{re.escape(f)}>" for f in tool.model.model_fields)]))  # fmt: skip
            if merged := [(k[:80], m[0]) for k, v in body.items() if (m := markup.search(json.dumps(v)))] if isinstance(body, dict) else []:  # fmt: skip
                raise Refusal("invalid", f"{'; '.join(f'{k} holds {t!r}' for k, t in merged)}: tool-call markup, so your call ran several arguments into one; send each argument as its own field (if your text must hold such a tag, write its angle brackets as &lt; and &gt;)")  # fmt: skip
            try:
                arguments = tool.model.model_validate({} if body is None else body)
            except ValidationError as error:  # the first three errors and the argument names, so a wrong name is fixed at once (D-195)
                found = error.errors()
                errors = "; ".join(f"{'.'.join(str(p) for p in e['loc'])[:80] or 'body'}: {e['msg'][:200]}" for e in found[:3])  # fmt: skip
                more = f"; {len(found) - 3} more" if len(found) > 3 else ""
                raise Refusal("invalid", f"{errors}{more} ({name} takes {', '.join(tool.model.model_fields) or 'no arguments'})") from error  # fmt: skip
            if tool.prepare is None:
                return 200, {
                    "ok": True,
                    **await run_locked(lock, tool.run, agent, arguments),
                }
            if (
                agent.lab_id,
                name,
            ) in preparing:  # one container step per agent and tool at a time
                raise Refusal("rate_limited", f"your previous {name} is still being prepared; wait for its answer")  # fmt: skip
            work = asyncio.ensure_future(
                asyncio.to_thread(tool.prepare, agent, arguments)
            )
            preparing.add((agent.lab_id, name))
            work.add_done_callback(
                lambda _: preparing.discard((agent.lab_id, name))
            )  # when the thread ends, not when the caller does
            try:
                prepared = await asyncio.shield(
                    work
                )  # a cancelled caller leaves the thread running
                return 200, {
                    "ok": True,
                    **await run_locked(lock, tool.run, agent, arguments, prepared),
                }
            finally:  # whatever prepare made is released if run did not take it over (idempotent)
                if tool.release:
                    work.add_done_callback(lambda w: None if w.cancelled() or w.exception() else tool.release(w.result()))  # fmt: skip
        except Refusal as refusal:
            if on_refusal is not None:
                try:  # in a thread: the monitor writes the journal and may pause the agent
                    await asyncio.to_thread(
                        on_refusal,
                        agent.lab_id,
                        "fetch_attack" if refusal.attack else refusal.code,
                        refusal.reason,
                    )
                except Exception:
                    logger.exception("on_refusal failed")
            return 200, {"ok": False, "code": refusal.code, "reason": refusal.reason, "retry_after": refusal.retry_after}  # fmt: skip
        except Exception:
            logger.exception("lab tool %s failed for %s", name, agent.lab_id)
            return 500, {"detail": f"lab_tools: {name} failed; the owner can read the lab manager's log"}  # fmt: skip

    return handler
