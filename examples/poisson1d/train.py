"""Hydra entry point: train a physics-informed network on one Poisson problem.

Writes outputs only, to the run folder: ``prediction.npy`` (the prediction ``u`` on the fixed
evaluation grid, one float64 array), ``config.yaml`` (the resolved config), ``train_log.jsonl`` (one line per
``LOSS_WINDOW`` iterations: ``step``, mean ``loss`` over the window, ``lr``) and
``result.json`` (wall time, device, final training loss, timing). It never computes or writes a score against the true
solution; ``score.py`` does that, outside the training process.

Run from ``examples/`` (or with it on ``PYTHONPATH``)::

    python -m poisson1d.train problem=paper seed=0
"""

import json
import os
import time
from pathlib import Path

import hydra
import numpy as np
import torch
from hydra.core.hydra_config import HydraConfig
from hydra.utils import instantiate
from omegaconf import DictConfig, OmegaConf

from poisson1d.problem import Poisson1D, eval_grid

# Logged losses, and the reported final loss, are means over windows of this many
# iterations; one iteration's loss is a noisy mini-batch estimate.
LOSS_WINDOW = 100


def train(cfg: DictConfig, out_dir: Path) -> dict:
    r"""Train ``cfg.model`` on ``cfg.problem`` with the physics-informed loss.

    The loss is ``L = L_b + L_r`` with
    ``L_b = mean_i |u_theta(x_b^i) - u(x_b^i)|^2`` over the two boundary points and
    ``L_r = mean_i |u_theta''(x_r^i) - f(x_r^i)|^2`` over ``n_residual`` points drawn
    uniformly on (0, 1) at every iteration.

    Ref: Wang, Wang & Perdikaris 2021, CMAME 384:113938, arXiv:2012.10047, Sec. 2,
    Eqs. (2.7)-(2.8). The paper draws ``N_b = 128`` boundary points; in 1D the boundary is
    the two points x = 0 and x = 1, so both are used at every iteration. (The authors'
    public code, github.com/PredictiveIntelligenceLab/MultiscalePINNs, Poisson1D/models_tf.py,
    adds the means at the two ends, which is twice this ``L_b``; we follow Eq. (2.8).)

    Parameters
    ----------
    cfg : omegaconf.DictConfig
        Config with ``problem``, ``model`` (instantiated by ``_target_``; maps ``(N, 1)``
        to ``(N, 1)``), ``seed``, ``device`` and ``train`` (see ``conf/config.yaml``).
    out_dir : pathlib.Path
        Existing folder that receives the outputs.

    Returns
    -------
    dict
        The contents of ``result.json``.

    Raises
    ------
    ValueError
        If a config value is outside its allowed range.
    """
    t = cfg.train
    if not (isinstance(cfg.seed, int) and cfg.seed >= 0):
        raise ValueError(f"seed must be a non-negative integer, got {cfg.seed!r}")
    if cfg.device not in ("auto", "cpu", "cuda"):
        raise ValueError(f"device must be auto, cpu or cuda, got {cfg.device!r}")
    if (
        min(t.steps, t.n_residual, t.lr_decay_every) < 1
        or t.lr <= 0
        or not 0 < t.lr_decay <= 1
    ):
        raise ValueError(f"invalid training settings: {OmegaConf.to_container(t)}")
    problem = Poisson1D(**OmegaConf.to_container(cfg.problem))
    if cfg.device == "auto":
        device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    else:
        device = torch.device(cfg.device)
    # Same seed, same result: refuse nondeterministic kernels. cuBLAS needs this workspace
    # setting before its first call (PyTorch docs, "Reproducibility").
    os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")
    torch.use_deterministic_algorithms(True)

    wall_start = time.perf_counter()
    torch.manual_seed(
        cfg.seed
    )  # network initialisation (and Fourier matrices of other models)
    model = instantiate(cfg.model).to(device)
    sampler = torch.Generator(device).manual_seed(cfg.seed)  # collocation points
    optimizer = torch.optim.Adam(model.parameters(), lr=t.lr)
    # Per-step factor whose 1000th power is the paper's 0.9. Smooth, not staircase: the paper
    # does not say; the authors' code uses tf.train.exponential_decay(staircase=False).
    scheduler = torch.optim.lr_scheduler.ExponentialLR(
        optimizer, gamma=t.lr_decay ** (1 / t.lr_decay_every)
    )
    x_b = torch.tensor([[0.0], [1.0]], device=device)
    u_b = problem.u(x_b)
    losses = torch.empty(t.steps, device=device)

    if device.type == "cuda":
        torch.cuda.synchronize(device)
    train_start = time.perf_counter()
    with (out_dir / "train_log.jsonl").open("w") as log:
        for step in range(t.steps):
            x_r = torch.rand(
                t.n_residual, 1, generator=sampler, device=device
            ).requires_grad_(True)
            du = torch.autograd.grad(model(x_r).sum(), x_r, create_graph=True)[0]
            d2u = torch.autograd.grad(du.sum(), x_r, create_graph=True)[0]
            loss = ((model(x_b) - u_b) ** 2).mean() + (
                (d2u - problem.f(x_r)) ** 2
            ).mean()
            optimizer.zero_grad(set_to_none=True)
            loss.backward()
            optimizer.step()
            scheduler.step()
            losses[step] = loss.detach()
            if (step + 1) % LOSS_WINDOW == 0 or step + 1 == t.steps:
                window = losses[max(0, step + 1 - LOSS_WINDOW) : step + 1]
                lr = scheduler.get_last_lr()[0]  # the rate the next step will use
                line = {"step": step + 1, "loss": float(window.mean()), "lr": lr}
                log.write(json.dumps(line) + "\n")
                log.flush()
    if device.type == "cuda":
        torch.cuda.synchronize(device)
    train_time = time.perf_counter() - train_start

    model.eval()  # e.g. dropout or batch norm must not act on the evaluation grid
    with torch.no_grad():
        prediction = model(eval_grid().float().to(device)[:, None])[:, 0]
    np.save(out_dir / "prediction.npy", prediction.double().cpu().numpy())
    OmegaConf.save(cfg, out_dir / "config.yaml", resolve=True)
    result = {
        "device": str(device),
        "steps": t.steps,
        "final_train_loss": float(losses[-LOSS_WINDOW:].mean()),
        "train_time_s": train_time,
        "iteration_time_s": train_time / t.steps,
        "wall_time_s": time.perf_counter() - wall_start,
    }
    (out_dir / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


@hydra.main(config_path="conf", config_name="config", version_base="1.3")
def main(cfg: DictConfig) -> None:
    """Train in Hydra's run folder."""
    train(cfg, Path(HydraConfig.get().runtime.output_dir))


if __name__ == "__main__":
    main()
