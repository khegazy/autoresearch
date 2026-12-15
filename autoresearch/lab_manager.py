"""The lab manager's process: ``autoresearch start`` and ``autoresearch serve`` (WP9a).

``start`` is the owner's one command and also the cold start (interface specification
Sections 7 and 9). It checks the lock record, chooses the sockets folder and starts the
lab's tmux server with a session ``<lab>--serve`` running ``autoresearch serve``. ``serve``
claims the lock record and runs the cold-start steps of Section 9 in order, then serves the
agents' proxy sockets until it is told to stop. Steps whose components do not exist yet are
marked ``HOOK`` below, each with the package that owns it; :func:`serve` calls ``after_step``
after every step, which is how the cold-start proof S16 kills the process between any two
steps.

What the lock record is for: the lab has one writer, on one login node (Section 9, "Lock
record"). The record names the host, the process and its start time; a second ``start``
refuses while that process lives, replaces a record whose process is gone, and replaces one
of another host only with ``--force-takeover``.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import fcntl
import json
import logging
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path
from typing import Annotated, Any, NamedTuple

import httpx
import yaml
from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from autoresearch.agent import (
    AGENT_UID,
    CONTAINER_LIMITS,
    LAB_NAME,
    check_private,
    lab_name,
    podman_env,
    write_managed_settings,
)
from autoresearch.backup import (
    BackupConfig,
    BackupError,
    backup_roots,
    interrupted_restore,
    restore,
    run_backups,
)
from autoresearch.control import (
    Control,
    UsageConfig,
    console_command,
    progress_times,
    serve_control,
)
from autoresearch.durable import JsonlLog
from autoresearch.flow_tools import FlowTools, Messenger
from autoresearch.git_fetch import bundle_branch, fetch_commit, lab_git
from autoresearch.lab_tools import make_handler, run_locked
from autoresearch.lab_view import LabView
from autoresearch.pings import PingConfig, RefusalMonitor
from autoresearch.proxy import Agent, Json, LabTools, Proxy, serve_proxy
from autoresearch.records import Approach, recover_notebook
from autoresearch.sessions import (
    MIRROR_MOUNT,
    AgentsConfig,
    LabManagerConfig,
    Sessions,
    pane_dead,
    run_tmux,
)
from autoresearch.submission import (
    Settings,
    SiteSettings,
    Submission,
    provenance,
    write_lab_files,
)
from autoresearch.trial import utc_now, write_durable
from autoresearch.trial_tools import TrialTools

logger = logging.getLogger(__name__)
COMMAND_NAMES = (
    "pause",
    "stop",
    "resume",
    "replace",
    "reload",
    "status",
)  # the owner's commands (spec Section 7)
PUBLIC_REPO = Path(__file__).resolve().parents[1]
_SUN_PATH_BYTES = 107  # spec Section 1.2, "Length"
_LONGEST_SOCKET = "agents/investigator-IV-001/proxy.sock"  # spec Section 1.2, rule 4
STEP_PERIOD_S = (
    10.0  # submission's step (approvals, holds, launch, follow) runs this often
)
START_TIMEOUT_S = 60.0  # `start` waits this long for serve to claim the lock
# serve waits this long for `serve.lock.claim`: long enough for a racing claim, not a restore
CLAIM_WAIT_S = 10.0
SERVER_TIMEOUT_S = 60.0  # and a the_lab.api server this long to listen


def _absolute(path: Path) -> Path:
    if not path.is_absolute():
        raise ValueError(
            f"{path}: paths in configuration are absolute (spec Section 0)"
        )
    return path


AbsPath = Annotated[Path, AfterValidator(_absolute)]


class _Keys(BaseModel):
    """Only the keys 9a reads; the full ``lab.yaml`` model (spec Section 2) replaces these."""

    model_config = ConfigDict(extra="ignore", frozen=True)


class LabPaths(_Keys):
    """``paths``: the site file, the lab's scratch folder, notebook, library, and the_lab.api's Python."""

    site_file: AbsPath
    scratch: AbsPath
    notebook: AbsPath
    library: AbsPath
    # PROPOSED keys (the spec names no home for them): the Python of the pinned the_lab.api, the
    # folder mounted at /opt/lab/hooks (scripts: WP14; ``session_start``: WP9a) and the role pack
    # (``<role>.md``, WP10). The last two default to folders of the public repository.
    the_lab_python: AbsPath
    # Where serve writes the nightly backups. Required, with no default, so that no lab falls
    # back to the small home folder: the owner keeps them in the group's CFS project folder,
    # <CFS>/khegazy/<project>/backups (Q-ENV-7; spec Section 1.2, R5-36).
    backup_dir: AbsPath
    hooks_dir: AbsPath = PUBLIC_REPO / "hooks"
    role_dir: AbsPath = PUBLIC_REPO / "roles"


class LabYaml(_Keys):
    """The part of ``lab.yaml`` the lab manager reads (spec Section 2.3)."""

    lab: dict[str, Any]  # ``instance`` (``agent.LAB_NAME``) and ``site``
    paths: LabPaths
    agents: AgentsConfig
    lab_manager: LabManagerConfig = LabManagerConfig()
    usage: UsageConfig = UsageConfig()
    communication: dict[str, Any] = Field(
        default_factory=lambda: {"message_max_chars": 4000}
    )
    # PROPOSED keys (WP12, docs/design/backup.qmd): time, timezone, keep.
    backup: BackupConfig = BackupConfig()


class Containers(_Keys):
    """``containers`` of the site file (spec Section 2.2)."""

    podman_scratch: AbsPath
    agent_flags: list[str]
    scorer_flags: list[str] = [
        "--network=none"
    ]  # also the fetch container's flags (spec Section 2.2)


class SiteYaml(_Keys):
    """The part of the site file the lab manager reads."""

    containers: Containers
    site_hook: AbsPath | None = None
    slurm_rate: str = "10/300"


def load_config(private: Path) -> tuple[LabYaml, SiteYaml]:
    """Read ``<private>/lab.yaml`` and the site file it names.

    HOOK (spec Section 2.1, cold-start step 3): the full pydantic models with
    ``extra="forbid"``, the check that both repositories are committed and the list of
    ``null`` placeholders belong to the configuration package, which does not exist yet.
    The ``lab_manager`` and ``agents`` keys are validated here with their final models.

    Raises
    ------
    ValueError
        If a key is missing or wrong, ``lab.instance`` differs from the folder name, or is not
        a lab name (``agent.LAB_NAME``, no ``--``: every container and tmux name is
        ``<lab>--<suffix>``).
    """
    lab = LabYaml.model_validate(yaml.safe_load((private / "lab.yaml").read_text()))
    if lab.lab.get("instance") != private.name:
        raise ValueError(
            f"lab.instance {lab.lab.get('instance')!r} must be the folder name {private.name!r}"
        )
    if not LAB_NAME.fullmatch(private.name):
        raise ValueError(f"lab.instance {private.name!r} must match {LAB_NAME.pattern}")
    return lab, SiteYaml.model_validate(yaml.safe_load(lab.paths.site_file.read_text()))


# ------------------------------------------------------------------------------ lock record


class LockHeld(RuntimeError):  # noqa: N818
    """Another lab manager holds the lock record, or the record cannot be judged."""


def process_start(pid: int) -> int | None:
    """Return the start time of process ``pid`` in clock ticks since boot, or ``None`` if it has ended.

    Field 22 of ``/proc/<pid>/stat`` (``proc(5)``); the name field (2) may hold spaces and
    brackets, so the fields are counted from its last ``)``. With the pid it identifies a
    process: a reused pid has another start time. A zombie (state ``Z``, field 3) has ended
    but keeps its entry until its parent reaps it, so it counts as ended: a killed ``serve``
    must not hold the lock while its tmux pane is slow to reap it.
    """
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    except (
        FileNotFoundError,
        ProcessLookupError,
    ):  # ESRCH: it ended between open and read
        return None
    return None if fields[0] in ("Z", "X") else int(fields[19])


def lock_status(state: Path) -> tuple[str, dict[str, Any] | None]:
    """Judge ``state/serve.lock``: ``free``, ``alive`` (a process of this host), ``stale`` (its process is gone) or ``other_host``.

    Returns the status and the record. Raises :class:`LockHeld` for a record that cannot be
    read, because nothing then says whether a lab manager runs; the owner removes the file
    after checking.
    """
    path = state / "serve.lock"
    try:
        data = path.read_bytes()[:65536]
    except FileNotFoundError:
        return "free", None
    try:
        record = json.loads(data)
        if not (isinstance(record["host"], str) and isinstance(record["pid"], int)
                and isinstance(record["process_start"], int) and isinstance(record["sockets"], str)):  # fmt: skip
            raise TypeError("a field has the wrong type")
    except (ValueError, KeyError, TypeError) as error:
        raise LockHeld(
            f"{path} cannot be read ({error}); remove it by hand after checking that no lab runs"
        ) from error
    if record["host"] != socket.gethostname():
        return "other_host", record
    return (
        "alive" if process_start(record["pid"]) == record["process_start"] else "stale"
    ), record


def claim_lock(
    state: Path, sockets: Path, force_takeover: bool = False
) -> dict[str, Any]:
    """Write this process into ``state/serve.lock``, or raise :class:`LockHeld`.

    Spec Section 9, "Lock record": a free record is created exclusively (``os.link`` of a
    finished temporary file fails if the name exists, so the record is never half-written
    and, on a shared file system, two nodes cannot both create it); a record whose process
    is gone is replaced; one of another host only with ``force_takeover``, and the old
    record is kept inside the new one as ``took_over_from``. A live process of this host is
    never replaced. Racing starts on one host are serialized by ``flock`` on
    ``serve.lock.claim``, waited for at most :data:`CLAIM_WAIT_S` (``restore`` holds it
    for as long as it runs, and then ``serve`` gives up).

    Returns
    -------
    dict
        The record written: ``host``, ``pid``, ``process_start``, ``started_at``, ``sockets``.
    """
    lock = state / "serve.lock"
    record: dict[str, Any] = {
        "host": socket.gethostname(), "pid": os.getpid(), "process_start": process_start(os.getpid()),
        "started_at": utc_now(), "sockets": str(sockets),
    }  # fmt: skip
    with (state / "serve.lock.claim").open("a") as guard:
        # Not a blocking flock: blocked in it, serve ignores the SIGHUP of `start` giving up
        # (measured), and would start headless when a long restore ends.
        deadline = time.monotonic() + CLAIM_WAIT_S
        while True:
            try:
                fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError as error:
                if time.monotonic() > deadline:
                    raise LockHeld(
                        f"{state / 'serve.lock.claim'} is held: a restore or another start is running"
                    ) from error
                time.sleep(0.1)
        status, old = lock_status(state)
        if status == "alive" and old is not None:
            raise LockHeld(
                f"a lab manager runs on this host (pid {old['pid']}); stop it first"
            )
        if status == "other_host" and old is not None:
            if not force_takeover:
                raise LockHeld(
                    f"a lab manager may run on {old['host']}; if that node is down, use --force-takeover"
                )
            record["took_over_from"] = old
        text = json.dumps(record, indent=2) + "\n"
        if status == "free":
            temporary = state / f"serve.lock.tmp.{os.getpid()}"
            write_durable(temporary, text, 0o600)
            try:
                os.link(temporary, lock)
            except (
                FileExistsError
            ) as error:  # another host created it since lock_status looked
                raise LockHeld(
                    f"{lock} was created by another lab manager just now"
                ) from error
            finally:
                temporary.unlink(missing_ok=True)
        else:
            write_durable(lock, text, 0o600)
    return record


def release_lock(state: Path, record: dict[str, Any]) -> None:
    """Remove ``state/serve.lock`` if it is still this process's record (a clean stop)."""
    status, current = lock_status(state)
    if status == "alive" and current is not None and current["pid"] == record["pid"]:
        (state / "serve.lock").unlink(missing_ok=True)


