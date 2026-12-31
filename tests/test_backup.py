"""Tests of the nightly backup and the restore (WP12, consistency item C-20; ``docs/design/backup.qmd``).

Units use plain folders for the three trees. The restore command's refusals (``restore_lab``),
``serve``'s nightly task and the whole command line use the ``lab`` fixture of ``conftest.py``
(a lab instance with fakes). ``tests/test_backup_real_server.py`` runs the pinned the_lab.api.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import fcntl
import json
import logging
import os
import shutil
import signal
import socket
import stat
import subprocess
import sys
import textwrap
import threading
import types
from pathlib import Path
from zoneinfo import ZoneInfo

import autoresearch.backup as backup_module
import autoresearch.lab_manager as lab_manager
import pydantic
import pytest
from autoresearch.backup import (
    MANIFEST,
    BackupConfig,
    BackupError,
    backup,
    backup_roots,
    list_backups,
    read_backup,
    restore,
    run_backups,
    seconds_until_backup,
    sha256_file,
)
from autoresearch.lab_manager import (
    LockHeld,
    claim_lock,
    main,
    process_start,
    restore_lab,
)

from helpers import run_serve, stop_serve, wait_for

GIT = [
    "git",
    "-c",
    "user.name=t",
    "-c",
    "user.email=t@example.org",
    "-c",
    "commit.gpgsign=false",
]


@pytest.fixture
def roots(tmp_path):
    """Three trees like a lab's: state, and the two ``.the_lab`` folders."""
    made = {name: tmp_path / "live" / name for name in ("state", "visible", "hidden")}
    for folder in made.values():
        folder.mkdir(parents=True, mode=0o700)
    (made["visible"] / "messages.json").write_text(
        '{"next_id": 3, "messages": [1, 2]}\n'
    )
    (made["visible"] / "experiments" / "1").mkdir(parents=True)
    (made["visible"] / "experiments" / "1" / "idea.json").write_text('{"idea": 1}\n')
    (made["hidden"] / "queue.json").write_text("{}\n")
    (made["state"] / "agents" / "postdoc").mkdir(parents=True)
    (made["state"] / "agents" / "postdoc" / "proxy_token").write_text("secret-token\n")
    (made["state"] / "agents" / "postdoc" / "proxy_token").chmod(0o600)
    (made["state"] / "events.jsonl").write_text(
        '{"seq":1,"event":"a"}\n{"seq":2,"event":"b"}\n'
    )
    return made


@pytest.fixture
def backups(tmp_path):
    return tmp_path / "backups"


def mode(path: Path) -> int:
    return stat.S_IMODE(path.lstat().st_mode)


# ------------------------------------------------------------------ naming, dating, content


def test_a_backup_is_named_by_its_date_and_lists_every_file_with_its_hash(
    roots, backups
):
    final = backup(roots, backups, "2026-12-13", keep=3)
    assert final == backups / "2026-12-13" and list_backups(backups) == ["2026-12-13"]
    manifest = read_backup(final)  # verifies every file
    assert (
        manifest.format == 1
        and manifest.host == socket.gethostname()
        and manifest.skipped == []
    )
    assert set(manifest.files) == {
        "visible/messages.json", "visible/experiments/1/idea.json", "hidden/queue.json",
        "state/agents/postdoc/proxy_token", "state/events.jsonl",
    }  # fmt: skip
    entry = manifest.files["visible/messages.json"]
    assert entry.sha256 == sha256_file(roots["visible"] / "messages.json")
    assert entry.size == (roots["visible"] / "messages.json").stat().st_size
    assert (final / "visible" / "messages.json").read_bytes() == (
        roots["visible"] / "messages.json"
    ).read_bytes()
    assert not list(backups.glob("*.partial"))


@pytest.mark.parametrize(
    "date",
    [
        "20261213",
        "2026-13-01",
        "2026-12-32",
        "yesterday",
        "2026-12-13/../x",
        "",
        "2026-W50-1",
    ],
)
def test_a_date_that_is_not_yyyy_mm_dd_is_refused(roots, backups, date):
    with pytest.raises(ValueError):
        backup(roots, backups, date, keep=3)
    assert not backups.exists() or not any(backups.iterdir())


def test_one_backup_a_day(roots, backups):
    backup(roots, backups, "2026-12-13", keep=3)
    before = (backups / "2026-12-13" / MANIFEST).read_bytes()
    with pytest.raises(FileExistsError):
        backup(roots, backups, "2026-12-13", keep=3)
    assert (backups / "2026-12-13" / MANIFEST).read_bytes() == before


def test_dates_list_oldest_first_and_ignore_what_is_not_a_complete_backup(
    roots, backups
):
    for date in ("2026-12-15", "2026-12-13", "2026-12-14"):
        backup(roots, backups, date, keep=9)
    (backups / "2026-12-16.partial").mkdir()
    (backups / "2026-12-12").mkdir()  # a date folder without a manifest
    (backups / "lost").mkdir()
    assert list_backups(backups) == ["2026-12-13", "2026-12-14", "2026-12-15"]


# ------------------------------------------------------------------------------- file modes


def test_nothing_in_a_backup_is_readable_by_group_or_other(roots, backups):
    (roots["visible"] / "env").write_text(
        "TOKEN=abc\n"
    )  # the_lab.api's credential file, world-readable here
    (roots["visible"] / "env").chmod(0o644)
    (roots["visible"] / "bin").mkdir()
    (roots["visible"] / "bin" / "tool").write_text("#!/bin/sh\n")
    (roots["visible"] / "bin" / "tool").chmod(0o755)
    final = backup(roots, backups, "2026-12-13", keep=3)
    assert mode(backups) == 0o700
    for path in [final, *final.rglob("*")]:
        assert mode(path) & 0o077 == 0, path
    assert mode(final / "visible" / "env") == 0o600
    assert (
        mode(final / "visible" / "bin" / "tool") == 0o700
    )  # the owner's execute bit stays
    assert mode(final / "state" / "agents" / "postdoc" / "proxy_token") == 0o600


def test_a_restored_file_and_the_moved_aside_files_are_private_too(roots, backups):
    (roots["visible"] / "env").write_text("TOKEN=abc\n")
    (roots["visible"] / "env").chmod(0o644)
    backup(roots, backups, "2026-12-13", keep=3)
    (roots["visible"] / "env").write_text("TOKEN=changed\n")
    record = restore(roots, backups, "2026-12-13")
    assert (roots["visible"] / "env").read_text() == "TOKEN=abc\n" and mode(
        roots["visible"] / "env"
    ) == 0o600
    lost = Path(record["lost_folder"])
    for path in [lost.parent, lost, *lost.rglob("*")]:
        assert mode(path) & 0o077 == 0, path
    assert (lost / "record.json").is_file()


