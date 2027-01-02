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
* ``GIT_CEILING_DIRECTORIES=<parent of the folder>`` (``git help git``): git never climbs above the
  folder it is given, so a folder that holds no repository is refused instead of being answered by the
  first repository above it (which would receive the refs of a fetch or adopt). The variable is a
  colon-separated list without an escape, so a folder whose parent path holds a colon is refused.
* ``--no-recurse-submodules``, ``--no-tags``, ``--no-write-fetch-head`` and ``gc.auto=0``
  keep the fetch to the one branch asked for; ``maintenance.auto=false`` keeps git from starting
  its detached maintenance after a commit, merge or fetch (an orphan process the lab never waits for).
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

import fnmatch
import os
import re
import secrets
import selectors
import shutil
import signal
import subprocess
import tempfile
import time
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING

from autoresearch.scorer import open_regular
from autoresearch.trial import check_wall_flags

if TYPE_CHECKING:
    from autoresearch.submission import ProjectKeys

# Applied to every git command the lab runs against a repository an agent can influence.
HARDENED_CONFIG: tuple[str, ...] = (
    "core.hooksPath=/dev/null",
    "core.fsmonitor=false",
    "protocol.allow=never",
    "protocol.file.allow=always",
    "transfer.fsckObjects=true",
    "gc.auto=0",
    "maintenance.auto=false",  # no detached ``git maintenance run --auto`` after a commit, merge or fetch (git-config(1)): it outlives the call as an orphan
)
# Largest bundle accepted, in bytes (interface spec Section 5.3, gate 3.3: 1 GiB, Proposed).
BUNDLE_CAP = 1 << 30
STALE_BUNDLE_S = 3600  # a bundle this old was left by a crashed ``serve`` and is removed (:func:`bundle_branch`)
_BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]*")
_NAME = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9._-]*"
)  # an agent id or the bundle's file name


