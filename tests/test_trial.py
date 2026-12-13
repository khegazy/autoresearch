"""Tests of the trial template (``autoresearch/trial.py``) that need no GPU and no Slurm.

Slurm and podman-hpc are replaced by two fake programs on ``PATH``: the fake ``srun`` applies
``--export`` the way Slurm does (the step sees only those variables) and runs the command,
and the fake ``podman-hpc`` records its argument list and environment, then plays the part of
the container by running the launcher on the mounted folders. The real thing is checked on a
GPU node by ``tests/site/test_trial_site.py``.
"""

import ast
import itertools
import json
import os
import pwd
import re
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest
from autoresearch import trial

REPO = Path(trial.__file__).resolve().parents[1]
OUTPUTS = {"format": "npy", "files": ["prediction.npy"], "max_bytes": 2**31}
FLAGS = ["--network=none", "--gpu"]
USER = pwd.getpwuid(os.getuid()).pw_name

FAKE_SRUN = f"""#!{sys.executable}
import json, os, sys
a = sys.argv[1:]
env, i = {{}}, 0
while a[i].startswith("--"):  # srun's own options end at the first word that is not one
    if a[i].startswith("--export="):
        env = dict(p.split("=", 1) for p in a[i][9:].split(","))
    i += 1
with open("@LOG@/srun.log", "a") as f:
    f.write(json.dumps(a[:i]) + "\\n")
cmd = a[i:]
if os.path.basename(cmd[0]) == "podman-hpc":
    cmd[0] = "@PODMAN@"
os.execve(cmd[0], cmd, env)
"""

FAKE_PODMAN = f"""#!{sys.executable}
import json, os, signal, sys, time
sys.path.insert(0, {str(REPO)!r})
from autoresearch import trial
log, argv = "@LOG@", sys.argv[1:]
with open(f"{{log}}/podman_{{time.time_ns()}}.json", "w") as f:
    json.dump({{"argv": argv, "env": sorted(os.environ), "cuda": os.environ.get("CUDA_VISIBLE_DEVICES")}}, f)
if argv[0] == "kill":  # the "container" is the process that ran the launcher
    os.kill(int(open(f"{{log}}/pid_{{argv[1]}}").read()), signal.SIGKILL)
    sys.exit(0)
mounts, it = {{}}, iter(argv)
for a in it:
    if a == "-v":
        src, dst = next(it).split(":")[:2]
        mounts[dst] = src
    elif a in ("--name", "--workdir"):
        value = next(it)
        name, workdir = (value, None) if a == "--name" else (name, value)
open(f"{{log}}/pid_{{name}}", "w").write(str(os.getpid()))
os.chdir(mounts[trial.WORK] + workdir.removeprefix(trial.WORK))
trial.launch(inputs=mounts[trial.INPUTS], out=mounts[trial.OUT])
"""

STUB_ENTRY = """\
import json, sys, time
args = dict(a.split("=", 1) for a in sys.argv[1:])
out = args["hydra.run.dir"]
open(out + "/args.json", "w").write(json.dumps(sys.argv[1:]))
if "sleep" in args:
    open(out + "/sleeping", "w").close()
    time.sleep(float(args["sleep"]))
"""


@pytest.fixture
def lab(tmp_path, monkeypatch):
    """A trials folder, a code folder holding a stub entry point, and the two fakes first on PATH."""
    bin_dir, log = tmp_path / "bin", tmp_path / "log"
    code, trials, scratch = tmp_path / "code", tmp_path / "trials", tmp_path / "podman"
    for d in (bin_dir, log, code, trials, scratch):
        d.mkdir()
    for name, text in (("srun", FAKE_SRUN), ("podman-hpc", FAKE_PODMAN)):
        (bin_dir / name).write_text(
            text.replace("@LOG@", str(log)).replace(
                "@PODMAN@", str(bin_dir / "podman-hpc")
            )
        )
        (bin_dir / name).chmod(0o755)
    (code / "stub.py").write_text(STUB_ENTRY)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    return {"code": code, "trials": trials, "scratch": scratch, "log": log}


