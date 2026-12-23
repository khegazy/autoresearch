"""The working evaluation: score saved predictions against the exact solution.

Public by design (decision D-019). Two entry points share ``problem.relative_l2``:

* :func:`evaluate` is what the lab's scorer container calls (``autoresearch/scorer.py``): it
  scores arrays the scorer read safely, for the problem named by the lab's own record of the
  trial (``inputs.json``), never by a file the trial wrote.
* ``main`` prints one relative L2 error per run folder, for development on trusted folders::

    python -m poisson1d.score RUN_DIR [RUN_DIR ...]
"""

import argparse
import json
from pathlib import Path

import numpy as np
import torch
from hydra import compose, initialize_config_dir
from hydra.errors import HydraException
from omegaconf import OmegaConf

from poisson1d.problem import Poisson1D, extra_checks, relative_l2, score_run

CONF = Path(__file__).parent / "conf"  # the evaluator's own copy of the problem configs


def evaluate(
    arrays: dict[str, np.ndarray], trial: dict, refs: Path | None = None
) -> dict:
    """Score one trial's prediction; the evaluator function of the scorer contract.

    The problem is composed from this evaluator's own pinned ``conf/`` with only the
    ``problem`` overrides of the lab's record of the trial (``trial["overrides"]``), so a
    trial that edits its own configuration cannot change what it is scored against.

    Parameters
    ----------
    arrays : dict of str to numpy.ndarray
        Exactly one array, the prediction ``u`` on ``eval_grid()``, shape ``(EVAL_POINTS,)``.
    trial : dict
        The trial's ``inputs.json`` (``overrides`` is used).
    refs : pathlib.Path or None
        Unused: the exact solution is analytic, so this problem has no reference files.

    Returns
    -------
    dict
        ``{"cases": {"problem": {"rel_l2": error}}, "checks": {"residual_rel_l2": r, "boundary_error": b}}``: the dimensionless
        relative L2 error of ``problem.relative_l2``, and the two checks of ``problem.extra_checks`` (not the acceptance score;
        evaluator version change: saved outputs are scored again under the new version).

    Raises
    ------
    ValueError
        If there is not exactly one array, the trial's ``problem`` overrides do not compose
        with this evaluator's ``conf/``, or ``relative_l2`` refuses the array (shape, dtype, NaN).
    """
    if len(arrays) != 1:
        raise ValueError(f"expected exactly one prediction file, got {len(arrays)}")
    overrides = [
        f"{key.removeprefix('+')}={value}"
        for key, value in trial["overrides"].items()
        if key.removeprefix("+").split(".")[0] == "problem"
    ]
    with initialize_config_dir(str(CONF), version_base="1.3"):
        try:
            config = compose("config", overrides).problem
        except HydraException as error:
            # A ``problem`` key this evaluator's configuration lacks (an agent may add one in its
            # own config): the trial cannot be scored, which is the trial's fault, not a scorer error.
            raise ValueError(
                f"the trial's problem overrides do not compose: {error}"
            ) from None
        problem = Poisson1D(**OmegaConf.to_container(config))
    (prediction,) = (torch.tensor(a) for a in arrays.values())
    return {
        "cases": {"problem": {"rel_l2": relative_l2(prediction, problem)}},
        "checks": extra_checks(
            prediction, problem
        ),  # after ``relative_l2``, which refuses a bad prediction
    }


def main() -> None:
    """Print ``{"run", "problem", "seed", "rel_l2"}`` as one JSON line per run folder."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dirs", nargs="+", type=Path)
    for run_dir in parser.parse_args().run_dirs:
        cfg = OmegaConf.load(run_dir / "config.yaml")
        row = {
            "run": str(run_dir),
            "problem": OmegaConf.to_container(cfg.problem),
            "seed": cfg.seed,
            "rel_l2": score_run(run_dir),
        }
        print(json.dumps(row))


if __name__ == "__main__":
    main()