def lab_git(
    repo: Path, *args: str, raw: bool = False, env: dict[str, str] | None = None, stdin: str | None = None,
    timeout: float = 600, max_bytes: int | None = None,
) -> str | bytes:  # fmt: skip
    r"""Run git in the lab's repository with the hardened configuration; return stdout.

    Parameters
    ----------
    repo : pathlib.Path
        The lab's own repository (never an agent's clone): the top folder of a repository, or for ``clone``, ``init`` and ``apply`` a folder that is
        meant to be outside any repository. A folder that holds no repository raises ``RuntimeError`` instead of being answered by one above it.
    *args : str
        Arguments after ``git -C <repo> -c <hardened settings>``.
    raw : bool, default False
        Return standard output as the bytes git wrote, unchanged (a file's content must be read as the interpreter would read it).
    env : dict of str to str, optional
        Variables added to the fresh environment this function builds (it never inherits one): a push to GitHub gives its credential helper the token
        here (spec Sec. 5.5.6), never in an argument. A variable of the fresh environment is replaced if named here.
    stdin : str, optional
        Text for git's standard input (``update-ref --stdin``, ``cat-file --batch-check``, ``--batch``), sent as UTF-8.
    timeout : float, default 600
        Seconds after which git is killed, counted from the start of the call (also with ``max_bytes``).
    max_bytes : int, optional
        Keep at most this many bytes of standard output. Git writes to a pipe; once more than ``max_bytes`` bytes have come, git is
        killed and the first ``max_bytes`` bytes are returned, with no error for the kill. Standard error goes to a temporary file, so
        it can never block git. Not with ``stdin``. ``None`` reads all of standard output, as before. In this mode line endings are not translated (the
        unbounded mode turns ``\r\n`` into ``\n``).

    Returns
    -------
    str or bytes
        Standard output with the trailing newline removed (``raw``: unchanged bytes); with ``max_bytes``, at most that many bytes of it.

    Raises
    ------
    RuntimeError
        If the folder above ``repo`` has a colon in its path (``GIT_CEILING_DIRECTORIES`` is a colon-separated list without an escape, so it
        could not stop git from climbing; a caller that sets that variable in ``env`` itself is not refused). Also if git exits with a non-zero status by itself (not through the kill of ``max_bytes``); the message holds its standard error, and
        ``returncode`` is the exit code.
    subprocess.TimeoutExpired
        If git runs longer than ``timeout`` seconds (it is killed and waited for first). With ``max_bytes``, git gets up to one second more to exit
        after its output has ended, so output that ended just before the deadline is kept; a git that closed its output and does not exit is killed after that second.
    """
    git = shutil.which("git")
    if git is None:
        raise RuntimeError("git not found on PATH")
    ceiling = str(Path(repo).resolve().parent)
    if ":" in ceiling and "GIT_CEILING_DIRECTORIES" not in (env or {}):
        # The variable is a colon-separated list with no escape (``git help git``): git would ignore the pieces of this path and climb upward again.
        raise RuntimeError(f"git is not run in {repo}: the folder above it, {ceiling}, has a colon in its path, so git cannot be kept from looking for a repository higher up")  # fmt: skip
    command = [git, "-C", str(repo)]
    for setting in HARDENED_CONFIG:
        command += ["-c", setting]
    fresh = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "LANG": "C",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        # Git must not climb above ``repo`` to find a repository (``git help git``, GIT_CEILING_DIRECTORIES: a listed folder is not entered while
        # looking upward, the current folder itself is never excluded, and links in the entries are resolved). Without it a folder that holds no
        # repository would be answered by the first repository above it.
        "GIT_CEILING_DIRECTORIES": ceiling,
        **(env or {}),
    }
    # Constant arguments plus values validated by the callers.
    if max_bytes is None:
        done = subprocess.run(  # noqa: S603
            [*command, *args],
            capture_output=True,
            text=not raw,
            errors=None
            if raw
            else "replace",  # a diff or log of an agent's file may hold bytes that are not UTF-8
            env=fresh,
            input=stdin.encode() if raw and stdin is not None else stdin,
            check=False,
            timeout=timeout,
        )
        code, out, err = done.returncode, done.stdout, done.stderr
    else:
        if stdin is not None:
            raise ValueError("max_bytes is not supported with stdin")
        deadline, chunks, size = time.monotonic() + timeout, [], 0
        with (
            tempfile.TemporaryFile() as errors,
            subprocess.Popen(  # noqa: S603
                [*command, *args],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=errors,
                env=fresh,
            ) as proc,
            selectors.DefaultSelector() as selector,  # not ``select.select``, which fails for a descriptor of 1024 or more
        ):
            selector.register(proc.stdout, selectors.EVENT_READ)
            try:
                while size <= max_bytes:
                    left = deadline - time.monotonic()
                    if left <= 0 or not selector.select(left):
                        raise subprocess.TimeoutExpired([*command, *args], timeout)
                    chunks.append(os.read(proc.stdout.fileno(), 1 << 16))
                    size += len(chunks[-1])
                    if not chunks[-1]:
                        break
                if size > max_bytes:
                    proc.kill()  # more than wanted: the rest is not read
                    code = proc.wait()  # a killed git exits at once; a limit here could throw away the text already read
                else:
                    code = proc.wait(
                        timeout=max(deadline - time.monotonic(), 1)
                    )  # a grace of 1 s: output that ended just before the deadline is kept, and a git that closed its output and hangs is still killed
            finally:
                proc.kill()  # a no-op once git has exited; ``Popen.__exit__`` then waits for it, so no zombie stays
            errors.seek(0)
            err = errors.read()
        out = b"".join(chunks)[:max_bytes]
        out = out if raw else out.decode(errors="replace")
        code = (
            0 if size > max_bytes and code == -signal.SIGKILL else code
        )  # only our own kill is no error
    if code != 0:
        error = RuntimeError(
            f"git {args[0]} failed (rc={code}): {err.strip() if isinstance(err, str) else err.decode(errors='replace').strip()}"
        )
        error.returncode = code  # type: ignore[attr-defined]  # a caller that asks yes or no (``merge-base --is-ancestor``) reads exit code 1 as "no"
        raise error
    return out if raw else out.rstrip("\n")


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
    try:
        # R-READ steps 1 to 4 (interface spec Section 9; one implementation, in scorer.py):
        # walk without following links, refuse anything but a folder then a regular file,
        # reopen, check the size first.
        fd = open_regular(agent_root, [agent_id, bundle.name], BUNDLE_CAP)
        try:
            with copy.open("xb") as out:
                copied = 0
                while chunk := os.read(fd, 1 << 20):
                    copied += len(chunk)
                    if copied > BUNDLE_CAP:  # the file grew after the size check
                        raise ValueError(f"{bundle} is larger than {BUNDLE_CAP} bytes")
                    out.write(chunk)
        finally:
            os.close(fd)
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
        shutil.rmtree(private)
    kind = lab_git(lab_repo, "cat-file", "-t", dest_ref)
    if kind != "commit":
        lab_git(lab_repo, "update-ref", "-d", dest_ref)
        raise ValueError(f"{branch!r} names a {kind}, not a commit")
    return lab_git(lab_repo, "rev-parse", "--verify", dest_ref)


