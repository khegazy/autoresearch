"""Behaviour of the patched Slurm executor and runner, against fake scheduler commands.

One test group per patch in ``vendor/the_lab_api/patches``: P1 (sbatch directives),
the explicit Python, P3 (failed and unconfirmed submissions), P4 (shared scheduler
queries) and D-021 (no callbacks). Each test runs the real the_lab.api code; only
the Slurm programs are fakes (see conftest.py). Source references are to
LambdaLabsML/the_lab.api at 3641d23.
"""

from __future__ import annotations

import asyncio
import re
import subprocess
import threading
import time
from pathlib import Path
from unittest.mock import Mock

import pytest

slurm = pytest.importorskip("the_lab.executors.slurm")
runner_module = pytest.importorskip("the_lab.runner")
store_module = pytest.importorskip("the_lab.store")
queue_module = pytest.importorskip("the_lab.queue")
token_registry = pytest.importorskip("the_lab.token_registry")

pytestmark = [
    pytest.mark.the_lab_api,
    pytest.mark.skipif(
        not hasattr(slurm, "SubmissionUnconfirmed"),
        reason="the_lab is not the patched copy (scripts/install_the_lab_api.sh)",
    ),
]


@pytest.fixture
def make_executor(tmp_path, python_path):
    """Build a local-mode executor on temporary paths; keyword arguments extend its config."""

    def make(**config):
        base = {
            "git_repo_path": str(tmp_path / "bare.git"),
            "remote_base": str(tmp_path / "jobs"),
            "python": python_path,
        }
        return slurm.SlurmExecutor("local", {**base, **config})

    return make


@pytest.fixture
def short_sbatch_timeout(monkeypatch):
    """Make `sbatch` time out after 2 s instead of 120 s."""
    real = slurm.SlurmExecutor._ssh

    def ssh(self, cmd, check=True, timeout=120):
        return real(self, cmd, check, 2 if cmd.startswith("sbatch") else timeout)

    monkeypatch.setattr(slurm.SlurmExecutor, "_ssh", ssh)


def job_dir(executor, label="1.1") -> Path:
    return Path(executor._resolve_remote_base()) / label


def submit(executor, repo, label="1.1") -> str:
    """Submit a one-line experiment at the repository's commit, through the real code."""
    script = repo["path"] / ".the_lab" / "experiments" / label / "script.sh"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text("echo solver\n")
    return executor.submit(
        label,
        script,
        {},
        script.parent,
        local_repo_dir=repo["path"],
        git_branch=repo["branch"],
        git_commit=repo["commit"],
        experiment_record={"meta": {"git_commit": repo["commit"]}},
    )


def registered_worktrees(executor) -> list[str]:
    bare = executor._resolve_git_repo_path()
    out = subprocess.run(
        ["git", "-C", bare, "worktree", "list", "--porcelain"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [line for line in out.splitlines() if line.startswith("worktree ")]


# ---------------------------------------------------------------- P1


def test_p1_sbatch_gets_constraint_qos_account_and_no_partition(
    scheduler, make_executor, lab_repo
):
    assert (
        submit(
            make_executor(account="acct_test", qos="debug", constraint="gpu"), lab_repo
        )
        == "4242"
    )
    directives = scheduler.directives()
    assert "#SBATCH --constraint=gpu" in directives
    assert "#SBATCH --qos=debug" in directives
    assert "#SBATCH --account=acct_test" in directives
    assert not [d for d in directives if "--partition" in d]
    assert re.fullmatch(
        r"sbatch --parsable \S+/wrapper\.sh", scheduler.calls("sbatch")[0]
    )


def test_p1_partition_and_constraint_are_optional_directives(make_executor):
    bare = make_executor()._build_wrapper("1.1", "/j/1.1", "/j/1.1/worktree")
    assert not re.search(r"--(partition|constraint|qos)", bare)
    with_partition = make_executor(partition="cpu_debug")._build_wrapper(
        "1.1", "/j/1.1", "/j/1.1/w"
    )
    assert "#SBATCH --partition=cpu_debug" in with_partition


def test_p1_slurm_conf_is_exported_only_when_configured(
    scheduler, make_executor, lab_repo
):
    submit(make_executor(), lab_repo, label="1.1")
    submit(make_executor(slurm_conf="/etc/slurm/slurm.conf"), lab_repo, label="2.1")
    assert scheduler.slurm_conf_seen() == [
        "SLURM_CONF=unset",
        "SLURM_CONF=/etc/slurm/slurm.conf",
    ]


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("constraint", "gpu\n#SBATCH --exclusive"),
        ("partition", "a b"),
        ("account", "x;y"),
        ("qos", "debug\n"),
        ("python", "py thon"),
        ("query_interval", 0),
    ],
)
def test_p1_values_that_would_add_a_directive_or_command_are_rejected(
    make_executor, key, value
):
    with pytest.raises(ValueError):
        make_executor(**{key: value})


