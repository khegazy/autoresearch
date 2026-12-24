"""The nightly backup of the lab's state and the restore from it (WP12; consistency item C-20).

``serve`` writes one dated copy a night of three folders: ``state/`` of the private
repository and the ``.the_lab/`` folder of each the_lab.api server (spec Section 1.2). The
lab never reads a backup while it runs. Only ``autoresearch restore`` reads one, and it
refuses while a lab manager lives (:func:`autoresearch.lab_manager.restore_lab`). The design,
with the measurements it rests on, is ``docs/design/backup.qmd``.

A backup is the folder ``<backups>/<date>/``::

    MANIFEST.json   what the copy holds: path, SHA-256, size and mode of every file
    state/  visible/  hidden/   the three trees (``visible`` and ``hidden`` are ``.the_lab/``)

It is built in ``<date>.partial`` and renamed to ``<date>`` only when finished, so only a
whole backup has the final name. A file equal to the same file of the previous backup is a
hard link to it, so a night costs the changed files only (home has a space and an inode quota).
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import hashlib
import json
import logging
import os
import re
import shutil
import socket
import stat
import subprocess
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

from autoresearch.agent import check_private
from autoresearch.durable import JsonlLog, read_jsonl
from autoresearch.pings import emit
from autoresearch.trial import utc_now, write_durable

logger = logging.getLogger(__name__)
MANIFEST = "MANIFEST.json"
# Left out of the copy: the lock files (a restored lock record would claim a dead process), the
# lab's own temporary files of an unfinished write, and the_lab.api's per-experiment git checkouts
# (`runner.py:204`, regenerable from git and large).
_EXCLUDED_TOP = {"serve.lock", "serve.lock.last", "serve.lock.claim", "worktrees"}
_TEMPORARY = re.compile(
    r"\.tmp(\.\d+)*$"
)  # `<name>.tmp.<pid>.<thread id>` (write_durable), `.<name>.<random>.tmp` (jsonio)
_TAIL_BYTES = 64 * 1024  # as in autoresearch.durable
RETRY_S = 3600  # after a failed backup
POLL_S = 3600  # the loop looks at the clock at least this often (clock changes, daylight saving)


class BackupError(RuntimeError):
    """A backup or restore was refused, or a backup cannot be trusted."""


def _zone(name: str) -> str:
    try:
        ZoneInfo(name)
    except (
        KeyError,
        ValueError,
        OSError,
    ) as error:  # ZoneInfoNotFoundError is a KeyError
        raise ValueError(f"unknown time zone {name!r}") from error
    return name


class BackupConfig(BaseModel):
    """``backup`` of ``lab.yaml`` (PROPOSED: spec Section 2.3 has no backup keys).

    Attributes
    ----------
    time : datetime.time
        Local time of day after which the night's backup is due (``HH:MM``).
    timezone : str
        IANA zone that ``time`` and the date in the backup's name refer to.
    keep : int
        Number of complete backups kept (the newest); older ones are removed after a new one
        is finished.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)
    time: dt.time = dt.time(3, 0)
    timezone: Annotated[str, AfterValidator(_zone)] = "America/Los_Angeles"
    keep: int = Field(14, ge=1)


class FileEntry(BaseModel):
    """One file of a backup: SHA-256 of its bytes, size, and mode (owner bits only)."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    size: int = Field(ge=0)
    mode: int = Field(ge=0, le=0o700)


def _relative(path: str) -> str:
    """Accept ``<label>/<name>/...`` with plain names only (no ``..``, no empty or absolute part)."""
    if any(part in ("", ".", "..") or "\0" in part for part in path.split("/")):
        raise ValueError(f"{path!r} is not a plain relative path")
    return path


class Manifest(BaseModel):
    """``MANIFEST.json``: written last, so a folder without one was never finished."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    format: Literal[1]
    created_at: str
    host: str
    files: dict[Annotated[str, AfterValidator(_relative)], FileEntry]
    skipped: list[str]  # links and special files, which are not copied


def backup_roots(private: Path, scratch: Path) -> dict[str, Path]:
    """Return the folders a backup holds, by their name inside it (spec Section 1.2)."""
    return {
        "state": private / "state",
        "visible": scratch / "project" / ".the_lab",
        "hidden": scratch / "project-hidden" / ".the_lab",
    }


