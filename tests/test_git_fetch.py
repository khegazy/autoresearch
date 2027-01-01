"""SP-gitfetch: the lab's fetch from an agent's clone or bundle runs none of the code the clone plants.

The hostile clone plants every mechanism that makes git run a program: ``core.fsmonitor``,
hooks (``post-checkout``, ``reference-transaction``), ``uploadpack.packObjectsHook`` and a
``.gitattributes`` filter whose ``clean`` and ``smudge`` commands are set in its config.
Each planted program writes a marker file. The controls first show that the same
plants DO fire when git is run the naive way, so an empty marker folder means something.
The only source is a bundle made in the clone with the fetch container's command
(interface spec, Section 5.3, gate 3) and read under R-READ (Section 9): links, special
files, other agents' folders and oversized files are refused, git reads only a private
copy, and a ref that is not a commit is refused.
"""

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from autoresearch import git_fetch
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
        "root": tmp_path / "fetch",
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


def make_bundle(world, agent_id="agent1", ref="refs/heads/idea/x") -> Path:
    """``<root>/<agent_id>/branch.bundle``, made with the fetch container's command (spec 5.3, gate 3.2)."""
    folder = world["root"] / agent_id
    folder.mkdir(parents=True, exist_ok=True)
    bundle = folder / "branch.bundle"
    bundle.unlink(missing_ok=True)
    lab_git(world["agent"], "bundle", "create", "--quiet", str(bundle), ref)
    return bundle


def fetch(world, bundle=None, branch="idea/x", agent_id="agent1", lab=None) -> str:
    """The hardened fetch of ``bundle`` (default: a fresh bundle of ``idea/x``)."""
    bundle = bundle or make_bundle(world, agent_id)
    return fetch_agent_branch(
        lab or world["lab"], bundle, branch, agent_id, world["root"]
    )


def incoming(world) -> str:
    return git(world["lab"], "for-each-ref", "refs/lab/")


def test_hardened_fetch_runs_none_of_the_planted_code(world):
    commit = git(world["agent"], "rev-parse", "idea/x")
    before = git(world["lab"], "rev-parse", "HEAD")
    bundle = make_bundle(world)
    assert fired(world) == set()  # making the bundle in the hostile clone ran nothing
    assert fetch(world, bundle) == commit
    assert git(world["lab"], "rev-parse", "refs/lab/incoming/agent1") == commit
    assert (
        git(world["lab"], "rev-parse", "HEAD") == before
    )  # the lab's branch is untouched
    assert fired(world) == set()
    assert bundle.exists()  # the original is the caller's to delete
    git_dir = world["lab"] / ".git"
    assert not list(git_dir.glob("incoming-bundle-*"))  # the private copy is gone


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
    fetch(world)
    assert fired(world) == set()


def test_writing_the_fetched_commit_out_runs_no_filter_or_hook(world):
    """The agent's .gitattributes names a filter; the lab's config does not define it."""
    fetch(world)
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
        ("idea/x", ".."),
        ("idea/x", "-a"),
    ],
)
def test_names_that_could_inject_options_or_overwrite_lab_branches_are_refused(
    world, branch, agent_id
):
    bundle = world["root"] / agent_id / "branch.bundle"
    with pytest.raises(ValueError, match="not allowed"):
        fetch_agent_branch(world["lab"], bundle, branch, agent_id, world["root"])


def test_relative_paths_and_a_missing_branch_are_refused(world):
    bundle = make_bundle(world)
    with pytest.raises(ValueError, match="absolute"):
        fetch_agent_branch(
            world["lab"], Path("x/branch.bundle"), "idea/x", "a", world["root"]
        )
    with pytest.raises(ValueError, match="absolute"):
        fetch_agent_branch(world["lab"], bundle, "idea/x", "agent1", Path("."))
    with pytest.raises(RuntimeError, match="fetch failed"):
        fetch(world, bundle, branch="no-such-branch")
    assert not list((world["lab"] / ".git").glob("incoming-bundle-*"))


