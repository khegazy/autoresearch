"""Tests of the trial template (``autoresearch/trial.py``) that need no GPU and no Slurm.

Slurm and podman-hpc are replaced by two fake programs on ``PATH``: the fake ``srun`` applies
``--export`` the way Slurm does (the step sees only those variables) and runs the command,
and the fake ``podman-hpc`` records its argument list and environment, then plays the part of
the container by running the launcher on the mounted folders in a child process of its own
session. As measured on Perlmutter, that "container" survives the death of ``srun`` and of
podman-hpc, can be stopped only by ``podman-hpc kill <name>``, and may start late (a number
of seconds in ``<log>/start_delay``, or until the test removes ``<log>/start_gate``); a kill before it exists fails. The real thing is checked on a
GPU node by ``tests/site/test_trial_site.py``.
"""

import ast
import contextlib
import errno
import itertools
import json
import math
import os
import pwd
import re
import signal
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest
from autoresearch import trial

REPO = Path(trial.__file__).resolve().parents[1]
OUTPUTS = {
    "format": "npy",
    "files": ["prediction.npy"],
    "max_bytes": 2**31,
    "max_entries": 10_000,
    "max_depth": 8,
}
FLAGS = ["--network=none", "--gpu"]
MEMORY_MIB = 2048  # one trial's ``srun --mem``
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
log, argv = "@LOG@", sys.argv[1:]
with open(f"{{log}}/podman_{{time.time_ns()}}.json", "w") as f:
    json.dump({{"argv": argv, "env": sorted(os.environ), "cuda": os.environ.get("CUDA_VISIBLE_DEVICES")}}, f)
if argv[0] == "kill":  # the "container" is the process that runs the launcher
    try:
        os.kill(int(open(f"{{log}}/pid_{{argv[1]}}").read()), signal.SIGKILL)
    except (FileNotFoundError, ProcessLookupError):
        sys.exit(125)  # podman: no such container
    sys.exit(0)
sys.path.insert(0, {str(REPO)!r})  # imported only after the kill branch: the supervisor gives a kill poll_s, which a slow runner can use up importing it
from autoresearch import trial
mounts, it = {{}}, iter(argv)
for a in it:
    if a == "-v":
        src, dst = next(it).split(":")[:2]
        mounts[dst] = src
    elif a in ("--name", "--workdir"):
        value = next(it)
        name, workdir = (value, None) if a == "--name" else (name, value)
if os.path.exists(f"{{log}}/start_delay"):
    time.sleep(float(open(f"{{log}}/start_delay").read()))
for _ in range(6000):  # the container starts only once the test removes <log>/start_gate (at most 60 s)
    if not os.path.exists(f"{{log}}/start_gate"):
        break
    time.sleep(0.01)
child = os.fork()
if child == 0:  # the container: its own session, so killing srun or podman-hpc spares it
    os.setsid()
    open(f"{{log}}/pid_{{name}}", "w").write(str(os.getpid()))
    open(f"{{log}}/container_{{name}}", "w").write(str(os.getpid()))  # kept, for leak checks
    os.chdir(mounts[trial.WORK] + workdir.removeprefix(trial.WORK))
    trial.launch(inputs=mounts[trial.INPUTS], out=mounts[trial.OUT])
if os.path.exists(f"{{log}}/detach"):  # exit at once, leaving the container (and its pipes) behind
    sys.exit(0)
_, status = os.waitpid(child, 0)
os.remove(f"{{log}}/pid_{{name}}")  # --rm
if os.WIFSIGNALED(status):
    os.kill(os.getpid(), os.WTERMSIG(status))
sys.exit(os.WEXITSTATUS(status))
"""

STUB_ENTRY = """\
import json, os, sys, time
args = dict(a.split("=", 1) for a in sys.argv[1:])
out = args["hydra.run.dir"]
open(out + "/args.json", "w").write(json.dumps(sys.argv[1:]))
if "fill" in args:  # one file of this many bytes
    open(out + "/big.bin", "wb").write(b"x" * int(args["fill"]))
for i in range(int(args.get("files", 0))):  # this many empty files
    open(f"{out}/f{i}", "w").close()
if "deep" in args:  # this many nested folders
    os.makedirs(out + "/d" * int(args["deep"]))
if "locked" in args:  # a folder nobody can list
    os.mkdir(out + "/locked")
    os.chmod(out + "/locked", 0)
if "numbered" in args:  # this many numbered 10-byte lines on each stream
    for i in range(int(args["numbered"])):
        for stream in (sys.stdout, sys.stderr):
            stream.write(f"{i:09d}\\n")
            stream.flush()
if "say" in args:
    print(args["say"], flush=True)
if "chatter" in args:  # never stops printing
    while True:
        print("x" * 199, flush=True)
        print("y" * 199, file=sys.stderr, flush=True)
        time.sleep(0.001)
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
        podman_scratch=lab["scratch"], memory_mib=MEMORY_MIB, flags=FLAGS, gpus_per_node=4,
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
    "value",
    [0, -3, 2**62, 0.1, -2.5e-300, 1e300, True, "abc", "a.b-c+d", "/x/y", "-x", "+x", "01",
     "0x10", "1_000", "true", "1e5", "..", "a/../b"],
)  # fmt: skip
def test_every_accepted_value_reaches_hydra_as_one_finite_scalar(value):
    """Hydra's own parser reads each rendered override as one scalar that is not None or
    non-finite, and the key it reads is the key that was checked."""
    parser = pytest.importorskip(
        "hydra.core.override_parser.overrides_parser"
    ).OverridesParser.create()
    text = trial.override_arg("model.width", value)
    parsed = parser.parse_override(text)
    assert parsed.key_or_group == "model.width" and parsed.package is None
    got = parsed.value()
    assert isinstance(got, (bool, int, float, str)), (text, got)
    assert not isinstance(got, float) or math.isfinite(got)