def make_trial(lab, trial_id="T-000001", **kw):
    kw = {
        "template": "stub", "image": "localhost/img:tag", "entry": [sys.executable, "stub.py"],
        "seed_key": "seed", "seed": 3, "steps_key": "steps", "steps": 10, "outputs": OUTPUTS,
        "overrides": {"model": "big", "lr": 0.001}, **kw,
    }  # fmt: skip
    return trial.write_inputs(lab["trials"], trial_id, **kw)


def script_for(lab, ids):
    return trial.build_script(
        lab["trials"], ids, batch_id="B-000045", job_python=sys.executable,
        podman_scratch=lab["scratch"], flags=FLAGS, gpus_per_node=4,
    )  # fmt: skip


# --- overrides -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "key, value, text",
    [
        ("lr", 0.001, "lr=0.001"), ("lr", 1e-05, "lr=1e-05"), ("n", 7, "n=7"),
        ("flag", True, "flag=true"), ("flag", False, "flag=false"),
        ("model", "fourier_multi", "model=fourier_multi"), ("+model.sigma", 5, "+model.sigma=5"),
        ("path", "/data/x-1.5", "path=/data/x-1.5"),
    ],
)  # fmt: skip
def test_scalar_overrides_render_as_hydra_arguments(key, value, text):
    assert trial.override_arg(key, value) == text


@pytest.mark.parametrize(
    "key, value",
    [
        ("a", [1, 2]), ("a", {"b": 1}), ("a", None), ("a", float("nan")), ("a", float("inf")),
        ("a", "two words"), ("a", "x;rm -rf ~"), ("a", "$(touch /tmp/x)"), ("a", "${oc.env:HOME}"),
        ("a", "1,2"), ("a", "[1,2]"), ("a", "'q'"), ("a", "a\nb"), ("a", "x=y"), ("a", ""),
        ("a b", 1), ("a=b", 1), ("1a", 1), ("", 1), ("a;b", 1), ("a.", 1), ("++a", 1), ("~a", 1),
    ],
)  # fmt: skip
def test_non_scalar_and_unsafe_overrides_are_refused(key, value):
    with pytest.raises(ValueError):
        trial.override_arg(key, value)


# --- the trial folder and inputs.json -----------------------------------------------------


def test_write_inputs_makes_the_folder_and_round_trips(lab):
    folder = make_trial(lab, workdir="examples")
    assert folder == lab["trials"] / "T-000001"
    assert sorted(p.name for p in folder.iterdir()) == ["inputs.json", "out"]
    assert folder.stat().st_mode & 0o777 == 0o700 and (folder / "out").is_dir()
    assert json.loads((folder / "inputs.json").read_text()) == {
        "template": "stub", "image": "localhost/img:tag", "entry": [sys.executable, "stub.py"],
        "workdir": "examples", "overrides": {"model": "big", "lr": 0.001},
        "seed_key": "seed", "seed": 3, "steps_key": "steps", "steps": 10, "outputs": OUTPUTS,
    }  # fmt: skip
    assert not list(
        lab["trials"].glob("**/*.tmp.*")
    )  # the durable write left no temporary file


def test_a_trial_id_is_never_reused(lab):
    make_trial(lab)
    with pytest.raises(FileExistsError):
        make_trial(lab)


@pytest.mark.parametrize(
    "change",
    [
        {"trial_id": "../escape"}, {"trial_id": "a/b"}, {"trial_id": ""}, {"image": "img; rm"}, {"image": "--privileged"},
        {"entry": ["python", "x"]}, {"entry": []}, {"entry": [sys.executable, 3]},
        {"seed": -1}, {"seed": True}, {"seed": 1.5}, {"steps": 0}, {"steps": "10"},
        {"outputs": {"format": "npy"}}, {"workdir": "/abs"}, {"workdir": "../up"},
        {"workdir": "a/../../b"}, {"overrides": {"lr": [1]}}, {"overrides": {"hydra.run.dir": "x"}},
        {"overrides": {"seed": 1}}, {"overrides": {"+steps": 1}}, {"seed_key": "a b"},
    ],
)  # fmt: skip
def test_write_inputs_refuses_bad_fields_and_leaves_nothing(lab, change):
    with pytest.raises(ValueError):
        make_trial(lab, **change)
    assert list(lab["trials"].iterdir()) == []


