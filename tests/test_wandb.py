"""The lab's own upload of finished visible trials to Weights & Biases (``Submission.upload``, D-072; owner's choice C of Q-UI-4).

The real W&B library runs in the upload child in **offline mode** (``WANDB_MODE=offline`` goes into that child's environment by the
``uploads`` fixture below), so no test needs a network or a key; the key is a made-up string. The library has no documented reader of
an offline run, so the tests read the run file as bytes: W&B stores each logged key and each value as JSON text in it, so a name or a
number the lab sent is found as text, and so is anything the lab must not send (a host name, a path). What the child reports is checked
too. A tiny fake child (``tests/fakes/rread_child.py``, ``FAKE_WANDB``) fails or hangs the upload on request. The one test that talks to
W&B is ``tests/site/test_wandb_site.py``.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import warnings
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from autoresearch import agent, rread, submission
from autoresearch.durable import read_jsonl
from autoresearch.pings import emit
from pydantic import ValidationError

from helpers import (
    LOG_ROWS,
    PROXY_AGENTS,
    Clock,
    gone,
    make_phase1,
    plant_hidden,
    plant_lab,
    plant_run,
    wait_for,
)
from test_console_pages import crawl, rig_for
from test_submission_scoring import finish, settle_scoring

KEY = (
    "k" * 40
)  # a made-up key: it must never be found anywhere but in the upload child's environment
ENTITY, PROJECT = "acme-lab", "secret-proj"
SETTINGS = {"entity": ENTITY, "project": PROJECT, "key_file": "secrets/wandb_key"}
START = datetime(
    2026, 12, 16, 10, 30, tzinfo=UTC
)  # not a fixed time of an hourly schedule
CASES = {"c1": {"rel_l2": 0.1, "linf": 0.2}, "c2": {"rel_l2": 0.3, "linf": 0.6}}


@pytest.fixture
def uploads(monkeypatch):
    """Record every ``wandb`` child of the lab (its request and the environment the lab gave it) and make it run offline.

    ``mode`` is added to the child's environment (``{"FAKE_WANDB": "fail"}``), ``timeout`` replaces its deadline.
    """
    seen = SimpleNamespace(requests=[], envs=[], children=[], mode={}, timeout=None)
    tracked = (
        rread.Child
    )  # the conftest's, which ends every child at the end of the test

    class Offline(tracked):
        def __init__(self, request, timeout_s, env=None, **kwargs):
            if request["op"] == "wandb":
                seen.requests.append(request)
                seen.envs.append(env)
                env, timeout_s = (
                    {**env, "WANDB_MODE": "offline", **seen.mode},
                    seen.timeout or timeout_s,
                )
            super().__init__(request, timeout_s, env, **kwargs)
            if request["op"] == "wandb":
                seen.children.append(self)

    monkeypatch.setattr(rread, "Child", Offline)
    return seen


@pytest.fixture
def spawned(monkeypatch):
    """Record the argument list and environment (``None``: inherited) of every process the test starts, through ``subprocess.Popen``."""
    calls, real = [], subprocess.Popen

    class Recording(real):
        def __init__(self, args, *a, **kw):
            calls.append((args, kw.get("env")))
            super().__init__(args, *a, **kw)

    monkeypatch.setattr(subprocess, "Popen", Recording)
    return calls


def make_lab(tmp_path, *, wandb=True, key_mode=0o600, clock=None, **settings):
    """A lab of ``make_phase1`` whose ``lab.yaml`` has a ``wandb`` block (unless ``wandb`` is false) and the mode-600 key file of it; ``lab.clock`` is its :class:`Clock`, by default frozen at :data:`START`.

    A test that submits real trials needs ``clock=Clock()``: the packing wait counts from the real time a run was submitted.
    """
    secrets = tmp_path / "private" / "secrets"
    secrets.mkdir(parents=True)
    (secrets / "wandb_key").write_text(KEY + "\n")
    (secrets / "wandb_key").chmod(key_mode)
    clock = clock or Clock(START)
    lab = make_phase1(
        tmp_path,
        clock=clock,
        lab_changes={"wandb": {**SETTINGS, **settings}} if wandb else {},
    )
    lab.clock = clock
    return lab


def trial(lab, seed=0, state="counted", kind="agent", **fields):
    """Plant a run with scores and a train log; return its id. A visible run belongs to ``A-001``."""
    visible = kind in submission.scoring.VISIBLE_KINDS
    fields = (
        {
            "approach": "A-001",
            "student": "student1-g1",
            "cases": CASES,
            "overrides": {"optim.lr": 0.1},
            **fields,
        }
        if visible
        else fields
    )
    return plant_run(lab, kind, seed, state=state, **fields)


def to_next_time(lab, minutes=60):
    """Move the clock to the next fixed time of an upload every ``minutes`` minutes (a multiple of it since midnight UTC)."""
    now, every = lab.clock.now().timestamp(), minutes * 60
    lab.clock.advance(seconds=(now // every + 1) * every - now)


def upload_pass(lab, minutes=60):
    """Run one whole pass at the next fixed time (after the call that fixes the first one); return the trials uploaded since the call."""
    before = set(lab.sub.uploaded)
    lab.sub.upload()  # the first call after a start only notes the time: a start is not a fixed time
    to_next_time(lab, minutes)
    lab.sub.upload()
    wait_for(
        lambda: (lab.sub.upload(), lab.sub.uploader is None)[1],
        "the pass to end",
        timeout=90,
    )
    return lab.sub.uploaded - before


def cmdline(pid):
    """Return the command line of process ``pid``, or an empty string if it has ended."""
    try:
        return Path(f"/proc/{pid}/cmdline").read_text()
    except OSError:
        return ""


def run_file(lab, name):
    """Return the bytes of the offline run file of trial ``name`` that the library left in the lab's W&B folder (its folder carries the run id)."""
    run_id = lab.sub.lab.wandb_run(name)
    [file] = (lab.root / "wandb" / "wandb").glob(
        f"offline-run-*-{run_id}/run-{run_id}.wandb"
    )
    return file.read_bytes()


