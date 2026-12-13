"""The backup and the restore against the real, pinned the_lab.api (WP12; marker ``the_lab_api``).

The server is started the way the lab manager starts it (``start_server``). The test writes
messages, backs up while the servers run and are written to, damages the message store, restores,
starts the server again and reads the messages back through its API. Skipped without the patched
the_lab.api (``scripts/install_the_lab_api.sh``).
"""

import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import httpx
import pytest
from autoresearch.backup import backup, backup_roots, read_backup
from autoresearch.lab_manager import restore_lab, start_server

from helpers import ADMIN, GIT_IDENTITY, wait_for

PYTHON = (
    Path(os.environ.get("AUTORESEARCH_SCRATCH", "/nonexistent"))
    / "venvs"
    / "the_lab"
    / "bin"
    / "python"
)
pytestmark = [
    pytest.mark.the_lab_api,
    pytest.mark.skipif(
        not PYTHON.exists(),
        reason="needs the patched the_lab.api (scripts/install_the_lab_api.sh)",
    ),
]
SERVERS = {
    "visible": ("thelab", "project"),
    "hidden": ("thelab-hidden", "project-hidden"),
}


class Servers:
    """The two real servers of a lab, each on its own repository, with a client for each."""

    def __init__(self, lab):
        self.lab, self.running, self.homes, self.clients = lab, {}, [], {}
        for _, repo in SERVERS.values():
            for args in (
                ["init", "-q", "-b", "main"],
                ["commit", "-q", "--allow-empty", "-m", "initial"],
            ):
                subprocess.run(
                    ["git", "-C", lab.scratch / repo, *args],
                    check=True,
                    env={**os.environ, **GIT_IDENTITY},
                )

    def start(self, label: str) -> httpx.Client:
        name, repo = SERVERS[label]
        home = Path(tempfile.mkdtemp(prefix="ar-h"))
        self.homes.append(home)
        self.running[label] = start_server(
            name,
            PYTHON,
            self.lab.scratch / repo,
            self.lab.sockets,
            home,
            ADMIN,
            "10/300",
        )
        self.clients[label] = httpx.Client(transport=httpx.HTTPTransport(uds=str(self.lab.sockets / f"{name}.sock")), base_url="http://x", auth=ADMIN, timeout=60)  # fmt: skip
        return self.clients[label]

    def stop(self, label: str) -> None:
        """A clean stop: the server flushes its write-behind message store at exit."""
        self.clients.pop(label).close()
        self.running[label].terminate()
        self.running.pop(label).wait(30)

    def texts(self, label: str) -> list[str]:
        return sorted(
            m["text"]
            for m in self.clients[label]
            .get("/api/v1/messages", params={"limit": 100})
            .json()["messages"]
        )


@pytest.fixture
def servers(lab):
    lab.write_config()
    built = Servers(lab)
    yield built
    for label in list(built.running):
        built.stop(label)
    for home in built.homes:
        shutil.rmtree(home, ignore_errors=True)


def post(servers, label, text):
    assert (
        servers.clients[label]
        .post("/api/v1/messages", json={"to": "all", "text": text})
        .status_code
        == 201
    )


def flushed(lab, label, count):
    """Wait for the server's write-behind (up to 1 s, measured) to put ``count`` messages in ``messages.json``."""
    path = lab.scratch / SERVERS[label][1] / ".the_lab" / "messages.json"
    return wait_for(
        lambda: path.exists() and path.read_text().count('"text"') >= count,
        f"{count} messages in {path}",
        15,
    )