# ----------------------------------------------------------------------- sockets folder


def choose_sockets(
    recorded: str | None,
    base: Path = Path("/tmp"),  # noqa: S108
) -> tuple[Path, bool]:
    """Return the sockets folder and whether it was newly made (spec Section 1.2, "Sockets folder").

    A recorded folder (from a stale lock record) is reused only if ``lstat`` shows a real
    folder owned by this user with mode exactly 0700; if it exists and fails, refuse; if it
    is gone (a reboot), make ``<base>/ar-<16 hex>`` with ``os.mkdir(..., 0o700)``, drawing a
    new name if it exists. The longest planned socket path must fit ``sun_path``.

    Raises
    ------
    PermissionError
        If the recorded folder exists and fails the check.
    ValueError
        If a socket path would be too long.
    """
    if recorded is not None:
        path = Path(recorded)
        try:
            info = path.lstat()
        except FileNotFoundError:
            pass
        else:
            if not (
                path.is_dir()
                and not path.is_symlink()
                and info.st_uid == os.getuid()
                and (info.st_mode & 0o7777) == 0o700
            ):
                raise PermissionError(
                    f"{path} must be a real folder of yours with mode 0700; remove it or fix it"
                )
            return path, False
    while True:
        path = base / f"ar-{secrets.token_hex(8)}"
        if len(os.fsencode(path / _LONGEST_SOCKET)) > _SUN_PATH_BYTES:
            raise ValueError(
                f"{path / _LONGEST_SOCKET} is longer than {_SUN_PATH_BYTES} bytes"
            )
        try:
            path.mkdir(mode=0o700)
            return path, True
        except FileExistsError:
            continue


