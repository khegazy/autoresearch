"""The scripted agent of the dress rehearsal: it stands in for ``claude`` inside the real agent container.

Plan: ``docs/notes/plans/dress_rehearsal.md`` Sections 3 and 4. Standard library only, so that the image's
``/usr/bin/python3`` (Debian 13, Python 3.13) runs it. ``build_roles.py`` writes this file into each role file
(``/opt/lab/role.md``) after the line ``SCENARIO = json.loads(...)``, and the lab's ``agent_command`` is
``/usr/bin/python3 -I /opt/lab/role.md``. ``SCENARIO`` maps an agent id (``THE_LAB_USER``; the stand-in has none and
is ``standin``) to its list of steps.

Each step is a dict with a unique ``name``, one *action* key, and optional keys:

==========  ===============================================================================================
action      what it does; the answer is a dict that ``expect`` is checked against
==========  ===============================================================================================
``tool``    ``POST /lab/v1/tools/<tool>`` with ``args``; the answer is the lab's JSON (``ok`` is expected true).
``git``     ``git <args>`` in the clone with a neutral identity; the answer is ``code``, ``out``, ``err``.
``write``   write ``text`` to a file of the clone, or put ``prepend`` before its content.
``read``    read a file (``under`` a root: ``notebook``, ``inbox`` or ``folder``); the answer is ``text`` and, for
            ``.jsonl``, ``records``. ``glob`` lists files instead (``files``).
``typed``   the next line the stand-in typed into the terminal (``line``, empty if none yet).
``inbox``   how many events of each kind the stand-in's inbox holds (``counts``, dots written as ``_``).
``stop``    run the ``Stop`` hook; the answer is ``decision`` (``allow`` or ``block``).
``console`` ``GET`` this page of the stand-in's console; with ``post``, also post the forms of that action
            whose context matches ``match`` (hidden fields, ``form`` fields, ``button``); ``all`` posts every match.
``relay``   type this line into the postdoc's terminal through the relay.
``idle``    make no more calls (the lab must nudge this agent).
(none)      check ``expect`` against the saved variables.
==========  ===============================================================================================

Other keys: ``args``, ``form`` and the like may hold ``${var}`` (a saved variable; ``${a.b.0|int}`` walks into
it, ``|int`` and ``|stem`` convert); ``expect`` maps a path of the answer to a value, a list of allowed values,
or ``{"has": x}``, ``{"min": n}``, ``{"any": true}``; ``save`` maps a variable to a path of the answer;
``poll_s`` repeats the action until ``expect`` holds (``deadline_s``, ``soft`` ends quietly at the deadline);
``each`` runs the step once per element of a list variable (``${item}``); ``when`` skips the step unless the
variables match; ``delay_s`` waits first; ``owed`` (set by ``build_private_role_file``, D-177) fills a refused pre-flight answer;
``again`` marks a step that builds state belonging to an agent, not to its slot (its problem, intent, approach, branch, or the trials that
its reports cite): a successor runs it again (see below).

Where it is, after a restart (nudge, revive, replacement): ``~/.rehearsal/steps.jsonl`` (:data:`STEPS`), in the agent's
own home, which survives its container. It holds one line when a step that changes state begins and one when any step
ends, with the variables it saved; the lab's own state decides every wait. A state-changing step that began and
did not end is not repeated: its effect is unknown, so the agent fails. A mismatch writes ``~/.rehearsal/FAILED``
(:data:`FAILED`), exits 1 and prints nothing (the step is named in that file; an ``agent.died`` event carries the pane's last text, which must not say what the program is); a program that finds ``FAILED`` at its start only sleeps, so a
revived container cannot run past a failure or loop through the watchdog's crash-loop stop.

A successor (D-190: ``studentN-g3`` after ``studentN-g2``; the lab gives it a new home and a new clone) finds its scenario by its slot
(:func:`scenario_of`) and waits, making no call, until the driver has handed it the journals of its predecessors: lines of the predecessors'
``steps.jsonl`` marked ``"inherited": true``, put before its own (``run.hand_over``). It then runs its slot's scenario from the first step
that no predecessor ended, with the variables they saved. Its problem, approach and branch are its own, since the lab refuses another
agent's approach, so every step marked ``again`` is run again, in its place, whatever the predecessors did. A step that a predecessor began
and did not end is run again only if repeating it leaves the same state (:func:`repeatable`); any other is skipped with a journal line,
where an agent's own restart fails (its effect is unknown, and a successor must not stop the run for what its predecessor was doing when
it was replaced).

The driver (``run.py``) imports the names of these files from here, and writes two files into ``~/.rehearsal``: a
usage request (:data:`USAGE_REQUEST`, the ``rate_limits`` object of Claude Code's status-line input, that is
``{"five_hour": {"used_percentage", "resets_at"}, "seven_day": {...}}``, which the program hands to ``hooks/status_line``
once and renames ``.done``) and the go signal of student2 (:data:`GO`, read with ``"under": "folder"``).
"""

