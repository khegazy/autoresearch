"""Adversarial tests of the serve wiring of Track C1 (cold start, configuration check, reload, stand-in, records).

Each test states the rule it holds the code to. The cold starts run ``serve`` as a process
with the fakes of ``tests/fakes``; no TCP port is opened.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess

import pytest
import yaml
from autoresearch.agent import agent_run_command, write_env_file
from autoresearch.durable import JsonlLog, read_jsonl
from autoresearch.lab_manager import (
    check_config_repos,
    choose_sockets,
    claim_lock,
    lock_status,
    make_lab_folders,
    reload_config,
    start,
)
from autoresearch.pings import Channels, PingConfig, Pinger, emit
from autoresearch.records import Meeting, glob_records
from autoresearch.sessions import AgentsConfig, pane_dead

from helpers import (
    SUBMISSION_LAB,
    commit_config,
    make_control,
    make_lab,
    make_phase1,
    records,
    run_serve,
    running_ok,
    stop_serve,
    wait_for,
)
from test_pings import FAKE_SENDMAIL, Clock
from test_serve_c1 import an_empty_lab, edit, events, git, site_file

# --------------------------------------------------------------- cold start under kills (S16)


def finished_pid() -> int:
    child = subprocess.Popen(["true"])
    child.wait()
    return child.pid


def test_a_takeover_whose_lab_manager_died_before_recording_it_is_recorded_once_by_the_next_start(
    lab,
):
    """Spec Section 9, "Lock record" 3: a takeover is a decision-log entry and ``lab_manager.takeover``.

    A kill between the lock claim and those two writes must not lose them, and later crashes
    must not write them again.
    """
    make_lab(lab, "postdoc")
    other = {"host": "some-other-node", "pid": 1, "process_start": 1, "started_at": "2026-01-01T00:00:00Z", "sockets": "/tmp/not-ours"}  # fmt: skip
    (lab.state / "serve.lock").write_text(json.dumps(other))
    sockets, _ = choose_sockets(None, lab.holder)
    claim_lock(lab.state, sockets, force_takeover=True)  # the claim, then a kill
    record = json.loads((lab.state / "serve.lock").read_text())
    (lab.state / "serve.lock").write_text(json.dumps(record | {"pid": finished_pid()}))
    assert lock_status(lab.state)[0] == "stale"
    lab.sockets = start(
        lab.private, base=lab.holder
    )  # no --force-takeover: the record is this host's
    wait_for(lambda: ("lab_manager.restarted", "test-lab") in events(lab), "the restart")  # fmt: skip
    assert events(lab).count(("lab_manager.takeover", "test-lab")) == 1
    takeovers = [d for d in read_jsonl(lab.root / "notebook" / "decisions.jsonl") if d["kind"] == "takeover"]  # fmt: skip
    assert len(takeovers) == 1 and takeovers[0]["value"]["pid"] == 1
    # A crash of this lab manager, then a start: the takeover is not written again.
    os.kill(lock_status(lab.state)[1]["pid"], signal.SIGKILL)
    # tmux marks the pane dead a moment after the kill; until then a start refuses the duplicate session (on purpose)
    wait_for(lambda: lock_status(lab.state)[0] == "stale" and pane_dead(lab.sockets, "test-lab--serve") is not False, "the crash")  # fmt: skip
    lab.sockets = start(lab.private, base=lab.holder)
    wait_for(lambda: events(lab).count(("lab_manager.restarted", "test-lab")) == 2, "the second restart")  # fmt: skip
    assert events(lab).count(("lab_manager.takeover", "test-lab")) == 1
    assert sum(d["kind"] == "takeover" for d in read_jsonl(lab.root / "notebook" / "decisions.jsonl")) == 1  # fmt: skip
    stop_serve(lab)


@pytest.mark.parametrize("kill_after", [5, 8, 9, 12])
def test_a_first_start_killed_after_a_step_converges_to_one_cast_registered_once(
    lab, tmp_path, kill_after
):
    """Spec Section 9 (S16) on an empty lab: after a kill at any step the next start makes the cast once.

    Folders, clones and the admin login are made once; each agent has one record, one
    registration and one container.
    """
    an_empty_lab(lab, tmp_path)
    first = run_serve(lab, kill_after)
    assert first.wait(120) == -signal.SIGKILL, (lab.root / "driver.err").read_text()
    admin = (lab.private / "secrets" / "thelab_admin").read_text()
    lab.sockets = start(lab.private, base=lab.holder)
    cast = ["postdoc", "student1-g1", "student2-g1"]
    running_ok(lab, *cast)
    assert sorted(records(lab)) == cast
    assert (lab.private / "secrets" / "thelab_admin").read_text() == admin
    registered = [r for r in read_jsonl(lab.scratch / "servers" / "thelab" / "requests.jsonl") if r["path"].endswith("/agents/register")]  # fmt: skip
    assert len(registered) == 1 + len(cast)  # the lab_manager identity and the cast
    assert not list(lab.scratch.glob("*.partial"))
    stop_serve(lab)


def test_a_start_after_a_kill_inside_the_folder_step_removes_half_clones_and_keeps_the_login(
    lab, tmp_path
):
    """Spec Section 9 (S16) and Section 1.2: a half-made clone is never taken for a whole one, and a secret is never half written."""
    an_empty_lab(lab, tmp_path)
    for half in ("mirror.git.partial", "project.partial"):
        (lab.scratch / half).mkdir(parents=True)
        (lab.scratch / half / "HEAD").write_text("garbage")
    (lab.private / "secrets").mkdir(mode=0o700, exist_ok=True)
    (lab.private / "secrets" / "thelab_admin.tmp.99999").write_text(
        "adm"
    )  # a write a kill cut
    raw = yaml.safe_load((lab.private / "lab.yaml").read_text())
    from autoresearch.lab_manager import load_config

    make_lab_folders(lab.private, load_config(lab.private)[0], raw)
    assert (
        git(lab.scratch / "mirror.git", "rev-parse", "--is-bare-repository") == "true"
    )
    assert git(lab.scratch / "project", "rev-parse", "HEAD") == git(lab.scratch / "mirror.git", "rev-parse", "main")  # fmt: skip
    assert not list(lab.scratch.glob("*.partial"))
    assert (lab.scratch / "trials").stat().st_mode & 0o777 == 0o700
    admin = lab.private / "secrets" / "thelab_admin"
    assert admin.stat().st_mode & 0o777 == 0o600 and admin.read_text().startswith(
        "admin:"
    )


def test_the_first_start_clone_refuses_gits_ext_transport(lab, tmp_path):
    """``git_fetch.HARDENED_CONFIG`` allows only named transports; ``ext::`` runs a command on the host (git-config, protocol.allow)."""
    an_empty_lab(lab, tmp_path)
    marker = tmp_path / "ext_ran"
    edit(lab.private / "lab.yaml", lambda d: d["project"].update(repo=f"ext::sh -c touch% {marker}% #://x"))  # fmt: skip
    raw = yaml.safe_load((lab.private / "lab.yaml").read_text())
    from autoresearch.lab_manager import load_config

    with pytest.raises(RuntimeError):
        make_lab_folders(lab.private, load_config(lab.private)[0], raw)
    assert not marker.exists()


# -------------------------------------------------------------------- the configuration check


def test_a_secret_committed_before_the_ignore_rule_refuses_to_start(lab):
    """Spec Section 1.2 (``secrets/`` is git-ignored, C-41): a tracked secret file is in git whatever ``.gitignore`` says."""
    make_lab(lab)
    subprocess.run(["git", "-C", lab.private, "add", "-f", "secrets/thelab_admin"], check=True)  # fmt: skip
    commit_config(lab)
    with pytest.raises(ValueError, match="tracks secrets/thelab_admin"):
        check_config_repos(lab.private, site_file(lab))


def test_git_variables_of_the_callers_environment_do_not_redirect_the_check(
    lab, tmp_path, monkeypatch
):
    """Section 2.1 "Committed only" is about the private repository itself: ``GIT_DIR`` of the shell must not make another repository answer."""
    make_lab(lab)
    other = tmp_path / "other"
    other.mkdir()
    subprocess.run(["git", "-C", other, "init", "-q"], check=True)
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(other))
    check_config_repos(
        lab.private, site_file(lab)
    )  # the private repository ignores state/ etc.
    (lab.private / "lab.yaml").write_text(
        (lab.private / "lab.yaml").read_text() + "# x\n"
    )
    with pytest.raises(ValueError, match="uncommitted"):
        check_config_repos(lab.private, site_file(lab))


# ----------------------------------------------------------------------------------- reload


@pytest.fixture
def reload_rig(lab, tmp_path):
    full = {
        k: v for k, v in SUBMISSION_LAB.items() if k not in ("lab", "communication")
    }
    (tmp_path / "p1").mkdir()
    phase1 = make_phase1(tmp_path / "p1", problem={"baseline_commit": "f" * 40})
    lab.write_config()
    (lab.private / "evaluator").mkdir()
    (lab.private / "evaluator" / "full_eval.py").write_text("# made up\n")
    edit(lab.private / "lab.yaml", lambda d: d.update(full, communication={"message_max_chars": 4000, **SUBMISSION_LAB["communication"]}))  # fmt: skip
    commit_config(lab)
    rig = make_control(lab, "postdoc", start=False)
    raw = yaml.safe_load((lab.private / "lab.yaml").read_text())
    site_raw = yaml.safe_load(site_file(lab).read_text())
    return phase1, lambda: reload_config(lab.private, raw, site_raw, rig.sessions, rig.control, phase1.sub, phase1.tools.candidates)  # fmt: skip


def test_a_reload_with_an_uncommitted_lab_yaml_is_refused_and_applies_nothing(
    lab, reload_rig
):
    """Spec Section 2.1, "Committed only": ``serve`` refuses to start or reload while either repository has uncommitted changes."""
    phase1, reload = reload_rig
    before = phase1.sub.lab
    edit(lab.private / "lab.yaml", lambda d: d["acceptance"].update(delta=0.3))
    with pytest.raises(ValueError, match="uncommitted"):
        reload()
    assert phase1.sub.lab is before


def test_a_reload_gives_later_run_records_the_new_commits_and_writes_a_config_reload_entry(
    lab, reload_rig
):
    """Spec Section 2.1, "Committed only" (every result records both commits) and "Reload" (a ``config_reload`` entry with both commits)."""
    phase1, reload = reload_rig
    edit(lab.private / "lab.yaml", lambda d: d["acceptance"].update(delta=0.3))
    commit_config(lab)
    head = git(lab.private, "rev-parse", "HEAD")
    evaluator_commit = git(lab.private, "log", "-1", "--format=%H", "--", "evaluator")
    assert "acceptance.delta" in reload()
    assert phase1.sub.provenance["config_commits"]["lab_yaml"] == head
    assert (
        phase1.sub.provenance["evaluator"]["private_commit"] == evaluator_commit != head
    )  # a commit outside evaluator/ does not change the evaluator version (D-185)
    (entry,) = [d for d in read_jsonl(phase1.sub.decisions.path) if d["kind"] == "config_reload"]  # fmt: skip
    assert (entry["by"], entry["value"]["lab_yaml"]) == ("owner", head)
    assert "0.3" not in json.dumps(
        entry
    )  # the notebook is agent-readable: commits, not values


# ----------------------------------------------------------------------- pinger: the 50-item cut


def test_a_cut_batch_after_a_crash_sends_the_rest_once_and_never_the_sent_part_again(
    tmp_path, monkeypatch
):
    """Spec Section 8, Limits 3 and Delivery 1: at most 50 items per message, at least once, and a crash never resends a delivered message's items."""
    mail = tmp_path / "mail"
    mail.mkdir()
    program = tmp_path / "sendmail"
    program.write_text(FAKE_SENDMAIL)
    program.chmod(0o700)
    monkeypatch.setenv("FAKE_SENDMAIL_DIR", str(mail))
    log, clock = JsonlLog(tmp_path / "state" / "events.jsonl"), Clock()
    email = Channels(normal=["email"], urgent=["email"])
    config = PingConfig(slack=False, audiences={"professor": email, "owner": email}, batch_minutes=15)  # fmt: skip

    def pinger():
        return Pinger(config, "test-lab", JsonlLog(log.path), sendmail=str(program), mail_owner="owner@example.org", clock=clock)  # fmt: skip

    for n in range(60):  # urgent and not, one audience
        emit(log, "alert.raised" if n % 2 else "alert.cleared", f"AL-{n:04d}", f"event {n}")  # fmt: skip
    assert pinger().step() == 1  # the first 50; then a crash
    clock.advance(15 * 60)
    assert pinger().step() == 1
    sent = [p.read_text() for p in sorted(mail.glob("mail-*.eml"), key=lambda p: int(p.stem.split("-")[1]))]  # fmt: skip
    ids = [f"AL-{n:04d}" for n in range(60)]
    assert [sum(f"[{i}]" in text for text in sent) for i in ids] == [1] * 60