@pytest.mark.parametrize(
    "key, value",
    [
        ("a", [1, 2]), ("a", {"b": 1}), ("a", None), ("a", float("nan")), ("a", float("inf")),
        ("a", "two words"), ("a", "x;rm -rf ~"), ("a", "$(touch /tmp/x)"), ("a", "${oc.env:HOME}"),
        ("a", "1,2"), ("a", "[1,2]"), ("a", "'q'"), ("a", "a\nb"), ("a", "x=y"), ("a", ""),
        ("a b", 1), ("a=b", 1), ("1a", 1), ("", 1), ("a;b", 1), ("a.", 1), ("++a", 1), ("~a", 1),
        # Words Hydra itself reads as None or a non-finite float (hydra-core 1.3.8, measured).
        ("a", "null"), ("a", "NULL"), ("a", "nan"), ("a", "-NaN"), ("a", "+inf"), ("a", "Inf"),
        ("a", "1e400"), ("a", "-1e999"),
        # Look-alikes and invisible characters, a trailing newline, Hydra's other key forms.
        ("\uff4c\uff52", 1), ("lr\u200b", 1), ("a", "x\n"), ("a", "1\u20442"), ("a", "\u2170"), ("a@pkg", 1),
        ("hydra/launcher", "x"), ("a", "glob(*)"), ("a", "x\\y"), ("a", "${a}"), ("a", "1 "),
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
        {"trial_id": "../escape"}, {"trial_id": "a/b"}, {"trial_id": ""}, {"trial_id": ".."},
        {"trial_id": "."}, {"trial_id": "-rf"}, {"trial_id": ".hidden"}, {"trial_id": "T\u2215x"}, {"image": "img; rm"}, {"image": "--privileged"},
        {"entry": ["python", "x"]}, {"entry": []}, {"entry": [sys.executable, 3]},
        {"seed": -1}, {"seed": True}, {"seed": 1.5}, {"steps": 0}, {"steps": "10"},
        {"outputs": {"format": "npy"}}, {"outputs": {k: v for k, v in OUTPUTS.items() if k != "max_bytes"}},
        {"outputs": {k: v for k, v in OUTPUTS.items() if k != "max_depth"}}, {"outputs": {**OUTPUTS, "max_entries": 0}},
        {"outputs": {**OUTPUTS, "max_bytes": "big"}}, {"outputs": {**OUTPUTS, "max_depth": True}}, {"workdir": "/abs"}, {"workdir": "../up"},
        {"workdir": "a/../../b"}, {"overrides": {"lr": [1]}}, {"overrides": {"hydra.run.dir": "x"}},
        {"overrides": {"seed": 1}}, {"overrides": {"+steps": 1}}, {"seed_key": "a b"},
    ],
)  # fmt: skip
def test_write_inputs_refuses_bad_fields_and_leaves_nothing(lab, change):
    with pytest.raises(ValueError):
        make_trial(lab, **change)
    assert list(lab["trials"].iterdir()) == []


