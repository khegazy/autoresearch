"""Build the agent image and start one AI research agent in a podman-hpc container (WP3b-1).

Research-grade code on a security boundary. An agent is a Claude Code session inside a
rootless podman-hpc container that sees only its own clone and home (read-write) and a few
read-only folders, and reaches the lab through one Unix socket (the proxy's). The design
and the measurements behind every flag are in ``docs/design/agent_image.qmd`` and
``docs/sites/perlmutter.qmd``; the rules are in the interface specification, Sections 1.3
and 1.4 (revision 2). Nothing here starts a container: :func:`agent_run_command` returns
the argument list, and the lab manager runs it with :func:`podman_env` as its environment.
"""

import io
import json
import os
import re
import shlex
import stat
import subprocess
import tarfile
import tempfile
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Annotated

from pydantic import AfterValidator

from autoresearch.trial import WEAKENING_FLAG, podman_env

CONTAINERFILE_DIR = Path(__file__).resolve().parents[1] / "containers" / "agent"
IMAGE_NAME = "localhost/autoresearch-agent"

# Paths inside the container (interface specification, Sections 1.3 and 1.4).
AGENT_HOME = "/home/agent"
# The stand-in's working folder: a folder of its home, because Claude Code keeps the trust of a home folder for one
# session only ("This is your home folder, so Yes lasts for this session only", 2.1.336, the first live run of
# 17 Dec 2026), so a stand-in started in its home stops at the trust dialog at every start.
STANDIN_DESK = f"{AGENT_HOME}/desk"
# The stand-in has no lab socket and no managed hooks, so the lab cannot learn from a Stop hook that its turn ended (the live run of
# 18 Dec 2026, D-091). The lab adds this Stop hook to its user settings: it touches ``STANDIN_STOPPED`` (relative to its home), whose
# time is the stand-in's stop time. A failure of the command must never block the stop, so it ends in ``true``.
STANDIN_STOPPED = ".lab/stopped"
STANDIN_STOP_HOOK = {
    "type": "command",
    "command": f"mkdir -p ~/.lab && touch ~/{STANDIN_STOPPED}; true",
}
# Folders an agent reads outside its working folder: working folders too, so Claude Code 2.1.336 never asks "Allow this
# read outside the working directories?", which nobody answers (first live run, 17 Dec 2026). Set in managed or user
# settings, not with ``--add-dir``, which asks its own trust dialog at every start: "Directories you add with
# ``--add-dir``, ``/add-dir``, or ``additionalDirectories`` in your user or managed settings count as working
# directories", and only a project's settings need the trust dialog (https://code.claude.com/docs/en/permissions).
READ_DIRS = ["/lab"]
# The lab tools (server ``lab``, called ``mcp__lab__<name>``) that skip Claude Code's auto-mode safety classifier, and those that
# stay under it (Q-PERM-1 (c), D-193). A tool is allowed if it only reads the lab, or only writes the caller's own record or message,
# which others then judge. It stays reviewed if it spends compute or budget itself, starts, stops or cancels a run, nominates, moves
# budget, agrees, returns or accepts someone's work, records a verdict or mark, promotes or retires a finding, opens a pull request, or
# changes another agent's state. ``call_meeting`` (every invitee owes a position and a skeptic starts) and ``write_synthesis`` (``close`` false opens a round and
# assigns action items) bind other agents and start checker work outside the lab's limits, so they stay reviewed. The allowed meeting tools only write the caller's own
# text, once per round (``submit_position``, ``submit_critique``), or one request file for the professor, bounded by ``communication.max_open_requests``
# (``request_professor_meeting``). Two allowed tools start checker work through the lab's own step, within the lab's limits:
# ``submit_report`` (a review and an audit, one report per stage and approach) and ``post_finding`` with ``key`` (a skeptic's quick
# check, within the student's key-finding allowance). The classifier no longer reads the text these tools carry, and the act tools
# that later decide on it pass ids, so the text is judged by the agents who read it. ``tests/test_roles.py`` fails if a tool of the code is in neither list, so a new tool is classified
# when it is added. A refused call of a tool in ``LAB_ACT_TOOLS`` goes to the postdoc as a ``blocked`` request (D-106, D-108).
LAB_READ_RECORD_TOOLS = frozenset({
    "lab_state", "wound_down", "get_trial", "leaderboard", "read_rules", "write_approach_note", "amend_approach", "request_postdoc", "submit_report", "post_checkpoint", "post_idea_note", "comment_idea_note", "similar_idea_notes",
    "ask_professor", "write_digest_commentary", "write_memo", "post_intent", "answer_preflight", "preflight", "acknowledge_summary", "post_finding",
    "read_held_finding", "respond_key_finding", "ask_finding_author", "answer_finding_question", "report_fault", "library_add", "library_verify", "add_evidence_card", "library_search",
    "submit_position", "submit_critique", "request_professor_meeting",
})  # fmt: skip
LAB_ACT_TOOLS = frozenset({
    "submit_trial", "cancel_trial", "nominate_candidate", "agree_approach", "set_idea_note_status", "record_verdict", "raise_alert",
    "clear_alert", "call_meeting", "write_synthesis", "allocate_budget", "extend_pool", "finish_problem", "skip_refinement", "write_problem_statement", "write_direction", "write_idea_card", "amend_item", "set_waiting", "promote_finding", "set_finding_status",
    "propose_move", "answer_move", "request_study", "propose_change", "submit_checker_trial", "request_review", "open_pull_request", "reply_request", "write_handoff", "what_if", "write_audit", "submit_review", "submit_investigation",
})  # fmt: skip
WORK_DIR = "/work"
SOCKET_DIR = "/run/lab/sock"
PROXY_SOCKET = f"{SOCKET_DIR}/proxy.sock"
MANAGED_DIR = "/etc/claude-code"
ROLE_FILE = "/opt/lab/role.md"
HOOKS_DIR = "/opt/lab/hooks"  # the lab's hook scripts and, as ``lab_mcp``, its MCP tool server (``hooks/lab_hook``)
# The_lab.api's bridge and CLI speak TCP only (audit section 4), so a forwarder inside
# the container listens here and relays to the proxy's socket. The bridge needs no
# ``/api/v1`` suffix (``lab_api_mcp.py`` strips it); the CLI adds it.
FORWARDER_PORT = 8000
API_URL = f"http://127.0.0.1:{FORWARDER_PORT}"
# Claude Code waits this long (``MCP_TIMEOUT``, ms; its default is 30 s) for the lab's tool servers to start. In P-005 two
# resumed sessions started while the login node was slow, missed 30 s and ran a whole turn without lab tools (D-112).
MCP_TIMEOUT_MS = (
    180_000  # below ``sessions.IDLE_SECONDS`` (300 s): see ``Sessions.tools_listed``
)
# The agent's user in the image (uid 1000, see the Containerfile). ``keep-id`` maps it to
# the host user, whose 0600 socket and 0700 folders it must open (measured, see the docs).
AGENT_UID = 1000
# The site's guard hook runs through the image's ``lab-guard``, which blocks the tool call
# on any failure; Claude Code alone would let it through (``containers/agent/lab-guard``).
# ``GUARD_SECONDS`` is how long the hook may take; Claude Code's own limit is longer, so
# the wrapper answers first, and ``onFailure: block`` covers the wrapper itself failing.
GUARD_WRAPPER = "/usr/local/bin/lab-guard"
GUARD_SECONDS = 10
# Every lab hook gets this timeout: Claude Code's default is 600 s, so a hung hook script
# would hold the agent for ten minutes (review R3-13). It exceeds ``GUARD_SECONDS``.
HOOK_SECONDS = 15
# Limits and walls added by the WP3b-1 review (docs/notes/research/2026-12-13_review_wp3b1.md),
# each measured on a login node: podman-hpc turns seccomp off by default, so podman's own
# profile is named; the image is read-only, so an agent cannot fill the node-local image
# disk that every user's containers share, and writes only /tmp and /dev/shm (bounded tmpfs) besides
# its two mounts; memory and process limits keep one agent from exhausting the login node
# or the owner's process count, which the lab manager shares; podman-hpc's prestart hook,
# which mounts host folders when the *container's* environment names them (MOUNT_HOME, ...),
# is switched off. Memory and process numbers are provisional, until S5 measures sessions.
CONTAINER_LIMITS = (
    "--security-opt=seccomp=/etc/containers/seccomp.json",
    "--annotation=podman_hpc.hook_tool=false",
    "--read-only", "--read-only-tmpfs=false", "--tmpfs=/tmp:rw,nosuid,nodev,size=1g",
    "--tmpfs=/dev/shm:rw,nosuid,nodev,noexec,size=64m",
    "--memory=4g", "--pids-limit=512",
)  # fmt: skip
# The only names an env file may hold (interface specification, Section 1.3). The host's
# podman-hpc hook reads the container's environment, so no other name may get in.
# ``STANDIN_CONSOLE_PASSWORD`` is the stand-in professor's console login (spec Section 1.3, stand-in row).
SECRET_NAMES = (
    "CLAUDE_CODE_OAUTH_TOKEN",
    "THE_LAB_PASSWORD",
    "STANDIN_CONSOLE_PASSWORD",
)

