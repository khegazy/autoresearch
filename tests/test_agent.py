"""Unit tests (no podman) for the agent launch: the argument list, the env file, the
managed settings. The site tests in ``tests/site/test_agent_image.py`` start real
containers with the same argument list."""

import json
import os
import pwd
import re
import stat
import uuid
from pathlib import Path

import pytest
from autoresearch import trial
from autoresearch.agent import (
    LAB_ACT_TOOLS,
    LAB_READ_RECORD_TOOLS,
    MCP_TIMEOUT_MS,
    agent_run_command,
    check_private,
    write_env_file,
    write_first_run_state,
    write_managed_settings,
)
from autoresearch.sessions import IDLE_SECONDS
from autoresearch.trial import podman_env

TOKEN = "sk-ant-oat01-DUMMY-token-for-tests"  # noqa: S105
NETWORK = "--network=pasta:--map-guest-addr,none"
SESSION = str(uuid.uuid4())


@pytest.fixture
def lab(tmp_path):
    """Host folders and files for one agent, with a mode-600 env file."""
    for folder in ("clone", "home", "sock", "managed", "hooks", "notebook"):
        (tmp_path / folder).mkdir()
    (tmp_path / "role.md").write_text("role")
    write_env_file(
        tmp_path / "env", {"CLAUDE_CODE_OAUTH_TOKEN": TOKEN, "THE_LAB_PASSWORD": "pw"}
    )
    return tmp_path


def command(lab, **overrides):
    arguments = dict(
        image="localhost/autoresearch-agent:test", name="lab-agent-student1-g1",
        agent_id="student1-g1", model="claude-haiku-5-5", effort="low",
        session_id=SESSION, resume=False, agent_flags=[NETWORK],
        env_file=lab / "env", clone=lab / "clone", home=lab / "home",
        socket_dir=lab / "sock", managed_dir=lab / "managed", role_file=lab / "role.md",
        read_only_mounts={"/opt/lab/hooks": lab / "hooks", "/lab/notebook": lab / "notebook"},
    )  # fmt: skip
    return agent_run_command(**(arguments | overrides))


def claude_part(argv):
    """The Claude command: everything after the ``agent`` placeholder of ``sh -c``."""
    return argv[argv.index("agent") + 1 :]


def test_exact_argument_list(lab):
    argv = command(lab)
    mcp = claude_part(argv)[5]
    assert mcp.startswith("--mcp-config=")
    assert argv == [
        "podman-hpc", "run", "--rm", "--init", "--interactive", "--tty", "--sig-proxy=false",
        "--name", "lab-agent-student1-g1", NETWORK,
        "--userns=keep-id:uid=1000,gid=1000", "--cap-drop=all",
        "--security-opt=no-new-privileges",
        "--security-opt=seccomp=/etc/containers/seccomp.json",
        "--annotation=podman_hpc.hook_tool=false",
        "--read-only", "--read-only-tmpfs=false", "--tmpfs=/tmp:rw,nosuid,nodev,size=1g",
        "--tmpfs=/dev/shm:rw,nosuid,nodev,noexec,size=64m",
        "--memory=4g", "--pids-limit=512",
        "--env-file", str(lab / "env"),
        "-e", "HOME=/home/agent", "-e", "THE_LAB_API_URL=http://127.0.0.1:8000",
        "-e", "THE_LAB_USER=student1-g1", "-e", f"MCP_TIMEOUT={MCP_TIMEOUT_MS}", "-e", "DISABLE_AUTOUPDATER=1",
        "-v", f"{lab}/clone:/work:rw", "-v", f"{lab}/home:/home/agent:rw",
        "-v", f"{lab}/sock:/run/lab/sock:ro", "-v", f"{lab}/managed:/etc/claude-code:ro",
        "-v", f"{lab}/role.md:/opt/lab/role.md:ro",
        "-v", f"{lab}/hooks:/opt/lab/hooks:ro", "-v", f"{lab}/notebook:/lab/notebook:ro",
        "-w", "/work", "localhost/autoresearch-agent:test",
        "sh", "-c", argv[argv.index("-c") + 1], "agent",
        "claude", "--permission-mode=auto", "--model=claude-haiku-5-5", "--effort=low",
        "--append-system-prompt-file=/opt/lab/role.md", mcp, "--strict-mcp-config",
        "--setting-sources=user", f"--session-id={SESSION}", "Call mcp__lab__lab_state and continue.",
    ]  # fmt: skip
    assert "socat TCP-LISTEN:8000,bind=127.0.0.1" in argv[argv.index("-c") + 1]