@pytest.mark.parametrize(
    "key", ["model._target_", "_target_", "+optim._target_", "+model.sigma", "++model.sigma", "~model.sigma", "hydra.run.dir", "hydra.job.chdir", "hydra",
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
        overrides={"model": "big", "model.sigma": 5},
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
    tail = f"{lab['scratch']} {MEMORY_MIB} --network=none --gpu"
    assert script == textwrap.dedent(
        f"""\
        #!/bin/bash
        code="$(pwd -P)"
        cd {trials} || exit 1
        {step} {trials}/T-000001 {tail} > T-000001/supervisor.log 2>&1 &
        {step} {trials}/T-000002 {tail} > T-000002/supervisor.log 2>&1 &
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
    argv = trial.step_command(
        lab["code"], folder, lab["scratch"], MEMORY_MIB, FLAGS, "n"
    )
    for text in (script, "\n".join(argv)):
        assert "agentchoice" not in text and "agent-string-42" not in text


@pytest.mark.parametrize(
    "kwargs",
    [
        {"trial_ids": []}, {"trial_ids": ["T-1"] * 2},
        {"trial_ids": ["T-1; rm -rf ~"]}, {"trial_ids": ["../T-1"]}, {"trial_ids": [".."]},
        {"trial_ids": ["-T-1"]}, {"batch_id": "-B"}, {"batch_id": "B 1"},
        {"batch_id": "B';ls;'"}, {"flags": ["--gpu; ls"]}, {"flags": ["$(id)"]},
        {"job_python": "python3"}, {"job_python": "/bin/py thon"}, {"podman_scratch": Path("rel/dir")},
    ],
)  # fmt: skip
def test_build_script_refuses_what_a_shell_could_misread(lab, kwargs):
    args = {
        "trial_ids": ["T-000001"], "batch_id": "B-1", "job_python": sys.executable,
        "podman_scratch": lab["scratch"], "memory_mib": MEMORY_MIB, "flags": FLAGS,
    }  # fmt: skip
    with pytest.raises(ValueError):
        trial.build_script(lab["trials"], gpus_per_node=4, **{**args, **kwargs})


def test_more_trials_than_gpus_run_in_turns_on_gpus_per_node_lanes(lab):
    """A candidate's hidden job (cases x seeds trials) keeps at most 4 steps running at once: trial i goes to lane i % 4."""
    ids = [f"T-{i:06d}" for i in range(1, 11)]
    for t in ids:
        make_trial(lab, t)
    lines = [line for line in script_for(lab, ids).splitlines() if line.endswith("&")]
    assert len(lines) == 4  # one background lane per GPU, however many trials
    assert [line.count("supervisor.log") for line in lines] == [3, 3, 2, 2]
    first = lines[0]
    assert first.index("T-000001/supervisor") < first.index("T-000005/supervisor") < first.index("T-000009/supervisor")  # fmt: skip
    assert " ; " in first and first.startswith("( ")
    assert len([line for line in script_for(lab, ids[:3]).splitlines() if line.endswith("&")]) == 3  # fmt: skip


def test_the_podman_command_has_exactly_the_expected_flags_and_mounts(lab):
    folder = make_trial(lab, workdir="examples")
    argv = trial.step_command(
        lab["code"], folder, lab["scratch"], MEMORY_MIB, FLAGS, "name-1"
    )
    launcher = Path(trial.__file__).resolve()
    i = argv.index("run") - 1  # argv[i] is the podman-hpc executable
    srun, podman = argv[:i], argv[i:]
    assert srun[0].endswith("srun") and podman[0].endswith("podman-hpc")
    assert srun[1:] == [
        "--ntasks=1", "--nodes=1", "--gpus=1", "--exact", f"--mem={MEMORY_MIB}M",
        f"--export=PATH=/usr/bin:/bin,HOME={lab['scratch']},SCRATCH={lab['scratch']},USER={USER}",
    ]  # fmt: skip
    assert podman[1:] == [
        "run", "--rm", "--name", "name-1", "--network=none", "--gpu", *trial.TRIAL_LIMITS,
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


def test_the_lab_walls_come_after_the_site_flags_and_keep_the_gpu_hook(lab):
    """podman takes the last of a repeated option, so the lab's walls follow the site flags.
    podman-hpc's hook must stay on: it mounts the GPU (measured: no GPU without it)."""
    folder = make_trial(lab)
    site = [
        "--read-only=false",
        "--pids-limit=0",
        *FLAGS,
    ]  # flags the refusal list lets by
    argv = trial.step_command(
        lab["code"], folder, lab["scratch"], MEMORY_MIB, site, "n"
    )
    assert argv.index("--read-only") > argv.index("--read-only=false")
    assert argv.index("--pids-limit=4096") > argv.index("--pids-limit=0")
    assert (
        f"--ulimit=nproc={trial.TRIAL_NPROC}:{trial.TRIAL_NPROC}" in argv
    )  # the process limit that holds inside a Slurm step
    assert not any("hook_tool" in a for a in argv)


@pytest.mark.parametrize(
    "flag", ["--ulimit=nproc=-1", "--ulimit", "--ulimit=nofile=1048576"]
)
def test_a_site_ulimit_flag_is_refused(lab, flag):
    """A site ``--ulimit`` could lift RLIMIT_NPROC, the only process limit inside a Slurm step."""
    folder = make_trial(lab)
    with pytest.raises(ValueError):
        trial.step_command(
            lab["code"], folder, lab["scratch"], MEMORY_MIB, [*FLAGS, flag], "n"
        )


@pytest.mark.parametrize(
    "flags",
    [
        ["--gpu"], ["--network=host", "--gpu"], ["--network=none", "--privileged"],
        ["--network=none", "--cap-add=SYS_ADMIN"], ["--network=none", "--security-opt=seccomp=unconfined"],
        ["--network=none", "--annotation=podman_hpc.hook_tool=false"], ["--network=none", "--pid=host"],
        ["--network=none", "--userns=host"], ["--network=none", "--volume=/global:/g"],
        ["--network=none", "--volumes-from=other"], ["--network=none", "--mount=type=bind,src=/,dst=/h"],
        ["--network=none", "--env=MOUNT_HOME=1"], ["--network=none", "-e=ENABLE_CFS=1"],
        ["--network=none", "--env-file=/x"], ["--network=none", "--device=/dev/fuse"],
        ["--network=none", "--pod=p"], ["--network=none", "--ipc=host"], ["--network=none", "--uts=host"],
        ["--network=none", "--cgroupns=host"], ["--network=none", "--net=host"],
    ],
)  # fmt: skip
def test_build_script_refuses_site_flags_that_weaken_the_trial_wall(lab, flags):
    with pytest.raises(ValueError):
        trial.build_script(
            lab["trials"], ["T-1"], batch_id="B-1", job_python=sys.executable,
            podman_scratch=lab["scratch"], memory_mib=MEMORY_MIB, flags=flags, gpus_per_node=4,
        )  # fmt: skip


def test_the_podman_command_refuses_a_code_path_that_would_misparse_as_a_mount(lab):
    folder = make_trial(lab)
    for bad in (Path("/a:/global/homes"), Path("/a,b"), Path("relative")):
        with pytest.raises(ValueError):
            trial.step_command(bad, folder, lab["scratch"], MEMORY_MIB, FLAGS, "n")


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
    # One srun step per trial, each with one GPU; podman-hpc saw only the six cleaned variables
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
        }  # LC_CTYPE: Python's own; a step keeps the site's mount program (D-218)


FAKE_TOOL = """#!/bin/bash
echo "$(basename "$0") $*" >> "{log}"
{body}
"""


@pytest.mark.parametrize(
    ("mounted", "readable", "squash", "overlay_exit", "calls", "exit_code"),
    [
        ("1", "0", True, 0, ["mountpoint -q {lower}", "umount {lower}", "squashfuse_ll {lower}.squash {lower}", "fuse-overlayfs {args}"], 0),
        ("0", "0", True, 0, ["mountpoint -q {lower}", "stat -c  {lower}/.", "fuse-overlayfs {args}"], 0),  # mounted already: reused, nothing stacked
        ("0", "1", True, 0, ["mountpoint -q {lower}", "stat -c  {lower}/.", "umount {lower}", "squashfuse_ll {lower}.squash {lower}", "fuse-overlayfs {args}"], 0),  # a dead mount: mounted again
        ("0", "0", False, 0, ["fuse-overlayfs {args}"], 0),  # no squashed layer: fuse-overlayfs alone
        ("0", "0", True, 3, ["mountpoint -q {lower}", "stat -c  {lower}/.", "fuse-overlayfs {args}"], 3),  # fuse-overlayfs's own failure is the exit code
    ],
)  # fmt: skip
def test_the_mount_program_mounts_a_squashed_layer_once_and_runs_fuse_overlayfs(
    tmp_path, mounted, readable, squash, overlay_exit, calls, exit_code
):
    """D-218: ``squash_mount.sh`` mounts the image's squashed layer only when the layer folder is no mount point or its mount is
    dead, then runs fuse-overlayfs with podman's arguments unchanged and makes the mount folder readable, as the site's wrapper does."""
    bin_dir, log, lower, merged = (
        tmp_path / "bin",
        tmp_path / "calls.log",
        tmp_path / "l" / "ABC",
        tmp_path / "merged",
    )
    for folder in (bin_dir, lower, merged):
        folder.mkdir(parents=True)
    if squash:
        lower.with_name("ABC.squash").write_text("")
    merged.chmod(0o700)
    for name, body in (
        ("mountpoint", f"exit {mounted}"),
        ("stat", f"exit {readable}"),
        ("umount", "exit 1"),
        ("squashfuse_ll", "exit 0"),
        ("fuse-overlayfs", f"exit {overlay_exit}"),
    ):
        (bin_dir / name).write_text(FAKE_TOOL.format(log=log, body=body))
        (bin_dir / name).chmod(0o755)
    args = f"-o lowerdir={tmp_path}/l/XYZ:{lower},upperdir={tmp_path}/u,workdir={tmp_path}/w {merged}"
    program = Path(trial.__file__).resolve().with_name("squash_mount.sh")
    done = subprocess.run([str(program), *args.split()], env={"PATH": f"{bin_dir}:{trial.HOST_PATH}"}, capture_output=True, text=True, timeout=30)  # fmt: skip
    assert done.returncode == exit_code, done.stderr
    assert log.read_text().splitlines() == [
        c.format(lower=lower, args=args) for c in calls
    ]
    assert merged.stat().st_mode & 0o555 == 0o555


def test_the_mount_program_does_not_stack_a_mount_on_a_layer_that_hangs(tmp_path):
    """A squashfuse_ll that does not answer (a stalled file system) fails the start after 10 s, without a mount stacked on it."""
    bin_dir, log, lower = (
        tmp_path / "bin",
        tmp_path / "calls.log",
        tmp_path / "l" / "ABC",
    )
    for folder in (bin_dir, lower, tmp_path / "merged"):
        folder.mkdir(parents=True)
    lower.with_name("ABC.squash").write_text("")
    for name, body in (
        ("mountpoint", "exit 0"),
        ("stat", "exec sleep 60"),
        ("umount", "exit 1"),
        ("squashfuse_ll", "exit 0"),
        ("fuse-overlayfs", "exit 0"),
    ):
        (bin_dir / name).write_text(FAKE_TOOL.format(log=log, body=body))
        (bin_dir / name).chmod(0o755)
    program = Path(trial.__file__).resolve().with_name("squash_mount.sh")
    # 40 s: the program gives up after its 10 s bound; without the bound it would wait the fake's 60 s
    done = subprocess.run([str(program), "-o", f"lowerdir={lower},upperdir={tmp_path}/u,workdir={tmp_path}/w", str(tmp_path / "merged")], env={"PATH": f"{bin_dir}:{trial.HOST_PATH}"}, capture_output=True, text=True, timeout=40)  # fmt: skip
    assert done.returncode == 1 and "does not answer" in done.stderr
    assert [line.split()[0] for line in log.read_text().splitlines()] == [
        "mountpoint",
        "stat",
    ]


def test_a_second_start_is_not_blocked_by_the_lock_the_first_mounts_daemon_inherited(
    tmp_path,
):
    """squashfuse_ll stays in the background with every descriptor but 0-2 it was given (measured with squashfuse 0.6.1 in
    ``unshare -r -m``, review of D-218: its daemon held the lock's descriptor and a second ``flock`` timed out). The fake does the
    same: a background child with its standard streams on /dev/null. The second start must not wait for that child."""
    bin_dir, lower, merged, pidfile = (
        tmp_path / "bin",
        tmp_path / "l" / "ABC",
        tmp_path / "merged",
        tmp_path / "daemon.pid",
    )
    for folder in (bin_dir, lower, merged):
        folder.mkdir(parents=True)
    lower.with_name("ABC.squash").write_text("")
    for name, body in (
        ("mountpoint", "exit 1"),
        ("umount", "exit 1"),
        (
            "squashfuse_ll",
            f"sleep 120 < /dev/null > /dev/null 2>&1 &\necho $! >> {pidfile}\nexit 0",
        ),
        ("fuse-overlayfs", "exit 0"),
    ):
        (bin_dir / name).write_text(f"#!/bin/bash\n{body}\n")
        (bin_dir / name).chmod(0o755)
    argv = [str(Path(trial.__file__).resolve().with_name("squash_mount.sh")), "-o", f"lowerdir={lower},upperdir={tmp_path}/u,workdir={tmp_path}/w", str(merged)]  # fmt: skip
    env = {"PATH": f"{bin_dir}:{trial.HOST_PATH}"}
    try:
        assert subprocess.run(argv, env=env, timeout=30).returncode == 0
        # 30 s: the second start takes well under 1 s; with the lock held it waits the program's 60 s and fails
        assert subprocess.run(argv, env=env, timeout=30).returncode == 0
    finally:
        for pid in pidfile.read_text().split() if pidfile.exists() else []:
            with contextlib.suppress(ProcessLookupError):
                os.kill(int(pid), signal.SIGKILL)


def test_the_mount_program_fails_when_the_squashed_layer_cannot_be_mounted(tmp_path):
    """A layer that cannot be mounted would give the container an empty image: the program fails, and runs no fuse-overlayfs."""
    bin_dir, lower = tmp_path / "bin", tmp_path / "l" / "ABC"
    for folder in (bin_dir, lower, tmp_path / "merged"):
        folder.mkdir(parents=True)
    lower.with_name("ABC.squash").write_text("")
    for name, code in (
        ("mountpoint", 1),
        ("umount", 1),
        ("squashfuse_ll", 1),
        ("fuse-overlayfs", 0),
    ):
        (bin_dir / name).write_text(
            f"#!/bin/bash\n{'touch ' + str(tmp_path / 'overlay_ran') if name == 'fuse-overlayfs' else ''}\nexit {code}\n"
        )
        (bin_dir / name).chmod(0o755)
    program = Path(trial.__file__).resolve().with_name("squash_mount.sh")
    done = subprocess.run([str(program), "-o", f"lowerdir={lower},upperdir={tmp_path}/u,workdir={tmp_path}/w", str(tmp_path / "merged")], env={"PATH": f"{bin_dir}:{trial.HOST_PATH}"}, capture_output=True, text=True, timeout=30)  # fmt: skip
    assert done.returncode == 1 and "could not mount" in done.stderr
    assert not (tmp_path / "overlay_ran").exists()


def test_the_memory_cap_is_an_srun_option_and_podman_gets_no_memory_flag(lab):
    """podman-hpc's ``--memory`` is ignored inside a job step (measured on Perlmutter, 15 Dec 2026),
    so ``srun --mem`` is the cap; podman must hold no memory flag, which would only mislead."""
    make_trial(lab)
    script = lab["code"].parent / "job.sh"
    script.write_text(script_for(lab, ["T-000001"]))
    subprocess.run(
        ["bash", str(script)], cwd=lab["code"], check=True, capture_output=True
    )
    [step] = [json.loads(line) for line in (lab["log"] / "srun.log").read_text().splitlines()]  # fmt: skip
    assert f"--mem={MEMORY_MIB}M" in step
    [call] = [c for p in lab["log"].glob("podman_*.json") if (c := json.loads(p.read_text()))["argv"][0] == "run"]  # fmt: skip
    assert not any(a.startswith(("--memory", "-m")) for a in call["argv"])
    assert (
        "--tmpfs=/tmp:rw,nosuid,nodev,size=8g" in call["argv"]
    )  # no /tmp rule of the lab's own: tmpfs pages count against the step's memory
    assert (
        "--tmpfs=/dev/shm:rw,nosuid,nodev,noexec,size=8g" in call["argv"]
    )  # measured read-only otherwise (15 Dec 2026), and DataLoader workers need it


@pytest.mark.parametrize("memory_mib", [0, -1, True, "2048", 2048.0])
def test_build_script_refuses_a_memory_that_is_not_a_positive_int(lab, memory_mib):
    with pytest.raises(ValueError, match="memory_mib"):
        trial.build_script(
            lab["trials"], ["T-1"], batch_id="B-1", job_python=sys.executable,
            podman_scratch=lab["scratch"], memory_mib=memory_mib, flags=FLAGS, gpus_per_node=4,
        )  # fmt: skip


@pytest.mark.parametrize("memory", ["0", "-5", "--gpu", "12.5", ""])
def test_a_step_without_a_valid_memory_exits_with_the_usage_message(lab, memory):
    """A script queued before MEMORY_MIB existed has a flag in its place: it fails loudly."""
    folder = make_trial(lab)
    done = subprocess.run(
        [sys.executable, "-I", trial.__file__, "step", str(lab["code"]), str(folder), str(lab["scratch"]), memory, *FLAGS],
        capture_output=True, text=True,
    )  # fmt: skip
    assert done.returncode != 0 and "MEMORY_MIB" in done.stderr
    assert not (folder / "started").exists()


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
    assert (
        trial.run_step(lab["code"], folder, lab["scratch"], MEMORY_MIB, FLAGS) is None
    )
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
        threading.Thread(target=lambda f=f: results.setdefault(f.name, trial.run_step(lab["code"], f, lab["scratch"], MEMORY_MIB, FLAGS, poll_s=1.0)))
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
    assert kills and all(k["argv"][1].startswith("T-000001-") for k in kills)


def alive(pid: int) -> bool:
    """Whether a process exists and is not a zombie."""
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except FileNotFoundError:
        return False


def test_a_trial_cancelled_before_its_container_exists_leaves_no_container(
    lab, monkeypatch
):
    """Containers start up to ~30 s after their step (measured); a cancel can come first.

    One kill at the first check finds no container; the container then starts and would
    run on, on its GPU, after the supervisor gave up. The supervisor must keep killing.
    """
    monkeypatch.setattr(
        trial, "HOST_PATH", f"{lab['code'].parent / 'bin'}:/usr/bin:/bin"
    )
    (lab["log"] / "start_delay").write_text(
        "3.0"
    )  # several 1 s checks pass before the container exists
    folder = make_trial(lab, overrides={"sleep": 30})
    result = {}
    thread = threading.Thread(
        target=lambda: result.setdefault(
            "code",
            trial.run_step(
                lab["code"], folder, lab["scratch"], MEMORY_MIB, FLAGS, poll_s=1.0
            ),
        )
    )
    thread.start()
    deadline = time.monotonic() + 30
    while not (folder / "started").exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    (folder / "cancel").touch()  # before the container exists (it starts after 3 s)
    thread.join(timeout=20)
    assert not thread.is_alive(), "the supervisor did not stop the late container"
    containers = list(lab["log"].glob("container_T-000001-*"))
    assert len(containers) == 1  # the container did start, after the cancel
    assert not alive(int(containers[0].read_text()))
    kills = [c for p in lab["log"].glob("podman_*.json") if (c := json.loads(p.read_text()))["argv"][0] == "kill"]  # fmt: skip
    assert (
        len(kills) >= 2
    )  # the first kill found no container; the supervisor kept killing
    assert result["code"] == -9
    assert json.loads((folder / "exit").read_text())["exit_code"] == -9


# --- limits on a running trial: logs, out/ -------------------------------------------------


def supervise(
    lab, folders, monkeypatch, poll_s=1.0
):  # a kill must finish within poll_s: 1 s is clear of a slow runner
    """Run :func:`trial.run_step` for each folder in a thread of its own; return ``{trial id: exit code}``."""
    monkeypatch.setattr(
        trial, "HOST_PATH", f"{lab['code'].parent / 'bin'}:/usr/bin:/bin"
    )
    results = {}
    threads = [
        threading.Thread(target=lambda f=f: results.setdefault(f.name, trial.run_step(lab["code"], f, lab["scratch"], MEMORY_MIB, FLAGS, poll_s=poll_s)))
        for f in folders
    ]  # fmt: skip
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not any(t.is_alive() for t in threads), "a supervisor did not finish"
    return results


def kill_containers(lab) -> None:
    """Kill every fake container a test left running."""
    for pid_file in lab["log"].glob("container_*"):
        with contextlib.suppress(ProcessLookupError, ValueError):
            os.kill(int(pid_file.read_text()), signal.SIGKILL)


def stopped_line(folder: Path) -> str:
    """The last line of ``stderr.log``."""
    return (folder / "stderr.log").read_text().splitlines()[-1]


@pytest.mark.parametrize(
    ("limit", "overrides", "reason"),
    [
        ({"max_bytes": 1000}, {"fill": 5000}, "out/ holds more than 1000 bytes (outputs.max_bytes)"),
        ({"max_entries": 50}, {"files": 200}, "out/ holds more than 50 entries (outputs.max_entries)"),
        ({"max_depth": 2}, {"deep": 4}, "out/ nests folders deeper than 2 (outputs.max_depth)"),
    ],
)  # fmt: skip
def test_a_trial_past_an_output_limit_is_killed_and_its_sibling_finishes(
    lab, monkeypatch, limit, overrides, reason
):
    big = make_trial(
        lab,
        "T-000001",
        outputs={**OUTPUTS, **limit},
        overrides={**overrides, "sleep": 60},
    )
    sibling = make_trial(lab, "T-000002", overrides={"sleep": 1})
    results = supervise(lab, [big, sibling], monkeypatch)
    assert results == {
        "T-000001": -9,
        "T-000002": 0,
    }  # killed through the container's name, as for a cancel
    assert json.loads((big / "exit").read_text())["exit_code"] == -9
    assert stopped_line(big) == f"[lab] the trial was stopped: {reason}"
    assert "stopped" not in (sibling / "stderr.log").read_text()


def test_an_out_folder_that_cannot_be_measured_kills_the_trial(lab, monkeypatch):
    if os.geteuid() == 0:
        pytest.skip("root can list any folder")
    folder = make_trial(lab, overrides={"locked": 1, "sleep": 60})
    assert supervise(lab, [folder], monkeypatch) == {
        "T-000001": -9
    }  # out/ is then cleared
    assert stopped_line(folder).startswith(
        "[lab] the trial was stopped: out/ cannot be measured ("
    )


def test_a_trial_cancelled_by_the_owner_gets_no_reason_line(lab, monkeypatch):
    folder = make_trial(lab, overrides={"say": "hello", "sleep": 60})
    thread = threading.Thread(target=lambda: supervise(lab, [folder], monkeypatch))
    thread.start()
    while not (folder / "out" / "sleeping").exists():
        time.sleep(0.01)
    (folder / "cancel").touch()
    thread.join(timeout=30)
    assert not thread.is_alive() and (folder / "stderr.log").read_text() == ""
    assert (folder / "stdout.log").read_text() == "hello\n"


def test_the_logs_keep_only_the_tail(lab, monkeypatch):
    monkeypatch.setattr(trial, "LOG_TAIL_BYTES", 1000)
    folder = make_trial(lab, overrides={"numbered": 500})  # 5000 bytes on each stream
    assert supervise(lab, [folder], monkeypatch) == {"T-000001": 0}
    last = "".join(f"{i:09d}\n" for i in range(500))[-1000:]
    assert (folder / "stdout.log").read_text() == last and (
        folder / "stderr.log"
    ).read_text() == last


def test_the_logs_stay_at_most_the_tail_plus_the_reason_while_the_trial_prints_all_the_time(
    lab, monkeypatch
):
    monkeypatch.setattr(trial, "LOG_TAIL_BYTES", 2000)
    folder = make_trial(
        lab,
        outputs={**OUTPUTS, "max_entries": 5},
        overrides={"files": 20, "chatter": 1},
    )
    sizes, done = [], threading.Event()

    def sample():
        while not done.is_set():
            sizes.extend((folder / n).stat().st_size for n in ("stdout.log", "stderr.log") if (folder / n).exists())  # fmt: skip
            time.sleep(0.01)

    sampler = threading.Thread(target=sample)
    sampler.start()
    try:
        assert supervise(lab, [folder], monkeypatch, poll_s=0.3) == {"T-000001": -9}
    finally:
        done.set()
        sampler.join()
    reason_line = len(
        "\n[lab] the trial was stopped: out/ holds more than 5 entries (outputs.max_entries)\n"
    )
    assert (
        sizes and max(sizes) <= 2000 + reason_line
    )  # the tail and at most the reason line
    assert stopped_line(folder).startswith(
        "[lab] the trial was stopped: out/ holds more than 5 entries"
    )
    assert (
        1000 < (folder / "stdout.log").stat().st_size <= 2000
    )  # the tail was kept, not emptied


def test_the_logs_are_empty_at_the_start_and_written_while_the_trial_runs(
    lab, monkeypatch
):
    (
        lab["log"] / "start_gate"
    ).touch()  # the container prints nothing until the gate is removed
    folder = make_trial(lab, overrides={"say": "hello", "sleep": 60})
    thread = threading.Thread(target=lambda: supervise(lab, [folder], monkeypatch))
    thread.start()
    deadline = time.monotonic() + 30
    while not (folder / "started").exists() and time.monotonic() < deadline:
        time.sleep(0.005)
    assert (folder / "stdout.log").read_text() == "" and (
        folder / "stderr.log"
    ).read_text() == ""
    (lab["log"] / "start_gate").unlink()
    while (
        "hello" not in (folder / "stdout.log").read_text()
        and time.monotonic() < deadline
    ):
        time.sleep(0.05)
    assert (
        "hello" in (folder / "stdout.log").read_text()
        and not (folder / "exit").exists()
    )
    (folder / "cancel").touch()
    thread.join(timeout=30)
    assert not thread.is_alive()


def test_the_supervisor_finishes_when_a_leftover_process_still_holds_the_pipes(
    lab, monkeypatch
):
    """The fake podman exits at once while its container goes on holding the step's output."""
    (lab["log"] / "detach").touch()
    folder = make_trial(lab, overrides={"say": "hello", "sleep": 30})
    begin = time.monotonic()
    try:
        assert supervise(lab, [folder], monkeypatch, poll_s=0.5) == {"T-000001": 0}
        assert (
            time.monotonic() - begin < 20
        )  # the join is bounded by poll_s, not by the container (sleeps 30 s: the bug waits for it)
        assert json.loads((folder / "exit").read_text())["exit_code"] == 0
    finally:
        for pid_file in lab["log"].glob("container_T-000001-*"):
            with contextlib.suppress(ProcessLookupError):
                os.kill(int(pid_file.read_text()), signal.SIGKILL)


def test_sigterm_writes_the_logs_but_no_exit_file_while_the_step_runs(lab):
    """Slurm sends SIGTERM at the walltime; the supervisor is a process of its own, as in a job.

    The step has not returned, so there is no exit code of its own to record: ``submission`` settles
    the trial from Slurm's state (``walltime``), which an ``exit`` of ``-15`` would hide.
    """
    folder = make_trial(lab, overrides={"say": "hello", "sleep": 60})
    supervisor = subprocess.Popen(
        [sys.executable, "-I", trial.__file__, "step", str(lab["code"]), str(folder), str(lab["scratch"]), str(MEMORY_MIB), *FLAGS],
    )  # fmt: skip
    try:
        deadline = time.monotonic() + 30
        while (
            not (folder / "out" / "sleeping").exists() and time.monotonic() < deadline
        ):
            time.sleep(0.05)
        time.sleep(
            0.5
        )  # the 30 s check has not come: only the handler can have written the log
        supervisor.terminate()
        assert supervisor.wait(timeout=30) == 128 + signal.SIGTERM
    finally:
        supervisor.kill()
        for pid_file in lab["log"].glob("container_T-000001-*"):
            with contextlib.suppress(ProcessLookupError):
                os.kill(int(pid_file.read_text()), signal.SIGKILL)
    assert not (folder / "exit").exists()
    assert (folder / "stdout.log").read_text() == "hello\n"


@pytest.mark.parametrize(
    ("vanished", "code"),
    [
        ([1, 0, 1, 0, 1, 0, 0], 0),
        ([0, 1, 1, 1], -9),
    ],  # not in a row: fine; two in a row: stopped
)
def test_two_checks_in_a_row_with_vanished_entries_stop_the_trial(
    lab, monkeypatch, vanished, code
):
    """A trial that keeps renaming folders could hide files at every check; one collision (a
    checkpoint rotation) is no reason to stop a trial."""
    counts = iter(vanished)
    monkeypatch.setattr(trial, "tree_usage", lambda *a, **k: (1, 0, 1, next(counts, 0)))
    folder = make_trial(lab, overrides={"sleep": 60 if code else 2})
    try:
        assert supervise(lab, [folder], monkeypatch) == {"T-000001": code}
    finally:
        kill_containers(lab)
    if code:
        assert stopped_line(folder) == (
            "[lab] the trial was stopped: out/ cannot be measured "
            "(two checks in a row were inconclusive)"
        )
    else:
        assert "stopped" not in (folder / "stderr.log").read_text()


@pytest.mark.parametrize("errno_", [errno.ESTALE, errno.EIO])
def test_two_checks_in_a_row_that_fail_with_a_file_system_error_stop_the_trial(
    lab, monkeypatch, errno_
):
    """One file-system error is retried, but a trial that can provoke one at every check (a
    rename racing the walk can give ``ESTALE``) must not escape the limits: fail closed."""

    def measure(*args, **kwargs):
        raise OSError(errno_, os.strerror(errno_))

    monkeypatch.setattr(trial, "tree_usage", measure)
    folder = make_trial(lab, overrides={"sleep": 60})
    try:
        assert supervise(lab, [folder], monkeypatch) == {"T-000001": -9}
    finally:
        kill_containers(lab)
    assert stopped_line(folder) == (
        "[lab] the trial was stopped: out/ cannot be measured "
        "(two checks in a row were inconclusive)"
    )


def test_a_trial_stopped_for_a_limit_leaves_nothing_in_out_and_keeps_its_logs(
    lab, monkeypatch
):
    if os.geteuid() == 0:
        pytest.skip("root can list any folder")
    folder = make_trial(
        lab,
        outputs={**OUTPUTS, "max_bytes": 1000},
        overrides={"say": "hello", "fill": 5000, "locked": 1, "sleep": 60},
    )
    assert supervise(lab, [folder], monkeypatch) == {"T-000001": -9}
    assert (
        list((folder / "out").iterdir()) == []
    )  # also the folder the trial made unreadable
    assert (folder / "stdout.log").read_text() == "hello\n"
    assert stopped_line(folder).startswith("[lab] the trial was stopped: out/ ")


def test_a_trial_that_ends_by_itself_keeps_its_out_folder(lab, monkeypatch):
    folder = make_trial(lab, overrides={"fill": 100})
    assert supervise(lab, [folder], monkeypatch) == {"T-000001": 0}
    assert (folder / "out" / "big.bin").exists()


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


def test_write_durable_from_many_threads_at_once_never_collides(tmp_path):
    """Threads of one process writing one file at once (a parallel ``stop`` registering the
    lab manager's id) each finish; the file holds one whole text and no temporary is left."""
    from concurrent.futures import ThreadPoolExecutor

    target, texts = tmp_path / "f", [f"text {i}\n" * 1000 for i in range(16)]
    for _ in range(20):
        with ThreadPoolExecutor(16) as pool:
            list(pool.map(lambda text: trial.write_durable(target, text), texts))
        assert target.read_text() in texts
        assert [p.name for p in tmp_path.iterdir()] == ["f"]


def test_the_trial_image_sets_no_variable_the_podman_hpc_hook_reads():
    """podman-hpc's hook stays on for trials (``--gpu`` needs it) and trusts the image's
    environment, so the lab-built image may set none of the names it reads (D-027;
    ``docs/sites/perlmutter.qmd`` Section 7)."""
    text = (REPO / "containers" / "trial" / "Containerfile").read_text()
    # One instruction per logical line: join backslash continuations first.
    lines = re.sub(r"\\\n", " ", text).splitlines()
    names = [
        word.split("=", 1)[0]
        for line in lines
        if re.match(r"\s*(ENV|ARG)\s", line, re.IGNORECASE)
        for word in line.split()[1:]
    ]
    hook = re.compile(
        r"MOUNT_\w*|ENABLE_\w*|PODMANHPC_MODULES_DIR|LOG_PLUGIN", re.IGNORECASE
    )
    assert not [name for name in names if hook.fullmatch(name)]
    assert not re.search(
        r"^\s*FROM\s+(?!python:|docker\.io/library/python:)", text, re.M | re.I
    ), (
        "the trial image must start from the official Python image; check a new base for "
        "the hook's variables before changing this"
    )


# --- tree_usage ------------------------------------------------------------------------------


def make_tree(root: Path) -> None:
    """Files of 10, 20 and 30 bytes (one in a folder), a link to a large outside folder, a FIFO."""
    outside = root.parent / "outside"
    outside.mkdir()
    (outside / "big.bin").write_bytes(b"x" * 10_000)
    root.mkdir()
    (root / "a").write_bytes(b"x" * 10)
    (root / "b").write_bytes(b"x" * 20)
    (root / "d").mkdir()
    (root / "d" / "c").write_bytes(b"x" * 30)
    (root / "link").symlink_to(outside)
    (root / "link_file").symlink_to(outside / "big.bin")
    os.mkfifo(root / "fifo")


def held(path: Path) -> int:
    """What ``tree_usage`` counts for one regular file: ``max(st_size, st_blocks * 512)`` (``man 2 stat``).

    A file system that rounds a 10-byte file up to a block makes this more than 10, so the
    tests below do not assume a block size.
    """
    info = path.stat()
    return max(info.st_size, info.st_blocks * 512)


def test_tree_usage_counts_entries_and_bytes_without_following_links(tmp_path):
    make_tree(tmp_path / "out")
    used = sum(held(tmp_path / "out" / n) for n in ("a", "b", "d/c"))
    assert used >= 60
    # a, b, d, d/c, link, link_file, fifo: links and the FIFO are entries of no size
    assert trial.tree_usage(tmp_path / "out", 100, 10**6, 8) == (7, used, 1, 0)
    assert trial.tree_usage(tmp_path / "out", 100, 10**6) == (
        7,
        used,
        1,
        0,
    )  # no depth limit


def test_tree_usage_stops_just_past_a_limit(tmp_path):
    root = tmp_path / "out"
    root.mkdir()
    for i in range(100):
        (root / f"f{i:03d}").write_bytes(b"x" * 10)
    one = held(root / "f000")
    assert trial.tree_usage(root, 10, 10**6, 8)[:2] == (11, 11 * one)  # one entry past
    entries, size, *_ = trial.tree_usage(
        root, 1000, one - 1, 8
    )  # the first file is past the limit
    assert (entries, size) == (1, one)
    assert trial.tree_usage(root, 100, 100 * one, 8)[:2] == (
        100,
        100 * one,
    )  # at the limits: not past


def test_tree_usage_stops_at_a_folder_nested_past_max_depth(tmp_path):
    chain = tmp_path / "out"
    (chain / "1" / "2" / "3").mkdir(parents=True)
    assert trial.tree_usage(chain, 100, 100, 3) == (
        3,
        0,
        3,
        0,
    )  # at the limit: not past
    assert trial.tree_usage(chain, 100, 100, 2)[2] == 3  # past it


def test_tree_usage_walks_a_chain_deeper_than_the_recursion_limit(tmp_path):
    """The chain is built through descriptors: its path is longer than the system's limit."""
    depth = sys.getrecursionlimit() + 1000
    (tmp_path / "out").mkdir()
    fd = os.open(tmp_path / "out", os.O_RDONLY)
    for _ in range(depth):
        os.mkdir("d", dir_fd=fd)
        child = os.open("d", os.O_RDONLY, dir_fd=fd)
        os.close(fd)
        fd = child
    os.close(fd)
    assert trial.tree_usage(tmp_path / "out", 10 * depth, 1, None) == (
        depth, 0, depth, 0,
    )  # fmt: skip


def test_tree_usage_raises_on_a_folder_it_cannot_list(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("root can list any folder")
    (tmp_path / "out" / "locked").mkdir(parents=True)
    (tmp_path / "out" / "locked").chmod(0)
    try:
        with pytest.raises(PermissionError):
            trial.tree_usage(tmp_path / "out", 100, 100, 8)
    finally:
        (tmp_path / "out" / "locked").chmod(0o700)


def test_tree_usage_refuses_a_link_as_its_root_and_a_missing_root(tmp_path):
    make_tree(tmp_path / "out")
    with pytest.raises(OSError):
        trial.tree_usage(tmp_path / "out" / "link", 100, 100, 8)
    with pytest.raises(FileNotFoundError):
        trial.tree_usage(tmp_path / "nope", 100, 100, 8)


def test_tree_usage_skips_an_entry_that_vanishes_during_the_walk(tmp_path, monkeypatch):
    root = tmp_path / "out"
    make_tree(root)

    class Vanishing:  # a DirEntry cannot be patched: wrap scandir's entries
        def __init__(self, entry):
            self.entry, self.name = entry, entry.name

        def stat(self, follow_symlinks=True):
            if self.name == "b":
                raise FileNotFoundError(self.name)
            return self.entry.stat(follow_symlinks=follow_symlinks)

    class Scan:
        def __init__(self, scan):
            self.scan = scan

        def __enter__(self):
            return (Vanishing(e) for e in self.scan.__enter__())

        def __exit__(self, *exc):
            return self.scan.__exit__(*exc)

    real_scandir = os.scandir
    monkeypatch.setattr(os, "scandir", lambda fd: Scan(real_scandir(fd)))
    used = held(root / "a") + held(root / "d" / "c")
    assert trial.tree_usage(root, 100, 10**6, 8) == (
        6,
        used,
        1,
        1,
    )  # "b" is gone, counted


def test_tree_usage_counts_a_folder_that_vanishes_before_it_is_opened(
    tmp_path, monkeypatch
):
    root = tmp_path / "out"
    make_tree(root)
    real_open = os.open

    def open_without_d(path, flags, *, dir_fd=None):
        if path == "d":  # renamed away between the listing and the open
            raise FileNotFoundError(path)
        return real_open(path, flags, dir_fd=dir_fd)

    monkeypatch.setattr(os, "open", open_without_d)
    entries, _, _, vanished = trial.tree_usage(root, 100, 10**6, 8)
    assert (entries, vanished) == (
        6,
        1,
    )  # "d" was listed (and counted), "d/c" never seen


def test_the_scorer_and_the_supervisor_agree_on_which_errors_are_the_trials(tmp_path):
    """``scorer.py`` is mounted alone and cannot import ``trial.py``: each keeps a copy."""
    from autoresearch import scorer

    assert scorer.TRIAL_FAULT_ERRNOS == trial.TRIAL_FAULT_ERRNOS


def test_a_trial_that_ends_by_itself_after_a_limit_was_passed_is_not_recorded_as_a_success(
    lab, monkeypatch
):
    """The check finds ``out/`` past a limit just as the trial ends with code 0: the kill by name finds
    no container, the step returns 0, ``out/`` is cleared, and ``exit`` must still say the trial failed
    (found by the adversarial check of 15 Dec 2026)."""
    folder = make_trial(
        lab,
        outputs={**OUTPUTS, "max_bytes": 1000},
        overrides={"fill": 5000, "sleep": 0.3},
    )

    def measure_as_the_trial_ends(root, *args):
        deadline = time.monotonic() + 30
        while (
            list(lab["log"].glob("pid_*")) or not list(lab["log"].glob("container_*"))
        ) and time.monotonic() < deadline:
            time.sleep(0.01)  # until the container has come and gone
        return 1, 5000, 0, 0

    monkeypatch.setattr(trial, "tree_usage", measure_as_the_trial_ends)
    supervise(lab, [folder], monkeypatch, poll_s=0.1)
    assert stopped_line(folder) == "[lab] the trial was stopped: out/ holds more than 1000 bytes (outputs.max_bytes)"  # fmt: skip
    assert list((folder / "out").iterdir()) == []
    assert json.loads((folder / "exit").read_text())["exit_code"] != 0


# --- a step that cannot start is a lab fault (adversarial check of 15 Dec 2026, Sec. 3 item 4) ---


def refused_flag(*args):
    raise ValueError("a flag the lab refuses")


@pytest.mark.parametrize("how", ["flag", "no_srun", "inputs"])
def test_a_step_that_cannot_start_is_recorded_as_a_lab_fault(lab, monkeypatch, how):
    folder = make_trial(lab)
    if how == "flag":
        monkeypatch.setattr(trial, "step_command", refused_flag)
    elif how == "no_srun":
        monkeypatch.setenv("PATH", str(lab["trials"]))  # no srun on it
    else:
        (folder / "inputs.json").write_text("not json")
    assert trial.run_step(lab["code"], folder, lab["scratch"], MEMORY_MIB, FLAGS) == 1
    written = json.loads((folder / "exit").read_text())
    assert written["exit_code"] == 1 and written["lab_fault"]
    assert len(written["lab_fault"]) <= 220


def test_a_step_that_ran_has_no_lab_fault(lab, monkeypatch):
    folder = make_trial(lab, overrides={"say": "hi"})
    supervise(lab, [folder], monkeypatch)
    assert "lab_fault" not in json.loads((folder / "exit").read_text())


def test_a_job_script_of_an_older_version_leaves_a_lab_fault_exit(lab):
    """A queued script that gives a flag where the memory now goes exits with the usage message; the student must not pay."""
    folder = make_trial(lab)
    done = subprocess.run(
        [sys.executable, "-I", trial.__file__, "step", str(lab["code"]), str(folder), str(lab["scratch"]), "--gpu"],
        capture_output=True, text=True,
    )  # fmt: skip
    assert done.returncode != 0 and "MEMORY_MIB" in done.stderr
    assert json.loads((folder / "exit").read_text())["lab_fault"]


def test_a_usage_error_without_a_trial_folder_writes_nothing(lab):
    done = subprocess.run(
        [sys.executable, "-I", trial.__file__, "step", str(lab["code"]), str(lab["trials"] / "T-999999"), "x", "--gpu"],
        capture_output=True, text=True,
    )  # fmt: skip
    assert done.returncode != 0 and not (lab["trials"] / "T-999999").exists()


# --- the supervisor's own calls are bounded; the last interval of out/ is measured ---------


def test_a_podman_kill_that_hangs_is_given_up_and_tried_again_at_the_next_check(
    lab, monkeypatch, capfd
):
    real = lab["code"].parent / "bin" / "podman-hpc"
    slow = lab["code"].parent / "slow"
    slow.mkdir()
    (slow / "podman-hpc").write_text(
        f'#!/bin/sh\nif [ "$1" = kill ] && [ ! -e {slow}/seen ]; then touch {slow}/seen; sleep 30 & echo $! > {slow}/sleeper; wait; fi\nexec {real} "$@"\n'
    )  # the first kill hangs (in a child that holds the pipes, if there are any)
    (slow / "podman-hpc").chmod(0o755)
    folder = make_trial(lab, overrides={"sleep": 60})
    monkeypatch.setattr(trial, "HOST_PATH", f"{slow}:/usr/bin:/bin")
    # poll_s is 2 s: the first kill hangs and costs one poll; the retry must finish within one, even on a slow runner
    thread = threading.Thread(target=lambda: trial.run_step(lab["code"], folder, lab["scratch"], MEMORY_MIB, FLAGS, poll_s=2.0))  # fmt: skip
    thread.start()
    while not (folder / "out" / "sleeping").exists():
        time.sleep(0.01)
    (folder / "cancel").touch()
    began = time.monotonic()
    thread.join(timeout=30)
    assert not thread.is_alive()
    assert (
        time.monotonic() - began < 15
    )  # the hung kill sleeps 30 s and the bug waits for it; the poll is 2 s
    assert "took more than" in capfd.readouterr().err
    with contextlib.suppress(
        ProcessLookupError
    ):  # the ``sleep`` outlived its shell, which the supervisor killed; end it, so no process outlives the test
        os.kill(int((slow / "sleeper").read_text()), signal.SIGKILL)


def test_what_a_trial_writes_in_its_last_interval_is_measured_after_the_step_ends(
    lab, monkeypatch
):
    """The trial writes past the limit and ends by itself well before the first check."""
    folder = make_trial(
        lab, outputs={**OUTPUTS, "max_bytes": 1000}, overrides={"fill": 5000}
    )
    supervise(lab, [folder], monkeypatch, poll_s=5)
    assert stopped_line(folder) == "[lab] the trial was stopped: out/ holds more than 1000 bytes (outputs.max_bytes)"  # fmt: skip
    assert list((folder / "out").iterdir()) == []
    assert json.loads((folder / "exit").read_text())["exit_code"] != 0
