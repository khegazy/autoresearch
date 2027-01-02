"""The lab manager's process: ``autoresearch start`` and ``autoresearch serve`` (WP9a).

``start`` is the owner's one command and also the cold start (interface specification
Sections 7 and 9). It checks the lock record, chooses the sockets folder and starts the
lab's tmux server with a session ``<lab>--serve`` running ``autoresearch serve``. ``serve``
claims the lock record and runs the cold-start steps of Section 9 in order, then serves the
agents' proxy sockets until it is told to stop. Steps whose components do not exist yet are
marked ``HOOK`` below, each with the package that owns it; :func:`serve` calls ``after_step``
after every step, which is how the cold-start proof S16 kills the process between any two
steps. ``serve`` also runs the timers beside the agents: the submission's step loop, the
pinger, the daily digest and the nightly backup.

What the lock record is for: the lab has one writer, on one login node (Section 9, "Lock
record"). The record names the host, the process and its start time; a second ``start``
refuses while that process lives, replaces a record whose process is gone, and replaces one
of another host only with ``--force-takeover``.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import copy
import fcntl
import json
import logging
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Sequence
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any, NamedTuple
from zoneinfo import ZoneInfo

import httpx
import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from autoresearch.agent import (
    AGENT_UID,
    CONTAINER_LIMITS,
    LAB_NAME,
    AbsPath,
    check_private,
    lab_name,
    read_claude_token,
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
from autoresearch.checkers import Checkers
from autoresearch.console import TEST_KEYS, draw_standin_password, serve_console
from autoresearch.control import (
    AwayConfig,
    Control,
    UsageConfig,
    console_command,
    end_probe,
    progress_times,
    serve_control,
)
from autoresearch.digest import run_digests, write_digest
from autoresearch.durable import JsonlLog, read_jsonl
from autoresearch.flow_tools import FlowTools, Messenger
from autoresearch.git_fetch import (
    ORIGIN_MAIN_REF,
    STUDENT_REF,
    bundle_branch,
    fetch_commit,
    lab_git,
    record_student_commits,
)
from autoresearch.graduation import (
    boundary_runs,
    boundary_summary,
    boundary_text,
    graduation_report,
)
from autoresearch.investigator import Investigator
from autoresearch.lab_tools import make_handler, run_locked
from autoresearch.lab_view import LabView
from autoresearch.library import Library
from autoresearch.meetings import Meetings
from autoresearch.pings import PingConfig, Pinger, RefusalMonitor, emit
from autoresearch.proxy import Agent, Json, LabTools, Proxy, serve_proxy
from autoresearch.pulls import Pulls, StudentWorkError, adopt_main
from autoresearch.records import (
    Approach,
    Candidate,
    append_decision,
    read_decisions,
    recover_notebook,
)
from autoresearch.sessions import (
    CHECKER_ROLES,
    MIRROR_MOUNT,
    NOTEBOOK_MOUNT,
    STALL_PAUSE_HOURS,
    AgentsConfig,
    LabManagerConfig,
    Sessions,
    agent_reachable_paths,
    is_over,
    pane_dead,
    role_of,
    run_tmux,
)
from autoresearch.submission import (
    DigestConfig,
    Settings,
    SiteSettings,
    Submission,
    provenance,
    write_lab_files,
)
from autoresearch.trial import podman_env, utc_now, write_durable
from autoresearch.trial_tools import TrialTools

logger = logging.getLogger(__name__)
COMMAND_NAMES = (
    "pause",
    "stop",
    "resume",
    "replace",
    "reload",
    "status",
    "void-review",
    "boundary-test",
)  # the owner's commands (spec Section 7)
PUBLIC_REPO = Path(__file__).resolve().parents[1]
_SUN_PATH_BYTES = 107  # spec Section 1.2, "Length"
_LONGEST_SOCKET = "agents/investigator-IV-001/proxy.sock"  # spec Section 1.2, rule 4
STEP_PERIOD_S = (
    10.0  # submission's step (approvals, holds, launch, follow) runs this often
)
START_TIMEOUT_S = 60.0  # `start` waits this long for serve to claim the lock
START_TMUX_TRIES = (
    3  # ``start``'s tries at making the serve session, a second apart (D-114)
)
# serve waits this long for `serve.lock.claim`: long enough for a racing claim, not a restore
CLAIM_WAIT_S = 10.0
SERVER_TIMEOUT_S = 60.0  # and a the_lab.api server this long to listen
RELOAD_WAIT_S = 120.0  # a reload waits this long for the lab's lock


class _Keys(BaseModel):
    """Only the keys 9a reads; the full ``lab.yaml`` model (spec Section 2) replaces these."""

    model_config = ConfigDict(
        extra="ignore", frozen=True, hide_input_in_errors=True
    )  # an error never echoes a value: the site file holds the owner's address (D-252)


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

    @field_validator("backup_dir")
    @classmethod
    def _resolved(cls, path: Path) -> Path:
        """Follow every link above the backup folder once, here: ``$HOME`` is a link on some sites, and the parent checks of :func:`~autoresearch.agent.check_private` need the real parent. The last component is left alone, so a backup folder that is itself a link is still refused."""
        if path.name == "..":
            raise ValueError(f"{path} must name the backup folder, not end in '..'")
        try:
            parent = path.parent.resolve()
            try:
                parent.stat()  # a link loop is a RuntimeError from resolve() in Python 3.12, but only an ELOOP here in 3.13
            except FileNotFoundError:
                pass  # a missing parent is refused later, by ``start``, with its own message
            return parent / path.name
        except (RuntimeError, OSError) as error:
            raise ValueError(
                f"{path} cannot be resolved ({error}): look for a link loop in the path"
            ) from None


class StudentsConfig(_Keys):
    """``students`` of ``lab.yaml`` (spec Section 2.3): how many students the lab's cast has."""

    count: int = Field(2, ge=1, le=8)


class LabYaml(_Keys):
    """The part of ``lab.yaml`` the lab manager reads (spec Section 2.3)."""

    lab: dict[str, Any]  # ``instance`` (``agent.LAB_NAME``) and ``site``
    paths: LabPaths
    agents: AgentsConfig
    lab_manager: LabManagerConfig = LabManagerConfig()
    usage: UsageConfig = UsageConfig()
    away: AwayConfig = (
        AwayConfig()
    )  # used from ``lab.phase`` 3 (``Control.away_cycle``); not reloadable
    communication: dict[str, Any] = Field(
        default_factory=lambda: {"message_max_chars": 4000}
    )
    # PROPOSED keys (WP12, docs/design/backup.qmd): time, timezone, keep.
    backup: BackupConfig = BackupConfig()
    digest: DigestConfig = DigestConfig()
    # None: no ``pings`` section, so nothing is delivered and refusals are not counted (see ``serve``).
    pings: PingConfig | None = None
    # None: no ``students`` section, so ``serve`` creates no postdoc, students or stand-in.
    students: StudentsConfig | None = None

    @model_validator(mode="before")
    @classmethod
    def _stand_in_lab_pauses_when_stalled(cls, raw: object) -> object:
        """In a stand-in (test) lab ``lab_manager.stall_pause_hours`` is :data:`STALL_PAUSE_HOURS` unless the file names it (even ``null``); a human professor's lab never pauses by default (D-160)."""
        if (
            isinstance(raw, dict)
            and isinstance(raw.get("lab"), dict)
            and raw["lab"].get("professor") == "stand_in"
        ):
            return {**raw, "lab_manager": {"stall_pause_hours": STALL_PAUSE_HOURS, **(raw.get("lab_manager") or {})}}  # fmt: skip
        return raw

    @model_validator(mode="after")
    def _scripted_slots_are_for_a_test_lab(self) -> LabYaml:
        """``lab_manager.scripted`` runs a command in an agent's container: a test lab's setting, never in the public repository."""
        if (
            self.lab_manager.scripted
            and self.lab.get("professor", "professor") != "stand_in"
        ):
            raise ValueError(
                "lab_manager.scripted is allowed only in a test lab (lab.professor: stand_in)"
            )
        if public := [s.role_file for s in self.lab_manager.scripted.values() if s.role_file.resolve().is_relative_to(PUBLIC_REPO)]:  # fmt: skip
            raise ValueError(
                f"lab_manager.scripted role files must lie outside the public repository, not {public}"
            )
        # From phase 2 a checker starts after its assignment is made, so a role without a model would fail only then.
        if self.lab.get("phase", 1) >= 2 and (missing := [r for r in CHECKER_ROLES if r not in self.agents.profiles[self.agents.profile] and r not in self.agents.overrides]):  # fmt: skip
            raise ValueError(
                f"lab.phase 2 needs a model for every checker role: profile {self.agents.profile!r} lacks {missing}"
            )
        return self