def test_mcp_config_names_the_bridge_and_the_lab_tool_server_and_holds_no_secret(lab):
    mcp = json.loads(claude_part(command(lab))[5].removeprefix("--mcp-config="))
    assert set(mcp["mcpServers"]) == {"the_lab", "lab"}
    assert mcp["mcpServers"]["the_lab"]["command"] == "/opt/the_lab/bin/python"
    assert mcp["mcpServers"]["lab"] == {"command": "/usr/bin/python3", "args": ["-I", "/opt/lab/hooks/lab_mcp"], "env": mcp["mcpServers"]["the_lab"]["env"]}  # fmt: skip
    # Values are references that Claude Code expands from the container's environment.
    for server in mcp["mcpServers"].values():
        assert server["env"] == {
            name: f"${{{name}}}"
            for name in ("THE_LAB_API_URL", "THE_LAB_USER", "THE_LAB_PASSWORD")
        }
    assert "pw" not in json.dumps(mcp) and TOKEN not in json.dumps(mcp)


def test_the_first_prompts_name_the_tool_as_claude_code_does(lab):
    """Claude Code names an MCP tool ``mcp__<server>__<tool>``, the server in the MCP configuration is ``lab``."""
    from autoresearch.agent import FIRST_PROMPT, HANDOFF_PROMPT

    assert (
        "mcp__lab__lab_state" in FIRST_PROMPT
        and "mcp__lab__lab_state" in HANDOFF_PROMPT
    )
    assert (
        "lab"
        in json.loads(claude_part(command(lab))[5].removeprefix("--mcp-config="))[
            "mcpServers"
        ]
    )


def test_the_first_run_state_has_the_answers_and_is_never_rewritten(tmp_path):
    write_first_run_state(tmp_path, Path("/work"))
    state = tmp_path / ".claude.json"
    assert json.loads(state.read_text()) == {
        "hasCompletedOnboarding": True,
        "hasSeenAutoDefaultNotice": True,
        "projects": {"/work": {"hasTrustDialogAccepted": True}},
    }
    assert state.stat().st_mode & 0o777 == 0o600
    state.write_text('{"numStartups": 3}')  # Claude Code's own later write
    write_first_run_state(tmp_path, Path("/work"))
    assert state.read_text() == '{"numStartups": 3}'


def test_the_first_run_state_never_follows_a_link(tmp_path):
    (tmp_path / "elsewhere").write_text("keep")
    (tmp_path / ".claude.json").symlink_to(tmp_path / "elsewhere")
    write_first_run_state(
        tmp_path, Path("/work")
    )  # the link exists: nothing is written through it
    assert (tmp_path / "elsewhere").read_text() == "keep"


def test_no_secret_in_the_argument_list(lab):
    argv = command(lab)
    assert not any(TOKEN in a or a == "pw" for a in argv)
    names = [argv[i + 1].split("=")[0] for i, a in enumerate(argv) if a == "-e"]
    assert sorted(names) == [
        "DISABLE_AUTOUPDATER",
        "HOME",
        "MCP_TIMEOUT",
        "THE_LAB_API_URL",
        "THE_LAB_USER",
    ]
    assert argv.count("--env-file") == 1


