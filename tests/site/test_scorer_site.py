"""Site test of the scorer in the real container on a login node (proofs S7 and S15, score part).

Needs podman-hpc and the trial image (``podman-hpc build`` and ``migrate``, see
``docs/design/trials.qmd``; the scorer runs in the template's image). Nothing here submits
a Slurm job, except ``test_s15_baseline_trial_scored`` (set ``AUTORESEARCH_RUN_S15=1`` and
``AUTORESEARCH_GPU_ALLOCATION``, never written into the repository): one debug job that
runs the test problem's baseline through the trial template, whose output is then scored.
Run, from the repository root::

    source scripts/dev_env.sh
    uv run pytest -m site tests/site/test_scorer_site.py -s

Every refusal below is shown with an evaluator that raises ``RuntimeError`` if it is ever
called: the record is ``invalid`` when the scorer refused the output first, and ``failed``
if the evaluator was reached.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import numpy as np
import pytest
import yaml
from autoresearch import scorer, scoring, trial

from helpers import run_record

pytestmark = [
    pytest.mark.site,
    pytest.mark.skipif(shutil.which("podman-hpc") is None, reason="needs podman-hpc"),
]

REPO = Path(trial.__file__).resolve().parents[1]
SCRATCH = Path(os.environ.get("AUTORESEARCH_SCRATCH", "/nonexistent"))
IMAGE = os.environ.get("AUTORESEARCH_TRIAL_IMAGE", "localhost/autoresearch-trial:wp5")
PODMAN_SCRATCH = SCRATCH / "podman"
PYTHON = "/usr/local/bin/python"  # entry[0]: the image's Python
FLAGS = ["--network=none"]  # containers.scorer_flags of the Perlmutter site file
OUTPUTS = {
    "format": "npy",
    "files": ["pred.npy"],
    "max_bytes": 1 << 20,
    "max_entries": scorer.MAX_ENTRIES,
    "max_depth": scorer.MAX_DEPTH,
}
EXPLODE = "def evaluate(arrays, trial, refs):\n    raise RuntimeError('the evaluator must not be reached')\n"
TRIVIAL = (
    "import numpy as np\n"
    "def evaluate(arrays, trial, refs):\n"
    "    (a,) = arrays.values()\n"
    "    return {'cases': {'c': {'mean': float(a.mean())}}, 'checks': {}}\n"
)
PROBE = """
import errno, os, socket

def denied(path, code):
    try:
        open(path, "a").close()
    except OSError as error:
        return 1.0 if error.errno == code else 0.0
    return 0.0

def writable(path):
    try:
        open(path, "a").close()
        os.remove(path)
        return 1.0
    except OSError:
        return 0.0

def blocked(host, port):
    s = socket.socket(); s.settimeout(3)
    try:
        s.connect((host, port))
    except OSError:
        return 1.0
    finally:
        s.close()
    return 0.0

def status(key):
    for line in open("/proc/self/status"):
        if line.startswith(key + ":"):
            return line.split(":")[1].strip()