def test_a_restore_refuses_a_backup_folder_that_others_can_change(roots, backups):
    """Anyone who could write there could plant files that the restore copies into the lab."""
    backup(roots, backups, "2026-12-13", keep=3)
    backups.chmod(0o770)
    with pytest.raises(ValueError, match="mode 700"):
        restore(roots, backups, "2026-12-13")


def test_a_backup_and_a_restore_refuse_a_parent_folder_that_group_or_others_can_write(
    roots, backups, tmp_path
):
    """Whoever can write the parent can rename the owner's 700 backup folder and put their own in its place."""
    backup(roots, backups, "2026-12-13", keep=3)
    try:
        for mode in (0o720, 0o702):
            tmp_path.chmod(mode)
            for run in (
                lambda: backup(roots, backups, "2026-12-14", keep=3),
                lambda: restore(roots, backups, "2026-12-13"),
            ):
                with pytest.raises(ValueError, match="chmod go-w"):
                    run()
        tmp_path.chmod(0o755)  # read and search are allowed
        restore(roots, backups, "2026-12-13")
    finally:
        tmp_path.chmod(0o700)


def test_a_restore_refuses_a_copy_that_differs_from_the_manifest(
    roots, backups, monkeypatch
):
    """The backup changed after the restore read it: every copy is checked against the manifest's SHA-256 before anything in the live lab is moved or replaced."""
    backup(roots, backups, "2026-12-13", keep=3)
    (roots["visible"] / "messages.json").write_text("changed after the backup\n")
    (roots["visible"] / "new_since_backup.txt").write_text("new\n")
    (
        roots["state"] / "events.jsonl"
    ).unlink()  # one file to put back, one changed, one new
    live = {
        p: p.read_bytes() for r in roots.values() for p in r.rglob("*") if p.is_file()
    }
    copy = backup_module._copy

    def corrupt(source, target, mode):
        copy(source, target, mode)
        if target.name == "messages.json":
            with target.open("ab") as handle:
                handle.write(b"x")

    monkeypatch.setattr(backup_module, "_copy", corrupt)
    with pytest.raises(backup_module.BackupError, match="differs from the manifest"):
        restore(roots, backups, "2026-12-13")
    assert {
        p: p.read_bytes() for r in roots.values() for p in r.rglob("*") if p.is_file()
    } == live  # the live lab is untouched, no temporary file left
    assert not (backups / "lost").exists() and not list(backups.glob("*.restoring"))


def test_a_failure_while_staging_a_restore_leaves_no_staging_folder_and_the_lab_unchanged(
    roots, backups, monkeypatch
):
    backup(roots, backups, "2026-12-13", keep=3)
    (roots["visible"] / "messages.json").write_text("changed\n")
    (roots["hidden"] / "queue.json").write_text("changed\n")
    live = {
        p: p.read_bytes() for r in roots.values() for p in r.rglob("*") if p.is_file()
    }
    real, count = backup_module._copy, []

    def failing(source, target, mode):
        count.append(1)
        if len(count) == 2:  # the second copy into the staging folder: a full disk, say
            raise OSError(28, "No space left on device")
        real(source, target, mode)

    monkeypatch.setattr(backup_module, "_copy", failing)
    with pytest.raises(OSError, match="No space"):
        restore(roots, backups, "2026-12-13")
    assert not list(backups.glob("*.restoring")) and not (backups / "lost").exists()
    assert {p: p.read_bytes() for r in roots.values() for p in r.rglob("*") if p.is_file()} == live  # fmt: skip


def test_a_copy_that_changes_on_its_way_into_the_lab_stops_the_restore_with_the_record_unfinished(
    roots, backups, monkeypatch
):
    backup(roots, backups, "2026-12-13", keep=3)
    (roots["visible"] / "messages.json").write_text("changed\n")
    real, count = backup_module._copy, []

    def corrupt(source, target, mode):
        count.append(1)
        real(source, target, mode)
        if len(count) == 2:  # the copy from the staging folder into the lab
            with target.open("ab") as handle:
                handle.write(b"x")

    monkeypatch.setattr(backup_module, "_copy", corrupt)
    with pytest.raises(backup_module.BackupError, match="run the same restore again"):
        restore(roots, backups, "2026-12-13")
    (record,) = (backups / "lost").glob("*/record.json")
    assert json.loads(record.read_text())["completed"] is False
    assert not (roots["visible"] / "messages.json").exists() and not list(roots["visible"].glob("*.tmp.*"))  # fmt: skip
    monkeypatch.setattr(backup_module, "_copy", real)
    assert restore(roots, backups, "2026-12-13")["completed"] is True


def test_the_next_backup_removes_a_stale_staging_folder(roots, backups):
    backups.mkdir(mode=0o700)
    (backups / "2026-12-12.restoring").mkdir(mode=0o700)
    backup(roots, backups, "2026-12-13", keep=3)
    assert not list(backups.glob("*.restoring"))


# ---------------------------------------------------------------- what is left out of a copy


def test_lock_files_temporary_files_and_worktrees_are_left_out(roots, backups):
    (roots["state"] / "serve.lock").write_text("{}")
    (roots["state"] / "serve.lock.claim").write_text("")
    (roots["state"] / "pings_sent.json.tmp.4242").write_text("half")
    (roots["visible"] / ".messages.json.k3j2.tmp").write_text("half")
    (roots["visible"] / "worktrees" / "1_1").mkdir(parents=True)
    (roots["visible"] / "worktrees" / "1_1" / "big.bin").write_text("x")
    final = backup(roots, backups, "2026-12-13", keep=3)
    held = {p.relative_to(final).as_posix() for p in final.rglob("*") if p.is_file()}
    assert held == {MANIFEST, *read_backup(final).files}
    assert not any(
        "lock" in name or "tmp" in name or "worktrees" in name for name in held
    )


def test_links_and_special_files_are_not_copied_and_never_followed(
    roots, backups, tmp_path
):
    outside = tmp_path / "outside_secret.txt"
    outside.write_text("not the lab's")
    (roots["visible"] / "link.txt").symlink_to(outside)
    (roots["visible"] / "linked_folder").symlink_to(tmp_path)
    os.mkfifo(roots["state"] / "pipe")
    final = backup(roots, backups, "2026-12-13", keep=3)
    manifest = read_backup(final)
    assert sorted(manifest.skipped) == [
        "state/pipe",
        "visible/link.txt",
        "visible/linked_folder",
    ]
    assert not any("outside" in name or "pipe" in name for name in manifest.files)
    assert "not the lab's" not in "".join(
        p.read_text() for p in final.rglob("*") if p.is_file()
    )