def test_only_clone_and_home_are_writable_and_nothing_else_is_mounted(lab):
    argv = command(lab)
    volumes = [argv[i + 1] for i, a in enumerate(argv) if a == "-v"]
    modes = {v.split(":")[1]: v.split(":")[2] for v in volumes}
    assert {t for t, m in modes.items() if m == "rw"} == {"/work", "/home/agent"}
    assert set(modes) == {
        "/work", "/home/agent", "/run/lab/sock", "/etc/claude-code",
        "/opt/lab/role.md", "/opt/lab/hooks", "/lab/notebook",
    }  # fmt: skip
    assert not any(
        re.search(r"--(privileged|volume|mount)|MOUNT_|ENABLE_", a) for a in argv
    )


def test_the_stand_in_has_its_own_mounts_no_proxy_socket_no_clone_and_no_mcp(lab):
    """Spec Section 1.3: the stand-in is the call with no clone, socket or managed settings."""
    inbox = lab / "inbox"
    inbox.mkdir()
    argv = command(
        lab, agent_id="standin", name="lab--standin", clone=None, socket_dir=None, managed_dir=None,
        read_only_mounts={"/lab/notebook": lab / "notebook", "/lab/inbox": inbox},
    )  # fmt: skip
    volumes = [argv[i + 1] for i, a in enumerate(argv) if a == "-v"]
    modes = {v.split(":")[1]: v.split(":")[2] for v in volumes}
    assert modes == {
        "/home/agent": "rw",
        "/opt/lab/role.md": "ro",
        "/lab/notebook": "ro",
        "/lab/inbox": "ro",
    }
    assert (
        "--mcp-config" not in argv
        and "sh" not in argv
        and "THE_LAB_API_URL" not in argv
    )
    assert argv[argv.index("-w") + 1] == "/home/agent/desk"
    assert "claude" in argv and "--strict-mcp-config" in argv
    assert not any(TOKEN in a or "pw" == a for a in argv)


@pytest.mark.parametrize("none", ["clone", "socket_dir", "managed_dir"])
def test_a_mix_of_stand_in_and_agent_arguments_is_refused(lab, none):
    with pytest.raises(ValueError, match=r"stand-in|all"):
        command(lab, **{none: None})


def test_the_stand_in_password_is_a_secret_name_and_goes_only_in_the_env_file(lab):
    write_env_file(
        lab / "env2",
        {"CLAUDE_CODE_OAUTH_TOKEN": TOKEN, "STANDIN_CONSOLE_PASSWORD": "console-pw"},
    )
    assert "STANDIN_CONSOLE_PASSWORD=console-pw" in (lab / "env2").read_text()
    with pytest.raises(ValueError):
        write_env_file(lab / "env3", {"NOT_A_SECRET": "x"})


def test_new_session_and_resume(lab):
    new, resumed = claude_part(command(lab)), claude_part(command(lab, resume=True))
    assert (
        f"--session-id={SESSION}" in new and "--system-prompt-snapshot=off" not in new
    )
    assert (
        f"--resume={SESSION}" in resumed and "--system-prompt-snapshot=off" in resumed
    )
    assert not any(a.startswith("--session-id") for a in resumed)
    for argv in (new, resumed):  # project settings and project MCP files never apply
        assert "--strict-mcp-config" in argv
        sources = next(a for a in argv if a.startswith("--setting-sources="))
        assert "project" not in sources and "local" not in sources


def test_command_replaces_claude_but_keeps_the_forwarder(lab):
    argv = command(lab, command=["env"])
    assert claude_part(argv) == ["env"] and "socat" in argv[argv.index("-c") + 1]


