"""Tests of the lab side of scoring (``autoresearch/scoring.py``) with a fake ``podman-hpc``.

The fake plays the part of the container: it records its argument list, environment and
standard input, maps the ``-v`` mounts to host folders, and calls ``scorer.score_outputs`` on
them (the same function the real container runs), or misbehaves in the way a mode file says
(crash, hang, two files, a huge file, a lie about the version, no file, slow). The real thing
is checked on a login node by ``tests/site/test_scorer_site.py``.
"""

import hashlib
import json
import os
import shutil
import stat
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest
from autoresearch import scorer, scoring, trial
from autoresearch.agent import (
    CONTAINER_LIMITS,
    agent_run_command,
    write_env_file,
)
from autoresearch.trial import podman_env
from scorer_helpers import (
    EVALUATOR,
    FLAGS,
    OUTPUTS,
    make_trial,
    npy_bytes,
    score,
    stored,
)

from helpers import gone, run_record

# --- the container's argument list and what it sees ----------------------------------------


def test_exact_argument_list_environment_and_request(lab):
    score(lab)
    (call,) = lab.calls()
    trial_dir, out = lab.trials / "T-000001", lab.trials / "T-000001" / "out"
    assert call["argv"] == [
        "run", "--rm", "--replace", "--interactive", "--name", "testlab--scorer-T-000001", *FLAGS,
        "--cap-drop=all", "--security-opt=no-new-privileges", *CONTAINER_LIMITS, "-e", "HOME=/tmp",
        "-v", f"{out}:/in:ro", "-v", f"{trial_dir}/score/eval:/eval:ro",
        "-v", f"{trial_dir}/score/result:/result", "-v", f"{Path(scorer.__file__).resolve()}:/opt/lab/scorer.py:ro",
        "localhost/img:tag", sys.executable, "-I", "-B", "/opt/lab/scorer.py",
    ]  # fmt: skip
    assert set(call["env"]) - {"LC_CTYPE"} == set(podman_env(lab.root / "podman"))
    assert {k: v for k, v in call["env"].items() if k != "LC_CTYPE"} == podman_env(
        lab.root / "podman"
    )


def test_exactly_one_writable_mount_and_the_hardening_flags_follow_the_site_flags(lab):
    score(lab)
    argv = lab.calls()[0]["argv"]
    volumes = [argv[i + 1] for i, a in enumerate(argv) if a == "-v"]
    assert [v for v in volumes if not v.endswith(":ro")] == [
        f"{lab.trials}/T-000001/score/result:/result"
    ]
    assert argv.index(FLAGS[0]) < argv.index(
        "--cap-drop=all"
    )  # a site flag cannot undo a lab flag
    assert "--security-opt=seccomp=/etc/containers/seccomp.json" in argv
    assert "--annotation=podman_hpc.hook_tool=false" in argv
    assert "--network=none" in argv and "--read-only" in argv


def test_the_request_holds_the_labs_record_of_the_trial_not_the_trials_files(lab):
    folder = make_trial(lab, "T-000002", overrides={"model": "big"}, seed=7)
    (folder / "out" / "config.yaml").write_text(
        "seed: 0\nproblem: easy\n"
    )  # untrusted, never sent
    score(lab, "T-000002")
    # The fake does not keep stdin; the evaluator's record is the lab's inputs.json:
    request = json.loads(
        json.dumps({"trial": json.loads((folder / "inputs.json").read_text())})
    )
    assert request["trial"]["seed"] == 7 and request["trial"]["overrides"] == {
        "model": "big"
    }
    assert stored(lab, "T-000002")["status"] == "ok"


def test_scores_match_a_hand_computation(lab):
    # Errors are (0, 0, 0, 1) against (0, 1, 2, 3): the mean squared error is 1/4.
    record = score(lab)
    assert record["status"] == "ok" and record["cases"] == {"c": {"mse": 0.25}}
    assert record["checks"] == {"refs": 0.0}
    raw = (lab.trials / "T-000001" / "out" / "pred.npy").read_bytes()
    assert record["outputs"] == {"pred.npy": hashlib.sha256(raw).hexdigest()}
    assert record["evaluator_version"] == "v1" and record["failure"] is None
    assert record == stored(lab)