def test_a_root_that_is_missing_or_a_link_is_an_error_not_an_empty_backup(
    roots, backups, tmp_path
):
    (roots["hidden"] / "queue.json").unlink()
    roots["hidden"].rmdir()
    with pytest.raises(BackupError, match="hidden"):
        backup(roots, backups, "2026-12-13", keep=3)
    assert list_backups(backups) == [] and not list(backups.glob("*.partial"))
    (tmp_path / "real").mkdir()
    roots["hidden"].symlink_to(tmp_path / "real")
    with pytest.raises(BackupError, match="hidden"):
        backup(roots, backups, "2026-12-13", keep=3)


def test_a_folder_that_cannot_be_read_stops_the_backup_instead_of_being_skipped(
    roots, backups
):
    locked = roots["visible"] / "experiments" / "1"
    locked.chmod(0)
    try:
        with pytest.raises(PermissionError):
            backup(roots, backups, "2026-12-13", keep=3)
    finally:
        locked.chmod(0o700)
    assert list(backups.iterdir()) == []


def test_a_file_that_vanishes_during_the_backup_is_left_out(
    roots, backups, monkeypatch
):
    real = backup_module.sha256_file

    def vanishing(path):
        if path.name == "queue.json":
            path.unlink()
        return real(path)

    monkeypatch.setattr(backup_module, "sha256_file", vanishing)
    final = backup(roots, backups, "2026-12-13", keep=3)
    assert (
        "hidden/queue.json" not in read_backup(final).files
        and not (final / "hidden" / "queue.json").exists()
    )


def test_a_jsonl_log_is_copied_only_up_to_its_last_whole_line(roots, backups):
    log = roots["state"] / "events.jsonl"
    log.write_bytes(b'{"seq":1}\n{"seq":2}\n{"seq":3,"half')
    (roots["state"] / "only_half.jsonl").write_bytes(b'{"seq":1,"half')
    final = backup(roots, backups, "2026-12-13", keep=3)
    assert (final / "state" / "events.jsonl").read_bytes() == b'{"seq":1}\n{"seq":2}\n'
    assert (final / "state" / "only_half.jsonl").read_bytes() == b""
    read_backup(final)  # the manifest describes the cut copy
    assert log.read_bytes().endswith(b'"half')  # the live file is never touched


# ---------------------------------------------------------------------- hard links, retention


def test_an_unchanged_file_is_a_hard_link_to_the_previous_backup_and_a_changed_one_is_not(
    roots, backups
):
    backup(roots, backups, "2026-12-13", keep=3)
    (roots["visible"] / "messages.json").write_text(
        '{"next_id": 4, "messages": [1, 2, 3]}\n'
    )
    (roots["hidden"] / "queue.json").chmod(0o600)
    second = backup(roots, backups, "2026-12-14", keep=3)
    first = backups / "2026-12-13"
    assert (second / "hidden" / "queue.json").stat().st_ino == (
        first / "hidden" / "queue.json"
    ).stat().st_ino
    assert (second / "visible" / "messages.json").stat().st_ino != (
        first / "visible" / "messages.json"
    ).stat().st_ino
    assert (
        first / "visible" / "messages.json"
    ).read_text() == '{"next_id": 3, "messages": [1, 2]}\n'
    read_backup(first)
    read_backup(second)


def test_a_changed_mode_is_not_linked(roots, backups):
    backup(roots, backups, "2026-12-13", keep=3)
    (roots["hidden"] / "queue.json").chmod(0o700)
    second = backup(roots, backups, "2026-12-14", keep=3)
    assert mode(second / "hidden" / "queue.json") == 0o700
    assert mode(backups / "2026-12-13" / "hidden" / "queue.json") == 0o600


def test_removing_the_previous_backup_leaves_the_next_whole(roots, backups):
    backup(roots, backups, "2026-12-13", keep=1)
    backup(
        roots, backups, "2026-12-14", keep=1
    )  # prunes 12-13, whose files it links to
    assert list_backups(backups) == ["2026-12-14"]
    read_backup(backups / "2026-12-14")


def test_a_previous_backup_that_lost_a_file_does_not_break_the_next(roots, backups):
    backup(roots, backups, "2026-12-13", keep=3)
    (backups / "2026-12-13" / "hidden" / "queue.json").unlink()
    second = backup(roots, backups, "2026-12-14", keep=3)
    assert read_backup(second).files["hidden/queue.json"].sha256 == sha256_file(
        roots["hidden"] / "queue.json"
    )


def test_only_the_newest_keep_backups_stay_and_lost_is_never_pruned(roots, backups):
    backups.mkdir(mode=0o700)  # private, as backup() makes it
    (backups / "lost" / "20260101T000000Z").mkdir(parents=True)
    for day in range(10, 16):
        backup(roots, backups, f"2026-12-{day}", keep=3)
    assert list_backups(backups) == ["2026-12-13", "2026-12-14", "2026-12-15"]
    assert (backups / "lost" / "20260101T000000Z").is_dir()
    assert sorted(p.name for p in backups.iterdir()) == [
        "2026-12-13",
        "2026-12-14",
        "2026-12-15",
        "lost",
    ]


def test_keep_is_at_least_one_and_the_default_is_two_weeks():
    assert BackupConfig().keep == 14
    for bad in (0, -1, 1.5, "x"):
        with pytest.raises(pydantic.ValidationError):
            BackupConfig(keep=bad)
    with pytest.raises(pydantic.ValidationError):
        BackupConfig(timezone="Mars/Olympus")
    with pytest.raises(pydantic.ValidationError):
        BackupConfig(time="25:00")
    with pytest.raises(pydantic.ValidationError):
        BackupConfig(keeps=3)  # a misspelt key


# ------------------------------------------------------------------ interrupted backups


def test_a_backup_that_fails_midway_leaves_no_folder_of_either_name(
    roots, backups, monkeypatch
):
    calls = []
    real = backup_module._copy

    def failing(source, target, file_mode):
        calls.append(source)
        if len(calls) == 3:
            raise OSError(122, "Disk quota exceeded")
        real(source, target, file_mode)

    monkeypatch.setattr(backup_module, "_copy", failing)
    with pytest.raises(OSError, match="quota"):
        backup(roots, backups, "2026-12-13", keep=3)
    assert list(backups.iterdir()) == []