@pytest.mark.parametrize(
    "key", ["model._target_", "_target_", "+optim._target_", "hydra.run.dir", "hydra.job.chdir", "hydra",
            "trainer.steps_extra", "other", "seed", "trainer.steps"],
)  # fmt: skip
def test_an_agents_overrides_are_limited_to_the_templates_globs(lab, key):
    with pytest.raises(ValueError):
        make_trial(
            lab, overrides={key: 1}, overridable=["model.*", "optim.*", "model", "lr"],
            seed_key="seed", steps_key="trainer.steps",
        )  # fmt: skip
    assert list(lab["trials"].iterdir()) == []


def test_an_agents_allowed_overrides_pass_and_the_lab_may_set_a_target(lab):
    make_trial(
        lab,
        "T-000001",
        overrides={"model": "big", "+model.sigma": 5},
        overridable=["model", "model.*"],
    )
    make_trial(
        lab, "T-000002", overrides={"model._target_": "pkg.Net"}
    )  # lab-launched kind


# --- the job script ------------------------------------------------------------------------


def test_job_script_is_exactly_one_supervised_step_per_trial(lab):
    make_trial(lab, "T-000001")
    make_trial(lab, "T-000002")
    script = script_for(lab, ["T-000001", "T-000002"])
    trials, py, mod = lab["trials"], sys.executable, Path(trial.__file__).resolve()
    step = f'{py} -I {mod} step "$code"'
    tail = f"{lab['scratch']} --network=none --gpu"
    assert script == textwrap.dedent(
        f"""\
        #!/bin/bash
        code="$(pwd -P)"
        cd {trials} || exit 1
        {step} {trials}/T-000001 {tail} > T-000001/stdout.log 2> T-000001/stderr.log &
        {step} {trials}/T-000002 {tail} > T-000002/stdout.log 2> T-000002/stderr.log &
        wait
        echo '{{"lab_batch": "B-000045", "trials": 2}}'
        exit 0
        """
    )
    # the_lab.api hoists lines that start with `export` above its preamble: there must be none.
    assert not any(line.lstrip().startswith("export") for line in script.splitlines())


def test_no_agent_string_reaches_the_job_script_or_the_argument_list(lab):
    folder = make_trial(
        lab, overrides={"model": "agentchoice", "note": "agent-string-42"}
    )
    script = script_for(lab, ["T-000001"])
    argv = trial.step_command(lab["code"], folder, lab["scratch"], FLAGS, "n")
    for text in (script, "\n".join(argv)):
        assert "agentchoice" not in text and "agent-string-42" not in text


@pytest.mark.parametrize(
    "kwargs",
    [
        {"trial_ids": []}, {"trial_ids": ["T-1"] * 2}, {"trial_ids": [f"T-{i}" for i in range(5)]},
        {"trial_ids": ["T-1; rm -rf ~"]}, {"trial_ids": ["../T-1"]}, {"batch_id": "B 1"},
        {"batch_id": "B';ls;'"}, {"flags": ["--gpu; ls"]}, {"flags": ["$(id)"]},
        {"job_python": "python3"}, {"job_python": "/bin/py thon"}, {"podman_scratch": Path("rel/dir")},
    ],
)  # fmt: skip
def test_build_script_refuses_what_a_shell_could_misread(lab, kwargs):
    args = {
        "trial_ids": ["T-000001"], "batch_id": "B-1", "job_python": sys.executable,
        "podman_scratch": lab["scratch"], "flags": FLAGS,
    }  # fmt: skip
    with pytest.raises(ValueError):
        trial.build_script(lab["trials"], gpus_per_node=4, **{**args, **kwargs})