import html
import http.client
import importlib.machinery
import importlib.util
import json
import os
import queue
import re
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import urlencode

FOLDER, STEPS, FAILED, USAGE_REQUEST, GO, LOG = (
    ".rehearsal",
    "steps.jsonl",
    "FAILED",
    "usage_request.json",
    "go",
    "log.txt",
)  # in the agent's home; the driver reads and writes them by these names
GIT_IDENTITY = ["-c", "user.name=Rehearsal Agent", "-c", "user.email=agent@lab.invalid"]
READS = frozenset({"lab_state", "get_trial", "leaderboard", "read_rules", "wound_down"})
HIDDEN_ID = re.compile(
    r"(?<![A-Z])(?:[HL]|HB)-[0-9]{6,}"
)  # as autoresearch.pings.HIDDEN_ID
SLOT = re.compile(r"\$\{([^}]+)\}")
FILTERS = {
    "int": lambda text: int(re.search(r"\d+", text)[0]),
    "stem": lambda text: Path(text).stem,
}
DEFAULT_EXPECT = {"tool": {"ok": True}, "git": {"code": 0}}
MISSING = object()
NO_MESSAGES = (
    "reviewer",
    "investigator",
)  # roles whose proxy routes hold no ``MESSAGES`` (``autoresearch.proxy.ROLE_SETS``): a read is a 403. The lab's wind-down reaches a real reviewer or investigator through ``/wait``, which these programs do not call, so they never answer a wind-down: that matters only on an owner stop, a usage limit or a restart.
TICK_S = 30  # between the news, wind-down and usage checks of an agent that is parked or waiting
RETRY_S, PATIENCE_S = (
    10,
    600,
)  # a read that cannot reach the lab is tried again for this long
HOOK_DIR = Path("/opt/lab/hooks")


class UnixConnection(http.client.HTTPConnection):
    """An HTTP connection to a Unix socket (the image has no ``curl``)."""

    def __init__(self, path: Path) -> None:
        super().__init__("localhost", timeout=30)  # the console accepts only this Host
        self.path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect(str(self.path))


def unix_http(
    path: Path,
    method: str,
    url: str,
    body: str | None = None,
    headers: dict | None = None,
) -> tuple[int, list[str], str]:
    """Return ``(status, Set-Cookie headers, body text)`` of one request to the Unix socket ``path``."""
    connection = UnixConnection(path)
    connection.request(method, url, body=body, headers=headers or {})
    reply = connection.getresponse()
    text = reply.read().decode()
    connection.close()
    return reply.status, reply.headers.get_all("Set-Cookie") or [], text


