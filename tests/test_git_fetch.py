"""SP-gitfetch: the lab's fetch from an agent's clone or bundle runs none of the code the clone plants.

The hostile clone plants every mechanism that makes git run a program: ``core.fsmonitor``,
hooks (``post-checkout``, ``reference-transaction``), ``uploadpack.packObjectsHook`` and a
``.gitattributes`` filter whose ``clean`` and ``smudge`` commands are set in its config.
Each planted program writes a marker file. The controls first show that the same
plants DO fire when git is run the naive way, so an empty marker folder means something.
The fetch takes a bundle (the preferred source) or a clone, refuses clones that make git
read from elsewhere, and refuses a ref that is not a commit.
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
    return {
        "lab": lab,
        "agent": agent,
        "markers": markers,
        "tmp": tmp_path,
        "root": tmp_path,
    }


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
        "+refs/heads/idea/x:refs/lab/incoming/a",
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
        world["lab"], world["agent"], "idea/x", "agent1", world["root"]
    )
    assert got == commit
    assert git(world["lab"], "rev-parse", "refs/lab/incoming/agent1") == commit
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
    fetch_agent_branch(world["lab"], world["agent"], "idea/x", "agent1", world["root"])
    assert fired(world) == set()


def test_writing_the_fetched_commit_out_runs_no_filter_or_hook(world):
    """The agent's .gitattributes names a filter; the lab's config does not define it."""
    fetch_agent_branch(world["lab"], world["agent"], "idea/x", "agent1", world["root"])
    checkout = world["tmp"] / "checkout"
    lab_git(
        world["lab"],
        "worktree",
        "add",
        "--detach",
        str(checkout),
        "refs/lab/incoming/agent1",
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
        "refs/lab/incoming/agent1",
    )
    assert "smudge" in fired(world)


@pytest.mark.parametrize(
    ("branch", "agent_id"),
    [
        ("-upload-pack=evil", "a"),
        ("idea/../x", "a"),
        ("idea/x.lock", "a"),
        ("", "a"),
        ("idea/x", "../heads/main"),
        ("idea/x", "a/b"),
        ("idea/x", "a.lock"),
        ("idea/x", ""),
    ],
)
def test_names_that_could_inject_options_or_overwrite_lab_branches_are_refused(
    world, branch, agent_id
):
    with pytest.raises(ValueError, match="not allowed"):
        fetch_agent_branch(
            world["lab"], world["agent"], branch, agent_id, world["root"]
        )


def test_relative_paths_and_a_missing_branch_are_refused(world):
    with pytest.raises(ValueError, match="absolute"):
        fetch_agent_branch(world["lab"], Path("agent"), "idea/x", "a", world["root"])
    with pytest.raises(ValueError, match="absolute"):
        fetch_agent_branch(world["lab"], world["agent"], "idea/x", "a", Path("."))
    with pytest.raises(RuntimeError, match="fetch failed"):
        fetch_agent_branch(
            world["lab"], world["agent"], "no-such-branch", "a", world["root"]
        )


def test_a_non_local_transport_is_refused(world):
    with pytest.raises(RuntimeError, match="fetch failed"):
        lab_git(
            world["lab"],
            "fetch",
            "--",
            "ext::sh -c 'touch /nonexistent/x'",
            "+refs/heads/main:refs/lab/incoming/a",
        )


# ---- bundles: the preferred source


def make_bundle(world, name="x.bundle", ref="refs/heads/idea/x") -> Path:
    """A bundle made the way the throwaway container makes it: hardened git run in the clone."""
    folder = world["tmp"] / "bundles"
    folder.mkdir(exist_ok=True)
    lab_git(world["agent"], "bundle", "create", "--quiet", str(folder / name), ref)
    return folder / name


def test_a_bundle_is_fetched_and_nothing_planted_runs_even_when_it_is_made(world):
    bundle = make_bundle(world)
    commit = git(world["agent"], "rev-parse", "idea/x")
    assert fired(world) == set()  # making the bundle in the hostile clone ran nothing
    got = fetch_agent_branch(world["lab"], bundle, "idea/x", "agent1", world["root"])
    assert got == commit
    assert git(world["lab"], "rev-parse", "refs/lab/incoming/agent1") == commit
    assert fired(world) == set()


def test_a_rebased_branch_replaces_the_incoming_ref_without_an_error(world):
    """The + refspec: a rewritten history is accepted, not an alarm."""
    fetch_agent_branch(world["lab"], world["agent"], "idea/x", "agent1", world["root"])
    git(world["agent"], "reset", "-q", "--hard", "main", check=False)
    (world["agent"] / "other.txt").write_text("rebased\n")
    git(world["agent"], "add", ".", check=False)
    git(world["agent"], "commit", "-qm", "rewritten", check=False)
    new = git(world["agent"], "rev-parse", "idea/x")
    assert (
        fetch_agent_branch(
            world["lab"], world["agent"], "idea/x", "agent1", world["root"]
        )
        == new
    )


def test_a_garbage_or_truncated_bundle_is_refused(world):
    bundle = make_bundle(world)
    garbage = world["tmp"] / "bundles" / "garbage.bundle"
    garbage.write_bytes(b"not a bundle\n")
    truncated = world["tmp"] / "bundles" / "truncated.bundle"
    truncated.write_bytes(bundle.read_bytes()[: bundle.stat().st_size // 2])
    for bad in (garbage, truncated):
        # The header check ("bundle verify") fails on garbage; the fetch fails on a cut pack.
        with pytest.raises(RuntimeError, match="failed"):
            fetch_agent_branch(world["lab"], bad, "idea/x", "agent1", world["root"])
    assert git(world["lab"], "for-each-ref", "refs/lab/") == ""


def test_a_bundle_whose_prerequisites_the_lab_lacks_is_refused(world):
    folder = world["tmp"] / "bundles"
    folder.mkdir(exist_ok=True)
    incremental = folder / "incremental.bundle"
    lab_git(
        world["agent"], "bundle", "create", "--quiet", str(incremental), "main..idea/x"
    )
    empty = world["tmp"] / "empty-lab"
    empty.mkdir()
    git(empty, "init", "-q")
    with pytest.raises(RuntimeError, match="bundle failed"):
        fetch_agent_branch(empty, incremental, "idea/x", "agent1", world["root"])


# ---- clones: refusals


def test_a_source_outside_the_agent_root_is_refused_even_through_a_link(world):
    elsewhere = world["tmp"] / "elsewhere"
    elsewhere.mkdir()
    root = world["tmp"] / "agents"
    root.mkdir()
    (root / "link").symlink_to(
        world["agent"]
    )  # inside the root by name, outside by real path
    for source in (world["agent"], root / "link", root):
        with pytest.raises(ValueError, match="outside"):
            fetch_agent_branch(world["lab"], source, "idea/x", "a", root)
    assert fired(world) == set()


def test_a_clone_whose_dot_git_is_a_link_or_a_gitfile_is_refused(world):
    real_git = world["tmp"] / "real.git"
    (world["agent"] / ".git").rename(real_git)
    (world["agent"] / ".git").symlink_to(real_git)
    with pytest.raises(ValueError, match="real directory"):
        fetch_agent_branch(world["lab"], world["agent"], "idea/x", "a", world["root"])
    (world["agent"] / ".git").unlink()
    (world["agent"] / ".git").write_text(f"gitdir: {real_git}\n")
    with pytest.raises(ValueError, match="real directory"):
        fetch_agent_branch(world["lab"], world["agent"], "idea/x", "a", world["root"])


@pytest.mark.parametrize(
    "name", ["objects/info/alternates", "objects/info/http-alternates", "commondir"]
)
def test_a_clone_that_makes_git_read_from_another_place_is_refused(world, name):
    other = world["tmp"] / "other-agent" / ".git"
    other.mkdir(parents=True)
    target = world["agent"] / ".git" / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(f"{other / 'objects'}\n")
    with pytest.raises(ValueError, match="another place"):
        fetch_agent_branch(world["lab"], world["agent"], "idea/x", "a", world["root"])
    assert git(world["lab"], "for-each-ref", "refs/lab/") == ""


def test_a_clone_with_linked_objects_or_refs_is_refused(world):
    for part in ("objects", "refs"):
        real = world["agent"] / ".git" / part
        moved = world["tmp"] / f"moved-{part}"
        real.rename(moved)
        real.symlink_to(moved)
        with pytest.raises(ValueError, match="real directory"):
            fetch_agent_branch(
                world["lab"], world["agent"], "idea/x", "a", world["root"]
            )
        real.unlink()
        moved.rename(real)


def test_a_missing_source_is_refused(world):
    with pytest.raises(ValueError, match="neither"):
        fetch_agent_branch(
            world["lab"], world["tmp"] / "nothing-here", "idea/x", "a", world["root"]
        )


# ---- the fetched ref must be a commit


@pytest.mark.parametrize("kind", ["tag", "tree", "blob"])
def test_a_branch_that_is_not_a_commit_is_refused_and_its_ref_removed(world, kind):
    """Planted in the clone by writing the ref file, since git itself refuses such a branch."""
    agent = world["agent"]
    commit = git(agent, "rev-parse", "idea/x")
    if kind == "tag":
        git(agent, "tag", "-a", "-m", "t", "sneaky", commit)
        sha = git(agent, "rev-parse", "sneaky")
    elif kind == "tree":
        sha = git(agent, "rev-parse", f"{commit}^{{tree}}")
    else:
        sha = git(agent, "rev-parse", f"{commit}:hello.txt")
    (agent / ".git" / "refs" / "heads" / "planted").write_text(sha + "\n")
    with pytest.raises((ValueError, RuntimeError)) as caught:
        fetch_agent_branch(world["lab"], agent, "planted", "agent1", world["root"])
    assert (
        git(world["lab"], "for-each-ref", "refs/lab/") == ""
    )  # nothing is left behind
    if kind == "tag":  # a tag object fetches fine, so our own check is what refuses it
        assert "not a commit" in str(caught.value)


# ---- M2: the system git configuration


def test_the_lab_git_ignores_the_system_configuration(world):
    """On the login node /etc/gitconfig defines filter.lfs with required=true (review M2)."""
    real_env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_CONFIG")}
    system = subprocess.run(
        ["git", "config", "--system", "--list", "--show-origin"],
        capture_output=True,
        text=True,
        check=False,
        env=real_env,
    ).stdout
    if not system:
        pytest.skip("this host has no system git configuration")
    origin = system.split("\t")[0]  # for example file:/etc/gitconfig
    listing = lab_git(world["lab"], "config", "--list", "--show-origin")
    assert origin not in listing
    assert "filter.lfs" not in listing


def test_a_system_lfs_filter_does_not_run_when_the_lab_checks_out_agent_files(
    world, monkeypatch
):
    """Control and test with a system file that sets the lfs filter to a marker program."""
    smudge = marker_script(world["tmp"] / "lfs-smudge", world["markers"], "lfs-smudge")
    smudge.write_text(f"#!/bin/sh\ntouch '{world['markers'] / 'lfs-smudge'}'\ncat\n")
    system = world["tmp"] / "system.gitconfig"
    system.write_text(
        f'[filter "lfs"]\n\tsmudge = {smudge} %f\n\tclean = cat\n\trequired = true\n'
    )
    agent_attributes = world["agent"] / ".gitattributes"
    agent_attributes.write_text("* filter=lfs\n")
    git(world["agent"], "add", ".gitattributes")
    git(world["agent"], "commit", "-qm", "lfs attributes")
    fetch_agent_branch(world["lab"], world["agent"], "idea/x", "agent1", world["root"])
    # Control: plain git with that system file runs the filter on checkout.
    plain = {**ENV, "GIT_CONFIG_SYSTEM": str(system)}
    plain.pop("GIT_CONFIG_NOSYSTEM", None)
    git(
        world["lab"],
        "worktree",
        "add",
        "--detach",
        str(world["tmp"] / "plain"),
        "refs/lab/incoming/agent1",
        env=plain,
        check=False,
    )
    assert "lfs-smudge" in fired(world)
    clear(world)
    # The hardened command, even with that system file set in its caller's environment.
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", str(system))
    lab_git(
        world["lab"],
        "worktree",
        "add",
        "--detach",
        str(world["tmp"] / "hardened"),
        "refs/lab/incoming/agent1",
    )
    assert (world["tmp"] / "hardened" / "hello.txt").exists()
    assert fired(world) == set()