def test_the_podman_command_has_exactly_the_expected_flags_and_mounts(lab):
    folder = make_trial(lab, workdir="examples")
    argv = trial.step_command(lab["code"], folder, lab["scratch"], FLAGS, "name-1")
    launcher = Path(trial.__file__).resolve()
    i = argv.index("run") - 1  # argv[i] is the podman-hpc executable
    srun, podman = argv[:i], argv[i:]
    assert srun[0].endswith("srun") and podman[0].endswith("podman-hpc")
    assert srun[1:] == [
        "--ntasks=1", "--nodes=1", "--gpus=1", "--exact",
        f"--export=PATH=/usr/bin:/bin,HOME={lab['scratch']},SCRATCH={lab['scratch']},USER={USER}",
    ]  # fmt: skip
    assert podman[1:] == [
        "run", "--rm", "--name", "name-1", "--network=none", "--gpu",
        "-e", "HOME=/tmp", "-e", "CUDA_VISIBLE_DEVICES", "--workdir", "/work/examples",
        "-v", f"{lab['code']}:/work:ro",
        "-v", f"{folder}/inputs.json:/run/lab/inputs.json:ro",
        "-v", f"{launcher}:/opt/lab/run_trial.py:ro",
        "-v", f"{folder}/out:/out",
        "localhost/img:tag", sys.executable, "/opt/lab/run_trial.py",
    ]  # fmt: skip
    text = "\n".join(argv)
    for forbidden in (
        "private",
        ".sock",
        "--privileged",
        "--network=host",
        "--pid=host",
        "--env-file",
    ):
        assert forbidden not in text
    mounts = [a for prev, a in itertools.pairwise(argv) if prev == "-v"]
    assert len(mounts) == 4 and [m for m in mounts if not m.endswith(":ro")] == [
        f"{folder}/out:/out"
    ]


# --- running a batch with the fakes --------------------------------------------------------


