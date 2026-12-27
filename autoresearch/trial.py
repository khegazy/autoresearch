"""Trial template: how a batch of trials becomes one Slurm job of container steps.

One module, three roles, Python standard library only (so it runs everywhere):

1. **Lab side** (login node): :func:`write_inputs` validates one trial's overrides and
   writes its folder (Sec. 4.1 of the interface specification); :func:`build_script` writes
   the batch's job script, which the patched the_lab.api submits as one experiment.
2. **Job side** (compute node, ``job_python -I trial.py step ...``): :func:`run_step`
   supervises one trial: ``started`` file, one ``srun`` step that runs ``podman-hpc``,
   cancellation, ``exit`` file.
3. **Container side** (this file mounted read-only as ``/opt/lab/run_trial.py``):
   :func:`launch` reads ``/run/lab/inputs.json`` and runs the trial's command.

No string an agent supplied reaches a shell: the job script holds only lab-generated paths
and ids, overrides travel in ``inputs.json`` and become one argument each of an argument
list (interface specification Sec. 4.1 and review items F5 and M4).
"""

from __future__ import annotations

import contextlib
import errno
import fnmatch
import json
import math
import os
import pwd
import re
import shlex
import shutil
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, NoReturn

# Where the trial container sees its four mounts (interface spec. Sec. 1.3, "Trial").
WORK, INPUTS, LAUNCHER, OUT = (
    "/work",
    "/run/lab/inputs.json",
    "/opt/lab/run_trial.py",
    "/out",
)
# Walls every trial container gets after the site's flags, so that a site flag cannot undo
# them (podman takes the last of each). podman-hpc runs every container with
# seccomp=unconfined (docs/sites/perlmutter.qmd Sec. 7); with these, agent code has podman's
# system-call filter, no capabilities, no new privileges (no nested user namespace), a
# read-only image with a bounded /tmp and a process limit. All measured to keep PyTorch on
# the GPU working on a compute node (review of WP5, docs/notes/research/2026-12-13_review_wp5.md).
# podman-hpc's hook stays on: it is what mounts the GPU (``--gpu``; measured, no GPU without
# it), and it reads only the environment the lab sets. Sizes are provisional.
# Inside a Slurm step ``--pids-limit`` is ignored: the step's cgroup has only the cpuset, cpu
# and memory controllers (measured on Perlmutter, 15 Dec 2026; docs/sites/perlmutter.qmd
# Sec. 6). The process limit that holds there is RLIMIT_NPROC (``--ulimit=nproc``; a container
# under ``nproc=64`` failed its 45th fork with EAGAIN). The kernel compares it with the count of
# *all* the user's processes and threads on the node, so it bounds the node's job as a whole:
# one trial that forks without end makes its siblings' forks fail too, but the lab's supervisor
# and srun keep the user's own, much higher limit. ``--pids-limit`` stays for hosts that
# delegate the pids controller. Ref: Linux man-pages, getrlimit(2), RLIMIT_NPROC.
# Measured in a later job (15 Dec 2026, docs/sites/perlmutter.qmd Sec. 6): two containers started
# with ``--ulimit=nproc=200:200`` share one count (the first forked 150, the second then only 11;
# one container alone forked 180), while 300 processes started outside any container in the same
# job were not limited. So the count is shared by the user's containers on the node (reasoning:
# rootless podman's user namespace, where RLIMIT_NPROC is counted per user namespace since Linux
# 5.14, user_namespaces(7)), about 20 of it is used per container by podman itself, and the
# supervisors and srun are not counted.
TRIAL_NPROC = (
    16384  # 4 trials of a node x podman's former per-container 4096; provisional
)
TRIAL_LIMITS = (
    "--security-opt=seccomp=/etc/containers/seccomp.json",
    "--cap-drop=all", "--security-opt=no-new-privileges",
    "--read-only", "--read-only-tmpfs=false", "--tmpfs=/tmp:rw,nosuid,nodev,size=8g",
    # Measured read-only without this entry (``--read-only`` with ``--read-only-tmpfs=false``:
    # ``shm on /dev/shm type tmpfs (ro,nosuid,nodev,noexec,size=64000k)``, ``touch`` gives "Read-only file
    # system"), and PyTorch DataLoader workers pass batches through /dev/shm. tmpfs pages are charged to
    # the step's memory (measured in the same job: 6000 MiB written into /tmp under ``srun --mem=4G`` was
    # OOM-killed), so the size only bounds it below the step's share. docs/sites/perlmutter.qmd Sec. 6.
    "--tmpfs=/dev/shm:rw,nosuid,nodev,noexec,size=8g",
    "--pids-limit=4096", f"--ulimit=nproc={TRIAL_NPROC}:{TRIAL_NPROC}",
)  # fmt: skip
# Site flags that would weaken a container's wall (privileges, host namespaces, the
# system-call filter, the podman-hpc hook, extra mounts or variables, the process limit, or the
# out-of-memory killer, which is what enforces a memory cap); refused in the site
# flags of agents (autoresearch.agent) and trials alike.
WEAKENING_FLAG = re.compile(
    r"(--(privileged|cap-add|network(?!=)|network=host|net|pid|ipc|uts|userns|security-opt|"
    r"annotation|volumes-from|volume|mount|env|device|pod|cgroupns|ulimit|oom-kill-disable|oom-score-adj)|-v|-e)\b"
)
# Hidden kinds (spec Sec. 3.4): id prefix of each. ``H-`` and ``L-`` have their own sequences.
RUN_PREFIX = {"full_eval": "H", "locked_test": "H", "planted": "L"}
MAX_OVERRIDES, MAX_VALUE_CHARS = 64, 256  # gate 2 limits (spec Sec. 5.3)
CANCEL_POLL_S = 30  # spec. Sec. 4: the job checks the cancel files every 30 s
LOG_TAIL_BYTES = (
    1 << 20
)  # of each of a trial's logs; agents see the last 8 KiB (spec Sec. 4.2); provisional
HOST_PATH = "/usr/bin:/bin"  # PATH of the container tool's cleaned environment
# Errors a trial can cause in its own ``out/`` (a folder made unreadable, removed or swapped
# for a link): at a check, the trial is stopped. Any other errno (EIO, ESTALE, ...) is the
# file system's, so the check is tried again at the next interval. ``scorer.py`` is mounted
# alone into its container and cannot import this file: it keeps a copy of this set, and
# ``tests/test_trial.py`` asserts the two are equal.
TRIAL_FAULT_ERRNOS = frozenset(
    {errno.EACCES, errno.EPERM, errno.ENOENT, errno.ELOOP, errno.ENOTDIR}
)

