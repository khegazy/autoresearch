"""Site test of the trial template on a real GPU node (proof S14 and S17 of the build plan).

Submits batches of trials as Slurm jobs through the patched the_lab.api, in the same way the
lab will: ``autoresearch.trial`` writes the trial folders and the job script, the_lab.api
wraps it, submits it and watches it, and each trial runs as an ``srun`` step that starts
``podman-hpc run``. Needs a Slurm site with GPU nodes, the trial image (``podman-hpc build``
and ``migrate``, see ``docs/design/trials.qmd``), the pinned install's Python, and the name
of the allocation in ``AUTORESEARCH_GPU_ALLOCATION`` (never written into the repository).
Run, from the repository root::

    source scripts/dev_env.sh
    PYTHONPATH=$PWD:$AUTORESEARCH_SCRATCH/vendor/the_lab.api-pinned:$AUTORESEARCH_SCRATCH/venvs/the_lab/lib/python3.12/site-packages \\
    AUTORESEARCH_GPU_ALLOCATION=<gpu-allocation> AUTORESEARCH_TRIAL_IMAGE=<trial image> \\
      uv run --no-sync python -m pytest -m site tests/site/test_trial_site.py -s

(the lab's environment first, for ``tests/conftest.py``; the pinned the_lab.api and its packages after it).

``test_s14`` submits one debug job of 4 trials (two probes, the test problem's baseline,
and a trial that is cancelled while it runs) and checks, one test per claim, what a trial
can reach. ``test_packed_vs_alone`` (S17; set ``AUTORESEARCH_RUN_PACKING=1``, it submits three
more jobs of up to 15 minutes) runs 4 baseline seeds packed on one node and 2 of them alone.
``test_s17_a_trial_past_its_memory_share...`` (set ``AUTORESEARCH_RUN_MEMORY=1``, one debug job of
10 minutes) checks that ``srun --mem`` kills a trial past its share and spares its sibling.
Scoring runs on the login node with ``AUTORESEARCH_SCORER_PYTHON`` (default: the lab's
development environment, which has torch) because the pinned install has no torch.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

slurm = pytest.importorskip("the_lab.executors.slurm")
runner_module = pytest.importorskip("the_lab.runner")
store_module = pytest.importorskip("the_lab.store")
queue_module = pytest.importorskip("the_lab.queue")
deps = pytest.importorskip("the_lab.deps")

# Run from the repository root with `python -m pytest`, so that `autoresearch` is importable.
from autoresearch import trial  # noqa: E402

ALLOCATION = os.environ.get("AUTORESEARCH_GPU_ALLOCATION")
pytestmark = [
    pytest.mark.site,
    pytest.mark.the_lab_api,
    pytest.mark.skipif(not ALLOCATION, reason="set AUTORESEARCH_GPU_ALLOCATION"),
    pytest.mark.skipif(shutil.which("sbatch") is None, reason="no Slurm"),
    pytest.mark.skipif(shutil.which("podman-hpc") is None, reason="needs podman-hpc"),
]

REPO = Path(trial.__file__).resolve().parents[1]
SCRATCH = Path(os.environ.get("AUTORESEARCH_SCRATCH", "/nonexistent"))
IMAGE = os.environ.get("AUTORESEARCH_TRIAL_IMAGE", "localhost/autoresearch-trial:wp5")
PODMAN_SCRATCH = SCRATCH / "podman"
SCORER_PYTHON = os.environ.get(
    "AUTORESEARCH_SCORER_PYTHON",
    str(SCRATCH / "venvs/wp6/bin/python"),  # must have torch
)
NODE_MEMORY_GIB = 224  # node_memory_gib of the Perlmutter site file (a whole-node job has 229802 MiB, measured 15 Dec 2026)
FLAGS = [
    "--network=none",
    "--gpu",
]  # containers.trial_flags of the Perlmutter site file
PYTHON = "/usr/local/bin/python"  # entry[0]: the image's Python
OUTPUTS = {
    "format": "npy",
    "files": ["prediction.npy"],
    "max_bytes": 2**31,
    "max_entries": 10_000,
    "max_depth": 8,
}
# Variables a trial container may hold: the image's own, HOME from the lab, and what podman-hpc
# and Slurm add for the GPU (measured, docs/sites/perlmutter.qmd).
ALLOWED_ENV = {
    "HOME", "HOSTNAME", "PATH", "LANG", "GPG_KEY", "PYTHON_SHA256", "PYTHON_VERSION", "container",
    "CUDA_VISIBLE_DEVICES", "ENABLE_GPU", "PODMANHPC_MODULES_DIR",
}  # fmt: skip
# Mount points a trial may have besides the system ones podman creates and the GPU libraries.
# /tmp is the bounded tmpfs of TRIAL_LIMITS (the image is read-only).
TRIAL_MOUNTS = {
    "/work",
    "/run/lab/inputs.json",
    "/opt/lab/run_trial.py",
    "/out",
    "/tmp",
}
SYSTEM_MOUNTS = ("/proc", "/sys", "/dev", "/usr/lib64/", "/usr/bin/nvidia-", "/etc/hosts", "/etc/hostname", "/etc/resolv.conf", "/run/.containerenv")  # fmt: skip


@pytest.fixture(scope="module")
def tmp_path():
    """A folder on scratch in place of pytest's: job folders must be visible on compute nodes."""
    root = SCRATCH / "tmp" / "site-tests"
    root.mkdir(parents=True, exist_ok=True)
    path = Path(tempfile.mkdtemp(dir=root))
    yield path
    shutil.rmtree(path, ignore_errors=True)


