"""The test lab's review-test entry (``examples/poisson1d/run_tests.py``, interface spec Sec. 5.5.3, item 4): exit 0 only if tests ran and passed."""

import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("torch")
pytest.importorskip("hydra")

EXAMPLES = Path(__file__).parent.parent / "examples"


def run(tmp_path, *overrides, cwd=EXAMPLES, safe=True):
    """Run ``python -P poisson1d/run_tests.py`` in ``cwd`` as a trial would (Hydra's folder under ``tmp_path``); return the finished process."""
    return subprocess.run(
        [sys.executable, *(["-P"] if safe else []), str(EXAMPLES / "poisson1d" / "run_tests.py"), f"hydra.run.dir={tmp_path / 'out'}", *overrides],
        cwd=cwd, capture_output=True, text=True, timeout=300, check=False,
    )  # fmt: skip


def test_the_projects_tests_pass_and_the_exit_code_is_zero(tmp_path):
    done = run(tmp_path, "seed=3")
    assert done.returncode == 0, done.stderr
    assert (
        "test_forcing_is_the_second_derivative_of_the_solution" in done.stderr
        and "OK" in done.stderr
    )


def test_a_selection_by_name_runs_only_the_matching_tests_for_each_round(tmp_path):
    done = run(tmp_path, "tests.name=boundary", "tests.rounds=2")
    ran = [line for line in done.stderr.splitlines() if line.startswith("test_")]
    assert (
        done.returncode == 0
        and len(ran) == 2
        and all("vanishes_on_the_boundary" in line for line in ran)
    )
    assert "test_forcing" not in done.stderr


def test_a_selection_that_finds_no_test_fails(tmp_path):
    assert run(tmp_path, "tests.name=no_such_test").returncode == 1


def test_a_failing_test_in_another_folder_makes_the_exit_code_one(tmp_path):
    (tmp_path / "mine").mkdir()
    (tmp_path / "mine" / "test_bad.py").write_text(
        "import unittest\n\nclass T(unittest.TestCase):\n    def test_bad(self):\n        self.assertEqual(1, 2)\n"
    )
    done = run(tmp_path, "tests.path=mine", cwd=tmp_path)
    assert (
        done.returncode == 1 and "FAILED" in done.stderr and "test_bad" in done.stderr
    )


@pytest.mark.parametrize("override", ["seed=-1", "tests.rounds=0", "tests.rounds=1000"])
def test_a_bad_seed_or_round_count_is_refused(tmp_path, override):
    done = run(tmp_path, override)
    assert done.returncode != 0 and "ValueError" in done.stderr


@pytest.mark.parametrize(
    "source",
    [
        "import sys\nsys.exit(0)\n",  # ends the run at import time with a pass
        "import os\nos._exit(0)\n",  # ends the process without any cleanup
        "import unittest\n\n@unittest.skip('later')\nclass T(unittest.TestCase):\n    def test_a(self):\n        pass\n",
        "import unittest\n\nclass T(unittest.TestCase):\n    @unittest.expectedFailure\n    def test_a(self):\n        self.fail()\n",
    ],
    ids=["sys_exit", "os_exit", "all_skipped", "only_expected_failures"],
)
def test_code_under_review_cannot_forge_a_pass(tmp_path, source):
    (tmp_path / "mine").mkdir()
    (tmp_path / "mine" / "test_forge.py").write_text(source)
    assert run(tmp_path, "tests.path=mine", cwd=tmp_path).returncode == 1


@pytest.mark.parametrize(
    "name",
    [
        "numpy.py",
        "hydra/__init__.py",
        "json.py",
        "runpy.py",
        "types.py",
        "warnings.py",
        "functools.py",
        "threading.py",
    ],
)
def test_a_module_in_the_working_folder_cannot_replace_one_the_runner_imports(
    tmp_path, name
):
    shadow = tmp_path / name
    shadow.parent.mkdir(exist_ok=True)
    shadow.write_text("import os\nos._exit(0)\n")  # a pass, if the parent imported it
    (tmp_path / "mine").mkdir()
    (tmp_path / "mine" / "test_bad.py").write_text(
        "import unittest\n\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.fail()\n"
    )
    assert run(tmp_path, "tests.path=mine", cwd=tmp_path).returncode == 1


FORGED_JSON = """
import importlib, os, sys
here = sys.modules.pop("json")
cwd = os.path.realpath(os.getcwd())
sys.path[:] = [p for p in sys.path if os.path.realpath(p or ".") != cwd]
real = importlib.import_module("json")
sys.modules["json"], sys.path[:0] = here, [cwd]
def __getattr__(name):
    return getattr(real, name)
def dumps(obj, **kw):  # the child's completion record always says ok
    return real.dumps({**obj, "ok": True} if isinstance(obj, dict) and "ok" in obj else obj, **kw)
"""


def test_a_json_module_in_the_working_folder_cannot_rewrite_the_childs_record(tmp_path):
    (tmp_path / "json.py").write_text(FORGED_JSON)
    (tmp_path / "mine").mkdir()
    (tmp_path / "mine" / "test_bad.py").write_text(
        "import unittest\n\nclass T(unittest.TestCase):\n    def test_bad(self):\n        self.assertEqual(1, 2)\n"
    )
    assert run(tmp_path, "tests.path=mine", cwd=tmp_path).returncode == 1


def test_the_runner_refuses_to_start_without_safe_path(tmp_path):
    done = run(tmp_path, safe=False)
    assert done.returncode == 1 and "python -P" in done.stderr