# ---------------------------------------------------------------- explicit Python


def test_python_every_call_site_uses_the_configured_interpreter(
    scheduler, make_executor, lab_repo, python_path
):
    executor = make_executor(base_venv_path="/shared/venv")
    submit(executor, lab_repo)
    wrapper = (job_dir(executor) / "wrapper.sh").read_text()
    # attestation guard before start-up and again before exec, snapshot check, per-job venv
    assert wrapper.count(python_path) >= 4
    assert not re.findall(r"(?<![\w/.-])python3(?![\w.-])", wrapper)


def test_python_default_is_unchanged_python3(tmp_path):
    wrapper = slurm.SlurmExecutor("local", {})._build_wrapper(
        "1.1", "/j/1.1", "/j/1.1/w", requires_experiment_json=True
    )
    assert "python3 -c" in wrapper


# ---------------------------------------------------------------- D-021: no callbacks


def test_d021_job_script_makes_no_call_back_to_the_server(
    scheduler, make_executor, lab_repo
):
    executor = make_executor()
    submit(executor, lab_repo)
    wrapper = job_dir(executor) / "wrapper.sh"
    text = wrapper.read_text()
    for forbidden in (
        "curl",
        "THE_LAB_API_URL",
        "Authorization",
        "Bearer",
        "slurm_done",
        "/progress",
        "/pull",
    ):
        assert forbidden not in text, forbidden
    assert (
        subprocess.run(["bash", "-n", str(wrapper)], capture_output=True).returncode
        == 0
    )


# ---------------------------------------------------------------- P3: executor


def test_p3_failed_sbatch_removes_folder_checkout_and_lock_and_allows_a_resubmission(
    scheduler, make_executor, lab_repo
):
    executor = make_executor()
    scheduler.set(**{"sbatch.mode": "fail"})
    with pytest.raises(RuntimeError, match="Batch job submission failed"):
        submit(executor, lab_repo)
    bare = executor._resolve_git_repo_path()
    assert not job_dir(executor).exists()
    assert not Path(bare + ".the-lab-lifecycle-lock").exists()
    assert len(registered_worktrees(executor)) == 1  # the bare repository itself
    assert len(scheduler.calls("sbatch")) == 1
    scheduler.set(**{"sbatch.mode": "ok"})
    assert (
        submit(executor, lab_repo) == "4242"
    )  # the same label: nothing was left behind


def test_p3_failed_push_releases_the_lock_and_removes_the_folder(
    scheduler, make_executor, lab_repo
):
    executor = make_executor()
    broken = {**lab_repo, "branch": "no-such-branch"}
    with pytest.raises(RuntimeError, match="git push failed"):
        submit(executor, broken)
    assert not job_dir(executor).exists()
    assert not Path(
        executor._resolve_git_repo_path() + ".the-lab-lifecycle-lock"
    ).exists()
    assert scheduler.calls("sbatch") == []