# Starts the forwarder, checks it survived its own start (a port in use would make it exit
# at once), then replaces the shell with the real command, "$@".
FORWARD_THEN_EXEC = (
    f"socat TCP-LISTEN:{FORWARDER_PORT},bind=127.0.0.1,fork,reuseaddr "
    f"UNIX-CONNECT:{PROXY_SOCKET} & "
    'pid=$!; sleep 0.2; kill -0 "$pid" || exit 1; exec "$@"'
)
# The first message of every start and resume (G24; Q-WAKE-1 (a): no ``/loop``, every start carries a prompt). The
# stand-in has no ``lab_state`` tool, so it is told to follow its role and read its inbox instead; the one text serves
# its first start and a nudge for a new ping (D-091). It is not told to read the role file: that lies outside its working
# directories (D-081) and is already appended to its system prompt. Claude Code names the tool of an
# MCP server ``mcp__<server>__<tool>`` (<https://code.claude.com/docs/en/mcp>, "Tool name format"), and defers its
# schema until the model searches for it by name, so the prompt gives the full name.
FIRST_PROMPT = "Call mcp__lab__lab_state and continue."
STANDIN_PROMPT = "Follow your role (it is in your system prompt; a restart of the lab loads its current text), read any new pings in /lab/inbox, then continue."
REHEARSAL_TOKEN = "REHEARSAL-NO-TOKEN"  # noqa: S105 - the content of the token file of a rehearsal without a Claude token (G40); no real claude may be started with it
HANDOFF_PROMPT = "Read the handoff note {notebook}/{note}, then call mcp__lab__lab_state and continue."  # a fresh student at an approach end (D-050)
EFFORTS = ("low", "medium", "high", "xhigh", "max")  # claude --help, SP-cli
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
UNMOUNTABLE = re.compile(
    r"[:,\s]"
)  # in a ``-v host:target:mode`` path of podman-hpc run: ``agent_run_command`` refuses it, and so does a scripted role file at load