# ------------------------------------------------------------------------------- the stand-in


def test_only_the_stand_in_may_have_no_clone_proxy_socket_or_managed_settings(tmp_path):
    """Spec Section 1.3: an agent has ``/work``, its proxy socket and the managed settings; only the stand-in has none (a caller's bug must not start a student without them)."""
    for folder in ("home", "clone", "sock", "managed"):
        (tmp_path / folder).mkdir()
    (tmp_path / "role.md").write_text("role")
    write_env_file(tmp_path / "env", {"CLAUDE_CODE_OAUTH_TOKEN": "t", "THE_LAB_PASSWORD": "p"})  # fmt: skip
    common = dict(
        image="localhost/autoresearch-agent:test", model="claude-haiku-5-5", effort="low",
        session_id="0" * 8 + "-0000-4000-8000-" + "0" * 12, resume=False, agent_flags=["--network=pasta"],
        env_file=tmp_path / "env", home=tmp_path / "home", role_file=tmp_path / "role.md",
    )  # fmt: skip
    with pytest.raises(ValueError, match="stand-in"):
        agent_run_command(name="lab--student1-g1", agent_id="student1-g1", clone=None, socket_dir=None, managed_dir=None, **common)  # fmt: skip
    with pytest.raises(ValueError, match="stand-in"):
        agent_run_command(name="lab--standin", agent_id="standin", clone=tmp_path / "clone", socket_dir=tmp_path / "sock", managed_dir=tmp_path / "managed", **common)  # fmt: skip


def test_the_stand_ins_model_comes_from_the_stand_in_role_of_lab_yaml():
    """Spec Section 2.3, ``agents.profiles.<name>.<role>``: the stand-in's role is named ``stand_in`` there."""
    profile = {"stand_in": {"model": "claude-sonnet-5-5", "effort": "medium"}}
    agents = AgentsConfig(image="localhost/x:1", profile="p", profiles={"p": profile}, supported_models=["claude-sonnet-5-5"])  # fmt: skip
    assert agents.model_for("standin").model == "claude-sonnet-5-5"


# ----------------------------------------------------------------------------------- records


def test_a_meeting_id_does_not_find_a_longer_id_that_starts_with_it(tmp_path):
    """Spec Section 0, ids: ``M-1000`` and ``M-10000`` are two meetings; looking up one must never return the other."""
    meetings = tmp_path / "meetings"
    meetings.mkdir()
    (meetings / "2026-12-13_M-10000.md").write_text("")
    (meetings / "2026-12-14_M-1000_kickoff.md").write_text("")
    assert [p.name for p in glob_records(tmp_path, Meeting, "M-1000")] == ["2026-12-14_M-1000_kickoff.md"]  # fmt: skip
    assert len(glob_records(tmp_path, Meeting)) == 2