# --------------------------------------------------------------------------- the_lab.api


def start_server(
    name: str,
    python: Path,
    repo: Path,
    sockets: Path,
    home: Path,
    admin: tuple[str, str],
    rate: str,
) -> subprocess.Popen[bytes]:
    """Start one the_lab.api server on ``<sockets>/<name>.sock`` and return when it listens.

    Command and environment are those of ``docs/design/the_lab_api.qmd`` section 4 and spec
    Section 1.5 (git ignores system and global configuration and has a lab identity; the
    Slurm rate limit and its file are shared by both servers). The environment is built, not
    inherited. The server is told to die with this process (``PR_SET_PDEATHSIG``, Linux
    ``prctl(2)``), so a killed lab manager leaves none behind; a leftover socket file from a
    killed server is removed, but a socket something still listens on is refused. Its standard
    error goes to ``<home>/server.log``.

    Raises
    ------
    RuntimeError
        If a server already listens on the socket, the process exits, or it does not listen
        within :data:`SERVER_TIMEOUT_S`.
    """
    path = sockets / f"{name}.sock"
    with socket.socket(socket.AF_UNIX) as probe:
        if probe.connect_ex(str(path)) == 0:
            raise RuntimeError(f"something already listens on {path}")
    path.unlink(missing_ok=True)
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    identity = {"NAME": "lab", "EMAIL": "lab@localhost"}
    env = {
        "PATH": "/usr/bin:/bin", "HOME": str(home), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
        **{f"GIT_{who}_{key}": value for who in ("AUTHOR", "COMMITTER") for key, value in identity.items()},
        "THE_LAB_SLURM_RATE": rate, "THE_LAB_SLURM_RATE_FILE": str(sockets / "slurm_rate.log"),
        "THE_LAB_REPO": str(repo), "THE_LAB_USER": admin[0], "THE_LAB_PASSWORD": admin[1],
    }  # fmt: skip

    def die_with_parent() -> None:  # runs in the child before exec
        import ctypes

        ctypes.CDLL(None).prctl(1, signal.SIGTERM)  # PR_SET_PDEATHSIG = 1

    with (home / "server.log").open("ab") as log:
        server = subprocess.Popen(  # noqa: S603
            [str(python), "-m", "uvicorn", "the_lab.app:app", "--uds", str(path), "--log-level", "warning"],
            env=env, stdout=log, stderr=log, preexec_fn=die_with_parent,
        )  # fmt: skip
    deadline = time.monotonic() + SERVER_TIMEOUT_S
    while True:
        with socket.socket(socket.AF_UNIX) as probe:
            if probe.connect_ex(str(path)) == 0:
                return server
        if server.poll() is not None or time.monotonic() > deadline:
            server.kill()
            server.wait()  # reaped, so no zombie is left behind
            raise RuntimeError(
                f"the_lab.api server {name} did not start; see {home / 'server.log'}"
            )
        time.sleep(0.2)


# ------------------------------------------------------------------------------- serve


