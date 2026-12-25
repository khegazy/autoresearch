"""Behaviour of the patched Slurm executor and runner, against fake scheduler commands.

One test group per patch in ``vendor/the_lab_api/patches``: P1 (sbatch directives),
the explicit Python, P3 (failed and unconfirmed submissions), P4 (shared scheduler
queries), D-021 (no callbacks), H2 (one rate limit across processes) and M2 (git ignores
the system and global configuration), and the patch that turns native requeue off and
reports a failed scancel. Each test runs the real the_lab.api code; only
the Slurm programs are fakes (see conftest.py). Source references are to
LambdaLabsML/the_lab.api at 3641d23.
"""

from __future__ import annotations

import asyncio
import os
import re
import subprocess
import sys
import threading
import time
from itertools import chain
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


def by_name(scheduler, tool) -> list[str]:
    """Calls of ``tool`` that look for a job by its name (the settlement of an unconfirmed sbatch)."""
    return [call for call in scheduler.calls(tool) if "--name=" in call]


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
        self.runner._label_locks = {}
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
        assert record["meta"]["slurm_submit"] == "unknown"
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
    assert (
        record["meta"]["slurm_submit"] == "adopted"
    )  # H3: the outcome is on the experiment
    assert "4242" in record["status_msg"]
    # Found by the first look: one squeue by name, and no sacct.
    assert len(by_name(scheduler, "squeue")) == 1
    assert by_name(scheduler, "sacct") == []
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
    assert harness.record()["meta"]["slurm_submit"] == "adopted"
    assert (
        len(by_name(scheduler, "squeue")) == 1 and len(by_name(scheduler, "sacct")) == 1
    )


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
    assert (
        record["meta"]["slurm_submit"] == "failed"
    )  # H3: the outcome is on the experiment
    assert not list(
        Path(harness.resource.executor_config["remote_base"]).glob(f"*/{harness.label}")
    )
    harness.runner._allocator.release.assert_called_once_with(harness.label)
    # Two looks, one query_interval apart; each look is one squeue and then one sacct, by name.
    assert (
        len(by_name(scheduler, "squeue")) == 2 and len(by_name(scheduler, "sacct")) == 2
    )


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
    scheduler.set(**{"sacct.delay": "6", "squeue.out": squeue_rows("202")})
    slow = threading.Thread(target=lambda: make_executor().accounting_status("201"))
    slow.start()
    deadline = (
        time.monotonic() + 30
    )  # tests/helpers.py cannot be imported here: this Python lacks autoresearch
    while not scheduler.calls(
        "sacct"
    ):  # then sacct is running inside its own key's lock
        assert time.monotonic() < deadline, "sacct did not start"
        time.sleep(0.01)
    started = time.monotonic()
    assert make_executor().poll_status("202") == "RUNNING"
    assert (
        time.monotonic() - started < 4
    )  # the bug waits for the 6 s sacct; a squeue is a few ms
    assert slow.is_alive()
    slow.join()


# ---------------------------------------------------------------- H2: one rate limit across processes


def run_slot_takers(rate_file, rate, counts) -> list[list[float]]:
    """Start one child process per count; each takes that many slots. Return each one's slot times.

    A slot time is ``time.time()`` read just after ``_take_slot`` returned.
    """
    code = (
        "import time\nfrom the_lab.executors.slurm import _take_slot\n"
        "for _ in range(int(__import__('sys').argv[1])):\n"
        "    _take_slot(); print(time.time(), flush=True)\n"
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("THE_LAB_SLURM")}
    if rate_file:
        env.update(THE_LAB_SLURM_RATE_FILE=str(rate_file), THE_LAB_SLURM_RATE=rate)
    children = [
        subprocess.Popen(
            [sys.executable, "-c", code, str(n)],
            env=env,
            stdout=subprocess.PIPE,
            text=True,
        )
        for n in counts
    ]
    out = [child.communicate(timeout=60)[0] for child in children]
    assert [child.returncode for child in children] == [0] * len(children)
    return [[float(t) for t in text.split()] for text in out]


def test_h2_two_processes_sharing_one_file_stay_within_the_limit(tmp_path):
    """3 slots from each of two processes under 2 commands per 2 s: never 3 within 2 s."""
    times = sorted(
        chain.from_iterable(run_slot_takers(tmp_path / "rate", "2/2", (3, 3)))
    )
    assert len(times) == 6
    # Slot times are read a few ms after the slot was logged, hence the tolerance.
    assert all(times[i + 2] - times[i] >= 2 - 0.15 for i in range(4)), times
    assert times[-1] - times[0] >= 4 - 0.15  # three windows' worth