def _absolute(path: Path) -> Path:
    if not path.is_absolute():
        raise ValueError(
            f"{path}: paths in configuration are absolute (spec Section 0)"
        )
    return path


AbsPath = Annotated[
    Path, AfterValidator(_absolute)
]  # the type of every path in ``lab.yaml`` and the site file
# ``lab.instance`` (spec Section 2.3): words of lower-case letters and digits joined by single
# hyphens, so ``--`` never occurs in a lab name and ``<lab>--<suffix>`` names are unique.
LAB_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def lab_name(lab: str, suffix: str) -> str:
    """Return ``<lab>--<suffix>``, the name of every container and tmux session of a lab (spec Section 1.1).

    The suffix is an agent id, ``serve``, ``scorer-<trial id>`` or ``fetch-<agent id>``. A lab
    name holds no ``--`` and every suffix starts with a letter and holds no ``--``, so two
    different pairs never give one name; podman's container names are shared by all of one
    user's containers on a node, so a clash would let one lab end another's container
    (``docs/design/sessions.qmd``, Section 2.3).

    Raises
    ------
    ValueError
        If ``lab`` is not a valid lab name, or ``suffix`` is not a letter followed by letters, digits, ``_``, ``.`` and single hyphens.
    """
    if not LAB_NAME.fullmatch(lab):
        raise ValueError(f"lab name {lab!r} must match {LAB_NAME.pattern!r}")
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.]*(?:-[A-Za-z0-9_.]+)*", suffix):
        raise ValueError(
            f"name suffix {suffix!r} must start with a letter and hold no '--'"
        )
    return f"{lab}--{suffix}"


def build_image(scratch: Path, the_lab_pin: Path, tag: str = "dev") -> str:
    """Build the agent image with podman-hpc and make it visible to every node.

    The build context is ``containers/agent/``; the patched the_lab.api pin is added as the
    named context ``the_lab_src`` through ``git archive`` (tracked files only, so a stray
    file in the pin cannot reach the image). ``podman-hpc build`` leaves the image in
    node-local storage; ``podman-hpc migrate`` then copies a read-only squashed image to
    the shared folder under ``scratch`` (measured: both steps are needed).

    Parameters
    ----------
    scratch : Path
        The lab's podman folder, as for :func:`podman_env`. Must exist.
    the_lab_pin : Path
        Git clone of the patched the_lab.api (``scripts/install_the_lab_api.sh``).
    tag : str
        Image tag.

    Returns
    -------
    str
        The image reference, ``localhost/autoresearch-agent:<tag>``.

    Raises
    ------
    FileNotFoundError
        If ``scratch`` or ``the_lab_pin`` does not exist.
    subprocess.CalledProcessError
        If ``git``, ``podman-hpc build`` or ``podman-hpc migrate`` fails.
    """
    for folder in (scratch, the_lab_pin / ".git"):
        if not folder.is_dir():
            raise FileNotFoundError(f"{folder} does not exist")
    if not _NAME.fullmatch(tag):
        raise ValueError(f"bad image tag {tag!r}")
    image, env = f"{IMAGE_NAME}:{tag}", podman_env(scratch)
    with tempfile.TemporaryDirectory(dir=scratch) as context:
        archive = subprocess.run(  # noqa: S603
            ["git", "-C", str(the_lab_pin), "archive", "--format=tar", "HEAD",  # noqa: S607
             "pyproject.toml", "uv.lock", "MANIFEST.in", "the_lab"],
            check=True, capture_output=True, env={"PATH": "/usr/bin:/bin"},
        )  # fmt: skip
        with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
            tar.extractall(context, filter="data")
        for step in (
            ["build", "--build-context", f"the_lab_src={context}", "-t", image,
             "-f", str(CONTAINERFILE_DIR / "Containerfile"), str(CONTAINERFILE_DIR)],
            ["migrate", image],
        ):  # fmt: skip
            subprocess.run(["podman-hpc", *step], check=True, env=env)  # noqa: S603, S607
    return image