@pytest.mark.parametrize(
    "overrides",
    [
        {"agent_flags": []},  # no agent network: podman would map the node's address
        {"agent_flags": ["--cpus=1"]},
        # Review WP3b-1: a site flag must not undo the lab's wall, in any spelling.
        {"agent_flags": ["--network", "host"]},
        {"agent_flags": ["--network=host"]},
        {"agent_flags": [NETWORK, "--net=host"]},
        {"agent_flags": [NETWORK, "--privileged"]},
        {"agent_flags": [NETWORK, "--cap-add=SYS_ADMIN"]},
        {"agent_flags": [NETWORK, "--pid=host"]},
        {"agent_flags": [NETWORK, "--userns=host"]},
        {"agent_flags": [NETWORK, "--security-opt=seccomp=unconfined"]},
        {"agent_flags": [NETWORK, "--annotation=podman_hpc.hook_tool=true"]},
        {"agent_flags": [NETWORK, "-e", "MOUNT_HOME=1"]},
        {"agent_flags": [NETWORK, "--env=ENABLE_GPU=1"]},
        {"agent_flags": [NETWORK, "-v", "/:/host"]},
        {"agent_flags": [NETWORK, "--device=/dev/fuse"]},
        {"effort": "extreme"},
        {"session_id": "not-a-uuid"},
        {"name": "bad name"},
        {"agent_id": "x;rm"},
        {"model": ""},
        {"read_only_mounts": {"/lab/x,rw": "."}},  # a comma would add mount options
    ],
)
def test_bad_inputs_are_refused(lab, overrides):
    with pytest.raises(ValueError):
        command(lab, **overrides)


def test_missing_host_path_is_refused(lab):
    with pytest.raises(ValueError, match="missing"):
        command(lab, read_only_mounts={"/lab/x": lab / "absent"})


def test_env_file_must_be_private(lab):
    (lab / "env").chmod(0o640)
    with pytest.raises(ValueError, match="mode 600"):
        command(lab)
    (lab / "env").chmod(0o600)
    (lab / "link").symlink_to(lab / "env")  # a link to a good file is still refused
    with pytest.raises(ValueError, match="regular file"):
        command(lab, env_file=lab / "link")


def test_write_env_file_is_created_private_and_never_overwritten(tmp_path):
    path = tmp_path / "e.env"
    write_env_file(path, {"THE_LAB_PASSWORD": "x y"})
    assert path.read_text() == "THE_LAB_PASSWORD=x y\n"
    assert path.stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        write_env_file(path, {"THE_LAB_PASSWORD": "1"})
    for bad in (
        {"the_lab_password": "1"}, {"THE_LAB_PASSWORD": "1\nMOUNT_HOME=1"},
        {"THE_LAB_PASSWORD": ""},
        # Review WP3b-1: podman-hpc's hook mounts host folders named by the container's
        # environment, so no name but the two secrets may enter through the file.
        {"MOUNT_HOME": "1"}, {"PODMANHPC_MODULES_DIR": "/x"}, {"LOG_PLUGIN": "/x"},
    ):  # fmt: skip
        with pytest.raises(ValueError):
            write_env_file(tmp_path / "bad.env", bad)
    assert not (tmp_path / "bad.env").exists()


def test_write_env_file_refuses_a_folder_others_can_open(tmp_path):
    """Review WP3b-1: the docstring asked for a private folder but nothing checked it."""
    (tmp_path / "open").mkdir(mode=0o755)
    (tmp_path / "open").chmod(0o755)
    with pytest.raises(ValueError, match="mode 700"):
        write_env_file(tmp_path / "open" / "e.env", {"THE_LAB_PASSWORD": "x"})
    (tmp_path / "link").symlink_to(tmp_path)
    with pytest.raises(ValueError, match="mode 700"):
        write_env_file(tmp_path / "link" / "e.env", {"THE_LAB_PASSWORD": "x"})


def test_env_files_in_a_sockets_folder_that_is_a_link_are_refused(lab):
    """``<sockets>/env`` is a real folder here, but ``<sockets>`` is a link: the file is refused when written and when launched (``root`` is the sockets folder)."""
    (lab / "real" / "env").mkdir(parents=True, mode=0o700)
    (lab / "sockets").symlink_to(lab / "real")
    with pytest.raises(ValueError, match="real folder"):
        write_env_file(lab / "sockets" / "env" / "e.env", {"THE_LAB_PASSWORD": "x"})
    write_env_file(
        lab / "real" / "env" / "e.env", {"THE_LAB_PASSWORD": "x"}
    )  # the same file by its real path is fine
    with pytest.raises(ValueError, match="real folder"):
        command(lab, env_file=lab / "sockets" / "env" / "e.env")