def test_messages_written_before_a_backup_are_back_after_the_store_is_damaged_and_restored(
    lab, servers
):
    """The Phase 1 recovery case: a damaged message file restored from the backup, with both servers running during the backup."""
    for label in SERVERS:
        servers.start(label)
    for i in range(3):
        post(servers, "visible", f"visible message {i}")
    post(servers, "hidden", "hidden message 0")
    flushed(lab, "visible", 3)
    flushed(lab, "hidden", 1)

    # Back up while both servers run and the visible one is written to the whole time.
    writing, posted = threading.Event(), []

    def keep_posting():
        while not writing.is_set():
            post(servers, "visible", f"during backup {len(posted)}")
            posted.append(1)
            time.sleep(0.01)

    writer = threading.Thread(target=keep_posting)
    writer.start()
    try:
        roots = backup_roots(lab.private, lab.scratch)
        copies = [
            backup(roots, lab.private / "backups", f"2026-12-{day}", keep=5)
            for day in (11, 12, 13)
        ]  # three nights
    finally:
        writing.set()
        writer.join()
    for copy in copies:
        manifest = read_backup(copy)  # every file whole and equal to its manifest
        assert (
            "visible/messages.json" in manifest.files
            and "hidden/messages.json" in manifest.files
        )
        assert (
            "visible/instance.id" in manifest.files
            and "hidden/queue.json" in manifest.files
        )
    stored = (copies[-1] / "visible" / "messages.json").read_text()
    assert stored.count('"text"') >= 3 and stored.endswith(
        "\n"
    )  # one whole version of the file, never a torn one
    in_backup = {m["text"] for m in json.loads(stored)["messages"]}
    assert {f"visible message {i}" for i in range(3)} <= in_backup

    # A message after the last backup, then a clean stop of both servers.
    post(servers, "visible", "after the backup")
    flushed(lab, "visible", stored.count('"text"') + 1)
    for label in list(SERVERS):
        servers.stop(label)
    live = lab.scratch / "project" / ".the_lab" / "messages.json"
    assert "after the backup" in live.read_text()

    # Damage the visible store: a cut-off file, as a full disk or a killed writer can leave.
    damaged = live.read_text()[:150]
    live.write_text(damaged)

    record = restore_lab(lab.private, "2026-12-13", ["visible/messages.json"])
    assert record["completed"] and [c["path"] for c in record["lost"]["changed"]] == [
        "visible/messages.json"
    ]
    assert (
        Path(record["lost_folder"]) / "visible" / "messages.json"
    ).read_text() == damaged  # kept, not deleted

    servers.start("visible")
    servers.start("hidden")
    texts = servers.texts("visible")
    assert {f"visible message {i}" for i in range(3)} <= set(texts)
    assert (
        "after the backup" not in texts
    )  # written after the backup: the restore loses it, and says so
    assert servers.texts("hidden") == ["hidden message 0"]
    # The restored store is a working one: new messages get new ids and are kept.
    post(servers, "visible", "a message after the restore")
    assert "a message after the restore" in servers.texts("visible")
    assert len({m["id"] for m in servers.clients["visible"].get("/api/v1/messages", params={"limit": 100}).json()["messages"]}) == len(servers.texts("visible"))  # fmt: skip


def test_a_whole_restore_after_the_store_is_deleted_brings_back_both_servers_files(
    lab, servers
):
    for label in SERVERS:
        servers.start(label)
    post(servers, "visible", "visible kept")
    post(servers, "hidden", "hidden kept")
    flushed(lab, "visible", 1)
    flushed(lab, "hidden", 1)
    backup(
        backup_roots(lab.private, lab.scratch),
        lab.private / "backups",
        "2026-12-13",
        keep=3,
    )
    for label in list(SERVERS):
        servers.stop(label)
    for _, repo in SERVERS.values():
        shutil.rmtree(lab.scratch / repo / ".the_lab")  # scratch purged them
    record = restore_lab(lab.private, "2026-12-13")
    assert (
        record["completed"]
        and not record["lost"]["changed"]
        and record["lost"]["restored"]
    )
    for label in SERVERS:
        servers.start(label)
    assert servers.texts("visible") == ["visible kept"] and servers.texts("hidden") == [
        "hidden kept"
    ]