@pytest.fixture(scope="module")
def code_repo(tmp_path):
    """A git repository holding the test problem and the probe: the code that trials mount."""
    repo = tmp_path / "repo"
    shutil.copytree(
        REPO / "examples",
        repo / "examples",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    shutil.copy(Path(__file__).with_name("trial_probe.py"), repo / "trial_probe.py")
    (repo / ".the_lab").mkdir()
    (repo / ".the_lab" / "preamble.sh").write_text(
        "# lab-owned preamble (fixed content)\n"
    )
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
    }
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@localhost"]
    for args in (
        ["init", "-q", "-b", "main"],
        ["add", "examples", "trial_probe.py"],
        ["commit", "-qm", "code"],
    ):
        subprocess.run([*git, *args], check=True, capture_output=True, env=env)
    commit = subprocess.run(
        [*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True, env=env
    ).stdout.strip()
    return {"path": repo, "commit": commit}


def baseline(seed: int, steps: int = 40000) -> dict:
    """A trial of the test problem's baseline on the paper's case."""
    return {
        "entry": [PYTHON, "-m", "poisson1d.train"], "workdir": "examples", "seed": seed,
        "steps_key": "train.steps", "steps": steps, "outputs": OUTPUTS, "overrides": {},
    }  # fmt: skip


def probe(**overrides) -> dict:
    return {
        "entry": [PYTHON, "trial_probe.py"], "workdir": ".", "seed": 0, "steps_key": "steps", "steps": 1,
        "outputs": {**OUTPUTS, "files": []}, "overrides": overrides,
    }  # fmt: skip


def share_mib(trials: int) -> int:
    """MiB of one trial of a whole-node (not shared-QOS) job of ``trials`` trials: the ``srun --mem`` of its step.

    ``Submission.launch`` (autoresearch/submission.py) computes this inline as
    ``node_memory_gib * 1024 * node_share(trials) // trials``, with ``node_share`` = 1 here.
    """
    return NODE_MEMORY_GIB * 1024 // trials


def run_batch(
    tmp_path,
    code_repo,
    name: str,
    trials: dict[str, dict],
    minutes: int,
    during=None,
    flags: list[str] = FLAGS,
) -> dict:
    """Submit one batch through the_lab.api, wait for the job, and return what it left.

    ``trials`` maps trial ids to :func:`baseline` or :func:`probe` dictionaries. ``during``
    is called with ``{id: trial folder}`` every 5 s while the job runs (to cancel a trial).
    ``flags`` are the ``podman-hpc run`` flags of the trials (the site's, by default).
    Each trial's ``srun --mem`` is :func:`share_mib` of the number of trials.
    """
    base = tmp_path / name
    trials_dir, jobs = base / "trials", base / "jobs"
    trials_dir.mkdir(parents=True, mode=0o700)
    store = store_module.Store(code_repo["path"])
    idea = store.create_idea(name, [], "main")
    store.save_idea(idea)
    exp = store.create_experiment(
        idea["id"],
        name,
        meta={"git_branch": "main", "git_commit": code_repo["commit"]},
        trusted_meta=True,
    )
    job_dir = jobs / store.instance_id / exp["label"]
    for trial_id, spec in trials.items():
        paths = {  # host places the container must not see: probes look for them
            "probe.path1": job_dir, "probe.path2": trials_dir, "probe.path3": trials_dir / "lab.sock",
            "probe.path4": jobs, "probe.path5": base,
            **{f"probe.path_{o.replace('-', '_')}": trials_dir / o for o in trials if o != trial_id},
        }  # fmt: skip
        overrides = (
            {k: str(v) for k, v in paths.items()}
            if spec["entry"][1] == "trial_probe.py"
            else {}
        )
        trial.write_inputs(
            trials_dir, trial_id, template="site", image=IMAGE, seed_key="seed",
            **{**spec, "overrides": {**overrides, **spec["overrides"]}},
        )  # fmt: skip
    script = trial.build_script(
        trials_dir, list(trials), batch_id=f"B-{name}", job_python=sys.executable,
        podman_scratch=PODMAN_SCRATCH, memory_mib=share_mib(len(trials)), flags=flags, gpus_per_node=4,
    )  # fmt: skip
    script_path = code_repo["path"] / exp["script"]
    script_path.parent.mkdir(parents=True, exist_ok=True)
    script_path.write_text(deps._wrap_script(script))  # what the create route does
    resource = queue_module.Resource(
        name="gpu-debug", kind="slurm", unit_kind="gpu", capacity=4,
        executor_config={
            "ssh_host": "local", "account": ALLOCATION, "qos": "debug", "constraint": "gpu",
            "time": f"00:{minutes:02d}:00", "python": sys.executable, "query_interval": 30,
            "git_repo_path": str(base / "bare.git"), "remote_base": str(jobs),
        },
    )  # fmt: skip
    os.environ.update(
        THE_LAB_SLURM_RATE_FILE=str(tmp_path / "rate"), THE_LAB_SLURM_RATE="10/300"
    )
    runner = runner_module.ExperimentRunner(store)
    folders = {i: trials_dir / i for i in trials}
    # A real Unix socket where a lab socket might be: the trials must not find it.
    lab_socket = socket.socket(socket.AF_UNIX)
    lab_socket.bind(str(trials_dir / "lab.sock"))
    lab_socket.listen()
    job_id = None

    async def scenario():
        nonlocal job_id
        await runner.reattach_running()
        result = await runner._start_slurm(
            exp["label"], exp, resource, [0, 1, 2, 3][: max(len(trials), 1)], {}
        )
        assert result["status"] == "running", result
        job_id = result["slurm_job_id"]
        deadline = time.monotonic() + (minutes + 25) * 60
        while time.monotonic() < deadline:
            await asyncio.sleep(5)
            if during:
                during(folders)
            status = store.get_experiment(exp["label"])["status"]
            if status != "running":
                return status
        return "timeout"

    began = time.monotonic()
    try:
        status = asyncio.run(scenario())
    finally:
        if job_id:
            subprocess.run(
                ["scancel", job_id], capture_output=True
            )  # no-op once finished
        lab_socket.close()
    record = store.get_experiment(exp["label"])
    log = next(jobs.glob("**/script.log"), None)
    return {
        "status": status, "record": record, "folders": folders, "wall_s": time.monotonic() - began,
        "script_log": log.read_text() if log else "", "script": script,
    }  # fmt: skip


def read_json(path: Path) -> dict:
    return json.loads(path.read_text())


def score(out_dir: Path) -> float:
    """Relative L2 error of a finished baseline trial, computed on the login node."""
    done = subprocess.run(
        [SCORER_PYTHON, "-m", "poisson1d.score", str(out_dir)], capture_output=True, text=True, check=True,
        cwd=REPO / "examples", env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(REPO / "examples")},
    )  # fmt: skip
    return json.loads(done.stdout)["rel_l2"]


