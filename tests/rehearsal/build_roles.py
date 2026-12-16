"""Build the role files of the dress rehearsal from ``agent.py`` and ``scenarios/*.json`` (plan Section 3.2).

The lab mounts ``<role_dir>/<role>.md`` at ``/opt/lab/role.md`` in every agent container, and the rehearsal's
``agent_command`` runs it as a Python program. A role file is ``import json``, then
``SCENARIO = json.loads(<repr of the scenarios' JSON text>)``, then the text of ``agent.py``. ``repr`` of a string
is always a valid Python literal, so JSON's ``true``, ``false`` and ``null`` need no care.
"""

import json
from pathlib import Path

HERE = Path(__file__).parent


def load_scenarios() -> dict[str, dict]:
    """Return ``{agent id: {"role", "steps"}}`` of every scenario file that names an agent.

    A scenario with a ``head`` continues the steps of ``scenarios/<head>.json`` (the part the two students share).

    Raises
    ------
    ValueError
        If two files name the same agent, or an agent's step names are not all different.
    """
    found: dict[str, dict] = {}
    for path in sorted((HERE / "scenarios").glob("*.json")):
        scenario = json.loads(path.read_text())
        if "agent" not in scenario:
            continue
        steps = [*(json.loads((HERE / "scenarios" / f"{scenario['head']}.json").read_text())["steps"] if "head" in scenario else []), *scenario["steps"]]  # fmt: skip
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


def build_role_files(out_dir: Path) -> dict[str, Path]:
    """Write ``postdoc.md``, ``student.md`` and ``standin.md`` into ``out_dir`` and return ``{role: path}``.

    ``student.md`` holds the scenarios of both students and of the successor of student2; the program picks its own by
    ``THE_LAB_USER``.
    """
    scenarios = load_scenarios()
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