async def serve(
    private: Path,
    sockets: Path,
    *,
    force_takeover: bool = False,
    after_step: Callable[[int], None] = lambda step: None,
    agent_command: Sequence[str] | None = None,
) -> None:
    """Run the cold start of spec Section 9, then serve the agents' sockets until told to stop.

    Parameters
    ----------
    private : pathlib.Path
        ``<pa>/private/<lab>``.
    sockets : pathlib.Path
        The sockets folder chosen by :func:`start`.
    force_takeover : bool
        Replace the lock record of another host.
    after_step : Callable[[int], None]
        Called with the step number (1 to 13) after each step, including the hooks; S16 uses
        it to kill the process between steps.
    agent_command : Sequence[str] or None
        Replaces Claude in every agent container (site tests; no real session is started).

    Notes
    -----
    Steps 1 and the folder of step 2 are :func:`start`'s; the lock record is claimed here
    (step 2), after the two secret files have been checked, so a bad secret stops ``serve``
    before it holds the lock. Step 11 also starts the owner's control socket and the
    :class:`~autoresearch.control.Control` loop (usage rule, watchdog; WP9c). On SIGTERM,
    SIGINT or SIGHUP the proxy and the servers stop and the lock is released; agent sessions
    are left running in tmux (the owner's ``stop`` command winds them down), and the next
    cold start ends and resumes them.
    """
    # HOOK (WP2a config package, step 3): validity and clean repositories
    lab, site = load_config(private)
    state, root = private / "state", lab.paths.scratch
    login = check_private(private / "secrets" / "thelab_admin").read_text().strip()
    user, _, password = login.partition(":")
    if not (user and password) or "\n" in login:
        raise ValueError("secrets/thelab_admin must be one line user:password")
    admin = (user, password)
    claude_token = check_private(private.parent / "secrets" / "claude_token")
    loop, stop, lock = asyncio.get_running_loop(), asyncio.Event(), asyncio.Lock()
    for name in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        loop.add_signal_handler(name, stop.set)
    after_step(1)
    record = claim_lock(state, sockets, force_takeover)  # step 2 (the lock record)
    servers: list[subprocess.Popen[bytes]] = []
    proxy: Proxy | None = None
    proxy_task: asyncio.Task[None] | None = None
    sessions: Sessions | None = None
    backups: asyncio.Task[None] | None = None
    submission: Submission | None = None
    submission_task: asyncio.Task[None] | None = None
    events: JsonlLog | None = None
    decisions: JsonlLog | None = None
    control_socket: asyncio.Task[None] | None = None
    control_loop: asyncio.Task[None] | None = None
    try:
        # HOOK (WP10): a takeover is a decision-log entry (kind takeover) and the event
        # lab_manager.takeover; ``record["took_over_from"]`` holds what to report.
        after_step(2)
        after_step(3)  # HOOK (config package): both repositories clean and valid
        # Step 4: repair the notebook (a stale .git/index.lock, temporary files, records written but
        # not committed); JsonlLog repairs its own tail on open. Git's default `core.fsync` leaves loose
        # objects unsynced (`git help config`, core.fsync: the default is committed,-loose-object), so an
        # acknowledged commit could lose its objects in a node crash; `all` hardens them.
        # Ref: https://git-scm.com/docs/git-config#Documentation/git-config.txt-corefsync (git 2.51).
        recover_notebook(lab.paths.notebook)
        lab_git(lab.paths.notebook, "config", "core.fsync", "all")
        events = JsonlLog(
            state / "events.jsonl"
        )  # the one writer object of the journal: a second would repeat sequence numbers
        after_step(4)
        # A lab.yaml without `templates` runs no trials (the configuration package will make them required).
        raw, site_raw = yaml.safe_load((private / "lab.yaml").read_text()), yaml.safe_load(lab.paths.site_file.read_text())  # fmt: skip
        if "templates" not in raw:
            logger.error(
                "lab.yaml has no `templates`: this lab offers no trial tools and runs no trials"
            )
        settings = Settings.model_validate(raw) if "templates" in raw else None
        site_settings = SiteSettings.model_validate(site_raw) if settings else None
        if settings and site_settings:
            write_lab_files(root, settings.lab.instance, site_settings.job_preamble)
        # HOOK (WP9b, remaining): the lifecycle lock folder
        after_step(5)
        for name, repo in (("thelab", "project"), ("thelab-hidden", "project-hidden")):
            servers.append(start_server(name, lab.paths.the_lab_python, root / repo, sockets, root / "servers" / name, admin, site.slurm_rate))  # fmt: skip
        after_step(6)
        api = httpx.Client(
            transport=httpx.HTTPTransport(uds=str(sockets / "thelab.sock")), base_url="http://thelab",
            auth=admin, timeout=60,
        )  # fmt: skip
        hidden_api = httpx.Client(
            transport=httpx.HTTPTransport(uds=str(sockets / "thelab-hidden.sock")), base_url="http://thelab",
            auth=admin, timeout=60,
        )  # fmt: skip
        if settings and site_settings:
            # Steps 7 and 8: the index of trials and the counters are rebuilt from run records and the event journal
            # (Submission.load); batches that were mid-submission are found again by their lab_batch_id and attempt at
            # the next step.
            def bundle(
                agent: Agent, approach: Approach
            ) -> Path:  # gate 3.2, outside the lab's lock
                return bundle_branch(
                    fetch_root=root / "fetch", clone=root / "agents" / agent.lab_id / "clone", agent_id=agent.lab_id,
                    branch=approach.branch, podman="podman-hpc", podman_env=podman_env(site.containers.podman_scratch), image=sessions.agents.image,
                    flags=site.containers.scorer_flags, container_args=(*CONTAINER_LIMITS, f"--userns=keep-id:uid={AGENT_UID},gid={AGENT_UID}"), name=lab_name(private.name, f"fetch-{agent.lab_id}"),
                )  # fmt: skip

            def fetch(
                agent: Agent, approach: Approach, made: Path | None
            ) -> str:  # gate 3.3 to 3.5, under the lock
                return fetch_commit(
                    lab_repo=root / "project", mirror=root / "mirror.git", hidden=root / "project-hidden", fetch_root=root / "fetch",
                    agent_id=agent.lab_id, branch=approach.branch, protected=settings.project.protected_files,
                    main_branch=settings.project.main_branch, bundle=made,
                )  # fmt: skip

            decisions = JsonlLog(lab.paths.notebook / "decisions.jsonl")
            submission = Submission(
                lab=settings, site=site_settings, private=private, root=root, notebook=lab.paths.notebook,
                events=events, decisions=decisions,
                clients={"visible": api, "hidden": hidden_api}, agent_state=lambda agent: sessions.read_record(agent).state,
                folder_over=lambda agent: sessions.folder_over.get(agent), fetch=fetch, provenance=provenance(settings, private, lab.paths.site_file), bundle=bundle,
            )  # fmt: skip
            submission.configure_servers()
        after_step(7)
        after_step(8)
        mounts = {"/opt/lab/hooks": lab.paths.hooks_dir, "/lab/notebook": lab.paths.notebook, "/lab/library": lab.paths.library, MIRROR_MOUNT: root / "mirror.git"}  # fmt: skip
        if site.site_hook:
            mounts[str(site.site_hook)] = site.site_hook
        sessions = Sessions(
            lab=private.name, state=state, root=root, sockets=sockets, podman_scratch=site.containers.podman_scratch,
            agents=lab.agents, config=lab.lab_manager, agent_flags=site.containers.agent_flags,
            command=agent_command, claude_token=claude_token, role_dir=lab.paths.role_dir, mounts=mounts, api=api,
        )  # fmt: skip
        records, found = sessions.load()
        problems: dict[str, Exception] = dict(found)  # agents that will not be resumed
        sessions.lab_manager_api_id()
        # Step 9: an agent the server lost is registered again.
        for agent_id in list(records):
            try:
                sessions.ensure_registered(agent_id)
            except (httpx.HTTPError, KeyError, ValueError) as error:
                del records[agent_id]
                problems[agent_id] = error
        after_step(9)
        # Step 10. An env file that a crash left holds both secrets; no start runs yet.
        # HOOK (WP9b): clean up scorer and fetch containers and folders after the crash.
        shutil.rmtree(sockets / "env", ignore_errors=True)
        after_step(10)
        live = [
            sessions.proxy_agent(a) for a, r in records.items() if r.state != "replaced"
        ]
        # A Proxy needs an agent; later agents need a proxy that can grow
        # (docs/notes/issues/replaced_student_has_no_proxy_socket.md).
        monitor = _refusal_monitor(raw, events, sessions)
        parts = _lab_tools(
            sessions, submission, lock, settings.lab.phase if settings else 1,
            on_refusal=monitor, charge=lambda agent: proxy.charge_write(agent),
            rules=lambda agent, body: proxy.text_rules(agent, body),
        )  # fmt: skip
        if live:
            proxy = Proxy(
                live, upstream_socket=sockets / "thelab.sock", admin_login=admin,
                request_log=state / "proxy" / "requests.jsonl",
                message_max_chars=lab.communication["message_max_chars"],
                lab_tools=parts.handler, lab_threads=parts.lab_threads, on_refusal=monitor,
            )  # fmt: skip
            proxy_task = asyncio.create_task(serve_proxy(proxy, sockets))
            while not all(
                (sockets / "agents" / a.lab_id / "proxy.sock").is_socket() for a in live
            ):
                if proxy_task.done():
                    proxy_task.result()  # raises the proxy's error
                await asyncio.sleep(0.1)
        # HOOK (WP10): step 11 also starts the console.

        def add_agent(agent: Agent) -> None:  # called from a command's thread
            if proxy is None:
                raise RuntimeError("the proxy runs no agent socket")
            asyncio.run_coroutine_threadsafe(proxy.add_agent(agent), loop).result(60)

        control = Control(
            sessions, events, lab.usage, add_agent, lambda: reload_config(private, raw, site_raw, sessions, control),
            partial(progress_times, lab.paths.notebook, state), sockets,
        )  # fmt: skip
        control_socket = asyncio.create_task(serve_control(control, sockets))
        while not (sockets / "control.sock").is_socket():
            if control_socket.done():
                control_socket.result()  # raises its error
            await asyncio.sleep(0.05)
        after_step(11)
        # Rewritten at every start (spec Section 1.4).
        write_managed_settings(root / "claude-code", site.site_hook)
        problems |= await asyncio.to_thread(sessions.resume_all, records)  # step 12
        for agent_id, error in problems.items():  # HOOK (WP10): ping the owner as well
            logger.error("agent %s was not resumed: %s", agent_id, error)
        after_step(12)
        # HOOK (WP10): step 13, emit lab_manager.restarted.
        after_step(13)
        # The usage rule and the watchdog start only now: during step 12 the watchdog would take
        # an agent that resume_all is about to start for a dead one and start it twice.
        control_loop = asyncio.create_task(control.run(stop))
        backups = asyncio.create_task(
            run_backups(
                backup_roots(private, root), lab.paths.backup_dir, lab.backup, stop
            )
        )  # WP12
        if submission is not None:
            submission_task = asyncio.create_task(run_steps(parts.step, lock, stop))
        waiting = [asyncio.create_task(stop.wait()), control_socket, *(t for t in (proxy_task, submission_task) if t)]  # fmt: skip
        await asyncio.wait(waiting, return_when=asyncio.FIRST_COMPLETED)
        for task in (proxy_task, control_socket, submission_task):
            if task is not None and task.done():
                task.result()  # raises the task's error
    finally:
        stop.set()  # ends the backup, control and step loops; a backup under way finishes before the lock is released
        if sessions is not None:
            sessions.stopping.set()  # ends the waits of a start or a wind-down in progress
        for task in (control_socket, submission_task):
            if task is not None:
                task.cancel()
        for task in (control_socket, control_loop, submission_task):
            if (
                task is not None
            ):  # an error of the task was raised above; the clean-up goes on
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
        if backups is not None:
            await backups
        # The proxy first: its requests and `on_refusal` threads still use the submission and
        # the journals. Cancelling `proxy_task` shuts the sockets down gracefully (serve_unix)
        # and `proxy.close` waits for the callback threads.
        if proxy_task is not None:
            proxy_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await proxy_task
        if proxy is not None:
            await proxy.close()
        if submission is not None:
            submission.close()  # after the step loop and the proxy have ended; the scorer child dies with it
        for log in (decisions, events):
            if log is not None:
                log.close()
        for server in servers:
            server.terminate()
        for server in servers:
            try:
                server.wait(10)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
        release_lock(state, record)


