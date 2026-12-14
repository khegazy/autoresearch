"""The baseline network: a plain fully connected network with tanh activations."""

import torch
from torch import nn


def hidden_layers(in_dim: int, width: int, depth: int) -> nn.Sequential:
    """``depth`` fully connected tanh layers of ``width`` units, Glorot-normal weights.

    Ref: Wang, Wang & Perdikaris 2021, CMAME 384:113938, arXiv:2012.10047, Sec. 4
    (opening paragraph): tanh activations, networks "initialized using the Glorot normal
    scheme"; Sec. 4.1: "2-layer fully-connected neural network with 100 units per hidden
    layer" (read here as ``depth=2`` hidden layers of ``width=100``, as in Eqs. (3.25)-(3.26)
    with ``L = 2``).

    Parameters
    ----------
    in_dim : int
        Input features of the first layer.
    width : int
        Units per hidden layer.
    depth : int
        Number of hidden layers, at least 1.

    Returns
    -------
    torch.nn.Sequential
        Maps ``(N, in_dim)`` to ``(N, width)``.
    """
    if min(in_dim, width, depth) < 1:
        raise ValueError(
            f"in_dim, width and depth must be >= 1, got {in_dim}, {width}, {depth}"
        )
    layers = []
    for i in range(depth):
        layers += [nn.Linear(in_dim if i == 0 else width, width), nn.Tanh()]
    for layer in layers[::2]:
        nn.init.xavier_normal_(layer.weight)
        nn.init.zeros_(layer.bias)
    return nn.Sequential(*layers)


class MLP(nn.Module):
    """Plain fully connected network ``u_theta(x)``, the lab's baseline.

    Parameters
    ----------
    width : int
        Units per hidden layer (paper, Sec. 4.1: 100).
    depth : int
        Number of hidden layers (paper, Sec. 4.1: 2).
    """

    def __init__(self, width: int = 100, depth: int = 2) -> None:
        super().__init__()
        self.hidden = hidden_layers(1, width, depth)
        self.out = nn.Linear(width, 1)
        nn.init.xavier_normal_(self.out.weight)
        nn.init.zeros_(self.out.bias)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """Map coordinates ``x`` of shape ``(N, 1)`` to predictions of shape ``(N, 1)``."""
        return self.out(self.hidden(x))
