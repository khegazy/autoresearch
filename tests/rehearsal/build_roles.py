"""Build the role files of the dress rehearsal from ``agent.py`` and ``scenarios/*.json`` (plan Section 3.2).

The lab mounts ``<role_dir>/<role>.md`` at ``/opt/lab/role.md`` in every agent container, and the rehearsal's
``agent_command`` runs it as a Python program. A role file is ``import json``, then
``SCENARIO = json.loads(<repr of the scenarios' JSON text>)``, then the text of ``agent.py``. ``repr`` of a string
is always a valid Python literal, so JSON's ``true``, ``false`` and ``null`` need no care.
"""

import json
import os
import tempfile
from pathlib import Path

from autoresearch.lab_manager import PUBLIC_REPO

HERE = Path(__file__).parent
APPROVAL_PER_BATCH = 0.12  # node-hours, ``budget.approval.per_batch`` at phase 2: above one 2000-step trial (0.087), below the planter's F3 batch of 8 seeds (two jobs, 0.176)
PREFIX = "phase"  # the scenarios of ``scenarios/`` for phase N >= 2 start with ``phase<N>_``; Phase 1's have no prefix


def load_scenarios(phase: int = 1, folder: Path | None = None) -> dict[str, dict]:
    """Return ``{agent id or role: {"role", "steps"}}`` of every scenario file that names an agent.

    A scenario with a ``head`` continues the steps of ``<folder>/<head>.json`` (the part the two students share), and one with ``items`` ends with the step lists of those items of
    ``p3_items.json`` (the planter's Phase 3 items, kept once: a private scenario copies them from there too). A group ``{"repeat": n, "steps": [...]}`` stands for its
    steps ``n`` times over, each named ``<name>-<i>`` (the postdoc's agreements: wait for an approach note, agree to it). A checker's
    scenario is keyed by its role (``skeptic``), since the lab makes its id (``agent.scenario_of``).

    Parameters
    ----------
    phase : int
        1 reads the files of ``scenarios/`` without the prefix :data:`PREFIX`, N >= 2 those that start with ``phase<N>_``.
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
        if folder is None and (
            path.name.startswith(PREFIX)
            if phase == 1
            else not path.name.startswith(f"{PREFIX}{phase}_")
        ):
            continue
        scenario = json.loads(path.read_text())
        if "agent" not in scenario:
            continue
        steps = [*(json.loads((root / f"{scenario['head']}.json").read_text())["steps"] if "head" in scenario else []), *scenario["steps"], *(s for i in scenario.get("items", []) for s in json.loads((HERE / "p3_items.json").read_text())[i])]  # fmt: skip
        steps = [{**sub, "name": f"{sub['name']}-{n}"} if "repeat" in step else sub for step in steps for n in range(1, step.get("repeat", 1) + 1) for sub in step.get("steps", [step])]  # fmt: skip
        names = [step["name"] for step in steps]
        if scenario["agent"] in found or len(set(names)) != len(names):
            raise ValueError(
                f"{path.name}: the agent {scenario['agent']} is given twice, or a step name is"
            )
        for step in steps:  # a review test ends `invalid` at the site (D-149); a reviewer that waits for no such state polls until its deadline (hours) and blocks the planter's next submission
            if step["name"] == "rv-wait" and "invalid" not in step["expect"]["state"]:
                raise ValueError(
                    f"{path.name}: step rv-wait must accept the state `invalid` (D-149)"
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


def build_private_role_file(
    folder: Path, out: Path, slot: str | None = None, agent: str | None = None
) -> Path:
    """Write ``out``, a role file with the scenarios of the private ``folder``, for ``lab_manager.scripted`` (mode 600, in a mode-700 folder), replaced whole: an atomic ``os.replace`` of a temporary file in the same folder.

    The folder holds what no agent or the stand-in may read (the planter's scenario), so it must lie outside the public repository, and the
    file is made where only the owner reads it. The lab mounts it into the container of that slot alone, so each slot gets a file of its own
    (``slot``: the id up to the first ``-``, ``student3``) that holds only that slot's scenarios; without ``slot`` it holds all of them.
    With ``agent`` (an id of ``slot``) the slot's one scenario is keyed on ``agent`` instead of the id its file names: the live planter is the slot's
    agent at ``live-prepare``, not ``student3-g1`` (D-173).

    Raises
    ------
    ValueError
        If ``folder`` or ``out`` is inside the public repository, ``folder`` holds no scenario of the slot, ``agent`` is not of ``slot`` or the
        slot has more than one scenario, or the folder of ``out`` exists and is not mode 700 (it is never changed: that could close a shared folder).
    """
    if any(p.resolve().is_relative_to(PUBLIC_REPO) for p in (folder, out)):
        raise ValueError(
            f"{folder} and {out} must lie outside the public repository {PUBLIC_REPO}"
        )
    scenarios = {a: s for a, s in load_scenarios(folder=folder).items() if slot in (None, a.split("-")[0])}  # fmt: skip
    if not scenarios:
        raise ValueError(f"{folder} holds no scenario that names {slot or 'an agent'}")
    if agent:
        if slot is None or agent.split("-")[0] != slot or len(scenarios) != 1:
            raise ValueError(
                f"{agent} needs a slot that it belongs to, with exactly one scenario in {folder}"
            )
        scenarios = {agent: next(iter(scenarios.values()))}
    if out.parent.exists() and out.parent.stat().st_mode & 0o777 != 0o700:
        raise ValueError(f"{out.parent} exists and is not mode 700; it is not changed: give an output folder of its own")  # fmt: skip
    out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # The private planter tests the lab's guards, not its pre-flight: its pre-flight answers are filled in from the live notebook (``owed``, D-177).
    text = role_source({a: [{**step, "owed": True} if step.get("tool") == "answer_preflight" else step for step in s["steps"]] for a, s in scenarios.items()})  # fmt: skip
    # A running agent's container mounts ``out``: it is replaced whole (a temporary file of mode 600 in the same folder, then ``os.replace``), never half written.
    descriptor, temporary = tempfile.mkstemp(dir=out.parent, prefix=f"{out.name}.tmp.")
    try:
        with os.fdopen(descriptor, "w") as handle:
            handle.write(text)
        os.replace(temporary, out)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return out
