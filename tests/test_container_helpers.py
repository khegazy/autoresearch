"""``helpers.run_container`` and ``helpers.start_container`` repeat a container start that fails in podman's network helper (the flake of the site tests, 25 Dec 2026), and nothing else."""

import os

import pytest
from autoresearch.sessions import START_ATTEMPTS

from helpers import run_container, start_container

TRANSIENT_LINE = "netlink: Unexpected sequence number (0 != 35)"
# A stand-in ``podman-hpc``. ``run``: the first $dir/fails starts print $dir/text (to stdout, as a terminal would)
# and end with status 126; a later start ends at once (``run quick``) or lives 30 s as the container (``run long``).
# ``ps``: lists the container as running once a start has worked.
FAKE = """#!/bin/sh
dir=$(dirname "$0")
[ "$1" = ps ] && { [ -e "$dir/up" ] && echo running; exit 0; }
echo x >> "$dir/calls"
if [ "$(wc -l < "$dir/calls")" -le "$(cat "$dir/fails")" ]; then cat "$dir/text"; exit 126; fi
[ "$2" = quick ] && exit 0
touch "$dir/up"; exec sleep 30
"""


@pytest.fixture
def podman(tmp_path, monkeypatch):
    """The stand-in first on ``PATH``; returns ``fail(n, text)``, which makes its first ``n`` starts print ``text`` and fail."""
    program = tmp_path / "podman-hpc"
    program.write_text(FAKE)
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")

    def fail(n, text=TRANSIENT_LINE):
        (tmp_path / "fails").write_text(str(n))
        (tmp_path / "text").write_text(text)

    fail.starts = lambda: len((tmp_path / "calls").read_text().split())
    return fail


@pytest.mark.parametrize("failures", [0, START_ATTEMPTS - 1])
def test_a_transient_start_failure_is_repeated_until_it_works(podman, failures):
    podman(failures)
    assert run_container(["podman-hpc", "run", "quick"], check=True).returncode == 0
    assert podman.starts() == failures + 1


def test_a_transient_failure_that_lasts_ends_after_the_attempts(podman):
    podman(START_ATTEMPTS + 5)
    assert run_container(["podman-hpc", "run", "quick"]).returncode == 126
    assert podman.starts() == START_ATTEMPTS
    with pytest.raises(pytest.fail.Exception, match="status 126"):
        run_container(["podman-hpc", "run", "quick"], check=True)


def test_another_failure_is_not_repeated(podman):
    podman(1, "Error: image not found")
    assert run_container(["podman-hpc", "run", "quick"]).returncode == 126
    assert podman.starts() == 1


def test_start_container_returns_the_client_of_a_running_container(podman):
    podman(START_ATTEMPTS - 1)
    client = start_container(
        ["podman-hpc", "run", "long"], {"PATH": os.environ["PATH"]}, "c1"
    )
    try:
        assert client.poll() is None and podman.starts() == START_ATTEMPTS
    finally:
        client.kill()
        client.wait()
        client.stdout.close()


def test_start_container_fails_with_the_text_of_a_start_that_is_not_transient(podman):
    podman(1, "Error: image not found")
    with pytest.raises(pytest.fail.Exception, match="image not found"):
        start_container(
            ["podman-hpc", "run", "long"], {"PATH": os.environ["PATH"]}, "c1"
        )