# --- what is uploaded ------------------------------------------------------------------------


def test_a_pass_uploads_the_curves_scores_charge_time_and_settings_of_a_finished_trial_and_nothing_of_the_machine(
    tmp_path, uploads
):
    lab = make_lab(tmp_path)
    t = trial(lab, 0)
    assert upload_pass(lab) == {t}
    [request] = uploads.requests
    assert (request["entity"], request["project"]) == (ENTITY, PROJECT) and [
        i["trial"] for i in request["items"]
    ] == [t]
    [item] = request["items"]
    assert set(item["curves"]) == {"loss", "lr"} and len(
        item["curves"]["loss"]["points"]
    ) == len(LOG_ROWS)  # every measure of the log, through the ``series`` read
    assert item["config"] == {"kind": "agent", "problem": "P-001", "approach": "A-001", "student": "student1-g1", "template": "poisson", "overrides": item["config"]["overrides"], "seed": 0, "steps": 100, "state": "counted"}  # fmt: skip
    assert item["summary"]["scores"]["cases"] == CASES and item["summary"]["scores"]["mean"] == {"linf": pytest.approx(0.4), "rel_l2": pytest.approx(0.2)}  # fmt: skip
    assert (
        item["summary"]["charge_node_hours"] == 0.05
        and item["summary"]["elapsed_s"] == 1800.0
    )
    data = run_file(lab, t)  # the library's own offline run file
    for text in (
        t,
        "loss",
        "lr",
        "0.0909091",
        "rel_l2",
        "linf",
        "poisson",
        "student1-g1",
        "A-001",
        "1800",
        "0.05",
        "autoresearch",
    ):
        assert text.encode() in data, text
    for private in (
        socket.gethostname(),
        os.environ.get("USER", ""),
        str(tmp_path),
        sys.executable,
    ):  # the machine's name, the user, the paths: none leaves the site
        assert len(private) < 4 or private.encode() not in data, private
    assert not list(
        (lab.root / "wandb" / "wandb").glob("offline-run-*/files/wandb-metadata.json")
    )  # the library's own record of the machine
    [event] = [
        e for e in read_jsonl(lab.sub.events.path) if e["event"] == "wandb.uploaded"
    ]
    assert event["data"] == {"trials": [t]} and [e for e in read_jsonl(lab.sub.events.path) if e["event"] == "wandb.failed"] == []  # fmt: skip
    run_id = f"{lab.sub.lab.lab.instance}--{t}"
    assert item["id"] == lab.sub.lab.wandb_run(t) == run_id
    assert uploads.children[0].lines == [
        {"trial": t, "id": run_id}
    ]  # the run id is the lab's instance name and the trial id (Q-UI-19)
    assert run_id.encode() in data