def reload_config(
    private: Path,
    raw: dict[str, Any],
    site_raw: dict[str, Any],
    sessions: Sessions,
    control: Control,
) -> str:
    """Re-read ``lab.yaml`` for the ``reload`` command and apply the keys that may change while the lab runs.

    Only ``agents`` (image, profiles, overrides, supported models), ``lab_manager`` and ``usage``
    can change; running agents keep their model until they are restarted. A change of any other
    key, or of the site file, is refused (a restart picks it up), as is an ``agents`` section
    that leaves an existing agent without a model. The files are compared as ``serve`` read
    them at start (``raw``, ``site_raw``), not through :class:`LabYaml`, which ignores the keys
    other parts of ``serve`` read (``budget``, ``templates``, the site's ``account``, ...).

    Raises
    ------
    ValueError
        If the file is invalid, or another key changed, or an agent would have no valid model.
    """
    new, _ = load_config(private)
    reloadable = {"agents", "lab_manager", "usage"}
    new_raw = yaml.safe_load((private / "lab.yaml").read_text())
    if {k: v for k, v in new_raw.items() if k not in reloadable} != {
        k: v for k, v in raw.items() if k not in reloadable
    } or yaml.safe_load(new.paths.site_file.read_text()) != site_raw:
        raise ValueError("only agents, lab_manager and usage can change while the lab runs; stop and start the lab for other changes")  # fmt: skip
    for agent_id in sessions.load()[0]:
        new.agents.model_for(
            agent_id
        )  # KeyError or ValueError names the agent's missing model
    sessions.agents, sessions.config, control.usage = (
        new.agents,
        new.lab_manager,
        new.usage,
    )
    return "reloaded agents, lab_manager and usage; running agents keep their model until they restart"