def sha256_file(path: Path) -> str:
    """Return the SHA-256 of a file's bytes, read in 1 MiB pieces."""
    digest = hashlib.sha256()
    with path.open("rb") as file:
        while chunk := file.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def _fsync_folder(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _raise(error: OSError) -> None:
    """``os.walk`` skips a folder it cannot read unless told otherwise; a backup must not."""
    raise error


def _walk(roots: Mapping[str, Path]) -> Iterator[tuple[str, Path, bool]]:
    """Yield ``(name in the backup, live path, is a regular file)`` for what a backup holds.

    Links are not followed (a link could point at a file that is not the lab's) and are
    yielded as not regular, like FIFOs and sockets. A missing root is an error: ``os.walk``
    would silently yield nothing and the backup would be empty.
    """
    for label, root in roots.items():
        if not root.is_dir() or root.is_symlink():
            raise BackupError(
                f"{root} is not a folder, so the backup of {label!r} cannot be made"
            )
        for folder, dirs, names in os.walk(root, onerror=_raise):
            here = Path(folder)
            if here == root:
                dirs[:] = [d for d in dirs if d not in _EXCLUDED_TOP]
                names = [n for n in names if n not in _EXCLUDED_TOP]
            for link in [d for d in dirs if (here / d).is_symlink()]:
                dirs.remove(
                    link
                )  # os.walk lists a link to a folder here and does not enter it
                yield (
                    f"{label}/{(here / link).relative_to(root).as_posix()}",
                    here / link,
                    False,
                )
            for name in names:
                if not _TEMPORARY.search(name):
                    path = here / name
                    yield (
                        f"{label}/{path.relative_to(root).as_posix()}",
                        path,
                        stat.S_ISREG(path.lstat().st_mode),
                    )


def list_backups(backups: Path) -> list[str]:
    """Return the dates of the complete backups, oldest first.

    Complete means a folder named ``YYYY-MM-DD`` that holds a manifest. ``<date>.partial``
    (a backup that was interrupted) and ``<date>.pruning`` never match.
    """
    return sorted(
        d.name
        for d in backups.glob("????-??-??")
        if re.fullmatch(r"\d{4}-\d\d-\d\d", d.name) and (d / MANIFEST).is_file()
    )


def read_backup(folder: Path, verify: bool = True) -> Manifest:
    """Read a backup's manifest and, with ``verify``, check every file against it.

    Raises
    ------
    BackupError
        If the manifest is missing or invalid, or a listed file is missing, is not a regular
        file, or differs in size or SHA-256 (the first five problems are named).
    """
    try:
        manifest = Manifest.model_validate_json((folder / MANIFEST).read_bytes())
    except (OSError, ValueError) as error:
        raise BackupError(
            f"{folder}: the manifest cannot be read ({error}); the backup is not whole"
        ) from error
    problems = []
    for name, entry in manifest.files.items() if verify else ():
        path = folder / name
        try:
            info = path.lstat()
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_size != entry.size
                or sha256_file(path) != entry.sha256
            ):
                problems.append(f"{name} differs from the manifest")
        except FileNotFoundError:
            problems.append(f"{name} is missing")
    if problems:
        raise BackupError(f"{folder} is damaged: " + "; ".join(problems[:5]) + (f" (and {len(problems) - 5} more)" if len(problems) > 5 else ""))  # fmt: skip
    return manifest


def _copy(source: Path, target: Path, mode: int) -> None:
    """Copy a file to a new ``target`` with ``mode``, fsynced; a JSONL file only up to its last newline.

    The last line of an append-only log may be half written at this moment; the copy cuts it
    off as :class:`autoresearch.durable.JsonlLog` does at a start, so a restored log has only
    whole lines.
    """
    with (
        source.open("rb") as read,
        os.fdopen(
            os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode), "wb"
        ) as write,
    ):
        shutil.copyfileobj(read, write, 1 << 20)
        write.flush()
        size = write.tell()
        if source.suffix == ".jsonl" and size:
            start = max(0, size - _TAIL_BYTES)
            with target.open("rb") as check:
                check.seek(start)
                tail = check.read()
            keep = tail.rfind(b"\n") + 1
            if not tail.endswith(b"\n") and not (keep == 0 and start > 0):
                write.truncate(start + keep)
        os.fsync(write.fileno())