def evaluate(arrays, trial, refs):
    paths = [v for k, v in trial["overrides"].items() if k.startswith("p_")]
    mounts = [line.split()[4] for line in open("/proc/self/mountinfo")]
    system = ("/proc", "/sys", "/dev", "/usr/lib64/", "/usr/bin/nvidia-", "/etc/hosts", "/etc/hostname", "/etc/resolv.conf", "/run/.containerenv", "/tmp")
    extra = [m for m in mounts if m != "/" and not m.startswith(system)]
    expected = {"/in", "/eval", "/result", "/opt/lab/scorer.py"} | ({"/refs"} if refs else set())
    sockets = 0
    for root, dirs, files in os.walk("/"):
        dirs[:] = [d for d in dirs if os.path.join(root, d) not in ("/proc", "/sys", "/dev", "/usr", "/opt/lab")]
        sockets += sum(1 for f in files + dirs if os.path.exists(os.path.join(root, f)) and os.stat(os.path.join(root, f)).st_mode & 0o170000 == 0o140000)
    try:
        socket.getaddrinfo("api.anthropic.com", 443)
        dns = 0.0
    except OSError:
        dns = 1.0
    cgroup = lambda name: open("/sys/fs/cgroup/" + name).read().strip()
    checks = {
        "in_readonly": denied("/in/probe", errno.EROFS), "eval_readonly": denied("/eval/probe", errno.EROFS),
        "refs_readonly": denied("/refs/probe", errno.EROFS) if refs else 1.0,
        "refs_absent_when_not_given": 0.0 if (refs is None and os.path.exists("/refs")) else 1.0,
        "root_readonly": denied("/usr/probe", errno.EROFS), "scorer_readonly": denied("/opt/lab/scorer.py", errno.EROFS),
        "tmp_writable": writable("/tmp/probe"), "result_writable": writable("/result/probe"),
        "no_dns": dns, "no_tcp": min(blocked("8.8.8.8", 53), blocked("160.79.104.10", 443), blocked("169.254.1.2", 22), blocked("127.0.0.1", 22)),
        "host_paths_absent": 0.0 if any(os.path.exists(p) for p in paths) else 1.0, "n_host_paths": float(len(paths)),
        "unexpected_mounts": float(len(set(extra) - expected)), "missing_mounts": float(len(expected - set(extra))),
        "unix_sockets": float(sockets),
        "unexpected_env": float(len([k for k in os.environ if k.startswith(("SLURM", "MOUNT_", "THE_LAB", "SCRATCH", "USER", "ENABLE_"))])),
        "seccomp": float(status("Seccomp")), "cap_eff": float(int(status("CapEff"), 16)), "no_new_privs": float(status("NoNewPrivs")),
        "uid": float(os.getuid()), "processes": float(len([p for p in os.listdir("/proc") if p.isdigit()])),
    }
    for name in ("memory.max", "pids.max"):
        try:
            checks[name.replace(".", "_")] = float(cgroup(name))
        except (OSError, ValueError):
            checks[name.replace(".", "_")] = -1.0
    return {"cases": {"probe": {"ok": 1.0}}, "checks": checks}
