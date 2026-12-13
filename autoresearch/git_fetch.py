"""Fetch an agent's branch into the lab's repository without running the agent's code.

The source is either a git *bundle* file or an agent's clone. A bundle is the preferred
source: it is a data file, so no configuration, hook or program of the agent is read at
all (it is made in a throwaway container by ``git bundle create``, run with
:func:`lab_git`'s settings, and the host fetches from the file). The clone is the
fallback, and the rest of this docstring explains how it is fetched safely.

An agent's clone is untrusted: the agent can write anything into its ``.git/config``,
its ``.git/hooks`` and its ``.gitattributes``. Git runs code named there when a command
works *inside* that clone (``status`` reads ``core.fsmonitor``; ``checkout`` and
``commit`` run hooks and ``filter.<name>`` programs). So the lab never runs git in an
agent's clone. It runs ``fetch`` from the lab's own repository, which starts
``git upload-pack`` in the agent's clone, and the command is hardened as follows.

Why each setting (Git 2.51 documentation, https://git-scm.com/docs, unless noted):

* ``uploadpack.packObjectsHook`` runs a shell command when ``upload-pack`` packs objects.
  Git honours it only in *protected configuration* (system, global and command-line
  scopes), "a safety measure against fetching from untrusted repositories"
  (Documentation/config/uploadpack.adoc; Documentation/config.adoc, "Protected
  configuration"). A value planted in the clone's own config is ignored. The lab still
  empties the global config (``GIT_CONFIG_GLOBAL=/dev/null``) and ignores the system
  config (``GIT_CONFIG_NOSYSTEM=1``), so a hook in a user's global file cannot run
  either. The system file matters: the Perlmutter login node's ``/etc/gitconfig``
  defines ``filter.lfs.*`` with ``required=true`` (measured by the interface-spec
  review, 13 Dec 2026), so a committed ``.gitattributes`` with ``filter=lfs`` would run
  git-lfs on the host over files the agent chose. With no system file, no ``lfs``
  filter is defined and the attribute does nothing (``GIT_CONFIG_NOSYSTEM`` is in
  Documentation/git.adoc, "Environment Variables").
* ``core.hooksPath=/dev/null`` and ``core.fsmonitor=false`` are given with ``-c``, which
  reaches the ``upload-pack`` child through ``GIT_CONFIG_PARAMETERS`` in protected
  scope. They stop hooks (for example ``reference-transaction``, run when the fetch
  updates a ref in the lab repository) and a file-system monitor from running on either
  side.
* A ``.gitattributes`` filter runs only where a working tree is written. ``fetch``
  writes none, and the filter's command lives in ``filter.<name>.*`` configuration,
  which the lab's own configuration does not define. The lab also writes the fetched
  commit out only through :func:`lab_git`, so no filter, hook or monitor is configured.
* ``protocol.allow=never`` with ``protocol.file.allow=always`` permits only a local path:
  no ``ext::`` transport (arbitrary command, git-config ``protocol.<name>.allow``) and
  no SSH, whose host-name handling caused CVE-2017-1000117.
* ``transfer.fsckObjects=true`` rejects malformed objects (for example the
  ``.gitmodules`` and symlink tricks behind CVE-2018-11235) before they enter the repository.
* ``--no-recurse-submodules`` (fetch never follows a submodule URL the agent chose),
  ``--no-tags``, ``--no-write-fetch-head`` and ``gc.auto=0`` keep the fetch to the one
  branch asked for.
* The source must be owned by the lab's own user. Git refuses other owners ("dubious
  ownership", CVE-2022-24765); never set ``safe.directory=*`` to get around that.
* A bundle is checked with ``git bundle verify`` first (it must be complete or its
  prerequisites must already be in the lab repository). A clone is refused unless its
  real path lies under the agent root the caller names, its ``.git`` (and ``objects``
  and ``refs`` inside it) are real directories, and it has no ``objects/info/alternates``,
  ``objects/info/http-alternates`` or ``commondir``: each of those makes git read objects
  or refs from some other place, such as another agent's clone. These checks and the
  fetch are not atomic, so the clone must not be running agent code while it is fetched.
* After the fetch the ref must name a *commit* itself (not a tag, tree or blob that
  could be peeled to one); otherwise the ref is deleted and the fetch is refused.
* The ref written is always ``refs/lab/incoming/<agent id>``, force-updated (``+``): an
  agent that rebases is not an alarm.

Tested by tests/test_git_fetch.py (spike SP-gitfetch).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

# Applied to every git command the lab runs against a repository an agent can influence.
HARDENED_CONFIG: tuple[str, ...] = (
    "core.hooksPath=/dev/null",
    "core.fsmonitor=false",
    "protocol.allow=never",
    "protocol.file.allow=always",
    "transfer.fsckObjects=true",
    "gc.auto=0",
)
_BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]*")
_AGENT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
# Files whose presence makes git take objects or refs from somewhere else.
_REDIRECTS = ("objects/info/alternates", "objects/info/http-alternates", "commondir")


def lab_git(repo: Path, *args: str) -> str:
    """Run git in the lab's repository with the hardened configuration; return stdout.

    Parameters
    ----------
    repo : pathlib.Path
        The lab's own repository (never an agent's clone).
    *args : str
        Arguments after ``git -C <repo> -c <hardened settings>``.

    Returns
    -------
    str
        Standard output with the trailing newline removed.

    Raises
    ------
    RuntimeError
        If git exits with a non-zero status; the message holds its standard error.
    """
    git = shutil.which("git")
    if git is None:
        raise RuntimeError("git not found on PATH")
    command = [git, "-C", str(repo)]
    for setting in HARDENED_CONFIG:
        command += ["-c", setting]
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "LANG": "C",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
    }
    # Constant arguments plus values validated by the callers.
    done = subprocess.run(  # noqa: S603
        [*command, *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
        timeout=600,
    )
    if done.returncode != 0:
        raise RuntimeError(
            f"git {args[0]} failed (rc={done.returncode}): {done.stderr.strip()}"
        )
    return done.stdout.rstrip("\n")


def fetch_agent_branch(
    lab_repo: Path, source: Path, branch: str, agent_id: str, agent_root: Path
) -> str:
    """Fetch ``branch`` from a bundle or an agent's clone into ``refs/lab/incoming/<agent_id>``.

    Runs ``git fetch`` from ``lab_repo`` and never inside an agent's clone; see the module
    docstring for the flags and the reason for each.

    Parameters
    ----------
    lab_repo : pathlib.Path
        The lab's own repository, which receives the objects and the ref.
    source : pathlib.Path
        Absolute path of a git bundle file, or of an agent's (non-bare) clone. Its real
        path must lie below ``agent_root``.
    branch : str
        Branch name in the source (letters, digits, ``._/-``; not starting with ``-``).
    agent_id : str
        Agent identifier (letters, digits, ``._-``); names the destination ref.
    agent_root : pathlib.Path
        Absolute path of the folder that holds the agents' clones and bundles.

    Returns
    -------
    str
        The commit hash that ``refs/lab/incoming/<agent_id>`` now points to.

    Raises
    ------
    ValueError
        If a path is not absolute or the source lies outside ``agent_root``; a name is
        not of the allowed form; a clone fails a check of the module docstring; or the
        fetched ref is not a commit (the ref is then removed).
    RuntimeError
        If git fails, including ``git bundle verify`` on a bad bundle.
    """
    for path in (lab_repo, source, agent_root):
        if not path.is_absolute():
            raise ValueError(f"path must be absolute: {path}")
    if (
        not _BRANCH.fullmatch(branch)
        or ".." in branch
        or branch.endswith((".lock", "/"))
    ):
        raise ValueError(f"branch name not allowed: {branch!r}")
    if (
        not _AGENT_ID.fullmatch(agent_id)
        or ".." in agent_id
        or agent_id.endswith(".lock")
    ):
        raise ValueError(f"agent id not allowed: {agent_id!r}")
    real = Path(os.path.realpath(source))
    if Path(os.path.realpath(agent_root)) not in real.parents:
        raise ValueError(f"source {source} resolves to {real}, outside {agent_root}")
    if real.is_file():
        lab_git(lab_repo, "bundle", "verify", str(real))
    elif real.is_dir():
        git_dir = real / ".git"
        for part in (git_dir, git_dir / "objects", git_dir / "refs"):
            if part.is_symlink() or not part.is_dir():
                raise ValueError(
                    f"{part} must be a real directory (not a link or a gitfile)"
                )
        for name in _REDIRECTS:
            if os.path.lexists(git_dir / name):
                raise ValueError(f"{git_dir / name} makes git read from another place")
    else:
        raise ValueError(f"source {real} is neither a bundle file nor a clone")
    dest_ref = f"refs/lab/incoming/{agent_id}"
    lab_git(
        lab_repo,
        "fetch",
        "--quiet",
        "--no-tags",
        "--no-recurse-submodules",
        "--no-write-fetch-head",
        "--",
        str(real),
        f"+refs/heads/{branch}:{dest_ref}",
    )
    kind = lab_git(lab_repo, "cat-file", "-t", dest_ref)
    if kind != "commit":
        lab_git(lab_repo, "update-ref", "-d", dest_ref)
        raise ValueError(f"{branch!r} names a {kind}, not a commit")
    return lab_git(lab_repo, "rev-parse", "--verify", dest_ref)