# --- S14: one job, four trials ---------------------------------------------------------------


@pytest.fixture(scope="module")
def s14(tmp_path, code_repo):
    """One job: probes T-1 and T-2, the baseline T-3, a sleeper T-4 that the test cancels."""
    cancelled = []

    def cancel_when_running(folders):
        if not cancelled and (folders["T-4"] / "out" / "sleeping").exists():
            (folders["T-4"] / "cancel").touch()
            cancelled.append(time.monotonic())

    trials = {
        "T-1": probe(),
        "T-2": probe(),
        "T-3": baseline(0, steps=2000),
        "T-4": probe(**{"probe.sleep": 3600}),
    }
    result = run_batch(
        tmp_path, code_repo, "s14", trials, minutes=15, during=cancel_when_running
    )
    result["cancelled_at"] = cancelled[0] if cancelled else None
    print(f"\nS14 job: status={result['status']} wall={result['wall_s']:.0f}s")
    return result


def probe_report(s14, trial_id: str) -> dict:
    return read_json(s14["folders"][trial_id] / "out" / "probe.json")


def test_s14_job_completes_and_every_trial_has_its_state_files(s14):
    assert s14["status"] == "completed", s14["record"].get("error")
    # the_lab.api reads the script's last JSON line as the result and removes it from script.log
    assert s14["record"]["metrics"]["trials"] == 4, s14["record"]["metrics"]
    assert (
        "Error:" not in s14["script_log"]
    )  # the runner fails a job on such a line (spec. Sec. 4.1)
    for trial_id, folder in s14["folders"].items():
        started, exit_ = read_json(folder / "started"), read_json(folder / "exit")
        assert set(started) == {"at", "host"} and set(exit_) == {
            "at",
            "exit_code",
            "elapsed_s",
        }
        assert (folder / "stdout.log").is_file() and (folder / "stderr.log").is_file()
        print(
            f"  {trial_id}: exit_code={exit_['exit_code']} elapsed={exit_['elapsed_s']}s host={started['host']}"
        )
    assert [
        read_json(s14["folders"][t] / "exit")["exit_code"]
        for t in ("T-1", "T-2", "T-3")
    ] == [0, 0, 0]


