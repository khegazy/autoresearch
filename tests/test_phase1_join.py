"""The join of the console, ``serve`` and the candidates (the merged branch of Phase 1, round 1).

Two kinds of test. The ones that need ``serve`` run it for real (fake tmux, podman-hpc, claude and
the_lab.api of ``tests/fakes``) in a lab that has templates, so that it has a submission, the flow
tools and the console, and talk to the console over its Unix sockets. The others call one function
or one console rule on the lab of ``make_phase1``.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import inspect
import json
import os
import re
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import autoresearch.console as console_module
import autoresearch.digest as digest_module
import autoresearch.lab_manager as lab_manager
import httpx
import pytest
import yaml
from autoresearch.console import draw_standin_password, password_hash, password_ok
from autoresearch.digest import run_digests, write_digest
from autoresearch.durable import read_jsonl
from autoresearch.lab_manager import (
    LabYaml,
    call_locked,
    check_config_repos,
    choose_sockets,
    start,
)
from autoresearch.pings import emit
from autoresearch.records import (
    Digest,
    Subject,
    read_decisions,
    write_record,
)
from autoresearch.sessions import pane_dead
from autoresearch.show import CONSOLE_CSP
from autoresearch.submission import DigestConfig, Settings, Submission

from helpers import (
    NETWORK,
    SUBMISSION_LAB,
    SUBMISSION_SITE,
    commit_config,
    gone,
    init_project,
    make_phase1,
    pin_project,
    running_ok,
    serve_pid,
    stop_serve,
    wait_for,
)
from test_console import (
    POSTDOC,
    approval,
    candidate,
    form_hash,
    settings_rig,
    standin_rig,
)
from test_console import Rig as ConsoleRig
from test_serve_c1 import edit, site_file

# --------------------------------------------------------------------------------- helpers


CLIENTS: list[httpx.Client] = []


def templated_lab(lab, *, standin: bool = False, **sections) -> None:
    """Turn the lab into one with templates (``serve`` then has a submission, the flow tools and the console), a postdoc and one student, and, if asked, the stand-in with its materials."""
    lab.write_config()
    site_file(lab).write_text(yaml.safe_dump({**SUBMISSION_SITE, "job_python": sys.executable, "containers": {"podman_scratch": str(lab.podman), "agent_flags": [NETWORK], "trial_flags": ["--network=none"]}}))  # fmt: skip
    (lab.root / "roles" / "standin.md").write_text("role standin\n")
    if standin:
        for name, text in (
            ("materials/reading.md", "what the professor reads\n"),
            ("experience_reports/.keep", ""),
        ):
            (lab.private / "standin_materials" / name).parent.mkdir(
                parents=True, exist_ok=True
            )
            (lab.private / "standin_materials" / name).write_text(text)

    def change(d):
        d.update(
            {
                k: v
                for k, v in SUBMISSION_LAB.items()
                if k not in ("lab", "communication", "students")
            }
        )
        d["lab"] = {
            **d["lab"],
            "phase": 1,
            **({"professor": "stand_in"} if standin else {}),
        }
        d["communication"] = {
            "message_max_chars": 4000,
            **SUBMISSION_LAB["communication"],
        }
        d["students"] = {"count": 1, "max_jobs": 2}
        d["agents"]["profiles"]["testing"]["stand_in"] = {
            "model": "claude-haiku-5-5",
            "effort": "low",
        }
        d.update(sections)

    edit(lab.private / "lab.yaml", change)
    pin_project(lab)
    commit_config(lab)


@pytest.fixture(autouse=True)
def clients():
    """The clients ``uds`` made, closed at the end of the test."""
    yield
    while CLIENTS:
        CLIENTS.pop().close()


def uds(path: Path) -> httpx.Client:
    """A client of a console socket (it keeps its cookies; the ``clients`` fixture closes it)."""
    client = httpx.Client(
        transport=httpx.HTTPTransport(uds=str(path)),
        base_url="http://localhost",
        timeout=60,
    )
    CLIENTS.append(client)
    return client


def log_in(client: httpx.Client, password: str) -> httpx.Response:
    token = re.search(
        r'name="csrf" value="([0-9a-f]+)"', client.get("/login").text
    ).group(1)
    return client.post("/login", data={"csrf": token, "password": password})


def listening(path: Path) -> bool:
    """Whether a server accepts connections on ``path`` (a socket file a killed ``serve`` left behind refuses them)."""
    with socket.socket(socket.AF_UNIX) as probe:
        try:
            probe.connect(str(path))
        except OSError:
            return False
    return True


def sockets_up(lab, standin: bool) -> None:
    wanted = [
        "console.sock",
        *(["standin/console.sock", "standin/postdoc.sock"] if standin else []),
    ]
    wait_for(
        lambda: all(listening(lab.sockets / w) for w in wanted),
        "the console sockets",
        60,
    )


def git_out(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", repo, *args], capture_output=True, text=True, check=True
    ).stdout


# ------------------------------------------------------------- 1: the crash clean-up hook


def test_serve_cleans_up_after_a_crash_once_between_steps_9_and_10_before_any_agent_starts(
    lab, monkeypatch
):
    templated_lab(lab)
    order = []
    monkeypatch.setattr(
        Submission,
        "clean_after_crash",
        lambda self: order.append(("clean", len(lab.containers()))),
    )

    def after_step(step: int) -> None:
        order.append(step)
        if step == 13:
            os.kill(os.getpid(), signal.SIGTERM)

    sockets, _ = choose_sockets(None, lab.holder)
    lab.sockets = sockets
    asyncio.run(lab_manager.serve(lab.private, sockets, after_step=after_step))
    assert (
        order.count(("clean", 0)) == 1
        and order.index(("clean", 0)) == order.index(9) + 1
    )  # no container yet
    assert order.index(("clean", 0)) < order.index(10)


# ------------------------------------------------------- 2: the console starts at step 11


def test_serve_starts_the_professors_console_and_a_kill_and_restart_leaves_no_stale_socket_problem(
    lab,
):
    templated_lab(lab)
    (lab.private / "secrets").mkdir(mode=0o700, exist_ok=True)
    password = lab.private / "secrets" / "console_password.scrypt"
    password.write_text(password_hash("the owner's test password") + "\n")
    password.chmod(0o600)
    lab.sockets = start(lab.private, base=lab.holder)
    sockets_up(lab, standin=False)
    assert not (lab.sockets / "standin").exists()  # not a stand-in lab
    assert stat.S_IMODE((lab.sockets / "console.sock").stat().st_mode) == 0o600
    page = uds(lab.sockets / "console.sock").get("/login")
    assert (
        page.status_code == 200
        and page.headers["content-security-policy"] == CONSOLE_CSP
    )
    client = uds(lab.sockets / "console.sock")
    assert log_in(client, "the owner's test password").status_code == 303
    assert (
        client.get("/").status_code == 200
    )  # the dashboard calls the real rules (``student_view``, ``ideas``), not stubs
    pid = serve_pid(lab)
    os.kill(pid, signal.SIGKILL)  # no clean-up: the socket file stays
    wait_for(lambda: gone(pid), "serve to die")
    # tmux marks the pane dead a moment after the process ends; a start before that sees a live serve's session (CI, Python 3.13)
    wait_for(
        lambda: pane_dead(lab.sockets, "test-lab--serve"), "tmux to see serve dead"
    )
    assert (lab.sockets / "console.sock").exists()
    assert (
        start(lab.private, base=lab.holder) == lab.sockets
    )  # the stale record names the same folder
    sockets_up(
        lab, standin=False
    )  # the stale file refuses connections until the new server replaces it
    assert uds(lab.sockets / "console.sock").get("/login").status_code == 200
    stop_serve(lab)
    assert not (lab.sockets / "console.sock").exists()


def test_a_lab_without_templates_has_no_console(lab):
    lab.write_config()
    edit(lab.private / "lab.yaml", lambda d: d.update(students={"count": 1}))
    commit_config(lab)
    lab.sockets = start(lab.private, base=lab.holder)
    wait_for(lambda: (lab.sockets / "control.sock").is_socket(), "control.sock")
    running_ok(lab, "postdoc", "student1-g1")
    assert not (lab.sockets / "console.sock").exists()
    stop_serve(lab)


# ------------------------------------- 2 to 4: the stand-in's sockets, password and materials


def test_a_stand_in_lab_serves_its_console_and_relay_draws_a_password_at_every_start_and_copies_its_materials_once(
    lab,
):
    templated_lab(lab, standin=True)
    plain, hashed = (lab.private / "secrets" / n for n in ("standin_console_password", "standin_console_password.scrypt"))  # fmt: skip
    home = lab.scratch / "standin" / "home"
    lab.sockets = start(lab.private, base=lab.holder)
    sockets_up(lab, standin=True)
    running_ok(lab, "postdoc", "student1-g1", "standin")
    first = plain.read_text().strip()
    for path in (plain, hashed):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert password_ok(first, hashed.read_text())  # the console's own check
    assert (
        lab.container("test-lab--standin")["env"]["STANDIN_CONSOLE_PASSWORD"] == first
    )  # in the container's env file, not its command line
    client = uds(lab.sockets / "standin" / "console.sock")
    assert client.get("/login").headers["content-security-policy"] == CONSOLE_CSP
    assert log_in(client, first).status_code == 303 and log_in(uds(lab.sockets / "standin" / "console.sock"), "wrong").status_code == 401  # fmt: skip
    assert (
        client.get("/").status_code == 200
    )  # the stand-in's dashboard, on the real rules
    # the reading is a copy in the stand-in's home, with an empty folder for its reports
    assert (home / "materials" / "reading.md").read_text() == "what the professor reads\n" and (home / "experience_reports").is_dir()  # fmt: skip
    (home / "experience_reports" / "report1.md").write_text("my report\n")
    (home / "materials" / "reading.md").write_text("the stand-in's own change\n")
    # a kill between the two writes of a password leaves a pair that does not match; the next start draws a new one
    plain.write_text("torn-write\n")
    pid = serve_pid(lab)
    os.kill(pid, signal.SIGKILL)
    wait_for(lambda: gone(pid), "serve to die")
    lab.sockets = start(lab.private, base=lab.holder)
    sockets_up(lab, standin=True)
    wait_for(
        lambda: password_ok(plain.read_text().strip(), hashed.read_text()),
        "the new pair",
        60,
    )  # the torn pair does not match
    second = plain.read_text().strip()
    assert second != first and password_ok(second, hashed.read_text()) and not password_ok(first, hashed.read_text())  # fmt: skip
    assert stat.S_IMODE(plain.stat().st_mode) == 0o600
    assert (
        log_in(uds(lab.sockets / "standin" / "console.sock"), second).status_code == 303
    )
    assert (
        home / "experience_reports" / "report1.md"
    ).read_text() == "my report\n"  # never overwritten
    assert (
        home / "materials" / "reading.md"
    ).read_text() == "the stand-in's own change\n"
    assert not (lab.scratch / "standin" / "materials.partial").exists()
    stop_serve(lab)


def test_a_password_pair_torn_between_its_two_writes_never_reaches_a_start(
    tmp_path, monkeypatch
):
    secrets_dir = tmp_path / "secrets"
    draw_standin_password(secrets_dir)
    real, calls = console_module.write_durable, []

    def killed_after_the_first(path, *args):
        calls.append(path.name)
        if len(calls) == 2:
            raise KeyboardInterrupt  # the process was killed here
        real(path, *args)

    monkeypatch.setattr(console_module, "write_durable", killed_after_the_first)
    with pytest.raises(KeyboardInterrupt):
        draw_standin_password(secrets_dir)
    assert calls == [
        "standin_console_password",
        "standin_console_password.scrypt",
    ]  # plain first
    plain, hashed = (
        secrets_dir / "standin_console_password",
        secrets_dir / "standin_console_password.scrypt",
    )
    assert not password_ok(
        plain.read_text().strip(), hashed.read_text()
    )  # torn: the old hash, the new plain text
    monkeypatch.setattr(console_module, "write_durable", real)
    draw_standin_password(
        secrets_dir
    )  # what every start does before the stand-in can start
    assert password_ok(plain.read_text().strip(), hashed.read_text())


# ------------------------------- 5: one config_reload decision, the form's order, TEST_KEYS


def test_the_settings_form_in_a_real_serve_commits_first_reloads_without_deadlock_and_writes_one_decision_by_stand_in(
    lab,
):
    templated_lab(lab, standin=True)
    lab.sockets = start(lab.private, base=lab.holder)
    sockets_up(lab, standin=True)
    client = uds(lab.sockets / "standin" / "console.sock")
    assert log_in(client, (lab.private / "secrets" / "standin_console_password").read_text().strip()).status_code == 303  # fmt: skip
    csrf = re.search(
        r'name="csrf" value="([0-9a-f]+)"', client.get("/needs").text
    ).group(1)
    got = client.post("/settings", data={"csrf": csrf, "acceptance.delta": "0.1", "ranking.keys": "working_mean, full_rounded", "rule_text": "Accept when better."})  # fmt: skip
    assert got.status_code == 200 and "set acceptance.delta" in got.text, (
        got.text
    )  # a deadlock would end in the reload's 120 s wait
    assert (
        yaml.safe_load((lab.private / "lab.yaml").read_text())["acceptance"]["delta"]
        == 0.1
    )
    assert (
        git_out(lab.private, "status", "--porcelain") == ""
    )  # committed, nothing left over
    assert "test settings set by stand_in" in git_out(lab.private, "log", "--format=%s")
    entries = [
        e
        for e in read_jsonl(lab.root / "notebook" / "decisions.jsonl")
        if e["kind"] == "config_reload"
    ]
    assert len(entries) == 1 and entries[0]["by"] == "stand_in"
    assert entries[0]["value"]["changed"] == ["acceptance.delta", "ranking.keys"]
    assert "working_mean" not in json.dumps(
        entries
    ) and "Accept when better" not in json.dumps(entries)  # key names and commits only
    assert (
        entries[0]["value"]["lab_yaml"]
        == git_out(lab.private, "rev-parse", "HEAD").strip()
    )
    stop_serve(lab)


def test_the_two_key_lists_are_one():
    assert lab_manager.TEST_KEYS is console_module.TEST_KEYS and console_module.SETTING_KEYS[:-1] == console_module.TEST_KEYS  # fmt: skip
    assert "TEST_KEYS = (" not in inspect.getsource(lab_manager)


def test_a_reload_writes_one_config_reload_entry_by_whoever_asked_with_key_names_and_commits_only(
    lab, tmp_path
):
    from helpers import make_control

    full = {
        k: v for k, v in SUBMISSION_LAB.items() if k not in ("lab", "communication")
    }
    (tmp_path / "p1").mkdir()
    phase1 = make_phase1(tmp_path / "p1")
    lab.write_config()
    edit(lab.private / "lab.yaml", lambda d: d.update(full, communication={"message_max_chars": 4000, **SUBMISSION_LAB["communication"]}))  # fmt: skip
    commit_config(lab)
    rig = make_control(lab, "postdoc", start=False)
    raw, site_raw = yaml.safe_load((lab.private / "lab.yaml").read_text()), yaml.safe_load(site_file(lab).read_text())  # fmt: skip

    def reload(**kwargs):
        commit_config(lab)
        return lab_manager.reload_config(lab.private, raw, site_raw, rig.sessions, rig.control, phase1.sub, phase1.tools.candidates, **kwargs)  # fmt: skip

    def entries():
        return [
            d
            for d in read_decisions(phase1.decisions.path)
            if d.kind == "config_reload"
        ]

    edit(lab.private / "lab.yaml", lambda d: d["acceptance"].update(delta=0.1))
    reload(by="stand_in")
    edit(lab.private / "lab.yaml", lambda d: d["acceptance"].update(delta=0.2))
    reload()
    assert [(e.by, e.value["changed"]) for e in entries()] == [("stand_in", ["acceptance.delta"]), ("owner", ["acceptance.delta"])]  # fmt: skip
    assert all(set(e.value) == {"lab_yaml", "site_file", "changed"} for e in entries()) and "0.2" not in json.dumps([e.model_dump() for e in entries()])  # fmt: skip
    edit(lab.private / "lab.yaml", lambda d: d["acceptance"].update(delta=0.3))
    with pytest.raises(
        ValueError, match="config_reload is not written by professor"
    ):  # refused before anything is applied
        reload(by="professor")
    assert (
        phase1.sub.lab.acceptance.delta == 0.2
        and raw["acceptance"]["delta"] == 0.2
        and len(entries()) == 2
    )


def test_a_kill_between_the_settings_steps_leaves_a_state_the_next_start_accepts_or_refuses_loudly(
    tmp_path, monkeypatch
):
    class Killed(BaseException):
        """The process died here."""

    rig = settings_rig(tmp_path)
    monkeypatch.setattr(
        console_module, "notebook_commit", lambda *a: (_ for _ in ()).throw(Killed())
    )
    with pytest.raises(Killed):  # after the write, before the commit
        rig.act("/settings", **{"acceptance.delta": "0.2"})
    assert "lab.yaml" in git_out(
        rig.lab.private, "status", "--porcelain"
    )  # uncommitted: check_config_repos refuses it, naming the repository


def test_the_next_start_refuses_an_uncommitted_lab_yaml_and_accepts_a_committed_one_the_reload_never_saw(
    lab,
):
    templated_lab(lab)
    edit(lab.private / "lab.yaml", lambda d: d["acceptance"].update(delta=0.2))
    with pytest.raises(
        ValueError, match="uncommitted changes"
    ):  # killed after the write
        check_config_repos(lab.private, site_file(lab))
    commit_config(lab)  # killed after the commit, before the reload
    check_config_repos(lab.private, site_file(lab))
    assert lab_manager.load_config(lab.private)[0].lab["instance"] == "test-lab"


def test_a_start_that_refuses_the_configuration_opens_no_decision_log_and_leaves_no_notebook_folder(
    lab,
):
    templated_lab(lab)
    notebook = lab.root / "notebook"
    for entry in list(notebook.iterdir()):  # a lab whose notebook is made at step 4
        entry.rmdir() if entry.is_dir() else entry.unlink()
    notebook.rmdir()
    edit(
        lab.private / "lab.yaml", lambda d: d["acceptance"].update(delta=0.2)
    )  # uncommitted
    sockets, _ = choose_sockets(None, lab.holder)
    with pytest.raises(ValueError, match="uncommitted changes"):
        asyncio.run(lab_manager.serve(lab.private, sockets))
    assert not notebook.exists()


def test_a_symlinked_state_folder_is_refused_for_what_it_is(lab):
    lab.write_config()
    elsewhere = lab.root / "elsewhere"
    elsewhere.mkdir()
    lab.state.rename(elsewhere / "state")
    lab.state.symlink_to(elsewhere / "state")
    with pytest.raises(ValueError, match="state is a link"):
        check_config_repos(lab.private, site_file(lab))


# -------------------------------------- 6: a reload that times out is never applied later


def test_a_call_that_times_out_waiting_for_the_lab_lock_is_never_applied_later():
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever)
    thread.start()
    lock, ran = asyncio.Lock(), []
    try:
        asyncio.run_coroutine_threadsafe(
            lock.acquire(), loop
        ).result()  # a writer holds the lab's lock
        with pytest.raises(
            ValueError, match=r"not free within 0\.2 s; nothing was applied"
        ):
            call_locked(loop, lock, lambda: ran.append("applied") or "done", 0.2)
        loop.call_soon_threadsafe(
            lock.release
        )  # the writer ends; the cancelled call must not take the lock and run
        time.sleep(0.5)
        assert ran == [] and asyncio.run_coroutine_threadsafe(
            asyncio.wait_for(lock.acquire(), 30), loop
        ).result(35)  # the lock is free
        loop.call_soon_threadsafe(lock.release)
        assert call_locked(
            loop, lock, lambda: ran.append("applied") or "done", 5
        ) == "done" and ran == ["applied"]
        # a call that started just before the waiter's time ran out is not lost: its answer is the answer
        assert (
            call_locked(loop, lock, lambda: time.sleep(0.5) or "slow but applied", 0.1)
            == "slow but applied"
        )
    finally:
        loop.call_soon_threadsafe(loop.stop)
        thread.join()
        loop.close()


def test_a_reload_command_carries_who_asked_and_the_owner_is_the_default(lab):
    from helpers import make_control

    seen = []
    rig = make_control(lab, "postdoc", start=False)
    rig.control.reload = lambda by: seen.append(by) or "reloaded"
    assert (
        rig.control.command("reload", {})["ok"]
        and rig.control.command("reload", {"by": "stand_in"})["ok"]
    )
    assert seen == ["owner", "stand_in"]
    assert (
        not rig.control.command("reload", {"by": 3})["ok"]
        and not rig.control.command("reload", {"agent": "x"})["ok"]
    )


# ------------------------------------------------------- 7: alert clearing exists once


def test_clear_alert_is_written_by_whoever_calls_it(tmp_path):
    rig = ConsoleRig(tmp_path)
    init_project(rig.lab, {"src/loss.py": "y"})
    rig.login()
    for who, route in (("postdoc", "tool"), ("professor", "console")):
        made = rig.lab.call(POSTDOC, "raise_alert", scope={"paths": ["src/*.py"], "data": []}, reason=f"bad loss {who}")["alert"]  # fmt: skip
        if route == "tool":
            rig.lab.call(POSTDOC, "clear_alert", alert=made, reason="fixed")
        else:
            assert rig.act("/clear", alert=made, reason="fixed").status_code == 200
    assert [(d.target, d.by) for d in rig.decisions("alert_cleared")] == [("AL-0001", "postdoc"), ("AL-0002", "professor")]  # fmt: skip
    assert rig.act("/clear", alert="AL-0002", reason="again").status_code == 409


# ------------------------------------------------------------------ 8: console rules


def test_the_stand_in_may_not_decide_a_request_whose_proposal_it_may_not_see_but_the_owner_may(
    tmp_path,
):
    rig = standin_rig(tmp_path)
    owner = ConsoleRig(tmp_path, lab=rig.lab)
    assert owner.login().status_code == 303
    ids = {
        "large_compute": approval(rig.lab)
    }  # the postdoc's tool allows 3 open requests: this one first
    ids |= {kind: rig.lab.sub.file_approval("postdoc", Subject(type=kind, target="P-001", base="0" * 64, change={"proposal": "keys: [secret]"}), "see") for kind in ("evaluation_change", "criteria_change", "ranking_change")}  # fmt: skip
    for kind, ident in ids.items():
        got = rig.act(
            "/approval", request=ident, sha256=form_hash(rig, ident), button="approve"
        )
        if kind == "large_compute":
            assert got.status_code == 200
        else:
            assert got.status_code == 403 and f"may not decide a {kind} request" in got.text and "secret" not in got.text  # fmt: skip
    assert [d.target for d in rig.decisions("approval")] == [ids["large_compute"]]
    for kind in ("evaluation_change", "criteria_change", "ranking_change"):
        assert owner.act("/approval", request=ids[kind], sha256=form_hash(owner, ids[kind]), button="approve").status_code == 200  # fmt: skip
    assert {d.by for d in rig.decisions("approval")} == {"stand_in", "professor"}


def test_a_correctly_signed_cookie_of_the_wrong_shape_goes_to_the_login_not_to_a_400(
    tmp_path,
):
    rig = ConsoleRig(tmp_path)
    for value in (
        "garbage",
        "professor:only-two",
        "professor:sid:not-a-number",
        "a:b:c:d",
        "",
    ):
        rig.client.cookies.set(
            "session_professor", rig.console.sign(value), domain="localhost"
        )
        got = rig.get("/")
        assert got.status_code == 303 and got.headers["location"] == "/login", value


def test_the_leaderboards_rank_goes_through_show_like_every_other_value(
    tmp_path, monkeypatch
):
    rig = ConsoleRig(tmp_path)
    rig.login()
    candidate(rig.lab, 1, "accepted")
    row = {
        "rank": "<script>alert(1)</script>",
        "candidate": "C",
        "approach": "A",
        "status": "s",
        "full_rounded": 0,
        "working_mean": 0,
    }
    monkeypatch.setattr(rig.lab.flow.trials, "ranked", lambda problem: [row])
    page = rig.get("/leaderboard").text
    assert "<script>" not in page and "&lt;script&gt;" in page


def test_the_digest_page_takes_the_latest_digest_in_the_order_of_list_records(
    tmp_path, monkeypatch
):
    rig = ConsoleRig(tmp_path)
    rig.login()
    for day in ("14", "15"):
        write_record(rig.lab.notebook, Digest(id=f"D-2026-12-{day}", originator="lab_manager", created_at="2026-12-14T10:00:00Z", period={"start": "2026-12-14T00:00:00Z", "end": "2026-12-14T10:00:00Z"}, facts={}), f"body of {day}")  # fmt: skip
    real = console_module.list_records
    monkeypatch.setattr(console_module, "list_records", lambda root, cls: real(root, cls)[::-1] if cls is Digest else real(root, cls))  # fmt: skip
    page = rig.get("/digest").text
    assert (
        "body of 14" in page and "body of 15" not in page
    )  # the records' own order, not a string ``max``


# ------------------------------------------------------------ 9: one model of ``digest``


def test_the_digest_settings_have_one_model_and_one_parser_of_the_time():
    assert digest_module.DigestConfig is DigestConfig
    assert LabYaml.model_fields["digest"].annotation is DigestConfig and Settings.model_fields["digest"].annotation is DigestConfig  # fmt: skip
    assert not hasattr(
        sys.modules["autoresearch.submission"], "Digest"
    )  # no name that collides with records.Digest
    parsed = DigestConfig.model_validate(
        yaml.safe_load('time: "17:30"\ntimezone: Europe/London')
    )
    assert parsed.time == dt.time(17, 30) and parsed.timezone == "Europe/London"
    for bad in (
        "time: 17:30",
        "time: 1050",
        'time: "7:00"',
        'time: "24:00"',
        'time: "07:00:30"',
        'time: "07:00"\nzone: x',
    ):
        with pytest.raises(ValueError, match=r"digest\.time|Extra"):
            DigestConfig.model_validate(yaml.safe_load(bad))
    assert DigestConfig().time == dt.time(7, 0) and DigestConfig(
        time=dt.time(6, 5)
    ).time == dt.time(6, 5)


# ------------------------------------------------------------------ 10: the digest scheduler


def run_scheduler(lab, config, clocks, files, monkeypatch=None, wait_s=30):
    """Run ``run_digests`` with a fake clock that is set to each of ``clocks`` in turn, waiting for the file ``files[i]`` after each; return the digests' file names."""
    now = {"t": clocks[0]}

    async def run():
        stop = asyncio.Event()
        task = asyncio.create_task(run_digests(lab.sub, lab.tools.candidates, config, asyncio.Lock(), stop, lambda: now["t"]))  # fmt: skip
        for clock, name in zip(clocks, files, strict=True):
            now["t"] = clock
            for _ in range(int(wait_s / 0.05)):
                if name is None or (lab.sub.notebook / "digests" / name).exists():
                    break
                await asyncio.sleep(0.05)
            await asyncio.sleep(0.3)
        stop.set()
        await task

    asyncio.run(run())
    return sorted(p.name for p in (lab.sub.notebook / "digests").glob("D-*.md"))