def send_command(private: Path, command: str, args: dict[str, Any]) -> dict[str, Any]:
    """Send one command to the running lab manager's ``control.sock`` and return its ``{"ok", "reason"}`` answer.

    The socket is found from the lock record (``state/serve.lock``), which names the sockets
    folder. A ``stop`` may take as long as the wind-down grace, so the call waits for an hour.

    Raises
    ------
    LockHeld
        If no lab manager of this host runs (a record of another host names a socket this node
        cannot reach).
    """
    status, record = lock_status(private / "state")
    if status != "alive" or record is None:
        raise LockHeld(
            f"no lab manager runs on this host ({status}); commands reach only a running one"
        )
    transport = httpx.HTTPTransport(uds=str(Path(record["sockets"]) / "control.sock"))
    with httpx.Client(
        transport=transport, base_url="http://control", timeout=3600
    ) as client:
        return client.post(f"/control/{command}", json=args).json()


async def run_steps(
    step: Callable[[], None], lock: asyncio.Lock, stop: asyncio.Event
) -> None:
    """Run ``step`` every :data:`STEP_PERIOD_S` seconds under the lab's lock until told to stop (``Submission.step``, or all the lab's steps, :attr:`LabParts.step`).

    A step that fails is logged and tried again at the next period: the experiments and files it
    reads are the truth, so a failed pass loses nothing.
    """
    while not stop.is_set():
        try:
            await run_locked(lock, step)
        except Exception:
            logger.exception(
                "a submission step failed; trying again in %s s", STEP_PERIOD_S
            )
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), STEP_PERIOD_S)


class LabParts(NamedTuple):
    """What ``serve`` takes from :func:`_lab_tools`: the proxy's handler, the thread ids the proxy keeps agents out of, and one pass of every step."""

    handler: LabTools
    lab_threads: Callable[[], set[int]]
    step: Callable[[], None]


def _refusal_monitor(
    raw: dict[str, Any], events: JsonlLog, sessions: Sessions
) -> RefusalMonitor | None:
    """Return the refusal monitor of spec Sec. 6 (``security.refused``, ``agent.paused``, ``agent.policy_refusals``), or ``None`` if ``lab.yaml`` has no ``pings`` section.

    An attack-class refusal from one agent, ``pings.attack_refusals_pause`` times in an hour, pauses it
    (a session that is not running is left as it is).
    """
    if "pings" not in raw:
        logger.warning(
            "lab.yaml has no pings section: refusals are not counted and no agent is paused for attacks"
        )
        return None

    def pause(agent: str) -> None:
        if sessions.read_record(agent).state == "running":
            sessions.stop(agent, reason="security", state="paused")

    return RefusalMonitor(PingConfig.model_validate(raw["pings"]), events, pause)


def _lab_tools(
    sessions: Sessions, submission: Submission | None, lock: asyncio.Lock, phase: int, *,
    on_refusal: Callable[[str, str, str], None] | None = None, charge: Callable[[Agent], None] = lambda agent: None,
    rules: Callable[[Agent, dict[str, Any]], set[str]] = lambda agent, body: set(),
) -> LabParts:  # fmt: skip
    """Build the proxy's ``/lab/v1/*`` handler: the submission, trial, state and flow tools and the hooks of spec Sec. 5.4.

    ``GET /lab/v1/hooks/session_start`` answers the ``resume`` source with the catch-up message
    (``Sessions.catch_up_text``, whose event lines :meth:`LabView.catch_up` supplies). With no
    submission (a ``lab.yaml`` without ``templates``) only that hook is served. ``charge`` and ``rules`` are
    the proxy's per-agent message counter and text rules, lent to the tools that post messages.
    """

    async def session_start(agent: Agent) -> Json:
        return {"text": await asyncio.to_thread(sessions.catch_up_text, agent.lab_id)}

    hooks, posts, tools, steps, threads = (
        {"/lab/v1/hooks/session_start": session_start},
        {},
        [],
        [],
        lambda: set(),
    )
    if submission is not None:
        trials = TrialTools(submission)
        view = LabView(submission, trials, sessions)
        messenger = Messenger(
            submission.clients["visible"], lambda agent_id: sessions.read_record(agent_id).lab_api_agent_id, rules, charge,
        )  # fmt: skip
        flow = FlowTools(submission, trials, view, messenger)
        gets, posts = view.routes(lock)
        hooks |= gets
        tools = [*submission.tools(), *trials.tools(), *view.tools(), *flow.tools()]
        steps, threads = [submission.step, trials.step, flow.step], flow.lab_threads
        sessions.catch_up_events = view.catch_up

    def step() -> None:
        for one in steps:
            one()

    handler = make_handler(
        tools, phase=phase, lock=lock, on_refusal=on_refusal, hooks=hooks, posts=posts
    )
    return LabParts(handler, threads, step)


# ------------------------------------------------------------------------------- start


