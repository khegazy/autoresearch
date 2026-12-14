"""The working evaluation: score saved predictions against the exact solution.

Public by design (decision D-019). ``score_run`` in ``problem.py`` does the work; this
command prints one relative L2 error per run folder::

    python -m poisson1d.score RUN_DIR [RUN_DIR ...]
"""

import argparse
import json
from pathlib import Path

from omegaconf import OmegaConf

from poisson1d.problem import score_run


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