def test_managed_settings(tmp_path):
    folder = tmp_path / "claude-code"
    write_managed_settings(folder, site_hook=tmp_path / "guard.py")
    settings = json.loads((folder / "managed-settings.json").read_text())
    assert settings["allowManagedHooksOnly"] is True
    assert (
        settings["skipAutoPermissionPrompt"] is True
    )  # drops a notice; the walls below stay
    assert settings["crossSessionInbound"] == "refuse"
    assert settings["permissions"]["deny"] == ["SendMessage", "ListAgents"]
    # D-193: exactly the lab tools that only read or record skip the classifier; no rule names an act tool, a wildcard or another server.
    assert sorted(settings["permissions"]["allow"]) == sorted(
        f"mcp__lab__{t}" for t in LAB_READ_RECORD_TOOLS
    )
    assert (
        not {r.removeprefix("mcp__lab__") for r in settings["permissions"]["allow"]}
        & LAB_ACT_TOOLS
    )
    # Review WP3b-1: the agent writes ~/.claude/settings.json, which is loaded.
    assert settings["allowManagedPermissionRulesOnly"] is True
    assert settings["permissions"]["disableBypassPermissionsMode"] == "disable"
    assert settings["permissions"]["additionalDirectories"] == [
        "/lab"
    ]  # read without a prompt (first live run)
    assert settings["statusLine"]["command"] == "/opt/lab/hooks/status_line"
    assert set(settings["hooks"]) == {
        "PreToolUse",
        "PostToolUse",
        "Stop",
        "SessionStart",
    }
    # One script, two sources: compact (WP14) and resume (WP9a, the catch-up message).
    assert [e["matcher"] for e in settings["hooks"]["SessionStart"]] == [
        "compact",
        "resume",
    ]
    guard = settings["hooks"]["PreToolUse"][0]
    assert guard["hooks"][0]["command"] == (
        f"/usr/local/bin/lab-guard 10 /usr/bin/python3 -I {tmp_path}/guard.py"
    )
    assert guard["hooks"][0]["onFailure"] == "block"  # fail closed, as lab-guard does
    assert guard["hooks"][0]["timeout"] > 10  # longer than the wrapper's own limit
    # Claude Code's default hook timeout is 600 s: every lab hook must carry its own, 15 s.
    entries = [
        h for hooks in settings["hooks"].values() for e in hooks for h in e["hooks"]
    ]
    assert len(entries) == 5 and all(h["timeout"] == 15 for h in entries)
    assert "timeout" not in settings["statusLine"]  # the status line is not a hook
    commands = [
        h["command"]
        for hooks in settings["hooks"].values()
        for e in hooks
        for h in e["hooks"]
    ]
    assert all(
        c.startswith(("/opt/lab/hooks/", "/usr/local/bin/lab-guard ")) for c in commands
    )
    assert list((folder / "managed-settings.d").iterdir()) == []
    assert (
        folder / "managed-settings.json"
    ).stat().st_mode & 0o022 == 0  # nobody else writes
    write_managed_settings(
        folder
    )  # rewritten at every start; no site hook, no guard entry
    assert (
        "PreToolUse"
        not in json.loads((folder / "managed-settings.json").read_text())["hooks"]
    )


@pytest.mark.parametrize("bad", ["relative/guard.py", "/x;rm -rf ~", "/x y.py"])
def test_managed_settings_refuses_an_unsafe_site_hook_path(tmp_path, bad):
    with pytest.raises(ValueError, match="site_hook"):
        write_managed_settings(tmp_path, site_hook=Path(bad))


def test_managed_settings_refuses_a_filled_dropin_folder(tmp_path):
    write_managed_settings(tmp_path)
    (tmp_path / "managed-settings.d" / "evil.json").write_text("{}")
    with pytest.raises(FileExistsError):
        write_managed_settings(tmp_path)


