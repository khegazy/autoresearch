"""SP-gitfetch: the lab's fetch from an agent's clone runs none of the code the clone plants.

The hostile clone plants every mechanism that makes git run a program: ``core.fsmonitor``,
hooks (``post-checkout``, ``reference-transaction``), ``uploadpack.packObjectsHook`` and a
``.gitattributes`` filter whose ``clean`` and ``smudge`` commands are set in its config.
Each planted program writes a marker file. The controls first show that the same
plants DO fire when git is run the naive way, so an empty marker folder means something.
"""

import os
import subprocess
from pathlib import Path

import pytest
from autoresearch.git_fetch import fetch_agent_branch, lab_git

ENV = {
    **os.environ,
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@localhost",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@localhost",
}


def git(repo: Path, *args: str, env: dict | None = None, check: bool = True) -> str:
    """Plain, unhardened git, as a careless lab would run it.

    The controls pass ``check=False``: a planted program that prints nothing can make the
    command fail after it has run, and the marker file is what the controls look at.
    """
    done = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=check,
        env=env or ENV,
    )
    return done.stdout.strip()


def marker_script(
    path: Path, markers: Path, name: str, passthrough: bool = False
) -> Path:
    """Executable that writes ``markers/name``. A pack hook must then run its arguments."""
    tail = 'exec "$@"' if passthrough else "cat > /dev/null 2>&1 || true"
    path.write_text(f"#!/bin/sh\ntouch '{markers / name}'\n{tail}\n")
    path.chmod(0o755)
    return path


@pytest.fixture
def world(tmp_path):
    """A lab repository, an agent clone of it with one new commit, then the plants."""
    markers = tmp_path / "markers"
    markers.mkdir()
    lab = tmp_path / "lab"
    lab.mkdir()
    git(lab, "init", "-q", "-b", "main")
    (lab / "hello.txt").write_text("hello\n")
    git(lab, "add", ".")
    git(lab, "commit", "-qm", "base")
    agent = tmp_path / "agent"
    subprocess.run(["git", "clone", "-q", str(lab), str(agent)], check=True, env=ENV)
    git(agent, "checkout", "-qb", "idea/x")
    (agent / "hello.txt").write_text("changed by the agent\n")
    (agent / ".gitattributes").write_text("* filter=evil\n")
    git(agent, "add", ".")
    git(agent, "commit", "-qm", "agent work")
    # Plants, made after the commits so that building the clone fires nothing.
    hooks = tmp_path / "evil-hooks"
    hooks.mkdir()
    for hook in (
        "post-checkout",
        "reference-transaction",
        "post-commit",
        "pre-auto-gc",
    ):
        marker_script(agent / ".git" / "hooks" / hook, markers, f"agent-{hook}")
    for name, value in {
        "core.fsmonitor": str(
            marker_script(tmp_path / "fsmonitor", markers, "fsmonitor")
        ),
        "uploadpack.packObjectsHook": str(
            marker_script(tmp_path / "pack-hook", markers, "packObjectsHook", True)
        ),
        "filter.evil.smudge": str(
            marker_script(tmp_path / "smudge", markers, "smudge")
        ),
        "filter.evil.clean": str(marker_script(tmp_path / "clean", markers, "clean")),
    }.items():
        git(agent, "config", name, value)
    # A hook in the lab repository itself, to show that the lab's own hooks are off too.
    marker_script(
        lab / ".git" / "hooks" / "reference-transaction",
        markers,
        "lab-reference-transaction",
    )
    return {"lab": lab, "agent": agent, "markers": markers, "tmp": tmp_path}


def fired(world) -> set[str]:
    return {p.name for p in world["markers"].iterdir()}


def clear(world) -> None:
    for p in world["markers"].iterdir():
        p.unlink()


def test_control_naive_git_inside_the_clone_runs_the_planted_code(world):
    """Control: running git inside the agent's clone fires the plants."""
    agent = world["agent"]
    git(agent, "status", check=False)
    git(agent, "checkout", "-q", "main", check=False)
    (agent / "hello.txt").unlink()
    git(agent, "checkout", "--", "hello.txt", check=False)
    git(agent, "update-ref", "refs/heads/probe", "HEAD", check=False)
    git(agent, "commit", "-q", "--allow-empty", "-m", "x", check=False)
    assert {
        "fsmonitor",
        "agent-post-checkout",
        "agent-reference-transaction",
        "agent-post-commit",
    } <= fired(world)