def test_nothing_is_left_behind_and_the_scorer_never_touches_out(lab):
    folder = lab.trials / "T-000001"
    before = {
        p.name: (p.stat().st_mtime_ns, p.read_bytes())
        for p in (folder / "out").iterdir()
    }
    score(lab)
    assert not (folder / "score").exists()
    assert {
        p.name: (p.stat().st_mtime_ns, p.read_bytes())
        for p in (folder / "out").iterdir()
    } == before
    assert sorted(
        p.name for p in (lab.state / "runs" / "T-000001" / "scores").iterdir()
    ) == ["v1.json"]


def test_a_leftover_score_folder_from_a_crash_is_replaced(lab):
    (lab.trials / "T-000001" / "score" / "result").mkdir(parents=True)
    (lab.trials / "T-000001" / "score" / "result" / "result.json").write_text(
        "{}"
    )  # stale
    assert score(lab)["status"] == "ok"


# --- refusals before anything runs ----------------------------------------------------------


@pytest.mark.parametrize("fmt", ["safetensors", "hdf5", "pickle", "npz", None])
def test_formats_other_than_npy_are_refused_before_a_container_starts(lab, fmt):
    make_trial(lab, "T-000002", outputs={**OUTPUTS, "format": fmt})
    with pytest.raises(ValueError, match="not supported; Phase 1 reads"):
        score(lab, "T-000002")
    assert lab.calls() == []


@pytest.mark.parametrize(
    "flags",
    [[], ["--network=host"], ["--network=none", "--privileged"], ["--network=none", "--cap-add=ALL"],
     ["--network=none", "-v", "/:/host"], ["--network=none", "--security-opt=seccomp=unconfined"],
     ["--network=none", "--userns=host"], ["--network=none", "-e", "MOUNT_HOME=1"]],
)  # fmt: skip
def test_flags_that_weaken_the_wall_are_refused(lab, flags):
    with pytest.raises(ValueError, match="--network=none and nothing that weakens"):
        score(lab, flags=flags)
    assert lab.calls() == []


@pytest.mark.parametrize(
    "kw",
    [
        {"evaluator": "../ev.py"}, {"evaluator": "/etc/passwd"}, {"evaluator": "ev.txt"},
        {"evaluator": "missing.py"}, {"version": "../v"}, {"version": ""}, {"version": "v 1"},
        {"lab": "a b"}, {"timeout_s": 0}, {"attempts": 0},
    ],
)  # fmt: skip
def test_bad_arguments_are_refused(lab, kw):
    with pytest.raises((ValueError, FileNotFoundError)):
        score(lab, **kw)
    assert lab.calls() == []


def test_a_trial_whose_out_is_a_link_is_refused(lab):
    folder = make_trial(lab, "T-000002", prediction=None)
    (folder / "out").rmdir()
    (folder / "out").symlink_to(lab.trials / "T-000001" / "out")
    with pytest.raises(FileNotFoundError, match="not a folder"):
        score(lab, "T-000002")


# --- the outcomes: ok, invalid, failed ------------------------------------------------------


def test_an_invalid_output_is_recorded_invalid_with_a_reason(lab):
    make_trial(lab, "T-000002", prediction=(1.0, 2.0))  # wrong shape for the evaluator
    record = score(lab, "T-000002")
    assert record["status"] == "invalid" and "is not (4,)" in record["invalid_reason"]
    assert record["cases"] == {} and record["failure"] is None
    assert stored(lab, "T-000002") == record


@pytest.mark.parametrize(
    "mode", ["crash", "silent", "two_files", "huge", "lie_version", "link_result"]
)
def test_a_scorer_that_misbehaves_is_tried_twice_then_recorded_failed(lab, mode):
    lab.mode(mode)
    record = score(lab)
    assert record["status"] == "failed" and record["failure"] == "scorer_error"
    assert record["cases"] == {} and record["detail"]
    assert len(list(lab.log.glob("run_*"))) == 2  # "twice" (spec Sec. 4)
    assert stored(lab) == record  # no earlier record: the failure is kept
    assert not (lab.trials / "T-000001" / "score").exists()


def test_the_failed_detail_names_the_exit_code_and_is_printable_ascii(lab):
    lab.mode("crash")
    detail = score(lab)["detail"]
    assert (
        "code 3" in detail
        and "boom" in detail
        and detail.isprintable()
        and detail.isascii()
    )


def test_one_crash_then_success_is_recorded_ok(lab):
    lab.mode("crash", "ok")
    record = score(lab)
    assert record["status"] == "ok" and len(list(lab.log.glob("run_*"))) == 2