class Containers(_Keys):
    """``containers`` of the site file (spec Section 2.2)."""

    podman_scratch: AbsPath
    agent_flags: list[str]
    scorer_flags: list[str] = [
        "--network=none"
    ]  # also the fetch container's flags (spec Section 2.2)


class Mail(_Keys):
    """``mail`` of the site file (spec Section 2.2): the one place an e-mail recipient comes from."""

    sendmail: AbsPath
    owner: str
    accepts: list[
        str
    ] = []  # the domains the site's mail system delivers to; empty: any (D-252)

    @model_validator(mode="after")
    def _deliverable(self) -> Mail:
        """Refuse an ``owner`` the site's mail system would bounce: ``sendmail`` still exits 0 and the bounce comes later by mail, so no send can tell (D-252)."""
        domain = self.owner.rpartition("@")[2].lower()
        accepts = [
            d.strip().lstrip("@.").lower() for d in self.accepts
        ]  # "@lbl.gov", ".lbl.gov" and "LBL.gov" mean lbl.gov
        if accepts and not any(domain == d or domain.endswith("." + d) for d in accepts if d):  # fmt: skip
            raise ValueError(f"mail.owner is not an address at {' or '.join(self.accepts)} (mail.accepts): the site's mail system would bounce it")  # fmt: skip
        return self


class SiteYaml(_Keys):
    """The part of the site file the lab manager reads."""

    containers: Containers
    mail: Mail | None = None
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


def check_config_repos(private: Path, site_file: Path) -> None:
    """Cold-start step 3, minimum part: the private repository ignores what must stay out of git, and both configuration repositories are committed.

    The private repository must ignore ``backups/``, ``state/``, ``secrets/`` and
    ``login_node.txt`` (spec Section 1.2): backups hold proxy tokens and the servers' admin
    login, so a ``git add -A`` there must not take them. Both it and the site file's repository
    must have no uncommitted change, because every run record names their commits (spec Section 2.1,
    "Committed only"). Checked with ``git check-ignore -q`` (git documentation: exit status 0 if a
    path is ignored, 1 if none is) and ``git status --porcelain``.

    Raises
    ------
    ValueError
        Naming the folder that is not ignored or is a link, the folder that is not the top of a git repository, or the repository with changes.
    """
    for name in ("backups/x", "state/x", "secrets/x", "login_node.txt"):
        if (
            name.endswith("/x") and (private / name[:-2]).is_symlink()
        ):  # git cannot look beyond a link (its error would blame the .gitignore)
            raise ValueError(f"{private / name[:-2]} is a link; make it a real folder of the private repository, because git cannot check that a path behind a link is ignored")  # fmt: skip
        try:
            lab_git(private, "check-ignore", "-q", "--", name)
        except RuntimeError as error:
            raise ValueError(
                f"{private} must be the top folder of its own git repository, whose .gitignore lists {name.split('/')[0]}; "
                f"refusing to start ({error})"
            ) from error
        # A file committed before the ignore rule stays tracked, and check-ignore does not see it.
        if tracked := lab_git(private, "ls-files", "--", name.split("/")[0]):
            raise ValueError(f"{private} tracks {tracked.splitlines()[0]}; `git rm --cached` it, it must stay out of git")  # fmt: skip
    for repo in (private, site_file.parent):
        # `start` writes login_node.txt as soon as serve holds the lock, which is just before
        # this check; its temporary file (write_durable) is not an edit of the configuration.
        try:
            changes = lab_git(repo, "status", "--porcelain", "--", ".", ":(exclude)login_node.txt.tmp.*")  # fmt: skip
        except RuntimeError as error:  # a failure of this call that ``lab_git`` raises as ``RuntimeError``: git's own (for example a folder that is no repository's top, as ``lab_git`` does not look above it) or ``lab_git``'s refusal of a path with a colon; the text in brackets is the reason
            raise ValueError(f"git status failed in {repo}, which must be the top folder of its own git repository; refusing to start ({error})") from error  # fmt: skip
        if changes:
            raise ValueError(f"{repo} has uncommitted changes; commit them before the lab starts:\n{changes[:500]}")  # fmt: skip


def read_admin(private: Path) -> tuple[str, str]:
    """Return the ``(user, password)`` of ``secrets/thelab_admin`` (one line ``user:password``, mode 600, not a link)."""
    login = (
        check_private(private / "secrets" / "thelab_admin", root=private)
        .read_text()
        .strip()
    )
    user, _, password = login.partition(":")
    if not (user and password) or "\n" in login:
        raise ValueError("secrets/thelab_admin must be one line user:password")
    return user, password


def make_lab_folders(private: Path, lab: LabYaml, raw: dict[str, Any]) -> None:
    """Create what a first start needs and leave what exists alone (cold-start step 5; spec Section 1.2).

    Made when absent: ``secrets/thelab_admin`` (a random login for both the_lab.api servers,
    mode 600), the library repository, ``trials/`` (the parent of every trial's folder), ``mirror.git`` (a bare clone of the project's main
    branch), and the ``project/`` clone, from which ``project-hidden/`` is cloned (it takes
    commits from ``project/`` only). The notebook repository is made by
    :func:`~autoresearch.records.recover_notebook`. Each clone is made beside its name and
    renamed, so a crash leaves no half clone, and every folder has mode 0700. Nothing that
    exists is changed.

    Raises
    ------
    ValueError
        If a clone is needed and ``project.repo`` is not an absolute path or a URL.
    """
    (private / "secrets").mkdir(mode=0o700, exist_ok=True)
    if not os.path.lexists(admin := private / "secrets" / "thelab_admin"):
        write_durable(admin, f"admin:{secrets.token_urlsafe(24)}\n", 0o600)
    library, root = lab.paths.library, lab.paths.scratch
    library.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not (library / ".git").exists():
        lab_git(library, "init", "-q", "-b", "main")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    (root / "trials").mkdir(
        mode=0o700, exist_ok=True
    )  # every trial's folder is made inside it
    source, main = (
        raw.get("project", {}).get("repo"),
        raw.get("project", {}).get("main_branch", "main"),
    )
    for target, origin, bare in (("mirror.git", source, True), ("project", source, False), ("project-hidden", root / "project", False)):  # fmt: skip
        if (root / target).exists():
            continue
        if origin is None or not ("://" in str(origin) or Path(origin).is_absolute()):
            raise ValueError(f"{root / target} is missing and project.repo is not an absolute path or a URL to make it from")  # fmt: skip
        partial = root / f"{target}.partial"
        shutil.rmtree(partial, ignore_errors=True)
        # Any transport the owner names, but never `ext::` (git-config: protocol.<name>.allow wins over protocol.allow), which runs a command.
        # ``--config`` writes ``maintenance.auto=false`` into the new repository: a local push starts ``git receive-pack`` there with ``GIT_CONFIG_PARAMETERS``
        # (``-c``) cleared (git's ``local_repo_env``, connect.c), so ``HARDENED_CONFIG`` does not reach it, and it would start a detached ``git maintenance run --auto``.
        lab_git(root, "-c", "protocol.allow=always", "-c", "protocol.ext.allow=never", "clone", "-q", "--config", "maintenance.auto=false", *(["--bare"] if bare else []), "--single-branch", "--branch", main, "--", str(origin), partial.name)  # fmt: skip
        partial.chmod(0o700)
        partial.rename(root / target)


def redact_url(text: str) -> str:
    """Return ``text`` with the user name, password, query and fragment of every ``scheme://`` URL in it removed (``https://user:token@host/x?y`` becomes ``https://host/x``).

    For an origin URL and for git's error text alike, which echoes the URL: an HTTPS origin can carry a token. A part before the last ``@`` of the
    authority goes, so an unescaped ``@`` in a password does not leak its tail. A scp-like origin (``git@host:path``) and a local path carry no
    password and pass through unchanged.
    """
    return re.sub(r"(\w+://)(?:[^/\s]*@)?([^\s?#]*)(?:[?#]\S*)?", r"\1\2", text)