def test_the_run_id_names_the_lab_and_the_trial_so_two_labs_in_one_project_never_share_a_run_and_wandb_accepts_every_instance_name(
    tmp_path,
):
    with (
        warnings.catch_warnings()
    ):  # the library's import warnings are errors under this project's pytest settings
        warnings.simplefilter("ignore")
        import wandb

    first, second = make_lab(tmp_path / "a"), make_lab(tmp_path / "b")
    second.sub.lab = second.sub.lab.model_copy(update={"lab": second.sub.lab.lab.model_copy(update={"instance": "other-lab"})})  # fmt: skip
    ids = {lab.sub.lab.wandb_run("T-000001") for lab in (first, second)}
    assert (
        ids == {f"{first.sub.lab.lab.instance}--T-000001", "other-lab--T-000001"}
        and len(ids) == 2
    )  # the same trial id, two runs
    for name in (
        "a",
        "test-lab",
        "lab-2-x",
        "0",
        "a" * 63,
    ):  # what the lab accepts as an instance name (agent.LAB_NAME)
        assert agent.LAB_NAME.fullmatch(name) and "--" not in name
        wandb.Settings(
            run_id=f"{name}--T-000123"
        )  # raises if the library refuses the id (wandb 0.31.3, Settings.validate_run_id)
    with pytest.raises(
        Exception, match="cannot contain"
    ):  # the check is live: the library does refuse an id with a ``/``
        wandb.Settings(run_id="a/b--T-000123")
    for char in (
        "/\\#?%:;,' _.A"
    ):  # every character W&B refuses in an id, and the ones a name may not have
        assert not agent.LAB_NAME.fullmatch(f"a{char}b"), char
    assert not agent.LAB_NAME.fullmatch(
        "a--b"
    )  # so ``--`` splits an id into its lab and trial without doubt


def test_a_failed_and_an_invalid_trial_are_uploaded_without_scores_and_every_other_state_waits(
    tmp_path, uploads
):
    lab = make_lab(tmp_path)
    failed, invalid = trial(lab, 0, "failed", failure="nonzero_exit", cases=None), trial(lab, 1, "invalid", cases=CASES, status="invalid")  # fmt: skip
    waiting = {
        s: trial(lab, i + 2, s, cases=None)
        for i, s in enumerate(("pending", "running", "cancelled"))
    }
    finished = trial(lab, 5, "running", cases=None)
    lab.sub.move([finished], "finished")
    assert upload_pass(lab) == {failed, invalid}
    items = {i["trial"]: i for i in uploads.requests[0]["items"]}
    assert (
        items[failed]["summary"]["scores"] is None
        and items[failed]["config"]["state"] == "failed"
    )
    assert (
        items[invalid]["summary"]["scores"] is None
    )  # an invalid trial's cases are not a score
    assert (
        not set(waiting.values()) & lab.sub.uploaded
        and finished not in lab.sub.uploaded
    )
    lab.sub.move(
        [finished], "scored"
    )  # the scorer has finished with it: now it is uploaded, at the next fixed time
    assert upload_pass(lab) == {finished}


def test_hidden_kinds_and_non_t_ids_are_never_uploaded_whatever_they_wrote(
    tmp_path, uploads
):
    lab = make_lab(tmp_path)
    visible = trial(lab, 0)
    hidden = plant_hidden(lab)
    for h in (
        hidden
    ):  # a planted file that looks like a W&B run, and a train log with measures
        (lab.root / "trials" / h / "out" / "wandb" / "offline-run-x").mkdir(
            parents=True
        )
        (
            lab.root / "trials" / h / "out" / "wandb" / "offline-run-x" / "run-x.wandb"
        ).write_bytes(b"HIDDEN")
    assert upload_pass(lab) == {visible}
    sent = json.dumps(uploads.requests)
    assert (
        not set(hidden) & {i["trial"] for r in uploads.requests for i in r["items"]}
        and "HIDDEN" not in sent
    )
    assert all(
        i["trial"].startswith("T-") for r in uploads.requests for i in r["items"]
    )
    assert (
        "0.123456789" not in sent and "H-0" not in sent and "L-0" not in sent
    )  # the planted hidden score and ids
    assert lab.sub.uploaded == {visible} and not [e for e in read_jsonl(lab.sub.events.path) if e["event"] == "wandb.uploaded" and set(e["data"]["trials"]) & set(hidden)]  # fmt: skip


def test_each_trial_is_uploaded_once_across_passes_and_across_a_restart(
    tmp_path, uploads
):
    lab = make_lab(tmp_path)
    first = trial(lab, 0)
    assert upload_pass(lab) == {first}
    assert (
        upload_pass(lab) == set() and len(uploads.requests) == 1
    )  # nothing new: no child at all
    second = trial(lab, 1)
    assert upload_pass(lab) == {second} and [
        i["trial"] for i in uploads.requests[1]["items"]
    ] == [second]
    again = lab.reopen()  # a restart reads what was uploaded from the journal
    assert again.uploaded == {first, second}
    lab.sub = again
    assert upload_pass(lab) == set() and len(uploads.requests) == 2


# --- when ------------------------------------------------------------------------------------