class FetchRefused(ValueError):  # noqa: N818
    """Gate 3 refuses a commit; ``attack`` is true for the refusals a confused agent cannot cause (spec Sec. 5.1)."""

    def __init__(self, reason: str, attack: bool = False) -> None:
        super().__init__(reason)
        self.attack = attack


# Names no fetched tree may hold at any depth (spec Sec. 5.3 gate 3.4; Sec. 1.4; review M2). ``__pycache__``: Python runs an
# unchecked-hash ``.pyc`` there without comparing it with its source (PEP 552), so a committed one would replace a protected module.
FORBIDDEN_NAMES = frozenset({
    ".the_lab", ".claude", ".mcp.json", "CLAUDE.md", "CLAUDE.local.md", ".gitattributes", ".lfsconfig", ".gitmodules", "__pycache__",
})  # fmt: skip


def tree_entries(repo: Path, rev: str) -> dict[str, tuple[str, str]]:
    """Return ``{path: (mode, sha)}`` for every entry of a commit's tree, folders and links included (``ls-tree -r -t -z``)."""
    listing = lab_git(repo, "ls-tree", "-r", "-t", "-z", rev)
    return {
        path: (head.split()[0], head.split()[2])
        for head, _, path in (
            entry.partition("\t") for entry in listing.split("\0") if entry
        )
    }