def fetch_origin(clone: Path, *refspec: str) -> None:
    """Fetch from the origin of the lab's clone ``clone``: any transport the owner names but never ``ext::`` (which runs a command), no tags, no submodules, no ``FETCH_HEAD``.

    With no ``refspec`` the clone's own (its ``refs/remotes/origin``). Raises ``RuntimeError`` if git fails and ``subprocess.TimeoutExpired`` if the origin does not answer; the text
    can hold a credential of an HTTPS origin, so a caller passes it through :func:`redact_url`.
    """
    lab_git(clone, "-c", "protocol.allow=always", "-c", "protocol.ext.allow=never", "fetch", "-q", "--no-tags", "--no-recurse-submodules", "--no-write-fetch-head", "origin", *refspec)  # fmt: skip


def check_scoring_commits(clone: Path, settings: Settings, *, fetch: bool) -> None:
    """Refuse unless every commit the lab scores with is in the lab's clone ``clone`` (``<scratch>/project``).

    The only such commit is ``project.working_evaluator.commit`` (:func:`~autoresearch.scoring.stage_evaluator` runs ``git archive`` of it
    in the clone, and a what-if job takes its ``working_commit`` from the same setting). The clone is made once, so a commit pinned after it was made is
    missing and every visible trial then fails as ``lab_io`` ("not a tree object", 25 Dec 2026). With ``fetch`` (``serve``'s start) a missing commit
    is fetched once from the clone's ``origin`` (any transport but ``ext::``, as :func:`make_lab_folders` clones it; an unreachable origin is also a
    refusal); without it (the self-check) nothing is changed.

    Raises
    ------
    ValueError
        If the commit is still missing; the message names the setting, the commit, the clone and the clone's origin URL (the one it was made from, which
        is not necessarily the current ``project.repo``), for the owner; :func:`redact_url` has removed any credential from the URL and from git's text.
    """
    commit = settings.project.working_evaluator.commit

    def missing() -> str | None:
        try:
            lab_git(clone, "cat-file", "-e", f"{commit}^{{commit}}")
        except RuntimeError as error:
            return str(error)
        return None

    problem = missing()
    origin = lab_git(
        clone, "config", "--default", "none", "remote.origin.url"
    )  # where the clone came from, not necessarily the current project.repo
    where = f"project.working_evaluator.commit {commit} is not in the lab's clone {clone} (its origin: {redact_url(origin)})"
    if problem and fetch:
        try:
            fetch_origin(clone)
        except (
            RuntimeError,
            subprocess.TimeoutExpired,
        ) as error:  # an origin that cannot be reached, or does not answer
            raise ValueError(
                f"{where}, and fetching its origin failed: {redact_url(str(error))}"
            ) from None  # not ``from error``: a traceback would print the URL as git echoed it
        problem = missing()
    if problem and fetch:
        raise ValueError(
            f"{where}, nor in its origin: pin a commit that is on the project's main branch ({problem})"
        )
    if problem:
        raise ValueError(
            f"{where}; start the lab (it fetches from origin) or fetch it into the clone ({problem})"
        )


def follow_main(root: Path, settings: Settings, events: JsonlLog) -> None:
    """Bring the owner's ``main`` into the lab at ``serve``'s start (D-178), for a lab with no ``github`` settings; with them it does nothing, because GitHub is the source of ``main`` (:meth:`~autoresearch.pulls.Pulls.fetch_main`).

    Without this a lab with no ``github`` never sees the owner's later commits, new problems take the stale commit as ``baseline_commit``, and a student's
    branch lacks files that were added to ``main`` since (the review-test runner, 25 Dec 2026). Following the clone's ``origin`` as well as GitHub could
    adopt a local commit that GitHub lacks, and every later ``fetch_main`` would then be refused. The clone's ``origin`` ``main`` is fetched into ``refs/lab/origin-main``; then

    - equal to the lab's ``main``: nothing happens;
    - the lab's ``main`` is an ancestor: it is adopted (:func:`~autoresearch.pulls.adopt_main`, which writes ``main.moved``: a branch must merge ``main`` before its next trial);
    - anything else (a diverged or older origin, a ``main`` that is not a commit, or one that fast-forwards a student's branch, :class:`~autoresearch.pulls.StudentWorkError`): nothing moves, a warning is logged and ``main.diverged`` tells the owner, who must reconcile it. It repeats at every start.

    A fetch that fails (the origin may be unreachable) is logged and the start goes on. ``root`` is the scratch folder.
    """
    if settings.github:
        return
    clone, name = root / "project", settings.project.main_branch
    try:
        fetch_origin(clone, f"+refs/heads/{name}:{ORIGIN_MAIN_REF}")
    except (RuntimeError, subprocess.TimeoutExpired) as error:
        logger.warning("the lab's %s was not compared with the origin's: %s", name, redact_url(str(error)))  # fmt: skip
        return
    old = lab_git(clone, "rev-parse", "--verify", settings.project.main_ref)
    try:
        new = lab_git(clone, "rev-parse", "--verify", f"{ORIGIN_MAIN_REF}^{{commit}}")
    except (
        RuntimeError
    ):  # an annotated tag peels to its commit; a blob or a tree has none
        new = None
    try:
        if new == old or (new and adopt_main(root, settings.project, new, events)):
            return
    except (
        StudentWorkError
    ) as error:  # the origin's ``main`` fast-forwards a student's branch: nothing moved
        logger.warning("the lab kept its %s: %s", name, error)
        emit(events, "main.diverged", name, f"the origin's {error}")
        return
    found = new or f"{lab_git(clone, 'cat-file', '-t', ORIGIN_MAIN_REF)} {lab_git(clone, 'rev-parse', ORIGIN_MAIN_REF)}, which is not a commit,"  # fmt: skip
    logger.warning("the origin's %s (%s) does not contain the lab's (%s): the lab kept its own", name, found, old)  # fmt: skip
    emit(events, "main.diverged", name, f"the origin's {name} is {found} and does not contain the lab's {name} {old}: reconcile them")  # fmt: skip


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
        elif status == "stale" and old is not None and "took_over_from" in old:
            # A takeover whose process died before ``serve`` recorded it: the next start records it (once).
            record["took_over_from"] = old["took_over_from"]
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
    """Move ``state/serve.lock`` to ``serve.lock.last`` if it is still this process's record (a clean stop).

    The next :func:`start` on this host reuses the sockets folder it names, as after a crash, so it finds what this
    process left in its tmux server (its dead pane, the agents' sessions) and ends it (D-083).
    """
    status, current = lock_status(state)
    if status == "alive" and current is not None and current["pid"] == record["pid"]:
        (state / "serve.lock").replace(state / "serve.lock.last")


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


def build_pinger(
    private: Path, lab: LabYaml, site: SiteYaml, events: JsonlLog, standin: bool
) -> Pinger | None:
    """Return the :class:`~autoresearch.pings.Pinger` of ``lab.yaml``'s ``pings`` section on ``events`` (None without one).

    Used by ``serve`` and by ``ping-check``, so both refuse the same bad ``pings`` section, site file or webhook file.
    ``standin`` is whether ``lab.professor`` is ``stand_in``. The webhook is read from ``secrets/slack_webhook`` (mode and owner checked) and goes to the pinger only.

    Raises
    ------
    ValueError
        As :class:`~autoresearch.pings.Pinger` does, or if the webhook file is not private.
    """
    if lab.pings is None:
        return None
    webhook = check_private(private / "secrets" / "slack_webhook", root=private).read_text().strip() if lab.pings.slack else None  # fmt: skip
    return Pinger(
        lab.pings, private.name, events, standin=standin, slack_webhook=webhook,
        sendmail=str(site.mail.sendmail) if site.mail else None, mail_owner=site.mail.owner if site.mail else None,
        inbox=lab.paths.scratch / "standin" / "inbox" if standin else None, agent_command=lab.lab_manager.agent_command,
    )  # fmt: skip