def test_uploads_happen_at_fixed_times_only_never_at_a_start_or_a_finished_trial(
    tmp_path, uploads
):
    lab = make_lab(tmp_path)  # 10:30
    t = trial(lab, 0)
    lab.sub.upload()
    assert uploads.requests == []  # the start (the first call) is not a fixed time
    lab.clock.advance(minutes=29, seconds=59)  # 10:59:59
    lab.sub.upload()
    late = trial(
        lab, 1
    )  # a trial that finishes at 10:59:59 is not uploaded at once either
    assert uploads.requests == []
    lab.clock.advance(seconds=1)  # 11:00:00
    lab.sub.upload()
    assert [i["trial"] for i in uploads.requests[0]["items"]] == [t, late]
    wait_for(
        lambda: (lab.sub.upload(), lab.sub.uploader is None)[1],
        "the pass to end",
        timeout=90,
    )
    trial(lab, 2)
    lab.clock.advance(minutes=59)  # 11:59
    lab.sub.upload()
    assert len(uploads.requests) == 1
    lab.clock.advance(minutes=1)  # 12:00
    lab.sub.upload()
    assert len(uploads.requests) == 2


def test_every_minutes_sets_the_spacing_of_the_fixed_times(tmp_path, uploads):
    lab = make_lab(tmp_path, every_minutes=15)
    trial(lab, 0)
    lab.sub.upload()
    lab.clock.advance(minutes=14, seconds=59)  # 10:44:59
    lab.sub.upload()
    assert uploads.requests == []
    lab.clock.advance(seconds=1)  # 10:45
    lab.sub.upload()
    assert len(uploads.requests) == 1


def test_step_polls_the_upload_like_the_scorer(tmp_path, uploads):
    lab = make_lab(tmp_path)
    t = trial(lab, 0)
    lab.sub.step()
    to_next_time(lab)
    wait_for(
        lambda: (lab.sub.step(), t in lab.sub.uploaded)[1],
        "the upload through step",
        timeout=90,
    )


# --- where the record lives, and what agents can read ----------------------------------------


def test_no_w_and_b_field_reaches_an_agent_and_the_upload_changes_no_trial(
    tmp_path, uploads
):
    lab = make_lab(tmp_path)
    t = trial(lab, 0)
    before = (lab.sub.state(t), lab.sub.results[t].model_dump(), (lab.sub.state_dir / "runs" / t / "result.json").read_text(), lab.sub.spent())  # fmt: skip
    assert upload_pass(lab) == {t}
    assert before == (lab.sub.state(t), lab.sub.results[t].model_dump(), (lab.sub.state_dir / "runs" / t / "result.json").read_text(), lab.sub.spent())  # fmt: skip
    body = json.dumps(lab.call(PROXY_AGENTS["student"], "get_trial", trial=t)) + json.dumps(lab.call(PROXY_AGENTS["student"], "lab_state"))  # fmt: skip
    visible_to_agents = body + "".join(
        line for _, _, line in lab.view.items("student1-g1", 0)[1]
    )
    for word in ("wandb", "W&B", "Weights", ENTITY, PROJECT):
        assert word.lower() not in visible_to_agents.lower(), word
    assert (
        "wandb.uploaded" in (lab.sub.events.path).read_text()
    )  # it is in the journal, which no agent reads and the lab's views filter


# --- the key ---------------------------------------------------------------------------------


def test_the_key_reaches_only_the_upload_childs_environment_and_its_own_folders(
    tmp_path, uploads, spawned
):
    lab = make_lab(tmp_path, clock=Clock())
    [t] = finish(
        lab
    )  # a job runs, and the scorer child scores it: the processes of a trial's life
    settle_scoring(lab)
    assert (
        not [k for k in os.environ if k.startswith("WANDB")]
        and KEY not in os.environ.values()
    )
    assert upload_pass(lab) == {t}
    assert (
        not [k for k in os.environ if k.startswith("WANDB")]
        and KEY not in os.environ.values()
    )  # the lab never held it in its own environment
    holders = [args for args, env in spawned if env and KEY in env.values()]
    assert holders == [rread.CHILD]  # one process has the key: the upload child
    others = [(args, env) for args, env in spawned if not (env and KEY in env.values())]
    assert len(others) >= 3 and all(KEY not in json.dumps(args) and not any(KEY in v for v in (env or {}).values()) for args, env in others)  # fmt: skip
    assert KEY not in json.dumps(
        uploads.requests
    )  # not in the request on its standard input either
    [env] = uploads.envs
    folder = lab.root / "wandb"
    assert env == {"WANDB_API_KEY": KEY, "WANDB_ERROR_REPORTING": "false", "HOME": str(folder), **{f"WANDB_{n}": str(folder) for n in ("DIR", "CONFIG_DIR", "CACHE_DIR", "DATA_DIR")}}  # fmt: skip
    assert folder.stat().st_mode & 0o777 == 0o700 and not str(folder).startswith(
        str(Path.home())
    )


@pytest.mark.parametrize("mode", [0o644, 0o640, 0o604, 0o666])
def test_a_key_file_that_others_can_read_is_refused_at_the_start(tmp_path, mode):
    with pytest.raises(ValueError, match="mode 600"):
        make_lab(tmp_path, key_mode=mode)


