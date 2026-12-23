"""Tests of the Poisson problem family that a review of a change to ``poisson1d`` runs (``project.test_paths``).

Plain ``unittest`` tests: the trial image has no test framework (``poisson1d/run_tests.py``). A reviewer adds its own ``test_*.py``
files beside this one.
"""

import unittest

import torch

from poisson1d.problem import EVAL_POINTS, Poisson1D, eval_grid, relative_l2

PAPER = Poisson1D(k_slow=1, k_fast=25, a_slow=1.0, a_fast=0.1)


class TestProblem(unittest.TestCase):
    """The exact solution, its forcing and the metric."""

    def test_solution_vanishes_on_the_boundary(self) -> None:
        """``u(0) = u(1) = 0``."""
        x = torch.tensor([0.0, 1.0], dtype=torch.float64)
        self.assertTrue(
            torch.allclose(PAPER.u(x), torch.zeros(2, dtype=torch.float64), atol=1e-12)
        )

    def test_forcing_is_the_second_derivative_of_the_solution(self) -> None:
        """``f`` equals ``u''`` by autograd."""
        x = torch.rand(32, dtype=torch.float64).requires_grad_(True)
        du = torch.autograd.grad(PAPER.u(x).sum(), x, create_graph=True)[0]
        d2u = torch.autograd.grad(du.sum(), x)[0]
        self.assertTrue(torch.allclose(d2u, PAPER.f(x), rtol=1e-10, atol=1e-8))

    def test_the_grid_is_fixed_and_the_exact_solution_scores_zero(self) -> None:
        """The evaluation grid has ``EVAL_POINTS`` points and the true solution has zero error."""
        grid = eval_grid()
        self.assertEqual(grid.shape[0], EVAL_POINTS)
        self.assertEqual(relative_l2(PAPER.u(grid.double()), PAPER), 0.0)

    def test_a_member_outside_the_family_is_refused(self) -> None:
        """Wave numbers must satisfy ``k_slow < k_fast``."""
        with self.assertRaises(ValueError):
            Poisson1D(k_slow=3, k_fast=2, a_slow=1.0, a_fast=0.1)