def backup(roots: Mapping[str, Path], backups: Path, date: str, keep: int) -> Path:
    """Write the backup of ``roots`` as ``<backups>/<date>``, then remove the oldest beyond ``keep``.

    The copy is made in ``<date>.partial``: files (fsynced), then the manifest (durable
    write), then every folder is fsynced and the folder is renamed to ``<date>``, which is
    atomic on one file system (``rename(2)``), then ``backups`` is fsynced. A crash before the
    rename leaves a ``.partial`` folder, which is never taken for a backup and is removed by
    the next call. A file that vanishes while the backup runs (the_lab.api removes its own
    temporary files) is left out. A file identical in bytes and mode to the previous
    backup's is hard-linked to it instead of copied, after the previous copy is hashed again.

    All three trees are read one after the other, not at one instant: each file is one whole
    version (the_lab.api and the lab write files by temporary file and rename), but two
    files may be seconds apart. The_lab.api flushes ``messages.json`` up to 1 s after a
    message (measured), so the newest second of messages may be missing.

    Parameters
    ----------
    roots : mapping of str to pathlib.Path
        From :func:`backup_roots`.
    backups : pathlib.Path
        The backups folder (made with mode 0700).
    date : str
        ``YYYY-MM-DD``; the backup is refused if that date is already backed up.
    keep : int
        Complete backups to keep.

    Returns
    -------
    pathlib.Path
        The finished backup folder.

    Raises
    ------
    FileExistsError
        If ``date`` is already backed up.
    BackupError
        If a root is not a folder.
    ValueError
        If ``backups`` is a link, is not yours, or has a group or other permission bit, or its parent folder is not yours or others can write in it.
    OSError
        If a write fails (a full disk or an exceeded quota); the partial folder is removed.
    """
    if (
        dt.date.fromisoformat(date).isoformat() != date
    ):  # fromisoformat also reads 20261213
        raise ValueError(f"{date!r} is not YYYY-MM-DD")
    final, partial = backups / date, backups / f"{date}.partial"
    backups.mkdir(mode=0o700, parents=True, exist_ok=True)
    check_private(
        backups, folder=True, private_parent=True
    )  # backups hold credentials; the folder is the owner's alone and so is its parent (nobody else may rename it); it is expected on CFS, outside the private repository
    if final.exists():
        raise FileExistsError(f"{final} exists; one backup a day")
    for stale in [
        *backups.glob("*.partial"),
        *backups.glob("*.pruning"),
        *backups.glob("*.restoring"),
    ]:
        shutil.rmtree(stale)
    previous = (list_backups(backups) or [None])[-1]
    before = read_backup(backups / previous, verify=False).files if previous else {}
    partial.mkdir(mode=0o700)
    files: dict[str, FileEntry] = {}
    skipped: list[str] = []
    try:
        for name, source, regular in _walk(roots):
            if not regular:
                skipped.append(name)
                continue
            target = partial / name
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            try:
                mode = (
                    stat.S_IMODE(source.lstat().st_mode) & 0o700
                )  # group and other never get a copy
                digest = sha256_file(source)
                old, linked = before.get(name), False
                if old and old.sha256 == digest and old.mode == mode:
                    kept = backups / str(previous) / name
                    # Linked only if the previous file is still a regular file with these bytes:
                    # a link to a damaged or replaced one would carry it into every later night.
                    with contextlib.suppress(FileNotFoundError):  # lost: copy it
                        if stat.S_ISREG(kept.lstat().st_mode) and sha256_file(kept) == digest:  # fmt: skip
                            os.link(kept, target, follow_symlinks=False)
                            linked = True
                if not linked:
                    _copy(source, target, mode)
                    digest = sha256_file(target)
            except FileNotFoundError:
                target.unlink(missing_ok=True)
                continue
            files[name] = FileEntry(
                sha256=digest, size=target.stat().st_size, mode=mode
            )
        write_durable(
            partial / MANIFEST,
            Manifest(format=1, created_at=utc_now(), host=socket.gethostname(), files=files, skipped=skipped).model_dump_json(indent=1) + "\n",
            0o600,
        )  # fmt: skip
        for folder, _, _ in os.walk(
            partial
        ):  # directories made with the default mode on the way down
            Path(folder).chmod(0o700)
            _fsync_folder(Path(folder))
        partial.rename(final)
        _fsync_folder(backups)
    except BaseException:
        shutil.rmtree(partial, ignore_errors=True)
        raise
    for date_old in list_backups(backups)[:-keep]:
        (backups / date_old).rename(
            backups / f"{date_old}.pruning"
        )  # out of the list at once, then slow to delete
        shutil.rmtree(backups / f"{date_old}.pruning")
    if skipped:
        logger.warning(
            "backup %s: not copied (links or special files): %s", date, skipped[:10]
        )
    return final