def test_a_key_file_that_is_a_link_or_missing_is_refused_at_the_start(tmp_path):
    lab = make_lab(tmp_path)
    (lab.private / "secrets" / "link").symlink_to(lab.private / "secrets" / "wandb_key")

    def start(
        key_file,
    ):  # a new Submission over the same folders: the key file is checked in its constructor
        return submission.Submission(
            lab=lab.sub.lab.model_copy(update={"wandb": submission.Wandb(**{**SETTINGS, "key_file": key_file})}), site=lab.sub.site,
            private=lab.private, root=lab.root, notebook=lab.notebook, events=lab.events, decisions=lab.decisions, clients=lab.sub.clients,
            agent_state=lab.sub.agent_state, fetch=lab.sub.fetch, provenance=lab.sub.provenance,
        )  # fmt: skip

    with pytest.raises(ValueError, match="regular file"):
        start("secrets/link")
    with pytest.raises(FileNotFoundError):
        start("secrets/none")


def test_a_key_file_whose_mode_changes_after_the_start_fails_the_pass_without_a_child(
    tmp_path, uploads, caplog
):
    lab = make_lab(tmp_path)
    trial(lab, 0)
    (lab.private / "secrets" / "wandb_key").chmod(0o644)
    assert (
        upload_pass(lab) == set()
        and uploads.requests == []
        and lab.sub.uploader is None
    )
    assert (
        lab.sub.upload_failures == 1
        and "mode 600" in caplog.text
        and KEY not in caplog.text
    )


def test_a_scratch_folder_that_is_a_link_fails_the_pass_without_a_child(
    tmp_path, uploads, caplog
):
    lab = make_lab(tmp_path)
    trial(lab, 0)
    (tmp_path / "linked").symlink_to(lab.root)
    lab.sub.root = (
        tmp_path / "linked"
    )  # the lab's scratch folder reached through a link: ``root`` of the W&B folder check
    assert upload_pass(lab) == set() and uploads.requests == [] and lab.sub.uploader is None  # fmt: skip
    assert lab.sub.upload_failures == 1 and "real folder" in caplog.text


@pytest.mark.parametrize(
    "key_file",
    ["/etc/passwd", "../outside", "secrets/../../outside", "", ".hidden/key"],
)
def test_the_key_file_is_relative_to_the_private_repository_and_stays_inside_it(
    key_file,
):
    with pytest.raises(ValidationError):
        submission.Wandb(**{**SETTINGS, "key_file": key_file})


@pytest.mark.parametrize(
    "change",
    [
        {"entity": "a b"},
        {"project": "a/b"},
        {"project": "x?y"},
        {"entity": ""},
        {"every_minutes": 0},
        {"max_bytes": 5},
    ],
)
def test_the_block_refuses_names_that_do_not_belong_in_a_link_and_unknown_keys(change):
    with pytest.raises(ValidationError):
        submission.Wandb(**{**SETTINGS, **change})
    assert submission.Wandb(**SETTINGS).every_minutes == 60


# --- failure ---------------------------------------------------------------------------------


def test_a_failed_pass_is_retried_after_1_4_and_16_minutes_then_raises_wandb_failed_once_and_waits_for_the_next_fixed_time(
    tmp_path, uploads, caplog
):
    lab = make_lab(tmp_path)
    t = trial(lab, 0)
    uploads.mode = {"FAKE_WANDB": "fail"}

    def wait():
        wait_for(
            lambda: (lab.sub.upload(), lab.sub.uploader is None)[1],
            "the child to end",
            timeout=60,
        )

    lab.sub.upload()
    to_next_time(lab)
    for failures, gap in ((1, 60), (2, 240), (3, 960)):
        lab.sub.upload()
        wait()
        assert (
            lab.sub.upload_failures == failures
            and lab.sub.upload_retry == lab.clock.now().timestamp() + gap
        )
        lab.clock.advance(seconds=gap - 1)
        lab.sub.upload()
        assert len(uploads.requests) == failures  # not yet
        lab.clock.advance(seconds=1)
    lab.sub.upload()
    wait()
    assert (
        len(uploads.requests) == 4
        and lab.sub.upload_failures == 4
        and lab.sub.upload_retry == 0.0
    )
    [ping] = [
        e for e in read_jsonl(lab.sub.events.path) if e["event"] == "wandb.failed"
    ]
    assert (
        ENTITY not in ping["summary"]
        and PROJECT not in ping["summary"]
        and KEY not in json.dumps(ping)
    )
    lab.clock.advance(minutes=30)
    lab.sub.upload()
    assert len(uploads.requests) == 4  # no more tries until the next fixed time
    upload_pass(
        lab
    )  # the fifth failure in a row: the next fixed time tries again, and does not ping again
    assert len(uploads.requests) == 5 and lab.sub.upload_failures == 5 and len([e for e in read_jsonl(lab.sub.events.path) if e["event"] == "wandb.failed"]) == 1  # fmt: skip
    assert (
        "W&B upload failed" in caplog.text
        and lab.sub.uploaded == set()
        and lab.sub.state(t) == "counted"
    )  # nothing about the trial changed
    uploads.mode = {}
    assert (
        upload_pass(lab) == {t} and lab.sub.upload_failures == 0
    )  # a success ends the run of failures