def ping_check(private: Path) -> bool:
    """``autoresearch ping-check``: print where every event of the route table goes, then send one synthetic event for each audience and urgency through the real channels.

    The pinger works on a journal in a scratch folder, so the lab's journal, its ``pings_sent.json`` and a running
    ``serve`` are untouched; the Slack message, the email and the stand-in's inbox file are real, and say ``[ping-check]``.
    Prints channel names and answers (HTTP status, ``sendmail`` exit status, inbox file name) only, never the webhook or
    an address.

    Returns
    -------
    bool
        True if every send was answered well.

    Raises
    ------
    ValueError
        If the lab has no ``pings`` section or the pinger cannot be built (the address is hidden in the message).
    """
    lab, site = load_config(private)
    with tempfile.TemporaryDirectory() as scratch:
        try:
            pinger = build_pinger(
                private,
                lab,
                site,
                JsonlLog(Path(scratch) / "events.jsonl"),
                lab.lab.get("professor", "professor") == "stand_in",
            )
        except ValueError as error:
            raise ValueError(str(error).replace(site.mail.owner, "<address>") if site.mail else str(error)) from None  # fmt: skip
        if pinger is None:
            raise ValueError("lab.yaml has no pings section: nobody would be pinged")
        print(
            "route table, under pings.audiences and pings.routes (event: audience, urgency, channels):"
        )
        for event, routing, keys in pinger.route_table():
            print(f"  {event.event}{json.dumps(event.data) if event.data else ''}: {routing.audience}, {'urgent' if routing.urgent else 'normal'}, {' '.join(keys) or 'no channel'}")  # fmt: skip
        print("synthetic sends:")
        lines, ok = pinger.send_check()
    print("\n".join(f"  {line}" for line in lines))
    return ok