def test_h2_control_without_the_setting_nothing_waits(tmp_path):
    times = list(chain.from_iterable(run_slot_takers(None, "", (3, 3))))
    assert len(times) == 6 and max(times) - min(times) < 1.5


def test_h2_one_setting_without_the_other_or_a_bad_rate_fails_loudly(
    tmp_path, monkeypatch
):
    for file, rate in (
        (str(tmp_path / "r"), None),
        (None, "10/300"),
        ("x", "10-300"),
        ("x", "0/300"),
    ):
        for name, value in (
            ("THE_LAB_SLURM_RATE_FILE", file),
            ("THE_LAB_SLURM_RATE", rate),
        ):
            monkeypatch.delenv(name, raising=False)
            if value:
                monkeypatch.setenv(name, value)
        with pytest.raises(RuntimeError, match="must be set together"):
            slurm._take_slot()
    monkeypatch.setenv("THE_LAB_SLURM_RATE_FILE", str(tmp_path / "bad"))
    monkeypatch.setenv("THE_LAB_SLURM_RATE", "10/300")
    (tmp_path / "bad").write_text("not a time\n")
    with pytest.raises(RuntimeError, match="does not hold times"):
        slurm._take_slot()


def test_h2_the_wait_for_a_slot_is_not_part_of_the_command_timeout(
    scheduler, make_executor, tmp_path, monkeypatch
):
    """A 3 s wait with a 1 s command timeout: sbatch still runs and answers (no false unconfirmed)."""
    monkeypatch.setenv("THE_LAB_SLURM_RATE_FILE", str(tmp_path / "rate"))
    monkeypatch.setenv("THE_LAB_SLURM_RATE", "1/3")
    slurm._take_slot()  # the window is now full
    started = time.monotonic()
    result = make_executor()._ssh("sbatch --parsable /dev/null", timeout=1)
    assert time.monotonic() - started >= 2.5
    assert result.stdout.strip() == "4242"


def test_h2_every_scheduler_command_takes_a_slot(
    scheduler, make_executor, lab_repo, tmp_path, monkeypatch
):
    """sbatch, squeue, sacct, scontrol and scancel: the rate file counts exactly the commands the fakes saw."""
    monkeypatch.setenv("THE_LAB_SLURM_RATE_FILE", str(tmp_path / "rate"))
    monkeypatch.setenv("THE_LAB_SLURM_RATE", "1000/300")
    scheduler.set(
        **{"squeue.out": squeue_rows("4242"), "sacct.out": sacct_rows("4242")}
    )
    executor = make_executor()
    submit(executor, lab_repo)  # sbatch
    executor.poll_status("4242")  # squeue
    executor.accounting_status("4242")  # sacct
    executor.find_job("1.1")  # squeue and sacct, by name
    executor.cancel("4242")  # scontrol and scancel
    seen = sum(
        len(scheduler.calls(t))
        for t in ("sbatch", "squeue", "sacct", "scontrol", "scancel")
    )
    assert seen == 7  # 1 sbatch + 1 squeue + 1 sacct + 2 by name + 2 to cancel
    assert len((tmp_path / "rate").read_text().split()) == seen


# ---------------------------------------------------------------- M2: git ignores system and global configuration


@pytest.fixture
def lfs_trap(tmp_path, monkeypatch) -> Path:
    """System and global git configuration that run marker programs, as a site's git-lfs setup would.

    Returns the folder where the programs leave a file when they run.
    """
    markers = tmp_path / "markers"
    markers.mkdir()
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    programs = {
        tmp_path / "lfs-smudge": "lfs-smudge",
        hooks / "post-checkout": "post-checkout",
        hooks / "pre-push": "pre-push",
    }
    for path, name in programs.items():
        path.write_text(
            f"#!/bin/sh\ntouch '{markers / name}'\ncat > /dev/null 2>&1 || true\n"
        )
        path.chmod(0o755)
    (tmp_path / "lfs-smudge").write_text(
        f"#!/bin/sh\ntouch '{markers}/lfs-smudge'\ncat\n"
    )
    system, user = tmp_path / "system.gitconfig", tmp_path / "global.gitconfig"
    system.write_text(
        f'[filter "lfs"]\n\tsmudge = {tmp_path}/lfs-smudge %f\n\tclean = cat\n\trequired = true\n'
    )
    user.write_text(f"[core]\n\thooksPath = {hooks}\n")
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", str(system))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(user))
    return markers