def test_a_batch_runs_end_to_end_with_a_cleaned_environment(lab, monkeypatch):
    ids = ["T-000001", "T-000002"]
    folders = [
        make_trial(lab, i, entry=[sys.executable, "stub.py"], workdir=".") for i in ids
    ]
    monkeypatch.setenv("MOUNT_HOME", "1")  # podman-hpc mounts home from this variable
    monkeypatch.setenv("SECRET_TOKEN", "must-not-leak")
    script = lab["code"].parent / "job.sh"
    script.write_text(script_for(lab, ids))
    done = subprocess.run(
        ["bash", str(script)],
        cwd=lab["code"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert done.stdout.splitlines()[-1] == '{"lab_batch": "B-000045", "trials": 2}'
    for folder in folders:
        started, exit_ = (
            json.loads((folder / n).read_text()) for n in ("started", "exit")
        )
        assert set(started) == {"at", "host"} and set(exit_) == {
            "at",
            "exit_code",
            "elapsed_s",
        }
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", started["at"])
        assert exit_["exit_code"] == 0 and exit_["elapsed_s"] >= 0
        argv = json.loads((folder / "out" / "args.json").read_text())
        assert argv == [
            "model=big",
            "lr=0.001",
            "seed=3",
            "steps=10",
            f"hydra.run.dir={folder / 'out'}",
        ]
        assert (folder / "stdout.log").is_file() and (folder / "stderr.log").is_file()
    # One srun step per trial, each with one GPU; podman-hpc saw only the four cleaned variables
    # (the fake srun applies --export like Slurm).
    steps = [
        json.loads(line) for line in (lab["log"] / "srun.log").read_text().splitlines()
    ]
    assert len(steps) == 2 and all("--gpus=1" in s and "--exact" in s for s in steps)
    calls = [json.loads(p.read_text()) for p in lab["log"].glob("podman_*.json")]
    assert len(calls) == 2
    for call in calls:
        assert set(call["env"]) - {"LC_CTYPE"} == {
            "PATH",
            "HOME",
            "SCRATCH",
            "USER",
        }  # LC_CTYPE: Python's own


def test_a_failing_trial_is_recorded_and_does_not_fail_the_batch(lab):
    (lab["code"] / "stub.py").write_text("import sys; sys.exit(7)\n")
    folder = make_trial(lab)
    script = lab["code"].parent / "job.sh"
    script.write_text(script_for(lab, ["T-000001"]))
    subprocess.run(
        ["bash", str(script)], cwd=lab["code"], check=True, capture_output=True
    )
    assert json.loads((folder / "exit").read_text())["exit_code"] == 7


def test_a_trial_cancelled_before_its_step_is_skipped(lab):
    folder = make_trial(lab)
    (folder / "cancel").touch()
    assert trial.run_step(lab["code"], folder, lab["scratch"], FLAGS) is None
    assert not (folder / "started").exists() and not (folder / "exit").exists()


def test_cancelling_a_running_trial_kills_its_container_and_not_its_siblings(
    lab, monkeypatch
):
    monkeypatch.setattr(
        trial, "HOST_PATH", f"{lab['code'].parent / 'bin'}:/usr/bin:/bin"
    )
    sleeper, sibling = (
        make_trial(lab, "T-000001", overrides={"sleep": 60}),
        make_trial(lab, "T-000002", overrides={"sleep": 1}),
    )
    results = {}
    threads = [
        threading.Thread(target=lambda f=f: results.setdefault(f.name, trial.run_step(lab["code"], f, lab["scratch"], FLAGS, poll_s=0.2)))
        for f in (sleeper, sibling)
    ]  # fmt: skip
    for t in threads:
        t.start()
    deadline = time.monotonic() + 30
    while not (sleeper / "out" / "sleeping").exists() and time.monotonic() < deadline:
        time.sleep(0.1)
    (sleeper / "cancel").touch()
    for t in threads:
        t.join(timeout=30)
    assert not any(t.is_alive() for t in threads)
    assert (
        results["T-000001"] == -9 and results["T-000002"] == 0
    )  # killed; sibling finished normally
    assert json.loads((sleeper / "exit").read_text())["exit_code"] == -9
    kills = [
        c
        for p in lab["log"].glob("podman_*.json")
        if (c := json.loads(p.read_text()))["argv"][0] == "kill"
    ]
    assert len(kills) == 1 and kills[0]["argv"][1].startswith("T-000001-")


# --- the launcher inside the container -----------------------------------------------------


def test_launch_runs_one_argument_list_with_the_lab_keys_last(lab, monkeypatch):
    folder = make_trial(lab, overrides={"model": "big", "+x.y": 2})
    seen = []
    monkeypatch.setattr(os, "execv", lambda path, argv: seen.append((path, argv)))
    trial.launch(inputs=str(folder / "inputs.json"), out="/out")
    assert seen == [
        (
            sys.executable,
            [
                sys.executable,
                "stub.py",
                "model=big",
                "+x.y=2",
                "seed=3",
                "steps=10",
                "hydra.run.dir=/out",
            ],
        )
    ]


def test_launch_refuses_an_inputs_file_with_an_unsafe_override(lab, monkeypatch):
    folder = make_trial(lab)
    spec = json.loads((folder / "inputs.json").read_text())
    spec["overrides"] = {"model": "$(touch /tmp/pwned)"}
    (folder / "inputs.json").write_text(json.dumps(spec))
    monkeypatch.setattr(os, "execv", lambda *a: pytest.fail("must not run"))
    with pytest.raises(ValueError):
        trial.launch(inputs=str(folder / "inputs.json"))


def test_the_launcher_runs_the_test_problem_and_writes_only_to_out(lab, tmp_path):
    pytest.importorskip("torch")
    pytest.importorskip("hydra")
    entry = [sys.executable, "-m", "poisson1d.train"]
    folder = make_trial(
        lab, entry=entry, workdir="examples", overrides={"device": "cpu", "model.width": 8},
        steps_key="train.steps", steps=3,
    )  # fmt: skip
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    env = {**os.environ, "PYTHONPATH": f"{REPO / 'examples'}:{REPO}"}
    code = f"from autoresearch.trial import launch; launch(out={str(folder / 'out')!r}, inputs={str(folder / 'inputs.json')!r})"
    subprocess.run(
        [sys.executable, "-c", code], cwd=cwd, env=env, check=True, capture_output=True
    )
    names = {p.name for p in (folder / "out").iterdir()}
    assert {"prediction.npy", "result.json", "train_log.jsonl", ".hydra"} <= names
    assert list(cwd.iterdir()) == []  # nothing in Hydra's default ./outputs


# --- housekeeping --------------------------------------------------------------------------


def test_trial_py_uses_only_the_standard_library():
    """It is mounted alone into the container and run by the site's bare Python."""
    tree = ast.parse(Path(trial.__file__).read_text())
    modules = {
        a.name.split(".")[0]
        for n in ast.walk(tree)
        if isinstance(n, ast.Import)
        for a in n.names
    }
    modules |= {
        n.module.split(".")[0]
        for n in ast.walk(tree)
        if isinstance(n, ast.ImportFrom) and n.module
    }
    assert modules <= set(sys.stdlib_module_names) | {"__future__"}


def test_write_durable_replaces_atomically_and_leaves_no_temporary_file(tmp_path):
    target = tmp_path / "f"
    trial.write_durable(target, "one")
    trial.write_durable(target, "two")
    assert target.read_text() == "two" and [p.name for p in tmp_path.iterdir()] == ["f"]