def run_hook(name: str, event: dict) -> str:
    """Run the lab's hook script ``name`` with ``event`` on its standard input, as Claude Code does; return its output."""
    done = subprocess.run(
        [str(HOOK_DIR / name)],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    return done.stdout


@dataclass
class Context:
    """What one agent works with; the defaults are the container's, a test replaces what it fakes.

    Parameters
    ----------
    agent : str
        ``THE_LAB_USER``, or ``standin`` for the stand-in (it has no proxy, clone or hooks).
    request : callable
        ``request(method, path, body=None) -> dict``: the one transport to the lab. In the container it is
        ``lab_hook.call`` of ``/opt/lab/hooks/lab_hook`` (imported, not copied).
    hook : callable
        ``hook(name, event) -> str``: runs a lab hook (``post_tool``, ``stop``, ``session_start``, ``status_line``).
    roots : dict of str to pathlib.Path
        ``notebook`` and ``inbox``, the folders ``read``, ``glob`` and ``inbox`` steps look in; ``folder`` (this agent's
        ``~/.rehearsal``) is added.
    standin_dir : pathlib.Path
        Holds the stand-in's ``console.sock`` and ``postdoc.sock``.
    """

    agent: str = field(
        default_factory=lambda: os.environ.get("THE_LAB_USER", "standin")
    )
    request: Callable | None = None
    hook: Callable = run_hook
    roots: dict = field(
        default_factory=lambda: {
            "notebook": Path("/lab/notebook"),
            "inbox": Path("/lab/inbox"),
        }
    )
    standin_dir: Path = Path("/run/lab/standin")
    password: str = field(
        default_factory=lambda: os.environ.get("STANDIN_CONSOLE_PASSWORD", "")
    )
    work: Path = field(
        default_factory=Path.cwd
    )  # the clone, /work (the stand-in: its home)
    folder: Path = field(default_factory=lambda: Path.home() / FOLDER)
    stdin: queue.Queue = field(
        default_factory=queue.Queue
    )  # the lines typed into the terminal
    sleep: Callable = time.sleep
    now: Callable = time.time
    scope: dict = field(default_factory=dict)  # the saved variables
    cookies: dict = field(default_factory=dict)  # the console's
    seen_message: int = 0
    asked_messages: float = float("-inf")

    def __post_init__(self) -> None:
        if self.request is None and self.agent != "standin":
            loader = importlib.machinery.SourceFileLoader(
                "lab_hook", str(HOOK_DIR / "lab_hook")
            )
            module = importlib.util.module_from_spec(
                importlib.util.spec_from_loader("lab_hook", loader)
            )
            loader.exec_module(module)
            module.TIMEOUT_S = 120  # submit_trial bundles the branch in a container, which takes about 10 s
            self.request = module.call
        self.roots["folder"] = self.folder


def scenario_of(scenarios: dict, agent: str) -> tuple[list[dict], bool]:
    """Return ``(steps, successor)`` for ``agent``: the entry of its id, else of its role or slot (the id up to the first ``-``: ``skeptic``, ``reviewer``, ``studentN``).

    Failing that, an entry of another generation of its slot (``studentN-g2`` for ``studentN-g3``) makes it a successor (``True``): it runs the
    slot's scenario after its predecessors (:func:`main`). Only an agent with none of these (a slot that is not scripted, or one the driver
    does not hand over) idles quietly: it makes no call and prints nothing, and nothing of the slot's steps is run twice.
    """
    slot = agent.split("-")[0]
    if steps := scenarios.get(agent) or scenarios.get(slot):
        return steps, False
    if steps := next(
        (v for k, v in scenarios.items() if k.split("-")[0] == slot), None
    ):
        return steps, True
    return [{"name": "quiet", "idle": True}], False


def say(ctx: Context, text: str) -> None:
    """Append one line to ``log.txt`` in the agent's home. Nothing is printed: an ``agent.died`` event carries the last text of the pane,
    and the pane of a scripted slot must not mark it as scripted (D-147)."""
    with (ctx.folder / LOG).open("a") as handle:
        handle.write(f"{text}\n")


def journal(ctx: Context, step: str, state: str, saved: dict | None = None) -> None:
    """Append a line to ``steps.jsonl``: ``state`` is ``begun``, ``done`` or ``skipped``."""
    entry = {
        "step": step,
        "state": state,
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ctx.now())),
        **({"saved": saved} if saved else {}),
    }
    with (ctx.folder / STEPS).open("a") as handle:
        handle.write(json.dumps(entry) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def fail(ctx: Context, step: dict, problem: str, answer: object = None) -> None:
    """Write ``FAILED`` and exit 1 without printing: the step is named in the file only."""
    line = f"FAILED {ctx.agent} step {step['name']}: {problem}"
    (ctx.folder / FAILED).write_text(
        json.dumps({"line": line, "step": step, "answer": answer}, default=str) + "\n"
    )
    raise SystemExit(1)


def lookup(data: object, path: str) -> object:
    """Return what ``path`` names in ``data``, or :data:`MISSING`.

    Keys are separated by dots; a number indexes a list (``-1`` is the last element), ``*`` takes every element of a
    list and the rest of the path applies to each; ``|int`` and ``|stem`` convert the result (each element of a list).
    """
    path, _, name = path.partition("|")

    def walk(node: object, keys: list[str]) -> object:
        for position, key in enumerate(keys):
            if key == "*":
                return (
                    [walk(item, keys[position + 1 :]) for item in node]
                    if isinstance(node, list)
                    else MISSING
                )
            try:
                node = node[int(key)] if isinstance(node, list) else node[key]
            except (KeyError, IndexError, TypeError, ValueError):
                return MISSING
        return node

    value = walk(data, path.split("."))
    if name and value is not MISSING:
        value = (
            [FILTERS[name](v) for v in value]
            if isinstance(value, list)
            else FILTERS[name](value)
        )
    return value


def need(scope: dict, path: str) -> object:
    """Return the variable ``path`` of ``scope``; raise ``KeyError`` naming it if there is none."""
    value = lookup(scope, path)
    if value is MISSING:
        raise KeyError(f"no value for ${{{path}}}")
    return value


def fill(value: object, scope: dict) -> object:
    """Replace each ``${path}`` in a step (a whole-string slot keeps the value's type, a slot inside text becomes text)."""
    if isinstance(value, str):
        whole = SLOT.fullmatch(value)
        return (
            need(scope, whole[1])
            if whole
            else SLOT.sub(lambda m: str(need(scope, m[1])), value)
        )
    if isinstance(value, list):
        return [fill(v, scope) for v in value]
    if isinstance(value, dict):
        return {fill(k, scope): fill(v, scope) for k, v in value.items()}
    return value


def holds(got: object, want: object) -> bool:
    """Whether ``got`` satisfies ``want``: equal, one of a list, or ``{"has"|"min"|"any": x}``."""
    if isinstance(want, dict):
        ((test, arg),) = want.items()
        if test == "any":
            return got is not MISSING
        if got is MISSING or got is None:
            return False
        if test == "min":
            return (len(got) if hasattr(got, "__len__") else got) >= arg
        if test == "has":
            if isinstance(got, str):
                return arg in got
            return isinstance(got, list) and any(e == arg or (isinstance(arg, dict) and isinstance(e, dict) and all(e.get(k) == v for k, v in arg.items())) for e in got)  # fmt: skip
        raise ValueError(f"unknown test {test!r}")
    got = None if got is MISSING else got
    return got in want if isinstance(want, list) else got == want


def mismatch(answer: dict, expect: dict) -> str | None:
    """Return what is wrong with ``answer`` (a hidden id, or a path that fails its test), or ``None``."""
    if HIDDEN_ID.search(json.dumps(answer, default=str)):
        return "a hidden id reached the agent"
    for path, want in expect.items():
        got = lookup(answer, path)
        if not holds(got, want):
            return f"{path} is {'missing' if got is MISSING else repr(got)[:200]}, expected {want!r}"
    return None


def lab_call(
    ctx: Context, method: str, path: str, body: dict | None = None, patient: bool = True
) -> dict:
    """Return the lab's answer; a read that cannot reach the lab (``serve`` restarting) is tried again for :data:`PATIENCE_S`.

    A call that changes state is never repeated (``patient=False``): it may have been done.
    """
    deadline = ctx.now() + PATIENCE_S
    while True:
        try:
            return ctx.request(method, path, body)
        except (OSError, http.client.HTTPException, RuntimeError) as error:
            if not patient or ctx.now() > deadline:
                raise
            say(ctx, f"the lab is not reachable ({error}); trying again")
            ctx.sleep(RETRY_S)


def tick(ctx: Context) -> None:
    """Do what a session does around each tool call: take the news (``post_tool`` hook), answer a wind-down request, run the status line for the driver."""
    if ctx.agent == "standin":
        return
    news = ctx.hook("post_tool", {"hook_event_name": "PostToolUse"}).strip()
    if news:
        say(ctx, f"news: {news}")
    if (
        ctx.agent.split("-")[0] not in NO_MESSAGES
        and ctx.now() - ctx.asked_messages >= TICK_S
    ):  # the wind-down request is a message from the lab manager
        ctx.asked_messages = ctx.now()
        for message in lab_call(ctx, "GET", "/api/v1/messages?limit=20").get(
            "messages", []
        ):
            if message["id"] > ctx.seen_message and "wound_down" in message.get(
                "text", ""
            ):
                say(
                    ctx,
                    f"wind-down request {message['id']}: {lab_call(ctx, 'POST', '/lab/v1/tools/wound_down', {}, patient=False)}",
                )
            ctx.seen_message = max(ctx.seen_message, message["id"])
    request = ctx.folder / USAGE_REQUEST
    # The driver asks for a usage reading with this file, which holds the ``rate_limits`` of the status line's input.
    if request.exists():
        transcript = ctx.folder / "transcript.jsonl"
        transcript.touch()  # the reading is dated by the transcript's time
        event = {"transcript_path": str(transcript), "rate_limits": json.loads(request.read_text())}  # fmt: skip
        say(ctx, f"status line: {ctx.hook('status_line', event).strip()}")
        request.rename(
            request.with_suffix(".done")
        )  # consumed once: a restart must not pause the lab again


def console(ctx: Context, step: dict) -> dict:
    """Get a page of the stand-in's console (logging in first) and post the forms the step names; return ``status``, ``n`` (forms posted) and ``text``.

    The console's rules (``autoresearch/console.py``, ``answer`` and ``login``): ``Host`` is ``localhost``, the login form's
    token comes back in a cookie, every POST carries the session's ``csrf`` field, and no ``Origin`` header is sent.
    """
    socket_path = ctx.standin_dir / "console.sock"

    def send(method: str, path: str, form: dict | None = None) -> tuple[int, str]:
        headers = {"Cookie": "; ".join(f"{k}={v}" for k, v in ctx.cookies.items())}
        if form is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        status, cookies, text = unix_http(
            socket_path,
            method,
            path,
            None if form is None else urlencode(form),
            headers,
        )
        for cookie in cookies:
            ctx.cookies.update(
                {name: morsel.value for name, morsel in SimpleCookie(cookie).items()}
            )
        return status, text

    if not ctx.cookies.get("session_stand_in"):
        token = re.search(r'name="csrf" value="([0-9a-f]+)"', send("GET", "/login")[1])[
            1
        ]
        if (
            status := send("POST", "/login", {"csrf": token, "password": ctx.password})[
                0
            ]
        ) != 303:
            raise RuntimeError(f"the console's login answered {status}")
    status, page = send("GET", step["console"])
    answer = {"status": status, "n": 0, "text": page}
    for form in re.finditer(
        r'<form method="post" action="([^"]+)">(.*?)</form>', page, re.S
    ):
        if (
            "post" not in step
            or form[1] != step["post"]
            or (answer["n"] and not step.get("all"))
        ):
            continue
        context = page[
            max(
                page.rfind("<article>", 0, form.start()),
                page.rfind("<h2>", 0, form.start()),
                0,
            ) : form.start()
        ]
        if re.search(step.get("match", ""), html.unescape(context)):
            hidden = {
                k: html.unescape(v)
                for k, v in re.findall(
                    r'<input type="hidden" name="([^"]+)" value="([^"]*)">', form[2]
                )
            }
            answer["status"], answer["text"] = send(
                "POST",
                step["post"],
                {**hidden, **step.get("form", {}), "button": step.get("button", "")},
            )
            answer["n"] += 1
    return answer


def act(ctx: Context, step: dict) -> dict:
    """Do the step's action once and return its answer (the module docstring lists the actions)."""
    if "tool" in step:
        args = json.loads(
            json.dumps(step.get("args", {}))
        )  # a copy: the owed answers below are added to it, never to the scenario
        call = lambda: lab_call(ctx, "POST", f"/lab/v1/tools/{step['tool']}", args, patient=step["tool"] in READS)  # noqa: E731  # fmt: skip
        answer = call()
        # What the lab says is owed depends on the live notebook (the tags of the refused call, the findings pushed meanwhile, the
        # matches of a pre-flight), so no scenario can list it in advance: answer it as a student would and call again, at most
        # 4 times in all (D-172, D-177). A refused answer fails the step with its own reason. Owed:
        #   ``gate_summary_ack``: each RP- id named, acknowledged ``no_effect``;
        #   ``gate_key_finding``: each F- id named, answered ``no_effect`` with ``respond_key_finding``;
        #   ``answer_preflight`` refused "answer every <match|other problem> and no other", in a step marked ``owed`` (only the
        #   private planter's, set by ``build_private_role_file``; a public scenario still fails on a wrong pre-flight): the missing
        #   ids added as ``unrelated``, the ones not asked removed, in ``answers`` or ``other_problems``.
        for _ in range(3):
            code, reason = answer.get("code"), answer.get("reason", "")
            owed = {"gate_summary_ack": ("acknowledge_summary", r"\bRP-[0-9]+\b", lambda i: {"report": i, "value": "no_effect"}),
                    "gate_key_finding": ("respond_key_finding", r"\bF-[0-9]+\b", lambda i: {"finding": i, "response": "no_effect", "reason": "a scripted test agent: no effect on its work"})}.get(code)  # fmt: skip
            if owed:
                for ident in sorted(set(re.findall(owed[1], reason))):
                    done = lab_call(ctx, "POST", f"/lab/v1/tools/{owed[0]}", owed[2](ident), patient=False)  # fmt: skip
                    if not done.get("ok"):
                        fail(ctx, step, f"{owed[0]} {ident} was refused", done)
            elif step.get("owed") and step["tool"] == "answer_preflight" and code == "invalid" and (m := re.match(r"answer every (match|other problem) and no other: missing (.*), not asked (.*)$", reason)):  # fmt: skip
                given = args.setdefault(
                    "answers" if m[1] == "match" else "other_problems", {}
                )
                for ident in re.findall(r"[A-Z]+-[0-9]+", m[3]):
                    given.pop(ident, None)
                for ident in re.findall(r"[A-Z]+-[0-9]+", m[2]):
                    given.setdefault(
                        ident,
                        {
                            "answer": "unrelated",
                            "reason": "a scripted test agent: not related to its test",
                        },
                    )
            else:
                break
            answer = call()
        return answer
    if "git" in step:
        done = subprocess.run(
            ["git", *GIT_IDENTITY, "-C", str(ctx.work), *step["git"]],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        return {
            "code": done.returncode,
            "out": done.stdout.strip(),
            "err": done.stderr.strip(),
        }
    if "write" in step:
        path = ctx.work / step["write"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            step["prepend"] + path.read_text() if "prepend" in step else step["text"]
        )
        return {"path": str(path)}
    if "read" in step or "glob" in step:
        root = ctx.roots.get(step.get("under"), ctx.work)
        if "glob" in step:
            return {
                "files": sorted(
                    str(p.relative_to(root)) for p in root.glob(step["glob"])
                )
            }
        path = root / step["read"]
        text = path.read_text() if path.exists() else None
        return {
            "text": text,
            # Complete lines only: a last line without its newline is an append the lab has not finished (as durable.read_jsonl).
            "records": [json.loads(line) for line in text.split("\n")[:-1] if line]
            if text and path.suffix == ".jsonl"
            else [],
        }
    if "typed" in step:
        try:
            return {"line": ctx.stdin.get_nowait()}
        except queue.Empty:
            return {"line": ""}
    if "inbox" in step:
        counts: dict[str, int] = {}
        for item in (
            json.loads(p.read_text()) for p in sorted(ctx.roots["inbox"].glob("*.json"))
        ):
            kind = item["event"].replace(".", "_")
            counts[kind] = counts.get(kind, 0) + item.get("count", 1)
        return {"counts": counts}
    if "stop" in step:
        out = ctx.hook(
            "stop", {"hook_event_name": "Stop"}
        ).strip()  # a block prints {"decision": "block", ...}
        return {"decision": "block" if out else "allow", "text": out}
    if "relay" in step:
        status, _, text = unix_http(
            ctx.standin_dir / "postdoc.sock",
            "POST",
            "/send",
            json.dumps({"text": step["relay"]}),
            {"Content-Type": "application/json"},
        )
        return {"status": status, **json.loads(text)}
    if "console" in step:
        return console(ctx, step)
    return ctx.scope


def run_step(ctx: Context, step: dict, begun: set[str]) -> None:
    """Run one step: skip it if its ``when`` fails, do it (once, or repeated until ``expect`` holds), save its variables, journal it."""
    if not all(holds(lookup(ctx.scope, k), v) for k, v in step.get("when", {}).items()):
        journal(ctx, step["name"], "skipped")
        return
    if step.get("idle"):
        journal(ctx, step["name"], "done")
        while True:  # no call of any kind: the lab's nudge must find this agent idle (its Stop hook has run)
            ctx.sleep(TICK_S)
    changes = ("tool" in step and step["tool"] not in READS) or any(
        k in step for k in ("git", "write", "relay", "stop", "post")
    )
    if changes and step["name"] in begun:
        fail(
            ctx,
            step,
            "an earlier run began this step and did not finish it; what it did is unknown, so it is not repeated",
        )
    if changes:
        journal(ctx, step["name"], "begun")
    saved: dict = {}
    for item in need(ctx.scope, step["each"]) if "each" in step else [None]:
        one = fill(step, {**ctx.scope, "item": item})
        expect = {
            **next((v for k, v in DEFAULT_EXPECT.items() if k in one), {}),
            **one.get("expect", {}),
        }
        if "delay_s" in one:
            ctx.sleep(one["delay_s"])
        started = ctx.now()
        while True:
            answer = act(ctx, one)
            problem = mismatch(answer, expect)
            if (
                "stop" not in one
            ):  # a call after Stop would end the idle mark that the lab's nudge needs
                tick(ctx)
            late = ctx.now() - started > one.get("deadline_s", 1800)
            if problem is None or (late and one.get("soft")):
                break
            if "poll_s" not in one or late:
                fail(ctx, step, problem, answer)
            ctx.sleep(one["poll_s"])
        for name, path in one.get("save", {}).items():
            value = need(answer, path)
            saved[name] = [*saved.get(name, []), value] if "each" in step else value
    ctx.scope.update(saved)
    journal(ctx, step["name"], "done", saved)


def repeatable(step: dict) -> bool:
    """Whether a step that an earlier agent began and did not end may be run again: repeating it leaves the same state (a ``write`` that replaces a file, ``git add``)."""
    return ("write" in step and "prepend" not in step) or step.get("git", [""])[
        0
    ] == "add"


def ended(lines: list[dict]) -> set[str]:
    """The names of the steps that these ``steps.jsonl`` lines show done or skipped."""
    return {e["step"] for e in lines if e["state"] in ("done", "skipped")}


def main(ctx: Context, steps: list[dict], successor: bool = False) -> None:
    """Walk ``steps`` from where the journal says this agent is, then stay parked (taking news and answering a wind-down) until the lab ends it.

    A ``successor`` first waits, making no call, for the lines its predecessors left (``inherited``, put into its journal by the driver). The steps
    they ended are not run again, but those marked ``again`` are; one that they began and did not end is run again if :func:`repeatable`, else skipped.
    """
    ctx.folder.mkdir(mode=0o700, exist_ok=True)
    log = ctx.folder / STEPS
    while True:
        entries = []
        for line in log.read_text().splitlines() if log.exists() else []:
            try:
                entries.append(json.loads(line))
            except ValueError:  # a line cut off by a kill
                continue
        if not successor or any(e.get("inherited") for e in entries):
            break
        ctx.sleep(TICK_S)
    own, inherited = (
        [e for e in entries if bool(e.get("inherited")) == flag]
        for flag in (False, True)
    )
    again = {s["name"] for s in steps if s.get("again")}
    done = ended(own) | (ended(inherited) - again)
    begun = {e["step"] for e in own if e["state"] == "begun"} - done
    unsure = {e["step"] for e in inherited if e["state"] == "begun"} - done - again
    for entry in entries:
        ctx.scope.update(entry.get("saved", {}))
    if (ctx.folder / FAILED).exists():
        say(
            ctx,
            "FAILED is set; not running: " + (ctx.folder / FAILED).read_text().strip(),
        )
        while True:
            ctx.sleep(TICK_S)
    if (
        own and ctx.agent != "standin"
    ):  # a restart: the lab's catch-up text, as Claude Code's resume hook delivers it
        ctx.scope["catch_up"] = ctx.hook(
            "session_start", {"hook_event_name": "SessionStart", "source": "resume"}
        )
        journal(ctx, "resume", "done", {"catch_up": ctx.scope["catch_up"]})
    for step in steps:
        if step["name"] in done:
            continue
        if step["name"] in unsure and not repeatable(step):
            say(
                ctx,
                f"{step['name']}: a predecessor began it and did not end it; skipped",
            )
            journal(ctx, step["name"], "skipped")
            continue
        try:
            run_step(ctx, step, begun)
        except Exception as error:
            fail(ctx, step, f"{type(error).__name__}: {error}")
    while True:
        tick(ctx)
        ctx.sleep(TICK_S)


def feed(lines: queue.Queue) -> None:
    """Put each line typed into the terminal (the stand-in's relay types there) on ``lines``."""
    for line in sys.stdin:
        if line.strip():
            lines.put(line.strip())


if __name__ == "__main__":
    context = Context()
    if context.agent == "postdoc":
        threading.Thread(target=feed, args=(context.stdin,), daemon=True).start()
    main(context, *scenario_of(SCENARIO, context.agent))  # noqa: F821 - written in front of this file by build_roles.py
