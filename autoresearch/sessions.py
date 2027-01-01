"""Agent sessions of the lab manager (WP9a): start, stop and resume agents in containers.

Research-grade code on a security boundary. One :class:`Sessions` object holds what the lab
manager needs to run the agents of one lab instance. Every agent has

* a **resume record** ``state/agents/<id>/resume.json`` (:class:`ResumeRecord`, interface
  specification Section 3.4), written durably at every state change and read with
  validation, so that a crash at any moment leaves enough to resume;
* a **proxy token** ``state/agents/<id>/proxy_token`` (Section 6, "Credential");
* its own **clone** and **home** under ``<labs>/agents/<id>/`` (Section 1.2);
* a **tmux session and a container**, both named ``<lab>--<id>`` (Section 1.1): the
  container is the command of the tmux session on the lab's tmux server, so the owner can
  attach to it and the lab can ask who is attached (Section 3.2).

The states of a record and the moves between them (:data:`TRANSITIONS`)::

    (create) -> stopped("created") -> running <-> stopped, paused      any state but
                                      running  -> replaced             "replaced" -> replaced

Every method that changes a record writes the new state *before* it acts, so a crash in the
middle leaves a record that says what was meant: a record that says ``running`` with no
session is resumed by the next cold start; a record that says ``stopped`` with a session
still alive has that session ended by the next cold start. The container is started by
:func:`autoresearch.agent.agent_run_command` (one place for every flag); this module only
adds the lifecycle around it. The design and the measurements behind each step are in
``docs/design/sessions.qmd`` and ``docs/sites/perlmutter.qmd``.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import posixpath
import re
import secrets
import shutil
import signal
import stat
import subprocess
import threading
import time
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from autoresearch.agent import (
    AGENT_HOME,
    FIRST_PROMPT,
    HANDOFF_PROMPT,
    HOOK_SECONDS,
    LAB_NAME,
    READ_DIRS,
    STANDIN_DESK,
    STANDIN_STOP_HOOK,
    STANDIN_STOPPED,
    UNMOUNTABLE,
    WORK_DIR,
    AbsPath,
    agent_run_command,
    check_private,
    lab_name,
    read_claude_token,
    write_env_file,
    write_first_run_state,
)
from autoresearch.durable import tail_jsonl
from autoresearch.git_fetch import lab_git
from autoresearch.pings import HIDDEN_ID, REPLY_CHARS
from autoresearch.proxy import _IDENT, Agent
from autoresearch.records import (
    AGENT_RE,
    BUDGET_NEEDED,
    Assignment,
    pause_holds,
    read_pause,
    read_state_json,
)
from autoresearch.trial import _IMAGE, podman_env, utc_now, write_durable

logger = logging.getLogger(__name__)

MIRROR_MOUNT = "/lab/mirror.git"  # where agents see the mirror (spec Section 1.3)
NOTEBOOK_MOUNT = (
    "/lab/notebook"  # where agents and the stand-in see the notebook, read-only (D-196)
)
# Spec Section 9, step 12 (Plan L787): postdoc, reviewers, skeptics and investigators, students.
ADMISSION_RANK = {
    "postdoc": 0,
    "reviewer": 1,
    "skeptic": 2,
    "investigator": 2,
    "student": 3,
    "standin": 4,
}
CHECKER_ROLES = (
    "skeptic",
    "reviewer",
    "investigator",
)  # the roles of checker sessions (spec Sec. 5.5.1; ``checkers.py``)
CHECKERS_PER_ROLE = 1  # sessions of one checker role at a time; the others wait as ``created`` (spec Sec. 5.5.1, item 2; the login node's memory is shared)
CHECKER_WAITING = (
    "created",
    "start_failed",
    "budget_review",
)  # ``stop_reason`` of a checker the queue may start; ``budget_review`` only once ``budget_needed`` is gone
CHECKER_DONE = (
    "submitted",
    "limit_reached",
)  # ``stop_reason`` of a checker whose assignment is over: never started again (spec Sec. 5.5.1, items 3 and 4)
REPLACE_CAUSES = {
    "owner_replace": "the owner replaced it",
    "approach_ended": "its approach ended and it wrote its handoff note",
}  # D-281: the ``stop_reason`` of a ``replaced`` student (the ``cause`` of :meth:`Sessions.replace`), with the phrase the console shows; a record written before the cause was kept says ``replaced``


def stop_reason_of(record: ResumeRecord) -> str | None:
    """Return the ``stop_reason`` to show for ``record``: none for a ``running`` agent, whose reason is only the last stop's (D-281).

    The record keeps it on purpose: :meth:`Sessions.catch_up_text` tells a resumed agent when and why it was last stopped, and a start after a crash writes it.
    """
    return None if record.state == "running" else record.stop_reason


def is_over(record: ResumeRecord) -> bool:
    """Say whether an agent is final: a ``replaced`` student, or a checker ``stopped`` with a reason in :data:`CHECKER_DONE`. It has no proxy socket.

    Its registration on the visible server is removed when it becomes final, except while a wind-down is pending (the agent still needs it to answer) and after a best-effort deletion failed (the next cold start deletes it).
    """
    return record.state == "replaced" or (record.state == "stopped" and record.stop_reason in CHECKER_DONE)  # fmt: skip


# Spec Section 0, "Agent ids": the one pattern of ``records.py``. The stand-in professor
# (test labs) is a session too, with other mounts and no proxy socket (Section 1.3).
_AGENT_ID = re.compile(AGENT_RE)
_MAX_ID = 64  # the proxy's identifier limit; Section 1.2 budgets the socket path for it
# Moves a record may make (None: no record yet). ``replaced`` is final.
TRANSITIONS: dict[str | None, set[str]] = {
    None: {"stopped"},
    "stopped": {"running", "replaced"},
    "paused": {
        "running",
        "stopped",
        "paused",
        "replaced",
    },  # paused again: the reason changes
    "running": {"running", "stopped", "paused", "replaced"},
    "replaced": set(),
}
# A session counts as idle when its Stop hook last allowed a stop, no tool call has followed, and neither that
# stop nor the transcript's last write is younger than this: longer than one long model reply, which writes
# nothing to the transcript until it ends (my reasoning, to be measured in S2; PROVISIONAL).
IDLE_SECONDS = 300.0
FUTURE_SKEW_S = 300.0  # an agent-written time (usage reading, transcript entry) further ahead than this is not believed
# Spec Sec. 3.2 (``professor_present``, C-12 (d), R5-35): how recent the professor's typing must be, and how much of the end of the
# postdoc's transcript or of the event journal is read to find it (a bound: older text is not looked at).
PROFESSOR_WINDOW_S = 30 * 60
PROFESSOR_TAIL_BYTES = 8 * 1024 * 1024
TRANSCRIPT_TAIL_BYTES = (
    1024 * 1024
)  # how much of the end of a transcript ``Sessions.nudge`` reads for its newest entry
# Keys that mark an entry Claude Code wrote itself (a prompt it added, a compaction's summary, a note for the transcript's reader), not a
# message of the user or the model: such an entry is not a turn (``Sessions.nudge``, D-098) and not the professor's typing (``professor_typed``).
CLAUDE_OWN_ENTRY = ("isMeta", "isCompactSummary", "isVisibleInTranscriptOnly")
# Claude Code's refusal of a tool call in auto mode, as its transcript holds it (2.1.336; ``Sessions.refusals``, Q-PERM-1)
REFUSED = "denied by the Claude Code auto mode classifier"
TERM_SECONDS = 10  # SIGTERM to SIGKILL when a container is ended (podman's own default)
# Tries at a container start (Perlmutter's pasta start failure, see below), and how long a
# container that is neither up nor dead is waited for.
START_ATTEMPTS, START_TIMEOUT_S = 3, 120.0
START_POLL_S = 0.5
# How long ``end`` waits for the ``podman run`` client to exit after ``rm``: the client unmounts the image's layers as it
# exits, and killing its tmux session first left one layer mounted per container (752 on one login node, D-117)
CLIENT_EXIT_S = 30.0
ADMISSION_POLL_S = 30.0  # how often a delayed start looks at free memory again
_RECORD_MAX_BYTES = 64 * 1024  # a record is a few hundred bytes
_TIME = r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$"
# A transient failure of podman's network helper at a container start (measured, once in about
# thirty starts, docs/sites/perlmutter.qmd section 7 item 8); the only error that is retried.
# In a tmux pane podman prints only this line, without the "pasta failed" line it prints to a
# pipe (measured 2026-12-15, exit status 126), so this is the text both forms share.
# Only the netlink line is matched, not "pasta failed ..." (a pipe prints both, a pane only this line), and not every
# 126: other start failures are real (docs/sites/perlmutter.qmd Section 7, item 8).
TRANSIENT_START_FAILURE = "netlink: Unexpected sequence number"

WindDown = Callable[[str, float], bool]


def podman_run(
    podman: str, env: Mapping[str, str], *args: str, check: bool = True
) -> subprocess.CompletedProcess[str]:
    """Run ``podman-hpc`` (``podman``) with ``args`` and the cleaned environment ``env``, which is never extended; ``check``: raise if it fails."""
    return subprocess.run([podman, *args], env=env, capture_output=True, text=True, check=check, timeout=300)  # noqa: S603  # fmt: skip


def container_state(name: str, podman: str, env: Mapping[str, str]) -> str:
    """Return the state podman lists for container ``name`` (``running``, ``created``, ...), or ``""`` if there is none."""
    return podman_run(podman, env, "ps", "--all", "--filter", f"name=^{re.escape(name)}$", "--format", "{{.State}}", check=False).stdout.strip()  # fmt: skip


def remove_container(
    name: str, podman: str, env: Mapping[str, str], check: bool = True
) -> None:
    """Remove container ``name`` if it exists (SIGTERM, then SIGKILL after :data:`TERM_SECONDS`); ``check``: raise if podman fails."""
    podman_run(
        podman,
        env,
        "rm",
        "--force",
        "--time",
        str(TERM_SECONDS),
        "--ignore",
        name,
        check=check,
    )


class ResumeRecordError(RuntimeError):
    """A resume record is missing, unreadable, or fails validation: the agent is not resumed."""


class AdmissionDelayed(RuntimeError):  # noqa: N818
    """Free memory is below ``admission_min_free_gib``: the session may start later."""


class SessionStartError(RuntimeError):
    """The container did not start (after the retries of :data:`START_ATTEMPTS`)."""


NOT_UP = "the container did not appear in time"  # what a start that never showed a container reports


def start_failure(name: str, attempt: int, text: str) -> SessionStartError:
    """Return the error of a container that did not come up: the one text every start failure has, whoever raises it."""
    return SessionStartError(
        f"{name}: attempt {attempt} of {START_ATTEMPTS} failed: {text[-500:]!r}"
    )


class ScriptedAgent(BaseModel):
    """One ``lab_manager.scripted`` entry: the command that replaces ``claude`` for a slot, and the role file it gets.

    PRIVATE REPOSITORY ONLY, and only in a test lab (``lab.professor: stand_in``; ``LabYaml`` checks both).
    The role file is mounted at :data:`~autoresearch.agent.ROLE_FILE` of that slot's containers alone, so it may hold
    material no other agent may see (the planter's scenario, phase 2 Section 4 item 7).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)
    command: list[str] = Field(min_length=1)
    role_file: AbsPath

    @field_validator("role_file")
    @classmethod
    def _mountable(cls, path: Path) -> Path:
        if UNMOUNTABLE.search(str(path)):
            raise ValueError(
                f"{path}: a colon, comma or space cannot be in a path that podman-hpc mounts"
            )
        return path

    def check_role_file(self, refused: Sequence[Path]) -> Path:
        """Return the role file if only this slot's container can read it.

        Every container runs as the owner's user id, so file modes keep no agent out of a file another agent's mount
        shows it: the mounts alone decide. The file must be mode 600 in a mode-700 folder of yours, neither a link
        (:func:`check_private`), and must not lie in any of ``refused`` (:func:`agent_reachable_paths`).

        Raises
        ------
        ValueError
            If it fails any of these. The text names the file: it is for the owner, never for an event.
        """
        # no root: a scripted role file lies outside the private repository, in a folder of its own (the rehearsal's ``<root>/scripted``)
        check_private(self.role_file.parent, folder=True)
        check_private(self.role_file)
        real = self.role_file.resolve()
        if hit := next((r for r in refused if real.is_relative_to(r.resolve())), None):
            raise ValueError(
                f"{self.role_file} lies in {hit}, which an agent's container mounts or which holds a lab secret"
            )
        return self.role_file


def agent_reachable_paths(
    root: Path,
    sockets: Path,
    mounts: Mapping[str, Path],
    claude_token: Path,
    state: Path,
    also_refused: Sequence[Path] = (),
) -> list[Path]:
    """Return the host folders a scripted role file may not lie in: what some agent's container mounts, and the lab's secrets.

    The mounts are those of :meth:`Sessions.start`: ``mounts`` (notebook, library, hooks, mirror, site hook), the agents' clones and
    homes and the stand-in's folder, the sockets folder and the managed settings. The secrets are the folder of the Claude token
    and ``secrets/`` of the private repository (``state`` is its ``state/``), which holds the GitHub token files. ``also_refused`` are the
    other places whose contents reach a container or that hold a lab secret: the stand-in's materials (copied into its home), each
    template's ``data`` (mounted into the trials) and the folder of the W&B key (never in a container), named by ``serve``, the
    one place that knows them. The private repository as a whole is not
    refused: mounting one file of it shows nothing else.
    """
    return [*mounts.values(), root / "agents", root / "standin", sockets, root / "claude-code", claude_token.parent, state.parent / "secrets", *also_refused]  # fmt: skip


# The stall pause of a stand-in or test lab, and half of it the ``lab.stalled`` time where the setting is ``null`` (D-160, the 9-hour idle of
# 24 Dec 2026: PROVISIONAL, my reasoning: a student's longest honest gap between a trial, checkpoint or report has not been measured).
STALL_PAUSE_HOURS = 4.0


class LabManagerConfig(BaseModel):
    """The ``lab_manager`` keys of ``lab.yaml`` (spec Section 2.3), with the spec's defaults.

    Attributes
    ----------
    watchdog_minutes : int
        Minutes between the watchdog's checks inside ``serve`` (:mod:`autoresearch.control`).
    no_progress_hours : int
        Hours without progress before a ping (:mod:`autoresearch.control`).
    student_idle_hours : float
        Hours a running student may go without a turn before ``agent.idle`` (urgent) asks the postdoc to check on it
        (``Control.idle``). The owner's rule (Q-FLOW-3, 19 Dec 2026): 2 hours.
    lab_idle_minutes : float
        Minutes with no trial in flight and no running student's turn before ``lab.idle`` (urgent) (``Control.idle``).
        The owner's rule (Q-FLOW-3, 19 Dec 2026): 30 minutes.
    idle_repeat_minutes : float
        Minutes between the repeats of ``lab.idle`` and ``agent.idle`` while an idle spell lasts (``Control.idle``; D-160).
    stall_pause_hours : float or None
        Hours with nothing in flight and no running student's progress before the lab pauses itself (``Control.idle``; D-160).
        ``lab.stalled`` (urgent) is raised at half of it. ``None`` never pauses and raises ``lab.stalled`` at half of
        :data:`STALL_PAUSE_HOURS`. ``lab.yaml`` leaves it ``None`` in a lab with a human professor and gives a stand-in lab
        (``lab.professor: stand_in``) :data:`STALL_PAUSE_HOURS` unless it names a value (``LabYaml``).
    stop_grace_minutes : float
        Minutes an agent gets to wind down before its session is ended.
    admission_min_free_gib : float
        GiB of free memory below which no session starts.
    agent_folder_max_gib : float
        GiB one agent's clone and home may hold together before the watchdog pauses it as
        ``disk`` (provisional default).
    agent_folder_max_files : int
        Entries (files, folders, links) the clone and home may hold together (provisional
        default; git alone keeps up to about 6 700 loose objects before it packs them).
    nudge_min_minutes : float
        Least minutes between two nudges of one agent (:meth:`Sessions.nudge`), so that events cannot make
        a restart storm. PROVISIONAL, 5, as long as the idle time a nudge already needs (:data:`IDLE_SECONDS`): an agent
        that ignores its nudges is stopped by ``Control.wake``'s bound (``NUDGES_WITHOUT_PROGRESS``), not by this. It was
        15 until the live run of 20 Dec 2026, where every student request that came after the postdoc's turn waited
        14 minutes for it, though the postdoc answered each nudge at once (D-104).
    agent_command : list of str or None
        Replaces ``claude`` (the command and its arguments) in every agent container, for a rehearsal without a
        token (G40) and the site tests; ``None`` runs the real ``claude``. PRIVATE REPOSITORY ONLY: a command
        here runs inside the agents' containers with the agents' mounts, so it is set by the owner's
        ``lab.yaml`` and by nothing an agent can write. With the token file holding
        :data:`~autoresearch.agent.REHEARSAL_TOKEN`, a real ``claude`` is refused
        (:func:`~autoresearch.agent.read_claude_token`).
    scripted : dict of str to ScriptedAgent
        Test labs only: a command and role file for single agent slots, while every other agent runs the real
        ``claude`` with the real token. The key is a student slot (``student3``, which its successors ``student3-g2``
        keep) or a role (``postdoc``, ``skeptic``, ...); a slot key wins over a role key, and ``agent_command`` is
        what an agent without an entry gets. A scripted launch is handed the placeholder token whatever the token file
        holds (:func:`~autoresearch.agent.read_claude_token`, ``slot_scripted``).
    """

    model_config = ConfigDict(extra="forbid")
    watchdog_minutes: int = 30
    no_progress_hours: int = 6
    student_idle_hours: float = Field(2, gt=0)
    lab_idle_minutes: float = Field(30, gt=0)
    idle_repeat_minutes: float = Field(60, gt=0)
    stall_pause_hours: float | None = Field(None, gt=0)
    stop_grace_minutes: float = Field(10, gt=0)
    admission_min_free_gib: float = Field(4, ge=0)
    agent_folder_max_gib: float = Field(10, gt=0)
    agent_folder_max_files: int = Field(200_000, ge=1)
    nudge_min_minutes: float = Field(5, gt=0)
    agent_command: list[str] | None = None
    scripted: dict[str, ScriptedAgent] = {}

    @field_validator("scripted")
    @classmethod
    def _slots(cls, scripted: dict[str, ScriptedAgent]) -> dict[str, ScriptedAgent]:
        if bad := [
            k
            for k in scripted
            if not re.fullmatch(rf"(?:{'|'.join(ADMISSION_RANK)})|student[1-8]", k)
        ]:
            raise ValueError(
                f"scripted keys are a role or a student slot (student1 to student8), not {bad}"
            )
        return scripted

    def script_of(self, agent_id: str) -> ScriptedAgent | None:
        """Return the ``scripted`` entry of ``agent_id`` (the slot's, else the role's), or ``None`` if it runs ``claude``."""
        return self.scripted.get(agent_id.split("-")[0]) or self.scripted.get(
            role_of(agent_id)
        )


class ModelEffort(BaseModel):
    """A model id and an effort level (``lab.yaml``: ``agents.profiles.<name>.<role>``)."""

    model_config = ConfigDict(extra="forbid")
    model: str
    effort: str


class AgentsConfig(BaseModel):
    """The ``agents`` keys of ``lab.yaml`` that sessions use (spec Section 2.3).

    Other keys of the section are ignored here; the full ``lab.yaml`` model replaces this
    one.

    Attributes
    ----------
    image : str
        Agent image reference (by digest in production).
    profile : str
        The active profile.
    profiles : dict
        ``{profile: {role: ModelEffort}}``.
    overrides : dict
        ``{role or agent id: ModelEffort}``; an agent id wins over a role.
    supported_models : list[str]
        Full model ids accepted for auto mode. A model of the active profile or of an override that is not one of
        them refuses the whole section, so ``autoresearch start`` stops before any agent runs (proof S9).
    """

    model_config = ConfigDict(extra="ignore")
    image: str
    profile: str = "testing"
    profiles: dict[str, dict[str, ModelEffort]]
    overrides: dict[str, ModelEffort] = {}
    supported_models: list[str] = [
        "claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5-2",
    ]  # fmt: skip

    @model_validator(mode="after")
    def _supported(self) -> AgentsConfig:
        if self.profile not in self.profiles:
            raise ValueError(f"profile {self.profile!r} is not in profiles")
        named = {**{f"profile {self.profile}, {r}": e for r, e in self.profiles[self.profile].items()}, **{f"override {k}": e for k, e in self.overrides.items()}}  # fmt: skip
        if bad := [
            f"{where}: {e.model!r}"
            for where, e in named.items()
            if e.model not in self.supported_models
        ]:
            raise ValueError(f"models not in supported_models: {'; '.join(bad)}")
        return self

    def model_for(self, agent_id: str) -> ModelEffort:
        """Return the model and effort of an agent: its override, its role's override, or its profile's."""
        role = role_of(agent_id)
        key = (
            "stand_in" if role == "standin" else role
        )  # the role's name in lab.yaml (spec Section 2.3)
        return (
            self.overrides.get(agent_id)
            or self.overrides.get(key)
            or self.profiles[self.profile][key]  # KeyError names the missing role
        )


class ResumeRecord(BaseModel):
    """What cannot be derived about an agent (spec Section 3.4, "Resume record").

    Validated with ``strict=True`` and ``extra="forbid"`` (the model's configuration): a missing, extra or wrongly typed
    field, a session id that is not a canonical UUID, a state outside the four, or a value
    that could not be a name or a time refuses the record. The agent id and role are the
    folder name; container name, clone and home follow from it (Section 3.4, "Derived").

    Attributes
    ----------
    lab_api_agent_id : str
        The id the visible the_lab.api server gave the agent; kept nowhere else.
    session_id : str
        Claude session UUID, drawn by ``uuid.uuid4()`` here, never read from the agent's home.
    image, model, effort, profile : str
        What the session was last started with (a later ``reload`` may change them).
    state : str
        ``running``, ``paused``, ``stopped`` (``stop_reason`` ``created``: never started) or
        ``replaced``. ``stopped_at``, ``stop_reason`` and ``stopped_mid_turn`` describe the
        last recorded stop and are kept while the agent runs (the catch-up message uses them).
    stopped_mid_turn : bool
        ``True`` unless the agent confirmed that it had finished its step before the stop.
    stop_reason : str or None
        A short code (lower-case letters, digits, ``_``), never free text.
    last_event_seq : int
        Last ``state/events.jsonl`` entry the agent was told about (catch-up message, WP10).
    restarts : int
        Number of times the session was resumed.
    started_at, stopped_at : str or None
        UTC times, ``2026-12-13T05:00:00Z``.
    """

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    lab_api_agent_id: str = Field(pattern=f"^(?:{_IDENT.pattern})$")
    session_id: str
    image: str = Field(pattern=f"^(?:{_IMAGE.pattern})$")
    model: str
    effort: str
    profile: str
    state: Literal["running", "paused", "stopped", "replaced"]
    stopped_mid_turn: bool
    stop_reason: str | None = Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")
    last_event_seq: int = Field(ge=0)
    restarts: int = Field(ge=0)
    started_at: str | None = Field(pattern=_TIME)
    stopped_at: str | None = Field(pattern=_TIME)

    @field_validator("session_id")
    @classmethod
    def _canonical_uuid(cls, value: str) -> str:
        # UUID() also accepts braces, urn: and upper case.
        if str(uuid.UUID(value)) != value:
            raise ValueError("session_id must be a lower-case canonical UUID")
        return value


ATTACHED_TIMEOUT_S = 2  # the longest ``professor_attached`` waits for tmux: it runs under the lab's lock on every student request and ``lab_state``


def run_tmux(
    sockets: Path, *args: str, check: bool = True, timeout: float = 60
) -> subprocess.CompletedProcess[str]:
    """Run ``tmux -S <sockets>/tmux.sock`` with ``args`` (spec Section 1.1); output is captured.

    Targets passed in ``args`` start with ``=`` (exact match: ``lab-student1-g1`` must not
    reach ``lab-student1-g10``) and end with ``:`` where a window or pane is meant.
    """
    tmux = shutil.which("tmux")
    if tmux is None:
        raise FileNotFoundError("tmux not found on PATH")
    return subprocess.run(  # noqa: S603
        [tmux, "-S", str(sockets / "tmux.sock"), *args],
        capture_output=True, text=True, check=check, timeout=timeout,
    )  # fmt: skip


def pane_dead(sockets: Path, name: str) -> bool | None:
    """Return whether the command of tmux session ``name`` has ended, or ``None`` if there is no such session.

    A session made with ``remain-on-exit on`` keeps its dead pane, so its text can be read
    and the session must still be killed. The format is the ruled one,
    ``#{pane_dead} #{pane_dead_status}`` (``docs/sites/perlmutter.qmd`` Section 8).
    """
    done = run_tmux(sockets, "list-panes", "-t", f"={name}:", "-F", "#{pane_dead} #{pane_dead_status}", check=False)  # fmt: skip
    return None if done.returncode != 0 else done.stdout.split(" ")[0] != "0"


def role_of(agent_id: str) -> str:
    """Return an agent's role, or raise ``ValueError`` if the id is not one of Section 0's forms.

    ``postdoc``, ``student<slot 1-8>-g<generation>``, ``skeptic-<audit target>`` (a report, finding or candidate id),
    ``reviewer-RV-<n>``, ``investigator-IV-<n>`` and ``standin`` (``records.AGENT_RE``);
    at most 64 characters.
    A tmux target, a container name, a path and a URL are all built from this string, so
    nothing else (no ``.``, ``:``, ``/``, space or line break) is accepted.
    """
    if len(agent_id) > _MAX_ID or not _AGENT_ID.fullmatch(agent_id):
        raise ValueError(f"bad agent id {agent_id!r}")
    return re.match(r"[a-z]+", agent_id)[0]  # type: ignore[index]


def admission_order(agent_ids: Iterable[str]) -> list[str]:
    """Return ``agent_ids`` in admission order: postdoc, reviewers, skeptics and investigators, students.

    Ties go by id. Ref: interface specification Section 9, step 12; Plan L787.
    """
    return sorted(agent_ids, key=lambda i: (ADMISSION_RANK[role_of(i)], i))


def free_memory_gib(
    meminfo: Path = Path("/proc/meminfo"),
    proc_cgroup: Path = Path("/proc/self/cgroup"),
    cgroup_root: Path = Path("/sys/fs/cgroup"),
) -> float:
    """Return the memory the owner's sessions can still use, in GiB.

    The smaller of two kinds of number: ``MemAvailable`` of ``/proc/meminfo`` ("an estimate of
    how much memory is available for starting new applications, without swapping", Linux
    ``Documentation/filesystems/proc.rst``), and the headroom of every memory limit from this
    process's cgroup up to the root of the cgroup tree,
    ``memory.max - (memory.current - inactive_file)`` (Linux
    ``Documentation/admin-guide/cgroup-v2.rst``; subtracting inactive file cache is the
    working-set convention of Kubernetes' kubelet). A process is killed when *any* ancestor
    reaches its limit, so the tightest headroom counts. On Perlmutter's login nodes a cgroup
    limit binds: ``MemAvailable`` counts the whole node (about 375 GiB) while all of one user's
    processes share 30 GiB (measured 2026-12-13; Plan "Login-node memory"). The cgroup comes from
    ``/proc/self/cgroup`` (the ``0::<path>`` line of cgroup v2), not from a fixed folder, because
    the user's slice, session scope or a service may carry the limit.

    Parameters
    ----------
    meminfo : pathlib.Path
        The ``meminfo`` file.
    proc_cgroup : pathlib.Path
        The process's cgroup file. Without a ``0::`` line (cgroup v1) or without the file,
        only ``MemAvailable`` counts.
    cgroup_root : pathlib.Path
        Where the cgroup tree is mounted. A level without a ``memory.max`` file (no memory
        controller there) or with ``max`` has no limit.

    Raises
    ------
    RuntimeError
        If ``MemAvailable`` cannot be read, or a level has a limit that cannot be read or
        whose usage cannot be read: a session must not start on a guess.
    """
    match = re.search(r"^MemAvailable:\s+(\d+) kB$", meminfo.read_text(), re.M)
    if match is None:
        raise RuntimeError(f"{meminfo} has no MemAvailable line")
    free = int(match[1]) / 2**20  # the kernel's "kB" are KiB
    try:
        entry = next((line[3:] for line in proc_cgroup.read_text().splitlines() if line.startswith("0::")), None)  # fmt: skip
    except FileNotFoundError:
        return free
    if entry is None:
        return free
    level = cgroup_root / posixpath.normpath("/" + entry).strip(
        "/"
    )  # never a ".." out of the mount
    while True:
        try:
            limit = (level / "memory.max").read_text().strip()
        except FileNotFoundError:  # no memory controller at this level
            limit = "max"
        except OSError as error:
            raise RuntimeError(
                f"{level}/memory.max cannot be read ({error})"
            ) from error
        if limit != "max":
            try:
                used = int((level / "memory.current").read_text())
                inactive = re.search(r"^inactive_file (\d+)$", (level / "memory.stat").read_text(), re.M)  # fmt: skip
                free = min(free, (int(limit) - used + int(inactive[1] if inactive else 0)) / 2**30)  # fmt: skip
            except (OSError, ValueError) as error:
                raise RuntimeError(f"{level}: a memory limit is set but it or its usage cannot be read ({error})") from error  # fmt: skip
        if level == cgroup_root or not level.is_relative_to(cgroup_root):
            return free
        level = level.parent


@dataclass
class Sessions:
    """The agents of one lab instance: create, start, stop, replace, and read their records.

    Parameters
    ----------
    lab : str
        ``lab.instance``; names every tmux session and container (``<lab>--<agent id>``).
    state : pathlib.Path
        ``<pa>/private/<lab>/state``; holds ``agents/<id>/{resume.json,proxy_token}``.
    root : pathlib.Path
        ``paths.scratch`` (``<sa>/labs/<lab>``): ``agents/<id>/{clone,home}``, ``claude-code/`` and,
        in a stand-in lab, ``standin/{home,inbox}`` (spec Section 1.2).
    sockets : pathlib.Path
        The sockets folder: ``tmux.sock``, ``env/`` and ``agents/<id>/`` (spec Section 1.2).
    podman_scratch : pathlib.Path
        ``containers.podman_scratch``; see :func:`autoresearch.trial.podman_env`.
    agents : AgentsConfig
    config : LabManagerConfig
    agent_flags : Sequence[str]
        The site file's ``containers.agent_flags``.
    claude_token : pathlib.Path
        The mode-600 file holding the Claude token (``<pa>/private/secrets/claude_token``).
    role_dir : pathlib.Path
        Holds ``<role>.md``, the role prompt of each role.
    mounts : Mapping[str, pathlib.Path]
        Read-only mounts, container path to host path (hooks, notebook, library, the site
        hook). Must contain :data:`MIRROR_MOUNT`: its host path is also where clones come from.
    api : httpx.Client
        Client of the visible the_lab.api server with the admin login (``base_url`` and
        authentication set; Unix-socket transport in production).
    standin_password : pathlib.Path or None
        The mode-600 file holding the stand-in professor's console password in plain text
        (``<private>/secrets/standin_console_password``; the console keeps only its hash), given to
        the stand-in's container as ``STANDIN_CONSOLE_PASSWORD``. Needed to start the stand-in.
    stopping : threading.Event
        Set by the lab manager at shutdown; ends the waits of :meth:`start_in_order`.
    folder_over : dict[str, str]
        Agents whose clone and home hold more than ``agent_folder_max_gib`` or
        ``agent_folder_max_files``, each with the text that tells the agent what to do. Written
        by the watchdog (:mod:`autoresearch.control`); read by ``lab_state`` and by the gate of
        ``submit_trial``. Kept in memory: the next watchdog cycle finds the agents again.
    """

    lab: str
    state: Path
    root: Path
    sockets: Path
    podman_scratch: Path
    agents: AgentsConfig
    config: LabManagerConfig
    agent_flags: Sequence[str]
    claude_token: Path
    role_dir: Path
    mounts: Mapping[str, Path]
    api: httpx.Client
    also_refused: Sequence[
        Path
    ] = ()  # further host paths a scripted role file may not lie in (``agent_reachable_paths``)
    standin_password: Path | None = None
    stopping: threading.Event = field(default_factory=threading.Event)
    folder_over: dict[str, str] = field(default_factory=dict)
    idle_since: dict[str, float] = field(default_factory=dict)
    nudged: dict[str, float] = field(default_factory=dict)
    # agents whose lab tool server listed its tools since their last start (``lab_tools.make_handler``'s ``on_list``): one
    # that is idle and not here ran its turn without lab tools, and ``Control.wake`` starts it again (D-112)
    tools_listed: set[str] = field(default_factory=set)
    winding_down: dict[str, threading.Event] = field(default_factory=dict)
    # Wired by ``lab_manager.serve`` (WP10, R-VIEW): lines of ``state/events.jsonl`` after ``last_event_seq`` that the
    # catch-up message adds; ``(agent id, last_event_seq) -> lines``.
    catch_up_events: Callable[[str, int], Sequence[str]] = lambda *_: ()
    lab_tools: frozenset[str] = (
        frozenset()
    )  # wired by ``lab_manager.serve``: the lab tools' names (``refusals``)
    podman: str = field(init=False)
    _locks: dict[str, threading.RLock] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        if not LAB_NAME.fullmatch(self.lab):
            raise ValueError(
                f"bad lab instance {self.lab!r}; it must match {LAB_NAME.pattern}"
            )
        if MIRROR_MOUNT not in self.mounts:
            raise ValueError(f"mounts must contain {MIRROR_MOUNT}")
        # An absolute path: tmux runs it under ``env -i``.
        podman = shutil.which("podman-hpc")
        if podman is None:
            raise FileNotFoundError("podman-hpc must be on PATH")
        self.podman = podman

    # ------------------------------------------------------------------ records and paths

    def session_name(self, agent_id: str) -> str:
        """Return the tmux session and container name of an agent (spec Section 1.1)."""
        role_of(agent_id)
        return lab_name(self.lab, agent_id)

    def read_record(self, agent_id: str) -> ResumeRecord:
        """Read and validate an agent's resume record.

        Raises
        ------
        ResumeRecordError
            If the file is missing, over 64 KiB, not valid JSON, or fails :class:`ResumeRecord`.
        ValueError
            If ``agent_id`` is not an agent id.
        """
        role_of(agent_id)
        path = self.state / "agents" / agent_id / "resume.json"
        try:
            with path.open("rb") as handle:
                data = handle.read(_RECORD_MAX_BYTES + 1)
            if len(data) > _RECORD_MAX_BYTES:
                raise ValueError("record is too large")
            return ResumeRecord.model_validate_json(data)
        except (OSError, ValueError) as error:
            raise ResumeRecordError(f"{path}: {error}") from error

    def _write(
        self, agent_id: str, record: ResumeRecord, **changes: object
    ) -> ResumeRecord:
        """Write ``record`` with ``changes`` applied (validated again) and return it.

        A change of ``state`` must be one of :data:`TRANSITIONS`.
        """
        new = ResumeRecord.model_validate(
            record.model_copy(update=changes).model_dump()
        )
        if "state" in changes and new.state not in TRANSITIONS[record.state]:
            raise ValueError(
                f"{agent_id}: {record.state} -> {new.state} is not allowed"
            )
        write_durable(
            self.state / "agents" / agent_id / "resume.json",
            new.model_dump_json(indent=2) + "\n",
        )
        return new

    def work_dir(self, agent_id: str) -> Path:
        """Return the scratch folder of an agent: ``agents/<id>`` (``clone``, ``home``), or ``standin`` (``home``, ``inbox``)."""
        return self.root / ("standin" if role_of(agent_id) == "standin" else f"agents/{agent_id}")  # fmt: skip

    def proxy_agent(self, agent_id: str) -> Agent:
        """Return the proxy's view of an agent: id, role, proxy token and the_lab.api id (not for the stand-in, which has no proxy socket)."""
        role = role_of(agent_id)  # first: the id becomes part of a path
        if role == "standin":
            raise ValueError("the stand-in has no proxy socket")
        token = (self.state / "agents" / agent_id / "proxy_token").read_text().strip()
        return Agent(agent_id, role, token, self.read_record(agent_id).lab_api_agent_id)

    def _lock(self, agent_id: str) -> threading.RLock:
        return self._locks.setdefault(agent_id, threading.RLock())

    # ------------------------------------------------------------------------- lifecycle

    def create(self, agent_id: str, checkout: Sequence[str] = ()) -> ResumeRecord:
        """Make a new agent: folders, proxy token, clone of the mirror, registration, record.

        ``checkout`` (a checker's, spec Sec. 5.5.1 and 1.3: the skeptic's clone is at the audited commit, the reviewer's on
        ``review/<RV id>`` at the head of its range) is the arguments of a ``git checkout`` run in the new clone before
        it is moved into place, so a crash leaves no clone at the wrong commit.

        The stand-in professor has no proxy token and no clone (spec Section 1.3): only its
        ``standin/home`` and ``standin/inbox`` folders, a registration (unused: it holds no
        credential for it) and the record. The record is written last, in state ``stopped`` with ``stop_reason`` ``created``
        (never started). A failure before it deletes the registration. A crash before it leaves folders and the proxy token, which a repeated call
        reuses, and a clone, which it removes and makes again (at the head of the mirror of that call); at worst one the_lab.api registration is
        left unused (the server allows 64: :meth:`deregister` and the cold start keep the registry small).

        Raises
        ------
        FileExistsError
            If the agent has a record already.
        """
        model, standin = self.agents.model_for(agent_id), role_of(agent_id) == "standin"
        folder, work = self.state / "agents" / agent_id, self.work_dir(agent_id)
        if (folder / "resume.json").exists():
            raise FileExistsError(f"{agent_id} exists")
        for path in (
            folder.parent,
            work.parent,
            folder,
            work,
            *([work / "inbox"] if standin else [self.sockets / "agents" / agent_id]),
        ):
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
            path.chmod(0o700)  # an earlier folder may have been made with another mode
        if not standin and not (folder / "proxy_token").exists():
            write_durable(folder / "proxy_token", secrets.token_hex(32), 0o600)
        # Registered before the clone, so a refusal (the server's cap) leaves no clone. A clone left by a crash or by an older version has no
        # record, so it is made again at the head of the mirror of this try, never reused at an old commit.
        api_id = self._register(role_of(agent_id))
        try:
            if not standin:
                for leftover in ("clone", "clone.partial"):
                    if (work / leftover).exists():
                        shutil.rmtree(work / leftover)
                partial = work / "clone.partial"
                # --no-hardlinks: a hard link would let the agent, who owns its clone, change an
                # object file of the mirror. origin then names the mirror as the agent sees it.
                lab_git(work, "clone", "--no-hardlinks", "--no-tags", str(self.mounts[MIRROR_MOUNT]), partial.name)  # fmt: skip
                lab_git(partial, "remote", "set-url", "origin", MIRROR_MOUNT)
                partial.chmod(0o700)  # git clone follows the umask
                if checkout:
                    lab_git(partial, "checkout", "--quiet", *checkout)
                partial.rename(
                    work / "clone"
                )  # beside, then rename: a crash leaves no half clone
            (work / "home").mkdir(mode=0o700, exist_ok=True)
            record = ResumeRecord(
                lab_api_agent_id=api_id, session_id=str(uuid.uuid4()),
                image=self.agents.image, model=model.model, effort=model.effort,
                profile=self.agents.profile, state="stopped", stopped_mid_turn=False,
                stop_reason="created", last_event_seq=0, restarts=0, started_at=None, stopped_at=None,
            )  # fmt: skip
            write_durable(
                folder / "resume.json", record.model_dump_json(indent=2) + "\n"
            )
        except BaseException:  # whatever fails before the record: no registration is left that no record names
            if not (
                folder / "resume.json"
            ).exists():  # a record that was written keeps its id; the next start re-registers it if need be
                self.deregister(api_id, best_effort=True)
            raise
        return record

    def _register(self, role: str, known: str | None = None) -> str:
        """Return a the_lab.api id for ``role``: ``known`` if the server has it, else a registration.

        Spec Section 6, "Registration": role given, ``pid`` and ``host`` left null, so
        start-up pruning never retires the entry. An id the server lost is re-registered
        with ``resume_agent_id``; if the server does not know it at all, with a new id.
        """
        if known and self.api.get(f"/api/v1/agents/{known}").status_code == 200:
            return known
        reply = None
        if known:
            reply = self.api.post(
                "/api/v1/agents/register", json={"role": role, "resume_agent_id": known}
            )
        if reply is None or reply.status_code == 404:
            reply = self.api.post("/api/v1/agents/register", json={"role": role})
        reply.raise_for_status()
        return reply.json()["agent_id"]

    def ensure_registered(self, agent_id: str) -> ResumeRecord:
        """Make sure the visible server knows the agent (cold-start step 9); update its record if the id changed."""
        with self._lock(agent_id):
            record = self.read_record(agent_id)
            api_id = self._register(role_of(agent_id), record.lab_api_agent_id)
            return (
                record
                if api_id == record.lab_api_agent_id
                else self._write(agent_id, record, lab_api_agent_id=api_id)
            )

    def deregister(self, api_id: str, *, best_effort: bool = False) -> None:
        """Delete a registration of the visible server (``DELETE /api/v1/agents/<id>``); an id it does not know (404) is fine.

        The server keeps an agent's messages and threads (its registry holds only the live agents), so a finished agent's posts stay readable.
        The worktree and branch that registration made are removed too, so that a deregistration leaves nothing behind.
        ``best_effort`` logs a failure instead of raising it: the registration of a finished agent is then deleted by the next cold start (step 9).
        """
        try:
            # The server keeps an agent's worktree and ``agent_init_<id>`` branch unless told not to; the lab never uses them (spec Sec. 6).
            reply = self.api.delete(f"/api/v1/agents/{api_id}", params={"keep_worktree": "false", "keep_branch": "false"})  # fmt: skip
            if reply.status_code != 404:
                reply.raise_for_status()
        except httpx.HTTPError as error:
            if not best_effort:
                raise
            logger.warning("%s: its registration was not deleted (%s); the next cold start tries again", api_id, error)  # fmt: skip

    def lab_manager_api_id(self) -> str:
        """Register the ``lab_manager`` identity on the visible server once; return its id.

        The identity posts the lab's own messages (spec Section 6; WP10). Its id is kept in
        ``state/lab_manager_api_id``; at a cold start a missing id is registered again
        (Section 9, step 9), like an agent's.
        """
        path = self.state / "lab_manager_api_id"
        known = path.read_text().strip() if path.exists() else None
        if known is not None and not _IDENT.fullmatch(known):  # it goes into a URL
            raise ValueError(
                "state/lab_manager_api_id does not hold a the_lab.api id"
            )  # no absolute path: a command may answer with this text
        api_id = self._register("lab_manager", known)
        if api_id != known:
            write_durable(path, api_id + "\n", 0o600)
        return api_id

    def advance_events(self, agent_id: str, seq: int) -> None:
        """Record that the agent has been told of the journal up to ``seq`` (``last_event_seq``); never moves it back.

        Never waits for the agent's lock: ``stop``, ``replace`` and ``start`` hold it for the whole wind-down or
        start, and the caller is the agent's own ``post_tool`` hook, which runs under the lab's lock. A hook that
        waited would keep the agent from calling ``wound_down`` until the stop was over and freeze every other
        agent's tools meanwhile (dress rehearsal, 15 Dec 2026). If the lock is busy the cursor stays and the
        news is told again at the next tool call.
        """
        lock = self._lock(agent_id)
        if not lock.acquire(blocking=False):
            return
        try:
            record = self.read_record(agent_id)
            if seq > record.last_event_seq:
                self._write(agent_id, record, last_event_seq=seq)
        finally:
            lock.release()

    def catch_up_text(self, agent_id: str) -> str:
        """Return the catch-up message of a resumed agent: at most 8 KiB, plain text.

        Built from the resume record (when and why the session was last stopped, whether
        mid-turn, how often it was resumed) and, through the ``catch_up_events`` hook, the
        events after ``last_event_seq``. Served by ``GET /lab/v1/hooks/session_start`` to the
        ``SessionStart`` hook of source ``resume`` (spec Section 5.4; review R3-13).
        """
        record = self.read_record(agent_id)
        lines = [
            f"[lab] Your session was resumed by the lab manager (resume number {record.restarts})."
        ]
        if record.stopped_at:
            lines.append(
                f"The last recorded stop was at {record.stopped_at} (reason: {record.stop_reason}); "
                + (
                    "you may have been in the middle of a step."
                    if record.stopped_mid_turn
                    else "you had finished your step."
                )
            )
        lines += list(self.catch_up_events(agent_id, record.last_event_seq))[
            -20:
        ]  # the newest 20
        lines.append("Call mcp__lab__lab_state to see where things stand.")
        return "\n".join(lines).encode()[:8192].decode(errors="ignore")

    def postdoc_clients(self, timeout: float = 60) -> list[int]:
        """Return the time of the last keyboard input (epoch seconds) of each tmux client attached to the postdoc's session: the one place that knows who is attached (spec Sec. 3.2; ``autoresearch attach <private repo> postdoc``)."""
        out = run_tmux(self.sockets, "list-clients", "-t", f"={self.session_name('postdoc')}", "-F", "#{client_activity}", check=False, timeout=timeout)  # fmt: skip
        return [int(t) for t in out.stdout.split() if t.isdigit()]

    def professor_attached(self) -> bool:
        """Return whether a terminal is attached to the postdoc's session, that is, the professor is in session with it (Plan L146); any failure, a tmux that does not answer in :data:`ATTACHED_TIMEOUT_S` seconds included, reads as not attached (logged). Called under the lab's lock, so it must not wait long."""
        try:
            return bool(self.postdoc_clients(ATTACHED_TIMEOUT_S))
        except (OSError, RuntimeError, subprocess.SubprocessError) as error:
            logger.warning(
                "professor_attached read nothing (%s: %s)", type(error).__name__, error
            )
            return False

    def professor_typed(self, events: Path | None = None) -> list[str]:
        """Return what the professor typed to the postdoc in the last :data:`PROFESSOR_WINDOW_S` seconds, oldest first (spec Sec. 3.2, ``professor_present``).

        Any failure reads as nothing typed (``[]``, logged), so an item then stays the postdoc's. Only the last
        :data:`PROFESSOR_TAIL_BYTES` of a file are read.

        * **Stand-in lab** (``events`` given: ``state/events.jsonl``): the ``text`` of each ``relay.sent`` event of the window.
          Tmux clients are the owner's and are ignored.
        * **Owner's lab** (``events`` is ``None``): only if a tmux client of ``<lab>--postdoc`` had keyboard input in the window
          (``#{client_activity}``, measured in S10: it moves on a client's keys and not on output, ``resize-window`` or
          ``send-keys``, which is how the lab types); then every entry of the postdoc's current transcript
          (``<home>/.claude/projects/*/<session id>.jsonl``) that Claude Code marks ``origin.kind == "human"`` with a string
          ``message.content``, which is typed text (tool results, where students' text arrives, have list content). The lab's
          own prompts carry the same mark, so they are left out: every text that starts with ``[lab]`` (the wind-down and
          replace texts of :mod:`autoresearch.control`, the resume message) and :data:`~autoresearch.agent.FIRST_PROMPT`.
          (A student's :data:`~autoresearch.agent.HANDOFF_PROMPT` never reaches the postdoc.)
        """
        now = time.time()

        def recent(stamp: object) -> bool:
            try:
                age = now - datetime.fromisoformat(stamp).timestamp()  # type: ignore[arg-type]
                return (
                    0 <= age <= PROFESSOR_WINDOW_S
                )  # a time in the future is not recent
            except (TypeError, ValueError):
                return False

        try:
            if events is not None:
                return [e["data"]["text"] for e in tail_jsonl(events, PROFESSOR_TAIL_BYTES) if e.get("event") == "relay.sent" and recent(e.get("at"))]  # fmt: skip
            if not any(now - t <= PROFESSOR_WINDOW_S for t in self.postdoc_clients()):
                return []
            record = self.read_record("postdoc")
            transcript = next(iter((self.work_dir("postdoc") / "home").glob(f".claude/projects/*/{record.session_id}.jsonl")), None)  # fmt: skip
            # One damaged entry is skipped, not all; a compaction summary or other entry Claude Code writes itself is left out.
            typed = [
                m["content"] for e in (tail_jsonl(transcript, PROFESSOR_TAIL_BYTES) if transcript else [])
                if e.get("type") == "user" and e.get("origin") == {"kind": "human"} and recent(e.get("timestamp"))
                and not any(e.get(k) for k in CLAUDE_OWN_ENTRY)
                and isinstance(m := e.get("message"), dict) and isinstance(m.get("content"), str)
            ]  # fmt: skip
            return [
                t
                for t in typed
                if t != FIRST_PROMPT and not t.lstrip().startswith("[lab]")
            ]
        except (
            OSError,
            RuntimeError,
            ValueError,
            KeyError,
            TypeError,
            subprocess.SubprocessError,
        ) as error:  # ResumeRecordError is a RuntimeError
            logger.warning(
                "professor_typed read nothing (%s: %s)", type(error).__name__, error
            )
            return []

    def is_running(self, agent_id: str) -> bool:
        """Return whether the agent's tmux session exists and its command is still running."""
        return pane_dead(self.sockets, self.session_name(agent_id)) is False

    def start(
        self,
        agent_id: str,
        prompt: str | None = None,
        *,
        restart_reason: str | None = None,
        keep_record: bool = False,
    ) -> ResumeRecord:
        """Start the agent's session: new (``--session-id``) or resumed (``--resume``), with a first message.

        Steps, each before the next: (1) admission: free memory must be at least
        ``admission_min_free_gib``; (2) check the token and write the mode-600 env file; (3) end any
        session or container of this name (one that a crashed lab manager left, or the one a restart replaces), so that
        no old ``claude`` can still write its transcript; (4) decide new or resumed from whether Claude's transcript
        ``home/.claude/projects/*/<session id>.jsonl`` exists (a yes or no only; nothing in
        the home is read), because ``--session-id`` on an existing session and ``--resume`` on
        a missing one are both errors; (5) build the command
        with :func:`autoresearch.agent.agent_run_command`, which refuses a tampered record's
        values (the old session is then already ended, and the watchdog revives it); (6) write the
        record (``running``); (7) start the tmux
        session with the container as its command, retrying podman's transient
        network-helper failure, and delete the env file once the container runs (or the
        start failed).

        The model, effort and image are the current configuration's, and are written to the
        record. A failed start leaves the record ``stopped`` with ``stop_reason``
        ``start_failed``.

        Parameters
        ----------
        prompt : str or None
            The first message (``claude``'s positional argument, G24); ``None``: the pointer to the handoff note of the student's predecessor if its
            conversation has not begun (no transcript yet: a first start, or the retry of one that failed) and the predecessor wrote one (``state/agents/<predecessor>/handoff``), else the default of :func:`autoresearch.agent.agent_run_command`.
        restart_reason : str or None
            Given by :meth:`nudge` for a restart of a session that ended its turn (a record that says
            ``running`` is otherwise a crash of the lab manager: ``lab_restart``, mid-turn).
        keep_record : bool
            Launch without touching the record, whatever its state: the nudge of an agent that is being wound down
            (:meth:`nudge`), whose ``stopped`` or ``replaced`` record already says what follows the wind-down.

        Raises
        ------
        AdmissionDelayed
            If free memory is below the limit; nothing was changed.
        ValueError
            If the record's state cannot start (``replaced``), or an argument is refused by
            ``agent_run_command`` (a tampered record); nothing was started (the old session, if any, is already ended; the watchdog revives it).
        SessionStartError
            If the container did not come up in :data:`START_ATTEMPTS` tries.
        ResumeRecordError
            If the record is missing or invalid.
        """
        with self._lock(agent_id):
            record = self.read_record(agent_id)
            if not keep_record and "running" not in TRANSITIONS[record.state]:
                raise ValueError(f"{agent_id} is {record.state} and cannot start")
            free = free_memory_gib()
            if free < self.config.admission_min_free_gib:
                raise AdmissionDelayed(
                    f"{free:.2f} GiB free, {self.config.admission_min_free_gib} needed"
                )
            model, name = self.agents.model_for(agent_id), self.session_name(agent_id)
            work, standin = self.work_dir(agent_id), role_of(agent_id) == "standin"
            env_file = self.sockets / "env" / f"{agent_id}.env"
            script = self.config.script_of(agent_id)
            command = script.command if script else self.config.agent_command
            role_file, refused = self.role_dir / f"{role_of(agent_id)}.md", None
            if script:
                try:
                    role_file = script.check_role_file(agent_reachable_paths(self.root, self.sockets, self.mounts, self.claude_token, self.state, self.also_refused))  # fmt: skip
                except (
                    OSError,
                    ValueError,
                ) as error:  # carried out below, where a container that does not come up fails
                    refused = error
            token = read_claude_token(
                self.claude_token,
                real_claude=command is None,
                slot_scripted=script is not None,
            )
            env_file.parent.mkdir(mode=0o700, exist_ok=True)
            env_file.unlink(missing_ok=True)
            if standin:  # spec Section 1.3, stand-in row: its own mounts, no proxy socket, clone or MCP
                if self.standin_password is None:
                    raise ValueError("the stand-in needs standin_password")
                (self.sockets / "standin").mkdir(
                    mode=0o700, exist_ok=True
                )  # the console and relay sockets are made here
                (work / "inbox").mkdir(mode=0o700, exist_ok=True)
                mounts = {NOTEBOOK_MOUNT: self.mounts[NOTEBOOK_MOUNT], "/run/lab/standin": self.sockets / "standin", "/lab/inbox": work / "inbox"}  # fmt: skip
                # root: the lab's private repository, the parent of ``state`` (``<private>/state``); the file is ``<private>/secrets/standin_console_password`` (``console.draw_standin_password``)
                secret = {"STANDIN_CONSOLE_PASSWORD": check_private(self.standin_password, root=self.state.parent).read_text().strip()}  # fmt: skip
            else:
                mounts, secret = (
                    self.mounts,
                    {"THE_LAB_PASSWORD": self.proxy_agent(agent_id).token},
                )
            try:
                if standin:  # its working folder, in its home (``agent.STANDIN_DESK``), which it reads as a working folder too
                    (work / "home" / Path(STANDIN_DESK).name).mkdir(exist_ok=True)
                    folder = (
                        work / "home" / ".claude"
                    )  # it has no managed settings (``agent.READ_DIRS``)
                    folder.mkdir(exist_ok=True)
                    # The stand-in writes its home: never follow a link it made. The folder is opened without following one and the
                    # file read and replaced relative to that handle, so no link can appear in between. Claude Code writes this file
                    # too (its theme), so the folders are added to what is there (the first live run, 17 Dec 2026).
                    try:
                        home_fd = os.open(
                            folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
                        )
                    except OSError as error:
                        raise ValueError(
                            f"{folder} is a symbolic link or not a folder"
                        ) from error
                    try:
                        try:
                            # Never blocks on a pipe the stand-in made, and reads a regular file of bounded size only.
                            with os.fdopen(os.open("settings.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=home_fd), "rb") as handle:  # fmt: skip
                                info = os.fstat(handle.fileno())
                                if (
                                    not stat.S_ISREG(info.st_mode)
                                    or info.st_size > _RECORD_MAX_BYTES
                                ):
                                    raise ValueError(
                                        "not a regular file of at most 64 KiB"
                                    )
                                user = json.loads(handle.read(_RECORD_MAX_BYTES + 1))
                        except FileNotFoundError:
                            user = {}
                        dirs = user.setdefault("permissions", {}).setdefault(
                            "additionalDirectories", []
                        )
                        stops = user.setdefault("hooks", {}).setdefault("Stop", [])
                        hook = {
                            "hooks": [STANDIN_STOP_HOOK]
                        }  # the stand-in's stop time (D-091)
                        missing = [d for d in (*READ_DIRS, AGENT_HOME) if d not in dirs]
                        if missing or hook not in stops:
                            dirs += missing
                            stops += [hook] if hook not in stops else []
                            temporary = f".settings.json.{secrets.token_hex(4)}"
                            with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=home_fd), "w") as handle:  # fmt: skip
                                json.dump(user, handle, indent=2)
                            os.replace(
                                temporary,
                                "settings.json",
                                src_dir_fd=home_fd,
                                dst_dir_fd=home_fd,
                            )  # a link there is replaced, never followed
                    except (
                        OSError,
                        ValueError,
                        AttributeError,
                        TypeError,
                        RecursionError,
                    ) as error:  # a link (ELOOP), or a file that is not a settings object
                        raise ValueError(
                            f"{folder}/settings.json: not a plain settings file the lab can add its folders to ({error})"
                        ) from error
                    finally:
                        os.close(home_fd)
                write_first_run_state(
                    work / "home", Path(STANDIN_DESK if standin else WORK_DIR)
                )
                write_env_file(env_file, {"CLAUDE_CODE_OAUTH_TOKEN": token, **secret})
                # End any session or container of this name (a crashed lab manager's, or the one this start replaces) before
                # deciding, so that no old ``claude`` can write its transcript after the decision (``--session-id`` of a session
                # that exists is refused: "already in use").
                self.idle_since.pop(agent_id, None)
                self.tools_listed.discard(agent_id)
                self.end(agent_id)
                resume = any(
                    (work / "home").glob(
                        f".claude/projects/*/{record.session_id}.jsonl"
                    )
                )
                if (
                    prompt is None and not resume
                ):  # a student whose conversation has not begun (its first start, or a retry after ``start_failed``), whoever starts it (``replace``, the queue, the cold start): its predecessor's handoff note, if one wrote it (``FlowTools.write_handoff``)
                    prompt = next((HANDOFF_PROMPT.format(notebook=NOTEBOOK_MOUNT, note=m.read_text()) for m in (self.state / "agents").glob("*/handoff") if self.successor(m.parent.name) == agent_id), None)  # fmt: skip
                argv = agent_run_command(
                    image=self.agents.image, name=name, agent_id=agent_id, model=model.model,
                    effort=model.effort, session_id=record.session_id, resume=resume,
                    prompt=prompt, agent_flags=self.agent_flags, env_file=env_file, home=work / "home",
                    clone=None if standin else work / "clone",
                    socket_dir=None if standin else self.sockets / "agents" / agent_id,
                    managed_dir=None if standin else self.root / "claude-code",
                    role_file=role_file,
                    read_only_mounts=mounts, command=command,
                )  # fmt: skip
                if not keep_record:
                    # A record that says ``running`` is a session the lab manager lost (a crash):
                    # that is the last stop, mid-turn, and the catch-up message must say so.
                    # Otherwise "created" is no longer true after the first start.
                    stop = (
                        {"stop_reason": restart_reason or "lab_restart", "stopped_at": utc_now(), "stopped_mid_turn": restart_reason is None}
                        if record.state == "running"
                        else {"stop_reason": record.stop_reason if record.started_at else None}
                    )  # fmt: skip
                    record = self._write(
                        agent_id, record, state="running", image=self.agents.image, model=model.model,
                        effort=model.effort, profile=self.agents.profile,
                        started_at=record.started_at or utc_now(), restarts=record.restarts + resume,
                        **stop,
                    )  # fmt: skip
                # Launch. On failure the record must not claim a session that is not there.
                try:
                    if refused:  # fails like any container that did not come up: the owner's log has the reason, an event must not say that this slot is scripted
                        logger.error(
                            "%s: its scripted role file is refused: %s",
                            agent_id,
                            refused,
                        )
                        raise start_failure(name, 1, NOT_UP) from refused
                    self._launch(name, argv)
                except Exception:
                    if not keep_record:
                        self._write(agent_id, record, state="stopped", stop_reason="start_failed", stopped_at=utc_now())  # fmt: skip
                    raise
            finally:
                env_file.unlink(missing_ok=True)
            return record

    def _launch(self, name: str, argv: list[str]) -> None:
        """Run the container as the command of a new tmux session; return when the container runs.

        The command is ``env -i sh -c 'trap "" HUP; exec env -i "$@"' sh <cleaned environment> podman-hpc run ...``: tmux would
        otherwise hand the container tool its own environment (podman-hpc mounts host
        folders from ``MOUNT_*`` variables; ``docs/sites/perlmutter.qmd`` section 3). The client starts with
        SIGHUP ignored, which its children keep, and the agent's ``--sig-proxy=false`` keeps podman from catching
        it again (D-216: the site's mount program left an unmount step in the pane's process group, which that
        SIGHUP killed; the lab's own mount program leaves none (D-218), and the client still ends only with its container).
        ``remain-on-exit`` keeps a dead pane, so its text (the podman error) can be read
        before the session is removed. A failure whose text contains :data:`TRANSIENT_START_FAILURE` is
        tried again, up to :data:`START_ATTEMPTS` times in all.
        """
        env = [
            f"{key}={value}" for key, value in podman_env(self.podman_scratch).items()
        ]
        command = ["/usr/bin/env", "-i", "/bin/sh", "-c", 'trap "" HUP; exec /usr/bin/env -i "$@"', "sh", *env, self.podman, *argv[1:]]  # fmt: skip
        for attempt in range(1, START_ATTEMPTS + 1):
            run_tmux(
                self.sockets, "new-session", "-d", "-s", name, "--", *command,
                ";", "set-option", "-w", "-t", f"={name}:", "remain-on-exit", "on",
            )  # fmt: skip
            deadline = time.monotonic() + START_TIMEOUT_S
            text = NOT_UP
            while time.monotonic() < deadline:
                # "running", not merely existing: a start that fails in the network helper
                # creates the container first ("created", then removed by --rm; measured). `ps`, not
                # `container inspect`: inspect fails on a login node other than the one that built the
                # image ("getting graph driver info"; measured 16 Dec 2026, perlmutter.qmd Section 16).
                if container_state(name, self.podman, podman_env(self.podman_scratch)) == "running":  # fmt: skip
                    return
                if pane_dead(self.sockets, name) is not False:  # the command has ended
                    text = run_tmux(self.sockets, "capture-pane", "-p", "-t", f"={name}:", check=False).stdout.strip()  # fmt: skip
                    break
                time.sleep(START_POLL_S)
            self._end_session(
                name
            )  # a client still mounting the image after START_TIMEOUT_S is ended like any other (D-117)
            if TRANSIENT_START_FAILURE not in text or attempt == START_ATTEMPTS:
                raise start_failure(name, attempt, text)
            logger.warning(
                "%s: transient start failure, trying again: %s", name, text[-200:]
            )

    def end(self, agent_id: str) -> None:
        """End the agent's container and its tmux session (:meth:`_end_session`); both may be absent."""
        self._end_session(self.session_name(agent_id))

    def _end_session(self, name: str) -> None:
        """End container ``name`` (SIGTERM, then SIGKILL after :data:`TERM_SECONDS`) and the tmux session that runs it.

        The session is killed only once its ``podman run`` client has exited (its pane is dead or gone), or after
        :data:`CLIENT_EXIT_S`: the client unmounts the container's file system as it exits (before D-218, also the image's
        ``squashfuse_ll`` mount), and a session killed at once left them mounted. On one login node 752 such mounts made every file read slow, a score
        took up to 9 minutes and a Python import 14 s against 0.5 s (live run, 21 Dec 2026; D-117). A client still alive
        then (one still starting its container, so there was none to remove) ignores the SIGHUP of ``kill-session``
        (D-216), so it is sent SIGTERM itself, not its process group, and its container is removed again.
        """
        remove_container(name, self.podman, podman_env(self.podman_scratch))
        deadline = time.monotonic() + CLIENT_EXIT_S
        while (
            alive := pane_dead(self.sockets, name) is False
        ) and time.monotonic() < deadline:
            time.sleep(START_POLL_S)
        if alive:
            pane = run_tmux(self.sockets, "list-panes", "-t", f"={name}:", "-F", "#{pane_pid}", check=False)  # fmt: skip
            if pane.returncode == 0 and pane.stdout.strip().isdigit():
                with contextlib.suppress(ProcessLookupError):  # it ended meanwhile
                    os.kill(int(pane.stdout.strip()), signal.SIGTERM)
            remove_container(name, self.podman, podman_env(self.podman_scratch))
        run_tmux(self.sockets, "kill-session", "-t", f"={name}", check=False)

    def revive(self, agent_id: str) -> str | None:
        """Start the agent again if its record says ``running`` but its session is gone or dead (the watchdog's repair).

        Done under the agent's lock, so a ``pause``, ``stop`` or ``start`` that is under way
        is never mistaken for a death and never undone: those write the record before they act.

        Returns
        -------
        str or None
            ``None`` if nothing was wrong; otherwise the text of the dead pane (the end of
            the container's output, or a note that the session was missing).

        Raises
        ------
        AdmissionDelayed
            If free memory is below the limit; the dead session is left for the next check.
        """
        with self._lock(agent_id):
            if self.read_record(agent_id).state != "running" or self.is_running(
                agent_id
            ):
                return None
            name = self.session_name(agent_id)
            shown = run_tmux(
                self.sockets, "capture-pane", "-p", "-t", f"={name}:", check=False
            )
            self.start(agent_id)
            return (
                shown.stdout.strip()[-500:]
                if shown.returncode == 0
                else "the tmux session was missing"
            )

    def last_turn(
        self, agent_id: str, session_id: str | None, now: float
    ) -> float | None:
        """Return the time of the agent's newest conversation entry (a message of the user or the model), or ``None`` without one.

        A transcript's last write is the time of its newest conversation entry, not the file's time: on the live run of
        18 Dec 2026 a transcript's file time moved an hour after its turn ended with no entry added (D-089); and Claude Code's
        compaction while idle writes a boundary, a summary, attachments and a note, all stamped an hour after the turn, which on
        the run of 19 Dec 2026 kept the postdoc from every nudge (D-098). A tail with entries but no conversation entry among
        them adds nothing for the file (its last one is older than the whole tail); the file's time stands in only when the tail
        holds no timestamp at all, or a malformed one. Used by :meth:`nudge` and by the idle checks (``Control.idle``, D-101).
        A time later than ``now`` (the caller's clock, seconds) and :data:`FUTURE_SKEW_S` is not believed: the home is the agent's to write, and a far-future
        entry (or file time, ``touch -d``) would make it look active for good and silence ``agent.idle`` and ``lab.idle``
        (adversarial review, 20 Dec 2026).
        """
        written, limit = [], now + FUTURE_SKEW_S
        for p in (self.work_dir(agent_id) / "home").glob(
            f".claude/projects/*/{session_id}.jsonl"
        ):
            try:
                stamped = [
                    e
                    for e in tail_jsonl(p, TRANSCRIPT_TAIL_BYTES)
                    if isinstance(e.get("timestamp"), str)
                ]
                turns = [t for e in stamped if e.get("type") in ("user", "assistant") and not any(e.get(k) for k in CLAUDE_OWN_ENTRY) for t in [datetime.fromisoformat(e["timestamp"]).timestamp()] if t <= limit]  # fmt: skip
                if turns or not stamped:
                    written.append(max(turns) if turns else p.lstat().st_mtime)
            except (OSError, ValueError):  # a malformed timestamp or an unreadable file
                written.append(p.lstat().st_mtime)
        return max((w for w in written if w <= limit), default=None)

    def last_words(self, agent_id: str, session_id: str | None) -> str:
        """Return the text of the agent's newest model message in its transcript, whitespace collapsed, or ``""`` without one.

        Said to the postdoc with ``agent.no_progress`` (D-107): on the live run of 20 Dec 2026 a student held at the nudge bound
        was asking its terminal, which no person reads, for a decision, and the postdoc, told only that it made no progress,
        took the silence for a finished approach. Messages Claude Code writes itself (model ``<synthetic>``, such as "No response
        requested." after an interrupt) are skipped. Hidden-looking ids are masked, as in a reply (D-105); the text is cut one
        character past ``REPLY_CHARS``, so ``LabView.items`` still shows that it was cut.
        """
        for p in (self.work_dir(agent_id) / "home").glob(f".claude/projects/*/{session_id}.jsonl"):  # fmt: skip
            try:
                entries = tail_jsonl(p, TRANSCRIPT_TAIL_BYTES)
            except OSError:
                continue
            for e in reversed(entries):
                message = e.get("message")
                content = message.get("content") if e.get("type") == "assistant" and isinstance(message, dict) and message.get("model") != "<synthetic>" else None  # fmt: skip
                texts = [b["text"] for b in content if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str)] if isinstance(content, list) else []  # fmt: skip
                if texts:
                    return HIDDEN_ID.sub("<hidden>", " ".join(" ".join(texts).split()))[
                        : REPLY_CHARS + 1
                    ]
        return ""

    def refusals(
        self, agent_id: str, session_id: str | None, now: float
    ) -> list[tuple[float, str]]:
        """Return ``(time, tool)`` for each lab tool call that Claude Code's auto-mode check refused, oldest first.

        Read from the end of the agent's transcript (:data:`TRANSCRIPT_TAIL_BYTES`): a ``tool_result`` holding
        :data:`REFUSED`, for a ``tool_use`` of ``mcp__lab__<name>`` with ``<name>`` in :attr:`lab_tools`. The refused call
        never reaches the lab, so this is the only place it shows (Q-PERM-1, owner, 20 Dec 2026: the professor is pinged).
        The transcript is the agent's to write, so only a known tool name is returned (no text of the entry, and the
        refusal's reason reaches the postdoc in the student's own request), and a time later than ``now`` is ``now``:
        a forged future entry cannot hide the refusals after it. A call whose ``tool_use`` lies before the tail is missed.
        """
        found: list[tuple[float, str]] = []
        for p in (self.work_dir(agent_id) / "home").glob(f".claude/projects/*/{session_id}.jsonl"):  # fmt: skip
            try:
                entries = tail_jsonl(p, TRANSCRIPT_TAIL_BYTES)
            except OSError:
                continue
            tools: dict[str, str] = {}
            for e in entries:
                message = e.get("message")
                content = message.get("content") if isinstance(message, dict) else None
                for b in content if isinstance(content, list) else []:
                    if not isinstance(b, dict):
                        continue
                    if b.get("type") == "tool_use" and isinstance(b.get("id"), str) and isinstance(b.get("name"), str):  # fmt: skip
                        tools[b["id"]] = b["name"]
                    elif b.get("type") == "tool_result" and (tool := tools.get(str(b.get("tool_use_id")), "")).startswith("mcp__lab__") and tool[10:] in self.lab_tools:  # fmt: skip
                        text = b.get("content")
                        text = text if isinstance(text, str) else " ".join(str(x.get("text", "")) for x in text if isinstance(x, dict)) if isinstance(text, list) else ""  # fmt: skip
                        try:
                            at = datetime.fromisoformat(
                                str(e.get("timestamp"))
                            ).timestamp()
                        except ValueError:
                            continue
                        if REFUSED in text:
                            found.append((min(at, now), tool[10:]))
        return sorted(found)

    def nudge(self, agent_id: str, text: str, *, wind_down: bool = False) -> bool:
        """End an idle agent's session and resume it by session id with ``text`` as its first message (G24, Q-WAKE-1 (a)).

        Returns ``False``, changing nothing, unless every one of these holds: the record says ``running`` and
        the session is alive (not paused, stopped or replaced); no wind-down of the agent is under way (a
        ``stop`` holds its lock); the agent is *idle*, which is all the lab can observe of a turn that has
        ended: its Stop hook last allowed a stop (:attr:`idle_since`), no tool call and no conversation entry (a message of
        the user or the model; not the entries Claude Code writes itself, :data:`CLAUDE_OWN_ENTRY`, such as a compaction's)
        has followed, and both that stop and the newest conversation entry are at least :data:`IDLE_SECONDS` old (a turn in
        progress writes a timestamped entry as each message ends; the file's own time is used only when the last
        :data:`TRANSCRIPT_TAIL_BYTES` hold no timestamp at all); and the last nudge is at least
        ``nudge_min_minutes`` old. Ending an idle session loses no work: Claude saves the conversation as it
        goes, and ``start`` resumes it with ``--resume``. The record stays ``running`` throughout, so a crash
        in between is resumed by the next cold start like any other. UNVERIFIED with a real session (S2, S12):
        that the Stop hook marks the end of a turn that a background ``the-lab wait`` can wake.

        **The stand-in** has no lab socket, so no Stop hook reaches the lab: its stop time is the time of the file its own
        Stop hook touches (``agent.STANDIN_STOPPED`` in its home), and it is never nudged before that file exists. The rest
        is unchanged. Whether it has news (a ping newer than its last nudge) is :meth:`~autoresearch.control.Control.wake`'s test (D-091).

        **With ``wind_down``** (the one nudge of :meth:`~autoresearch.control.Control.wind_down`, called by the thread
        of :meth:`stop`, which holds the lock): the agent must be the one that ``stop`` is winding down, which is what
        its ``wind_down`` file says (the record is ``stopped`` or ``replaced``, never ``paused`` or ``running``), and must not have been
        nudged for this wind-down yet; the minimum interval does not apply, and the nudge is not counted by the
        caller's count of nudges without progress. The word ``nudged`` is added to the ``wind_down`` file before the
        start, so a restart of ``serve`` cannot nudge for the same wind-down again. The record is left as it is.
        """
        lock = self._lock(agent_id)
        if not lock.acquire(
            blocking=False
        ):  # a start, stop or wind-down is under way: never queue behind it
            return False
        try:
            record = self.read_record(agent_id)
            if (
                wind_down
            ):  # the agent that ``stop`` is winding down, and not nudged for it yet
                marker = self.wind_down_file(agent_id)
                if record.state not in ("stopped", "replaced") or not marker.exists() or "nudged" in marker.read_text():  # fmt: skip
                    return False
            elif record.state != "running":
                return False
            if not self.is_running(agent_id):
                return False
            now, home = time.time(), self.work_dir(agent_id) / "home"
            written = [
                w
                for w in [self.last_turn(agent_id, record.session_id, now)]
                if w is not None
            ]
            # The stand-in has no lab socket, so no Stop hook reaches the lab: its stop time is the time of the file that its own Stop
            # hook touches (``agent.STANDIN_STOP_HOOK``); no file, no nudge. Only here does the stand-in differ from the other agents;
            # its news (a ping newer than the last nudge) is judged by ``Control.wake`` before this runs (D-091).
            stopped = self.idle_since.get(agent_id)
            if role_of(agent_id) == "standin":
                try:
                    stopped = (home / STANDIN_STOPPED).lstat().st_mtime
                except OSError:
                    stopped = None
            # A transcript write later than the Stop hook could have returned is a turn that began since (a background
            # task ended, or the owner typed) and has made no tool call yet; it may be in a long one (my reasoning; S2).
            if stopped is None or any(w > stopped + HOOK_SECONDS for w in written) or now - max([stopped, *written]) < IDLE_SECONDS or (not wind_down and now - self.nudged.get(agent_id, 0.0) < self.config.nudge_min_minutes * 60):  # fmt: skip
                return False
            if wind_down:  # before the start, as below
                write_durable(marker, marker.read_text().rstrip() + "\nnudged")
            else:
                self.nudged[agent_id] = (
                    now  # before the start: a start that fails counts too, so failures cannot storm
                )
            self.start(agent_id, text, restart_reason="nudge", keep_record=wind_down)
            return True
        finally:
            lock.release()

    def stop(
        self,
        agent_id: str,
        *,
        reason: str,
        state: str = "stopped",
        wind_down: WindDown | None = None,
    ) -> ResumeRecord:
        """End the agent's session and record ``state`` (``stopped``, ``paused`` or ``replaced``).

        The record is written first (``stopped_mid_turn`` true), then, if ``wind_down`` is
        given and the session is running, ``wind_down(agent_id, seconds)`` is called with
        ``stop_grace_minutes`` in seconds: it asks the agent to finish its step and returns
        ``True`` once the agent has, or ``False`` at the deadline. Then the container is
        ended (SIGTERM, SIGKILL after :data:`TERM_SECONDS`), and ``stopped_mid_turn`` is
        written ``False`` if the agent had finished. Asking the agent is the job of the
        control package (WP9c): typing into Claude's terminal could answer a permission
        prompt, so this module does not.

        The agent's lock is held throughout, so nothing the agent calls (its hooks, ``wound_down``) may wait for
        it: :meth:`advance_events` does not.

        **A crash in the middle.** With a ``wind_down``, its deadline (seconds since the epoch) is
        written to ``state/agents/<id>/wind_down`` before the record and removed after the container is
        ended (a second word, ``nudged``, is added if the agent was nudged for the wind-down, :meth:`nudge`). A call that finds the file and a record already in ``state`` is the finish of a call
        that a crash of the lab manager interrupted: it does not write the record again and asks for
        the time that is left (none, if the deadline has passed). The cold start finds such agents with
        :meth:`pending_wind_downs`; :meth:`autoresearch.control.Control.finish_wind_downs` calls ``stop`` for them.

        Raises
        ------
        ValueError
            If the move is not one of :data:`TRANSITIONS` (stopping a stopped agent, ...).
        """
        if state not in ("stopped", "paused", "replaced"):
            raise ValueError(f"stop records stopped, paused or replaced, not {state!r}")
        with self._lock(agent_id):
            marker, record = self.wind_down_file(agent_id), self.read_record(agent_id)
            if (
                marker.exists() and record.state == state
            ):  # a crash left this call half done: its record is written
                grace = max(float(marker.read_text().split()[0]) - time.time(), 0.0)
            else:
                grace = self.config.stop_grace_minutes * 60
                if wind_down is not None:
                    write_durable(marker, str(time.time() + grace))
                record = self._write(
                    agent_id, record, state=state, stop_reason=reason, stopped_at=utc_now(), stopped_mid_turn=True,
                )  # fmt: skip
            finished = False
            try:
                if wind_down is not None and grace > 0 and self.is_running(agent_id):
                    finished = wind_down(agent_id, grace)
            finally:  # a failing hook must not leave the session running under a ``stopped`` record
                self.end(agent_id)
                marker.unlink(missing_ok=True)
            if finished:
                record = self._write(agent_id, record, stopped_mid_turn=False)
            if is_over(
                record
            ):  # its last stop (the grace time is over): the server's registry must not fill with finished agents
                self.deregister(record.lab_api_agent_id, best_effort=True)
            return record

    def mark_submitted(self, agent_id: str) -> None:
        """Make a stopped checker final: ``stop_reason`` ``submitted``, for one that wrote its record while it was stopped for a limit (spec Sec. 5.5.1, item 4).

        Does nothing for a session that is not ``stopped``. Takes the agent's lock, so it waits for a :meth:`stop` of the agent that is under way.
        """
        with self._lock(agent_id):
            record = self.read_record(agent_id)
            if record.state == "stopped" and record.stop_reason != "submitted":
                self._write(agent_id, record, stop_reason="submitted")
                self.deregister(record.lab_api_agent_id, best_effort=True)

    def wind_down_file(self, agent_id: str) -> Path:
        """Return ``state/agents/<id>/wind_down``: its deadline while a wind-down of the agent is under way (it survives a crash of the lab manager)."""
        return self.state / "agents" / agent_id / "wind_down"

    def pending_wind_downs(self) -> list[str]:
        """Return the agents whose wind-down a crash interrupted: a ``wind_down`` file and a record that is not ``running``.

        A file beside a ``running`` record is the crash before the record was written: nothing was begun, so it is removed.
        """
        found = []
        for file in sorted((self.state / "agents").glob("*/wind_down")):
            try:
                state = self.read_record(file.parent.name).state
            except ResumeRecordError:  # not resumed, and reported by :meth:`load`
                continue
            if state == "running":
                file.unlink()
            else:
                found.append(file.parent.name)
        return found

    @staticmethod
    def successor(agent_id: str) -> str:
        """Return the id of a student's successor, the next generation on the same slot (``student1-g1`` gives ``student1-g2``).

        Raises
        ------
        ValueError
            If the agent is not a student.
        """
        match = re.fullmatch(r"(student[1-8])-g([0-9]+)", agent_id)
        if match is None:
            raise ValueError(f"only students can be replaced, not {agent_id!r}")
        return f"{match[1]}-g{int(match[2]) + 1}"

    def replace(
        self,
        agent_id: str,
        *,
        cause: str,
        wind_down: WindDown | None = None,
    ) -> str:
        """Stop a student for good (:meth:`stop` deregisters it), and create its successor; return the new id.

        ``cause`` (a key of :data:`REPLACE_CAUSES`; the one default is :meth:`autoresearch.control.Control.replace`'s) is kept as the old record's ``stop_reason``, so the console can say why (D-281).

        The successor is the next generation on the same slot (spec Section 7, Plan L757):
        ``student1-g1`` gives ``student1-g2``. It is created, not started, and the running
        proxy does not know it yet: :meth:`autoresearch.control.Control.replace` gives it its
        socket (``Proxy.add_agent``) and starts it. Only students can be replaced: the other roles'
        ids would collide with their old records.

        Every step may be repeated, so a call that a crash interrupted (record already
        ``replaced``, successor not yet made) is finished by calling it again. So is a call
        whose successor was made but never started (``stopped`` as ``created``, because its
        proxy socket could not be made): it returns the successor's id again.

        Raises
        ------
        ValueError
            If the agent is not a student, its successor has started, or ``cause`` is not in :data:`REPLACE_CAUSES`.
        """
        if cause not in REPLACE_CAUSES:
            raise ValueError(
                f"a replacement's cause is one of {sorted(REPLACE_CAUSES)}, not {cause!r}"
            )
        new_id = self.successor(agent_id)
        if (self.state / "agents" / new_id / "resume.json").exists():
            successor = self.read_record(new_id)
            if (successor.state, successor.stop_reason) != ("stopped", "created"):
                raise ValueError(f"{agent_id} was already replaced by {new_id}")
            return new_id  # made, never started: the socket failed, so the owner tries again
        with self._lock(agent_id):
            record = self.read_record(agent_id)
            if (
                record.state != "replaced" or self.wind_down_file(agent_id).exists()
            ):  # not yet, or a crash left the wind-down pending
                self.stop(agent_id, reason=cause, state="replaced", wind_down=wind_down)  # fmt: skip
            else:  # replaced already: an earlier stop may have failed before its deregistration
                self.deregister(record.lab_api_agent_id, best_effort=True)
        self.create(new_id)
        return new_id

    def start_in_order(
        self,
        agent_ids: Iterable[str],
        records: Mapping[str, ResumeRecord] | None = None,
    ) -> dict[str, Exception]:
        """Start agents in admission order, waiting while free memory is short.

        With ``records`` (what the caller read when it chose the agents), an agent is skipped if its state or ``stop_reason`` has changed
        since, or if a lab-wide pause or stop is in force that the owner did not end for it (:func:`~autoresearch.records.pause_holds`). Both are checked under the agent's lock, again before every
        start and every retry after a wait for memory, so a ``stop`` or ``pause`` that comes meanwhile is not undone.

        Each agent waits until :meth:`start` admits it, so a later agent never starts before
        an earlier one: the postdoc first, then the order of :func:`admission_order` (spec
        Section 9, step 12). A failure of one agent is returned, not raised, so the others
        still start. The waits end early when ``stopping`` is set.

        Returns
        -------
        dict[str, Exception]
            The agents that did not start, with the error of each.
        """
        failures: dict[str, Exception] = {}
        if records is not None:
            try:
                read_pause(self.state)
            except ValueError as error:  # one report, not one failure per agent: nothing starts; ``Control.held_by_pause`` raises ``lab.io_stalled`` (source ``pause``) once
                logger.error(
                    "state/pause.json cannot be read (%s); no agent is started (the owner's lab-wide `resume` removes the file)",
                    error,
                )
                return failures
        for agent_id in admission_order(agent_ids):
            while True:
                try:
                    with self._lock(agent_id):
                        now = self.read_record(agent_id)
                        if records is None or ((now.state, now.stop_reason) == (records[agent_id].state, records[agent_id].stop_reason) and not pause_holds(self.state, agent_id)):  # fmt: skip
                            self.start(agent_id)
                    break
                except AdmissionDelayed as delay:
                    logger.warning("%s waits: %s", agent_id, delay)
                    if self.stopping.wait(ADMISSION_POLL_S):
                        return failures
                except (
                    Exception
                ) as error:  # one agent's failure must not keep the others down
                    logger.error("%s did not start: %s", agent_id, error)
                    failures[agent_id] = error
                    break
        return failures

    def load(self) -> tuple[dict[str, ResumeRecord], dict[str, ResumeRecordError]]:
        """Read every agent's record; return the valid ones and the errors of the others.

        Every folder under ``state/agents/`` is an agent; one whose name is not an agent id is
        logged and skipped. An agent whose record is missing, truncated or tampered is not
        resumed (spec Section 3.4); the caller tells the owner (WP10's ping).
        """
        records, errors = {}, {}
        for folder in sorted((self.state / "agents").glob("*")):
            try:
                records[folder.name] = self.read_record(folder.name)
            except ResumeRecordError as error:
                errors[folder.name] = error
            except ValueError:  # from role_of, before any path is used
                logger.warning("%s is not an agent id; skipped", folder)
        return records, errors

    def resume_all(self, records: Mapping[str, ResumeRecord]) -> dict[str, Exception]:
        """Cold-start step 12: bring back the agents that should run; end leftovers of the others.

        Should run: state ``running`` (the lab went down with it running), never started
        (``stopped`` with ``stop_reason`` ``created``), or meant to run but its container did
        not start (``start_failed``; a transient failure must not keep it down for good). Every other agent's container and
        tmux session, if one survived a crash of the lab manager, is ended. The agents
        start in admission order (:meth:`start_in_order`), each only if its record is still as read here: the owner's lab-wide
        ``stop`` may come while the agents are starting (the control socket is up), and a stopped agent is not started again.
        While a lab-wide pause or stop is in force (``state/pause.json``, :func:`~autoresearch.records.pause_holds`) no agent starts but the ones the owner resumed by name, a waiting checker no more than the others; the lab-wide ``resume`` starts
        the ones it names (a student that never started; a replace successor needs ``replace`` again, :meth:`Control.resume`).

        ``records`` were read before the control socket came up, so the owner may have
        resumed an agent since. A leftover is ended under the agent's lock, after its record
        is read again, and only if that record still says it should not run. An agent whose
        wind-down a crash interrupted (:meth:`pending_wind_downs`) is left as it is: the control
        finishes it (:meth:`autoresearch.control.Control.finish_wind_downs`).
        """
        pending = self.pending_wind_downs()

        def should_run(agent_id: str, record: ResumeRecord) -> bool:
            return record.state == "running" or (
                record.state == "stopped"
                and record.stop_reason in ("created", "start_failed")
                and role_of(agent_id)
                not in CHECKER_ROLES  # a waiting checker starts through the queue
            )

        wanted = [
            a for a, r in records.items() if should_run(a, r)
        ] + self.checker_queue(records, retry_failed=True)
        for agent_id in records.keys() - set(wanted) - set(pending):
            with self._lock(agent_id):
                if not should_run(agent_id, self.read_record(agent_id)):
                    self.end(agent_id)
        return self.start_in_order(wanted, records)

    def checker_slots(
        self, records: Mapping[str, ResumeRecord], *, retry_failed: bool = False
    ) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
        """Return ``(held, waiting)``, each per checker role, of the checkers that hold a slot and those that wait (spec Sec. 5.5.1, item 2).

        A checker *waits* while it is ``stopped`` as ``created`` (never started), or as ``start_failed`` (``retry_failed``: the cold start tries
        it again, a running lab does not), or as ``budget_review`` once its ``budget_needed`` file is gone because ``Checkers.step`` found an
        approval of more review budget (item 3). One stopped as ``submitted`` or ``limit_reached`` is over, and one waiting for more review budget
        holds no slot. Every other checker (``running``, ``paused``, or stopped by the owner) *holds a slot*. The waiting ones are oldest first by the
        ``created_at`` of their ``assignment.json`` (an unreadable one counts as oldest), then by id.
        """
        held: dict[str, list[str]] = {role: [] for role in CHECKER_ROLES}
        waiting: dict[str, list[tuple[str, str]]] = {role: [] for role in CHECKER_ROLES}
        for agent_id, record in records.items():
            if (role := role_of(agent_id)) not in CHECKER_ROLES:
                continue
            folder = self.state / "agents" / agent_id
            reason = record.stop_reason if record.state == "stopped" else None
            if is_over(record) or (
                reason == "budget_review" and (folder / BUDGET_NEEDED).exists()
            ):
                continue
            if reason in CHECKER_WAITING and (retry_failed or reason != "start_failed"):
                try:
                    created = read_state_json(
                        folder / "assignment.json", Assignment
                    ).created_at
                except (OSError, ValueError):
                    created = ""
                waiting[role].append((created, agent_id))
            elif reason != "start_failed":
                held[role].append(agent_id)
        return held, {r: [a for _, a in sorted(w)] for r, w in waiting.items()}

    def checker_queue(
        self, records: Mapping[str, ResumeRecord], *, retry_failed: bool = False
    ) -> list[str]:
        """Return the checkers to start now: per role, the oldest waiting ones that fit beside the sessions that hold a slot, at most :data:`CHECKERS_PER_ROLE` in all (:meth:`checker_slots`).

        Called by :meth:`resume_all` and :meth:`~autoresearch.control.Control.start_checkers`; starting is the caller's.
        """
        held, waiting = self.checker_slots(records, retry_failed=retry_failed)
        return [
            a
            for role in CHECKER_ROLES
            for a in waiting[role][: max(CHECKERS_PER_ROLE - len(held[role]), 0)]
        ]
