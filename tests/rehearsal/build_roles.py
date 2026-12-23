"""Build the role files of the dress rehearsal from ``agent.py`` and ``scenarios/*.json`` (plan Section 3.2).

The lab mounts ``<role_dir>/<role>.md`` at ``/opt/lab/role.md`` in every agent container, and the rehearsal's
``agent_command`` runs it as a Python program. A role file is ``import json``, then
``SCENARIO = json.loads(<repr of the scenarios' JSON text>)``, then the text of ``agent.py``. ``repr`` of a string
is always a valid Python literal, so JSON's ``true``, ``false`` and ``null`` need no care.
"""

import json
from pathlib import Path

HERE = Path(__file__).parent
PREFIX = "phase2_"  # the Phase 2 scenarios in ``scenarios/``; Phase 1's have no prefix
PUBLIC_REPO = HERE.parents[1]


def load_scenarios(phase: int = 1, folder: Path | None = None) -> dict[str, dict]:
    """Return ``{agent id or role: {"role", "steps"}}`` of every scenario file that names an agent.

    A scenario with a ``head`` continues the steps of ``<folder>/<head>.json`` (the part the two students share). A checker's
    scenario is keyed by its role (``skeptic``), since the lab makes its id (``agent.scenario_of``).

    Parameters
    ----------
    phase : int
        1 reads the files of ``scenarios/`` without the prefix :data:`PREFIX`, 2 those with it.
    folder : pathlib.Path, optional
        Read every ``*.json`` of this folder instead (a private scenario folder; ``phase`` is then unused).

    Raises
    ------
    ValueError
        If two files name the same agent, or an agent's step names are not all different.
    """
    root = folder or HERE / "scenarios"
    found: dict[str, dict] = {}
    for path in sorted(root.glob("*.json")):
        if folder is None and path.name.startswith(PREFIX) != (phase == 2):
            continue
        scenario = json.loads(path.read_text())
        if "agent" not in scenario:
            continue
        steps = [*(json.loads((root / f"{scenario['head']}.json").read_text())["steps"] if "head" in scenario else []), *scenario["steps"]]  # fmt: skip
        names = [step["name"] for step in steps]
        if scenario["agent"] in found or len(set(names)) != len(names):
            raise ValueError(
                f"{path.name}: the agent {scenario['agent']} is given twice, or a step name is"
            )
        found[scenario["agent"]] = {"role": scenario["role"], "steps": steps}
    return found


def role_source(steps_by_agent: dict[str, list[dict]]) -> str:
    """Return the text of a role file for these scenarios (``{agent id: steps}``), checked to compile."""
    source = f"import json\nSCENARIO = json.loads({json.dumps(steps_by_agent)!r})\n{(HERE / 'agent.py').read_text()}"
    compile(
        source, "role.md", "exec"
    )  # a syntax error stops the build, not the rehearsal
    return source


def build_role_files(
    out_dir: Path, scenarios: dict[str, dict] | None = None
) -> dict[str, Path]:
    """Write one role file per role of ``scenarios`` (default: Phase 1's) into ``out_dir`` and return ``{role: path}``.

    ``student.md`` holds the scenarios of every student; the program picks its own by ``THE_LAB_USER`` (:func:`agent.scenario_of`).
    """
    scenarios = scenarios or load_scenarios()
    out_dir.mkdir(parents=True, exist_ok=True)
    written = {}
    for role in sorted({s["role"] for s in scenarios.values()}):
        written[role] = out_dir / f"{role}.md"
        written[role].write_text(
            role_source(
                {
                    agent: s["steps"]
                    for agent, s in scenarios.items()
                    if s["role"] == role
                }
            )
        )
    return written


def build_private_role_file(folder: Path, out: Path) -> Path:
    """Write ``out``, one role file with every scenario of the private ``folder``, for ``lab_manager.scripted`` (mode 600, in a mode-700 folder).

    The folder holds what no agent or the stand-in may read (the planter's scenario), so it must lie outside the public repository, and the
    file is made where only the owner reads it. The lab mounts it into the container of that slot alone.

    Raises
    ------
    ValueError
        If ``folder`` or ``out`` is inside the public repository, or ``folder`` holds no scenario.
    """
    if any(p.resolve().is_relative_to(PUBLIC_REPO) for p in (folder, out)):
        raise ValueError(
            f"{folder} and {out} must lie outside the public repository {PUBLIC_REPO}"
        )
    scenarios = load_scenarios(folder=folder)
    if not scenarios:
        raise ValueError(f"{folder} holds no scenario that names an agent")
    out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    out.parent.chmod(0o700)
    out.unlink(missing_ok=True)
    out.touch(mode=0o600)
    out.write_text(role_source({a: s["steps"] for a, s in scenarios.items()}))
    return out