def interrupted_restore(backups: Path) -> dict[str, Any] | None:
    """Return the record of the newest restore if it did not finish, else ``None``.

    A restore writes ``<backups>/lost/<UTC time>/record.json`` with ``completed`` false before
    it moves anything and rewrites it with ``completed`` true at the end (:func:`restore`,
    steps 3 and 6), so a false record means the live files are partly the old state and partly
    the backup's. The newest folder that holds a record counts: a folder without one was made
    just before a crash that changed nothing. ``start`` refuses while this returns a record.

    Raises
    ------
    BackupError
        If the newest record cannot be read or has no ``completed`` flag: nothing then says the live files are whole.
    """
    for folder in sorted((backups / "lost").glob("*"), reverse=True):
        path = folder / "record.json"
        try:
            record = json.loads(path.read_text())
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as error:
            raise BackupError(f"{path} cannot be read ({error}); a restore may have been interrupted: check the live files") from error  # fmt: skip
        if not (isinstance(record, dict) and isinstance(record.get("completed"), bool)):
            raise BackupError(
                f"{path} has no completed flag; a restore may have been interrupted: check the live files"
            )
        return None if record["completed"] else record
    return None


def restore(
    roots: Mapping[str, Path],
    backups: Path,
    date: str,
    *,
    only: Sequence[str] = (),
    notebook: Path | None = None,
) -> dict:
    """Put the backup of ``date`` back into ``roots`` and record what that loses.

    The caller has checked that no lab manager runs (:func:`autoresearch.lab_manager.restore_lab`).
    Steps:

    1. The backup is read and every file checked against its manifest; a backup that is
       missing, has no manifest or differs from it is refused before anything changes. Every
       file to put back is then copied to ``<backups>/<date>.restoring`` and its SHA-256
       checked again (the backup could change after the first check); a mismatch is refused
       with the live lab untouched. This needs about twice the restored size free on the file
       system of ``backups`` (the staging copy, then ``lost/`` for what is replaced).
    2. The live files are compared with the backup's. In the chosen scope, a file whose bytes
       differ, one that is not in the backup, and one that the backup has and the live tree
       lacks are listed, with sizes, times and, for ``events.jsonl``, the events written since.
       The notebook's commits since the backup time are listed too (the notebook is git and
       is not part of the backup; it is not changed).
    3. The record is written to ``<backups>/lost/<UTC time>/record.json``, then every live
       file that differs or is new is moved there (nothing is deleted), then the backup's
       files are copied in with the durable-write rule. Files already identical stay.
    4. The record is rewritten with ``completed`` true.

    If the process dies in step 3, the record shows ``completed`` false; running the same
    restore again finishes the job (identical files are skipped) and writes a second record.

    Parameters
    ----------
    roots : mapping of str to pathlib.Path
        From :func:`backup_roots`.
    backups : pathlib.Path
        The backups folder.
    date : str
        ``YYYY-MM-DD`` of a complete backup.
    only : sequence of str
        Restrict to these names (``state``, ``visible/messages.json``, ...); a name is a
        whole root, a folder or a file of the backup. Empty: everything.
    notebook : pathlib.Path or None
        The notebook repository, for the list of commits since the backup.

    Returns
    -------
    dict
        The record: ``backup``, ``scope``, ``started_at``, ``completed``, ``lost`` (paths changed,
        new and restored, with bytes and modification time), ``events_lost``, ``notebook_since_backup``
        and ``lost_folder``.

    Raises
    ------
    BackupError
        If the backup is not whole, ``date`` has no backup, or a name in ``only`` matches nothing.
    ValueError
        If ``backups`` is a link, is not yours, or others can open it, or its parent folder is not yours or others can write in it:
        anyone who could write there could plant files that the restore copies into the lab. A file whose copy differs from the manifest's SHA-256 is refused (:class:`BackupError`) before anything in the live lab changes.
    """
    if (
        dt.date.fromisoformat(date).isoformat() != date
    ):  # fromisoformat also reads 20261213
        raise ValueError(f"{date!r} is not YYYY-MM-DD")
    folder = backups / date
    if date not in list_backups(backups):
        raise BackupError(
            f"no complete backup of {date} in {backups}; complete ones: {list_backups(backups) or 'none'}"
        )
    check_private(
        backups, folder=True, private_parent=True
    )  # as in ``backup``: the folder and its parent are the owner's alone
    manifest = read_backup(folder)
    for name in only:
        _relative(name)
        if name.split("/")[0] not in roots or not any(
            f == name or f.startswith(f"{name}/") for f in manifest.files
        ):
            raise BackupError(f"{name!r} matches no file of the backup {date}")

    def in_scope(name: str) -> bool:
        return not only or any(name == p or name.startswith(f"{p}/") for p in only)

    wanted = {name: entry for name, entry in manifest.files.items() if in_scope(name)}
    for (
        root
    ) in roots.values():  # a root the owner lost (purged scratch) is made again, empty
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Anything where the backup has a file, or a folder of one, is moved aside, also out of
    # scope or not a regular file: a restore must never write through a planted link, and a
    # file where the backup has a folder would stop it halfway.
    live = {
        name: path
        for name, path, regular in _walk(roots)
        if (regular and in_scope(name)) or any(w == name or w.startswith(f"{name}/") for w in wanted)
    }  # fmt: skip
    lost: dict[str, list[dict]] = {
        "changed": [],
        "new_since_backup": [],
        "restored": [],
    }
    for name, path in live.items():
        entry = wanted.get(name)
        info = path.lstat()
        if (
            entry is None
            or not stat.S_ISREG(info.st_mode)
            or sha256_file(path) != entry.sha256
        ):
            lost["new_since_backup" if entry is None else "changed"].append(
                {
                    "path": name,
                    "bytes": info.st_size,
                    "modified": utc_now(info.st_mtime),
                }
            )
    lost["restored"] = [
        {"path": name, "bytes": wanted[name].size}
        for name in wanted
        if name not in live
    ]
    events = {"count": 0, "by_event": {}}
    if "state/events.jsonl" in live and any(
        c["path"] == "state/events.jsonl" for c in lost["changed"]
    ):
        then = len(read_jsonl(folder / "state" / "events.jsonl"))
        newer = read_jsonl(live["state/events.jsonl"])[then:]
        events = {
            "count": len(newer),
            "by_event": dict(Counter(e.get("event") for e in newer)),
        }
    try:
        if notebook is None:
            raise ValueError("no notebook given")
        log = subprocess.run(  # noqa: S603
            ["git", "-C", str(notebook), "log", f"--since={manifest.created_at}", "--name-only", "--format=%H"],  # noqa: S607
            capture_output=True, text=True, check=True, timeout=60,
        ).stdout.splitlines()  # fmt: skip
        commits = [line for line in log if re.fullmatch(r"[0-9a-f]{40}", line)]
        notebook_since = {
            "commits": len(commits),
            "files": sorted({line for line in log if line and line not in commits}),
        }
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        notebook_since = {"error": str(error)}

    staging = (
        backups / f"{date}.restoring"
    )  # a private copy of every file to put back, checked before the live lab is touched
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(mode=0o700)
    try:
        for item in [*lost["changed"], *lost["restored"]]:
            name = item["path"]
            (staging / name).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            _copy(folder / name, staging / name, wanted[name].mode)
            if (
                sha256_file(staging / name) != wanted[name].sha256
            ):  # the backup changed after step 1 read it
                raise BackupError(f"{name} in {folder} differs from the manifest: nothing in the lab was changed; the backup is not whole")  # fmt: skip
    except (
        BaseException
    ):  # a full disk, a quota, an interrupt: no full-size folder is left behind
        shutil.rmtree(staging, ignore_errors=True)
        raise
    stamp = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%S_%fZ")
    lost_folder = backups / "lost" / stamp
    lost_folder.parent.mkdir(mode=0o700, exist_ok=True)
    lost_folder.mkdir(mode=0o700)
    record = {
        "backup": date, "scope": list(only) or "all", "started_at": utc_now(), "completed": False, "lost": lost,
        "events_lost": events, "notebook_since_backup": notebook_since, "lost_folder": str(lost_folder),
    }  # fmt: skip
    write_durable(
        lost_folder / "record.json", json.dumps(record, indent=1) + "\n", 0o600
    )
    for item in [*lost["changed"], *lost["new_since_backup"]]:
        name = item["path"]
        (lost_folder / name).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        shutil.move(
            live[name], lost_folder / name
        )  # a rename on one file system, else a copy then a delete
        parent = live[name].parent
        while (
            parent != roots[name.split("/")[0]]
        ):  # a folder the move emptied would look like an idea without a file
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent
    for path in lost_folder.rglob(
        "*"
    ):  # a moved file keeps its old mode, and folders made on the way their default
        if not path.is_symlink():  # chmod of a link would change the file it points at
            path.chmod(stat.S_IMODE(path.lstat().st_mode) & 0o700)
    for item in [*lost["changed"], *lost["restored"]]:
        name = item["path"]
        label, _, relative = name.partition("/")
        target = roots[label] / relative
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary = target.with_name(f"{target.name}.tmp.{os.getpid()}")
        temporary.unlink(missing_ok=True)
        _copy(staging / name, temporary, wanted[name].mode)
        if (
            sha256_file(temporary) != wanted[name].sha256
        ):  # a fault between the staging folder and the lab
            temporary.unlink()
            raise BackupError(f"{name} differs from the manifest after it was copied into the lab; the restore is not finished (the record says completed false): run the same restore again")  # fmt: skip
        temporary.replace(target)
        _fsync_folder(target.parent)
    shutil.rmtree(staging)
    record["completed"] = True
    write_durable(
        lost_folder / "record.json", json.dumps(record, indent=1) + "\n", 0o600
    )
    return record