def test_the_trial_that_failed_goes_last_in_the_next_pass_so_it_cannot_block_the_others(
    tmp_path, uploads
):
    lab = make_lab(tmp_path)
    first, second = trial(lab, 0), trial(lab, 1)
    uploads.mode = {"FAKE_WANDB": "fail"}
    upload_pass(lab)
    assert [i["trial"] for i in uploads.requests[0]["items"]] == [
        first,
        second,
    ] and lab.sub.upload_stalls == {first: 1}
    lab.clock.advance(seconds=60)
    lab.sub.upload()
    assert [i["trial"] for i in uploads.requests[1]["items"]] == [
        second,
        first,
    ]  # the culprit last


def test_a_hung_child_is_killed_at_its_deadline_and_the_library_service_process_it_started_ends_with_it(
    tmp_path, uploads
):
    lab = make_lab(tmp_path)
    t = trial(lab, 0)
    uploads.mode, uploads.timeout = {"FAKE_WANDB": "hang"}, 8
    lab.sub.upload()
    to_next_time(lab)
    lab.sub.upload()
    [child] = uploads.children
    services = []

    def service_started():  # the library starts ``wandb-core --pid <its parent>``
        services[:] = [
            int(p.name)
            for p in Path("/proc").glob("[0-9]*")
            if "wandb-core" in cmdline(p.name)
            and f"--pid\0{child.proc.pid}\0" in cmdline(p.name)
        ]
        return services

    wait_for(service_started, "the library's service process", timeout=30)
    assert (
        os.getpgid(services[0]) != child.proc.pid
    )  # it left the child's process group: a group kill does not reach it, so it must end by itself when its parent dies
    wait_for(
        lambda: (lab.sub.upload(), lab.sub.uploader is None)[1],
        "the kill at the deadline",
        timeout=60,
    )
    assert child.timed_out
    wait_for(
        lambda: gone(child.proc.pid) and all(gone(p) for p in services),
        "the child and the service process to be gone",
        timeout=10,
    )
    assert (
        lab.sub.uploaded == set()
        and lab.sub.upload_failures == 1
        and lab.sub.upload_retry > 0
        and lab.sub.state(t) == "counted"
    )


def test_a_pass_that_stops_making_progress_is_killed_after_one_trials_time_not_the_whole_pass(
    tmp_path, uploads, monkeypatch
):
    # Review of D-072: the deadline was 120 s per trial of the pass plus 60 s, so a full pass that hung (a network that
    # stops during ``run.finish``) held the upload for 3.4 hours, and ``wandb.failed`` came only after four of them.
    monkeypatch.setattr(submission, "UPLOAD_TRIAL_S", 3)
    lab = make_lab(tmp_path)
    for seed in range(3):
        trial(lab, seed)
    uploads.mode = {"FAKE_WANDB": "hang"}
    lab.sub.upload()
    to_next_time(lab)
    lab.sub.upload()
    [child] = uploads.children
    assert child.deadline - time.monotonic() <= 3
    wait_for(
        lambda: (lab.sub.upload(), lab.sub.uploader is None)[1],
        "the kill",
        timeout=20,
    )
    assert child.timed_out and lab.sub.upload_failures == 1


def test_closing_the_submission_kills_a_running_upload_child(tmp_path, uploads):
    lab = make_lab(tmp_path)
    trial(lab, 0)
    uploads.mode = {"FAKE_WANDB": "hang"}
    lab.sub.upload()
    to_next_time(lab)
    lab.sub.upload()
    [child] = uploads.children
    assert not gone(child.proc.pid)
    lab.sub.close()
    wait_for(lambda: gone(child.proc.pid), "the child to be gone", timeout=10)
    assert lab.sub.uploader is None


def test_an_upload_failure_never_stops_the_step_loop(tmp_path, uploads):
    lab = make_lab(tmp_path)
    t = trial(lab, 0)
    uploads.mode = {"FAKE_WANDB": "fail"}
    lab.sub.step()
    to_next_time(lab)
    for _ in range(3):
        lab.sub.step()  # raises nothing
    wait_for(
        lambda: (lab.sub.step(), lab.sub.upload_failures >= 1)[1],
        "the failure",
        timeout=60,
    )
    assert lab.sub.state(t) == "counted"


# --- a hostile or huge log is handled by the ``series`` limits --------------------------------