def start(
    private: Path,
    *,
    force_takeover: bool = False,
    base: Path = Path("/tmp"),  # noqa: S108
) -> Path:
    """Check the lock, choose the sockets folder and start ``serve`` in tmux (the owner's command).

    Spec Section 7 and Section 9, steps 1 and 2: refuses while a lab manager of this host
    lives (or one of another host without ``force_takeover``), and while the newest restore
    under ``backups/lost/`` did not finish (``backup.interrupted_restore``: the live files are
    then half of the old state and half of the backup's); reuses the sockets folder of
    a stale record if it passes; starts ``tmux -S <sockets>/tmux.sock new-session -d -s
    <lab>--serve -- python -m autoresearch.lab_manager serve ...`` and waits until ``serve``
    has claimed the lock. If it did not (another ``start`` won, or ``serve`` failed), the
    session is removed with its error text, and a sockets folder made here is removed.

    Returns
    -------
    pathlib.Path
        The sockets folder.

    Raises
    ------
    LockHeld
        If a lab manager holds the lock, or ``serve`` did not claim it.
    autoresearch.backup.BackupError
        If the newest restore was interrupted (the message names the command that finishes it).
    ValueError
        If ``paths.backup_dir`` is a link, is not yours, or has a group or other permission bit.
    """
    # Refuse a lab that serve could not read, before anything starts.
    lab, _ = load_config(private)
    # Backups hold credentials (proxy tokens, the servers' admin login): the folder must be the
    # owner's alone, checked now rather than at the first nightly backup.
    lab.paths.backup_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    check_private(lab.paths.backup_dir, folder=True)
    if (lost := interrupted_restore(lab.paths.backup_dir)) is not None:
        only = (
            "".join(f" --only {name}" for name in lost["scope"])
            if isinstance(lost["scope"], list)
            else ""
        )
        raise BackupError(
            f"the restore of {lost['backup']} started {lost['started_at']} did not finish ({lost['lost_folder']}); "
            f"run `autoresearch restore {private} {lost['backup']}{only}` again before starting"
        )
    state = private / "state"
    state.mkdir(mode=0o700, exist_ok=True)
    status, old = lock_status(state)
    if status == "alive" and old is not None:
        raise LockHeld(f"a lab manager runs on this host (pid {old['pid']})")
    if status == "other_host" and old is not None and not force_takeover:
        raise LockHeld(
            f"a lab manager may run on {old['host']}; if that node is down, use --force-takeover"
        )
    sockets, created = choose_sockets(
        old["sockets"] if old and status != "other_host" else None, base
    )
    session = lab_name(private.name, "serve")
    command = [sys.executable, "-m", "autoresearch.lab_manager", "serve", str(private), "--sockets", str(sockets)]  # fmt: skip
    # A serve that died (crash, kill) leaves its session: remain-on-exit keeps the dead pane.
    # A live one is left alone, so a racing start fails below on the duplicate name.
    if pane_dead(sockets, session):
        run_tmux(sockets, "kill-session", "-t", f"={session}", check=False)
    try:
        run_tmux(
            sockets, "new-session", "-d", "-s", session, "--", *command, *(["--force-takeover"] if force_takeover else []),
            ";", "set-option", "-w", "-t", f"={session}:", "remain-on-exit", "on",
        )  # fmt: skip
    except (
        subprocess.CalledProcessError
    ) as error:  # another start is using this (reused) folder
        raise LockHeld(
            f"tmux session {session} could not be made: {error.stderr.strip()}"
        ) from error
    deadline = time.monotonic() + START_TIMEOUT_S
    while time.monotonic() < deadline:
        claimed, record = lock_status(state)
        if (
            claimed == "alive"
            and record is not None
            and record["sockets"] == str(sockets)
        ):
            # C-55 (owner, 14 Dec 2026): a lab runs on whichever login node started it, and
            # the owner finds that node here, in the lab's private folder on home.
            write_durable(
                private / "login_node.txt",
                f"lab {private.name} (site {lab.lab.get('site')}) started {utc_now()} on {socket.gethostname()}\n"
                f"shell: ssh {socket.gethostname()}  (from a login node of the site)\n"
                f"console: {console_command(sockets)}\n",
                0o600,
            )
            return sockets
        if pane_dead(sockets, session) is not False:
            break
        time.sleep(0.2)
    text = run_tmux(
        sockets, "capture-pane", "-p", "-t", f"={session}:", check=False
    ).stdout.strip()
    run_tmux(sockets, "kill-session", "-t", f"={session}", check=False)
    if created:
        shutil.rmtree(sockets, ignore_errors=True)
    raise LockHeld(f"serve did not claim the lock: {text[-500:]!r}")


def restore_lab(private: Path, date: str, only: Sequence[str] = ()) -> dict[str, Any]:
    """Restore the lab's state from the backup of ``date`` (``autoresearch restore``; spec Section 7, C-20).

    Refuses unless no lab manager can be running, and keeps ``start`` and a second restore
    out while it works: it holds ``flock`` on ``state/serve.lock.claim``, which ``claim_lock``
    also takes, so a ``serve`` that starts meanwhile gives up after :data:`CLAIM_WAIT_S`.
    It does not use ``control.sock`` (no ``serve`` runs). The work is
    :func:`autoresearch.backup.restore`.

    Raises
    ------
    LockHeld
        If a lock record names a live process, or one of another host (the owner removes the
        record after checking that node), or an old record's sockets folder still has a
        the_lab.api server listening (a lab manager that was killed leaves none, but an
        orphan would write into the files being replaced), or another start or restore runs.
    autoresearch.backup.BackupError
        If the backup is missing or damaged, or ``only`` names nothing in it.
    """
    lab, _ = load_config(private)
    state = private / "state"
    state.mkdir(mode=0o700, exist_ok=True)
    with (state / "serve.lock.claim").open("a") as guard:
        try:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise LockHeld("a start or another restore is running") from error
        status, record = lock_status(state)
        if status in ("alive", "other_host") and record is not None:
            raise LockHeld(
                f"a lab manager may be running on {record['host']} (pid {record['pid']}); restore needs the lab stopped"
            )
        if record is not None:
            # A stale record: its process is gone, but do its servers still listen?
            for name in ("thelab", "thelab-hidden"):
                with socket.socket(socket.AF_UNIX) as probe:
                    if probe.connect_ex(f"{record['sockets']}/{name}.sock") == 0:
                        raise LockHeld(
                            f"a the_lab.api server still listens on {record['sockets']}/{name}.sock; stop it first"
                        )
        return restore(
            backup_roots(private, lab.paths.scratch),
            lab.paths.backup_dir,
            date,
            only=only,
            notebook=lab.paths.notebook,
        )


