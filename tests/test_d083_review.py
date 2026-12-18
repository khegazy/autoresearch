"""Adversarial review of D-083 (console 400 text, the stand-in's role file, the tmux server a clean stop left)."""

import json
from pathlib import Path

from autoresearch.lab_manager import start

from helpers import make_lab, running_ok, stop_serve
from test_console import settings_rig

REPO = Path(__file__).resolve().parents[1]


def test_a_restart_with_running_agents_leaves_no_tmux_server_behind(lab):
    """Fault 14: a clean stop removed the lock, so the next start made a new sockets folder and the old tmux server
    kept serve's dead pane and the agents' sessions (``remain-on-exit on``) for good. Now the next start reuses the
    folder named by ``serve.lock.last`` and ends what is left there, as after a crash."""
    make_lab(lab, "postdoc")
    old = start(lab.private, base=lab.holder)
    lab.sockets = old
    running_ok(lab, "postdoc")
    stop_serve(lab)
    assert start(lab.private, base=lab.holder) == old
    running_ok(lab, "postdoc")
    assert lab.tmux_sessions() == ["test-lab--postdoc", "test-lab--serve"]
    assert not any(json.loads((old / "fake_tmux" / f"{s}.json").read_text())["dead"] for s in lab.tmux_sessions())  # fmt: skip
    stop_serve(lab)


def test_a_clean_stop_on_another_host_is_not_reused(lab):
    """``/tmp`` is per node: a record of another host names a folder that is not this node's."""
    make_lab(lab, "postdoc")
    old = start(lab.private, base=lab.holder)
    lab.sockets = old
    running_ok(lab, "postdoc")
    stop_serve(lab)
    last = lab.state / "serve.lock.last"
    last.write_text(json.dumps({**json.loads(last.read_text()), "host": "elsewhere"}))
    lab.sockets = start(lab.private, base=lab.holder)
    assert lab.sockets != old
    running_ok(lab, "postdoc")
    stop_serve(lab)


def test_the_stand_in_docs_agree_with_its_role_file():
    """roles/standin.md now says python3/http.client; the owner's page of the role still says curl."""
    assert "curl --unix-socket" not in (REPO / "docs/roles/standin.qmd").read_text()


def test_the_role_file_names_the_host_the_console_takes():
    """The console refuses any Host but localhost or 127.0.0.1 (console.HOST); an ``HTTPConnection`` takes its
    Host from its first argument, which the role file leaves open (the rehearsal's ``UnixConnection`` fixes it)."""
    assert "localhost" in (REPO / "roles/standin.md").read_text()


def test_a_settings_refusal_does_not_echo_the_ranking_keys_written(tmp_path):
    """Guard (expected to pass): ``ranking.keys`` is written, never shown; pydantic's literal_error names the
    allowed keys, not the input."""
    rig = settings_rig(tmp_path)
    got = rig.act("/settings", **{"ranking.keys": "full_rounded, secret_key_xyz"})
    assert got.status_code == 400 and "ranking.keys.1" in got.text
    assert "secret_key_xyz" not in got.text


def test_a_settings_refusal_is_html_escaped(tmp_path):
    """Guard (expected to pass): the message goes through ``Console.t``."""
    rig = settings_rig(tmp_path)
    got = rig.act("/settings", **{"ranking.keys": "<b>x</b>"})
    assert got.status_code == 400 and "<b>x</b>" not in got.text