def check_private(
    path: Path,
    folder: bool = False,
    root: Path | None = None,
    private_parent: bool = False,
) -> Path:
    """Return ``path`` if it is a regular file (or, with ``folder``, a folder) of yours that only you can open.

    Checked with ``lstat``, so a link is refused rather than followed. Used for every secret
    file the lab reads or writes (the Claude token, the admin login, env files) and the
    folder an env file is made in. With ``root`` (a lab's private repository, ``<pa>/private/<lab>``, or ``<pa>/private`` for the Claude token),
    every folder from ``root`` down to ``path`` must be a real folder too: a ``secrets`` folder that is a link
    to a folder anyone can list would otherwise pass. The parents above ``root`` may be links (the home path of a site goes through one).
    With ``private_parent`` the folder holding ``path`` (followed, so give a resolved parent) must be yours and not writable by group or
    others (read is allowed), or have the sticky bit and belong to you or to root: whoever can write in it can otherwise rename ``path``
    and put a folder of their own in its place.

    Raises
    ------
    ValueError
        If the path is a link or of another kind, belongs to another user, or has any group
        or other permission bit (mode 600 for a file, 700 for a folder); or, with ``root``, if it is not
        under ``root`` or a folder between ``root`` and it (``root`` included) is a link or not a folder; or, with
        ``private_parent``, if the folder holding it belongs to another user or group or others can write in it (unless it is sticky and
        yours or root's).
    FileNotFoundError
        If it does not exist.
    """
    info = path.lstat()
    kind, mode = (stat.S_ISDIR, "700") if folder else (stat.S_ISREG, "600")
    if not kind(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError(
            f"{path} must be a {'folder' if folder else 'regular file'} of yours with mode {mode}"
        )
    if root is not None:
        if root not in path.parents:
            raise ValueError(f"{path} is not inside the private repository {root}")
        for parent in (p for p in path.parents if root in (p, *p.parents)):
            if not stat.S_ISDIR(parent.lstat().st_mode):
                raise ValueError(f"{parent} must be a real folder, not a link")
    if private_parent:
        info = path.parent.stat()
        if not (
            info.st_mode & stat.S_ISVTX and info.st_uid in (0, os.getuid())
        ):  # a sticky folder lets nobody else rename an entry of yours
            if info.st_uid != os.getuid():
                raise ValueError(
                    f"{path.parent} must be a folder of yours: someone else could replace {path.name}"
                )
            if info.st_mode & 0o022:
                raise ValueError(f"{path.parent} must not be writable by group or others, unless it has the sticky bit, or they could replace {path.name} with their own folder: run `chmod go-w {path.parent}`")  # fmt: skip
    return path


def read_claude_token(
    path: Path,
    *,
    real_claude: bool = True,
    probe_command: list[str] | None = None,
    slot_scripted: bool = False,
) -> str:
    """Return the Claude token in the private file ``path``; the placeholder goes with a scripted command only, a real token with ``claude`` only (G40).

    A lab rehearsed without a token has a token file holding :data:`REHEARSAL_TOKEN` and a scripted agent command
    (``lab_manager.agent_command``), and may have a scripted probe session (``usage.probe_command``). The one place
    every launch reads the token (the agents' start, the lab's own usage reading, ``serve``'s start) goes through
    here, so that no real ``claude`` is ever started with the placeholder, and no scripted command, which runs with
    the agents' mounts, ever receives a real token.

    A test lab may script one agent slot (``lab_manager.scripted``) while every other agent runs the real ``claude``:
    its token file then holds the real token, and the scripted slot's launch (``slot_scripted``) is handed the
    placeholder instead, whatever the file holds.

    Parameters
    ----------
    path : Path
        The token file.
    real_claude : bool
        False if the launch is of a scripted command (``agent_command``, or ``probe_command`` for the usage reading).
    probe_command : list of str or None
        ``usage.probe_command``, for ``serve``'s start, which checks both settings against the token in one call.
    slot_scripted : bool
        True for the launch of an agent slot of ``lab_manager.scripted`` (with ``real_claude`` false): the real token
        in the file is allowed and is not returned; the placeholder is.

    Raises
    ------
    ValueError
        If the file is not private (:func:`check_private`), holds the placeholder and ``real_claude`` is true, or
        holds anything else and ``real_claude`` is false (unless ``slot_scripted``) or ``probe_command`` is set.
    """
    token = (
        check_private(path, root=path.parent.parent).read_text().strip()
    )  # the token is <private repository>/secrets/claude_token (lab_manager.serve)
    if real_claude and token == REHEARSAL_TOKEN:
        raise ValueError(
            f"{path} holds the rehearsal placeholder: a real claude cannot be started; set lab_manager.agent_command (lab_manager.scripted for one slot, usage.probe_command for the usage reading) or put a real token there"
        )
    if slot_scripted and not real_claude and probe_command is None:
        return (
            REHEARSAL_TOKEN  # the file's real token is for the agents that run claude
        )
    if (not real_claude or probe_command is not None) and token != REHEARSAL_TOKEN:
        raise ValueError(
            f"lab_manager.agent_command and usage.probe_command replace claude, so {path} must hold the rehearsal placeholder {REHEARSAL_TOKEN}, not a real token: a scripted command must never receive a real token"
        )
    return token


def write_env_file(path: Path, variables: Mapping[str, str]) -> None:
    """Create a new mode-600 env file for ``podman-hpc run --env-file`` (secrets go here).

    Secrets must never be ``-e NAME=value``: the podman-hpc command line is visible to
    every user in ``ps``. The file is created exclusively with mode 600, so it is never
    readable by others, not even briefly, and an existing file (or link) is refused.

    Parameters
    ----------
    path : Path
        New file, in a folder of yours that only you can open (checked).
    variables : Mapping[str, str]
        Names (from ``SECRET_NAMES``) and values. A value with a line break would add a
        variable of its own, so it is refused.

    Raises
    ------
    ValueError
        If a name is not in ``SECRET_NAMES``, a value is empty or has a line break or NUL,
        or the folder is not yours with mode 700.
    FileExistsError
        If ``path`` exists.
    """
    check_private(
        path.parent, folder=True, root=path.parent.parent
    )  # env files live in ``<sockets>/env``: the root is the sockets folder, made by ``start`` under /tmp, outside the private repository
    lines = []
    for key, value in variables.items():
        if key not in SECRET_NAMES or not value or re.search(r"[\r\n\0]", value):
            raise ValueError(f"bad env-file entry {key!r}")
        lines.append(f"{key}={value}\n")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write("".join(lines))


def write_managed_settings(folder: Path, site_hook: Path | None = None) -> None:
    """Write Claude Code's managed settings and an empty drop-in folder into ``folder``.

    ``folder`` is mounted read-only at ``/etc/claude-code`` in every agent container, so
    the agent cannot change what it holds; the read-only mount, not file ownership,
    protects it (Plan L602). Key names are those of the interface specification, Section
    1.4 (Plan L602: ``allowManagedHooksOnly``, ``crossSessionInbound``, deny rules, hooks,
    status line); SP-cli found each name in the 2.1.336 binary. ``permissions.allow`` holds one ``mcp__lab__<name>``
    rule for each tool of :data:`LAB_READ_RECORD_TOOLS` (D-193); every other tool call is judged by the auto-mode classifier. The lab hooks are commands
    under ``/opt/lab/hooks/`` (mounted by the launcher); their scripts are a later work
    package. The shape of the NERSC entry is copied from NERSC's own
    ``/etc/claude-code/managed-settings.json`` on Perlmutter (checked 2026-12-13).

    Parameters
    ----------
    folder : Path
        Folder to fill; created if missing. Rewritten at every start of the lab manager.
    site_hook : Path or None
        The site's guard script (Perlmutter: NERSC's filesystem guard), run for every
        ``Bash`` call with the image's ``/usr/bin/python3 -I`` (isolated: nothing an agent
        can write is imported) through ``lab-guard``, so that a
        crash, timeout or oversized command blocks the call instead of letting it through.
        It must be mounted at the same path (``read_only_mounts`` of
        :func:`agent_run_command`). ``onFailure`` needs Claude Code 2.1.295 or later (docs,
        "Hooks reference"; the name is in the 2.1.336 binary).

    Raises
    ------
    ValueError
        If ``site_hook`` is not a plain absolute path.
    FileExistsError
        If ``managed-settings.d`` holds anything; the drop-in folder must stay empty.
    """
    command = lambda name: {"type": "command", "command": f"{HOOKS_DIR}/{name}"}  # noqa: E731
    hook = lambda name: command(name) | {"timeout": HOOK_SECONDS}  # noqa: E731
    hooks: dict[str, list] = {
        "PostToolUse": [{"hooks": [hook("post_tool")]}],
        "Stop": [{"hooks": [hook("stop")]}],
        # One script for both sources; it asks the lab for text only for the sources the lab
        # has a route for (spec Section 5.4; ``resume``: WP9a, ``compact``: WP14).
        "SessionStart": [
            {"matcher": source, "hooks": [hook("session_start")]}
            for source in ("compact", "resume")
        ],
    }
    if site_hook is not None:
        if not site_hook.is_absolute() or not re.fullmatch(
            r"[\w./+-]+", str(site_hook)
        ):
            raise ValueError(
                f"site_hook must be a plain absolute path, got {site_hook}"
            )
        guard = shlex.join(
            [
                GUARD_WRAPPER,
                str(GUARD_SECONDS),
                "/usr/bin/python3",
                "-I",
                str(site_hook),
            ]
        )
        hooks["PreToolUse"] = [{"matcher": "Bash", "hooks": [{
            "type": "command", "command": guard, "timeout": HOOK_SECONDS,
            "onFailure": "block",
        }]}]  # fmt: skip
    # The agent writes its own ~/.claude/settings.json, which --setting-sources=user loads:
    # only managed permission rules count, and bypass mode is off (both names are in the
    # 2.1.336 binary; behaviour is SP-agent's to test).
    # ``skipAutoPermissionPrompt`` only drops the one-time notice that blocks an unattended start in auto mode: it is
    # read from managed, user and ``--settings`` files (2.1.336 binary, the function that decides to show the notice) and
    # documented as "User or managed" (<https://code.claude.com/docs/en/settings-reference>). It grants nothing.
    settings = {
        "allowManagedHooksOnly": True,
        "allowManagedPermissionRulesOnly": True,
        "skipAutoPermissionPrompt": True,
        "crossSessionInbound": "refuse",
        "permissions": {
            "allow": [
                f"mcp__lab__{name}" for name in sorted(LAB_READ_RECORD_TOOLS)
            ],  # resolve at once, with no classifier (permission-modes docs, "How auto mode evaluates actions")
            "deny": ["SendMessage", "ListAgents"],
            "disableBypassPermissionsMode": "disable",
            "additionalDirectories": READ_DIRS,
        },
        "hooks": hooks,
        "statusLine": command("status_line"),
    }
    dropin = folder / "managed-settings.d"
    folder.mkdir(parents=True, exist_ok=True)
    dropin.mkdir(exist_ok=True)
    if any(dropin.iterdir()):
        raise FileExistsError(f"{dropin} must stay empty")
    temporary = folder / ".managed-settings.json.tmp"
    temporary.write_text(json.dumps(settings, indent=2) + "\n")
    temporary.replace(folder / "managed-settings.json")  # atomic: never half-written
    for path in (folder, dropin, folder / "managed-settings.json"):
        path.chmod(0o755 if path.is_dir() else 0o644)


def write_first_run_state(home: Path, project: Path) -> None:
    """Create ``home/.claude.json`` with the answers to Claude Code's first-run questions, unless the file exists.

    An empty home makes Claude Code 2.1.336 stop at its welcome and theme screens and at the dialog that asks
    whether to trust the working folder, where nobody can answer. The file holds three facts:

    - ``hasCompletedOnboarding``: the onboarding is done (no theme or login screen). Not in Claude Code's
      documentation; the key is in the 2.1.336 binary and in a used ``~/.claude.json``.
    - ``projects[<project>].hasTrustDialogAccepted``: the folder is trusted. Documented: "set
      ``projects["<path>"].hasTrustDialogAccepted`` to ``true`` in ``~/.claude.json``, where ``<path>`` is the
      repository root, or the folder itself outside a repository"
      (<https://code.claude.com/docs/en/permissions>, "What runs before you trust a folder"). The trust of the
      home directory itself is session-only (2.1.336 binary), so ``project`` must not be ``home``.
    - ``hasSeenAutoDefaultNotice``: the notice that auto mode is the built-in default was shown (it is a notice
      on the first screen, which a session started by a lab does not need).

    The auto-mode entry warning is not here but in the managed settings (:func:`write_managed_settings`), where the
    agent cannot unset it. The file is created exclusively with mode 600 and never rewritten: what Claude Code
    adds later (its own state, an account's login) stays, and a resumed agent keeps its file.

    Parameters
    ----------
    home : Path
        The agent's home (``/home/agent`` in the container), which must exist.
    project : Path
        The working folder as Claude Code sees it (``/work`` for an agent, the folder it is started in for the probe).
    """
    state = {"hasCompletedOnboarding": True, "hasSeenAutoDefaultNotice": True, "projects": {str(project): {"hasTrustDialogAccepted": True}}}  # fmt: skip
    try:
        fd = os.open(home / ".claude.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)  # fmt: skip
    except FileExistsError:
        return
    with os.fdopen(fd, "w") as handle:
        json.dump(state, handle, indent=2)
        handle.write("\n")


def agent_run_command(
    *,
    image: str,
    name: str,
    agent_id: str,
    model: str,
    effort: str,
    session_id: str,
    resume: bool,
    agent_flags: Sequence[str],
    env_file: Path,
    clone: Path | None,
    home: Path,
    socket_dir: Path | None,
    managed_dir: Path | None,
    role_file: Path,
    read_only_mounts: Mapping[str, Path] | None = None,
    command: Sequence[str] | None = None,
    prompt: str | None = None,
) -> list[str]:
    """Return the exact ``podman-hpc run`` argument list for one agent.

    Run it with ``env=podman_env(scratch)``. Every choice closes a measured hole
    (``docs/sites/perlmutter.qmd`` section 3, ``docs/design/agent_image.qmd``):

    - ``--userns=keep-id:uid=1000,gid=1000``: the agent's non-root user is the host user.
      The proxy's socket is mode 0600 in a 0700 folder, and with the default user
      namespace the image's user maps to a subordinate uid and is refused (measured).
    - ``--cap-drop=all`` and ``no-new-privileges``: no capability, and no setuid program
      (``mount`` in the image) can regain one, so a read-only mount stays read-only.
    - ``CONTAINER_LIMITS``: seccomp on, read-only image with a bounded ``/tmp``, memory
      and process limits, podman-hpc's mount hook off (measured, see the constant).
    - ``agent_flags``: the site file's ``containers.agent_flags``, which must set the agent
      network (without it podman maps the node's own address into the container). They
      come first, so a site flag cannot override a lab flag that podman takes the last of;
      ``--privileged``, ``--cap-add`` and host namespaces are refused.
    - Only the mounts below, all read-only except the clone and home.
    - Secrets only through ``--env-file``, which must be a mode-600 file owned by you.
    - **The stand-in professor** (test labs; spec Section 1.3, stand-in row) is the call with
      ``clone``, ``socket_dir`` and ``managed_dir`` all ``None``: no clone, no proxy socket, no
      forwarder and no MCP configuration, so it reaches the lab only as the professor would; its
      working folder is its home, and ``read_only_mounts`` are its own (notebook, inbox, console
      sockets). Giving some of the three and not the others is refused.

    Parameters
    ----------
    image : str
        Image reference (by digest in production).
    name : str
        Container name, unique per running agent.
    agent_id : str
        The agent's id (``THE_LAB_USER``).
    model, effort : str
        Full model id and effort level (``low`` to ``max``) for Claude Code.
    session_id : str
        UUID of the Claude session: created with ``--session-id`` on a first start,
        continued with ``--resume`` and ``--system-prompt-snapshot=off`` when ``resume``
        (otherwise a changed role file would not reach the resumed session, SP-cli).
    resume : bool
        Whether the session exists already.
    prompt : str or None
        The first message of the turn that this start (or resume) begins, given to ``claude`` as its
        positional argument; without one an interactive session waits for input (G24). ``None``:
        :data:`FIRST_PROMPT`, or :data:`STANDIN_PROMPT` for the stand-in. Ref: Claude Code CLI
        reference, ``claude "query"`` and ``claude -r "<session>" "query"``
        (<https://code.claude.com/docs/en/cli-reference>, read 15 Dec 2026). UNVERIFIED with a real
        session that the query starts a turn at a resume (proof S12).
    agent_flags : Sequence[str]
        Site flags such as ``["--network=pasta:--map-guest-addr,none"]``.
    env_file : Path
        Mode-600 file with the secrets (see :func:`write_env_file`).
    clone, home : Path
        The agent's own clone (``/work``; ``None`` for the stand-in) and home (``/home/agent``, holds ``.claude``), read-write.
    socket_dir : Path or None
        Folder holding only this agent's ``proxy.sock``; mounted read-only at ``/run/lab/sock``.
    managed_dir : Path or None
        Folder written by :func:`write_managed_settings`; read-only at ``/etc/claude-code``.
    role_file : Path
        The role prompt, read-only at ``/opt/lab/role.md``.
    read_only_mounts : Mapping[str, Path] or None
        Further read-only mounts, container path to host path (hooks at ``/opt/lab/hooks``,
        notebook, library, mirror, the site hook at its own path, public data).
    command : Sequence[str] or None
        Replaces the Claude command (site tests use a harmless one).

    Returns
    -------
    list[str]
        ``["podman-hpc", "run", ...]``.

    Raises
    ------
    ValueError
        On a bad name, effort, session id, mount path, or env file (not a regular file of
        yours with mode 600), if ``agent_flags`` sets no network (in the ``--network=``
        form) or a flag that weakens the wall, or if ``clone``, ``socket_dir`` and
        ``managed_dir`` are not all given or all ``None``.
    FileNotFoundError
        If a host path does not exist.
    """
    for label, value in (("name", name), ("agent_id", agent_id), ("model", model)):
        if not _NAME.fullmatch(value):
            raise ValueError(f"bad {label} {value!r}")
    if effort not in EFFORTS:
        raise ValueError(f"effort must be one of {EFFORTS}, got {effort!r}")
    uuid.UUID(session_id)  # raises ValueError if it is not a UUID
    if not any(flag.startswith("--network") for flag in agent_flags) or any(
        WEAKENING_FLAG.match(flag) for flag in agent_flags
    ):  # fmt: skip
        raise ValueError(f"agent_flags must set the agent network and nothing that "
                         f"weakens the wall: {agent_flags}")  # fmt: skip
    check_private(
        env_file, root=env_file.parent.parent
    )  # the root is the sockets folder, as in ``write_env_file``
    standin = clone is None
    prompt = prompt or (STANDIN_PROMPT if standin else FIRST_PROMPT)
    if not prompt.strip() or "\0" in prompt:
        raise ValueError("prompt must be a non-empty text without NUL")
    if {socket_dir is None, managed_dir is None, agent_id == "standin"} != {standin}:
        raise ValueError("clone, socket_dir and managed_dir are all given (an agent) or all None (the stand-in, and only it)")  # fmt: skip

    mounts = [] if standin else [(clone, WORK_DIR, "rw")]
    mounts += [(home, AGENT_HOME, "rw")]
    mounts += (
        []
        if standin
        else [(socket_dir, SOCKET_DIR, "ro"), (managed_dir, MANAGED_DIR, "ro")]
    )
    mounts += [(role_file, ROLE_FILE, "ro")]
    mounts += [
        (host, target, "ro") for target, host in (read_only_mounts or {}).items()
    ]
    volume_flags = []
    for host, target, mode in mounts:
        if UNMOUNTABLE.search(f"{host}{target}") or not Path(host).exists():
            raise ValueError(f"bad or missing mount {host} -> {target}")
        volume_flags += ["-v", f"{host}:{target}:{mode}"]

    # Claude Code expands ``${VAR}`` in a server's ``env`` from the container's environment, so the password is in
    # no command line. ``lab`` is the lab's own tool server (``hooks/lab_mcp``, spec Section 5.1); ``the_lab`` is the_lab.api's bridge.
    env = {
        v: f"${{{v}}}" for v in ("THE_LAB_API_URL", "THE_LAB_USER", "THE_LAB_PASSWORD")
    }
    mcp = {"mcpServers": {
        "the_lab": {
            "command": "/opt/the_lab/bin/python",
            "args": ["/opt/the_lab/lib/python3.12/site-packages/the_lab/agent_skills/skills/lab_api_mcp.py"],
            "env": env,
        },
        "lab": {"command": "/usr/bin/python3", "args": ["-I", f"{HOOKS_DIR}/lab_mcp"], "env": env},
    }}  # fmt: skip
    claude = [
        "claude", "--permission-mode=auto", f"--model={model}", f"--effort={effort}",
        f"--append-system-prompt-file={ROLE_FILE}", *([] if standin else [f"--mcp-config={json.dumps(mcp)}"]),
        "--strict-mcp-config", "--setting-sources=user",
        *([f"--resume={session_id}", "--system-prompt-snapshot=off"] if resume
          else [f"--session-id={session_id}"]),
        prompt,  # last: the one positional argument (every option above uses the ``=`` form)
    ]  # fmt: skip
    return [
        "podman-hpc", "run", "--rm", "--init", "--interactive", "--tty", "--sig-proxy=false", "--name", name,  # D-216
        *agent_flags,  # before the lab's own flags, which win where podman takes the last
        f"--userns=keep-id:uid={AGENT_UID},gid={AGENT_UID}",
        "--cap-drop=all", "--security-opt=no-new-privileges", *CONTAINER_LIMITS,
        "--env-file", str(env_file),
        "-e", f"HOME={AGENT_HOME}",
        *([] if standin else ["-e", f"THE_LAB_API_URL={API_URL}", "-e", f"THE_LAB_USER={agent_id}", "-e", f"MCP_TIMEOUT={MCP_TIMEOUT_MS}"]),
        "-e", "DISABLE_AUTOUPDATER=1",
        *volume_flags, "-w", STANDIN_DESK if standin else WORK_DIR, image,
        *((command or claude) if standin else ("sh", "-c", FORWARD_THEN_EXEC, "agent", *(command or claude))),
    ]  # fmt: skip
