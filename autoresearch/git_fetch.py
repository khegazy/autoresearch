"""Fetch an agent's branch into the lab's repository without running the agent's code.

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
  empties the global and system config (``GIT_CONFIG_GLOBAL``, ``GIT_CONFIG_SYSTEM``),
  so a hook in a user's global file cannot run either.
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
_REF = re.compile(r"refs/agents/[A-Za-z0-9._-]+/[A-Za-z0-9][A-Za-z0-9._/-]*")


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
        "GIT_CONFIG_SYSTEM": os.devnull,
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
    lab_repo: Path, agent_clone: Path, branch: str, dest_ref: str
) -> str:
    """Fetch ``branch`` of an agent's clone into ``lab_repo`` as ``dest_ref``.

    Runs ``git fetch`` from ``lab_repo`` and never inside ``agent_clone``; see the module
    docstring for the flags and the reason for each.

    Parameters
    ----------
    lab_repo : pathlib.Path
        The lab's own repository, which receives the objects and the ref.
    agent_clone : pathlib.Path
        Absolute path of the agent's clone (untrusted).
    branch : str
        Branch name in the clone (letters, digits, ``._/-``; not starting with ``-``).
    dest_ref : str
        Ref to create or force-update in ``lab_repo``, of the form
        ``refs/agents/<agent>/<name>``.

    Returns
    -------
    str
        The commit hash that ``dest_ref`` now points to.

    Raises
    ------
    ValueError
        If a path is not absolute, or the branch or ref name is not of the allowed form.
    RuntimeError
        If git fails.
    """
    for path in (lab_repo, agent_clone):
        if not path.is_absolute():
            raise ValueError(f"path must be absolute: {path}")
    if (
        not _BRANCH.fullmatch(branch)
        or ".." in branch
        or branch.endswith((".lock", "/"))
    ):
        raise ValueError(f"branch name not allowed: {branch!r}")
    if (
        not _REF.fullmatch(dest_ref)
        or ".." in dest_ref
        or dest_ref.endswith((".lock", "/"))
    ):
        raise ValueError(
            f"destination ref must look like refs/agents/<agent>/<name>: {dest_ref!r}"
        )
    lab_git(
        lab_repo,
        "fetch",
        "--quiet",
        "--no-tags",
        "--no-recurse-submodules",
        "--no-write-fetch-head",
        "--",
        str(agent_clone),
        f"+refs/heads/{branch}:{dest_ref}",
    )
    return lab_git(lab_repo, "rev-parse", "--verify", f"{dest_ref}^{{commit}}")