@pytest.mark.parametrize(
    "first", ["2026-03-26", "2026-10-23"]
)  # the clocks of London change on 29 March and 25 October 2026
def test_a_digest_is_named_for_the_local_date_of_its_slot_across_a_daylight_saving_change(
    tmp_path, monkeypatch, first
):
    monkeypatch.setattr(digest_module, "POLL_S", 0.05)
    lab = make_phase1(tmp_path)
    emit(
        lab.sub.events,
        "lab_manager.restarted",
        "test-lab",
        "early",
        at="2026-01-01T00:00:00Z",
    )  # the lab is older than every slot below
    zone = ZoneInfo("Europe/London")
    days = [dt.date.fromisoformat(first) + dt.timedelta(days=n) for n in range(6)]
    config = DigestConfig(time=dt.time(0, 30), timezone="Europe/London")
    clocks = [dt.datetime.combine(d, dt.time(12, 0), zone) for d in days]
    names = run_scheduler(lab, config, clocks, [f"D-{d}.md" for d in days], wait_s=15)
    assert names == [
        f"D-{d}.md" for d in days
    ]  # one file for each local day, none for two
    assert len(names) == len(set(names))


def test_a_new_lab_writes_no_digest_for_a_slot_before_it_existed_and_the_first_slot_after_its_start_is_written(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(digest_module, "POLL_S", 0.05)
    lab = make_phase1(tmp_path)
    emit(lab.sub.events, "lab_manager.restarted", "test-lab", "the first start")
    real = dt.datetime.now(dt.UTC)
    slot_time = (
        (real - dt.timedelta(hours=1)).time().replace(second=0, microsecond=0)
    )  # the newest slot passed an hour ago
    config = DigestConfig(time=slot_time, timezone="UTC")
    names = run_scheduler(lab, config, [real, real + dt.timedelta(hours=24)], [None, f"D-{(real + dt.timedelta(hours=23)).date()}.md"])  # fmt: skip
    assert names == [
        f"D-{(real + dt.timedelta(hours=23)).date()}.md"
    ]  # the slot of the first day was skipped, the next written


def test_a_digest_that_was_written_but_never_announced_is_announced_once_at_the_next_start(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(digest_module, "POLL_S", 0.05)
    lab = make_phase1(tmp_path)
    emit(
        lab.sub.events,
        "lab_manager.restarted",
        "test-lab",
        "early",
        at="2026-01-01T00:00:00Z",
    )
    slot = dt.datetime(2026, 12, 14, 7, 0, tzinfo=dt.UTC)
    real_emit = digest_module.emit

    def killed(*args, **kwargs):
        raise RuntimeError("killed between the commit and digest.ready")

    monkeypatch.setattr(digest_module, "emit", killed)
    with pytest.raises(RuntimeError, match="killed"):
        write_digest(lab.sub, lab.tools.candidates, slot)
    monkeypatch.setattr(digest_module, "emit", real_emit)

    def ready():
        return [
            e["subject"]
            for e in read_jsonl(lab.sub.events.path)
            if e["event"] == "digest.ready"
        ]

    assert (lab.sub.notebook / "digests" / "D-2026-12-14.md").exists() and ready() == []
    config, clock = (
        DigestConfig(time=dt.time(7, 0), timezone="UTC"),
        dt.datetime(2026, 12, 14, 8, 0, tzinfo=dt.UTC),
    )
    for _ in range(2):  # two starts
        run_scheduler(lab, config, [clock], [None])
        assert ready() == ["D-2026-12-14"]
    assert len(list((lab.sub.notebook / "digests").glob("D-*.md"))) == 1