def test_a_killed_backup_is_never_taken_for_a_whole_one(roots, backups, tmp_path):
    """SIGKILL in the middle of a copy leaves ``<date>.partial``: not listed, not restorable, removed by the next backup."""
    script = textwrap.dedent("""
        import json, os, signal, sys
        from pathlib import Path
        import autoresearch.backup as b
        roots = {name: Path(path) for name, path in json.loads(sys.argv[1]).items()}
        real, count = b._copy, []
        def copy(source, target, mode):
            count.append(1)
            if len(count) == 3:
                os.kill(os.getpid(), signal.SIGKILL)
            real(source, target, mode)
        b._copy = copy
        b.backup(roots, Path(sys.argv[2]), "2026-12-13", 3)
    """)
    arguments = [
        json.dumps({name: str(path) for name, path in roots.items()}),
        str(backups),
    ]
    result = subprocess.run(
        [sys.executable, "-c", script, *arguments], capture_output=True, text=True
    )
    assert result.returncode == -signal.SIGKILL, result.stderr
    assert (backups / "2026-12-13.partial").is_dir() and not (
        backups / "2026-12-13"
    ).exists()
    assert list_backups(backups) == []
    with pytest.raises(BackupError, match="no complete backup of 2026-12-13"):
        restore(roots, backups, "2026-12-13")
    final = backup(
        roots, backups, "2026-12-13", keep=3
    )  # the same date again: the leftover is removed
    assert list(backups.iterdir()) == [final]
    read_backup(final)


def test_a_date_folder_without_a_manifest_is_not_a_backup(roots, backups):
    backup(roots, backups, "2026-12-13", keep=3)
    (backups / "2026-12-13" / MANIFEST).unlink()
    assert list_backups(backups) == []
    with pytest.raises(BackupError, match="no complete backup"):
        restore(roots, backups, "2026-12-13")
    with pytest.raises(BackupError, match="manifest"):
        read_backup(backups / "2026-12-13")


@pytest.mark.parametrize(
    "damage",
    [
        "flip",
        "truncate",
        "delete",
        "replace_by_link",
        "garbage_manifest",
        "wrong_manifest_field",
        "path_escape",
    ],
)
def test_a_damaged_backup_is_refused_before_anything_is_changed(
    roots, backups, tmp_path, damage
):
    final = backup(roots, backups, "2026-12-13", keep=3)
    victim = final / "visible" / "messages.json"
    if damage == "flip":
        data = bytearray(victim.read_bytes())
        data[3] ^= 1
        victim.write_bytes(bytes(data))
    elif damage == "truncate":
        victim.write_bytes(victim.read_bytes()[:-1])
    elif damage == "delete":
        victim.unlink()
    elif damage == "replace_by_link":
        data = victim.read_bytes()
        victim.unlink()
        (tmp_path / "elsewhere").write_bytes(data)
        victim.symlink_to(tmp_path / "elsewhere")
    elif damage == "garbage_manifest":
        (final / MANIFEST).write_text("{not json")
    elif damage == "wrong_manifest_field":
        manifest = json.loads((final / MANIFEST).read_text())
        manifest["files"]["visible/messages.json"]["sha256"] = "xyz"
        (final / MANIFEST).write_text(json.dumps(manifest))
    else:
        manifest = json.loads((final / MANIFEST).read_text())
        manifest["files"]["visible/../../escape"] = manifest["files"][
            "visible/messages.json"
        ]
        (final / MANIFEST).write_text(json.dumps(manifest))
    (roots["visible"] / "messages.json").write_text("live version\n")
    with pytest.raises(BackupError):
        restore(roots, backups, "2026-12-13")
    assert (roots["visible"] / "messages.json").read_text() == "live version\n"
    assert not (backups / "lost").exists()


# ------------------------------------------------------------------------------ restore


def test_a_damaged_message_file_is_restored_from_the_backup(roots, backups):
    """The Phase 1 recovery case: the live ``messages.json`` is garbage; the backup's is put back."""
    original = (roots["visible"] / "messages.json").read_bytes()
    backup(roots, backups, "2026-12-13", keep=3)
    (roots["visible"] / "messages.json").write_text('{"next_id": 1, "mess\x00\x00')
    record = restore(roots, backups, "2026-12-13", only=["visible/messages.json"])
    assert (roots["visible"] / "messages.json").read_bytes() == original
    assert [c["path"] for c in record["lost"]["changed"]] == ["visible/messages.json"]
    assert (
        record["lost"]["new_since_backup"] == []
        and record["lost"]["restored"] == []
        and record["completed"] is True
    )
    assert (
        (Path(record["lost_folder"]) / "visible" / "messages.json")
        .read_bytes()
        .startswith(b'{"next_id": 1, "mess')
    )


def test_a_whole_restore_puts_every_tree_back_and_lists_what_it_lost(roots, backups):
    backup(roots, backups, "2026-12-13", keep=3)
    snapshot = {
        p.relative_to(roots["state"].parent).as_posix(): p.read_bytes()
        for p in roots["state"].parent.rglob("*")
        if p.is_file()
    }
    (roots["visible"] / "messages.json").write_text(
        "changed\n"
    )  # changed since the backup
    (roots["visible"] / "experiments" / "2").mkdir()  # an experiment made since
    (roots["visible"] / "experiments" / "2" / "idea.json").write_text("{}\n")
    (roots["hidden"] / "queue.json").unlink()  # lost
    with (roots["state"] / "events.jsonl").open(
        "a"
    ) as log:  # three events written since
        log.write(
            '{"seq":3,"event":"a"}\n{"seq":4,"event":"a"}\n{"seq":5,"event":"c"}\n'
        )
    record = restore(roots, backups, "2026-12-13")
    assert {p.relative_to(roots["state"].parent).as_posix(): p.read_bytes() for p in roots["state"].parent.rglob("*") if p.is_file()} == snapshot  # fmt: skip
    lost = record["lost"]
    assert sorted(c["path"] for c in lost["changed"]) == [
        "state/events.jsonl",
        "visible/messages.json",
    ]
    assert [c["path"] for c in lost["new_since_backup"]] == [
        "visible/experiments/2/idea.json"
    ]
    assert [c["path"] for c in lost["restored"]] == ["hidden/queue.json"]
    assert lost["new_since_backup"][0]["bytes"] == 3 and lost["new_since_backup"][0][
        "modified"
    ].endswith("Z")
    assert record["events_lost"] == {"count": 3, "by_event": {"a": 2, "c": 1}}
    folder = Path(record["lost_folder"])
    assert (
        folder / "visible" / "experiments" / "2" / "idea.json"
    ).read_text() == "{}\n"  # nothing is deleted
    assert json.loads((folder / "record.json").read_text()) == record
    assert record["backup"] == "2026-12-13" and record["scope"] == "all"


