"""Lab side of scoring: run the scorer container, keep score records, start hidden runs (WP8).

Research-grade code on a security boundary. ``serve`` (a later package) calls these two
functions; the program that runs *inside* the container is ``autoresearch/scorer.py``.
Rules: interface specification Sec. 1.3 (mounts), 3.4 (records), 4 and 4.1 (states and the
scorer contract), 9 (R-READ) and Sec. 3.4's R-VIEW; the design page is ``docs/design/scorer.qmd``.

* :func:`score_trial` scores one finished trial's saved ``out/`` under one evaluator version
  and writes ``scores/<version>.json``; calling it again with another version re-scores the
  same outputs without running the trial.
* :func:`create_run` creates a run of any kind (``T-``, ``H-`` or ``L-`` id): its record and its folder.
* :func:`agent_view` is the one place that says which runs' score records may reach an agent.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tarfile
from pathlib import Path, PurePosixPath

from pydantic import ValidationError

from autoresearch import scorer
from autoresearch.agent import CONTAINER_LIMITS, lab_name
from autoresearch.git_fetch import lab_git
from autoresearch.records import RunRecord, next_state_id, write_state_json
from autoresearch.trial import (
    _ABS_PATH,
    _ID,
    HOST_PATH,
    RUN_PREFIX,
    _check,
    check_wall_flags,
    override_arg,
    podman_env,
    utc_now,
    write_durable,
    write_inputs,
)

_VERSION = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9._+-]{0,127}"
)  # an evaluator version names a file
_EVALUATOR = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./-]*\.py")
# Visible kinds (spec Sec. 3.4): the only ones whose score records R-VIEW shows; ``T-`` ids.
VISIBLE_KINDS = {
    "agent", "noise", "baseline", "review_test", "skeptic_rerun", "boundary_test",
}  # fmt: skip
LOG_TAIL = 400  # bytes of the end of the scorer's own output kept in a failed record
RM_TIMEOUT_S = 30  # the kill of a timed-out scorer container may not hang its caller (the fixed issue scoring_can_block_serve)


def score_trial(
    trial_dir: Path,
    scores_dir: Path,
    *,
    eval_src: Path,
    evaluator: str,
    version: str,
    case_set: str | None = None,
    refs_src: Path | None = None,
    lab: str,
    podman_scratch: Path,
    flags: list[str],
    timeout_s: float,
    attempts: int = 2,
    keep_dir: Path | None = None,
    keep_room: int = 0,
) -> dict:
    """Score a finished trial's saved outputs in the scorer container and write the score record.

    The container (spec Sec. 1.3, "Scorer") is the trial's own image with the template's
    Python, started on this node with ``flags`` (``containers.scorer_flags``: must hold
    ``--network=none``), :data:`autoresearch.agent.CONTAINER_LIMITS` (seccomp profile,
    podman-hpc's hook off, read-only image, bounded ``/tmp``, memory and process limits),
    no capabilities and no new privileges. It mounts ``<trial>/out`` read-only as ``/in``,
    copies of the evaluator (``/eval``) and, for hidden kinds, of the references (``/refs``)
    read-only, and an empty ``/result``, the only writable path. The request travels on
    standard input. One scorer runs at a time: a file lock in the trials folder queues
    callers. ``--replace`` removes a container of the same name left by a crashed ``serve``
    or a kill that came before the container existed (measured on Perlmutter: without it,
    ``run`` fails at once with "name already in use", so every attempt would fail). The
    scorer is killed by container name after ``timeout_s``. A run that crashes,
    times out, exits non-zero or leaves anything but one valid ``result.json`` is tried
    again up to ``attempts`` times (spec Sec. 4: "twice"), then recorded ``failed``.

    Parameters
    ----------
    trial_dir : pathlib.Path
        ``trials/<id>/``, holding ``inputs.json`` and ``out/``. Its ``score/`` folder is made
        and removed here; for a hidden kind its ``cases/`` folder is removed once scored.
    scores_dir : pathlib.Path
        ``state/runs/<id>/scores/``; made if absent.
    eval_src : pathlib.Path
        Folder copied to ``/eval``: the working evaluator at its pinned commit, or the
        private evaluator for a hidden kind. The caller exports it from git.
    evaluator : str
        Path of the evaluator file below ``eval_src`` (``project.working_evaluator.path``).
    version : str
        Evaluator version (the commit, plus the private commit for hidden kinds); the file
        written is ``<version>.json`` and the result must echo it.
    case_set : str or None
        Case-set label stored in the record.
    refs_src : pathlib.Path or None
        Folder copied to ``/refs``; hidden kinds only.
    lab : str
        Lab instance id; the container is ``<lab>--scorer-<trial id>`` (:func:`autoresearch.agent.lab_name`).
    podman_scratch : pathlib.Path
        Folder that is ``HOME`` and ``SCRATCH`` of every podman-hpc call.
    flags : list of str
        ``containers.scorer_flags`` of the site file.
    timeout_s : float
        ``evaluation.scorer_timeout_minutes`` in seconds.
    attempts : int
        Runs allowed before the record is ``failed``.
    keep_dir : pathlib.Path or None
        For a hidden run (spec Sec. 5.5.7, item 7): where to keep a copy of the files the record lists, ``state/outputs/<H-id>/`` (it
        becomes a folder like a trial's: ``inputs.json`` and ``out/``, so a later scoring stages it as the run's own). Made
        whole or not at all, and only if a score record ``ok`` is written; see :func:`keep_outputs`.
    keep_room : int
        Bytes the copy may use: what ``evaluation.keep_hidden_outputs_gib`` has left, and at most the template's ``outputs.max_bytes``.

    Returns
    -------
    dict
        The score record of spec Sec. 3.4: ``trial``, ``evaluator_version``, ``case_set``,
        ``status`` (``ok``, ``invalid`` or ``failed``), ``invalid_reason``, ``failure``
        (``scorer_error`` or ``None``), ``detail`` (for ``failed``: why and the end of the scorer's
        output, printable ASCII),
        ``cases``, ``checks``, ``outputs`` (SHA-256 of each output file) and ``scored_at``.
        The file is rewritten only if the result differs from the one already stored for this
        version, so scoring the same outputs again changes nothing, and a ``failed`` result
        never replaces a stored ``ok`` or ``invalid`` one.

    Raises
    ------
    ValueError
        If an argument is not plain, ``flags`` weaken the wall, or ``outputs.format`` is not
        one the scorer reads (Phase 1: ``npy``; ``safetensors`` and ``hdf5`` are refused here,
        before anything runs).
    FileNotFoundError
        If the trial, its ``out/`` or the evaluator file is missing.
    """
    trial_id, spec = trial_dir.name, json.loads((trial_dir / "inputs.json").read_text())
    _check(_ID, trial_id, "trial id")
    _check(_VERSION, version, "evaluator version")
    _check(_EVALUATOR, evaluator, "evaluator path")
    for path in (
        trial_dir,
        eval_src,
        podman_scratch,
        *([refs_src] if refs_src else []),
    ):
        _check(_ABS_PATH, str(path), "path")  # a ":" or "," would misparse in -v
    if ".." in evaluator.split("/") or not (eval_src / evaluator).is_file():
        raise FileNotFoundError(f"no evaluator file {evaluator!r} below {eval_src}")
    check_wall_flags(flags, "scorer")
    if spec["outputs"].get("format") not in scorer.PARSERS:
        raise ValueError(
            f"outputs.format {spec['outputs'].get('format')!r} is not supported; "
            f"Phase 1 reads {sorted(scorer.PARSERS)} only"
        )
    if not stat.S_ISDIR(os.lstat(trial_dir / "out").st_mode):
        raise FileNotFoundError(f"{trial_dir}/out is not a folder")
    if timeout_s <= 0 or attempts < 1:
        raise ValueError("need timeout_s > 0 and attempts >= 1")

    score, name = trial_dir / "score", lab_name(lab, f"scorer-{trial_id}")
    podman, env = (
        shutil.which("podman-hpc", path=HOST_PATH) or "podman-hpc",
        podman_env(podman_scratch),
    )
    request = json.dumps({
        "trial_id": trial_id, "trial": spec, "evaluator": evaluator, "version": version,
        "case_set": case_set,
    })  # fmt: skip
    with (trial_dir.parent / ".scorer.lock").open("a") as lock:  # one scorer at a time
        fcntl.flock(lock, fcntl.LOCK_EX)
        shutil.rmtree(score, ignore_errors=True)  # whatever a crash left
        score.mkdir(mode=0o700)
        try:
            shutil.copytree(
                eval_src, score / "eval", symlinks=True
            )  # a link is copied as a link, never followed to the host file it names
            mounts = [
                (trial_dir / "out", scorer.IN, ":ro"),
                (score / "eval", scorer.EVAL, ":ro"),
            ]
            if refs_src is not None:
                shutil.copytree(refs_src, score / "refs")
                mounts.append((score / "refs", scorer.REFS, ":ro"))
            mounts += [
                (score / "result", scorer.RESULT, ""),
                (Path(scorer.__file__).resolve(), scorer.SCORER, ":ro"),
            ]
            command = [
                podman, "run", "--rm", "--replace", "--interactive", "--name", name, *flags,
                "--cap-drop=all", "--security-opt=no-new-privileges", *CONTAINER_LIMITS, "-e", "HOME=/tmp",
                *(arg for src, dst, mode in mounts for arg in ("-v", f"{src}:{dst}{mode}")),
                spec["image"], spec["entry"][0], "-I", "-B", scorer.SCORER,
            ]  # fmt: skip
            result, failure = None, ""
            for _ in range(attempts):
                shutil.rmtree(score / "result", ignore_errors=True)
                (score / "result").mkdir(mode=0o700)
                try:
                    with (score / "scorer.log").open("wb") as log:
                        done = subprocess.run(  # noqa: S603  (validated values, no shell)
                            command, input=request.encode(), env=env, stdout=log,
                            stderr=subprocess.STDOUT, timeout=timeout_s, check=False,
                        )  # fmt: skip
                    if done.returncode != 0:
                        raise RuntimeError(
                            f"the scorer exited with code {done.returncode}"
                        )
                    result = scorer.validate_result(
                        score / "result", trial_id, version, case_set
                    )
                    break
                except subprocess.TimeoutExpired:
                    # The client is killed, the container is not (measured for srun, trial.py).
                    subprocess.run(  # noqa: S603  (a hung podman-hpc raises TimeoutExpired: the caller's child ends, a lab_io fault)
                        [podman, "rm", "--force", "--time=0", name],
                        env=env,
                        capture_output=True,
                        timeout=RM_TIMEOUT_S,
                    )
                    failure = f"the scorer ran longer than {timeout_s} s"
                except (ValueError, RuntimeError, OSError) as error:
                    failure = scorer.printable(error)
            if result is None:
                # The end of the scorer's own output holds the exception's last line.
                tail = (score / "scorer.log").read_bytes()[-LOG_TAIL:]
                failure = f"{failure}; ...{scorer.printable(tail.decode('ascii', 'replace'), LOG_TAIL)}"
        finally:
            shutil.rmtree(score, ignore_errors=True)
    record = {
        "trial": trial_id, "evaluator_version": version, "case_set": case_set,
        "status": "failed", "invalid_reason": None, "failure": "scorer_error",
        "detail": failure, "cases": {}, "checks": {}, "outputs": {},
    }  # fmt: skip
    if result is not None:
        record.update(result, failure=None, detail=None)
    path = scores_dir / f"{version}.json"
    if path.exists():
        stored = json.loads(path.read_text())
        if record["status"] == "failed":
            return record  # a failure never replaces a stored result
        if {k: v for k, v in stored.items() if k != "scored_at"} == record:
            return stored  # same outputs, same evaluator, same result: change nothing
    if record["status"] != "failed":
        for copy in (
            "cases",
            "methods",
        ):  # spec Sec. 4.1: removed after scoring (``methods/`` of a planted run)
            shutil.rmtree(trial_dir / copy, ignore_errors=True)
    scores_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    record["scored_at"] = utc_now()
    write_durable(path, json.dumps(record, indent=2, sort_keys=True) + "\n")
    if keep_dir is not None and record["status"] == "ok":
        keep_outputs(
            trial_dir, record, keep_dir, min(keep_room, spec["outputs"]["max_bytes"])
        )
    return record


def keep_outputs(trial_dir: Path, record: dict, dest: Path, room: int) -> bool:
    """Copy the output files of a scored hidden run, and its ``inputs.json``, to ``dest`` (spec Sec. 5.5.7, item 7); return whether they were kept.

    Each file the score record lists (``record["outputs"]``, the files the scorer read) is opened by
    :func:`autoresearch.scorer.open_regular` (R-READ: no link, no FIFO, one name, bounded size), copied in chunks, and its SHA-256
    compared with the record's, so the copy is what was scored. The folder is made beside ``dest`` and renamed, so ``dest`` is
    whole or absent. Nothing is kept, and nothing says why, if the files together exceed ``room``, one has changed since it was
    scored, or the file system fails: the run is then listed as "not kept" on the owner's page.

    Parameters
    ----------
    trial_dir : pathlib.Path
        ``trials/<id>/``, holding ``inputs.json`` and ``out/``.
    record : dict
        The ``ok`` score record.
    dest : pathlib.Path
        ``state/outputs/<id>``; left alone if it exists.
    room : int
        Bytes allowed in all.
    """
    if dest.exists() or room <= 0:
        return dest.exists()
    partial, used = dest.with_name(f"{dest.name}.tmp"), 0
    shutil.rmtree(partial, ignore_errors=True)
    try:
        for name, digest in sorted(record["outputs"].items()):
            target = partial / "out" / name
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            seen = hashlib.sha256()
            with os.fdopen(scorer.open_regular(trial_dir / "out", name.split("/"), room - used), "rb") as src, target.open("xb") as copy:  # fmt: skip
                while chunk := src.read(1 << 20):
                    used += len(chunk)
                    if used > room:
                        raise ValueError(f"the outputs hold more than {room} bytes")
                    seen.update(chunk)
                    copy.write(chunk)
                copy.flush()
                os.fsync(copy.fileno())
            if seen.hexdigest() != digest:
                raise ValueError(f"{name} changed after it was scored")
        shutil.copy2(trial_dir / "inputs.json", partial / "inputs.json")
        partial.rename(dest)
        return True
    except (ValueError, OSError):
        shutil.rmtree(partial, ignore_errors=True)
        return False


def patch_files(patch: Path, cwd: Path, scope: str | None = None) -> list[str]:
    """Return the files a unified diff changes, as git itself reads them; refuse anything but a plain edit of text files.

    Names come from ``git apply --numstat -z`` and modes from ``--summary``, so no pattern of mine can read the diff differently from git.
    Refused (``ValueError``; a diff that git cannot read, such as an empty one, is a ``RuntimeError`` from git): a rename, a copy, a mode change, a created or deleted file of a mode other than 100644 or 100755
    (git lists none for a file made with the default mode; no link passes), a binary change, a name with ``..`` or a leading ``/``, and a name outside ``scope``.

    Parameters
    ----------
    patch : pathlib.Path
        The diff file.
    cwd : pathlib.Path
        A folder in which ``git apply`` runs. It may lie inside a git work tree: :func:`~autoresearch.git_fetch.lab_git` sets
        ``GIT_CEILING_DIRECTORIES``, so git never sees that work tree (it would skip the paths outside the current folder).
    scope : str, optional
        The one file, or the folder, relative to the repository root, that the diff may change.

    Returns
    -------
    list of str
        The changed paths, relative to the repository root.
    """
    entries = lab_git(cwd, "apply", "--numstat", "-z", "--", str(patch)).split(
        "\0"
    )  # "<added>\t<deleted>\t<path>"; "-" counts for a binary file
    names = [
        e.split("\t", 2)[2] for e in entries if e and re.fullmatch(r"\d+\t\d+\t.+", e)
    ]
    plain = all(re.fullmatch(r"\d+\t\d+\t.+", e) for e in entries if e) and all(
        re.fullmatch(r" (create|delete) (mode 100(644|755) |(?!mode ))\S.*", line)
        for line in lab_git(cwd, "apply", "--summary", "--", str(patch)).splitlines()
    )  # a rename lists "\t\t" and two names, so only a plain edit passes both
    if not names or not plain:
        raise ValueError(
            "a patch is a plain unified diff of text files: no rename, copy, mode change, binary file or link"
        )
    for name in names:
        if (
            ".." in PurePosixPath(name).parts
            or name.startswith("/")
            or (
                scope is not None and name != scope and not name.startswith(scope + "/")
            )
        ):
            raise ValueError(f"a patch may change only {scope}, not {name}")
    return names


def stage_evaluator(
    repo: Path,
    commit: str,
    dest: Path,
    private: tuple[Path, str, *tuple[str, ...]] | None = None,
    patch: tuple[Path, str] | None = None,
) -> Path:
    """Export ``commit`` of the lab's clone to ``dest`` (once): the folder :func:`score_trial` takes as ``eval_src``.

    Spec Sec. 1.3, Scorer: "copy of the working evaluator at its pinned commit (``git archive``
    from the lab clone)". ``dest`` is made whole or not at all (extracted beside it, then renamed),
    and an existing ``dest`` is left alone: a commit's tree never changes. Partial folders and
    archives of this commit (``<commit>.tmp.*``) that a killed child left beside ``dest`` are
    removed first; one scorer runs at a time, so none of them is in use.

    Parameters
    ----------
    repo : pathlib.Path
        The lab's own clone (``project/``), never an agent's.
    commit : str
        Forty hexadecimal digits (``project.working_evaluator.commit``).
    dest : pathlib.Path
        Folder to make, for example ``<scratch>/evaluator/<commit>``.
    private : tuple of (pathlib.Path, str, str, ...), optional
        The private repository, its commit and the other folders of it to extract (the case set's ``refs/``, which the caller
        then names as ``refs_src`` below ``dest``), for a hidden kind: its ``evaluator/`` folder and those folders are
        extracted, over the export of ``commit`` (so the private evaluator finds the public package it imports),
        all as of the private commit, so the version name says what is scored with.
    patch : tuple of (pathlib.Path, str), optional
        A unified diff (a fault report's, ``state/patches/<sha256>.diff``) and the one file or folder it may change (``WorkingEvaluator.scope``), applied with ``git apply`` to the export of ``commit``
        *before* the private overlay, so on a hidden run the parts of the patch in files the overlay replaces are undone (spec
        Sec. 5.5.7, item 5: export, patch, overlay, in this order). The caller names ``dest`` by the commit, the patch's hash and
        the private commit, so a patched copy never takes the place of the unpatched one. It is read by :func:`patch_files` (a plain text
        edit inside the scope), applied with symbolic links switched off and with every other path skipped, and the tree is refused after it if
        any entry is not a regular file or a folder.

    Returns
    -------
    pathlib.Path
        ``dest``.

    Raises
    ------
    ValueError
        If ``commit`` is not a full hash, or ``patch`` is not a plain edit of text files inside ``scope``.
    RuntimeError
        If git cannot archive it or cannot apply ``patch``, or the patched tree holds anything but regular files and folders.
    """
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError(f"{commit!r} is not a full commit hash")
    if dest.is_dir():
        return dest
    for stale in dest.parent.glob(
        f"{dest.name}.tmp.*"
    ):  # what a child killed in the middle left: the lab's own folders and archive, never agent-written
        shutil.rmtree(stale) if stale.is_dir() else stale.unlink()
    partial = dest.with_name(f"{dest.name}.tmp.{os.getpid()}")
    partial.mkdir(mode=0o700, parents=True)
    archive = partial.with_suffix(".tar")
    try:
        for source, rev, paths in (
            (repo, commit, []),
            *(
                [(private[0], private[1], ["evaluator", *private[2:]])]
                if private
                else []
            ),
        ):
            lab_git(
                source, "archive", "--format=tar", f"--output={archive}", rev, *paths
            )
            with tarfile.open(archive) as tar:
                tar.extractall(
                    partial, filter="data"
                )  # the lab's own commit; the "data" filter refuses links out of the folder
            archive.unlink()
            if patch is not None and source == repo:
                diff, scope = patch
                patch_files(diff, partial, scope)
                lab_git(partial, "-c", "core.symlinks=false", "apply", f"--include={scope}", f"--include={scope}/*", "--exclude=*", "--", str(diff))  # fmt: skip
                for entry in partial.rglob(
                    "*"
                ):  # a link or device left by the patch would be followed by the scorer (the "data" filter covered only the archive)
                    if not (
                        stat.S_ISREG(mode := entry.lstat().st_mode)
                        or stat.S_ISDIR(mode)
                    ):
                        raise RuntimeError(f"the patched tree holds {entry.relative_to(partial)}, which is not a regular file or a folder")  # fmt: skip
    except (
        BaseException
    ):  # a patch that does not apply, or git that fails: no partial folder stays
        shutil.rmtree(partial, ignore_errors=True)
        archive.unlink(missing_ok=True)
        raise
    partial.rename(dest)
    return dest


def create_run(
    state_dir: Path,
    trials_dir: Path,
    kind: str,
    *,
    record: dict,
    src: Path | dict[str, Path] | None = None,
    **inputs: object,
) -> str:
    """Create the next run of any kind: its run record, its trial folder and the copies it needs.

    The one place a run comes into being, for an agent's trial (``submit_trial``) and for every
    lab-launched kind alike (spec Sec. 3.4, 1.3 and 4.1). The id comes from the kind's own
    sequence (``T-`` for visible kinds, ``H-`` for ``full_eval`` and ``locked_test``, ``L-``
    for ``planted``; one more than the largest existing, never reused). The run record
    ``state/runs/<id>/run.json`` is validated as :class:`autoresearch.records.RunRecord` and
    written once; ``trials/<id>/`` with ``inputs.json`` and ``out/`` is made through
    :func:`autoresearch.trial.write_inputs` (a lab-launched run, with no ``overridable``, may
    override any key but the seed, the step count and ``hydra.run.dir``); ``src`` is copied
    to ``cases/`` (hidden case inputs, never references) or, for ``planted``, to ``methods/``
    (a ``planted`` run takes both, as ``{"cases": ..., "methods": ...}`` and optionally ``"omit"``, the names of the
    top-level entries of the ``cases`` folder that are left out: the other cases' inputs), where :func:`autoresearch.trial.step_command` mounts them at ``/cases`` or ``/private``.

    Not done here: gates, budgets, the batch's job script and its submission
    (:mod:`autoresearch.submission`), and scoring.

    Parameters
    ----------
    state_dir : pathlib.Path
        ``private/<lab>/state/``; the run record goes to ``runs/<id>/`` below it. Never
        mounted into any container.
    trials_dir : pathlib.Path
        ``<scratch>/labs/<lab>/trials/``.
    kind : str
        A ``kind`` of :class:`~autoresearch.records.RunRecord`.
    record : dict
        The other fields of the run record: ``batch``, ``lab``, ``site``, ``problem``,
        ``approach``, ``student``, ``commit``, ``branch``, ``pending_capabilities``,
        ``evaluator``, ``config_commits``, ``data_sha256``, ``reserved_node_hours``,
        ``observed_s``, ``review_required`` and ``retry_of``. ``template``, ``overrides`` (as ``key=value``
        strings), ``seed``, ``steps`` and ``submitted_at`` come from ``inputs`` and the clock.
    src : pathlib.Path or dict or None
        Folder copied to ``cases/`` or ``methods/``, or for a ``planted`` run a dict
        ``{"cases": folder, "methods": folder}`` (both keys, and optionally ``"omit"``: a list of top-level
        names below the ``cases`` folder not to copy); only for a hidden kind, and links
        inside it are copied as links, so give a plain folder.
    **inputs
        The keyword arguments of :func:`autoresearch.trial.write_inputs` after ``trials_dir``
        and ``trial_id`` (``template``, ``image``, ``entry``, ``seed_key``, ``seed``,
        ``steps_key``, ``steps``, ``outputs``, ``overrides``, ``overridable``, ``workdir``).
        ``outputs`` gains ``max_bytes`` (the scorer's default if the template has none),
        ``max_entries`` and ``max_depth`` (the scorer's limits) before ``write_inputs`` sees it.

    Returns
    -------
    str
        The new id, e.g. ``T-000001`` or ``H-000001``.

    Raises
    ------
    ValueError
        If the record or ``write_inputs`` refuses a field, ``src`` is given for a kind
        that takes none, or a dict ``src`` is not ``cases`` and ``methods`` of a ``planted`` run. Nothing is left behind.
    """
    prefix, runs = RUN_PREFIX.get(kind, "T"), state_dir / "runs"
    if src is not None and kind not in RUN_PREFIX:
        raise ValueError(f"only a hidden kind takes a source folder, not {kind!r}")
    if isinstance(src, dict) and (
        kind != "planted" or set(src) - {"omit"} != {"cases", "methods"}
    ):
        raise ValueError(
            f"a source of {sorted(src)} is only for a planted run, with cases and methods"
        )
    omit = set(src.get("omit", ())) if isinstance(src, dict) else set()
    folders = {k: v for k, v in src.items() if k != "omit"} if isinstance(src, dict) else {} if src is None else {"methods" if kind == "planted" else "cases": src}  # fmt: skip
    runs.mkdir(mode=0o700, parents=True, exist_ok=True)
    run_id = next_state_id(prefix, (p.name for p in runs.iterdir()))
    derived = {
        "template": inputs["template"], "seed": inputs["seed"], "steps": inputs["steps"],
        "overrides": [override_arg(k, v) for k, v in inputs["overrides"].items()],
        "submitted_at": utc_now(),
    }  # fmt: skip
    try:
        run = RunRecord.model_validate(
            {"trial": run_id, "kind": kind, **derived, **record}
        )
    except (
        ValidationError
    ) as error:  # one reading: a bad field is the caller's ValueError
        raise ValueError(str(error)) from error
    if isinstance(inputs.get("outputs"), dict):  # else write_inputs refuses it below
        # The limits that stop a running trial: the template's ``max_bytes`` (else the spec's
        # default), and the scorer's own listing limits, which it will enforce on ``out/`` too.
        inputs["outputs"] = {
            "max_bytes": scorer.DEFAULT_MAX_BYTES, **inputs["outputs"],
            "max_entries": scorer.MAX_ENTRIES, "max_depth": scorer.MAX_DEPTH,
        }  # fmt: skip
    run_dir = runs / run_id
    run_dir.mkdir(mode=0o700)  # an id is never reused: this fails if it exists
    trial_dir = None
    try:
        trial_dir = write_inputs(
            trials_dir, run_id, **inputs
        )  # fails if the folder exists
        for folder, path in folders.items():
            top = (
                omit if folder == "cases" else set()
            )  # the other cases' entries, at the top of the folder only
            shutil.copytree(path, trial_dir / folder, symlinks=True, ignore=lambda here, names, path=path, top=top: top.intersection(names) if Path(here) == path else ())  # fmt: skip
        write_state_json(run_dir / "run.json", run)
    except BaseException:
        shutil.rmtree(run_dir, ignore_errors=True)
        if trial_dir is not None:  # never a folder this call did not make
            shutil.rmtree(trial_dir, ignore_errors=True)
        raise
    return run_id


def agent_view(kind: str, record: dict) -> dict | None:
    """Return the part of a run's score record an agent may see, or ``None``.

    Ref: interface specification Sec. 3.4, R-VIEW. Runs of the visible server show their
    whole record (scores per case included). A ``full_eval``, ``locked_test`` or ``planted``
    run shows nothing: agents see only a candidate's verdict and rounded overall score, which
    come from the candidate record (a later package), never from a run's score record, so no
    function here releases a hidden run's number. Every tool, notebook writer and message
    that passes a score record toward an agent must call this first.

    Parameters
    ----------
    kind : str
        The run's ``kind`` from its run record.
    record : dict
        The score record returned by :func:`score_trial`.

    Returns
    -------
    dict or None
        ``record`` for a visible kind of :data:`VISIBLE_KINDS` whose record names a ``T-``
        run; ``None`` otherwise (a hidden kind, an unknown or misspelt kind, another id).
    """
    # Fail closed: a hidden kind, an unknown kind or an id that is not a visible run's shows nothing.
    return (
        record if kind in VISIBLE_KINDS and record["trial"].startswith("T-") else None
    )