def seconds_until_backup(now: dt.datetime, at: dt.time, backups: Path) -> float:
    """Return 0 if tonight's backup is due, else the seconds until it is.

    Due means: ``now`` is at or after ``at`` on its date and no complete backup of that date
    exists. So a lab manager that was down at ``at`` backs up as soon as it runs again. The
    difference of two times in one zone ignores a daylight-saving jump; the caller looks at
    the clock again at least every :data:`POLL_S`, so the error corrects itself.
    """
    today = dt.datetime.combine(now.date(), at, now.tzinfo)
    if now >= today and not (backups / now.date().isoformat() / MANIFEST).is_file():
        return 0.0
    due = (
        today
        if now < today
        else dt.datetime.combine(now.date() + dt.timedelta(days=1), at, now.tzinfo)
    )
    return (due - now).total_seconds()


async def run_backups(
    roots: Mapping[str, Path],
    backups: Path,
    config: BackupConfig,
    stop: asyncio.Event,
    events: JsonlLog | None = None,
) -> None:
    """Back up every night until ``stop`` is set (``serve`` runs this as a task).

    The copy runs in a thread, so the event loop (the proxy, the sessions) is not blocked. A
    failed backup is logged, raises ``backup.failed`` (an owner event) in ``events`` if given,
    and is tried again after :data:`RETRY_S`; it never stops ``serve``. When ``stop`` is set
    during a backup, the backup finishes first, so ``serve`` releases its lock after the last read.
    """
    zone = ZoneInfo(config.timezone)
    while not stop.is_set():
        try:  # the due-time check too: a dead task would end every later backup unseen
            now = dt.datetime.now(zone)
            wait = seconds_until_backup(now, config.time, backups)
            if wait == 0:
                finished = await asyncio.to_thread(
                    backup, roots, backups, now.date().isoformat(), config.keep
                )
                logger.info("backup written: %s", finished)
        except Exception as error:
            logger.exception("backup failed; next try in %d s", RETRY_S)
            wait = RETRY_S
            if events is not None:
                emit(events, "backup.failed", "backup", f"the nightly backup failed ({type(error).__name__}); next try in {RETRY_S // 60} minutes")  # fmt: skip
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=min(wait, POLL_S))