def test_files_already_equal_to_the_backup_are_not_touched(roots, backups):
    backup(roots, backups, "2026-12-13", keep=3)
    untouched = roots["hidden"] / "queue.json"
    before = untouched.stat()
    (roots["visible"] / "messages.json").write_text("changed\n")
    restore(roots, backups, "2026-12-13")
    after = untouched.stat()
    assert (after.st_ino, after.st_mtime_ns) == (before.st_ino, before.st_mtime_ns)


def test_a_scope_restricts_what_is_replaced_and_what_is_moved_aside(roots, backups):
    backup(roots, backups, "2026-12-13", keep=3)
    (roots["visible"] / "messages.json").write_text("changed\n")
    (roots["hidden"] / "queue.json").write_text("changed\n")
    (roots["visible"] / "experiments" / "2").mkdir()
    (roots["visible"] / "experiments" / "2" / "idea.json").write_text("{}\n")
    record = restore(roots, backups, "2026-12-13", only=["hidden"])
    assert (roots["hidden"] / "queue.json").read_text() == "{}\n"
    assert (roots["visible"] / "messages.json").read_text() == "changed\n"
    assert (roots["visible"] / "experiments" / "2" / "idea.json").exists()
    assert [c["path"] for c in record["lost"]["changed"]] == ["hidden/queue.json"]
    restore(
        roots, backups, "2026-12-13", only=["visible/experiments"]
    )  # a folder: the new experiment moves aside
    assert not (roots["visible"] / "experiments" / "2").exists()
    assert (roots["visible"] / "messages.json").read_text() == "changed\n"


@pytest.mark.parametrize(
    "name",
    [
        "",
        "nowhere",
        "visible/nothing.json",
        "visible/..",
        "../state",
        "/state",
        "state//x",
        "visible/messages",
        "stat",
    ],
)
def test_a_name_that_matches_nothing_in_the_backup_is_refused(roots, backups, name):
    backup(roots, backups, "2026-12-13", keep=3)
    (roots["visible"] / "messages.json").write_text("changed\n")
    with pytest.raises((BackupError, ValueError)):
        restore(roots, backups, "2026-12-13", only=[name])
    assert (roots["visible"] / "messages.json").read_text() == "changed\n" and not (
        backups / "lost"
    ).exists()


def test_an_unknown_date_is_refused_and_the_available_ones_are_named(roots, backups):
    backup(roots, backups, "2026-12-13", keep=3)
    with pytest.raises(
        BackupError, match=r"2026-12-12.*complete ones: \['2026-12-13'\]"
    ):
        restore(roots, backups, "2026-12-12")
    with pytest.raises(ValueError):
        restore(roots, backups, "latest")
    with pytest.raises(BackupError, match="none"):
        restore(roots, backups.parent / "no_such_folder", "2026-12-12")


def test_a_lost_root_is_made_again(roots, backups):
    backup(roots, backups, "2026-12-13", keep=3)
    for path in sorted(roots["hidden"].rglob("*"), reverse=True):
        path.unlink()
    roots["hidden"].rmdir()  # purged scratch
    record = restore(roots, backups, "2026-12-13")
    assert (roots["hidden"] / "queue.json").read_text() == "{}\n"
    assert [c["path"] for c in record["lost"]["restored"]] == ["hidden/queue.json"]


def test_an_interrupted_restore_says_so_and_running_it_again_finishes(
    roots, backups, monkeypatch
):
    backup(roots, backups, "2026-12-13", keep=3)
    (roots["visible"] / "messages.json").write_text("changed\n")
    (roots["hidden"] / "queue.json").write_text("changed\n")
    real, count = backup_module._copy, []

    def failing(source, target, file_mode):
        count.append(1)
        if (
            len(count) == 4
        ):  # two copies into the staging folder, then the second put back into the lab
            raise OSError(5, "I/O error")
        real(source, target, file_mode)

    monkeypatch.setattr(backup_module, "_copy", failing)
    with pytest.raises(OSError, match="I/O"):
        restore(roots, backups, "2026-12-13")
    (first,) = (backups / "lost").iterdir()
    assert (
        json.loads((first / "record.json").read_text())["completed"] is False
    )  # written before the first change
    monkeypatch.setattr(backup_module, "_copy", real)
    record = restore(roots, backups, "2026-12-13")
    assert record["completed"] is True
    assert (
        roots["visible"] / "messages.json"
    ).read_text() == '{"next_id": 3, "messages": [1, 2]}\n'
    assert (roots["hidden"] / "queue.json").read_text() == "{}\n"
    assert not list(roots["state"].parent.rglob("*.tmp.*"))
    assert not list(
        backups.glob("*.restoring")
    )  # the staging folder is gone after the rerun


def test_the_notebook_commits_since_the_backup_are_listed_and_the_notebook_is_not_changed(
    roots, backups, tmp_path
):
    notebook = tmp_path / "notebook"
    notebook.mkdir()
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    for args in (["init", "-q", "-b", "main"],):
        subprocess.run([*GIT, "-C", notebook, *args], check=True, env=env)
    (notebook / "old.md").write_text("old\n")
    old = {
        "GIT_AUTHOR_DATE": "2020-01-01T00:00:00Z",
        "GIT_COMMITTER_DATE": "2020-01-01T00:00:00Z",
    }
    subprocess.run([*GIT, "-C", notebook, "add", "."], check=True, env=env)
    subprocess.run(
        [*GIT, "-C", notebook, "commit", "-q", "-m", "old"],
        check=True,
        env={**env, **old},
    )
    final = backup(roots, backups, "2026-12-13", keep=3)
    manifest = json.loads((final / MANIFEST).read_text())
    manifest["created_at"] = "2026-12-13T00:00:00Z"  # a fixed time for the test
    (final / MANIFEST).write_text(json.dumps(manifest))
    (notebook / "new card.md").write_text("new\n")
    subprocess.run([*GIT, "-C", notebook, "add", "."], check=True, env=env)
    subprocess.run(
        [*GIT, "-C", notebook, "commit", "-q", "-m", "new"],
        check=True,
        env={
            **env,
            "GIT_AUTHOR_DATE": "2026-12-14T00:00:00Z",
            "GIT_COMMITTER_DATE": "2026-12-14T00:00:00Z",
        },
    )
    head = subprocess.run(
        [*GIT, "-C", notebook, "rev-parse", "HEAD"],
        check=True,
        env=env,
        capture_output=True,
        text=True,
    ).stdout
    record = restore(roots, backups, "2026-12-13", notebook=notebook)
    assert record["notebook_since_backup"] == {"commits": 1, "files": ["new card.md"]}
    assert (
        subprocess.run(
            [*GIT, "-C", notebook, "rev-parse", "HEAD"],
            check=True,
            env=env,
            capture_output=True,
            text=True,
        ).stdout
        == head
    )