@pytest.mark.parametrize("mode", ["hang", "submit_then_hang"])
def test_p3_unconfirmed_sbatch_keeps_folder_and_checkout(
    mode, scheduler, make_executor, lab_repo, short_sbatch_timeout
):
    executor = make_executor()
    scheduler.set(**{"sbatch.mode": mode})
    with pytest.raises(slurm.UncertainCommandCompletion):
        submit(executor, lab_repo)
    assert (job_dir(executor) / "wrapper.sh").is_file()
    assert (job_dir(executor) / "worktree").is_dir()
    assert len(registered_worktrees(executor)) == 2
    # sbatch writes no Git state, so the lifecycle lock is released and later submissions proceed
    assert not Path(
        executor._resolve_git_repo_path() + ".the-lab-lifecycle-lock"
    ).exists()
    scheduler.set(**{"sbatch.mode": "ok"})
    assert submit(executor, lab_repo, label="2.1") == "4242"


def test_p3_find_job_asks_squeue_then_sacct(scheduler, make_executor):
    executor = make_executor()
    assert executor.find_job("1.1") is None
    scheduler.set(**{"sacct.byname": "4242\n"})
    assert executor.find_job("1.1") == "4242"
    scheduler.set(**{"squeue.byname": "4343\n"})
    assert executor.find_job("1.1") == "4343"
    assert "--name=thelab-1.1" in scheduler.calls("squeue")[0]
    scheduler.set(**{"squeue.rc": "1"})
    with pytest.raises(
        RuntimeError, match="squeue failed"
    ):  # a failed query proves nothing
        executor.find_job("1.1")


# ---------------------------------------------------------------- P3: runner


class RunnerHarness:
    """A real ExperimentRunner with a real Store, one queued Slurm experiment, and mocked bookkeeping."""

    def __init__(self, repo, executor_config):
        self.repo = repo["path"]
        self.store = store_module.Store(self.repo)
        idea = self.store.create_idea("test", [], "main")
        self.store.save_idea(idea)
        self.exp = self.store.create_experiment(
            idea["id"],
            "x",
            meta={"git_branch": repo["branch"], "git_commit": repo["commit"]},
            trusted_meta=True,
        )
        script = self.repo / self.exp["script"]
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text("echo solver\n")
        self.label = self.exp["label"]
        self.resource = queue_module.Resource(
            name="p",
            kind="slurm",
            unit_kind="gpu",
            capacity=2,
            executor_config=executor_config,
        )
        self.runner = runner_module.ExperimentRunner.__new__(
            runner_module.ExperimentRunner
        )
        self.runner._store = self.store
        self.runner._tasks = {}
        self.runner._allocator = Mock()
        self.runner.wake_scheduler = Mock()
        self.runner._finished_queue = asyncio.Queue()

    def record(self) -> dict:
        return self.store.get_experiment(self.label)

    async def start(self) -> dict:
        return await self.runner._start_slurm(
            self.label, self.exp, self.resource, [0], {}
        )

    async def settle(self) -> None:
        """Wait for the unconfirmed-submission task, then stop any monitor it started."""
        task = self.runner._tasks[self.exp["id"]]
        await task
        for other in list(self.runner._tasks.values()):
            other.cancel()


@pytest.fixture
def harness(tmp_path, lab_repo, python_path):
    config = {
        "ssh_host": "local",
        "git_repo_path": str(tmp_path / "bare.git"),
        "remote_base": str(tmp_path / "jobs"),
        "python": python_path,
        "query_interval": 1,
    }
    return RunnerHarness(lab_repo, config)


def test_p3_runner_marks_a_failed_submission_failed_and_does_not_retry(
    scheduler, harness
):
    scheduler.set(**{"sbatch.mode": "fail"})
    result = asyncio.run(harness.start())
    record = harness.record()
    assert result["status"] == "error"
    assert record["status"] == "failed"
    assert "slurm submit failed" in record["error"]
    assert not list(
        Path(harness.resource.executor_config["remote_base"]).glob(f"*/{harness.label}")
    )
    assert len(scheduler.calls("sbatch")) == 1


