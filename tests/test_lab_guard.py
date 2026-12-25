"""Unit tests for ``containers/agent/lab-guard``, the wrapper that makes a PreToolUse guard
hook fail closed: whatever goes wrong, the tool call is blocked (exit 2); only a clean
answer passes. Claude Code alone treats a crash, timeout or exit 1 as "go ahead"."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

GUARD = Path(__file__).resolve().parents[1] / "containers" / "agent" / "lab-guard"
PAYLOAD = json.dumps(
    {
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": "ls"},
    }
)
DENY = json.dumps(
    {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
        }
    }
)


def guard(hook_code, payload=PAYLOAD, seconds="5", hook=None, env=None):
    """Run lab-guard around a Python one-liner (or an explicit ``hook`` command).

    The wrapper runs as its shebang line says, ``python3 -I``.
    """
    command = hook or [sys.executable, "-c", hook_code]
    return subprocess.run(
        [sys.executable, "-I", str(GUARD), seconds, *command], input=payload.encode(),
        capture_output=True, timeout=60, env=env,
    )  # fmt: skip


def test_the_wrapper_is_isolated_and_the_hook_gets_a_cleaned_environment():
    assert GUARD.read_text().splitlines()[0] == "#!/usr/bin/python3 -I"
    environment = dict(
        os.environ, PYTHONPATH="/evil", PYTHONSTARTUP="/evil/x.py", LAB_X="s"
    )
    result = guard(
        "import os, json; print(json.dumps({'env': sorted(os.environ)}))",
        env=environment,
    )
    names = set(json.loads(result.stdout)["env"]) - {
        "LC_CTYPE"
    }  # added by Python itself
    assert names == {"HOME", "PATH", "PYTHONNOUSERSITE"}


def test_a_normal_allow_still_allows():
    result = guard("import sys; sys.stdin.read()")
    assert result.returncode == 0 and result.stdout == b""


def test_the_hooks_own_deny_passes_through_unchanged():
    result = guard(f"import sys; sys.stdin.read(); print({DENY!r})")
    assert result.returncode == 0 and json.loads(result.stdout)["hookSpecificOutput"]


def test_the_hook_receives_the_input():
    result = guard(
        "import sys, json; print(json.dumps({'seen': json.load(sys.stdin)['tool_name']}))"
    )
    assert json.loads(result.stdout) == {"seen": "Bash"}


@pytest.mark.parametrize(
    "code",
    [
        "raise RuntimeError('crash')",  # exit 1, which Claude Code alone would allow
        "import sys; sys.exit(3)",
        "import os, signal; os.kill(os.getpid(), signal.SIGKILL)",  # killed
        "import sys; sys.stderr.write('no'); sys.exit(2)",  # the hook's own block
        "print('not json')",  # exit 0 but invalid output
        "print('[1, 2]')",  # JSON but not an object
        "print('{')",
        # Review WP3b-1: outputs that a lenient parser might read as one allow.
        "print('{}{}')",  # two objects
        'print(\'{"a": 1}\\n{"hookSpecificOutput": 2}\')',  # two lines
        "print('NaN')",
        "print('{\"a\": NaN}')",  # Python reads it; a strict parser refuses it
        "print('{\"a\": -Infinity}')",
        "import sys; sys.stdout.buffer.write(b'\\xef\\xbb\\xbf{}')",  # BOM
        "print('{}' + ' ' * (64 * 1024))",  # more than the cap
    ],
)
def test_every_failure_blocks(code):
    result = guard(code)
    assert result.returncode == 2 and result.stderr.startswith(b"lab-guard:")


def test_a_hook_that_hangs_is_killed_and_blocks():
    start = time.monotonic()
    # The hook starts a child that keeps the output pipes open: it must die too.
    result = guard(
        "import subprocess, time; subprocess.Popen(['sleep', '30']); time.sleep(30)",
        seconds="1",
    )
    assert result.returncode == 2 and b"did not answer" in result.stderr
    assert (
        time.monotonic() - start < 20
    )  # the hook's child sleeps 30 s and the bug waits for it; a slow runner needs a few seconds


def test_a_hook_that_is_missing_blocks(tmp_path):
    result = guard("", hook=[str(tmp_path / "absent")])
    assert result.returncode == 2 and b"could not run" in result.stderr


def test_an_oversized_call_blocks_before_the_hook_runs(tmp_path):
    marker = tmp_path / "ran"
    code = f"open({str(marker)!r}, 'w')"
    big = json.dumps({"tool_input": {"command": "x" * 70_000}})
    result = guard(code, payload=big)
    assert result.returncode == 2 and b"longer than" in result.stderr
    assert not marker.exists()
    assert guard(code, payload=PAYLOAD).returncode == 0 and marker.exists()  # control


def test_a_payload_one_byte_over_the_limit_blocks():
    """Review WP3b-1: the exact boundary, from the other side."""
    pad = "x" * (64 * 1024 + 1 - len(json.dumps({"p": ""})))
    result = guard("import sys; sys.stdin.read()", payload=json.dumps({"p": pad}))
    assert result.returncode == 2 and b"longer than" in result.stderr


def test_a_payload_at_the_limit_is_accepted():
    pad = "x" * (64 * 1024 - len(json.dumps({"p": ""})))
    assert (
        guard("import sys; sys.stdin.read()", payload=json.dumps({"p": pad})).returncode
        == 0
    )


@pytest.mark.parametrize(
    "arguments", [[], ["abc", "true"], ["0", "true"], ["-1", "true"], ["5"]]
)
def test_bad_usage_blocks(arguments):
    result = subprocess.run(
        [sys.executable, str(GUARD), *arguments], input=b"{}", capture_output=True
    )
    assert result.returncode == 2 and b"usage" in result.stderr