@pytest.mark.parametrize("notebook", [None, "no_notebook", "not_a_repository"])
def test_a_notebook_that_cannot_be_read_is_reported_not_fatal(
    roots, backups, tmp_path, notebook
):
    (tmp_path / "not_a_repository").mkdir()
    backup(roots, backups, "2026-12-13", keep=3)
    (roots["hidden"] / "queue.json").write_text("changed\n")
    record = restore(
        roots, backups, "2026-12-13", notebook=notebook and tmp_path / notebook
    )
    assert "error" in record["notebook_since_backup"] and record["completed"] is True
    assert (roots["hidden"] / "queue.json").read_text() == "{}\n"


# --------------------------------------------------------------------------- the schedule


def test_the_backup_is_due_after_its_time_when_the_day_has_none():
    zone = ZoneInfo("America/Los_Angeles")
    at = dt.time(3, 0)
    folder = Path("/nonexistent")
    assert (
        seconds_until_backup(dt.datetime(2026, 12, 13, 2, 0, tzinfo=zone), at, folder)
        == 3600
    )
    assert (
        seconds_until_backup(dt.datetime(2026, 12, 13, 3, 0, tzinfo=zone), at, folder)
        == 0
    )
    assert (
        seconds_until_backup(dt.datetime(2026, 12, 13, 14, 10, tzinfo=zone), at, folder)
        == 0
    )  # the lab was down at 03:00


def test_after_tonights_backup_the_next_wait_is_until_tomorrow(roots, backups):
    backup(roots, backups, "2026-12-13", keep=3)
    zone = ZoneInfo("America/Los_Angeles")
    now = dt.datetime(2026, 12, 13, 14, 10, tzinfo=zone)
    assert seconds_until_backup(now, dt.time(3, 0), backups) == 12 * 3600 + 50 * 60
    assert (
        seconds_until_backup(
            dt.datetime(2026, 12, 13, 23, 59, 59, tzinfo=zone), dt.time(0, 0), backups
        )
        == 1
    )


def test_a_date_folder_without_a_manifest_does_not_count_as_tonights_backup(backups):
    (backups / "2026-12-13").mkdir(parents=True)
    now = dt.datetime(2026, 12, 13, 14, 10, tzinfo=ZoneInfo("UTC"))
    assert seconds_until_backup(now, dt.time(3, 0), backups) == 0


def test_the_date_in_a_backups_name_is_the_date_in_the_configured_zone(
    roots, backups, monkeypatch
):
    """At 23:30 Pacific on 12 Dec it is already 13 Dec in UTC; the name follows ``timezone``."""
    instant = dt.datetime(
        2026, 12, 13, 7, 30, tzinfo=dt.UTC
    )  # 23:30 on 12 Dec in Los Angeles

    class Clock(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz)

    monkeypatch.setattr(
        backup_module, "dt", types.SimpleNamespace(**{**vars(dt), "datetime": Clock})
    )  # this module's clock only
    backups.mkdir(
        mode=0o700
    )  # the parent of each zone's folder: it must not be group-writable (this login node's umask is 007)

    async def once(zone):
        stop = asyncio.Event()
        task = asyncio.create_task(
            run_backups(
                roots,
                backups / zone.replace("/", "_"),
                BackupConfig(time="00:00", timezone=zone),
                stop,
            )
        )
        await asyncio.to_thread(
            wait_for,
            lambda: list_backups(backups / zone.replace("/", "_")),
            "the backup",
        )
        stop.set()
        await task

    asyncio.run(once("America/Los_Angeles"))
    asyncio.run(once("UTC"))
    assert list_backups(backups / "America_Los_Angeles") == [
        "2026-12-12"
    ] and list_backups(backups / "UTC") == ["2026-12-13"]


def test_the_loop_backs_up_when_due_then_waits_and_stops_when_told(roots, backups):
    async def go():
        stop = asyncio.Event()
        task = asyncio.create_task(
            run_backups(
                roots, backups, BackupConfig(time="00:00", timezone="UTC"), stop
            )
        )
        await asyncio.to_thread(wait_for, lambda: list_backups(backups), "the backup")
        assert not task.done()
        stop.set()
        await asyncio.wait_for(task, 30)

    began = dt.datetime.now(dt.UTC).date().isoformat()
    asyncio.run(go())
    # One backup, named for the day the loop started. Across midnight UTC the name may be either day, and the new day's
    # slot may come due before the loop stops, so both days are allowed and nothing else (D-277).
    dates = list_backups(backups)
    assert dates and set(dates) <= {began, dt.datetime.now(dt.UTC).date().isoformat()}
    read_backup(backups / dates[0])


def test_a_failing_backup_is_logged_and_does_not_end_the_loop(
    roots, backups, caplog, monkeypatch
):
    monkeypatch.setattr(backup_module, "RETRY_S", 0.05)
    roots["hidden"].rename(roots["hidden"].with_name("moved"))

    async def go():
        stop = asyncio.Event()
        task = asyncio.create_task(
            run_backups(
                roots, backups, BackupConfig(time="00:00", timezone="UTC"), stop
            )
        )
        await asyncio.to_thread(
            wait_for,
            lambda: "backup failed" in caplog.text,
            "the first attempt to fail",
        )
        assert not task.done()
        roots["hidden"].with_name("moved").rename(
            roots["hidden"]
        )  # the trouble goes away
        await asyncio.to_thread(
            wait_for, lambda: list_backups(backups), "the retry to succeed"
        )
        stop.set()
        await asyncio.wait_for(task, 30)

    with caplog.at_level(logging.ERROR):
        asyncio.run(go())
    assert "backup failed" in caplog.text
    assert (
        len(list_backups(backups)) == 1
    )  # tried again after the retry wait, and succeeded


# ------------------------------------------------------- restore_lab: the lock and the lab


@pytest.fixture
def labbed(lab):
    """A lab with its configuration, a backup of its trees, and a damaged message file."""
    lab.write_config()
    roots = backup_roots(lab.private, lab.scratch)
    (roots["visible"] / "messages.json").write_text('{"next_id": 2, "messages": [1]}\n')
    (lab.state / "agents").mkdir()
    backup(roots, lab.private / "backups", "2026-12-13", keep=3)
    (roots["visible"] / "messages.json").write_text("garbage")
    return lab