async def serve(
    private: Path,
    sockets: Path,
    *,
    force_takeover: bool = False,
    after_step: Callable[[int], None] = lambda step: None,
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

    Notes
    -----
    Steps 1 and the folder of step 2 are :func:`start`'s; the lock record is claimed here
    (step 2), after the Claude token file has been checked against ``lab_manager.agent_command`` (the placeholder
    goes with a scripted command only; ``serve`` logs a warning and says so in ``lab_manager.restarted``; a test lab's
    ``lab_manager.scripted`` slots instead run with a real token in the file, their role files are checked here too, and the
    slots are named in the serve log only: no event, which the stand-in and the agents could read, says that any agent is scripted), so a bad
    token stops ``serve`` before it holds the lock; a takeover of another host's record is a decision-log entry and the
    event ``lab_manager.takeover``, both written once step 3 has passed. Step 3 is :func:`check_config_repos`. Step 5 first makes
    what a first start lacks (:func:`make_lab_folders`), then checks that the commit the lab scores with is in the project clone, fetching it from
    the clone's ``origin`` once if it is not, and refuses the start if it is still missing (:func:`check_scoring_commits`). After step 8 the cast of ``lab.yaml``
    (the postdoc, ``students.count`` students and, when ``lab.professor`` is ``stand_in``, the
    stand-in) is created if it has no records, and step 12 starts it; an agent that was not
    resumed is an ``agent.died`` event, and step 13 is ``lab_manager.restarted``. Step 10 also ends the probe
    session (``<lab>--usage-probe``) a crash left. After step 12 a task finishes the wind-downs a crash
    interrupted (:meth:`~autoresearch.control.Control.finish_wind_downs`). Step 11 also
    starts the owner's control socket and the :class:`~autoresearch.control.Control` loop (usage
    rule, watchdog; WP9c) and, in a lab with templates, the console (:func:`~autoresearch.console.serve_console`;
    in a stand-in lab ``serve`` has drawn the stand-in's password and copied its materials before). The pinger, the digest and the backup run from the end of step 13. On SIGTERM,
    SIGINT or SIGHUP the probe session ends, the proxy and the servers stop and the lock is released; agent sessions
    are left running in tmux (the owner's ``stop`` command winds them down), and the next
    cold start ends and resumes them.
    """
    lab, site = load_config(private)
    raw, site_raw = yaml.safe_load((private / "lab.yaml").read_text()), yaml.safe_load(lab.paths.site_file.read_text())  # fmt: skip  # read before the lock, for the check of the scripted role files; the baseline of a reload
    state, root = private / "state", lab.paths.scratch
    standin = lab.lab.get("professor", "professor") == "stand_in"
    materials = (
        private / "standin_materials"
    )  # copied into the stand-in's home at the first start (step 8)
    claude_token = private.parent / "secrets" / "claude_token"
    mounts = {"/opt/lab/hooks": lab.paths.hooks_dir, NOTEBOOK_MOUNT: lab.paths.notebook, "/lab/library": lab.paths.library, MIRROR_MOUNT: root / "mirror.git"}  # fmt: skip
    if site.site_hook:
        mounts[str(site.site_hook)] = site.site_hook
    read_claude_token(
        claude_token,
        real_claude=lab.lab_manager.agent_command is None,
        probe_command=lab.usage.probe_command,
    )  # refuses a scripted command with a real token, and the reverse
    if lab.lab_manager.agent_command is not None:
        logger.warning("REHEARSAL: lab_manager.agent_command %s replaces claude in every agent container; no real agent runs", lab.lab_manager.agent_command)  # fmt: skip
    wandb_key = (raw.get("wandb") or {}).get(
        "key_file"
    )  # relative to the private repository; the owner's rule: it never enters a container
    also_refused = [materials, *(Path(p) for t in (raw.get("templates") or {}).values() for p in t.get("data", []))]  # what a copy or a trial's mount shows a container  # fmt: skip
    if wandb_key:  # its folder, unless the file lies in the private repository itself (which as a whole is allowed)
        also_refused.append(
            (private / wandb_key).parent if "/" in wandb_key else private / wandb_key
        )
    for slot, script in lab.lab_manager.scripted.items():
        script.check_role_file(agent_reachable_paths(root, sockets, mounts, claude_token, state, also_refused))  # a bad role file stops serve before it holds the lock  # fmt: skip
        logger.warning("TEST LAB (owner only, never in an event): lab_manager.scripted[%s] %s replaces claude for that slot and its successors", slot, script.command)  # fmt: skip
    if lab.usage.probe_command is not None:
        logger.warning("REHEARSAL: usage.probe_command %s replaces claude in the usage probe session", lab.usage.probe_command)  # fmt: skip
    if os.path.lexists(private / "secrets" / "thelab_admin"):
        read_admin(
            private
        )  # refuse a bad login before the lock; a missing one is made at step 5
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
    pinger_task: asyncio.Task[None] | None = None
    digest_task: asyncio.Task[None] | None = None
    submission: Submission | None = None
    submission_task: asyncio.Task[None] | None = None
    events: JsonlLog | None = None
    decisions: JsonlLog | None = None
    control_socket: asyncio.Task[None] | None = None
    control_loop: asyncio.Task[None] | None = None
    console_task: asyncio.Task[None] | None = None
    wind_downs: asyncio.Task[list[str]] | None = None
    try:
        # The one writer objects of the journal and the decision log: a second would repeat sequence numbers.
        # The decision log is opened after step 3: a refused configuration must not leave a notebook folder behind.
        events = JsonlLog(state / "events.jsonl")
        after_step(2)
        check_config_repos(
            private, lab.paths.site_file
        )  # step 3; HOOK (config package): the full models with extra="forbid"
        decisions = JsonlLog(lab.paths.notebook / "decisions.jsonl")
        if (
            "took_over_from" in record
        ):  # spec Section 9, "Lock record" 3. The other node crashed, so its notebook may hold a stale lock.
            recover_notebook(lab.paths.notebook)
            old = record["took_over_from"]
            # Each written once: a stale record carries the takeover until both exist (claim_lock).
            taken = {"pid": old["pid"], "started_at": old["started_at"]}
            if taken not in [d.value for d in read_decisions(decisions.path) if d.kind == "takeover"]:  # fmt: skip
                append_decision(decisions, kind="takeover", by="owner", target=private.name, value=taken, reason="start --force-takeover")  # fmt: skip
            if taken not in [e.get("data") for e in read_jsonl(events.path) if e["event"] == "lab_manager.takeover"]:  # fmt: skip
                emit(events, "lab_manager.takeover", private.name, f"took over the lab from the lab manager of {old['host']} (pid {old['pid']})", data=taken)  # fmt: skip
        pinger = build_pinger(
            private, lab, site, events, standin
        )  # built now, so a bad ``pings`` section or site file stops the start before any agent runs
        after_step(3)
        # Step 4: repair the notebook (a stale .git/index.lock, temporary files, records written but
        # not committed); JsonlLog repairs its own tail on open. Git's default `core.fsync` leaves loose
        # objects unsynced (`git help config`, core.fsync: the default is committed,-loose-object), so an
        # acknowledged commit could lose its objects in a node crash; `all` hardens them.
        # Ref: https://git-scm.com/docs/git-config#Documentation/git-config.txt-corefsync (git 2.51).
        recover_notebook(lab.paths.notebook)
        lab_git(lab.paths.notebook, "config", "core.fsync", "all")
        after_step(4)
        # A lab.yaml without `templates` runs no trials (the configuration package will make them required).
        make_lab_folders(private, lab, raw)
        admin = read_admin(private)
        if "templates" not in raw:
            logger.error(
                "lab.yaml has no `templates`: this lab offers no trial tools and runs no trials"
            )
        settings = Settings.model_validate(raw) if "templates" in raw else None
        site_settings = SiteSettings.model_validate(site_raw) if settings else None
        if settings:
            check_scoring_commits(
                root / "project", settings, fetch=True
            )  # a clone made weeks ago lacks a newer pin (25 Dec 2026)
            marker = (
                private / "state" / "student_backfill"
            )  # beside the run records it summarizes; a re-cloned ``project/`` loses its refs, this file stays
            if (
                not marker.exists()
                or not lab_git(
                    root / "project", "for-each-ref", STUDENT_REF.format("")
                ).strip()
            ):  # a lab from before D-179 (no file: every run commit, as its history is ambiguous), or a re-clone (the file but no refs: those main does not hold); afterwards ``fetch_commit`` alone writes refs
                record_student_commits(root / "project", (r["commit"] for p in (private / "state" / "runs").glob("*/run.json") if (r := json.loads(p.read_bytes()))["kind"] in ("agent", "review_test")), settings.project.main_ref if marker.exists() else None)  # the commits that students and reviewers submitted (a lab-made run may be at an owner's commit not adopted yet)  # fmt: skip
                write_durable(marker, "")
            follow_main(root, settings, events)
        if settings and site_settings:
            write_lab_files(root, settings.lab.instance, site_settings.job_preamble)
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
                    project=settings.project, bundle=made,
                )  # fmt: skip

            submission = Submission(
                lab=settings, site=site_settings, private=private, root=root, notebook=lab.paths.notebook,
                events=events, decisions=decisions,
                clients={"visible": api, "hidden": hidden_api}, agent_state=lambda agent: sessions.read_record(agent).state,
                folder_over=lambda agent: sessions.folder_over.get(agent), fetch=fetch, provenance=provenance(settings, private, lab.paths.site_file), bundle=bundle,
                library=Library(lab.paths.library, events, contact=settings.library.contact),
            )  # fmt: skip
            submission.configure_servers()
        after_step(7)
        after_step(8)
        sessions = Sessions(
            lab=private.name, state=state, root=root, sockets=sockets, podman_scratch=site.containers.podman_scratch,
            agents=lab.agents, config=lab.lab_manager, agent_flags=site.containers.agent_flags,
            claude_token=claude_token, role_dir=lab.paths.role_dir, mounts=mounts, also_refused=also_refused, api=api,
            standin_password=draw_standin_password(private / "secrets") if standin else None,  # drawn at every start, before the stand-in can start
        )  # fmt: skip
        records, found = sessions.load()
        problems: dict[str, Exception] = dict(found)  # agents that will not be resumed
        # Step 9: an agent that is final (a replaced student, a finished checker; D-192) is deregistered, which clears the backlog of an older lab.
        # That goes before anything is registered (the lab_manager identity, the cast, the agents the server lost), so their places are free.
        # One whose wind-down a crash interrupted still needs its registration for the question (``finish_wind_downs``); its last stop deregisters it.
        final = [a for a, r in records.items() if is_over(r) and not sessions.wind_down_file(a).exists()]  # fmt: skip
        for agent_id in final:
            sessions.deregister(records[agent_id].lab_api_agent_id, best_effort=True)
        sessions.lab_manager_api_id()
        if lab.students is None:
            logger.warning(
                "lab.yaml has no students section: no postdoc, students or stand-in are created"
            )
        else:  # the cast (spec Section 9, step 12: agents created but never started are started)
            cast = ["postdoc", *(f"student{n}-g1" for n in range(1, lab.students.count + 1)), *(["standin"] if standin else [])]  # fmt: skip
            records |= {
                a: sessions.create(a)
                for a in cast
                if a not in records and a not in problems
            }
            # The stand-in's reading, copied once into its home (never a mount, never overwritten: its reports live there).
            # The copy is made beside and moved in item by item; ``materials`` sorts last and is the mark of a finished copy.
            home = sessions.work_dir("standin") / "home"
            if standin and home.is_dir() and materials.is_dir() and not (home / "materials").exists():  # fmt: skip
                shutil.rmtree(
                    staged := home.parent / "materials.partial", ignore_errors=True
                )
                shutil.copytree(materials, staged)
                for item in sorted(staged.iterdir()):
                    if not (home / item.name).exists():
                        item.rename(home / item.name)
                staged.rmdir()
        # An agent that will run and that the server lost is registered again.
        for agent_id in [a for a in records if a not in final]:
            try:
                sessions.ensure_registered(agent_id)
            except (httpx.HTTPError, KeyError, ValueError) as error:
                del records[agent_id]
                problems[agent_id] = error
        after_step(9)
        # Step 10. An env file that a crash left holds both secrets; no start runs yet.
        if (
            submission is not None
        ):  # the dead serve's scorer and fetch containers and folders
            await asyncio.to_thread(submission.clean_after_crash)
        shutil.rmtree(sockets / "env", ignore_errors=True)
        end_probe(sessions)  # the dead serve's probe session, if it left one
        after_step(10)
        live = [
            sessions.proxy_agent(a)
            for a, r in records.items()
            if not is_over(r)
            and role_of(a)
            != "standin"  # no proxy socket; a checker that is over has none either (spec Sec. 5.5.1, item 4)
        ]
        # A Proxy needs an agent; later agents need a proxy that can grow
        # (docs/notes/issues/replaced_student_has_no_proxy_socket.md).
        monitor = _refusal_monitor(lab.pings, events, sessions)
        parts = _lab_tools(
            sessions, submission, lock, settings.lab.phase if settings else 1,
            on_refusal=monitor, charge=lambda agent: proxy.charge_write(agent),
            rules=lambda agent, body: proxy.text_rules(agent, body), standin=standin,
        )  # fmt: skip
        # The proxy asks for the lab's threads on its event loop at every message: read them once here,
        # in a worker thread, so it never does the blocking read (the first call fills the cache).
        await asyncio.to_thread(parts.lab_threads)
        if live:
            proxy = Proxy(
                live, upstream_socket=sockets / "thelab.sock", admin_login=admin,
                request_log=state / "proxy" / "requests.jsonl",
                message_max_chars=lab.communication["message_max_chars"],
                lab_tools=parts.handler, lab_threads=parts.lab_threads, on_refusal=monitor,
            )  # fmt: skip
            proxy_task = asyncio.create_task(serve_proxy(proxy, sockets))
            await sockets_up(proxy_task, [sockets / "agents" / a.lab_id / "proxy.sock" for a in live])  # fmt: skip

        def add_agent(agent: Agent) -> None:  # called from a command's thread
            if proxy is None:
                raise RuntimeError("the proxy runs no agent socket")
            asyncio.run_coroutine_threadsafe(proxy.add_agent(agent), loop).result(60)

        def reload(by: str) -> str:
            """Re-read ``lab.yaml`` for ``by`` (``owner``, or ``stand_in`` for the console's form); raises ``ValueError`` on a refusal.

            Called from a thread. It runs under the lab's lock, so no nomination runs while the rules change.
            """
            return call_locked(loop, lock, partial(reload_config, private, raw, site_raw, sessions, control, submission, parts.candidates, by), RELOAD_WAIT_S)  # fmt: skip

        control = Control(
            sessions, events, lab.usage, add_agent, reload,
            partial(progress_times, lab.paths.notebook, state), sockets,
            finished=parts.flow.view.finished_students if parts.flow is not None else dict,
            in_flight=parts.flow.view.in_flight if parts.flow is not None else bool,
            **({"away": lab.away, **({"awaiting": parts.flow.view.awaiting_professor} if parts.flow is not None else {})} if lab.lab.get("phase", 1) >= 3 else {}),
            **({"held": parts.flow.view.held, "evaluating": parts.flow.view.evaluating, "over_limit": parts.flow.view.checkers.over_limit, "checking": lambda agent: parts.flow.view.checkers.assignment(agent) is not None and parts.flow.view.checkers.written(agent) is None} if parts.flow is not None else {}),
            **({"abandon": lambda old, new: call_locked(loop, lock, partial(parts.flow.close_replaced, old, new), RELOAD_WAIT_S)} if parts.flow is not None else {}),
            **({"void_review": lambda review, reason: call_locked(loop, lock, partial(parts.flow.view.checkers.void_review, review, reason), RELOAD_WAIT_S)} if parts.flow is not None and parts.flow.view.checkers is not None else {}),
            **({"batch_seconds": lambda: (c := parts.flow.sub.lab).communication.postdoc_batch_minutes * 60 * (c.lab.phase >= 3)} if parts.flow is not None else {}),
            **({"boundary_test": lambda problem, target, per_call: call_locked(loop, lock, partial(boundary_runs, parts.flow.view.trials, problem, target, per_call), RELOAD_WAIT_S)} if parts.flow is not None else {}),
            **({"away_summary": lambda since: call_locked(loop, lock, partial(write_digest, submission, parts.candidates, datetime.now(ZoneInfo(lab.digest.timezone)), since), RELOAD_WAIT_S)} if parts.flow is not None else {}),
        )  # fmt: skip
        control_socket = asyncio.create_task(serve_control(control, sockets))
        await sockets_up(control_socket, [sockets / "control.sock"])
        if (
            parts.flow is not None
        ):  # the pages show the submission's records: a lab without templates has no console
            console_task = asyncio.create_task(serve_console(parts.flow, control, lock, private, sockets, standin=standin))  # fmt: skip
            await sockets_up(console_task, [sockets / "console.sock", *([sockets / "standin" / "console.sock", sockets / "standin" / "postdoc.sock"] if standin else [])])  # fmt: skip
        after_step(11)
        # Rewritten at every start (spec Section 1.4).
        write_managed_settings(root / "claude-code", site.site_hook)
        problems |= await asyncio.to_thread(sessions.resume_all, records)  # step 12
        wind_downs = asyncio.create_task(
            asyncio.to_thread(control.finish_wind_downs)
        )  # a wind-down a crash interrupted waits for its agent: not in the cold start's way
        for agent_id, error in problems.items():
            logger.error("agent %s was not resumed: %s", agent_id, error)
            emit(events, "agent.died", agent_id, f"{agent_id} was not resumed: {error}", data={"agent": agent_id, "cause": "not_resumed"})  # fmt: skip
        after_step(12)
        rehearsal = (
            lab.lab_manager.agent_command is not None
        )  # the owner is told in the one event of every start
        emit(events, "lab_manager.restarted", private.name, f"the lab manager restarted; {len(problems)} agent{'s' * (len(problems) != 1)} could not be resumed" + ("; REHEARSAL: lab_manager.agent_command replaces claude, no real agent runs" if rehearsal else "") + ((("; not resumed: " if rehearsal else ": ") + ", ".join(sorted(problems))) if problems else ""), data={"rehearsal": True} if rehearsal else None)  # fmt: skip
        after_step(13)
        # The usage rule and the watchdog start only now: during step 12 the watchdog would take
        # an agent that resume_all is about to start for a dead one and start it twice.
        control_loop = asyncio.create_task(control.run(stop))
        backups = asyncio.create_task(
            run_backups(
                backup_roots(private, root),
                lab.paths.backup_dir,
                lab.backup,
                stop,
                events,
            )
        )  # WP12
        if (
            pinger is not None
        ):  # delivery needs no lab lock: it reads the journal and writes its own cursor file
            pinger_task = asyncio.create_task(
                run_steps(pinger.step, None, stop, "ping step")
            )
        if submission is not None:
            submission_task = asyncio.create_task(run_steps(parts.step, lock, stop))
            digest_task = asyncio.create_task(
                run_digests(submission, parts.candidates, lab.digest, lock, stop)
            )
        waiting = [asyncio.create_task(stop.wait()), control_socket, *(t for t in (proxy_task, submission_task, console_task) if t)]  # fmt: skip
        await asyncio.wait(waiting, return_when=asyncio.FIRST_COMPLETED)
        for task in (proxy_task, control_socket, submission_task, console_task):
            if task is not None and task.done():
                task.result()  # raises the task's error
    finally:
        stop.set()  # ends the backup, control and step loops; a backup under way finishes before the lock is released
        if sessions is not None:
            sessions.stopping.set()  # ends the waits of a start or a wind-down in progress
        for task in (control_socket, submission_task, console_task):
            if task is not None:
                task.cancel()
        for task in (
            control_socket,
            control_loop,
            submission_task,
            console_task,
            wind_downs,
        ):
            if (
                task is not None
            ):  # an error of the task was raised above; the clean-up goes on
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
        if (
            sessions is not None
        ):  # after the control loop: nothing starts the probe again
            with contextlib.suppress(Exception):
                end_probe(sessions)
        for task in (
            backups,
            pinger_task,
            digest_task,
        ):  # they end when ``stop`` is set, after the step in hand
            if task is not None:
                await task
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
    submission: Submission | None = None,
    candidates: Callable[[], list[Candidate]] = lambda: [],
    by: str = "owner",
) -> str:
    """Re-read ``lab.yaml`` for the ``reload`` command and apply the keys that may change while the lab runs.

    Two groups of keys can change. ``agents`` (image, profiles, overrides, supported models),
    ``lab_manager`` and ``usage`` apply to the agents' next start; running agents keep their model.
    The test settings (:data:`TEST_KEYS`, which the stand-in's form sets) apply at once: the
    :class:`~autoresearch.submission.Submission` and the tools read ``submission.lab`` at every
    call. They are refused while any candidate has no released verdict (an ``acceptance`` entry
    in the decision log), so that no candidate is nominated under one rule and judged under another
    (owner question Q-TEST-3, recommendation (a); the build does (a)). A change of any other key, or of
    the site file, is refused (a restart picks it up; so is ``project.working_evaluator``, whose new commit the start checks against the clone), as is an ``agents`` section that leaves an
    existing agent without a model, and a change of ``lab_manager.agent_command``, ``lab_manager.scripted`` or ``usage.probe_command`` (the start checked the token file against both). The files are compared as ``serve`` read them (``raw``,
    ``site_raw``), not through :class:`LabYaml`, which ignores the keys other parts of ``serve``
    read (``budget``, ``templates``, the site's ``account``, ...); after a reload ``raw`` holds the
    new file. Nothing is applied unless every check passes, the first of which is that both
    repositories are committed (spec Section 2.1, "Committed only"). With a submission, its
    provenance takes the new commits (every later run record names them) and the decision log one
    ``config_reload`` entry, written by ``by``, with both commits and the names (never the values) of
    the test settings that changed (spec Section 2.1, "Reload"): the notebook is readable by every agent.

    Parameters
    ----------
    by : str
        Who asked: ``owner`` (the command) or ``stand_in`` (the console's settings form).

    Raises
    ------
    ValueError
        If the file is invalid, or another key changed, or an agent would have no valid model, or a
        test setting changed while a candidate has no verdict, or ``by`` is not a name the decision log accepts.
    """
    new, _ = load_config(private)
    check_config_repos(private, new.paths.site_file)
    reloadable = {"agents", "lab_manager", "usage"}
    new_raw = yaml.safe_load((private / "lab.yaml").read_text())
    for key, was, now in (
        (
            "lab_manager.agent_command",
            sessions.config.agent_command,
            new.lab_manager.agent_command,
        ),
        ("lab_manager.scripted", sessions.config.scripted, new.lab_manager.scripted),
        ("usage.probe_command", control.usage.probe_command, new.usage.probe_command),
    ):  # the token file was checked against both at the start
        if was != now:
            raise ValueError(f"{key} cannot change while the lab runs (the token file was checked against it); stop and start the lab")  # fmt: skip

    def fixed(
        file: dict[str, Any],
    ) -> dict[str, Any]:  # what may not change while the lab runs
        kept = copy.deepcopy({k: v for k, v in file.items() if k not in reloadable})
        for key in TEST_KEYS:
            section, _, name = key.partition(".")
            if isinstance(kept.get(section), dict):
                kept[section].pop(name, None)
                if not kept[
                    section
                ]:  # a section the form made for its key is no change of another key
                    del kept[section]
        return kept

    def test_settings(file: dict[str, Any]) -> dict[str, Any]:
        return {
            key: (file.get(key.partition(".")[0]) or {}).get(key.partition(".")[2])
            for key in TEST_KEYS
        }

    if (
        fixed(new_raw) != fixed(raw)
        or yaml.safe_load(new.paths.site_file.read_text()) != site_raw
    ):
        raise ValueError(f"only agents, lab_manager, usage and the test settings ({', '.join(TEST_KEYS)}) can change while the lab runs; stop and start the lab for other changes")  # fmt: skip
    old = test_settings(raw)
    changed = [k for k, v in test_settings(new_raw).items() if v != old[k]]
    if changed and submission is not None:
        released = {
            d.target
            for d in read_decisions(submission.decisions.path)
            if d.kind == "acceptance"
        }
        if waiting := [c.id for c in candidates() if c.id not in released]:
            raise ValueError(f"{', '.join(changed)} cannot change while {', '.join(waiting)} has no verdict (Q-TEST-3 (a)); try again when every candidate has one")  # fmt: skip
        settings = Settings.model_validate(new_raw)  # before anything is applied
    for agent_id in sessions.load()[0]:
        new.agents.model_for(
            agent_id
        )  # KeyError or ValueError names the agent's missing model
    if submission is not None:  # last of the steps that can fail; then nothing can
        settings = settings if changed else submission.lab
        made = provenance(settings, private, new.paths.site_file)
        append_decision(submission.decisions, kind="config_reload", by=by, target=private.name, value={**made["config_commits"], "changed": changed})  # fmt: skip
    sessions.agents, sessions.config, control.usage = (
        new.agents,
        new.lab_manager,
        new.usage,
    )
    if submission is not None:
        submission.lab, submission.provenance = settings, made
    raw.clear()
    raw.update(new_raw)
    return f"reloaded agents, lab_manager and usage{' and ' + ', '.join(changed) if changed else ''}; running agents keep their model until they restart"  # fmt: skip


CONTROL_WAIT_S = 300.0  # longer than a start of serve up to its control socket (step 10: the_lab.api servers and proxy)


def send_command(private: Path, command: str, args: dict[str, Any]) -> dict[str, Any]:
    """Send one command to the running lab manager's ``control.sock`` and return its ``{"ok", "reason"}`` answer (with ``"detail"`` for an error that is not a sentence, :meth:`~autoresearch.control.Control.command`).

    The socket is found from the lock record (``state/serve.lock``), which names the sockets
    folder. ``serve`` opens it at step 10 of its start, after its servers, so a command sent just after ``start``
    waits up to :data:`CONTROL_WAIT_S` for it (the rehearsal's ``resume`` right after ``start`` failed with ENOENT,
    17 Dec 2026). A ``stop`` may take as long as the wind-down grace, so the call waits for an hour.

    Raises
    ------
    LockHeld
        If no lab manager of this host runs (a record of another host names a socket this node
        cannot reach), or it has not opened its control socket within :data:`CONTROL_WAIT_S`.
    """
    status, record = lock_status(private / "state")
    if status != "alive" or record is None:
        raise LockHeld(
            f"no lab manager runs on this host ({status}); commands reach only a running one"
        )
    path, deadline = (
        Path(record["sockets"]) / "control.sock",
        time.monotonic() + CONTROL_WAIT_S,
    )
    while not path.is_socket():
        if time.monotonic() > deadline or lock_status(private / "state")[0] != "alive":
            raise LockHeld(f"the lab manager (pid {record['pid']}) has not opened {path} after {CONTROL_WAIT_S:g} s; `autoresearch status` and its tmux session say why")  # fmt: skip
        time.sleep(0.5)
    transport = httpx.HTTPTransport(uds=str(path))
    with httpx.Client(
        transport=transport, base_url="http://control", timeout=3600
    ) as client:
        return client.post(f"/control/{command}", json=args).json()


async def sockets_up(task: asyncio.Task[None], paths: Sequence[Path]) -> None:
    """Wait until every path is a socket; raise the task's own error if it ends first (``serve`` waits for each server it starts)."""
    while not all(path.is_socket() for path in paths):
        if task.done():
            task.result()  # raises the server's error
        await asyncio.sleep(0.05)


def call_locked(
    loop: asyncio.AbstractEventLoop,
    lock: asyncio.Lock,
    function: Callable[[], str],
    timeout: float,
) -> str:
    """From a command's thread, run ``function`` on ``loop`` under the lab's ``lock`` and return its answer; a call that times out is never applied later.

    The thread that waits and the one that runs ``function`` settle it through one gate. If the lock
    is not free in ``timeout`` seconds, the waiter takes the gate, cancels the call and raises
    ``ValueError``: ``function`` does not run, even if the lock comes free at that moment. If
    ``function`` took the gate first, it has started, and the waiter returns its answer however long it takes.
    """
    gate = threading.Lock()

    def guarded() -> str:
        if not gate.acquire(blocking=False):
            raise ValueError("the call had timed out; nothing was applied")
        return function()

    future = asyncio.run_coroutine_threadsafe(run_locked(lock, guarded), loop)
    try:
        return future.result(timeout)
    except TimeoutError:
        if not gate.acquire(
            blocking=False
        ):  # it started in the last moment: its answer is the answer
            return future.result()
        future.cancel()
        raise ValueError(f"the lab's lock was not free within {timeout:g} s; nothing was applied, try again") from None  # fmt: skip


async def run_steps(
    step: Callable[[], None],
    lock: asyncio.Lock | None,
    stop: asyncio.Event,
    what: str = "submission step",
) -> None:
    """Run ``step`` every :data:`STEP_PERIOD_S` seconds in a worker thread until told to stop, under the lab's lock if ``lock`` is given.

    ``serve`` runs all the lab's steps (:attr:`LabParts.step`) under the lock and the pinger's step
    (``Pinger.step``, which sends and may wait) without it. A step that fails is logged and tried
    again at the next period: the experiments, files and journal it reads are the truth, so a failed
    pass loses nothing.
    """
    while not stop.is_set():
        try:
            await (
                run_locked(lock, step) if lock is not None else asyncio.to_thread(step)
            )
        except Exception:
            logger.exception("a %s failed; trying again in %s s", what, STEP_PERIOD_S)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), STEP_PERIOD_S)


class LabParts(NamedTuple):
    """What ``serve`` takes from :func:`_lab_tools`: the proxy's handler, the thread ids the proxy keeps agents out of, one pass of every step, the reader of the candidate records and the flow tools the console runs on (the last two are none without a submission)."""

    handler: LabTools
    lab_threads: Callable[[], set[int]]
    step: Callable[[], None]
    candidates: Callable[[], list[Candidate]]
    flow: FlowTools | None


def _refusal_monitor(
    config: PingConfig | None, events: JsonlLog, sessions: Sessions
) -> RefusalMonitor | None:
    """Return the refusal monitor of spec Sec. 6 (``security.refused``, ``agent.paused``, ``agent.policy_refusals``), or ``None`` if ``lab.yaml`` has no ``pings`` section (``config`` is ``None``).

    An attack-class refusal from one agent, ``pings.attack_refusals_pause`` times in an hour, pauses it
    (a session that is not running is left as it is).
    """
    if config is None:
        logger.warning(
            "lab.yaml has no pings section: nobody will be pinged (not for an idle, stalled, paused or failed lab either; the events file is the only record), refusals are not counted and no agent is paused for attacks"
        )
        return None

    def pause(agent: str) -> None:
        if sessions.read_record(agent).state == "running":
            sessions.stop(agent, reason="security", state="paused")

    return RefusalMonitor(config, events, pause)


def _lab_tools(
    sessions: Sessions, submission: Submission | None, lock: asyncio.Lock, phase: int, *,
    on_refusal: Callable[[str, str, str], None] | None = None, charge: Callable[[Agent], None] = lambda agent: None,
    rules: Callable[[Agent, dict[str, Any]], set[str]] = lambda agent, body: set(), standin: bool = False,
) -> LabParts:  # fmt: skip
    """Build the proxy's ``/lab/v1/*`` handler: the submission, trial, state and flow tools and the hooks of spec Sec. 5.4.

    ``GET /lab/v1/hooks/session_start`` answers the ``resume`` source with the catch-up message
    (``Sessions.catch_up_text``, whose event lines :meth:`LabView.catch_up` supplies). With no
    submission (a ``lab.yaml`` without ``templates``) only that hook is served. ``charge`` and ``rules`` are
    the proxy's per-agent message counter and text rules, lent to the tools that post messages. ``standin`` (a stand-in lab)
    makes the postdoc's ``professor_words`` check the stand-in's relay messages and not tmux clients (``Sessions.professor_typed``).
    """

    async def session_start(agent: Agent) -> Json:
        return {"text": await asyncio.to_thread(sessions.catch_up_text, agent.lab_id)}

    hooks, posts, tools, steps, threads, candidates, flow = (
        {"/lab/v1/hooks/session_start": session_start},
        {},
        [],
        [],
        lambda: set(),
        lambda: [],
        None,
    )
    if submission is not None:
        trials = TrialTools(submission)
        checkers = Checkers(submission, trials, sessions)
        submission.reference = trials.reference  # a comparison's reference arm (spec Sec. 5.5.4); ``submit_trial`` refuses a comparison without it
        view = LabView(
            submission,
            trials,
            sessions,
            checkers,
            (lambda: False) if standin else lambda: sessions.professor_attached(),
        )  # a stand-in lab ignores tmux clients: they are the owner's (``Sessions.professor_typed``)
        messenger = Messenger(
            submission.clients["visible"], lambda agent_id: sessions.lab_manager_api_id() if agent_id == "lab_manager" else sessions.read_record(agent_id).lab_api_agent_id, rules, charge,
        )  # fmt: skip
        flow = FlowTools(submission, trials, view, messenger, lambda: sessions.professor_typed(submission.events.path if standin else None))  # fmt: skip
        investigator = Investigator(flow, checkers)
        meetings = Meetings(flow, checkers)
        pulls = (
            Pulls(submission, trials, standin=standin)
            if submission.lab.github
            else None
        )
        gets, posts = view.routes(lock)
        hooks |= gets
        tools = [
            *submission.tools(),
            *trials.tools(),
            *view.tools(),
            *flow.tools(),
            *checkers.tools(),
            *investigator.tools(),
            *meetings.tools(),
            *(submission.library.tools() if submission.library else []),
            *(pulls.tools() if pulls else []),
        ]
        steps, threads, candidates = (
            [
                submission.step,
                trials.step,
                flow.step,
                checkers.step,
                investigator.step,
                meetings.step,
                *([pulls.step] if pulls else []),
            ],
            flow.lab_threads,
            trials.candidates,
        )
        sessions.catch_up_events = view.catch_up
        sessions.lab_tools = frozenset(t.name for t in tools)

    def step() -> None:
        for one in steps:  # one part's error never stops the others: each is logged, and every part is tried again at the next pass
            try:
                one()
            except Exception:
                logger.exception(
                    "the lab's %s failed; the other steps go on",
                    getattr(one, "__qualname__", one),
                )

    handler = make_handler(
        tools,
        phase=phase,
        lock=lock,
        on_refusal=on_refusal,
        on_list=sessions.tools_listed.add,
        hooks=hooks,
        posts=posts,
    )
    return LabParts(handler, threads, step, candidates, flow)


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
        If the parent folder of ``paths.backup_dir`` does not exist, or the newest restore was interrupted (the message names the command that finishes it).
    ValueError
        If ``paths.backup_dir`` is not yours or has a group or other permission bit, or its parent folder is not yours or others can write in it.
    """
    # Refuse a lab that serve could not read, before anything starts.
    lab, _ = load_config(private)
    # Backups hold credentials (proxy tokens, the servers' admin login): the folder must be the
    # owner's alone, checked now rather than at the first nightly backup. Only the last folder is made (the runbook,
    # docs/design/test_lab.qmd Section 2): intermediate folders would get the umask's mode, not 700.
    try:
        lab.paths.backup_dir.mkdir(mode=0o700, exist_ok=True)
    except FileNotFoundError as error:
        raise BackupError(f"{lab.paths.backup_dir.parent} does not exist: make the parent folder of paths.backup_dir (mode 700) first; `start` makes only the last folder") from error  # fmt: skip
    check_private(
        lab.paths.backup_dir, folder=True, private_parent=True
    )  # the folder is expected in the group's CFS project folder, outside the private repository: its parent must be the owner's alone to write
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
    if (
        old is None
    ):  # a clean stop's record (release_lock): its folder is reused on its host, as a crash's is
        with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
            last = json.loads((state / "serve.lock.last").read_bytes()[:65536])
            old = (
                last
                if last["host"] == socket.gethostname()
                and isinstance(last["sockets"], str)
                else None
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
    for attempt in range(START_TMUX_TRIES):
        try:
            run_tmux(
                sockets, "new-session", "-d", "-s", session, "--", *command, *(["--force-takeover"] if force_takeover else []),
                ";", "set-option", "-w", "-t", f"={session}:", "remain-on-exit", "on",
            )  # fmt: skip
            break
        except subprocess.CalledProcessError as error:
            # Killing the dead session above can leave tmux's server exiting as this client reaches it, when that session was
            # its last (the deploy of 21 Dec 2026 after every agent was stopped; D-114): wait and try again. Any other
            # failure (another start is using this reused folder: a duplicate session) is refused at once.
            if (
                "server exited unexpectedly" in error.stderr
                and attempt + 1 < START_TMUX_TRIES
            ):
                time.sleep(1.0)
                continue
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
    """Command line: ``autoresearch start <private repo> [--force-takeover]``, ``restore <private repo> <date>``, ``self-check <private repo>`` and the owner's commands ``pause``, ``stop``, ``resume``, ``replace``, ``reload``, ``status`` and ``void-review <private repo> RV-id --reason`` (spec Section 7, sent to the running lab manager), ``console-password`` and ``attach <private repo> postdoc``; ``serve`` is internal."""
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
    pingcheck = commands.add_parser("ping-check", help="print where every event of the route table goes, and send one marked test event per audience and urgency through the real channels")  # fmt: skip
    for sub in (password, attach, pingcheck):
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
    boundary = commands.add_parser("boundary-test", help="ask the lab for baseline runs of a problem up to a target, then compute the boundary rate and the power (graduation check G3); call it again until it prints the summary")  # fmt: skip
    boundary.add_argument("private", type=Path, help="the lab's private repository, <pa>/private/<lab>")  # fmt: skip
    boundary.add_argument("--problem", required=True, help="a problem id, e.g. P-001")
    boundary.add_argument("--target", type=int, default=200, help="baseline runs wanted in all, noise runs included (default 200, C-34)")  # fmt: skip
    boundary.add_argument("--per-call", type=int, help="most runs asked for by one call (default two jobs)")  # fmt: skip
    gradreport = commands.add_parser("graduation-report", help="write state/graduation/report.md from the lab's records (owner only; needs no running lab)")  # fmt: skip
    gradreport.add_argument("private", type=Path, help="the lab's private repository, <pa>/private/<lab>")  # fmt: skip
    void = commands.add_parser("void-review", help="void a failed review that the lab failed, not the code (it stays in the notebook, marked; it blocks nothing and counts for nothing)")  # fmt: skip
    void.add_argument("private", type=Path, help="the lab's private repository, <pa>/private/<lab>")  # fmt: skip
    void.add_argument("review", help="a submitted, failed review, e.g. RV-0003")
    void.add_argument("--reason", required=True, help="why the lab failed it; the author and the postdoc are told")  # fmt: skip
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
    elif args.command == "ping-check":
        try:
            sys.exit(0 if ping_check(private) else 1)
        except (ValueError, OSError) as error:
            sys.exit(f"autoresearch ping-check: {error}")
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
    elif args.command == "graduation-report":
        lab, _ = load_config(private)
        print(graduation_report(lab.paths.notebook, private / "state", lab.paths.scratch / "standin" / "home" / "experience_reports", private.name))  # fmt: skip
    elif args.command in COMMAND_NAMES:
        try:
            answer = send_command(private, args.command, {k: v for k, v in (("agent", getattr(args, "agent", None)), ("hold_queue", getattr(args, "hold_queue", None) or None), ("review", getattr(args, "review", None)), ("reason", getattr(args, "reason", None)), ("problem", getattr(args, "problem", None)), ("target", getattr(args, "target", None)), ("per_call", getattr(args, "per_call", None))) if v is not None})  # fmt: skip
        except (LockHeld, httpx.HTTPError) as error:
            sys.exit(f"autoresearch {args.command}: {error}")
        print(answer["reason"])
        if (
            "detail" in answer
        ):  # the error's full text: the owner reads it here, the console never shows it (``Control.command``)
            print(answer["detail"])
        if (
            args.command == "boundary-test"
            and answer["ok"]
            and (
                grid := private / "state" / "graduation" / f"noise_{args.problem}.json"
            ).is_file()
        ):  # the grid exists only when every run has ended
            print(boundary_text(boundary_summary(grid)))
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