def test_a_hung_scorer_is_killed_by_name_after_the_timeout(lab):
    lab.mode("hang")
    begin = time.monotonic()
    record = score(lab, timeout_s=0.6)
    assert (
        time.monotonic() - begin < 30
    )  # the hung scorer sleeps 60 s and the bug waits for it; the timeout is 0.6 s
    assert record["status"] == "failed" and "longer than 0.6 s" in record["detail"]
    removals = [c["argv"] for c in lab.calls() if c["argv"][0] == "rm"]
    assert removals == [["rm", "--force", "--time=0", "testlab--scorer-T-000001"]] * 2
    pid = int((lab.log / "pid").read_text())
    for _ in range(50):  # the "container" outlived its client and rm --force ended it
        if gone(pid):
            break
        time.sleep(0.1)
    else:
        pytest.fail("the container process is still alive")


def test_a_failure_never_replaces_a_stored_result(lab):
    first = score(lab)
    lab.mode("crash")
    failed = score(lab)
    assert failed["status"] == "failed" and stored(lab) == first


def test_the_result_must_echo_the_requested_case_set(lab):
    assert score(lab, case_set="sel-v1")["case_set"] == "sel-v1"
    assert stored(lab)["case_set"] == "sel-v1"


# --- re-scoring: a new evaluator version, no trial rerun ------------------------------------


def test_rescoring_under_a_new_version_keeps_the_old_record(lab):
    first_bytes = None
    score(lab)
    path = lab.state / "runs" / "T-000001" / "scores"
    first_bytes = (path / "v1.json").read_bytes()
    (lab.root / "eval" / "ev.py").write_text(
        EVALUATOR.replace("** 2).mean()", "** 2).mean() * 2")
    )  # a corrected evaluator
    second = score(lab, version="v2")
    assert second["cases"] == {
        "c": {"mse": 0.5}
    }  # twice the 1/4 of the first evaluator
    assert (
        path / "v1.json"
    ).read_bytes() == first_bytes  # each decision keeps its version
    assert sorted(p.name for p in path.iterdir()) == ["v1.json", "v2.json"]
    assert (
        second["outputs"] == json.loads(first_bytes)["outputs"]
    )  # the same saved output


def test_rescoring_the_same_output_and_version_changes_nothing(lab):
    first = score(lab)
    path = lab.state / "runs" / "T-000001" / "scores" / "v1.json"
    before = (path.read_bytes(), path.stat().st_mtime_ns)
    time.sleep(1.1)  # a rewrite would change scored_at
    again = score(lab)
    assert again == first and (path.read_bytes(), path.stat().st_mtime_ns) == before


def test_same_output_gives_the_same_score_bit_for_bit(lab):
    rng = np.random.default_rng(0)
    prediction = rng.normal(size=4)
    folders = [make_trial(lab, f"T-00000{i}", prediction=prediction) for i in (2, 3)]
    one, two = score(lab, "T-000002"), score(lab, "T-000003")
    assert folders[0] / "out" != folders[1] / "out"
    assert one["cases"] == two["cases"] and one["outputs"] == two["outputs"]
    assert json.dumps(one["cases"]) == json.dumps(
        two["cases"]
    )  # the floats' digits are identical
    assert (
        float(np.mean((prediction - np.arange(4.0)) ** 2)).hex()
        == one["cases"]["c"]["mse"].hex()
    )


def test_a_changed_output_under_the_same_version_rewrites_the_record(lab):
    score(lab)
    (lab.trials / "T-000001" / "out" / "pred.npy").write_bytes(
        npy_bytes(np.arange(4.0))
    )
    assert score(lab)["cases"] == {"c": {"mse": 0.0}} and stored(lab)["cases"] == {
        "c": {"mse": 0.0}
    }


# --- durable records ------------------------------------------------------------------------


def test_the_record_is_written_with_fsync_of_the_file_and_the_folder(lab, monkeypatch):
    synced = []
    real = os.fsync
    monkeypatch.setattr(
        os,
        "fsync",
        lambda fd: (synced.append(stat.S_ISDIR(os.fstat(fd).st_mode)), real(fd))[1],
    )
    score(lab)
    assert synced == [False, True]  # the temporary file, then its folder
    scores = lab.state / "runs" / "T-000001" / "scores"
    assert [p.name for p in scores.iterdir()] == ["v1.json"]  # no temporary file left