def test_s14_trials_run_a_real_gpu_computation(s14):
    """Both probes ran a matrix product on a GPU, and the baseline trained on one."""
    x = [
        [float(i * 64 + j) for j in range(64)] for i in range(64)
    ]  # arange(4096).reshape(64, 64)
    expected = sum(
        sum(row[j] for row in x) * sum(x[j]) for j in range(64)
    )  # sum(x @ x)
    for t in ("T-1", "T-2"):
        gpu = probe_report(s14, t)["gpu"]
        assert gpu["count"] == 1 and "A100" in gpu["name"]
        assert math.isclose(gpu["matmul_sum"], expected, rel_tol=1e-4)
    result = read_json(s14["folders"]["T-3"] / "out" / "result.json")
    assert result["device"].startswith("cuda") and result["steps"] == 2000
    assert (s14["folders"]["T-3"] / "out" / "prediction.npy").is_file()
    print(
        f"  baseline: {result['iteration_time_s'] * 1e3:.2f} ms/iteration, rel_l2={score(s14['folders']['T-3'] / 'out'):.3g}"
    )


def test_s14_the_working_evaluators_checks_are_finite_on_a_real_prediction(s14):
    """Package D (spec Sec. 5.5.2, Sec. 3.4 ``checks``): the residual and boundary checks of ``poisson1d.score.evaluate`` on a baseline's GPU prediction."""
    code = "import json, sys, numpy as np; from poisson1d.score import evaluate; print(json.dumps(evaluate({'prediction.npy': np.load(sys.argv[1])}, {'overrides': {}})))"  # fmt: skip
    done = subprocess.run(
        [SCORER_PYTHON, "-c", code, str(s14["folders"]["T-3"] / "out" / "prediction.npy")], capture_output=True, text=True, check=True,
        cwd=REPO / "examples", env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(REPO / "examples")},
    )  # fmt: skip
    got = json.loads(done.stdout)
    assert set(got["checks"]) == {"residual_rel_l2", "boundary_error"}
    assert all(math.isfinite(v) and v > 0 for v in got["checks"].values()), (
        got
    )  # a trained network is not the exact solution
    print(f"  baseline checks: {got['checks']}")


def test_s14_each_trial_sees_only_its_own_gpu(s14):
    """Two steps of one job: one visible GPU each, and they are different devices."""
    reports = [probe_report(s14, t)["gpu"] for t in ("T-1", "T-2")]
    assert [r["count"] for r in reports] == [1, 1]
    assert reports[0]["uuid"] != reports[1]["uuid"]
    hosts = {read_json(s14["folders"][t] / "started")["host"] for t in ("T-1", "T-2")}
    assert len(hosts) == 1  # packed on one node


def test_s14_no_network(s14):
    for t in ("T-1", "T-2"):
        r = probe_report(s14, t)
        assert r["dns"] == "gaierror"
        assert all(v != "open" for v in r["tcp"].values()), r["tcp"]
        assert r["interfaces"] == ["lo"] and r["default_routes"] == 0