def test_a_malformed_or_huge_training_log_is_cut_by_the_series_read_and_never_stops_the_upload(
    tmp_path, uploads
):
    lab = make_lab(tmp_path)
    ok, linked, huge = (trial(lab, i, log=None) for i in range(3))
    for name in (ok, linked, huge):
        (lab.root / "trials" / name / "out").mkdir(parents=True, exist_ok=True)
    rows = [
        json.dumps(
            {"step": i, "loss": 1 / (i + 1), **{f"m{k}": float(k) for k in range(30)}}
        )
        for i in range(3000)
    ]
    junk = ['{"step": 1, "loss": NaN}', '{"step": -5, "loss": 1}', '{"step": true, "loss": 1}', "not json", "x" * 5000, '{"step": 2, "loss": "text"}', "\x00\xff"]  # fmt: skip
    (lab.root / "trials" / ok / "out" / "train_log.jsonl").write_text(
        "\n".join(junk + rows) + "\n"
    )
    (lab.private / "elsewhere.jsonl").write_text(
        '{"step": 1, "leak": 123456}\n'
    )  # what a link to a file of the lab would show
    (lab.root / "trials" / linked / "out" / "train_log.jsonl").symlink_to(
        lab.private / "elsewhere.jsonl"
    )
    with (lab.root / "trials" / huge / "out" / "train_log.jsonl").open("w") as big:
        big.writelines(
            json.dumps({"step": i, "loss": 1.0, "pad": "x" * 200}) + "\n"
            for i in range(50_000)
        )  # about 11 MB, over the 8 MiB read
    assert upload_pass(lab) == {ok, linked, huge}
    items = {i["trial"]: i for i in uploads.requests[0]["items"]}
    curves = items[ok]["curves"]
    assert (
        len(curves) == rread.SERIES_KEYS and next(iter(curves)) == "loss"
    )  # not every one of the 31 measures: loss and the first 15 others (Q-UI-18)
    assert all(
        1000 < len(c["points"]) <= 2 * rread.SERIES_MAX_BUCKETS + 2
        for c in curves.values()
    )  # thinned from 3000 points to about 2000, not to the console's 200
    assert curves["loss"]["dropped"] == 7 and all(
        c["dropped"] == 5 for k, c in curves.items() if k != "loss"
    )  # the refused lines and values, counted
    assert items[linked]["curves"] == {}  # a link is not followed
    assert (
        items[huge]["curves"]["loss"]["partial"] is True
    )  # a long file is read at its end only
    assert b"not json" not in run_file(lab, ok)


def test_one_pass_of_full_curves_prints_more_than_the_consoles_output_cap_and_is_still_read_whole(
    tmp_path, uploads
):
    lab = make_lab(tmp_path)
    trials = [trial(lab, i, log=None) for i in range(3)]
    for i, name in enumerate(trials):
        (lab.root / "trials" / name / "out").mkdir(parents=True, exist_ok=True)
        rows = (
            json.dumps(
                {
                    "step": s,
                    **{
                        f"m{k:02d}": (s * 7919 + k * 104729 + i) % 1009 / 7 + s * 1e-3
                        for k in range(16)
                    },
                }
            )
            for s in range(3000)
        )
        (lab.root / "trials" / name / "out" / "train_log.jsonl").write_text(
            "\n".join(rows) + "\n"
        )
    assert upload_pass(lab) == set(trials)
    items = uploads.requests[0]["items"]
    assert (
        len(json.dumps(items)) > rread.OUTPUT_CAP
    )  # more than the console's read may print
    assert all(
        len(i["curves"]) == 16
        and all(1000 < len(c["points"]) <= 2002 for c in i["curves"].values())
        for i in items
    )


def test_a_read_cut_at_the_upload_cap_uploads_the_trials_read_whole_once_and_the_rest_at_later_passes(
    tmp_path, uploads, monkeypatch
):
    monkeypatch.setattr(
        submission, "UPLOAD_READ_CAP", 800_000
    )  # room for one of these trials' curves (about 0.56 MB), not two
    lab = make_lab(tmp_path)
    trials = [trial(lab, i, log=None) for i in range(4)]
    for name in trials:
        (lab.root / "trials" / name / "out").mkdir(parents=True, exist_ok=True)
        rows = (json.dumps({"step": s, **{f"m{k:02d}": -123.457 - s * 1e-3 - k for k in range(16)}}) for s in range(3000))  # fmt: skip
        (lab.root / "trials" / name / "out" / "train_log.jsonl").write_text(
            "\n".join(rows) + "\n"
        )
    passes = [upload_pass(lab) for _ in range(4)]
    assert all(len(p) == 1 for p in passes) and set().union(*passes) == set(
        trials
    )  # one trial a pass, each once
    events = read_jsonl(lab.sub.events.path)
    uploaded = [
        t for e in events if e["event"] == "wandb.uploaded" for t in e["data"]["trials"]
    ]
    assert sorted(uploaded) == sorted(trials) and not [
        e for e in events if e["event"] == "wandb.failed"
    ]
    assert (
        lab.sub.upload_failures == 0 and not lab.sub.upload_stalls
    )  # a cut read is not an upload failure