def bundle_branch(
    *, fetch_root: Path, clone: Path, agent_id: str, branch: str, podman: str, podman_env: dict[str, str], image: str,
    flags: list[str], container_args: tuple[str, ...], name: str, timeout_s: int = 300,
) -> Path:  # fmt: skip
    """Gate 3.2 of ``submit_trial`` (spec Sec. 5.3): bundle an agent's branch in a throwaway container.

    Only the agent's clone (read-only at ``/src``) and ``fetch/<agent id>/`` (read-write at
    ``/out``) are mounted; the container has no network and runs only ``git bundle create`` with
    hooks, fsmonitor and every user and system git configuration off. It writes no lab file, so
    ``serve`` runs it outside the lab's lock (``lab_tools.Tool.prepare``); the bundle and the
    container carry a random token, so two calls of one agent never share either.

    Parameters
    ----------
    fetch_root, clone : pathlib.Path
        ``fetch/`` (one folder per agent) and the agent's clone.
    agent_id, branch : str
        The caller and the branch of its approach (the lab derives it, the agent does not name it).
    podman, podman_env, image, flags, container_args : str, dict, str, list, tuple
        The container tool, its cleaned environment (:func:`autoresearch.trial.podman_env`), the
        agent image, ``containers.scorer_flags`` and ``agent.CONTAINER_LIMITS``.
    name : str
        The container's name; the token is appended.
    timeout_s : int
        Seconds the step may take; the container is then removed by name.

    Returns
    -------
    pathlib.Path
        The bundle, ``fetch/<agent id>/<token>.bundle``; :func:`fetch_commit` deletes it. Bundles over
        :data:`STALE_BUNDLE_S` old in that folder (a crash left them) are removed first.

    Raises
    ------
    FetchRefused
        If git cannot bundle the branch or the step times out.
    ValueError
        If ``flags`` lack ``--network=none`` or weaken the container (:func:`autoresearch.trial.check_wall_flags`).
    """
    check_wall_flags(flags, "fetch")
    token = secrets.token_hex(8)
    out = fetch_root / agent_id
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    for stale in out.glob("*.bundle"):
        if time.time() - stale.lstat().st_mtime > STALE_BUNDLE_S:
            stale.unlink()
    command = [
        podman, "run", "--rm", "--replace", "--name", f"{name}-{token}", *flags, "--cap-drop=all",
        "--security-opt=no-new-privileges", *container_args, "-e", "HOME=/tmp", "-e", "GIT_CONFIG_NOSYSTEM=1",
        "-e", "GIT_CONFIG_GLOBAL=/dev/null", "-v", f"{clone}:/src:ro", "-v", f"{out}:/out", image,
        "git", "-C", "/src", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false",
        "bundle", "create", f"/out/{token}.bundle", f"refs/heads/{branch}",
    ]  # fmt: skip
    try:
        done = subprocess.run(  # noqa: S603  (validated values, no shell)
            command, env=podman_env, capture_output=True, timeout=timeout_s, check=False
        )
    except subprocess.TimeoutExpired as error:
        subprocess.run(  # noqa: S603
            [podman, "rm", "--force", "--time=0", f"{name}-{token}"], env=podman_env, capture_output=True, check=False,
            timeout=30,
        )  # fmt: skip
        raise FetchRefused(
            f"bundling {branch} took longer than {timeout_s} s"
        ) from error
    if done.returncode != 0:
        tail = re.sub(r"[^\x20-\x7e]", "?", done.stderr.decode("ascii", "replace"))[
            -200:
        ]
        raise FetchRefused(f"git could not bundle branch {branch}: {tail}")
    return out / f"{token}.bundle"


def check_tree(
    lab_repo: Path, commit: str, protected: list[str], main_branch: str
) -> None:
    """Gate 3.4 (spec Sec. 5.3): refuse a commit whose whole tree breaks a rule of the lab.

    Every file of ``protected`` (globs) must be identical to ``main_branch``'s, no path may shadow a protected
    Python module (``<name>/__init__.py`` beside a protected ``<name>.py``, or the reverse, or a compiled ``.pyc`` or ``.so`` of
    the same name), no symbolic link or submodule may differ from ``main_branch``'s, and nothing may be
    named as in :data:`FORBIDDEN_NAMES`. :func:`fetch_commit` checks the head it imports with this, and
    ``submit_trial``'s ``commit`` argument checks the earlier commit a student picked, because an ancestor of a
    checked head need not pass (a later commit may have removed a file).

    Raises
    ------
    FetchRefused
        With ``attack`` true for a ``.the_lab`` entry.
    """
    entries, main = (
        tree_entries(lab_repo, commit),
        tree_entries(lab_repo, f"refs/heads/{main_branch}"),
    )
    for path in entries:
        if FORBIDDEN_NAMES & set(path.split("/")):
            raise FetchRefused(
                f"the tree holds {path}, which no branch may have",
                attack=".the_lab" in path.split("/"),
            )
        if entries[path][0] in ("120000", "160000") and entries[path] != main.get(path):
            raise FetchRefused(  # a link named like a protected module or folder would make Python import what it points to
                f"{path} is a symbolic link or a submodule that {main_branch} does not have: commit the files themselves"
            )

    def is_protected(path: str) -> bool:
        return any(fnmatch.fnmatchcase(path, glob) for glob in protected)

    def module(path: str) -> str | None:
        """Return the module a file would be imported as, or ``None``.

        ``evaluate.py``, ``evaluate/__init__.py`` and a compiled ``evaluate.pyc`` or
        ``evaluate.cpython-312-x86_64-linux-gnu.so`` are all ``evaluate`` (Python finds a compiled file before the source).
        """
        folder, _, name = path.rpartition("/")
        stem, dot, rest = name.partition(".")
        if not dot or rest.rsplit(".", 1)[-1] not in {"py", "pyc", "so", "pyd"}:
            return None
        return (
            (folder or None) if stem == "__init__" else f"{folder}/{stem}".lstrip("/")
        )

    for path in sorted(set(entries) | set(main)):
        if is_protected(path) and entries.get(path) != main.get(path):
            raise FetchRefused(
                f"{path} is protected: it must be the same as on {main_branch}; merge {main_branch} into your branch"
            )
    held = {module(path) for path in main if is_protected(path)} - {None}
    for path in entries:  # a package next to a protected module (or the reverse) would decide what ``import`` finds
        if module(path) in held and not (is_protected(path) and path in main):
            raise FetchRefused(
                f"{path} would shadow a protected Python module of {main_branch}"
            )