# Ids name folders and containers: no leading "." (".." would be the parent) or "-" (an option).
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_ABS_PATH = re.compile(r"/[A-Za-z0-9._/+-]+")
_IMAGE = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9._/:@-]*"
)  # not a leading "-": podman would read an option
_FLAG = re.compile(r"--?[A-Za-z0-9][A-Za-z0-9._:=,@/-]*")
_KEY = re.compile(r"\+?[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*")
_WORD = re.compile(
    r"[A-Za-z0-9_.+/-]+"
)  # a string override value: no space, quote, $, [ ] { } , =


def _check(pattern: re.Pattern, value: object, what: str) -> str:
    if not (isinstance(value, str) and pattern.fullmatch(value)):
        raise ValueError(f"{what} must match {pattern.pattern!r}, got {value!r}")
    return value


def utc_now(seconds: float | None = None) -> str:
    """Return a UTC time as ``2026-12-13T05:00:00Z`` (interface specification Sec. 0).

    ``seconds`` since the epoch (a test's fake clock); default now.
    """
    moment = (
        datetime.now(UTC) if seconds is None else datetime.fromtimestamp(seconds, UTC)
    )
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def write_durable(path: Path, text: str | bytes, mode: int = 0o666) -> None:
    """Write ``text`` (or raw bytes: a log tail may cut a character) to ``path`` so that a crash leaves the old or the new file, never half.

    Temporary file in the same folder, flush, ``fsync``, ``os.replace``, ``fsync`` of the
    folder (interface specification Sec. 9, write rules). ``mode`` is the file's mode before
    the umask applies; a secret passes ``0o600``, so it is never readable by others, not even
    briefly. The temporary name holds the process and thread ids, so threads of one process
    that write the same file at once (a parallel ``stop``) never share it.
    """
    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}.{threading.get_native_id()}")
    tmp.unlink(
        missing_ok=True
    )  # a leftover of a crashed write, whose mode or link is unknown
    with os.fdopen(
        os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode),
        "wb" if isinstance(text, bytes) else "w",
    ) as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def check_wall_flags(
    flags: list[str], what: str, memory_mib: int | None = None
) -> None:
    """Refuse a site file's container flags (trial, scorer, fetch) that lack ``--network=none`` or hold one :data:`WEAKENING_FLAG` matches, and a trial's memory cap that is not an int of at least 1.

    ``memory_mib`` is checked when given: ``srun --mem=0`` means all the memory of the node, and a
    ``bool`` is not a size.

    Raises
    ------
    ValueError
        Naming ``what`` and the flags, or the memory cap.
    """
    if memory_mib is not None and (type(memory_mib) is not int or memory_mib < 1):
        raise ValueError(f"memory_mib must be an int of at least 1, got {memory_mib!r}")
    if "--network=none" not in flags or any(WEAKENING_FLAG.match(f) for f in flags):
        raise ValueError(
            f"{what} flags must hold --network=none and nothing that weakens the wall: {flags}"
        )


def override_arg(key: str, value: bool | int | float | str) -> str:
    """Render one Hydra override ``key=value`` from a scalar, or refuse it.

    Parameters
    ----------
    key : str
        Hydra key, optionally with a leading ``+`` (a new key), dotted names.
    value : bool or int or float or str
        A boolean, an integer, a finite float, or a plain word (letters, digits and
        ``_ . + / -`` only). Lists, mappings, ``None``, ``nan``, words Hydra reads as null,
        nan or inf, and any string with a space, quote, ``$``, bracket, comma or ``=`` are
        refused, so Hydra cannot read an interpolation, a list or a sweep out of a value.

    Raises
    ------
    ValueError
        If the key or the value is not allowed.
    """
    _check(_KEY, key, "override key")
    if isinstance(value, bool):
        text = "true" if value else "false"
    elif isinstance(value, int):
        text = str(value)
    elif isinstance(value, float) and math.isfinite(value):
        text = repr(value)
    else:
        text = _check(_WORD, value, f"value of override {key!r}")
        # Hydra reads the words null, nan and inf (any case, signed) and an overflowing
        # number such as 1e400 as None or a non-finite float (measured, hydra-core 1.3.8).
        try:
            finite = math.isfinite(float(text))
        except ValueError:
            finite = text.lower() != "null"
        if not finite:
            raise ValueError(
                f"value of override {key!r} reads as null, nan or inf: {text!r}"
            )
    return f"{key}={text}"