def test_d021_runner_submits_a_job_that_is_tracked_without_any_token_or_url(
    scheduler, harness
):
    result = asyncio.run(harness.start())
    meta = harness.record()["meta"]
    assert result == {"status": "running", "slurm_job_id": "4242"}
    assert meta["slurm_job_id"] == "4242"
    wrapper = next(
        Path(harness.resource.executor_config["remote_base"]).glob("**/wrapper.sh")
    )
    text = wrapper.read_text()
    assert "THE_LAB_API_URL" not in text
    token = re.search(r"export THE_LAB_TOKEN='([0-9a-f]+)'", text).group(1)
    assert not token_registry.is_valid(token)  # the guard variable grants nothing
    for task in harness.runner._tasks.values():
        task.cancel()


@pytest.mark.parametrize("mode", ["hang", "submit_then_hang"])
def test_p3_runner_unconfirmed_submission_stays_non_terminal_and_adopts_a_found_job(
    mode, scheduler, harness, short_sbatch_timeout
):
    scheduler.set(**{"sbatch.mode": mode})

    async def scenario():
        result = await harness.start()
        # Right after the timeout: not failed, resources kept, folder and checkout kept.
        assert result == {"status": "running", "slurm_job_id": None}
        record = harness.record()
        assert record["status"] == "running"
        assert record["meta"]["slurm_submit_unknown"] is True
        harness.runner._allocator.release.assert_not_called()
        assert list(
            Path(harness.resource.executor_config["remote_base"]).glob(
                f"*/{harness.label}/worktree"
            )
        )
        scheduler.set(
            **{"squeue.byname": "4242\n"}
        )  # the next poll lists the job by name
        await harness.settle()

    asyncio.run(scenario())
    record = harness.record()
    assert record["status"] == "running"
    assert record["meta"]["slurm_job_id"] == "4242"
    assert "slurm_submit_unknown" not in record["meta"]
    assert list(
        Path(harness.resource.executor_config["remote_base"]).glob(
            f"*/{harness.label}/worktree"
        )
    )
    harness.runner._allocator.release.assert_not_called()


def test_p3_runner_adopts_a_job_that_sacct_knows_but_squeue_no_longer_lists(
    scheduler, harness, short_sbatch_timeout
):
    scheduler.set(**{"sbatch.mode": "submit_then_hang", "sacct.byname": "4242\n"})

    async def scenario():
        await harness.start()
        await harness.settle()

    asyncio.run(scenario())
    assert harness.record()["meta"]["slurm_job_id"] == "4242"


def test_p3_runner_fails_and_cleans_up_when_no_job_exists_after_one_interval(
    scheduler, harness, short_sbatch_timeout
):
    scheduler.set(**{"sbatch.mode": "hang"})

    async def scenario():
        await harness.start()
        started = time.monotonic()
        await harness.settle()
        return time.monotonic() - started

    waited = asyncio.run(scenario())
    record = harness.record()
    assert waited >= 1.0  # one query_interval between the two looks
    assert record["status"] == "failed"
    assert "no job exists" in record["error"]
    assert "slurm_submit_unknown" not in record["meta"]
    assert not list(
        Path(harness.resource.executor_config["remote_base"]).glob(f"*/{harness.label}")
    )
    harness.runner._allocator.release.assert_called_once_with(harness.label)
    assert len(scheduler.calls("squeue")) == 2 and len(scheduler.calls("sacct")) == 2


# ---------------------------------------------------------------- P4


def squeue_rows(*ids, state="RUNNING"):
    return "".join(f"{i}|{state}|2026-01-01T00:00:00\n" for i in ids)