GITHUB_MAIN_REF = "refs/lab/github-main"  # the owner's ``main`` as last fetched from GitHub (``Pulls.fetch_main``), in the lab's clone
ORIGIN_MAIN_REF = "refs/lab/origin-main"  # the same from the clone's origin, in a lab with no ``github`` settings (``follow_main``)
STUDENT_REF = "refs/lab/student/{}"  # per commit the lab took from a student before the lab's ``main`` held it, in the lab's clone; never deleted (:func:`record_student_commits`)


def record_student_commits(
    lab_repo: Path, commits: Iterable[str], main_ref: str | None
) -> None:
    """Write :data:`STUDENT_REF` for every commit of ``commits`` that ``lab_repo`` has and ``main_ref`` does not hold yet (idempotent; three git calls however many).

    A ref says "this commit was a student's before ``main`` held it". A commit that ``main`` holds already (a student who submits at ``main``'s own commit, or a pre-guard
    fast-forward of ``main`` to a student's commit) gets none: a ref on an owner's commit would take it off the owner's own code in ``Checkers.coverage``. Refs written earlier stay.

    The record is what :func:`autoresearch.pulls.adopt_main` reads to tell student work from the owner's (D-179): the branch that held a commit may be
    replaced by the student's next submit, and ``refs/lab/incoming/<agent>`` always is. :func:`fetch_commit` records each commit it takes; ``serve`` records
    those of the run records at the first start of a lab from before D-179, with ``main_ref=None`` (no skip: the history of such a lab is ambiguous, so every run commit is recorded), and again, with the skip, when a re-cloned ``project/`` has lost the refs. A commit the clone lacks (pruned) is skipped, and so is anything that is not a full lower-case commit id.

    Parameters
    ----------
    lab_repo : pathlib.Path
        ``project/``.
    commits : iterable of str
        The commits to record.
    main_ref : str or None
        ``project.main_ref``; its commits are not recorded. ``None`` records every commit.
    """
    if not (
        wanted := sorted({c for c in commits if re.fullmatch(r"[0-9a-f]{40}", c)})
    ):  # a full id only: the text goes to git's input
        return
    seen = lab_git(
        lab_repo, "cat-file", "--batch-check", stdin="".join(f"{c}\n" for c in wanted)
    )  # "<id> commit <size>", or "<id> missing"
    if not (have := [line.split()[0] for line in seen.splitlines() if line.split()[1:2] == ["commit"]]):  # fmt: skip
        return
    new = set(lab_git(lab_repo, "rev-list", "--stdin", stdin="".join(f"{c}\n" for c in have) + f"--not\n{main_ref}\n").split()) if main_ref else set(have)  # fmt: skip  # what ``main`` does not hold
    if keep := [c for c in have if c in new]:
        lab_git(lab_repo, "update-ref", "--stdin", stdin="".join(f"update {STUDENT_REF.format(c)} {c}\n" for c in keep))  # fmt: skip