def test_a_crash_while_writing_leaves_the_old_record_whole(lab, monkeypatch):
    score(lab)
    old = (lab.state / "runs" / "T-000001" / "scores" / "v1.json").read_bytes()
    (lab.trials / "T-000001" / "out" / "pred.npy").write_bytes(
        npy_bytes(np.arange(4.0))
    )

    def die(self, target):
        raise OSError("power cut")

    with (
        monkeypatch.context() as patch
    ):  # scoped: undo() would also undo the fixture's patches
        patch.setattr(Path, "replace", die)
        with pytest.raises(OSError, match="power cut"):
            score(lab)
    assert (lab.state / "runs" / "T-000001" / "scores" / "v1.json").read_bytes() == old


# --- one scorer at a time -------------------------------------------------------------------


def test_two_callers_never_run_two_scorers_at_once(lab):
    make_trial(lab, "T-000002")
    lab.mode("slow")
    threads = [
        threading.Thread(target=score, args=(lab, t)) for t in ("T-000001", "T-000002")
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    spans = sorted(
        (
            float((lab.log / f"t0_{t}").read_text()),
            float((lab.log / f"t1_{t}").read_text()),
        )
        for t in ("T-000001", "T-000002")
    )
    assert spans[0][1] <= spans[1][0], f"the two scorers overlapped: {spans}"
    assert (
        stored(lab, "T-000001")["status"] == stored(lab, "T-000002")["status"] == "ok"
    )


# --- hidden runs ----------------------------------------------------------------------------


def hidden_inputs(box, **kw):
    return {
        "template": "stub", "image": "localhost/img:tag", "entry": [sys.executable, "stub.py"],
        "seed_key": "seed", "seed": 1, "steps_key": "steps", "steps": 10, "outputs": OUTPUTS,
        "overrides": {"problem.k_fast": 20}, **kw,
    }  # fmt: skip


@pytest.mark.parametrize(
    ("outputs", "expected"),
    [
        (
            {"format": "npy", "files": []},
            scorer.DEFAULT_MAX_BYTES,
        ),  # no template limit: the spec's default
        ({"format": "npy", "files": [], "max_bytes": 5000}, 5000),  # the template's own
        (
            {"format": "npy", "files": [], "max_entries": 3, "max_depth": 1},
            scorer.DEFAULT_MAX_BYTES,
        ),  # the listing limits are the scorer's, never a template's
    ],
)
def test_create_run_fills_the_output_limits_the_supervisor_will_enforce(
    lab, outputs, expected
):
    shutil.rmtree(lab.trials / "T-000001")  # the fixture's trial has no run record
    run_id = scoring.create_run(lab.state, lab.trials, "baseline", record=run_record(), **hidden_inputs(lab, outputs=outputs))  # fmt: skip
    kept = json.loads((lab.trials / run_id / "inputs.json").read_text())["outputs"]
    assert kept["max_bytes"] == expected
    assert (kept["max_entries"], kept["max_depth"]) == (
        scorer.MAX_ENTRIES,
        scorer.MAX_DEPTH,
    )


def test_hidden_runs_take_ids_from_their_own_sequences_and_never_reuse_one(lab):
    shutil.rmtree(lab.trials / "T-000001")  # the fixture's trial has no run record
    runs = lambda kind, **kw: scoring.create_run(  # noqa: E731
        lab.state, lab.trials, kind, record=run_record(), **hidden_inputs(lab), **kw
    )
    assert runs("full_eval") == "H-000001"
    assert runs("locked_test") == "H-000002"  # H- is shared by both kinds
    assert runs("planted") == "L-000001"  # L- has its own sequence
    assert runs("full_eval") == "H-000003"
    assert runs("noise") == "T-000001"  # visible kinds share the T- sequence
    assert runs("baseline") == "T-000002"
    with pytest.raises(ValueError, match="kind"):
        runs("nonsense")
    with pytest.raises(ValueError, match="only a hidden kind takes a source"):
        scoring.create_run(
            lab.state,
            lab.trials,
            "agent",
            src=lab.trials,
            record=run_record(),
            **hidden_inputs(lab),
        )
    assert not (lab.state / "runs" / "T-000003").exists()  # nothing was left behind
    record = json.loads((lab.state / "runs" / "H-000001" / "run.json").read_text())
    assert record["kind"] == "full_eval" and record["commit"] == "a" * 40
    assert record["overrides"] == ["problem.k_fast=20"] and record["seed"] == 1
    assert (lab.trials / "H-000001" / "out").is_dir() and (
        lab.trials / "H-000001" / "inputs.json"
    ).is_file()
    assert stat.S_IMODE((lab.trials / "H-000001").stat().st_mode) == 0o700


def test_a_refused_hidden_run_leaves_no_folder_and_burns_no_id(lab):
    with pytest.raises(ValueError, match="is set by the lab"):
        scoring.create_run(
            lab.state,
            lab.trials,
            "full_eval",
            record=run_record(),
            **hidden_inputs(lab, overrides={"hydra.run.dir": "x"}),
        )
    assert (
        list((lab.state / "runs").iterdir()) == []
        and not (lab.trials / "H-000001").exists()
    )
    assert (
        scoring.create_run(
            lab.state,
            lab.trials,
            "full_eval",
            record=run_record(),
            **hidden_inputs(lab),
        )
        == "H-000001"
    )


def test_cases_and_methods_are_copied_and_mounted_read_only_for_their_kinds_only(
    lab, tmp_path
):
    src = tmp_path / "src"
    (src / "pkg").mkdir(parents=True)
    (src / "pkg" / "m.py").write_text("x = 1\n")
    full = scoring.create_run(
        lab.state,
        lab.trials,
        "full_eval",
        record=run_record(),
        src=src,
        **hidden_inputs(lab),
    )
    planted = scoring.create_run(
        lab.state,
        lab.trials,
        "planted",
        record=run_record(),
        src=src,
        **hidden_inputs(lab),
    )
    plain = make_trial(lab, "T-000009")
    assert (lab.trials / full / "cases" / "pkg" / "m.py").is_file() and not (
        lab.trials / full / "methods"
    ).exists()
    assert (lab.trials / planted / "methods" / "pkg" / "m.py").is_file() and not (
        lab.trials / planted / "cases"
    ).exists()

    def mounts(trial_id):
        argv = trial.step_command(
            tmp_path / "code",
            lab.trials / trial_id,
            tmp_path / "podman",
            2048,
            ["--network=none"],
            "n",
        )
        return {
            argv[i + 1].split(":")[1]: argv[i + 1]
            for i, a in enumerate(argv)
            if a == "-v"
        }, argv

    full_mounts, full_argv = mounts(full)
    assert (
        full_mounts["/cases"] == f"{lab.trials / full}/cases:/cases:ro"
        and "/private" not in full_mounts
    )
    private_mounts, private_argv = mounts(planted)
    assert private_mounts["/private"] == f"{lab.trials / planted}/methods:/private:ro"
    assert (
        "PYTHONPATH=/private" in private_argv and "PYTHONPATH=/private" not in full_argv
    )
    plain_mounts, plain_argv = mounts(plain.name)
    assert set(plain_mounts) == {
        trial.WORK,
        trial.INPUTS,
        trial.LAUNCHER,
        trial.OUT,
    }  # unchanged
    assert not any("PYTHONPATH" in a for a in plain_argv)
    # Never a score/ or refs/ folder: a hidden run's code cannot reach its references.
    assert not any("/score" in a or "/refs" in a for a in full_argv + private_argv)


def test_hidden_scoring_mounts_only_its_own_outputs_and_refs_and_removes_the_copies(
    lab, tmp_path
):
    cases, refs = tmp_path / "cases_src", tmp_path / "refs_src"
    for folder in (cases, refs):
        folder.mkdir()
    (cases / "inputs.txt").write_text("case inputs")
    (refs / "case.npy").write_bytes(npy_bytes(np.arange(4.0)))
    hidden = scoring.create_run(
        lab.state,
        lab.trials,
        "full_eval",
        record=run_record(),
        src=cases,
        **hidden_inputs(lab),
    )
    other = scoring.create_run(
        lab.state, lab.trials, "full_eval", record=run_record(), **hidden_inputs(lab)
    )
    for trial_id in (hidden, other):
        (lab.trials / trial_id / "out" / "pred.npy").write_bytes(
            npy_bytes(np.array([0.0, 1.0, 2.0, 4.0]))
        )
    record = score(lab, hidden, refs_src=refs, version="priv-1")
    assert record["checks"] == {"refs": 1.0}  # the evaluator was handed /refs
    argv = lab.calls()[0]["argv"]
    sources = [argv[i + 1].split(":")[0] for i, a in enumerate(argv) if a == "-v"]
    assert (
        f"{lab.trials / hidden}/score/refs" in sources
        and f"{lab.trials / hidden}/out" in sources
    )
    for source in (
        sources
    ):  # nothing of another trial, of the lab state, or of the private repository
        assert source.startswith(f"{lab.trials / hidden}/") or source == str(
            Path(scorer.__file__).resolve()
        )
    assert (
        not (lab.trials / hidden / "score").exists()
        and not (lab.trials / hidden / "cases").exists()
    )
    assert (lab.trials / other / "out" / "pred.npy").exists()
    visible = score(lab)  # a visible trial's scorer is not given references
    assert visible["checks"] == {"refs": 0.0}
    assert "/refs" not in " ".join(lab.calls()[1]["argv"])


# --- R-VIEW: where a hidden run's score can and cannot be seen ------------------------------


def test_agent_view_shows_visible_runs_and_nothing_of_hidden_ones(lab):
    record = score(lab)
    for kind in (
        "agent",
        "noise",
        "baseline",
        "review_test",
        "skeptic_rerun",
        "boundary_test",
    ):
        assert scoring.agent_view(kind, record) == record
    for kind in ("full_eval", "locked_test", "planted"):
        assert scoring.agent_view(kind, record) is None


def test_a_hidden_score_is_written_only_to_lab_private_folders(lab, tmp_path):
    """Score a hidden run, then search every folder an agent container can mount for its numbers."""
    agent = tmp_path / "agents" / "student1-g1"
    roots = {
        n: tmp_path / n
        for n in ("notebook", "library", "mirror.git", "claude-code", "hooks")
    }
    for folder in (agent / "clone", agent / "home", agent / "sock", *roots.values()):
        folder.mkdir(parents=True)
    (tmp_path / "role.md").write_text("role")
    (tmp_path / "agents").chmod(0o700)
    write_env_file(tmp_path / "agents" / "env", {"THE_LAB_PASSWORD": "pw"})
    hidden = scoring.create_run(
        lab.state, lab.trials, "full_eval", record=run_record(), **hidden_inputs(lab)
    )
    (lab.trials / hidden / "out" / "pred.npy").write_bytes(
        npy_bytes(np.array([0.0, 1.5, 2.0, 3.0]))
    )
    before = {p for p in tmp_path.rglob("*")}
    record = score(lab, hidden)
    created = (
        {p for p in tmp_path.rglob("*")} - before - set(lab.log.iterdir())
    )  # not the fake's own log
    # Everything scoring created is under the hidden run's own record or trial folder (or the lock).
    allowed = (
        lab.state / "runs" / hidden,
        lab.trials / hidden,
        lab.trials / ".scorer.lock",
    )
    assert created and all(
        any(p == a or a in p.parents for a in allowed) for p in created
    ), created
    # The agent's mounts, built by the real launch function, hold nothing of the lab's state or trials.
    argv = agent_run_command(
        image="img", name="lab-student1-g1", agent_id="student1-g1", model="claude-haiku-5-5", effort="low",
        session_id="6f1c2a9e-0d4b-4c51-9a7e-3b2f8d1e5c40", resume=False, agent_flags=["--network=pasta:--map-guest-addr,none"],
        env_file=tmp_path / "agents" / "env", clone=agent / "clone", home=agent / "home", socket_dir=agent / "sock",
        managed_dir=roots["claude-code"], role_file=tmp_path / "role.md",
        read_only_mounts={"/lab/notebook": roots["notebook"], "/lab/library": roots["library"], "/lab/mirror.git": roots["mirror.git"], "/opt/lab/hooks": roots["hooks"]},
    )  # fmt: skip
    host_paths = [
        Path(argv[i + 1].split(":")[0]) for i, a in enumerate(argv) if a == "-v"
    ]
    for path in host_paths:
        assert lab.trials not in (path, *path.parents) and lab.state not in (
            path,
            *path.parents,
        )
        assert path not in (lab.trials, lab.state) and not path.is_relative_to(
            lab.root / "trials"
        )
    needles = {hidden, repr(record["cases"]["c"]["mse"])}  # the run's id and its score
    for path in (
        p for root in (*roots.values(), agent) for p in root.rglob("*") if p.is_file()
    ):
        assert not any(n in path.read_bytes().decode("latin1") for n in needles), path
    assert scoring.agent_view("full_eval", record) is None