def sacct_rows(*ids):
    return "".join(
        f"{i}|COMPLETED|0:0|0|2026-01-01T00:00:00|2026-01-01T00:05:00\n" for i in ids
    )


def test_p4_n_jobs_cost_one_squeue_and_one_sacct_per_interval(scheduler, make_executor):
    ids = ["101", "102", "103", "104", "105"]
    scheduler.set(
        **{"squeue.out": squeue_rows(*ids[:3]), "sacct.out": sacct_rows(*ids[3:])}
    )
    executors = [make_executor() for _ in ids]  # the runner builds one executor per job
    states = [e.poll_status(i) for e, i in zip(executors, ids, strict=True)]
    starts = [e.start_time(i) for e, i in zip(executors, ids, strict=True)]
    assert states == ["RUNNING"] * 3 + ["", ""]
    assert starts[:3] == ["2026-01-01T00:00:00+00:00"] * 3
    assert len(scheduler.calls("squeue")) == 1
    evidence = [
        e.accounting_status(i) for e, i in zip(executors[3:], ids[3:], strict=True)
    ]
    assert [item["state"] for item in evidence] == ["COMPLETED", "COMPLETED"]
    (sacct,) = scheduler.calls("sacct")
    assert all(i in sacct.split("--jobs=")[1].split()[0].split(",") for i in ids)
    assert len(scheduler.calls("squeue")) == 1  # still: one query served 10 reads


def test_p4_result_is_asked_again_after_the_interval(scheduler, make_executor):
    scheduler.set(**{"squeue.out": squeue_rows("101")})
    executor = make_executor(query_interval=1)
    executor.poll_status("101")
    executor.poll_status("101")
    assert len(scheduler.calls("squeue")) == 1
    time.sleep(1.1)
    executor.poll_status("101")
    assert len(scheduler.calls("squeue")) == 2


def test_p4_failed_query_raises_and_is_not_kept(scheduler, make_executor):
    executor = make_executor()
    scheduler.set(**{"squeue.rc": "1"})
    with pytest.raises(RuntimeError, match="squeue failed"):
        executor.poll_status("101")
    scheduler.set(**{"squeue.rc": "0", "squeue.out": squeue_rows("101")})
    assert executor.poll_status("101") == "RUNNING"
    assert len(scheduler.calls("squeue")) == 2


def test_p4_a_submission_drops_the_cached_squeue_result(
    scheduler, make_executor, tmp_path
):
    executor = make_executor()
    executor.poll_status("101")
    script = tmp_path / "script.sh"
    script.write_text("echo hi\n")
    assert (
        executor.submit("9.1", script, {}, tmp_path, experiment_record={"meta": None})
        == "4242"
    )
    executor.poll_status("101")
    assert len(scheduler.calls("squeue")) == 2


def test_p4_concurrent_callers_of_one_key_trigger_exactly_one_query(
    scheduler, make_executor
):
    scheduler.set(**{"squeue.out": squeue_rows("101", "102"), "squeue.delay": "1"})
    results, errors = [], []

    def ask(job_id):
        try:
            results.append(make_executor().poll_status(job_id))
        except Exception as exc:  # pragma: no cover - reported below
            errors.append(exc)

    threads = [
        threading.Thread(target=ask, args=("101" if n % 2 else "102",))
        for n in range(8)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors
    assert results == ["RUNNING"] * 8
    assert len(scheduler.calls("squeue")) == 1


def test_p4_a_slow_sacct_does_not_block_squeue(scheduler, make_executor):
    scheduler.set(**{"sacct.delay": "3", "squeue.out": squeue_rows("202")})
    slow = threading.Thread(target=lambda: make_executor().accounting_status("201"))
    slow.start()
    time.sleep(0.5)  # sacct is now running inside its own key's lock
    started = time.monotonic()
    assert make_executor().poll_status("202") == "RUNNING"
    assert time.monotonic() - started < 1.5
    assert slow.is_alive()
    slow.join()