def test_a_measure_named_like_the_labs_own_numbers_or_w_and_bs_keys_cannot_overwrite_them(
    tmp_path, uploads
):
    # Review of D-072: the library copies the last logged value of every measure into the run's summary, and the summary
    # is written at the end of the run, after ``summary.update``; so a trial that logs ``elapsed_s`` at its last step
    # replaced the lab's elapsed time in W&B (found in the offline run file). Its measures go under ``train_log/``.
    lab = make_lab(tmp_path)
    rows = [{"step": s, "loss": 1.0, "elapsed_s": 98765.4, "charge_node_hours": 87654.3, "scores": 76543.2} for s in (0, 1)]  # fmt: skip
    t = trial(lab, 0, log=rows)
    assert upload_pass(lab) == {t}
    data = run_file(lab, t)
    for key, planted in ((b"elapsed_s", b"98765.4"), (b"charge_node_hours", b"87654.3"), (b"scores", b"76543.2")):  # fmt: skip
        bare = [
            i
            for i in range(len(data))
            if data.startswith(key, i) and data[i - 1 : i] != b"/"
        ]
        assert bare and planted not in data[bare[-1] : bare[-1] + 40], (
            key
        )  # the run's last summary holds the lab's value
        assert b"train_log/" + key in data, key  # the trial's own curve is still there


# --- the console -----------------------------------------------------------------------------


def test_the_owners_console_links_an_uploaded_trial_and_the_stand_ins_console_shows_no_trace_of_w_and_b(
    tmp_path, monkeypatch
):
    secrets = tmp_path / "private" / "secrets"
    secrets.mkdir(parents=True)
    (secrets / "wandb_key").write_text(KEY)
    (secrets / "wandb_key").chmod(0o600)
    lab = plant_lab(tmp_path, lab_changes={"wandb": SETTINGS})
    x0, x1 = lab.trials["x0"], lab.trials["x1"]
    lab.sub.uploaded.add(
        x0
    )  # as ``Submission.load`` and a finished pass make it; x1 is not uploaded
    emit(
        lab.sub.events,
        "wandb.uploaded",
        "wandb",
        "1 trials were uploaded to W&B",
        data={"trials": [x0]},
    )
    link = f'href="https://wandb.ai/{ENTITY}/{PROJECT}/runs/{lab.sub.lab.lab.instance}--{x0}"'
    owner = rig_for(tmp_path, monkeypatch, "professor", lab=lab)
    assert (
        link in owner.get(f"/trials/{x0}").text
        and "Not uploaded." in owner.get(f"/trials/{x1}").text
    )
    experiment = owner.get("/experiments/A-001").text
    assert (
        "<th>W&amp;B</th>" in experiment
        and link in experiment
        and f"--{x1}" not in experiment
    )
    assert "wandb.uploaded" in owner.get("/timeline").text
    standin = rig_for(tmp_path, monkeypatch, "stand_in", lab=lab)
    for path, text in crawl(standin).items():
        for word in (ENTITY, PROJECT, "wandb", "W&amp;B", "Weights"):
            assert word not in text, (path, word)
    assert "wandb.uploaded" not in standin.get("/timeline").text


def test_with_the_upload_off_the_owner_pages_show_no_w_and_b_column_or_section(
    tmp_path, monkeypatch
):
    lab = plant_lab(tmp_path)
    owner = rig_for(tmp_path, monkeypatch, "professor", lab=lab)
    for path in (f"/trials/{lab.trials['x0']}", "/experiments/A-001"):
        assert (
            "Weights" not in owner.get(path).text
            and "W&amp;B" not in owner.get(path).text
        )


# --- off by default --------------------------------------------------------------------------


def test_with_wandb_null_nothing_is_uploaded_no_variable_is_set_and_no_child_is_started(
    tmp_path, uploads, spawned
):
    lab = make_lab(tmp_path, wandb=False)
    assert (
        lab.sub.lab.wandb is None
        and submission.Settings.model_fields["wandb"].default is None
    )
    t = trial(lab, 0)
    lab.sub.upload()
    to_next_time(lab)
    for _ in range(3):
        lab.sub.step()
        lab.sub.upload()
    assert (
        uploads.requests == []
        and lab.sub.uploaded == set()
        and lab.sub.uploader is None
        and not (lab.root / "wandb").exists()
    )
    assert not [k for k in os.environ if k.startswith("WANDB")]
    assert spawned and not [
        1 for _, env in spawned if any(k.startswith("WANDB") for k in env or {})
    ]
    assert (
        "wandb" not in (lab.sub.events.path).read_text()
        and lab.sub.state(t) == "counted"
    )