def test_s14_no_lab_or_host_folders_are_visible(s14):
    for t in ("T-1", "T-2"):
        r = probe_report(s14, t)
        assert not any(r["exists"].values()), r[
            "exists"
        ]  # /global, /pscratch, job, trials, siblings, socket
        assert (
            r["sockets"] == []
        )  # no Unix socket anywhere in the container's file system
        mounts = {
            m["point"]
            for m in r["mounts"]
            if not m["point"].startswith(SYSTEM_MOUNTS) and m["point"] != "/"
        }
        assert mounts == TRIAL_MOUNTS, mounts
        assert r["out_listing"] == [
            "probe_write"
        ]  # its own folder only: nothing of the other trials


def test_s14_only_out_is_writable_and_the_environment_is_clean(s14):
    for t in ("T-1", "T-2"):
        r = probe_report(s14, t)
        assert r["writable"] == {
            "/work/probe_write": "EROFS", "/run/lab/inputs.json": "EROFS", "/opt/lab/run_trial.py": "EROFS",
            "/out/probe_write": "writable", "/tmp/probe_write": "writable",
            "/probe_write": "EROFS",  # the image is read-only (TRIAL_LIMITS)
        }  # fmt: skip
        assert set(r["env"]) <= ALLOWED_ENV, sorted(set(r["env"]) - ALLOWED_ENV)
        assert r["processes"] == 1


def test_s14_kernel_walls_hold_and_gpus_are_walled_by_the_device_cgroup(s14):
    """TRIAL_LIMITS reach the trial (podman-hpc alone gives Seccomp 0 and capabilities),
    and a trial that drops CUDA_VISIBLE_DEVICES still reaches only its own GPU."""
    for t in ("T-1", "T-2"):
        w = probe_report(s14, t)["walls"]
        assert (w["seccomp"], w["cap_eff"], w["no_new_privs"]) == (
            "2",
            "0000000000000000",
            "1",
        ), w
        assert w["nested_userns"] in ("EPERM", "EINVAL", "ENOSPC"), w
        assert list(w["gpu_devices"].values()).count("opened") == 1, w["gpu_devices"]
        assert w["gpus_without_cuda_visible_devices"] == "1", w


def test_s14_a_cancelled_trial_stops_and_its_siblings_finish(s14):
    sleeper = s14["folders"]["T-4"]
    assert s14["cancelled_at"] is not None and (sleeper / "cancel").exists()
    exit_ = read_json(sleeper / "exit")
    assert (
        exit_["exit_code"] != 0 and exit_["elapsed_s"] < 600
    )  # not the 3600 s it asked for
    assert all(
        read_json(s14["folders"][t] / "exit")["exit_code"] == 0
        for t in ("T-1", "T-2", "T-3")
    )


# --- S17: packed against alone ---------------------------------------------------------------


@pytest.mark.skipif(
    not os.environ.get("AUTORESEARCH_RUN_PACKING"),
    reason="set AUTORESEARCH_RUN_PACKING=1 (three more jobs)",
)
def test_packed_vs_alone(tmp_path, code_repo):
    """The same seeds on a full node of 4 trials and alone on a node: scores and run times."""
    packed = run_batch(
        tmp_path,
        code_repo,
        "packed",
        {f"T-{s}": baseline(s) for s in range(4)},
        minutes=15,
    )
    alone = [
        run_batch(tmp_path, code_repo, f"alone{s}", {f"T-{s}": baseline(s)}, minutes=15)
        for s in (0, 1)
    ]
    rows = []
    for s, a in zip((0, 1), alone, strict=True):
        p_out, a_out = (
            packed["folders"][f"T-{s}"] / "out",
            a["folders"][f"T-{s}"] / "out",
        )
        rows.append({
            "seed": s,
            "packed_rel_l2": score(p_out), "alone_rel_l2": score(a_out),
            "packed_ms_per_it": read_json(p_out / "result.json")["iteration_time_s"] * 1e3,
            "alone_ms_per_it": read_json(a_out / "result.json")["iteration_time_s"] * 1e3,
            "packed_elapsed_s": read_json(p_out.parent / "exit")["elapsed_s"],
            "alone_elapsed_s": read_json(a_out.parent / "exit")["elapsed_s"],
            "bit_identical": (p_out / "prediction.npy").read_bytes() == (a_out / "prediction.npy").read_bytes(),
        })  # fmt: skip
    print("\nPACKING " + json.dumps(rows, indent=1))
    for row in rows:
        assert (
            row["bit_identical"]
            or abs(math.log(row["packed_rel_l2"] / row["alone_rel_l2"])) < 0.05
        )


