"""``autoresearch self-check``: the lab's self-check of the setup checklist, step A5 (WP12).

The checklist says the lab "repeats the attack tests from Phase 0b ... Each must be blocked",
and that the installed software is the pinned version. This command runs the checks that can
be made without agents, then the attack tests, and exits 0 only if every one passed. It never
reports success for a check that is not built: the attack tests (proofs S6, S11, S18 and S19,
package 9g) are the tests marked ``selfcheck``; while none exists the command says so and
exits 1. The design is ``docs/design/backup.qmd``, Section 8.
"""

from __future__ import annotations

import datetime as dt
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import get_args

import yaml
from pydantic import BaseModel, ValidationError

from autoresearch.agent import check_private
from autoresearch.backup import list_backups, read_backup
from autoresearch.lab_manager import (
    PUBLIC_REPO,
    LabYaml,
    SiteYaml,
    check_scoring_commits,
    load_config,
)
from autoresearch.submission import (
    HiddenInputError,
    PlantedMethod,
    Settings,
    read_case_set,
    read_planted_methods,
)

# The same smoke test as scripts/install_the_lab_api.sh: the patched executor is the one installed.
_PATCHED = "from the_lab.executors.slurm import SlurmExecutor as S; assert hasattr(S, 'abandon_submission') and hasattr(S, 'find_job')"
_NO_TESTS_COLLECTED = 5  # pytest's exit code when ``-m selfcheck`` selects nothing
MAX_NAMED = 10  # failed attack tests named in the report; the rest are counted in pytest's summary line


def models_of(annotation: object) -> tuple[type[BaseModel], ...]:
    """Return the pydantic models a field's type names (``list[M]``, ``M | None`` and ``dict[str, M]`` all give ``(M,)``)."""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return (annotation,)
    return tuple(m for arg in get_args(annotation) for m in models_of(arg))


def safe_loc(models: tuple[type[BaseModel], ...], loc: tuple[int | str, ...]) -> str:
    """Return a validation error's location with every word of the file replaced: a name stays only if a model on the path declares it.

    An integer (a list index) stays. A field name declared by one of ``models`` stays, and the models become those its type names;
    any other string, a key of a mapping (``overrides.<key>``, an unknown key) or a name of a union member, is ``<key>``.
    """
    parts = []
    for part in loc:
        field = next((m.model_fields[part] for m in models if part in m.model_fields), None) if isinstance(part, str) else None  # fmt: skip
        if field is not None:
            models = models_of(field.annotation)
        parts.append(
            str(part) if isinstance(part, int) or field is not None else "<key>"
        )
    return ".".join(parts)