def lfs_commit(repo) -> dict:
    """Commit a .gitattributes that sends every file through the lfs filter, as an agent can."""
    clean = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    path = repo["path"]
    (path / ".gitattributes").write_text("* filter=lfs\n")
    for args in (("add", ".gitattributes"), ("commit", "-qm", "attributes")):
        subprocess.run(
            [
                "git",
                "-C",
                str(path),
                "-c",
                "user.name=t",
                "-c",
                "user.email=t@localhost",
                *args,
            ],
            check=True,
            env=clean,
        )
    head = subprocess.run(
        ["git", "-C", str(path), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
        env=clean,
    ).stdout.strip()
    return {**repo, "commit": head}


def test_m2_control_plain_git_runs_the_lfs_filter_and_the_hook_from_those_files(
    lfs_trap, lab_repo, tmp_path
):
    repo = lfs_commit(lab_repo)
    subprocess.run(
        [
            "git",
            "-C",
            str(repo["path"]),
            "worktree",
            "add",
            "--detach",
            str(tmp_path / "plain"),
            repo["commit"],
        ],
        check=True,
        capture_output=True,
    )
    assert {p.name for p in lfs_trap.iterdir()} >= {"lfs-smudge", "post-checkout"}


def test_m2_submit_checks_out_and_pushes_without_running_lfs_or_hooks(
    lfs_trap, scheduler, make_executor, lab_repo
):
    repo = lfs_commit(lab_repo)
    executor = make_executor()
    assert submit(executor, repo) == "4242"
    assert (job_dir(executor) / "worktree" / "solver.py").read_text() == "print('hi')\n"
    assert [
        p.name for p in lfs_trap.iterdir()
    ] == []  # no smudge, post-checkout or pre-push


def test_m2_the_attestation_helper_reads_no_system_or_global_configuration(
    tmp_path, lab_repo
):
    attestation = pytest.importorskip("the_lab.executors.worktree_attestation")
    system = subprocess.run(
        ["git", "config", "--system", "--list", "--show-origin"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    if not system.strip():
        pytest.skip("this host has no system git configuration to be ignored")
    origin = system.split("\t")[0]  # for example file:/etc/gitconfig
    listing = attestation.git(
        lab_repo["path"], "config", "--list", "--show-origin"
    ).decode()
    assert origin not in listing


# ---------------------------------------------------------------- elapsed time and node count, poll interval


def test_accounting_reports_elapsed_seconds_and_node_count_from_the_one_sacct(
    scheduler, make_executor
):
    scheduler.set(
        **{
            "sacct.out": "4242|COMPLETED|0:0|0|2026-01-01T00:00:00|2026-01-01T00:05:03|303|2\n"
            "4242.batch|COMPLETED|0:0|0|2026-01-01T00:00:00|2026-01-01T00:05:03|303|1\n"
        }
    )
    executor = make_executor()
    item = executor.accounting_status("4242")
    assert (item["elapsed_s"], item["nodes"]) == (
        303,
        2,
    )  # the root row, not the batch step
    assert "ElapsedRaw,NNodes" in scheduler.calls("sacct")[0]
    # An older sacct line without the new columns still parses (no elapsed, no nodes).
    scheduler.set(**{"sacct.out": sacct_rows("4242")})
    executor = make_executor(query_interval=1)
    time.sleep(1.1)
    assert "elapsed_s" not in make_executor(query_interval=1).accounting_status("4242")


def test_the_runner_records_elapsed_seconds_and_nodes_on_the_finished_experiment(
    scheduler, harness, monkeypatch
):
    scheduler.set(
        **{
            "squeue.out": "",
            "sacct.out": "4242|COMPLETED|0:0|0|2026-01-01T00:00:00|2026-01-01T00:05:03|303|2\n",
        }
    )
    real_sleep = asyncio.sleep

    async def quick_sleep(_seconds):
        await real_sleep(0.01)

    monkeypatch.setattr(runner_module.asyncio, "sleep", quick_sleep)

    async def scenario():
        await harness.start()
        task = harness.runner._tasks[harness.exp["id"]]
        await asyncio.wait_for(task, 60)

    asyncio.run(scenario())
    meta = harness.record()["meta"]
    assert (meta["slurm_elapsed_s"], meta["slurm_nodes"]) == (303, 2)
    assert meta["slurm_finished_at"] == "2026-01-01T00:05:03+00:00"


def test_query_interval_defaults_to_180_seconds_and_is_validated(make_executor):
    assert make_executor().query_interval == 180
    assert make_executor(query_interval=7).query_interval == 7
    for bad in (0, 3601, "x"):
        with pytest.raises(ValueError, match="query_interval"):
            make_executor(query_interval=bad)


# ---------------------------------------------------------------- adversarial review (2026-12-13)


def test_review_two_servers_of_one_user_never_share_a_job_name(
    scheduler, tmp_path, python_path, lab_repo
):
    """Labels restart at 1.1 in each server; find_job must look for this server's job name only."""
    for instance in ("lab", "lab-hidden"):  # the spec's visible and hidden servers
        executor = slurm.SlurmExecutor(
            "local",
            {
                "git_repo_path": str(tmp_path / f"{instance}.git"),
                "remote_base": str(tmp_path / "jobs"),
                "python": python_path,
            },
            instance_id=instance,
        )
        assert submit(executor, lab_repo) == "4242"
        executor.find_job("1.1")
    in_scripts = [
        d.split("=", 1)[1] for d in scheduler.directives() if "--job-name=" in d
    ]
    searched = [c.split("--name=")[1].split()[0] for c in by_name(scheduler, "squeue")]
    assert len(set(in_scripts)) == 2
    assert searched == in_scripts  # find_job asks for exactly the name sbatch was given


def test_review_find_job_refuses_more_than_one_job_or_an_odd_id(
    scheduler, make_executor
):
    """Adopting the wrong job is worse than waiting: an ambiguous answer raises (and is retried)."""
    executor = make_executor()
    for answer in ("4242\n4343\n", "4242;touch /tmp/x\n", "4242_1\n"):
        scheduler.set(**{"squeue.byname": answer})
        with pytest.raises(RuntimeError, match="not one job"):
            executor.find_job("1.1")
    scheduler.set(
        **{"squeue.byname": "4242\n4242\n"}
    )  # one job listed twice is one job
    assert executor.find_job("1.1") == "4242"


def test_review_an_instance_id_that_could_add_a_directive_is_refused(tmp_path):
    with pytest.raises(ValueError, match="instance id"):
        slurm.SlurmExecutor(
            "local", {"remote_base": str(tmp_path)}, instance_id="x\n#SBATCH --qos=y"
        )


def test_review_sbatch_waits_for_its_rate_slot_without_holding_the_git_lock(
    scheduler, make_executor, lab_repo, monkeypatch
):
    """The wait can exceed the 120 s that another submission or clean-up waits for that lock."""
    executor = make_executor()
    lock = Path(executor._resolve_git_repo_path() + ".the-lab-lifecycle-lock")
    held_while_waiting = []
    real = slurm._take_slot

    def take_slot():
        held_while_waiting.append(lock.exists())
        real()

    monkeypatch.setattr(slurm, "_take_slot", take_slot)
    assert submit(executor, lab_repo) == "4242"
    assert held_while_waiting == [
        False
    ]  # the one scheduler command of a submission: sbatch


@pytest.mark.parametrize("mode", ["no_id", "timed_out"])
def test_review_an_sbatch_that_may_have_made_a_job_is_unconfirmed_not_failed(
    mode, scheduler, harness
):
    """rc 0 without a job id, or Slurm's "Socket timed out": keep the folder and settle by name."""
    scheduler.set(**{"sbatch.mode": mode})

    async def scenario():
        result = await harness.start()
        for task in harness.runner._tasks.values():
            task.cancel()
        return result

    assert asyncio.run(scenario()) == {"status": "running", "slurm_job_id": None}
    record = harness.record()
    assert record["status"] == "running"
    assert record["meta"]["slurm_submit"] == "unknown"
    base = Path(harness.resource.executor_config["remote_base"])
    assert list(base.glob(f"*/{harness.label}/wrapper.sh"))
    harness.runner._allocator.release.assert_not_called()


def take_slots_in_a_child(
    rate_file: Path, rate: str, n: int, timeout: float
) -> list[float]:
    """Take ``n`` slots in a fresh process; it is killed after ``timeout`` seconds."""
    code = (
        "import sys, time\nfrom the_lab.executors.slurm import _take_slot\n"
        "for _ in range(int(sys.argv[1])):\n    _take_slot(); print(time.time(), flush=True)\n"
    )
    env = {
        **os.environ,
        "THE_LAB_SLURM_RATE_FILE": str(rate_file),
        "THE_LAB_SLURM_RATE": rate,
    }
    done = subprocess.run(
        [sys.executable, "-c", code, str(n)],
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=True,
    )
    return [float(t) for t in done.stdout.split()]


@pytest.mark.parametrize("ahead", [3.0e7, float("inf")])
def test_review_a_time_from_a_clock_far_ahead_blocks_for_at_most_one_window(
    tmp_path, ahead
):
    """Another host's clock a year ahead (or a corrupt 'inf') must not stop every Slurm command."""
    rate = tmp_path / "rate"
    rate.write_text(f"{time.time() + ahead}\n")
    times = take_slots_in_a_child(rate, "1/1", 2, timeout=15)
    assert len(times) == 2 and times[1] - times[0] >= 1 - 0.15  # still one per window


def test_review_a_process_killed_while_holding_the_rate_lock_blocks_nobody(
    tmp_path, monkeypatch
):
    rate = tmp_path / "rate"
    code = (
        "import fcntl, os, signal, sys\nf = open(sys.argv[1], 'a')\n"
        "fcntl.flock(f, fcntl.LOCK_EX)\nos.kill(os.getpid(), signal.SIGKILL)\n"
    )
    assert (
        subprocess.run([sys.executable, "-c", code, str(rate)], check=False).returncode
        == -9
    )
    monkeypatch.setenv("THE_LAB_SLURM_RATE_FILE", str(rate))
    monkeypatch.setenv("THE_LAB_SLURM_RATE", "10/300")
    started = time.monotonic()
    slurm._take_slot()
    assert time.monotonic() - started < 1


def test_review_an_error_inside_the_shared_query_releases_its_lock(
    scheduler, make_executor, monkeypatch, tmp_path
):
    """_take_slot raising inside the per-key lock must not leave every later poll stuck."""
    monkeypatch.setenv("THE_LAB_SLURM_RATE_FILE", str(tmp_path / "rate"))
    monkeypatch.setenv("THE_LAB_SLURM_RATE", "bad")
    with pytest.raises(RuntimeError, match="must be set together"):
        make_executor().poll_status("101")
    monkeypatch.delenv("THE_LAB_SLURM_RATE")
    monkeypatch.delenv("THE_LAB_SLURM_RATE_FILE")
    scheduler.set(**{"squeue.out": squeue_rows("101")})
    answer = []
    poll = threading.Thread(
        target=lambda: answer.append(make_executor().poll_status("101")), daemon=True
    )
    poll.start()
    poll.join(30)
    assert answer == ["RUNNING"]


# ------------------------------------------------------------------ no requeue, a failed scancel is reported


def test_the_job_script_says_no_requeue_and_never_requeue(make_executor):
    """Slurm must not restart a lab job (a restart would run its trials again under the same ids)."""
    script = make_executor()._build_wrapper("1.1", "/j/1.1", "/j/1.1/worktree")
    directives = [line for line in script.splitlines() if line.startswith("#SBATCH")]
    assert "#SBATCH --no-requeue" in directives
    assert not [d for d in directives if d.endswith("--requeue")]


def failing_scancel(scheduler):
    """Make the fake ``scancel`` log its call and exit 1, as it does for a job it cannot cancel."""
    (scheduler.dir / "scancel").write_text(
        f'#!/bin/bash\necho "scancel $*" >> {scheduler.dir}/calls.log\necho "scancel: error: Kill job error" >&2\nexit 1\n'
    )


def test_cancel_raises_when_scancel_fails(scheduler, make_executor):
    failing_scancel(scheduler)
    with pytest.raises(RuntimeError, match="scancel"):
        make_executor().cancel("4242")
    assert scheduler.calls("scancel") == ["scancel 4242"]


def test_a_failed_scancel_leaves_the_experiment_running_and_the_route_answers_502(
    scheduler, harness, monkeypatch
):
    """runner.cancel must not mark an experiment cancelled whose job is still alive; the HTTP route says so."""
    from fastapi import HTTPException

    experiments = pytest.importorskip("the_lab.routes.experiments")
    deps = pytest.importorskip("the_lab.deps")
    harness.store.update_experiment(
        harness.exp["id"],
        status="running",
        meta={
            "slurm_job_id": "4242",
            "assigned_resource": "p",
            "git_branch": "main",
            "git_commit": "0" * 40,
        },
    )
    monkeypatch.setattr(
        "the_lab.queue.load_config", lambda repo_dir: ([harness.resource], None)
    )
    failing_scancel(scheduler)
    with pytest.raises(runner_module.CancelFailed):
        asyncio.run(harness.runner.cancel(harness.exp["id"]))
    assert harness.record()["status"] == "running"
    with deps.bindings.override(store=harness.store, runner=harness.runner):
        with pytest.raises(HTTPException) as caught:
            asyncio.run(experiments.cancel_experiment(harness.label))
    assert caught.value.status_code == 502
    (scheduler.dir / "scancel").write_text(  # a working scancel again
        f'#!/bin/bash\necho "scancel $*" >> {scheduler.dir}/calls.log\n'
    )
    assert (
        asyncio.run(harness.runner.cancel(harness.exp["id"]))["status"] == "cancelled"
    )
