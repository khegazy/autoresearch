"""Site tests of the owner's control commands (package 9c): the cgroup walk and the renamed tmux and podman names.

Run with ``uv run pytest -m site tests/site/test_control_site.py`` after ``source scripts/dev_env.sh``
on a login node. Needs the image ``localhost/autoresearch-agent:site-test`` for the name test
(``tests/site/test_agent_image.py`` builds it). No Claude is started: the container runs ``sleep``.
Findings are written up in ``docs/sites/perlmutter.qmd`` and ``docs/design/control.qmd``.
"""

from pathlib import Path

import pytest
from autoresearch.sessions import free_memory_gib, run_tmux
from test_sessions_site import (  # noqa: F401  (one source for the site fixture, the image check and the podman call)
    image,
    podman,
    site,
)

from helpers import make_control

pytestmark = pytest.mark.site


def test_the_cgroup_walk_gives_a_finite_amount_no_larger_than_memavailable_on_the_login_node():
    """The login node's own cgroup tree: the walk reads ``/proc/self/cgroup`` and every ``memory.max`` up to the root."""
    meminfo = Path("/proc/meminfo")
    available = next(int(line.split()[1]) for line in meminfo.read_text().splitlines() if line.startswith("MemAvailable:")) / 2**20  # fmt: skip
    free = free_memory_gib()
    print(
        f"MemAvailable {available:.1f} GiB; free memory of this process's cgroup tree {free:.1f} GiB"
    )
    assert 0 <= free <= available + 0.5  # MemAvailable moves between the two reads


def test_the_walk_reads_the_real_cgroup_files_of_this_process():
    """The files the walk depends on exist and parse here (a site where they do not must fail loudly, not guess)."""
    entry = Path("/proc/self/cgroup").read_text().strip().splitlines()
    assert any(line.startswith("0::") for line in entry), entry  # cgroup v2
    level = Path("/sys/fs/cgroup") / entry[0].split("::", 1)[1].lstrip("/")
    seen = []
    while level != level.parent and level.is_relative_to("/sys/fs/cgroup"):
        for name in ("memory.max", "memory.current"):
            if (level / name).exists():
                text = (level / name).read_text().strip()
                assert text == "max" or text.isdigit(), (level, name, text)
                seen.append((str(level), name, text))
        level = level.parent
    print(seen)


def test_the_tmux_session_and_the_container_carry_the_lab_prefix_and_two_hyphens(site):  # noqa: F811
    """One real agent: the tmux session and the podman container are ``<lab>--<id>``, and a lookalike lab's names do not match."""
    rig = make_control(site, "student1-g1", agent_command=["sleep", "600"])
    name = "test-lab--student1-g1"
    assert podman("container", "exists", name).returncode == 0
    sockets = rig.sessions.sockets
    listed = run_tmux(sockets, "list-sessions", "-F", "#{session_name}").stdout.split()
    assert listed == [name]
    # An exact target: a lab named ``test`` has no session called ``test--student1-g1``, so its commands cannot reach ours.
    assert (
        run_tmux(
            sockets, "has-session", "-t", "=test--student1-g1", check=False
        ).returncode
        != 0
    )
    assert (
        run_tmux(sockets, "has-session", "-t", f"={name}", check=False).returncode == 0
    )
    rig.control.pause("student1-g1")
    assert (
        podman("container", "exists", name).returncode != 0
    )  # pause ended the container (spec departure, see control.qmd)
    assert rig.sessions.read_record("student1-g1").state == "paused"