def test_restore_lab_restores_when_no_lab_manager_runs(labbed):
    record = restore_lab(labbed.private, "2026-12-13", ["visible/messages.json"])
    assert (
        labbed.scratch / "project" / ".the_lab" / "messages.json"
    ).read_text() == '{"next_id": 2, "messages": [1]}\n'
    assert (
        record["completed"] and "error" in record["notebook_since_backup"]
    )  # the fixture's notebook is not a git repository


def test_restore_refuses_while_a_live_lock_record_exists_and_changes_nothing(labbed):
    claim_lock(labbed.state, Path("/tmp/s"))
    with pytest.raises(LockHeld, match="restore needs the lab stopped"):
        restore_lab(labbed.private, "2026-12-13")
    assert (
        labbed.scratch / "project" / ".the_lab" / "messages.json"
    ).read_text() == "garbage"
    assert not (labbed.private / "backups" / "lost").exists()
    assert (labbed.state / "serve.lock").exists()  # the live record is left alone


def test_restore_refuses_a_lock_record_of_another_host(labbed):
    record = {
        "host": "some-other-node",
        "pid": 1,
        "process_start": 1,
        "started_at": "2026-12-13T00:00:00Z",
        "sockets": "/tmp/x",
    }
    (labbed.state / "serve.lock").write_text(json.dumps(record))
    with pytest.raises(LockHeld, match="some-other-node"):
        restore_lab(labbed.private, "2026-12-13")
    assert (
        labbed.scratch / "project" / ".the_lab" / "messages.json"
    ).read_text() == "garbage"


@pytest.mark.parametrize("content", ["not json", "{}", '{"host": 1}', ""])
def test_restore_refuses_a_lock_record_it_cannot_read(labbed, content):
    (labbed.state / "serve.lock").write_text(content)
    with pytest.raises(LockHeld, match="cannot be read"):
        restore_lab(labbed.private, "2026-12-13")
    assert (
        labbed.scratch / "project" / ".the_lab" / "messages.json"
    ).read_text() == "garbage"


def finished_pid() -> int:
    child = subprocess.Popen(["true"])
    child.wait()
    return child.pid


def stale_record(sockets: Path) -> dict:
    return {
        "host": socket.gethostname(),
        "pid": finished_pid(),
        "process_start": 1,
        "started_at": "2026-12-13T00:00:00Z",
        "sockets": str(sockets),
    }


def test_restore_goes_ahead_after_a_crash_left_a_stale_lock_record(labbed):
    (labbed.state / "serve.lock").write_text(json.dumps(stale_record(labbed.sockets)))
    assert restore_lab(labbed.private, "2026-12-13", ["visible/messages.json"])[
        "completed"
    ]
    assert (
        labbed.state / "serve.lock"
    ).exists()  # not the restore's to remove: `start` replaces a stale record


def test_restore_refuses_while_a_server_of_a_dead_lab_manager_still_listens(labbed):
    (labbed.state / "serve.lock").write_text(json.dumps(stale_record(labbed.sockets)))
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(labbed.sockets / "thelab-hidden.sock"))
        server.listen()
        with pytest.raises(LockHeld, match=r"thelab-hidden\.sock"):
            restore_lab(labbed.private, "2026-12-13")
    assert (
        labbed.scratch / "project" / ".the_lab" / "messages.json"
    ).read_text() == "garbage"


def test_a_start_or_a_second_restore_in_progress_blocks_restore(labbed):
    import fcntl

    with (labbed.state / "serve.lock.claim").open("a") as other:
        fcntl.flock(other, fcntl.LOCK_EX)
        with pytest.raises(LockHeld, match="another restore"):
            restore_lab(labbed.private, "2026-12-13")
    assert (
        labbed.scratch / "project" / ".the_lab" / "messages.json"
    ).read_text() == "garbage"


def test_a_lock_claim_waits_for_a_restore_in_progress(labbed, monkeypatch):
    """``serve`` started during a short restore waits in ``claim_lock`` until it is done (a long one: see the review tests)."""
    import threading

    seen = {}
    real = lab_manager.restore

    def slow(*args, **kwargs):
        claimer = threading.Thread(
            target=lambda: seen.update(record=claim_lock(labbed.state, Path("/tmp/s")))
        )
        claimer.start()
        claimer.join(0.5)
        seen["blocked"] = claimer.is_alive() and "record" not in seen
        result = real(*args, **kwargs)
        seen["claimer"] = claimer
        return result

    monkeypatch.setattr(lab_manager, "restore", slow)
    restore_lab(labbed.private, "2026-12-13", ["visible/messages.json"])
    seen["claimer"].join(30)
    assert seen["blocked"] and seen["record"]["pid"] == os.getpid()


def test_restore_lab_refuses_a_missing_backup_and_a_bad_configuration(labbed, tmp_path):
    with pytest.raises(BackupError, match="no complete backup"):
        restore_lab(labbed.private, "2026-01-01")
    (labbed.private / "lab.yaml").write_text("lab: {instance: other}\n")
    with pytest.raises((ValueError, KeyError, pydantic.ValidationError)):
        restore_lab(labbed.private, "2026-12-13")


def test_the_command_line_restores_and_prints_the_record_and_the_next_step(
    labbed, capsys
):
    main(
        [
            "restore",
            str(labbed.private),
            "2026-12-13",
            "--only",
            "visible/messages.json",
        ]
    )
    out = capsys.readouterr().out
    assert (
        "1 files replaced" in out
        and "record and the moved files" in out
        and f"next: autoresearch start {labbed.private}" in out
    )
    assert (
        labbed.scratch / "project" / ".the_lab" / "messages.json"
    ).read_text() == '{"next_id": 2, "messages": [1]}\n'
    with pytest.raises(SystemExit):
        main(["restore", str(labbed.private)])  # a date is required


def test_the_command_line_refuses_while_the_lock_is_live(labbed):
    claim_lock(labbed.state, Path("/tmp/s"))
    with pytest.raises(LockHeld):
        main(["restore", str(labbed.private), "2026-12-13"])
    assert process_start(os.getpid())  # the test process holds the record


# ------------------------------------------------------------------ serve takes the backups