def parse_override(text: str) -> tuple[str, bool | int | float | str]:
    """Split one Hydra override ``key=value`` into a key and a typed scalar (the inverse of :func:`override_arg`).

    ``true`` and ``false`` become booleans, a decimal integer an ``int``, any other number a
    ``float`` and everything else a ``str``. Nothing is validated here: :func:`override_arg`
    and :func:`check_overrides` refuse what is not allowed.

    Raises
    ------
    ValueError
        If ``text`` is not a string of the form ``key=value``.
    """
    key, equals, value = text.partition("=") if isinstance(text, str) else ("", "", "")
    if not (key and equals):
        raise ValueError(f"an override looks like key=value, got {text!r}")
    if value in ("true", "false"):
        return key, value == "true"
    if re.fullmatch(r"[+-]?[0-9]+", value):
        return key, int(value)
    if re.fullmatch(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", value):
        return key, float(value)
    return key, value


def check_overrides(
    overrides: dict[str, bool | int | float | str],
    reserved: set[str],
    overridable: list[str] | None = None,
) -> None:
    """Refuse overrides that are not allowed (interface specification Sec. 5.3, gate 2).

    Every key and value must render through :func:`override_arg`, and no key may be one the
    lab sets (``reserved`` and ``hydra.run.dir``). For an agent's trial (``overridable`` is
    a list of globs) also: no leading ``+``, no ``hydra`` group or ``_target_`` part, at
    most :data:`MAX_OVERRIDES` overrides, a value of at most :data:`MAX_VALUE_CHARS`
    characters, and each key must match one of the globs.

    Raises
    ------
    ValueError
        With the first reason found.
    """
    if overridable is not None and len(overrides) > MAX_OVERRIDES:
        raise ValueError(f"at most {MAX_OVERRIDES} overrides, got {len(overrides)}")
    for key in overrides:
        name = key.removeprefix("+")
        override_arg(key, overrides[key])
        if name in reserved | {"hydra.run.dir"}:
            raise ValueError(f"override {key!r} is set by the lab")
        if overridable is not None:
            parts = name.split(".")
            if key[0] in "+~" or "_target_" in parts or parts[0] == "hydra":
                raise ValueError(
                    f"override {key!r} is never allowed in an agent's trial"
                )
            if not any(fnmatch.fnmatchcase(name, glob) for glob in overridable):
                raise ValueError(f"override {key!r} matches none of {overridable}")
            if len(str(overrides[key])) > MAX_VALUE_CHARS:
                raise ValueError(
                    f"value of {key!r} has more than {MAX_VALUE_CHARS} characters"
                )


def write_inputs(
    trials_dir: Path,
    trial_id: str,
    *,
    template: str,
    image: str,
    entry: list[str],
    seed_key: str,
    seed: int,
    steps_key: str,
    steps: int,
    outputs: dict,
    overrides: dict[str, bool | int | float | str],
    overridable: list[str] | None = None,
    workdir: str = ".",
) -> Path:
    """Create ``<trials_dir>/<trial_id>/`` (mode 0700, with ``out/``) and write ``inputs.json``.

    The fields are those of interface specification Sec. 4.1 plus ``image`` and ``workdir``
    (the spec does not say where either comes from).

    Parameters
    ----------
    trials_dir : pathlib.Path
        Existing lab-owned folder that holds the trial folders.
    trial_id : str
        Folder name, e.g. ``T-000123``; letters, digits and ``._-``.
    template, image : str
        Template name and trial image reference (pinned by digest in ``lab.yaml``).
    entry : list of str
        Command run in the container; ``entry[0]`` is the image's Python (absolute path).
    seed_key, steps_key : str
        Hydra keys the lab sets from ``seed`` (int >= 0) and ``steps`` (int >= 1).
    outputs : dict
        The template's ``outputs`` (``format``, ``files``) with ``max_bytes``, ``max_entries`` and
        ``max_depth`` (ints >= 1; :func:`autoresearch.scoring.create_run` fills them from the
        scorer's limits). The scorer reads the files, and the supervisor of :func:`run_step`
        stops a trial whose ``out/`` passes a limit.
    overrides : dict
        Scalar Hydra overrides (see :func:`override_arg`).
    overridable : list of str or None
        The template's ``overridable`` globs, for an agent's trial; the keys must match one,
        and ``hydra.*``, ``*._target_`` and the seed and step keys are refused. ``None``
        means a lab-launched trial, which may override any key but those set below.
    workdir : str
        Folder below ``/work`` the command starts in (``.`` for the repository root).

    Returns
    -------
    pathlib.Path
        The trial folder.

    Raises
    ------
    ValueError
        If any field is not allowed.
    FileExistsError
        If the trial folder exists (a trial id is never reused).
    """
    _check(_ID, trial_id, "trial id")
    _check(_IMAGE, image, "image")
    if not (
        isinstance(entry, list)
        and entry
        and all(isinstance(a, str) and a and "\0" not in a for a in entry)
        and entry[0].startswith("/")
    ):
        raise ValueError(
            f"entry must be a list of strings starting with an absolute path: {entry!r}"
        )
    _check(_KEY, seed_key, "seed_key")
    _check(_KEY, steps_key, "steps_key")
    if not all(type(n) is int for n in (seed, steps)) or seed < 0 or steps < 1:
        raise ValueError(
            f"need integers seed >= 0 and steps >= 1, got {seed!r}, {steps!r}"
        )
    if (
        not isinstance(outputs, dict)
        or not isinstance(outputs.get("files"), list)
        or not all(isinstance(f, str) for f in outputs["files"])
    ):
        raise ValueError(
            f"outputs must be a mapping with a list of file patterns: {outputs!r}"
        )
    for key in ("max_bytes", "max_entries", "max_depth"):
        if type(outputs.get(key)) is not int or outputs[key] < 1:
            raise ValueError(f"outputs.{key} must be an integer >= 1, got {outputs.get(key)!r}")  # fmt: skip
    _check(re.compile(r"[A-Za-z0-9._/-]+"), workdir, "workdir")
    if workdir.startswith("/") or ".." in workdir.split("/"):
        raise ValueError(f"workdir must stay below /work, got {workdir!r}")
    check_overrides(overrides, {seed_key, steps_key}, overridable)

    trial_dir = trials_dir / trial_id
    trial_dir.mkdir(mode=0o700)
    trial_dir.chmod(0o700)  # the mode of mkdir is reduced by the umask but never raised
    (trial_dir / "out").mkdir(mode=0o700)
    spec = {
        "template": template, "image": image, "entry": entry, "workdir": workdir,
        "overrides": overrides, "seed_key": seed_key, "seed": seed,
        "steps_key": steps_key, "steps": steps, "outputs": outputs,
    }  # fmt: skip
    write_durable(trial_dir / "inputs.json", json.dumps(spec, indent=2) + "\n")
    return trial_dir


def build_script(
    trials_dir: Path,
    trial_ids: list[str],
    *,
    batch_id: str,
    job_python: str,
    podman_scratch: Path,
    memory_mib: int,
    flags: list[str],
    gpus_per_node: int,
) -> str:
    """Return the job script of one batch: one supervised step per trial, ``gpus_per_node`` at a time.

    The script is the body the patched the_lab.api wraps and submits (interface spec.
    Sec. 4.1, "Script"). It records where it started (the wrapper leaves it in the
    checkout, which is the code mounted into the containers), changes to the lab-owned
    trials folder, starts one :func:`run_step` per trial with its own output in the trial's
    ``supervisor.log``, waits for all, prints the result line the_lab.api reads and exits 0, so one
    failed trial never fails the batch. Up to ``gpus_per_node`` trials run at once, one per
    GPU; a batch of more (a candidate's hidden runs, one per case and seed) puts trial ``i`` in
    lane ``i % gpus_per_node``, and each lane runs its trials one after the other, so the batch
    takes ``ceil(trials / gpus_per_node)`` turns. It has no ``export`` line (the_lab.api would
    hoist it above the preamble).

    Parameters
    ----------
    trials_dir : pathlib.Path
        Absolute lab-owned folder holding the trial folders; the script runs in it.
    trial_ids : list of str
        Distinct trial ids; more than ``gpus_per_node`` run in turn on the same GPUs.
    batch_id : str
        Batch id, printed in the result line.
    job_python : str
        Absolute path of the Python that runs this file on the compute node.
    podman_scratch : pathlib.Path
        Folder that is ``HOME`` and ``SCRATCH`` for every podman-hpc call (spec. Sec. 2.2).
    memory_mib : int
        Memory of one trial in MiB, at least 1: each step's ``srun --mem`` (:func:`step_command`).
    flags : list of str
        ``containers.trial_flags`` of the site file (network off, GPU).
    gpus_per_node : int
        GPUs of one node (site file).

    Raises
    ------
    ValueError
        If a value is not plain, ``memory_mib`` is not an int of at least 1 (a ``bool`` is
        refused), there is no trial or the ids repeat, or the
        flags lack ``--network=none`` or hold a flag :data:`WEAKENING_FLAG` refuses.
    """
    if not trial_ids or len(set(trial_ids)) != len(trial_ids):
        raise ValueError(f"need at least 1 distinct trial, got {trial_ids}")
    _check(_ID, batch_id, "batch id")
    check_wall_flags(flags, "trial", memory_mib)
    for path in (trials_dir, job_python, podman_scratch):
        _check(_ABS_PATH, str(path), "path")
    launcher = shlex.join([job_python, "-I", str(Path(__file__).resolve()), "step"])
    lines = [
        "#!/bin/bash",
        'code="$(pwd -P)"',
        f"cd {shlex.join([str(trials_dir)])} || exit 1",
    ]
    commands = []
    for trial_id in trial_ids:
        _check(_ID, trial_id, "trial id")
        args = shlex.join(
            [
                f"{trials_dir}/{trial_id}",
                str(podman_scratch),
                str(memory_mib),
                *(_check(_FLAG, f, "flag") for f in flags),
            ]
        )
        commands.append(f'{launcher} "$code" {args} > {trial_id}/supervisor.log 2>&1')
    for lane in filter(
        None, (commands[i::gpus_per_node] for i in range(gpus_per_node))
    ):
        lines.append(f"( {' ; '.join(lane)} ) &" if len(lane) > 1 else f"{lane[0]} &")
    lines += [
        "wait",
        f"echo '{json.dumps({'lab_batch': batch_id, 'trials': len(trial_ids)})}'",
        "exit 0",
    ]
    return "\n".join(lines) + "\n"


def podman_env(podman_scratch: Path, step: bool = False) -> dict[str, str]:
    """Return the cleaned environment of every podman-hpc call of the lab, on a login node or in ``srun``'s step.

    podman-hpc turns on host mounts from ``MOUNT_*`` and ``ENABLE_*`` variables, and keeps
    its image store under ``$SCRATCH``, so both are set here and nothing else is inherited
    (``docs/sites/perlmutter.qmd`` Sec. 2 and 3). ``USER`` is needed because podman-hpc
    falls back to it when ``os.getlogin()`` fails, as it does on compute nodes (no
    terminal); the name comes from the password database, not from the job's environment.
    Pass the result as ``env=`` to ``subprocess``; never extend it. It lives here, not in
    ``agent``, because this file also runs alone on compute nodes (standard library only).

    Off a Slurm step, ``PODMANHPC_MOUNT_PROGRAM`` replaces the site's mount program
    (``/usr/bin/fuse-overlayfs-wrap``) with ``squash_mount.sh``, next to this file: it mounts an
    image's squashed layer once and reuses it, where the site's stacks a mount per container that is
    not removed while a container started after it runs, which on the lab host is always (D-215,
    D-216, D-218). A step keeps the site's: Slurm ends a step's processes, its mounts' included,
    with the step, so a mount shared by two trials on a node would die with the first.

    Parameters
    ----------
    podman_scratch : Path
        The lab's podman folder (``<scratch>/podman``), used for ``HOME`` and ``SCRATCH``.
    step : bool
        True for a call in a trial's Slurm step on a compute node.

    Returns
    -------
    dict[str, str]
        ``PATH``, ``HOME``, ``SCRATCH``, ``USER`` and, off a step, ``PODMANHPC_MOUNT_PROGRAM``.

    Raises
    ------
    PermissionError
        If ``squash_mount.sh`` is not executable (an install that dropped its mode): podman-hpc would
        fail at every container.
    """
    env = {"PATH": HOST_PATH, "HOME": str(podman_scratch), "SCRATCH": str(podman_scratch), "USER": pwd.getpwuid(os.getuid()).pw_name}  # fmt: skip
    if not step:
        program = Path(__file__).resolve().with_name("squash_mount.sh")
        if not os.access(program, os.X_OK):
            raise PermissionError(f"{program} is not executable: podman-hpc runs it as its mount program (D-218)")  # fmt: skip
        env["PODMANHPC_MOUNT_PROGRAM"] = str(program)
    return env


def step_command(
    code_dir: Path,
    trial_dir: Path,
    podman_scratch: Path,
    memory_mib: int,
    flags: list[str],
    name: str,
) -> list[str]:
    """Return the argument list of one trial's ``srun`` step (never run through a shell).

    The step takes one GPU of the job. ``--export`` gives ``srun`` and everything below it
    only :func:`podman_env`; Slurm still adds its own ``CUDA_VISIBLE_DEVICES``, which
    ``-e`` passes into the container. The container gets four mounts (plus ``cases/`` for an ``H-`` or ``L-`` run and ``methods/`` for an ``L-`` run, below): the code
    (read-only), ``inputs.json`` (read-only), this file as the launcher (read-only) and
    ``out/`` (the only writable path besides a bounded ``/tmp``); no socket, no lab folder.
    :data:`TRIAL_LIMITS` follow the site's flags.

    The trial's memory is capped by ``srun --mem``, not by podman's ``--memory``: measured
    on Perlmutter on 15 Dec 2026 (``docs/sites/perlmutter.qmd`` Sec. 6), podman-hpc's
    ``--memory`` is ignored inside a job step on a compute node (a trial capped at 120 GiB
    touched 180 GiB and exited 0; ``memory.max`` in the container read ``max``), while a step
    with ``--mem=8G`` that touched 12 GiB was OOM-killed and its sibling step, which touched
    4 GiB, finished. ``--mem`` is the real memory per node of the step (Slurm ``srun`` man page,
    https://slurm.schedmd.com/srun.html#OPT_mem; ``M`` is MiB).

    Parameters
    ----------
    code_dir : pathlib.Path
        The batch's checkout (the agent's commit).
    trial_dir : pathlib.Path
        The trial folder holding ``inputs.json`` and ``out/``.
    podman_scratch, memory_mib, flags
        As in :func:`build_script`.
    name : str
        Container name, so that a cancelled trial's container can be killed by name.
    """
    _check(_ABS_PATH, str(code_dir), "code path")  # a ":" or "," would misparse in -v
    check_wall_flags(
        flags, "trial", memory_mib
    )  # again here: run_step may be called directly
    spec = json.loads((trial_dir / "inputs.json").read_text())
    env = ",".join(f"{k}={v}" for k, v in podman_env(podman_scratch, step=True).items())
    mounts = [
        (code_dir, WORK, ":ro"), (trial_dir / "inputs.json", INPUTS, ":ro"),
        (Path(__file__).resolve(), LAUNCHER, ":ro"), (trial_dir / "out", OUT, ""),
    ]  # fmt: skip
    # Lab-launched hidden kinds only (spec. Sec. 1.3, "Trial"): ``cases/`` of an ``H-`` or ``L-`` run holds
    # copies of the hidden case inputs, ``methods/`` of an ``L-`` run the private methods, loaded
    # by _target_. The folder's presence decides the mount, so the id must agree: private
    # material in any other trial's folder (a lab fault) is refused, never mounted.
    for folder, target, kinds in (
        ("cases", "/cases", ("full_eval", "planted")),
        ("methods", "/private", ("planted",)),
    ):
        if os.path.lexists(trial_dir / folder):
            prefixes = tuple(f"{RUN_PREFIX[k]}-" for k in kinds)
            if not (
                trial_dir.name.startswith(prefixes)
                and stat.S_ISDIR(os.lstat(trial_dir / folder).st_mode)
            ):
                raise ValueError(
                    f"{trial_dir}/{folder} is only for a real folder of a run whose id starts {' or '.join(prefixes)}"
                )
            mounts.append((trial_dir / folder, target, ":ro"))
    private = (
        ["-e", "PYTHONPATH=/private"]
        if any(dst == "/private" for _, dst, _ in mounts)
        else []
    )
    return [
        shutil.which("srun") or "srun", "--ntasks=1", "--nodes=1", "--gpus=1", "--exact", f"--mem={memory_mib}M", f"--export={env}",
        shutil.which("podman-hpc", path=HOST_PATH) or "podman-hpc", "run", "--rm", "--name", name, *flags, *TRIAL_LIMITS,
        "-e", "HOME=/tmp", "-e", "CUDA_VISIBLE_DEVICES", *private, "--workdir", f"{WORK}/{spec['workdir']}",
        *(arg for src, dst, mode in mounts for arg in ("-v", f"{src}:{dst}{mode}")),
        spec["image"], spec["entry"][0], LAUNCHER,
    ]  # fmt: skip


def tree_usage(
    root: Path | str, max_entries: int, max_bytes: int, max_depth: int | None = None
) -> tuple[int, int, int, int]:
    """Count the entries below ``root``, add up the sizes of its regular files and find how deep its folders nest, stopping as soon as a limit is passed.

    Every entry counts (files, folders, links, FIFOs, sockets, devices). A regular file
    counts ``max(st_size, st_blocks * 512)`` bytes (``st_blocks`` is in 512-byte units, ``man 2
    stat``): the blocks it holds on disk, which can exceed its size (space reserved with
    ``fallocate(FALLOC_FL_KEEP_SIZE)``, or the rounding up to whole blocks), and for a sparse
    file its size. The scorer's ``outputs.max_bytes`` check adds up ``st_size`` only, so this
    measure is the larger of the two: a trial can be stopped here that the scorer would
    accept, never the other way round. Links are never followed: a link is one entry of no
    size. Space held by a file the trial unlinked but keeps open has no name and is not seen
    (``docs/notes/issues/trial_disk_use_outside_names.md``). Folders are opened
    with ``O_NOFOLLOW | O_DIRECTORY`` and listed through their descriptor
    (``os.scandir(fd)``), as in the scorer (R-READ step 5, interface specification Sec. 9),
    and the walk is iterative, so a tree nested deeper than Python's recursion limit is fine.
    A folder's descriptor is closed once its last subfolder is opened, so a deep chain holds
    two descriptors, not one per level. The walk visits at most ``max_entries + 1`` entries.

    This does not reuse :func:`autoresearch.scorer.list_tree`: ``scorer.py`` imports NumPy and
    is mounted alone into its container, and this file must stay standard-library only.
    The two also differ on purpose: ``list_tree`` refuses a link or a hard link, while this
    only measures.

    Parameters
    ----------
    root : pathlib.Path or str
        Folder to measure (a trial's ``out/``, an agent's folder). A link here is an error.
    max_entries, max_bytes : int
        Stop once the entry count or the byte total is larger than this.
    max_depth : int or None
        Stop once a folder is nested deeper than this (the folders directly in ``root`` are at
        depth 1, as in ``list_tree``). ``None``: no limit.

    Returns
    -------
    tuple of int
        ``(entries, bytes, depth, vanished)``: the totals when the walk ended (just past a
        limit, if one was passed, so the caller tests ``entries > max_entries``,
        ``bytes > max_bytes`` and ``depth > max_depth``), the deepest folder level seen and the
        number of entries that vanished during the walk (renamed or removed between being
        listed and being read). A walk with ``vanished > 0`` may have missed files, so a caller
        that must not be fooled by a trial that keeps renaming folders treats it as
        inconclusive.

    Raises
    ------
    OSError
        If ``root`` or a folder below it cannot be opened or listed (permission, a link
        swapped in for a folder, a path too long). An entry that vanishes during the walk is
        skipped and counted.
    """
    entries = size = deepest = vanished = 0
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    stack = [
        [os.open(root, flags), None, 0]
    ]  # [descriptor, subfolders left to open, depth]
    try:
        while stack:
            frame = stack[-1]
            fd, subdirs, depth = frame
            if subdirs is None:  # a folder not listed yet
                subdirs = frame[1] = []
                with os.scandir(fd) as scan:
                    for entry in scan:
                        try:
                            info = entry.stat(follow_symlinks=False)
                        except FileNotFoundError:
                            vanished += 1
                            continue
                        entries += 1
                        if stat.S_ISDIR(info.st_mode):
                            subdirs.append(entry.name)
                        elif stat.S_ISREG(info.st_mode):
                            size += max(
                                info.st_size, info.st_blocks * 512
                            )  # man 2 stat
                        if entries > max_entries or size > max_bytes:
                            return entries, size, deepest, vanished
            if not subdirs:
                os.close(stack.pop()[0])
                continue
            deepest = max(deepest, depth + 1)
            if max_depth is not None and depth + 1 > max_depth:
                return entries, size, deepest, vanished
            try:
                child = os.open(subdirs.pop(), flags, dir_fd=fd)
            except FileNotFoundError:
                vanished += 1
                continue
            if not subdirs:  # nothing else to open from this folder
                os.close(stack.pop()[0])
            stack.append([child, None, depth + 1])
        return entries, size, deepest, vanished
    finally:
        for frame in stack:
            os.close(frame[0])


def exit_record(code: int, elapsed_s: float, lab_fault: str | None = None) -> str:
    """Return the text of an ``exit`` file: ``at``, ``exit_code``, ``elapsed_s`` and, for a step that could not run, ``lab_fault``.

    Parameters
    ----------
    code : int
        The step's exit code (negative: killed by that signal).
    elapsed_s : float
        Seconds from the start of the supervisor's step to its end.
    lab_fault : str, optional
        A short reason the step never ran (a refused flag, no ``srun``, an unreadable
        ``inputs.json``, a job script of an older version). The lab then retries the trial and
        does not charge it to the student (:meth:`autoresearch.submission.Submission.apply_files`).
        Only the supervisor writes ``exit``: a trial's container never mounts it.
    """
    record = {"at": utc_now(), "exit_code": code, "elapsed_s": elapsed_s}
    return (
        json.dumps({**record, **({"lab_fault": lab_fault} if lab_fault else {})}) + "\n"
    )


def run_step(
    code_dir: Path,
    trial_dir: Path,
    podman_scratch: Path,
    memory_mib: int,
    flags: list[str],
    poll_s: float = CANCEL_POLL_S,
) -> int | None:
    """Run one trial as an ``srun`` step and record ``started``, the logs and ``exit`` (spec. Sec. 4.1).

    Skips the trial if its ``cancel`` file exists. Otherwise:

    1. Writes ``started`` (time and host) and empty ``stdout.log`` and ``stderr.log``.
    2. Reads ``inputs.json`` and starts the step with its output in pipes. If that fails (a
       refused flag, no ``srun``, an unreadable ``inputs.json``) the trial never ran: ``exit``
       records code 1 with a ``lab_fault`` reason (:func:`exit_record`), the error goes to the
       supervisor's stderr, and the lab retries the trial without charging the student.
       (``srun`` itself failing to create the step is not detected here: its message arrives in
       the same pipe as the trial's own output, so a trial could print it; see
       ``docs/notes/issues/shared_qos_step_memory.md``.) The step's output is read by threads. Two threads keep the last
       :data:`LOG_TAIL_BYTES` of each stream, so a trial that prints for hours cannot fill
       the disk. Every ``poll_s`` seconds, and at the end, the logs are rewritten (with
       :func:`write_durable`) if something new arrived.
    3. At every check, and once more after the step ended (so what the trial wrote in its last
       interval counts), it looks for ``cancel`` and measures ``out/`` with :func:`tree_usage`
       against the ``outputs`` limits of ``inputs.json`` (``max_bytes``, ``max_entries``,
       ``max_depth``). Once ``cancel`` exists or a limit is passed, or ``out/`` cannot be
       measured because of something the trial did (fail closed: it may have made it
       unreadable; see :data:`TRIAL_FAULT_ERRNOS`), or two checks in a row lost entries that
       vanished during the walk or failed with an error that is not in that set (a trial
       that keeps renaming folders, or provokes errors such as ``ESTALE``), it kills the
       trial's container by name at every check until the step ends (the other steps keep
       running; a kill that takes longer than ``poll_s`` is abandoned, printed to the
       supervisor's stderr and tried again at the next check). One such inconclusive check is printed to the supervisor's own stderr and
       the check is tried again at the next interval. A limit or a failure adds
       ``[lab] the trial was stopped: <reason>`` as the last line of ``stderr.log``; the step
       then ends with a nonzero code, which is how the lab sees it (``exit`` records 1 if the
       trial ended by itself with 0 before the kill reached it), and the contents of
       ``out/`` are removed once the container is gone (the trial is failed and nothing in it
       is scored). A log that cannot be written is printed to the supervisor's stderr and
       tried again at the next write; it never stops the watch.
    4. Writes ``exit`` (time, exit code, elapsed seconds).

    When run as the main thread, ``SIGTERM`` (Slurm sends it at the walltime and kills after
    ``KillWait``) rewrites the logs at once and ends the process. It writes ``exit`` only if
    the step has already returned, with the step's own code; otherwise there is no ``exit``
    and the lab settles the trial from Slurm's state (``walltime``, ``job_lost``, ``no_exit``). The handler
    stays until the final record is written. The reader threads are given at most ``poll_s``
    seconds to finish after the step ends: a leftover process holding the pipe must not hold
    the supervisor.

    A trial past its ``memory_mib`` is OOM-killed by Slurm (measured on Perlmutter on 15 Dec 2026,
    ``docs/sites/perlmutter.qmd`` Sec. 6: ``sacct`` state ``OUT_OF_MEMORY``); ``srun`` then
    returns a nonzero code, which is what ``exit`` records, so the trial fails alone.

    Returns
    -------
    int or None
        The step's exit code (negative: killed by that signal), 1 if the step could not be
        started, or ``None`` if skipped.
    """
    cancel = trial_dir / "cancel"
    if cancel.exists():
        return None
    logs = ("stdout.log", "stderr.log")
    tails, received, written = (
        {n: bytearray() for n in logs},
        dict.fromkeys(logs, 0),
        {},
    )
    lock = (
        threading.RLock()
    )  # re-entrant: the SIGTERM handler may run inside a locked block
    for log in logs:
        write_durable(trial_dir / log, b"")
    # ``started`` last: whoever sees it (the lab, the console's trial page) finds both logs.
    write_durable(
        trial_dir / "started",
        json.dumps({"at": utc_now(), "host": socket.gethostname()}) + "\n",
    )

    def drain(pipe: IO[bytes], log: str) -> None:
        with pipe:  # closed by the thread that reads it
            for chunk in iter(lambda: pipe.read1(1 << 16), b""):
                with lock:
                    tails[log] += chunk
                    del tails[log][:-LOG_TAIL_BYTES]
                    received[log] += len(chunk)

    def record(
        code: int | None = None, reason: str | None = None, lab_fault: str | None = None
    ) -> None:
        """Rewrite the logs that changed (with the reason as the last line of ``stderr.log``); with a ``code`` also write ``exit`` (with the ``lab_fault`` if there is one).

        A file that cannot be written (disk quota, I/O error) is reported on the supervisor's
        stderr and the others are still written; a log is tried again at the next call.
        """
        with lock:
            line = (
                f"\n[lab] the trial was stopped: {reason}\n".encode() if reason else b""
            )
            if line and not tails["stderr.log"].endswith(
                line
            ):  # a SIGTERM may repeat the call
                tails["stderr.log"] += line
                received["stderr.log"] += 1
            news = {n: (bytes(tails[n]), received[n]) for n in logs if received[n] != written.get(n, 0)}  # fmt: skip
        writes = [(trial_dir / log, data, count) for log, (data, count) in news.items()]
        if reason and code == 0:
            code = 1  # stopped for a limit just as the trial ended by itself: the kill found no container, yet it failed
        if code is not None:
            writes.append((trial_dir / "exit", exit_record(code, round(time.monotonic() - begin, 3), lab_fault), None))  # fmt: skip
        for path, data, count in writes:
            try:
                write_durable(path, data)
            except OSError as error:
                print(
                    f"[lab] cannot write {path}: {error}", file=sys.stderr, flush=True
                )
            else:
                written[path.name] = count

    begin = time.monotonic()
    name = f"{trial_dir.name}-{os.getpid()}"
    try:
        # An ``inputs.json`` written before these limits existed (a job queued over an upgrade) has
        # no such key: that limit is then off.
        outputs = json.loads((trial_dir / "inputs.json").read_text())["outputs"]
        limits = {k: outputs.get(k, math.inf) for k in ("max_bytes", "max_entries", "max_depth")}  # fmt: skip
        step = subprocess.Popen(  # noqa: S603  (an argument list of validated values, no shell)
            step_command(code_dir, trial_dir, podman_scratch, memory_mib, flags, name),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )  # fmt: skip
    except Exception as error:
        # The trial never ran, so the lab retries it and does not charge the student.
        print(f"[lab] cannot start the step of {trial_dir.name}: {error!r}", file=sys.stderr, flush=True)  # fmt: skip
        record(1, lab_fault=f"{type(error).__name__}: {error}"[:200])
        return 1
    readers = [threading.Thread(target=drain, args=(p, n), daemon=True) for p, n in zip((step.stdout, step.stderr), logs, strict=True)]  # fmt: skip
    for reader in readers:
        reader.start()
    reason = previous = None
    unsure = (
        0  # inconclusive checks in a row: entries vanished, or the file system failed
    )
    if threading.current_thread() is threading.main_thread():

        def on_sigterm(signum: int, frame: object) -> NoReturn:
            record(step.returncode, reason)  # ``exit`` only if the step has returned
            raise SystemExit(128 + signum)

        previous = signal.signal(signal.SIGTERM, on_sigterm)
    while True:
        try:
            code, ended = step.wait(timeout=poll_s), True
        except subprocess.TimeoutExpired:
            code, ended = None, False
        if not reason:  # at every check, and once more after the step ended: what the trial wrote in its last interval counts too
            try:
                entries, size, depth, vanished = tree_usage(trial_dir / "out", limits["max_entries"], limits["max_bytes"], limits["max_depth"])  # fmt: skip
            except OSError as error:
                if error.errno in TRIAL_FAULT_ERRNOS:
                    reason = f"out/ cannot be measured ({error.strerror or type(error).__name__})"
                else:  # maybe the file system's fault: try again at the next check
                    print(f"[lab] cannot measure {trial_dir}/out: {error}", file=sys.stderr, flush=True)  # fmt: skip
                    unsure += 1
            else:
                reason = (
                    f"out/ holds more than {limits['max_bytes']} bytes (outputs.max_bytes)" if size > limits["max_bytes"]
                    else f"out/ holds more than {limits['max_entries']} entries (outputs.max_entries)" if entries > limits["max_entries"]
                    else f"out/ nests folders deeper than {limits['max_depth']} (outputs.max_depth)" if depth > limits["max_depth"]
                    else None
                )  # fmt: skip
                unsure = unsure + 1 if vanished else 0
            # Fail closed after two inconclusive checks in a row. A walk that lost entries may
            # have missed files, and a trial that keeps renaming folders could hide them, or
            # provoke errors such as ESTALE, at every check; a checkpoint rotation or a real
            # file-system fault rarely spans two checks (reasoning, not measured). A real fault
            # that lasts that long stops the trial as its own failure, which is accepted.
            if unsure >= 2 and not reason:
                reason = (
                    "out/ cannot be measured (two checks in a row were inconclusive)"
                )
        if ended:
            break
        if cancel.exists() or reason:
            # Measured on Perlmutter: SIGTERM to srun ends the step but leaves the
            # container running, so the container is killed by name; ``--rm`` then
            # removes it and srun returns. The kill is repeated at every poll until the
            # step ends: a container is created seconds after its step starts (up to
            # ~30 s with four), and a kill before that fails with "no such container"
            # (measured, review of WP5 finding H1). A hung podman-hpc must not hold the
            # watch (logs, cancel, the step's end): the kill gets one interval, then it is
            # killed and tried again at the next check. Its output goes nowhere, so a
            # process it left behind holds no pipe that ``run`` would wait for.
            podman = shutil.which("podman-hpc", path=HOST_PATH) or "podman-hpc"
            try:
                subprocess.run(  # noqa: S603
                    [podman, "kill", name],
                    env=podman_env(podman_scratch, step=True),
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=poll_s,
                )  # fmt: skip
            except subprocess.TimeoutExpired:
                print(f"[lab] podman-hpc kill {name} took more than {poll_s} s: tried again at the next check", file=sys.stderr, flush=True)  # fmt: skip
        record()
    # Slurm forwards srun's output, so on a node nothing outside holds the pipes; the bound
    # is for a process that does (a test's fake container) and for safety.
    deadline = time.monotonic() + poll_s
    for reader in readers:
        reader.join(max(0.0, deadline - time.monotonic()))
    # A trial stopped for a limit is failed and nothing in it is scored: leave nothing on scratch.
    if reason:
        out, failed = trial_dir / "out", []

        def unlock(function: object, path: str, error: BaseException) -> None:
            """``shutil.rmtree`` handler: note the failure, free the folder (and its parent) the trial locked, for the second pass."""
            failed.append(f"{path}: {error}")
            for folder in (Path(path), Path(path).parent):
                with contextlib.suppress(OSError):
                    if folder.is_dir() and not folder.is_symlink():
                        folder.chmod(0o700)

        for _ in range(2):  # the second pass removes what the first one unlocked
            failed.clear()
            try:
                out.chmod(0o700)
                for child in out.iterdir():
                    if child.is_dir() and not child.is_symlink():
                        shutil.rmtree(child, onexc=unlock)
                    else:
                        child.unlink()
            except OSError as error:
                failed.append(str(error))
        if failed:
            print(f"[lab] could not clear {out}: {failed[:3]}", file=sys.stderr, flush=True)  # fmt: skip
    record(code, reason)
    # The handler goes back last: a SIGTERM until the final record still finds it.
    if previous is not None:
        signal.signal(signal.SIGTERM, previous)
    return code


def launch(inputs: str = INPUTS, out: str = OUT) -> None:
    """Replace this process with the trial's command (inside the container).

    The command is ``entry`` + the overrides + ``<seed_key>=<seed>`` + ``<steps_key>=<steps>``
    + ``hydra.run.dir=<out>``, as one argument list: no shell. Overrides were checked by
    :func:`write_inputs`; they are rendered through :func:`override_arg` again, which costs
    nothing and keeps this file safe on its own.
    """
    spec = json.loads(Path(inputs).read_text())
    argv = [
        *spec["entry"],
        *(override_arg(k, v) for k, v in spec["overrides"].items()),
        override_arg(spec["seed_key"], spec["seed"]),
        override_arg(spec["steps_key"], spec["steps"]),
        f"hydra.run.dir={out}",
    ]
    os.execv(argv[0], argv)  # noqa: S606


if __name__ == "__main__":
    # ``run_trial.py`` (no arguments): the container's launcher.
    # ``trial.py step <code> <trial dir> <podman scratch> <memory MiB> <flags>...``: one supervised step.
    usage = f"usage: {sys.argv[0]} | {sys.argv[0]} step CODE TRIAL_DIR PODMAN_SCRATCH MEMORY_MIB [FLAG...]"
    if len(sys.argv) == 1:
        launch()
    elif (
        sys.argv[1] == "step"
        and len(sys.argv) >= 6
        and re.fullmatch(r"[1-9][0-9]*", sys.argv[5])
    ):
        # A script queued before MEMORY_MIB existed has a flag as its 5th word: it exits here
        # with the usage message instead of reading the flag as the memory (and ``--mem=0``,
        # which Slurm reads as all the memory of the node, never reaches ``srun``).
        run_step(
            Path(sys.argv[2]),
            Path(sys.argv[3]),
            Path(sys.argv[4]),
            int(sys.argv[5]),
            sys.argv[6:],
        )
    else:
        # The trial never ran: if its folder is named, the lab retries it and does not charge the student.
        if sys.argv[1:2] == ["step"] and len(sys.argv) >= 4 and (Path(sys.argv[3]) / "inputs.json").is_file():  # fmt: skip
            write_durable(Path(sys.argv[3]) / "exit", exit_record(1, 0.0, "job script of an older version: usage error"))  # fmt: skip
        sys.exit(usage)