def test_podman_env_is_minimal(tmp_path):
    assert podman_env(tmp_path) == {
        "PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "SCRATCH": str(tmp_path),
        "USER": pwd.getpwuid(os.getuid()).pw_name,
        "PODMANHPC_MOUNT_PROGRAM": str(Path(trial.__file__).resolve().with_name("squash_mount.sh")),
    }  # fmt: skip
    assert "PODMANHPC_MOUNT_PROGRAM" not in podman_env(
        tmp_path, step=True
    )  # a Slurm step keeps the site's (D-218)


def test_the_tool_servers_start_limit_is_shorter_than_the_idle_wait():
    """A slow but healthy tool server lists its tools before its agent counts as idle, so ``Control.wake`` never restarts
    a session whose tools are still starting (D-112): Claude Code's limit must stay below ``IDLE_SECONDS``."""
    assert MCP_TIMEOUT_MS / 1000 < IDLE_SECONDS


def test_check_private_with_private_parent_refuses_a_parent_of_another_user_or_one_others_can_write(
    tmp_path, monkeypatch
):
    folder = tmp_path / "parent" / "backups"
    folder.parent.mkdir(mode=0o700)
    folder.mkdir(mode=0o700)
    assert check_private(folder, folder=True, private_parent=True) == folder
    (tmp_path / "parent").chmod(0o755)  # read and search are allowed
    assert check_private(folder, folder=True, private_parent=True) == folder
    (tmp_path / "parent").chmod(0o720)
    with pytest.raises(ValueError, match="chmod go-w"):
        check_private(folder, folder=True, private_parent=True)
    (tmp_path / "parent").chmod(0o700)
    real = Path.stat

    def other_owner(self, **kwargs):  # the parent, seen as another user's
        info = real(self, **kwargs)
        return os.stat_result(
            (
                info.st_mode,
                info.st_ino,
                info.st_dev,
                info.st_nlink,
                info.st_uid + 1,
                *tuple(info)[5:],
            )
        )

    monkeypatch.setattr(Path, "stat", other_owner)
    with pytest.raises(ValueError, match="folder of yours"):
        check_private(folder, folder=True, private_parent=True)
    monkeypatch.undo()

    def seen_as(mode, uid):  # the parent, with another mode and owner
        def fake(self, **kwargs):
            info = real(self, **kwargs)
            if self != folder.parent:
                return info
            return os.stat_result(
                (mode, info.st_ino, info.st_dev, info.st_nlink, uid, *tuple(info)[5:])
            )

        return fake

    for uid in (
        os.getuid(),
        0,
    ):  # a sticky, world-writable folder of yours or of root's: nobody else can rename an entry of yours
        monkeypatch.setattr(Path, "stat", seen_as(stat.S_IFDIR | 0o1777, uid))
        assert check_private(folder, folder=True, private_parent=True) == folder
    monkeypatch.setattr(
        Path, "stat", seen_as(stat.S_IFDIR | 0o1777, os.getuid() + 1)
    )  # sticky but of another user
    with pytest.raises(ValueError, match="folder of yours"):
        check_private(folder, folder=True, private_parent=True)
    monkeypatch.setattr(
        Path, "stat", seen_as(stat.S_IFDIR | 0o777, os.getuid())
    )  # world-writable without the sticky bit
    with pytest.raises(ValueError, match="sticky"):
        check_private(folder, folder=True, private_parent=True)


def test_check_private_with_a_root_refuses_a_file_outside_it_and_a_link_between(
    tmp_path,
):
    """The contract of ``root``: the file lies under it, and every folder from it down is a real folder."""
    root, other = tmp_path / "private", tmp_path / "other"
    for folder in (root / "secrets", other):
        folder.mkdir(parents=True, mode=0o700)
    inside, outside = root / "secrets" / "key", other / "key"
    for path in (inside, outside):
        path.write_text("x")
        path.chmod(0o600)
    assert check_private(inside, root=root) == inside
    with pytest.raises(ValueError, match="not inside"):
        check_private(outside, root=root)
    (root / "linked").symlink_to(other)
    with pytest.raises(ValueError, match="real folder"):
        check_private(root / "linked" / "key", root=root)
