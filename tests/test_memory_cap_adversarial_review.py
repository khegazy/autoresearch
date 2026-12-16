"""Adversarial review of commit 06d1cc2 (each trial's memory as ``srun --mem``, not podman's ``--memory``).

Each test failed on the code as reviewed and names in its docstring the defect it pins down.
"""

from __future__ import annotations

import sys

import pytest
from autoresearch import submission, trial

from helpers import SUBMISSION_SITE
from test_trial import (  # noqa: F401  (``lab`` is a fixture)
    FLAGS,
    MEMORY_MIB,
    lab,
    make_trial,
)


@pytest.mark.parametrize("memory_mib", [0, -1, True, "2048", 2048.0, "0"])
def test_step_command_refuses_a_memory_that_is_not_a_positive_int(lab, memory_mib):  # noqa: F811
    """``step_command`` (and so ``run_step``, which calls it) writes any value into ``--mem=<m>M``.

    Only ``build_script`` and the ``__main__`` regex check ``memory_mib``. A direct call of
    ``run_step``/``step_command`` with 0 gives ``srun --mem=0M``, which Slurm reads as all the
    memory of the node (the case the ``__main__`` comment says must never reach ``srun``);
    ``True`` gives ``--mem=TrueM``. The function that builds the argument should refuse it, as it
    already refuses a code path that would misparse as a mount.
    """
    folder = make_trial(lab)
    with pytest.raises(ValueError, match="memory_mib"):
        trial.step_command(lab["code"], folder, lab["scratch"], memory_mib, FLAGS, "n")


@pytest.mark.parametrize(
    "flag",
    [
        ["--memory-swappiness=0"],
        ["--memory-swappiness", "0"],
        ["--kernel-memory=1g"],
        ["--oom-kill-disable"],
        ["--oom-kill-disable=true"],
        ["--oom-score-adj=-1000"],
        ["--oom-score-adj", "-1000"],
    ],
)
def test_the_site_file_may_not_set_any_podman_memory_or_oom_flag_of_a_trial(flag):
    """``MEMORY_FLAG`` matches only ``--memory``, ``--memory-swap``, ``--memory-reservation`` and ``-m``.

    podman-run's other memory flags (``--memory-swappiness``, ``--kernel-memory``) and its OOM
    flags pass. ``--oom-score-adj=-1000`` (and ``--oom-kill-disable`` on cgroup v1) would make
    the trial's processes exempt from the OOM killer that enforces ``srun --mem`` in the step's
    cgroup, so the trial would stall at its cap instead of being killed (reasoning from the
    kernel's OOM-killer rules, not measured with podman-hpc; rootless podman may be unable to
    lower the score). A site flag about memory is meant to be refused, and these are cheap to refuse.
    """
    containers = {
        **SUBMISSION_SITE["containers"],
        "trial_flags": ["--network=none", *flag],
    }
    with pytest.raises(ValueError, match="trial_flags must not set memory"):
        submission.SiteSettings.model_validate(
            {**SUBMISSION_SITE, "containers": containers}
        )


def test_build_script_still_accepts_the_reviewed_memory(lab):  # noqa: F811
    """Control: the values the lab computes pass (so the refusals above are not vacuous)."""
    make_trial(lab)
    script = trial.build_script(
        lab["trials"], ["T-000001"], batch_id="B-1", job_python=sys.executable,
        podman_scratch=lab["scratch"], memory_mib=MEMORY_MIB, flags=FLAGS, gpus_per_node=4,
    )  # fmt: skip
    assert f" {MEMORY_MIB} --network=none --gpu " in script