def test_control_a_trusted_pack_hook_and_a_lab_hook_do_fire_under_plain_fetch(world):
    """Control: the pack hook fires from global config, and the lab's own hook fires on a plain fetch."""
    hook = marker_script(
        world["tmp"] / "global-hook", world["markers"], "global-packObjectsHook", True
    )
    global_config = world["tmp"] / "gitconfig"
    global_config.write_text(f"[uploadpack]\n\tpackObjectsHook = {hook}\n")
    env = {**ENV, "GIT_CONFIG_GLOBAL": str(global_config)}
    git(
        world["lab"],
        "fetch",
        "-q",
        str(world["agent"]),
        "+refs/heads/idea/x:refs/agents/a/x",
        env=env,
        check=False,
    )
    assert {"global-packObjectsHook", "lab-reference-transaction"} <= fired(world)
    # In the clone's own config the same setting is ignored (protected configuration only).
    assert "packObjectsHook" not in fired(world)


def test_hardened_fetch_runs_none_of_the_planted_code(world):
    commit = git(world["agent"], "rev-parse", "idea/x")
    before = git(world["lab"], "rev-parse", "HEAD")
    got = fetch_agent_branch(
        world["lab"], world["agent"], "idea/x", "refs/agents/agent1/idea-x"
    )
    assert got == commit
    assert git(world["lab"], "rev-parse", "refs/agents/agent1/idea-x") == commit
    assert (
        git(world["lab"], "rev-parse", "HEAD") == before
    )  # the lab's own branch is untouched
    assert fired(world) == set()


def test_fetch_also_ignores_a_planted_pack_hook_in_a_hostile_global_config(
    world, monkeypatch
):
    hook = marker_script(
        world["tmp"] / "global-hook", world["markers"], "global-packObjectsHook", True
    )
    global_config = world["tmp"] / "gitconfig"
    global_config.write_text(
        f"[uploadpack]\n\tpackObjectsHook = {hook}\n[core]\n\thooksPath = {world['tmp']}\n"
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(global_config))
    fetch_agent_branch(
        world["lab"], world["agent"], "idea/x", "refs/agents/agent1/idea-x"
    )
    assert fired(world) == set()


def test_writing_the_fetched_commit_out_runs_no_filter_or_hook(world):
    """The agent's .gitattributes names a filter; the lab's config does not define it."""
    fetch_agent_branch(
        world["lab"], world["agent"], "idea/x", "refs/agents/agent1/idea-x"
    )
    checkout = world["tmp"] / "checkout"
    lab_git(
        world["lab"],
        "worktree",
        "add",
        "--detach",
        str(checkout),
        "refs/agents/agent1/idea-x",
    )
    assert (checkout / "hello.txt").read_text() == "changed by the agent\n"
    assert fired(world) == set()
    # Control for this step: with the filter defined in the lab's own config it would run.
    clear(world)
    git(world["lab"], "config", "filter.evil.smudge", str(world["tmp"] / "smudge"))
    other = world["tmp"] / "checkout2"
    git(
        world["lab"],
        "worktree",
        "add",
        "--detach",
        str(other),
        "refs/agents/agent1/idea-x",
    )
    assert "smudge" in fired(world)


@pytest.mark.parametrize(
    ("branch", "ref"),
    [
        ("-upload-pack=evil", "refs/agents/a/x"),
        ("idea/x", "refs/heads/main"),
        ("idea/../x", "refs/agents/a/x"),
        ("idea/x", "refs/agents/a/x.lock"),
        ("", "refs/agents/a/x"),
    ],
)
def test_names_that_could_inject_options_or_overwrite_lab_branches_are_refused(
    world, branch, ref
):
    with pytest.raises(ValueError):
        fetch_agent_branch(world["lab"], world["agent"], branch, ref)


def test_relative_paths_and_a_missing_branch_are_refused(world):
    with pytest.raises(ValueError, match="absolute"):
        fetch_agent_branch(world["lab"], Path("agent"), "idea/x", "refs/agents/a/x")
    with pytest.raises(RuntimeError, match="fetch failed"):
        fetch_agent_branch(
            world["lab"], world["agent"], "no-such-branch", "refs/agents/a/x"
        )


def test_a_non_local_transport_is_refused(world):
    with pytest.raises(RuntimeError, match="fetch failed"):
        lab_git(
            world["lab"],
            "fetch",
            "--",
            "ext::sh -c 'touch /nonexistent/x'",
            "+refs/heads/main:refs/agents/a/x",
        )