def fetch_commit(
    *, lab_repo: Path, mirror: Path, hidden: Path, fetch_root: Path, agent_id: str, branch: str,
    protected: list[str], project: ProjectKeys, bundle: Path,
) -> str:  # fmt: skip
    """Gate 3.3 to 3.5 of ``submit_trial`` (spec Sec. 5.3): bring a bundled branch into the lab's repositories, or refuse.

    1. **Import on the host** with :func:`fetch_agent_branch` (R-READ, ``bundle verify``, hardened
       ``lab_git``): the commit lands in ``refs/lab/incoming/<agent id>``; it and its ancestors that ``main`` lacks are recorded for good (:func:`record_student_commits`).
    2. **Tree check** of the whole fetched tree: every file of ``protected`` (globs) is identical
       to ``main_branch``'s, no path shadows a protected Python module (``<name>/__init__.py`` beside a
       protected ``<name>.py``, or ``<name>.py`` beside a protected ``<name>/__init__.py``), and nothing is named as in :data:`FORBIDDEN_NAMES`. A refusal deletes the
       incoming ref, so nothing reaches the mirror.
    3. **Publish exact refs:** ``+refs/lab/incoming/<agent>:refs/heads/<branch>`` to ``mirror`` and
       ``+refs/lab/incoming/<agent>`` to ``hidden``, so the_lab.api's own branches never reach the mirror.

    The bundle is deleted whatever happens. This part writes lab files, so it runs under the lab's lock.

    Parameters
    ----------
    lab_repo, mirror, hidden : pathlib.Path
        ``project/``, ``mirror.git`` and ``project-hidden/``.
    fetch_root : pathlib.Path
        ``fetch/`` (one folder per agent).
    agent_id, branch : str
        The caller and the branch of its approach.
    protected : list of str
        ``project.protected_files``.
    project : autoresearch.submission.ProjectKeys
        The ``project`` settings (``main_branch``, ``main_ref``).
    bundle : pathlib.Path
        The file :func:`bundle_branch` returned.

    Returns
    -------
    str
        The commit hash.

    Raises
    ------
    FetchRefused
        With ``attack`` true for a ``.the_lab`` entry in the tree or a bundle that R-READ refuses.
    """
    ref = f"refs/lab/incoming/{agent_id}"
    try:
        try:
            commit = fetch_agent_branch(lab_repo, bundle, branch, agent_id, fetch_root)
        except (
            ValueError
        ) as error:  # R-READ or a malformed name: not something a confused agent causes
            raise FetchRefused(
                f"the bundle of {branch} was refused: {error}", attack=True
            ) from error
        except (
            RuntimeError,
            OSError,
        ) as error:  # git's refusal, or no bundle was written
            raise FetchRefused(
                f"git refused the bundle of {branch}: {error}"
            ) from error
        record_student_commits(
            lab_repo, lab_git(lab_repo, "rev-list", commit, "--not", project.main_ref, *lab_git(lab_repo, "for-each-ref", "--format=%(refname)", GITHUB_MAIN_REF, ORIGIN_MAIN_REF).split()).split(), project.main_ref
        )  # the head and its ancestors that neither ``main`` nor the owner's fetched ``main`` holds (``adopt_main`` publishes ``main`` to the mirror before it moves the clone's, so a student may have merged a ``main`` the clone lacks; students see only the lab's, so none is the student's); before the check: a refused commit is a student's too  # fmt: skip
        check_tree(lab_repo, commit, protected, project.main_branch)
        lab_git(lab_repo, "push", "--quiet", str(mirror), f"+{ref}:refs/heads/{branch}")
        lab_git(lab_repo, "push", "--quiet", str(hidden), f"+{ref}:{ref}")
        return commit
    except FetchRefused:
        subprocess.run(  # noqa: S603
            [
                shutil.which("git") or "git",
                "-C",
                str(lab_repo),
                "update-ref",
                "-d",
                ref,
            ],
            capture_output=True,
            check=False,
        )
        raise
    finally:
        bundle.unlink(missing_ok=True)