def test_serve_backs_up_when_due_and_restore_waits_for_it_to_stop(lab):
    """``serve`` writes the night's backup of both servers' folders and ``state/``; ``restore`` refuses until serve has stopped."""
    lab.write_config(backup={"time": "00:00", "timezone": "UTC", "keep": 2})
    lab.sessions().create("postdoc")
    lab.sync_registry()
    (lab.scratch / "project" / ".the_lab" / "messages.json").write_text(
        '{"next_id": 1, "messages": []}\n'
    )
    (lab.state / "events.jsonl").write_text('{"seq":1,"event":"x"}\n')
    process = run_serve(lab)
    folder = lab.private / "backups"
    wait_for(lambda: list_backups(folder), "the first backup")
    (date,) = list_backups(folder)
    manifest = read_backup(folder / date)
    assert {
        "visible/messages.json",
        "state/events.jsonl",
        "state/agents/postdoc/resume.json",
    } <= set(manifest.files)
    assert not any(name.startswith("state/serve.lock") for name in manifest.files)
    with pytest.raises(LockHeld, match="restore needs the lab stopped"):
        restore_lab(lab.private, date)
    stop_serve(lab)
    process.wait(30)
    assert restore_lab(lab.private, date)["completed"]


# ------------------------------------------------- adversarial review (docs/notes/research/2026-12-13_review_wp12.md)


@pytest.mark.parametrize("damage", ["bytes", "link"])
def test_a_damaged_or_replaced_file_of_the_previous_backup_is_copied_not_linked(
    roots, backups, tmp_path, damage
):
    """A hard link to a bad previous file would carry the damage into every later night (R1)."""
    first = backup(roots, backups, "2026-12-12", keep=3)
    kept = first / "visible" / "messages.json"
    outside = tmp_path / "outside.json"
    if damage == "bytes":
        kept.write_bytes(b"X" * kept.stat().st_size)  # in place, same size
    else:  # the same bytes, but in a file that is not the backup's
        outside.write_bytes(kept.read_bytes())
        kept.unlink()
        kept.symlink_to(outside)
    second = backup(roots, backups, "2026-12-13", keep=3)
    read_backup(second)  # whole, although the first is not
    if damage == "link":
        assert (
            second / "visible" / "messages.json"
        ).stat().st_ino != outside.stat().st_ino


@pytest.mark.parametrize("only", [[], ["visible/experiments/1/idea.json"]])
def test_restore_never_writes_through_a_folder_link_planted_in_the_live_tree(
    roots, backups, tmp_path, only
):
    """A link where the backup has a folder is moved aside, not written through (R2)."""
    backup(roots, backups, "2026-12-13", keep=3)
    outside = tmp_path / "outside"
    outside.mkdir()
    outside.chmod(0o755)
    shutil.rmtree(roots["visible"] / "experiments")
    (roots["visible"] / "experiments").symlink_to(outside)
    record = restore(roots, backups, "2026-12-13", only=only)
    assert list(outside.iterdir()) == [] and mode(outside) == 0o755
    assert not (roots["visible"] / "experiments").is_symlink()
    assert (
        roots["visible"] / "experiments" / "1" / "idea.json"
    ).read_text() == '{"idea": 1}\n'
    assert "visible/experiments" in [
        i["path"] for i in record["lost"]["new_since_backup"]
    ]
    assert (Path(record["lost_folder"]) / "visible" / "experiments").is_symlink()


def test_a_scoped_restore_moves_aside_a_file_where_the_backup_has_a_folder(
    roots, backups
):
    """Out of scope, but in the way: left in place it stopped the restore after the moves (R6)."""
    backup(roots, backups, "2026-12-13", keep=3)
    shutil.rmtree(roots["visible"] / "experiments")
    (roots["visible"] / "experiments").write_text("a file now\n")
    record = restore(
        roots, backups, "2026-12-13", only=["visible/experiments/1/idea.json"]
    )
    assert record["completed"]
    assert (
        roots["visible"] / "experiments" / "1" / "idea.json"
    ).read_text() == '{"idea": 1}\n'
    assert (
        Path(record["lost_folder"]) / "visible" / "experiments"
    ).read_text() == "a file now\n"


def test_the_backup_loop_survives_an_error_outside_the_copy(
    roots, backups, caplog, monkeypatch
):
    """An unreadable backups folder makes the due-time check raise; the task must not die (R3).

    A dead task stops all later backups silently, and ``serve``'s ``await`` of it at shutdown
    would raise before the servers are stopped and the lock is released.
    """
    monkeypatch.setattr(backup_module, "RETRY_S", 0.05)
    backups.mkdir()
    backups.chmod(0)

    async def go():
        stop = asyncio.Event()
        task = asyncio.create_task(
            run_backups(
                roots, backups, BackupConfig(time="00:00", timezone="UTC"), stop
            )
        )
        await asyncio.to_thread(
            wait_for,
            lambda: "backup failed" in caplog.text,
            "the first attempt to fail",
        )
        done = task.done()
        backups.chmod(0o700)  # the trouble goes away
        await asyncio.to_thread(
            wait_for, lambda: list_backups(backups), "the retry to succeed"
        )
        stop.set()
        await asyncio.wait_for(task, 30)
        return done

    try:
        with caplog.at_level(logging.ERROR):
            assert not asyncio.run(go())
    finally:
        backups.chmod(0o700)
    assert "backup failed" in caplog.text and len(list_backups(backups)) == 1


def test_a_serve_started_during_a_long_restore_gives_up_instead_of_starting_after_it(
    labbed, monkeypatch
):
    """``claim_lock`` blocked in ``flock`` ignores ``start``'s SIGHUP (measured), so it must not wait without end (R4)."""
    monkeypatch.setattr(lab_manager, "CLAIM_WAIT_S", 0.5, raising=False)
    seen: dict = {}

    def claim():
        try:
            seen["record"] = claim_lock(labbed.state, Path("/tmp/s"))
        except LockHeld as error:
            seen["refused"] = str(error)

    with (labbed.state / "serve.lock.claim").open("a") as restoring:
        fcntl.flock(restoring, fcntl.LOCK_EX)
        claimer = threading.Thread(target=claim, daemon=True)
        claimer.start()
        claimer.join(30)
        gave_up = not claimer.is_alive()
    claimer.join(30)
    assert gave_up and "restore" in seen.get("refused", "")
    # A short hold (a racing start's claim) is waited out.
    with (labbed.state / "serve.lock.claim").open("a") as racing:
        fcntl.flock(racing, fcntl.LOCK_EX)
        claimer = threading.Thread(target=claim, daemon=True)
        claimer.start()
        claimer.join(0.2)
    claimer.join(30)
    assert seen["record"]["pid"] == os.getpid()