@pytest.fixture(scope="module")
def memory(tmp_path, code_repo):
    """One debug job of 2 whole-node trials under ``srun --mem``: A touches 1.5 times its share, B sleeps.

    Returns the measurements as a dictionary, also printed and written to
    ``<scratch>/tmp/site-tests/memory.json``: per trial the ``exit`` record, the GiB touched,
    and the cgroup limits (``memory.max``, ``pids.max``) the trial saw; and the log files podman-hpc left under the
    podman scratch (``conmon``'s ``ctr.log``) while the job ran and after it (the container
    is started with ``--rm``, so the log may exist only while it runs).
    """
    share_gib = share_mib(2) // 1024  # the share run_batch gives each of the 2 trials
    logs_seen, last_scan = {}, [0.0]

    def list_logs(since: float) -> dict[str, int]:
        """Log files under the podman scratch changed since ``since`` (epoch s): path relative to it -> bytes."""
        done = subprocess.run(  # exit status 1 for folders it may not read (rootless storage) is not an error
            ["find", str(PODMAN_SCRATCH), "-type", "f", "-name", "*.log", "-newermt", f"@{int(since)}", "-printf", "%P\t%s\n"],
            capture_output=True, text=True, timeout=300,
        )  # fmt: skip
        return {
            p: int(n)
            for p, n in (line.split("\t") for line in done.stdout.splitlines())
        }

    def watch_logs(_folders):
        if time.monotonic() - last_scan[0] > 15:
            logs_seen.update(
                {p: max(n, logs_seen.get(p, 0)) for p, n in list_logs(started).items()}
            )
            last_scan[0] = time.monotonic()

    started = time.time()
    trials = {
        "T-A": probe(**{"probe.allocate_gib": share_gib * 3 // 2}),
        "T-B": probe(**{"probe.allocate_gib": 2, "probe.sleep": 60}),
    }
    result = run_batch(
        tmp_path, code_repo, "memory", trials, minutes=10, during=watch_logs
    )
    data = {
        "status": result["status"],
        "share_mib": share_mib(2),
        "share_gib": share_gib,
        "trials": {},
    }
    for trial_id, folder in result["folders"].items():
        out, exit_file = folder / "out", folder / "exit"
        gib, limits = out / "allocated_gib", out / "cgroup_limits.json"
        data["trials"][trial_id] = {
            "exit": read_json(exit_file) if exit_file.exists() else None,
            "allocated_gib": int(gib.read_text()) if gib.exists() else 0,
            "cgroup_limits": read_json(limits) if limits.exists() else None,  # pids.max: recorded, not asserted yet
            "files": sorted(os.listdir(out)),
        }  # fmt: skip
    data["podman_logs_during_job"], data["podman_logs_after_job"] = (
        logs_seen,
        list_logs(started),
    )
    (tmp_path.parent / "memory.json").write_text(json.dumps(data, indent=1))
    print("\nMEMORY " + json.dumps(data, indent=1))
    return data


@pytest.mark.skipif(
    not os.environ.get("AUTORESEARCH_RUN_MEMORY"),
    reason="set AUTORESEARCH_RUN_MEMORY=1 (one more job)",
)
def test_s17_a_trial_past_its_memory_share_is_killed_alone_and_its_sibling_finishes(
    memory,
):
    """``srun --mem`` is a wall inside a Slurm step: A is OOM-killed at its share, B finishes (plan item 14).

    Measured on Perlmutter, 15 Dec 2026: podman's ``--memory`` is ignored in a step, ``srun --mem`` is
    enforced (``sacct`` state ``OUT_OF_MEMORY``). ``run_step`` records ``srun``'s own exit code, which
    is nonzero when Slurm kills the step.
    """
    a, b = memory["trials"]["T-A"], memory["trials"]["T-B"]
    assert b["exit"] is not None and b["exit"]["exit_code"] == 0, b
    assert "slept" in b["files"], b["files"]
    assert a["exit"] is not None and a["exit"]["exit_code"] != 0, (
        a
    )  # srun's code after Slurm's OOM kill
    assert "allocation_complete" not in a["files"], a["files"]
    assert a["allocated_gib"] <= memory["share_gib"] + 1, a[
        "allocated_gib"
    ]  # one chunk of 1 GiB