def main(argv: list[str] | None = None) -> None:
    """Command line: ``autoresearch start <private repo> [--force-takeover]``, ``restore <private repo> <date>``, ``self-check <private repo>`` and the owner's commands ``pause``, ``stop``, ``resume``, ``replace``, ``reload`` and ``status`` (spec Section 7, sent to the running lab manager), ``console-password`` and ``attach <private repo> postdoc``; ``serve`` is internal."""
    parser = argparse.ArgumentParser(prog="autoresearch")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("start", "serve"):
        sub = commands.add_parser(name)
        sub.add_argument(
            "private",
            type=Path,
            help="the lab's private repository, <pa>/private/<lab>",
        )
        sub.add_argument(
            "--force-takeover",
            action="store_true",
            help="replace a lock record of another host",
        )
    commands.choices["serve"].add_argument(
        "--sockets", type=Path, required=True, help="set by start"
    )
    undo = commands.add_parser("restore", help="put the state and both .the_lab folders back from a nightly backup (the lab must be stopped)")  # fmt: skip
    undo.add_argument(
        "private", type=Path, help="the lab's private repository, <pa>/private/<lab>"
    )
    undo.add_argument(
        "date", help="YYYY-MM-DD of a complete backup in paths.backup_dir of lab.yaml"
    )
    undo.add_argument("--only", action="append", default=[], metavar="NAME", help="restore only this root, folder or file, e.g. visible/messages.json (repeatable)")  # fmt: skip
    check = commands.add_parser("self-check", help="the setup checklist's step A5: configuration, secrets, the_lab.api, the newest backup and the attack tests")  # fmt: skip
    check.add_argument(
        "private", type=Path, help="the lab's private repository, <pa>/private/<lab>"
    )
    password = commands.add_parser("console-password", help="set the console's password (prompts twice; makes secrets/console_key if absent)")  # fmt: skip
    attach = commands.add_parser("attach", help="attach your terminal to the postdoc's tmux session (detach with the tmux key)")  # fmt: skip
    for sub in (password, attach):
        sub.add_argument("private", type=Path, help="the lab's private repository, <pa>/private/<lab>")  # fmt: skip
    attach.add_argument("agent", choices=["postdoc"])
    for name, text in (("pause", "suspend every agent, or one"), ("stop", "wind down and end every agent, or one (resumable)"), ("resume", "start the paused and stopped agents again, or one"), ("replace", "replace a student for good"), ("reload", "re-read lab.yaml (agents, lab_manager, usage)"), ("status", "show the lab's state")):  # fmt: skip
        sub = commands.add_parser(name, help=text)
        sub.add_argument(
            "private",
            type=Path,
            help="the lab's private repository, <pa>/private/<lab>",
        )
        if name != "reload" and name != "status":
            sub.add_argument("agent", nargs=None if name == "replace" else "?", help="an agent id" + ("" if name == "replace" else "; default every agent"))  # fmt: skip
        if name in ("pause", "stop"):
            sub.add_argument(
                "--hold-queue",
                action="store_true",
                help="also keep trials from being submitted",
            )
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    private = args.private.resolve()
    if args.command == "restore":
        record = restore_lab(private, args.date, args.only)
        lost = record["lost"]
        print(
            f"restored {args.date}: {len(lost['changed'])} files replaced, {len(lost['restored'])} put back, {len(lost['new_since_backup'])} "
            f"made since the backup moved aside; {record['events_lost']['count']} events written since the backup are gone from events.jsonl; "
            f"notebook commits since the backup: {record['notebook_since_backup'].get('commits', 'unknown')} (the notebook was not changed)\n"
            f"record and the moved files: {record['lost_folder']}\nnext: autoresearch start {private}"
        )
    elif args.command == "self-check":
        from autoresearch.selfcheck import (
            self_check,
        )  # imports this module, so not at the top

        sys.exit(0 if self_check(private) else 1)
    elif args.command == "console-password":
        from autoresearch.console import (
            set_password,
        )  # imports this module's neighbours, so not at the top

        try:
            set_password(private)
        except ValueError as error:
            sys.exit(f"autoresearch console-password: {error}")
    elif (
        args.command == "attach"
    ):  # spec Section 7, "Commands": no control.sock, no serve needed
        try:
            status, record = lock_status(private / "state")
        except LockHeld as error:
            sys.exit(f"autoresearch attach: {error}")
        tmux = shutil.which("tmux")
        if record is None or status == "other_host" or tmux is None:
            sys.exit(
                f"autoresearch attach: no lab of this host is recorded ({status}), or tmux is not on PATH"
            )
        sys.exit(subprocess.run([tmux, "-S", f"{record['sockets']}/tmux.sock", "attach", "-t", f"={lab_name(private.name, args.agent)}"], check=False).returncode)  # noqa: S603  # fmt: skip
    elif args.command in COMMAND_NAMES:
        try:
            answer = send_command(private, args.command, {k: v for k, v in (("agent", getattr(args, "agent", None)), ("hold_queue", getattr(args, "hold_queue", None) or None)) if v is not None})  # fmt: skip
        except (LockHeld, httpx.HTTPError) as error:
            sys.exit(f"autoresearch {args.command}: {error}")
        print(answer["reason"])
        sys.exit(0 if answer["ok"] else 1)
    elif args.command == "start":
        try:
            sockets = start(private, force_takeover=args.force_takeover)
        except (LockHeld, BackupError) as error:
            sys.exit(f"autoresearch start: {error}")
        print(
            f"lab manager started; sockets {sockets}\nattach: tmux -S {sockets}/tmux.sock attach -t ={lab_name(private.name, 'serve')}"
        )
    else:
        asyncio.run(serve(private, args.sockets, force_takeover=args.force_takeover))


if __name__ == "__main__":
    main()
