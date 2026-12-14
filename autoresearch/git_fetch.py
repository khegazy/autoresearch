"""Fetch an agent's branch into the lab's repository from a git bundle, running none of its code.

An agent's commits reach the lab only as a git *bundle* (interface spec, Section 5.3,
gate 3): a throwaway container mounts the agent's clone read-only and an empty
``fetch/<agent id>/`` folder read-write, and runs only ``git bundle create`` there. A
bundle is a data file, so on the host no configuration, hook or program of the agent's
clone is read at all; git on the host never opens an agent's clone.

The bundle itself was written by code the agent may control, so it is read under the
spec's R-READ rule (Section 9, steps 1 to 4) before git sees it:

* It must be ``<agent_root>/<agent_id>/<name>``: one agent can never hand in a file from
  another agent's folder. Both names are opened with ``O_PATH | O_NOFOLLOW`` below a
  descriptor of ``agent_root``, so a symbolic link is refused, not followed; the folder
  must be a folder and the bundle a regular file (a FIFO or device is refused before
  anything opens it for reading).
* It is reopened for reading through ``/proc/self/fd`` and must still be the same regular
  file, of at most :data:`BUNDLE_CAP` bytes, and at most that many bytes are copied.
* The copy goes into a fresh mode-0700 folder inside the lab repository's own git
  directory. ``git bundle verify`` and ``git fetch`` read only that copy, so the agent's
  side cannot change the file between the checks and the fetch. The copy is deleted
  afterwards, whatever happens; deleting the original is the caller's job.

The git commands run through :func:`lab_git`. Why each setting (Git 2.51 documentation,
https://git-scm.com/docs, unless noted):

* ``GIT_CONFIG_GLOBAL=/dev/null`` and ``GIT_CONFIG_NOSYSTEM=1`` (Documentation/git.adoc,
  "Environment Variables"): no setting from a user's or the system's file applies. The
  Perlmutter login node's ``/etc/gitconfig`` defines ``filter.lfs.*`` with
  ``required=true`` (measured by the interface-spec review, 13 Dec 2026), so a committed
  ``.gitattributes`` with ``filter=lfs`` would otherwise run git-lfs on the host over
  files the agent chose.
* ``core.hooksPath=/dev/null`` and ``core.fsmonitor=false`` stop hooks (for example
  ``reference-transaction``, run when the fetch updates a ref) and a file-system monitor.
  A ``.gitattributes`` filter runs only where a working tree is written, and its command
  lives in ``filter.<name>.*`` configuration, which the lab's configuration does not define.
* ``protocol.allow=never`` with ``protocol.file.allow=always`` permits only a local
  path: no ``ext::`` transport (arbitrary command) and no SSH (CVE-2017-1000117).
* ``transfer.fsckObjects=true`` rejects malformed objects (for example the ``.gitmodules``
  and ``.git`` path tricks behind CVE-2018-11235); git 2.51 applies it to a bundle's pack
  too (tested).
* ``--no-recurse-submodules``, ``--no-tags``, ``--no-write-fetch-head`` and ``gc.auto=0``
  keep the fetch to the one branch asked for.
* ``git bundle verify`` first: the bundle must be complete or its prerequisites must
  already be in the lab repository. A filtered (partial) bundle passes verify but the
  fetch's connectivity check refuses it (tested).
* After the fetch the ref must name a *commit* itself (not a tag, tree or blob that could
  be peeled to one); otherwise the ref is deleted and the fetch is refused.
* The ref written is always ``refs/lab/incoming/<agent id>``, force-updated (``+``): an
  agent that rebases is not an alarm.

Not done here: R-READ step 6 (the read in a child process that ``serve`` kills after
30 s, for a stalled file system) belongs to ``serve``'s caller of this function.

Tested by tests/test_git_fetch.py (spike SP-gitfetch).
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import tempfile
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
# Largest bundle accepted, in bytes (interface spec Section 5.3, gate 3.3: 1 GiB, Proposed).
BUNDLE_CAP = 1 << 30
_BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]*")
_NAME = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9._-]*"
)  # an agent id or the bundle's file name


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
    lab_repo: Path, bundle: Path, branch: str, agent_id: str, agent_root: Path
) -> str:
    """Fetch ``branch`` from an agent's bundle into ``refs/lab/incoming/<agent_id>``.

    See the module docstring for how the bundle is read and why each git setting is used.

    Parameters
    ----------
    lab_repo : pathlib.Path
        The lab's own repository, which receives the objects and the ref.
    bundle : pathlib.Path
        Absolute path ``<agent_root>/<agent_id>/<file name>`` of the bundle.
    branch : str
        Branch name in the bundle (letters, digits, ``._/-``; not starting with ``-``).
    agent_id : str
        Agent identifier (letters, digits, ``._-``); names the agent's folder and the
        destination ref.
    agent_root : pathlib.Path
        Absolute path of the lab-owned folder that holds one folder per agent
        (``fetch/`` in the spec's layout, Section 1.2).

    Returns
    -------
    str
        The commit hash that ``refs/lab/incoming/<agent_id>`` now points to.

    Raises
    ------
    ValueError
        If a path is not absolute; a name is not of the allowed form; the bundle is not
        directly in the agent's own folder; a link, a non-regular file or a file larger
        than :data:`BUNDLE_CAP` is met; or the fetched ref is not a commit (the ref is
        then removed).
    OSError
        If the bundle or the agent's folder does not exist or cannot be opened.
    RuntimeError
        If git fails, including ``git bundle verify`` on a bad bundle.
    """
    for path in (lab_repo, bundle, agent_root):
        if not path.is_absolute():
            raise ValueError(f"path must be absolute: {path}")
    if (
        not _BRANCH.fullmatch(branch)
        or ".." in branch
        or branch.endswith((".lock", "/"))
    ):
        raise ValueError(f"branch name not allowed: {branch!r}")
    if not _NAME.fullmatch(agent_id) or ".." in agent_id or agent_id.endswith(".lock"):
        raise ValueError(f"agent id not allowed: {agent_id!r}")
    if bundle.parent != agent_root / agent_id or not _NAME.fullmatch(bundle.name):
        raise ValueError(f"bundle {bundle} is not a file in {agent_root / agent_id}")
    git_dir = lab_git(lab_repo, "rev-parse", "--absolute-git-dir")
    private = tempfile.mkdtemp(prefix="incoming-bundle-", dir=git_dir)  # mode 0700
    copy = Path(private) / "branch.bundle"
    fds: list[int] = []
    try:
        # R-READ steps 2 to 4 (interface spec Section 9): walk without following links,
        # refuse anything but a folder then a regular file, reopen, check the size first.
        fds.append(os.open(agent_root, os.O_PATH | os.O_DIRECTORY))
        for name, is_kind in ((agent_id, stat.S_ISDIR), (bundle.name, stat.S_ISREG)):
            fds.append(os.open(name, os.O_PATH | os.O_NOFOLLOW, dir_fd=fds[-1]))
            if not is_kind(os.fstat(fds[-1]).st_mode):
                raise ValueError(
                    f"{bundle}: {name} is a link or of the wrong file type"
                )
        first = os.fstat(fds[-1])
        fds.append(os.open(f"/proc/self/fd/{fds[-1]}", os.O_RDONLY | os.O_NONBLOCK))
        again = os.fstat(fds[-1])
        if (again.st_dev, again.st_ino) != (
            first.st_dev,
            first.st_ino,
        ) or not stat.S_ISREG(again.st_mode):
            raise ValueError(f"{bundle} changed while it was opened")
        if again.st_size > BUNDLE_CAP:
            raise ValueError(f"{bundle} is larger than {BUNDLE_CAP} bytes")
        with copy.open("xb") as out:
            copied = 0
            while chunk := os.read(fds[-1], 1 << 20):
                copied += len(chunk)
                if copied > BUNDLE_CAP:  # the file grew after the size check
                    raise ValueError(f"{bundle} is larger than {BUNDLE_CAP} bytes")
                out.write(chunk)
        lab_git(lab_repo, "bundle", "verify", str(copy))
        dest_ref = f"refs/lab/incoming/{agent_id}"
        lab_git(
            lab_repo,
            "fetch",
            "--quiet",
            "--no-tags",
            "--no-recurse-submodules",
            "--no-write-fetch-head",
            "--",
            str(copy),
            f"+refs/heads/{branch}:{dest_ref}",
        )
    finally:
        for fd in fds:
            os.close(fd)
        shutil.rmtree(private)
    kind = lab_git(lab_repo, "cat-file", "-t", dest_ref)
    if kind != "commit":
        lab_git(lab_repo, "update-ref", "-d", dest_ref)
        raise ValueError(f"{branch!r} names a {kind}, not a commit")
    return lab_git(lab_repo, "rev-parse", "--verify", dest_ref)