"""


@pytest.fixture(scope="module")
def box():
    """A lab folder on scratch (job and trial folders must be visible to compute nodes)."""
    images = subprocess.run(
        [shutil.which("podman-hpc"), "images", "--format", "{{.Repository}}:{{.Tag}} {{.Repository}}@{{.Digest}}"],  # an image is named by tag or by digest (docs/sites/perlmutter.qmd section 13)
        env={"PATH": "/usr/bin:/bin", "HOME": str(PODMAN_SCRATCH), "SCRATCH": str(PODMAN_SCRATCH)},
        capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip
    if IMAGE not in images.split():
        pytest.skip(f"the trial image {IMAGE} is not built (docs/design/trials.qmd)")
    root = SCRATCH / "tmp" / "site-tests"
    root.mkdir(parents=True, exist_ok=True)
    path = Path(tempfile.mkdtemp(dir=root))
    for name in ("trials", "state", "eval", "refs"):
        (path / name).mkdir(mode=0o700)
    yield path
    subprocess.run(
        ["chmod", "-R", "u+rwx", str(path)], check=False
    )  # the chmod 000 attacks
    shutil.rmtree(path, ignore_errors=True)


def new_trial(box: Path, trial_id: str, outputs: dict = OUTPUTS, **overrides) -> Path:
    return trial.write_inputs(
        box / "trials", trial_id, template="site", image=IMAGE, entry=[PYTHON, "x.py"], seed_key="seed",
        seed=0, steps_key="steps", steps=1, outputs=outputs, overrides=overrides,
    )  # fmt: skip


def evaluator(box: Path, text: str, name: str = "ev.py") -> Path:
    folder = box / "eval"
    (folder / name).write_text(text)
    return folder


def run_scorer(
    box: Path, trial_id: str, text: str = EXPLODE, refs: bool = False, **kw
) -> dict:
    kw = {"version": "v1", "timeout_s": 120, "attempts": 1, **kw}
    return scoring.score_trial(
        box / "trials" / trial_id, box / "state" / "runs" / trial_id / "scores",
        eval_src=evaluator(box, text), evaluator="ev.py", lab="wp8site",
        podman_scratch=PODMAN_SCRATCH, flags=FLAGS, refs_src=box / "refs" if refs else None, **kw,
    )  # fmt: skip


def npy(array) -> bytes:
    import io

    buffer = io.BytesIO()
    np.save(buffer, array, allow_pickle=False)
    return buffer.getvalue()


def containers() -> list[str]:
    done = subprocess.run(
        [shutil.which("podman-hpc"), "ps", "-a", "--format", "{{.Names}}"],
        env={"PATH": "/usr/bin:/bin", "HOME": str(PODMAN_SCRATCH), "SCRATCH": str(PODMAN_SCRATCH)},
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    return [n for n in done.stdout.split() if "--scorer-" in n]


# --- what the scorer container can reach ----------------------------------------------------


@pytest.mark.parametrize("hidden", [False, True], ids=["visible kind", "hidden kind"])
def test_the_scorer_container_walls(box, hidden):
    folder = new_trial(
        box, f"T-0000{int(hidden)}1",
        **{f"p_{i}": str(p) for i, p in enumerate([box, box / "trials", box / "state", box / "refs", box / "trials" / "T-000099", Path.home(), "/global/homes", "/pscratch"])},
    )  # fmt: skip
    (folder / "out" / "pred.npy").write_bytes(npy(np.arange(3.0)))
    (box / "refs" / "case.npy").write_bytes(npy(np.arange(3.0)))
    checks = run_scorer(box, folder.name, PROBE, refs=hidden)["checks"]
    print(f"\nscorer walls ({'hidden' if hidden else 'visible'}): {json.dumps(checks)}")
    ones = (
        "in_readonly eval_readonly refs_readonly refs_absent_when_not_given root_readonly scorer_readonly "
        "tmp_writable result_writable no_dns no_tcp host_paths_absent"
    ).split()
    assert {k: checks[k] for k in ones} == dict.fromkeys(ones, 1.0)
    assert checks["n_host_paths"] == 8.0
    assert (
        checks["unexpected_mounts"],
        checks["missing_mounts"],
        checks["unix_sockets"],
    ) == (0.0, 0.0, 0.0)
    assert checks["unexpected_env"] == 0.0 and checks["processes"] == 1.0
    assert (checks["seccomp"], checks["cap_eff"], checks["no_new_privs"]) == (
        2.0,
        0.0,
        1.0,
    )
    assert checks["memory_max"] == 4 * 2**30 and checks["pids_max"] == 512.0


def test_the_scorer_runs_a_real_evaluation_and_leaves_nothing_behind(box):
    folder = new_trial(box, "T-000010")
    (folder / "out" / "pred.npy").write_bytes(npy(np.array([1.0, 2.0, 6.0])))
    record = run_scorer(box, "T-000010", TRIVIAL)
    assert record["status"] == "ok" and record["cases"] == {
        "c": {"mean": 3.0}
    }  # (1 + 2 + 6) / 3
    assert not (folder / "score").exists() and containers() == []
    assert [
        p.name for p in (box / "state" / "runs" / "T-000010" / "scores").iterdir()
    ] == ["v1.json"]


# --- malicious outputs, in the real container -----------------------------------------------


def a_pickle(out: Path) -> None:
    class Bomb:  # unpickling would write into /result, which the scorer container can write
        def __reduce__(self):
            return (os.system, ("touch /result/pwned",))

    import io

    buffer = io.BytesIO()
    np.save(buffer, np.array([Bomb()], dtype=object), allow_pickle=True)
    (out / "pred.npy").write_bytes(buffer.getvalue())


def an_archive(out: Path) -> None:
    np.savez(out / "x.npz", a=np.arange(3.0))
    (out / "x.npz").rename(out / "pred.npy")


def a_huge_shape(out: Path) -> None:
    sys.path.insert(0, str(Path(__file__).parents[1] / "scorer"))
    from scorer_helpers import forged_npy

    (out / "pred.npy").write_bytes(forged_npy((10**12,), b"\0" * 8))


def a_nan(out: Path) -> None:
    (out / "pred.npy").write_bytes(npy(np.array([1.0, np.nan])))


def link_to_refs(out: Path) -> None:
    (out / "pred.npy").symlink_to(
        "/refs/case.npy"
    )  # as the spec's test: a link to a reference


def link_to_eval(out: Path) -> None:
    (out / "pred.npy").symlink_to("/eval/ev.py")


def link_to_environment(out: Path) -> None:
    (out / "pred.npy").symlink_to("/proc/self/environ")


def link_in_a_subfolder(out: Path) -> None:
    (out / "pred.npy").write_bytes(npy(np.arange(3.0)))
    (out / "wandb").mkdir()
    (out / "wandb" / "latest-run").symlink_to("..")


def a_fifo(out: Path) -> None:
    (out / "pred.npy").write_bytes(npy(np.arange(3.0)))
    os.mkfifo(out / "pipe")


def a_hard_link(out: Path) -> None:
    (out / "pred.npy").write_bytes(npy(np.arange(3.0)))
    os.link(out / "pred.npy", out / "again.npy")


def too_many_files(out: Path) -> None:
    (out / "pred.npy").write_bytes(npy(np.arange(3.0)))
    for i in range(scorer.MAX_ENTRIES):
        (out / f"f{i}").touch()


def over_max_bytes(out: Path) -> None:
    (out / "pred.npy").write_bytes(npy(np.arange(3.0)))
    with (out / "big.bin").open("wb") as f:
        f.truncate(OUTPUTS["max_bytes"] + 1)  # a sparse file: no quota used


def missing(out: Path) -> None:
    (out / "other.npy").write_bytes(npy(np.arange(3.0)))


def an_unreadable_file(out: Path) -> None:  # review of WP8, F1
    (out / "pred.npy").write_bytes(npy(np.arange(3.0)))
    (out / "pred.npy").chmod(0)


def an_unreadable_folder(out: Path) -> None:  # review of WP8, F1
    (out / "sub").mkdir()
    (out / "pred.npy").write_bytes(npy(np.arange(3.0)))
    (out / "sub").chmod(0)


def a_long_double(out: Path) -> None:  # review of WP8, F3
    (out / "pred.npy").write_bytes(npy(np.arange(3, dtype=np.longdouble)))


ATTACKS = [
    (a_pickle, "plain boolean"), (an_archive, "bad magic"), (a_huge_shape, "declared shape"),
    (a_nan, "NaN or Inf"), (link_to_refs, "not a regular file"), (link_to_eval, "not a regular file"),
    (link_to_environment, "not a regular file"), (link_in_a_subfolder, "not a regular file"),
    (a_fifo, "not a regular file"), (a_hard_link, "hard link"), (too_many_files, "more than 10000"),
    (over_max_bytes, "more than"), (missing, "no output file"),
    (an_unreadable_file, "cannot be read"), (an_unreadable_folder, "cannot be read"),
    (a_long_double, "at most 8 bytes"),
]  # fmt: skip


@pytest.mark.parametrize(
    ("attack", "reason"), ATTACKS, ids=[a.__name__ for a, _ in ATTACKS]
)
def test_a_malicious_output_is_refused_before_the_evaluator_runs(box, attack, reason):
    trial_id = f"T-0001{ATTACKS.index((attack, reason)):02d}"
    folder = new_trial(box, trial_id)
    (box / "refs" / "case.npy").write_bytes(
        npy(np.array([123456.789, 1.0, 2.0]))
    )  # a hidden reference
    attack(folder / "out")
    record = run_scorer(
        box, trial_id, refs=True
    )  # the EXPLODE evaluator: reaching it would be `failed`
    assert record["status"] == "invalid" and reason in record["invalid_reason"], record
    assert record["cases"] == {} and "123456" not in json.dumps(
        record
    )  # no reference value travels


# --- a scorer that misbehaves ---------------------------------------------------------------


def test_a_crashing_evaluator_is_tried_twice_and_recorded_failed(box):
    folder = new_trial(box, "T-000200")
    (folder / "out" / "pred.npy").write_bytes(npy(np.arange(3.0)))
    record = run_scorer(box, "T-000200", EXPLODE, attempts=2)
    assert record["status"] == "failed" and record["failure"] == "scorer_error"
    assert "RuntimeError" in record["detail"] and "code 1" in record["detail"]
    assert containers() == []


def test_a_hung_scorer_is_killed_and_its_container_removed(box):
    folder = new_trial(box, "T-000201")
    (folder / "out" / "pred.npy").write_bytes(npy(np.arange(3.0)))
    begin = time.monotonic()
    record = run_scorer(
        box,
        "T-000201",
        "import time\ndef evaluate(a, t, r):\n    time.sleep(10**6)\n",
        timeout_s=20,
    )
    wall = time.monotonic() - begin
    assert record["status"] == "failed" and "longer than 20" in record["detail"]
    assert wall < 60 and containers() == []
    print(f"\nhung scorer killed after {wall:.1f} s")


def test_a_leftover_container_of_the_same_name_does_not_fail_the_scoring(box):
    """Review of WP8, F8: without ``--replace`` every attempt failed with "name already in use"."""
    folder = new_trial(box, "T-000204")
    (folder / "out" / "pred.npy").write_bytes(npy(np.arange(3.0)))
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(PODMAN_SCRATCH),
        "SCRATCH": str(PODMAN_SCRATCH),
    }
    subprocess.run(
        [shutil.which("podman-hpc"), "run", "-d", "--rm", "--name", "wp8site--scorer-T-000204",
         "--network=none", IMAGE, PYTHON, "-c", "import time; time.sleep(600)"],
        env=env, capture_output=True, check=True,
    )  # fmt: skip
    record = run_scorer(box, "T-000204", TRIVIAL)
    assert record["status"] == "ok", record
    assert containers() == []


def test_a_scorer_that_writes_a_second_file_or_a_huge_one_is_failed(box):
    folder = new_trial(box, "T-000202")
    (folder / "out" / "pred.npy").write_bytes(npy(np.arange(3.0)))
    two = TRIVIAL.replace(
        "    return", "    open('/result/extra', 'w').write('x')\n    return"
    )
    assert run_scorer(box, "T-000202", two)["status"] == "failed"
    folder = new_trial(box, "T-000203")
    (folder / "out" / "pred.npy").write_bytes(npy(np.arange(3.0)))
    huge = TRIVIAL.replace(
        "    return",
        "    open('/result/result.json', 'w').write(' ' * (2 << 20))\n    return",
    )
    assert (
        run_scorer(box, "T-000203", huge)["status"] == "failed"
    )  # the scorer's own write then collides


def test_only_one_scorer_runs_at_a_time(box):
    for i in (1, 2):
        folder = new_trial(box, f"T-00030{i}")
        (folder / "out" / "pred.npy").write_bytes(npy(np.arange(3.0)))
    slow = TRIVIAL.replace("    (a,)", "    import time; time.sleep(8)\n    (a,)")
    threads = [
        threading.Thread(target=run_scorer, args=(box, f"T-00030{i}", slow))
        for i in (1, 2)
    ]
    seen: list[int] = []
    for t in threads:
        t.start()
    while any(t.is_alive() for t in threads):
        seen.append(len(containers()))
        time.sleep(1)
    assert max(seen) == 1 and sum(1 for n in seen if n == 1) >= 10, (
        seen
    )  # never two, at least two runs of 8 s


# --- re-scoring, hidden runs ----------------------------------------------------------------


def test_rescoring_a_saved_output_under_a_new_version_is_bit_identical(box):
    """S7: the saved outputs are scored again without running the trial."""
    folder = new_trial(box, "T-000400")
    (folder / "out" / "pred.npy").write_bytes(
        npy(np.random.default_rng(1).normal(size=50))
    )
    first = run_scorer(box, "T-000400", TRIVIAL, version="abc")
    again = run_scorer(
        box,
        "T-000400",
        TRIVIAL.replace("float(a.mean())", "float(a.mean()) * 1.0"),
        version="def",
    )
    assert again["cases"] == first["cases"] and again["outputs"] == first["outputs"]
    assert (
        float(again["cases"]["c"]["mean"]).hex()
        == float(first["cases"]["c"]["mean"]).hex()
    )
    scores = box / "state" / "runs" / "T-000400" / "scores"
    assert sorted(p.name for p in scores.iterdir()) == ["abc.json", "def.json"]


def test_a_hidden_run_is_launched_scored_with_references_and_cleaned(box):
    (box / "refs" / "case.npy").write_bytes(npy(np.array([1.0, 2.0, 3.0])))
    cases = box / "cases_src"
    cases.mkdir(exist_ok=True)
    (cases / "inputs.json").write_text("{}")
    hidden = scoring.create_run(
        box / "state", box / "trials", "full_eval", record=run_record(), src=cases, template="site", image=IMAGE,
        entry=[PYTHON, "x.py"], seed_key="seed", seed=0, steps_key="steps", steps=1, outputs=OUTPUTS, overrides={},
    )  # fmt: skip
    assert (
        hidden.startswith("H-")
        and (box / "trials" / hidden / "cases" / "inputs.json").is_file()
    )
    (box / "trials" / hidden / "out" / "pred.npy").write_bytes(
        npy(np.array([1.0, 2.0, 4.0]))
    )
    use_refs = (
        "import numpy as np\n"
        "def evaluate(arrays, trial, refs):\n"
        "    (a,) = arrays.values()\n"
        "    ref = np.load(refs / 'case.npy', allow_pickle=False)\n"
        "    return {'cases': {'case0': {'abs_error': float(abs(a - ref).sum())}}, 'checks': {}}\n"
    )
    record = run_scorer(box, hidden, use_refs, refs=True, version="priv-1")
    assert record["cases"] == {"case0": {"abs_error": 1.0}}  # |4 - 3|
    folder = box / "trials" / hidden
    assert not (folder / "score").exists() and not (folder / "cases").exists()
    assert scoring.agent_view("full_eval", record) is None


@pytest.mark.skipif(
    not os.environ.get("AUTORESEARCH_PRIVATE_TEST_LAB"),
    reason="set AUTORESEARCH_PRIVATE_TEST_LAB to the test lab's private repository",
)
def test_a_hidden_run_is_scored_by_the_test_labs_private_evaluator(box):
    """The test lab's private ``evaluator/full_eval.py`` in the real container, with references staged.

    The private files are *copied* into the evaluator folder (the private repository is never
    mounted, spec Sec. 1.3). The case is drawn from the placeholder's ranges made real in a
    temporary copy, because the placeholder itself is refused, and staged as ``refs/case1/problem.yaml``,
    the layout of the lab's case sets (``scripts/make_case_set.py`` of the test lab).
    """
    private = Path(os.environ["AUTORESEARCH_PRIVATE_TEST_LAB"])
    sys.path[:0] = [str(REPO / "examples"), str(private)]
    from evaluator.full_eval import PROBLEM_KEYS
    from omegaconf import OmegaConf
    from testlab.full_eval import hidden_cases

    from poisson1d.problem import eval_grid

    shutil.copytree(
        REPO / "examples",
        box / "eval_private",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    shutil.copytree(
        private / "evaluator",
        box / "eval_private" / "evaluator",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    refs = box / "refs_private"
    refs.mkdir()
    config = OmegaConf.load(private / "hidden_cases.yaml")
    config.placeholder = (
        False  # real ranges are the stand-in's to set; the tests use these
    )
    OmegaConf.save(config, refs / "hidden_cases.yaml")
    other, problem = hidden_cases(refs / "hidden_cases.yaml")[:2]
    for name, each in (
        ("case0", other),
        ("case1", problem),
    ):  # two cases: the evaluator must find the run's one
        (refs / name).mkdir()
        (refs / name / "problem.yaml").write_text(
            yaml.safe_dump({k: getattr(each, k) for k in PROBLEM_KEYS})
        )
    overrides = {f"problem.{k}": getattr(problem, k) for k in PROBLEM_KEYS}
    hidden = scoring.create_run(
        box / "state", box / "trials", "full_eval", record=run_record(), template="poisson", image=IMAGE,
        entry=[PYTHON, "-m", "poisson1d.train"], seed_key="seed", seed=0, steps_key="train.steps", steps=1,
        outputs={"format": "npy", "files": ["prediction.npy"], "max_bytes": 1 << 20}, overrides=overrides,
    )  # fmt: skip
    (box / "trials" / hidden / "out" / "prediction.npy").write_bytes(
        npy((1.1 * problem.u(eval_grid())).numpy())
    )
    record = scoring.score_trial(
        box / "trials" / hidden, box / "state" / "runs" / hidden / "scores", eval_src=box / "eval_private",
        evaluator="evaluator/full_eval.py", version="private-1", refs_src=refs, lab="wp8site",
        podman_scratch=PODMAN_SCRATCH, flags=FLAGS, timeout_s=300,
    )  # fmt: skip
    assert record["status"] == "ok", record
    assert record["cases"]["case1"]["rel_l2"] == pytest.approx(
        0.1, rel=1e-6
    )  # |1.1 - 1|
    assert scoring.agent_view("full_eval", record) is None


# --- S15, score part: the baseline trial's output scored in the scorer container -------------


@pytest.mark.skipif(
    not (
        os.environ.get("AUTORESEARCH_RUN_S15")
        and os.environ.get("AUTORESEARCH_GPU_ALLOCATION")
    ),
    reason="set AUTORESEARCH_RUN_S15=1 and AUTORESEARCH_GPU_ALLOCATION (one debug GPU job)",
)
def test_s15_baseline_trial_scored(box):
    """Run the baseline through the trial template in one debug job, then score its output.

    The job is submitted with plain ``sbatch`` (the submission path through the_lab.api is
    WP4's part of S15); the trial runs exactly as ``autoresearch.trial`` builds it. The score
    from the scorer container must equal the one the public ``score_run`` computes on the
    same folder, and equal the earlier measured value of seed 0 (docs/design/trials.qmd).
    """
    torch = pytest.importorskip("torch")  # noqa: F841
    sys.path.insert(0, str(REPO / "examples"))
    from poisson1d.problem import score_run

    code = box / "code"
    shutil.copytree(
        REPO / "examples",
        code / "examples",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    folder = trial.write_inputs(
        box / "trials", "T-000500", template="poisson", image=IMAGE, entry=[PYTHON, "-m", "poisson1d.train"],
        workdir="examples", seed_key="seed", seed=0, steps_key="train.steps", steps=40000,
        outputs={**OUTPUTS, "files": ["prediction.npy"]}, overrides={},
    )  # fmt: skip
    script = box / "job.sh"
    script.write_text(
        trial.build_script(
            box / "trials", ["T-000500"], batch_id="B-s15", job_python=sys.executable,
            podman_scratch=PODMAN_SCRATCH, memory_mib=2048, flags=["--network=none", "--gpu"], gpus_per_node=4,
        )
    )  # fmt: skip
    job = subprocess.run(
        ["sbatch", "--parsable", "-A", os.environ["AUTORESEARCH_GPU_ALLOCATION"], "-q", "debug", "-C", "gpu",
         "-N", "1", "--gpus=1", "-t", "10", f"--chdir={code}", "-J", "wp8-s15", str(script)],
        capture_output=True, text=True, check=True,
    ).stdout.strip().split(";")[0]  # fmt: skip
    try:
        deadline = time.monotonic() + 25 * 60
        while not (folder / "exit").exists() and time.monotonic() < deadline:
            time.sleep(10)
        assert (folder / "exit").exists(), "the job did not finish in time"
    finally:
        subprocess.run(
            ["scancel", job], capture_output=True, check=False
        )  # no-op once finished
    exit_ = json.loads((folder / "exit").read_text())
    assert exit_["exit_code"] == 0, (folder / "stderr.log").read_text()[-2000:]
    record = scoring.score_trial(
        folder, box / "state" / "runs" / "T-000500" / "scores", eval_src=REPO / "examples", evaluator="poisson1d/score.py",
        version="s15", lab="wp8site", podman_scratch=PODMAN_SCRATCH, flags=FLAGS, timeout_s=300,
    )  # fmt: skip
    expected = score_run(folder / "out")
    print(
        f"\nS15: trial elapsed {exit_['elapsed_s']} s; scorer rel_l2 = {record['cases']['problem']['rel_l2']!r}; score_run = {expected!r}"
    )
    assert (
        record["status"] == "ok" and record["cases"]["problem"]["rel_l2"] == expected
    )  # bit for bit
    assert record["cases"]["problem"]["rel_l2"] == pytest.approx(
        8.9674, abs=1e-3
    )  # docs/design/trials.qmd, 8.2
    again = scoring.score_trial(
        folder, box / "state" / "runs" / "T-000500" / "scores", eval_src=REPO / "examples", evaluator="poisson1d/score.py",
        version="s15b", lab="wp8site", podman_scratch=PODMAN_SCRATCH, flags=FLAGS, timeout_s=300,
    )  # fmt: skip
    assert again["cases"] == record["cases"] and again["outputs"] == record["outputs"]