def self_check(
    private: Path,
    tests: Path = PUBLIC_REPO / "tests",
    max_backup_age_hours: float = 36.0,
) -> bool:
    """Run the self-check of a lab, print one line per check and return whether all passed.

    The checks, in order:

    1. ``lab.yaml`` and the site file load and name each other consistently
       (:func:`autoresearch.lab_manager.load_config`).
    2. Every file in ``<private>/secrets/`` and the Claude token is a regular file of the owner
       with mode 600, not a link (:func:`autoresearch.agent.check_private`).
    3. The Python named by ``paths.the_lab_python`` imports the patched the_lab.api.
    4. The newest nightly backup is at most ``max_backup_age_hours`` old (a night and a margin)
       and every file of it matches its manifest, so ``restore`` would work.
    5. From ``lab.phase`` 2, the lab's own hidden inputs, read by the functions the lab reads them with: the settings validate
       (:class:`autoresearch.submission.Settings`), the case set ``project.case_set`` is complete
       (:func:`autoresearch.submission.read_case_set`, as ``nominate_candidate`` reads it), and ``methods/planted.yaml`` loads, holds
       at least one method and names only cases of that set (:func:`autoresearch.submission.read_planted_methods`, as the planted runs
       read it); an absent file is a ``NOTE`` ("no planted methods"), which does not fail the check, but a present file that is empty
       or bad fails. The commit the lab scores with (``project.working_evaluator.commit``) is in the lab's project clone
       (:func:`autoresearch.lab_manager.check_scoring_commits`, which here only checks; ``serve`` fetches it at the start). If ``github`` is set, each token file it names exists and is private (:func:`autoresearch.agent.check_private`).
       The files' contents are never printed, only their counts.
    6. The attack tests: ``pytest -m selfcheck`` over ``tests``, with the lab's path in
       ``AUTORESEARCH_PRIVATE``. None selected, or any skipped or expected to fail, counts as
       not passed.

    Parameters
    ----------
    private : pathlib.Path
        ``<pa>/private/<lab>``.
    tests : pathlib.Path
        The folder pytest searches for tests marked ``selfcheck``.
    max_backup_age_hours : float
        Newest backup older than this fails the check.

    Returns
    -------
    bool
        ``True`` only if every check passed.
    """
    results: list[tuple[str, str, str]] = []

    def step(
        name: str,
        check: Callable[[], str | tuple[str, str]],
        file: str | None = None,
        models: tuple[type[BaseModel], ...] = (),
    ) -> None:
        """Run ``check``; it returns its detail, or ``(status, detail)`` for a status other than PASS (``NOTE`` does not fail the check).

        A check that reads a file of the lab's own (``file``) never prints the error's text, which can echo the file (a pydantic error
        holds its input, a YAML error a line of it): only the error's type and the file, and what holds no content: for a pydantic error each
        error's location and type (:func:`safe_loc` against ``models``, the models the file is read into), for a YAML error the line number,
        for a :class:`HiddenInputError` its ``kind``.
        """
        try:
            done = check()
            results.append(
                ("PASS", name, done)
                if isinstance(done, str)
                else (done[0], name, done[1])
            )
        except Exception as error:
            detail, extra = f"{type(error).__name__}: {error}", ""
            if file is not None:
                if isinstance(error, ValidationError):
                    extra = "; ".join(f"{safe_loc(models, e['loc'])} {e['type']}" for e in error.errors())  # fmt: skip
                elif isinstance(error, yaml.YAMLError) and getattr(
                    error, "problem_mark", None
                ):
                    extra = f"line {error.problem_mark.line + 1}"
                elif isinstance(error, HiddenInputError):
                    extra = error.kind
                detail = f"{type(error).__name__} in {file}" + (
                    f" ({extra})" if extra else ""
                )
            results.append(("FAIL", name, detail))

    holder: list = []
    step(
        "configuration loads",
        lambda: holder.extend(load_config(private)) or str(private / "lab.yaml"),
        "lab.yaml or the site file",
        (LabYaml, SiteYaml),
    )
    if holder:
        lab = holder[0]
        secrets = [
            *((p, private) for p in sorted((private / "secrets").glob("*"))),
            (private.parent / "secrets" / "claude_token", private.parent),
        ]  # each file with the folder it is private under: no link between the two
        step(
            "secret files are private",
            lambda: (
                f"{len([check_private(p, root=r) for p, r in secrets])} files, mode 600"
            ),
        )

        def the_lab() -> str:
            subprocess.run(  # noqa: S603
                [str(lab.paths.the_lab_python), "-I", "-c", _PATCHED],
                check=True,
                capture_output=True,
                text=True,
                timeout=120,
            )
            return f"{lab.paths.the_lab_python} imports the patched the_lab.api"

        step("the_lab.api is the patched copy", the_lab)

        def newest_backup() -> str:
            dates = list_backups(
                check_private(lab.paths.backup_dir, folder=True, private_parent=True)
            )  # the folder is expected on CFS, outside the private repository: its parent must be the owner's alone to write
            if not dates:
                raise FileNotFoundError(
                    f"no complete backup in {lab.paths.backup_dir} yet; serve writes one after backup.time"
                )
            manifest = read_backup(
                lab.paths.backup_dir / dates[-1]
            )  # verifies every file
            age = (
                dt.datetime.now(dt.UTC) - dt.datetime.fromisoformat(manifest.created_at)
            ).total_seconds() / 3600
            if age > max_backup_age_hours:
                raise RuntimeError(
                    f"the newest backup, {dates[-1]}, is {age:.0f} hours old (limit {max_backup_age_hours:.0f})"
                )
            return f"{dates[-1]}: {len(manifest.files)} files verified, {age:.1f} hours old"

        step("the newest backup is recent and verifies", newest_backup)
        if lab.lab.get("phase", 1) >= 2:
            settings: list[Settings] = []
            step(
                "the settings of phase 2 validate",
                lambda: (
                    settings.append(
                        Settings.model_validate(
                            yaml.safe_load((private / "lab.yaml").read_text())
                        )
                    )
                    or "lab.yaml"
                ),
                "lab.yaml",
                (Settings,),
            )
            if settings:
                case_set = settings[0].project.case_set
                step(
                    "the scoring commits are in the lab's clone",
                    lambda: (
                        check_scoring_commits(
                            lab.paths.scratch / "project", settings[0], fetch=False
                        )
                        or "project.working_evaluator.commit is in the clone"
                    ),
                )
                step(
                    "the hidden case set is complete",
                    lambda: (
                        f"{len(read_case_set(private / 'hidden' / case_set))} cases"
                    ),
                    f"hidden/{case_set}",
                )

                def planted() -> str | tuple[str, str]:
                    if not (private / "methods" / "planted.yaml").exists():
                        return (
                            "NOTE",
                            "no planted methods: the checkers are not tested by planted runs",
                        )
                    if not (methods := read_planted_methods(private, case_set)):
                        raise HiddenInputError("methods/planted.yaml holds no method")
                    return f"{len(methods)} methods, each on a case of the set"

                step(
                    "the planted methods load on the case set",
                    planted,
                    "methods/planted.yaml",
                    (PlantedMethod,),
                )
                if github := settings[0].github:
                    step(
                        "the GitHub token files are private",
                        lambda: (
                            f"{len([check_private(private / n, root=private) for n in (github.token_file, github.merge_token_file) if n])} files, mode 600"
                        ),
                    )
    # Only the files that hold attack tests: a module of other tests skipped at import (no torch, no the_lab.api
    # in this Python) is reported as skipped before the marker selects, and would fail the check for nothing.
    files = sorted(
        str(f) for f in tests.rglob("test_*.py") if "selfcheck" in f.read_text()
    )
    attack = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "pytest", "-m", "selfcheck", "-q", "--no-header", "-rfE", "-p", "no:cacheprovider", *(files or [str(tests)])],
        capture_output=True, text=True, cwd=tests, env={**os.environ, "AUTORESEARCH_PRIVATE": str(private)},
    )  # fmt: skip
    output = attack.stdout.strip().splitlines() or [""]
    # Only the test ids of the ``-rfE`` lines after "short test summary info" are reported, never their " - reason": an
    # assertion text can hold content of the private lab, and the report is pasted into public places.
    after = output[
        next(
            (i for i, line in enumerate(output) if "short test summary info" in line),
            len(output),
        ) :
    ]
    named = [
        line.split(" - ", 1)[0]
        for line in after
        if line.startswith(("FAILED ", "ERROR "))
    ]
    summary = output[-1]
    if attack.returncode == _NO_TESTS_COLLECTED:
        results.append(
            (
                "MISSING",
                "attack tests (proofs S6, S11, S18, S19)",
                "no test is marked 'selfcheck' yet; package 9g builds them",
            )
        )
    else:
        # pytest exits 0 also when the selected tests were skipped or failed as expected, and
        # those blocked nothing; only tests that ran and passed count.
        ran = attack.returncode == 0 and not any(
            word in summary for word in ("skipped", "xfailed", "xpassed")
        )
        results.append(
            (
                "PASS" if ran else "FAIL",
                "attack tests (proofs S6, S11, S18, S19)",
                "\n".join([summary, *named[:MAX_NAMED]]),
            )
        )
    for status, name, detail in results:
        print(f"{status:7} {name}: {detail}")
    passed = all(status in ("PASS", "NOTE") for status, _, _ in results)
    print("self-check passed" if passed else "self-check NOT passed")
    return passed