def test_a_non_local_transport_is_refused(world):
    with pytest.raises(RuntimeError, match="fetch failed"):
        lab_git(
            world["lab"],
            "fetch",
            "--",
            "ext::sh -c 'touch /nonexistent/x'",
            "+refs/heads/main:refs/lab/incoming/a",
        )


def test_a_rebased_branch_replaces_the_incoming_ref_without_an_error(world):
    """The + refspec: a rewritten history is accepted, not an alarm."""
    fetch(world)
    git(world["agent"], "reset", "-q", "--hard", "main", check=False)
    (world["agent"] / "other.txt").write_text("rebased\n")
    git(world["agent"], "add", ".", check=False)
    git(world["agent"], "commit", "-qm", "rewritten", check=False)
    assert fetch(world) == git(world["agent"], "rev-parse", "idea/x")


def test_a_garbage_or_truncated_bundle_is_refused(world):
    bundle = make_bundle(world)
    whole = bundle.read_bytes()
    for bad in (b"not a bundle\n", whole[: len(whole) // 2]):
        bundle.write_bytes(bad)
        # The header check ("bundle verify") fails on garbage; the fetch fails on a cut pack.
        with pytest.raises(RuntimeError, match="failed"):
            fetch(world, bundle)
    assert incoming(world) == ""


def test_a_bundle_whose_prerequisites_the_lab_lacks_is_refused(world):
    bundle = make_bundle(world, ref="main..idea/x")
    empty = world["tmp"] / "empty-lab"
    empty.mkdir()
    git(empty, "init", "-q")
    with pytest.raises(RuntimeError, match="bundle failed"):
        fetch(world, bundle, lab=empty)


def test_a_bundle_with_a_malformed_object_is_refused_by_fsck(world):
    """transfer.fsckObjects also checks a bundle's pack: a tree entry named ``.GIT`` (CVE-2018-11235 family)."""
    agent = world["agent"]
    blob = git(agent, "rev-parse", "idea/x:hello.txt")
    tree = subprocess.run(
        ["git", "-C", str(agent), "mktree"],
        input=f"100644 blob {blob}\t.GIT\n",
        capture_output=True,
        text=True,
        check=True,
        env=ENV,
    ).stdout.strip()
    evil = git(agent, "commit-tree", tree, "-p", "idea/x", "-m", "evil")
    git(agent, "update-ref", "refs/heads/evil", evil)
    with pytest.raises(RuntimeError, match="fsck"):
        fetch(world, make_bundle(world, ref="refs/heads/evil"), branch="evil")
    assert incoming(world) == ""


def test_a_filtered_bundle_is_refused(world):
    """A partial bundle passes ``bundle verify`` but would leave the lab with missing blobs."""
    bundle = make_bundle(world)
    bundle.unlink()
    lab_git(
        world["agent"],
        "bundle",
        "create",
        "--quiet",
        str(bundle),
        "--filter=blob:none",
        "refs/heads/idea/x",
    )  # git 2.51: filters go with the revisions
    with pytest.raises(RuntimeError, match="fetch failed"):
        fetch(world, bundle)
    assert incoming(world) == ""


# ---- R-READ on the bundle (spec Section 9; review findings on the clone source)


def test_only_a_file_directly_in_the_agents_own_folder_is_accepted(world):
    """Bound to the agent: another agent's bundle, a nested file or a path out of the root is refused."""
    other = make_bundle(world, agent_id="agent2")
    (world["root"] / "agent1" / "deeper").mkdir(parents=True)
    for bundle in (
        other,  # agent2's bundle handed in as agent1's
        world["root"] / "agent1" / "deeper" / "branch.bundle",
        world["root"] / "agent1" / ".." / "agent2" / "branch.bundle",
        world["root"] / "branch.bundle",
        world["tmp"] / "elsewhere" / "agent1" / "branch.bundle",
    ):
        with pytest.raises(ValueError, match="is not a file in"):
            fetch(world, bundle)
    assert incoming(world) == ""


def test_a_link_in_place_of_the_bundle_or_the_agent_folder_is_refused(world):
    real = make_bundle(world, agent_id="agent2")
    folder = world["root"] / "agent1"
    folder.mkdir(parents=True)
    (folder / "branch.bundle").symlink_to(real)  # a link to a valid bundle
    # O_PATH | O_NOFOLLOW opens the link itself, and fstat shows a link (spec 9, step 2).
    with pytest.raises(ValueError, match="link or of the wrong file type"):
        fetch(world, folder / "branch.bundle")
    (folder / "branch.bundle").unlink()
    (folder / "branch.bundle").symlink_to("/etc/passwd")  # a host file
    with pytest.raises(ValueError, match="link or of the wrong file type"):
        fetch(world, folder / "branch.bundle")
    folder.rename(world["tmp"] / "moved")
    folder.symlink_to(world["root"] / "agent2")  # the agent's folder itself a link
    with pytest.raises(ValueError, match="link or of the wrong file type"):
        fetch(world, folder / "branch.bundle")
    assert incoming(world) == ""


def test_a_fifo_a_folder_or_a_missing_file_is_refused_without_blocking(world):
    folder = world["root"] / "agent1"
    folder.mkdir(parents=True)
    os.mkfifo(folder / "branch.bundle")  # opening it for reading would block forever
    with pytest.raises(ValueError, match="wrong file type"):
        fetch(world, folder / "branch.bundle")
    (folder / "branch.bundle").unlink()
    (folder / "branch.bundle").mkdir()
    with pytest.raises(ValueError, match="wrong file type"):
        fetch(world, folder / "branch.bundle")
    (folder / "branch.bundle").rmdir()
    with pytest.raises(FileNotFoundError):
        fetch(world, folder / "branch.bundle")
    assert not list((world["lab"] / ".git").glob("incoming-bundle-*"))


def test_a_bundle_over_the_size_cap_is_refused(world, monkeypatch):
    bundle = make_bundle(world)
    monkeypatch.setattr(git_fetch, "BUNDLE_CAP", bundle.stat().st_size - 1)
    with pytest.raises(ValueError, match="larger than"):
        fetch(world, bundle)
    monkeypatch.setattr(git_fetch, "BUNDLE_CAP", bundle.stat().st_size)
    assert fetch(world, bundle) == git(world["agent"], "rev-parse", "idea/x")


def test_git_reads_only_the_private_copy_so_a_swap_after_the_checks_has_no_effect(
    world, monkeypatch
):
    """Check-then-use: the agent's side replaces the bundle after ``bundle verify``; the fetch must not see it."""
    bundle = make_bundle(world)
    commit = git(world["agent"], "rev-parse", "idea/x")
    real_lab_git = git_fetch.lab_git
    seen = []

    def swapping_lab_git(repo, *args):
        out = real_lab_git(repo, *args)
        if args[:2] == ("bundle", "verify"):
            seen.append(args[2])
            bundle.write_bytes(b"swapped after the check\n")
        return out

    monkeypatch.setattr(git_fetch, "lab_git", swapping_lab_git)
    assert fetch(world, bundle) == commit
    assert seen and seen[0] != str(
        bundle
    )  # git was handed the copy, not the agent's file
    assert not Path(seen[0]).exists()  # and the copy is deleted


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
    try:
        bundle = make_bundle(world, ref="refs/heads/planted")
    except RuntimeError:
        pytest.skip(f"git bundle create itself refuses a branch naming a {kind}")
    with pytest.raises((ValueError, RuntimeError)) as caught:
        fetch(world, bundle, branch="planted")
    assert incoming(world) == ""  # nothing is left behind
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
    fetch(world)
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


def test_lab_git_adds_env_to_its_fresh_environment_and_inherits_none(
    tmp_path, monkeypatch
):
    """``env`` (spec Sec. 5.5.6, item 2) reaches the command, so a credential helper can read a token from it, while nothing else of the caller's environment does."""
    repo = tmp_path / "r"
    repo.mkdir()
    lab_git(repo, "init", "-q")
    monkeypatch.setenv("LAB_INHERITED", "leak")
    out = lab_git(
        repo,
        "-c",
        "alias.show-env=!echo [$LAB_GITHUB_TOKEN][$LAB_INHERITED][$LANG]",
        "show-env",
        env={"LAB_GITHUB_TOKEN": "tok", "LANG": "C"},
    )
    assert out == "[tok][][C]"


def test_lab_git_never_looks_for_a_repository_above_its_folder(tmp_path):
    """A folder with no repository inside another repository is refused, plain or through a link; a repository, a bare one and a caller's own ``env`` still work."""
    outer = tmp_path / "real"
    inner = outer / "repo"  # a repository inside a repository
    for folder in (outer / "empty", inner):
        folder.mkdir(parents=True)
    git(outer, "init", "-q", "-b", "main")
    lab_git(inner, "init", "-q")
    (tmp_path / "link").symlink_to(outer)
    bare = tmp_path / "bare.git"
    lab_git(tmp_path, "init", "-q", "--bare", bare.name)
    assert git(outer / "empty", "rev-parse", "--show-toplevel") == str(
        outer
    )  # control: plain git answers from the outer repository
    for empty in (outer / "empty", tmp_path / "link" / "empty"):
        with pytest.raises(RuntimeError, match="not a git repository"):
            lab_git(empty, "rev-parse", "--show-toplevel")
    assert lab_git(tmp_path / "link" / "repo", "rev-parse", "--show-toplevel") == str(
        inner
    )
    assert lab_git(bare, "rev-parse", "--is-bare-repository") == "true"
    colon = (
        tmp_path / "a:b" / "repo"
    )  # a colon splits the ceiling list: git would ignore the pieces and climb
    colon.mkdir(parents=True)
    git(colon.parent, "init", "-q", "-b", "main")
    with pytest.raises(RuntimeError, match="colon"):
        lab_git(colon, "rev-parse", "--show-toplevel")
    assert lab_git(
        colon, "rev-parse", "--show-toplevel", env={"GIT_CEILING_DIRECTORIES": ""}
    ) == str(colon.parent)  # the caller's own ceiling is not refused
    climbing = lab_git(
        outer / "empty",
        "rev-parse",
        "--show-toplevel",
        env={"GIT_CEILING_DIRECTORIES": str(tmp_path)},
    )
    assert climbing == str(outer)  # a caller's ``env`` is laid over the ceiling


# ------------------------------------------------------------------------------ bounded reads (D-285)


def no_child_left():
    """``os.waitpid`` finds no child of this process, neither running nor a zombie."""
    with pytest.raises(ChildProcessError):
        os.waitpid(-1, os.WNOHANG)


def test_max_bytes_keeps_the_first_bytes_kills_git_and_leaves_no_child(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    lab_git(repo, "init", "-q")
    (repo / "big.txt").write_text(
        "".join(f"line {i:07d}\n" for i in range(200_000))
    )  # 2.4 MB
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "big")
    whole = lab_git(repo, "show", "HEAD:big.txt")
    assert len(whole) > 2_000_000
    cut = lab_git(repo, "show", "HEAD:big.txt", max_bytes=1000)
    assert cut == whole[:1000].rstrip("\n") and lab_git(repo, "show", "HEAD:big.txt", max_bytes=1000, raw=True) == whole.encode()[:1000]  # fmt: skip
    assert (
        lab_git(repo, "show", "HEAD:big.txt", max_bytes=10_000_000) == whole
    )  # under the limit: all of it
    no_child_left()
    with pytest.raises(
        RuntimeError, match="rc=128"
    ) as error:  # git's own failure is still an error
        lab_git(repo, "show", "no-such-revision", max_bytes=1000)
    assert error.value.returncode == 128
    no_child_left()


def test_the_timeout_holds_with_and_without_max_bytes_and_git_is_waited_for(tmp_path, monkeypatch):  # fmt: skip
    """A fake ``git`` that writes nothing and sleeps 30 s; the timeouts are 0.5 s (well under 30 s; a loaded runner may take a few seconds to start a process)."""
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "git").write_text("#!/bin/sh\nexec sleep 30\n")
    (fake / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake}:{os.environ['PATH']}")
    for bound in ({}, {"max_bytes": 100}):
        with pytest.raises(subprocess.TimeoutExpired):
            lab_git(tmp_path, "status", timeout=0.5, **bound)
        no_child_left()


def test_max_bytes_gives_git_one_second_to_exit_after_its_output_ended(tmp_path, monkeypatch):  # fmt: skip
    """``timeout=3`` with a fake ``git`` whose times are fixed points around the deadline, not delays from its start (D-285).

    The test passes ``D``, the wall-clock time 3 s from now, in ``env``. ``lab_git``'s own deadline is ``D`` plus the few microseconds between
    the two clock readings. The fake git writes "hello", closes its output at ``D - 0.3 s``, and ends at ``D + 0.4 s`` (part 1) or sleeps 30 s
    (part 2). Margins: a start-up of less than 2.7 s (a slow runner) still closes the output before the deadline, so the read loop reaches the
    end of the output; git then has 1 s from that moment, and it exits 0.3 s before that, so the output is returned (part 1). Without the grace
    the wait would be 0.3 s and part 1 would fail. Part 2 asserts only that ``TimeoutExpired`` comes long before the 30 s sleep ends (the grace
    ends at about ``D + 0.7 s``; 20 s leaves room for a loaded runner to kill a process) and that no child is left.
    """
    fake = tmp_path / "bin"
    fake.mkdir()
    (tmp_path / "git.py").write_text(
        "import os, time\n"
        "deadline = float(os.environ['DEADLINE'])\n"
        "os.write(1, b'hello\\n')\n"
        "time.sleep(max(deadline - 0.3 - time.time(), 0))\n"
        "os.close(1)\n"
        "time.sleep(max(deadline + float(os.environ['EXIT_AFTER']) - time.time(), 0))\n"
    )
    (fake / "git").write_text(
        f"#!/bin/sh\nexec {sys.executable} {tmp_path / 'git.py'}\n"
    )
    (fake / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake}:{os.environ['PATH']}")
    for exit_after in ("0.4", "30"):
        start = time.monotonic()
        env = {"DEADLINE": str(time.time() + 3), "EXIT_AFTER": exit_after}
        if exit_after == "0.4":
            assert (
                lab_git(tmp_path, "status", timeout=3, max_bytes=100, env=env)
                == "hello"
            )
        else:
            with pytest.raises(subprocess.TimeoutExpired):
                lab_git(tmp_path, "status", timeout=3, max_bytes=100, env=env)
            assert time.monotonic() - start < 20
        no_child_left()


def test_max_bytes_works_when_the_pipe_has_a_descriptor_of_1024_or_more(tmp_path):
    """``select.select`` fails for such a descriptor; a busy ``serve`` can have many files open."""
    import resource

    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if hard != resource.RLIM_INFINITY and hard < 1300:
        pytest.skip("the hard limit of open files is below 1300")
    resource.setrlimit(resource.RLIMIT_NOFILE, (max(soft, 1300), hard))
    held = [os.open(os.devnull, os.O_RDONLY) for _ in range(1100)]
    try:
        assert lab_git(tmp_path, "--version", max_bytes=1000).startswith("git version")
    finally:
        for fd in held:
            os.close(fd)
        resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))
